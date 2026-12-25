# 阶段 3A 验证证据：显式布局寻优、敏感性推演、离线分权治理与 10 个新 REST 接口

- 验证日期：2026-12-25
- 运行环境：Windows 本地 PC + PowerShell 7.6.4；Python 3.12（`C:\Users\吴一帆\AppData\Local\Programs\Python\Python312\python.exe`，运行前 `$env:PYTHONPATH='C:\AI\Layout'`）；OR-Tools CP-SAT（`num_search_workers=1`、`random_seed=42`）
- 基准算例：`cases/benchmarks/bm_mfg_wh_01`（只读，验证全程未改动）
- 范围：仅引擎与后端（`engine/`、`web/api/`、`tests/`、本文件）；**未动 `web/ui/`**（前端升级在 3B）
- 硬约束遵守情况：未改动 `profiles/`、`cases/`、`docs/pdf/`、`data/raw/` 与设计文档；全部测试使用 `tmp_path` / 临时 SQLite，uvicorn 实启冒烟用 `LAYOUT_DB_PATH` / `LAYOUT_WORKSPACES_DIR` 指向 `%TEMP%\layout-3a-smoke`，**项目 `output/` 未被写入**（`output/` 内文件最后写入时间 07:08，早于本轮全部执行）
- 交付状态：**本轮未做任何 git 提交 / push**（HEAD 仍为阶段 2 的 `4371c4e`）

## 1. 结论摘要

| 验收项 | 结果 |
| :--- | :--- |
| `pytest`（全量） | **106 passed in 25.97s**（阶段 2 的 67 条 + 3A 新增 39 条，含复审补丁新增 2 条），退出码 0；补丁前基线为 104 passed in 23.79s |
| `ruff check engine web scripts tests` | **All checks passed!**（清理 3 处未用 import 后 0 错误；复审补丁后复跑仍全绿） |
| CP-SAT 寻优耗时 | `qap_cp_sat` 1.230 s（含 ortools 首次导入）、`qap_mip` 0.072 s、`simulated_annealing` 0.069 s、`tabu_search` 0.193 s，均远低于 5 s |
| 最优 `TVD_actual(PR)` | **4218.7259**（目标分 5260.5896、交叉冲突 7、硬违约 0、不可达 0），与暴力枚举 32 个合法指派的最优值一致 |
| 四种方法一致性 | Top-3 指派完全一致、Top-1 目标分逐位相等（代理分 = 权威复核分） |
| 基准 9 份 JSON SHA-256 | **9/9 与阶段 0/1 黄金表一致**，无新增 JSON |
| uvicorn 实启冒烟 | 健康检查、敏感性、拥堵、治理审查、异步寻优（202 → completed，1.349 s）、导出 HTML、404 错误信封全部通过 |
| 黄金目标 `TVD_actual(PR) ≤ 3160.0` | **不可达**（见 §7.1，需拍板口径） |

## 2. 改动清单

### 2.1 新增文件（相对仓库根）

