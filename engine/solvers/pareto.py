"""预算 ε-约束 Pareto 扫描与备选走廊 0-1 联合寻优（阶段 5B-1 支柱三 + 支柱四）。

本模块把「花多少钱」与「换多少搬运距离」显式做成一条可决策的前沿：

- **预算 ε-约束扫描**：按预算档位逐档求解，每档把「剩余搬迁预算」作为硬约束交给
  :func:`engine.solvers.optimizer.optimize`，从而得到「投入 → 指标」的可比点；
- **备选走廊 0-1 联合寻优**：把「是否开通某条备选走廊」作为 0-1 决策，与工位搬迁共用同一预算池，
  对每个满足 ``len(S) <= max_open_corridors`` 且 ``corridor_cost(S) <= B`` 的子集各求解一次；
- **权威复核**：每个点都来自 ``optimize()`` 返回的候选（其 ``layout`` 已由阶段 1
  ``evaluate_scenario()`` 全量复核），经济性指标一律相对**起点基线**计算；
- **诚实经济性门控**：起点或候选任一方存在不可达流线时，``annualOpexSaving`` 与 ``paybackYears``
  一律置 ``None``；投入为 0 或年节约非正时 ``paybackYears`` 置 ``None``；``investmentIsUnapproved``
  恒为 ``True``（投资额未经审批）。

全部计算为纯内存计算：合并走廊只改内存版 ``layout_2d``，不写磁盘、不写 SQLite。
"""

from __future__ import annotations

import copy
import math
import re
import threading
import time
from dataclasses import dataclass, field
from itertools import combinations
from typing import Any, Sequence

from engine.contracts import validate_view
from engine.parsers.case_loader import CasePackage, ScenarioPackage
from engine.solvers import geometry as geo
from engine.solvers import metrics as mx
from engine.solvers import routing as rt
from engine.solvers.evaluator import ENGINE_VERSION, EvaluationResult, evaluate_scenario
from engine.solvers.optimizer import (
    DEFAULT_MAX_ITERATIONS,
    OptimizationCandidate,
    optimize,
)

#: 备选走廊条数上限（超过即结构化拒绝）
MAX_CANDIDATE_CORRIDORS = 5
#: 用户可显式传入的预算档位上限
MAX_BUDGET_LEVELS = 8
#: 未传档位时的自动档位比例（始终包含 0.0 零投入基准）
DEFAULT_BUDGET_RATIOS: tuple[float, ...] = (0.0, 0.25, 0.5, 0.75, 1.0)
#: 可选 Pareto 指标
PARETO_METRICS: tuple[str, ...] = ("tvdActualPr", "objectiveScore")
#: 走廊允许的运输方式（与 layout_2d Schema 的 TransportMode 枚举一致）
TRANSPORT_MODES: tuple[str, ...] = (
    "manual_cart",
    "pallet_jack",
    "forklift",
    "agv",
    "conveyor",
    "crane",
    "pedestrian",
)
#: 走廊 ID 命名约束（与 web.api.deps.validate_identifier 同口径）
_CORRIDOR_ID_PATTERN = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
#: 走廊端点最小间距（两点不可重合）
_MIN_CORRIDOR_LENGTH_M = 1e-3
#: 走廊越界判定的沿线采样间距
_CORRIDOR_SAMPLE_STEP_M = 0.5

# 走廊校验细分码
CODE_TOO_MANY = "TOO_MANY_CANDIDATE_CORRIDORS"
CODE_DUPLICATE_ID = "DUPLICATE_CORRIDOR_ID"
CODE_DANGLING_NODE = "DANGLING_NODE_REF"
CODE_OUT_OF_BOUNDS = "CORRIDOR_OUT_OF_BOUNDS"
CODE_BLOCKED = "CORRIDOR_BLOCKED_BY_OBSTACLE"
CODE_ATTRIBUTE_INVALID = "CORRIDOR_ATTRIBUTE_INVALID"


class CorridorValidationError(ValueError):
    """备选走廊校验失败（携带结构化 ``issues[]``，接口层转 422）。"""

    def __init__(self, issues: Sequence[dict[str, Any]]):
        self.issues: list[dict[str, Any]] = [dict(item) for item in issues]
        codes = "、".join(sorted({str(item.get("code")) for item in self.issues}))
        super().__init__(f"备选走廊校验失败：{codes}")

    def to_issues(self) -> list[dict[str, Any]]:
        return [dict(item) for item in self.issues]


