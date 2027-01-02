"""多方案横向对比接口：直接透传 ``engine.solvers.evaluator.compare()`` 输出。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from engine.adapters.simio_bridge import (
    calibration_state_for_run,
    current_calibration_hashes,
    declared_from_stored_run,
    des_sim_calibration_state,
)
from engine.solvers.evaluator import compare, evaluate_scenario, resolve_evaluation_request
from engine.storage.sqlite_store import LayoutStore
from web.api.deps import (
    ApiError,
    MergedCase,
    Settings,
    get_settings,
    get_store,
    resolve_case,
    resolve_scenario,
    subjective_mode_or_400,
)
from web.api.schemas import CompareRequest

router = APIRouter(prefix="/api/cases", tags=["compare"])


def _simio_by_scenario(
    store: LayoutStore,
    case_id: str,
    refs: list[Any],
    *,
    resolved_scope: str | None = None,
    subjective_mode: str | None = None,
) -> dict[str, Any]:
    """按情景组装 ``simioByScenario``（阶段 6A-1 兼容扩展 + 阶段 7A-1 绑定扩展）。

    仅收录已有 ``simio_runs`` 记录或继承了校准侧车的情景；无记录且无侧车时返回 ``{}``；
    ``isStale`` 基于当前情景实时 ``input_hashes`` 判定（含 ``subjective_mode``）。
    """
    by_scenario: dict[str, Any] = {}
    for ref in refs:
        scenario_id = ref.scenario.scenario_id
        row = store.latest_simio_run(case_id, scenario_id)
        # 当前生效校准（情景根目录侧车）与最近一次上传（simio_runs 最新记录）分别识别
        effective = des_sim_calibration_state(
            ref.package,
            ref.scenario,
            flow_scope=resolved_scope,
            subjective_mode=subjective_mode,
        )
        if row is None:
            # 规格 7：无本地上传记录但继承了校准侧车的派生草稿，仍须如实暴露当前生效状态
            if effective.get("source") not in ("calibration_sidecar", "pending_lock"):
                continue
            by_scenario[scenario_id] = {
                "runId": effective.get("runId"),
                "sourceRunId": effective.get("sourceRunId"),
                "modelVersion": None,
                "sourceTimestamp": None,
                "storedAt": None,
                "dynamicMetrics": None,
                "boundHashes": {},
                "boundHashKeysDeclared": list(effective.get("declaredKeys") or []),
                "isStale": bool(effective["isStale"] or effective["isBlocked"]),
                "hasUnverifiedConfig": bool(effective["hasUnverifiedConfig"]),
                "calibrationStatus": effective["verificationStatus"],
                "isBlocked": bool(effective["isBlocked"]),
                "verificationReasons": list(effective["reasons"]),
                "policyVersion": None,
                "effectiveRunId": effective.get("runId"),
                "effectiveSourceRunId": effective.get("sourceRunId"),
                "effectiveCalibrationStatus": effective["verificationStatus"],
                "effectiveIsBlocked": bool(effective["isBlocked"]),
                "effectiveVerificationReasons": list(effective["reasons"]),
                "latestRunId": None,
                "latestCalibrationStatus": None,
                "latestIsBlocked": None,
                "latestVerificationReasons": [],
            }
            continue
        payload = row.get("payload") or {}
        # 阶段 7A-1 第四次复审规格 7 & 8：校准依赖按已解析的物理来源与主观模式计算
        current = current_calibration_hashes(
            ref.package,
            ref.scenario,
            flow_scope=resolved_scope,
            subjective_mode=subjective_mode,
        )
        state = calibration_state_for_run(row, current)
        declared, declared_keys = declared_from_stored_run(row)
        bound = {key: declared.get(key) for key in declared_keys}
        by_scenario[scenario_id] = {
            "runId": row["runId"],
            "sourceRunId": row["sourceRunId"],
            "modelVersion": row["modelVersion"],
            "sourceTimestamp": row["sourceTimestamp"],
            "storedAt": row["storedAt"],
            "dynamicMetrics": payload.get("dynamicMetrics"),
            "boundHashes": bound,
            "boundHashKeysDeclared": declared_keys,
            "isStale": bool(state["isStale"] or state["isBlocked"]),
            "hasUnverifiedConfig": bool(state["hasUnverifiedConfig"]),
            "calibrationStatus": state["verificationStatus"],
            "isBlocked": bool(state["isBlocked"]),
            "verificationReasons": list(state["reasons"]),
            "policyVersion": payload.get("policyVersion"),
            "effectiveRunId": effective.get("runId"),
            "effectiveSourceRunId": effective.get("sourceRunId"),
            "effectiveCalibrationStatus": effective["verificationStatus"],
            "effectiveIsBlocked": bool(effective["isBlocked"]),
            "effectiveVerificationReasons": list(effective["reasons"]),
            "latestRunId": row["runId"],
            "latestCalibrationStatus": state["verificationStatus"],
            "latestIsBlocked": bool(state["isBlocked"]),
            "latestVerificationReasons": list(state["reasons"]),
        }
    return by_scenario


@router.post("/{case_id}/compare")
def compare_case(
    case_id: str,
    body: CompareRequest,
    settings: Settings = Depends(get_settings),
    store: LayoutStore = Depends(get_store),
) -> dict[str, Any]:
    """对选定情景执行确定性评估并汇总对比（含排名资格、回收期、通道负荷与工位强度）。

    阶段 6A-1 兼容扩展：在既有返回字段逐位不变的前提下追加 ``simioByScenario``
    （入库快照 ``save_comparison`` 仍保持既有负载，不写入该扩展字段）。
    """
    locator = resolve_case(settings, case_id)
    merged = MergedCase(locator)
    mode = subjective_mode_or_400(body.subjectiveMode)

    scenario_ids: list[str] = []
    for scenario_id in body.scenarioIds or locator.scenario_ids():
        if scenario_id not in scenario_ids:
            scenario_ids.append(scenario_id)
    if not scenario_ids:
        raise ApiError(400, "INVALID_PARAMETER", "该案例没有可对比的情景。")

    # 计算前解析（与 HTML 报告、寻优预检同一过程）：显式单一物理指标蕴含唯一来源，
    # 矛盾请求直接 422；纯 SU 指标不被物理来源歧义阻断；案例默认排名指标在此**计算前**
    # 解析（先选源再计算），不再事后套用。
    refs = [resolve_scenario(locator, scenario_id) for scenario_id in scenario_ids]
    resolved_request = resolve_evaluation_request(
        body.rankingMetric or "auto",
        body.flowScope,
        case_metas=[ref.package.case_meta for ref in refs],
    )
    metric_request = resolved_request.metric_request
    scope_request = resolved_request.scope_request
    # 仅在**调用级显式**指定排名指标时把它写入评价口径；案例默认与 ``auto`` 不得改变
    # 生效配置摘要，否则同口径的治理签认会因快照多出 rankingMetric 而被判过期。
    eval_metric = resolved_request.eval_metric

    results = [
        evaluate_scenario(
            ref.package,
            ref.scenario,
            subjective_mode=mode,
            flow_scope=scope_request,
            ranking_metric=eval_metric,
        )
        for ref in refs
    ]
    comparison = compare(
        results,
        merged,
        requested_metric=metric_request,
        requested_scope=scope_request,
        case_metas=[ref.package.case_meta for ref in refs],
        resolved_request=resolved_request,
        request_audit={
            "rankingMetric": body.rankingMetric,
            "flowScope": body.flowScope,
        },
    )

    if body.persistReport:
        store.save_comparison(case_id, comparison)
    comparison["simioByScenario"] = _simio_by_scenario(
        store, case_id, refs, resolved_scope=scope_request, subjective_mode=mode
    )
    return comparison
