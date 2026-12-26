# 车间 CAD（DXF）矢量直读与图层语义映射设计（阶段 4C）

- 文档版本：`v0.3`（**4C-1 / 4C-2 实施回写**）
- 更新日期：`2026-12-26`
- 状态：**设计已评审定版；4C-1（后端）与 4C-2（前端）已实施并留档**（`docs/evidence/stage4c1-verification.md`、`docs/evidence/stage4c-verification.md`）；本文件不改动任何代码与冻结资产
- 上游依据：[stage4a-case-authoring-and-import-design.md](stage4a-case-authoring-and-import-design.md)（v0.1，底图垫图与两阶段导入）、[stage4b-advanced-solvers-and-excel-export-design.md](stage4b-advanced-solvers-and-excel-export-design.md)（v0.2，情景级回传与落盘）、[data-contract-and-views.md](data-contract-and-views.md)、[metrics-and-routing-spec.md](metrics-and-routing-spec.md)
- 触发原因：阶段 4A 明确「首期仅支持 PNG/JPEG/WebP 平面图底图，CAD DWG/DXF 留待后续」；本设计给出 DXF 矢量直读通道的完整定版边界、接口契约与验收口径

> **变更记录（v0.1 → v0.2）**
> 1. **依赖策略定版**：`ezdxf` 列为可选依赖，函数体内动态导入；新增 `probe_dxf()` 并在 `#35` 返回 `dxfImport` 能力状态，缺包时 `#38` 返回 `503 DXF_ENGINE_UNAVAILABLE`，不影响平台其余功能。
> 2. **坐标变换升级为刚体保真变换**：缩放比例唯一由 `unit` 决定，对齐改为单基准点平移 + 可选逆时针旋转角 `rotationDeg`；可选 `scaleCheck` 仅用于比例尺核验（偏差 > 1% 报错 `SCALE_CHECK_MISMATCH`），绝不静默拉伸 CAD 坐标。
> 3. **走廊自动求交打断（planar noding）**：对 `aisle` 图层线段在交叉口与 T 型垂足处（容差 `1e-3 m`）确定性打断成节点，避免未切断的十字/T 字走廊导入后断路。
> 4. **障碍几何补全**：支持 `CIRCLE` 圆柱离散为确定性正 12 边形（首点 `0°`）；单线墙图层支持显式填写 `wallThicknessM` 沿中心线双侧偏置生成闭合墙体（未填仍报 `error`，绝不猜测闭合）；拦截自交与退化零面积（`< 1e-4 m²`）多边形。
> 5. **圆弧、合并策略与兜底底图定版**：`arcPolicy` 默认 `"approximate"`（固定弦高容差 `0.01 m` 并记 `warning`），可选 `"reject"`；`mergePolicy` 默认 `"replace_mapped"`；新增可选 `renderFloorplanPng`（用 `Pillow` 将转换后的模型空间渲染为带精确两点标尺的 PNG 底图写入 `backgroundLayer`）。
> 6. **追溯位置与权限口径修正**：映射配置路径与资产引用仅写入 `scenario.yaml`，绝不写入 `anchors.json` 或 `layout_2d.json`；明确允许以只读基准情景为模板在 `output/workspaces/<case_id>/` 生成新草稿（与 `#37` 一致）；补齐默认业务视角脱敏口径与 4C-2 非矩形厂房画布渲染要求；新增 `#40` 列示已保存映射配置，业务接口累计 `37 → 40`。
> 7. **§12 全部 7 项未决问题评审定版**（2026-12-26）。

> **变更记录（v0.2 → v0.3，2026-12-26 实施回写）**
> 1. §5 补「文本解码与换行归一化」：按 `utf-8-sig` → `gb18030` → `cp1252`（`errors="replace"`）顺序解码，并在交给 `ezdxf.read` 前统一换行符为 LF；修复 Windows CRLF 换行 DXF 被误判为 AC1009（R12）且模型空间为空（见 `docs/evidence/stage4c1-verification.md` 第 10 节）。
> 2. §5 补「原点说明与多边形绕向」、§6.2 第 7 条补 `dataOrigin = "simulation"`（4C-1 实现口径回写）。
> 3. §11 补记 `FloorLayer` 实际位于共享场景组件 `web/ui/src/components/canvasScene.tsx`（主画布与只读联动预览共用，`clipPath` id 以 `idPrefix` 隔离）。

> **补丁登记（2026-12-26，阶段 4C 补丁，超出本设计范围）**
> 1. 新增 `#41 DELETE /api/cases/{case_id}/scenarios/{scenario_id}`：仅允许删除工作区草稿情景——只读基准/示例 `403 FORBIDDEN_READONLY_BENCHMARK`、目录不在工作区预期位置 `403 FORBIDDEN_SCENARIO_PATH`、案例只剩最后一个情景 `409 LAST_SCENARIO_NOT_DELETABLE`、该情景仍有排队/运行中寻优任务 `409 SCENARIO_BUSY`；删除后级联清理该情景的 `receipts` / `solver_jobs` / `governance_reviews` 记录（`comparisons` 为案例级快照不动）；工作区已无任何情景时连同空壳工作区目录一并清理，案例回退为只读包（否则零情景案例包加载会触发 `NO_SCENARIOS` 契约失败）。
> 2. 业务接口累计 `40 → 41`（含 `/api/health` 共 42 条）；`web/api/main.py` 描述与 `tests/test_api.py` 路由计数断言（`test_business_route_count_is_40` → `..._is_41`）同步更新。
> 3. 同轮前端补丁：流线与热力分析页预览区新增「热力圆点」开关（行点击仍自动开启，可就地取消）。实施与隔离复测留档见 [stage4c-hotfix-verification.md](evidence/stage4c-hotfix-verification.md)。

