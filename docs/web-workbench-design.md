# Web 工作台架构、FastAPI 接口契约与交互设计（阶段 2）

- 文档版本：`v0.1`
- 更新日期：`2026-12-25`
- 交互原型：[layout-workbench-prototype.html](../assets/layout-workbench-prototype.html)（基于 `bm_mfg_wh_01` 真实阶段 1 计算数据生成的离线单文件高保真原型）
- 上游依据：[data-contract-and-views.md](data-contract-and-views.md)、[metrics-and-routing-spec.md](metrics-and-routing-spec.md)、[benchmark-mfg-wh-01-spec.md](benchmark-mfg-wh-01-spec.md)、[stage1-verification.md](evidence/stage1-verification.md)
- 界面参考：`C:\AI\VSMTool\docs\ui-modernization-plan.md`

---

## 1. 阶段 2 定位、范围边界与本机环境核验

阶段 2 的目标是把阶段 1 已收口验收的确定性无头计算引擎（`engine/`，`pytest` 53/53 通过、`ruff` 0 错误）封装为本地 FastAPI 服务（`web/api/`），并搭建对齐 `VSMTool` 浅色工程工具风格的 React/TypeScript 交互式二维工作台（`web/ui/`），开箱即可加载、查看、拖拽试算、克隆编辑与对比基准算例 `bm_mfg_wh_01`。

### 1.1 范围边界

下表划分阶段 2 的交付内容与后续阶段预留边界，避免开发期范围蔓延。

| 能力域 | 阶段 2 实施范围 | 阶段 3 / 4 预留（阶段 2 不实现） |
| :--- | :--- | :--- |
| **后端服务（`web/api/`）** | 16 个 REST 接口（含草稿工位/流线删除）、契约写前校验、只读基准保护、草稿工作区隔离（`output/workspaces/`）、SQLite 回执查询、HTML 报告导出 | 异步求解任务队列、外部 `CDM_UNS` 同步连接器、多用户鉴权 |
| **2D 交互画布（`web/ui/`）** | 7 层矢量 SVG 画布、悬浮元素库（新增工位/障碍/走廊/流线）、画布上下文右键菜单（工位/走廊/流线/空白画布）、平移/缩放、工位拖拽与 90° 旋转、防抖实时重算、直线/实际路径切换、通道负荷与热力叠加、净距违约与重叠红框标注、两点测距标尺 | 500+ 工位规模的 Canvas 2D 渲染后端热替换、CAD/DXF 底图自动矢量化 |
| **工作台交互框架** | 56px 左栏导航、48px 顶栏、4 张悬浮 KPI 卡、诊断抽屉、悬浮元素库面板、上下文右键菜单、320px 分页签属性栏、底部联动抽屉、业务/工程双视角切换、快捷键体系、Toast 与非原生弹窗 | 深色主题配色切换、多人评审批注协同 |
| **多方案与报表** | 排名资格标识（`isEligibleForRanking`）、OPEX 完整性置空提示、回收期静态测算提示、差异热力图、导出自包含 HTML 报告与 JSON 回执 | 敏感性批量扫表、参数自动寻优求解（QAP/SA）执行器 |
| **合规审查与 AI 治理** | 基于确定性回执的硬约束违约与不可达断路三段式清单（`什么时候触发 → 系统会做什么 → 现场怎么处理`） | 对抗式前提证伪代理、知识拓展模块、豁免签认审批流 |
| **3D 扩展边界** | 仅在工程视角展示 `blender_3d.json` 哈希状态，确认修改视图不影响 2D 寻路与距离 | 无头 Blender 场景渲染与垂直净空干涉检出 |

### 1.2 本机环境核验（已实测）

- Python 解释器：`C:\Users\吴一帆\AppData\Local\Programs\Python\Python312\python.exe`（已安装 `fastapi`、`uvicorn`、`pydantic`、`httpx`、`jsonschema`、`referencing`、`PyYAML`、`pytest`、`ruff`）。
- Node / npm：`node v26.14.0`、`npm 11.21.3`（本机已可用；前端首次安装 npm 包时需联网权限）。
- 阶段 1 复用底座：`engine/contracts.py`、`engine/parsers/case_loader.py`、`engine/solvers/{geometry,routing,metrics,evaluator}.py`、`engine/storage/sqlite_store.py`、`engine/exporters/report_exporter.py`。

---

## 2. 总体架构与读写隔离安全边界

下图展示阶段 2 的前后端调用链与磁盘读写边界：所有计算仅在后端确定性引擎发生，原始基准算例全程只读，用户编辑与克隆统一落入 `output/workspaces/`。

```mermaid
flowchart LR
    UI["web/ui (React + TS + Radix + SVG Canvas)"] -->|"REST JSON / 150ms 防抖预览"| API["web/api (FastAPI + Pydantic)"]
    API --> ENG["engine (契约校验 / 寻路 / 指标 / 评估 / 导出)"]
    ENG -->|"只读"| BM["cases/benchmarks/ 与 cases/examples/"]
    ENG -->|"读写（仅草稿副本）"| WS["output/workspaces/"]
    ENG -->|"读写（回执与对比索引）"| DB["output/layout.db"]
```

