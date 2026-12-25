# 阶段 3B 验证留档：前端工作台升级与桌面端端到端收口

- 留档时间：2026-12-25（本地，UTC+8）
- 留档范围：阶段 3B —— `OptimizePage` 三页签（自动排布寻优 / 敏感性压测 / 高峰拥堵与交叉冲突）、`GovernancePage` 四模块独立审查与逐条签认台、导出按钮接入签认状态、业务/工程双视角脱敏、`1440×900` 桌面端全流程实测
- 截图与报告：`docs/evidence/stage3b-shots/`（33 张 PNG + `e2e-report.json`）
- 前置留档：[stage3a-verification.md](stage3a-verification.md)（阶段 3A 引擎与后端）

## 1. 结论摘要

| 项目 | 结果 |
| :--- | :--- |
| 后端全量回归 | `pytest` **106 passed**；`ruff check engine web scripts tests` **All checks passed** |
| 前端单测 | `npm test` **2 files / 20 tests passed**（新增 `src/utils/stage3.test.ts` 8 例） |
| 前端构建 | `npm run build`（`tsc --noEmit && vite build`）**零错误** |
| 静态核查 | 组件与页面 **零原生弹窗**（无 `alert/confirm/prompt`）、**零硬编码 `#hex`** |
| 桌面端端到端 | 16 步全流程 **全部通过**（`e2e-report.json` 中 `ok=true`） |
| 冻结约束 | `profiles/`、`cases/`、`docs/pdf/`、`data/raw/` **零改动**（`git status` 干净）；项目 `output/` 未被本次实测写入（改用隔离 `LAYOUT_WORKSPACES_DIR` / `LAYOUT_DB_PATH`） |
| 验收标准 | 8 条中 **7 条通过**、**1 条待拍板**（标准 1 中 `s02` 起点 `TVD_actual(PR) = 3,160.0` 仍不可达，见 §4） |

## 2. 阶段 3 必过验收标准（设计 §7.1，8 条）对照

| # | 标准要点 | 3B 实测 / 证据 | 结论 |
| :--- | :--- | :--- | :--- |
| 1 | CP-SAT 一键寻优：0 违约、0 断路、距离更短；`s01` 起点 `TVD_actual(PR) ≤ 4,218.73` 且两次逐位一致 | 页面实测 Top-1：`4,218.73 m`（`-27.76%`）、`违约清零`、冲突 `7`（`-3`）、加权目标 `5,260.59`；两次独立运行数值逐位一致（截图 `02-optimize-candidates-*.png`）。`s02` 起点 `3,160.0` 未复现（3A 留档 §7.1 已记录实测最优 `4,218.7259`） | **部分通过**（`s01` 达标且可复现；`s02` 黄金值待拍板） |
| 2 | 采纳标为未批准草稿、不覆盖现状；采纳仅写 `output/workspaces/`，基准 9 份 JSON 零变动 | 采纳 `候选 1` → 草稿 `s01_baseline-opt-1`（`isReadOnly=false`、`authorityStatus=candidate_not_approved`），仅出现在隔离工作区；基准 3 情景仍 `isReadOnly=true`；`cases/` 无改动 | 通过 |
| 3 | 封 `e-door` 不影响叉车、暴露手推车绕行；产量放大露出台数跳变；无写盘副作用 | 封路：总距离 `6,189 → 7,389 m`（`+19.39%`）、改道绕行 `2` 条、手推车工时 `+0.33 h`、叉车 `0`、新增不可达 `0`；`1.0×→2.5×` 出现 `1` 处需求台数跳变；推演前后情景文件与基准无变化 | 通过 |
| 4 | 混行 / 逆流冲突可见且非零 | 拥堵页签（`s02`）列出 `9` 处冲突（混行 `3` / 逆流 `6`），表格行可点击跳回画布定位（`12-congestion-locate-edge.png`）；`compute_crossings` 精确识别由 3A 单测覆盖 | 通过 |
| 5 | 离线前提证伪命中 4 类必答质询 | 签认台 `对抗式前提证伪（必答 · 5 条）`：搬迁投资假设尚未获正式批准 / 静态回收期超过参考门槛 / 仅用日均强度评估，缺少班次尖峰校核 / 搬运工时被固定装卸时间主导 / 成本口径不完整或存在人车混行 | 通过 |
| 6 | 数字一致性护栏与只读防篡改 | 3A 单测覆盖（`numeric_guard` 拦截错误数字并回退确定性模板；4 模块无写盘能力）；3B 未改动治理引擎 | 通过（沿用 3A 证据） |
| 7 | 必答门控 `pending → cleared → stale` 与签认附录导出 | 页面实测横幅 `待逐条回应必答项（0/5）` → 逐条签认 5 条 → `已签认放行`；导出按钮文案随之切换为「导出评审报告（含签认附录）」；导出 HTML 含签认人与理由，正文无「规则编码」列、`reviewId/reviewMode` 收纳进「工程视角：审查标识与绑定摘要」折叠块。`stale` 迁移由后端测试覆盖（布局变更后 `isStale/gateStatus=stale`），**未在浏览器内单独复现** | 通过（`stale` 仅后端测试覆盖） |
| 8 | 全量回归 + 桌面实测证据 | 见 §1 与 §3；留档文件 `docs/evidence/stage3-verification.md` + `docs/evidence/stage3b-shots/` | 通过 |