---

## 1. 背景与目标

### 1.1 现状

- 平台已具备**位图底图通道**：`#32 POST /api/cases/{case_id}/assets/floorplan` 上传 PNG/JPEG/WebP（≤ 10 MB）→ 两点标尺校准 → 画布最底层 `#layer-background` 垫图 → 人工在画布描出墙体、走廊与工位。
- 该通道**通用但费人工**：任何来源（照片、扫描件、PDF 转图、CAD 导出的 PNG）都能进来，代价是精度依赖两点校准、语义全靠人描。
- 矢量图纸（DXF）已包含图层、块参照、文字与真实尺寸，直读后可省掉「出图 + 描图」两步。

### 1.2 目标

在**不破坏冻结契约、不引入猜测**的前提下，新增 **DXF 矢量直读通道**：把「图片 + 人工描图」升级为「矢量 + 图层语义映射表」，产出**未批准候选草稿情景**，全部几何与指标仍由阶段 1 确定性引擎权威复核。同时提供可选「DXF 转精确标尺 PNG 底图」兜底模式，兼容图层混乱的老厂图纸。

### 1.3 非目标（首期明确不做）

| 不做 | 原因 |
| --- | --- |
| **DWG 直读** | 二进制私有格式、版本繁多，Python 生态无可靠纯 Python 读取器；首期给出在 AutoCAD / 浩辰 / 中望中另存为 DXF（2010/2018 ASCII）的中文指引，后续单独立项评估转换器 |
| **自动识墙 / 自动矢量化** | 属 `docs/web-workbench-design.md` 的后续规划；猜测几何会污染 `layout_2d`，而几何参与碰撞、寻路与权威复核 |
| **AI / 大模型猜图层语义** | 违反「不猜测、宁可报问题」约定；映射必须由人确认 |
| **PDF 矢量直读** | 与 DXF 同类问题（语义缺失），首期请先转 PNG 走底图通道或转 DXF |
| **修改冻结 Schema** | `profiles/` 19 份 Schema 与基准 9 份 JSON 一律不动 |

---

## 2. 范围与边界

### 2.1 只读边界

- **严禁修改**：`profiles/`（19 份 Schema）、`cases/benchmarks/bm_mfg_wh_01/`（9 份 JSON）、`docs/pdf/`、`data/raw/`、`docs/hex/`。
- `engine/` 仅新增 DXF 解析器模块（不修改阶段 1 寻路与指标口径）；`web/api/` 新增接口与能力探测扩展；`web/ui/` 新增导入向导并升级非矩形厂房边界绘制。
- 项目 `output/` 仍是唯一落盘位置；基准案例永不被覆写。

### 2.2 依赖边界（定版）

- **本机环境**：`ezdxf` 未安装、`shapely` 未安装、DWG 转换器（`dwg2dxf` / ODA File Converter / LibreDWG）缺席；已有 `numpy` / `Pillow` / `openpyxl`。
- **可选依赖策略**（效仿 `engine/solvers/gurobi_solver.py`）：
  - 在 `pyproject.toml` 的 `[project.optional-dependencies]` 中新增 `cad = ["ezdxf>=1.3"]`（具体版本在 4C-1 实施时按实测安装环境锁定）。
  - 解析器**不在模块导入期**引入 `ezdxf`，改为在函数体内动态 `import ezdxf`。
  - 提供 `probe_dxf()`，返回 `{"available": bool, "version": str | None, "reason": str | None}`；缺包时返回 `{"available": False, "version": None, "reason": "EZDXF_NOT_INSTALLED"}`。
  - 在 `#35 GET /api/solvers/capabilities` 响应体中增加 `dxfImport: probe_dxf()` 字段（不增加路由数）。
  - 未安装 `ezdxf` 时平台其余所有功能照常启动与运行；调用 `#38` 时返回 `503 DXF_ENGINE_UNAVAILABLE` 并附中文安装指引，绝不崩溃。
- **不引入** `shapely` 与任何 DWG 转换器：平面求交打断、正 12 边形、双侧偏置与自交校验均使用纯 Python 确定性几何实现（复用 `engine/solvers/geometry.py`）。

### 2.3 治理边界（与文件格式无关，DXF 同样适用）

1. **两阶段**：`dryRun=true` 严格零写盘（不落原始 DXF、映射 JSON 或渲染 PNG）、逐条中文报问题；`dryRun=false` 仅在 `errorCount = 0` 时落盘。
2. **只落未批准草稿**：`authorityStatus = candidate_not_approved`、`temporalGroup = projected_suggestion`，记录 `parentScenarioId` 与 `importSource: dxf`；**绝不覆写只读基准**。采用与 4B `#37` 相同的「以源情景为模板生成工作区新草稿」模型（细节见 §6.2 与 §6.3）。
3. **权威复核**：落盘前后均执行 `validate_view(..., "layout_2d")` 与 `evaluate_scenario`；净距违约、混行/逆流冲突、不可达流线、通道负荷等指标**一律由引擎重算，不采信 CAD 内任何数字**。
4. **冻结契约无私有字段容身之地**：`views/layout_2d.schema.json` 顶层与各对象均为 `additionalProperties: false`，因此 **DXF 专属信息不得写入 `layout_2d.json`**；来源与资产引用写入 `scenario.yaml`（`importSource`、`importAssetRef`、`importMappingRef`、可选 `importFloorplanRef`），原始文件与映射配置写入工作区 `assets/`（SHA-256 前缀命名）。
5. **主锚点禁用键前缀含 `dxf`**（`engine/contracts.py` 的 `FORBIDDEN_ANCHOR_KEY_PREFIXES`）：不得向 `anchors.json` 新增任何 `dxf*` 字段。
6. **签认过期提醒**：改动 `layout_2d.json` 会更新 `layout2dViewSha256`，正确触发既有治理签认过期提醒。

