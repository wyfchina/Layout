# 主数据契约与外挂视图设计

> **文档状态**：`v0.1 架构设计基线（阶段 0 交付物，待业务评审冻结）`  
> **适用范围**：`c:\AI\Layout` 制造车间与仓储设施布局规划平台  
> **配套文档**：[指标与寻路计算规范](metrics-and-routing-spec.md)  
> **参考原件**：`docs/pdf/Layout_iQ_User_Guide.pdf`、`docs/pdf/Layout_iQ_Tutorial.pdf`（只读外部资料）  
> **上位规范**：`C:\AI\CDM_UNS`（ISA-95 / IEC 62264 与 Draft 2020-12 契约规范）、`C:\AI\VSMTool\docs\ui-modernization-plan.md`（前端设计语言）

---

## 1. 设计目标、首期场景与标准对齐边界

本项目面向设施规划与精益改善场景，核心定位是把原版 `Layout-iQ` 的“手工拖图算分工具”升级为“**契约严谨、自动避障寻路、可接入显式求解器与分权 AI 治理**”的现代规划平台。

### 1.1 首期主力业务场景
首期聚焦**制造车间**与**仓储**：
- **制造车间**：离散装配工位、机加工单元、检验台、线边缓冲超市、工装存放区与产线物料配送路线。
- **仓储**：收发货月台、货架存储区、拆零拣选区、越库暂存区及叉车 / AGV / 人工拖车通道。

医疗建筑等其他行业仅保留概念兼容性（如工位、空间约束、主观邻接关系评分均保持领域无关命名），不在首期基准案例中展开。

### 1.2 标准与参考体系边界

下表界定了本项目与各外部标准、兄弟仓库及对标原版软件的采信与隔离边界。

| 外部参照 | 本项目采信内容 | 明确不引入 / 隔离边界 |
| :--- | :--- | :--- |
| **`CDM_UNS`（ISA-95 / IEC 62264）** | `BaseEntity` 与 `IdentityRef` 身份契约、时间态逻辑分组、JSON Schema Draft 2020-12、规范关系 5 条铁律、`ManufacturingRole` / `PhysicalAsset` / `BOPRoute` / `OperationDefinition` 对象语义，以及主锚点与专业外挂视图分离原则 | 不照搬高频 OT 传感采集帧、PLC/OPC UA 点位绑定、Sparkplug 协议及完整 AAS/AML XML 文档树 |
| **DIAMOND 参考映射** | 规划（`Planungsdaten`）→ 型号（`Typdaten`）→ 实例（`Instanzdaten`）三层资产划分；`Technischer Platz`（稳定技术位置与实体设备解耦） | 不引入 EPLAN 电气端子（ECAD）与暖通/给排水管网（TGA）建模 |
| **`Anylo` 仓库** | 仅借鉴根目录工程分层约定（`docs/`、`cases/`、`data/`、`engine/`、`web/`、`output/`、`tests/`） | 不引入 anyLogistix 表结构、LMO/NO/GFA/S&OP 术语或厂际业务假设 |
| **`VSMTool` 前端规范** | 浅色工程工具视觉方向、CSS 变量令牌、56px 左栏 + 48px 顶栏 + 悬浮 KPI / 元素库 / 工具条 + 分页签属性栏 + 可拖拽底部抽屉 + Toast 与快捷键体系 | 不复用 VSM 专有节点卡片图形（三角形库存、信息流锯齿线） |
| **原版 `Layout-iQ`（2026/12 版）** | 吸收其业务覆盖面（工艺路线、起止频次矩阵、主观邻接评分、热力图观测、最小间距、多方案对比），并核对核心公式作为对标基准 | 洁净室独立实现；不复制二进制、图标、`.mdb` 模板、WMF 专有图形工具或教程原图数据 |

---

## 2. 全局通用元数据与时间态隔离契约

> 口径来源：已核验 `C:\AI\CDM_UNS\profiles\schemas\common\metadata.schema.json`（Draft 2020-12）。

所有主锚点对象（无论复用自 `CDM_UNS` 还是本项目规划域扩展）均须继承 `BaseEntity` 通用元数据契约，保证跨系统引用可追溯、可校验、不混淆实测与预测。

下表汇总通用元数据字段组的约束与用途，所有对象与引用在落盘和导入校验时均按此执行。

