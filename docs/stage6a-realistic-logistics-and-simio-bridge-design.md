# 真实物流核算、计划实际偏差诊断与 Simio 仿真桥设计（阶段 6A）

- 文档版本：`v0.1`（**定版草案，待评审后按 6A-1 / 6A-2 分期实施**）
- 更新日期：`2026-12-27`
- 基线版本：`HEAD = 1355782`（业务 REST 接口 **46 条** + `/api/health` 共 47 条；后端 `299 passed`、前端 `235 passed`；21 份 Schema 文件与 9 份基准 JSON 冻结不变）
- 状态：**仅设计文档，未实施、未提交、未推送**；本文件不改动任何代码与冻结资产
- 上游依据：[data-contract-and-views.md](data-contract-and-views.md)、[metrics-and-routing-spec.md](metrics-and-routing-spec.md)、[stage3-optimization-and-governance-design.md](stage3-optimization-and-governance-design.md)（v0.4）、[stage5a-dxf-export-instant-economics-and-matrix-design.md](stage5a-dxf-export-instant-economics-and-matrix-design.md)（v0.1）、[stage5b-auto-slots-feasibility-pareto-and-corridors-design.md](stage5b-auto-slots-feasibility-pareto-and-corridors-design.md)（v0.1）、[Layout-Feature_Codex.md](Layout-Feature_Codex.md)
- 契约承诺：**零 Schema 变更**。`profiles/schemas/` 全部既有 Schema 与 `cases/benchmarks/bm_mfg_wh_01/` 9 份基准 JSON 保持原样；真实物流核算与计划/实际偏差诊断均为纯内存只读推演，Simio 校准回传直接复用既有冻结的 `profiles/schemas/views/des_sim.schema.json` 并过 `validate_view(..., "des_sim", anchors)` 门禁，动态仿真绩效落入 SQLite 新表 `simio_runs`

---

## 1. 背景、目标与非目标

### 1.1 现状痛点与本阶段目标

在阶段 0–5B 完成后，平台已具备从 CAD/Excel/`CDM_UNS` 建模、确定性寻路、自动槽位与可行域、预算 Pareto 与备选走廊寻优到分层 DXF 交付的完整静态能力，但在对接现场真实运营与动态仿真验证时仍存在三个缺口：

| 支柱 | 解决的业务痛点 | 工程落点 |
| --- | --- | --- |
| **支柱一：真实搬运双口径核算** | 当前算式默认 100% 满载、允许小数趟次且忽略空车回程，容易低估叉车台数、年化运行成本与通道负荷 | 新增 `engine/solvers/realistic_logistics.py` + `#47 POST .../logistics/realistic` |
| **支柱二：计划 vs 实际物流偏差诊断** | 无法将现场实际搬运台账（WMS/RTLS/MES/调查表）与理论计划路线定量对比，难以识别新增返工、零散超频与高偏差通道 | 新增 `engine/parsers/actual_logistics.py` + `#48 POST .../logistics/actual-compare` + `#49 GET .../logistics/actual-template` |
| **支柱三：Layout ↔ Simio 双向仿真桥与 `des_sim.json` 写回** | 冻结的 `views/des_sim.schema.json` 一直缺少导入导出桥，拥堵分析长期停留在「基于未批准默认假设」，对比页缺少动态产量 / WIP / 车辆等待率 | 新增 `engine/adapters/simio_bridge.py` + SQLite `simio_runs` 表 + `#50 POST .../export/simio` + `#51 POST .../import/simio` + `#10 POST .../compare` 兼容扩展 |

### 1.2 非目标（本阶段明确不做）

| 不做 | 原因 |
| --- | --- |
| **实时在线直连 Simio / MES / MQTT Broker** | 本阶段采用可审计、可离线复现的文件/快照导入导出模式，不引入外部网络与凭据依赖 |
| **自动把流量偏差写死为单一因果结论** | 偏差可能来自包装变更、多次转运、临时插单或统计口径差异，系统仅做定量识别与核查方向提示，原因须现场确认 |
| **修改既有阶段 1–5B 理论算式与黄金值** | 真实搬运口径独立作为双口径对比推演运行，不覆盖 `metrics.py` 既有的满载基准回执 |
| **混入阶段 6B 受控 AI 反事实规划助手** | 自然语言转译与改善机会清单依赖 6A 的真实物流与动态仿真底座，留在下一阶段单独设计 |
| **修改 21 份冻结 Schema 或 9 份基准 JSON** | 所有新增参数均走接口请求体、既有冻结 `des_sim.json` 或 SQLite 新表 `simio_runs`，确保历史回执完全向后兼容 |

