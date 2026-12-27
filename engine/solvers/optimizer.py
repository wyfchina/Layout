"""显式自动布局寻优引擎（阶段 3A）。

在 ``views/solver_opt.json`` 划定的可移动工位与候选槽位内搜索搬运更短、冲突更少且
合法合规的排布候选，并保证**每一套候选返回前都经阶段 1 权威评估复核**：

- ``qap_cp_sat`` / ``qap_mip``：共用离散槽位指派线性模型（OR-Tools CP-SAT 求解），
  决策变量 ``x[i,s,r] ∈ {0,1}``，两可移动端点之间的二次搬运项用 AND 辅助变量线性化，
  混行/逆流交叉冲突用「按边存在性」辅助布尔量线性化；
- ``simulated_annealing`` / ``tabu_search``：固定 ``seed=42`` 的确定性邻域元启发式
  （槽位交换、空槽迁入、朝向切换），硬约束违约施加大惩罚系数。

**权威复核不变量**：求解器内部的距离矩阵与线性化目标只作搜索引导；每个候选在返回前
都会重新构造内存版 ``layout_2d`` 并调用 :func:`engine.solvers.evaluator.evaluate_scenario`
执行全量评估，附带通过 Schema 校验的正式 ``receipt``、``edgeLoads``、``crossingConflicts``
与相对基线差值。

候选布局只改 ``placements`` 的位置与朝向，**完整继承起点情景的通道图、障碍与
``flowOverrides``（含必经途经点）**，不做任何静默语义变更。
"""

from __future__ import annotations

import copy
import json
import math
import random
import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Sequence

from engine.contracts import compute_input_hashes, sha256_bytes
from engine.parsers.case_loader import CasePackage, ScenarioPackage
from engine.solvers import geometry as geo
from engine.solvers import metrics as mx
from engine.solvers import routing as rt
from engine.solvers.evaluator import ENGINE_VERSION, EvaluationResult, evaluate_scenario

AREA_EPS = 1e-6
DIST_EPS = 1e-9

#: CP-SAT 目标整数化系数（线性模型系数统一乘以该倍率后取整）
OBJECTIVE_SCALE = 1000
#: 搬迁预算整数化系数（金额保留 2 位小数，CP-SAT 只接受整数系数）
BUDGET_SCALE = 100
#: 元启发式中的硬约束违约惩罚（确保可行解严格优于违约解）
HARD_PENALTY = 1.0e9
#: 元启发式默认迭代步上限
DEFAULT_MAX_ITERATIONS = 300
#: 禁忌表长度
TABU_TENURE = 7

OptionKey = tuple[str, str, float]


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PlacementOption:
    """单个可移动工位放入某个候选槽位、采用某个朝向的静态可行放置。"""

    role_id: str
    slot_id: str
    rotation_deg: float
    pos_x: float
    pos_y: float
    placement: dict[str, Any]
    polygon: list[geo.Point]
    is_relocated: bool

    @property
    def key(self) -> OptionKey:
        return (self.role_id, self.slot_id, self.rotation_deg)

    def to_dict(self) -> dict[str, Any]:
        return {
            "roleId": self.role_id,
            "slotId": self.slot_id,
            "rotationDeg": self.rotation_deg,
            "posX": self.pos_x,
            "posY": self.pos_y,
            "isRelocated": self.is_relocated,
        }


@dataclass(frozen=True)
class FlowLeg:
    """某条流线在给定指派下的实际路径结果。"""

    reachable: bool
    distance_m: float
    edge_path: tuple[str, ...]
    node_path: tuple[str, ...]


@dataclass
class FlowRouting:
    """单条流线的寻路参数与「指派 → 路径」预计算结果。"""

    index: int
    flow: mx.ComputedFlow
    spec: rt.ClearanceSpec
    equipment: dict[str, Any] | None
    waypoints: list[str]
    intensity: float
    constant: FlowLeg | None = None
    by_from: dict[OptionKey, FlowLeg] | None = None
    by_to: dict[OptionKey, FlowLeg] | None = None
    by_pair: dict[tuple[OptionKey, OptionKey], FlowLeg] | None = None
    always_unreachable: bool = False

    def leg(self, assignment: dict[str, PlacementOption]) -> FlowLeg:
        if self.constant is not None:
            return self.constant
        from_opt = assignment.get(self.flow.from_role_id)
        to_opt = assignment.get(self.flow.to_role_id)
        if self.by_pair is not None:
            if from_opt is None or to_opt is None:  # pragma: no cover - 防御性
                return _UNREACHABLE_LEG
            return self.by_pair.get((from_opt.key, to_opt.key), _UNREACHABLE_LEG)
        if self.by_from is not None:
            if from_opt is None:  # pragma: no cover - 防御性
                return _UNREACHABLE_LEG
            return self.by_from.get(from_opt.key, _UNREACHABLE_LEG)
        if self.by_to is not None:
            if to_opt is None:  # pragma: no cover - 防御性
                return _UNREACHABLE_LEG
            return self.by_to.get(to_opt.key, _UNREACHABLE_LEG)
        return _UNREACHABLE_LEG  # pragma: no cover - 防御性


_UNREACHABLE_LEG = FlowLeg(reachable=False, distance_m=0.0, edge_path=(), node_path=())


@dataclass
class _PseudoFlow:
    """供 :func:`engine.solvers.metrics.compute_crossings` 复用的轻量流线视图。"""

    flow_id: str
    flow_type: str
    intensity: float
    reachable: bool
    transport_mode: str
    edge_path: Sequence[str]
    node_path: Sequence[str]
    from_role_id: str
    to_role_id: str


@dataclass
class OptimizationCandidate:
    """一套经阶段 1 权威复核的候选排布。"""

    rank: int
    assignment: dict[str, PlacementOption]
    layout: dict[str, Any]
    evaluation: EvaluationResult
    crossing: dict[str, Any]
    objective: dict[str, Any]
    delta_vs_baseline: dict[str, Any]
    proxy_score: float | None = None

    def to_dict(self) -> dict[str, Any]:
        receipt = self.evaluation.receipt
        return {
            "rank": self.rank,
            "assignment": [self.assignment[rid].to_dict() for rid in sorted(self.assignment)],
            "layout": self.layout,
            "receipt": receipt,
            "inputHashes": self.evaluation.input_hashes,
            "metrics": receipt["metrics"],
            "edgeLoads": [e.to_dict() for e in self.evaluation.edge_loads],
            "heatmapSummary": [s.to_dict() for s in self.evaluation.heatmap_summary],
            "crossingConflicts": self.crossing["crossingConflicts"],
            "crossingSummary": self.crossing["summary"],
            "objective": self.objective,
            "deltaVsBaseline": self.delta_vs_baseline,
            "kpiCounts": _kpi_counts(self.evaluation),
            "warnings": list(self.evaluation.warnings),
        }


