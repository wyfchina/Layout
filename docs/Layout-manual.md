# Layout 车间布局优化工作台使用手册

> **版本**：v1.1（2026-12-26；新增第 10 章复杂算例 `bm_mfg_wh_02`）
> **适用代码基线**：`main = 506c2c7`（阶段 4C-1 / 4C-2 与 CRLF 修复、文档回写均已合入并推送）
> **依据文档**：`docs/web-workbench-design.md`、`docs/data-contract-and-views.md`、`docs/metrics-and-routing-spec.md`、`docs/stage3-optimization-and-governance-design.md`、`docs/stage4a-case-authoring-and-import-design.md`、`docs/stage4b-advanced-solvers-and-excel-export-design.md`、`docs/stage4c-cad-dxf-import-design.md`（v0.3）
> **留档来源**：`docs/evidence/stage2-verification.md`、`stage3-verification.md`、`stage4a-verification.md`、`stage4b-verification.md`、`stage4c1-verification.md`、`stage4c-verification.md`、`stage4c2-verification.md`
> **配图说明**：第 1–9 章配图均为 `docs/evidence/*-shots/` 下的 **1440×900 真实浏览器实测截图**，按相对路径引用（相对本文件所在目录 `docs/`）；**第 10 章的 3 张平面图为脚本按案例 JSON 绘制的示意图（非软件实测截图）**，已在图注中逐张标明。文中出现的 KPI、几何摘要等数字均为留档实测读数，属**示例而非承诺值**。

---

## 导语

本手册面向使用 Layout 车间布局优化工作台的各类角色，说明系统是什么、各角色怎么用、团队如何端到端协作，以及使用中需要注意什么。

**建议阅读顺序**：第 1 章（核心概念）→ 第 2 章（入口与界面）→ 第 3 章（按角色跳读）→ 第 4 章（团队标准流程）。第 5–10 章作为查阅材料；想看真实规模的车间算例，直接跳第 10 章。

**一条总原则**：平台负责**契约化主数据、确定性算账、避障寻路、寻优推演与治理签认**，不替代 ERP / MES / PLM / WMS，也不自动写回上游系统。当前以**本地单机 + 基准算例 / 受控试点**为主：所有克隆、新建、导入、寻优采纳产生的情景一律标记为「候选未批准 · 推演建议」，**不能作为生产放行依据**。

---

## 1. 核心概念与对象构成

### 1.1 整体概念地图

```mermaid
flowchart LR
    subgraph 接入层
        EXCEL["6 页签 Excel 台账"]
        CDM["CDM_UNS 静态快照"]
        DXF["车间 CAD（DXF）"]
        IMG["厂房平面底图 PNG/JPEG/WebP"]
        HEX["Hexaly 回传 Excel"]
    end

    subgraph 主锚点层
        ANCH["anchors.json<br/>工位 / 物料 / 设备 / 流线 / 规则 / 观测 / 评估者"]
        ASSUM["assumptions.json<br/>未批准假设"]
    end

    subgraph 外挂视图层
        L2D["layout_2d.json<br/>厂房边界 / 障碍 / 工位位姿 / 通道网"]
        HEAT["heatmap_viz.json<br/>热力配色与阈值"]
        SOLVER["solver_opt.json<br/>寻优可移动集合与权重"]
        BL3D["blender_3d.json<br/>3D 渲染预留"]
    end

    subgraph 引擎与回执
        ENGINE["确定性引擎<br/>契约校验 → 避障寻路 → 指标 → 排名"]
        RECEIPT["计算回执 evaluation_receipt<br/>KPI / 流线 / 通道负荷 / 分视图哈希"]
        DB[("output/layout.db<br/>回执与治理记录")]
    end

    subgraph 工作台
        CANVAS["平面布局画布"]
        FLOWS["流线与热力分析"]
        LEDGER["基础数据台账"]
        COMPARE["多方案对比"]
        GOV["治理审查与签认"]
        OPT["自动排布寻优"]
    end

    EXCEL --> ANCH
    CDM --> ANCH
    DXF --> L2D
    IMG --> L2D
    HEX --> L2D
    ANCH --> ENGINE
    ASSUM --> ENGINE
    L2D --> ENGINE
    HEAT --> ENGINE
    SOLVER --> OPT
    ENGINE --> RECEIPT --> DB
    RECEIPT --> CANVAS
    RECEIPT --> FLOWS
    RECEIPT --> COMPARE
    ANCH --> LEDGER
    DB --> GOV
    OPT --> L2D
```

### 1.2 工作面与导航

| 模块（左栏导航） | 回答什么问题 | 主要使用者 |
| :--- | :--- | :--- |
| **平面布局画布** | 车间现在长什么样、改一处会怎样 | 设施规划师、工艺工程师 |
| **流线与热力分析** | 搬运流量集中在哪、通道负荷多大 | 物流 / IE 分析员 |
| **基础数据台账** | 工位、物料、设备、间距规则、假设分别是什么 | 数据治理 / 主数据管理员 |
| **多方案对比** | 多个方案谁更优、优多少、能不能排名 | 规划负责人、评审 |
| **治理审查与签认** | 这个方案有哪些前提被证伪、谁签认了 | 评审与签认负责人 |
| **自动排布寻优** | 机器能给出什么更优排布、参数敏感吗、高峰会堵吗 | 优化 / 求解工程师 |

### 1.3 案例、情景与时间态隔离

- **案例（case）**：一个车间 / 仓储对象的完整数据包。来源有两类：
  - **只读基准**：随仓库冻结（如 `cases/benchmarks/bm_mfg_wh_01`），运行时**严禁写入**，对其保存固定返回 `403 FORBIDDEN_READONLY_BENCHMARK`；
  - **工作区自建**：新建、导入产生，位于 `output/workspaces/<case_id>/`，可编辑、可删除。
- **情景（scenario）**：案例下的一套方案。顶栏情景下拉中带 🔒 的是只读基准，带 ✎ 的是可写草稿。
- **时间态与权威状态**（写入工作区时由后端强制覆写）：

| 字段 | 取值 | 含义 |
| :--- | :--- | :--- |
| `temporalGroup` | `historical_current_state` | 现状档案 |
| | `projected_suggestion` | 推演建议（克隆 / 新建 / 导入 / 寻优采纳的草稿一律如此） |
| | `approved_target_state` | 已批准目标 |
| `authorityStatus` | `approved` / `field_verified` / `candidate_not_approved` | 已批准 / 现场核实 / **候选未批准**（草稿强制） |
| `dataOrigin` | `production` / `synthetic_demo` / `simulation` | 生产实测 / 合成演示 / 仿真推演（DXF 导入与推演结果为 `simulation`） |

- 克隆会把源情景 `views/` 下的**全部视图 JSON 一并复制**到新草稿（含 `layout_2d`、`heatmap_viz`、`solver_opt` 等），并强制覆写元数据：`scenarioType: candidate`、`authorityStatus: candidate_not_approved`、`temporalGroup: projected_suggestion`、记录 `parentScenarioId`；源案例的 `case.yaml` / `anchors.json` / `assumptions.json` 在工作区首次克隆时复制一份底座。

### 1.4 主锚点对象与外挂视图

**主锚点（`anchors.json`，10 类）**——只存放跨视图共享的稳定业务身份与权威业务参数，**禁止夹带坐标、轮廓、颜色、求解权重、3D 字段**：

| 对象（`kind`） | 中文业务名 | 说明 |
| :--- | :--- | :--- |
| `ManufacturingRole` | 制造 / 仓储角色槽位 | 稳定逻辑工位、库区或月台槽位，与实体设备解耦 |
| `PhysicalAsset` | 物理资产 / 设备实例 | 具体机床、货架单元或搬运车辆 |
| `BOPRoute` | 产品工艺路线 | 支撑从上游 PLM/MES 同步工序顺序 |
| `OperationDefinition` | 工序定义 | 定义工序所需工位能力 |
| `MaterialDefinition` | 物料 / 产品定义 | 成品、半成品与仓储 SKU |
| `HandlingEquipmentProfile` | 搬运设备型号模板 | 速度、装卸时间、限宽限高、转弯半径、成本模型 |
| `MaterialFlowSpec` | 物料搬运与关系流 | 工艺路线、起止频次、主观邻接评分三类业务流 |
| `SpatialConstraintRule` | 空间与安全约束规则 | 边到边净距、严重级别（硬阻断 / 预警）、三段式中文解释 |
| `ZoneObservation` | 区域观测记录 | 业务事实部分（不含颜色与圆点大小） |
| `EvaluatorProfile` | 评估人员 / 岗位画像 | 主观关系与观测的出具人 |

**外挂视图（按专业拆分，单向引用主锚点）**：

| 视图文件 | 承载内容 | 典型字段 |
| :--- | :--- | :--- |
| `views/layout_2d.json` | 2D 布局 | `floorBoundary`、`backgroundLayer`、`obstacles`、`placements`、`aisleGraph`、`flowOverrides` |
| `views/heatmap_viz.json` | 热力可视化 | `colorPalettes`、`binThresholds`、圆点与线宽范围 |
| `views/solver_opt.json` | 寻优配置 | `movableRoles`、`candidateSlots`、`allowedRotationsDeg`、`objectiveWeights`、`timeLimitSec` |
| `views/blender_3d.json` | 3D 渲染（预留） | 高程、资产 URI、相机与灯光预设 |
| `assumptions.json` | 未批准假设 | 概念性倍数、搬迁 CAPEX、高峰系数等，强制 `candidate_not_approved` |