@dataclass(frozen=True)
class CorridorSpec:
    """规范化后的备选走廊描述（端点已解析为坐标）。"""

    corridor_id: str
    label: str
    from_node_id: str | None
    to_node_id: str | None
    from_point: tuple[float, float]
    to_point: tuple[float, float]
    width_m: float
    cost_multiplier: float
    allowed_modes: tuple[str, ...]
    height_limit_m: float | None
    one_way: bool
    construction_cost: float
    from_label: str | None = None
    to_label: str | None = None

    @property
    def length_m(self) -> float:
        return math.hypot(
            self.to_point[0] - self.from_point[0], self.to_point[1] - self.from_point[1]
        )

    def to_summary(self) -> dict[str, Any]:
        return {
            "corridorId": self.corridor_id,
            "label": self.label,
            "constructionCost": self.construction_cost,
        }


# ---------------------------------------------------------------------------
# 备选走廊校验
# ---------------------------------------------------------------------------


def _issue(code: str, message: str, corridor_id: str | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"code": code, "message": message}
    if corridor_id is not None:
        payload["corridorId"] = corridor_id
    return payload


def _finite_number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _endpoint_label(raw: Any) -> str | None:
    """端点自定义中文标签：仅非空字符串生效，空白或非字符串一律视为未提供。"""
    if not isinstance(raw, dict):
        return None
    value = raw.get("label")
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text or None


def _resolve_endpoint(
    raw: Any,
    nodes: dict[str, tuple[float, float]],
    *,
    side: str,
    corridor_id: str,
    issues: list[dict[str, Any]],
) -> tuple[str | None, tuple[float, float] | None]:
    """解析走廊端点：要么给既有节点 ID，要么给新坐标，二者必居其一。"""
    if not isinstance(raw, dict):
        issues.append(
            _issue(
                CODE_ATTRIBUTE_INVALID,
                f"走廊 {side} 端点必须为对象（含 nodeId 或 x/y）。",
                corridor_id,
            )
        )
        return None, None
    node_id = raw.get("nodeId")
    x = _finite_number(raw.get("x"))
    y = _finite_number(raw.get("y"))
    has_node = node_id is not None and str(node_id) != ""
    has_point = raw.get("x") is not None or raw.get("y") is not None
    if has_node and has_point:
        issues.append(
            _issue(
                CODE_ATTRIBUTE_INVALID,
                f"走廊 {side} 端点只能给 nodeId 或 x/y 二者之一。",
                corridor_id,
            )
        )
        return None, None
    if has_node:
        key = str(node_id)
        if key not in nodes:
            issues.append(
                _issue(
                    CODE_DANGLING_NODE,
                    f"走廊 {side} 端点引用了不存在的通道节点：{key}。",
                    corridor_id,
                )
            )
            return None, None
        return key, nodes[key]
    if not has_point:
        issues.append(
            _issue(
                CODE_ATTRIBUTE_INVALID,
                f"走廊 {side} 端点缺少 nodeId 与 x/y。",
                corridor_id,
            )
        )
        return None, None
    if x is None or y is None:
        issues.append(
            _issue(
                CODE_ATTRIBUTE_INVALID,
                f"走廊 {side} 端点坐标必须为有限数值。",
                corridor_id,
            )
        )
        return None, None
    return None, (x, y)


def _segment_inside_floor(
    start: tuple[float, float], end: tuple[float, float], floor: Sequence[geo.Point]
) -> bool:
    """线段是否完全位于厂房内（端点 + 中点 + 沿线密集采样 + 无严格内点穿越）。"""
    for point in (start, end, ((start[0] + end[0]) / 2.0, (start[1] + end[1]) / 2.0)):
        if not geo.point_in_polygon(point, floor, include_boundary=True):
            return False
    length = math.hypot(end[0] - start[0], end[1] - start[1])
    samples = max(2, int(math.ceil(length / _CORRIDOR_SAMPLE_STEP_M)))
    for index in range(samples + 1):
        ratio = index / samples
        point = (start[0] + (end[0] - start[0]) * ratio, start[1] + (end[1] - start[1]) * ratio)
        if not geo.point_in_polygon(point, floor, include_boundary=True):
            return False
    # 严格内点相交（真穿越）判定：凹 L 型厂房下可拦截「端点在内但中途穿出缺口」的走廊
    n_floor = len(floor)
    for index in range(n_floor):
        c, d = floor[index], floor[(index + 1) % n_floor]
        o1 = _orient(start, end, c)
        o2 = _orient(start, end, d)
        o3 = _orient(c, d, start)
        o4 = _orient(c, d, end)
        if ((o1 > geo.EPS and o2 < -geo.EPS) or (o1 < -geo.EPS and o2 > geo.EPS)) and (
            (o3 > geo.EPS and o4 < -geo.EPS) or (o3 < -geo.EPS and o4 > geo.EPS)
        ):
            return False
    return True


