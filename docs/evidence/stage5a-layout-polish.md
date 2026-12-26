# 阶段 5A 布局体验补丁验证留档（宽屏响应式宽幅与窄栏目并排）

验证日期为 2026-12-27。本轮为纯前端布局补丁：解决五个二级模块页因 `.page-inner { max-width: 1240px }` 锁死导致的大屏两侧留白过大、宽表被挤窄、窄卡片被拉成通栏三个问题，同时保留呼吸边距（不顶满贴边、不并排过挤）。本轮零后端接口改动，未修改 `engine/`、`web/api/` 与任何冻结资产；按要求**未执行 git commit / git push**，改动停留在工作树等待复审。

## 改动范围

改动文件共 8 个（相对仓库根，均在 `web/ui/` 下，`git diff --stat` 为 8 文件 +170 −87）：

| 文件 | 改动要点 |
| --- | --- |
| `web/ui/src/pages/PageShell.tsx` | 新增可选属性 `width?: 'standard' \| 'wide'`（默认 `standard`），根节点按需追加 `wide` 类 |
| `web/ui/src/styles/app.css` | 宽幅分级、`.grid-2` 升级、新增 `.panel-grid-2`（含 `.asym`）与 `.table-scroll`、新增 `<1200px` 媒体查询 |
| `web/ui/src/pages/FlowsPage.tsx` | `width="wide"`；三张宽表与 From-To 矩阵面板套 `.table-scroll`；分栏拖拽与持久化未改动 |
| `web/ui/src/pages/ComparePage.tsx` | 两处 PageShell 均 `width="wide"`；「对比结论导读」与「工位搬运强度较现状变化」并排置于主表上方；横向对比主表套 `.table-scroll` 独占整行 |
| `web/ui/src/pages/LedgerPage.tsx` | 显式 `width="standard"`（卡片网格升级由 CSS 完成） |
| `web/ui/src/pages/OptimizePage.tsx` | `width="standard"`；高峰拥堵参数触发面板提升为组件内常量，无结论时独占整行、有结论时作为新 `lead` 属性传入结果组件与假设卡并排；敏感性/拥堵 7 处宽表套 `.table-scroll` |
| `web/ui/src/components/SolverSettingsForm.tsx` | 「目标权重」与「可移动工位」并排；「候选槽位」套 `.table-scroll` 继续独占整行 |
| `web/ui/src/pages/GovernancePage.tsx` | `width="standard"`；「硬约束阻断」与「不可达断路」并排；四模块审查区维持 2×2；「审查历史」与「回执审计流水」套 `.table-scroll` |

样式规则现状（`app.css`）：

- `.page-scroll`：内边距 `18px 28px 32px`；`.page-inner`：`max-width: 1560px; margin: 0 auto`；`.page-inner.wide`：`max-width: 1760px`。
- `.grid-2`：`grid-template-columns: repeat(auto-fill, minmax(360px, 1fr)); gap: 14px`（原为固定两列）。
- `.panel-grid-2`：两列 `minmax(0, 1fr)`、`gap: 14px`、`align-items: start`；`.panel-grid-2.asym` 为 `0.85fr / 1.15fr` 内容比例。
- `.table-scroll`：`overflow-x: auto`，防止宽表撑破父网格。
- `@media (max-width: 1199px)`：`.page-scroll` 内边距收窄为 `14px 16px 24px`，`.panel-grid-2` 与 `.panel-grid-2.asym` 折回单列。

## 自动化检查

四条命令在 `web/ui` 下实跑，全部通过：

- `npx tsc --noEmit`：退出码 0。
- `npm test -- --run`：8 个测试文件、192 个用例全部通过。
- `npm run build`：通过，产物 `index-CgLxSsX0.css` 43.58 kB、`index-dFxAasUa.js` 699.26 kB。
- 静态扫描（递归 `web/ui/src` 下 56 个 `.ts`/`.tsx`）：`#hex` 硬编码 0 处；原生 `alert/confirm/prompt` 调用 0 处（区分大小写口径，避免误判 `handleConfirm(` 一类函数名）。

范围核对：`git status --short` 仅显示上述 8 个前端文件为已修改，另有未跟踪的 `docs/evidence/stage5a-layout-shots/`（本轮留档）与 `docs/hex/`（按约定排除）。`engine/`、`web/api/`、`profiles/`、`cases/`、`docs/pdf/`、`data/raw/` 无改动。当前 `HEAD = 0acfcba`（本地领先 1，未推送），`origin/main = 2f63c3c`。

