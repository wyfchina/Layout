# 阶段 2 验证证据：全模块页落地、2A 审计细节修正与阶段 2 收口验收

- 验证日期：2026-12-25
- 运行环境：Windows 本地 PC + PowerShell 7.6.4；Python 3.12（`C:\Users\吴一帆\AppData\Local\Programs\Python\Python312\python.exe`）；前端 Node **v22.23.2** / npm 10.9.8 / vite 8.4.6 / vitest 5.1.2 / TypeScript 7.1.2（与任务指令所称 Node 版本不一致，沿用阶段 2A 结论）
- 基准算例：`cases/benchmarks/bm_mfg_wh_01`（只读，验证全程未改动）
- 硬约束遵守情况：未改动 `profiles/`、`cases/benchmarks/bm_mfg_wh_01/`、`docs/pdf/`、`data/raw/` 与已冻结的 `profiles/schemas/bundles/calculation_receipt.schema.json`；后端继续复用阶段 1 `engine/` 纯函数；浏览器核验全程用 `LAYOUT_WORKSPACES_DIR` / `LAYOUT_DB_PATH` 指向 `%TEMP%\layout-stage2b`（2B 主核验）与 `%TEMP%\layout-stage2c`（复审后 4 项补丁复测），**项目 `output/` 未被写入**
- 交付状态：**本轮（含复审后 4 项收尾补丁）未做任何 git 提交**（仓库 HEAD 仍为 `1cb410f`）。`git status --porcelain` 中已跟踪文件的修改仅 2 处，均来自阶段 2B 主体轮次：`docs/README.md`（证据索引）与 `docs/web-workbench-design.md`（§3.3 接口表补为 16 个接口并新增 2 行 DELETE、KPI 卡 3/4 描述、放置模式优先与「工程页签双视角约束」条款）；**复审后 4 项补丁轮次未再改动设计文档**。其余为本轮新增未跟踪文件（`web/api/`、`web/ui/`、`tests/test_api.py`、`docs/evidence/`）；`web/ui/node_modules` 与 `web/ui/dist` 已被 `.gitignore` 覆盖

## 1. 阶段 2B 交付清单

### 1.1 阶段 2A 复审顺手修正项（6 小项）

| # | 修正项 | 实现位置 | 核验方式与证据 |
| :--- | :--- | :--- | :--- |
| 1 | 第 3 张 KPI 卡默认主值「日总搬运工时」、副文「叉车 X · 手推车 Y · 年化成本 Z 元」，点击卡片/角标在「日总搬运工时」与「年化运行成本（元/年）」间互换主副；`unreachableCount > 0` 时保留成本口径不完整提示 | `web/ui/src/components/KpiOverlay.tsx`（`KpiCard` 新增 `badge`、`.kpi-swap-btn`） | 浏览器实测：切换前 `日总搬运工时 4.67 h/日`（副文 `叉车 3.31 · 手推车 1.37 · 年化成本 103,205 元`）→ 点击后 `年化运行成本 103,205 元/年`（副文 `日总搬运工时 4.67 h/日 · 叉车 3.31 · 手推车 1.37`）→ 再点恢复；断路时标题行显示徽标「成本口径不完整」（`35-kpi3-cost-primary.png`、`13-station-deleted.png`、`31-heatmap-delta-markers.png`、`items-report.json`） |
| 2 | 第 4 张 KPI 卡主值改为 `hardCount + unreachableCount`，标题「硬阻断与断路」 | `KpiOverlay.tsx` | 截图实测：s01 `1 条`（硬约束 1 · 预警 1 · 断路 0）、s03 `3 条`（硬约束 2 · 预警 1 · 断路 1）、删除工位后的草稿 `4 条`（硬约束 1 · 预警 1 · 断路 3），不再出现「仅断路时大字显示 0 条」 |
| 3 | 热力「较现状增减」从 `comparison` 对应情景行的 `heatmapSummary.deltaTotalIntensity` 读取，草稿预览时用当前 `evaluation.heatmapSummary` 减基线工位强度 | `web/ui/src/components/CanvasStage.tsx` | 浏览器实测：s01 基线差值层无标记（svg 379→371，本基准 `deltaTotalIntensity` 全为 0）；删除草稿流线 `flow-pr-08` 后出现 2 个 `−10` 差值标记（原料货架区、CNC 精加工区，svg 354→363，`31-heatmap-delta-markers.png`、`delta-report.json`） |
| 4 | 新建禁行区阻断寻路：`addObstacle` 对 `no_go_zone` 置 `blocksRouting: true` | `web/ui/src/store/useWorkbench.ts`（附注释引用 `docs/metrics-and-routing-spec.md` §4.1） | 浏览器实测：草稿新增「草稿禁行区」→ 属性栏「阻断搬运路径：是」→ `Ctrl+S` 落盘后 `GET /api/cases/bm_mfg_wh_01/scenarios/s01_baseline-draft` 返回 `obstacleType=no_go_zone`、`blocksRouting=true`（`38-no-go-zone-placed.png`、`39-no-go-zone-saved.png`、`items-report.json`）；后端 `engine/solvers/routing.py` 按 `blocksRouting` 判定阻断，`tests/test_routing.py` 已覆盖 |
| 5 | 重叠面积单位显示 `m²` | `web/ui/src/components/DiagDrawer.tsx` | 截图实测：s03 画布标注重叠红框「重叠 4.0m²」，合规审查页「实测 / 要求 4.00 m² / 0.00 m²」，工程折叠块 `measuredValueM: 4（单位 m²）`（`17-s03-fault-canvas.png`、`33-governance-business.png`、`34-governance-engineering.png`） |
| 6 | 业务视角去英文代号：设备工时/车队用中文 `displayName`，端口类型与属性栏副标题在业务视角用中文标签 | `web/ui/src/components/Inspector.tsx`、`web/ui/src/utils/labels.ts` | 浏览器实测：指标页签业务视角 `工时 · 2 吨电动叉车 / 人工手推周转车`、`车队 · 2 吨电动叉车 / 人工手推周转车`；工程视角附 `（eqp-forklift-2t）`/`（eqp-cart-manual）`（`36-inspector-metrics-business.png`、`37-inspector-metrics-engineering.png`、`tabs-report.json`）；全视图扫描业务视角 0 处内部编号（见 §4.4） |

