# 阶段 4C-2 前端体验补丁验证留档

范围：流线与热力分析同屏联动 + 全画布聚光灯强高亮。零后端接口改动，未改动 `engine/`、`web/api/`、`profiles/`、`cases/`、`docs/pdf/`、`data/raw/`；**未执行 git commit / push**。

## 改动文件（相对仓库根）

- 新增 `web/ui/src/utils/spotlight.ts`、`web/ui/src/utils/spotlight.test.ts`
- 新增 `web/ui/src/components/canvasScene.tsx`（共享图层 + `SceneData/SceneProvider/useScene` + 聚光灯浮层 `SpotlightOverlay`）
- 新增 `web/ui/src/components/LinkedPreviewCanvas.tsx`（只读联动预览）
- 修改 `web/ui/src/components/CanvasStage.tsx`、`web/ui/src/pages/FlowsPage.tsx`、`web/ui/src/store/useWorkbench.ts`（新增 `setLayer`）、`web/ui/src/utils/labels.ts`（`flowMarkerId` 可选 `idPrefix`）、`web/ui/src/styles/tokens.css`、`web/ui/src/styles/app.css`

## 回归结论（2026-12-26）

| 命令 | 结果 |
| --- | --- |
| `npx tsc --noEmit` | 0 error |
| `npm test -- --run` | 5 files / 75 passed（原 61 + 新增 14） |
| `npm run build` | 成功（`dist/assets/index-AaZRwwml.js` 584.62 kB） |
| 静态扫描 TS/TSX 硬编码 `#hex` | 0 |
| 静态扫描原生 `alert/confirm/prompt` | 0 |

## 隔离 1440×900 实测（headless Edge + CDP）

环境：后端 `127.0.0.1:8765`（隔离工作区与 `e2e.db`）、Vite `5199`、headless Edge CDP `9333`；既有 `8000` / `5173` 未受影响。

| 步骤 | 断言 |
| --- | --- |
| 进入 FlowsPage | 左右分栏，无焦点，`onFlowsPage=true` |
| 点热力表第 1 名 | 不跳页（`canvasNavActive=false`）；`pulse=1`、`animatedFlow=6`、`dimmedGroup=7`、数据牌 `合计 104.00 · 出 69.00 / 入 35.00`、`rowFocus=1` |
| 点热力表第 2 名 | 不跳页；`pulse=1`、`animatedFlow=4`、数据牌 `合计 95.00 · 出 35.00 / 入 60.00`、`rowFocus=1` |
| 点通道段负荷第 1 行 | 不跳页；`pulse=1`、`animatedFlow=5`、车次牌 `车次 115`、`rowFocus=1` |
| 点全量流线明细第 1 行 | 不跳页；`animatedFlow=1`、`dimmedGroup=6`、角标 `起`/`终`、`rowFocus=1` |
| 点「去主画布编辑 ↗」 | `canvasNavActive=true`；主画布保留选中（`mainAnimatedFlow=1`、`mainEndpointTags=[起,终]`、`mainDimmedGroup=6`） |

控制台：`consoleErrors = 0`、`exceptions = 0`、`badResponses = 0`。

## 截图（`docs/evidence/stage4c2-shots/`）

- `01-flows-split-initial.png`
- `02-heat-rank1-spotlight.png`
- `03-heat-rank2-spotlight.png`
- `04-edge-spotlight.png`
- `05-flow-spotlight.png`
- `06-main-canvas-selection-kept.png`
- `e2e-result.json`（逐步探针原始值）

## 说明

