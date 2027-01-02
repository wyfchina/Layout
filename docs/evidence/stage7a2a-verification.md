# 阶段 7A-2a 验证证据：模板与导入契约扩展 + create_case 全口径与十条换算边闭环

- 范围：`engine/exporters/template_exporter.py`、`engine/parsers/excel_importer.py`、
  `engine/parsers/case_builder.py` 与新增回归 `tests/test_7a2a_template_and_conversion.py`
- 结论：本轮改动与 7A-2a 验收硬断言逐条对应，本机全量回归全绿；**未 commit、未 push**（停审）
- 复审基线：`HEAD = f4be4b8`（7A-1 第十一次独立复审通过后提交），本轮改动全部在工作树

## 1. 模板契约扩展（9 个可选列）

| 页签 | 新增可选列 | 取值 / 落盘 | 缺省 |
| --- | --- | --- | --- |
| 1_项目信息 | PR/FT重叠状态 | 未确认 / 已确认互不重叠 / 存在重叠 → `unknown` / `disjoint_confirmed` / `overlapping` | `unknown` |
| 1_项目信息 | 默认物理来源 | 自动 / 仅工艺路线 / 仅起止车次 / 工艺与起止合并 → `auto` / `pr_only` / `ft_only` / `physical_pr_ft` | `auto` |
| 1_项目信息 | 默认排名指标 | 自动 / 工艺路线总距 / 起止车次总距 / 合并物理总距 / 主观关系评分 → `auto` / `tvdActualPr` / `tvdActualFt` / `tvdActualPhysical` / `tvdActualSu` | `auto` |
| 1_项目信息 | 每日班次数 / 每周工作天数 / 每月周数 / 每年月数 / 每年工作天数 | 非空写入 `case.yaml["periodConversion"]` | 不写该键 |
| 6_空间约束规则 | 是否启用 | 是 / 否 → `isActive: true / false` | `true` |

- 5 个换算参数列由 `PERIOD_CONVERSION_COLUMNS` 生成，键与中文列名直接取自
  `metric_policy.PERIOD_CONVERSION_KEYS` / `PERIOD_CONVERSION_KEY_LABELS`，**不另行硬编码**，严格 1:1
  （`shiftsPerDay` / `daysPerWeek` / `weeksPerMonth` / `monthsPerYear` / `daysPerYear`）。
- `SheetSpec` 新增 `optional_headers` 与 `required_headers`；导入侧只按 `required_headers` 判缺表头，
  **旧 4A 模板缺 9 列不报错**，按安全默认值解析。
- 每个新增列均附第 2 行中文填写说明；3 个口径枚举列与「是否启用」带 Excel 下拉。
- 模板示例行的新增列一律留空，示例导入仍走安全默认值。

## 2. 导入层更严规则与策略层边界

导入层（仅 Excel 录入入口，**未修改** `metric_policy.normalize_period_conversion()`）：

- 换算参数列一旦填写非空内容，解析为**非数值 / 布尔 / 非有限数（NaN、±Infinity）/ 溢出超大整数 / `<= 0`**
  一律在导入层报行/列级中文错误，错误码 `INVALID_PERIOD_CONVERSION_VALUE`；
  `dryRun=False` 由接口层返 `422 IMPORT_VALIDATION_FAILED`，零写盘，绝不把非正换算值写入 `case.yaml`。
- 其余全部数值列统一改走严格入口 `_cell_number` / `_cell_integer`：非有限数与溢出超大整数报
  `INVALID_NUMERIC_VALUE`（既有「空白 / 无法解析文本按未填处理」口径不变）。
- 6_空间约束规则 新增 `minDistanceM <= maxDistanceM` 校验（`INVALID_RULE_DISTANCE_RANGE`），并落盘 `isActive`。
- 口径组合冲突：`defaultPhysicalFlowScope == physical_pr_ft` 或 `defaultRankingMetric == tvdActualPhysical`
  且 `prFtOverlapStatus != disjoint_confirmed` → 导入层报 `SCOPE_CONFLICT_PR_FT_OVERLAP`。
