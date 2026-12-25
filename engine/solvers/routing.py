"""带权有向通道骨架图自动避障寻路引擎（阶段 1）。

算法要点（见 docs/metrics-and-routing-spec.md §4）：
1. 按搬运设备型号过滤可行子图：``transportMode ∈ allowedModes``、
   ``edge.widthM ≥ clearanceWidthM``、``heightLimitM ≥ clearanceHeightM``；
2. 端口接入：将起点/终点端口接入通道骨架图中**最近节点**（欧氏距离，
   距离并列时按节点声明顺序稳定决胜），并校验接入段不穿越阻断障碍；
3. 确定性最短路：先在**反向图**上以终点为源跑 Dijkstra 得到各节点到终点的最短加权代价
   ``dist_to_goal``（加权代价 = 边长 × ``costMultiplier``），再从起点沿最优代价等值线
   逐步选取 **节点 ID 字典序最小** 的后继；等价最短路存在多条时结果唯一且逐位可复现；
4. 必经途经点分段寻路后拼接；
5. 严禁静默穿墙回退：不可达时返回 ``UNREACHABLE`` 与诊断原因枚举。
"""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

from engine.solvers import geometry as geo

TIE_PRECISION = 9

#: 主观关系流（无绑定搬运设备）的默认通行包络：按人工手推周转车走廊通行能力处理
SUBJECTIVE_DEFAULT_CLEARANCE: dict[str, Any] = {
    "transportMode": "manual_cart",
    "clearanceWidthM": 1.0,
    "clearanceHeightM": 1.8,
}


@dataclass(frozen=True)
class Edge:
    edge_id: str
    from_node: str
    to_node: str
    length_m: float
    width_m: float
    height_limit_m: float | None
    allowed_modes: tuple[str, ...]
    one_way: bool
    cost_multiplier: float


@dataclass(frozen=True)
class ClearanceSpec:
    transport_mode: str
    clearance_width_m: float
    clearance_height_m: float


@dataclass
class AccessInfo:
    node_id: str
    distance_m: float
    projection: tuple[float, float]


@dataclass
class RouteResult:
    status: str  # "REACHABLE" | "UNREACHABLE"
    distance_m: float = 0.0
    node_path: list[str] = field(default_factory=list)
    edge_path: list[str] = field(default_factory=list)
    start_access: AccessInfo | None = None
    end_access: AccessInfo | None = None
    reason_code: str | None = None
    detail: str = ""

    @property
    def reachable(self) -> bool:
        return self.status == "REACHABLE"


# ---------------------------------------------------------------------------
# 通道图构建
# ---------------------------------------------------------------------------


def build_edges(layout: dict[str, Any]) -> list[Edge]:
    """把 layout_2d.aisleGraph.edges 解析为 Edge 列表（保持声明顺序）。"""
    edges: list[Edge] = []
    for raw in layout.get("aisleGraph", {}).get("edges", []):
        edges.append(
            Edge(
                edge_id=str(raw["edgeId"]),
                from_node=str(raw["fromNodeId"]),
                to_node=str(raw["toNodeId"]),
                length_m=float(raw["lengthM"]),
                width_m=float(raw["widthM"]),
                height_limit_m=float(raw["heightLimitM"]) if raw.get("heightLimitM") is not None else None,
                allowed_modes=tuple(raw.get("allowedModes", [])),
                one_way=bool(raw.get("oneWay", False)),
                cost_multiplier=float(raw.get("costMultiplier", 1.0)),
            )
        )
    return edges


def build_nodes(layout: dict[str, Any]) -> dict[str, tuple[float, float]]:
    """返回 ``{nodeId: (x, y)}``，字典顺序即声明顺序（用于并列决胜）。"""
    nodes: dict[str, tuple[float, float]] = {}
    for raw in layout.get("aisleGraph", {}).get("nodes", []):
        nodes[str(raw["nodeId"])] = (float(raw["x"]), float(raw["y"]))
    return nodes


def edge_mode_ok(edge: Edge, spec: ClearanceSpec) -> bool:
    return spec.transport_mode in edge.allowed_modes