@dataclass
class OptimizationResult:
    """一次寻优任务的完整结果（可直接序列化入库）。"""

    case_id: str
    scenario_id: str
    solver_method: str
    time_limit_sec: int
    top_n: int
    status: str  # completed | infeasible | cancelled
    elapsed_sec: float
    candidates: list[OptimizationCandidate] = field(default_factory=list)
    baseline: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    solver_stats: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "caseId": self.case_id,
            "scenarioId": self.scenario_id,
            "solverMethod": self.solver_method,
            "timeLimitSec": self.time_limit_sec,
            "topN": self.top_n,
            "status": self.status,
            "elapsedSec": round(self.elapsed_sec, 6),
            "baseline": self.baseline,
            "candidates": [c.to_dict() for c in self.candidates],
            "warnings": list(self.warnings),
            "solverStats": dict(self.solver_stats),
        }


# ---------------------------------------------------------------------------
# 指派模型（CP-SAT 与元启发式共用）
# ---------------------------------------------------------------------------


def _resolve_port_point(
    placement: dict[str, Any],
    polygon: list[geo.Point],
    port_id: str | None,
    *,
    prefer: str,
) -> geo.Point:
    """端口世界坐标（与 ``evaluator._resolve_port_point`` 口径一致）。"""
    ports = placement.get("ioPorts", []) or []
    if port_id:
        for port in ports:
            if port.get("portId") == port_id:
                return geo.placement_port_world(placement, port)
    preferred = ("out", "bidirectional") if prefer == "out" else ("in", "bidirectional")
    for port in ports:
        if port.get("portType") in preferred:
            return geo.placement_port_world(placement, port)
    if ports:
        return geo.placement_port_world(placement, ports[0])
    return geo.polygon_centroid(polygon)


def layout_hash_bytes(layout: dict[str, Any]) -> bytes:
    """候选布局的序列化字节（与 ``web.api.deps.dump_json_bytes`` 完全一致）。"""
    return json.dumps(layout, ensure_ascii=False, indent=2).encode("utf-8")


def _optional_non_negative(value: float | None, name: str) -> float | None:
    """可选非负数值入参校验：``None`` 原样返回（表示未启用），负数一律拒绝。"""
    if value is None:
        return None
    number = float(value)
    if number < 0:
        raise ValueError(f"{name} 不能为负数，收到：{value!r}")
    return number


