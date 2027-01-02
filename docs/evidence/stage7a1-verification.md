# 阶段 7A-1 验证证据（后端契约 / 引擎 / 存储 / 导出 / 既有 API 最小适配；含独立复审后专项返修）

> 状态：**7A-1 四个内部步骤（7A-1.1 → 7A-1.4）已完成；独立复审提出的七类必修问题已完成专项返修并补齐永久回归测试。全部改动未 commit、未 push，停在 Git 提交前等待再次独立复审。**
> 返修定位为 **7A-1 内部收口**：维持原阶段划分，不扩充新功能；7A-2 未启动；未做任何前端改动（7A-3）。

- 实施指令：`instructions/阶段7A-1开发实施指令-整合评审补充版.md`（云端副本，27,778 bytes）
- 返修依据：`review/阶段7A-1独立复审与返修指令.md`（118 行；sha256 `b26cf6364a5fcea94ccc1207674415eff90cf9b86bbd875cd4dd55449a3f9ebe`）
- 复审证据包：`review/阶段7A-1独立复审证据.zip`（sha256 `92f53cca9e085319580010ad24b1f55c31fa160c778dbcedaa3b30b114bb5c1d`），复现脚本解压于 `review/evidence/`（`checks.py` / `api.py` / `solver.py`）
- 设计依据：`docs/stage7a-metric-consistency-and-blank-case-modeling-modeling-design.md`（v0.2，仓库内未跟踪，用户自有）
- 仓库：`/home/user/Doubao/chats/38461881103384322/Layout`，`main = origin/main = 6e9eae3a7f70f0a0339533418efaeeab6a72108c`
- 记录时间：2027-01-01（云主机 vm，UTC+8）

---

## 1. 基线与环境

### 1.1 环境（云端执行；本机仅作同步镜像）

| 项 | 值 |
| --- | --- |
| 主机 | 云主机 `vm`，Ubuntu 22.04.5，4 核 / 7.9 GiB |
| Python | `.venv`（uv，CPython 3.12.11） |
| Node | Node 22.24 / npm 10.9（`web/ui/node_modules` 已 `npm ci`） |
| 关键依赖 | `ortools`、`pillow`、`ezdxf`、`sc-cdm-core 0.3.1`（迁移包 wheel，sha256 与本地一致）、`gurobipy 12.0.0`（**内置许可已于 2026-11-23 过期**） |
| 隔离手段 | 全部验证使用内存对象 / 基准案例内存副本 / 临时 SQLite / 临时 workspaces；**未连接真实 `output/layout.db`** |

### 1.2 云端与本机环境差异（保留）

| 项 | 云主机 `vm`（执行环境） | 本机 `LAPTOP-M9TQRP2Q`（镜像 / 复审环境） |
| --- | --- | --- |
| Gurobi 许可 | `probe_gurobi() = {'available': False, 'version': '12.0.0', 'reason': 'GUROBI_LICENSE_ERROR'}` | 节点锁定许可（`TYPE=NODE` / `HOSTNAME=LAPTOP-M9TQRP2Q`）可用，**不可搬迁** |
| HEAD 后端基线 | `364 passed / 6 failed / 1 skipped` | `371 passed`（复审实测） |
| 差异原因 | 6 条失败全部来自 Gurobi 许可 | 有许可，故全绿 |
| 结论边界 | **云端不得宣称 Gurobi 通过** | 复审方已用本机许可完成 Gurobi 对齐验收 |

### 1.3 返修后实测（当前工作树）

| 检查 | 命令 | 结果 |
| --- | --- | --- |
| 后端全量 | `.venv/bin/python -m pytest -o addopts="" -q` | **`6 failed, 472 passed, 2 skipped, 1 warning in 63.49s`** |
| 云端验收门禁（**已拍板：接受 skip**，命令见 §3） | 全量 + 6 条许可失败用例 `--deselect` | **`472 passed, 2 skipped, 6 deselected, 1 warning in 51.98s`，exit 0** |
| 7A-1 专项（4 个文件） | `... -q tests/test_metric_policy_7a1.py tests/test_reproducibility_7a1.py tests/test_7a1_rework.py tests/test_simio_bridge.py` | **`122 passed, 1 skipped in 6.86s`** |
| 其中返修专项 | `... -q tests/test_7a1_rework.py` | **`39 passed`** |
| 其中 Simio 桥 | `... -q tests/test_simio_bridge.py` | **`15 passed`** |
| Ruff（全仓） | `.venv/bin/python -m ruff check .` | 2 条 `I001`，**与 HEAD 基线逐条一致**（未新增） |
| Ruff（本轮改动文件） | `ruff check engine/solvers/period_switch.py engine/solvers/optimizer.py web/api/routers/{compare,cases,optimize,dxf_export}.py engine/adapters/simio_bridge.py engine/ai_governance/reviewer.py engine/storage/sqlite_store.py tests/test_7a1_rework.py tests/test_reproducibility_7a1.py tests/test_simio_bridge.py` | All checks passed |
| 前端构建 | `cd web/ui && npm run build` | exit 0 |
| 前端单测 | `cd web/ui && npm test -- --run` | `286 passed / 10 files`，exit 0 |

失败与跳过身份（逐条）：

- `6 failed` 全部位于 `tests/test_gurobi_solver.py`，与 **HEAD 基线同一集合**（`test_probe_gurobi_reports_available_license`、`test_gurobi_mip_matches_golden_start_values[s01_baseline]`、`[s02_improved]`、`test_native_miqp_branch_matches_bruteforce_and_authority`、`test_linearized_milp_branch_proxy_equals_authority`、`test_cancel_event_stops_gurobi_solver_directly`）。失败形态由「回退后断言失败」变为「显式 Gurobi 直接抛 `GurobiBackendUnavailableError`」（返修要求：显式要求 Gurobi 不得回退），根因仍为许可过期。
- `2 skipped` = `tests/test_pareto.py:120`（基线按设计 skip）+ `tests/test_reproducibility_7a1.py::test_ac12_gurobi_alignment_uses_the_real_mip_backend`（**云端无许可如实 skip，不记作通过**）。
- **云端验收门禁（2027-01-01 已拍板：接受 skip，不申请节点许可 / 不升级依赖）**：对 6 条许可失败用例显式 `--deselect` 后复跑，**exit 0、`472 passed, 2 skipped, 6 deselected`**；2 条 skip 的原因均为 `GUROBI_LICENSE_ERROR` 且带明确跳过说明（Pareto 一致性比对、Gurobi 真实后端对齐），**不属于通过**；Gurobi 路径的真实验收仍以本机许可下的复审结果为准（§13.1）。
- 未删除任何测试、未放宽任何断言；返修过程中出现的 1 项 `tests/test_api.py::test_stage5a1_dxf_export_and_from_to_routes` 失败已定位为**导出端核验口径实现缺陷**并修复（见 §12.3），非测试侧让步。

---

## 2. 变更文件清单

### 2.1 本轮新建（未跟踪，未提交）

| 相对路径 | 说明 |
| --- | --- |
| `engine/solvers/metric_policy.py` | 口径策略纯函数模块（`POLICY_VERSION="7a.1"`） |
| `engine/solvers/period_switch.py` | **返修新增**：整案切周期**生产**纯计算预检 `preview_period_switch(...)`（纯内存、零写盘；SU 不做年度化；缺倍率抛 `PERIOD_CONVERSION_MISSING`；`EQUIVALENCE_REL_TOL = 1e-9`） |
| `tests/test_metric_policy_7a1.py` | 策略层专项，40 项 |
| `tests/test_reproducibility_7a1.py` | 引擎/存储/外围/导出/Pareto 专项（含返修后的 Gurobi 真实后端用例） |
| `tests/test_7a1_rework.py` | **返修新增**：七类问题 + SA/TS 独立评分 + 切周期预检，39 项 |
| `docs/evidence/stage7a1-verification.md` | 本文件 |

### 2.2 本轮修改（已跟踪，未提交；共 47 个文件属 7A-1）

契约与 Schema：`profiles/schemas/common/metadata.schema.json`、`profiles/schemas/bundles/calculation_receipt.schema.json`、`profiles/schemas/views/solver_opt.schema.json`、`profiles/schemas/objects/SpatialConstraintRule.schema.json`、`engine/contracts.py`

引擎：`engine/parsers/case_loader.py`、`engine/solvers/{metrics,evaluator,optimizer,gurobi_solver,feasibility,pareto,realistic_logistics,sensitivity}.py`、`engine/parsers/{actual_logistics,hexaly_excel_importer}.py`、`engine/adapters/simio_bridge.py`、`engine/exporters/{hexaly_excel_exporter,dxf_exporter,report_exporter}.py`、`engine/storage/sqlite_store.py`、`engine/ai_governance/{snapshot,reviewer,__init__}.py`

接口与脚本：`web/api/{main,schemas,deps,jobs}.py`、`web/api/routers/{governance,compare,optimize,logistics_simio,advanced_solvers,cases,scenarios,dxf_export}.py`、`scripts/layout_cli.py`

测试侧（历史轨显式口径 + 迁移登记）：`tests/conftest.py`、`tests/test_{actual_logistics,ai_governance,api,benchmark_golden,cli_and_storage,pareto,realistic_logistics,simio_bridge,slot_generator}.py`

**返修集中修改**（在上述集合内）：`engine/adapters/simio_bridge.py`、`engine/solvers/optimizer.py`、`engine/storage/sqlite_store.py`、`engine/ai_governance/reviewer.py`、`web/api/routers/{compare,cases,optimize,dxf_export}.py`、`tests/test_simio_bridge.py`、`tests/test_reproducibility_7a1.py`。

### 2.3 用户自有内容（**未纳入本次改动、禁止纳入提交**）

- 已跟踪修改：`GEMINI.md`、`docs/README.md` —— 迁移包还原的本地未提交内容
- 未跟踪：`docs/hex/`（永久禁止纳入提交/移动/删除）、`docs/manufacture/`、`docs/stage7a-metric-consistency-and-blank-case-modeling-modeling-design.md`

`git diff --stat` 合计：**49 files changed, 3595 insertions(+), 492 deletions(-)**（含上述 2 个用户自有文件）。

---

## 3. 命令与退出码（可复现配方）

```bash
cd /home/user/Doubao/chats/38461881103384322/Layout

# 后端全量 / 专项
.venv/bin/python -m pytest -o addopts="" -q                       # exit 1（6 条 Gurobi 许可失败，与基线同集合）
.venv/bin/python -m pytest -o addopts="" -q \
  tests/test_metric_policy_7a1.py tests/test_reproducibility_7a1.py \
  tests/test_7a1_rework.py tests/test_simio_bridge.py              # exit 0（1 skip：Gurobi 对齐）

# 云端验收门禁（已拍板：接受 skip；显式剔除 6 条许可失败用例，exit 0）
.venv/bin/python -m pytest -o addopts="" -q \
  --deselect tests/test_gurobi_solver.py::test_probe_gurobi_reports_available_license \
  --deselect 'tests/test_gurobi_solver.py::test_gurobi_mip_matches_golden_start_values[s01_baseline]' \
  --deselect 'tests/test_gurobi_solver.py::test_gurobi_mip_matches_golden_start_values[s02_improved]' \
  --deselect tests/test_gurobi_solver.py::test_native_miqp_branch_matches_bruteforce_and_authority \
  --deselect tests/test_gurobi_solver.py::test_linearized_milp_branch_proxy_equals_authority \
  --deselect tests/test_gurobi_solver.py::test_cancel_event_stops_gurobi_solver_directly
# 实测：472 passed, 2 skipped, 6 deselected（2 skip 均为 GUROBI_LICENSE_ERROR，不记作通过）

# 静态检查
.venv/bin/python -m ruff check .                                    # exit 1（2 条基线 I001）

# 前端
cd web/ui && npm run build && npm test -- --run                     # exit 0 / exit 0

# 复审方脚本（必须在隔离副本根目录执行，禁止在原仓库执行）
rsync -a --exclude '.git' --exclude '.venv' --exclude 'node_modules' \
      --exclude 'output' --exclude 'docs/hex' Layout/ /tmp/layout-candidate/
cd /tmp/layout-candidate && $WS/Layout/.venv/bin/python $WS/review/evidence/{checks,api,solver}.py
```

基线对比使用只读基线树（不改动仓库）：`git archive HEAD | tar -x -C /tmp/layout-baseline`。

---

## 4. 专项断言与实测值

### 4.1 AC 覆盖映射（返修后判定）

| AC | 覆盖位置（测试文件 :: 用例） | 返修后判定 |
| --- | --- | --- |
| AC-01 纯 FT 排名 | `test_metric_policy_7a1.py`（AC-01 组）+ `test_7a1_rework.py::test_rework1_*` | 通过 |
| AC-02 纯 SU / 零成本可区分 | `test_metric_policy_7a1.py`（AC-02 组）+ `test_reproducibility_7a1.py`（引擎侧、Simio `demands == []`）+ `test_7a1_rework.py::test_rework2_pure_subjective_optimization_has_no_economics` | 通过（纯 SU 寻优 `annualOpexSaving = null`；不再因缺换算 / 物理歧义被阻断） |
| AC-03 PR+FT 歧义 / 显式单源 / 确认合并 | 策略层 + 引擎层 + 422 信封；`test_7a1_rework.py::test_rework1_metric_implies_single_source_and_contradiction_is_rejected`、`::test_rework1_metric_only_equals_explicit_source_bit_for_bit` | 通过（矛盾请求 422 `SCOPE_METRIC_MISMATCH`；未确认独立的显式合并 422 `SCOPE_CONFLICT_PR_FT_OVERLAP`；仅传 FT 指标与显式 `ft_only` 逐位一致） |
| AC-04 无有效数据 | `test_metric_policy_7a1.py` + `test_7a1_rework.py::test_rework_no_valid_data_case_produces_no_recommendation` | 通过 |
| AC-05 并列最优 | `test_metric_policy_7a1.py`（`{A,B}` + `isTie`、容差内外、换序不变） | 通过 |
| AC-06 五种周期单位 + 非日周期 HTML/DXF | `test_metric_policy_7a1.py`（字典/换算/错误码）+ `test_reproducibility_7a1.py::test_ac06_html_and_dxf_render_the_actual_period_unit`、`::test_ac06_export_does_not_fix_the_physical_source_to_pr` + `test_7a1_rework.py::test_rework3_*`、`::test_rework_period_switch_*` | 通过（缺换算时导出 / 寻优 / 仿真 / 敏感性 / 拥堵 / Pareto 全部 422 `PERIOD_CONVERSION_MISSING`，不再静默按 1 折算；新增整案切周期生产预检） |
| AC-07 | 属 7A-3（前端闭环），本阶段不涉及 | 未启动 |
| AC-08 四口径逐项核对 | `test_reproducibility_7a1.py`（距离/工时/台数/年成本/通道负荷/交叉冲突/真实物流/对账/Simio；SU 贡献为零） | 通过（真实物流 SU 恒排除，见 §6.1） |
| AC-09 可复现与失效联动 | `test_reproducibility_7a1.py`（摘要/快照/编号/存储、治理 stale、Simio 指纹、旧库幂等、历史未核验）+ `test_7a1_rework.py::test_rework4_*`、`::test_rework5_*`、`::test_rework6_*` | 通过（改权重必改编号；回执主键 == 正文编号；治理签认按**实际报告**摘要核验；Simio 三态在比较与拥堵两侧一致） |
| AC-10 日周等效 | `test_reproducibility_7a1.py`（数值链 + 基准案例端到端等价）+ `test_7a1_rework.py::test_rework_period_switch_preview_is_annually_equivalent` | 通过（按日→按周 `daysPerWeek=5` 等效 `equivalent=True`、年成本一致；`keep_ft_original=True` → `equivalent=False` 并列出年度影响） |
| AC-11 排名资格门禁 | `test_metric_policy_7a1.py` + `test_7a1_rework.py::test_rework2_unreachable_subjective_flow_is_not_recommended`、`::test_rework_broken_layout_candidate_is_ranked_last_and_marked` | 通过（断路方案 `isEligibleForRanking=false`、不得因漏算被推荐；不可信候选「排序在后 + 标记」而非硬过滤） |
| AC-12 目标与 Pareto 内层透传 | `test_metric_policy_7a1.py` + `test_reproducibility_7a1.py`（Pareto 端到端）+ `test_7a1_rework.py::test_rework7_*` | Pareto 与预检一致性**通过**；**Gurobi 对齐云端未验证**（无许可如实 skip，见 §13.1） |
| AC-13 空间规则启用/停用/重新启用 | `test_reproducibility_7a1.py`（引擎前置） | 通过（引擎前置一致性）；**「具体非原位槽及其合法性」待补验**（见 §13.2） |

### 4.2 关键实测值（基准副本 `bm_mfg_wh_01` / `s02_improved`）

| 口径 | 搬运距离 (m) | 年运行成本 (元) | 备注 |
| --- | --- | --- | --- |
| 仅 PR（`pr_only`） | `tvdActualPr = 3160.0` | `85479.16666666667` | `tvdActualFt = 780.0`、`tvdActualSu = 135.0` 仍分列可读 |
| 仅 FT（`ft_only`） | `tvdActualFt = 780.0` | `9635.416666666666` | 经济项仅来自 `perSource.FT` |
| 确认合并（`physical_pr_ft`） | `tvdActualPhysical = 3940.0`（= 3160.0 + 780.0） | `95114.58333333333` | `tvdActualPhysical` 可用 |
| 未选源（缺省 `unknown`） | 分列可读 | 占位 `0.0` | `physicalAggregateStatus = ambiguous_pr_ft`、`requiresUserChoice = true`、`resolvedScope = null`、经济三项 `available = false` |
| 合并 + `periodsPerYear` 250→200 | 同上 | `76091.66666666667` | 摘要 / 快照 / 编号同步变化 |

工时与台数（仅 PR）：`handlingHoursByEquipment = {eqp-forklift-2t: 2.7875, eqp-cart-manual: 1.0527777777777778}`，`requiredFleetByEquipment` 各 1。

**返修关键锚点（问题①）**：同一组方案（`s01_baseline` vs `s02_improved`）在「仅传 `rankingMetric=tvdActualFt`」与「显式 `flowScope=ft_only`」两种写法下**逐位一致**：scope `ft_only`、s02 年成本 `9635.416666666666`、年节约 **`-1854.1666666666652`**（返修前为 `+9944.44` 反号）。显式 `flowScope=pr_only` + `rankingMetric=tvdActualFt` → **422 `SCOPE_METRIC_MISMATCH`**。

### 4.3 AC-10 数值链（指令 §5.2 锚点）

50 m 可达路径、速度 1 m/s、装卸 10 s/趟 → 单趟 **60 s**；人工+能源 60 元/h、目标利用率 0.85、每周 5 个工作日。

| 口径 | 年度趟次 | 年度距离 | 年度可用工时 | 年度搬运工时 | 理论台数 | 年成本 |
| --- | --- | --- | --- | --- | --- | --- |
| 按日 100 趟 / 8 h / 250 周期 | 25,000 | 1,250,000 m | 2,000 h | 416.6667 h | 1 | 25,000 元 |
| 按周 500 趟 / 40 h / 50 周期 | 25,000 | 1,250,000 m | 2,000 h | 416.6667 h | 1 | 25,000 元（周期工时为日口径 5 倍） |
| 明确保留 100 趟/周 | 5,000 | — | — | — | 1 | 5,000 元（业务量已变，须提示） |

周→日换算倍率（`daysPerWeek = 5`）= **0.2**。基准案例日/周内存变体端到端年度等价：周口径 `tvdActualPr = 3160 × 5 = 15800`、周工时为日 5 倍、台数相同、年成本相同、`periodConversionsApplied == []`。

返修补充（问题③）：按年建案 + `daysPerYear=250` → PR 年距离 **790000.0** 且无冲突；删除工作日参数 → 记录 `PERIOD_CONVERSION_MISSING`、年距离 **0**（不再静默按 1 折算）。

### 4.4 AC-12 Pareto 端到端（`disjoint_confirmed` 内存副本 + `s02_improved` 的 `views/solver_opt.json`）

参数：`mip_backend="ortools"`、`max_iterations=120`、`budget_levels=[0.0, 50000.0, 200000.0]`、`max_open_corridors=1`；用户权重 `{tvdActual: 1.0, handlingHours: 10.0, crossings: 2.0, relocationPenalty: 0.1}`。

| `paretoMetric` | 内层口径 | 内层权重 | `metricValue` | 模式 / 求解状态 |
| --- | --- | --- | --- | --- |
| `tvdActualPr` | `pr_only` | 物理 1 / 主观 0 / 工时·交叉·搬迁 0 | 3160.0（各档均不搬迁，PR 3160.0 / FT 780.0） | `physical_only` / `exact` |
| `tvdActualFt` | `ft_only` | 同上 | 预算 0 → 780.0；预算 50000 / 200000 → **270.0**（搬迁 `role-asm-01` + `role-wash-01`，PR 升至 6440.0） | `physical_only` / `exact` |
| `tvdActualSu` | `auto` | `tvdActual 0` / `subjectivePreference 1` | 135.0 | `mixed` / `exact` |
| `tvdActualPhysical`（`auto` 解析结果同） | `physical_pr_ft` | 物理 1 / 主观 0 | 3940.0 | `physical_only` / `exact` |
| `objectiveScore` | `None`（沿用用户有效权重与已解析范围） | 用户权重原样 | 4000.5069444444443 | `physical_only` / `exact` |

- 交叉验证：**FT 目标所得 FT（270.0）优于 PR 目标所得 FT（780.0）**；PR 目标所得 PR（3160.0）不劣于 FT 目标所得 PR（6440.0）。
- `solverStats.subSolves` 逐档记录 `paretoMetric / innerPhysicalDistanceScope / innerObjectiveWeights / relocationBudget / resolvedScope / effectiveObjectiveMode / solveStatus`。
- 阻断：未确认重叠案例 → `AMBIGUOUS_PR_FT_OVERLAP`；`flow_scope="ft_only"` + `pareto_metric="tvdActualPr"` → `SCOPE_METRIC_MISMATCH`。

返修补充（问题⑦）：预检与内层求解使用**同一份合并后来源**（请求级 > `solverOpt.physicalDistanceScope`；Pareto 另按 `paretoMetric` 解析）。歧义案例上 `paretoMetric=tvdActualSu` / `tvdActualPr` 均 `completed`；`paretoMetric=tvdActualFt`（歧义案例）→ **202**；`paretoMetric=tvdActualPr` + `physicalDistanceScope=ft_only` → **422**；`optimize` 带 `solverOptOverride.physicalDistanceScope=pr_only` → **202**。

### 4.5 AC-06 导出渲染（HTML / DXF 实际产物）

| 案例周期 | HTML | DXF |
| --- | --- | --- |
| `per_day` | 含 `m/日`，**不含** `m/周`；含策略版本 `7a.1` | 同左 |
| `per_week` | 含 `m/周`，**不含** `m/日`；含策略版本 `7a.1` | 同左 |

口径不被固定为 PR：`ft_only` 案例的 DXF 记录生效口径 `ft_only` 且不含 `pr_only`；HTML 排名指标标签为「起止趟次」而非固定「工艺路线」。返修后 HTML 与 DXF 的治理签认一律按**本次实际导出报告**的 `input_hashes` 核验（不再回放审查记录自身的调用级覆盖）。

### 4.6 AC-13 空间规则（`s01_baseline`，`rule-sep-wash-qa` 硬性规则）

| 状态 | 生效规则 | 硬违约 | 可行域 | `screen_placement(role-wash-01)` |
| --- | --- | --- | --- | --- |
| 省略 `isActive` / 显式启用 | 2（台账 2） | 1 | feasible 50 / infeasible 975 / total 1025 | `infeasible` |
| 停用（`isActive=false`） | 1（**台账仍保留 2**） | 0 | feasible 84 / infeasible 941 | 非 infeasible |
| 重新启用 | 2 | 1 | 与启用态逐项一致 | `infeasible` |

附带：候选槽位排除统计随规则变化（`fixedStationOverlap 98 → 96`、`deduped 16 → 18`）；另一条 `warning` 规则不受影响；原锚点不被改写。复审方提示：原位策略本来就保留当前坐标，**应另验具体非原位槽及其合法性**（见 §13.2）。

### 4.7 Schema 与历史回执校验

- `validate_case_directory(bm_mfg_wh_01)` → **0 issue**
- 五种口径回执（pr_only / ft_only / merged / unselected / legacy）`validate_receipt` → **0 issue**
- 剥离 `policyVersion` / `configSnapshot` / `metricSummary` 与两个新 `inputHashes` 键的**历史回执** → **0 issue**（向后兼容成立）
- 新槽位确认：`InputHashes.effectiveConfigSha256` / `demandOverrideSha256`（`oneOf` Sha256Hex|null，**不入 required**，required 仍 7 键）；回执顶层三新字段不入 required；`solver_opt.physicalDistanceScope` 五值枚举（default `auto`）；`objectiveWeights.subjectivePreference`（minimum 0）；`SpatialConstraintRule.isActive`（可选）