**规范关系（9 条关系族，遵循 `CDM_UNS` 五条铁律）**：`ROLE_BOUND_TO_ASSET`、`BOP_CONTAINS_OPERATION`、`FLOW_FROM_ROLE`、`FLOW_TO_ROLE`、`FLOW_USES_MATERIAL`、`FLOW_USES_HANDLING_PROFILE`、`CONSTRAINT_BETWEEN_ROLES`、`OBSERVATION_AT_ROLE`、`EVALUATOR_AUTHORS_RECORD`。五条铁律：一事一主关系；双端必须带修订；禁止宽泛关系（如 `relatedTo`）；白名单与 `writeStatus` 门禁；同批冲突整体回滚。

### 1.5 统一业务动作与写入口

| 业务动作 | 触发位置 | 后端写入口 | 落盘位置 |
| :--- | :--- | :--- | :--- |
| 克隆为草稿 | 顶栏「克隆为草稿」 | `POST .../clone` | 工作区新情景 |
| 保存草稿布局并写回执 | 顶栏「保存」/ `Ctrl+S` | `PUT .../views/layout_2d` | 工作区 `layout_2d.json` + `output/layout.db` |
| 新增工位 / 流线 | 画布「新增」元素库 | `POST .../elements/station`、`.../elements/flow` | 工作区 `anchors.json` 副本 + `layout_2d.json` |
| 新增隔墙 / 禁行区 / 通道节点 / 走廊 | 画布「新增」元素库、「连走廊」 | `PUT .../views/layout_2d`（随保存落盘） | 工作区 `layout_2d.json` |
| 删除工位 / 流线 | 选中后 `Delete`（弹窗确认） | `DELETE .../elements/station/{role_id}`、`.../elements/flow/{flow_id}` | 工作区 |
| 删除自建案例 | 案例下拉「删除当前自建案例」 | `DELETE /api/cases/{case_id}` | 仅工作区自建案例 |
| 采纳寻优候选 | 寻优页候选卡「采纳」 | `POST /api/jobs/{job_id}/candidates/{rank}/adopt` | 工作区新草稿情景 |
| 导入落盘 | 案例下拉 / 图层浮层 / 寻优页 | Excel、CDM_UNS、DXF、Hexaly 回传接口 | 工作区（基准目录永不写入） |
| 上传 / 校准底图 | 图层浮层「上传 / 校准底图」 | `POST /api/cases/{case_id}/assets/floorplan` + 保存 `layout_2d` | 工作区 `assets/` |
| 治理签认 | 治理页签认台 | `POST /api/governance/reviews/{review_id}/acknowledge` | `output/layout.db` |

> 只读基准情景下：保存、底图上传、元素增删一律被拒（`403`）；**克隆、DXF 导入、寻优推演、治理签认仍可用**，且产出只会落在工作区的未批准草稿。

### 1.6 数据接入通道

| 通道 | 入口 | 格式与限制 | 产出 |
| :--- | :--- | :--- | :--- |
| **Excel 台账** | 案例下拉 →「导入 Excel / CDM_UNS 数据」；模板同处下载 | `.xlsx`、≤ 5 MB；6 页签：`1_项目信息`、`2_工位与区域`、`3_物料与产量`、`4_搬运设备`、`5_物料流线`、`6_空间约束规则` | 两阶段：预检（零落盘）→ 确认落盘；`mode=create_case` 新建案例或 `update_anchors` 更新工作区已有案例主锚点 |
| **CDM_UNS 快照** | 同上 | `.json` 静态快照，纯文件转换、零网络 | 主锚点映射 + 覆盖率报告 + 跳过清单；缺坐标工位自动进暂存带 |
| **厂房底图** | 图层浮层 →「上传 / 校准底图」 | PNG / JPEG / WebP、≤ 10 MB；两点标尺校准像素→米 | `layout_2d.backgroundLayer`（最底层渲染 + 透明度可调） |
| **CAD（DXF）** | 图层浮层 →「导入 CAD（DXF）」 | 仅 `.dxf`、≤ 20 MB、≤ 50,000 实体；`.dwg` 需先在 AutoCAD / 浩辰 / 中望另存为 DXF 2010/2018 ASCII | 四步向导 → 未批准草稿情景（可同步渲染精确标尺 PNG 底图） |
| **Hexaly 回传** | 寻优页「导入 Hexaly 回传」 | `.xlsx`、≤ 10 MB；导出为 6 页签：`1_高管看板与决策`、`2_流线算账明细`、`3_可行选项清单`、`4_预计算距离矩阵`、`5_可达与冲突底表`、`6_回传导入表` | 回传预检 + 权威复核后落盘为草稿 |

### 1.7 计算回执与分视图哈希

每次评估都会生成**计算回执（evaluation receipt）**：包含 KPI、各流线实际路径与距离、通道负荷、热力摘要、告警，以及 `inputHashes`——按文件分别计算 SHA-256。因此「只改热力图配色」或「只改 3D 相机」只会让对应视图的回执失效，**不会触发 2D 寻路或总搬运距离重算**。回执同时写入 `output/layout.db`，可在顶栏「导出 → 下载当前计算回执（JSON）」取回。

### 1.8 业务视角与工程视角

顶栏可随时切换：

- **业务视角**：只呈现中文单据与业务结论，隐藏内部标识（工位 / 槽位 / 节点 / 边 / 障碍的自动生成 ID）、英文错误码枚举与技术字段名；
- **工程视角**：展开规范字段、原始 JSON、问题码与实体 handle 等原文，便于排错与审计。

> 导入向导、寻优候选、治理签认台等涉及内部标识的界面都遵守同一脱敏口径；**排查问题时切到工程视角**。

---

## 2. 系统入口与界面概览

### 2.1 启动与访问

| 项目 | 说明 |
| :--- | :--- |
| 启动 | 在仓库根目录双击 `start-layout.bat`（需 Python 3.12 与 Node；脚本内已固定本机 Python 路径，路径不同请改脚本内 `PYTHON` 变量） |
| 后端 | FastAPI，`http://127.0.0.1:8000`（健康检查 `GET /api/health`） |
| 前端 | Vite，`http://127.0.0.1:5173`（浏览器打开即可；默认仅本机可访问） |
| 停止 | `stop-layout.bat`（按 8000 / 5173 端口结束监听进程及其子进程） |
| 端口占用 | 启动脚本会检测 8000 / 5173 是否已被占用，占用则拒绝启动并提示先执行停止脚本 |
| 隔离运行 | 启动前可设环境变量 `LAYOUT_WORKSPACES_DIR`、`LAYOUT_DB_PATH` 指向临时目录，实现「不污染 `output/`」的演练 / 实测；`LAYOUT_CORS_ORIGINS` 可追加允许的前端来源 |
| 跨域 | 默认放行 `localhost:5173` 与 `127.0.0.1:5173` |

![基准案例画布首屏（1440×900 实测）](evidence/stage2-shots/01-s01-baseline-canvas.png)

### 2.2 左侧导航速查

| 导航项 | 内容 | 关键操作 |
| :--- | :--- | :--- |
| 平面布局画布 | 7 层矢量 SVG 画布 + KPI 卡 + 工具条 | 选择 / 平移 / 测距 / 连走廊 / 图层 / 撤回重做 / 适应 |
| 流线与热力分析 | 左表右图同屏联动，可拖拽分栏 | 点选行 → 全画布聚光灯高亮；预览画布缩放按钮 |
| 基础数据台账 | 5 个页签：工位 / 物料 / 搬运设备 / 安全间距规则 / 未批准假设 | 只读查阅；工程视角展开规范字段与原始 JSON |
| 多方案对比 | 结论导读 + 横向对比表 | 排名资格标识、导出 HTML、复制摘要 |
| 治理审查与签认 | 四模块审查结果 + 签认台 | 发起审查、逐条签认、过期（stale）横幅 |
| 自动排布寻优 | 3 个页签：自动排布寻优 / 敏感性压测 / 高峰拥堵与交叉冲突 | 提交寻优、采纳候选、导出 / 回传 Hexaly Excel |
| 快捷键说明（底部 `?`） | 快捷键弹窗 | 随时查阅 |

### 2.3 顶栏与画布工具条

**顶栏（从左到右）**：

1. **案例面包屑**：点击案例名展开下拉——案例列表（标注「只读基准 · N 个情景」或「含草稿工作区」）、**新建空白案例**、**导入 Excel / CDM_UNS 数据**、**下载 Excel 导入模板（6 页签）**、**删除当前自建案例**（仅工作区自建案例显示）。
2. **情景下拉**：🔒 只读 / ✎ 草稿，副标题显示「情景类型 · 权威状态 · 只读/草稿」。
3. **状态胶囊**：`只读基准` / `草稿 · 有未保存改动（· 重算中）` / `草稿 · 已保存`。
4. **视角切换**：业务视角 ｜ 工程视角。
5. **克隆为草稿**。
6. **导出**（4 项）：导出多方案对比报告（HTML）、导出当前画布矢量图（SVG）、下载当前计算回执（JSON）、复制多方案摘要（文本）。

![顶栏导出菜单](evidence/stage2-shots/41-export-menu.png)

7. **保存**（主按钮）：只读基准、元素增删进行中、保存中、无未保存改动时禁用，悬停提示原因；`Ctrl+S` 与按钮共用同一守卫。

**画布工具条**：`新增（A）`｜`选择（V）` `平移（H）` `测距（M）` `连走廊` `图层（L）`｜路径显示方式（实际避障路径 / 直线参考对照 / 叠加对比）｜按搬运方式筛选（全部 / 仅看叉车 / 仅看手推车 / 仅看主观关系）｜撤回 `Ctrl+Z` / 重做 `Ctrl+Y`｜当前缩放比例（px/m）｜`适应`（`Shift+1`）。

**新增元素库**可放置：工位、隔墙、禁行区、通道节点、走廊、流线。

