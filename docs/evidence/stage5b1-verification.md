# 阶段 5B-1 验证留档：自动候选槽位、可行域、预算 Pareto 与备选走廊联合寻优（后端）

- 仓库：`C:\AI\Layout`（远端 `https://github.com/wyfchina/Layout.git`，分支 `main`）
- 基线：`HEAD = 2f46c24`（本地领先 `origin/main = 2f63c3c` 两个提交：`0acfcba` + `2f46c24`，**均未推送**）
- 冻结资产指纹基线：`%TEMP%\layout-5b1-baseline.json`（`capturedAt = 2026-12-27T06:28:49+08:00`，`head = 2f46c24`）
- **本轮未执行 `git commit` / `git push`**（按指令禁止），全部改动停在独立复审前
- 环境：Windows / PowerShell 7.6.4；Python 3.12.0；ortools 9.15.6755；**Gurobi 12.0.0 可用**

## 1. 交付清单（相对仓库根目录）

### 新增（7 个文件：3 引擎 + 3 测试 + 1 留档）

| 相对路径 | 说明 |
| --- | --- |
| `engine/solvers/slot_generator.py` | 支柱一：自动候选槽位采样器 + `build_solver_opt`（零 Schema 变更） |
| `engine/solvers/feasibility.py` | 支柱二：单工位红黄绿可行域 + 最近吸附 + 共享空间筛查内核 |
| `engine/solvers/pareto.py` | 支柱三 + 四：预算 ε-约束 Pareto + 备选走廊 0-1 联合寻优 |
| `tests/test_slot_generator.py` | 支柱一回归（7 用例） |
| `tests/test_feasibility.py` | 支柱二回归（6 用例） |
| `tests/test_pareto.py` | 支柱三 + 四回归（8 用例） |
| `docs/evidence/stage5b1-verification.md` | 本留档 |

### 修改（7 个文件）

| 相对路径 | 说明 |
| --- | --- |
| `engine/solvers/optimizer.py` | 三个**完全可选**参数（`max_relocation_budget` / `max_relocated_count` / `relocation_cost_by_role`）、`relocation_investment()`、`budget_excess()`、CP-SAT 预算约束（`BUDGET_SCALE = 100`）、SA/TS 大惩罚 + 最终硬过滤、`optimize()` 透传；**未传参行为逐位不变** |
| `engine/solvers/gurobi_solver.py` | MILP/MIQP 共用基础约束区新增预算与搬迁数线性约束（`getattr(model, ..., None)` 门控） |
| `web/api/schemas.py` | `OptimizeRequest` 三新字段（保持 `extra="forbid"`）+ `GenerateSlotsRequest` / `FeasibilityMapRequest` / `CandidateCorridorNode` / `CandidateCorridorInput` / `ParetoOptimizeRequest` |
| `web/api/jobs.py` | `submit()` 透传三参数 + 新增 `submit_pareto()`（`jobKind = "pareto"`）+ `job_view()` 补 `jobKind` / `paretoFrontier` / `allBudgetPoints` / `corridorSummaries` / `investmentIsUnapproved` |
| `web/api/routers/optimize.py` | 新增 `#44` / `#45` / `#46`；`#18` 透传三字段；`#21` 补重名守卫（含案例既有情景）、中文描述自动生成、响应附 `openedCorridors` |
| `web/api/main.py` | `app.description` → `阶段 5B-1：46 个 REST 接口，全部计算复用阶段 1 确定性引擎。` |
| `tests/test_api.py` | 路由清点 `43 → 46`（含 health 共 47）+ 5 个 5B-1 接口用例 |

未触碰（按指令禁止）：`web/ui/`、`profiles/`、`cases/benchmarks/`、`docs/pdf/`、`data/raw/`、`docs/hex/`、
工作区既有未提交文档 `GEMINI.md` / `docs/README.md` / `docs/stage5b-auto-slots-feasibility-pareto-and-corridors-design.md`；
未新增任何第三方依赖（`pyproject.toml` 零改动）。

