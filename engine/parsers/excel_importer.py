"""阶段 4A-1：标准化 6 页签 Excel 两阶段预检（Dry-Run）与原子导入器。

- ``dry_run=True``：严格只读零写盘，逐行用中文报清每个填错的单元格，并返回暂存带排布预览；
- ``dry_run=False``：存在任意 ``error`` 时拒绝落盘；全部通过后经暂存目录 + ``validate_case_package()``
  门禁原子落盘，并返回确定性初始评估回执摘要。

两种落盘模式：

- ``mode="create_case"``：新建工作区案例（默认生成距四壁内缩 2.0 m 的环形主通道，
  因为 6 页签台账不含走廊信息）；
- ``mode="update_anchors"``：仅更新**工作区已有案例**的主锚点，保留既有工位坐标与走廊图，
  新增工位追加到暂存带，被移除工位从放置表清理。

溯源标记统一为 ``sourceSystem="excel-template-import"``、``sourceRecordId="<sheet>!R<row>"``；
``authorityStatus`` 只允许 ``candidate_not_approved`` 或 ``field_verified``，严禁 ``approved``。
"""

from __future__ import annotations

import hashlib
import io
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from openpyxl import load_workbook

from engine.contracts import validate_anchors, validate_assumptions, validate_view
from engine.exporters.template_exporter import (
    CLOSENESS_GRADES,
    DATA_ORIGIN_LABELS,
    DISTANCE_BASIS_LABELS,
    FLOW_TYPE_LABELS,
    INSTRUCTION_MARKER,
    MATERIAL_CLASS_LABELS,
    PERIOD_CONVERSION_COLUMNS,
    PERIOD_LABELS,
    PHYSICAL_SCOPE_LABELS,
    PR_FT_OVERLAP_LABELS,
    RANKING_METRIC_LABELS,
    RULE_CATEGORY_LABELS,
    SEVERITY_LABELS,
    SHEET_EQUIPMENT,
    SHEET_FLOWS,
    SHEET_MATERIALS,
    SHEET_PROJECT,
    SHEET_ROLES,
    SHEET_RULES,
    SPACE_CLASS_LABELS,
    TRANSPORT_MODE_LABELS,
    YES_NO_LABELS,
    canonical_header,
    sample_rows_from_workbook,
    spec_by_name,
)
from engine.parsers.case_builder import (
    BASELINE_SCENARIO_ID,
    CASE_ID_PATTERN,
    CLEARANCE_DEFAULTS,
    DEFAULT_REVISION,
    DEFAULT_ROLE_HEIGHT_M,
    DEFAULT_ROLE_LENGTH_M,
    DEFAULT_ROLE_WIDTH_M,
    EVALUATION_PERIODS,
    RULE_EXPLANATION_DEFAULTS,
    STANDARD_EXTENSION,
    CaseConflictError,
    IdRegistry,
    base_entity,
    build_case_meta,
    build_placement,
    build_scenario_meta,
    case_files,
    compose_layout_with_staging,
    empty_anchors,
    empty_assumptions,
    initial_receipt_summary,
    slugify,
    update_workspace_case_anchors,
    write_case_package,
)
from engine.parsers.case_lock import workspace_case_write_lock
from engine.parsers.workspace_manifest import compute_preview_token, compute_workspace_case_version
from engine.solvers import geometry as geo
from engine.solvers import metric_policy as mp

MAX_FILE_BYTES = 5 * 1024 * 1024
ALLOWED_EXTENSIONS: tuple[str, ...] = (".xlsx",)
ALLOWED_AUTHORITY_DEFAULTS: tuple[str, ...] = ("candidate_not_approved", "field_verified")
SOURCE_SYSTEM = "excel-template-import"
TEMPORAL_GROUP_DEFAULT = "historical_current_state"
IMPORT_MODES: tuple[str, ...] = ("create_case", "update_anchors")
DEFAULT_HIERARCHY_VALUE = "unspecified"

#: 阶段 7A-2a 导入层错误码（与策略层错误码分开：导入层只作用于 Excel 录入入口）
CODE_INVALID_NUMERIC_VALUE = "INVALID_NUMERIC_VALUE"
CODE_INVALID_PERIOD_CONVERSION_VALUE = "INVALID_PERIOD_CONVERSION_VALUE"
CODE_INVALID_ENUM_VALUE = "INVALID_ENUM_VALUE"
CODE_INVALID_RULE_DISTANCE_RANGE = "INVALID_RULE_DISTANCE_RANGE"

#: 阶段 7A-2b 全案配置替换事务错误码
CODE_PREVIEW_TOKEN_REQUIRED = "PREVIEW_TOKEN_REQUIRED"
CODE_PREVIEW_STALE = "PREVIEW_STALE"
CODE_PERIOD_SWITCH_NOT_ALLOWED = "PERIOD_SWITCH_NOT_ALLOWED_IN_EXCEL_UPDATE"


class ExcelImportError(Exception):
    """文件级错误（扩展名 / 大小 / 无法解析），由接口层转 400 或 413。"""

    def __init__(self, message: str, *, error_code: str = "INVALID_FILE"):
        super().__init__(message)
        self.error_code = error_code


class PreviewTokenRequiredError(ExcelImportError):
    """``update_anchors`` 正式提交缺少 ``previewToken``（零写盘、零建库）。"""

    def __init__(self, message: str) -> None:
        super().__init__(message, error_code=CODE_PREVIEW_TOKEN_REQUIRED)


class PreviewStaleError(ExcelImportError):
    """预检后案例目录已被其他写入口改动，``previewToken`` 失效（零写盘、零建库）。"""

    def __init__(self, message: str) -> None:
        super().__init__(message, error_code=CODE_PREVIEW_STALE)


class PeriodSwitchNotAllowedError(ExcelImportError):
    """禁止借 Excel 更新静默切换整案评价周期（零写盘、零建库）。"""

    def __init__(self, message: str) -> None:
        super().__init__(message, error_code=CODE_PERIOD_SWITCH_NOT_ALLOWED)


@dataclass(frozen=True)
class ImportIssue:
    """一条中文逐行定位问题。"""

    sheet: str
    row: int
    column: str
    severity: str
    message: str
    #: 阶段 7A-2a：机器可读错误码（策略层错误码原样透传，如 ``PERIOD_CONVERSION_CONFLICT``）
    code: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "sheet": self.sheet,
            "row": self.row,
            "column": self.column,
            "severity": self.severity,
            "message": self.message,
            "code": self.code,
        }


@dataclass
class _Collector:
    issues: list[ImportIssue] = field(default_factory=list)

    def error(self, sheet: str, row: int, column: str, message: str, *, code: str | None = None) -> None:
        self.issues.append(ImportIssue(sheet, row, column, "error", message, code))

    def warning(self, sheet: str, row: int, column: str, message: str, *, code: str | None = None) -> None:
        self.issues.append(ImportIssue(sheet, row, column, "warning", message, code))

    @property
    def has_errors(self) -> bool:
        return any(issue.severity == "error" for issue in self.issues)

    def counts(self) -> dict[str, int]:
        return {
            "errorCount": sum(1 for issue in self.issues if issue.severity == "error"),
            "warningCount": sum(1 for issue in self.issues if issue.severity == "warning"),
        }


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()


def _finite_number(value: Any) -> tuple[float | None, str | None]:
    """导入层严格数值解析：返回 ``(有限数值 | None, 拒绝原因 | None)``。

    - 空白、布尔与无法解析为数字的文本 → ``(None, None)``（沿用既有「按未填处理」口径）；
    - 非有限数（``NaN`` / ``±Infinity``）→ ``(None, "非有限数")``；
    - 无法折算为 float 的超大整数（``OverflowError``）→ ``(None, "溢出超大整数")``。

    阶段 7A-2a：全部数值列一律拒绝非有限数与溢出超大整数，**绝不**把这类值写入案例包。
    """
    if isinstance(value, bool):
        return None, None
    if isinstance(value, (int, float)):
        try:
            number = float(value)
        except OverflowError:
            return None, "溢出超大整数"
    else:
        text = _text(value).replace(",", "").replace("，", "")
        if not text:
            return None, None
        try:
            number = float(text)
        except ValueError:
            return None, None
    if number != number or number in (float("inf"), float("-inf")):
        return None, "非有限数"
    return number, None


def _number(value: Any) -> float | None:
    """兼容入口：只返回有限数值（非有限数与溢出超大整数按未填处理）。"""
    return _finite_number(value)[0]


def _integer(value: Any) -> int | None:
    number = _number(value)
    if number is None or abs(number - round(number)) > 1e-9:
        return None
    return int(round(number))


def _enum(value: Any, labels: Mapping[str, str], allowed: Sequence[str]) -> str | None:
    text = _text(value)
    if not text:
        return None
    if text in labels:
        return labels[text]
    for candidate in allowed:
        if candidate.lower() == text.lower():
            return candidate
    return None


def _bool_label(value: Any) -> bool | None:
    text = _text(value)
    if not text:
        return None
    if text in YES_NO_LABELS:
        return YES_NO_LABELS[text]
    lowered = text.lower()
    if lowered in ("true", "yes", "y", "1"):
        return True
    if lowered in ("false", "no", "n", "0"):
        return False
    return None


