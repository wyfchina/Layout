# 阶段 5B-2 验证留档：自动候选槽位、红黄绿可行域、预算折中 Pareto 与备选走廊（前端）

- 仓库 / 分支：`C:\AI\Layout` / `main`（`HEAD = origin/main = be96530`，工作区领先 0，**本轮未提交**）
- 验证日期：2026-12-27（隔离端到端实测 11:32–11:33、回归复跑自 11:34:25 起、其后完成冻结核验与清理，均为本地时间 UTC+8；`run-report.json` 内记录的时间戳为 UTC 03:32–03:33，与文件 mtime 11:32–11:33 一致）
- 改动范围：仅 `web/ui/src/**` 与 `docs/evidence/**`。`engine/`、`web/api/`、`profiles/`、`cases/benchmarks/`、`docs/pdf/`、`data/raw/`、`docs/hex/`、`pyproject.toml`、`GEMINI.md`、`docs/README.md`、设计文档**零改动**；**未新增任何 npm 依赖**（`package.json` / `package-lock.json` 未变）
- 状态：**停在独立复审前**；全程未执行 `git commit` / `git push`
- 依据：设计文档 `docs/stage5b-auto-slots-feasibility-pareto-and-corridors-design.md` §8.2（6 条双层验收标准）、§7（业务视角脱敏与治理约束）；5B-1 留档 `docs/evidence/stage5b1-verification.md`；实施指令《阶段 5B-2 开发实施指令》任务五

---

## 1. 交付清单（相对仓库根目录）

### 1.1 新增源文件（5 个，合计 3,270 行）

| 相对路径 | 行数 | 说明 |
| --- | --- | --- |
| `web/ui/src/utils/stage5b.ts` | 983 | 5B 纯函数：槽位/可行域/Pareto/走廊格式化与脱敏映射（含 `paybackText` / `opexSavingText` / `investmentBadgeText` 等） |
| `web/ui/src/utils/stage5b.test.ts` | 755 | 43 个单测用例（脱敏、回收期 null 口径、档位与徽标文案等） |
| `web/ui/src/components/AutoSlotDialog.tsx` | 434 | 支柱一：一键自动生成候选槽位弹窗（run / save 双模式、排除原因分类、只读基准守卫） |
| `web/ui/src/components/CorridorConfigEditor.tsx` | 382 | 支柱四：备选走廊配置（≤5 条、端点/宽度/限高/费用/通行方式、逐条 422 issues 高亮） |
| `web/ui/src/components/ParetoPanel.tsx` | 716 | 支柱三 + 四：预算滑块、SVG Pareto 折中图、前沿对比表、备选走廊收益汇总、采纳入口、工程视角折叠块 |

### 1.2 修改源文件（10 个，合计 +1,230 / −24）

| 相对路径 | +/− | 说明 |
| --- | --- | --- |
| `web/ui/src/api/types.ts` | +263 / −0 | 5B 字段：`candidateSlots` / `feasibilityMap` / `paretoFrontier` / `allBudgetPoints` / `corridorSummaries` / `investmentIsUnapproved` 等 |
| `web/ui/src/api/client.ts` | +44 / −0 | `#44 generateSlots`、`#45 feasibilityMap(caseId, scenarioId, body, signal?)`、`#46 submitParetoOptimize` |
| `web/ui/src/store/useWorkbench.ts` | +212 / −1 | 纯内存 `solverOptOverride` / `setSolverOptOverride`（不落盘、不写情景） |
| `web/ui/src/pages/OptimizePage.tsx` | +267 / −22 | 模式切换 chip 行、`#18` 可选 `opt-max-budget` / `opt-max-relocated` + 「基于未批准估算」徽标、采纳回执扩展 |
| `web/ui/src/components/Inspector.tsx` | +137 / −0 | `FeasibilityCard`（栅格统计 / 当前状态 / 中文原因 / 吸附按钮 / 工程码），挂入 `RolePanel` basic 页签 |
| `web/ui/src/components/canvasScene.tsx` | +111 / −1 | 末尾 `FeasibilityLayer()`（三色栅格 + 吸附引导环 + 悬停浮条） |
| `web/ui/src/components/CanvasStage.tsx` | +66 / −0 | 接线 `#layer-feasibility`（位于 `#layer-aisles` 之后、`#layer-stations` 之前）、悬停匹配/去重、`onPointerLeave` 清空 |
| `web/ui/src/components/SolverSettingsForm.tsx` | +54 / −0 | 自动槽位入口、求解参数覆写徽标与清除 |
| `web/ui/src/styles/app.css` | +52 / −0 | 5B-2 样式块（可行域浮条 `.feas-tip`、走廊卡片 `.corridor-card.invalid`、Pareto 图表与表格） |
| `web/ui/src/styles/tokens.css` | +24 / −0 | 5B-2 语义令牌（`--feas-ok` / `--feas-warn` / `--feas-bad-fill` / `--feas-snap-ring` 等） |

### 1.3 证据与留档（本轮新增）

| 相对路径 | 说明 |
| --- | --- |
| `docs/evidence/stage5b-verification.md` | 本留档（主交付物） |
| `docs/evidence/stage5b-shots/` | 23 张 `1440×900` 截图 + `run-report.json`（35 断言）+ `desens-report.json`（9 断言） |
| `web/ui/dist/` | `npm run build` 产物（`index-BZaqtzAs.css` 45.61 kB / `index-CRFev9Vs.js` 756.34 kB）；已被 `.gitignore` 排除，`git status` 不出现 |

### 1.4 未纳入 / 保持原状（5B-2 开工前既有，本轮一律未动）

- `M GEMINI.md`、`M docs/README.md`（既有未提交修改）
- `?? docs/hex/`（**全程未纳入**）
- `?? docs/stage5b-auto-slots-feasibility-pareto-and-corridors-design.md`（207 行 v0.1 设计文档，本轮只读引用）
- `docs/evidence/stage5b1-verification.md`（5B-1 留档，本轮**禁止修改**，未动）
- `docs/evidence/stage5a-layout-polish.md`（用户已拍板保持现状，不补提交说明）

