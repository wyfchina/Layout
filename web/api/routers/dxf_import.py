"""阶段 4C-1 新增接口（#38–#40）：DXF 矢量直读导入、导入资产读取与映射配置列表。

安全与边界（设计 ``docs/stage4c-cad-dxf-import-design.md`` v0.2 §7）：

- ``#38 POST /api/cases/{case_id}/scenarios/{scenario_id}/import/dxf``：
  ``multipart/form-data``（``file`` / ``dryRun=true`` / ``mapping?`` / ``newScenarioId?`` / ``scenarioName?``）。
  未传 ``mapping`` → ``200`` 图层清单（``mode="layers"``，严格零写盘）；
  传入 ``mapping`` 且 ``dryRun=true`` → ``200`` 预检（``mode="preview"``，严格零写盘）；
  ``dryRun=false`` 且 ``errorCount = 0`` → ``201`` 落盘未批准候选草稿（只写
  ``output/workspaces/<case_id>/``，永不覆写只读基准）。
  缺 ``ezdxf`` → ``503 DXF_ENGINE_UNAVAILABLE``；非法映射 JSON → ``400 INVALID_PARAMETER``；
  ``.dwg`` → ``400 INVALID_FILE``（附中文另存为指引）；超 20 MB → ``413 FILE_TOO_LARGE``；
  模型空间实体 > 50,000 → ``422 ENTITY_LIMIT_EXCEEDED``；预检有 error → ``422 IMPORT_VALIDATION_FAILED``；
  重名 → ``409 SCENARIO_ALREADY_EXISTS``。
- ``#39 GET /api/cases/{case_id}/assets/dxf/{filename}``：白名单正则 + ``resolve()`` 越界校验，
  非法 ``400``、缺失 ``404``；只读 ``dxf_*.dxf`` / ``dxf_mapping_*.json`` / ``dxf_floorplan_*.png``。
- ``#40 GET /api/cases/{case_id}/import/dxf/mappings``：列示工作区 ``assets/dxf_mapping_*.json``，
  目录不存在返回 ``{"mappings": []}``。

本模块**不修改** ``#33 GET /api/cases/{case_id}/assets/{filename}``（既有底图读取接口）。
"""

from __future__ import annotations

import json
import re
from typing import Any

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import FileResponse, JSONResponse

from engine.contracts import sha256_bytes
from engine.parsers.case_builder import CaseConflictError
from engine.parsers.dxf_importer import DxfImportError, import_dxf, probe_dxf
from web.api.deps import (
    ApiError,
    Settings,
    get_settings,
    now_iso,
    resolve_case,
    resolve_scenario,
    validate_identifier,
    workspace_write_lock,
)

router = APIRouter(prefix="/api", tags=["dxf-import"])

#: 导入资产文件名白名单（**禁用用户原始文件名**，落盘名由内容指纹生成）
DXF_ASSET_PATTERN = re.compile(r"^dxf_(?:mapping_|floorplan_)?[0-9a-f]{8}\.(?:dxf|json|png)$")
DXF_ASSET_MEDIA_TYPES: dict[str, str] = {
    ".dxf": "application/dxf",
    ".json": "application/json",
    ".png": "image/png",
}


def _issues_from(exc: DxfImportError) -> list[dict[str, str]]:
    """把 ``DxfImportError.details`` 规整为统一 ``issues`` 列表。"""
    issues: list[dict[str, str]] = []
    for item in exc.details:
        if isinstance(item, dict):
            issues.append({str(key): str(value) for key, value in item.items()})
        else:
            issues.append({"code": exc.code, "message": str(item)})
    return issues


# ---------------------------------------------------------------------------
# #38 DXF 矢量直读导入（两阶段：预检零写盘 / 落盘未批准草稿）
# ---------------------------------------------------------------------------