---

## 3. 业务旅程（业务视角）

1. **准备图纸**：制图方按图层规范出 DXF；只有 DWG 时在 AutoCAD / 浩辰 / 中望中另存为 DXF（2010/2018 ASCII）。
2. **上传并查看图层清单**：上传 `.dxf` → 系统解析模型空间，返回图层统计（每个图层的实体数、类型分布、闭合数、圆/圆弧数、块名、包围盒与 `$INSUNITS` 探测值）。此时**不落盘**。
3. **填写语义映射表与刚体对齐（必填）**：为每个图层选择语义角色（下拉枚举），补齐 CAD 里没有的业务属性（图纸单位、基准点与旋转角、通道净宽/通行方式/单向/成本系数、障碍类型、可选单线墙厚等）；也可直接载入之前保存的映射配置 JSON 复用。
4. **预检复核（零写盘）**：系统按映射表执行刚体换算、走廊求交打断与障碍生成，逐条用中文报出问题（定位到图层 + 实体句柄/序号 + 坐标），显式列出「已忽略的图层与实体数」与「打断路口数 / 圆弧近似数」——**绝不静默丢图**。
5. **采纳为草稿**：预检通过后填草稿编号与名称 → 落盘为未批准候选情景 → 自动切回画布复核（若含非矩形厂房边界，画布按真实多边形显示）。
6. **后续**：工位与流线仍需在画布或 Excel 通道补齐（见 §4.2），补齐后保存、复核、签认。

> **脏图纸兜底旅程**：当老厂图纸所有线条都堆在 `0` 层无法做图层映射时，可在向导中开启「同步渲染为精确标尺底图」，把转换后的图纸渲染为带精确两点米制标尺的 PNG 垫图写入 `backgroundLayer`，免去手工截图与两点校准。

---

## 4. 刚体坐标变换与语义映射表（核心设计）

### 4.1 为什么必须由人填

CAD 图纸只有图层与几何，**没有业务概念**；而冻结契约要求的一批业务属性在 CAD 里根本不存在（见下表）。因此映射表是**必填输入**，不是可选优化。

| 契约必填项 | CAD 里有吗 | 处置 |
| --- | --- | --- |
| `coordinateSystem.unit = "m"`（常量） | `$INSUNITS` 常常是「未指定」 | **人填单位**（毫米/厘米/米/英寸），系统按精确比例换算为米 |
| `coordinateSystem.originLabel`（必填字符串） | 无 | **人填原点说明**，配合刚体单基准点平移与旋转角 |
| `obstacles[].obstacleType`（`wall` / `column` / `no_go_zone` / `safety_barrier` / `cleanroom_wall`） | 无 | **人按图层指定** |
| `obstacles[].blocksRouting`（必填布尔） | 无 | **人按图层指定**（默认建议 `true`，但必须确认） |
| `aisleGraph.edges[].widthM`（必填，> 0） | 线宽不是通道宽，**不得推断** | **人按图层给默认值** |
| `aisleGraph.edges[].allowedModes`（必填，≥ 1 项，枚举 `manual_cart` / `pallet_jack` / `forklift` / `agv` / `conveyor` / `crane` / `pedestrian`） | 无 | **人按图层给默认值** |
| `aisleGraph.edges[].oneWay` / `costMultiplier`（必填） | 无（有向线段方向可作建议） | **人按图层给默认值** |
| `aisleGraph.edges[].heightLimitM`（可选，> 0） | 无 | 人按图层选填 |
| `aisleGraph.nodes[].nodeType`（可选枚举 `intersection` / `door` / `dock_access` / `elevator` / `waypoint`） | 无 | 人按图层指定或留空 |

### 4.2 首期能力边界：只落三类几何（加可选底图）

| 契约字段 | 首期是否由 DXF 生成 | 说明 |
| --- | --- | --- |
| `floorBoundary` | **可选**（仅当映射表显式指定 `floor_boundary` 图层时覆盖，否则沿用源情景） | 至多 1 个闭合且非自交的 `Polygon2D`（≥ 3 个 `{x, y}` 点）；超过 1 个报 `error` |
| `obstacles` | **是** | 闭合多段线、圆柱 `CIRCLE`（正 12 边形，首点 `0°`）、或显式填了 `wallThicknessM` 的单线墙 → 障碍面；`obstacleId` 由 `<图层 slug>-<序号>` 生成，须满足 `ID_PATTERN = ^[a-zA-Z0-9_-]{1,64}$` |
| `aisleGraph.nodes` / `edges` | **是** | 支持 `LINE` / `LWPOLYLINE` / `POLYLINE`；先执行确定性**线段求交打断（planar noding，容差 `1e-3 m`）**，再合并重合端点并去重零长度边；`lengthM` 由两端点欧氏距离计算；其余属性来自映射表 |
| `placements`（工位） | **否（首期不生成）** | 契约要求 `targetRef` 指向**既有主锚点实体**且 `ioPorts` 必填；DXF 不能凭空造工位，也**不得伪造端口**。工位仍走 Excel 通道或画布 |
| `backgroundLayer` | **可选（兜底模式）** | 仅当 `renderFloorplanPng = true` 时，用 `Pillow` 渲染转换后的模型空间几何为 `dxf_floorplan_<sha8>.png` 并自动填入精确 2 点世界坐标标尺；原有位图上传通道并行保留 |

