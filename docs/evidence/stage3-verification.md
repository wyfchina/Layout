# 阶段 3B 验证留档：前端工作台升级与桌面端端到端收口

- 留档时间：2026-12-25（本地，UTC+8）；本轮按「阶段 3B 拍板定案与最小收尾补丁」更新
- 留档范围：阶段 3B —— `OptimizePage` 三页签（自动排布寻优 / 敏感性压测 / 高峰拥堵与交叉冲突）、`GovernancePage` 四模块独立审查与逐条签认台、导出按钮接入签认状态、业务/工程双视角脱敏、`1440×900` 桌面端全流程实测；本轮补：签认台默认「业务视角」去程序化、`stale` 场景浏览器补测、`s02_improved` 双基准复核
- 截图与报告：`docs/evidence/stage3b-shots/`（**48 张 PNG** + `e2e-report.json` + `patch-e2e-report.json` + `patch-s02-report.json`）
- 前置留档：[stage3a-verification.md](stage3a-verification.md)（阶段 3A 引擎与后端）

## 1. 结论摘要

| 项目 | 结果 |
| :--- | :--- |
| 后端全量回归 | `pytest` **107 passed in 29.05s**（exit 0，含本轮新增并发回归用例）；`ruff check engine web scripts tests` **All checks passed**（exit 0） |
| 前端单测 | `npm test -- --run` **2 files / 21 tests passed**（`stage3.test.ts` 9 例，含本轮新增 1 例业务/工程视角证据文案；`coords.test.ts` 12 例） |
| 前端构建 | `npm run build`（`tsc --noEmit && vite build`）**零错误**，`2351 modules transformed`、`built in 3.66s`；仅既有 chunk `> 500 kB` 提示 |
| 静态核查 | 组件与页面 **零原生弹窗**（无 `alert/confirm/prompt`）、**零硬编码 `#hex`**（本轮未新增样式） |
| 桌面端端到端 | 16 步全流程 **全部通过**（`e2e-report.json` `ok=true`）；本轮补丁补测 **6 步**（`patch-e2e-report.json` `ok=true`）与 `s02` 脱敏补测 **2 步**（`patch-s02-report.json` `ok=true`）全部通过 |
| 冻结约束 | `profiles/`、`cases/`、`docs/pdf/`、`data/raw/` 与冻结 `profiles/schemas/bundles/calculation_receipt.schema.json` **零改动**；项目 `output/` **本轮未被写入**（最近写入时间 `2026-12-25 07:08:13`，早于本轮；实测改用隔离 `LAYOUT_WORKSPACES_DIR` / `LAYOUT_DB_PATH`） |
| 验收标准 | **8 条全部通过（8/8）**：标准 1 按 v0.2 双基准口径通过，标准 7 补齐 `stale` 浏览器实测证据 |

> 第三方独立审计闭环（2026-12-25）后：前端单测增至 **30 例**、`favicon.ico` 404 已消除、采纳候选后画布不再误标基线，详见 §6「第三方审计闭环修复记录」。

## 2. 阶段 3 必过验收标准（设计 §7.1，8 条）对照

