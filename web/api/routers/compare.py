"""多方案横向对比接口：直接透传 ``engine.solvers.evaluator.compare()`` 输出。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from engine.solvers.evaluator import compare, evaluate_scenario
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
    store: LayoutStore, case_id: str, refs: list[Any], results: list[Any]
) -> dict[str, Any]:
    """按情景组装 ``simioByScenario``（阶段 6A-1 兼容扩展）。

    仅收录已有 ``simio_runs`` 记录的情景，无记录时返回 ``{}``；``isStale`` 基于当前情景
    实时 ``input_hashes`` 判定（``anchorSha256`` 或 ``layout2dViewSha256`` 任一变化即 ``True``）。
    """
    hashes_by_scenario = {result.scenario_id: result.input_hashes for result in results}
    by_scenario: dict[str, Any] = {}
    for ref in refs:
        scenario_id = ref.scenario.scenario_id
        row = store.latest_simio_run(case_id, scenario_id)
        if row is None:
            continue
        bound = {
            "anchorSha256": row["anchorSha256"],
            "layout2dViewSha256": row["layoutSha256"],
        }
        current = hashes_by_scenario.get(scenario_id, {})
        is_stale = any(
            str(bound[key]) != str(current.get(key)) for key in ("anchorSha256", "layout2dViewSha256")
        )
        by_scenario[scenario_id] = {
            "runId": row["runId"],
            "sourceRunId": row["sourceRunId"],
            "modelVersion": row["modelVersion"],
            "sourceTimestamp": row["sourceTimestamp"],
            "storedAt": row["storedAt"],
            "dynamicMetrics": (row["payload"] or {}).get("dynamicMetrics"),
            "boundHashes": bound,
            "isStale": is_stale,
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

    refs = [resolve_scenario(locator, scenario_id) for scenario_id in scenario_ids]
    results = [evaluate_scenario(ref.package, ref.scenario, subjective_mode=mode) for ref in refs]
    comparison = compare(results, merged)

    if body.persistReport:
        store.save_comparison(case_id, comparison)
    comparison["simioByScenario"] = _simio_by_scenario(store, case_id, refs, results)
    return comparison