### 1.2 5 个正式模块页（`components/ModulePages.tsx` 已删除，改为 `web/ui/src/pages/`）

| 页面 | 文件 | 浏览器核验（1440×900） |
| :--- | :--- | :--- |
| 流线与热力分析 | `pages/FlowsPage.tsx` | 通道段负荷排行条形图 + 工位搬运强度热力表 + 全量流线筛选表共 32 行；类别（工艺路线/起止频次/主观关系）与搬运方式筛选；点击首行跳回画布并选中通道段（`19-page-flows.png`、`19b-flows-row-jump-canvas.png`）；点击流线行跳回画布并选中流线（`28-flow-selected.png`） |
| 基础数据台账 | `pages/LedgerPage.tsx` | 5 个页签（工位/物料/搬运设备/安全间距规则/未批准假设），业务视角为中文单据卡片、工程视角可展开规范字段与原始 JSON；「未批准假设」页签带强制提示（`20-page-ledger.png`、`24-page-ledger-assumptions.png`） |
| 多方案横向对比 | `pages/ComparePage.tsx` | 结论导读 + 4 行对比表；s01 不参与排名（存在 1 条硬约束阻断）、年化成本 103,204.86、回收期「基线方案不计算回收期」；s02 参与排名（排名得分 100.00%）、3,160.0 m/日、56.21%、95,114.58 元、回收期 14.83 年「基于未批准假设」、较基线总距 −45.89%、较基线成本 −7.84%；s03 不参与排名（1 条不可达 + 2 条硬约束）、4,908.3、59.79%、91,421.37、回收期「OPEX 口径不完整，回收期同口径置空」；「工位搬运强度较现状变化」表与「导出 HTML 报告」按钮（`21-page-compare.png`、`42-compare-export.png`） |
| 合规与安全审查 | `pages/GovernancePage.tsx` | 硬约束阻断 2 条 + 不可达断路 1 条 + 预警 1 条，三段式中文；下方 `GET /api/cases/{case_id}/receipts` 回执审计流水，业务视角仅显示情景/最近计算时间/入库状态，工程视角显示回执编号、引擎版本、锚点/布局哈希、入库时间并可展开 7 项分视图 SHA-256；保留阶段 3 对抗式前提证伪说明区（`22-page-governance.png`、`33-governance-business.png`、`34-governance-engineering.png`） |
| 自动排布预览（阶段 3 占位） | `pages/OptimizePage.tsx` | 读取当前情景 `views.solver_opt`，展示可移动工位、候选槽位、允许旋转角、目标权重与求解限时共 12 行，并明确标注阶段 3 接入求解器后启用执行（`23-page-optimize.png`） |

### 1.3 画布收尾增强与草稿删除闭环

- **后端新增 2 个删除接口**（现共 16 条路由：2A 的 14 条 + 2B 的 2 条）：
  - `DELETE /api/cases/{case_id}/scenarios/{scenario_id}/elements/station/{role_id}`：仅可写草稿工作区（只读基准 403 `FORBIDDEN_READONLY_BENCHMARK`）；锁定工位 409 `ELEMENT_LOCKED`、不存在 404 `ELEMENT_NOT_FOUND`；从 `layout_2d.placements` 移除，若属草稿新增主锚点且无引用则同步清理工作区 `anchors.json`（`removedAnchor=true`），有引用时保留主锚点、引用流线转为断路（`reasonCode=NO_AISLE_ACCESS`）；写前过 `validate_anchors` + `validate_view` 双校验，重算并入库回执。
  - `DELETE /api/cases/{case_id}/scenarios/{scenario_id}/elements/flow/{flow_id}`：移除工作区 `anchors.json` 指定草稿流线，同步清理引用它的规范关系（`removedRelationIds`，如 `flow-su-01 → rel-005`），过 `validate_anchors` 并重算。