| 文件 | 说明 |
| :--- | :--- |
| `engine/solvers/optimizer.py` | 显式布局寻优：`AssignmentModel`（静态可行性预检 + 两两冲突 + 逐流线「指派→路径」预计算）、`_solve_cp_sat`（含 no-good 割取 Top-N，`qap_mip` 共用同一模型）、`_solve_local_search`（SA/TS，`random.Random(42)`）、`optimize()`（每候选重建内存 `layout_2d` → 阶段 1 权威复核 + 交叉冲突 + 目标分 + 相对基线差值） |
| `engine/solvers/sensitivity.py` | 三类压测（`volume_sweep` / `edge_closure` / `fleet_reduction`）+ `congestion` 高峰拥堵 + `run_sensitivity` 分发器；全部纯内存 hypothetical |
| `engine/ai_governance/snapshot.py` | 只读不可变输入快照（`freeze`/`thaw` 递归冻结、`GovernanceSnapshot`、`BOUND_HASH_KEYS` 三项绑定摘要） |
| `engine/ai_governance/knowledge.py` | 8 张离线参考卡（按 `spaceClass` / `transportMode` / 混行匹配，全部标「参考建议非强制标准」） |
| `engine/ai_governance/diagnosis.py` | 绕行折返、高负荷走廊、混行、逆流与数据告警诊断 |
| `engine/ai_governance/compliance.py` | 投影回执 `violations` 与 `unreachableFlows`，生成稳定 `findingId` 与三段式中文说明 |
| `engine/ai_governance/adversarial.py` | 6 条对抗式前提证伪规则（`FINDING_IDS` 与设计样例一致，`SYSTEM_ACTION` 固定为「将该项列为定稿前必答质询项，不自动否决方案。」） |
| `engine/ai_governance/numeric_guard.py` | 数字一致性护栏（剔除日期/时间/标识符后抽数，容差 0.05 或 0.5%；`0–9` 个位数仅在紧跟业务/物理量纲且无「第」前缀时核验） |
| `engine/ai_governance/llm_adapter.py` | 可选 LLM 润色适配器（默认 `deterministic_only` 零网络；`llm_assisted` 需三个环境变量；超时/异常/空响应/护栏拦截静默降级） |
| `engine/ai_governance/reviewer.py` | `run_review` 编排 + 自动构建基线对比、`acknowledge`、`gate_status`、`is_stale`、`present`、`review_summary` |
| `web/api/jobs.py` | 异步寻优任务管理器（有界 `ThreadPoolExecutor`、`job_id → cancel_event`、任务与候选持久化到 `solver_jobs`） |
| `web/api/routers/optimize.py` | 接口 #17–#23 |
| `web/api/routers/governance.py` | 接口 #24–#26 |
| `tests/test_optimizer.py` | 8 条（最优值、四方法一致、权威复核、取消、静态预检、告警） |
| `tests/test_sensitivity.py` | 10 条（三类压测、拥堵回退、倍率覆盖、分发校验、磁盘零写入） |
| `tests/test_ai_governance.py` | 12 条（四模块、快照只读、门控状态机、过期判定、LLM 四种降级路径、数字护栏） |

### 2.2 修改文件

| 文件 | 改动 |
| :--- | :--- |
| `engine/solvers/metrics.py` | 新增 `compute_crossings` 及 `HEAVY_TRANSPORT_MODES` / `LIGHT_TRANSPORT_MODES` / `CROSSING_HIGH_SEVERITY_TRIPS` / `CrossingConflict` |
| `engine/solvers/evaluator.py` | `evaluate_scenario()` 增加关键字参数 `input_hashes_override`（默认行为不变，供内存候选布局绑定哈希） |
| `engine/ai_governance/__init__.py` | 导出治理公开入口 |
| `engine/storage/sqlite_store.py` | 新增 `solver_jobs` / `governance_reviews` 两表（含索引）、连接启用 `PRAGMA journal_mode=WAL` + `busy_timeout=5000`、任务与审查 CRUD（返回 camelCase + 解析后的 payload） |
| `engine/exporters/report_exporter.py` | `export_report()` / `render_html()` 增加关键字参数 `governance_reviews`；meta 之后渲染「治理门控状态」提示卡（cleared 绿 / stale 红 / pending 黄），footer 之前为已签认情景渲染「治理质询与人工签认附录」+ 绑定摘要折叠区；不传参时输出与阶段 2 完全一致（向后兼容） |
| `web/api/main.py` | 注册 `optimize.router` / `optimize.jobs_router` / `governance.router` / `governance.reviews_router`，description 改为「阶段 3A：26 个 REST 接口」 |
| `web/api/routers/cases.py` | `GET /api/cases/{case_id}/export/html` 自动读取各情景最新治理审查并注入 `render_html()`（动态标注过期） |
| `web/api/schemas.py` | 新增 7 个请求模型（`OptimizeRequest` / `AdoptRequest` / `FleetDeltaItem` / `SensitivityRequest` / `CongestionRequest` / `GovernanceReviewRequest` / `AcknowledgeRequest`，全部 `extra="forbid"`） |
| `tests/test_api.py` | 追加 7 条 3A 端点用例（共 21 条），并新增 autouse 夹具在用例结束后关闭后台寻优线程池 |

> 工作树中另有 `GEMINI.md`、`docs/README.md`（各 +1 行）与未跟踪的 `docs/stage3-optimization-and-governance-design.md`，均来自 3A 准备阶段的设计文档登记，**非本轮代码改动**。

