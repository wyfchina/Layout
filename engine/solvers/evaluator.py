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
from engine.parsers.case_loader import CasePackage, ScenarioPackage
from engine.solvers import geometry as geo
from engine.solvers import metrics as mx
from engine.solvers import routing as rt

ENGINE_VERSION = "0.1.0"

AREA_EPS = 1e-6
DIST_EPS = 1e-9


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

    # 4) 空间与安全净距规则
    placement_by_role = {role_id_of(p): p for p in placements}
    for rule in anchors.get("spatialConstraintRules", []):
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


def evaluate_scenario(
    case: CasePackage,
    scenario: ScenarioPackage,
    *,
    engine_version: str = ENGINE_VERSION,
    subjective_mode: str | None = None,
    computed_at: str | None = None,
    input_hashes_override: dict[str, str | None] | None = None,
) -> EvaluationResult:
    """对单个情景执行确定性计算并返回通过 Schema 校验的回执。

    ``input_hashes_override`` 仅供**内存版候选布局**（阶段 3A 寻优候选、尚未落盘）使用：
    传入时用它替代从磁盘计算的 7 项输入哈希，其余计算口径完全不变；默认 ``None``
    保持阶段 1/2 行为逐位不变。
    """
    anchors = case.anchors
    case_meta = case.case_meta
    layout = scenario.layout

    roles = {r["id"]: r for r in anchors.get("manufacturingRoles", [])}
    equipments = {e["id"]: e for e in anchors.get("handlingEquipmentProfiles", [])}

    placements: list[dict[str, Any]] = list(layout.get("placements", []))
    placement_by_role = {str(p["targetRef"]["id"]): p for p in placements}
    world_polys = {str(p["targetRef"]["id"]): geo.placement_world_polygon(p) for p in placements}

    # 1) 强度聚合（第一阶段纯函数）
    computed_flows, aggregates, warnings = mx.compute_flow_states(anchors, case_meta, subjective_mode=subjective_mode)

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

    # 4) 搬运工时、台数、年化运行成本
    period_work_hours = float(case_meta["periodWorkHours"])
    periods_per_year = float(case_meta["periodsPerYear"])
    target_utilization = float(case_meta["targetUtilization"])

    hours_by_equipment: dict[str, float] = {}
    # 按锚点声明顺序登记所有被工艺/起止频次流引用的搬运设备型号
    for eqp in anchors.get("handlingEquipmentProfiles", []):
        refs = [f for f in flow_results if f.equipment_id == eqp["id"]]
        if refs:
            hours = sum(f.intensity * (f.trip_time_sec or 0.0) for f in refs if f.reachable) / 3600.0
            hours_by_equipment[str(eqp["id"])] = hours

    required_fleet = {eid: mx.required_fleet(h, period_work_hours, target_utilization) for eid, h in hours_by_equipment.items()}
    opex = mx.annual_opex(hours_by_equipment, equipments, periods_per_year)

    # 5) 几何违约检查
    violations = _evaluate_violations(anchors, layout, placements, world_polys, warnings)

    # 6) 通道段负荷与工位搬运强度汇总（不进冻结回执，供热力图与报表使用）
    edge_loads = mx.compute_edge_loads(flow_results, graph.edges)
    heatmap_summary = mx.compute_station_intensity(flow_results, anchors.get("manufacturingRoles", []))

    # 7) 组装计算回执
    hashes = (
        dict(input_hashes_override)
        if input_hashes_override is not None
        else compute_input_hashes(case.case_dir, scenario.scenario_dir)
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
RANKING_RULE = (
    "仅当硬约束违约为 0 且不可达流线为 0 时参与排名（isEligibleForRanking=true）；"
    "存在不可达流线时工时与年化运行成本口径不完整，其回收期与年度节约一律置空。"
)


def compare(scenario_results: list[EvaluationResult], case: CasePackage) -> dict[str, Any]:
    """多方案对比汇总（含排名资格、相对基线变化、CompareRank、投资回收期、通道负荷与工位强度）。"""
    if not scenario_results:
        return {"scenarios": []}
    baseline = None
    for r in scenario_results:
        if case.scenario(r.scenario_id).meta.get("scenarioType") == "baseline":
            baseline = r
            break
    if baseline is None:
        baseline = scenario_results[0]

    # 排名资格：硬约束违约与不可达流线都会让指标口径不完整，不参与排名
    eligible: dict[str, bool] = {}
    for r in scenario_results:
        hard_gate, _warning, unreachable = _kpi_counts(r)
        eligible[r.scenario_id] = hard_gate == 0 and unreachable == 0

    eligible_pr = [
        r.receipt["metrics"]["tvdActualPr"]
        for r in scenario_results
        if eligible[r.scenario_id] and r.receipt["metrics"]["tvdActualPr"] > 0
    ]
    min_actual_pr = min(eligible_pr) if eligible_pr else None

    capex_raw = case.assumption_value("conceptualRelocationCapex")
    capex = float(capex_raw) if isinstance(capex_raw, (int, float)) else None

    # 基线自身若有不可达流线，其 OPEX 口径同样不完整，任何相对基线的节约与回收期都不可信
    baseline_opex_complete = len(baseline.receipt["unreachableFlows"]) == 0
    base_intensity = {s.role_id: s.total_intensity for s in baseline.heatmap_summary}

    scen_rows: list[dict[str, Any]] = []
    for r in scenario_results:
        m = r.receipt["metrics"]
        meta = case.scenario(r.scenario_id).meta
        hard_gate, warning, unreachable = _kpi_counts(r)
        is_eligible = eligible[r.scenario_id]
        opex_comparable = baseline_opex_complete and unreachable == 0

        tvd_pr = m["tvdActualPr"]
        rank_pct = (
            min_actual_pr / tvd_pr * 100.0
            if is_eligible and min_actual_pr is not None and tvd_pr > 0
            else None
        )

        payback = None
        if r is not baseline and opex_comparable:
            payback = mx.payback_years(capex, baseline.receipt["metrics"]["annualOpex"], m["annualOpex"])

        heatmap_rows: list[dict[str, Any]] = []
        for s in r.heatmap_summary:
            item = s.to_dict()
            item["deltaTotalIntensity"] = round(s.total_intensity - base_intensity.get(s.role_id, 0.0), 6)
            heatmap_rows.append(item)

        row = {
            "scenarioId": r.scenario_id,
            "scenarioName": meta.get("scenarioName", r.scenario_id),
            "scenarioType": meta.get("scenarioType"),
            "authorityStatus": meta.get("authorityStatus"),
            "temporalGroup": meta.get("temporalGroup"),
            "metrics": m,
            "isEligibleForRanking": is_eligible,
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
        if r is not baseline:
            bm = baseline.receipt["metrics"]
            row["deltaVsBaseline"] = {
                "tvdActualPrPct": _pct_delta(bm["tvdActualPr"], m["tvdActualPr"]),
                "tvdEuclidPrPct": _pct_delta(bm["tvdEuclidPr"], m["tvdEuclidPr"]),
                "tvdActualFtPct": _pct_delta(bm["tvdActualFt"], m["tvdActualFt"]),
                "annualOpexSaving": (bm["annualOpex"] - m["annualOpex"]) if opex_comparable else None,
                "annualOpexDeltaPct": _pct_delta(bm["annualOpex"], m["annualOpex"]) if opex_comparable else None,
                "aisleEffectivenessPrDeltaPct": (
                    m["aisleEffectivenessPrPct"] - bm["aisleEffectivenessPrPct"]
                    if m["aisleEffectivenessPrPct"] is not None and bm["aisleEffectivenessPrPct"] is not None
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
        "scenarios": scen_rows,
    }
