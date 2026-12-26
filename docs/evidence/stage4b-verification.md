# 阶段 4B-2 验证留档：前端 OptimizePage 集成 Gurobi 状态、Hexaly Excel 导出与回传预检弹窗

- 仓库：`C:\AI\Layout`（远端 `github.com/wyfchina/Layout.git` main，HEAD = `214af76` = origin/main）
- 唯一设计依据：`docs/stage4b-advanced-solvers-and-excel-export-design.md`（§5–§7，验收标准见 §7.1 六条双层对照）
- 实施范围：**仅** `web/ui/` 与本留档（`docs/evidence/stage4b-verification.md`、`docs/evidence/stage4b-shots/`）
- 边界遵守：未修改 `engine/`、`web/api/`、`profiles/`、`cases/benchmarks/bm_mfg_wh_01/`（9 份 JSON）、`docs/pdf/`、`data/raw/`、`docs/hex/`；项目 `output/` 零写入；**未执行 `git commit` / `git push`**
- 后端前置：阶段 4B-1（引擎 + 37 个 REST 接口）已完成并经独立复审通过（200 passed / ruff 全绿），本阶段仅做前端对接

---

## 一、实施内容（4 项任务）

### 任务 1：前端 API 类型与客户端封装

| 文件（相对仓库根） | 改动 |
| --- | --- |
| `web/ui/src/api/types.ts` | 新增 `MipBackend`、`OptimizeRequest`、`SolverCapability`、`SolverCapabilities`、`HexalyExportRequest`、`HexalyImportWarning`、`HexalyImportPlacement`、`HexalyImportResponse`、`SolverStatsRound`、`SolverStats`；`JobView.solverStats` 由 `Record<string, unknown>` 收敛为 `SolverStats`（保留索引签名，向后兼容） |
| `web/ui/src/api/client.ts` | `submitOptimize` 改用 `OptimizeRequest`（支持 `mipBackend` / `gurobiThreads`）；新增 `getSolverCapabilities()`（#35）、`exportHexalyExcel(caseId, scenarioId, body?)`（#36，返回 `{blob, filename}` 并触发浏览器下载）、`importHexalyExcel(caseId, scenarioId, form)`（#37，multipart）；新增 `filenameFromDisposition` / `triggerDownload` 两个内部辅助（零原生弹窗） |

### 任务 2：`OptimizePage` 接入 Gurobi 状态、多核开关与最优性间隙

| 文件（相对仓库根） | 改动 |
| --- | --- |
| `web/ui/src/pages/OptimizePage.tsx` | 进入页面调用 `GET /api/solvers/capabilities`，展示能力徽标（`精确整数求解：Gurobi 12.0.0 可用` / `精确整数求解：自动使用内置开源求解器`）；新增「本次运行求解方法」下拉（按情景配置 / 精确整数规划，仅本次运行生效、不写入情景、不改基准）；`qap_mip` 且 Gurobi 可用时展示「求解后端」三选一与「启用多核加速」勾选（附「多核模式下次优解可能略有波动」提示）；提交时透传 `mipBackend` 与 `gurobiThreads`（未勾选 `1`、勾选 `0`）；完成卡片新增「求解质量」块（理论下界 / 最优性间隙 / 求解后端 / 求解轮次）与 `fallbackReason` 友好中文提示；工程视角折叠区保留原始 `backend` / `fallbackReason` / `branch` / `version` / `threads` 与逐轮 `objective` / `bestBound` / `mipGap` / `nodeCount` / `wallTimeSec` |
| `web/ui/src/utils/stage4b.ts` | 新建纯函数模块：后端中文标签、`fallbackReason` 脱敏、`mipGap` 百分比格式化（含「已证最优」）、理论下界格式化、能力徽标、回传告警与读值路径中文映射、回传文件前置校验、回传表单组装 |
| `web/ui/src/utils/labels.ts` | `SOLVER_METHOD_LABEL` 补齐 `qap_mip` / `tabu_search` / `simulated_annealing` 中文名，避免业务视角直出英文枚举 |