| # | 标准要点 | 3B 实测 / 证据 | 结论 |
| :--- | :--- | :--- | :--- |
| 1 | CP-SAT 一键寻优：0 违约、0 断路、距离更短；按 v0.2 **双基准**口径：`s01_baseline` 起点 `TVD_actual(PR) ≤ 4,218.73` 且两次逐位一致；`s02_improved` 起点输出 `3,160.0` | `s01`：页面实测 Top-1 `4,218.73 m`（`-27.76%`）、`违约清零`、冲突 `7`（`-3`）、加权目标 `5,260.59`，两次独立运行数值逐位一致（`02-optimize-candidates-*.png`）。`s02`：API 连跑两次 + 页面一次，Top-1 均为 `3,160.00 m`（`0.00%`）、通道效率 `56.21%`、年化 `95,115 元`、冲突 `9`、移动工位 `0`、加权目标 `4,135.51`（`20-s02-optimize-3160-*.png`）；`solverStats.backend = ortools_cp_sat`，3 轮均 `OPTIMAL`；指派 `role-asm-01→slot-e-n2 (30,15)`、`role-cnc-02→slot-e-n1 (24,15)`、`role-wash-01→slot-e-s1 (24,6)`，与 `s02_improved/views/layout_2d.json` 实际 placements 完全一致；耗时 `2.17 s`（冷跑）/ `0.22 s`、`0.24 s`（热跑），均 `< 5 s` | **通过**（双基准均达标，未改求解器） |
| 2 | 采纳标为未批准草稿、不覆盖现状；采纳仅写 `output/workspaces/`，基准 9 份 JSON 零变动 | 采纳 `候选 1` → 草稿 `s01_baseline-opt-1`（`isReadOnly=false`、`authorityStatus=candidate_not_approved`），仅出现在隔离工作区；基准 3 情景仍 `isReadOnly=true`；`cases/` 无改动 | 通过 |
| 3 | 封 `e-door` 不影响叉车、暴露手推车绕行；产量放大露出台数跳变；无写盘副作用 | 封路：总距离 `6,189 → 7,389 m`（`+19.39%`）、改道绕行 `2` 条、手推车工时 `+0.33 h`、叉车 `0`、新增不可达 `0`；`1.0×→2.5×` 出现 `1` 处需求台数跳变；推演前后情景文件与基准无变化 | 通过 |
| 4 | 混行 / 逆流冲突可见且非零 | 拥堵页签（`s02`）列出 `9` 处冲突（混行 `3` / 逆流 `6`），表格行可点击跳回画布定位（`12-congestion-locate-edge.png`）；`compute_crossings` 精确识别由 3A 单测覆盖 | 通过 |
| 5 | 离线前提证伪命中 4 类必答质询 | 签认台 `对抗式前提证伪（必答 · 5 条）`：搬迁投资假设尚未获正式批准 / 静态回收期超过参考门槛 / 仅用日均强度评估，缺少班次尖峰校核 / 搬运工时被固定装卸时间主导 / 成本口径不完整或存在人车混行 | 通过 |
| 6 | 数字一致性护栏与只读防篡改 | 3A 单测覆盖（`numeric_guard` 拦截错误数字并回退确定性模板；4 模块无写盘能力）；3B 未改动治理引擎 | 通过（沿用 3A 证据） |
| 7 | 必答门控 `pending → cleared → stale` 与签认附录导出 | `pending → cleared`：横幅 `待逐条回应必答项（0/5）` → 逐条签认 5 条 → `已签认放行`，导出按钮切换为「导出评审报告（含签认附录）」；导出 HTML 含签认人与理由，正文无「规则编码」列、`reviewId/reviewMode` 收纳进「工程视角：审查标识与绑定摘要」折叠块。**`stale` 浏览器补测（本轮）**：草稿发起审查 → 画布拖动未锁定工位 `role-cnc-01` 并保存 → 回治理页：横幅 `gate-banner bad`「布局已变更，旧签认已过期需复审 …」、主按钮「重新发起审查」、导出按钮「导出评审报告（未签认）」、历史行标记「已过期」；打开过期审查后 `3` 个签认按钮全部 `disabled`（title「仅当前有效审查可签认」）。截图 `17-governance-stale-banner.png`、`19-governance-stale-review-disabled-1..3.png` | 通过 |
| 8 | 全量回归 + 桌面实测证据 | 见 §1 与 §3；留档文件 `docs/evidence/stage3-verification.md` + `docs/evidence/stage3b-shots/` | 通过 |

## 3. 桌面端端到端实测（1440×900，headless Edge + CDP）

驱动方式：临时 Node 脚本（Node 22 内置 `fetch`/`WebSocket`，**不入库**）驱动 headless Edge（`--remote-debugging-port`），以真实鼠标事件点击 DOM；后端 `uvicorn web.api.main:app`（`127.0.0.1:8000`）+ Vite dev（`5173`），隔离环境变量 `LAYOUT_WORKSPACES_DIR` / `LAYOUT_DB_PATH` 指向临时目录。

### 3.1 阶段 3B 主体实测（16 步）