### 2.1 四条硬性隔离约束

1. **基准目录只读保护**：运行时严禁写入 `cases/benchmarks/**`、`data/raw/**` 与 `docs/pdf/**`。对标记为只读的基准情景直接发起 `PUT` 保存时，后端固定返回 HTTP `403` 与错误码 `FORBIDDEN_READONLY_BENCHMARK`。任何修改必须先克隆到 `output/workspaces/<case_id>/scenarios/<scenario_id>/`。
2. **草稿身份与时间隔离**：凡写入 `output/workspaces/` 的克隆或新建情景，后端强制覆写 `scenario.yaml` 中的 `authorityStatus: "candidate_not_approved"` 与 `temporalGroup: "projected_suggestion"`，并记录 `parentScenarioId`，禁止草稿冒充已批准生产基线。
3. **契约写前门禁与新增元素分离边界**：所有写入 `views/layout_2d.json` 或 `views/heatmap_viz.json` 的请求，落盘前必须通过 `engine.contracts.validate_view()`（含主锚点 `targetRef` 存在性与版本匹配、权威属性禁漏与顶层白名单检查）。草稿态**新增元素**严格遵循主锚点/外挂视图分离：
   - 新增障碍物（`obstacles[]`）、通道节点/走廊（`aisleGraph`）或摆放已有主锚点工位，仅修改工作区 `views/layout_2d.json`（走 `PUT .../views/layout_2d`）；
   - 新建全新工位或搬运流线时，向工作区副本 `output/workspaces/<case_id>/anchors.json` 追加标记为 `candidate_not_approved` + `projected_suggestion` 的记录（及 `layout_2d.json` 中的对应放置记录），写入前同时通过 `validate_anchors()` 与 `validate_view()` 双校验，基准目录 `cases/benchmarks/**` 全程只读不受影响。
   - 任一校验未通过均返回 HTTP `422`，附带结构化 `issues` 列表，磁盘文件保持原样。
4. **单源确定性计算**：所有业务指标（`TVD_euclid`、`TVD_actual`、通道效率、`CompareRank`、设备工时、理论台数、年化运行成本、简单回收期、`edgeLoads`、`heatmapSummary`、`violations`、`unreachableFlows`）一律取自后端确定性引擎返回；前端禁止自行估算、重算或兜底填补业务指标。

---

## 3. FastAPI 后端模块划分与 REST API 契约（`web/api/`）

### 3.1 目录职责

```text
web/api/
├── __init__.py
├── main.py              # FastAPI 应用装配、CORS、统一异常处理器、健康检查路由
├── deps.py              # 路径解析（基准只读目录 + output/workspaces）、SQLite 会话、ID 合法性校验
├── schemas.py           # Pydantic v2 请求/响应模型与统一错误信封
└── routers/
    ├── cases.py         # 案例列表、案例详情、契约校验、回执查询、HTML 导出
    ├── scenarios.py     # 情景读取、无副作用草稿试算、克隆为草稿、layout_2d/heatmap_viz 保存
    └── compare.py       # 多方案横向对比
```

### 3.2 安全、CORS 与错误信封约定

- **路径参数校验**：`case_id`、`scenario_id`、`newScenarioId` 均须匹配正则 `^[a-zA-Z0-9_-]+$`（最长 64 字符），拒绝 `..`、`/`、`\` 与盘符，防止路径穿越。
- **CORS**：本地开发模式默认放行 `http://localhost:5173` 与 `http://127.0.0.1:5173`（支持通过环境变量 `LAYOUT_CORS_ORIGINS` 覆写）。
- **案例目录查找优先级**：同一 `case_id` 下，基准与示例目录（`cases/benchmarks/`、`cases/examples/`）提供只读原始情景；`output/workspaces/<case_id>/` 提供可写草稿情景。读取时以 `anchors.json`、`assumptions.json` 与 `case.yaml` 一致为前提合并展示情景列表，并逐个情景显式返回 `isReadOnly: boolean`。
- **统一错误响应信封**：
  ```json
  {
    "errorCode": "CONTRACT_VIOLATION",
    "message": "视图契约校验未通过，未写入磁盘。",
    "issues": [
      { "code": "AUTHORITY_LEAK_TO_VIEW", "path": "placements/0/ratedSpeedMps", "message": "..." }
    ]
  }
  ```
  常用状态码：`400`（非法参数/ID）、`403`（`FORBIDDEN_READONLY_BENCHMARK`）、`404`（案例/情景/回执不存在）、`409`（克隆目标 `newScenarioId` 已存在）、`422`（`CONTRACT_VIOLATION`）。

### 3.3 REST API 契约表（16 个接口）

下表列出阶段 2 全部后端接口的输入输出约定；所有数值字段均直接复用阶段 1 `engine` 输出键名，避免中间层二次翻译引入口径偏差。