### 2.4 画布图层

图层浮层（`L`）自上而下：

- **底图垫图（最底层）** 开关 + **底图透明度**滑块（0–100%，松手 / 键盘 / 失焦才落一次撤回栈）；
- **上传 / 校准底图**（只读基准禁用，提示「只读基准不可上传底图，请先克隆为草稿或新建案例」）；
- **导入 CAD（DXF）**（只读基准**亦可**打开，产出为未批准草稿）；
- **厂房边界与米制网格** / **建筑障碍与隔墙** / **通道骨架网** + 「叠加通道负荷着色」；
- **工位轮廓与端口** / **搬运路线** / **工位搬运热力圆点** + 「总强度 ｜ 较现状增减」；
- **净距违约与重叠标注**。

> 厂房轮廓支持**非矩形多边形**（如 L 型、切角）：网格线按厂房轮廓裁剪，标题行显示外包尺寸、顶点数与实际面积，做到「所见即所算」；矩形厂房显示不变。

![图层浮层与热力圆点](evidence/stage2-shots/05-layer-popover-heatmap.png)

### 2.5 KPI 卡与诊断抽屉

| KPI 卡 | 含义 | 备注 |
| :--- | :--- | :--- |
| 实际搬运总距离（工艺路线） | 避障寻路后的真实搬运距离，`m/日` | 可切换直线参考对照 |
| 通道利用效率 | 通道负荷利用百分比 | 通道负荷着色可叠加 |
| 日总搬运工时 ⇄ 年化运行成本 | 点击卡片互换主 / 副展示 | 存在断路流线时显示「成本口径不完整」 |
| 硬阻断与断路 | 硬约束 N 条 · 预警 N 条 · 断路 N 条 | 与诊断抽屉、违约标注层联动 |

**诊断抽屉（`D`）**：展示当前情景的诊断与合规明细；草稿实时预览时标题会带「（草稿预览）」。

![诊断抽屉](evidence/stage2-shots/04-diag-drawer.png)

### 2.6 快捷键

| 按键 | 作用 |
| :--- | :--- |
| `V` | 选择工具 |
| `H` | 平移画布 |
| `M` | 两点测距标尺 |
| `A` | 新增元素库 |
| `L` | 图层开关 |
| `D` | 诊断与合规抽屉 |
| `T` | 展开 / 收起底部抽屉 |
| `Delete` | 删除选中草稿元素（弹窗确认） |
| `Shift + 1` | 适应画布 |
| `Ctrl + Z` / `Ctrl + Y` | 撤回 / 重做（草稿） |
| `Ctrl + S` | 保存草稿并写入计算回执 |
| `Alt`（按住） | 拖动工位时取消 0.5 m 吸附 |
| `Esc` | 取消选择 / 退出放置模式 |
| `?` | 打开快捷键说明 |

![快捷键说明弹窗](evidence/stage2-shots/02-help-dialog.png)

### 2.7 页面通用操作

- 所有弹窗均为应用内对话框（不使用浏览器原生 `alert/confirm/prompt`），提示统一走 Toast。
- 表格类页面在业务视角下只显示中文列；切到工程视角可展开规范字段与原始 JSON。
- 页面切换不会丢失未保存改动，但**离开前请先保存**（状态胶囊会提示「有未保存改动」）。

---

## 3. 分角色使用指南

### 3.1 设施规划师 / 工艺工程师（画布编辑）

**核心目标**：在画布上调整工位、障碍与通道，实时看到搬运距离、通道效率与违约变化，并把结果存成草稿。

1. 顶栏案例下拉选择案例 → 情景下拉选择情景。若状态为「只读基准」，先点 **克隆为草稿**，填写新情景 ID（`^[a-zA-Z0-9_-]{1,64}$`）与名称。
2. 用 `Shift+1` 适应画布；需要量尺寸时按 `M` 两点测距。
3. 拖动工位：默认 0.5 m 吸附，按住 `Alt` 取消吸附；可在属性栏旋转 90°、编辑尺寸与端口。
4. 需要新增元素时按 `A` 打开元素库，放置工位 / 隔墙 / 禁行区 / 通道节点 / 走廊 / 流线；走廊也可点工具条「连走廊」依次点击两个通道节点。
5. 画布右键菜单可对工位 / 走廊 / 流线 / 空白画布做快捷操作。
6. 观察 KPI 卡与违约标注；按 `D` 打开诊断抽屉看明细。
7. `Ctrl+S` 或点「保存」：校验通过后落盘并写入计算回执；`Ctrl+Z` / `Ctrl+Y` 可撤回 / 重做。
8. 需要删除元素时选中后按 `Delete`，在确认弹窗中确认。

![克隆为草稿对话框](evidence/stage2-shots/07-clone-dialog.png)

![拖动工位时的实时预览](evidence/stage2-shots/11-drag-preview.png)

![画布右键菜单](evidence/stage2-shots/09-edge-context-menu.png)

![删除确认弹窗](evidence/stage2-shots/12-delete-confirm-dialog.png)

![放置禁行区后的画布](evidence/stage2-shots/38-no-go-zone-placed.png)

**注意事项**

- 只读基准不可保存：直接保存会返回 `403`，请先克隆。
- 「保存」是唯一写入口；拖拽过程中的实时数字来自**无副作用试算**（不写磁盘、不写数据库）。
- 走廊属性（净宽、通行方式、单向、成本系数、限高）改动会影响寻路结果与通道负荷，请与物流 / IE 一起确认。
- 元素增删进行中保存按钮会暂时禁用，稍候再保存。

### 3.2 物流 / IE 分析员（流线、对比与报表）

**核心目标**：定位搬运瓶颈、比较方案、产出可汇报的结论与报告。

1. 进入 **流线与热力分析**：左表右图同屏联动，拖动中间分隔条可调左右栏宽（双击复位，宽度会记住）。
2. 点击表格某一行 → 全画布聚光灯高亮该流线；预览画布可用缩放按钮放大 / 缩小 / 适应。
3. 在图层浮层打开「叠加通道负荷着色」与热力圆点（总强度 / 较现状增减）判断瓶颈。
4. 进入 **多方案对比**：查看结论导读与横向对比表。注意**排名资格**——不满足排名资格的方案（例如存在硬约束违约）显示「不合格（不参与排名）」；OPEX 不完整时相应单元格置空并提示。
5. 顶栏「导出」：导出多方案对比报告（HTML，自包含可离线打开）、导出当前画布矢量图（SVG）、下载计算回执（JSON）、复制多方案摘要（文本）。

![流线与热力分析页](evidence/stage2-shots/19-page-flows.png)

![左表右图分栏初始态](evidence/stage4c2-shots/01-flows-split-initial.png)

![点击热力榜首后的全画布聚光灯](evidence/stage4c2-shots/02-heat-rank1-spotlight.png)

![分隔条向左拖拽后的分栏](evidence/stage4c2-shots/09-splitter-dragged-left.png)

![多方案对比页](evidence/stage2-shots/21-page-compare.png)

**示例读数**（基准案例 `bm_mfg_wh_01`，来源 `docs/evidence/stage3-verification.md`）

| 情景 | 实际搬运总距离 | 通道利用效率 | 年化运行成本 | 备注 |
| :--- | :--- | :--- | :--- | :--- |
| `s01_baseline` | 5,840.0 m/日 | — | 103,204.86 元 | 1 条硬约束阻断，不参与排名 |
| `s02_improved` | 3,160.0 m/日 | 56.21% | 95,114.58 元 | 较基线总距 −45.89%、成本 −7.84%，回收期 14.83 年 |
| `s03_fault_injection` | 4,908.3 m/日 | 59.79% | 91,421.37 元 | 1 条不可达 + 2 条硬约束，回收期置空 |

![故障注入情景（s03）画布：不可达流线与违约标注](evidence/stage2-shots/17-s03-fault-canvas.png)

**注意事项**

- 排名与回收期都是**静态测算**，基于未批准假设的参数只作参考；报告中会明确标注。
- 断路流线会让成本口径不完整，KPI 卡会显示「成本口径不完整」，不要直接横向比较该行成本。

### 3.3 数据治理 / 主数据管理员（建案、导入与台账）

**核心目标**：把 Excel 台账、CDM_UNS 快照或厂房图纸变成合规案例包，并保持主数据可审计。

1. **新建空白案例**：案例下拉 →「新建空白案例」，填写案例 ID、名称、厂房宽 / 长（米），可选评价周期、周期工时、年周期数、目标利用率、是否带默认设备与环形通道、是否带默认高峰假设。
2. **下载模板**：案例下拉 →「下载 Excel 导入模板（6 页签）」，模板含中文表头、填写说明、冻结首行、下拉校验与示例行。
3. **Excel 两阶段导入**：案例下拉 →「导入 Excel / CDM_UNS 数据」→ 上传 `.xlsx`（≤ 5 MB）→ 先看**预检结果**（零落盘）：统计摘要 + 中文逐行问题清单（页签 / 行 / 列 / 严重级别 / 说明）。有 `error` 时修正后重传；仅 `warning`（例如「3 个工位未填坐标，已自动排入南侧暂存带」）可确认落盘。落盘模式可选「新建案例」或「更新工作区已有案例主锚点」。
4. **CDM_UNS 快照导入**：同一弹窗切换为快照上传，查看映射覆盖率报告与跳过清单。
5. **底图垫图**：图层浮层 →「上传 / 校准底图」，上传 PNG / JPEG / WebP（≤ 10 MB），用两点标尺把像素换算成米；随后用透明度滑块调到底层合适可见度。
6. **走廊骨架**：在画布上新增 / 拖动通道节点、编辑走廊边属性（净宽、通行方式、单向、成本系数、限高）。
7. **台账核对**：进入 **基础数据台账**，5 个页签逐一核对；工程视角可展开规范字段与原始 JSON。
8. **清理**：仅工作区自建案例可删除（案例下拉 →「删除当前自建案例」）；只读基准不显示该入口。