- 策略层边界保持不变（已加回归断言）：`normalize_period_conversion({"daysPerWeek": 0})` 仍丢弃为 `{}`，
  `resolve_period_conversion` 仍按 `PERIOD_CONVERSION_MISSING` 报缺参。

## 3. 跨周期换算调用精确契约

导入层对**每条物料**调用：

```python
mp.resolve_period_conversion(
    material_period_unit,
    evaluation_period,
    period_conversion,
    periods_per_year=periods_per_year,
    case_period_unit=evaluation_period,  # 必须显式传入
)
```

- 按日案例据此启用 `periodsPerYear` 参与 `per_day ↔ per_year` 换算与冲突检测；
  非按日案例不误用 `periodsPerYear`（已加回归：按周案例缺参必须报 `PERIOD_CONVERSION_MISSING`）。
- 「参数缺失」与「路径设置冲突」由策略层原样给出中文说明：前者列出缺失的中文参数名，
  后者列出冲突路径与倍率；导入层文案**不含**「补充缺失参数」，且冲突错误码为 `PERIOD_CONVERSION_CONFLICT`。
- 预检在落盘前执行（`mode="create_case"`），冲突 / 缺参一律零写盘。

## 4. create_case 落盘与 initial_receipt_summary()

- `build_case_meta()` 新增四个**可选**关键字参数（`pr_ft_overlap_status` / `default_physical_flow_scope` /
  `default_ranking_metric` / `period_conversion`），缺省 `unknown` / `auto` / `auto` / 不写 `periodConversion`，
  旧调用方无需改动。
- `initial_receipt_summary()` 保持**纯内存评估、不写 SQLite**；回执摘要从 `evaluate_scenario()` 产出的实际
  `result.receipt` 读取，新增返回 `policyVersion`、`configSnapshot`、`metricSummary`（含
  `periodConversionsApplied` / `periodConversionErrors` / `metricAvailability`），
  `inputHashes.effectiveConfigSha256` 一并返回。

## 5. 验收硬断言对照

| 断言 | 覆盖测试 | 结果 |
| --- | --- | --- |
| 旧模板（缺 9 列）可建案，`prFtOverlapStatus="unknown"`、规则 `isActive=True` | `test_old_template_without_new_columns_still_creates_case` | 通过 |
| 10 条有向换算边逐条经 Excel 导入建案并核对评估倍率 | `test_period_conversion_edges_via_excel_import`（11 参数化：10 边 + 多跳） | 通过 |
| 多跳 `per_month → per_day`（`weeksPerMonth=4`、`daysPerWeek=5` → ×0.05） | 同上（`per_month->per_day`） | 通过 |
| 按日派生 `per_year → per_day`（`periodsPerYear=250`、不填 `daysPerYear` → ×0.004） | `test_derived_per_year_to_per_day_uses_case_period_unit` | 通过 |
| 冲突反例（`periodsPerYear=250` + `daysPerYear=300`；`5×4×12=240` + `daysPerYear=300`）→ 422 零写盘、中文列冲突路径与倍率、不含「补充缺失参数」 | `test_conflicting_conversion_paths_blocked_zero_write`（2 参数化）、`test_conflicting_conversion_paths_return_422_without_writing` | 通过 |
| 换算参数填 `0` / `-5` → `dryRun=True` 定位到单元格的中文 error；`dryRun=False` 422 零写盘 | `test_invalid_conversion_values_reported_at_cell`（8 参数化）、`test_non_positive_conversion_value_returns_422_without_writing` | 通过 |
| 非有限值（换算参数列 + 普通数值列）经 **HTTP 提交** 返 `422 IMPORT_VALIDATION_FAILED`、案例目录未创建、SQLite 未创建 | `test_non_finite_values_return_422_without_writing`（7 参数化）、对照组 `test_valid_http_import_creates_case_without_sqlite` | 通过（复审补测，见 §9） |
| 策略层单测未变（`<= 0` 仍丢弃按缺参） | `test_strategy_layer_still_drops_non_positive_conversion_params` | 通过 |
| `disjoint_confirmed + physical_pr_ft` 建案后按 PR+FT 合并排名 | `test_disjoint_confirmed_physical_pr_ft_ranks_by_merged_pr_and_ft` | 通过 |
| 是否启用=否 → `isActive=False` 不触发违约；改为是 → 触发违约 | `test_inactive_rule_does_not_trigger_violation` | 通过 |
| 组合冲突与非有限值 422 零写盘且不建 SQLite | `test_scope_conflict_returns_422_without_sqlite`、`test_non_positive_conversion_value_returns_422_without_writing`、`test_conflicting_conversion_paths_return_422_without_writing` | 通过 |
| 回执摘要含 `policyVersion` / `configSnapshot` / `metricSummary` / `effectiveConfigSha256`，且不建 SQLite | `test_receipt_summary_exposes_policy_snapshot_and_hashes` | 通过 |

