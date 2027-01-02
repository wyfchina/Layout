"""阶段 6A-1 任务一：真实搬运双口径核算（重车 + 空车回程）。

在阶段 1 确定性基准口径之上叠加三处真实物流修正，全部为**假设推演**（``isHypothetical=True``）：

1. **装载率** ``η ∈ (0, 1]``：工艺路线流的有效车次 ``= Q × α / (U × η)``（等价于
   ``基准强度 / η``），可选向上取整；``from_to_trip`` 默认不套用装载率；
2. **空车回程** ``γ ∈ [0, 1]``：非主观流线按 ``有效车次 × γ`` 生成空驶车次，在**同一通道图**上
   以「原终点端口 → 原起点端口」反向寻路（同一设备通行包络、同一阻断障碍、**无**正向必经途经点）；
   传送带类设备（``transportMode == "conveyor"``）默认 γ=0；
3. **诚实门控**：任何不可达（重车或空车回程）都不静默丢弃，计入 ``unreachable*Count``，
   并使 ``opexComparable=False``、``annualOpexDelta=None``。

硬性不变量（退化恒等式）：``load_factor=1.0, ceil_trips=False, empty_return_ratio=0.0``
时 ``tvdTotalM`` / ``equipmentSummary[*].totalHours`` / ``annualOpexTotal`` 与阶段 1 基准逐位一致。

本模块只读案例包与情景视图，**不写盘**、不触碰冻结回执结构。
"""

from __future__ import annotations

import math
from typing import Any

from engine.parsers.case_loader import CasePackage, ScenarioPackage
from engine.solvers import geometry as geo
from engine.solvers import metric_policy as mp
from engine.solvers import metrics as mx
from engine.solvers import routing as rt
from engine.solvers import sensitivity as sn
from engine.solvers.evaluator import (
    ENGINE_VERSION,
    _resolve_port_point,
    evaluate_scenario,
    resolve_effective_config,
)

#: 数值输出统一保留的小数位（与既有热力图 / 通道负荷口径一致）
ROUND_DIGITS = 6
#: 向上取整的浮点保护（避免 14.000000000000002 被抬成 15）
CEIL_EPS = 1e-9
#: 传送带类设备不产生空车回程
NO_EMPTY_RETURN_MODES: frozenset[str] = frozenset({"conveyor"})
#: 空驶速度折算系数允许区间
EMPTY_SPEED_MULTIPLIER_RANGE: tuple[float, float] = (0.5, 2.0)


# ---------------------------------------------------------------------------
# 参数校验（越界一律抛 ValueError，原因用中文）
# ---------------------------------------------------------------------------


def _validate_ratio(value: Any, label: str, *, allow_zero: bool) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} 必须是数值，收到：{value!r}。")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{label} 必须是有限数值，收到：{value!r}。")
    lower_ok = number >= 0.0 if allow_zero else number > 0.0
    if not lower_ok or number > 1.0:
        bound = "[0.0, 1.0]" if allow_zero else "(0.0, 1.0]"
        raise ValueError(f"{label} 必须落在 {bound} 区间内，收到：{number}。")
    return number


def _validate_equipment_map(
    raw: dict[str, float] | None,
    label: str,
    known_ids: set[str],
    *,
    allow_zero: bool,
) -> dict[str, float]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"{label} 必须是「设备 ID → 数值」的映射，收到：{type(raw).__name__}。")
    resolved: dict[str, float] = {}
    for key, value in raw.items():
        equipment_id = str(key)
        if equipment_id not in known_ids:
            raise ValueError(f"{label} 中的设备 ID「{equipment_id}」未在本案例的搬运设备中登记。")
        resolved[equipment_id] = _validate_ratio(value, f"{label}（设备 {equipment_id}）", allow_zero=allow_zero)
    return resolved


def _validate_bool(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{label} 必须是布尔值，收到：{value!r}。")
    return value


def _validate_speed_multiplier(value: Any) -> float:
    label = "空驶速度折算系数 emptySpeedMultiplier"
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} 必须是数值，收到：{value!r}。")
    number = float(value)
    low, high = EMPTY_SPEED_MULTIPLIER_RANGE
    if not math.isfinite(number) or number < low or number > high:
        raise ValueError(f"{label} 必须落在 [{low}, {high}] 区间内，收到：{value!r}。")
    return number


