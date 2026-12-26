# 分层 DXF 工程导出、拖拽即时算账与 From-To 矩阵联动设计（阶段 5A）

- 文档版本：`v0.1`（**定版草案，待评审后按 5A-1 / 5A-2 分期实施**）
- 更新日期：`2026-12-26`
- 状态：**仅设计文档，未实施、未提交、未推送**；本文件不改动任何代码与冻结资产
- 上游依据：[data-contract-and-views.md](data-contract-and-views.md)、[metrics-and-routing-spec.md](metrics-and-routing-spec.md)、[web-workbench-design.md](web-workbench-design.md)、[stage4a-case-authoring-and-import-design.md](stage4a-case-authoring-and-import-design.md)（v0.1）、[stage4c-cad-dxf-import-design.md](stage4c-cad-dxf-import-design.md)（v0.3）、[Layout-Feature_Codex.md](Layout-Feature_Codex.md)
- 契约承诺：**零 Schema 变更**。`profiles/schemas/` 19 份 JSON Schema 与 `cases/benchmarks/bm_mfg_wh_01/` 9 份基准 JSON 保持原样，不增改任何字段

---

## 1. 背景、目标与非目标

### 1.1 现状基线

- 阶段 0–4C 已落地完成：契约校验、确定性避障寻路与运营指标引擎、7 层 2D 交互工作台、OR-Tools/Gurobi/Hexaly 寻优、离线四模块分权治理与签认门控、Excel/`CDM_UNS`/底图/DXF 四类导入，累计 **41 个业务 REST 接口**（含 `/api/health` 共 42 条；`main.py` 当前装配 `41` 条业务路由描述）。
- 阶段 4C 之后的第三方审计整改（3 项 P1 + 7 项 P2）已在工作树完成验证，本阶段设计建立在既有稳定契约之上。
- 「流线与热力分析」页面已具备左右可拖拽分栏预览与聚光灯强高亮（`FlowsPage.tsx` + `LinkedPreviewCanvas.tsx` + `SpotlightOverlay`），为 From-To 矩阵联动提供了现成容器。

### 1.2 本阶段目标（三大高回报支柱）

| 支柱 | 业务目标 | 工程落点 |
| --- | --- | --- |
| **支柱一：分层可编辑 DXF 工程导出（CAD L3）** | 打通「DXF 进 → 优化 → 可编辑 DXF 出」的工程交付闭环，支持设计院与施工方按标准图层二次编辑 | 新增 `engine/exporters/dxf_exporter.py` + `#42 POST .../export/dxf` + 顶栏导出弹窗 |
| **支柱二：画布拖拽即时算账卡片** | 草稿拖动、旋转或增删调整后，即时呈现总距、工时、成本、违约与受影响流线的定量变化与试算回收期 | 纯前端复用既有 150ms 实时评估回执，新增 `DragEconomicsCard.tsx`（零前端估算指标） |
| **支柱三：From-To 矩阵与画布双向联动** | 支持 IE 按习惯用表格查看与从 Excel/WPS 整块粘贴起止频次，双向高亮画布路线并自动识别返工/往返流 | 新增 `#43 PUT .../elements/from-to-matrix`（两阶段预检 + 原子写盘）+ `FromToMatrixPanel.tsx` |

### 1.3 非目标（本阶段明确不做）

| 不做 | 原因 |
| --- | --- |
| **原生 DWG 写出** | 二进制私有格式，依赖外部商用转换器与许可；统一输出 AutoCAD R2010 ASCII DXF |
| **CAD 双向增量同步（CAD L4）** | 跨软件改图易炸块/重绘，句柄不可靠；降级为「按图种导出 + 需要时走 4C 重导」 |
| **通过 From-To 矩阵修改工艺路线（`process_routing`）** | 工艺路线绑定物料、工序与流量系数，批量矩阵编辑只允许作用于 `from_to_trip`，严守主数据单一权威 |
| **前端自行估算距离、工时或成本** | 所有核心运营指标必须来自阶段 1 确定性回执，前端仅做两份后端回执之间的差值展示与明示口径的静态回收期试算 |
| **修改冻结 Schema 或基准算例** | 19 份 Schema 与 9 份基准 JSON 严禁修改；只读基准情景上的一切写入操作仍严格拦截 `403` |

---