def _orient(a: geo.Point, b: geo.Point, c: geo.Point) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def validate_candidate_corridors(
    case: CasePackage,
    scenario: ScenarioPackage,
    corridors: Sequence[dict[str, Any]],
    *,
    layout_override: dict[str, Any] | None = None,
) -> list[CorridorSpec]:
    """校验备选走廊并返回规范化描述；任何不合法项抛 :class:`CorridorValidationError`。

    校验项：条数上限、ID 命名与重名、属性合法性、端点形式与悬空引用、两点不重合、
    完全位于厂房内（含凹多边形穿角）、不穿越 ``blocksRouting`` 障碍。
    """
    layout = layout_override if layout_override is not None else scenario.layout
    nodes = rt.build_nodes(layout)
    floor = geo.to_points(layout["floorBoundary"])
    blocking = rt.blocking_obstacles(layout)
    existing_edge_ids = {
        str(edge["edgeId"]) for edge in layout.get("aisleGraph", {}).get("edges", [])
    }
    obstacle_names = {
        str(item.get("obstacleId")): str(item.get("displayName") or item.get("obstacleId"))
        for item in layout.get("obstacles", [])
    }

    issues: list[dict[str, Any]] = []
    if len(corridors) > MAX_CANDIDATE_CORRIDORS:
        issues.append(
            _issue(
                CODE_TOO_MANY,
                f"备选走廊最多 {MAX_CANDIDATE_CORRIDORS} 条，收到 {len(corridors)} 条。",
            )
        )

    specs: list[CorridorSpec] = []
    seen_ids: set[str] = set()
    for raw in corridors:
        if not isinstance(raw, dict):
            issues.append(_issue(CODE_ATTRIBUTE_INVALID, "备选走廊必须为对象。"))
            continue
        corridor_id = str(raw.get("corridorId") or "")
        if not _CORRIDOR_ID_PATTERN.match(corridor_id):
            issues.append(
                _issue(
                    CODE_ATTRIBUTE_INVALID,
                    "走廊 ID 只能由字母、数字、下划线与连字符组成，长度 1~64。",
                    corridor_id or None,
                )
            )
            continue
        if corridor_id in seen_ids or corridor_id in existing_edge_ids:
            issues.append(
                _issue(
                    CODE_DUPLICATE_ID,
                    f"走廊 ID 与既有通道边或其他备选走廊重名：{corridor_id}。",
                    corridor_id,
                )
            )
            continue
        seen_ids.add(corridor_id)

        label = str(raw.get("label") or "").strip()
        if not label:
            issues.append(_issue(CODE_ATTRIBUTE_INVALID, "走廊中文名称不能为空。", corridor_id))
        width = _finite_number(raw.get("widthM"))
        if width is None or width <= 0:
            issues.append(
                _issue(CODE_ATTRIBUTE_INVALID, "走廊宽度必须为大于 0 的有限数值。", corridor_id)
            )
        multiplier = _finite_number(raw.get("costMultiplier", 1.0))
        if multiplier is None or multiplier <= 0:
            issues.append(
                _issue(
                    CODE_ATTRIBUTE_INVALID,
                    "走廊成本系数必须为大于 0 的有限数值。",
                    corridor_id,
                )
            )
        modes_raw = raw.get("allowedModes")
        modes = tuple(str(item) for item in (modes_raw or []))
        if not modes or any(item not in TRANSPORT_MODES for item in modes):
            issues.append(
                _issue(
                    CODE_ATTRIBUTE_INVALID,
                    f"走廊允许通行方式必须为 {list(TRANSPORT_MODES)} 的非空子集。",
                    corridor_id,
                )
            )
        height_raw = raw.get("heightLimitM")
        height_limit: float | None = None
        if height_raw is not None:
            height_limit = _finite_number(height_raw)
            if height_limit is None or height_limit <= 0:
                issues.append(
                    _issue(
                        CODE_ATTRIBUTE_INVALID,
                        "走廊限高必须为大于 0 的有限数值（或省略表示不限高）。",
                        corridor_id,
                    )
                )
        cost = _finite_number(raw.get("constructionCost"))
        if cost is None or cost < 0:
            issues.append(
                _issue(
                    CODE_ATTRIBUTE_INVALID,
                    "走廊建设成本必须为不小于 0 的有限数值。",
                    corridor_id,
                )
            )
        one_way = bool(raw.get("oneWay", False))

        from_node, from_point = _resolve_endpoint(
            raw.get("fromNode"), nodes, side="起点", corridor_id=corridor_id, issues=issues
        )
        to_node, to_point = _resolve_endpoint(
            raw.get("toNode"), nodes, side="终点", corridor_id=corridor_id, issues=issues
        )
        from_label = _endpoint_label(raw.get("fromNode"))
        to_label = _endpoint_label(raw.get("toNode"))
        if from_point is None or to_point is None:
            continue
        length = math.hypot(to_point[0] - from_point[0], to_point[1] - from_point[1])
        if length <= _MIN_CORRIDOR_LENGTH_M:
            issues.append(
                _issue(
                    CODE_ATTRIBUTE_INVALID,
                    f"走廊两端点不可重合（当前间距 {length:.4f} m）。",
                    corridor_id,
                )
            )
            continue
        if not _segment_inside_floor(from_point, to_point, floor):
            issues.append(
                _issue(
                    CODE_OUT_OF_BOUNDS,
                    "走廊未完全位于厂房边界内。",
                    corridor_id,
                )
            )
        for obstacle_id, polygon in blocking:
            if geo.segment_intersects_polygon(from_point, to_point, polygon):
                issues.append(
                    _issue(
                        CODE_BLOCKED,
                        f"走廊穿越了阻断通行的墙体或障碍："
                        f"{obstacle_names.get(str(obstacle_id), str(obstacle_id))}。",
                        corridor_id,
                    )
                )
                break
        if width is None or multiplier is None or cost is None or not label or not modes:
            continue
        specs.append(
            CorridorSpec(
                corridor_id=corridor_id,
                label=label,
                from_node_id=from_node,
                to_node_id=to_node,
                from_point=from_point,
                to_point=to_point,
                width_m=float(width),
                cost_multiplier=float(multiplier),
                allowed_modes=modes,
                height_limit_m=height_limit,
                one_way=one_way,
                construction_cost=float(cost),
                from_label=from_label,
                to_label=to_label,
            )
        )

    if issues:
        raise CorridorValidationError(issues)
    return specs


