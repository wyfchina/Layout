# 阶段 5A–6A 第三方审计整改收口验证留档

- 仓库：`C:\AI\Layout`（`github.com/wyfchina/Layout.git`，分支 `main`）
- 基线：`HEAD = 27a24526cbe1d6a4928dddb4e5c4f5334be20f99`（= `origin/main`，阶段 6A-2 独立复审通过后的状态）
- 本轮范围：独立第三方审计检出的 **4 项 P1 重要缺陷 + 6 项 P2 改进项** 一次性收口，补齐防回归单测与隔离 `1440×900` 端到端复测
- 本轮**未执行 `git commit` / `git push`**（停在独立复审前），未改动 `profiles/`、`cases/benchmarks/`、`docs/pdf/`、`data/raw/`、`docs/hex/`、`package.json`、`pyproject.toml`，未污染项目 `output/`
- 留档时间：2026-12-27（UTC+8）

---

## 1. 结论摘要

| 维度 | 结果 |
| --- | --- |
| 10 项整改（4×P1 + 6×P2） | 全部落地，其中 9 项实测通过，**P2-02 的「完整 HTTP 中位数 < 200 ms」未达标**（见 §5、§8） |
| 后端回归 | `ruff check engine web scripts tests` = All checks passed；`pytest -o addopts="" -q` = **369 passed in 97.37s**（基线 358，**+11**） |
| 前端三件套 | `npx tsc --noEmit` exit 0；`npm test -- --run` = **286 passed / 10 files**（基线 276，**+10**，`utils/stage6a.test.ts` 51 例）；`npm run build` exit 0 |
| 静态扫描 | `#hex` 实际调用 **0**；原生弹窗（`alert/confirm/prompt`）实际调用 **0**（各 1 处文本命中均为「禁止性注释」） |
| 隔离 `1440×900` 端到端 | 最终轮 **17 / 18 PASS**（唯一 FAIL = P2-02b，如实保留） |
| 冻结资产（74 行基线） | **TOTAL=74 / CHANGED=0 / MISSING=0** |
| 隔离环境 | 进程已停，端口 `8019 / 5199 / 9345 / 9346` 全部 FREE，临时工作区/DB/下载目录/Edge profile/临时探针全部删除 |

---

## 2. 交付物清单（相对仓库根目录）

代码（未提交，工作区 `M`）：

- `engine/parsers/actual_logistics.py` — P1-01 全计划/同范围双口径 + 覆盖率 + 部分抽样告警
- `engine/adapters/simio_bridge.py` — P1-02 来源指纹绑定、P1-03 写盘与落库跨存储回滚、P1-04 空驶双字段
- `engine/solvers/realistic_logistics.py` — P1-04 空驶周期累计 + 单趟字段
- `engine/solvers/feasibility.py` — P2-02 热循环优化
- `web/api/routers/optimize.py` — P1-02 `#23` 顶层 `simioStale` / `simioCalibrationStatus`
- `web/api/jobs.py` — P2-03 Pareto 摘要字段透出
- `web/ui/src/api/types.ts`、`web/ui/src/utils/stage6a.ts`、`web/ui/src/utils/stage6a.test.ts`
- `web/ui/src/components/ActualComparePanel.tsx`（P1-01）、`RealisticLogisticsPanel.tsx`（P1-04）、`SimioBridgeDialog.tsx`（P1-02 / P2-04 / P2-06）、`FromToMatrixPanel.tsx`（P2-01）、`ParetoPanel.tsx`（P2-03 / P2-04）、`DxfExportDialog.tsx`（P2-04）、`AdoptCandidateDialog.tsx`（P2-04）
- `web/ui/src/pages/OptimizePage.tsx`（P1-02）、`web/ui/src/store/useWorkbench.ts`（P2-05）、`web/ui/src/styles/app.css`（P2-05 + 本轮新增下拉层级修复）
- `docs/stage6a-realistic-logistics-and-simio-bridge-design.md` — §2.2/§3.2/§4.1/§4.2/§4.3/§6 随代码同步

测试（未提交）：

- `tests/test_actual_logistics.py`、`tests/test_realistic_logistics.py`、`tests/test_simio_bridge.py`、`tests/test_api.py`

证据（本轮新增）：

- `docs/evidence/stage5a-6a-audit-closure.md`（本文件）
- `docs/evidence/stage5a-6a-audit-closure-results.json`（最终轮 E2E 原始 18 条记录）
- `docs/evidence/stage5a-6a-audit-closure-shots/`（10 张，见 §6）

---

## 3. P1 必修正项逐条证据

### P1-01 实际物流对账统一全计划与同范围两套距离口径