## 2. 支柱一：分层可编辑 DXF 工程图纸导出（CAD L3）

### 2.1 业务场景与 3 种交付图种（`preset`）

以下图种表说明每种 DXF 导出预设面向的工程用途与基线依赖：

| 图种枚举 | 中文名称 | 适用对象与用途 | 是否需要基线情景 |
| --- | --- | --- | --- |
| `layout`（默认） | 当前平面定位图 | 车间平面汇报、设计院底图接续与后续二次导入 | 否 |
| `flow` | 物流路径与强度分析图 | 物流评审、拥堵排查，含避障折线流线与流向箭头 | 否 |
| `relocation` | 设备搬迁对比图 | 改造实施与施工交底，叠加原位虚线轮廓、搬迁位移箭头与移动距离标注 | **是**（未传 `baselineScenarioId` 时自动取案例内首个 `scenarioType == "baseline"` 情景；案例无基线且未传时返回 `422 BASELINE_REQUIRED`） |

### 2.2 统一 10 层 CAD 标准图层规范

以下图层表定义导出 DXF 的标准图层名、几何实体与视觉属性，确保 AutoCAD、浩辰 CAD 与中望 CAD 打开即用且可按层开关：

| 图层名 | 图层内容 | 实体类型 | ACI 色号 | 线型 | 出现图种 |
| --- | --- | --- | ---: | --- | --- |
| `LAYOUT-BUILDING` | 厂房真实多边形边界（兼容 L 型/切角） | 闭合 `LWPOLYLINE` | 7（白/黑） | `CONTINUOUS` | 全部 |
| `LAYOUT-OBSTACLE` | 墙体、立柱、禁行区、安全护栏、洁净墙 | 闭合 `LWPOLYLINE` | 8（深灰） | `CONTINUOUS` | 全部 |
| `LAYOUT-AISLE` | 有向通道骨架中心线与单行箭头/净宽标注 | `LINE` + `TEXT` | 4（青） | `DASHED` | 全部 |
| `LAYOUT-EQUIPMENT` | 工位/设备旋转后实际外轮廓与 I/O 端口圆点 | 闭合 `LWPOLYLINE` + `CIRCLE` | 5（蓝） | `CONTINUOUS` | 全部 |
| `LAYOUT-LABEL` | 工位中文名称、通道净宽说明与尺寸注记 | `TEXT` / `MTEXT` | 7（白/黑） | `CONTINUOUS` | 全部 |
| `LAYOUT-FLOW` | 实际避障路径折线、方向箭头与日强度标注（断路流线不画穿墙直线，改标红叉提示） | `LWPOLYLINE` + `TEXT` | 3（绿）/ 6（洋红） | `CONTINUOUS` | `flow` |
| `LAYOUT-VIOLATION` | 工位重叠框、净距不足连线、断路标记 | `LWPOLYLINE` + `LINE` + `TEXT` | 1（红）/ 2（黄） | `DASHED` | `layout` / `flow` / `relocation` |
| `LAYOUT-OLD` | 基线情景中已移动/旋转工位的原位轮廓 | 闭合 `LWPOLYLINE` | 9（浅灰） | `DASHED` | `relocation` |
| `LAYOUT-MOVE` | 原位质心 → 新位质心的搬迁箭头与位移/转角注记（如 `东移 6.0 m / 旋转 90°`） | `LINE` + `SOLID` 箭头 + `TEXT` | 30（橙） | `CONTINUOUS` | `relocation` |
| `LAYOUT-TITLEBLOCK` | 右侧/下方标准审计图签框与治理状态铭牌 | `LWPOLYLINE` + `TEXT` | 7（白/黑） | `CONTINUOUS` | 全部 |

- 支持可选入参 `includeLayers`（白名单图层名数组）按需裁剪导出图层；缺省导出该图种全部默认图层。
- `LAYOUT-FLOW` 中不可达流线**严禁画穿墙直线**，与 2D 画布保持一致，只在起点/终点端口绘制红叉圆标并注明「路径不可达」。

### 2.3 坐标、单位、治理图签与往返一致性