块参照（`INSERT`）与文字（`TEXT` / `MTEXT`）首期**只作为「工位候选提示」写进预检报告**（块名、插入点、旋转角、附近文字），供人工后续建位参考，**不落盘为 `placements`**。

### 4.3 映射表结构（定版）

```json
{
  "unit": "mm",
  "origin": {
    "label": "DXF 原点对齐厂房西南角",
    "dxfX": 0.0,
    "dxfY": 0.0,
    "worldX": 0.0,
    "worldY": 0.0,
    "rotationDeg": 0.0
  },
  "scaleCheck": {
    "dxfX2": 12000.0,
    "dxfY2": 0.0,
    "expectedDistanceM": 12.0
  },
  "layers": [
    { "layer": "A-BOUNDARY", "role": "floor_boundary" },
    { "layer": "A-WALL", "role": "obstacle", "obstacleType": "wall", "blocksRouting": true, "wallThicknessM": 0.24 },
    { "layer": "A-COL",  "role": "obstacle", "obstacleType": "column", "blocksRouting": true },
    {
      "layer": "AISLE",
      "role": "aisle",
      "widthM": 3.5,
      "allowedModes": ["forklift"],
      "oneWay": false,
      "costMultiplier": 1.0,
      "nodeType": "intersection"
    },
    { "layer": "A-DOOR", "role": "ignore" },
    { "layer": "MACHINE", "role": "station_hint" },
    { "layer": "TEXT-NAME", "role": "label_hint" }
  ],
  "arcPolicy": "approximate",
  "mergePolicy": "replace_mapped",
  "renderFloorplanPng": false
}
```

**刚体保真变换公式**（绝不拉伸 CAD 比例尺）：

- 缩放系数 $s$ **唯一**由 `unit` 决定：`mm → 0.001`、`cm → 0.01`、`m → 1.0`、`inch → 0.0254`。
- 对任意 DXF 点 $(x, y)$：先平移至基准点再乘 $s$，绕世界原点逆时针旋转 `rotationDeg`，最后平移至 `(worldX, worldY)`：
  $$dx = (x - \text{dxfX}) \cdot s,\quad dy = (y - \text{dxfY}) \cdot s$$
  $$X = \text{worldX} + dx \cos\theta - dy \sin\theta,\quad Y = \text{worldY} + dx \sin\theta + dy \cos\theta$$
- 若提供可选 `scaleCheck`（`expectedDistanceM > 0`），计算缩放后距离 $d_{\text{scaled}} = s \cdot \sqrt{(\text{dxfX2} - \text{dxfX})^2 + (\text{dxfY2} - \text{dxfY})^2}$；当 $|d_{\text{scaled}} - \text{expectedDistanceM}| / \text{expectedDistanceM} > 0.01$ 时报阻断性 `error`（`SCALE_CHECK_MISMATCH`），提示检查 `unit` 选择，**绝不据此反推拉伸系数**。

**图层角色枚举（业务视角中文标签）**：
`floor_boundary`（厂房边界）/ `obstacle`（建筑障碍）/ `aisle`（走廊通道）/ `station_hint`（工位候选提示，不落盘）/ `label_hint`（名称标注提示，不落盘）/ `ignore`（忽略）。

**必填校验规则**：
- `unit` 必填，枚举 `mm` / `cm` / `m` / `inch`。
- `origin` 必填（含非空 `label` 与数值坐标 `dxfX/dxfY/worldX/worldY`），`rotationDeg` 缺省 `0.0`，合法范围 `[-360, 360]`。
- 角色为 `obstacle` / `aisle` 的图层，其附加属性必填（见 §4.1）；`wallThicknessM` 为可选（填了则必须 `> 0`，未填时未闭合单线一律报 `error`）。
- 未出现在映射表中的图层一律按 `ignore` 处理，但**必须在预检报告显式列出**（图层名 + 实体数）。
- 当 `renderFloorplanPng = false` 时，至少要有一个 `floor_boundary`、`obstacle` 或 `aisle` 图层，否则预检报「本次导入不会产生任何几何」。

**合并策略（`mergePolicy`）**：
- 默认 `"replace_mapped"`：仅替换本次映射中实际覆盖的域（有 `floor_boundary` 图层才替换 `floorBoundary`；有 `obstacle` 图层才替换 `obstacles`；有 `aisle` 图层才替换 `aisleGraph`），保留未映射域与源情景既有 `placements` 与 `flowOverrides`。
- 预检时对合并后的完整 `layout_2d` 调用 `evaluate_scenario`：若既有 `placements` 与新导入障碍重叠或越出新厂房边界，**不阻断落盘**，而是在 `evaluationPreview` 与 `warnings` 中明确告警（交由画布人工微调）。

### 4.4 降低人工量与配置追溯