- **实现**：`engine/parsers/actual_logistics.py` 独立计算
  - 全计划客观总距 `fullPlannedTotalDistanceM`（遍历全部可达 `planned_pairs`，沿用计划设备与端口寻路，同步补齐所有计划路线涉及的通道段 `edge_planned`，不再遗漏未出现在实际台账中的计划车次）；
  - 已覆盖同范围计划总距 `coveredPlannedTotalDistanceM`、实际总距 `actualTotalDistanceM`、同范围偏差 `coveredDistanceDeltaPct`、全量偏差 `fullDistanceDeltaPct`；
  - 覆盖率 `plannedPairCount` / `coveredPlannedPairCount` / `plannedRouteCoveragePct` / `plannedTripsCoveragePct` / `isPartialSample`，覆盖率 < 100% 时自动追加中文告警「当前台账仅覆盖部分计划路线（覆盖率 X%），全量总距与同范围对比口径已分别列示」；
  - 兼容键保留：`distance.plannedTotalDistanceM` 修正为**全计划总距**、`distance.distanceDeltaPct` 对应**全量偏差**，同对象内附带同范围字段。
- **前端**：`ActualComparePanel.tsx` + `utils/stage6a.ts`（`distanceDualView` / `fullPlanDistanceText` / `coveredCompareText`）并排呈现「全计划总距 vs 实际总距」与「已覆盖路线同范围对比（计划 X m vs 实际 Y m，覆盖率 Z%）」+ 黄色「部分抽样台账」徽标。
- **单测**：`tests/test_actual_logistics.py` 新增 4 组回归（单条台账 / 缺失多条计划路线 / 设备变化 / 全覆盖台账）。
- **实测（单条台账：收货月台→原料货架区 40 趟）**：
  - 全计划总距 **6,090.0 m** vs 实际总距 **480.0 m** → 全量偏差 **−92.12%**；
  - 同范围计划 **240.0 m** vs 实际 **480.0 m** → 同范围偏差 **+100.0%**；
  - 覆盖率 `plannedRouteCoveragePct = 9.09%`、`plannedTripsCoveragePct = 7.69%`，`isPartialSample = true`，页面出现「部分抽样台账」徽标与同范围对比行；
  - 页面**未出现**「全计划 240.0」误渲染（即 1 条抽样记录的计划距离不会被当作全厂总计划距离展示为 +100%）。
- **证据**：`docs/evidence/stage5a-6a-audit-closure-shots/02-actual-compare-dual.png`

### P1-02 Simio 仿真来源指纹保留与跨页面过期状态统一

- **实现**：
  - `engine/adapters/simio_bridge.py::import_simio_results()` 落库 `simio_runs` 时，若回传文件携带 `inputHashes`（`anchorSha256` / `layout2dViewSha256`），绑定指纹（`anchor_sha256` / `layout_sha256`）**记录回传源指纹**，不再用当前布局哈希覆写；payload 分别记录 `sourceInputHashes`、`importedAtHashes`、`hasSourceHashMismatch`；仅当回传包未携带 `inputHashes` 时回退记录当前哈希并在 `warnings` 提示「回传包未含来源指纹，按当前布局绑定」。
  - `web/api/routers/optimize.py` `#23 POST /api/cases/{case_id}/scenarios/{scenario_id}/congestion` 读取 `store.latest_simio_run()`，结合当前情景实时 `input_hashes` 判定 `simioStale`，并在响应体顶层附带 `simioCalibrationStatus`（`calibrated` | `stale` | `none`）与 `simioStale`；既有 `hasDesSim` / `assumptions` 字段与阶段 3 全部既有测试不受影响。
  - 前端 `OptimizePage.tsx` / `SimioBridgeDialog.tsx`：仅当 `hasDesSim && !isUnapprovedAssumption && !simioStale` 显示绿色「已由仿真参数校准」；`simioStale === true` 显示黄色「仿真参数基于旧版布局（待重跑仿真）」+ 提示条，与对比页状态一致。
- **`engine/solvers/sensitivity.py`：经核对无需改动** —— 过期判定完全由 `simio_bridge` 的绑定指纹与 `#10` / `#23` 的当前哈希比对承担，敏感性模块不参与来源指纹判定。
- **单测**：`tests/test_simio_bridge.py`、`tests/test_api.py` 新增回归（布局 A 导出写回 → 改布局 B → `#10` `isStale=true` 且 `#23` `simioStale=true` → **把布局 A 旧包重新提交给布局 B** → `#10` 仍 `isStale=true`、`#23` 仍 `simioStale=true`，绝不洗白）。
- **实测**：布局 A 指纹 `ec0651712dc4a84f11cf3b0cd7b1c3c8772528a8c85f78dd7014a2dc3f8034bb`，布局 B（`role-wh-raw` `posX` 12 → 12.5）指纹 `f9e1cb974331490b5819e0626d010cb3977a4a9fe6909f2fbbae2a666a51ab0a`；旧包（`peakFactor 1.35`、`aisleCapacities[0].edgeId=e-ws-wm`、`equipmentReliability[0].equipmentId=eqp-forklift-2t`、`replicationCount 10`、来源指纹取布局 A）导入布局 B：
  - 预检提示来源指纹不一致 → 确认写回后 Toast「仿真校准已写回草稿；来源指纹与当前布局不一致，已标记为待重跑仿真」；
  - 拥堵页签显示黄色「仿真参数基于旧版布局（待重跑仿真）」，**无**绿色「已由仿真参数校准」；
  - 对比页 `#10` 同样判定过期 —— 旧包重提**未洗白**。