| 步 | 动作 | 关键实测值 | 截图 |
| :--- | :--- | :--- | :--- |
| 00 | 打开工作台、引导加载 | 默认情景 `s01_baseline`；导航标签已更新为「自动排布寻优」「治理审查与签认」 | `00-canvas-initial.png` |
| 01 | 寻优页签（只读情景） | 显示「当前情景没有求解视图」回退卡片，勾选「使用 s02 求解视图作为本次寻优约束」（`overrideChecked=true`） | `01-optimize-settings-1..3.png` |
| 02 | 提交寻优并轮询 | 任务 `已完成`；Top-1 `4,218.73 m / -27.76% / 42.10% / 98,995 元（省 4,210）/ 冲突 7（-3）/ 移动工位 3 / 目标 5,260.59`；候选 2 `4,466.94`、候选 3 `4,841.09`，三候选均「违约清零」 | `02-optimize-candidates-1..3.png` |
| 03 | 采纳 Top-1 | 弹窗预填 `s01_baseline-opt-1`；采纳回执「候选未批准 · 推演建议」，来源情景 `s01_baseline`；隔离工作区新增 `bm_mfg_wh_01` 草稿 | `03-adopt-dialog.png`、`04-adopted-1..3.png` |
| 04 | 在画布查看草稿 | 顶栏切换为「现状基线方案（…）（自动排布候选 1）」 | `05-canvas-adopted-draft.png` |
| 05 | 产量扫表（默认倍率） | `0.8×→1.5×`：`4,971 → 9,234 m`（`+85.76%`），年化 `82,564 → 154,807 元`，无台数跳变 | `06-sensitivity-volume-sweep.png` |
| 06 | 产量扫表（`1.0, 2.5`） | `6,189 → 15,324 m`（`+147.60%`），`1` 处需求台数跳变（表格高亮） | `07-sensitivity-step-change.png` |
| 07 | 主干道封路（`e-door`） | `6,189 → 7,389 m`（`+19.39%`），改道 `2` 条，手推车 `+0.33 h`、叉车 `0` | `08-sensitivity-edge-closure.png` |
| 08 | 设备减配（`-1` 台） | 评估 `2` 台设备：超限 `0`、逼近上限 `0` | `09-sensitivity-fleet-reduction.png` |
| 09 | 高峰拥堵（`s02`） | 尖峰系数 `1.25`（来源：概念性高峰尖峰系数（未批准假设））、无 `des_sim`、按净宽默认参考容量；最高饱和度 `59.4%`、`15` 段全绿、冲突 `9` 处 | `10-congestion-baseline-1..3.png` |
| 10 | 覆盖尖峰系数 `2.0` 重算 | 来源「本次请求显式覆盖」；最高饱和度 `95.0%`、逼近上限 `1` 段、余量充足 `14` 段 | `11-congestion-override-1..3.png` |
| 11 | 拥堵表行点击定位 | 跳回画布并高亮对应通道段 | `12-congestion-locate-edge.png` |
| 12 | 发起治理审查（`s02`） | `rev-20261225-2a55d2` / `rcpt-20261225-32e2687bc3e8`；模块：规则合规 `0`、对抗式前提证伪 `5`（必答）、异常诊断 `14`、知识拓展 `7`，合计 `26` 条；横幅 `待逐条回应必答项（0/5）` | `13-governance-review-created-1..3.png` |
| 13 | 逐条签认 5 条必答 | 三种处置动作轮换（计划整改 / 凭依据豁免 / 知悉并接受风险）；签认后 `5` 个签认框，横幅 `已签认放行`，导出按钮「导出评审报告（含签认附录）」 | `14-governance-ack-dialog.png`、`15-governance-cleared-1..3.png` |
| 14 | 刷新页面后读回 | 切回 `s02` 后横幅仍为 `已签认放行`、`5` 条签认保留、审查历史 `1` 行（验证按 `reviewId` 读回完整审查，未重复发起） | `16-governance-after-reload-1..3.png` |
| 15 | 导出附录核对（API） | HTML `19,889` 字符：含签认与签认人；正文无「规则编码」列；`reviewId` / `reviewMode` 仅出现在工程视角折叠块内 | — |