1. **格式与编码**：输出 AutoCAD R2010（`AC1024`）ASCII + UTF-8 字节流（规范 LF 换行，兼容 4C 导入器与主流 CAD 软件中文文字显示）。
2. **导出单位（`exportUnit`）**：
   - `"mm"`（默认）：`$INSUNITS = 4`，世界米制坐标与尺寸统一乘以 `1000`；
   - `"m"`：`$INSUNITS = 6`，世界米制坐标 `1:1` 输出。
3. **坐标系**：严格保留右手系（+X 向东、+Y 向北、逆时针旋转为正），多边形与端口变换直接复用 [geometry.py](file:///c:/AI/Layout/engine/solvers/geometry.py) 中的 `placement_world_polygon()` 与 `placement_port_world()`，禁止另写坐标变换逻辑。
4. **治理审计图签（`LAYOUT-TITLEBLOCK`）**：必须诚实写入以下 7 项信息，**严禁将未批准草稿伪装成正式施工图**：
   - 案例名称与情景名称；
   - 权威状态：`已批准` / `候选未批准`（源自 `scenarioMeta.authorityStatus`）；
   - 最新治理门控状态：`已签认放行` / `待签认` / `已过期` / `未审查`（从 SQLite 读取并经 `present()` 与当前三项哈希实时比对）；
   - 评估回执编号（`receiptId`）；
   - 核心指标摘要（主力工艺实际总距、硬约束违约 / 预警 / 不可达数）；
   - 导出图种与导出单位（`1 DXF 单位 = 1 mm` 或 `1 m`）；
   - 导出时间戳（`exported_at`）。
5. **可选依赖与能力探测**：
   - 复用阶段 4C 可选依赖 `ezdxf>=1.3`，**在函数体内动态导入**，禁止成为顶层强依赖；
   - 扩展 `#35 GET /api/solvers/capabilities`，新增 `"dxfExport": probe_dxf()`（复用 [dxf_importer.py](file:///c:/AI/Layout/engine/parsers/dxf_importer.py) 的探测函数，不增加路由）；
   - 缺 `ezdxf` 时 `#42` 返回 `503 DXF_ENGINE_UNAVAILABLE` 并附中文安装指引。
6. **确定性与往返核验**：
   - 传入固定 `exported_at` 时，同一案例、情景与参数输出的实体顺序与坐标完全一致；
   - `preset="layout"` 导出的 DXF 可直接回传给阶段 4C `import_dxf()`，按对应单位与零原点偏移映射后，还原一致的厂房多边形顶点数、障碍数量与通道节点/边拓扑。

---

## 3. 支柱二：画布拖拽即时算账卡片（Instant Drag Economics）

### 3.1 业务定位与交互形态

- 在**可写草稿情景**的 2D 主画布上，一旦发生工位拖动、旋转、节点移动或未保存布局调整（`dirty === true`），自动在画布**右下角（图例上方、属性栏左侧）**浮出紧凑「即时算账卡片」（支持一键折叠为单行摘要条，绝不遮挡顶部 `KpiOverlay` 与草稿提示条）。
- 当没有未保存改动（`dirty === false`）且当前并非草稿试算态时，卡片自动隐藏，保持画布清爽。
- 卡片内置对照基准切换：
  - **对比上次保存**（默认）：当前预览回执 vs 载入/最近一次保存时的评估快照；
  - **对比现状基线**：当前预览回执 vs 多方案对比接口中 `baselineScenarioId` 对应的回执。

### 3.2 指标口径与数据源映射（零前端估算）

以下指标表列出卡片内每一项展示数值的来源与门控规则，确保全部计算归属确定性后端：

| 卡片展示项 | 数值口径 / 来源 | 约束与兜底 |
| --- | --- | --- |
| 移动工位清单 | 对比 `layout` 与参考 `layout` 中 `posX / posY / rotationDeg` 变化的工位：平移距离 $\Delta d = \sqrt{\Delta x^2 + \Delta y^2}$ 与方向描述（如「东移 6.0 m、北移 1.5 m」） | 纯展示几何差，不参与成本计算；默认业务视角仅显示中文工位名 |
| 主力工艺总距变化 | `preview.receipt.metrics.tvdActualPr - ref.receipt.metrics.tvdActualPr`（m/日 与 %） | 负值标绿（改善），正值标红（变差） |
| 日总搬运工时变化 | 双方 `handlingHoursByEquipment` 合计差值（h/日），并分项展示叉车 / 手推车 | 复用既有 `hoursByTransportMode()` 归并 |
| 年化物流成本变化 | `ref.receipt.metrics.annualOpex - preview.receipt.metrics.annualOpex`（记为「年节约」或「年增加」元/年） | **任一方存在断路流线（`unreachableFlows.length > 0`）时强制显示 `—`**，附注「存在断路流线，成本口径不完整」 |
| 合规与断路变化 | 复用既有 `countReceiptViolations()` 分别计算硬约束 / 预警 / 断路差值 | 与主画布 KPI、DXF 预检三值严格同口径 |
| 受影响流线（可展开 Top-5） | 筛选 `|ΔactualDistanceM| > 0.01` 或可达性发生变化的流线，按 `|ΔactualDistanceM × intensity|` 降序展示前 5 条 | 点击任意行触发既有画布聚光灯定位该流线 |
| 估算搬迁投资与静态回收期 | 默认读取 `assumptions.json` 中 `assumptionKey == "conceptualRelocationCapex"` 的值（如有）；允许用户在卡片内**临时输入试算金额**（仅存前端组件态，绝不回写任何文件） | 固定标注「基于未批准估算」徽标；仅当「口径完整 + 年化节约 > 0 + 估算投资 > 0」时显示 `静态回收期 = 估算投资 / 年化节约`（注明「试算参考」），否则显示 `—` |

### 3.3 快捷操作闭环

- 卡片底部提供 **「撤回本步（Ctrl+Z）」** 与 **「保存落盘（Ctrl+S）」** 两个按钮，直接复用 `useWorkbench` 的 `undo()` 与 `canSave()` 守卫。
- 防抖与防竞态：继续复用既有 150ms 防抖 + `AbortController` 试算机制，重算期间卡片右上角显示轻量「重算中…」标识，旧数值柔和降低透明度，避免闪动。

---

## 4. 支柱三：From-To 物流矩阵与画布双向联动工作台

### 4.1 主数据边界（架构红线：不破坏 `process_routing`）

对照 [MaterialFlowSpec.schema.json](file:///c:/AI/Layout/profiles/schemas/objects/MaterialFlowSpec.schema.json)：
- `flowType = "process_routing"` 强制要求 `materialRef`、`equipmentProfileRef`、`flowFactor`，绑定工艺路线与产量；
- `flowType = "from_to_trip"` 仅需 `fromRoleRef`、`toRoleRef`、`equipmentProfileRef`、`tripCountPerPeriod` 与 `BaseEntity` 必填项，语义天然对应 From-To 矩阵单元格。

因此本阶段定死以下三条主数据边界：
1. **三态查看模式**：
   - `全部搬运（工艺路线 + 起止频次）`（默认，**只读汇总**）；
   - `仅起止频次（可编辑）`（仅在可写草稿情景开放单元格编辑与 Excel 整块粘贴）；
   - `仅工艺路线（只读）`（用于清晰核对工艺推算流量）。
2. **写入隔离**：矩阵编辑与批量粘贴**严格只创建、更新、清零或删除 `flowType === "from_to_trip"` 的记录**，严禁修改、覆盖或删除任何 `process_routing` 或 `subjective_opinion` 锚点。若某格 `(A, B)` 同时存在工艺路线与起止频次，「全部搬运」视图中明确拆示「工艺 X + 频次 Y」。
3. **只读保护**：在只读基准情景下矩阵保持全只读，顶部提示「克隆为草稿后可编辑起止频次与批量粘贴」。

### 4.2 界面结构、双向联动与 Excel 粘贴

1. **挂载位置**：在 [FlowsPage.tsx](file:///c:/AI/Layout/web/ui/src/pages/FlowsPage.tsx) 左侧栏增加页签 **「流线与热力分析 | From-To 矩阵」**，天然复用右侧可拖拽 `LinkedPreviewCanvas` 实现同屏联动（零新页面、保持原有分栏宽度持久化）。
2. **热力着色与逆向/返工识别**：
   - 矩阵行列以工位中文名称为标题（工程视角可在悬停/折叠中查 `roleId`），对角线置灰禁编；
   - 单元格按相对于当前视图最大强度的比例应用 `tokens.css` 热力令牌分级着色（严禁在组件内写死 `#hex`）；
   - 若 `(A→B) > 0` 且 `(B→A) > 0`，单元格右上角显示「双向」标记，并在矩阵下方自动汇总「双向往返 / 疑似返工工位对」。
3. **矩阵 ↔ 画布双向聚光灯联动**：
   - **矩阵 → 画布**：点击单元格 `(A, B)` 时，不跳页，右侧 `LinkedPreviewCanvas` 切换到「起止对聚光灯」（扩展 `selection` 支持 `{ type: 'pair', fromRoleId: A, toRoleId: B }`），高亮 `A`（「起」）、`B`（「终」）及所有 `fromRoleId === A && toRoleId === B` 的搬运流线，并在路径中点浮出聚合强度牌（例如 `共 2 条 · 总强度 35.0`）；其余工位与无关流线柔化压暗。
   - **画布 → 矩阵**：在流线表或预览图中选中单条流线时，自动定位并高亮矩阵中对应的 `(fromRoleId, toRoleId)` 单元格。
4. **Excel / WPS 整块复制粘贴（两阶段零污染）**：
   - 点击「从 Excel 粘贴矩阵」打开 Radix Dialog：用户从 Excel/WPS 直接复制带表头的矩形区域（首行终点工位名或 `roleCode`、首列起点工位名或 `roleCode`、内格非负数值，支持空值按 `0` 处理或跳过），选择默认搬运设备与零值策略（`置为 0` 或 `删除草稿记录`）；
   - **第 1 步（预检，`dryRun=true`）**：调用 `#43`（零写盘），展示「将新增 N 条 / 更新 M 条 / 清零或删除 K 条 / 未变 U 条 / 忽略对角线与空行 / 无法匹配的工位名与行号」及预期 KPI 预览；
   - **第 2 步（确认落盘，`dryRun=false`）**：仅当 `errorCount === 0` 时可点击「确认写入草稿」，原子更新工作区 `anchors.json`、重算权威评估并入库 SQLite 回执，前端同步刷新案例、当前情景评估与对比表。
   - **治理联动**：由于修改写入 `anchors.json`，`anchorSha256` 自动更新，既有已签认的治理审查记录会自动转为 `stale`（已过期），杜绝旧签认继续放行。

---

## 5. REST 接口契约（累计 41 → 43 业务接口，含健康检查 44）

> 说明：现有 `web/api/main.py` 已注册 **41 条业务路由**（加 `/api/health` 共 42 条）。本阶段扩展 `#35` 返回字段（不增路由），并新增 `#42`、`#43` 两条业务接口，累计 **43 条业务接口**（含 `/api/health` 共 **44 条**）。

### 5.1 `#35`（扩展）`GET /api/solvers/capabilities`

在既有响应体中追加字段：

```json
{
  "dxfExport": {
    "available": true,
    "version": "1.4.5",
    "reason": null
  }
}
```

### 5.2 `#42`（新增）`POST /api/cases/{case_id}/scenarios/{scenario_id}/export/dxf`

- **用途**：按图种导出分层可编辑 R2010 ASCII DXF 工程图纸二进制流（零写盘）。
- **请求体（`DxfExportRequest`）**：

```json
{
  "preset": "layout",
  "exportUnit": "mm",
  "baselineScenarioId": null,
  "includeLayers": null,
  "subjectiveMode": null
}
```

  - `preset`：`layout | flow | relocation`，默认 `layout`；
  - `exportUnit`：`mm | m`，默认 `mm`；
  - `baselineScenarioId`：仅 `preset="relocation"` 使用；为空时自动取案例内首个 `scenarioType == "baseline"` 情景；
  - `includeLayers`：可选图层白名单数组（须为 §2.2 定义的 10 个标准图层之一）。
- **响应**：`200 OK`，`Content-Type: application/dxf`，`Content-Disposition: attachment; filename="{case_id}-{scenario_id}-{preset}.dxf"`。
- **错误码**：
  - 缺 `ezdxf` → `503 DXF_ENGINE_UNAVAILABLE`；
  - 非法 `preset` / `exportUnit` / `includeLayers` → `422 CONTRACT_VIOLATION`；
  - `relocation` 找不到可用基线情景 → `422 BASELINE_REQUIRED`；
  - 案例或情景不存在 → `404`。

### 5.3 `#43`（新增）`PUT /api/cases/{case_id}/scenarios/{scenario_id}/elements/from-to-matrix`

- **用途**：两阶段批量更新工作区草稿的 `from_to_trip` 起止频次矩阵（零破坏 `process_routing`）。
- **请求体（`FromToMatrixRequest`）**：

```json
{
  "dryRun": true,
  "defaultEquipmentId": "eqp-forklift-01",
  "zeroPolicy": "set_zero",
  "cells": [
    {
      "fromRoleId": "role-wh-raw",
      "toRoleId": "role-cnc-01",
      "tripCountPerPeriod": 15.0,
      "equipmentProfileId": null
    }
  ]
}
```

  - `dryRun`：默认 `true`（零写盘预检）；
  - `defaultEquipmentId`：必填，新建记录使用的搬运设备锚点 ID；
  - `zeroPolicy`：`"set_zero"`（默认，把已有 `from_to_trip` 频次置为 `0`）或 `"delete_draft"`（删除仅限 `candidate_not_approved` 的 `from_to_trip` 记录；若该记录属已批准基线来源或仍被 `canonicalRelations`/`flowOverrides` 引用，则降级为置 `0` 并在 `issues` 给 `warning`）；
  - `cells`：待同步单元格列表（禁止自环 `fromRoleId == toRoleId`，禁止负值）。
  - 同一 `(fromRoleId, toRoleId)` 若已存在多条 `from_to_trip` 记录（例如不同设备），按 `equipmentProfileId`（缺省取 `defaultEquipmentId`）精确匹配；未指定设备且存在歧义时返回阻断 `error`（`AMBIGUOUS_EXISTING_FLOW`）交由人工指定，绝不猜测覆盖。
- **权限与门禁**：
  - 只读基准情景一律 `403 FORBIDDEN_READONLY_BENCHMARK`；
  - 非法工位/设备 ID、自环、负值、歧义匹配或契约校验失败 → `dryRun=true` 返回 `200`（`valid=false` + 中文 `issues[]`），`dryRun=false` 返回 `422 IMPORT_VALIDATION_FAILED` 且磁盘零变化。
- **成功响应**：
  - `dryRun=true`：`200`，`{ valid, dryRun: true, summary: { created, updated, zeroed, deleted, unchanged }, changes[], issues[], evaluationPreview }`（严格零写盘）；
  - `dryRun=false`：`200`，过 `validate_anchors(anchors)` 后原子写入工作区 `anchors.json`、重算评估并入 SQLite 回执，返回 `{ valid: true, dryRun: false, summary, changes, anchors, inputHashes, evaluation }`。

---

## 6. 业务视角脱敏与治理约束

1. **默认业务视角去程序化**：
   - DXF 导出弹窗：图种、图层名、单位与治理状态全部用中文业务表达（如「厂房边界」「候选未批准」「待签认」），`LAYOUT-*` 图层技术名与 `AC1024`/`$INSUNITS` 仅在工程视角展示；
   - 拖拽即时算账卡片：不暴露 `role-*`、`flow-*`、`conceptualRelocationCapex`、`tvdActualPr` 等内部标识与英文字段名；
   - From-To 矩阵与 Excel 粘贴预检：不暴露 `from_to_trip`、`process_routing`、`eqp-*`、`role-*`、`AMBIGUOUS_EXISTING_FLOW` 等枚举或编码，统一使用中文工位名、中文设备名与中文原因说明；工程视角可展开查看原始编号与报文。
2. **治理闭环兼容**：
   - `#42` 导出图签读取最新治理状态并经 `present()` 与三项哈希比对，过期签认诚实印为 `已过期`；
   - `#43` 写入 `anchors.json` 触发 `anchorSha256` 变更，使既有治理审查记录动态转为 `stale`，禁止沿用旧签认。
3. **契约与零硬编码红线**：
   - 复用既有 `engine/contracts.py` 白名单封口与前缀禁区扫描，不向主锚点添加任何视图或假设字段；
   - 前端组件 `.ts/.tsx` 严禁硬编码 `#hex`（矩阵热力色统一在 `tokens.css` 新增 `--matrix-*` 令牌），严禁使用原生 `window.alert/confirm/prompt`。

---

## 7. 分期实施计划与双层验收标准

### 7.1 分期范围

| 分期 | 交付范围 | 核心新增/改动文件 |
| --- | --- | --- |
| **5A-1（后端）** | DXF 分层导出器、`#35` 扩展、`#42` 导出接口、`#43` 矩阵批量两阶段接口、单测与隔离冒烟 | `engine/exporters/dxf_exporter.py`、`web/api/routers/dxf_export.py`、`web/api/routers/advanced_solvers.py`、`web/api/routers/scenarios.py`、`web/api/schemas.py`、`web/api/main.py`、`tests/test_dxf_exporter.py`、`tests/test_from_to_matrix.py`、`tests/test_api.py`、`docs/evidence/stage5a1-verification.md` |
| **5A-2（前端）** | DXF 导出弹窗、拖拽即时算账卡片、From-To 矩阵页签 + Excel 粘贴预检、`pair` 聚光灯扩展、`tokens.css` 矩阵令牌、`1440×900` 端到端实测 | `web/ui/src/api/{types,client}.ts`、`web/ui/src/utils/stage5a.ts` + `stage5a.test.ts`、`web/ui/src/components/{DxfExportDialog,DragEconomicsCard,FromToMatrixPanel,TopBar,CanvasStage,canvasScene}.tsx`、`web/ui/src/pages/FlowsPage.tsx`、`web/ui/src/utils/spotlight.ts`、`web/ui/src/styles/tokens.css`、`docs/evidence/stage5a-verification.md` + `docs/evidence/stage5a-shots/` |

### 7.2 双层验收标准

以下验收标准同时列出业务层核验方法与工程层硬断言，全部通过后方可封版提交：

| # | 标准 | 业务层验收 | 工程层验收 |
| --- | --- | --- | --- |
| 1 | **DXF 三图种分层导出与往返还原** | 分别导出平面定位图、物流流线图、搬迁对比图，图签准确写明权威状态与治理门控状态；未批准草稿绝不伪装成已批准图纸 | `ezdxf` 读取核验 10 层齐全、`$INSUNITS` 正确、搬迁图含 `LAYOUT-OLD`/`LAYOUT-MOVE`、无基线 `relocation` 返 `422`；缺 `ezdxf` 返 `503`；`layout` 导出经 4C `import_dxf()` 往返还原厂房/障碍/走廊拓扑 |
| 2 | **拖拽即时算账卡片** | 草稿拖动未锁定工位后自动浮卡，显示移动距离、总距/工时/成本/违约变化与 Top-5 受影响流线；存在断路时成本与回收期显示 `—` 并说明原因；点「撤回」/「保存」有效 | 全部数值源自两份后端回执差值，无前端估距或估工时；临时输入搬迁金额不写盘；`canSave()` 与顶栏保存按钮共守卫；无 `#hex` 硬编码 |
| 3 | **From-To 矩阵主数据隔离** | 默认「全部」只读展示并区分工艺与频次；切到「仅起止频次」才可编辑；修改后原有工艺路线流量与条数保持不变 | `#43` 严格只增改/清零/删 `flowType="from_to_trip"`，单测断言 `process_routing` 与 `subjective_opinion` 逐条未变；歧义多设备单元格报错不静默覆盖 |
| 4 | **Excel 整块粘贴两阶段零污染** | 粘贴带错工位名或负值的 TSV 时，预检逐行中文报错并禁用确认按钮；合法粘贴预检展示新增/更新/清零统计，确认后生效并刷新 KPI | `dryRun=true` 严格零写盘（工作区与 `output/layout.db` 不变）；`dryRun=false` 过 `validate_anchors()` 并触发治理 `stale` 状态机；只读基准 `403` |
| 5 | **矩阵 ↔ 画布双向聚光灯联动** | 点击矩阵单元格 `(A, B)` 右侧预览图不跳页，同步点亮起止工位与全部对应流线及聚合强度牌；反选流线表行高亮对应矩阵格 | `selection.type === 'pair'` 在主画布与联动预览一致生效；控制台 0 error、HTTP 0 意外 4xx/5xx |
| 6 | **契约安全、脱敏与全量回归** | 三个新交互默认业务视角零英文枚举、零内部编号泄漏，工程视角可展开查看技术明细 | 19 份 Schema 与 9 份基准 JSON SHA-256 零变动；路由清点 41 → 43（44 含 health）；`pytest` / `ruff` / `tsc` / `vitest` / `build` 全绿；隔离实测项目 `output/` 零污染 |