### 任务 3：导出与回传弹窗

| 文件（相对仓库根） | 改动 |
| --- | --- |
| `web/ui/src/pages/OptimizePage.tsx` | 寻优执行按钮旁新增「导出 Hexaly 求解工作簿」（无 `solver_opt` 且未勾选借用配置时禁用并给出原因；对 `s01` 等无自身求解视图的情景自动带 `solverOptOverride`；下载后 Toast 提示用正版 Excel + Analytic Solver 加载项 Optimize 后回传）与「回传 Excel 候选排布」；采纳后复用阶段 3 基线更新逻辑（`refreshCase` → `selectScenario` → `refreshComparison` → 切回画布），**绝不误标新草稿为对比基线** |
| `web/ui/src/components/HexalyImportDialog.tsx` | 新建 Radix `Dialog` 组件（零原生弹窗）：选择 `.xlsx`（前端校验扩展名与 ≤ 10 MB）→ 第一步 `dryRun=true` 预检复核卡（主力工艺总距及相对起点变化、通道效率、年化成本、硬违约/不可达数、混行/逆流冲突数，注明「所有指标均由平台确定性引擎重新核验」；`SOURCE_HASH_MISMATCH` 醒目黄条）→ 第二步填草稿编号与名称「采纳为草稿」（`dryRun=false`，仅预检通过时解锁）；业务视角不直出英文枚举/字段名，工程视角折叠区保留原文 |

### 任务 4：单测、回归、端到端与留档

| 文件（相对仓库根） | 说明 |
| --- | --- |
| `web/ui/src/utils/stage4b.test.ts` | 新建 14 项单测：后端中文标签、`fallbackReason` 脱敏（断言无大写枚举残留）、`mipGap` 百分比格式化、理论下界格式化、**求解质量取轮次防回归（`primaryProvenRound` 正序取第 1 轮）**、能力徽标、回传告警/读值路径中文映射、文件前置校验、`solverOptOverride` 表单组装（仅借用时附带） |
| `docs/evidence/stage4b-shots/` | 9 张 `1440×900` 实测截图（见第四节） |
| `docs/evidence/stage4b-verification.md` | 本文件 |

---

## 二、命令回归（原始输出）

```
PS C:\AI\Layout> & '...\Python312\python.exe' -m pytest -o addopts="" -q
........................................................................ [ 36%]
........................................................................ [ 72%]
........................................................                 [100%]
200 passed in 29.27s

PS C:\AI\Layout> & '...\Python312\python.exe' -m ruff check engine web scripts tests
All checks passed!

PS C:\AI\Layout\web\ui> npx tsc --noEmit
tsc exit=0

PS C:\AI\Layout\web\ui> npm test -- --run
 ✓ src/utils/stage4a.test.ts (11 tests) 14ms
 ✓ src/utils/stage3.test.ts (18 tests) 42ms
 ✓ src/utils/coords.test.ts (18 tests) 12ms
 ✓ src/utils/stage4b.test.ts (14 tests) 59ms
 Test Files  4 passed (4)
      Tests  61 passed (61)

PS C:\AI\Layout\web\ui> npm run build
✓ 2357 modules transformed.
dist/index.html                   0.74 kB
dist/assets/index-OeAIjJVL.css   32.87 kB
dist/assets/index-i-k1DXJC.js   571.00 kB
✓ built in 846ms
build exit=0
```

静态扫描（`web/ui/src/**/*.ts(x)`）：

```
native_alert_confirm_prompt=0     # window.alert / confirm / prompt
hardcoded_hex=0                   # 组件源码硬编码 #hex
```