接口调用计数（`e2e-report.json` → `apiCalls`）：`POST /optimize` ×1、`GET /api/jobs/` ×3、`POST /api/jobs/…/adopt` ×1、`POST /sensitivity` ×4、`POST /congestion` ×2、`POST …/governance/review` ×1、`GET …/governance/reviews` ×11（含按 `reviewId` 读回）、`POST …/acknowledge` ×5。

控制台与网络：**无功能错误**；唯一噪声为 `favicon.ico` 404（开发服务器静态资源缺失，不影响功能）。

### 3.2 本轮收尾补丁补测（6 步 + `s02` 补测 2 步）

补丁驱动脚本：`%TEMP%\layout-3b-patch\drive-patch.mjs`（CDP 9334，6 步）、`drive-patch-s02.mjs`（CDP 9335，2 步）；报告 `patch-e2e-report.json` / `patch-s02-report.json`。

| 步 | 动作 | 关键实测值 | 截图 |
| :--- | :--- | :--- | :--- |
| P00 | 打开工作台 | 默认情景 `s01_baseline`；隔离工作区与数据库 | — |
| P01 | `s01` 寻优并采纳 Top-1 为未批准草稿 | Top-1 `4,218.73 m / -27.76% / 42.10% / 98,995 元（省 4,210）/ 冲突 7（-3）/ 移动工位 3 / 目标 5,260.59`；草稿 `s01_baseline-opt-1` | — |
| P02 | 草稿发起治理审查并复核**业务视角脱敏** | 业务视角泄漏扫描**为空**（禁用词：`rev-`、`rcpt-`、`conceptualRelocationCapex`、`candidate_not_approved`、`anchors.materialFlowSpecs`、`views/des_sim.json`、`假设键名`、`PREMISE_`、`hard_gate`、`role-`、`flow-`、`slot-`）；`panel-lead` 为「发起时间 `2026-12-25T15:00:44+08:00` · 审查标识与绑定回执见下方工程视角」；证据行出现「仿真视图：离散事件仿真视图」「视图状态：缺失」；切工程视角后 `reviewId` / `receiptId` 正常显示 | `18-governance-business-clean-1..3.png`、`18b-governance-engineering-raw.png` |
| P03 | 画布拖动未锁定工位并保存（触发布局哈希变更） | 拖动 `role-cnc-01`（屏幕点 `370.84, 386.99`，可拖工位 `4` 个）；状态「草稿 · 有未保存改动」→「草稿 · 已保存」 | — |
| P04 | 治理页验证 `stale` | 横幅 `gate-banner bad`「布局已变更，旧签认已过期需复审 绑定摘要与当前情景不一致；请重新发起治理审查后再逐条签认。」；主按钮「重新发起审查」；导出按钮「导出评审报告（未签认）」；历史行含「已过期」；打开过期审查后 `3/3` 签认按钮 `disabled`（title「仅当前有效审查可签认」），`panel-lead` 追加「当前展示的是历史审查，签认入口仅对有效审查开放」 | `17-governance-stale-banner.png`、`19-governance-stale-review-disabled-1..3.png` |
| P05 | `s02_improved` 起点页面寻优复核 `3,160.0` | 候选 1 `3,160.00 m 0.00% / 56.21% / 95,115 元 省 0 / 冲突 9 0 / 移动工位 0 / 目标 4,135.51`；候选 2 `3,480.00 m +10.13%`、候选 3 `4,390.81 m +38.95%` | `20-s02-optimize-3160-1..3.png` |
| S00 | 切换到 `s02_improved` | 情景按钮由「现状基线方案（跨墙绕行 + 净距违约）」切换为「精益重排改进方案（同区成组 + 净距达标）」 | — |
| S01 | 发起 `s02` 治理审查并复核业务视角脱敏 | 模块：规则合规 `0`、对抗式前提证伪 `5`（必答）、异常诊断 `14`、知识拓展 `7`；业务视角泄漏扫描**为空**（禁用词在 P02 基础上追加 `approved`、`materialFlowSpecs`、`des_sim.json`）；证据行含「搬迁投资假设金额：120,000 元」「审批状态：候选未批准」「静态回收期：14.83 年」「参考门槛：3 年」「仿真视图：离散事件仿真视图」，**无「假设键名」行**；工程视角 `hasReviewId` / `hasReceiptId` / `hasAssumptionKey` / `hasAuthorityEnum` / `hasAssumptionKeyRow` 全为 `true` | `21-s02-governance-business-clean-1..3.png`、`22-s02-governance-engineering-raw.png` |

