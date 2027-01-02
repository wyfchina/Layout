"""阶段 6A-1 任务二：计划 vs 实际物流偏差诊断与中文模板导出。

职责（全部只读，不写盘、不入 SQLite）：

1. :func:`export_actual_logistics_template_bytes` —— 用 ``openpyxl`` 内存生成中文 ``.xlsx`` 模板
   （`实际搬运台账` + `填写说明` 两个页签），可带 3–5 条来自当前案例的真实示例行；
2. :func:`parse_actual_logistics_file` —— ``.xlsx`` / ``.csv`` / ``.json`` 三格式解析（含
   `CDM_UNS` 实际快照集合的白名单字段抽取），统一大小门禁与错误码；
3. :func:`compare_actual_with_plan` —— 工位匹配、数据来源可信度映射、有向工位对偏差分类
   （`UNPLANNED_ROUTE` / `SURGE_OVER_PLAN` / `UNDER_PLAN` / `MATCHED`）与通道距离 / 负荷映射。

诚实口径：未命中工位、起终点相同、车次非有限正数的行**一律进 ``unmatchedRows[]``**，绝不静默丢弃；
所有核查提示只给方向、不做武断归因。
"""

from __future__ import annotations

import csv
import io
import json
import math
from collections.abc import Mapping, Sequence
from typing import Any

from openpyxl import Workbook, load_workbook

from engine.parsers.case_loader import CasePackage, ScenarioPackage
from engine.solvers import geometry as geo
from engine.solvers import metric_policy as mp
from engine.solvers import metrics as mx
from engine.solvers import routing as rt
from engine.solvers.evaluator import (
    _resolve_port_point,
    assert_anchor_period_conversion,
    resolve_effective_config,
)

#: 上传文件大小上限（5 MB）
MAX_ACTUAL_FILE_BYTES = 5 * 1024 * 1024
#: 支持的扩展名
SUPPORTED_EXTENSIONS: frozenset[str] = frozenset({".xlsx", ".csv", ".json"})
#: 模板页签名
SHEET_LEDGER = "实际搬运台账"
SHEET_GUIDE = "填写说明"
#: 台账列头（业务中文，顺序即模板列序）
LEDGER_HEADERS: tuple[str, ...] = (
    "起点工位",
    "终点工位",
    "实际周期车次",
    "搬运方式/设备（可选）",
    "数据来源（可选）",
    "备注（可选）",
)
#: 模板示例行上限
MAX_SAMPLE_ROWS = 5

#: 数据来源等级（工程码 → 中文标签），缺省取最后一项
SOURCE_LEVELS: tuple[tuple[str, str], ...] = (
    ("wms_task", "实际业务记录"),
    ("rtls_track", "实际观测"),
    ("mes_completion", "生产推算"),
    ("field_survey", "现场调查"),
    ("manual_estimate", "待确认估算"),
)
DEFAULT_SOURCE_LEVEL = "manual_estimate"
#: 英文枚举与中文别名 → 工程码
SOURCE_ALIASES: dict[str, str] = {
    "wms_task": "wms_task",
    "wmstask": "wms_task",
    "实际业务记录": "wms_task",
    "rtls_track": "rtls_track",
    "rtlstrack": "rtls_track",
    "实际观测": "rtls_track",
    "mes_completion": "mes_completion",
    "mescompletion": "mes_completion",
    "生产推算": "mes_completion",
    "field_survey": "field_survey",
    "fieldsurvey": "field_survey",
    "现场调查": "field_survey",
    "manual_estimate": "manual_estimate",
    "manualestimate": "manual_estimate",
    "待确认估算": "manual_estimate",
}

#: 偏差分类（工程码 → 中文标签）
DEVIATION_LABELS: dict[str, str] = {
    "UNPLANNED_ROUTE": "计划外路线",
    "SURGE_OVER_PLAN": "超计划搬运",
    "UNDER_PLAN": "低于计划",
    "MATCHED": "基本一致",
}
#: 偏差分类的中文核查方向提示（只给方向，不做归因）
DEVIATION_HINTS: dict[str, str] = {
    "UNPLANNED_ROUTE": "计划中不存在该有向路线，建议核查是否存在返工回流、临时转运、空容器回送或漏建工艺路线。",
    "SURGE_OVER_PLAN": "实际车次显著高于计划，建议核查包装缩量、未满载拆单配送、多次中转或统计口径差异。",
    "UNDER_PLAN": "实际车次显著低于计划，建议核查订单减量、合批配送、跨班次结转或漏记搬运任务。",
    "MATCHED": "实际与计划偏差在阈值内，属正常波动区间，无需重点排查。",
}
REWORK_HINT = "疑似返工/逆流，建议核查返工回流或空容器回收。"

#: 偏差阈值允许区间（百分比）
DEVIATION_THRESHOLD_RANGE: tuple[float, float] = (1.0, 200.0)
DEFAULT_DEVIATION_THRESHOLD_PCT = 25.0

#: `CDM_UNS` 实际快照集合名（白名单）
SNAPSHOT_COLLECTIONS: tuple[str, ...] = ("actualTrips", "materialFlows", "fromToTrips")