- **前端删除确认**：工位/流线/障碍/走廊删除统一走 Radix `AlertDialog`（`components/DeleteConfirmDialog.tsx`），全站零 `window.confirm`。浏览器实测工位（`12-delete-confirm-dialog.png`：「确认移除工位 / 对象：CNC 粗加工区」）与流线（`29-flow-delete-confirm.png`：「确认移除搬运流线 / 对象：B端盖原料配送至精加工」）两条路径；障碍与走廊走同一组件与同一 `requestDelete/confirmDelete` 流程（未单独截图）。
- **右键走廊快捷调净宽**：通道段右键菜单与属性栏均提供 `净宽 1.8 m / 3.0 m / 3.5 m`（`09-edge-context-menu.png`、`10-edge-width-switched.png`），切换后同步更新 `allowedModes` 并触发 150 ms 防抖后端重算。
- **画布矢量图导出与快捷键**：顶栏导出菜单含「导出多方案对比报告（HTML）/ 导出当前画布矢量图（SVG）/ 下载当前计算回执（JSON）/ 复制多方案摘要（文本）」（`41-export-menu.png`）；实测 SVG 落盘 `bm_mfg_wh_01-s01_baseline.svg`（77,785 字节，`<?xml …><svg class="layout-svg" …>`，内联 tokens.css 与 app.css）、HTML 落盘 `bm_mfg_wh_01-comparison.html`（76,490 字节）、回执落盘 `s01_baseline-receipt.json`（3,507 字节）；对比页「导出 HTML 报告」按钮在清空下载目录后单独复验同样落盘（`export-report.json`、`42-compare-export.png`）。快捷键 `T`（底部抽屉）、`?`（Radix `Dialog` 快捷键帮助）、`Delete`（删除选中草稿元素）均实测（`02-help-dialog.png`、`03-drawer-open.png`、`12-delete-confirm-dialog.png`）。
- **底部抽屉收起态摘要**补充「较基线 PR 总距」百分比（如删除工位后 `较基线 PR 总距 -18.32%`、删除流线后 `-21.92%`、s02 `-45.89%`、s03 `-15.95%`）。

### 1.4 阶段 2B 独立复审后的 4 项收尾补丁

复审整体通过后追加 4 项轻量补丁（不改 `profiles/`、`cases/`、`docs/pdf/`、`data/raw/` 与设计文档），核验脚本 `patch-check.mjs`（临时，不入库）**27 步全过、console error 0**，报告见 `patch-report.json`。

| # | 补丁 | 实现位置 | 核验方式与证据 |
| :--- | :--- | :--- | :--- |
| 1 | 属性栏「工程」页签业务视角默认折叠 | `web/ui/src/components/Inspector.tsx`：新增 `TechFold`（`<details className="tech-fold" open={viewMode === 'engineering'}>` + 中文摘要「工程原始标识（业务视角默认折叠）」），概览/工位/流线/通道段/通道节点/障碍 6 个面板的「工程」页签内容统一包入；原「以上为工程视角原始标识，业务视角下默认折叠」提示由摘要取代 | 业务视角：`details.open=false`，面板渲染文本仅中文摘要，**不直出**回执编号、情景 ID 与分视图 SHA-256；点击摘要可手动展开查看工程标识、再次点击可收起（切换视角前不会被 React 重置）；工程视角 `open=true` 且可见回执编号；切回业务视角后重新折叠（`43-inspector-eng-fold-business.png`、`44-inspector-eng-fold-engineering.png`） |
| 2 | 放置模式优先于选中已有元素 | `web/ui/src/components/CanvasStage.tsx`：`handleClick` 将 `if (pendingPlace)` 前置到 `if (ctxElement)` 之前（原分支删除）；配套 `web/ui/src/store/useWorkbench.ts` 的 `setTool` 增加清空 `pendingPlace`，避免放置模式与连走廊/测距/平移互相抢占点击 | 草稿中选「禁行区」后点击既有工位 `role-wh-raw`（命中元素为工位 `<path>`）→ 新增 `obs-draft-01`、属性栏为「障碍详情」、未选中既有工位、放置模式自动退出；选「隔墙」后点击既有走廊 `e-mn2-en`（命中元素为走廊 `<line>`）→ 新增 `obs-draft-02`、未选中既有走廊（`45-place-over-existing.png`） |
| 3 | 「1.8m 窄门」徽标避让走廊灰带 | `CanvasStage.tsx`：徽标 `<g>` 从 `ObstacleLayer` 移至 `AisleLayer` 末尾绘制，`ObstacleLayer` 中仅供徽标使用的派生变量一并删除 | DOM：徽标为 `#layer-aisles` 根 `<g>` 的最后一个子节点，`#layer-obstacles` 内不再绘制；放大截图确认徽标四边圆角边框完整可见、底边不再被走廊灰带覆盖（`46-door-badge.png`、`46b-door-badge-zoom.png`） |
| 4 | 对比页副标题业务视角去英文 | `web/ui/src/pages/ComparePage.tsx`：新增 `PERIOD_LABEL`（`per_day → 每日`）与 `RANKING_RULE_FIELD` 正则，业务视角隐藏 `（isEligibleForRanking=true）`，工程视角保留原文 | 业务视角副标题「评估周期 每日 · 排名口径：仅当硬约束违约为 0 且不可达流线为 0 时参与排名；…」**不含** `per_day` 与 `isEligibleForRanking`；工程视角保留 `per_day` 与 `（isEligibleForRanking=true）`（`47-compare-lead-business.png`、`48-compare-lead-engineering.png`） |

