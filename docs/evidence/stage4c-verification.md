# 阶段 4C-2 验证留档：DXF 四步导入向导与非矩形厂房边界画布升级

- 依据设计：`docs/stage4c-cad-dxf-import-design.md`（实施时为 v0.2 定版 §3 / §4 / §7 / §8 / §9 / §11；实施回写后为 v0.3）
- 实施范围：仅 `web/ui/**`、`docs/evidence/stage4c-verification.md`、`docs/evidence/stage4c-shots/`
  （与既有前端体验补丁留档 `stage4c2-verification.md` / `stage4c2-shots/` 明确区隔）
- 留档时间：2026-12-26（本地 UTC+8）
- 结论：前端回归 `tsc 0 error`、`vitest 7 files / 125 passed`、`build` 成功、静态扫描硬编码 `#hex 0`、原生弹窗 `0`；
  后端回归复跑 `pytest 248 passed`、`ruff` 全绿（本轮零后端改动）；
  隔离 `1440×900` headless Edge 端到端 9 项断言全 `true`、`consoleErrors=0`、`exceptions=0`、`badResponses=[]`；
  只读基准 9 份 JSON 指纹未变、项目 `output/` 14 项零写入。
- 提交状态：本轮前端与本留档已提交为 `bc42381`；第 7 / 8 节的收口回写随其后的文档提交入库（见第 8 节）。

## 1. 交付清单（相对仓库根 `C:\AI\Layout`）

| 相对路径 | 状态 | 说明 |
| --- | --- | --- |
| `web/ui/src/api/types.ts` | 修改 | `SolverCapabilities.dxfImport?: { available; version; reason }` + 阶段 4C-2 DXF 响应类型块（#38 图层清单 / 预检 / 落盘、#40 映射列表） |
| `web/ui/src/api/client.ts` | 修改 | `api.importDxfScenario()`（#38，`multipart/form-data`）与 `api.listDxfMappings()`（#40） |
| `web/ui/src/utils/stage4c.ts` | 新增 | 纯函数：文件前置校验（仅 `.dxf`、≤ 20 MB、`.dwg` 另存为指引）、中文标签映射、业务视角脱敏与泄漏探测、图层角色规则建议、映射表校验与组装、#38 `FormData` 组装、映射配置解析与套用 |
| `web/ui/src/utils/stage4c.test.ts` | 新增 | 33 条单测（文件门禁 / 中文标签 / 脱敏 / 规则建议 / 表单校验 / 组装 / 映射解析 / #38 提交体） |
| `web/ui/src/components/DxfImportDialog.tsx` | 新增 | DXF 四步导入向导（选文件读图层 → 刚体对齐与图层语义 → 零写盘预检复核 → 采纳为草稿），全提示走 Radix Dialog / Toast |
| `web/ui/src/components/canvasScene.tsx` | 修改 | `FloorLayer` 升级：非矩形厂房按 `floorBoundary` 真实顶点绘制闭合 `<path>`，网格线入 `<clipPath id="${idPrefix}floor-clip">` 裁剪组；矩形厂房保持既有 `<rect rx=3>`；标题文案兼容非矩形 |
| `web/ui/src/utils/coords.ts` | 修改 | 新增 `isAxisAlignedRect`（4 顶点或首尾重合 5 顶点、面积≈外包面积） |
| `web/ui/src/utils/coords.test.ts` | 修改 | 新增「厂房边界形状判定」3 条（共 21 条） |
| `web/ui/src/store/useWorkbench.ts` | 修改 | `dxfImportOpen` / `setDxfImportOpen` |
| `web/ui/src/App.tsx` | 修改 | 在 `<FloorplanDialog />` 之后渲染 `<DxfImportDialog />` |
| `web/ui/src/components/LayerPopover.tsx` | 修改 | 底图 chip 所在 `.layer-sub` 之后新增「导入 CAD（DXF）」入口 chip（只读基准不禁用） |
| `web/ui/src/styles/app.css` | 修改 | 新增 `.modal-card.wide`、`.dxf-steps`、`.dxf-row-fields`、`.dxf-modes` |
| `docs/evidence/stage4c-verification.md` | 新增 | 本留档 |
| `docs/evidence/stage4c-shots/` | 新增 | 8 张实测截图 + `e2e-result.json`（最终轮原始读数） |

