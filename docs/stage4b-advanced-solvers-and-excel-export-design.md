# 可选 Gurobi 后端与 Analytic Solver / Hexaly 求解工作簿设计（阶段 4B）

- 文档版本：`v0.2`
- 更新日期：`2026-12-26`
- 修订说明：按阶段 4B-1 复审裁决，为 `#37 POST .../import/hexaly-excel` 增补可选表单字段 `solverOptOverride`（支持对不含 `views/solver_opt.json` 的情景如 `s01_baseline` 完成导出与回传闭环）。
- 上游依据：[stage3-optimization-and-governance-design.md](stage3-optimization-and-governance-design.md)（v0.4）、[stage4a-case-authoring-and-import-design.md](stage4a-case-authoring-and-import-design.md)（v0.1）
- 实盘与知识依据：`docs/hex/StockPortfolioOptimization(Opt)_COM.xlsx`、`docs/hex/库存优化标准工具_Ch7-8-9-11.xlsx`（隐藏定义名 XML 解剖）及本机实测 `gurobipy 12.0.0`
- 冻结契约依赖：`profiles/schemas/views/solver_opt.schema.json`、`profiles/schemas/views/layout_2d.schema.json`、`profiles/schemas/bundles/calculation_receipt.schema.json`（阶段 4B **零 Schema 变更**）

---

## 1. 背景、核心冲突与范围边界

### 1.1 四步认知框架

- **背景与目标**：阶段 0–4A 已全部封版（`HEAD = 214af76`，后端 34 个 REST 接口、前端 47 项单测、阶段 1–4A 全量验证均通过），平台已具备新建案例、Excel/`CDM_UNS` 导数、底图校准建廊、确定性算账、自动寻优、敏感性压测与四模块签认治理闭环。阶段 4B 旨在把用户已采购的两套商业求解资产——**Python 原生 Gurobi 12** 与 **Analytic Solver V2026 Q4（Hexaly 引擎）**——以**零侵入外挂**方式接入平台。
- **核心冲突（两难边界）**：一是内置开源 OR-Tools CP-SAT 在 3–10 个工位改造中秒级证明最优，但在 10–20 个强耦合工位上缺乏多核加速与工业级 MIQP 割平面，而强行绑定商业求解器又会破坏无授权电脑的离线运行能力；二是高管与评审团队习惯在 Excel 中亲眼核对公式并手改排法，但直接把海量 0–1 大 M 约束搬进 Excel 会让 Hexaly 退化卡顿甚至因缺少显式变量边界导致假性不收敛。
- **直觉解法**：把两套商业能力各放在最合适的位置——①在 Python 引擎中提供**动态探测的可选 Gurobi 后端**（有授权时支撑中大规模精确下界与最优性间隙证明，无授权时透明回退 OR-Tools CP-SAT）；②在导出器中提供**面向 Analytic Solver Hexaly 的紧凑查表 Excel 编译器**（每个可移动工位仅 1 个整数决策格 + `INDEX` 查预计算避障距离/冲突表 + 写入经实盘确认的隐藏设置项），求解结果经极简回传表导回平台走阶段 1 权威复核与治理签认。
- **本机依赖核验（已实测）**：Python 3.12 已安装 `gurobipy 12.0.0`（最小求解实测通过，授权有效）、`ortools`、`highspy` 与 `openpyxl`；**不新增任何强制第三方依赖**。

### 1.2 范围边界与零破坏约束

下表划分阶段 4B 实施范围与非实施边界，确保所有商业求解能力均保持可插拔、零绑定。

