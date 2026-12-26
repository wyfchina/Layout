# 阶段 4C 第三方独立审计整改收口验证留档

- 日期：2026-12-26（北京时间）
- 仓库：`C:\AI\Layout`，分支 `main`，基线 `HEAD = origin/main = 506c2c7`（本轮**未 commit / 未 push**，`origin/main...HEAD = 0 / 0`）
- 范围：`docs/Layout_Check.md` 第三方独立审计报告的 **3 个 P1 阻塞放行项 + 7 个低成本 P2 体验项**（P2-08 分包优化按指令本轮暂缓）
- 结论：3 个 P1 全部清零、7 个 P2 全部收口；前后端单元测试补齐；全量回归通过；隔离环境 1440×900 headless Edge 逐项复验 **33 项断言全绿**（控制台错误 0、页面异常 0、失败请求 0、HTTP ≥400 共 0），另补 4 张补充证据截图；项目 `output/` 零写入，隔离服务与临时目录已清理。

---

## 1. 变更清单（均已落盘，未提交）

后端 3 处（含 1 处快照接线）：

| 项 | 文件（相对仓库根） | 改动要点 |
| --- | --- | --- |
| P1-03 | `engine/ai_governance/snapshot.py` | 新增 `_edge_names()` 与冻结字段 `edge_names`，`build_snapshot` 接线 |
| P1-03 | `engine/ai_governance/diagnosis.py` | 高负荷走廊 / 混行交叉 / 双向对冲三条规则改用中文走廊名与中文搬运方式；`MODE_LABELS`、`_business_label()`、`_edge_name()`、`_mode_names()`；`findingId` 格式不变，原始 `edgeId` 与 `mixedModes` 保留在 evidence |
| P2-02 | `engine/parsers/dxf_importer.py` | 新增 `_role_display_names()`，`_station_warnings(..., role_names)` 正文改用中文业务名，`role_id` 保留在 `handle` |
| P2-05 | `engine/parsers/hexaly_excel_importer.py` | `_read_decision_cells()` 区分空单元格（跳过，保持 `ROLE_MISSING`）与非法非数字值（立即 `OPTION_INDEX_INVALID` 并点明 `D{row}`） |

前端 8 处：

| 项 | 文件（相对仓库根） | 改动要点 |
| --- | --- | --- |
| P1-01 | `web/ui/src/utils/labels.ts`、`web/ui/src/components/KpiOverlay.tsx`、`web/ui/src/components/DxfImportDialog.tsx` | 共享纯函数 `countReceiptViolations()`；主画布与 DXF 第 3 步共用，第 3 步摘要升级为「硬约束违约 / 预警 / 不可达流线」三值 |
| P1-02 | `web/ui/src/utils/labels.ts`、`web/ui/src/pages/OptimizePage.tsx` | 新增 `edgeDisplayName()`；封路多选、高峰饱和度表、混行交叉与逆流冲突表三处业务视角去 `edgeId`，工程视角保留 |
| P1-03 | `web/ui/src/utils/labels.ts` | `businessText()` 扩展残余 `e-*` 与英文搬运枚举兜底（`MODE_BUSINESS_LABEL` + `MODE_TOKEN_RE` 边界守卫，不误改写 ID 内嵌片段） |
| P2-01 | `web/ui/src/utils/stage4c.ts`、`web/ui/src/components/DxfImportDialog.tsx` | `savedMappingLabel()`：业务视角「已保存映射 #N（图层数 · 本地化时间）」，工程视角附原始文件名与短指纹 |
| P2-03 | `web/ui/src/utils/labels.ts`、`web/ui/src/components/CaseAuthoringDialogs.tsx` | `CDM_COLLECTION_LABEL` / `CDM_FIELD_SEGMENT_LABEL` / `CDM_FIELD_PATH_LABEL` / `cdmFieldText()` / `cdmCollectionText()`；未登记路径回退「未登记字段」、未识别集合回退「未识别集合」，工程视角附原始路径 |
| P2-04 | `web/ui/src/utils/stage4c.ts`、`web/ui/src/components/DxfImportDialog.tsx` | `TECH_FIELD_RE` 吞并前导空白（消除「已按 墙厚」）；新增 `unitScaleBusinessText()` |
| P2-06 | `web/ui/src/utils/spotlight.ts`、`web/ui/src/components/canvasScene.tsx` | `flowBadgeText()` / `polylineMidpoint()`；`SpotlightOverlay` 渲染 `data-focus-plate="flow"` 数值牌 |
| P2-07 | `web/ui/src/pages/OptimizePage.tsx` | 候选卡通道效率变化改为「个百分点」 |

