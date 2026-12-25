# 新建案例、数据批量导入与底图描图建廊设计（阶段 4A）

- 文档版本：`v0.1`
- 更新日期：`2026-12-25`
- 上游依据：[data-contract-and-views.md](data-contract-and-views.md)、[metrics-and-routing-spec.md](metrics-and-routing-spec.md)、[web-workbench-design.md](web-workbench-design.md)、[stage3-optimization-and-governance-design.md](stage3-optimization-and-governance-design.md)
- 冻结契约依赖：`profiles/schemas/bundles/anchors_bundle.schema.json`、`profiles/schemas/bundles/assumptions_bundle.schema.json`、`profiles/schemas/views/layout_2d.schema.json`、`profiles/schemas/common/metadata.schema.json`（阶段 4A **零 Schema 变更**）

---

## 1. 背景、核心冲突与范围边界

### 1.1 四步认知框架

- **背景与目标**：阶段 0–3 已完成数据契约、确定性寻路与评价内核、自动排布寻优、敏感性压测、离线四模块治理签认及交互式 2D Web 工作台（第三方审计检出的 2 项 P1 + 4 项 P2 已在提交 `f43fd4b` 清零）。要把平台投入第二个真实制造车间或仓储项目，当前最大的阻碍在于“建案冷启动”——用户尚无法在界面内新建空白案例、批量导入工位/物料/设备/流线台账，也无法垫入厂房平面图校准比例尺并绘制走廊骨架。阶段 4A 的目标是打通**从零建案 → 批量导数 → 垫图描廊 → 直接进入阶段 1–3 全链路算账、寻优与签认**的完整闭环。
- **核心冲突（两难边界）**：一方面，真实工厂的工艺、设备和计划数据散落在 Excel 表格、历史图纸或上游 `CDM_UNS` 快照中，手工编辑 JSON 门槛高且极易出错；另一方面，若放任不合规的表格或来历不明的字段直接落盘，会破坏主锚点白名单封口、引用一致性与分视图哈希审计链——而且在早期项目里往往还没有线上实时 ERP/MES 接口，盲目建设实时连接器投入大、维护重。
- **直觉解法**：把冷启动拆成三条互相配合的轻量离线通道——**向导式空白建案**（快速生成合规厂房外壳与可选设备模板）、**标准化 6 页签 Excel 台账与 `CDM_UNS` 静态快照两阶段导入**（先只读预检并逐行用中文报出问题，全部通过才一次性原子落盘）、**底图垫图两点标尺校准与画布走廊编辑**（直接复用冻结契约中既有的 `layout_2d.backgroundLayer` 字段，把图纸像素比例尺映射为米制世界坐标）。
- **本机依赖核验（已实测）**：Python 3.12 环境已预装 `openpyxl`、`Pillow`、`pandas` 与 `PyYAML`（未安装 `ezdxf`，故首期仅支持 PNG/JPEG/WebP 平面图底图，CAD DWG/DXF 留待后续）。全部功能可在**完全离线**环境下运行。

### 1.2 范围边界与零破坏约束

下表划分阶段 4A 实施范围与阶段 4B 预留边界，确保先解决真实项目冷启动，再按需扩展重型外围能力。

| 能力域 | 阶段 4A 实施范围 | 阶段 4B 预留（阶段 4A 不实现） |
| :--- | :--- | :--- |
| **新建与删除案例** | 在工作区 `output/workspaces/<case_id>/` 内新建合规空白案例包（含 `case.yaml`、`anchors.json`、`assumptions.json`、`s01_baseline`），支持删除工作区自建案例 | 多租户权限、云端对象存储案例库 |
| **Excel 批量导入** | 提供下载标准化 6 页签中文 Excel 模板（含示例行与下拉校验）；支持两阶段 Dry-Run 预检与原子落盘（新建案例或更新工作区已有案例主锚点） | 非标任意格式 Excel 的 AI 自动列映射（如确有需求另行评估） |
| **`CDM_UNS` 数据接入** | 文件级只读静态快照适配器（`.json` 快照 → 主锚点映射），输出映射覆盖率与跳过清单；对缺失坐标的工位自动放入暂存带 | 线上 `CDM_UNS` / ERP / MES 实时数据库与消息总线连接器 |
| **底图垫图与走廊编辑** | 上传 PNG/JPEG/WebP 平面图（≤ 10 MB）、两点标尺校准（像素 → 米制世界坐标）、透明度调节；画布草稿态新增/拖动/删除走廊节点与编辑通道边属性 | DXF/DWG 矢量直读（需引入 `ezdxf` 或转换工具）、自动图像识墙 |
| **外围高级附件** | 仅保持既有契约与导出接口不变 | Analytic Solver / Hexaly 确定性 Excel 求解工作簿编译器、Blender 3D 无头渲染 |
| **冻结资产边界** | `profiles/schemas/` 19 份 Schema、`cases/benchmarks/bm_mfg_wh_01/` 9 份 JSON、`docs/pdf/`、`data/raw/` 全程只读零修改 | — |