def _split_tags(value: Any) -> list[str]:
    text = _text(value)
    if not text:
        return []
    return [item.strip() for item in re.split(r"[,，、;；]", text) if item.strip()]


def _is_blank_row(values: Mapping[str, Any]) -> bool:
    return all(not _text(item) for item in values.values())


def _read_sheet_rows(
    worksheet: Any,
    sheet_name: str,
    *,
    skip_rows: Collection[int],
    collector: _Collector,
) -> list[tuple[int, dict[str, Any]]]:
    """读取页签数据行（跳过表头行、说明行、空行与被忽略的示例行）。"""
    spec = spec_by_name(sheet_name)
    header_cells = [canonical_header(cell.value) for cell in worksheet[1]]
    column_by_header: dict[str, int] = {}
    for index, header in enumerate(header_cells, start=1):
        if header and header not in column_by_header:
            column_by_header[header] = index

    missing = [header for header in spec.required_headers if header not in column_by_header]
    if missing:
        collector.error(
            sheet_name,
            1,
            "、".join(missing),
            f"{sheet_name} 缺少必需表头：{'、'.join(missing)}（请勿删除或改写第 1 行中文表头）。",
        )
        return []

    rows: list[tuple[int, dict[str, Any]]] = []
    for row_index in range(2, int(worksheet.max_row or 1) + 1):
        values = {
            header: worksheet.cell(row=row_index, column=column).value
            for header, column in column_by_header.items()
        }
        if not values or _is_blank_row(values):
            continue
        first_value = _text(next(iter(values.values())))
        if first_value.startswith(INSTRUCTION_MARKER):
            continue
        if row_index == 2:
            continue
        if row_index in skip_rows:
            continue
        rows.append((row_index, values))
    return rows


@dataclass
class _RoleDraft:
    role: dict[str, Any]
    width_m: float
    length_m: float
    rotation_deg: float
    height_m: float
    is_locked: bool
    pos_x: float | None
    pos_y: float | None
    row: int
    display_name: str


def _reference(kind: str, entity_id: str) -> dict[str, str]:
    return {"kind": kind, "id": entity_id, "revision": DEFAULT_REVISION}


