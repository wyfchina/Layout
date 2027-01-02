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
from engine.parsers.case_loader import CasePackage, ScenarioPackage, resolve_effective_demand
from engine.solvers import geometry as geo
from engine.solvers import metric_policy as mp
from engine.solvers import metrics as mx
from engine.solvers import routing as rt
from engine.solvers.evaluator import (
    ENGINE_VERSION,
    EvaluationResult,
    assert_complete_period_conversion,
    evaluate_scenario,
)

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


class GurobiBackendUnavailableError(RuntimeError):
    """显式要求 ``mip_backend="gurobi"`` 但该后端不可用 / 运行期失败。

    显式指定后端时**不得**静默回退到 CP-SAT 并把替代求解器的结果记作该后端通过；
    ``mip_backend="auto"`` 仍允许平稳回退并在 ``solver_stats`` 记录回退原因。
    """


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
    #: 阶段 7A-1：物理流线（PR/FT）与主观关系（SU）分列，权重与交叉冲突按此区分
    is_physical: bool = True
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
    #: 阶段 7A-1 返修：目标依赖流线不可达的候选得分不可信，不得作为推荐方案
    is_eligible_for_recommendation: bool = True
    ineligible_reasons: list[str] = field(default_factory=list)
    unreachable_objective_flows: list[dict[str, Any]] = field(default_factory=list)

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
            "isEligibleForRecommendation": self.is_eligible_for_recommendation,
            "ineligibleReasons": list(self.ineligible_reasons),
            "unreachableObjectiveFlows": list(self.unreachable_objective_flows),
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
    #: 阶段 7A-1：口径策略版本、生效来源与目标分解策略
    policy_version: str = mp.POLICY_VERSION
    logistics_scope: dict[str, Any] = field(default_factory=dict)
    objective_policy: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "caseId": self.case_id,
            "scenarioId": self.scenario_id,
            "solverMethod": self.solver_method,
            "timeLimitSec": self.time_limit_sec,
            "topN": self.top_n,
            "status": self.status,
            "elapsedSec": round(self.elapsed_sec, 6),
            "policyVersion": self.policy_version,
            "logisticsScope": dict(self.logistics_scope),
            "objectivePolicy": dict(self.objective_policy),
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
        flow_scope: str | None = None,
    ):
        self.case = case
        self.scenario = scenario
        self.solver_opt = solver_opt
        self.anchors = resolve_effective_demand(case, scenario)
        self.case_meta = case.case_meta
        self.layout = scenario.layout
        self.graph = rt.RoadGraph(self.layout)
        self.blocking = rt.blocking_obstacles(self.layout)

        # 阶段 7A-1：寻优属「需确定来源的动作」——需要物理来源时来源未定即在建模前抛结构化
        # 错误，由接口层转 422；代理目标、模型系数、启发式评分与权威复核共用同一来源与权重。
        # 纯主观目标不依赖物理来源：物理来源歧义与缺换算都不得阻断它。
        self.sources = mp.resolve_effective_logistics_sources(
            self.anchors,
            self.case_meta,
            scenario_scope=str(solver_opt.get("physicalDistanceScope") or "") or None,
            request_scope=flow_scope,
            require_resolved_physical=False,
        )
        requested_weights = dict(solver_opt.get("objectiveWeights") or {})
        # 阶段 7A-1 第三次复审规范建议 2：生效目标及其依赖只解析一次，供目标分解、
        # 物理依赖判定与资格判断共用（接口预检与 Pareto 外层经同一入口）。
        self.effective_objective = mp.resolve_effective_objective(requested_weights)
        # 阶段 7A-1 第二次复审第 7 项：目标分解必须按**生效目标口径**（纯主观目标不得因物理来源
        # 存在而被标成 mixed），与对外记录的 ``objective_scope`` 保持一致。
        policy_scope = self.sources.resolved_scope
        if not self.sources.is_legacy_replay and not self.effective_objective.needs_physical_source:
            policy_scope = mp.SCOPE_SUBJECTIVE_ONLY
        self.objective_policy = mp.resolve_objective_policy(
            resolved_scope=policy_scope,
            active_physical_flow_types=self.sources.active_physical_flow_types,
            requested_weights=requested_weights,
            is_legacy_replay=self.sources.is_legacy_replay,
            subjective_available=bool(self.sources.active_sources.get(mp.SUBJECTIVE_OPINION)),
            sources_reason_code=self.sources.reason_code,
            requested_scope=self.sources.requested_scopes.get("effectiveRequested"),
        )
        subjective_requested = self.effective_objective.requests_subjective
        #: 生效目标是否依赖物理流线（纯主观目标不需要完整物理口径，也不需要确定物理来源）
        # 阶段 7A-1 第二次复审第 7 项：按**请求权重**判定，避免策略层静默把物理权重改成 0 后
        # 继续求解（混合目标必须明确或拒绝）。
        self.objective_needs_physical = bool(
            self.sources.is_legacy_replay
            or self.effective_objective.needs_physical_source
        )
        # 物理权重被请求但当前没有可解析的物理来源：必须**显式记录**（不得静默丢弃）。
        # 来源歧义（PR/FT 未确认）时由下方 AMBIGUOUS_PR_FT_OVERLAP 直接拒绝；
        # 完全没有物理流线时保留候选，但明确标注物理权重未生效。
        self.physical_weight_dropped = bool(
            self.objective_needs_physical
            and not self.sources.active_physical_flow_types
            and not self.sources.is_legacy_replay
        )
        if self.objective_needs_physical:
            assert_complete_period_conversion(
                case, scenario, subjective_mode=subjective_mode, action="自动排布寻优"
            )
        if self.sources.requires_user_choice and (
            self.objective_needs_physical or not subjective_requested
        ):
            raise mp.MetricPolicyError(
                mp.CODE_AMBIGUOUS_PR_FT_OVERLAP,
                "同时存在工艺路线与起止趟次且尚未确认互不重叠：请显式选择仅 PR / 仅 FT，"
                "或在案例设置中确认两者互不重叠后再执行自动排布。",
                details=self.sources.to_dict(),
            )
        #: 生效权重（含 ``subjectivePreference``）；历史键名保持不变
        self.weights = self.objective_policy.effective_weights()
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
        # 阶段 7A-1：硬约束规则统一走生效判定（缺省 isActive 视为启用；停用规则仍在台账）
        self.all_spatial_rules = list(self.anchors.get("spatialConstraintRules", []))
        self.hard_rules = [
            rule
            for rule in mp.iter_effective_spatial_rules(self.anchors)
            if str(rule.get("severity")) == "hard_gate"
        ]
        self.warnings: list[str] = []
        if getattr(self, "physical_weight_dropped", False):
            self.warnings.append(
                "目标请求了物理距离 / 工时 / 交叉权重，但当前没有可解析的物理物流来源："
                "物理权重未生效（已显式记录，未静默丢弃）。"
            )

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
        computed_flows, _aggregates, warnings, _applied, _errors = mx.compute_flow_states_detailed(
            self.anchors, self.case_meta, subjective_mode=subjective_mode
        )
        self.warnings.extend(warnings)

        allowed_physical = set(self.sources.active_physical_flow_types)
        include_subjective = (
            self.sources.is_legacy_replay or self.objective_policy.subjective_weight > 0
        )
        computed_flows = [
            flow
            for flow in computed_flows
            if (
                flow.flow_type in allowed_physical
                if flow.flow_type != mp.SUBJECTIVE_OPINION
                else include_subjective
            )
        ]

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
                is_physical=flow.flow_type != mp.SUBJECTIVE_OPINION,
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

    def tvd_weight_for(self, routing: FlowRouting) -> float:
        """物理距离项只算选定来源；``subjectivePreference`` 只作用主观关系（SU）。"""
        policy = self.objective_policy
        return policy.physical_weight if routing.is_physical else policy.subjective_weight

    def hours_weight_for(self, routing: FlowRouting) -> float:
        """工时项只作用于有效物理来源（SU 无搬运设备，不产生工时）。"""
        if not routing.is_physical or routing.equipment is None:
            return 0.0
        return self.objective_policy.handling_hours_weight

    @property
    def crossing_routings(self) -> list[FlowRouting]:
        """交叉冲突按同一物理流集合统计（历史复现口径含 SU）。"""
        if self.sources.is_legacy_replay:
            return list(self.routings)
        return [routing for routing in self.routings if routing.is_physical]

    @property
    def objective_scope(self) -> str | None:
        """对外记录的生效口径：纯主观目标记 ``subjective_only``（不得记成 ``mixed``）。"""
        if not self.objective_needs_physical and self.objective_policy.subjective_weight > 0:
            return mp.SCOPE_SUBJECTIVE_ONLY
        return self.sources.resolved_scope

    @property
    def evaluation_flow_scope(self) -> str | None:
        """基线 / 候选权威复核使用的来源。

        阶段 7A-1 第四次复审规格 2：
        - 若用户或配置**显式指定了具体物理来源**（如 ``ft_only``），即使该来源为空，
          也必须原样返回该显式来源，严禁返回 ``None`` 导致 ``evaluate_scenario``
          退回 ``auto`` 模式误按 PR 核算成本；
        - 仅在来源歧义未确认（``requires_user_choice``）时返回 ``None``。
        """
        sources = self.sources
        if getattr(sources, "requires_user_choice", False):
            return None
        effective_requested = sources.requested_scopes.get("effectiveRequested")
        if effective_requested in (
            mp.SCOPE_PR_ONLY,
            mp.SCOPE_FT_ONLY,
            mp.SCOPE_PHYSICAL_PR_FT,
            mp.SCOPE_LEGACY_ALL_SUM,
        ):
            return str(effective_requested)
        resolved = sources.resolved_scope
        return resolved if resolved in mp.REQUESTABLE_SCOPES else None

    @property
    def objective_dependent_flow_types(self) -> frozenset[str]:
        """当前有效目标**依赖**的流线类型（不可达只阻断依赖它的目标，不跨口径连坐）。"""
        policy = self.objective_policy
        types: set[str] = set()
        if self.sources.is_legacy_replay:
            types.update(mp.PHYSICAL_FLOW_TYPES)
            types.add(mp.SUBJECTIVE_OPINION)
            return frozenset(types)
        if policy.physical_weight > 0 or policy.handling_hours_weight > 0 or policy.crossings_weight > 0:
            types.update(self.sources.active_physical_flow_types)
        if policy.subjective_weight > 0:
            types.add(mp.SUBJECTIVE_OPINION)
        return frozenset(types)

    def objective_dependent_unreachable(
        self, assignment: dict[str, PlacementOption]
    ) -> list[dict[str, Any]]:
        """该指派下「目标依赖集合」中的不可达流线（含任何候选都无法连通者）。"""
        dependent = self.objective_dependent_flow_types
        items: list[dict[str, Any]] = []
        for routing in self.routings:
            if routing.flow.flow_type not in dependent:
                continue
            if routing.leg(assignment).reachable:
                continue
            items.append(
                {
                    "flowId": routing.flow.flow_id,
                    "flowCode": routing.flow.flow_code,
                    "flowType": routing.flow.flow_type,
                    "alwaysUnreachable": bool(routing.always_unreachable),
                }
            )
        return items

    def proxy_objective(self, assignment: dict[str, PlacementOption]) -> dict[str, Any]:
        """按与权威回执完全一致的口径计算加权目标（仅用于搜索引导与排序）。

        阶段 7A-1：物理距离与主观评分分列，``score`` 为统一目标分解的总分；
        不可达流线按物理 / 主观分列，并标注目标是否因此不完整。
        """
        physical_tvd = 0.0
        subjective_tvd = 0.0
        handling_hours = 0.0
        unreachable = 0
        unreachable_physical = 0
        unreachable_subjective = 0
        flows: list[_PseudoFlow] = []
        for routing in self.routings:
            leg = routing.leg(assignment)
            if not leg.reachable:
                unreachable += 1
                if routing.is_physical:
                    unreachable_physical += 1
                else:
                    unreachable_subjective += 1
                continue
            contribution = routing.intensity * leg.distance_m
            if routing.is_physical:
                physical_tvd += contribution
                if routing.equipment is not None:
                    handling_hours += (
                        routing.intensity * mx.trip_time_seconds(leg.distance_m, routing.equipment) / 3600.0
                    )
            else:
                subjective_tvd += contribution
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
            int(
                mx.compute_crossings(
                    flows,
                    self.graph.edges,
                    active_flow_types=self.sources.active_physical_flow_types,
                    legacy_include_subjective=self.sources.is_legacy_replay,
                )["summary"]["totalConflicts"]
            )
            if flows
            else 0
        )
        relocation = sum(
            self.movable_penalties[role_id]
            for role_id, option in assignment.items()
            if option.is_relocated
        )
        policy = self.objective_policy
        score = (
            policy.physical_weight * physical_tvd
            + policy.subjective_weight * subjective_tvd
            + policy.handling_hours_weight * handling_hours
            + policy.crossings_weight * crossings
            + policy.relocation_penalty_weight * relocation
        )
        return {
            "score": score,
            # 兼容键：历史混加口径（物理 + 主观），新代码请用分项
            "tvdActual": physical_tvd + subjective_tvd,
            "physicalDistance": physical_tvd,
            "subjectivePreference": subjective_tvd,
            "handlingHours": handling_hours,
            "crossings": crossings,
            "relocationPenalty": relocation,
            "unreachableFlows": unreachable,
            "unreachablePhysicalFlows": unreachable_physical,
            "unreachableSubjectiveFlows": unreachable_subjective,
            "objectiveIncomplete": bool(self.objective_dependent_unreachable(assignment)),
            "objectiveBreakdown": mp.build_objective_breakdown(
                physical_tvd=physical_tvd,
                subjective_tvd=subjective_tvd,
                handling_hours=handling_hours,
                crossings=float(crossings),
                relocation_penalty=float(relocation),
                policy=policy,
                period_unit=self.case_meta.get("evaluationPeriod"),
            ),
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
            if routing.flow.flow_type not in self.objective_dependent_flow_types:
                continue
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

    def _leg_cost(routing: FlowRouting, leg: FlowLeg) -> float:
        """阶段 7A-1：物理距离项只算选定来源，主观项只作用 SU，工时只算物理流。"""
        cost = model.tvd_weight_for(routing) * routing.intensity * leg.distance_m
        hours_weight = model.hours_weight_for(routing)
        if hours_weight > 0 and routing.equipment is not None:
            cost += (
                hours_weight
                * routing.intensity
                * mx.trip_time_seconds(leg.distance_m, routing.equipment)
                / 3600.0
            )
        return cost

    for routing in model.routings:
        if routing.flow.flow_type not in model.objective_dependent_flow_types:
            # 阶段 7A-1 第四次复审规格 10：非目标依赖流线（如纯主观求解下仅用于经济估算的物理流）
            # 不得施加路径可达性硬禁止约束，避免更换经济来源使纯主观可行解变成 infeasible。
            continue
        if routing.always_unreachable:
            # 任何指派下都不可达（端点未放置或通道图不连通）：既不计入目标，也不产生禁止约束
            continue
        index = routing.index
        if routing.constant is not None:
            leg = routing.constant
            if leg.reachable:
                constant += _leg_cost(routing, leg)
                _register_leg(index, leg, None)
        elif routing.by_pair is not None:
            for (key_from, key_to), leg in routing.by_pair.items():
                if not leg.reachable:
                    cp.Add(x[key_from] + x[key_to] <= 1)
                    continue
                var = y_var(key_from, key_to)
                objective[var] += _leg_cost(routing, leg)
                _register_leg(index, leg, var)
        else:
            legs = routing.by_from if routing.by_from is not None else routing.by_to
            assert legs is not None
            for key, leg in legs.items():
                if not leg.reachable:
                    cp.Add(x[key] == 0)
                    continue
                objective[x[key]] += _leg_cost(routing, leg)
                _register_leg(index, leg, x[key])

    # 搬迁惩罚：离开原位（位置或朝向变化）才计费
    for role_id in model.movable_order:
        penalty = model.movable_penalties[role_id]
        if penalty <= 0:
            continue
        for option in model.options[role_id]:
            if option.is_relocated:
                objective[x[option.key]] += model.objective_policy.relocation_penalty_weight * penalty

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
                    [
                        routing.index
                        for routing in model.crossing_routings
                        if routing.spec.transport_mode in mx.HEAVY_TRANSPORT_MODES
                    ],
                    [
                        routing.index
                        for routing in model.crossing_routings
                        if routing.spec.transport_mode in mx.LIGHT_TRANSPORT_MODES
                    ],
                )
                buckets = (presence, presence)
            else:
                class_buckets = (
                    [routing.index for routing in model.crossing_routings],
                    [routing.index for routing in model.crossing_routings],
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
            objective[conflict] += model.objective_policy.crossings_weight

    # 阶段 7A-1：整数缩放误差单列（CP-SAT 只接受整数系数）
    scaling_error = max(
        (
            abs(coef * OBJECTIVE_SCALE - round(coef * OBJECTIVE_SCALE)) / OBJECTIVE_SCALE
            for coef in [*objective.values(), constant]
        ),
        default=0.0,
    )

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

    return solutions, {
        "backend": "ortools_cp_sat",
        "rounds": stats,
        "integerScaling": {
            "scale": OBJECTIVE_SCALE,
            "maxAbsCoefficientError": round(float(scaling_error), 9),
        },
        "solveStatus": "exact" if all(item.get("status") == "OPTIMAL" for item in stats) else "heuristic_or_partial",
    }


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


def _metric_available(result: EvaluationResult, metric_key: str) -> bool:
    """该指标在本次权威回执中是否**数据完整**（来源存在且无不可达 / 换算缺失）。"""
    summary = result.receipt.get("metricSummary") or {}
    entry = (summary.get("metricAvailability") or {}).get(metric_key)
    if isinstance(entry, dict):
        return bool(entry.get("available", True))
    return len(result.receipt.get("unreachableFlows") or []) == 0


def _delta_vs_baseline(
    baseline: EvaluationResult,
    baseline_crossings: int,
    candidate: EvaluationResult,
    candidate_crossings: int,
) -> dict[str, Any]:
    """候选相对基线的差值。

    阶段 7A-1 返修：经济性只按**物理口径数据完整**判定（纯主观 / 缺换算 / 部分不可达时
    年节约与百分比一律为空）；分项距离差值同样要求该指标数据完整，避免把部分结果当结论。
    """
    bm = baseline.receipt["metrics"]
    cm = candidate.receipt["metrics"]
    pr_ok = _metric_available(baseline, "tvdActualPr") and _metric_available(candidate, "tvdActualPr")
    ft_ok = _metric_available(baseline, "tvdActualFt") and _metric_available(candidate, "tvdActualFt")
    comparable = _metric_available(baseline, "annualOpex") and _metric_available(candidate, "annualOpex")
    base_counts = _kpi_counts(baseline)
    cand_counts = _kpi_counts(candidate)
    return {
        "tvdActualPrPct": _pct(bm["tvdActualPr"], cm["tvdActualPr"]) if pr_ok else None,
        "tvdEuclidPrPct": _pct(bm["tvdEuclidPr"], cm["tvdEuclidPr"]) if pr_ok else None,
        "tvdActualFtPct": _pct(bm["tvdActualFt"], cm["tvdActualFt"]) if ft_ok else None,
        "aisleEffectivenessPrDeltaPct": (
            cm["aisleEffectivenessPrPct"] - bm["aisleEffectivenessPrPct"]
            if pr_ok
            and cm["aisleEffectivenessPrPct"] is not None
            and bm["aisleEffectivenessPrPct"] is not None
            else None
        ),
        "annualOpexSaving": (bm["annualOpex"] - cm["annualOpex"]) if comparable else None,
        "annualOpexDeltaPct": _pct(bm["annualOpex"], cm["annualOpex"]) if comparable else None,
        "crossingConflictsDelta": candidate_crossings - baseline_crossings,
        "hardGateViolationsDelta": cand_counts["hardGateViolations"] - base_counts["hardGateViolations"],
        "unreachableFlowsDelta": cand_counts["unreachableFlows"] - base_counts["unreachableFlows"],
        "economicsAvailable": comparable,
    }


def authoritative_objective(
    result: EvaluationResult,
    crossing: dict[str, Any],
    weights: dict[str, float] | None = None,
    relocation_penalty: float = 0.0,
    *,
    policy: mp.ObjectivePolicy | None = None,
    sources: mp.EffectiveLogisticsSources | None = None,
) -> dict[str, Any]:
    """按权威回执与交叉冲突重算加权目标（与求解器代理目标同口径）。

    阶段 7A-1：物理距离项只算生效来源（``sources.active_physical_flow_types``），
    主观项只作用 SU，工时取权威回执的有效物理工时，交叉冲突取同一物理流集合；
    输出 ``objectiveBreakdown``（分项原值 / 单位 / 权重 / 加权贡献 / 占比 / 尺度提示）。

    ``policy`` / ``sources`` 缺省时按历史混加口径计算（仅用于兼容旧调用方）。
    """
    metrics = result.receipt["metrics"]
    pr = float(metrics["tvdActualPr"])
    ft = float(metrics["tvdActualFt"])
    su = float(metrics["tvdActualSu"])
    handling_hours = float(sum(metrics["handlingHoursByEquipment"].values()))
    crossings = int(crossing["summary"]["totalConflicts"])

    if policy is None or sources is None:
        legacy_weights = dict(weights or {})
        tvd_actual = pr + ft + su
        score = (
            float(legacy_weights.get("tvdActual", 0.0)) * tvd_actual
            + float(legacy_weights.get("handlingHours", 0.0)) * handling_hours
            + float(legacy_weights.get("crossings", 0.0)) * crossings
            + float(legacy_weights.get("relocationPenalty", 0.0)) * relocation_penalty
        )
        return {
            "score": score,
            "terms": {
                "tvdActual": tvd_actual,
                "handlingHours": handling_hours,
                "crossings": crossings,
                "relocationPenalty": relocation_penalty,
            },
            "weights": legacy_weights,
            "effectiveObjectiveMode": mp.OBJECTIVE_MODE_LEGACY_ALL_SUM,
            "isLegacyReplay": True,
        }

    active = set(sources.active_physical_flow_types)
    physical_tvd = (pr if mp.PROCESS_ROUTING in active else 0.0) + (
        ft if mp.FROM_TO_TRIP in active else 0.0
    )
    subjective_tvd = su if (policy.subjective_weight > 0 or policy.is_legacy_replay) else 0.0
    breakdown = mp.build_objective_breakdown(
        physical_tvd=physical_tvd,
        subjective_tvd=subjective_tvd,
        handling_hours=handling_hours,
        crossings=float(crossings),
        relocation_penalty=float(relocation_penalty),
        policy=policy,
        period_unit=(result.receipt.get("configSnapshot") or {}).get("evaluationPeriod"),
    )
    return {
        "score": float(breakdown["totalScore"]),
        "terms": {
            # 兼容键：历史混加口径
            "tvdActual": physical_tvd + subjective_tvd,
            "physicalDistance": physical_tvd,
            "subjectivePreference": subjective_tvd,
            "handlingHours": handling_hours,
            "crossings": crossings,
            "relocationPenalty": relocation_penalty,
        },
        "weights": policy.effective_weights(),
        "requestedWeights": dict(policy.requested_weights),
        "objectiveBreakdown": breakdown,
        "effectiveObjectiveMode": policy.mode,
        "defaultSubjectiveWeightApplied": policy.default_subjective_weight_applied,
        "isLegacyReplay": policy.is_legacy_replay,
        "policyVersion": mp.POLICY_VERSION,
    }


def _objective_context(
    model: AssignmentModel,
    *,
    mip_backend: str,
    max_relocation_budget: float | None,
    max_relocated_count: int | None,
    relocation_cost_by_role: dict[str, float] | None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """写入回执快照的**真实生效**目标 / 权重 / 默认值标识 / 覆盖参数。

    使「修改目标权重后得分变化」必然改变 ``configSnapshot`` 与 ``effectiveConfigSha256``，
    从而得到不同的回执编号，回执可按快照完整复现。
    """
    policy = model.objective_policy
    overrides: dict[str, Any] = {
        "mipBackend": str(mip_backend),
        "solverMethod": str(model.solver_opt.get("solverMethod") or ""),
    }
    # 搬迁单价（``solver_opt.movableRoles[].relocationPenalty``）与按工位搬迁费覆盖都会改变
    # 得分 / 预算可行域：必须**始终**进入生效配置快照，否则「得分变了、回执编号与配置摘要不变」。
    overrides["objectiveRelocationPenaltyByRole"] = {
        str(role_id): float(value)
        for role_id, value in sorted(model.movable_penalties.items())
    }
    overrides["effectiveRelocationCostByRole"] = {
        str(role_id): float(value)
        for role_id, value in sorted(model.relocation_costs.items())
    }
    # 实际使用的求解视图内容摘要（调用级传入的 solver_opt 可能与磁盘视图不同）
    overrides["solverOptSha256"] = sha256_bytes(
        json.dumps(model.solver_opt, ensure_ascii=False, sort_keys=True).encode("utf-8")
    )
    if max_relocation_budget is not None:
        overrides["maxRelocationBudget"] = float(max_relocation_budget)
    if max_relocated_count is not None:
        overrides["maxRelocatedCount"] = int(max_relocated_count)
    if relocation_cost_by_role:
        overrides["relocationCostByRole"] = {
            str(key): float(value) for key, value in sorted(relocation_cost_by_role.items())
        }
    if extra:
        overrides.update({str(key): value for key, value in extra.items()})
    return {
        "requestedObjectiveWeights": dict(policy.requested_weights),
        "effectiveObjectiveWeights": policy.effective_weights(),
        "effectiveObjectiveMode": policy.mode,
        "defaultSubjectiveWeightApplied": bool(policy.default_subjective_weight_applied),
        "objectiveOverrides": overrides,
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

    if cancel_event is not None and cancel_event.is_set():
        # 取消优先于后端探测：已取消的任务不得因许可 / 后端不可用而抛错
        return [], {"backend": "cancelled", "fallbackReason": "CANCELLED"}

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
        if mip_backend == "gurobi":
            # 显式要求 Gurobi：不得把替代求解器的结果记作该后端通过
            raise GurobiBackendUnavailableError(
                f"显式要求 Gurobi 后端但当前不可用：{probe.get('reason') or 'GUROBI_UNAVAILABLE'}"
            )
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
        if mip_backend == "gurobi":
            raise GurobiBackendUnavailableError(
                f"显式要求 Gurobi 后端但运行期失败：{type(exc).__name__}"
            ) from exc
        solutions, stats = _cp_sat()
        return solutions, {
            **stats,
            "backend": "ortools_cp_sat_fallback",
            "fallbackReason": f"GUROBI_RUNTIME_ERROR:{type(exc).__name__}",
        }


#: 基线复用门禁核对的输入摘要键（``corridor_reference`` 模式跳过布局摘要，见下）
BASELINE_INPUT_HASH_KEYS: tuple[str, ...] = (
    "anchorSha256",
    "assumptionsSha256",
    "layout2dViewSha256",
    "demandOverrideSha256",
)

#: 基线复用门禁核对的经济与日历快照键
BASELINE_SNAPSHOT_KEYS: tuple[str, ...] = (
    "evaluationPeriod",
    "periodWorkHours",
    "periodsPerYear",
    "targetUtilization",
    "periodConversion",
    "prFtOverlapStatus",
    "subjectiveMode",
)

#: 基线参照模式：``cache``=为省算力复用的**当前方案**缓存（全量核对）；
#: ``corridor_reference``=多走廊方案有意共同对照的**原始未改建基线**（跳过布局摘要）。
BASELINE_REFERENCE_MODES: tuple[str, ...] = ("cache", "corridor_reference")


def _validate_baseline_result(
    baseline_result: EvaluationResult,
    *,
    case: CasePackage,
    scenario: ScenarioPackage,
    model: "AssignmentModel",
    subjective_mode: str | None,
    mode: str = "cache",
) -> tuple[bool, list[str]]:
    """**唯一**的预计算基线复用门禁（阶段 7A-1 第六次复审规格 1）。

    返回 ``(是否兼容, 不匹配原因列表)``；任何缺键或任一不匹配即判不兼容，调用方必须重算，
    绝不复用——否则「零搬迁」也会凭过期输入算出虚假年节约（实测 +17,095.83 元/年）。

    核对四组一致性：

    1. 身份：``caseId`` / ``scenarioId``；
    2. 输入摘要：``anchorSha256`` / ``assumptionsSha256`` / ``layout2dViewSha256`` /
       ``demandOverrideSha256`` 与当前 ``(case, scenario)`` 实算摘要一致；
    3. 策略与来源：``policyVersion`` / ``resolvedScope`` / ``activePhysicalFlowTypes`` /
       ``isLegacyReplay`` 与当前 ``model.sources`` 一致；
    4. 经济与日历快照：``evaluationPeriod`` / ``periodWorkHours`` / ``periodsPerYear`` /
       ``targetUtilization`` / ``periodConversion`` / ``prFtOverlapStatus`` / ``subjectiveMode``
       与当前 ``case.case_meta`` 及 ``subjective_mode`` 一致。

    ``mode="corridor_reference"`` 仅由 :mod:`engine.solvers.pareto` 在**含备选走廊子任务**中
    显式传入：跳过 ``layout2dViewSha256`` 比较（保留原始未加廊布局作为共同参照，不把带新走廊的
    子布局当作自身基线），其余同样严格核验。
    """
    if mode not in BASELINE_REFERENCE_MODES:
        raise ValueError(f"未知的基线参照模式：{mode!r}（允许：{BASELINE_REFERENCE_MODES}）")

    reasons: list[str] = []
    receipt = getattr(baseline_result, "receipt", None) or {}
    summary = receipt.get("metricSummary") or {}
    snapshot = receipt.get("configSnapshot") or {}

    # ① 身份
    cached_case = receipt.get("caseId")
    if str(cached_case or "") != str(case.case_id):
        reasons.append(f"案例不一致（基线={cached_case or '无'}，本次={case.case_id}）")
    cached_scenario = receipt.get("scenarioId")
    if str(cached_scenario or "") != str(scenario.scenario_id):
        reasons.append(f"情景不一致（基线={cached_scenario or '无'}，本次={scenario.scenario_id}）")

    # ② 输入摘要（走廊参照模式保留原始未加廊布局，不比较布局摘要）
    cached_hashes = receipt.get("inputHashes") or {}
    current_hashes = compute_input_hashes(case.case_dir, scenario.scenario_dir)
    for key in BASELINE_INPUT_HASH_KEYS:
        if mode == "corridor_reference" and key == "layout2dViewSha256":
            continue
        if key not in cached_hashes:
            reasons.append(f"输入摘要缺键（{key}）")
            continue
        if str(cached_hashes.get(key) or "") != str(current_hashes.get(key) or ""):
            reasons.append(
                f"输入摘要不一致（{key}：基线={cached_hashes.get(key) or '无'}，"
                f"本次={current_hashes.get(key) or '无'}）"
            )

    # ③ 策略与来源
    cached_policy = receipt.get("policyVersion")
    if str(cached_policy or "") != str(mp.POLICY_VERSION):
        reasons.append(f"策略版本不一致（基线={cached_policy or '无'}，本次={mp.POLICY_VERSION}）")
    if "resolvedScope" not in summary:
        reasons.append("物流来源缺键（resolvedScope）")
    elif str(summary.get("resolvedScope") or "") != str(model.sources.resolved_scope or ""):
        reasons.append(
            f"物流来源不一致（基线={summary.get('resolvedScope') or '无'}，"
            f"本次={model.sources.resolved_scope or '无'}）"
        )
    if "activePhysicalFlowTypes" not in summary:
        reasons.append("物流来源缺键（activePhysicalFlowTypes）")
    elif list(summary.get("activePhysicalFlowTypes") or []) != list(
        model.sources.active_physical_flow_types
    ):
        reasons.append(
            "有效物理流类型不一致（基线="
            f"{list(summary.get('activePhysicalFlowTypes') or [])}，"
            f"本次={list(model.sources.active_physical_flow_types)}）"
        )
    if "isLegacyReplay" not in summary:
        reasons.append("物流来源缺键（isLegacyReplay）")
    elif bool(summary.get("isLegacyReplay")) != bool(model.sources.is_legacy_replay):
        reasons.append(
            f"历史复现标志不一致（基线={bool(summary.get('isLegacyReplay'))}，"
            f"本次={bool(model.sources.is_legacy_replay)}）"
        )

    # ④ 经济与日历快照（与当前 case.case_meta + subjective_mode 逐项一致）
    current_snapshot = mp.build_effective_config_snapshot(
        case.case_meta,
        model.sources.resolved_scope,
        subjective_mode,
        model.sources.is_legacy_replay,
    )
    for key in BASELINE_SNAPSHOT_KEYS:
        if key not in snapshot:
            reasons.append(f"配置快照缺键（{key}）")
            continue
        if snapshot.get(key) != current_snapshot.get(key):
            reasons.append(
                f"配置快照不一致（{key}：基线={snapshot.get(key)!r}，本次={current_snapshot.get(key)!r}）"
            )

    return (not reasons), reasons


def optimize(
    case: CasePackage,
    scenario: ScenarioPackage,
    solver_opt: dict[str, Any],
    *,
    baseline_result: EvaluationResult | None = None,
    baseline_reference_mode: str = "cache",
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
    flow_scope: str | None = None,
    objective_context_extra: dict[str, Any] | None = None,
) -> OptimizationResult:
    """运行显式布局寻优并返回经阶段 1 权威复核的 Top-N 候选。

    - ``solver_opt``：符合 ``views/solver_opt.schema.json`` 的配置（零 Schema 变更）；
    - ``cancel_event``：在求解轮次 / 迭代步之间响应取消；
    - ``computed_at``：透传给权威评估，用于结果逐位可复现；
    - ``mip_backend``：``"auto" | "gurobi" | "ortools"``，仅在 ``solverMethod == "qap_mip"`` 时生效；
    - ``gurobi_threads``：Gurobi 线程数（默认 ``1`` 保障复现，``0`` 允许全核并行）；
    - ``max_relocation_budget`` / ``max_relocated_count`` / ``relocation_cost_by_role``：阶段 5B-1
      可选搬迁预算上限（金额）、最多搬迁工位数与按工位搬迁费；**三者均以 ``None`` 门控，未传参时
      模型与求解行为逐位不变**；
    - ``flow_scope``：阶段 7A-1 可选物流统计口径；来源未定即在建模前抛
      ``AMBIGUOUS_PR_FT_OVERLAP``（接口层转 422），绝不静默择一；
    - ``baseline_reference_mode``：阶段 7A-1 第六次复审规格 1——``"cache"``（默认）为省算力复用的
      当前方案缓存，走 :func:`_validate_baseline_result` 全量核对；``"corridor_reference"`` 仅由
      Pareto 在含备选走廊子任务中显式传入，跳过布局摘要比较（保留原始未加廊布局作为共同参照）。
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
        flow_scope=flow_scope,
    )

    objective_context = _objective_context(
        model,
        mip_backend=mip_backend,
        max_relocation_budget=max_relocation_budget,
        max_relocated_count=max_relocated_count,
        relocation_cost_by_role=relocation_cost_by_role,
        extra=objective_context_extra,
    )

    # 阶段 7A-1 返修：基线、内层、候选与经济复核使用**同一**来源（模型已解析的口径），
    # 避免「模型用 PR、候选评价仍报来源未定」。
    eval_flow_scope = model.evaluation_flow_scope
    baseline_source = "computed"
    baseline_source_note: str | None = None
    baseline_mismatch_reasons: list[str] = []
    if baseline_result is not None:
        # 阶段 7A-1 第六次复审规格 1：复用预计算基线前走**唯一**校验门禁（身份 / 输入摘要 /
        # 策略与来源 / 经济与日历快照）；任何缺键或不匹配一律拒绝复用并按本次有效来源重算，
        # 绝不把过期输入的差值当作同口径改善（否则零搬迁也会算出虚假年节约）。
        compatible, mismatch_reasons = _validate_baseline_result(
            baseline_result,
            case=case,
            scenario=scenario,
            model=model,
            subjective_mode=subjective_mode,
            mode=baseline_reference_mode,
        )
        if compatible:
            baseline = baseline_result
            baseline_source = "cached"
        else:
            baseline_source = "recomputed"
            baseline_mismatch_reasons = list(mismatch_reasons)
            baseline_source_note = (
                "预计算基线与本次案例 / 情景 / 输入摘要 / 生效口径 / 经济日历不一致，"
                "已按本次有效来源重算：" + "；".join(mismatch_reasons) + "。"
            )
    if baseline_source != "cached":
        baseline = evaluate_scenario(
            case,
            scenario,
            subjective_mode=subjective_mode,
            computed_at=computed_at,
            engine_version=engine_version,
            flow_scope=eval_flow_scope,
            objective_context=objective_context,
        )
    baseline_crossing = mx.compute_crossings(
        baseline.flows,
        model.graph.edges,
        active_flow_types=model.sources.active_physical_flow_types,
        legacy_include_subjective=model.sources.is_legacy_replay,
    )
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
        # 目标依赖集合中的不可达流线（含任何候选都无法连通者）使该候选的得分不可信：
        # 断路方案不得因漏算获得低分而被推荐为最优。
        objective_unreachable = model.objective_dependent_unreachable(assignment)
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
            flow_scope=eval_flow_scope,
            objective_context=objective_context,
        )
        crossing = mx.compute_crossings(
            evaluation.flows,
            model.graph.edges,
            active_flow_types=model.sources.active_physical_flow_types,
            legacy_include_subjective=model.sources.is_legacy_replay,
        )
        relocation = sum(
            model.movable_penalties[role_id] for role_id, option in assignment.items() if option.is_relocated
        )
        # 阶段 7A-1 第四次复审规格 1：候选推荐资格必须同时检查完整回执中的
        # 硬性约束违约（含两个固定工位之间的安全净距/几何冲突）、目标依赖流线不可达
        # 与生效目标所需来源有效性。仅 warning 级预警不阻断推荐。
        ineligible_reasons: list[str] = []
        hard_gate_violations = [
            item for item in evaluation.violations if item.severity == "hard_gate"
        ]
        if hard_gate_violations:
            ineligible_reasons.append(
                f"候选方案存在 {len(hard_gate_violations)} 条硬性约束违约"
                "（含固定工位安全净距或几何冲突），不得作为推荐方案。"
            )
        if objective_unreachable:
            ineligible_reasons.append(
                f"目标依赖的流线中存在 {len(objective_unreachable)} 条不可达流线，"
                "得分不可信，不得作为推荐方案。"
            )
        candidate_summary = evaluation.receipt.get("metricSummary") or {}
        policy = model.objective_policy
        dependent_types = model.objective_dependent_flow_types
        needs_physical_data = bool(dependent_types & set(mp.PHYSICAL_FLOW_TYPES))
        if policy.mode == mp.OBJECTIVE_MODE_NO_VALID_DATA:
            ineligible_reasons.append(
                "生效目标所需的来源没有有效需求（仅 X 意见 / 目标所需来源不存在亦同）："
                "不得以占位零值作为推荐方案。"
            )
        elif needs_physical_data:
            # 只有目标确实依赖物理来源时，物理聚合与请求级来源的有效性才决定资格。
            if str(candidate_summary.get("physicalAggregateStatus") or "") in ("no_valid_data", ""):
                ineligible_reasons.append(
                    "当前有效物流来源下没有有效需求（无有效需求 / 仅 X 意见 / 所选来源不存在）："
                    "不得以占位零值作为推荐方案。"
                )
            model_sources = getattr(model, "sources", None)
            if model_sources is not None and (
                str(getattr(model_sources, "status", "")) == mp.STATUS_NO_VALID_DATA
                or getattr(model_sources, "resolved_scope", None) is None
            ):
                ineligible_reasons.append(
                    "本次请求的物流来源下没有有效需求（所选来源不存在 / 无有效需求 / 仅 X 意见）："
                    "不得以占位零值作为推荐方案。"
                )
        objective = authoritative_objective(
            evaluation,
            crossing,
            relocation_penalty=relocation,
            policy=model.objective_policy,
            sources=model.sources,
        )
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
                is_eligible_for_recommendation=not ineligible_reasons,
                ineligible_reasons=ineligible_reasons,
                unreachable_objective_flows=objective_unreachable,
            )
        )

    # 不可信候选一律排在可信候选之后：断路方案不得因漏算获得低分而成为最优
    candidates.sort(
        key=lambda item: (
            not item.is_eligible_for_recommendation,
            item.objective["score"],
            _state_signature(item.assignment),
        )
    )
    for index, candidate in enumerate(candidates, start=1):
        candidate.rank = index

    cancelled = cancel_event is not None and cancel_event.is_set()
    status = "cancelled" if cancelled else ("completed" if candidates else "infeasible")
    elapsed = time.perf_counter() - started

    warnings = list(model.warnings)
    ineligible_count = sum(1 for item in candidates if not item.is_eligible_for_recommendation)
    if ineligible_count and ineligible_count == len(candidates):
        warnings.append(
            f"全部 {ineligible_count} 个候选均不满足推荐资格"
            "（可能存在硬性约束违约、目标依赖流线不可达或所选来源无有效需求）："
            "本次结果不得作为推荐方案。"
        )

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
        warnings=warnings,
        solver_stats={
            **stats,
            "ineligibleCandidateCount": ineligible_count,
            "hasEligibleCandidate": bool(candidates) and ineligible_count < len(candidates),
            # 阶段 7A-1 第五次复审规格 2：基线来源（cached / recomputed / computed）可审计
            "baselineResultSource": baseline_source,
            "baselineResultNote": baseline_source_note,
            # 阶段 7A-1 第六次复审规格 1：唯一校验门禁的来源标记与逐条不匹配原因
            "baselineSource": baseline_source,
            "baselineReferenceMode": baseline_reference_mode,
            "baselineMismatchReasons": baseline_mismatch_reasons,
        },
        policy_version=mp.POLICY_VERSION,
        logistics_scope={
            "resolvedScope": model.objective_scope,
            "activePhysicalFlowTypes": list(model.sources.active_physical_flow_types),
            "activeSources": dict(model.sources.active_sources),
            "isLegacyReplay": model.sources.is_legacy_replay,
            "requestedScopes": dict(model.sources.requested_scopes),
        },
        objective_policy=model.objective_policy.to_dict(),
    )


def load_solver_opt(scenario: ScenarioPackage) -> dict[str, Any] | None:
    """读取情景自带的 ``views/solver_opt.json``（缺失返回 ``None``）。"""
    return scenario.view("solver_opt")
