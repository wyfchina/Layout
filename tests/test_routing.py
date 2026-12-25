"""带权有向通道骨架图自动避障寻路测试（含限宽绕行、不可达原因分类与可复现性）。"""

from __future__ import annotations

from engine.solvers import routing as rt

FORKLIFT = rt.ClearanceSpec("forklift", 2.5, 2.6)
CART = rt.ClearanceSpec("manual_cart", 1.0, 1.8)


def _synthetic_layout(nodes, edges, obstacles=None):
    """构造最小可用的 layout_2d 片段；边元组可选第 9 项 costMultiplier（缺省 1.0）。"""
    parsed_edges = []
    for e in edges:
        eid, u, v, length, width, height, modes, one_way = e[:8]
        cost = e[8] if len(e) > 8 else 1.0
        parsed_edges.append(
            {
                "edgeId": eid,
                "fromNodeId": u,
                "toNodeId": v,
                "lengthM": length,
                "widthM": width,
                "heightLimitM": height,
                "allowedModes": modes,
                "oneWay": one_way,
                "costMultiplier": cost,
            }
        )
    return {
        "obstacles": obstacles or [],
        "aisleGraph": {
            "nodes": [{"nodeId": nid, "x": x, "y": y} for nid, x, y in nodes],
            "edges": parsed_edges,
        },
    }


ALL_MODES = ["forklift", "agv", "manual_cart", "pedestrian"]


def test_door_edge_feasibility_by_vehicle_width(benchmark_case):
    layout = benchmark_case.scenario("s01_baseline").layout
    graph = rt.RoadGraph(layout)
    door = graph.edge_by_id["e-door"]
    assert door.width_m == 1.8
    assert not rt.edge_feasible(door, FORKLIFT)
    assert rt.edge_feasible(door, CART)


def test_forklift_is_detoured_around_north_main_aisle(benchmark_case):
    layout = benchmark_case.scenario("s01_baseline").layout
    graph = rt.RoadGraph(layout)
    # flow-pr-03：cnc-01 端口 (12,13) → cnc-02 端口 (28,13)
    res03 = rt.route(graph, (12.0, 13.0), (28.0, 13.0), FORKLIFT)
    assert res03.reachable
    assert "e-door" not in res03.edge_path
    assert res03.node_path == ["n-w-m", "n-m-n1", "n-m-n2", "n-e-m"]
    assert res03.distance_m == 46.0

    # 手推车 flow-pr-06：qa 端口 (34,8) → asm 端口 (4,13)，允许走 1.8m 窄门
    res06 = rt.route(graph, (34.0, 8.0), (4.0, 13.0), CART)
    assert res06.reachable
    assert "e-door" in res06.edge_path
    assert res06.node_path == ["n-qa-acc", "n-e-m", "n-door-r", "n-door-l", "n-w-m", "n-w-s"]
    assert res06.distance_m == 35.0


def test_mandatory_waypoint_is_enforced(benchmark_case):
    layout = benchmark_case.scenario("s01_baseline").layout
    graph = rt.RoadGraph(layout)
    res = rt.route(graph, (4.0, 13.0), (36.0, 13.0), FORKLIFT, mandatory_waypoints=["n-m-n2"])
    assert res.reachable
    assert "n-m-n2" in res.node_path
    assert res.distance_m == 62.0
    assert res.node_path == ["n-w-s", "n-w-m", "n-m-n1", "n-m-n2", "n-e-m", "n-qa-acc", "n-e-e"]


def test_equal_cost_paths_pick_lexicographically_smallest_node_sequence(benchmark_case):
    layout = benchmark_case.scenario("s01_baseline").layout
    graph = rt.RoadGraph(layout)
    # n-m-n2 → n-e-e 存在两条等长（20 m）路径：经 n-e-m→n-qa-acc 或经 n-e-n，应稳定选前者
    res = rt.route(graph, (12.0, 13.0), (36.0, 13.0), FORKLIFT)
    assert res.node_path[-3:] == ["n-e-m", "n-qa-acc", "n-e-e"]
    assert "n-e-n" not in res.node_path