未触碰：`engine/`、`web/api/`、`profiles/`、`cases/benchmarks/bm_mfg_wh_01/`、`docs/pdf/`、`data/raw/`、`docs/hex/`、冻结 schema、既有阶段 1–4B 计算逻辑与 `#33`。

## 2. 回归原始读数（2026-12-26，脱敏补丁与空图层提示补丁之后重跑）

| 命令 | 结果 |
| --- | --- |
| `npx tsc --noEmit` | exit 0（0 error） |
| `npm test -- --run` | 7 files / 125 passed（`stage4c` 33、`split` 14、`spotlight` 14、`stage4b` 14、`stage4a` 11、`stage3` 18、`coords` 21） |
| `npm run build` | 成功（`dist/assets/index-BjREtnQk.js` 628.92 kB / gzip 184.43 kB，`index-DUSwQRms.css` 35.69 kB） |
| 静态扫描 `.ts/.tsx` 硬编码 `#hex` | 0（ripgrep 全量含注释亦为 0） |
| 静态扫描原生 `window.alert/confirm/prompt` | 0（仅 `DxfImportDialog.tsx` 头部注释提及禁令，无调用） |
| `python -m pytest -o addopts="" -q`（后端复跑） | `248 passed in 27.33s` |
| `python -m ruff check engine web scripts tests` | `All checks passed!` |

前端环境：Node v22.23.2、npm 10.9.8、vitest v5.1.2、Vite v8.4.6；`web/ui/dist/` 由 `.gitignore` 忽略。
后端环境：`C:\Users\吴一帆\AppData\Local\Programs\Python\Python312\python.exe`、`PYTHONPATH=C:\AI\Layout`、`ezdxf 1.4.5`。

## 3. 隔离 1440×900 端到端实测（headless Edge + 自写 CDP 驱动，真实鼠标事件）

环境：隔离后端 `uvicorn web.api.main:app` 监听 `127.0.0.1:8012`
（`LAYOUT_WORKSPACES_DIR=%TEMP%\layout-4c-e2e\workspaces`、`LAYOUT_DB_PATH=%TEMP%\layout-4c-e2e\layout.db`）；
隔离 Vite `http://localhost:5199/`（临时 `web/ui/vite.e2e.config.ts`，`/api` → 8012）；
headless Edge + CDP `9403`、视口 `1440×900@1x`、独立临时 profile；既有 `8000` / `5173` 未触碰。

夹具（`ezdxf` 生成，不入库）：`FLOOR` 闭合 LWPOLYLINE L 型 6 顶点（外包 40×30 m）、`COLUMN` 2 圆、`WALL_LINE` 单线、
`AISLE` 十字两条未打断中心线、`STATION` 2 个 `WORKSTATION` 块参照、`LABEL` 文本、`MISC` 2 线；
CRLF 版 21687 字节（SHA-256 `6ae38df6…5c2696e`）、LF 版 18115 字节（SHA-256 `bd5e63d1…452cbaec`）。