_FROM_KEYS = frozenset(
    {
        "起点工位",
        "起点",
        "起始工位",
        "from",
        "fromstation",
        "fromrole",
        "fromroleref",
        "fromroleid",
        "fromname",
        "startstation",
        "source",
    }
)
_TO_KEYS = frozenset(
    {
        "终点工位",
        "终点",
        "目的工位",
        "to",
        "tostation",
        "torole",
        "toroleref",
        "toroleid",
        "toname",
        "endstation",
        "target",
    }
)
_TRIPS_KEYS = frozenset(
    {
        "实际周期车次",
        "实际车次",
        "车次",
        "周期车次",
        "actualtrips",
        "trips",
        "tripcount",
        "actualtripcount",
        "tripsperperiod",
        "actualtripsperperiod",
        "tripcountperperiod",
    }
)
_EQUIPMENT_KEYS = frozenset(
    {
        "搬运方式/设备",
        "搬运方式",
        "设备",
        "搬运设备",
        "equipment",
        "equipmentid",
        "equipmentprofile",
        "equipmentprofileref",
        "transportmode",
    }
)
_SOURCE_KEYS = frozenset({"数据来源", "来源", "source", "datasource"})
_REMARK_KEYS = frozenset({"备注", "说明", "remark", "note", "notes"})


class ActualLogisticsError(Exception):
    """实际物流台账文件级错误，由接口层按 ``error_code`` 转 400 / 413 / 422。"""

    def __init__(self, message: str, *, error_code: str = "INVALID_ACTUAL_FILE"):
        super().__init__(message)
        self.error_code = error_code


# ---------------------------------------------------------------------------
# 通用小工具
# ---------------------------------------------------------------------------


def _norm_key(value: Any) -> str:
    text = str(value or "").strip()
    for suffix in ("（可选）", "(可选)", "（可空）", "(可空)"):
        text = text.replace(suffix, "")
    text = text.strip().lower()
    for char in (" ", "\t", "　", "_", "-"):
        text = text.replace(char, "")
    return text


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, Mapping):
        for key in ("displayName", "name", "label", "roleCode", "id", "code"):
            if key in value and value[key] is not None:
                return str(value[key]).strip()
        return ""
    return str(value).strip()


def _as_number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return number if math.isfinite(number) else None
    text = str(value).strip().replace(",", "")
    if not text:
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (int, float, str)):
        return value
    return str(value)


def _round(value: float | None) -> float | None:
    return None if value is None else round(float(value), 6)


def _pct_delta(base: float, candidate: float) -> float | None:
    if base <= 0:
        return None
    return (candidate - base) / base * 100.0


def _resolve_source_level(raw: Any) -> tuple[str, bool]:
    """返回 ``(工程码, 是否命中别名表)``；未命中时回退缺省等级。"""
    key = _norm_key(raw)
    if not key:
        return DEFAULT_SOURCE_LEVEL, True
    level = SOURCE_ALIASES.get(key)
    if level is None:
        return DEFAULT_SOURCE_LEVEL, False
    return level, True


def _source_label(level: str) -> str:
    for code, label in SOURCE_LEVELS:
        if code == level:
            return label
    return level


# ---------------------------------------------------------------------------
# 中文模板导出
# ---------------------------------------------------------------------------


def _resolve_sources(
    case: CasePackage,
    scenario: ScenarioPackage | None,
    *,
    subjective_mode: str | None = None,
    flow_scope: str | None = None,
) -> mp.EffectiveLogisticsSources:
    """计划实际对账属「需确定来源的动作」：PR/FT 未定即抛 ``AMBIGUOUS_PR_FT_OVERLAP``。

    ``scenario`` 缺省（模板导出）时按案例默认口径裁决，样表与计划聚合保持同一选择。
    """
    if scenario is None:
        scenario = next(iter(case.scenarios.values()), None)
    if scenario is None:  # pragma: no cover - 防御性（案例必有情景）
        return mp.resolve_effective_logistics_sources(
            case.anchors, case.case_meta, request_scope=flow_scope, require_resolved_physical=True
        )
    return resolve_effective_config(
        case,
        scenario,
        subjective_mode=subjective_mode,
        flow_scope=flow_scope,
        require_resolved_physical=True,
        require_complete_conversion=True,
    )["sources"]


def _sample_rows(
    case: CasePackage, *, allowed_types: set[str] | None = None
) -> list[dict[str, Any]]:
    """从当前案例的生效物理搬运流线生成示例行（真实中文工位名 + 调整过的示例车次）。

    阶段 7A-1：主观关系（SU）与非生效来源的物理流线一律不进样表，样表与计划聚合、
    Simio 搬运需求行使用同一来源选择。
    """
    assert_anchor_period_conversion(
        case.anchors, case.case_meta, action="计划实际对账样表生成"
    )
    computed_flows, _aggregates, _warnings, _applied, _errors = mx.compute_flow_states_detailed(
        case.anchors, case.case_meta
    )
    roles = {str(r["id"]): r for r in case.anchors.get("manufacturingRoles", [])}
    equipments = {str(e["id"]): e for e in case.anchors.get("handlingEquipmentProfiles", [])}

    rows: list[dict[str, Any]] = []
    for cf in computed_flows:
        if cf.flow_type == "subjective_opinion":
            continue
        if allowed_types is not None and cf.flow_type not in allowed_types:
            continue
        if cf.from_role_id == cf.to_role_id:
            continue
        from_name = str(roles.get(cf.from_role_id, {}).get("displayName", cf.from_role_id))
        to_name = str(roles.get(cf.to_role_id, {}).get("displayName", cf.to_role_id))
        equipment_name = ""
        if cf.equipment_profile_id:
            equipment_name = str(
                equipments.get(cf.equipment_profile_id, {}).get("displayName", cf.equipment_profile_id)
            )
        rows.append(
            {
                "from": from_name,
                "to": to_name,
                "trips": round(float(cf.intensity) * 1.15, 1),
                "equipment": equipment_name,
                "source": "实际业务记录",
                "remark": "示例行，导入前请替换为真实台账数据",
            }
        )
        if len(rows) >= MAX_SAMPLE_ROWS:
            break
    return rows