1. **规则建议（只建议、不自动生效）**：按图层名关键字（如含 `WALL` / `墙` / `COL` / `柱` / `AISLE` / `通道` / `BOUND` / `边界`）、线型、是否闭合给出默认选项，**必须人点确认**才生效。
2. **映射配置复用与审计落点**：原始 DXF 与映射配置随案例存于 `output/workspaces/<case_id>/assets/`，可通过 `#40` 列示历史配置或直接上传既有 JSON 复用（跨案例复用亦直接上传 JSON）。来源引用记录在 **`scenario.yaml`**（`importSource: dxf`、`importAssetRef`、`importMappingRef`、可选 `importFloorplanRef`），**不写入 `anchors.json` 或 `layout_2d.json`**。
3. **预检只让人处理可疑项**：未闭合多段线、单位未指定、比例尺核验偏差、自交/退化多边形、图纸空间实体、含圆弧、嵌套块、缺失外部参照、疑似图框/标题栏/尺寸标注——逐条中文列出。

---

## 5. 解析规则（确定性、保守）

| 主题 | 规则 |
| --- | --- |
| 空间 | 只读**模型空间**；图纸空间（paperspace/layout）实体忽略，但计入「已忽略」清单 |
| 单位 | 探测 `$INSUNITS` 并回显；为「未指定/0」时**不得默认**，必须由映射表显式传入 `unit` |
| 坐标变换 | 刚体保真变换（见 §4.3）：比例唯一由 `unit` 决定；可选 `scaleCheck` 偏差 > 1% 报 `error`（`SCALE_CHECK_MISMATCH`） |
| 闭合判定 | `LWPOLYLINE` / `POLYLINE` 的闭合标志，或首尾点距离 `≤ 1e-6 m`；未闭合障碍多段线若未显式设置 `wallThicknessM`，一律 `error`，**绝不自动闭合** |
| 圆柱 `CIRCLE` | `obstacle` 图层上的 `CIRCLE` 按固定正 12 边形（首点 `0°`、逆时针）离散为 `Polygon2D`，记一条 `warning`（`CIRCLE_APPROXIMATED`）并说明顶点数与半径 |
| 单线墙偏置 | 仅当 `obstacle` 图层显式填了 `wallThicknessM > 0` 时，将 `LINE` / 开放多段线的每段沿法向双侧各偏置 `wallThicknessM / 2` 生成闭合矩形墙体多边形，记 `warning`（`WALL_OFFSET_APPLIED`） |
| 自交与退化面 | 障碍与 `floor_boundary` 多边形执行自交检测（非相邻边相交）与面积检测（`< 1e-4 m²`），违例一律报 `error`（`SELF_INTERSECTING_POLYGON` / `DEGENERATE_POLYGON`） |
| 走廊求交打断 | `aisle` 图层的所有线段先按**确定性 planar noding（容差 `1e-3 m` = 1 mm）**求交点与 T 型垂足并打断成子线段，再合并重合节点、移除零长度边（`< 1e-3 m`）并去重无向重合边；`splitIntersectionCount` 写入预检摘要 |
| 圆弧与 `bulge` | 由 `arcPolicy` 控制：`"approximate"`（默认）对 `ARC` 与含 `bulge != 0` 的多段线按固定弦高容差 `0.01 m`（1 cm）确定性离散为折线，逐实体记 `warning`（`ARC_APPROXIMATED`）；`"reject"` 一律报 `error`（`ARC_NOT_SUPPORTED`） |
| 块参照 | 按所在图层归类；嵌套深度 `> 3` 报 `error`（`BLOCK_NESTING_TOO_DEEP`）；外部参照（XREF）缺失报 `error`（`MISSING_XREF`）；`station_hint` 只产出候选提示列表，不落盘为 `placements` |
| 文字 | 仅用于名称建议（就近匹配块参照），不参与几何 |
| 尺寸标注/图框/标题栏 | 默认忽略，但必须在报告中显式列出 |
| Z 高程与重复点 | 忽略 Z 高程（记录是否存在非零 Z 的提示）；相邻重复点按 `1e-6 m` 容差合并 |
| 长度与净宽 | `lengthM` 由两端点欧氏距离计算；**`widthM` 只能来自映射表，不得从线宽推断** |
| ID 生成 | `obstacleId` / `nodeId` / `edgeId` 由 `<图层 slug>-<序号>` 生成（slug 仅保留 `[a-zA-Z0-9_-]`，中文图层名回退稳定短哈希 `l-<sha6>`），须过 `ID_PATTERN = ^[a-zA-Z0-9_-]{1,64}$`；冲突报 `error` |
| 文件与体量限制 | 仅允许 `.dxf`；上传 `.dwg` 返回 `400 INVALID_FILE` 并附中文另存为 DXF 指引；大小上限 **`20 MB`**（超限 `413 FILE_TOO_LARGE`）；模型空间实体总数上限 **`50,000`**（超限 `422 ENTITY_LIMIT_EXCEEDED`） |
| 文本解码与换行归一化（4C-1 实施回写） | 上传字节按 `utf-8-sig` → `gb18030` → `cp1252`（`errors="replace"`）顺序解码，兼容 UTF-8 BOM 与 Windows 中文 AutoCAD / 浩辰 / 中望导出的 ANSI_936 中文图层名；交给 `ezdxf.read` 前统一换行符为 LF（`\r\n` / `\r` → `\n`），避免 CRLF 换行被误判为 AC1009（R12）且模型空间为空 |
| 原点说明与多边形绕向（4C-1 实施回写） | 合并后 `coordinateSystem.originLabel` 取映射表 `origin.label`（人填原点说明）；新生成多边形统一规整为逆时针（CCW） |
| 渲染底图（可选） | `renderFloorplanPng = true` 时，用 `Pillow` 将转换后的模型空间线段/多段线渲染为透明/浅底高对比 PNG（最长边 ≤ `2400 px`，保留 `2%` 边距），并按渲染画布精确计算 `backgroundLayer.calibrationPoints`（2 个像素角点 ↔ 对应精确世界坐标），落盘 `dxf_floorplan_<sha8>.png` |
| 资产落盘命名 | 原始 DXF：`assets/dxf_<sha256 前 8 位>.dxf`；映射配置：`assets/dxf_mapping_<sha256 前 8 位>.json`；可选底图：`assets/dxf_floorplan_<sha256 前 8 位>.png`。**严禁使用用户原始文件名**（防路径穿越） |

