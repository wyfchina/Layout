# 指标与寻路计算规范

> **文档状态**：`v0.1 架构设计基线（阶段 0 交付物，待业务评审冻结）`  
> **适用范围**：`c:\AI\Layout` 制造车间与仓储设施布局规划平台  
> **配套文档**：[主数据契约与外挂视图设计](data-contract-and-views.md)  
> **验证范围说明**：本文档 §2 对原版 `Layout-iQ.exe`（v1.1.0.0，2026/12/20 构建）的核查基于静态 IL 字节码提取（未运行原程序）并交叉对照 `docs/pdf/Layout_iQ_User_Guide.pdf` 与 `docs/pdf/Layout_iQ_Tutorial.pdf`；§3–§6 属于新版本确定性计算与治理架构设计规范。

---

## 1. 统一计量单位、评价周期与坐标系规范

同一案例包内强制采用**单一计量基准、单一评价周期与单一物理工程坐标系**，杜绝多套口径并存迫使用户或调用方心算换算。

### 1.1 计量单位与周期基准
- **内部权威计算单位（SI 国际单位制）**：长度 `m`、面积 `m²`、时间 `s`（报表汇总可换算为 `h`）、速度 `m/s`、质量 `kg`、角度 `deg`（逆时针为正）。
- **导入一次性换算**：源数据若采用 `mm`、`ft` 或 `in`，在解析器层按 `case.yaml` 声明的系数一次性换算为 `m`，并在原始记录旁保留 `sourceUnit` 供审计追溯；计算引擎内部不处理混合单位。
- **单一评价周期**：`case.yaml` 显式声明唯一的 `evaluationPeriod`（如 `per_shift`、`per_day`、`per_month` 或 `per_year`）及单周期可用工作小时数 `periodWorkHours`。产品产量、起止搬运频次、搬运工时与通道负荷均对齐到此周期。

### 1.2 三层坐标系显式映射

| 坐标系层级 | 原点与坐标轴方向 | 角度正方向 | 职责与变换关系 |
| :--- | :--- | :--- | :--- |
| **物理工程世界坐标系（权威基准）** | 厂房左下角为 $(0,0,0)$；$+X$ 向东（右）、$+Y$ 向北（上）、$+Z$ 向上；单位 `m` | 逆时针为正 | **一切距离、净距、寻路、碰撞校验与求解计算均在此坐标系执行** |
| **Web 2D Canvas 视图坐标系** | 画布左上角为 $(0,0)$；$+X$ 向右、$+Y$ 向下；单位 `px` | 顺时针（仅渲染） | 通过仿射映射 $x_c = s \cdot x_w + t_x$，$y_c = H - s \cdot y_w + t_y$ 从世界坐标投影（$s$ 为缩放像素/米，$H$ 为画布高度像素） |
| **Blender 3D 导出坐标系（预留）** | 与世界坐标系一致（右手系 Z-up）；单位 `m` | 绕 $+Z$ 逆时针为正 | 直接映射 $(X_b, Y_b, Z_b) = (x_w, y_w, z_{\text{elevation}})$，旋转角 $+\theta$，无镜像偏差 |

---

## 2. 原版 `Layout-iQ` 核心算式 IL 实证核查

> **实证证据索引**（静态只读分析 `C:\temp\样例\Layout-iQ\Layout_iQ.exe`）：  
> - `ev_d2848f49bcace87688390e25d51f3ba6b6b13e5bcc68e88cb2460e8e809879a0`（`ProcessRoutingsTabPanel`、`GenerateReports`、`Reports.Report`、`HeatMapCommonMethod`）  
> - `ev_0e85948940c8455d2e3001afe4657754ec6cab14a450c116ca24e20935a2e9d0`（`DiagramState`）

下表汇总从原版 IL 字节码逐条核验出的 9 项核心计算规则，并标明与随附手册描述是否一致。

