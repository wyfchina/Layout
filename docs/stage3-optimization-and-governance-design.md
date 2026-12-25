# 自动布局寻优、敏感性推演与分权 AI 治理设计（阶段 3）

- 文档版本：`v0.4`
- 更新日期：`2026-12-26`
- 修订说明：三项历史挂起项全部正式定版（混行边实测口径与案例级导出已闭环；§4.4 `numeric_guard` 升级为仅校验紧跟业务量纲的 `0–9` 个位数）。含 v0.3 接口 #27（共 27 个业务 REST 接口）与 v0.2 寻优双基准口径。
- 上游依据：[data-contract-and-views.md](data-contract-and-views.md)、[metrics-and-routing-spec.md](metrics-and-routing-spec.md)、[benchmark-mfg-wh-01-spec.md](benchmark-mfg-wh-01-spec.md)、[web-workbench-design.md](web-workbench-design.md)、[stage2-verification.md](evidence/stage2-verification.md)
- 冻结契约依赖：`profiles/schemas/views/solver_opt.schema.json`、`profiles/schemas/views/des_sim.schema.json`、`profiles/schemas/bundles/calculation_receipt.schema.json`

---

## 1. 阶段 3 背景、核心冲突与范围边界

### 1.1 四步认知框架

- **背景与目标**：阶段 1（确定性计算与避障寻路内核）与阶段 2（FastAPI 后端 16 接口 + 交互式 2D Web 工作台）已完成验收收口。阶段 3 的目标是在不改动既有数据契约与冻结基准的前提下，把平台从“人工摆位、事后算账”升级为“显式寻优生成备选、极端条件压力测试、定稿前独立质询签认”。
- **核心冲突（两难边界）**：一是人工拖动很难同时兼顾搬运距离、通道交叉、安全净距与搬迁代价，容易停留在局部经验解；二是方案评审中若让规划者或单一 AI 模块“既做方案又审方案”，容易忽略未正式报价的搬迁投资、日均掩盖班次尖峰、漏算空托盘回流及固定装卸时间占比过高等隐藏前提——同时又不能让 AI 直接拥有商业否决权拖慢决策效率。
- **直觉解法**：把求解、压测与审查三件事拆开各司其职——用确定性优化求解器批量算出合法备选排法并交回阶段 1 引擎复核账目；用敏感性扫表与高峰拥堵测算提前暴露断路和设备瓶颈；用数据隔离的四模块分权治理架构承担强制质询（只要求责任人逐条回应留痕，不替代人工拍板）。
- **本机依赖核验（已实测）**：Python 3.12 环境已预装 `ortools`（OR-Tools CP-SAT）、`scipy`、`pulp`、`highspy`、`numpy`、`pandas`、`httpx` 与 `google`；默认寻优与治理链路可在**完全离线、无大模型 API Key** 的环境下完整运行与复现。

### 1.2 范围边界

下表划分阶段 3 的实施内容与阶段 4 预留边界，避免引入不必要的外部耦合。

| 能力域 | 阶段 3 实施范围 | 阶段 4 预留（阶段 3 不实现） |
| :--- | :--- | :--- |
| **自动布局寻优** | 读取 `views/solver_opt.json`，实现离散槽位指派（`qap_cp_sat`）与邻域元启发式（`simulated_annealing` / `tabu_search`），异步任务管理与采纳为草稿 | 多楼层电梯联合优化、连续非网格异形多边形排布 |
| **交叉冲突与拥堵推演** | 新增通道混行交叉与逆流折返指标（`compute_crossings`）；实现产量波动、通道封路、设备减配三类敏感性扫表；基于 `views/des_sim.json` 的高峰通道饱和度估算 | 多车死锁精确离散事件仿真（Simio / 外部 DES 适配器） |
| **四模块分权 AI 治理** | 离线确定性四模块（知识拓展、异常诊断、规则合规、对抗式前提证伪）+ 6 条前提证伪规则 + 可选 LLM 适配器与数字一致性护栏 + 必答质询签认门控 | 多角色多人在线会签工作流、企业微信/邮件通知 |
| **前端工作台升级** | `OptimizePage` 升级为寻优/敏感性/拥堵三页签；`GovernancePage` 升级为四模块审查与签认放行台；导出的 HTML 对比报告附签认附录 | 3D 漫游与垂直净空干涉复核（`views/blender_3d.json` 无头 Blender 导出） |
| **冻结契约与基准** | 保持 19 份 Schema 与 `bm_mfg_wh_01` 9 份 JSON 全程只读零修改；所有寻优与治理记录写入 `output/` | 上游 `CDM_UNS` 生产实测只读连接器 |