| 步骤 | 关键读数 |
| --- | --- |
| 打开向导（当前为只读基准 `s01_baseline`） | 只读提示卡出现（`readOnlyNotice=true`：「产出为工作区未批准新草稿，不修改基准，也不改当前情景」）；`#35 dxfImport.available=true` 故无安装提示（`engineNotice=false`）；四步 chip 齐全 |
| 第 1 步 · CRLF 夹具（后端缺陷复现） | 「模型空间实体 0 个 · 图纸空间实体 0 个 · `$INSUNITS` 探测值：Meters」，图层表 0 行；显示中文提示「未读到任何图层与模型空间实体」+ 可能原因（二进制 DXF / CRLF / 实体全在图纸空间）+ 另存为 DXF 2010/2018 ASCII 建议 |
| 第 1 步 · LF 夹具读图层 | 7 图层统计齐全（如 `FLOOR` 1 实体 LWPOLYLINE ×1 闭合 1、`COLUMN` CIRCLE ×2、`STATION` INSERT ×2 块名 `WORKSTATION`）；「模型空间实体 11 个 · 图纸空间实体 0 个 · `$INSUNITS` 探测值：Millimeters」；`#40` 初始为「工作区暂无已保存映射」 |
| 第 2 步 · 映射 | 规则建议 7/7 角色正确（`AISLE→aisle`、`COLUMN→obstacle/column`、`FLOOR→floor_boundary`、`LABEL→label_hint`、`MISC→ignore`、`STATION→station_hint`、`WALL_LINE→obstacle/wall`）；单位预填 `mm`；原点说明「厂房西南角柱心」；比例尺核验点 `(40000, 0) → 40 m`；`AISLE` 净宽 2 + 通行方式「人工推车 + AGV」；`WALL_LINE` 墙厚 0.2；`renderFloorplanPng=true` |
| 第 3 步 · 预检复核（不落盘） | 徽标「预检通过」；几何摘要：厂房轮廓 **6 顶点**、障碍/圆柱近似/单线墙外扩 **3 / 2 / 1**、走廊节点/边/**打断路口 5 / 4 / 1**、圆弧近似 0、工位候选提示 2、已忽略图层/实体 1 / 2、精确标尺底图 **2400 × 1824 px（57.69 px/m）**、单位换算「1 DXF 单位 = 0.001 m（unit=mm）」；权威复核：主力工艺总距 3,855.98 m、硬约束违约/不可达流线 5 / 5、年化运行成本 56,682 元；问题清单 6 条全为「提示（可继续）」；已忽略清单「已忽略图层：MISC（2）」+「全部指标由平台确定性引擎重新核验，不采用 CAD 自带任何数值。」 |
| 第 4 步 · 采纳为草稿 | `newScenarioId=s01_baseline-dxf`、名称「现状基线方案（跨墙绕行 + 净距违约）（DXF 矢量直读）」；Toast「已采纳 DXF 导入为未批准草稿「…」」；弹窗关闭并回到画布（`dialogClosed=true`、`navCanvas=true`） |
| 采纳后画布核验 | `#layer-floor` 为 `<path d="M130.00,727.00 L934.00,727.00 L934.00,485.80 L491.80,485.80 L491.80,124.00 L130.00,124.00 Z">`（6 顶点、无 `<rect>`）；`clipPath id="floor-clip"` 且网格线位于裁剪组内（`gridLinesClipped=true`）；底图 `#layer-background image href=/api/cases/bm_mfg_wh_01/assets/dxf/dxf_floorplan_70d2296f.png`；标题「厂房边界 外包 40m × 30m · 非矩形轮廓（6 顶点，实际面积 804.0 m²）（右手系 SI：原点左下角，+Y 向北）」；KPI 未出现「当前情景为对比基线」（`kpiMentionsBaseline=false`）；`POST /api/cases/bm_mfg_wh_01/compare` 返回 `baselineScenarioId=s01_baseline`，`scenarios` 含 `s01_baseline-dxf` |
| 重开向导 · `#40` 读回 | 下拉可选项 `dxf_mapping_3d40747c.json（7 图层 · 2026-12-26T12:29:07+08:00）`；套用后单位 `mm`、原点说明、7 图层角色、墙厚 0.2、通行方式「人工推车 + AGV」、底图开关全部还原，`appliedWarnings=null` |
| 工程视角 | 6 处折叠区可查原文，首条展开为 `CIRCLE_APPROXIMATED · layer=COLUMN · handle=37｜图层「COLUMN」的圆（半径 0.300 m）已离散为正 12 边形。` |

断言（`e2e-result.json` → `checks`）：`consoleClean`、`networkClean`、`businessViewZeroLeak`、`splitIntersectionAtLeastOne`、
`nonRectFloorRendered`、`exactFloorplanBackground`、`baselineNotMislabeled`、`savedMappingReadBack`、`engineeringRawAvailable` 全部 `true`；
`consoleErrors=0`、`exceptions=0`、`badResponses=[]`、`viewport=1440×900`、`ok=true`。

业务视角泄漏扫描 7 类命中全为 0：英文错误码枚举、图层过滤后枚举、实体 `handle`、自动生成技术 slug、内部标识
（`role-*/slot-*/node-*/edge-*/obstacle-*` 等）、英文字段名、空图层名。
业务视角正文示例：`图层「COLUMN」的圆（半径 0.300 m）已离散为正 12 边形。`、
`图层「（未标注图层）」的单线墙已按 墙厚 0.2 m 双侧偏置生成 1 段闭合墙体。`、
`既有工位「（内部标识已隐藏）」越出本次导入的厂房边界，请在画布人工微调。`

## 4. 设计 §9 六条双层验收标准逐条核验

| # | 业务层结论与证据 | 工程层结论与证据 |
| --- | --- | --- |
| 1 映射必填、刚体保真、不猜测 | 单位未选时第 2 步标红且校验阻断（单测「单位与原点说明必填」）；比例尺核验点回显「1 DXF 单位 = 0.001 m（unit=mm）」；未映射图层显式列入「已忽略图层：MISC（2）」 | 前端不产生任何单位默认值（`insunitsToUnit` 仅在 `$INSUNITS` 可映射时预填，单测「未指定绝不默认」）；`SCALE_CHECK_MISMATCH` 等错误码转中文标题、工程视角保留原文；刚体变换与各拒绝分支由 4C-1 单测覆盖（`pytest 248 passed` 复跑） |
| 2 几何质量与求交打断 | 十字未打断走廊导入后自动连通，预检回显「走廊节点 / 边 / 打断路口 = 5 / 4 / 1」；圆柱 2 个近似为正 12 边形并给中文提示；单线墙按墙厚 0.2 m 外扩为 1 段闭合墙体 | E2E 断言 `splitIntersectionAtLeastOne=true`；planar noding（`1e-3 m`）、`CIRCLE` 正 12 边形、`wallThicknessM` 偏置闭合、圆弧弦高容差均由 4C-1 单测覆盖；`CIRCLE_APPROXIMATED` / `WALL_OFFSET_APPLIED` 业务视角转中文、工程视角折叠原文 |
| 3 两阶段与零写盘 | 第 3 步按钮明写「预检复核（不落盘）」；`canGoStep4 = preview.valid && errorCount === 0`，预检未通过无法进入第 4 步；问题清单 6 条逐条中文、定位到图层 | `dryRun=true` 文件系统零写入、`errorCount>0` 时 `dryRun=false` 返 `422` 由 4C-1 用例覆盖；本轮单测断言读图层只带 `file`+`dryRun`、预检/落盘才附 `mapping`（空串 / `null` / `undefined` 一律不附带）；E2E 中落盘请求仅在第 4 步发出，采纳后才出现新情景 `s01_baseline-dxf`（本轮未对预检前后工作区做文件系统快照，零写盘结论以 4C-1 用例为准） |
| 4 权威复核、草稿状态与非矩形显示 | 采纳后 Toast 明示「未批准草稿」；情景概览显示 权威状态「候选未批准」、时间组「推演建议」、数据来源「草稿工作区（可写）」；画布可见 6 顶点 L 型厂房轮廓与精确底图；KPI 未误标基线、`compare.baselineScenarioId=s01_baseline`；预检页声明「全部指标由平台确定性引擎重新核验」 | 落盘前后 `validate_view(..., "layout_2d")` 与 `evaluate_scenario`、`scenario.yaml` 身份字段由 4C-1 覆盖；本轮画布 `#layer-floor` 为 6 顶点闭合 `<path>`（无 `<rect>`）、`clipPath id="floor-clip"` 且网格入裁剪组、底图走 `#39` 白名单路径；非矩形标题文案含外包尺寸、顶点数与实际面积 |
| 5 冻结契约与双视角脱敏 | 业务视角泄漏扫描 7 类命中全 0；正文只出现 CAD 图层名与中文说明，内部标识统一显示「（内部标识已隐藏）」 | 工程视角 6 处折叠区保留原文（`code / layer / handle / message`）；基准 9 份 JSON 指纹不变；`output/` 之外零写入；`layout_2d` 与主锚点零 schema 变更（本轮零后端改动）；`#39` 防路径穿越由 4C-1 覆盖 |
| 6 安全、可选依赖与回归 | `.dwg` / 其他扩展名立即给「另存为 DXF 2010/2018 ASCII」中文指引（单测 2 条）；> 20 MB 前端门禁（单测）；缺解析包时向导顶部给中文安装提示并禁用提交（代码路径，隔离环境已装 `ezdxf`，本轮未做浏览器实测）；`1440×900` 端到端闭环通过 | `#35 dxfImport` 读取与 `503 / 400 / 413 / 422 / 409` 分支由 4C-1 用例覆盖；`pytest 248 passed`、`ruff` 全绿、`tsc 0`、`vitest 125 passed`、`build` 成功；留档 `stage4c1-verification.md` 与本文件齐备 |

