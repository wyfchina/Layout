"""案例级接口：案例列表、详情、全量契约校验、回执查询与 HTML 对比报告导出。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response

from engine.ai_governance import present
from engine.exporters.report_exporter import render_html
from engine.solvers.evaluator import compare, evaluate_scenario, resolve_evaluation_request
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
    rankingMetric: str | None = Query(default=None),
    flowScope: str | None = Query(default=None),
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

    # 计算前解析与比较接口同源：指标蕴含唯一来源，矛盾请求 422（跨口径不得静默混用）；
    # 案例默认排名指标在此**计算前**解析（先选源再计算），不再事后套用。
    refs = [resolve_scenario(locator, scenario_id) for scenario_id in scenario_ids]
    resolved_request = resolve_evaluation_request(
        rankingMetric or "auto",
        flowScope,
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
            require_complete_conversion=True,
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
        request_audit={"rankingMetric": rankingMetric, "flowScope": flowScope},
    )

    # 阶段 7A-1 返修：治理签认必须按**本报告实际使用**的输入摘要逐项核对，
    # 不得按审查记录自身的调用级覆盖回放（否则 PR 口径签认会在 FT 口径报告中被放行）。
    results_by_id = {result.scenario_id: result for result in results}
    governance_reviews: dict[str, dict[str, Any]] = {}
    for ref in refs:
        row = store.latest_governance_review(case_id, ref.scenario.scenario_id)
        if row is None:
            continue
        result = results_by_id[ref.scenario.scenario_id]
        governance_reviews[ref.scenario.scenario_id] = present(
            row["payload"], getattr(result, "input_hashes", None) or {}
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