## 3. 10 个新 REST 接口（#17–#26，总数 16 → 26）

| # | 方法与路径 | 关键契约与实测 |
| :--- | :--- | :--- |
| 17 | `PUT /api/cases/{case_id}/scenarios/{scenario_id}/views/solver_opt` | 只读基准 403 `FORBIDDEN_READONLY_BENCHMARK`；非法负载 422 `CONTRACT_VIOLATION` 且磁盘保持原样；成功返回 `inputHashes`（含 `solverViewSha256`） |
| 18 | `POST /api/cases/{case_id}/scenarios/{scenario_id}/optimize` | 202 `{jobId, status:"queued", solverMethod}`；无 `views/solver_opt.json` 且未传 `solverOptOverride` 时 422 `SOLVER_OPT_MISSING`；非法 override 422；**不修改当前情景** |
| 19 | `GET /api/jobs/{job_id}` | 返回 `status` / `progress` / `elapsedSec` / `candidates[]`（每套含权威 `receipt`、`metrics`、`crossingConflicts`、`deltaVsBaseline`）/ `baseline` / `solverStats` / `error`；未知任务 404 `JOB_NOT_FOUND` |
| 20 | `POST /api/jobs/{job_id}/cancel` | 置取消标志，排队任务直接取消、运行中任务在轮次/迭代步之间响应；已完成任务幂等返回当前状态 |
| 21 | `POST /api/jobs/{job_id}/candidates/{rank}/adopt` | 201；只在 `output/workspaces/<case_id>/scenarios/<newScenarioId>/` 落盘，强制 `candidate_not_approved` + `projected_suggestion` + `simulation`，`scenario.yaml` 记 `parentScenarioId` 与 `jobId`；候选布局先过 `validate_view`；目标已存在 409、候选不存在 404；重算并入库回执，**绝不覆写基准**（实测基准哈希不变） |
| 22 | `POST /api/cases/{case_id}/scenarios/{scenario_id}/sensitivity` | 纯内存推演（不写盘不写库），输出标 `isHypothetical`；`edge_closure` 缺 `closedEdgeIds`、`fleet_reduction` 缺 `fleetDelta`、倍率 ≤ 0 时 400 `INVALID_PARAMETER`；未知 `mode` 422 |
| 23 | `POST /api/cases/{case_id}/scenarios/{scenario_id}/congestion` | 优先 `views/des_sim.json`，缺失回退 `case.yaml:periodWorkHours` + `assumptions:conceptualPeakFactor` 并标 `isUnapprovedAssumption` + 「基于未批准假设」说明；能力按净宽默认并标 `capacitySource="default_reference"` |
| 24 | `POST /api/cases/{case_id}/scenarios/{scenario_id}/governance/review` | 201；四模块分权审查入库（`deterministic_only` 默认零网络；`llm_assisted` 需 `LAYOUT_LLM_BASE_URL/API_KEY/MODEL`）；`reviewId` 形如 `rev-YYYYMMDD-<6hex>` 确定性 |
| 25 | `GET /api/cases/{case_id}/scenarios/{scenario_id}/governance/reviews` | 按时间倒序返回摘要，并对比当前三项哈希实时标注 `isStale`（`gateStatus` 动态转 `stale`） |
| 26 | `POST /api/governance/reviews/{review_id}/acknowledge` | 逐条签认（`plan_fix` / `waive_with_evidence` / `accepted_risk` + 理由 + 签认人）；全部必答条目签认后门控自动 `pending → cleared`；`stale` 审查 409 `REVIEW_STALE` 拒绝签认；未知审查/条目 404 |

路由清点：`app.routes` 中 `/api/*` 共 27 条（含 `/api/health`），即 **26 个业务 REST 接口**（阶段 2 的 16 + 本轮 10）。

## 4. 寻优实测（起点 s01_baseline + s02 `views/solver_opt.json`）

