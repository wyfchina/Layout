# 阶段 6A-1 验证留档：真实物流核算、计划实际偏差诊断与 Simio 双向仿真桥（后端）

- 仓库：`C:\AI\Layout`（基线 `HEAD = 1355782`）
- 执行日期：2026-12-27
- 范围：任务一至任务五全部落盘；**停在独立复审前，未执行任何 `git add` / `commit` / `push`**
- 指令来源：《阶段 6A-1 开发实施指令：真实物流核算、计划实际偏差诊断与 Simio 双向仿真桥（后端）》
- 设计来源：`docs/stage6a-realistic-logistics-and-simio-bridge-design.md`（v0.1，用户自有未提交文档，本阶段**零改动**）

---

## §1 文件相对路径清单

### 1.1 新增（未跟踪）

| 相对路径 | 行数 | 说明 |
| --- | ---: | --- |
| `engine/solvers/realistic_logistics.py` | 505 | 任务一：理论满载 vs 真实口径双口径核算（纯内存） |
| `engine/parsers/actual_logistics.py` | 865 | 任务二：中文台账模板导出、解析与计划实际偏差诊断 |
| `engine/adapters/simio_bridge.py` | 843 | 任务三：Simio 标准包导出 / 回传两阶段写回 |
| `web/api/routers/logistics_simio.py` | 229 | 任务四：`#47`–`#51` 五个 REST 接口 |
| `tests/test_realistic_logistics.py` | 367 | 任务一单测（27 用例） |
| `tests/test_actual_logistics.py` | 301 | 任务二单测（17 用例） |
| `tests/test_simio_bridge.py` | 334 | 任务三单测（10 用例） |

### 1.2 修改（已跟踪）

| 相对路径 | 说明 |
| --- | --- |
| `engine/storage/sqlite_store.py` | 追加 `simio_runs` 表 + `idx_simio_runs_case_scenario` 索引与 `save_simio_run` / `latest_simio_run` / `list_simio_runs` 三个方法；既有 4 表与 WAL 锁序零改动 |
| `web/api/schemas.py` | 新增 `RealisticLogisticsRequest`（`#47`）与 `SimioExportRequest`（`#50`），均 `extra="forbid"` |
| `web/api/routers/compare.py` | `#10` 兼容扩展：追加 `simioByScenario`（含实时 `isStale`），既有返回字段逐位不变 |
| `web/api/main.py` | 挂载 `logistics_simio.router`；description 改为「阶段 6A-1：51 个 REST 接口，全部计算复用阶段 1 确定性引擎。」 |
| `tests/test_api.py` | 路由清点 46/47 → 51/52；新增 4 个阶段 6A-1 接口用例；模块 docstring 同步 |

### 1.3 未改动（硬约束核验）

`git status --short -- cases/benchmarks profiles output docs/pdf data/raw web/ui` 输出为空；
`engine/solvers/{metrics,routing,evaluator,sensitivity}.py`、`pyproject.toml`、`web/ui/` 均未改动；
未新增任何第三方依赖（`openpyxl` 已在既有 `pipeline` extra 内）。

---

## §2 路由清点（46/47 → 51/52）

```
BUSINESS= 51 TOTAL= 52
DESC= 阶段 6A-1：51 个 REST 接口，全部计算复用阶段 1 确定性引擎。
NEW= /api/cases/{case_id}/scenarios/{scenario_id}/logistics/realistic
NEW= /api/cases/{case_id}/scenarios/{scenario_id}/logistics/actual-compare
NEW= /api/cases/{case_id}/logistics/actual-template
NEW= /api/cases/{case_id}/scenarios/{scenario_id}/export/simio
NEW= /api/cases/{case_id}/scenarios/{scenario_id}/import/simio
```

`tests/test_api.py::test_business_route_count_is_51` 同时断言业务 51 条、含 `/api/health` 共 52 条，
并逐条断言 `#44`–`#51` 路径存在（`#41` 情景级 DELETE 仍按 `methods` 单独断言）。

---

## §3 回归：ruff 与 pytest 原始输出

命令（`PYTHONPATH=C:\AI\Layout`，Python 3.12）：

```
python -m ruff check engine web scripts tests
python -m pytest -o addopts="" -q
```

原始输出：