---

## 2. 显式自动布局寻优引擎设计（`engine/solvers/optimizer.py`）

### 2.1 输入契约与交叉冲突指标补齐

优化器直接消费 `profiles/schemas/views/solver_opt.schema.json` 定义的既有字段（零 Schema 变更）：`solverMethod`（`qap_cp_sat` / `qap_mip` / `tabu_search` / `simulated_annealing`）、`timeLimitSec`、`topN`、`movableRoles`（含 `targetRef`、`relocationPenalty`）、`candidateSlots`（含 `slotId`、`x`、`y`、`maxWidthM`、`maxLengthM`、`allowedCapabilities`）、`allowedRotationsDeg`（`[0, 90, 180, 270]`）、`objectiveWeights`（`tvdActual`、`handlingHours`、`crossings`、`relocationPenalty`）。

为让 `objectiveWeights.crossings` 产生真实约束力，需在 `engine/solvers/metrics.py` 新增纯函数 `compute_crossings(flows, edges)`：
- **人货/异构混行冲突**：统计同时承载重型动力搬运（`forklift` / `agv`）与轻型/人工通行（`manual_cart` / `pedestrian`）的可达通道边数及其混行车次权重；
- **同边逆流折返**：按有向边对统计双向对冲的周期车次最小值，反映狭长走廊迎面交汇风险；
- 返回结构化列表 `crossingConflicts`（含 `edgeId`、`conflictType`、`severity`、`mixedModes`、`totalTrips`、`flowIds`），同步供前端拥堵页签高亮跳转。

### 2.2 两类确定性求解管线

下表对照阶段 3 提供的两类求解器及其适用条件与复现保障。

| 求解器方法 | 适用业务场景 | 核心约束与目标建模 | 确定性与性能要求 |
| :--- | :--- | :--- | :--- |
| **离散槽位指派（`qap_cp_sat` / `qap_mip`）** | 既有车间或仓库改造：柱网、主干道与水电点位已定，在候选槽位中对调若干可移动工位 | 决策变量 $x_{i,s,r} \in \{0,1\}$（工位 $i$ 放入槽位 $s$ 且旋转角 $r$）。硬约束：每可移动工位恰好指派 1 槽位 1 朝向；每槽位至多占 1 工位；旋转后外包框尺寸 $\le$ 槽位 `maxWidthM`/`maxLengthM`；若槽位声明 `allowedCapabilities`，须与工位 `capabilityTags` 有交集；零越界、零障碍碰撞、零与锁定工位重叠；两两 `hard_gate` 安全净距规则预检不违约。目标函数：预计算槽位-朝向端口经通道图的最短可行距离矩阵，线性化二次搬运项并加权求和 `tvdActual`、`handlingHours`、`crossings` 与 `relocationPenalty` | 固定 `num_search_workers=1`、`random_seed=42`、`max_time_in_seconds=timeLimitSec`；通过 no-good 排除割循环提取最多 `topN` 个互不相同的可行解 |
| **邻域元启发式（`simulated_annealing` / `tabu_search`）** | 候选槽位较多或大规模初排：整数规划在限时内收敛偏慢时的确定性补充方案 | 固定随机种子 `seed=42`；邻域动作包括两工位槽位交换、未占空位迁入及允许朝向切换；硬约束违约采用大惩罚系数，确保可行解严格优于违约解 | 按迭代步数与 `timeLimitSec` 双截止；保留最优 `topN` 个去重候选方案 |

> **关键不变量——阶段 1 权威复核门禁**：求解器内部使用的槽位距离矩阵与线性化目标仅作搜索引导。**每一套输出的候选方案，返回前必须再次调用 `engine.solvers.evaluator.evaluate_scenario()` 执行权威全量评估**（重新校验几何重叠、越界、障碍碰撞、净距规则、设备限宽绕行与完整回执 `calculation_receipt`），严禁把求解器内部代理分直接当作正式 KPI 展示。

### 2.3 异步任务管理与草稿采纳边界

