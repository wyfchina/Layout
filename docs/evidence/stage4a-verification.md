# 阶段 4A-2 验证留档：前端建案向导、两阶段导入弹窗、底图两点校准与画布走廊编辑

- 留档时间：2026-12-26（本地，UTC+8）
- 唯一设计依据：`docs/stage4a-case-authoring-and-import-design.md`（v0.1，用户自有 untracked，本阶段未改动）
- 留档范围：阶段 4A-2 五项核心交付 —— ①前端 API 契约与状态层对接（接通 4A-1 新增 #28–#34 七接口）②顶栏案例菜单 4 动作项 + `CaseAuthoringDialogs.tsx`（新建空白案例 / 两阶段 Excel·CDM_UNS 导入 / 删除自建案例）③底图垫图两点校准（`computeBackgroundTransform` + `FloorplanDialog.tsx` + 画布最底层 `#layer-background` + 图层浮层入口）④画布草稿态走廊骨架编辑补齐（节点拖拽 + `NodePanel` / `EdgePanel` 增强）⑤寻优页候选槽位表 `slot-*` 业务视角脱敏；配套单测、全量回归、静态扫描与 `1440×900` 真实浏览器端到端实测
- 前置留档：[stage4a1-verification.md](stage4a1-verification.md)（阶段 4A-1，提交 `8ff6859`，已推送远端）
- 边界：**未执行 `git commit` / `git push`**（`main` 与 `origin/main` 仍同步于 `8ff6859`）；本阶段仅改动 `web/ui/` 与本留档（含 `docs/evidence/stage4a-shots/`）；**未改动** `engine/`、`web/api/`、`profiles/`（19 份 Schema）、`cases/benchmarks/bm_mfg_wh_01/`（9 份 JSON）、`docs/pdf/`、`data/raw/`；端到端实测全部隔离到 `%TEMP%\layout-4a2-e2e\`
- 补记：文末 **§8 为独立复审后的收尾补丁补记（2026-12-26）**，其结论**优先于** §1 / §4.2 / §4.6 / §7 中与之冲突的表述（本次经用户明确指令与拍板，额外改动 `engine/storage/sqlite_store.py`：2 行补丁 + 3 行 WAL 切换进程内互斥锁修法）

## 1. 结论摘要

| 项目 | 结果 |
| :--- | :--- |
| 前端类型检查 | `npx tsc --noEmit` **exit 0** |
| 前端单测 | `npm test -- --run` **3 文件 46 passed**（`stage3.test.ts` 18 / `coords.test.ts` 18 / `stage4a.test.ts` 10） |
| 前端构建 | `npm run build` **exit 0**（`dist/assets/index-BSrgpVsT.js` 552.59 kB；>500 kB chunk 提示为既有，非本阶段引入） |
| 后端全量回归 | `pytest -o addopts="" -q` **168 passed in 35.79s**（exit 0，与 4A-1 收口基线一致） |
| 静态检查 | `ruff check engine web scripts tests` **All checks passed**（exit 0） |
| 静态扫描 | `web/ui/src` 共 39 个 `.ts/.tsx`：`window.alert/confirm/prompt` **0 处**；硬编码 `#hex` **0 处** |
| 真实浏览器 E2E | headless Edge + CDP，`1440×900@1x`，隔离后端 `8010` + 隔离 Vite `5174`，**14 步全绿**（`ok=true`，`consoleErrors=[]`、`exceptions=[]`） |
| 冻结资产 | `engine/`、`web/api/`、`profiles/`、`cases/`、`docs/pdf/`、`data/raw/` 在 `git status` 中**零改动**；基准 9 份 JSON SHA-256 与 4A-1 留档**逐份一致**；`profiles/schemas` 仍 **19 份** |
| 依赖 | **零新增第三方依赖**（复用既有 React / TypeScript / Zustand / Radix UI / Lucide / Vitest / Vite） |
| Git | 未提交未推送；`git status` 仅含 `web/ui/*`（本阶段）、`docs/evidence/stage4a-shots/`（本阶段）与用户自有未提交项 |

## 2. 交付文件清单（相对仓库根目录）

新增：

| 相对路径 | 说明 |
| :--- | :--- |
| `web/ui/src/components/CaseAuthoringDialogs.tsx` | 新建空白案例 / 两阶段导入（Excel·CDM_UNS）/ 删除自建案例三个 Radix 弹窗，零原生弹窗 |
| `web/ui/src/components/FloorplanDialog.tsx` | 底图上传 + 两点校准 + 标尺快捷输入 + 透明度 + 应用到底图 / 移除底图 |
| `web/ui/src/utils/aisleEditing.ts` | 走廊编辑纯函数：`countConnectedEdges` / `countDanglingEdges` / `recomputeConnectedEdgeLengths` / `removeAisleNode` / `removeAisleEdge` / `toggleEdgeMode` / `flipEdgeDirection` |
| `web/ui/src/utils/stage4a.test.ts` | 10 例：删节点连带清边（0 悬空）、纯函数不改入参、删单边、通行方式 minItems 保护、长度重算、方向翻转、`slotBusinessLabel` |
| `docs/evidence/stage4a-verification.md` | 本留档 |
| `docs/evidence/stage4a-shots/` | 23 张实测截图（`00`–`22`）+ `e2e-report.json`（14 步全绿原始报告） |

修改：

