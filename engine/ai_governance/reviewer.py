"""审查编排、绑定摘要与人工签认状态机（阶段 3A）。

- :func:`run_review`：编排 4 个隔离模块（各自只接收只读快照），计算绑定摘要，判定门控状态；
- :func:`acknowledge`：记录单条必答条目的处置动作、回应说明与签认人；
- :func:`gate_status` / :func:`is_stale` / :func:`present`：门控状态机与哈希绑定失效判定。

门控只质询不否决：全部 ``isMandatory=True`` 条目签认后自动转 ``cleared``；查询时若三项
绑定摘要任一与当前情景不一致，则动态判为 ``stale``（``isStale=True``），禁止沿用旧签认。
"""

from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any, Mapping

from engine.ai_governance import adversarial, compliance, diagnosis, knowledge, llm_adapter, numeric_guard
from engine.ai_governance.snapshot import BOUND_HASH_KEYS, GovernanceSnapshot, build_snapshot
from engine.parsers.case_loader import CasePackage, ScenarioPackage
from engine.solvers.evaluator import ENGINE_VERSION, EvaluationResult, compare, evaluate_scenario

MODULE_ORDER: tuple[str, ...] = ("knowledge", "diagnosis", "compliance", "adversarial")

VALID_ACTIONS: tuple[str, ...] = ("plan_fix", "waive_with_evidence", "accepted_risk")
ACTION_LABELS: dict[str, str] = {
    "plan_fix": "计划整改",
    "waive_with_evidence": "凭依据豁免",
    "accepted_risk": "知悉接受风险",
}

GATE_PENDING = "pending"
GATE_CLEARED = "cleared"
GATE_STALE = "stale"


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _build_comparison(
    case: CasePackage,
    scenario: ScenarioPackage,
    result: EvaluationResult,
    *,
    subjective_mode: str | None,
    computed_at: str | None,
    engine_version: str,
) -> dict[str, Any] | None:
    """以基线情景为对照生成对比结论；被审情景本身是基线时不构成对比结论。"""
    baseline_id = next(
        (
            scenario_id
            for scenario_id, item in case.scenarios.items()
            if str(item.meta.get("scenarioType")) == "baseline"
        ),
        None,
    )
    if baseline_id is None or baseline_id == scenario.scenario_id:
        return None
    baseline_result = evaluate_scenario(
        case,
        case.scenario(baseline_id),
        engine_version=engine_version,
        subjective_mode=subjective_mode,
        computed_at=computed_at,
    )
    return compare([baseline_result, result], case)


def _deterministic_texts(module_result: Mapping[str, Any]) -> list[str]:
    return [
        str(finding["businessExplanation"]["trigger"])
        for finding in module_result.get("findings", ())
        if finding.get("businessExplanation")
    ]


def _default_review_id(receipt_id: str, bound_hashes: Mapping[str, Any], created_at: str) -> str:
    digest = hashlib.sha256(
        f"{receipt_id}|{bound_hashes.get('anchorSha256')}|{bound_hashes.get('assumptionsSha256')}|"
        f"{bound_hashes.get('layout2dViewSha256')}".encode("utf-8")
    ).hexdigest()[:6]
    date_part = created_at[:10].replace("-", "") or "00000000"
    return f"rev-{date_part}-{digest}"