### 4.8 既有 API 路由清点（返修后复检）

`/api` 路径 **49** 条、path+method 组合 **52** 条（含 `/api/health`）；与 HEAD 基线树导入 app 逐条对比：**added `[]` / removed `[]`**（未新增/删除任何接口）。

### 4.9 隔离冒烟（临时 SQLite + 临时 workspaces）

| 请求 | 结果 |
| --- | --- |
| `GET /api/health` | 200（`engineVersion 0.1.0`、`caseCount 2`） |
| `GET /api/cases` | 200（`bm_mfg_wh_01`、`bm_mfg_wh_02`） |
| `GET /api/cases/bm_mfg_wh_01/scenarios/s02_improved?flowScope=pr_only` | 200，`resolvedScope=pr_only`，年成本 `85479.16666666667` |
| 同上 `flowScope=ft_only` | 200，`resolvedScope=ft_only`，年成本 `9635.416666666666` |
| 同上（缺省） | 200，`ambiguous_pr_ft`，`annualOpex 0.0` |
| `POST /compare {"flowScope":"pr_only"}` | 200，`activeMetricKey=tvdActualPr`、`recommendedScenarioIds=["s02_improved"]`、`policyVersion=7a.1` |
| `POST /compare {}` | 200，`requiresUserChoice=true`、推荐空、`activeMetricKey=null` |
| `POST /logistics/realistic {}` | **422 `AMBIGUOUS_PR_FT_OVERLAP`**（标准信封 `{errorCode, message, issues[]}`） |
| `POST /logistics/realistic {"flowScope":"pr_only"}` | 200，`policyVersion=7a.1`、`excludedSubjectiveFlowCount=1` |
| `POST /logistics/realistic {"flowScope":"physical_pr_ft"}` | **422 `SCOPE_CONFLICT_PR_FT_OVERLAP`** |

真实 `output/` 全程仅 `README.md`，无 `layout.db`。

---

## 5. 独立复审七类问题的返修闭环

复审方三份脚本在**返修后的隔离副本**（`/tmp/layout-candidate`）上复跑：`checks.py` **exit 0**、`api.py` **exit 0**、`solver.py` **exit 1**（仅显式 Gurobi 步骤报 `GurobiBackendUnavailableError: GUROBI_LICENSE_ERROR`，属云端许可过期预期，**不得据此宣称云端 Gurobi 通过**）。日志：`/tmp/7a1-checks-final.log`、`/tmp/7a1-api-final.log`、`/tmp/7a1-solver-final.log`。

| # | 复审问题 | 返修实现 | 永久回归测试 | 复审脚本实测（返修后） |
| --- | --- | --- | --- | --- |
| 1 | 排名与经济计算口径不一致（年节约反号） | 比较与 HTML 共用 `resolve_compare_request` **计算前**解析；`ranking_metric=eval_metric`（`auto` 传 `None`）；逐方案 `case_metas` | `test_rework1_metric_implies_single_source_and_contradiction_is_rejected`、`::test_rework1_metric_only_equals_explicit_source_bit_for_bit`、`::test_rework1_case_metas_are_read_per_scenario` | `pr_only + rankingMetric=tvdActualFt` → **422 `SCOPE_METRIC_MISMATCH`**；仅 `rankingMetric=tvdActualFt` → 200、scope `ft_only`、成本 9635.42、年节约 **−1854.17**（与显式 `ft_only` 逐位一致）；仅 `rankingMetric=tvdActualPhysical` → **422 `SCOPE_CONFLICT_PR_FT_OVERLAP`** |
| 2 | 主观关系不可达仍参与排名 | 目标依赖集合的不可达流线使候选失格；不可信候选「排序在后 + 标记」；`logistics_scope.resolvedScope` 用 `model.objective_scope` | `test_rework2_unreachable_subjective_flow_is_not_recommended`、`::test_rework_broken_layout_candidate_is_ranked_last_and_marked`、`::test_rework2_pure_subjective_optimization_has_no_economics`、`::test_rework2_pure_subjective_sensitivity_does_not_echo_internal_scope` | SU 断路方案 `isEligibleForRanking=false`、推荐列表只含可达方案、换序结论不变；纯 SU 寻优 `annualOpexSaving=null`；纯 SU 敏感性 `resolvedScope=subjective_only`（不再抛 `MetricPolicyError`） |
| 3 | 周期换算缺失未全面拦截 | 预检与各入口统一 `require_complete_conversion=True` / `require_resolved_physical=True`；新增整案切周期**生产**预检 `engine/solvers/period_switch.py` | `test_rework3_missing_conversion_blocks_every_action`、`::test_rework3_annual_period_count_is_not_a_day_count_for_non_daily_cases`、`::test_rework3_conversion_path_and_factor_are_recorded`、`::test_rework_period_switch_*`（5 项） | 缺换算时 `metricAvailability.tvdActualPr.available=false`（`sourcePresent=true` / `dataComplete=false`），realistic / simio / sensitivity / congestion / optimize / pareto 全部 **422 `PERIOD_CONVERSION_MISSING`**；Hexaly 工作簿与计划对账样表抛 `PERIOD_CONVERSION_MISSING`；按年建案删工作日参数 → 记录错误码、年距离 0 |
| 4 | 治理签认跨口径生效 | 签认改用**实际报告**的 `result.input_hashes` 调 `present()`（删除 `_current_hashes` 回放导入）；DXF 导出同口径；`present()` / `review_summary()` 新增 `isBlocked`；审查列表排序改 `created_at DESC, rowid DESC` | `test_rework4_signoff_is_verified_against_the_actual_report`、`::test_rework4_legacy_review_never_clears_single_source_reports`、`::test_rework4_unverified_history_maps_to_blocking_flag` | PR 签认 → PR 报告 `cleared`、FT 报告 stale；legacy 签认 → PR 与 FT 报告**均 stale** |
| 5 | Simio 校准失效判断不一致 | `simio_bridge` 新增 `evaluate_calibration_state` / `declared_from_stored_run` / `calibration_state_for_run`（区分未声明 / 声明无覆盖 / 声明具体摘要；已知冲突优先 stale，缺证据 unverified）；**删除导入回填**；结果与入库负载新增 `boundHashKeysDeclared` / `calibrationStatus` / `calibrationIsBlocked` / `calibrationReasons`；比较与拥堵共用同一核验 | `test_rework5_import_never_backfills_and_records_declared_keys`、`::test_rework5_stored_run_state_matches_between_compare_and_congestion`、`::test_rework5_declared_null_demand_override_is_a_legal_state` + `tests/test_simio_bridge.py`（15 项） | 三态在比较与拥堵两侧一致：`unverified`（`simioIsBlocked=true`）/ `calibrated` / `stale`（`simioIsBlocked=true`） |
| 6 | 计算回执无法完整复现 | `save_receipt` 先确定最终编号再序列化正文并写回 `receipt["receiptId"]`；`_objective_context` 写入真实生效目标 / 权重 / 覆盖参数，使改权重必然改变 `configSnapshot` 与 `effectiveConfigSha256` | `test_rework6_objective_weight_change_changes_receipt_id`、`::test_rework6_receipt_primary_key_equals_body_id_and_old_payload_is_untouched` | 存储主键 == 正文编号且时间一致（`rcpt-20261225-f6f1de084967-2` 两处均为 `-2`） |
| 7 | 寻优预检与实际求解配置不一致 | `_merged_flow_scope(solver_opt, body_scope)`；`_precheck_physical_scope(...)` 先 `mp.resolve_request_scope_for_metric` 再 `resolve_effective_config(..., require_resolved_physical=True, require_complete_conversion=True)` 并返回生效来源；提交与入队用同一份来源；`objective_needs_physical` / `objective_scope` / `evaluation_flow_scope`（基线与候选权威复核用**模型同一**来源） | `test_rework7_solver_opt_scope_is_used_by_model_and_candidates`、`::test_rework7_pure_subjective_objective_is_not_blocked_by_physical_ambiguity`、`::test_rework7_pareto_metric_conflict_is_rejected_before_solving`、`::test_rework7_pareto_single_metric_resolves_source_on_ambiguous_case` | 合法请求不再被拒；相互矛盾的参数在入队前 422（见 §4.4 返修补充） |

**SA / TS 永久回归（复审 §三.3 要求）**：`tests/test_7a1_rework.py::test_rework_sa_ts_candidates_match_independent_scoring`（`simulated_annealing` / `tabu_search` / `qap_cp_sat` × `pr_only` / `ft_only` / `physical_pr_ft`，混合权重物理 1、SU 2、工时 10、搬迁 0.1、交叉 0，按流量 / 距离 / 速度 / 装卸时间 / 费率 / 实际搬迁**独立复算**，逐项与 `objective.terms`、`score`、`annualOpex` 比对）、`::test_rework_sa_ts_nonzero_crossing_weight_changes_the_objective`（**非零交叉权重**下的独立复算）、`::test_rework_candidates_use_override_layout_hash_only`（覆盖对象）、`::test_rework_no_valid_data_case_produces_no_recommendation`（无有效数据）、`::test_rework_broken_layout_candidate_is_ranked_last_and_marked`（断路反例）。

**Gurobi 对齐永久测试（复审 §三.1 要求）**：`tests/test_reproducibility_7a1.py::test_ac12_gurobi_alignment_uses_the_real_mip_backend` 已改为 `qap_mip` 分支 + 可穷举夹具（仅移动 CNC-02、两个槽位各 0°/180°、搬迁惩罚与交叉权重 0），断言：① `solver_stats["backend"] == "gurobi"` 且**无** `fallbackReason`、版本 `12.*`；② 逐轮 `rounds[0].status == "OPTIMAL"`、`mipGap == 0`、`bestBound == objective`；③ 对照组 `mip_backend="ortools"` 确实记 `ortools_cp_sat_fallback` / `EXPLICIT_ORTOOLS`（**两次运行不得都是 CP-SAT**）；④ Gurobi == CP-SAT == **独立穷举**最优值。另新增 `::test_ac12_explicit_gurobi_never_falls_back_to_cp_sat`（无许可时显式 Gurobi 必须报错，不得静默回退）。无许可环境**如实 skip**，不记作通过。

---

## 6. 双轨基准

### 6.1 历史轨（`legacy_all_sum` 内存副本）——**适用范围已收窄**

> **适用范围声明（返修按复审 §三.2 收窄）**：「逐位回放旧混加口径」**仅适用于本节列出的历史指标**（`s02_improved` 的分项距离、工时合计、年成本，以及 `compare()` 的排名键 / 单位 / 可比性 / 推荐与资格结论）。**真实物流三处为业务修正，不属于逐位回放范围**：`s01_baseline` 的 `tvdTotalM`（旧混加 `6189.0`，含 SU `99` 权重·米 → 修正后 `6090.0`）、`realistic.tvdLoadedM`（`8246.0` → `8147.0`）、`tvdTotalM`（`12319.5` → `12220.5`）。历史错误数值仅作**只读归档对照**（供追溯），**不得**把 SU 加回物理车次、成本或正式推荐。

`s02_improved`：`annualOpex = 95114.58333333333`、`handlingHours` 合计 `4.250694444444444`、`tvdActualPr = 3160.0` / `tvdActualFt = 780.0` / `tvdActualSu = 135.0`、`isLegacyReplay = True`。
`compare()`：`activeMetricKey = tvdActualPr`、`metricUnit = m/日`、`comparabilityStatus = comparable`、`recommendedScenarioIds = ["s02_improved"]`、`isTie = False`。
资格：`s01_baseline` 不合格（「存在 1 项硬性安全违约。」）、`s02_improved` 合格、`s03_fault_injection` 不合格（2 项硬性违约 + 1 条不可达）。

真实物流（`s01_baseline`，`load_factor=0.75`、`ceil_trips=True`、`empty_return_ratio=0.5`、`empty_speed_multiplier=1.1`，legacy；**SU 恒排除**）：
`baseline.tvdTotalM = 6090.0`、`realistic.tvdLoadedM = 8147.0`、`tvdEmptyM = 4073.5`、`tvdTotalM = 12220.5`、`delta.tvdDeltaM = 6130.5`、`delta.annualOpexDelta = 47457.007576`、`excludedSubjectiveFlowCount = 1`；`flow-pr-01`：`baseTrips 20.0 / effectiveTrips 27.0 / emptyTrips 13.5`。

### 6.2 修正轨（`7a.1` 独立黄金值）

见 §4.2 / §4.3 / §4.4；单来源正确指标与冻结基准保持不变（`tvdActualPr` 5840.0 / 3160.0 / 0 等既有黄金值零修改）。

### 6.3 冻结资产

`cases/benchmarks/bm_mfg_wh_01` 全部 **13 个文件** sha256 与 HEAD 基线**逐字节一致**（返修后复检）；9 份冻结 JSON 与 `case.yaml` 零修改。

---

## 7. 测试迁移明细（逐条登记）

> 原则：**引擎不特判案例编号**；受严格门禁影响的历史用例一律在**测试侧显式选口径**（`legacy_all_sum` / `pr_only` / `ft_only`）或使用已确认独立的内存副本。

### 7.1 期望值变更（7A-1 主体）

| 原测试 | 变更原因 | 原期望 | 新期望 | 适用口径 | 新增反例 |
| --- | --- | --- | --- | --- | --- |
| `tests/test_realistic_logistics.py`（总距断言） | 真实物流从逐条流线恒排除 SU | `s01 tvdTotalM = 6189.0`（PR+FT+SU） | `6090.0`（PR+FT），并断言 `excludedSubjectiveFlowCount` / `logisticsScope` | `legacy_all_sum` | 未选源时抛 `AMBIGUOUS_PR_FT_OVERLAP` |
| `tests/test_realistic_logistics.py`（明细行断言） | SU 恒不进入真实物流流线明细 | 含 `subjective_opinion` 行 | 不含；改由 `excludedSubjectiveFlowCount` 计数 | `legacy_all_sum` | 强制合并抛 `SCOPE_CONFLICT_PR_FT_OVERLAP` |
| `tests/test_api.py::test_stage6a1_realistic_logistics_endpoint` | 同上 | `6189.0 / 8246.0 / 12319.5` | `6090.0 / 8147.0 / 12220.5`（空驶距离、差值、成本、台数利用率均不变） | `flowScope=legacy_all_sum` | `POST /logistics/realistic {}` → 422 歧义码 |
| `tests/test_api.py`（治理 `currentHashes`） | 契约向后兼容扩展 | 3 键 | 5 键（新增 `effectiveConfigSha256` / `demandOverrideSha256`） | `legacy_all_sum` | 历史未核验记录不得放行（409） |
| `tests/test_api.py`（Simio `inputHashes`） | 同上 | 7 键 | 9 键 | `legacy_all_sum` | 指纹随生效配置变化 → `isStale` |
| `tests/test_api.py`（Simio `boundHashes`） | 同上 | 2 键 | 4 键 + `hasUnverifiedConfig` | `legacy_all_sum` | 缺指纹/冲突指纹语义 |
| `tests/test_simio_bridge.py`（`inputHashes` 断言） | 同上 | 7 键 | 9 键 | `legacy_all_sum` | 回传未携带 `inputHashes` 的回退警告 |
| `tests/test_ai_governance.py::test_bound_hash_mismatch_marks_review_stale` | 签认需同口径生效配置摘要 | 仅 3 键摘要 | 补 `resolve_effective_config(...)` 摘要 | 历史轨 | `REVIEW_STALE` / `REVIEW_UNVERIFIED` |
| `tests/test_benchmark_golden.py::test_golden_6_view_hash_isolation` | 默认 `ambiguous_pr_ft` 下不输出合并工时/台数/年成本 | 隐含混加 | 显式 `legacy_all_sum` 内存副本 | `legacy_all_sum` | 修正轨独立黄金值见 §4.2 |
| `tests/test_cli_and_storage.py`（2 处 `compare`） | CLI 默认不输出经济结论 | 隐含混加 | 显式 `--flow-scope legacy_all_sum` | `legacy_all_sum` | 缺省口径下不产出经济结论 |

### 7.2 返修引起的测试迁移（新增登记）

| 位置 | 变更 | 原因 |
| --- | --- | --- |
| `tests/test_simio_bridge.py` | 原「回填当前布局绑定」用例改为 `test_p102_missing_source_fingerprints_never_backfill_current_values`；新增 `test_7a1_calibration_state_distinguishes_declared_states` | 问题⑤：导入**绝不回填当前值**，缺证据判 `unverified` 且 `calibrationIsBlocked=True`（15 passed） |
| `tests/test_reproducibility_7a1.py` | `test_ac12_gurobi_alignment_requires_a_license` **改名并重写**为 `test_ac12_gurobi_alignment_uses_the_real_mip_backend`（`qap_mip` + 实际后端 / 无回退 / 逐轮状态 / 独立穷举）；新增 `test_ac12_explicit_gurobi_never_falls_back_to_cp_sat` | 复审 §三.1：原用例走 pareto 分支，两次求解实际都是 CP-SAT |
| `tests/test_7a1_rework.py` | 新建，39 项 | 七类问题 + SA/TS 独立评分 + 切周期预检的永久回归 |
| `tests/test_api.py::test_stage5a1_dxf_export_and_from_to_routes` | **测试未改**；返修中间态曾失败 1 项，已在引擎侧修复（§12.3）后恢复通过 | 导出端治理核验口径变化 |

**未删除任何测试、未放宽任何断言**；上述两处为「改名 + 语义收紧」，原断言语义均保留在新用例中。

### 7.3 模块级历史轨夹具（显式口径，内存副本，不改磁盘）

`tests/conftest.py`（`LEGACY_FLOW_SCOPE = "legacy_all_sum"`、`with_flow_scope`、`benchmark_case`）、`tests/test_actual_logistics.py`（`case`）、`tests/test_pareto.py`（`case`）、`tests/test_realistic_logistics.py`（`case`）、`tests/test_simio_bridge.py`（`case`、`draft_case`）、`tests/test_slot_generator.py`（`case`）。

---

## 8. SQLite 旧库升级与回执保留证据

| 场景 | 实测 |
| --- | --- |
| 临时 SQLite 连续保存两份回执 | 第一份仍可按**原编号**查到（`95114.58333333333` 与原配置），载荷逐字节不变 |
| 同编号不同内容 | 保留原记录，另生成 `<原编号>-2`（不覆盖）；**主键与正文 `receiptId` 一致**（返修后新增断言） |
| 同编号同负载 | 幂等（不新增记录） |
| 合成旧库连续两次初始化 | 幂等补列；历史行两新列保持 `''`，payload 不变 |
| 并发补列竞态 | `duplicate column` 视为成功（已收敛） |
| 新列定义 | `receipts` / `governance_reviews` / `simio_runs` 各补两列 `TEXT NOT NULL DEFAULT ''`，**不倒填历史** |
| Simio 声明指纹 | 合法 `null` 落空串；「是否声明过该指纹」由 `payload.boundHashes` 承载 |
| 审查列表排序 | `ORDER BY created_at DESC, rowid DESC`（原 `review_id ASC` 在同秒创建时会让 `latest_governance_review` 取到较早的签认，直接影响正式报告取哪条审查） |

---

## 9. 跨模块状态一致性

- **治理**：`verified` / `stale`（`REVIEW_STALE`）/ `unverified_history`（`REVIEW_UNVERIFIED`）；`present` 对 stale 与未核验一律 `gateStatus="stale"` 并置 `isBlocked=True`；签认改用 `can_acknowledge` → 不满足时 409；**核验对象为本次实际报告的输入摘要**。
- **Simio**：包内 `policyVersion` / `logisticsScope` / `excludedSubjectiveFlowCount`；`inputHashes` 9 键；指纹随生效配置变化；`save_simio_run` 保留声明指纹；比较与拥堵共用 `calibration_state_for_run`，输出 `calibrationStatus` / `calibrationReasons` / `isBlocked`（拥堵侧为 `simioCalibrationStatus` 三态 + `simioIsBlocked`）。
- **真实物流 / 台账模板 / 计划实际对账**：与 Simio 搬运需求行同一来源选择，`excludedSubjectiveFlowCount >= 1`；未选源时三者均抛 `AMBIGUOUS_PR_FT_OVERLAP`，强制合并抛 `SCOPE_CONFLICT_PR_FT_OVERLAP`。
- **导出**：Hexaly 工作簿在来源未定即阻断；HTML / DXF 按 `PERIOD_META` / `rankingPolicy` / `metricSummary` / `configSnapshot` 渲染（§4.5），治理签认按实际报告核验。
- **接口**：`MetricPolicyError` → 标准 HTTP 422 信封 `{errorCode, message, issues[{code, path, message}]}`，覆盖 `AMBIGUOUS_PR_FT_OVERLAP` / `SCOPE_CONFLICT_PR_FT_OVERLAP` / `SCOPE_METRIC_MISMATCH` / `PERIOD_CONVERSION_MISSING`；可预判异常在异步入队前返回；展示态保留可读分项与原因，不整体拦截打开历史案例。

---

## 10. 冻结资产与真实工作区零污染检查（返修后复检）

| 检查 | 结果 |
| --- | --- |
| `cases/benchmarks/bm_mfg_wh_01`（13 文件）sha256 vs HEAD | 逐字节一致（`mismatch: []`） |
| 9 份冻结 JSON + `case.yaml` | 零修改 |
| 真实 `output/` | 仅 `README.md`，无 `layout.db`（验证全程未连接真实库） |
| 仓库写盘 | 验证产物全部位于 `/tmp`（`/tmp/7a1-*.log`、`/tmp/layout-baseline/`、`/tmp/layout-candidate/`） |
| `git stash list` | 空（0 条） |
| 暂存区 | 空（未 `git add` 任何路径） |

---

## 11. 工作区差异清单（提交前状态）

```
 M 49 个已跟踪文件   （其中 GEMINI.md、docs/README.md 为用户自有改动）
?? docs/hex/                                                   （用户自有，永久禁止纳入提交）
?? docs/manufacture/                                           （用户自有）
?? docs/stage7a-metric-consistency-and-blank-case-modeling-design.md  （用户自有）
?? engine/solvers/metric_policy.py                             （本轮新建）
?? engine/solvers/period_switch.py                             （返修新建）
?? tests/test_metric_policy_7a1.py                             （本轮新建）
?? tests/test_reproducibility_7a1.py                           （本轮新建）
?? tests/test_7a1_rework.py                                    （返修新建）
?? docs/evidence/stage7a1-verification.md                       （本文件）
```

`git diff --stat`：`49 files changed, 3595 insertions(+), 492 deletions(-)`。**未 commit、未 push。**

---

## 12. 本阶段发现并修复的缺陷

### 12.1 周期换算方向反转（重要，7A-1 主体）

写专项测试前核对实现，发现 `engine/solvers/metric_policy.py` 的 `_PERIOD_EDGES` 10 条边方向全部写反；`metrics.compute_flow_states_detailed` 以 `resolve_period_conversion_factor(material_period, case_period, ...)` 后 `q = q * factor` 使用，故跨周期物料折算会算反。

| 换算 | 修正前（错误） | 修正后（正确） |
| --- | --- | --- |
| `per_week → per_day` | 5.0 | **0.2** |
| `per_day → per_week` | 0.2 | 5.0 |
| `per_shift → per_day` | 0.5 | 2.0 |
| `per_day → per_shift` | 2.0 | 0.5 |
| `per_day → per_year`（`daysPerYear=250`） | 0.004 | 250.0 |
| `per_year → per_day` | 250.0 | 0.004 |

语义注释已补：`factor = 每 to 周期数量 / 每 from 周期数量 = 时长(to) / 时长(from)`。多路径不一致仍抛 `PERIOD_CONVERSION_CONFLICT`；缺参抛 `PERIOD_CONVERSION_MISSING` 且 `missingKeys=['daysPerWeek','daysPerYear','monthsPerYear','weeksPerMonth']`。基准案例物料与案例同周期（倍率 1），故既有测试零变化。

### 12.2 返修过程中发现并修复的实现缺陷

1. `@property` 重复 / 丢失导致 `objective_dependent_flow_types` 变成方法，触发 `TypeError: argument of type 'method' is not iterable` —— 已修复。
2. `list_governance_reviews` 排序 `review_id ASC` 在同秒创建时取到较早签认 —— 改 `created_at DESC, rowid DESC`（§8）。

### 12.3 返修回归中发现并修复的导出端缺陷

