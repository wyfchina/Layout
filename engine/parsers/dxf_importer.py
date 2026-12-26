"""DXF 矢量直读与图层语义映射（阶段 4C-1）。

严格按 ``docs/stage4c-cad-dxf-import-design.md``（v0.2）§2.2、§4、§5、§6、§7、§8 实施：

- **可选依赖**：模块导入期**不**引入 ``ezdxf``，:func:`probe_dxf` 与读取函数在函数体内动态导入；
  缺包时 ``probe_dxf()`` 返回 ``EZDXF_NOT_INSTALLED``，``#38`` 返回 ``503 DXF_ENGINE_UNAVAILABLE``；
- **文件门禁**：仅 ``.dxf``（``.dwg`` 附中文另存为指引）、``≤ 20 MB``、模型空间实体 ``≤ 50,000``；
- **只读模型空间**：图纸空间实体只计入「已忽略」；
- **模式 1（未传 mapping）**：返回 ``mode="layers"`` 图层清单，**严格零写盘**；
- **模式 2（传入 mapping）**：刚体保真变换（比例唯一由 ``unit`` 决定）+ 语义映射 +
  走廊 planar noding（``1e-3 m``）+ 圆柱正 12 边形 + 显式单线墙偏置 + 圆弧近似/拒绝 +
  块嵌套与 XREF 校验 + 可选 ``Pillow`` 精确两点标尺底图；
- **两阶段**：``dry_run=True`` 严格零写盘（含 DXF、映射 JSON 与底图 PNG）；
  ``dry_run=False`` 仅在 ``errorCount = 0`` 时落盘**未批准候选草稿**，
  落盘前后均执行 ``validate_view(..., "layout_2d")`` 与 ``evaluate_scenario()``；
- **冻结契约零私有字段**：DXF 专属信息只写 ``scenario.yaml`` 与工作区 ``assets/``。

确定性：同一 DXF + 同一映射表 → 图层统计、生成 ID、几何坐标、打断路口数完全一致。
"""

from __future__ import annotations

import copy
import hashlib
import io
import json
import math
import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from engine.contracts import sha256_bytes, validate_view
from engine.parsers.case_builder import CaseConflictError
from engine.parsers.case_loader import CasePackage, ScenarioPackage, load_case
from engine.solvers import geometry as geo
from engine.solvers.evaluator import evaluate_scenario
from engine.solvers.optimizer import layout_hash_bytes

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

#: 上传大小上限（20 MB）
MAX_DXF_BYTES = 20 * 1024 * 1024
#: 模型空间实体数上限
MAX_MODELSPACE_ENTITIES = 50_000
#: 允许的扩展名
ALLOWED_SUFFIX = ".dxf"

#: 单位 → 米换算系数（比例唯一由 ``unit`` 决定，绝不拉伸 CAD 坐标）
UNIT_SCALE: dict[str, float] = {"mm": 0.001, "cm": 0.01, "m": 1.0, "inch": 0.0254}

#: 图层语义角色
LAYER_ROLES: tuple[str, ...] = (
    "floor_boundary",
    "obstacle",
    "aisle",
    "station_hint",
    "label_hint",
    "ignore",
)
OBSTACLE_TYPES: tuple[str, ...] = (
    "wall",
    "column",
    "no_go_zone",
    "safety_barrier",
    "cleanroom_wall",
)
TRANSPORT_MODES: tuple[str, ...] = (
    "manual_cart",
    "pallet_jack",
    "forklift",
    "agv",
    "conveyor",
    "crane",
    "pedestrian",
)
NODE_TYPES: tuple[str, ...] = ("intersection", "door", "dock_access", "elevator", "waypoint")
ARC_POLICIES: tuple[str, ...] = ("approximate", "reject")
MERGE_POLICIES: tuple[str, ...] = ("replace_mapped",)

#: 走廊求交打断容差（1 mm）
NODING_TOL = 1e-3
#: 闭合判定容差（首尾点距离）
CLOSE_TOL = 1e-6
#: 退化多边形面积下限（m²）
MIN_POLYGON_AREA = 1e-4
#: 圆弧离散弦高容差（1 cm）
ARC_CHORD_TOL = 0.01
#: 单段圆弧最大离散段数（防御性上限）
ARC_MAX_SEGMENTS = 1024
#: 圆柱离散顶点数（正 12 边形，首点 0°、逆时针）
CIRCLE_SEGMENTS = 12
#: 块参照最大允许嵌套深度
MAX_BLOCK_DEPTH = 3
#: 底图最长边像素上限与边距比例
FLOORPLAN_MAX_EDGE_PX = 2400
FLOORPLAN_MARGIN_RATIO = 0.02
#: 工位候选提示的就近文字匹配半径（m）
LABEL_MATCH_RADIUS_M = 3.0

#: 落盘情景 ID 规则（与 ``web/api/deps.py`` 的 ``ID_PATTERN`` 一致）
_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
_SLUG_ALLOWED = re.compile(r"^[a-zA-Z0-9_-]+$")

#: 草稿强制标记（与 ``web/api/routers/scenarios.py``、4B ``#37`` 保持一致）
DRAFT_AUTHORITY = "candidate_not_approved"
DRAFT_TEMPORAL = "projected_suggestion"
DRAFT_DATA_ORIGIN = "simulation"
IMPORT_SOURCE = "dxf"

#: ``.dwg`` 拒收时的中文指引
DWG_GUIDANCE = (
    "本平台首期不直读 DWG 二进制格式。请在 AutoCAD / 浩辰 CAD / 中望 CAD 中"
    "「另存为 → DXF（2010 或 2018，ASCII 文本格式）」后重新上传。"
)
#: 无法解析时的中文指引
PARSE_GUIDANCE = "文件无法按 DXF 解析，请在 AutoCAD / 浩辰 CAD / 中望 CAD 中另存为 DXF 2010/2018 ASCII 后重试。"
#: 缺 ``ezdxf`` 时的中文安装指引
ENGINE_GUIDANCE = "本机未安装 DXF 解析依赖 ezdxf，请先执行 pip install 'ezdxf>=1.3'（或 pip install '.[cad]'）。"

Point = tuple[float, float]