| 序号 | 计算项 | 原版定位类::方法 | IL 实证公式与边界规则 | 与手册一致性核查 |
| :---: | :--- | :--- | :--- | :--- |
| 1 | 工艺路线单条搬运强度 | `ProcessRoutingsTabPanel::RC__ComputeRoutingScorePerSelectedProduct`、`DiagramState::RCB__AccessLayout_InitEuclidSegmentTable__ProcessRouting` | $\text{Score}_r = \frac{\text{QuantityProduced}_p \times \text{FlowFactor}_r}{\text{UnitLoad}_r}$；若产量、流量系数或单位载量任意一项 $\le 0$，则跳过该行 | 一致；**另已确认：`PR_Devices` 中的速度、装卸时间、人工、能耗与 `Effectiveness` 字段均未参与原版 `Score` 或 `TVD` 计算** |
| 2 | 起止频次强度 | `DiagramState::RCB__AccessLayout_InitEuclidSegmentTable__FromToTrip` | 直接读取单向 `FT_Trips.Score` 作为该起止对流量强度 | 一致 |
| 3 | 主观关系强度 | `DiagramState::RCB__SubjectiveStrength__Score`、`RSU__GetSubjectiveStrengthFromScoreReason`、`RCB__AccessLayout_InitEuclidSegmentTable__Subjective` | 字母默认映射：`A=5, E=4, I=3, O=2, U=1, X=0`（运行时优先查 `SU_Scores.SubScore`；值为 `0` 则跳过不生成连线）。单条强度：$\text{Score}_{k,p,i\to j} = W_{\text{prod},p} \times W_{\text{person},k} \times \text{SubScore}$ | **发现偏差**：手册第 24 页称“乘以人员权重后除以总人员权重得加权平均”，但 IL 字节码（`IL_0306–IL_0310`）**未执行除以总人员权重**；且 `ProductWeight < 1` 或 `PersonWeight == 0` 直接跳过 |
| 4 | 欧氏直线距离 | `DiagramState::RCc__Distance_Calculate_FromToPosition` | $d_{\text{euclid}} = \sqrt{(x_1 - x_2)^2 + (y_1 - y_2)^2}$；任意坐标 $\le -1$（未放置于画布）则返回 `0` | 一致；仅按工位**中心点**算距 |
| 5 | 总搬运距离（TVD） | `Reports.Report::RC__CalculateActualTravelDistance__FromToLocationId`、`GenerateReports::RC__CalculateTravelDistance__FromToIdx`、`DiagramState::RCc__TravelDistance_*` | $\text{TVD}_{\text{euclid}} = \sum_e \text{Score}_e \cdot d_{\text{euclid}}(u_e, v_e)$；$\text{TVD}_{\text{actual}} = \sum_e \sum_{s \in S(e)} \text{Score}_e \cdot d_{\text{euclid}}(s.\text{from}, s.\text{to})$（分别针对 `Pr` / `Ft` / `Su` 产出 6 组指标） | 基础定义一致；同键重复累加处存在下述缺陷（见 §2.1） |
| 6 | 通道效率（`Aisle Effectiveness`） | `DiagramState::RCL__Layout_TravelDistance__Display`、`GenerateReports::R__CalculateEffectiveness` | $\text{AisleEffectiveness}(\%) = \frac{\text{TVD}_{\text{euclid}}}{\text{TVD}_{\text{actual}}} \times 100\%$（`TVD_actual > 0` 时计算，格式化保留 2 位小数 `f2`） | 一致 |
| 7 | 多方案对比排名得分（`Compare Rank`） | `GenerateReports::R__CalculateCompareRank` | 按 `TvdActual* ASC` 升序排列，取最小值为 $\text{TVD}_{\text{best}}$，各方案得分为 $\frac{\text{TVD}_{\text{best}}}{\text{TVD}_{\text{current}}} \times 100\%$（`f2`） | 一致 |
| 8 | 连线粗细与颜色分档 | `DiagramState::RCc__LinkWidth_Calculate__Score_MaxScore`、`RCc__LinkColor_Calculate__ScoreAndMaxScore` | 线宽：$\text{MaxLineThickness} \times \frac{\text{Score}}{\text{MaxScore}}$（若配置为 0 则默认置 `10`）。颜色 4 档按严格四分位划分：$\le 25\%$（档 1）、$(25\%, 50\%]$（档 2）、$(50\%, 75\%]$（档 3）、$> 75\%$（档 4） | 一致（源码级补齐） |
| 9 | 热力图数值舍入 | `HeatMapCommonMethod::Round` | `System.Math.Round(Value, 2)`（银行家舍入至 2 位小数） | 一致（源码级补齐） |