| 项 | 数值 |
| :--- | :--- |
| Top-1 指派 | `role-asm-01 → slot-e-n2 @ 0°`、`role-cnc-02 → slot-e-n1 @ 0°`、`role-wash-01 → slot-e-s1 @ 0°` |
| Top-1 指标 | 目标分 5260.5896、`TVD_actual(PR)` **4218.7259**、年化 98,994.58、交叉冲突 7（混行边 2 / 逆流边 5）、硬违约 0、不可达 0 |
| Top-2 | `wash-01 @ 180°`：5509.3189 / PR 4466.9381 / 年化 99,942.61 / 冲突 7 |
| Top-3 | `asm-01 @ 180°`：5733.0699 / PR 4841.0949 / 年化 101,006.04 / 冲突 8 |
| 相对基线 | `tvdActualPrPct` −27.76%、`annualOpexSaving` 4,210.28 元、`crossingConflictsDelta` −3、`hardGateViolationsDelta` −1 |
| 代理 vs 权威 | `proxy_score` 与权威复核目标分逐位相等（5260.5895852927515） |
| 候选哈希 | `sha256(dump_json_bytes(candidate.layout))` 与候选回执 `inputHashes.layout2dViewSha256` 完全一致（落盘后哈希不变） |
| 求解统计 | CP-SAT 三轮 no-good 割均 `OPTIMAL`（0.012 / 0.009 / 0.010 s） |

## 5. 敏感性与拥堵实测

| 推演 | 实测 |
| :--- | :--- |
| `volume_sweep`（s01，默认倍率） | x0.8 总距 4971.0 / PR 4672.0 / OPEX 82,563.89；x1.0 6189.0 / 5840.0 / 103,204.86；x1.2 7407.0 / 7008.0 / 123,845.83；x1.5 9234.0 / 8760.0 / 154,807.29；默认区间内 `fleetStepChanges` 为空 |
| 需求台数跳变 | 倍率 `[1.0, 2.5]` 检出 1 次跳变：`eqp-forklift-2t` 需求 1 → 2 台（临界约 2.06） |
| `edge_closure(["e-door"])` | 总距 +1200.0（+19.389239%）、`newlyUnreachableFlows` 为空、`flow-pr-06` 35→59 m、`flow-pr-08` 21→45 m、手推车工时 +0.333333 h、叉车零影响 |
| `fleet_reduction`（叉车 −1） | 负荷率 41.362847% `normal`、缺口 0；叉车 −2（可用台数 0）时 `utilizationPct=None`、判 `over`、`shortfallQty=1` |
| `congestion`（s02） | `hasDesSim=false`、`peakFactor=1.25`（`assumptions.json:conceptualPeakFactor`，`isUnapprovedAssumption=true`）、`capacitySource="default_reference"`、`maxRhoPeak=0.59375`、15 条边全 `green`；交叉冲突 9（混行边 3 / 逆流边 6） |
| 倍率覆盖 | `peakFactorOverride=2.0` → `maxRhoPeak` 线性放大至 0.95 |

## 6. 治理实测

| 情景 | 结果 |
| :--- | :--- |
| s02_improved | `reviewId=rev-20261225-2a55d2`、`receiptId=rcpt-20261225-32e2687bc3e8`；knowledge 7 / diagnosis 14 / compliance 0 / adversarial 5（含 `adv-premise-unapproved-capex`、`adv-premise-avg-masks-peak`、`adv-premise-handling-time-dominated`、`adv-premise-incomplete-opex-or-mixed-traffic` 与回收期规则）；必答 5 条；`gateStatus=pending` |
| s03_fault_injection | compliance 4 条（`cmp-STATION_OVERLAP-geometry-role-dock-in+role-wh-raw`、`cmp-MIN_DISTANCE_VIOLATION-rule-sep-wash-qa-…`、`cmp-MIN_DISTANCE_VIOLATION-rule-sep-cnc-qa-…`、`cmp-unreachable-flow-pr-07`）+ adversarial 4 条；重复审查 `findingId` 与 `reviewId` 稳定 |
| 门控 | 全部必答条目签认后 `pending → cleared`；`layout2dViewSha256` 失配即 `isStale=true` / `gateStatus=stale`，签认请求 409 拒绝 |
| LLM 护栏 | `deterministic_only` 零调用；未配置环境变量 → `LLM_NOT_CONFIGURED`；`TimeoutError` → `LLM_TIMEOUT`；把数字改写为 2800 → `NUMERIC_MISMATCH` 并回退确定性模板；原样返回模板文本 → `used=true` |
| 导出 | 报告顶部渲染「治理门控状态」提示卡（已签认 / 已过期 / 未签认三态），已签认情景在末尾附「治理质询与人工签认附录」（含处置动作、理由、签认人、时间与绑定摘要折叠区） |