---

## 2. 新建案例包引擎（`engine/parsers/case_builder.py`）

### 2.1 业务目标与目录落盘规则

新建案例仅写入工作区目录 `output/workspaces/<case_id>/`，绝不向 `cases/benchmarks/` 或 `cases/examples/` 写入任何文件。初始生成的目录结构与基准案例完全同构，保证阶段 1–3 的所有加载、评估、寻优、压测与治理接口无缝复用：

```text
output/workspaces/<case_id>/
├── case.yaml
├── anchors.json
├── assumptions.json
├── assets/                          # 可选：用户上传的平面底图（阶段 4A 新增，不参与主锚点哈希）
│   └── floorplan_<hash8>.png
└── scenarios/
    └── s01_baseline/
        ├── scenario.yaml
        └── views/
            └── layout_2d.json
```

### 2.2 初始元数据与冻结枚举对齐

为严格通过 19 份冻结 JSON Schema 校验，新建案例的默认元信息与对象字段必须取用 `metadata.schema.json` 中既有的合法枚举：

下表汇总新建案例请求的关键参数、默认值与契约约束。

| 参数 / 对象 | 默认值与生成规则 | 契约约束 |
| :--- | :--- | :--- |
| `caseId` | 用户输入或导入表单指定，全局不得与既有只读基准/工作区案例重名 | 仅允许 `^[a-zA-Z0-9_-]{1,64}$`，冲突返回 `409` |
| `caseName` | 必填中文业务名称 | 非空字符串 |
| `floorWidthM` / `floorLengthM` | 厂房内墙矩形宽 × 长（米），默认 `40.0 × 24.0`，左下角为 `(0, 0)` | 正数，写入 `floorBoundary` 四顶点（逆时针闭合） |
| `evaluationPeriod` / `periodWorkHours` / `periodsPerYear` / `targetUtilization` | 默认 `per_day`、`8.0`、`250`、`0.85` | 与 `case_loader.py` 必填项一致 |
| `dataOrigin` | 用户可选；手工/真实导入默认 `production`，模板演示默认 `synthetic_demo` | 冻结枚举：`production` / `synthetic_demo` / `simulation` |
| 初始主锚点集合 | 11 个顶层数组完整初始化为空数组 `[]`；勾选“预置常用搬运设备”时自动写入 2 套参考设备（`2t 电动平衡重叉车`、`人工手推周转车`，标为 `candidate_not_approved` + `projected_suggestion`） | 通过 `validate_anchors()` 与白名单封口校验 |
| 初始假设 `assumptions.json` | 初始化 `{"schemaVersion": "0.1.0", "assumptions": []}`；可选预置概念性尖峰系数（默认关闭，若开启标为 `candidate_not_approved`） | 通过 `validate_assumptions()` 校验 |
| 初始情景 `s01_baseline` | `scenarioType: "baseline"`、`authorityStatus: "candidate_not_approved"`、`temporalGroup: "historical_current_state"`、`dataOrigin` 沿用案例设定 | 若勾选“生成基础环形主通道”，在距边界内缩 `2.0 m` 处生成 4 节点 4 边双向通道环（默认净宽 `3.5 m`、限高 `4.5 m`、全通行方式） |

### 2.3 原子写入与契约门禁

- 先在 `output/workspaces/.staging-<uuid>/` 临时目录完整写出 `case.yaml`、`anchors.json`、`assumptions.json`、`scenarios/s01_baseline/scenario.yaml` 与 `views/layout_2d.json`；
- 对暂存目录整体调用 `validate_case_package()`，若存在任何契约问题则立即清理暂存目录并抛出 `ContractViolationError`（接口返回 `422`），目标路径不留残骸；
- 全部通过后执行目录重命名原子落盘至 `output/workspaces/<case_id>/`。