### 2.1 原版已识别的 4 项计算缺陷 / 局限及新版修正口径

下表列出核查出的原版计算问题以及本项目新版本的确定性修正策略。

| 问题项 | 原版表现（IL / 手册依据） | 新版修正策略 |
| :--- | :--- | :--- |
| **同键路线重复累加 Bug** | 在 `RCB__InitLayout_UpdateEuclidSegmentTable__ProductId_2Id_Score` 与 `__PeopleId_ProductId_2LocId_Score` 中，当同一产品（或同一人+产品）存在多条同起止工位记录时，代码先将新旧 `Score` 相加得到累计值，再把**累计后的总 `Score`** 传给 `RCc__TravelDistance_Euclidian_CalculateAndUpdate_2IdxAndScore` 做加法，导致前一条距离被重复累加 | 强制实行**两阶段纯函数计算**：先按主键聚合所有流线边权，再单次遍历聚合边计算直线与实际总搬运距离 |
| **主观评分未归一化** | 手册声称按总人员权重归一化，但 IL 实际直接累加 `ProductWeight × PersonWeight × SubScore` | 默认采用**规范加权平均模式**（除以参与有效评估的人员权重之和），同时保留可选开关 `subjectiveMode: "legacy_unnormalized"` 仅用于历史项目对标 |
| **仅按中心点算距与安全间距** | 直线路径、实际路径和最小间距全部只取工位中心点坐标，大型产线/立库/月台会产生系统性失真 | 默认支持**出/入口 I/O 端口锚点**算距（未配置端口自动回退中心点）与**多边形外轮廓净距（Edge-to-Edge）**校验，并兼容 `center_to_center` 口径 |
| **设备性能与成本字段闲置** | `PR_Devices` 存储了速度、装卸时间、人工、能耗与效率系数，但未纳入任何评价指标 | 新版将其完整纳入搬运工时、理论设备台数、年化运行成本与简单回收期计算（见 §3.3） |

---

## 3. 制造车间 / 仓储新版本指标体系（确定性计算规范）

> 架构红线：以下全部指标均由 `engine/` 中的确定性程序计算并出具结构化计算回执，**严禁交由大模型估算或心算**。

### 3.1 搬运强度与聚合规则

- **工艺路线流（`process_routing`）**：对每条记录 $r$（关联产品 $p$、搬运设备型号 $m$）：
  $$F^{\text{PR}}_r = \frac{Q_p \cdot \alpha_r}{U_r}$$
  其中 $Q_p$ 为该产品在统一评价周期内的计划产量，$\alpha_r > 0$ 为流量系数（分流比例或拆件倍数），$U_r > 0$ 为单位载量（若记录未显式覆盖，则取关联 `HandlingEquipmentProfile.defaultUnitLoad`）。若 $Q_p \le 0$ 或 $\alpha_r \le 0$ 或 $U_r \le 0$，记录告警并跳过。
- **起止频次矩阵流（`from_to_trip`）**：直接取周期搬运车次/人次 $F^{\text{FT}}_r = \text{tripCountPerPeriod}_r$。
- **主观关系评分流（`subjective_opinion`）**：
  - 级别映射默认为 `A=5, E=4, I=3, O=2, U=1, X=0`（支持在案例配置中显式覆写数值表）。
  - `X`（不宜邻近）不产生搬运吸引力得分，自动提示或派生一条 `SpatialConstraintRule` 间距规则。
  - 默认归一化强度（针对工位无向对 $\{u,v\}$）：
    $$F^{\text{SU}}_{u,v} = \frac{\sum_{k \in K_{u,v}} W_{\text{person},k} \cdot \sum_{p \in P_{k,u,v}} W_{\text{prod},p} \cdot S_{k,p,u,v}}{\sum_{k \in K_{u,v}} W_{\text{person},k}}$$
    其中 $K_{u,v}$ 为对该工位对给出有效评分（`A–U`）且权重 $>0$ 的评估者集合。