## 2. 后端回归测试与静态检查

```powershell
Set-Location 'C:\AI\Layout'; $env:PYTHONPATH='C:\AI\Layout'
& 'C:\Users\吴一帆\AppData\Local\Programs\Python\Python312\python.exe' -m pytest -q
# → 67 passed，退出码 0（阶段 1 的 53 条 + tests/test_api.py 14 条）
& 'C:\Users\吴一帆\AppData\Local\Programs\Python\Python312\python.exe' -m ruff check engine web scripts tests
# → All checks passed!（0 错误，退出码 0）
```

复审后 4 项补丁轮次在最终代码上重跑，结果一致：`pytest -q` 67 项全过（退出码 0）、`ruff check engine web scripts tests` → `All checks passed!`。

`tests/test_api.py` 本轮新增 2 条：

| 测试 | 校验内容 |
| :--- | :--- |
| `test_delete_elements_rejected_on_readonly_benchmark` | 只读基准删除工位/流线一律 403 `FORBIDDEN_READONLY_BENCHMARK`，基准 9 份 JSON SHA-256 不变 |
| `test_delete_station_and_flow_elements` | 无引用草稿工位连同主锚点一并清理（`removedAnchor=true`，`anchors.json` 与磁盘 `layout_2d` 均无残留，回执 `scenarioId` 正确）；有引用工位仅移除放置、引用流线转 `NO_AISLE_ACCESS`；删除流线清理主锚点并同步清理规范关系（`removedRelationIds=["rel-005"]`）；锁定工位 409 `ELEMENT_LOCKED`、不存在元素 404 `ELEMENT_NOT_FOUND`；全部删除动作只写草稿工作区，基准 9 份哈希不变 |

## 3. 前端单测、构建与静态自检

```powershell
Set-Location 'C:\AI\Layout\web\ui'
npm test        # → 1 passed file / 12 passed tests（src/utils/coords.test.ts）
npm run build   # → tsc --noEmit 0 错误 + vite build 通过（2348 modules，约 0.85 s）
```

- 构建产物：`dist/index.html` 0.41 kB、`dist/assets/index-<hash>.css` 29.21 kB（gzip 5.98 kB）、`dist/assets/index-<hash>.js` 442.42 kB（gzip 133.54 kB）；复审后 4 项补丁轮次重跑为 442.69 kB（gzip 133.65 kB，2348 modules）。
- 复审后 4 项补丁轮次在最终代码上重跑：`npm test` → 12 passed、`npm run build`（`tsc --noEmit && vite build`）0 错误；静态自检复跑仍为 0 命中。
- 静态自检：`web/ui/src` 全目录 `window.alert` / `window.confirm` / `window.prompt` **0 处**；`.tsx` 与 `.ts` 内 `#hex` 硬编码色值 **0 处**（着色一律 `var(--…)`）。
- 前端不计算或估算 TVD / 效率 / 工时 / OPEX / 回收期 / 违约判定，全部读后端回执。两处属**回执值展示归并**，需在评审时知悉：① KPI 第 3 卡的「日总搬运工时」为回执 `metrics.handlingHoursByEquipment` 的合计与按搬运方式分组；② 热力「较现状增减」在草稿预览时为「当前预览回执工位强度 − 基线情景回执工位强度」两条后端回执相减（`calculation_receipt.schema.json` 已冻结，后端回执无总工时字段）。

## 4. 真实前后端联调与 1440×900 视口核验

### 4.1 方法与环境