---

## 3. 标准化 6 页签 Excel 台账模板与两阶段导入

涉及新建模块：
- 模板生成器：`engine/exporters/template_exporter.py`（依赖已预装的 `openpyxl`）
- 导入解析器：`engine/parsers/excel_importer.py`

### 3.1 6 页签中文模板结构

下载接口生成的 `.xlsx` 模板自带中文表头、填写说明行、冻结首行、下拉数据有效性校验（枚举下拉）以及 1–2 行示例数据（标记在说明或示例开关中，用户在导入界面可选择“忽略示例行”）。

下表定义 6 个页签的职责、对应主锚点集合与关键列（所有带枚举或单位约束的字段均在模板中给出清晰中文选项与默认值，内部 ID 若留空则由程序按 `slug` 规则稳定生成）。

| 页签名称 | 对应契约对象 | 必填列 | 选填列与默认处理 |
| :--- | :--- | :--- | :--- |
| `1_项目信息` | `case.yaml` + `floorBoundary` | 案例名称、厂房宽(m)、厂房长(m) | 案例编号、评价周期（默认每日 `per_day`）、周期工时（默认 `8.0`）、年周期数（默认 `250`）、目标利用率（默认 `0.85`）、数据来源（默认 `production`） |
| `2_工位与区域` | `ManufacturingRole` + `layout_2d.placements` | 工位名称、空间类型（下拉中文映射 `workstation/storage/dock/buffer/inspection/utility`） | 工位编码、宽(m)/长(m)（默认 `4.0 × 4.0`）、中心X(m)/中心Y(m)（留空时自动排入厂房暂存带）、旋转角(°)（默认 `0`）、是否锁定（是/否，默认否）、能力标签（逗号分隔）、高度(m)（默认 `2.5`）、企业/工厂/车间/工段层级 |
| `3_物料与产量` | `MaterialDefinition` | 物料名称、物料类别（下拉中文映射 `finished_good/wip/raw_material/sku`）、计划产量 | 物料编码、产量周期（默认与项目一致）、单件重(kg)、主观权重（默认 `1.0`） |
| `4_搬运设备` | `HandlingEquipmentProfile` | 设备名称、搬运方式（下拉中文映射 `TransportMode`）、额定速度(m/s)、装卸时间(s)、默认载量、可用台数 | 设备编码、综合效率（默认 `0.85`）、净宽要求(m)（按搬运方式给默认，如叉车 `2.5`、手推车 `1.0`）、净高要求(m)（如叉车 `2.2`、手推车 `1.8`）、转弯半径(m)、购置成本、能耗(元/h)、人工(元/h) |
| `5_物料流线` | `MaterialFlowSpec` | 流线名称、流线类型（工艺路线/起止车次/主观关系）、起点工位（名称或编码）、终点工位（名称或编码） | 流线编码、物料（工艺路线与主观关系必填）、搬运设备（工艺路线与起止车次必填）、流量系数（工艺路线必填）、周期车次（起止车次必填）、单元载量（选填覆写设备默认）、密切度等级（`A/E/I/O/U/X`，主观关系必填）、评估人（主观关系默认新建默认评估人） |
| `6_空间约束规则` | `SpatialConstraintRule` | 规则名称、规则类别（安全隔离/防污染/噪热振/消防/工艺邻近）、工位A、工位B、最小距离(m)、严重级别（硬门控/预警） | 规则编码、测距基准（边缘净距/中心距，默认边缘净距 `edge_to_edge`）、最大距离(m)、触发说明、系统动作、现场处理（留空时按规则类别自动补齐三段式中文说明） |

### 3.2 两阶段导入机制（Dry-Run 预检 → 原子落盘）