class AssignmentModel:
    """把「可移动工位 × 候选槽位 × 允许朝向」离散化为可求解的指派模型。"""

    def __init__(
        self,
        case: CasePackage,
        scenario: ScenarioPackage,
        solver_opt: dict[str, Any],
        *,
        subjective_mode: str | None = None,
        max_relocation_budget: float | None = None,
        max_relocated_count: int | None = None,
        relocation_cost_by_role: dict[str, float] | None = None,
    ):
        self.case = case
        self.scenario = scenario
        self.solver_opt = solver_opt
        self.anchors = case.anchors
        self.case_meta = case.case_meta
        self.layout = scenario.layout
        self.graph = rt.RoadGraph(self.layout)
        self.blocking = rt.blocking_obstacles(self.layout)

        self.weights = {k: float(v) for k, v in dict(solver_opt["objectiveWeights"]).items()}
        self.rotations = [float(r) for r in solver_opt["allowedRotationsDeg"]]
        self.slots = {str(s["slotId"]): s for s in solver_opt["candidateSlots"]}
        self.slot_order = [str(s["slotId"]) for s in solver_opt["candidateSlots"]]
        self.movable_order = [str(m["targetRef"]["id"]) for m in solver_opt["movableRoles"]]
        self.movable_penalties = {
            str(m["targetRef"]["id"]): float(m.get("relocationPenalty", 0.0) or 0.0)
            for m in solver_opt["movableRoles"]
        }

        # 阶段 5B-1：可选搬迁预算 / 搬迁数量上限 / 按工位搬迁费（全部以 None 门控，未传参时行为逐位不变）
        self.max_relocation_budget = _optional_non_negative(max_relocation_budget, "max_relocation_budget")
        self.max_relocated_count = (
            None
            if max_relocated_count is None
            else int(_optional_non_negative(max_relocated_count, "max_relocated_count"))
        )
        cost_overrides = {
            str(role_id): float(value)
            for role_id, value in dict(relocation_cost_by_role or {}).items()
        }
        for role_id, value in cost_overrides.items():
            if value < 0:
                raise ValueError(f"relocation_cost_by_role[{role_id}] 不能为负数，收到：{value!r}")
        self.relocation_costs: dict[str, float] = {
            role_id: cost_overrides.get(role_id, float(self.movable_penalties.get(role_id, 0.0)))
            for role_id in self.movable_order
        }

        self.roles = {str(r["id"]): r for r in self.anchors.get("manufacturingRoles", [])}
        self.placements = {str(p["targetRef"]["id"]): p for p in self.layout.get("placements", [])}
        self.floor = geo.to_points(self.layout["floorBoundary"])
        self.obstacles = [geo.to_points(o["polygon"]) for o in self.layout.get("obstacles", [])]
        self.hard_rules = [
            rule
            for rule in self.anchors.get("spatialConstraintRules", [])
            if str(rule.get("severity")) == "hard_gate"
        ]
        self.warnings: list[str] = []

        for role_id in self.movable_order:
            if role_id not in self.placements:
                raise ValueError(f"可移动工位 {role_id} 未在起点情景的平面图中放置。")
            if role_id not in self.roles:
                raise ValueError(f"可移动工位 {role_id} 未在主锚点中登记。")

        self.options: dict[str, list[PlacementOption]] = self._build_options()
        self.conflicts: set[frozenset[OptionKey]] = self._build_conflicts()
        self.routings: list[FlowRouting] = self._build_routings(subjective_mode)

    # -- 静态可行性与两两冲突 ---------------------------------------------

    def _option_placement(self, role_id: str, slot_id: str, rotation: float) -> dict[str, Any]:
        placement = copy.deepcopy(self.placements[role_id])
        slot = self.slots[slot_id]
        placement["posX"] = float(slot["x"])
        placement["posY"] = float(slot["y"])
        placement["rotationDeg"] = float(rotation)
        return placement

    def _static_reject_reason(self, role_id: str, slot_id: str, rotation: float) -> str | None:
        slot = self.slots[slot_id]
        placement = self._option_placement(role_id, slot_id, rotation)
        polygon = geo.placement_world_polygon(placement)

        x0, y0, x1, y1 = geo.bounding_box(polygon)
        if (x1 - x0) > float(slot["maxWidthM"]) + DIST_EPS:
            return "旋转后外包框宽度超出槽位 maxWidthM"
        if (y1 - y0) > float(slot["maxLengthM"]) + DIST_EPS:
            return "旋转后外包框长度超出槽位 maxLengthM"

        allowed = slot.get("allowedCapabilities")
        if allowed:
            tags = {str(t) for t in self.roles[role_id].get("capabilityTags", [])}
            if not tags & {str(a) for a in allowed}:
                return "工位能力标签与槽位 allowedCapabilities 无交集"

        if not geo.polygon_inside(polygon, self.floor):
            return "外轮廓越出厂房边界"
        for obstacle in self.obstacles:
            if geo.polygon_intersection_area(polygon, obstacle) > AREA_EPS:
                return "与障碍物碰撞"
        for other_id, other in self.placements.items():
            if other_id == role_id or other_id in self.movable_penalties:
                continue
            if geo.polygon_intersection_area(polygon, geo.placement_world_polygon(other)) > AREA_EPS:
                return f"与固定工位 {other_id} 外轮廓重叠"
        for rule in self.hard_rules:
            pair = {str(rule["roleARef"]["id"]), str(rule["roleBRef"]["id"])}
            if role_id not in pair:
                continue
            other_id = next(rid for rid in pair if rid != role_id)
            if other_id in self.movable_penalties or other_id not in self.placements:
                continue
            if self._rule_violated(rule, polygon, geo.placement_world_polygon(self.placements[other_id])):
                return f"违反 hard_gate 净距规则 {rule['id']}（对固定工位 {other_id}）"
        return None

    @staticmethod
    def _rule_violated(rule: dict[str, Any], poly_a: list[geo.Point], poly_b: list[geo.Point]) -> bool:
        basis = rule.get("distanceBasis", "edge_to_edge")
        distance = (
            geo.polygon_edge_distance(poly_a, poly_b)
            if basis == "edge_to_edge"
            else geo.polygon_center_distance(poly_a, poly_b)
        )
        if distance + DIST_EPS < float(rule.get("minDistanceM", 0.0)):
            return True
        max_distance = rule.get("maxDistanceM")
        if max_distance is not None and distance - DIST_EPS > float(max_distance):
            return True
        return False

    def _build_options(self) -> dict[str, list[PlacementOption]]:
        options: dict[str, list[PlacementOption]] = {}
        for role_id in self.movable_order:
            base = self.placements[role_id]
            role_options: list[PlacementOption] = []
            for slot_id in self.slot_order:
                for rotation in self.rotations:
                    reason = self._static_reject_reason(role_id, slot_id, rotation)
                    if reason is not None:
                        self.warnings.append(
                            f"静态排除：{role_id} → {slot_id} @ {rotation:.0f}°（{reason}）。"
                        )
                        continue
                    placement = self._option_placement(role_id, slot_id, rotation)
                    is_relocated = not (
                        abs(float(base["posX"]) - float(placement["posX"])) <= DIST_EPS
                        and abs(float(base["posY"]) - float(placement["posY"])) <= DIST_EPS
                        and abs(float(base.get("rotationDeg", 0.0)) - float(placement["rotationDeg"])) <= DIST_EPS
                    )
                    role_options.append(
                        PlacementOption(
                            role_id=role_id,
                            slot_id=slot_id,
                            rotation_deg=float(rotation),
                            pos_x=float(placement["posX"]),
                            pos_y=float(placement["posY"]),
                            placement=placement,
                            polygon=geo.placement_world_polygon(placement),
                            is_relocated=is_relocated,
                        )
                    )
            if not role_options:
                raise ValueError(f"可移动工位 {role_id} 在全部候选槽位与朝向下均不可行。")
            options[role_id] = role_options
        return options

    def _build_conflicts(self) -> set[frozenset[OptionKey]]:
        conflicts: set[frozenset[OptionKey]] = set()
        for i, role_a in enumerate(self.movable_order):
            for role_b in self.movable_order[i + 1 :]:
                for opt_a in self.options[role_a]:
                    for opt_b in self.options[role_b]:
                        if opt_a.slot_id == opt_b.slot_id:
                            continue  # 同槽位由「每槽位至多 1 工位」约束处理
                        if geo.polygon_intersection_area(opt_a.polygon, opt_b.polygon) > AREA_EPS:
                            conflicts.add(frozenset({opt_a.key, opt_b.key}))
                            continue
                        for rule in self.hard_rules:
                            pair = {str(rule["roleARef"]["id"]), str(rule["roleBRef"]["id"])}
                            if pair != {role_a, role_b}:
                                continue
                            if self._rule_violated(rule, opt_a.polygon, opt_b.polygon):
                                conflicts.add(frozenset({opt_a.key, opt_b.key}))
                                break
        return conflicts

    # -- 流线寻路预计算 ---------------------------------------------------

    def _flow_waypoints(self, flow: mx.ComputedFlow) -> list[str]:
        overrides: dict[tuple[str, str, str], dict[str, Any]] = {}
        for override in self.layout.get("flowOverrides", []) or []:
            ref = override["targetRef"]
            overrides[(str(ref["kind"]), str(ref["id"]), str(ref["revision"]))] = override
        rep = flow.representative
        override = overrides.get((str(rep["kind"]), str(rep["id"]), str(rep["revision"])))
        waypoints: list[str] = []
        if override is not None:
            waypoints.extend(str(w) for w in override.get("mandatoryWaypoints", []))
            for edge_id in override.get("lockedEdgeIds", []) or []:
                edge = self.graph.edge_by_id.get(str(edge_id))
                if edge is not None:
                    waypoints.extend([edge.from_node, edge.to_node])
        return waypoints

    def _build_routings(self, subjective_mode: str | None) -> list[FlowRouting]:
        equipments = {str(e["id"]): e for e in self.anchors.get("handlingEquipmentProfiles", [])}
        computed_flows, _aggregates, warnings = mx.compute_flow_states(
            self.anchors, self.case_meta, subjective_mode=subjective_mode
        )
        self.warnings.extend(warnings)

        cache: dict[tuple[Any, ...], FlowLeg] = {}
        routings: list[FlowRouting] = []

        def route_leg(
            src_placement: dict[str, Any],
            dst_placement: dict[str, Any],
            flow: mx.ComputedFlow,
            spec: rt.ClearanceSpec,
            waypoints: list[str],
        ) -> FlowLeg:
            src_point = _resolve_port_point(
                src_placement, geo.placement_world_polygon(src_placement), flow.from_port_id, prefer="out"
            )
            dst_point = _resolve_port_point(
                dst_placement, geo.placement_world_polygon(dst_placement), flow.to_port_id, prefer="in"
            )
            cache_key = (src_point, dst_point, spec, tuple(waypoints))
            cached = cache.get(cache_key)
            if cached is not None:
                return cached
            result = rt.route(
                self.graph, src_point, dst_point, spec, mandatory_waypoints=waypoints, obstacles=self.blocking
            )
            leg = FlowLeg(
                reachable=result.reachable,
                distance_m=float(result.distance_m) if result.reachable else 0.0,
                edge_path=tuple(result.edge_path),
                node_path=tuple(result.node_path),
            )
            cache[cache_key] = leg
            return leg

        for index, flow in enumerate(computed_flows):
            equipment = equipments.get(flow.equipment_profile_id or "")
            if equipment is not None:
                spec = rt.ClearanceSpec(
                    str(equipment["transportMode"]),
                    float(equipment["clearanceWidthM"]),
                    float(equipment["clearanceHeightM"]),
                )
            else:
                spec = rt.ClearanceSpec(
                    rt.SUBJECTIVE_DEFAULT_CLEARANCE["transportMode"],
                    rt.SUBJECTIVE_DEFAULT_CLEARANCE["clearanceWidthM"],
                    rt.SUBJECTIVE_DEFAULT_CLEARANCE["clearanceHeightM"],
                )
            waypoints = self._flow_waypoints(flow)
            routing = FlowRouting(
                index=index,
                flow=flow,
                spec=spec,
                equipment=equipment,
                waypoints=waypoints,
                intensity=float(flow.intensity),
            )

            from_movable = flow.from_role_id in self.movable_penalties
            to_movable = flow.to_role_id in self.movable_penalties
            base_src = self.placements.get(flow.from_role_id)
            base_dst = self.placements.get(flow.to_role_id)

            if base_src is None or base_dst is None:
                routing.constant = _UNREACHABLE_LEG
                routing.always_unreachable = True
                routings.append(routing)
                continue

            if from_movable and to_movable:
                pairs: dict[tuple[OptionKey, OptionKey], FlowLeg] = {}
                for opt_from in self.options[flow.from_role_id]:
                    for opt_to in self.options[flow.to_role_id]:
                        pairs[(opt_from.key, opt_to.key)] = route_leg(
                            opt_from.placement, opt_to.placement, flow, spec, waypoints
                        )
                routing.by_pair = pairs
                routing.always_unreachable = not any(leg.reachable for leg in pairs.values())
            elif from_movable:
                legs = {
                    opt.key: route_leg(opt.placement, base_dst, flow, spec, waypoints)
                    for opt in self.options[flow.from_role_id]
                }
                routing.by_from = legs
                routing.always_unreachable = not any(leg.reachable for leg in legs.values())
            elif to_movable:
                legs = {
                    opt.key: route_leg(base_src, opt.placement, flow, spec, waypoints)
                    for opt in self.options[flow.to_role_id]
                }
                routing.by_to = legs
                routing.always_unreachable = not any(leg.reachable for leg in legs.values())
            else:
                routing.constant = route_leg(base_src, base_dst, flow, spec, waypoints)
            routings.append(routing)
        return routings

    # -- 代理目标（与权威目标逐项同口径） ---------------------------------

    def proxy_objective(self, assignment: dict[str, PlacementOption]) -> dict[str, Any]:
        """按与权威回执完全一致的口径计算加权目标（仅用于搜索引导与排序）。"""
        tvd_actual = 0.0
        handling_hours = 0.0
        unreachable = 0
        flows: list[_PseudoFlow] = []
        for routing in self.routings:
            leg = routing.leg(assignment)
            if not leg.reachable:
                unreachable += 1
                continue
            tvd_actual += routing.intensity * leg.distance_m
            if routing.equipment is not None:
                handling_hours += (
                    routing.intensity * mx.trip_time_seconds(leg.distance_m, routing.equipment) / 3600.0
                )
            flows.append(
                _PseudoFlow(
                    flow_id=routing.flow.flow_id,
                    flow_type=routing.flow.flow_type,
                    intensity=routing.intensity,
                    reachable=True,
                    transport_mode=routing.spec.transport_mode,
                    edge_path=list(leg.edge_path),
                    node_path=list(leg.node_path),
                    from_role_id=routing.flow.from_role_id,
                    to_role_id=routing.flow.to_role_id,
                )
            )
        crossings = (
            int(mx.compute_crossings(flows, self.graph.edges)["summary"]["totalConflicts"]) if flows else 0
        )
        relocation = sum(
            self.movable_penalties[role_id]
            for role_id, option in assignment.items()
            if option.is_relocated
        )
        score = (
            self.weights["tvdActual"] * tvd_actual
            + self.weights["handlingHours"] * handling_hours
            + self.weights["crossings"] * crossings
            + self.weights["relocationPenalty"] * relocation
        )
        return {
            "score": score,
            "tvdActual": tvd_actual,
            "handlingHours": handling_hours,
            "crossings": crossings,
            "relocationPenalty": relocation,
            "unreachableFlows": unreachable,
        }

    def hard_violations(self, assignment: dict[str, PlacementOption]) -> int:
        """槽位冲突、两两冲突与新增不可达流线的总数（0 表示可行）。"""
        problems = 0
        slot_ids = [option.slot_id for option in assignment.values()]
        if len(set(slot_ids)) != len(slot_ids):
            problems += 1
        keys = [option.key for option in assignment.values()]
        for i, key_a in enumerate(keys):
            for key_b in keys[i + 1 :]:
                if frozenset({key_a, key_b}) in self.conflicts:
                    problems += 1
        for routing in self.routings:
            if routing.always_unreachable:
                continue
            if not routing.leg(assignment).reachable:
                problems += 1
        return problems

    def relocation_investment(self, assignment: dict[str, PlacementOption]) -> float:
        """按工位搬迁费口径统计该指派的搬迁投入（未启用预算时同样可用，仅用于报表）。"""
        return float(
            sum(
                self.relocation_costs[role_id]
                for role_id, option in assignment.items()
                if option.is_relocated
            )
        )

    def budget_excess(self, assignment: dict[str, PlacementOption]) -> float:
        """超出搬迁预算 / 搬迁数量上限的超出量（0 表示满足；未启用上限时恒为 0）。"""
        if self.max_relocation_budget is None and self.max_relocated_count is None:
            return 0.0
        cost = self.relocation_investment(assignment)
        count = sum(1 for option in assignment.values() if option.is_relocated)
        excess = 0.0
        if self.max_relocation_budget is not None and cost - self.max_relocation_budget > 1e-6:
            excess += cost - self.max_relocation_budget
        if self.max_relocated_count is not None and count > self.max_relocated_count:
            excess += float(count - self.max_relocated_count)
        return excess

    def candidate_layout(self, assignment: dict[str, PlacementOption]) -> dict[str, Any]:
        layout = copy.deepcopy(self.layout)
        for placement in layout.get("placements", []):
            option = assignment.get(str(placement["targetRef"]["id"]))
            if option is not None:
                placement["posX"] = option.pos_x
                placement["posY"] = option.pos_y
                placement["rotationDeg"] = option.rotation_deg
        return layout


