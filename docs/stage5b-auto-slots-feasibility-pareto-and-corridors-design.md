# 自动候选槽位、可行域、预算 Pareto 与备选走廊联合寻优设计（阶段 5B）

- 文档版本：`v0.1`（**定版草案，待评审后按 5B-1 / 5B-2 分期实施**）
- 更新日期：`2026-12-27`
- 基线版本：`HEAD = 2f46c24`（业务 REST 接口 **43 条** + `/api/health` 共 44 条；后端 `271 passed`、前端 `192 passed`）
- 状态：**仅设计文档，未实施、未提交、未推送**；本文件不改动任何代码与冻结资产
- 上游依据：[data-contract-and-views.md](data-contract-and-views.md)、[metrics-and-routing-spec.md](metrics-and-routing-spec.md)、[stage3-optimization-and-governance-design.md](stage3-optimization-and-governance-design.md)（v0.4）、[stage4b-advanced-solvers-and-excel-export-design.md](stage4b-advanced-solvers-and-excel-export-design.md)（v0.2）、[stage5a-dxf-export-instant-economics-and-matrix-design.md](stage5a-dxf-export-instant-economics-and-matrix-design.md)（v0.1）、[Layout-Feature_Codex.md](Layout-Feature_Codex.md)
- 契约承诺：**零 Schema 变更**。`profiles/schemas/` 19 份 JSON Schema 与 `cases/benchmarks/bm_mfg_wh_01/` 9 份基准 JSON 保持原样；自动生成槽位直接输出符合 `views/solver_opt.schema.json` 的结构，预算与备选走廊作为运行时寻优请求参数传入，采纳落盘时仅将开启的走廊合并写入新草稿 `views/layout_2d.json` 并过 `validate_view()` 门禁

---

## 1. 背景、目标与非目标

### 1.1 现状痛点与本阶段目标

在阶段 0–5A 完成后，平台已具备确定性寻路、Gurobi/CP-SAT 寻优、Hexaly 工作簿往返、DXF 双向读写与拖拽算账，但 IE 工程师在做老厂改造方案时仍面对四个明显瓶颈：

| 支柱 | 解决的业务痛点 | 工程落点 |
| --- | --- | --- |
| **支柱一：自动候选槽位采样器** | 此前必须人工手填每个候选槽位的坐标、宽高与能力标签，工位一多极难起步 | 新增 `engine/solvers/slot_generator.py` + `#44 POST .../solver/generate-slots` |
| **支柱二：拖拽红绿可行域与一键吸附** | 拖动工位时只能先松手再看是否撞墙/超净距，反复试错效率低 | 新增 `engine/solvers/feasibility.py` + `#45 POST .../feasibility-map` + 画布可行域图层 |
| **支柱三：预算折中（ε-约束 Pareto）** | 单一加权目标只给一套解，管理层看不到「零投入 / 低投入快回本 / 综合平衡 / 极低距离」的取舍曲线 | 扩展 `optimizer.py` / `gurobi_solver.py` 预算约束 + `engine/solvers/pareto.py` + `#46 POST .../optimize/pareto` |
| **支柱四：离散备选走廊开关（模式 C）** | 固定通道图无法回答「如果多开 1–2 条横向通道，能省多少搬运成本、值不值得修」 | `#46` 联合枚举至多 5 条备选走廊子集，采纳时由 `#21` 合并写入新草稿 `layout_2d.json` |

### 1.2 非目标（本阶段明确不做）

| 不做 | 原因 |
| --- | --- |
| **连续空间 + 通道全自由联合寻优（模式 D）** | 属高度非凸 MINLP，超过 10 个工位即难收敛且易生怪异不可施工通道；改用「至多 5 条预设离散备选走廊 0-1 开关 + 精确指派」替代 |
| **黑盒 U/L/S/鱼骨布局自动生成** | 真实老厂遍布立柱、隔墙与门洞，纯理论模板硬套极易处处冲突 |
| **连续车辆扫掠包络与倒车运动学** | 涉及 Reeds-Shepp 曲线与扫掠碰撞，开发量大且在早期布局阶段边际收益偏低 |
| **修改 19 份冻结 Schema 或基准算例** | 所有新增参数均走接口请求体或生成合法既有视图，保障历史案例与回执完全向后兼容 |