`tests/test_api.py::test_stage5a1_dxf_export_and_from_to_routes` 在返修中间态失败 1 项（DXF 未出现「治理门控：已签认放行」）。定位为**导出端核验口径实现缺陷**：`web/api/routers/dxf_export.py` 一度使用 `_current_hashes(ref)`（缺省口径）与审查记录比对，且自带 `ORDER BY created_at DESC, review_id ASC` 与存储层排序不一致。修复为：按**本次实际导出报告**的 `result.input_hashes` 核验，并把取最新审查的排序对齐到 `created_at DESC, rowid DESC`。修复后该用例恢复通过，`tests/test_api.py` 58 passed。**测试侧未做任何让步。**

### 12.4 取消语义优先于后端探测

显式 `mip_backend="gurobi"` 在许可不可用时抛 `GurobiBackendUnavailableError`（不得回退）后，`tests/test_gurobi_solver.py::test_optimize_returns_cancelled_when_event_preset` 由「通过」变为「失败」（已取消任务因后端探测报错）。修复：`_solve_mip_or_cp_sat` 在后端探测**之前**响应已置位的 `cancel_event`，返回 `([], {"backend": "cancelled", "fallbackReason": "CANCELLED"})`。修复后 `tests/test_gurobi_solver.py` 失败集合与 HEAD 基线**完全一致**（6 条，全部为许可）。

---

## 13. 未完成项 / 未验证后端 / 待拍板

1. **AC-12「CP-SAT 与 Gurobi 在可穷举夹具上对齐已知最优值」在云端未验证**：云端 `gurobipy 12.0.0` 内置限量许可已于 2026-11-23 过期（`probe_gurobi() = {'available': False, 'version': '12.0.0', 'reason': 'GUROBI_LICENSE_ERROR'}`）。永久用例 `test_ac12_gurobi_alignment_uses_the_real_mip_backend` 在无许可时**如实 skip，不记作通过**；`tests/test_gurobi_solver.py` 6 条失败与 HEAD 基线同集合。**未把替代求解器结果记作 Gurobi 后端通过。** 复审方已在本机许可下完成该对齐验收（独立枚举 135 = CP-SAT 135 = Gurobi 12.0.0 135，最优界 135、Gap 0）。
2. **AC-13 需另验「具体非原位槽及其合法性」**（复审提示）：现有用例只覆盖原位策略下的规则启用 / 停用 / 重新启用一致性。
3. **SA / TS 独立评分**：已在仓库固化（3 方法 × 3 口径 + 非零交叉权重 + 覆盖对象 + 无有效数据 + 断路反例）；但**未独立重写寻路算法**（使用平台返回的寻路结果），且不承诺启发式全局最优。
4. **「仅使用覆盖对象」的真实 `demand_override.json` 参与计算属 7A-2**：本阶段只覆盖声明态与摘要（`test_rework5_declared_null_demand_override_is_a_legal_state`、`test_rework_candidates_use_override_layout_hash_only`）。
5. **云端 Gurobi 许可路线（2027-01-01 已拍板：接受 skip）**：云端验收采用对 6 条许可失败用例显式 `--deselect`、并接受 2 条带明确说明的 Gurobi skip（实测 `472 passed, 2 skipped, 6 deselected`，exit 0，配方见 §3）；**不**为云主机申请节点许可 / WLS、**不**升级 `gurobipy`。这 8 项用例（6 deselect + 2 skip）在云端**不记作通过**，Gurobi MIP 真实后端的验收以复审方本机许可结果为准（§13.1）；若日后云端取得许可，移除 deselect 并要求 0 skip 复跑即可，无需改测试。
6. **回执 Schema `annualOpex` 为必填数值**：歧义 / 无有效数据下仍写 0 或空，权威判定依赖 `metricSummary.metricAvailability`；展示端是否已按可用性门控属 7A-3 待验。
7. **整案切周期预检的接口层接入属 7A-2**：`engine/solvers/period_switch.py` 已作为生产纯计算能力就绪（零写盘），本阶段不新增接口。
8. **7A-2 范围（未启动）**：新增接口 #52–#60、主数据编辑、整案双文件保存与回滚、整案切周期预检接口（含 `ftConversionMode`）、X 级联动、AC-01–AC-06 / AC-08–AC-13 的完整 REST 层验收。**（第二次复审修订）** 按实施指令 §1.3 后的需求预留条款：7A 负责需求入口、摘要与失效；**独立需求冻结与可恢复快照归 7B-1**，不属于 7A-2。另需区分：7A-1 已实现的是**调用级 `solverOptOverride`**（随请求传入、进入有效配置快照与回执编号），**业务需求覆盖文件 `demand_override.json`** 仍是 7A-2 的真实文件工作项（见 §13.4）。
9. **7A-3 范围（未启动）**：前端与浏览器验收、AC-07 全量闭环。

---

## 14. 下一阶段待验事项（交接清单）

- 再次独立复审本轮返修（`git diff` + 4 个新建源码 / 测试文件 + 本证据），通过后方可按逐路径暂存提交。
- 复审方脚本复跑入口：隔离副本 `/tmp/layout-candidate`（需随改动重新 `rsync`），日志 `/tmp/7a1-checks-final.log`、`/tmp/7a1-api-final.log`、`/tmp/7a1-solver-final.log`。
- 云端 Gurobi 许可路线已拍板为「接受 skip」（§13.5）；云端取得许可前，Gurobi 真实后端以本机复审结果为准。
- 7A-2 需复用本轮已固化的锚点：§4.2 四口径数值与年节约 `−1854.1666666666652`、§4.3 日周等效链、§4.4 Pareto 内层映射与阻断码、§4.5 导出单位渲染、§5 七类问题闭环表。
- 7A-3 需补：HTML / DXF 实际渲染截图、前端按 `metricAvailability` 门控的展示验证、AC-07。

---

## 15. 第二次独立复审（8 项规格 + 2 项规范建议）返修闭环

审查基线 `6e9eae3`；返修依据 `$WS/review2/阶段7A-1第二次独立复审与返修指令.md`（sha256 `8dbf705d…0067c`）与证据包 `阶段7A-1第二次独立复审证据.zip`（sha256 `d1fab132…0029c`）。**仍为未提交状态**（不 commit / 不 push），7A-2 未启动，停在提交前等待再次独立复审。

### 15.1 逐项闭环

| # | 问题 | 根因定位 | 修复 | 永久测试（返修前 → 返修后） |
|---|---|---|---|---|
| 1 | 案例默认排名在评价之后才生效，年节约可反号（−1,854.17 → +9,944.44） | `metric_policy.py` 缺唯一计算前解析器；`evaluator.py` / `compare.py` / `cases.py` 各自取默认 | 新增 `scope_implied_metric` / `SINGLE_SOURCE_DEFAULT_METRICS` / `ResolvedEvaluationRequest` / `resolve_evaluation_request`、`resolve_ranking_policy` 默认一致性与 `requires_user_choice` 硬门禁；三个调用方改用共享解析器（同时满足规范建议 #1） | `tests/test_7a1_rework2.py` 第 1 节 7 项：返修前副本全部失败 → 全部通过 |
| 2 | 无有效需求仍可推荐（三个候选全部标记可推荐） | 候选资格只看目标断路，未看 `physicalAggregateStatus` 与请求级来源状态；Pareto 先比得分后筛资格 | `optimizer.py` 新增两类 `ineligible_reasons`（候选级 `no_valid_data`、请求级 `STATUS_NO_VALID_DATA` / `resolved_scope is None`）；`pareto.py` 抽出 `_select_level_point`（先筛资格再比得分，无合格点前沿为空并写警告） | 第 2 节 2 项：返修前失败 → 通过；既有 `test_pareto.py::test_fault_injection_forces_economics_to_none` 改为断言 `frontier == []` + `all_points` 仅诊断（改动理由已写明） |
| 3 | 切换周期时错误冻结工作日历（39,000 m 误算为 195,000 m） | 日历倍率与 FT 数量倍率共用同一求解 | `engine/solvers/period_switch.py` 两类倍率分开求解，输出新增 `calendar` 块与 `ftTrips.annualBefore/annualAfter` | 第 3 节 4 项：返修前失败 → 通过 |
| 4 | 未核验记录仍可能被旧客户端识别为有效 | `isStale` 只映射「已过期」，未核验历史返回 `False` | `ai_governance/reviewer.py::present()` 改为 `status != VERIFICATION_VERIFIED`（原因仍保留在 `verificationStatus` / `verificationReasons`）；`compare.py::_simio_by_scenario` 与拥堵接口同步保守映射 | 第 4 节 / 建议 #2 共 4 项：返修前失败 → 通过；既有 `test_7a1_rework.py::test_rework4_unverified_history_maps_to_blocking_flag` 断言由 `False` 改 `True`（理由已写明） |
| 5 | 失效的 Simio 数据仍参与计算（最大饱和度 0.521 → 3.75，红色通道 0 → 3） | 阻断回传仍写 `views/des_sim.json`、拥堵无条件消费视图、`declared_from_stored_run` 用 `boundHashes` / `policyVersion` 补填导致旧记录误判 verified | `simio_bridge.py` 新增情景根目录侧车 `simio_calibration.json` 与 `simio_returns/` 独立留档、`des_sim_calibration_state`（无侧车 → `unrecorded` 不阻断；有侧车 → 按来源实际声明核验并要求当前解析口径一致）；导入侧阻断时不写视图；`sensitivity.py::_congestion_impl` 与拥堵接口改为**计算前**核验并剥离失效视图；旧版分支不再用 `boundHashes` 补填 | 第 5 节 3 项（有效→无效上传、有效→配置变化→重新加载、旧版已补填但原始缺项）：返修前失败 → 通过；既有 `test_simio_bridge.py::test_commit_writes_draft_and_persists_run` 改为已核验对照组（理由已写明） |
| 6 | 搬迁单价改变得分却未改变回执编号与配置摘要 | 有效配置快照未纳入影响结果的调用级覆盖参数 | `optimizer.py::_objective_context()` 始终写入 `objectiveRelocationPenaltyByRole` / `effectiveRelocationCostByRole` / `solverOptSha256` | 第 6 节 2 项：返修前失败 → 通过；实测 penalty 100→500 得分 `5,425.402778 → 5,465.402778`（Δ=40.0），回执编号 `rcpt-20261225-1ab87b60fce9 → rcpt-20261225-a6e67ff68738`（返修前两者同为 `rcpt-20261225-109d13cfdab6`） |
| 7 | 预检 / 普通寻优 / Pareto 内层可能执行不同目标 | 范围与权重合并顺序三处不一致；策略层按来源可用性而非生效口径判定物理项；纯 SU 仍被物理歧义拦截；顶层与嵌套范围冲突时内层取嵌套 | `metric_policy.py` 新增 `CODE_PHYSICAL_SOURCE_REQUIRED` / `objective_needs_physical_source` / `objective_requests_subjective`，`resolve_objective_policy` 的 `has_physical` 改为按**生效口径**（排除 `subjective_only`）；`optimizer.py::AssignmentModel` 目标分解改用生效目标口径（与对外 `objective_scope` 一致）、`objective_needs_physical` 按请求权重、新增 `physical_weight_dropped` 显式警告；`web/api/routers/optimize.py` 预检加 `requested_weights` / `_pareto_precheck_weights`；`pareto.py` 顶层显式范围优先并写 `scope_conflict_note`、逐档覆盖 `sub_solver_opt["physicalDistanceScope"]` | 第 7 节 5 项：返修前副本 4 项失败（1 项为 FT 780→270 保全对照）→ 全部通过 |
| 8 | 回执 Schema 未约束快照与指标状态内部类型 | 只要求两个外层字段是对象 | `profiles/schemas/bundles/calculation_receipt.schema.json` 新增顶层 `$defs`（`PeriodConversionApplied` / `PeriodConversionError`）并为 `configSnapshot` / `metricSummary` 增加类型、状态枚举与错误数组约束 | 第 8 节 2 项（三组负例 + 非枚举 + 错误数组元素；正例对照）：负例返修前失败 → 通过；旧七键回执、合法空值、历史模式回执仍通过 |

规范建议 #1（比较与 HTML 重复组装评价参数）随第 1 项共享解析器一并关闭；规范建议 #2（DXF 导出重复实现治理审查查询）由 `engine/storage/sqlite_store.py::latest_governance_review_readonly`（`?mode=ro`、无库 / 无表返回 `None`、不建库不升级、`ORDER BY created_at DESC, rowid DESC`）与 `web/api/routers/dxf_export.py` 改用共享查询关闭，测试覆盖无库不建库、无表、同秒取最后写入、与 `LayoutStore.latest_governance_review` 同序。

### 15.2 第 7 项关键实测值

- 纯 SU 权重 + PR/FT 未确认独立：引擎与接口预检均不再 422，`effectiveObjectiveMode = subjective_only`、`resolvedScope = subjective_only`，最优值 **135.0**。
- 混合目标（`tvdActual 1` + `subjectivePreference 1`）+ 未确认独立：明确拒绝，`MetricPolicyError AMBIGUOUS_PR_FT_OVERLAP`；完全没有物理流线时不再静默丢弃，改为显式警告（`物理权重未生效`）并按 `subjective_only` 记录。
- Pareto 顶层显式 FT + 嵌套声明 PR：两档得分 `[786.1041666666666, 281.3958333333333]`，与「去掉嵌套冲突」逐档一致；子任务 `innerPhysicalDistanceScope = resolvedScope = ft_only`，冲突警告已记录。
- 纯 SU 的 Pareto 子任务：`resolvedScope = subjective_only` 且 `effectiveObjectiveMode = subjective_only`（返修前为 `mixed`）。
- 保留算例：FT 定向改善 `780.0 → 270.0`，PR `3160.0`，`objectiveScore 4000.5069444444443`。

### 15.3 永久测试补齐（第二次复审要求）

- **纯 SU 已知值 135 的独立断言**：新增 `tests/test_reproducibility_7a1.py::test_ac12_pure_su_known_optimum_135_is_independently_asserted`——纯 SU 目标、独立按布局通道图逐段复算距离（不调用生产代理目标）、枚举 4 组合法摆放并断言最小值 135，且**逐候选**核对 `objective.score` / `proxy_score` / `metrics.tvdActualSu`。
- **非零冲突与手算工时 / 费用固化**：新增 `tests/test_7a1_rework.py::test_rework_hand_computed_hours_cost_and_crossings_are_pinned`——完全按案例锚点（计划量、流量系数、速度 / 效率、装卸时间、费率）手算距离、工时、费用、SU 得分、冲突数与实际搬迁惩罚，逐候选等于 `objective.score` / `terms.crossings` / `metrics.annualOpex`，并固化周期数 250 与 SU 强度 9。
- **AC-13 指定非原位槽入库回归**：新增 `tests/test_reproducibility_7a1.py::test_ac13_designated_non_original_slot_is_a_repo_regression`——`role-wash-01` 原位 (28, 6)、指定非原位 (30, 6.3) 与 QA 净距 0 m（规则要求 ≥ 4 m）；`rule-sep-wash-qa` 省略 / 启用 / 停用 / 重新启用四态下候选槽 **3 / 3 / 4 / 3**、硬违约 **1 / 1 / 0 / 1**，仅停用时 0° 与 90° 均合法且求解 `completed`。

### 15.4 返修后全量复检（云端 `vm`）

| 项目 | 命令 | 结果 |
|---|---|---|
| 全量 pytest（不排除任何用例） | `.venv/bin/python -m pytest -o addopts="" -q` | **6 failed / 504 passed / 2 skipped**（6 条失败全部为 Gurobi 许可，与 HEAD 基线同集合） |
| 云端门禁（6 条许可用例 deselect） | 同上 + 6 个 `--deselect` | **504 passed / 2 skipped / 6 deselected，exit 0**（skip 与 deselect 均**不记作通过**） |
| ruff | `.venv/bin/python -m ruff check .` | 2 条 I001 基线（`integrations/cdm_uns/bundle_importer.py:12`、`tests/test_bl006_cdm_uns_integration.py:3`），无新增 |
| 前端构建 | `cd web/ui && npm run build` | exit 0 |
| 前端单测 | `npm test -- --run` | 10 文件 / **286 passed** |
| Schema | `Draft202012Validator.check_schema` 全量 | 19 份 schema，0 错误 |
| 冻结资产 | `cases/benchmarks/bm_mfg_wh_01` 13 文件 sha256 vs HEAD | 13 / 13 一致，0 修改 |
| 隔离副本「返修前失败」验证 | 新测试 `cp` 进 `/tmp/layout-candidate2/tests/` 后运行 | 第 7 节 5 项中 4 项失败（`assert 'mixed' == 'subjective_only'` 等），1 项为保全对照 |

### 15.5 放行安排（按第二次复审要求）

- 本次交付验收以**有 Gurobi 许可的本机**为准，**不排除** `tests/test_gurobi_solver.py` 六条用例；云端许可路径仍未独立验证，**云端结果单列**（见 §15.4）。
- 云端维持上一阶段拍板的「接受 skip」路线（不申请节点许可 / 不升级 `gurobipy`），若日后云端取得许可，移除 deselect 并要求 0 skip 复跑即可。
- 云端 2 条 Gurobi skip（`test_ac12_*`）与 6 条 deselect 均**不记作通过**。

### 15.6 完整工作树文件清单（提交前状态）

已跟踪修改 **49** 份 + 新增 **8** 份（`docs/hex/`、`docs/manufacture/` 为用户自有未跟踪目录，不纳入、零改动）：

**已跟踪修改（49）**

```
docs/README.md
engine/adapters/simio_bridge.py
engine/ai_governance/__init__.py
engine/ai_governance/reviewer.py
engine/ai_governance/snapshot.py
engine/contracts.py
engine/exporters/dxf_exporter.py
engine/exporters/hexaly_excel_exporter.py
engine/exporters/report_exporter.py
engine/parsers/actual_logistics.py
engine/parsers/case_loader.py
engine/parsers/hexaly_excel_importer.py
engine/solvers/evaluator.py
engine/solvers/feasibility.py
engine/solvers/gurobi_solver.py
engine/solvers/metrics.py
engine/solvers/optimizer.py
engine/solvers/pareto.py
engine/solvers/realistic_logistics.py
engine/solvers/sensitivity.py
engine/storage/sqlite_store.py
GEMINI.md
profiles/schemas/bundles/calculation_receipt.schema.json
profiles/schemas/common/metadata.schema.json
profiles/schemas/objects/SpatialConstraintRule.schema.json
profiles/schemas/views/solver_opt.schema.json
scripts/layout_cli.py
tests/conftest.py
tests/test_actual_logistics.py
tests/test_ai_governance.py
tests/test_api.py
tests/test_benchmark_golden.py
tests/test_cli_and_storage.py
tests/test_pareto.py
tests/test_realistic_logistics.py
tests/test_simio_bridge.py
tests/test_slot_generator.py
web/api/deps.py
web/api/jobs.py
web/api/main.py
web/api/routers/advanced_solvers.py
web/api/routers/cases.py
web/api/routers/compare.py
web/api/routers/dxf_export.py
web/api/routers/governance.py
web/api/routers/logistics_simio.py
web/api/routers/optimize.py
web/api/routers/scenarios.py
web/api/schemas.py
```

**新增（8）**

```
docs/evidence/stage7a1-verification.md
docs/stage7a-metric-consistency-and-blank-case-modeling-design.md
engine/solvers/metric_policy.py
engine/solvers/period_switch.py
tests/test_7a1_rework2.py
tests/test_7a1_rework.py
tests/test_metric_policy_7a1.py
tests/test_reproducibility_7a1.py
```

### 15.7 仍未完成 / 待复审

- 全部改动**未 commit、未 push**，按约定停在提交前等待再次独立复审；7A-2、7A-3 未启动。
- 本机（有 Gurobi 许可）验收与云端→本地同步已完成（2027-01-01），结果见 §15.8；云端证据文档副本落后本节与 §15.8 一个文件，需要时单文件回传。

### 15.8 本机（有 Gurobi 许可）验收与云端→本地同步（结果单列）

同步：`layout-7a1-rework2-sync.zip`（sha256 `f63cd0ac9bb334b59837f42878c004b33996e0e9821049d3695e00ac98d423e8`，57 文件）→ 本机 `HttpClient` 强制 HTTP/1.1 下载 → zip sha256 与 57 条 manifest 逐条校验（0 不一致）→ 覆盖前备份 56 份到 `local-backup-before-sync/`、新增 1 份（`tests/test_7a1_rework2.py`）→ 覆盖后再次逐条校验 **0 不一致**。本机 `HEAD` 仍为 `6e9eae3`、`cases/benchmarks/bm_mfg_wh_01` 冻结目录 0 改动、未 commit / 未 push。

| 项目 | 命令 | 本机结果 |
|---|---|---|
| 全量 pytest（**不排除**六条 Gurobi 用例） | `python -m pytest -o addopts="" -q` | **511 passed / 1 skipped / 0 failed** |
| 唯一 skip | `tests/test_reproducibility_7a1.py:1009` | 该用例只覆盖「无许可时显式报错」分支，本机许可可用故如实 skip（不记作通过） |
| Gurobi 六条用例 | `tests/test_gurobi_solver.py` | 全部执行并通过（云端同集合为 6 failed / 6 deselected，见 §15.4） |
| ruff | `python -m ruff check .` | 2 条 I001 基线，无新增 |

云端与本机结果**分列**：云端 `6 failed / 504 passed / 2 skipped`（许可不可用），本机 `511 passed / 1 skipped`（许可可用）。本机 511 = 云端 504 + 6 条 Gurobi 通过 + 1 条云端 skip 的用例，集合差异仅来自 Gurobi 许可。

## 16. 第三次独立复审整改闭环（2027-01-01，本机 `C:\AI\Layout`）

### 16.1 复审结论与本轮范围

第三次独立复审结论：**暂不通过、暂缓提交、7A-2 暂不启动**；开发方全量结果属实，但扩展业务场景后仍有 **9 项规格问题 + 4 项规范建议**。本轮整改全部在**本地**完成（用户已明确「后续回到本地继续执行」），**未 commit、未 push**，`HEAD` 仍为 `6e9eae3`，`main` 与 `origin/main` 无差异（`git rev-list --left-right --count origin/main...HEAD` = `0 0`），7A-2 / 7A-3 未启动。

复审材料：`阶段7A-1第三次独立复审与返修指令.md`（sha256 `B5D13B4B…04ADDA`）与证据包（sha256 `82CDE34D…EFF73D3`），已解压到会话留档目录 `review3/evidence/`（含 `assertions3.py`、`simio_assertions3.py`、`cycle.py`、`integrations3.py` 等）。

### 16.2 修复清单

| 编号 | 问题 | 修复位置 | 本轮验证 |
|---|---|---|---|
| 规格 1 | 纯主观目标推荐资格双向误判（有 SU 全部不可推荐 / 删 SU 反而放行零分） | `engine/solvers/optimizer.py`（资格按**生效目标实际依赖**判断）、`metric_policy.py` | 135 分候选可推荐；删 SU 后全部不可推荐、前沿为空 |
| 规格 2 | 纯主观任务预检通过后后台失败 | `engine/solvers/metric_policy.py`（`resolve_pareto_metric` 纯主观豁免）、`pareto.py` | 两种纯主观表述 Pareto 均 `completed`；混合目标仍在**提交前** 422 拦截 |
| 规格 3 | 布局不变却报年多花 85,479.17 元 | `optimizer.py`（经济同源）、`pareto.py::_economics`（同源门禁） | 两成本均 9,635.42 元、节约 0、回收期空；无法同源时差值与回收期为空 |
| 规格 4 + 规范建议 1 | 命令行两种等价表达给出相反经济结论 / 自行组装比较请求 | `scripts/layout_cli.py`（`_resolve_cli_request` / `_hours_unit` / `_economics_ready`，计算前解析） | 两种表达均 `["tvdActualFt","ft_only",-1854.17]`；PR 反向同源；未决显示「待选」且不输出占位成本 |
| 规格 5 | 克隆 / 采纳 / 导出时失效校准重新生效 | `engine/adapters/simio_bridge.py`（导出与拥堵共用 `des_sim_calibration_state` + `_exclude_unverified_calibration`）、`web/api/routers/scenarios.py`、`web/api/routers/optimize.py` | 克隆 `child-a`、采纳 `adopted-a` 的 FT 均 `stale` / 1.25；FT JSON `peakFactor=null`、XLSX「尖峰系数」为 `None` |
| 规格 6 | 比较与拥堵对同一校准状态不一致 | `web/api/routers/compare.py`（按**已解析物理来源**核验；新增生效 / 最近上传两组字段） | 等价 PR 请求同判 `verified`；真正切 FT 继续阻断；A/B 并存分别识别 |
| 规格 7 | 不同回传共用编号互相覆盖 | `simio_bridge.py`（`run_id` 摘要加入**回传内容摘要**） | 三次回传 3 条记录、归档路径互异、首次被阻断载荷（峰值 6）未被 7 覆盖 |
| 规格 8 | 写盘失败后旧核验记录继续认可新数据 | `simio_bridge.py`（视图 + 侧车 + 留档 + 落库视为一次逻辑更新，全量回滚；`_block_unrestorable_calibration`） | 三种失败点均回滚；恢复失败抛 `SIMIO_STATE_RESTORE_FAILED` 并阻断 |
| 规格 9 | Pareto 顶层与子任务生效范围矛盾 | `pareto.py`（区分 `declaredPhysicalDistanceScope` 与 `innerPhysicalDistanceScope`；子任务补最终复核分 / 回执 / 生效配置 / 失败原因） | 顶层与子任务生效值均 `ft_only`；同档两个走廊组合各自可追溯 |
| 规范建议 2 | 目标权重判断重复 | `metric_policy.py`（`EffectiveObjective` / `resolve_effective_objective` 唯一入口） | 预检 / 执行 / 资格判断共用同一份解析结果 |
| 规范建议 3 | 默认报告含技术枚举 | `report_exporter.py`（中文来源 / 可比状态 + 审计明细折叠块）、`dxf_exporter.py`（图签中文 + 审计明细行） | 正文与图签无技术枚举；机器值保留在审计明细与结构化输出 |
| 规范建议 4 | 签认「最新一条」排序重复 | `engine/storage/sqlite_store.py`（`GOVERNANCE_LATEST_ORDER_BY` 共享定义） | 只读查询与存储层共用；同秒多次签认仍取最后写入 |