十条有向边的实测倍率（`material → case`）：

| # | 方向 | 参数 | 实测倍率 |
| --- | --- | --- | --- |
| 1 | per_shift → per_day | shiftsPerDay=2 | 2 |
| 2 | per_day → per_shift | shiftsPerDay=2 | 0.5 |
| 3 | per_day → per_week | daysPerWeek=5 | 5 |
| 4 | per_week → per_day | daysPerWeek=5 | 0.2 |
| 5 | per_week → per_month | weeksPerMonth=4 | 4 |
| 6 | per_month → per_week | weeksPerMonth=4 | 0.25 |
| 7 | per_month → per_year | monthsPerYear=12 | 12 |
| 8 | per_year → per_month | monthsPerYear=12 | 1/12 |
| 9 | per_day → per_year | daysPerYear=250 | 250 |
| 10 | per_year → per_day | daysPerYear=250 | 0.004 |
| 11 | per_month → per_day（多跳） | weeksPerMonth=4、daysPerWeek=5 | 0.05 |
| 12 | per_year → per_day（按日派生） | 案例 per_day、periodsPerYear=250 | 0.004 |

## 6. 本机复验结果

- `python -m pytest -o addopts="" -q -rs`：**685 passed / 1 skipped / 0 failed**
  （唯一 skip：`tests/test_reproducibility_7a1.py:1009`，当前环境 Gurobi 可用，只覆盖无许可报错分支）；
  其中本轮新增 `tests/test_7a2a_template_and_conversion.py` **47 项全绿**（含独立复审补测 8 项），
  7A-1 既有回归全部保持通过。
- `python -m ruff check .`：仅 **2 条 `I001` 基线**（`integrations/cdm_uns/bundle_importer.py:12`、
  `tests/test_bl006_cdm_uns_integration.py:3`）；本轮改动文件单独核对
  （`template_exporter.py` / `excel_importer.py` / `case_builder.py` / `test_7a2a_template_and_conversion.py`）
  结果为 **All checks passed**（0 新增）。
- 静态核对 `verify_static.py`：`SCHEMA files=19 errors=0`、`FROZEN files=13 mismatch=0`、
  `ROUTES current=52 expected=52`（missing / extra 均为空）——路由数与 13 份冻结基准零变动。
- `py_compile`（三个改动模块）exit 0；改动文件保持 LF（`crlf_pairs=0`）；
  Git 的「LF will be replaced by CRLF」为 `core.autocrlf=true` 既有提示，非本轮引入。
- 前端 `web/ui` 本轮未改动，未重跑 build / vitest。
- 本机依赖版本：`fastapi 0.135.2`、`starlette 1.0.0`、`openpyxl 3.1.5`（见 §9.3 环境差异说明）。

