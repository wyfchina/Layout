# 阶段 4B-1 验证留档：可选 Gurobi 后端、Hexaly Excel 编译器、回传权威复核与 3 个新 REST 接口

- 验证时间：2026-12-26（本地时间，UTC+8）
- 唯一设计依据：`docs/stage4b-advanced-solvers-and-excel-export-design.md`（v0.1）
- 执行环境：Windows + PowerShell；Python 3.12（`C:\Users\吴一帆\AppData\Local\Programs\Python\Python312\python.exe`，`PYTHONPATH=C:\AI\Layout`）；`gurobipy 12.0.0`（授权有效）、`ortools`、`openpyxl 3.1.5`、`pytest`、`ruff`
- 边界遵守：**未改动 `web/ui/`**、**未改动任何冻结资产**（`profiles/` 19 份 Schema、`cases/benchmarks/bm_mfg_wh_01/` 9 份 JSON、`docs/pdf/`、`data/raw/`、`docs/hex/`）、**未执行 `git commit` / `git push`**、测试与冒烟全部隔离到 `tmp_path` / `%TEMP%`、**未写入项目 `output/`**

---

## 一、新增 / 修改文件

### 新增

| 相对路径 | 说明 |
| --- | --- |
| `engine/solvers/gurobi_solver.py` | 可选 Gurobi 后端：`probe_gurobi()` 动态导入 + 哑模型验授权（进程内缓存）；`solve_qap_gurobi()` 按 `objectiveWeights.crossings` 自动分支（`>0` 线性化 MILP / `==0` 原生 MIQP），固定 `OutputFlag=0`、`Seed=42`、`Threads=max(0,int(threads))`、`MIPGap=0.0`，callback 响应 `cancel_event`，no-good 割取 Top-N，`finally: gp.dispose()` |
| `engine/exporters/hexaly_excel_exporter.py` | 6 页签求解工作簿编译器（内存字节流、零写盘）+ 54 个隐藏定义名注入 |
| `engine/parsers/hexaly_excel_importer.py` | 回传解析 + 阶段 1 权威复核（双路径读值、源指纹告警、两阶段落盘） |
| `web/api/routers/advanced_solvers.py` | 接口 #35 / #36 / #37 |
| `tests/test_gurobi_solver.py` | Gurobi 后端回归（11 项） |
| `tests/test_hexaly_excel.py` | 导出 / 回传回归（14 项） |
| `docs/evidence/stage4b1-verification.md` | 本留档（含复审收尾补丁记录） |

### 修改

| 相对路径 | 说明 |
| --- | --- |
| `engine/solvers/optimizer.py` | 新增 `_solve_mip_or_cp_sat(...)`；`optimize()` 增加 `mip_backend`（`auto`/`gurobi`/`ortools`）与 `gurobi_threads`；`qap_cp_sat` 始终走 CP-SAT；回退记 `backend: ortools_cp_sat_fallback` + `fallbackReason` |
| `web/api/schemas.py` | `OptimizeRequest` 增加 `mipBackend` / `gurobiThreads`；新增 `HexalyExportRequest` |
| `web/api/jobs.py` | `submit()` 记录 `mipBackend` / `gurobiThreads` 到 `request_payload`，`_run()` 透传给 `optimize()` |
| `web/api/routers/optimize.py` | `submit_optimize` 透传 `body.mipBackend` / `body.gurobiThreads` |
| `web/api/main.py` | 注册 `advanced_solvers.router`；描述改为「阶段 4B-1：37 个 REST 接口，全部计算复用阶段 1 确定性引擎。」 |
| `tests/test_api.py` | 路由清点 34 → 37（总 38 条）；扩充 #35–#37 正常与异常分支、`#18` 的 `mipBackend` 支持 |

---

## 二、回归结果

```powershell
Set-Location C:\AI\Layout; $env:PYTHONPATH='C:\AI\Layout'
& 'C:\Users\吴一帆\AppData\Local\Programs\Python\Python312\python.exe' -m pytest -o addopts="" -q
& 'C:\Users\吴一帆\AppData\Local\Programs\Python\Python312\python.exe' -m ruff check engine web scripts tests
```

