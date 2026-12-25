# 阶段 1 验证证据：确定性计算与自动寻路内核（Headless MVP）

- 验证日期：2026-12-25（含独立复核后 5 项收尾补丁的复验结果）
- 运行解释器：Python 3.12（Windows 本地环境；jsonschema / referencing / PyYAML / pytest / ruff 0.17.6）
- 基准算例：`cases/benchmarks/bm_mfg_wh_01`（只读，未做任何修改）
- 硬约束遵守情况：未改动 `profiles/`、`cases/`、`docs/pdf/`；未修改已冻结的 `profiles/schemas/bundles/calculation_receipt.schema.json`

## 1. 回归测试

执行命令：

```powershell
python -m pytest tests -q
```

结果：**53 passed**（`tests/test_contracts.py`、`test_geometry.py`、`test_routing.py`、`test_benchmark_golden.py`、`test_cli_and_storage.py`），覆盖黄金基准 6 条必过验收断言：

| 断言 | 对应测试 | 结果 |
| :--- | :--- | :--- |
| 1. 契约封口与隔离门禁（注入 `canvasColor`/`blenderAsset`/`conceptualCapex`、悬空 `targetRef`、19 份回执过 Schema） | `test_golden_1_contract_closure` + `test_contracts.py` | 通过 |
| 2. 同键流线合并累加（`flow-pr-02a` + `flow-pr-02b` = 30，贡献 150 m/日） | `test_golden_2_same_key_flows_are_summed_not_duplicated` | 通过 |
| 3. 限宽绕行（叉车流线不经 `e-door`，手推车流线经 `e-door`） | `test_golden_3_forklift_never_uses_narrow_door` | 通过 |
| 4. 数值精度（表 4 全部 TVD / 通道效率 / 工时 / 台数 / OPEX；排名与回收期按新口径断言） | `test_golden_4_*` | 通过 |
| 5. 负例门控与零穿墙回退（重叠 4.0 m²、`flow-pr-07` 断路、2 条净距违约、可达集合对齐） | `test_golden_5_*` | 通过 |
| 6. 分视图哈希隔离（表 6 摘要一致；改热力图 / Blender 视图不改变距离与工时） | `test_golden_6_view_hash_isolation` | 通过 |

本轮新增 5 条测试：

| 测试 | 校验内容 |
| :--- | :--- |
| `test_cost_multiplier_below_one_selects_minimum_weighted_path` | 含 `costMultiplier < 1.0` 的边时返回**精确最小加权路径**；加权代价并列时仍按节点 ID 序列字典序最小决胜 |
| `test_compare_all_ineligible_scenarios_yield_no_rank` | 全部情景都不合格时排名基准不存在，所有 `compareRankPrPct` 均为 `None` |
| `test_edge_loads_door_edge_carries_only_manual_cart` | s01 的 `e-door` 只承载手推车车次、无叉车车次；不可达流线不归属任何通道边 |
| `test_heatmap_summary_intensity_and_baseline_delta` | 出站 + 入站 = 合计；`deltaTotalIntensity` 基线为 0、候选为相对基线差值 |
| `test_html_body_uses_chinese_names_and_hides_internal_ids` | HTML 正文只含中文业务名称与中文标签，原始 ID / 枚举 / 哈希全部位于 `<details>` 工程视角块 |

独立复核（架构侧只读实跑，未改动 `engine/`、`scripts/`、`tests/`、`profiles/` 与 `cases/`）：

```powershell
python -m pytest -v      # → 53 passed，耗时 8.54s，退出码 0
#   test_benchmark_golden.py 16 / test_cli_and_storage.py 6 / test_contracts.py 14
#   test_geometry.py 7 / test_routing.py 10
python -m ruff check engine scripts tests   # → All checks passed!（0 错误，退出码 0）
```

## 2. 基准算例实算输出（与规格表 3~表 5 对照）