| 字段组 | 核心字段 | 类型与硬约束 | 业务含义与边界 |
| :--- | :--- | :--- | :--- |
| **规范身份** | `kind`、`id`、`revision` | `kind` 匹配 `^[A-Z][A-Za-z0-9]{1,63}$`；`id` 长度 1–128；`revision` 非空，禁用 `latest` / `current` / `head` / `newest` / `default` / `draft-latest` / `LATEST` | 系统内唯一锚点凭据；禁止用动态别名替代明确修订号 |
| **外部版本** | `externalVersion`、`mappingRef` | 均可选；填 `externalVersion` 时必填 `mappingRef`（`dependentRequired`） | 保留 PLM/ERP/CAD 外部版本号及其映射规则引用 |
| **来源与权威** | `dataOrigin`、`authorityStatus` | `dataOrigin`：`production` / `synthetic_demo` / `simulation`<br>`authorityStatus`：`approved` / `field_verified` / `candidate_not_approved` | 区分生产实测、合成演示与仿真推演；AI 生成或寻优候选草稿强制为 `candidate_not_approved` |
| **时间态分组** | `temporalGroup` | `historical_current_state` / `planned_future` / `projected_suggestion` | 严禁把现状实测布局、已批准搬迁计划与假设推演草稿混入同一分组 |
| **溯源定位** | `sourceSystem`、`sourceRecordId`、`sourceLocation`、`contentSha256` | `contentSha256` 为 64 位十六进制摘要；`sourceLocation` 可选（如 Excel 表名与单元格区域） | 支持从规范记录反查原始文件行号、ERP 单据或 `CDM_UNS` 记录 |
| **三类时间** | `occurredAt`、`receivedAt`、`recordedAt` | 带时区偏移的 RFC 3339 时间戳 | 业务发生时间、导入/接收时间、入库时间严格分离 |
| **标准映射** | `standardMapping` | 含 `sourceStandard`、`standardEntity`、`mappingType`（`direct` / `profile_subset` / `enterprise_extension`） | 显式标注对象是直接复用标准、标准子集还是企业扩展 |
| **受控本地扩展** | `localExtensions` | 对象内含可选 `extensionSchemaRef` 与 `dataSteward`（启用扩展时应登记） | 承载特定工厂临时补充字段，严禁覆盖核心字段或破坏标准枚举 |

### 2.1 三类时间态隔离规则

1. **现场实测与现状档案（`historical_current_state`）**：现行车间/仓库真实布局、已采信的 ERP/MES 历史搬运量与现场实测观测值；作为对比基准（Baseline）只读存档。
2. **已批准计划未来（`planned_future`）**：经管理层批准的新建产线、扩产目标产量或已冻结的搬迁计划；独立标识，不冒充当前实测。
3. **推演与候选建议（`projected_suggestion`）**：手工新建的对比方案、自动寻优求解器输出、AI 抽取草稿与敏感性测算结果；须经人工审阅与门控签认后方可升版为计划方案。

---

## 3. 主锚点对象清单（制造车间 / 仓储核心域）

> 设计准则：主锚点只存放跨视图共享的稳定业务身份与权威业务参数，**禁止夹带任何 2D 坐标、多边形轮廓、图形句柄、热力图色带、求解器权重或 3D 渲染字段**。

下表列出首期 10 个核心主锚点对象，左侧 5 个复用或对齐 `CDM_UNS` / ISA-95 核心语义，右侧 5 个为设施布局规划域的显式扩展。

| 对象名（`kind`） | 中文业务名 | 归属与映射类型 | 核心专有字段（不含 `BaseEntity` 公共字段） | 职责说明与原版对照 |
| :--- | :--- | :--- | :--- | :--- |
| `ManufacturingRole` | 制造/仓储角色槽位 | 复用 `CDM_UNS`（ISA-95 `HierarchyScope / EquipmentRole`，`profile_subset`） | `roleCode`、`displayName`、`hierarchyScope`（`enterprise` / `site` / `area` / `workCenter` / `workUnit`）、`capabilityTags`、`spaceClass`（`workstation` / `storage` / `dock` / `buffer` / `inspection` / `utility`） | 稳定逻辑工位、库区或月台槽位，与实体设备解耦；对应原版 `Locations` 的业务身份部分 |
| `PhysicalAsset` | 物理资产/设备实例 | 复用 `CDM_UNS`（ISA-95 `PhysicalAsset`，`direct`） | `assetSerialNumber`、`assetClass`、`manufacturer`、`modelName`、`calibrationStatus`（`VALID` / `DUE` / `EXPIRED` / `NOT_REQUIRED`）、`calibrationValidUntil` | 具体可维护的机床、货架单元或搬运车辆实例（DIAMOND 实例层） |
| `BOPRoute` | 产品工艺路线 | 复用 `CDM_UNS`（ISA-95 `OperationsDefinition / WorkMaster`，`profile_subset`） | `routeCode`、`productCode`、`operations`（有序 `[{sequenceNo, operationRef}]`） | 支撑从上游 PLM/MES 同步标准工序顺序 |
| `OperationDefinition` | 工序定义 | 复用 `CDM_UNS`（ISA-95 `OperationsSegment`，`profile_subset`） | `operationCode`、`operationName`、`requiredRoleCapabilities`、`standardRefs` | 定义工序所需工位能力，供自动指派求解器匹配允许摆放的工位槽位 |
| `MaterialDefinition` | 物料/产品定义 | 对齐 ISA-95 `MaterialDefinition`（`profile_subset`） | `materialCode`、`displayName`、`materialClass`（`finished_good` / `wip` / `raw_material` / `sku`）、`plannedVolumePerPeriod`、`periodUnit`、`unitWeightKg`、`subjectiveWeight` | 统一承接成品、半成品与仓储 SKU；替代原版 `Products` 表 |
| `HandlingEquipmentProfile` | 搬运设备型号模板 | Layout 扩展（DIAMOND 型号层 `Typdaten`，`enterprise_extension`） | `profileCode`、`displayName`、`transportMode`（`manual_cart` / `pallet_jack` / `forklift` / `agv` / `conveyor` / `crane`）、`ratedSpeedMps`、`pickUpDropOffTimeSec`、`defaultUnitLoad`、`effectivenessFactor`、`clearanceWidthM`、`clearanceHeightM`、`turningRadiusM`、`costModel`（`capitalCost` / `energyCostPerHr` / `laborCostPerHr`）、`fleetAvailableQty` | 替代原版 `PR_Devices`，补齐通道限宽、限高与转弯半径，并真正参与工时、台数与成本计算 |
| `MaterialFlowSpec` | 物料搬运与关系流 | Layout 扩展（`enterprise_extension`） | `flowCode`、`flowType`（`process_routing` / `from_to_trip` / `subjective_opinion`）、`fromRoleRef`、`toRoleRef`、`materialRef`（可选）、`partName`（可选）、`equipmentProfileRef`（可选）、`flowFactor`、`unitLoad`、`tripCountPerPeriod`、`closenessGrade`（`A`/`E`/`I`/`O`/`U`/`X`）、`reasonCode`、`evaluatorRef`（可选） | 统一承接工艺路线、起止频次矩阵与主观邻接评分三类业务流，不含任何连线坐标或折点分段 |
| `SpatialConstraintRule` | 空间与安全约束规则 | Layout 扩展（`enterprise_extension`） | `ruleCode`、`ruleCategory`（`safety_separation` / `contamination` / `noise_heat_vibration` / `fire_code` / `process_proximity`）、`roleARef`、`roleBRef`、`distanceBasis`（`edge_to_edge` / `center_to_center`）、`minDistanceM`、`maxDistanceM`（可选）、`severity`（`hard_gate` / `warning`）、`businessExplanation`（`trigger` / `systemAction` / `shopfloorHandling`） | 替代原版 `MinimumDistances`；默认支持边到边净距，并自带面向现场的三段式中文解释 |
| `ZoneObservation` | 区域观测记录 | Layout 扩展（`enterprise_extension`） | `observationType`（`workload` / `dwell_time` / `congestion` / `safety_incident` / `operator_activity`）、`roleRef`、`evaluatorRef`（可选）、`observedValue`、`engineeringUnit`、`observationWindow` | 替代原版 `HM_HeatMap` 的业务事实部分，不含颜色区间和圆点大小 |
| `EvaluatorProfile` | 评估人员/岗位画像 | Layout 扩展（`enterprise_extension`） | `evaluatorCode`、`displayName`、`department`、`assignedWeight` | 替代原版 `SU_People` 与 `HM_People`，合并为单一评估者主锚点 |

