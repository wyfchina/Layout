# 阶段 2A 验证证据：FastAPI 后端服务 + 交互式 2D Web 工作台核心闭环

- 验证日期：2026-12-25
- 运行环境：Windows 本地 PC + PowerShell；Python 3.12（`C:\Users\吴一帆\AppData\Local\Programs\Python\Python312\python.exe`，已装 fastapi / uvicorn / pydantic / httpx / pytest / ruff）
- 前端工具链实测：Node **v22.23.2** / npm **10.9.8**（与任务指令所称 v26.14.0 / 11.21.3 不一致），registry 为 `https://registry.npmmirror.com/`
- 基准算例：`cases/benchmarks/bm_mfg_wh_01`（只读，验证全程未改动）
- 硬约束遵守情况：未改动 `profiles/`、`cases/benchmarks/bm_mfg_wh_01/`、`docs/pdf/`、`data/raw/` 与已冻结的 `profiles/schemas/bundles/calculation_receipt.schema.json`；后端直接复用阶段 1 `engine/` 纯函数，未重复实现寻路或指标逻辑；运行产物与草稿统一落 `output/`
- 交付状态：**本轮未做任何 git 提交**（仓库 HEAD 仍为 `1cb410f`；`git status --porcelain` 仅列出本轮新增的未跟踪文件，无已跟踪文件被修改；`web/ui/node_modules` 与 `web/ui/dist` 已被 `.gitignore` 覆盖）

## 1. 后端接口（14 项，共 15 条路由）

| # | 接口 | 方法 | 实测 |
| :--- | :--- | :--- | :--- |
| 1 | `/api/health` | GET | 200 `{"status":"ok","engineVersion":"0.1.0","caseCount":1}` |
| 2 | `/api/cases` | GET | 200，合并只读基准/示例与可写工作区，逐情景带 `isReadOnly` |
| 3 | `/api/cases/{case_id}` | GET | 200，返回 `caseMeta` / `anchors` / `assumptions` / `scenarios[]` |
| 4 | `/api/cases/{case_id}/validate` | POST | 200 `{valid:true, issueCount:0}` |
| 5 | `/api/cases/{case_id}/scenarios/{scenario_id}` | GET | 200，返回元数据、`views` 与完整 `evaluation`（`receipt` / `flows` / `edgeLoads` / `heatmapSummary` / `warnings`） |
| 6 | `.../evaluate` | POST | 200，顶层 `isDraftPreview:true` + `changedRoleIds`，**不写磁盘、不写 SQLite** |
| 7 | `.../clone` | POST | 201，强制 `authorityStatus=candidate_not_approved`、`temporalGroup=projected_suggestion` |
| 8 | `.../views/layout_2d` | PUT | 只读基准 403 `FORBIDDEN_READONLY_BENCHMARK`；写前过 `validate_view`，失败 422；成功后落盘 + 评估 + 写 `output/layout.db` |
| 9 | `.../views/heatmap_viz` | PUT | 只读基准 403；落盘后仅 `heatmapViewSha256` 变化 |
| 10 | `/api/cases/{case_id}/compare` | POST | 200，直接透传 `evaluator.compare()`（含 `isEligibleForRanking` / `compareRankPrPct` / `paybackYears` / `deltaVsBaseline` / `edgeLoads` / `heatmapSummary`） |
| 11 | `/api/cases/{case_id}/receipts`、`/api/receipts/{receipt_id}` | GET | 200，SQLite 行（snake_case）与单条回执 JSON |
| 12 | `/api/cases/{case_id}/export/html` | GET | 200 `text/html` + `Content-Disposition: attachment`，复用 `report_exporter.render_html()` |
| 13 | `.../elements/station` | POST | 只读基准 403；草稿工作区新增工位（`role-draft-NN`），写前同时过 `validate_anchors()` 与 `validate_view()` |
| 14 | `.../elements/flow` | POST | 只读基准 403；新增草稿流线（`flow-draft-NN`），写前过 `validate_anchors()` 并重算评估 |

路径参数（`case_id` / `scenario_id` / `newScenarioId`）统一按 `^[a-zA-Z0-9_-]{1,64}$` 校验，错误信封统一为 `{errorCode, message, issues[]}`；CORS 仅放行 `http://localhost:5173` 与 `http://127.0.0.1:5173`。