class DxfImportError(Exception):
    """DXF 导入期的结构化错误（``status_code`` 供接口层映射 HTTP 状态码）。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int = 422,
        details: list[Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = int(status_code)
        self.details = details or []


# ---------------------------------------------------------------------------
# 可选依赖与能力探测
# ---------------------------------------------------------------------------


def _import_ezdxf() -> Any:
    """动态导入 ``ezdxf``（缺包时抛 ``ImportError``）。"""
    import ezdxf  # noqa: PLC0415 - 必须动态导入，禁止成为强依赖

    return ezdxf


def probe_dxf() -> dict[str, Any]:
    """探测本机 DXF 解析能力，返回 ``{available, version, reason}``。"""
    try:
        ezdxf = _import_ezdxf()
    except Exception:  # noqa: BLE001 - 缺包或导入期异常一律按未安装处理
        return {"available": False, "version": None, "reason": "EZDXF_NOT_INSTALLED"}
    version = str(getattr(ezdxf, "__version__", "") or "") or None
    return {"available": True, "version": version, "reason": None}


# ---------------------------------------------------------------------------
# 通用小工具
# ---------------------------------------------------------------------------


def _issue(
    code: str,
    severity: str,
    message: str,
    *,
    layer: str = "",
    handle: str = "",
    column: str = "",
) -> dict[str, str]:
    """统一问题条目：``code / severity / layer / handle / column / message``。"""
    return {
        "code": code,
        "severity": severity,
        "layer": layer,
        "handle": handle,
        "column": column,
        "message": message,
    }


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _round(value: float, digits: int = 9) -> float:
    """坐标与长度的统一舍入（保证序列化后逐位确定）。"""
    return round(float(value), digits)


def _slug(layer_name: str) -> str:
    """图层名 → ID 前缀：纯安全字符直接使用，否则回退稳定短哈希 ``l-<sha6>``。"""
    name = str(layer_name)
    if name and _SLUG_ALLOWED.fullmatch(name):
        return name[:56]
    return f"l-{hashlib.sha256(name.encode('utf-8')).hexdigest()[:6]}"


def _dedupe_points(points: list[Point], tol: float = CLOSE_TOL) -> list[Point]:
    """合并相邻重复点（``tol`` 容差）。"""
    result: list[Point] = []
    for point in points:
        if result and math.dist(result[-1], point) <= tol:
            continue
        result.append(point)
    if len(result) > 1 and math.dist(result[0], result[-1]) <= tol:
        result.pop()
    return result


def _dump_json_bytes(payload: Any) -> bytes:
    """统一序列化（与 ``web.api.deps.dump_json_bytes`` / ``optimizer.layout_hash_bytes`` 一致）。"""
    return json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")


def _write_bytes_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# 文件门禁与文档读取
# ---------------------------------------------------------------------------


def _check_file(payload: bytes, filename: str) -> None:
    suffix = Path(str(filename or "")).suffix.lower()
    if suffix == ".dwg":
        raise DxfImportError(
            "INVALID_FILE",
            f"收到 .dwg 文件（{filename}）。{DWG_GUIDANCE}",
            status_code=400,
        )
    if suffix != ALLOWED_SUFFIX:
        raise DxfImportError(
            "INVALID_FILE",
            f"仅支持上传 .dxf 文件，收到：{filename or '（无文件名）'}。{DWG_GUIDANCE}",
            status_code=400,
        )
    if len(payload) > MAX_DXF_BYTES:
        raise DxfImportError(
            "FILE_TOO_LARGE",
            f"DXF 大小 {len(payload)} 字节超过上限 {MAX_DXF_BYTES} 字节（20 MB）。",
            status_code=413,
        )


def _read_document(payload: bytes) -> Any:
    try:
        ezdxf = _import_ezdxf()
    except Exception as exc:  # noqa: BLE001 - 缺包一律 503，不影响平台其余功能
        raise DxfImportError(
            "DXF_ENGINE_UNAVAILABLE",
            f"{ENGINE_GUIDANCE}",
            status_code=503,
        ) from exc
    if payload[:18].lower().startswith(b"autocad binary dxf"):
        raise DxfImportError(
            "INVALID_FILE",
            f"检测到二进制 DXF。{PARSE_GUIDANCE}",
            status_code=400,
        )
    # 解码顺序：utf-8-sig（兼容 UTF-8 BOM）→ gb18030（兼容 Windows 中文 AutoCAD / 浩辰 / 中望
    # 导出的 ANSI_936 中文图层）→ cp1252 兜底（errors="replace"，保证不因编码直接拒收）。
    text: str | None = None
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            text = payload.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = payload.decode("cp1252", errors="replace")
    # ezdxf.read 对 CRLF 换行会把 ASCII DXF 误判为 AC1009（R12）且模型空间为空，
    # 因此在解析前统一为 LF。
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    try:
        return ezdxf.read(io.StringIO(text))
    except Exception as exc:  # noqa: BLE001 - ezdxf 抛多种解析异常，统一转结构化错误
        raise DxfImportError(
            "INVALID_FILE",
            f"{PARSE_GUIDANCE}（解析失败：{type(exc).__name__}）",
            status_code=400,
        ) from exc


# ---------------------------------------------------------------------------
# 文档扫描（图层统计 / 单位 / 块提示）
# ---------------------------------------------------------------------------


@dataclass
class _LayerScan:
    layer: str
    entity_count: int = 0
    by_type: dict[str, int] = field(default_factory=dict)
    closed_count: int = 0
    circle_count: int = 0
    arc_count: int = 0
    block_names: set[str] = field(default_factory=set)
    bbox: list[float] | None = None
    paperspace_entity_count: int = 0

    def add_point(self, x: float, y: float) -> None:
        if self.bbox is None:
            self.bbox = [x, y, x, y]
            return
        self.bbox[0] = min(self.bbox[0], x)
        self.bbox[1] = min(self.bbox[1], y)
        self.bbox[2] = max(self.bbox[2], x)
        self.bbox[3] = max(self.bbox[3], y)

    def to_dict(self) -> dict[str, Any]:
        return {
            "layer": self.layer,
            "entityCount": self.entity_count,
            "byType": dict(sorted(self.by_type.items())),
            "closedCount": self.closed_count,
            "circleCount": self.circle_count,
            "arcCount": self.arc_count,
            "blockNames": sorted(self.block_names),
            "bbox": [round(v, 6) for v in self.bbox] if self.bbox else None,
            "paperspaceEntityCount": self.paperspace_entity_count,
        }


@dataclass
class _Scan:
    doc: Any
    entities_by_layer: dict[str, list[Any]]
    layer_scans: dict[str, _LayerScan]
    modelspace_entity_count: int
    paperspace_entity_count: int
    insunits: int | None
    insunits_name: str
    block_hints: list[dict[str, Any]]
    has_nonzero_z: bool


def _insunits_name(code: int | None) -> str:
    """``$INSUNITS`` 代码 → 中文/英文单位名（0 或缺失一律「未指定」，绝不默认）。"""
    if code is None or code == 0:
        return "未指定"
    try:
        from ezdxf import units  # noqa: PLC0415 - 动态导入

        return str(units.unit_name(code))
    except Exception:  # noqa: BLE001 - 名称回显失败不影响解析
        return f"代码 {code}"


def _entity_points_for_bbox(entity: Any) -> list[Point]:
    """粗略取实体控制点（仅用于图层包围盒统计，DXF 原始单位）。"""
    dtype = entity.dxftype()
    try:
        if dtype == "LINE":
            start, end = entity.dxf.start, entity.dxf.end
            return [(float(start.x), float(start.y)), (float(end.x), float(end.y))]
        if dtype == "LWPOLYLINE":
            return [(float(p[0]), float(p[1])) for p in entity.get_points("xy")]
        if dtype == "POLYLINE":
            return [(float(v.dxf.location.x), float(v.dxf.location.y)) for v in entity.vertices]
        if dtype in ("CIRCLE", "ARC"):
            center, radius = entity.dxf.center, float(entity.dxf.radius)
            return [
                (float(center.x) - radius, float(center.y) - radius),
                (float(center.x) + radius, float(center.y) + radius),
            ]
        if dtype == "INSERT":
            insert = entity.dxf.insert
            return [(float(insert.x), float(insert.y))]
        if dtype in ("TEXT", "MTEXT"):
            insert = entity.dxf.insert
            return [(float(insert.x), float(insert.y))]
    except Exception:  # noqa: BLE001 - 统计用途，异常实体跳过
        return []
    return []


def _has_nonzero_z(entity: Any) -> bool:
    try:
        dtype = entity.dxftype()
        if dtype == "LINE":
            return abs(float(entity.dxf.start.z)) > 1e-9 or abs(float(entity.dxf.end.z)) > 1e-9
        if dtype in ("CIRCLE", "ARC", "INSERT", "TEXT", "MTEXT"):
            return abs(float(entity.dxf.center.z if dtype in ("CIRCLE", "ARC") else entity.dxf.insert.z)) > 1e-9
    except Exception:  # noqa: BLE001 - 提示用途，异常实体忽略
        return False
    return False


def _scan_document(doc: Any) -> _Scan:
    entities_by_layer: dict[str, list[Any]] = {}
    layer_scans: dict[str, _LayerScan] = {}
    block_hints: list[dict[str, Any]] = []
    has_nonzero_z = False

    modelspace = doc.modelspace()
    modelspace_entity_count = 0
    for entity in modelspace:
        modelspace_entity_count += 1
        layer = str(entity.dxf.layer)
        entities_by_layer.setdefault(layer, []).append(entity)
        scan = layer_scans.setdefault(layer, _LayerScan(layer=layer))
        dtype = entity.dxftype()
        scan.entity_count += 1
        scan.by_type[dtype] = scan.by_type.get(dtype, 0) + 1
        if dtype == "CIRCLE":
            scan.circle_count += 1
        if dtype == "ARC":
            scan.arc_count += 1
        if dtype in ("LWPOLYLINE", "POLYLINE"):
            try:
                closed = bool(entity.closed) if dtype == "LWPOLYLINE" else bool(entity.is_closed)
            except Exception:  # noqa: BLE001 - 异常实体按未闭合统计
                closed = False
            if closed:
                scan.closed_count += 1
        if dtype == "INSERT":
            try:
                name = str(entity.dxf.name)
                scan.block_names.add(name)
                insert = entity.dxf.insert
                block_hints.append(
                    {
                        "blockName": name,
                        "layer": layer,
                        "dxfX": _round(float(insert.x), 6),
                        "dxfY": _round(float(insert.y), 6),
                        "rotationDeg": _round(float(getattr(entity.dxf, "rotation", 0.0) or 0.0), 6),
                    }
                )
            except Exception:  # noqa: BLE001 - 提示用途，异常实体跳过
                pass
        for x, y in _entity_points_for_bbox(entity):
            scan.add_point(x, y)
        if _has_nonzero_z(entity):
            has_nonzero_z = True

    if modelspace_entity_count > MAX_MODELSPACE_ENTITIES:
        raise DxfImportError(
            "ENTITY_LIMIT_EXCEEDED",
            f"模型空间实体数 {modelspace_entity_count} 超过上限 {MAX_MODELSPACE_ENTITIES}，请精简图纸后重试。",
            status_code=422,
        )

    paperspace_entity_count = 0
    for layout in doc.layouts:
        if getattr(layout, "is_modelspace", False):
            continue
        for entity in layout:
            paperspace_entity_count += 1
            layer = str(entity.dxf.layer)
            scan = layer_scans.setdefault(layer, _LayerScan(layer=layer))
            scan.paperspace_entity_count += 1

    try:
        raw_units = doc.header.get("$INSUNITS", None)
    except Exception:  # noqa: BLE001 - 头部缺失按未指定处理
        raw_units = None
    insunits = int(raw_units) if isinstance(raw_units, (int, float)) and not isinstance(raw_units, bool) else None

    return _Scan(
        doc=doc,
        entities_by_layer=entities_by_layer,
        layer_scans=layer_scans,
        modelspace_entity_count=modelspace_entity_count,
        paperspace_entity_count=paperspace_entity_count,
        insunits=insunits,
        insunits_name=_insunits_name(insunits),
        block_hints=block_hints,
        has_nonzero_z=has_nonzero_z,
    )


# ---------------------------------------------------------------------------
# 映射表校验
# ---------------------------------------------------------------------------


@dataclass
class _LayerMapping:
    layer: str
    role: str
    obstacle_type: str | None = None
    blocks_routing: bool = True
    wall_thickness_m: float | None = None
    width_m: float | None = None
    allowed_modes: list[str] = field(default_factory=list)
    one_way: bool = False
    cost_multiplier: float = 1.0
    node_type: str | None = None
    height_limit_m: float | None = None
    slug: str = ""


@dataclass
class _Mapping:
    unit: str
    scale: float
    origin: dict[str, Any]
    scale_check: dict[str, float] | None
    layers: list[_LayerMapping]
    arc_policy: str
    merge_policy: str
    render_floorplan_png: bool
    saved_source_sha256: str | None = None


def _extract_mapping(mapping: Any) -> tuple[Any, str | None]:
    """支持直接上传映射表，或上传 ``#40`` 保存过的映射配置（含 ``mapping`` / ``sourceDxfSha256``）。"""
    if isinstance(mapping, dict) and isinstance(mapping.get("mapping"), dict):
        source = mapping.get("sourceDxfSha256")
        return mapping["mapping"], str(source) if isinstance(source, str) else None
    return mapping, None