---

## 2. 支柱一：确定性自动候选槽位采样器

### 2.1 空间扣除与三种采样策略

全部几何计算纯 Python 确定性实现，直接复用 [geometry.py](file:///c:/AI/Layout/engine/solvers/geometry.py)，**零第三方几何重依赖**。

1. **空间扣除对象**（从 `floorBoundary` 内扣除，天然兼容 L 型等非矩形厂房）：
   - 全部 `obstacles`（含 `blocksRouting=false` 的禁行区与护栏）；
   - 全部**固定工位**（不在 `movableRoleIds` 中的已放置工位，或 `isLocked=true` 的工位）；
   - 全部走廊安全包络（沿每条通道中心线按 `widthM / 2 + aisleClearanceM` 双侧展开为矩形禁占带，`aisleClearanceM` 默认 `0.2 m`）。
2. **三种可组合采样策略**：
   - `keep_current`（默认开启）：自动将每个可移动工位的当前落位纳入候选槽位，确保「零搬迁现状解」始终可行；
   - `aisle_adjacent`（推荐默认）：沿每条通道两侧法向偏移 `widthM / 2 + aisleClearanceM + halfDepth`、按 `stepM`（默认 `2.0 m`，合法范围 `0.5–5.0 m`）确定性采样，天然使工位端口紧邻走廊；
   - `grid`：在厂房包围盒内按 `stepM`（默认 `2.0 m`，合法范围 `0.5–5.0 m`）做正交网格采样。
3. **确定性初筛与去重规则**：
   - 对每个候选中心点，逐一检验 `movableRoleIds` × `allowedRotationsDeg`：
     1. 轮廓完全位于 `floorBoundary` 内（`polygon_inside`）；
     2. 与所有障碍及固定工位交集面积 `≤ 1e-6 m²`；
     3. 不与任何走廊安全包络重叠；
     4. 满足全部针对固定工位的 `hard_gate` 净距规则；
     5. 当 `requireAisleAccess=true`（默认）时，至少 1 个 I/O 端口可无穿墙接入走廊图。
   - 仅保留至少对 1 个可移动工位合法的点；按 `(x, y)` 升序确定性排序，以 `minSlotSpacingM`（默认 `1.5 m`）贪心去重（`keep_current` 原位槽位优先保留），并受 `maxSlots` 上限保护（默认 `24`，上限 `60`，防止 QAP 组合规模失控）。
   - 槽位外包尺寸 `maxWidthM / maxLengthM` 取该点实际合法可移动工位外包尺寸的最大值；`allowedCapabilities` 取该点实际合法工位能力标签并集（无标签要求时留空不限制）。

### 2.2 零契约破坏输出

- 直接输出通过 `validate_view(..., "solver_opt")` 校验的 `candidateSlots[]`（原位槽位命名为 `slot-orig-01..`，自动采样命名为 `slot-auto-01..`）；
- 同步返回 `stats`（采样总数、保留槽位数、原位槽位数）与 `excludedReasons` 分类计数（`outOfBounds`、`obstacleCollision`、`fixedStationOverlap`、`aisleOverlap`、`hardGateDistance`、`noAisleAccess`、`deduped`）；
- 前端支持一键填入 `SolverSettingsForm` 草稿保存，或在只读基准下直接作为 `solverOptOverride` 参与 `#18` / `#46` 寻优及 `#36` Hexaly 导出。

---

## 3. 支柱二：拖拽红绿可行域与一键最近可行吸附

### 3.1 业务交互与三色判定口径

选中画布上任一工位后，工具条/属性栏提供 **「显示可行域」** 开关。开启后在 `#layer-aisles` 之上、`#layer-stations` 之下叠加轻量半透明栅格层（不拦截鼠标拖拽、不遮挡工位文字）：

以下表格定义三类可行域栅格的判定标准与界面表达：

| 状态枚举 | 业务颜色与标签 | 判定条件（基于当前工位与旋转角） |
| :--- | :--- | :--- |
| `feasible` | 绿色（可行） | 完全在厂房内、无障碍/固定工位/走廊重叠、满足全部 `hard_gate` 与 `warning` 净距规则、且端口可达走廊 |
| `warning` | 黄色（可行有预警） | 满足全部硬约束且端口可达走廊，但触发 1 条及以上 `warning` 级净距规则 |
| `infeasible` | 红色（不可放置） | 违反越界、障碍碰撞、其他工位重叠、占走廊、`hard_gate` 净距或端口无接入中的任一项 |

- **原因直译**：悬浮任意黄/红格，或工位当前处于非法位置时，即时显示中文原因（例如「与精密三坐标检验区净距 2.10 m，小于硬约束要求 4.00 m」「与中央隔墙重叠」「端口无法接入走廊」）；
- **一键吸附最近可行位**：面板提供「吸附至最近可行位」按钮，点击后直接移动工位到后端返回的 `nearestFeasible`（优先同朝向最近绿色格；若同朝向无解且开启 `allowRotationSearch`，推荐允许旋转角中的最近绿色格与角度），随后自动走既有 150ms 防抖试算更新 KPI 与即时算账卡片。

### 3.2 性能与设计令牌边界

- 栅格步长 `gridStepM` 默认 `1.0 m`（范围 `0.5–2.0 m`），当厂房面积导致总格数超过 `4,000` 时后端自动按比例放大步长并返回 `effectiveGridStepM` 与提示，确保 40×24 m 厂房响应目标 `< 200 ms`；
- 纯内存只读计算（不写盘、不入 SQLite），支持传入草稿 `layout2dDraft`；
- 颜色全部在 `tokens.css` 新增 `--feas-ok-fill`、`--feas-warn-fill`、`--feas-bad-fill`、`--feas-stroke` 令牌，严禁硬编码 `#hex`。

---

## 4. 支柱三：多方案预算折中（ε-约束 Pareto 前沿扫描）

### 4.1 数学模型与双后端支持

1. **搬迁成本口径**：
   - 每个可移动工位搬迁一次的费用 $c_i \ge 0$ 优先取请求体 `relocationCostByRole[roleId]`（单位：元）；未提供时回退 `solver_opt.movableRoles[].relocationPenalty`，并统一标记 `investmentIsUnapproved: true`（提示「基于未批准搬迁估算」）。
   - 每条开启的备选走廊 $k \in C$ 计入建设费 $c_k^{\text{corr}} \ge 0$。
2. **新增两条线性约束**（同时兼容 OR-Tools CP-SAT 与 Gurobi 12 的 MILP / MIQP 双分支，零破坏既有模型）：
   - **搬迁预算上限（ε-约束）**：
     $$\sum_{i \in M} \sum_{(s,r) \in \text{relocated}(i)} c_i \cdot x_{i,s,r} + \sum_{k \in C} c_k^{\text{corr}} \cdot z_k \le B$$
   - **最多搬迁工位数上限（可选）**：
     $$\sum_{i \in M} \sum_{(s,r) \in \text{relocated}(i)} x_{i,s,r} \le K_{\max}$$
   - `qap_cp_sat` / `qap_mip` 中预算系数与 `OBJECTIVE_SCALE` 分离（金额取整为分或元级整数防止大数溢出）；单次 `#18 POST .../optimize` 同步可选支持 `maxRelocationBudget` 与 `maxRelocatedCount`。
3. **预算档位扫描与 Pareto 非支配过滤**：
   - 用户可显式传入 `budgetLevels: number[]`（至多 `8` 档）；未传时自动取 `[0, 0.25, 0.50, 0.75, 1.00] × maxTotalInvestment`（始终包含 `B = 0` 现状零投入基准点）；
   - 每个档位求得最优指派后，一律经阶段 1 `evaluate_scenario()` 权威复核；
   - 按 `(totalInvestment, tvdActualPr)`（或 `authoritativeObjectiveScore`，由 `paretoMetric` 参数指定，默认 `tvdActualPr`）执行严格非支配过滤（去除投入更高但指标未改善的被支配点），确保前沿随投入单调改善；
   - 为关键前沿点自动打业务角色标签：`现状零投入`、`低投入快回本`（非零投入且静态回收期最短）、`综合平衡`（前沿中位改善点）、`极低搬运距离`（前沿总距最短点）。

### 4.2 诚实经济性门控

- 每个前沿点相对起点计算 `annualOpexSaving` 与 `paybackYears = totalInvestment / annualOpexSaving`（`totalInvestment == 0` 时回收期为 `null`）；
- 任一方存在不可达流线（`unreachableFlows.length > 0`）时，强制将 `annualOpexSaving` 与 `paybackYears` 置 `null`，严禁制造虚假回本结论。

---

## 5. 支柱四：离散备选走廊 0-1 开关联合寻优（模式 C）

### 5.1 为什么采用离散开关而非全自由通道优化

在真实老厂改造中，备选新增通道通常是工程部初步踏勘出的 2–4 条可行选项（例如「打通东侧隔墙新增 3 m 门洞」「北侧新增一条叉车横通道」）。本阶段将 `candidateCorridors` 上限锁死在 **5 条**：
- 合法开启子集 $S \subseteq C$ 最多 $2^5 = 32$ 组；经过 `maxOpenCorridors` 与当前预算 $B$ 剪枝后通常仅剩 2–8 组；
- 对每组开启子集 $S$，在内存中确定性合并新走廊边与缺失节点构造 `layout_2d(S)`，调用既有精确槽位指派求解器在剩余预算 $B - \text{cost}(S)$ 内寻优，并经阶段 1 `evaluate_scenario()` 权威复核；
- **核心收益**：100% 复用现有避障寻路、不穿墙检测、混行/逆流计数及 CP-SAT/Gurobi 双后端，**零代理模型失真**、秒级收敛，且无需改写 19 份冻结 Schema。

### 5.2 备选走廊定义与前置合法性校验

每条备选走廊字段如下：

```json
{
  "corridorId": "corr-north-cross",
  "label": "北侧横向叉车通道",
  "fromNode": { "nodeId": "n-w-n" },
  "toNode": { "x": 28.0, "y": 19.0, "label": "北通道东口" },
  "widthM": 3.2,
  "allowedModes": ["forklift", "manual_cart", "pedestrian"],
  "oneWay": false,
  "costMultiplier": 1.0,
  "heightLimitM": null,
  "constructionCost": 45000.0
}
```

前置校验门禁（违例直接返回中文 `issues[]` 阻断，绝不静默生成穿墙通道）：
- `corridorId` 满足 `ID_PATTERN`，且不与现有 `edgeId` 或其他备选走廊重复；
- `fromNode` / `toNode` 既可引用已有 `nodeId`（不存在报 `DANGLING_NODE_REF`），也可传入新坐标 `{x, y, label?}`（新节点自动分配不重名 ID）；
- 线段完全位于 `floorBoundary` 内（否则 `CORRIDOR_OUT_OF_BOUNDS`）；
- 线段不穿越 `blocksRouting === true` 的硬障碍（否则 `CORRIDOR_BLOCKED_BY_OBSTACLE`）；
- `widthM > 0`、`costMultiplier > 0`、`allowedModes` 非空且均为合法枚举、`constructionCost >= 0`。

### 5.3 采纳落盘闭环

复用既有 `#21 POST /api/jobs/{job_id}/candidates/{rank}/adopt`（Pareto 前沿点的 `rank` 与 `frontierRank` 一致）：当采纳的候选来自 `#46` 且开启了若干备选走廊时，自动将对应 `layout_2d.aisleGraph` 节点与边合并写入新草稿的 `views/layout_2d.json`（写入前必过 `validate_view(..., "layout_2d")`），并在 `scenario.yaml` 中文 `description` 中记录「移动工位清单 + 开启的备选走廊名称」，响应体附带 `openedCorridors[]`，确保工作区草稿「所见即所算」。

---

## 6. REST 接口契约（累计 43 → 46 业务接口，含 `/api/health` 共 47）

以下表格列出阶段 5B 新增与扩展的接口契约（`#18` 与 `#21` 保持向后兼容，不改变既有请求行为）：

| # | 方法与路径 | 用途 | 关键入参 | 关键返回 / 错误码 |
| --- | --- | --- | --- | --- |
| 18（兼容扩展） | `POST /api/cases/{case_id}/scenarios/{scenario_id}/optimize` | 单次寻优 | 新增可选 `maxRelocationBudget?`、`maxRelocatedCount?`、`relocationCostByRole?` | 与阶段 3/4B 完全一致，零破坏 |
| 21（兼容扩展） | `POST /api/jobs/{job_id}/candidates/{rank}/adopt` | 采纳候选为草稿 | 复用路径参数 `rank`（对 `#46` 即 `frontierRank`），请求体与阶段 3 完全兼容；补充与案例既有情景重名 `409` 守卫 | `201`，新草稿含合并后的 `placements` 与 `aisleGraph`，响应体附 `openedCorridors[]` |
| **44（新增）** | `POST /api/cases/{case_id}/scenarios/{scenario_id}/solver/generate-slots` | 自动生成候选槽位（零写盘） | `layout2dDraft?`、`movableRoleIds`、`strategies`、`stepM`、`aisleClearanceM`、`minSlotSpacingM`、`maxSlots`、`allowedRotationsDeg`、`requireAisleAccess` | `200`：`{ candidateSlots[], stats, excludedReasons, warnings }`；非法参数 `400/422` |
| **45（新增）** | `POST /api/cases/{case_id}/scenarios/{scenario_id}/feasibility-map` | 当前工位可行域栅格与最近吸附（零写盘） | `layout2dDraft?`、`roleId`、`rotationDeg?`、`gridStepM?`、`allowRotationSearch?` | `200`：`{ roleId, rotationDeg, effectiveGridStepM, cells[], counts, currentStatus, nearestFeasible }`；工位不存在 `404` |
| **46（新增）** | `POST /api/cases/{case_id}/scenarios/{scenario_id}/optimize/pareto` | 提交预算折中 Pareto + 备选走廊联合寻优（异步） | `solverOptOverride?`、`mipBackend?`、`gurobiThreads?`、`budgetLevels?`、`maxRelocatedCount?`、`relocationCostByRole?`、`candidateCorridors?`（≤5）、`maxOpenCorridors?`、`paretoMetric?` | `202` + `{ jobId, status: "queued" }`；轮询 `#19` 返回 `paretoFrontier[]`、`allBudgetPoints[]`、`corridorSummaries[]`；非法走廊/超上限 `422` |

---

## 7. 业务视角脱敏与治理约束

1. **业务视角去程序化**：
   - 自动生成槽位在默认业务视角统一展示为「候选槽位 1..N」，工程视角可查 `slot-auto-*` / `slot-orig-*`；
   - 可行域悬停原因、预算滑块与前沿角色标签、备选走廊状态与错误提示均使用纯中文业务语言，禁止直出 `role-*` / `slot-*` / `e-*` / `CORRIDOR_BLOCKED_BY_OBSTACLE` / `hard_gate`；
   - 预算估算、搬迁费与走廊建设费统一携带「基于未批准估算」徽标。
2. **权威复核与治理闭环**：
   - 所有候选槽位与 Pareto 前沿点均经阶段 1 `evaluate_scenario()` 权威复核；
   - 采纳落盘的草稿强制标注 `candidate_not_approved` + `projected_suggestion` + `simulation`，绝不修改只读基准；
   - 前端组件 `.ts/.tsx` 严禁硬编码 `#hex`，严禁调用原生 `window.alert/confirm/prompt`。

---

## 8. 分期计划与双层验收标准

### 8.1 分期实施范围

| 分期 | 交付范围 | 核心文件清单 |
| --- | --- | --- |
| **5B-1（后端）** | 自动候选槽位生成器、可行域栅格与最近吸附、预算/数量约束（CP-SAT + Gurobi 双后端）、Pareto 扫描与备选走廊 0-1 联合寻优、`#44/#45/#46` 接口与 `#18/#21` 兼容扩展、全量单测与隔离冒烟 | `engine/solvers/slot_generator.py`、`engine/solvers/feasibility.py`、`engine/solvers/pareto.py`、`engine/solvers/optimizer.py`、`engine/solvers/gurobi_solver.py`、`web/api/routers/optimize.py`、`web/api/jobs.py`、`web/api/schemas.py`、`web/api/main.py`、`tests/test_slot_generator.py`、`tests/test_feasibility.py`、`tests/test_pareto.py`、`tests/test_api.py`、`docs/evidence/stage5b1-verification.md` |
| **5B-2（前端）** | 一键自动生成候选槽位弹窗、画布可行域红黄绿图层 + 悬停原因 + 一键吸附按钮、预算滑块 + SVG Pareto 折中图 + 备选走廊配置与对比采纳、`tokens.css` 语义令牌、`1440×900` 端到端实测 | `web/ui/src/api/{types,client}.ts`、`web/ui/src/utils/stage5b.ts` + `stage5b.test.ts`、`web/ui/src/components/{SolverSettingsForm,AutoSlotDialog,CanvasStage,canvasScene,Inspector}.tsx`、`web/ui/src/pages/OptimizePage.tsx`、`web/ui/src/store/useWorkbench.ts`、`web/ui/src/styles/tokens.css`、`docs/evidence/stage5b-verification.md` + `docs/evidence/stage5b-shots/` |

### 8.2 双层验收标准

以下验收标准同时定义业务层核验与工程层硬断言，全部满足后方可封版提交：

| # | 标准 | 业务层验收 | 工程层验收 |
| --- | --- | --- | --- |
| 1 | **自动候选槽位可用性** | 点击一键生成即可获得覆盖走廊沿线的合法槽位，清晰列出被排除的原因分类；可直接用于启动寻优 | 输出 `candidateSlots[]` 100% 过 `validate_view(..., "solver_opt")`；原位槽位 `keep_current` 必留；L 型非矩形厂房内无越界槽位；同输入确定性逐位一致 |
| 2 | **红绿可行域与一键吸附** | 开启「显示可行域」可见红黄绿栅格与中文冲突原因，点「吸附至最近可行位」立即回到合法位置并刷新 KPI | 40×24 m / 1 m 步长纯内存响应目标 `< 200 ms`；超 4,000 点自动放大步长；颜色全部走 `tokens.css`；`nearestFeasible` 复检 `hard_gate == 0` |
| 3 | **预算折中 Pareto 单调性** | 拖动预算滑块可清晰比较「现状零投入 → 低投入 → 高投入」各档的投入、距离、年节约与静态回收期 | CP-SAT 与 Gurobi 12 双后端预算约束结果一致；前沿点经 `evaluate_scenario()` 权威复核并严格非支配（投入升、距离不增）；断路解回收期置 `null` |
| 4 | **离散备选走廊联合寻优与采纳** | 可配置最多 5 条备选走廊并看出「开哪条通道最值」；采纳后新画布直接出现开启的新走廊与新工位位置 | 穿墙/越界备选走廊被 `422` 阻断；超过 5 条被 `422` 拦截；`#21` 采纳后 `views/layout_2d.json` 含新边与新节点且过 `validate_view()`，草稿标 `candidate_not_approved` |
| 5 | **向后兼容与零污染** | 旧情景与既有寻优、对比、DXF、矩阵流程行为不变 | 19 份 Schema 与基准 9 份 JSON SHA-256 零变动；`#18` 无新参行为逐位不变；路由清点 `43 → 46`（47 含 health）；`output/` 零污染 |
| 6 | **双视角脱敏与全量回归** | 全部新增交互默认业务视角零内部编号、零英文枚举泄漏，工程视角可展开原文 | `pytest` / `ruff` / `tsc` / `vitest` / `build` 全绿；静态扫描 `#hex = 0`、原生弹窗 `= 0`；隔离 `1440×900` 实测截图留档齐全 |
