"""阶段 4A-1 新增接口（#28–#34）：新建案例、Excel 模板与两阶段导入、`CDM_UNS` 快照导入、
底图上传/读取与工作区案例删除。

安全与边界：

- 只读基准/示例（``cases/benchmarks/``、``cases/examples/``）一律禁止写入、更新与删除，统一 ``403``；
- 新建与导入只写 ``output/workspaces/<case_id>/``；预检（``dryRun=true``）严格零写盘；
- 底图落盘文件名固定为 ``floorplan_<sha256 前 8 位>.<ext>``，不使用用户原始文件名（防路径穿越）；
- 读取底图用正则 + ``resolve()`` 双重校验，非法或越界一律 ``400``。
"""

from __future__ import annotations

import hashlib
import io
import re
import shutil
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from PIL import Image

from engine.adapters.cdm_uns_adapter import CdmUnsError, import_snapshot
from engine.exporters.template_exporter import export_template_bytes
from engine.parsers.case_builder import CaseConflictError, create_workspace_case
from engine.parsers.excel_importer import (
    ExcelImportError,
    PeriodSwitchNotAllowedError,
    PreviewStaleError,
    PreviewTokenRequiredError,
    import_excel,
)
from engine.parsers.workspace_manifest import WorkspaceIntegrityError
from web.api.deps import (
    SOURCE_WORKSPACE,
    ApiError,
    Settings,
    case_dirs,
    get_settings,
    read_yaml,
    validate_identifier,
    workspace_write_lock,
)
from web.api.schemas import CreateCaseRequest

router = APIRouter(prefix="/api", tags=["import"])

MAX_ASSET_BYTES = 10 * 1024 * 1024
MAX_ASSET_EDGE_PX = 8192
ASSET_FORMATS: dict[str, str] = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP"}
ASSET_MEDIA_TYPES: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}
ASSET_FILENAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,120}\.(?:png|jpg|jpeg|webp)$", re.IGNORECASE)
XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
CONTROL_KEYS: tuple[str, ...] = ("dryRun", "mode", "targetCaseId", "floorWidthM", "floorLengthM")


# ---------------------------------------------------------------------------
# 共享守卫
# ---------------------------------------------------------------------------


def _readonly_sources(settings: Settings, case_id: str) -> list[str]:
    """该 ``case_id`` 在只读根目录中的来源列表（空列表表示不是只读案例）。"""
    return [source for source, _dir in case_dirs(settings, case_id) if source != SOURCE_WORKSPACE]


def _reserved_case_ids(settings: Settings) -> list[str]:
    """只读基准/示例案例 ID 集合（新建与导入建案时按重名冲突处理）。"""
    return sorted({case_dir.name for source, case_dir in case_dirs(settings) if source != SOURCE_WORKSPACE})


def _guard_update_target(settings: Settings, mode: str, target_case_id: str | None) -> None:
    if mode != "update_anchors":
        return
    if not target_case_id:
        raise ApiError(400, "INVALID_PARAMETER", "更新主锚点模式必须提供 targetCaseId。")
    validate_identifier(target_case_id, "targetCaseId")
    if _readonly_sources(settings, target_case_id):
        raise ApiError(
            403,
            "FORBIDDEN_READONLY_BENCHMARK",
            f"案例 {target_case_id} 位于只读基准/示例目录，禁止更新主锚点。",
        )
    if not (settings.workspaces_dir / target_case_id / "case.yaml").exists():
        raise ApiError(404, "CASE_NOT_FOUND", f"工作区不存在可更新的案例：{target_case_id}")


def _writable_case_dir(settings: Settings, case_id: str) -> Path:
    """定位可写工作区案例目录；只读案例 ``403``、不存在 ``404``。"""
    validate_identifier(case_id, "case_id")
    if _readonly_sources(settings, case_id):
        raise ApiError(
            403,
            "FORBIDDEN_READONLY_BENCHMARK",
            f"案例 {case_id} 位于只读基准/示例目录，禁止写入。",
        )
    workspace = settings.workspaces_dir / case_id
    if not (workspace / "case.yaml").exists():
        raise ApiError(404, "CASE_NOT_FOUND", f"工作区不存在案例：{case_id}")
    return workspace


def _file_error(exc: ExcelImportError | CdmUnsError) -> ApiError:
    code = getattr(exc, "error_code", "INVALID_FILE")
    status = 413 if code in ("FILE_TOO_LARGE", "SNAPSHOT_TOO_LARGE") else 400
    return ApiError(status, code, str(exc))