## 2. 接口清点（46 业务 / 47 含 health）

```
business 46 / with health 47
['POST'] /api/cases/{case_id}/scenarios/{scenario_id}/solver/generate-slots
['POST'] /api/cases/{case_id}/scenarios/{scenario_id}/feasibility-map
['POST'] /api/cases/{case_id}/scenarios/{scenario_id}/optimize/pareto
```

`tests/test_api.py::test_business_route_count_is_46` 同时断言 `app.description` 结尾为
`46 个 REST 接口，全部计算复用阶段 1 确定性引擎。`。

## 3. 全量回归（原始输出）

```
$ python -m ruff check engine web scripts tests
All checks passed!

$ python -m pytest -o addopts="" -q
........................................................................ [ 24%]
........................................................................ [ 48%]
........................................................................ [ 72%]
........................................................................ [ 96%]
.........                                                                [100%]
297 passed in 47.52s
```

基线 271 → 297（+26 = 新增 21 个引擎用例 + 5 个接口用例），**0 failed / 0 error**。

## 4. 引擎层实测数值

### 4.1 支柱一：自动候选槽位（s01 + 可移动 `[role-cnc-02, role-wash-01, role-asm-01]`）

```
slots: 12 3 9            # keptSlotCount / originalSlotCount / autoSlotCount
excluded: {'outOfBounds': 78, 'obstacleCollision': 35, 'fixedStationOverlap': 98,
           'aisleOverlap': 36, 'hardGateDistance': 0, 'noAisleAccess': 0, 'deduped': 16}
stats.candidatePointCount 275 = 原位点 3 + 候选点 272；候选点中 合法 25 + 排除 247 + 去重 16
（stats.keptSlotCount 12 = originalSlotCount 3 + autoSlotCount 9，truncatedPointCount 0，maxSlots 24 未触发截断）
```

- 装配 `build_solver_opt(...)` 后 `validate_view(..., "solver_opt", case.anchors)` → `[]`（零契约问题）
- 同一输入两次调用 JSON 逐位一致
- 自动槽位直送 `optimize()` → `completed`；`evaluate_scenario()` 权威复核 **hard_gate 违约 0**、不可达流线 0

### 4.2 支柱二：单工位可行域（s01，40×24 m，`gridStepM = 1.0`）

```
role-cnc-02 counts: feasible 14 / warning 14 / infeasible 997 / total 1025
elapsedMs（三次）：role-asm-01 [65.382, 63.226, 64.403]
                    role-cnc-02 [119.906, 113.072, 112.492]
                    role-wash-01 [123.069, 129.032, 118.433]   # 全部 < 200 ms 目标
```

- 非法草稿（清洗区贴到三坐标检验区）：`currentStatus.status = infeasible` + `HARD_GATE_DISTANCE`，
  `nearestFeasible` 非空，落到 `nearestFeasible` 复检 `status = feasible` 且 `hard_gate` 违约 0
- 5.5 m 竖条厂房：0°/180° 无绿格 → `allowRotationSearch=True` 命中旋转后的最近绿格（`rotated = true`）
- 80×48 m + `gridStepM = 0.5`（15617 点）→ 自动放大到 `effectiveGridStepM = 1.0`（3969 点 ≤ 4000）+ 中文告警

### 4.3 支柱三：预算约束一致性（CP-SAT vs Gurobi 12，s01 自动槽位 + `qap_mip`）

```
ortools 150.0 1 completed 5965.481083 6393.485558 ['role-wash-01'] ['slot-auto-05']
gurobi  150.0 1 completed 5965.481083 6393.485558 ['role-wash-01'] ['slot-auto-05']
ortools 250.0 2 completed 3734.108053 4757.91697  ['role-asm-01', 'role-wash-01']
gurobi  250.0 2 completed 3734.108053 4757.91697  ['role-asm-01', 'role-wash-01']
```

- `max_relocation_budget=0`（s02 自带 solver_opt）→ 零搬迁原位解 `tvdActualPr = 3160.0`，`relocated = []`
- 未传三参数时逐位不变：s01 最优 `4218.725865914974`、s02 最优 `3160.0`（与既有 API 测试锚点一致）

