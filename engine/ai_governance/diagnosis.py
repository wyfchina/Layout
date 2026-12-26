"""异常诊断模块（参考，非必答）。

消费快照中的 ``flows``、``edgeLoads``、``crossingConflicts`` 与 ``warnings``，生成带定位 ID
与量化数值的异常条目：绕行折返、高负荷走廊、混行交叉、逆流对冲与数据异常。
本模块只接收 :class:`~engine.ai_governance.snapshot.GovernanceSnapshot`。
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from engine.ai_governance.snapshot import GovernanceSnapshot

MODULE = "diagnosis"
IS_MANDATORY = False

#: 绕行判定：实际路径距离 / 欧氏直线距离 ≥ 该倍数且周期车次 ≥ 最小强度
DETOUR_RATIO = 2.0
DETOUR_MIN_INTENSITY = 10.0
#: 高负荷走廊判定：单边周期车次 ≥ 该阈值
HIGH_LOAD_TRIPS = 100.0

#: 搬运方式枚举 → 业务中文名（业务正文禁止直出英文枚举；原始枚举保留在 evidence）
MODE_LABELS: dict[str, str] = {
    "forklift": "叉车",
    "manual_cart": "手推车",
    "pallet_jack": "手动液压车",
    "agv": "AGV",
    "conveyor": "输送线",
    "crane": "行车",
    "pedestrian": "人员步行",
}
#: 未登记的搬运方式统一回退中文统称，保证业务正文 0 英文枚举泄漏
UNKNOWN_MODE_LABEL = "其他搬运方式"

#: 纯 ASCII 标识（内部编号 / 英文枚举）一律不得作为业务名称
_ASCII_TOKEN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_./-]*$")


def _business_label(value: Any) -> str:
    """只接受中文业务名；纯 ASCII 标识视为缺失，避免内部编号进入业务正文。"""
    text = str(value or "").strip()
    if not text or _ASCII_TOKEN.match(text):
        return ""
    return text


def _edge_name(snapshot: GovernanceSnapshot, edge_id: str) -> str:
    """通道边 → 业务可读走廊名（绝不暴露 ``edgeId``）。

    优先边 label；否则用两端节点中文 label 组合；再否则用通道列表稳定序号「通道段 #N」
    （与前端 ``edgeDisplayName`` 口径一致）；全部缺失时回退「未命名走廊」。
    """
    info = snapshot.edge_names.get(edge_id) or {}
    label = _business_label(info.get("label"))
    if label:
        return label
    start = _business_label(info.get("fromNodeLabel"))
    end = _business_label(info.get("toNodeLabel"))
    if start and end:
        return f"{start}—{end} 走廊段"
    if start or end:
        return f"{start or end} 侧走廊段"
    ordinal = info.get("ordinal")
    if isinstance(ordinal, int) and ordinal > 0:
        return f"通道段 #{ordinal}"
    return "未命名走廊"


def _mode_names(modes: Any) -> list[str]:
    """搬运方式枚举列表 → 中文名列表（未登记枚举回退中文统称）。"""
    return [MODE_LABELS.get(str(mode), UNKNOWN_MODE_LABEL) for mode in modes or ()]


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
        edge_id = str(load["edgeId"])
        name = _edge_name(snapshot, edge_id)
        findings.append(
            _finding(
                f"diag-edge-load-{edge_id}",
                category="high_load_edge",
                title=f"走廊 {name} 负荷偏高",
                trigger=(
                    f"走廊「{name}」（净宽 {float(load['widthM']):.2f} m）周期车次 {trips:.2f}，"
                    f"达到高负荷阈值 {HIGH_LOAD_TRIPS:.0f} 车次/周期。"
                ),
                shopfloor="核实该走廊是否为主干道唯一通路，评估拓宽、单向化或分流改造。",
                evidence=[
                    {"label": "周期车次", "value": round(trips, 6), "unit": "trips/period"},
                    {"label": "净宽", "value": round(float(load["widthM"]), 6), "unit": "m"},
                    {"label": "涉及流线数", "value": len(load["flowIds"]), "unit": "count"},
                    {"label": "通道边编号", "value": edge_id, "unit": "enum"},
                ],
            )
        )

    # 3) 混行交叉与 4) 逆流对冲
    for conflict in snapshot.crossing_conflicts:
        conflict_type = str(conflict["conflictType"])
        edge_id = str(conflict["edgeId"])
        name = _edge_name(snapshot, edge_id)
        if conflict_type == "mixed_traffic":
            modes = [str(mode) for mode in conflict["mixedModes"]]
            findings.append(
                _finding(
                    f"diag-mixed-{edge_id}",
                    category="mixed_traffic",
                    title=f"走廊 {name} 人车混行",
                    trigger=(
                        f"走廊「{name}」同时承载 {'、'.join(_mode_names(modes))} 两种搬运方式，"
                        f"周期车次 {float(conflict['totalTrips']):.2f}，冲突车次 {float(conflict['conflictTrips']):.2f}。"
                    ),
                    shopfloor="评估人车分流、地面分隔或作业时段错峰，必要时改为单向环线。",
                    evidence=[
                        {"label": "周期车次", "value": round(float(conflict["totalTrips"]), 6), "unit": "trips/period"},
                        {"label": "冲突车次", "value": round(float(conflict["conflictTrips"]), 6), "unit": "trips/period"},
                        {"label": "净宽", "value": round(float(conflict["widthM"]), 6), "unit": "m"},
                        {"label": "通道边编号", "value": edge_id, "unit": "enum"},
                        {"label": "搬运方式枚举", "value": "/".join(modes), "unit": "enum"},
                    ],
                )
            )
        elif conflict_type == "counter_flow" and str(conflict["severity"]) == "high":
            findings.append(
                _finding(
                    f"diag-counter-{edge_id}",
                    category="counter_flow",
                    title=f"走廊 {name} 双向对冲",
                    trigger=(
                        f"走廊「{name}」正向 {float(conflict['forwardTrips']):.2f} 车次与反向 "
                        f"{float(conflict['reverseTrips']):.2f} 车次对冲，对冲车次 {float(conflict['conflictTrips']):.2f}。"
                    ),
                    shopfloor="评估单向化、环线改造或错峰调度，避免窄走廊双向对冲。",
                    evidence=[
                        {"label": "正向车次", "value": round(float(conflict["forwardTrips"]), 6), "unit": "trips/period"},
                        {"label": "反向车次", "value": round(float(conflict["reverseTrips"]), 6), "unit": "trips/period"},
                        {"label": "对冲车次", "value": round(float(conflict["conflictTrips"]), 6), "unit": "trips/period"},
                        {"label": "通道边编号", "value": edge_id, "unit": "enum"},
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