- **证据**：`docs/evidence/stage5a-6a-audit-closure-shots/03-simio-import-source-mismatch.png`、`04-congestion-stale.png`、`05-compare-stale.png`

### P1-03 Simio 写盘与 SQLite 落库跨存储失败自动回滚

- **实现**：`engine/adapters/simio_bridge.py` 写回 `views/des_sim.json` 前读取原文件字节 `previous_bytes: bytes | None`，原子写入后把 `store.save_simio_run(...)` 置于 `try/except Exception`：落库抛异常时，原文件不存在则删除刚写入的文件，原文件存在则原子写回 `previous_bytes` 恢复原状，随后重新抛出原异常。
- **单测**：`tests/test_simio_bridge.py` 2 组故障注入 ——
  ① 原无 `des_sim.json` + `save_simio_run` 抛 `sqlite3.OperationalError` → 断言异常抛出且磁盘上 `des_sim.json` **不存在**；
  ② 原有旧 `des_sim.json`（`peakFactor=1.2`）+ `save_simio_run` 抛错 → 断言磁盘文件**完整回滚为原内容（`peakFactor=1.2`）**。
- **实测**：随 `pytest` 全量回归通过。

### P1-04 真实搬运明细统一重车与空驶累计距离口径

- **实现**：`engine/solvers/realistic_logistics.py`
  - `loadedDistanceM` = 周期累计重车距离（`effective_trips × loaded_leg_distance_m`，不变）；
  - `emptyDistanceM` 统一修正为**周期累计空驶距离**（`empty_trips × empty_leg_distance_m`），保证所有可达流线 `sum(emptyDistanceM) == realistic.tvdEmptyM`；
  - 新增显式单趟字段 `loadedLegDistanceM` / `emptyLegDistanceM`；
  - `engine/adapters/simio_bridge.py::_demand_rows()` 的 Simio 需求表同时透出 `emptyLegDistanceM`（单趟回程）与 `emptyDistanceM`（周期累计），避免误用。
- **前端**：`RealisticLogisticsPanel.tsx` 表头改为「重车总距 m」「空驶总距 m」（与顶部汇总卡同为周期累计口径），工程视角附加单趟回程距离。
- **单测**：`tests/test_realistic_logistics.py` 新增断言 —— `Q=1050, U=100, loadFactor=0.75, emptyReturnRatio=1.0` 时 `loadedDistanceM == 168.0`、`emptyDistanceM == 168.0`、`emptyLegDistanceM == 12.0`；基准算例下所有流线 `sum(emptyDistanceM) == pytest.approx(realistic["tvdEmptyM"], abs=1e-4)`。
- **实测**：隔离 E2E 页面流线明细「空驶总距」13 行求和 **4073.5** == 顶部卡片「空驶」**4073.5**（diff = 0，0 行跳过）。
- **证据**：`docs/evidence/stage5a-6a-audit-closure-shots/01-realistic-empty-sum.png`

---

## 4. P2 改进项逐条证据

### P2-01 From-To 矩阵共享影响提示

`web/ui/src/components/FromToMatrixPanel.tsx` 顶部说明与两阶段预检确认卡明确提示：「更新起止频次将写入案例级搬运需求，同步影响同案例下的其他草稿情景，并使相关草稿的既有治理签认与仿真校准进入过期状态」。随前端构建与 E2E 走查通过。

### P2-02 可行域性能优化（后端计算达标 / 完整 HTTP 未达标）

- **实现**：`engine/solvers/feasibility.py` 优化 `SpatialContext` 与 `screen_placement()` 热循环 —— 预计算该工位各旋转角下的局部相对轮廓点与端口局部偏移（每格仅做 `(px + x, py + y)` 平移，消除每格 `dict(base)` + `math.cos/sin` + `to_points` 重复开销）；矩形厂房边界走纯 AABB 极速判定；通道最近节点预存元组列表免字典迭代；`_clearance_needs_exact` 双侧包络剔除。
- **等价性**：与 `git show HEAD:` 副本逐格比对 23 组合（旋转角 × 步长 × 净空）**全一致，0 处差异**（计数同为 14 可行 / 14 警告 / 997 不可行，41×25 = 1025 格）。
- **实测（`bm_mfg_wh_01` `role-cnc-02`，40×24 m，1 m 步长，连续 7 次）**：