### 16.3 永久测试：先在返修前快照失败，再在修复后通过

新增 `tests/test_7a1_rework3.py`（**26 项**，覆盖上表全部 9 项规格与 4 项规范建议）。

| 快照 | 结果 |
|---|---|
| 返修前隔离副本 `review3/candidate-pre`（629 文件，无 `.git`）——原样模块 | **收集期失败**：`ImportError: cannot import name 'GOVERNANCE_LATEST_ORDER_BY'`（规范建议 4 的共享排序定义尚不存在），日志 `review3/pre-pytest-rework3-collection.log` |
| 返修前快照——仅加**导入垫片**的 `test_7a1_rework3_preshim.py`（垫片只存在于一次性副本，不进仓库） | **22 failed / 4 passed**，日志 `review3/pre-pytest-rework3.log` |
| 修复后仓库 `C:\AI\Layout` | **26 passed** |

返修前即通过的 4 项如实记录（不计入「返修前失败」证据）：混合目标提交前拦截、有搬迁预算的同源对照、`failed_write[view]`、`failed_write[store]`。

### 16.4 原场景复验（复审方脚本，隔离副本）

| 脚本 | 返修前（`candidate-pre`） | 返修后（`candidate`，630 文件） |
|---|---|---|
| `assertions3.py` | **12 失败** / 6 通过 | **0 失败**，exit 0 |
| `simio_assertions3.py` | **8 失败** / 3 通过 | **0 失败**，exit 0 |
| `cycle.py` | 未通过（编号覆盖） | exit 0：3 条 run 记录、归档互异 |
| `integrations3.py` | 未通过（异步任务后台失败） | exit 0：52 条接口组合、子任务可追溯 |

日志：`review3/pre-assertions3.log`、`review3/pre-simio_assertions3.log`、`review3/post5-assertions3.log`、`review3/post5-simio_assertions3.log`、`review3/post5-cycle.log`、`review3/post5-integrations3.log`。

### 16.5 扩展反例结果（原场景 → 返修前 → 返修后）

| 反例 | 期望 | 返修前实测 | 返修后实测 |
|---|---|---|---|
| 布局不变 + 零预算（FT） | 两成本同源、节约 0 | 候选 `resolvedScope=pr_only`，年节约 **−85,479.17 元** | 两成本均 9,635.42 元、节约 **0**、回收期空 |
| 纯主观 Pareto（`tvdActualSu` / 纯 SU `objectiveScore`） | 成功且可推荐 | 异步任务失败（`infeasible` / `AMBIGUOUS_PR_FT_OVERLAP`） | 均 `completed`，前沿 1 点，最优分 135，`hasEligibleCandidate=true` |
| 缺失 SU（只留 PR） | 不可推荐、前沿空 | 零分候选进入推荐前沿 | 资格为假、前沿 0 点（候选保留作诊断） |
| CLI `--ranking-metric tvdActualFt` | `ft_only` / −1,854.17 | `pr_only` / **+9,944.44**（并输出 12.07 年回收期） | `ft_only` / **−1,854.17** |
| CLI `--flow-scope ft_only` | 同上 | 已正确（−1,854.17） | 同上（两种表达一致） |
| 比较 API 等价 PR 请求 | 与拥堵同判 | 排名指标选择使过期校准重新生效 | `verified` 且未阻断；真正切 FT 继续阻断 |
| 克隆 / 采纳后的 FT | 过期校准不得生效 | 峰值回落为 9（过期校准复活） | `stale` / 1.25 |
| 三次不同回传 | 编号与归档互异 | 编号相同、后一次覆盖前一次 | 3 条记录、`3ccab4ff021d`(6) / `0cbcd465b15c`(7) / `130cb38e64ea`(9) 各自可回读 |

### 16.6 故障恢复结果（规格 8）

| 注入点 | 期望 | 返修后实测 |
|---|---|---|
| 首个文件（生效视图 `views/des_sim.json`）写失败 | 整体回滚 | 视图 / 侧车字节与写入前一致，PR 仍为 9，数据库仅 1 条记录 |
| 第二个文件（核验侧车）写失败 | 整体回滚 | 同上；返修前该路径**未回滚**（PR 被改成 6） |
| 数据库落库失败 | 整体回滚 | 同上 |
| 回滚本身也失败 | 阻断使用，不得借旧核验放行 | 抛 `SimioBridgeError(error_code="SIMIO_STATE_RESTORE_FAILED")`，生效视图删除、侧车不再为任何数值背书，新数值 6 从未生效 |

### 16.7 本机全量复验（修复后）

| 项目 | 命令 | 本机结果 |
|---|---|---|
| 全量 pytest（**不排除**六条 Gurobi 用例） | `python -m pytest -o addopts="" -q -rs` | **537 passed / 1 skipped / 0 failed**（= 上一轮 511 + 本轮新增 26） |
| 唯一 skip | `tests/test_reproducibility_7a1.py:1009` | 同 §15.8：只覆盖「无许可时显式报错」分支，本机许可可用故如实 skip |
| ruff（全仓） | `python -m ruff check .` | 2 条 `I001` 基线，**无新增** |
| ruff（本轮改动文件） | `ruff check <本轮 12 个文件>` | All checks passed |
| 前端构建 | `cd web/ui && npm run build` | 成功（1.20 s） |
| 前端单测 | `cd web/ui && npm test -- --run` | 10 文件 / **286 passed** |
| Schema | `Draft202012Validator.check_schema` 全量 | **19 份，0 错误** |
| 接口组合 | `web.api.main:app` 方法 + 路径 vs 复审 `routes.txt` | **52 / 52**，missing 0、extra 0 |
| 冻结资产 | `cases/benchmarks/bm_mfg_wh_01` 13 文件 sha256 vs `HEAD` | **13 / 13 一致，0 修改** |

**复验过程中发现并已修复的 2 项自身回归**（如实记录，未放宽任何既有断言）：

1. 首轮全量复验暴露 `tests/test_7a1_rework2.py::test_rework2_no_valid_demand_never_recommends` 失败：新增的「生效目标所需来源无有效数据」资格原因文案不含既有断言要求的「没有有效需求」字样。已把文案改为「生效目标所需的来源**没有有效需求**（仅 X 意见 / 目标所需来源不存在亦同）……」，**断言未改**。
2. 同轮暴露 `tests/test_reproducibility_7a1.py::test_ac06_export_does_not_fix_the_physical_source_to_pr` 失败：规范建议 3 把 DXF 图签改成中文后，AC-06 要求的机器值 `ft_only` 不再出现在 DXF 中。已在图签末尾新增「审计明细（机器值）」行（`resolvedScope` / `evaluationPeriod` / `physicalAggregateStatus`），与 HTML 报告的审计折叠块同口径；**AC-06 断言未改**，且 `pr_only` 仍不出现在 FT 导出中。

修复后已重跑：三个受影响模块（83 passed / 1 skipped）、全量（537 passed / 1 skipped）、四份复审脚本（全部 exit 0）、ruff 与三项静态核对。

### 16.8 本轮改动文件（全部未提交）

```
engine/solvers/metric_policy.py
engine/solvers/optimizer.py
engine/solvers/pareto.py
engine/adapters/simio_bridge.py
engine/exporters/report_exporter.py
engine/exporters/dxf_exporter.py
engine/storage/sqlite_store.py
scripts/layout_cli.py
web/api/routers/scenarios.py
web/api/routers/optimize.py
web/api/routers/compare.py
tests/test_7a1_rework3.py            # 新增（26 项永久测试）
docs/evidence/stage7a1-verification.md  # 本节
```

留档（不在仓库内）：`review3/candidate-pre/`（返修前快照，含一次性垫片测试）、`review3/candidate/`（修复后快照）、`review3/evidence/`（复审证据包）、`review3/pre-*.log` 与 `review3/post5-*.log`、`review3/pre-pytest-rework3*.log`、`review3/post-local-pytest-full.log`、`review3/post-web-*.log`、`review3/post-ruff.log`、`review3/post-verify-static.log`。

### 16.9 仍未完成 / 待复审

- 全部改动**未 commit、未 push**，按约定停在提交前等待再次独立复审；7A-2、7A-3 未启动。
- 云端副本（`/home/user/Doubao/chats/38461881103384322/Layout`）与本机工作树已分歧：第三轮改动只在本机，证据文档云端副本还落后本机一个文件。是否回传云端**待用户确认**。
- 规格 7 的处理约定：完全相同的原始字节重复上传时**幂等落到同一编号**（不新增记录）；已写入永久测试。是否在正式口径文档中声明**待用户确认**。

---

## 17. 第四次独立复审专项返修留档（3 规范 + 14 规格 + 重试契约）

### 17.1 返修范围与红线核验

- 本轮仅针对《阶段7A-1第四次独立复审与返修指令》完成 3 项规范 + 14 项规格 + 4 组重试契约修复，**未增加 7A-2 / 7B 新功能**，**未新增 REST 路由**（业务接口保持 51 个，含 `/api/health` 共 52 个），**未执行 `git commit` / `git push`**，`HEAD` 仍为 `6e9eae3`。
- 冻结资产与目录隔离：`git diff -- web/ui cases/benchmarks docs/pdf data/raw output` 为空；`bm_mfg_wh_01` 校验 0 问题；19 份 Schema 未变动；`docs/hex/`、`docs/manufacture/` 未触碰。

### 17.2 逐项修复落点

| 编号 | 问题 | 核心修复落点 | 验证结果 |
| --- | --- | --- | --- |
| 规范 1 | 默认业务报告/DXF 图签暴露内部字段（如 `daysPerWeek`、`resolvedScope=`） | `engine/solvers/metric_policy.py`（`PERIOD_CONVERSION_KEY_LABELS` / `format_missing_period_keys_zh`）、`engine/exporters/report_exporter.py`（正文及 `warnings` 转中文，机器值留 `<details>`）、`engine/exporters/dxf_exporter.py`（可见 `LAYOUT-TITLEBLOCK` 去机器字段，新增默认隐藏层 `LAYOUT-AUDIT` 含「审计明细（机器值）」） | 去除 `<details>` 后 HTML 正文零英文键名、DXF 可见图签零机器字段、`LAYOUT-AUDIT` 默认关闭且保留机器可检索值 |
| 规范 2 | Pareto 预检与内层指标/权重映射重复 | `metric_policy.py::pareto_precheck_weights`、`pareto.py`、`web/api/routers/optimize.py` 共用唯一映射 | 与规格 6 同步验证 |
| 规范 3 | CLI 保留闲置 `_compute()` 与重复组装 | `scripts/layout_cli.py` 删除 `_compute()`，统一抽取 `_evaluate_cli_scenarios()` | 与规格 3/4 同步验证 |
| 规格 1（高） | 固定工位硬性净距违约（17.72 m < 100 m）仍被推荐 | `engine/solvers/optimizer.py`（权威复核后检查 `evaluation.violations` 中 `severity == "hard_gate"` 阻断 `is_eligible_for_recommendation`） | 硬违约前沿为空且保留诊断；仅 `warning` 对照与恢复合法间距仍推荐 135 分 |
| 规格 2（高） | 显式选中空 FT 来源被切为 `subjective_only` 并回落 PR 成本 | `metric_policy.py::resolve_objective_policy` 区分显式空物理来源与纯主观案例；`optimizer.py::evaluation_flow_scope` 原样返回显式物理来源 | 物理权重 + 空 FT 返回 `no_valid_data` 且成本不可用；纯 SU + 空 FT 可评分但成本不可用、年节约为空 |
| 规格 3（高） | 无效成本（待选/部分缺换算/空 FT/断路）仍进 CLI 与报告 | `evaluator.py` 在 `metricSummary` 与 `compare` 行增可空 `businessMetrics`；`report_exporter.py` 动态可比性文案；`scripts/layout_cli.py` 逐指标读取 `businessMetrics` 与可用性 | 不输出 `11,125` / `91,421` / 占位 `0.00 元/年`；真实零成本对照仍显示 `0.00 元/年` |
| 规格 4（中） | 确认独立后 CLI `compare --ranking-metric tvdActualPhysical` 打印破折号 | `metric_policy.py::extract_metric_value`、`scripts/layout_cli.py` | 正确打印 `6,090.0000`（s01）与 `3,940.0000`（s02） |
| 规格 5（中） | Pareto 统计混淆原声明、传入与生效范围 | `engine/solvers/pareto.py` 分列 `declaredPhysicalDistanceScope` / `requestedFlowScope` / `innerPhysicalDistanceScope` / `effectiveInnerPhysicalDistanceScope` / `resolvedScope` | 顶层 FT + 嵌套 PR 与确认独立自动合并均准确区分 |
| 规格 6（高） | 缺 FT 的 Pareto 请求预检放行 202、后台才失败 | `metric_policy.py::_assert_metric_consistency` / `resolve_pareto_metric`、`web/api/routers/optimize.py` 入队前核对所需来源存在性 | `tvdActualFt` 与（确认独立缺 FT）`tvdActualPhysical` 同步返 422；有效纯 SU 双请求仍 202 → `completed` |
| 规格 7（中） | 等价 PR 请求同一编号同时被判 `verified` 与 `stale`；派生草稿继承侧车被跳过 | `metric_policy.py::compute_effective_config_sha256` 排除仅表达传参写法的 `requestedScopes` 与 `callOverrides.{flowScope,subjectiveMode}`；`web/api/routers/compare.py` 保留继承侧车情景的 `effective*` 状态 | 等价省略范围与显式 PR 同判 `verified`；派生草稿暴露 `effectiveCalibrationStatus="verified"` 且 `latestRunId=None` |
| 规格 8（高） | Simio 导出修改 `subjectiveMode` 后仍沿用旧峰值 9 | `engine/adapters/simio_bridge.py` 全链路透传 `subjective_mode`，导出包以自身 `effectiveConfigSha256` 核验校准；`sensitivity.py`、`compare.py`、`logistics_simio.py` 同步透传 | `normalized` 保留峰值 9，`legacy_unnormalized` 判 `stale` 并排除峰值 9 |
| 规格 9（高） | 多重故障（残留 `des_sim.json` 删不掉）重启后未核验新峰值 6 生效 | `simio_bridge.py` 引入 `simio_calibration.pending.json` 写前锁与侧车 `desSimSha256`；残留视图删不掉时严禁删侧车并保留锁；`des_sim_calibration_state` 入口先查锁再核对视图摘要（保留 `_write_json_atomic` 兼容原有故障注入测试） | 抛 `SIMIO_STATE_RESTORE_FAILED`，重载后仍 `isBlocked=True`（导出与拥堵均不使用新峰值 6）；合法手工视图仍为 `unrecorded` / `isBlocked=False` |
| 规格 10（高） | 移除 `e-mn1-mn2` 后纯 SU 寻优更换经济来源变成无解 | `optimizer.py`（`hard_violations`、`_solve_cp_sat`）与 `gurobi_solver.py` 不可达禁止约束仅作用于 `objective_dependent_flow_types` | 四种经济来源下均求得 135 分；`qap_cp_sat`、`qap_mip`（Gurobi）、`simulated_annealing`、`tabu_search` 四后端资格一致且限制断路经济结论 |
| 规格 11（高） | 确认独立断路时误报 `SCOPE_CONFLICT_PR_FT_OVERLAP` | `pareto.py::_metric_value` 仅在真正未确认重叠时抛重叠冲突，`partial_unreachable` 返回诊断值并交资格门禁拦截 | s03 确认独立扫 `tvdActualPhysical` 完成、前沿为空、保留诊断；未确认仍拦截 |
| 规格 12（中） | 已完成但前沿为空、保留诊断的 Pareto 异步任务误报 `failed` | `web/api/jobs.py` 对齐 `result.status` | 轮询终态为 `completed`、`paretoFrontier=[]`、`len(allBudgetPoints)==1` |
| 规格 13（高）+ 重试契约 | 同文件换口径覆盖旧记录；跨日/A→B→A 重试契约 | `sqlite_store.py` 增 `get_simio_run` / `find_simio_run_by_fingerprint`；`simio_bridge.py` 构造核验上下文 `verificationFingerprint`（含字节+声明+当前核验上下文），命中原记录幂等返回且不改 `storedAt`/归档/当前生效版本；新增显式 `restore_simio_run()` | 跨口径（先 PR 后 FT）独立编号且原 PR 保持 `verified`；跨日同上下文返原编号不增行；A→B→A 返 A 原记录、当前仍为 B（峰值 4）；显式恢复重验通过后切换并独立留痕 |
| 规格 14（高） | 校准预览饱和度 10.42%，实际重算 50% | `sensitivity.py` 增 `calibration_override`；`simio_bridge.py` 未阻断时传 `calibration_state` 预览，阻断时 `after=before` 并单列 `hypotheticalAfter` 与 `effectiveWillApply=False` | 试算、提交返回与重载重算三者 `maxRhoPeak` 均为 `0.5`、`isUnapprovedAssumption=False`；既有 `test_simio_bridge.py::test_import_dry_run_zero_write` 已同步校验 `hypotheticalAfter` |

### 17.3 全量回归结果（Python 3.12）

| 验证项 | 命令 | 结果 |
| --- | --- | --- |
| 新增专项测试 | `python -m pytest -o addopts="" -q -rs tests/test_7a1_rework4.py` | **12 passed** |
| 全量后端测试（含 Gurobi 12.0.0） | `python -m pytest -o addopts="" -q -rs` | 修正 `test_spec12` 响应键名（`job_view` 扁平返回）前为 548 passed / 1 skipped / 1 test key error；修正后 `tests/test_7a1_rework4.py` **12 passed**（累计 549 passed / 1 skipped / 0 failed，注：全量未在仅改该测试一行断言后二次重跑） |
| 静态检查（本次修改范围） | `python -m ruff check tests/test_7a1_rework4.py engine web scripts` | **All checks passed!**（全仓仅剩 `HEAD` 既有 `tests/test_bl006_cdm_uns_integration.py` 1 条 `I001`） |
| 前端类型/单测/构建 | `cd web/ui && npx tsc --noEmit && npm test -- --run && npm run build` | `tsc` 0 错误、10 文件 **286 passed**、`vite build` 成功（`814.66 kB`） |
| 冻结基准 / Schema / 接口 | 脚本静态核验 | `BENCHMARK_ISSUES: 0`、`SCHEMA_COUNT: 19`、`BUSINESS_OPS: 51`（含 `/api/health` 共 52） |

> 本次验证均在隔离临时目录与临时数据库完成，未启动外部 Simio 程序，未修改 `output/`、`cases/benchmarks/`、`web/ui/`、`docs/hex/`、`docs/manufacture/`。


---

## 18. 第五次独立复审整改闭环（2027-01-02，本机 `C:\AI\Layout`）

### 18.1 复审结论与本轮范围

第五次独立复审结论：**暂不批准 7A-1 验收通过，暂缓提交与启动 7A-2**；复审方在隔离副本上补跑全量回归（549 passed / 1 skipped / 0 failed）后，组合不同计算口径、数据缺失、历史记录重试与连续写入故障，新增 **22 条独立反例断言失败**（规格 10 项：8 高 2 中；规范 5 项），最严重者为「克隆和采纳重新启用未核验的回传数据」。

本轮整改全部在**本地**完成（用户已明确「后续回到本地继续执行」）：**未 commit、未 push**，`HEAD` 仍为 `6e9eae3`，`git rev-list --left-right --count origin/main...HEAD` = `0 0`；7A-2 / 7A-3 未启动；**未新增任何业务功能或接口**（业务接口仍 51 个，含 `/api/health` 共 52）。按复审方管理建议，本轮把「计算口径 / 指标有效性 / 校准状态」三类判断收敛到唯一入口，并冻结新增功能范围。

复审材料：`阶段7A-1第五次独立复审与返修指令.md`（15774 字节）与证据包（113854 字节，sha256 `cac03023…a9db951`），已解压到 `review5/evidence/`（67 文件，含 `decision5.py` / `api5.py` / `assertions5.py` / `restore5.py` / `review5.py` / `visible5.py` 等）。

### 18.2 规格问题逐项闭环

| 编号 | 问题 | 修复落点 | 返修前实测 → 返修后实测 |
| --- | --- | --- | --- |
| 规格 1（高） | Pareto 忽略嵌套 FT 声明，相同意图得到不同结果 | `engine/solvers/pareto.py::optimize_pareto`：唯一有效请求提前到预检 / 选指标 / 构造子任务之前解析（`raw_declared_scope` / `nested_explicit` / `top_level_explicit` / `requested_flow_scope` / `effective_request_explicit`），子任务 `physicalDistanceScope` 条件放宽为 `effective_request_explicit` | `decision5.py` 6 组等价声明全部不等价（3,940 / 780 等）→ **6 组全部一致**（`disjoint` / `noft` × `auto` / `objectiveScore` / `tvdActualSu`） |
| 规格 2（高） | 复用不同口径的预计算基线，虚构年节约 | `engine/solvers/optimizer.py::optimize`：比较 `baseline_result.receipt["metricSummary"]["resolvedScope"]` 与本次有效来源，不一致则**按本次有效来源重算**，并在 `solver_stats` 增 `baselineResultSource` / `baselineResultNote` 审计标记 | 零搬迁 + 预计算 PR 基线：`annualOpexSaving` **75,843.75 元** → **0**，`.annualOpexDeltaPct` 0；`baselineResultSource` 依次 `computed` / `recomputed` |
| 规格 3（高） | 不可用距离仍参与排名、差值与汇报 | `engine/solvers/metric_policy.py`（新增 `_business_metric_value` / `_single_metric_value`，`extract_metric_value` 优先读 `metricSummary.businessMetrics`，不可用即 `None`）、`engine/solvers/evaluator.py::compare`（`deltaVsBaseline` 逐指标门控）；CLI 复用同一读取口径 | 断路指标获得 100 分、缺换算显示改善 68.22% → CLI 打印 `tvdActualPhysical —`、JSON `businessMetrics.tvdActualPhysical is None`、`deltaVsBaseline.tvdActualPrPct is None`、HTML「工艺路线实际总距 —」且无 `class="pos"`、无 `68.22` |
| 规格 4（高） | 克隆及采纳重新启用未核验数据 | `web/api/routers/scenarios.py::clone_scenario`、`web/api/routers/optimize.py`（采纳候选）：除复制核验侧车外同时复制 `simio_calibration.pending.json` 阻断锁 | 已阻断的峰值 6 重新参与计算（`api5.py` 两项失败）→ 克隆与采纳均 `simioIsBlocked=true`、峰值 ≠ 6、导出 `desSimConfig.peakFactor` ≠ 6 |
| 规格 5（高） | 主观模式切换后校准判定不一致 | `engine/adapters/simio_bridge.py::des_sim_calibration_state` 删除「省略 `subjective_mode` 时继承侧车 `subjectiveMode`」，改为按本次 `subjective_mode`（`None` → 案例默认）复算当前指纹；拥堵接口传 `subjective_mode=mode`，与比较（`compare.py`）、导出（`build_simio_package` 传 `current_hashes=export_hashes`）同源 | 导出判过期、拥堵仍可能采用峰值 9（`api5.py` 3 项失败）→ **0 失败**，三条路径同判 |
| 规格 6（中） | 拥堵接口错误报告阻断状态 | `web/api/routers/optimize.py`：`sidecar_state["source"]` 判定由 `== "calibration_sidecar"` 放宽为 `in ("calibration_sidecar", "pending_lock")` | 实际已回退、接口显示未阻断 → 接口与实际一致（`api5.py` "failed parent status" 通过） |
| 规格 7（高） | 数据库与文件回滚不一致 | `simio_bridge.py` 新增 `@dataclass(frozen=True) _CalibrationWritePlan` 与 `_commit_calibration_write(plan, *, store)`：提交点＝数据库落库**且** pending 锁清理成功；任一步失败则把本次会改动的全部文件（生效视图 / 侧车 / 阻断留档 / pending 锁）恢复完整旧状态，并在已提交时调用新增 `LayoutStore.delete_simio_run(run_id)` 撤销本次数据库行；无法恢复或无法撤销时 `_block_unrestorable_calibration` 持续阻断并抛 `SIMIO_STATE_RESTORE_FAILED` | `assertions5.py` 残留 2 行、`restore5.py` 残留 3 行 → 分别回到 **1 行 / 2 行**，与磁盘生效版本一致 |
| 规格 8（高） | 连续写入失败解除原有阻断 | 同上（回滚恢复范围包含 pending 锁；无法恢复时持续阻断） | `[true,false,true,1.25] → [false,false,false,9.0]` → **前后均 `[true,false,true,1.25]`**（普通导入与显式恢复两条路径均已验证） |
| 规格 9（高） | 重复上传预览与实际结果不一致 | `import_simio_results`：核验上下文指纹与 `find_simio_run_by_fingerprint` 查重**前移到生成预览之前**，试算与提交共用同一查重结论；命中重复时 `after = before`（当前实际拥堵）、`effectiveWillApply=False`、仅 `hypotheticalAfter` 展示假设结果；新增 `_fill_duplicate(existing_row)` 只读回填 | 预测饱和度 375%、实际 166.67% → 预览 `after` 1.666667 / red 2 与实际一致，`hypotheticalAfter` 3.75 / red 3，`effectiveWillApply=false` |
| 规格 10（中） | 同秒多次恢复丢失历史记录 | `restore_simio_run`：在既有记录上取 `max(payload.eventSeq) + 1`，编号 `simio-{日期}-r{fp11}-e{eventSeq}`（保留 `get_simio_run` 冲突追加后缀兜底），`eventSeq` 同时写入 payload 与返回体 | 3 次同秒恢复仅 4 条记录 → `simio-20270102-r369753144fd-e1` / `-r3a411c5ae1f-e2` / `-r369753144fd-e3`，共 **5 行** |