## 5. 截图（`docs/evidence/stage4c-shots/`）

- `01-dialog-opened.png`（向导打开，只读基准提示与四步 chip）
- `02a-crlf-empty-layers-hint.png`（CRLF 夹具读不到图层时的中文提示）
- `02-layers.png`（LF 夹具图层统计表 + `#40` 下拉）
- `03-mapping.png`（刚体对齐、逐图层语义映射与高级选项）
- `04-preview-business.png`（业务视角预检：几何摘要 / 权威复核 / 中文问题清单）
- `05-canvas-after-adopt.png`（采纳后画布：L 型非矩形厂房轮廓、精确底图、Toast、KPI 未误标基线）
- `07-saved-mapping-applied.png`（重开向导后 `#40` 历史映射读回并套用）
- `08-preview-engineering.png`（工程视角折叠原文）
- `e2e-result.json`（最终轮逐步原始读数与 9 项断言）

## 6. 零污染声明

- 实测前后各取一次基准 9 份 JSON SHA-256 与项目 `output/` 全量快照（相对路径 + 字节数 + mtime）：
  `benchmark 9 JSON mismatch = 0`；`output/` 14 项 `rel + length + mtime` 全部一致（`mtime_changed = 0`）。
- 隔离工作区与 SQLite 指向 `%TEMP%\layout-4c-e2e`，项目 `output/` 零写入。
- 未修改 `engine/`、`web/api/`、`profiles/`、`cases/benchmarks/bm_mfg_wh_01/`、`docs/pdf/`、`data/raw/`、`docs/hex/`。
  `git status --short` 仅含 `web/ui/src/**`（9 改 + 3 新）、`docs/evidence/stage4c-verification.md` 与 `docs/evidence/stage4c-shots/`，
  另有约定排除的未跟踪 `docs/hex/`；无 `engine/`、`web/api/`、`profiles/`、`cases/`、`output/`、`data/raw/`、`docs/pdf/` 变更。