class _WorkbookParser:
    """把 6 页签台账解析成主锚点 + 布局草稿，同时收集中文逐行问题。"""

    def __init__(
        self,
        *,
        authority_status: str,
        floor_dims: tuple[float, float] | None,
    ) -> None:
        self.authority_status = authority_status
        self.floor_dims = floor_dims
        self.collector = _Collector()
        self.registry = IdRegistry()
        self.anchors = empty_anchors()
        self.assumptions = empty_assumptions()
        self.roles: list[_RoleDraft] = []
        self.role_lookup: dict[str, str] = {}
        self.material_lookup: dict[str, str] = {}
        self.equipment_lookup: dict[str, str] = {}
        self.evaluator_lookup: dict[str, str] = {}
        self.case_fields: dict[str, Any] = {}
        self.data_origin = "production"
        self.evaluation_period = "per_day"
        #: 阶段 7A-2a：物料行定位（material_id → (行号, 显示名)），供跨周期换算预检报错定位
        self.material_rows: dict[str, tuple[int, str]] = {}
        #: 阶段 7A-2b：1_项目信息 中**显式填写**的列标签（update_anchors 只合并显式提供的口径/日历列）
        self.provided_project_labels: set[str] = set()
        #: 阶段 7A-2b：评价周期是否由台账显式填写（留空即「未企图切周期」，不触发切周期门禁）
        self.evaluation_period_provided = False

    # -- 严格单元格读取（阶段 7A-2a） -------------------------------------

    def _cell_number(self, sheet: str, row: int, values: Mapping[str, Any], column: str) -> float | None:
        """读取数值单元格：非有限数与溢出超大整数一律报行/列级中文错误，绝不落盘。"""
        raw = values.get(column)
        number, reason = _finite_number(raw)
        if reason is not None:
            self.collector.error(
                sheet,
                row,
                column,
                f"{column} 必须是有限数值（收到{reason}：{_text(raw)}），请改为有限数字。",
                code=CODE_INVALID_NUMERIC_VALUE,
            )
        return number

    def _cell_integer(self, sheet: str, row: int, values: Mapping[str, Any], column: str) -> int | None:
        number = self._cell_number(sheet, row, values, column)
        if number is None or abs(number - round(number)) > 1e-9:
            return None
        return int(round(number))

    def _enum_cell(
        self,
        sheet: str,
        row: int,
        values: Mapping[str, Any],
        column: str,
        labels: Mapping[str, str],
        allowed: Sequence[str],
        default: str,
    ) -> str:
        """读取中文下拉枚举列：留空取安全默认值，非法值报行/列级中文错误。"""
        raw = _text(values.get(column))
        if not raw:
            return default
        value = _enum(raw, labels, allowed)
        if value is None:
            self.collector.error(
                sheet,
                row,
                column,
                f"{column}「{raw}」不在允许范围内：{'、'.join(labels)}。",
                code=CODE_INVALID_ENUM_VALUE,
            )
            return default
        return value

    # -- 项目信息 ---------------------------------------------------------

    def parse_project(self, rows: list[tuple[int, dict[str, Any]]]) -> None:
        sheet = SHEET_PROJECT
        if not rows:
            self.collector.error(sheet, 2, "案例名称", "1_项目信息 没有任何数据行，请至少填写案例名称与厂房宽高。")
            return
        row, values = rows[0]
        if len(rows) > 1:
            self.collector.warning(sheet, rows[1][0], "案例名称", "1_项目信息 只读取第一行数据，其余行已忽略。")

        case_name = _text(values.get("案例名称"))
        if not case_name:
            self.collector.error(sheet, row, "案例名称", "案例名称为必填项，请填写中文业务名称。")

        width = self._cell_number(sheet, row, values, "厂房宽(m)")
        length = self._cell_number(sheet, row, values, "厂房长(m)")
        if width is None or width <= 0:
            self.collector.error(sheet, row, "厂房宽(m)", f"厂房宽必须为正数，收到：{_text(values.get('厂房宽(m)')) or '空'}")
        if length is None or length <= 0:
            self.collector.error(sheet, row, "厂房长(m)", f"厂房长必须为正数，收到：{_text(values.get('厂房长(m)')) or '空'}")

        raw_case_id = _text(values.get("案例编号"))
        case_id = raw_case_id or slugify(case_name, fallback="case")
        if not CASE_ID_PATTERN.fullmatch(case_id):
            self.collector.error(
                sheet,
                row,
                "案例编号",
                f"案例编号「{case_id}」不合法，仅允许字母、数字、下划线与连字符（1–64 字符）。",
            )

        period = _enum(values.get("评价周期"), PERIOD_LABELS, EVALUATION_PERIODS) or "per_day"
        self.evaluation_period_provided = bool(_text(values.get("评价周期")))
        hours = self._cell_number(sheet, row, values, "周期工时(h)")
        if hours is None:
            hours = 8.0
        elif hours <= 0:
            self.collector.error(sheet, row, "周期工时(h)", f"周期工时必须为正数，收到：{hours}")
        periods_per_year = self._cell_integer(sheet, row, values, "年周期数")
        if periods_per_year is None:
            periods_per_year = 250
        elif periods_per_year <= 0:
            self.collector.error(sheet, row, "年周期数", f"年周期数必须为正整数，收到：{periods_per_year}")
        utilization = self._cell_number(sheet, row, values, "目标利用率")
        if utilization is None:
            utilization = 0.85
        elif not 0 < utilization <= 1:
            self.collector.error(sheet, row, "目标利用率", f"目标利用率必须在 0–1 之间，收到：{utilization}")

        raw_origin = _text(values.get("数据来源"))
        data_origin = _enum(raw_origin, DATA_ORIGIN_LABELS, ("production", "synthetic_demo", "simulation"))
        if raw_origin and data_origin is None:
            self.collector.error(
                sheet,
                row,
                "数据来源",
                f"数据来源「{raw_origin}」不在允许范围内：{'、'.join(DATA_ORIGIN_LABELS)}。",
            )
        self.data_origin = data_origin or "production"
        self.evaluation_period = period

        # 阶段 7A-2a：案例级口径三列（可选；旧 4A 模板缺列时按安全默认值解析）
        overlap = self._enum_cell(
            sheet,
            row,
            values,
            "PR/FT重叠状态",
            PR_FT_OVERLAP_LABELS,
            tuple(PR_FT_OVERLAP_LABELS.values()),
            mp.OVERLAP_UNKNOWN,
        )
        scope = self._enum_cell(
            sheet,
            row,
            values,
            "默认物理来源",
            PHYSICAL_SCOPE_LABELS,
            tuple(PHYSICAL_SCOPE_LABELS.values()),
            mp.SCOPE_AUTO,
        )
        ranking = self._enum_cell(
            sheet,
            row,
            values,
            "默认排名指标",
            RANKING_METRIC_LABELS,
            tuple(RANKING_METRIC_LABELS.values()),
            mp.RANKING_METRIC_AUTO,
        )
        if (scope == mp.SCOPE_PHYSICAL_PR_FT or ranking == "tvdActualPhysical") and overlap != mp.OVERLAP_DISJOINT_CONFIRMED:
            merge_column = "默认物理来源" if scope == mp.SCOPE_PHYSICAL_PR_FT else "默认排名指标"
            self.collector.error(
                sheet,
                row,
                merge_column,
                "案例尚未确认工艺路线与起止车次互不重叠，禁止按 PR+FT 合并计算；"
                "请把「PR/FT重叠状态」改为「已确认互不重叠」，或把合并口径改为单源 / 自动。",
                code=mp.CODE_SCOPE_CONFLICT_PR_FT_OVERLAP,
            )

        # 阶段 7A-2a：5 个规范换算参数列——导入层比策略层更严（非数值 / 布尔 / 非有限 / 溢出 / <=0 一律拦截）
        period_conversion: dict[str, float] = {}
        for key, label in PERIOD_CONVERSION_COLUMNS:
            raw = values.get(label)
            if not _text(raw):
                continue
            number, reason = _finite_number(raw)
            if reason is None and number is None:
                reason = "布尔值" if isinstance(raw, bool) else "非数值"
            elif reason is None and number is not None and number <= 0:
                reason = "非正数"
            if reason is not None:
                self.collector.error(
                    sheet,
                    row,
                    label,
                    f"{label} 必须是有限正数（收到{reason}：{_text(raw)}），请改为大于 0 的有限数字。",
                    code=CODE_INVALID_PERIOD_CONVERSION_VALUE,
                )
                continue
            period_conversion[key] = float(number)

        self.case_fields = {
            "caseId": case_id,
            "caseName": case_name or case_id,
            "floorWidthM": width,
            "floorLengthM": length,
            "evaluationPeriod": period,
            "periodWorkHours": hours,
            "periodsPerYear": periods_per_year,
            "targetUtilization": utilization,
            "dataOrigin": self.data_origin,
            "prFtOverlapStatus": overlap,
            "defaultPhysicalFlowScope": scope,
            "defaultRankingMetric": ranking,
        }
        if period_conversion:
            self.case_fields["periodConversion"] = period_conversion

        # 阶段 7A-2b：记录显式填写的口径 / 日历列（旧模板缺列或留空 → 不更新既有配置）
        self.provided_project_labels = {
            label
            for label in (
                "周期工时(h)",
                "年周期数",
                "PR/FT重叠状态",
                "默认物理来源",
                "默认排名指标",
                *[column_label for _key, column_label in PERIOD_CONVERSION_COLUMNS],
            )
            if _text(values.get(label))
        }

    # -- 工位与区域 -------------------------------------------------------

    def parse_roles(self, rows: list[tuple[int, dict[str, Any]]]) -> None:
        sheet = SHEET_ROLES
        for row, values in rows:
            name = _text(values.get("工位名称"))
            if not name:
                self.collector.error(sheet, row, "工位名称", "工位名称为必填项，请填写中文名称。")
                continue

            raw_space = _text(values.get("空间类型"))
            space_class = _enum(raw_space, SPACE_CLASS_LABELS, tuple(SPACE_CLASS_LABELS.values()))
            if not raw_space:
                self.collector.error(sheet, row, "空间类型", "空间类型为必填项，请从下拉列表选择。")
            elif space_class is None:
                self.collector.error(
                    sheet,
                    row,
                    "空间类型",
                    f"空间类型「{raw_space}」不在允许范围内：{'、'.join(SPACE_CLASS_LABELS)}。",
                )
                space_class = "workstation"

            code = _text(values.get("工位编码"))
            role_code = self.registry.unique(slugify(code or name, fallback="role"))
            role_id = f"role-{role_code}"

            width = self._cell_number(sheet, row, values, "宽(m)")
            length = self._cell_number(sheet, row, values, "长(m)")
            width = DEFAULT_ROLE_WIDTH_M if width is None else width
            length = DEFAULT_ROLE_LENGTH_M if length is None else length
            if width <= 0:
                self.collector.error(sheet, row, "宽(m)", f"工位宽度必须为正数，收到：{width}")
            if length <= 0:
                self.collector.error(sheet, row, "长(m)", f"工位长度必须为正数，收到：{length}")

            pos_x = self._cell_number(sheet, row, values, "中心X(m)")
            pos_y = self._cell_number(sheet, row, values, "中心Y(m)")
            if (pos_x is None) != (pos_y is None):
                self.collector.error(
                    sheet,
                    row,
                    "中心X(m)" if pos_x is None else "中心Y(m)",
                    "中心X 与 中心Y 必须同时填写或同时留空（留空将自动排入暂存带）。",
                )
                pos_x = pos_y = None

            rotation = self._cell_number(sheet, row, values, "旋转角(°)")
            rotation = 0.0 if rotation is None else rotation
            if not -360.0 <= rotation <= 360.0:
                self.collector.error(sheet, row, "旋转角(°)", f"旋转角必须在 -360–360 度之间，收到：{rotation}")
                rotation = 0.0

            raw_locked = _text(values.get("是否锁定"))
            is_locked = _bool_label(raw_locked)
            if raw_locked and is_locked is None:
                self.collector.error(sheet, row, "是否锁定", f"是否锁定只能填「是」或「否」，收到：「{raw_locked}」。")
                is_locked = False
            is_locked = bool(is_locked)

            height = self._cell_number(sheet, row, values, "高度(m)")
            height = DEFAULT_ROLE_HEIGHT_M if height is None else height
            if height < 0:
                self.collector.error(sheet, row, "高度(m)", f"工位高度不能为负数，收到：{height}")

            if pos_x is not None and pos_y is not None and self.floor_dims is not None:
                placement = build_placement(
                    role_id=role_id,
                    pos_x=pos_x,
                    pos_y=pos_y,
                    width_m=width,
                    length_m=length,
                    rotation_deg=rotation,
                    height_m=height,
                    is_locked=is_locked,
                )
                world = geo.placement_world_polygon(placement)
                xs = [point[0] for point in world]
                ys = [point[1] for point in world]
                floor_width, floor_length = self.floor_dims
                if min(xs) < -1e-9 or max(xs) > floor_width + 1e-9 or min(ys) < -1e-9 or max(ys) > floor_length + 1e-9:
                    self.collector.error(
                        sheet,
                        row,
                        "中心X(m)",
                        f"工位「{name}」的占位超出厂房边界（厂房 {floor_width:g} m × {floor_length:g} m），"
                        "请调整中心坐标或宽高。",
                    )

            entity = base_entity(
                "ManufacturingRole",
                role_id,
                data_origin=self.data_origin,
                authority_status=self.authority_status,
                temporal_group=TEMPORAL_GROUP_DEFAULT,
                source_system=SOURCE_SYSTEM,
                source_record_id=f"{sheet}!R{row}",
                standard_entity="HierarchyScope / EquipmentRole",
            )
            hierarchy = {
                "enterprise": slugify(_text(values.get("企业")) or DEFAULT_HIERARCHY_VALUE),
                "site": slugify(_text(values.get("工厂")) or DEFAULT_HIERARCHY_VALUE),
                "area": slugify(_text(values.get("车间")) or DEFAULT_HIERARCHY_VALUE),
                "workCenter": slugify(_text(values.get("工段")) or DEFAULT_HIERARCHY_VALUE),
                "workUnit": role_code,
            }
            role = {
                **entity,
                "roleCode": role_code,
                "displayName": name,
                "hierarchyScope": hierarchy,
                "spaceClass": space_class or "workstation",
            }
            tags = _split_tags(values.get("能力标签"))
            if tags:
                role["capabilityTags"] = tags

            self.anchors["manufacturingRoles"].append(role)
            self.roles.append(
                _RoleDraft(
                    role=role,
                    width_m=width,
                    length_m=length,
                    rotation_deg=rotation,
                    height_m=height,
                    is_locked=is_locked,
                    pos_x=pos_x,
                    pos_y=pos_y,
                    row=row,
                    display_name=name,
                )
            )
            for key in {name, name.lower(), role_code, role_id, (code or "").lower()}:
                if key:
                    self.role_lookup.setdefault(key, role_id)

    # -- 物料与产量 -------------------------------------------------------

    def parse_materials(self, rows: list[tuple[int, dict[str, Any]]]) -> None:
        sheet = SHEET_MATERIALS
        for row, values in rows:
            name = _text(values.get("物料名称"))
            if not name:
                self.collector.error(sheet, row, "物料名称", "物料名称为必填项。")
                continue

            raw_class = _text(values.get("物料类别"))
            material_class = _enum(raw_class, MATERIAL_CLASS_LABELS, tuple(MATERIAL_CLASS_LABELS.values()))
            if not raw_class:
                self.collector.error(sheet, row, "物料类别", "物料类别为必填项，请从下拉列表选择。")
            elif material_class is None:
                self.collector.error(
                    sheet,
                    row,
                    "物料类别",
                    f"物料类别「{raw_class}」不在允许范围内：{'、'.join(MATERIAL_CLASS_LABELS)}。",
                )
                material_class = "wip"

            volume = self._cell_number(sheet, row, values, "计划产量")
            if volume is None:
                self.collector.error(sheet, row, "计划产量", "计划产量为必填项，请填写每周期计划产量（非负数）。")
                volume = 0.0
            elif volume < 0:
                self.collector.error(sheet, row, "计划产量", f"计划产量不能为负数，收到：{volume}")

            raw_period = _text(values.get("产量周期"))
            period_unit = _enum(raw_period, PERIOD_LABELS, EVALUATION_PERIODS)
            if raw_period and period_unit is None:
                self.collector.error(
                    sheet,
                    row,
                    "产量周期",
                    f"产量周期「{raw_period}」不在允许范围内：{'、'.join(PERIOD_LABELS)}。",
                )
            period_unit = period_unit or self.evaluation_period

            unit_weight = self._cell_number(sheet, row, values, "单件重(kg)")
            if unit_weight is not None and unit_weight < 0:
                self.collector.error(sheet, row, "单件重(kg)", f"单件重不能为负数，收到：{unit_weight}")
                unit_weight = None
            subjective_weight = self._cell_number(sheet, row, values, "主观权重")
            subjective_weight = 1.0 if subjective_weight is None else subjective_weight
            if subjective_weight < 0:
                self.collector.error(sheet, row, "主观权重", f"主观权重不能为负数，收到：{subjective_weight}")
                subjective_weight = 1.0

            code = _text(values.get("物料编码"))
            material_code = code or slugify(name, fallback="mat")
            material_id = f"mat-{self.registry.unique(slugify(code or name, fallback='mat'))}"

            entity = base_entity(
                "MaterialDefinition",
                material_id,
                data_origin=self.data_origin,
                authority_status=self.authority_status,
                temporal_group=TEMPORAL_GROUP_DEFAULT,
                source_system=SOURCE_SYSTEM,
                source_record_id=f"{sheet}!R{row}",
                standard_entity="MaterialDefinition",
            )
            material = {
                **entity,
                "materialCode": material_code,
                "displayName": name,
                "materialClass": material_class or "wip",
                "plannedVolumePerPeriod": volume,
                "periodUnit": period_unit,
                "subjectiveWeight": subjective_weight,
            }
            if unit_weight is not None:
                material["unitWeightKg"] = unit_weight
            self.anchors["materialDefinitions"].append(material)
            self.material_rows[material_id] = (row, name)
            for key in {name, name.lower(), material_code.lower(), material_id}:
                self.material_lookup.setdefault(key, material_id)

    # -- 搬运设备 ---------------------------------------------------------

    def parse_equipment(self, rows: list[tuple[int, dict[str, Any]]]) -> None:
        sheet = SHEET_EQUIPMENT
        for row, values in rows:
            name = _text(values.get("设备名称"))
            if not name:
                self.collector.error(sheet, row, "设备名称", "设备名称为必填项。")
                continue

            raw_mode = _text(values.get("搬运方式"))
            transport_mode = _enum(raw_mode, TRANSPORT_MODE_LABELS, tuple(TRANSPORT_MODE_LABELS.values()))
            if not raw_mode:
                self.collector.error(sheet, row, "搬运方式", "搬运方式为必填项，请从下拉列表选择。")
            elif transport_mode is None:
                self.collector.error(
                    sheet,
                    row,
                    "搬运方式",
                    f"搬运方式「{raw_mode}」不在允许范围内：{'、'.join(TRANSPORT_MODE_LABELS)}。",
                )
                transport_mode = "manual_cart"
            mode = transport_mode or "manual_cart"
            default_width, default_height, default_turning = CLEARANCE_DEFAULTS.get(mode, (1.5, 2.0, 1.5))

            speed = self._cell_number(sheet, row, values, "额定速度(m/s)")
            if speed is None:
                self.collector.error(sheet, row, "额定速度(m/s)", "额定速度为必填项（必须大于 0）。")
                speed = 1.0
            elif speed <= 0:
                self.collector.error(sheet, row, "额定速度(m/s)", f"额定速度必须大于 0，收到：{speed}")

            handling = self._cell_number(sheet, row, values, "装卸时间(s)")
            if handling is None:
                self.collector.error(sheet, row, "装卸时间(s)", "装卸时间为必填项（不能为负数）。")
                handling = 0.0
            elif handling < 0:
                self.collector.error(sheet, row, "装卸时间(s)", f"装卸时间不能为负数，收到：{handling}")

            unit_load = self._cell_number(sheet, row, values, "默认载量")
            if unit_load is None:
                self.collector.error(sheet, row, "默认载量", "默认载量为必填项（必须大于 0）。")
                unit_load = 1.0
            elif unit_load <= 0:
                self.collector.error(sheet, row, "默认载量", f"默认载量必须大于 0，收到：{unit_load}")

            fleet = self._cell_integer(sheet, row, values, "可用台数")
            if fleet is None:
                self.collector.error(sheet, row, "可用台数", "可用台数为必填项（非负整数）。")
                fleet = 0
            elif fleet < 0:
                self.collector.error(sheet, row, "可用台数", f"可用台数不能为负数，收到：{fleet}")

            effectiveness = self._cell_number(sheet, row, values, "综合效率")
            effectiveness = 0.85 if effectiveness is None else effectiveness
            if not 0 < effectiveness <= 1:
                self.collector.error(sheet, row, "综合效率", f"综合效率必须在 0–1 之间，收到：{effectiveness}")
                effectiveness = 0.85

            clearance_width = self._cell_number(sheet, row, values, "净宽要求(m)")
            clearance_width = default_width if clearance_width is None else clearance_width
            if clearance_width <= 0:
                self.collector.error(sheet, row, "净宽要求(m)", f"净宽要求必须大于 0，收到：{clearance_width}")
                clearance_width = default_width
            clearance_height = self._cell_number(sheet, row, values, "净高要求(m)")
            clearance_height = default_height if clearance_height is None else clearance_height
            if clearance_height <= 0:
                self.collector.error(sheet, row, "净高要求(m)", f"净高要求必须大于 0，收到：{clearance_height}")
                clearance_height = default_height
            turning = self._cell_number(sheet, row, values, "转弯半径(m)")
            turning = default_turning if turning is None else turning
            if turning < 0:
                self.collector.error(sheet, row, "转弯半径(m)", f"转弯半径不能为负数，收到：{turning}")
                turning = default_turning

            costs: dict[str, float] = {}
            for column, key in (
                ("购置成本(元)", "capitalCost"),
                ("能耗(元/h)", "energyCostPerHr"),
                ("人工(元/h)", "laborCostPerHr"),
            ):
                amount = self._cell_number(sheet, row, values, column)
                amount = 0.0 if amount is None else amount
                if amount < 0:
                    self.collector.error(sheet, row, column, f"{column} 不能为负数，收到：{amount}")
                    amount = 0.0
                costs[key] = amount

            code = _text(values.get("设备编码"))
            profile_code = self.registry.unique(slugify(code or name, fallback="eqp"))
            profile_id = f"eqp-{profile_code}"

            entity = base_entity(
                "HandlingEquipmentProfile",
                profile_id,
                data_origin=self.data_origin,
                authority_status=self.authority_status,
                temporal_group=TEMPORAL_GROUP_DEFAULT,
                source_system=SOURCE_SYSTEM,
                source_record_id=f"{sheet}!R{row}",
                standard_entity="HandlingEquipmentProfile",
                source_standard=STANDARD_EXTENSION,
            )
            profile = {
                **entity,
                "profileCode": profile_code,
                "displayName": name,
                "transportMode": mode,
                "ratedSpeedMps": speed,
                "pickUpDropOffTimeSec": handling,
                "defaultUnitLoad": unit_load,
                "effectivenessFactor": effectiveness,
                "clearanceWidthM": clearance_width,
                "clearanceHeightM": clearance_height,
                "turningRadiusM": turning,
                "costModel": costs,
                "fleetAvailableQty": fleet,
            }
            self.anchors["handlingEquipmentProfiles"].append(profile)
            for key in {name, name.lower(), profile_code, profile_id, (code or "").lower()}:
                if key:
                    self.equipment_lookup.setdefault(key, profile_id)

    # -- 物料流线 ---------------------------------------------------------

    def _resolve(self, lookup: Mapping[str, str], raw: str) -> str | None:
        if not raw:
            return None
        return lookup.get(raw) or lookup.get(raw.lower())

    def _evaluator(self, name: str, row: int) -> str:
        display_name = name or "默认评估人"
        existing = self.evaluator_lookup.get(display_name)
        if existing:
            return existing
        evaluator_code = self.registry.unique(slugify(display_name, fallback="eval"))
        evaluator_id = f"eval-{evaluator_code}"
        entity = base_entity(
            "EvaluatorProfile",
            evaluator_id,
            data_origin=self.data_origin,
            authority_status=self.authority_status,
            temporal_group=TEMPORAL_GROUP_DEFAULT,
            source_system=SOURCE_SYSTEM,
            source_record_id=f"{SHEET_FLOWS}!R{row}",
            standard_entity="EvaluatorProfile",
            source_standard=STANDARD_EXTENSION,
        )
        self.anchors["evaluatorProfiles"].append(
            {
                **entity,
                "evaluatorCode": evaluator_code,
                "displayName": display_name,
                "assignedWeight": 1.0,
            }
        )
        self.evaluator_lookup[display_name] = evaluator_id
        return evaluator_id

    def parse_flows(self, rows: list[tuple[int, dict[str, Any]]]) -> None:
        sheet = SHEET_FLOWS
        for row, values in rows:
            name = _text(values.get("流线名称"))
            if not name:
                self.collector.error(sheet, row, "流线名称", "流线名称为必填项。")
                continue

            raw_type = _text(values.get("流线类型"))
            flow_type = _enum(raw_type, FLOW_TYPE_LABELS, tuple(FLOW_TYPE_LABELS.values()))
            if not raw_type:
                self.collector.error(sheet, row, "流线类型", "流线类型为必填项，请从下拉列表选择。")
                continue
            if flow_type is None:
                self.collector.error(
                    sheet,
                    row,
                    "流线类型",
                    f"流线类型「{raw_type}」不在允许范围内：{'、'.join(FLOW_TYPE_LABELS)}。",
                )
                continue

            from_raw = _text(values.get("起点工位"))
            to_raw = _text(values.get("终点工位"))
            from_id = self._resolve(self.role_lookup, from_raw)
            to_id = self._resolve(self.role_lookup, to_raw)
            if not from_raw:
                self.collector.error(sheet, row, "起点工位", "起点工位为必填项。")
            elif from_id is None:
                self.collector.error(
                    sheet,
                    row,
                    "起点工位",
                    f"找不到名为「{from_raw}」的工位，请先在 {SHEET_ROLES} 登记。",
                )
            if not to_raw:
                self.collector.error(sheet, row, "终点工位", "终点工位为必填项。")
            elif to_id is None:
                self.collector.error(
                    sheet,
                    row,
                    "终点工位",
                    f"找不到名为「{to_raw}」的工位，请先在 {SHEET_ROLES} 登记。",
                )
            if from_id and to_id and from_id == to_id:
                self.collector.error(sheet, row, "终点工位", "起点工位与终点工位不能是同一个工位。")

            material_raw = _text(values.get("物料"))
            material_id = self._resolve(self.material_lookup, material_raw)
            if material_raw and material_id is None:
                self.collector.error(
                    sheet,
                    row,
                    "物料",
                    f"找不到名为「{material_raw}」的物料，请先在 {SHEET_MATERIALS} 登记。",
                )
            equipment_raw = _text(values.get("搬运设备"))
            equipment_id = self._resolve(self.equipment_lookup, equipment_raw)
            if equipment_raw and equipment_id is None:
                self.collector.error(
                    sheet,
                    row,
                    "搬运设备",
                    f"找不到名为「{equipment_raw}」的搬运设备，请先在 {SHEET_EQUIPMENT} 登记。",
                )

            needs_material = flow_type in ("process_routing", "subjective_opinion")
            needs_equipment = flow_type in ("process_routing", "from_to_trip")
            if needs_material and material_id is None and not material_raw:
                self.collector.error(sheet, row, "物料", f"{raw_type}流线必须填写物料。")
            if needs_equipment and equipment_id is None and not equipment_raw:
                self.collector.error(sheet, row, "搬运设备", f"{raw_type}流线必须填写搬运设备。")

            flow_factor = self._cell_number(sheet, row, values, "流量系数")
            if flow_type == "process_routing" and flow_factor is None:
                self.collector.error(sheet, row, "流量系数", "工艺路线流线必须填写流量系数（大于 0）。")
            if flow_factor is not None and flow_factor <= 0:
                self.collector.error(sheet, row, "流量系数", f"流量系数必须大于 0，收到：{flow_factor}")
                flow_factor = None

            trips = self._cell_number(sheet, row, values, "周期车次")
            if flow_type == "from_to_trip" and trips is None:
                self.collector.error(sheet, row, "周期车次", "起止车次流线必须填写周期车次（不小于 0）。")
            if trips is not None and trips < 0:
                self.collector.error(sheet, row, "周期车次", f"周期车次不能为负数，收到：{trips}")
                trips = None

            unit_load = self._cell_number(sheet, row, values, "单元载量")
            if unit_load is not None and unit_load <= 0:
                self.collector.error(sheet, row, "单元载量", f"单元载量必须大于 0，收到：{unit_load}")
                unit_load = None

            grade_raw = _text(values.get("密切度等级")).upper()
            grade = grade_raw if grade_raw in CLOSENESS_GRADES else None
            if grade_raw and grade is None:
                self.collector.error(
                    sheet,
                    row,
                    "密切度等级",
                    f"密切度等级「{grade_raw}」不在允许范围内：{'/'.join(CLOSENESS_GRADES)}。",
                )
            if flow_type == "subjective_opinion" and grade is None:
                self.collector.error(sheet, row, "密切度等级", "主观关系流线必须填写密切度等级（A/E/I/O/U/X）。")

            code = _text(values.get("流线编码"))
            flow_code = self.registry.unique(slugify(code or name, fallback="flow"))
            flow_id = f"flow-{flow_code}"

            entity = base_entity(
                "MaterialFlowSpec",
                flow_id,
                data_origin=self.data_origin,
                authority_status=self.authority_status,
                temporal_group=TEMPORAL_GROUP_DEFAULT,
                source_system=SOURCE_SYSTEM,
                source_record_id=f"{sheet}!R{row}",
                standard_entity="MaterialFlowSpec",
                source_standard=STANDARD_EXTENSION,
            )
            flow: dict[str, Any] = {
                **entity,
                "flowCode": flow_code,
                "displayName": name,
                "flowType": flow_type,
            }
            if from_id:
                flow["fromRoleRef"] = _reference("ManufacturingRole", from_id)
            if to_id:
                flow["toRoleRef"] = _reference("ManufacturingRole", to_id)
            if material_id:
                flow["materialRef"] = _reference("MaterialDefinition", material_id)
            if equipment_id:
                flow["equipmentProfileRef"] = _reference("HandlingEquipmentProfile", equipment_id)
            if flow_factor is not None:
                flow["flowFactor"] = flow_factor
            if trips is not None:
                flow["tripCountPerPeriod"] = trips
            if unit_load is not None:
                flow["unitLoad"] = unit_load
            if grade:
                flow["closenessGrade"] = grade
            if flow_type == "subjective_opinion":
                flow["evaluatorRef"] = _reference(
                    "EvaluatorProfile",
                    self._evaluator(_text(values.get("评估人")), row),
                )
            self.anchors["materialFlowSpecs"].append(flow)

    # -- 空间约束规则 -----------------------------------------------------

    def parse_rules(self, rows: list[tuple[int, dict[str, Any]]]) -> None:
        sheet = SHEET_RULES
        for row, values in rows:
            name = _text(values.get("规则名称"))
            if not name:
                self.collector.error(sheet, row, "规则名称", "规则名称为必填项。")
                continue

            raw_category = _text(values.get("规则类别"))
            rule_category = _enum(raw_category, RULE_CATEGORY_LABELS, tuple(RULE_CATEGORY_LABELS.values()))
            if not raw_category:
                self.collector.error(sheet, row, "规则类别", "规则类别为必填项，请从下拉列表选择。")
                rule_category = "safety_separation"
            elif rule_category is None:
                self.collector.error(
                    sheet,
                    row,
                    "规则类别",
                    f"规则类别「{raw_category}」不在允许范围内：{'、'.join(RULE_CATEGORY_LABELS)}。",
                )
                rule_category = "safety_separation"
            category = rule_category or "safety_separation"

            role_a_raw = _text(values.get("工位A"))
            role_b_raw = _text(values.get("工位B"))
            role_a = self._resolve(self.role_lookup, role_a_raw)
            role_b = self._resolve(self.role_lookup, role_b_raw)
            for column, raw, resolved in (("工位A", role_a_raw, role_a), ("工位B", role_b_raw, role_b)):
                if not raw:
                    self.collector.error(sheet, row, column, f"{column} 为必填项。")
                elif resolved is None:
                    self.collector.error(
                        sheet,
                        row,
                        column,
                        f"找不到名为「{raw}」的工位，请先在 {SHEET_ROLES} 登记。",
                    )
            if role_a and role_b and role_a == role_b:
                self.collector.error(sheet, row, "工位B", "工位A 与 工位B 不能是同一个工位。")

            min_distance = self._cell_number(sheet, row, values, "最小距离(m)")
            if min_distance is None:
                self.collector.error(sheet, row, "最小距离(m)", "最小距离为必填项（不小于 0）。")
                min_distance = 0.0
            elif min_distance < 0:
                self.collector.error(sheet, row, "最小距离(m)", f"最小距离不能为负数，收到：{min_distance}")

            raw_severity = _text(values.get("严重级别"))
            severity = _enum(raw_severity, SEVERITY_LABELS, tuple(SEVERITY_LABELS.values()))
            if not raw_severity:
                self.collector.error(sheet, row, "严重级别", "严重级别为必填项，请从下拉列表选择。")
                severity = "warning"
            elif severity is None:
                self.collector.error(
                    sheet,
                    row,
                    "严重级别",
                    f"严重级别「{raw_severity}」不在允许范围内：{'、'.join(SEVERITY_LABELS)}。",
                )
                severity = "warning"

            raw_basis = _text(values.get("测距基准"))
            distance_basis = _enum(raw_basis, DISTANCE_BASIS_LABELS, tuple(DISTANCE_BASIS_LABELS.values()))
            if raw_basis and distance_basis is None:
                self.collector.error(
                    sheet,
                    row,
                    "测距基准",
                    f"测距基准「{raw_basis}」不在允许范围内：{'、'.join(DISTANCE_BASIS_LABELS)}。",
                )
            distance_basis = distance_basis or "edge_to_edge"

            max_distance = self._cell_number(sheet, row, values, "最大距离(m)")
            if max_distance is not None and max_distance < 0:
                self.collector.error(sheet, row, "最大距离(m)", f"最大距离不能为负数，收到：{max_distance}")
                max_distance = None
            # 阶段 7A-2a：导入层校验 minDistanceM <= maxDistanceM（策略层只按既有语义读取，不改）
            if max_distance is not None and min_distance > max_distance:
                self.collector.error(
                    sheet,
                    row,
                    "最大距离(m)",
                    f"最大距离必须不小于最小距离（最小 {min_distance:g} m，最大 {max_distance:g} m）。",
                    code=CODE_INVALID_RULE_DISTANCE_RANGE,
                )

            # 阶段 7A-2a：可选列「是否启用」（缺省启用；旧 4A 模板缺列时一律落盘 isActive=True）
            raw_active = _text(values.get("是否启用"))
            is_active = _bool_label(raw_active)
            if raw_active and is_active is None:
                self.collector.error(
                    sheet,
                    row,
                    "是否启用",
                    f"是否启用只能填「是」或「否」，收到：「{raw_active}」。",
                    code=CODE_INVALID_ENUM_VALUE,
                )
                is_active = True
            is_active = True if is_active is None else bool(is_active)

            defaults = RULE_EXPLANATION_DEFAULTS[category]
            explanation = {
                "trigger": _text(values.get("触发说明")) or defaults["trigger"],
                "systemAction": _text(values.get("系统动作")) or defaults["systemAction"],
                "shopfloorHandling": _text(values.get("现场处理")) or defaults["shopfloorHandling"],
            }

            code = _text(values.get("规则编码"))
            rule_code = self.registry.unique(slugify(code or name, fallback="rule"))
            rule_id = f"rule-{rule_code}"

            entity = base_entity(
                "SpatialConstraintRule",
                rule_id,
                data_origin=self.data_origin,
                authority_status=self.authority_status,
                temporal_group=TEMPORAL_GROUP_DEFAULT,
                source_system=SOURCE_SYSTEM,
                source_record_id=f"{sheet}!R{row}",
                standard_entity="SpatialConstraintRule",
                source_standard=STANDARD_EXTENSION,
            )
            rule: dict[str, Any] = {
                **entity,
                "ruleCode": rule_code,
                "displayName": name,
                "ruleCategory": category,
                "distanceBasis": distance_basis,
                "minDistanceM": min_distance,
                "severity": severity or "warning",
                "isActive": is_active,
                "businessExplanation": explanation,
            }
            if role_a:
                rule["roleARef"] = _reference("ManufacturingRole", role_a)
            if role_b:
                rule["roleBRef"] = _reference("ManufacturingRole", role_b)
            if max_distance is not None:
                rule["maxDistanceM"] = max_distance
            self.anchors["spatialConstraintRules"].append(rule)

    # -- 跨周期换算预检（阶段 7A-2a） -------------------------------------

    def check_period_conversions(self) -> None:
        """逐条物料按 ``metric_policy.resolve_period_conversion`` 预检跨周期换算。

        必须显式传 ``case_period_unit=self.evaluation_period``：按日案例据此启用
        ``periodsPerYear`` 参与 ``per_day ↔ per_year`` 换算与冲突检测；非按日案例不误用。

        「缺参数」与「路径设置冲突」由策略层原样给出中文说明——前者列出缺失的中文参数名，
        后者列出冲突路径与倍率，**严禁**把冲突表述为「补充缺失参数」。
        """
        case_period = str(self.evaluation_period or "")
        if not case_period:
            return
        period_conversion = self.case_fields.get("periodConversion") or {}
        periods_per_year = self.case_fields.get("periodsPerYear")
        for material in self.anchors["materialDefinitions"]:
            material_period = str(material.get("periodUnit") or case_period)
            if material_period == case_period:
                continue
            material_id = str(material.get("id") or "")
            row, name = self.material_rows.get(
                material_id,
                (0, str(material.get("displayName") or material_id)),
            )
            try:
                mp.resolve_period_conversion(
                    material_period,
                    case_period,
                    period_conversion,
                    periods_per_year=periods_per_year,
                    case_period_unit=case_period,
                )
            except mp.MetricPolicyError as exc:
                self.collector.error(
                    SHEET_MATERIALS,
                    row,
                    "产量周期",
                    f"物料「{name}」的产量周期与案例评价周期不一致，无法折算：{exc}",
                    code=exc.error_code,
                )