---

## 6. 两阶段、落盘与权威复核

### 6.1 预检（`dryRun=true`，严格零写盘）

- 未传 `mapping` 时：返回 `{ mode: "layers", valid: true, dryRun: true, insunits, insunitsName, modelspaceEntityCount, paperspaceEntityCount, layerStats[], blockHints[], warnings[] }`。
- 传入 `mapping` 时：返回 `{ mode: "preview", valid, dryRun: true, errorCount, warningCount, unit, scaleFactor, origin, layerStats[], issues[], ignored, geometryPreview, evaluationPreview, stationHints[], warnings[], summary }`。
- `issues[]` 复用 4A 的中文逐行定位结构，每条含 `code`、`severity`（`error` / `warning`）、`layer`（图层名）、`handle`（实体句柄或序号）、`column`（字段名）、`message`（中文说明）。
- **零写盘包括不落原始 DXF、映射 JSON 与底图 PNG**：预检无状态，落盘阶段才写入 `output/workspaces/<case_id>/assets/`。
- **确定性**：同一 DXF + 同一映射表 → 预检输出完全一致（`obstacleId`/`nodeId`/`edgeId` 序、打断路口数、几何坐标均确定）。

### 6.2 落盘（`dryRun=false`）

沿用 4B `#37` 的情景级模型（以源情景为模板生成工作区新草稿）：

1. 校验 `newScenarioId` 合法（`ID_PATTERN = ^[a-zA-Z0-9_-]{1,64}$`），非法 `400 INVALID_PATH_PARAM`。
2. `errorCount > 0` → 拒绝落盘（`422 IMPORT_VALIDATION_FAILED`，附完整 `issues`）。
3. 检查目标目录 `output/workspaces/<case_id>/scenarios/<newScenarioId>/` 是否已存在（含只读来源同名情景），已存在 → `409 SCENARIO_ALREADY_EXISTS`。
4. 若工作区尚无该案例目录，先复制源案例的 `case.yaml` / `anchors.json` / `assumptions.json` 至 `output/workspaces/<case_id>/`（与 `#37` 一致）。
5. 写入资产至 `output/workspaces/<case_id>/assets/`：`dxf_<sha8>.dxf`、`dxf_mapping_<sha8>.json`（含 `mapping`、`sourceDxfSha256`、`createdAt`、`layerCount`）、可选 `dxf_floorplan_<sha8>.png`。
6. 复制源情景除 `layout_2d.json` 外的其他视图；原子写入 `views/layout_2d.json`（先过 `validate_view(..., "layout_2d")`）。
7. 原子写 `scenario.yaml`：`scenarioType = candidate`、`authorityStatus = candidate_not_approved`、`temporalGroup = projected_suggestion`、`parentScenarioId`、`importSource: dxf`、`importAssetRef`、`importMappingRef`（可选 `importFloorplanRef`）、中文 `description`（注明「由 DXF 矢量直读生成，指标已由权威引擎复核；工位与流线待人工补齐」）。另写 `dataOrigin = "simulation"`（与 `#37` Hexaly 回传同口径，4C-1 实施回写）。
8. 落盘后 `load_case` + `evaluate_scenario` 复算，返回 `201` + `newScenarioId` / `scenarioName` / `authorityStatus` / `parentScenarioId` / `importSource` / `assetRefs` / `persistedEvaluation`（`receipt` + `inputHashes`）。

### 6.3 权限与安全（修正 v0.1 矛盾）

- **源情景为只读基准时允许执行 `#38`**：产出严格落盘于 `output/workspaces/<case_id>/scenarios/<newScenarioId>/` 与 `output/workspaces/<case_id>/assets/`，**永不触碰 `cases/benchmarks/` 或 `cases/examples/`**（与 4B `#37` 口径完全一致）。
- **`#39` 资产读取**：仅从 `output/workspaces/<case_id>/assets/` 读取，白名单文件名正则 `^dxf_(?:mapping_|floorplan_)?[0-9a-f]{8}\.(?:dxf|json|png)$` + `Path.resolve()` 越界双重校验；非法 `400 INVALID_PATH_PARAM`、缺失 `404 ASSET_NOT_FOUND`。
- **`#40` 映射列表读取**：仅扫描 `output/workspaces/<case_id>/assets/dxf_mapping_*.json`（不存在目录时返回空列表 `[]`，不报错）。

---

## 7. 接口面（定版）

现有业务接口 **37** 个；本阶段扩展 `#35` 返回字段（不增路由），并新增 **3** 个业务接口，累计 **40** 个业务接口（含 `/api/health` 共 **41** 条）。