- `pytest -o addopts="" -q`：**200 passed**（`pytest_exit=0`）
- `ruff check engine web scripts tests`：**All checks passed!**（`ruff_exit=0`）
- 分文件：`tests/test_gurobi_solver.py` + `tests/test_optimizer.py` 19 passed；`tests/test_hexaly_excel.py` 14 passed；`tests/test_api.py` 36 passed

---

## 三、任务 1：可选 Gurobi 后端

`probe_gurobi(refresh=True)` → `{"available": true, "version": "12.0.0", "reason": null}`；缺包路径由 `monkeypatch` 覆盖，返回 `GUROBI_NOT_INSTALLED`。

`solverMethod="qap_mip"` + `mip_backend="gurobi"`、`topN=1`、`threads=1`、`seed=42` 实测：

| 情景 | 分支 | 耗时(s) | status | bestBound | mipGap | nodeCount | TVD_actual(PR) | 代理分 | 权威分 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| s01_baseline | linearized_milp | 0.0803 | OPTIMAL | 5256.59 | 0.0 | 1 | 4218.725865914974 | 5260.5895852927515 | 5260.5895852927515 |
| s01_baseline | native_miqp（crossings=0） | 0.0227 | OPTIMAL | 5246.589585 | 0.0 | 1 | 4218.725865914974 | 5246.5895852927515 | 5246.5895852927515 |
| s02_improved | linearized_milp | 0.031 | OPTIMAL | 4129.507 | 0.0 | 1 | 3160.0 | 4135.506944444444 | 4135.506944444444 |
| s02_improved | native_miqp（crossings=0） | 0.0224 | OPTIMAL | 4117.506944 | 0.0 | 1 | 3160.0 | 4117.506944444444 | 4117.506944444444 |

- 起点黄金值：s01 `TVD_actual(PR)=4218.7259`、s02 `=3160.0`，均 `< 5s`、`mipGap ≈ 0`、含 `bestBound`。
- **代理分与阶段 1 权威复核分逐位相等**（两个分支、两个情景均 `proxy_score == objective["score"]`）。
- 两个分支的最优值均与**暴力枚举**（48 组合法指派）最小代理分一致。
- `solver_stats["backend"] == "gurobi"` 已在测试中强制断言（防止静默回退掩盖问题）。
- `monkeypatch` 令 `probe_gurobi` 返回不可用时，`mip_backend="auto"` 平稳回退 CP-SAT，记 `backend=ortools_cp_sat_fallback` + `fallbackReason=GUROBI_NOT_INSTALLED`，结果仍为 `TVD_actual(PR)=4218.7259`；`mip_backend="ortools"` 记 `EXPLICIT_ORTOOLS`；非法值抛 `ValueError`。
- `cancel_event` 预置时 `solve_qap_gurobi` 返回空解与空 `rounds`，`optimize()` 返回 `status="cancelled"`、`candidates=[]`。
- `gurobipy` **未写入任何依赖清单**，仅在函数体内动态 `import`。

---

## 四、任务 2：Hexaly 6 页签 Excel 编译器

- 6 个中文页签齐全且顺序正确：`1_高管看板与决策` / `2_流线算账明细` / `3_可行选项清单` / `4_预计算距离矩阵` / `5_可达与冲突底表` / `6_回传导入表`。
- 用 `zipfile + ElementTree` 直接解析最终 `.xlsx` 的 `xl/workbook.xml`：**54 个定义名全部 `localSheetId=0` + `hidden=1`**。
  - 固定值：`solver_eng=15`、`solver_ver=17`、`solver_typ=2`、`solver_lin=2`、`solver_ntr=2`、`solver_neg=1`、`hexaly_sur_limit=0`
  - 目标与决策区：`solver_opt='1_高管看板与决策'!$C$20`、`solver_adj='1_高管看板与决策'!$D$27:$D$29`
  - 时限：`solver_tim=30`（取 `solver_opt.timeLimitSec`）、`solver_mni=max(60, timeLimitSec)=60`；`timeLimitSec=120` / `maxNoImproveSec=45` 覆写已验证生效
  - 约束：`solver_num=14`，含全套 `solver_lhsK / solver_relK / solver_rhsK`；关系码覆盖 `1`(<=)、`3`(>=)、`4`(int)，即每工位显式上下界 + 整数约束 + 槽位互斥 + 两项汇总约束