### 3.1 样例呈现（先业务单据，后技术契约）

下面以制造车间的“CNC 粗加工工位槽位”与“外壳毛坯转运工艺流”为例，默认向业务人员呈现中文单据卡片。

#### 业务单据卡片：工位槽位（示例）

| 项目 | 业务内容 |
| :--- | :--- |
| 槽位名称 | CNC 粗加工 1 号位 |
| 所属层级 | 华东制造基地 / 一号工厂 / 机加车间 / 壳体加工单元 / 1 号槽位 |
| 空间类别 | 加工工位 |
| 具备能力 | 数控铣削、铝件粗加工 |
| 数据来源与状态 | 现场台账（已核准基准，现状档案） |
| 溯源依据 | 车间资产台账 `ERP-ASSET-2026-04` 第 12 行 |

#### 业务单据卡片：工艺搬运流（示例）

| 项目 | 业务内容 |
| :--- | :--- |
| 流线名称 | 壳体毛坯：原料缓存区 → CNC 粗加工 1 号位 |
| 流线类型 | 工艺路线搬运 |
| 物料 / 部件 | 壳体总成（铝壳毛坯） |
| 搬运方式 | 电动平衡重叉车（默认单位载量 20 件/托） |
| 流量系数 | 1.0（100% 经由该段） |
| 评价周期 | 每日（与案例统一基准一致） |
| 数据状态 | 工艺路线导出（已核准基准，现状档案） |