- 聚光环、数据牌、起/终角标、通道高亮带与车次牌统一收敛到最上层 `SpotlightOverlay`，避免被流线图层压盖（返工原因：首版截图数据牌文字被流线横穿）。
- 浮层在主画布与只读预览画布一致生效；预览图使用 `idPrefix: 'preview-'` 与 `svg.linked-svg`，不干扰 `exportSvg.ts` 的 `svg.layout-svg` 选择。
- 验证用的临时文件 `web/ui/vite.e2e.config.ts` 与 `%TEMP%\layout-4c2-e2e\` 已在验证后清理。

---

## 复审追加补丁：分栏可拖拽 + 预览按钮失效修复（2026-12-26）

范围：仅 `web/ui`（零后端接口改动）；**未执行 git commit / push**。

### 问题与根因

| 诉求 | 根因 | 修复 |
| --- | --- | --- |
| 右侧「放大 / 缩小 / 适应视口」点击无效 | `LinkedPreviewCanvas.tsx` 画布容器 `.linked-preview-body` 的 `onPointerDown` 无条件 `setPointerCapture`；工具条按钮是其子元素，pointerdown 冒泡到容器后指针被捕获，浏览器把后续 pointerup 与 `click` 重定向到容器，按钮 `onClick` 永不触发（`zoomBy` / `fit` / `zoomAt` 本身无误） | 在 `onPointerDown` 内 `setPointerCapture` 之前加入交互控件守卫：`target.closest('button, a, input, select, textarea, [data-no-pan]')` 命中即 `return` |
| 左右两栏无法来回调节 | `.flows-split` 原为固定两列网格，无分隔条 | 新增 `web/ui/src/utils/split.ts`（纯函数与常量）+ `web/ui/src/utils/split.test.ts`（9 条）；`FlowsPage.tsx` 增加 `leftPct` / `splitDragging` state 与分隔条（pointer 拖拽 + 键盘 ArrowLeft/Right/Home/End + 双击复位 48%），容器写入 CSS 变量 `--flows-left`；`app.css` 改三列可变宽网格并新增 `.flows-splitter` 样式，窄屏（`max-width: 1180px`）隐藏分隔条 |

补充修正：拖拽开始时 `preventDefault()` 会连带取消默认聚焦，故在 `onSplitterDown` 内显式 `event.currentTarget.focus()`，保证点过分隔条后方向键立即可用（首轮实测键盘步进为 0，补此一行后复测为 +2%）。

追加（用户确认后）：分栏宽度持久化到浏览器 `localStorage`（键 `layout.flows.leftPct`）。`split.ts` 新增 `SPLIT_STORAGE_KEY`、`SplitStorage` 最小接口与 `readSplitPercent` / `writeSplitPercent`（存储由调用方注入，文件本身仍不触碰 DOM；无记录 / 空串 / 非法值回落 48%，被篡改的越界值夹回 `24% ~ 76%`，存储不可用时读写均静默不抛错）；`FlowsPage.tsx` 改为 `useState(() => readSplitPercent(splitStorage()))` 懒初始化，并用 `useEffect([leftPct])` 统一写回（拖拽、键盘、双击复位三条路径共用一处）。新增 5 条持久化单测。

### 改动文件（相对仓库根）

- 新增 `web/ui/src/utils/split.ts`
- 新增 `web/ui/src/utils/split.test.ts`
- 修改 `web/ui/src/components/LinkedPreviewCanvas.tsx`
- 修改 `web/ui/src/pages/FlowsPage.tsx`
- 修改 `web/ui/src/styles/app.css`

### 回归结论

| 命令 | 结果 |
| --- | --- |
| `npx tsc --noEmit` | 0 error |
| `npm test -- --run` | 6 files / 89 passed（原 75 + `split.test.ts` 14 条，其中 5 条为持久化） |
| `npm run build` | 成功（`dist/assets/index-n0an9XpV.js` 586.73 kB） |
| 静态扫描 TS/TSX 硬编码 `#hex` | 0 |
| 静态扫描原生 `alert/confirm/prompt` | 0 |

### 隔离 1440×900 实测（headless Edge + CDP，真实鼠标事件）

环境：复用既有 `http://localhost:5173/` 与后端 `8000`；headless Edge CDP `9334`，独立临时 profile（`%TEMP%\layout-4c2-e2e\`）；视口 `1440×900` 校验通过。

缩放读数取 `#preview-layer-floor rect` 首个 rect 的 `width` 属性（厂房宽 40 m × scale）。

| 步骤 | 读数 | 判定 |
| --- | --- | --- |
| 初始（适应视口） | 厂房宽 `572.8125 px` | — |
| 点「放大」 | `658.7344 px`，比值 `1.15` | 生效；容器未进入 `.panning`（`panStartedOnButton=false`） |
| 点「缩小」 | `572.8125 px`，比值 `0.8696`（= 1/1.15） | 生效 |
| 连点两次「放大」 | `757.5445 px` | 生效 |
| 点「适应视口」 | `572.8125 px` | 与初始完全一致（`fitRestored=true`） |
| 分隔条向左拖 180 px | 左栏 `48% → 34%`（`595.19 → 421.59 px`），右栏 `630.81 → 804.41 px` | 左栏缩小、右栏放大 |
| 分隔条向右拖 320 px | 左栏 `34% → 60.4%`（`748.95 px`），右栏 `477.05 px` | 左栏放大、右栏缩小 |
| 双击分隔条 | 左栏回到 `48%`（`595.19 px`） | 复位生效 |
| 聚焦后按 ArrowRight | `48% → 50%`（步进 2%） | 键盘调节生效 |
| 在预览画布空白处拖拽 | 厂房 `x` 由 `28` 变为 `88` | 平移手势未被守卫误伤 |
| 持久化：键盘调到 50% 后刷新页面 | `localStorage['layout.flows.leftPct'] = '50'`；刷新重进本页左栏仍为 `50%` | 刷新后保持 |
| 持久化：双击复位 | `localStorage` 写回 `'48'` | 复位同样落盘 |
| 持久化：手工写入脏值 `'999'` 后刷新 | 左栏夹到 `76%`（上限） | 脏数据不越界 |

控制台：`consoleErrors = 0`、`exceptions = 0`、`badResponses = 0`；`e2e-patch-result.json` 中 `ok = true`。

### 新增截图（`docs/evidence/stage4c2-shots/`）

- `07-zoom-in-verified.png`（点「放大」后）
- `08-fit-viewport-verified.png`（点「适应视口」后）
- `09-splitter-dragged-left.png`（左栏收窄、右栏放大）
- `10-splitter-dragged-right.png`（左栏放大、右栏收窄）
- `e2e-patch-result.json`（逐步探针原始值）

### 遗留口径

- 分栏宽度已持久化到 `localStorage`（键 `layout.flows.leftPct`，浏览器级偏好，不区分案例 / 情景）；清除站点数据或双击分隔条即可回到默认 `48%`。
- 可调范围夹取在 `24% ~ 76%`（`SPLIT_MIN_PCT` / `SPLIT_MAX_PCT`）。
- 窄屏（`max-width: 1180px`）下分栏退化为单列并隐藏分隔条，此时保存的宽度不生效也不清空。