## 隔离实测环境

隔离后端 `uvicorn web.api.main:app` 监听 `127.0.0.1:8765`，静态托管 `web/ui/dist` 加 `/api` 反代监听 `127.0.0.1:8766`，headless Edge 通过 CDP `127.0.0.1:9333` 驱动；工作区与 SQLite 指向 `%TEMP%\layout-5a-layout`，基准案例保持仓库只读路径。驱动为自写 Node 22 CDP 脚本，零第三方依赖。启动后 `GET /api/health` 返回 `status=ok`、`caseCount=2`，bootstrap 自动选中「精益壳体机加与仓储配送车间基准算例」。

实测覆盖 3 个视口（1440×900、1920×1080、1100×900）× 5 个模块页，另含流线页 From-To 矩阵页签、寻优页敏感性压测（实跑「运行产量扫表」）、高峰拥堵（实跑「运行高峰拥堵推演」）、治理页「发起治理审查」（写入隔离库以触发四模块网格）、流线页分栏拖拽与持久化。补做 2560×1440 超宽屏封顶探测 3 页。主轮共 29 步。

## 实测指标

### 1440×900

| 页面 | 内容宽（px） | 宽幅档 | 页面横向溢出 | 关键并排/列数 |
| --- | --- | --- | --- | --- |
| 流线与热力分析 | 1313 | wide（上限 1760） | 无 | 左表 630 / 分隔 14 / 右预览 669；3 处 `.table-scroll` 均未触发滚动 |
| 流线·From-To 矩阵 | 1328 | wide | 无 | 分栏 637 / 14 / 677；矩阵 1 处 `.table-scroll` |
| 基础数据台账 | 1328 | standard（上限 1560） | 无 | 卡片 3 列 × 433 |
| 多方案横向对比 | 1328 | wide | 无 | 导读 558 / 强度变化 756（`asym`）；主表独占整行 |
| 治理审查与签认 | 1313 | standard | 无 | 硬约束 650 / 不可达 650；四模块 2 列 × 633.5；1 处 `.table-scroll`（发起审查后 2 处） |
| 自动排布寻优 | 1313 | standard | 无 | 目标权重 650 / 可移动工位 650；候选槽位独占整行 |
| 寻优·敏感性压测 | 1328 | standard | 无 | 2 处 `.table-scroll` 均未触发滚动 |
| 寻优·高峰拥堵 | 1313 | standard | 无 | 参数触发区 650 / 高峰假设卡 650；2 处 `.table-scroll` |

### 1920×1080

| 页面 | 内容宽（px） | 宽幅档 | 页面横向溢出 | 关键并排/列数 |
| --- | --- | --- | --- | --- |
| 流线与热力分析 | 1760 | wide（触顶封顶） | 无 | 左表 845 / 14 / 右预览 901 |
| 基础数据台账 | 1560 | standard（触顶封顶） | 无 | 卡片 4 列 × 379.5 |
| 多方案横向对比 | 1760 | wide | 无 | 导读 742 / 强度变化 1004 |
| 治理审查与签认 | 1560 | standard | 无 | 硬约束 773 / 不可达 773；四模块 2 列 × 757 |
| 自动排布寻优 | 1560 | standard | 无 | 目标权重 773 / 可移动工位 773 |
| 寻优·敏感性 / 高峰拥堵 | 1560 | standard | 无 | 触发区 773 / 假设卡 773；各 2 处 `.table-scroll` |

### 1100×900（窄屏回退）

| 页面 | 内容宽（px） | 页面横向溢出 | 回退结果 |
| --- | --- | --- | --- |
| 流线与热力分析 | 997 | 无 | 分栏折回单列（分隔条隐藏），3 处 `.table-scroll` 未触发滚动 |
| 基础数据台账 | 1012 | 无 | 卡片 2 列 × 499 |
| 多方案横向对比 | 997 | 无 | 并排折回单列；主表在 `.table-scroll` 内横向滚动（`scrolling=1`） |
| 治理审查与签认 | 997 | 无 | 硬约束/不可达折回单列；四模块仍 2 列 × 475.5 |
| 自动排布寻优（含两个子页签） | 997 | 无 | 全部 `.panel-grid-2` 折回单列，无错位 |