`s02` 双基准 API 复核（隔离后端，`POST /api/cases/bm_mfg_wh_01/scenarios/s02_improved/optimize`，body `{}`，走情景自带 `views/solver_opt.json`）：连跑两次 Top-1 `tvdActualPr = 3160.0` 逐位一致，`aisleEffectivenessPrPct = 56.20648637649728`、`annualOpex = 95114.58333333333`，旋转均 `0°`、`isRelocated` 全 `false`、`deltaVsBaseline` 全 `0`，`kpiCounts` 硬约束 / 预警 / 不可达均 `0`；另有 `18` 条「静态排除」warnings（能力标签 / 槽位宽度 / 净距规则）。

## 4. 已知偏差、待拍板与未覆盖项

1. **已拍板关闭（不再待拍板）**
   - 只读接口 #27 `GET /api/governance/reviews/{review_id}` **保留**：全系统业务接口总数定案 **27 个**（含 `/api/health` 共 28 条路由）；设计文档已升 `v0.3` 并补登记（`docs/stage3-optimization-and-governance-design.md`，本轮工作区改动 `+6 / -5`）。保留原因：`save_governance_review` 为 `INSERT OR REPLACE` 且 `reviewId` 在输入未变时确定性相同，重复 POST 会覆盖并清空既有签认；列表接口只返回摘要，刷新后无法继续签认。
   - 验收标准 1 按 **双基准** 定案（见 §2 第 1 条），不改求解器。
   - 阶段 2 遗留 3 项（`pyproject.toml` 未补 `fastapi/uvicorn/pydantic/httpx`、`app.css` 与 `tokens.css` 硬编码色值未收敛、障碍层在工位层之下导致工位上方禁行区视觉被遮挡）与 `favicon.ico` 404（后者**已由本轮审计闭环 P2-04 消除**，见 §6；其余 3 项仍维持暂不处理）。
2. **已修复并通过并发回归测试：并发请求下偶发 HTTP 500（SQLite 连接跨线程）**
   现象（修复前）：两轮补丁驱动共出现 `8` 次 `500`（`patch-e2e-report.json` `6` 次 + `patch-s02-report.json` `2` 次，均为 `GET /api/cases/{case}/receipts` 与 `GET …/governance/reviews`），后端日志为 `sqlite3.ProgrammingError: SQLite objects created in a thread can only be used in that same thread`。根因：`web/api/deps.py` 的 `get_store` 是生成器依赖，`LayoutStore(settings.db_path)` 在 `run_in_threadpool(cm.__enter__)` 的工作线程创建、端点函数在另一线程使用、`finally: store.close()` 又在第三线程；而 `engine/storage/sqlite_store.py` 第 27 行 `sqlite3.connect(str(self.db_path))` 未传 `check_same_thread=False`（默认 `True`）。影响：治理页同时发起 `/receipts` 与 `/governance/reviews` 时可能瞬时失败，前端在下一次 effect 重跑时自愈。
   修复（1 行）：`engine/storage/sqlite_store.py:27` 改为 `sqlite3.connect(str(self.db_path), check_same_thread=False)`；每请求仍独占一个短生命周期 `LayoutStore`，后台求解线程仍各自打开连接，`journal_mode=WAL` 与 `busy_timeout=5000` 保持不变。
   回归证据：`tests/test_api.py` 新增 `test_concurrent_reads_never_return_500`（`ThreadPoolExecutor(max_workers=8)` 并发 32 次请求 `GET /api/cases/bm_mfg_wh_01/receipts` 与 `GET …/scenarios/s02_improved/governance/reviews`，断言 `0` 次 500、全部 200）；修复前该用例实测 `10/32` 次 500（可稳定复现），修复后 `1 passed`。另在真实 `uvicorn` 服务上以 8 并发复测 32 次请求：全部 `200`、`0` 次 500。