## 3. 桌面端端到端实测（1440×900，headless Edge + CDP，16 步）

驱动方式：临时 Node 脚本（Node 22 内置 `fetch`/`WebSocket`，**不入库**）驱动 headless Edge（`--remote-debugging-port`），以真实鼠标事件点击 DOM；后端 `uvicorn web.api.main:app`（`127.0.0.1:8000`）+ Vite dev（`5173`），隔离环境变量 `LAYOUT_WORKSPACES_DIR` / `LAYOUT_DB_PATH` 指向临时目录。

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

## 4. 已知偏差、待拍板与未覆盖项

1. **新增只读接口 #27 `GET /api/governance/reviews/{review_id}`（对「仅对接 3A 十接口」的有意偏离，需拍板是否保留）**
   原因：`save_governance_review` 为 `INSERT OR REPLACE`，且 `reviewId` 在输入未变时确定性相同，重复 POST 会**覆盖并清空既有签认**；而列表接口只返回摘要（无 findings），刷新后无法继续签认。故前端策略为：存在未过期审查时按 `reviewId` 读回完整审查继续签认，仅在无有效审查时才发起新审查。该接口已实现并有测试（未知 ID 404、签认后重读 `cleared`、布局变更后重读 `stale`）。业务接口数由 26 增至 **27**（含 `/api/health` 共 28 条路由），`web/api/main.py` 描述已同步。
2. **验收标准 1 的 `s02` 起点黄金值 `TVD_actual(PR) = 3,160.0 m/日` 仍未复现**（3A 实测在只移动 placements 前提下最优 `4,218.7259`），口径待用户拍板；本轮未改动求解器。
3. **`stale`（布局变更使旧签认作废）仅由后端测试覆盖**，浏览器内未单独复现（需在画布拖动工位并保存后再回治理页）。
4. **阶段 2 遗留项本轮未处理**：`pyproject.toml` 未补 `fastapi/uvicorn/pydantic/httpx`、`app.css` 与 `tokens.css` 硬编码色值未收敛（本轮新增样式仅引用语义令牌）、`docs/README.md` 接口数已同步为 27、障碍层在工位层之下导致工位上方禁行区视觉被遮挡。
5. **未执行 Git 提交 / push**（按约定仅在用户明确要求时执行）。当前工作区改动：后端 3 文件、前端 12 文件（含 4 个新增）、`docs/evidence/stage3b-shots/`。

## 5. 复现方法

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
cd web/ui; npm test; npm run build
```

端到端驱动脚本为本轮临时产物（位于 `%TEMP%\layout-3b-e2e\drive.mjs`，未入库）；如需长期回归，建议后续将其纳入 `scripts/` 并改为 Playwright。