def edge_size_ok(edge: Edge, spec: ClearanceSpec) -> bool:
    if edge.width_m + 1e-9 < spec.clearance_width_m:
        return False
    if edge.height_limit_m is not None and edge.height_limit_m + 1e-9 < spec.clearance_height_m:
        return False
    return True


def edge_feasible(edge: Edge, spec: ClearanceSpec) -> bool:
    return edge_mode_ok(edge, spec) and edge_size_ok(edge, spec)


class RoadGraph:
    """有向通道图（含原始边与按通行包络过滤后的可行子图）。"""

    def __init__(self, layout: dict[str, Any]):
        self.nodes = build_nodes(layout)
        self.node_order = {node_id: idx for idx, node_id in enumerate(self.nodes)}
        self.edges = build_edges(layout)
        self.edge_by_id = {e.edge_id: e for e in self.edges}
        self.all_directed: list[tuple[str, str, Edge]] = []
        for e in self.edges:
            self.all_directed.append((e.from_node, e.to_node, e))
            if not e.one_way:
                self.all_directed.append((e.to_node, e.from_node, e))

    def feasible_adjacency(self, spec: ClearanceSpec) -> dict[str, list[tuple[str, Edge, float]]]:
        """返回 ``adj[u] = [(v, edge, weight)]``（weight = length × costMultiplier）。"""
        adj: dict[str, list[tuple[str, Edge, float]]] = {n: [] for n in self.nodes}
        for u, v, e in self.all_directed:
            if u not in adj or v not in adj:
                continue
            if edge_feasible(e, spec):
                adj[u].append((v, e, e.length_m * e.cost_multiplier))
        return adj

    def nearest_node(self, point: tuple[float, float]) -> tuple[str | None, float, tuple[float, float]]:
        """离端口最近的通道节点；距离并列时取声明顺序靠前者。"""
        best_id: str | None = None
        best_dist = math.inf
        best_proj: tuple[float, float] = point
        for node_id, (nx, ny) in self.nodes.items():
            d = math.hypot(point[0] - nx, point[1] - ny)
            # 严格小于才替换 → 并列时保留先声明者（稳定决胜）
            if d < best_dist - 1e-12:
                best_dist = d
                best_id = node_id
                best_proj = (nx, ny)
        return best_id, (best_dist if best_id is not None else math.inf), best_proj

    def projection_access(self, point: tuple[float, float]) -> tuple[AccessInfo | None, bool]:
        """把端口正交投影到最近节点（与最近节点等同，保留投影接口供扩展）。

        返回 ``(AccessInfo, 距离是否并列)``。
        """
        node_id, dist, proj = self.nearest_node(point)
        if node_id is None:
            return None, False
        tied = sum(1 for (nx, ny) in self.nodes.values() if abs(math.hypot(point[0] - nx, point[1] - ny) - dist) <= 1e-12) > 1
        return AccessInfo(node_id=node_id, distance_m=dist, projection=proj), tied


# ---------------------------------------------------------------------------
# 最短路：反向 Dijkstra + 节点 ID 序列字典序最小
# ---------------------------------------------------------------------------


def _dijkstra_costs(
    adj: dict[str, list[tuple[str, Edge, float]]],
    start: str,
) -> dict[str, float]:
    """从 start 出发的最短加权代价（堆键 (cost, nodeId) 稳定决胜）。"""
    dist: dict[str, float] = {start: 0.0}
    heap: list[tuple[float, str]] = [(0.0, start)]
    while heap:
        cost, u = heapq.heappop(heap)
        if cost > dist.get(u, math.inf) + 1e-12:
            continue
        for v, _, weight in adj.get(u, []):
            nc = cost + weight
            if nc < dist.get(v, math.inf) - 1e-12:
                dist[v] = nc
                heapq.heappush(heap, (round(nc, TIE_PRECISION), v))
    return dist