| 口径 | 7 次实测 (ms) | 中位数 | 基线 |
| --- | --- | --- | --- |
| 后端 `elapsedMs` | 55.814 / 88.54 / 86.637 / 72.801 / 80.556 / 100.084 / 86.638 | **86.637 ms** | 292.163 ms |
| 完整 HTTP | 202.76 / 281.34 / 296.13 / 257.11 / 293.81 / 341.89 / 332.75 | **293.81 ms** | — |

- **未达标说明**：完整 HTTP 中位数 293.81 ms > 200 ms。对照测量（`GET /api/cases/{id}/scenarios/{sid}`，不含可行域计算）中位数 **226.68 ms**、`/api/health` 中位数 ≈ **15.6 ms**，可行域响应载荷 168,431 B、对照端点载荷 25,358 B —— 证明固定开销来自案例包加载与评估结果序列化，与热循环优化无关。是否继续压降固定开销属超出本轮「改动最小」范围的决策，**待拍板**（见 §8）。

### P2-03 Pareto 扫描摘要字段补全

- **实现**：`web/api/jobs.py::job_view()` 透出 `budgetLevels`、`maxOpenCorridors`、`maxInvestment`、`paretoMetric`（来自 `result`，缺失时回退 `request`）；`web/ui/src/components/ParetoPanel.tsx` 对缺失字段显示「—」而非误渲染为「0 条」。
- **单测**：`tests/test_api.py` 新增断言 —— `#19 GET /api/jobs/{job_id}` 对 Pareto 任务必须返回非空的 `budgetLevels`、`maxOpenCorridors`、`maxInvestment`。
- **实测**：页面显示「预算档位 0 / 75 / 150 / 225 / 300」「最多同时开启走廊 **1 条**」「最大可投入 **300 元**」。
- **证据**：`docs/evidence/stage5a-6a-audit-closure-shots/06-pareto-summary.png`

### P2-04 业务视角残余技术标识清零

- `DxfExportDialog.tsx` / `SimioBridgeDialog.tsx`：默认业务视角下载成功 Toast 改为中文「已开始下载分层 DXF 图纸」「已开始下载 Simio 仿真数据包」，不再直出 `bm_mfg_wh_01-s01_baseline-*.dxf/xlsx` 类英文编号文件名；工程视角可附文件名。
- `AdoptCandidateDialog.tsx`：默认业务视角不渲染技术编号输入框（`#adopt-scenario-id` 数量 = 0），仍按既有规则自动生成合法 `newScenarioId` 传给后端；仅工程视角显示并允许自定义。页面出现说明「草稿编号由系统自动生成，无需填写（切到工程视角可查看或自定义）。」，业务字段 `#adopt-scenario-name` / `#adopt-scenario-desc` 保留。
- `ParetoPanel.tsx`：底部「工程视角：全部预算档位点与原始求解统计」`<details>` 仅 `isEngineering === true` 时渲染；业务视角无 `<details>`、无 `ortools_cp_sat` 原始串。
- **实测**：DXF 弹窗内技术串命中 0；Simio 导出 Toast 无文件名。
- **证据**：`docs/evidence/stage5a-6a-audit-closure-shots/07-adopt-business-view.png`、`09-simio-export-toast.png`

### P2-05 Toast 防连续堆叠遮挡

- **实现**：`web/ui/src/store/useWorkbench.ts` 限制 `toasts` 队列最多保留 **2 条**，同类/同文案去重替换；`web/ui/src/styles/app.css` `.toaster` 改为右上紧凑条（`top: 52px; right: 16px; left: auto; transform: none; max-width: 360px; pointer-events: none`，仅 `.toast` 自身 `pointer-events: auto`）。
- **实测**：
  - 连续 3 次导出（每次 ≈ 1.82 s）后 Toast 仅 **1 条**「已开始下载分层 DXF 图纸」；
  - Toast rect `(1224, 52, 200×34.75)`；弹窗标题 `(517, 76, 139×21.75)`、图种区 `(517, 192, 406×140.75)` → **overlaps = []**（标题与首行选项区零遮挡）；关闭后重新打开弹窗再次测量同样零遮挡。
- **证据**：`docs/evidence/stage5a-6a-audit-closure-shots/08-toast-no-occlusion.png`、`08b-toast-no-occlusion-reopen.png`

### P2-06 Simio Excel 交付边界诚实说明

`web/ui/src/components/SimioBridgeDialog.tsx` 导出说明改为：「6 页签中文 Excel 工作簿包含工位清单、真实避障站间距离矩阵、搬运需求与设备参数，适合快速建模与人工复核；如需完整通道节点/边拓扑与通道编号（用于精细重建路网及结果回传），请配套导出标准 JSON 数据包」，并附「交付边界」提示条；不再声称 Excel 内含完整通道拓扑图。E2E 页面文本命中确认。

---

## 5. 全量回归与静态扫描