# ---------------------------------------------------------------------------
# 备选走廊合并（内存版 layout_2d）
# ---------------------------------------------------------------------------


def apply_corridor_subset(
    case: CasePackage,
    base_layout: dict[str, Any],
    corridors: Sequence[CorridorSpec],
) -> dict[str, Any]:
    """把开启的走廊子集合并进起点平面，返回内存版 ``layout_2d``（深拷贝，不改入参）。

    新坐标端点一律新建确定性节点 ``n-corr-<corridorId>-from`` / ``-to``（撞名加序号）；
    多条新走廊共享四舍五入到 3 位小数的坐标时复用同一节点 ID；端点提供非空自定义 ``label``
    时使用该中文名，否则回退 ``<走廊名>起点`` / ``<走廊名>终点``。
    """
    layout = copy.deepcopy(base_layout)
    graph = layout.setdefault("aisleGraph", {})
    nodes: list[dict[str, Any]] = list(graph.get("nodes", []))
    edges: list[dict[str, Any]] = list(graph.get("edges", []))
    existing_ids = {str(node["nodeId"]) for node in nodes}
    coord_to_new_id: dict[tuple[float, float], str] = {}

    def _resolve_node(spec: CorridorSpec, *, is_from: bool) -> str:
        declared = spec.from_node_id if is_from else spec.to_node_id
        if declared is not None:
            return declared
        point = spec.from_point if is_from else spec.to_point
        key = (round(point[0], 3), round(point[1], 3))
        cached = coord_to_new_id.get(key)
        if cached is not None:
            return cached
        suffix = "from" if is_from else "to"
        base = f"n-corr-{spec.corridor_id}-{suffix}"
        node_id = base
        index = 2
        while node_id in existing_ids:
            node_id = f"{base}-{index}"
            index += 1
        existing_ids.add(node_id)
        custom_label = spec.from_label if is_from else spec.to_label
        nodes.append(
            {
                "nodeId": node_id,
                "label": custom_label or f"{spec.label}{'起点' if is_from else '终点'}",
                "nodeType": "waypoint",
                "x": float(point[0]),
                "y": float(point[1]),
            }
        )
        coord_to_new_id[key] = node_id
        return node_id

    for spec in corridors:
        from_node = _resolve_node(spec, is_from=True)
        to_node = _resolve_node(spec, is_from=False)
        edge: dict[str, Any] = {
            "edgeId": spec.corridor_id,
            "label": spec.label,
            "fromNodeId": from_node,
            "toNodeId": to_node,
            "lengthM": round(spec.length_m, 4),
            "widthM": spec.width_m,
            "allowedModes": list(spec.allowed_modes),
            "oneWay": spec.one_way,
            "costMultiplier": spec.cost_multiplier,
        }
        if spec.height_limit_m is not None:
            edge["heightLimitM"] = spec.height_limit_m
        edges.append(edge)

    graph["nodes"] = nodes
    graph["edges"] = edges

    schema_issues = validate_view(layout, "layout_2d", case.anchors)
    if schema_issues:
        raise CorridorValidationError(
            [
                _issue(
                    CODE_ATTRIBUTE_INVALID,
                    "合并备选走廊后的平面未通过 layout_2d Schema 校验："
                    + "；".join(str(getattr(item, "message", item)) for item in schema_issues),
                )
            ]
        )
    return layout