3. **已拍板关闭：`stale` 横幅文案保持不变** —— 实现文案「布局已变更，旧签认已过期需复审」与设计 v0.3 §6 一致（另有「输入已变更，历史签认已过期需复审」），按拍板不做改动。
4. **未覆盖项**：`anchors.materialFlowSpecs` →「主锚点物料流线清单」的映射本轮仅由前端单测覆盖（两轮浏览器审查均未命中 `PREMISE_MISSING_REVERSE_FLOW`，故未出现「检查范围」证据行）；`stale` 已由浏览器实测覆盖（此前仅后端测试）。
5. **未执行 Git 提交 / push**（按约定仅在用户明确要求时执行；本轮仍未执行）。当前工作区改动：已跟踪 `7` 个文件（`docs/stage3-optimization-and-governance-design.md`、`docs/evidence/stage3-verification.md`、`web/ui/src/pages/GovernancePage.tsx`、`web/ui/src/utils/labels.ts`、`web/ui/src/utils/stage3.test.ts`、`engine/storage/sqlite_store.py`、`tests/test_api.py`）+ 新增 `19` 个文件（`15` 张 PNG + `2` 份报告 JSON + 根目录 `start-layout.bat` / `stop-layout.bat`）。本地 `HEAD = c0a7bca`（阶段 3B）领先 `origin/main` `1` 个提交。

## 5. 复现方法

根目录提供 `start-layout.bat` / `stop-layout.bat`：前者启动后端 `8000` 与前端 `5173` 并等待后端就绪（端口已被占用时拒绝启动），后者按监听端口终止两者及其子进程；先设置 `LAYOUT_WORKSPACES_DIR` / `LAYOUT_DB_PATH` 可指向隔离目录。两个脚本保持纯 ASCII（避免 cmd 代码页解析问题）。

```powershell
# 后端（隔离工作区与数据库）
$env:PYTHONPATH='C:\AI\Layout'
$env:LAYOUT_WORKSPACES_DIR="$env:TEMP\layout-3b-e2e\workspaces"
$env:LAYOUT_DB_PATH="$env:TEMP\layout-3b-e2e\layout.db"
python -m uvicorn web.api.main:app --host 127.0.0.1 --port 8000

# 前端开发服务器
cd C:\AI\Layout\web\ui; npx vite --host 127.0.0.1 --port 5173 --strictPort

# 回归
python -m pytest -q
python -m ruff check engine web scripts tests
cd web/ui; npm test -- --run; npm run build
```

回归口径说明：`pyproject.toml` 的 `addopts = "-ra -q"` 已含 `-q`，叠加命令行 `-q` 后等效 `-qq`，原始输出只有进度点阵（`107` 个点、`100%`）与 `exit 0`；需汇总行时用默认 `addopts` 运行（`python -m pytest` → `107 passed in 29.05s`）。

端到端驱动脚本为本轮临时产物（主体 `%TEMP%\layout-3b-e2e\drive.mjs`、补丁 `%TEMP%\layout-3b-patch\drive-patch.mjs` 与 `drive-patch-s02.mjs`，均未入库）；如需长期回归，建议后续将其纳入 `scripts/` 并改为 Playwright。

## 6. 第三方审计闭环修复记录（2 项 P1 + 4 项 P2，仅改 `web/ui/`）

- 记录时间：2026-12-25（本地，UTC+8）
- 审计结论：阶段 0–3 后端内核、27 个 REST 接口、并发稳定性（48/48，0 次 500）与冻结基准全部「通过」；检出 **2 项 P1 + 4 项 P2 前端问题**，本轮一次性清零
- 范围：仅 `web/ui/`（另加本留档与 `docs/evidence/stage3b-shots/` 证据）；后端、`engine/`、`profiles/`、`cases/`、`docs/pdf/`、`data/raw/`、冻结 `calculation_receipt.schema.json` 与项目 `output/` **零改动**（实测使用隔离 `LAYOUT_WORKSPACES_DIR` / `LAYOUT_DB_PATH` → `%TEMP%\layout-audit`）
- 浏览器复测：`docs/evidence/stage3b-shots/audit-e2e-report.json`（**8 步全部 `ok=true`**）+ 8 张 `audit-*.png`；驱动脚本 `%TEMP%\layout-audit\drive-audit.mjs`（临时产物，不入库），headless Edge + CDP，`1440×900 @1x`