```
All checks passed!
........................................................................ [ 20%]
........................................................................ [ 40%]
........................................................................ [ 60%]
........................................................................ [ 80%]
.....................................................................    [100%]
357 passed in 104.42s (0:01:44)
PYTEST_EXIT=0
```

分文件复核（留档用）：

```
tests/test_realistic_logistics.py tests/test_actual_logistics.py tests/test_simio_bridge.py
54 passed in 2.34s

tests/test_api.py -k "stage6a1 or business_route_count"
5 passed, 51 deselected in 4.91s
```

本阶段新增用例合计 58 个（27 + 17 + 10 + 4），全量 357 passed、0 failed、0 error、0 skip。
`testpaths = ["tests"]`，即本次全量覆盖后端全部 23 个测试文件。

---

## §4 三支柱关键实测数值

### 4.1 任务一：真实物流双口径核算（`bm_mfg_wh_01 / s01_baseline`）

退化恒等式（`loadFactor=1.0`、不取整、`emptyReturnRatio=0.0`）：

| 指标 | 实测 |
| --- | --- |
| `baseline.tvdTotalM` | 6189.0 |
| `baseline.annualOpex` | 103204.861111 |
| `baseline.handlingHoursByEquipment` | `{eqp-forklift-2t: 3.309028, eqp-cart-manual: 1.365278}` |
| `delta.*` | 全 0（`tvdDeltaM=0.0`） |

真实口径（`loadFactor=0.75`、`ceilTrips=true`、`emptyReturnRatio=0.5`、`emptySpeedMultiplier=1.1`）：

| 指标 | 实测 |
| --- | --- |
| `realistic.tvdLoadedM` / `tvdEmptyM` / `tvdTotalM` | 8246.0 / 4073.5 / 12319.5 |
| `realistic.loadedHours` / `emptyHours` / `totalHours` | 6.209167 / 0.689773 / 6.898939 |
| `realistic.annualOpexLoaded` / `Empty` / `Total` | 136926.388889 / 13735.479798 / 150661.868687 |
| `delta.tvdDeltaM` / `tvdDeltaPct` | 6130.5 / 99.054775% |
| `delta.hoursDelta` / `hoursDeltaPct` | 2.224634 / 47.59282% |
| `delta.requiredFleetDeltaTotal` / `opexComparable` | 0 / `true` |
| `delta.annualOpexDelta` | 47457.007576 |
| 设备利用率 | 叉车 29.486111%（`grade=normal`）、手推车 13.63226%（`grade=normal`） |
| `flow-pr-01` | `baseTrips=20.0` → `effectiveTrips=27.0`、`emptyTrips=13.5`、`loadedDistanceM=324.0`、`emptyDistanceM=12.0` |

接口层：`#47` 空请求体 200（等价理论满载口径）；`loadFactor=0.0`、`emptyReturnRatio=1.5`、
未知设备 ID、未知字段均 422；情景不存在 404；**零写盘**（`settings.db_path` 未创建）。

### 4.2 任务二：计划实际偏差诊断

- `#49` 模板下载：`200`、`Content-Disposition: attachment; filename="bm_mfg_wh_01-actual-logistics-template.xlsx"`，
  两次实测 6333 / 6334 字节（含 5 条示例行；`.xlsx` 压缩包内含生成时间戳，字节数存在 ±1 抖动——此为推断，未做逐字节比对）。
- `#48` 模板往返：`rowCount=5`、`matchedRowCount=5`、`unmatchedRows=[]`、`trustSummary` 固定 5 项且占比合计 100.0%；
  `summary.plannedTripsTotal=260.0`、`actualTripsTotal=126.5`、`deltaPct=-51.346154`、
  `underPlanCount=7`、`matchedCount=4`、`unplannedRouteCount=0`；
  `distance.plannedTotalDistanceM=1510.0`、`actualTotalDistanceM=1736.5`、`distanceDeltaPct=15.0`。
- 门禁：超 5 MB → `413 FILE_TOO_LARGE`；`.txt` → `400 UNSUPPORTED_EXTENSION`；`deviationThresholdPct=0.5` → `422`。
- 脏数据分支（未命中工位 / 起终相同 / 非数值 / 负数）由 `tests/test_actual_logistics.py` 覆盖（9 行 CSV → matched 5 / unmatched 4）。