1. **阶段一：只读预检（`dryRun=true`，默认预览）**
   - 校验文件大小（`≤ 5 MB`）与扩展名（`.xlsx`），使用 `openpyxl.load_workbook(..., data_only=True)` 解析；
   - 按固定依赖顺序校验：**项目信息 → 工位与区域 → 物料与产量 → 搬运设备 → 物料流线 → 空间约束规则**；
   - 所有错误收集为**中文逐行定位清单**（`sheet`、`row`、`column`、`severity`: `error`/`warning`、`message`），例如：“`5_物料流线` 第 7 行【终点工位】：找不到名为「涂装线」的工位，请先在 `2_工位与区域` 登记”；
   - 若存在任意 `error`，返回完整错误清单且**零落盘**；若仅存在 `warning`（如“3 个工位未填坐标，已自动排入南侧暂存带”），在预检结果中明确提示并允许用户确认落盘。
   - **缺坐标工位自动暂存带排布**：从厂房 `(x=2.0, y=2.0)` 起按实际宽高 + `1.5 m` 间距从左到右、从下到上网格排布，确保彼此零重叠；并标出“待人工拖拽确认位置”提醒。
   - **更新既有工作区案例模式（`mode="update_anchors"`）**：保留目标工作区情景既有 `placements` 坐标与走廊图；同名/同编码工位仅更新主锚点属性，新增工位追加放置到暂存带，被移除工位从放置表移除并在预检摘要中列出影响条数；落盘前明确提示“更新主锚点将使历史治理签认自动标记为已过期（`stale`）”。

2. **阶段二：确认落盘（`dryRun=false`）**
   - 再次在后端执行全量契约校验（`validate_anchors` + `validate_assumptions` + `validate_view(..., "layout_2d")` + `validate_case_package`），经暂存目录原子落盘；
   - 同步计算并返回一个确定性初始评估回执摘要，供前端导入完成后直接点击「打开工作台」。

3. **权威与溯源标记规则**
   - 所有通过 Excel 导入生成的主锚点记录，统一写入 `sourceSystem: "excel-template-import"`、`sourceRecordId: "<sheet>!R<row>"` 与 `standardMapping`；`authorityStatus` 与 `temporalGroup` 默认设为 `candidate_not_approved` + `historical_current_state`（若用户显式选择“作为已核实台账导入”则可设 `field_verified`，但严禁自动设为 `approved`）。

---

## 4. `CDM_UNS` 静态快照只读适配器（`engine/adapters/cdm_uns_adapter.py`）

### 4.1 业务定位与隔离原则

该适配器是**零网络、纯文件级、只读**转换器：接收上游 `CDM_UNS` 导出的标准 `.json` 快照文件（不直连任何线上数据库或 MQTT/UNS  Broker），按 ISA-95 / IEC 62264 对象族映射为本平台的纯主锚点集合（`anchors.json`），同时生成结构化的**映射覆盖率报告与跳过清单**。

### 4.2 标准对象映射矩阵

下表定义 `CDM_UNS` 静态快照中常见集合到 Layout 主锚点对象的单向映射规则；未识别或缺少必填属性的上游字段一律不写入主锚点（严守白名单封口约束），并计入跳过/忽略统计。

| `CDM_UNS` 上游集合 / 概念 | Layout 目标主锚点 | 关键字段映射与默认值 |
| :--- | :--- | :--- |
| `equipment` / `workUnits` / `workCenters` / `locations` | `ManufacturingRole` + `PhysicalAsset`（如含型号/资产编号） | `code`/`id` → `id` + `roleCode`（转小写短横线）；`name` → `displayName`；`hierarchy`/`isa95Scope` → `hierarchyScope`；`class`/`type` 映射 `spaceClass`（缺省 `workstation`） |
| `materials` / `products` | `MaterialDefinition` | `code`/`id` → `id` + `materialCode`；`name` → `displayName`；`category` → `materialClass`（缺省 `wip`）；`plannedQty` → `plannedVolumePerPeriod` |
| `materialHandlingEquipment` / `transporters` | `HandlingEquipmentProfile` | 保留速度、载量、尺寸与成本；缺省字段按 `transportMode` 补齐参考默认值，并在覆盖率报告中标记 `defaultedFields` |
| `bopRoutes` / `routings` / `operations` | `BOPRoute` + `OperationDefinition` + 推导 `MaterialFlowSpec` | 若上游直接提供 `materialFlows` / `fromToTrips` 则优先直映；若仅提供带顺序的工艺路线步骤，则按相邻工序自动派生 `process_routing` 流线并标注来源 |
| `constraints` / `safetyRules` | `SpatialConstraintRule` | 保留起止工位引用、最小距离与严重度；缺省说明时补齐三段式中文说明 |
| 未知集合 / 工具专属扩展键 | 不写入主锚点 | 记录到映射报告 `skippedCollections` / `ignoredFields`，严守双向命名空间禁区 |

### 4.3 溯源与预检流程