### 1.5 禁止项自检

| 禁止项 | 结果 |
| --- | --- |
| 改 `engine/`、`web/api/`、`profiles/`、`cases/benchmarks/`、`docs/pdf/`、`data/raw/`、`docs/hex/`、`pyproject.toml` | ✅ 零改动（`git status` 无相关路径） |
| 改 `GEMINI.md`、`docs/README.md`、设计文档、5B-1 留档 | ✅ 零改动 |
| 新增 npm 依赖 | ✅ 零新增 |
| `.ts/.tsx` 出现 `#hex` | ✅ `HEX_MATCHES = 0`（61 文件全扫） |
| `.ts/.tsx` 调用原生 `window.alert/confirm/prompt` | ✅ 调用数 `0`（文本级仅 1 处注释，见 §3） |
| 前端自算业务指标 | ✅ 全部指标来自后端权威回执（`evaluate_scenario()` / `#19` / `#21`），前端仅格式化 |
| 污染 `output/` | ✅ 实测走隔离库与隔离工作区；冻结核验 `output/` 26 文件零变动 |
| `git commit` / `git push` | ✅ 全程未执行 |

---

## 2. 前端三件套与后端零回归（原始输出）

本轮在端到端实测**之后**复跑一遍（确保留档与最终代码状态一致），命令与输出如下。

### 2.1 `npx tsc --noEmit`（cwd `web/ui`）

```
TSC_EXIT=0
```

### 2.2 `npm test -- --run`

```
 RUN  v5.1.2 C:/AI/Layout/web/ui

 ✓ src/utils/stage4c.test.ts (40 tests) 111ms
 ✓ src/utils/stage4b.test.ts (14 tests) 86ms
 ✓ src/utils/stage5a.test.ts (35 tests) 71ms
 ✓ src/utils/stage3.test.ts (25 tests) 58ms
 ✓ src/utils/stage5b.test.ts (43 tests) 66ms
 ✓ src/utils/stage4a.test.ts (16 tests) 22ms
 ✓ src/utils/spotlight.test.ts (27 tests) 59ms
 ✓ src/utils/coords.test.ts (21 tests) 19ms
 ✓ src/utils/split.test.ts (14 tests) 17ms

 Test Files  9 passed (9)
      Tests  235 passed (235)
   Start at  11:34:25
VITEST_EXIT=0
```

### 2.3 `npm run build`

```
> tsc --noEmit && vite build
vite v8.4.6 building client environment for production...
✓ 2371 modules transformed.
dist/index.html                   0.74 kB │ gzip:   0.49 kB
dist/assets/index-BZaqtzAs.css   45.61 kB │ gzip:   8.83 kB
dist/assets/index-CRFev9Vs.js   756.34 kB │ gzip: 219.63 kB
✓ built in 836ms
BUILD_EXIT=0
```

> 构建提示 `Some chunks are larger than 500 kB` 为既有单包体积告警（与 5A 一致），非本轮引入，未做代码分割改动。

### 2.4 后端零回归（`PYTHONPATH=C:\AI\Layout`，Python 3.12）

```
$ python -m ruff check engine web scripts tests
All checks passed!
RUFF_EXIT=0

$ python -m pytest -o addopts="" -q
........................................................................ [ 24%]
........................................................................ [ 48%]
........................................................................ [ 72%]
........................................................................ [ 96%]
...........                                                              [100%]
299 passed in 55.72s
PYTEST_EXIT=0
```

后端文件本轮零改动，299 passed 与 5B-1 封版基线一致。

---

## 3. 静态扫描（`#hex` 与原生弹窗）

扫描范围：`web/ui/src` 下全部 `.ts` / `.tsx`（递归）。

```
SCANNED_FILES=61
HEX_MATCHES=0
NATIVE_WINDOW_CALLS=0
TEXT_LEVEL_WINDOW_MENTIONS=1

File                                      Line Snippet
----                                      ---- -------
web\ui\src\components\DxfImportDialog.tsx    9 * - 全部提示走 Radix Dialog / Toast，禁用原生 window.alert / confirm / p…
```

- `#hex`：正则 `#[0-9a-fA-F]{3,8}\b`，命中 **0**（颜色全部走 `tokens.css` 语义令牌）。
- 原生弹窗：按**调用**口径 `window\.(alert|confirm|prompt)\s*\(` 计数为 **0**；文本级 `window\.(alert|confirm|prompt)` 仅 1 处命中，位于 `web/ui/src/components/DxfImportDialog.tsx:9` 的**注释**（阶段 4C 预存在，非调用，非本轮引入）。

---

## 4. 隔离 `1440×900` 端到端实测

### 4.0 环境与驱动

| 项 | 值 |
| --- | --- |
| 视口 | `1440x900`（`run-report.json` 记录 `viewport = "1440x900"`） |
| 前端 | `http://127.0.0.1:5187/`（Vite，临时配置 `web/ui/vite.config.e2e-8017.ts`，实测后已删除） |
| 后端 | `http://127.0.0.1:8017`（`uvicorn web.api.main:app`，env `LAYOUT_WORKSPACES_DIR` / `LAYOUT_DB_PATH` 指向 `%TEMP%\layout-5b2-e2e`，`LAYOUT_CORS_ORIGINS=http://127.0.0.1:5187`） |
| 浏览器 | headless Edge（`--headless=new --remote-debugging-port=9333 --user-data-dir=%TEMP%\layout-5b2-e2e\edge-profile --window-size=1440,900`） |
| 驱动 | 零依赖 CDP 驱动（`cdp.mjs` + `e2e-helpers.mjs` + `run-e2e.mjs` + `probe-desens.mjs` + `reset-e2e.ps1` + `freeze-check.ps1`），位于临时目录，**按指令随临时目录一并删除**；原始报告已入库 |
| 案例 / 情景 | `bm_mfg_wh_01`「精益壳体机加与仓储配送车间基准算例」；`s01` 现状基线（只读基准）、`s02` 精益重排改进方案、`s03` 负例门控 |
| 轮次 | run1（失败，5 处问题）→ run2（35/35 + 8/9）→ **run3（最终，35/35 + 9/9，exit 0）** |