<details>
<summary>查看技术细节（JSON Schema Draft 2020-12 片段与原始 JSON 实例）</summary>

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "urn:layout:schema:objects/ManufacturingRole.schema.json",
  "title": "Layout 域对齐 - ManufacturingRole（顶层 unevaluatedProperties 封口）",
  "allOf": [
    { "$ref": "urn:cdm-uns:schema:common/metadata.schema.json#/$defs/BaseEntity" },
    {
      "type": "object",
      "required": ["roleCode", "hierarchyScope", "spaceClass"],
      "properties": {
        "kind": { "const": "ManufacturingRole" },
        "roleCode": { "type": "string", "pattern": "^[a-z0-9]+(?:-[a-z0-9]+)*$" },
        "displayName": { "type": "string", "minLength": 1 },
        "hierarchyScope": {
          "type": "object",
          "required": ["enterprise", "site", "area", "workCenter", "workUnit"],
          "properties": {
            "enterprise": { "type": "string", "pattern": "^[a-z0-9]+(?:-[a-z0-9]+)*$" },
            "site": { "type": "string", "pattern": "^[a-z0-9]+(?:-[a-z0-9]+)*$" },
            "area": { "type": "string", "pattern": "^[a-z0-9]+(?:-[a-z0-9]+)*$" },
            "workCenter": { "type": "string", "pattern": "^[a-z0-9]+(?:-[a-z0-9]+)*$" },
            "workUnit": { "type": "string", "pattern": "^[a-z0-9]+(?:-[a-z0-9]+)*$" }
          },
          "additionalProperties": false
        },
        "capabilityTags": { "type": "array", "items": { "type": "string" } },
        "spaceClass": {
          "type": "string",
          "enum": ["workstation", "storage", "dock", "buffer", "inspection", "utility"]
        }
      }
    }
  ],
  "unevaluatedProperties": false
}
```

```json
{
  "kind": "ManufacturingRole",
  "id": "role-cnc-rough-01",
  "revision": "rev-001",
  "dataOrigin": "production",
  "authorityStatus": "approved",
  "temporalGroup": "historical_current_state",
  "sourceSystem": "ERP-ASSET",
  "sourceRecordId": "ERP-ASSET-2026-04-R12",
  "sourceLocation": "Sheet1!A12:F12",
  "contentSha256": "0000000000000000000000000000000000000000000000000000000000000000",
  "occurredAt": "2026-12-01T08:00:00+08:00",
  "receivedAt": "2026-12-20T10:00:00+08:00",
  "recordedAt": "2026-12-20T10:00:05+08:00",
  "standardMapping": {
    "sourceStandard": "ISA-95 / IEC 62264",
    "standardEntity": "HierarchyScope / EquipmentRole",
    "mappingType": "profile_subset"
  },
  "roleCode": "cnc-rough-01",
  "displayName": "CNC 粗加工 1 号位",
  "hierarchyScope": {
    "enterprise": "east-china-mfg",
    "site": "plant-01",
    "area": "machining-shop",
    "workCenter": "housing-cell",
    "workUnit": "slot-01"
  },
  "capabilityTags": ["cnc-milling", "aluminum-roughing"],
  "spaceClass": "workstation"
}
```

```json
{
  "kind": "MaterialFlowSpec",
  "id": "flow-pr-housing-010",
  "revision": "rev-001",
  "dataOrigin": "production",
  "authorityStatus": "approved",
  "temporalGroup": "historical_current_state",
  "sourceSystem": "ERP-ROUTING",
  "sourceRecordId": "RT-HOUSING-010",
  "occurredAt": "2026-12-01T08:00:00+08:00",
  "receivedAt": "2026-12-20T10:00:00+08:00",
  "recordedAt": "2026-12-20T10:00:05+08:00",
  "standardMapping": {
    "sourceStandard": "Layout Planning Extension",
    "standardEntity": "MaterialFlowSpec",
    "mappingType": "enterprise_extension"
  },
  "flowCode": "pr-housing-010",
  "flowType": "process_routing",
  "fromRoleRef": { "kind": "ManufacturingRole", "id": "role-raw-buffer-01", "revision": "rev-001" },
  "toRoleRef": { "kind": "ManufacturingRole", "id": "role-cnc-rough-01", "revision": "rev-001" },
  "materialRef": { "kind": "MaterialDefinition", "id": "mat-housing-a", "revision": "rev-001" },
  "partName": "铝壳毛坯",
  "equipmentProfileRef": { "kind": "HandlingEquipmentProfile", "id": "eqp-forklift-2t", "revision": "rev-001" },
  "flowFactor": 1.0,
  "unitLoad": 20.0
}
```

</details>

---

## 4. 规范关系注册表（遵循 `CDM_UNS` 五条铁律）

> 口径来源：已核验 `C:\AI\CDM_UNS\profiles\canonical_relations.json`（v0.3.0）。

所有写入项目规范库的关系边必须遵守以下 5 条硬约束：
1. **一事一主关系**：同一业务事实只使用唯一规范关系族名称，禁止多套别名并存。
2. **双端必须带修订**：`source` 与 `target` 均须包含 `{ kind, id, revision }`，禁止只传 ID 不传版本号。
3. **禁止宽泛关系**：严禁写入 `includesMember`、`hasMember`、`containsMember`、`linksEvidence`、`hasEvidence`、`relatedTo`、`associatedWith`。
4. **白名单与 `writeStatus` 门禁**：`approved` 且端点类型命中白名单才可进入正式数据区；`pendingReview` 仅允许留在候选区。
5. **同批冲突整体回滚**：写入前联合已存记录检查重复、互斥与基数约束，失败则整体回滚。

下表为 Layout 项目首期规范关系族清单，前 2 条直接继承 `CDM_UNS` 注册表，后 7 条为布局规划域补充关系。

| 规范关系族名称 | 业务含义 | `writeStatus` | 基数 | 允许端点对（`sourceKind → targetKind`） |
| :--- | :--- | :---: | :---: | :--- |
| `ROLE_BOUND_TO_ASSET` | 角色槽位在有效期内绑定物理设备实例 | `approved` | `many_to_many` | `ManufacturingRole → PhysicalAsset` |
| `BOP_CONTAINS_OPERATION` | 工艺路线包含有序工序定义 | `approved` | `one_to_many` | `BOPRoute → OperationDefinition` |
| `FLOW_FROM_ROLE` | 物料流或关系流的起点槽位 | `approved` | `many_to_one` | `MaterialFlowSpec → ManufacturingRole` |
| `FLOW_TO_ROLE` | 物料流或关系流的终点槽位 | `approved` | `many_to_one` | `MaterialFlowSpec → ManufacturingRole` |
| `FLOW_USES_MATERIAL` | 工艺流/主观关系对应的产品或 SKU | `approved` | `many_to_one` | `MaterialFlowSpec → MaterialDefinition` |
| `FLOW_USES_HANDLING_PROFILE` | 搬运流采用的设备型号模板 | `approved` | `many_to_one` | `MaterialFlowSpec → HandlingEquipmentProfile` |
| `CONSTRAINT_BETWEEN_ROLES` | 间距规则约束的两个目标槽位 | `approved` | `many_to_many` | `SpatialConstraintRule → ManufacturingRole` |
| `OBSERVATION_AT_ROLE` | 区域观测值归属的目标槽位 | `approved` | `many_to_one` | `ZoneObservation → ManufacturingRole` |
| `EVALUATOR_AUTHORS_RECORD` | 评估人员出具的主观关系或区域观测 | `approved` | `one_to_many` | `EvaluatorProfile → MaterialFlowSpec` / `ZoneObservation` |

> 二期预留（待 `CDM_UNS` 与仿真联动评审）：`FLOW_REFERENCES_BOP_OPERATION`（`pendingReview`），将工艺流精细挂载到具体 `OperationDefinition`，不纳入首期正式写入。

---

## 5. 主锚点与专业外挂视图分离设计

> 口径来源：已核验 `C:\AI\CDM_UNS\docs\standards\asset-view-separation-principles.md`。

原版 `Layout-iQ` 的主要结构问题，是把 30 余张 Access `.mdb` 表里的业务台账、画布图形句柄（`ObjHandle`）、折线节点与实验临时结果混存。本项目强制执行以下 5 条分离原则：

1. **主对象白名单封口**：所有主锚点 Schema 使用 Draft 2020-12 的 `allOf: [BaseEntity, 专有属性分支]` 组合，并**在顶层对象声明 `"unevaluatedProperties": false`**；**禁止**在 `allOf` 第二个子分支内误写 `"additionalProperties": false`（否则校验器会把 `BaseEntity` 继承字段误判为非法多余键）。工程校验层同时计算 `BaseEntity.properties ∪ <Kind>.allOf[1].properties` 作为键白名单并集做双保险。
2. **专业字段独立外挂 + 单向锚点引用**：2D 坐标、热力图配色、寻优权重、动态仿真参数、3D 渲染资源全部拆分到独立视图文件，每条记录仅通过 `targetRef: { kind, id, revision }` 单向引用主锚点，禁止回写主锚点。
3. **权威属性单一落脚点**：每个权威业务属性全系统只允许在一个对象或文件中定义，禁止跨视图抄写副本；未获上游批准的规划假定参数统一放入 `assumptions.json`，强制标为 `authorityStatus: "candidate_not_approved"`。
4. **双向命名空间禁区扫描（Anti-Leakage Linter）**：
   - 主锚点禁用键前缀：`("canvas", "svg", "dxf", "wmf", "heatmap", "color", "solver", "simio", "des", "vc", "blender", "gltf", "usd", "mesh", "camera", "conceptual")`。
   - 各专业视图只允许自身声明的白名单字段集合，严禁夹带其他专业键或重定义权威属性。
5. **验证与计算回执分视图算 SHA-256 哈希**：计算回执中的 `inputHashes` 按文件分别计算摘要，使“调整热力图配色”或“修改 Blender 相机视角”仅使对应视图回执失效，不触发 2D 寻路或总搬运距离重算。

### 5.1 案例包与场景落盘目录约定

在 `c:\AI\Layout\cases\` 下，每个独立业务案例包采用如下物理隔离结构：

```text
cases/<case_id>/
├── case.yaml                      # 案例元信息、统一单位制（SI 米制）、单一评价周期声明
├── anchors.json                   # 纯主锚点（白名单封口，零坐标/配色/求解/3D/假设键）
├── assumptions.json               # 未获上游冻结的规划假设参数（强制 candidate_not_approved）
└── scenarios/<scenario_id>/
    ├── scenario.yaml              # 方案元数据（baseline / candidate / ai_draft 状态与父方案引用）
    └── views/
        ├── layout_2d.json         # 2D 底图比例尺、建筑障碍、工位位姿/轮廓/端口、有向通道网、局部途经点
        ├── heatmap_viz.json       # 热力图色带组合、分段阈值、圆点缩放范围、流线显示阈值
        ├── solver_opt.json        # 寻优可移动工位集合、允许槽位、旋转选项、多目标权重与限时
        ├── des_sim.json           # 轻量拥堵/排队仿真外挂（通道容量、班次尖峰系数、MTBF/MTTR）
        └── blender_3d.json        # 未来 Blender 3D 渲染与净空检查外挂（可选预留）