| 能力域 | 阶段 4B 实施范围 | 不纳入阶段 4B |
| :--- | :--- | :--- |
| **Gurobi 可选后端** | 新增 `engine/solvers/gurobi_solver.py`；在既有 `qap_mip` 枚举下按 `mipBackend: "auto" \| "gurobi" \| "ortools"` 调度，无授权/缺包自动回退 CP-SAT | 强依赖 `gurobipy`（未安装环境仍须全绿运行）；无槽位连续二维矩形排布 |
| **Hexaly Excel 导出器** | 新增 `engine/exporters/hexaly_excel_exporter.py`，复用 `AssignmentModel` 生成 6 页签紧凑查表 `.xlsx` 并写入 Analytic Solver 隐藏定义名（`solver_eng=15`、`solver_ntr=2` 等） | VBA 宏、直连 RASON 云端 API、非标临时约束的在线 AI 自动写公式 |
| **Excel 排布回传草稿** | 新增 `engine/parsers/hexaly_excel_importer.py`，两阶段预检与回传 `[roleId, slotId, rotationDeg]`，强制过阶段 1 权威复核并落盘为未批准草稿 | 直接信任 Excel 里的指标数字替代引擎权威回执 |
| **前端工作台集成** | 在 `OptimizePage.tsx` 最小增量展示 Gurobi 可用状态与最优性间隙（`bestBound` / `mipGap`），并提供「导出 Hexaly 求解工作簿」与「回传 Excel 候选排布」弹窗 | 重写既有画布或新增独立模块页 |
| **冻结资产边界** | `profiles/schemas/` 19 份 Schema、`cases/benchmarks/bm_mfg_wh_01/` 9 份 JSON、`docs/pdf/`、`data/raw/` 全程只读零修改 | — |

---

## 2. 可选 Python Gurobi 求解后端（`engine/solvers/gurobi_solver.py`）

### 2.1 动态探测与零侵入调度

不修改冻结的 `solver_opt.schema.json`（保留 `solverMethod` 既有四值：`qap_cp_sat` / `qap_mip` / `tabu_search` / `simulated_annealing`）：
- 新增纯函数 `probe_gurobi() -> dict[str, Any]`：动态执行 `import gurobipy` 并以极小哑模型探测授权可用性，返回 `{ available, version, reason }`（如缺包返回 `GUROBI_NOT_INSTALLED`，授权过期/缺失返回 `GUROBI_LICENSE_ERROR`）；进程内缓存探测结果，避免重复初始化开销。
- 在 `optimizer.optimize()` 中新增可选关键字参数 `mip_backend: str = "auto"`（`"auto" | "gurobi" | "ortools"`）与 `gurobi_threads: int = 1`：
  - 当 `solverMethod == "qap_mip"` 且 `mip_backend in ("auto", "gurobi")`，若 `probe_gurobi()["available"]` 为真则路由至 `gurobi_solver.solve_qap_gurobi()`；
  - 否则（无授权、缺包或显式指定 `"ortools"`）自动回退至现有 OR-Tools CP-SAT 线性模型，并在 `solver_stats` 中记录 `backend: "ortools_cp_sat_fallback"` 与 `fallbackReason`。

### 2.2 双模式建模（MIQP 压缩 vs. 精确线性化）

为同时兼顾“含混行交叉惩罚时与权威分逐位一致”和“纯距离/工时/搬迁场景下发挥 Gurobi 原生 MIQP 优势”，建模策略按权重自动选择：

| 条件 | 建模方式 | 约束与目标说明 |
| :--- | :--- | :--- |
| **`objectiveWeights.crossings > 0`** | **线性化 MILP** | 与 `_solve_cp_sat` 完全同构：引入两端可移动 `y` 变量及通道边混行/逆流布尔指示变量，确保代理分与权威复核分逐位一致 |
| **`objectiveWeights.crossings == 0`** | **原生二次整数规划（MIQP）** | 直接在目标函数中写入二次项 $x_{i,s_1,r_1} \cdot x_{j,s_2,r_2}$，免去展开海量 `y` 辅助变量，交由 Gurobi 内部线性化/割平面与分支定界加速 |

### 2.3 确定性、可取消与质量诊断输出

- **参数设置**：`OutputFlag = 0`、`Seed = 42`、`TimeLimit = remaining`、`Threads = max(1, int(gurobi_threads))`（默认 `1` 保障逐位可复现；大算例可由用户显式设为 `0` 启用多核并行并提示“多核模式下次优解可能略有差异”）。
- **中断与 Top-N**：通过 Gurobi `callback` 在 `MIPSOL` / `MIP` 节点定期检查 `cancel_event.is_set()` 并调用 `model.terminate()`；每轮求得可行解后添加 no-good 排除割 `sum(x[selected]) <= len(selected) - 1` 循环提取最多 `topN` 个互异可行解。
- **质量证明字段**：在 `solver_stats["rounds"]` 中逐轮记录 `status`、`objective`、`bestBound`、`mipGap`、`nodeCount`、`wallTimeSec`（`bestBound` 与 `mipGap` 即可回答“当前解离理论最优最多差多少”）。
- **权威复核不变量**：与阶段 3 严格一致——每套 Gurobi 候选解返回前**必须**再次调用 `evaluate_scenario()` 执行权威几何、避障寻路、混行冲突与回执 Schema 校验。