**run1 → run3 的纠错记录（均为测量或选择问题，未放宽任何业务断言）**：① 三色演示改用 `role-cnc-02`（`role-wash-01` 在 s01 为 50 绿 / 0 黄 / 975 红，无黄格）；② 汇总表选择器排除 `details.tech-fold` 内嵌表；③ `details.tech-fold` 按 summary 文案「全部预算档位点」选取（`document.querySelector` 会先命中 `SolverSettingsForm` 的折叠块）；④ 页面内可见性判定新增 `visSelf`（`display: contents` 无盒模型 rect 恒 0、闭合 `<details>` 非 summary 内容判隐藏），修正「业务视角误报泄漏 / 漏扫 Inspector KV 行」两处测量假象；⑤ 回执「在画布查看」被右下角 Toast 遮挡，改为 `elementFromPoint` 校验 + 重试（第 4 次成功）。

### 4.1 场景① 自动候选槽位（只读基准 `s01`）

- 弹窗为 run 模式（用于本次寻优，仅内存）；采样得 **12 个槽位 = 原位 3 + 自动采样 9**。
- 7 类排除原因全部中文展示：超出厂房边界 78 / 与墙体或障碍重叠 35 / 与固定工位重叠 98 / 占用通道安全包络 36 / 违反硬约束净距 0 / 端口无法接入走廊 0 / 间距过近已去重 16，**排除点合计 263**。
- `warnings = []`（采样无告警）。
- 应用后 Toast：「已装配 12 个候选槽位用于本次寻优（仅内存，不写入情景）」。
- 情景清单前后一致（仍 3 个基准），**只读基准未新增草稿情景**。
- 断言 1–7 全通过；截图 `01-s01-autoslot-sampled.png`、`02-s01-autoslot-override.png`、`19-autoslot-business.png`、`20-autoslot-engineering.png`。

### 4.2 场景② 可行域红黄绿与一键吸附 / `Ctrl+Z`

- 克隆 `s01_baseline` → `s01_baseline-draft`，选中 `role-cnc-02`：`gridStepM = 1.0` → **1025 格（可放置 14 / 有预警 14 / 不可放置 997）**，与 5B-1 §4.2 完全一致；画布同时出现 **2 个吸附引导环**。
- 拖到 `role-qa-01` → 判定「不可放置」，中文原因：「与精密三坐标检验区重叠；与精密三坐标检验区净距 0.00 m，小于建议净距 6.00 m」。
- 悬停红格浮条：「不可放置：超出厂房边界」（纯中文）。
- 点「吸附至最近可行位」→ 当前位置回到「可放置」，KPI 由 **5,840.0 → 6,979.6 m/日** 实时刷新。
- `Ctrl+Z` → 状态回到吸附前的「不可放置」（撤回生效）。
- 断言 8–13 全通过；截图 `03-clone-dialog.png`、`04-draft-feasibility-grid.png`、`05-draft-illegal-drag.png`、`06-draft-after-snap.png`、`07-draft-after-undo.png`、`21-feas-card-business.png`、`22-feas-card-engineering.png`。

### 4.3 场景③ 穿墙备选走廊同步 422

- 在 `s02` 配置新坐标端点支线走廊（`(18,15) → (22,15)`）并提交 `#46` → **同步 422**。
- 走廊卡片标记 `.corridor-card.invalid` 并逐条高亮 issues；业务视角文案纯中文：「走廊穿越了阻断通行的墙体或障碍：中央隔墙（北段）。」（无 `obs-*`、无英文枚举）。
- 断言 14–16 全通过；截图 `08-pareto-corridor-form.png`、`09-pareto-422-corridor.png`。

### 4.4 场景④ Pareto 前沿 + 采纳 + 画布新增通道边

- 备选走廊「中央窄门重载旁路」：`n-door-l → n-door-r`、建设费 50,000 元、限高 4.5 m；预算档位自定义 `0, 50000`。
- 前沿 **2 点**：
  - rank1「现状零投入」**3,160.0 m/日**
  - rank2「低投入快回本（最优改造方案）」**2,520.0 m/日**、年节约 **3,472 元/年**、回收期 **14.40 年**、图上带「走廊」徽标
- 备选走廊收益汇总 1 条、建设费用 50,000；投入口径带「基于未批准估算」徽标。
- 圆点点击联动选中下方行；滑块在 `0` / `50,000` 档位间切换文案并高亮预算内最佳点。
- 工程视角折叠块可展开（含走廊标识 `corr-draft-01` 与 `solverStats` JSON）；业务视角零泄漏（`leakTrace` 归因：4 个 token 全部 `strict = false` 且位于 `details.tech-fold` 内）。
- 采纳第 2 名 → 新草稿 `s02_improved-opt-2`；回执含「移动工位 不移动工位」「已合并写入的备选走廊 中央窄门重载旁路」。
- 「在画布查看」跳转成功（第 4 次重试）→ 画布 KPI **2,520.0 m/日 / 较基线 −56.85% / 走廊 16 条**，未误标「当前情景为对比基线」；情景下拉显示「候选未批准」。
- **API 落盘核验**：`s02` 15 条边 → 采纳草稿 **16 条边**，新增 `corr-draft-01`（`n-door-l → n-door-r`、`widthM 3`、`heightLimitM 4.5`、`allowedModes` 含 `forklift`、`authorityStatus = candidate_not_approved`）。
- 断言 17–30 全通过；截图 `10-pareto-chart-business.png`、`11-pareto-table-slider.png`、`12-pareto-engineering.png`、`13-adopt-dialog.png`、`14-adopt-receipt.png`、`15-adopted-canvas.png`、`16-adopted-scenario-menu.png`。