- 槽位互斥：页签 1 K 列 `=COUNTIF($F$27:$F$29,$F27)`，并由 `solver_lhsK='…'!$K$27`、`solver_relK=1`、`solver_rhsK='…'!$C$40`（值 `1`）约束为 `<= 1`；汇总 `=SUMPRODUCT(($K$27:$K$29>1)*1)` 应为 0。
- 公式兼容性：全表公式无 `#REF!` / `#NAME?`，未使用 `XLOOKUP` / `LET` / `_xlfn`（仅 `INDEX` / `MATCH` / `COUNTIF` / `SUM` / `SUMPRODUCT` / `IF`）。
- 导出零写盘：导出接口与引擎入口均返回内存字节流（实测 19,441 字节）。

---

## 五、任务 3：Excel 回传与阶段 1 权威复核

- 门禁：非 `.xlsx` → `INVALID_EXTENSION`（400）；`> 10 MB` → `FILE_TOO_LARGE`（413）。
- 双路径读值：`6_回传导入表` 缓存值优先（`readPath=import_table`）；公式缓存为空时回退读页签 1 整数决策格 + 页签 3 还原（`readPath=decision_cells`，实测生效）。
- 往返实测（导出 → openpyxl 改决策格为最优索引 `{role-cnc-02:3, role-wash-01:1, role-asm-01:5}` → 回传 `dry_run=True`）：

| 情景 | readPath | TVD_actual(PR) | 混行/逆流冲突 | warnings |
| --- | --- | --- | --- | --- |
| s01_baseline | decision_cells | 4218.725865914974 | 7 | `[]` |
| s02_improved | decision_cells | 3160.0 | 9 | `[]` |

- 指标一律由 `evaluate_scenario()` + `compute_crossings()` 权威复算，**不采用 Excel 自算指标**。
- 篡改 `6_回传导入表` 的 `anchorSha256` → 产出 `warning: SOURCE_HASH_MISMATCH`（`details` 含 `anchorSha256`），不阻断复核。
- `dry_run=True` 零写盘（临时工作区目录未被创建）。
- `dry_run=False` 仅落盘 `workspaces_dir/<case_id>/scenarios/<newScenarioId>/`，强制 `authorityStatus=candidate_not_approved`、`temporalGroup=projected_suggestion`、`dataOrigin=simulation`，`scenario.yaml` 记录 `parentScenarioId` 与 `importSource: hexaly_excel`；落盘后重新 `load_case` + `evaluate_scenario` 复核；重名抛 `CaseConflictError`（接口 409）。
- 非法输入：越界选项序号 → `OPTION_INDEX_INVALID`；缺失可移动工位 → `ROLE_MISSING`；两工位占用同一槽位 → `DUPLICATE_SLOT`（均 422）。

---

## 六、任务 4：3 个新 REST 接口（业务接口 34 → 37）

- 路由清点：业务路由 **37** 条，含 `/api/health` 共 **38** 条；`app.description` 结尾为「37 个 REST 接口，全部计算复用阶段 1 确定性引擎。」
- `#35 GET /api/solvers/capabilities` → 200，返回 `cpSat` / `gurobi`（实时 `probe_gurobi()`）/ `localSearch` / `hexalyExcelExport`。
- `#36 POST /api/cases/{case_id}/scenarios/{scenario_id}/export/hexaly-excel` → 200 + `.xlsx` 二进制流（`Content-Disposition: attachment`）；缺 `solver_opt` 且无 `solverOptOverride` → `422 SOLVER_OPT_MISSING`；`solverOptOverride` 契约不通过 → `422 CONTRACT_VIOLATION`。
- `#37 POST /api/cases/{case_id}/scenarios/{scenario_id}/import/hexaly-excel`（multipart：`file` / `dryRun` / `newScenarioId?` / `scenarioName?` / `solverOptOverride?`）：非法扩展名 `400`、超 10 MB `413`、校验/契约失败 `422`、重名 `409 SCENARIO_ALREADY_EXISTS`、`dryRun=false` 成功 `201`。
- `#37` 的可选表单字段 `solverOptOverride`（JSON 字符串，复审收尾补丁）：用于源情景本身没有 `views/solver_opt.json` 的场景（如基准 s01）；非法 JSON 或非对象 → `400 INVALID_PARAMETER`；未通过 `solver_opt` 契约 → `422 CONTRACT_VIOLATION`；未传时沿用 `ref.scenario.view("solver_opt")`。已实测 s01 导出 → 改决策格 → 带 override 回传预检 `200`（`tvdActualPr=4218.725865914974`）与落盘 `201`（`newScenarioId=hexaly-api-s01`，`parentScenarioId=s01_baseline`）。
- `#18 POST .../optimize` 支持 `mipBackend`（`auto`/`gurobi`/`ortools`）与 `gurobiThreads`（0–64）；非法枚举或越界 → 422；任务行如实记录 `requestPayload.mipBackend` / `gurobiThreads`（接口响应按业务视角脱敏，不暴露请求载荷）。

