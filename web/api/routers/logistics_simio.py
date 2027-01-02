"""阶段 6A-1 真实物流核算、计划实际偏差诊断与 Simio 双向桥接口（``#47``–``#51``）。

安全边界：

- ``#47`` 真实物流双口径核算、``#48`` 计划实际偏差诊断、``#50`` Simio 导出：全部**纯内存零写盘**；
- ``#49`` 模板下载返回 ``.xlsx`` 二进制流（零写盘）；
- ``#51`` Simio 回传：``dryRun=true`` 零写盘零入库；``dryRun=false`` 先过 ``_require_writable``
  （只读基准 ``403 FORBIDDEN_READONLY_BENCHMARK``），校验不通过 ``422`` 且磁盘保持原样，
  通过后原子写回草稿 ``views/des_sim.json`` 并写入 ``simio_runs`` 台账。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, File, Form, UploadFile
from fastapi.responses import JSONResponse, Response

from engine.adapters.simio_bridge import (
    SimioBridgeError,
    build_simio_package,
    export_simio_excel_bytes,
    import_simio_results,
)
from engine.parsers.actual_logistics import (
    ActualLogisticsError,
    compare_actual_with_plan,
    export_actual_logistics_template_bytes,
)
from engine.solvers.realistic_logistics import evaluate_realistic_logistics
from engine.storage.sqlite_store import LayoutStore
from web.api.deps import (
    ApiError,
    Settings,
    get_settings,
    get_store,
    resolve_case,
    resolve_scenario,
    subjective_mode_or_400,
    workspace_write_lock,
)
from web.api.routers.scenarios import _require_writable
from web.api.schemas import RealisticLogisticsRequest, SimioExportRequest

router = APIRouter(prefix="/api/cases", tags=["logistics-simio"])

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

#: 引擎错误码 → HTTP 状态码（缺省 422）
_ACTUAL_STATUS_BY_CODE: dict[str, int] = {
    "FILE_TOO_LARGE": 413,
    "UNSUPPORTED_EXTENSION": 400,
}
_SIMIO_STATUS_BY_CODE: dict[str, int] = {
    "FILE_TOO_LARGE": 413,
    "INVALID_SIMIO_PAYLOAD": 400,
    "FORBIDDEN_READONLY_BENCHMARK": 403,
}


def _actual_file_error(exc: ActualLogisticsError) -> ApiError:
    return ApiError(_ACTUAL_STATUS_BY_CODE.get(exc.error_code, 422), exc.error_code, str(exc))


def _simio_error(exc: SimioBridgeError) -> ApiError:
    return ApiError(_SIMIO_STATUS_BY_CODE.get(exc.error_code, 422), exc.error_code, str(exc))


# ---------------------------------------------------------------------------
# #47 真实物流双口径核算
# ---------------------------------------------------------------------------


@router.post("/{case_id}/scenarios/{scenario_id}/logistics/realistic")
def realistic_logistics(
    case_id: str,
    scenario_id: str,
    body: RealisticLogisticsRequest | None = Body(default=None),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """理论满载 vs 真实口径双口径核算（纯内存、零写盘、零入库）。"""
    locator = resolve_case(settings, case_id)
    ref = resolve_scenario(locator, scenario_id)
    request = body or RealisticLogisticsRequest()
    mode = subjective_mode_or_400(request.subjectiveMode)
    try:
        return evaluate_realistic_logistics(
            ref.package,
            ref.scenario,
            load_factor=request.loadFactor,
            load_factor_by_equipment=request.loadFactorByEquipment,
            ceil_trips=request.ceilTrips,
            apply_load_factor_to_from_to=request.applyLoadFactorToFromTo,
            empty_return_ratio=request.emptyReturnRatio,
            empty_return_ratio_by_equipment=request.emptyReturnRatioByEquipment,
            empty_speed_multiplier=request.emptySpeedMultiplier,
            subjective_mode=mode,
            flow_scope=request.flowScope,
        )
    except ValueError as exc:
        raise ApiError(422, "INVALID_PARAMETER", str(exc)) from exc


# ---------------------------------------------------------------------------
# #48 计划 vs 实际偏差诊断
# ---------------------------------------------------------------------------


@router.post("/{case_id}/scenarios/{scenario_id}/logistics/actual-compare")
async def actual_compare(
    case_id: str,
    scenario_id: str,
    file: UploadFile = File(...),
    deviationThresholdPct: float = Form(default=25.0),
    subjectiveMode: str | None = Form(default=None),
    flowScope: str | None = Form(default=None),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """上传实际搬运台账（``.xlsx`` / ``.csv`` / ``.json``）并与当前情景计划车次做偏差诊断。"""
    locator = resolve_case(settings, case_id)
    ref = resolve_scenario(locator, scenario_id)
    mode = subjective_mode_or_400(subjectiveMode)
    payload = await file.read()
    try:
        return compare_actual_with_plan(
            ref.package,
            ref.scenario,
            payload,
            filename=file.filename or "",
            deviation_threshold_pct=float(deviationThresholdPct),
            subjective_mode=mode,
            flow_scope=flowScope,
        )
    except ActualLogisticsError as exc:
        raise _actual_file_error(exc) from exc
    except ValueError as exc:
        raise ApiError(422, "INVALID_PARAMETER", str(exc)) from exc


# ---------------------------------------------------------------------------
# #49 中文实际搬运台账模板下载
# ---------------------------------------------------------------------------


@router.get("/{case_id}/logistics/actual-template")
def actual_template(
    case_id: str,
    withSamples: bool = True,
    flowScope: str | None = None,
    settings: Settings = Depends(get_settings),
) -> Response:
    """下载中文实际搬运台账模板（``.xlsx`` 二进制流，零写盘）。"""
    locator = resolve_case(settings, case_id)
    data = export_actual_logistics_template_bytes(
        locator.primary, with_samples=withSamples, flow_scope=flowScope
    )
    filename = f"{case_id}-actual-logistics-template.xlsx"
    return Response(
        content=data,
        media_type=XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ---------------------------------------------------------------------------
# #50 Simio 标准包导出
# ---------------------------------------------------------------------------


@router.post("/{case_id}/scenarios/{scenario_id}/export/simio")
def export_simio(
    case_id: str,
    scenario_id: str,
    body: SimioExportRequest | None = Body(default=None),
    settings: Settings = Depends(get_settings),
) -> Response:
    """导出 Simio 标准包：``format=json`` 返回 JSON，``format=xlsx`` 返回 6 页签工作簿（零写盘）。"""
    locator = resolve_case(settings, case_id)
    ref = resolve_scenario(locator, scenario_id)
    request = body or SimioExportRequest()
    mode = subjective_mode_or_400(request.subjectiveMode)
    try:
        package = build_simio_package(
            ref.package,
            ref.scenario,
            include_realistic=request.includeRealistic,
            load_factor=request.loadFactor,
            empty_return_ratio=request.emptyReturnRatio,
            subjective_mode=mode,
            flow_scope=request.flowScope,
        )
    except ValueError as exc:
        raise ApiError(422, "INVALID_PARAMETER", str(exc)) from exc

    if request.format == "xlsx":
        data = export_simio_excel_bytes(package)
        filename = f"{case_id}-{scenario_id}-simio.xlsx"
        return Response(
            content=data,
            media_type=XLSX_MEDIA_TYPE,
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
    return JSONResponse(content=package)


# ---------------------------------------------------------------------------
# #51 Simio 回传两阶段写回
# ---------------------------------------------------------------------------


@router.post(
    "/{case_id}/scenarios/{scenario_id}/import/simio",
    # 阶段 7A-2b：Simio 仿真回传落盘属工作区写入口，全程持有同一把案例目录写锁
    dependencies=[Depends(workspace_write_lock)],
)
async def import_simio(
    case_id: str,
    scenario_id: str,
    file: UploadFile = File(...),
    dryRun: bool = Form(default=True),
    flowScope: str | None = Form(default=None),
    subjectiveMode: str | None = Form(default=None),
    settings: Settings = Depends(get_settings),
    store: LayoutStore = Depends(get_store),
) -> dict[str, Any]:
    """回传 Simio 结果：``dryRun=true`` 零写盘零入库预检；``dryRun=false`` 写回草稿并入 ``simio_runs``。"""
    locator = resolve_case(settings, case_id)
    ref = resolve_scenario(locator, scenario_id)
    mode = subjective_mode_or_400(subjectiveMode)
    if not dryRun:
        _require_writable(ref, "写入 Simio 仿真校准结果")

    payload = await file.read()
    try:
        return import_simio_results(
            ref.package,
            ref.scenario,
            payload,
            dry_run=bool(dryRun),
            is_read_only=ref.is_read_only,
            store=store,
            flow_scope=flowScope,
            subjective_mode=mode,
        )
    except SimioBridgeError as exc:
        raise _simio_error(exc) from exc