def _build_layout(
    parser: _WorkbookParser,
    *,
    floor_width_m: float,
    floor_length_m: float,
    include_perimeter_aisle: bool,
    collector: _Collector,
) -> tuple[dict[str, Any], list[str], list[dict[str, Any]]]:
    """把已解析工位排成 ``layout_2d``（有坐标的按坐标，缺坐标的入暂存带）。"""
    layout, staged_role_ids, preview = compose_layout_with_staging(
        [
            {
                "roleId": draft.role["id"],
                "displayName": draft.display_name,
                "widthM": draft.width_m,
                "lengthM": draft.length_m,
                "posX": draft.pos_x,
                "posY": draft.pos_y,
                "rotationDeg": draft.rotation_deg,
                "heightM": draft.height_m,
                "isLocked": draft.is_locked,
            }
            for draft in parser.roles
        ],
        floor_width_m=floor_width_m,
        floor_length_m=floor_length_m,
        include_perimeter_aisle=include_perimeter_aisle,
    )
    row_by_role = {draft.role["id"]: draft.row for draft in parser.roles}
    for item in preview:
        if not item["staged"]:
            continue
        role_id = str(item["roleId"])
        collector.warning(
            SHEET_ROLES,
            int(row_by_role.get(role_id, 0)),
            "中心X(m)",
            f"工位「{item['displayName']}」未填坐标，已自动排入暂存带"
            f"（{item['posX']:g}, {item['posY']:g}），待人工拖拽确认位置。",
        )
    return layout, staged_role_ids, preview