新增/补充单元测试（共 30 条）：`tests/test_ai_governance.py`、`tests/test_dxf_importer.py`、`tests/test_hexaly_excel.py`（后端 5 条）；`web/ui/src/utils/stage3.test.ts`、`stage4a.test.ts`、`stage4c.test.ts`、`spotlight.test.ts`（前端 25 条）。

## 2. 全量回归（本轮实测）

| 命令 | 结果 |
| --- | --- |
| `pytest -o addopts="" -q` | **255 passed**（基线 250，+5） |
| `npm test -- --run`（`web/ui`） | **7 文件 / 150 passed**（基线 125，+25） |
| `npx tsc --noEmit` | 0 error |
| `ruff check engine web scripts tests` | All checks passed |
| `npm run build` | 成功（`dist/assets/index-BTvkPlOQ.js` 634.18 kB） |
| 静态扫描 `web/ui/src/**/*.ts(x)` | 硬编码 `#hex` 命中 0；原生 `window.alert/confirm/prompt` 命中 0 |

既有断言未静默改动：`stage4c.test.ts` 中「`STATION_OUTSIDE_NEW_FLOOR` 隐藏 `role-cnc-02`、含「内部标识已隐藏」」的用例自造 message，前端脱敏作为兜底保留，断言原样通过。

## 3. 隔离复测环境

