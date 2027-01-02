"""可选高级求解器与 Hexaly Excel 往返接口（阶段 4B-1，接口 #35–#37）。

安全边界（设计 §5）：

- ``#35 GET /api/solvers/capabilities``：只读探测，实时调用 ``probe_gurobi()`` 与
  ``probe_dxf()``（阶段 4C-1），缺包或无授权时如实返回 ``available=false`` 与 ``reason``，
  不抛错、不安装依赖；
- ``#36 POST .../export/hexaly-excel``：零写盘导出 6 页签工作簿二进制流，
  缺少 ``solver_opt`` 且未提供 ``solverOptOverride`` 时返回 ``422 SOLVER_OPT_MISSING``；
- ``#37 POST .../import/hexaly-excel``：限 ``.xlsx`` 且 ``≤ 10 MB``，
  ``dryRun=true`` 零写盘只返回阶段 1 权威复核结果；``dryRun=false`` 仅落盘
  ``output/workspaces/<case_id>/scenarios/<newScenarioId>/`` 未批准草稿，
  重名 ``409``、校验或契约失败 ``422``、成功 ``201``；绝不覆写只读基准。
  可选表单字段 ``solverOptOverride``（JSON 字符串）用于源情景没有 ``views/solver_opt.json``
  的场景，非法 JSON ``400 INVALID_PARAMETER``、契约不通过 ``422 CONTRACT_VIOLATION``。
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Body, Depends, File, Form, UploadFile
from fastapi.responses import JSONResponse, Response

from engine.contracts import validate_view
from engine.exporters.hexaly_excel_exporter import export_hexaly_workbook
from engine.parsers.case_builder import CaseConflictError
from engine.parsers.dxf_importer import probe_dxf
from engine.parsers.hexaly_excel_importer import HexalyImportError, import_hexaly_workbook
from engine.solvers.gurobi_solver import probe_gurobi
from web.api.deps import (
    ApiError,
    Settings,
    get_settings,
    now_iso,
    raise_contract_violation,
    resolve_case,
    resolve_scenario,
    validate_identifier,
    workspace_write_lock,
)
from web.api.schemas import HexalyExportRequest

router = APIRouter(prefix="/api", tags=["advanced-solvers"])

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _issues_from(exc: HexalyImportError) -> list[dict[str, str]]:
    issues: list[dict[str, str]] = []
    for item in exc.details:
        if isinstance(item, dict):
            issues.append(
                {
                    "code": str(item.get("code", exc.code)),
                    "path": str(item.get("path", "")),
                    "message": str(item.get("message", "")),
                }
            )
        else:
            issues.append({"code": exc.code, "path": "", "message": str(item)})
    return issues


# ---------------------------------------------------------------------------
# #35 求解后端能力探测
# ---------------------------------------------------------------------------


@router.get("/solvers/capabilities")
def solver_capabilities() -> dict[str, Any]:
    """返回各求解后端可用性（``gurobi`` / ``dxfImport`` 为实时探测结果，缺包如实标注）。"""
    return {
        "cpSat": {"available": True},
        "gurobi": probe_gurobi(),
        "localSearch": {"available": True},
        "hexalyExcelExport": {"available": True},
        "dxfImport": probe_dxf(),
        "dxfExport": probe_dxf(),
    }


# ---------------------------------------------------------------------------
# #36 导出 Analytic Solver / Hexaly 6 页签求解工作簿
# ---------------------------------------------------------------------------


@router.post("/cases/{case_id}/scenarios/{scenario_id}/export/hexaly-excel")
def export_hexaly_excel(
    case_id: str,
    scenario_id: str,
    body: HexalyExportRequest | None = Body(default=None),
    settings: Settings = Depends(get_settings),
) -> Response:
    """导出 6 页签求解工作簿（``.xlsx`` 二进制流，零写盘）。"""
    locator = resolve_case(settings, case_id)
    ref = resolve_scenario(locator, scenario_id)

    solver_opt = body.solverOptOverride if body is not None else None
    if solver_opt is not None:
        issues = validate_view(
            solver_opt, "solver_opt", ref.package.anchors, root_path="solverOptOverride"
        )
        if issues:
            raise_contract_violation(issues, "寻优参数未通过契约校验，未导出工作簿。")
    else:
        solver_opt = ref.scenario.view("solver_opt")
        if solver_opt is None:
            raise ApiError(
                422,
                "SOLVER_OPT_MISSING",
                "该情景未配置 views/solver_opt.json，请在请求体提供 solverOptOverride。",
            )

    data = export_hexaly_workbook(
        ref.package,
        ref.scenario,
        solver_opt,
        time_limit_sec=body.timeLimitSec if body is not None else None,
        max_no_improve_sec=body.maxNoImproveSec if body is not None else None,
        exported_at=now_iso(),
        flow_scope=body.physicalDistanceScope if body is not None else None,
    )
    filename = f"{case_id}-{scenario_id}-hexaly.xlsx"
    return Response(
        content=data,
        media_type=XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ---------------------------------------------------------------------------
# #37 回传已求解工作簿并执行阶段 1 权威复核
# ---------------------------------------------------------------------------


@router.post(
    "/cases/{case_id}/scenarios/{scenario_id}/import/hexaly-excel",
    # 阶段 7A-2b：Hexaly 结果回传落盘属工作区写入口，全程持有同一把案例目录写锁
    dependencies=[Depends(workspace_write_lock)],
)
async def import_hexaly_excel(
    case_id: str,
    scenario_id: str,
    file: UploadFile = File(...),
    dryRun: bool = Form(default=True),
    newScenarioId: str | None = Form(default=None),
    scenarioName: str | None = Form(default=None),
    solverOptOverride: str | None = Form(default=None),
    physicalDistanceScope: str | None = Form(default=None),
    settings: Settings = Depends(get_settings),
) -> Response:
    """回传 ``.xlsx``：``dryRun=true`` 零写盘返回权威复核；``dryRun=false`` 落盘未批准草稿。

    ``solverOptOverride`` 为可选表单字段（JSON 字符串）：用于源情景本身没有
    ``views/solver_opt.json`` 的场景（例如基准 s01），非法 JSON 返回 ``400 INVALID_PARAMETER``，
    未通过契约校验返回 ``422 CONTRACT_VIOLATION``；未传时沿用情景自带的 ``solver_opt``。
    """
    locator = resolve_case(settings, case_id)
    ref = resolve_scenario(locator, scenario_id)
    if newScenarioId is not None:
        validate_identifier(newScenarioId, "newScenarioId")

    solver_opt: Any = ref.scenario.view("solver_opt")
    if solverOptOverride is not None and solverOptOverride.strip():
        try:
            parsed = json.loads(solverOptOverride)
        except (TypeError, ValueError) as exc:
            raise ApiError(
                400, "INVALID_PARAMETER", f"solverOptOverride 不是合法的 JSON：{exc}"
            ) from exc
        if not isinstance(parsed, dict):
            raise ApiError(400, "INVALID_PARAMETER", "solverOptOverride 必须是 JSON 对象。")
        issues = validate_view(
            parsed, "solver_opt", ref.package.anchors, root_path="solverOptOverride"
        )
        if issues:
            raise_contract_violation(issues, "寻优参数未通过契约校验，未执行回传复核。")
        solver_opt = parsed

    payload = await file.read()
    try:
        result = import_hexaly_workbook(
            ref.package,
            ref.scenario,
            payload,
            filename=file.filename or "upload.xlsx",
            solver_opt=solver_opt,
            dry_run=bool(dryRun),
            new_scenario_id=newScenarioId,
            scenario_name=scenarioName,
            workspaces_dir=settings.workspaces_dir,
            computed_at=now_iso(),
            flow_scope=physicalDistanceScope,
        )
    except HexalyImportError as exc:
        raise ApiError(exc.status_code, exc.code, exc.message, _issues_from(exc)) from exc
    except CaseConflictError as exc:
        raise ApiError(409, "SCENARIO_ALREADY_EXISTS", str(exc)) from exc

    return JSONResponse(status_code=200 if dryRun else 201, content=result)