def _shortest_path(
    adj: dict[str, list[tuple[str, Edge, float]]],
    nodes: dict[str, tuple[float, float]],
    start: str,
    goal: str,
) -> tuple[float, float, list[str], list[str]] | None:
    """返回 ``(路径加权代价, 路径几何长度, 节点序列, 边序列)``；不可达返回 None。

    实现为「反向最短路 + 节点 ID 序列字典序最小」：
    1. 在反向邻接表上以 ``goal`` 为源跑 Dijkstra，得到每个节点到终点的最短加权代价；
    2. 从 ``start`` 出发，只保留满足 ``g_cur + weight + dist_to_goal[v] == total_cost`` 的后继，
       并在每一步固定选取 **节点 ID 字典序最小** 的后继，保证等价最短路存在多条时结果唯一。
    """
    if start == goal:
        return (0.0, 0.0, [start], [])
    if start not in adj or goal not in adj:
        return None

    # 反向邻接表：用于计算各节点到 goal 的最短代价
    rev: dict[str, list[tuple[str, Edge, float]]] = {n: [] for n in nodes}
    for u, lst in adj.items():
        for v, edge, weight in lst:
            rev[v].append((u, edge, weight))
    dist_to_goal = _dijkstra_costs(rev, goal)
    if start not in dist_to_goal:
        return None
    total_cost = dist_to_goal[start]

    # 沿最优代价等值线，每一步取 nodeId 字典序最小的后继
    node_path: list[str] = [start]
    edge_path: list[str] = []
    length = 0.0
    cur = start
    g_cur = 0.0
    while cur != goal:
        candidates: list[tuple[str, str, float, float]] = []
        for v, edge, weight in adj.get(cur, []):
            dv = dist_to_goal.get(v)
            if dv is None:
                continue
            if abs(g_cur + weight + dv - total_cost) <= 1e-9:
                candidates.append((v, edge.edge_id, edge.length_m, weight))
        if not candidates:  # pragma: no cover - 理论上不可达
            return None
        v, edge_id, edge_len, weight = min(candidates, key=lambda x: x[0])
        g_cur += weight
        length += edge_len
        edge_path.append(edge_id)
        node_path.append(v)
        cur = v
    return (total_cost, length, node_path, edge_path)


# ---------------------------------------------------------------------------
# 接入段障碍校验
# ---------------------------------------------------------------------------


def blocking_obstacles(layout: dict[str, Any]) -> list[tuple[str, list[geo.Point]]]:
    """返回参与阻断寻路的障碍 ``[(obstacleId, 世界坐标多边形)]``。"""
    result: list[tuple[str, list[geo.Point]]] = []
    for obs in layout.get("obstacles", []):
        if obs.get("blocksRouting", False):
            result.append((str(obs.get("obstacleId")), geo.to_points(obs["polygon"])))
    return result


def _access_hits_obstacle(
    point: geo.Point,
    node_point: geo.Point,
    obstacles: Iterable[tuple[str, list[geo.Point]]],
) -> str | None:
    if math.dist(point, node_point) <= geo.EPS:
        return None
    for obs_id, poly in obstacles:
        if geo.segment_intersects_polygon(point, node_point, poly):
            return obs_id
    return None


def _can_reach(adj: dict[str, list[tuple[str, Edge, float]]], start: str, goal: str) -> bool:
    seen = {start}
    stack = [start]
    while stack:
        u = stack.pop()
        if u == goal:
            return True
        for v, _, _ in adj.get(u, []):
            if v not in seen:
                seen.add(v)
                stack.append(v)
    return goal in seen