## 7. 与设计文档的偏差与待拍板项

### 7.1 黄金目标 `TVD_actual(PR) ≤ 3160.0` 不可达（**需拍板**）

在「只移动 placements、继承 s01 通道图与 `flow-pr-07` 必经途经点 `n-m-n2`」的前提下，合法指派共 32 个，暴力枚举与 CP-SAT 最优值均为 **4218.7259**，与 3160.0 存在 1058.73 的差距。可选口径：

1. 维持现状（继承途经点，最优 4218.73）——本轮按此实现；
2. 允许候选同时豁免必经途经点（实测最优 3738.73）；
3. 允许补齐通道接入点（超出已冻结的 `solver_opt` 契约，需新阶段 / 新字段，可逼近 3160）。

按指令不得擅自改冻结文件，故本轮按口径 1 实现并在此留档。

### 7.2 其他偏差记录

| # | 偏差 | 本轮处理 |
| :--- | :--- | :--- |
| 1 | 设计/指令称 `compute_crossings` 应检出「`e-wm-mn1`、`e-em-qa` 等混行边」 | 实测 `e-wm-mn1` 在基准上为纯叉车**逆流**冲突（`counter_flow`），混行边为 s01 的 `e-em-qa` 与 s02 的 `e-wash-em` / `e-em-asm` / `e-asm-qa`；测试与留档按实测口径断言 |
| 2 | 指令写既有 `GET /api/cases/{case_id}/scenarios/{scenario_id}/export/html` | 实际既有端点为**案例级** `GET /api/cases/{case_id}/export/html`；治理审查注入按案例级实现，未新增端点（保持 16 → 26） |
| 3 | 全部候选槽位与朝向均不可行时 | `AssignmentModel` 静态预检直接抛 `ValueError`（视为配置错误），异步任务转 `failed` 并落库错误信息；`status="infeasible"` 仅在求解器无可行解时出现 |
| 4 | `volume_sweep` 传入空 `multipliers` | 回退默认区间 `[0.8, 1.0, 1.2, 1.5]`（不报 400）；400 仅在 `edge_closure` 缺 `closedEdgeIds`、`fleet_reduction` 缺 `fleetDelta`、倍率 ≤ 0 时返回 |
| 5 | 任务进度 | 粗粒度（`queued` 0.0 / `running` 0.5 / 终态 1.0），求解器内部不暴露细粒度进度 |
| 6 | 治理必答条目数 | 自动构建基线对比时 s02 为 5 条（含回收期规则）；若调用方传入不含基线的 `comparison` 则为 4 条 |

### 7.3 阶段 2 遗留未决项（本轮未处理）

`pyproject.toml` 未补 `fastapi/uvicorn/pydantic/httpx`；`app.css` 与 `tokens.css` 硬编码色值未收敛；`docs/README.md` 对设计文档仍写「12 个 REST 接口」（实际 16，3A 后 26）；障碍层在工位层之下导致工位上方禁行区视觉被遮挡。

## 8. 验收命令与原始结果

```powershell
Set-Location 'C:\AI\Layout'; $env:PYTHONPATH='C:\AI\Layout'
& 'C:\Users\吴一帆\AppData\Local\Programs\Python\Python312\python.exe' -m pytest
# → 106 passed in 25.97s（复审补丁后；补丁前基线 104 passed in 23.79s）

& 'C:\Users\吴一帆\AppData\Local\Programs\Python\Python312\python.exe' -m ruff check engine web scripts tests
# → All checks passed!

# 基准 9 份 JSON SHA-256（全部与黄金表一致，无新增 JSON）
# anchors.json                                   6cdf741a…b603452
# assumptions.json                               5fff2a9d…4cc7b48
# s01/views/layout_2d.json                       ec065171…f8034bb
# s01/views/heatmap_viz.json                     9895fc52…675779
# s01/views/blender_3d.json                      3299330b…02058b56
# s02/views/layout_2d.json                       7a3ffbc4…a7fc600
# s02/views/heatmap_viz.json                     9895fc52…675779
# s02/views/solver_opt.json                      1142f683…185e391
# s03/views/layout_2d.json                       50463ff8…0781157
```