---

## 七、隔离实启冒烟（`%TEMP%\layout-4b1-smoke`）

- 启动：`uvicorn web.api.main:app --host 127.0.0.1 --port 8765`，`LAYOUT_WORKSPACES_DIR` / `LAYOUT_DB_PATH` 指向临时目录；**未触碰既有 8000（uvicorn）与 5173（vite）服务**（冒烟前后均确认仍在监听）。
- 结果：
  - `/api/health` → 200；`/api/solvers/capabilities` → 200（`gurobi.available=true`，`version=12.0.0`）
  - 导出 s02 工作簿 → 200，19,441 字节，`content-type` 为 xlsx
  - 改决策格后回传 `dryRun=true` → 200，`readPath=decision_cells`，`tvdActualPr=3160.0`，冲突 9，`warnings=[]`
  - 回传 `dryRun=false` + `newScenarioId=smoke-hexaly-01` → 201，落盘 `…\workspaces\bm_mfg_wh_01\scenarios\smoke-hexaly-01\`，标记 `candidate_not_approved` / `projected_suggestion` / `simulation` / `importSource=hexaly_excel` / `parentScenarioId=s02_improved`
  - 同 ID 再次落盘 → 409 `SCENARIO_ALREADY_EXISTS`
- 收尾：进程已停止，临时目录已删除（`cleaned=True`）；项目 `output/` 文件数冒烟前后均为 11（零新增）。

---

## 八、冻结资产指纹核对（改动后）

`cases/benchmarks/bm_mfg_wh_01/` 共 **9 份 JSON**，SHA-256 与改动前一致（`tests/test_api.py` 黄金断言同时通过）：

| 文件 | SHA-256 |
| --- | --- |
| `anchors.json` | `6cdf741a854c6793a6651298a696922891752f4ee9eddc90d50030c27b603452` |
| `assumptions.json` | `5fff2a9d60501471255ad5c02fd7501823ce49198aa3018492f492b484cc7b48` |
| `scenarios/s01_baseline/views/blender_3d.json` | `3299330b081bf2493fea9f3f045989cb871427e31019398e224e3bab02058b56` |
| `scenarios/s01_baseline/views/heatmap_viz.json` | `9895fc5249d7637189dd46be063b1c5e21b949390bfe7082429501f287675779` |
| `scenarios/s01_baseline/views/layout_2d.json` | `ec0651712dc4a84f11cf3b0cd7b1c3c8772528a8c85f78dd7014a2dc3f8034bb` |
| `scenarios/s02_improved/views/heatmap_viz.json` | `9895fc5249d7637189dd46be063b1c5e21b949390bfe7082429501f287675779` |
| `scenarios/s02_improved/views/layout_2d.json` | `7a3ffbc4f940a0253361bb187789cd842bf4e8c865e690a6d28604f81a7fc600` |
| `scenarios/s02_improved/views/solver_opt.json` | `1142f6832a57b614b333ab02200daaab22d1ba377de5d5a286e2a4837185e391` |
| `scenarios/s03_fault_injection/views/layout_2d.json` | `50463ff81cdfaae43aa2875e5b075cc7d85d7425908cfb65f6e20f8700781157` |

`profiles/`、`docs/pdf/`、`data/raw/`、`docs/hex/`、`web/ui/` 本阶段零改动。

---

## 九、偏差项与待办（未静默修改）

> 复审裁决（2026-12-26）：第 3、4 项直接认可；第 1、2 项已按最小改动收口，见下。

1. **~~#37 未提供 `solverOptOverride`~~（已收口）**：原设计 §5 的回传入参只有 `file` / `dryRun` / `newScenarioId?` / `scenarioName?`，导致 s01（无 `views/solver_opt.json`）经接口回传必然 `422 SOLVER_OPT_MISSING`。现已增加可选表单字段 `solverOptOverride`（JSON 字符串），非法 JSON `400 INVALID_PARAMETER`、契约不通过 `422 CONTRACT_VIOLATION`，未传时行为与原先完全一致（沿用情景自带 `solver_opt`）。该字段属**超出设计 §5 的接口面扩展**，已按复审裁决实施。
2. **~~引擎层 ID 正则与接口层不一致~~（已收口）**：`hexaly_excel_importer._ID_RE` 已统一为 `^[a-zA-Z0-9_-]{1,64}$`（不含点号），与 `web/api/deps.py` 的 `ID_PATTERN` 一致；`INVALID_SCENARIO_ID` 报错文案同步去掉「点」。
3. **`qap_mip` 默认行为变化（设计要求）**：`mip_backend="auto"` 现在有授权即走 Gurobi，因此 `tests/test_optimizer.py::test_all_methods_agree_on_top3[qap_mip]` 由 CP-SAT 改为 Gurobi 实测；Top-3 指派与目标分与 CP-SAT 完全一致，**未改动任何断言**。`qap_cp_sat` 仍始终走 CP-SAT。
4. **s01 导出工作簿的初始决策格本身不可行**：起点当前位置不在候选集时取首个可行选项，s01 初始为 `{cnc-02:1, wash-01:1, asm-01:1}`，其中两个工位落在同一槽位，页签 1 约束检查区会显示违规 > 0；需用户求解后回传（页签 1「使用与防热启动提示」已说明）。属设计行为，非缺陷。
5. **未提交项**：`docs/README.md`（阶段 3 条目 v0.3→v0.4，用户已批准修改）、`GEMINI.md`、`docs/stage4b-advanced-solvers-and-excel-export-design.md`（未跟踪）、以及本阶段全部代码与测试均**未提交未推送**，等待独立复审。`docs/hex/`（2 个 xlsx）按约定继续排除。
6. **前端未接入**：#35–#37 暂无 `web/ui/` 入口，按阶段划分留给 4B-2。

---

## 十、复审收尾极小补丁（2026-12-26，2 小项）

范围：仅 `web/api/routers/advanced_solvers.py`、`engine/parsers/hexaly_excel_importer.py`、`tests/test_api.py` 与本留档；**不动 `web/ui/` 与冻结资产，未执行 git commit / push**。

1. **`#37` 增加可选表单字段 `solverOptOverride`**（JSON 字符串）：
   - 非空时 `json.loads` 解析，非法 JSON 或非对象 → `400 INVALID_PARAMETER`；
   - `validate_view(parsed, "solver_opt", ref.package.anchors, root_path="solverOptOverride")` 不通过 → `422 CONTRACT_VIOLATION`；
   - 解析后的对象作为 `solver_opt` 传入 `import_hexaly_workbook()`；未传或空串时沿用 `ref.scenario.view("solver_opt")`（行为与补丁前完全一致）。