- 所有转换后的主锚点对象记录 `sourceSystem: "cdm-uns-snapshot"`、`sourceRecordId`（保留上游原始 ID）、`standardMapping.sourceStandard`（优先保留上游声明，缺省 `"ISA-95 / CDM_UNS"`），且 `authorityStatus` 最高标为 `field_verified`（若含默认值补齐项则标为 `candidate_not_approved`）。
- 同样遵循 **Dry-Run 预检 → 确认落盘** 两阶段模式；对缺失平面坐标的工位沿用 §3.2 的暂存带无重叠自动排布算法。

---

## 5. 底图垫图校准与画布走廊骨架编辑

### 5.1 底图上传与安全校验

- 仅允许向**工作区可写案例**上传底图（只读基准返回 `403`）；
- 格式限制：仅支持 PNG、JPEG、WebP（前端 `accept=".png,.jpg,.jpeg,.webp"`，后端同时检查文件后缀与 **Pillow 真实图像头解码**，拒绝伪装文件）；
- 大小与尺寸限制：单文件 `≤ 10 MB`，像素边长建议 `≤ 8192 px`；
- 存储路径：`output/workspaces/<case_id>/assets/floorplan_<sha256前8位>.<ext>`（禁止使用用户原始文件名落盘，防路径穿越）；
- 读取接口：`GET /api/cases/{case_id}/assets/{filename}` 严格正则校验 `filename` 仅含安全字符与允许后缀、并确认解析后路径位于该案例 `assets/` 目录内。

### 5.2 两点标尺校准（复用冻结 `layout_2d.backgroundLayer`）

冻结契约 `profiles/schemas/views/layout_2d.schema.json` 已原生定义 `backgroundLayer`（无需修改 Schema）：

```json
{
  "sourceUri": "/api/cases/my_shop/assets/floorplan_a1b2c3d4.png",
  "calibrationPoints": [
    { "pixelX": 120, "pixelY": 860, "worldX": 0.0, "worldY": 0.0 },
    { "pixelX": 920, "pixelY": 860, "worldX": 40.0, "worldY": 0.0 }
  ],
  "opacity": 0.35
}
```

**像素 → 米制世界坐标相似变换（处理 Y 轴翻转）**：
由于图像像素坐标系原点在左上角（Y 向下），而 Layout 世界坐标系原点在厂房左下角（Y 向上），校准算法先将像素点做 Y 翻转（$\tilde{y} = -y_p$），再由两点 $P_1, P_2$ 与对应世界坐标 $W_1, W_2$ 求解唯一等比例相似变换（比例尺 $s$、旋转角 $\theta$、平移 $t$）：
- 若两像素点距离 $< 10\text{ px}$ 或两世界点距离 $\le 0.01\text{ m}$，前端拒绝提交并中文提示“两个标定点的距离过近，请重新选取跨度更大的已知尺寸两端”；
- 计算得每像素对应米数 `metersPerPixel` 并在校准面板直观回显（例如 `1 像素 ≈ 0.050 米，当前底图覆盖约 60.0 × 36.0 米`），方便用户肉眼核对比例尺是否合理。
- 底图渲染在画布最底层 `#layer-background`（低于网格与障碍层），支持透明度滑块（`0%–100%`）与显隐开关（复用既有图层弹层）。
- 显式声明边界：**底图仅用于视觉垫图描图，不参与几何碰撞与自动寻路计算；修改 `backgroundLayer` 会更新 `layout2dViewSha256`**（因此会正确触发既有治理签认过期提醒）。

### 5.3 画布草稿态走廊骨架编辑

在阶段 2 既有 7 层矢量画布上，**仅在可写草稿情景**提供简洁的走廊编辑工具（只读基准禁用编辑）：
- **新增节点（`N` 或工具栏「加节点」）**：点击画布空白处（遵循既有放置优先与 `0.5 m` 网格吸附）新建走廊节点，可选类型：`交叉口 (intersection)`、`门洞 (door)`、`接入点 (dock_access)`、`必经途经点 (waypoint)`。
- **拖拽节点**：选中走廊节点拖动时，实时更新其 `(x, y)`，并自动重算与该节点相连各边的欧氏参考长度 `lengthM`（除非用户勾选了“锁定手动长度”）。
- **连接通道边（`E` 或工具栏「连通道」）**：依次点击起点节点与终点节点即可新建双向通道边；默认净宽 `3.5 m`、限高 `4.5 m`、通行方式含 `forklift/agv/manual_cart/pedestrian`、`costMultiplier: 1.0`。
- **编辑通道边属性（复用右侧 Inspector）**：支持修改名称标签、净宽(m)、限高(m)、单向/双向（`oneWay`）、通行方式多选（勾选/取消 `forklift`、`agv`、`manual_cart`、`pedestrian`）、代价倍率、长度(m) 与方向翻转按钮。
- **删除节点/通道边**：删除通道边直接移除；删除节点时经 Radix `AlertDialog` 二次确认，同步清理以该节点为端点的关联通道边（避免悬空 `fromNodeId/toNodeId`）并给出受影响边数与流线预警。
- **统一状态闭环**：全部走廊编辑动作均压入既有 `history / future` 撤回重做栈，接入 150ms 防抖 `evaluate_draft` 实时试算，且受 `saveGuard.ts` 统一保存门控保护。