| 指标 | s01_baseline | s02_improved | s03_fault_injection |
| :--- | ---: | ---: | ---: |
| TVD_euclid（PR，m/日） | 3,574.1831 | 1,776.1250 | 2,934.8015 |
| TVD_actual（PR，m/日） | 5,840.0000 | 3,160.0000 | 4,908.3282 |
| 通道效率 PR | 61.20% | 56.21% | 59.79% |
| 通道效率 FT | 72.22% | 43.09% | 80.86% |
| TVD_euclid / actual（SU，权重·m） | 70.2922 / 99.0000 | 100.6231 / 135.0000 | 70.2922 / 99.0000 |
| 叉车总工时（h/日） | 3.309028 | 3.135417 | 2.820235 |
| 手推车总工时（h/日） | 1.365278 | 1.115278 | 1.394367 |
| 理论需求台数（叉车 / 手推车） | 1 / 1 | 1 / 1 | 1 / 1 |
| 年化运行成本（元/年） | 103,204.86 | 95,114.58 | 91,421.37 |
| 硬约束违约 / 预警 / 不可达 | 1 / 1 / 0 | 0 / 0 / 0 | 2 / 1 / 1 |
| 是否参与排名（`isEligibleForRanking`） | 否 | 是 | 否 |
| 排名得分（`compareRankPrPct`） | — | 100.00% | — |
| 相对基线年节约（元/年） | — | 8,090.28 | — |
| 简单投资回收期（年） | — | 14.83 | — |

对比结论（s02 相对 s01）：PR 实际总距减少 45.89%，年化运行成本节约 8,090.28 元（−7.84%），按未批准假设搬迁投资 120,000 元静态测算回收期 14.83 年。

s03 负例 4 项检出：

1. `STATION_OVERLAP`（hard_gate）：`role-dock-in` 与 `role-wh-raw` 重叠 4.0 m²；
2. `flow-pr-07` 断路：`UNREACHABLE / NO_AISLE_ACCESS`，不计入 TVD_actual 与 TVD_euclid；
3. `MIN_DISTANCE_VIOLATION`（hard_gate）：`rule-sep-wash-qa` 实测 2.0 m < 4.0 m；
4. `MIN_DISTANCE_VIOLATION`（warning）：`rule-sep-cnc-qa` 实测 5.0990 m < 6.0 m。

## 3. 通道段负荷与工位搬运强度（本轮新增输出）

`edgeLoads` / `heatmapSummary` 由 `engine/solvers/metrics.py` 的纯函数计算，挂入 `EvaluationResult`，并同时写入 `comparison.json`（`comparison.scenarios[*]` 与 `scenarios[*]`）与 HTML 报告。

- s01 `e-door`（净宽 1.8 m）：总车次 **50.0 车次/周期**，全部为手推车（`flow-pr-06`、`flow-pr-08`），**叉车车次为 0**——与断言 3「叉车不得穿窄门」互为印证；
- 通道边按声明顺序全量输出：s01 共 13 条（含 4 条零负荷边 `e-ws-wn`、`e-ee-en`、`e-wn-mn1`、`e-mn2-en`），s02 共 15 条，s03 共 11 条；
- 不可达流线不归属任何通道边：s03 的 `flow-pr-07` 未出现在任何 `edgeLoads.flowIds` 中；
- 工位强度按 `manufacturingRoles` 声明顺序输出 8 个工位（收货月台、原料货架区、CNC 粗加工区、CNC 精加工区、清洗与热处理区、精密三坐标检验区、总装线边区、成品发货区），出站 + 入站 = 合计，并分列 PR / FT / SU；
- `deltaTotalIntensity`：搬运强度由主锚点（流线、产量与载量）决定，与布局无关，因此本基准三个情景的差值**全为 0**；情景差异体现在距离、工时与成本，而非强度。

## 4. CLI 实跑留档

