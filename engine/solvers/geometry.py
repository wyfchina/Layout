"""确定性二维几何内核（物理世界右手系 SI 米制，逆时针旋转为正）。

约定（见 docs/metrics-and-routing-spec.md §1.2）：
- 物理工程世界坐标系：厂房左下角为原点，+X 向东、+Y 向北，单位 m；
- 工位轮廓 ``footprintPolygon`` 为局部多边形，绕局部原点逆时针旋转 ``rotationDeg`` 后平移 ``(posX, posY)``；
- I/O 端口同理：``localX/localY`` 经旋转与平移得到世界坐标。

全部函数均为纯函数，无第三方依赖。
"""

from __future__ import annotations

import math
from typing import Any, Iterable, Sequence

Point = tuple[float, float]
EPS = 1e-9


# ---------------------------------------------------------------------------
# 基础变换
# ---------------------------------------------------------------------------


def rotate_point(x: float, y: float, rotation_deg: float) -> Point:
    """绕原点逆时针旋转（角度制）。"""
    if rotation_deg == 0:
        return (float(x), float(y))
    rad = math.radians(rotation_deg)
    cos_a, sin_a = math.cos(rad), math.sin(rad)
    return (x * cos_a - y * sin_a, x * sin_a + y * cos_a)


def transform_point(local_x: float, local_y: float, pos_x: float, pos_y: float, rotation_deg: float) -> Point:
    """局部坐标 → 世界坐标：先逆时针旋转，再平移。"""
    rx, ry = rotate_point(local_x, local_y, rotation_deg)
    return (rx + pos_x, ry + pos_y)


def to_points(polygon: Iterable[Any]) -> list[Point]:
    """把 ``[{x, y}, ...]`` 或 ``[(x, y), ...]`` 统一为点元组列表。"""
    pts: list[Point] = []
    for p in polygon:
        if isinstance(p, dict):
            pts.append((float(p["x"]), float(p["y"])))
        else:
            pts.append((float(p[0]), float(p[1])))
    return pts


def transform_polygon(polygon: Iterable[Any], pos_x: float, pos_y: float, rotation_deg: float) -> list[Point]:
    """世界坐标下的工位/障碍外轮廓多边形。"""
    return [transform_point(x, y, pos_x, pos_y, rotation_deg) for x, y in to_points(polygon)]


def placement_world_polygon(placement: dict[str, Any]) -> list[Point]:
    return transform_polygon(
        placement["footprintPolygon"],
        float(placement["posX"]),
        float(placement["posY"]),
        float(placement.get("rotationDeg", 0.0)),
    )


def placement_port_world(placement: dict[str, Any], port: dict[str, Any]) -> Point:
    return transform_point(
        float(port["localX"]),
        float(port["localY"]),
        float(placement["posX"]),
        float(placement["posY"]),
        float(placement.get("rotationDeg", 0.0)),
    )


# ---------------------------------------------------------------------------
# 多边形度量
# ---------------------------------------------------------------------------


def signed_area(points: Sequence[Point]) -> float:
    n = len(points)
    if n < 3:
        return 0.0
    total = 0.0
    for i in range(n):
        x1, y1 = points[i]
        x2, y2 = points[(i + 1) % n]
        total += x1 * y2 - x2 * y1
    return total / 2.0


def polygon_area(points: Sequence[Point]) -> float:
    return abs(signed_area(points))


def _ensure_ccw(points: Sequence[Point]) -> list[Point]:
    pts = list(points)
    return pts if signed_area(pts) >= 0 else list(reversed(pts))


def polygon_centroid(points: Sequence[Point]) -> Point:
    """面积加权质心；退化多边形回退为顶点平均值。"""
    area = signed_area(points)
    if abs(area) < EPS:
        n = max(len(points), 1)
        return (sum(p[0] for p in points) / n, sum(p[1] for p in points) / n)
    cx = cy = 0.0
    n = len(points)
    for i in range(n):
        x1, y1 = points[i]
        x2, y2 = points[(i + 1) % n]
        cross = x1 * y2 - x2 * y1
        cx += (x1 + x2) * cross
        cy += (y1 + y2) * cross
    factor = 1.0 / (6.0 * area)
    return (cx * factor, cy * factor)


def bounding_box(points: Sequence[Point]) -> tuple[float, float, float, float]:
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return (min(xs), min(ys), max(xs), max(ys))