### 4.5 场景⑤ 双视角脱敏（画布 / 弹窗 / 卡片）

- 画布业务视角扫描范围 `svg.layout-svg` + `.kpi-overlay` + `header.topbar` + `aside.inspector`：**零命中**；工程视角可见 `role-*` 8 个 / `n-*` 13 个。
- 自动槽位弹窗：业务视角首列为「候选槽位 N」且零泄漏；工程视角可见 `slot-orig-01..04` / `slot-auto-01..`。
- 可行域卡片：业务视角零泄漏；工程视角可见「工程码 `AISLE_OVERLAP` / `WARNING_DISTANCE`」；悬停浮条纯中文。
- 断言 24、31–32 + 补充实测 1–6 全通过；截图 `17-canvas-business.png`、`18-canvas-engineering.png`、`19-autoslot-business.png`、`20-autoslot-engineering.png`、`21-feas-card-business.png`、`22-feas-card-engineering.png`。

### 4.6 断言清单（`run-report.json` 35 条 + `desens-report.json` 9 条，全部 `ok = true`）

`run-report.json`（35）：

1. 默认载入 bm_mfg_wh_01 / s01_baseline
2. 弹窗为 run 模式（用于本次寻优，仅内存）
3. 采样得 12 槽位 = 原位 3 + 自动采样 9
4. 7 类排除原因 + 排除点合计全部中文展示
5. 采样无告警（warnings 为空）
6. 应用后 Toast 提示仅内存、不写入情景
7. 只读基准未新增草稿情景（情景清单前后一致）
8. 可行域栅格已渲染（红 / 黄 / 绿三色齐全）
9. 拖到非法位置后判定「不可放置」并给出中文原因
10. 出现最近可行位吸附引导（虚线环 + 引导线）
11. 悬停红格浮条为纯中文
12. 吸附后当前位置回到「可放置」
13. Ctrl+Z 可撤回（状态回到吸附前的不可放置）
14. 走廊标识由前端生成（corr-draft-NN）
15. 走廊穿墙触发同步 422 并逐条高亮
16. 业务视角给纯中文原因（无 obs-* / 无英文枚举）
17. 前沿 2 点（指标 3,160.0 → 2,520.0 m）
18. 第 2 名开启备选走廊（图上带「走廊」徽标）
19. 备选走廊收益汇总 1 条且建设费用 50,000
20. 投入口径标注「基于未批准估算」
21. 点击圆点联动选中下方行
22. 预算滑块可筛选并高亮预算内最佳点
23. 工程视角可展开走廊标识与全部预算档位点
24. 业务视角 5B-2 面板零内部编号 / 英文枚举泄漏
25. 采纳回执含移动工位与已合并写入的备选走廊中文名
26. 采纳后画布切到新草稿
27. KPI 未误标「当前情景为对比基线」
28. 画布新增通道边（备选走廊已合并写入）
29. 新草稿权威状态为「候选未批准」
30. 落盘平面新增备选走廊边（3.0 m 宽 / 4.5 m 限高 / 含叉车）且权威状态为 candidate_not_approved
31. 业务视角画布 / KPI / 顶栏 / Inspector 零内部编号与英文枚举
32. 工程视角可见原始标识
33. console.error = 0
34. 未捕获异常 = 0
35. 除预期 422 外无意外 4xx/5xx

`desens-report.json`（9）：

1. 自动槽位弹窗（业务视角）零内部编号 / 英文枚举
2. 业务视角槽位首列为「候选槽位 N」
3. 工程视角可查 slot-orig-* / slot-auto-*
4. 可行域属性栏卡片（业务视角）零内部编号 / 英文枚举
5. 可行域悬停浮条（业务视角）零内部编号 / 英文枚举
6. 工程视角可展开工程码（英文枚举原文）
7. console.error = 0
8. 未捕获异常 = 0
9. 无意外 4xx/5xx

### 4.7 运行时健康与步骤耗时

| 步骤 | ok | 耗时 |
| --- | --- | --- |
| `00-open-app` | ✅ | 3,066 ms |
| `01-autoslot-readonly` | ✅ | 6,440 ms |
| `02-feasibility-snap-undo` | ✅ | 11,800 ms |
| `03-pareto-422` | ✅ | 12,403 ms |
| `04-pareto-complete-adopt` | ✅ | 23,478 ms |
| `05-desensitization-canvas` | ✅ | 2,197 ms |

```
errorReport = {
  "consoleErrors": [],
  "exceptions": [],
  "badResponses": [{ "url": ".../scenarios/s02_improved/optimize/pareto", "status": 422 }],
  "responses": 113
}
```

`console.error = 0`、未捕获异常 `= 0`、113 个响应中唯一非 2xx 为**预期**的走廊穿墙 422。

---

## 5. 设计文档 §8.2 双层验收标准逐条对照

图例：✅ 本轮实测通过；⚠️ 沿用 5B-1 已核验（本轮未重跑）；⬜ 本轮未覆盖（如实标注）。