- **单向（`uni`）与双向合并（`combined`）口径**：单向视图按有向键 `(fromRole, toRole, fromPort, toPort, equipmentProfile)` 保留明细；合并视图对无向工位对 $\{u, v\}$ 求和显示，但**搬运工时与设备负荷必须基于保留了设备型号的有向明细计算**，不得混淆不同设备速度。

### 3.2 几何距离、端口锚点与外轮廓净距

- 每个放置于画布的工位 $i$，由其局部多边形轮廓经绕局部原点逆时针旋转 $\theta_i$ 再平移 $(x_i, y_i)$ 得到世界坐标多边形 $P_i$。
- **直线距离（欧氏参考值）**：
  $$d_{\text{euclid}}(u, v) = \|p_{u,\text{out}} - p_{v,\text{in}}\|_2$$
  其中 $p_{u,\text{out}}$、$p_{v,\text{in}}$ 为流线绑定的出/入口端口世界坐标；未绑定端口时自动回退至 $P_u$、$P_v$ 的几何中心。
- **外轮廓净距（`edge_to_edge`）**：
  $$d_{\text{edge}}(P_i, P_j) = \min_{a \in P_i,\; b \in P_j} \|a - b\|_2$$
  当 $P_i$ 与 $P_j$ 存在重叠或交叉时，$d_{\text{edge}} = 0$，且额外触发**工位空间重叠硬违约**。
- **核心汇总指标**（分别按 `PR` / `FT` / `SU` 与总计输出）：
  - $\text{TVD}_{\text{euclid}} = \sum_r F_r \cdot d_{\text{euclid}}(r)$
  - $\text{TVD}_{\text{actual}} = \sum_{r \in \text{reachable}} F_r \cdot d_{\text{actual}}(r)$
  - $\text{AisleEffectiveness}(\%) = \frac{\text{TVD}_{\text{euclid, reachable}}}{\text{TVD}_{\text{actual, reachable}}} \times 100\%$（注意：当存在不可达断路流线时，**分子与分母必须仅对同一可达集合计算**，并同时显著列出不可达流线条数，防止分母失真）
  - $\text{CompareRank}(\%) = \frac{\min_{s \in S_{\text{ok}}} \text{TVD}_{\text{actual}}(s)}{\text{TVD}_{\text{actual}}(\text{curr})} \times 100\%$（仅对**硬约束违约为 0 且不可达流线为 0** 的合格方案集合 $S_{\text{ok}}$（`isEligibleForRanking = true`）取 $\min_s \text{TVD}_{\text{actual}}(s)$ 并计算得分；不合格方案不参与排名（`compareRankPrPct = None`），避免重叠或断路方案因距离虚小而干扰排名基准或出现超过 100% 的失真得分）

### 3.3 制造 / 仓储运营工时与经济指标

对于指定搬运设备型号 $m$（额定速度 $v_m$ m/s、装卸总时间 $t_{\text{pud},m}$ s、有效系数 $\eta_m \in (0, 1]$、可用台数 $N^{\text{avail}}_m$、单周期可用工作小时 $H_{\text{avail},m}$、目标最大负荷率 $\rho_{\text{target}}$ 默认 `0.85`）：

- **单次搬运耗时（秒）**：
  $$t_{\text{trip}}(r) = t_{\text{pud},m} + \frac{d_{\text{actual}}(r)}{v_m \cdot \eta_m}$$
- **周期总搬运工时（小时）**：
  $$H_m = \frac{1}{3600} \sum_{r \in R_m} F_r \cdot t_{\text{trip}}(r)$$
