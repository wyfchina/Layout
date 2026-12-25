"""无副作用敏感性压测与轻量高峰拥堵推演（阶段 3A）。

本模块全部为**纯内存推演**：只读取案例包与情景视图，不写盘、不写库、不改动
``cases/`` 与 ``output/``，也不向回执台账写入任何记录。所有推演结果均显式标记
``isHypothetical: true``，其内部回执仅用于提取指标，不会被持久化。

三类压测（对应设计 §3.1）：

- :func:`volume_sweep`：按倍率缩放流强度，观察总距、分设备工时、负荷率、需求台数与年化 OPEX；
- :func:`edge_closure`：临时移除指定通道边后重算，观察总距增幅、新增不可达流线与工时增量；
- :func:`fleet_reduction`：按 ``{equipmentId, deltaQty}`` 调整可用台数，观察负荷率分级与台数缺口。

高峰拥堵（对应设计 §3.2）：优先读取 ``views/des_sim.json``，缺失时回退到
``case.yaml`` 的 ``periodWorkHours``、``assumptions.json`` 的 ``conceptualPeakFactor``
（显式标注「基于未批准假设」）与按走廊净宽给出的默认参考通行能力。
"""

from __future__ import annotations

import copy
import dataclasses
from typing import Any, Sequence

from engine.parsers.case_loader import CasePackage, ScenarioPackage
from engine.solvers import metrics as mx
from engine.solvers import routing as rt
from engine.solvers.evaluator import ENGINE_VERSION, EvaluationResult, evaluate_scenario

DEFAULT_MULTIPLIERS: tuple[float, ...] = (0.8, 1.0, 1.2, 1.5)

#: 负荷率分级阈值（设计 §3.1 / §3.2）
LOAD_APPROACHING_PCT = 85.0
LOAD_OVER_PCT = 100.0
#: 高峰饱和度分级阈值
RHO_AMBER = 0.85
RHO_RED = 1.0
#: 默认参考通行能力（车次/小时）：净宽 ≥ 3.0m 取 30，否则取 15
DEFAULT_CAPACITY_WIDE_TRIPS_PER_HR = 30.0
DEFAULT_CAPACITY_NARROW_TRIPS_PER_HR = 15.0
DEFAULT_CAPACITY_WIDTH_M = 3.0

LOAD_GRADE_LABELS = {"normal": "正常", "approaching": "逼近上限", "over": "超限"}
RHO_GRADE_LABELS = {"green": "余量充足", "amber": "逼近上限", "red": "高峰瓶颈"}


# ---------------------------------------------------------------------------
# 内部辅助
# ---------------------------------------------------------------------------


def _hypothetical_case(case: CasePackage, anchors: dict[str, Any]) -> CasePackage:
    """构造仅替换主锚点的内存案例包（磁盘文件零改动）。"""
    return dataclasses.replace(case, anchors=anchors)


def _hypothetical_scenario(scenario: ScenarioPackage, layout: dict[str, Any]) -> ScenarioPackage:
    """构造仅替换 ``layout_2d`` 视图的内存情景包（磁盘文件零改动）。"""
    return dataclasses.replace(scenario, views={**scenario.views, "layout_2d": layout})


def _evaluate(
    case: CasePackage,
    scenario: ScenarioPackage,
    *,
    subjective_mode: str | None,
    computed_at: str | None,
    engine_version: str,
) -> EvaluationResult:
    return evaluate_scenario(
        case,
        scenario,
        engine_version=engine_version,
        subjective_mode=subjective_mode,
        computed_at=computed_at,
    )


def _tvd_block(result: EvaluationResult) -> dict[str, float]:
    metrics = result.receipt["metrics"]
    pr = float(metrics["tvdActualPr"])
    ft = float(metrics["tvdActualFt"])
    su = float(metrics["tvdActualSu"])
    return {"PR": pr, "FT": ft, "SU": su, "total": pr + ft + su}