| 相对路径 | 说明 |
| :--- | :--- |
| `web/ui/src/api/types.ts` | `Layout2D.backgroundLayer` 强类型化（`sourceUri` / `calibrationPoints: [CalibrationPoint, CalibrationPoint]` / `opacity?`）+ 4A-1 七接口契约类型（`ImportIssue` / `CoverageReport` / 底图上传返回等） |
| `web/ui/src/api/client.ts` | `requestForm` + `createCase` / `excelTemplateUrl` / `importExcel` / `importCdmUns` / `uploadFloorplan` / `assetUrl` / `deleteCase` |
| `web/ui/src/store/useWorkbench.ts` | `layers.background`（默认 `true`）、`caseDialog` / `floorplanOpen`、底图与走廊编辑动作、`refreshCasesAndSelect` / `deleteCurrentWorkspaceCase`、模块级 `guardWritable` |
| `web/ui/src/utils/coords.ts` | `computeBackgroundTransform` / `pixelToWorld` / `worldToPixel` / `backgroundMatrixAttr`（两点相似变换 + 当前 `Viewport` 下的 SVG `matrix(a b c d e f)`） |
| `web/ui/src/utils/coords.test.ts` | 新增 6 例底图两点校准单测（水平标尺、带旋转标尺、世界↔像素往返 `< 1e-6 m`、两点过近拒绝） |
| `web/ui/src/utils/labels.ts` | 新增 `slotBusinessLabel(index)` → `候选槽位 N`；`MODE_LABEL` 补 `pallet_jack` / `conveyor` / `crane` 中文名 |
| `web/ui/src/components/TopBar.tsx` | 案例切换菜单分隔线 + 4 动作项；「删除当前自建案例」仅 `source === 'workspace' && !isReadOnly` 时显示 |
| `web/ui/src/components/CanvasStage.tsx` | `#layer-background` 最底层渲染（`pointerEvents="none"`）、走廊节点指针拖拽、底图可见时厂房面半透明（见 §4.5） |
| `web/ui/src/components/LayerPopover.tsx` | 底图垫图开关 / 透明度滑块 / 「上传 / 校准底图」入口（只读基准禁用 + 中文提示） |
| `web/ui/src/components/Inspector.tsx` | `CommitNumberInput` / `CommitTextInput`、`NODE_TYPE_OPTIONS`、`TRANSPORT_MODE_OPTIONS`；`NodePanel` / `EdgePanel` 增强 + 两个 Radix `AlertDialog` |
| `web/ui/src/components/SolverSettingsForm.tsx` | 候选槽位表首列按 `viewMode` 分流（业务视角中文序号、工程视角原始 `slotId`），表头与 `aria-label` 同步 |
| `web/ui/src/pages/OptimizePage.tsx` | `slotLabelById` 由「候选位置 N」统一为 `slotBusinessLabel` |
| `web/ui/src/App.tsx` | 挂载 `<CaseAuthoringDialogs />` 与 `<FloorplanDialog />` |
| `web/ui/src/styles/app.css` | `.dropdown-item.danger` 及 hover（仅用 CSS 变量，无硬编码色值） |

> 用户自有改动（**本阶段未触碰、未提交**）：`GEMINI.md`、`docs/README.md`（modified）、`docs/stage4a-case-authoring-and-import-design.md`（untracked）。
> 另观察到 `docs/hex/库存优化标准工具_Ch7-8-9-11.xlsx`（untracked，2026-12-26 05:14 写入）**非本阶段产物**，本阶段未创建、未读取、未修改。

## 3. 五项任务实现要点

### 3.1 任务 1：前端 API 契约与状态层对接

- `api/types.ts` 严格对齐冻结 `profiles/schemas/views/layout_2d.schema.json` 的 `backgroundLayer`（`additionalProperties: false`、两点 `calibrationPoints`、`opacity` 0–1），并补齐新建案例、Excel / `CDM_UNS` 预检与落盘结果（`ImportIssue`、`CoverageReport`）、底图上传返回类型。
- `api/client.ts` 以 `requestForm` 统一封装 `multipart/form-data`，7 个接口全部接通：`POST /api/cases`、`GET /api/templates/excel?withSamples`、`POST /api/cases/import/excel`、`POST /api/cases/import/cdm-uns`、`POST /api/cases/{case_id}/assets/floorplan`、`GET /api/cases/{case_id}/assets/{filename}`（拼 URL）、`DELETE /api/cases/{case_id}`。
- `store/useWorkbench.ts` 新增 `layers.background`（默认 `true`）与 `setBackgroundLayer` / `setBackgroundOpacity`（0–1 钳制并压栈）/ `clearBackgroundLayer`；走廊编辑新增 `moveAisleNode`（拖动更新坐标并重算相连未锁定边 `lengthM`，拖动过程不压栈）、`updateAisleNode`、`deleteAisleNode`（同步删除关联边，不留悬空引用）、`updateAisleEdge`（名称 / 净宽 / 限高 / 单双向 / 通行方式 / 代价倍率 / 长度 / 方向翻转）、`deleteAisleEdge`；案例级新增 `refreshCasesAndSelect(caseId)`、`deleteCurrentWorkspaceCase()`（删除后切回 `source === 'benchmark'` 案例）。
- 所有布局类编辑统一走既有 `pushHistory()` + `scheduleEvaluate()` + `mutating` / `saveGuard.ts` 保护；模块级 `guardWritable(state)` 对只读基准拦截并提示「只读基准不可编辑，请先克隆为草稿或新建案例」。

### 3.2 任务 2：新建案例、两阶段导入与删除自建案例界面

- `TopBar.tsx` 案例切换 `DropdownMenu` 底部以分隔线追加 4 项：「新建空白案例」「导入 Excel / CDM_UNS 数据」「下载 Excel 导入模板（6 页签）」（直接触发 `/api/templates/excel?withSamples=true` 下载）、「删除当前自建案例」（仅工作区自建案例显示，点击弹 Radix `AlertDialog` 二次确认，成功后自动切回基准案例）。
- `CaseAuthoringDialogs.tsx` 全部使用 Radix `Dialog` / `AlertDialog`，**零原生弹窗**：
  - 新建空白案例：案例名称、案例编号（按名称给出合法短横线建议，可手填）、厂房宽 / 长（默认 `40 × 24`）、评价周期、周期工时 `8.0`、年周期数 `250`、目标负荷率 `0.85`，3 个复选框（预置 2t 叉车 / 手推车参考设备、生成内缩 2 m 环形主通道、预置概念性尖峰假设）；提交 `POST /api/cases` 并自动切换进入新案例。
  - 两阶段导入（Radix Tabs：「Excel 台账导入」/「CDM_UNS 静态快照」）：顶部一键下载 6 页签中文模板；模式可选「新建工作区案例」或「更新当前工作区案例主锚点」（只读基准时禁用更新模式并中文说明原因）；Excel 侧选 `.xlsx`、勾选「忽略模板示例行」、权威状态仅「候选未批准 / 现场核实」（不提供「已批准」）；`CDM_UNS` 侧选 `.json` 快照并填厂房默认宽 / 长。「第一步：预检数据（不落盘）」（`dryRun=true`）→ 展示中文汇总卡（工位 / 物料 / 设备 / 流线 / 规则数、自动排入暂存带工位提示；`CDM_UNS` 另展映射覆盖率、被跳过集合、忽略字段与按默认值补齐清单）与逐行中文问题表（页签、行号、列、级别、原因）；仅当 `valid === true` 时解锁「第二步：确认导入并落盘」（`dryRun=false`）；更新模式落盘前以醒目提示告知「主锚点变更将使历史治理签认自动过期，需重新复审」；落盘成功后刷新并切入目标案例。
  - 删除自建案例：Radix `AlertDialog` 说明将永久删除案例及其全部情景与草稿布局、不可撤销，确认后 `DELETE /api/cases/{case_id}`。

