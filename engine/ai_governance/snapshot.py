"""只读不可变输入快照（阶段 3A 治理模块的数据隔离边界）。

4 个治理模块（知识拓展 / 异常诊断 / 规则合规 / 对抗式前提证伪）**只接收本模块产出的
:class:`GovernanceSnapshot`**：快照在构造时对全部输入做一次深拷贝，并递归冻结为
``MappingProxyType`` / ``tuple``，因此模块既无法回写案例包，也无法通过快照互相读取
彼此的输出。快照本身不持有任何文件写入或数据库句柄。
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Mapping

from engine.parsers.case_loader import CasePackage, ScenarioPackage
from engine.solvers import metrics as mx
from engine.solvers import routing as rt
from engine.solvers.evaluator import ENGINE_VERSION, EvaluationResult, evaluate_scenario

#: 绑定摘要（阶段 7A-1 起为 5 项）：任一变化即判定历史签认过期
BOUND_HASH_KEYS: tuple[str, ...] = (
    "anchorSha256",
    "assumptionsSha256",
    "layout2dViewSha256",
    "effectiveConfigSha256",
    "demandOverrideSha256",
)


def freeze(value: Any) -> Any:
    """递归冻结为只读结构（dict → MappingProxyType，list/tuple → tuple）。"""
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(freeze(item) for item in value)
    return value


def thaw(value: Any) -> Any:
    """把冻结结构还原为可 JSON 序列化的普通结构（仅用于提示词拼装与留档）。"""
    if isinstance(value, Mapping):
        return {str(key): thaw(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [thaw(item) for item in value]
    return value


def _flow_to_dict(flow: Any) -> dict[str, Any]:
    return {
        "flowId": flow.flow_id,
        "flowCode": flow.flow_code,
        "displayName": flow.display_name,
        "flowType": flow.flow_type,
        "flowCategory": flow.flow_category,
        "intensity": float(flow.intensity),
        "fromRoleId": flow.from_role_id,
        "toRoleId": flow.to_role_id,
        "fromRoleName": flow.from_role_name,
        "toRoleName": flow.to_role_name,
        "equipmentId": flow.equipment_id,
        "transportMode": flow.transport_mode,
        "euclidDistanceM": float(flow.euclid_distance_m),
        "reachable": bool(flow.reachable),
        "actualDistanceM": flow.actual_distance_m,
        "tripTimeSec": flow.trip_time_sec,
        "nodePath": list(flow.node_path),
        "edgePath": list(flow.edge_path),
        "reasonCode": flow.reason_code,
        "detail": flow.detail,
    }


def _edge_names(layout: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """通道边 → 业务命名素材（边 label、两端节点中文 label、通道列表稳定序号）。

    治理模块据此生成**不含内部编号**的中文走廊名；原始 ``edgeId`` 仍保留在 findingId 与
    evidence 中供工程视角核对。序号取 ``aisleGraph.edges`` 的 1 起始下标，与前端
    ``edgeDisplayName`` 口径逐位一致。
    """
    graph = layout.get("aisleGraph") or {}
    node_labels: dict[str, str] = {}
    for node in graph.get("nodes", []):
        if isinstance(node, Mapping):
            node_labels[str(node.get("nodeId"))] = str(node.get("label") or "")
    names: dict[str, dict[str, Any]] = {}
    for ordinal, edge in enumerate(graph.get("edges", []), start=1):
        if not isinstance(edge, Mapping):
            continue
        names[str(edge.get("edgeId"))] = {
            "label": str(edge.get("label") or ""),
            "fromNodeLabel": node_labels.get(str(edge.get("fromNodeId")), ""),
            "toNodeLabel": node_labels.get(str(edge.get("toNodeId")), ""),
            "ordinal": ordinal,
        }
    return names


@dataclass(frozen=True)
class GovernanceSnapshot:
    """一次治理审查的只读输入快照。"""

    case_id: str
    scenario_id: str
    scenario_name: str
    scenario_meta: Mapping[str, Any]
    case_meta: Mapping[str, Any]
    anchors: Mapping[str, Any]
    assumptions: Mapping[str, Any]
    receipt: Mapping[str, Any]
    metrics: Mapping[str, Any]
    comparison: Mapping[str, Any] | None
    flows: tuple[Mapping[str, Any], ...]
    edge_loads: tuple[Mapping[str, Any], ...]
    crossing_conflicts: tuple[Mapping[str, Any], ...]
    crossing_summary: Mapping[str, Any]
    warnings: tuple[str, ...]
    has_des_sim: bool
    input_hashes: Mapping[str, Any]
    equipment_profiles: tuple[Mapping[str, Any], ...]
    roles: tuple[Mapping[str, Any], ...]
    #: 通道边 → 业务命名素材（见 :func:`_edge_names`），仅供生成中文走廊名
    edge_names: Mapping[str, Mapping[str, Any]]

    @property
    def receipt_id(self) -> str:
        return str(self.receipt["receiptId"])

    @property
    def unreachable_flows(self) -> tuple[Mapping[str, Any], ...]:
        return tuple(self.receipt.get("unreachableFlows", ()))

    @property
    def violations(self) -> tuple[Mapping[str, Any], ...]:
        return tuple(self.receipt.get("violations", ()))

    def bound_hashes(self) -> dict[str, str | None]:
        """返回绑定摘要（缺失时为 ``None``）。"""
        return {key: self.input_hashes.get(key) for key in BOUND_HASH_KEYS}

    def equipment_by_id(self) -> dict[str, Mapping[str, Any]]:
        return {str(item["id"]): item for item in self.equipment_profiles}

    def role_by_id(self) -> dict[str, Mapping[str, Any]]:
        return {str(item["id"]): item for item in self.roles}


def build_snapshot(
    case: CasePackage,
    scenario: ScenarioPackage,
    *,
    result: EvaluationResult | None = None,
    comparison: Mapping[str, Any] | None = None,
    subjective_mode: str | None = None,
    computed_at: str | None = None,
    engine_version: str = ENGINE_VERSION,
    flow_scope: str | None = None,
) -> GovernanceSnapshot:
    """构造只读快照；``result`` 缺省时现场执行一次阶段 1 权威评估（只读磁盘）。"""
    evaluation = result or evaluate_scenario(
        case,
        scenario,
        engine_version=engine_version,
        subjective_mode=subjective_mode,
        computed_at=computed_at,
        flow_scope=flow_scope,
    )
    graph = rt.RoadGraph(scenario.layout)
    summary = evaluation.receipt.get("metricSummary") or {}
    active_types = tuple(summary.get("activePhysicalFlowTypes") or ())
    crossing = mx.compute_crossings(
        evaluation.flows,
        graph.edges,
        active_flow_types=active_types,
        legacy_include_subjective=bool(summary.get("isLegacyReplay")),
    )

    return GovernanceSnapshot(
        case_id=case.case_id,
        scenario_id=scenario.scenario_id,
        scenario_name=str(scenario.meta.get("scenarioName", scenario.scenario_id)),
        scenario_meta=freeze(copy.deepcopy(scenario.meta)),
        case_meta=freeze(copy.deepcopy(case.case_meta)),
        anchors=freeze(copy.deepcopy(case.anchors)),
        assumptions=freeze(copy.deepcopy(case.assumptions)),
        receipt=freeze(copy.deepcopy(evaluation.receipt)),
        metrics=freeze(copy.deepcopy(evaluation.receipt["metrics"])),
        comparison=freeze(copy.deepcopy(dict(comparison))) if comparison is not None else None,
        flows=tuple(freeze(_flow_to_dict(flow)) for flow in evaluation.flows),
        edge_loads=tuple(freeze(load.to_dict()) for load in evaluation.edge_loads),
        crossing_conflicts=tuple(freeze(item) for item in crossing["crossingConflicts"]),
        crossing_summary=freeze(copy.deepcopy(crossing["summary"])),
        warnings=tuple(str(w) for w in evaluation.warnings),
        has_des_sim=scenario.view("des_sim") is not None,
        input_hashes=freeze(copy.deepcopy(evaluation.input_hashes)),
        equipment_profiles=tuple(
            freeze(copy.deepcopy(item)) for item in case.anchors.get("handlingEquipmentProfiles", [])
        ),
        roles=tuple(freeze(copy.deepcopy(item)) for item in case.anchors.get("manufacturingRoles", [])),
        edge_names=freeze(_edge_names(scenario.layout)),
    )