| 项目 | 命令 | 结果 |
| --- | --- | --- |
| 后端静态 | `python -m ruff check engine web scripts tests` | All checks passed |
| 后端单测 | `python -m pytest -o addopts="" -q`（`PYTHONPATH=C:\AI\Layout`，Python 3.12） | **369 passed in 97.37s**（基线 358，+11） |
| 前端类型 | `npx tsc --noEmit` | exit 0 |
| 前端单测 | `npm test -- --run` | **286 passed / 10 files**（基线 276，+10；`utils/stage6a.test.ts` 51 例） |
| 前端构建 | `npm run build` | exit 0 |
| 静态扫描 `#hex` | 源码扫描 | 实际调用 **0**（唯一文本命中为 `utils/stage6a.ts` 内「零 #hex」的禁止性注释） |
| 原生弹窗 | `alert(` / `confirm(` / `prompt(` 扫描 | 实际调用 **0**（唯一文本命中为 `DxfImportDialog.tsx` 内「禁用原生 window.alert / confirm / prompt」的禁止性注释） |

---

## 6. 隔离 `1440×900` 端到端复测（最终轮 17 / 18）

隔离配方：后端 `uvicorn web.api.main:app --host 127.0.0.1 --port 8019`（`LAYOUT_WORKSPACES_DIR` / `LAYOUT_DB_PATH` 指向临时目录），前端 `serve.mjs` 静态托管 `web/ui/dist` + `/api` 代理（5199），headless Edge CDP 9345（调试 9346）驱动自写零依赖脚本。夹具：草稿 `audit_draft_a`（P1-01 / P1-04 / P2-05）、`audit_draft_b`（P1-02 过期）、`audit_draft_pareto`（P2-03 / P2-04）；布局 A 包从只读 `s01_baseline` 导出以保证可重复运行；P1-01 单条台账 `actual-single.csv`（UTF-8 BOM + CRLF）。

| 编号 | 检查项 | 实测 | 结论 |
| --- | --- | --- | --- |
| P1-04 | 明细「空驶总距」求和 == 顶部「空驶」 | 4073.5 vs 4073.5，13 行，diff 0 | PASS |
| P1-01 | 双口径 + 部分抽样 | 全计划 6,090.0 / 实际 480.0 / −92.12% / 同范围 240.0 / 徽标与覆盖率 9.09%·7.69%，无「全计划 240.0」 | PASS |
| P1-02a | 导入预检提示来源指纹不一致 | 命中 | PASS |
| P1-02b | 写回 Toast 标注待重跑 | 「仿真校准已写回草稿；来源指纹与当前布局不一致，已标记为待重跑仿真」 | PASS |
| P1-02c | 拥堵页签黄色过期且无绿色校准 | 命中黄色，无绿色 | PASS |
| P1-02d | 对比页同样过期（旧包重提不洗白） | 命中 | PASS |
| P2-03 | Pareto 摘要 + 业务视角无工程折叠 | 0/75/150/225/300、走廊 1 条、300 元；无 `<details>`、无 `ortools_cp_sat` | PASS |
| P2-04a | 采纳弹窗业务视角零技术编号输入 | `#adopt-scenario-id` = 0，自动生成说明命中，业务字段 2 | PASS |
| P2-05a | 连续 3 次导出 Toast 不堆叠 | 仅 1 条中文 Toast | PASS |
| P2-04b | DXF 弹窗无内部编号/英文技术串 | 命中 0 | PASS |
| P2-05b | Toast 不遮挡弹窗标题与图种区 | overlaps = [] | PASS |
| P2-05c | 关闭后重开弹窗仍零遮挡 | overlaps = [] | PASS |
| P2-06 | Simio 导出说明含诚实边界 | 命中「交付边界」与「请配套导出标准 JSON 数据包」 | PASS |
| P2-04c | Simio Toast 业务视角无文件名 | 「已开始下载 Simio 仿真数据包」 | PASS |
| P2-02a | 后端 `elapsedMs` 中位数 | 86.637 ms（基线 292.163） | PASS |
| P2-02b | 完整 HTTP 中位数 < 200 ms | 293.81 ms | **FAIL（未达标，如实保留）** |

> 说明：驱动共跑 5 轮，前 4 轮暴露的问题（「按钮在折叠线以下点不中」「Escape 关不掉 Radix 弹窗」「下拉项被屏外隐藏元素匹配」「采纳弹窗断言把业务字段算成技术编号」「Simio 导出入口在拥堵页签」）均为**驱动侧修正**，未改业务代码；唯一一处业务侧修正见 §7。

原始记录：`docs/evidence/stage5a-6a-audit-closure-results.json`。

截图（`docs/evidence/stage5a-6a-audit-closure-shots/`）：

1. `01-realistic-empty-sum.png`
2. `02-actual-compare-dual.png`
3. `03-simio-import-source-mismatch.png`
4. `04-congestion-stale.png`
5. `05-compare-stale.png`
6. `06-pareto-summary.png`
7. `07-adopt-business-view.png`
8. `08-toast-no-occlusion.png`
9. `08b-toast-no-occlusion-reopen.png`
10. `09-simio-export-toast.png`