---

## 6. 阶段 4A 新增 REST API 契约（7 个端点，全系统 27 → 34 个）

阶段 4A 新增 7 个路由，保持阶段 1–3 既有 **27 个**业务接口向后兼容、零破坏变更。

下表列出全部新增接口的用途、安全约束与响应形态。

| # | 方法与路径 | 用途 | 关键请求体 / 参数 | 响应与安全约束 |
| :---: | :--- | :--- | :--- | :--- |
| 28 | `POST /api/cases` | 新建工作区空白案例 | `{ caseId, caseName, floorWidthM, floorLengthM, evaluationPeriod?, periodWorkHours?, periodsPerYear?, targetUtilization?, dataOrigin?, includeDefaultEquipment?, includePerimeterAisle?, includeDefaultPeakAssumption? }` | `201` 返回案例详情摘要；重名返回 `409`；非法 ID 返回 `400`；契约失败 `422`；仅写 `output/workspaces/` |
| 29 | `GET /api/templates/excel` | 下载标准化 6 页签 Excel 导入模板 | 可选 `?withSamples=true` | 返回 `.xlsx` 二进制流（`Content-Disposition: attachment`） |
| 30 | `POST /api/cases/import/excel` | Excel 两阶段预检或导入落盘 | `multipart/form-data`：`file`、`dryRun`（默认 `true`）、`mode`（`create_case` / `update_anchors`）、`targetCaseId?`、`ignoreSampleRows?`、`authorityStatusDefault?` | `dryRun=true` 零落盘返回 `{ valid, summary, issues[], preview? }`；`dryRun=false` 有错误返回 `422`、通过返回 `201/200` 与回执摘要；企图更新只读基准返回 `403` |
| 31 | `POST /api/cases/import/cdm-uns` | `CDM_UNS` 静态快照两阶段预检或导入 | `multipart/form-data` 或 JSON：`file` / `snapshot`、`dryRun`、`mode`、`targetCaseId?`、`floorWidthM?`、`floorLengthM?` | 零网络纯文件转换；返回 `{ valid, coverageReport, skippedCollections[], ignoredFields[], issues[], summary }` |
| 32 | `POST /api/cases/{case_id}/assets/floorplan` | 上传工作区案例底图（PNG/JPEG/WebP） | `multipart/form-data`：`file`（≤ 10 MB） | 只读基准 `403`；Pillow 验图失败/格式不支持 `400`；超限 `413`；返回 `{ filename, url, widthPx, heightPx }` |
| 33 | `GET /api/cases/{case_id}/assets/{filename}` | 读取案例底图资源 | 路径 `case_id`、`filename` | 正则 + `resolve()` 防路径穿越（非法 `400`）；仅允许 png/jpg/jpeg/webp |
| 34 | `DELETE /api/cases/{case_id}` | 删除工作区自建案例 | 路径 `case_id` | 仅允许删除**仅存在于 `output/workspaces/`** 的自建案例（基准/示例案例一律 `403`）；清理该案例工作区目录及关联临时底图 |

> **说明（底图校准与走廊编辑落盘）**：`backgroundLayer` 与 `aisleGraph` 均为 `layout_2d` 既有字段，保存与试算直接复用阶段 2 既有接口 `POST .../evaluate` 与 `PUT .../views/layout_2d`，无需额外新增接口。

---

## 7. 分期实施计划（4A-1 / 4A-2）与双层验收标准

下表将阶段 4A 拆分为两期，每期均独立可测、可审。

