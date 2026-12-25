"""规则合规模块（必答门控）。

直接投影权威回执中的 ``violations`` 与 ``unreachableFlows``：每条生成稳定 ``findingId``
（同一违规在多次审查中 ID 不变）与三段式中文说明，并标记 ``isMandatory=True``，
要求责任人逐条回应与签认（只质询、不自动否决商业决策）。
本模块只接收 :class:`~engine.ai_governance.snapshot.GovernanceSnapshot`。
"""

from __future__ import annotations

from typing import Any

from engine.ai_governance.snapshot import GovernanceSnapshot

MODULE = "compliance"
IS_MANDATORY = True

VIOLATION_TITLES = {
    "STATION_OVERLAP": "工位外轮廓重叠",
    "OUT_OF_BOUNDS": "工位越出厂房边界",
    "OBSTACLE_COLLISION": "工位与障碍物碰撞",
    "MIN_DISTANCE_VIOLATION": "安全净距不足",
}


def _role_ids(item: dict[str, Any]) -> list[str]:
    return sorted(str(ref["id"]) for ref in item.get("affectedRoles", []))


def _role_labels(snapshot: GovernanceSnapshot, role_ids: list[str]) -> str:
    """把内部工位编号映射为业务可读的中文名称（``findingId`` 仍保留原始编号以保证稳定）。"""
    roles = snapshot.role_by_id()
    labels = [str(roles.get(role_id, {}).get("displayName", role_id)) for role_id in role_ids]
    return "、".join(labels) or "未定位"


def _flow_label(snapshot: GovernanceSnapshot, flow_id: str) -> str:
    """把内部流线编号映射为业务可读的中文名称（缺失时回退到原始编号）。"""
    for flow in snapshot.flows:
        if str(flow["flowId"]) == flow_id:
            return str(flow["displayName"])
    return flow_id


def run(snapshot: GovernanceSnapshot) -> dict[str, Any]:
    """返回规则合规模块结果（必答门控项）。"""
    findings: list[dict[str, Any]] = []

    for violation in snapshot.violations:
        violation_type = str(violation["violationType"])
        role_ids = _role_ids(violation)
        rule_ref = violation.get("ruleRef")
        rule_id = str(rule_ref["id"]) if rule_ref else "geometry"
        finding_id = f"cmp-{violation_type}-{rule_id}-{'+'.join(role_ids) or 'none'}"
        explanation = violation["businessExplanation"]
        findings.append(
            {
                "findingId": finding_id,
                "module": MODULE,
                "isMandatory": IS_MANDATORY,
                "ruleCode": violation_type,
                "severity": str(violation.get("severity", "hard_gate")),
                "title": (
                    f"{VIOLATION_TITLES.get(violation_type, violation_type)}"
                    f"（{_role_labels(snapshot, role_ids)}）"
                ),
                "businessExplanation": {
                    "trigger": str(explanation["trigger"]),
                    "systemAction": str(explanation["systemAction"]),
                    "shopfloorHandling": str(explanation["shopfloorHandling"]),
                },
                "evidence": [
                    {
                        "label": "实测值",
                        "value": float(violation.get("measuredValueM", 0.0)),
                        "unit": "m",
                    },
                    {
                        "label": "要求值",
                        "value": float(violation.get("requiredValueM", 0.0)),
                        "unit": "m",
                    },
                ],
                "acknowledgment": None,
            }
        )

    for item in snapshot.unreachable_flows:
        flow_ref = item["flowRef"]
        flow_id = str(flow_ref["id"])
        explanation = item["businessExplanation"]
        findings.append(
            {
                "findingId": f"cmp-unreachable-{flow_id}",
                "module": MODULE,
                "isMandatory": IS_MANDATORY,
                "ruleCode": str(item.get("reasonCode", "NO_AISLE_ACCESS")),
                "severity": "hard_gate",
                "title": f"流线不可达（{_flow_label(snapshot, flow_id)}）",
                "businessExplanation": {
                    "trigger": str(explanation["trigger"]),
                    "systemAction": str(explanation["systemAction"]),
                    "shopfloorHandling": str(explanation["shopfloorHandling"]),
                },
                "evidence": [],
                "acknowledgment": None,
            }
        )

    return {"module": MODULE, "isMandatory": IS_MANDATORY, "findings": findings}