def _validate_mapping(raw: Any) -> tuple[_Mapping | None, list[dict[str, str]]]:
    issues: list[dict[str, str]] = []
    if not isinstance(raw, dict):
        issues.append(_issue("MAPPING_INVALID", "error", "映射表必须是 JSON 对象。", column="mapping"))
        return None, issues

    unit = raw.get("unit")
    if unit is None or (isinstance(unit, str) and not unit.strip()):
        issues.append(
            _issue("UNIT_REQUIRED", "error", "必须显式指定图纸单位 unit（mm / cm / m / inch），系统绝不默认。", column="unit")
        )
        scale = 1.0
    elif not isinstance(unit, str) or unit not in UNIT_SCALE:
        issues.append(
            _issue(
                "UNIT_INVALID",
                "error",
                f"unit 仅支持 {sorted(UNIT_SCALE)}，收到：{unit!r}。",
                column="unit",
            )
        )
        scale = 1.0
    else:
        scale = UNIT_SCALE[unit]

    origin_raw = raw.get("origin")
    origin: dict[str, Any] = {}
    if not isinstance(origin_raw, dict):
        issues.append(_issue("ORIGIN_REQUIRED", "error", "必须提供刚体对齐基准点 origin。", column="origin"))
    else:
        label = origin_raw.get("label")
        if not isinstance(label, str) or not label.strip():
            issues.append(
                _issue("ORIGIN_LABEL_REQUIRED", "error", "origin.label（原点说明）必填且不能为空。", column="origin.label")
            )
        else:
            origin["label"] = label.strip()
        for key in ("dxfX", "dxfY", "worldX", "worldY"):
            value = origin_raw.get(key)
            if not _is_number(value):
                issues.append(
                    _issue("ORIGIN_COORDINATE_INVALID", "error", f"origin.{key} 必须是数字，收到：{value!r}。", column=f"origin.{key}")
                )
            else:
                origin[key] = float(value)
        rotation = origin_raw.get("rotationDeg", 0.0)
        if not _is_number(rotation) or not -360.0 <= float(rotation) <= 360.0:
            issues.append(
                _issue(
                    "ROTATION_INVALID",
                    "error",
                    f"origin.rotationDeg 必须是 [-360, 360] 内的数字，收到：{rotation!r}。",
                    column="origin.rotationDeg",
                )
            )
        else:
            origin["rotationDeg"] = float(rotation)

    scale_check_raw = raw.get("scaleCheck")
    scale_check: dict[str, float] | None = None
    if scale_check_raw is not None:
        if not isinstance(scale_check_raw, dict):
            issues.append(_issue("SCALE_CHECK_INVALID", "error", "scaleCheck 必须是对象。", column="scaleCheck"))
        else:
            values: dict[str, float] = {}
            for key in ("dxfX2", "dxfY2", "expectedDistanceM"):
                value = scale_check_raw.get(key)
                if not _is_number(value):
                    issues.append(
                        _issue(
                            "SCALE_CHECK_INVALID",
                            "error",
                            f"scaleCheck.{key} 必须是数字，收到：{value!r}。",
                            column=f"scaleCheck.{key}",
                        )
                    )
                else:
                    values[key] = float(value)
            if "expectedDistanceM" in values and values["expectedDistanceM"] <= 0:
                issues.append(
                    _issue(
                        "SCALE_CHECK_INVALID",
                        "error",
                        "scaleCheck.expectedDistanceM 必须大于 0。",
                        column="scaleCheck.expectedDistanceM",
                    )
                )
            if len(values) == 3:
                scale_check = values

    arc_policy = raw.get("arcPolicy", "approximate")
    if not isinstance(arc_policy, str) or arc_policy not in ARC_POLICIES:
        issues.append(
            _issue(
                "ARC_POLICY_INVALID",
                "error",
                f"arcPolicy 仅支持 {list(ARC_POLICIES)}，收到：{arc_policy!r}。",
                column="arcPolicy",
            )
        )
        arc_policy = "approximate"

    merge_policy = raw.get("mergePolicy", "replace_mapped")
    if not isinstance(merge_policy, str) or merge_policy not in MERGE_POLICIES:
        issues.append(
            _issue(
                "MERGE_POLICY_INVALID",
                "error",
                f"mergePolicy 仅支持 {list(MERGE_POLICIES)}，收到：{merge_policy!r}。",
                column="mergePolicy",
            )
        )
        merge_policy = "replace_mapped"

    render_flag = raw.get("renderFloorplanPng", False)
    if not isinstance(render_flag, bool):
        issues.append(
            _issue(
                "RENDER_FLAG_INVALID",
                "error",
                f"renderFloorplanPng 必须是布尔值，收到：{render_flag!r}。",
                column="renderFloorplanPng",
            )
        )
        render_flag = False

    layers_raw = raw.get("layers")
    layers: list[_LayerMapping] = []
    seen_layers: set[str] = set()
    if not isinstance(layers_raw, list) or not layers_raw:
        issues.append(_issue("LAYERS_REQUIRED", "error", "layers 必须是非空数组。", column="layers"))
    else:
        for index, entry in enumerate(layers_raw):
            column = f"layers[{index}]"
            if not isinstance(entry, dict):
                issues.append(_issue("LAYER_ENTRY_INVALID", "error", f"{column} 必须是对象。", column=column))
                continue
            layer_name = entry.get("layer")
            if not isinstance(layer_name, str) or not layer_name.strip():
                issues.append(_issue("LAYER_NAME_REQUIRED", "error", f"{column}.layer 必填。", column=f"{column}.layer"))
                continue
            role = entry.get("role")
            if not isinstance(role, str) or role not in LAYER_ROLES:
                issues.append(
                    _issue(
                        "ROLE_INVALID",
                        "error",
                        f"图层「{layer_name}」的 role 仅支持 {list(LAYER_ROLES)}，收到：{role!r}。",
                        layer=layer_name,
                        column=f"{column}.role",
                    )
                )
                continue
            if layer_name in seen_layers:
                issues.append(
                    _issue("LAYER_DUPLICATED", "error", f"图层「{layer_name}」在映射表中重复出现。", layer=layer_name, column=column)
                )
                continue
            seen_layers.add(layer_name)

            mapping_entry = _LayerMapping(layer=layer_name, role=role, slug=_slug(layer_name))
            if role == "obstacle":
                obstacle_type = entry.get("obstacleType")
                if not isinstance(obstacle_type, str) or obstacle_type not in OBSTACLE_TYPES:
                    issues.append(
                        _issue(
                            "OBSTACLE_TYPE_REQUIRED",
                            "error",
                            f"障碍图层「{layer_name}」必须指定 obstacleType（{list(OBSTACLE_TYPES)}），收到：{obstacle_type!r}。",
                            layer=layer_name,
                            column=f"{column}.obstacleType",
                        )
                    )
                else:
                    mapping_entry.obstacle_type = obstacle_type
                blocks_routing = entry.get("blocksRouting")
                if not isinstance(blocks_routing, bool):
                    issues.append(
                        _issue(
                            "BLOCKS_ROUTING_REQUIRED",
                            "error",
                            f"障碍图层「{layer_name}」必须显式指定 blocksRouting（布尔值），系统不猜测。",
                            layer=layer_name,
                            column=f"{column}.blocksRouting",
                        )
                    )
                else:
                    mapping_entry.blocks_routing = blocks_routing
                thickness = entry.get("wallThicknessM")
                if thickness is not None:
                    if not _is_number(thickness) or float(thickness) <= 0:
                        issues.append(
                            _issue(
                                "WALL_THICKNESS_INVALID",
                                "error",
                                f"wallThicknessM 必须大于 0，收到：{thickness!r}。",
                                layer=layer_name,
                                column=f"{column}.wallThicknessM",
                            )
                        )
                    else:
                        mapping_entry.wall_thickness_m = float(thickness)
            elif role == "aisle":
                width = entry.get("widthM")
                if not _is_number(width) or float(width) <= 0:
                    issues.append(
                        _issue(
                            "AISLE_WIDTH_REQUIRED",
                            "error",
                            f"通道图层「{layer_name}」必须指定 widthM > 0（通道净宽只能来自映射表，绝不从线宽推断）。",
                            layer=layer_name,
                            column=f"{column}.widthM",
                        )
                    )
                else:
                    mapping_entry.width_m = float(width)
                modes = entry.get("allowedModes")
                if not isinstance(modes, list) or not modes:
                    issues.append(
                        _issue(
                            "AISLE_MODES_REQUIRED",
                            "error",
                            f"通道图层「{layer_name}」必须指定非空 allowedModes。",
                            layer=layer_name,
                            column=f"{column}.allowedModes",
                        )
                    )
                else:
                    invalid = [m for m in modes if not isinstance(m, str) or m not in TRANSPORT_MODES]
                    if invalid:
                        issues.append(
                            _issue(
                                "AISLE_MODE_INVALID",
                                "error",
                                f"allowedModes 含非法通行方式：{invalid}（合法枚举：{list(TRANSPORT_MODES)}）。",
                                layer=layer_name,
                                column=f"{column}.allowedModes",
                            )
                        )
                    else:
                        mapping_entry.allowed_modes = [str(m) for m in modes]
                one_way = entry.get("oneWay")
                if not isinstance(one_way, bool):
                    issues.append(
                        _issue(
                            "AISLE_ONEWAY_REQUIRED",
                            "error",
                            f"通道图层「{layer_name}」必须显式指定 oneWay（布尔值）。",
                            layer=layer_name,
                            column=f"{column}.oneWay",
                        )
                    )
                else:
                    mapping_entry.one_way = one_way
                cost = entry.get("costMultiplier")
                if not _is_number(cost) or float(cost) <= 0:
                    issues.append(
                        _issue(
                            "AISLE_COST_REQUIRED",
                            "error",
                            f"通道图层「{layer_name}」必须指定 costMultiplier > 0。",
                            layer=layer_name,
                            column=f"{column}.costMultiplier",
                        )
                    )
                else:
                    mapping_entry.cost_multiplier = float(cost)
                node_type = entry.get("nodeType")
                if node_type is not None:
                    if not isinstance(node_type, str) or node_type not in NODE_TYPES:
                        issues.append(
                            _issue(
                                "NODE_TYPE_INVALID",
                                "error",
                                f"nodeType 仅支持 {list(NODE_TYPES)}，收到：{node_type!r}。",
                                layer=layer_name,
                                column=f"{column}.nodeType",
                            )
                        )
                    else:
                        mapping_entry.node_type = node_type
                height_limit = entry.get("heightLimitM")
                if height_limit is not None:
                    if not _is_number(height_limit) or float(height_limit) <= 0:
                        issues.append(
                            _issue(
                                "HEIGHT_LIMIT_INVALID",
                                "error",
                                f"heightLimitM 必须大于 0，收到：{height_limit!r}。",
                                layer=layer_name,
                                column=f"{column}.heightLimitM",
                            )
                        )
                    else:
                        mapping_entry.height_limit_m = float(height_limit)
            layers.append(mapping_entry)

    if not render_flag and not any(m.role in ("floor_boundary", "obstacle", "aisle") for m in layers):
        issues.append(
            _issue(
                "NO_GEOMETRY_PRODUCED",
                "error",
                "本次映射不会产生任何几何：至少需要一个 floor_boundary / obstacle / aisle 图层，"
                "或开启 renderFloorplanPng 渲染底图。",
                column="layers",
            )
        )

    if issues:
        return None, issues

    return (
        _Mapping(
            unit=str(unit),
            scale=scale,
            origin=origin,
            scale_check=scale_check,
            layers=layers,
            arc_policy=arc_policy,
            merge_policy=merge_policy,
            render_floorplan_png=render_flag,
        ),
        [],
    )


# ---------------------------------------------------------------------------
# 刚体保真变换
# ---------------------------------------------------------------------------


class _Transform:
    """DXF 坐标 → 世界米制坐标（比例唯一由 ``unit`` 决定，单基准点平移 + 逆时针旋转）。"""

    def __init__(self, scale: float, origin: dict[str, Any]) -> None:
        self.scale = float(scale)
        self.dxf_x = float(origin["dxfX"])
        self.dxf_y = float(origin["dxfY"])
        self.world_x = float(origin["worldX"])
        self.world_y = float(origin["worldY"])
        rotation = float(origin.get("rotationDeg", 0.0) or 0.0)
        rad = math.radians(rotation)
        self.cos_a = math.cos(rad)
        self.sin_a = math.sin(rad)
        self.rotation_deg = rotation

    def point(self, x: float, y: float) -> Point:
        dx = (float(x) - self.dxf_x) * self.scale
        dy = (float(y) - self.dxf_y) * self.scale
        return (
            _round(self.world_x + dx * self.cos_a - dy * self.sin_a),
            _round(self.world_y + dx * self.sin_a + dy * self.cos_a),
        )

    def points(self, points: list[Point]) -> list[Point]:
        return [self.point(x, y) for x, y in points]


# ---------------------------------------------------------------------------
# 几何：圆弧、圆柱、单线墙、多边形校验
# ---------------------------------------------------------------------------


def _arc_segment_count(radius_m: float, sweep_deg: float, chord_tol_m: float) -> int:
    """按固定弦高容差确定圆弧离散段数（确定性）。"""
    if radius_m <= chord_tol_m:
        return max(1, min(ARC_MAX_SEGMENTS, 2))
    delta = 2.0 * math.acos(max(-1.0, min(1.0, 1.0 - chord_tol_m / radius_m)))
    if delta <= 0:
        return max(1, min(ARC_MAX_SEGMENTS, 2))
    return max(1, min(ARC_MAX_SEGMENTS, int(math.ceil(math.radians(abs(sweep_deg)) / delta))))


def _arc_points_dxf(
    center: Point,
    radius: float,
    start_deg: float,
    sweep_deg: float,
    *,
    chord_tol_dxf: float,
) -> list[Point]:
    """圆弧离散为折线（DXF 单位，逆时针）。"""
    count = _arc_segment_count(radius, sweep_deg, chord_tol_dxf)
    points: list[Point] = []
    for index in range(count + 1):
        angle = math.radians(start_deg + sweep_deg * index / count)
        points.append((center[0] + radius * math.cos(angle), center[1] + radius * math.sin(angle)))
    return points


def _bulge_to_arc(p1: Point, p2: Point, bulge: float, *, chord_tol_dxf: float) -> list[Point]:
    """LWPOLYLINE ``bulge`` 段 → 折线点列（不含起点，含终点）。"""
    if abs(bulge) < 1e-12:
        return [p2]
    chord_x, chord_y = p2[0] - p1[0], p2[1] - p1[1]
    chord = math.hypot(chord_x, chord_y)
    if chord < 1e-12:
        return [p2]
    sweep = 4.0 * math.atan(bulge)  # 弧度（带符号）
    half = abs(sweep) / 2.0
    if abs(math.sin(half)) < 1e-12 or abs(math.tan(half)) < 1e-12:
        return [p2]
    radius = chord / (2.0 * math.sin(half))
    if radius <= 0:
        return [p2]
    # 圆心在弦中垂线上，距弦中点 d = chord / (2·tan(θ/2))；bulge 符号决定左右侧
    mid = ((p1[0] + p2[0]) / 2.0, (p1[1] + p2[1]) / 2.0)
    nx, ny = -chord_y / chord, chord_x / chord
    distance = chord / (2.0 * math.tan(half))
    sign = 1.0 if bulge > 0 else -1.0
    center = (mid[0] + nx * distance * sign, mid[1] + ny * distance * sign)
    start_angle = math.degrees(math.atan2(p1[1] - center[1], p1[0] - center[0]))
    return _arc_points_dxf(center, radius, start_angle, math.degrees(sweep), chord_tol_dxf=chord_tol_dxf)[1:]