def _bbox_disjoint(a: Sequence[Point], b: Sequence[Point], tol: float = EPS) -> bool:
    ax1, ay1, ax2, ay2 = bounding_box(a)
    bx1, by1, bx2, by2 = bounding_box(b)
    return ax2 < bx1 - tol or bx2 < ax1 - tol or ay2 < by1 - tol or by2 < ay1 - tol


def _cross(o: Point, a: Point, b: Point) -> float:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def is_convex(points: Sequence[Point], tol: float = 1e-9) -> bool:
    pts = list(points)
    n = len(pts)
    if n < 3:
        return False
    sign = 0
    for i in range(n):
        c = _cross(pts[i], pts[(i + 1) % n], pts[(i + 2) % n])
        if abs(c) <= tol:
            continue
        s = 1 if c > 0 else -1
        if sign == 0:
            sign = s
        elif s != sign:
            return False
    return True


def _clip_by_halfplane(subject: list[Point], a: Point, b: Point) -> list[Point]:
    """保留位于有向边 a→b 左侧（含边界）的部分（Sutherland–Hodgman 单边裁剪）。"""
    if not subject:
        return []
    output: list[Point] = []
    n = len(subject)
    for i in range(n):
        cur = subject[i]
        nxt = subject[(i + 1) % n]
        c_cur = _cross(a, b, cur)
        c_nxt = _cross(a, b, nxt)
        inside_cur = c_cur >= -EPS
        inside_nxt = c_nxt >= -EPS
        if inside_cur:
            output.append(cur)
        if inside_cur != inside_nxt:
            denom = c_cur - c_nxt
            if abs(denom) > EPS:
                t = c_cur / denom
                output.append((cur[0] + t * (nxt[0] - cur[0]), cur[1] + t * (nxt[1] - cur[1])))
    return output


def polygon_intersection(subject: Sequence[Point], clip: Sequence[Point]) -> list[Point]:
    """凸多边形裁剪（``clip`` 必须为凸多边形；结果多边形顶点列表）。"""
    clip_ccw = _ensure_ccw(clip)
    result = list(subject)
    n = len(clip_ccw)
    for i in range(n):
        a = clip_ccw[i]
        b = clip_ccw[(i + 1) % n]
        result = _clip_by_halfplane(result, a, b)
        if not result:
            return []
    return result


def polygon_intersection_area(p1: Sequence[Point], p2: Sequence[Point]) -> float:
    """两个多边形交集面积（m²）。两者均为凸多边形（矩形/规则轮廓）时精确。"""
    if len(p1) < 3 or len(p2) < 3:
        return 0.0
    if _bbox_disjoint(p1, p2):
        return 0.0
    if is_convex(p2):
        inter = polygon_intersection(p1, p2)
        return max(polygon_area(inter), 0.0)
    if is_convex(p1):
        inter = polygon_intersection(p2, p1)
        return max(polygon_area(inter), 0.0)
    # 通用兜底：把 p1 扇形三角剖分后逐三角形与凸包近似（不常见于设施轮廓）
    area = 0.0
    for i in range(1, len(p1) - 1):
        tri = [p1[0], p1[i], p1[i + 1]]
        if is_convex(tri):
            area += polygon_area(polygon_intersection(tri, p2))
    return area


def point_on_segment(p: Point, a: Point, b: Point, tol: float = 1e-9) -> bool:
    if abs(_cross(a, b, p)) > tol * max(1.0, math.dist(a, b)):
        return False
    return min(a[0], b[0]) - tol <= p[0] <= max(a[0], b[0]) + tol and min(a[1], b[1]) - tol <= p[1] <= max(
        a[1], b[1]
    ) + tol


def point_in_polygon(p: Point, polygon: Sequence[Point], *, include_boundary: bool = True) -> bool:
    """射线法判定点是否在多边形内。"""
    pts = list(polygon)
    n = len(pts)
    if n < 3:
        return False
    for i in range(n):
        if point_on_segment(p, pts[i], pts[(i + 1) % n]):
            return include_boundary
    x, y = p
    inside = False
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            x_int = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x < x_int:
                inside = not inside
    return inside


def _orient(a: Point, b: Point, c: Point) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def segments_intersect(a: Point, b: Point, c: Point, d: Point) -> bool:
    """两条线段是否相交（含端点接触与共线重叠）。"""
    o1 = _orient(a, b, c)
    o2 = _orient(a, b, d)
    o3 = _orient(c, d, a)
    o4 = _orient(c, d, b)
    if ((o1 > EPS and o2 < -EPS) or (o1 < -EPS and o2 > EPS)) and (
        (o3 > EPS and o4 < -EPS) or (o3 < -EPS and o4 > EPS)
    ):
        return True
    if abs(o1) <= EPS and point_on_segment(c, a, b):
        return True
    if abs(o2) <= EPS and point_on_segment(d, a, b):
        return True
    if abs(o3) <= EPS and point_on_segment(a, c, d):
        return True
    if abs(o4) <= EPS and point_on_segment(b, c, d):
        return True
    return False