uvicorn 实启冒烟（`LAYOUT_DB_PATH` / `LAYOUT_WORKSPACES_DIR` 指向 `%TEMP%\layout-3a-smoke`，端口 8011）：

```text
health: {"status":"ok","engineVersion":"0.1.0","caseCount":1}
sensitivity rows: 2 stepChanges: 1
congestion green: 15 unapproved: True
review: rev-20261225-2a55d2 gate: pending mandatory: 5
job: job-81e25a22fa66 status: queued
job final: completed candidates: 3 elapsedSec: 1.34893 bestPR: 4218.72586591497
export bytes: 58120 hasGate: True
job 404 status: 404
```

## 9. 未做事项

- 未执行 `git commit` / `git push`（按阶段 3A 指令，待独立复审通过后再提交）。
- 未改动 `web/ui/`（前端升级在阶段 3B），因此未重跑 `npm test` / `npm run build`。
- 未新增第三方 Python 依赖（OR-Tools 为既有依赖；`httpx` 仅在 `llm_assisted` 模式按需导入）。

## 10. 独立复审收尾补丁（4 小项，2026-12-25）

范围：仅 `engine/`、`web/api/`、`tests/` 与本文件；未动 `web/ui/` 与冻结资产，未执行 git 提交。

| # | 补丁 | 落点与实测 |
| :--- | :--- | :--- |
| 1 | 审查摘要与门控初值修正 | `engine/ai_governance/reviewer.py`：`summary["hardGateViolations"]` 仅统计 `severity == "hard_gate"`，新增 `summary["warningViolations"]`；初始 `gateStatus` 改为 `gate_status({"modules": modules, "acknowledgments": {}})`，消除 0 必答条目时库内状态与 `present()` 不一致。实测 s01_baseline：`hardGateViolations=1`、`warningViolations=1`（补丁前误计为 2） |
| 2 | 补齐 2 条必测用例 | `tests/test_ai_governance.py`：`REQUIRED_ADVERSARIAL_IDS` 补入 `adv-premise-long-payback`（s02 实测 5 条必答全部命中）；新增用例在内存副本（`dataclasses.replace` + 深拷贝锚点）上移除 2 条回流/返工流线后命中 `adv-premise-missing-reverse-flow`，并断言 s01_baseline 的 `summary["hardGateViolations"] == 1`。`tests/test_sensitivity.py`：新增内存注入 `des_sim` 视图的拥堵用例，验证 `shiftCalendar`（2 班 × 3 h = 6 h，覆盖 `case.yaml` 的 8 h）、`aisleCapacities`（`e-door` 能力 20 车次/h 生效）与 `MTBF/(MTBF+MTTR)` 可用度折算（3600/(3600+900)=0.8，有效台数 1.6），且 `isUnapprovedAssumption == False`、`warnings == []` |
| 3 | 治理正文与 HTML 附录默认业务视角去程序化 | `engine/ai_governance/adversarial.py`：三条规则（未批准搬迁投资 / 缺回流返工流线 / 日均掩盖尖峰）的 `businessExplanation.trigger` 改为纯中文业务表达，技术键名（`conceptualRelocationCapex`、`authorityStatus`、`anchors.materialFlowSpecs`、`views/des_sim.json`）移入 `evidence`；实测 5 条 trigger 均不含上述技术键。`engine/ai_governance/compliance.py`：`title` 改用 `snapshot.role_by_id()` / `snapshot.flows` 的中文 `displayName`（`findingId` 仍保留原始编号以保证稳定），如「安全净距不足（精密三坐标检验区、清洗与热处理区）」「流线不可达（A壳体成品发货）」。`engine/exporters/report_exporter.py`：`_governance_appendix_html` 正文移除「规则编码」列与 `reviewId / receiptId / reviewMode` 原始代码字样，统一收纳进下方 `<details>工程视角：审查标识与绑定摘要</details>`（含审查标识、findingId 与规则编码对照、绑定摘要）；实测正文 740 字节内不含上述字样 |
| 4 | 异步任务状态读写加锁 | `web/api/jobs.py`：`_run` 对 `state` 字段的全部写入、`_persist` 的 `to_row()` 读取、`cancel` 的状态判定均置于 `self._lock` 内；新增 `JobManager.snapshot(job_id)` 在锁内返回持久化行，`web/api/routers/optimize.py` 的 `_job_row` 与 `cancel_job` 改用该方法（不再在锁外读 `state.to_row()`） |