def export_actual_logistics_template_bytes(
    case: CasePackage, *, with_samples: bool = True, flow_scope: str | None = None
) -> bytes:
    """生成中文实际搬运台账模板（内存 ``.xlsx``，零写盘）。

    阶段 7A-1：样表按生效物理来源生成；来源未定（PR/FT 未确认互不重叠）时抛
    ``AMBIGUOUS_PR_FT_OVERLAP``，由接口层转 422，绝不静默择一。
    """
    sources = _resolve_sources(case, None, flow_scope=flow_scope)
    allowed_types = set(sources.active_physical_flow_types)
    workbook = Workbook()
    ledger = workbook.active
    ledger.title = SHEET_LEDGER
    ledger.append(list(LEDGER_HEADERS))
    if with_samples:
        for row in _sample_rows(case, allowed_types=allowed_types):
            ledger.append(
                [
                    row["from"],
                    row["to"],
                    row["trips"],
                    row["equipment"],
                    row["source"],
                    row["remark"],
                ]
            )

    guide = workbook.create_sheet(SHEET_GUIDE)
    roles = [str(r.get("displayName", r["id"])) for r in case.anchors.get("manufacturingRoles", [])]
    equipments = [
        str(e.get("displayName", e["id"])) for e in case.anchors.get("handlingEquipmentProfiles", [])
    ]
    guide.append(["实际搬运台账填写说明"])
    guide.append(["1. 每行填写一条有向搬运记录：起点工位、终点工位、实际周期车次为必填。"])
    guide.append(["2. 实际周期车次必须为大于 0 的有限数值（单位：趟/周期）。"])
    guide.append(["3. 起点与终点不能是同一个工位。"])
    guide.append(["4. 可选列留空即可；数据来源缺省按「待确认估算」处理。"])
    guide.append([f"可用工位（中文名）：{'、'.join(roles) if roles else '（当前案例未登记工位）'}"])
    guide.append([f"可用搬运设备（中文名）：{'、'.join(equipments) if equipments else '（当前案例未登记设备）'}"])
    guide.append([f"数据来源可填：{' / '.join(label for _code, label in SOURCE_LEVELS)}"])

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# 多格式解析
# ---------------------------------------------------------------------------


def _records_from_table(rows: Sequence[Sequence[Any]]) -> list[dict[str, Any]]:
    """把「首行为列头」的二维表转为原始记录列表。"""
    if not rows:
        return []
    header = [str(cell or "").strip() for cell in rows[0]]
    normalized = [_norm_key(cell) for cell in header]

    def column_index(keys: frozenset[str]) -> int | None:
        for index, key in enumerate(normalized):
            if key and key in keys:
                return index
        return None

    from_idx = column_index(_FROM_KEYS)
    to_idx = column_index(_TO_KEYS)
    trips_idx = column_index(_TRIPS_KEYS)
    if from_idx is None or to_idx is None or trips_idx is None:
        raise ActualLogisticsError(
            "台账缺少必需列：起点工位、终点工位、实际周期车次。请使用模板列头或英文等价列头。",
            error_code="INVALID_ACTUAL_FILE",
        )
    equipment_idx = column_index(_EQUIPMENT_KEYS)
    source_idx = column_index(_SOURCE_KEYS)
    remark_idx = column_index(_REMARK_KEYS)

    records: list[dict[str, Any]] = []
    for row_no, row in enumerate(rows[1:], start=2):
        cells = list(row)
        if not any(str(cell).strip() for cell in cells if cell is not None):
            continue

        def cell(index: int | None) -> Any:
            if index is None or index >= len(cells):
                return None
            return cells[index]

        records.append(
            {
                "rowNo": row_no,
                "rawFrom": _as_text(cell(from_idx)),
                "rawTo": _as_text(cell(to_idx)),
                "rawTrips": cell(trips_idx),
                "rawEquipment": _as_text(cell(equipment_idx)),
                "rawSource": _as_text(cell(source_idx)),
                "rawRemark": _as_text(cell(remark_idx)),
            }
        )
    return records


def _parse_xlsx(raw: bytes) -> list[dict[str, Any]]:
    try:
        workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001 - openpyxl 异常种类多，统一转文件级错误
        raise ActualLogisticsError(
            f"无法解析 .xlsx 台账文件：{type(exc).__name__}: {exc}", error_code="INVALID_ACTUAL_FILE"
        ) from exc
    try:
        sheet = workbook[SHEET_LEDGER] if SHEET_LEDGER in workbook.sheetnames else workbook.worksheets[0]
        rows = [list(row) for row in sheet.iter_rows(values_only=True)]
    finally:
        workbook.close()
    return _records_from_table(rows)