- 内置浏览器（`bib`）视口报告 0×0、`screenshot()`/`getState({screenshot:true})` 返回 `snapshot_failed`、`Page.captureScreenshot` 返回 `UNSUPPORTED_CAPABILITY`，无法出图；改用本机 headless Edge（`--headless=new --remote-debugging-port --user-data-dir=<临时> --window-size=1440,900`）+ Node 22 内置 `WebSocket`/`fetch` 直连 CDP 的临时驱动脚本。
- 固定定位的 portal 层（Radix Dialog/AlertDialog/DropdownMenu）必须用 `Page.captureScreenshot {captureBeyondViewport:true, clip:{x:0,y:0,width:1440,height:900,scale:1}}` 才出图。
- 后端 uvicorn `127.0.0.1:8000` + 前端 Vite dev `127.0.0.1:5173`（`/api` 代理到 8000），工作区与 SQLite 隔离到 `%TEMP%\layout-stage2b`（复审后 4 项补丁复测用 `%TEMP%\layout-stage2c`，跑前重置工作区与 SQLite）；核验脚本为临时脚本，**不入库**，截图与 JSON 报告已入库 `docs/evidence/stage2-shots/`。
- 全部核验轮次 console error 均为 0（主核验 27 步、补充核验 7 步、脱敏扫描、2A 修正项与导出核验、复审后 4 项补丁复测 27 步）。

### 4.2 主核验（27 步，`report.json`）

| 步 | 关键实测 |
| :--- | :--- |
| 01 s01 画布 | KPI `5,840.0 m/日` / `61.20%` / `4.67 h/日`（叉车 3.31 · 手推车 1.37 · 年化成本 103,205 元）/ 硬阻断与断路 `1 条`；8 工位、13 走廊、13 流线、2 处净距虚线；抽屉 `流线 13 · 不可达 0 · 走廊 13 · 障碍 2 · 对比情景 3` |
| 02–04 | `?` 快捷键帮助（Radix `Dialog`，rect 500,138,440,624）、`T` 底部抽屉、`D` 诊断抽屉 |
| 05–06b | 图层弹窗开启热力 → 绝对强度（svg 370→379）→ 较现状增减（379→371，基线差值全 0 无标记） |
| 07–08 | 克隆为草稿（弹窗 rect 500,255,440,390）→ 状态「草稿 · 已保存」，toast「已克隆为可写草稿（候选未批准 · 推演建议）」，对比情景 3→4 |
| 09–10 | 右键 `e-door` 菜单（净宽 1.8 m 当前 / 3.0 m / 3.5 m）→ 切 3.0 m 后状态「草稿 · 有未保存改动」。（注：脚本为避免遮挡通道段命中区，临时关闭了搬运路线/热力/违约标注三层，故 09 截图无流线，10 已恢复） |
| 11 | 拖拽 `role-cnc-01` 预览：KPI `6,220.3 m/日` / `56.85%` / `4.73 h/日` / `2 条`（`POST .../evaluate` 草稿预览，未落盘） |
| 12–14 | 单击选中 + `Delete` → AlertDialog「确认移除工位 / 对象：CNC 粗加工区」（rect 500,343,440,215）→ 确认后 roles 8→7、flows 13→10、不可达 3、KPI `4,770.0`（较基线 −18.32%）/ `65.08%` / `3.69 h/日` + 徽标「成本口径不完整」/ 硬阻断与断路 `4 条`，toast「已保存草稿布局并写入计算回执」「已移除工位并重算评估」→ `Ctrl+S` 保存 |
| 15–18 | 情景下拉 4 项（含草稿）→ s02（`3,160.0` / `56.21%` / `4.25 h/日` / `0 条`）→ s03（`4,908.3` / `59.79%` / `4.21 h/日` / 硬约束 2 · 预警 1 · 断路 1，重叠红框「重叠 4.0m²」、净距虚线 `2.00m < 4.0m` 与 `5.10m < 6.0m`、「路径不可达」标记且无穿墙直线）→ 工程视角（svg 374→393） |
| 19–24 | 5 个模块页（流线 32 行 / 台账 5 页签 / 对比 4 行 / 合规 2 行 / 排布 12 行）+ FlowsPage 行点击跳回画布 + 台账「未批准假设」页签 |

### 4.3 补充核验（7 步，`delta-report.json`）

切换到草稿 → 元素库「新建草稿工位」弹窗（rect 500,241,440,418）与「新建草稿流线」弹窗（rect 500,188,440,525）可见 → FlowsPage「全量流线明细」点击 `B端盖原料配送至精加工` 行跳回画布并选中（属性栏「流线详情 / 流线」）→ `Delete` → AlertDialog「确认移除搬运流线 / 对象：B端盖原料配送至精加工」（rect 500,352,440,196）→ 确认后 flows 10→9、toast「已移除流线并重算评估」、KPI `4,560.0`（较基线 −21.92%）/ `64.40%` / `3.55 h/日` → 开启热力「较现状增减」出现 2 个 `−10` 差值标记（svg 354→363）。

### 4.4 业务视角去内部编号 / 英文枚举核验（`mask-report.json`、`tabs-report.json`）