---

## 2. 支柱一：真实搬运行为双口径核算（`engine/solvers/realistic_logistics.py`）

### 2.1 参数口径与计算规则

全部核算为纯内存确定性计算（`isHypothetical: true`，不写盘、不改既有回执、不入回执台账），直接复用 [metrics.py](file:///c:/AI/Layout/engine/solvers/metrics.py)、[routing.py](file:///c:/AI/Layout/engine/solvers/routing.py) 与 [evaluator.py](file:///c:/AI/Layout/engine/solvers/evaluator.py)。

1. **输入参数与合法范围**（非法参数抛 `ValueError`，接口层转 `400` / `422`）：
   - `loadFactor`：全局平均装载率，取值范围 $(0, 1]$（默认 `1.0`）；
   - `loadFactorByEquipment`：可选按设备 ID 覆写装载率（取值 $(0, 1]$）；
   - `ceilTrips`：是否对工艺路线有效趟次向上取整（默认 `true`）；
   - `applyLoadFactorToFromTo`：是否将装载率与取整同样作用于 `from_to_trip` 起止频次流（默认 `false`，防止对现场已实测车次重复放大）；
   - `emptyReturnRatio`：全局空车回程比例，取值范围 $[0, 1]$（默认 `0.0`）；
   - `emptyReturnRatioByEquipment`：可选按设备 ID 覆写空驶比例（取值 $[0, 1]$；未显式覆写且设备运输方式为 `conveyor` 时默认强制取 `0.0`）；
   - `emptySpeedMultiplier`：空驶速度倍率，取值范围 $[0.5, 2.0]$（默认 `1.0`，空车不计装卸固定时间 `pickUpDropOffTimeSec = 0`）。
2. **重车趟次算式**：
   - 工艺路线流（`process_routing`）：有效周期趟次 `effectiveTrips = Q * flowFactor / (unitLoad * loadFactor)`；当 `ceilTrips == true` 时向上取整为 `ceil(effectiveTrips - 1e-9)`；
   - 起止频次流（`from_to_trip`）：默认维持原周期车次；仅当 `applyLoadFactorToFromTo == true` 时按 `tripCount / loadFactor` 放大（并按 `ceilTrips` 规则取整）；
   - 主观关系流（`subjective_opinion`）：不参与装载率与空车回程放大，维持原强度口径。
3. **空车回程寻路与单行道绕行**：
   - 若某条搬运流存在重车行程且对应设备的 `emptyReturnRatio > 0`，空车趟次 `emptyTrips = effectiveTrips * emptyReturnRatio`；
   - 空车路径在当前有向通道图上以 **反向端点 `toPort → fromPort`** 调用既有 [routing.py](file:///c:/AI/Layout/engine/solvers/routing.py) 执行确定性避障寻路，真实反映单行道与限高/通行限制导致的绕行距离差异；
   - **严禁静默穿墙回退**：若反向不可达，显式标记 `emptyReturnUnreachable = true` 并记录不可达原因枚举与中文提示，空驶距离与工时不计入聚合。

### 2.2 双口径对比输出与诚实经济性门控

输出结构体按三层并排呈现「理论满载基准 vs 真实含空驶口径」：
- **全局汇总**：`baseline`（基准回执摘要）与 `realistic`（`tvdLoadedM`、`tvdEmptyM`、`tvdTotalM`、总重车/空驶/合计工时、`annualOpexLoaded`、`annualOpexEmpty`、`annualOpexTotal`、`unreachableLoadedCount`、`unreachableEmptyCount`）及 `delta`（距离增幅、工时增量、需求台数增量、`annualOpexDelta`、`opexComparable`）；
- **逐流线明细**：`flowId`、`displayName`、`equipmentId`、`baseTrips`、`effectiveTrips`、`emptyTrips`、`loadedDistanceM`、`emptyDistanceM`、`loadedLegDistanceM`、`emptyLegDistanceM`、`emptyReturnUnreachable`、`emptyReturnReason`、`loadedHours`、`emptyHours`、`totalHours`；
  - **距离口径（P1-04 统一）**：`loadedDistanceM = effectiveTrips × loadedLegDistanceM`、`emptyDistanceM = emptyTrips × emptyLegDistanceM` 均为**周期累计**口径（与全局汇总 `realistic.tvdLoadedM` / `realistic.tvdEmptyM` 同口径，所有可达流线求和等于汇总值）；`loadedLegDistanceM` / `emptyLegDistanceM` 为**单趟**重车距离与单趟空车回程距离，不可达行为 `null`；
- **逐设备汇总**：`equipmentId`、`displayName`、`loadedHours`、`emptyHours`、`totalHours`、`baseRequiredFleet`、`realisticRequiredFleet`、`requiredFleetDelta`、`utilizationPct`、`grade`；
- **逐通道段汇总**：`edgeId`、`baseTrips`、`loadedTrips`、`emptyTrips`、`totalTrips`、`deltaTrips`、`deltaPct`；
- **诚实成本门控**：当任一重车流线或空车回程不可达（`unreachableLoadedCount > 0 || unreachableEmptyCount > 0`）时，强制 `opexComparable = false` 且 `annualOpexDelta = null`，并附中文告警说明「存在不可达路线，成本差值不构成完整经济性对比」。

---

## 3. 支柱二：计划 vs 实际物流偏差诊断（`engine/parsers/actual_logistics.py`）

### 3.1 输入格式、模板与工位匹配

纯内存只读解析，上限 **`5 MB`**（超限返回 `413`），支持三类文件：
1. **标准中文 Excel（`.xlsx`）**与 **CSV（`.csv`，自动按 `utf-8-sig → gb18030 → cp1252` 解码并统一换行）**：
   - 配套 `#49 GET /api/cases/{case_id}/logistics/actual-template`（支持 `withSamples=true|false`）动态导出中文模板，列头为：
     `起点工位`、`终点工位`、`实际周期车次`、`搬运方式/设备（可选）`、`数据来源（可选）`、`备注（可选）`；
2. **`CDM_UNS` 实际搬运 JSON 快照（`.json`）**：识别 `actualTrips` / `materialFlows` / `fromToTrips` 集合，按白名单读取起止标识、周期车次、设备与来源属性，忽略字段计入报告而不抛错。

**确定性工位匹配**：按「`displayName` 精确匹配 → `roleCode` 精确匹配 → `id` 精确匹配」顺序映射主锚点工位；未命中或车次非法的行不静默丢弃，统一归入 `unmatchedRows[]`（含行号、原始文本与纯中文原因）。

### 3.2 偏差分类、可信度等级与通道影响

对每个已匹配的 `(fromRoleId, toRoleId)` 有向工位对，汇总计划车次（汇总全部 `process_routing` 与 `from_to_trip`，不混入主观关系流；不可达路线不纳入通道距离对比，并在 `unreachableActualPairs` 与 `warnings` 中显式暴露，避免将断路计划发货误判为计划外路线）与实际周期车次（默认偏差阈值 `deviationThresholdPct = 25.0`，合法范围 `[1.0, 200.0]`）：

以下表格定义四类偏差判定口径与业务核查方向：

| 分类枚举 | 中文业务标签 | 判定条件 | 核查方向提示（非因果断言） |
| :--- | :--- | :--- | :--- |
| `UNPLANNED_ROUTE` | 计划外路线 | `plannedTrips == 0` 且 `actualTrips > 0`；若反向 `(to, from)` 存在计划流线，额外标 `isSuspectedRework = true`（「疑似返工/逆流」） | 核查是否存在返工回流、临时转运、空容器回送或漏建工艺路线 |
| `SURGE_OVER_PLAN` | 超计划搬运 | `plannedTrips > 0` 且 `(actual - planned) / planned * 100 >= threshold` | 核查是否存在包装缩量、未满载拆单配送、多次中转或统计口径差异 |
| `UNDER_PLAN` | 低于计划 | `plannedTrips > 0` 且 `(actual - planned) / planned * 100 <= -threshold` | 核查是否存在订单减量、合批配送、跨班次结转或漏记搬运任务 |
| `MATCHED` | 基本一致 | 相对偏差绝对值 `< threshold`（或均接近 0） | 正常波动区间，无需重点排查 |

- **数据可信度分级**（对齐 [Layout-Feature_Codex.md](file:///c:/AI/Layout/docs/Layout-Feature_Codex.md) §3.4）：支持 `wms_task`（实际业务记录）、`rtls_track`（实际观测）、`mes_completion`（生产推算）、`field_survey`（现场调查）、`manual_estimate`（待确认估算，默认）；输出 `trustSummary`（各等级条数、车次与占比），避免将估算值与系统实录混为一谈；
- **通道距离与负荷影响（P1-01 双口径）**：将已匹配的实际车次代入当前 `aisleGraph` 执行确定性寻路，输出 `distance` 双口径与覆盖率字段（纯内存零写盘）：
  - **全计划口径**：`fullPlannedTotalDistanceM`（遍历全部可达计划工位对独立计算的全计划客观总距，含未出现在实际台账中的计划通道车次）、`actualTotalDistanceM`、`fullDistanceDeltaPct`；兼容键 `plannedTotalDistanceM` / `distanceDeltaPct` 分别等于全计划总距与全量偏差；
  - 同时输出高偏差通道段排行 `edgeDeviations[]`；
  - **已覆盖同范围口径**：`coveredPlannedTotalDistanceM`（仅统计实际台账中出现过的已匹配可达工位对）、`coveredDistanceDeltaPct`；
  - **覆盖率与诚实提示**：`plannedPairCount`、`coveredPlannedPairCount`、`plannedRouteCoveragePct`、`plannedTripsCoveragePct`、`isPartialSample`（覆盖率 `< 100%` 时为 `true`，并在 `warnings` 追加「当前台账仅覆盖部分计划路线…」中文提示）；另附 `unreachablePlannedPairs[]` 与 `unreachableActualPairs[]`；
  - **严禁**把单条抽样记录的计划距离当作全厂总计划距离展示（如 1 条台账 240 m 不得渲染为全计划总距）。

---

## 4. 支柱三：Layout ↔ Simio 双向仿真桥与 `des_sim.json` 写回（`engine/adapters/simio_bridge.py`）

### 4.1 导出方向：Layout → Simio 标准输入包（`#50`）

`POST /api/cases/{case_id}/scenarios/{scenario_id}/export/simio` 支持 `format: "json" | "xlsx"`（均零写盘流式返回），默认附带真实避障距离矩阵与哈希绑定指纹：
- **`xlsx` 导出（6 页签中文工作簿，便于 Simio 读表与人工复核）**：
  1. `项目与班次`（案例/情景元信息、周期工时、年周期数、目标负荷率、当前是否含 `des_sim` 视图）
  2. `工位清单`（工位中文名、`roleId`、空间类别、中心坐标、朝向、外轮廓宽高、锁定状态）
  3. `通道距离矩阵`（基于阶段 1 [routing.py](file:///c:/AI/Layout/engine/solvers/routing.py) 真实避障寻路生成的站间距离、是否可达、路径段数与不可达原因）
  4. `搬运需求清单`（起止工位、搬运设备、理论趟次；可选按 `includeRealistic=true` 附带 `loadFactor` / `emptyReturnRatio` 计算出的有效趟次与空车趟次；空驶距离同时列示**单趟回程距离** `emptyLegDistanceM` 与**周期空驶距离** `emptyDistanceM`，避免口径误用）
  5. `设备与可靠度`（设备中文名、运输方式、可用台数、额定速度、有效系数、装卸时间、成本单价，以及既有 `des_sim` 的 `mtbfSec` / `mttrSec`）
  6. `校验指纹`（`caseId`、`scenarioId`、`anchorSha256`、`layout2dViewSha256`、`engineVersion`、`exportedAt`）
- **`xlsx` 交付边界（P2-06 诚实说明）**：6 页签工作簿覆盖工位清单、真实避障站间距离矩阵、搬运需求与设备参数，适合快速建模与人工复核；**不含完整通道节点/边拓扑与通道编号**，如需精细重建路网及结果回传，请配套导出标准 JSON 数据包。
- **`json` 导出**：同源结构化 JSON（含 `nodes`、`edges`、`distanceMatrix`、`demands`、`equipment`、`desSimConfig`、`inputHashes`），供自动化 Simio 脚本或 `dfactory` 模型消费。

### 4.2 回传方向：Simio → Layout 两阶段校准写回（`#51`）

上传标准 Simio 结果 JSON（上限 **`5 MB`**），支持**校准视图段**（映射到既有冻结 `profiles/schemas/views/des_sim.schema.json`）与**动态仿真绩效段**（落库 SQLite 新表 `simio_runs`）：

```json
{
  "sourceRunId": "simio-run-20261227-01",
  "modelVersion": "simio-mfg-wh-v1.0",
  "sourceTimestamp": "2026-12-27T12:00:00+08:00",
  "inputHashes": {
    "anchorSha256": "...",
    "layout2dViewSha256": "..."
  },
  "desSim": {
    "shiftCalendar": { "shiftsPerDay": 2, "hoursPerShift": 8.0 },
    "peakFactor": 1.35,
    "aisleCapacities": [
      { "edgeId": "e-door", "capacityTripsPerHr": 20.0 }
    ],
    "equipmentReliability": [
      { "equipmentId": "eqp-forklift-2t", "mtbfSec": 3600, "mttrSec": 900 }
    ],
    "replicationCount": 10
  },
  "dynamicMetrics": {
    "dailyThroughput": 1050.0,
    "avgWip": 180.0,
    "avgLeadTimeHr": 4.2,
    "vehicleWaitPctByEquipment": { "eqp-forklift-2t": 6.5 },
    "avgQueueLengthByEdge": { "e-door": 0.4 }
  }
}
```

**两阶段门禁与校验规则**：
1. **引用与指纹核对**：
   - `aisleCapacities[].edgeId` 必须存在于当前情景 `aisleGraph.edges`（否则报 `EDGE_NOT_FOUND`）；
   - `equipmentReliability[].equipmentId`（或直接传入 `targetRef`）必须存在于 `anchors.handlingEquipmentProfiles`（自动构造规范 `IdentityRef` `{kind, id, revision}`，不存在报 `EQUIPMENT_NOT_FOUND`）；
   - 若回传文件含 `inputHashes`，与当前情景 `compute_input_hashes()` 比对；不一致时记 **`SOURCE_HASH_MISMATCH`** 告警（不阻塞预检，提醒结果可能基于旧版布局）。
   - **来源指纹保留（P1-02）**：回传文件携带 `inputHashes` 时，`simio_runs` 的绑定指纹（`anchor_sha256` / `layout_sha256`）**记录回传来源指纹**，不得用当前新布局哈希覆写洗白；`payload` 分别记录 `sourceInputHashes` 与 `importedAtHashes` 及 `hasSourceHashMismatch: bool`。仅当回传包未携带 `inputHashes` 时才回退记录当前哈希，并在 `warnings` 明确提示「回传包未含来源指纹，按当前布局绑定」。
2. **冻结契约校验**：组装后的 `des_sim` 对象必须 100% 通过 `validate_view(des_sim, "des_sim", anchors, root_path="views/des_sim.json")`，未通过时 `dryRun=false` 返回 `422 CONTRACT_VIOLATION` 且零写入。
3. **预检（`dryRun = true`）**：纯内存零写盘、零入库；在内存中注入 `des_sim` 并调用 [sensitivity.py](file:///c:/AI/Layout/engine/solvers/sensitivity.py) `congestion()`，返回 `congestionPreview`（写入前 vs 写入后 `maxRhoPeak`、`redCount`、`amberCount`、`isUnapprovedAssumption` 变化），便于业务人员直观看到「用仿真数据替换默认假设后的拥堵变化」。
4. **落盘（`dryRun = false`）**：
   - 只读基准情景一律拒绝 `403 FORBIDDEN_READONLY_BENCHMARK`；
   - 可写草稿情景原子写入 `views/des_sim.json`，并在 SQLite 新表 `simio_runs` 落库动态绩效与**绑定指纹**（回传包携带 `inputHashes` 时为回传来源指纹，否则为当前哈希）；
   - **跨存储失败自动回滚（P1-03）**：写盘前先读取原文件字节 `previous_bytes`；原子写入后若 `save_simio_run(...)` 抛异常，原无文件则删除刚写入的 `views/des_sim.json`、原有文件则原子写回 `previous_bytes` 恢复原状，再重新抛出原异常；
   - 落盘后再次调用 `#23 POST .../congestion` 自动返回 `hasDesSim = true`、`isUnapprovedAssumption = false`（无 `peakFactorOverride` 时）。

### 4.3 SQLite 新表 `simio_runs` 与多方案对比融合（`#10` 兼容扩展）

在 [sqlite_store.py](file:///c:/AI/Layout/engine/storage/sqlite_store.py) 新增轻量表 `simio_runs`（沿用既有 `busy_timeout=5000` + WAL 锁序）：
- 主键：`run_id TEXT PRIMARY KEY`
- 字段：`case_id`、`scenario_id`、`source_run_id`、`model_version`、`source_timestamp`、`anchor_sha256`、`layout_sha256`、`payload TEXT`（含 `dynamicMetrics` 与写入摘要）、`stored_at`；
- 索引：`idx_simio_runs_case_scenario (case_id, scenario_id, stored_at)`；
- 级联清理：`delete_scenario_records()` 同步清理 `simio_runs`，防止删除草稿后同名重建读到残留仿真记录；
- **`#10 POST /api/cases/{case_id}/compare` 兼容扩展**：
  - 既有响应字段**逐位不变**；
  - 若存在 `simio_runs` 记录，追加可选键 `simioByScenario: Record<scenarioId, SimioComparisonSummary>`，包含最新一条仿真记录的 `dynamicMetrics`、`sourceRunId`、`modelVersion`、`sourceTimestamp` 及按最新哈希实时计算的 **`isStale: boolean`**（布局或主锚点改动后自动标记为过期，提示重新仿真）；无记录时返回 `{}`；
  - 因绑定指纹为**回传来源指纹**（P1-02），把旧布局 A 的仿真包重新提交给新布局 B 时，绑定哈希（A）≠ 当前哈希（B），`isStale` 持续为 `true`，**绝不洗白为「一致」**；
- **`#23 POST /api/cases/{case_id}/scenarios/{scenario_id}/congestion` 兼容扩展（P1-02）**：读取 `latest_simio_run(case_id, scenario_id)` 并结合当前情景实时 `input_hashes` 判定，响应体**顶层**追加 `simioStale: bool` 与 `simioCalibrationStatus: "calibrated" | "stale" | "none"`（无 `simio_runs` 记录时为 `none`，不建库），既有 `hasDesSim` / `assumptions` 字段与阶段 3 全部既有测试不变。

---

## 5. REST 接口契约（累计 `46 → 51` 业务接口，含 `/api/health` 共 `52`）

以下表格列出阶段 6A 新增与兼容扩展的接口契约：

| # | 方法与路径 | 用途 | 关键入参 | 关键返回 / 错误码 |
| --- | --- | --- | --- | --- |
| 10（兼容扩展） | `POST /api/cases/{case_id}/compare` | 多方案横向对比 | 与阶段 1–5B 完全一致 | 原字段不变，追加 `simioByScenario`（含动态绩效与实时 `isStale`，无记录时为 `{}`） |
| **47（新增）** | `POST /api/cases/{case_id}/scenarios/{scenario_id}/logistics/realistic` | 真实搬运双口径核算（纯内存） | `loadFactor`、`loadFactorByEquipment?`、`ceilTrips`、`applyLoadFactorToFromTo`、`emptyReturnRatio`、`emptyReturnRatioByEquipment?`、`emptySpeedMultiplier`、`subjectiveMode?` | `200`：`{ isHypothetical, assumptions, baseline, realistic, delta, flows, equipmentSummary, edgeLoads, warnings }`；非法参数 `400/422` |
| **48（新增）** | `POST /api/cases/{case_id}/scenarios/{scenario_id}/logistics/actual-compare` | 计划 vs 实际物流偏差诊断（纯内存，`multipart/form-data`） | `file`（`.xlsx`/`.csv`/`.json`，≤ 5 MB）、`deviationThresholdPct?`（默认 `25.0`）、`subjectiveMode?` | `200`：`{ summary, trustSummary, comparisons[], edgeDeviations[], unmatchedRows[], warnings }`；扩展名非法 `400`、超限 `413`、解析失败 `422` |
| **49（新增）** | `GET /api/cases/{case_id}/logistics/actual-template` | 下载实际搬运台账中文 Excel 模板 | 查询参数 `withSamples=true|false`（默认 `true`） | `200` `.xlsx` 二进制流 |
| **50（新增）** | `POST /api/cases/{case_id}/scenarios/{scenario_id}/export/simio` | 导出 Simio 仿真输入包（零写盘） | `format`（`json`/`xlsx`）、`includeRealistic?`、`loadFactor?`、`emptyReturnRatio?`、`subjectiveMode?` | `200` JSON 或 6 页签中文 `.xlsx` 流 |
| **51（新增）** | `POST /api/cases/{case_id}/scenarios/{scenario_id}/import/simio` | 回传 Simio 仿真结果并写回草稿 `des_sim.json` + `simio_runs`（`multipart/form-data`） | `file`（`.json`，≤ 5 MB）、`dryRun`（默认 `true`） | `200` 预检/落盘回执（含 `desSim`、`dynamicMetrics`、`congestionPreview`、`issues`、`warnings`）；只读基准写回 `403`、超限 `413`、契约/引用失败 `422` |

---

## 6. 业务视角脱敏与治理约束

1. **业务视角去程序化**：
   - 默认业务视角禁止直出 `role-*`、`edge-*`、`eqp-*`、`UNPLANNED_ROUTE`、`SURGE_OVER_PLAN`、`UNDER_PLAN`、`SOURCE_HASH_MISMATCH`、`views/des_sim.json`、`isStale` 等技术标识；
   - 偏差分类统一显示「计划外路线」「超计划搬运」「低于计划」「基本一致」，可信度统一显示「实际业务记录」「实际观测」「生产推算」「现场调查」「待确认估算」；
   - 工程视角或折叠「查看技术细节」区保留全部原始编码、哈希与来源记录 ID；
   - **残余技术标识清零（P2-04）**：下载成功提示在业务视角只给中文结论（「已开始下载分层 DXF 图纸」「已开始下载 Simio 仿真数据包」），工程视角才附文件名；采纳候选弹窗业务视角隐藏技术编号输入框（仍按既有规则自动生成合法 `newScenarioId` 提交后端），仅工程视角显示并允许自定义；Pareto 底部「工程视角：全部预算档位点与原始求解统计」折叠区仅工程视角渲染。
2. **诚实假设与过期预警**：
   - 真实搬运核算的装载率/空驶假设统一带「基于假设推演」徽标；存在空车或重车不可达路线时禁用「节约金额」结论并说明原因；
   - 布局或主锚点变更后，`simio_runs` 在对比页与拥堵页自动标为「基于旧版布局（待重跑仿真）」，不把过期吞吐量当作当前方案绩效；
   - **共享影响提示（P2-01）**：起止频次属案例级共享搬运需求，From-To 矩阵顶部说明与两阶段预检确认卡须提示「更新起止频次将写入案例级搬运需求，同步影响同案例下的其他草稿情景，并使相关草稿的既有治理签认与仿真校准进入过期状态」。
3. **安全与样式边界**：
   - 全部上传解析限制 `5 MB`、防路径穿越与畸形文件兜底，零静默写入；
   - 前端 `.ts/.tsx` 严禁硬编码 `#hex`，严禁调用 `window.alert/confirm/prompt`，严禁前端自行估算业务 KPI；
   - **Toast 防堆叠遮挡（P2-05）**：Toast 队列最多保留 **2 条**（同文案同类去重替换），浮层改为右上角紧凑条（外层 `pointer-events: none`，仅 Toast 自身可点），不得遮挡居中模态弹窗的标题与首行选项区。

---

## 7. 分期计划与双层验收标准

### 7.1 分期实施范围

| 分期 | 交付范围 | 核心文件清单 |
| --- | --- | --- |
| **6A-1（后端）** | 真实搬运双口径核算、计划 vs 实际解析与偏差诊断（含模板导出）、Simio 双向仿真桥（6 页签 xlsx / json 导出 + 两阶段 `des_sim.json` 写回）、`simio_runs` 新表、`#10` 兼容扩展与 `#47–#51` 新接口、全量单测与隔离冒烟 | `engine/solvers/realistic_logistics.py`、`engine/parsers/actual_logistics.py`、`engine/adapters/simio_bridge.py`、`engine/storage/sqlite_store.py`、`web/api/schemas.py`、`web/api/routers/logistics_simio.py`、`web/api/routers/compare.py`、`web/api/main.py`、`tests/test_realistic_logistics.py`、`tests/test_actual_logistics.py`、`tests/test_simio_bridge.py`、`tests/test_api.py`、`docs/evidence/stage6a1-verification.md` |
| **6A-2（前端）** | 「流线与热力分析」或「多方案对比」内接入三大轻量面板：真实搬运双口径试算卡、实际台账导入与偏差诊断表（含模板下载与联动高亮）、Simio 导出/两阶段回传弹窗与拥堵/对比页动态指标融合（含过期徽标） | `web/ui/src/api/{types,client}.ts`、`web/ui/src/utils/stage6a.ts` + `stage6a.test.ts`、`web/ui/src/components/{RealisticLogisticsPanel,ActualComparePanel,SimioImportDialog}.tsx`、`web/ui/src/pages/{FlowsPage,OptimizePage,ComparePage}.tsx`、`web/ui/src/styles/app.css`、`docs/evidence/stage6a-verification.md` + `docs/evidence/stage6a-shots/` |

### 7.2 双层验收标准

以下验收标准同时定义业务层核验与工程层硬断言，全部满足后方可封版提交：

| # | 标准 | 业务层验收 | 工程层验收 |
| --- | --- | --- | --- |
| 1 | **真实搬运双口径准确性** | 并排看清「理论满载 vs 真实含空驶」的搬运距离、工时、叉车台数与年化成本变化；单行道空车会按真实路网绕行 | `loadFactor=1.0, ceilTrips=false, emptyReturnRatio=0.0` 时与基准回执逐位相等；`Q=1050, U=100, loadFactor=0.75` 向上取整为 `14` 趟；反向不可达显式标记且 `opexComparable=false` |
| 2 | **计划 vs 实际偏差诊断** | 可下载中文模板、上传实际台账后一眼看出超计划、低于计划与疑似返工逆流路线，以及数据可信度占比 | `.xlsx`/`.csv`(GB18030 & UTF-8)/`.json` 全格式解析；未命中工位进 `unmatchedRows[]`；超 `5 MB` 返 `413`；纯内存零写盘零入库 |
| 3 | **Simio 输入包导出完备性** | 导出的中文 6 页签工作簿可直接交给仿真人员建模或人工核对，含真实避障距离矩阵 | `xlsx` 6 页签齐全且含 `anchorSha256`/`layout2dViewSha256`；`json` 字段完整；零写盘且通过 `openpyxl` 复读校验 |
| 4 | **Simio 回传写回与拥堵联动** | 上传仿真结果可先预览拥堵饱和度变化，确认落盘后拥堵页摆脱「未批准默认假设」 | `dryRun=true` 零写盘零入库；只读基准 `dryRun=false` 返 `403`；非法引用/契约返 `422`；哈希不符报 `SOURCE_HASH_MISMATCH`；落盘 `views/des_sim.json` 过 `validate_view()` 且 `#23` 返回 `hasDesSim=true` & `isUnapprovedAssumption=false` |
| 5 | **动态绩效对比与过期门控** | 对比页可并排看到日产量、WIP 与车辆等待率；改动草稿布局后自动提示「基于旧版布局，待重跑仿真」 | `simio_runs` 落库绑定哈希；`#10` 无记录时 `simioByScenario == {}` 保持兼容；改写 `layout_2d.json` 后实时返回 `isStale == true` |
| 6 | **向后兼容、脱敏与零污染** | 默认业务视角零内部编号、零英文枚举泄漏，工程视角可展开原文；历史功能不受影响 | 21 份 Schema 文件与基准 9 份 JSON SHA-256 零变动；路由清点 `46 → 51`（52 含 health）；`pytest`/`ruff`/`tsc`/`vitest`/`build` 全绿；`output/` 零污染 |