# ---------------------------------------------------------------------------
# CP-SAT 求解（qap_cp_sat / qap_mip 共用同一线性模型）
# ---------------------------------------------------------------------------


def _edge_direction(
    edge_endpoints: dict[str, tuple[str, str]],
    edge_id: str,
    node_path: Sequence[str],
    index: int,
) -> bool:
    """判断第 ``index`` 段是否按边的声明方向（from→to）通行。"""
    from_node, to_node = edge_endpoints.get(edge_id, ("", ""))
    if not from_node or not to_node or len(node_path) != index + 2:
        return True
    return (node_path[index], node_path[index + 1]) != (to_node, from_node)


def _solve_cp_sat(
    model: AssignmentModel,
    *,
    top_n: int,
    time_limit_sec: float,
    cancel_event: threading.Event | None,
) -> tuple[list[dict[str, PlacementOption]], dict[str, Any]]:
    from ortools.sat.python import cp_model

    edge_endpoints = {e.edge_id: (e.from_node, e.to_node) for e in model.graph.edges}
    edge_order = [e.edge_id for e in model.graph.edges]

    cp = cp_model.CpModel()
    x: dict[OptionKey, Any] = {}
    for role_id in model.movable_order:
        for option in model.options[role_id]:
            x[option.key] = cp.NewBoolVar(f"x[{role_id}|{option.slot_id}|{option.rotation_deg:.0f}]")

    # 每可移动工位恰好 1 槽位 1 朝向
    for role_id in model.movable_order:
        cp.Add(sum(x[option.key] for option in model.options[role_id]) == 1)
    # 每槽位至多 1 工位
    for slot_id in model.slot_order:
        keys = [option.key for role_id in model.movable_order for option in model.options[role_id] if option.slot_id == slot_id]
        if len(keys) > 1:
            cp.Add(sum(x[key] for key in keys) <= 1)
    # 两两几何 / hard_gate 净距冲突
    for pair in sorted(model.conflicts, key=lambda item: sorted(item)):
        key_a, key_b = sorted(pair)
        cp.Add(x[key_a] + x[key_b] <= 1)

    # 阶段 5B-1：可选搬迁预算上限与最多搬迁数上限（未传参时整段跳过，行为逐位不变）
    relocated_options = [
        option
        for role_id in model.movable_order
        for option in model.options[role_id]
        if option.is_relocated
    ]
    if model.max_relocation_budget is not None and relocated_options:
        budget_limit = int(math.floor(model.max_relocation_budget * BUDGET_SCALE + 1e-6))
        cp.Add(
            sum(
                int(round(model.relocation_costs[option.role_id] * BUDGET_SCALE)) * x[option.key]
                for option in relocated_options
            )
            <= budget_limit
        )
    if model.max_relocated_count is not None and relocated_options:
        cp.Add(sum(x[option.key] for option in relocated_options) <= model.max_relocated_count)

    # 两可移动端点流线的 AND 辅助变量（线性化二次搬运项）
    y: dict[tuple[OptionKey, OptionKey], Any] = {}

    def y_var(key_a: OptionKey, key_b: OptionKey) -> Any:
        canonical = (key_a, key_b) if key_a[0] <= key_b[0] else (key_b, key_a)
        var = y.get(canonical)
        if var is None:
            var = cp.NewBoolVar(f"y[{canonical[0][0]}|{canonical[0][1]}|{canonical[0][2]:.0f}→{canonical[1][0]}|{canonical[1][1]}|{canonical[1][2]:.0f}]")
            y[canonical] = var
            cp.Add(var <= x[canonical[0]])
            cp.Add(var <= x[canonical[1]])
            cp.Add(var >= x[canonical[0]] + x[canonical[1]] - 1)
        return var

    objective: dict[Any, float] = defaultdict(float)
    constant = 0.0

    # 每条流线、每条边的「使用性」线性表达式：(常数项, {变量: 系数})
    presence: dict[tuple[int, str], tuple[float, dict[Any, float]]] = {}
    forward: dict[tuple[int, str], tuple[float, dict[Any, float]]] = {}
    reverse: dict[tuple[int, str], tuple[float, dict[Any, float]]] = {}

    def _add(bucket: dict[tuple[int, str], tuple[float, dict[Any, float]]], key: tuple[int, str], var: Any | None) -> None:
        const, coefs = bucket.get(key, (0.0, {}))
        if var is None:
            const = 1.0
        elif var not in coefs:
            # 同一流线重复经过同一条边时只计一次「使用性」，保证表达式取值落在 {0,1}
            coefs[var] = 1.0
        bucket[key] = (const, coefs)

    def _register_leg(index: int, leg: FlowLeg, var: Any | None) -> None:
        for position, edge_id in enumerate(leg.edge_path):
            _add(presence, (index, edge_id), var)
            is_forward = _edge_direction(edge_endpoints, edge_id, leg.node_path, position)
            _add(forward if is_forward else reverse, (index, edge_id), var)

    for routing in model.routings:
        if routing.always_unreachable:
            # 任何指派下都不可达（端点未放置或通道图不连通）：既不计入目标，也不产生禁止约束
            continue
        index = routing.index
        if routing.constant is not None:
            leg = routing.constant
            if leg.reachable:
                constant += model.weights["tvdActual"] * routing.intensity * leg.distance_m
                if routing.equipment is not None:
                    constant += (
                        model.weights["handlingHours"]
                        * routing.intensity
                        * mx.trip_time_seconds(leg.distance_m, routing.equipment)
                        / 3600.0
                    )
                _register_leg(index, leg, None)
        elif routing.by_pair is not None:
            for (key_from, key_to), leg in routing.by_pair.items():
                if not leg.reachable:
                    cp.Add(x[key_from] + x[key_to] <= 1)
                    continue
                var = y_var(key_from, key_to)
                objective[var] += model.weights["tvdActual"] * routing.intensity * leg.distance_m
                if routing.equipment is not None:
                    objective[var] += (
                        model.weights["handlingHours"]
                        * routing.intensity
                        * mx.trip_time_seconds(leg.distance_m, routing.equipment)
                        / 3600.0
                    )
                _register_leg(index, leg, var)
        else:
            legs = routing.by_from if routing.by_from is not None else routing.by_to
            assert legs is not None
            for key, leg in legs.items():
                if not leg.reachable:
                    cp.Add(x[key] == 0)
                    continue
                objective[x[key]] += model.weights["tvdActual"] * routing.intensity * leg.distance_m
                if routing.equipment is not None:
                    objective[x[key]] += (
                        model.weights["handlingHours"]
                        * routing.intensity
                        * mx.trip_time_seconds(leg.distance_m, routing.equipment)
                        / 3600.0
                    )
                _register_leg(index, leg, x[key])

    # 搬迁惩罚：离开原位（位置或朝向变化）才计费
    for role_id in model.movable_order:
        penalty = model.movable_penalties[role_id]
        if penalty <= 0:
            continue
        for option in model.options[role_id]:
            if option.is_relocated:
                objective[x[option.key]] += model.weights["relocationPenalty"] * penalty

    # 混行与逆流交叉冲突：按边存在性线性化
    def _expr(const: float, coefs: dict[Any, float]) -> Any:
        """构造整数系数的线性表达式（CP-SAT 只接受整数系数）。"""
        int_const = int(round(const))
        if not coefs:
            return int_const
        expr = cp_model.LinearExpr.WeightedSum(list(coefs), [int(round(c)) for c in coefs.values()])
        return expr + int_const if int_const else expr

    def _non_empty(const: float, coefs: dict[Any, float]) -> bool:
        return bool(coefs) or const > 0

    for edge_id in edge_order:
        for conflict_kind in ("mixed", "counter"):
            if conflict_kind == "mixed":
                class_buckets = (
                    [routing.index for routing in model.routings if routing.spec.transport_mode in mx.HEAVY_TRANSPORT_MODES],
                    [routing.index for routing in model.routings if routing.spec.transport_mode in mx.LIGHT_TRANSPORT_MODES],
                )
                buckets = (presence, presence)
            else:
                class_buckets = (
                    [routing.index for routing in model.routings],
                    [routing.index for routing in model.routings],
                )
                buckets = (forward, reverse)
            flags: list[Any] = []
            usable = True
            for flow_indices, bucket in zip(class_buckets, buckets):
                exprs = [bucket.get((index, edge_id), (0.0, {})) for index in flow_indices]
                if not any(_non_empty(const, coefs) for const, coefs in exprs):
                    usable = False
                    break
                flag = cp.NewBoolVar(f"{conflict_kind}[{edge_id}|{len(flags)}]")
                for const, coefs in exprs:
                    if _non_empty(const, coefs):
                        cp.Add(flag >= _expr(const, coefs))
                cp.Add(flag <= sum(_expr(const, coefs) for const, coefs in exprs))
                flags.append(flag)
            if not usable or len(flags) != 2:
                continue
            conflict = cp.NewBoolVar(f"{conflict_kind}-conflict[{edge_id}]")
            cp.Add(conflict <= flags[0])
            cp.Add(conflict <= flags[1])
            cp.Add(conflict >= flags[0] + flags[1] - 1)
            objective[conflict] += model.weights["crossings"]

    cp.Minimize(
        sum(int(round(coef * OBJECTIVE_SCALE)) * var for var, coef in objective.items())
        + int(round(constant * OBJECTIVE_SCALE))
    )

    solutions: list[dict[str, PlacementOption]] = []
    stats: list[dict[str, Any]] = []
    deadline = time.perf_counter() + max(1.0, float(time_limit_sec))
    option_by_key = {option.key: option for role_id in model.movable_order for option in model.options[role_id]}

    for round_index in range(max(1, top_n)):
        if cancel_event is not None and cancel_event.is_set():
            break
        remaining = deadline - time.perf_counter()
        if remaining <= 0.05:
            break
        solver = cp_model.CpSolver()
        solver.parameters.num_search_workers = 1
        solver.parameters.random_seed = 42
        solver.parameters.max_time_in_seconds = float(remaining)
        solver.parameters.max_deterministic_time = 60.0
        status = solver.Solve(cp)
        status_name = solver.StatusName(status)
        if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            stats.append({"round": round_index + 1, "status": status_name})
            break
        assignment: dict[str, PlacementOption] = {}
        for role_id in model.movable_order:
            for option in model.options[role_id]:
                if solver.Value(x[option.key]) == 1:
                    assignment[role_id] = option_by_key[option.key]
                    break
        if len(assignment) != len(model.movable_order):  # pragma: no cover - 防御性
            stats.append({"round": round_index + 1, "status": "INCONSISTENT"})
            break
        solutions.append(assignment)
        stats.append(
            {
                "round": round_index + 1,
                "status": status_name,
                "objective": round(float(solver.ObjectiveValue()) / OBJECTIVE_SCALE, 6),
                "wallTimeSec": round(float(solver.WallTime()), 6),
            }
        )
        # no-good 排除割：禁止再次选出同一套指派
        cp.Add(sum(x[option.key] for option in assignment.values()) <= len(assignment) - 1)

    return solutions, {"backend": "ortools_cp_sat", "rounds": stats}