- **理论需求台数与负荷率**：
  $$N^{\text{req}}_m = \left\lceil \frac{H_m}{H_{\text{avail},m} \cdot \rho_{\text{target}}} \right\rceil, \qquad \rho_m = \frac{H_m}{N^{\text{avail}}_m \cdot H_{\text{avail},m}}$$
- **年化搬运运行成本**：
  $$C_{\text{opex}} = \sum_m H^{\text{yr}}_m \cdot (c_{\text{labor},m} + c_{\text{energy},m})$$
  （$H^{\text{yr}}_m$ 按 `case.yaml` 的年周期换算系数折算）
- **方案相对基线的搬迁投资简单回收期（年）**：
  $$\text{Payback}_{\text{yr}} = \begin{cases} \dfrac{\text{CAPEX}_{\text{relocation}}}{C_{\text{opex,base}} - C_{\text{opex,cand}}}, & \text{if } C_{\text{opex,base}} - C_{\text{opex,cand}} > 0 \\ \text{N/A（无正向年度节约）}, & \text{otherwise} \end{cases}$$
  其中 `CAPEX_relocation` 若为规划期估算值，必须存放在 `assumptions.json` 并标记为未批准假设。若基线方案或候选方案中任一方存在不可达断路流线（`unreachableFlows > 0`），其搬运工时与年化运行成本口径不完整，必须将 `annualOpexSaving`、`annualOpexDeltaPct` 与 `paybackYears` 一律置为 `None`（不得对外报告成本节约或回收期结论）。

### 3.4 通道拥堵、交叉冲突与热力图指标

- **单段通道边流量负荷**：统计周期内所有经过有向边 $e$（及其反向边，视单/双行而定）的总车次 $Q_e$ 与折算占道时间占比，对比 `des_sim.json` 或通道设计通行能力，识别负荷率 $\ge 85\%$（黄色逼近）与 $>100\%$（红色瓶颈）走廊。
- **动线交叉冲突计数**：在通道图顶点或几何线段交点处统计不同搬运模式（尤其是叉车/AGV 与人行流线）的交叉次数，以及同一对相邻工位间的逆流折返流量比例。
- **热力图汇总与方案差异视图**：沿用分段色带与圆点半径缩放（支持 `Round(v, 2)` 展示与线性/对数映射选项），并新增**方案差异热力图** $\Delta \text{HM}_i = \text{HM}^{\text{cand}}_i - \text{HM}^{\text{base}}_i$，直观呈现改造后的负荷转移区域。

---

## 4. 确定性自动避障寻路规范

自动避障寻路是替代原版“人工逐条拖折点绕墙”的核心工程能力，要求结果**物理合法、可解释、逐位可复现**。

### 4.1 空间障碍与通道骨架图抽象
- **不可穿越障碍集合**：厂房外边界、`obstacles`（承重墙、立柱、消防栓禁放区、洁净/防爆隔离墙、临时禁行区 `no_go_zone`），以及启用“不可穿行工位”时的其他工位占位多边形 $P_j$。
- **带权有向通道骨架图 $G = (V, E)$**：
  - 顶点 $V$：走廊交叉点、门洞中心、装卸停靠点、楼层电梯/升降机过渡节点。
  - 有向边 $e = (a \to b)$ 属性：长度 `lengthM`、净宽 `widthM`、限高 `heightLimitM`、允许通行模式 `allowedModes`（如 `["forklift", "agv", "manual_cart", "pedestrian"]`）、是否单向 `oneWay`、综合权重倍率 `costMultiplier`（默认 `1.0`，可用于坡度、减速带、拥堵惩罚或跨楼层电梯等待折算）。

### 4.2 两级寻路策略