def _classify_failure(
    graph: RoadGraph,
    spec: ClearanceSpec,
    adj: dict[str, list[tuple[str, Edge, float]]],
    start: str,
    goal: str,
) -> tuple[str, str]:
    """对可行子图中不可达给出诊断原因枚举。"""
    # 1) 节点度不足
    has_out = bool(adj.get(start))
    has_in = any(any(v == goal for v, _, _ in adj[u]) for u in adj)
    if not has_out:
        incident = [e for (u, _, e) in graph.all_directed if u == start]
        return _diagnose_incident(incident, spec, start, "起点接入节点")
    if not has_in:
        incident = [e for (_, v, e) in graph.all_directed if v == goal]
        return _diagnose_incident(incident, spec, goal, "终点接入节点")

    # 2) 放宽约束后可达性诊断
    adj_ignore_mode = _adj_ignoring_mode(graph, spec)
    if _can_reach(adj_ignore_mode, start, goal) and not _can_reach(adj, start, goal):
        return ("MODE_FORBIDDEN", f"起终点间仅有禁止 {spec.transport_mode} 通行的通道边")
    adj_ignore_size = _adj_ignoring_size(graph, spec)
    if _can_reach(adj_ignore_size, start, goal):
        return ("WIDTH_OR_HEIGHT_EXCEEDED", "可行通道均不满足车辆安全净宽或限高要求")
    # 3) 单行死锁：忽略单行可达
    undirected = _adj_undirected(graph, adj)
    if _can_reach(undirected, start, goal):
        return ("ONE_WAY_DEADLOCK", "受单行道方向限制无法从起点到达终点")
    return ("NO_AISLE_ACCESS", "起点与终点之间没有连通的可行通道")


def _diagnose_incident(
    incident: list[Edge], spec: ClearanceSpec, node_id: str, label: str
) -> tuple[str, str]:
    if not incident:
        return ("NO_AISLE_ACCESS", f"{label} {node_id} 没有连接任何通道边（走廊被切断）")
    mode_fail = all(not edge_mode_ok(e, spec) for e in incident)
    if mode_fail:
        return ("MODE_FORBIDDEN", f"{label} {node_id} 周边通道均不允许 {spec.transport_mode} 通行")
    size_fail = all(not edge_size_ok(e, spec) or not edge_mode_ok(e, spec) for e in incident)
    if size_fail:
        return ("WIDTH_OR_HEIGHT_EXCEEDED", f"{label} {node_id} 周边通道净宽或限高不足")
    return ("NO_AISLE_ACCESS", f"{label} {node_id} 周边通道不可用")


def _adj_ignoring_mode(graph: RoadGraph, spec: ClearanceSpec) -> dict[str, list[tuple[str, Edge, float]]]:
    adj: dict[str, list[tuple[str, Edge, float]]] = {n: [] for n in graph.nodes}
    for u, v, e in graph.all_directed:
        if u in adj and v in adj and edge_size_ok(e, spec):
            adj[u].append((v, e, e.length_m * e.cost_multiplier))
    return adj


def _adj_ignoring_size(graph: RoadGraph, spec: ClearanceSpec) -> dict[str, list[tuple[str, Edge, float]]]:
    adj: dict[str, list[tuple[str, Edge, float]]] = {n: [] for n in graph.nodes}
    for u, v, e in graph.all_directed:
        if u in adj and v in adj and edge_mode_ok(e, spec):
            adj[u].append((v, e, e.length_m * e.cost_multiplier))
    return adj


def _adj_undirected(
    graph: RoadGraph, feasible: dict[str, list[tuple[str, Edge, float]]]
) -> dict[str, list[tuple[str, Edge, float]]]:
    adj: dict[str, list[tuple[str, Edge, float]]] = {n: [] for n in graph.nodes}
    feasible_ids = {edge.edge_id for lst in feasible.values() for _, edge, _ in lst}
    for e in graph.edges:
        if e.edge_id not in feasible_ids:
            continue
        for u, v in ((e.from_node, e.to_node), (e.to_node, e.from_node)):
            if u in adj and v in adj:
                adj[u].append((v, e, e.length_m * e.cost_multiplier))
    return adj


# ---------------------------------------------------------------------------
# 对外主入口
# ---------------------------------------------------------------------------