| # | 标准 | 业务层（本轮证据） | 工程层（本轮证据） | 判定 |
| --- | --- | --- | --- | --- |
| 1 | 自动候选槽位可用性 | ✅ 一键生成得 12 槽位（原位 3 + 自动采样 9），7 类排除原因全中文、排除点合计 263，`warnings = []`，Toast 声明「仅内存、不写入情景」，只读基准未新增草稿（断言 1–7） | ⚠️ `candidateSlots[]` 100% 过 `validate_view(..., "solver_opt")`、原位 `keep_current` 必留、L 型非矩形厂房无越界、同输入确定性逐位一致由 5B-1 §4.1 与 `tests/test_slot_generator.py` 覆盖；本轮 UI 侧仅复核计数一致性（12 = 3 + 9、越界排除 78 点、无告警） | 业务层 ✅ / 工程层 ⚠️ |
| 2 | 红绿可行域与一键吸附 | ✅ 1025 格三色栅格（14 / 14 / 997）+ 吸附引导环；非法拖拽判「不可放置」并给中文原因；悬停浮条纯中文；吸附后「可放置」且 KPI 5,840.0 → 6,979.6 m/日；`Ctrl+Z` 可撤回（断言 8–13） | ✅ 颜色全走 `tokens.css`（静态扫描 `#hex = 0` 佐证）；⚠️ `nearestFeasible` 复检 `hard_gate == 0` 沿用 5B-1 §10.1；⚠️ `< 200 ms` 沿用 5B-1 §7.10 实测 63–129 ms（本轮 UI 侧未单独计时，步骤 02 的 11.8 s 含多次拖拽/吸附/撤回与截图）；⬜ 「超 4,000 点自动放大步长」本轮未触发（1.0 m = 1025 格），由 `tests/test_feasibility.py:310–327` 覆盖（`effectiveGridStepM > 0.5`、`len(cells) ≤ MAX_GRID_POINTS`、中文告警含 4000） | 业务层 ✅ / 工程层部分 ⚠️ + 1 项 ⬜ |
| 3 | 预算折中 Pareto 单调性 | ✅ 滑块在 `0` / `50,000` 档切换文案并高亮预算内最佳点；rank1「现状零投入」3,160.0 m/日 → rank2「低投入快回本（最优改造方案）」2,520.0 m/日 + 年节约 3,472 元/年 + 回收期 14.40 年 + 「走廊」徽标；圆点联动选中行；投入带「基于未批准估算」徽标（断言 17–22） | ⚠️ CP-SAT 与 Gurobi 12 双后端一致、严格非支配、断路解回收期置 `null` 由 5B-1 §4.3 / §4.4 覆盖；本轮 UI 侧观察到 2 点前沿投入升（0 → 50,000）、距离降（3,160.0 → 2,520.0），与「严格非支配」一致；⬜ 断路解分支本轮未出现（前沿 2 点均有回收期），`null` 文案由 `web/ui/src/utils/stage5b.test.ts:497–501` 与 `ParetoPanel.tsx:83–88` 保证，UI 未实测触发 | 业务层 ✅ / 工程层 ⚠️ + 1 项 ⬜ |
| 4 | 离散备选走廊联合寻优与采纳 | ✅ 配置 1 条备选走廊并看出「开哪条最值」（前沿第 2 名开启走廊、收益汇总 1 条 50,000 元）；穿墙支线被阻断并逐条高亮；采纳后回执含移动工位与已合并走廊中文名，「在画布查看」跳到新草稿画布，走廊 15 → 16、KPI 2,520.0 m/日（−56.85%）、情景标「候选未批准」（断言 14–16、18–19、25–30） | ✅ 穿墙 422 实测（`#46` 同步 422 + `.corridor-card.invalid` + 纯中文文案）；✅ 落盘核验新增 `corr-draft-01`（`widthM 3` / `heightLimitM 4.5` / 含 `forklift` / `authorityStatus = candidate_not_approved`）；⚠️ `#21` 落盘过 `validate_view()` 沿用 5B-1；⬜ 「超过 5 条被 422 拦截」本轮未触发（仅配置 1 条），由 5B-1 `tests/test_pareto.py` / `tests/test_api.py` 覆盖 | 业务层 ✅ / 工程层 ✅ + 1 项 ⬜ |
| 5 | 向后兼容与零污染 | ✅ 旧情景与既有寻优、对比、DXF、矩阵流程未触碰；实测全程走隔离库与隔离工作区，仓库 `output/` 零写入 | ✅ 基准 9 份 JSON、`profiles/` 21 个 Schema、`output/` 26 个文件零变动（`FREEZE_OK = 1`，见 §6）；⚠️ `#18` 无新参行为逐位不变、路由 43 → 46（47 含 health）沿用 5B-1 §2 / §3（本轮未改后端）；⚠️ 设计文档写「19 份 Schema」，本轮与 5B-1 基线一致按 `profiles/` 实际枚举 **21** 个 Schema 文件核验（`DIFF = 0`），数量口径差异如实记录、未静默对齐 | 业务层 ✅ / 工程层 ✅ + 口径观察 |
| 6 | 双视角脱敏与全量回归 | ✅ 画布业务视角（`svg.layout-svg` + `.kpi-overlay` + `header.topbar` + `aside.inspector`）零命中；工程视角可见 `role-*` 8 / `n-*` 13；弹窗首列「候选槽位 N」、工程视角 `slot-orig-01..04` / `slot-auto-01..`；卡片业务视角零泄漏、工程视角「工程码 `AISLE_OVERLAP` / `WARNING_DISTANCE`」；悬停浮条纯中文；5B-2 面板零泄漏（`leakTrace`：4 个 token 全部 `strict = false` 且位于 `details.tech-fold` 内）（断言 24、31–32 + 补充 1–6） | ✅ `pytest` 299 passed、`ruff` All checks passed、`tsc` exit 0、`vitest` 9 文件 / 235 passed、`build` exit 0；✅ 静态扫描 `#hex = 0`、原生弹窗调用 `= 0`；✅ 隔离 `1440×900` 截图 23 张 + 2 份原始报告留档齐全 | ✅ 全项通过 |

---

## 6. 冻结资产零变动核验

基线：`%TEMP%\layout-5b1-baseline.json`（`capturedAt = 12/27/2026 06:28:49`，`head = 2f46c24`；比对脚本对 mtime 做 `yyyy-MM-dd HH:mm:ss` 归一化）。**实测后**与**清理前**各核验一次，结果一致：

```
BASELINE_CAPTURED_AT=12/27/2026 06:28:49
BASELINE_HEAD=2f46c24
BENCHMARK_JSON=9 DIFF=0
PROFILES=21 DIFF=0
OUTPUT_BASELINE=26 OUTPUT_CURRENT=26 DIFF=0
FREEZE_OK=1
```