1. **主策略（工业首选）：带权有向通道骨架图 + 端口正交接入 + A\***
   - **过滤可行子图 $G_m$**：对于设备型号 $m$ 的搬运流线，仅保留满足 $m.\text{transportMode} \in e.\text{allowedModes}$、$e.\text{widthM} \ge m.\text{clearanceWidthM}$、且（若配置限高）$e.\text{heightLimitM} \ge m.\text{clearanceHeightM}$ 的有向边。
   - **端口接入校验**：将起点端口 $p_{u,\text{out}}$ 与终点端口 $p_{v,\text{in}}$ 分别向 $G_m$ 中最近的可行边做正交投影（或连接至该边端点），并校验接入线段不穿过任何障碍墙体；接入段长度按欧氏距离计入实际路径。
   - **确定性最短路求解**：以 $c(e) = e.\text{lengthM} \times e.\text{costMultiplier}$ 为边权，欧氏距离为可采纳启发函数执行 A\*（当所有 `costMultiplier >= 1` 时保证最优；若允许 `<1` 奖励边则自动退化为 Dijkstra）。等价最短路径存在多条时，沿最优代价等值线选取**节点 ID 序列字典序最小**的路径（通过反向最短路 `dist_to_goal` 逐跳确定），确保跨平台逐位可复现且不受队列入队顺序影响。
2. **兜底策略（无预设通道图的开放车间）：障碍物膨胀网格 A\* / Theta\***
   - 当方案未绘制通道骨架时，可按设备半宽 $\frac{1}{2} \cdot m.\text{clearanceWidthM}$ 对墙体、立柱和工位占位执行几何膨胀，在自适应分辨率网格（例如默认 `0.25 m` 或 `0.5 m`）上执行 8 邻域 A\* 或 Theta\* 生成无碰撞折线路径，并支持用户一键将高频路径固化为通道骨架边进行精修。

### 4.3 混合可控模式与不可达显式阻断
- **必经途经点（`waypoints`）**：允许用户在 `views/layout_2d.json` 的 `flowOverrides` 中为指定流线锁定有序途经点，引擎按 `起点 → wp1 → wp2 → 终点` 分段调用寻路并拼接结果，兼顾自动化效率与管理制度要求（例如“必须走主干道”）。
- **严禁静默穿墙回退**：若某条流线在可行子图 $G_m$ 中不可达，引擎**严禁**用直线距离冒充实际路径。必须返回显式状态 `UNREACHABLE`，附带断路诊断原因枚举（`BLOCKED_BY_OBSTACLE` / `NO_AISLE_ACCESS` / `WIDTH_OR_HEIGHT_EXCEEDED` / `ONE_WAY_DEADLOCK` / `MODE_FORBIDDEN`），并在 KPI 卡与诊断抽屉高亮提示。

### 4.4 拖拽交互增量重算设计
- 前端拖拽单个工位期间（拖动过程节流展示），后端或计算工作线程**仅重算**：该工位端口的新通道接入点、起止点包含该工位的受影响流线最短路径、相关工位的净距约束检查，以及涉及通道边的负荷差分；不重算无关工位间路径，保障常规规模（≤ 200 工位、≤ 2,000 条流线）下交互流畅。

---

## 5. 自动布局寻优与轻量动态推演接口规范（阶段 3 预留）

### 5.1 两类确定性求解模型

下表界定阶段 3 拟接入的两类显式优化求解模式及其适用厂房条件。

| 求解模式 | 适用业务场景 | 决策变量与算法选型 | 核心硬约束 |
| :--- | :--- | :--- | :--- |
| **离散槽位指派（QAP / MIP）** | 既有车间或仓库改造：建筑柱网、主通道、电源/排风点位已固定，需将若干工位在候选槽位间重新对调 | 工位—槽位 0-1 指派变量；混合整数规划（如 OR-Tools CP-SAT / CBC）或带约束禁忌搜索 | 锁定工位不动、槽位面积/能力标签匹配、一对一互斥、最小安全净距硬约束 |
| **连续平面多约束排布** | 新建空厂房或大跨度车间：无预设固定槽位，需在建筑边界内自主生成坐标与朝向 | $(x_i, y_i, \theta_i)$，$\theta_i \in \{0^\circ, 90^\circ, 180^\circ, 270^\circ\}$；模拟退火 / 禁忌搜索 + 局部邻域交换与压缩 | 不越界、互不重叠、不侵入禁行区、满足最小净距、保持端口连通 |

