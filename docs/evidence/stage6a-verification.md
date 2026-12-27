# 阶段 6A-2 验证留档：真实物流核算、计划实际偏差诊断与 Simio 双向桥前端工作台

- 仓库：`C:\AI\Layout`（`HEAD = origin/main = cb136626b9817e25db818351e3101ee49500fc9d`）
- 执行日期：2026-12-27
- 范围：任务一至任务五全部落盘；**停在独立复审前，未执行任何 `git add` / `commit` / `push`**
- 指令来源：《阶段 6A-2 开发实施指令：真实物流核算、计划实际偏差诊断与 Simio 双向桥前端工作台》
- 设计来源：`docs/stage6a-realistic-logistics-and-simio-bridge-design.md`（v0.1，用户自有未提交文档，本阶段**零改动**）
- 后端基线：阶段 6A-1（`391577b` + `cb13662`）已提交并推送，本阶段**零后端改动**

---

## §1 文件相对路径清单

### 1.1 新增（未跟踪）

| 相对路径 | 行数 | 说明 |
| --- | ---: | --- |
| `web/ui/src/utils/stage6a.ts` | 709 | 任务一：纯函数（真实搬运参数校验、偏差分类/可信度中文标签、Simio 双视角脱敏、动态绩效文案与格式化） |
| `web/ui/src/utils/stage6a.test.ts` | 653 | 任务一单测（**41 用例**） |
| `web/ui/src/components/RealisticLogisticsPanel.tsx` | 676 | 任务二：支柱一真实搬运双口径核算面板（零写盘） |
| `web/ui/src/components/ActualComparePanel.tsx` | 567 | 任务三：支柱二台账模板下载 / 导入 / 偏差诊断面板（零写盘） |
| `web/ui/src/components/SimioBridgeDialog.tsx` | 542 | 任务四：支柱三 Simio 导出 + 两阶段回传校准弹窗（Radix Dialog） |
| `docs/evidence/stage6a-verification.md` | 本文件 | 任务五留档 |
| `docs/evidence/stage6a-shots/` | 18 项 | 16 张 PNG + `stage6a-e2e-results.json` + `stage6a-e2e-run.log` |

### 1.2 修改（已跟踪）

| 相对路径 | diff | 说明 |
| --- | --- | --- |
| `web/ui/src/api/types.ts` | +316 | `#47`–`#51` 请求/响应类型与 `#10` 兼容扩展 `simioByScenario?` |
| `web/ui/src/api/client.ts` | +115 | `#47`–`#51` 五个调用封装（含 Blob 下载与 `FormData`） |
| `web/ui/src/pages/FlowsPage.tsx` | +37 −2 | 左侧页签扩为 4 项、接入两个面板、偏差行按工位对触发 `pair` 聚光灯 |
| `web/ui/src/pages/OptimizePage.tsx` | +51 | 拥堵页签 Simio 导出/导入入口、「已由仿真参数校准」徽标、写回后刷新拥堵/情景视图/对比 |
| `web/ui/src/pages/ComparePage.tsx` | +76 | 主对比表下方新增「动态仿真绩效对比（Simio）」卡片（含过期徽标与工程视角折叠块） |

合计 5 个已跟踪文件 **+593 −2**。

### 1.3 未改动（硬约束核验）

- `git status --short -- cases/benchmarks profiles output docs/pdf data/raw` 输出为空；
- `engine/`、`web/api/`、`tests/`、`pyproject.toml`、`GEMINI.md`、`docs/README.md`、设计文档、`docs/hex/` 均未触碰；
- `web/ui/package.json` 与 `web/ui/package-lock.json` 未改动（**零新增第三方依赖**）；
- `web/ui/src/styles/{app,tokens}.css`、`web/ui/src/utils/labels.ts` 未改动（无需微调）；
- 用户自有未提交项（` M GEMINI.md`、` M docs/README.md`、`?? docs/stage6a-realistic-logistics-and-simio-bridge-design.md`、`?? docs/hex/`）保持原状。

---

## §2 回归原始输出

### 2.1 前端三件套（cwd `web/ui`）

```
npx tsc --noEmit
TSC_EXIT=0

npx vitest run
 ✓ src/utils/stage6a.test.ts (41 tests) 192ms
 ...
 Test Files  10 passed (10)
      Tests  276 passed (276)
   Duration  1.43s
VITEST_EXIT=0

npm run build        # package.json: tsc --noEmit && vite build
vite v8.4.6 building client environment for production...
dist/index.html                   0.74 kB │ gzip:   0.49 kB
dist/assets/index-B9omp47g.css   45.64 kB │ gzip:   8.83 kB
dist/assets/index-BbNWlGex.js   808.88 kB │ gzip: 233.47 kB
✓ built in 5.66s
BUILD_EXIT=0
```