def _circle_polygon(center: Point, radius: float, *, transform: _Transform) -> list[Point]:
    """圆柱 → 确定性正 12 边形（首点 0°、逆时针）。"""
    points: list[Point] = []
    for index in range(CIRCLE_SEGMENTS):
        angle = 2.0 * math.pi * index / CIRCLE_SEGMENTS
        points.append((center[0] + radius * math.cos(angle), center[1] + radius * math.sin(angle)))
    return transform.points(points)


def _offset_wall_rect(a: Point, b: Point, thickness_m: float) -> list[Point]:
    """单线墙段 → 双侧偏置闭合矩形（逆时针）。"""
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = math.hypot(dx, dy)
    if length < 1e-9:
        return []
    half = thickness_m / 2.0
    nx, ny = -dy / length * half, dx / length * half
    return [
        (_round(a[0] - nx), _round(a[1] - ny)),
        (_round(b[0] - nx), _round(b[1] - ny)),
        (_round(b[0] + nx), _round(b[1] + ny)),
        (_round(a[0] + nx), _round(a[1] + ny)),
    ]


def _is_self_intersecting(points: list[Point]) -> bool:
    """非相邻边是否相交（含共线重叠）。"""
    count = len(points)
    if count < 4:
        return False
    for i in range(count):
        a1, a2 = points[i], points[(i + 1) % count]
        for j in range(i + 2, count):
            if i == 0 and j == count - 1:
                continue
            b1, b2 = points[j], points[(j + 1) % count]
            if geo.segments_intersect(a1, a2, b1, b2):
                return True
    return False


def _ensure_ccw(points: list[Point]) -> list[Point]:
    return list(points) if geo.signed_area(points) >= 0 else list(reversed(points))


def _polygon_to_dict(points: list[Point]) -> list[dict[str, float]]:
    return [{"x": _round(x), "y": _round(y)} for x, y in points]


# ---------------------------------------------------------------------------
# 走廊 planar noding（确定性求交打断，容差 1e-3 m）
# ---------------------------------------------------------------------------


@dataclass
class _AisleSegment:
    p1: Point
    p2: Point
    mapping: _LayerMapping


def _segment_intersection(a1: Point, a2: Point, b1: Point, b2: Point) -> tuple[float, float] | None:
    """返回两条线段的交点参数 ``(t, u)``；平行/共线返回 ``None``。"""
    dax, day = a2[0] - a1[0], a2[1] - a1[1]
    dbx, dby = b2[0] - b1[0], b2[1] - b1[1]
    denom = dax * dby - day * dbx
    if abs(denom) < 1e-12:
        return None
    dx, dy = b1[0] - a1[0], b1[1] - a1[1]
    t = (dx * dby - dy * dbx) / denom
    u = (dx * day - dy * dax) / denom
    if -1e-9 <= t <= 1.0 + 1e-9 and -1e-9 <= u <= 1.0 + 1e-9:
        return (min(1.0, max(0.0, t)), min(1.0, max(0.0, u)))
    return None


def _node_segments(
    segments: list[_AisleSegment], tol: float = NODING_TOL
) -> tuple[list[tuple[Point, Point, _LayerMapping]], int]:
    """对所有走廊线段求交点与 T 型垂足并打断，返回 ``(子线段, 打断路口数)``。

    步骤：包围盒初筛 → 交点与端点垂足（``tol``）→ 逐段按参数排序打断 → 去零长度边。
    同一路口（交点与垂足重合）只计 1 次，``splitIntersectionCount`` 因此可审计。
    """
    count = len(segments)
    split_points: list[list[Point]] = [[] for _ in range(count)]
    event_points: list[Point] = []

    def _point_at(index: int, param: float) -> Point:
        seg = segments[index]
        return (
            seg.p1[0] + (seg.p2[0] - seg.p1[0]) * param,
            seg.p1[1] + (seg.p2[1] - seg.p1[1]) * param,
        )

    def _add_split(index: int, param: float) -> Point | None:
        point = _point_at(index, param)
        for existing in split_points[index]:
            if math.dist(existing, point) <= tol:
                return None
        split_points[index].append(point)
        return point

    def _record_event(point: Point) -> None:
        for existing in event_points:
            if math.dist(existing, point) <= tol:
                return
        event_points.append(point)

    def _bbox(seg: _AisleSegment) -> tuple[float, float, float, float]:
        return (
            min(seg.p1[0], seg.p2[0]) - tol,
            min(seg.p1[1], seg.p2[1]) - tol,
            max(seg.p1[0], seg.p2[0]) + tol,
            max(seg.p1[1], seg.p2[1]) + tol,
        )

    boxes = [_bbox(seg) for seg in segments]
    for i in range(count):
        seg_a = segments[i]
        box_a = boxes[i]
        for j in range(i + 1, count):
            box_b = boxes[j]
            if box_a[2] < box_b[0] or box_b[2] < box_a[0] or box_a[3] < box_b[1] or box_b[3] < box_a[1]:
                continue
            seg_b = segments[j]
            hit = _segment_intersection(seg_a.p1, seg_a.p2, seg_b.p1, seg_b.p2)
            if hit is not None:
                t, u = hit
                added = False
                if 1e-9 < t < 1.0 - 1e-9 and _add_split(i, t) is not None:
                    added = True
                if 1e-9 < u < 1.0 - 1e-9 and _add_split(j, u) is not None:
                    added = True
                if added:
                    _record_event(_point_at(i, t))
            # T 型垂足：端点落在对方线段内部（距离 ≤ tol）
            for endpoint, other in (
                (seg_a.p1, j),
                (seg_a.p2, j),
                (seg_b.p1, i),
                (seg_b.p2, i),
            ):
                target = segments[other]
                _proj, dist, param = geo.point_segment_projection(endpoint, target.p1, target.p2)
                if dist <= tol and 1e-9 < param < 1.0 - 1e-9 and _add_split(other, param) is not None:
                    _record_event(endpoint)

    result: list[tuple[Point, Point, _LayerMapping]] = []
    for index, seg in enumerate(segments):
        def _param_of(point: Point, seg: _AisleSegment = seg) -> float:
            dx, dy = seg.p2[0] - seg.p1[0], seg.p2[1] - seg.p1[1]
            length_sq = dx * dx + dy * dy
            if length_sq < 1e-18:
                return 0.0
            return ((point[0] - seg.p1[0]) * dx + (point[1] - seg.p1[1]) * dy) / length_sq

        cursor = seg.p1
        for point in sorted(split_points[index], key=_param_of):
            if math.dist(cursor, point) > tol:
                result.append((cursor, point, seg.mapping))
            cursor = point
        if math.dist(cursor, seg.p2) > tol:
            result.append((cursor, seg.p2, seg.mapping))
    return result, len(event_points)


def _cluster_points(points: list[Point], tol: float) -> list[tuple[Point, list[int]]]:
    """按 ``tol`` 合并重合端点（网格哈希，确定性：按 (x, y) 升序处理）。"""
    order = sorted(range(len(points)), key=lambda i: (points[i][0], points[i][1]))
    cells: dict[tuple[int, int], list[int]] = {}
    clusters: list[tuple[Point, list[int]]] = []
    for index in order:
        point = points[index]
        cx, cy = int(math.floor(point[0] / tol)), int(math.floor(point[1] / tol))
        found = -1
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for cluster_index in cells.get((cx + dx, cy + dy), []):
                    if math.dist(point, clusters[cluster_index][0]) <= tol:
                        found = cluster_index
                        break
                if found >= 0:
                    break
            if found >= 0:
                break
        if found >= 0:
            clusters[found][1].append(index)
        else:
            clusters.append((point, [index]))
            cells.setdefault((cx, cy), []).append(len(clusters) - 1)
    return clusters


# ---------------------------------------------------------------------------
# 逐图层几何抽取
# ---------------------------------------------------------------------------


@dataclass
class _Extracted:
    floor_boundary: list[Point] | None = None
    obstacles: list[dict[str, Any]] = field(default_factory=list)
    obstacle_counters: dict[str, int] = field(default_factory=dict)
    aisle_segments: list[_AisleSegment] = field(default_factory=list)
    station_hints: list[dict[str, Any]] = field(default_factory=list)
    label_texts: list[tuple[Point, str]] = field(default_factory=list)
    circle_count: int = 0
    wall_offset_count: int = 0
    arc_approximated_count: int = 0
    ignored_details: list[dict[str, Any]] = field(default_factory=list)


def _polyline_points(
    entity: Any, *, chord_tol_dxf: float, arc_policy: str, layer: str, handle: str, issues: list[dict[str, str]]
) -> tuple[list[Point], bool, bool] | None:
    """抽取多段线点列（DXF 单位），返回 ``(点列, 是否闭合, 是否含圆弧)``。

    含 ``bulge`` 时按 ``arc_policy`` 近似或拒绝；拒绝时返回 ``None`` 并记 ``error``。
    """
    dtype = entity.dxftype()
    raw: list[tuple[Point, float]] = []
    if dtype == "LWPOLYLINE":
        for x, y, bulge in entity.get_points("xyb"):
            raw.append(((float(x), float(y)), float(bulge or 0.0)))
        closed = bool(entity.closed)
    else:
        for vertex in entity.vertices:
            location = vertex.dxf.location
            raw.append(((float(location.x), float(location.y)), float(getattr(vertex.dxf, "bulge", 0.0) or 0.0)))
        closed = bool(entity.is_closed)

    if not raw:
        return None

    has_arc = any(abs(bulge) > 1e-12 for _point, bulge in raw)
    if has_arc and arc_policy == "reject":
        issues.append(
            _issue(
                "ARC_NOT_SUPPORTED",
                "error",
                f"图层「{layer}」的多段线含圆弧（bulge），当前 arcPolicy=reject 不允许近似。",
                layer=layer,
                handle=handle,
                column="arcPolicy",
            )
        )
        return None

    points: list[Point] = [raw[0][0]]
    for index in range(len(raw) - 1):
        p1, bulge = raw[index]
        p2 = raw[index + 1][0]
        if abs(bulge) > 1e-12:
            points.extend(_bulge_to_arc(p1, p2, bulge, chord_tol_dxf=chord_tol_dxf))
        else:
            points.append(p2)
    if closed and len(raw) > 1:
        p1, bulge = raw[-1]
        p2 = raw[0][0]
        if abs(bulge) > 1e-12:
            points.extend(_bulge_to_arc(p1, p2, bulge, chord_tol_dxf=chord_tol_dxf)[:-1])
    return points, closed, has_arc


def _block_depth(doc: Any, block_name: str, seen: frozenset[str] = frozenset()) -> int:
    """块参照嵌套深度（顶层 INSERT 记为 1；循环引用按当前深度截断）。"""
    if block_name in seen:
        return 1
    try:
        block = doc.blocks.get(block_name)
    except Exception:  # noqa: BLE001 - 未定义块由调用方按 MISSING_XREF 处理
        return 1
    depth = 1
    for entity in block:
        if entity.dxftype() != "INSERT":
            continue
        nested = str(entity.dxf.name)
        depth = max(depth, 1 + _block_depth(doc, nested, seen | {block_name}))
    return depth