> 说明：`tsc` / `vitest` / `build` 为**复审收尾补丁后**复跑的最终结果（`stage4b.test.ts` 13 → 14 项、合计 60 → 61 passed）；`pytest` / `ruff` 覆盖的 Python 侧本阶段零改动，200 passed 与 `All checks passed!` 仍为 4B-1 终验结论。

---

## 三、隔离与边界核对

| 项 | 结果 |
| --- | --- |
| 后端隔离 | `LAYOUT_WORKSPACES_DIR=%TEMP%\layout-4b2-e2e\workspaces`、`LAYOUT_DB_PATH=%TEMP%\layout-4b2-e2e\e2e.db`，uvicorn 监听 `127.0.0.1:8765` |
| 前端隔离 | 临时 `vite.e2e.config.ts`（端口 `5199`，`/api` 代理到 `8765`），**测完已删除** |
| 浏览器 | headless Edge 159.0.4402.78 + CDP，`Emulation.setDeviceMetricsOverride` 1440×900（实测 `innerWidth=1440, innerHeight=900`） |
| 项目 `output/` | 零写入（`git status` 无 `output/` 变更） |
| 冻结资产 | `cases/`、`profiles/`、`docs/pdf/`、`data/raw/`、`docs/hex/`、`engine/`、`web/api/` 均无本阶段改动 |
| 既有服务 | `8000`（PID 20564）、`5173`（PID 40188）全程未触碰；隔离端口 8765 / 5199 测完已无监听，headless Edge 进程 0 残留 |
| 临时目录 | `%TEMP%\layout-4b2-e2e\` 已删除 |
| 提交纪律 | 未执行 `git commit` / `git push` |

---

## 四、`1440×900` 浏览器端到端实测（25 项全部 PASS）

| # | 检查项 | 实测结果 |
| --- | --- | --- |
| 1 | 视口 | `1440×900` |
| 2 | Gurobi 能力徽标 | `精确整数求解：Gurobi 12.0.0 可用`（`#35` 返回 `gurobi.available=true / version=12.0.0 / reason=null`） |
| 3 | 切换到 `s02_improved` | 情景按钮显示「精益重排改进方案（同区成组 + 净距达标）」 |
| 4 | 求解后端默认值 | `auto`（自动优先） |
| 5 | 多核提示文案 | 勾选后展示「多核模式下次优解可能略有波动；默认单线程保证结果可复现」 |
| 6 | 结果卡片 | 页面出现 `3,160.00`（主力工艺总距） |
| 7 | 最优性间隙 | `0.00%（已证最优）` |
| 8 | 理论下界 | `4,129.51`（**取第 1 轮全局最优**，求解器目标值口径，见偏差项 D-2 与第七节收尾补丁） |
| 9 | 量纲说明 | 已展示「理论下界与最优性间隙取自第 1 轮全局最优（求解器目标值口径），仅用于证明最优性；与上方平台权威总距（米）不是同一量纲」 |
| 10 | 业务视角泄漏扫描（寻优结果页） | `gurobi_mip` / `ortools_cp_sat_fallback` / `SOURCE_HASH_MISMATCH` / `decision_cells` / `mipGap` / `bestBound` 命中数 **0** |
| 11 | 工程视角原文 | `textContent` 命中 `gurobi` / `mipGap` / `bestBound`（折叠区展开可见） |
| 12 | `s01_baseline` 借用配置 | 「使用…的求解视图作为本次寻优约束」已勾选 |
| 13 | 导出 `.xlsx` | `bm_mfg_wh_01-s01_baseline-hexaly.xlsx`，19,548 字节（下载目录落盘成功） |
| 14 | 决策格改写 | `openpyxl` 将 `1_高管看板与决策` 的 `opt_idx` 改为最优索引 `{role-cnc-02:3, role-wash-01:1, role-asm-01:5}`，命中 3 行 |
| 15 | 预检复核 | 弹窗展示 `4,218.73 m` |
| 16 | 相对起点变化 | `-27.76%` |
| 17 | 权威复核声明 | 「所有指标均由平台确定性引擎重新核验，不采用 Excel 自算数字」 |
| 18 | 违约清零 | 硬约束违约 / 不可达流线 `0 / 0` |
| 19 | 预检弹窗泄漏扫描 | 上述 6 个英文标识命中数 **0** |
| 20 | 采纳后画布 KPI | `实际搬运总距离（工艺路线） 4,218.7 m/日 较基线 -27.76%` |
| 21 | 当前情景 | 已切到回传草稿「现状基线方案（Excel 回传）」 |
| 22 | 未误标基线 | `POST /api/cases/bm_mfg_wh_01/compare` → `baselineScenarioId = s01_baseline`，情景清单含 `s01_baseline-hexaly` |
| 23 | 浏览器控制台 | **0 error** |
| 24 | 网络 | **0 个 4xx / 5xx** |
| 25 | 草稿权威状态 | 情景概览显示「候选未批准 · 推演建议 · 草稿工作区（可写）」 |