### 2.2 静态扫描（`web/ui/src` 全部 `.ts/.tsx`）

| 扫描项 | 正则 | 命中 | 结论 |
| --- | --- | ---: | --- |
| 硬编码色值 | `#[0-9a-fA-F]{3,8}\b` | 0 | 通过 |
| 原生弹窗调用 | `window.alert/confirm/prompt` | 1（注释文字） | 通过 |

唯一命中为 `web/ui/src/components/DxfImportDialog.tsx:9` 的注释「全部提示走 Radix Dialog / Toast，禁用原生 window.alert / confirm / prompt。」，**非调用**；调用 0 处。

### 2.3 后端零回归（`PYTHONPATH=C:\AI\Layout`，Python 3.12）

```
python -m ruff check engine web scripts tests
All checks passed!
RUFF_EXIT=0

python -m pytest -o addopts="" -q
........................................................................ [ 20%]
........................................................................ [ 40%]
........................................................................ [ 60%]
........................................................................ [ 80%]
......................................................................   [100%]
358 passed in 87.34s (0:01:27)
PYTEST_EXIT=0
```

本阶段零后端改动，全量用例数与 6A-1 收尾后的 **358** 完全一致（0 failed / 0 error / 0 skip）。

---

## §3 隔离 `1440×900` 端到端实测

### 3.1 环境

- 隔离后端：`127.0.0.1:8019`，`LAYOUT_WORKSPACES_DIR=%TEMP%\layout-6a2-e2e\workspaces`、`LAYOUT_DB_PATH=%TEMP%\layout-6a2-e2e\layout.db`、`PYTHONPATH=C:\AI\Layout`
- 隔离 Vite：临时配置 `web/ui/vite.e2e-6a2.config.ts`（`port 5199` + `strictPort`，`/api` → `127.0.0.1:8019`；实测仅监听 `localhost`）
- 浏览器：headless Edge + CDP `9333`，`Emulation.setDeviceMetricsOverride 1440×900`
- 夹具：`fixtures/actual-6a2.csv`（6 行、UTF-8 BOM，含计划外返工行与超计划行）；`fixtures/simio-import-*.json` 由 `#50` 导出包构造（非法版把 `aisleCapacities[0].edgeId` 换成 `e-not-exist`、`equipmentReliability[0].equipmentId` 换成 `eqp-unknown`）
- 驱动：零依赖 Node 22 CDP 脚本（**真实鼠标事件** + DOM 断言 + 网络事件取证），结果落 `results.json`
- 每轮开跑前先复位隔离库与工作区（清 `layout.db` 与 `workspaces/`），保证可复现

### 3.2 最终一轮（run5）原始输出