| 期次 | 目标与交付范围 | 主要涉及目录 | 完成标准 |
| :--- | :--- | :--- | :--- |
| **阶段 4A-1** | **建案引擎、6 页签 Excel 模板与导入、`CDM_UNS` 静态适配器与 7 个新 REST 接口**：实现 `case_builder.py`、`template_exporter.py`、`excel_importer.py`、`cdm_uns_adapter.py`、路由模块 `web/api/routers/import_cases.py`（#28–#34）与全量后端测试 | `engine/parsers/`、`engine/exporters/`、`engine/adapters/`、`web/api/`、`tests/` | 新增 `test_case_builder.py`、`test_excel_import.py`、`test_cdm_uns_adapter.py` 及 API 扩充测试；全量 `pytest` 与 `ruff` 全绿；冻结基准零改动 |
| **阶段 4A-2** | **前端建案向导、导入预览弹窗、底图两点校准与画布走廊编辑**：在顶栏/案例切换区增加「新建案例 / 导入数据」入口与模板下载；增加两阶段预检错误表（中文逐行定位）；画布增加底图图层渲染 + 两点标尺校准弹窗 + 走廊节点/边创建、拖拽、属性编辑与删除；完成 `1440×900` 浏览器从零建案端到端实测并留档 `docs/evidence/stage4a-verification.md` | `web/ui/src/api/`、`web/ui/src/components/`、`web/ui/src/store/`、`web/ui/src/pages/`、`docs/evidence/` | `vitest` + `tsc --noEmit && vite build` 零错误；7 条验收标准全部通过；控制台 0 error |

### 7.1 阶段 4A 必过验收标准（7 条，业务与工程双层对照）

1. **空白新建案例即用**：业务侧在工作台填好厂房长宽与名字后，几秒内就能得到一个带外墙和基础环形通道的新车间草稿，并可马上往里拖工位、跑算账；工程侧 `POST /api/cases` 仅写入 `output/workspaces/<case_id>/`，全量通过 `validate_case_package()`，删除自建案例不影响任何基准案例。
2. **Excel 模板下载与往返一致**：业务侧下载的 6 页签中文表格能直接用 Excel 打开看到下拉选项和示例行，填完回导无需改格式；工程侧 `GET /api/templates/excel` 生成合法 `.xlsx`，将模板示例导入新建案例后成功生成合规案例包并通过评估接口算出确定性 KPI（无 `NaN`/无契约错误）。
3. **Excel 错误逐行中文拦截且零残骸**：业务侧故意在流线表里写错一个不存在的工位名或填负数速度，预检表能准确指出“第几页第几行哪一列错了”且不会建出半成品烂案例；工程侧 `dryRun=true` 与 `dryRun=false` 遇到错误均返回结构化中文错误列表（`422` 或 `valid=false`），工作区目录无残留文件。
4. **`CDM_UNS` 快照离线导入与白名单封口**：业务侧上传一份含多余未知字段的 `CDM_UNS` 静态快照，系统能把工位、物料、设备与流线映射进来，同时明确汇报哪些字段被忽略、哪些缺坐标工位放进了暂存带；工程侧 `cdm_uns_adapter.py` 全程零网络调用，输出 `anchors.json` 严格通过白名单封口校验，无跨专业前缀渗漏。
5. **底图上传安全与两点校准精度**：业务侧上传一张车间平面图，在图上点已知宽度两头并输入米数，底图按真实比例尺精准贴在网格下方且可调透明度；工程侧拒绝非图像伪装文件与 `> 10 MB` 文件，路径穿越返回 `400`，两点相似变换（含 Y 轴翻转）误差 `< 1e-6 m`（前端单测覆盖）。
6. **画布走廊骨架编辑闭环**：业务侧可以在草稿车间里自己加走廊路口、连出单向或窄门通道、改净宽限高，删除路口时会自动清理断连线段并提醒受影响流线；工程侧走廊增删改接入 `history/future` 撤回重做、150ms 防抖试算与 `saveGuard.ts`，`PUT views/layout_2d` 过 Schema 校验且绝无悬空节点引用。
7. **基准保护、业务视角脱敏与全量回归**：业务侧无法通过导入/上传/删除影响任何基准案例，新建与导入界面默认业务视角不直出内部英文枚举和路径；工程侧只读基准一律 `403`，后端 `pytest` + `ruff` 与前端 `vitest` + `npm run build` 全绿，`bm_mfg_wh_01` 9 份 JSON SHA-256 零变动，完成 `1440×900` 端到端实测留档 `docs/evidence/stage4a-verification.md`。