---

## 3. Analytic Solver / Hexaly 确定性 Excel 求解工作簿编译器

新增模块：`engine/exporters/hexaly_excel_exporter.py`（依赖已预装的 `openpyxl`，纯离线确定性生成，**零 VBA 宏、零 AI 依赖**）。

### 3.1 为什么采用“紧凑整数查表”而非“大 M 线性化”

结合 `docs/hex/` 实盘文件与既有实测经验，在 Excel 中驱动 Analytic Solver 的 Hexaly 引擎必须规避三类陷阱：
1. **规避大 M 线性化膨胀**：大 M 松弛极弱且产生海量 0–1 变量，Excel 版 Hexaly 极易提前停在局部差解。改为**每个可移动工位仅 1 个整数决策变量 `opt_idx[i] ∈ [1..K_i]`**，代表选第几个“候选槽位 + 允许朝向”组合。
2. **显式写入上下界与关闭自动转换**：Analytic Solver 变量默认范围为 `±1e30`，不设显式上下界会导致 Hexaly 报“目标值不收敛”；同时必须设置 `Transformation = Never`（`solver_ntr = 2`），让 PSI 原样把 `INDEX`/`COUNTIF` 查表公式以“原生函数树”交给 Hexaly，避免被强行转回大 M 线性化。
3. **不依赖 `alldifferent` 编号**：同槽位不同朝向（例如 `slot-e-n1 @ 0°` 与 `slot-e-n1 @ 180°`）的选项索引不同，单靠 `alldifferent` 拦不住同槽撞车。统一对每个物理槽位写标准公式 `=COUNTIF(所选槽位ID区, 当前槽位ID) <= 1`（`solver_rel = 1`），既精确又跨版本兼容。

### 3.2 6 页签工作簿结构

下表定义导出 `.xlsx` 的 6 个中文页签职责、数据来源与核心公式（所有表格均冻结表头、配业务说明与浅色工程风配色）。

| 页签名称 | 业务视角（给谁看、干什么） | 工程视角（内容与动态公式） |
| :--- | :--- | :--- |
| `1_高管看板与决策` | 高管与工程师主界面：改决策格即时看账、一键点 Optimize 用 Hexaly 求解 | 顶部汇总区（目标总分、主力工艺总距、全类总距、总搬运工时、搬迁惩罚、约束违规计数、相对起点节降%）；决策区（每个可移动工位 1 格 `opt_idx` + 上界 `K_i` + 中文回显所选槽位/朝向/坐标 + `INDEX` 搬迁惩罚）；约束检查区（槽位重复数 `=0`、两两硬冲突数 `=0`、不可达流线数 `=0`、每工位 `1 <= opt_idx <= K_i` 与整数）；权重参数区（可按需调权重）；附「使用与防热启动提示」（提醒打开正版 Excel + 启用 AS 加载项；对比测试前先将决策格重置为初始选项） |
| `2_流线算账明细` | 透明核验每条搬运线的路程、用时与工时 | 逐条列出全部流线；起点/终点皆固定者填常数距离，涉及可移动端点者用 `INDEX` 查 `4_预计算距离矩阵` 与 `5_可达与冲突底表`；逐行计算周期强度、实际搬运距离、单趟耗时与日搬运工时（与 `metrics.py` 同公式） |
| `3_可行选项清单` | 查看每个可移动工位合法候选槽位与朝向明细 | 直接导出 `AssignmentModel.options`，含 `(globalOptId, roleId, roleName, localOptIdx, slotId, rotationDeg, posX, posY, isRelocated, relocationPenalty)` |
| `4_预计算距离矩阵` | 后台底表（弱化灰底）：全部合法选项组合间的真实避障距离 | 由 `routing.py` 离线预计算，保证不穿墙、遵守限宽/限高与必经途经点；仅针对含至少一个可移动端点的流线建紧凑子表（避免全量空膨胀） |
| `5_可达与冲突底表` | 后台底表：两两压脚/净距冲突表 + 流线不可达标记表 | 导出 `AssignmentModel.conflicts`（成对冲突行）与不可达标记，供 `1_高管看板与决策` 用 `SUMPRODUCT` 汇总冲突总数 `= 0` |
| `6_回传导入表` | 求解完后原样导回 Layout 平台建草稿的标准化回执页 | 隐藏或固定元数据块（`sourceCaseId`、`sourceScenarioId`、`anchorSha256`、`layout2dViewSha256`、`exportedAt`、`solverMethodHint`）+ 极简排布结果表（`roleId`、`roleName`、`slotId`、`rotationDeg`，由 `1_高管看板与决策` 公式实时联动，求解完直接保存上传即可） |