![新建空白案例后的画布](evidence/stage4a-shots/01-new-case-canvas.png)

![Excel 预检：存在错误时的中文逐行清单](evidence/stage4a-shots/02-import-wrong-preview.png)

![Excel 预检：通过后的统计摘要](evidence/stage4a-shots/03-import-valid-preview.png)

![CDM_UNS 快照导入预览与覆盖率报告](evidence/stage4a-shots/05-cdm-preview.png)

![底图两点校准完成后的画布](evidence/stage4a-shots/07-floorplan-calibrated.png)

![走廊边属性编辑](evidence/stage4a-shots/11-edge-panel-edited.png)

![基础数据台账页](evidence/stage2-shots/20-page-ledger.png)

**注意事项**

- 导入生成的主锚点默认 `candidate_not_approved` + 现状时间态，**严禁自动设为 `approved`**；确需标为「已核实台账」时显式选择 `field_verified`。
- Excel 模板第 1 行中文表头不可删除或改写；缺表头会直接报「缺少必需表头」。
- 更新只读基准会被拒绝（`403`）；`update_anchors` 只允许工作区已有案例。
- 底图只是**参照**：寻路与指标只认真实几何（厂房边界、障碍、走廊），不识别图上的墙。

### 3.4 CAD / 图纸工程师（DXF 四步导入向导）

**核心目标**：把车间 CAD 矢量图变成平台可算账的厂房轮廓、障碍、走廊与工位候选提示，并可同步生成精确标尺底图。

**入口**：画布工具条「图层」→ 浮层内「导入 CAD（DXF）」。打开时先探测 DXF 解析引擎是否可用；不可用时给出中文安装提示并禁用提交。只读基准也可打开，界面会说明「产出仅落工作区未批准草稿」。

**第 1 步 · 选文件 · 读图层**

1. 选择 `.dxf`（≤ 20 MB）。选到 `.dwg` 会立即提示：请在 AutoCAD / 浩辰 / 中望中另存为 **DXF 2010 / 2018 ASCII**。
2. 系统读取并展示**图层统计表**：图层名、实体数、类型分布、闭合数、圆 / 圆弧数、块名，以及 `$INSUNITS` 探测值。
3. 可选：下拉「载入已保存映射配置」复用历史映射，或点「导入本地映射 JSON」导入此前导出的映射文件。

![向导打开时的能力探测与说明](evidence/stage4c-shots/01-dialog-opened.png)

![第 1 步：图层统计表](evidence/stage4c-shots/02-layers.png)

![读不到图层时的中文提示（示例：换行异常图纸）](evidence/stage4c-shots/02a-crlf-empty-layers-hint.png)

**第 2 步 · 刚体对齐 · 图层语义**

1. **单位**：mm / cm / m / inch。`$INSUNITS` 未指定时**标红提醒必填**，系统绝不默认。
2. **基准点**：DXF 坐标 (dxfX, dxfY) → 世界坐标 (worldX, worldY)（米）+ **逆时针旋转角** + **原点说明（必填）**。
3. 可选展开「比例尺核验点（scaleCheck）」：第二点 DXF 坐标 + 两点真实距离（米），偏差 > 1% 将阻断落盘。
4. **逐图层语义映射**（规则建议值，**必须人工确认**）：角色下拉——厂房边界 / 建筑障碍 / 走廊通道 / 工位候选提示 / 名称标注提示 / 忽略。
   - 选「建筑障碍」：障碍类型、是否阻断寻路、可选单线墙厚（米）；
   - 选「走廊通道」：净宽、通行方式（多选）、单向开关、成本系数、可选限高、节点类型。
5. **高级选项**：圆弧策略（默认「折线近似 1 cm 并提示」/「严格拒绝」）、**同步渲染为精确标尺 PNG 底图**开关。

![第 2 步：对齐参数与逐图层映射](evidence/stage4c-shots/03-mapping.png)

**第 3 步 · 零写盘预检复核**

1. 点「预检复核（不落盘）」。
2. 查看**几何摘要**：厂房轮廓（顶点数）、障碍 / 圆柱近似 / 单线墙外扩、走廊节点 / 边 / 打断路口、圆弧近似数、工位候选提示、已忽略图层 / 实体、精确标尺底图尺寸与 px/m、单位换算。
3. 查看**平台权威复核摘要**：主力工艺总距、硬约束违约 / 不可达流线、年化运行成本。契约门禁未通过时**不执行评估**，避免在非法几何上产出误导性指标。
4. 查看**中文问题清单**：`error` 会阻断落盘按钮，`warning` 可继续。业务视角隐藏实体 handle 与英文问题码；工程视角可展开「原始问题码与实体标识」。

![第 3 步：业务视角预检结果](evidence/stage4c-shots/04-preview-business.png)

![第 3 步：工程视角展开原始问题码与实体标识](evidence/stage4c-shots/08-preview-engineering.png)

**第 4 步 · 采纳为草稿**

1. 填写草稿情景 ID 与名称 → 点「采纳为未批准草稿」。
2. 成功后系统依次刷新案例、切换到新情景、刷新对比、切回画布并自动适应视图，并弹出 Toast。
3. **新草稿不会被标为对比基线**，KPI 对比仍以原基准为基线。

![采纳后的画布：非矩形厂房轮廓 + 精确底图](evidence/stage4c-shots/05-canvas-after-adopt.png)

![重开向导后读回已保存映射配置](evidence/stage4c-shots/07-saved-mapping-applied.png)

**示例读数**（4C-2 隔离实测，来源 `docs/evidence/stage4c-verification.md` 与 `docs/evidence/stage4c-shots/e2e-result.json`）

| 项目 | 实测值 |
| :--- | :--- |
| 图纸 | 7 图层、模型空间 11 实体、`$INSUNITS = Millimeters` |
| 几何摘要 | 厂房轮廓 6 顶点；障碍 / 圆柱近似 / 单线墙外扩 3 / 2 / 1；走廊节点 / 边 / 打断路口 5 / 4 / 1；圆弧近似 0；工位候选提示 2；已忽略图层 / 实体 1 / 2 |
| 底图 | 2400 × 1824 px，57.69 px/m；单位换算 1 DXF 单位 = 0.001 m |
| 权威复核 | 主力工艺总距 3,855.98 m；硬约束违约 / 不可达流线 5 / 5；年化运行成本 56,682 元 |
| 问题清单 | 6 条，全部为「提示（可继续）」 |
| 采纳结果 | 新草稿 `s01_baseline-dxf`，未误标为对比基线 |

**注意事项**

- 规则建议只是**建议**：图层名关键字（WALL / 墙、COL / 柱、AISLE / 通道、BOUND / 边界等）命中的默认角色必须逐条人工确认。
- 走廊十字路口若未打断，寻路会绕远；预检摘要中的「打断路口数」是重要检查项。
- 圆弧默认按 1 cm 折线近似并提示；若工艺要求严格几何，选「严格拒绝」。
- 同一案例下重复使用相同草稿 ID 会返回 `409 SCENARIO_ALREADY_EXISTS`，请换 ID 或先删除旧草稿。
- 引擎未安装时返回 `503 DXF_ENGINE_UNAVAILABLE`；底图渲染依赖缺失时返回 `503 RENDER_ENGINE_UNAVAILABLE`。
- 映射配置可复用，但**套用后仍需人工复核**（界面会给出「需人工复核」提示）。

### 3.5 优化 / 求解工程师（寻优、敏感性与拥堵）

**核心目标**：用机器给出更优排布候选，评估参数敏感性与高峰拥堵，并可与外部求解器（Hexaly / Gurobi）协作。

1. 进入 **自动排布寻优**，先确认 `solver_opt` 中的可移动工位、候选槽位、允许旋转角、多目标权重与限时（克隆草稿会一并复制源情景的 `solver_opt`，请按本方案重新核对）。
2. **页签 1 · 自动排布寻优**：提交任务 → 轮询任务状态（可取消）→ 查看候选列表（总距、违约、冲突数、加权目标）→ 选择候选「采纳」为新草稿。
3. **页签 2 · 敏感性压测**：对流量倍率、通道封闭、设备减配等做扫表，观察总距与成本曲线、跳变点与超限项。
4. **页签 3 · 高峰拥堵与交叉冲突**：设定尖峰系数等参数（属未批准假设）→ 推演 → 查看各段饱和度、混行与逆流冲突点。
5. **外部求解器协作**：若本机装有 Gurobi，寻优页会显示求解器状态与最优性间隙；也可用「导出 Hexaly Excel」把算账明细、可行选项、距离矩阵、冲突底表交给外部求解，再「导入 Hexaly 回传」做预检与权威复核后落盘。
6. 推演与敏感性**均不修改当前情景**；只有「采纳」才会生成新草稿。

![寻优候选列表](evidence/stage3b-shots/02-optimize-candidates-1.png)

![敏感性扫表结果](evidence/stage3b-shots/06-sensitivity-volume-sweep.png)

![高峰拥堵推演结果](evidence/stage3b-shots/10-congestion-baseline-1.png)

![寻优页的 Gurobi 状态标识](evidence/stage4b-shots/01-optimize-gurobi-badge.png)

![Gurobi 求解结果与最优性间隙](evidence/stage4b-shots/03-s02-gurobi-result.png)

![Hexaly 回传预检](evidence/stage4b-shots/07-import-preview.png)

**示例读数**（来源 `docs/evidence/stage3-verification.md`、`docs/evidence/stage4b-verification.md`）