# ---------------------------------------------------------------------------
# Pareto 数据结构
# ---------------------------------------------------------------------------


@dataclass
class ParetoPoint:
    """单个预算档位 / 走廊子集下的最优解及其投入与经济性。"""

    budget_level: float
    relocation_investment: float
    corridor_investment: float
    total_investment: float
    metric_name: str
    metric_value: float
    relocated_role_ids: list[str]
    opened_corridors: list[dict[str, Any]]
    candidate: OptimizationCandidate
    annual_opex_saving: float | None
    payback_years: float | None
    investment_is_unapproved: bool = True
    frontier_rank: int | None = None
    role_label: str | None = None
    role_label_secondary: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload = self.candidate.to_dict()
        payload.update(
            {
                "frontierRank": self.frontier_rank,
                "roleLabel": self.role_label,
                "roleLabelSecondary": self.role_label_secondary,
                "budgetLevel": self.budget_level,
                "relocationInvestment": self.relocation_investment,
                "corridorInvestment": self.corridor_investment,
                "totalInvestment": self.total_investment,
                "metricName": self.metric_name,
                "metricValue": self.metric_value,
                "relocatedRoleIds": list(self.relocated_role_ids),
                "openedCorridors": [dict(item) for item in self.opened_corridors],
                "annualOpexSaving": self.annual_opex_saving,
                "paybackYears": self.payback_years,
                "investmentIsUnapproved": self.investment_is_unapproved,
            }
        )
        return payload


@dataclass
class ParetoResult:
    """一次 Pareto 联合寻优的完整结果（可直接序列化入库）。"""

    case_id: str
    scenario_id: str
    solver_method: str
    status: str  # completed | infeasible | cancelled
    elapsed_sec: float
    pareto_metric: str
    max_open_corridors: int
    max_investment: float
    budget_levels: list[float]
    baseline: dict[str, Any] = field(default_factory=dict)
    frontier: list[ParetoPoint] = field(default_factory=list)
    all_points: list[ParetoPoint] = field(default_factory=list)
    corridor_summaries: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    solver_stats: dict[str, Any] = field(default_factory=dict)
    investment_is_unapproved: bool = True

    @property
    def candidates(self) -> list[ParetoPoint]:
        """前沿候选（供 ``#19/#20/#21`` 复用的标准候选列表）。"""
        return self.frontier

    def to_dict(self) -> dict[str, Any]:
        return {
            "caseId": self.case_id,
            "scenarioId": self.scenario_id,
            "solverMethod": self.solver_method,
            "status": self.status,
            "elapsedSec": round(self.elapsed_sec, 6),
            "paretoMetric": self.pareto_metric,
            "maxOpenCorridors": self.max_open_corridors,
            "maxInvestment": self.max_investment,
            "budgetLevels": list(self.budget_levels),
            "baseline": self.baseline,
            "paretoFrontier": [point.to_dict() for point in self.frontier],
            "allBudgetPoints": [point.to_dict() for point in self.all_points],
            "corridorSummaries": [dict(item) for item in self.corridor_summaries],
            "investmentIsUnapproved": self.investment_is_unapproved,
            "candidates": [point.to_dict() for point in self.frontier],
            "warnings": list(self.warnings),
            "solverStats": dict(self.solver_stats),
        }


# ---------------------------------------------------------------------------
# 预算档位与子集枚举
# ---------------------------------------------------------------------------