```

### 5.2 权威属性单一落脚点与视图字段白名单

下表规定了核心权威属性的唯一归属位置以及各专业外挂视图允许携带的字段集合，供契约校验器直接固化为拦截规则。

| 归属层 / 文件 | 唯一权威属性或视图白名单字段 | 禁止出现的内容 |
| :--- | :--- | :--- |
| `anchors.json`：`ManufacturingRole` | `roleCode`、`displayName`、`hierarchyScope`、`capabilityTags`、`spaceClass` | 坐标、长宽、旋转角、颜色、图标路径 |
| `anchors.json`：`PhysicalAsset` | `assetSerialNumber`、`assetClass`、`calibrationStatus`、`calibrationValidUntil` | 三维模型 URI、画布句柄 |
| `anchors.json`：`MaterialDefinition` | `plannedVolumePerPeriod`、`periodUnit`、`unitWeightKg`、`subjectiveWeight` | 颜色、热力图值、临时扩产假设值 |
| `anchors.json`：`HandlingEquipmentProfile` | `ratedSpeedMps`、`pickUpDropOffTimeSec`、`defaultUnitLoad`、`effectivenessFactor`、`clearanceWidthM`、`clearanceHeightM`、`turningRadiusM`、`costModel` | 3D 网格、画布图元样式 |
| `anchors.json`：`SpatialConstraintRule` | `distanceBasis`、`minDistanceM`、`maxDistanceM`、`severity`、`businessExplanation` | 前端遮罩颜色、弹窗坐标 |
| `assumptions.json` | 所有未获正式批准的假定值（如 `conceptualVolumeMultiplier`、`conceptualRelocationCapex`、`conceptualPeakFactor`）与 `authorityStatus: "candidate_not_approved"` | 伪装成 `approved` 或覆盖 `anchors.json` |
| `views/layout_2d.json` | `floorBoundary`、`backgroundLayer`（文件引用 + 两点比例尺校准）、`obstacles`（墙体/立柱/禁行区多边形）、`placements`（`targetRef` + `posX`、`posY`、`rotationDeg`、`footprintPolygon`、`ioPorts`、`isLocked`）、`aisleGraph`（节点 + 有向边 + `widthM`/`heightLimitM`/`allowedModes`/`oneWay`/`costMultiplier`）、`flowOverrides`（针对某 `MaterialFlowSpec` 的 `waypoints` 或锁定边） | 搬运速度、单位载量、产量、颜色方案、3D 相机 |
| `views/heatmap_viz.json` | `targetRef`（指向 `ZoneObservation` 或 `MaterialFlowSpec`）、`colorPalettes`、`binThresholds`、`dotMinRadiusPx`、`dotMaxRadiusPx`、`autoScaleDot`、`lineMaxThicknessPx`、`linkColorQuartiles` | 原始观测业务数值副本、工位几何坐标 |
| `views/solver_opt.json` | `targetRef`、`movableRoles`、`candidateSlots`、`allowedRotationsDeg`、`objectiveWeights`、`timeLimitSec`、`solverMethod` | 主数据产量/设备速度副本、最终业务批准态 |
| `views/des_sim.json` | `targetRef`、`shiftCalendar`、`peakFactor`、`aisleCapacityPerHr`、`mtbfSec`、`mttrSec`、`replicationCount` | 正式生产实测标识（须隔离为 `simulation`） |
| `views/blender_3d.json`（预留） | `targetRef`、`zElevationM`、`heightM`、`assetUri`（推荐 `.glb`/`.gltf`/`.usd`）、`localOriginOffsetM`、`collectionPath`、`cameraPresets`、`lightingProfile` | 距离/工时/成本权威值、求解约束、业务主数据 |

### 5.3 分视图哈希回执结构（`inputHashes`）

<details>
<summary>查看技术细节（计算回执 `inputHashes` 原始结构示例）</summary>

```json
{
  "receiptId": "rcpt-20261225-0001",
  "engineVersion": "0.1.0",
  "inputHashes": {
    "anchorSha256": "<64-hex>",
    "assumptionsSha256": "<64-hex>",
    "layout2dViewSha256": "<64-hex>",
    "heatmapViewSha256": "<64-hex>",
    "solverViewSha256": null,
    "desViewSha256": null,
    "blender3dViewSha256": null
  },
  "validityScope": {
    "routingAndTvd": ["anchorSha256", "layout2dViewSha256"],
    "costAndFleet": ["anchorSha256", "assumptionsSha256", "layout2dViewSha256"],
    "heatmapRender": ["anchorSha256", "heatmapViewSha256"],
    "blenderExport": ["anchorSha256", "layout2dViewSha256", "blender3dViewSha256"]
  }
}
```

</details>

---

## 6. 与 `CDM_UNS` / UNS 及 `Anylo` 的上下游协同边界

1. **与 `CDM_UNS` 的单向只读接力**：
   - Layout 仅作为“规划评估工具”，可单向读取 `CDM_UNS` 中已批准的 `ManufacturingRole`、`PhysicalAsset`、`BOPRoute`、`OperationDefinition` 及历史实测聚合后的工位搬运频次与设备状态摘要作为现状基准输入。
   - Layout 产出的任何新方案、搬运预测工时、通道拥堵预警或寻优候选结果，强制标注 `dataOrigin: "simulation"` 与 `temporalGroup: "projected_suggestion"`，**严禁直接写入 `CDM_UNS` 正式事实账本，也严禁发布 `EngineeringBaselineApproved` 等生产批准事件**（与 `CDM_UNS` 可靠性测试矩阵 `T06` 阻断规则保持一致）。
2. **与 `Anylo` 的可选导出预留**：
   - 若未来需要将厂内布局变化联动至厂际网络或排程仿真，Layout 可通过标准只读导出表输出“工位间实测/规划搬运距离、搬运耗时与通道瓶颈负荷率”，不在引擎层与 `Anylo` 产生任何双向代码依赖。

---

## 7. 面向业务用户的界面架构与 `VSMTool` 风格对齐规范

> 设计基准：已核验 `C:\AI\VSMTool\docs\ui-modernization-plan.md`。

面向工艺、物流、精益与车间管理人员，前台界面遵循“**常看 / 偶尔看 / 编辑时看**”三层信息分层和“**默认业务视角去程序化**”原则。

### 7.1 视觉方向与 CSS 设计令牌

延续 `VSMTool` 的浅色工程工具风格（参考 Figma / Linear / Miro），全站颜色、圆角、阴影与字体统一由 `web/ui/src/styles/tokens.css` 管理，组件内不写死色值，并引入 Radix UI 无样式交互组件（DropdownMenu、Dialog、AlertDialog、Tabs、Tooltip、Popover、Toast）与 Lucide 图标，禁止使用浏览器原生 `window.alert` / `window.confirm`。

下表列出直接复用的核心设计令牌及 Layout 领域徽章色分配。

| 令牌 / 元素 | 取值 | 用途说明 |
| :--- | :--- | :--- |
| `--color-bg` / `--color-canvas` | `#F8FAFC` / `#F1F5F9`（点阵 `#CBD5E1`） | 应用底色 / 2D 布局画布底色 |
| `--color-surface` | `#FFFFFF` | 卡片、悬浮面板、抽屉背景 |
| `--color-border` / `--color-border-strong` | `#E2E8F0` / `#CBD5E1` | 常规细边框 / 输入框与分隔线 |
| `--color-text` / `--color-text-muted` | `#0F172A` / `#64748B` | 主文字 / 辅助标签与单位 |
| `--color-primary` / `--color-primary-soft` | `#2563EB` / `#EFF6FF` | 主按钮、选中描边、激活态底色 |
| 通道/设备负荷状态色 | `<85%`: `#10B981`；`85%–100%`: `#F59E0B`；`>100%`: `#EF4444` | 通道负荷率、设备利用率与违约红黄绿提示 |
| 空间类型徽章色 | 加工工位 `#DBEAFE / #2563EB`；货架存储 `#FEF3C7 / #D97706`；收发月台 `#CCFBF1 / #0D9488`；缓冲暂存 `#E0E7FF / #4F46E5`；检验区 `#F3E8FF / #7C3AED`；障碍/禁行 `#F1F5F9 / #475569` | 低饱和圆角底色 + 图标色，区分厂房对象类别 |
| 字号与数字排版 | 12（辅助）/ 13（正文）/ 14（标题）/ 20–24（KPI）；统一 `tabular-nums` | 保证多方案对比和实时拖动数值不抖动 |