| # | 方法与路径 | 用途 | 入参 | 关键返回 / 错误 |
| --- | --- | --- | --- | --- |
| 35（扩展） | `GET /api/solvers/capabilities` | 能力探测 | 无 | 新增 `dxfImport: {available, version, reason}` |
| 38 | `POST /api/cases/{case_id}/scenarios/{scenario_id}/import/dxf` | DXF 两阶段：图层清单 / 预检 / 落盘 | `multipart/form-data`：`file`、`dryRun`（默认 `true`）、`mapping?`（JSON 字符串）、`newScenarioId?`、`scenarioName?` | 缺 `ezdxf` → `503 DXF_ENGINE_UNAVAILABLE`；`.dwg`/损坏/非法映射 JSON → `400`；超 `20 MB` → `413`；超 `50,000` 实体或预检/契约不通过 → `422`；重名 → `409`；缺 `mapping` → `200`（`mode=layers`）；`dryRun=true` → `200`（`mode=preview`）；`dryRun=false` → `201` |
| 39 | `GET /api/cases/{case_id}/assets/dxf/{filename}` | 读取工作区 DXF 原始件 / 映射配置 / 可选渲染底图 | 路径 `case_id`、`filename` | 仅允许 `dxf_<sha8>.dxf`、`dxf_mapping_<sha8>.json`、`dxf_floorplan_<sha8>.png`；防路径穿越，非法 `400`、缺失 `404` |
| 40 | `GET /api/cases/{case_id}/import/dxf/mappings` | 列出工作区已保存的 DXF 映射配置供复用 | 路径 `case_id` | `200` + `{ mappings: [{ filename, sha256, sourceDxfSha256, createdAt, layerCount, mapping }] }` |

> 既有 `#33 GET /api/cases/{case_id}/assets/{filename}` 仍维持仅允许 `png/jpg/jpeg/webp` 的原有行为，不改动。若 `renderFloorplanPng = true` 写入了 `dxf_floorplan_<sha8>.png`，其 `backgroundLayer.sourceUri` 指向 `/api/cases/{case_id}/assets/dxf/dxf_floorplan_<sha8>.png`（也可被 `#33` 合法读取）。

---

## 8. 预检报告字段与业务视角脱敏口径

**预检报告内容**：
- **图层统计**：图层名、实体数、按类型分布（线段/多段线/圆/圆弧/块参照/文字/其他）、闭合数、块名集合、包围盒。
- **问题清单**：逐条中文，定位到图层 + 实体句柄/序号 + 坐标；`error` 阻断落盘，`warning` 仅提示。
- **忽略清单**：`已忽略 N 个图层 / M 个实体`（含图纸空间、图框、尺寸标注、未映射图层）。
- **几何预览**：厂房边界多边形与包围盒、障碍数（含圆柱与单线墙偏置计数）、走廊节点数/边数/打断路口数（`splitIntersectionCount`）、圆弧近似数、工位候选提示（块名 + 世界坐标 + 旋转角 + 邻近文字）。
- **权威复核预览**：`evaluationPreview`（硬约束违约、预警、不可达流线、总距），用于提前暴露「既有工位与新墙体冲突」。
- **单位与对齐回显**：`1 DXF 单位 = x 米`、原点说明、旋转角、比例尺核验结果、覆盖范围（米）。
- **告警**：当复用的映射配置与当前 DXF 指纹不匹配时返回 `SOURCE_HASH_MISMATCH` 告警。

**默认业务视角脱敏口径（与阶段 2–4B 一致）**：
- **默认业务视角可直出**：CAD 图层名（制图方日常语言）、中文问题说明、坐标与米制统计、工位候选块名。
- **默认业务视角必须隐藏/转译**：实体十六进制 `handle`、自动生成的英文技术 slug（`obstacleId` / `nodeId` / `edgeId`）、英文错误码/枚举（如 `SCALE_CHECK_MISMATCH`、`SOURCE_HASH_MISMATCH`、`ARC_APPROXIMATED`、`WALL_OFFSET_APPLIED`）。以上技术字段统一折叠在「工程视角 / 查看技术细节」中保留原文。

---

## 9. 验收标准（双层，对齐 4A/4B 体例）

| # | 标准 | 业务层 | 工程层 |
| --- | --- | --- | --- |
| 1 | **映射必填、刚体保真、不猜测** | 未填单位/对齐/通道属性时预检明确报错并阻断；比例尺核验偏差 > 1% 时提醒单位选错而非拉歪图纸；未映射图层显式列出「已忽略」 | 无静默单位默认/自动闭合/线宽推断；刚体变换按 `unit` 唯一缩放；单测覆盖各拒绝分支与 `SCALE_CHECK_MISMATCH` |
| 2 | **几何质量与求交打断** | 十字/T 字交叉走廊导入后自动连通；圆柱与显式单线墙可正确生成障碍；含圆弧默认平滑近似并提示 | planar noding（`1e-3 m`）后图连通；`CIRCLE` 正 12 边形；`wallThicknessM` 偏置闭合；自交/退化面拦截；圆弧弦高 `0.01 m` 容差单测全过 |
| 3 | **两阶段与零写盘** | 预检通过前无法点「采纳为草稿」；预检报告逐条中文可定位 | `dryRun=true` 时文件系统零写入（含 `assets/`）；`errorCount>0` 时 `dryRun=false` 返回 `422` 且磁盘不变 |
| 4 | **权威复核、草稿状态与非矩形显示** | 采纳后生成「候选未批准 · 推演建议」草稿，画布可见真实多边形厂房与几何（4C-2）；指标卡注明由平台引擎复核 | 落盘前后均过 `validate_view(..., "layout_2d")` 与 `evaluate_scenario`；`scenario.yaml` 记录 `authorityStatus` / `parentScenarioId` / `importSource: dxf` / 资产引用；`layout2dViewSha256` 变化触发签认过期提醒；4C-2 升级 `FloorLayer` 支持非矩形 `<path>` + `<clipPath>` |
| 5 | **冻结契约与双视角脱敏** | 默认业务视角不出现实体句柄、英文错误码与技术 slug | `layout_2d` 与主锚点零 schema 变更；无 `dxf*` 主锚点键；基准 9 份 JSON 指纹不变；`output/` 之外零写入；`#39` 防路径穿越 |
| 6 | **安全、可选依赖与回归** | 选错 `.dwg` / 超大文件 / 缺解析包均有清晰中文提示；`1440×900` 端到端闭环（4C-2） | 缺 `ezdxf` 时 `probe_dxf()` 如实返回且 `#38` 返回 `503`；`.dwg`/损坏 `400`、`>20MB` `413`、`>50,000` 实体 `422`、重名 `409`；`pytest` / `ruff` / `tsc` / `vitest` / `build` 全绿；留档 `stage4c1-verification.md` 与 `stage4c-verification.md` |