def _resolve_budget_levels(
    budget_levels: Sequence[float] | None, max_investment: float
) -> list[float]:
    """校验或自动生成预算档位（去重升序，始终包含 0.0）。"""
    if budget_levels is None:
        raw = [round(max_investment * ratio, 2) for ratio in DEFAULT_BUDGET_RATIOS]
    else:
        if len(budget_levels) == 0:
            raise ValueError("budget_levels 不能为空。")
        if len(budget_levels) > MAX_BUDGET_LEVELS:
            raise ValueError(f"budget_levels 最多 {MAX_BUDGET_LEVELS} 档，收到 {len(budget_levels)} 档。")
        raw = []
        for item in budget_levels:
            value = _finite_number(item)
            if value is None or value < 0:
                raise ValueError(f"budget_levels 每档必须为不小于 0 的有限数值，收到：{item!r}")
            raw.append(round(value, 2))
    levels = sorted({round(float(value), 2) for value in raw})
    if 0.0 not in levels:
        levels.insert(0, 0.0)
    return levels


def _corridor_subsets(
    corridors: Sequence[CorridorSpec], max_open: int, budget: float
) -> list[tuple[CorridorSpec, ...]]:
    """满足条数上限与预算剪枝的走廊子集（含空集）。"""
    subsets: list[tuple[CorridorSpec, ...]] = [()]
    for size in range(1, min(int(max_open), len(corridors)) + 1):
        for combo in combinations(corridors, size):
            if sum(item.construction_cost for item in combo) <= budget + 1e-6:
                subsets.append(combo)
    return subsets


def _metric_value(candidate: OptimizationCandidate, metric: str) -> float:
    if metric == "objectiveScore":
        return float(candidate.objective["score"])
    return float(candidate.evaluation.receipt["metrics"]["tvdActualPr"])


def _economics(
    baseline: EvaluationResult, candidate: OptimizationCandidate, total_investment: float
) -> tuple[float | None, float | None]:
    """相对起点基线的年节约与静态回收期（含不可达门控）。"""
    base_complete = len(baseline.receipt["unreachableFlows"]) == 0
    cand_complete = len(candidate.evaluation.receipt["unreachableFlows"]) == 0
    if not (base_complete and cand_complete):
        return None, None
    base_opex = float(baseline.receipt["metrics"]["annualOpex"])
    cand_opex = float(candidate.evaluation.receipt["metrics"]["annualOpex"])
    saving = base_opex - cand_opex
    if total_investment <= 0 or saving <= 0:
        return saving, None
    return saving, mx.payback_years(total_investment, base_opex, cand_opex)


def _assign_role_labels(frontier: Sequence[ParetoPoint]) -> None:
    """为前沿点分配纯中文业务角色标签。"""
    non_zero = [point for point in frontier if point.total_investment > 0]
    quick: ParetoPoint | None = None
    valid = [point for point in non_zero if point.payback_years is not None]
    if valid:
        quick = min(
            valid,
            key=lambda point: (float(point.payback_years), point.total_investment),
        )
    tail = non_zero[-1] if non_zero else None
    for point in frontier:
        point.role_label_secondary = None
        if point.total_investment <= 0:
            point.role_label = "现状零投入"
        elif quick is not None and point is quick and tail is not None and point is tail:
            point.role_label = "低投入快回本"
            point.role_label_secondary = "最优改造方案"
        elif quick is not None and point is quick:
            point.role_label = "低投入快回本"
        elif tail is not None and point is tail:
            point.role_label = "极低搬运距离"
        else:
            point.role_label = "综合平衡"


def _corridor_summaries(
    corridors: Sequence[CorridorSpec], frontier: Sequence[ParetoPoint]
) -> list[dict[str, Any]]:
    """每条备选走廊在前沿中被选中的次数与最低开启投入。"""
    summaries: list[dict[str, Any]] = []
    for spec in corridors:
        hits = [
            point
            for point in frontier
            if any(item["corridorId"] == spec.corridor_id for item in point.opened_corridors)
        ]
        summaries.append(
            {
                "corridorId": spec.corridor_id,
                "label": spec.label,
                "constructionCost": spec.construction_cost,
                "frontierCount": len(hits),
                "minOpenBudget": (
                    min(point.total_investment for point in hits) if hits else None
                ),
            }
        )
    return summaries


# ---------------------------------------------------------------------------
# 对外主入口
# ---------------------------------------------------------------------------