def _contract_issues(
    anchors: dict[str, Any],
    assumptions: dict[str, Any],
    layout: dict[str, Any] | None,
) -> list[ImportIssue]:
    """内存态契约预检（不写盘），把结构化错误转成中文问题清单。"""
    issues: list[ImportIssue] = []
    for issue in validate_anchors(anchors):
        issues.append(ImportIssue("契约校验", 0, issue.path, "error", issue.message))
    for issue in validate_assumptions(assumptions):
        issues.append(ImportIssue("契约校验", 0, issue.path, "error", issue.message))
    if layout is not None:
        for issue in validate_view(layout, "layout_2d", anchors, root_path="views/layout_2d.json"):
            issues.append(ImportIssue("契约校验", 0, issue.path, "error", issue.message))
    return issues


def _explicit_case_meta_updates(parser: _WorkbookParser) -> tuple[dict[str, Any], dict[str, float]]:
    """只取 Excel **显式填写**的口径 / 日历列；旧模板缺列或留空一律不更新（保留既有配置）。"""
    provided = parser.provided_project_labels
    fields = parser.case_fields
    meta_updates: dict[str, Any] = {}
    if "PR/FT重叠状态" in provided:
        meta_updates["prFtOverlapStatus"] = str(fields.get("prFtOverlapStatus"))
    if "默认物理来源" in provided:
        meta_updates["defaultPhysicalFlowScope"] = str(fields.get("defaultPhysicalFlowScope"))
    if "默认排名指标" in provided:
        meta_updates["defaultRankingMetric"] = str(fields.get("defaultRankingMetric"))
    if "年周期数" in provided and fields.get("periodsPerYear") is not None:
        meta_updates["periodsPerYear"] = int(fields["periodsPerYear"])
    if "周期工时(h)" in provided and fields.get("periodWorkHours") is not None:
        meta_updates["periodWorkHours"] = float(fields["periodWorkHours"])
    conversion_updates = {str(key): float(value) for key, value in (fields.get("periodConversion") or {}).items()}
    return meta_updates, conversion_updates