| 推演 | 实测结论 |
| :--- | :--- |
| s01 起点寻优 | Top-1 候选总距 4,218.73 m（−27.76%）、硬约束违约清零、冲突 7（−3）、加权目标 5,260.59；候选 2 / 3 为 4,466.94 / 4,841.09 m |
| 敏感性 · 流量 0.8×→1.5× | 4,971 → 9,234 m（+85.76%）；年化 82,564 → 154,807 元 |
| 敏感性 · 流量 1.0 / 2.5 | 6,189 → 15,324 m（+147.60%），出现 1 处台数跳变 |
| 敏感性 · 封闭 e-door | 6,189 → 7,389 m（+19.39%），2 条流线改道，手推车 +0.33 h |
| 敏感性 · 设备减配 −1 | 超限 0、逼近 0 |
| 高峰拥堵（s02，尖峰 1.25） | 最高饱和度 59.4%、15 段全绿；冲突 9 处（混行 3 / 逆流 6）；覆盖率 2.0 → 95.0%，逼近上限 1 段 |
| Gurobi | 理论下界 4,129.51 m、最优性间隙 0.00%（已证最优）；s02 候选 3,160.00 m |

**注意事项**

- 尖峰系数等推演参数属于**未批准假设**，结论只能作为讨论输入。
- 候选采纳后是**独立新草稿**，不会覆盖当前情景；请注意对比基线仍为原基准。
- Gurobi / Hexaly 为可选能力：本机未安装时页面会明确标识不可用并回退到内置求解器。
- 任务可取消；取消后如需结果需重新提交任务。

### 3.6 评审与签认负责人（治理审查）

**核心目标**：在方案进入决策前，把「规则合规、对抗式前提证伪、异常诊断、知识拓展」四类问题摆到台面，并留下可追溯的签认记录。

1. 进入 **治理审查与签认**，对目标情景发起审查（写入 `output/layout.db`）。
2. 逐模块查看审查结果，重点关注**必答项**（对抗式前提证伪）：未逐条回应前页面横幅会显示「待逐条回应必答项（0/N）」。
3. 在签认台对每条发现逐条签认；签认弹窗会记录签认人与时间。
4. 情景在审查后被改动时，页面出现**过期（stale）横幅**，提示审查结论已不适用，需重新发起审查。
5. 需要对外汇报时，用顶栏「导出 → 导出多方案对比报告（HTML）」。

![治理审查页](evidence/stage2-shots/22-page-governance.png)

![发起治理审查后的结果](evidence/stage3b-shots/13-governance-review-created-1.png)

![逐条签认弹窗](evidence/stage3b-shots/14-governance-ack-dialog.png)

![审查过期（stale）横幅](evidence/stage3b-shots/17-governance-stale-banner.png)

**示例读数**（s02，来源 `docs/evidence/stage3-verification.md`）：规则合规 0 条、对抗式前提证伪 5 条（必答）、异常诊断 14 条、知识拓展 7 条，合计 26 条；横幅由「待逐条回应必答项（0/5）」变为「已签认放行」。

**注意事项**

- 签认是**记录**，不等于平台替方案背书；放行仍由业务与 EHS 决策。
- 看到 stale 横幅后不要沿用旧签认结论。

### 3.7 系统管理员 / 运维

**核心目标**：保证服务可用、数据隔离、基准零污染。

1. 用 `start-layout.bat` / `stop-layout.bat` 启停；确认 8000 / 5173 未被占用。
2. 演练或实测前设置 `LAYOUT_WORKSPACES_DIR`、`LAYOUT_DB_PATH` 指向临时目录，结束后清理临时目录与进程。
3. 定期检查 `output/` 与 `output/layout.db` 体积；`web/ui/dist/` 为构建产物（已被 `.gitignore` 忽略）。
4. 回归口径（当前基线）：后端 `pytest 250 passed`、`ruff` 全绿；前端 `tsc 0 error`、`vitest 7 files / 125 passed`、`npm run build` 通过。
5. 冻结保护核对：基准案例 9 份 JSON 的 SHA-256 与项目 `output/` 关键文件在回归前后应保持不变。

**注意事项**

- `stop-layout.bat` 按端口杀进程：**同端口上的其他程序也会被结束**，执行前确认。
- 不要修改 `cases/benchmarks/`、`profiles/`、`docs/pdf/`、`data/raw/` 与冻结 schema。

---

## 4. 团队端到端标准协作流程

```text
① 建案与导数（数据治理 / 主数据管理员）
   新建空白案例 或 导入 6 页签 Excel / CDM_UNS 快照
   → 预检（零落盘，中文逐行问题）→ 修正 → 确认落盘
   → 台账 5 页签核对（工位 / 物料 / 设备 / 规则 / 未批准假设）

② 厂房几何就位（CAD / 图纸工程师 + 设施规划师）
   底图上传 + 两点标尺校准，或 DXF 四步向导
   （读图层 → 刚体对齐与图层语义 → 零写盘预检 → 采纳为未批准草稿）
   → 画布核对厂房轮廓（支持非矩形）、障碍、走廊与打断路口

③ 方案编辑与算账（设施规划师 / 工艺工程师）
   克隆为草稿 → 画布拖拽 / 新增 / 删除 / 走廊属性 → Ctrl+S 保存
   → KPI 卡 + 诊断抽屉 + 违约标注确认无硬阻断

④ 分析与推演（物流 / IE + 优化工程师）
   流线与热力分析（聚光灯、通道负荷）
   → 寻优候选 / 敏感性扫表 / 高峰拥堵推演（均不修改当前情景）
   → 采纳候选为新草稿；必要时导出 Hexaly Excel 外求解再回传

⑤ 治理与签认（评审与签认负责人）
   发起治理审查 → 逐条回应必答项 → 签认
   → 出现 stale 横幅则重新审查

⑥ 决策与归档（规划负责人）
   多方案对比（注意排名资格与成本口径完整性）
   → 导出 HTML 对比报告 / 画布 SVG / 计算回执 JSON 归档
   → 结论进入线下评审；平台不写回上游系统
```

---

## 5. 常见操作注意事项

1. **只读基准不能改**：保存、底图上传、元素增删都会被拒绝（`403`）；请先「克隆为草稿」或新建案例。
2. **草稿永远不是批准态**：克隆 / 新建 / 导入 / 采纳产生的情景强制 `candidate_not_approved` + 推演建议，不能当生产基线用。
3. **保存是唯一写入口**：拖拽时的数字来自无副作用试算，不写磁盘；只有保存才会落盘并写回执。
4. **导出前先保存**：未保存的改动不会进入导出的报告、SVG 或回执。
5. **排名资格要看清**：有硬约束违约的方案「不合格（不参与排名）」；OPEX 不完整时单元格置空。
6. **断路流线会让成本口径不完整**：KPI 卡与报告都会提示，不要直接横向比较。
7. **DXF 单位绝不默认**：`$INSUNITS` 缺失时必须人工选单位；比例尺核验点偏差 > 1% 会阻断落盘。
8. **规则建议必须人工确认**：图层角色、障碍类型、走廊净宽等建议值只是起点。
9. **底图只是参照**：平台不识别图上的墙与门，寻路只认真实几何。
10. **业务视角看结论、工程视角排错**：内部 ID、英文问题码、实体 handle 只在工程视角出现。
11. **同名冲突**：`newScenarioId` / 草稿 ID 重复会返回 `409`，请换 ID 或先删除旧草稿。
12. **推演参数属未批准假设**：尖峰系数、概念性倍数、搬迁 CAPEX 等结论仅作讨论输入。
13. **审查会过期**：情景改动后出现 stale 横幅，需重新发起审查。
14. **停止脚本按端口杀进程**：执行 `stop-layout.bat` 前确认 8000 / 5173 上没有其他程序。

---

## 6. 常见问题与处理方式

### 6.1 点「保存」没反应 / 保存按钮是灰的

- 状态胶囊显示「只读基准」→ 先点「克隆为草稿」。
- 提示「元素增删进行中」→ 等当前操作完成再保存。
- 提示「当前没有未保存改动」→ 无需保存。
- 提示「正在保存草稿布局…」→ 等待完成。

### 6.2 保存或导入返回 `403 FORBIDDEN_READONLY_BENCHMARK`

当前情景或案例是只读基准。请克隆为草稿后再操作；`update_anchors` 模式也只允许工作区已有案例。

### 6.3 克隆 / 采纳 / 导入返回 `409`

目标情景 ID 已存在。换一个 ID，或先删除同名旧草稿（仅工作区草稿可删）。

### 6.4 Excel 导入预检报了一堆错

预检是零落盘的，按「页签 → 行 → 列 → 说明」逐条修。常见原因：删改第 1 行中文表头、流线引用了未登记的工位名、数值填了负数或非数字、文件超过 5 MB 或不是 `.xlsx`。

### 6.5 DXF 向导第 1 步「未读到任何图层与模型空间实体」

可能原因与处理：

- 图纸是二进制或非 ASCII DXF → 在 AutoCAD / 浩辰 / 中望中**另存为 DXF 2010 / 2018 ASCII**；
- 图纸内容不在模型空间（LAYOUT 视口内）→ 另存时把内容放到模型空间；
- 换行或编码异常 → 平台已按 `utf-8-sig → gb18030 → cp1252` 顺序解码并在解析前统一换行（修复见 `docs/evidence/stage4c1-verification.md` 第 10 节），若仍为空请优先重新另存。

### 6.6 DXF 导入返回 `503` / `400` / `413` / `422`