def run_review(
    case: CasePackage,
    scenario: ScenarioPackage,
    *,
    mode: str = llm_adapter.MODE_DETERMINISTIC_ONLY,
    result: EvaluationResult | None = None,
    comparison: Mapping[str, Any] | None = None,
    subjective_mode: str | None = None,
    computed_at: str | None = None,
    engine_version: str = ENGINE_VERSION,
    payback_threshold_years: float = adversarial.DEFAULT_PAYBACK_THRESHOLD_YEARS,
    review_id: str | None = None,
    created_at: str | None = None,
) -> dict[str, Any]:
    """执行四模块分权治理审查并返回可入库的审查回执。"""
    if mode not in llm_adapter.REVIEW_MODES:
        raise ValueError(f"不支持的审查模式：{mode}")

    evaluation = result or evaluate_scenario(
        case,
        scenario,
        engine_version=engine_version,
        subjective_mode=subjective_mode,
        computed_at=computed_at,
    )
    comparison_payload = (
        dict(comparison)
        if comparison is not None
        else _build_comparison(
            case,
            scenario,
            evaluation,
            subjective_mode=subjective_mode,
            computed_at=computed_at,
            engine_version=engine_version,
        )
    )
    snapshot: GovernanceSnapshot = build_snapshot(
        case,
        scenario,
        result=evaluation,
        comparison=comparison_payload,
        subjective_mode=subjective_mode,
        computed_at=computed_at,
        engine_version=engine_version,
    )

    modules: dict[str, Any] = {
        "knowledge": knowledge.run(snapshot),
        "diagnosis": diagnosis.run(snapshot),
        "compliance": compliance.run(snapshot),
        "adversarial": adversarial.run(snapshot, payback_threshold_years=payback_threshold_years),
    }

    llm_info: dict[str, Any] = {
        "mode": mode,
        "used": False,
        "fallbackReason": None,
        "modules": {},
    }
    if mode == llm_adapter.MODE_LLM_ASSISTED:
        deterministic_texts = [text for name in MODULE_ORDER for text in _deterministic_texts(modules[name])]
        whitelist = numeric_guard.build_whitelist(
            snapshot.receipt,
            snapshot.comparison,
            snapshot.edge_loads,
            snapshot.crossing_conflicts,
            snapshot.flows,
            snapshot.equipment_profiles,
            snapshot.case_meta,
            snapshot.assumptions,
            extra_texts=deterministic_texts,
        )
        for name in MODULE_ORDER:
            text = "\n".join(_deterministic_texts(modules[name]))
            if not text.strip():
                continue
            outcome = llm_adapter.enhance(
                module=name, deterministic_text=text, whitelist=whitelist, mode=mode
            )
            if outcome.used and outcome.text:
                modules[name]["llmSupplement"] = outcome.text
                llm_info["used"] = True
            llm_info["modules"][name] = {
                "used": outcome.used,
                "fallbackReason": outcome.fallback_reason,
            }
            if outcome.fallback_reason and llm_info["fallbackReason"] is None:
                llm_info["fallbackReason"] = outcome.fallback_reason

    bound_hashes = snapshot.bound_hashes()
    created = created_at or _now_iso()
    hard_gate_count = sum(1 for item in snapshot.violations if str(item.get("severity")) == "hard_gate")
    payload: dict[str, Any] = {
        "reviewId": review_id or _default_review_id(snapshot.receipt_id, bound_hashes, created),
        "caseId": snapshot.case_id,
        "scenarioId": snapshot.scenario_id,
        "scenarioName": snapshot.scenario_name,
        "receiptId": snapshot.receipt_id,
        "createdAt": created,
        "updatedAt": created,
        "reviewMode": mode,
        "gateStatus": gate_status({"modules": modules, "acknowledgments": {}}),
        "isStale": False,
        "boundHashes": bound_hashes,
        "modules": modules,
        "mandatoryFindingIds": mandatory_finding_ids({"modules": modules}),
        "acknowledgments": {},
        "llm": llm_info,
        "summary": {
            "tvdActualPr": float(snapshot.metrics["tvdActualPr"]),
            "annualOpex": float(snapshot.metrics["annualOpex"]),
            "hardGateViolations": hard_gate_count,
            "warningViolations": len(snapshot.violations) - hard_gate_count,
            "unreachableFlows": len(snapshot.unreachable_flows),
            "crossingConflicts": int(snapshot.crossing_summary.get("totalConflicts", 0)),
        },
    }
    return payload


# ---------------------------------------------------------------------------
# 签认与门控状态机
# ---------------------------------------------------------------------------