## 2. 后端回归测试

```powershell
$env:PYTHONPATH='C:\AI\Layout'
& 'C:\Users\吴一帆\AppData\Local\Programs\Python\Python312\python.exe' -m pytest -q
# → 65 passed，退出码 0（阶段 1 的 53 条 + tests/test_api.py 12 条）
```

`tests/test_api.py`（FastAPI `TestClient` + `tmp_path` 隔离工作区与 SQLite，`app.dependency_overrides[get_settings]` 注入 `Settings`）：

| 测试 | 校验内容 |
| :--- | :--- |
| `test_health_and_case_listing` | 健康检查、案例列表（基准 `isReadOnly=true`、`hasWorkspace=false`、`scenarioCount=3`） |
| `test_case_detail_and_validate` | 案例详情三情景、权威状态、契约校验 0 问题 |
| `test_scenario_read_matches_golden_values` | s01 `tvdActualPr=5840.0`、通道效率 `61.20176459250079`、年化成本 `103204.86111111112`、flows 13 / edgeLoads 13 / heatmapSummary 8；`e-door` 净宽 1.8 m、50.0 车次且全为 `manual_cart`、无叉车；s02 `3160.0`；s03 `flow-pr-07` 不可达、违约 3 条 |
| `test_readonly_benchmark_rejects_all_writes` | 只读基准 4 类写入（PUT layout_2d / PUT heatmap_viz / POST station / POST flow）全部 403 `FORBIDDEN_READONLY_BENCHMARK`，基准 9 份 JSON SHA-256 不变 |
| `test_clone_evaluate_put_persists_and_stores_receipt` | clone → 拖动 evaluate（磁盘字节与回执表均无变化）→ PUT 落盘；预览哈希 == 落盘哈希；回执入库且可按 `scenarioId` 过滤 |
| `test_layout_2d_contract_violations_return_422` | 注入未知字段 → 422 `VIEW_FIELD_NOT_ALLOWED`；注入权威属性 `ratedSpeedMps` → 422 `AUTHORITY_LEAK_TO_VIEW`；门禁未过时磁盘保持原样 |
| `test_heatmap_put_only_changes_heatmap_hash` | `anchorSha256` 与 `layout2dViewSha256` 不变，仅 `heatmapViewSha256` 变化，指标不变 |
| `test_add_station_and_flow_elements` | 新增工位/流线通过双校验并强制 `candidate_not_approved` + `projected_suggestion`；类型必填缺失 → 422 `CONTRACT_VIOLATION`（磁盘不变）；悬空端点 → 422 `DANGLING_ROLE_REF` |
| `test_compare_passthrough_and_persist` | s01 `isEligibleForRanking=false` 且 `compareRankPrPct=None`；s02 `100.0`%、`paybackYears=14.83261802575104`；s03 `paybackYears=None`、`annualOpexSaving=None`；`persistReport` 写入 1 条对比记录 |
| `test_export_html_report` | HTML 导出为附件，含报告标题；`scenarioIds` 过滤生效 |
| `test_error_envelopes_and_path_guard` | 400 `INVALID_PATH_PARAM`（含空格、65 字符）、404 `CASE_NOT_FOUND` / `SCENARIO_NOT_FOUND`、400 `INVALID_PARAMETER`、路径穿越 `../evil` 被拦截且未落盘、409 `SCENARIO_ALREADY_EXISTS` |
| `test_benchmark_json_hashes_unchanged_after_all_writes` | 全部写入用例跑完后，基准 9 份 JSON 的 SHA-256 仍与阶段 0/1 黄金表一致（如 `anchors.json=6cdf741a…`、`s01_baseline/views/layout_2d.json=ec065171…`） |

## 3. 静态检查

```powershell
& 'C:\Users\吴一帆\AppData\Local\Programs\Python\Python312\python.exe' -m ruff check engine web scripts tests
# → All checks passed!（0 错误，退出码 0）
```

## 4. 前端单测与构建

```powershell
Set-Location 'C:\AI\Layout\web\ui'
npm test        # → 1 passed file / 12 passed tests（src/utils/coords.test.ts）
npm run build   # → tsc --noEmit 0 错误 + vite build 通过
```

