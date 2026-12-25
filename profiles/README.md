# Layout JSON Schema 契约文件集（`profiles/`）

存放 Layout 平台全部主锚点、专业外挂视图、假设包、规范关系注册表及确定性计算回执的机器可读契约定义（统一采用 JSON Schema Draft 2020-12）。

## 目录结构

| 路径 | 用途 |
| :--- | :--- |
| `canonical_relations.json` | 规范关系注册表（v0.1.0）：定义 9 条 `approved` 关系族、1 条 `pendingReview` 预留关系及禁用的宽泛关系名 |
| `schemas/common/metadata.schema.json` | 共享元数据定义：`IdentityRef`、`BaseEntity`、`DataOrigin`、`AuthorityStatus`、`TemporalGroup`、`Point2D`、`Polygon2D`、`IoPort`、`BusinessExplanation`、`InputHashes` |
| `schemas/objects/*.schema.json` | 10 个主锚点对象契约（5 个复用/对齐 `CDM_UNS`/ISA-95，5 个为设施布局规划域扩展） |
| `schemas/views/*.schema.json` | 5 类专业外挂视图契约（`layout_2d`、`heatmap_viz`、`solver_opt`、`des_sim`、`blender_3d`） |
| `schemas/bundles/*.schema.json` | 3 个文件级容器与回执契约（`anchors_bundle`、`assumptions_bundle`、`calculation_receipt`） |

## 校验封口约定（与 `C:\AI\CDM_UNS` 一致）

1. **顶层 `unevaluatedProperties: false`**：全部主锚点对象 Schema 采用 `allOf: [BaseEntity, 专有属性分支]` 组合结构，并在**顶层**声明 `"unevaluatedProperties": false`。禁止在 `allOf` 第二个子分支内误写 `"additionalProperties": false`，否则会将继承自 `BaseEntity` 的公共字段误判为非法多余键。
2. **外挂视图单向引用**：所有专业视图仅通过 `targetRef: { kind, id, revision }` 单向引用 `anchors.json` 中已登记的主锚点，并禁止重定义上游权威属性。
3. **双向命名空间禁区扫描**：校验器层配合执行前缀禁区检查，主锚点禁止出现 `canvas`、`svg`、`dxf`、`wmf`、`heatmap`、`color`、`solver`、`simio`、`des`、`vc`、`blender`、`gltf`、`usd`、`mesh`、`camera`、`conceptual` 开头字段。
4. **分视图哈希回执**：计算回执中的 `inputHashes` 按文件分别记录 SHA-256，确保局部专业视图变更仅使对应专业计算结果失效。