| # | 方法与路径 | 用途 | 关键请求参数 / 请求体 | 响应契约要点 |
| :---: | :--- | :--- | :--- | :--- |
| 1 | `GET /api/health` | 服务健康检查 | 无 | `{ status: "ok", engineVersion, caseCount }` |
| 2 | `GET /api/cases` | 列出可用案例 | 无 | 案例摘要数组：`caseId`、`caseName`、`source`（`benchmark`/`example`/`workspace`）、`scenarioCount`、`isReadOnly` |
| 3 | `GET /api/cases/{case_id}` | 获取案例详情、主锚点与情景清单 | 路径 `case_id` | `caseMeta`、`anchors`、`assumptions`、`scenarios[]`（含 `scenarioId`、`scenarioName`、`scenarioType`、`authorityStatus`、`temporalGroup`、`isReadOnly`、`parentScenarioId`） |
| 4 | `POST /api/cases/{case_id}/validate` | 对指定案例执行全量契约与隔离校验 | 路径 `case_id` | `{ valid: boolean, issueCount: number, issues: ContractIssue[] }` |
| 5 | `GET /api/cases/{case_id}/scenarios/{scenario_id}` | 读取情景元数据、视图文件与完整评估结果 | 可选查询 `subjectiveMode`（`normalized`/`legacy_unnormalized`） | `scenarioMeta`、`isReadOnly`、`views`（各存在视图的 JSON）、`evaluation`（`receipt`、`flows`、`edgeLoads`、`heatmapSummary`、`warnings`） |
| 6 | `POST /api/cases/{case_id}/scenarios/{scenario_id}/evaluate` | **无副作用**草稿试算（拖拽防抖预览核心接口） | `{ layout2dDraft?, subjectiveMode?, changedRoleIds? }` | `isDraftPreview: true`、`receipt`、`flows`、`edgeLoads`、`heatmapSummary`、`warnings`；**不写磁盘、不写 SQLite** |
| 7 | `POST /api/cases/{case_id}/scenarios/{scenario_id}/clone` | 将只读基准或既有情景克隆为可写草稿 | `{ newScenarioId, scenarioName, description? }` | 如 `output/workspaces/{case_id}/` 尚无案例底座则先复制 `case.yaml`/`anchors.json`/`assumptions.json`，再写入新情景并强制标记 `candidate_not_approved` + `projected_suggestion`；返回 `201` 与新情景摘要 |
| 8 | `PUT /api/cases/{case_id}/scenarios/{scenario_id}/views/layout_2d` | 校验并保存草稿 2D 布局，重算并写回执 | 完整 `layout_2d` JSON 对象 | 只读情景返回 `403`；契约失败返回 `422`；成功后落盘 `output/workspaces/`、调用评估、写入 `output/layout.db`，返回最新 `evaluation` 与 `inputHashes` |
| 9 | `PUT /api/cases/{case_id}/scenarios/{scenario_id}/views/heatmap_viz` | 校验并保存热力图可视化外挂视图 | 完整 `heatmap_viz` JSON 对象 | 只读情景返回 `403`；契约失败返回 `422`；成功后落盘并返回更新后的 `inputHashes`（`anchorSha256` 与 `layout2dViewSha256` 不变） |
| 10 | `POST /api/cases/{case_id}/compare` | 执行多方案横向对比 | `{ scenarioIds?: string[], subjectiveMode?, persistReport?: boolean }` | 直接透传 `evaluator.compare()`：`rankingRule`、`baselineScenarioId`、`capexAssumption`、`scenarios[]`（含 `isEligibleForRanking`、`compareRankPrPct`、`paybackYears`、`kpiCounts`、`deltaVsBaseline`、`edgeLoads`、`heatmapSummary` 含 `deltaTotalIntensity`） |
| 11 | `GET /api/cases/{case_id}/receipts` 与 `GET /api/receipts/{receipt_id}` | 查询 SQLite 已保存计算回执列表或单条回执 | 可选查询 `scenarioId` | 摘要数组（`receipt_id`、`scenario_id`、`computed_at`、`anchor_sha256`、`layout_sha256`）或完整回执 JSON |
| 12 | `GET /api/cases/{case_id}/export/html` | 导出多方案自包含浅色 HTML 对比报告 | 可选查询 `scenarioIds`（逗号分隔）、`subjectiveMode` | `text/html; charset=utf-8`，直接调用 `report_exporter.render_html()` 生成，带 `Content-Disposition: attachment` |
| 13 | `POST /api/cases/{case_id}/scenarios/{scenario_id}/elements/station` | 在草稿中放置已有工位或新建草稿工位 | 已有 `roleId` 或新工位属性（`displayName`、`spaceClass`）+ `posX/posY/rotationDeg/footprintPolygon/ioPorts` | 只读基准返回 `403`；新建主锚点强制 `candidate_not_approved` + `projected_suggestion`，落盘前同时过 `validate_anchors()` 与 `validate_view()`；返回更新后的 `anchors`、`layout_2d` 与 `evaluation` |
| 14 | `POST /api/cases/{case_id}/scenarios/{scenario_id}/elements/flow` | 在草稿中新建搬运流线 | 新 `MaterialFlowSpec` 草稿字段（名称、起止工位、搬运设备、强度/车次、流线类别） | 只读基准返回 `403`；写入工作区 `anchors.json` 前过 `validate_anchors()` 并重算评估；返回更新后的 `anchors` 与 `evaluation` |
| 15 | `DELETE /api/cases/{case_id}/scenarios/{scenario_id}/elements/station/{role_id}` | 从草稿移除未锁定工位 | 路径 `role_id` | 只读基准返回 `403`；锁定工位返回 `409 ELEMENT_LOCKED`；无引用草稿锚点同步清理工作区 `anchors.json`，有引用则保留锚点并使关联流线转断路；写前过 `validate_anchors()` + `validate_view()` 双校验并入库回执 |
| 16 | `DELETE /api/cases/{case_id}/scenarios/{scenario_id}/elements/flow/{flow_id}` | 从草稿移除搬运流线 | 路径 `flow_id` | 只读基准返回 `403`；清理工作区 `anchors.json` 指定流线及引用该流线的规范关系（`removedRelationIds`），写前过 `validate_anchors()` 并重算入库回执 |