- **多目标权重配置**（存于 `views/solver_opt.json`）：支持按权重组合最小化实际总搬运距离、总搬运工时、交叉冲突次数与（可选）搬迁工位数量惩罚。
- **异步限时与草稿隔离**：前端提交求解任务后返回 `jobId`，设定硬超时上限（如 `10s / 30s / 120s`）并支持取消与进度轮询。求解器输出 Top-N 候选方案必须强制标为 `authorityStatus: "candidate_not_approved"` 与 `temporalGroup: "projected_suggestion"`，严禁覆盖当前基线或正式方案。

### 5.2 敏感性扫表与轻量高峰拥堵推演
- **参数敏感性扫表**：支持批量复制假设副本（如产量 `0.8× / 1.0× / 1.2× / 1.5×`、主干道临时封闭、某型号叉车减配 1 台），调用确定性引擎输出各指标对比矩阵。
- **轻量动态拥堵估算**：基于 `views/des_sim.json` 中的班次尖峰系数与通道通行能力，估算高峰时段瓶颈走廊饱和度与等待风险；如需精确多车死锁或库内作业排队验证，后续通过独立离散事件仿真适配器扩展。

---

## 6. AI 治理边界、规则门控三段式表达与双层验证规范

### 6.1 Agent 工具链对照（业务视角 → 工程视角）

下表定义未来接入 AI 辅助与 Agent 编排时的职责切分。核心铁律：**数值计算、几何避障、硬约束判定与布局寻优完全归属确定性程序，大模型仅承担语义理解、参数映射建议、异常解读与质询组织。**

| 工具能力 | 业务视角（解决什么实际工作） | 工程视角（输入输出契约与边界） |
| :--- | :--- | :--- |
| **底图与单据抽取工具** | 把非标准 ERP/MES Excel、车间访谈笔记或 DXF/PDF 平面图整理成待确认的主数据与墙体/通道草图 | 确定性解析器（Excel/DXF）+ JSON Schema 校验；大模型仅输出字段映射建议、文本关系抽取与候选几何标注，结果强制标记 `candidate_not_approved` 并生成差异核对清单供人工确认 |
| **确定性寻路与指标计算工具** | 算出当前或候选方案的直线/实际搬运距离、通道效率、搬运工时、台数、成本、负荷与违约明细 | 只读无副作用纯函数封装（Python），返回带 `inputHashes` 的结构化计算回执；**严禁大模型估算或自行加减任何指标数字** |
| **布局寻优与敏感性工具** | 根据规划师提出的调整意图（如“拉近检验区与装配线、叉车和人行分离”），批量生成 3–5 套候选备选布局并完成产量波动测算 | 大模型将自然语言转成 `views/solver_opt.json` 受控参数白名单，调用显式求解器后台异步执行，输出草稿方案 ID 与对比表 |
| **规则合规与前提证伪工具** | 在评审冻结或导出报告前，逐条列出安全/消防/工艺红线违约点，并质疑方案可能漏掉的现场假设 | 确定性规则引擎执行硬约束判定；数据隔离、目标独立的对抗式审查代理生成质询清单，无权直接修改任何方案数据 |

### 6.2 四模块分权协作与强制门控

借鉴人机协同治理架构，AI 侧拆分为 4 个**数据隔离、目标独立**的专用模块，避免因共享记忆与目标冲突破坏审查力度：
1. **知识拓展**：检索制造/仓储典型布局模式、设备标准尺寸与通道安全规范参考。
2. **异常诊断**：基于计算回执定位折返动线、主通道交叉冲突、孤立工位与源数据异常（如单位错填、缺失载量）。
3. **规则合规（强制质询门控）**：逐项核查硬约束（最小净距、重叠、越界、限宽限高、人货混行、不可达流线）。
4. **对抗式前提证伪（强制质询门控）**：站在反方专门审视前提漏洞——例如是否漏算返工/废品/空托盘回流/备件补料动线、是否用月均产量掩盖了班次尖峰、是否忽视叉车转弯半径与设备检修通道。

