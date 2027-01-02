"""#42 分层 DXF 工程导出。"""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends
from fastapi.responses import StreamingResponse

from engine.ai_governance.reviewer import present
from engine.exporters.dxf_exporter import DxfExportError, export_dxf
from engine.solvers.evaluator import evaluate_scenario
from engine.storage.sqlite_store import latest_governance_review_readonly
from web.api.deps import ApiError, Settings, get_settings, now_iso, resolve_case, resolve_scenario
from web.api.schemas import DxfExportRequest

router = APIRouter(prefix="/api", tags=["dxf-export"])


def _issues(exc: DxfExportError) -> list[dict[str, str]]:
    return [
        {"code": exc.code, "path": "", "message": str(x)} if not isinstance(x, dict) else x
        for x in exc.details
    ]


@router.post("/cases/{case_id}/scenarios/{scenario_id}/export/dxf")
def export_dxf_route(
    case_id: str,
    scenario_id: str,
    body: DxfExportRequest | None = Body(default=None),
    settings: Settings = Depends(get_settings),
) -> StreamingResponse:
    locator = resolve_case(settings, case_id)
    ref = resolve_scenario(locator, scenario_id)
    body = body or DxfExportRequest()
    result = evaluate_scenario(
        ref.package, ref.scenario, subjective_mode=body.subjectiveMode, flow_scope=body.flowScope
    )
    # 阶段 7A-1 第二次复审规范建议 #2：与存储层共享只读「最新签认」查询，
    # 只读导出不得触发建库或升级（无库 / 无表返回 None）
    governance = {}
    review_payload = latest_governance_review_readonly(settings.db_path, case_id, scenario_id)
    if review_payload:
        # 阶段 7A-1 返修：导出属于正常业务，必须按**本次实际导出报告**的输入摘要核验，
        # 不得按审查记录自身的调用级覆盖回放（跨口径签认不得放行导出）
        governance = present(review_payload, result.input_hashes)
    baseline = None
    if body.preset == "relocation":
        bid = body.baselineScenarioId
        if bid is None:
            bid = next(
                (
                    sid
                    for _source, package in locator.packages()
                    for sid, sc in package.scenarios.items()
                    if sc.meta.get("scenarioType") == "baseline"
                ),
                None,
            )
        if bid is None:
            raise ApiError(422, "BASELINE_REQUIRED", "案例中没有可用的基线情景。")
        try:
            baseline = resolve_scenario(locator, bid).scenario
        except KeyError as exc:
            raise ApiError(404, "SCENARIO_NOT_FOUND", str(exc)) from exc
    try:
        data = export_dxf(
            ref.package,
            ref.scenario,
            result,
            preset=body.preset,
            export_unit=body.exportUnit,
            include_layers=body.includeLayers,
            baseline_scenario=baseline,
            governance=governance,
            exported_at=now_iso(),
        )
    except DxfExportError as exc:
        raise ApiError(exc.status_code, exc.code, exc.message, _issues(exc)) from exc
    return StreamingResponse(
        content=(data[i:i + 65536] for i in range(0, len(data), 65536)),
        media_type="application/dxf",
        headers={"Content-Disposition": f'attachment; filename="{case_id}-{scenario_id}-{body.preset}.dxf"'},
    )