def test_nearest_node_tie_break_uses_declaration_order(benchmark_case):
    layout = benchmark_case.scenario("s03_fault_injection").layout
    graph = rt.RoadGraph(layout)
    # 端口 (8, 8) 到 n-w-s (4,10) 与 n-w-m (12,10) 距离同为 √20，按节点声明顺序取 n-w-s
    node_id, dist, _ = graph.nearest_node((8.0, 8.0))
    assert node_id == "n-w-s"
    assert dist == __import__("math").sqrt(20.0)


def test_unreachable_classification_no_aisle_access(benchmark_case):
    layout = benchmark_case.scenario("s03_fault_injection").layout
    graph = rt.RoadGraph(layout)
    # flow-pr-07：asm 端口 (4,13) → dock-out 端口 (36,13)，n-e-e 无任何通道边
    res = rt.route(graph, (4.0, 13.0), (36.0, 13.0), FORKLIFT)
    assert not res.reachable
    assert res.reason_code == "NO_AISLE_ACCESS"
    assert res.distance_m == 0.0


def test_unreachable_classification_mode_width_and_deadlock():
    # 仅允许人行 → 叉车 MODE_FORBIDDEN
    layout_mode = _synthetic_layout(
        [("a", 0, 0), ("b", 10, 0)],
        [("e1", "a", "b", 10.0, 3.0, 4.5, ["pedestrian"], False)],
    )
    res = rt.route(rt.RoadGraph(layout_mode), (0.0, 0.0), (10.0, 0.0), FORKLIFT)
    assert res.reason_code == "MODE_FORBIDDEN"

    # 通道宽度 1.8 < 叉车 2.5 → WIDTH_OR_HEIGHT_EXCEEDED
    layout_width = _synthetic_layout(
        [("a", 0, 0), ("b", 10, 0)],
        [("e1", "a", "b", 10.0, 1.8, 4.5, ALL_MODES, False)],
    )
    res = rt.route(rt.RoadGraph(layout_width), (0.0, 0.0), (10.0, 0.0), FORKLIFT)
    assert res.reason_code == "WIDTH_OR_HEIGHT_EXCEEDED"

    # 门洞限高 2.0 < 叉车 2.6 → WIDTH_OR_HEIGHT_EXCEEDED
    layout_height = _synthetic_layout(
        [("a", 0, 0), ("b", 10, 0)],
        [("e1", "a", "b", 10.0, 3.0, 2.0, ALL_MODES, False)],
    )
    res = rt.route(rt.RoadGraph(layout_height), (0.0, 0.0), (10.0, 0.0), FORKLIFT)
    assert res.reason_code == "WIDTH_OR_HEIGHT_EXCEEDED"

    # 单行死锁：a→b、d→a、d→c 单行，b↔c 双向；从 b 出发无法到 a，但忽略单行方向可达
    layout_dead = _synthetic_layout(
        [("a", 0, 0), ("b", 10, 0), ("c", 20, 0), ("d", 10, 10)],
        [
            ("e-ab", "a", "b", 10.0, 3.0, 4.5, ALL_MODES, True),
            ("e-bc", "b", "c", 10.0, 3.0, 4.5, ALL_MODES, False),
            ("e-dc", "d", "c", 14.1421356, 3.0, 4.5, ALL_MODES, True),
            ("e-da", "d", "a", 14.1421356, 3.0, 4.5, ALL_MODES, True),
        ],
    )
    res = rt.route(rt.RoadGraph(layout_dead), (10.0, 0.0), (0.0, 0.0), FORKLIFT)
    assert res.reason_code == "ONE_WAY_DEADLOCK"


def test_access_segment_blocked_by_obstacle():
    wall = {"obstacleId": "w1", "polygon": [{"x": 4, "y": -1}, {"x": 6, "y": -1}, {"x": 6, "y": 1}, {"x": 4, "y": 1}], "blocksRouting": True}
    layout = _synthetic_layout(
        [("a", 10, 0), ("b", 20, 0)],
        [("e1", "a", "b", 10.0, 3.0, 4.5, ALL_MODES, False)],
        obstacles=[wall],
    )
    res = rt.route(rt.RoadGraph(layout), (0.0, 0.0), (20.0, 0.0), FORKLIFT, obstacles=rt.blocking_obstacles(layout))
    assert res.reason_code == "BLOCKED_BY_OBSTACLE"