截图（`docs/evidence/stage4b-shots/`）：

1. `01-optimize-gurobi-badge.png` —— 寻优页 Gurobi 12.0.0 能力徽标
2. `02-run-options-multicore-hint.png` —— 求解方法 / 后端 / 多核开关与提示文案
3. `03-s02-gurobi-result.png` —— 「求解质量」卡（理论下界 `4,129.51` / 最优性间隙 `0.00%（已证最优）`）
4. `03b-s02-candidate-cards.png` —— `s02` 候选卡片（`3,160.00 m`、候选 1 加权目标 `4,135.51`）
5. `04-engineering-view-raw.png` —— 工程视角原始后端与逐轮指标（`bestBound` 4,129.51 / 4,462.17 / 5,196.48）
6. `05-s01-borrow-config.png` —— `s01` 无求解视图、借用 `s02` 配置
7. `06-export-toast.png` —— 导出成功 Toast
8. `07-import-preview.png` —— 回传预检复核卡（`4,218.73 m` / `-27.76%` / 违约清零）
9. `08-canvas-after-adopt.png` —— 采纳后画布 KPI `较基线 -27.76%`（未误标基线）

---

## 五、逐条对照设计 §7.1 六条双层验收标准

| # | 标准 | 业务层（前端实测） | 工程层（证据） |
| --- | --- | --- | --- |
| 1 | **Gurobi 双基准与自动回退** | 徽标显示 `Gurobi 12.0.0 可用`；`s02` 选精确整数规划运行后展示最优性间隙 `0.00%（已证最优）`；`fallbackReason` 以友好中文呈现（未直出枚举） | 前端透传 `mipBackend` / `gurobiThreads`；`s02` 起点权威 `TVD_actual(PR) = 3,160.0`、`mipGap = 0.0`；回退文案与原因码映射见 `web/ui/src/utils/stage4b.ts` + `stage4b.test.ts`（4B-1 已验证缺包/无授权平稳回退并标注 `fallbackReason`） |
| 2 | **原生 MIQP 与线性化双分支一致** | 前端不做分支选择，仅如实展示后端返回的后端标识与逐轮指标 | 分支选择与逐位一致性由 4B-1（`engine/solvers/gurobi_solver.py` + `tests/test_gurobi_solver.py`）覆盖；本阶段工程视角可查 `branch` 字段 |
| 3 | **Hexaly Excel 编译器结构完备** | 点击「导出 Hexaly 求解工作簿」即下载 6 页签工作簿并给出 Toast 指引（正版 Excel + Analytic Solver 加载项 → Optimize → 回传）；无求解视图且未借用时按钮禁用并说明原因 | 导出走 `#36`，返回 `Content-Disposition` 文件名与二进制流（实测 19,548 字节，零写盘）；6 页签与 54 个隐藏定义名由 4B-1 `tests/test_hexaly_excel.py` 覆盖 |
| 4 | **Hexaly Excel 往返复核一致** | 预检卡展示 `4,218.73 m`、`-27.76%`、违约清零，并注明「所有指标均由平台确定性引擎重新核验」；采纳后生成「候选未批准 · 推演建议」草稿，KPI 与混行冲突全部以平台为准 | `#37` `dryRun=true` 零写盘、`dryRun=false` 落盘到隔离 `workspaces`；读值来源 `decision_cells`（openpyxl 保存后无公式缓存值，走兜底路径）；`SOURCE_HASH_MISMATCH` 以黄条提示 |
| 5 | **接口与安全边界** | 导出不改原方案（零写盘）；回传草稿落在可写工作区，不改只读基准 | 业务接口 34 → 37（含 `/api/health` 共 38）；非法扩展名 400 / 超 10 MB 413 / 缺 `solver_opt` 422 / 重名 409 由 4B-1 覆盖；前端另有扩展名与 10 MB 前置校验；本阶段基准 9 份 JSON 零变动 |
| 6 | **全量回归与桌面实测** | 默认业务视角零技术标识泄漏（2 处扫描均 0 命中）、控制台 0 error、0 个 4xx/5xx | `pytest` 200 passed、`ruff` 全绿、`tsc` 0、`vitest` 61 passed、`build` 0；`1440×900` 25 项实测全绿（收尾补丁后重截 3 张并复测通过）；本留档即 §7.1 要求的 `docs/evidence/stage4b-verification.md` |

