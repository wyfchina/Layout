"""对抗式前提证伪模块（必答门控）。

内置 6 条离线确定性前提证伪规则（严格对应设计 §4.3 规则编码），每条命中均输出
三段式中文质询（发现的前提或风险 → 忽视后的业务后果 → 评审前需核实事项）与引用事实数值。
本模块**不自动否决商业决策**，只要求责任人逐条说明与签认；只接收
:class:`~engine.ai_governance.snapshot.GovernanceSnapshot`。
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Mapping

from engine.ai_governance.snapshot import GovernanceSnapshot

MODULE = "adversarial"
IS_MANDATORY = True

#: 默认回收期门槛（年），可由调用方覆盖
DEFAULT_PAYBACK_THRESHOLD_YEARS = 3.0
#: 固定装卸时间占比门槛
HANDLING_TIME_DOMINATED_RATIO = 0.70
#: 回流/返工类关键字（英文小写匹配 + 中文原样匹配）
REVERSE_FLOW_KEYWORDS: tuple[str, ...] = (
    "return",
    "rework",
    "scrap",
    "empty",
    "回流",
    "空托盘",
    "返工",
    "废品",
)

RULE_CODES: tuple[str, ...] = (
    "PREMISE_UNAPPROVED_CAPEX",
    "PREMISE_LONG_PAYBACK",
    "PREMISE_MISSING_REVERSE_FLOW",
    "PREMISE_AVG_MASKS_PEAK",
    "PREMISE_HANDLING_TIME_DOMINATED",
    "PREMISE_INCOMPLETE_OPEX_OR_MIXED_TRAFFIC",
)

FINDING_IDS: dict[str, str] = {
    "PREMISE_UNAPPROVED_CAPEX": "adv-premise-unapproved-capex",
    "PREMISE_LONG_PAYBACK": "adv-premise-long-payback",
    "PREMISE_MISSING_REVERSE_FLOW": "adv-premise-missing-reverse-flow",
    "PREMISE_AVG_MASKS_PEAK": "adv-premise-avg-masks-peak",
    "PREMISE_HANDLING_TIME_DOMINATED": "adv-premise-handling-time-dominated",
    "PREMISE_INCOMPLETE_OPEX_OR_MIXED_TRAFFIC": "adv-premise-incomplete-opex-or-mixed-traffic",
}

SYSTEM_ACTION = "将该项列为定稿前必答质询项，不自动否决方案。"


def _finding(
    rule_code: str,
    *,
    title: str,
    trigger: str,
    shopfloor: str,
    evidence: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "findingId": FINDING_IDS[rule_code],
        "module": MODULE,
        "isMandatory": IS_MANDATORY,
        "ruleCode": rule_code,
        "title": title,
        "businessExplanation": {
            "trigger": trigger,
            "systemAction": SYSTEM_ACTION,
            "shopfloorHandling": shopfloor,
        },
        "evidence": evidence,
        "acknowledgment": None,
    }


def _scenario_entry(comparison: Mapping[str, Any] | None, scenario_id: str) -> Mapping[str, Any] | None:
    if comparison is None:
        return None
    for entry in comparison.get("scenarios", ()):
        if str(entry.get("scenarioId")) == scenario_id:
            return entry
    return None


def _find_reverse_flow(snapshot: GovernanceSnapshot) -> Mapping[str, Any] | None:
    """查找覆盖端到端（具备起止工位引用）的回流/返工类流线。"""
    for flow in snapshot.anchors.get("materialFlowSpecs", ()):
        if str(flow.get("flowType")) == "subjective_opinion":
            continue
        if not flow.get("fromRoleRef") or not flow.get("toRoleRef"):
            continue
        text = " ".join(
            str(flow.get(key, "")) for key in ("id", "flowCode", "displayName")
        ).lower()
        if any(keyword in text for keyword in REVERSE_FLOW_KEYWORDS):
            return flow
    return None


def _handling_time_rows(snapshot: GovernanceSnapshot) -> list[dict[str, Any]]:
    equipments = snapshot.equipment_by_id()
    fixed_seconds: dict[str, float] = defaultdict(float)
    total_seconds: dict[str, float] = defaultdict(float)
    for flow in snapshot.flows:
        if not flow["reachable"]:
            continue
        eqp_id = flow["equipmentId"]
        if not eqp_id:
            continue
        eqp = equipments.get(str(eqp_id))
        trip_time = flow["tripTimeSec"]
        if eqp is None or trip_time is None:
            continue
        intensity = float(flow["intensity"])
        fixed_seconds[str(eqp_id)] += intensity * float(eqp["pickUpDropOffTimeSec"])
        total_seconds[str(eqp_id)] += intensity * float(trip_time)

    rows: list[dict[str, Any]] = []
    for eqp_id in sorted(total_seconds):
        total = total_seconds[eqp_id]
        if total <= 0:
            continue
        ratio = fixed_seconds[eqp_id] / total
        eqp = equipments.get(eqp_id, {})
        rows.append(
            {
                "equipmentId": eqp_id,
                "displayName": str(eqp.get("displayName", eqp_id)),
                "fixedHandlingHours": fixed_seconds[eqp_id] / 3600.0,
                "totalHandlingHours": total / 3600.0,
                "fixedRatio": ratio,
            }
        )
    return rows


def run(
    snapshot: GovernanceSnapshot,
    *,
    payback_threshold_years: float = DEFAULT_PAYBACK_THRESHOLD_YEARS,
) -> dict[str, Any]:
    """执行 6 条离线确定性前提证伪规则，返回必答门控条目。"""
    findings: list[dict[str, Any]] = []
    comparison = snapshot.comparison
    entry = _scenario_entry(comparison, snapshot.scenario_id)

    # 1) 未批准搬迁投资假设
    capex = comparison.get("capexAssumption") if comparison is not None else None
    if capex is not None and str(capex.get("authorityStatus")) != "approved":
        value = float(capex.get("value", 0.0))
        findings.append(
            _finding(
                "PREMISE_UNAPPROVED_CAPEX",
                title="搬迁投资假设尚未获正式批准",
                trigger=(
                    f"对比结论引用了尚未取得正式报价与预算审批的搬迁投资假设 {value:,.0f} 元"
                    "（当前仅为概念估算），据此计算的节约与回收期均建立在未报价估算之上。"
                ),
                shopfloor=(
                    "核实工程部正式搬迁与管线改造报价，并确认预算审批状态后再据此定稿；"
                    "在正式报价到位前，节约与回收期结论应标注为假设推演。"
                ),
                evidence=[
                    {"label": "搬迁投资假设金额", "value": value, "unit": "CNY"},
                    {"label": "假设键名", "value": str(capex.get("key")), "unit": "enum"},
                    {"label": "审批状态", "value": str(capex.get("authorityStatus")), "unit": "enum"},
                ],
            )
        )

    # 2) 回收期过长
    payback = entry.get("paybackYears") if entry is not None else None
    if payback is not None and float(payback) > float(payback_threshold_years):
        findings.append(
            _finding(
                "PREMISE_LONG_PAYBACK",
                title="静态回收期超过参考门槛",
                trigger=(
                    f"方案静态回收期为 {float(payback):.2f} 年，超过 {float(payback_threshold_years):.1f} 年参考门槛。"
                ),
                shopfloor=(
                    "核实工程部正式搬迁报价，并补充在制品减少、安全整改刚性价值或装卸改善收益后，"
                    "再决定是否立项。"
                ),
                evidence=[
                    {"label": "静态回收期", "value": float(payback), "unit": "year"},
                    {"label": "参考门槛", "value": float(payback_threshold_years), "unit": "year"},
                ],
            )
        )

    # 3) 缺少回流/返工流线
    reverse_flow = _find_reverse_flow(snapshot)
    if reverse_flow is None:
        findings.append(
            _finding(
                "PREMISE_MISSING_REVERSE_FLOW",
                title="主锚点缺少回流/返工类流线",
                trigger=(
                    "主锚点物料流线清单中未检出回流、空托盘、返工或废品类且覆盖端到端的流线，"
                    "搬运量与工时可能漏算空托盘回流、返工与废品流。"
                ),
                shopfloor="核实是否漏登记空托盘回流、返工与废品搬运流线；漏登记会低估搬运量、工时与年化运行成本。",
                evidence=[{"label": "检查范围", "value": "anchors.materialFlowSpecs", "unit": "enum"}],
            )
        )

    # 4) 日均值掩盖尖峰
    if not snapshot.has_des_sim:
        findings.append(
            _finding(
                "PREMISE_AVG_MASKS_PEAK",
                title="仅用日均强度评估，缺少班次尖峰校核",
                trigger=(
                    "情景缺少离散事件仿真视图，通道负荷与设备能力仅按日均强度（或未批准的尖峰系数假设）评估，"
                    "无法反映班次到发波峰。"
                ),
                shopfloor=(
                    "核实班次到发波峰曲线，补齐离散事件仿真视图（班次日历、尖峰系数、通道能力与设备可靠性）后复算。"
                ),
                evidence=[
                    {"label": "仿真视图", "value": "views/des_sim.json", "unit": "enum"},
                    {"label": "视图状态", "value": "缺失", "unit": "enum"},
                ],
            )
        )

    # 5) 固定装卸时间占比过高
    handling_rows = _handling_time_rows(snapshot)
    dominated = [row for row in handling_rows if row["fixedRatio"] > HANDLING_TIME_DOMINATED_RATIO]
    if dominated:
        worst = max(dominated, key=lambda row: row["fixedRatio"])
        evidence = [
            {
                "label": f"{row['displayName']} 固定装卸工时占比",
                "value": round(row["fixedRatio"] * 100.0, 4),
                "unit": "%",
            }
            for row in handling_rows
        ]
        evidence.extend(
            [
                {"label": f"{row['displayName']} 总搬运工时", "value": round(row["totalHandlingHours"], 6), "unit": "h"}
                for row in handling_rows
            ]
        )
        rank_pct = entry.get("compareRankPrPct") if entry is not None else None
        if rank_pct is not None:
            evidence.append({"label": "工艺路线总距相对基线变化", "value": float(rank_pct), "unit": "%"})
        findings.append(
            _finding(
                "PREMISE_HANDLING_TIME_DOMINATED",
                title="搬运工时被固定装卸时间主导",
                trigger=(
                    f"{worst['displayName']}的固定装卸时间占其总搬运工时 {worst['fixedRatio'] * 100.0:.2f}%，"
                    f"超过 {HANDLING_TIME_DOMINATED_RATIO * 100.0:.0f}% 门槛；仅缩短搬运距离对总工时与成本的改善有限。"
                ),
                shopfloor=(
                    "核实是否更应优先优化装卸工装、载具批量或单元化配送，而非继续压缩搬运距离；"
                    "距离优化的边际收益需与装卸改善一并评估。"
                ),
                evidence=evidence,
            )
        )

    # 6) OPEX 口径不完整或存在混行交叉
    unreachable_count = len(snapshot.unreachable_flows)
    mixed_edges = int(snapshot.crossing_summary.get("mixedTrafficEdgeCount", 0))
    if unreachable_count > 0 or mixed_edges > 0:
        parts: list[str] = []
        if unreachable_count > 0:
            parts.append(f"存在 {unreachable_count} 条不可达流线，导致工时与年化运行成本口径不完整")
        if mixed_edges > 0:
            parts.append(f"存在 {mixed_edges} 条动力车与人工搬运混行的通道边")
        findings.append(
            _finding(
                "PREMISE_INCOMPLETE_OPEX_OR_MIXED_TRAFFIC",
                title="成本口径不完整或存在人车混行",
                trigger="；".join(parts) + "。",
                shopfloor=(
                    "补齐不可达流线的接入走廊后重算成本口径；"
                    "对混行走廊评估人车分流、地面分隔或错峰作业，并复核其安全与效率影响。"
                ),
                evidence=[
                    {"label": "不可达流线数", "value": unreachable_count, "unit": "count"},
                    {"label": "混行通道边数", "value": mixed_edges, "unit": "count"},
                ],
            )
        )

    return {"module": MODULE, "isMandatory": IS_MANDATORY, "findings": findings}