def test_routing_is_deterministic_across_repeated_runs(benchmark_case):
    layout = benchmark_case.scenario("s02_improved").layout
    graph = rt.RoadGraph(layout)
    first = rt.route(graph, (30.0, 13.0), (12.0, 8.0), FORKLIFT)
    for _ in range(5):
        again = rt.route(rt.RoadGraph(layout), (30.0, 13.0), (12.0, 8.0), FORKLIFT)
        assert again.node_path == first.node_path
        assert again.edge_path == first.edge_path
        assert again.distance_m == first.distance_m
    assert first.distance_m == 47.0


def test_cost_multiplier_below_one_selects_minimum_weighted_path():
    """含 ``costMultiplier < 1.0`` 的边时，引擎必须返回加权代价最小的路径（而非几何最短）。"""
    nodes = [("a", 0, 0), ("b", 10, 0), ("c", 20, 0)]
    two_hop = [
        ("e-ab", "a", "b", 10.0, 3.0, 4.5, ALL_MODES, False),
        ("e-bc", "b", "c", 10.0, 3.0, 4.5, ALL_MODES, False),
    ]

    # 对照组：直达边 30 m × 1.0 = 30 > 两段 20 m，应走两段
    baseline_layout = _synthetic_layout(nodes, [*two_hop, ("e-direct", "a", "c", 30.0, 3.0, 4.5, ALL_MODES, False, 1.0)])
    res_base = rt.route(rt.RoadGraph(baseline_layout), (0.0, 0.0), (20.0, 0.0), FORKLIFT)
    assert res_base.reachable
    assert res_base.edge_path == ["e-ab", "e-bc"]
    assert res_base.node_path == ["a", "b", "c"]
    assert res_base.distance_m == 20.0

    # 实验组：直达边 30 m × 0.5 = 15 < 20，应走直达边（几何距离更长但加权代价更低）
    discounted_layout = _synthetic_layout(nodes, [*two_hop, ("e-direct", "a", "c", 30.0, 3.0, 4.5, ALL_MODES, False, 0.5)])
    res_discount = rt.route(rt.RoadGraph(discounted_layout), (0.0, 0.0), (20.0, 0.0), FORKLIFT)
    assert res_discount.reachable
    assert res_discount.edge_path == ["e-direct"]
    assert res_discount.node_path == ["a", "c"]
    # 距离口径仍是实际几何长度（30 m），加权代价只用于选路
    assert res_discount.distance_m == 30.0

    # 加权代价并列（两段 10×0.75×2 = 15 与直达 15×1.0 = 15）时按节点 ID 序列字典序最小决胜：
    # ["a","b","c"] < ["a","c"]，因此应走两段
    tie_layout = _synthetic_layout(
        nodes,
        [
            ("e-ab", "a", "b", 10.0, 3.0, 4.5, ALL_MODES, False, 0.75),
            ("e-bc", "b", "c", 10.0, 3.0, 4.5, ALL_MODES, False, 0.75),
            ("e-direct", "a", "c", 15.0, 3.0, 4.5, ALL_MODES, False, 1.0),
        ],
    )
    res_tie = rt.route(rt.RoadGraph(tie_layout), (0.0, 0.0), (20.0, 0.0), FORKLIFT)
    assert res_tie.reachable
    assert res_tie.node_path == ["a", "b", "c"]
    assert res_tie.edge_path == ["e-ab", "e-bc"]
    assert res_tie.distance_m == 20.0

    # 三段绕行总价更低时也应被选中（验证不是「少走几条边」的贪心）
    detour_layout = _synthetic_layout(
        [("a", 0, 0), ("b", 10, 0), ("c", 20, 0), ("d", 10, 10)],
        [
            ("e-ab", "a", "b", 10.0, 3.0, 4.5, ALL_MODES, False, 1.0),
            ("e-bc", "b", "c", 10.0, 3.0, 4.5, ALL_MODES, False, 1.0),
            ("e-ad", "a", "d", 14.1421356, 3.0, 4.5, ALL_MODES, False, 0.5),
            ("e-dc", "d", "c", 14.1421356, 3.0, 4.5, ALL_MODES, False, 0.5),
        ],
    )
    res_detour = rt.route(rt.RoadGraph(detour_layout), (0.0, 0.0), (20.0, 0.0), FORKLIFT)
    assert res_detour.reachable
    assert res_detour.node_path == ["a", "d", "c"]
    assert res_detour.distance_m == 28.2842712
