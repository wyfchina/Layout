"""案例级接口：案例列表、详情、全量契约校验、回执查询与 HTML 对比报告导出。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response

from engine.ai_governance import present
from engine.contracts import compute_input_hashes
from engine.exporters.report_exporter import render_html
from engine.solvers.evaluator import compare, evaluate_scenario
from engine.storage.sqlite_store import LayoutStore
from web.api.deps import (
    SOURCE_WORKSPACE,
    ApiError,
    MergedCase,
    Settings,
    case_dirs,
    get_settings,
    get_store,
    list_case_summaries,
    now_iso,
    resolve_case,
    resolve_scenario,
    subjective_mode_or_400,
    validate_case_roots,
    validate_identifier,
)
from web.api.schemas import CaseDetail, CaseSummary, ValidateResponse

router = APIRouter(prefix="/api/cases", tags=["cases"])
receipts_router = APIRouter(prefix="/api/receipts", tags=["receipts"])


@router.get("", response_model=list[CaseSummary])
def list_cases(settings: Settings = Depends(get_settings)) -> list[dict[str, Any]]:
    """合并只读基准/示例与可写工作区，逐案例给出 ``isReadOnly`` 与情景数量。"""
    return list_case_summaries(settings)


@router.get("/{case_id}", response_model=CaseDetail)
def get_case(case_id: str, settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    """案例详情：元数据、主锚点、未批准假设与情景清单（逐情景标注读写属性）。"""
    locator = resolve_case(settings, case_id)
    primary = locator.primary
    workspace_ids = set(locator.workspace.scenarios) if locator.workspace else set()

    scenarios: list[dict[str, Any]] = []
    for source, package in locator.packages():
        for scenario_id, scenario in package.scenarios.items():
            if source != SOURCE_WORKSPACE and scenario_id in workspace_ids:
                continue  # 同名草稿覆盖只读原始情景
            meta = scenario.meta
            scenarios.append(
                {
                    "scenarioId": scenario_id,
                    "scenarioName": str(meta.get("scenarioName") or scenario_id),
                    "scenarioType": meta.get("scenarioType"),
                    "authorityStatus": meta.get("authorityStatus"),
                    "temporalGroup": meta.get("temporalGroup"),
                    "parentScenarioId": meta.get("parentScenarioId"),
                    "description": meta.get("description"),
                    "isReadOnly": source != SOURCE_WORKSPACE,
                    "source": source,
                }
            )

    return {
        "caseMeta": primary.case_meta,
        "anchors": primary.anchors,
        "assumptions": primary.assumptions,
        "scenarios": scenarios,
    }


@router.post("/{case_id}/validate", response_model=ValidateResponse)
def validate_case(case_id: str, settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    """对该案例的全部根目录执行契约与隔离门禁全量校验（只读，不写磁盘）。"""
    issues = validate_case_roots(settings, case_id)
    return {"valid": not issues, "issueCount": len(issues), "issues": issues}


@router.get("/{case_id}/receipts")
def list_case_receipts(
    case_id: str,
    scenarioId: str | None = Query(default=None),
    settings: Settings = Depends(get_settings),
    store: LayoutStore = Depends(get_store),
) -> list[dict[str, Any]]:
    """SQLite 已保存回执摘要（按计算时间倒序）。"""
    if not case_dirs(settings, case_id):
        raise ApiError(404, "CASE_NOT_FOUND", f"案例不存在：{case_id}")
    if scenarioId is not None:
        validate_identifier(scenarioId, "scenarioId")
    return store.list_receipts(case_id, scenarioId)


@receipts_router.get("/{receipt_id}")
def get_receipt(
    receipt_id: str,
    store: LayoutStore = Depends(get_store),
) -> dict[str, Any]:
    """按 receiptId 读取完整计算回执 JSON。"""
    validate_identifier(receipt_id, "receipt_id")
    receipt = store.get_receipt(receipt_id)
    if receipt is None:
        raise ApiError(404, "RECEIPT_NOT_FOUND", f"回执不存在：{receipt_id}")
    return receipt


@router.get("/{case_id}/export/html")
def export_html(
    case_id: str,
    scenarioIds: str | None = Query(default=None),
    subjectiveMode: str | None = Query(default=None),
    settings: Settings = Depends(get_settings),
    store: LayoutStore = Depends(get_store),
) -> Response:
    """导出多方案自包含浅色 HTML 对比报告（直接复用 ``report_exporter.render_html()``）。

    自动读取各情景最新治理审查记录并注入：未签认 / 已过期情景在报告顶部给出醒目门控提示，
    已签认放行情景在报告末尾附「治理质询与人工签认附录」。
    """
    locator = resolve_case(settings, case_id)
    merged = MergedCase(locator)
    mode = subjective_mode_or_400(subjectiveMode)

    requested = [item.strip() for item in (scenarioIds or "").split(",") if item.strip()]
    scenario_ids: list[str] = []
    for scenario_id in requested or locator.scenario_ids():
        if scenario_id not in scenario_ids:
            scenario_ids.append(scenario_id)
    if not scenario_ids:
        raise ApiError(400, "INVALID_PARAMETER", "该案例没有可导出的情景。")

    refs = [resolve_scenario(locator, scenario_id) for scenario_id in scenario_ids]
    results = [evaluate_scenario(ref.package, ref.scenario, subjective_mode=mode) for ref in refs]
    comparison = compare(results, merged)

    governance_reviews: dict[str, dict[str, Any]] = {}
    for ref in refs:
        row = store.latest_governance_review(case_id, ref.scenario.scenario_id)
        if row is None:
            continue
        governance_reviews[ref.scenario.scenario_id] = present(
            row["payload"],
            compute_input_hashes(ref.package.case_dir, ref.scenario.scenario_dir),
        )

    html = render_html(
        merged,
        results,
        comparison,
        now_iso(),
        governance_reviews=governance_reviews,
    )
    filename = f"{case_id}-comparison.html"
    return Response(
        content=html,
        media_type="text/html; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