def _decode_csv(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "gb18030", "cp1252"):
        try:
            text = raw.decode(encoding)
        except UnicodeDecodeError:
            continue
        return text.replace("\r\n", "\n").replace("\r", "\n")
    raise ActualLogisticsError(
        "无法识别 CSV 文件编码，请另存为 UTF-8 或 GB18030 编码后重试。",
        error_code="INVALID_ACTUAL_FILE",
    )


def _parse_csv(raw: bytes) -> list[dict[str, Any]]:
    text = _decode_csv(raw)
    try:
        rows = list(csv.reader(io.StringIO(text)))
    except csv.Error as exc:
        raise ActualLogisticsError(f"CSV 解析失败：{exc}", error_code="INVALID_ACTUAL_FILE") from exc
    return _records_from_table(rows)


def _json_records(items: Sequence[Any], *, start_row: int = 1) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for offset, item in enumerate(items):
        if not isinstance(item, Mapping):
            raise ActualLogisticsError(
                f"第 {start_row + offset} 条记录不是 JSON 对象，无法解析。", error_code="INVALID_ACTUAL_FILE"
            )
        normalized = {_norm_key(key): value for key, value in item.items()}

        def pick(keys: frozenset[str]) -> Any:
            for key, value in normalized.items():
                if key in keys and value is not None:
                    return value
            return None

        records.append(
            {
                "rowNo": start_row + offset,
                "rawFrom": _as_text(pick(_FROM_KEYS)),
                "rawTo": _as_text(pick(_TO_KEYS)),
                "rawTrips": pick(_TRIPS_KEYS),
                "rawEquipment": _as_text(pick(_EQUIPMENT_KEYS)),
                "rawSource": _as_text(pick(_SOURCE_KEYS)),
                "rawRemark": _as_text(pick(_REMARK_KEYS)),
            }
        )
    return records


def _parse_json(raw: bytes) -> list[dict[str, Any]]:
    try:
        payload = json.loads(raw.decode("utf-8-sig"))
    except Exception as exc:  # noqa: BLE001 - json 解码异常种类多
        raise ActualLogisticsError(
            f"无法解析 JSON 台账文件：{type(exc).__name__}: {exc}", error_code="INVALID_ACTUAL_FILE"
        ) from exc

    if isinstance(payload, list):
        return _json_records(payload)

    if not isinstance(payload, Mapping):
        raise ActualLogisticsError("JSON 根节点必须是对象或数组。", error_code="INVALID_ACTUAL_FILE")

    records = payload.get("records")
    if isinstance(records, Sequence) and not isinstance(records, (str, bytes)):
        return _json_records(list(records))

    collected: list[dict[str, Any]] = []
    found = False
    for name in SNAPSHOT_COLLECTIONS:
        value = payload.get(name)
        if value is None:
            continue
        found = True
        items = list(value) if isinstance(value, Sequence) and not isinstance(value, (str, bytes)) else [value]
        collected.extend(_json_records(items, start_row=len(collected) + 1))
    if not found:
        raise ActualLogisticsError(
            "JSON 台账缺少 records 数组，也未找到 actualTrips / materialFlows / fromToTrips 集合。",
            error_code="INVALID_ACTUAL_FILE",
        )
    return collected


def parse_actual_logistics_file(raw_bytes: bytes, *, filename: str) -> list[dict[str, Any]]:
    """按扩展名解析上传台账，返回统一结构的原始记录列表（尚未做工位匹配）。"""
    raw = bytes(raw_bytes or b"")
    if len(raw) > MAX_ACTUAL_FILE_BYTES:
        raise ActualLogisticsError(
            f"文件大小 {len(raw)} 字节超过上限 {MAX_ACTUAL_FILE_BYTES} 字节（5 MB）。",
            error_code="FILE_TOO_LARGE",
        )
    name = str(filename or "").strip()
    suffix = name[name.rfind(".") :].lower() if "." in name else ""
    if suffix not in SUPPORTED_EXTENSIONS:
        raise ActualLogisticsError(
            f"不支持的文件类型「{suffix or '（无扩展名）'}」，仅支持 .xlsx / .csv / .json。",
            error_code="UNSUPPORTED_EXTENSION",
        )
    if not raw:
        raise ActualLogisticsError("上传文件为空。", error_code="INVALID_ACTUAL_FILE")

    if suffix == ".xlsx":
        return _parse_xlsx(raw)
    if suffix == ".csv":
        return _parse_csv(raw)
    return _parse_json(raw)


# ---------------------------------------------------------------------------
# 计划 vs 实际偏差诊断
# ---------------------------------------------------------------------------


def _role_lookup(anchors: dict[str, Any]) -> dict[str, str]:
    """工位匹配表：``displayName`` → ``roleCode`` → ``id``（首尾去空白，声明顺序优先）。"""
    lookup: dict[str, str] = {}
    for role in anchors.get("manufacturingRoles", []):
        role_id = str(role["id"])
        for key in (
            str(role.get("displayName", "")).strip(),
            str(role.get("roleCode", "")).strip(),
            role_id.strip(),
        ):
            if key and key not in lookup:
                lookup[key] = role_id
    return lookup