<details>
<summary>查看技术细节（`POST .../evaluate` 请求与响应报文样例）</summary>

```json
// Request
{
  "layout2dDraft": { "...": "符合 views/layout_2d.schema.json 的完整草稿对象" },
  "subjectiveMode": "normalized",
  "changedRoleIds": ["role-cnc-02"]
}

// Response (200 OK，字段名与阶段 1 engine 输出严格一致)
{
  "isDraftPreview": true,
  "receipt": {
    "receiptId": "rcpt-preview-...",
    "caseId": "bm_mfg_wh_01",
    "scenarioId": "s02_improved",
    "engineVersion": "0.1.0",
    "inputHashes": {
      "anchorSha256": "...",
      "assumptionsSha256": "...",
      "layout2dViewSha256": "...",
      "heatmapViewSha256": "...",
      "solverViewSha256": null,
      "desViewSha256": null,
      "blender3dViewSha256": null
    },
    "metrics": {
      "tvdEuclidPr": 1776.125,
      "tvdActualPr": 3160.0,
      "aisleEffectivenessPrPct": 56.21,
      "handlingHoursByEquipment": { "eqp-forklift-2t": 3.135417, "eqp-cart-manual": 1.115278 },
      "requiredFleetByEquipment": { "eqp-forklift-2t": 1, "eqp-cart-manual": 1 },
      "annualOpex": 95114.58
    },
    "unreachableFlows": [],
    "violations": []
  },
  "flows": [
    {
      "flowId": "flow-pr-03",
      "reachable": true,
      "euclidDistanceM": 16.0,
      "actualDistanceM": 50.0,
      "nodePath": ["n-w-m", "n-m-n1", "n-m-n2", "n-e-m", "n-wash-acc"],
      "edgePath": ["..."]
    }
  ],
  "edgeLoads": [
    {
      "edgeId": "e-door",
      "widthM": 1.8,
      "totalTrips": 59.0,
      "tripsByTransportMode": { "manual_cart": 59.0 },
      "flowIds": ["flow-pr-06", "flow-pr-08", "..."]
    }
  ],
  "heatmapSummary": [
    {
      "roleId": "role-cnc-01",
      "roleName": "粗加工单元",
      "outboundIntensity": 60.0,
      "inboundIntensity": 50.0,
      "totalIntensity": 110.0,
      "byCategory": { "PR": 110.0, "FT": 0.0, "SU": 0.0 }
    }
  ],
  "warnings": []
}
```

</details>

### 3.4 拖拽实时重算与防抖策略

- 指针拖拽期间，前端仅在本地 SVG 状态中更新被拖工位坐标与相连端口指示（保持流畅帧率）；
- 坐标变化触发 `150ms` 防抖，通过 `AbortController` 取消上一次未返回的预览请求，调用 `POST .../evaluate` 获取权威避障路径、净距违约、通道负荷与 4 张 KPI 数值；
- 若请求被新拖拽取消或短暂超时，画布保留上一个有效评估快照，并在顶栏状态点提示“正在重新计算”；
- 请求体中预留 `changedRoleIds` 字段，阶段 2 后端可执行全情景评估（`bm_mfg_wh_01` 级规模毫秒级完成），阶段 3 可在不改接口契约的前提下升级为受影响流线增量缓存重算。

---

## 4. 前端工作台架构、坐标系与设计令牌（`web/ui/`）

### 4.1 技术栈与目录约定

