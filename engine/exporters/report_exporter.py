"""JSON / HTML 对比报告导出器（阶段 1）。

产物：
- 每个情景的确定性回执 ``<out>/<scenarioId>/receipt.json``；
- 多方案对比报告 ``<out>/comparison.json`` 与自包含浅色工程风 ``<out>/comparison.html``。

HTML 仅使用内联 CSS（对齐 VSMTool 浅色工程工具风令牌），不依赖任何外部资源。
正文只呈现中文业务名称与中文标签；原始 ``flowId / roleId / reasonCode / violationType``、
路径节点/边序列与分视图 SHA-256 统一收纳在各情景底部的 ``<details>`` 工程视角折叠块内。
"""

from __future__ import annotations

import html
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from engine.parsers.case_loader import CasePackage
from engine.solvers import metric_policy as mp
from engine.solvers.evaluator import EvaluationResult, FlowEvaluation


def flow_to_dict(f: FlowEvaluation) -> dict[str, Any]:
    return {
        "flowId": f.flow_id,
        "flowCode": f.flow_code,
        "displayName": f.display_name,
        "flowType": f.flow_type,
        "category": f.flow_category,
        "intensity": f.intensity,
        "fromRoleId": f.from_role_id,
        "toRoleId": f.to_role_id,
        "fromRoleName": f.from_role_name,
        "toRoleName": f.to_role_name,
        "equipmentId": f.equipment_id,
        "equipmentName": f.equipment_name,
        "transportMode": f.transport_mode,
        "euclidDistanceM": f.euclid_distance_m,
        "actualDistanceM": f.actual_distance_m,
        "tripTimeSec": f.trip_time_sec,
        "reachable": f.reachable,
        "reasonCode": f.reason_code,
        "detail": f.detail,
        "nodePath": f.node_path,
        "edgePath": f.edge_path,
        "accessStartM": f.access_start_m,
        "accessEndM": f.access_end_m,
        "sourceRefs": f.source_refs,
    }