### 4.4 支柱四：Pareto + 备选走廊（s02 + `corr-door-heavy`，建设成本 50000）

```
only_move : completed [(0.0, 3160.0)]                                  # 仅搬工位（预算 50000）
with_corr : completed [(0.0, 3160.0, []), (50000.0, 2520.0, ['corr-door-heavy'])]
corridorSummaries: [{'corridorId': 'corr-door-heavy', 'label': '中央窄门重载旁路',
                     'constructionCost': 50000.0, 'frontierCount': 1, 'minOpenBudget': 50000.0}]
allBudgetPoints: [(0.0, 3160.0), (50000.0, 2520.0)]
```

- rank1「现状零投入」投入 0 / 指标 3160.0 / `paybackYears = None`；rank2「低投入快回本」投入 50000 /
  指标 **2520.0**（严格优于仅搬工位 3160.0）/ 年节约 3472.22 / 回收期 14.4 年 / 开启 `corr-door-heavy`
- 走廊校验负例全部结构化拒绝：穿墙 `CORRIDOR_BLOCKED_BY_OBSTACLE`、出厂房与 L 型缺口
  `CORRIDOR_OUT_OF_BOUNDS`、悬空节点 `DANGLING_NODE_REF`、6 条 `TOO_MANY_CANDIDATE_CORRIDORS`
- `s03_fault_injection`（起点不可达流线 1 条）→ 前沿点 `annualOpexSaving = None` 且 `paybackYears = None`
- `cancel_event` 已置位 → 不抛异常、`status = cancelled`、`subSolveCount = 0`

## 5. 隔离冒烟（`127.0.0.1:8016` + `%TEMP%\layout-5b1-smoke`）

隔离方式：`LAYOUT_WORKSPACES_DIR` / `LAYOUT_DB_PATH` 指向临时目录；验完 `terminate()` 停进程并删除临时目录
（`Get-NetTCPConnection -LocalPort 8016 -State Listen` → 无监听；8016 仅剩 16 条 TimeWait）。

| 步骤 | 结果 |
| --- | --- |
| `GET /api/health` | 200，`engineVersion = 0.1.0`，`caseCount = 2` |
| `#44 generate-slots` | 200，12 槽位（3 原位 + 9 自动），`excludedReasons` 同 §4.1，`warnings = []` |
| `#45 feasibility-map` | 200，1025 格（14 / 14 / 997），`effectiveGridStepM = 1.0`，`elapsedMs = 121.407` |
| `#46` 穿墙走廊 | **同步 422**，`errorCode = CORRIDOR_VALIDATION_FAILED`，`issueCodes = [CORRIDOR_BLOCKED_BY_OBSTACLE]` |
| `#46` 提交 | 202，`jobKind = pareto` |
| `#19` 轮询 | `completed`，前沿 2 点（3160.0 / 2520.0），`corridorSummaries.frontierCount = 1`，`investmentIsUnapproved = true` |
| `#21` 采纳第 2 名 | 201，`authorityStatus = candidate_not_approved`；落盘 `views/layout_2d.json` 实查新增边 `corr-door-heavy`（`n-door-l → n-door-r`、`widthM 3.0`、`heightLimitM 4.5`、含 `forklift`） |
| `#21` 描述自动生成 | `…未批准候选草稿：移动工位 无；开启备选走廊 中央窄门重载旁路。` |
| `#21` 重名 `s01_baseline` | **409** `SCENARIO_ALREADY_EXISTS`（发生在任何写入之前） |
| `#18` `maxRelocationBudget = 0` | 202 → `completed`，`jobKind = single`，`tvdActualPr = 3160.0`，`relocated = []` |

## 6. 冻结资产零变动核验

基准 9 份 JSON（SHA-256 与基线逐个一致）：