def all_findings(review: Mapping[str, Any]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for name in MODULE_ORDER:
        module_result = review.get("modules", {}).get(name, {})
        findings.extend(module_result.get("findings", []))
    return findings


def mandatory_finding_ids(review: Mapping[str, Any]) -> list[str]:
    return [str(f["findingId"]) for f in all_findings(review) if f.get("isMandatory")]


def _find_finding(review: Mapping[str, Any], finding_id: str) -> dict[str, Any]:
    for finding in all_findings(review):
        if str(finding.get("findingId")) == finding_id:
            return finding
    raise KeyError(f"审查 {review.get('reviewId')} 中不存在条目 {finding_id}。")


def acknowledge(
    review: dict[str, Any],
    *,
    finding_id: str,
    action: str,
    rationale: str,
    signer_name: str,
    acknowledged_at: str | None = None,
) -> dict[str, Any]:
    """记录单条质询的人工签认；全部必答条目签认后门控自动转 ``cleared``。"""
    if action not in VALID_ACTIONS:
        raise ValueError(f"不支持的处置动作：{action}（可选：{', '.join(VALID_ACTIONS)}）")
    if not rationale or not rationale.strip():
        raise ValueError("回应说明不能为空。")
    if not signer_name or not signer_name.strip():
        raise ValueError("签认人姓名不能为空。")

    finding = _find_finding(review, finding_id)
    timestamp = acknowledged_at or _now_iso()
    acknowledgment = {
        "findingId": finding_id,
        "action": action,
        "actionLabel": ACTION_LABELS[action],
        "rationale": rationale.strip(),
        "signerName": signer_name.strip(),
        "acknowledgedAt": timestamp,
    }
    finding["acknowledgment"] = acknowledgment
    review.setdefault("acknowledgments", {})[finding_id] = acknowledgment
    review["updatedAt"] = timestamp
    review["gateStatus"] = gate_status(review)
    return review


def gate_status(review: Mapping[str, Any]) -> str:
    """按必答条目签认情况判定门控状态（不含 ``stale``，过期由查询时动态判定）。"""
    pending = [
        finding_id
        for finding_id in mandatory_finding_ids(review)
        if not review.get("acknowledgments", {}).get(finding_id)
    ]
    return GATE_PENDING if pending else GATE_CLEARED


def is_stale(review: Mapping[str, Any], current_hashes: Mapping[str, Any]) -> bool:
    """三项绑定摘要任一与当前情景不一致即判定历史签认过期。"""
    bound = review.get("boundHashes", {}) or {}
    return any(bound.get(key) != current_hashes.get(key) for key in BOUND_HASH_KEYS)


def present(review: Mapping[str, Any], current_hashes: Mapping[str, Any]) -> dict[str, Any]:
    """返回附带动态 ``isStale`` 与展示态 ``gateStatus`` 的审查副本。"""
    payload = dict(review)
    stale = is_stale(review, current_hashes)
    payload["isStale"] = stale
    payload["gateStatus"] = GATE_STALE if stale else gate_status(review)
    return payload


def review_summary(review: Mapping[str, Any], current_hashes: Mapping[str, Any]) -> dict[str, Any]:
    """列表展示用的审查摘要（含动态过期标注）。"""
    state = present(review, current_hashes)
    mandatory = mandatory_finding_ids(review)
    acknowledged = [fid for fid in mandatory if review.get("acknowledgments", {}).get(fid)]
    return {
        "reviewId": state["reviewId"],
        "caseId": state["caseId"],
        "scenarioId": state["scenarioId"],
        "receiptId": state["receiptId"],
        "createdAt": state["createdAt"],
        "updatedAt": state["updatedAt"],
        "reviewMode": state["reviewMode"],
        "gateStatus": state["gateStatus"],
        "isStale": state["isStale"],
        "boundHashes": state["boundHashes"],
        "mandatoryCount": len(mandatory),
        "acknowledgedCount": len(acknowledged),
        "pendingFindingIds": [fid for fid in mandatory if fid not in set(acknowledged)],
        "moduleFindingCounts": {
            name: len(state["modules"].get(name, {}).get("findings", [])) for name in MODULE_ORDER
        },
        "llm": state.get("llm", {}),
    }