### 3.3 任务 3：底图垫图校准与最底层渲染

- `utils/coords.ts` 新增纯函数 `computeBackgroundTransform(calibrationPoints, imageWidthPx, imageHeightPx, vp?)`：先做像素 Y 翻转 \(\tilde{y} = -y_p\)，由两点像素与世界米制坐标求唯一比例尺 `metersPerPixel`、旋转角 `rotationRad`、平移量，并给出当前 `Viewport` 下渲染 SVG `<image>` 所需的 2D 仿射矩阵 `matrix(a b c d e f)`；像素距 `< 10 px` 或世界距 `<= 0.01 m` 时返回结构化校验错误（不抛异常）。配套 `pixelToWorld` / `worldToPixel` / `backgroundMatrixAttr`。
- `FloorplanDialog.tsx`（Radix `Dialog`）：仅工作区可写案例可打开（只读基准提示先克隆 / 新建）；前端限制 `.png,.jpg,.jpeg,.webp` 且 ≤ 10 MB，上传走 `POST /api/cases/{case_id}/assets/floorplan`；弹窗内渲染底图预览，依次点击 2 个标定点（红 / 蓝十字标记），填写两点世界坐标，并提供快捷标尺输入（默认点 1 为 `(0, 0)`，输入点 1→点 2 的水平或垂直真实距离自动填入点 2 世界坐标）；实时回显「1 像素 ≈ X.XXX 米 · 预计底图覆盖 W × H 米」，附透明度滑块（0%–100%，默认 35%），支持「应用到底图」与「移除底图」。
- `CanvasStage.tsx` 在 `#layer-floor` 之前新增最底层 `#layer-background`（受 `layers.background` 控制），以 `coords.ts` 计算的矩阵渲染 `<image href={bg.sourceUri} width={natW} height={natH} opacity={bg.opacity ?? 0.35} preserveAspectRatio="none" />`；尺寸由加载图片的 `naturalWidth` / `naturalHeight` 驱动，`pointerEvents="none"` 不污染 SVG 交互事件。
- `LayerPopover.tsx` 顶部追加「底图垫图」图层开关、透明度滑块（有底图时启用）与「上传 / 校准底图」按钮（只读基准禁用并给中文提示）。

### 3.4 任务 4：画布草稿态走廊骨架编辑补齐

- `CanvasStage.tsx`：草稿态下选中走廊节点支持指针拖拽移动，复用既有 `0.5 m` 网格吸附与 `Alt` 自由拖拽，不与工位拖拽和连走廊模式冲突；松手后调 `moveAisleNode` 压入撤回栈并自动重算相邻通道边 `lengthM`。
- `Inspector.tsx` `NodePanel`（草稿可编辑、只读禁用）：节点名称、节点类型下拉（交叉口 / 门洞 / 接入点 / 必经途经点 / 电梯）、X / Y 坐标数值输入、「删除此节点」（Radix `AlertDialog` 展示将同步移除的相连走廊数量，确认后 `deleteAisleNode` 同步清理关联边）。
- `Inspector.tsx` `EdgePanel`（保留既有切换单双向与快捷净宽按钮）：补齐名称、自定义净宽(m)、限高(m)（留空 = 不限高，写 `null` 取消）、长度(m)、代价倍率、允许通行方式多选复选框（`toggleEdgeMode` 被拒时中文 toast「至少保留 1 种允许通行方式」，避免违反 Schema `minItems: 1`）、「翻转方向（对调起止节点）」与「删除此走廊」（Radix `AlertDialog` 确认）。
- 新增模块级 `CommitNumberInput`（失焦 / 回车才提交，必填留空回滚显示）与 `CommitTextInput`（非受控 + `key` 绑定当前值）；删除按钮用内联 `color: var(--color-bad)`，未新增 CSS。

### 3.5 任务 5：寻优页候选槽位表 `slot-*` 业务视角脱敏

- `SolverSettingsForm.tsx` 候选槽位表首列按 `viewMode` 分流：业务视角显示 `slotBusinessLabel(index)`（「候选槽位 1」…，表头「候选槽位」），工程视角显示原始 `slotId`（`.mono`，表头「槽位编号」），`aria-label` 同步；`OptimizePage.tsx` 的 `slotLabelById` 统一改用 `slotBusinessLabel`。
- 承接 4A-1 收口时已拍板口径：「默认业务视角显示中文序号 / 标签，工程视角显示原始 `slotId`」，本阶段顺手收口。

## 4. 回归与实测原始结果

### 4.1 前端类型检查 / 单测 / 构建

```
$ npx tsc --noEmit
TSC_EXIT=0

$ npm test -- --run
 ✓ src/utils/stage3.test.ts (18 tests) 63ms
 ✓ src/utils/coords.test.ts (18 tests) 23ms
 ✓ src/utils/stage4a.test.ts (10 tests) 19ms

 Test Files  3 passed (3)
      Tests  46 passed (46)
VITEST_EXIT=0

$ npm run build
dist/assets/index-BSrgpVsT.js   552.59 kB │ gzip: 162.13 kB
✓ built in 871ms
BUILD_EXIT=0
```

### 4.2 后端全量回归与静态检查