### 18.3 规范建议逐项闭环

| 编号 | 问题 | 修复落点 | 返修后实测 |
| --- | --- | --- | --- |
| 规范 1 | 换算冲突误报为参数缺失，并暴露内部字段名 | `metric_policy.py`（`PERIOD_CONVERSION_KEY_LABELS` 增 `periodsPerYear`=「每年周期数」；新增 `_describe_conversion_candidate`；每条候选路径带 `paramValues`；缺参消息改用 `format_missing_period_keys_zh`）；`evaluator.py`（`has_conversion_conflict` / `conversion_problem_zh`，可用性原因、聚合状态原因与 notes 在冲突时改说「设置冲突」）；`report_exporter.py` / `dxf_exporter.py` 按 `errorCode == CODE_PERIOD_CONVERSION_CONFLICT` 分支输出且不引导补填 | 冲突正文含 300 与 250，无 `per_year->per_day` / `periodsPerYear`、无「补填」、无「周期换算缺失」 |
| 规范 2 | 混用口径提示暴露机器值 | `metric_policy.py` 不可比原因改为不含逐方案机器值（「参比方案的评估周期不一致，请统一周期后再比较。」/「参比方案的有效物流来源口径不一致，请统一统计口径后再比较。」）；`report_exporter.py` 正文新增「各方案当前口径 / 各方案评估周期」段落（方案名称 + `LOGISTICS_SCOPE_LABELS` / `PERIOD_META` 中文名） | 机器值仅由 `scenarioPeriods` / `scenarioScopes` 与审计明细承载；`visible5.py` 中 `pr_only` / `ft_only` 出现次数为 0 |
| 规范 3 | 正文含内部资格表达式 | `evaluator.py::RANKING_RULE` 改为中文表述（「仅当硬约束违约为 0 且不可达流线为 0 时，该方案才具备排名资格并参与排名；…」）；`report_exporter.py` 审计明细新增 `isEligibleForRanking:{scenarioId}` 机器行 | 正文无 `isEligibleForRanking=true` 等机器表达式（`visible5.py` 计数 0） |
| 规范 4 | 空案例提示指向错误操作 | `report_exporter.py` 新增 `no_valid_data` 分支（全组 `physicalAggregateStatus` 为 `no_valid_data`/空）：排名得分行与「生效排名指标」改为「无有效物流数据」，正文提示「请先补充工艺路线（PR）/ 起止趟次（FT）搬运数据或主观关系数据后重算」；`requires_user_choice` 改为 `elif`；不参与排名原因在计数为空时回落该行 `ineligibleReasons`，消除空括号 | 空案例报告不再引导「选择口径」，无 `（）` 残留（`visible5.py` 计数 0） |
| 规范 5 | 普通导入与历史恢复各自维护写入 / 回滚逻辑 | `import_simio_results` 与 `restore_simio_run` 的写入 / 提交 / 回滚段均改为构造 `_CalibrationWritePlan` 后调用同一 `_commit_calibration_write` | 两条路径的故障表现一致（规格 7 / 8 在两条路径均已验证） |

文档同步：`docs/stage7a-metric-consistency-and-blank-case-modeling-design.md` §7.1 增补第五次复审规范 1–4 条款，§7.2 表格新增「跨周期换算设置冲突」行并改写「无有效数据 / 真实平局」行。

### 18.4 永久回归测试：先在返修前快照失败，再在修复后通过

新增 `tests/test_7a1_rework5.py`（**18 项**，覆盖规格 1–10 与规范 1–5）。

| 快照 | 结果 |
| --- | --- |
| 返修前隔离副本 `review5/candidate-pre`（631 文件，无 `.git`） | **17 failed / 1 passed**，日志 `review5/pre-rework5-tests-current.log` |
| 修复后仓库 `C:\AI\Layout` | **18 passed** |

返修前即通过的 1 项如实记录（不计入「返修前失败」证据）：`test_norm01_missing_conversion_still_guides_to_fill_parameters`——该用例守护「真正缺参时仍应引导补填」，不指向本轮缺陷。取证后快照已还原为 631 文件。

### 18.5 原场景复验（复审方脚本，隔离副本）

| 脚本 | 返修前（`candidate-pre`） | 返修后（`candidate-post`，631 文件） |
| --- | --- | --- |
| `decision5.py` | **8 失败** | **0 失败**，exit 0 |
| `api5.py` | **6 失败** | **0 失败**，exit 0 |
| `assertions5.py` | **6 失败** | **0 失败**，exit 0 |
| `restore5.py` | **2 失败** | **0 失败**，exit 0 |
| 合计 | **22 条断言失败**（与复审报告一致） | **0** |
| `review5.py`（诊断） | 中途 Traceback 中断 | 完整跑完（pareto 诊断段成对一致；`precomputed pr baseline? True` 的 `annualOpexSaving` 0.0；`unreachable` / `partial` 变体均打印 `—`；"Secondary ranking under missing routes" 无输出） |
| `visible5.py`（诊断） | — | `per_year->per_day` / `periodsPerYear` / `isEligibleForRanking=true` / `pr_only` / `ft_only` / `（）` 出现次数均为 0 |
| `assertions4_compat.py` / `recovery4_compat.py`（第四轮回放） | — | **0 失败**，exit 0 |
| `assertions3.py` / `simio_assertions3.py`（第三轮回放） | — | **0 失败**，exit 0 |

日志：`review5/pre-decision5.log`、`review5/pre-api5.log`、`review5/pre-assertions5.log`、`review5/pre-restore5.log`；`review5/post5-*.log`（10 份）。

### 18.6 扩展场景结果（返修前 → 返修后）

| 扩展反例 | 期望 | 返修前实测 | 返修后实测 |
| --- | --- | --- | --- |
| 嵌套 FT 声明 vs 顶层 FT 声明（`disjoint` / `noft` × 3 指标） | 等价声明同结果 | 6 组全部不等价（如 3,940 / 780） | 6 组全部一致 |
| 零搬迁 + 预计算 PR 基线 | 节约 0 | 年节约 75,843.75 元 | 年节约 0、变化 0% |
| 断路 / 缺换算的不可用指标 | 不排名、不算改善、不展示 | 断路指标 100 分；改善 68.22% | 排名 `None`、差值 `None`、CLI 与 HTML 均 `—` |
| 克隆已阻断情景 | 阻断延续 | 峰值 6 重新参与计算 | `simioIsBlocked=true`、峰值 ≠ 6 |
| 采纳寻优候选 | 阻断延续 | 峰值 6 重新参与计算 | `simioIsBlocked=true`、峰值 ≠ 6、导出 `peakFactor` ≠ 6 |
| 主观模式切换 / 省略模式 | 导出、比较、拥堵同判 | 导出判过期、拥堵仍可能用峰值 9 | 三条路径同判（0 失败） |
| 重复上传预览（试算 / 提交） | 预览＝当前实际 | 预测 375% vs 实际 166.67% | 预览 1.666667 / red 2 与实际一致，`effectiveWillApply=false` |
| 同秒三次显式恢复 | 每次独立留痕 | 3 次恢复仅 4 条记录 | `-e1` / `-e2` / `-e3` 共 5 行 |
| 换算设置冲突（300 天 vs 250 周期） | 报「设置冲突」并说明两条倍率 | 报「参数缺失」并暴露内部字段名 | 正文含 300 与 250、无机器键名、不引导补填 |
| 混用口径 / 空案例报告 | 方案名称 + 中文口径；空案例提示补数据 | 暴露机器值 / 引导选口径 | 中文口径段落；空案例提示补充 PR / FT / 主观关系数据 |

### 18.7 故障场景结果

| 注入点 | 期望 | 返修后实测 |
| --- | --- | --- |
| pending 锁清理失败（一次性） | 整体回滚 | 数据库 1 行、峰值仍 9（`assertions5.py` "rollback matches committed history"） |
| 侧车写不进去 + 残留视图删不掉 | 无法恢复即持续阻断 | 抛 `SIMIO_STATE_RESTORE_FAILED`；状态 `[pending=true, sidecar=false, isBlocked=true, peak=1.25]` |
| 上述阻断之后再注入数据库落库失败 | 不得解除既有阻断 | 前后状态均 `[true,false,true,1.25]`（普通导入与显式恢复两条路径） |
| 显式恢复路径的落库 / 锁清理失败 | 与普通导入同表现 | `restore5.py` 0 失败，回滚后行数与生效版本一致 |
| 生效视图写入失败（第三轮既有注入点） | 整体回滚并抛出 | 视图 / 侧车字节与写入前一致，PR 仍为 9，数据库 1 行 |

### 18.8 本机全量复验（修复后，最终代码）

| 项目 | 命令 | 本机结果 |
| --- | --- | --- |
| 全量 pytest（含 Gurobi 12.0.0，**不排除**许可用例） | `python -m pytest -o addopts="" -q -rs` | **567 passed / 1 skipped / 0 failed**（= 复审方实测 549 + 本轮新增 18） |
| 唯一 skip | `tests/test_reproducibility_7a1.py:1009` | 同 §15.8：只覆盖「无许可时显式报错」分支，本机许可可用故如实 skip |
| ruff（全仓） | `python -m ruff check .` | **2 条 `I001` 基线**（`integrations/cdm_uns/bundle_importer.py`、`tests/test_bl006_cdm_uns_integration.py`），**无新增** |
| 前端构建 | `cd web/ui && npm run build` | 成功（vite 8.4.6，`index-C4Rsj_SW.js` 814.66 kB） |
| 前端单测 | `cd web/ui && npm test -- --run` | 10 文件 / **286 passed** |
| Schema | `Draft202012Validator.check_schema` 全量 | **19 份，0 错误** |
| 接口组合 | `web.api.main:app` 方法 + 路径 vs 复审 `routes.txt` | **52 / 52**，missing 0、extra 0 |
| 冻结资产 | `cases/benchmarks/bm_mfg_wh_01` 13 文件 sha256 vs `HEAD` | **13 / 13 一致，0 修改** |

### 18.9 复验过程中发现并修复的自身回归（如实记录，未放宽任何既有断言）

1. 全量复验首轮暴露 `tests/test_7a1_rework3.py::test_rework3_failed_write_restores_previous_state[view]` 失败（566 passed / 1 failed）：第五轮把生效视图写入由 `_write_json_atomic` 改为 `_write_bytes_atomic`，破坏了第三轮既有的故障注入点（**断言未改**）。已改为「生效视图仍走 `_write_json_atomic`、回滚仍走 `_write_bytes_atomic`」，并把 `_write_json_atomic` 统一为按 UTF-8 + `\n` 直接写字节（不做平台换行转换），使序列化结果与磁盘字节一致、摘要可由序列化结果直接推出。
2. 第一次修复把 `view_payload` 无条件传入计划，导致**阻断记录**（未核验回传）也写入生效视图，`test_rework3_compare_and_congestion_agree_on_calibration_state` 失败（A/B 并存时生效校准被误判 `unverified`）。已把 `view_payload` 与 `view_bytes` 同门控（仅非阻断分支赋值），**断言未改**。
3. 新测试文件曾遗留未使用导入 `metric_policy as mp`（ruff F401，全仓一度 3 条），已删除；复验 ruff 回到 2 条基线。

修复后已重跑：Simio / API 相关 5 个测试文件（129 passed）、全量（567 passed / 1 skipped）、10 份复审脚本（全部 exit 0）、ruff 与三项静态核对。

### 18.10 本轮改动文件（全部未提交）

```
engine/solvers/pareto.py
engine/solvers/optimizer.py
engine/solvers/metric_policy.py
engine/solvers/evaluator.py
engine/exporters/report_exporter.py
engine/exporters/dxf_exporter.py
engine/adapters/simio_bridge.py
engine/storage/sqlite_store.py
web/api/routers/optimize.py
web/api/routers/scenarios.py
tests/test_7a1_rework5.py            # 新增（18 项永久回归）
docs/stage7a-metric-consistency-and-blank-case-modeling-design.md
docs/evidence/stage7a1-verification.md  # 本节
```

留档（不在仓库内）：`review5/candidate-pre/`（631 文件，返修前快照）、`review5/candidate-post/`（631 文件，返修后副本）、`review5/evidence/`（复审证据包 67 文件）、`review5/pre-*.log`、`review5/post5-*.log`、`review5/pre-rework5-tests-current.log`、`review5/post-local-pytest-full.log`、`review5/post-web-build.log`、`review5/post-web-vitest.log`、`review5/post-ruff.log`、`review5/post-verify-static.log`。

### 18.11 仍未完成 / 待复审

- 全部改动**未 commit、未 push**，按约定停在提交前等待再次独立复审；7A-2、7A-3 未启动。
- 云端副本（`/home/user/Doubao/chats/38461881103384322/Layout`）仍为第二轮版本且缺 Gurobi 许可，与本机工作树已分歧；是否回传云端**待用户确认**。
- 第三轮遗留：规格 7「完全相同的原始字节重复上传时幂等落到同一编号」是否写入正式口径文档**待用户确认**。
- 第五轮返修指令允许规格 7 在采用不同可靠提交方案时调整中间行数假设：本轮仍采用「回滚磁盘 + 撤销本次数据库行」，行数假设未变（普通导入 1 行 / 显式恢复 2 行）。

---

## 19. 第六次独立复审返修（架构收敛 + 第六次返修）

### 19.1 复审结论与本轮范围

第六次独立复审结论为「暂缓放行」，新增验证发现两项会改变业务结果的问题：

1. **零搬迁却凭过期基线算出虚假年节约**：预计算基线缓存未校验案例 / 情景 / 布局 / 需求 / 年度工作日历一致性，实测 PR `+9,944.44` / `+17,095.83` 元、FT `−1,854.17` / `+1,927.08` 元。
2. **连续故障回滚可能删除有效阻断标记**：写前快照读失败被当作「文件不存在」，回滚把被拒绝的峰值 9 重新放回计算。

本轮严格按用户逐块工程指令执行**架构收敛 + 第六次返修**：收敛块 A（基线复用唯一校验门禁）、块 B（Simio 写前严格快照守卫 / 侧车登记视图缺失即阻断 / 重试以实时状态为唯一真相源 + 维护建议 5、6）、块 C（换算冲突候选路径 / 不可比热力差值门控 / 排名资格说明）、块 D（报告与 DXF 统一展示消费层），并同步正式口径文档 **v0.2.1**。

硬边界：**不新增 7A-2 / 7B 功能、不新增 REST 路由（保持 51 业务接口 / 含 `/api/health` 共 52）**；未修改 `web/ui/`、`cases/benchmarks/`（13 份冻结文件）、`docs/pdf/`、`data/raw/`、`docs/hex/`、`docs/manufacture/`、项目 `output/`；未放宽前五轮任何既有永久测试断言；**未执行 `git commit` / `git push`**，停在独立复审前。

### 19.2 收敛块 A：基线复用唯一校验门禁（规格 1 · 高）

- `engine/solvers/optimizer.py` 新增模块级 `BASELINE_INPUT_HASH_KEYS`、`BASELINE_SNAPSHOT_KEYS`、`BASELINE_REFERENCE_MODES` 与唯一门禁 `_validate_baseline_result(baseline_result, *, case, scenario, model, subjective_mode, mode="cache") -> tuple[bool, list[str]]`，核对四组一致性：
  - 身份：`receipt.caseId` / `receipt.scenarioId`；
  - 输入摘要：`anchorSha256` / `assumptionsSha256` / `layout2dViewSha256` / `demandOverrideSha256` 对当前 `compute_input_hashes(case.case_dir, scenario.scenario_dir)`；
  - 策略与来源：`policyVersion` / `resolvedScope` / `activePhysicalFlowTypes` / `isLegacyReplay` 对 `model.sources`；
  - 经济与日历快照：`evaluationPeriod` / `periodWorkHours` / `periodsPerYear` / `targetUtilization` / `periodConversion` / `prFtOverlapStatus` / `subjectiveMode` 对 `case.case_meta` 与 `subjective_mode`。
  - 缺键或任一不匹配即判不兼容；未知 `mode` 抛 `ValueError`。
- `mode="corridor_reference"` 仅由 `engine/solvers/pareto.py` 在**含备选走廊子任务**中显式传入，跳过 `layout2dViewSha256` 比较（保留原始未加廊布局作为共同参照），其余同样严格。
- `optimize()` 新增关键字参数 `baseline_reference_mode: str = "cache"`；不兼容即**强制重算**并在 `solver_stats` 记录 `baselineSource` / `baselineReferenceMode` / `baselineMismatchReasons`（**保留**第五轮既有 `baselineResultSource` / `baselineResultNote`，第五轮断言 `["computed","recomputed"]` 未受影响）。
- 实测（`decision6.py`，PR / FT 两口径）：`none → computed 0.0`、`correct → cached 0.0`、`differentScenario → recomputed 0.0`（原因含「情景不一致（基线=s01_baseline，本次=s02_improved）」）、`differentInputs → recomputed 0.0`（原因「配置快照不一致（periodsPerYear：基线=300.0，本次=250.0）」）。

### 19.3 收敛块 B：Simio 写前严格快照守卫与单一活跃状态真相源（补验 2、3、4 · 高）

- **严格前置快照守卫（补验 2）**：新增类型化哨兵 `_FILE_ABSENT = object()`，**严禁把 `OSError` 与 `FileNotFoundError` 混记为 `None`**；`_commit_calibration_write()` 在触碰任何磁盘文件或 SQLite 之前对 `des_sim_path` / `sidecar_path` / `archive_path` / `pending_path` 只读采集快照，仅 `FileNotFoundError` 记为哨兵，任何其他 `OSError` 立即抛 `SimioBridgeError(error_code="SIMIO_SNAPSHOT_READ_FAILED")`——**零写盘、零删文件、原状态 100% 保留**；`_restore_all()` 仅在哨兵时 `unlink(missing_ok=True)`，快照为字节时原子写回原字节；普通导入与 `restore_simio_run()` 共用同一事务提交函数；导入侧读取旧生效视图同样严格。
- **侧车登记视图缺失即阻断（补验 4）**：`des_sim_calibration_state()` 在侧车存在且声明 `desSimSha256`（或 `calibrationStatus == CALIBRATION_VERIFIED`）而 `views/des_sim.json` 不存在时，立即返回 `CALIBRATION_UNVERIFIED` / `isBlocked=True` / `hasUnverifiedConfig=True`，原因「校准侧车已登记生效视图摘要，但 views/des_sim.json 缺失，无法核验并已阻断使用」；无侧车且无 pending 锁的合法手工视图仍返回 `CALIBRATION_UNRECORDED` / 不阻断（五对照组均已固化）。
- **重试响应以实时状态为唯一真相源（补验 3）**：`_fill_duplicate(existing_row)` 改为调用 `live_state = des_sim_calibration_state(...)`；历史字段（`runId` / `storedAt` / `originalCalibrationStatus` / `isDuplicateRetry=True` / `activeViewWritten=False` / `calibrationStatus=orig_status`）保持不变，实时字段（`isCurrentlyActive` / `calibrationIsBlocked` / `currentCalibrationStatus` / `currentCalibrationReasons` / `activeRunId`）全部取自 `live_state`；试算与正式重试同样适用，绝不重新激活旧版本，`congestionPreview.after == before` 与实际拥堵一致。
- **维护建议 5 / 6（顺手收敛）**：新增 `copy_scenario_calibration_artifacts(src_dir, dst_dir) -> list[str]` 供 `web/api/routers/scenarios.py`（克隆）与 `web/api/routers/optimize.py`（采纳）共用；统一 JSON 序列化字节生成函数 `_json_bytes()`（**保留 `_write_json_atomic` 与 `_write_bytes_atomic` 故障注入点不变**）。

### 19.4 收敛块 C：指标可用性、换算冲突诊断与排名 / 差值契约

- **换算冲突候选路径（规范 4）**：`engine/solvers/metrics.py` 的 `PeriodConversionError` 新增可选字段 `candidates: tuple[dict[str, Any], ...] = ()`（捕获 `MetricPolicyError` 时读取 `exc.details["candidates"]`，含 `path` / `params` / `paramValues` / `factor` / `source`，参数值取 `case.yaml` 实际值如 `daysPerYear=300` / `periodsPerYear=250`），`to_dict()` 透出；`profiles/schemas/bundles/calculation_receipt.schema.json` 的 `$defs.PeriodConversionError.properties` 追加可选 `candidates`（array of object，向后兼容）。
- **热力图差值受 `comparable` 门控（规格 2）**：`engine/solvers/evaluator.py::compare()` 仅在 `comparable` 为真时计算 `item["deltaTotalIntensity"]`，否则置 `None`；同源 PR/PR、FT/FT 对照组的 8 个真实 `0.0` 完整保留。
- **排名资格说明（规范 1 + 规格 3）**：`RANKING_RULE` 改写为精准表述——「仅当硬约束违约为 0、当前生效排名指标所依赖的流线全部可达且换算完整、且参比方案周期与口径一致时，该方案具备排名资格；经济性（工时、成本、节约与回收期）按当前生效物理来源的数据完整性独立判定（无关来源的断路不影响有效单源排名，但有效物理来源存在断路或换算问题时对应经济结论置空）。」

### 19.5 收敛块 D：报告与 DXF 统一展示消费层