```
[PASS] 视口 1440×900: 1440×900
[PASS] ①-1 真实总距 12,319.5 m: 页面出现 12,319.5 m
[PASS] ①-2 年化成本增量 +48,831 元/年: 页面出现 +48,831 元/年（后端 #47 实测 annualOpexDelta=48830.555556）
[PASS] ①-3 重车/空驶拆分: 重车 8,246.0 m · 空驶 4,073.5 m
[SHOT] 01-realistic-result.png
[PASS] ①-4 点击流线行联动高亮: row-focus=true
[SHOT] 02-realistic-row-focus.png
[PASS] ①-5 指令口径（倍率 1.1）年化成本增量 +47,457 元/年: 页面出现 +47,457 元/年 且总距仍为 12,319.5 m（后端 annualOpexDelta=47457.007576，与 tests/test_api.py 一致）
[SHOT] 02b-realistic-speed-1.1.png
[PASS] ②-1 模板下载（Content-Disposition 附件）: attachment; filename="bm_mfg_wh_01-actual-logistics-template.xlsx"
[PASS] ②-2 偏差分类计数（计划外 1 / 超计划 1 / 低于计划 8 / 基本一致 2）: 计数卡呈现四类分类与 1 / 1 / 8 / 2（计划外行在明细表按「疑似返工/逆流」呈现）
[PASS] ②-3 偏差分类：超计划搬运: 出现「超计划搬运」
[PASS] ②-4 疑似返工/逆流提示: 出现「疑似返工/逆流」
[PASS] ②-5 5 级可信度分布: 实际业务记录 / 实际观测 / 生产推算 / 现场调查 / 待确认估算
[PASS] ②-6 未命中行提示: 出现「未命中行（1）」
[SHOT] 03-actual-compare-result.png
[PASS] ②-7 点击偏差行联动高亮: row-focus=true
[SHOT] 04-actual-row-focus.png
[SHOT] 05-simio-export-dialog.png
[PASS] ③-1 导出 .xlsx 成功: attachment; filename="bm_mfg_wh_01-s01_baseline-simio.xlsx"
[PASS] ③-2 预检校验通过: 出现「校验通过」
[PASS] ③-3 拥堵前后对比卡: 出现拥堵对比表
[PASS] ③-4 动态绩效预览: 出现动态仿真绩效预览
[PASS] ③-5 只读基准「确认写回草稿」禁用: disabled=true
[PASS] ③-6 只读提示文案: 出现只读提示
[SHOT] 06-simio-readonly-preview.png
[SHOT] 07-clone-dialog.png
[PASS] ③-7 克隆草稿成功: draft=s01_baseline-draft readonly=false
[PASS] ③-8 非法回传阻断写回: 出现「已阻断写回」
[PASS] ⑤-1 业务视角零技术标识（非法回传问题清单）: 扫描 0 命中
[SHOT] 08-simio-invalid-business.png
[PASS] ⑤-2 工程视角可展开原文: 出现 EDGE_NOT_FOUND / e-not-exist 原文
[SHOT] 09-simio-invalid-engineering.png
[PASS] ③-9 草稿可写回: enabled=true
[SHOT] 10-simio-draft-preview.png
[PASS] ③-10 拥堵页变「已由仿真参数校准」: 出现绿色校准徽标
[SHOT] 11-congestion-calibrated.png
[PASS] ④-1 动态绩效卡片出现: 出现动态绩效列
[PASS] ④-2 校准状态「与当前布局一致」: 出现绿色一致徽标
[PASS] ④-3 动态绩效取值: 320.0 / 18.5 / 2.40 小时
[SHOT] 12-compare-simio-fresh.png
[SHOT] 13-canvas-after-drag.png
[PASS] ④-4 拖拽后保存按钮可用: enabled=true（工位 role-wash-01）
[PASS] ④-5 草稿保存成功: 出现保存回执 Toast
[PASS] ④-6 对比页自动翻转「基于旧版布局（待重跑仿真）」: 出现黄色待重跑徽标
[SHOT] 14-compare-simio-stale.png
[PASS] ⑤-3 业务视角零技术标识（对比页 Simio 卡片）: 扫描 0 命中
[PASS] ⑤-4 业务视角零技术标识（真实搬运核算）: 扫描 0 命中
[PASS] ⑤-5 业务视角零技术标识（计划实际对账）: 扫描 0 命中
[SHOT] 15-business-view-scan.png
[PASS] ⑤-6 console.error = 0: 0 条
[PASS] ⑤-7 未捕获异常 = 0: 0 条
[PASS] ⑤-8 无意外 4xx/5xx: 0 条
SUMMARY: 37/37 通过
E2E_EXIT=0
```

### 3.3 关键实测数值

