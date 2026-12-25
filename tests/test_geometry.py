"""确定性几何与净距内核单元测试。"""

from __future__ import annotations

import math

import pytest

from engine.solvers import geometry as geo


def _rect(x1: float, y1: float, x2: float, y2: float):
    return [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]


def test_transform_point_rotation_and_translation():
    assert geo.transform_point(0.0, 2.0, 4.0, 6.0, 0.0) == (4.0, 8.0)
    # 逆时针 90°：局部 (0, 2) → (-2, 0)
    x, y = geo.transform_point(0.0, 2.0, 10.0, 5.0, 90.0)
    assert x == pytest.approx(8.0)
    assert y == pytest.approx(5.0)
    # 逆时针 180°
    x, y = geo.transform_point(1.0, -3.0, 0.0, 0.0, 180.0)
    assert (x, y) == pytest.approx((-1.0, 3.0))


def test_placement_world_polygon_and_centroid():
    placement = {
        "posX": 10.0,
        "posY": 20.0,
        "rotationDeg": 90.0,
        "footprintPolygon": [{"x": -1, "y": -2}, {"x": 1, "y": -2}, {"x": 1, "y": 2}, {"x": -1, "y": 2}],
    }
    poly = geo.placement_world_polygon(placement)
    # 旋转 90° 后长边变为东西向：x ∈ [8, 12], y ∈ [19, 21]
    cx, cy = geo.polygon_centroid(poly)
    assert (cx, cy) == pytest.approx((10.0, 20.0))
    assert geo.polygon_area(poly) == pytest.approx(8.0)


def test_edge_to_edge_distance_adjacent_and_diagonal():
    a = _rect(0, 0, 4, 4)
    b = _rect(6, 0, 10, 4)
    assert geo.polygon_edge_distance(a, b) == pytest.approx(2.0)
    c = _rect(5, 5, 9, 9)  # 与 a 的 x 间隙 1，y 间隙 1 → √2
    assert geo.polygon_edge_distance(a, c) == pytest.approx(math.sqrt(2.0))
    assert geo.polygon_center_distance(a, b) == pytest.approx(6.0)


def test_overlap_area_and_overlap_returns_zero_distance():
    a = _rect(2, 4, 6, 8)
    b = _rect(5, 4, 11, 8)
    assert geo.polygon_intersection_area(a, b) == pytest.approx(4.0)
    assert geo.polygon_edge_distance(a, b) == 0.0

    # 仅边界接触不算重叠
    c = _rect(4, 0, 8, 4)
    d = _rect(8, 0, 12, 4)
    assert geo.polygon_intersection_area(c, d) == pytest.approx(0.0, abs=1e-12)


def test_polygon_inside_and_out_of_bounds_depth():
    floor = _rect(0, 0, 40, 24)
    assert geo.polygon_inside(_rect(1, 1, 5, 5), floor)
    assert geo.polygon_inside(_rect(0, 0, 40, 24), floor)
    outside = _rect(38, 1, 43, 5)
    assert not geo.polygon_inside(outside, floor)
    assert geo.polygon_outside_depth(outside, floor) == pytest.approx(3.0)


def test_segment_polygon_crossing_and_projection():
    wall = _rect(19.5, 0, 20.5, 8.5)
    # 东西向穿过隔墙南段
    assert geo.segment_intersects_polygon((18.0, 4.0), (22.0, 4.0), wall)
    # 从门洞上方通过（y=10 > 8.5）不穿墙
    assert not geo.segment_intersects_polygon((18.0, 10.0), (22.0, 10.0), wall)
    # 接入走廊的竖直段不穿墙
    assert not geo.segment_intersects_polygon((12.0, 8.0), (12.0, 10.0), wall)

    proj, dist, t = geo.point_segment_projection((12.0, 13.0), (12.0, 10.0), (12.0, 22.0))
    assert proj == pytest.approx((12.0, 13.0))
    assert dist == pytest.approx(0.0)
    assert t == pytest.approx(0.25)


def test_point_in_polygon_boundary_semantics():
    square = _rect(0, 0, 4, 4)
    assert geo.point_in_polygon((2, 2), square)
    assert geo.point_in_polygon((0, 0), square, include_boundary=True)
    assert not geo.point_in_polygon((0, 0), square, include_boundary=False)
    assert not geo.point_in_polygon((5, 2), square)