## 7. 本轮改动文件（相对仓库根目录）

- `engine/exporters/template_exporter.py`（+80 / −2：9 个可选列、标签映射、`optional_headers` / `required_headers`）
- `engine/parsers/excel_importer.py`（+267 / −43：严格数值入口、换算参数与口径列解析、规则 `isActive` 与距离区间、
  逐物料换算预检、`ImportIssue.code`）
- `engine/parsers/case_builder.py`（+24 / −2：`build_case_meta()` 四个可选口径参数、`initial_receipt_summary()` 回执摘要扩展）
- `tests/test_7a2a_template_and_conversion.py`（新增，47 项：39 项主体 + 8 项复审补测）
- `docs/evidence/stage7a2a-verification.md`（本文件，新增）

未触碰：`cases/benchmarks/`（13 份冻结基准）、`docs/pdf/`、`data/raw/`、`output/`、`web/ui/`、
`docs/hex/`（按约定排除，保持未跟踪）、`docs/manufacture/`（冻结资产，保持未跟踪）。
策略层 `engine/solvers/metric_policy.py` 与 `engine/solvers/period_switch.py` **本轮未修改**。

## 8. 已知边界与待复审

1. 指令中「建案后 #10 按 PR+FT 合并排名」的 `#10` 编号未在仓库内找到对应条目，本轮按
   「合并口径生效（`effectiveLogisticsScope=physical_pr_ft`）+ `tvdActualPhysical` 可用 + PR/FT 双源激活」
   断言；若 `#10` 另指特定接口或规格条目，请复审时指明。
2. 逐物料换算预检只在 `mode="create_case"` 执行；`update_anchors` 模式沿用目标案例既有
   `periodConversion` 与评价周期，本轮未新增预检（避免与既有更新语义冲突）。
3. REST `POST /api/cases`（空白建案）本轮未扩展口径字段，仍走 `build_case_meta()` 安全默认值；
   路由数保持 52 不变。
4. `ImportIssue` 新增 `code` 字段并随 `to_dict()` 输出（缺省 `null`），接口层 `issues[]` 结构向后兼容。
5. 导入层对「非数值文本」在**非换算列**上仍沿用既有「按未填处理」口径（只拒绝非有限数与溢出超大整数）；
   换算参数列则对非数值 / 布尔一律报错。
6. 本轮未 commit、未 push，等待独立复审。

## 9. 独立复审补测（HTTP 端到端非有限值）

复审意见：非有限换算值与普通数值列的 NaN 此前只覆盖预检路径，HTTP 提交路径缺少断言。已补：

### 9.1 新增用例（8 项，全部通过）

`tests/test_7a2a_template_and_conversion.py` 第 7 节：

- `test_non_finite_values_return_422_without_writing`（7 参数化，走 `POST /api/cases/import/excel` 且 `dryRun=false`）：

| 场景 | 页签 / 列 | 单元格值 | 期望错误码 |
| --- | --- | --- | --- |
| conversion-nan | 1_项目信息 / 每周工作天数 | `NaN` | `INVALID_PERIOD_CONVERSION_VALUE` |
| conversion-infinity | 1_项目信息 / 每日班次数 | `Infinity` | `INVALID_PERIOD_CONVERSION_VALUE` |
| conversion-negative-infinity | 1_项目信息 / 每年月数 | `-Infinity` | `INVALID_PERIOD_CONVERSION_VALUE` |
| conversion-overflow-text | 1_项目信息 / 每年工作天数 | `1e999` | `INVALID_PERIOD_CONVERSION_VALUE` |
| numeric-column-nan | 3_物料与产量 / 计划产量 | `NaN` | `INVALID_NUMERIC_VALUE` |
| numeric-column-infinity | 3_物料与产量 / 计划产量 | `Infinity` | `INVALID_NUMERIC_VALUE` |
| numeric-column-overflow-text | 3_物料与产量 / 计划产量 | `1e999` | `INVALID_NUMERIC_VALUE` |

  每个场景均断言：`status_code == 422`、`errorCode == "IMPORT_VALIDATION_FAILED"`、
  `issues[]` 中存在定位到该页签/行/列且错误码匹配的条目、
  **案例目录未创建**（`workspaces_dir / demo-shop-01` 不存在，工作区目录为空或不存在）、
  **SQLite 未创建**（`db_path` 不存在）。