- **任务执行器（`web/api/jobs.py`）**：使用有界 `ThreadPoolExecutor` 异步执行求解任务，状态流转为 `queued → running → completed | failed | cancelled`。任务元数据与候选方案快照持久化于 `output/layout.db` 新增表 `solver_jobs`，支持轮询进度与主动取消标志（`cancel_event`）。
- **采纳为草稿隔离**：用户点击某个候选方案“采纳为草稿”时，后端将其复制写入 `output/workspaces/<case_id>/scenarios/<new_scenario_id>/`，强制标记 `authorityStatus: "candidate_not_approved"`、`temporalGroup: "projected_suggestion"`、`dataOrigin: "simulation"`，并记录来源 `parentScenarioId` 与 `jobId`；严禁覆盖基准或已批准方案。

### 2.4 基准算例黄金预期（`bm_mfg_wh_01`）

**口径不变量**：优化器仅调整 `placements` 的位置与朝向，严格继承起点情景的通道图与 `flowOverrides`，不得静默豁免必经途经点或修改通道拓扑。

读取 `s02_improved/views/solver_opt.json` 运行 `qap_cp_sat` 时，按起点情景区分双基准黄金预期：
- **以 `s01_baseline` 为起点**（保留既有通道图与 `flow-pr-07` 必经 `n-m-n2` 约束）：须在 `< 5 秒` 内求得至少 1 套可行解（`0` 重叠、`0` 硬约束违约、`0` 不可达流线），最优可行解的 `TVD_actual(PR)` 须 **$\le 4,218.73$ m/日**（较 `s01` `5,840.0` m/日下降 `27.76%`），且重复运行两次结果逐位一致。
- **以 `s02_improved` 为起点**（含东走廊接入点 `n-wash-acc`/`n-asm-acc` 且无 `flow-pr-07` 北干道约束）：须在 `< 5 秒` 内求得与人工改进方案完全一致的槽位指派与 **`TVD_actual(PR) = 3,160.0` m/日**。

---

## 3. 参数敏感性扫表与轻量高峰拥堵推演（`engine/solvers/sensitivity.py`）

本模块全部为**无副作用纯内存推演**（不改动 `cases/` 与 `output/workspaces/` 磁盘文件，不污染回执台账），用于回答评审会上最常见的三类压力问题。

### 3.1 三类敏感性压测模式

下表列出三种扫表模式的输入参数与核心观测指标。

| 压测模式 | 业务问题 | 参数输入 | 重点输出与告警阈值 |
| :--- | :--- | :--- | :--- |
| **产量波动扫表（`volume_sweep`）** | 未来扩产或订单波动时，搬运设备和成本什么时候扛不住？ | 倍率数组（默认 `[0.8, 1.0, 1.2, 1.5]`），可选指定 `materialIds` | 各倍率下的 `TVD_actual`、分设备搬运工时、负荷率、理论需求台数与年化 OPEX；**高亮标出需求台数跳变临界倍率** |
| **主干道临时封闭（`edge_closure`）** | 某段主通道或窄门临时检修封路，会不会断流或大幅绕行？ | 临时封闭的 `edgeIds` 列表（例如 `["e-mn1-mn2"]` 或 `["e-door"]`） | 相对未封闭时的实际总距增幅、`新增不可达流线清单`（含原因枚举）与受影响搬运设备工时增量 |
| **设备减配演练（`fleet_reduction`）** | 一台叉车故障停机，现有班次能否消化搬运任务？ | `{ equipmentId, deltaQty }`（如叉车 `-1`） | 调整后负荷率（`≥ 85%` 黄色逼近、`> 100%` 红色超限）与需求台数缺口 |

### 3.2 高峰通道拥堵估算（读取 `views/des_sim.json`）

- 优先读取情景目录 `views/des_sim.json` 中的 `shiftCalendar`、`peakFactor`、`aisleCapacities` 与 `equipmentReliability`（折算设备可用度 $A_m = \frac{\text{MTBF}_m}{\text{MTBF}_m + \text{MTTR}_m}$，叠加修正有效搬运能力）。
- 若情景缺少 `views/des_sim.json`（如 `bm_mfg_wh_01` 默认不含该文件），自动回退使用 `case.yaml` 的 `periodWorkHours`、`assumptions.json` 的 `conceptualPeakFactor`（显式标示**“基于未批准假设”**），以及按走廊净宽估算的默认参考通行能力（`≥ 3.0m` 为 `30 车次/小时`、`< 3.0m` 为 `15 车次/小时`，并标注“默认参考值”）。
- 每段通道的高峰饱和度公式：
  $$\rho_{\text{peak}}(e) = \frac{(Q_e / H_{\text{period}}) \times f_{\text{peak}}}{C_e}$$
  分级规则：`< 85%` 绿（余量充足）、`85%–100%` 黄（逼近上限）、`> 100%` 红（高峰瓶颈）。