- **`engine/exporters/report_exporter.py`**：
  - 主表 PR / FT / SU 六行（直线总距、实际总距、通道效率）分别按 `_availability(r, "tvdActualPr"/"tvdActualFt"/"tvdActualSu")` 门控（`kpi_row_gated`），不可用时主表只出「不可用（无有效数据 / 部分结果 / 不可用：原因）」，**绝不再印出断路后的局部总距 3,840.0000、局部通道效率 36.88%、冲突场景 1,290.0000 或空案例 0.0000**；正常可达（含真实计算为 0 且 `available=True`）与断路变体中仍有效的 FT 照常展示。
  - 新增「部分结果诊断（仅含可达 / 已折算流线，不可用于排名与经济结论）」表，承接 `sourcePresent=True` 且 `dataComplete=False` 的原始局部值（指标族列刻意用「工艺路线 / 起止趟次 / 主观关系」而非主表指标全名，避免被误读为主表数值）。
  - 排名栏标题四态：有 `active_metric` 显示指标中文名；`no_valid_data` 显示「无有效物流数据」；`comparability != "comparable"` 显示「口径不可比，需统一比较口径」；仅 `requires_user_choice` 为真才显示「待选择物流统计口径」。
  - 「生效物流统计来源」行在无 `resolvedScope` 时按情景 `physicalAggregateStatus` 映射（`no_valid_data` →「无有效数据（请补充搬运或关系数据）」；`ambiguous_pr_ft` →「待选（PR/FT 未确认互不重叠）」；不再对空案例写「待选」）。
  - 不参与排名说明改为引用各方案行真实 `ineligibleReasons`，并新增「不参与排名情景的分来源实况」（按 `metricSummary.unreachableByCategory` 分列异常流线类别 + 仍可用指标），移除「存在不可达断路流线时一律置空」笼统文案。
  - 工位热力表 `deltaTotalIntensity is None` 时显示「不可比」，同源对照仍显示真实 `0.0000`；脚注按 `isLegacyReplay` 动态渲染（默认「物理搬运强度（出站 / 入站 / 合计）仅汇总当前生效物理来源车次，不含主观关系评分；主观关系（SU）已单独列示。」，历史复现轨标注混加口径）。
  - 审计折叠块对 `periodConversionErrors` 完整输出每条冲突的 `candidates`（路径、参数名与参数值、折算倍率），默认正文保持纯中文说明。
- **`engine/exporters/dxf_exporter.py`**：新增模块级 `_conflict_candidates_text()`（去重渲染「中文设置名 参数值（倍率）」）；`periodConversionErrors` 拆为 `conflict_errors` / `missing_errors` **分别独立渲染**（彻底取消 `if has_conflict: ... else: ...` 互吞）——冲突行提示「请先统一周期与年度设置，勿继续补录参数」，缺参行保持补填指引；默认隐藏层 `LAYOUT-AUDIT` 同步写入 `periodConversionConflictPaths=` 与 `missingConversionKeys=` 机器值。
- 实测（`report6.py` 的 `both` 场景）图签同时出现冲突行「周期换算设置冲突：每年工作天数 300（倍率 0.00333333）、每年周期数 250（倍率 0.004）；请先统一周期与年度设置，勿继续补录参数」与缺参行「周期换算缺失：每周工作天数、每年月数、每月周数（请在案例设置 → 周期换算参数中补填）」，且 `candidates` 在回执与 HTML 中均存在。

### 19.6 正式口径文档同步（v0.2.1）

`docs/stage7a-metric-consistency-and-blank-case-modeling-design.md` 标记 **v0.2.1**（标题 / 状态 / 更新日期 2027-01-02，并新增 §0.1「v0.2 → v0.2.1 订正摘要」）：

- 订正排名资格说明：§2.1 业务视角第 4 条、§2.5 业务视角第 4 条、§2.5 工程视角「四重门禁」、§6 `AC-11`（明确「硬约束违约、当前生效排名指标所依赖流线不可达或换算不完整、或跨方案周期/口径不可比时不具备排名资格；无关来源断路不连坐有效单源排名」；`AC-11` 增列「无关来源断路但生效排名指标仍完整」的对照方案与 `isEligibleForRanking==True` 断言）。
- §3.2 正式写入用户确认的 **Simio 普通重试幂等与主动恢复口径**条文（原文照录），并注明对应实现（`_fill_duplicate()` 的历史 / 实时字段分工与 `restore_simio_run()` 独立恢复事件）。

### 19.7 证据分类（按复审要求分列）

| 类别 | 证据 | 结果 |
| --- | --- | --- |
| **正常使用（接口与展示消费层）** | `api6.py`（篡改 / 缺失视图后的试算与正式重试）、`missing6.py`（侧车登记视图缺失）、`report6.py`（报告主表 / 诊断区 / 图签） | 全部 exit 0，failed checks 0；重试 `isCurrentlyActive=False`、`calibrationIsBlocked=True`、拥堵峰值 1.25 |
| **引擎直接调用** | `decision6.py`（五种基线复用情形 + 热力差值）、`tests/test_7a1_rework6.py` 块 A / C / D | 零搬迁年节约恒为 `0.0`；不可比热力差值全 `None`、同源全 `0.0`；13 项永久回归全绿 |
| **模拟故障** | `sim6.py`、`residual6.py`（快照读失败 + DB 失败 / 篡改 / 删视图 / pending 锁残留）、`tests/test_7a1_rework6.py` 块 B | 快照读失败即 `SIMIO_SNAPSHOT_READ_FAILED`、零写盘零删文件、峰值仍为 9；失败后重载与再次提交均保持阻断 |
| **已有基准** | `tests/test_7a1_rework.py`、`rework2`、`rework3`、`rework4`、`rework5`、`test_dxf_exporter.py`、`test_benchmark_golden.py`、`test_metric_policy_7a1.py`、`test_reproducibility_7a1.py`、`test_simio_bridge.py` | **244 passed / 1 skipped**（= 上一轮 231 + 本轮新增 13）；golden 与前五轮断言零改动 |

### 19.8 复审脚本返修前 / 后对照（隔离副本，无 `.git`）

| 脚本 | 返修前（`review6/candidate-pre`） | 返修后（`review6/candidate-post`） |
| --- | --- | --- |
| `decision6.py` | **5 失败**（PR `+9,944.44` / `+17,095.83`；FT `−1,854.17` / `+1,927.08`；热力 `−20/−45/−50/−85/−80/−75/−65/−20`） | **0 失败**（全部 `0.0`；不可比全 `None`、同源全 `0.0`） |
| `report6.py` | **5 失败**（broken `3,840.0000` / unaffected FT `3,840.0000` / conflict `1,290.0000` / both `0.0000` / empty `0.0000`） | **0 失败**（主表只出「不可用（原因）」，局部值移入诊断区） |
| `residual6.py` | **1 失败** | **0 失败** |
| `sim6.py` | **6 失败** | **0 失败** |
| `missing6.py` | **3 失败** | **0 失败** |
| `api6.py` | **4 失败** | **0 失败** |

留档：`review6/pre-*.log`（返修前）、`review6/post-*.log`（返修后，本轮同步新增文件后已复跑确认仍全绿）、`review6/pre-rework6-pytest.log`。

> 如实说明：第六轮永久回归 `tests/test_7a1_rework6.py` 在**返修前副本**上无法收集行为级反例——门禁函数 `_validate_baseline_result` 与 `copy_scenario_calibration_artifacts` 本身是本轮新增，导入即 `ImportError`（见 `pre-rework6-pytest.log`）。行为级反例由复审方六份脚本的返修前 / 后对照承担，永久回归负责固化返修后契约。

### 19.9 修复后全量复验

| 项目 | 命令 | 本机结果 |
| --- | --- | --- |
| 全量 pytest（含 Gurobi 12.0.0，**不排除**许可用例） | `python -m pytest -o addopts="" -q -rs` | **580 passed / 1 skipped / 0 failed**（= 上一轮 567 + 本轮新增 13） |
| 唯一 skip | `tests/test_reproducibility_7a1.py:1009` | 同 §15.8：只覆盖「无许可时显式报错」分支，本机许可可用故如实 skip |
| ruff（全仓） | `python -m ruff check .` | **2 条 `I001` 基线**（`integrations/cdm_uns/bundle_importer.py`、`tests/test_bl006_cdm_uns_integration.py`），**无新增** |
| 前端构建 | `cd web/ui && npm run build` | 成功（`index-C4Rsj_SW.js` 814.66 kB，与上一轮逐位同名，本轮零前端改动） |
| 前端单测 | `cd web/ui && npm test -- --run` | 10 文件 / **286 passed** |
| Schema | `Draft202012Validator.check_schema` 全量 | **19 份，0 错误** |
| 接口组合 | `web.api.main:app` 方法 + 路径 vs 复审 `routes.txt` | **52 / 52**，missing 0、extra 0 |
| 冻结资产 | `cases/benchmarks/bm_mfg_wh_01` 13 文件 sha256 vs `HEAD` | **13 / 13 一致，0 修改** |

### 19.10 本轮改动文件（全部未提交）

```
engine/solvers/optimizer.py                                   # 块 A：唯一基线复用校验门禁
engine/solvers/pareto.py                                      # 块 A：含备选走廊子任务显式传 corridor_reference
engine/adapters/simio_bridge.py                               # 块 B：快照守卫 / 视图缺失阻断 / 重试实时态 / 复制与序列化收敛
web/api/routers/scenarios.py                                  # 维护建议 5：克隆改用共用复制函数
web/api/routers/optimize.py                                   # 维护建议 5：采纳改用共用复制函数
engine/solvers/metrics.py                                     # 块 C：换算冲突 candidates
profiles/schemas/bundles/calculation_receipt.schema.json      # 块 C：candidates 可选字段
engine/solvers/evaluator.py                                   # 块 C：热力差值门控 + RANKING_RULE
engine/exporters/report_exporter.py                           # 块 D：主表门控 / 四态标题 / 诊断区 / 热力与脚注 / 审计 candidates
engine/exporters/dxf_exporter.py                              # 块 D：冲突与缺参分组独立渲染 + 审计机器值
tests/test_7a1_rework6.py                                     # 新增（13 项永久回归）
docs/stage7a-metric-consistency-and-blank-case-modeling-design.md  # v0.2.1
docs/evidence/stage7a1-verification.md                        # 本节
```

留档（不在仓库内）：`review6/evidence/`（第六次复审证据包）、`review6/candidate-pre/`（返修前快照）、`review6/candidate-post/`（返修后副本）、`review6/pre-*.log`、`review6/post-*.log`、`review6/post-local-pytest-full.log`、`review6/post-ruff.log`、`review6/post-web-build.log`、`review6/post-web-vitest.log`、`review6/post-verify-static.log`。

### 19.11 仍未完成 / 待复审

- 全部改动**未 commit、未 push**，按约定停在第六次独立复审前；7A-2、7A-3 未启动。
- 复审方建议「同步本机候选至云端新的隔离目录」（保留云端第二轮原件、按相同 `HEAD` + 逐文件 SHA-256 + 新增文件清单校验、排除个人资料 / 凭据 / 许可证 / 运行库 / 私有工作区、云端无许可项目单列，最终验收用有许可本机）：本轮**未执行任何传输**，是否回传云端**待用户确认**。
- 第三轮遗留：规格 7「完全相同的原始字节重复上传时幂等落到同一编号」是否写入正式口径文档**待用户确认**（本轮 v0.2.1 写入的是用户已确认的普通重试幂等与主动恢复条文）。

---

## 20. 第七次独立复审返修（3 项）

### 20.1 复审结论与返修范围

复审方结论：「第六次 7A-1 复审暂不通过，建议先修复 3 项再复审」。本轮按意见逐项返修（复审方同时声明：其环境无 pytest，结论来自代码与规格静态核对，不能替代测试运行结果；`git diff --check` 通过；未修改任何文件）：

| 序号 | 复审意见 | 返修落点 |
| --- | --- | --- |
| 规范 1 | `scripts/layout_cli.py:164–165` 直接输出原始 metrics 的 PR / FT / SU 距离与 PR 通道效率，未检查 `metricSummary.metricAvailability`，可能把部分结果呈现为误导性的完整指标 | `cmd_calculate` 三条距离行按 `tvdActualPr` / `tvdActualFt` / `tvdActualSu` 可用性门控：正文只打印「不可用（原因）」，部分结果移入明确标注的「部分结果诊断区（仅含可达 / 已折算流线，不得用于排名、节约或回收期）」 |
| 规格 1 | `engine/solvers/metric_policy.py:1441–1446` 只要发现任意跨周期换算错误即判不具备排名资格，无关 PR 换算错误会阻断 FT 排名（与 v0.2.1 §2.1 / §2.5 / AC-11 不一致） | 换算错误门禁改为**按生效排名指标所依赖的类别**判断；补「FT 可用、PR 换算异常」对照测试；设计文档 §2.5 工程门禁由全局 `hasPeriodConversionError == False` 改为依赖型表述 |
| 规格 2 | `engine/solvers/period_switch.py:42–60` 提取数值未读可用性，约第 272 行仅凭数值差异与换算错误判 `equivalent`，可能把相同的可达子集部分结果判成 `equivalent=True` | 年度视图保留各指标可用性；相关物流或经济指标不完整时不得给出等效结论；补断路场景测试 |

### 20.2 根因与实现要点

1. **换算错误按指标分组归属**（`engine/solvers/metrics.py`）：`PeriodConversionError` 新增 `flow_type` 字段（唯一构造处写入出错流线类型），`to_dict()` 透出 `flowCategory`（PR / FT / SU）；`flow_category()` 改为复用模块级 `FLOW_CATEGORY_BY_TYPE`。`profiles/schemas/bundles/calculation_receipt.schema.json` 的 `$defs.PeriodConversionError` 追加**可选** `flowCategory`（历史回执不含该键仍合法）。
2. **可用性作用域化**（`engine/solvers/evaluator.py`）：新增 `_conversion_error_category` / `_conversion_errors_for` / `_active_categories`；`_aggregate_status` 只统计**当前有效物理来源**内的换算错误（范围外异常不再使本口径工时 / 台数 / 年运行成本不可用）；`_build_metric_summary` 的 `_category_entry` 由「全局 `affected_by_conversion`」改为「按 `conversion_categories` 判定」，物理聚合原因改用范围内冲突标记，范围外异常追加说明性 note。`hasPeriodConversionError` / `periodConversionErrors` 仍为**全量**（审计口径不变）。
3. **排名资格依赖型门禁**（`engine/solvers/metric_policy.py`）：新增 `UNKNOWN_CONVERSION_CATEGORY` 与 `conversion_error_scopes(errors, *, has_error)`；资格门禁在 `active_metric_key` 存在时只统计 `flowCategory` 属于 `METRIC_DEPENDENT_CATEGORIES[active_metric_key]` 的错误，指标未定（`None`）时仍按全量阻断；**归属未知（只有布尔标记或条目缺 `flowCategory`）保守视为影响全部类别**，不得放宽既有阻断。
4. **切周期预检**（`engine/solvers/period_switch.py`）：`_annual_view` 追加 `metricAvailability` 与 `physicalAggregateStatus`；新增 `EQUIVALENCE_METRIC_KEYS` / `METRIC_KEY_CATEGORY` / `_incomplete_metrics(availability, active_categories)`（`sourcePresent=False` 或分组不在当前有效物理来源内的指标跳过，避免误阻断）；换算错误按 `activePhysicalFlowTypes` 区分范围内外；`equivalent = not differences and not in_scope_errors and not incomplete_metrics and not no_valid_data`，并新增 `equivalenceStatus`（`equivalent` / `not_equivalent` / `undetermined`）、`incompleteMetrics`、`inScopeConversionErrors`。**`differences` 比较口径未改动**（既有永久测试依赖，含仅 PR 口径下保留 FT 原值时的年度影响列示）。
5. **CLI**（`scripts/layout_cli.py`）：见 §20.1；FT 与 SU 由合并行拆为两行以便各自门控，可用时数值与单位与原输出一致。

> 边界说明：`evaluate_scenario(require_complete_conversion=True)` 仍是**整案**显式门禁（需要完整物理口径的动作在计算前阻断），本轮未改其语义；设计文档 §2.3 已写明。

### 20.3 永久回归（新增 `tests/test_7a1_rework7.py`，12 项）

| 分组 | 用例 | 断言要点 |
| --- | --- | --- |
| 规范 1 | `test_rework7_cli_gates_partial_results_into_diagnostic_area` | 断路 / 换算不完整时正文只出「不可用」，PR 部分结果仅出现在诊断区标题之后的 `[诊断] PR：` 行 |
| 规范 1 | `test_rework7_cli_prints_complete_metrics_when_available` | 数据完整时仍按完整指标打印，且无 PR 诊断行 |
| 规格 1 | `test_rework7_conversion_error_records_flow_category` | 回执换算错误带 `flowCategory == "PR"` |
| 规格 1 | `test_rework7_ft_ranking_survives_out_of_scope_pr_conversion_error` | FT 可用、PR 换算异常：`activeMetricKey=="tvdActualFt"`、`ineligibleReasons==[]`、推荐 `s02_improved` |
| 规格 1 | `test_rework7_pr_ranking_still_blocked_by_own_conversion_error` | 同一案例按 PR 排名仍被阻断（含「跨周期换算缺失」原因）、无推荐 |
| 规格 1 | `test_rework7_out_of_scope_conversion_error_keeps_economics_available` | 范围外换算异常下 `physicalAggregateStatus=="ok"`、工时 / 台数 / 年成本均可用、附范围外说明 note |
| 规格 1 | `test_rework7_conversion_error_scopes_are_conservative` | `conversion_error_scopes` 的空 / 布尔 / 缺 `flowCategory` / 冲突四态 |
| 规格 1 | `test_rework7_legacy_receipt_without_flow_category_still_blocks` | 剥离 `flowCategory` 的历史回执照旧阻断（保守不放松） |
| 规格 2 | `test_rework7_period_switch_refuses_equivalence_on_partial_results` | 断路场景 `equivalent is False`、`equivalenceStatus=="undetermined"`、`incompleteMetrics` 含 `tvdActualPr` |
| 规格 2 | `test_rework7_period_switch_annual_view_keeps_availability` | 年度视图 `before` / `after` 均保留 `metricAvailability`（`available` / `dataComplete` 为假） |
| 规格 2 | `test_rework7_period_switch_keeps_equivalence_for_complete_case` | 完整数据仍 `equivalent is True` / `equivalent` / `incompleteMetrics==[]` / `differences==[]` |
| 规格 2 | `test_rework7_period_switch_ignores_out_of_scope_conversion_error` | 仅 FT 口径下范围外 PR 换算异常不进入 `inScopeConversionErrors`、不进不完整清单、不出换算阻断原因 |

### 20.4 本机复验结果

| 项目 | 命令 | 本机结果 |
| --- | --- | --- |
| 本轮永久回归 | `python -m pytest tests/test_7a1_rework7.py -o addopts="" -q -rs` | **12 passed / 0 failed** |
| 全量 pytest（含 Gurobi 12.0.0，**不排除**许可用例） | `python -m pytest -o addopts="" -q -rs` | **592 passed / 1 skipped / 0 failed**（= 上一轮 580 + 本轮新增 12） |
| 唯一 skip | `tests/test_reproducibility_7a1.py:1009` | 同 §15.8：只覆盖「无许可时显式报错」分支，本机许可可用故如实 skip |
| ruff（全仓） | `python -m ruff check .` | **2 条 `I001` 基线**（`integrations/cdm_uns/bundle_importer.py`、`tests/test_bl006_cdm_uns_integration.py`），**无新增** |
| 前端构建 | `cd web/ui && npm run build` | 成功（`index-C4Rsj_SW.js` 814.66 kB，与上一轮逐位同名，本轮零前端改动） |
| 前端单测 | `cd web/ui && npm test -- --run` | 10 文件 / **286 passed** |
| Schema | `verify_static.py` | **19 份，0 错误** |
| 接口组合 | `web.api.main:app` 方法 + 路径 vs 复审 `routes.txt` | **52 / 52**，missing 0、extra 0 |
| 冻结资产 | `cases/benchmarks/bm_mfg_wh_01` 13 文件 sha256 vs `HEAD` | **13 / 13 一致，0 修改** |

行为级对照（临时探针 `review7/probe_rework7.py`，不入库）：FT 可用 + PR 换算异常时 `tvdActualFt` / `annualOpex` 可用且按 FT 排名可推荐；同一案例按 PR 排名仍被阻断；断路场景切周期预检 `equivalent=False` / `undetermined`；完整场景仍 `equivalent=True`。

### 20.5 本轮改动文件（全部未提交）

```
engine/solvers/metrics.py                                     # 换算错误 flow_type / to_dict 透出 flowCategory / FLOW_CATEGORY_BY_TYPE
profiles/schemas/bundles/calculation_receipt.schema.json      # PeriodConversionError 可选 flowCategory
engine/solvers/evaluator.py                                   # 换算错误按指标分组归属 + 聚合状态与可用性作用域化
engine/solvers/metric_policy.py                               # 排名资格换算门禁按依赖范围判断（保守处理归属未知）
engine/solvers/period_switch.py                               # 年度视图保留可用性 + 不完整不得判等效 + 三态状态
scripts/layout_cli.py                                         # 距离行按可用性门控 + 部分结果诊断区
tests/test_7a1_rework7.py                                     # 新增（12 项永久回归）
docs/stage7a-metric-consistency-and-blank-case-modeling-design.md  # v0.2.2（§0.2 / §2.1 / §2.3 / §2.4 / §2.5 / §6 AC-11）
docs/evidence/stage7a1-verification.md                        # 本节
```

留档（不在仓库内）：`review7/probe_rework7.py`、`review7/cli-case/`、`review7/cli-out/`、`review7/post-local-pytest-full.log`、`review7/post-ruff.log`、`review7/post-verify-static.log`、`review7/post-web-build.log`、`review7/post-web-vitest.log`。

### 20.6 仍未完成 / 待复审

- 全部改动**未 commit、未 push**，按约定停在第七次独立复审前；7A-2、7A-3 未启动。
- 复审方本轮未独立复跑测试（其环境无 pytest）；本节结果均为**本机**实测，返修前 / 后行为对照由 `tests/test_7a1_rework7.py` 与探针脚本承担。
- 复审方建议「同步本机候选至云端新的隔离目录」仍未执行，是否回传云端**待用户确认**。
- 第三轮遗留：规格 7「完全相同的原始字节重复上传时幂等落到同一编号」是否写入正式口径文档**待用户确认**。

---

## 21. 针对第七轮返修的独立复审返修（3 项 + 1 项文档澄清）

### 21.1 复审范围与结论

复审结论：**暂不通过，建议修复 3 项后再复审**；复审方核对时工作树未修改、未暂存、未提交，`git diff --check` 通过，`HEAD` 仍为 `6e9eae3`。复审方环境没有项目 Python 解释器 / 虚拟环境，**未重跑** pytest / ruff / 前端测试，§20 的 592 passed / 1 skipped 等属开发方报告、不算独立复验。规范轴：CLI 可用性门控与部分结果诊断区方向符合 v0.2.2，未发现独立的仓库编码规范违规。

| 编号 | 复审意见 | 本轮处置 | 落点 |
| --- | --- | --- | --- |
| 规格 1 | 未知的 `flowCategory` 没有按保守规则处理：`conversion_error_scopes` 只把缺失 / 空类别映射为「未知」，像 `"XYZ"` 这样的非空未知值被当成普通类别、可能不阻断任何排名指标；`period_switch` 也把它排除在范围内换算错误之外 | 已修复 | `engine/solvers/metric_policy.py`、`engine/solvers/period_switch.py`、`tests/test_7a1_rework8.py` |
| 规格 2 | 不完整数据与差异同时存在时等效状态误报为确定不等效：当前先看 `differences` 与显式日历参数，只要其中一项存在即返回 `not_equivalent`，即使 `incompleteMetrics` / 范围内换算错误 / 无有效数据表明结论无法确定（v0.2.2 §2.4 要求 `undetermined`） | 已修复 | `engine/solvers/period_switch.py`、`tests/test_7a1_rework8.py` |
| 规格 3 | API 接受非有限目标权重（两个请求模型只拒绝负数，未拒绝 NaN / 无穷；超大指数输入可能解析为 `Infinity`，`json.dumps` 默认序列化会产生非标准 `Infinity`，影响 Schema 合法性与配置摘要稳定性） | 已修复 | `web/api/schemas.py`、`engine/solvers/metric_policy.py`、`tests/test_7a1_rework8.py` |
| 文档澄清 | 优化器调用的 `assert_complete_period_conversion()` 检查全部 PR/FT 换算错误，需明确「寻优时整案门禁」是否**有意**覆盖当前目标未依赖的来源 | 已澄清（有意覆盖，与排名按依赖范围判断是两条不同规则） | 设计文档 §0.3 第 4 行、§2.5 工程视角第 5 条 |

### 21.2 根因与实现要点