- **基础栈**：Vite + React 18+ + TypeScript（严格模式 `strict: true`）。
- **状态管理**：Zustand（管理当前案例/情景、草稿 `layout2dDraft`、撤回/重做栈 `history`、视图模式 `business | engineering`、选中元素、图层显隐、面板收起状态）。
- **UI 组件与图标**：Radix UI 无样式组件（`@radix-ui/react-dropdown-menu`、`react-context-menu`、`react-dialog`、`react-alert-dialog`、`react-tabs`、`react-tooltip`、`react-popover`、`react-toast`）+ `lucide-react`。全站禁止使用 `window.alert`、`window.confirm` 与 `window.prompt`。
- **目录结构**：
  ```text
  web/ui/src/
  ├── api/                  # fetch 封装、AbortController 管理、与 web/api 对齐的 TS 类型
  ├── components/
  │   ├── shell/            # AppShell、LeftRail、TopBar
  │   ├── canvas/           # LayoutCanvas、7 个分层组件、CanvasToolbar、LayerPopover
  │   ├── inspector/        # RightInspector 及其分页签子组件（工位/通道/流线/情景概览）
  │   ├── drawer/           # BottomDrawer（高负荷流线明细 + 多方案对比速览）
  │   ├── diagnostics/      # DiagnosticsDrawer（违约/断路/次要指标/工程回执折叠）
  │   └── common/           # KpiBar、CloneDialog、ShortcutHelpDialog、Toaster、EmptyState
  ├── pages/                # FlowsPage、LedgerPage、ComparePage、OptimizePage、GovernancePage
  ├── store/                # useWorkspaceStore.ts
  ├── styles/               # tokens.css、app.css
  └── utils/                # coords.ts、format.ts、businessLabels.ts
  ```

### 4.2 二维渲染选型与坐标转换契约

- **渲染选型**：阶段 2 采用**分层矢量 SVG 画布**（`<svg>` 配合视图平移/缩放与明确 `<g data-layer="...">` 图层分组）。原因：矢量文字、箭头、虚线尺寸标注在高分屏下清晰；工位、通道、流线天然支持 DOM 精确命中测试与自动化断言（`data-role-id`、`data-edge-id`、`data-flow-id`）；数据模型与渲染器解耦，若阶段 3 面临 500+ 工位规模可替换渲染层而不影响业务状态。
- **坐标与旋转统一转换（`src/utils/coords.ts`）**：
  - 物理工程世界为右手系 SI 米制（原点在厂房左下角，`+X` 向东、`+Y` 向北、旋转角逆时针为正）；屏幕 SVG 坐标系 `+Y` 向下。
  - 所有绘图、I/O 端口定位、拖拽位移反算与两点测距标尺必须统一经由 `worldToScreen` / `screenToWorld` 完成，禁止在组件内手写负号翻转：
    - `sx = originX + wx * scale`
    - `sy = originY - wy * scale`
    - 屏幕旋转角：`screenDeg = -rotationDeg`
  - 须配套前端单元测试锁定 `rotationDeg = 90°`（逆时针）及边界拖拽换算，确保与 `engine/solvers/geometry.py` 完全一致、无镜像翻转。

### 4.3 设计令牌（`web/ui/src/styles/tokens.css`）

以下令牌与 `C:\AI\VSMTool\docs\ui-modernization-plan.md` 保持一致，所有组件只引用 CSS 变量，不写死色值。

| 令牌 / 类别 | 取值 | 用途说明 |
| :--- | :--- | :--- |
| `--color-bg` / `--color-canvas` | `#F8FAFC` / `#F1F5F9`（点阵 `#CBD5E1`） | 应用底色 / 2D 布局画布底色 |
| `--color-surface` | `#FFFFFF` | 卡片、悬浮面板、属性栏、抽屉背景 |
| `--color-border` / `--color-border-strong` | `#E2E8F0` / `#CBD5E1` | 常规边框 / 输入框与分隔线 |
| `--color-text` / `--color-text-muted` | `#0F172A` / `#64748B` | 主文字 / 辅助标签与单位 |
| `--color-primary` / `--color-primary-soft` | `#2563EB` / `#EFF6FF` | 主按钮、选中描边、激活态底色 |
| 负荷与状态色 | `<85%`: `#10B981`；`85%–100%`: `#F59E0B`；`>100%`: `#EF4444` | 通道负荷率、违约阻断、预警提示 |
| 空间类型徽章色 | 加工 `#DBEAFE / #2563EB`；存储 `#FEF3C7 / #D97706`；月台 `#CCFBF1 / #0D9488`；缓冲 `#E0E7FF / #4F46E5`；检验 `#F3E8FF / #7C3AED`；障碍 `#F1F5F9 / #475569` | 工位多边形填充、标签徽章与图例 |
| 圆角 / 阴影 / 层级 | 输入 `6px`、卡片 `10px`、面板 `12px`、徽章 `999px`；`shadow-sm/md/lg`；`z-index`: 画布 `0` → KPI/工具条 `10` → 抽屉/面板 `20` → 下拉/弹窗 `30` → Toast `40` | 与 `VSMTool` 视觉层次一致 |
| 字体与数字 | `'Segoe UI Variable', 'Microsoft YaHei UI', system-ui`；字号 `12 / 13 / 14 / 20–24`；数值统一 `font-variant-numeric: tabular-nums` | 防止拖拽实时重算时数字宽度抖动 |

---

## 5. 界面布局、业务/工程双视角与核心组件规格

### 5.1 应用外壳布局示意