---

## 4. 四模块分权 AI 治理与强制质询门控（`engine/ai_governance/`）

### 4.1 治理原则与架构图

严格遵循六项治理原则：决策越底层越适合高比重调用显式求解器，越往高层定稿越依赖人辨别前提与真实担责；将审查拆分为**数据隔离、目标独立**的 4 个专用模块，避免共享记忆与目标冲突弱化批判力度；对“规则合规”与“对抗式前提证伪”授予**强制质询权**，不授予商业决策硬否决权。

```mermaid
flowchart LR
    DATA["只读输入快照（anchors / assumptions / receipt / edgeLoads / crossings）"] --> M1["知识拓展（参考）"]
    DATA --> M2["异常诊断（参考）"]
    DATA --> M3["规则合规（必答门控）"]
    DATA --> M4["对抗式前提证伪（必答门控）"]
    M1 --> AGG["审查报告聚合与数字一致性护栏"]
    M2 --> AGG
    M3 --> AGG
    M4 --> AGG
    AGG --> GATE["人工逐条回应与签认（无硬否决权）"]
    GATE --> DB["output/layout.db (governance_reviews，绑定 inputHashes)"]
```

- **数据隔离实现要求**：4 个模块各自独立函数入口，仅接收只读不可变输入快照（不含其他模块的输出历史），彼此无共享可变状态、无任何写入 `cases/` 或 `output/workspaces/` 的权限。

### 4.2 四模块职责对照（业务视角 → 工程视角）

下表按“先业务视角讲清定位，再工程视角落到实现”的对照方式界定 4 个治理模块边界。

| 模块与门控级别 | 业务视角（解决什么评审问题） | 工程视角（确定性实现与输入边界） |
| :--- | :--- | :--- |
| **知识拓展**（参考，非必答） | 结合当前车间类型与搬运设备，提供行业常用通道净宽、防振/防火隔离与典型布局改善经验参考 | `knowledge.py`：内置结构化本地规则知识卡片（按 `spaceClass` / `transportMode` 匹配，离线可读，标明“参考建议非强制标准”） |
| **异常诊断**（参考，非必答） | 找出布局里的折返搬运、高负荷走廊、主干道混行交叉和异常数据（如产量或载量疑似漏填） | `diagnosis.py`：消费 `flows`、`edgeLoads`、`crossingConflicts`、`warnings`，生成带定位 ID 与量化数值的异常条目 |
| **规则合规**（**必答门控**） | 逐条列出工位重叠、越界、安全净距不足、通道限宽/断路等客观红线，要求责任人逐项说明整改或豁免理由 | `compliance.py`：直接投影 `receipt.violations` 与 `receipt.unreachableFlows`，每条绑定唯一 `findingId` 与三段式中文说明 |
| **对抗式前提证伪**（**必答门控**） | 站在反方立场专门质疑隐藏前提——比如预算没经正式报价、日均值掩盖尖峰、漏算空托盘回流、搬了工位其实省不下多少叉车工时 | `adversarial.py`：内置 6 条离线确定性证伪规则（见 §4.3）+ 可选插件式 LLM 文本润色（强制过数字护栏） |

### 4.3 内置 6 条离线确定性前提证伪规则

即使完全不配置任何大模型 API，以下 6 条规则也必须稳定执行并输出三段式中文质询（`发现的前提或风险 → 忽视后的业务后果 → 评审前需核实事项`）：