- 清理：隔离后端（8012）与隔离 Vite（5199）进程已停止、端口已释放；headless Edge（CDP 9403）已退出；
  仓库内临时 `web/ui/vite.e2e.config.ts` 已删除；临时目录 `%TEMP%\layout-4c-e2e`（夹具、驱动、隔离工作区、`before.json`）已删除；
  失败轮次残留 `99-adopt-stuck.png`、`e2e-result-partial.json` 与重复截图 `06-canvas-nonrect-floor.png` 已删除。
- 提交状态：本轮前端与本留档已提交为 `bc42381`（留档初稿写入时工作区尚未提交，故初稿原文记为「未执行 `git commit` / `git push`」）。

## 7. 实现口径、偏差与已知问题

1. **`FloorLayer` 落点**：设计 §11 写「升级 `CanvasStage.tsx` 的 `FloorLayer`」，实际实现落在共享场景组件
   `web/ui/src/components/canvasScene.tsx`（主画布 `CanvasStage` 与只读联动预览 `LinkedPreviewCanvas` 共用同一 `FloorLayer`），
   `clipPath` id 以 `idPrefix` 隔离（主画布 `floor-clip`、预览 `preview-floor-clip`）。行为满足 §9 第 4 条；设计 §11 措辞已于本轮回写（文档升至 `v0.3`）。