---

## 7. 审计外新增修复（隔离复测发现）

P2-05 将 Toast 移到右上（`top: 52px; right: 16px; z-index: 60`，`.toast` 自身 `pointer-events: auto`）后，右上角 Toast 会覆盖已展开的 TopBar 下拉菜单（`.dropdown-menu` 原 `z-index: 40`）并**拦截菜单项点击** —— 现象为「3 次导出后关闭再重新打开 DXF 弹窗失败」。用独立调试脚本（无 Toast 时可正常重开）确认为 Toast 拦截而非应用缺陷后，做 **1 行 CSS 修复**：`web/ui/src/styles/app.css` 中 `.dropdown-menu` 的 `z-index` 由 `40` 改为 `70`（附中文注释）。修复后重跑前端三件套全绿，最终轮 E2E 的 P2-05c 由 FAIL 转 PASS。

---

## 8. 残留与待拍板

1. **P2-02b「完整 HTTP 中位数 < 200 ms」未达标**（实测 293.81 ms）。对照端点 `GET /api/cases/{id}/scenarios/{sid}` 中位数 226.68 ms、`/api/health` ≈ 15.6 ms、可行域载荷 168,431 B，证明固定开销来自案例包加载与评估序列化，与热循环优化无关。是否继续压降固定开销（案例包加载 / 评估序列化 / 载荷裁剪）属超出本轮「改动最小」范围的决策，**需用户拍板**。
2. **P1-01 覆盖率分母口径**：`plannedPairCount` 取「全部可达计划对」（本例 11），为实现选择，已在 docstring 说明；如需改口径需用户拍板。
3. **P2-02 优化前后对照**：后端计算中位数 292.163 → 86.637 ms（−70.4%）；完整 HTTP 未见同比例下降（见第 1 条）。

---

## 9. 既有断言改动点名（未静默修改）

本轮按「禁止静默改断言」要求，逐条点名 3 处对**既有**测试断言的修改：

1. `tests/test_api.py::test_stage6a1_actual_template_and_compare` —— 距离口径由单一计划总距改为全计划 / 同范围双口径断言（P1-01）。
2. `tests/test_realistic_logistics.py::test_empty_hours_exclude_pickup_dropoff_time` —— 空驶小时计算改用单趟字段 `emptyLegDistanceM`（P1-04）。
3. `tests/test_simio_bridge.py::test_package_with_realistic_appends_empty_trips` —— 空驶距离断言由单趟改为周期累计口径（P1-04）。

---

## 10. 冻结资产、禁改路径与隔离清理

- 冻结基线 `%TEMP%\layout-6a1-freeze-before.txt`（74 行 `相对路径\t大小\tSHA256`）本轮核验：**TOTAL=74 / CHANGED=0 / MISSING=0**。
- 未改动：`profiles/`、`cases/benchmarks/`、`docs/pdf/`、`data/raw/`、`docs/hex/`（用户自有未跟踪目录）、`package.json`、`pyproject.toml`。
- 项目 `output/` 未污染：`output/layout.db` 时间戳仍为 `2026/12/27 12:42:36`（早于本轮全部 E2E 与回归）。
- 隔离环境清理：进程已停；端口 `8019 / 5199 / 9345 / 9346` 全部 **FREE**；临时目录（含 workspaces / layout.db / downloads / edge-profile / edge-profile-dbg / 驱动脚本 / 夹具 / 日志 / 截图）已整体删除；系统临时目录内 27 个本任务探针脚本（`probe_*.py`、`feasibility_head.py`、`layout_*probe*.py`）已删除；按 `--user-data-dir` 匹配确认无本任务遗留的 headless Edge 进程。
- 保留：冻结基线文件（后续阶段复用）。
- 本轮**未执行 `git commit` / `git push`**；工作区状态见 §11。

---

## 11. 工作区状态（`git status --short`，未提交）

```
 M docs/stage6a-realistic-logistics-and-simio-bridge-design.md
 M engine/adapters/simio_bridge.py
 M engine/parsers/actual_logistics.py
 M engine/solvers/feasibility.py
 M engine/solvers/realistic_logistics.py
 M tests/test_actual_logistics.py
 M tests/test_api.py
 M tests/test_realistic_logistics.py
 M tests/test_simio_bridge.py
 M web/api/jobs.py
 M web/api/routers/optimize.py
 M web/ui/src/api/types.ts
 M web/ui/src/components/ActualComparePanel.tsx
 M web/ui/src/components/AdoptCandidateDialog.tsx
 M web/ui/src/components/DxfExportDialog.tsx
 M web/ui/src/components/FromToMatrixPanel.tsx
 M web/ui/src/components/ParetoPanel.tsx
 M web/ui/src/components/RealisticLogisticsPanel.tsx
 M web/ui/src/components/SimioBridgeDialog.tsx
 M web/ui/src/pages/OptimizePage.tsx
 M web/ui/src/store/useWorkbench.ts
 M web/ui/src/styles/app.css
 M web/ui/src/utils/stage6a.test.ts
 M web/ui/src/utils/stage6a.ts
?? docs/evidence/stage5a-6a-audit-closure-shots/
?? docs/hex/
```