| 场景 | 口径 | 实测 |
| --- | --- | --- |
| ① 真实搬运（UI 默认：装载率 `0.75`、空车回程 `0.5`、空驶速度倍率 `1.0`、工艺趟次向上取整开） | 总距 / 拆分 / 年化成本 | `12,319.5 m`（重车 `8,246.0 m` · 空驶 `4,073.5 m`）· `+48,831 元/年`（后端 `annualOpexDelta=48830.555556`）· 总工时 `6.97 小时` |
| ① 指令口径（空驶速度倍率 `1.1`） | 总距 / 年化成本 | 总距仍 `12,319.5 m` · `+47,457 元/年`（后端 `47457.007576`，与 `tests/test_api.py` 同口径） |
| ② 计划实际对账（`bm_mfg_wh_01 / s01_baseline`，阈值 `25%`） | 汇总 / 分类 / 可信度 | 台账 6 行、匹配 5 行、未命中 1 行；计划 `260.0` vs 实际 `174.0` 车次（`-86.0` / `-33.08%`）；总距 `2,150.0` vs `2,170.0 m`（`+0.93%`）；分类计数 **1 / 1 / 8 / 2**；5 级可信度各 1 行（`72.0 / 40.0 / 12.0 / 20.0 / 30.0` 车次）；未命中行（1）「临时缓存区（未登记）→ 总装线边区」 |
| ③ Simio 导出 | `#50` | 附件 `bm_mfg_wh_01-s01_baseline-simio.xlsx`（`Content-Disposition` 命中） |
| ③ 只读守卫 | `#51` `dryRun=true` | 「校验通过」+ 拥堵前后对比卡 + 动态绩效预览；「确认写回草稿」`disabled=true` + 只读提示 |
| ③ 克隆 + 非法回传 | `#41` / `#51` | 草稿 `s01_baseline-draft`（`isReadOnly=false`）；非法回传「校验未通过（2 项）」「已阻断写回」，校准后列显示 `—` |
| ③ 草稿落盘 | `#51` `dryRun=false` → `#23` | 拥堵页出现绿色「已由仿真参数校准」；高峰假设卡显示尖峰系数 `1.35`（来源：高峰仿真视图给定）、最高高峰饱和度 `80.9%` |
| ④ 对比页（落盘后） | `#10` | 动态绩效 `320.0 / 18.5 / 2.40 小时 / 12.5%` + 绿色「与当前布局一致」；静态主力总距 `5,840.0 m/日` |
| ④ 拖拽保存后 | `#42` → `#10` | 拖拽工位 `role-wash-01` 后保存成功；对比页徽标翻转为黄色「基于旧版布局（待重跑仿真）」，静态主力总距 `5,948.3 m/日` |
| ⑤ 脱敏 | 业务视角 4 处扫描 | 非法回传问题清单 / 对比页 Simio 卡片 / 真实搬运核算 / 计划实际对账 均 **0 命中**；工程视角可展开 `EDGE_NOT_FOUND` / `e-not-exist` 原文 |
| ⑤ 运行期 | console / 异常 / 网络 | `console.error = 0`、未捕获异常 `= 0`、无意外 `4xx/5xx` |

### 3.4 实测过程记录（含失败与修复，未静默放宽验收）

| 轮次 | 结果 | 原因与处理 |
| --- | --- | --- |
| run1 / run2 | 中断于 `#47` | 点击「开始双口径核算」后**未发出任何 `#47` 请求**（网络日志无 POST）。定位为驱动问题：`element.click()` 在面板刚挂载的快速连点下未触发 React 事件；另有一处页面内 `fetch 127.0.0.1:8019` 被 CORS 拦截导致草稿创建等待失败。修复：点击改为「等待目标出现且可用 + CDP 真实鼠标按下/抬起」，后端轮询统一改到 Node 侧（`waitApi`）。**仓库代码零改动**。 |
| run3 | 16/19，中断于草稿创建 | 断言 ①-2（`+47,457`）与 ②-2（「计划外路线」）与实测不符。查明：① 指令的 `+47,457` 对应空驶速度倍率 `1.1`，UI 默认 `1.0` 时为 `+48,831`（已用后端直连复核）；② 该夹具唯一计划外行同时命中疑似返工，明细表按业务优先口径渲染为「疑似返工/逆流」。按事实修正断言口径（新增 ①-5 指令口径复算、②-2 改为分类计数卡断言），**未放宽任何验收项**。 |
| run4 | 36/36 | 未含指令口径复算；随后补 ①-5 与 ⑤ 段倍率复位。 |
| run5 | **37/37** | 最终留档轮次（复位隔离库后重跑）。 |

### 3.5 截图清单（`docs/evidence/stage6a-shots/`）

| 文件 | 对应断言 |
| --- | --- |
| `01-realistic-result.png` | ①-1/①-2/①-3 双口径摘要卡 |
| `02-realistic-row-focus.png` | ①-4 流线行点击 → 右侧预览聚光灯 |
| `02b-realistic-speed-1.1.png` | ①-5 指令口径（倍率 1.1）`+47,457 元/年` |
| `03-actual-compare-result.png` | ②-2/②-3/②-4/②-5/②-6 诊断结果区 |
| `04-actual-row-focus.png` | ②-7 偏差行点击 → 右侧预览聚光灯 |
| `05-simio-export-dialog.png` | ③-1 导出弹窗（格式与真实搬运需求选项） |
| `06-simio-readonly-preview.png` | ③-2~③-6 只读基准预检与写回禁用 |
| `07-clone-dialog.png` | ③-7 克隆为草稿弹窗 |
| `08-simio-invalid-business.png` | ③-8 + ⑤-1 非法回传业务视角脱敏 |
| `09-simio-invalid-engineering.png` | ⑤-2 工程视角原文 |
| `10-simio-draft-preview.png` | ③-9 草稿预检通过、写回可用 |
| `11-congestion-calibrated.png` | ③-10 拥堵页「已由仿真参数校准」 |
| `12-compare-simio-fresh.png` | ④-1/④-2/④-3 对比页动态绩效（一致） |
| `13-canvas-after-drag.png` | ④-4 画布拖拽后保存按钮可用 |
| `14-compare-simio-stale.png` | ④-6 保存后翻转「基于旧版布局（待重跑仿真）」 |
| `15-business-view-scan.png` | ⑤-3/⑤-4/⑤-5 业务视角脱敏扫描现场 |
| `stage6a-e2e-results.json` | 37 条断言明细 + 网络/控制台取证 |
| `stage6a-e2e-run.log` | run5 原始控制台输出 |