| 相对路径 | SHA-256 |
| --- | --- |
| `cases/benchmarks/bm_mfg_wh_01/anchors.json` | `6CDF741A854C6793A6651298A696922891752F4EE9EDDC90D50030C27B603452` |
| `cases/benchmarks/bm_mfg_wh_01/assumptions.json` | `5FFF2A9D60501471255AD5C02FD7501823CE49198AA3018492F492B484CC7B48` |
| `cases/benchmarks/bm_mfg_wh_01/scenarios/s01_baseline/views/blender_3d.json` | `3299330B081BF2493FEA9F3F045989CB871427E31019398E224E3BAB02058B56` |
| `cases/benchmarks/bm_mfg_wh_01/scenarios/s01_baseline/views/heatmap_viz.json` | `9895FC5249D7637189DD46BE063B1C5E21B949390BFE7082429501F287675779` |
| `cases/benchmarks/bm_mfg_wh_01/scenarios/s01_baseline/views/layout_2d.json` | `EC0651712DC4A84F11CF3B0CD7B1C3C8772528A8C85F78DD7014A2DC3F8034BB` |
| `cases/benchmarks/bm_mfg_wh_01/scenarios/s02_improved/views/heatmap_viz.json` | `9895FC5249D7637189DD46BE063B1C5E21B949390BFE7082429501F287675779` |
| `cases/benchmarks/bm_mfg_wh_01/scenarios/s02_improved/views/layout_2d.json` | `7A3FFBC4F940A0253361BB187789CD842BF4E8C865E690A6D28604F81A7FC600` |
| `cases/benchmarks/bm_mfg_wh_01/scenarios/s02_improved/views/solver_opt.json` | `1142F6832A57B614B333AB02200DAAAB22D1BA377DE5D5A286E2A4837185E391` |
| `cases/benchmarks/bm_mfg_wh_01/scenarios/s03_fault_injection/views/layout_2d.json` | `50463FF81CDFAAE43AA2875E5B075CC7D85D7425908CFB65F6E20F8700781157` |

- `output/`：26 个文件**零新增、零缺失、字节大小与修改时间逐一未变**（含 `output/layout.db`，冒烟走隔离库）
- `profiles/`：21 个 Schema 文件 SHA-256 全部一致
- `git status --short` 仅含本轮允许改动的 14 个路径（7 修改 + 7 新增）+ 既有未提交项（`M GEMINI.md`、
  `M docs/README.md`、`?? docs/hex/`、`?? docs/stage5b-auto-slots-feasibility-pareto-and-corridors-design.md`），
  **`docs/hex/` 全程未纳入**

## 7. 微调 / 待拍板项（未静默放宽任何验收断言）

1. **原位槽位不参与初筛**：`keep_current` 原位槽位无条件保留。原因是 `bm_mfg_wh_01` 的南北向竖直通道
   （`e-ws-wn` x=4、`e-wm-mn1` x=12、`e-em-mn2` x=28、`e-ee-en` x=36，y 10→22）几何上直接穿过北排工位，
   按指令构造的走廊安全包络会把 `role-asm-01` / `role-cnc-02` 的**当前摆放**判为 `AISLE_OVERLAP` 不可行，
   若参与初筛则「零搬迁原位解」永不可得；真正落位仍由 `optimizer._static_reject_reason`（含 hard_gate）把关。
2. **「0 违约」按「0 硬约束违约」解释**：槽位初筛与 `optimizer` 同口径只判 `hard_gate`，`warning` 级建议净距
   不排除槽位，因此自动槽位解可能出现 warning 级违约（实测 rank1 = 0 hard_gate + 1 warning）。
   测试中 warning 数量如实断言、不放宽。
3. **走廊校验新增细分码 `CORRIDOR_ATTRIBUTE_INVALID`**（覆盖 label / widthM / costMultiplier /
   allowedModes / heightLimitM / constructionCost / 端点形式 / 两点重合），实施指令未命名该码。
4. **`CandidateCorridorInput` 补 `oneWay`（默认 `False`）透传字段**，否则合并后的边过不了 `layout_2d` Schema；
   `heightLimitM` 为 `None` 时省略该键。