### 7.2 应用外壳与交互布局示意

```text
┌──┬─────────────────────────────────────────────────────────────────────┐
│  │ 案例名 › 方案名 ▾   ● 已保存   [业务视角 | 工程视角] [导入/导出 ▾] [保存] │ 48px 顶栏
│导├─────────────────────────────────────────────────────────────────────┤
│航│ [实际总搬运距离] [通道效率%] [总搬运工时/日] [硬约束违约]   [诊断与门控 ③] │ 悬浮 KPI
│栏│ ┌──────────┐                                         ┌────────────┐ │
│  │ │ 元素库    │           分层 2D 布局画布               │ 属性栏      │ │
│56│ │ (悬浮)    │    （底图 / 障碍 / 通道 / 工位 / 流线）   │ (分页签)    │ │
│px│ └──────────┘                                         └────────────┘ │
│  │         [选择 V | 平移 H | + A | 标尺 | 直线/实际 | 单向/合并 | 热力 | ↶ ↷] │ 悬浮工具条
│  ├─────────────────────────────────────────────────────────────────────┤
│  │ 当前方案 vs 基线：距离 -18.4% · 通道效率 82.1% · 违约 0            ▲   │ 底部抽屉
└──┴─────────────────────────────────────────────────────────────────────┘
```

- **左侧 56px 图标导航栏（6 大模块）**：
  1. 平面布局画布（核心交互区）
  2. 流线与热力分析（桑基图、分设备/分产品过滤、差异热力叠加）
  3. 数据台账工作台（产品、工位、搬运设备、工艺流、安全间距、观测记录）
  4. 多方案对比（横向排名表、雷达图、搬迁投资回收测算）
  5. 自动寻优与推演（候选布局生成、敏感性扫表、高峰通道负荷预警）
  6. 合规与前提审查（规则门禁三段式清单、对抗式前提证伪签认记录）