### 3.3 Analytic Solver 隐藏定义名注入规范（经 `docs/hex/` 实盘确认）

导出器在 `xl/workbook.xml` 的 `definedNames` 中为 `1_高管看板与决策`（`localSheetId=0`）写入以下隐藏定义名（`hidden="1"`）：

| 隐藏定义名 | 写入值 | 说明 |
| :--- | :--- | :--- |
| `solver_eng` | `15` | **Hexaly Multi-Purpose Solver Engine**（已实盘验证） |
| `solver_ver` | `17` | Analytic Solver V2026 模型定义版本（已实盘验证） |
| `solver_typ` | `2` | 最小化目标函数（已实盘验证） |
| `solver_lin` | `2` | 非光滑/非线性求解模式（已实盘验证） |
| `solver_ntr` | `2` | `Transformation = Never`（禁止强行大 M 线性化，已双样本验证） |
| `solver_opt` | `'1_高管看板与决策'!$C$<objRow>` | 加权综合目标单元格 |
| `solver_adj` | `'1_高管看板与决策'!$D$<startRow>:$D$<endRow>` | 紧凑 $N$ 个整数决策单元格区 |
| `solver_mni` | `max(60, int(time_limit_sec))` | 无改善耐心时间上限（秒，避免默认 30 秒过早收敛） |
| `solver_tim` | `int(time_limit_sec)` | 硬求解时间上限（秒） |
| `solver_neg` | `1` | 非负变量默认标记 |
| `solver_num` | 约束总条数 | 覆盖下述全部 `solver_lhsK / solver_relK / solver_rhsK` |
| `solver_relK` 编码 | `1`=`<=`、`2`=`=`、`3`=`>=`、`4`=`int` | `2`/`3` 已实盘验证；`1`/`4` 为 Frontline 通用标准编码（在 `tests/` 核验 XML 结构，并提示用户首次在 Excel 打开后点 Optimize 实测确认） |
| `hexaly_sur_limit` | `0` | 代理模型关闭（不涉及外部黑箱函数） |

> **openpyxl 兼容性实现注意点**：`openpyxl` 写出的 `workbook.xml` 需确保局部作用域 `<definedName name="..." localSheetId="0" hidden="1">` 正确落盘（使用 `openpyxl.workbook.defined_name.DefinedName(..., localSheetId=0, hidden=True)`，并在单测中直接用 `zipfile + ElementTree` 解析最终 `.xlsx` 二进制验证每个标签的属性与值）。

### 3.4 已知能力边界声明

- **Excel 版 Hexaly 不计算混行/逆流交叉动态惩罚**：在 Excel 表格内逐边展开混行/逆流会使工作簿体量与求值耗时大幅膨胀。因此导出工作簿聚焦优化 `TVD_actual`、`handlingHours` 与 `relocationPenalty`（若原 `objectiveWeights.crossings > 0`，在看板显著提示「混行/逆流交叉冲突将在回传 Layout 平台复核时精确计算」）。
- **必须使用正版 Microsoft Excel + Analytic Solver COM 加载项**才可点击求解（WPS 或纯 LibreOffice 仅可浏览静态数字与修改公式）；**不会触及 Hexaly 原生 `list()`/`interval()` 变量，也不输出强对偶下界/影子价格**。

---

## 4. Excel 排布回传与阶段 1 权威复核（`engine/parsers/hexaly_excel_importer.py`）

- **两阶段流程**：沿用阶段 4A 模式，`dryRun=true` 只读预检零写盘，`dryRun=false` 通过后落盘为 `output/workspaces/<case_id>/scenarios/<newScenarioId>/` 草稿情景。
- **双路径读值（兼容未重新保存缓存值的 `.xlsx`）**：
  - 优先从 `6_回传导入表` 读取 `[roleId, slotId, rotationDeg]`（`data_only=True`）；
  - 若公式缓存为空（例如用户用脚本改了决策格但未在 Excel 触发重算），回退读取 `1_高管看板与决策` 的整数决策格 `opt_idx[i]`，结合 `3_可行选项清单` 精确还原 `(roleId, slotId, rotationDeg)`。