```text
┌──┬───────────────────────────────────────────────────────────────────────┐
│  │ 案例名 › 方案名 ▾  [只读/草稿] ● 已保存 [业务视角|工程视角] [克隆] [导出▾] [保存] │ 48px 顶栏
│导├───────────────────────────────────────────────────────────────────────┤
│航│ [实际总搬运距] [通道效率%] [日总搬运工时] [合规与断路]        [诊断 ③]    │ 悬浮 KPI
│栏│                                                        ┌────────────┐ │
│  │                  7 层矢量 2D 布局画布                   │ 属性栏      │ │
│56│    （边界网格/障碍/通道/工位/流线/热力/违约标注）        │ 320px分页签 │ │
│px│                                                        └────────────┘ │
│  │       [选择 V | 平移 H | 图层 L | 测距 M | 直线/实际 | ↶ ↷ | 适应]       │ 悬浮工具条
│  ├───────────────────────────────────────────────────────────────────────┤
│  │ 当前方案 vs 基线：PR总距 -45.89% · 通道效率 56.21% · 违约 0       ▲     │ 底部抽屉
└──┴───────────────────────────────────────────────────────────────────────┘
```

### 5.2 业务视角与工程视角对照规则

顶栏提供全局 `[业务视角 | 工程视角]` 分段切换，默认进入「业务视角」。下表规定两种视角的信息呈现边界。

| 界面位置 | 默认「业务视角」展示内容 | 「工程视角」或折叠区展开内容 |
| :--- | :--- | :--- |
| 工位、流线与设备名称 | 仅展示中文业务名称（如“粗加工单元”“平衡重叉车”“成品发货”） | 追加规范编号（`role-cnc-01`、`flow-pr-07`、`eqp-forklift-2t`） |
| 违约与断路提示 | 中文标签（“硬约束阻断 / 预警提示”“工位轮廓重叠”“缺少走廊接入”）+ 三段式展开（`什么时候触发 → 系统会做什么 → 现场怎么处理`） | 追加枚举代码（`STATION_OVERLAP`、`NO_AISLE_ACCESS`、`rule-sep-wash-qa`）与实测/要求数值 |
| 数据台账与样例 | 中文键值对单据卡片，隐藏英文键名 | 可切换查看规范字段名与原始 JSON 对象 |
| 假设参数提示 | 醒目标签“基于未批准规划假设（仅作参考测算）” | 追加键名 `conceptualRelocationCapex` 与 `authorityStatus: candidate_not_approved` |
| 计算回执与审计 | 仅显示“最近计算时间”与“输入变更提示” | 展示 `receiptId`、`engineVersion` 与 7 项分视图 SHA-256 摘要 |

### 5.3 六大左侧导航模块（56px 图标栏）

1. **平面布局画布（`canvas`，核心）**：承载 7 层画布、4 张 KPI 卡、诊断抽屉、右侧属性栏与底部联动抽屉。
2. **流线与热力分析（`flows`）**：按流线类别（工艺路线 / 起止频次 / 主观关系）和搬运设备过滤，展示流线明细表、单段通道负荷排行及工位搬运强度条形图，支持跳转定位至画布对应对象。
3. **数据台账（`ledger`）**：只读浏览案例主锚点与未批准假设（工位、物料、搬运设备、搬运流线、安全间距规则、假设参数），业务视角呈中文单据卡片，工程视角可展开 JSON。
4. **多方案对比（`compare`）**：勾选 2 个及以上情景调用 `POST /api/cases/{case_id}/compare`，横向对比表上方先给出对比结论导读；明确标识“是否参与排名”与“因断路不计入回收期”的原因；支持一键导出自包含 HTML 报告。
5. **自动寻优与推演（`optimize`，阶段 3 占位）**：若情景含 `views/solver_opt.json`，以只读卡片预览可移动工位、旋转选项、目标权重与求解限时；底部明确标注“阶段 3 接入显式求解器（QAP/SA）后启用执行”。
6. **合规与前提审查（`governance`）**：集中呈现当前情景的确定性规则门禁清单（全部三段式中文）与不可达流线清单，并预留“对抗式前提证伪核查（阶段 3）”说明区。

### 5.4 核心交互组件规格

- **顶栏（48px）**：
  - 面包屑：`案例名称 › 情景名称 ▾`（下拉中只读基准带锁图标，草稿带“草稿”标签）。
  - 保存状态点：`已保存`（绿）/ `未保存修改`（琥珀）/ `正在重新计算`（蓝）/ `校验未通过`（红）。
  - 操作区：`[业务视角 | 工程视角]`、`[克隆为草稿]`、`[导出 ▾]`（当前回执 JSON / 多方案对比 HTML / 画布 SVG）、`[保存]`（只读基准情景禁用，悬停提示“基准方案为只读，请先点击克隆为草稿”）。