### 6.1 六项修复与浏览器实测对照

| 编号 | 缺陷 | 修复（文件） | 浏览器 1440×900 实测 | 结论 |
| :--- | :--- | :--- | :--- | :--- |
| P1-01 | 采纳候选后画布误标「当前情景为对比基线」 | `pages/OptimizePage.tsx`（`handleAdopt` 在 `await selectScenario()` 后 `await refreshComparison()`）；`components/KpiOverlay.tsx` + `utils/labels.ts` 新增纯函数 `kpiDistanceSub`（判定顺序：previewNote → `baselineScenarioId === scenarioId` → `较基线 ±X%` → `对比结果更新中`，绝不回退基线文案） | 采纳 Top-1（草稿 `s01_baseline-opt-1`）→ 点「在画布查看」→ 画布第 1 张 KPI 副文案立即为 **「较基线 -27.76%」**（同屏其余卡：「直线参考 1,776 m/日」「叉车 3.24 · 手推车 1.20 · 年化成本 98,995 元」「硬约束 0 条 · 预警 0 条 · 断路 0 条」），未出现基线文案 | 通过 |
| P1-02 | 寻优 / 高峰拥堵默认业务视角裸露技术标识 | `utils/labels.ts` 新增 `businessWarningText` / `warningsSummaryText` / `TECH_WARNING_TOKENS`（15 个审计关键词）；`pages/OptimizePage.tsx`：`job.warnings` 收进 `<details className="tech-fold" open={isEngineering}>` + 中文摘要，候选卡片与产量扫表 / 封路 / 减配 / 拥堵各结果组件按视角分流 `payload.warnings` 与 `assumptions.unapprovedNote` | 寻优：折叠摘要「已自动排除 18 项不满足尺寸、能力或安全净距要求的槽位组合（查看明细）」，**折叠与展开两态**下审计面（`.tech-fold` / `.evidence-list` / `.tri-part`）对 15 个关键词命中 **0**；拥堵业务视角审计面 **0** 且**整页 0**，待确认行「基于未批准假设：尖峰系数 1.25 取自概念性高峰尖峰系数（审批状态：候选未批准），待实测班次到发曲线确认。」、容量口径「按净宽默认参考（当前情景没有高峰仿真视图，按净宽默认参考容量推演）」；切工程视角原文命中 `assumptions.json` / `conceptualPeakFactor` / `authorityStatus` / `views/des_sim.json` / `des_sim.json` / `case.yaml` / `periodWorkHours`，切回业务视角复扫仍为 0；敏感性（产量扫表）业务视角审计面 0、整页 0 | 通过（残留见 §6.3） |
| P2-01 / P2-02 | 保存按钮、`Ctrl+S` 与异步增删元素状态门控不一致 | 新增 `utils/saveGuard.ts`（`canSaveState`）；`store/useWorkbench.ts` 新增 `mutating`、导出 `canSave(state)`、模块级 `persistLayout`（内部自动保存不再走带守卫的 `save()`），`addStation` / `addFlow` / `deleteRole` / `deleteFlow` / `cloneScenario` 全程 `mutating` try/finally；`App.tsx` 的 `Ctrl+S` 与 `TopBar.tsx` 保存按钮共用同一守卫 | 只读基准 `s01_baseline` 按 `Ctrl+S`：保存按钮 `disabled`、title「基准方案为只读，请先点击“克隆为草稿”后再保存」，`PUT /views/layout_2d` **0 次**、失败请求 0；草稿删除 `role-cnc-01` 并在确认后同步派发 `Ctrl+S`：删除窗口内保存按钮 `disabled`、title「元素增删进行中，请稍候再保存」，工位节点已从画布移除（`roleGone=true`），`PUT /views/layout_2d` **0 次**、失败请求 0；对照：拖动工位 → 「草稿 · 有未保存改动」→ `Ctrl+S` → 恰好 **1 次** PUT、0 失败，状态回到「草稿 · 已保存」 | 通过 |
| P2-03 | 工程视角仿真视图文件名笔误 `des.json` | `pages/GovernancePage.tsx` 第 31 行改为 `离散事件仿真视图 des_sim.json` | 草稿发起治理审查 → 工程视角出现「仿真视图：views/des_sim.json」，全文 `des.json` 笔误 **0 命中** | 通过 |
| P2-04 | `favicon.ico` 404 控制台噪声 | `web/ui/index.html` 新增内联 SVG data URI `<link rel="icon" type="image/svg+xml" href="data:image/svg+xml,…">`（色值 `%23` 转义，仅位于 `index.html`，不进入 `.ts/.tsx`） | 页面 `link[rel~="icon"]` 生效；全程 favicon 请求 **0 次**、控制台 error **0 条**、失败请求 **0 条** | 通过 |

