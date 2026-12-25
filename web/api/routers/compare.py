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


@router.post("/{case_id}/compare")
def compare_case(
    case_id: str,
    body: CompareRequest,
    settings: Settings = Depends(get_settings),
    store: LayoutStore = Depends(get_store),
) -> dict[str, Any]:
    """对选定情景执行确定性评估并汇总对比（含排名资格、回收期、通道负荷与工位强度）。"""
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
    return comparison