### 4.3 任务三：Simio 双向桥

- `#50` 导出包：`stations=8`、`distanceMatrix=56`（全部可达，`role-dock-in → role-wh-raw` 实测 12.0 m）、
  `demands=12`（已排除主观关系流）、`equipment=2`、`desSimConfig=null`（基准无 `des_sim.json`）；
  `format=xlsx` 返回 6 页签工作簿 12552 字节；**零写盘**。
- `#51` 预检（`dryRun=true`）：`valid=true`、`issues=[]`、`persisted=false`、`runId=null`，
  拥堵预览 `before{hasDesSim:false, isUnapprovedAssumption:true, maxRhoPeak:0.598958, greenCount:13}` →
  `after{hasDesSim:true, isUnapprovedAssumption:false, maxRhoPeak:0.808594, redCount:0, amberCount:0, greenCount:13}`；
  草稿 `views/des_sim.json` 未落盘、`simio_runs` 零入库。
- `#51` 提交（`dryRun=false`，草稿）：`persisted=true`、`runId=simio-20261227-6495605c926d`（冒烟实例），
  `views/des_sim.json` 原子落盘且过冻结 Schema；`simio_runs` 落库 1 行。
- 非法回传：`issues` 恰为 `EDGE_NOT_FOUND` + `EQUIPMENT_NOT_FOUND`，`warnings` 含 `SOURCE_HASH_MISMATCH`；
  提交阶段抛 `SIMIO_VALIDATION_FAILED`（接口 422）且 `des_sim.json` 未落盘。

### 4.4 任务四：`#10` 兼容扩展

- 未导入任何 Simio 结果时 `simioByScenario == {}`。
- 导入后仅收录有记录的情景（`{"draft-6a1-smoke"}`），每项含
  `runId / sourceRunId / modelVersion / sourceTimestamp / storedAt / dynamicMetrics / boundHashes / isStale`；
  `boundHashes` 为 `{anchorSha256, layout2dViewSha256}`，`isStale` 由当前情景实时 `input_hashes` 判定。
- 落盘后首次 `#10` → `isStale=false`；通过 `#42` 保存草稿布局（`role-asm-01` 平移 +0.5 m）后再调 `#10` → `isStale=true`。
- 既有 9 个顶层字段（`caseId/caseName/evaluationPeriod/periodWorkHours/periodsPerYear/baselineScenarioId/capexAssumption/rankingRule/scenarios`）
  全部保留；`persistReport=true` 时入库快照仍为既有负载（不含 `simioByScenario`）。

---

## §5 隔离冒烟（`%TEMP%\layout-6a1-smoke`，端口 8018）

- 环境变量：`LAYOUT_WORKSPACES_DIR=%TEMP%\layout-6a1-smoke\workspaces`、`LAYOUT_DB_PATH=%TEMP%\layout-6a1-smoke\layout.db`
- 启动：`python -m uvicorn web.api.main:app --host 127.0.0.1 --port 8018`（启动前确认 8018 空闲）
- 全链路 16/16 通过，原始输出：

```
READY: {'status': 'ok', 'engineVersion': '0.1.0', 'caseCount': 2}
[PASS] #0 健康检查: engineVersion=0.1.0
[PASS] #47 真实物流核算: status=200 baseline=6189.0 realistic=12319.5 opexDelta=47457.007576
[PASS] #47 越界参数: status=422
[PASS] #49 模板下载: status=200 bytes=6334 disposition=attachment; filename="bm_mfg_wh_01-actual-logistics-template.xlsx"
[PASS] #48 偏差诊断: status=200 matched=5/5 planned=260.0 actual=126.5 distanceDeltaPct=15.0
[PASS] #48 门禁: 超限=413 非法扩展名=400
[PASS] #50 Simio 导出: json=200 stations=8 matrix=56 demands=12 xlsx=200/12552B
[PASS] #51 只读基准拒绝写回: status=403 errorCode=FORBIDDEN_READONLY_BENCHMARK
[PASS] #10 未导入时为空: simioByScenario={}
[PASS] #41 克隆草稿: status=201
[PASS] #51 草稿预检零写盘: status=200 valid=True persisted=False des_sim落盘=False
[PASS] #51 草稿提交落盘: status=200 persisted=True runId=simio-20261227-6495605c926d des_sim落盘=True
[PASS] #23 拥堵已校准: hasDesSim=True isUnapproved=False peakFactor=1.35 maxRhoPeak=0.808594
[PASS] #10 isStale=false: runId=simio-20261227-6495605c926d isStale=False scenarios=['draft-6a1-smoke']
[PASS] #42 保存草稿布局: status=200
[PASS] #10 isStale=true: isStale=True

SUMMARY: 16/16 通过
SMOKE_EXIT=0
```