### 6.2 测试与全量回归（本轮实跑）

| 项 | 命令 | 结果 |
| :--- | :--- | :--- |
| 前端单测 | `cd web/ui; npm test -- --run` | **2 files / 30 tests passed**（`stage3.test.ts` 18 例：新增「KPI 基线副文案判定」「业务视角脱敏」「保存前置守卫」3 组；`coords.test.ts` 12 例） |
| 前端构建 | `npm run build`（`tsc --noEmit && vite build`） | **零错误**，`2352 modules transformed`、`built in 4.46s`；仅既有 chunk `> 500 kB` 提示 |
| 静态扫描 | 扫描 `web/ui/src/` | `window.alert/confirm/prompt` **0 处**；`.ts/.tsx` 硬编码 `#hex` **0 处**（内联 SVG favicon 仅在 `index.html`） |
| 后端回归 | `python -m pytest`（默认 `addopts`） | **107 passed in 21.33s**（exit 0） |
| 后端静态 | `python -m ruff check engine web scripts tests` | **All checks passed!**（exit 0） |

### 6.3 残留观察与待拍板

- **寻优页「候选槽位」配置表仍直出 `slot-*` 编号**（`components/SolverSettingsForm.tsx` 槽位编号列，如 `slot-e-n2`）。该表属审计 6 项范围外的既有工程配置面：槽位编号是净距规则引用的可编辑主键，业务视角若要一并脱敏需单独拍板（会影响规则编辑与回指）。本轮按「仅清零审计 6 项、改动最小」未改动；审计点名的 warnings / 待确认说明在寻优、拥堵、敏感性三页均为 **0 泄漏**，拥堵与敏感性两页为**整页 0 泄漏**。
- 本轮**未执行 `git commit` / `git push`**（按约定仅在用户明确要求时执行）；当前 `HEAD = a793cdd`，领先 `origin/main` 2 个提交。

### 6.4 本轮改动清单（未提交）

已跟踪文件（9 个，均在 `web/ui/`，合计 `+488 / -60`）：`web/ui/index.html`、`web/ui/src/App.tsx`、`web/ui/src/components/KpiOverlay.tsx`、`web/ui/src/components/TopBar.tsx`、`web/ui/src/pages/GovernancePage.tsx`、`web/ui/src/pages/OptimizePage.tsx`、`web/ui/src/store/useWorkbench.ts`、`web/ui/src/utils/labels.ts`、`web/ui/src/utils/stage3.test.ts`。

新增文件：`web/ui/src/utils/saveGuard.ts`；证据 `docs/evidence/stage3b-shots/audit-01-adopt-canvas-kpi.png`、`audit-02-congestion-business-1..3.png`、`audit-02b-congestion-engineering.png`、`audit-03-sensitivity-business.png`、`audit-04-governance-engineering-des-sim.png`、`audit-05-readonly-ctrl-s.png`、`audit-06-after-delete.png`、`audit-e2e-report.json`。