- **来源哈希与一致性校验**：核对 `6_回传导入表` 中的 `sourceCaseId`、`sourceScenarioId`、`anchorSha256`、`layout2dViewSha256` 与当前情景；若输入已发生变更，输出 `warning`（`SOURCE_HASH_MISMATCH`）提醒用户复核；核对全部可移动工位均存在合法槽位与允许朝向、无缺失与重复工位。
- **强制阶段 1 权威复核与草稿隔离**：
  - 按回传排布生成内存 `layout_2d`，通过 `validate_view(..., "layout_2d")`；
  - 强制调用 `evaluate_scenario()` 与 `compute_crossings()` 计算权威距离、工时、OPEX、硬违约、不可达流线与混行/逆流冲突，**绝不直接采用 Excel 自算指标**；
  - 落盘 `scenario.yaml` 强制标记 `authorityStatus: "candidate_not_approved"`、`temporalGroup: "projected_suggestion"`、`dataOrigin: "simulation"`，并记录 `parentScenarioId` 与 `importSource: "hexaly_excel"`；绝不覆盖基准或既有情景。

---

## 5. 阶段 4B 新增 REST API 契约（3 个端点，全系统 34 → 37 个）

保持既有 **34 个**业务接口向后兼容、零破坏变更（仅在 `#18 POST .../optimize` 请求体 `OptimizeRequest` 中追加两个默认可选字段 `mipBackend` 与 `gurobiThreads`）。

下表列出阶段 4B 新增的 3 个端点及安全约束。

| # | 方法与路径 | 用途 | 关键请求体 / 参数 | 响应与安全约束 |
| :---: | :--- | :--- | :--- | :--- |
| 35 | `GET /api/solvers/capabilities` | 探测当前运行环境各求解后端可用性 | 无 | 返回 `{ cpSat: {available: true}, gurobi: {available, version, reason}, localSearch: {available: true}, hexalyExcelExport: {available: true} }` |
| 36 | `POST /api/cases/{case_id}/scenarios/{scenario_id}/export/hexaly-excel` | 导出 Analytic Solver / Hexaly 6 页签 `.xlsx` | 可选 `{ solverOptOverride?, maxNoImproveSec?, timeLimitSec? }` | 返回 `.xlsx` 二进制流（`Content-Disposition: attachment`）；缺少 `solver_opt` 返回 `422 SOLVER_OPT_MISSING`；零写盘副作用 |
| 37 | `POST /api/cases/{case_id}/scenarios/{scenario_id}/import/hexaly-excel` | 回传已求解 `.xlsx`（预检或采纳为草稿） | `multipart/form-data`：`file`、`dryRun`（默认 `true`）、`newScenarioId?`、`scenarioName?`、`solverOptOverride?`（JSON 字符串，经 `validate_view(..., "solver_opt")` 校验） | 限 `.xlsx` 且 `≤ 10 MB`；`dryRun=true` 零写盘返回权威复核指标、违约与对比差值；`dryRun=false` 落盘 `output/workspaces/`（非法 JSON `400`、重名 `409`、校验失败 `422`、成功 `201`） |

---

## 6. 前端工作台最小增量集成（阶段 4B-2）

在既有 [OptimizePage.tsx](../web/ui/src/pages/OptimizePage.tsx) 中保持浅色工程风、零原生弹窗与默认业务视角去程序化原则：
1. **求解引擎能力状态**：调用 `GET /api/solvers/capabilities`，当选择精确整数规划（`qap_mip`）时展示当前后端（Gurobi 12 可用 / 自动回退内置开源求解器），并允许可选「启用多核加速」（仅 Gurobi 可用时显示，附“多核模式下次优解可能略有波动”提示）；结果卡片补充「理论下界 / 最优性间隙」展示（仅后端返回时渲染）。
2. **「导出 Hexaly 求解工作簿」按钮**：在寻优设置区右侧提供导出按钮，下载后给出简短提示（须用正版 Microsoft Excel 启用 Analytic Solver 加载项打开，点 Optimize 即可运行；求解完直接保存后通过旁侧按钮回传）。
3. **「回传 Excel 候选排布」弹窗（Radix `Dialog`）**：上传 `.xlsx` → 先执行预检（`dryRun=true`）展示引擎权威复核的搬运距离、工时、年化成本、违约清零状态、混行冲突数与哈希核对告警 → 填写草稿情景名点击「采纳为草稿」落盘并跳回画布查看。