def _extract_geometry(
    scan: _Scan,
    mapping: _Mapping,
    transform: _Transform,
    issues: list[dict[str, str]],
) -> _Extracted:
    extracted = _Extracted()
    chord_tol_dxf = ARC_CHORD_TOL / transform.scale
    mapped_layers = {entry.layer: entry for entry in mapping.layers}

    # 未映射图层 → 显式列入「已忽略」
    for layer_name in sorted(scan.layer_scans):
        if layer_name in mapped_layers:
            continue
        scan_entry = scan.layer_scans[layer_name]
        extracted.ignored_details.append(
            {
                "layer": layer_name,
                "reason": "未出现在映射表中，按忽略处理",
                "entityCount": scan_entry.entity_count,
                "paperspaceEntityCount": scan_entry.paperspace_entity_count,
            }
        )

    for entry in mapping.layers:
        entities = scan.entities_by_layer.get(entry.layer, [])
        if entry.role == "ignore":
            extracted.ignored_details.append(
                {"layer": entry.layer, "reason": "映射表显式忽略", "entityCount": len(entities)}
            )
            continue

        for entity in entities:
            dtype = entity.dxftype()
            handle = str(getattr(entity.dxf, "handle", "") or "")
            if dtype == "INSERT":
                _check_block(scan.doc, entity, entry.layer, handle, issues)
                if entry.role == "station_hint":
                    insert = entity.dxf.insert
                    world = transform.point(float(insert.x), float(insert.y))
                    extracted.station_hints.append(
                        {
                            "blockName": str(entity.dxf.name),
                            "layer": entry.layer,
                            "worldX": world[0],
                            "worldY": world[1],
                            "rotationDeg": _round(float(getattr(entity.dxf, "rotation", 0.0) or 0.0) + transform.rotation_deg, 6),
                        }
                    )
                else:
                    extracted.ignored_details.append(
                        {"layer": entry.layer, "reason": "块参照不参与几何", "entityCount": 1, "dxfType": dtype}
                    )
                continue
            if dtype in ("TEXT", "MTEXT"):
                text = str(getattr(entity.dxf, "text", "") or "")
                insert = entity.dxf.insert
                world = transform.point(float(insert.x), float(insert.y))
                extracted.label_texts.append((world, text))
                if entry.role != "label_hint":
                    extracted.ignored_details.append(
                        {"layer": entry.layer, "reason": "文字不参与几何", "entityCount": 1, "dxfType": dtype}
                    )
                continue

            if entry.role == "station_hint" or entry.role == "label_hint":
                extracted.ignored_details.append(
                    {"layer": entry.layer, "reason": "提示类图层不生成几何", "entityCount": 1, "dxfType": dtype}
                )
                continue

            if dtype in ("LWPOLYLINE", "POLYLINE"):
                parsed = _polyline_points(
                    entity,
                    chord_tol_dxf=chord_tol_dxf,
                    arc_policy=mapping.arc_policy,
                    layer=entry.layer,
                    handle=handle,
                    issues=issues,
                )
                if parsed is None:
                    continue
                raw_points, closed_flag, has_arc = parsed
                world_points = _dedupe_points(transform.points(raw_points))
                if has_arc:
                    extracted.arc_approximated_count += 1
                    issues.append(
                        _issue(
                            "ARC_APPROXIMATED",
                            "warning",
                            f"图层「{entry.layer}」的多段线含圆弧，已按 1 cm 弦高容差近似为折线。",
                            layer=entry.layer,
                            handle=handle,
                        )
                    )
                if len(world_points) < 2:
                    continue
                is_closed = closed_flag or math.dist(world_points[0], world_points[-1]) <= CLOSE_TOL
                if is_closed and math.dist(world_points[0], world_points[-1]) <= CLOSE_TOL:
                    world_points = world_points[:-1]
                _consume_polygon_like(
                    extracted,
                    entry,
                    world_points,
                    is_closed=is_closed,
                    handle=handle,
                    issues=issues,
                )
                continue

            if dtype == "LINE":
                start, end = entity.dxf.start, entity.dxf.end
                world_points = _dedupe_points(
                    transform.points([(float(start.x), float(start.y)), (float(end.x), float(end.y))])
                )
                if len(world_points) < 2:
                    continue
                _consume_polygon_like(
                    extracted,
                    entry,
                    world_points,
                    is_closed=False,
                    handle=handle,
                    issues=issues,
                )
                continue

            if dtype == "CIRCLE":
                if entry.role != "obstacle":
                    extracted.ignored_details.append(
                        {"layer": entry.layer, "reason": "圆仅在障碍图层生成几何", "entityCount": 1, "dxfType": dtype}
                    )
                    continue
                center = entity.dxf.center
                radius = float(entity.dxf.radius)
                polygon = _circle_polygon((float(center.x), float(center.y)), radius, transform=transform)
                extracted.circle_count += 1
                _append_obstacle(extracted, entry, polygon, kind="圆柱")
                issues.append(
                    _issue(
                        "CIRCLE_APPROXIMATED",
                        "warning",
                        f"图层「{entry.layer}」的圆（半径 {radius * transform.scale:.3f} m）已离散为正 {CIRCLE_SEGMENTS} 边形。",
                        layer=entry.layer,
                        handle=handle,
                    )
                )
                continue

            if dtype == "ARC":
                if mapping.arc_policy == "reject":
                    issues.append(
                        _issue(
                            "ARC_NOT_SUPPORTED",
                            "error",
                            f"图层「{entry.layer}」含 ARC 实体，当前 arcPolicy=reject 不允许近似。",
                            layer=entry.layer,
                            handle=handle,
                            column="arcPolicy",
                        )
                    )
                    continue
                center = entity.dxf.center
                radius = float(entity.dxf.radius)
                start_angle = float(entity.dxf.start_angle)
                end_angle = float(entity.dxf.end_angle)
                sweep = end_angle - start_angle
                if sweep <= 0:
                    sweep += 360.0
                raw_points = _arc_points_dxf(
                    (float(center.x), float(center.y)),
                    radius,
                    start_angle,
                    sweep,
                    chord_tol_dxf=chord_tol_dxf,
                )
                world_points = _dedupe_points(transform.points(raw_points))
                extracted.arc_approximated_count += 1
                issues.append(
                    _issue(
                        "ARC_APPROXIMATED",
                        "warning",
                        f"图层「{entry.layer}」的 ARC 已按 1 cm 弦高容差近似为折线。",
                        layer=entry.layer,
                        handle=handle,
                    )
                )
                if entry.role == "aisle":
                    for index in range(len(world_points) - 1):
                        extracted.aisle_segments.append(
                            _AisleSegment(p1=world_points[index], p2=world_points[index + 1], mapping=entry)
                        )
                elif entry.role == "obstacle":
                    extracted.ignored_details.append(
                        {"layer": entry.layer, "reason": "开放圆弧不构成障碍面", "entityCount": 1, "dxfType": dtype}
                    )
                else:
                    extracted.ignored_details.append(
                        {"layer": entry.layer, "reason": "圆弧不参与厂房边界", "entityCount": 1, "dxfType": dtype}
                    )
                continue

            extracted.ignored_details.append(
                {"layer": entry.layer, "reason": "该实体类型不参与首期几何", "entityCount": 1, "dxfType": dtype}
            )

    # 工位候选提示：就近匹配标注文字
    for hint in extracted.station_hints:
        hint["label"] = _nearest_label(hint, extracted.label_texts)
    return extracted


def _nearest_label(hint: dict[str, Any], labels: list[tuple[Point, str]]) -> str | None:
    best: tuple[float, str] | None = None
    point = (float(hint["worldX"]), float(hint["worldY"]))
    for world, text in labels:
        distance = math.dist(point, world)
        if distance > LABEL_MATCH_RADIUS_M:
            continue
        if best is None or distance < best[0]:
            best = (distance, text)
    return best[1] if best else None


def _check_block(doc: Any, entity: Any, layer: str, handle: str, issues: list[dict[str, str]]) -> None:
    """块参照：缺失定义 / 外部参照不可用 → MISSING_XREF；嵌套 > 3 层 → BLOCK_NESTING_TOO_DEEP。"""
    name = str(entity.dxf.name)
    try:
        block = doc.blocks.get(name)
    except Exception:  # noqa: BLE001 - ezdxf 对未定义块抛 KeyError
        block = None
    if block is None:
        issues.append(
            _issue(
                "MISSING_XREF",
                "error",
                f"图层「{layer}」的块参照「{name}」在图纸中没有定义（缺失块定义或外部参照不可用）。",
                layer=layer,
                handle=handle,
            )
        )
        return
    record = getattr(block, "block", None)
    if record is not None and bool(getattr(record, "is_xref", False)):
        issues.append(
            _issue(
                "MISSING_XREF",
                "error",
                f"图层「{layer}」的块参照「{name}」是外部参照（XREF），本平台不解析外部文件。",
                layer=layer,
                handle=handle,
            )
        )
        return
    depth = _block_depth(doc, name)
    if depth > MAX_BLOCK_DEPTH:
        issues.append(
            _issue(
                "BLOCK_NESTING_TOO_DEEP",
                "error",
                f"图层「{layer}」的块参照「{name}」嵌套深度 {depth} 超过上限 {MAX_BLOCK_DEPTH}。",
                layer=layer,
                handle=handle,
            )
        )


def _append_obstacle(
    extracted: _Extracted,
    entry: _LayerMapping,
    polygon: list[Point],
    *,
    kind: str,
) -> None:
    """追加障碍并生成 ``<slug>-<序号>``（序号按图层 slug 递增，跨图层靠 slug 区分）。"""
    index = extracted.obstacle_counters.get(entry.slug, 0) + 1
    extracted.obstacle_counters[entry.slug] = index
    extracted.obstacles.append(
        {
            "obstacleId": f"{entry.slug}-{index}",
            "displayName": f"{entry.layer} {kind} {index}",
            "obstacleType": entry.obstacle_type or "wall",
            "polygon": polygon,
            "blocksRouting": entry.blocks_routing,
        }
    )


def _consume_polygon_like(
    extracted: _Extracted,
    entry: _LayerMapping,
    world_points: list[Point],
    *,
    is_closed: bool,
    handle: str,
    issues: list[dict[str, str]],
) -> None:
    """按角色消费闭合/开放折线：厂房边界、障碍、走廊。"""
    if entry.role == "aisle":
        for index in range(len(world_points) - 1):
            extracted.aisle_segments.append(
                _AisleSegment(p1=world_points[index], p2=world_points[index + 1], mapping=entry)
            )
        if is_closed:
            extracted.aisle_segments.append(
                _AisleSegment(p1=world_points[-1], p2=world_points[0], mapping=entry)
            )
        return

    if entry.role == "floor_boundary":
        if not is_closed:
            issues.append(
                _issue(
                    "UNCLOSED_FLOOR_BOUNDARY",
                    "error",
                    f"图层「{entry.layer}」的厂房边界未闭合，首期绝不自动闭合。",
                    layer=entry.layer,
                    handle=handle,
                )
            )
            return
        if extracted.floor_boundary is not None:
            issues.append(
                _issue(
                    "MULTIPLE_FLOOR_BOUNDARY",
                    "error",
                    f"图层「{entry.layer}」出现第 2 个厂房边界，至多允许 1 个闭合多边形。",
                    layer=entry.layer,
                    handle=handle,
                )
            )
            return
        _validate_polygon(world_points, entry.layer, handle, issues, kind="厂房边界")
        extracted.floor_boundary = _ensure_ccw(world_points)
        return

    if entry.role != "obstacle":
        return

    if is_closed:
        if not _validate_polygon(world_points, entry.layer, handle, issues, kind="障碍"):
            return
        _append_obstacle(extracted, entry, _ensure_ccw(world_points), kind="障碍")
        return

    thickness = entry.wall_thickness_m
    if thickness is None:
        issues.append(
            _issue(
                "UNCLOSED_OBSTACLE",
                "error",
                f"图层「{entry.layer}」的障碍未闭合且未填写 wallThicknessM，首期绝不自动闭合。",
                layer=entry.layer,
                handle=handle,
                column="wallThicknessM",
            )
        )
        return

    applied = 0
    for seg_index in range(len(world_points) - 1):
        rect = _offset_wall_rect(world_points[seg_index], world_points[seg_index + 1], thickness)
        if not rect:
            continue
        applied += 1
        _append_obstacle(extracted, entry, rect, kind="墙体")
    if applied:
        extracted.wall_offset_count += 1
        issues.append(
            _issue(
                "WALL_OFFSET_APPLIED",
                "warning",
                f"图层「{entry.layer}」的单线墙已按 wallThicknessM={thickness} m 双侧偏置生成 {applied} 段闭合墙体。",
                layer=entry.layer,
                handle=handle,
                column="wallThicknessM",
            )
        )