| 状态码 | 含义 | 处理 |
| :--- | :--- | :--- |
| `503 DXF_ENGINE_UNAVAILABLE` | 本机未安装 DXF 解析依赖 | 按界面中文安装提示安装依赖后重试 |
| `503 RENDER_ENGINE_UNAVAILABLE` | 底图渲染依赖缺失 | 关闭「同步渲染精确标尺 PNG 底图」或安装渲染依赖 |
| `400` | `.dwg`、文件损坏或映射非法 | 另存为 ASCII DXF；检查映射 JSON |
| `413 FILE_TOO_LARGE` | 超过 20 MB | 精简图纸或拆分 |
| `422 ENTITY_LIMIT_EXCEEDED` | 超过 50,000 实体 | 精简图层 / 实体 |
| `422 IMPORT_VALIDATION_FAILED` | 预检存在 `error` | 按问题清单修正后重新预检 |

### 6.7 DXF 采纳后画布看不到厂房 / 底图

- 确认已自动切回画布并执行「适应」；必要时按 `Shift+1`。
- 图层浮层中「厂房边界与米制网格」「底图垫图」是否被关闭。
- 底图透明度是否被拖到 0%。

### 6.8 寻优页显示求解器不可用

Gurobi 为可选依赖，未安装时页面会明确标识并回退到内置求解器；如需最优性间隙与下界，请安装后重启服务。Hexaly 为外部求解，回传需走「导入 Hexaly 回传」预检。

### 6.9 治理页出现 stale 横幅

情景在审查后被改动，审查结论已不适用。请重新发起审查并重新签认。

### 6.10 页面打不开 / 接口报错

- 确认 `start-layout.bat` 两个窗口都在运行，`http://127.0.0.1:5173` 与 `http://127.0.0.1:8000/api/health` 可访问。
- 端口被占用时脚本会拒绝启动，先执行 `stop-layout.bat`。
- 浏览器控制台出现 CORS 报错时，检查 `LAYOUT_CORS_ORIGINS` 是否包含当前前端地址。

---

## 7. 当前能力边界

- **不含**多用户鉴权、权限分级与多人实时协同；当前为单机单用户工作台。
- **不含**与 ERP / MES / PLM / WMS 的实时连接器；CDM_UNS 为**文件级只读静态快照**适配。
- **不写回**任何上游系统；导出物为 HTML / SVG / JSON / Excel。
- **不识别**底图上的墙体与门；底图仅作参照，DXF 导入才是矢量几何来源。
- **不支持** `.dwg` 直读、不支持二进制 DXF；仅支持 ASCII DXF。
- **不做**动态离散事件仿真（DES）正式产能结论；拥堵页为轻量推演，参数属未批准假设。
- **不替代**现场 EHS 与工艺审批；治理签认是记录，不是放行。
- 3D 渲染（`blender_3d`）为预留视图，当前界面未提供编辑入口。
- DXF 导入只产出**未批准草稿**，不会修改基准与当前情景。

---

## 8. API 参考

> 本节面向工程与集成人员。业务接口 **40 个** + 健康检查 **1 个**；除标注外均为 JSON。写接口在落盘前一律经过契约校验。

```text
# 系统
GET    /api/health

# 案例与回执
GET    /api/cases
GET    /api/cases/{case_id}
POST   /api/cases/{case_id}/validate
GET    /api/cases/{case_id}/receipts
GET    /api/receipts/{receipt_id}
GET    /api/cases/{case_id}/export/html

# 情景与编辑
GET    /api/cases/{case_id}/scenarios/{scenario_id}
POST   /api/cases/{case_id}/scenarios/{scenario_id}/evaluate          # 无副作用试算
POST   /api/cases/{case_id}/scenarios/{scenario_id}/clone
PUT    /api/cases/{case_id}/scenarios/{scenario_id}/views/layout_2d
PUT    /api/cases/{case_id}/scenarios/{scenario_id}/views/heatmap_viz
POST   /api/cases/{case_id}/scenarios/{scenario_id}/elements/station
POST   /api/cases/{case_id}/scenarios/{scenario_id}/elements/flow
DELETE /api/cases/{case_id}/scenarios/{scenario_id}/elements/station/{role_id}
DELETE /api/cases/{case_id}/scenarios/{scenario_id}/elements/flow/{flow_id}

# 多方案对比
POST   /api/cases/{case_id}/compare

# 建案、导入与资产
POST   /api/cases
GET    /api/templates/excel
POST   /api/cases/import/excel
POST   /api/cases/import/cdm-uns
POST   /api/cases/{case_id}/assets/floorplan
GET    /api/cases/{case_id}/assets/{filename}
DELETE /api/cases/{case_id}

# 寻优、敏感性与拥堵
PUT    /api/cases/{case_id}/scenarios/{scenario_id}/views/solver_opt
POST   /api/cases/{case_id}/scenarios/{scenario_id}/optimize
GET    /api/jobs/{job_id}
POST   /api/jobs/{job_id}/cancel
POST   /api/jobs/{job_id}/candidates/{rank}/adopt
POST   /api/cases/{case_id}/scenarios/{scenario_id}/sensitivity
POST   /api/cases/{case_id}/scenarios/{scenario_id}/congestion

# 治理审查与签认
POST   /api/cases/{case_id}/scenarios/{scenario_id}/governance/review
GET    /api/cases/{case_id}/scenarios/{scenario_id}/governance/reviews
GET    /api/governance/reviews/{review_id}
POST   /api/governance/reviews/{review_id}/acknowledge

# 高级求解器与 DXF
GET    /api/solvers/capabilities
POST   /api/cases/{case_id}/scenarios/{scenario_id}/export/hexaly-excel
POST   /api/cases/{case_id}/scenarios/{scenario_id}/import/hexaly-excel
POST   /api/cases/{case_id}/scenarios/{scenario_id}/import/dxf
GET    /api/cases/{case_id}/assets/dxf/{filename}
GET    /api/cases/{case_id}/import/dxf/mappings
```

**常用状态码**：`400` 非法参数 / ID；`403` `FORBIDDEN_READONLY_BENCHMARK`；`404` 案例 / 情景 / 回执不存在；`409` 目标 ID 已存在；`413` 文件过大；`422` 契约或导入校验失败（含结构化 `issues`）；`503` 可选引擎不可用。

---

## 9. 上线前检查清单

| 检查项 | 通过标准 |
| :--- | :--- |
| 服务可用 | `start-layout.bat` 正常启动，`/api/health` 返回健康，前端可打开 |
| 基准零污染 | 基准案例 9 份 JSON 的 SHA-256 与回归前一致；`output/` 无异常新增 |
| 回归全绿 | 后端 `pytest` 全通过、`ruff` 全绿；前端 `tsc` 0 error、`vitest` 全通过、`build` 成功 |
| 只读保护 | 对只读基准保存返回 `403`；克隆 / 导入 / 采纳均落在工作区 |
| 草稿标记 | 新建 / 克隆 / 导入 / 采纳产生的情景均为 `candidate_not_approved` + 推演建议 |
| 数据接入 | Excel 预检能逐行中文报错且零落盘；CDM_UNS 覆盖率报告可读；底图两点校准可用 |
| DXF 通道 | 引擎可用；单位必填校验生效；预检 `error` 阻断落盘；业务视角无内部 ID / 英文码泄漏 |
| 画布一致性 | 非矩形厂房轮廓与网格裁剪正确；底图与几何对齐；KPI 基线未被误标 |
| 寻优与推演 | 任务可提交 / 取消 / 采纳；敏感性与拥堵不修改当前情景 |
| 治理闭环 | 必答项可逐条签认；stale 横幅可触发重新审查 |
| 导出物 | HTML 报告可离线打开；SVG、回执 JSON、摘要文本可取回 |
| 隔离与清理 | 演练使用 `LAYOUT_WORKSPACES_DIR` / `LAYOUT_DB_PATH`；结束后进程与临时目录已清理 |

---

## 10. 复杂算例：多跨机加—总装—仓储联合车间（`bm_mfg_wh_02`）

> **案例包路径**：`cases/benchmarks/bm_mfg_wh_02/`（只读基准，13 份文件）
> **数据性质**：`synthetic_demo` 合成演示数据，不代表任何真实工厂；本章全部读数均由本仓库引擎实算得到，可用 10.7 节命令复算。

### 10.1 为什么要有这个算例

第 1–9 章引用的 `bm_mfg_wh_01` 是 40 m × 24 m、少量工位与十几条流线的「口径验证型」小算例：它用来证明每一条指标公式、每一类违约、每一道门控算得对，但不足以回答「真实车间长什么样」。

`bm_mfg_wh_02` 按机加—总装—仓储联合车间的常见形态构造，用于验证**大算例下的自动寻路、通道效率、搬运工时、年化成本与排名门控**是否依然稳定：

- **多跨厂房 + 十字路口打断**：96 m × 60 m 的 L 形厂房（右上角 24 m × 16 m 缺口为办公与公用工程，不在车间内），4 条横通道 + 5 条纵通道 + 1 条检验洁净室内通道；
- **限宽限高门洞**：H2 主通道在 x = 39 m 处被防火墙隔断，只留 2.0 m 宽、2.4 m 限高的门洞，叉车无法通行；
- **单行环线**：V3 跨间通道北向单行、V4 南向单行，构成逆时针环线；
- **封闭与禁行**：V2 中段被安全护栏封闭；北侧总装区通道 H4 与洁净室内通道叉车禁入；化学品暂存区为不可穿越的禁行区；
- **洁净室门禁**：三坐标检验区被洁净室墙包围，只有东西两处门洞可进出；
- **规模**：60 个工位、120 条流线、8 条净距规则、14 条区域观测。

### 10.2 数据规模一览