**门控放行规则**：方案冻结为 `approved` 或导出正式评审报告前，必须通过“规则合规”与“对抗式前提证伪”门控检查。AI **仅拥有强制质询权（要求负责人逐条记录回应或签字豁免），不拥有商业决策硬否决权**，保障决策效率与人的实质担责。

### 6.3 面向业务用户的规则与门禁三段式表达示例

前台界面向车间与仓储业务人员呈现判定规则时，禁止输出布尔表达式、代码路径或规则编码，统一按「**什么时候触发 → 系统会做什么 → 现场怎么处理**」三段展开：

| 业务规则场景 | 什么时候触发 | 系统会做什么 | 现场怎么处理 |
| :--- | :--- | :--- | :--- |
| **工位最小安全净距不足** | 两个存在安全/防爆/噪音隔离要求的工位，其外轮廓边缘间距小于规定净距 | 在画布上用红色虚线与距离标注标出冲突边，并计入顶栏“硬约束违约”角标；导出正式评审稿前触发门控质询 | 调整其中任一工位位置或旋转朝向以满足净距；若现场确有防火墙等替代防护措施，由安全与工艺负责人记录豁免原因 |
| **通道限宽或人货混行冲突** | 某条叉车/AGV 流线被分配至净宽小于车辆安全通过宽度，或标记为“仅人行”的走廊 | 自动将该走廊标为不可通行并重新绕行；若无其他合法走廊，则将该流线标为“路径不可达”且不计入伪装直线距离 | 核对通道实测净宽或修改通行权限；在物理规划上拓宽主干道，或将人行路线与叉车通道拆分为独立骨架边 |
| **流线路径不可达（断路）** | 某条搬运流线的起点或终点被墙体/障碍完全封闭，或受单行道限制无法到达终点 | 拒绝静默穿墙画直线，在流线列表和画布上弹出断路提醒，并给出具体阻塞原因（如缺少门洞、单行道死锁） | 在平面图中补开门洞连接点、调整工位端口朝向或解除不必要的单行限制后重新自动寻路 |
| **高峰期通道或设备负荷超限** | 按当前班次尖峰系数折算后，某段主干道通行负荷或某类搬运设备工时超过目标上限（默认 85% 预警、100% 超限） | 在通道图与设备卡中按黄/红高亮显示瓶颈位置，并在诊断抽屉列出具体受影响的搬运流线清单 | 评估增加搬运设备/人员、调整高频上下游工位间距、错峰补料，或将部分货物流向分流至备用走廊 |

### 6.4 结构化计算回执与双层验证规范

每次执行计算后生成的确定性回执须包含：`receiptId`、`engineVersion`、`inputHashes`（分视图 SHA-256）、`metrics`（全量距离、效率、工时、台数、成本、冲突数）、`unreachableFlows`、`violations`、`computedAt`。

后续开发与上线须同时通过业务与工程双层验证：
- **业务侧验证**：
  - 构建至少 1 个独立原创的制造车间 + 仓储联合基准算例，人工逐段复算直线距离、绕墙过道距离、TVD、通道效率、单次搬运耗时与理论设备台数，确认结果与常识和手算一致。
  - 构建“问题布局”剧本（故意放入净距违约、穿墙死路、单行道死锁、漏算空托盘回流），确认规则合规与对抗式前提证伪门控能够稳定检出并给出可读的三段式说明。
- **工程侧验证**：
  - **确定性单元测试与黄金评测集**：覆盖 A\* tie-breaking 可复现性、原版同键重复累加 Bug 回归反例、主观评分归一化开关、净距多边形计算与零回退断路断言。
  - **数字一致性校验**：所有 AI 总结或报告文本中引用的距离、效率、工时、成本数值，必须与关联计算回执字段严格匹配，阻断大模型编造数值。
  - **越权与防篡改测试**：校验只读诊断、合规核查与前提证伪工具无法修改 `anchors.json` 或已批准基线方案，所有 AI 与求解器输出均停留在草稿态。