def optimize_pareto(
    case: CasePackage,
    scenario: ScenarioPackage,
    solver_opt: dict[str, Any],
    *,
    budget_levels: Sequence[float] | None = None,
    max_open_corridors: int = 1,
    candidate_corridors: Sequence[dict[str, Any]] = (),
    relocation_cost_by_role: dict[str, float] | None = None,
    max_relocated_count: int | None = None,
    pareto_metric: str = "tvdActualPr",
    cancel_event: threading.Event | None = None,
    subjective_mode: str | None = None,
    computed_at: str | None = None,
    engine_version: str = ENGINE_VERSION,
    max_iterations: int = DEFAULT_MAX_ITERATIONS,
    mip_backend: str = "auto",
    gurobi_threads: int = 1,
) -> ParetoResult:
    """预算 ε-约束 Pareto 扫描 + 备选走廊 0-1 联合寻优。

    - ``budget_levels``：显式档位（最多 8 档、全 ``>= 0``）；缺省按
      ``[0, 0.25, 0.5, 0.75, 1.0] * max_investment`` 自动生成并始终包含 0；
    - ``max_open_corridors``：最多同时开启的备选走廊条数（``>= 0``）；
    - ``candidate_corridors``：备选走廊原始描述（先经 :func:`validate_candidate_corridors` 校验）；
    - ``relocation_cost_by_role``：按工位搬迁费，未提供时回退 ``solver_opt.movableRoles[].relocationPenalty``；
    - ``pareto_metric``：``"tvdActualPr"``（默认）或 ``"objectiveScore"``；
    - 共享时间上限取 ``solver_opt["timeLimitSec"]``，单次子求解保底 ``>= 1.0 s``；
    - ``cancel_event``：每次子求解前检查，取消后停止扫描并标记 ``cancelled``。
    """
    started = time.perf_counter()
    if pareto_metric not in PARETO_METRICS:
        raise ValueError(f"pareto_metric 仅支持 {list(PARETO_METRICS)}，收到：{pareto_metric!r}")
    max_open = int(max_open_corridors)
    if max_open < 0:
        raise ValueError(f"max_open_corridors 不能为负数，收到：{max_open_corridors!r}")

    specs = validate_candidate_corridors(case, scenario, candidate_corridors)

    movable_order = [str(item["targetRef"]["id"]) for item in solver_opt["movableRoles"]]
    penalties = {
        str(item["targetRef"]["id"]): float(item.get("relocationPenalty", 0.0) or 0.0)
        for item in solver_opt["movableRoles"]
    }
    cost_overrides = {str(key): float(value) for key, value in dict(relocation_cost_by_role or {}).items()}
    costs = {role_id: cost_overrides.get(role_id, penalties.get(role_id, 0.0)) for role_id in movable_order}

    corridor_cap = sorted((spec.construction_cost for spec in specs), reverse=True)[:max_open]
    max_investment = float(sum(costs.values()) + sum(corridor_cap))
    levels = _resolve_budget_levels(budget_levels, max_investment)

    baseline = evaluate_scenario(
        case,
        scenario,
        subjective_mode=subjective_mode,
        computed_at=computed_at,
        engine_version=engine_version,
    )
    base_crossing = mx.compute_crossings(baseline.flows, rt.build_edges(scenario.layout))

    total_time_limit = float(solver_opt["timeLimitSec"])
    deadline = started + max(1.0, total_time_limit)

    warnings: list[str] = []
    all_points: list[ParetoPoint] = []
    sub_stats: list[dict[str, Any]] = []
    cancelled = False
    time_exhausted = False

    for level in levels:
        subsets = _corridor_subsets(specs, max_open, level)
        best_point: ParetoPoint | None = None
        for subset in subsets:
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                break
            remaining = deadline - time.perf_counter()
            if remaining <= 0:
                time_exhausted = True
                break
            corridor_cost = float(sum(item.construction_cost for item in subset))
            merged_layout = (
                apply_corridor_subset(case, scenario.layout, subset)
                if subset
                else scenario.layout
            )
            sub_scenario = (
                ScenarioPackage(
                    scenario_id=scenario.scenario_id,
                    scenario_dir=scenario.scenario_dir,
                    meta=scenario.meta,
                    views={**scenario.views, "layout_2d": merged_layout},
                    view_paths=dict(scenario.view_paths),
                )
                if subset
                else scenario
            )
            sub_solver_opt = dict(solver_opt)
            sub_solver_opt["topN"] = 1
            sub_solver_opt["timeLimitSec"] = max(1, int(math.ceil(remaining)))
            sub_result = optimize(
                case,
                sub_scenario,
                sub_solver_opt,
                baseline_result=baseline,
                cancel_event=cancel_event,
                subjective_mode=subjective_mode,
                computed_at=computed_at,
                engine_version=engine_version,
                max_iterations=max_iterations,
                mip_backend=mip_backend,
                gurobi_threads=gurobi_threads,
                max_relocation_budget=max(0.0, level - corridor_cost),
                max_relocated_count=max_relocated_count,
                relocation_cost_by_role=costs,
            )
            sub_stats.append(
                {
                    "budgetLevel": level,
                    "corridorIds": [item.corridor_id for item in subset],
                    "status": sub_result.status,
                    "backend": sub_result.solver_stats.get("backend"),
                    "elapsedSec": round(sub_result.elapsed_sec, 6),
                }
            )
            if not sub_result.candidates:
                continue
            candidate = sub_result.candidates[0]
            value = _metric_value(candidate, pareto_metric)
            relocation_investment = float(
                sum(
                    costs[role_id]
                    for role_id, option in candidate.assignment.items()
                    if option.is_relocated
                )
            )
            total_investment = relocation_investment + corridor_cost
            saving, payback = _economics(baseline, candidate, total_investment)
            point = ParetoPoint(
                budget_level=level,
                relocation_investment=relocation_investment,
                corridor_investment=corridor_cost,
                total_investment=total_investment,
                metric_name=pareto_metric,
                metric_value=value,
                relocated_role_ids=sorted(
                    role_id
                    for role_id, option in candidate.assignment.items()
                    if option.is_relocated
                ),
                opened_corridors=[item.to_summary() for item in subset],
                candidate=candidate,
                annual_opex_saving=saving,
                payback_years=payback,
            )
            if best_point is None or point.metric_value < best_point.metric_value - 1e-9:
                best_point = point
        if best_point is not None:
            all_points.append(best_point)
        if cancelled or time_exhausted:
            break

    if cancelled:
        warnings.append("任务在扫描过程中被取消，前沿可能不完整。")
    elif time_exhausted:
        warnings.append("共享时间上限已用尽，剩余预算档位未评估，前沿可能不完整。")

    # 严格非支配过滤：随投入递增，指标必须严格改善
    ordered = sorted(
        all_points, key=lambda point: (round(point.total_investment, 2), round(point.metric_value, 6))
    )
    frontier: list[ParetoPoint] = []
    best_so_far: float | None = None
    for point in ordered:
        if best_so_far is None or point.metric_value < best_so_far - 1e-6:
            frontier.append(point)
            best_so_far = point.metric_value
    for index, point in enumerate(frontier, start=1):
        point.frontier_rank = index
        point.candidate.rank = index
    _assign_role_labels(frontier)

    status = "cancelled" if cancelled else ("completed" if frontier else "infeasible")
    elapsed = time.perf_counter() - started
    return ParetoResult(
        case_id=case.case_id,
        scenario_id=scenario.scenario_id,
        solver_method=str(solver_opt["solverMethod"]),
        status=status,
        elapsed_sec=elapsed,
        pareto_metric=pareto_metric,
        max_open_corridors=max_open,
        max_investment=max_investment,
        budget_levels=levels,
        baseline={
            "receiptId": baseline.receipt["receiptId"],
            "metrics": baseline.receipt["metrics"],
            "kpiCounts": {
                "hardGateViolations": sum(
                    1 for item in baseline.violations if item.severity == "hard_gate"
                ),
                "warningViolations": sum(
                    1 for item in baseline.violations if item.severity != "hard_gate"
                ),
                "unreachableFlows": len(baseline.receipt["unreachableFlows"]),
            },
            "crossingSummary": base_crossing["summary"],
        },
        frontier=frontier,
        all_points=all_points,
        corridor_summaries=_corridor_summaries(specs, frontier),
        warnings=warnings,
        solver_stats={
            "jobKind": "pareto",
            "paretoMetric": pareto_metric,
            "subSolves": sub_stats,
            "subSolveCount": len(sub_stats),
        },
    )


__all__ = [
    "CODE_ATTRIBUTE_INVALID",
    "CODE_BLOCKED",
    "CODE_DANGLING_NODE",
    "CODE_DUPLICATE_ID",
    "CODE_OUT_OF_BOUNDS",
    "CODE_TOO_MANY",
    "DEFAULT_BUDGET_RATIOS",
    "MAX_BUDGET_LEVELS",
    "MAX_CANDIDATE_CORRIDORS",
    "PARETO_METRICS",
    "TRANSPORT_MODES",
    "CorridorSpec",
    "CorridorValidationError",
    "ParetoPoint",
    "ParetoResult",
    "apply_corridor_subset",
    "optimize_pareto",
    "validate_candidate_corridors",
]