---

## 7. 分期实施计划（4B-1 / 4B-2）与双层验收标准

| 期次 | 目标与交付范围 | 主要涉及目录 | 完成标准 |
| :--- | :--- | :--- | :--- |
| **阶段 4B-1** | **Gurobi 后端、Hexaly Excel 编译器、回传解析器与 3 个新接口**：实现 `gurobi_solver.py`、`hexaly_excel_exporter.py`、`hexaly_excel_importer.py`、扩展 `optimizer.py` 与 `OptimizeRequest`、新增路由模块 `web/api/routers/advanced_solvers.py`（#35–#37）及全量后端单测 | `engine/solvers/`、`engine/exporters/`、`engine/parsers/`、`web/api/`、`tests/` | 新增 `test_gurobi_solver.py`、`test_hexaly_excel.py` 及 API 扩充测试；全量 `pytest` 与 `ruff` 全绿；冻结基准零改动 |
| **阶段 4B-2** | **前端 `OptimizePage` 增量集成与桌面端实测收口**：接入 `#35–#37`、展示 Gurobi 状态/最优性间隙、支持一键导出与回传预检弹窗、业务/工程双视角脱敏与 `1440×900` 端到端留档 `docs/evidence/stage4b-verification.md` | `web/ui/src/api/`、`web/ui/src/pages/`、`web/ui/src/components/`、`docs/evidence/` | `vitest` + `tsc --noEmit && vite build` 零错误，6 条验收标准全部通过 |

### 7.1 阶段 4B 必过验收标准（6 条，业务与工程双层对照）

1. **Gurobi 双基准与自动回退**：业务侧在有授权电脑上运行可得到与内置开源求解器一致的最优排布并看到最优性间隙，无授权电脑也不会报错；工程侧 `gurobi` 模式在 `bm_mfg_wh_01` 上 `s01` 起点 `TVD_actual(PR) = 4,218.7259`、`s02` 起点 `= 3,160.0`（均 `< 5s`，`mipGap ≈ 0.0`），模拟缺包/无授权时 `auto` 平稳回退 CP-SAT 并标注 `fallbackReason`。
2. **原生 MIQP 与线性化双分支一致**：业务侧关闭交叉权重时仍能算出精确搬运最优解；工程侧 `crossings == 0` 走原生二次项、`crossings > 0` 走线性化 MILP，二者与暴力枚举/权威复核分均逐位一致。
3. **Hexaly Excel 编译器结构完备**：业务侧导出的 6 页签工作簿用 Excel 打开即可看到清晰的中文看板、决策格、距离表和回传页，且无需手工挑选 Hexaly 引擎；工程侧 XML 解析验证 `xl/workbook.xml` 含 `solver_eng=15`、`solver_ver=17`、`solver_typ=2`、`solver_lin=2`、`solver_ntr=2`、`solver_opt`、`solver_adj`、`solver_num`、显式上下界与整数约束、`COUNTIF <= 1` 槽位互斥、`solver_mni`、`solver_tim`、`hexaly_sur_limit=0`。
4. **Hexaly Excel 往返复核一致**：业务侧在导出的 Excel 里改好最优排法再导回平台，能直接建出“未批准草稿”且所有 KPI 和混行冲突以平台为准；工程侧用 `openpyxl` 将 `opt_idx` 改为最优值并回传，`dryRun=true` 零写盘且权威复核 `TVD_actual(PR)` 精确匹配 `4,218.7259`（`s01`）/ `3,160.0`（`s02`），源哈希失配触发 `SOURCE_HASH_MISMATCH` 告警，`dryRun=false` 仅写入 `output/workspaces/`。
5. **接口与安全边界**：业务侧导出不改原方案、回传重名或改到只读基准均被拦截；工程侧业务接口清点 **34 → 37 个**（含 `/api/health` 共 38 条），非法扩展名/超 10 MB/缺 `solver_opt`/重名分别返回 `400`/`413`/`422`/`409`，基准 9 份 JSON SHA-256 零变动。
6. **全量回归与桌面实测**：后端 `pytest` + `ruff` 全绿，前端 `vitest` + `npm run build` 零错误、默认业务视角零技术标识泄漏、控制台 0 error，留档 `docs/evidence/stage4b-verification.md`。