### 2560×1440（超宽屏封顶补测）

| 页面 | 内容宽（px） | 宽幅档 | 页面横向溢出 |
| --- | --- | --- | --- |
| 流线与热力分析 | 1760 | wide（封顶） | 无 |
| 基础数据台账 | 1560 | standard（封顶） | 无 |
| 多方案横向对比 | 1760 | wide（封顶） | 无；并排仍为 2 列，未被拉伸至整屏 |

## 对照验收口径的结论

- **无横向页面溢出**：全部步骤 `docOverflowX=false`、`pageOverflowX=false`；1440 与 1920 下越界元素计数为 0。唯一 `overflowing=5` 出现在 1100 的对比页主表（表格右边界 1172 > 视口 1100），但已被外层 `.table-scroll` 接管为容器内滚动，页面本身无溢出。
- **边距匀称、不贴边**：1440 下左右内边距实测 28px（测量值含 56px 左侧导航栏：左 84 = 56 + 28、右 28；出现垂直滚动条时右余 43 = 28 + 15）。1100 下收窄为 16px（左 72 = 56 + 16）。1920 下 standard 页内容宽触顶 1560、左右各余约 152px，wide 页触顶 1760、左右各余约 45–52px（该步骤含 15px 垂直滚动条时右余约 60px），余量由内边距与居中留白共同构成，均未顶满贴边。
- **并排不过满**：并排卡片在 1440 下为 558/756 与 650/650，1920 下为 742/1004 与 773/773，间距固定 14px；超宽屏由 1760/1560 封顶，未被拉伸。
- **窄屏折回单列无错位**：1100 下所有 `.panel-grid-2` 计算列数为 1，分栏分隔条隐藏，卡片与表格无重叠或错位。
- **宽表不再被挤窄**：1440 与 1920 下所有 `.table-scroll` 均未触发横向滚动（`scrolling=0`），表格获得完整宽度。
- **分栏拖拽与持久化未回归**：拖拽后 `localStorage['layout.flows.leftPct']` 由 `48` 变为 `57.7`，`--flows-left` 同步更新，刷新后保持。
- **运行期事件**：29 步全程页面异常 0、控制台错误 0、HTTP 4xx/5xx 0。

## 截图与原始数据

留档目录 `docs/evidence/stage5a-layout-shots/`，共 46 张 PNG 与 2 份 JSON：

- 三视口主轮 43 张：`{1100x900,1440x900,1920x1080}-{flows-top,flows-bottom,flows-matrix,ledger-top,ledger-bottom,compare-top,compare-bottom,governance-top,governance-bottom,governance-review,optimize-top,optimize-bottom,optimize-sensitivity,optimize-congestion}.png`，另加 `1440x900-flows-splitter-dragged.png`。
- 超宽屏补测 3 张：`2560x1440-flows.png`、`2560x1440-ledger.png`、`2560x1440-compare.png`。
- 原始测量：`run1-report.json`（29 步全量测量与事件汇总）、`probe-2560.json`（2560 封顶探测）。

## 说明与待拍板

- 对比页「导读 + 强度变化」并排位置实现为主表**上方**（保持导读位于页面首位、阅读顺序不回归）；规格允许上方或下方，如需改为下方请指示。
- 治理页三块窄面板中只并排了「硬约束阻断 + 不可达断路」，「预警提示」保持整行以避免第三格空洞；是否改为三块全入网格待拍板。
- 1100 窄屏下对比页主表首列被压缩为竖排窄列（表格在容器内横向滚动，页面无溢出）。是否需要在更窄屏下进一步收紧列宽或设置表格最小宽度，未给口径，本轮未改动。
- 寻优页求解设置在当前情景为只读（现状基线方案已批准），「目标权重 / 可移动工位」并排是在只读态下验证的；编辑态下两表仍为同一 `.panel-grid-2` 容器，结构一致但未单独实测。
- 上一阶段遗留项未变：本地 `0acfcba` 是否推送、主画布 pair 聚光灯未单独实测、矩阵歧义单元格未前置拦截、`#43` 报错文案是否脱敏、撤回本步后 dirty 仍为 true、cad extra 与 Pillow 口径。