@router.post(
    "/cases/{case_id}/scenarios/{scenario_id}/import/dxf",
    # 阶段 7A-2b：DXF 导入落盘属工作区写入口，全程持有同一把案例目录写锁
    dependencies=[Depends(workspace_write_lock)],
)
async def import_dxf_scenario(
    case_id: str,
    scenario_id: str,
    file: UploadFile = File(...),
    dryRun: bool = Form(default=True),
    mapping: str | None = Form(default=None),
    newScenarioId: str | None = Form(default=None),
    scenarioName: str | None = Form(default=None),
    settings: Settings = Depends(get_settings),
) -> JSONResponse:
    """导入 DXF：未传 ``mapping`` 返回图层清单；传入后预检（``dryRun=true``）或落盘未批准草稿。"""
    probe = probe_dxf()
    if not probe.get("available"):
        raise ApiError(
            503,
            "DXF_ENGINE_UNAVAILABLE",
            "本机未安装 DXF 解析依赖 ezdxf，请先执行 pip install 'ezdxf>=1.3'（或 pip install '.[cad]'）。",
        )

    locator = resolve_case(settings, case_id)
    ref = resolve_scenario(locator, scenario_id)
    if newScenarioId is not None:
        validate_identifier(newScenarioId, "newScenarioId")

    parsed_mapping: Any = None
    if mapping is not None and mapping.strip():
        try:
            parsed_mapping = json.loads(mapping)
        except (TypeError, ValueError) as exc:
            raise ApiError(400, "INVALID_PARAMETER", f"mapping 不是合法的 JSON：{exc}") from exc
        if not isinstance(parsed_mapping, dict):
            raise ApiError(400, "INVALID_PARAMETER", "mapping 必须是 JSON 对象。")

    payload = await file.read()
    try:
        result = import_dxf(
            ref.package,
            ref.scenario,
            payload,
            filename=file.filename or "upload.dxf",
            mapping=parsed_mapping,
            dry_run=bool(dryRun),
            new_scenario_id=newScenarioId,
            scenario_name=scenarioName,
            workspaces_dir=settings.workspaces_dir,
            computed_at=now_iso(),
        )
    except DxfImportError as exc:
        raise ApiError(exc.status_code, exc.code, exc.message, _issues_from(exc)) from exc
    except CaseConflictError as exc:
        raise ApiError(409, "SCENARIO_ALREADY_EXISTS", str(exc)) from exc

    persisted = not bool(dryRun) and result.get("mode") == "preview"
    return JSONResponse(status_code=201 if persisted else 200, content=result)


# ---------------------------------------------------------------------------
# #39 读取 DXF 导入资产（DXF / 映射配置 / 可选底图）
# ---------------------------------------------------------------------------


@router.get("/cases/{case_id}/assets/dxf/{filename}")
def read_dxf_asset(case_id: str, filename: str, settings: Settings = Depends(get_settings)) -> FileResponse:
    """读取导入资产：白名单正则 + ``resolve()`` 双重防路径穿越（非法 ``400``、缺失 ``404``）。"""
    validate_identifier(case_id, "case_id")
    if not DXF_ASSET_PATTERN.fullmatch(filename or ""):
        raise ApiError(
            400,
            "INVALID_PATH_PARAM",
            "filename 仅允许 dxf_<sha8>.dxf / dxf_mapping_<sha8>.json / dxf_floorplan_<sha8>.png，"
            f"收到：{filename!r}",
        )
    assets_dir = (settings.workspaces_dir / case_id / "assets").resolve()
    if not assets_dir.is_dir():
        raise ApiError(404, "ASSET_NOT_FOUND", f"案例 {case_id} 没有 DXF 导入资产。")
    target = (assets_dir / filename).resolve()
    if assets_dir not in target.parents:
        raise ApiError(400, "INVALID_PATH_PARAM", f"filename 越出案例 assets 目录：{filename!r}")
    if not target.is_file():
        raise ApiError(404, "ASSET_NOT_FOUND", f"DXF 导入资产不存在：{filename}")
    return FileResponse(target, media_type=DXF_ASSET_MEDIA_TYPES[target.suffix.lower()])


# ---------------------------------------------------------------------------
# #40 列示已保存的 DXF 映射配置
# ---------------------------------------------------------------------------


@router.get("/cases/{case_id}/import/dxf/mappings")
def list_dxf_mappings(case_id: str, settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    """列示工作区 ``assets/dxf_mapping_*.json``（目录不存在返回空列表）。"""
    validate_identifier(case_id, "case_id")
    assets_dir = settings.workspaces_dir / case_id / "assets"
    mappings: list[dict[str, Any]] = []
    if assets_dir.is_dir():
        for path in sorted(assets_dir.glob("dxf_mapping_*.json")):
            data = path.read_bytes()
            try:
                doc = json.loads(data.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                doc = {}
            if not isinstance(doc, dict):
                doc = {}
            mappings.append(
                {
                    "filename": path.name,
                    "url": f"/api/cases/{case_id}/assets/dxf/{path.name}",
                    "sourceDxfSha256": doc.get("sourceDxfSha256"),
                    "createdAt": doc.get("createdAt"),
                    "layerCount": doc.get("layerCount"),
                    "sha256": sha256_bytes(data),
                    "sizeBytes": len(data),
                    "mapping": doc.get("mapping"),
                }
            )
    return {"caseId": case_id, "mappings": mappings}


__all__ = ["DXF_ASSET_PATTERN", "router"]