- **顶栏关键设计**：增加「**业务视角 / 工程视角**」全局切换。默认「业务视角」隐藏英文变量名、内部 Schema、JSON 报文、规则编号与坐标数组，仅展示中文业务名称、中文单据卡片与三段式规则解释；切换「工程视角」或展开「查看技术细节」折叠块后，可完整查看原始 JSON、规范字段名、接口路由、求解参数与分视图 SHA-256 回执。
- **属性栏（宽 320px，可收起）**：分页签组织为「基本 / 尺寸与端口 / 关联物流 / 安全约束 / 数据来源与审计」；选中工位时顶部显示实时计算小卡（出入流量、平均搬运距离、最近违约净距）。
- **底部可拖拽抽屉**：收起高度 32px 显示当前方案相对基线核心摘要；展开后可切换“高负荷流线明细”与“多方案排名对比”，悬停行联动高亮画布对应流线或工位。
- **快捷键对齐**：复用 `V`（选择）、`H`（平移）、`A`（开关元素库）、`Ctrl+S`（保存）、`Ctrl+Z/Y`（撤销/重做）、`Shift+1`（适应画布）、`D`（打开诊断与门控抽屉）、`T`（展开/收起底部抽屉）、`?`（快捷键帮助）。

---

## 8. 未来与 Blender 3D 配合的可行性评估与扩展预留