- 收尾：已停止 uvicorn 进程；复查 `8018` 端口已释放、无残留 `uvicorn` 进程；
  `%TEMP%\layout-6a1-smoke` 目录已删除（探针临时目录与脚本同批清理）。

---

## §6 冻结资产与 `output/` 零变动核验

方法：对 `cases/benchmarks`、`profiles`、`output` 三个根目录递归取「相对路径 + 字节数 + SHA-256」快照，
冒烟前后各一次并做逐行比对。

| 冻结对象 | 口径 | 文件数 | 结论 |
| --- | --- | ---: | --- |
| 基准 JSON | `cases/benchmarks/bm_mfg_wh_01/**/*.json` | 9 | 零变动 |
| 冻结 Schema | `profiles/` 全部文件（19 个 `schemas/**/*.json` + `canonical_relations.json` + `README.md`） | 21 | 零变动 |
| `output/` 清单 | `output/` 递归全部文件 | 26 | 零变动 |

```
SNAPSHOT_LINES=74
AFTER_LINES=74
FREEZE_ZERO_CHANGE
```

补充：`git status --short -- cases/benchmarks profiles output docs/pdf data/raw web/ui` 输出为空；
`output/` 除 `README.md` 外被 `.gitignore` 忽略，故以哈希快照（而非 git）作为零变动证据。

> 口径说明：历史留档中的「9 / 21 / 26」对应上表三项；其中「21」为 `profiles/` 目录文件总数
> （含 `README.md` 与 `canonical_relations.json`），`profiles/schemas` 下的纯 Schema JSON 为 19 个。

---

## §7 微调与待拍板项（未静默放宽）

1. **计划车次口径冲突**：指令 §2.3 要求「仅汇总 `process_routing` + `from_to_trip`，排除主观关系流」，
   设计文档 §3.2 要求「仅取当前情景**可达**的」。当前实现按**指令字面**聚合全部 PR+FT 流线，
   不可达计划流线仍计入计划口径，并在 `unreachableActualPairs` / `warnings` 中暴露。**需拍板**。
2. **`simio_runs` 与草稿删除未级联**：`delete_scenario_records()`（既有方法）未纳入 `simio_runs`，
   指令只授权新增 3 个方法且改动会改变既有返回结构；草稿删除后可能残留 `simio_runs` 行。
   **独立复审结论：按最小改动补齐，见 §9（已收口）**。
3. **任务二门禁顺序**：大小门禁先于扩展名门禁（6 MB 的 `.txt` 返回 413 而非 400），与指令未明确顺序时的自然预期可能不同。
4. **`congestionPreview.after`**：仅在 `issues` 为空时计算，否则为 `null`（不提供「带病预览」）。
5. **`trustSummary` 占比合计**：断言使用 `pytest.approx(100.0, abs=0.01)`，未使用严格相等。
6. **下载文件名用 ASCII**：`#49` / `#50` 的 `Content-Disposition` 使用
   `bm_mfg_wh_01-actual-logistics-template.xlsx`、`{case_id}-{scenario_id}-simio.xlsx`，
   未写中文文件名（HTTP 头按 latin-1 编码，中文需 RFC 5987 `filename*=UTF-8''…`，本次未做）。**如需中文名可补**。
7. **`#47` / `#50` 参数区间**：请求模型未在 pydantic 层收窄取值区间，统一交由引擎校验并转
   `422 INVALID_PARAMETER`；未知字段由 `extra="forbid"` 转 `422 CONTRACT_VIOLATION`。
8. **`#10` 入库快照**：`persistReport=true` 时 `save_comparison()` 仍写既有负载（不含 `simioByScenario`），
   以保证既有入库内容逐位不变；如需把扩展字段一并入库，**需拍板**。

