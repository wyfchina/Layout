"""#42 分层 DXF 工程导出。"""

from __future__ import annotations

import json
import sqlite3

from fastapi import APIRouter, Body, Depends
from fastapi.responses import StreamingResponse

from engine.ai_governance.reviewer import present
from engine.contracts import compute_input_hashes
from engine.exporters.dxf_exporter import DxfExportError, export_dxf
from engine.solvers.evaluator import evaluate_scenario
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
    result = evaluate_scenario(ref.package, ref.scenario, subjective_mode=body.subjectiveMode)
    governance = {}
    if settings.db_path.is_file():
        uri = settings.db_path.resolve().as_uri() + "?mode=ro"
        connection = sqlite3.connect(uri, uri=True)
        try:
            exists = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='governance_reviews'"
            ).fetchone()
            row = (
                connection.execute(
                    "SELECT payload FROM governance_reviews WHERE case_id=? AND scenario_id=? "
                    "ORDER BY created_at DESC, review_id ASC LIMIT 1",
                    (case_id, scenario_id),
                ).fetchone()
                if exists
                else None
            )
            if row:
                governance = present(
                    json.loads(row[0]), compute_input_hashes(ref.package.case_dir, ref.scenario.scenario_dir)
                )
        finally:
            connection.close()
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