### 10.1 补丁回归结果

| 项 | 结果 |
| :--- | :--- |
| `pytest`（全量，Python 3.12） | **106 passed in 25.97s**（补丁前 104 → 新增 2 条必测用例），退出码 0 |
| `ruff check engine web scripts tests` | **All checks passed!** |
| 治理 trigger 技术键体检 | 5 条对抗 trigger 命中技术键 0 处；技术键仅出现在 `evidence` |
| 合规标题 | 4 条全部为中文业务名称，`findingId` 与补丁前逐字一致（可审计） |
| 附录 HTML | 正文不含「规则编码」「reviewId」「receiptId」「reviewMode」；折叠块 summary 为「工程视角：审查标识与绑定摘要」 |
| 基准与 `output/` | 基准 9 份 JSON SHA-256 补丁后复核 **9/9 一致**、无多余 JSON（`cases/` 未被触碰）；项目 `output/` 全部文件最后写入时间仍为 2026-12-25 07:08:13（补丁执行时为 13:48），测试仍全部使用内存副本 / `tmp_path` |

### 10.2 `numeric_guard` 量纲绑定个位数校验（设计文档 v0.4 §4.4，2026-12-26 定版并实施）

原「一律忽略 0–9 小整数」的边界已按设计文档 `docs/stage3-optimization-and-governance-design.md` v0.4 §4.4 升级为**量纲绑定校验**（本轮已实施，`engine/ai_governance/numeric_guard.py`）：

- **放行**：紧贴前面为「第」的序数（「第 1 项」「第 2 条」）与无量纲散文计数（「分 2 步处理」「按 3 点核查」）；
- **核验**：后面紧跟（允许空白）业务/物理量纲的 `0–9` 个位数——中文 `台/处/条/段/个/班/年/天/日/小时/分钟/秒/米/平方米/平米/元/万元/倍/次/车次/件/托/吨/千克/公斤/度` 与符号/英文 `%/°/m²/㎡/m2/m/hr/h/sec/s/kg/CNY`（英文单位按整词识别，避免误匹配单词首字母）；
- **解析顺序**：先剔除日期、时间与含字母前缀编号（`pr-07`、`eqp-forklift-2t`、`s02`），但**保留紧跟数字的英文单位**（`3 m`、`4 h`、`2s`、`5kg` 可识别，`pr-07` 与 `2026-12-26` 不被误抽）；
- **白名单口径一致**：`build_whitelist()` 的结构化数值与 `extra_texts` 模板文本走同一 `extract_numbers()`，确定性模板中的量纲数值自然进入白名单，不会把模板自身判为编造。

本轮回归（2026-12-26）：

| 项 | 结果 |
| :--- | :--- |
| `pytest`（全量，Python 3.12） | **170 passed in 30.35s**（补丁前 168 → 新增 2 条 `numeric_guard` 正反例用例），退出码 0 |
| `ruff check engine web scripts tests` | **All checks passed!** |
| 新增正反例 | 拦截：白名单 `{1, 7}` 下「需要 4 台叉车 / 发现 3 处冲突 / 耗时 5 h / 距离 6 m / 回收期 8 年」全部 `NUMERIC_MISMATCH`；通过：「需要 1 台叉车 / 发现 7 处冲突 / 分 2 步整改」；放行：「第 1 项 / 分 2 步处理 / 按 3 点核查 / 2026-12-26T06:00:00+08:00 / 流线 pr-07 / 设备 eqp-forklift-2t」 |
| 基准与 `output/` | 基准 9 份 JSON SHA-256 改动前后 **9/9 一致**、无多余 JSON（`cases/` 未被触碰）；项目 `output/` 无新增写入、未产生 `output/workspaces` |

仍保留的边界：护栏只校验数字一致性，不校验语义是否被改写（如把「不建议」改成「建议」不会被拦截）；篡改为 ≥10 的数值与量纲绑定个位数均会被拦截（实测把总距改写为 2800 → `NUMERIC_MISMATCH`，不写 `llmSupplement`）。