| 冻结对象 | 数量 | 结果 |
| --- | --- | --- |
| `cases/benchmarks/**` 基准 JSON（SHA-256） | 9 | `DIFF = 0` |
| `profiles/**` Schema（SHA-256） | 21 | `DIFF = 0` |
| `output/**` 清单（文件数 / 字节 / mtime） | 26 → 26 | `DIFF = 0`（零新增、零缺失） |

9 份基准 JSON 的逐个 SHA-256 见 `docs/evidence/stage5b1-verification.md` §6（本轮未变，未重复列表）。

---

## 7. 实现微调 / 待拍板项（未静默放宽任何验收断言）

1. **回收期 `null` 两处文案口径**：卡片走纯函数 `paybackText()` → 「—（不构成回本结论）」（实施指令 §1.3，`web/ui/src/utils/stage5b.ts:581–586`）；前沿对比表走 `ParetoPanel.tsx:83–88` 的本地 `paybackCellText()` → 「不适用 / 成本口径不完整」（实施指令 §4.4）。两套文案按指令分别实现，是否统一待拍板。
2. **Pareto 模式未重复渲染求解方法 / 后端 / 多核控件**：改用 `settingsNote` 说明「沿用『单次最优寻优』页设置」，对应值仍传入 `#46`（`solverOptOverride`）。
3. **备选走廊标识由前端生成**（`corr-draft-NN`），与 5B-1 实测使用的 `corr-door-heavy` 不同；几何、费用与数值可复现，实测所用标识如实记录为 `corr-draft-01`。
4. **`details.tech-fold` 在业务视角仍渲染**（折叠，summary「工程视角：全部预算档位点与原始求解统计」，内容由 `open={isEngineering}` 受控隐藏）。业务视角零泄漏已由 `leakTrace` 实测证实，属观察项。
5. **采纳回执行「（来源情景 s02_improved，任务 job-xxxx）」在业务视角直出内部编号**：已用 `git show HEAD:web/ui/src/pages/OptimizePage.tsx` 核实为阶段 4C 既有口径、**非 5B-2 引入**；整页扫描命中 `job-*` 1 处、`s01_/s02_` 1 处。是否加工程视角门控未拍板。
6. **静态扫描计数口径**：按「调用」计数（`window.(alert|confirm|prompt)\s*\(`）为 0；文本级唯一命中为 `DxfImportDialog.tsx:9` 注释（预存在）。
7. **可行域图层挂载顺序**：`#layer-feasibility` 置于 `#layer-aisles` 之后、`#layer-stations` 之前，避免遮盖工位本体。
8. **可行域二次刷新期间「吸附至最近可行位」短暂禁用**（loading）：run2 观测到，run3 未复现为缺陷。
9. **右下角 Toast 可遮挡采纳回执「在画布查看」**：实测第 4 次重试成功（`.toaster { position: fixed; right: 16px; bottom: 16px; z-index: 60 }`、`.toast { pointer-events: auto }`）。是否调整 Toast 位置或回执层级待拍板。
10. **实测测量口径修正**：页面内可见性判定自写 `visSelf`（`display: contents` 无盒模型、闭合 `<details>` 非 summary 内容判隐藏），用于修正「业务视角误报泄漏」与「漏扫 Inspector KV 行」两处测量假象；属测量工具修正，未放宽任何业务断言。

---

## 8. 未决问题（需用户 / 架构师拍板）

1. §7 第 1、2、5、9 条（回收期 null 双口径、Pareto 设置复用说明、采纳回执内部编号、Toast 遮挡）待拍板。
2. `docs/evidence/stage5b1-verification.md` §8.1 仍把 `#21` 路径口径记为未决，而设计文档 §5.3（第 156 行）/ §6（第 167 行）已订正为 `POST /api/jobs/{job_id}/candidates/{rank}/adopt`。**本阶段禁止修改该留档，未动**；是否追加一行并单独提交待拍板。
3. 设计文档 `docs/stage5b-auto-slots-feasibility-pareto-and-corridors-design.md` 仍为未跟踪状态（207 行 v0.1），本阶段按约定只读引用、未动。
4. `docs/evidence/stage5a-layout-polish.md` 保持现状（用户已拍板不补提交说明）。
5. 5B-2 前端 15 个文件（10 修改 + 5 新增）与 `docs/evidence/stage5b-shots/`、`docs/evidence/stage5b-verification.md` **尚未提交**；是否提交、是否推送待用户明确指令（本轮禁止 commit / push）。
6. 5B-1 留档 §8.1 的关闭口径未同步关闭（见第 2 条）。

---

## 9. 结论

阶段 5B-2 前端（自动候选槽位弹窗、画布可行域红黄绿图层与一键吸附、预算滑块 + Pareto 折中图 + 备选走廊配置与采纳、`tokens.css` 语义令牌）全部落盘；前端三件套（`tsc` / `vitest` 235 passed / `build`）与后端零回归（`ruff` 全绿 / `pytest` 299 passed）全绿；静态扫描 `#hex = 0`、原生弹窗调用 `= 0`；隔离 `1440×900` 五场景端到端实测 **35 + 9 断言全通过（exit 0）**；冻结资产（基准 9 / profiles 21 / output 26）零变动；隔离进程与临时文件已清理。

**停在独立复审前，全程未执行 `git commit` / `git push`。**

---

## 10. 清理与残留