- 后端：`127.0.0.1:8771`，`LAYOUT_WORKSPACES_DIR` / `LAYOUT_DB_PATH` 指向 `%TEMP%\layout-audit-closure\`，基准目录仍指仓库（只读）。
- 前端：临时 Vite 配置（不入库）监听 `127.0.0.1:5198`，`/api` 代理到 `8771`；与本机既有 `8000 / 5173` 开发服务互不干扰。
- 浏览器：headless Edge + 自写 Node CDP 驱动，`Emulation.setDeviceMetricsOverride` 固定 **1440×900 @1x**。
- 夹具（临时产物）：`plant.dxf`（ezdxf 生成，`$INSUNITS=4` 毫米，含厂房 / 柱 / 闭合墙 / **单线墙 WALL_LINE** / 走廊 / 工位提示 / 文字 / 图框）、配套裸映射表 `mapping.json`（单线墙给墙厚 0.2 m）、`snapshot.json`（CDM_UNS 静态快照，含多余扩展键与未识别集合）。
- 断言报告：`docs/evidence/stage4c-audit-closure-report.json`（33 项断言明细 + 控制台 / 请求计数）。

## 4. 逐项复验结果

| 项 | 复验断言 | 实测 | 截图 |
| --- | --- | --- | --- |
| 基线 | 业务视角主画布 0 泄漏 | `e-*` 命中 0、英文搬运枚举命中 0 | `01-canvas-baseline-business.png` |
| P2-06 | 流线页预览聚光灯数值牌 | `强度 20.0 · 实际 12.0 m` | `02-flows-spotlight-plate.png` |
| P2-06 | 主画布聚光灯数值牌 | `强度 20.0 · 实际 12.0 m` | `03-canvas-spotlight-plate.png` |
| P1-02 | 封路多选业务视角 0 个 `e-*`、出现中文走廊名 | 命中 0；例「西走廊-收货口—西走廊-粗加/原料口 走廊段 · 净宽 3.0 m」 | `04-optimize-closure-chips-business.png` |
| P1-02 | 封路勾选生效 + 结论区业务视角 0 个 `e-*` | 勾选 2 条生效；结论区命中 0 | `05-optimize-closure-result-business.png` |
| P1-02 | 高峰拥堵表业务视角 0 个 `e-*` / 0 个英文搬运枚举，首列为中文业务名 | `edgeHits=0`、`modeHits=0`；首列如「中央窄门(仅人推/人行)」 | `06-optimize-congestion-business.png` |
| P1-02 | 工程视角保留 `edgeId` | `edgeHits=23` | `07-optimize-congestion-engineering.png` |
| P1-03 | 治理页业务视角 0 个 `e-*` / 0 个英文搬运枚举、出现中文搬运方式 | `edgeHits=0`、`modeHits=0`；出现「叉车 / 手推车 / 手动液压车 / AGV / 输送线 / 行车 / 人员步行」 | `08-governance-business.png` |
| P1-03 | 治理页工程视角保留原文 | 命中 `e-*` 或英文枚举 | `09-governance-engineering.png` |
| P2-07 | 候选卡使用「个百分点」且无「% 个点」 | `通道效率（主力工艺）42.10% -19.10 个百分点` | `10-optimize-candidates-pct.png` |
| P1-01 | DXF 第 3 步三值标签 | `硬约束违约 / 预警 / 不可达流线` = `3 / 1 / 6` | `13-dxf-step3-preview-business.png` |
| P1-01 | 采纳后主画布 KPI 三值与向导逐位一致 | KPI `硬约束 3 条 · 预警 1 条 · 断路 6 条`（主值 9 条）= 向导 `3 / 1 / 6` | `16-canvas-kpi-three-values.png` |
| P2-04 | 单位换算业务视角 | `1 个图纸单位 = 0.001 米（毫米（mm））` | `13-dxf-step3-preview-business.png` |
| P2-04 | 业务视角无「已按 墙厚」多余空格、无 `wallThicknessM`、出现「已按墙厚」 | 全部满足 | `13-dxf-step3-preview-business.png`、`21-dxf-issues-wall-thickness.png` |
| P2-02 | 既有工位告警保留中文业务名、不暴露 `role-*` | `既有工位「收货月台」与本次导入的障碍重叠，请在画布人工微调。`、`既有工位「清洗与热处理区」…` | `21-dxf-issues-wall-thickness.png` |
| P2-01 | 映射下拉业务视角 | `已保存映射 #1（8 图层 · 2026/12/26 18:21:13）` | `17-dxf-mapping-dropdown-business.png` |
| P2-01 | 工程视角附原始文件名与短指纹 | `…｜dxf_mapping_2dbdf1a5.json · 06483ae0` | `18-dxf-mapping-dropdown-engineering.png` |
| P2-03 | 业务视角无英文点分代码键、出现中文业务字段名 | 点分键命中 0；出现「设备高度 / 设备层级（区域） / 工艺路线流量系数 / 未登记字段 / 未识别集合」 | `19-cdm-precheck-business.png`、`22-cdm-coverage-business.png` |
| P2-03 | 工程视角可查原始字段路径 | `设备高度（equipment.heightM）`、`设备层级（区域）（equipment.hierarchyScope.area）`、`被跳过集合：未识别集合（toolSpecificExtension）` | `23-cdm-coverage-engineering.png` |
| P2-05 | 决策格非法值精准报错 | 导出工作簿 → 决策格 `D27` 写入 `"abc"` → 回传预检报 `工位 role-cnc-02 的决策格（D27）必须为整数，收到：'abc'` | `24-hexaly-decision-cell-error.png` |
| 流程 | DXF 四步向导可走通并落盘为未批准草稿 | 读图层 → 套用映射 → 预检通过 → 采纳成功 | `11`–`15` |

补充证据（不在 33 项断言内，用于补足折叠区域）：

- `21-dxf-issues-wall-thickness.png`：DXF 预检「问题清单（4）」，同时覆盖 P2-04 墙厚空格与 P2-02 既有工位中文业务名。
- `22-cdm-coverage-business.png` / `23-cdm-coverage-engineering.png`：CDM_UNS 覆盖明细三块（被跳过集合 / 忽略的多余字段 / 按默认值补齐）业务视角与工程视角对照。
- `24-hexaly-decision-cell-error.png`：P2-05 回传预检报错。

## 5. 零污染核对