| 规则编码 | 触发条件（精确判定） | 在 `bm_mfg_wh_01` `s02_improved` 上的预期表现 |
| :--- | :--- | :--- |
| `PREMISE_UNAPPROVED_CAPEX` | 对比结论引用了 `assumptions.json` 中 `authorityStatus == "candidate_not_approved"` 的搬迁投资假设 | **命中**（`conceptualRelocationCapex = 120,000 元` 尚未获工程部正式报价） |
| `PREMISE_LONG_PAYBACK` | 候选方案 `paybackYears` 存在且 `> 3.0` 年（阈值可配置） | **命中**（回收期 `14.83 年 > 3.0 年`，质询是否还需叠加在制品削减与安全整改刚性价值） |
| `PREMISE_MISSING_REVERSE_FLOW` | 主锚点 `materialFlowSpecs` 中不含明确返工/废品/空托盘回流标记（名称/编码含 `return`/`rework`/`scrap`/`empty`/`回流`/`空托盘`/`返工`/`废品` 之一且覆盖 `PR` 端到端） | 未命中（`bm_mfg_wh_01` 已含 `flow-ft-01` 空托盘回流）或按实际关键字判定并在单元测试中用删去回流的副本验证必命中 |
| `PREMISE_AVG_MASKS_PEAK` | 情景缺少 `views/des_sim.json`（仅用日均强度或未批准 `conceptualPeakFactor` 评估通道负荷） | **命中**（`s02_improved` 无 `des_sim.json`，提示核实班次到发波峰曲线） |
| `PREMISE_HANDLING_TIME_DOMINATED` | 某设备类型的固定装卸时间 `Σ(F·t_pud)` 占其总搬运工时 `> 70%` | **命中**（`s02` 虽将主力工艺距离砍掉 `45.89%`，但叉车总工时仅下降 `5.25%`，质询是否更该优先优化装卸工装/载具批量） |
| `PREMISE_INCOMPLETE_OPEX_OR_MIXED_TRAFFIC` | 存在 `unreachableFlows > 0` 导致 OPEX 口径不完整，或存在 `forklift`/`agv` 与 `manual_cart`/`pedestrian` 混行交叉边数 `> 0` | 视 `s02` 实际混行边检出情况自动触发（在 `s03` 必命中不可达 OPEX 不完整） |

### 4.4 可选 LLM 适配器与数字一致性护栏

- **默认模式（`deterministic_only`）**：零外网请求，保证在企业内网与自动化回归测试中结果逐位可复现。
- **可选 LLM 增强模式**：仅当环境变量同时提供 `LAYOUT_LLM_BASE_URL`、`LAYOUT_LLM_API_KEY`、`LAYOUT_LLM_MODEL` 时，`llm_adapter.py` 经 `httpx` 调用 OpenAI 兼容接口为 4 个模块生成更自然的中文补充说明，且严格禁止模型自行计算任何数字。
- **数字一致性护栏（`numeric_guard.py`）**：对 LLM 返回的每一段文本执行正则数值抽取，并与关联 `receipt`、`comparison` 及 `edgeLoads` 中的白名单数值集合比对（容差 `0.05` 或相对误差 `0.5%`）；对于 `0–9` 个位数，放行「第 N 项/步/条」等中文序数与无量纲散文计数（如「分 2 步」），但凡紧跟业务/物理计量单位（`台/处/条/段/个/班/年/天/日/小时/分钟/秒/米/平方米/平米/元/万元/倍/次/车次/件/托/吨/千克/公斤/度/%/°/m/m²/㎡/m2/h/hr/s/sec/kg/CNY`）且无「第」前缀的 `0–9` 个位数均须纳入白名单一致性核验。一旦检测到疑似编造或错引数字，**立即丢弃 LLM 文本并自动回退至确定性模板**，同时在审查回执中记录 `llmFallbackReason: "NUMERIC_MISMATCH"`。

### 4.5 强制质询门控与哈希绑定失效规则

- 每次发起审查生成一个 `reviewId`，绑定当前 `receiptId` 与 3 项关键摘要（`anchorSha256`、`assumptionsSha256`、`layout2dViewSha256`），存入 `governance_reviews`。
- 责任人须对所有 `isMandatory = true`（`compliance` 与 `adversarial` 模块）的条目逐一签认回应：选择处置动作（`plan_fix` 计划整改 / `waive_with_evidence` 凭依据豁免 / `accepted_risk` 知悉接受风险），填写回应说明与签认人姓名。
- **门控状态**：
  - `pending`（尚有未回应的必答条目）→ 提示“待完成必答质询”，导出正式评审 HTML 时带“未完成门控签认”醒目水印；
  - `cleared`（全部必答条目已人工回应留痕）→ 放行导出带**签认附录**的正式评审报告；
  - `stale`（后续任一修改改变了 `anchorSha256`、`assumptionsSha256` 或 `layout2dViewSha256`）→ 自动标为“输入已变更，历史签认已过期需复审”，禁止沿用旧签认放行新方案。