# ---------------------------------------------------------------------------
# 邻域元启发式（simulated_annealing / tabu_search）
# ---------------------------------------------------------------------------


def _neighbours(
    model: AssignmentModel, state: dict[str, PlacementOption]
) -> list[tuple[str, dict[str, PlacementOption]]]:
    """确定性邻域：槽位交换、空槽迁入、朝向切换。"""
    neighbours: list[tuple[str, dict[str, PlacementOption]]] = []
    roles = model.movable_order
    used_slots = {option.slot_id for option in state.values()}

    for i, role_a in enumerate(roles):
        for role_b in roles[i + 1 :]:
            slot_a, slot_b = state[role_a].slot_id, state[role_b].slot_id
            opt_a = next((o for o in model.options[role_a] if o.slot_id == slot_b), None)
            opt_b = next((o for o in model.options[role_b] if o.slot_id == slot_a), None)
            if opt_a is None or opt_b is None:
                continue
            new_state = dict(state)
            new_state[role_a] = opt_a
            new_state[role_b] = opt_b
            neighbours.append((f"swap:{role_a}:{role_b}", new_state))

    for role_id in roles:
        for slot_id in model.slot_order:
            if slot_id in used_slots:
                continue
            option = next((o for o in model.options[role_id] if o.slot_id == slot_id), None)
            if option is None:
                continue
            new_state = dict(state)
            new_state[role_id] = option
            neighbours.append((f"move:{role_id}:{slot_id}", new_state))

    for role_id in roles:
        current = state[role_id]
        for option in model.options[role_id]:
            if option.slot_id == current.slot_id and option.rotation_deg != current.rotation_deg:
                new_state = dict(state)
                new_state[role_id] = option
                neighbours.append((f"rotate:{role_id}:{option.rotation_deg:.0f}", new_state))
    return neighbours