### 8.1 总体判断

**技术上可行，但定位必须克制：Blender 适合作为下游“3D 汇报渲染、漫游与垂直净空复核外设”，不适合作为交互式布局编辑主引擎或项目数据权威源。** 首期（阶段 0–2）不强求接入 Blender，但只需在数据契约阶段留好 4 项低成本边界，即可避免未来接入时返工。

### 8.2 切入点价值评估与取舍

下表按投入产出比给出 3 个可行切入点与 2 个明确不建议的方向。

| 方向 | 业务价值与适用场景 | 推荐定位 | 工程实现概要 |
| :--- | :--- | :---: | :--- |
| **1. 定稿方案一键导出 3D 汇报场景与动线漫游（`Layout → Blender`）** | 面向管理层评审与新厂宣贯：把 2D 平面图转为带设备白模/模型、立体彩色流线管带与 3D 热力柱的静帧渲染图或叉车/AGV 视角漫游视频 | **最佳切入点（首选）** | 后台调用无头 `blender --background --python export_scene.py`，读取 `anchors.json`、`views/layout_2d.json`、`views/blender_3d.json` 与寻路计算结果，生成 `.blend` / `.glb` 与渲染产物至 `output/` |
| **2. 3D 净空与垂直空间干涉抽查** | 适用于高位货架立库、天车吊运、二层平台及 AGV 通道限高场景，补足 2D 平面看不到的高度方向冲突 | **二期可选增强** | 导出障碍/货架/行车包络盒与带 `heightLimitM` 的通道体量，在 Blender 中做布尔/包围盒干涉检出并回传问题清单 |
| **3. 离线批处理生成 2D 标准俯视图元** | 拥有 3D 设备资产库的企业，可批量将常用机床、货架、叉车渲染为等比例正交顶视图 SVG/PNG 供 2D 画布使用 | **可选工具化辅助** | 独立的 `scripts/` 离线脚本，产物存入 `assets/`，不耦合运行时主服务 |
| **在 Blender 内嵌求解器或实时编辑业务台账** | 界面学习成本高、版本协同差、难以承载 Web 多人评审与表格治理 | **不建议** | 保持确定性计算与主数据编辑在 Python 引擎 + Web 工作台 |
| **以 `.blend` 文件作为主数据或版本基准** | 二进制文件无法做字段级 Schema 校验、差异对比和分视图哈希审计 | **不建议** | `.blend` 仅作为可随时由 JSON 契约重建的派生渲染产物 |

### 8.3 开发前必须预留的 4 项低成本扩展边界

1. **统一右手系 SI 米制坐标与显式 Z-up 映射**：物理计算统一使用米（`m`）、原点在厂房左下角、`+X` 向东、`+Y` 向北、`+Z` 向上、旋转角逆时针为正。导出 Blender 时直接对应 `(X, Y, Z)` 且绕 `Z` 轴旋转，避免因 2D Canvas 的 `Y` 轴向下导致整体镜像翻转。
2. **预留 `views/blender_3d.json` 外挂视图位置**：如 §5.2 所述，仅通过 `targetRef` 引用主锚点，存放 `zElevationM`、`heightM`、`assetUri`（优先开源通用格式 `.glb` / `.gltf` / `.usd`）、`localOriginOffsetM`、`collectionPath` 与 `cameraPresets`。缺失该文件时主系统完全正常运行。
3. **支持多边形轮廓与可选高度白模挤出**：`views/layout_2d.json` 中的工位与障碍统一使用有序 2D 顶点数组 `footprintPolygon`（而非只存无方向的矩形中心与宽长），配合可选高度 `heightM`，未来即使没有精细 3D 设备模型，Blender 也可直接挤出准确比例的厂房与设备白模。
4. **寻路与热力结果采用中立 JSON 几何流输出**：后端计算接口统一输出世界坐标下的折线点序列、流线流量/颜色档位、通道宽/限高与区域热力值，同一份回执产物可同时驱动 2D Canvas、可选 Web 轻量 3D 预览（Three.js）及未来 Blender 无头脚本。