def _validate_polygon(
    points: list[Point], layer: str, handle: str, issues: list[dict[str, str]], *, kind: str
) -> bool:
    """闭合多边形质量门禁：点数、面积、自交。"""
    if len(points) < 3:
        issues.append(
            _issue(
                "DEGENERATE_POLYGON",
                "error",
                f"图层「{layer}」的{kind}只有 {len(points)} 个顶点，少于 3 个。",
                layer=layer,
                handle=handle,
            )
        )
        return False
    area = geo.polygon_area(points)
    if area < MIN_POLYGON_AREA:
        issues.append(
            _issue(
                "DEGENERATE_POLYGON",
                "error",
                f"图层「{layer}」的{kind}面积 {area:.6f} m² 小于 {MIN_POLYGON_AREA} m²，判定为退化多边形。",
                layer=layer,
                handle=handle,
            )
        )
        return False
    if _is_self_intersecting(points):
        issues.append(
            _issue(
                "SELF_INTERSECTING_POLYGON",
                "error",
                f"图层「{layer}」的{kind}存在自交边，无法作为合法多边形。",
                layer=layer,
                handle=handle,
            )
        )
        return False
    return True


# ---------------------------------------------------------------------------
# 走廊骨架构建
# ---------------------------------------------------------------------------


def _build_aisle_graph(
    segments: list[_AisleSegment], issues: list[dict[str, str]]
) -> tuple[dict[str, Any], int, dict[str, int]]:
    """打断 → 合并节点 → 去重零长度与重合边 → 生成 ``aisleGraph``。"""
    sub_segments, split_events = _node_segments(segments)
    endpoints: list[Point] = []
    for p1, p2, _mapping in sub_segments:
        endpoints.append(p1)
        endpoints.append(p2)
    clusters = _cluster_points(endpoints, NODING_TOL)
    index_to_node: dict[int, int] = {}
    for node_index, (_rep, members) in enumerate(clusters):
        for member in members:
            index_to_node[member] = node_index

    node_layer: dict[int, _LayerMapping] = {}
    for seg_index, (_p1, _p2, seg_mapping) in enumerate(sub_segments):
        for endpoint_index in (seg_index * 2, seg_index * 2 + 1):
            node_index = index_to_node[endpoint_index]
            node_layer.setdefault(node_index, seg_mapping)

    node_ids: dict[int, str] = {}
    nodes: list[dict[str, Any]] = []
    counters: dict[str, int] = {}
    used_node_ids: dict[str, int] = {}
    for node_index in sorted(node_layer):
        entry = node_layer[node_index]
        counters[entry.slug] = counters.get(entry.slug, 0) + 1
        node_id = f"{entry.slug}-{counters[entry.slug]}"
        if node_id in used_node_ids:
            issues.append(
                _issue(
                    "ID_COLLISION",
                    "error",
                    f"自动生成的节点 ID「{node_id}」与其他图层冲突，请调整图层命名。",
                    layer=entry.layer,
                    column="nodeId",
                )
            )
        used_node_ids[node_id] = node_index
        rep = clusters[node_index][0]
        node: dict[str, Any] = {"nodeId": node_id, "x": _round(rep[0]), "y": _round(rep[1])}
        if entry.node_type:
            node["nodeType"] = entry.node_type
        node_ids[node_index] = node_id
        nodes.append(node)

    edges: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str]] = set()
    edge_counters: dict[str, int] = {}
    used_edge_ids: set[str] = set()
    for seg_index, (_p1, _p2, seg_mapping) in enumerate(sub_segments):
        from_node = node_ids[index_to_node[seg_index * 2]]
        to_node = node_ids[index_to_node[seg_index * 2 + 1]]
        if from_node == to_node:
            continue
        pair = (min(from_node, to_node), max(from_node, to_node))
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        edge_counters[seg_mapping.slug] = edge_counters.get(seg_mapping.slug, 0) + 1
        edge_id = f"{seg_mapping.slug}-{edge_counters[seg_mapping.slug]}"
        if edge_id in used_edge_ids:
            issues.append(
                _issue(
                    "ID_COLLISION",
                    "error",
                    f"自动生成的通道边 ID「{edge_id}」与其他图层冲突，请调整图层命名。",
                    layer=seg_mapping.layer,
                    column="edgeId",
                )
            )
        used_edge_ids.add(edge_id)
        from_point = clusters[index_to_node[seg_index * 2]][0]
        to_point = clusters[index_to_node[seg_index * 2 + 1]][0]
        length = math.dist(from_point, to_point)
        edge: dict[str, Any] = {
            "edgeId": edge_id,
            "fromNodeId": from_node,
            "toNodeId": to_node,
            "lengthM": _round(length, 6),
            "widthM": float(seg_mapping.width_m or 0.0),
            "allowedModes": list(seg_mapping.allowed_modes),
            "oneWay": bool(seg_mapping.one_way),
            "costMultiplier": float(seg_mapping.cost_multiplier),
        }
        if seg_mapping.height_limit_m is not None:
            edge["heightLimitM"] = float(seg_mapping.height_limit_m)
        edges.append(edge)

    stats = {"nodeCount": len(nodes), "edgeCount": len(edges), "splitIntersectionCount": split_events}
    return {"nodes": nodes, "edges": edges}, split_events, stats


# ---------------------------------------------------------------------------
# 可选底图渲染（精确两点标尺）
# ---------------------------------------------------------------------------


def _collect_render_lines(scan: _Scan, transform: _Transform) -> list[list[Point]]:
    """收集模型空间线段/多段线（含圆与圆弧近似）用于渲染底图。"""
    chord_tol_dxf = ARC_CHORD_TOL / transform.scale
    polylines: list[list[Point]] = []
    for _layer, entities in sorted(scan.entities_by_layer.items()):
        for entity in entities:
            dtype = entity.dxftype()
            if dtype == "LINE":
                start, end = entity.dxf.start, entity.dxf.end
                polylines.append(
                    transform.points([(float(start.x), float(start.y)), (float(end.x), float(end.y))])
                )
            elif dtype in ("LWPOLYLINE", "POLYLINE"):
                try:
                    if dtype == "LWPOLYLINE":
                        raw = [(float(p[0]), float(p[1])) for p in entity.get_points("xy")]
                        closed = bool(entity.closed)
                    else:
                        raw = [(float(v.dxf.location.x), float(v.dxf.location.y)) for v in entity.vertices]
                        closed = bool(entity.is_closed)
                except Exception:  # noqa: BLE001 - 渲染用途，异常实体跳过
                    continue
                if len(raw) < 2:
                    continue
                world = transform.points(raw)
                if closed:
                    world = [*world, world[0]]
                polylines.append(world)
            elif dtype == "CIRCLE":
                center = entity.dxf.center
                radius = float(entity.dxf.radius)
                polygon = _circle_polygon((float(center.x), float(center.y)), radius, transform=transform)
                polylines.append([*polygon, polygon[0]])
            elif dtype == "ARC":
                center = entity.dxf.center
                start_angle = float(entity.dxf.start_angle)
                end_angle = float(entity.dxf.end_angle)
                sweep = end_angle - start_angle
                if sweep <= 0:
                    sweep += 360.0
                raw_points = _arc_points_dxf(
                    (float(center.x), float(center.y)),
                    float(entity.dxf.radius),
                    start_angle,
                    sweep,
                    chord_tol_dxf=chord_tol_dxf,
                )
                polylines.append(transform.points(raw_points))
    return polylines


def _render_floorplan(polylines: list[list[Point]]) -> tuple[bytes, dict[str, Any]]:
    """渲染高对比 PNG（最长边 ≤ 2400 px、2% 边距）并返回精确两点校准参数。"""
    try:
        from PIL import Image, ImageDraw  # noqa: PLC0415 - 仅在开启底图渲染时需要
    except Exception as exc:  # noqa: BLE001 - 缺 Pillow 时给出结构化指引，不影响几何导入
        raise DxfImportError(
            "RENDER_ENGINE_UNAVAILABLE",
            "底图渲染需要 Pillow，请先执行 pip install pillow。",
            status_code=503,
        ) from exc

    all_points = [point for line in polylines for point in line]
    if not all_points:
        raise DxfImportError(
            "RENDER_EMPTY",
            "模型空间没有可渲染的线段/多段线，无法生成底图。",
            status_code=422,
        )
    min_x = min(p[0] for p in all_points)
    max_x = max(p[0] for p in all_points)
    min_y = min(p[1] for p in all_points)
    max_y = max(p[1] for p in all_points)
    span_x = max(max_x - min_x, 1e-6)
    span_y = max(max_y - min_y, 1e-6)
    margin = FLOORPLAN_MARGIN_RATIO * max(span_x, span_y)
    total_x = span_x + 2.0 * margin
    total_y = span_y + 2.0 * margin
    scale = min(FLOORPLAN_MAX_EDGE_PX / total_x, FLOORPLAN_MAX_EDGE_PX / total_y)
    width = max(2, int(math.ceil(total_x * scale)))
    height = max(2, int(math.ceil(total_y * scale)))
    origin_x = min_x - margin
    origin_y = max_y + margin

    def to_pixel(point: Point) -> tuple[float, float]:
        return ((point[0] - origin_x) * scale, (origin_y - point[1]) * scale)

    image = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    for line in polylines:
        pixels = [to_pixel(point) for point in line]
        draw.line(pixels, fill=(17, 24, 39), width=2)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")

    calibration = {
        "widthPx": width,
        "heightPx": height,
        "pixelsPerMeter": scale,
        "calibrationPoints": [
            {
                "pixelX": 0,
                "pixelY": 0,
                "worldX": _round(origin_x),
                "worldY": _round(origin_y),
            },
            {
                "pixelX": width,
                "pixelY": height,
                "worldX": _round(origin_x + width / scale),
                "worldY": _round(origin_y - height / scale),
            },
        ],
    }
    return buffer.getvalue(), calibration


# ---------------------------------------------------------------------------
# 合并、权威复核与落盘
# ---------------------------------------------------------------------------


