"""阶段 4A-1：新建案例包引擎、暂存带自动排布与原子落盘门禁。

本模块只做三件事：

1. 生成与基准案例同构的空白案例包（``case.yaml`` / ``anchors.json`` / ``assumptions.json`` /
   ``scenarios/s01_baseline/{scenario.yaml,views/layout_2d.json}``），所有字段严格取自冻结契约
   的枚举与必填项，不新增任何 Schema 字段；
2. 为缺失平面坐标的导入工位提供不重叠、不越界的暂存带网格排布（纯函数）；
3. 提供“先写暂存目录 → 整包契约门禁 → 原子重命名”的落盘通道，新建与更新主锚点共用。

只允许写入 ``workspaces_dir / case_id``，绝不触碰 ``cases/benchmarks/``、``cases/examples/``。
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import unicodedata
import uuid
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from engine.contracts import ContractViolationError
from engine.parsers.case_loader import validate_case_package
from engine.parsers.case_lock import workspace_case_write_lock
from engine.solvers import geometry as geo

SCHEMA_VERSION = "0.1.0"
DEFAULT_REVISION = "rev-001"
BASELINE_SCENARIO_ID = "s01_baseline"

#: ``anchors_bundle.schema.json`` 要求的 11 个顶层数组（顺序与基准案例一致）
ANCHOR_COLLECTION_KEYS: tuple[str, ...] = (
    "manufacturingRoles",
    "physicalAssets",
    "bopRoutes",
    "operationDefinitions",
    "materialDefinitions",
    "handlingEquipmentProfiles",
    "materialFlowSpecs",
    "spatialConstraintRules",
    "zoneObservations",
    "evaluatorProfiles",
    "canonicalRelations",
)

#: ``caseId`` / 目录名唯一合法形态（与 ``web/api/deps.py`` 的 ID_PATTERN 一致）
CASE_ID_PATTERN = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")

#: 主锚点内部编码（roleCode / profileCode / flowCode / ruleCode 等）的小写短横线形态
SLUG_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")

#: 暂存带排布口径（设计 §3.2）：从 (2.0, 2.0) 起按实际宽高 + 1.5 m 间距网格排布
STAGING_START_X = 2.0
STAGING_START_Y = 2.0
STAGING_GAP_M = 1.5

#: 环形主通道默认参数（设计 §2.2）
PERIMETER_INSET_M = 2.0
DEFAULT_AISLE_WIDTH_M = 3.5
DEFAULT_AISLE_HEIGHT_LIMIT_M = 4.5
DEFAULT_ALLOWED_MODES: tuple[str, ...] = ("forklift", "agv", "manual_cart", "pedestrian")

#: 工位默认占位与默认 IO 端口
DEFAULT_ROLE_WIDTH_M = 4.0
DEFAULT_ROLE_LENGTH_M = 4.0
DEFAULT_ROLE_HEIGHT_M = 2.5
DEFAULT_PORT_ID = "p-io"

#: 冻结枚举（``profiles/schemas/common/metadata.schema.json``）
DATA_ORIGINS: tuple[str, ...] = ("production", "synthetic_demo", "simulation")
AUTHORITY_STATUSES: tuple[str, ...] = ("approved", "field_verified", "candidate_not_approved")
TEMPORAL_GROUPS: tuple[str, ...] = (
    "historical_current_state",
    "planned_future",
    "projected_suggestion",
)
EVALUATION_PERIODS: tuple[str, ...] = ("per_shift", "per_day", "per_week", "per_month", "per_year")

#: ``standardMapping`` 预设：ISA-95 族对象与本平台扩展对象
STANDARD_ISA95 = "ISA-95 / IEC 62264"
STANDARD_EXTENSION = "Layout Planning Extension"


class CaseConflictError(Exception):
    """目标案例目录已存在（上层转 ``409 CASE_ALREADY_EXISTS``）。"""


class CaseNotFoundError(Exception):
    """更新主锚点时目标工作区案例不存在（上层转 ``404 CASE_NOT_FOUND``）。"""


class StagingSpaceError(Exception):
    """暂存带空间不足，无法为全部缺坐标工位排布不重叠占位。"""


def now_iso() -> str:
    """带本地时区偏移的 ISO-8601 时间戳（与基准主锚点时间格式一致）。"""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def slugify(value: Any, *, prefix: str = "", fallback: str = "item") -> str:
    """把任意文本稳定转换为小写短横线 slug（满足冻结 Schema 的 ``pattern``）。

    纯中文等无 ASCII 字符的名称退化为 ``<fallback>-<sha1 前 8 位>``，保证同名同码、
    跨次导入 ID 稳定。
    """
    text = unicodedata.normalize("NFKD", str(value or ""))
    ascii_text = text.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")
    if not slug:
        digest = hashlib.sha1(str(value).encode("utf-8")).hexdigest()[:8]
        slug = f"{fallback}-{digest}"
    if prefix:
        slug = f"{prefix}-{slug}"
    return slug


class IdRegistry:
    """同一批导入对象内的小写短横线 ID 去重器（重名自动追加 ``-2``、``-3``…）。"""

    def __init__(self) -> None:
        self._used: set[str] = set()

    def unique(self, candidate: str) -> str:
        slug = candidate if SLUG_PATTERN.fullmatch(candidate) else slugify(candidate)
        if slug not in self._used:
            self._used.add(slug)
            return slug
        index = 2
        while f"{slug}-{index}" in self._used:
            index += 1
        final = f"{slug}-{index}"
        self._used.add(final)
        return final


def standard_mapping(standard_entity: str, *, source_standard: str = STANDARD_ISA95) -> dict[str, str]:
    """生成 ``standardMapping``；本平台扩展对象用 ``enterprise_extension``，其余用 ``profile_subset``。"""
    mapping_type = "enterprise_extension" if source_standard == STANDARD_EXTENSION else "profile_subset"
    return {
        "sourceStandard": source_standard,
        "standardEntity": standard_entity,
        "mappingType": mapping_type,
    }


def base_entity(
    kind: str,
    entity_id: str,
    *,
    data_origin: str,
    authority_status: str,
    temporal_group: str,
    source_system: str,
    source_record_id: str,
    standard_entity: str,
    source_standard: str = STANDARD_ISA95,
    revision: str = DEFAULT_REVISION,
    occurred_at: str | None = None,
) -> dict[str, Any]:
    """补齐 ``BaseEntity`` 全部必填字段（kind/id/revision/三时间戳/standardMapping 等）。"""
    if data_origin not in DATA_ORIGINS:
        raise ValueError(f"dataOrigin 不在冻结枚举内：{data_origin!r}")
    if authority_status not in AUTHORITY_STATUSES:
        raise ValueError(f"authorityStatus 不在冻结枚举内：{authority_status!r}")
    if temporal_group not in TEMPORAL_GROUPS:
        raise ValueError(f"temporalGroup 不在冻结枚举内：{temporal_group!r}")
    stamp = now_iso()
    return {
        "kind": kind,
        "id": entity_id,
        "revision": revision,
        "dataOrigin": data_origin,
        "authorityStatus": authority_status,
        "temporalGroup": temporal_group,
        "sourceSystem": source_system,
        "sourceRecordId": source_record_id,
        "occurredAt": occurred_at or stamp,
        "receivedAt": stamp,
        "recordedAt": stamp,
        "standardMapping": standard_mapping(standard_entity, source_standard=source_standard),
    }


def empty_anchors() -> dict[str, Any]:
    """11 个顶层数组全部初始化为空的主锚点骨架。"""
    anchors: dict[str, Any] = {"schemaVersion": SCHEMA_VERSION}
    for key in ANCHOR_COLLECTION_KEYS:
        anchors[key] = []
    return anchors


def empty_assumptions() -> dict[str, Any]:
    return {"schemaVersion": SCHEMA_VERSION, "assumptions": []}


def default_peak_assumption(*, data_origin: str, source_record_id: str) -> dict[str, Any]:
    """概念性尖峰系数假设（默认关闭；开启时标 ``candidate_not_approved`` + ``projected_suggestion``）。"""
    return {
        "assumptionId": "asm-conceptual-peak-factor",
        "assumptionKey": "conceptualPeakFactor",
        "category": "peak_factor",
        "value": 1.25,
        "unit": "ratio",
        "authorityStatus": "candidate_not_approved",
        "temporalGroup": "projected_suggestion",
        "dataOrigin": data_origin,
        "rationale": (
            f"新建案例预置的概念性尖峰系数（来源记录 {source_record_id}），"
            "尚未经实测班次到发曲线确认，仅用于早期拥堵推演。"
        ),
    }


def default_equipment_profiles(
    *,
    data_origin: str,
    source_system: str,
    source_record_id_prefix: str,
) -> list[dict[str, Any]]:
    """预置 2 套参考搬运设备（2t 电动平衡重叉车 + 人工手推周转车），一律未批准。"""
    specs = (
        {
            "profileCode": "forklift-2t",
            "displayName": "2t 电动平衡重叉车",
            "transportMode": "forklift",
            "ratedSpeedMps": 2.0,
            "pickUpDropOffTimeSec": 60.0,
            "defaultUnitLoad": 20.0,
            "effectivenessFactor": 0.85,
            "clearanceWidthM": 2.5,
            "clearanceHeightM": 2.2,
            "turningRadiusM": 2.2,
            "costModel": {"capitalCost": 180000.0, "energyCostPerHr": 20.0, "laborCostPerHr": 80.0},
            "fleetAvailableQty": 1,
        },
        {
            "profileCode": "manual-cart",
            "displayName": "人工手推周转车",
            "transportMode": "manual_cart",
            "ratedSpeedMps": 1.0,
            "pickUpDropOffTimeSec": 30.0,
            "defaultUnitLoad": 10.0,
            "effectivenessFactor": 0.85,
            "clearanceWidthM": 1.0,
            "clearanceHeightM": 1.8,
            "turningRadiusM": 1.0,
            "costModel": {"capitalCost": 2000.0, "energyCostPerHr": 0.0, "laborCostPerHr": 60.0},
            "fleetAvailableQty": 2,
        },
    )
    profiles: list[dict[str, Any]] = []
    for index, spec in enumerate(specs, start=1):
        entity = base_entity(
            "HandlingEquipmentProfile",
            f"eqp-{spec['profileCode']}",
            data_origin=data_origin,
            authority_status="candidate_not_approved",
            temporal_group="projected_suggestion",
            source_system=source_system,
            source_record_id=f"{source_record_id_prefix}-{index:02d}",
            standard_entity="HandlingEquipmentProfile",
            source_standard=STANDARD_EXTENSION,
        )
        profiles.append({**entity, **spec})
    return profiles


def build_case_meta(
    *,
    case_id: str,
    case_name: str,
    floor_width_m: float,
    floor_length_m: float,
    evaluation_period: str = "per_day",
    period_work_hours: float = 8.0,
    periods_per_year: int = 250,
    target_utilization: float = 0.85,
    data_origin: str = "production",
    description: str | None = None,
    pr_ft_overlap_status: str = "unknown",
    default_physical_flow_scope: str = "auto",
    default_ranking_metric: str = "auto",
    period_conversion: Mapping[str, float] | None = None,
) -> dict[str, Any]:
    """生成 ``case.yaml``（字段与基准案例同构，必填项与 ``case_loader`` 一致）。

    阶段 7A-2a：兼容写入 7A-1 的四个可选口径字段——缺省一律走安全默认
    （``unknown`` / ``auto`` / ``auto``、不写 ``periodConversion``），旧调用方无需改动。
    """
    meta: dict[str, Any] = {
        "caseId": case_id,
        "caseName": case_name,
        "schemaVersion": SCHEMA_VERSION,
        "dataOrigin": data_origin,
        "unitSystem": "SI",
        "lengthUnit": "m",
        "areaUnit": "m2",
        "timeUnit": "s",
        "evaluationPeriod": evaluation_period,
        "periodWorkHours": float(period_work_hours),
        "periodsPerYear": int(periods_per_year),
        "targetUtilization": float(target_utilization),
        "subjectiveModeDefault": "normalized",
        "prFtOverlapStatus": pr_ft_overlap_status,
        "defaultPhysicalFlowScope": default_physical_flow_scope,
        "defaultRankingMetric": default_ranking_metric,
        "floorWidthM": float(floor_width_m),
        "floorLengthM": float(floor_length_m),
        "description": description
        or f"工作区自建案例：{case_name}（厂房 {floor_width_m:g} m × {floor_length_m:g} m，左下角为原点）。",
    }
    if period_conversion:
        meta["periodConversion"] = dict(period_conversion)
    return meta


def build_scenario_meta(
    *,
    scenario_id: str = BASELINE_SCENARIO_ID,
    scenario_name: str = "现状基线草稿",
    scenario_type: str = "baseline",
    authority_status: str = "candidate_not_approved",
    temporal_group: str = "historical_current_state",
    data_origin: str = "production",
    parent_scenario_id: str | None = None,
    description: str | None = None,
) -> dict[str, Any]:
    """生成 ``scenario.yaml``（新建案例的基线情景一律未批准）。"""
    return {
        "scenarioId": scenario_id,
        "scenarioName": scenario_name,
        "scenarioType": scenario_type,
        "authorityStatus": authority_status,
        "temporalGroup": temporal_group,
        "dataOrigin": data_origin,
        "parentScenarioId": parent_scenario_id,
        "description": description or "新建案例的初始基线草稿，工位与走廊可继续在画布中编辑。",
    }


def floor_boundary(floor_width_m: float, floor_length_m: float) -> list[dict[str, float]]:
    """厂房内墙矩形四顶点（逆时针闭合，左下角为 ``(0, 0)``）。"""
    return [
        {"x": 0.0, "y": 0.0},
        {"x": float(floor_width_m), "y": 0.0},
        {"x": float(floor_width_m), "y": float(floor_length_m)},
        {"x": 0.0, "y": float(floor_length_m)},
    ]


def centered_footprint(width_m: float, length_m: float) -> list[dict[str, float]]:
    """以放置中心为原点的局部占位矩形。"""
    half_w = float(width_m) / 2.0
    half_l = float(length_m) / 2.0
    return [
        {"x": -half_w, "y": -half_l},
        {"x": half_w, "y": -half_l},
        {"x": half_w, "y": half_l},
        {"x": -half_w, "y": half_l},
    ]


def build_placement(
    *,
    role_id: str,
    pos_x: float,
    pos_y: float,
    width_m: float = DEFAULT_ROLE_WIDTH_M,
    length_m: float = DEFAULT_ROLE_LENGTH_M,
    rotation_deg: float = 0.0,
    height_m: float = DEFAULT_ROLE_HEIGHT_M,
    is_locked: bool = False,
    revision: str = DEFAULT_REVISION,
    port_id: str = DEFAULT_PORT_ID,
) -> dict[str, Any]:
    """生成单个工位放置项（含默认双向 IO 端口，保证阶段 1 寻路可直接接入）。"""
    return {
        "targetRef": {"kind": "ManufacturingRole", "id": role_id, "revision": revision},
        "posX": float(pos_x),
        "posY": float(pos_y),
        "rotationDeg": float(rotation_deg),
        "footprintPolygon": centered_footprint(width_m, length_m),
        "ioPorts": [
            {
                "portId": port_id,
                "portType": "bidirectional",
                "localX": 0.0,
                "localY": float(length_m) / 2.0,
                "normalAngleDeg": 90.0,
            }
        ],
        "heightM": float(height_m),
        "isLocked": bool(is_locked),
    }


def build_perimeter_aisle(
    floor_width_m: float,
    floor_length_m: float,
    *,
    inset_m: float = PERIMETER_INSET_M,
    width_m: float = DEFAULT_AISLE_WIDTH_M,
    height_limit_m: float = DEFAULT_AISLE_HEIGHT_LIMIT_M,
    allowed_modes: Sequence[str] = DEFAULT_ALLOWED_MODES,
    node_prefix: str = "n-ring",
    edge_prefix: str = "e-ring",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """距四壁内缩 ``inset_m`` 的 4 节点 4 边双向通道环（默认净宽 3.5 m、限高 4.5 m）。"""
    x0, y0 = float(inset_m), float(inset_m)
    x1, y1 = float(floor_width_m) - float(inset_m), float(floor_length_m) - float(inset_m)
    if x1 <= x0 or y1 <= y0:
        raise ValueError(f"厂房尺寸过小，无法内缩 {inset_m} m 生成环形主通道：{floor_width_m} × {floor_length_m}")

    corners = (
        (f"{node_prefix}-sw", "西南角路口", x0, y0),
        (f"{node_prefix}-se", "东南角路口", x1, y0),
        (f"{node_prefix}-ne", "东北角路口", x1, y1),
        (f"{node_prefix}-nw", "西北角路口", x0, y1),
    )
    nodes = [
        {"nodeId": node_id, "label": label, "x": x, "y": y, "nodeType": "intersection"}
        for node_id, label, x, y in corners
    ]
    edges: list[dict[str, Any]] = []
    for suffix, (from_node, to_node) in (
        ("s", (corners[0], corners[1])),
        ("e", (corners[1], corners[2])),
        ("n", (corners[2], corners[3])),
        ("w", (corners[3], corners[0])),
    ):
        length = math.hypot(to_node[2] - from_node[2], to_node[3] - from_node[3])
        edges.append(
            {
                "edgeId": f"{edge_prefix}-{suffix}",
                "label": f"环形主通道-{suffix.upper()} 段",
                "fromNodeId": from_node[0],
                "toNodeId": to_node[0],
                "lengthM": round(length, 6),
                "widthM": float(width_m),
                "heightLimitM": float(height_limit_m),
                "allowedModes": list(allowed_modes),
                "oneWay": False,
                "costMultiplier": 1.0,
            }
        )
    return nodes, edges


def build_layout_2d(
    *,
    floor_width_m: float,
    floor_length_m: float,
    placements: Sequence[dict[str, Any]] = (),
    obstacles: Sequence[dict[str, Any]] = (),
    aisle_nodes: Sequence[dict[str, Any]] = (),
    aisle_edges: Sequence[dict[str, Any]] = (),
    background_layer: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """生成 ``views/layout_2d.json``（字段全部取自冻结 ``layout_2d.schema.json``）。"""
    layout: dict[str, Any] = {
        "viewDomain": "layout_2d",
        "schemaVersion": SCHEMA_VERSION,
        "coordinateSystem": {
            "unit": "m",
            "handedness": "right_handed_z_up",
            "rotationPositive": "ccw",
            "originLabel": "厂房左下角内墙交点 (0, 0)",
        },
        "floorBoundary": floor_boundary(floor_width_m, floor_length_m),
        "obstacles": list(obstacles),
        "placements": list(placements),
        "aisleGraph": {"nodes": list(aisle_nodes), "edges": list(aisle_edges)},
    }
    if background_layer is not None:
        layout["backgroundLayer"] = background_layer
    return layout


def _bbox(polygon: Iterable[Any]) -> tuple[float, float, float, float]:
    points = geo.to_points(polygon)
    if not points:
        raise ValueError("多边形为空，无法计算包围盒")
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def _boxes_overlap(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
    *,
    tol: float = 1e-9,
) -> bool:
    return not (a[2] <= b[0] + tol or b[2] <= a[0] + tol or a[3] <= b[1] + tol or b[3] <= a[1] + tol)


def _role_dims(item: Mapping[str, Any]) -> tuple[str, float, float]:
    role_id = str(item.get("roleId") or item.get("role_id") or item.get("id") or "").strip()
    if not role_id:
        raise ValueError(f"暂存带排布缺少 roleId：{item!r}")
    width = float(item.get("widthM", item.get("width_m", DEFAULT_ROLE_WIDTH_M)))
    length = float(item.get("lengthM", item.get("length_m", DEFAULT_ROLE_LENGTH_M)))
    if width <= 0 or length <= 0:
        raise ValueError(f"工位 {role_id} 的宽高必须为正数：{width} × {length}")
    return role_id, width, length


def auto_place_staging_roles(
    roles_with_dims: Iterable[Mapping[str, Any]],
    floor_width_m: float,
    floor_length_m: float,
    occupied_polygons: Iterable[Iterable[Any]] = (),
) -> tuple[list[dict[str, Any]], list[str]]:
    """为无坐标工位在暂存带做不重叠、不越界的网格排布（纯函数，不读写磁盘）。

    从厂房 ``(x=2.0, y=2.0)`` 起，按实际宽高 + ``1.5 m`` 间距从左到右、从下到上排布；
    遇到已有占地多边形或越界时换行/右移。返回 ``(placements, stagedRoleIds)``，
    其中每个 placement 含 ``roleId`` / ``posX`` / ``posY`` / ``rotationDeg=0`` / 宽高。
    """
    occupied = [_bbox(polygon) for polygon in occupied_polygons]
    placements: list[dict[str, Any]] = []
    staged_role_ids: list[str] = []

    cursor_x = STAGING_START_X
    cursor_y = STAGING_START_Y
    row_depth = 0.0

    for item in roles_with_dims:
        role_id, width, length = _role_dims(item)
        while True:
            candidate = (cursor_x, cursor_y, cursor_x + width, cursor_y + length)
            fits = candidate[2] <= float(floor_width_m) + 1e-9 and candidate[3] <= float(floor_length_m) + 1e-9
            blocked = any(_boxes_overlap(candidate, box) for box in occupied)
            if fits and not blocked:
                break
            cursor_x = STAGING_START_X
            cursor_y += row_depth + STAGING_GAP_M
            row_depth = 0.0
            if cursor_y + length > float(floor_length_m) + 1e-9:
                raise StagingSpaceError(
                    f"厂房 {floor_width_m} m × {floor_length_m} m 的暂存带空间不足，"
                    f"无法为工位 {role_id} 排布不重叠占位。"
                )
        placements.append(
            {
                "roleId": role_id,
                "posX": round(cursor_x + width / 2.0, 6),
                "posY": round(cursor_y + length / 2.0, 6),
                "rotationDeg": 0.0,
                "widthM": float(width),
                "lengthM": float(length),
            }
        )
        staged_role_ids.append(role_id)
        occupied.append((cursor_x, cursor_y, cursor_x + width, cursor_y + length))
        cursor_x += width + STAGING_GAP_M
        row_depth = max(row_depth, length)

    return placements, staged_role_ids


def placement_world_bbox(placement: Mapping[str, Any]) -> tuple[float, float, float, float]:
    """放置项的世界坐标包围盒（供暂存带避让既有占位使用）。"""
    return _bbox(geo.placement_world_polygon(dict(placement)))


def layout_floor_extent(layout: Mapping[str, Any]) -> tuple[float, float]:
    """从 ``floorBoundary`` 读出厂房宽（X 跨度）与长（Y 跨度）。"""
    points = geo.to_points(layout["floorBoundary"])
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return max(xs) - min(xs), max(ys) - min(ys)


def case_files(
    *,
    case_meta: Mapping[str, Any],
    anchors: Mapping[str, Any],
    assumptions: Mapping[str, Any],
    scenarios: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    """把案例包内容摊平成「相对路径 → 载荷」字典，供 :func:`write_case_package` 落盘。

    ``scenarios`` 形如 ``{"s01_baseline": {"meta": {...}, "views": {"layout_2d": {...}}}}``。
    """
    files: dict[str, Any] = {
        "case.yaml": dict(case_meta),
        "anchors.json": dict(anchors),
        "assumptions.json": dict(assumptions),
    }
    for scenario_id, payload in scenarios.items():
        base = f"scenarios/{scenario_id}"
        files[f"{base}/scenario.yaml"] = dict(payload["meta"])
        for domain, view in (payload.get("views") or {}).items():
            files[f"{base}/views/{domain}.json"] = view
    return files


def _write_payload(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix == ".yaml":
        text = yaml.safe_dump(payload, allow_unicode=True, sort_keys=False, default_flow_style=False)
        path.write_text(text, encoding="utf-8")
        return
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _land_staging(staging: Path, target: Path) -> None:
    """暂存目录已过门禁后原子落盘：新建直接重命名，更新先让位再重命名（失败回滚）。"""
    if not target.exists():
        staging.rename(target)
        return
    backup = target.parent / f".backup-{uuid.uuid4().hex}"
    target.rename(backup)
    try:
        staging.rename(target)
    except BaseException:
        backup.rename(target)
        raise
    shutil.rmtree(backup, ignore_errors=True)


def write_case_package(
    workspaces_dir: Path,
    case_id: str,
    files: Mapping[str, Any],
    *,
    replace: bool = False,
) -> Path:
    """整包写入暂存目录 → ``validate_case_package()`` 门禁 → 原子重命名落盘。

    任何异常或契约失败立即清理暂存目录，目标路径不留残骸。
    """
    if not CASE_ID_PATTERN.fullmatch(str(case_id)):
        raise ValueError(f"caseId 仅允许字母、数字、下划线与连字符（1–64 字符），收到：{case_id!r}")
    workspaces_dir = Path(workspaces_dir)
    workspaces_dir.mkdir(parents=True, exist_ok=True)
    target = workspaces_dir / case_id

    # 阶段 7A-2b：整包写入全程持有案例目录共享写锁（写前冲突检查 → 暂存校验 → 原子落盘）
    with workspace_case_write_lock(target):
        if target.exists() and not replace:
            raise CaseConflictError(f"工作区已存在同名案例：{case_id}")

        staging = workspaces_dir / f".staging-{uuid.uuid4().hex}"
        try:
            staging.mkdir(parents=True)
            for rel, payload in files.items():
                _write_payload(staging / rel, payload)
            issues = validate_case_package(staging)
            if issues:
                raise ContractViolationError(issues)
            _land_staging(staging, target)
            return target
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise


def create_workspace_case(
    workspaces_dir: Path,
    *,
    case_id: str,
    case_name: str,
    floor_width_m: float = 40.0,
    floor_length_m: float = 24.0,
    evaluation_period: str = "per_day",
    period_work_hours: float = 8.0,
    periods_per_year: int = 250,
    target_utilization: float = 0.85,
    data_origin: str = "production",
    description: str | None = None,
    include_default_equipment: bool = False,
    include_perimeter_aisle: bool = False,
    include_default_peak_assumption: bool = False,
) -> Path:
    """在工作区生成一个立即可用的空白车间草稿包，返回落盘后的案例目录。

    仅写入 ``workspaces_dir / case_id``；同名目录已存在时抛 :class:`CaseConflictError`。
    """
    if not CASE_ID_PATTERN.fullmatch(str(case_id)):
        raise ValueError(f"caseId 仅允许字母、数字、下划线与连字符（1–64 字符），收到：{case_id!r}")
    if not str(case_name).strip():
        raise ValueError("caseName 不能为空")
    if float(floor_width_m) <= 0 or float(floor_length_m) <= 0:
        raise ValueError(f"厂房宽高必须为正数：{floor_width_m} × {floor_length_m}")
    if evaluation_period not in EVALUATION_PERIODS:
        raise ValueError(f"evaluationPeriod 不在冻结枚举内：{evaluation_period!r}")
    if data_origin not in DATA_ORIGINS:
        raise ValueError(f"dataOrigin 不在冻结枚举内：{data_origin!r}")

    anchors = empty_anchors()
    if include_default_equipment:
        anchors["handlingEquipmentProfiles"] = default_equipment_profiles(
            data_origin=data_origin,
            source_system="layout-case-builder",
            source_record_id_prefix=f"{case_id}-default-equipment",
        )

    assumptions = empty_assumptions()
    if include_default_peak_assumption:
        assumptions["assumptions"].append(
            default_peak_assumption(
                data_origin=data_origin,
                source_record_id=f"{case_id}-default-peak",
            )
        )

    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    if include_perimeter_aisle:
        nodes, edges = build_perimeter_aisle(floor_width_m, floor_length_m)

    files = case_files(
        case_meta=build_case_meta(
            case_id=case_id,
            case_name=str(case_name).strip(),
            floor_width_m=floor_width_m,
            floor_length_m=floor_length_m,
            evaluation_period=evaluation_period,
            period_work_hours=period_work_hours,
            periods_per_year=periods_per_year,
            target_utilization=target_utilization,
            data_origin=data_origin,
            description=description,
        ),
        anchors=anchors,
        assumptions=assumptions,
        scenarios={
            BASELINE_SCENARIO_ID: {
                "meta": build_scenario_meta(data_origin=data_origin),
                "views": {
                    "layout_2d": build_layout_2d(
                        floor_width_m=floor_width_m,
                        floor_length_m=floor_length_m,
                        aisle_nodes=nodes,
                        aisle_edges=edges,
                    )
                },
            }
        },
    )
    return write_case_package(workspaces_dir, case_id, files)


def update_workspace_case_anchors(
    workspaces_dir: Path,
    case_id: str,
    *,
    anchors: Mapping[str, Any],
    assumptions: Mapping[str, Any] | None = None,
    role_dims: Mapping[str, tuple[float, float]] | None = None,
    case_meta_updates: Mapping[str, Any] | None = None,
    period_conversion_updates: Mapping[str, float] | None = None,
) -> dict[str, Any]:
    """用新主锚点整体替换工作区案例的主锚点，保留既有工位坐标与走廊图。

    - 同名/同编码工位：仅更新主锚点属性，保留既有 ``placements`` 坐标（revision 变化时同步改写）；
    - 新增工位：一律追加到暂存带（文件里给的坐标在更新模式下不采用）；
    - 被移除工位：从放置表与 ``flowOverrides`` 中清理；
    - 阶段 7A-2b：可同时合并更新 ``case.yaml`` 中**显式提供**的口径 / 日历列
      （``case_meta_updates``）与换算参数（``period_conversion_updates``，逐键合并进既有
      ``periodConversion``）；未提供的列一律保留目标案例既有配置；
    - 落盘前整包过 ``validate_case_package()``，经暂存目录原子替换；
    - 阶段 7A-2b：写前检查 → 暂存校验 → 原子替换全程持有案例目录共享写锁。

    返回结构化摘要（含「历史治理签认与 Simio 校准将自动失效」的显式提示）。
    """
    workspaces_dir = Path(workspaces_dir)
    target = workspaces_dir / case_id
    if not (target / "case.yaml").exists() or not (target / "anchors.json").exists():
        raise CaseNotFoundError(f"工作区不存在可更新的案例：{case_id}")

    with workspace_case_write_lock(target):
        return _update_workspace_case_anchors_locked(
            workspaces_dir,
            case_id,
            anchors=anchors,
            assumptions=assumptions,
            role_dims=role_dims,
            case_meta_updates=case_meta_updates,
            period_conversion_updates=period_conversion_updates,
        )


def _update_workspace_case_anchors_locked(
    workspaces_dir: Path,
    case_id: str,
    *,
    anchors: Mapping[str, Any],
    assumptions: Mapping[str, Any] | None = None,
    role_dims: Mapping[str, tuple[float, float]] | None = None,
    case_meta_updates: Mapping[str, Any] | None = None,
    period_conversion_updates: Mapping[str, float] | None = None,
) -> dict[str, Any]:
    """整包替换事务本体（调用方必须已持有该案例目录的共享写锁）。"""
    workspaces_dir = Path(workspaces_dir)
    target = workspaces_dir / case_id
    if not (target / "case.yaml").exists() or not (target / "anchors.json").exists():
        raise CaseNotFoundError(f"工作区不存在可更新的案例：{case_id}")

    new_anchors = json.loads(json.dumps(dict(anchors), ensure_ascii=False))
    new_roles = {str(item["id"]): item for item in new_anchors.get("manufacturingRoles", [])}
    new_index = {
        (str(item.get("kind")), str(item.get("id"))): str(item.get("revision"))
        for key in ANCHOR_COLLECTION_KEYS
        for item in new_anchors.get(key, [])
        if isinstance(item, dict)
    }
    dims = dict(role_dims or {})

    staging = workspaces_dir / f".staging-{uuid.uuid4().hex}"
    summary: dict[str, Any] = {
        "caseId": case_id,
        "scenarioIds": [],
        "addedRoleIds": [],
        "removedRoleIds": [],
        "stagedRoleIds": [],
        "keptPlacementCount": 0,
        "warnings": [],
    }
    try:
        shutil.copytree(target, staging)
        _write_payload(staging / "anchors.json", new_anchors)
        if assumptions is not None:
            _write_payload(staging / "assumptions.json", dict(assumptions))
        if case_meta_updates or period_conversion_updates:
            # 阶段 7A-2b：只合并显式提供的口径 / 日历列，其余一律保留目标案例既有配置
            meta = yaml.safe_load((target / "case.yaml").read_text(encoding="utf-8")) or {}
            if not isinstance(meta, dict):
                raise ValueError("目标案例 case.yaml 不是映射结构，拒绝合并更新。")
            for key, value in (case_meta_updates or {}).items():
                meta[str(key)] = value
            if period_conversion_updates:
                merged_conversion = dict(meta.get("periodConversion") or {})
                merged_conversion.update({str(k): float(v) for k, v in period_conversion_updates.items()})
                meta["periodConversion"] = merged_conversion
            _write_payload(staging / "case.yaml", meta)

        old_anchors = json.loads((target / "anchors.json").read_text(encoding="utf-8"))
        old_role_ids = {str(item["id"]) for item in old_anchors.get("manufacturingRoles", [])}
        summary["addedRoleIds"] = sorted(set(new_roles) - old_role_ids)
        summary["removedRoleIds"] = sorted(old_role_ids - set(new_roles))

        scenarios_dir = staging / "scenarios"
        for scenario_dir in sorted(p for p in scenarios_dir.iterdir() if p.is_dir()):
            layout_path = scenario_dir / "views" / "layout_2d.json"
            if not layout_path.exists():
                continue
            summary["scenarioIds"].append(scenario_dir.name)
            layout = json.loads(layout_path.read_text(encoding="utf-8"))

            kept: list[dict[str, Any]] = []
            for placement in layout.get("placements", []) or []:
                ref = placement.get("targetRef", {})
                role_id = str(ref.get("id"))
                if role_id not in new_roles:
                    continue
                placement = dict(placement)
                placement["targetRef"] = {
                    "kind": str(ref.get("kind", "ManufacturingRole")),
                    "id": role_id,
                    "revision": str(new_roles[role_id].get("revision", ref.get("revision"))),
                }
                kept.append(placement)
            summary["keptPlacementCount"] += len(kept)

            placed_ids = {str(item["targetRef"]["id"]) for item in kept}
            missing = [
                {
                    "roleId": role_id,
                    "widthM": float(dims.get(role_id, (DEFAULT_ROLE_WIDTH_M, DEFAULT_ROLE_LENGTH_M))[0]),
                    "lengthM": float(dims.get(role_id, (DEFAULT_ROLE_WIDTH_M, DEFAULT_ROLE_LENGTH_M))[1]),
                }
                for role_id in sorted(new_roles)
                if role_id not in placed_ids
            ]
            floor_width_m, floor_length_m = layout_floor_extent(layout)
            occupied = [geo.placement_world_polygon(item) for item in kept]
            staged_placements, staged_ids = auto_place_staging_roles(
                missing,
                floor_width_m,
                floor_length_m,
                occupied_polygons=occupied,
            )
            for item in staged_placements:
                kept.append(
                    build_placement(
                        role_id=item["roleId"],
                        pos_x=item["posX"],
                        pos_y=item["posY"],
                        width_m=item["widthM"],
                        length_m=item["lengthM"],
                        revision=str(new_roles[item["roleId"]].get("revision", DEFAULT_REVISION)),
                    )
                )
            for role_id in staged_ids:
                if role_id not in summary["stagedRoleIds"]:
                    summary["stagedRoleIds"].append(role_id)

            layout["placements"] = kept
            if "flowOverrides" in layout:
                overrides = []
                for override in layout.get("flowOverrides", []) or []:
                    ref = override.get("targetRef", {})
                    key = (str(ref.get("kind")), str(ref.get("id")))
                    if key not in new_index:
                        continue
                    overrides.append({**override, "targetRef": {**ref, "revision": new_index[key]}})
                layout["flowOverrides"] = overrides
            _write_payload(layout_path, layout)

        issues = validate_case_package(staging)
        if issues:
            raise ContractViolationError(issues)
        _land_staging(staging, target)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    summary["staleHint"] = (
        "本次更新已替换全案配置：历史治理签认将自动过期为 stale（按输入哈希比对），需重新发起审查与签认；"
        "既有 Simio 仿真校准同步失效（isStale=true），需重新导出标准包并回传仿真结果。"
    )
    if summary["stagedRoleIds"]:
        summary["warnings"].append(
            f"{len(summary['stagedRoleIds'])} 个新增工位已排入暂存带，待人工拖拽确认位置。"
        )
    if summary["removedRoleIds"]:
        summary["warnings"].append(
            f"{len(summary['removedRoleIds'])} 个工位已从主锚点移除，其放置项与流线覆盖同步清理。"
        )
    return summary


def compose_layout_with_staging(
    role_specs: Sequence[Mapping[str, Any]],
    *,
    floor_width_m: float,
    floor_length_m: float,
    include_perimeter_aisle: bool = True,
) -> tuple[dict[str, Any], list[str], list[dict[str, Any]]]:
    """按给定坐标放置工位、缺坐标者排入暂存带，返回 ``(layout_2d, stagedRoleIds, placementPreview)``。

    ``role_specs`` 每项需含 ``roleId`` / ``widthM`` / ``lengthM``，可选 ``posX`` / ``posY`` /
    ``rotationDeg`` / ``heightM`` / ``isLocked`` / ``displayName``；``posX`` 与 ``posY`` 缺一即视为无坐标。
    暂存带空间不足时抛 :class:`StagingSpaceError`（纯函数，不读写磁盘）。
    """
    placements: list[dict[str, Any]] = []
    preview: list[dict[str, Any]] = []
    pending: list[Mapping[str, Any]] = []

    for spec in role_specs:
        role_id = str(spec["roleId"])
        width = float(spec.get("widthM", DEFAULT_ROLE_WIDTH_M))
        length = float(spec.get("lengthM", DEFAULT_ROLE_LENGTH_M))
        pos_x = spec.get("posX")
        pos_y = spec.get("posY")
        display_name = str(spec.get("displayName") or role_id)
        if pos_x is None or pos_y is None:
            pending.append(spec)
            continue
        placement = build_placement(
            role_id=role_id,
            pos_x=float(pos_x),
            pos_y=float(pos_y),
            width_m=width,
            length_m=length,
            rotation_deg=float(spec.get("rotationDeg") or 0.0),
            height_m=float(spec.get("heightM") or DEFAULT_ROLE_HEIGHT_M),
            is_locked=bool(spec.get("isLocked", False)),
        )
        placements.append(placement)
        preview.append(
            {
                "roleId": role_id,
                "displayName": display_name,
                "posX": placement["posX"],
                "posY": placement["posY"],
                "rotationDeg": placement["rotationDeg"],
                "staged": False,
            }
        )

    staged_role_ids: list[str] = []
    if pending:
        occupied = [geo.placement_world_polygon(item) for item in placements]
        staged_placements, staged_role_ids = auto_place_staging_roles(
            [
                {
                    "roleId": str(spec["roleId"]),
                    "widthM": float(spec.get("widthM", DEFAULT_ROLE_WIDTH_M)),
                    "lengthM": float(spec.get("lengthM", DEFAULT_ROLE_LENGTH_M)),
                }
                for spec in pending
            ],
            floor_width_m,
            floor_length_m,
            occupied_polygons=occupied,
        )
        by_id = {str(spec["roleId"]): spec for spec in pending}
        for item in staged_placements:
            spec = by_id[item["roleId"]]
            placement = build_placement(
                role_id=item["roleId"],
                pos_x=item["posX"],
                pos_y=item["posY"],
                width_m=item["widthM"],
                length_m=item["lengthM"],
            )
            placements.append(placement)
            preview.append(
                {
                    "roleId": item["roleId"],
                    "displayName": str(spec.get("displayName") or item["roleId"]),
                    "posX": placement["posX"],
                    "posY": placement["posY"],
                    "rotationDeg": placement["rotationDeg"],
                    "staged": True,
                }
            )

    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    if include_perimeter_aisle:
        nodes, edges = build_perimeter_aisle(floor_width_m, floor_length_m)

    layout = build_layout_2d(
        floor_width_m=floor_width_m,
        floor_length_m=floor_length_m,
        placements=placements,
        aisle_nodes=nodes,
        aisle_edges=edges,
    )
    return layout, staged_role_ids, preview


#: 搬运方式 → （净宽要求 m、净高要求 m、转弯半径 m）参考默认值（设计 §3.1 / §4.2）
CLEARANCE_DEFAULTS: dict[str, tuple[float, float, float]] = {
    "manual_cart": (1.0, 1.8, 1.0),
    "pallet_jack": (1.6, 1.8, 1.5),
    "forklift": (2.5, 2.2, 2.2),
    "agv": (1.6, 2.0, 1.5),
    "conveyor": (1.2, 2.0, 0.0),
    "crane": (2.0, 4.0, 0.0),
    "pedestrian": (0.9, 2.0, 0.0),
}

#: 规则类别 → 三段式中文业务说明（导入时上游未提供说明则自动补齐）
RULE_EXPLANATION_DEFAULTS: dict[str, dict[str, str]] = {
    "safety_separation": {
        "trigger": "两个工位外轮廓之间的实际间距小于本规则要求的最小安全距离。",
        "systemAction": "在布局画布标出冲突间距并计入违约数；硬门控规则在冻结或导出正式评审报告前触发合规质询。",
        "shopfloorHandling": "现场拉开两工位间距至最小安全距离以上；受面积限制无法拉开时加装物理隔离并由安全负责人记录豁免。",
    },
    "contamination": {
        "trigger": "两个工位外轮廓之间的实际间距小于本规则要求的最小防污染距离。",
        "systemAction": "在布局画布标出冲突间距并计入违约数；硬门控规则在冻结或导出正式评审报告前触发合规质询。",
        "shopfloorHandling": "现场拉开间距或加装密闭隔断、独立空调等防污染措施，并由质量负责人确认。",
    },
    "noise_heat_vibration": {
        "trigger": "两个工位外轮廓之间的实际间距小于本规则要求的最小噪热振防护距离。",
        "systemAction": "在布局画布标出冲突间距并计入违约数；硬门控规则在冻结或导出正式评审报告前触发合规质询。",
        "shopfloorHandling": "现场拉开间距或加装隔音、隔热、减振屏障，并由工艺与安全负责人共同确认。",
    },
    "fire_code": {
        "trigger": "两个工位外轮廓之间的实际间距小于本规则要求的最小消防间距。",
        "systemAction": "在布局画布标出冲突间距并计入违约数；硬门控规则在冻结或导出正式评审报告前触发合规质询。",
        "shopfloorHandling": "现场按消防规范拉开间距或调整疏散通道，并由消防安全管理人确认。",
    },
    "process_proximity": {
        "trigger": "两个工位外轮廓之间的实际间距小于本规则要求的最小工艺邻近距离。",
        "systemAction": "在布局画布标出冲突间距并计入违约数，供工艺与 IE 人员复核是否影响节拍。",
        "shopfloorHandling": "现场把两工位靠拢到工艺要求的最小距离以内，或由工艺负责人确认可接受。",
    },
}


def initial_receipt_summary(case_dir: Path) -> tuple[dict[str, Any] | None, list[str]]:
    """对刚落盘的案例执行一次确定性评估，返回 ``(回执摘要 | None, 告警列表)``。

    评估失败（空流线、回执不过契约等）只降级为告警，不回滚已落盘的案例。

    阶段 7A-2a：全程**纯内存评估、不写 SQLite**；摘要字段一律从
    :func:`evaluate_scenario` 产出的实际 ``result.receipt`` 读取，除既有指标与输入哈希外，
    一并返回 ``policyVersion`` / ``configSnapshot`` / ``metricSummary``（含换算明细与
    ``periodConversionsApplied``）以及 ``inputHashes.effectiveConfigSha256``。
    """
    from engine.parsers.case_loader import load_case  # noqa: PLC0415 - 避免模块级循环导入
    from engine.solvers.evaluator import evaluate_scenario  # noqa: PLC0415

    try:
        package = load_case(Path(case_dir))
        scenario_ids = sorted(package.scenarios)
        if not scenario_ids:
            return None, ["案例没有任何情景，无法生成初始评估回执。"]
        scenario_id = BASELINE_SCENARIO_ID if BASELINE_SCENARIO_ID in package.scenarios else scenario_ids[0]
        result = evaluate_scenario(package, package.scenario(scenario_id))
    except Exception as exc:  # noqa: BLE001 - 落盘已成功，评估失败只降级为告警
        return None, [f"初始评估未能完成：{type(exc).__name__}: {exc}"]
    receipt = result.receipt
    return (
        {
            "receiptId": receipt["receiptId"],
            "scenarioId": receipt["scenarioId"],
            "policyVersion": receipt["policyVersion"],
            "configSnapshot": receipt["configSnapshot"],
            "metricSummary": receipt["metricSummary"],
            "metrics": receipt["metrics"],
            "inputHashes": receipt["inputHashes"],
            "unreachableFlowCount": len(receipt["unreachableFlows"]),
            "violationCount": len(receipt["violations"]),
            "warnings": list(result.warnings),
        },
        list(result.warnings),
    )