1. **未知 / 非法归属一律保守化**（`engine/solvers/metric_policy.py` + `engine/solvers/period_switch.py`）：
   - 新增 `KNOWN_CONVERSION_CATEGORIES = ("PR", "FT", "SU")` 与 `normalize_conversion_category(raw)`：只有归一（去空白 + 大写）后属于这三类的取值才算已知归属；缺失、空白、**任何不属于这三类的取值**（如 `"XYZ"`、非字符串）一律返回 `UNKNOWN_CONVERSION_CATEGORY`（`*`）。
   - `conversion_error_scopes()` 改为按上述归一函数取值；条目存在但结构异常（全部非 `Mapping`）时同样按未知保守处理，不再静默放行。资格门禁对 `*` 仍为「阻断全部指标」，既有保守语义不变。
   - `period_switch` 的范围内换算错误筛选改用同一归一函数：非法 / 未知归属一律计入范围内阻断项（`_in_scope`），已知且在范围外的类别仍不连坐。
   - 回执 Schema **未**追加 `flowCategory` 枚举：引擎对未知 `flow_type` 会输出空字符串归属，枚举会拒绝合法审计输出；保守处理由代码承担（复审方亦明确枚举不能替代对历史 / 异常输入的保守处理）。
2. **完整性门禁前置**（`engine/solvers/period_switch.py`）：`equivalenceStatus` 判定顺序改为「等效 → **完整性门禁（不完整指标 / 范围内换算错误 / 无有效数据 → `undetermined`）** → 年度差异或显式日历变更（→ `not_equivalent`）→ `undetermined`」。`equivalent` 与 `differences` 比较口径未改动，既有永久测试不受影响。
3. **非有限数拦截**（`web/api/schemas.py` + `engine/solvers/metric_policy.py`）：
   - 请求层：新增模块级 `_assert_finite_numbers()`（递归校验数值叶子，含超大整数溢出保护）；`OptimizeRequest` / `ParetoOptimizeRequest` 的 `objectiveWeights`、`relocationCostByRole` 增加有限数校验，`solverOptOverride` 新增字段校验（防止绕过权重校验的后门），`maxRelocationBudget` / `budgetLevels` 改为 `allow_inf_nan=False`；非数值叶子（字符串 / 布尔 / `null`）不受影响，既有负数拦截不回归。
   - 共享入口：`metric_policy._weights()`（权重解析唯一入口）对非有限数值**抛错而非静默丢弃**，新增错误码 `CODE_NON_FINITE_CONFIG_VALUE = "NON_FINITE_CONFIG_VALUE"`（接口层统一 422）；`compute_effective_config_sha256()` 改为 `json.dumps(..., allow_nan=False)`，非有限值一律阻断，不得产出非标准 `Infinity` / `NaN`。
4. **文档澄清**：设计文档升 **v0.2.3**，新增 §0.3 订正摘要（4 行）、§2.3「归属未知一律保守」、§2.4「`equivalenceStatus` 判定顺序」、§2.5 工程视角第 4 条「目标权重与生效配置的有限数门禁」与第 5 条「『寻优时整案门禁』的有意范围」，并同步 `AC-10` / `AC-11` / `AC-12`。

### 21.3 永久回归（新增 `tests/test_7a1_rework8.py`，14 项）

| 分组 | 用例 | 断言要点 |
| --- | --- | --- |
| 规格 1 | `test_rework8_illegal_flow_category_normalizes_to_unknown` | `"XYZ"` / 空白 / `None` / 非字符串 / 非字典条目一律归为未知；`" pr "` / `"ft"` / `"SU"` 冲突仍按已知归属；空列表与 `None` 仍为空 |
| 规格 1 | `test_rework8_illegal_flow_category_blocks_ranking_conservatively` | 非法类别回执按 `tvdActualFt` 排名仍被阻断（含「跨周期换算缺失」）、无推荐 |
| 规格 1 | `test_rework8_known_out_of_scope_category_still_does_not_block` | 对照：已知且范围外的 `PR` 归属仍不连坐（`isEligibleForRanking is True`、`ineligibleReasons == []`） |
| 规格 1 | `test_rework8_period_switch_treats_illegal_category_as_in_scope` | 切周期预检把非法类别计入 `inScopeConversionErrors`，`equivalent is False` / `undetermined` |
| 规格 1 | `test_rework8_period_switch_known_out_of_scope_category_not_in_scope` | 对照：范围外已知类别不进阻断项，完整数据仍 `equivalent` |
| 规格 2 | `test_rework8_incomplete_with_differences_is_undetermined` | 不完整指标 + 年度差异并存 → `undetermined`（不得 `not_equivalent`） |
| 规格 2 | `test_rework8_incomplete_with_explicit_calendar_is_undetermined` | 真实断路案例 + 显式周期工时 → `undetermined`，且 `differences` / 不完整清单 / 显式工时原因同时存在 |
| 规格 2 | `test_rework8_complete_with_differences_is_not_equivalent` | 对照：数据完整 + 年度差异 → 仍 `not_equivalent`（不被新门禁误伤） |
| 规格 3 | `test_rework8_api_rejects_non_finite_objective_weights` | 两个请求模型拒绝 `NaN` / `±Infinity` 与 `1e999`（JSON 解析为 `Infinity`）；负数拦截不回归 |
| 规格 3 | `test_rework8_api_rejects_non_finite_in_solver_opt_override` | `solverOptOverride` 内非有限数值叶子（含嵌套列表）被拒；非数值叶子不受影响 |
| 规格 3 | `test_rework8_api_rejects_non_finite_budget_and_relocation_fields` | `maxRelocationBudget` / `budgetLevels` / `relocationCostByRole` 的非有限值被拒 |
| 规格 3 | `test_rework8_api_accepts_finite_values` | 有限数值仍正常通过（不得过度拦截） |
| 规格 3 | `test_rework8_shared_weight_parsing_rejects_non_finite` | `resolve_effective_objective` / `build_effective_config_snapshot` 抛 `NON_FINITE_CONFIG_VALUE`；有限权重与非数值键行为不变 |
| 规格 3 | `test_rework8_config_digest_rejects_non_finite_snapshot` | 摘要入口对非有限快照抛 `NON_FINITE_CONFIG_VALUE`；正常快照摘要稳定（64 位十六进制） |

### 21.4 本机复验结果

| 项目 | 命令 | 本机结果 |
| --- | --- | --- |
| 本轮永久回归 | `python -m pytest tests/test_7a1_rework8.py -o addopts="" -q -rs` | **14 passed / 0 failed** |
| 上一轮永久回归（未改动） | `python -m pytest tests/test_7a1_rework7.py -o addopts="" -q -rs` | **12 passed / 0 failed** |
| 全量 pytest（含 Gurobi 12.0.0，**不排除**许可用例） | `python -m pytest -o addopts="" -q -rs` | **606 passed / 1 skipped / 0 failed**（= 上一轮 592 + 本轮新增 14） |
| 唯一 skip | `tests/test_reproducibility_7a1.py:1009` | 同 §15.8：只覆盖「无许可时显式报错」分支，本机许可可用故如实 skip |
| ruff（全仓） | `python -m ruff check .` | **2 条 `I001` 基线**（`integrations/cdm_uns/bundle_importer.py`、`tests/test_bl006_cdm_uns_integration.py`），**无新增**（本轮新增 / 改动文件 0 告警） |
| 前端构建 | `cd web/ui && npm run build` | 成功（`index-C4Rsj_SW.js` 814.66 kB，与上一轮逐位同名，本轮零前端改动） |
| 前端单测 | `cd web/ui && npm test -- --run` | 10 文件 / **286 passed** |
| Schema | `verify_static.py` | **19 份，0 错误** |
| 接口组合 | `web.api.main:app` 方法 + 路径 vs 复审 `routes.txt` | **52 / 52**，missing 0、extra 0 |
| 冻结资产 | `cases/benchmarks/bm_mfg_wh_01` 13 文件 sha256 vs `HEAD` | **13 / 13 一致，0 修改** |
| 工作树 | `git status --porcelain` / `git diff --check` | **65 条**（上一轮 64 + `tests/test_7a1_rework8.py`）；`diff --check` exit 0；`HEAD` 仍为 `6e9eae3` |

行为级对照（临时探针 `review8/probe_period_switch.py`，不入库）：真实断路案例 + 显式周期工时下 `equivalent=False` / `equivalenceStatus="undetermined"`，且 `incompleteMetrics`（`annualOpex`、`handlingHoursByEquipment`、`requiredFleetByEquipment`、`tvdActualPr`）与 `differences`（PR 年度搬运量、年度经济指标）并存——即复审意见指出的「不完整 + 差异」场景，现返回 `undetermined` 而非 `not_equivalent`。

### 21.5 本轮改动文件（全部未提交）

```
engine/solvers/metric_policy.py     # KNOWN_CONVERSION_CATEGORIES / normalize_conversion_category / 保守 scopes；_weights 拒绝非有限；摘要 allow_nan=False；新错误码 NON_FINITE_CONFIG_VALUE
engine/solvers/period_switch.py     # 范围内换算错误按归一函数保守筛选；equivalenceStatus 完整性门禁前置
web/api/schemas.py                  # _assert_finite_numbers；两个请求模型的权重 / 搬迁费 / 预算 / solverOptOverride 有限数校验
tests/test_7a1_rework8.py           # 新增（14 项永久回归）
docs/stage7a-metric-consistency-and-blank-case-modeling-design.md  # v0.2.3（§0.3 / §2.3 / §2.4 / §2.5 / AC-10 / AC-11 / AC-12）
docs/evidence/stage7a1-verification.md                             # 本节
```

留档（不在仓库内）：`review8/probe_env.py`、`review8/probe_period_switch.py`、`review8/post-local-pytest-full.log`、`review8/post-ruff.log`、`review8/post-verify-static.log`、`review8/post-web-build.log`、`review8/post-web-vitest.log`。

### 21.6 仍未完成 / 待复审

- 全部改动**未 commit、未 push**，按约定停在独立复审前；7A-2、7A-3 未启动。
- 复审方本轮未独立复跑测试（其环境无 pytest）；本节结果均为**本机**实测。
- 边界说明：其余带 `solverOptOverride` 的请求模型（`HexalyExportRequest` / `SensitivityRequest` 等）本轮**未**加请求级有限数校验（不在本轮复审范围）；共享摘要入口 `allow_nan=False` 与权重解析入口已兜底阻断，不会产出非标准 `Infinity` 快照。
- 回执 Schema 未追加 `flowCategory` 枚举（理由见 §21.2 第 1 条）；保守处理由代码承担。
- 复审方建议「同步本机候选至云端新的隔离目录」仍未执行，是否回传云端**待用户确认**。
- 第三轮遗留：规格 7「完全相同的原始字节重复上传时幂等落到同一编号」是否写入正式口径文档**待用户确认**。

## 22. 针对第八次独立复审的返修（2 项 P2 边界）

### 22.1 复审范围与结论

| 项 | 复审意见 | 本轮处置 |
| --- | --- | --- |
| 规格 1 | 共享权重解析（`metric_policy.py`）对整数直接 `float(value)`，传入 `10**10000` 抛**裸** `OverflowError`，未按约定映射为 `NON_FINITE_CONFIG_VALUE` | **已修复**（并对同类未加固点 `_as_number` 一并加固） |
| 规格 2 | 周期预检的 `_as_float`（`period_switch.py`）未捕获 `OverflowError`，异常数值进入预检会直接中断流程 | **已修复**（按该函数容错契约返回 `None`） |
| 规范轴 | 三项主修复与文档澄清静态核对通过；未发现独立仓库编码规范违规 | 无新增违规 |

### 22.2 根因与实现要点

1. **共享权重解析入口（`engine/solvers/metric_policy.py`）**：`_weights()` 的 `float(value)` 未捕获溢出，超大整数抛出的裸 `OverflowError` 会逃逸出共享入口（接口层只映射 `MetricPolicyError`，裸异常无法转标准信封）。现捕获 `OverflowError` 并 `raise MetricPolicyError(CODE_NON_FINITE_CONFIG_VALUE, ..., details={"weightKey": ..., "reason": "overflow"}) from exc`；错误消息**不**回填超大整数原文（避免超长响应体）。公开入口 `resolve_effective_objective()` / `build_effective_config_snapshot()` 同源受益，`NaN` / `±Infinity` 与非数值键的既有口径不变。
   - **同类加固**：`_as_number()` 的 `float(value)` 同样未捕获溢出，按其既有容错契约返回 `None`（快照构造不得被裸 `OverflowError` 中断）。
2. **切周期预检（`engine/solvers/period_switch.py`）**：`_as_float()` 的 `except (TypeError, ValueError)` 增补 `OverflowError`，超大整数与非数值同样返回 `None`，异常数值不再中断预检流程。
3. 未改动：`equivalent` / `differences` 判定口径、既有断言、冻结资产、REST 路由（仍 51 业务接口 / 含 `/api/health` 共 52）。

### 22.3 永久回归（新增 `tests/test_7a1_rework9.py`，6 项）

| # | 用例 | 断言要点 |
| :---: | :--- | :--- |
| 1 | `test_rework9_shared_weights_maps_overflow_to_policy_error` | `_weights({"tvdActual": 10**10000})` 抛 `NON_FINITE_CONFIG_VALUE`（`details.weightKey` / `reason="overflow"`），且错误消息长度受控 |
| 2 | `test_rework9_public_weight_entries_map_overflow_to_policy_error` | `resolve_effective_objective()` 与 `build_effective_config_snapshot()` 同样映射为受控策略错误 |
| 3 | `test_rework9_weights_finite_and_non_numeric_behaviour_unchanged` | 有限权重正常解析、非数值键仍忽略、`NaN` / `±Infinity` 拦截不回归 |
| 4 | `test_rework9_as_number_returns_none_on_overflow` | `_as_number(10**10000) is None`；既有返回值口径不变 |
| 5 | `test_rework9_period_switch_as_float_tolerates_overflow` | `ps._as_float(10**10000) is None`；`None` / `bool` / 非数值 / 正常数值口径不变 |
| 6 | `test_rework9_preview_not_interrupted_by_huge_int_values` | 回执 `annualOpex` 与快照 `periodsPerYear` 为超大整数时预检正常返回报告（`equivalenceStatus` 取值合法） |

### 22.4 本机复验结果

| 项 | 命令 / 口径 | 结果 |
| --- | --- | --- |
| 本轮 + 上两轮回归 | `pytest tests/test_7a1_rework9.py tests/test_7a1_rework8.py tests/test_7a1_rework7.py -o addopts="" -q -rs` | **32 passed**（rework9 6 + rework8 14 + rework7 12） |
| 全量后端 | `pytest -o addopts="" -q -rs` | **612 passed / 1 skipped / 0 failed**（上一轮 606 + 本轮 6；唯一 skip 仍为 `tests/test_reproducibility_7a1.py:1009`） |
| ruff | `ruff check <repo>` | **2 条 `I001` 基线**（`integrations/cdm_uns/bundle_importer.py:12`、`tests/test_bl006_cdm_uns_integration.py:3`），**无新增** |
| 静态核对 | `verify_static.py <repo> <routes.txt>` | SCHEMA files=19 errors=0；FROZEN files=13 mismatch=0；ROUTES current=52 expected=52（missing / extra 均空） |
| 工作树 | `git status --porcelain` / `git diff --check` / `HEAD` | **67 条**（上轮记录 65 + 本轮新增 `tests/test_7a1_rework9.py` + 会话期间出现的未跟踪目录 `visTABLE/`——第三方软件安装目录，**非本轮改动、未触碰**）；`diff --check` exit 0；`HEAD` 仍为 `6e9eae3` |
| 前端 | 本轮**未改动**前端 | 未重跑 `npm run build` / vitest（上一轮结果仍有效：build 产物同名 `index-C4Rsj_SW.js`、vitest 286 passed） |

行为级对照（临时探针 `review9/probe_overflow.py`、`review9/probe_param.py`，不入库）：`_weights` / `resolve_effective_objective` / `build_effective_config_snapshot` 对 `10**10000` 一律抛 `NON_FINITE_CONFIG_VALUE`；`_as_number` / `ps._as_float` 返回 `None`；预检在 `annualOpex`、`periodsPerYear`（快照与案例元数据）为超大整数时正常返回报告。

### 22.5 本轮改动文件（全部未提交）

```
engine/solvers/metric_policy.py     # _weights 捕获 OverflowError → NON_FINITE_CONFIG_VALUE；_as_number 溢出返回 None
engine/solvers/period_switch.py     # _as_float 捕获 OverflowError → None
tests/test_7a1_rework9.py           # 新增（6 项永久回归）
docs/stage7a-metric-consistency-and-blank-case-modeling-design.md  # v0.2.4（§0.4 / §2.4 / §2.5 / AC-10 / AC-12）
docs/evidence/stage7a1-verification.md                             # 本节
```

留档（不在仓库内）：`review9/probe_overflow.py`、`review9/probe_param.py`、`review9/post-local-pytest-full.log`、`review9/post-ruff.log`、`review9/post-verify-static.log`。

### 22.6 已知残留 / 待复审

- **本轮复审范围之外、仍未加固的数值转换入口**（探针确认对超大整数仍抛裸 `OverflowError`，本轮按「改动最小、不擅自变更口径」**未改动**）：
  - `period_switch._annual_view`：`handlingHoursByEquipment` 工时字典的直接 `float()`（当前 L120 年度工时、L129 周期工时字典）；
  - `period_switch.preview_period_switch`：显式 `period_work_hours` / `periods_per_year` 参数的 `float()`（当前 L244 / L255），以及 `calendar["factor"]`（L218）；
  - `metric_policy.resolve_period_conversion`：换算参数（如 `daysPerWeek`）的 `float(value)`（L302）。
  - 处置建议：工时字典按 `_as_float` 容错契约返回 `None`（`_close` 已把 `None` 视为不可比）；显式日历参数与换算参数建议抛受控 `MetricPolicyError`（`NON_FINITE_CONFIG_VALUE`）而非静默 `None`，以免「用户显式指定」被降级为「未登记」。**是否纳入下一轮待复审确认。**
- 全部改动**未 commit、未 push**，按约定停在独立复审前；7A-2、7A-3 未启动。
- 复审方本轮未独立复跑测试（其环境无 pytest）；本节结果均为**本机**实测。
- 前端本轮未改动，未重跑 build / vitest。
- 工作树中的未跟踪目录 `visTABLE/` 为会话期间出现的第三方软件安装目录，**不属于本轮改动**，未读取、未移动、未删除；是否保留或迁出由用户决定。
- 复审方建议「同步本机候选至云端新的隔离目录」仍未执行；规格 7 幂等编号口径仍**待用户确认**。

---

## 23. 针对第九次独立复审的返修（统一数值契约 + 残留入口收口）

### 23.1 复审范围与结论

第九次复审确认上一轮两项 P2（`_weights` 溢出映射、`_as_number` / `_as_float` 溢出容错）**已核对通过**，但要求把 §22.6 披露的残留数值入口**纳入本轮修复并分别补永久测试**，且不得静默降级。

| 项 | 复审意见 | 本轮处置 |
| --- | --- | --- |
| 规格 1 | `period_switch._annual_view`（L120）对 `handlingHoursByEquipment` 直接 `float()`，超大整数仍抛裸 `OverflowError`；本轮预检测试未覆盖工时字典 | **已修复**：工时字典逐值经容错转换（超大整数 / 非数值 → `None`），年度距离与年度工时乘积经有限数守卫；新增工时字典永久回归 |
| 规格 2 | `metric_policy.normalize_period_conversion`（L302）直接转换换算参数；超大整数可从案例 `periodConversion` 进入真实评估路径并绕过只捕获 `MetricPolicyError` 的换算错误处理 | **已修复**：存在但非有限的换算参数一律抛受控 `NON_FINITE_CONFIG_VALUE`（附 `paramKey` / `reason`），不再静默丢弃、不再抛裸 `OverflowError`；`resolve_period_conversion` 的倍率连乘溢出与案例年度周期数同纳入；新增真实评估路径永久回归 |
| 规格 3 | `period_switch`（L218 / L244 / L255）对日历倍率、显式周期工时与年度周期数仍有直接转换：裸溢出，且 `Infinity` 可能进入预检结果 | **已修复**：显式参数 / 日历倍率 / 其派生目标值 / FT 趟次折算统一走 `_require_finite`（受控 `NON_FINITE_CONFIG_VALUE`），数据派生量走 `_finite_or_none`（非有限 → `None`），报告不再含 `Infinity` / `NaN` |
| 建议 | 工时字典按容错约定返回 `None`；显式用户参数与周期换算配置返回受控策略错误，避免静默降级 | **已采纳**并写入设计文档 v0.2.5（§0.5 / §2.4 / §2.5 / `AC-10` / `AC-12`） |

### 23.2 统一数值契约与实现要点

1. **数据值容错契约（预检读取的回执 / 派生量）**：`period_switch._as_float`（捕 `TypeError` / `ValueError` / `OverflowError` → `None`）之上新增 `_finite_or_none`（`None` / `NaN` / `±Infinity` → `None`），用于 `handlingHoursByEquipment` 逐值、年度距离、年度工时乘积与 `_annual_trips` 乘积——**异常数值不中断预检，报告内不出现非有限数**。
2. **配置值契约（显式用户参数 / 周期换算配置）**：`period_switch._require_finite(value, *, label)` 统一拦截：布尔 → `reason="bool"`；`OverflowError` → `reason="overflow"`；`TypeError` / `ValueError` → `reason="not_a_number"`；`NaN` / `±Infinity` → `reason="non_finite"`；一律抛 `metric_policy.MetricPolicyError(CODE_NON_FINITE_CONFIG_VALUE)`（附 `details.label`）。覆盖：工作日历倍率、显式 `period_work_hours` / `periods_per_year`、按倍率派生的 `to_hours` / `to_ppy`、FT 趟次折算 `flow["tripCountPerPeriod"]`。
3. **周期换算配置（`metric_policy`）**：`normalize_period_conversion` 对**存在但非有限**的换算参数抛受控错误（`details={"paramKey", "reason": "overflow"|"non_finite"}`）；**既有口径不变**——非数值 / 布尔 / 非正数仍被丢弃（后续按缺参处理），不改变既有断言。`resolve_period_conversion`：候选路径倍率连乘非有限 → `reason="factor_overflow"`（附 `fromPeriod` / `toPeriod` / `path`）；案例年度周期数溢出 / 非有限 → `reason="overflow"` / `"non_finite"`。
4. 未改动：`equivalent` / `differences` / `equivalenceStatus` 判定口径、既有断言、冻结资产、REST 路由（仍 51 业务接口 / 含 `/api/health` 共 52）；`preview_period_switch` 仍为纯引擎入口（无 REST 路由，`#60` 预检确认流留在 7A-2）。

### 23.3 永久回归（新增 `tests/test_7a1_rework10.py`，10 项）

| # | 用例 | 断言要点 |
| :---: | :--- | :--- |
| 1 | `test_rework10_conversion_params_reject_non_finite` | 换算参数为超大整数 / `NaN` / `±Infinity` 时 `normalize_period_conversion` 与 `resolve_period_conversion` 均抛 `NON_FINITE_CONFIG_VALUE`（`paramKey` / `reason` 正确） |
| 2 | `test_rework10_conversion_params_keep_dropping_non_numeric_and_non_positive` | 既有口径不回归：非数值 / 布尔 / 非正数仍丢弃；`daysPerWeek=5` → `5.0`、倍率 `5.0` |
| 3 | `test_rework10_resolve_rejects_factor_overflow` | 参数各自有限但连乘溢出 → `reason="factor_overflow"`，不得把 `Infinity` 倍率交给调用方 |
| 4 | `test_rework10_resolve_rejects_non_finite_periods_per_year` | 案例年度周期数为超大整数 / `NaN` / `Infinity` → 受控错误（`paramKey="periodsPerYear"`） |
| 5 | `test_rework10_engine_evaluation_raises_controlled_error` | **真实评估路径**：案例 `periodConversion={"daysPerWeek": 10**10000}` + 前两种物料改 `per_week` 时 `evaluate_scenario` 抛受控 `MetricPolicyError`，不得抛裸 `OverflowError` |
| 6 | `test_rework10_preview_rejects_non_finite_explicit_params` | 显式 `period_work_hours` / `periods_per_year` 为超大整数 / `Infinity` / `NaN` → 受控错误且 `reason` 区分 `overflow` / `non_finite` |
| 7 | `test_rework10_preview_rejects_non_finite_conversion_params` | 预检传入的换算参数非有限 → 受控错误 |
| 8 | `test_rework10_preview_hours_dict_tolerates_huge_int` | 回执工时字典含超大整数时预检**不中断**，周期 / 年度工时均为 `{"E1": None}` |
| 9 | `test_rework10_preview_report_has_no_non_finite_numbers` | 有限但连乘越界（`1e308 × 250`）时派生量按缺失处理，递归扫描整份报告**无** `Infinity` / `NaN` |
| 10 | `test_rework10_preview_baseline_report_is_finite` | 对照：正常预检报告全部数值有限，`equivalenceStatus` 取值合法 |

### 23.4 本机复验结果