- 坐标单源封装 `src/utils/coords.ts` 的 12 条 Vitest 用例覆盖：`worldToScreen` / `screenToWorld` 往返、Y 轴屏幕向下翻转、`rotationDeg = 90°` 逆时针旋转**无镜像翻转**、端口随旋转变换、适应画布居中、缩放锚点不动、0.5 m 吸附。
- 构建产物：`dist/index.html` 0.41 kB、`dist/assets/index-*.css` 27.94 kB（gzip 5.79 kB）、`dist/assets/index-*.js` 362.40 kB（gzip 114.90 kB），2337 modules，耗时约 0.85 s。
- 已装依赖：react 18.3.1、zustand 5.1.1、lucide-react 1.96.0、vite 8.4.6、typescript 7.1.2、vitest 5.1.2、@radix-ui/react-{dropdown-menu,context-menu,dialog,alert-dialog,tabs,tooltip,popover,toast}；TypeScript `strict: true` + `noUnusedLocals` / `noUnusedParameters`。
- 前端硬约束自检：全站 `window.alert` / `window.confirm` / `window.prompt` 出现 **0 处**；组件内不写死色值（一律 `var(--…)`）；前端不计算或估算 TVD / 效率 / 工时 / OPEX / 回收期 / 违约判定，KPI 与违约全部读后端回执（`edgeLoads` / `heatmapSummary` 着色、测距、走廊 `lengthM` 属纯几何）。

## 5. 实启探测（uvicorn）

```powershell
$env:PYTHONPATH='C:\AI\Layout'
Start-Process -FilePath 'C:\Users\吴一帆\AppData\Local\Programs\Python\Python312\python.exe' `
  -ArgumentList '-m','uvicorn','web.api.main:app','--host','127.0.0.1','--port','8019' -PassThru -WindowStyle Hidden