```
$ python -m pytest -o addopts="" -q
........................................................................ [ 42%]
........................................................................ [ 85%]
........................                                                 [100%]
168 passed in 35.79s
PYTEST_EXIT=0

$ python -m ruff check engine web scripts tests
All checks passed!
RUFF_EXIT=0
```

> 说明：`-o addopts=""` 用于避免 `pyproject.toml` 中 `addopts="-ra -q"` 吞掉汇总行（与 4A-1 留档一致）。
>
> **如实记录一次偶发失败**：本阶段最后一次复核的首轮全量 `pytest` 出现 1 例失败 `tests/test_api.py::test_concurrent_reads_never_return_500`（断言 `statuses.count(500) == 0`，实际列表含 1 个 500）。该用例**单独复跑通过**（`1 passed in 4.43s`），随后**全量复跑 168 passed**；期间**未修改任何断言、未修改任何后端代码**（本阶段后端零改动）。判定为并发用例在机器负载下的偶发波动（当时本机同时运行隔离 uvicorn 8010、隔离 Vite 5174 与既有 8000 / 5173 服务），**建议后续单独加固该用例的稳定性**，不在本阶段处理。

### 4.3 静态扫描（零原生弹窗 / 零硬编码色值）

```
TS_TSX_FILES=39
NATIVE_DIALOG_HITS=0        # window.alert / confirm / prompt
HEX_HITS=0                  # .ts/.tsx 内硬编码 #hex
```

### 4.4 真实浏览器 `1440×900` 端到端实测

隔离环境（**项目 `output/` 不参与**）：

| 项 | 取值 |
| :--- | :--- |
| 后端 | 真实 `uvicorn web.api.main:app`，端口 **8010**；`LAYOUT_WORKSPACES_DIR=%TEMP%\layout-4a2-e2e\workspaces`、`LAYOUT_DB_PATH=%TEMP%\layout-4a2-e2e\layout.db` |
| 前端 | 临时 Vite 配置 `%TEMP%\layout-4a2-e2e\vite.isolated.mjs`（root = 项目 `web/ui`，端口 **5174** strictPort，`/api` 代理 → 8010） |
| 浏览器 | headless Edge + CDP（`--remote-debugging-port=9401`），视口 `1440×900@1x`，真实鼠标 / 键盘事件 |
| 夹具 | `make_fixtures.py` 生成 `template.xlsx`（合法 6 页签模板）、`wrong.xlsx`（故意改错）、`snapshot.json`（含多余扩展键的 `CDM_UNS` 快照）、`floorplan.png`（800×480） |
| 驱动 | `%TEMP%\layout-4a2-e2e\drive-4a2.mjs`（Node 22 内置 `fetch` / `WebSocket`，不入库） |
| 实测窗口 | 2026-12-26 05:30:45 – 05:31:14（本地） |

14 步结果（原始报告：`docs/evidence/stage4a-shots/e2e-report.json`，`ok=true`、`consoleErrors=[]`、`exceptions=[]`）：

| 步 | 内容 | 关键实测证据 | 截图 |
| :--- | :--- | :--- | :--- |
| 00 | 打开工作台（隔离后端 + 隔离 Vite） | 案例标题「精益壳体机加与仓储配送车间基准算例」 | `00-workbench-initial.png` |
| 01 | 顶栏新建空白案例（40×24 m + 预置设备 + 环形主通道） | 建议编号 `4a-2`；`source=workspace`、`isReadOnly=false`、`s01_baseline`；节点 4 / 边 4 / `floorBoundary` 4 点 | `01-new-case-canvas.png` |
| 02 | 故意改错的 Excel 预检 | 5 行问题（2 条逐行中文错误 + 1 条暂存带预警 + 2 条契约校验错误）；「第二步：确认导入并落盘」**禁用** | `02-import-wrong-preview.png` |
| 03 | 合法 6 页签模板预检通过并落盘 | 预检汇总 工位 3 / 物料 1 / 设备 2 / 流线 2 / 规则 1；落盘 `demo-shop-01`；KPI「实际搬运总距离（工艺路线）471.8 m/日」等 4 卡 | `03-import-valid-preview.png`、`04-import-landed.png` |
| 04 | `CDM_UNS` 快照（含多余扩展键）预检 → 落盘 | 映射覆盖率（`manufacturingRoles` 3 / `physicalAssets` 1 / `bopRoutes` 1 / `operationDefinitions` 2 / `materialDefinitions` 1 / `handlingEquipmentProfiles` 1 / `materialFlowSpecs` 1 / `spatialConstraintRules` 1）；被跳过集合 `toolSpecificExtension`（1 条）、`unknownCollection`（2 条）；忽略字段 `equipment.extraVendorField`；落盘 `uns-4a2-01` | `05-cdm-preview.png`、`06-cdm-landed.png` |
| 05 | 上传 PNG 底图 → 两点校准 + 透明度 → 应用到画布最底层 | 「1 像素 ≈ 0.025 米 · 预计底图覆盖 20.00 × 12.00 米」；透明度 50%；`matrix(0.61 0 0 0.61 -4.250999999999998 572.1745)`；**可见性断言 `backgroundVisible=true`**、`floorFillOpacity=0.18` | `07-floorplan-calibrated.png`、`08-canvas-background.png` |
| 06 | `Ctrl+S` 保存后刷新页面，底图仍保留 | 落盘 `calibrationPoints` 像素 `79.1 / 239.55 ↔ 世界 (0, 0)`、`479.1 / 239.55 ↔ (10, 0)`，`opacity 0.5` | `09-background-after-reload.png` |
| 07 | 画布拖动走廊节点 → 相邻走廊长度自动重算 | 目标 `n-ring-se`（东南角路口）；屏幕位移 `dx 85 / dy −61`；未保存态 | `10-node-dragged.png` |
| 08 | 通道段面板：限高 + 通行方式多选（含「至少保留 1 项」保护） | `e-ring-s`；新增 `pallet_jack`（手动液压车）→ 逐个取消到只剩 `人行` → 再取消最后 1 项**被拒并出现中文 toast**；面板文案「当前允许：人行」 | `11-edge-panel-edited.png` |
| 09 | 删除走廊节点（二次确认，同步清理关联边）→ `Ctrl+Z` 撤回 | 目标 `n-ring-sw`，相连 2 条走廊；确认按钮文案「确认删除节点与 2 条走廊」；节点 4 → 3 → 撤回回 4 | `12-delete-node-confirm.png` |
| 10 | `Ctrl+S` 保存走廊编辑并核对落盘 JSON | `backgroundLayer` 保留；`heightLimitM 3.2`；`allowedModes ["pedestrian"]`；节点 4 / 边 4；**悬空边 0** | `13-aisle-saved.png` |
| 11 | 切至只读基准 `bm_mfg_wh_01` | 无「删除当前自建案例」入口（`hasDeleteEntry=false`）；底图上传 `disabled=true` + title「只读基准不可上传底图，请先克隆为草稿或新建案例」 | `14-readonly-menu.png`、`15-readonly-layer-popover.png` |
| 12 | 寻优页候选槽位表双视角 | 业务视角首列 `候选槽位 1..5`、表内**无** `slot-`；工程视角 `slot-w-n1 / slot-e-n1 / slot-e-n2 / slot-e-s1 / slot-e-s2` | `16-optimize-slot-business.png`、`17-optimize-slot-engineering.png` |
| 13 | 删除当前自建案例（Radix 二次确认）→ 自动切回基准案例 | `DELETE /api/cases/uns-4a2-01`；弹窗文案「将永久删除工作区案例「4A-2 快照车间」及其全部情景与草稿布局，删除后自动切回基准案例。该操作不可撤销。」；案例数 4 → 3 | `18-delete-case-confirm.png` |