（另新增未跟踪：`docs/evidence/stage5a-6a-audit-closure.md`（本文件）、`docs/evidence/stage5a-6a-audit-closure-results.json`；`docs/hex/` 为用户自有，**禁止纳入任何提交**。）

---

## 12. 体验收尾补丁（封版前，全站纯中文文件选择控件）

> 本节为 5A–6A 审计整改复审通过后、封版提交前的**极小体验补丁**留档。范围仅限前端文件选择控件：不动后端、不动冻结资产、不新增 npm 依赖；**本轮仍未执行 `git commit` / `git push`**。原计划的「Simio 显性入口」已由用户取消，本轮不涉及。

### 12.1 改动内容

- 新建 `web/ui/src/components/FilePickerField.tsx`（未跟踪新文件）：
  - 原生 `<input type="file">` 仅作系统文件框触发器：`style={{ display: 'none' }}` + `tabIndex={-1}` + `aria-hidden="true"`，不产生任何可见文案，英文浏览器下也不会出现浏览器原生的英文控件文案；
  - 显式中文按钮（默认文案「选择文件」、默认样式 `btn btn-sm`）是唯一入口，点击后由程序触发 `input.click()`；
  - 已选文件名或中文占位「未选择文件」渲染为独立非点击 `<span className="file-picker-name">`；
  - 字段标题渲染为普通 `<span className="field-label">`（**不使用 `<label htmlFor>`**），点击标题或文件名文字均不会弹出系统文件框；
  - `id` / `data-testid` / `inputRef` 透传，既有测试定位与「清除文件」动作不变。
- 全站 8 处原生控件统一替换（保留全部既有 id）：
  `ActualComparePanel.tsx`（`actual-file`）、`SimioBridgeDialog.tsx`（`simio-import-file`）、`DxfImportDialog.tsx`（`dxf-import-file` + 本地映射 JSON）、`HexalyImportDialog.tsx`（`hexaly-import-file`）、`CaseAuthoringDialogs.tsx`（`import-excel-file` / `import-cdm-file`）、`FloorplanDialog.tsx`（`floorplan-file`）。
- `web/ui/src/styles/app.css`：`.field label` 规则扩为 `.field label, .field-label`；新增 `.file-picker` / `.file-picker-row` / `.file-picker-name`。
- 3 处必要的小行为调整（非功能性改动）：
  1. 8 处字段标题由 `<label>` 改为 `<span>`；
  2. `ActualComparePanel` 移除原「已选：xxx」重复提示（文件名已由控件内 span 展示）；
  3. 新增两个仅用于显示文件名的状态：`DxfImportDialog` 的 `mappingFileName`（`reset()` 清空、`handleLocalMappingFile` 写入）、`FloorplanDialog` 的 `pickedName`（该处上传后立即清空 `event.target.value`，需独立记住文件名）。

### 12.2 回归与静态扫描（补丁落地后）

| 项 | 结果 |
| --- | --- |
| `npx tsc --noEmit` | exit 0 |
| `npm test -- --run` | **286 passed / 10 files**（与审计轮基线一致，本轮未新增单测） |
| `npm run build` | exit 0（`web/ui/dist` 已刷新，供隔离静态托管） |
| `#hex` 实际调用 | **0**（3 处文本命中均为禁止性注释） |
| 原生弹窗（`alert/confirm/prompt`）实际调用 | **0**（同上） |
| 源码 `type="file"` | 仅剩 `FilePickerField.tsx` 自身 1 处；`htmlFor` 指向文件输入的 label = **0** |

### 12.3 隔离 `1440×900` 实测（英文语言浏览器）

环境：隔离后端 `127.0.0.1:8019`（`PYTHONPATH=C:\AI\Layout`、独立 `LAYOUT_WORKSPACES_DIR` / `LAYOUT_DB_PATH`）+ 零依赖静态托管 `127.0.0.1:5199`（托管 `web/ui/dist`、代理 `/api`）+ headless Edge（`--lang=en-US --accept-lang=en-US,en`，CDP `9345`，`Emulation.setDeviceMetricsOverride` 固定 `1440×900`）。实测浏览器环境：`navigator.language = en-US`、`navigator.languages = en-US`、视口 `1440×900`。

判定手段：CDP `Page.setInterceptFileChooserDialog({enabled:true})` + 监听 `Page.fileChooserOpened`；真实鼠标事件点击（`Input.dispatchMouseEvent`）；文件注入用 `DOM.setFileInputFiles`（对 `display:none` 的 input 仍有效）。