- 三段式正文：s03 诊断抽屉与合规审查页在业务视角下正文 0 处内部编号、0 处英文枚举，断路文案显示为「终点接入节点"东走廊-发货口（已断连）"没有连接任何通道边（走廊被切断）」与「标记为"路径不可达"」；工程视角折叠块保留原文（`foldHasRawNodeId=true`）。
- 全视图扫描（业务视角，`document.body.innerText` + SVG `<text>`）：画布、流线、台账（含 5 个页签）、对比、合规、排布 6 个视图与诊断抽屉，id 类（`n-*/role-*/flow-*/eqp-*/rule-*/obs-*/rcpt-*/pr-*/ft-*/su-*`）、英文枚举（`UNREACHABLE`/`STATION_OVERLAP`/`hard_gate`/`process_routing`/`forklift` 等）与代码路径（`/api/`、`.json`、`var(--`）**全部 0 命中**；同法扫描工程视角可正常命中 19 个内部编号，说明扫描口径有效。
- 指标页签：业务视角设备显示中文名，工程视角附原始设备 id（见 §1.1 第 6 项）。

### 4.5 核验脚本自身的一处修正

Radix `Tabs` 会保留未激活面板并置 `hidden`，首版探针用 `document.querySelector('.inspector-body')` 读到了隐藏的「基础」面板，导致指标页签核验结果为空；改为只读可见面板后复测通过（应用本身无缺陷）。

## 5. `docs/web-workbench-design.md` §7 七条验收标准逐条核对

| # | 标准 | 结论 | 证据 |
| :--- | :--- | :--- | :--- |
| 1 | 只读基准 `PUT` 保存返回 403；克隆/保存仅写 `output/workspaces/`；基准 9 份 JSON 哈希与黄金表一致 | 通过 | `test_readonly_benchmark_rejects_all_writes`、`test_clone_evaluate_put_persists_and_stores_receipt`、`test_benchmark_json_hashes_unchanged_after_all_writes`；隔离核验（项目 `output/` 无 `workspaces`）；§6 哈希表 |
| 2 | 契约写前拦截与新增双校验（注入未定义顶层字段/权威属性、非法字段 → 422 且不改磁盘；合法新增仅写工作区并强制 `candidate_not_approved`） | 通过 | `test_layout_2d_contract_violations_return_422`（`VIEW_FIELD_NOT_ALLOWED` / `AUTHORITY_LEAK_TO_VIEW`，磁盘保持原样）、`test_add_station_and_flow_elements`（双校验 + 强制权威状态 + `CONTRACT_VIOLATION` / `DANGLING_ROLE_REF`） |
| 3 | 草稿移动工位触发 `POST .../evaluate` 且与阶段 1 引擎一致；s03 画布须显示重叠红框、2 条净距虚线与 `flow-pr-07` 断路警示且不画穿墙直线 | 通过 | `11-drag-preview.png`（预览 KPI 6,220.3 / 56.85% / 4.73 h/日）、`17-s03-fault-canvas.png`（重叠 4.0m²、2.00m<4.0m、5.10m<6.0m、路径不可达、无穿墙直线） |
| 4 | 前端 s01/s02/s03 的 KPI、排名资格（s01 与 s03 不参与排名）与回收期（s02=14.83 年、s03=—）与后端回执一致 | 通过 | `01`/`16`/`17` 画布 KPI；`21-page-compare.png` 与 `42-compare-export.png` 对比表（s01/s03 不参与排名、s02 14.83 年「基于未批准假设」、s03「OPEX 口径不完整，回收期同口径置空」）；`test_compare_passthrough_and_persist` |
| 5 | 仅改草稿 `heatmap_viz.json` 配色并保存后 `anchorSha256` 与 `layout2dViewSha256` 不变、距离与工时不变 | 通过（测试覆盖） | `test_heatmap_put_only_changes_heatmap_hash`（两个哈希不变、仅 `heatmapViewSha256` 变化、`receipt.metrics` 不变）、`test_benchmark_golden.py::test_golden_6_view_hash_isolation`；浏览器端未做该操作（只读基准 403） |
| 6 | 默认业务视角正文与卡片无英文枚举/代码路径/原始 JSON，违约与断路呈三段式中文；工程视角可看规范编号/枚举/分视图 SHA-256；全站零 `window.alert`/`window.confirm` | 通过（复审遗留项已收口） | §4.4 全视图扫描 0 命中、三段式中文、工程折叠块可见规范编号与 7 项分视图 SHA-256、静态 0 处 `window.alert/confirm/prompt`；复审指出的「属性栏「工程」页签在业务视角下仍可展开」已由 §1.4 补丁 1 收口——业务视角默认折叠、渲染文本仅中文摘要，工程视角默认展开（`43-inspector-eng-fold-business.png`、`44-inspector-eng-fold-engineering.png`、`patch-report.json`）；对比页副标题业务视角不再出现 `per_day` 与 `isEligibleForRanking`（补丁 4） |
| 7 | 后端 pytest（含新增 `tests/test_api.py`）与 ruff 全过、前端 `npm run build` 零错误与 `coords.ts` 单测通过、验证记录写入 `docs/evidence/stage2-verification.md` | 通过 | §2、§3、本文件 |

## 6. 基准资产与项目 `output/` 核查

`cases/benchmarks/bm_mfg_wh_01/` 9 份 JSON SHA-256 与 `docs/benchmark-mfg-wh-01-spec.md` 表 6 黄金值逐项一致（9/9）：