- **画布顶部 4 张悬浮 KPI 卡 + 诊断按钮**：
  1. **实际总搬运距离**（工艺路线 PR，单位 `m/日`，对比基线显示变化百分比）。
  2. **通道效率**（工艺路线 PR，单位 `%`）。
  3. **日总搬运工时**（单位 `h/日`，下方小字分列叉车与手推车工时及年化运行成本；支持点击卡片或角标按钮在「日总搬运工时」与「年化运行成本」间互换主/副展示，存在断路流线时在标题行以徽标提示“成本口径不完整”）。
  4. **硬阻断与断路**（主值为 `hardCount + unreachableCount`；`0` 显示绿色，`>0` 显示红色并标明硬约束/预警/断路细分）。
  - **诊断按钮**（带问题总数角标，快捷键 `D`）：点击滑出诊断抽屉，分组展示「硬约束阻断与断路流线」「安全与效率预警」「次要运营指标（FT/SU、理论台数、年化运行成本、未批准假设说明）」「计算回执与分视图哈希（工程折叠块）」。
- **7 层矢量 2D 画布（自底向上，均可在工具条图层面板独立开关）**：
  1. 厂房外边界与 `1m / 5m` 标尺网格。
  2. 建筑障碍（墙体斜线填充、立柱、禁行区）。
  3. 有向通道骨架网（单行箭头、双向线条、限宽标注；开启“通道负荷”叠加时按 `edgeLoads.totalTrips` 映射线宽与绿/黄/红着色）。
  4. 工位外轮廓多边形（空间类型徽章色、中文名称、锁定图标、I/O 端口圆点；草稿态未锁定工位支持拖拽平移，默认吸附 `0.5m` 网格，按住 `Alt` 临时取消吸附，选中后支持一键逆时针/顺时针旋转 `90°`）。
  5. 搬运流线层（支持切换「实际避障路径 / 欧氏直线对比 / 叠加显示」及按设备过滤；不可达流线仅在起止端口绘制红色断路标记与虚线警示环，**严禁绘制穿墙直线**）。
  6. 热力图叠加层（按 `heatmapSummary` 绘制工位强度圆点，多方案对比模式下支持切换相对基线的增减差异着色）。
  7. 净距违约与重叠标注层（重叠工位红框高亮；净距违约在最近边之间绘制虚线与实测/要求数值标注，如 `2.00m < 4.0m`）。
- **悬浮元素库面板（工具条 `+ 新增` 或快捷键 `A`）**：
  - 宽 `240px`，悬浮于画布左侧（`top: 82px; left: 12px`），提供搜索过滤并分三组展示：
    1. **功能区域**：加工工位、货架存储、收发月台、清洗缓冲、检验测试（支持一键放入或拖入画布）；
    2. **建筑与通道**：隔墙障碍、禁行区、通道节点、连接走廊（弹出非原生连边对话框设置净宽与单双行）；
    3. **搬运流线**：新建搬运流线（弹出对话框选择起止工位、搬运设备与周期强度）。
  - 在只读基准情景中点击任意新增项，不直接报错拦截，而是引导打开“克隆为草稿”弹窗；确认克隆后自动进入草稿并完成放置。处于放置模式（`pendingPlace`）时，点击画布任意位置（包括已有走廊或工位上方）均优先执行放置，便于直接投放禁行区或隔墙做阻断推演。
- **画布上下文右键菜单（Radix `ContextMenu`）**：
  - 下表列出 4 类右键目标的快捷动作；只读基准情景下首行固定提供“克隆为草稿以开始编辑”，写入类动作禁用并给出清晰原因。

| 右键目标 | 可用快捷操作 |
| :--- | :--- |
| **工位区域** | 逆时针/顺时针旋转 90°、锁定/解锁位置、复制工位、仅高亮关联流线、移除工位（Radix `AlertDialog` 确认） |
| **通道走廊段** | 切换单向/双向通行、快捷调整净宽（`1.8m` / `3.0m` / `3.5m`）、筛选经过本段的流线、删除通道段 |
| **搬运流线** | 仅聚焦高亮本条路径、切换直线/实际对照、打开诊断与原因详情 |
| **画布空白处** | 在此处新建工位（按右键落点真实世界米制坐标放置）、在此处新建隔墙障碍或禁行区、在此处新建通道节点、启动两点测距、适应画布 |

- **悬浮底部工具条与快捷键**：
  - 工具按钮：`+ 新增`（`A`）、选择（`V`）、平移（`H`）、图层开关（`L`）、两点测距标尺（`M`）、路径模式下拉、撤回/重做（`Ctrl+Z` / `Ctrl+Y`）、适应画布（`Shift+1`）、快捷键说明（`?`）。
  - 辅助快捷键：`Ctrl+S` 保存草稿、`Delete` 删除选中草稿元素（弹窗确认）、`D` 开关诊断抽屉、`T` 展开/收起底部抽屉、`Esc` 退出测距或关闭弹窗。