def _merge_layout(
    source_layout: dict[str, Any],
    extracted: _Extracted,
    mapping: _Mapping,
    aisle_graph: dict[str, Any] | None,
    background_layer: dict[str, Any] | None,
) -> dict[str, Any]:
    """``replace_mapped``：仅替换本次映射实际覆盖的域，保留未映射域与既有工位/流线覆盖。"""
    layout = copy.deepcopy(source_layout)
    roles = {entry.role for entry in mapping.layers}
    if extracted.floor_boundary is not None:
        layout["floorBoundary"] = _polygon_to_dict(extracted.floor_boundary)
    if "obstacle" in roles:
        layout["obstacles"] = [
            {
                "obstacleId": item["obstacleId"],
                "displayName": item["displayName"],
                "obstacleType": item["obstacleType"],
                "polygon": _polygon_to_dict(item["polygon"]),
                "blocksRouting": bool(item["blocksRouting"]),
            }
            for item in extracted.obstacles
        ]
    if "aisle" in roles and aisle_graph is not None:
        layout["aisleGraph"] = aisle_graph
    if background_layer is not None:
        layout["backgroundLayer"] = background_layer
    coordinate_system = dict(layout.get("coordinateSystem") or {})
    if mapping.origin.get("label"):
        coordinate_system["originLabel"] = str(mapping.origin["label"])
    layout["coordinateSystem"] = coordinate_system
    return layout


def _role_display_names(anchors: dict[str, Any]) -> dict[str, str]:
    """主锚点 ``id → displayName`` 映射（供业务视角告警正文显示中文业务名）。"""
    names: dict[str, str] = {}
    for value in anchors.values():
        if not isinstance(value, list):
            continue
        for item in value:
            if isinstance(item, dict) and item.get("id") and item.get("displayName"):
                names.setdefault(str(item["id"]), str(item["displayName"]))
    return names


def _station_warnings(
    layout: dict[str, Any],
    extracted: _Extracted,
    warnings: list[dict[str, str]],
    role_names: dict[str, str] | None = None,
) -> None:
    """既有工位与新几何冲突：只告警不阻断（交由画布人工微调）。

    正文使用工位中文业务名（``displayName``），业务视角既不暴露 ``role-*`` 也不丢失
    「收货月台」等关键信息；原始 ``role_id`` 保留在 ``handle`` 供工程视角展开核对。
    """
    names = role_names or {}
    placements = layout.get("placements") or []
    if not placements:
        return
    obstacle_polygons = [list(item["polygon"]) for item in extracted.obstacles]
    boundary = geo.to_points(layout["floorBoundary"]) if layout.get("floorBoundary") else None
    for placement in placements:
        world = geo.placement_world_polygon(placement)
        role_id = str(placement.get("targetRef", {}).get("id", ""))
        display = names.get(role_id) or "未命名工位"
        for polygon in obstacle_polygons:
            if geo.polygon_intersection_area(world, polygon) > 1e-9:
                warnings.append(
                    _issue(
                        "STATION_OVERLAPS_NEW_OBSTACLE",
                        "warning",
                        f"既有工位「{display}」与本次导入的障碍重叠，请在画布人工微调。",
                        handle=role_id,
                        column="placements",
                    )
                )
                break
        if boundary and not geo.polygon_inside(world, boundary):
            warnings.append(
                _issue(
                    "STATION_OUTSIDE_NEW_FLOOR",
                    "warning",
                    f"既有工位「{display}」越出本次导入的厂房边界，请在画布人工微调。",
                    handle=role_id,
                    column="placements",
                )
            )


def _evaluation_preview(
    case: CasePackage,
    scenario: ScenarioPackage,
    layout: dict[str, Any],
    *,
    subjective_mode: str | None,
    computed_at: str | None,
) -> tuple[dict[str, Any] | None, list[dict[str, str]]]:
    """契约门禁 + 阶段 1 权威复核；返回 ``(评估预览, 契约问题)``。

    契约不通过时返回 ``(None, errors)``，**不**执行评估（避免在非法几何上产出误导性指标）。
    """
    contract_issues = validate_view(layout, "layout_2d", case.anchors, root_path="views/layout_2d.json")
    if contract_issues:
        issues = [
            _issue(
                "CONTRACT_VIOLATION",
                "error",
                issue.message,
                column=issue.path,
            )
            for issue in contract_issues
        ]
        return None, issues

    hashes = dict(case.input_hashes(scenario.scenario_id))
    hashes["layout2dViewSha256"] = sha256_bytes(layout_hash_bytes(layout))
    candidate = ScenarioPackage(
        scenario_id=scenario.scenario_id,
        scenario_dir=scenario.scenario_dir,
        meta=scenario.meta,
        views={**scenario.views, "layout_2d": layout},
        view_paths=dict(scenario.view_paths),
    )
    result = evaluate_scenario(
        case,
        candidate,
        subjective_mode=subjective_mode,
        computed_at=computed_at,
        input_hashes_override=hashes,
    )
    preview = {
        "receipt": result.receipt,
        "inputHashes": result.input_hashes,
        "warnings": list(result.warnings),
    }
    return preview, []


def _asset_names(source_sha256: str, mapping_name_seed: bytes, floorplan_bytes: bytes | None) -> dict[str, str]:
    """资产文件名（**禁用用户原始文件名**）。

    ``mapping`` 的文件名指纹只取 ``mapping / sourceDxfSha256 / layerCount``（不含 ``createdAt``），
    保证同一 DXF + 同一映射表的预检输出逐位确定。
    """
    names = {
        "dxf": f"dxf_{source_sha256[:8]}.dxf",
        "mapping": f"dxf_mapping_{sha256_bytes(mapping_name_seed)[:8]}.json",
    }
    if floorplan_bytes is not None:
        names["floorplan"] = f"dxf_floorplan_{sha256_bytes(floorplan_bytes)[:8]}.png"
    return names


def _check_id_collisions(layout: dict[str, Any], warnings: list[dict[str, str]]) -> None:
    """合并后 ID 合法性（``ID_PATTERN``）与冲突检查：非法或同命名空间重复一律报 error。

    ``obstacleId`` / ``nodeId`` / ``edgeId`` 各自独立命名空间，跨命名空间同名不算冲突。
    """
    groups: list[tuple[str, str, list[str]]] = [
        ("obstacleId", "obstacles", [str(item.get("obstacleId", "")) for item in layout.get("obstacles") or []]),
        (
            "nodeId",
            "aisleGraph.nodes",
            [str(item.get("nodeId", "")) for item in (layout.get("aisleGraph") or {}).get("nodes", [])],
        ),
        (
            "edgeId",
            "aisleGraph.edges",
            [str(item.get("edgeId", "")) for item in (layout.get("aisleGraph") or {}).get("edges", [])],
        ),
    ]
    for column, group, values in groups:
        seen: set[str] = set()
        for value in values:
            if not _ID_RE.fullmatch(value):
                warnings.append(
                    _issue(
                        "ID_INVALID",
                        "error",
                        f"{group} 中的 ID「{value}」不满足 ^[a-zA-Z0-9_-]{{1,64}}$，请调整图层命名。",
                        column=column,
                    )
                )
                continue
            if value in seen:
                warnings.append(
                    _issue(
                        "ID_COLLISION",
                        "error",
                        f"{group} 中的 ID「{value}」重复出现，请调整图层命名。",
                        column=column,
                    )
                )
            seen.add(value)