def _write_json(path: Path, payload: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def write_scenario_receipt(result: EvaluationResult, out_dir: Path) -> Path:
    """写出单情景回执与原样 JSON。"""
    return _write_json(Path(out_dir) / result.scenario_id / "receipt.json", result.receipt)


def export_report(
    case: CasePackage,
    results: list[EvaluationResult],
    comparison: dict[str, Any],
    out_dir: Path,
    *,
    generated_at: str | None = None,
    governance_reviews: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Path]:
    """写出各情景回执、对比 JSON 与对比 HTML，返回产物路径字典。

    ``governance_reviews``：可选的 ``{scenarioId: 审查回执}`` 映射（由
    ``engine.ai_governance.reviewer.run_review`` / ``present`` 产出）。传入时会在 HTML
    报告顶部渲染门控提示，并在末尾为已签认放行的情景追加签认附录；缺省 ``None`` 时
    行为与阶段 1/2 完全一致。
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    generated = generated_at or datetime.now(timezone.utc).isoformat(timespec="seconds")

    paths: dict[str, Path] = {}
    for r in results:
        paths[f"receipt:{r.scenario_id}"] = write_scenario_receipt(r, out_dir)

    payload: dict[str, Any] = {
        "generatedAt": generated,
        "engineVersion": results[0].receipt["engineVersion"] if results else "",
        "comparison": comparison,
        "scenarios": [
            {
                "scenarioId": r.scenario_id,
                "scenarioMeta": case.scenario(r.scenario_id).meta,
                "receipt": r.receipt,
                "flows": [flow_to_dict(f) for f in r.flows],
                "edgeLoads": [e.to_dict() for e in r.edge_loads],
                "heatmapSummary": [s.to_dict() for s in r.heatmap_summary],
                "warnings": r.warnings,
            }
            for r in results
        ],
    }
    json_path = _write_json(out_dir / "comparison.json", payload)
    html_path = out_dir / "comparison.html"
    html_path.write_text(
        render_html(case, results, comparison, generated, governance_reviews=governance_reviews),
        encoding="utf-8",
    )
    paths["comparisonJson"] = json_path
    paths["comparisonHtml"] = html_path
    return paths


# ---------------------------------------------------------------------------
# HTML 渲染
# ---------------------------------------------------------------------------

_CSS = """
:root{--bg:#F8FAFC;--surface:#FFFFFF;--border:#E2E8F0;--border-strong:#CBD5E1;--text:#0F172A;--muted:#64748B;--primary:#2563EB;--soft:#EFF6FF;--ok:#10B981;--warn:#F59E0B;--bad:#EF4444}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:13px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei",sans-serif}
.wrap{max-width:1280px;margin:0 auto;padding:24px}
h1{font-size:20px;margin:0 0 6px}
h2{font-size:15px;margin:28px 0 10px;padding-left:8px;border-left:3px solid var(--primary)}
h3{font-size:14px;margin:18px 0 8px}
.meta{color:var(--muted);font-size:12px;margin-bottom:16px}
.meta span{margin-right:16px}
.card{background:var(--surface);border:1px solid var(--border);border-radius:8px;padding:14px 16px;margin-bottom:14px;box-shadow:0 1px 2px rgba(15,23,42,.04)}
table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}
th,td{padding:6px 10px;border-bottom:1px solid var(--border);text-align:left;vertical-align:top}
th{background:#F8FAFC;color:var(--muted);font-weight:600;font-size:12px;white-space:nowrap}
td.num,th.num{text-align:right;white-space:nowrap}
.badge{display:inline-block;padding:1px 8px;border-radius:999px;font-size:12px;line-height:18px}
.b-ok{background:#DCFCE7;color:#166534}.b-warn{background:#FEF3C7;color:#92400E}.b-bad{background:#FEE2E2;color:#991B1B}.b-muted{background:#F1F5F9;color:#475569}
.pos{color:#059669}.neg{color:#DC2626}
code{background:#F1F5F9;border-radius:4px;padding:0 4px;font-size:12px}
.small{font-size:12px;color:var(--muted)}
details{margin-top:8px}
footer{margin-top:28px;color:var(--muted);font-size:12px}
"""

#: 指标分组 → 中文业务名称
CATEGORY_LABELS = {"PR": "工艺路线", "FT": "起止频次", "SU": "主观关系"}
#: 搬运方式 → 中文业务名称
TRANSPORT_MODE_LABELS = {
    "forklift": "叉车",
    "agv": "AGV 自动导引车",
    "manual_cart": "手推车",
    "pedestrian": "行人",
}
#: 不可达原因代码 → 中文业务标签
REASON_LABELS = {
    "NO_AISLE_ACCESS": "通道未连通",
    "WIDTH_OR_HEIGHT_EXCEEDED": "通道净宽或限高不足",
    "ONE_WAY_DEADLOCK": "单行道方向死锁",
    "MODE_FORBIDDEN": "该搬运方式不允许通行",
    "BLOCKED_BY_OBSTACLE": "接入段被障碍阻断",
}
#: 违约检出类型 → 中文业务标签
VIOLATION_TYPE_LABELS = {
    "STATION_OVERLAP": "工位外轮廓重叠",
    "OUT_OF_BOUNDS": "超出厂房边界",
    "OBSTACLE_COLLISION": "与障碍物碰撞",
    "MIN_DISTANCE_VIOLATION": "净距规则违约",
}
#: 违约级别 → 中文业务标签
SEVERITY_LABELS = {"hard_gate": "硬约束阻断", "warning": "预警提示"}
#: 情景类型 → 中文业务标签
SCENARIO_TYPE_LABELS = {
    "baseline": "现状基线",
    "candidate": "候选方案",
    "fault_injection": "故障注入（负例）",
}
#: 物流统计来源（物理范围）→ 中文业务说明（阶段 7A-1 第三次复审规范建议 3：正文不出现技术枚举）
LOGISTICS_SCOPE_LABELS = {
    "pr_only": "仅工艺路线（PR）",
    "ft_only": "仅起止趟次（FT）",
    "physical_pr_ft": "工艺路线 + 起止趟次（已确认互不重叠）",
    "legacy_all_sum": "历史兼容全量合计",
    "subjective_only": "仅主观关系（SU，不含物理搬运）",
}
#: 可比状态 → 中文业务说明（不含无条件的「可给出排名与经济结论」文案，由下方按实际可用性动态组合）
COMPARABILITY_LABELS = {
    "comparable": "周期与物流统计来源一致",
    "incompatible_period_or_scope": "不可比（周期或物流统计来源不一致，不得给出经济结论）",
}


def _e(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _fmt_num(value: float | None, digits: int = 2) -> str:
    if value is None:
        return "—"
    return f"{value:,.{digits}f}"


def _fmt_int(value: int | None) -> str:
    return "—" if value is None else f"{value:,d}"


def _delta_span(pct: float | None, *, lower_is_better: bool = True) -> str:
    if pct is None:
        return "—"
    cls = "pos" if (pct < 0) == lower_is_better else ("neg" if abs(pct) > 1e-9 else "")
    return f'<span class="{cls}">{pct:+.2f}%</span>'


def _label(mapping: dict[str, str], code: Any, fallback: str = "—") -> str:
    """英文枚举 → 中文业务标签；未知枚举退回原文，绝不静默丢弃。"""
    if code is None:
        return fallback
    return mapping.get(str(code), str(code))


def _scenario_badge_cls(scenario_type: Any) -> str:
    if scenario_type == "baseline":
        return "b-ok"
    if scenario_type == "fault_injection":
        return "b-warn"
    return "b-muted"


def _anchor_display_names(anchors: dict[str, Any]) -> dict[str, str]:
    """收集全部主锚点对象的 ``id → displayName`` 映射（供正文显示中文业务名称）。"""
    names: dict[str, str] = {}
    for value in anchors.values():
        if not isinstance(value, list):
            continue
        for item in value:
            if isinstance(item, dict) and item.get("id") and item.get("displayName"):
                names.setdefault(str(item["id"]), str(item["displayName"]))
    return names


def _node_replacements(layout: dict[str, Any]) -> dict[str, str]:
    """通道骨架节点的中文替换表（正文用节点业务名称代替内部编号）。

    引擎诊断文案形如 ``"{label} {nodeId} 没有连接任何通道边"``，因此同时登记
    ``"{label} {nodeId}"`` 组合键（长键优先替换，避免出现重复名称）与单独的 ``nodeId``。
    """
    graph = layout.get("aisleGraph", {}) if isinstance(layout, dict) else {}
    replacements: dict[str, str] = {}
    for n in graph.get("nodes", []):
        node_id = str(n["nodeId"])
        label = str(n.get("label", node_id))
        replacements[f"{label} {node_id}"] = f"“{label}”"
        replacements[node_id] = f"“{label}”"
    return replacements


def _business_text(text: str, replacements: dict[str, str]) -> str:
    """把业务说明里的内部编号与英文枚举替换为中文业务名称（长键优先，避免截断误替换）。"""
    for raw, label in sorted(replacements.items(), key=lambda kv: -len(kv[0])):
        if raw and raw in text:
            text = text.replace(raw, label)
    return text


# ---------------------------------------------------------------------------
# 治理门控提示与签认附录（阶段 3A）
# ---------------------------------------------------------------------------

#: 治理模块顺序（与 ``engine.ai_governance.reviewer.MODULE_ORDER`` 保持一致）
_GOVERNANCE_MODULES: tuple[str, ...] = ("knowledge", "diagnosis", "compliance", "adversarial")


def _review_findings(review: dict[str, Any]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for name in _GOVERNANCE_MODULES:
        module_result = review.get("modules", {}).get(name, {}) or {}
        findings.extend(module_result.get("findings", []) or [])
    return findings


def _governance_state(review: dict[str, Any] | None) -> str:
    """判定展示态：``cleared`` / ``stale`` / ``pending``（含未审查）。"""
    if review is None:
        return "pending"
    if bool(review.get("isStale")) or str(review.get("gateStatus")) == "stale":
        return "stale"
    return "cleared" if str(review.get("gateStatus")) == "cleared" else "pending"


def _governance_banner_html(scenario_name: str, review: dict[str, Any] | None) -> str:
    state = _governance_state(review)
    if state == "cleared":
        style = "border-color:#10B981;background:#F0FDF4"
        title = "已完成必答门控签认"
        detail = "全部必答质询均已人工回应并留痕，签认附录见报告末尾。"
    elif state == "stale":
        style = "border-color:#EF4444;background:#FEF2F2"
        title = "布局已变更，历史签认已过期"
        detail = "绑定摘要与当前情景不一致，旧签认不得用于放行新方案，需重新审查并签认。"
    else:
        style = "border-color:#F59E0B;background:#FFFBEB"
        title = "未完成必答门控签认"
        if review is None:
            detail = "该情景尚未发起治理审查；导出正式评审报告前需完成四模块审查与逐条签认。"
        else:
            pending = [
                finding
                for finding in _review_findings(review)
                if finding.get("isMandatory") and not finding.get("acknowledgment")
            ]
            detail = f"尚有 {len(pending)} 条必答质询未回应；导出正式评审报告前需完成逐条签认。"
    return (
        f'<div class="card" style="{style}">'
        f"<strong>治理门控提示 · {_e(scenario_name)}</strong>：{_e(title)}。{_e(detail)}</div>"
    )


def _governance_appendix_html(scenario_name: str, review: dict[str, Any]) -> str:
    rows: list[str] = []
    rule_rows: list[str] = []
    for finding in _review_findings(review):
        ack = finding.get("acknowledgment")
        if not ack:
            continue
        rule = finding.get("ruleCode") or finding.get("cardId") or finding.get("category") or "—"
        title = finding.get("title") or "—"
        rows.append(
            f"<tr><td>{_e(title)}</td>"
            f"<td>{_e(ack.get('actionLabel') or ack.get('action'))}</td>"
            f"<td>{_e(ack.get('rationale'))}</td>"
            f"<td>{_e(ack.get('signerName'))}</td>"
            f"<td>{_e(ack.get('acknowledgedAt'))}</td></tr>"
        )
        rule_rows.append(
            f"<tr><td>{_e(title)}</td>"
            f"<td><code>{_e(finding.get('findingId') or '—')}</code></td>"
            f"<td><code>{_e(rule)}</code></td></tr>"
        )
    bound = review.get("boundHashes", {}) or {}
    bound_rows = "".join(
        f"<tr><td><code>{_e(key)}</code></td>"
        f"<td><code>{_e(value if value is not None else 'null')}</code></td></tr>"
        for key, value in bound.items()
    )
    identity_rows = "".join(
        f"<tr><td><code>{_e(key)}</code></td>"
        f"<td><code>{_e(review.get(key) if review.get(key) is not None else 'null')}</code></td></tr>"
        for key in ("reviewId", "receiptId", "reviewMode")
    )
    return (
        f"<h3>{_e(scenario_name)}</h3><div class=\"card\">"
        "<p class=\"small\">门控状态：已签认放行（全部必答质询均已人工回应并留痕）。</p>"
        "<table><tr><th>质询项</th><th>处置动作</th>"
        "<th>回应理由</th><th>签认人</th><th>签认时间</th></tr>"
        f"{''.join(rows)}</table>"
        "<details><summary>工程视角：审查标识与绑定摘要</summary>"
        f"<p class=\"small\">审查标识</p><table>{identity_rows}</table>"
        f"<p class=\"small\">质询项规则编码</p>"
        f"<table><tr><th>质询项</th><th>findingId</th><th>规则编码</th></tr>{''.join(rule_rows)}</table>"
        f"<p class=\"small\">绑定摘要</p><table>{bound_rows}</table>"
        "</details>"
        "</div>"
    )


def render_html(
    case: CasePackage,
    results: list[EvaluationResult],
    comparison: dict[str, Any],
    generated_at: str,
    *,
    governance_reviews: dict[str, dict[str, Any]] | None = None,
) -> str:
    case_meta = case.case_meta
    equipments = {e["id"]: e for e in case.anchors.get("handlingEquipmentProfiles", [])}
    role_names = _anchor_display_names(case.anchors)
    period_hours = float(case_meta.get("periodWorkHours", 8.0))
    rows = comparison.get("scenarios", [])
    baseline_id = comparison.get("baselineScenarioId")
    by_id = {r.scenario_id: r for r in results}

    # 阶段 7A-1：单位一律取自评价周期（禁止固定「米/日」），排名按生效指标，经济学口径按可用性门控
    period_key = str(case_meta.get("evaluationPeriod") or "")
    period_meta = mp.PERIOD_META.get(period_key, {})
    dist_unit = period_meta.get("distanceUnit", "m/周期")
    hours_unit = period_meta.get("hoursUnit", "h/周期")
    active_metric = comparison.get("activeMetricKey")
    rank_by_metric = comparison.get("compareRankPctByMetric") or {}
    requires_user_choice = bool(comparison.get("requiresUserChoice"))
    comparability = comparison.get("comparabilityStatus")
    incomparable_reasons = list(comparison.get("incomparableReasons") or [])
    metric_labels = {
        "tvdActualPr": "工艺路线实际总距（PR）",
        "tvdActualFt": "起止趟次实际总距（FT）",
        "tvdActualSu": "主观关系实际总距（SU）",
        "tvdActualPhysical": "物理搬运总距（PR+FT，已确认互不重叠）",
        "objectiveScore": "综合目标得分",
    }
    # 阶段 7A-1 第五次复审规范 4：全组无有效物流数据时，排名栏不得再引导「选择物流统计口径」，
    # 应提示先补充搬运或关系数据（只有多来源待选时才引导选择口径）。
    no_valid_data = bool(rows) and all(
        str((r.get("metricSummary") or {}).get("physicalAggregateStatus") or "") in ("no_valid_data", "")
        for r in rows
    )

    def _availability(row: dict[str, Any], key: str) -> tuple[bool, str | None]:
        summary = row.get("metricSummary") or {}
        entry = (summary.get("metricAvailability") or {}).get(key)
        if isinstance(entry, dict):
            return bool(entry.get("available", True)), entry.get("reason")
        return True, None

    def _availability_entry(row: dict[str, Any], key: str) -> dict[str, Any]:
        summary = row.get("metricSummary") or {}
        entry = (summary.get("metricAvailability") or {}).get(key)
        return entry if isinstance(entry, dict) else {}

    def _unavailable_text(row: dict[str, Any], key: str) -> str:
        """主表「不可用」文案（阶段 7A-1 第六次复审补验 1）。

        区分「无有效数据」（来源不存在）与「部分结果」（来源存在但数据不完整），并附简明原因；
        主表**绝不**印出断路后的局部总距、局部通道效率或空案例的 0.0000。
        """
        entry = _availability_entry(row, key)
        reason = str(entry.get("reason") or "").strip().rstrip("。")
        if not entry.get("sourcePresent", True):
            kind = "无有效数据"
        elif not entry.get("dataComplete", True):
            kind = "部分结果"
        else:
            kind = "不可用"
        return f"不可用（{kind}{'：' + reason if reason else ''}）"

    out: list[str] = []
    out.append("<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">")
    out.append(f"<title>{_e(case_meta.get('caseName', case.case_id))} · 多方案计算对比报告</title>")
    out.append(f"<style>{_CSS}</style></head><body><div class=\"wrap\">")
    out.append(f"<h1>{_e(case_meta.get('caseName', case.case_id))} · 多方案确定性计算对比报告</h1>")
    out.append(
        "<div class=\"meta\">"
        f"<span>案例编号：<code>{_e(case.case_id)}</code></span>"
        f"<span>引擎版本：{_e(results[0].receipt['engineVersion'] if results else '')}</span>"
        f"<span>生成时间：{_e(generated_at)}</span>"
        f"<span>评价周期：{_e(period_meta.get('name', '—'))}"
        f"（每周期 {_fmt_num(period_hours, 1)} 小时，"
        f"每年 {_fmt_int(case_meta.get('periodsPerYear'))} 个周期）</span>"
        "</div>"
    )

    # ---------------- 治理门控提示（仅在显式传入审查记录时渲染） ----------------
    if governance_reviews is not None:
        out.append("<h2>治理门控状态</h2>")
        for row in rows:
            scenario_id = str(row["scenarioId"])
            out.append(
                _governance_banner_html(
                    str(row.get("scenarioName", scenario_id)), governance_reviews.get(scenario_id)
                )
            )

    # ---------------- 核心 KPI 对比表 ----------------
    out.append("<h2>一、核心 KPI 与经济性对比</h2><div class=\"card\"><table>")
    head = "<tr><th>评价指标</th><th>单位</th>" + "".join(
        f"<th class=\"num\">{_e(r['scenarioName'])}"
        + ("（基线）" if r["scenarioId"] == baseline_id else "")
        + f"<br><span class=\"badge {_scenario_badge_cls(r.get('scenarioType'))}\">"
        f"{_e(_label(SCENARIO_TYPE_LABELS, r.get('scenarioType')))}</span></th>"
        for r in rows
    ) + "</tr>"
    out.append(head)

    def kpi_row(label: str, unit: str, getter, digits: int = 2, formatter=None) -> None:
        cells = []
        for r in rows:
            value = getter(r)
            if value is None:
                text = "—"
            elif formatter is not None:
                text = formatter(value)
            else:
                text = f"{value:,.{digits}f}"
            cells.append(f"<td class=\"num\">{text}</td>")
        out.append(f"<tr><td>{_e(label)}</td><td>{_e(unit)}</td>{''.join(cells)}</tr>")

    def kpi_row_gated(
        label: str, unit: str, avail_key: str, getter, digits: int = 2, formatter=None
    ) -> None:
        """按指标可用性渲染（阶段 7A-1 第六次复审补验 1）：可用才出数，不可用标原因。"""
        cells = []
        for r in rows:
            if not _availability(r, avail_key)[0]:
                cells.append(f"<td class=\"num\">{_e(_unavailable_text(r, avail_key))}</td>")
                continue
            value = getter(r)
            if value is None:
                text = "—"
            elif formatter is not None:
                text = formatter(value)
            else:
                text = f"{value:,.{digits}f}"
            cells.append(f"<td class=\"num\">{text}</td>")
        out.append(f"<tr><td>{_e(label)}</td><td>{_e(unit)}</td>{''.join(cells)}</tr>")

    as_int = lambda v: f"{int(v):,d}"  # noqa: E731
    as_text = lambda v: _e(v)  # noqa: E731
    as_bool = lambda v: (  # noqa: E731
        '<span class="badge b-ok">是</span>' if v else '<span class="badge b-bad">否</span>'
    )

    # 阶段 7A-1 第六次复审规范 2：排名栏标题四态——有生效指标 / 无有效数据 / 口径不可比 /
    # 仅在真正需要用户二选一时才提示「待选择物流统计口径」。
    if active_metric:
        rank_metric_title = metric_labels.get(str(active_metric)) or str(active_metric)
    elif no_valid_data:
        rank_metric_title = "无有效物流数据"
    elif comparability != "comparable":
        rank_metric_title = "口径不可比，需统一比较口径"
    elif requires_user_choice:
        rank_metric_title = "待选择物流统计口径"
    else:
        rank_metric_title = "无（不推荐）"

    # 阶段 7A-1 第六次复审补验 1：分来源指标逐项按可用性渲染（PR / FT / SU 各自门控），
    # 不可用时主表只出「不可用（原因）」，部分结果移到下方诊断区。
    kpi_row_gated("工艺路线直线总距", dist_unit, "tvdActualPr", lambda r: r["metrics"]["tvdEuclidPr"], digits=4)
    kpi_row_gated("工艺路线实际总距", dist_unit, "tvdActualPr", lambda r: r["metrics"]["tvdActualPr"], digits=4)
    kpi_row_gated("通道效率（工艺路线）", "%", "tvdActualPr", lambda r: r["metrics"]["aisleEffectivenessPrPct"])
    kpi_row(
        f"排名得分（{rank_metric_title}）",
        "%",
        lambda r: (rank_by_metric.get(str(active_metric)) or {}).get(r["scenarioId"])
        if active_metric
        else None,
    )
    kpi_row("是否参与排名", "—", lambda r: r.get("isEligibleForRanking"), formatter=as_bool)
    kpi_row(
        "不参与排名原因",
        "—",
        lambda r: "；".join(r.get("ineligibleReasons") or []) or "—",
        formatter=as_text,
    )
    kpi_row_gated(
        "起止频次直线总距 / 实际总距",
        dist_unit,
        "tvdActualFt",
        lambda r: f"{r['metrics']['tvdEuclidFt']:,.4f} / {r['metrics']['tvdActualFt']:,.4f}",
        formatter=as_text,
    )
    kpi_row_gated("通道效率（起止频次）", "%", "tvdActualFt", lambda r: r["metrics"]["aisleEffectivenessFtPct"])
    kpi_row_gated(
        "主观关系直线总距 / 实际总距",
        "权重·m",
        "tvdActualSu",
        lambda r: f"{r['metrics']['tvdEuclidSu']:,.4f} / {r['metrics']['tvdActualSu']:,.4f}",
        formatter=as_text,
    )
    kpi_row_gated("通道效率（主观关系）", "%", "tvdActualSu", lambda r: r["metrics"]["aisleEffectivenessSuPct"])
    for eid, eqp in equipments.items():
        if not any(eid in r["metrics"]["handlingHoursByEquipment"] for r in rows):
            continue
        kpi_row(
            f"{eqp.get('displayName', eid)} 总搬运工时",
            hours_unit,
            lambda r, eid=eid: (
                r["metrics"]["handlingHoursByEquipment"].get(eid)
                if _availability(r, "handlingHoursByEquipment")[0]
                else None
            ),
            digits=6,
        )
        kpi_row(
            f"{eqp.get('displayName', eid)} 理论需求台数",
            "台",
            lambda r, eid=eid: (
                r["metrics"]["requiredFleetByEquipment"].get(eid)
                if _availability(r, "requiredFleetByEquipment")[0]
                else None
            ),
            formatter=as_int,
        )
        kpi_row(
            f"{eqp.get('displayName', eid)} 负荷率",
            "%",
            lambda r, eid=eid, eqp=eqp: (
                r["metrics"]["handlingHoursByEquipment"].get(eid, 0.0) / (eqp.get("fleetAvailableQty", 1) * period_hours) * 100.0
                if eqp.get("fleetAvailableQty", 1) and _availability(r, "handlingHoursByEquipment")[0]
                else None
            ),
        )
    kpi_row(
        "年化搬运运行成本",
        "元/年",
        lambda r: r["metrics"]["annualOpex"] if _availability(r, "annualOpex")[0] else None,
    )
    kpi_row(
        "经济性不可用原因",
        "—",
        lambda r: _availability(r, "annualOpex")[1] or "—",
        formatter=as_text,
    )
    kpi_row("相对基线年节约", "元/年", lambda r: r["deltaVsBaseline"]["annualOpexSaving"] if r["deltaVsBaseline"] else None)
    kpi_row("简单投资回收期（按假设搬迁费）", "年", lambda r: r["paybackYears"])
    kpi_row("硬约束阻断", "条", lambda r: r["kpiCounts"]["hardGateViolations"], formatter=as_int)
    kpi_row("预警提示", "条", lambda r: r["kpiCounts"]["warningViolations"], formatter=as_int)
    kpi_row("不可达断路流线", "条", lambda r: r["kpiCounts"]["unreachableFlows"], formatter=as_int)
    # 阶段 7A-1 第三次复审规范建议 3：来源在正文用中文业务说明，机器值留在审计明细
    # 阶段 7A-1 第六次复审规范 2：无 resolvedScope 时按情景自身 physicalAggregateStatus 映射，
    # 空案例提示补充数据，只有真正需要二选一时才写「待选」。
    def _scope_text(r: dict[str, Any]) -> str:
        summary = r.get("metricSummary") or {}
        scope = summary.get("resolvedScope")
        if scope:
            return _label(LOGISTICS_SCOPE_LABELS, scope, "未确定")
        status = str(summary.get("physicalAggregateStatus") or "")
        if status == mp.STATUS_NO_VALID_DATA:
            return "无有效数据（请补充搬运或关系数据）"
        if status == mp.STATUS_AMBIGUOUS_PR_FT:
            return "待选（PR/FT 未确认互不重叠）"
        return "待选（尚未确定物流统计来源）"

    kpi_row("生效物流统计来源", "—", _scope_text, formatter=as_text)
    out.append("</table>")

    # 阶段 7A-1 第六次复审补验 1：部分结果（来源存在但数据不完整）的原始局部值移到带明确警示
    # 标签的诊断区，绝不在主表伪装成完整总距；行标题刻意用「指标族」而非主表指标全名，
    # 避免被当作主表数值误读。
    partial_rows: list[str] = []
    for r in rows:
        metrics = r.get("metrics") or {}
        for avail_key, family_zh, euclid_key, actual_key, eff_key in (
            ("tvdActualPr", "工艺路线", "tvdEuclidPr", "tvdActualPr", "aisleEffectivenessPrPct"),
            ("tvdActualFt", "起止趟次", "tvdEuclidFt", "tvdActualFt", "aisleEffectivenessFtPct"),
            ("tvdActualSu", "主观关系", "tvdEuclidSu", "tvdActualSu", "aisleEffectivenessSuPct"),
        ):
            entry = _availability_entry(r, avail_key)
            if not entry or not entry.get("sourcePresent") or entry.get("dataComplete"):
                continue
            partial_rows.append(
                f"<tr><td>{_e(str(r.get('scenarioName', r['scenarioId'])))}</td>"
                f"<td>{_e(family_zh)}</td>"
                f"<td class=\"num\">{_fmt_num(metrics.get(euclid_key), 4)}</td>"
                f"<td class=\"num\">{_fmt_num(metrics.get(actual_key), 4)}</td>"
                f"<td class=\"num\">{_fmt_num(metrics.get(eff_key), 4)}</td>"
                f"<td>{_e(str(entry.get('reason') or ''))}</td></tr>"
            )
    if partial_rows:
        out.append(
            "<h3>部分结果诊断（仅含可达 / 已折算流线，不可用于排名与经济结论）</h3>"
            "<table><tr><th>情景</th><th>指标族</th><th class=\"num\">直线总距（部分）</th>"
            "<th class=\"num\">实际总距（部分）</th><th class=\"num\">通道效率（部分，%）</th>"
            "<th>不可用原因</th></tr>" + "".join(partial_rows) + "</table>"
        )

    # 排名与回收期口径说明（规范 1 & 规格 3：根据待选 / 换算缺失 / 断路等实况动态描述，绝不误报可给出经济结论）
    has_conv_error_any = any(
        bool((r.get("metricSummary") or {}).get("hasPeriodConversionError")) for r in rows
    )
    # 阶段 7A-1 第五次复审规范 1：换算「冲突」与「缺参」是两种业务状态，正文必须分开表述
    has_conv_conflict_any = any(
        str(item.get("errorCode") or "") == mp.CODE_PERIOD_CONVERSION_CONFLICT
        for r in rows
        for item in ((r.get("metricSummary") or {}).get("periodConversionErrors") or [])
    )
    all_econ_ready = (
        comparability == "comparable"
        and not requires_user_choice
        and not has_conv_error_any
        and all(_availability(r, "annualOpex")[0] for r in rows)
    )
    if comparability != "comparable":
        comparability_text = _label(COMPARABILITY_LABELS, comparability, "—")
    elif requires_user_choice:
        comparability_text = "周期一致，但待选择物流统计口径，暂不输出排名与经济结论"
    elif has_conv_conflict_any:
        comparability_text = "周期与来源一致，但部分物料的周期换算设置相互冲突（经济结论暂不可用）"
    elif has_conv_error_any:
        comparability_text = "周期与来源一致，但部分物料缺少跨周期换算参数（经济结论暂不可用）"
    elif not all_econ_ready:
        comparability_text = "周期与来源一致，但部分方案指标不完整（经济结论受限）"
    else:
        comparability_text = "可比（可给出排名与经济结论）"

    ranking_rule = comparison.get("rankingRule")
    if ranking_rule:
        out.append(f"<p class=\"small\" style=\"margin:10px 0 0\">排名与回收期口径：{_e(ranking_rule)}</p>")
    active_metric_text = metric_labels.get(str(active_metric)) or (
        "无（无有效物流数据）" if no_valid_data else "无（不推荐）"
    )
    out.append(
        f"<p class=\"small\" style=\"margin:10px 0 0\">生效排名指标：{_e(active_metric_text)}"
        f"　可比性：{_e(comparability_text)}</p>"
    )
    if no_valid_data:
        # 规范 4：无有效数据时提示补数据，而不是引导去「选择物流统计口径」
        out.append(
            "<p class=\"small\"><strong>无有效物流数据：</strong>"
            "本次比较未取得任何有效搬运或关系数据，无法给出排名与经济结论。"
            "请先补充工艺路线（PR）/ 起止趟次（FT）搬运数据或主观关系数据后重算。</p>"
        )
    elif requires_user_choice:
        out.append(
            "<p class=\"small\"><strong>待选择物流统计口径：</strong>"
            "同时存在工艺路线（PR）与起止趟次（FT）且尚未确认互不重叠，"
            "分来源明细已保留；合并工时、台数与年运行成本不可用于经济结论。</p>"
        )
    if incomparable_reasons:
        out.append(
            "<p class=\"small\"><strong>不可比原因：</strong>"
            + "；".join(_e(str(item)) for item in incomparable_reasons)
            + "。相对基线差值、年度节约与回收期一律不可用。</p>"
        )
        # 阶段 7A-1 第五次复审规范 2：正文用方案名称 + 中文来源说明差异，
        # 机器口径值（scenarioId=pr_only 等）只保留在审计明细与结构化回执。
        scope_parts = [
            f"{_e(str(r.get('scenarioName', r['scenarioId'])))}："
            f"{_e(_label(LOGISTICS_SCOPE_LABELS, (r.get('metricSummary') or {}).get('resolvedScope'), '未确定'))}"
            for r in rows
        ]
        period_parts = []
        for r in rows:
            result = by_id.get(str(r["scenarioId"]))
            snapshot = (getattr(result, "receipt", None) or {}).get("configSnapshot") or {}
            period_key_of_row = str(snapshot.get("evaluationPeriod") or case_meta.get("evaluationPeriod") or "")
            period_parts.append(
                f"{_e(str(r.get('scenarioName', r['scenarioId'])))}："
                f"{_e(mp.PERIOD_META.get(period_key_of_row, {}).get('name', '未登记'))}"
            )
        out.append(
            "<p class=\"small\">各方案当前口径："
            + "；".join(scope_parts)
            + "。各方案评估周期："
            + "；".join(period_parts)
            + "。</p>"
        )
    recommended = comparison.get("recommendedScenarioIds") or []
    if recommended:
        names = [str(r.get("scenarioName", r["scenarioId"])) for r in rows if r["scenarioId"] in recommended]
        tie_note = "（并列最优）" if comparison.get("isTie") else ""
        out.append(
            f"<p class=\"small\"><strong>推荐方案{tie_note}：</strong>" + "、".join(_e(n) for n in names) + "</p>"
        )
    else:
        out.append("<p class=\"small\"><strong>推荐方案：</strong>无（当前无可推荐方案）。</p>")
    for row in rows:
        summary = row.get("metricSummary") or {}
        for note in summary.get("notes") or []:
            out.append(f"<p class=\"small\">{_e(str(row['scenarioName']))}：{_e(str(note))}</p>")
        for item in summary.get("periodConversionErrors") or []:
            missing_zh = mp.format_missing_period_keys_zh(item.get("missingKeys") or [])
            raw_msg = str(item.get("message") or "存在跨周期物料缺少换算参数")
            # 规范 1：默认业务正文不得直出 daysPerWeek 等英文键名
            for raw_key, zh_label in mp.PERIOD_CONVERSION_KEY_LABELS.items():
                raw_msg = raw_msg.replace(raw_key, zh_label)
            if str(item.get("errorCode") or "") == mp.CODE_PERIOD_CONVERSION_CONFLICT:
                # 阶段 7A-1 第五次复审规范 1：换算冲突不得报成「缺少参数」，也不得引导继续补填
                out.append(
                    f"<p class=\"small\"><strong>{_e(str(row['scenarioName']))} 周期换算设置冲突：</strong>"
                    f"{_e(raw_msg)}"
                    "受影响流线已跳过，相关搬运工时与年化成本暂不可用。"
                    "请先统一上述设置（使各路径折算倍率一致）后重算。</p>"
                )
                continue
            out.append(
                f"<p class=\"small\"><strong>{_e(str(row['scenarioName']))} 周期换算缺失：</strong>"
                f"{_e(raw_msg)}"
                + (f"（缺少参数：{_e(missing_zh)}）" if missing_zh else "")
                + "；受影响流线已跳过，相关搬运工时与年化成本暂不可用。请在「案例设置 → 周期换算参数」中补填后重算。</p>"
            )
    ineligible = [r for r in rows if not r.get("isEligibleForRanking")]
    if ineligible:
        parts = []
        detail_parts = []
        for r in ineligible:
            # 阶段 7A-1 第六次复审规范 1 + 规格 3：引用各方案行**真实** ineligibleReasons，
            # 不再使用「存在不可达断路流线时一律置空」的笼统文案。
            reasons = [
                str(item).rstrip("。")
                for item in (r.get("ineligibleReasons") or [])
                if str(item).strip()
            ]
            if not reasons:
                if r["kpiCounts"]["hardGateViolations"]:
                    reasons.append(f"硬约束阻断 {r['kpiCounts']['hardGateViolations']} 条")
                if r["kpiCounts"]["unreachableFlows"]:
                    reasons.append(f"不可达断路流线 {r['kpiCounts']['unreachableFlows']} 条")
            parts.append(
                f"{_e(r['scenarioName'])}（{'、'.join(reasons)}）" if reasons else _e(r["scenarioName"])
            )
            # 分列哪类流线异常、哪些指标仍可用（无关来源的断路不连坐有效单源排名）
            summary = r.get("metricSummary") or {}
            by_category = summary.get("unreachableByCategory") or {}
            abnormal = [
                f"{_label(CATEGORY_LABELS, str(key), str(key))} {len(value)} 条"
                for key, value in sorted(by_category.items())
                if value
            ]
            still_ok = [
                zh
                for key, zh in (
                    ("tvdActualPr", "工艺路线实际总距"),
                    ("tvdActualFt", "起止趟次实际总距"),
                    ("tvdActualSu", "主观关系实际总距"),
                )
                if _availability(r, key)[0]
            ]
            if abnormal or still_ok:
                detail_parts.append(
                    f"{_e(r['scenarioName'])}："
                    + (f"异常流线类别 {'、'.join(abnormal)}" if abnormal else "无断路流线")
                    + "；"
                    + (f"仍可用指标 {'、'.join(still_ok)}" if still_ok else "无仍可用的分来源指标")
                )
        out.append(
            "<p class=\"small\">不参与排名的情景："
            + "；".join(parts)
            + "。排名资格按当前生效排名指标所依赖的流线判定；某类流线断路只影响依赖它的指标与对应经济性，"
            "不连坐无关来源的排名。</p>"
        )
        if detail_parts:
            out.append(
                "<p class=\"small\">不参与排名情景的分来源实况："
                + "；".join(detail_parts)
                + "。</p>"
            )

    # 相对基线变化行
    deltas = [r for r in rows if r["deltaVsBaseline"]]
    if deltas:
        out.append("<p class=\"small\" style=\"margin:10px 0 0\">相对基线变化：" + "；".join(
            f"{_e(r['scenarioName'])}：工艺路线实际总距 {_delta_span(r['deltaVsBaseline']['tvdActualPrPct'])}，"
            f"年化运行成本 {_delta_span(r['deltaVsBaseline']['annualOpexDeltaPct'])}"
            for r in deltas
        ) + "。</p>")
    capex = comparison.get("capexAssumption") or {}
    if capex.get("value") is not None:
        out.append(
            f"<p class=\"small\">搬迁投资与高峰系数取自 <code>assumptions.json</code>（未批准假设），"
            f"其中搬迁改造估算投资为 {_fmt_num(capex.get('value'))} 元，仅用于回收期静态测算。</p>"
        )

    # 阶段 7A-1 第三次复审规范建议 3：周期 / 来源 / 可比状态的**机器值**统一收纳到审计明细，
    # 正文只出现中文业务说明（结构化输出 comparison.json 仍保留全部机器值）。
    out.append(
        "<details><summary class=\"small\">审计明细：口径机器值（周期 / 来源 / 可比状态 / 策略版本）</summary>"
        "<table><tr><th>字段</th><th>机器值</th></tr>"
    )
    for key, value in (
        ("evaluationPeriod", case_meta.get("evaluationPeriod")),
        ("activeMetricKey", active_metric),
        ("comparabilityStatus", comparability),
        ("policyVersion", comparison.get("policyVersion") or mp.POLICY_VERSION),
        (
            "rankingRequest",
            json.dumps(comparison.get("rankingRequest"), ensure_ascii=False)
            if comparison.get("rankingRequest") is not None
            else None,
        ),
    ):
        out.append(
            f"<tr><td><code>{_e(key)}</code></td>"
            f"<td><code>{_e(value if value is not None else 'null')}</code></td></tr>"
        )
    for r in rows:
        scope = (r.get("metricSummary") or {}).get("resolvedScope")
        out.append(
            f"<tr><td><code>resolvedScope:{_e(r['scenarioId'])}</code></td>"
            f"<td><code>{_e(scope if scope is not None else 'null')}</code></td></tr>"
        )
        # 阶段 7A-1 第五次复审规范 3：资格机器字段只出现在审计明细
        out.append(
            f"<tr><td><code>isEligibleForRanking:{_e(r['scenarioId'])}</code></td>"
            f"<td><code>{_e('true' if r.get('isEligibleForRanking') else 'false')}</code></td></tr>"
        )
        missing_keys = sorted(
            {
                str(key)
                for item in ((r.get("metricSummary") or {}).get("periodConversionErrors") or [])
                for key in (item.get("missingKeys") or [])
            }
        )
        if missing_keys:
            out.append(
                f"<tr><td><code>missingConversionKeys:{_e(r['scenarioId'])}</code></td>"
                f"<td><code>{_e(','.join(missing_keys))}</code></td></tr>"
            )
        # 阶段 7A-1 第五次复审规范 1：换算冲突的机器值（errorCode / 周期枚举）留在审计明细
        conflict_items = [
            item
            for item in ((r.get("metricSummary") or {}).get("periodConversionErrors") or [])
            if str(item.get("errorCode") or "") == mp.CODE_PERIOD_CONVERSION_CONFLICT
        ]
        if conflict_items:
            machine = [
                {
                    "errorCode": item.get("errorCode"),
                    "fromPeriod": item.get("fromPeriod"),
                    "toPeriod": item.get("toPeriod"),
                    "flowCode": item.get("flowCode"),
                    # 阶段 7A-1 第六次复审规范 4：逐条透出冲突候选路径 / 参数名与参数值 / 折算倍率
                    "candidates": item.get("candidates") or [],
                }
                for item in conflict_items
            ]
            out.append(
                f"<tr><td><code>periodConversionConflict:{_e(r['scenarioId'])}</code></td>"
                f"<td><code>{_e(json.dumps(machine, ensure_ascii=False))}</code></td></tr>"
            )
    out.append("</table></details>")
    out.append("</div>")

    # ---------------- 分情景明细 ----------------
    out.append("<h2>二、分情景流线明细与门控检出</h2>")
    for row in rows:
        sid = row["scenarioId"]
        res = by_id[sid]
        meta = case.scenario(sid).meta
        layout = case.scenario(sid).layout
        flow_by_id = {f.flow_id: f for f in res.flows}

        # 正文只出现中文业务名称：节点编号、流线编号、周期参数键名与英文枚举统一替换
        replacements: dict[str, str] = _node_replacements(layout)
        replacements.update(TRANSPORT_MODE_LABELS)
        replacements.update(mp.PERIOD_CONVERSION_KEY_LABELS)
        replacements.update({k: v["name"] for k, v in mp.PERIOD_META.items()})
        replacements.update({f.flow_code: f.display_name for f in res.flows})
        replacements["UNREACHABLE"] = "不可达"

        out.append(
            f"<h3>{_e(row['scenarioName'])} "
            f"<span class=\"badge {_scenario_badge_cls(meta.get('scenarioType'))}\">"
            f"{_e(_label(SCENARIO_TYPE_LABELS, meta.get('scenarioType')))}</span> "
            f"<span class=\"small\">{_e(_business_text(str(meta.get('description', '')).strip(), replacements))}</span></h3>"
        )

        # 流线主表
        out.append(
            "<div class=\"card\"><table><tr><th>流线</th><th>起点 → 终点</th><th>类别</th><th>搬运设备</th>"
            "<th class=\"num\">强度（/周期）</th><th class=\"num\">直线距（m）</th><th class=\"num\">实际距（m）</th>"
            "<th class=\"num\">单程耗时（s）</th><th>状态</th></tr>"
        )
        for f in res.flows:
            if f.reachable:
                status = '<span class="badge b-ok">可达</span>'
            else:
                status = (
                    f'<span class="badge b-bad">不可达 · '
                    f'{_e(_label(REASON_LABELS, f.reason_code, "通道不可通行"))}</span>'
                )
            out.append(
                f"<tr><td>{_e(f.display_name)}</td>"
                f"<td>{_e(f.from_role_name)} → {_e(f.to_role_name)}</td>"
                f"<td>{_e(_label(CATEGORY_LABELS, f.flow_category))}</td>"
                f"<td>{_e(f.equipment_name or '主观关系（按手推车包络）')}</td>"
                f"<td class=\"num\">{_fmt_num(f.intensity, 4)}</td>"
                f"<td class=\"num\">{_fmt_num(f.euclid_distance_m, 4)}</td>"
                f"<td class=\"num\">{_fmt_num(f.actual_distance_m, 4)}</td>"
                f"<td class=\"num\">{_fmt_num(f.trip_time_sec, 2)}</td>"
                f"<td>{status}</td></tr>"
            )
        out.append("</table>")

        # 工位搬运强度汇总（热力图口径）
        heatmap = row.get("heatmapSummary") or []
        if heatmap:
            out.append(
                "<h3>工位搬运强度汇总（热力图口径）</h3><table><tr><th>工位</th>"
                "<th class=\"num\">出站强度</th><th class=\"num\">入站强度</th><th class=\"num\">合计强度</th>"
                "<th class=\"num\">工艺路线</th><th class=\"num\">起止频次</th><th class=\"num\">主观关系</th>"
                "<th class=\"num\">相对基线变化</th></tr>"
            )
            for s in heatmap:
                by_cat = s.get("byCategory", {})
                delta_value = s.get("deltaTotalIntensity")
                # 阶段 7A-1 第六次复审规格 2：不可比时显示「不可比」，绝不跨口径相减；
                # 同源可比时仍显示真实 0.0000。
                delta_text = "不可比" if delta_value is None else _fmt_num(delta_value, 4)
                out.append(
                    f"<tr><td>{_e(s['roleName'])}</td>"
                    f"<td class=\"num\">{_fmt_num(s.get('outboundIntensity'), 4)}</td>"
                    f"<td class=\"num\">{_fmt_num(s.get('inboundIntensity'), 4)}</td>"
                    f"<td class=\"num\">{_fmt_num(s.get('totalIntensity'), 4)}</td>"
                    f"<td class=\"num\">{_fmt_num(by_cat.get('PR'), 4)}</td>"
                    f"<td class=\"num\">{_fmt_num(by_cat.get('FT'), 4)}</td>"
                    f"<td class=\"num\">{_fmt_num(by_cat.get('SU'), 4)}</td>"
                    f"<td class=\"num\">{delta_text}</td></tr>"
                )
            out.append("</table>")
            # 阶段 7A-1 第六次复审规格 4：脚注如实说明物理搬运强度不含主观关系；
            # 仅历史复现轨（isLegacyReplay）才标注混加口径。
            if bool((row.get("metricSummary") or {}).get("isLegacyReplay")):
                out.append(
                    "<p class=\"small\">强度口径：历史兼容复现轨（PR+FT+SU 混加），"
                    "合计强度含主观关系权重，仅用于回归复现，不得作为当前有效结论。</p>"
                )
            else:
                out.append(
                    "<p class=\"small\">物理搬运强度（出站 / 入站 / 合计）仅汇总当前生效物理来源车次，"
                    "不含主观关系评分；主观关系（SU）已单独列示。</p>"
                )

        # 不可达清单（正文中文）
        if res.receipt["unreachableFlows"]:
            out.append(
                "<h3>不可达断路流线（拒绝静默穿墙回退）</h3><table><tr><th>流线</th><th>断路原因</th>"
                "<th>什么时候触发</th><th>系统会做什么</th><th>现场怎么处理</th></tr>"
            )
            for u in res.receipt["unreachableFlows"]:
                be = u["businessExplanation"]
                fe = flow_by_id.get(str(u["flowRef"]["id"]))
                flow_name = fe.display_name if fe is not None else "未命名流线"
                out.append(
                    f"<tr><td>{_e(flow_name)}</td>"
                    f"<td>{_e(_label(REASON_LABELS, u.get('reasonCode')))}</td>"
                    f"<td>{_e(_business_text(be['trigger'], replacements))}</td>"
                    f"<td>{_e(_business_text(be['systemAction'], replacements))}</td>"
                    f"<td>{_e(_business_text(be['shopfloorHandling'], replacements))}</td></tr>"
                )
            out.append("</table>")

        # 违约清单（正文中文）
        if res.receipt["violations"]:
            out.append(
                "<h3>硬约束阻断与预警清单</h3><table><tr><th>检出类型</th><th>严重级别</th><th>涉及工位</th>"
                "<th class=\"num\">实测值</th><th class=\"num\">要求值</th>"
                "<th>什么时候触发</th><th>系统会做什么</th><th>现场怎么处理</th></tr>"
            )
            for v in res.receipt["violations"]:
                be = v["businessExplanation"]
                roles = "、".join(
                    _e(role_names.get(str(r["id"]), "未命名工位")) for r in v.get("affectedRoles", [])
                ) or "—"
                sev_cls = "b-bad" if v["severity"] == "hard_gate" else "b-warn"
                sev = f'<span class="badge {sev_cls}">{_e(_label(SEVERITY_LABELS, v["severity"]))}</span>'
                out.append(
                    f"<tr><td>{_e(_label(VIOLATION_TYPE_LABELS, v.get('violationType')))}</td>"
                    f"<td>{sev}</td><td>{roles}</td>"
                    f"<td class=\"num\">{_fmt_num(v['measuredValueM'], 4)}</td>"
                    f"<td class=\"num\">{_fmt_num(v['requiredValueM'], 4)}</td>"
                    f"<td>{_e(_business_text(be['trigger'], replacements))}</td>"
                    f"<td>{_e(_business_text(be['systemAction'], replacements))}</td>"
                    f"<td>{_e(_business_text(be['shopfloorHandling'], replacements))}</td></tr>"
                )
            out.append("</table>")
        elif res.receipt["unreachableFlows"]:
            out.append("<p class=\"small\">本情景未检出净距违约或几何冲突。</p>")
        else:
            out.append("<p class=\"small\">本情景未检出硬约束阻断、预警或不可达流线。</p>")

        if res.warnings:
            out.append(
                "<p class=\"small\">计算告警："
                + "；".join(_e(_business_text(w, replacements)) for w in res.warnings)
                + "</p>"
            )

        # ---------------- 工程视角折叠块：内部标识、路径序列、通道负荷、哈希 ----------------
        out.append(
            "<details><summary class=\"small\">工程视角：内部标识、路径序列、通道段负荷与分视图 SHA-256 回执</summary>"
        )
        out.append("<p class=\"small\">情景与回执标识</p><table>")
        for key, value in (
            ("scenarioId", sid),
            ("scenarioType", meta.get("scenarioType")),
            ("authorityStatus", meta.get("authorityStatus")),
            ("temporalGroup", meta.get("temporalGroup")),
            ("description", str(meta.get("description", "")).strip() or None),
            ("receiptId", res.receipt["receiptId"]),
            ("computedAt", res.receipt["computedAt"]),
            ("engineVersion", res.receipt["engineVersion"]),
        ):
            out.append(
                f"<tr><td><code>{_e(key)}</code></td>"
                f"<td><code>{_e(value if value is not None else 'null')}</code></td></tr>"
            )
        out.append("</table>")

        out.append(
            "<p class=\"small\">流线工程明细（内部编号与路径序列）</p><table>"
            "<tr><th>flowId</th><th>flowType</th><th>transportMode</th><th>节点序列</th><th>边序列</th>"
            "<th>reasonCode</th><th class=\"num\">起点接入距（m）</th><th class=\"num\">终点接入距（m）</th></tr>"
        )
        for f in res.flows:
            node_seq = " → ".join(_e(n) for n in f.node_path) if f.node_path else "—"
            edge_seq = " → ".join(_e(e) for e in f.edge_path) if f.edge_path else "—"
            out.append(
                f"<tr><td><code>{_e(f.flow_id)}</code></td><td><code>{_e(f.flow_type)}</code></td>"
                f"<td><code>{_e(f.transport_mode)}</code></td><td>{node_seq}</td><td>{edge_seq}</td>"
                f"<td><code>{_e(f.reason_code or '—')}</code></td>"
                f"<td class=\"num\">{_fmt_num(f.access_start_m, 4)}</td>"
                f"<td class=\"num\">{_fmt_num(f.access_end_m, 4)}</td></tr>"
            )
        out.append("</table>")

        if res.receipt["unreachableFlows"]:
            out.append("<p class=\"small\">不可达工程明细</p><table><tr><th>flowId</th><th>reasonCode</th></tr>")
            for u in res.receipt["unreachableFlows"]:
                out.append(
                    f"<tr><td><code>{_e(u['flowRef']['id'])}</code></td>"
                    f"<td><code>{_e(u['reasonCode'])}</code></td></tr>"
                )
            out.append("</table>")

        if res.receipt["violations"]:
            out.append(
                "<p class=\"small\">违约工程明细</p><table>"
                "<tr><th>violationType</th><th>severity</th><th>ruleId</th><th>roleId</th></tr>"
            )
            for v in res.receipt["violations"]:
                rule_id = (v.get("ruleRef") or {}).get("id", "—")
                role_ids = "、".join(_e(r["id"]) for r in v.get("affectedRoles", [])) or "—"
                out.append(
                    f"<tr><td><code>{_e(v['violationType'])}</code></td>"
                    f"<td><code>{_e(v['severity'])}</code></td>"
                    f"<td><code>{_e(rule_id)}</code></td><td><code>{role_ids}</code></td></tr>"
                )
            out.append("</table>")

        edge_loads = row.get("edgeLoads") or []
        if edge_loads:
            out.append(
                "<p class=\"small\">通道段流量负荷（仅统计可达流线）</p><table>"
                "<tr><th>edgeId</th><th class=\"num\">净宽（m）</th><th class=\"num\">总车次（/周期）</th>"
                "<th>分搬运方式车次</th><th>涉及 flowId</th></tr>"
            )
            for e in edge_loads:
                modes = (
                    "；".join(
                        f"{_e(k)}={_fmt_num(v, 4)}"
                        for k, v in (e.get("tripsByTransportMode") or {}).items()
                    )
                    or "—"
                )
                fids = "、".join(_e(x) for x in e.get("flowIds", [])) or "—"
                out.append(
                    f"<tr><td><code>{_e(e['edgeId'])}</code></td>"
                    f"<td class=\"num\">{_fmt_num(e.get('widthM'), 3)}</td>"
                    f"<td class=\"num\">{_fmt_num(e.get('totalTrips'), 4)}</td>"
                    f"<td>{modes}</td><td>{fids}</td></tr>"
                )
            out.append("</table>")

        out.append("<p class=\"small\">分视图 SHA-256 回执</p><table>")
        for k, v in res.receipt["inputHashes"].items():
            out.append(f"<tr><td><code>{_e(k)}</code></td><td><code>{_e(v if v is not None else 'null')}</code></td></tr>")
        out.append("</table></details>")
        out.append("</div>")

    # ---------------- 治理签认附录（仅已签认放行的情景） ----------------
    if governance_reviews is not None:
        cleared = [
            (row, governance_reviews.get(str(row["scenarioId"])))
            for row in rows
            if _governance_state(governance_reviews.get(str(row["scenarioId"]))) == "cleared"
        ]
        if cleared:
            out.append("<h2>治理质询与人工签认附录</h2>")
            for row, review in cleared:
                out.append(
                    _governance_appendix_html(str(row.get("scenarioName", row["scenarioId"])), review)
                )

    out.append(
        "<footer>本报告由 Layout 确定性引擎自动生成；距离、工时、台数、成本与违约判定全部来自引擎计算回执，"
        "未使用任何大模型估算。修改 <code>heatmap_viz.json</code> 或 <code>blender_3d.json</code> 不会改变本报告的距离与工时结果。</footer>"
    )
    out.append("</div></body></html>")
    return "".join(out)