---

## 六、偏差项与说明（供独立复审裁决）

| 编号 | 事项 | 说明与处置 |
| --- | --- | --- |
| D-1 | **`s02` 如何「选 `qap_mip`」** | 基准 `s02` 的 `views/solver_opt.json` 为 `qap_cp_sat` 且只读；前端新增「本次运行求解方法」下拉，选择「精确整数规划」时以**求解视图副本**（`solverMethod=qap_mip`）作为 `solverOptOverride` 传给 `#18`，**不写入情景、不改基准、不改后端**。页面明确标注「仅对本次运行生效」。 |
| D-2 | **理论下界量纲与取轮次** | `bestBound` / `mipGap` 为求解器目标值（代理分）口径，与平台权威总距（米）不同量纲（`s02` 实测第 1 轮下界 `4,129.51` 对权威总距 `3,160.00 m`）。复审收尾补丁后统一**正序取第 1 轮全局无排除割轮次**（原实现 `.reverse()` 取最后加割轮次 `5,196.48`），业务视角在卡片下方固定展示量纲说明；工程视角保留原始逐轮字段。 |
| D-3 | **导出字节数与 4B-1 记录略有差异** | 本次实测 19,548 字节（4B-1 冒烟记录 19,441 字节），差异来自工作簿内时间戳/随机种子类元数据；6 页签结构与定义名不变，回归用例仍全绿。 |
| D-4 | **读值路径为 `decision_cells`** | 用 `openpyxl` 保存后公式无缓存值，回传自动走决策格兜底路径（与 4B-1 一致），业务视角显示为「决策格（自动兜底）」。 |
| D-5 | **临时 E2E 配置** | 为隔离代理端口，曾在 `web/ui/` 临时创建 `vite.e2e.config.ts`，**测完已删除**，仓库无残留。 |
| D-6 | **`GET /api/jobs/{id}` 不回 `requestPayload`** | 前端不回显提交时的后端选择，改以 `solverStats.backend` / `fallbackReason` 作为权威回显来源（后端契约未改动）。 |

---

## 七、复审收尾补丁记录（2026-12-26，独立复审后最小收口）

范围：仅 `web/ui/src/utils/stage4b.ts`、`web/ui/src/pages/OptimizePage.tsx`、`web/ui/src/utils/stage4b.test.ts` 与本留档（含 3 张重截截图）；**不动 `engine/`、`web/api/`、`profiles/`、`cases/benchmarks/bm_mfg_wh_01/`、`docs/pdf/`、`data/raw/`、`docs/hex/`，项目 `output/` 零写入，未执行 `git commit` / `git push`**。