def _persist(
    case: CasePackage,
    scenario: ScenarioPackage,
    layout: dict[str, Any],
    *,
    workspaces_dir: Path,
    new_scenario_id: str | None,
    scenario_name: str | None,
    payload: bytes,
    source_sha256: str,
    mapping_bytes: bytes,
    floorplan_bytes: bytes | None,
    asset_names: dict[str, str],
    computed_at: str | None,
    subjective_mode: str | None,
) -> dict[str, Any]:
    """落盘未批准候选草稿（与 4B ``#37`` 同口径：永不覆写只读基准）。"""
    workspace_case_dir = Path(workspaces_dir) / case.case_id
    target_id = new_scenario_id or f"{scenario.scenario_id}-dxf"
    target_dir = workspace_case_dir / "scenarios" / target_id
    if target_dir.exists() or target_id in case.scenarios:
        raise CaseConflictError(f"工作区已存在同名情景：{target_id}")

    if not (workspace_case_dir / "case.yaml").exists():
        workspace_case_dir.mkdir(parents=True, exist_ok=True)
        for name in ("case.yaml", "anchors.json", "assumptions.json"):
            source_file = case.case_dir / name
            if source_file.exists():
                shutil.copyfile(source_file, workspace_case_dir / name)

    assets_dir = workspace_case_dir / "assets"
    _write_bytes_atomic(assets_dir / asset_names["dxf"], payload)
    _write_bytes_atomic(assets_dir / asset_names["mapping"], mapping_bytes)
    if floorplan_bytes is not None and "floorplan" in asset_names:
        _write_bytes_atomic(assets_dir / asset_names["floorplan"], floorplan_bytes)

    views_dir = target_dir / "views"
    views_dir.mkdir(parents=True, exist_ok=True)
    for view_path in sorted((scenario.scenario_dir / "views").glob("*.json")):
        if view_path.stem == "layout_2d":
            continue
        shutil.copyfile(view_path, views_dir / view_path.name)
    _write_bytes_atomic(views_dir / "layout_2d.json", _dump_json_bytes(layout))

    name = scenario_name or f"{scenario.scenario_id}（DXF 矢量直读）"
    meta = {
        "scenarioId": target_id,
        "scenarioName": name,
        "scenarioType": "candidate",
        "authorityStatus": DRAFT_AUTHORITY,
        "temporalGroup": DRAFT_TEMPORAL,
        "dataOrigin": DRAFT_DATA_ORIGIN,
        "parentScenarioId": scenario.scenario_id,
        "importSource": IMPORT_SOURCE,
        "importAssetRef": asset_names["dxf"],
        "importMappingRef": asset_names["mapping"],
        "description": "由 DXF 矢量直读生成的未批准候选草稿；指标已由平台权威引擎复核，工位与流线待人工补齐。",
    }
    if "floorplan" in asset_names:
        meta["importFloorplanRef"] = asset_names["floorplan"]
    (target_dir / "scenario.yaml").write_text(
        yaml.safe_dump(meta, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )

    reloaded = load_case(workspace_case_dir)
    persisted = evaluate_scenario(
        reloaded,
        reloaded.scenario(target_id),
        subjective_mode=subjective_mode,
        computed_at=computed_at,
    )
    return {
        "newScenarioId": target_id,
        "scenarioName": name,
        "authorityStatus": DRAFT_AUTHORITY,
        "temporalGroup": DRAFT_TEMPORAL,
        "dataOrigin": DRAFT_DATA_ORIGIN,
        "parentScenarioId": scenario.scenario_id,
        "importSource": IMPORT_SOURCE,
        "assetRefs": asset_names,
        "persistedEvaluation": {
            "receipt": persisted.receipt,
            "inputHashes": persisted.input_hashes,
        },
    }


# ---------------------------------------------------------------------------
# 对外入口
# ---------------------------------------------------------------------------


def import_dxf(
    case: CasePackage,
    scenario: ScenarioPackage,
    payload: bytes,
    *,
    filename: str = "upload.dxf",
    mapping: Any = None,
    dry_run: bool = True,
    new_scenario_id: str | None = None,
    scenario_name: str | None = None,
    workspaces_dir: Path | None = None,
    subjective_mode: str | None = None,
    computed_at: str | None = None,
) -> dict[str, Any]:
    """导入 DXF：未传 ``mapping`` 返回图层清单；传入后执行预检或落盘。

    参数
    ----
    case / scenario
        源案例与源情景包（只读基准亦可，产出只落工作区）。
    payload / filename
        上传字节流与原始文件名（仅用于扩展名与大小门禁，**绝不用于落盘命名**）。
    mapping
        映射表 JSON（可直接上传 ``#40`` 保存过的映射配置）。
    dry_run
        ``True`` 严格零写盘；``False`` 仅在 ``errorCount = 0`` 时落盘未批准草稿。
    """
    _check_file(payload, filename)
    doc = _read_document(payload)
    scan = _scan_document(doc)
    layer_stats = [scan.layer_scans[name].to_dict() for name in sorted(scan.layer_scans)]

    base: dict[str, Any] = {
        "caseId": case.case_id,
        "scenarioId": scenario.scenario_id,
        "dryRun": bool(dry_run),
        "insunits": scan.insunits,
        "insunitsName": scan.insunits_name,
        "modelspaceEntityCount": scan.modelspace_entity_count,
        "paperspaceEntityCount": scan.paperspace_entity_count,
        "sourceDxfSha256": sha256_bytes(payload),
    }

    if mapping is None:
        warnings: list[dict[str, str]] = []
        if scan.insunits in (None, 0):
            warnings.append(
                _issue(
                    "INSUNITS_UNSPECIFIED",
                    "warning",
                    "图纸未指定 $INSUNITS 单位，必须在映射表中显式选择 unit，系统绝不默认。",
                    column="unit",
                )
            )
        if scan.has_nonzero_z:
            warnings.append(
                _issue("NONZERO_Z_IGNORED", "warning", "图纸存在非零 Z 高程，本平台忽略高程仅取平面坐标。")
            )
        return {
            **base,
            "mode": "layers",
            "valid": True,
            "layerStats": layer_stats,
            "blockHints": scan.block_hints,
            "warnings": warnings,
        }

    raw_mapping, saved_source_sha256 = _extract_mapping(mapping)
    parsed_mapping, mapping_issues = _validate_mapping(raw_mapping)
    warnings = list(mapping_issues)
    if parsed_mapping is None:
        error_count = sum(1 for item in warnings if item["severity"] == "error")
        if not dry_run and error_count > 0:
            # 落盘模式：映射表未过校验即存在 error，绝不允许写入（与几何阶段同一门禁）
            raise DxfImportError(
                "IMPORT_VALIDATION_FAILED",
                "预检未通过（映射表存在 error 级问题），未执行任何写入。",
                status_code=422,
                details=warnings,
            )
        return {
            **base,
            "mode": "preview",
            "valid": False,
            "errorCount": error_count,
            "warningCount": len(warnings) - error_count,
            "layerStats": layer_stats,
            "issues": warnings,
            "warnings": [item for item in warnings if item["severity"] == "warning"],
            "ignored": {"layers": [], "entityCount": 0, "paperspaceEntityCount": scan.paperspace_entity_count},
            "geometryPreview": None,
            "evaluationPreview": None,
            "stationHints": [],
            "summary": {"note": "映射表未通过校验，未执行几何换算。"},
        }

    parsed_mapping.saved_source_sha256 = saved_source_sha256
    if saved_source_sha256 and saved_source_sha256 != base["sourceDxfSha256"]:
        warnings.append(
            _issue(
                "SOURCE_HASH_MISMATCH",
                "warning",
                "复用的映射配置与当前 DXF 指纹不一致，请人工复核单位与图层后再采纳。",
                column="sourceDxfSha256",
            )
        )
    if scan.insunits in (None, 0):
        warnings.append(
            _issue(
                "INSUNITS_UNSPECIFIED",
                "warning",
                "图纸未指定 $INSUNITS 单位，已按映射表 unit 换算，请确认单位选择无误。",
                column="unit",
            )
        )
    if scan.has_nonzero_z:
        warnings.append(
            _issue("NONZERO_Z_IGNORED", "warning", "图纸存在非零 Z 高程，本平台忽略高程仅取平面坐标。")
        )

    transform = _Transform(parsed_mapping.scale, parsed_mapping.origin)

    if parsed_mapping.scale_check is not None:
        check = parsed_mapping.scale_check
        distance = math.hypot(check["dxfX2"] - parsed_mapping.origin["dxfX"], check["dxfY2"] - parsed_mapping.origin["dxfY"])
        scaled = parsed_mapping.scale * distance
        expected = check["expectedDistanceM"]
        if abs(scaled - expected) / expected > 0.01:
            warnings.append(
                _issue(
                    "SCALE_CHECK_MISMATCH",
                    "error",
                    f"比例尺核验偏差 {abs(scaled - expected) / expected * 100:.2f}% 超过 1%"
                    f"（按 unit={parsed_mapping.unit} 换算得 {scaled:.4f} m，期望 {expected:.4f} m），"
                    "请检查单位选择；系统绝不据此拉伸 CAD 坐标。",
                    column="scaleCheck",
                )
            )

    extracted = _extract_geometry(scan, parsed_mapping, transform, warnings)
    aisle_graph: dict[str, Any] | None = None
    split_events = 0
    aisle_stats: dict[str, int] = {"nodeCount": 0, "edgeCount": 0, "splitIntersectionCount": 0}
    if any(entry.role == "aisle" for entry in parsed_mapping.layers):
        aisle_graph, split_events, aisle_stats = _build_aisle_graph(extracted.aisle_segments, warnings)

    floorplan_bytes: bytes | None = None
    calibration: dict[str, Any] | None = None
    if parsed_mapping.render_floorplan_png:
        polylines = _collect_render_lines(scan, transform)
        floorplan_bytes, calibration = _render_floorplan(polylines)

    source_layout = scenario.layout
    background_layer: dict[str, Any] | None = None
    if floorplan_bytes is not None and calibration is not None:
        png_name = f"dxf_floorplan_{sha256_bytes(floorplan_bytes)[:8]}.png"
        background_layer = {
            "sourceUri": f"/api/cases/{case.case_id}/assets/dxf/{png_name}",
            "calibrationPoints": calibration["calibrationPoints"],
        }

    layout = _merge_layout(source_layout, extracted, parsed_mapping, aisle_graph, background_layer)
    _check_id_collisions(layout, warnings)
    evaluation_preview, contract_issues = _evaluation_preview(
        case,
        scenario,
        layout,
        subjective_mode=subjective_mode,
        computed_at=computed_at,
    )
    warnings.extend(contract_issues)
    if not contract_issues:
        _station_warnings(layout, extracted, warnings, _role_display_names(case.anchors))

    error_count = sum(1 for item in warnings if item["severity"] == "error")
    warning_items = [item for item in warnings if item["severity"] == "warning"]

    boundary_points = geo.to_points(layout["floorBoundary"]) if layout.get("floorBoundary") else []
    all_points: list[Point] = list(boundary_points)
    for item in extracted.obstacles:
        all_points.extend(item["polygon"])
    for segment in extracted.aisle_segments:
        all_points.extend([segment.p1, segment.p2])
    bbox_m = (
        [_round(min(p[0] for p in all_points), 6), _round(min(p[1] for p in all_points), 6),
         _round(max(p[0] for p in all_points), 6), _round(max(p[1] for p in all_points), 6)]
        if all_points
        else None
    )

    ignored_layers = [item for item in extracted.ignored_details if "reason" in item and "dxfType" not in item]
    ignored_entity_count = sum(int(item.get("entityCount", 0)) for item in extracted.ignored_details)

    mapping_doc = {
        "mapping": raw_mapping,
        "sourceDxfSha256": base["sourceDxfSha256"],
        "createdAt": computed_at or "",
        "layerCount": len(parsed_mapping.layers),
    }
    mapping_bytes = _dump_json_bytes(mapping_doc)
    mapping_name_seed = _dump_json_bytes({key: value for key, value in mapping_doc.items() if key != "createdAt"})
    asset_names = _asset_names(base["sourceDxfSha256"], mapping_name_seed, floorplan_bytes)

    result: dict[str, Any] = {
        **base,
        "mode": "preview",
        "valid": error_count == 0,
        "errorCount": error_count,
        "warningCount": len(warning_items),
        "unit": parsed_mapping.unit,
        "scaleFactor": parsed_mapping.scale,
        "origin": {
            "label": parsed_mapping.origin.get("label", ""),
            "dxfX": parsed_mapping.origin.get("dxfX"),
            "dxfY": parsed_mapping.origin.get("dxfY"),
            "worldX": parsed_mapping.origin.get("worldX"),
            "worldY": parsed_mapping.origin.get("worldY"),
            "rotationDeg": parsed_mapping.origin.get("rotationDeg", 0.0),
        },
        "arcPolicy": parsed_mapping.arc_policy,
        "mergePolicy": parsed_mapping.merge_policy,
        "renderFloorplanPng": parsed_mapping.render_floorplan_png,
        "layerStats": layer_stats,
        "issues": warnings,
        "warnings": warning_items,
        "ignored": {
            "layers": ignored_layers,
            "entityCount": ignored_entity_count,
            "paperspaceEntityCount": scan.paperspace_entity_count,
            "details": extracted.ignored_details,
        },
        "geometryPreview": {
            "floorBoundary": _polygon_to_dict(geo.to_points(layout["floorBoundary"]))
            if layout.get("floorBoundary")
            else None,
            "obstacleCount": len(extracted.obstacles),
            "circleApproximatedCount": extracted.circle_count,
            "wallOffsetCount": extracted.wall_offset_count,
            "arcApproximatedCount": extracted.arc_approximated_count,
            "nodeCount": aisle_stats["nodeCount"],
            "edgeCount": aisle_stats["edgeCount"],
            "splitIntersectionCount": split_events,
            "bboxM": bbox_m,
            "floorplan": (
                {
                    "widthPx": calibration["widthPx"],
                    "heightPx": calibration["heightPx"],
                    "pixelsPerMeter": calibration["pixelsPerMeter"],
                }
                if calibration is not None
                else None
            ),
        },
        "evaluationPreview": evaluation_preview,
        "backgroundLayer": layout.get("backgroundLayer"),
        "stationHints": extracted.station_hints,
        "summary": {
            "unitScaleText": f"1 DXF 单位 = {parsed_mapping.scale} m（unit={parsed_mapping.unit}）",
            "mappedLayerCount": len(parsed_mapping.layers),
            "ignoredLayerCount": len(ignored_layers),
            "ignoredEntityCount": ignored_entity_count,
            "splitIntersectionCount": split_events,
            "assetNames": asset_names,
        },
    }

    if dry_run:
        return result

    if error_count > 0:
        raise DxfImportError(
            "IMPORT_VALIDATION_FAILED",
            "预检未通过（存在 error 级问题），未执行任何写入。",
            status_code=422,
            details=warnings,
        )
    if new_scenario_id is not None and not _ID_RE.fullmatch(str(new_scenario_id)):
        raise DxfImportError(
            "INVALID_PATH_PARAM",
            f"newScenarioId 仅允许字母、数字、下划线与连字符（1–64 位）：{new_scenario_id}",
            status_code=400,
        )
    if workspaces_dir is None:
        raise DxfImportError("WORKSPACE_REQUIRED", "落盘模式必须提供 workspaces_dir。", status_code=500)

    result.update(
        _persist(
            case,
            scenario,
            layout,
            workspaces_dir=Path(workspaces_dir),
            new_scenario_id=new_scenario_id,
            scenario_name=scenario_name,
            payload=payload,
            source_sha256=base["sourceDxfSha256"],
            mapping_bytes=mapping_bytes,
            floorplan_bytes=floorplan_bytes,
            asset_names=asset_names,
            computed_at=computed_at,
            subjective_mode=subjective_mode,
        )
    )
    return result


__all__ = [
    "ALLOWED_SUFFIX",
    "ARC_POLICIES",
    "DRAFT_AUTHORITY",
    "DRAFT_DATA_ORIGIN",
    "DRAFT_TEMPORAL",
    "DxfImportError",
    "IMPORT_SOURCE",
    "LAYER_ROLES",
    "MAX_DXF_BYTES",
    "MAX_MODELSPACE_ENTITIES",
    "MERGE_POLICIES",
    "UNIT_SCALE",
    "import_dxf",
    "probe_dxf",
]