```powershell
python scripts/layout_cli.py validate --case cases/benchmarks/bm_mfg_wh_01
# → 契约校验通过（19 份 Schema + 5 条隔离检查 + 规范关系门禁全部通过）

python scripts/layout_cli.py compare --case cases/benchmarks/bm_mfg_wh_01 --out output/bm_mfg_wh_01
# → s01_baseline：TVD_actual(PR) 5,840.0000 m/日，通道效率 61.20%，年化成本 103,204.86 元/年，CompareRank —%，违约 1 硬 / 1 预警，不可达 0
# → s02_improved：TVD_actual(PR) 3,160.0000 m/日，通道效率 56.21%，年化成本 95,114.58 元/年，CompareRank 100.00%，违约 0 硬 / 0 预警，不可达 0，回收期 14.83 年
# → s03_fault_injection：TVD_actual(PR) 4,908.3282 m/日，通道效率 59.79%，年化成本 91,421.37 元/年，CompareRank —%，违约 2 硬 / 1 预警，不可达 1
# → JSON 报告：output/bm_mfg_wh_01/comparison.json；HTML 报告：output/bm_mfg_wh_01/comparison.html

python scripts/layout_cli.py receipts list
# → SQLite output/layout.db 中可查到 3 条回执
```

产物位置：`output/bm_mfg_wh_01/`（对比 JSON/HTML 与分情景回执）、`output/layout.db`（SQLite 回执与对比索引）。

HTML 报告结构复核：3 个 `<details>` 工程视角折叠块（每情景 1 个）、25 张表格、标签全部闭合；剔除折叠块后的正文扫描未出现 `hard_gate` / `NO_AISLE_ACCESS` / `STATION_OVERLAP` / `MIN_DISTANCE_VIOLATION` / `UNREACHABLE` / `flow-pr-*` / `role-*` / 节点编号 / `anchorSha256` / 英文搬运方式名。

## 5. 静态检查

```powershell
python -m ruff check engine scripts tests
# → All checks passed!
```

本轮修复内容（17 处，全部为安全自动修复 + 1 处手工删除）：

- 未使用符号 / 空 f-string：`engine/contracts.py` 的 `dataclasses.field`、`engine/solvers/evaluator.py` 的 `rule_ref`（手工删除）、`scripts/layout_cli.py` 的空 f-string；`engine/solvers/metrics.py` 的 `Sequence` 改为在新 `Protocol` 声明中使用；
- import 排序：`tests/test_benchmark_golden.py`；
- 文件末尾换行符（W292）：`engine/` 6 个文件、`scripts/layout_cli.py`、`tests/` 6 个文件。

## 6. 口径确认与遗留说明

1. **排名资格口径已确认（严格口径，不合格即 `None`）**：`isEligibleForRanking = false`（存在硬约束违约或不可达流线）时 `compareRankPrPct` 置 `None`，排名基准只在合格方案集合内取最小值。理由：若不合格方案继续以合格最优解的实际总距作分子，一旦某个重叠或断路方案的有效距离短于合格最优解，就会出现超过 100% 的失真得分；同时可避免不合格方案拉低排名基准。架构侧已同步 `docs/benchmark-mfg-wh-01-spec.md` 表 4（s01 改为「—（不参与排名）」并保留原全体口径参考值 `54.11%` 的备注）与 `docs/metrics-and-routing-spec.md` §3.2；本实现与规格一致，无需改动。
2. **OPEX 对比三项同口径置空已确认（不回退）**：基线或候选任一方存在不可达断路流线时，`annualOpexSaving`、`annualOpexDeltaPct` 与 `paybackYears` 一律置 `None`，与 `docs/metrics-and-routing-spec.md` §3.3 一致，避免前台同时出现「节约额为空、节约百分比却有数值」的矛盾展示。
3. **寻路确定性 tie-breaking 与规格 §4.2 一致**：反向最短路 `dist_to_goal` + 节点 ID 序列字典序最小；本轮已删除冗余的前向 A* 循环，模块 docstring 与实现同步。
4. **基线自身断路的处理**：若基线情景存在不可达流线，其 OPEX 口径同样不完整，此时任何候选的回收期与年度节约均置空（当前基准基线无断路，未触发）。
5. **s03 的 `annualOpex` 仍保留在回执中**（91,421.37 元/年，按可达集合计算）；HTML 报告已注明「存在不可达断路流线时工时与年化运行成本口径不完整」，未改动冻结回执 Schema。
6. **阶段 1 原始任务指令正文曾在「按流」处截断**，本轮仍按 `docs/metrics-and-routing-spec.md` 与 `docs/benchmark-mfg-wh-01-spec.md` 补齐实现；若截断部分另有约定，待补充后复核。