- `test_valid_http_import_creates_case_without_sqlite`（对照组）：同一 HTTP 入口在内容合法时返 `201`、
  案例目录与 `case.yaml` 落盘、`receiptSummary.inputHashes.effectiveConfigSha256` 存在，
  且**仍不建 SQLite**——证明上面的「零写盘 / 不建 SQLite」断言不是恒真。

### 9.2 复验结果

- 7A-2a 专项：`tests/test_7a2a_template_and_conversion.py` **47 passed**（原 39 + 补测 8）。
- 全量：`pytest -o addopts="" -q -rs` **685 passed / 1 skipped / 0 failed**。
- `ruff check`（本轮四个改动文件）：**All checks passed**；全仓仍为 2 条 `I001` 基线，无新增。
- 未修改任何业务代码：补测只新增测试用例，实现与上一轮一致。

### 9.2.1 「零写盘 / 不建 SQLite」非恒真性实测留档

用同一 HTTP 入口（`dryRun=false`、`mode=create_case`）在隔离临时工作区实测三组提交：

| 提交内容 | HTTP | `errorCode` | `caseId` | 工作区 | SQLite |
| --- | --- | --- | --- | --- | --- |
| 合法（对照组） | 201 | — | `demo-shop-01` | 已创建 `workspaces/demo-shop-01`（含 `case.yaml`） | 未创建 |
| 换算参数列 `NaN`（每周工作天数） | 422 | `IMPORT_VALIDATION_FAILED` | 无 | **目录未被创建**（`workspaces` 不存在） | 未创建 |
| 普通数值列 `NaN`（3_物料与产量 / 计划产量） | 422 | `IMPORT_VALIDATION_FAILED` | 无 | **目录未被创建** | 未创建 |

- 合法提交确实落盘为 `demo-shop-01`，因此负例中的
  `not (workspaces_dir / "demo-shop-01").exists()` 与「工作区无任何落盘内容」两条断言具备实际约束力，
  不是恒真。
- 负例实际返回的定位信息（示例，普通数值列 NaN）：
  `3_物料与产量 / 计划产量 / 第 3 行 / INVALID_NUMERIC_VALUE`
  「计划产量 必须是有限数值（收到非有限数：NaN），请改为有限数字。」
- 观察项（不影响阻断与零写盘）：被导入层拒绝后，同一单元格还会附带一条**无 `code`** 的
  「计划产量为必填项…」error——下游必填校验把被拒值当作未填。两条同为 error、同样阻断，
  文案略有重复；本轮未改业务代码，如需统一留待后续。

### 9.3 复审环境差异说明（非本轮改动引起）

- 复审机未安装 Gurobi：本机 `gurobipy 12.0.0` 有许可，相关用例在本机通过（唯一 skip 为
  `tests/test_reproducibility_7a1.py:1009` 的「无许可报错分支」用例）。
- 复审机 `fastapi 0.170.9 / starlette 1.11.2` 下 `app.routes` 只看到 18 个路由对象（嵌套路由未展开），
  既有 `tests/test_api.py:1210` 的 `== 52` 断言因此失败；本机 `fastapi 0.135.2 / starlette 1.0.0` 通过。
  本轮**未新增、未删除任何路由**，`verify_static.py` 复核 `ROUTES current=52 expected=52`（missing / extra 空）。
- 上述差异与本轮改动无因果关系；如需在复审机复现全绿，需对齐依赖版本或改为按展开后的路由集合计数
  （属独立事项，本轮未改动该测试）。