| 文件 | SHA-256 |
| :--- | :--- |
| `anchors.json` | `6cdf741a854c6793a6651298a696922891752f4ee9eddc90d50030c27b603452` |
| `assumptions.json` | `5fff2a9d60501471255ad5c02fd7501823ce49198aa3018492f492b484cc7b48` |
| `scenarios/s01_baseline/views/layout_2d.json` | `ec0651712dc4a84f11cf3b0cd7b1c3c8772528a8c85f78dd7014a2dc3f8034bb` |
| `scenarios/s01_baseline/views/heatmap_viz.json` | `9895fc5249d7637189dd46be063b1c5e21b949390bfe7082429501f287675779` |
| `scenarios/s01_baseline/views/blender_3d.json` | `3299330b081bf2493fea9f3f045989cb871427e31019398e224e3bab02058b56` |
| `scenarios/s02_improved/views/layout_2d.json` | `7a3ffbc4f940a0253361bb187789cd842bf4e8c865e690a6d28604f81a7fc600` |
| `scenarios/s02_improved/views/heatmap_viz.json` | `9895fc5249d7637189dd46be063b1c5e21b949390bfe7082429501f287675779` |
| `scenarios/s02_improved/views/solver_opt.json` | `1142f6832a57b614b333ab02200daaab22d1ba377de5d5a286e2a4837185e391` |
| `scenarios/s03_fault_injection/views/layout_2d.json` | `50463ff81cdfaae43aa2875e5b075cc7d85d7425908cfb65f6e20f8700781157` |

- 项目 `output/`：仅保留阶段 1 CLI 产物（`bm_mfg_wh_01/{s01,s02,s03}/receipt.json`、`comparison.html`、`comparison.json`、`layout.db`，修改时间 2026-12-25 07:08:13，本轮未变）与受版本控制的 `output/README.md`；**不存在 `output/workspaces/`**，无本轮冒烟残留（`output/*` 已被 `.gitignore` 覆盖，仅保留 README）。
- `%TEMP%\layout-stage2b` 与 `%TEMP%\layout-stage2c`（隔离工作区、SQLite、Edge profile、临时脚本、日志、下载件）已在验证完成后整体删除；本轮启动的 uvicorn、Vite dev 与 headless Edge 进程已停止，端口 8000 / 5173 已释放。
- 复审后 4 项补丁轮次再次复核基准 9 份 JSON SHA-256：**9/9 一致**；`output/layout.db` 修改时间仍为 2026-12-25 07:08:13，`output/workspaces` 仍不存在。

## 7. 验证过程中发现并修复的缺陷

1. **所有 Radix Dialog/AlertDialog 弹窗不可见**（此前无截图故未暴露）：`Dialog.Overlay` 与 `Dialog.Content` 是兄弟节点，而 CSS 假设卡片是遮罩子节点，实测 `.modal-card` computed `position: static`、父节点 `body`、rect `y=900` 落在视口外。修复 `web/ui/src/styles/app.css` 的 `.modal-card` 为 `position: fixed; top:50%; left:50%; transform: translate(-50%,-50%); z-index:46; max-height:92vh; overflow:auto;`（附注释）。
2. **草稿中单击未锁定工位被取消选中**：`setPointerCapture` 把 click target 重定向到画布容器。`CanvasStage.tsx` 新增 `pointerDownCtxRef`，`handleClick` 用 `target.closest('[data-ctx-type]') ?? pointerDownCtxRef.current` 回退。
3. **KPI 第 3 卡副文被相邻卡片裁切**（断路时副文「… · 存在断路流线，成本口径不完整」超宽）：改为标题行徽标 `<span className="kpi-badge">成本口径不完整</span>`（`KpiCard` 新增 `badge` 属性，`app.css` 新增 `.kpi-badge`），副文去掉该后缀，`title` 仍含完整提示。
4. **业务视角残留内部编号 / 英文枚举**：引擎诊断文案内嵌节点编号（`n-e-e`）、`（UNREACHABLE）` 与简写流线编号（`pr-02a`），HTML 报告导出器已有处理而前端缺失。新增 `web/ui/src/utils/labels.ts` 的 `businessText(text, {layout, flows})`（节点编号→节点中文 label 并登记「标签 编号」长键、流线编号→流线中文名、`（UNREACHABLE）`→去掉 / 残留→「路径不可达」，长键优先、未登记编号保持原样）；`RuleCards.tsx` 的 `ViolationCard`/`UnreachableCard` 在业务视角掩码三段式正文并在工程折叠块追加 `businessExplanation（原文）`；`DiagDrawer.tsx` 的「评估提示」业务视角掩码、工程视角显示原文。

## 8. 口径说明、已知限制与遗留

