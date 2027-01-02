"""Analytic Solver / Hexaly 6 页签 Excel 求解工作簿编译器（阶段 4B-1）。

严格按 ``docs/stage4b-advanced-solvers-and-excel-export-design.md``（v0.1）§3 实施：

1. ``1_高管看板与决策``：目标/分项汇总、权重区、紧凑 ``N`` 个整数决策格 ``opt_idx[i]``
   （Excel 侧求解器只改这一列）、中文回显所选槽位/朝向/坐标与搬迁惩罚、约束检查区；
2. ``2_流线算账明细``：固定端点流线填常数距，可移动端点用 ``INDEX`` 查
   ``4_预计算距离矩阵`` 与 ``5_可达与冲突底表``，逐行算搬运距、单趟耗时与日工时；
3. ``3_可行选项清单``：``(globalOptId, roleId, roleName, localOptIdx, slotId,
   rotationDeg, posX, posY, isRelocated, relocationPenalty)`` + 末尾 ``检索键``；
4. ``4_预计算距离矩阵``：仅针对含至少一个可移动端点的流线生成紧凑子矩阵；
5. ``5_可达与冲突底表``：两两硬冲突表 + 流线不可达标记表；
6. ``6_回传导入表``：源元数据 + 与页签 1 公式联动的极简回传表。

工作簿同时注入 Analytic Solver / Hexaly 所需的**隐藏定义名**
（``xl/workbook.xml`` 内 ``localSheetId=0`` + ``hidden=1``），打开即选中 Hexaly 引擎、
自带显式上下界与防冲突约束，无需写宏或人工配约束。

**零写盘**：本模块只在内存中生成 ``.xlsx`` 字节流，不触碰任何项目目录。
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.workbook.defined_name import DefinedName

from engine.parsers.case_loader import CasePackage, ScenarioPackage
from engine.solvers import metric_policy as mp
from engine.solvers.evaluator import evaluate_scenario, resolve_effective_config
from engine.solvers.optimizer import AssignmentModel, FlowLeg, OptionKey, PlacementOption

#: 页签名（导出与回传解析共用同一组常量，避免硬编码漂移）
SHEET_DASHBOARD = "1_高管看板与决策"
SHEET_FLOWS = "2_流线算账明细"
SHEET_OPTIONS = "3_可行选项清单"
SHEET_DISTANCES = "4_预计算距离矩阵"
SHEET_CONFLICTS = "5_可达与冲突底表"
SHEET_IMPORT = "6_回传导入表"

SHEET_NAMES = (
    SHEET_DASHBOARD,
    SHEET_FLOWS,
    SHEET_OPTIONS,
    SHEET_DISTANCES,
    SHEET_CONFLICTS,
    SHEET_IMPORT,
)

#: 固定端点在检索键与距离矩阵中的占位符
FIXED_KEY = "FIXED"

#: ``3_可行选项清单`` 表头（回传解析按表头映射，不依赖硬编码列号）
OPTION_HEADERS = (
    "选项ID",
    "工位ID",
    "工位名称",
    "工位内选项序号",
    "槽位ID",
    "朝向(°)",
    "X坐标(m)",
    "Y坐标(m)",
    "是否搬迁(1/0)",
    "搬迁惩罚",
    "检索键",
)
OPTION_COL = {name: get_column_letter(idx + 1) for idx, name in enumerate(OPTION_HEADERS)}

#: ``6_回传导入表`` 结果表表头
IMPORT_HEADERS = ("工位ID", "工位名称", "槽位ID", "朝向(°)")

#: ``6_回传导入表`` 元数据键
META_KEYS = (
    "sourceCaseId",
    "sourceScenarioId",
    "anchorSha256",
    "layout2dViewSha256",
    "exportedAt",
    "solverMethodHint",
    # 阶段 7A-1：生效配置指纹与口径策略版本（回传复核据此判定历史配置是否已核验）
    "effectiveConfigSha256",
    "policyVersion",
)

#: 关系运算符编码（Analytic Solver / Hexaly 约束定义名）
REL_LE = 1
REL_EQ = 2
REL_GE = 3
REL_INT = 4

_TITLE_FONT = Font(bold=True, size=13)
_SECTION_FONT = Font(bold=True)
_HEADER_FONT = Font(bold=True)
_HEADER_FILL = PatternFill(fill_type="solid", fgColor="D9D9D9")
_SECTION_FILL = PatternFill(fill_type="solid", fgColor="EDF2F8")
_NOTICE_FILL = PatternFill(fill_type="solid", fgColor="FFF2CC")
_DECISION_FILL = PatternFill(fill_type="solid", fgColor="FFF7E6")
_META_FILL = PatternFill(fill_type="solid", fgColor="F2F2F2")
_WRAP_TOP = Alignment(vertical="top", wrap_text=True)
_CENTER = Alignment(horizontal="center", vertical="center")


@dataclass(frozen=True)
class _OptionRow:
    """``3_可行选项清单`` 的单行。"""

    global_opt_id: int
    role_id: str
    role_name: str
    local_opt_idx: int
    slot_id: str
    rotation_deg: float
    pos_x: float
    pos_y: float
    is_relocated: int
    relocation_penalty: float
    option: PlacementOption

    @property
    def key(self) -> str:
        return f"{self.role_id}|{self.local_opt_idx}"


@dataclass
class _RowPlan:
    """页签 1 的确定性行号规划（先算行号，再写公式，允许前向引用）。"""

    title: int
    meta: int
    notice: int
    weight_section: int
    weight_header: int
    w_tvd: int
    w_su: int
    w_hours: int
    w_reloc: int
    w_cross: int
    summary_section: int
    summary_header: int
    s_pr: int
    s_ft: int
    s_su: int
    s_total: int
    s_hours: int
    s_reloc: int
    s_obj: int
    s_base: int
    s_pct: int
    s_viol: int
    decision_section: int
    decision_header: int
    d_start: int
    d_end: int
    check_section: int
    check_header: int
    c_dup: int
    c_conflict: int
    c_unreach: int
    c_total: int
    param_section: int
    param_header: int
    p_slot_limit: int
    p_violation_limit: int
    tips_section: int
    tips_start: int


def _plan_rows(n_movable: int) -> _RowPlan:
    r = 1
    title = r
    r += 1
    meta = r
    r += 1
    notice = r
    r += 2  # 提示行 + 空行
    weight_section = r
    r += 1
    weight_header = r
    r += 1
    w_tvd, w_su, w_hours, w_reloc, w_cross = r, r + 1, r + 2, r + 3, r + 4
    r += 6  # 5 个权重 + 空行
    summary_section = r
    r += 1
    summary_header = r
    r += 1
    s_pr, s_ft, s_su, s_total = r, r + 1, r + 2, r + 3
    s_hours, s_reloc, s_obj, s_base = r + 4, r + 5, r + 6, r + 7
    s_pct, s_viol = r + 8, r + 9
    r += 11  # 10 行 + 空行
    decision_section = r
    r += 1
    decision_header = r
    r += 1
    d_start = r
    d_end = r + n_movable - 1
    r = d_end + 2  # 决策区 + 空行
    check_section = r
    r += 1
    check_header = r
    r += 1
    c_dup, c_conflict, c_unreach, c_total = r, r + 1, r + 2, r + 3
    r += 5  # 4 行 + 空行
    param_section = r
    r += 1
    param_header = r
    r += 1
    p_slot_limit, p_violation_limit = r, r + 1
    r += 3  # 2 行 + 空行
    tips_section = r
    r += 1
    tips_start = r
    return _RowPlan(
        title=title,
        meta=meta,
        notice=notice,
        weight_section=weight_section,
        weight_header=weight_header,
        w_tvd=w_tvd,
        w_su=w_su,
        w_hours=w_hours,
        w_reloc=w_reloc,
        w_cross=w_cross,
        summary_section=summary_section,
        summary_header=summary_header,
        s_pr=s_pr,
        s_ft=s_ft,
        s_su=s_su,
        s_total=s_total,
        s_hours=s_hours,
        s_reloc=s_reloc,
        s_obj=s_obj,
        s_base=s_base,
        s_pct=s_pct,
        s_viol=s_viol,
        decision_section=decision_section,
        decision_header=decision_header,
        d_start=d_start,
        d_end=d_end,
        check_section=check_section,
        check_header=check_header,
        c_dup=c_dup,
        c_conflict=c_conflict,
        c_unreach=c_unreach,
        c_total=c_total,
        param_section=param_section,
        param_header=param_header,
        p_slot_limit=p_slot_limit,
        p_violation_limit=p_violation_limit,
        tips_section=tips_section,
        tips_start=tips_start,
    )


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------


def _ref(sheet: str, cell: str) -> str:
    """带页签名引用的公式片段。"""
    return f"'{sheet}'!{cell}"


def _write(ws, row: int, col: int, value: Any, *, font=None, fill=None, align=None, fmt: str | None = None) -> None:
    cell = ws.cell(row=row, column=col, value=value)
    if font is not None:
        cell.font = font
    if fill is not None:
        cell.fill = fill
    if align is not None:
        cell.alignment = align
    if fmt is not None:
        cell.number_format = fmt
    return None


def _section(ws, row: int, title: str, width: int = 13, start_col: int = 1) -> None:
    ws.cell(row=row, column=start_col, value=title).font = _SECTION_FONT
    for col in range(start_col, start_col + width):
        ws.cell(row=row, column=col).fill = _SECTION_FILL


def _headers(ws, row: int, headers: tuple[str, ...] | list[str], start_col: int = 1) -> None:
    for offset, name in enumerate(headers):
        cell = ws.cell(row=row, column=start_col + offset, value=name)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = _CENTER


def _option_rows(model: AssignmentModel) -> list[_OptionRow]:
    rows: list[_OptionRow] = []
    gid = 0
    for role_id in model.movable_order:
        role = model.roles.get(role_id) or {}
        role_name = str(role.get("displayName") or role_id)
        penalty = float(model.movable_penalties.get(role_id, 0.0))
        for local_idx, option in enumerate(model.options[role_id], start=1):
            gid += 1
            rows.append(
                _OptionRow(
                    global_opt_id=gid,
                    role_id=role_id,
                    role_name=role_name,
                    local_opt_idx=local_idx,
                    slot_id=option.slot_id,
                    rotation_deg=float(option.rotation_deg),
                    pos_x=float(option.pos_x),
                    pos_y=float(option.pos_y),
                    is_relocated=1 if option.is_relocated else 0,
                    relocation_penalty=penalty,
                    option=option,
                )
            )
    return rows


def _initial_local_index(model: AssignmentModel, role_id: str, rows: list[_OptionRow]) -> int:
    """初始决策格：优先取起点情景当前位置对应的候选，否则取首个可行选项。"""
    base = model.placements.get(role_id) or {}
    base_x = float(base.get("posX", 0.0))
    base_y = float(base.get("posY", 0.0))
    base_rot = float(base.get("rotationDeg", 0.0))
    for row in rows:
        if row.role_id != role_id:
            continue
        if (
            abs(row.pos_x - base_x) <= 1e-9
            and abs(row.pos_y - base_y) <= 1e-9
            and abs(row.rotation_deg - base_rot) <= 1e-9
        ):
            return row.local_opt_idx
    return 1


def _role_name(model: AssignmentModel, role_id: str) -> str:
    role = model.roles.get(role_id) or {}
    return str(role.get("displayName") or role_id)


def _distance_of(leg: FlowLeg | None) -> tuple[float, bool]:
    if leg is None or not leg.reachable:
        return 0.0, False
    return float(leg.distance_m), True


def _sorted_conflicts(conflicts: Any) -> list[tuple[OptionKey, OptionKey]]:
    """把 ``set[frozenset[OptionKey]]`` 转成确定性排序的二元组列表。"""
    pairs: list[tuple[OptionKey, OptionKey]] = []
    for pair in conflicts:
        ordered = tuple(sorted(pair, key=lambda k: (str(k[0]), str(k[1]), float(k[2]))))
        if len(ordered) != 2:  # pragma: no cover - 防御性
            continue
        pairs.append((ordered[0], ordered[1]))
    pairs.sort(key=lambda p: (p[0][0], p[0][1], float(p[0][2]), p[1][0], p[1][1], float(p[1][2])))
    return pairs


def _baseline_excel_objective(
    case: CasePackage,
    scenario: ScenarioPackage,
    model: AssignmentModel,
    subjective_mode: str | None,
    flow_scope: str | None,
) -> tuple[float, float, float, float]:
    """起点基准目标（平台权威口径，导出时计算一次）。

    阶段 7A-1：物理距离项只算生效来源，主观项独立权重；起点情景未发生搬迁，
    故搬迁惩罚项恒为 0；返回 ``(物理总距, 主观总距, 工时, 目标值)``。
    """
    result = evaluate_scenario(
        case, scenario, subjective_mode=subjective_mode, flow_scope=flow_scope
    )
    metrics = result.receipt["metrics"]
    active = set(model.sources.active_physical_flow_types)
    physical = (float(metrics["tvdActualPr"]) if mp.PROCESS_ROUTING in active else 0.0) + (
        float(metrics["tvdActualFt"]) if mp.FROM_TO_TRIP in active else 0.0
    )
    subjective = float(metrics["tvdActualSu"])
    hours = float(sum(float(v) for v in (metrics.get("handlingHoursByEquipment") or {}).values()))
    policy = model.objective_policy
    objective = (
        policy.physical_weight * physical
        + policy.subjective_weight * subjective
        + policy.handling_hours_weight * hours
    )
    return physical, subjective, hours, objective


# ---------------------------------------------------------------------------
# 页签 3：可行选项清单
# ---------------------------------------------------------------------------


def _write_options_sheet(ws, rows: list[_OptionRow]) -> tuple[int, int]:
    _write(ws, 1, 1, "可行选项清单（由平台预计算，Excel 侧只读）", font=_TITLE_FONT)
    _write(
        ws,
        2,
        1,
        "说明：本页由导出器一次性生成，Hexaly / Analytic Solver 求解时不得修改；"
        "「检索键」= 工位ID|工位内选项序号，供其它页签 INDEX/MATCH 精确查表。",
        align=_WRAP_TOP,
    )
    header_row = 3
    _headers(ws, header_row, list(OPTION_HEADERS))
    data_start = header_row + 1
    for offset, row in enumerate(rows):
        r = data_start + offset
        _write(ws, r, 1, row.global_opt_id, align=_CENTER)
        _write(ws, r, 2, row.role_id)
        _write(ws, r, 3, row.role_name)
        _write(ws, r, 4, row.local_opt_idx, align=_CENTER)
        _write(ws, r, 5, row.slot_id)
        _write(ws, r, 6, row.rotation_deg, fmt="0.###")
        _write(ws, r, 7, row.pos_x, fmt="0.###")
        _write(ws, r, 8, row.pos_y, fmt="0.###")
        _write(ws, r, 9, row.is_relocated, align=_CENTER)
        _write(ws, r, 10, row.relocation_penalty, fmt="0.###")
        _write(ws, r, 11, row.key)
    data_end = data_start + len(rows) - 1
    ws.freeze_panes = ws.cell(row=data_start, column=1)
    widths = {1: 8, 2: 16, 3: 18, 4: 14, 5: 20, 6: 10, 7: 11, 8: 11, 9: 13, 10: 11, 11: 22}
    for col, width in widths.items():
        ws.column_dimensions[get_column_letter(col)].width = width
    return data_start, data_end


# ---------------------------------------------------------------------------
# 页签 4：预计算距离矩阵（按流线分块）
# ---------------------------------------------------------------------------


@dataclass
class _DistanceBlock:
    flow_id: str
    header_row: int
    first_row: int
    last_row: int
    last_col: int
    row_keys: list[str]
    col_keys: list[str]


def _write_distance_sheet(
    ws,
    model: AssignmentModel,
    rows_by_option: dict[OptionKey, _OptionRow],
    unreachable: list[tuple[str, str, str]],
) -> tuple[dict[str, _DistanceBlock], int]:
    _write(ws, 1, 1, "预计算距离矩阵（仅含至少一个可移动端点的流线）", font=_TITLE_FONT)
    _write(
        ws,
        2,
        1,
        "说明：行=起点检索键、列=终点检索键；固定端点统一写作 FIXED；"
        "不可达组合填 0（同时在「5_可达与冲突底表」标记）。距离口径与平台一致："
        "不穿墙、遵守限宽/限高与必经途经点。",
        align=_WRAP_TOP,
    )
    cursor = 4
    blocks: dict[str, _DistanceBlock] = {}
    for routing in model.routings:
        if routing.constant is not None or routing.always_unreachable:
            continue
        flow = routing.flow
        from_movable = routing.by_pair is not None or routing.by_from is not None
        to_movable = routing.by_pair is not None or routing.by_to is not None
        from_rows = [rows_by_option[o.key] for o in model.options[flow.from_role_id]] if from_movable else []
        to_rows = [rows_by_option[o.key] for o in model.options[flow.to_role_id]] if to_movable else []
        row_keys = [row.key for row in from_rows] or [FIXED_KEY]
        col_keys = [row.key for row in to_rows] or [FIXED_KEY]

        _write(
            ws,
            cursor,
            1,
            f"流线 {flow.flow_id}：{_role_name(model, flow.from_role_id)} → "
            f"{_role_name(model, flow.to_role_id)}",
            font=_SECTION_FONT,
        )
        header_row = cursor + 1
        _write(ws, header_row, 2, "起点＼终点", font=_HEADER_FONT, fill=_HEADER_FILL, align=_CENTER)
        for offset, key in enumerate(col_keys):
            _write(ws, header_row, 3 + offset, key, font=_HEADER_FONT, fill=_HEADER_FILL, align=_CENTER)
        first_row = header_row + 1
        for row_offset, from_key in enumerate(row_keys):
            r = first_row + row_offset
            _write(ws, r, 2, from_key, font=_HEADER_FONT, fill=_HEADER_FILL)
            for col_offset, to_key in enumerate(col_keys):
                if routing.by_pair is not None:
                    leg = routing.by_pair.get((from_rows[row_offset].option.key, to_rows[col_offset].option.key))
                elif routing.by_from is not None:
                    leg = routing.by_from.get(from_rows[row_offset].option.key)
                else:
                    leg = routing.by_to.get(to_rows[col_offset].option.key)
                distance, reachable = _distance_of(leg)
                if not reachable:
                    unreachable.append((flow.flow_id, from_key, to_key))
                _write(ws, r, 3 + col_offset, distance, fmt="0.###")
        last_row = first_row + len(row_keys) - 1
        last_col = 2 + len(col_keys)
        blocks[flow.flow_id] = _DistanceBlock(
            flow_id=flow.flow_id,
            header_row=header_row,
            first_row=first_row,
            last_row=last_row,
            last_col=last_col,
            row_keys=row_keys,
            col_keys=col_keys,
        )
        cursor = last_row + 2
    ws.column_dimensions["A"].width = 4
    ws.column_dimensions["B"].width = 24
    for col in range(3, 3 + 12):
        ws.column_dimensions[get_column_letter(col)].width = 16
    return blocks, cursor


# ---------------------------------------------------------------------------
# 页签 5：可达与冲突底表
# ---------------------------------------------------------------------------


@dataclass
class _BottomRanges:
    conflict_first: int
    conflict_last: int
    unreachable_first: int
    unreachable_last: int


def _write_conflict_sheet(
    ws,
    model: AssignmentModel,
    rows_by_option: dict[OptionKey, _OptionRow],
    unreachable: list[tuple[str, str, str]],
) -> _BottomRanges:
    _write(ws, 1, 1, "两两硬冲突表（同一槽位 / 净距不足，禁止同时选中）", font=_TITLE_FONT)
    _headers(
        ws,
        2,
        ["序号", "选项A", "选项B", "工位A", "槽位A", "工位B", "槽位B", "说明"],
    )
    conflict_first = 3
    row_cursor = conflict_first
    conflicts = _sorted_conflicts(model.conflicts)
    if conflicts:
        for offset, (key_a, key_b) in enumerate(conflicts, start=1):
            row_a = rows_by_option.get(key_a)
            row_b = rows_by_option.get(key_b)
            _write(ws, row_cursor, 1, offset, align=_CENTER)
            _write(ws, row_cursor, 2, row_a.global_opt_id if row_a else 0, align=_CENTER)
            _write(ws, row_cursor, 3, row_b.global_opt_id if row_b else 0, align=_CENTER)
            _write(ws, row_cursor, 4, row_a.role_id if row_a else str(key_a[0]))
            _write(ws, row_cursor, 5, row_a.slot_id if row_a else str(key_a[1]))
            _write(ws, row_cursor, 6, row_b.role_id if row_b else str(key_b[0]))
            _write(ws, row_cursor, 7, row_b.slot_id if row_b else str(key_b[1]))
            _write(ws, row_cursor, 8, "候选槽位两两硬冲突")
            row_cursor += 1
    else:
        # 恒写一行占位，保证下游 SUMPRODUCT/COUNTIF 的区域引用始终合法
        _write(ws, row_cursor, 1, 0, align=_CENTER)
        _write(ws, row_cursor, 2, 0, align=_CENTER)
        _write(ws, row_cursor, 3, 0, align=_CENTER)
        _write(ws, row_cursor, 4, "—")
        _write(ws, row_cursor, 5, "—")
        _write(ws, row_cursor, 6, "—")
        _write(ws, row_cursor, 7, "—")
        _write(ws, row_cursor, 8, "当前候选集无两两硬冲突（占位行，选项ID=0 永不出现）")
        row_cursor += 1
    conflict_last = row_cursor - 1

    row_cursor += 1
    _write(ws, row_cursor, 1, "流线不可达标记表（该端点组合禁止选中）", font=_TITLE_FONT)
    row_cursor += 1
    _headers(ws, row_cursor, ["流线ID", "起点检索键", "终点检索键", "说明"])
    row_cursor += 1
    unreachable_first = row_cursor
    if unreachable:
        for flow_id, from_key, to_key in unreachable:
            _write(ws, row_cursor, 1, flow_id)
            _write(ws, row_cursor, 2, from_key)
            _write(ws, row_cursor, 3, to_key)
            _write(ws, row_cursor, 4, "该端点组合不可达（限宽/限高/障碍/必经途经点）")
            row_cursor += 1
    else:
        _write(ws, row_cursor, 1, "—")
        _write(ws, row_cursor, 2, "—")
        _write(ws, row_cursor, 3, "—")
        _write(ws, row_cursor, 4, "当前候选集无不可达组合（占位行）")
        row_cursor += 1
    unreachable_last = row_cursor - 1

    widths = {1: 18, 2: 24, 3: 24, 4: 18, 5: 20, 6: 18, 7: 20, 8: 40}
    for col, width in widths.items():
        ws.column_dimensions[get_column_letter(col)].width = width
    ws.freeze_panes = ws.cell(row=3, column=1)
    return _BottomRanges(
        conflict_first=conflict_first,
        conflict_last=conflict_last,
        unreachable_first=unreachable_first,
        unreachable_last=unreachable_last,
    )


# ---------------------------------------------------------------------------
# 页签 2：流线算账明细
# ---------------------------------------------------------------------------


FLOW_HEADERS = (
    "序号",
    "流线ID",
    "流线类型",
    "起点工位",
    "终点工位",
    "周期强度",
    "搬运设备",
    "运输方式",
    "装卸时间(s)",
    "额定速度(m/s)",
    "有效系数",
    "起点检索键",
    "终点检索键",
    "距离来源",
    "实际搬运距离(m)",
    "单趟耗时(s)",
    "周期搬运工时(h)",
    "TVD贡献(m)",
    "可达(1/0)",
    "参与不可达检查(1/0)",
    "备注",
)
FLOW_COL = {name: get_column_letter(idx + 1) for idx, name in enumerate(FLOW_HEADERS)}


@dataclass
class _FlowRange:
    first: int
    last: int


def _write_flows_sheet(
    ws,
    model: AssignmentModel,
    plan: _RowPlan,
    blocks: dict[str, _DistanceBlock],
    bottom: _BottomRanges,
) -> _FlowRange:
    _write(ws, 1, 1, "流线算账明细（公式随决策格联动，平台口径）", font=_TITLE_FONT)
    _write(
        ws,
        2,
        1,
        "说明：固定端点流线直接填常数距；含可移动端点的流线用 INDEX 查「4_预计算距离矩阵」"
        "并用「5_可达与冲突底表」判可达。工时口径 = 强度 ×（装卸时间 + 距离 ÷(额定速度×有效系数)）÷ 3600；"
        "无搬运设备的流线不计工时。TVD 贡献 = 强度 × 距离（仅可达流线）。",
        align=_WRAP_TOP,
    )
    header_row = 3
    _headers(ws, header_row, list(FLOW_HEADERS))
    data_start = header_row + 1

    dash = _ref(SHEET_DASHBOARD, "")
    role_range = f"{dash}$C${plan.d_start}:$C${plan.d_end}"
    key_range = f"{dash}$M${plan.d_start}:$M${plan.d_end}"

    for offset, routing in enumerate(model.routings):
        r = data_start + offset
        flow = routing.flow
        equipment = routing.equipment
        _write(ws, r, 1, offset + 1, align=_CENTER)
        _write(ws, r, 2, flow.flow_id)
        _write(ws, r, 3, flow.flow_type)
        _write(ws, r, 4, _role_name(model, flow.from_role_id))
        _write(ws, r, 5, _role_name(model, flow.to_role_id))
        _write(ws, r, 6, float(routing.intensity), fmt="0.###")
        _write(ws, r, 7, str(equipment.get("displayName") or equipment.get("id")) if equipment else "—")
        _write(ws, r, 8, str(routing.spec.transport_mode or "—"))
        _write(ws, r, 9, float(equipment.get("pickUpDropOffTimeSec", 0.0)) if equipment else 0.0, fmt="0.###")
        _write(ws, r, 10, float(equipment.get("ratedSpeedMps", 0.0)) if equipment else 0.0, fmt="0.###")
        _write(ws, r, 11, float(equipment.get("effectivenessFactor", 0.0)) if equipment else 0.0, fmt="0.###")

        from_movable = routing.by_pair is not None or routing.by_from is not None
        to_movable = routing.by_pair is not None or routing.by_to is not None
        _write(
            ws,
            r,
            12,
            f"=INDEX({key_range}, MATCH($D{r}, {role_range}, 0))" if from_movable else FIXED_KEY,
        )
        _write(
            ws,
            r,
            13,
            f"=INDEX({key_range}, MATCH($E{r}, {role_range}, 0))" if to_movable else FIXED_KEY,
        )

        # 距离来源与实际距离
        if routing.always_unreachable:
            _write(ws, r, 14, "恒不可达")
            _write(ws, r, 15, 0.0, fmt="0.###")
            _write(ws, r, 19, 0, align=_CENTER)
            _write(ws, r, 20, 0, align=_CENTER)
            _write(ws, r, 21, "任何指派下均不可达（不参与求解约束，仅作提示）")
        elif routing.constant is not None:
            distance, reachable = _distance_of(routing.constant)
            _write(ws, r, 14, "常数")
            _write(ws, r, 15, distance, fmt="0.###")
            _write(ws, r, 19, 1 if reachable else 0, align=_CENTER)
            _write(ws, r, 20, 0, align=_CENTER)
            _write(
                ws,
                r,
                21,
                "固定端点，决策格不影响本行" if reachable else "固定端点且恒不可达（决策格无法修复）",
            )
        else:
            block = blocks[flow.flow_id]
            dist = _ref(SHEET_DISTANCES, "")
            row_key_range = f"{dist}$B${block.first_row}:$B${block.last_row}"
            col_key_range = (
                f"{dist}${get_column_letter(3)}${block.header_row}:"
                f"${get_column_letter(block.last_col)}${block.header_row}"
            )
            data_area = (
                f"{dist}$C${block.first_row}:"
                f"${get_column_letter(block.last_col)}${block.last_row}"
            )
            _write(ws, r, 14, "查表")
            _write(
                ws,
                r,
                15,
                f"=IF($S{r}=1, INDEX({data_area}, MATCH($L{r}, {row_key_range}, 0), "
                f"MATCH($M{r}, {col_key_range}, 0)), 0)",
                fmt="0.###",
            )
            bottom_ref = _ref(SHEET_CONFLICTS, "")
            _write(
                ws,
                r,
                19,
                f"=IF(SUMPRODUCT(({bottom_ref}$A${bottom.unreachable_first}:$A${bottom.unreachable_last}=$B{r})"
                f"*({bottom_ref}$B${bottom.unreachable_first}:$B${bottom.unreachable_last}=$L{r})"
                f"*({bottom_ref}$C${bottom.unreachable_first}:$C${bottom.unreachable_last}=$M{r}))>0, 0, 1)",
                align=_CENTER,
            )
            _write(ws, r, 20, 1, align=_CENTER)
            _write(ws, r, 21, "距离随决策格联动；不可达组合已在底表标记")

        # 单趟耗时与工时
        if equipment:
            _write(ws, r, 16, f"=IF($J{r}*$K{r}=0, 0, $I{r}+$O{r}/($J{r}*$K{r}))", fmt="0.###")
            _write(ws, r, 17, f"=$F{r}*$P{r}/3600", fmt="0.0000")
        else:
            _write(ws, r, 16, 0.0, fmt="0.###")
            _write(ws, r, 17, 0.0, fmt="0.0000")
        _write(ws, r, 18, f"=IF($S{r}=1, $F{r}*$O{r}, 0)", fmt="0.###")

    data_end = data_start + len(model.routings) - 1
    ws.freeze_panes = ws.cell(row=data_start, column=1)
    widths = {
        1: 6,
        2: 14,
        3: 18,
        4: 18,
        5: 18,
        6: 10,
        7: 18,
        8: 14,
        9: 12,
        10: 12,
        11: 10,
        12: 22,
        13: 22,
        14: 12,
        15: 16,
        16: 14,
        17: 16,
        18: 14,
        19: 12,
        20: 18,
        21: 40,
    }
    for col, width in widths.items():
        ws.column_dimensions[get_column_letter(col)].width = width
    return _FlowRange(first=data_start, last=data_end)


# ---------------------------------------------------------------------------
# 页签 1：高管看板与决策
# ---------------------------------------------------------------------------


DECISION_HEADERS = (
    "工位ID",
    "工位名称",
    "所选选项序号",
    "可选选项数",
    "所选槽位",
    "朝向(°)",
    "X坐标(m)",
    "Y坐标(m)",
    "搬迁惩罚",
    "槽位重复数",
    "所选选项ID",
    "检索键",
    "下界",
)


def _write_dashboard_sheet(
    ws,
    model: AssignmentModel,
    plan: _RowPlan,
    rows: list[_OptionRow],
    opt_first: int,
    opt_last: int,
    flows: _FlowRange,
    bottom: _BottomRanges,
    weights: dict[str, float],
    baseline: tuple[float, float, float],
    solver_method: str,
    case_id: str,
    scenario_id: str,
    exported_at: str,
) -> list[tuple[str, int, str]]:
    """写入页签 1，返回约束三元组 ``(lhs, rel, rhs)`` 列表。

    版式：A 列留白作页边距，内容自 B 列起；目标单元格落在 **C 列**
    （``solver_opt``），整数决策格落在 **D 列**（``solver_adj``），与设计 §3.3 一致。
    """
    opt = _ref(SHEET_OPTIONS, "")
    n_options = len(rows)
    key_range = f"{opt}${OPTION_COL['检索键']}${opt_first}:${OPTION_COL['检索键']}${opt_last}"
    flow_ref = _ref(SHEET_FLOWS, "")
    flow_type_range = f"{flow_ref}${FLOW_COL['流线类型']}${flows.first}:${FLOW_COL['流线类型']}${flows.last}"
    flow_tvd_range = f"{flow_ref}${FLOW_COL['TVD贡献(m)']}${flows.first}:${FLOW_COL['TVD贡献(m)']}${flows.last}"
    flow_hours_range = f"{flow_ref}${FLOW_COL['周期搬运工时(h)']}${flows.first}:${FLOW_COL['周期搬运工时(h)']}${flows.last}"
    flow_reach_range = f"{flow_ref}${FLOW_COL['可达(1/0)']}${flows.first}:${FLOW_COL['可达(1/0)']}${flows.last}"
    flow_check_range = (
        f"{flow_ref}${FLOW_COL['参与不可达检查(1/0)']}${flows.first}:"
        f"${FLOW_COL['参与不可达检查(1/0)']}${flows.last}"
    )
    bottom_ref = _ref(SHEET_CONFLICTS, "")

    _write(
        ws,
        plan.title,
        2,
        f"Hexaly / Analytic Solver 求解工作簿 · {case_id} / {scenario_id}",
        font=_TITLE_FONT,
    )
    _write(
        ws,
        plan.meta,
        2,
        f"导出时间：{exported_at}　求解方法提示：{solver_method}　"
        f"可移动工位：{len(model.movable_order)} 个　候选选项：{n_options} 个　流线：{len(model.routings)} 条　"
        f"口径策略 {mp.POLICY_VERSION}：生效来源 {model.sources.resolved_scope}"
        f"（物理 {','.join(model.sources.active_physical_flow_types) or '无'}）"
        f"　目标模式 {model.objective_policy.mode}",
        align=_WRAP_TOP,
    )
    _write(
        ws,
        plan.notice,
        2,
        "重要：决策格仅「所选选项序号」一列可改；混行/逆流交叉数不在本表计算，"
        "将在回传平台复核时精确计算。",
        font=Font(bold=True),
        fill=_NOTICE_FILL,
        align=_WRAP_TOP,
    )

    # 一、权重参数区
    _section(ws, plan.weight_section, "一、权重参数区（与平台 solver_opt 一致，勿改）", start_col=2)
    _headers(ws, plan.weight_header, ["项目", "数值", "说明"], start_col=2)
    _write(ws, plan.w_tvd, 2, "物理搬运总距离权重 w_tvd")
    _write(ws, plan.w_tvd, 3, float(weights["tvd"]), fmt="0.####")
    _write(ws, plan.w_tvd, 4, "乘生效物理来源 TVD（m）；未选来源不计入")
    _write(ws, plan.w_su, 2, "主观偏好权重 w_su")
    _write(ws, plan.w_su, 3, float(weights["su"]), fmt="0.####")
    _write(ws, plan.w_su, 4, "仅作用主观意见流线（SU），不计入物理距离/工时/台数")
    _write(ws, plan.w_hours, 2, "搬运工时权重 w_hours")
    _write(ws, plan.w_hours, 3, float(weights["hours"]), fmt="0.####")
    _write(ws, plan.w_hours, 4, "乘周期搬运工时（h）")
    _write(ws, plan.w_reloc, 2, "搬迁惩罚权重 w_reloc")
    _write(ws, plan.w_reloc, 3, float(weights["reloc"]), fmt="0.####")
    _write(ws, plan.w_reloc, 4, "乘搬迁惩罚合计")
    _write(ws, plan.w_cross, 2, "混行/逆流交叉权重 w_cross")
    _write(ws, plan.w_cross, 3, float(weights["cross"]), fmt="0.####")
    _write(ws, plan.w_cross, 4, "平台口径；本表不计算交叉数，回传时由平台精确复核")

    # 二、目标与分项汇总
    _section(ws, plan.summary_section, "二、目标与分项汇总（公式联动，勿手填）", start_col=2)
    _headers(ws, plan.summary_header, ["项目", "数值", "说明"], start_col=2)
    _write(ws, plan.s_pr, 2, "工艺流线 TVD(PR)")
    _write(ws, plan.s_pr, 3, f'=SUMPRODUCT(({flow_type_range}="process_routing")*{flow_tvd_range})', fmt="0.0000")
    _write(ws, plan.s_pr, 4, "强度 × 实际搬运距离")
    _write(ws, plan.s_ft, 2, "从至流线 TVD(FT)")
    _write(ws, plan.s_ft, 3, f'=SUMPRODUCT(({flow_type_range}="from_to_trip")*{flow_tvd_range})', fmt="0.0000")
    _write(ws, plan.s_ft, 4, "强度 × 实际搬运距离")
    _write(ws, plan.s_su, 2, "主观意见流线 TVD(SU)")
    _write(ws, plan.s_su, 3, f'=SUMPRODUCT(({flow_type_range}="subjective_opinion")*{flow_tvd_range})', fmt="0.0000")
    _write(ws, plan.s_su, 4, "强度 × 实际搬运距离；仅在 w_su 生效时计入目标")
    _write(ws, plan.s_total, 2, "物理总距 TVD(m)（生效来源）")
    _write(ws, plan.s_total, 3, f"=SUM($C${plan.s_pr}:$C${plan.s_ft})", fmt="0.0000")
    _write(ws, plan.s_total, 4, "仅生效物理来源（口径策略 7a.1）；SU 不计入物理距离")
    _write(ws, plan.s_hours, 2, "周期搬运工时(h)")
    _write(ws, plan.s_hours, 3, f"=SUM({flow_hours_range})", fmt="0.0000")
    _write(ws, plan.s_hours, 4, "无搬运设备的流线不计工时")
    _write(ws, plan.s_reloc, 2, "搬迁惩罚合计")
    _write(ws, plan.s_reloc, 3, f"=SUM($J${plan.d_start}:$J${plan.d_end})", fmt="0.####")
    _write(ws, plan.s_reloc, 4, "仅统计发生搬迁的工位")
    _write(ws, plan.s_obj, 2, "目标函数值（Hexaly 优化目标）", font=_HEADER_FONT)
    _write(
        ws,
        plan.s_obj,
        3,
        f"=$C${plan.w_tvd}*$C${plan.s_total}+$C${plan.w_su}*$C${plan.s_su}"
        f"+$C${plan.w_hours}*$C${plan.s_hours}+$C${plan.w_reloc}*$C${plan.s_reloc}",
        font=_HEADER_FONT,
        fmt="0.0000",
    )
    _write(ws, plan.s_obj, 4, "物理距离 + 独立主观项 + 工时 + 搬迁惩罚；不含交叉项，平台权威目标见回传复核")
    _write(ws, plan.s_base, 2, "起点基准目标（平台口径）")
    _write(ws, plan.s_base, 3, float(baseline[3]), fmt="0.0000")
    _write(
        ws,
        plan.s_base,
        4,
        f"按起点情景权威评估计算（物理 {baseline[0]:.4f} m / 主观 {baseline[1]:.4f} / "
        f"工时 {baseline[2]:.4f} h），搬迁惩罚恒为 0",
    )
    _write(ws, plan.s_pct, 2, "相对起点节降(%)")
    _write(
        ws,
        plan.s_pct,
        3,
        f"=IF($C${plan.s_base}=0, 0, ($C${plan.s_base}-$C${plan.s_obj})/$C${plan.s_base}*100)",
        fmt="0.0000",
    )
    _write(ws, plan.s_pct, 4, "正值表示优于起点；口径不含交叉项")
    _write(ws, plan.s_viol, 2, "约束违规计数")
    _write(ws, plan.s_viol, 3, f"=$C${plan.c_total}", fmt="0")
    _write(ws, plan.s_viol, 4, "应为 0；大于 0 表示当前决策格不可行")

    # 三、决策区
    _section(ws, plan.decision_section, "三、决策区（Hexaly 只改「所选选项序号」一列）", start_col=2)
    _headers(ws, plan.decision_header, list(DECISION_HEADERS), start_col=2)
    for offset, role_id in enumerate(model.movable_order):
        r = plan.d_start + offset
        role_rows = [row for row in rows if row.role_id == role_id]
        initial = _initial_local_index(model, role_id, rows)
        _write(ws, r, 2, role_id)
        _write(ws, r, 3, _role_name(model, role_id))
        _write(ws, r, 4, initial, align=_CENTER, fill=_DECISION_FILL)
        _write(ws, r, 5, len(role_rows), align=_CENTER)
        match = f"MATCH($M{r}, {key_range}, 0)"
        _write(ws, r, 6, f"=INDEX({opt}${OPTION_COL['槽位ID']}${opt_first}:${OPTION_COL['槽位ID']}${opt_last}, {match})")
        _write(ws, r, 7, f"=INDEX({opt}${OPTION_COL['朝向(°)']}${opt_first}:${OPTION_COL['朝向(°)']}${opt_last}, {match})", fmt="0.###")
        _write(ws, r, 8, f"=INDEX({opt}${OPTION_COL['X坐标(m)']}${opt_first}:${OPTION_COL['X坐标(m)']}${opt_last}, {match})", fmt="0.###")
        _write(ws, r, 9, f"=INDEX({opt}${OPTION_COL['Y坐标(m)']}${opt_first}:${OPTION_COL['Y坐标(m)']}${opt_last}, {match})", fmt="0.###")
        _write(
            ws,
            r,
            10,
            f"=INDEX({opt}${OPTION_COL['搬迁惩罚']}${opt_first}:${OPTION_COL['搬迁惩罚']}${opt_last}, {match})"
            f"*INDEX({opt}${OPTION_COL['是否搬迁(1/0)']}${opt_first}:${OPTION_COL['是否搬迁(1/0)']}${opt_last}, {match})",
            fmt="0.####",
        )
        _write(ws, r, 11, f"=COUNTIF($F${plan.d_start}:$F${plan.d_end}, $F{r})", align=_CENTER)
        _write(ws, r, 12, f"=INDEX({opt}${OPTION_COL['选项ID']}${opt_first}:${OPTION_COL['选项ID']}${opt_last}, {match})", align=_CENTER)
        _write(ws, r, 13, f'=$B{r}&"|"&$D{r}')
        _write(ws, r, 14, 1, align=_CENTER)

    # 四、约束检查区
    _section(ws, plan.check_section, "四、约束检查区（应全部为 0）", start_col=2)
    _headers(ws, plan.check_header, ["检查项", "数值", "说明"], start_col=2)
    _write(ws, plan.c_dup, 2, "槽位重复工位数")
    _write(ws, plan.c_dup, 3, f"=SUMPRODUCT(($K${plan.d_start}:$K${plan.d_end}>1)*1)", fmt="0")
    _write(ws, plan.c_dup, 4, "同一槽位被多个工位选中")
    _write(ws, plan.c_conflict, 2, "两两硬冲突数")
    _write(
        ws,
        plan.c_conflict,
        3,
        f"=SUMPRODUCT((COUNTIF($L${plan.d_start}:$L${plan.d_end}, "
        f"{bottom_ref}$B${bottom.conflict_first}:$B${bottom.conflict_last})>0)"
        f"*(COUNTIF($L${plan.d_start}:$L${plan.d_end}, "
        f"{bottom_ref}$C${bottom.conflict_first}:$C${bottom.conflict_last})>0))",
        fmt="0",
    )
    _write(ws, plan.c_conflict, 4, "选中的两个选项在底表中被标记为硬冲突")
    _write(ws, plan.c_unreach, 2, "新增不可达流线数")
    _write(
        ws,
        plan.c_unreach,
        3,
        f"=SUMPRODUCT(({flow_check_range}=1)*({flow_reach_range}=0))",
        fmt="0",
    )
    _write(ws, plan.c_unreach, 4, "参与检查的流线中不可达的条数")
    _write(ws, plan.c_total, 2, "约束违规计数合计", font=_HEADER_FONT)
    _write(
        ws,
        plan.c_total,
        3,
        f"=$C${plan.c_dup}+$C${plan.c_conflict}+$C${plan.c_unreach}",
        font=_HEADER_FONT,
        fmt="0",
    )
    _write(ws, plan.c_total, 4, "Hexaly 求解后应为 0")

    # 五、约束参数区
    _section(ws, plan.param_section, "五、约束参数区（约束右端常数，勿改）", start_col=2)
    _headers(ws, plan.param_header, ["项目", "数值", "说明"], start_col=2)
    _write(ws, plan.p_slot_limit, 2, "每槽位最多工位数")
    _write(ws, plan.p_slot_limit, 3, 1, align=_CENTER)
    _write(ws, plan.p_slot_limit, 4, "槽位互斥约束右端")
    _write(ws, plan.p_violation_limit, 2, "违规计数上限")
    _write(ws, plan.p_violation_limit, 3, 0, align=_CENTER)
    _write(ws, plan.p_violation_limit, 4, "冲突汇总与不可达汇总约束右端")

    # 六、使用与防热启动提示
    _section(ws, plan.tips_section, "六、使用与防热启动提示", start_col=2)
    tips = [
        "1) 请用正版 Excel 打开本工作簿，并确认已安装 Analytic Solver / Hexaly 加载项；"
        "工作簿已内置引擎与约束定义名，打开后无需再手工配置。",
        "2) 求解前请确认「所选选项序号」为整数且落在 [1, 可选选项数] 区间；"
        "Hexaly 会自动读取隐藏定义名中的上下界与整数约束。",
        "3) 防热启动：求解器默认以上一次保存的决策格为初值。"
        "若需从起点重新搜索，请先把决策格改回导出时的初始值再启动求解。",
        "4) 混行/逆流交叉数不在本表计算（Excel 侧不做几何交叉判定），"
        "回传平台时会按权威几何口径精确计算并复核。",
        "5) 求解并保存后，请把整个 .xlsx 原样上传回平台；"
        "平台会忽略 Excel 自算指标，一律以阶段 1 权威引擎复核结果为准。",
    ]
    for offset, text in enumerate(tips):
        _write(ws, plan.tips_start + offset, 2, text, align=_WRAP_TOP)

    widths = {
        1: 3,
        2: 30,
        3: 22,
        4: 16,
        5: 14,
        6: 22,
        7: 10,
        8: 11,
        9: 11,
        10: 12,
        11: 12,
        12: 12,
        13: 22,
        14: 8,
    }
    for col, width in widths.items():
        ws.column_dimensions[get_column_letter(col)].width = width
    ws.freeze_panes = ws.cell(row=plan.d_start, column=2)

    # 约束三元组（供隐藏定义名 solver_lhsK / solver_relK / solver_rhsK 使用）
    dash = _ref(SHEET_DASHBOARD, "")
    constraints: list[tuple[str, int, str]] = []
    for offset in range(len(model.movable_order)):
        r = plan.d_start + offset
        constraints.append((f"{dash}$D${r}", REL_GE, f"{dash}$N${r}"))
        constraints.append((f"{dash}$D${r}", REL_LE, f"{dash}$E${r}"))
        constraints.append((f"{dash}$D${r}", REL_INT, f"{dash}$D${r}"))
        constraints.append((f"{dash}$K${r}", REL_LE, f"{dash}$C${plan.p_slot_limit}"))
    constraints.append((f"{dash}$C${plan.c_conflict}", REL_LE, f"{dash}$C${plan.p_violation_limit}"))
    constraints.append((f"{dash}$C${plan.c_unreach}", REL_LE, f"{dash}$C${plan.p_violation_limit}"))
    return constraints


# ---------------------------------------------------------------------------
# 页签 6：回传导入表
# ---------------------------------------------------------------------------


def _write_import_sheet(
    ws,
    model: AssignmentModel,
    plan: _RowPlan,
    hashes: dict[str, str],
    exported_at: str,
    solver_method: str,
    case_id: str,
    scenario_id: str,
    *,
    effective_config_sha256: str | None = None,
) -> None:
    _write(ws, 1, 1, "回传导入表（平台回传解析的唯一权威入口）", font=_TITLE_FONT)
    _write(
        ws,
        2,
        1,
        "说明：本页随决策格公式联动，请勿手工改写；求解保存后把整个 .xlsx 上传回平台即可。"
        "平台会核对下方源元数据与哈希，并一律以阶段 1 权威引擎重新算账。",
        align=_WRAP_TOP,
    )
    _write(ws, 3, 1, "一、源元数据", font=_SECTION_FONT)
    _headers(ws, 4, ["键", "值", "说明"])
    meta_rows = [
        ("sourceCaseId", case_id, "导出时的案例 ID"),
        ("sourceScenarioId", scenario_id, "导出时的情景 ID"),
        ("anchorSha256", str(hashes.get("anchorSha256") or ""), "主锚点文件指纹"),
        ("layout2dViewSha256", str(hashes.get("layout2dViewSha256") or ""), "layout_2d 视图指纹"),
        ("exportedAt", exported_at, "导出时间（ISO-8601）"),
        ("solverMethodHint", solver_method, "导出时的求解方法提示"),
        (
            "effectiveConfigSha256",
            str(effective_config_sha256 or ""),
            "导出时的生效配置指纹（口径策略 7a.1）",
        ),
        ("policyVersion", mp.POLICY_VERSION, "导出时的口径策略版本"),
    ]
    for offset, (key, value, note) in enumerate(meta_rows):
        r = 5 + offset
        _write(ws, r, 1, key, fill=_META_FILL)
        _write(ws, r, 2, value)
        _write(ws, r, 3, note)

    table_section = 5 + len(meta_rows) + 1
    _write(ws, table_section, 1, "二、排布结果（公式联动「1_高管看板与决策」）", font=_SECTION_FONT)
    header_row = table_section + 1
    _headers(ws, header_row, list(IMPORT_HEADERS))
    dash = _ref(SHEET_DASHBOARD, "")
    for offset in range(len(model.movable_order)):
        r = header_row + 1 + offset
        d = plan.d_start + offset
        _write(ws, r, 1, f"={dash}$B${d}")
        _write(ws, r, 2, f"={dash}$C${d}")
        _write(ws, r, 3, f"={dash}$F${d}")
        _write(ws, r, 4, f"={dash}$G${d}", fmt="0.###")
    widths = {1: 24, 2: 26, 3: 24, 4: 12}
    for col, width in widths.items():
        ws.column_dimensions[get_column_letter(col)].width = width


# ---------------------------------------------------------------------------
# 隐藏定义名
# ---------------------------------------------------------------------------


def _defined_names(
    plan: _RowPlan,
    constraints: list[tuple[str, int, str]],
    time_limit_sec: int,
    max_no_improve_sec: int,
) -> list[DefinedName]:
    dash = _ref(SHEET_DASHBOARD, "")
    names: list[tuple[str, str]] = [
        ("solver_eng", "15"),
        ("solver_ver", "17"),
        ("solver_typ", "2"),
        ("solver_lin", "2"),
        ("solver_ntr", "2"),
        ("solver_opt", f"{dash}$C${plan.s_obj}"),
        ("solver_adj", f"{dash}$D${plan.d_start}:$D${plan.d_end}"),
        ("solver_mni", str(int(max_no_improve_sec))),
        ("solver_tim", str(int(time_limit_sec))),
        ("solver_neg", "1"),
        ("hexaly_sur_limit", "0"),
        ("solver_num", str(len(constraints))),
    ]
    for idx, (lhs, rel, rhs) in enumerate(constraints, start=1):
        names.append((f"solver_lhs{idx}", lhs))
        names.append((f"solver_rel{idx}", str(int(rel))))
        names.append((f"solver_rhs{idx}", rhs))
    return [DefinedName(name=name, attr_text=value, localSheetId=0, hidden=True) for name, value in names]


# ---------------------------------------------------------------------------
# 对外入口
# ---------------------------------------------------------------------------


def export_hexaly_workbook(
    case: CasePackage,
    scenario: ScenarioPackage,
    solver_opt: dict[str, Any],
    *,
    time_limit_sec: int | None = None,
    max_no_improve_sec: int | None = None,
    exported_at: str | None = None,
    subjective_mode: str | None = None,
    flow_scope: str | None = None,
) -> bytes:
    """生成 6 页签 Hexaly / Analytic Solver 求解工作簿（内存字节流，零写盘）。

    参数
    ----
    case / scenario
        已加载的案例与起点情景包。
    solver_opt
        ``views/solver_opt.json`` 内容（必需，缺失由调用方抛 ``SOLVER_OPT_MISSING``）。
    time_limit_sec / max_no_improve_sec
        覆盖 ``solver_opt`` 内的求解时限；``max_no_improve_sec`` 默认
        ``max(60, int(time_limit_sec))``。
    exported_at
        导出时间戳，默认当前本地时间 ISO-8601。
    subjective_mode
        透传给 :func:`evaluate_scenario` 的主观口径开关（仅用于起点基准目标）。
    flow_scope
        阶段 7A-1：可选物流统计口径；来源未定即抛 ``AMBIGUOUS_PR_FT_OVERLAP``
        （接口层转 422），**阻断求解工作簿导出**。
    """
    if time_limit_sec is None:
        time_limit_sec = int(solver_opt.get("timeLimitSec", 60))
    time_limit_sec = int(time_limit_sec)
    if max_no_improve_sec is None:
        max_no_improve_sec = max(60, time_limit_sec)
    max_no_improve_sec = int(max_no_improve_sec)
    if exported_at is None:
        exported_at = datetime.now().astimezone().isoformat(timespec="seconds")

    model = AssignmentModel(
        case, scenario, solver_opt, subjective_mode=subjective_mode, flow_scope=flow_scope
    )
    effective = model.objective_policy.effective_weights()
    weights = {
        "tvd": float(effective["tvdActual"]),
        "su": float(effective["subjectivePreference"]),
        "hours": float(effective["handlingHours"]),
        "reloc": float(effective["relocationPenalty"]),
        "cross": float(effective["crossings"]),
    }
    effective_config = resolve_effective_config(
        case, scenario, subjective_mode=subjective_mode, flow_scope=flow_scope
    )
    rows = _option_rows(model)
    rows_by_option: dict[OptionKey, _OptionRow] = {row.option.key: row for row in rows}
    plan = _plan_rows(len(model.movable_order))
    hashes = case.input_hashes(scenario.scenario_id)
    baseline = _baseline_excel_objective(case, scenario, model, subjective_mode, flow_scope)
    solver_method = str(solver_opt.get("solverMethod") or "qap_mip")

    wb = Workbook()
    ws_dash = wb.active
    ws_dash.title = SHEET_DASHBOARD
    ws_flows = wb.create_sheet(SHEET_FLOWS)
    ws_options = wb.create_sheet(SHEET_OPTIONS)
    ws_dist = wb.create_sheet(SHEET_DISTANCES)
    ws_conf = wb.create_sheet(SHEET_CONFLICTS)
    ws_import = wb.create_sheet(SHEET_IMPORT)

    opt_first, opt_last = _write_options_sheet(ws_options, rows)
    unreachable: list[tuple[str, str, str]] = []
    blocks, _ = _write_distance_sheet(ws_dist, model, rows_by_option, unreachable)
    bottom = _write_conflict_sheet(ws_conf, model, rows_by_option, unreachable)
    flows = _write_flows_sheet(ws_flows, model, plan, blocks, bottom)
    constraints = _write_dashboard_sheet(
        ws_dash,
        model,
        plan,
        rows,
        opt_first,
        opt_last,
        flows,
        bottom,
        weights,
        baseline,
        solver_method,
        case.case_id,
        scenario.scenario_id,
        exported_at,
    )
    _write_import_sheet(
        ws_import,
        model,
        plan,
        hashes,
        exported_at,
        solver_method,
        case.case_id,
        scenario.scenario_id,
        effective_config_sha256=str(effective_config.get("effectiveConfigSha256") or ""),
    )

    for defined in _defined_names(plan, constraints, time_limit_sec, max_no_improve_sec):
        wb.defined_names.add(defined)

    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


__all__ = [
    "FIXED_KEY",
    "FLOW_COL",
    "FLOW_HEADERS",
    "IMPORT_HEADERS",
    "META_KEYS",
    "OPTION_COL",
    "OPTION_HEADERS",
    "SHEET_CONFLICTS",
    "SHEET_DASHBOARD",
    "SHEET_DISTANCES",
    "SHEET_FLOWS",
    "SHEET_IMPORT",
    "SHEET_NAMES",
    "SHEET_OPTIONS",
    "export_hexaly_workbook",
]