def _validate_subjective_mode(value: Any) -> str | None:
    if value is None:
        return None
    mode = str(value)
    if mode not in mx.VALID_SUBJECTIVE_MODES:
        raise ValueError(f"主观评分模式 subjectiveMode 仅支持 {list(mx.VALID_SUBJECTIVE_MODES)}，收到：{mode!r}。")
    return mode


# ---------------------------------------------------------------------------
# 数值工具
# ---------------------------------------------------------------------------


def _r(value: float | None) -> float | None:
    return None if value is None else round(float(value), ROUND_DIGITS)


def _pct_delta(base: float, candidate: float) -> float | None:
    if base <= 0:
        return None
    return (candidate - base) / base * 100.0


def _load_grade(utilization_pct: float | None) -> tuple[str, str]:
    """复用 ``sensitivity`` 的 85% / 100% 负荷分级口径。"""
    if utilization_pct is None:
        return "over", sn.LOAD_GRADE_LABELS["over"]
    if utilization_pct > sn.LOAD_OVER_PCT:
        return "over", sn.LOAD_GRADE_LABELS["over"]
    if utilization_pct >= sn.LOAD_APPROACHING_PCT:
        return "approaching", sn.LOAD_GRADE_LABELS["approaching"]
    return "normal", sn.LOAD_GRADE_LABELS["normal"]


def _effective_trips(base_trips: float, eta: float, *, ceil_trips: bool) -> float:
    raw = base_trips / eta
    if not ceil_trips:
        return raw
    return float(math.ceil(raw - CEIL_EPS))


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------