| 对象 | 数量 | 说明 |
| :--- | :---: | :--- |
| 厂房 | 1 | 96 m × 60 m L 形多边形，逆时针 6 顶点 |
| 工位（`ManufacturingRole`） | 60 | 收货月台 3、原料货架 6、粗加工 CNC 8、精加工 CNC 8、清洗热处理 4、三坐标检验 4、线边缓存 4、总装工位 10、包装线 4、成品货架 6、发货月台 3 |
| 流线（`MaterialFlowSpec`） | 120 | 工艺路线流 68、起止频次流 40、主观关系流 12 |
| 物料（`MaterialDefinition`） | 7 | 铝毛坯 / 铝壳体半成品 / 钢毛坯 / 钢轴半成品 / A 型壳体成品 / B 型轴成品 / 包装材料包 |
| 搬运设备（`HandlingEquipmentProfile`） | 4 | 3 吨电动叉车、1 吨潜伏式 AGV、手动液压搬运车、人工手推周转车 |
| 净距规则（`SpatialConstraintRule`） | 8 | 污染隔离 2、安全隔离 2、消防 2、工艺邻近 1、防振 1 |
| 区域观测（`ZoneObservation`） | 14 | 12 条负荷率 + 2 条拥堵车次 |
| 评估者（`EvaluatorProfile`） | 3 | 精益规划主管 3.0、质量经理 2.5、仓储主管 2.0 |
| 物理资产 / 工序 / 工艺路线 | 12 / 8 / 3 | 12 台设备绑定到代表性工位；3 条 BOP 路线覆盖 8 道工序 |
| 规范关系（`canonicalRelations`） | 71 | 资产绑定 12、工序包含 15、规则—工位 16、观测—工位 14、评估者署名 14 |
| 未批准假设（`assumptions.json`） | 3 | 搬迁投资 26 万元、尖峰系数 1.3、需求放大 1.15 |
| 通道节点 / 边 | 84 / 94 | s01 基线；s02 为 86 / 97（打通 V2），s03 为 84 / 90（切断 H1 东段） |
| 障碍物 | 16 | 防火墙 2、洁净室墙 6、立柱 6、禁行区 1、安全护栏 1（s02 拆除护栏后为 15） |

![bm_mfg_wh_02 现状基线平面示意图（脚本按案例 JSON 绘制，非软件实测截图）](figures/bm_mfg_wh_02/s01_baseline.png)

### 10.3 三种流线建模方法在算例中的落地

| 建模方法 | 条数 | 在算例中的样子 | 强度口径 |
| :--- | :---: | :--- | :--- |
| 工艺路线流（`process_routing`） | 68 | 收货入库 6、毛坯出库 8、粗加工入缓存 4、缓存配送 8、钢轴直通 4、精加工转清洗 8、清洗送检 4、检验放行 10、总装下线 4、成品入库 6、成品发货 6 | 周期物料量 × 工艺系数 ÷ 单次装载量 |
| 起止频次流（`from_to_trip`） | 40 | 空托盘回流 8、空料箱回流 4、废料箱外运 4、刀具配送 4、检具往返 4、包装材料补给 4、备件配送 4、成品抽检 4、辅料配送 4 | 直接给周期车次 |
| 主观关系流（`subjective_opinion`） | 12 | 3 位评估者对 12 组工位对打 A / E / I / O 等级 | 按评估者权重归一化加权 |

**搬运方式与批量如何影响频次和成本**（本算例刻意拉开差距）：以 3600 件/日的铝毛坯为例，按公式折算，叉车单次 24 件 → 150 车次/日，AGV 单次 10 件 → 360 车次/日，手推车单次 4 件 → 900 车次/日（以上为口径示意，非某一条流线的实际值）。设备不仅决定单次耗时（装卸 70 s / 45 s / 50 s / 40 s），还决定**能不能走某条通道**：叉车净宽 2.8 m、净高 2.8 m，会被 2.0 m 宽、2.4 m 限高的门洞挡在外面。

### 10.4 通道网与现实约束

| 约束 | 现状（s01） | 对自动寻路的影响 |
| :--- | :--- | :--- |
| H2 防火墙门洞 | 2.0 m 宽 / 2.4 m 限高 / 仅手动车、搬运车、AGV | 叉车跨中段必须绕行 H1 或 H3 |
| V2 跨间通道中段 | 被安全护栏封闭（无通道边） | 中部南北向只能走 V3 / V4 |
| V3 / V4 中段 | V3 北向单行、V4 南向单行 | 逆时针环线，反向需绕行 |
| H4 总装区通道 | 2.6 m 宽 / 2.4 m 限高 / 叉车禁入 | 总装区只能轻型设备进出，空托盘回流必须用搬运车 |
| 检验洁净室门洞 | 1.8 m 宽 / 2.2 m 限高，仅轻型设备 | 检验区唯一出入口，s01 日均 512 车次，是全厂最窄的高负荷瓶颈 |
| 化学品暂存禁行区 | 13 m × 3 m 不可穿越 | 阻断穿越，绕行 |
| 厂房立柱 | 6 根 0.8 m × 0.8 m | 不可穿越，端口接入段不得穿过 |

### 10.5 三情景与实算读数

| 情景 | 类型 | 变更内容 |
| :--- | :--- | :--- |
| `s01_baseline` | 基线（已批准现状） | 现状布局：总装 10 工位在北侧西跨；门洞限宽、护栏封闭、单行环线 |
| `s02_improved` | 候选（未批准推演） | 总装 10 工位东迁至清洗—包装之间、2 台清洗设备南移；H2 门洞扩至 4.0 m 全模式；V2 打通；V3 / V4 改双向；洁净室门洞扩至 2.6 m |
| `s03_fault_injection` | 负例门控验证 | 原料货架 03 下移与 01 重叠 4.0 m²；H1 东段接入边整体切断 |

| 指标（每周期 = 1 日） | s01_baseline | s02_improved | s03_fault_injection |
| :--- | :---: | :---: | :---: |
| 工艺路线流 实际搬运总距离 | 108 434.85 m | 98 687.63 m（−8.99%） | 104 609.85 m |
| 工艺路线流 欧氏直线总距离 | 61 062.04 m | 55 299.12 m（−9.44%） | 58 417.17 m |
| 工艺路线流 通道效率（欧氏 ÷ 实际） | 56.31% | 56.03% | 55.84% |
| 起止频次流 实际 / 欧氏 | 12 195.93 / 9 043.95 m | 12 786.13 / 9 905.35 m（实际 +4.84%） | 12 211.93 / 9 061.18 m |
| 主观关系流 实际 / 欧氏（权重·m） | 4 584.80 / 2 919.21 | 3 409.63 / 2 003.53 | 4 376.68 / 2 836.52 |
| 搬运工时（叉车 / AGV / 搬运车 / 手推车） | 30.05 / 16.41 / 9.19 / 17.70 h | 29.97 / 15.42 / 9.35 / 16.05 h | 27.73 / 16.41 / 9.19 / 17.70 h |
| 需求台数（叉车 / AGV / 搬运车 / 手推车） | 5 / 3 / 2 / 3 台 | 5 / 3 / 2 / 3 台 | 5 / 3 / 2 / 3 台 |
| 年化运行成本 | 1 378 021.23 元 | 1 345 140.52 元（−2.39%） | 1 314 931.79 元（口径不完整） |
| 硬约束违约 | 2 | 0 | 3 |
| 预警违约 | 1 | 0 | 1 |
| 不可达流线 | 0 | 0 | 7 |
| 排名资格 | ✗（硬违约 2） | ✓（排名 100） | ✗（硬违约 3 + 不可达 7） |
| 回收期 | — | 7.91 年 | 置空 |

![bm_mfg_wh_02 改进方案平面示意图（脚本按案例 JSON 绘制，非软件实测截图）](figures/bm_mfg_wh_02/s02_improved.png)

**s01 的 3 条违约**（全部由净距规则触发）：

1. 清洗热处理区 ↔ 三坐标检验区：实测净距 6.00 m，低于污染隔离要求 8.00 m（硬约束）；
2. 总装工位 ↔ 包装线：实测净距 57.46 m，超过工艺邻近带上限 30.00 m（硬约束）；
3. 总装工位 ↔ 原料货架：实测净距 5.70 m，低于安全隔离要求 10.00 m（预警）。

**s03 的门控表现**：除上述 3 条外，原料货架 01 与 03 外轮廓重叠 4.00 m² 被判为硬违约；H1 东段被切断后，6 条成品发货流线（`flow-pr-63` ~ `flow-pr-68`）与 1 条主观关系流线（`flow-su-08`）不可达，原因码均为 `NO_AISLE_ACCESS`。存在不可达流线时，工时与年化成本口径不完整，系统按规则把年度节约与回收期一律置空，而不是给出一个「看起来更便宜」的错误数字。

![bm_mfg_wh_02 负例注入平面示意图（脚本按案例 JSON 绘制，非软件实测截图）](figures/bm_mfg_wh_02/s03_fault_injection.png)

### 10.6 这些读数怎么解读

**通道效率 ≈ 56% 说明什么。** 通道效率 = 欧氏直线距离 ÷ 实际搬运距离，56% 意味着实际搬运距离约为直线距离的 1.78 倍。s02 把工位搬到更近的位置、把门洞打开、把 V2 打通之后，这个比值几乎没变（56.31% → 56.03%）——因为绕行主要来自**通道网结构**（厂房形状、洁净室围墙、限宽门洞），而不是工位摆在哪里。**只搬工位不改通道，缩短的是总距离；只有改通道网，才能改善绕行系数。**