def point_segment_projection(p: Point, a: Point, b: Point) -> tuple[Point, float, float]:
    """点 p 到线段 ab 的正交投影：返回 (投影点, 距离, 参数 t∈[0,1])。"""
    dx, dy = b[0] - a[0], b[1] - a[1]
    seg_len_sq = dx * dx + dy * dy
    if seg_len_sq < EPS:
        q = a
        return (q, math.dist(p, q), 0.0)
    t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / seg_len_sq
    t_clamped = min(1.0, max(0.0, t))
    q = (a[0] + t_clamped * dx, a[1] + t_clamped * dy)
    return (q, math.dist(p, q), t_clamped)


def segment_segment_distance(a: Point, b: Point, c: Point, d: Point) -> float:
    if segments_intersect(a, b, c, d):
        return 0.0
    return min(
        point_segment_projection(a, c, d)[1],
        point_segment_projection(b, c, d)[1],
        point_segment_projection(c, a, b)[1],
        point_segment_projection(d, a, b)[1],
    )


def polygon_edge_distance(p1: Sequence[Point], p2: Sequence[Point]) -> float:
    """多边形外轮廓边到边最小净距（重叠/交叉/包含时为 0）。"""
    if polygon_intersection_area(p1, p2) > EPS:
        return 0.0
    if point_in_polygon(p1[0], p2) or point_in_polygon(p2[0], p1):
        return 0.0
    best = math.inf
    n1, n2 = len(p1), len(p2)
    for i in range(n1):
        a, b = p1[i], p1[(i + 1) % n1]
        for j in range(n2):
            c, d = p2[j], p2[(j + 1) % n2]
            dist = segment_segment_distance(a, b, c, d)
            if dist < best:
                best = dist
                if best <= EPS:
                    return 0.0
    return best


def polygon_center_distance(p1: Sequence[Point], p2: Sequence[Point]) -> float:
    return math.dist(polygon_centroid(p1), polygon_centroid(p2))


def polygon_inside(polygon: Sequence[Point], boundary: Sequence[Point]) -> bool:
    """多边形是否完全位于边界多边形内部（含边界）。"""
    if not polygon:
        return False
    for p in polygon:
        if not point_in_polygon(p, boundary, include_boundary=True):
            return False
    # 顶点全在内部仍可能穿出（凹边界例外），检查边与边界交点
    nb = len(boundary)
    np_ = len(polygon)
    for i in range(np_):
        a, b = polygon[i], polygon[(i + 1) % np_]
        for j in range(nb):
            c, d = boundary[j], boundary[(j + 1) % nb]
            if segments_intersect(a, b, c, d):
                # 与边界有接触，只有整个线段都落在边界上（共线贴边）才算允许
                if not (point_on_segment(a, c, d) and point_on_segment(b, c, d)):
                    # 相交于边界点且其余部分在内部：取中点验证
                    mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
                    if not point_in_polygon(mid, boundary, include_boundary=True):
                        return False
    return True


def polygon_outside_depth(polygon: Sequence[Point], boundary: Sequence[Point]) -> float:
    """多边形越出边界的最远距离（全部在内部时为 0）。"""
    depth = 0.0
    for p in polygon:
        if not point_in_polygon(p, boundary, include_boundary=True):
            best = min(point_segment_projection(p, boundary[i], boundary[(i + 1) % len(boundary)])[1] for i in range(len(boundary)))
            depth = max(depth, best)
    return depth


def segment_intersects_polygon(a: Point, b: Point, polygon: Sequence[Point]) -> bool:
    """线段是否穿越或接触多边形（用于接入段穿墙检测）。"""
    if point_in_polygon(a, polygon, include_boundary=True) or point_in_polygon(b, polygon, include_boundary=True):
        return True
    n = len(polygon)
    for i in range(n):
        if segments_intersect(a, b, polygon[i], polygon[(i + 1) % n]):
            return True
    return False


def point_inside_strict(p: Point, polygon: Sequence[Point]) -> bool:
    """点是否严格位于多边形内部（不含边界）。"""
    return point_in_polygon(p, polygon, include_boundary=False) and not any(
        point_on_segment(p, polygon[i], polygon[(i + 1) % len(polygon)]) for i in range(len(polygon))
    )
