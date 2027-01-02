"""离线分权治理接口（阶段 3A，接口 #24–#26）。

治理只质询不否决：四模块（参考卡 / 诊断 / 合规 / 对抗质询）确定性产出质询项，
人工逐条签认后门控自动转 ``cleared``；布局变更后三项绑定摘要失配，历史签认动态
标注 ``stale`` 且拒绝继续签认。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from fastapi import APIRouter, Depends

from engine.ai_governance import (
    BOUND_HASH_KEYS,
    acknowledge,
    can_acknowledge,
    present,
    review_summary,
    run_review,
)
from engine.contracts import compute_input_hashes
from engine.solvers.evaluator import resolve_effective_config
from engine.solvers.metric_policy import MetricPolicyError
from engine.storage.sqlite_store import LayoutStore
from web.api.deps import (
    ApiError,
    ScenarioRef,
    Settings,
    get_settings,
    get_store,
    now_iso,
    resolve_case,
    resolve_scenario,
    subjective_mode_or_400,
    validate_identifier,
)
from web.api.schemas import AcknowledgeRequest, GovernanceReviewRequest

router = APIRouter(prefix="/api/cases", tags=["governance"])
reviews_router = APIRouter(prefix="/api/governance/reviews", tags=["governance"])


def _current_hashes(ref: ScenarioRef, review: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """当前绑定摘要（含阶段 7A-1 生效配置摘要）。

    给出 ``review`` 时按其记录的调用级覆盖（``configSnapshot.callOverrides``）复算，
    使「同一配置 + 当前输入」与历史记录逐位可比；历史记录无该字段时按当前默认口径
    解析。当前输入无法解析出生效来源时（``MetricPolicyError``）不抛错，返回缺省生效
    配置摘要，由核验判定给出「未核验」原因，避免整体拦截历史案例的展示。
    """
    overrides: Mapping[str, Any] = {}
    if review is not None:
        snapshot = review.get("configSnapshot") or {}
        overrides = snapshot.get("callOverrides") or {}

    config_sha256: str | None = None
    try:
        config = resolve_effective_config(
            ref.package,
            ref.scenario,
            subjective_mode=overrides.get("subjectiveMode"),
            flow_scope=overrides.get("flowScope"),
        )
        config_sha256 = config["effectiveConfigSha256"]
    except MetricPolicyError:
        config_sha256 = None

    return compute_input_hashes(
        ref.package.case_dir,
        ref.scenario.scenario_dir,
        effective_config_sha256=config_sha256,
    )


@router.post("/{case_id}/scenarios/{scenario_id}/governance/review", status_code=201)
def create_governance_review(
    case_id: str,
    scenario_id: str,
    body: GovernanceReviewRequest,
    settings: Settings = Depends(get_settings),
    store: LayoutStore = Depends(get_store),
) -> dict[str, Any]:
    """发起四模块分权治理审查并入库（只读计算，不修改情景与主锚点）。"""
    locator = resolve_case(settings, case_id)
    ref = resolve_scenario(locator, scenario_id)
    mode = subjective_mode_or_400(body.subjectiveMode)

    try:
        review = run_review(
            ref.package,
            ref.scenario,
            mode=body.mode,
            subjective_mode=mode,
            created_at=now_iso(),
            flow_scope=body.flowScope,
        )
    except ValueError as exc:
        raise ApiError(400, "INVALID_PARAMETER", str(exc)) from exc

    store.save_governance_review(review)
    return present(review, _current_hashes(ref, review))


@router.get("/{case_id}/scenarios/{scenario_id}/governance/reviews")
def list_governance_reviews(
    case_id: str,
    scenario_id: str,
    settings: Settings = Depends(get_settings),
    store: LayoutStore = Depends(get_store),
) -> dict[str, Any]:
    """按时间倒序返回审查摘要，并对比当前哈希实时标注 ``isStale``。"""
    locator = resolve_case(settings, case_id)
    ref = resolve_scenario(locator, scenario_id)
    default_current = _current_hashes(ref)

    rows = store.list_governance_reviews(case_id, scenario_id)
    return {
        "caseId": case_id,
        "scenarioId": scenario_id,
        "currentHashes": {key: default_current.get(key) for key in BOUND_HASH_KEYS},
        "reviews": [
            review_summary(row["payload"], _current_hashes(ref, row["payload"])) for row in rows
        ],
    }


@reviews_router.get("/{review_id}")
def get_governance_review(
    review_id: str,
    settings: Settings = Depends(get_settings),
    store: LayoutStore = Depends(get_store),
) -> dict[str, Any]:
    """按 ``reviewId`` 读取完整审查回执（四模块条目 + 签认记录），并动态标注过期。

    阶段 3B 签认台在页面刷新后据此继续逐条签认，避免重复发起审查覆盖既有签认。
    """
    validate_identifier(review_id, "review_id")
    row = store.get_governance_review(review_id)
    if row is None:
        raise ApiError(404, "GOVERNANCE_REVIEW_NOT_FOUND", f"治理审查不存在：{review_id}")

    locator = resolve_case(settings, row["caseId"])
    ref = resolve_scenario(locator, row["scenarioId"])
    return present(row["payload"], _current_hashes(ref, row["payload"]))


@reviews_router.post("/{review_id}/acknowledge")
def acknowledge_finding(
    review_id: str,
    body: AcknowledgeRequest,
    settings: Settings = Depends(get_settings),
    store: LayoutStore = Depends(get_store),
) -> dict[str, Any]:
    """人工逐条签认质询项；``stale`` 审查一律拒绝签认（409）。"""
    validate_identifier(review_id, "review_id")
    row = store.get_governance_review(review_id)
    if row is None:
        raise ApiError(404, "GOVERNANCE_REVIEW_NOT_FOUND", f"治理审查不存在：{review_id}")

    review = row["payload"]
    locator = resolve_case(settings, row["caseId"])
    ref = resolve_scenario(locator, row["scenarioId"])
    current = _current_hashes(ref, review)
    allowed, error_code, reason = can_acknowledge(review, current)
    if not allowed:
        raise ApiError(
            409,
            error_code,
            reason or "布局已变更，历史签认已过期，请重新发起治理审查后再签认。",
        )

    try:
        acknowledge(
            review,
            finding_id=body.findingId,
            action=body.action,
            rationale=body.rationale,
            signer_name=body.signerName,
            acknowledged_at=now_iso(),
        )
    except KeyError as exc:
        raise ApiError(404, "FINDING_NOT_FOUND", str(exc)) from exc
    except ValueError as exc:
        raise ApiError(400, "INVALID_PARAMETER", str(exc)) from exc

    store.update_governance_review(
        review_id,
        gate_status=review["gateStatus"],
        payload=review,
        updated_at=review["updatedAt"],
    )
    return present(review, current)