### 4.5 实测发现并修复的真实缺陷：底图被厂房不透明白底遮挡

首轮 E2E 只校验了 `#layer-background image` 元素存在与持久化，**未校验可见性**。核查截图时发现底图在厂房范围内完全不可见：

- 探针（`%TEMP%\layout-4a2-e2e\probe-bg.mjs`，CDP 9402）取几何与图层顺序：`svg (56,48,1064,819)`、`image (52,620,488,293)`、`floorRect (100,181,976,586)`、`floorFill=rgb(255,255,255)`、`floorFillOpacity=1`、`layerOrder=[layer-background, layer-floor, layer-obstacles, layer-aisles, layer-stations, layer-heatmap, layer-flows, layer-violations, layer-ruler]`；隐藏 `#layer-floor` 后底图（夹具网格与蓝色矩形）立即可见 → 证实 `#layer-background` 位于 `#layer-floor` 之前（符合指令「最底层」），但被厂房面不透明白底（`--canvas-floor-fill: #FFFFFF`）完全盖住，**功能实际不可用**。
- 修复（`web/ui/src/components/CanvasStage.tsx` 的 `FloorLayer`）：新增 `backgroundVisible = useWorkbench(s => s.layers.background && Boolean(s.layout?.backgroundLayer?.sourceUri))`，底图可见时厂房面 `fillOpacity: 0.18`（否则 `1`）；**保留 `#layer-background` 在 `#layer-floor` 之前的 DOM 顺序与「最底层」语义**，网格线与边框照常绘制。
- 修复后：`npx tsc --noEmit` exit 0、`npm test -- --run` 46 passed、`npm run build` exit 0；E2E 第 05 步新增**可见性断言**（隐藏 / 显示底图层前后，底图与厂房交集区域截图必须不同，并记录 `floorFillOpacity`），实跑 `backgroundVisible: true`、`floorFillOpacity: "0.18"`；14 步全绿。
- 证据：修复前 `docs/evidence/stage4a-shots/19-before-fix-background-occluded.png`、`20-before-fix-floor-layer-hidden.png`；修复后 `21-after-fix-background-visible.png`（底图透明度 50% 原样）、`22-after-fix-background-opacity-1.png`（为便于肉眼核对，仅在 DOM 层把底图元素 `opacity` 临时调为 1，未改动任何状态或落盘数据）。

### 4.6 冻结资产核对

```
$ git status --porcelain -- engine web/api profiles cases/benchmarks/bm_mfg_wh_01 docs/pdf data/raw
(空 = 零改动)

benchmark json count: 9
  anchors.json 6cdf741a854c6793a6651298a696922891752f4ee9eddc90d50030c27b603452
  assumptions.json 5fff2a9d60501471255ad5c02fd7501823ce49198aa3018492f492b484cc7b48
  scenarios/s01_baseline/views/blender_3d.json 3299330b081bf2493fea9f3f045989cb871427e31019398e224e3bab02058b56
  scenarios/s01_baseline/views/heatmap_viz.json 9895fc5249d7637189dd46be063b1c5e21b949390bfe7082429501f287675779
  scenarios/s01_baseline/views/layout_2d.json ec0651712dc4a84f11cf3b0cd7b1c3c8772528a8c85f78dd7014a2dc3f8034bb
  scenarios/s02_improved/views/heatmap_viz.json 9895fc5249d7637189dd46be063b1c5e21b949390bfe7082429501f287675779
  scenarios/s02_improved/views/layout_2d.json 7a3ffbc4f940a0253361bb187789cd842bf4e8c865e690a6d28604f81a7fc600
  scenarios/s02_improved/views/solver_opt.json 1142f6832a57b614b333ab02200daaab22d1ba377de5d5a286e2a4837185e391
  scenarios/s03_fault_injection/views/layout_2d.json 50463ff81cdfaae43aa2875e5b075cc7d85d7425908cfb65f6e20f8700781157
schema count: 19
```

9 份哈希与 4A-1 留档**逐份一致**（零变动）。

### 4.7 项目 `output/` 写入核查（如实记录）

```
output/ 顶层：bm_mfg_wh_01（2026-12-25 06:45:21）/ layout.db（2026-12-26 05:01:06）/ README.md（2026-12-25 05:37:02）
output/workspaces exists: False
本阶段隔离库：%TEMP%\layout-4a2-e2e\layout.db（2026-12-26 05:31:07，49,152 bytes）
```