2. **引擎层 ID 正则对齐**：`_ID_RE` 由 `^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$` 改为 `^[a-zA-Z0-9_-]{1,64}$`，与 `web/api/deps.py` 的 `ID_PATTERN` 一致（不含点号）；`INVALID_SCENARIO_ID` 文案同步。
3. **新增接口测试** `tests/test_api.py::test_hexaly_import_accepts_solver_opt_override_for_scenario_without_view`：
   - 用 s02 配置导出 **s01** 工作簿 → 改决策格为最优索引 → 带 `solverOptOverride` 回传预检 `200`（`readPath=decision_cells`、`warnings=[]`、`tvdActualPr=4218.725865914974`、零写盘）；
   - 落盘 `201`（`newScenarioId=hexaly-api-s01`、`authorityStatus=candidate_not_approved`、`parentScenarioId=s01_baseline`）；
   - 非法 JSON `{不是 JSON` → `400 INVALID_PARAMETER`；非对象 `[1, 2, 3]` → `400 INVALID_PARAMETER`；契约不通过（多字段）→ `422 CONTRACT_VIOLATION`；
   - 断言只读基准 9 份 JSON 指纹零变动。
4. **回归**：`pytest -o addopts="" -q` → **200 passed**（较主体 199 增 1）；`ruff check engine web scripts tests` → **All checks passed!**