def _equipment_lookup(anchors: dict[str, Any]) -> dict[str, str]:
    lookup: dict[str, str] = {}
    for equipment in anchors.get("handlingEquipmentProfiles", []):
        equipment_id = str(equipment["id"])
        for key in (
            str(equipment.get("displayName", "")).strip(),
            str(equipment.get("profileCode", "")).strip(),
            equipment_id.strip(),
        ):
            if key and key not in lookup:
                lookup[key] = equipment_id
    return lookup


def _planned_pairs(
    case: CasePackage,
    subjective_mode: str | None,
    *,
    allowed_types: set[str] | None = None,
) -> tuple[dict[tuple[str, str], float], dict[tuple[str, str], str | None], dict[tuple[str, str], tuple[str | None, str | None]]]:
    """聚合当前情景的计划车次（仅生效物理来源，排除主观关系流与非生效来源）。

    同时登记每个有向工位对的首条计划流线设备与端口 ID，供距离映射复用阶段 1 同一寻路口径。
    """
    assert_anchor_period_conversion(
        case.anchors,
        case.case_meta,
        subjective_mode=subjective_mode,
        action="计划实际对账",
    )
    computed_flows, _aggregates, _warnings, _applied, _errors = mx.compute_flow_states_detailed(
        case.anchors, case.case_meta, subjective_mode=subjective_mode
    )
    planned: dict[tuple[str, str], float] = {}
    planned_equipment: dict[tuple[str, str], str | None] = {}
    planned_ports: dict[tuple[str, str], tuple[str | None, str | None]] = {}
    for cf in computed_flows:
        if cf.flow_type == "subjective_opinion":
            continue
        if allowed_types is not None and cf.flow_type not in allowed_types:
            continue
        key = (cf.from_role_id, cf.to_role_id)
        planned[key] = planned.get(key, 0.0) + float(cf.intensity)
        planned_equipment.setdefault(key, cf.equipment_profile_id)
        planned_ports.setdefault(key, (cf.from_port_id, cf.to_port_id))
    return planned, planned_equipment, planned_ports


def _classify(planned: float, actual: float, threshold: float) -> str:
    if planned <= 0:
        return "UNPLANNED_ROUTE"
    delta_pct = (actual - planned) / planned * 100.0
    if delta_pct >= threshold:
        return "SURGE_OVER_PLAN"
    if delta_pct <= -threshold:
        return "UNDER_PLAN"
    return "MATCHED"