---

## 5. 阶段 3 新增 REST API 契约（11 个端点）与 SQLite 增量表

阶段 3 新增 11 个路由（含阶段 3B 拍板保留的只读审查回查接口 #27，全系统接口总数由 16 增至 **27 个**），对阶段 2 既有 16 个接口保持向后兼容、零破坏变更。

下表列出全部新增接口的用途、隔离边界与核心契约。

| # | 方法与路径 | 用途 | 关键请求体 / 参数 | 响应与安全约束 |
| :---: | :--- | :--- | :--- | :--- |
| 17 | `PUT /api/cases/{case_id}/scenarios/{scenario_id}/views/solver_opt` | 校验并保存草稿寻优参数 | 完整 `solver_opt` JSON | 只读基准 `403`；写前过 `validate_view(..., "solver_opt")`（失败 `422`） |
| 18 | `POST /api/cases/{case_id}/scenarios/{scenario_id}/optimize` | 提交异步寻优任务 | 可选 `{ solverOptOverride? }` | 返回 `202` 与 `{ jobId, status: "queued" }`；不修改当前情景 |
| 19 | `GET /api/jobs/{job_id}` | 查询寻优任务状态与 Top-N 候选 | 路径 `job_id` | `{ jobId, status, progress, elapsedSec, candidates[], error }`；每套候选附权威评估 `receipt` 与相对基线差值 |
| 20 | `POST /api/jobs/{job_id}/cancel` | 请求取消运行中寻优任务 | 路径 `job_id` | 置取消标志并返回最新任务状态 |
| 21 | `POST /api/jobs/{job_id}/candidates/{rank}/adopt` | 将指定候选方案采纳为可写草稿 | `{ newScenarioId, scenarioName }` | 落盘 `output/workspaces/`，强制 `candidate_not_approved` + `projected_suggestion` + `simulation`，重算入库回执 |
| 22 | `POST /api/cases/{case_id}/scenarios/{scenario_id}/sensitivity` | 无副作用敏感性压测 | `{ mode, multipliers?, closedEdgeIds?, fleetDelta? }` | 返回矩阵表数据与跳变/断路告警，不写盘不写库 |
| 23 | `POST /api/cases/{case_id}/scenarios/{scenario_id}/congestion` | 高峰通道饱和度与混行交叉评估 | 可选 `{ peakFactorOverride? }` | 返回 `edgeCongestion[]`、`crossingConflicts[]` 与假设来源标识 |
| 24 | `POST /api/cases/{case_id}/scenarios/{scenario_id}/governance/review` | 执行四模块分权治理审查 | 可选 `{ mode: "deterministic_only" \| "llm_assisted" }` | 生成并入库 `reviewId`、4 个隔离模块结果及必答条目清单 |
| 25 | `GET /api/cases/{case_id}/scenarios/{scenario_id}/governance/reviews` | 查询情景历史审查与有效性状态 | 路径 `case_id`、`scenario_id` | 按时间倒序返回审查摘要，自动对比当前哈希实时标注 `isStale` |
| 26 | `POST /api/governance/reviews/{review_id}/acknowledge` | 人工逐条签认回应质询项 | `{ findingId, action, rationale, signerName }` | 记录时间戳与签认内容，全部必答项完成后将门控推进为 `cleared` |
| 27 | `GET /api/governance/reviews/{review_id}` | 按单号读取完整审查回执（含四模块条目与签认记录） | 路径 `review_id` | 只读动态标注 `isStale`；刷新后继续签认，避免重复 POST 覆盖既有签认；未知 ID 返回 `404` |

<details>
<summary>查看技术细节（SQLite 增量表结构与审查回执样例）</summary>

```sql
CREATE TABLE IF NOT EXISTS solver_jobs (
    job_id          TEXT PRIMARY KEY,
    case_id         TEXT NOT NULL,
    scenario_id     TEXT NOT NULL,
    solver_method   TEXT NOT NULL,
    status          TEXT NOT NULL,  -- queued | running | completed | failed | cancelled
    request_payload TEXT NOT NULL,
    result_payload  TEXT,
    error_message   TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS governance_reviews (
    review_id         TEXT PRIMARY KEY,
    case_id           TEXT NOT NULL,
    scenario_id       TEXT NOT NULL,
    receipt_id        TEXT NOT NULL,
    anchor_sha256     TEXT NOT NULL,
    assumptions_sha256 TEXT NOT NULL,
    layout_sha256     TEXT NOT NULL,
    gate_status       TEXT NOT NULL,  -- pending | cleared | stale
    review_mode       TEXT NOT NULL,  -- deterministic_only | llm_assisted
    payload           TEXT NOT NULL,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL
);
```