def evaluate_realistic_logistics(
    case: CasePackage,
    scenario: ScenarioPackage,
    *,
    load_factor: float = 1.0,
    load_factor_by_equipment: dict[str, float] | None = None,
    ceil_trips: bool = True,
    apply_load_factor_to_from_to: bool = False,
    empty_return_ratio: float = 0.0,
    empty_return_ratio_by_equipment: dict[str, float] | None = None,
    empty_speed_multiplier: float = 1.0,
    subjective_mode: str | None = None,
    flow_scope: str | None = None,
) -> dict[str, Any]:
    """对单个情景执行真实搬运双口径核算，返回可直接序列化的业务字典。

    返回结构::

        {caseId, scenarioId, engineVersion, isHypothetical, inputHashes, assumptions,
         baseline, realistic, delta, flows[], equipmentSummary[], edgeLoads[], warnings[],
         policyVersion, logisticsScope, excludedSubjectiveFlowCount}

    任何参数越界都抛 :class:`ValueError`（中文原因），由接口层转 422。

    阶段 7A-1：真实物流属「需确定来源的动作」，统一调用
    ``resolve_effective_logistics_sources(..., require_resolved_physical=True)``；
    PR/FT 未定时抛 ``AMBIGUOUS_PR_FT_OVERLAP``（接口层转 422），绝不静默择一。
    逐条流线排除主观关系（SU）并返回 ``excludedSubjectiveFlowCount``；SU 对物理
    距离、工时、台数与年运行成本贡献恒为零。
    """
    anchors = case.anchors
    case_meta = case.case_meta
    layout = scenario.layout

    equipments = {str(e["id"]): e for e in anchors.get("handlingEquipmentProfiles", [])}
    known_ids = set(equipments)

    eta_global = _validate_ratio(load_factor, "装载率 loadFactor", allow_zero=False)
    eta_by_equipment = _validate_equipment_map(
        load_factor_by_equipment, "分设备装载率 loadFactorByEquipment", known_ids, allow_zero=False
    )
    use_ceil = _validate_bool(ceil_trips, "车次取整 ceilTrips")
    apply_eta_to_ft = _validate_bool(apply_load_factor_to_from_to, "起止频次套用装载率 applyLoadFactorToFromTo")
    gamma_global = _validate_ratio(empty_return_ratio, "空车回程比例 emptyReturnRatio", allow_zero=True)
    gamma_by_equipment = _validate_equipment_map(
        empty_return_ratio_by_equipment,
        "分设备空车回程比例 emptyReturnRatioByEquipment",
        known_ids,
        allow_zero=True,
    )
    speed_multiplier = _validate_speed_multiplier(empty_speed_multiplier)
    mode = _validate_subjective_mode(subjective_mode)

    # 0) 阶段 7A-1：生效来源裁决（需确定来源的动作 → 未定即阻断）
    config = resolve_effective_config(
        case,
        scenario,
        subjective_mode=mode,
        flow_scope=flow_scope,
        require_resolved_physical=True,
        require_complete_conversion=True,
    )
    sources = config["sources"]
    allowed_types = set(sources.active_physical_flow_types)

    # 1) 阶段 1 基准（同一主观评分模式 + 同一生效来源），用于退化恒等式与差值
    baseline_result = evaluate_scenario(case, scenario, subjective_mode=mode, flow_scope=flow_scope)

    # 2) 复算流线状态以取回端口 ID（基准回执的 FlowEvaluation 不携带端口）
    computed_flows, _aggregates, _flow_warnings, _applied, _errors = mx.compute_flow_states_detailed(
        anchors, case_meta, subjective_mode=mode
    )
    baseline_by_flow = {fe.flow_id: fe for fe in baseline_result.flows}
    excluded_subjective = 0
    scoped_pairs: list[tuple[mx.ComputedFlow, Any]] = []
    for cf in computed_flows:
        if cf.flow_type == "subjective_opinion":
            excluded_subjective += 1
            continue
        if cf.flow_type not in allowed_types:
            continue
        fe = baseline_by_flow.get(cf.flow_id)
        if fe is None:  # pragma: no cover - 防御性
            continue
        scoped_pairs.append((cf, fe))

    graph = rt.RoadGraph(layout)
    blocking = rt.blocking_obstacles(layout)
    placements: list[dict[str, Any]] = list(layout.get("placements", []))
    placement_by_role = {str(p["targetRef"]["id"]): p for p in placements}
    world_polys = {str(p["targetRef"]["id"]): geo.placement_world_polygon(p) for p in placements}

    period_work_hours = float(case_meta["periodWorkHours"])
    periods_per_year = float(case_meta["periodsPerYear"])
    target_utilization = float(case_meta["targetUtilization"])

    warnings: list[str] = []
    flow_rows: list[dict[str, Any]] = []

    edge_order = [edge.edge_id for edge in graph.edges]
    base_trips_by_edge = {row.edge_id: float(row.total_trips) for row in baseline_result.edge_loads}
    loaded_trips_by_edge = {eid: 0.0 for eid in edge_order}
    empty_trips_by_edge = {eid: 0.0 for eid in edge_order}

    loaded_hours_by_eqp: dict[str, float] = {}
    empty_hours_by_eqp: dict[str, float] = {}
    referenced_eqp: set[str] = set()

    tvd_loaded = 0.0
    tvd_empty = 0.0
    unreachable_loaded = 0
    unreachable_empty = 0

    for cf, fe in scoped_pairs:
        equipment_id = cf.equipment_profile_id
        eqp = equipments.get(equipment_id or "")
        if equipment_id:
            referenced_eqp.add(equipment_id)

        base_trips = float(cf.intensity)
        eta = 1.0
        if cf.flow_type == "process_routing":
            eta = eta_by_equipment.get(equipment_id or "", eta_global)
        elif cf.flow_type == "from_to_trip" and apply_eta_to_ft:
            eta = eta_by_equipment.get(equipment_id or "", eta_global)
        effective_trips = _effective_trips(base_trips, eta, ceil_trips=use_ceil)

        if not fe.reachable or fe.actual_distance_m is None:
            unreachable_loaded += 1
            warnings.append(
                f"流线「{cf.display_name}」的重车路径不可达（{fe.reason_code or 'UNKNOWN'}），"
                "其车次、距离与工时未计入真实口径。"
            )
            flow_rows.append(
                {
                    "flowId": cf.flow_id,
                    "displayName": cf.display_name,
                    "flowType": cf.flow_type,
                    "fromRoleId": cf.from_role_id,
                    "toRoleId": cf.to_role_id,
                    "fromRoleName": fe.from_role_name,
                    "toRoleName": fe.to_role_name,
                    "equipmentId": equipment_id,
                    "reachable": False,
                    "baseTrips": _r(base_trips),
                    "effectiveTrips": _r(effective_trips),
                    "emptyTrips": 0.0,
                    "loadedDistanceM": 0.0,
                    "emptyDistanceM": 0.0,
                    "loadedLegDistanceM": None,
                    "emptyLegDistanceM": None,
                    "emptyReturnUnreachable": False,
                    "emptyReturnReason": None,
                    "emptyReturnDetail": "",
                    "loadedHours": 0.0,
                    "emptyHours": 0.0,
                    "totalHours": 0.0,
                }
            )
            continue

        loaded_distance = effective_trips * float(fe.actual_distance_m)
        tvd_loaded += loaded_distance
        for eid in fe.edge_path:
            if eid in loaded_trips_by_edge:
                loaded_trips_by_edge[eid] += effective_trips

        loaded_hours = 0.0
        if equipment_id and fe.trip_time_sec is not None:
            loaded_hours = effective_trips * float(fe.trip_time_sec) / 3600.0
            loaded_hours_by_eqp[equipment_id] = loaded_hours_by_eqp.get(equipment_id, 0.0) + loaded_hours

        # 空车回程：仅非主观流线；反向端口 → 原起点端口，无正向必经途经点
        gamma = 0.0
        if cf.flow_type != "subjective_opinion":
            if equipment_id in gamma_by_equipment:
                gamma = gamma_by_equipment[equipment_id]
            elif eqp is not None and str(eqp.get("transportMode")) in NO_EMPTY_RETURN_MODES:
                gamma = 0.0
            else:
                gamma = gamma_global

        empty_trips = 0.0
        empty_leg_distance: float | None = None
        empty_distance = 0.0
        empty_hours = 0.0
        empty_unreachable = False
        empty_reason: str | None = None
        empty_detail = ""

        src_pl = placement_by_role.get(cf.from_role_id)
        dst_pl = placement_by_role.get(cf.to_role_id)
        if gamma > 0 and effective_trips > 0 and eqp is not None and src_pl is not None and dst_pl is not None:
            src_point = _resolve_port_point(
                src_pl, world_polys[cf.from_role_id], cf.from_port_id, prefer="out"
            )
            dst_point = _resolve_port_point(
                dst_pl, world_polys[cf.to_role_id], cf.to_port_id, prefer="in"
            )
            spec = rt.ClearanceSpec(
                str(eqp["transportMode"]), float(eqp["clearanceWidthM"]), float(eqp["clearanceHeightM"])
            )
            reverse = rt.route(graph, dst_point, src_point, spec, obstacles=blocking)
            if reverse.reachable:
                empty_trips = effective_trips * gamma
                empty_leg_distance = float(reverse.distance_m)
                # 周期累计空驶距离 = 空驶车次 × 单趟回程距离（与 tvdEmptyM 同口径）
                empty_distance = empty_trips * empty_leg_distance
                speed = float(eqp["ratedSpeedMps"]) * float(eqp["effectivenessFactor"]) * speed_multiplier
                if speed > 0:
                    empty_hours = empty_trips * (empty_leg_distance / speed) / 3600.0
                tvd_empty += empty_distance
                for eid in reverse.edge_path:
                    if eid in empty_trips_by_edge:
                        empty_trips_by_edge[eid] += empty_trips
                if equipment_id:
                    empty_hours_by_eqp[equipment_id] = (
                        empty_hours_by_eqp.get(equipment_id, 0.0) + empty_hours
                    )
            else:
                empty_unreachable = True
                unreachable_empty += 1
                empty_reason = reverse.reason_code or "UNREACHABLE"
                empty_detail = reverse.detail
                warnings.append(
                    f"流线「{cf.display_name}」的空车回程不可达（{empty_reason}：{reverse.detail}），"
                    "空驶距离与工时未计入真实口径。"
                )

        flow_rows.append(
            {
                "flowId": cf.flow_id,
                "displayName": cf.display_name,
                "flowType": cf.flow_type,
                "fromRoleId": cf.from_role_id,
                "toRoleId": cf.to_role_id,
                "fromRoleName": fe.from_role_name,
                "toRoleName": fe.to_role_name,
                "equipmentId": equipment_id,
                "reachable": True,
                "baseTrips": _r(base_trips),
                "effectiveTrips": _r(effective_trips),
                "emptyTrips": _r(empty_trips),
                "loadedDistanceM": _r(loaded_distance),
                "emptyDistanceM": _r(empty_distance),
                "loadedLegDistanceM": _r(float(fe.actual_distance_m)),
                "emptyLegDistanceM": _r(empty_leg_distance),
                "emptyReturnUnreachable": empty_unreachable,
                "emptyReturnReason": empty_reason,
                "emptyReturnDetail": empty_detail,
                "loadedHours": _r(loaded_hours),
                "emptyHours": _r(empty_hours),
                "totalHours": _r(loaded_hours + empty_hours),
            }
        )

    # 3) 逐设备汇总（按锚点声明顺序，仅登记被流线引用的设备）
    equipment_summary: list[dict[str, Any]] = []
    total_hours_by_eqp: dict[str, float] = {}
    required_fleet_delta_total = 0
    for eqp in anchors.get("handlingEquipmentProfiles", []):
        eid = str(eqp["id"])
        if eid not in referenced_eqp:
            continue
        loaded_hours = loaded_hours_by_eqp.get(eid, 0.0)
        empty_hours = empty_hours_by_eqp.get(eid, 0.0)
        total_hours = loaded_hours + empty_hours
        total_hours_by_eqp[eid] = total_hours

        base_fleet = int(baseline_result.receipt["metrics"]["requiredFleetByEquipment"].get(eid, 0))
        realistic_fleet = mx.required_fleet(total_hours, period_work_hours, target_utilization)
        required_fleet_delta_total += realistic_fleet - base_fleet

        available_qty = int(eqp.get("fleetAvailableQty", 0) or 0)
        utilization_pct: float | None = None
        if available_qty > 0 and period_work_hours > 0:
            utilization_pct = total_hours / (available_qty * period_work_hours) * 100.0
        grade, grade_label = _load_grade(utilization_pct)

        equipment_summary.append(
            {
                "equipmentId": eid,
                "displayName": str(eqp.get("displayName", eid)),
                "transportMode": str(eqp.get("transportMode", "")),
                "loadedHours": _r(loaded_hours),
                "emptyHours": _r(empty_hours),
                "totalHours": _r(total_hours),
                "baseRequiredFleet": base_fleet,
                "realisticRequiredFleet": realistic_fleet,
                "requiredFleetDelta": realistic_fleet - base_fleet,
                "fleetAvailableQty": available_qty,
                "utilizationPct": _r(utilization_pct),
                "grade": grade,
                "gradeLabel": grade_label,
            }
        )

    # 4) 通道段汇总（按通道边声明顺序，全部输出）
    edge_loads: list[dict[str, Any]] = []
    for eid in edge_order:
        base_trips_edge = float(base_trips_by_edge.get(eid, 0.0))
        loaded_trips = loaded_trips_by_edge[eid]
        empty_trips_edge = empty_trips_by_edge[eid]
        total_trips = loaded_trips + empty_trips_edge
        delta_trips = total_trips - base_trips_edge
        edge_loads.append(
            {
                "edgeId": eid,
                "baseTrips": _r(base_trips_edge),
                "loadedTrips": _r(loaded_trips),
                "emptyTrips": _r(empty_trips_edge),
                "totalTrips": _r(total_trips),
                "deltaTrips": _r(delta_trips),
                "deltaPct": _r(_pct_delta(base_trips_edge, total_trips)),
            }
        )

    # 5) 全局汇总与差值
    metrics = baseline_result.receipt["metrics"]
    # 阶段 7A-1：基准总距按同一生效物理来源逐条累加，SU 不计入物理统计
    baseline_tvd = sum(
        float(cf.intensity) * float(fe.actual_distance_m)
        for cf, fe in scoped_pairs
        if fe.reachable and fe.actual_distance_m is not None
    )
    baseline_hours = {str(k): float(v) for k, v in metrics["handlingHoursByEquipment"].items()}
    baseline_opex = float(metrics["annualOpex"])
    baseline_total_hours = sum(baseline_hours.values())

    loaded_hours_total = sum(loaded_hours_by_eqp.values())
    empty_hours_total = sum(empty_hours_by_eqp.values())
    total_hours_all = loaded_hours_total + empty_hours_total

    opex_loaded = mx.annual_opex(loaded_hours_by_eqp, equipments, periods_per_year)
    opex_empty = mx.annual_opex(empty_hours_by_eqp, equipments, periods_per_year)
    opex_total = mx.annual_opex(total_hours_by_eqp, equipments, periods_per_year)

    tvd_total = tvd_loaded + tvd_empty
    opex_comparable = unreachable_loaded == 0 and unreachable_empty == 0
    if not opex_comparable:
        warnings.append("存在不可达路线（重车或空车回程），成本差值不构成完整经济性对比。")

    return {
        "caseId": case.case_id,
        "scenarioId": scenario.scenario_id,
        "engineVersion": ENGINE_VERSION,
        "isHypothetical": True,
        "inputHashes": dict(baseline_result.input_hashes),
        "policyVersion": mp.POLICY_VERSION,
        "logisticsScope": {
            "resolvedScope": sources.resolved_scope,
            "activePhysicalFlowTypes": list(sources.active_physical_flow_types),
            "activeSources": dict(sources.active_sources),
            "isLegacyReplay": sources.is_legacy_replay,
            "requestedScopes": dict(sources.requested_scopes),
        },
        "excludedSubjectiveFlowCount": excluded_subjective,
        "assumptions": {
            "loadFactor": eta_global,
            "loadFactorByEquipment": dict(eta_by_equipment),
            "ceilTrips": use_ceil,
            "applyLoadFactorToFromTo": apply_eta_to_ft,
            "emptyReturnRatio": gamma_global,
            "emptyReturnRatioByEquipment": dict(gamma_by_equipment),
            "emptySpeedMultiplier": speed_multiplier,
            "subjectiveMode": mode or str(case_meta.get("subjectiveModeDefault", "normalized")),
            "note": "基于假设推演：装载率与空车回程比例均未经实测确认，不构成已批准结论。",
        },
        "baseline": {
            "tvdTotalM": _r(baseline_tvd),
            "handlingHoursByEquipment": {k: _r(v) for k, v in baseline_hours.items()},
            "requiredFleetByEquipment": {
                str(k): int(v) for k, v in metrics["requiredFleetByEquipment"].items()
            },
            "annualOpex": _r(baseline_opex),
            "unreachableFlowCount": unreachable_loaded,
        },
        "realistic": {
            "tvdLoadedM": _r(tvd_loaded),
            "tvdEmptyM": _r(tvd_empty),
            "tvdTotalM": _r(tvd_total),
            "loadedHours": _r(loaded_hours_total),
            "emptyHours": _r(empty_hours_total),
            "totalHours": _r(total_hours_all),
            "annualOpexLoaded": _r(opex_loaded),
            "annualOpexEmpty": _r(opex_empty),
            "annualOpexTotal": _r(opex_total),
            "unreachableLoadedCount": unreachable_loaded,
            "unreachableEmptyCount": unreachable_empty,
        },
        "delta": {
            "tvdDeltaM": _r(tvd_total - baseline_tvd),
            "tvdDeltaPct": _r(_pct_delta(baseline_tvd, tvd_total)),
            "hoursDelta": _r(total_hours_all - baseline_total_hours),
            "hoursDeltaPct": _r(_pct_delta(baseline_total_hours, total_hours_all)),
            "requiredFleetDeltaTotal": required_fleet_delta_total,
            "annualOpexDelta": _r(opex_total - baseline_opex) if opex_comparable else None,
            "opexComparable": opex_comparable,
        },
        "flows": flow_rows,
        "equipmentSummary": equipment_summary,
        "edgeLoads": edge_loads,
        "warnings": warnings,
    }


__all__ = [
    "CEIL_EPS",
    "EMPTY_SPEED_MULTIPLIER_RANGE",
    "NO_EMPTY_RETURN_MODES",
    "ROUND_DIGITS",
    "evaluate_realistic_logistics",
]