| 项 | 结果 |
| --- | --- |
| 隔离后端 | PID 15488（`python -m uvicorn web.api.main:app --host 127.0.0.1 --port 8017`）—— 核对命令行后 `Stop-Process` ✅ |
| 隔离前端 | PID 15552（`node node_modules/vite/bin/vite.js --config vite.config.e2e-8017.ts --host 127.0.0.1 --port 5187 --strictPort`）—— 核对命令行后 `Stop-Process` ✅ |
| headless Edge | PID 7512（`--remote-debugging-port=9333 --user-data-dir=%TEMP%\layout-5b2-e2e\edge-profile`）—— 核对命令行后 `Stop-Process` ✅；复核无残留隔离 Edge 子进程 |
| 端口复核 | `8017` / `5187` / `9333` **无监听** ✅；本机 `8000` / `5173` 全程未触碰；用户自有 `127.0.0.1:8008` 后端进程未受影响 |
| 临时 Vite 配置 | `web/ui/vite.config.e2e-8017.ts` **已删除** ✅（`git status` 不再出现，未提交） |
| 临时目录 | `%TEMP%\layout-5b2-e2e`（CDP 驱动、隔离库、截图、日志）**已删除** ✅（`temp_exists = False`；首次删除因目录句柄被占用失败且内容已清空，第 2 轮重试成功） |
| 冻结基线 | `%TEMP%\layout-5b1-baseline.json` **保留**（5B-1 基线，供后续复测比对） |
| 原始报告 | 已入库 `docs/evidence/stage5b-shots/run-report.json` 与 `docs/evidence/stage5b-shots/desens-report.json` ✅ |

---

## 11. 截图与原始报告索引（`docs/evidence/stage5b-shots/`）

| 文件 | 内容 |
| --- | --- |
| `00-home-canvas.png` | 载入 `bm_mfg_wh_01` / `s01_baseline` 首屏 |
| `01-s01-autoslot-sampled.png` | 只读基准自动槽位采样结果（12 槽位 + 排除原因） |
| `02-s01-autoslot-override.png` | 应用后求解参数覆写徽标 |
| `03-clone-dialog.png` | 克隆草稿弹窗（`s01_baseline-draft`） |
| `04-draft-feasibility-grid.png` | 草稿可行域三色栅格 + 吸附引导环 + 卡片统计 |
| `05-draft-illegal-drag.png` | 拖到非法位置 → 「不可放置」+ 中文原因 |
| `06-draft-after-snap.png` | 吸附后「可放置」+ KPI 刷新 |
| `07-draft-after-undo.png` | `Ctrl+Z` 撤回后回到不可放置 |
| `08-pareto-corridor-form.png` | 备选走廊配置表单 |
| `09-pareto-422-corridor.png` | 穿墙走廊同步 422 + 逐条高亮 |
| `10-pareto-chart-business.png` | Pareto 折中图（业务视角） |
| `11-pareto-table-slider.png` | 前沿对比表 + 预算滑块 |
| `12-pareto-engineering.png` | 工程视角折叠块（走廊标识 + 全部预算档位点 + `solverStats`） |
| `13-adopt-dialog.png` | 采纳弹窗 |
| `14-adopt-receipt.png` | 采纳回执（移动工位 + 已合并走廊） |
| `15-adopted-canvas.png` | 采纳后画布（KPI 2,520.0 m/日、走廊 16 条、候选未批准） |
| `16-adopted-scenario-menu.png` | 情景下拉「候选未批准」 |
| `17-canvas-business.png` | 画布业务视角（零内部编号） |
| `18-canvas-engineering.png` | 画布工程视角（`role-*` / `n-*` 可见） |
| `19-autoslot-business.png` | 自动槽位弹窗业务视角（「候选槽位 N」） |
| `20-autoslot-engineering.png` | 自动槽位弹窗工程视角（`slot-orig-*` / `slot-auto-*`） |
| `21-feas-card-business.png` | 可行域卡片业务视角（零泄漏） |
| `22-feas-card-engineering.png` | 可行域卡片工程视角（工程码原文） |
| `run-report.json` | 端到端实测原始报告（6 步骤 + 35 断言 + `leakTrace` + `errorReport`） |
| `desens-report.json` | 双视角脱敏补充实测原始报告（9 断言 + 弹窗/卡片双视角文本） |

---

## 12. 独立复审收尾补丁（2026-12-27）

独立复审结论：整体通过（自动槽位、画布红黄绿可行域与吸附、穿墙走廊拦截、采纳落盘画布渲染均符合预期）；「Pareto 沿用单次寻优设置」与「不回改 5B-1 留档」两项确认维持现状。本节记录封版前 3 处极小收尾补丁与最终回归数字。**本轮未执行 `git commit` / `git push`，未触碰后端与冻结资产。**

### 12.1 补丁 1：Pareto SVG 折中图防裁切与防压字（`web/ui/src/components/ParetoPanel.tsx`）

| 项 | 改前 | 改后 |
| --- | --- | --- |
| 绘图区边距 | `CHART_PAD = 44`（右 / 上边距各 44） | `CHART_PAD = 56`（右 / 上边距各 56） |
| 图高 | `CHART_H = 280` | `CHART_H = 300` |
| X 轴刻度基线 | `CHART_H - CHART_PAD + 14` | `PLOT_BOTTOM + CHART_TICK_DY`（`CHART_TICK_DY = 18`） |
| 圆点标签锚点 | 固定 `textAnchor="middle"`、`x = sx`、`y = sy - 12` | 动态 `start` / `middle` / `end`（贴绘图区左边界用 `start`、贴右边界用 `end`、其余 `middle`，另有 SVG 视口溢出兜底）；`x` 内缩 `LABEL_INSET = 4`，`y = sy - LABEL_DY`（14） |
| 「走廊」徽标 | `x = sx + 8`、`y = sy + 6`（落在绘图区右下方，压住 X 轴刻度 `50,000`） | `x = sx + BADGE_GAP`（12）、`y = sy - BADGE_DY`（9），即圆点右侧、垂直居中略偏上；右侧空间不足（`sx + 12 + 30 > CHART_W`）时翻到左侧 |

新增纯函数 `estimateLabelWidth(text, fontSize)`（CJK / 全角按字号计、其余按 0.56 字号计）与 `labelAnchor(sx, halfWidth)`；`viewBox` 与 `paretoScreenPoints` 调用口径不变（仍用 `CHART_W` / `CHART_H` / `CHART_PAD`）。

