"""单工位可行域栅格、最近吸附与共享空间筛查内核（阶段 5B-1 支柱二）。

本模块同时承担两项职责：

1. **共享空间筛查内核**（:class:`SpatialContext` / :func:`screen_placement`）：
   供 :mod:`engine.solvers.slot_generator` 与本模块的可行域栅格复用，统一「越界（含凹多边形
   穿角）、障碍碰撞、其他工位重叠、走廊安全包络重叠、净距规则、走廊端口接入」六类判定，
   全部为纯内存只读计算，不写磁盘、不写 SQLite；
2. **单工位红黄绿可行域**（:func:`compute_feasibility_map`）：在厂房外包盒内按步长栅格化，
   返回每个中心点的三态（``feasible`` / ``warning`` / ``infeasible``）、纯中文业务原因与独立
   工程码，并给出当前位置精确状态与最近可行格（可跨朝向搜索）。

口径约定（与 ``engine.solvers.optimizer`` / ``evaluator`` 保持一致）：

- 净距规则取自 ``anchors.spatialConstraintRules``，支持 ``edge_to_edge`` / ``center_to_center``
  与 ``minDistanceM`` / ``maxDistanceM``；``severity == "hard_gate"`` 计入不可行，
  其余等级计入「预警」；
- 走廊接入按 ``routing`` 的口径：端口（无端口取质心）接入**最近通道节点**，接入段不得穿越
  ``blocksRouting === true`` 的障碍；
- 走廊安全包络为「边两端点 + 法向偏置 ``widthM/2 + aisleClearanceM``」的矩形禁占带；
- 业务原因一律中文并使用 ``displayName``，工程码放在独立的 ``reasonCodes`` 字段。
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Any, Sequence

from engine.parsers.case_loader import CasePackage, ScenarioPackage
from engine.solvers import geometry as geo
from engine.solvers import metric_policy as mp
from engine.solvers import routing as rt

#: 面积判定容差（m²），与 evaluator / optimizer 同口径
AREA_EPS = 1e-6
#: 距离判定容差（m），与 evaluator / optimizer 同口径
DIST_EPS = 1e-9

#: 单次可行域栅格点数上限（超出按外包盒面积自动放大步长）
MAX_GRID_POINTS = 4000

#: 允许朝向全集（与 solver_opt.allowedRotationsDeg 枚举一致）
ALL_ROTATIONS_DEG: tuple[float, ...] = (0.0, 90.0, 180.0, 270.0)

# 排除原因键（槽位生成统计与可行域工程码共用）
REASON_OUT_OF_BOUNDS = "outOfBounds"
REASON_OBSTACLE = "obstacleCollision"
REASON_STATION = "stationOverlap"
REASON_AISLE = "aisleOverlap"
REASON_HARD_GATE = "hardGateDistance"
REASON_WARNING = "warningDistance"
REASON_NO_ACCESS = "noAisleAccess"

#: 主因判定优先级（一个点全部 (role, rot) 均不合法时按此顺序取首个命中项）
REASON_PRIORITY: tuple[str, ...] = (
    REASON_OUT_OF_BOUNDS,
    REASON_OBSTACLE,
    REASON_STATION,
    REASON_AISLE,
    REASON_HARD_GATE,
    REASON_NO_ACCESS,
)

#: 原因键 → 工程码
CODE_BY_REASON: dict[str, str] = {
    REASON_OUT_OF_BOUNDS: "OUT_OF_BOUNDS",
    REASON_OBSTACLE: "OBSTACLE_OVERLAP",
    REASON_STATION: "STATION_OVERLAP",
    REASON_AISLE: "AISLE_OVERLAP",
    REASON_HARD_GATE: "HARD_GATE_DISTANCE",
    REASON_WARNING: "WARNING_DISTANCE",
    REASON_NO_ACCESS: "NO_AISLE_ACCESS",
}

#: 判定为「不可行」的工程码集合（其余非空码一律为「预警」）
INFEASIBLE_CODES: frozenset[str] = frozenset(
    {
        CODE_BY_REASON[REASON_OUT_OF_BOUNDS],
        CODE_BY_REASON[REASON_OBSTACLE],
        CODE_BY_REASON[REASON_STATION],
        CODE_BY_REASON[REASON_AISLE],
        CODE_BY_REASON[REASON_HARD_GATE],
        CODE_BY_REASON[REASON_NO_ACCESS],
    }
)

#: 三态取值
STATUS_FEASIBLE = "feasible"
STATUS_WARNING = "warning"
STATUS_INFEASIBLE = "infeasible"


# ---------------------------------------------------------------------------
# 基础几何小工具
# ---------------------------------------------------------------------------


def _orient(a: geo.Point, b: geo.Point, c: geo.Point) -> float:
    """有向面积（a→b→c 的二倍），符号表示转向。"""
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _strict_boundary_crossing(
    polygon: Sequence[geo.Point], boundary: Sequence[geo.Point]
) -> bool:
    """候选多边形任一边是否与边界边在**双方严格内点**处相交（真穿越）。

    ``geometry.polygon_inside`` 只校验顶点与「整条边中点」，凹 L 型边界下存在穿角漏洞：
    一条边可以先穿出缺口再穿回，而整条边的中点仍在厂房内。此处补严格内点相交判定，
    与 ``polygon_inside`` 叠加后即可拒绝一切跨缺口摆放。
    """
    points = list(polygon)
    edges = list(boundary)
    n_poly = len(points)
    n_boundary = len(edges)
    for i in range(n_poly):
        a, b = points[i], points[(i + 1) % n_poly]
        for j in range(n_boundary):
            c, d = edges[j], edges[(j + 1) % n_boundary]
            o1 = _orient(a, b, c)
            o2 = _orient(a, b, d)
            o3 = _orient(c, d, a)
            o4 = _orient(c, d, b)
            if ((o1 > geo.EPS and o2 < -geo.EPS) or (o1 < -geo.EPS and o2 > geo.EPS)) and (
                (o3 > geo.EPS and o4 < -geo.EPS) or (o3 < -geo.EPS and o4 > geo.EPS)
            ):
                return True
    return False


def _bbox_overlap(
    a: tuple[float, float, float, float], b: tuple[float, float, float, float], tol: float = geo.EPS
) -> bool:
    """两个外包框是否可能相交（含贴边）。"""
    return not (
        a[2] < b[0] - tol or b[2] < a[0] - tol or a[3] < b[1] - tol or b[3] < a[1] - tol
    )


def _clearance_needs_exact(
    bbox: tuple[float, float, float, float],
    other_bbox: tuple[float, float, float, float],
    min_distance: Any,
    max_distance: Any,
) -> bool:
    """外包盒间距是否可能触发净距规则；返回 ``False`` 时可跳过精确净距计算。

    外包盒间距是真实边到边净距的**下界**（用于排除「净距不足」），
    外包盒最远角距是真实净距的**上界**（用于排除「超过最大允许距离」），
    两侧都排除不掉时才需要精算，判定结果与全量精算完全一致。
    """
    dx = max(other_bbox[0] - bbox[2], bbox[0] - other_bbox[2], 0.0)
    dy = max(other_bbox[1] - bbox[3], bbox[1] - other_bbox[3], 0.0)
    if min_distance is not None and math.hypot(dx, dy) <= float(min_distance) + DIST_EPS:
        return True
    if max_distance is not None:
        ux = max(abs(other_bbox[0] - bbox[2]), abs(other_bbox[2] - bbox[0]))
        uy = max(abs(other_bbox[1] - bbox[3]), abs(other_bbox[3] - bbox[1]))
        if math.hypot(ux, uy) >= float(max_distance) - DIST_EPS:
            return True
    return False


def ceil_3(value: float) -> float:
    """向上取整到 3 位小数（保证槽位尺寸校验永不误拒合法放置）。"""
    return math.ceil(float(value) * 1000.0 - 1e-9) / 1000.0


@dataclass(frozen=True)
class StaticPolygon:
    """静态几何体（障碍 / 工位 / 走廊包络）的预计算视图。"""

    key: str
    display_name: str
    polygon: list[geo.Point]
    bbox: tuple[float, float, float, float]


@dataclass(frozen=True)
class _RotationShape:
    """某个（工位, 朝向）下的**已旋转局部形状**：栅格热循环只需平移。"""

    polygon_local: list[geo.Point]
    bbox_local: tuple[float, float, float, float]
    ports_local: list[geo.Point]


def _is_axis_aligned_rect(
    points: Sequence[geo.Point], bbox: tuple[float, float, float, float]
) -> bool:
    """厂房边界是否为轴对齐矩形（4 个顶点恰为外包盒四角）。"""
    if len(points) != 4:
        return False
    x0, y0, x1, y1 = bbox
    corners = ((x0, y0), (x0, y1), (x1, y0), (x1, y1))
    matched: set[tuple[float, float]] = set()
    for px, py in points:
        for corner in corners:
            if abs(px - corner[0]) <= geo.EPS and abs(py - corner[1]) <= geo.EPS:
                matched.add(corner)
                break
        else:
            return False
    return len(matched) == 4


@dataclass(frozen=True)
class ScreenResult:
    """单个 (工位, 坐标, 朝向) 的空间筛查结论。"""

    status: str
    reasons: tuple[str, ...]
    codes: tuple[str, ...]
    primary: str | None

    @property
    def is_feasible(self) -> bool:
        return self.status == STATUS_FEASIBLE

    @property
    def is_legal(self) -> bool:
        """是否「合法」（槽位生成口径：仅要求不触发不可行项，预警不排除）。"""
        return self.status != STATUS_INFEASIBLE


# ---------------------------------------------------------------------------
# 共享空间筛查上下文
# ---------------------------------------------------------------------------


class SpatialContext:
    """一次筛查所需的全部静态几何：边界、障碍、工位、走廊包络、规则与通道图。"""

    def __init__(
        self,
        case: CasePackage,
        layout: dict[str, Any],
        *,
        aisle_clearance_m: float = 0.2,
    ):
        self.aisle_clearance_m = float(aisle_clearance_m)
        self.floor = geo.to_points(layout["floorBoundary"])
        self.floor_is_convex = geo.is_convex(self.floor)
        # 阶段 5A–6A 审计 P2-02：矩形厂房边界走纯 AABB 极速判定
        self.floor_bbox = geo.bounding_box(self.floor)
        self.floor_is_rect = _is_axis_aligned_rect(self.floor, self.floor_bbox)
        self.roles: dict[str, dict[str, Any]] = {
            str(role["id"]): role for role in case.anchors.get("manufacturingRoles", [])
        }
        self.placements: dict[str, dict[str, Any]] = {
            str(item["targetRef"]["id"]): item for item in layout.get("placements", [])
        }
        self.obstacles: list[StaticPolygon] = [
            StaticPolygon(
                key=str(item["obstacleId"]),
                display_name=str(item.get("displayName") or item["obstacleId"]),
                polygon=geo.to_points(item["polygon"]),
                bbox=geo.bounding_box(geo.to_points(item["polygon"])),
            )
            for item in layout.get("obstacles", [])
        ]
        self.stations: dict[str, StaticPolygon] = {}
        for role_id, placement in self.placements.items():
            polygon = geo.placement_world_polygon(placement)
            self.stations[role_id] = StaticPolygon(
                key=role_id,
                display_name=self.display_name(role_id),
                polygon=polygon,
                bbox=geo.bounding_box(polygon),
            )
        self.aisle_envelopes: list[StaticPolygon] = _aisle_envelopes(layout, self.aisle_clearance_m)
        # 阶段 7A-1：台账保留全部规则（含显式停用），筛查只使用**生效**规则
        self.all_rules: list[dict[str, Any]] = list(case.anchors.get("spatialConstraintRules", []))
        self.rules: list[dict[str, Any]] = mp.iter_effective_spatial_rules(case.anchors)
        self.graph = rt.RoadGraph(layout)
        self.blocking = rt.blocking_obstacles(layout)
        # 阶段 5A–6A 审计 P2-02：阻断障碍预存外包盒，接入段先做 AABB 剔除
        self._blocking_boxes: list[tuple[list[geo.Point], tuple[float, float, float, float]]] = [
            (polygon, geo.bounding_box(polygon)) for _obstacle_id, polygon in self.blocking
        ]
        # 阶段 5A–6A 审计 P2-02：热循环预计算（规则缓存 / 通道节点元组 / 旋转形状缓存）
        self._rules_cache: dict[str, list[tuple[dict[str, Any], str]]] = {}
        self._node_points: list[tuple[str, float, float]] = [
            (node_id, float(point[0]), float(point[1]))
            for node_id, point in self.graph.nodes.items()
        ]
        self._shape_cache: dict[tuple[str, float], _RotationShape] = {}
        self._others_cache: dict[tuple[str, tuple[str, ...]], list[str]] = {}
        self._severity_cache: dict[tuple[str, ...], set[str]] = {}

    # -- 名称与规则 -------------------------------------------------------

    def display_name(self, role_id: str) -> str:
        role = self.roles.get(role_id)
        if role is None:
            return str(role_id)
        return str(role.get("displayName") or role_id)

    def rules_for(self, role_id: str) -> list[tuple[dict[str, Any], str]]:
        """返回与 ``role_id`` 相关的规则及其对手工位 ID（按工位缓存）。"""
        cached = self._rules_cache.get(role_id)
        if cached is not None:
            return cached
        found: list[tuple[dict[str, Any], str]] = []
        for rule in self.rules:
            pair = {str(rule["roleARef"]["id"]), str(rule["roleBRef"]["id"])}
            if role_id not in pair or len(pair) != 2:
                continue
            other = next(item for item in pair if item != role_id)
            found.append((rule, other))
        self._rules_cache[role_id] = found
        return found

    def _shape_for(self, role_id: str, rotation_deg: float) -> _RotationShape:
        """按（工位, 朝向）取已旋转局部形状；同一栅格内只算一次旋转。"""
        rotation = float(rotation_deg)
        key = (role_id, round(rotation, 9))
        cached = self._shape_cache.get(key)
        if cached is not None:
            return cached
        base = self.placements[role_id]
        polygon_local = [
            geo.rotate_point(local_x, local_y, rotation)
            for local_x, local_y in geo.to_points(base["footprintPolygon"])
        ]
        ports_local = [
            geo.rotate_point(float(port["localX"]), float(port["localY"]), rotation)
            for port in (base.get("ioPorts") or [])
        ]
        shape = _RotationShape(
            polygon_local=polygon_local,
            bbox_local=geo.bounding_box(polygon_local),
            ports_local=ports_local,
        )
        self._shape_cache[key] = shape
        return shape

    def _nearest_node_point(self, point: geo.Point) -> geo.Point | None:
        """最近通道节点坐标（与 ``RoadGraph.nearest_node`` 同口径：严格小于才替换）。"""
        best_dist = math.inf
        best: geo.Point | None = None
        px, py = point
        for _node_id, node_x, node_y in self._node_points:
            distance = math.hypot(px - node_x, py - node_y)
            if distance < best_dist - 1e-12:
                best_dist = distance
                best = (node_x, node_y)
        return best

    # -- 判定 -------------------------------------------------------------

    def inside_floor(
        self,
        polygon: Sequence[geo.Point],
        bbox: tuple[float, float, float, float] | None = None,
    ) -> bool:
        """多边形是否完全位于厂房边界内（含凹多边形穿角判定）。

        轴对齐矩形厂房直接走外包盒判定（与逐顶点射线法等价，容差 ``geo.EPS``）。
        """
        if not polygon:
            return False
        if self.floor_is_rect:
            box = bbox if bbox is not None else geo.bounding_box(list(polygon))
            fx0, fy0, fx1, fy1 = self.floor_bbox
            return (
                box[0] >= fx0 - geo.EPS
                and box[1] >= fy0 - geo.EPS
                and box[2] <= fx1 + geo.EPS
                and box[3] <= fy1 + geo.EPS
            )
        if self.floor_is_convex:
            return all(
                geo.point_in_polygon(point, self.floor, include_boundary=True) for point in polygon
            )
        if not geo.polygon_inside(polygon, self.floor):
            return False
        return not _strict_boundary_crossing(polygon, self.floor)

    def aisle_accessible(self, placement: dict[str, Any], polygon: Sequence[geo.Point]) -> bool:
        """至少一个端口（无端口取质心）可无穿墙接入最近通道节点。"""
        ports = placement.get("ioPorts", []) or []
        points = [geo.placement_port_world(placement, port) for port in ports]
        return self._points_accessible(points, polygon)

    def _points_accessible(
        self, points: Sequence[geo.Point], polygon: Sequence[geo.Point]
    ) -> bool:
        """给定候选接入点（无端口取质心），是否至少一个可无穿墙接入最近通道节点。"""
        candidates = list(points) or [geo.polygon_centroid(list(polygon))]
        for point in candidates:
            projection = self._nearest_node_point(point)
            if projection is None:
                continue
            if not self._access_blocked(point, projection):
                return True
        return False

    def _access_blocked(self, point: geo.Point, node_point: geo.Point) -> bool:
        """接入段是否穿越阻断障碍（与 ``routing._access_hits_obstacle`` 同口径）。"""
        if math.dist(point, node_point) <= geo.EPS:
            return False
        sx0, sx1 = (point[0], node_point[0]) if point[0] <= node_point[0] else (node_point[0], point[0])
        sy0, sy1 = (point[1], node_point[1]) if point[1] <= node_point[1] else (node_point[1], point[1])
        for polygon, bbox in self._blocking_boxes:
            if (
                sx1 < bbox[0] - geo.EPS
                or sx0 > bbox[2] + geo.EPS
                or sy1 < bbox[1] - geo.EPS
                or sy0 > bbox[3] + geo.EPS
            ):
                continue
            if geo.segment_intersects_polygon(point, node_point, polygon):
                return True
        return False

    def candidate_placement(
        self, role_id: str, x: float, y: float, rotation_deg: float
    ) -> dict[str, Any]:
        """按给定坐标与朝向构造候选放置（继承原工位轮廓与端口）。"""
        base = self.placements[role_id]
        placement = dict(base)
        placement["posX"] = float(x)
        placement["posY"] = float(y)
        placement["rotationDeg"] = float(rotation_deg)
        return placement

    def screen_placement(
        self,
        role_id: str,
        x: float,
        y: float,
        rotation_deg: float,
        *,
        other_role_ids: Sequence[str],
        require_aisle_access: bool = True,
        rule_severities: Sequence[str] = ("hard_gate", "warning"),
    ) -> ScreenResult:
        """对单个候选放置执行六类空间判定，返回三态、中文原因与工程码。

        阶段 5A–6A 审计 P2-02：轮廓与端口按（工位, 朝向）预计算旋转后的局部形状，
        每格只做平移；规则、对手工位与严重度集合均走缓存。
        """
        shape = self._shape_for(role_id, rotation_deg)
        polygon = [(local_x + x, local_y + y) for local_x, local_y in shape.polygon_local]
        bbox = (
            shape.bbox_local[0] + x,
            shape.bbox_local[1] + y,
            shape.bbox_local[2] + x,
            shape.bbox_local[3] + y,
        )

        others_key = (role_id, tuple(other_role_ids))
        others = self._others_cache.get(others_key)
        if others is None:
            others = [item for item in dict.fromkeys(other_role_ids) if item != role_id]
            self._others_cache[others_key] = others

        reasons: list[str] = []
        codes: list[str] = []
        keys: list[str] = []

        def _add(reason_key: str, text: str) -> None:
            reasons.append(text)
            codes.append(CODE_BY_REASON[reason_key])
            keys.append(reason_key)

        # 1) 越界（含凹多边形穿角）
        if not self.inside_floor(polygon, bbox):
            _add(REASON_OUT_OF_BOUNDS, "超出厂房边界")

        # 2) 障碍碰撞（全部障碍，不论 blocksRouting）
        for obstacle in self.obstacles:
            if _bbox_overlap(bbox, obstacle.bbox) and (
                geo.polygon_intersection_area(polygon, obstacle.polygon) > AREA_EPS
            ):
                _add(REASON_OBSTACLE, f"与{obstacle.display_name}重叠")

        # 3) 其他工位重叠
        for other_id in others:
            station = self.stations.get(other_id)
            if station is None:
                continue
            if _bbox_overlap(bbox, station.bbox) and (
                geo.polygon_intersection_area(polygon, station.polygon) > AREA_EPS
            ):
                _add(REASON_STATION, f"与{station.display_name}重叠")

        # 4) 走廊安全包络
        for envelope in self.aisle_envelopes:
            if _bbox_overlap(bbox, envelope.bbox) and (
                geo.polygon_intersection_area(polygon, envelope.polygon) > AREA_EPS
            ):
                _add(REASON_AISLE, f"占用{envelope.display_name}")

        # 5) 净距规则（hard_gate → 不可行；其余等级 → 预警）
        severities_key = tuple(str(item) for item in rule_severities)
        allowed_severities = self._severity_cache.get(severities_key)
        if allowed_severities is None:
            allowed_severities = set(severities_key)
            self._severity_cache[severities_key] = allowed_severities
        for rule, other_id in self.rules_for(role_id):
            if other_id not in others or str(rule.get("severity")) not in allowed_severities:
                continue
            station = self.stations.get(other_id)
            if station is None:
                continue
            basis = str(rule.get("distanceBasis", "edge_to_edge"))
            min_distance = rule.get("minDistanceM")
            max_distance = rule.get("maxDistanceM")
            severity = str(rule.get("severity"))
            if basis == "edge_to_edge":
                # P2-02：先用外包盒间距剔除不可能触发规则的组合（判定结果不变）
                if not _clearance_needs_exact(bbox, station.bbox, min_distance, max_distance):
                    continue
                distance = geo.polygon_edge_distance(polygon, station.polygon)
            else:
                distance = geo.polygon_center_distance(polygon, station.polygon)
            if min_distance is not None and distance + DIST_EPS < float(min_distance):
                text = (
                    f"与{station.display_name}净距 {distance:.2f} m，"
                    f"小于硬约束要求 {float(min_distance):.2f} m"
                    if severity == "hard_gate"
                    else f"与{station.display_name}净距 {distance:.2f} m，"
                    f"小于建议净距 {float(min_distance):.2f} m"
                )
                _add(REASON_HARD_GATE if severity == "hard_gate" else REASON_WARNING, text)
            elif max_distance is not None and distance - DIST_EPS > float(max_distance):
                text = (
                    f"与{station.display_name}净距 {distance:.2f} m，"
                    f"超过最大允许距离 {float(max_distance):.2f} m"
                )
                _add(REASON_HARD_GATE if severity == "hard_gate" else REASON_WARNING, text)

        # 6) 走廊端口接入
        if require_aisle_access:
            port_points = [(local_x + x, local_y + y) for local_x, local_y in shape.ports_local]
            if not self._points_accessible(port_points, polygon):
                _add(REASON_NO_ACCESS, "端口无法无遮挡接入走廊")

        # 同一原因可能命中多个对象（如多条走廊包络），按 (原因, 工程码) 去重保持业务可读性
        deduped: list[tuple[str, str]] = []
        for reason, code in zip(reasons, codes):
            if (reason, code) not in deduped:
                deduped.append((reason, code))
        reasons = [item[0] for item in deduped]
        codes = [item[1] for item in deduped]

        if any(code in INFEASIBLE_CODES for code in codes):
            status = STATUS_INFEASIBLE
        elif codes:
            status = STATUS_WARNING
        else:
            status = STATUS_FEASIBLE

        primary = next((key for key in REASON_PRIORITY if key in keys), None)
        return ScreenResult(
            status=status,
            reasons=tuple(reasons),
            codes=tuple(codes),
            primary=primary,
        )


def _aisle_envelopes(layout: dict[str, Any], clearance_m: float) -> list[StaticPolygon]:
    """按「边两端点 + 法向偏置 widthM/2 + 净距」的矩形禁占带构造走廊安全包络。"""
    nodes = rt.build_nodes(layout)
    envelopes: list[StaticPolygon] = []
    for raw in layout.get("aisleGraph", {}).get("edges", []):
        start = nodes.get(str(raw["fromNodeId"]))
        end = nodes.get(str(raw["toNodeId"]))
        if start is None or end is None:
            continue
        dx, dy = end[0] - start[0], end[1] - start[1]
        length = math.hypot(dx, dy)
        if length <= DIST_EPS:
            continue
        half = float(raw["widthM"]) / 2.0 + float(clearance_m)
        nx, ny = -dy / length, dx / length
        polygon = [
            (start[0] + nx * half, start[1] + ny * half),
            (end[0] + nx * half, end[1] + ny * half),
            (end[0] - nx * half, end[1] - ny * half),
            (start[0] - nx * half, start[1] - ny * half),
        ]
        edge_id = str(raw["edgeId"])
        envelopes.append(
            StaticPolygon(
                key=edge_id,
                display_name="通道安全包络",
                polygon=polygon,
                bbox=geo.bounding_box(polygon),
            )
        )
    return envelopes


# ---------------------------------------------------------------------------
# 对外主入口：单工位红黄绿可行域 + 最近吸附
# ---------------------------------------------------------------------------


def _validate_grid_params(grid_step_m: float, aisle_clearance_m: float) -> None:
    if not (0.5 - 1e-9 <= float(grid_step_m) <= 2.0 + 1e-9):
        raise ValueError(f"grid_step_m 仅支持 [0.5, 2.0] m，收到：{grid_step_m!r}")
    if not (0.0 - 1e-9 <= float(aisle_clearance_m) <= 3.0 + 1e-9):
        raise ValueError(f"aisle_clearance_m 仅支持 [0.0, 3.0] m，收到：{aisle_clearance_m!r}")


def _grid_axes(
    floor: Sequence[geo.Point], step_m: float
) -> tuple[list[float], list[float]]:
    """按外包盒生成正交网格坐标轴（含首尾端点，等距）。"""
    x0, y0, x1, y1 = geo.bounding_box(list(floor))
    nx = int(math.floor((x1 - x0) / step_m + 1e-9)) + 1
    ny = int(math.floor((y1 - y0) / step_m + 1e-9)) + 1
    xs = [x0 + index * step_m for index in range(max(1, nx))]
    ys = [y0 + index * step_m for index in range(max(1, ny))]
    return xs, ys


def _effective_step(
    floor: Sequence[geo.Point], grid_step_m: float
) -> tuple[float, list[str]]:
    """点数上限保护：超限时按外包盒面积放大步长，返回 (有效步长, 中文告警)。"""
    x0, y0, x1, y1 = geo.bounding_box(list(floor))
    area = max((x1 - x0) * (y1 - y0), 0.0)
    step = float(grid_step_m)
    warnings: list[str] = []
    xs, ys = _grid_axes(floor, step)
    if len(xs) * len(ys) <= MAX_GRID_POINTS:
        return step, warnings
    estimated = len(xs) * len(ys)
    step = max(step, math.ceil(math.sqrt(area / MAX_GRID_POINTS) * 10.0) / 10.0)
    while True:
        xs, ys = _grid_axes(floor, step)
        if len(xs) * len(ys) <= MAX_GRID_POINTS:
            break
        step = round(step + 0.1, 4)
    warnings.append(
        f"网格点数 {estimated} 超过 {MAX_GRID_POINTS} 上限，已自动放大步长至 {step:.1f} m。"
    )
    return step, warnings


def _screen_grid(
    context: SpatialContext,
    role_id: str,
    rotation_deg: float,
    xs: Sequence[float],
    ys: Sequence[float],
    other_role_ids: Sequence[str],
) -> list[tuple[float, float, ScreenResult]]:
    """栅格化筛查：仅返回中心点落在厂房边界内的格。"""
    cells: list[tuple[float, float, ScreenResult]] = []
    if context.floor_is_rect:
        fx0, fy0, fx1, fy1 = context.floor_bbox
        inside_xs = [x for x in xs if fx0 - geo.EPS <= x <= fx1 + geo.EPS]
        inside_ys = [y for y in ys if fy0 - geo.EPS <= y <= fy1 + geo.EPS]
        for x in inside_xs:
            for y in inside_ys:
                result = context.screen_placement(
                    role_id, x, y, rotation_deg, other_role_ids=other_role_ids
                )
                cells.append((round(x, 4), round(y, 4), result))
        return cells
    for x in xs:
        for y in ys:
            if not geo.point_in_polygon((x, y), context.floor, include_boundary=True):
                continue
            result = context.screen_placement(
                role_id, x, y, rotation_deg, other_role_ids=other_role_ids
            )
            cells.append((round(x, 4), round(y, 4), result))
    return cells


def _nearest_green(
    cells: Sequence[tuple[float, float, ScreenResult]],
    origin_x: float,
    origin_y: float,
    rotation_deg: float,
    *,
    rotated: bool,
) -> dict[str, Any] | None:
    """最近可行格（距离并列按 (x, y) 升序）。"""
    greens = [item for item in cells if item[2].status == STATUS_FEASIBLE]
    if not greens:
        return None
    best = min(
        greens,
        key=lambda item: (
            round(math.hypot(item[0] - origin_x, item[1] - origin_y), 9),
            item[0],
            item[1],
        ),
    )
    distance = math.hypot(best[0] - origin_x, best[1] - origin_y)
    return {
        "posX": best[0],
        "posY": best[1],
        "rotationDeg": float(rotation_deg),
        "distanceM": round(distance, 4),
        "rotated": bool(rotated),
    }


def compute_feasibility_map(
    case: CasePackage,
    scenario: ScenarioPackage,
    role_id: str,
    *,
    layout_override: dict[str, Any] | None = None,
    rotation_deg: float | None = None,
    grid_step_m: float = 1.0,
    allow_rotation_search: bool = False,
    aisle_clearance_m: float = 0.2,
) -> dict[str, Any]:
    """计算单个工位的红黄绿可行域栅格、当前位置精确状态与最近可行格。

    - ``layout_override``：传入草稿平面时在内存中推演（零写盘）；
    - ``rotation_deg``：缺省取当前放置朝向；
    - ``grid_step_m``：``[0.5, 2.0]`` m，点数超 4000 时自动放大并返回 ``effectiveGridStepM``；
    - ``allow_rotation_search``：同朝向无绿格时遍历 0/90/180/270 全部其余朝向，
      按 ``(distanceM, rotationDeg, posX, posY)`` 选出欧氏距离最近的绿格。
    """
    started = time.perf_counter()
    _validate_grid_params(grid_step_m, aisle_clearance_m)
    layout = layout_override if layout_override is not None else scenario.layout
    context = SpatialContext(case, layout, aisle_clearance_m=aisle_clearance_m)
    if role_id not in context.placements:
        raise ValueError(f"当前平面中不存在工位：{role_id}")

    base = context.placements[role_id]
    current_x = float(base["posX"])
    current_y = float(base["posY"])
    current_rotation = float(base.get("rotationDeg", 0.0))
    rotation = current_rotation if rotation_deg is None else float(rotation_deg)
    other_role_ids = sorted(context.placements)

    step, warnings = _effective_step(context.floor, grid_step_m)
    xs, ys = _grid_axes(context.floor, step)
    cells = _screen_grid(context, role_id, rotation, xs, ys, other_role_ids)

    counts = {
        STATUS_FEASIBLE: 0,
        STATUS_WARNING: 0,
        STATUS_INFEASIBLE: 0,
        "total": len(cells),
    }
    payload_cells: list[dict[str, Any]] = []
    for x, y, result in cells:
        counts[result.status] += 1
        payload_cells.append(
            {
                "x": x,
                "y": y,
                "status": result.status,
                "reasons": list(result.reasons),
                "reasonCodes": list(result.codes),
            }
        )

    current = context.screen_placement(
        role_id, current_x, current_y, current_rotation, other_role_ids=other_role_ids
    )
    current_status = {
        "posX": current_x,
        "posY": current_y,
        "rotationDeg": current_rotation,
        "status": current.status,
        "reasons": list(current.reasons),
        "reasonCodes": list(current.codes),
    }

    nearest = _nearest_green(cells, current_x, current_y, rotation, rotated=False)
    if nearest is None and allow_rotation_search:
        rotated_candidates: list[dict[str, Any]] = []
        for candidate_rotation in ALL_ROTATIONS_DEG:
            if abs(candidate_rotation - rotation) <= 1e-9:
                continue
            rotated_cells = _screen_grid(
                context, role_id, candidate_rotation, xs, ys, other_role_ids
            )
            candidate = _nearest_green(
                rotated_cells, current_x, current_y, candidate_rotation, rotated=True
            )
            if candidate is not None:
                rotated_candidates.append(candidate)
        if rotated_candidates:
            nearest = min(
                rotated_candidates,
                key=lambda item: (
                    item["distanceM"],
                    item["rotationDeg"],
                    item["posX"],
                    item["posY"],
                ),
            )

    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 3)
    return {
        "roleId": str(role_id),
        "rotationDeg": float(rotation),
        "requestedGridStepM": float(grid_step_m),
        "effectiveGridStepM": float(step),
        "cells": payload_cells,
        "counts": counts,
        "currentStatus": current_status,
        "nearestFeasible": nearest,
        "warnings": warnings,
        "elapsedMs": elapsed_ms,
    }


__all__ = [
    "ALL_ROTATIONS_DEG",
    "AREA_EPS",
    "CODE_BY_REASON",
    "DIST_EPS",
    "INFEASIBLE_CODES",
    "MAX_GRID_POINTS",
    "REASON_AISLE",
    "REASON_HARD_GATE",
    "REASON_NO_ACCESS",
    "REASON_OBSTACLE",
    "REASON_OUT_OF_BOUNDS",
    "REASON_PRIORITY",
    "REASON_STATION",
    "REASON_WARNING",
    "STATUS_FEASIBLE",
    "STATUS_INFEASIBLE",
    "STATUS_WARNING",
    "ScreenResult",
    "SpatialContext",
    "StaticPolygon",
    "ceil_3",
    "compute_feasibility_map",
]