def _period_switch_message(existing: str, excel_period: str) -> str:
    """三段式中文提示：现状 → 必须走专用切周期治理流程 → 用户可执行的下一步。"""
    label_by_key = {key: label for label, key in PERIOD_LABELS.items()}
    existing_text = f"{label_by_key.get(existing, existing)}（{existing}）"
    excel_text = f"{label_by_key.get(excel_period, excel_period)}（{excel_period}）"
    return (
        f"禁止在 Excel 更新中切换整案评价周期：案例当前评价周期为「{existing_text}」，台账填写为「{excel_text}」。"
        "整案切周期必须走专用切周期治理流程（切周期预检 + 治理审查与签认），"
        "Excel 更新只允许在评价周期保持不变的前提下替换全案配置。"
        "请把台账「评价周期」改回与案例一致后重新预检提交，或改用切周期治理流程。"
    )


def _assert_period_unchanged(
    *,
    workspaces_dir: Path,
    target_case_id: str | None,
    excel_period: str,
    period_provided: bool,
    dry_run: bool,
    collector: _Collector,
) -> None:
    """重读**最新** ``case.yaml`` 核对评价周期；台账显式填写且不一致时一律阻断（零写盘）。

    台账「评价周期」留空视为**未企图切周期**（更新模式从不写入 ``evaluationPeriod``），
    因此不触发门禁；显式填写且与案例不一致即判定为企图借 Excel 更新静默切周期。
    """
    if not period_provided:
        return
    case_yaml = Path(workspaces_dir) / str(target_case_id or "") / "case.yaml"
    if not case_yaml.exists():
        return
    try:
        meta = yaml.safe_load(case_yaml.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise ExcelImportError(f"读取目标案例 case.yaml 失败：{type(exc).__name__}: {exc}") from exc
    existing = str(meta.get("evaluationPeriod") or "")
    if not existing or existing == str(excel_period):
        return
    message = _period_switch_message(existing, str(excel_period))
    if dry_run:
        collector.error(SHEET_PROJECT, 2, "评价周期", message, code=CODE_PERIOD_SWITCH_NOT_ALLOWED)
        return
    raise PeriodSwitchNotAllowedError(message)


def import_excel(
    data: bytes,
    *,
    filename: str,
    workspaces_dir: Path,
    dry_run: bool = True,
    mode: str = "create_case",
    target_case_id: str | None = None,
    ignore_sample_rows: bool = False,
    authority_status_default: str = "candidate_not_approved",
    include_perimeter_aisle: bool = True,
    reserved_case_ids: Collection[str] = (),
    preview_token: str | None = None,
) -> dict[str, Any]:
    """Excel 两阶段预检 / 原子导入主入口。

    返回 ``{valid, dryRun, mode, caseId, summary, issues, preview?, receiptSummary?, staleHint?}``；
    ``dry_run=True`` 时严格零写盘。

    阶段 7A-2b：``mode="update_anchors"`` 升级为**全案配置替换事务**——

    - 预检（``dry_run=True``）：只读核验并返回完整目录清单摘要 ``targetCaseVersion`` 与 ``previewToken``；
    - 正式提交（``dry_run=False``）：必须携带 ``previewToken``，并在案例目录共享写锁内完成
      「重算目录清单摘要 → 令牌比对（失配即 ``PREVIEW_STALE``）→ 禁止静默切周期 →
      暂存合并 → ``validate_case_package()`` → 原子目录替换」全程闭环，零写盘失败语义不变。
    """
    core_kwargs: dict[str, Any] = {
        "filename": filename,
        "workspaces_dir": workspaces_dir,
        "dry_run": dry_run,
        "mode": mode,
        "target_case_id": target_case_id,
        "ignore_sample_rows": ignore_sample_rows,
        "authority_status_default": authority_status_default,
        "include_perimeter_aisle": include_perimeter_aisle,
        "reserved_case_ids": reserved_case_ids,
    }
    if mode != "update_anchors":
        return _import_excel_core(data, **core_kwargs)

    target_dir = Path(workspaces_dir) / str(target_case_id or "")
    upload_sha256 = hashlib.sha256(data).hexdigest()

    if dry_run:
        result = _import_excel_core(data, **core_kwargs)
        if (target_dir / "case.yaml").exists():
            version = compute_workspace_case_version(target_dir)
            result["targetCaseVersion"] = version
            result["previewToken"] = compute_preview_token(
                target_case_id=str(target_case_id or ""),
                target_case_version=version,
                upload_sha256=upload_sha256,
                ignore_sample_rows=ignore_sample_rows,
                authority_status_default=authority_status_default,
            )
        return result

    token = str(preview_token or "").strip()
    if not token:
        raise PreviewTokenRequiredError(
            "update_anchors 正式提交必须携带 previewToken：请先以 dryRun=true 预检获取；"
            "预检后案例目录被任何写入口改动都会使令牌失效（本次零写盘、零建库）。"
        )
    if not (target_dir / "case.yaml").exists():
        # 目标不存在：沿用既有「预检即暴露目标不存在」的错误路径（零写盘）
        return _import_excel_core(data, **core_kwargs)

    # 临界区覆盖「写前检查 → 文件读写 / 暂存校验 → 原子落盘 / 目录替换结束」
    with workspace_case_write_lock(target_dir):
        current_version = compute_workspace_case_version(target_dir)
        expected = compute_preview_token(
            target_case_id=str(target_case_id or ""),
            target_case_version=current_version,
            upload_sha256=upload_sha256,
            ignore_sample_rows=ignore_sample_rows,
            authority_status_default=authority_status_default,
        )
        if expected != token:
            raise PreviewStaleError(
                "previewToken 已失效：自预检以来目标案例目录已被其他写入口改动"
                f"（当前目录清单摘要 {current_version[:12]}…）。"
                "请重新以 dryRun=true 预检后再提交（本次零写盘、零建库）。"
            )
        return _import_excel_core(data, **core_kwargs)


def _import_excel_core(
    data: bytes,
    *,
    filename: str,
    workspaces_dir: Path,
    dry_run: bool = True,
    mode: str = "create_case",
    target_case_id: str | None = None,
    ignore_sample_rows: bool = False,
    authority_status_default: str = "candidate_not_approved",
    include_perimeter_aisle: bool = True,
    reserved_case_ids: Collection[str] = (),
) -> dict[str, Any]:
    """Excel 两阶段预检 / 原子导入本体（``update_anchors`` 提交路径由调用方持有共享写锁）。"""
    if mode not in IMPORT_MODES:
        raise ExcelImportError(f"mode 仅支持 {list(IMPORT_MODES)}，收到：{mode!r}", error_code="INVALID_PARAMETER")
    if authority_status_default not in ALLOWED_AUTHORITY_DEFAULTS:
        raise ExcelImportError(
            f"authorityStatusDefault 仅支持 {list(ALLOWED_AUTHORITY_DEFAULTS)}（严禁 approved），"
            f"收到：{authority_status_default!r}",
            error_code="INVALID_PARAMETER",
        )
    if not str(filename or "").lower().endswith(ALLOWED_EXTENSIONS):
        raise ExcelImportError(f"仅支持 {'/'.join(ALLOWED_EXTENSIONS)} 文件，收到：{filename!r}")
    if len(data) > MAX_FILE_BYTES:
        raise ExcelImportError(
            f"文件大小 {len(data)} 字节超过上限 {MAX_FILE_BYTES} 字节（5 MB）。",
            error_code="FILE_TOO_LARGE",
        )

    try:
        workbook = load_workbook(io.BytesIO(data), data_only=True)
    except Exception as exc:  # noqa: BLE001 - openpyxl 抛多种解析异常
        raise ExcelImportError(f"无法解析 .xlsx 文件：{type(exc).__name__}: {exc}") from exc

    collector = _Collector()
    sample_rows = sample_rows_from_workbook(workbook) if ignore_sample_rows else {}
    sheet_rows: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    for sheet_name in (SHEET_PROJECT, SHEET_ROLES, SHEET_MATERIALS, SHEET_EQUIPMENT, SHEET_FLOWS, SHEET_RULES):
        if sheet_name not in workbook.sheetnames:
            collector.error(sheet_name, 1, "-", f"缺少页签 {sheet_name}，请使用标准 6 页签模板。")
            continue
        sheet_rows[sheet_name] = _read_sheet_rows(
            workbook[sheet_name],
            sheet_name,
            skip_rows=sample_rows.get(sheet_name, set()),
            collector=collector,
        )
    if collector.has_errors:
        return _result(
            collector=collector,
            dry_run=dry_run,
            mode=mode,
            case_id=target_case_id,
            summary={"caseId": target_case_id, "note": "页签或表头缺失，未进入内容解析。"},
        )

    parser = _WorkbookParser(
        authority_status=authority_status_default,
        floor_dims=None,
    )
    parser.parse_project(sheet_rows[SHEET_PROJECT])
    if mode == "update_anchors":
        # 阶段 7A-2b：禁止借 Excel 更新静默切换整案评价周期（重读最新 case.yaml，零写盘）
        _assert_period_unchanged(
            workspaces_dir=Path(workspaces_dir),
            target_case_id=target_case_id,
            excel_period=parser.evaluation_period,
            period_provided=parser.evaluation_period_provided,
            dry_run=dry_run,
            collector=parser.collector,
        )
    floor_width = float(parser.case_fields.get("floorWidthM") or 0.0)
    floor_length = float(parser.case_fields.get("floorLengthM") or 0.0)
    if mode == "create_case" and floor_width > 0 and floor_length > 0:
        # 更新主锚点模式保留目标案例既有厂房与坐标，不做越界校验
        parser.floor_dims = (floor_width, floor_length)

    parser.parse_roles(sheet_rows[SHEET_ROLES])
    parser.parse_materials(sheet_rows[SHEET_MATERIALS])
    parser.parse_equipment(sheet_rows[SHEET_EQUIPMENT])
    parser.parse_flows(sheet_rows[SHEET_FLOWS])
    parser.parse_rules(sheet_rows[SHEET_RULES])
    if mode == "create_case":
        # 阶段 7A-2a：落盘前逐物料预检跨周期换算（缺参 / 冲突一律在导入层阻断，零写盘）
        parser.check_period_conversions()

    collector = parser.collector
    if mode == "update_anchors":
        case_id = str(target_case_id or "")
        if not case_id:
            collector.error(SHEET_PROJECT, 2, "案例编号", "更新主锚点模式必须提供 targetCaseId。")
        elif not (Path(workspaces_dir) / case_id / "case.yaml").exists():
            # 预检阶段就要暴露目标案例不存在，避免「预检通过、落盘才 404」
            collector.error(
                SHEET_PROJECT,
                2,
                "案例编号",
                f"工作区不存在可更新的案例「{case_id}」，请先新建或导入该案例。",
            )
    else:
        case_id = str(parser.case_fields.get("caseId") or "")

    conflict_message: str | None = None
    if mode == "create_case" and case_id:
        if case_id in set(reserved_case_ids):
            conflict_message = f"案例编号「{case_id}」与只读基准/示例案例重名，请更换编号。"
        elif (Path(workspaces_dir) / case_id).exists():
            conflict_message = (
                f"工作区已存在案例「{case_id}」，如需更新主锚点请改用 update_anchors 模式。"
            )
        if conflict_message:
            collector.error(SHEET_PROJECT, 2, "案例编号", conflict_message)

    layout: dict[str, Any] | None = None
    staged_role_ids: list[str] = []
    preview: list[dict[str, Any]] = []
    if mode == "create_case":
        if floor_width > 0 and floor_length > 0:
            layout, staged_role_ids, preview = _build_layout(
                parser,
                floor_width_m=floor_width,
                floor_length_m=floor_length,
                include_perimeter_aisle=include_perimeter_aisle,
                collector=collector,
            )
        else:
            collector.error(SHEET_PROJECT, 2, "厂房宽(m)", "厂房宽高无效，无法生成平面布局。")
    collector.issues.extend(_contract_issues(parser.anchors, parser.assumptions, layout))

    summary: dict[str, Any] = {
        "caseId": case_id,
        "caseName": parser.case_fields.get("caseName"),
        "floorWidthM": parser.case_fields.get("floorWidthM"),
        "floorLengthM": parser.case_fields.get("floorLengthM"),
        "dataOrigin": parser.data_origin,
        "authorityStatusDefault": authority_status_default,
        "roleCount": len(parser.anchors["manufacturingRoles"]),
        "materialCount": len(parser.anchors["materialDefinitions"]),
        "equipmentCount": len(parser.anchors["handlingEquipmentProfiles"]),
        "flowCount": len(parser.anchors["materialFlowSpecs"]),
        "ruleCount": len(parser.anchors["spatialConstraintRules"]),
        "evaluatorCount": len(parser.anchors["evaluatorProfiles"]),
        "stagedRoleIds": staged_role_ids,
        "stagedRoleCount": len(staged_role_ids),
        **collector.counts(),
    }
    if staged_role_ids:
        summary["warnings"] = [
            f"{len(staged_role_ids)} 个工位未填坐标，已自动排入暂存带，待人工拖拽确认位置。"
        ]
    if mode == "update_anchors":
        summary["staleHint"] = (
            "本次更新已替换全案配置：历史治理签认将自动过期为 stale（按输入哈希比对），需重新发起审查与签认；"
            "既有 Simio 仿真校准同步失效（isStale=true），需重新导出标准包并回传仿真结果。"
        )
        if any(draft.pos_x is not None for draft in parser.roles):
            summary.setdefault("warnings", []).append(
                "更新主锚点模式下新增工位一律排入暂存带，台账中填写的中心坐标不会采用。"
            )

    if collector.has_errors:
        if conflict_message is not None and not dry_run:
            # 非预检模式下重名直接按 409 冲突处理（零写盘）
            raise CaseConflictError(conflict_message)
        return _result(collector=collector, dry_run=dry_run, mode=mode, case_id=case_id, summary=summary)

    result = _result(collector=collector, dry_run=dry_run, mode=mode, case_id=case_id, summary=summary)
    if dry_run:
        preview_payload: dict[str, Any] = {
            "caseId": case_id,
            "caseName": parser.case_fields.get("caseName"),
            "floorWidthM": parser.case_fields.get("floorWidthM"),
            "floorLengthM": parser.case_fields.get("floorLengthM"),
            "anchorCounts": {
                key: len(parser.anchors[key]) for key in parser.anchors if isinstance(parser.anchors[key], list)
            },
            "stagedRoleIds": staged_role_ids,
        }
        if layout is not None:
            preview_payload["placements"] = preview
            preview_payload["aisle"] = {
                "nodeCount": len(layout["aisleGraph"]["nodes"]),
                "edgeCount": len(layout["aisleGraph"]["edges"]),
            }
        result["preview"] = preview_payload
        return result

    if mode == "create_case":
        files = case_files(
            case_meta=build_case_meta(
                case_id=case_id,
                case_name=str(parser.case_fields["caseName"]),
                floor_width_m=float(floor_width),
                floor_length_m=float(floor_length),
                evaluation_period=parser.evaluation_period,
                period_work_hours=float(parser.case_fields["periodWorkHours"]),
                periods_per_year=int(parser.case_fields["periodsPerYear"]),
                target_utilization=float(parser.case_fields["targetUtilization"]),
                data_origin=parser.data_origin,
                pr_ft_overlap_status=str(parser.case_fields.get("prFtOverlapStatus") or mp.OVERLAP_UNKNOWN),
                default_physical_flow_scope=str(parser.case_fields.get("defaultPhysicalFlowScope") or mp.SCOPE_AUTO),
                default_ranking_metric=str(parser.case_fields.get("defaultRankingMetric") or mp.RANKING_METRIC_AUTO),
                period_conversion=parser.case_fields.get("periodConversion"),
            ),
            anchors=parser.anchors,
            assumptions=parser.assumptions,
            scenarios={
                BASELINE_SCENARIO_ID: {
                    "meta": build_scenario_meta(data_origin=parser.data_origin),
                    "views": {"layout_2d": layout},
                }
            },
        )
        case_dir = write_case_package(workspaces_dir, case_id, files)
        receipt_summary, eval_warnings = initial_receipt_summary(case_dir)
        result["receiptSummary"] = receipt_summary
        result["summary"]["evaluationWarnings"] = eval_warnings
        return result

    role_dims = {draft.role["id"]: (draft.width_m, draft.length_m) for draft in parser.roles}
    # 阶段 7A-2b：只合并 Excel 显式填写的口径 / 日历列，旧模板缺列一律保留目标案例既有配置
    case_meta_updates, period_conversion_updates = _explicit_case_meta_updates(parser)
    # 更新模式只替换主锚点，保留目标案例既有 assumptions（6 页签台账不含假设数据，避免误删）
    update_summary = update_workspace_case_anchors(
        workspaces_dir,
        case_id,
        anchors=parser.anchors,
        assumptions=None,
        role_dims=role_dims,
        case_meta_updates=case_meta_updates,
        period_conversion_updates=period_conversion_updates,
    )
    result["summary"].update(
        {
            "addedRoleIds": update_summary["addedRoleIds"],
            "removedRoleIds": update_summary["removedRoleIds"],
            "stagedRoleIds": update_summary["stagedRoleIds"],
            "stagedRoleCount": len(update_summary["stagedRoleIds"]),
            "keptPlacementCount": update_summary["keptPlacementCount"],
            "scenarioIds": update_summary["scenarioIds"],
            "staleHint": update_summary["staleHint"],
        }
    )
    result["summary"].setdefault("warnings", []).extend(update_summary["warnings"])
    receipt_summary, eval_warnings = initial_receipt_summary(Path(workspaces_dir) / case_id)
    result["receiptSummary"] = receipt_summary
    result["summary"]["evaluationWarnings"] = eval_warnings
    return result


def _result(
    *,
    collector: _Collector,
    dry_run: bool,
    mode: str,
    case_id: str | None,
    summary: dict[str, Any],
) -> dict[str, Any]:
    return {
        "valid": not collector.has_errors,
        "dryRun": dry_run,
        "mode": mode,
        "caseId": case_id,
        "summary": summary,
        "issues": [issue.to_dict() for issue in collector.issues],
    }


__all__ = [
    "ALLOWED_AUTHORITY_DEFAULTS",
    "ExcelImportError",
    "ImportIssue",
    "MAX_FILE_BYTES",
    "PeriodSwitchNotAllowedError",
    "PreviewStaleError",
    "PreviewTokenRequiredError",
    "SOURCE_SYSTEM",
    "import_excel",
]