---

## §4 逐条对照设计文档 §7.2 六条双层验收标准

| # | 标准 | 业务层（本阶段前端证据） | 工程层（本阶段证据） | 结论 |
| --- | --- | --- | --- | --- |
| 1 | 真实搬运双口径准确性 | 并排摘要卡同时给出理论满载 vs 真实含空驶的总距（拆重车/空驶）、总工时、需求台数与年化成本增量，并带「基于假设推演」徽标（`01-realistic-result.png`） | `#47` 实测 `12,319.5 / 8,246.0 / 4,073.5 m`、`annualOpexDelta=47457.007576`（倍率 1.1）与 `48830.555556`（倍率 1.0）；退化恒等式、越界 422、不可达 `opexComparable=false` 由 6A-1 单测覆盖，本阶段零后端改动 | 满足 |
| 2 | 计划 vs 实际偏差诊断 | 模板下载、偏差分类计数、疑似返工/逆流醒目标签、5 级可信度分布条、未命中行折叠提示、行点击联动预览（`03` / `04`） | `#48` / `#49` 的 413 / 400 / 422 门禁与零写盘零入库由 6A-1 覆盖；本阶段前端仅展示后端返回值（零自算 KPI） | 满足 |
| 3 | Simio 输入包导出完备性 | 导出弹窗可选 6 页签中文工作簿 / JSON 数据包与「附带真实搬运需求」，点击即下载并 Toast 提示（`05`） | `#50` 附件 `bm_mfg_wh_01-s01_baseline-simio.xlsx` 实测命中；6 页签与 `anchorSha256` / `layout2dViewSha256` 由 6A-1 覆盖 | 满足 |
| 4 | Simio 回传写回与拥堵联动 | 只读基准预检可看拥堵前后对比但写回禁用并提示克隆；克隆草稿后非法回传被阻断、合法回传落盘，拥堵页由「基于未批准假设」变为「已由仿真参数校准」（`06`–`11`） | `dryRun=true` 零写盘、只读 `403`、非法 `422`、`SOURCE_HASH_MISMATCH` 由 6A-1 覆盖；本阶段实测落盘后 `#23` 侧表现为最大高峰饱和度 `80.9%` + 校准徽标 | 满足 |
| 5 | 动态绩效对比与过期门控 | 对比页独立卡片并排展示静态主力总距、日吞吐量、平均在制品、平均交付周期、车辆最高等待占比与校准状态徽标；保存布局后自动翻转为待重跑（`12` / `14`） | `#10` `simioByScenario` 无记录时为空、落库绑定哈希、改写布局后实时 `isStale=true` 由 6A-1 覆盖；本阶段实测落盘后「与当前布局一致」、`#42` 保存后翻转 | 满足 |
| 6 | 向后兼容、脱敏与零污染 | 4 处业务视角扫描（非法回传问题清单 / 对比卡片 / 真实搬运核算 / 计划实际对账）**0 命中**；工程视角可展开原文（`08` / `09` / `15`） | 基准 9 份 JSON、21 份 Schema、`output/` 26 文件 SHA-256 零变动；`tsc` / `vitest` / `build` / `ruff` / `pytest` 全绿；路由 51/52 未变；`output/` 零污染 | 满足 |

---

## §5 冻结资产与 `output/` 零变动核验

方法：对 `cases/benchmarks`、`profiles`、`output` 三个根目录递归取「相对路径 + 字节数 + SHA-256」快照，
实测前、实测后、全部回归后各一次并逐行比对。