def compare_actual_with_plan(
    case: CasePackage,
    scenario: ScenarioPackage,
    raw_bytes: bytes,
    *,
    filename: str,
    deviation_threshold_pct: float = DEFAULT_DEVIATION_THRESHOLD_PCT,
    subjective_mode: str | None = None,
    flow_scope: str | None = None,
) -> dict[str, Any]:
    """解析上传台账并与当前情景计划车次做偏差诊断（纯内存，零写盘）。

    返回结构::

        {caseId, scenarioId, fileName, rowCount, matchedRowCount, unmatchedRows[],
         trustSummary[], deviationThresholdPct, deviations[], summary,
         distance, unreachableActualPairs[], unreachablePlannedPairs[],
         edgeDeviations[], warnings[]}

    距离双口径（阶段 5A–6A 审计 P1-01）：

    - ``distance.fullPlannedTotalDistanceM``（兼容键 ``plannedTotalDistanceM``）为**全计划客观总距**，
      遍历全部可达计划路线（沿用计划设备与计划端口），``distanceDeltaPct`` / ``fullDistanceDeltaPct``
      对应全量偏差；
    - ``distance.coveredPlannedTotalDistanceM`` 为**已覆盖同范围计划总距**（仅实际台账中出现过的
      已匹配可达工位对，计划与实际共用同一距离），``coveredDistanceDeltaPct`` 为同范围偏差；
    - ``plannedPairCount`` / ``coveredPlannedPairCount`` / ``plannedRouteCoveragePct`` /
      ``plannedTripsCoveragePct`` / ``isPartialSample`` 为计划覆盖率口径；部分抽样时在 ``warnings``
      追加中文提示，绝不把抽样计划距离当作全厂总计划距离展示。

    阈值或参数非法时抛 :class:`ValueError`；文件级错误抛 :class:`ActualLogisticsError`。

    阶段 7A-1：计划聚合按生效物理来源裁决（``require_resolved_physical=True``），样表、
    计划聚合与 Simio 搬运需求行同一选择；SU 不计入计划车次与物理距离。
    """
    if isinstance(deviation_threshold_pct, bool) or not isinstance(deviation_threshold_pct, (int, float)):
        raise ValueError("偏差阈值 deviationThresholdPct 必须是数值。")
    threshold = float(deviation_threshold_pct)
    low, high = DEVIATION_THRESHOLD_RANGE
    if not math.isfinite(threshold) or threshold < low or threshold > high:
        raise ValueError(f"偏差阈值 deviationThresholdPct 必须落在 [{low}, {high}] 区间内，收到：{threshold}。")

    records = parse_actual_logistics_file(raw_bytes, filename=filename)

    sources = _resolve_sources(case, scenario, subjective_mode=subjective_mode, flow_scope=flow_scope)
    allowed_types = set(sources.active_physical_flow_types)

    anchors = case.anchors
    roles = {str(r["id"]): r for r in anchors.get("manufacturingRoles", [])}
    role_by_key = _role_lookup(anchors)
    equipment_by_key = _equipment_lookup(anchors)
    equipment_profiles = {str(e["id"]): e for e in anchors.get("handlingEquipmentProfiles", [])}
    default_equipment_id = next(iter(equipment_profiles), None)

    warnings: list[str] = []
    unmatched_rows: list[dict[str, Any]] = []
    matched: list[dict[str, Any]] = []

    for record in records:
        raw_from = str(record["rawFrom"] or "").strip()
        raw_to = str(record["rawTo"] or "").strip()
        raw_trips = record["rawTrips"]
        from_id = role_by_key.get(raw_from)
        to_id = role_by_key.get(raw_to)
        trips = _as_number(raw_trips)

        reason = ""
        if not raw_from or not raw_to:
            reason = "缺少起点工位或终点工位。"
        elif from_id is None:
            reason = f"起点工位「{raw_from}」未在当前案例中登记。"
        elif to_id is None:
            reason = f"终点工位「{raw_to}」未在当前案例中登记。"
        elif from_id == to_id:
            reason = "起点与终点不能是同一个工位。"
        elif trips is None or trips <= 0:
            reason = f"实际周期车次必须为大于 0 的有限数值，收到：{raw_trips!r}。"

        if reason:
            unmatched_rows.append(
                {
                    "rowNo": record["rowNo"],
                    "rawFrom": raw_from,
                    "rawTo": raw_to,
                    "rawTrips": _json_safe(raw_trips),
                    "reason": reason,
                }
            )
            continue

        raw_equipment = str(record["rawEquipment"] or "").strip()
        equipment_id = equipment_by_key.get(raw_equipment) if raw_equipment else None
        if raw_equipment and equipment_id is None:
            warnings.append(f"台账中的搬运设备「{raw_equipment}」未在当前案例中登记，已回退到该工位对的计划设备。")

        level, known_source = _resolve_source_level(record["rawSource"])
        if not known_source:
            warnings.append(
                f"台账中的数据来源「{record['rawSource']}」无法识别，已按「{_source_label(DEFAULT_SOURCE_LEVEL)}」处理。"
            )

        matched.append(
            {
                "rowNo": record["rowNo"],
                "fromRoleId": from_id,
                "toRoleId": to_id,
                "trips": float(trips),
                "equipmentId": equipment_id,
                "sourceLevel": level,
            }
        )

    # 数据来源可信度汇总
    total_matched_trips = sum(row["trips"] for row in matched)
    trust_summary: list[dict[str, Any]] = []
    for level, label in SOURCE_LEVELS:
        rows = [row for row in matched if row["sourceLevel"] == level]
        trip_total = sum(row["trips"] for row in rows)
        share = (trip_total / total_matched_trips * 100.0) if total_matched_trips > 0 else 0.0
        trust_summary.append(
            {
                "level": level,
                "label": label,
                "rowCount": len(rows),
                "tripTotal": _round(trip_total),
                "tripSharePct": _round(share),
            }
        )

    # 计划 vs 实际聚合
    planned_pairs, planned_equipment, planned_ports = _planned_pairs(
        case, subjective_mode, allowed_types=allowed_types
    )
    actual_pairs: dict[tuple[str, str], float] = {}
    actual_equipment: dict[tuple[str, str], str | None] = {}
    for row in matched:
        key = (row["fromRoleId"], row["toRoleId"])
        actual_pairs[key] = actual_pairs.get(key, 0.0) + row["trips"]
        if row["equipmentId"] and key not in actual_equipment:
            actual_equipment[key] = row["equipmentId"]

    # 通道距离与负荷映射（仅对 actualTrips > 0 的已匹配工位对寻路）
    layout = scenario.layout
    graph = rt.RoadGraph(layout)
    blocking = rt.blocking_obstacles(layout)
    placements: list[dict[str, Any]] = list(layout.get("placements", []))
    placement_by_role = {str(p["targetRef"]["id"]): p for p in placements}
    world_polys = {str(p["targetRef"]["id"]): geo.placement_world_polygon(p) for p in placements}

    def _route_pair(
        from_id: str, to_id: str, equipment_id: str | None
    ) -> tuple[Any, str | None, str]:
        """按给定设备与计划端口对有向工位对寻路；不可达时返回 ``(None, 原因码, 中文说明)``。"""
        eqp = equipment_profiles.get(str(equipment_id)) if equipment_id else None
        src_pl = placement_by_role.get(from_id)
        dst_pl = placement_by_role.get(to_id)
        if eqp is None or src_pl is None or dst_pl is None:
            return None, "NO_AISLE_ACCESS", "缺少可用搬运设备或起终点未在平面图中放置，无法计算通道距离。"

        spec = rt.ClearanceSpec(
            str(eqp["transportMode"]), float(eqp["clearanceWidthM"]), float(eqp["clearanceHeightM"])
        )
        from_port_id, to_port_id = planned_ports.get((from_id, to_id), (None, None))
        src_point = _resolve_port_point(src_pl, world_polys[from_id], from_port_id, prefer="out")
        dst_point = _resolve_port_point(dst_pl, world_polys[to_id], to_port_id, prefer="in")
        route_result = rt.route(graph, src_point, dst_point, spec, obstacles=blocking)
        if not route_result.reachable:
            return None, route_result.reason_code or "UNREACHABLE", route_result.detail
        return route_result, None, ""

    # ① 全计划客观总距：遍历全部可达计划路线（沿用计划设备与计划端口），
    #    并补齐所有计划路线涉及的通道段计划车次（不再遗漏未出现在实际台账里的计划路线）。
    full_planned_distance = 0.0
    full_planned_trips = 0.0
    planned_pair_count = 0
    reachable_planned_pairs: set[tuple[str, str]] = set()
    unreachable_planned_pairs: list[dict[str, Any]] = []
    edge_planned: dict[str, float] = {}

    for key in sorted(planned_pairs):
        from_id, to_id = key
        planned_trips = float(planned_pairs.get(key, 0.0))
        if planned_trips <= 0:
            continue
        plan_equipment_id = planned_equipment.get(key) or default_equipment_id
        route_result, reason_code, detail = _route_pair(from_id, to_id, plan_equipment_id)
        if route_result is None:
            unreachable_planned_pairs.append(
                {
                    "fromRoleId": from_id,
                    "toRoleId": to_id,
                    "plannedTrips": _round(planned_trips),
                    "reasonCode": reason_code or "UNREACHABLE",
                    "detail": detail,
                }
            )
            continue
        planned_pair_count += 1
        reachable_planned_pairs.add(key)
        full_planned_trips += planned_trips
        full_planned_distance += planned_trips * float(route_result.distance_m)
        for edge_id in route_result.edge_path:
            edge_planned[edge_id] = edge_planned.get(edge_id, 0.0) + planned_trips

    # ② 已覆盖同范围口径：仅统计实际台账中出现过的已匹配可达工位对（计划与实际共用同一距离）。
    covered_planned_distance = 0.0
    covered_planned_trips = 0.0
    covered_pair_keys: set[tuple[str, str]] = set()
    actual_distance_total = 0.0
    unreachable_pairs: list[dict[str, Any]] = []
    edge_actual: dict[str, float] = {}
    pair_distances: dict[tuple[str, str], dict[str, Any]] = {}

    for key in sorted(actual_pairs):
        from_id, to_id = key
        actual_trips = float(actual_pairs[key])
        if actual_trips <= 0:
            continue
        equipment_id = (
            actual_equipment.get(key) or planned_equipment.get(key) or default_equipment_id
        )
        route_result, reason_code, detail = _route_pair(from_id, to_id, equipment_id)
        if route_result is None:
            unreachable_pairs.append(
                {
                    "fromRoleId": from_id,
                    "toRoleId": to_id,
                    "reasonCode": reason_code or "UNREACHABLE",
                    "detail": detail,
                }
            )
            continue

        distance = float(route_result.distance_m)
        planned_trips = float(planned_pairs.get(key, 0.0))
        if planned_trips > 0:
            covered_planned_distance += planned_trips * distance
            covered_planned_trips += planned_trips
            if key in reachable_planned_pairs:
                covered_pair_keys.add(key)
        actual_distance_total += actual_trips * distance
        pair_distances[key] = {
            "equipmentId": str(equipment_id),
            "distanceM": _round(distance),
            "reachable": True,
        }
        for edge_id in route_result.edge_path:
            edge_actual[edge_id] = edge_actual.get(edge_id, 0.0) + actual_trips

    covered_planned_pair_count = len(covered_pair_keys)
    planned_route_coverage_pct = (
        (covered_planned_pair_count / planned_pair_count * 100.0) if planned_pair_count > 0 else None
    )
    planned_trips_coverage_pct = (
        (covered_planned_trips / full_planned_trips * 100.0) if full_planned_trips > 0 else None
    )
    is_partial_sample = bool(
        (planned_route_coverage_pct is not None and planned_route_coverage_pct < 100.0)
        or (planned_trips_coverage_pct is not None and planned_trips_coverage_pct < 100.0)
    )

    if unreachable_planned_pairs:
        warnings.append(
            f"{len(unreachable_planned_pairs)} 条计划路线在当前通道图上不可达，其距离未计入全计划总距。"
        )
    if unreachable_pairs:
        warnings.append(
            f"{len(unreachable_pairs)} 个已匹配工位对在当前通道图上不可达，其距离未计入距离对比。"
        )
    if is_partial_sample:
        coverage_text = (
            f"{planned_route_coverage_pct:.2f}%" if planned_route_coverage_pct is not None else "0%"
        )
        warnings.append(
            f"当前台账仅覆盖部分计划路线（覆盖率 {coverage_text}），"
            "全量总距与同范围对比口径已分别列示。"
        )

    edge_deviations = [
        {
            "edgeId": edge_id,
            "plannedTrips": _round(edge_planned.get(edge_id, 0.0)),
            "actualTrips": _round(edge_actual.get(edge_id, 0.0)),
            "deltaTrips": _round(edge_actual.get(edge_id, 0.0) - edge_planned.get(edge_id, 0.0)),
            "deltaPct": _round(
                _pct_delta(edge_planned.get(edge_id, 0.0), edge_actual.get(edge_id, 0.0))
            ),
        }
        for edge_id in sorted(set(edge_planned) | set(edge_actual))
    ]
    edge_deviations.sort(key=lambda row: (-abs(float(row["deltaTrips"] or 0.0)), row["edgeId"]))

    # 逐工位对偏差分类（覆盖计划 ∪ 实际全部有向对）
    deviations: list[dict[str, Any]] = []
    for key in sorted(set(planned_pairs) | set(actual_pairs)):
        from_id, to_id = key
        planned_trips = planned_pairs.get(key, 0.0)
        actual_trips = actual_pairs.get(key, 0.0)
        category = _classify(planned_trips, actual_trips, threshold)
        suspected_rework = category == "UNPLANNED_ROUTE" and planned_pairs.get((to_id, from_id), 0.0) > 0
        hint = REWORK_HINT if suspected_rework else DEVIATION_HINTS[category]
        distance_info = pair_distances.get(key, {})
        deviations.append(
            {
                "fromRoleId": from_id,
                "toRoleId": to_id,
                "fromRoleName": str(roles.get(from_id, {}).get("displayName", from_id)),
                "toRoleName": str(roles.get(to_id, {}).get("displayName", to_id)),
                "plannedTrips": _round(planned_trips),
                "actualTrips": _round(actual_trips),
                "deltaTrips": _round(actual_trips - planned_trips),
                "deltaPct": _round(_pct_delta(planned_trips, actual_trips)),
                "category": category,
                "categoryLabel": DEVIATION_LABELS[category],
                "checkHint": hint,
                "isSuspectedRework": suspected_rework,
                "equipmentId": distance_info.get("equipmentId"),
                "distanceM": distance_info.get("distanceM"),
            }
        )

    planned_total = sum(planned_pairs.values())
    actual_total = sum(actual_pairs.values())
    category_counts = {
        code: sum(1 for row in deviations if row["category"] == code) for code in DEVIATION_LABELS
    }

    return {
        "caseId": case.case_id,
        "scenarioId": scenario.scenario_id,
        "policyVersion": mp.POLICY_VERSION,
        "logisticsScope": {
            "resolvedScope": sources.resolved_scope,
            "activePhysicalFlowTypes": list(sources.active_physical_flow_types),
            "activeSources": dict(sources.active_sources),
            "isLegacyReplay": sources.is_legacy_replay,
            "requestedScopes": dict(sources.requested_scopes),
        },
        "fileName": str(filename or ""),
        "rowCount": len(records),
        "matchedRowCount": len(matched),
        "unmatchedRows": unmatched_rows,
        "trustSummary": trust_summary,
        "deviationThresholdPct": _round(threshold),
        "deviations": deviations,
        "summary": {
            "plannedTripsTotal": _round(planned_total),
            "actualTripsTotal": _round(actual_total),
            "deltaTrips": _round(actual_total - planned_total),
            "deltaPct": _round(_pct_delta(planned_total, actual_total)),
            "unplannedRouteCount": category_counts["UNPLANNED_ROUTE"],
            "surgeOverPlanCount": category_counts["SURGE_OVER_PLAN"],
            "underPlanCount": category_counts["UNDER_PLAN"],
            "matchedCount": category_counts["MATCHED"],
        },
        "distance": {
            # 兼容键：plannedTotalDistanceM 修正为全计划总距，distanceDeltaPct 对应全量偏差
            "plannedTotalDistanceM": _round(full_planned_distance),
            "actualTotalDistanceM": _round(actual_distance_total),
            "distanceDeltaPct": _round(_pct_delta(full_planned_distance, actual_distance_total)),
            "fullPlannedTotalDistanceM": _round(full_planned_distance),
            "coveredPlannedTotalDistanceM": _round(covered_planned_distance),
            "fullDistanceDeltaPct": _round(_pct_delta(full_planned_distance, actual_distance_total)),
            "coveredDistanceDeltaPct": _round(
                _pct_delta(covered_planned_distance, actual_distance_total)
            ),
            "plannedPairCount": planned_pair_count,
            "coveredPlannedPairCount": covered_planned_pair_count,
            "plannedRouteCoveragePct": _round(planned_route_coverage_pct),
            "plannedTripsCoveragePct": _round(planned_trips_coverage_pct),
            "isPartialSample": is_partial_sample,
        },
        "unreachableActualPairs": unreachable_pairs,
        "unreachablePlannedPairs": unreachable_planned_pairs,
        "edgeDeviations": edge_deviations,
        "warnings": warnings,
    }


__all__ = [
    "ActualLogisticsError",
    "DEFAULT_DEVIATION_THRESHOLD_PCT",
    "DEFAULT_SOURCE_LEVEL",
    "DEVIATION_HINTS",
    "DEVIATION_LABELS",
    "DEVIATION_THRESHOLD_RANGE",
    "LEDGER_HEADERS",
    "MAX_ACTUAL_FILE_BYTES",
    "SHEET_GUIDE",
    "SHEET_LEDGER",
    "SNAPSHOT_COLLECTIONS",
    "SOURCE_LEVELS",
    "SUPPORTED_EXTENSIONS",
    "compare_actual_with_plan",
    "export_actual_logistics_template_bytes",
    "parse_actual_logistics_file",
]