2. **后端 CRLF 解析缺陷（4C-2 轮次禁改 `engine/`，当时未修）**：夹具由 `ezdxf.saveas` 在 Windows 写出为 CRLF 时，
   `engine/parsers/dxf_importer.py` 约 283 行 `ezdxf.read(io.StringIO(text))` 解析为空（AC1009 / 模型空间 0 实体 / `insunits=6`），
   同一文件 `ezdxf.readfile` 读出 AC1024 / 11 实体 / `insunits=4`，转 LF 后走后端同一路径即正常。
   本轮仅在前端第 1 步补「未读到任何图层与模型空间实体」中文提示与另存为建议，不改后端契约。
   **已由 `3dea1ff` 修复**：`_read_document()` 改为 `utf-8-sig` → `gb18030` → `cp1252`（`errors="replace"`）顺序解码并在解析前统一换行符为 LF，
   回归 `pytest 250 passed`，详见 `docs/evidence/stage4c1-verification.md` 第 10 节；本条保留为 4C-2 轮次当时状态记录。
3. **缺 `ezdxf` 分支未做浏览器实测**：隔离环境已装 `ezdxf 1.4.5`，该分支仅由代码路径与 4C-1 用例覆盖。
4. **采纳重名 `409` 未在本轮 E2E 覆盖**：前端 `errorText` 在业务视角只显示后端中文 `message`、错误码仅在工程视角显示；
   后端 `409 SCENARIO_ALREADY_EXISTS` 由 4C-1 用例覆盖。
5. **措辞小瑕疵（未改，待确认是否 polish）**：技术字段名转中文后残留一个多余空格，
   业务视角正文显示为「已按 墙厚 0.2 m 双侧偏置」，可读但不够顺。
6. **截图遮挡**：`05-canvas-after-adopt.png` 顶部厂房标题被「草稿预览」提示条部分遮挡，完整标题以 `e2e-result.json` 的 `floorTitle` 为准。

## 8. 待用户拍板项（2026-12-26 收口后）

- ~~第 7 节第 2 条的 CRLF 解析缺陷~~ → **已收口**：由 `3dea1ff` 修复（解码顺序 + 换行归一化），回归 `pytest 250 passed`，
  详见 `docs/evidence/stage4c1-verification.md` 第 10 节。
- ~~设计 §11 的 `FloorLayer` 落点措辞~~ → **已回写**：设计文档升至 `v0.3`，§11 已改为共享场景组件 `web/ui/src/components/canvasScene.tsx`。
- 4C-1 三处实现口径 → **前两处已回写**（§5「原点说明与多边形绕向」、§6.2 第 7 条 `dataOrigin = "simulation"`）；
  第 3 处（`cad` extra 只含 `ezdxf`，而底图渲染依赖 Pillow、缺 Pillow 返 `503 RENDER_ENGINE_UNAVAILABLE`）**仍未回写**，待拍板。
- 第 7 节第 5 条的措辞空格是否顺手修掉（需重跑 `vitest` / `build` 与端到端实测）——**仍待拍板**。