| 冻结对象 | 口径 | 文件数 | 结论 |
| --- | --- | ---: | --- |
| 基准 JSON | `cases/benchmarks/bm_mfg_wh_01/**/*.json` | 9 | 零变动 |
| 冻结 Schema | `profiles/` 全部文件 | 21 | 零变动 |
| `output/` 清单 | `output/` 递归全部文件 | 26 | 零变动 |

```
SNAPSHOT_LINES=74
FREEZE_FINAL_MATCH_BEFORE
MATCH_6A1_BASELINE
```

补充：`git status --short -- cases/benchmarks profiles output docs/pdf data/raw` 输出为空；
终核快照与 6A-1 基线快照 `%TEMP%\layout-6a1-freeze-before.txt` 逐行一致（74 行）。

---

## §6 清理记录

- 已停止隔离后端（`127.0.0.1:8019`）与隔离 Vite（`localhost:5199`）后台任务；
  复查 `8019` / `5199` / `9333` 三个端口均为 **FREE**；
- 按命令行匹配 `layout-6a2-e2e` / `vite.e2e-6a2` / `remote-debugging-port=9333` 复查：**0 条残留隔离进程**
  （用户自有 `msedge` / `node` 进程未触碰）；
- 已删除仓库内临时文件 `web/ui/vite.e2e-6a2.config.ts`（未提交）；
- 已删除 `%TEMP%\layout-6a2-e2e` 全目录（截图与结果已入库 `docs/evidence/stage6a-shots/`）；
- 清理后 `git status --short` 仅剩 6A-2 交付物、本留档与用户自有未提交项；`HEAD == origin/main == cb13662`（未提交、未推送）。

---

## §7 微调与待拍板项（未静默放宽）

1. **指令 §5 ① 的年化成本口径**：指令写「年化成本增幅 `+47,457 元/年`」，该值对应**空驶速度倍率 1.1**
   （与 `tests/test_api.py` 的 `47457.007576` 同口径）；而指令 §2 规定 UI 默认倍率为 `1.0`，此时为 `+48,831 元/年`
   （后端 `48830.555556`）。本阶段**未改动默认值**，两种口径均已实测并分别断言（①-2 / ①-5）。**需拍板**：是否把默认值改为 1.1。
2. **「计划外路线」标签在本夹具下不出现**：夹具唯一的计划外行同时命中疑似返工，明细表按业务优先口径
   （`deviationCategoryLabel`）渲染为「疑似返工/逆流」，故整页无「计划外路线」字样；断言改为「分类计数卡 1/1/8/2 + 疑似返工行」。
   非返工的计划外行仍显示「计划外路线」（`DEVIATION_CATEGORY_LABEL` 保留）。
3. **FlowsPage 首个页签文案**：由「流线与热力排行」改为指令口径「流线与负荷表」（页面 H1 仍为「流线与热力分析」）。属可斟酌的最小改动。
4. **组件命名**：指令为 `SimioBridgeDialog.tsx`，设计文档 §7.1 写 `SimioImportDialog.tsx`；本阶段按**指令**命名。
5. **Toast 堆叠遮挡**：连续操作（模板下载 / Simio 导出 / 克隆 / 写回 / 保存）后 Toast 位于顶部居中，
   会覆盖弹窗顶部说明与对比页导读区（见 `08` / `11` / `12` / `14` / `15`）。本阶段**未改动** Toast 位置与层级，供独立复审拍板。
6. **驱动脚本改用真实鼠标事件**：`element.click()` 在面板刚挂载的快速连点下未触发（run1 / run2 无任何 `#47` 请求），
   改为「等待目标出现且可用 + CDP 真实鼠标按下/抬起」。属测试夹具改动，**仓库代码零改动**。
7. **④ 段拖拽候选**：最多尝试 5 个视口内工位，实测首个 `role-wash-01` 即生效。

---

## §8 本阶段未覆盖 / 未执行

- 未接入真实 Simio 软件回传：`#51` 仍以构造负载验证两阶段门禁与写回。
- 未执行任何 `git add` / `commit` / `push`；`HEAD == origin/main == cb13662`。
- 未改动后端、冻结资产与 `package.json` / `package-lock.json`；未新增任何第三方依赖。
- 用户自有未提交改动（`GEMINI.md`、`docs/README.md`、`docs/stage6a-realistic-logistics-and-simio-bridge-design.md`、`docs/hex/`）未触碰。
- 下一步：等待**独立复审**与用户确认后，再按逐路径暂存方式分段提交。