---

## 10. 风险与缓解

| 风险 | 影响 | 缓解 |
| --- | --- | --- |
| **图纸质量参差**（未闭合、嵌套块、单位混乱、图层不规范、图框混入） | 预检报错多、导入反复 | 保守报错 + 规则建议 + 单线墙显式厚度 + 圆柱离散 + `renderFloorplanPng` 精确标尺底图兜底 |
| **十字/T 字走廊未切断** | 导入后全线断路 | 确定性 planar noding（`1e-3 m`）自动求交打断并在报告回显打断路口数 |
| **映射填错批量带错几何** | 错误几何进入 `layout_2d` 并参与碰撞/寻路 | 映射必填 + 比例尺核验 + 草稿态 + 画布复核 + 权威复核；错误可删草稿重来 |
| **可选依赖 `ezdxf` 未装或离线难装** | 无法直读 DXF | 函数内动态导入 + `probe_dxf()` 探针；未安装时位图底图通道完全不受影响 |
| **工位与流线仍需人工** | DXF 通道只解决几何骨架 | 明确首期边界；`station_hint` 辅助人工建位 |
| **大图纸性能** | 解析或求交打断耗时 | `20 MB` 文件上限 + `50,000` 实体上限；仅对 `aisle` 图层做线段求交打断（先包围盒初筛） |
| **DWG 需求** | 用户只有 DWG 时无法导入 | 首期给出中文指引（另存为 DXF 2010/2018 ASCII）；后续单独立项评估转换器 |

---

## 11. 分期计划

- **阶段 4C-1（后端）**：
  - `pyproject.toml` 增加可选依赖组 `cad = ["ezdxf>=1.3"]`；
  - `engine/parsers/dxf_importer.py`（`probe_dxf` + 解析 + 刚体变换 + planar noding + 圆柱/单线墙/圆弧 + 可选 `Pillow` 渲染底图 + 预检 + 落盘）；
  - `web/api/routers/dxf_import.py`（`#38` / `#39` / `#40`）+ 扩展 `#35` 返回 `dxfImport`；
  - 单元测试（`tests/test_dxf_importer.py` + `tests/test_api.py` 增量）与隔离 `uvicorn` 冒烟；留档 `docs/evidence/stage4c1-verification.md`。
- **阶段 4C-2（前端）**：
  - DXF 导入向导（图层清单 → 映射表与刚体对齐 → 复用历史映射 → 预检错误表与业务脱敏 → 采纳为草稿并刷新对比表）；
  - 升级共享场景组件 `web/ui/src/components/canvasScene.tsx` 的 `FloorLayer`（主画布 `CanvasStage` 与只读联动预览 `LinkedPreviewCanvas` 共用同一 `FloorLayer`；`clipPath` id 以 `idPrefix` 隔离）支持非矩形 `floorBoundary` `<path>` + `<clipPath>` 网格裁剪（4C-2 实施回写）；
  - `1440×900` 端到端实测与留档 `docs/evidence/stage4c-verification.md` + 截图。
- **阶段 4C-3（可选，后续）**：DWG 转换前置、工位候选辅助建位、《图层命名规范》定版。

---

## 12. 评审裁决记录（2026-12-26 定版）

| # | 议题 | 裁决结果 |
| --- | --- | --- |
| 1 | 是否新增 `ezdxf` 依赖 | **批准作为可选依赖**（函数体内动态导入，`probe_dxf()` 暴露于 `#35`；未安装时 `#38` 返回 `503 DXF_ENGINE_UNAVAILABLE`，不影响平台其余功能） |
| 2 | 首期是否完全不落 `placements` | **批准首期不落盘**；保留 `station_hint` 块参照坐标提示供人工建位 |
| 3 | 圆弧策略 | **批准默认 `"approximate"`**（固定弦高容差 `0.01 m` + 逐实体 `warning`），支持显式切换为 `"reject"` |
| 4 | 映射配置存放位置 | **批准存于 `output/workspaces/<case_id>/assets/`**；提供 `#40` 列示本案例历史配置，跨案例复用直接上传 JSON |
| 5 | 文件大小与实体数上限 | **批准 `20 MB` 文件上限 + `50,000` 模型空间实体上限** |
| 6 | 是否允许覆盖 `floorBoundary` | **批准按映射显式覆盖**（至多 1 个闭合非自交多边形），4C-2 同步升级画布 `FloorLayer` 支持非矩形渲染 |
| 7 | DWG 是否纳入本阶段 | **批准首期不纳入**；上传 `.dwg` 返回 `400 INVALID_FILE` 并附中文另存为 DXF 指引 |