1. **放置模式与图层遮挡（优先级已收口，视觉问题遗留）**：`handleClick` 已改为放置优先（§1.4 补丁 2），实测可在既有工位/走廊上直接投放。两点既有行为需知悉：① 放置后 `addObstacle` 会自动选中新放置的元素（属性栏「障碍详情」），不再选中被点击的既有元素；② 图层顺序为 障碍 → 通道 → 工位，落在工位上方的禁行区会被工位填充遮挡（视觉不可见，DOM 与选中态可证），落在走廊上的隔墙腰部被走廊灰带覆盖。是否把障碍层提到工位层之上待确认。
2. **属性栏「工程」页签业务视角默认折叠（已收口）**：见 §1.4 补丁 1 与 §5 标准 6。
3. **`docs/web-workbench-design.md` §3.3 已同步为「16 个接口」**（阶段 2B 主体轮次补入 2 行 DELETE，并新增「工程页签双视角约束」与「放置模式点击已有走廊/工位优先执行放置」条款）；复审后 4 项补丁轮次按要求未再改动设计文档，当前文档与实现一致。唯一残留：`docs/README.md` 对该文档的一句话描述仍写「12 个 REST 接口」，本轮按「仅更新本留档」的口径未改，待确认是否一并订正。
4. `pyproject.toml` 未补 `fastapi` / `uvicorn` / `pydantic` / `httpx` 依赖（2A 起未决）。
5. `app.css`（19 处）与 `tokens.css`（97 处）仍有硬编码色值；验收要求仅限组件内，组件内已为 0，未收敛。
6. Node / npm 版本与任务指令不一致（实测 v22.23.2 / 10.9.8）。
7. **热力「较现状增减」数据事实**：对比接口返回的 4 个情景（s01/s02/s03/草稿）`heatmapSummary.deltaTotalIntensity` 全部为 0（强度由主锚点流线与产量决定，与布局位置和可达性无关），因此基准情景下差值层不绘制标记（`|delta| < 0.01` 时 return null）；仅在删除草稿流线后出现非零差值标记。
8. 阶段 1 遗留口径未变：s03 的 `annualOpex` 仍按可达集合保留在回执中（口径不完整，界面与 HTML 均已注明）；`metrics.sum_by_category` 的 `only_reachable` 分支语义可疑（未改）。
9. 核验脚本（`shots.mjs`、`delta-check.mjs`、`mask-check.mjs`、`items-check.mjs`、`tabs-check.mjs`、`export-check.mjs`、`patch-check.mjs` 等）为临时脚本，未入库；复现需按 §9 重建。
10. **切换工具会退出放置模式**：`setTool` 现同时清空 `pendingPlace`（补丁 2 的配套改动），避免放置模式与连走廊/测距/平移抢占点击；`Esc` 仍可单独取消放置模式。

## 9. 复现命令

```powershell
Set-Location 'C:\AI\Layout'
$py = 'C:\Users\吴一帆\AppData\Local\Programs\Python\Python312\python.exe'
$env:PYTHONPATH = 'C:\AI\Layout'

& $py -m pytest -q                                  # 67 passed
& $py -m ruff check engine web scripts tests        # All checks passed!
& $py -m uvicorn web.api.main:app --host 127.0.0.1 --port 8000   # 后端
Set-Location 'C:\AI\Layout\web\ui'; npm test; npm run build; npm run dev   # 前端（5173，/api 代理到 8000）
```

隔离验证（不污染 `output/`）可在启动 uvicorn 前设置 `$env:LAYOUT_WORKSPACES_DIR` 与 `$env:LAYOUT_DB_PATH` 指向临时目录；浏览器核验用 headless Edge + CDP，固定定位 portal 层截图需 `captureBeyondViewport:true` + `clip:{x:0,y:0,width:1440,height:900,scale:1}`。复审后 4 项补丁复测为 `node patch-check.mjs <输出目录>`（需先重置隔离工作区与 SQLite 并重启 uvicorn；`EDGE_PROFILE` 指向临时 Edge profile 目录）。

## 10. 证据文件索引（`docs/evidence/stage2-shots/`）

- 主核验 27 步：`01`–`24`（含 `06b`、`13b`、`19b`）PNG + `report.json`
- 补充核验 7 步：`25`–`31` PNG + `delta-report.json`
- 业务视角脱敏与全视图扫描：`32`–`34` PNG + `mask-report.json`
- 2A 修正项核验：`35`（KPI 主副互换）、`36`/`37`（指标页签业务/工程）、`38`/`39`（禁行区放置与落盘）+ `items-report.json`、`tabs-report.json`
- 导出核验：`41`（导出菜单）、`42`（对比页导出）+ `export-report.json`
- 复审后 4 项补丁复测 27 步：`43`（工程页签业务视角折叠）、`44`（工程视角展开）、`45`（放置优先：在既有工位/走廊上投放禁行区与隔墙）、`46`（窄门徽标整页）、`46b`（窄门徽标 4 倍放大）、`47`（对比页副标题业务视角）、`48`（对比页副标题工程视角）+ `patch-report.json`（`steps=27 passed=27 failed=0 consoleErrors=0`）