def _state_signature(state: dict[str, PlacementOption]) -> tuple[OptionKey, ...]:
    return tuple(sorted(option.key for option in state.values()))


def _initial_state(model: AssignmentModel, rng: random.Random) -> dict[str, PlacementOption] | None:
    """确定性随机贪心构造初始可行解（固定种子）。"""
    for _attempt in range(200):
        state: dict[str, PlacementOption] = {}
        feasible = True
        for role_id in model.movable_order:
            candidates = list(model.options[role_id])
            rng.shuffle(candidates)
            chosen = None
            for option in candidates:
                if any(option.slot_id == other.slot_id for other in state.values()):
                    continue
                if any(frozenset({option.key, other.key}) in model.conflicts for other in state.values()):
                    continue
                chosen = option
                break
            if chosen is None:
                feasible = False
                break
            state[role_id] = chosen
        if feasible and model.hard_violations(state) == 0:
            return state
    return None


def _solve_local_search(
    model: AssignmentModel,
    *,
    method: str,
    top_n: int,
    time_limit_sec: float,
    cancel_event: threading.Event | None,
    max_iterations: int = DEFAULT_MAX_ITERATIONS,
) -> tuple[list[dict[str, PlacementOption]], dict[str, Any]]:
    rng = random.Random(42)
    start = _initial_state(model, rng)
    if start is None:
        return [], {"backend": method, "status": "NO_FEASIBLE_START"}

    def score(state: dict[str, PlacementOption]) -> float:
        proxy = model.proxy_objective(state)
        return (
            float(proxy["score"])
            + HARD_PENALTY * model.hard_violations(state)
            + HARD_PENALTY * model.budget_excess(state)
        )

    archive: dict[tuple[OptionKey, ...], tuple[float, dict[str, PlacementOption]]] = {}

    def remember(state: dict[str, PlacementOption], value: float) -> None:
        signature = _state_signature(state)
        current = archive.get(signature)
        if current is None or value < current[0]:
            archive[signature] = (value, state)

    current = start
    current_score = score(current)
    remember(current, current_score)
    best_score = current_score
    iterations = 0
    deadline = time.perf_counter() + max(1.0, float(time_limit_sec))
    tabu: list[str] = []

    for iteration in range(max_iterations):
        if cancel_event is not None and cancel_event.is_set():
            break
        if time.perf_counter() >= deadline:
            break
        iterations = iteration + 1
        neighbours = _neighbours(model, current)
        if not neighbours:
            break

        if method == "simulated_annealing":
            signature, candidate = neighbours[rng.randrange(len(neighbours))]
            candidate_score = score(candidate)
            temperature = max(1e-9, (abs(best_score) * 0.05 + 1.0) * (1.0 - iteration / max(1, max_iterations)))
            delta = candidate_score - current_score
            if delta <= 0 or rng.random() < math.exp(-delta / temperature):
                current, current_score = candidate, candidate_score
                remember(candidate, candidate_score)
                best_score = min(best_score, candidate_score)
        else:  # tabu_search
            best_candidate = None
            best_candidate_score = math.inf
            best_signature = ""
            for signature, candidate in neighbours:
                candidate_score = score(candidate)
                remember(candidate, candidate_score)
                is_tabu = signature in tabu
                if is_tabu and candidate_score >= best_score:
                    continue
                if candidate_score < best_candidate_score:
                    best_candidate, best_candidate_score, best_signature = candidate, candidate_score, signature
            if best_candidate is None:
                break
            current, current_score = best_candidate, best_candidate_score
            best_score = min(best_score, current_score)
            tabu.append(best_signature)
            if len(tabu) > TABU_TENURE:
                tabu.pop(0)

    ranked = sorted(archive.values(), key=lambda item: (item[0], _state_signature(item[1])))
    if model.max_relocation_budget is not None or model.max_relocated_count is not None:
        # 预算超限解在搜索中已施加大惩罚，最终返回前再硬过滤一次
        ranked = [item for item in ranked if model.budget_excess(item[1]) <= 1e-9]
    solutions = [state for _value, state in ranked[: max(1, top_n)]]
    return solutions, {
        "backend": method,
        "seed": 42,
        "iterations": iterations,
        "archiveSize": len(archive),
        "bestProxyScore": round(ranked[0][0], 6) if ranked else None,
    }