---

## §8 本阶段未覆盖 / 未执行

- 未接入真实 Simio 软件回传：`#51` 仅以构造负载验证两阶段门禁与冻结 Schema 写回。
- 未改动前端（`web/ui/` 为禁改资产）：`#47`–`#51` 与 `#10` 扩展尚无前端调用方。
- 未执行任何 `git add` / `commit` / `push`；工作区仍含用户自有未提交改动
  （`GEMINI.md`、`docs/README.md`、`docs/stage6a-realistic-logistics-and-simio-bridge-design.md`、`docs/hex/`），均未触碰。
- 下一步：等待**独立复审**与用户确认后，再按逐路径暂存方式分段提交。

---

## §9 独立复审收尾：`simio_runs` 级联清理（2026-12-27）

### 9.1 复审结论

- §7 第 1 / 3 / 4 项及 §7 其余条目（5–8）**确认维持现状**，本轮零改动；
- §7 第 2 项（草稿删除未清理 `simio_runs`）**按最小改动补齐**；
- 本轮仍**未执行任何 `git add` / `commit` / `push`**。

### 9.2 改动内容（最小）

| 相对路径 | 改动 |
| --- | --- |
| `engine/storage/sqlite_store.py` | `delete_scenario_records()` 清理表元组由 `("receipts", "solver_jobs", "governance_reviews")` 追加 `"simio_runs"`；docstring 同步说明（含「避免同名重建读到幽灵仿真记录」）。既有 4 表、DDL 与 WAL 锁序仍零改动 |
| `tests/test_api.py` | 新增 1 条用例 `test_stage6a1_delete_scenario_clears_simio_runs` |

既有断言核对（全仓检索 `removedRecords` / `delete_scenario_records`）：

- `tests/test_api.py` 既有删除用例仅按**单键**断言 `removedRecords["receipts"]`、`removedRecords["governance_reviews"]`，
  **不存在「键集合精确相等」断言**，故新增 `simio_runs` 键不破坏既有断言；
- 前端 `web/ui/src/api/types.ts` 中 `removedRecords: Record<string, number>`，按开放字典声明，无需改动
  （且 `web/ui/` 为禁改资产，本轮零改动）；
- 唯一调用方为 `web/api/routers/scenarios.py` 的 `#41` 删除接口，直接透传该字典。

新增用例断言链：草稿导入 Simio 落库 1 条 → `#41` 删除该草稿 → `removedRecords["simio_runs"] == 1`
且 `receipts` / `solver_jobs` / `governance_reviews` 三键仍在 → `list_simio_runs()` 为空、`latest_simio_run()` 为 `None`
→ 同名重建草稿后 `#10` 对比 `simioByScenario == {}`（不残留旧记录）→ 基准 JSON 哈希前后一致。

### 9.3 回归（收尾后重跑）

```
python -m ruff check engine web scripts tests
All checks passed!

python -m pytest -o addopts="" -q
........................................................................ [ 20%]
........................................................................ [ 40%]
........................................................................ [ 60%]
........................................................................ [ 80%]
......................................................................   [100%]
358 passed in 72.20s (0:01:12)
PYTEST_EXIT=0
```

全量用例由 §3 的 357 增至 **358**（净增 1 条，即本轮新增的级联清理用例）；0 failed / 0 error / 0 skip。

### 9.4 冻结资产复核（收尾后）

对 `cases/benchmarks`、`profiles`、`output` 重新取「相对路径 + 字节数 + SHA-256」快照（74 行），
与阶段基线快照逐行比对：

```
FINAL_LINES=74
FREEZE_ZERO_CHANGE
```

`git status --short -- cases/benchmarks profiles output docs/pdf data/raw web/ui` 输出为空；
`HEAD == origin/main == 13557821c7de133d3df969c0cece394a1ce8b2ef`（未提交、未推送）。

### 9.5 本轮新增遗留说明

- `#41` 删除返回体 `removedRecords` 由 3 个键变为 4 个键（新增 `simio_runs`）；前端按 `Record<string, number>` 兼容，无需改动。
- 其余待拍板项均已按复审结论维持现状，本轮**未新增**待拍板项。