```

| 探测 | 结果 |
| :--- | :--- |
| `GET /api/health` | 200 `{"status":"ok","engineVersion":"0.1.0","caseCount":1}` |
| `GET /api/cases/bm_mfg_wh_01/scenarios/s01_baseline` | 200（25358 字节） |
| `GET /api/cases` | 200 |

探测完成后 `Stop-Process` 正常退出，进程已确认终止。

## 6. 浏览器实跑冒烟（真实前端 + 真实后端）

Vite dev（5173）+ uvicorn（8000），工作区与 SQLite 通过 `LAYOUT_WORKSPACES_DIR` / `LAYOUT_DB_PATH` 指向 `%TEMP%\layout-smoke`（验证后已删除），**项目 `output/` 未被污染**（`output/workspaces` 不存在，`output/layout.db` 修改时间未变）。

| 环节 | 实测结果 |
| :--- | :--- |
| 首屏 | KPI 卡「实际搬运总距离 5,840.0 m/日 / 通道利用效率 61.20% / 年化运行成本 103,205 元/年 / 硬约束阻断 1 条 · 预警 1 条 · 断路 0 条」，与阶段 1 黄金数值一致；`svg.layout-svg` 内 347 个节点 |
| 画布 7 层 | 1 m 网格（5 m 粗线 + 坐标刻度）、2 处隔墙、`e-door`「1.8m 窄门」徽标、8 个工位中文名、2 处净距标注（`2.00m < 4.0m`、`5.10m < 6.0m`）、图例与坐标读数 |
| 底部抽屉 | 流线 13 条 / 不可达 0 条 / 走廊 13 条 / 障碍 2 处 / 对比情景 3 个 |
| 诊断抽屉（`D`） | 2 张规则卡：硬约束阻断「安全净距不足 清洗与热处理区、精密三坐标检验区 2.00 m / 4.00 m」；预警「CNC 精加工区、精密三坐标检验区 5.10 m / 6.00 m」；业务视角三段式中文，工程折叠块默认收起 |
| 克隆为草稿 | 默认 ID `s01_baseline-draft`（重复时自动去重为 `s01_baseline-draft-02`），状态「草稿 · 已保存」，情景类型「候选方案」、权威「候选未批准」、时间组「推演建议」、来源「草稿工作区（可写）」；对比情景由 3 变 5 |
| 拖拽实时重算 | 拖动未锁定工位 `role-cnc-01`（12 → 19）后经 150 ms 防抖 + `AbortController` 调 `POST .../evaluate`：KPI 立即刷新为「6,190.0 m/日（草稿预览 · 未落盘）/ 57.23% / 104,420 元/年 / 硬约束 2 条」，状态「草稿 · 有未保存改动」，属性栏坐标同步，撤回按钮可用 |
| 撤回 / 重做 | `Ctrl+Z` 回到 x=12、KPI 回到 5,840.0；`Ctrl+Y` 回到 x=19、KPI 6,190.0 |
| 保存落盘 | `Ctrl+S` 后状态「草稿 · 已保存」，KPI 副标题「较基线 +5.99%」，toast「已保存草稿布局并写入计算回执」；磁盘核对 `posX=19`、`layout2dViewSha256=33d61337f2087951dc4111c484fd93476be9acd17544844c609005456a3ffb18`；`GET /api/cases/bm_mfg_wh_01/receipts` 返回 1 行 `rcpt-20261225-9a60a2fd29f3 \| s01_baseline-draft-02` |
| 控制台 | 0 warning / 0 error |

## 7. 验证过程中发现并修复的 4 处

1. 克隆成功后未刷新多方案对比（对比表仍只有 3 行）→ store 追加 `await get().refreshComparison()`。
2. `setPointerCapture` 在合成指针事件下抛错会中断拖拽 → 工位拖拽与平移两处加 `try/catch`。
3. 属性栏「数据来源」在未选中情景时误显示「草稿工作区（可写）」→ `scenario` 为空时显示「—」。
4. 克隆弹窗 JSX 闭合标签错误（`tsc` 报错）→ 已修正。

## 8. 已知限制与遗留

1. **Node / npm 版本与任务指令不一致**：实测 v22.23.2 / 10.9.8（指令为 v26.14.0 / 11.21.3）；TypeScript 装到 7.1.2、vite 8.4.6、vitest 5.1.2。如需严格对齐指令版本，需先升级 Node 后重跑 `npm test` / `npm run build`。
2. **未做像素级视觉核对**：冒烟浏览器视口报告 0×0，截图不可用，视觉对齐只完成 DOM 层与数值级核对（类名、令牌、结构、KPI 数值），未与 `assets/layout-workbench-prototype.html` 做截图比对。
3. **请求体校验失败返回 422 `CONTRACT_VIOLATION`**（而非 400），为满足 `docs/web-workbench-design.md` §7.2 的口径选择。
4. `pyproject.toml` 未补 `fastapi` / `uvicorn` / `pydantic` / `httpx` 依赖（未决，属最小改动范围判断）。
5. 阶段 2B 留项：删除工位/流线（需同步主锚点，当前以 toast 提示「阶段 2B 开放」）、画布 SVG 导出（SVG 用 CSS 变量着色，独立文件需内联令牌）、5 个模块页正式内容、属性栏对流线/障碍的编辑。
6. `useWorkbench` 的 `cursor` / `setCursor` 字段目前未被画布使用（画布改用 DOM ref 直写坐标读数）；`LeftRail` 的 Radix `Dialog.Content` 未加 `aria-describedby={undefined}`（本轮实跑未见控制台告警）。
7. 阶段 1 遗留口径未变：s03 的 `annualOpex` 仍按可达集合保留在回执中（口径不完整，HTML 已注明）；`deltaTotalIntensity` 在本基准恒为 0；`metrics.sum_by_category` 的 `only_reachable` 分支语义可疑（未改）。

## 9. 复现命令

```powershell
Set-Location 'C:\AI\Layout'
$py = 'C:\Users\吴一帆\AppData\Local\Programs\Python\Python312\python.exe'
$env:PYTHONPATH = 'C:\AI\Layout'

& $py -m pytest -q                                  # 65 passed
& $py -m ruff check engine web scripts tests        # All checks passed!
& $py -m uvicorn web.api.main:app --host 127.0.0.1 --port 8000   # 后端
Set-Location 'C:\AI\Layout\web\ui'; npm run dev                   # 前端（5173，/api 代理到 8000）
```

隔离验证（不污染 `output/`）可在启动 uvicorn 前设置 `$env:LAYOUT_WORKSPACES_DIR` 与 `$env:LAYOUT_DB_PATH` 指向临时目录。