```json
{
  "reviewId": "rev-20261225-001",
  "gateStatus": "pending",
  "isStale": false,
  "boundHashes": {
    "anchorSha256": "<64-hex>",
    "assumptionsSha256": "<64-hex>",
    "layout2dViewSha256": "<64-hex>"
  },
  "modules": {
    "knowledge": { "isMandatory": false, "findings": [] },
    "diagnosis": { "isMandatory": false, "findings": [] },
    "compliance": { "isMandatory": true, "findings": [] },
    "adversarial": {
      "isMandatory": true,
      "findings": [
        {
          "findingId": "adv-premise-long-payback",
          "ruleCode": "PREMISE_LONG_PAYBACK",
          "businessExplanation": {
            "trigger": "按当前 120,000 元搬迁估算假设，方案静态回收期为 14.83 年，超过 3.0 年参考门槛。",
            "systemAction": "将该项列为定稿前必答质询项，不自动否决方案。",
            "shopfloorHandling": "核实工程部正式搬迁报价，并补充在制品减少、安全整改刚性价值或装卸改善收益后再决定是否立项。"
          },
          "acknowledgment": null
        }
      ]
    }
  }
}
```

</details>

---

## 6. 前端工作台阶段 3 交互升级（`OptimizePage` 与 `GovernancePage`）

保持 `VSMTool` 浅色工程工具风格、全站 CSS 变量令牌、零原生弹窗（Radix `Dialog` / `AlertDialog`）与默认「业务视角」去程序化原则。

- **`OptimizePage.tsx`（升级为 3 个分页签）**：
  1. **自动排布寻优**：查看/在草稿态编辑可移动工位、候选槽位、允许旋转角、权重滑块与限时；点击「开始自动排布」展示运行状态与取消按钮；完成后以卡片并排展示 Top-N 候选方案（主力工艺总距变化、通道效率、年化成本、违约清零状态），支持「采纳为草稿」（弹出命名对话框）并在画布查看。
  2. **敏感性压力测试**：一键运行产量波动扫表（`0.8× / 1.0× / 1.2× / 1.5×`）、主干道封路勾选、设备减配 `-1`，表格上方给出结论导读，高亮标出需求台数跳变与新增断路风险。
  3. **高峰拥堵与交叉冲突**：展示各段通道高峰饱和度横向进度条（绿 `<85%` / 黄 `85%–100%` / 红 `>100%`，并标注是否使用未批准尖峰假设）及混行交叉冲突列表，点击任意行跳回画布并定位高亮对应通道边。
- **`GovernancePage.tsx`（升级为四模块审查与签认台）**：
  - 顶部门控状态横幅：`未审查` / `待逐条回应必答项（X/Y）` / `已签认放行` / `布局已变更，旧签认已过期需复审`。
  - 四个视觉隔离模块卡片：`规则合规（必答）`、`对抗式前提证伪（必答）`、`异常诊断（参考）`、`知识拓展（参考）`。
  - 每张必答卡片按三段式中文展开，右下角「填写回应与签认」弹出 Radix `Dialog`，留存处置动作、理由与签认人；签认完成后支持导出带**「治理质询与人工签认附录」**的自包含 HTML 评审报告。

---

## 7. 阶段 3 分期实施计划（3A / 3B）与双层验收标准

下表将阶段 3 拆分为 3A（引擎与后端）与 3B（前端与收口），每期均独立可测、可审。