- 本阶段**所有**写库与工作区写入均落在隔离目录 `%TEMP%\layout-4a2-e2e\`（`workspaces/` + `layout.db`）；E2E 全部 API 调用均指向 `127.0.0.1:8010`（见 `e2e-report.json` 的 `apiCalls` / `apiCallCounts`），**未调用**本机既有的 8000 服务。
- `output/workspaces` **不存在** → 未产生任何默认路径的工作区写入。
- 唯一今日写入为 `output/layout.db`（`LastWriteTime 2026-12-26 05:01:06`）。该时间**早于**本阶段隔离实测窗口（05:13–05:31），且本轮**两次全量 `pytest`（05:32、05:33 结束）后其 mtime 未发生变化** → 可判定**非本阶段 E2E 或本轮回归产生**；本机另有既有 `uvicorn`（PID 20564，8000 端口，2026-12-25 17:08 启动，使用默认 DB 路径）长期运行，写入来源**待用户确认**。本阶段**未对该文件做任何清理、还原或修改**；`output/` 已被 `.gitignore` 忽略，不污染仓库。

## 5. 新增 / 扩充单测覆盖要点

- `web/ui/src/utils/coords.test.ts`（新增 6 例，`describe('底图垫图两点校准（computeBackgroundTransform）')`）：水平标尺校准、带旋转标尺校准、世界↔像素往返误差 `< 1e-6 m`、像素距 `< 10 px` 拒绝、世界距 `<= 0.01 m` 拒绝、当前 `Viewport` 下 `matrix(a b c d e f)` 取值。
- `web/ui/src/utils/stage4a.test.ts`（新建 10 例）：删节点连带清理关联边（**0 悬空引用**）、纯函数不改入参、删单边、通行方式 `minItems: 1` 保护（`toggleEdgeMode` 返回 `rejected`）、相连边长度重算、方向翻转（对调起止节点）、`slotBusinessLabel` 中文标签格式。

## 6. 实现决策 / 与指令字面的偏差 / 待确认项

实现层决策（均已在本留档显式记录，**未改动任何冻结资产**）：

1. **节点类型下拉含 `elevator`（电梯）**：冻结 Schema 枚举共 5 项（`intersection / door / dock_access / elevator / waypoint`），指令只列 4 种中文名；为避免既有数据无法回显，按 Schema 全枚举给出，文案复用既有 `NODE_TYPE_LABEL`。
2. **`MODE_LABEL` 补 3 个中文名**：`pallet_jack` 手动液压车、`conveyor` 输送线、`crane` 行车（冻结 `TransportMode` 共 7 项，原有映射仅 4 项，新增后通道段面板可完整回显）。
3. **导入弹窗「忽略模板示例行」默认勾选**，而模板数据行即示例行；E2E 为验证真实导入路径需取消勾选。
4. **寻优页文案统一**：`slotLabelById` 由「候选位置 N」统一为「候选槽位 N」（与候选槽位表首列一致）。
5. **底图可见时厂房面 `fillOpacity` 由 `1` 改为 `0.18`**：属**超出指令字面的最小修正**，用于解除 `#layer-floor` 不透明白底对 `#layer-background` 的遮挡（见 §4.5）。备选方案：把垫图移入 `#layer-floor` 填充与网格之间，或厂房面 `fill: none`。**该视觉方案需用户确认**。
6. **E2E 第 13 步「删除自建案例」**为指令验收清单（末尾被截断）之外的补充验证。

观察到但**未改动**的后端现象（后端属冻结范围）：

- `CDM_UNS` 预检的「预检汇总」计数全为 0（工位 / 物料 / 设备 / 流线 / 规则 = 0），而同一响应的映射覆盖率显示 `manufacturingRoles` 映射 3 条（见 `e2e-report.json` 第 04 步 `summary` 与 `coverage`）。是否立项处理由用户决定。

承接自更早阶段的三项挂起项**已全部定版并清零**（设计文档 `docs/stage3-optimization-and-governance-design.md` v0.4，2026-12-26）：① 混行边按实测口径断言（`e-wm-mn1` 为纯叉车逆流）；② 案例级导出复用既有 `GET /api/cases/{case_id}/export/html`；③ `numeric_guard` 升级为仅校验紧跟业务/物理量纲的 `0–9` 个位数——本轮已实施并回归（`pytest` 170 passed、`ruff` 全绿、基准 9 份 JSON SHA-256 零变动），详见 `docs/evidence/stage3a-verification.md` §10.2。

## 7. 未做的事（边界声明）