| 文件（相对仓库根） | 改动 |
| --- | --- |
| `web/ui/src/utils/stage4b.ts` | 新增纯函数 `primaryProvenRound(rounds)`：按**正序**取第一个含数值型 `bestBound` 或 `mipGap` 的轮次（第 1 轮全局无排除割轮次），不再 `.reverse()` 取最后加割轮次；无满足条件轮次返回 `null` |
| `web/ui/src/pages/OptimizePage.tsx` | `SolverStatsBlock` 改用 `primaryProvenRound(rounds)`；说明文字改为「理论下界与最优性间隙取自第 1 轮全局最优（求解器目标值口径），仅用于证明最优性；与上方平台权威总距（米）不是同一量纲。」 |
| `web/ui/src/utils/stage4b.test.ts` | 新增 1 条防回归用例：传入 3 轮递增 `bestBound`（`4129.507` / `4462.174` / `5196.475`），断言 `primaryProvenRound` 返回第 1 轮 `4129.507`、不等于第 3 轮 `5196.475` |

回归（收尾补丁后复跑）：`npx tsc --noEmit` exit 0；`npm test -- --run` **61 passed**（`stage4b.test.ts` 14 项）；`npm run build` exit 0（`dist/assets/index-i-k1DXJC.js` 571.00 kB）。

隔离 `1440×900` 复测（隔离后端 8765 + 隔离 Vite 5199 + headless Edge + CDP；`LAYOUT_WORKSPACES_DIR` / `LAYOUT_DB_PATH` 指向 `%TEMP%\layout-4b2-e2e\`）：

| 检查项 | 实测结果 |
| --- | --- |
| 情景 | `s02_improved`（「精益重排改进方案（同区成组 + 净距达标）」） |
| 能力徽标 | `精确整数求解：Gurobi 12.0.0 可用` |
| 理论下界（业务视角） | `4,129.51`（= 第 1 轮；补丁前显示第 3 轮 `5,196.48`） |
| 最优性间隙 | `0.00%（已证最优）` |
| 候选 1 加权目标 | `4,135.51` → **理论下界 `4,129.51` ≤ 候选 1 加权目标 `4,135.51`** |
| 工程视角逐轮 | 轮次 1 / 2 / 3 `bestBound` = `4,129.51` / `4,462.17` / `5,196.48`；`backend: gurobi · fallbackReason: — · branch: linearized_milp · version: 12.0.0 · threads: 1` |
| 候选 1 权威总距 | `3,160.00 m`（`0.00%`） |
| 浏览器控制台 / 网络 | **0 error** / **0 个 4xx、5xx** |
| 重截截图 | `docs/evidence/stage4b-shots/03-s02-gurobi-result.png`、`03b-s02-candidate-cards.png`、`04-engineering-view-raw.png`（同名覆盖） |
| 清理 | 隔离服务已停（8765 / 5199 无监听）、headless Edge 0 残留、`%TEMP%\layout-4b2-e2e\` 与临时 `web/ui/vite.e2e.config.ts` 已删除；既有 8000（PID 20564）/ 5173（PID 40188）服务未受影响 |

冻结资产核对：`git status` 显示 `profiles/`、`cases/benchmarks/`、`docs/pdf/`、`data/raw/`、`output/` **零改动**；`docs/hex/` 仍为未跟踪（按约定排除，不纳入 `git add`）。

---

## 八、未执行事项

- 未执行 `git commit` / `git push`（按约定等待独立复审）。
- 未改动 `engine/`、`web/api/`、`profiles/`、`cases/`、`docs/pdf/`、`data/raw/`、`docs/hex/`。
- 未新增任何第三方依赖（复用既有 React / TypeScript / Zustand / Radix UI / Lucide / Vitest / Vite）。