- 项目 `output/`：复测前后各做一次递归快照（相对路径 + 字节数 + 秒级 UTC mtime），**22 个文件逐项比对无差异**（无新增、无改写）。
- 本轮全部写入落在隔离目录：临时工作区 `%TEMP%\layout-audit-closure\workspaces\`（`bm_mfg_wh_01/anchors.json`、`assumptions.json`、`case.yaml`、`assets/dxf_fefc12b2.dxf`、`assets/dxf_mapping_2dbdf1a5.json`、`scenarios/s01_baseline-dxf/{scenario.yaml,views/blender_3d.json,views/heatmap_viz.json,views/layout_2d.json}`）与临时 `layout.db`。
- 未执行 `git commit` / `git push`；`git status` 仅显示本轮 19 个已修改文件，以及历史遗留未跟踪目录（`cases/benchmarks/bm_mfg_wh_02/`、`docs/Layout-manual.md`、`docs/Layout_Check.md`、`docs/figures/`、`docs/hex/`）与本轮新增证据（`docs/evidence/stage4c-audit-closure.md`、`docs/evidence/stage4c-audit-closure-report.json`、`docs/evidence/stage4c-audit-closure-shots/`）。
- 禁改边界核对：`profiles/`、`cases/benchmarks/bm_mfg_wh_01/`、`docs/pdf/`、`data/raw/`、`docs/hex/`、`docs/Layout_Check.md`、`docs/Layout-manual.md` 均未出现在改动清单中。

## 6. 清理确认

- 隔离后端（8771）与隔离前端（5198）已停止；`8771 / 5198` 与全部 CDP 端口（9353–9359）复查无监听。
- 隔离 Edge 进程已清理（按 `--user-data-dir` 含 `layout-audit-closure` 匹配后结束）。
- 临时目录 `%TEMP%\layout-audit-closure\`（含隔离工作区、临时数据库、Edge profile、夹具、驱动脚本与下载的工作簿）已整体删除。
- 仓库内仅保留证据产物：本文档、断言报告 JSON 与 24 张截图。

## 7. 口径说明与观察项

- **P2-08 分包优化**：按指令本轮暂缓，未做任何改动。
- **P2-02 变体覆盖**：浏览器实测覆盖「与本次导入的障碍重叠」变体；「越出本次导入的厂房边界」变体由 `tests/test_dxf_importer.py` 两条中文业务名用例覆盖。
- **P2-05 空单元格分支**：空决策格仍走下游 `ROLE_MISSING`，由 `tests/test_hexaly_excel.py` 覆盖（浏览器未单独复验该分支）。
- **P2-05 文案口径**：报错文案按审计锁定原文实现（含工位 ID，如 `role-cnc-02`），业务视角同样可见；本轮未额外脱敏，若需业务视角去 ID 需另行拍板。
- **P2-03 回退口径**：未登记字段路径在业务视角统一回退「未登记字段」、未识别集合回退「未识别集合」，不直出英文点分代码键；工程视角附原始路径。
- **观察项（不属本轮 10 项）**：DXF 预检中单线墙告警的图层名显示为「（未标注图层）」，而夹具中该图层名为 `WALL_LINE`；本轮未改动该渲染口径，仅记录现象。
- **驱动侧两处修正（不影响产品代码）**：封路多选为 `.chip` 按钮而非复选框；弹窗打开时切换视角不能用真实鼠标（会命中遮罩导致弹窗关闭），改用合成 `click`。

## 8. 截图清单（`docs/evidence/stage4c-audit-closure-shots/`，共 24 张）

1. `01-canvas-baseline-business.png`
2. `02-flows-spotlight-plate.png`
3. `03-canvas-spotlight-plate.png`
4. `04-optimize-closure-chips-business.png`
5. `05-optimize-closure-result-business.png`
6. `06-optimize-congestion-business.png`
7. `07-optimize-congestion-engineering.png`
8. `08-governance-business.png`
9. `09-governance-engineering.png`
10. `10-optimize-candidates-pct.png`
11. `11-dxf-step1-layers.png`
12. `12-dxf-step2-mapping.png`
13. `13-dxf-step3-preview-business.png`
14. `14-dxf-step3-preview-engineering.png`
15. `15-dxf-step4-adopted.png`
16. `16-canvas-kpi-three-values.png`
17. `17-dxf-mapping-dropdown-business.png`
18. `18-dxf-mapping-dropdown-engineering.png`
19. `19-cdm-precheck-business.png`
20. `20-cdm-precheck-engineering.png`
21. `21-dxf-issues-wall-thickness.png`
22. `22-cdm-coverage-business.png`
23. `23-cdm-coverage-engineering.png`
24. `24-hexaly-decision-cell-error.png`

---

**状态**：整改与验证完成，**等待独立复审**；复审通过前不执行 `git commit` / `git push`。