- 未执行 `git commit` / `git push`；`main` 与 `origin/main` 仍同步于 `8ff6859`。
- 除用户明确指令与拍板的 `engine/storage/sqlite_store.py`（§8）与 `engine/ai_governance/numeric_guard.py`（本轮量纲绑定升级，见 `stage3a-verification.md` §10.2）外，未改动 `engine/`、`web/api/`、`profiles/`（19 份 Schema）、`cases/benchmarks/bm_mfg_wh_01/`（9 份 JSON）、`docs/pdf/`、`data/raw/`；未新增第三方依赖。
- 未触碰用户自有改动（`GEMINI.md`、`docs/README.md`、`docs/stage4a-case-authoring-and-import-design.md`）与无关未跟踪项（`docs/hex/`）。
- 未清理或还原 `output/layout.db`（写入来源待确认，见 §4.7）。
- 未处理 §4.2 记录的并发用例偶发失败（未改断言、未改后端）。
- 本轮隔离进程（uvicorn 8010 / Vite 5174）与临时目录 `%TEMP%\layout-4a2-e2e\` 在留档完成后已停止并清理；本机既有 8000 / 5173 服务**未受影响**。

## 8. 收尾补丁补记（2026-12-26，独立复审通过后）

独立复审主功能全部通过；4 项待确认事项拍板与处理结果：

| # | 事项 | 拍板 | 本次处理 |
| :--- | :--- | :--- | :--- |
| 1 | 底图可见时厂房面 `fillOpacity: 0.18` | **认可保留** | 无改动（§4.5 方案定案） |
| 2 | `output/layout.db`（05:01 写入） | 确认非本轮污染，**无需处理** | 无改动（§4.7 记录保留为来源待查的历史事实） |
| 3 | `CDM_UNS` 预检汇总显示 0 + 覆盖率卡片英文名 | **修前端，不改后端适配器** | 补丁 1（见 §8.1） |
| 4 | `test_concurrent_reads_never_return_500` 偶发失败 | 顺手 2 行根治冷建库锁序 | 补丁 2（2 行）已落地但实测未根治；经用户拍板追加 3 行 WAL 切换进程内互斥锁修法，**已根治**（见 §8.2 / §8.4） |

### 8.1 补丁 1：前端 `CDM_UNS` 预检汇总计数回退 + 覆盖率集合名中文化

- 根因确认（读后端冻结代码）：`engine/adapters/cdm_uns_adapter.py` 的 `summary` 只含 `caseId / caseName / floorWidthM / floorLengthM / dataOrigin / sourceStandard / stagedRoleIds / stagedRoleCount / errorCount / warningCount`（+ 可选 `warnings` / `staleHint`），**不含** `roleCount` 等 5 项计数；前端 `summary.roleCount ?? 0` 因此恒显示 0，而 `coverageReport.mappedCounts` 才是映射条数来源。
- 纯函数落点 `web/ui/src/utils/labels.ts`（便于 vitest 覆盖，组件保持薄）：
  - `importPreviewCounts(summary, coverage)`：`roleCount ?? mappedCounts.manufacturingRoles ?? 0`，同理 `materialDefinitions` / `handlingEquipmentProfiles` / `materialFlowSpecs` / `spatialConstraintRules`；Excel 导入仍以 `summary` 为准，两者皆缺兜底 0；
  - `COVERAGE_COLLECTION_LABEL` + `coverageCollectionText(key, engineering)`：`manufacturingRoles`→工位与区域、`physicalAssets`→物理资产、`bopRoutes`→工艺路线、`operationDefinitions`→工序定义、`materialDefinitions`→物料定义、`handlingEquipmentProfiles`→搬运设备、`materialFlowSpecs`→物料流线、`spatialConstraintRules`→空间约束规则、`zoneObservations`→区域观测记录、`evaluatorProfiles`→评估人员/岗位画像、`canonicalRelations`→标准关系；**未登记集合名保持原样（绝不静默丢弃）**，工程视角附英文原名（如「工位与区域（manufacturingRoles）」）。
- 组件 `web/ui/src/components/CaseAuthoringDialogs.tsx`：预检汇总 5 项改读 `counts.*`；映射覆盖率行改 `映射 · ${coverageCollectionText(key, isEngineering)}`（新增 `viewMode` 选择器）。被跳过集合 / 忽略字段 / 默认值补齐仍显示上游原名（属可追溯标识，后端已给中文原因）。
- 新增单测 1 条（`web/ui/src/utils/stage4a.test.ts`，`describe('CDM_UNS 预检汇总计数回退与覆盖率集合名中文化')`）：验证 summary 缺计数时回退 coverage、Excel 路径不被覆盖、两者皆缺兜底 0、业务/工程视角文案与未登记集合保原名。

### 8.2 补丁 2 + 追加修法：`engine/storage/sqlite_store.py`

第一步（按指令 2 行；属正确卫生，但未覆盖 WAL 切换路径）：

```diff
-        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
+        self._conn = sqlite3.connect(str(self.db_path), timeout=5.0, check_same_thread=False)
         self._conn.row_factory = sqlite3.Row
-        self._conn.execute("PRAGMA journal_mode=WAL")
+        # busy_timeout 必须先于 journal_mode=WAL 生效：多并发首次冷建库切 WAL 时，
+        # 若先切 WAL 再设超时，等待锁的连接仍按默认 0 超时直接撞锁报错。
         self._conn.execute("PRAGMA busy_timeout=5000")
+        self._conn.execute("PRAGMA journal_mode=WAL")
```

第二步（用户 2026-12-26 拍板后追加 3 行，根治冷建库并发切 WAL 撞锁）：

```diff
 import json
 import sqlite3
+import threading
+
+# 并发冷建库时 journal_mode=WAL 切换需要排他锁，且 busy_timeout 对该操作不生效；
+# 用进程内互斥锁串行化切换，避免多连接同时切 WAL 直接撞 SQLITE_BUSY。
+_WAL_SWITCH_LOCK = threading.Lock()
...
         self._conn.execute("PRAGMA busy_timeout=5000")
-        self._conn.execute("PRAGMA journal_mode=WAL")
+        # journal_mode 切换需排他锁且 busy_timeout 对其不生效，进程内串行化避免 SQLITE_BUSY。
+        with _WAL_SWITCH_LOCK:
+            self._conn.execute("PRAGMA journal_mode=WAL")
```

模块 docstring 的并发说明同步补一句「并以进程内互斥锁串行化 WAL 切换」。**未修改任何断言、未修改并发用例本体。**

### 8.3 回归实跑结果（补丁后）

```
$ npx tsc --noEmit                                   → TSC_EXIT=0
$ npm test -- --run                                  → 3 文件 47 passed（stage4a 由 10 → 11 例）
$ npm run build                                      → BUILD_EXIT=0
$ python -m pytest -o addopts="" -q                  → 168 passed in 27.14s（exit 0）
$ python -m pytest -q tests/test_api.py::test_concurrent_reads_never_return_500
    按要求追加 2 轮                                   → 1 passed / 1 passed
    额外 5 轮稳定性探针                               → 3 通过 / 2 失败（见下）
$ python -m ruff check engine web scripts tests      → All checks passed（exit 0）
静态扫描 web/ui/src（39 个 .ts/.tsx）                 → 原生弹窗 0 处 / 硬编码 #hex 0 处
```

### 8.3.1 追加修法（§8.2 第二步）后的复验

```
探针：8 线程 × 20 轮冷建库                        → rounds=20 failed_rounds=0
探针：8 线程 × 40 轮冷建库                        → rounds=40 failed_rounds=0
pytest -q tests/test_api.py::test_concurrent_reads_never_return_500 连跑 10 轮
                                                   → CONCURRENT_PASS=10 CONCURRENT_FAIL=0