### 12.2 补丁 2：统一静态回收期 `null` 三态业务口径

`web/ui/src/utils/stage5b.ts` 的 `paybackText(years, context?)` 改为按业务真实原因区分（新增导出接口 `PaybackContext`）：

| 条件 | 文案 |
| --- | --- |
| `paybackYears` 为有效正数 | `X.XX 年`（两位小数） |
| `totalInvestment <= 0` | `无需回本（零投入）` |
| `annualOpexSaving === null / undefined / 非有限` | `不适用（成本口径不完整）` |
| `annualOpexSaving <= 0` | `不回本（无正向节约）` |
| 投入 > 0 且节约 > 0 但回收期缺失 / 非正（兜底） | `—（不构成回本结论）` |

`ParetoPanel.tsx` 删除本地 `paybackCellText`（原把「现状零投入」行标成「不适用 / 成本口径不完整」），前沿对比表回收期单元格改为统一调用 `paybackText(point.paybackYears, { totalInvestment, annualOpexSaving })`；`stage5b.test.ts` 改写旧断言并补齐三态单测（有效正数 / 零投入 / 成本口径不完整 / 无正向节约 / 兜底）。5B-2 范围内回收期渲染点仅此一处，5A 拖拽算账卡片仍用自有 `—` 口径、不在本次补丁范围。

### 12.3 补丁 3：Toast 防遮挡 + 采纳回执双视角脱敏

- `web/ui/src/styles/app.css`：`.toaster` 由 `right: 16px; bottom: 16px` 改为顶部居中 `top: 56px; left: 50%; transform: translateX(-50%); bottom: auto; right: auto;`，不再遮挡右下角「在画布查看」按钮与右侧属性栏。
- `web/ui/src/pages/OptimizePage.tsx`：采纳回执「草稿」行默认业务视角仅展示 `「${adopted.scenarioName}」`，仅 `isEngineering` 为真时附带 `（来源情景 ${adopted.parentScenarioId}，任务 ${adopted.jobId}）`。

### 12.4 最终回归数字

| 项 | 结果 |
| --- | --- |
| `npx tsc --noEmit` | exit 0 |
| `npm test -- --run` | 9 文件 / **235 passed**（`stage5b.test.ts` 43 用例，含三态单测） |
| `npm run build` | exit 0（`index-B9omp47g.css` 45.64 kB、`index-DWV_PVgB.js` 757.03 kB） |
| 静态扫描（61 个 TS / TSX） | `HEX_MATCHES = 0`、`NATIVE_WINDOW_CALLS = 0`（文本级唯一命中为 `DxfImportDialog.tsx:9` 注释） |
| 隔离 1440×900 复测 | 重跑完整 6 步骤驱动，**40 断言全通过（35 原 + 5 补丁）**，exit 0 |
| 冻结资产 | `BENCHMARK_JSON=9 DIFF=0`、`PROFILES=21 DIFF=0`、`OUTPUT 26→26 DIFF=0`、`FREEZE_OK=1` |
| 后端 | 零改动（未触碰） |

### 12.5 补丁验证点（隔离实测，步骤 `04-pareto-complete-adopt`）

| 验证点 | 实测 | 证据 |
| --- | --- | --- |
| 最右端标签完整无截断 | rank2「低投入快回本（最优改造方案）」`text-anchor="end"`，标签右边界 789.8 px ≤ SVG 右边界 861 px；rank1「现状零投入」`text-anchor="start"`；两点 `inside = true` | `run-report-patch12.json` → 步骤 `04` 的 `chartGeo` |
| 「走廊」徽标不压 `50,000` | 徽标 `bottom = 1364.7` < 刻度 `50,000` 的 `top = 1367.1`，`overlap = false`；徽标 `right = 844.4` ≤ SVG `right = 861` | 同上 |
| 零投入行显示「无需回本（零投入）」 | rank1 行回收期单元格 = `无需回本（零投入）`；rank2 = `14.40 年` | `11-pareto-table-slider.png` + 原始报告 |
| 回执「在画布查看」第 1 次点击即命中 | `canvasClick.attempt = 1`、`probe.ok = true`（Toast 已移至顶部居中） | `14-adopt-receipt.png` + 原始报告 |
| 业务视角回执无 `s02_` / `job-*` | 回执文本仅含情景中文名，无内部编号 | 原始报告 `receipt` |

### 12.6 复测环境与清理

- 隔离后端 `8017`（`LAYOUT_WORKSPACES_DIR` / `LAYOUT_DB_PATH` / `LAYOUT_CORS_ORIGINS` 均指向 `%TEMP%\layout-5b2-e2e`）、前端 Vite `5187`（临时配置 `web/ui/vite.config.e2e-8017.ts`）、headless Edge CDP **`9343`**（本轮 `9333` 被其他任务占用，改用 `9343` 并使用独立 `edge-profile`；实测后按命令行核对停止，未影响该任务进程）。
- 3 个隔离进程按命令行核对后 `Stop-Process`；`8017` / `5187` / `9343` 复核无监听；临时 Vite 配置与 `%TEMP%\layout-5b2-e2e` 已删除（`TEMP_EXISTS = False`）；冻结基线 `%TEMP%\layout-5b1-baseline.json` 保留；用户自有 `127.0.0.1:8008` 后端与其他任务进程未受影响。
- 入库：`11-pareto-table-slider.png`、`12-pareto-engineering.png`、`14-adopt-receipt.png` **同名重截**（其余 20 张截图与 `run-report.json` / `desens-report.json` 保持 run3 原状）；新增本轮原始报告 `run-report-patch12.json`。

### 12.7 结论

3 处收尾补丁全部落地，并通过前端三件套、静态扫描、隔离 1440×900 复测与冻结资产核验；**停在提交前，等待是否提交 / 推送的明确指令**。