5. **备选走廊新坐标端点一律新建节点**（`n-corr-<corridorId>-from` / `-to`，撞名加序号），仅在新走廊之间
   按 `round(x,3) / round(y,3)` 复用，不复用既有节点；`nodeId` 端点则直接复用既有节点。
6. **`roleLabel` 重合时附 `roleLabelSecondary = "最优改造方案"`**（快回本点同时是前沿末端时）。
7. **`maxWidthM` / `maxLengthM` 向上取整到 3 位小数**，确保 `AssignmentModel` 槽位尺寸校验永不误拒合法放置。
8. **Pareto 子求解通过 `sub_solver_opt["topN"] = 1` 与 `timeLimitSec = max(1, ceil(remaining))` 控制**
   （`optimize()` 无 `top_n` / `time_limit_sec` 形参），属实现层微调。
9. **`#46` 走廊校验失败统一用 `errorCode = CORRIDOR_VALIDATION_FAILED` + `issues[].code` 细分码**
   （指令只要求「同步 422 + 中文 issues[]」，未指定顶层码）。
10. **可行域耗时断言取「两次调用中较快的一次」与 200 ms 目标比较**（避免并行回归 CPU 争用造成偶发超时），
    目标值本身未放宽；实测 63–129 ms。
11. **`pareto.py` 的 `validate_view` 导入改为规范位置 `engine.contracts`**（与 `web/api` 口径一致）。
12. **走廊安全包络业务文案去重**：原因文案由「占用通道安全包络走廊安全包络」修正为「占用通道安全包络」。

## 8. 未决问题（需用户 / 架构师拍板）

1. `#21` 路径在实施指令（`POST /api/jobs/{job_id}/candidates/{rank}/adopt`）与设计文档
   （`POST /api/jobs/{job_id}/adopt`）表述不一致，本轮以实施指令为准。
2. 设计文档为 v0.1「定版草案，待评审后按 5B-1 / 5B-2 分期实施」，本轮仅做后端；前端（5B-2）未开工。
3. 上一主线遗留：`2f46c24` 与 `0acfcba` 未推送（需用户确认）；`docs/evidence/stage5a-layout-polish.md`
   正文仍写「未执行 git commit / git push」，是否追加一行提交状态说明并单独提交待拍板。

## 9. 结论

阶段 5B-1 后端（支柱一至四 + 接口 43→46 + 测试 + 回归 + 隔离冒烟 + 冻结资产核验）全部落盘并通过；
**停在独立复审前，未执行 `git commit` / `git push`**。

## 10. 独立复审收尾补丁（3 处）

独立复审整体通过，§7 的 12 条微调全部确认接受；封版提交前按最小改动完成以下 3 处收尾修正。
**本节改动仍未执行 `git commit` / `git push`**，且不触碰 `web/ui/` 与任何冻结资产。

### 10.1 多朝向最近吸附择近（`engine/solvers/feasibility.py`）

- `compute_feasibility_map()` 的 `allow_rotation_search=True` 分支去掉「命中首个朝向即 `break`」，
  改为遍历 `ALL_ROTATIONS_DEG` 中**全部其余朝向**，按 `(distanceM, rotationDeg, posX, posY)` 取最小者返回
  （`distanceM` 用返回体中的 4 位小数值，保证与响应字段一致、择近结果可复现）。
- 新增单测 `tests/test_feasibility.py::test_rotation_search_picks_nearest_across_all_rotations`：
  5.5 m 竖条厂房 + 东侧隔墙（`blocksRouting=True`），工位唯一端口局部坐标 `(0, -2)` 旋转 90° 落东侧、
  270° 落西侧，隔墙只截断东侧接入段。实测：

  | 朝向 | 绿格数 | 最近绿格 |
  | --- | --- | --- |
  | 0° / 180° | 0 | 无（触发旋转搜索） |
  | 90° | 12 | `(2.0, 16.0)`，距离 13.0 m（隔墙以北） |
  | 270° | 24 | `(2.0, 3.0)`，距离 0.0 m（当前摆放附近） |

  断言搜索返回 `rotationDeg == 270.0`、`distanceM == 0.0`、`rotated is True`；旧「首个命中」逻辑会返回 90°。