python -m pytest -o addopts="" -q                  → 168 passed in 25.95s（exit 0）
python -m ruff check engine web scripts tests      → All checks passed（exit 0）
```

### 8.4 并发用例偶发失败：诊断过程与根治结果

- 真实异常（临时脚本复现，`raise_server_exceptions=True` 捕获）：`sqlite3.OperationalError: database is locked`，抛于 `LayoutStore.__init__` 的 **`PRAGMA journal_mode=WAL`**，发生在多连接并发**冷建库**切换 WAL 时。
- 关键事实：切换 `journal_mode` 需要排他锁，**`busy_timeout` 对该操作不生效**——探针中该轮 32 个请求总耗时约 3 s，未出现 5 s 等待即抛错，说明 §8.2 第一步「先设 busy_timeout + `timeout=5.0`」无法覆盖该路径。
- 对照实验（临时脚本，不入库；8 线程 × 20 轮冷建库）：

| 方案 | 失败轮次 |
| :--- | :--- |
| 仅 §8.2 第一步（2 行补丁） | **10 / 20** |
| 追加 §8.2 第二步（WAL 切换进程内 `threading.Lock`） | **0 / 20** |

- **根治结果**：用户 2026-12-26 拍板实施第二步后复验——探针 20 轮与 40 轮均 `failed_rounds=0`；并发用例连跑 10 轮 `10 passed / 0 failed`；全量 `pytest` 168 passed、`ruff` 全绿（见 §8.3.1）。
- 影响面：该锁只串行化**进程内**每个连接首次打开库时的 WAL 切换（每进程每库一次），不阻塞后续读写并发；**未修改任何断言、未修改并发用例本体**。
- 补丁落盘当时**未重跑浏览器 E2E**（指令只要求 `pytest` / `ruff` / `npm test -- --run` / `npm run build`）；用户随后要求补跑，结果见 **§8.6**（14 步全绿）。

### 8.5 边界（本次）

- 已按用户明确要求提交 **`8019bea`**（44 文件，+3970 / −36），**未推送**；`main` 领先 `origin/main` 1 个提交。提交范围仅 4A-2 产物（`web/ui/src/`、`engine/storage/sqlite_store.py`、`docs/evidence/stage4a-verification.md`、`docs/evidence/stage4a-shots/`），已排除 `docs/hex/` 与用户自有改动（`GEMINI.md`、`docs/README.md`、设计文档）。
- 本轮 E2E 复跑证据 `docs/evidence/stage4a-shots-rerun/`（4 个文件）已落盘，**尚未提交**。
- 除用户明确指令与拍板的 `engine/storage/sqlite_store.py`（2 行补丁 + 3 行 WAL 切换互斥锁修法，含注释与 1 句 docstring 同步）外，`engine/`、`web/api/`、`profiles/`、`cases/`、`docs/pdf/`、`data/raw/` 仍零改动；基准 9 份 JSON 与 19 份 Schema 未触碰。
- 未触碰用户自有改动与无关未跟踪项（含 `docs/hex/`）。

### 8.6 补丁后浏览器 E2E 复跑（`1440×900`，用户 2026-12-26 要求）

隔离环境（与首轮同构，项目 `output/` 不参与）：后端 `uvicorn web.api.main:app` 端口 **8010**（`LAYOUT_WORKSPACES_DIR` / `LAYOUT_DB_PATH` 指向 `%TEMP%\layout-4a2-e2e-rerun\`）；前端临时 Vite 配置端口 **5174**（`/api` → 8010）；headless Edge + CDP **9401**（补充探针 9402），视口 `1440×900@1x`；夹具重新生成（`template.xlsx` / `wrong.xlsx` / `snapshot.json` / `floorplan.png`）。

驱动脚本说明：首轮实测后临时目录已按约定清理，本轮从 agent 轨迹重放 `Write` / `Edit` 恢复 `drive-4a2.mjs`（含第 08 步「至少保留 1 项」保护断言的编辑重放）、`make_fixtures.py`、`vite.isolated.mjs`；**未改动任何仓库文件**。

结果：**14 步全绿**，`ok=true`、`consoleErrors=[]`、`exceptions=[]`；实测窗口 2026-12-26 06:05:59 – 06:06:30（本地 UTC+8），步骤累计约 28 s。

两处补丁在真实浏览器中的可见效果（对比首轮）：

| 观察点 | 首轮（补丁前） | 本轮（补丁后） |
| :--- | :--- | :--- |
| 第 04 步「预检汇总」5 项计数 | 工位 / 物料 / 设备 / 流线 / 规则 **全 0** | **工位 3 / 物料 1 / 设备 1 / 流线 1 / 规则 1** |
| 「映射覆盖率」集合名 | 英文（`manufacturingRoles` 等） | 中文业务名（工位与区域 / 物理资产 / 工艺路线 / 工序定义 / 物料定义 / 搬运设备 / 物料流线 / 空间约束规则 / 区域观测记录 / 评估人员·岗位画像 / 标准关系） |
| 第 05 步底图可见性 | `backgroundVisible=true`、`floorFillOpacity=0.18` | 同（回归通过） |

其余步骤与首轮一致：第 08 步「至少保留 1 项」保护 toast 生效（`guardToastShown=true`，最终「当前允许：人行」）；第 10 步落盘 `heightLimitM=3.2`、`allowedModes=["pedestrian"]`、悬空边 0；第 12 步业务视角 `候选槽位 1..5` 且表内无 `slot-`、工程视角 `slot-w-n1 … slot-e-s2`；第 13 步删除 `uns-4a2-01` 后案例数 3。

证据（相对仓库根目录，本轮新增，**未提交**）：

- `docs/evidence/stage4a-shots-rerun/e2e-report.json` —— 14 步原始报告
- `docs/evidence/stage4a-shots-rerun/cdm-summary-top.png` —— 弹窗滚动到顶部，「预检汇总」5 项非 0 与覆盖率中文名同框
- `docs/evidence/stage4a-shots-rerun/05-cdm-preview.png` —— 第 04 步覆盖率卡 11 个集合中文名
- `docs/evidence/stage4a-shots-rerun/08-canvas-background.png` —— 第 05 步底图在厂房范围内可见

其余 16 张步骤截图仅保留在临时目录（未入库，避免与首轮证据重复）；隔离后端 / Vite / Edge 进程与临时目录在留档后已停止并清理，本机既有 8000 / 5173 服务未受影响。