# ---------------------------------------------------------------------------
# 权威复核与对外主入口
# ---------------------------------------------------------------------------


def _kpi_counts(result: EvaluationResult) -> dict[str, int]:
    return {
        "hardGateViolations": sum(1 for v in result.violations if v.severity == "hard_gate"),
        "warningViolations": sum(1 for v in result.violations if v.severity == "warning"),
        "unreachableFlows": len(result.receipt["unreachableFlows"]),
    }


def _pct(base: float, candidate: float) -> float | None:
    if base == 0:
        return None
    return (candidate - base) / base * 100.0


def _delta_vs_baseline(
    baseline: EvaluationResult,
    baseline_crossings: int,
    candidate: EvaluationResult,
    candidate_crossings: int,
) -> dict[str, Any]:
    bm = baseline.receipt["metrics"]
    cm = candidate.receipt["metrics"]
    base_complete = len(baseline.receipt["unreachableFlows"]) == 0
    cand_complete = len(candidate.receipt["unreachableFlows"]) == 0
    comparable = base_complete and cand_complete
    base_counts = _kpi_counts(baseline)
    cand_counts = _kpi_counts(candidate)
    return {
        "tvdActualPrPct": _pct(bm["tvdActualPr"], cm["tvdActualPr"]),
        "tvdEuclidPrPct": _pct(bm["tvdEuclidPr"], cm["tvdEuclidPr"]),
        "tvdActualFtPct": _pct(bm["tvdActualFt"], cm["tvdActualFt"]),
        "aisleEffectivenessPrDeltaPct": (
            cm["aisleEffectivenessPrPct"] - bm["aisleEffectivenessPrPct"]
            if cm["aisleEffectivenessPrPct"] is not None and bm["aisleEffectivenessPrPct"] is not None
            else None
        ),
        "annualOpexSaving": (bm["annualOpex"] - cm["annualOpex"]) if comparable else None,
        "annualOpexDeltaPct": _pct(bm["annualOpex"], cm["annualOpex"]) if comparable else None,
        "crossingConflictsDelta": candidate_crossings - baseline_crossings,
        "hardGateViolationsDelta": cand_counts["hardGateViolations"] - base_counts["hardGateViolations"],
        "unreachableFlowsDelta": cand_counts["unreachableFlows"] - base_counts["unreachableFlows"],
    }


def authoritative_objective(
    result: EvaluationResult,
    crossing: dict[str, Any],
    weights: dict[str, float],
    relocation_penalty: float,
) -> dict[str, Any]:
    """按权威回执与交叉冲突重算加权目标（与求解器代理目标同口径）。"""
    metrics = result.receipt["metrics"]
    tvd_actual = float(metrics["tvdActualPr"]) + float(metrics["tvdActualFt"]) + float(metrics["tvdActualSu"])
    handling_hours = float(sum(metrics["handlingHoursByEquipment"].values()))
    crossings = int(crossing["summary"]["totalConflicts"])
    score = (
        weights["tvdActual"] * tvd_actual
        + weights["handlingHours"] * handling_hours
        + weights["crossings"] * crossings
        + weights["relocationPenalty"] * relocation_penalty
    )
    return {
        "score": score,
        "terms": {
            "tvdActual": tvd_actual,
            "handlingHours": handling_hours,
            "crossings": crossings,
            "relocationPenalty": relocation_penalty,
        },
        "weights": dict(weights),
    }


def _solve_mip_or_cp_sat(
    model: AssignmentModel,
    *,
    method: str,
    top_n: int,
    time_limit_sec: float,
    cancel_event: threading.Event | None,
    mip_backend: str,
    gurobi_threads: int,
) -> tuple[list[dict[str, PlacementOption]], dict[str, Any]]:
    """``qap_mip`` 按 ``mip_backend`` 调度可选 Gurobi 后端，其余情况一律走内置 CP-SAT。

    - ``qap_cp_sat``：始终使用 OR-Tools CP-SAT（不探测 Gurobi，保持阶段 3 行为逐位不变）；
    - ``mip_backend == "ortools"``：显式指定内置求解器，记 ``fallbackReason: EXPLICIT_ORTOOLS``；
    - ``mip_backend in ("auto", "gurobi")``：探测通过则用 Gurobi，缺包/无授权/运行期异常一律
      平稳回退 CP-SAT 并在 ``solver_stats`` 记录 ``backend: ortools_cp_sat_fallback`` 与 ``fallbackReason``。
    """
    if mip_backend not in ("auto", "gurobi", "ortools"):
        raise ValueError(f"mip_backend 仅支持 auto/gurobi/ortools，收到：{mip_backend!r}")

    def _cp_sat() -> tuple[list[dict[str, PlacementOption]], dict[str, Any]]:
        return _solve_cp_sat(
            model, top_n=top_n, time_limit_sec=time_limit_sec, cancel_event=cancel_event
        )

    if method != "qap_mip":
        return _cp_sat()
    if mip_backend == "ortools":
        solutions, stats = _cp_sat()
        return solutions, {**stats, "backend": "ortools_cp_sat_fallback", "fallbackReason": "EXPLICIT_ORTOOLS"}

    from engine.solvers import gurobi_solver  # noqa: PLC0415 - 保持 Gurobi 为可选后端

    probe = gurobi_solver.probe_gurobi()
    if not probe.get("available"):
        solutions, stats = _cp_sat()
        return solutions, {
            **stats,
            "backend": "ortools_cp_sat_fallback",
            "fallbackReason": probe.get("reason") or "GUROBI_UNAVAILABLE",
        }

    try:
        return gurobi_solver.solve_qap_gurobi(
            model,
            top_n=top_n,
            time_limit_sec=time_limit_sec,
            cancel_event=cancel_event,
            threads=gurobi_threads,
        )
    except Exception as exc:  # noqa: BLE001 - 商业求解器运行期异常不得中断平台寻优
        solutions, stats = _cp_sat()
        return solutions, {
            **stats,
            "backend": "ortools_cp_sat_fallback",
            "fallbackReason": f"GUROBI_RUNTIME_ERROR:{type(exc).__name__}",
        }


