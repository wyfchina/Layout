"""确定性指标算式（搬运强度聚合、TVD、通道效率、搬运工时、台数、运行成本、回收期）。

全部为纯函数，不读写文件、不调用任何大模型；对应 docs/metrics-and-routing-spec.md §3。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Iterable, Protocol, Sequence

from engine.solvers.metric_policy import (
    FROM_TO_TRIP,
    PHYSICAL_FLOW_TYPES,
    PROCESS_ROUTING,
    SUBJECTIVE_FLOW_TYPE,
    MetricPolicyError,
    resolve_period_conversion,
)

#: 主观关系评分默认等级映射（A=5, E=4, I=3, O=2, U=1, X=0）
DEFAULT_CLOSENESS_SCORES: dict[str, float] = {"A": 5.0, "E": 4.0, "I": 3.0, "O": 2.0, "U": 1.0, "X": 0.0}

VALID_SUBJECTIVE_MODES = ("normalized", "legacy_unnormalized")

#: 流线类型 → 指标分组标识（PR / FT / SU）；换算错误按此归属判断依赖范围
FLOW_CATEGORY_BY_TYPE: dict[str, str] = {
    PROCESS_ROUTING: "PR",
    FROM_TO_TRIP: "FT",
    SUBJECTIVE_FLOW_TYPE: "SU",
}


@dataclass(frozen=True)
class PeriodConversionApplied:
    """一次实际生效的跨周期折算记录（物料按原周期只折算一次）。"""

    material_id: str | None
    flow_id: str | None
    flow_code: str | None
    from_period: str
    to_period: str
    factor: float
    path: tuple[str, ...] = ()
    params: tuple[str, ...] = ()
    source: str = "periodConversion"

    def to_dict(self) -> dict[str, Any]:
        return {
            "materialId": self.material_id,
            "flowId": self.flow_id,
            "flowCode": self.flow_code,
            "fromPeriod": self.from_period,
            "toPeriod": self.to_period,
            "factor": self.factor,
            "path": list(self.path),
            "params": list(self.params),
            "source": self.source,
        }


@dataclass(frozen=True)
class PeriodConversionError:
    """一次跨周期折算缺失/冲突的结构化错误（受影响流线被跳过并标注不完整）。"""

    material_id: str | None
    flow_id: str | None
    flow_code: str | None
    from_period: str
    to_period: str
    error_code: str
    missing_keys: tuple[str, ...]
    message: str
    #: 阶段 7A-1 第六次复审规范 4：换算冲突的具体候选路径（``path`` / ``params`` /
    #: ``paramValues`` / ``factor`` / ``source``），供报告审计折叠块与 DXF 图签逐条查账；
    #: 缺参错误为空元组（向后兼容，不入 ``required``）。
    candidates: tuple[dict[str, Any], ...] = ()
    #: 阶段 7A-1 第七次复审规格 1：出错流线的类型（``process_routing`` / ``from_to_trip`` /
    #: ``subjective_opinion``）。换算错误门禁必须按**生效排名指标所依赖的类别**判断，
    #: 不得因无关口径的换算异常连坐（默认 ``process_routing``，向后兼容）。
    flow_type: str = PROCESS_ROUTING

    def to_dict(self) -> dict[str, Any]:
        return {
            "materialId": self.material_id,
            "flowId": self.flow_id,
            "flowCode": self.flow_code,
            "fromPeriod": self.from_period,
            "toPeriod": self.to_period,
            "errorCode": self.error_code,
            "missingKeys": list(self.missing_keys),
            "message": self.message,
            "candidates": list(self.candidates),
            "flowCategory": FLOW_CATEGORY_BY_TYPE.get(self.flow_type, ""),
        }


def _allowed_flow_types(
    active_flow_types: Sequence[str] | None,
    *,
    legacy_include_subjective: bool = False,
) -> frozenset[str]:
    """物理统计只消费有效物理来源；``subjective_opinion`` 始终排除。

    ``legacy_include_subjective=True`` 仅供 ``legacy_all_sum`` 历史兼容复现轨使用，
    用于逐字节回放 pre-7A 的混加行为，正常业务路径禁止传入。
    """
    if active_flow_types is None:
        allowed = set(PHYSICAL_FLOW_TYPES)
    else:
        allowed = {str(item) for item in active_flow_types if str(item) in PHYSICAL_FLOW_TYPES}
    if legacy_include_subjective:
        allowed.add(SUBJECTIVE_FLOW_TYPE)
    return frozenset(allowed)


@dataclass
class ComputedFlow:
    """一条（或一组同键合并后的）有向搬运/关系流及其周期强度。"""

    flow_id: str
    flow_code: str
    display_name: str
    flow_type: str
    from_role_id: str
    to_role_id: str
    from_port_id: str | None
    to_port_id: str | None
    equipment_profile_id: str | None
    intensity: float
    source_refs: list[dict[str, str]] = field(default_factory=list)
    representative: dict[str, Any] = field(default_factory=dict)


@dataclass
class AggregateFlow:
    """按有向键聚合后的边权（两阶段纯函数计算的第一阶段产物）。"""

    key: tuple[str, ...]
    flow_type: str
    from_role_id: str
    to_role_id: str
    from_port_id: str | None
    to_port_id: str | None
    equipment_profile_id: str | None
    intensity: float
    flow_ids: list[str]


def trip_time_seconds(distance_m: float, equip: dict[str, Any]) -> float:
    """单次搬运耗时（秒）：装卸固定时间 + 实际路径距离 / (额定速度 × 有效系数)。"""
    speed = float(equip["ratedSpeedMps"]) * float(equip["effectivenessFactor"])
    return float(equip["pickUpDropOffTimeSec"]) + distance_m / speed


def aisle_effectiveness_pct(tvd_euclid: float, tvd_actual: float) -> float | None:
    """通道效率(%) = 可达集合的欧氏直线总距 / 实际路径总距 × 100。"""
    if tvd_actual <= 0:
        return None
    return tvd_euclid / tvd_actual * 100.0


def required_fleet(hours: float, available_hours: float, target_utilization: float) -> int:
    """理论需求台数 = ceil(周期总工时 / (周期可用工时 × 目标最大负荷率))。"""
    if hours <= 0:
        return 0
    denom = available_hours * target_utilization
    if denom <= 0:
        return 0
    return int(math.ceil(hours / denom - 1e-9))


def annual_opex(hours_by_equipment: dict[str, float], equipment_by_id: dict[str, dict[str, Any]], periods_per_year: float) -> float:
    """年化搬运运行成本 = Σ_m 年化工时 × (人工小时成本 + 能源小时成本)。"""
    total = 0.0
    for eqp_id, hours in hours_by_equipment.items():
        eqp = equipment_by_id.get(eqp_id)
        if eqp is None:
            continue
        cost = eqp.get("costModel", {})
        hourly = float(cost.get("laborCostPerHr", 0.0)) + float(cost.get("energyCostPerHr", 0.0))
        total += hours * periods_per_year * hourly
    return total


def payback_years(capex: float | None, opex_base: float, opex_candidate: float) -> float | None:
    """简单投资回收期（年）；无正向年度节约或缺少投资假设时返回 None。"""
    if capex is None:
        return None
    saving = opex_base - opex_candidate
    if saving <= 0 or capex <= 0:
        return None
    return capex / saving


# ---------------------------------------------------------------------------
# 搬运强度（第一阶段：按主键聚合成边权）
# ---------------------------------------------------------------------------


def _role_ref_id(flow: dict[str, Any], field_name: str) -> str:
    return str(flow[field_name]["id"])


def _anchor_ref(ref: dict[str, Any]) -> dict[str, str]:
    return {"kind": str(ref["kind"]), "id": str(ref["id"]), "revision": str(ref["revision"])}


def compute_flow_states_detailed(
    anchors: dict[str, Any],
    case_meta: dict[str, Any],
    *,
    subjective_mode: str | None = None,
) -> tuple[
    list[ComputedFlow],
    list[AggregateFlow],
    list[str],
    list[PeriodConversionApplied],
    list[PeriodConversionError],
]:
    """按流线类型计算理论周期强度，并返回同键聚合后的边权（含周期折算明细）。

    - 工艺路线流 ``process_routing``：``F = Q_p × flowFactor / unitLoad``（任一项 ≤0 则告警跳过）；
      ``Q_p`` 先按物料 ``periodUnit`` 折算到案例 ``evaluationPeriod``（**每条流只折算一次**）；
    - 起止频次流 ``from_to_trip``：``F = tripCountPerPeriod``（已按案例周期存储，**不再缩放**）；
    - 主观关系流 ``subjective_opinion``：按无向工位对聚合；
      归一化模式 ``F = Σ(Wp·Wk·S) / ΣWk``，历史对标模式 ``legacy_unnormalized`` 仅取分子。

    跨周期折算只使用 ``case.yaml`` 明确、有限、为正的参数；缺参或冲突时**绝不静默按 1**，
    受影响流线被跳过并写入结构化 ``period_conversion_errors``（保留明细、标注不完整）。
    """
    mode = subjective_mode or str(case_meta.get("subjectiveModeDefault", "normalized"))
    if mode not in VALID_SUBJECTIVE_MODES:
        raise ValueError(f"不支持的主观评分模式: {mode}")

    case_period = str(case_meta.get("evaluationPeriod") or "")
    period_conversion = case_meta.get("periodConversion")
    periods_per_year = case_meta.get("periodsPerYear")

    materials = {m["id"]: m for m in anchors.get("materialDefinitions", [])}
    equipments = {e["id"]: e for e in anchors.get("handlingEquipmentProfiles", [])}
    evaluators = {e["id"]: e for e in anchors.get("evaluatorProfiles", [])}

    warnings: list[str] = []
    flows: list[ComputedFlow] = []
    aggregates: list[AggregateFlow] = []
    aggregate_index: dict[tuple[str, ...], int] = {}
    conversions_applied: list[PeriodConversionApplied] = []
    conversion_errors: list[PeriodConversionError] = []

    # 主观关系流：按无向工位对聚合
    subjective_groups: dict[tuple[str, str], dict[str, Any]] = {}
    subjective_order: list[tuple[str, str]] = []

    for flow in anchors.get("materialFlowSpecs", []):
        flow_type = flow["flowType"]
        flow_id = str(flow["id"])
        flow_code = str(flow.get("flowCode", flow_id))
        display_name = str(flow.get("displayName", flow_code))
        from_role = _role_ref_id(flow, "fromRoleRef")
        to_role = _role_ref_id(flow, "toRoleRef")
        from_port = flow.get("fromPortId")
        to_port = flow.get("toPortId")
        eqp_ref = flow.get("equipmentProfileRef")
        eqp_id = str(eqp_ref["id"]) if eqp_ref else None

        if flow_type == "process_routing":
            material_id = str(flow["materialRef"]["id"])
            material = materials.get(material_id)
            equip = equipments.get(eqp_id or "")
            q = float(material.get("plannedVolumePerPeriod", 0.0)) if material else 0.0
            material_period = str(material.get("periodUnit") or case_period) if material else case_period
            if material is not None and case_period and material_period and material_period != case_period:
                try:
                    conversion = resolve_period_conversion(
                        material_period,
                        case_period,
                        period_conversion,
                        periods_per_year,
                        case_period_unit=case_period,
                    )
                    factor = float(conversion["factor"])
                except MetricPolicyError as exc:
                    conversion_errors.append(
                        PeriodConversionError(
                            material_id=material_id,
                            flow_id=flow_id,
                            flow_code=flow_code,
                            from_period=material_period,
                            to_period=case_period,
                            error_code=exc.error_code,
                            missing_keys=tuple(exc.details.get("missingKeys", ()) or ()),
                            message=str(exc),
                            # 阶段 7A-1 第六次复审规范 4：保留冲突候选路径 / 参数 / 倍率供审计查账
                            candidates=tuple(exc.details.get("candidates", ()) or ()),
                            # 阶段 7A-1 第七次复审规格 1：记录出错流线类型，供按依赖范围判断门禁
                            flow_type=flow_type,
                        )
                    )
                    continue  # 跳过问题流并标注不完整（绝不静默按 1 折算）
                conversions_applied.append(
                    PeriodConversionApplied(
                        material_id=material_id,
                        flow_id=flow_id,
                        flow_code=flow_code,
                        from_period=material_period,
                        to_period=case_period,
                        factor=float(factor),
                        path=tuple(conversion["path"]),
                        params=tuple(conversion["params"]),
                        source=str(conversion["source"]),
                    )
                )
                q = q * float(factor)
            alpha = float(flow.get("flowFactor", 0.0))
            unit_load_raw = flow.get("unitLoad")
            if unit_load_raw is None and equip is not None:
                unit_load_raw = equip.get("defaultUnitLoad")
            unit_load = float(unit_load_raw) if unit_load_raw is not None else 0.0
            if q <= 0 or alpha <= 0 or unit_load <= 0:
                warnings.append(
                    f"流线 {flow_code} 的产量/流量系数/单位载量存在 ≤0（Q={q}, α={alpha}, U={unit_load}），已按规范跳过。"
                )
                continue
            intensity = q * alpha / unit_load
        elif flow_type == "from_to_trip":
            intensity = float(flow.get("tripCountPerPeriod", 0.0))
            if intensity <= 0:
                warnings.append(f"流线 {flow_code} 的周期车次 ≤0，已跳过。")
                continue
        elif flow_type == "subjective_opinion":
            grade = str(flow.get("closenessGrade", "U"))
            sub_score = DEFAULT_CLOSENESS_SCORES.get(grade, 0.0)
            if sub_score <= 0:
                # X（不宜邻近）不产生搬运吸引力得分
                continue
            evaluator = evaluators.get(str((flow.get("evaluatorRef") or {}).get("id")))
            person_weight = float(evaluator.get("assignedWeight", 0.0)) if evaluator else 0.0
            if person_weight <= 0:
                warnings.append(f"主观流线 {flow_code} 的评估者权重为 0，已跳过。")
                continue
            material = materials.get(str((flow.get("materialRef") or {}).get("id")))
            product_weight = float(material.get("subjectiveWeight", 1.0)) if material else 1.0
            pair_key = tuple(sorted((from_role, to_role)))
            if pair_key not in subjective_groups:
                subjective_groups[pair_key] = {
                    "representative": flow,
                    "numerator": 0.0,
                    "denominator": 0.0,
                    "refs": [],
                }
                subjective_order.append(pair_key)
            group = subjective_groups[pair_key]
            group["numerator"] += product_weight * person_weight * sub_score
            group["denominator"] += person_weight
            group["refs"].append(_anchor_ref({k: flow[k] for k in ("kind", "id", "revision")}))
            continue
        else:  # pragma: no cover - Schema 已限定枚举
            warnings.append(f"未知流线类型 {flow_type}，已跳过。")
            continue

        key = ("flow", flow_type, from_role, to_role, str(from_port), str(to_port), str(eqp_id))
        cf = ComputedFlow(
            flow_id=flow_id,
            flow_code=flow_code,
            display_name=display_name,
            flow_type=flow_type,
            from_role_id=from_role,
            to_role_id=to_role,
            from_port_id=from_port,
            to_port_id=to_port,
            equipment_profile_id=eqp_id,
            intensity=intensity,
            source_refs=[_anchor_ref({k: flow[k] for k in ("kind", "id", "revision")})],
            representative=flow,
        )
        flows.append(cf)
        if key in aggregate_index:
            agg = aggregates[aggregate_index[key]]
            agg.intensity += intensity
            agg.flow_ids.append(flow_id)
        else:
            aggregate_index[key] = len(aggregates)
            aggregates.append(
                AggregateFlow(
                    key=key,
                    flow_type=flow_type,
                    from_role_id=from_role,
                    to_role_id=to_role,
                    from_port_id=from_port,
                    to_port_id=to_port,
                    equipment_profile_id=eqp_id,
                    intensity=intensity,
                    flow_ids=[flow_id],
                )
            )

    # 主观关系流：无向工位对输出合并后的强度（方向取该组第一条评估流）
    for pair_key in subjective_order:
        group = subjective_groups[pair_key]
        rep = group["representative"]
        intensity = group["numerator"] / group["denominator"] if mode == "normalized" and group["denominator"] > 0 else group["numerator"]
        flow_id = str(rep["id"])
        cf = ComputedFlow(
            flow_id=flow_id,
            flow_code=str(rep.get("flowCode", flow_id)),
            display_name=str(rep.get("displayName", flow_id)),
            flow_type="subjective_opinion",
            from_role_id=str(rep["fromRoleRef"]["id"]),
            to_role_id=str(rep["toRoleRef"]["id"]),
            from_port_id=rep.get("fromPortId"),
            to_port_id=rep.get("toPortId"),
            equipment_profile_id=None,
            intensity=intensity,
            source_refs=list(group["refs"]),
            representative=rep,
        )
        flows.append(cf)
        key = ("subjective", "subjective_opinion", cf.from_role_id, cf.to_role_id, str(cf.from_port_id), str(cf.to_port_id), "None")
        aggregates.append(
            AggregateFlow(
                key=key,
                flow_type="subjective_opinion",
                from_role_id=cf.from_role_id,
                to_role_id=cf.to_role_id,
                from_port_id=cf.from_port_id,
                to_port_id=cf.to_port_id,
                equipment_profile_id=None,
                intensity=intensity,
                flow_ids=[flow_id],
            )
        )
    return flows, aggregates, warnings, conversions_applied, conversion_errors


def compute_flow_states(
    anchors: dict[str, Any],
    case_meta: dict[str, Any],
    *,
    subjective_mode: str | None = None,
) -> tuple[list[ComputedFlow], list[AggregateFlow], list[str]]:
    """兼容入口：返回 ``(flows, aggregates, warnings)``。

    阶段 7A-1 的周期折算已在内部生效；结构化换算错误同时以中文写入 ``warnings``，
    需要结构化明细的调用方请改用 :func:`compute_flow_states_detailed`。
    """
    flows, aggregates, warnings, _applied, errors = compute_flow_states_detailed(
        anchors, case_meta, subjective_mode=subjective_mode
    )
    for error in errors:
        warnings.append(
            f"流线 {error.flow_code or error.flow_id} 周期折算失败（{error.from_period}→{error.to_period}）：{error.message}"
        )
    return flows, aggregates, warnings


def flow_category(flow_type: str) -> str:
    """流线类型 → 指标分组标识（PR / FT / SU）。"""
    return FLOW_CATEGORY_BY_TYPE[flow_type]


def sum_by_category(flows: Iterable[tuple[str, float]], *, only_reachable: bool = True) -> dict[str, float]:
    """输入 (类型, 贡献值) 迭代器，返回 ``{"PR": .., "FT": .., "SU": ..}`` 汇总。"""
    totals = {"PR": 0.0, "FT": 0.0, "SU": 0.0}
    for flow_type, value in flows:
        if only_reachable:
            totals[flow_category(flow_type)] += value
    return totals


# ---------------------------------------------------------------------------
# 通道段流量负荷与工位搬运强度（热力图汇总，不进冻结回执）
# ---------------------------------------------------------------------------


class FlowLike(Protocol):
    """评估后流线的最小属性集（由 evaluator.FlowEvaluation 结构化满足，避免循环导入）。"""

    flow_id: str
    flow_type: str
    intensity: float
    reachable: bool
    transport_mode: str
    edge_path: Sequence[str]
    from_role_id: str
    to_role_id: str


class EdgeLike(Protocol):
    """通道边的最小属性集（由 routing.Edge 结构化满足）。"""

    edge_id: str
    width_m: float


@dataclass(frozen=True)
class EdgeLoad:
    """单段通道边的流量负荷。"""

    edge_id: str
    width_m: float
    total_trips: float
    trips_by_mode: dict[str, float]
    flow_ids: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "edgeId": self.edge_id,
            "widthM": round(self.width_m, 6),
            "totalTrips": round(self.total_trips, 6),
            "tripsByTransportMode": {k: round(v, 6) for k, v in sorted(self.trips_by_mode.items())},
            "flowIds": list(self.flow_ids),
        }


@dataclass(frozen=True)
class StationIntensity:
    """单个工位（角色槽位）的出站/入站/总搬运强度。

    阶段 7A-1：``outbound/inbound/total`` 只统计**有效物理来源**（PR/FT），
    主观关系评分单独记入 ``byCategory["SU"]`` 与 ``subjectiveIntensity``，两者不得相加。
    """

    role_id: str
    role_name: str
    outbound_intensity: float
    inbound_intensity: float
    total_intensity: float
    by_category: dict[str, float]
    subjective_intensity: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "roleId": self.role_id,
            "roleName": self.role_name,
            "outboundIntensity": round(self.outbound_intensity, 6),
            "inboundIntensity": round(self.inbound_intensity, 6),
            "totalIntensity": round(self.total_intensity, 6),
            "byCategory": {k: round(v, 6) for k, v in self.by_category.items()},
            "subjectiveIntensity": round(self.subjective_intensity, 6),
        }


def compute_edge_loads(
    flows: Iterable[FlowLike],
    edges: Iterable[EdgeLike],
    *,
    active_flow_types: Sequence[str] | None = None,
    legacy_include_subjective: bool = False,
) -> list[EdgeLoad]:
    """按通道边汇总周期车次负荷。

    - 仅统计**可达**流线：不可达流线没有实际路径，不归属任何通道边；
    - 通道边按声明顺序全部输出（含零负荷边），便于热力图铺满路网；
    - 同一流线多次经过同一条边时按经过次数累计车次；
    - 阶段 7A-1：只消费 ``active_flow_types`` 指定的有效物理来源，且**始终排除**
      ``subjective_opinion``（``legacy_include_subjective=True`` 仅供历史兼容复现轨）。
    """
    allowed = _allowed_flow_types(active_flow_types, legacy_include_subjective=legacy_include_subjective)

    order: list[str] = []
    width: dict[str, float] = {}
    for edge in edges:
        if edge.edge_id not in width:
            order.append(edge.edge_id)
            width[edge.edge_id] = float(edge.width_m)

    total = {eid: 0.0 for eid in order}
    by_mode: dict[str, dict[str, float]] = {eid: {} for eid in order}
    flow_ids: dict[str, list[str]] = {eid: [] for eid in order}

    for flow in flows:
        if not flow.reachable:
            continue
        if str(flow.flow_type) not in allowed:
            continue
        for eid in flow.edge_path:
            if eid not in total:
                continue
            total[eid] += flow.intensity
            by_mode[eid][flow.transport_mode] = by_mode[eid].get(flow.transport_mode, 0.0) + flow.intensity
            if flow.flow_id not in flow_ids[eid]:
                flow_ids[eid].append(flow.flow_id)

    return [EdgeLoad(eid, width[eid], total[eid], dict(by_mode[eid]), flow_ids[eid]) for eid in order]


# ---------------------------------------------------------------------------
# 通道混行交叉与同边逆流折返（阶段 3A，供寻优惩罚与拥堵排查）
# ---------------------------------------------------------------------------

#: 重型动力搬运方式（与人工/轻型方式混行即构成人货混行风险）
HEAVY_TRANSPORT_MODES: frozenset[str] = frozenset({"forklift", "agv"})
#: 轻型/人工通行方式
LIGHT_TRANSPORT_MODES: frozenset[str] = frozenset({"manual_cart", "pedestrian"})

#: 冲突车次达到该阈值即判为 high（周期车次口径）
CROSSING_HIGH_SEVERITY_TRIPS = 10.0


@dataclass(frozen=True)
class CrossingConflict:
    """单段通道上的混行或逆流冲突。"""

    edge_id: str
    conflict_type: str  # mixed_traffic | counter_flow
    severity: str  # high | medium
    mixed_modes: list[str]
    total_trips: float
    flow_ids: list[str]
    width_m: float
    conflict_trips: float
    heavy_trips: float | None = None
    light_trips: float | None = None
    forward_trips: float | None = None
    reverse_trips: float | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "edgeId": self.edge_id,
            "conflictType": self.conflict_type,
            "severity": self.severity,
            "mixedModes": list(self.mixed_modes),
            "totalTrips": round(self.total_trips, 6),
            "flowIds": list(self.flow_ids),
            "widthM": round(self.width_m, 6),
            "conflictTrips": round(self.conflict_trips, 6),
        }
        if self.heavy_trips is not None:
            payload["heavyTrips"] = round(self.heavy_trips, 6)
        if self.light_trips is not None:
            payload["lightTrips"] = round(self.light_trips, 6)
        if self.forward_trips is not None:
            payload["forwardTrips"] = round(self.forward_trips, 6)
        if self.reverse_trips is not None:
            payload["reverseTrips"] = round(self.reverse_trips, 6)
        return payload


def compute_crossings(
    flows: Iterable[FlowLike],
    edges: Iterable[EdgeLike],
    *,
    active_flow_types: Sequence[str] | None = None,
    legacy_include_subjective: bool = False,
) -> dict[str, Any]:
    """统计通道混行交叉（``mixed_traffic``）与同边逆流折返（``counter_flow``）冲突。

    - 仅统计**可达**流线：不可达流线没有实际路径，不归属任何通道边；
    - 同一通道边的正反两个方向视为同一条物理走廊（``oneWay=false`` 的边本身即双向），
      因此「或其双向对边」无需额外合并；
    - 混行判定：同一边上同时存在重型模式（``forklift`` / ``agv``）与轻型/人工模式
      （``manual_cart`` / ``pedestrian``）的可达流线；
    - 逆流判定：同一边上正向与反向周期车次均 > 0，对冲风险取 ``min(正向, 反向)``；
    - 严重度：冲突车次 ≥ :data:`CROSSING_HIGH_SEVERITY_TRIPS` 判 ``high``，否则 ``medium``；
    - 阶段 7A-1：只消费 ``active_flow_types`` 指定的有效物理来源，且**始终排除**
      ``subjective_opinion``（``legacy_include_subjective=True`` 仅供历史兼容复现轨）。

    返回 ``{"crossingConflicts": [...], "summary": {...}}``，纯函数、不读写任何文件。
    """
    allowed = _allowed_flow_types(active_flow_types, legacy_include_subjective=legacy_include_subjective)

    order: list[str] = []
    width: dict[str, float] = {}
    endpoints: dict[str, tuple[str | None, str | None]] = {}
    for edge in edges:
        eid = str(edge.edge_id)
        if eid in width:
            continue
        order.append(eid)
        width[eid] = float(edge.width_m)
        endpoints[eid] = (
            str(getattr(edge, "from_node", "")) or None,
            str(getattr(edge, "to_node", "")) or None,
        )

    heavy = {eid: 0.0 for eid in order}
    light = {eid: 0.0 for eid in order}
    forward = {eid: 0.0 for eid in order}
    reverse = {eid: 0.0 for eid in order}
    total = {eid: 0.0 for eid in order}
    modes: dict[str, set[str]] = {eid: set() for eid in order}
    flow_ids: dict[str, list[str]] = {eid: [] for eid in order}

    for flow in flows:
        if not flow.reachable:
            continue
        if str(flow.flow_type) not in allowed:
            continue
        edge_path = list(flow.edge_path)
        node_path = list(getattr(flow, "node_path", None) or [])
        aligned = len(node_path) == len(edge_path) + 1
        for index, eid in enumerate(edge_path):
            if eid not in total:
                continue
            is_forward = True
            if aligned:
                from_node, to_node = endpoints[eid]
                leg_from, leg_to = node_path[index], node_path[index + 1]
                if from_node is not None and to_node is not None and (leg_from, leg_to) == (to_node, from_node):
                    is_forward = False
            intensity = float(flow.intensity)
            total[eid] += intensity
            modes[eid].add(str(flow.transport_mode))
            if str(flow.transport_mode) in HEAVY_TRANSPORT_MODES:
                heavy[eid] += intensity
            elif str(flow.transport_mode) in LIGHT_TRANSPORT_MODES:
                light[eid] += intensity
            if is_forward:
                forward[eid] += intensity
            else:
                reverse[eid] += intensity
            if flow.flow_id not in flow_ids[eid]:
                flow_ids[eid].append(flow.flow_id)

    conflicts: list[CrossingConflict] = []
    for eid in order:
        if heavy[eid] > 0 and light[eid] > 0:
            conflict_trips = min(heavy[eid], light[eid])
            conflicts.append(
                CrossingConflict(
                    edge_id=eid,
                    conflict_type="mixed_traffic",
                    severity="high" if conflict_trips >= CROSSING_HIGH_SEVERITY_TRIPS else "medium",
                    mixed_modes=sorted(modes[eid]),
                    total_trips=total[eid],
                    flow_ids=list(flow_ids[eid]),
                    width_m=width[eid],
                    conflict_trips=conflict_trips,
                    heavy_trips=heavy[eid],
                    light_trips=light[eid],
                )
            )
        if forward[eid] > 0 and reverse[eid] > 0:
            conflict_trips = min(forward[eid], reverse[eid])
            conflicts.append(
                CrossingConflict(
                    edge_id=eid,
                    conflict_type="counter_flow",
                    severity="high" if conflict_trips >= CROSSING_HIGH_SEVERITY_TRIPS else "medium",
                    mixed_modes=sorted(modes[eid]),
                    total_trips=total[eid],
                    flow_ids=list(flow_ids[eid]),
                    width_m=width[eid],
                    conflict_trips=conflict_trips,
                    forward_trips=forward[eid],
                    reverse_trips=reverse[eid],
                )
            )

    mixed = [c for c in conflicts if c.conflict_type == "mixed_traffic"]
    counter = [c for c in conflicts if c.conflict_type == "counter_flow"]
    return {
        "crossingConflicts": [c.to_dict() for c in conflicts],
        "summary": {
            "totalConflicts": len(conflicts),
            "mixedTrafficEdgeCount": len(mixed),
            "counterFlowEdgeCount": len(counter),
            "highSeverityCount": sum(1 for c in conflicts if c.severity == "high"),
            "mixedTrafficTrips": round(sum(c.conflict_trips for c in mixed), 6),
            "counterFlowTrips": round(sum(c.conflict_trips for c in counter), 6),
        },
    }


def compute_station_intensity(
    flows: Iterable[FlowLike],
    roles: Iterable[dict[str, Any]],
    *,
    active_flow_types: Sequence[str] | None = None,
    legacy_include_subjective: bool = False,
) -> list[StationIntensity]:
    """按工位汇总出站/入站/总搬运强度（热力图汇总）。

    - 工位按 ``manufacturingRoles`` 声明顺序全部输出（含零强度工位）；
    - 统计**全部**流线（含不可达流线）：工位搬运需求客观存在，通道未连通正是需要暴露的问题；
    - 阶段 7A-1：``outbound/inbound/total`` 只统计有效物理来源；``byCategory["SU"]`` 与
      ``subjectiveIntensity`` 单独保留主观评分，**不得**与物理 ``totalIntensity`` 相加
      （``legacy_include_subjective=True`` 仅供历史兼容复现轨复现 pre-7A 混加行为）。
    """
    allowed = _allowed_flow_types(active_flow_types, legacy_include_subjective=legacy_include_subjective)

    order: list[str] = []
    names: dict[str, str] = {}
    for role in roles:
        rid = str(role["id"])
        if rid not in names:
            order.append(rid)
            names[rid] = str(role.get("displayName", rid))

    outbound = {rid: 0.0 for rid in order}
    inbound = {rid: 0.0 for rid in order}
    subjective = {rid: 0.0 for rid in order}
    by_category = {rid: {"PR": 0.0, "FT": 0.0, "SU": 0.0} for rid in order}

    for flow in flows:
        category = flow_category(flow.flow_type)
        if category == "SU":
            for rid in (flow.from_role_id, flow.to_role_id):
                if rid in by_category:
                    by_category[rid]["SU"] += flow.intensity
                    subjective[rid] += flow.intensity
            if not legacy_include_subjective:
                continue
        elif str(flow.flow_type) not in allowed:
            continue
        for rid, bucket in ((flow.from_role_id, outbound), (flow.to_role_id, inbound)):
            if rid not in bucket:
                continue
            bucket[rid] += flow.intensity
            if category != "SU":
                by_category[rid][category] += flow.intensity

    return [
        StationIntensity(
            role_id=rid,
            role_name=names[rid],
            outbound_intensity=outbound[rid],
            inbound_intensity=inbound[rid],
            total_intensity=outbound[rid] + inbound[rid],
            by_category=dict(by_category[rid]),
            subjective_intensity=subjective[rid],
        )
        for rid in order
    ]