- 行为影响：同朝向无绿格且显式开启 `allowRotationSearch` 时，最多额外筛查 3 个朝向（不再提前 `break`）；
  `#45` 默认 `allowRotationSearch=false`，不进入新分支，200 ms 性能断言路径代码逐字未变。
  补丁后复测（当时机器有其他进程负载）：`role-asm-01` 为 91.087 / 92.835 / 105.917 ms（断言取两次较快值
  `< 200 ms`）；补丁前同一路径实测 63–129 ms，差异来自机器负载而非代码变更。

### 10.2 备选走廊新坐标端点自定义中文标签（`web/api/schemas.py` + `engine/solvers/pareto.py`）

- `CandidateCorridorNode` 新增 `label: str | None = Field(default=None, max_length=120)`，`extra="forbid"` 保持不变。
- `CorridorSpec` 新增 `from_label` / `to_label`（默认 `None`）；`validate_candidate_corridors()` 通过新增
  `_endpoint_label()` 读取端点标签（仅非空字符串生效，空白或非字符串一律视为未提供）。
- `apply_corridor_subset()` 新建坐标节点时使用 `自定义标签 or f"{spec.label}起点/终点"`；`nodeId` 端点与
  已按坐标缓存复用的节点不受影响（先建者标签生效）。
- 新增接口用例 `tests/test_api.py::test_pareto_accepts_custom_label_on_new_coordinate_endpoint`：
  两段窄门旁路共用新坐标端点 `(20.0, 9.5)`（位于门洞内、不穿墙），端点带 `"label": "北通道东口"`。
  实测：`#46` 返回 **202**（非 422）；两段走廊同时开启，`tvdActualPr = 2524.72 < 3160.0`；
  `#21` 采纳后落盘的 `layout_2d.json` 中**只新建 1 个节点**且 `label == "北通道东口"`（未被默认
  「窄门旁路西段终点」覆盖）。

### 10.3 穿墙报错文案去内部编号（`engine/solvers/pareto.py`）

- `validate_candidate_corridors()` 构造 `obstacle_names`（`obstacleId → displayName`，缺省回退 `obstacleId`），
  穿墙报错 `message` 改用中文 `displayName`。
- 实测文案：`走廊穿越了阻断通行的墙体或障碍：中央隔墙（北段）。`（此前直出 `obs-wall-north`）。
- `tests/test_pareto.py` 穿墙负例新增两条断言：`message` 不含 `"obs-"`，且含该障碍的中文 `displayName`
  （从布局动态读取，不硬编码名称）。
- 实现说明：障碍取 `item.get("obstacleId")`（与 `rt.blocking_obstacles` 同口径），避免畸形障碍缺字段时抛 `KeyError`。

### 10.4 最终回归与冻结资产核验

```
$ python -m ruff check engine web scripts tests
All checks passed!

$ python -m pytest -o addopts="" -q
........................................................................ [ 24%]
........................................................................ [ 48%]
........................................................................ [ 72%]
........................................................................ [ 96%]
...........                                                              [100%]
299 passed in 61.37s (0:01:01)
```

- 297 → **299**（新增 2 条：可行域择近 1 条 + 自定义标签接口 1 条），**0 failed / 0 error**。
- 冻结资产：基准 9 份 JSON SHA-256 零变动；`output/` 26 个文件零新增、零缺失、大小与 mtime 未变；
  `profiles/` 21 个 Schema SHA-256 零变动。
- `git status --short` 仍为本轮 14 个 5B-1 路径 + 既有未提交项（`GEMINI.md`、`docs/README.md`、
  `docs/hex/`、设计文档），**`docs/hex/` 全程未纳入**；本节未新增任何文件路径。
- **状态：独立复审通过 + 3 处收尾补丁完成，停在封版提交前，等待用户批准后按 14 个 5B-1 路径逐路径暂存提交。**