| 断言 | 结果 |
| --- | --- |
| 「计划实际对账」页显示「选择文件」+「未选择文件」 | **PASS**（文件输入 1 个、可见文件输入 **0**、零 `Choose File` / `No file chosen`） |
| 点击「未选择文件」不触发系统文件框 | **PASS**（`fileChooserOpened` 计数 0 → 0） |
| 点击「选择文件」触发系统文件框（证明拦截器生效） | **PASS**（计数 0 → 1） |
| 选中后控件内显示文件名 | **PASS**（`actual-single.csv`） |
| P1-01 双口径与部分抽样复验 | **PASS**（全计划 6,090.0 m vs 实际 480.0 m、−92.12%；已覆盖路线同范围 240.0 m vs 480.0 m、+100.00%；路线覆盖率 9.09%、车次覆盖率 7.69%；计划/实际周期车次 260.0 / 40.0（−84.62%）；「部分抽样台账」徽标；无「全计划 240.0」误渲染） |
| Simio 导入弹窗纯中文控件 + 点击文件名不弹框 | **PASS**（计数 1 → 1） |
| P1-02 来源指纹不一致提示 | **PASS**（「来源指纹与当前布局不一致」+「待重跑仿真」，旧包未被洗白为「已校准」） |
| 其余 5 处控件巡检（案例导入 Excel / CDM_UNS、DXF 图纸 + 本地映射、Hexaly 回传、底图上传） | **PASS**（全部：可见文件输入 0、零英文原生文案、均显示「选择文件」+「未选择文件」；底图上传弹窗另做补充实测，点击文件名不弹框、点击按钮弹框均 PASS） |
| 汇总 | 驱动断言 **13 / 13 PASS** + 底图上传弹窗补充实测 **PASS** |

夹具复现（与审计轮同名截图保持一致）：草稿 `audit_draft_a`（基线原样，布局 A 指纹 `ec0651712dc4a84f11cf3b0cd7b1c3c8772528a8c85f78dd7014a2dc3f8034bb`）、`audit_draft_b`（`role-wh-raw` 的 `posX` 12 → 12.5，布局 B 指纹 `f9e1cb974331490b5819e0626d010cb3977a4a9fe6909f2fbbae2a666a51ab0a`）；单条台账 `actual-single.csv`（UTF-8 BOM + CRLF，「收货月台 → 原料货架区」40 趟，数据来源「实际业务记录」）；Simio 旧包 `simio-import-old-A.json`（`inputHashes` 取布局 A、`desSim.peakFactor = 1.35`、`aisleCapacities[0].edgeId = e-ws-wm`、`equipmentReliability[0].equipmentId = eqp-forklift-2t`、`replicationCount = 10`）。REST 预检与 UI 实测数值一致（`isPartialSample = true`、`valid = true`、`hasSourceHashMismatch = true`）。

### 12.4 同名重截截图（相对仓库根目录）

- `docs/evidence/stage5a-6a-audit-closure-shots/02-actual-compare-dual.png` — 「计划实际对账」双口径 + 部分抽样（控件已为中文「选择文件」+ 文件名）
- `docs/evidence/stage5a-6a-audit-closure-shots/03-simio-import-source-mismatch.png` — Simio 预检：校验通过 + 「来源指纹与当前布局不一致 / 待重跑仿真」（控件已为中文「选择文件」+ 文件名）

### 12.5 冻结资产、隔离清理与工作区状态

- 冻结基线 `%TEMP%\layout-6a1-freeze-before.txt`（74 行）本轮核验：**TOTAL=74 / CHANGED=0 / MISSING=0**。
- 隔离进程（`8019` / `5199` / headless Edge CDP `9345`）已停止，端口 `8019 / 5199 / 9345 / 9346` 全部 **FREE**，无本任务遗留进程；临时目录 `%TEMP%\layout-fp-audit`（workspaces / layout.db / downloads / edge-profile / 驱动脚本 / 夹具 / 日志）已整体删除；冻结基线文件保留供后续阶段复用。
- 项目 `output/` 未污染：`output/layout.db` 时间戳仍为 `2026/12/27 12:42:36`。
- 未改动：`profiles/`、`cases/benchmarks/`、`docs/pdf/`、`data/raw/`、`docs/hex/`（用户自有，禁止纳入任何提交）、`package.json`、`pyproject.toml`。
- 本轮**未执行 `git commit` / `git push`**：`HEAD = origin/main = 27a24526cbe1d6a4928dddb4e5c4f5334be20f99`；工作区 **28 `M` + 5 `??`**（§11 记录的 24 `M` + 3 `??` 已过时，本轮新增 `M`：`web/ui/src/components/CaseAuthoringDialogs.tsx`、`DxfImportDialog.tsx`、`FloorplanDialog.tsx`、`HexalyImportDialog.tsx`；新增未跟踪：`web/ui/src/components/FilePickerField.tsx`）。