def _import_response(result: dict[str, Any], *, dry_run: bool, mode: str) -> Response:
    if dry_run:
        return JSONResponse(status_code=200, content=result)
    if not result["valid"]:
        raise ApiError(
            422,
            "IMPORT_VALIDATION_FAILED",
            "导入预检未通过，未执行任何写入。",
            result["issues"],
        )
    return JSONResponse(status_code=201 if mode == "create_case" else 200, content=result)


def _form_bool(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("true", "1", "yes", "on"):
        return True
    if text in ("false", "0", "no", "off"):
        return False
    return default


def _form_float(value: Any, name: str) -> float | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        return float(str(value).strip())
    except ValueError as exc:
        raise ApiError(400, "INVALID_PARAMETER", f"{name} 必须为数字，收到：{value!r}") from exc


# ---------------------------------------------------------------------------
# #28 新建工作区空白案例
# ---------------------------------------------------------------------------


@router.post("/cases", status_code=201)
def create_case(payload: CreateCaseRequest, settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    """新建工作区空白案例（仅写 ``output/workspaces/<case_id>/``，整包过契约门禁后原子落盘）。"""
    validate_identifier(payload.caseId, "caseId")
    if _readonly_sources(settings, payload.caseId) or (settings.workspaces_dir / payload.caseId).exists():
        raise ApiError(409, "CASE_ALREADY_EXISTS", f"案例编号已存在：{payload.caseId}")

    try:
        case_dir = create_workspace_case(
            settings.workspaces_dir,
            case_id=payload.caseId,
            case_name=payload.caseName,
            floor_width_m=payload.floorWidthM,
            floor_length_m=payload.floorLengthM,
            evaluation_period=payload.evaluationPeriod,
            period_work_hours=payload.periodWorkHours,
            periods_per_year=payload.periodsPerYear,
            target_utilization=payload.targetUtilization,
            data_origin=payload.dataOrigin,
            description=payload.description,
            include_default_equipment=payload.includeDefaultEquipment,
            include_perimeter_aisle=payload.includePerimeterAisle,
            include_default_peak_assumption=payload.includeDefaultPeakAssumption,
        )
    except ValueError as exc:
        raise ApiError(400, "INVALID_PARAMETER", str(exc)) from exc
    except CaseConflictError as exc:
        raise ApiError(409, "CASE_ALREADY_EXISTS", str(exc)) from exc

    meta = read_yaml(case_dir / "case.yaml")
    scenarios_dir = case_dir / "scenarios"
    scenario_ids = sorted(p.name for p in scenarios_dir.iterdir() if p.is_dir()) if scenarios_dir.is_dir() else []
    return {
        "caseId": payload.caseId,
        "caseName": str(meta.get("caseName") or payload.caseName),
        "source": SOURCE_WORKSPACE,
        "isReadOnly": False,
        "hasWorkspace": True,
        "scenarioCount": len(scenario_ids),
        "scenarioIds": scenario_ids,
        "floorWidthM": meta.get("floorWidthM"),
        "floorLengthM": meta.get("floorLengthM"),
        "evaluationPeriod": meta.get("evaluationPeriod"),
        "dataOrigin": meta.get("dataOrigin"),
    }


# ---------------------------------------------------------------------------
# #29 下载标准化 6 页签 Excel 模板
# ---------------------------------------------------------------------------


@router.get("/templates/excel")
def download_excel_template(withSamples: bool = Query(default=True)) -> Response:
    """返回 ``.xlsx`` 二进制流（默认附带示例行，可用 ``?withSamples=false`` 取空表）。"""
    data = export_template_bytes(with_samples=withSamples)
    return Response(
        content=data,
        media_type=XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": 'attachment; filename="layout-import-template.xlsx"'},
    )


# ---------------------------------------------------------------------------
# #30 Excel 两阶段预检 / 原子导入
# ---------------------------------------------------------------------------


@router.post("/cases/import/excel")
async def import_excel_cases(
    file: UploadFile = File(...),
    dryRun: bool = Form(default=True),
    mode: str = Form(default="create_case"),
    targetCaseId: str | None = Form(default=None),
    ignoreSampleRows: bool = Form(default=False),
    authorityStatusDefault: str = Form(default="candidate_not_approved"),
    previewToken: str | None = Form(default=None),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Excel 两阶段导入：``dryRun=true`` 零落盘返回逐行中文问题清单，通过后原子落盘并返回回执摘要。

    阶段 7A-2b：``mode=update_anchors`` + ``dryRun=false`` 为**全案配置替换事务**，必须携带
    ``previewToken``（预检返回）；提交在目标案例目录共享写锁内重算完整目录清单摘要并比对令牌，
    失配即 ``409 PREVIEW_STALE``（零写盘、零建库）；企图切换整案评价周期即
    ``422 PERIOD_SWITCH_NOT_ALLOWED_IN_EXCEL_UPDATE``（零写盘）。
    """
    _guard_update_target(settings, mode, targetCaseId)
    data = await file.read()
    try:
        result = import_excel(
            data,
            filename=file.filename or "",
            workspaces_dir=settings.workspaces_dir,
            dry_run=dryRun,
            mode=mode,
            target_case_id=targetCaseId,
            ignore_sample_rows=ignoreSampleRows,
            authority_status_default=authorityStatusDefault,
            reserved_case_ids=_reserved_case_ids(settings),
            preview_token=previewToken,
        )
    except PreviewTokenRequiredError as exc:
        raise ApiError(422, "PREVIEW_TOKEN_REQUIRED", str(exc)) from exc
    except PreviewStaleError as exc:
        raise ApiError(409, "PREVIEW_STALE", str(exc)) from exc
    except PeriodSwitchNotAllowedError as exc:
        raise ApiError(422, "PERIOD_SWITCH_NOT_ALLOWED_IN_EXCEL_UPDATE", str(exc)) from exc
    except WorkspaceIntegrityError as exc:
        raise ApiError(409, "WORKSPACE_INTEGRITY_ERROR", str(exc)) from exc
    except ExcelImportError as exc:
        raise _file_error(exc) from exc
    except CaseConflictError as exc:
        raise ApiError(409, "CASE_ALREADY_EXISTS", str(exc)) from exc
    return _import_response(result, dry_run=dryRun, mode=mode)


# ---------------------------------------------------------------------------
# #31 CDM_UNS 静态快照两阶段预检 / 原子导入
# ---------------------------------------------------------------------------


@router.post("/cases/import/cdm-uns")
async def import_cdm_uns_cases(request: Request, settings: Settings = Depends(get_settings)) -> Response:
    """`CDM_UNS` 静态快照导入（零网络、纯文件转换）；同时支持 ``multipart/form-data`` 与 JSON 体。"""
    content_type = request.headers.get("content-type", "").lower()
    floor_width_m: float | None = None
    floor_length_m: float | None = None
    target_case_id: str | None = None
    mode = "create_case"
    dry_run = True

    if "application/json" in content_type:
        try:
            payload = await request.json()
        except ValueError as exc:  # 非法 JSON 体一律 400，不得落到兜底 500
            raise ApiError(400, "INVALID_SNAPSHOT", f"JSON 请求体无法解析：{exc}") from exc
        if not isinstance(payload, dict):
            raise ApiError(400, "INVALID_SNAPSHOT", "JSON 请求体必须是对象。")
        if "snapshot" in payload:
            data: Any = payload["snapshot"]
        else:
            data = {key: value for key, value in payload.items() if key not in CONTROL_KEYS}
        dry_run = _form_bool(payload.get("dryRun"), True)
        mode = str(payload.get("mode") or "create_case")
        target_case_id = str(payload.get("targetCaseId") or "") or None
        floor_width_m = _form_float(payload.get("floorWidthM"), "floorWidthM")
        floor_length_m = _form_float(payload.get("floorLengthM"), "floorLengthM")
    else:
        try:
            form = await request.form()
        except Exception as exc:  # noqa: BLE001 - starlette 抛多种解析异常，统一按非法请求体处理
            raise ApiError(400, "INVALID_SNAPSHOT", f"请求体无法解析为表单：{type(exc).__name__}") from exc
        upload = form.get("file") or form.get("snapshot")
        if upload is None:
            raise ApiError(400, "INVALID_SNAPSHOT", "缺少 file 或 snapshot 字段。")
        data = await upload.read() if hasattr(upload, "read") else str(upload)
        dry_run = _form_bool(form.get("dryRun"), True)
        mode = str(form.get("mode") or "create_case")
        target_case_id = str(form.get("targetCaseId") or "") or None
        floor_width_m = _form_float(form.get("floorWidthM"), "floorWidthM")
        floor_length_m = _form_float(form.get("floorLengthM"), "floorLengthM")

    _guard_update_target(settings, mode, target_case_id)
    try:
        result = import_snapshot(
            data,
            workspaces_dir=settings.workspaces_dir,
            dry_run=dry_run,
            mode=mode,
            target_case_id=target_case_id,
            floor_width_m=floor_width_m,
            floor_length_m=floor_length_m,
            reserved_case_ids=_reserved_case_ids(settings),
        )
    except CdmUnsError as exc:
        raise _file_error(exc) from exc
    except CaseConflictError as exc:
        raise ApiError(409, "CASE_ALREADY_EXISTS", str(exc)) from exc
    return _import_response(result, dry_run=dry_run, mode=mode)


# ---------------------------------------------------------------------------
# #32 上传工作区案例底图
# ---------------------------------------------------------------------------


@router.post(
    "/cases/{case_id}/assets/floorplan",
    status_code=201,
    # 阶段 7A-2b：底图写入 assets/ 属工作区写入口，全程持有同一把案例目录写锁
    dependencies=[Depends(workspace_write_lock)],
)
async def upload_floorplan(
    case_id: str,
    file: UploadFile = File(...),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """上传底图（PNG/JPEG/WebP，≤ 10 MB，边长 ≤ 8192 px）；Pillow 真实图像头解码，拒绝伪装文件。"""
    case_dir = _writable_case_dir(settings, case_id)
    data = await file.read()
    if len(data) > MAX_ASSET_BYTES:
        raise ApiError(
            413,
            "FILE_TOO_LARGE",
            f"底图大小 {len(data)} 字节超过上限 {MAX_ASSET_BYTES} 字节（10 MB）。",
        )

    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in ASSET_FORMATS:
        raise ApiError(
            400,
            "INVALID_IMAGE",
            f"仅支持 PNG/JPEG/WebP 底图，收到扩展名：{suffix or '无'}。",
        )

    try:
        with Image.open(io.BytesIO(data)) as probe:
            probe.verify()
        with Image.open(io.BytesIO(data)) as image:
            image_format = str(image.format or "").upper()
            width, height = image.size
    except Exception as exc:  # noqa: BLE001 - Pillow 抛多种解码异常，统一按非法图片处理
        raise ApiError(400, "INVALID_IMAGE", f"底图无法解码或已损坏：{type(exc).__name__}") from exc

    if image_format != ASSET_FORMATS[suffix]:
        raise ApiError(
            400,
            "INVALID_IMAGE",
            f"文件实际格式（{image_format or '未知'}）与扩展名（{suffix}）不一致，疑似伪装文件。",
        )
    if width > MAX_ASSET_EDGE_PX or height > MAX_ASSET_EDGE_PX:
        raise ApiError(
            400,
            "INVALID_IMAGE",
            f"底图边长 {width}×{height} px 超过上限 {MAX_ASSET_EDGE_PX} px。",
        )

    filename = f"floorplan_{hashlib.sha256(data).hexdigest()[:8]}{suffix}"
    assets_dir = case_dir / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    (assets_dir / filename).write_bytes(data)
    return {
        "filename": filename,
        "url": f"/api/cases/{case_id}/assets/{filename}",
        "widthPx": width,
        "heightPx": height,
        "sizeBytes": len(data),
    }


# ---------------------------------------------------------------------------
# #33 读取案例底图资源
# ---------------------------------------------------------------------------


@router.get("/cases/{case_id}/assets/{filename}")
def read_floorplan(case_id: str, filename: str, settings: Settings = Depends(get_settings)) -> FileResponse:
    """读取底图：正则 + ``resolve()`` 双重防路径穿越，仅允许 png/jpg/jpeg/webp。"""
    validate_identifier(case_id, "case_id")
    if not ASSET_FILENAME_PATTERN.fullmatch(filename or ""):
        raise ApiError(
            400,
            "INVALID_PATH_PARAM",
            f"filename 仅允许安全字符与 png/jpg/jpeg/webp 后缀，收到：{filename!r}",
        )
    assets_dir = (settings.workspaces_dir / case_id / "assets").resolve()
    if not assets_dir.is_dir():
        raise ApiError(404, "ASSET_NOT_FOUND", f"案例 {case_id} 没有底图资源。")
    target = (assets_dir / filename).resolve()
    if assets_dir not in target.parents:
        raise ApiError(400, "INVALID_PATH_PARAM", f"filename 越出案例 assets 目录：{filename!r}")
    if not target.is_file():
        raise ApiError(404, "ASSET_NOT_FOUND", f"底图不存在：{filename}")
    return FileResponse(target, media_type=ASSET_MEDIA_TYPES[target.suffix.lower()])


# ---------------------------------------------------------------------------
# #34 删除工作区自建案例
# ---------------------------------------------------------------------------


@router.delete(
    "/cases/{case_id}",
    # 阶段 7A-2b：整目录删除与更新事务互斥（避免删到一半被替换 / 替换到一半被删）
    dependencies=[Depends(workspace_write_lock)],
)
def delete_case(case_id: str, settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    """删除仅存在于 ``output/workspaces/`` 的自建案例（含 ``assets/`` 临时底图）；基准/示例一律 ``403``。"""
    case_dir = _writable_case_dir(settings, case_id)
    shutil.rmtree(case_dir)
    return {"caseId": case_id, "deleted": True}


__all__ = ["router"]
