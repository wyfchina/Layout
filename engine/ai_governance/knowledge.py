"""知识拓展模块（参考，非必答）。

内置离线结构化工程参考卡，按快照中的 ``spaceClass``（工位空间类别）与
``transportMode``（搬运方式）匹配，**全部标明「参考建议非强制标准」**，不构成门控项。
本模块只接收 :class:`~engine.ai_governance.snapshot.GovernanceSnapshot`。
"""

from __future__ import annotations

from typing import Any

from engine.ai_governance.snapshot import GovernanceSnapshot

MODULE = "knowledge"
IS_MANDATORY = False
APPLICABILITY = "参考建议非强制标准"

#: 离线参考卡（无网络依赖、无外部数据源）
KNOWLEDGE_CARDS: tuple[dict[str, Any], ...] = (
    {
        "cardId": "kn-aisle-forklift",
        "match": {"transportMode": "forklift"},
        "title": "叉车通道净宽与限高参考",
        "reference": "双向叉车通道净宽常取 3.0–3.5 m，单向可取 2.5 m 以上；净高宜不低于 2.6 m。",
        "shopfloorHint": "核对最窄门洞与转弯处的实际净宽、净高是否满足叉车通行包络。",
    },
    {
        "cardId": "kn-aisle-manual-cart",
        "match": {"transportMode": "manual_cart"},
        "title": "手推车与人行通道参考",
        "reference": "手推车通道净宽常取 1.2–1.8 m；与叉车混行时宜设置地面分隔线或错峰作业。",
        "shopfloorHint": "对混行走廊优先考虑人车分流或作业时段错峰。",
    },
    {
        "cardId": "kn-aisle-agv",
        "match": {"transportMode": "agv"},
        "title": "AGV 通道与定位参考",
        "reference": "AGV 通道宜保持固定路径与足够会车余量，转弯半径与充电位需纳入布局。",
        "shopfloorHint": "核实 AGV 路径与人工通道的交叉点是否设置联锁或警示。",
    },
    {
        "cardId": "kn-space-dock",
        "match": {"spaceClass": "dock"},
        "title": "月台与收发区参考",
        "reference": "月台前沿宜预留叉车回转与暂存面积，收发区与主干道之间宜避免直角交叉。",
        "shopfloorHint": "核对月台前沿暂存区是否被搬运路径穿越。",
    },
    {
        "cardId": "kn-space-storage",
        "match": {"spaceClass": "storage"},
        "title": "仓储区参考",
        "reference": "货架区与通道之间宜保留取放作业面，高频取放货位宜靠近主干道。",
        "shopfloorHint": "核对高频物料的货位是否远离其下游工位。",
    },
    {
        "cardId": "kn-space-workstation",
        "match": {"spaceClass": "workstation"},
        "title": "加工工位参考",
        "reference": "同类工艺宜成组布置以缩短工艺路线距离，工位间宜保留操作与维护通道。",
        "shopfloorHint": "核对工艺路线相邻工位是否被隔墙或远距离通道分隔。",
    },
    {
        "cardId": "kn-space-inspection",
        "match": {"spaceClass": "inspection"},
        "title": "检验区参考",
        "reference": "精密检验区宜远离振动源与污染源，并保持温湿度稳定。",
        "shopfloorHint": "核对检验区与清洗、冲压等振动/污染源的净距与隔断措施。",
    },
    {
        "cardId": "kn-mixed-traffic",
        "match": {"generic": "mixed_traffic"},
        "title": "混行走廊治理参考",
        "reference": "动力车与人工搬运混行的走廊宜采用地面分隔、限速或时段错峰，必要时改为单向环线。",
        "shopfloorHint": "对混行边优先评估分隔或单向化的改造成本与收益。",
    },
)


def _matched_cards(snapshot: GovernanceSnapshot) -> list[dict[str, Any]]:
    modes = {str(item.get("transportMode", "")) for item in snapshot.equipment_profiles}
    space_classes = {str(item.get("spaceClass", "")) for item in snapshot.roles}
    has_mixed = any(
        str(conflict.get("conflictType")) == "mixed_traffic" for conflict in snapshot.crossing_conflicts
    )

    matched: list[dict[str, Any]] = []
    for card in KNOWLEDGE_CARDS:
        match = card["match"]
        if "transportMode" in match and match["transportMode"] in modes:
            matched.append(card)
        elif "spaceClass" in match and match["spaceClass"] in space_classes:
            matched.append(card)
        elif match.get("generic") == "mixed_traffic" and has_mixed:
            matched.append(card)
    return matched


def run(snapshot: GovernanceSnapshot) -> dict[str, Any]:
    """返回知识拓展模块结果（参考级，不进入必答门控）。"""
    findings: list[dict[str, Any]] = []
    for card in _matched_cards(snapshot):
        findings.append(
            {
                "findingId": str(card["cardId"]),
                "module": MODULE,
                "isMandatory": IS_MANDATORY,
                "ruleCode": None,
                "cardId": card["cardId"],
                "title": card["title"],
                "reference": card["reference"],
                "applicability": APPLICABILITY,
                "matchedBy": dict(card["match"]),
                "businessExplanation": {
                    "trigger": f"当前情景涉及「{card['title']}」相关场景：{card['reference']}",
                    "systemAction": "作为参考建议列出，不构成门控项，也不自动否决方案。",
                    "shopfloorHandling": card["shopfloorHint"],
                },
                "evidence": [],
                "acknowledgment": None,
            }
        )
    return {"module": MODULE, "isMandatory": IS_MANDATORY, "findings": findings}