| 期次 | 目标与交付范围 | 主要涉及目录 | 完成标准 |
| :--- | :--- | :--- | :--- |
| **阶段 3A** | **求解器、推演引擎、离线四模块治理与 10 个新后端接口**：实现 `compute_crossings`、`optimizer.py`（CP-SAT + SA/TS + 权威复核）、`sensitivity.py`、`engine/ai_governance/`（4 模块 + 6 条证伪规则 + 数字护栏 + 可选 LLM 适配器）、`solver_jobs` 与 `governance_reviews` 表、`web/api/` 新增 10 个端点与 HTML 签认附录扩展 | `engine/solvers/`、`engine/ai_governance/`、`engine/storage/`、`engine/exporters/`、`web/api/`、`tests/` | 新增 `test_optimizer.py`、`test_sensitivity.py`、`test_ai_governance.py` 及 API 扩充测试；全量 `pytest` 与 `ruff` 全绿；冻结基准零改动 |
| **阶段 3B** | **工作台页面升级与端到端实测收口**：升级 `OptimizePage.tsx`（三页签）与 `GovernancePage.tsx`（四模块签认台）、补登记只读审查回查接口 `#27`（全系统 27 个业务接口）、导出按钮接入签认状态、业务/工程双视角脱敏复核、`1440×900` 桌面截图留档至 `docs/evidence/stage3-verification.md` | `web/api/routers/governance.py`、`web/ui/src/pages/`、`web/ui/src/api/`、`web/ui/src/components/`、`docs/evidence/` | `vitest` + `tsc --noEmit && vite build` 零错误，8 条验收标准全部通过 |

### 7.1 阶段 3 必过验收标准（8 条，业务与工程双层对照）

1. **自动排布达标与复现（CP-SAT）**：业务侧在现状方案或已补齐接入点的通道图上一键寻优，均能得到 0 违约、0 断路且距离更短的合法排布，且系统不会擅自删改既有绕行约束；工程侧 `qap_cp_sat` 运行 `s02_improved/views/solver_opt.json` 在 `< 5s` 内求出可行解：`s01_baseline` 起点下 `TVD_actual(PR) <= 4,218.73 m/日`（两次运行逐位一致），`s02_improved` 通道图起点下求得完全一致槽位指派与 `TVD_actual(PR) = 3,160.0 m/日`。
2. **权威复核与草稿隔离**：业务侧采纳的候选排法明确标为“未批准草稿”且不覆盖现状；工程侧每个候选均经 `evaluate_scenario()` 复核，采纳仅写入 `output/workspaces/`，基准 9 份 JSON SHA-256 零变动。
3. **敏感性压测与拥堵准确性**：业务侧封住 `e-door` 不影响叉车流线但阻断仅能走窄门的手推车绕行，产量放大可准确露出台数跳变；工程侧 `sensitivity.py` 无写盘副作用，饱和度公式与回退假设标记正确。
4. **混行交叉指标生效**：业务侧能直观看到叉车与手推车混行的走廊清单及纯叉车双向对冲通道；工程侧 `compute_crossings` 精确识别人车混行边（`s01` 的 `e-em-qa` 与 `s02` 的 `e-wash-em`、`e-em-asm`、`e-asm-qa`）及纯叉车逆流边（如 `e-wm-mn1`），且均非零。
5. **离线前提证伪命中**：业务侧在未联网条件下对 `s02_improved` 发起审查，系统自动指出“搬迁费未正式报价”“回收期 14.83 年偏长”“缺少高峰仿真参数”“叉车装卸时间占比高导致距离省 45.89% 而工时仅省 5.25%”；工程侧 `PREMISE_UNAPPROVED_CAPEX`、`PREMISE_LONG_PAYBACK`、`PREMISE_AVG_MASKS_PEAK`、`PREMISE_HANDLING_TIME_DOMINATED` 稳定命中（删去回流流线的副本稳定命中 `PREMISE_MISSING_REVERSE_FLOW`）。
6. **数字一致性护栏与只读防篡改**：业务侧报告中不会出现大模型编造的距离或金额；工程侧单元测试模拟 LLM 返回错误数字（如把 `3160` 改为 `2800`）时 `numeric_guard` 触发拦截并回退确定性模板，且 4 个治理模块无写盘能力。
7. **必答门控与哈希过期失效**：业务侧未完成必答回应时状态为待签认，逐条填完理由签认后放行并可导出带签认附录的 HTML 报告，一旦回头拖动工位改了布局，旧签认自动作废需复审；工程侧 `governance_reviews` 状态按 `pending → cleared → stale` 准确迁移。
8. **全量回归与桌面实测证据**：后端 `pytest` 与 `ruff check engine web scripts tests` 零错误；前端 `npm test`、`npm run build` 零错误、静态零原生弹窗与组件硬编码 `#hex`；完成 `1440×900` 浏览器全流程截图并留档 `docs/evidence/stage3-verification.md`。