def optimize(
    case: CasePackage,
    scenario: ScenarioPackage,
    solver_opt: dict[str, Any],
    *,
    baseline_result: EvaluationResult | None = None,
    cancel_event: threading.Event | None = None,
    subjective_mode: str | None = None,
    computed_at: str | None = None,
    engine_version: str = ENGINE_VERSION,
    max_iterations: int = DEFAULT_MAX_ITERATIONS,
    mip_backend: str = "auto",
    gurobi_threads: int = 1,
    max_relocation_budget: float | None = None,
    max_relocated_count: int | None = None,
    relocation_cost_by_role: dict[str, float] | None = None,
) -> OptimizationResult:
    """运行显式布局寻优并返回经阶段 1 权威复核的 Top-N 候选。

    - ``solver_opt``：符合 ``views/solver_opt.schema.json`` 的配置（零 Schema 变更）；
    - ``cancel_event``：在求解轮次 / 迭代步之间响应取消；
    - ``computed_at``：透传给权威评估，用于结果逐位可复现；
    - ``mip_backend``：``"auto" | "gurobi" | "ortools"``，仅在 ``solverMethod == "qap_mip"`` 时生效；
    - ``gurobi_threads``：Gurobi 线程数（默认 ``1`` 保障复现，``0`` 允许全核并行）；
    - ``max_relocation_budget`` / ``max_relocated_count`` / ``relocation_cost_by_role``：阶段 5B-1
      可选搬迁预算上限（金额）、最多搬迁工位数与按工位搬迁费；**三者均以 ``None`` 门控，未传参时
      模型与求解行为逐位不变**。
    """
    started = time.perf_counter()
    method = str(solver_opt["solverMethod"])
    top_n = int(solver_opt.get("topN", 3) or 3)
    time_limit_sec = int(solver_opt["timeLimitSec"])

    model = AssignmentModel(
        case,
        scenario,
        solver_opt,
        subjective_mode=subjective_mode,
        max_relocation_budget=max_relocation_budget,
        max_relocated_count=max_relocated_count,
        relocation_cost_by_role=relocation_cost_by_role,
    )

    baseline = baseline_result or evaluate_scenario(
        case, scenario, subjective_mode=subjective_mode, computed_at=computed_at, engine_version=engine_version
    )
    baseline_crossing = mx.compute_crossings(baseline.flows, model.graph.edges)
    base_hashes = compute_input_hashes(case.case_dir, scenario.scenario_dir)

    if method in ("qap_cp_sat", "qap_mip"):
        raw_solutions, stats = _solve_mip_or_cp_sat(
            model,
            method=method,
            top_n=top_n,
            time_limit_sec=float(time_limit_sec),
            cancel_event=cancel_event,
            mip_backend=mip_backend,
            gurobi_threads=gurobi_threads,
        )
    elif method in ("simulated_annealing", "tabu_search"):
        raw_solutions, stats = _solve_local_search(
            model,
            method=method,
            top_n=top_n,
            time_limit_sec=float(time_limit_sec),
            cancel_event=cancel_event,
            max_iterations=max_iterations,
        )
    else:  # pragma: no cover - Schema 已限定枚举
        raise ValueError(f"不支持的求解器方法：{method}")

    candidates: list[OptimizationCandidate] = []
    for assignment in raw_solutions:
        layout = model.candidate_layout(assignment)
        hashes = dict(base_hashes)
        hashes["layout2dViewSha256"] = sha256_bytes(layout_hash_bytes(layout))
        candidate_scenario = ScenarioPackage(
            scenario_id=scenario.scenario_id,
            scenario_dir=scenario.scenario_dir,
            meta=scenario.meta,
            views={**scenario.views, "layout_2d": layout},
            view_paths=dict(scenario.view_paths),
        )
        evaluation = evaluate_scenario(
            case,
            candidate_scenario,
            engine_version=engine_version,
            subjective_mode=subjective_mode,
            computed_at=computed_at,
            input_hashes_override=hashes,
        )
        crossing = mx.compute_crossings(evaluation.flows, model.graph.edges)
        relocation = sum(
            model.movable_penalties[role_id] for role_id, option in assignment.items() if option.is_relocated
        )
        objective = authoritative_objective(evaluation, crossing, model.weights, relocation)
        candidates.append(
            OptimizationCandidate(
                rank=0,
                assignment=assignment,
                layout=layout,
                evaluation=evaluation,
                crossing=crossing,
                objective=objective,
                delta_vs_baseline=_delta_vs_baseline(
                    baseline,
                    int(baseline_crossing["summary"]["totalConflicts"]),
                    evaluation,
                    int(crossing["summary"]["totalConflicts"]),
                ),
                proxy_score=float(model.proxy_objective(assignment)["score"]),
            )
        )

    candidates.sort(key=lambda item: (item.objective["score"], _state_signature(item.assignment)))
    for index, candidate in enumerate(candidates, start=1):
        candidate.rank = index

    cancelled = cancel_event is not None and cancel_event.is_set()
    status = "cancelled" if cancelled else ("completed" if candidates else "infeasible")
    elapsed = time.perf_counter() - started

    return OptimizationResult(
        case_id=case.case_id,
        scenario_id=scenario.scenario_id,
        solver_method=method,
        time_limit_sec=time_limit_sec,
        top_n=top_n,
        status=status,
        elapsed_sec=elapsed,
        candidates=candidates,
        baseline={
            "receiptId": baseline.receipt["receiptId"],
            "metrics": baseline.receipt["metrics"],
            "kpiCounts": _kpi_counts(baseline),
            "crossingSummary": baseline_crossing["summary"],
        },
        warnings=list(model.warnings),
        solver_stats=stats,
    )


def load_solver_opt(scenario: ScenarioPackage) -> dict[str, Any] | None:
    """读取情景自带的 ``views/solver_opt.json``（缺失返回 ``None``）。"""
    return scenario.view("solver_opt")
