"""异常诊断模块（参考，非必答）。

消费快照中的 ``flows``、``edgeLoads``、``crossingConflicts`` 与 ``warnings``，生成带定位 ID
与量化数值的异常条目：绕行折返、高负荷走廊、混行交叉、逆流对冲与数据异常。
本模块只接收 :class:`~engine.ai_governance.snapshot.GovernanceSnapshot`。
"""

from __future__ import annotations

import hashlib
from typing import Any

from engine.ai_governance.snapshot import GovernanceSnapshot

MODULE = "diagnosis"
IS_MANDATORY = False

#: 绕行判定：实际路径距离 / 欧氏直线距离 ≥ 该倍数且周期车次 ≥ 最小强度
DETOUR_RATIO = 2.0
DETOUR_MIN_INTENSITY = 10.0
#: 高负荷走廊判定：单边周期车次 ≥ 该阈值
HIGH_LOAD_TRIPS = 100.0


def _finding(
    finding_id: str,
    *,
    category: str,
    title: str,
    trigger: str,
    shopfloor: str,
    evidence: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "findingId": finding_id,
        "module": MODULE,
        "isMandatory": IS_MANDATORY,
        "ruleCode": None,
        "category": category,
        "title": title,
        "businessExplanation": {
            "trigger": trigger,
            "systemAction": "作为异常诊断参考列出，不构成门控项，也不自动否决方案。",
            "shopfloorHandling": shopfloor,
        },
        "evidence": evidence,
        "acknowledgment": None,
    }


def run(snapshot: GovernanceSnapshot) -> dict[str, Any]:
    """返回异常诊断模块结果（参考级，不进入必答门控）。"""
    findings: list[dict[str, Any]] = []

    # 1) 绕行折返：实际路径显著长于直线距离
    for flow in snapshot.flows:
        if not flow["reachable"]:
            continue
        euclid = float(flow["euclidDistanceM"])
        actual = float(flow["actualDistanceM"] or 0.0)
        intensity = float(flow["intensity"])
        if euclid <= 0 or intensity < DETOUR_MIN_INTENSITY:
            continue
        ratio = actual / euclid
        if ratio < DETOUR_RATIO:
            continue
        findings.append(
            _finding(
                f"diag-detour-{flow['flowId']}",
                category="detour",
                title=f"流线 {flow['flowCode']} 绕行折返",
                trigger=(
                    f"流线「{flow['displayName']}」（{flow['fromRoleName']} → {flow['toRoleName']}）"
                    f"实际路径 {actual:.2f} m，为直线距离 {euclid:.2f} m 的 {ratio:.2f} 倍，"
                    f"周期车次 {intensity:.2f}。"
                ),
                shopfloor="核实是否存在隔墙、窄门或通道断点导致绕行，评估就近成组布置或补齐接入走廊。",
                evidence=[
                    {"label": "实际路径距离", "value": round(actual, 6), "unit": "m"},
                    {"label": "欧氏直线距离", "value": round(euclid, 6), "unit": "m"},
                    {"label": "绕行倍数", "value": round(ratio, 6), "unit": "ratio"},
                    {"label": "周期车次", "value": round(intensity, 6), "unit": "trips/period"},
                ],
            )
        )

    # 2) 高负荷走廊
    for load in snapshot.edge_loads:
        trips = float(load["totalTrips"])
        if trips < HIGH_LOAD_TRIPS:
            continue
        findings.append(
            _finding(
                f"diag-edge-load-{load['edgeId']}",
                category="high_load_edge",
                title=f"走廊 {load['edgeId']} 负荷偏高",
                trigger=(
                    f"通道边 {load['edgeId']}（净宽 {float(load['widthM']):.2f} m）周期车次 {trips:.2f}，"
                    f"达到高负荷阈值 {HIGH_LOAD_TRIPS:.0f} 车次/周期。"
                ),
                shopfloor="核实该走廊是否为主干道唯一通路，评估拓宽、单向化或分流改造。",
                evidence=[
                    {"label": "周期车次", "value": round(trips, 6), "unit": "trips/period"},
                    {"label": "净宽", "value": round(float(load["widthM"]), 6), "unit": "m"},
                    {"label": "涉及流线数", "value": len(load["flowIds"]), "unit": "count"},
                ],
            )
        )

    # 3) 混行交叉与 4) 逆流对冲
    for conflict in snapshot.crossing_conflicts:
        conflict_type = str(conflict["conflictType"])
        edge_id = str(conflict["edgeId"])
        if conflict_type == "mixed_traffic":
            findings.append(
                _finding(
                    f"diag-mixed-{edge_id}",
                    category="mixed_traffic",
                    title=f"走廊 {edge_id} 人车混行",
                    trigger=(
                        f"通道边 {edge_id} 同时承载 {'、'.join(conflict['mixedModes'])} 两种搬运方式，"
                        f"周期车次 {float(conflict['totalTrips']):.2f}，冲突车次 {float(conflict['conflictTrips']):.2f}。"
                    ),
                    shopfloor="评估人车分流、地面分隔或作业时段错峰，必要时改为单向环线。",
                    evidence=[
                        {"label": "周期车次", "value": round(float(conflict["totalTrips"]), 6), "unit": "trips/period"},
                        {"label": "冲突车次", "value": round(float(conflict["conflictTrips"]), 6), "unit": "trips/period"},
                        {"label": "净宽", "value": round(float(conflict["widthM"]), 6), "unit": "m"},
                    ],
                )
            )
        elif conflict_type == "counter_flow" and str(conflict["severity"]) == "high":
            findings.append(
                _finding(
                    f"diag-counter-{edge_id}",
                    category="counter_flow",
                    title=f"走廊 {edge_id} 双向对冲",
                    trigger=(
                        f"通道边 {edge_id} 正向 {float(conflict['forwardTrips']):.2f} 车次与反向 "
                        f"{float(conflict['reverseTrips']):.2f} 车次对冲，对冲车次 {float(conflict['conflictTrips']):.2f}。"
                    ),
                    shopfloor="评估单向化、环线改造或错峰调度，避免窄走廊双向对冲。",
                    evidence=[
                        {"label": "正向车次", "value": round(float(conflict["forwardTrips"]), 6), "unit": "trips/period"},
                        {"label": "反向车次", "value": round(float(conflict["reverseTrips"]), 6), "unit": "trips/period"},
                        {"label": "对冲车次", "value": round(float(conflict["conflictTrips"]), 6), "unit": "trips/period"},
                    ],
                )
            )

    # 5) 数据异常（评估告警）
    for warning in snapshot.warnings:
        digest = hashlib.sha256(warning.encode("utf-8")).hexdigest()[:8]
        findings.append(
            _finding(
                f"diag-warning-{digest}",
                category="data_warning",
                title="评估数据异常告警",
                trigger=f"阶段 1 权威评估产生告警：{warning}",
                shopfloor="核实主锚点中产量、流量系数、单位载量等输入是否漏填或填错后重新评估。",
                evidence=[],
            )
        )

    return {"module": MODULE, "isMandatory": IS_MANDATORY, "findings": findings}