def _load_grade(utilization_pct: float | None) -> tuple[str, str]:
    if utilization_pct is None:
        return "over", LOAD_GRADE_LABELS["over"]
    if utilization_pct > LOAD_OVER_PCT:
        return "over", LOAD_GRADE_LABELS["over"]
    if utilization_pct >= LOAD_APPROACHING_PCT:
        return "approaching", LOAD_GRADE_LABELS["approaching"]
    return "normal", LOAD_GRADE_LABELS["normal"]


def _equipment_by_id(case: CasePackage) -> dict[str, dict[str, Any]]:
    return {str(e["id"]): e for e in case.anchors.get("handlingEquipmentProfiles", [])}


def _load_rows(
    case: CasePackage,
    result: EvaluationResult,
    *,
    qty_override: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    """按设备计算负荷率与需求台数缺口。"""
    metrics = result.receipt["metrics"]
    hours_by_equipment = metrics["handlingHoursByEquipment"]
    required_by_equipment = metrics["requiredFleetByEquipment"]
    period_work_hours = float(case.case_meta["periodWorkHours"])
    equipments = _equipment_by_id(case)
    rows: list[dict[str, Any]] = []
    for eqp_id, hours in hours_by_equipment.items():
        eqp = equipments.get(eqp_id, {})
        base_qty = int(eqp.get("fleetAvailableQty", 0) or 0)
        available_qty = base_qty if qty_override is None else int(qty_override.get(eqp_id, base_qty))
        available_qty = max(0, available_qty)
        required_qty = int(required_by_equipment.get(eqp_id, 0) or 0)
        utilization_pct = (
            float(hours) / (available_qty * period_work_hours) * 100.0 if available_qty > 0 else None
        )
        grade, grade_label = _load_grade(utilization_pct)
        rows.append(
            {
                "equipmentId": eqp_id,
                "displayName": str(eqp.get("displayName", eqp_id)),
                "transportMode": str(eqp.get("transportMode", "")),
                "baselineAvailableQty": base_qty,
                "availableQty": available_qty,
                "requiredFleet": required_qty,
                "handlingHours": round(float(hours), 6),
                "periodWorkHours": period_work_hours,
                "utilizationPct": round(utilization_pct, 6) if utilization_pct is not None else None,
                "grade": grade,
                "gradeLabel": grade_label,
                "shortfallQty": max(0, required_qty - available_qty),
            }
        )
    return rows


def _find_assumption(case: CasePackage, assumption_key: str) -> dict[str, Any] | None:
    for item in case.assumptions.get("assumptions", []):
        if item.get("assumptionKey") == assumption_key:
            return item
    return None


# ---------------------------------------------------------------------------
# 1) 产量波动扫表
# ---------------------------------------------------------------------------


def _scaled_anchors(
    anchors: dict[str, Any], multiplier: float, material_ids: Sequence[str] | None
) -> dict[str, Any]:
    """按倍率缩放流强度来源（内存深拷贝，不触碰磁盘）。"""
    scaled = copy.deepcopy(anchors)
    selected = {str(mid) for mid in material_ids} if material_ids else None

    for material in scaled.get("materialDefinitions", []):
        if selected is None or str(material["id"]) in selected:
            material["plannedVolumePerPeriod"] = float(material.get("plannedVolumePerPeriod", 0.0)) * multiplier

    for flow in scaled.get("materialFlowSpecs", []):
        if flow.get("flowType") != "from_to_trip":
            continue
        if selected is not None:
            ref = flow.get("materialRef")
            if ref is None or str(ref.get("id")) not in selected:
                continue
        flow["tripCountPerPeriod"] = float(flow.get("tripCountPerPeriod", 0.0)) * multiplier
    return scaled


def volume_sweep(
    case: CasePackage,
    scenario: ScenarioPackage,
    *,
    multipliers: Sequence[float] = DEFAULT_MULTIPLIERS,
    material_ids: Sequence[str] | None = None,
    subjective_mode: str | None = None,
    computed_at: str | None = None,
    engine_version: str = ENGINE_VERSION,
) -> dict[str, Any]:
    """按倍率数组缩放流强度并输出指标矩阵与需求台数跳变临界倍率。"""
    ordered = sorted(float(m) for m in multipliers)
    if not ordered:
        raise ValueError("multipliers 不能为空。")
    if any(m <= 0 for m in ordered):
        raise ValueError("multipliers 必须全部为正数。")

    rows: list[dict[str, Any]] = []
    warnings: list[str] = []
    for multiplier in ordered:
        scaled_case = _hypothetical_case(case, _scaled_anchors(case.anchors, multiplier, material_ids))
        result = _evaluate(
            scaled_case,
            scenario,
            subjective_mode=subjective_mode,
            computed_at=computed_at,
            engine_version=engine_version,
        )
        metrics = result.receipt["metrics"]
        load_rows = _load_rows(case, result)
        rows.append(
            {
                "multiplier": multiplier,
                "tvdActual": {k: round(v, 6) for k, v in _tvd_block(result).items()},
                "handlingHoursByEquipment": {
                    k: round(float(v), 6) for k, v in metrics["handlingHoursByEquipment"].items()
                },
                "requiredFleetByEquipment": dict(metrics["requiredFleetByEquipment"]),
                "loadRatioByEquipment": load_rows,
                "annualOpex": round(float(metrics["annualOpex"]), 6),
                "unreachableFlowCount": len(result.receipt["unreachableFlows"]),
                "warnings": list(result.warnings),
            }
        )
        warnings.extend(result.warnings)

    # 需求台数跳变临界倍率：与相邻更低倍率相比 requiredFleet 发生变化的倍率
    fleet_step_changes: list[dict[str, Any]] = []
    for previous, current in zip(rows, rows[1:]):
        for eqp_id, qty in current["requiredFleetByEquipment"].items():
            previous_qty = int(previous["requiredFleetByEquipment"].get(eqp_id, 0) or 0)
            if int(qty) != previous_qty:
                fleet_step_changes.append(
                    {
                        "multiplier": current["multiplier"],
                        "previousMultiplier": previous["multiplier"],
                        "equipmentId": eqp_id,
                        "fromQty": previous_qty,
                        "toQty": int(qty),
                    }
                )

    return {
        "mode": "volume_sweep",
        "caseId": case.case_id,
        "scenarioId": scenario.scenario_id,
        "isHypothetical": True,
        "materialIds": [str(m) for m in material_ids] if material_ids else None,
        "multipliers": ordered,
        "rows": rows,
        "fleetStepChanges": fleet_step_changes,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# 2) 主干道临时封闭
# ---------------------------------------------------------------------------


def edge_closure(
    case: CasePackage,
    scenario: ScenarioPackage,
    *,
    closed_edge_ids: Sequence[str],
    subjective_mode: str | None = None,
    computed_at: str | None = None,
    engine_version: str = ENGINE_VERSION,
) -> dict[str, Any]:
    """临时移除指定通道边后重算，输出总距增幅、新增不可达流线与工时增量。"""
    requested = [str(eid) for eid in closed_edge_ids]
    if not requested:
        raise ValueError("closedEdgeIds 不能为空。")

    baseline = _evaluate(
        case, scenario, subjective_mode=subjective_mode, computed_at=computed_at, engine_version=engine_version
    )

    layout = copy.deepcopy(scenario.layout)
    edges = layout.get("aisleGraph", {}).get("edges", [])
    existing = {str(edge["edgeId"]) for edge in edges}
    missing = [eid for eid in requested if eid not in existing]
    effective = [eid for eid in requested if eid in existing]
    layout["aisleGraph"]["edges"] = [edge for edge in edges if str(edge["edgeId"]) not in set(effective)]

    closed_scenario = _hypothetical_scenario(scenario, layout)
    closed = _evaluate(
        case,
        closed_scenario,
        subjective_mode=subjective_mode,
        computed_at=computed_at,
        engine_version=engine_version,
    )

    base_flows = {f.flow_id: f for f in baseline.flows}
    newly_unreachable: list[dict[str, Any]] = []
    rerouted: list[dict[str, Any]] = []
    for flow in closed.flows:
        base_flow = base_flows.get(flow.flow_id)
        if base_flow is None:  # pragma: no cover - 防御性
            continue
        if base_flow.reachable and not flow.reachable:
            newly_unreachable.append(
                {
                    "flowId": flow.flow_id,
                    "flowCode": flow.flow_code,
                    "displayName": flow.display_name,
                    "fromRoleId": flow.from_role_id,
                    "toRoleId": flow.to_role_id,
                    "transportMode": flow.transport_mode,
                    "intensity": flow.intensity,
                    "reasonCode": flow.reason_code,
                    "detail": flow.detail,
                }
            )
        elif base_flow.reachable and flow.reachable:
            base_distance = float(base_flow.actual_distance_m or 0.0)
            closed_distance = float(flow.actual_distance_m or 0.0)
            if abs(closed_distance - base_distance) > 1e-9:
                rerouted.append(
                    {
                        "flowId": flow.flow_id,
                        "flowCode": flow.flow_code,
                        "displayName": flow.display_name,
                        "transportMode": flow.transport_mode,
                        "baselineDistanceM": round(base_distance, 6),
                        "closedDistanceM": round(closed_distance, 6),
                        "deltaM": round(closed_distance - base_distance, 6),
                    }
                )

    base_tvd = _tvd_block(baseline)
    closed_tvd = _tvd_block(closed)
    base_hours = {k: float(v) for k, v in baseline.receipt["metrics"]["handlingHoursByEquipment"].items()}
    closed_hours = {k: float(v) for k, v in closed.receipt["metrics"]["handlingHoursByEquipment"].items()}
    hours_delta = {
        eqp_id: round(closed_hours.get(eqp_id, 0.0) - base_hours.get(eqp_id, 0.0), 6)
        for eqp_id in sorted(set(base_hours) | set(closed_hours))
    }

    warnings = list(closed.warnings)
    if missing:
        warnings.append(f"以下封闭请求在通道图中不存在，已忽略：{', '.join(missing)}。")

    return {
        "mode": "edge_closure",
        "caseId": case.case_id,
        "scenarioId": scenario.scenario_id,
        "isHypothetical": True,
        "closedEdgeIds": effective,
        "missingEdgeIds": missing,
        "baseline": {
            "tvdActual": {k: round(v, 6) for k, v in base_tvd.items()},
            "handlingHoursByEquipment": {k: round(v, 6) for k, v in base_hours.items()},
            "annualOpex": round(float(baseline.receipt["metrics"]["annualOpex"]), 6),
            "unreachableFlowCount": len(baseline.receipt["unreachableFlows"]),
        },
        "closed": {
            "tvdActual": {k: round(v, 6) for k, v in closed_tvd.items()},
            "handlingHoursByEquipment": {k: round(v, 6) for k, v in closed_hours.items()},
            "annualOpex": round(float(closed.receipt["metrics"]["annualOpex"]), 6),
            "unreachableFlowCount": len(closed.receipt["unreachableFlows"]),
        },
        "tvdActualDelta": {k: round(closed_tvd[k] - base_tvd[k], 6) for k in base_tvd},
        "tvdActualIncreasePct": (
            round((closed_tvd["total"] - base_tvd["total"]) / base_tvd["total"] * 100.0, 6)
            if base_tvd["total"] > 0
            else None
        ),
        "newlyUnreachableFlows": newly_unreachable,
        "reroutedFlows": rerouted,
        "handlingHoursDeltaByEquipment": hours_delta,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# 3) 设备减配演练
# ---------------------------------------------------------------------------


def fleet_reduction(
    case: CasePackage,
    scenario: ScenarioPackage,
    *,
    fleet_delta: Sequence[dict[str, Any]],
    subjective_mode: str | None = None,
    computed_at: str | None = None,
    engine_version: str = ENGINE_VERSION,
) -> dict[str, Any]:
    """按 ``{equipmentId, deltaQty}`` 调整可用台数，输出负荷率分级与台数缺口。"""
    if not fleet_delta:
        raise ValueError("fleetDelta 不能为空。")

    baseline = _evaluate(
        case, scenario, subjective_mode=subjective_mode, computed_at=computed_at, engine_version=engine_version
    )
    equipments = _equipment_by_id(case)
    warnings: list[str] = []
    qty_override: dict[str, int] = {}
    normalized_delta: list[dict[str, Any]] = []
    for item in fleet_delta:
        eqp_id = str(item["equipmentId"])
        delta = int(item["deltaQty"])
        if eqp_id not in equipments:
            warnings.append(f"设备 {eqp_id} 未在主锚点中登记，已忽略。")
            continue
        base_qty = int(equipments[eqp_id].get("fleetAvailableQty", 0) or 0)
        adjusted = max(0, base_qty + delta)
        qty_override[eqp_id] = adjusted
        normalized_delta.append(
            {"equipmentId": eqp_id, "deltaQty": delta, "baselineQty": base_qty, "adjustedQty": adjusted}
        )

    rows = _load_rows(case, baseline, qty_override=qty_override or None)
    return {
        "mode": "fleet_reduction",
        "caseId": case.case_id,
        "scenarioId": scenario.scenario_id,
        "isHypothetical": True,
        "fleetDelta": normalized_delta,
        "rows": rows,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# 4) 高峰通道拥堵估算
# ---------------------------------------------------------------------------


def _rho_grade(rho: float) -> tuple[str, str]:
    if rho > RHO_RED:
        return "red", RHO_GRADE_LABELS["red"]
    if rho >= RHO_AMBER:
        return "amber", RHO_GRADE_LABELS["amber"]
    return "green", RHO_GRADE_LABELS["green"]


def congestion(
    case: CasePackage,
    scenario: ScenarioPackage,
    *,
    peak_factor_override: float | None = None,
    subjective_mode: str | None = None,
    computed_at: str | None = None,
    engine_version: str = ENGINE_VERSION,
) -> dict[str, Any]:
    """测算每段通道的高峰饱和度并合并输出混行/逆流交叉冲突。"""
    baseline = _evaluate(
        case, scenario, subjective_mode=subjective_mode, computed_at=computed_at, engine_version=engine_version
    )
    des_sim = scenario.view("des_sim")
    has_des_sim = des_sim is not None
    warnings: list[str] = []

    # 1) 周期工时与尖峰系数
    if has_des_sim:
        calendar = des_sim.get("shiftCalendar", {}) or {}
        period_work_hours = float(calendar.get("shiftsPerDay", 1)) * float(calendar.get("hoursPerShift", 0.0))
        if period_work_hours <= 0:
            period_work_hours = float(case.case_meta["periodWorkHours"])
            warnings.append("des_sim.json 的 shiftCalendar 无有效班次工时，已回退到 case.yaml 的 periodWorkHours。")
    else:
        period_work_hours = float(case.case_meta["periodWorkHours"])

    peak_assumption = _find_assumption(case, "conceptualPeakFactor")
    if peak_factor_override is not None:
        peak_factor = float(peak_factor_override)
        peak_factor_source = "request_override"
        is_unapproved = True
        unapproved_note = f"基于未批准假设：尖峰系数 {peak_factor} 由请求参数覆盖，未经实测班次到发曲线确认。"
    elif has_des_sim and des_sim.get("peakFactor") is not None:
        peak_factor = float(des_sim["peakFactor"])
        peak_factor_source = "views/des_sim.json"
        is_unapproved = False
        unapproved_note = None
    elif peak_assumption is not None:
        peak_factor = float(peak_assumption.get("value", 1.0))
        peak_factor_source = "assumptions.json:conceptualPeakFactor"
        is_unapproved = str(peak_assumption.get("authorityStatus")) != "approved"
        unapproved_note = (
            f"基于未批准假设：尖峰系数 {peak_factor} 取自 assumptions.json 的 conceptualPeakFactor"
            f"（authorityStatus={peak_assumption.get('authorityStatus')}），待实测班次到发曲线确认。"
        )
    else:
        peak_factor = 1.0
        peak_factor_source = "default"
        is_unapproved = True
        unapproved_note = "基于未批准假设：案例包未提供尖峰系数，已按 1.0（无尖峰）推演。"

    if not has_des_sim:
        warnings.append(
            "情景缺少 views/des_sim.json：已回退到 case.yaml 的 periodWorkHours、assumptions.json 的 "
            "conceptualPeakFactor 与按净宽给出的默认参考通行能力。"
        )

    # 2) 通行能力来源
    capacity_by_edge: dict[str, float] = {}
    if has_des_sim:
        for item in des_sim.get("aisleCapacities", []) or []:
            capacity_by_edge[str(item["edgeId"])] = float(item["capacityTripsPerHr"])
    capacity_source = "des_sim" if capacity_by_edge else "default_reference"

    # 3) 逐边饱和度
    graph = rt.RoadGraph(scenario.layout)
    crossing = mx.compute_crossings(baseline.flows, graph.edges)
    conflicts_by_edge: dict[str, list[str]] = {}
    for conflict in crossing["crossingConflicts"]:
        conflicts_by_edge.setdefault(str(conflict["edgeId"]), []).append(str(conflict["conflictType"]))

    loads_by_edge = {load.edge_id: load for load in baseline.edge_loads}
    edge_rows: list[dict[str, Any]] = []
    for edge in graph.edges:
        load = loads_by_edge.get(edge.edge_id)
        period_trips = float(load.total_trips) if load is not None else 0.0
        if edge.edge_id in capacity_by_edge:
            capacity = capacity_by_edge[edge.edge_id]
            edge_capacity_source = "des_sim"
        else:
            capacity = (
                DEFAULT_CAPACITY_WIDE_TRIPS_PER_HR
                if float(edge.width_m) >= DEFAULT_CAPACITY_WIDTH_M
                else DEFAULT_CAPACITY_NARROW_TRIPS_PER_HR
            )
            edge_capacity_source = "default_reference"
        peak_trips_per_hr = (period_trips / period_work_hours) * peak_factor if period_work_hours > 0 else 0.0
        rho = peak_trips_per_hr / capacity if capacity > 0 else 0.0
        grade, grade_label = _rho_grade(rho)
        edge_rows.append(
            {
                "edgeId": edge.edge_id,
                "widthM": float(edge.width_m),
                "periodTrips": round(period_trips, 6),
                "peakTripsPerHr": round(peak_trips_per_hr, 6),
                "capacityTripsPerHr": round(capacity, 6),
                "capacitySource": edge_capacity_source,
                "rhoPeak": round(rho, 6),
                "grade": grade,
                "gradeLabel": grade_label,
                "conflictTypes": sorted(set(conflicts_by_edge.get(edge.edge_id, []))),
            }
        )

    # 4) 设备可用度折算（MTBF / (MTBF + MTTR)）
    equipments = _equipment_by_id(case)
    hours_by_equipment = {
        k: float(v) for k, v in baseline.receipt["metrics"]["handlingHoursByEquipment"].items()
    }
    required_by_equipment = baseline.receipt["metrics"]["requiredFleetByEquipment"]
    reliability_rows: list[dict[str, Any]] = []
    if has_des_sim:
        for item in des_sim.get("equipmentReliability", []) or []:
            eqp_id = str(item["targetRef"]["id"])
            mtbf = float(item["mtbfSec"])
            mttr = float(item["mttrSec"])
            availability = mtbf / (mtbf + mttr) if (mtbf + mttr) > 0 else 0.0
            eqp = equipments.get(eqp_id, {})
            base_qty = int(eqp.get("fleetAvailableQty", 0) or 0)
            effective_qty = base_qty * availability
            hours = hours_by_equipment.get(eqp_id, 0.0)
            effective_utilization = (
                hours / (effective_qty * period_work_hours) * 100.0
                if effective_qty > 0 and period_work_hours > 0
                else None
            )
            grade, grade_label = _load_grade(effective_utilization)
            reliability_rows.append(
                {
                    "equipmentId": eqp_id,
                    "displayName": str(eqp.get("displayName", eqp_id)),
                    "mtbfSec": mtbf,
                    "mttrSec": mttr,
                    "availability": round(availability, 6),
                    "baselineAvailableQty": base_qty,
                    "effectiveAvailableQty": round(effective_qty, 6),
                    "requiredFleet": int(required_by_equipment.get(eqp_id, 0) or 0),
                    "handlingHours": round(hours, 6),
                    "effectiveUtilizationPct": (
                        round(effective_utilization, 6) if effective_utilization is not None else None
                    ),
                    "grade": grade,
                    "gradeLabel": grade_label,
                }
            )

    red = [row["edgeId"] for row in edge_rows if row["grade"] == "red"]
    amber = [row["edgeId"] for row in edge_rows if row["grade"] == "amber"]
    green = [row["edgeId"] for row in edge_rows if row["grade"] == "green"]

    return {
        "caseId": case.case_id,
        "scenarioId": scenario.scenario_id,
        "isHypothetical": True,
        "hasDesSim": has_des_sim,
        "assumptions": {
            "periodWorkHours": period_work_hours,
            "peakFactor": peak_factor,
            "peakFactorSource": peak_factor_source,
            "isUnapprovedAssumption": is_unapproved,
            "unapprovedNote": unapproved_note,
            "capacitySource": capacity_source,
            "shiftCalendar": (des_sim.get("shiftCalendar") if has_des_sim else None),
        },
        "edgeCongestion": edge_rows,
        "summary": {
            "maxRhoPeak": round(max((row["rhoPeak"] for row in edge_rows), default=0.0), 6),
            "redCount": len(red),
            "amberCount": len(amber),
            "greenCount": len(green),
            "bottleneckEdgeIds": red,
            "approachingEdgeIds": amber,
        },
        "crossingConflicts": crossing["crossingConflicts"],
        "crossingSummary": crossing["summary"],
        "equipmentReliability": reliability_rows,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# 统一分发（供 REST 接口 #22 使用）
# ---------------------------------------------------------------------------


def run_sensitivity(
    case: CasePackage,
    scenario: ScenarioPackage,
    *,
    mode: str,
    multipliers: Sequence[float] | None = None,
    material_ids: Sequence[str] | None = None,
    closed_edge_ids: Sequence[str] | None = None,
    fleet_delta: Sequence[dict[str, Any]] | None = None,
    subjective_mode: str | None = None,
    computed_at: str | None = None,
    engine_version: str = ENGINE_VERSION,
) -> dict[str, Any]:
    """按 ``mode`` 分发到三类压测（``volume_sweep`` / ``edge_closure`` / ``fleet_reduction``）。"""
    if mode == "volume_sweep":
        return volume_sweep(
            case,
            scenario,
            multipliers=multipliers or DEFAULT_MULTIPLIERS,
            material_ids=material_ids,
            subjective_mode=subjective_mode,
            computed_at=computed_at,
            engine_version=engine_version,
        )
    if mode == "edge_closure":
        if not closed_edge_ids:
            raise ValueError("edge_closure 模式必须提供 closedEdgeIds。")
        return edge_closure(
            case,
            scenario,
            closed_edge_ids=closed_edge_ids,
            subjective_mode=subjective_mode,
            computed_at=computed_at,
            engine_version=engine_version,
        )
    if mode == "fleet_reduction":
        if not fleet_delta:
            raise ValueError("fleet_reduction 模式必须提供 fleetDelta。")
        return fleet_reduction(
            case,
            scenario,
            fleet_delta=fleet_delta,
            subjective_mode=subjective_mode,
            computed_at=computed_at,
            engine_version=engine_version,
        )
    raise ValueError(f"不支持的敏感性模式：{mode}")