**总距离降了，成本为什么只降 2.39%。** 搬运工时 = 装卸固定时间 + 行驶时间。本算例里叉车单次装卸 70 s、AGV 45 s，占单次耗时的大头；缩短行驶距离只压缩后半段。所以 s02 工艺流距离降了 8.99%，年化成本只降 2.39%（约 3.29 万元/年），对应 26 万元搬迁投资的回收期是 7.91 年。**真正的杠杆是批量与频次**——把单次装载量从 10 件提到 15 件，车次直接少三分之一，固定装卸时间随之下降。

**s02 并不是所有指标都变好。** 工艺路线流 −8.99%，但起止频次流 +4.84%：总装东迁之后，空托盘回流（总装 → 原料货架）的路变远了。这类「一头近一头远」的权衡，只有把三类流线分开看才看得出来，合成一个总数会被掩盖。

**s01 为什么不能排名。** 排名资格要求硬约束违约 0 且不可达 0。s01 有 2 条硬违约（污染隔离、工艺邻近），所以不参与排名；s02 是三个情景里唯一合格的方案，排名 100。s03 则同时踩中硬违约与不可达两道门。

**通道负荷的瓶颈在哪。** s01 全厂最忙的边是 V1 南段（12, 6）→（12, 22），日均 1025 车次；最窄的高负荷瓶颈是洁净室西门（1.8 m 宽，512 车次/日）。s02 中检验 → 总装的 AGV 流线改走洁净室东门后，西门负荷降到 392.5 车次/日。

### 10.7 在工作台与命令行里怎么用

1. 启动服务后，在案例下拉中选择 **`bm_mfg_wh_02`**（带 🔒 的是只读基准），再选择情景 `s01_baseline` / `s02_improved` / `s03_fault_injection`；
2. **平面布局画布**：查看 L 形厂房、洁净室围墙、门洞与单行通道；试着拖动一个工位，观察寻路与 KPI 的实时变化（只读基准不允许保存，会返回 `403 FORBIDDEN_READONLY_BENCHMARK`）；
3. **流线与热力分析**：按三类流线切换，查看欧氏与实际距离、通道效率与通道负荷；点选某条流线可全画布聚光灯高亮它的实际路径；
4. **多方案对比**：把三个情景放在一起看排名资格、距离、成本与回收期；s03 会明确显示「不可达 7 条、成本口径不完整」；
5. **克隆为草稿**后再改：克隆会把 `views/` 下全部视图（含 `solver_opt.json`、`heatmap_viz.json`）一并复制到工作区，新草稿自动标记为「候选未批准 · 推演建议」；
6. `s02_improved` 自带 `solver_opt.json`（可移动工位 12 个、候选槽位 12 个、旋转 0° / 180°、目标权重 TVD 1.0 / 工时 10.0 / 交叉 2.0 / 搬迁惩罚 0.1），可在**自动排布寻优**页签直接发起任务。

命令行复算（Python 固定 `C:\Users\吴一帆\AppData\Local\Programs\Python\Python312\python.exe`，`PYTHONPATH=C:\AI\Layout`）：

```powershell
python scripts/layout_cli.py validate --case cases/benchmarks/bm_mfg_wh_02
python scripts/layout_cli.py calculate --case cases/benchmarks/bm_mfg_wh_02 --scenario s02_improved
python scripts/layout_cli.py compare --case cases/benchmarks/bm_mfg_wh_02 --out output/bm_mfg_wh_02
```

`validate` 会依次执行 19 份 Schema 校验、5 类主锚点 / 视图隔离检查与规范关系门禁；本算例已实跑通过（0 issue）。

### 10.8 边界与后续

- 本算例为 `synthetic_demo` 合成演示数据，**不代表任何真实工厂**，不可作为生产放行依据；
- 60 工位 / 120 条流线规模下的**画布渲染与寻路耗时未做浏览器实测**（本轮交付口径为数据 + 手册章节），后续如需实测可按第 2 章的隔离运行方式复跑；
- `s02_improved` 的 `solver_opt.json` 只给出可移动集合与候选槽位，**本轮未发起寻优任务**，因此没有候选排布结果；
- 搬迁投资 26 万元、尖峰系数 1.3、需求放大 1.15 均为 `candidate_not_approved` 假设，需由工程与计划部门确认后替换，回收期会随之变化；
- 案例包与 `bm_mfg_wh_01` 一样随仓库冻结，**运行时严禁写入**；如需修改请先克隆到工作区。

---

## 附录 A. 配图索引

| 相对路径（相对 `docs/`） | 内容 | 来源留档 |
| :--- | :--- | :--- |
| `evidence/stage2-shots/01-s01-baseline-canvas.png` | 基准案例画布首屏 | `stage2-verification.md` |
| `evidence/stage2-shots/02-help-dialog.png` | 快捷键说明弹窗 | 同上 |
| `evidence/stage2-shots/04-diag-drawer.png` | 诊断抽屉 | 同上 |
| `evidence/stage2-shots/05-layer-popover-heatmap.png` | 图层浮层与热力圆点 | 同上 |
| `evidence/stage2-shots/07-clone-dialog.png` | 克隆为草稿对话框 | 同上 |
| `evidence/stage2-shots/09-edge-context-menu.png` | 画布右键菜单 | 同上 |
| `evidence/stage2-shots/11-drag-preview.png` | 拖拽实时预览 | 同上 |
| `evidence/stage2-shots/12-delete-confirm-dialog.png` | 删除确认弹窗 | 同上 |
| `evidence/stage2-shots/17-s03-fault-canvas.png` | 故障注入情景画布 | 同上 |
| `evidence/stage2-shots/19-page-flows.png` | 流线与热力分析页 | 同上 |
| `evidence/stage2-shots/20-page-ledger.png` | 基础数据台账页 | 同上 |
| `evidence/stage2-shots/21-page-compare.png` | 多方案对比页 | 同上 |
| `evidence/stage2-shots/22-page-governance.png` | 治理审查页 | 同上 |
| `evidence/stage2-shots/38-no-go-zone-placed.png` | 放置禁行区后的画布 | 同上 |
| `evidence/stage2-shots/41-export-menu.png` | 顶栏导出菜单 | 同上 |
| `evidence/stage3b-shots/02-optimize-candidates-1.png` | 寻优候选列表 | `stage3-verification.md` |
| `evidence/stage3b-shots/06-sensitivity-volume-sweep.png` | 敏感性扫表 | 同上 |
| `evidence/stage3b-shots/10-congestion-baseline-1.png` | 高峰拥堵推演 | 同上 |
| `evidence/stage3b-shots/13-governance-review-created-1.png` | 治理审查结果 | 同上 |
| `evidence/stage3b-shots/14-governance-ack-dialog.png` | 逐条签认弹窗 | 同上 |
| `evidence/stage3b-shots/17-governance-stale-banner.png` | 审查过期横幅 | 同上 |
| `evidence/stage4a-shots/01-new-case-canvas.png` | 新建空白案例画布 | `stage4a-verification.md` |
| `evidence/stage4a-shots/02-import-wrong-preview.png` | Excel 预检错误清单 | 同上 |
| `evidence/stage4a-shots/03-import-valid-preview.png` | Excel 预检通过 | 同上 |
| `evidence/stage4a-shots/05-cdm-preview.png` | CDM_UNS 导入预览 | 同上 |
| `evidence/stage4a-shots/07-floorplan-calibrated.png` | 底图两点校准完成 | 同上 |
| `evidence/stage4a-shots/11-edge-panel-edited.png` | 走廊边属性编辑 | 同上 |
| `evidence/stage4b-shots/01-optimize-gurobi-badge.png` | Gurobi 状态标识 | `stage4b-verification.md` |
| `evidence/stage4b-shots/03-s02-gurobi-result.png` | Gurobi 结果与间隙 | 同上 |
| `evidence/stage4b-shots/07-import-preview.png` | Hexaly 回传预检 | 同上 |
| `evidence/stage4c-shots/01-dialog-opened.png` | DXF 向导打开 | `stage4c-verification.md` |
| `evidence/stage4c-shots/02-layers.png` | DXF 图层统计表 | 同上 |
| `evidence/stage4c-shots/02a-crlf-empty-layers-hint.png` | 读不到图层的中文提示 | 同上 |
| `evidence/stage4c-shots/03-mapping.png` | 刚体对齐与图层映射 | 同上 |
| `evidence/stage4c-shots/04-preview-business.png` | 预检（业务视角） | 同上 |
| `evidence/stage4c-shots/05-canvas-after-adopt.png` | 采纳后画布（非矩形厂房 + 底图） | 同上 |
| `evidence/stage4c-shots/07-saved-mapping-applied.png` | 已保存映射读回 | 同上 |
| `evidence/stage4c-shots/08-preview-engineering.png` | 预检（工程视角原文） | 同上 |
| `evidence/stage4c2-shots/01-flows-split-initial.png` | 分栏初始态 | `stage4c2-verification.md` |
| `evidence/stage4c2-shots/02-heat-rank1-spotlight.png` | 全画布聚光灯 | 同上 |
| `evidence/stage4c2-shots/09-splitter-dragged-left.png` | 分隔条拖拽后 | 同上 |
| `figures/bm_mfg_wh_02/s01_baseline.png` | 复杂算例现状基线平面示意图 | 脚本按案例 JSON 绘制（非实测截图） |
| `figures/bm_mfg_wh_02/s02_improved.png` | 复杂算例改进方案平面示意图 | 同上 |
| `figures/bm_mfg_wh_02/s03_fault_injection.png` | 复杂算例负例注入平面示意图 | 同上 |

> 本手册新增 `docs/Layout-manual.md` 与 `docs/figures/bm_mfg_wh_02/`（3 张脚本绘制示意图），配套新增只读基准案例 `cases/benchmarks/bm_mfg_wh_02/`；未修改仓库内任何既有代码或文档，其余配图全部为既有留档实测截图。