def route(
    graph: RoadGraph,
    source_point: geo.Point,
    target_point: geo.Point,
    spec: ClearanceSpec,
    *,
    mandatory_waypoints: Sequence[str] = (),
    obstacles: Sequence[tuple[str, list[geo.Point]]] = (),
) -> RouteResult:
    """计算端口到端口的实际避障路径。"""
    adj = graph.feasible_adjacency(spec)

    src_access, _ = graph.projection_access(source_point)
    dst_access, _ = graph.projection_access(target_point)
    if src_access is None or dst_access is None:
        return RouteResult("UNREACHABLE", reason_code="NO_AISLE_ACCESS", detail="通道骨架图为空")

    # 接入段穿墙/撞障碍检查
    hit = _access_hits_obstacle(source_point, src_access.projection, obstacles)
    if hit is not None:
        return RouteResult(
            "UNREACHABLE",
            start_access=src_access,
            end_access=dst_access,
            reason_code="BLOCKED_BY_OBSTACLE",
            detail=f"起点端口接入段穿过阻断障碍 {hit}",
        )
    hit = _access_hits_obstacle(target_point, dst_access.projection, obstacles)
    if hit is not None:
        return RouteResult(
            "UNREACHABLE",
            start_access=src_access,
            end_access=dst_access,
            reason_code="BLOCKED_BY_OBSTACLE",
            detail=f"终点端口接入段穿过阻断障碍 {hit}",
        )

    waypoint_list = list(mandatory_waypoints)
    for wp in waypoint_list:
        if wp not in graph.nodes:
            return RouteResult(
                "UNREACHABLE",
                start_access=src_access,
                end_access=dst_access,
                reason_code="NO_AISLE_ACCESS",
                detail=f"必经途经点 {wp} 不在通道骨架上",
            )

    sequence = [src_access.node_id, *waypoint_list, dst_access.node_id]
    total_weight = 0.0
    total_length = 0.0
    node_path: list[str] = []
    edge_path: list[str] = []
    for a, b in zip(sequence, sequence[1:]):
        leg = _shortest_path(adj, graph.nodes, a, b)
        if leg is None:
            reason, detail = _classify_failure(graph, spec, adj, a, b)
            return RouteResult(
                "UNREACHABLE",
                start_access=src_access,
                end_access=dst_access,
                reason_code=reason,
                detail=detail,
            )
        weight, length, leg_nodes, leg_edges = leg
        total_weight += weight
        total_length += length
        node_path.extend(leg_nodes if not node_path else leg_nodes[1:])
        edge_path.extend(leg_edges)

    distance = src_access.distance_m + total_length + dst_access.distance_m
    return RouteResult(
        status="REACHABLE",
        distance_m=distance,
        node_path=node_path,
        edge_path=edge_path,
        start_access=src_access,
        end_access=dst_access,
    )


# ---------------------------------------------------------------------------
# 面向业务用户的三段式不可达说明
# ---------------------------------------------------------------------------


def unreachable_business_explanation(
    *,
    flow_name: str,
    from_name: str,
    to_name: str,
    reason_code: str,
    detail: str,
) -> dict[str, str]:
    handling_by_reason = {
        "BLOCKED_BY_OBSTACLE": "检查墙体、立柱或禁行区是否封死了端口接入段；调整端口朝向或补开门洞连接点后重新自动寻路。",
        "NO_AISLE_ACCESS": "在平面图中为起点或终点补齐接入走廊连接边（例如补上发货口连接通道），再重新计算。",
        "WIDTH_OR_HEIGHT_EXCEEDED": "核对通道实测净宽与限高，或更换更窄的搬运设备；确需通行时拓宽走廊后重算。",
        "ONE_WAY_DEADLOCK": "检查单行道设置是否造成往返死锁，必要时将该走廊改为双向或另设回程通道。",
        "MODE_FORBIDDEN": "该走廊不允许此搬运方式通行；请调整通行权限或为当前设备另选合法走廊。",
    }
    return {
        "trigger": f"搬运流线“{flow_name}”（{from_name} → {to_name}）在可行通道中找不到可通行路径：{detail}。",
        "systemAction": "系统拒绝静默穿墙画直线回退，将该流线标记为“路径不可达（UNREACHABLE）”并高亮提示，且不计入实际搬运距离与搬运工时统计。",
        "shopfloorHandling": handling_by_reason.get(reason_code, handling_by_reason["NO_AISLE_ACCESS"]),
    }