- **右侧可收起分页签属性栏（宽 320px）**：
  - **选中工位**：`基本`（名称、空间类型、锁定状态）/ `位置与端口`（草稿可编辑 `posX`、`posY`、`rotationDeg` 与 90° 旋转按钮，以及端口列表）/ `关联物流`（出入站强度与关联流线列表）/ `安全约束`（涉及本工位的净距规则与当前实测值）/ `技术细节`（默认收起，显示规范引用与原始 JSON）。
  - **选中通道边**：走廊属性（净宽、限高、单双行、允许搬运方式）+ 当前周期负荷（总车次、分方式车次、经过流线列表）。
  - **选中流线**：起止工位、搬运设备、强度、直线距 vs 实际避障距、单程耗时、途经节点；若不可达则置顶展示三段式中文原因与处理建议。
  - **未选中对象**：情景概览、基准只读/草稿说明、主观评分口径切换（规范归一化 / 历史对标模式）。
  - **工程页签双视角约束**：属性栏「工程」页签内的原始 ID、回执编号与 7 项分视图 SHA-256 在默认「业务视角」下须折叠收起（`<details className="tech-fold">`），切换至全局「工程视角」时自动展开。
- **底部可拖拽联动抽屉**：
  - 收起高度 `32px`，展示当前方案相对基线核心摘要（PR 总距变化、通道效率、违约/断路数）。
  - 展开默认 `240px`，含两个页签：「高负荷流线明细」与「多方案对比速览」；悬停表格行时，画布对应流线或工位高亮显示。

---

## 6. 阶段 2 分期实施计划（2A / 2B）

下表将阶段 2 拆分为两期交付，每期均独立可运行、可验收。

| 期次 | 目标与范围 | 主要涉及目录 | 完成标准 |
| :--- | :--- | :--- | :--- |
| **阶段 2A** | **FastAPI 后端 + 工作台骨架与 2D 交互闭环**：实现 14 个 REST 接口（含草稿新增工位/流线双校验接口）、只读保护、草稿隔离与 SQLite 查询；初始化 Vite/React/TS/Radix/Zustand 工程、`tokens.css`、外壳、4 KPI 卡、诊断抽屉、7 层 SVG 画布（悬浮元素库 + 右键上下文菜单 + 拖拽/旋转 + 150ms 防抖预览 + 克隆为草稿）与右侧属性栏 | `web/api/`、`tests/test_api.py`、`web/ui/`（核心模块） | 后端 `pytest` + `ruff` 全过；浏览器可加载 `bm_mfg_wh_01` 三情景、克隆草稿、新增/拖移/右键操作工位走廊实时更新路径与 KPI 并保存至 `output/workspaces/` |
| **阶段 2B** | **完整模块页、多方案对比、底部联动与收口验证**：完成流线热力分析页、数据台账页、多方案对比页（排名资格与 OPEX 完整性标识 + HTML 导出）、合规审查页、阶段 3 寻优只读预览页、底部联动抽屉、快捷键与帮助面板、Toast 与前端 `coords.ts` 单测 | `web/ui/src/pages/`、`components/drawer/`、`web/ui/src/utils/*.test.ts`、`docs/evidence/stage2-verification.md` | 7 条必过验收标准全部命中，`npm run build` 零错误，截图留档与验证报告落盘 |

---

## 7. 阶段 2 必过验收标准（7 条）

1. **只读基准防篡改**：直接对 `bm_mfg_wh_01` 任一原始情景调用 `PUT` 保存必须返回 HTTP `403`；在前端执行克隆与保存仅写入 `output/workspaces/`，基准 9 份 JSON 文件的 SHA-256 与阶段 0/1 黄金表完全一致。
2. **契约写前拦截与新增双校验**：通过 API 向草稿 `layout_2d` 注入未定义顶层字段或权威属性（如 `ratedSpeedMps`），或通过 `elements/station`、`elements/flow` 写入非法字段，后端必须返回 HTTP `422` 且不修改磁盘文件；合法新增仅写入 `output/workspaces/` 且强制标记 `candidate_not_approved`。
3. **拖拽实时避障重算与零穿墙**：在草稿中移动工位触发 `POST .../evaluate`，返回指标与阶段 1 引擎直接调用结果一致；加载 `s03_fault_injection` 时画布须显示重叠红框、2 条净距虚线与 `flow-pr-07` 断路警示，且不绘制穿墙直线。
4. **前后端数值零偏差**：前端展示的 `s01_baseline`、`s02_improved`、`s03_fault_injection` 全部 KPI、排名资格（`s01` 与 `s03` 均不参与排名）与回收期（`s02 = 14.83 年`，`s03 = —`）与后端计算回执完全一致。
5. **分视图哈希隔离验证**：通过前端或 API 仅修改草稿的 `heatmap_viz.json` 配色并保存后，返回回执中 `anchorSha256` 与 `layout2dViewSha256` 保持不变，距离与工时指标不变。
6. **业务/工程双视角与交互规范**：默认「业务视角」正文与卡片无英文枚举、无代码路径、无原始 JSON，违约与断路均呈三段式中文；切换「工程视角」可查看规范编号、枚举与分视图 SHA-256；全站零 `window.alert` / `window.confirm`。
7. **工程构建与自动化回归**：后端 `pytest`（含新增 `tests/test_api.py`）全部通过、`ruff check engine web scripts tests` 零错误；前端 `npm run build`（TypeScript 零错误）与 `coords.ts` 单测全部通过，验证记录写入 `docs/evidence/stage2-verification.md`。
