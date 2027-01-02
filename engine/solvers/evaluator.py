"""情景评估编排器：几何校验 → 自动寻路 → 全量指标 → 分视图回执。

输入为 :class:`engine.parsers.case_loader.CasePackage` 与某个情景，输出
:class:`EvaluationResult`（内含已通过 ``calculation_receipt`` Schema 校验的回执字典，
以及逐流线明细供报表与回归测试使用）。引擎不硬编码任何具体案例数据。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from engine.contracts import (
    ContractViolationError,
    compute_input_hashes,
    sha256_bytes,
    validate_receipt,
)
from engine.parsers.case_loader import CasePackage, ScenarioPackage, resolve_effective_demand
from engine.solvers import geometry as geo
from engine.solvers import metric_policy as mp
from engine.solvers import metrics as mx
from engine.solvers import routing as rt

ENGINE_VERSION = "0.1.0"

AREA_EPS = 1e-6
DIST_EPS = 1e-9

#: 指标口径状态（``metricSummary.physicalAggregateStatus``）
AGGREGATE_OK = "ok"
AGGREGATE_AMBIGUOUS_PR_FT = "ambiguous_pr_ft"
AGGREGATE_SUBJECTIVE_ONLY = "subjective_only"
AGGREGATE_NO_VALID_DATA = "no_valid_data"
AGGREGATE_INCOMPLETE_PERIOD_CONVERSION = "incomplete_period_conversion"
AGGREGATE_PARTIAL_UNREACHABLE = "partial_unreachable"


@dataclass
class FlowEvaluation:
    flow_id: str
    flow_code: str
    display_name: str
    flow_type: str
    flow_category: str
    intensity: float
    from_role_id: str
    to_role_id: str
    from_role_name: str
    to_role_name: str
    equipment_id: str | None
    equipment_name: str | None
    transport_mode: str
    euclid_distance_m: float
    reachable: bool
    actual_distance_m: float | None = None
    trip_time_sec: float | None = None
    node_path: list[str] = field(default_factory=list)
    edge_path: list[str] = field(default_factory=list)
    access_start_m: float | None = None
    access_end_m: float | None = None
    reason_code: str | None = None
    detail: str = ""
    source_refs: list[dict[str, str]] = field(default_factory=list)

    @property
    def euclid_contribution(self) -> float:
        return self.intensity * self.euclid_distance_m

    @property
    def actual_contribution(self) -> float:
        return self.intensity * (self.actual_distance_m or 0.0)


@dataclass
class ViolationDetail:
    violation_type: str
    severity: str
    measured_value_m: float
    required_value_m: float
    message: str
    affected_roles: list[dict[str, str]] = field(default_factory=list)
    rule_id: str | None = None


@dataclass
class EvaluationResult:
    case_id: str
    scenario_id: str
    receipt: dict[str, Any]
    flows: list[FlowEvaluation]
    aggregates: list[mx.AggregateFlow]
    violations: list[ViolationDetail]
    warnings: list[str]
    input_hashes: dict[str, str | None]
    #: 通道段流量负荷与工位搬运强度汇总（不进冻结回执，供热力图与报表使用）
    edge_loads: list[mx.EdgeLoad] = field(default_factory=list)
    heatmap_summary: list[mx.StationIntensity] = field(default_factory=list)


# ---------------------------------------------------------------------------
# 几何与违约检查
# ---------------------------------------------------------------------------


def _role_name(roles: dict[str, dict[str, Any]], role_id: str) -> str:
    role = roles.get(role_id)
    return str(role.get("displayName", role_id)) if role else role_id


def _evaluate_violations(
    anchors: dict[str, Any],
    layout: dict[str, Any],
    placements: list[dict[str, Any]],
    world_polys: dict[str, list[geo.Point]],
    warnings: list[str],
) -> list[ViolationDetail]:
    violations: list[ViolationDetail] = []
    roles = {r["id"]: r for r in anchors.get("manufacturingRoles", [])}
    floor = geo.to_points(layout["floorBoundary"])

    def ref_of(placement: dict[str, Any]) -> dict[str, str]:
        t = placement["targetRef"]
        return {"kind": str(t["kind"]), "id": str(t["id"]), "revision": str(t["revision"])}

    def role_id_of(placement: dict[str, Any]) -> str:
        return str(placement["targetRef"]["id"])

    # 1) 工位重叠
    for i in range(len(placements)):
        for j in range(i + 1, len(placements)):
            a, b = placements[i], placements[j]
            pa, pb = world_polys[role_id_of(a)], world_polys[role_id_of(b)]
            area = geo.polygon_intersection_area(pa, pb)
            if area > AREA_EPS:
                na, nb = _role_name(roles, role_id_of(a)), _role_name(roles, role_id_of(b))
                violations.append(
                    ViolationDetail(
                        violation_type="STATION_OVERLAP",
                        severity="hard_gate",
                        measured_value_m=area,
                        required_value_m=0.0,
                        message=f"“{na}”与“{nb}”外轮廓重叠，重叠面积 {area:.2f} 平方米。",
                        affected_roles=[ref_of(a), ref_of(b)],
                        rule_id=None,
                    )
                )

    # 2) 越出厂房边界
    for p in placements:
        poly = world_polys[role_id_of(p)]
        if not geo.polygon_inside(poly, floor):
            depth = geo.polygon_outside_depth(poly, floor)
            name = _role_name(roles, role_id_of(p))
            violations.append(
                ViolationDetail(
                    violation_type="OUT_OF_BOUNDS",
                    severity="hard_gate",
                    measured_value_m=max(depth, 1e-6),
                    required_value_m=0.0,
                    message=f"“{name}”外轮廓超出厂房边界（最远越界约 {depth:.2f} 米）。",
                    affected_roles=[ref_of(p)],
                )
            )

    # 3) 与障碍物碰撞
    for p in placements:
        poly = world_polys[role_id_of(p)]
        for obs in layout.get("obstacles", []):
            obs_poly = geo.to_points(obs["polygon"])
            area = geo.polygon_intersection_area(poly, obs_poly)
            if area > AREA_EPS:
                name = _role_name(roles, role_id_of(p))
                obs_name = str(obs.get("displayName", obs.get("obstacleId")))
                violations.append(
                    ViolationDetail(
                        violation_type="OBSTACLE_COLLISION",
                        severity="hard_gate",
                        measured_value_m=area,
                        required_value_m=0.0,
                        message=f"“{name}”与障碍“{obs_name}”发生碰撞，重叠面积 {area:.2f} 平方米。",
                        affected_roles=[ref_of(p)],
                    )
                )

    # 4) 空间与安全净距规则（阶段 7A-1：统一经生效规则读取入口，停用规则保留在台账但不参与判定）
    placement_by_role = {role_id_of(p): p for p in placements}
    for rule in mp.iter_effective_spatial_rules(anchors):
        role_a = str(rule["roleARef"]["id"])
        role_b = str(rule["roleBRef"]["id"])
        if role_a not in placement_by_role or role_b not in placement_by_role:
            warnings.append(f"规则 {rule['id']} 的目标槽位未在平面图中放置，已跳过净距校验。")
            continue
        pa, pb = world_polys[role_a], world_polys[role_b]
        basis = rule.get("distanceBasis", "edge_to_edge")
        distance = geo.polygon_edge_distance(pa, pb) if basis == "edge_to_edge" else geo.polygon_center_distance(pa, pb)
        min_d = float(rule.get("minDistanceM", 0.0))
        max_d = rule.get("maxDistanceM")
        ref_a = {"kind": "ManufacturingRole", "id": role_a, "revision": str(rule["roleARef"]["revision"])}
        ref_b = {"kind": "ManufacturingRole", "id": role_b, "revision": str(rule["roleBRef"]["revision"])}
        if distance + DIST_EPS < min_d:
            violations.append(
                ViolationDetail(
                    violation_type="MIN_DISTANCE_VIOLATION",
                    severity=str(rule["severity"]),
                    measured_value_m=distance,
                    required_value_m=min_d,
                    message=f"{rule.get('displayName', rule['id'])}：实测净距 {distance:.4f} 米，低于要求 {min_d:.2f} 米。",
                    affected_roles=[ref_a, ref_b],
                    rule_id=str(rule["id"]),
                )
            )
        elif max_d is not None and distance - DIST_EPS > float(max_d):
            violations.append(
                ViolationDetail(
                    violation_type="MIN_DISTANCE_VIOLATION",
                    severity=str(rule["severity"]),
                    measured_value_m=distance,
                    required_value_m=float(max_d),
                    message=f"{rule.get('displayName', rule['id'])}：实测净距 {distance:.4f} 米，超过上限 {float(max_d):.2f} 米。",
                    affected_roles=[ref_a, ref_b],
                    rule_id=str(rule["id"]),
                )
            )
    return violations


def _violation_explanation(v: ViolationDetail, anchors: dict[str, Any]) -> dict[str, str]:
    """生成三段式中文业务说明；净距类规则优先使用规则自带说明。"""
    rules = {r["id"]: r for r in anchors.get("spatialConstraintRules", [])}
    if v.violation_type == "MIN_DISTANCE_VIOLATION" and v.rule_id in rules:
        be = rules[v.rule_id].get("businessExplanation")
        if be:
            return {
                "trigger": str(be["trigger"]),
                "systemAction": str(be["systemAction"]),
                "shopfloorHandling": str(be["shopfloorHandling"]),
            }
    if v.violation_type == "STATION_OVERLAP":
        return {
            "trigger": v.message,
            "systemAction": "在布局画布用红框标出重叠区域，计入硬约束违约，并在方案冻结或导出正式评审报告前阻断。",
            "shopfloorHandling": "移动任一区域直至两者外轮廓不再重叠，并复核周边通道净宽是否仍满足通行要求。",
        }
    if v.violation_type == "OUT_OF_BOUNDS":
        return {
            "trigger": v.message,
            "systemAction": "在画布标出越界轮廓并计入硬约束违约，阻断正式冻结。",
            "shopfloorHandling": "将工位移回厂房边界以内，或核实厂房边界底图是否绘制准确后重算。",
        }
    if v.violation_type == "OBSTACLE_COLLISION":
        return {
            "trigger": v.message,
            "systemAction": "在画布标出与墙体/立柱/禁行区碰撞的区域并计入硬约束违约。",
            "shopfloorHandling": "移开工位避开障碍，或核实该处障碍是否可拆除/调整后重算。",
        }
    return {
        "trigger": v.message,
        "systemAction": "系统已记录该违约项。",
        "shopfloorHandling": "请规划负责人核实并调整布局。",
    }


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------


def _resolve_port_point(
    placement: dict[str, Any],
    polygon: list[geo.Point],
    port_id: str | None,
    *,
    prefer: str,
) -> geo.Point:
    ports = placement.get("ioPorts", []) or []
    if port_id:
        for p in ports:
            if p.get("portId") == port_id:
                return geo.placement_port_world(placement, p)
    preferred_types = ("out", "bidirectional") if prefer == "out" else ("in", "bidirectional")
    for p in ports:
        if p.get("portType") in preferred_types:
            return geo.placement_port_world(placement, p)
    if ports:
        return geo.placement_port_world(placement, ports[0])
    return geo.polygon_centroid(polygon)


# ---------------------------------------------------------------------------
# 阶段 7A-1：口径裁决辅助
# ---------------------------------------------------------------------------


def _scenario_physical_scope(scenario: ScenarioPackage) -> str | None:
    """读取情景级 ``solver_opt.physicalDistanceScope``（情景视图禁止自声明重叠事实）。"""
    solver_opt = scenario.view("solver_opt")
    if not isinstance(solver_opt, dict):
        return None
    value = solver_opt.get("physicalDistanceScope")
    return str(value) if value else None


def _build_config_snapshot(
    case_meta: dict[str, Any],
    sources: mp.EffectiveLogisticsSources,
    subjective_mode: str | None,
    flow_scope: str | None,
    conversions_applied: list[mx.PeriodConversionApplied],
    *,
    ranking_metric: str | None = None,
    objective_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """组装生效配置快照（评价与失效判定共用，保证摘要口径唯一）。

    ``objective_context`` 收录**真实生效**的寻优目标与权重（请求值 / 生效值 / 模式 /
    默认值标识 / 覆盖参数），使回执可按快照完整复现。
    """
    call_overrides: dict[str, Any] = {}
    if flow_scope is not None:
        call_overrides["flowScope"] = str(flow_scope)
    if subjective_mode is not None:
        call_overrides["subjectiveMode"] = str(subjective_mode)
    context = dict(objective_context or {})
    for key in ("requestedObjectiveWeights", "effectiveObjectiveWeights"):
        if key in context:
            call_overrides.setdefault(key, context[key])
    for key in ("objectiveOverrides", "budget", "solverOptOverride"):
        if key in context and context[key] is not None:
            call_overrides[key] = context[key]
    return mp.build_effective_config_snapshot(
        case_meta,
        sources.resolved_scope,
        subjective_mode,
        sources.is_legacy_replay,
        [item.to_dict() for item in conversions_applied],
        requested_scopes=sources.requested_scopes,
        active_physical_flow_types=sources.active_physical_flow_types,
        active_sources=sources.active_sources,
        ranking_metric=ranking_metric,
        requested_objective_weights=context.get("requestedObjectiveWeights"),
        effective_objective_weights=context.get("effectiveObjectiveWeights"),
        effective_objective_mode=context.get("effectiveObjectiveMode"),
        default_subjective_weight_applied=bool(context.get("defaultSubjectiveWeightApplied", False)),
        call_overrides=call_overrides,
    )


def collect_anchor_period_conversion_errors(
    anchors: dict[str, Any],
    case_meta: dict[str, Any],
    *,
    subjective_mode: str | None = None,
) -> list[mx.PeriodConversionError]:
    """按给定锚点与案例元数据返回跨周期换算缺失或冲突明细（不寻路、不写盘）。"""
    _flows, _aggregates, _warnings, _applied, errors = mx.compute_flow_states_detailed(
        anchors, case_meta, subjective_mode=subjective_mode
    )
    return list(errors)


def collect_period_conversion_errors(
    case: CasePackage,
    scenario: ScenarioPackage,
    *,
    subjective_mode: str | None = None,
) -> list[mx.PeriodConversionError]:
    """返回当前案例/情景的跨周期换算缺失或冲突明细（不寻路、不写盘）。"""
    anchors = resolve_effective_demand(case, scenario)
    return collect_anchor_period_conversion_errors(
        anchors, case.case_meta, subjective_mode=subjective_mode
    )


def assert_anchor_period_conversion(
    anchors: dict[str, Any],
    case_meta: dict[str, Any],
    *,
    subjective_mode: str | None = None,
    action: str = "该操作",
) -> None:
    """锚点级换算完整性门禁（供样表 / 计划聚合等无情景入口复用）。"""
    errors = collect_anchor_period_conversion_errors(
        anchors, case_meta, subjective_mode=subjective_mode
    )
    if not errors:
        return
    first = errors[0]
    raise mp.MetricPolicyError(
        first.error_code,
        f"{action}需要完整的跨周期换算参数，但存在 {len(errors)} 条流线无法折算："
        f"{'；'.join(item.message for item in errors[:3])}",
        details={
            "action": action,
            "errorCount": len(errors),
            "errors": [item.to_dict() for item in errors],
            "materials": sorted({item.material_id for item in errors if item.material_id}),
            "flows": sorted({item.flow_code or item.flow_id or "" for item in errors if item.flow_id}),
            "missingKeys": sorted({key for item in errors for key in item.missing_keys}),
        },
    )


def assert_complete_period_conversion(
    case: CasePackage,
    scenario: ScenarioPackage,
    *,
    subjective_mode: str | None = None,
    action: str = "该操作",
) -> None:
    """任何需要完整物理口径的动作在计算 / 写文件 / 入队**之前**的换算完整性门禁。

    缺换算或换算冲突时抛 :class:`MetricPolicyError`（附物料、流线与缺参），由接口层转 422；
    展示态读取不受影响（明细与原因保留在 ``metricSummary``）。
    """
    errors = collect_period_conversion_errors(case, scenario, subjective_mode=subjective_mode)
    if not errors:
        return
    first = errors[0]
    raise mp.MetricPolicyError(
        first.error_code,
        f"{action}需要完整的跨周期换算参数，但存在 {len(errors)} 条流线无法折算："
        f"{'；'.join(item.message for item in errors[:3])}",
        details={
            "action": action,
            "errorCount": len(errors),
            "errors": [item.to_dict() for item in errors],
            "materials": sorted({item.material_id for item in errors if item.material_id}),
            "flows": sorted({item.flow_code or item.flow_id or "" for item in errors if item.flow_id}),
            "missingKeys": sorted({key for item in errors for key in item.missing_keys}),
        },
    )


def resolve_effective_config(
    case: CasePackage,
    scenario: ScenarioPackage,
    *,
    subjective_mode: str | None = None,
    flow_scope: str | None = None,
    require_resolved_physical: bool = False,
    ranking_metric: str | None = None,
    require_complete_conversion: bool = False,
) -> dict[str, Any]:
    """解析当前生效配置（不寻路、不写盘），供治理 / Simio 失效判定与接口层复用。

    返回 ``{"sources", "configSnapshot", "effectiveConfigSha256", "conversionErrors"}``；与
    :func:`evaluate_scenario` 使用**同一**口径裁决与快照构造，摘要逐位一致。

    ``require_resolved_physical=True`` 用于「需确定来源的动作」（Simio 导出、真实物流、
    敏感性 / 拥堵、计划实际对账、寻优与 Pareto）：PR/FT 未定时抛
    ``AMBIGUOUS_PR_FT_OVERLAP``，由接口层转 422；展示态保持缺省 ``False`` 不阻断。

    ``require_complete_conversion=True`` 用于「需要完整物理口径的动作」：存在换算缺失或
    冲突时抛 ``PERIOD_CONVERSION_MISSING`` / ``PERIOD_CONVERSION_CONFLICT``（附明细）。
    """
    anchors = resolve_effective_demand(case, scenario)
    case_meta = case.case_meta
    sources = mp.resolve_effective_logistics_sources(
        anchors,
        case_meta,
        scenario_scope=_scenario_physical_scope(scenario),
        request_scope=flow_scope,
        require_resolved_physical=require_resolved_physical,
        ranking_metric=ranking_metric,
    )
    _flows, _aggregates, _warnings, applied, errors = mx.compute_flow_states_detailed(
        anchors, case_meta, subjective_mode=subjective_mode
    )
    if require_complete_conversion and errors:
        assert_complete_period_conversion(case, scenario, subjective_mode=subjective_mode)
    snapshot = _build_config_snapshot(
        case_meta, sources, subjective_mode, flow_scope, applied, ranking_metric=ranking_metric
    )
    return {
        "sources": sources,
        "configSnapshot": snapshot,
        "effectiveConfigSha256": mp.compute_effective_config_sha256(snapshot),
        "conversionErrors": [item.to_dict() for item in errors],
    }


def _economics_for_flows(
    flows: list[FlowEvaluation],
    anchors: dict[str, Any],
    equipments: dict[str, dict[str, Any]],
    period_work_hours: float,
    periods_per_year: float,
    target_utilization: float,
) -> dict[str, Any]:
    """按**同一物理流集合**汇总工时，再对合并工时一次性向上取整求台数。"""
    hours_by_equipment: dict[str, float] = {}
    # 按锚点声明顺序登记所有被工艺/起止频次流引用的搬运设备型号
    for eqp in anchors.get("handlingEquipmentProfiles", []):
        refs = [f for f in flows if f.equipment_id == eqp["id"]]
        if refs:
            hours = sum(f.intensity * (f.trip_time_sec or 0.0) for f in refs if f.reachable) / 3600.0
            hours_by_equipment[str(eqp["id"])] = hours

    fleet = {
        eid: mx.required_fleet(hours, period_work_hours, target_utilization)
        for eid, hours in hours_by_equipment.items()
    }
    return {
        "handlingHoursByEquipment": hours_by_equipment,
        "requiredFleetByEquipment": fleet,
        "annualOpex": mx.annual_opex(hours_by_equipment, equipments, periods_per_year),
        "flowCount": len(flows),
        "unreachableFlowCount": sum(1 for f in flows if not f.reachable),
    }


def _conversion_error_category(item: Any) -> str | None:
    """换算错误归属的指标分组（PR / FT / SU）；来源未知时返回 ``None``（保守视为影响全部类别）。"""
    flow_type = str(getattr(item, "flow_type", "") or "")
    if not flow_type:
        return None
    return mx.FLOW_CATEGORY_BY_TYPE.get(flow_type)


def _conversion_errors_for(
    conversion_errors: list[mx.PeriodConversionError],
    categories: tuple[str, ...],
) -> list[mx.PeriodConversionError]:
    """按指标分组筛选换算错误（归属未知的历史条目保守视为影响全部类别）。"""
    return [
        item
        for item in conversion_errors
        if _conversion_error_category(item) in (None, *categories)
    ]


def _active_categories(sources: mp.EffectiveLogisticsSources) -> tuple[str, ...]:
    """当前有效物理来源对应的指标分组（PR / FT / SU）。"""
    categories = {
        mx.FLOW_CATEGORY_BY_TYPE.get(str(flow_type), "")
        for flow_type in sources.active_physical_flow_types
    }
    return tuple(sorted(item for item in categories if item))


def _aggregate_status(
    sources: mp.EffectiveLogisticsSources,
    conversion_errors: list[mx.PeriodConversionError],
    unreachable_in_scope: list[dict[str, Any]],
) -> str:
    """指标口径状态（优先级：无有效数据 > 口径未定 > 换算缺失 > 部分不可达 > 纯主观 > 正常）。

    阶段 7A-1 第七次复审规格 1：换算缺失/冲突只按**当前有效物理来源**判断；统计范围之外
    （如仅 FT 口径下的 PR 流线）的换算异常不得使本口径的工时 / 台数 / 年运行成本不可用。
    """
    if sources.status == mp.STATUS_NO_VALID_DATA:
        return AGGREGATE_NO_VALID_DATA
    if sources.status == mp.STATUS_AMBIGUOUS_PR_FT:
        return AGGREGATE_AMBIGUOUS_PR_FT
    if _conversion_errors_for(conversion_errors, _active_categories(sources)):
        return AGGREGATE_INCOMPLETE_PERIOD_CONVERSION
    if unreachable_in_scope:
        return AGGREGATE_PARTIAL_UNREACHABLE
    if sources.status == mp.STATUS_SUBJECTIVE_ONLY:
        return AGGREGATE_SUBJECTIVE_ONLY
    return AGGREGATE_OK


def _build_metric_summary(
    *,
    sources: mp.EffectiveLogisticsSources,
    aggregate_status: str,
    conversion_errors: list[mx.PeriodConversionError],
    conversions_applied: list[mx.PeriodConversionApplied],
    unreachable_in_scope: list[dict[str, Any]],
    per_source_economics: dict[str, Any],
    unreachable_by_category: dict[str, list[dict[str, Any]]] | None = None,
    raw_metrics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """组装 ``metricSummary``：物理聚合状态、各项可用性与原因、分来源明细。

    分项可用性区分「**来源存在**」（``sourcePresent``）与「**数据完整**」
    （``dataComplete``）：来源存在但存在不可达流线 / 换算缺失时，``available=False``
    并给出原因，指标值仍保留为**部分结果**只读展示，不得用于推荐、节约或回收期。
    """

    def _entry(
        available: bool,
        reason: str | None = None,
        *,
        source_present: bool | None = None,
        data_complete: bool | None = None,
    ) -> dict[str, Any]:
        entry: dict[str, Any] = {"available": bool(available), "reason": reason}
        if source_present is not None:
            entry["sourcePresent"] = bool(source_present)
        if data_complete is not None:
            entry["dataComplete"] = bool(data_complete)
        return entry

    pr_active = bool(sources.active_sources.get(mp.PROCESS_ROUTING))
    ft_active = bool(sources.active_sources.get(mp.FROM_TO_TRIP))
    su_active = bool(sources.active_sources.get(mp.SUBJECTIVE_OPINION))
    merged = sources.resolved_scope == mp.SCOPE_PHYSICAL_PR_FT

    by_category = {key: list(value) for key, value in (unreachable_by_category or {}).items()}
    pr_unreachable = by_category.get("PR", [])
    ft_unreachable = by_category.get("FT", [])
    su_unreachable = by_category.get("SU", [])
    # 阶段 7A-1 第五次复审规范 1：换算「设置冲突」与「缺参数」是两种业务状态，
    # 正文与不可用原因必须分开表述，不得把冲突写成「缺少参数」。
    has_conversion_conflict = any(
        str(getattr(item, "error_code", "") or "") == mp.CODE_PERIOD_CONVERSION_CONFLICT
        for item in conversion_errors
    )
    # 阶段 7A-1 第七次复审规格 1：换算错误必须按**指标分组**归属判断——无关口径的换算异常
    # 不得连坐其他口径的可用性（v0.2.1 §2.1 / §2.5 / AC-11：只由当前指标所依赖数据的问题阻断）。
    active_conversion_errors = _conversion_errors_for(conversion_errors, _active_categories(sources))
    active_conversion_conflict = any(
        str(getattr(item, "error_code", "") or "") == mp.CODE_PERIOD_CONVERSION_CONFLICT
        for item in active_conversion_errors
    )

    def _category_conversion(categories: tuple[str, ...]) -> tuple[bool, bool]:
        """返回 ``(该类别是否存在换算错误, 是否为设置冲突)``。"""
        relevant = _conversion_errors_for(conversion_errors, categories)
        if not relevant:
            return False, False
        conflict = any(
            str(getattr(item, "error_code", "") or "") == mp.CODE_PERIOD_CONVERSION_CONFLICT
            for item in relevant
        )
        return True, conflict

    def _category_entry(
        present: bool,
        unreachable: list[dict[str, Any]],
        *,
        missing_reason: str,
        conversion_categories: tuple[str, ...],
    ) -> dict[str, Any]:
        if not present:
            return _entry(False, missing_reason, source_present=False, data_complete=False)
        problems: list[str] = []
        if unreachable:
            problems.append(f"存在 {len(unreachable)} 条不可达流线，已算部分仅为部分结果")
        conversion_error, conversion_conflict = _category_conversion(conversion_categories)
        if conversion_error:
            problems.append(
                "存在跨周期换算设置冲突，受影响流线已跳过"
                if conversion_conflict
                else "存在跨周期换算缺失，受影响流线已跳过"
            )
        if problems:
            return _entry(
                False,
                "；".join(problems) + "：不得用于推荐、节约或回收期。",
                source_present=True,
                data_complete=False,
            )
        return _entry(True, None, source_present=True, data_complete=True)

    availability: dict[str, dict[str, Any]] = {
        "tvdActualPr": _category_entry(
            pr_active,
            pr_unreachable,
            missing_reason="无有效工艺路线（PR）需求。",
            conversion_categories=("PR",),
        ),
        "tvdActualFt": _category_entry(
            ft_active,
            ft_unreachable,
            missing_reason="无有效起止趟次（FT）需求。",
            conversion_categories=("FT",),
        ),
        "tvdActualSu": _category_entry(
            su_active,
            su_unreachable,
            missing_reason="无有效主观关系（SU）评分。",
            conversion_categories=("SU",),
        ),
        "tvdActualPhysical": _category_entry(
            merged,
            pr_unreachable + ft_unreachable,
            missing_reason="未确认工艺路线与起止趟次互不重叠，不能合并物理总距。",
            conversion_categories=("PR", "FT"),
        ),
    }

    physical_reason = {
        AGGREGATE_OK: None,
        AGGREGATE_PARTIAL_UNREACHABLE: (
            f"有效统计范围内存在 {len(unreachable_in_scope)} 条不可达流线，已算部分仅为部分结果，"
            "不得用于推荐、节约或回收期。"
        ),
        AGGREGATE_INCOMPLETE_PERIOD_CONVERSION: (
            "存在跨周期换算设置冲突，受影响流线已跳过，指标口径不完整。"
            if active_conversion_conflict
            else "存在跨周期换算缺失，受影响流线已跳过，指标口径不完整。"
        ),
        AGGREGATE_AMBIGUOUS_PR_FT: "待选择物流统计口径：不得输出合并工时、台数与年运行成本。",
        AGGREGATE_SUBJECTIVE_ONLY: "暂无物理搬运需求：物理车次、工时与年运行成本为零，不得据此宣称节约或回收期。",
        AGGREGATE_NO_VALID_DATA: "无有效物流数据。",
    }[aggregate_status]
    physical_available = aggregate_status == AGGREGATE_OK
    physical_source_present = bool(pr_active or ft_active) and not sources.is_legacy_replay or sources.is_legacy_replay
    for key in ("handlingHoursByEquipment", "requiredFleetByEquipment", "annualOpex"):
        availability[key] = _entry(
            physical_available,
            physical_reason,
            source_present=physical_source_present,
            data_complete=physical_available,
        )

    # 阶段 7A-1 第四次复审规格 3：明确可空的业务值（各消费者统一读取此对象，
    # 不可用时为 None 而非占位 0 / 部分值；原始 metrics 键保留以兼容既有 Schema）。
    business_metrics: dict[str, Any] = {}
    if raw_metrics is not None:
        business_metrics = {
            "annualOpex": float(raw_metrics["annualOpex"]) if physical_available else None,
            "handlingHoursByEquipment": (
                dict(raw_metrics["handlingHoursByEquipment"]) if physical_available else None
            ),
            "requiredFleetByEquipment": (
                dict(raw_metrics["requiredFleetByEquipment"]) if physical_available else None
            ),
            "tvdActualPr": (
                float(raw_metrics["tvdActualPr"]) if availability["tvdActualPr"]["available"] else None
            ),
            "tvdActualFt": (
                float(raw_metrics["tvdActualFt"]) if availability["tvdActualFt"]["available"] else None
            ),
            "tvdActualSu": (
                float(raw_metrics["tvdActualSu"]) if availability["tvdActualSu"]["available"] else None
            ),
            "tvdActualPhysical": (
                float(raw_metrics["tvdActualPr"]) + float(raw_metrics["tvdActualFt"])
                if availability["tvdActualPhysical"]["available"]
                else None
            ),
        }

    notes: list[str] = []
    if aggregate_status == AGGREGATE_AMBIGUOUS_PR_FT:
        notes.append(
            "同时存在工艺路线与起止趟次且尚未确认互不重叠：分来源明细已保留，"
            "请先选择物流统计口径（仅 PR / 仅 FT），或在案例设置中确认两者互不重叠。"
        )
    if aggregate_status == AGGREGATE_SUBJECTIVE_ONLY:
        notes.append("暂无物理搬运需求：主观关系评分可比较，物理车次、工时与年运行成本为零。")
    if aggregate_status == AGGREGATE_NO_VALID_DATA:
        notes.append("无有效物流数据，无法给出推荐。")
    if conversion_errors:
        notes.append(
            "存在跨周期换算设置冲突：受影响流线已跳过，指标口径不完整。"
            if has_conversion_conflict
            else "存在跨周期换算缺失：受影响流线已跳过，指标口径不完整。"
        )
        if not active_conversion_errors:
            notes.append(
                "跨周期换算问题仅涉及当前有效统计范围之外的流线："
                "不阻断本口径的指标可用性、排名资格与经济结论。"
            )
    if unreachable_in_scope:
        notes.append(f"有效统计范围内存在 {len(unreachable_in_scope)} 条不可达流线：已算部分仅为部分结果。")
    if su_unreachable:
        notes.append(
            f"存在 {len(su_unreachable)} 条不可达主观关系流线：仅阻断依赖该主观关系的目标，"
            "不计入物理车次、工时与成本。"
        )
    if sources.is_legacy_replay:
        notes.append("历史兼容复现口径（PR+FT+SU 混加）：仅用于回归复现，不得作为当前有效结论。")

    return {
        "policyVersion": mp.POLICY_VERSION,
        "physicalAggregateStatus": aggregate_status,
        "resolvedScope": sources.resolved_scope,
        "activePhysicalFlowTypes": list(sources.active_physical_flow_types),
        "activeSources": dict(sources.active_sources),
        "requiresUserChoice": sources.requires_user_choice,
        "isLegacyReplay": sources.is_legacy_replay,
        "requestedScopes": dict(sources.requested_scopes),
        "hasPeriodConversionError": bool(conversion_errors),
        "periodConversionErrors": [item.to_dict() for item in conversion_errors],
        "periodConversionsApplied": [item.to_dict() for item in conversions_applied],
        "unreachableInActiveScope": unreachable_in_scope,
        "unreachableByCategory": by_category,
        "metricAvailability": availability,
        "businessMetrics": business_metrics,
        "perSource": per_source_economics,
        "notes": notes,
    }


def evaluate_scenario(
    case: CasePackage,
    scenario: ScenarioPackage,
    *,
    engine_version: str = ENGINE_VERSION,
    subjective_mode: str | None = None,
    computed_at: str | None = None,
    input_hashes_override: dict[str, str | None] | None = None,
    flow_scope: str | None = None,
    ranking_metric: str | None = None,
    require_complete_conversion: bool = False,
    objective_context: dict[str, Any] | None = None,
) -> EvaluationResult:
    """对单个情景执行确定性计算并返回通过 Schema 校验的回执。

    ``input_hashes_override`` 仅供**内存版候选布局**（阶段 3A 寻优候选、尚未落盘）使用：
    传入时用它替代从磁盘计算的输入哈希，其余计算口径完全不变；默认 ``None``
    保持阶段 1/2 行为逐位不变。

    ``flow_scope`` 为阶段 7A-1 的**调用级**物流来源覆盖（``pr_only`` / ``ft_only`` /
    ``physical_pr_ft`` / ``legacy_all_sum`` / ``auto``），优先级高于情景级
    ``solver_opt.physicalDistanceScope`` 与案例级 ``defaultPhysicalFlowScope``；
    展示态不阻断（``ambiguous_pr_ft`` 分列保留明细），需要确定物理来源的动作由调用方
    传 ``require_resolved_physical=True`` 自行阻断。

    ``ranking_metric`` 参与**同一**来源裁决：显式单一物理指标蕴含唯一来源，因此
    「只传指标」与「明确选来源」得到完全相同的范围与经济指标。

    ``require_complete_conversion=True`` 用于需要完整物理口径的动作：存在跨周期换算
    缺失或冲突时在计算前抛 :class:`MetricPolicyError`（附物料、流线与缺参）。

    ``objective_context`` 收录真实生效的寻优目标 / 权重 / 默认值标识 / 覆盖参数，
    写入 ``configSnapshot``，使回执可按快照完整复现。
    """
    anchors = resolve_effective_demand(case, scenario)
    case_meta = case.case_meta
    layout = scenario.layout

    sources = mp.resolve_effective_logistics_sources(
        anchors,
        case_meta,
        scenario_scope=_scenario_physical_scope(scenario),
        request_scope=flow_scope,
        ranking_metric=ranking_metric,
    )

    roles = {r["id"]: r for r in anchors.get("manufacturingRoles", [])}
    equipments = {e["id"]: e for e in anchors.get("handlingEquipmentProfiles", [])}

    placements: list[dict[str, Any]] = list(layout.get("placements", []))
    placement_by_role = {str(p["targetRef"]["id"]): p for p in placements}
    world_polys = {str(p["targetRef"]["id"]): geo.placement_world_polygon(p) for p in placements}

    # 1) 强度聚合（第一阶段纯函数，含跨周期折算明细与结构化错误）
    (
        computed_flows,
        aggregates,
        warnings,
        conversions_applied,
        conversion_errors,
    ) = mx.compute_flow_states_detailed(anchors, case_meta, subjective_mode=subjective_mode)
    if require_complete_conversion and conversion_errors:
        # 需要完整物理口径的动作：计算前阻断（展示态不受影响，明细与原因保留）
        assert_complete_period_conversion(case, scenario, subjective_mode=subjective_mode)
    for error in conversion_errors:
        warnings.append(
            f"流线 {error.flow_code or error.flow_id} 周期折算失败（{error.from_period}→{error.to_period}）：{error.message}"
        )

    # 2) 寻路与逐流线指标
    graph = rt.RoadGraph(layout)
    blocking = rt.blocking_obstacles(layout)
    overrides: dict[tuple[str, str, str], dict[str, Any]] = {}
    for ov in layout.get("flowOverrides", []) or []:
        ref = ov["targetRef"]
        overrides[(str(ref["kind"]), str(ref["id"]), str(ref["revision"]))] = ov

    flow_results: list[FlowEvaluation] = []
    unreachable_receipt_items: list[dict[str, Any]] = []

    for cf in computed_flows:
        rep = cf.representative
        src_pl = placement_by_role.get(cf.from_role_id)
        dst_pl = placement_by_role.get(cf.to_role_id)
        eqp = equipments.get(cf.equipment_profile_id or "")
        if eqp is not None:
            spec = rt.ClearanceSpec(eqp["transportMode"], float(eqp["clearanceWidthM"]), float(eqp["clearanceHeightM"]))
            eqp_name = str(eqp.get("displayName", eqp["id"]))
        else:
            spec = rt.ClearanceSpec(
                rt.SUBJECTIVE_DEFAULT_CLEARANCE["transportMode"],
                rt.SUBJECTIVE_DEFAULT_CLEARANCE["clearanceWidthM"],
                rt.SUBJECTIVE_DEFAULT_CLEARANCE["clearanceHeightM"],
            )
            eqp_name = None

        if src_pl is None or dst_pl is None:
            detail = "起点或终点槽位未在平面图中放置"
            warnings.append(f"流线 {cf.flow_code}: {detail}")
            fe = FlowEvaluation(
                flow_id=cf.flow_id,
                flow_code=cf.flow_code,
                display_name=cf.display_name,
                flow_type=cf.flow_type,
                flow_category=mx.flow_category(cf.flow_type),
                intensity=cf.intensity,
                from_role_id=cf.from_role_id,
                to_role_id=cf.to_role_id,
                from_role_name=_role_name(roles, cf.from_role_id),
                to_role_name=_role_name(roles, cf.to_role_id),
                equipment_id=cf.equipment_profile_id,
                equipment_name=eqp_name,
                transport_mode=spec.transport_mode,
                euclid_distance_m=0.0,
                reachable=False,
                reason_code="NO_AISLE_ACCESS",
                detail=detail,
                source_refs=cf.source_refs,
            )
            flow_results.append(fe)
            unreachable_receipt_items.append(
                {
                    "flowRef": cf.source_refs[0] if cf.source_refs else {"kind": "MaterialFlowSpec", "id": cf.flow_id, "revision": str(rep["revision"])},
                    "reasonCode": "NO_AISLE_ACCESS",
                    "businessExplanation": rt.unreachable_business_explanation(
                        flow_name=cf.display_name,
                        from_name=fe.from_role_name,
                        to_name=fe.to_role_name,
                        reason_code="NO_AISLE_ACCESS",
                        detail=detail,
                    ),
                }
            )
            continue

        src_poly, dst_poly = world_polys[cf.from_role_id], world_polys[cf.to_role_id]
        src_point = _resolve_port_point(src_pl, src_poly, cf.from_port_id, prefer="out")
        dst_point = _resolve_port_point(dst_pl, dst_poly, cf.to_port_id, prefer="in")
        euclid = math.dist(src_point, dst_point)

        waypoints: list[str] = []
        ref_key = (str(rep["kind"]), str(rep["id"]), str(rep["revision"]))
        ov = overrides.get(ref_key)
        if ov is not None:
            waypoints.extend(str(w) for w in ov.get("mandatoryWaypoints", []))
            for edge_id in ov.get("lockedEdgeIds", []) or []:
                edge = graph.edge_by_id.get(str(edge_id))
                if edge is not None:
                    waypoints.extend([edge.from_node, edge.to_node])

        route_res = rt.route(
            graph,
            src_point,
            dst_point,
            spec,
            mandatory_waypoints=waypoints,
            obstacles=blocking,
        )

        trip_time = None
        if route_res.reachable and eqp is not None:
            trip_time = mx.trip_time_seconds(route_res.distance_m, eqp)

        fe = FlowEvaluation(
            flow_id=cf.flow_id,
            flow_code=cf.flow_code,
            display_name=cf.display_name,
            flow_type=cf.flow_type,
            flow_category=mx.flow_category(cf.flow_type),
            intensity=cf.intensity,
            from_role_id=cf.from_role_id,
            to_role_id=cf.to_role_id,
            from_role_name=_role_name(roles, cf.from_role_id),
            to_role_name=_role_name(roles, cf.to_role_id),
            equipment_id=cf.equipment_profile_id,
            equipment_name=eqp_name,
            transport_mode=spec.transport_mode,
            euclid_distance_m=euclid,
            reachable=route_res.reachable,
            actual_distance_m=route_res.distance_m if route_res.reachable else None,
            trip_time_sec=trip_time,
            node_path=list(route_res.node_path),
            edge_path=list(route_res.edge_path),
            access_start_m=route_res.start_access.distance_m if route_res.start_access else None,
            access_end_m=route_res.end_access.distance_m if route_res.end_access else None,
            reason_code=route_res.reason_code,
            detail=route_res.detail,
            source_refs=cf.source_refs,
        )
        flow_results.append(fe)

        if not route_res.reachable:
            explanation = rt.unreachable_business_explanation(
                flow_name=cf.display_name,
                from_name=fe.from_role_name,
                to_name=fe.to_role_name,
                reason_code=str(route_res.reason_code),
                detail=route_res.detail,
            )
            unreachable_receipt_items.append(
                {
                    "flowRef": cf.source_refs[0],
                    "reasonCode": route_res.reason_code,
                    "businessExplanation": explanation,
                }
            )

    # 3) 分类型 TVD 与通道效率（仅对可达集合对齐计算）
    reachable = [f for f in flow_results if f.reachable]
    euclid_by_cat = mx.sum_by_category((f.flow_type, f.euclid_contribution) for f in reachable)
    actual_by_cat = mx.sum_by_category((f.flow_type, f.actual_contribution) for f in reachable)

    # 4) 搬运工时、台数、年化运行成本（阶段 7A-1：只统计**有效物理来源**，主观评分不折算为车次/工时/成本）
    period_work_hours = float(case_meta["periodWorkHours"])
    periods_per_year = float(case_meta["periodsPerYear"])
    target_utilization = float(case_meta["targetUtilization"])

    active_types = tuple(sources.active_physical_flow_types)
    physical_flows = [f for f in flow_results if f.flow_type in active_types]
    economics = _economics_for_flows(
        physical_flows, anchors, equipments, period_work_hours, periods_per_year, target_utilization
    )
    per_source_economics: dict[str, Any] = {}
    for flow_type, category in ((mp.PROCESS_ROUTING, "PR"), (mp.FROM_TO_TRIP, "FT")):
        subset = [f for f in flow_results if f.flow_type == flow_type]
        if subset:
            per_source_economics[category] = _economics_for_flows(
                subset, anchors, equipments, period_work_hours, periods_per_year, target_utilization
            )

    legacy_replay = sources.is_legacy_replay
    unreachable_in_scope = [
        {
            "flowId": f.flow_id,
            "flowCode": f.flow_code,
            "flowType": f.flow_type,
            "reasonCode": f.reason_code,
            "detail": f.detail,
        }
        for f in flow_results
        if not f.reachable and (legacy_replay or f.flow_type in active_types)
    ]
    # 目标依赖集合与物理统计集合分开：按类别保留全部不可达流线（含主观关系），
    # 由排名 / 目标策略按「当前有效目标依赖哪几类流线」决定是否阻断。
    unreachable_by_category: dict[str, list[dict[str, Any]]] = {"PR": [], "FT": [], "SU": []}
    for f in flow_results:
        if f.reachable:
            continue
        category = mx.flow_category(f.flow_type)
        if category in unreachable_by_category:
            unreachable_by_category[category].append(
                {
                    "flowId": f.flow_id,
                    "flowCode": f.flow_code,
                    "flowType": f.flow_type,
                    "reasonCode": f.reason_code,
                    "detail": f.detail,
                }
            )

    aggregate_status = _aggregate_status(sources, conversion_errors, unreachable_in_scope)
    if sources.status == mp.STATUS_AMBIGUOUS_PR_FT:
        # PR/FT 未定：禁止输出合并工时/台数/总成本（占位仅存在于原始回执，且附不可用状态）
        hours_by_equipment: dict[str, float] = {}
        required_fleet: dict[str, int] = {}
        opex = 0.0
    else:
        hours_by_equipment = dict(economics["handlingHoursByEquipment"])
        required_fleet = dict(economics["requiredFleetByEquipment"])
        opex = float(economics["annualOpex"])

    # 5) 几何违约检查
    violations = _evaluate_violations(anchors, layout, placements, world_polys, warnings)

    # 6) 通道段负荷与工位搬运强度汇总（只消费有效物理来源；始终排除主观评分）
    edge_loads = mx.compute_edge_loads(
        flow_results,
        graph.edges,
        active_flow_types=active_types,
        legacy_include_subjective=legacy_replay,
    )
    heatmap_summary = mx.compute_station_intensity(
        flow_results,
        anchors.get("manufacturingRoles", []),
        active_flow_types=active_types,
        legacy_include_subjective=legacy_replay,
    )

    # 7) 生效配置快照、指标口径状态与输入哈希
    config_snapshot = _build_config_snapshot(
        case_meta,
        sources,
        subjective_mode,
        flow_scope,
        conversions_applied,
        ranking_metric=ranking_metric,
        objective_context=objective_context,
    )
    config_sha256 = mp.compute_effective_config_sha256(config_snapshot)

    metric_summary = _build_metric_summary(
        sources=sources,
        aggregate_status=aggregate_status,
        conversion_errors=conversion_errors,
        conversions_applied=conversions_applied,
        unreachable_in_scope=unreachable_in_scope,
        per_source_economics=per_source_economics,
        unreachable_by_category=unreachable_by_category,
        raw_metrics={
            "tvdActualPr": actual_by_cat["PR"],
            "tvdActualFt": actual_by_cat["FT"],
            "tvdActualSu": actual_by_cat["SU"],
            "handlingHoursByEquipment": hours_by_equipment,
            "requiredFleetByEquipment": required_fleet,
            "annualOpex": opex,
        },
    )

    if input_hashes_override is not None:
        hashes: dict[str, str | None] = dict(input_hashes_override)
        hashes["effectiveConfigSha256"] = config_sha256
        hashes.setdefault("demandOverrideSha256", None)
    else:
        hashes = compute_input_hashes(
            case.case_dir, scenario.scenario_dir, effective_config_sha256=config_sha256
        )
    now = computed_at or datetime.now().astimezone().isoformat(timespec="seconds")
    digest = sha256_bytes(
        "|".join(
            [
                case.case_id,
                scenario.scenario_id,
                str(hashes["anchorSha256"]),
                str(hashes["assumptionsSha256"]),
                str(hashes["layout2dViewSha256"]),
                mp.POLICY_VERSION,
                str(hashes.get("effectiveConfigSha256")),
                str(hashes.get("demandOverrideSha256")),
            ]
        ).encode("utf-8")
    )[:12]
    date_part = now[:10].replace("-", "")
    receipt: dict[str, Any] = {
        "receiptId": f"rcpt-{date_part}-{digest}",
        "caseId": case.case_id,
        "scenarioId": scenario.scenario_id,
        "engineVersion": engine_version,
        "computedAt": now,
        "inputHashes": hashes,
        "policyVersion": mp.POLICY_VERSION,
        "configSnapshot": config_snapshot,
        "metricSummary": metric_summary,
        "metrics": {
            "tvdEuclidPr": euclid_by_cat["PR"],
            "tvdActualPr": actual_by_cat["PR"],
            "tvdEuclidFt": euclid_by_cat["FT"],
            "tvdActualFt": actual_by_cat["FT"],
            "tvdEuclidSu": euclid_by_cat["SU"],
            "tvdActualSu": actual_by_cat["SU"],
            "aisleEffectivenessPrPct": mx.aisle_effectiveness_pct(euclid_by_cat["PR"], actual_by_cat["PR"]),
            "aisleEffectivenessFtPct": mx.aisle_effectiveness_pct(euclid_by_cat["FT"], actual_by_cat["FT"]),
            "aisleEffectivenessSuPct": mx.aisle_effectiveness_pct(euclid_by_cat["SU"], actual_by_cat["SU"]),
            "handlingHoursByEquipment": hours_by_equipment,
            "requiredFleetByEquipment": required_fleet,
            "annualOpex": opex,
        },
        "unreachableFlows": unreachable_receipt_items,
        "violations": [
            {
                "violationType": v.violation_type,
                **({"ruleRef": {"kind": "SpatialConstraintRule", "id": v.rule_id, "revision": _rule_revision(anchors, v.rule_id)}} if v.rule_id else {}),
                "affectedRoles": v.affected_roles,
                "severity": v.severity,
                "measuredValueM": v.measured_value_m,
                "requiredValueM": v.required_value_m,
                "businessExplanation": _violation_explanation(v, anchors),
            }
            for v in violations
        ],
    }

    issues = validate_receipt(receipt)
    if issues:
        raise ContractViolationError(issues)

    return EvaluationResult(
        case_id=case.case_id,
        scenario_id=scenario.scenario_id,
        receipt=receipt,
        flows=flow_results,
        aggregates=aggregates,
        violations=violations,
        warnings=warnings,
        input_hashes=hashes,
        edge_loads=edge_loads,
        heatmap_summary=heatmap_summary,
    )


def _rule_revision(anchors: dict[str, Any], rule_id: str | None) -> str:
    for r in anchors.get("spatialConstraintRules", []):
        if r["id"] == rule_id:
            return str(r["revision"])
    return "rev-001"


# ---------------------------------------------------------------------------
# 多方案对比
# ---------------------------------------------------------------------------


def _pct_delta(base: float, cand: float) -> float | None:
    if base == 0:
        return None
    return (cand - base) / base * 100.0


def _kpi_counts(result: EvaluationResult) -> tuple[int, int, int]:
    """返回 ``(硬约束违约数, 预警违约数, 不可达流线数)``。"""
    return (
        sum(1 for v in result.violations if v.severity == "hard_gate"),
        sum(1 for v in result.violations if v.severity == "warning"),
        len(result.receipt["unreachableFlows"]),
    )


#: 排名资格口径说明（随 comparison.json 一起输出，便于下游与报表直接引用）
#: 阶段 7A-1 第五次复审规范 3：正文只说明资格要求，机器字段（``isEligibleForRanking``）
#: 由各方案行的结构化字段与报表审计明细承载。
#: 阶段 7A-1 第六次复审规范 1 + 规格 3：说明必须与实际结果一致——某类流线断路只影响
#: 依赖它的指标与对应经济性，不连坐无关来源的排名（有效单源排名仍然成立）。
RANKING_RULE = (
    "仅当硬约束违约为 0、当前生效排名指标所依赖的流线全部可达且换算完整、"
    "且参比方案周期与口径一致时，该方案具备排名资格；"
    "经济性（工时、成本、节约与回收期）按当前生效物理来源的数据完整性独立判定"
    "（无关来源的断路不影响有效单源排名，但有效物理来源存在断路或换算问题时对应经济结论置空）。"
)


def resolve_evaluation_request(
    requested_metric: str | None,
    requested_scope: str | None,
    *,
    case_metas: list[dict[str, Any]] | None = None,
) -> mp.ResolvedEvaluationRequest:
    """比较 / HTML 报告 / 寻优预检共用的**唯一**计算前解析出口。

    显式单源请求优先于案例默认排名；仅有合法单源默认指标时先据此选源再计算；
    未确认 PR/FT 互不重叠时不得输出合并排名。原始请求保留在
    ``requested_metric`` / ``requested_scope`` 供审计。
    """
    return mp.resolve_evaluation_request(
        requested_metric, requested_scope, case_metas=case_metas or ()
    )


def resolve_compare_request(
    requested_metric: str | None,
    requested_scope: str | None,
    *,
    case_metas: list[dict[str, Any]] | None = None,
) -> tuple[str, str | None]:
    """比较 / HTML 报告 / 寻优预检共用的**计算前**解析过程（薄封装）。

    返回 ``(生效排名指标, 应传给评价的物流来源)``：显式单一物理指标导出唯一来源，
    矛盾请求抛 ``SCOPE_METRIC_MISMATCH``（由接口层转 422），纯 SU 指标不被物理来源
    歧义阻断；案例默认排名指标在此**计算前**解析，不再事后套用。
    """
    resolved = resolve_evaluation_request(
        requested_metric, requested_scope, case_metas=case_metas
    )
    return resolved.metric_request, resolved.scope_request


def compare(
    scenario_results: list[EvaluationResult],
    case: CasePackage,
    *,
    requested_metric: str = "auto",
    requested_scope: str | None = None,
    case_metas: list[dict[str, Any]] | None = None,
    request_audit: dict[str, Any] | None = None,
    resolved_request: mp.ResolvedEvaluationRequest | None = None,
) -> dict[str, Any]:
    """多方案对比汇总（阶段 7A-1：统一排名策略、资格门禁、可比性、并列最优与经济性）。

    ``case_metas`` 逐方案给出**所属案例**的元数据（基准与草稿混比时各取各的默认配置）；
    缺省时退回 ``case.case_meta``。``resolved_request`` 为调用方**计算前**已解析的结果
    （接口层与本函数共用同一解析过程，避免二次解析丢失默认值取舍留痕）；
    ``request_audit`` 为调用方保留的原始请求。
    """
    if not scenario_results:
        return {"scenarios": []}
    baseline = None
    for r in scenario_results:
        if case.scenario(r.scenario_id).meta.get("scenarioType") == "baseline":
            baseline = r
            break
    if baseline is None:
        baseline = scenario_results[0]

    metas = list(case_metas) if case_metas else [case.case_meta for _ in scenario_results]
    if len(metas) < len(scenario_results):
        metas = metas + [case.case_meta] * (len(scenario_results) - len(metas))

    if resolved_request is None:
        resolved_request = resolve_evaluation_request(
            requested_metric, requested_scope, case_metas=metas
        )
    metric_request = resolved_request.metric_request
    scope_request = resolved_request.scope_request

    policy = mp.resolve_ranking_policy(
        scenario_results,
        metas,
        requested_metric=metric_request,
        requested_scope=scope_request,
    )
    comparable = policy["comparabilityStatus"] == "comparable"
    requires_choice = bool(policy["requiresUserChoice"])

    capex_raw = case.assumption_value("conceptualRelocationCapex")
    capex = float(capex_raw) if isinstance(capex_raw, (int, float)) else None

    def _economics_available(result: EvaluationResult) -> bool:
        summary = result.receipt.get("metricSummary") or {}
        entry = (summary.get("metricAvailability") or {}).get("annualOpex")
        if isinstance(entry, dict):
            return bool(entry.get("available", True))
        return True

    # 基线自身经济性不完整时，任何相对基线的节约与回收期都不可信
    baseline_economics_ok = _economics_available(baseline)
    base_intensity = {s.role_id: s.total_intensity for s in baseline.heatmap_summary}

    scen_rows: list[dict[str, Any]] = []
    for r in scenario_results:
        m = r.receipt["metrics"]
        meta = case.scenario(r.scenario_id).meta
        hard_gate, warning, unreachable = _kpi_counts(r)
        eligibility = policy["eligibility"].get(
            r.scenario_id, {"isEligibleForRanking": False, "ineligibleReasons": ["未参与本次排名评估。"]}
        )
        is_eligible = bool(eligibility["isEligibleForRanking"])
        # 物理来源仍需用户选择时，不得给出任何经济结论（节约、回收期一律置空）
        economics_ok = (
            comparable
            and not requires_choice
            and baseline_economics_ok
            and _economics_available(r)
        )

        rank_pct = (policy["compareRankPctByMetric"].get("tvdActualPr") or {}).get(r.scenario_id)

        payback = None
        if r is not baseline and economics_ok:
            payback = mx.payback_years(capex, baseline.receipt["metrics"]["annualOpex"], m["annualOpex"])

        heatmap_rows: list[dict[str, Any]] = []
        for s in r.heatmap_summary:
            item = s.to_dict()
            # 阶段 7A-1 第六次复审规格 2：跨口径 / 跨周期不可比时，「相对基线变化」同步置空，
            # 绝不把不同口径的强度直接相减（各工位自身强度仍照常输出）；
            # 同源可比时保留真实零值（如 PR/PR、FT/FT 对照组）。
            item["deltaTotalIntensity"] = (
                round(s.total_intensity - base_intensity.get(s.role_id, 0.0), 6)
                if comparable
                else None
            )
            heatmap_rows.append(item)

        row_summary = r.receipt.get("metricSummary") or {}
        row = {
            "scenarioId": r.scenario_id,
            "scenarioName": meta.get("scenarioName", r.scenario_id),
            "scenarioType": meta.get("scenarioType"),
            "authorityStatus": meta.get("authorityStatus"),
            "temporalGroup": meta.get("temporalGroup"),
            "metrics": m,
            "businessMetrics": row_summary.get("businessMetrics"),
            "policyVersion": r.receipt.get("policyVersion"),
            "metricSummary": row_summary,
            "isEligibleForRanking": is_eligible,
            "ineligibleReasons": list(eligibility["ineligibleReasons"]),
            "compareRankPrPct": rank_pct,
            "paybackYears": payback,
            "kpiCounts": {
                "hardGateViolations": hard_gate,
                "warningViolations": warning,
                "unreachableFlows": unreachable,
            },
            "edgeLoads": [e.to_dict() for e in r.edge_loads],
            "heatmapSummary": heatmap_rows,
            "deltaVsBaseline": None,
        }
        if r is not baseline and comparable:
            bm = baseline.receipt["metrics"]
            # 阶段 7A-1 第五次复审规格 3：指标不可用（断路 / 换算缺失 / 口径未定）时，
            # 不得输出任何「改善百分比」，避免把部分结果当结论；真实零值仍保留。
            pr_ok = (
                mp.extract_metric_value(baseline, "tvdActualPr") is not None
                and mp.extract_metric_value(r, "tvdActualPr") is not None
            )
            ft_ok = (
                mp.extract_metric_value(baseline, "tvdActualFt") is not None
                and mp.extract_metric_value(r, "tvdActualFt") is not None
            )
            row["deltaVsBaseline"] = {
                "tvdActualPrPct": _pct_delta(bm["tvdActualPr"], m["tvdActualPr"]) if pr_ok else None,
                "tvdEuclidPrPct": _pct_delta(bm["tvdEuclidPr"], m["tvdEuclidPr"]) if pr_ok else None,
                "tvdActualFtPct": _pct_delta(bm["tvdActualFt"], m["tvdActualFt"]) if ft_ok else None,
                "annualOpexSaving": (bm["annualOpex"] - m["annualOpex"]) if economics_ok else None,
                "annualOpexDeltaPct": _pct_delta(bm["annualOpex"], m["annualOpex"]) if economics_ok else None,
                "aisleEffectivenessPrDeltaPct": (
                    m["aisleEffectivenessPrPct"] - bm["aisleEffectivenessPrPct"]
                    if pr_ok
                    and m["aisleEffectivenessPrPct"] is not None
                    and bm["aisleEffectivenessPrPct"] is not None
                    else None
                ),
            }
        scen_rows.append(row)
    return {
        "caseId": case.case_id,
        "caseName": case.case_meta.get("caseName"),
        "evaluationPeriod": case.case_meta.get("evaluationPeriod"),
        "periodWorkHours": case.case_meta.get("periodWorkHours"),
        "periodsPerYear": case.case_meta.get("periodsPerYear"),
        "baselineScenarioId": baseline.scenario_id,
        "capexAssumption": {"key": "conceptualRelocationCapex", "value": capex, "authorityStatus": "candidate_not_approved"},
        "rankingRule": RANKING_RULE,
        "policyVersion": mp.POLICY_VERSION,
        "rankingRequest": {
            "requestedMetric": metric_request,
            "requestedScope": scope_request,
            "original": dict(request_audit) if request_audit else None,
            "caseDefaultMetric": resolved_request.case_default_metric,
            "appliedCaseDefault": resolved_request.applied_case_default,
            "overriddenCaseDefault": resolved_request.overridden_case_default,
            "notes": list(resolved_request.notes),
        },
        "rankingPolicy": policy,
        "activeMetricKey": policy["activeMetricKey"],
        "metricUnit": policy["metricUnit"],
        "comparabilityStatus": policy["comparabilityStatus"],
        "incomparableReasons": policy["incomparableReasons"],
        "requiresUserChoice": policy["requiresUserChoice"],
        "recommendedScenarioIds": policy["recommendedScenarioIds"],
        "isTie": policy["isTie"],
        "compareRankPctByMetric": policy["compareRankPctByMetric"],
        "scenarios": scen_rows,
    }