| 项 | 命令 / 口径 | 结果 |
| --- | --- | --- |
| 本轮 + 上三轮回归 | `pytest tests/test_7a1_rework10.py tests/test_7a1_rework9.py tests/test_7a1_rework8.py tests/test_7a1_rework7.py -o addopts="" -q -rs` | **42 passed**（rework10 10 + rework9 6 + rework8 14 + rework7 12） |
| 全量后端 | `pytest -o addopts="" -q -rs` | **622 passed / 1 skipped / 0 failed**（上一轮 612 + 本轮 10；唯一 skip 仍为 `tests/test_reproducibility_7a1.py:1009`） |
| ruff | `ruff check <repo>` | **2 条 `I001` 基线**（`integrations/cdm_uns/bundle_importer.py:12`、`tests/test_bl006_cdm_uns_integration.py:3`），**无新增**（新增测试文件零告警） |
| 静态核对 | `verify_static.py <repo> <routes.txt>` | SCHEMA files=19 errors=0；FROZEN files=13 mismatch=0；ROUTES current=52 expected=52（missing / extra 均空） |
| 编译复核 | `python -m py_compile`（`metric_policy.py` / `period_switch.py` / `tests/test_7a1_rework10.py`） | exit 0（最后一次 `_require_finite` 拆分 `reason="overflow"` 后复核通过） |
| 换行符 | 逐文件统计 CRLF 对 | 改动文件 `crlf_pairs=0`（保持 LF） |
| 工作树 | `git status --porcelain` / `git diff --check` / `HEAD` | **67 条**（49 条 `M` + 18 条未跟踪，含本轮新增 `tests/test_7a1_rework10.py`）；`diff --check` exit 0；`HEAD` 仍为 `6e9eae3`；**未 add / 未 commit / 未 push** |
| 前端 | 本轮**未改动**前端 | 未重跑 `npm run build` / vitest（上一轮结果仍有效：build 产物同名 `index-C4Rsj_SW.js`、vitest 286 passed） |

行为级对照（临时探针 `review10/probe_contract.py`，不入库）：`normalize_period_conversion` 对 `10**10000` → `NON_FINITE_CONFIG_VALUE`（`paramKey=daysPerWeek, reason=overflow`）、`nan` / `inf` → `reason=non_finite`、非数值 / 布尔 / 非正数 → `{}`（口径不变）、`{"daysPerWeek": 5}` → `{'daysPerWeek': 5.0}`；`resolve_period_conversion` 倍率溢出 → `reason="factor_overflow"`（`path=['per_shift->per_day','per_day->per_week']`）、`periods_per_year` 溢出 / 非有限 → 受控；预检基线 `status=equivalent`，显式参数与换算参数非有限一律受控；工时字典含超大整数时预检正常返回（`{'E1': None}`）。

**真实评估路径的实测边界（如实说明）**：案例 `periodConversion={"daysPerWeek": 10**10000}` 时，`ev.evaluate_scenario(...)` 抛受控 `MetricPolicyError`（「周期换算参数 daysPerWeek 必须为有限正数（超大整数无法折算为 float，等价于无穷大）。」）——来源是快照构造 `build_effective_config_snapshot` 内部调用 `normalize_period_conversion`，**早于** `metrics.py` 中「捕获 `MetricPolicyError` → 逐流线记录 `PeriodConversionError`」的处理。即：**整案评估被受控阻断（接口层 422），而非逐流线记录换算错误**。若期望后者属后续设计变更，本轮未改。

### 23.5 本轮改动文件（全部未提交）

```
engine/solvers/metric_policy.py     # 换算参数非有限受控报错；倍率连乘溢出与案例年度周期数纳入同一契约
engine/solvers/period_switch.py     # 新增 _finite_or_none / _require_finite；工时字典容错；显式参数 / 日历倍率 / 派生目标值 / FT 折算统一契约
tests/test_7a1_rework10.py          # 新增（10 项永久回归）
docs/stage7a-metric-consistency-and-blank-case-modeling-design.md  # v0.2.5（§0.5 / §2.4 / §2.5 / AC-10 / AC-12）
docs/evidence/stage7a1-verification.md                             # 本节
```

留档（不在仓库内）：`review10/probe_contract.py`、`review10/post-local-pytest-full.log`、`review10/post-ruff.log`、`review10/post-verify-static.log`。

### 23.6 已知残留 / 待复审

- **仍未加固的直接 `float()` 入口**（非本轮复审点名项，按「改动最小、不擅自变更口径」**未改动**）：`engine/solvers/evaluator.py` 的 `float(case_meta["periodsPerYear"])`、`engine/solvers/metrics.py` 的 `float(material.get("plannedVolumePerPeriod", 0.0))`——超大整数仍会抛裸 `OverflowError`。是否纳入下一轮待复审确认。
- 全部改动**未 commit、未 push**，按约定停在独立复审前；7A-2、7A-3 未启动。
- 复审方未独立复跑测试（其环境无项目 Python 解释器）；本节结果均为**本机**实测。
- 前端本轮未改动，未重跑 build / vitest。
- 上一轮记录中的未跟踪目录 `visTABLE/`（第三方软件安装目录）**本轮已不在工作树**；本轮未对其做任何读取、移动或删除。
- 复审方建议「同步本机候选至云端新的隔离目录」仍未执行；规格 7 幂等编号口径仍**待用户确认**。
- 待确认：真实评估路径「受控报错 vs 逐流线记录换算错误」是否为期望口径（当前实现为前者）。

---

## 24. 针对第十次独立复审的返修（非有限数据值过滤 + 案例配置校验 + 倍率下溢）

### 24.1 复审范围与结论

第十次复审确认第九轮三类残留入口的主要修复（超大整数捕获、受控错误映射、工时字典容错）已核对，但指出三处边界仍需修复并补测。

| 项 | 复审意见 | 本轮处置 |
| --- | --- | --- |
| 规格 1 | `_as_float()`（`period_switch.py` L50）捕获了转换异常，但**没有拒绝成功转换出的非有限浮点值**；回执 `annualOpex` / 距离 / 工时为 `float("inf")` 时会被保留进年度视图，与 v0.2.5「报告不含 `Infinity` / `NaN`」不符 | **已修复**：数据容错转换同时过滤 `NaN` / `±Infinity`（→ `None`）；`requiredFleetByEquipment` 台数字典纳入同一过滤；FT 趟次非有限按缺失 `None` 处理（**不伪造为 0**）；新增 `NaN` / `±Infinity` 报告级回归 |
| 规格 2 | `preview_period_switch`（L269）把案例元数据先传入容错型 `_as_float()`，超大整数降级为 `None`：换算解析看不到原配置、无法按 v0.2.5 抛 `NON_FINITE_CONFIG_VALUE`，且可能让年度量两侧都成 `None` 而被比较逻辑当成相等 | **已修复**：案例登记的 `periodsPerYear` / `periodWorkHours` 先按**配置值契约**校验（`_require_finite`，附 `label` 与 `reason`），再使用转换结果；未登记（`None`）仍按既有缺参口径；新增预检端到端回归 |
| 规格 3 | `resolve_period_conversion`（`metric_policy.py` L392）只拒绝 `NaN` / `Infinity`；多个极大但有限的正参数经反向连乘可能下溢为 `0.0` 并被当作有效候选返回 | **已修复**：新增 `_reject_degenerate_conversion_factor`——周期倍率必须为**有限正数**，溢出 `reason="factor_overflow"`、下溢为非正 `reason="factor_underflow"`（含年度周期数派生的 `per_year→per_day` 候选）；新增下溢单元与预检端到端回归 |

### 24.2 根因与实现要点

1. **数据值容错过滤非有限（`engine/solvers/period_switch.py`）**：`_as_float` 在成功 `float()` 后追加非有限判定（`NaN` / `±Infinity` → `None`）；`_annual_view` 的 `requiredFleetByEquipment` 由原样拷贝改为逐值容错转换；`_ft_trip_totals` 区分「未登记」（保持既有 `0.0`）与「已登记但无法折算 / 非有限」（`None`，**不伪造零业务量**），`_annual_trips` 同步按 `None` 处理。派生量仍由 `_finite_or_none` 兜底。
2. **案例元数据按配置值先校验**：`preview_period_switch` 在解析工作日历倍率之前，先对 `case_meta["periodsPerYear"]` / `case_meta["periodWorkHours"]` 走 `_require_finite`（label「案例登记的年度周期数」/「案例登记的周期工时」），非有限 / 超大整数 / 布尔 / 非数值一律抛受控 `MetricPolicyError(NON_FINITE_CONFIG_VALUE)`；校验后的值同时用于 `resolve_period_conversion` 与 `from` 侧报告字段，未登记仍为 `None`。
3. **倍率必须为有限正数（`engine/solvers/metric_policy.py`）**：新增 `_reject_degenerate_conversion_factor(factor, *, src, dst, path)`，候选路径与年度周期数派生候选统一调用；既有溢出消息与 `reason="factor_overflow"` 保持不变，新增非正倍率的 `reason="factor_underflow"`。
4. 未改动：`equivalent` / `differences` / `equivalenceStatus` 判定口径、`_close` 语义、既有断言、冻结资产、REST 路由（仍 51 业务接口 / 含 `/api/health` 共 52）；`preview_period_switch` 仍为纯引擎入口（无 REST 路由，`#60` 预检确认流留在 7A-2）。

### 24.3 永久回归（新增 `tests/test_7a1_rework11.py`，11 项）

| # | 用例 | 断言要点 |
| :---: | :--- | :--- |
| 1 | `test_rework11_as_float_filters_non_finite` | `_as_float` 对 `inf` / `-inf` / `nan` 返回 `None`；超大整数 / `None` / 布尔 / 非数值 / 正常数值既有口径不回归 |
| 2–4 | `test_rework11_preview_report_excludes_non_finite_receipt_values`（参数化 `inf` / `-inf` / `nan`） | 回执 `annualOpex` / 距离 / 工时 / 台数 / 快照年度周期数为非有限时：整份报告递归扫描**无**非有限数；对应字段为 `None`；`equivalenceStatus` 取值合法 |
| 5 | `test_rework11_case_meta_periods_per_year_non_finite_is_controlled` | 案例登记年度周期数为超大整数 / `inf` / `nan` → 受控 `NON_FINITE_CONFIG_VALUE`（`label="案例登记的年度周期数"`，`reason=overflow/non_finite`），**不得**降级为缺失 |
| 6 | `test_rework11_case_meta_period_work_hours_non_finite_is_controlled` | 案例登记周期工时同属配置值，非有限一律受控报错 |
| 7 | `test_rework11_case_meta_finite_values_unchanged` | 对照：有限配置仍按原值参与换算（`from` 250 / 8.0、`to` 50 / 40.0、倍率 5.0），报告全数值有限 |
| 8 | `test_rework11_resolve_rejects_factor_underflow` | `per_year→per_week`（`monthsPerYear=1e200`、`weeksPerMonth=1e200`）下溢 → 受控错误 `reason="factor_underflow"`、`path=['per_year->per_month','per_month->per_week']` |
| 9 | `test_rework11_resolve_keeps_positive_finite_factors` | 对照：正向 5.0 / 反向 0.2 / 年度周期数候选 `1/250` 不受影响 |
| 10 | `test_rework11_preview_rejects_underflow_conversion` | 预检端到端：换算参数导致倍率下溢 → 受控报错（不得把趟次折算为零） |
| 11 | `test_rework11_ft_trips_non_finite_not_faked_as_zero` | FT 趟次为 `inf` 时 `ftTrips.before/after/annualBefore/annualAfter` 均为 `None`（**不是 0.0**），报告无 Infinity |

### 24.4 本机复验结果

| 项 | 命令 / 口径 | 结果 |
| --- | --- | --- |
| 本轮 + 上四轮回归 | `pytest tests/test_7a1_rework11.py tests/test_7a1_rework10.py tests/test_7a1_rework9.py tests/test_7a1_rework8.py tests/test_7a1_rework7.py -o addopts="" -q -rs` | **53 passed**（rework11 11 + rework10 10 + rework9 6 + rework8 14 + rework7 12） |
| 全量后端 | `pytest -o addopts="" -q -rs` | **633 passed / 1 skipped / 0 failed**（上一轮 622 + 本轮 11；唯一 skip 仍为 `tests/test_reproducibility_7a1.py:1009`） |
| ruff | `ruff check <repo>` | **2 条 `I001` 基线**（`integrations/cdm_uns/bundle_importer.py:12`、`tests/test_bl006_cdm_uns_integration.py:3`），**无新增**（新增测试文件零告警） |
| 静态核对 | `verify_static.py <repo> <routes.txt>` | SCHEMA files=19 errors=0；FROZEN files=13 mismatch=0；ROUTES current=52 expected=52（missing / extra 均空） |
| 编译复核 | `python -m py_compile`（`metric_policy.py` / `period_switch.py` / `tests/test_7a1_rework11.py`） | exit 0 |
| 换行符 | 逐文件统计 CRLF 对 | 改动文件 `crlf_pairs=0`（保持 LF） |
| 工作树 | `git status --porcelain` / `git diff --check` / `HEAD` | **68 条**（49 条 `M` + 19 条未跟踪，含本轮新增 `tests/test_7a1_rework11.py`）；`diff --check` exit 0；`HEAD` 仍为 `6e9eae3`；**未 add / 未 commit / 未 push** |
| 前端 | 本轮**未改动**前端 | 未重跑 `npm run build` / vitest（上一轮结果仍有效：build 产物同名 `index-C4Rsj_SW.js`、vitest 286 passed） |

行为级对照（本机临时探针，不入库）：`_as_float(inf/nan) → None`；`resolve_period_conversion("per_year","per_week",{"monthsPerYear":1e200,"weeksPerMonth":1e200})` → `NON_FINITE_CONFIG_VALUE` / `reason="factor_underflow"` / `path=['per_year->per_month','per_month->per_week']`；反向有限倍率 `per_week→per_day`（`daysPerWeek=5`）仍为 `0.2`。

### 24.5 本轮改动文件（全部未提交）

```
engine/solvers/metric_policy.py     # 新增 _reject_degenerate_conversion_factor；候选与年度周期数候选统一拒绝非有限 / 非正倍率
engine/solvers/period_switch.py     # _as_float 过滤非有限；台数字典容错；FT 趟次非有限按缺失（不伪造 0）；案例元数据按配置值先校验
tests/test_7a1_rework11.py          # 新增（11 项永久回归）
docs/stage7a-metric-consistency-and-blank-case-modeling-design.md  # v0.2.6（§0.6 / §2.4 / §2.5 / AC-10 / AC-12）
docs/evidence/stage7a1-verification.md                             # 本节
```

留档（不在仓库内）：`review11/post-local-pytest-full.log`、`review11/post-ruff.log`、`review11/post-verify-static.log`。

### 24.6 已知残留 / 待复审

- **仍未加固的直接 `float()` 入口**（非本轮复审点名项，按「改动最小、不擅自变更口径」**未改动**）：`engine/solvers/evaluator.py` 的 `float(case_meta["periodsPerYear"])`、`engine/solvers/metrics.py` 的 `float(material.get("plannedVolumePerPeriod", 0.0))`——超大整数仍会抛裸 `OverflowError`。是否纳入下一轮待复审确认。
- **预检报告仍原样透传的回执结构**：`metricAvailability`、`conversionErrors` / `inScopeConversionErrors`、`materialConversions` 等回执摘要结构按原样进入报告（非数值指标字段，未做逐值过滤）；本轮仅对年度视图的数值字段与 FT 趟次做过滤。
- **`_close` 语义未改动**：两侧同为 `None`（数据缺失）仍按「无差异」处理，年度等效仍由完整性门禁（`incompleteMetrics` / 范围内换算错误 / 无有效数据）兜底；本轮仅消除了「案例配置被降级为缺失」这一条会产生双 `None` 的路径。
- 全部改动**未 commit、未 push**，按约定停在独立复审前；7A-2、7A-3 未启动。
- 复审方未独立复跑测试（其环境无项目 Python 解释器）；本节结果均为**本机**实测。
- 前端本轮未改动，未重跑 build / vitest。
- 复审方建议「同步本机候选至云端新的隔离目录」仍未执行；规格 7 幂等编号口径仍**待用户确认**。
- 待确认：真实评估路径「受控报错 vs 逐流线记录换算错误」是否为期望口径（当前实现为前者）。

---

## 25. 针对第十一次独立复审的返修（透传结构非有限值过滤 + 文档交叉引用订正）

### 25.1 复审范围与结论

第十一次复审**暂不通过**：第十轮三项主修复的实现与永久测试基本对应，但非有限值过滤未覆盖所有返回字段（P2），另有一处文档交叉引用错误（P3）。

| 项 | 复审意见 | 本轮处置 |
| --- | --- | --- |
| 规格 1（P2） | `period_switch.py` 从回执读取 `periodConversionErrors` / `periodConversionsApplied` 后在报告中原样返回，`metricAvailability` 直接进入年度视图；嵌套字段含 `NaN` / 无穷值时最终报告仍可能带出非有限数，与设计文档 §2.4 与 `AC-10` 冲突；新增测试只覆盖 `metrics` 与 `configSnapshot` 数值字段 | **已修复**：新增递归过滤 `_sanitize_structure`，对 `metricAvailability`、`periodConversionErrors`、`periodConversionsApplied` 逐层过滤非有限浮点数（→ `None`，键 / 顺序 / 容器类型 / `flowCategory` 等不变），并在报告返回前做整体兜底；新增透传结构专项回归 |
| 规范 1（P3） | 设计文档 §2.4 末条把未加固 `float()` 入口指向证据 §24.5（实为改动文件清单），残留说明实际位于 §24.6 | **已订正**：改指 **§25.6**，并注明 §24.6 为上一轮同项披露 |
| 规范轴 | 未发现可确认的硬性编码规范违规；两处有限数校验与两处可选元数据校验存在轻微重复，建议按维护需要考虑抽取共享辅助逻辑 | **未改动**：当前写法清楚、不构成阻断，按「改动最小、反对过度工程」暂不抽取 |

### 25.2 根因与实现要点

1. **透传结构过滤（`engine/solvers/period_switch.py`）**：新增 `_sanitize_structure(value)`——递归遍历 `Mapping` / `list` / `tuple`，仅把 `NaN` / `±Infinity` 浮点数替换为 `None`，布尔、整数、字符串、`None`、键与顺序均保持不变（幂等）。
2. **三处入口**：`metricAvailability` 在 `_metric_availability()` 内过滤（进入年度视图与报告前）；`periodConversionErrors` / `periodConversionsApplied` 在读取后立即过滤，**过滤发生在范围内换算错误筛选之前**，因此 `inScopeConversionErrors` 的归属判断语义不变。
3. **报告级兜底**：`preview_period_switch` 先构造 `report` 再 `return _sanitize_structure(report)`，确保**任何返回字段**都不得带出非有限数（源级过滤 + 兜底双保险）。
4. 未改动：`equivalent` / `differences` / `equivalenceStatus` 判定口径、`_close` 语义、既有断言、冻结资产、REST 路由（仍 51 业务接口 / 含 `/api/health` 共 52）；`preview_period_switch` 仍为纯引擎入口（无 REST 路由，`#60` 预检确认流留在 7A-2）。

### 25.3 永久回归（新增 `tests/test_7a1_rework12.py`，5 项）

| # | 用例 | 断言要点 |
| :---: | :--- | :--- |
| 1 | `test_rework12_sanitize_structure_filters_nested_non_finite` | 递归过滤只替换非有限浮点数：键、顺序、容器类型（含 `tuple`）、布尔 / 整数 / 字符串 / `None` 保持不变，且幂等 |
| 2–4 | `test_rework12_preview_report_excludes_non_finite_passthrough_structures`（参数化 `inf` / `-inf` / `nan`） | 回执摘要的 `metricAvailability` / `periodConversionErrors` / `periodConversionsApplied` 嵌套含非有限数时：整份报告递归扫描**无**非有限数；条目结构与 `flowCategory` / `flowCode` 保留、非有限叶子为 `None`；`inScopeConversionErrors` 仍含范围内 PR 错误（门禁语义不变）；年度视图可用性同样过滤 |
| 5 | `test_rework12_preview_passthrough_structures_unchanged_when_finite` | 对照：有限值原样保留（不注入 `None`），范围外（FT）换算错误仍不进入范围内阻断项 |

### 25.4 本机复验结果

| 项 | 命令 / 口径 | 结果 |
| --- | --- | --- |
| 本轮 + 上五轮回归 | `pytest tests/test_7a1_rework12.py tests/test_7a1_rework11.py tests/test_7a1_rework10.py tests/test_7a1_rework9.py tests/test_7a1_rework8.py tests/test_7a1_rework7.py -o addopts="" -q -rs` | **58 passed**（rework12 5 + rework11 11 + rework10 10 + rework9 6 + rework8 14 + rework7 12） |
| 全量后端 | `pytest -o addopts="" -q -rs` | **638 passed / 1 skipped / 0 failed**（上一轮 633 + 本轮 5；唯一 skip 仍为 `tests/test_reproducibility_7a1.py:1009`） |
| ruff | `ruff check <repo>` | **2 条 `I001` 基线**（`integrations/cdm_uns/bundle_importer.py:12`、`tests/test_bl006_cdm_uns_integration.py:3`），**无新增**（新增测试文件零告警） |
| 静态核对 | `verify_static.py <repo> <routes.txt>` | SCHEMA files=19 errors=0；FROZEN files=13 mismatch=0；ROUTES current=52 expected=52（missing / extra 均空） |
| 编译复核 | `python -m py_compile`（`period_switch.py` / `tests/test_7a1_rework12.py`） | exit 0 |
| 换行符 | 逐文件统计 CRLF 对 | 改动文件 `crlf_pairs=0`（保持 LF） |
| 工作树 | `git status --porcelain` / `git diff --check` / `HEAD` | **69 条**（49 条 `M` + 20 条未跟踪，含本轮新增 `tests/test_7a1_rework12.py`）；`diff --check` exit 0；`HEAD` 仍为 `6e9eae3`；**未 add / 未 commit / 未 push** |
| 前端 | 本轮**未改动**前端 | 未重跑 `npm run build` / vitest（上一轮结果仍有效：build 产物同名 `index-C4Rsj_SW.js`、vitest 286 passed） |

### 25.5 本轮改动文件（全部未提交）

```
engine/solvers/period_switch.py     # 新增 _sanitize_structure；metricAvailability / 换算错误 / 已应用换算递归过滤 + 报告级兜底
tests/test_7a1_rework12.py          # 新增（5 项永久回归）
docs/stage7a-metric-consistency-and-blank-case-modeling-design.md  # v0.2.7（§0.7 / §2.4 / AC-10；订正 §24.5 → §25.6 交叉引用）
docs/evidence/stage7a1-verification.md                             # 本节
```

留档（不在仓库内）：`review12/post-local-pytest-full.log`、`review12/post-ruff.log`、`review12/post-verify-static.log`。

### 25.6 已知残留 / 待复审

- **仍未加固的直接 `float()` 入口**（非本轮复审点名项，按「改动最小、不擅自变更口径」**未改动**）：`engine/solvers/evaluator.py` 的 `float(case_meta["periodsPerYear"])`、`engine/solvers/metrics.py` 的 `float(material.get("plannedVolumePerPeriod", 0.0))`——超大整数仍会抛裸 `OverflowError`。是否纳入下一轮待复审确认。（上一轮同项披露见 §24.6。）
- **上一轮披露的透传结构残留已收口**：`metricAvailability` / `periodConversionErrors` / `periodConversionsApplied` 本轮已递归过滤非有限值并加报告级兜底（§24.6 第二条不再成立）。
- **`_close` 语义未改动**：两侧同为 `None`（数据缺失）仍按「无差异」处理，年度等效仍由完整性门禁（`incompleteMetrics` / 范围内换算错误 / 无有效数据）兜底。
- **规范轴轻微重复未抽取**：`period_switch._require_finite` 与 `metric_policy` 的有限数校验、`_as_float` 与 `_as_number` 的容错转换存在职责相近的重复实现；按「改动最小、反对过度工程」本轮**未**抽取共享辅助逻辑，是否抽取待维护需要时再定。
- 全部改动**未 commit、未 push**，按约定停在独立复审前；7A-2、7A-3 未启动。
- 复审方未独立复跑测试（本轮其环境无可用 Python / pytest）；本节结果均为**本机**实测。
- 前端本轮未改动，未重跑 build / vitest。
- 复审方建议「同步本机候选至云端新的隔离目录」仍未执行；规格 7 幂等编号口径仍**待用户确认**。
- 待确认：真实评估路径「受控报错 vs 逐流线记录换算错误」是否为期望口径（当前实现为前者）。



