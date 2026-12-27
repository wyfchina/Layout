"""自动候选槽位采样器（阶段 5B-1 支柱一）。

在**不改动任何 Schema、不写磁盘**的前提下，为可移动工位自动生成一批「静态合法」的候选槽位，
使寻优不必依赖人工逐点摆放。全部计算为纯内存确定性计算：同一输入两次调用，输出 JSON 逐位一致。

三种采样策略：

- ``keep_current``：纳入每个可移动工位的当前坐标（原位槽位，**无条件保留**）；
- ``aisle_adjacent``：沿每条走廊边按 ``step_m`` 等距采样（含首尾端点），向两侧法向偏移
  ``widthM/2 + aisleClearanceM + halfDepth``，``halfDepth`` 取可移动工位轮廓的典型半深集合（去重）；
- ``grid``：厂房外包盒内的正交网格。

逐点初筛复用 :mod:`engine.solvers.feasibility` 的共享空间筛查内核（越界含凹多边形穿角、障碍碰撞、
固定工位重叠、走廊安全包络、hard_gate 净距、走廊端口接入），不合法点按**主因**计入
``excludedReasons``。

口径说明（与实施指令逐条对应）：

- 空间扣除范围 = 全部障碍（不论 ``blocksRouting``）+ 全部固定工位（非可移动）+ 全部走廊安全包络；
- 净距只判 ``hard_gate``（与 ``optimizer.AssignmentModel._static_reject_reason`` 同口径），
  ``warning`` 级建议净距不排除槽位；
- **原位槽位不受初筛约束**：它代表当前状态本身，若被排除会导致「零搬迁原位解」不可得；
  真正落位时仍由 ``optimizer`` 的静态可行性（含 hard_gate）把关；
- ``maxWidthM`` / ``maxLengthM`` 取该点全部合法 ``(工位, 朝向)`` 外包宽高的最大值，并**向上**取整到
  3 位小数，确保 ``AssignmentModel`` 的槽位尺寸校验永不误拒合法放置；
- 槽位不含 ``allowedCapabilities``（生成器不施加能力限制，按 Schema 省略该键即视为无限制）。
"""

from __future__ import annotations

import math
from typing import Any, Sequence

from engine.parsers.case_loader import CasePackage, ScenarioPackage
from engine.solvers import geometry as geo
from engine.solvers import routing as rt
from engine.solvers.feasibility import (
    ALL_ROTATIONS_DEG,
    REASON_AISLE,
    REASON_HARD_GATE,
    REASON_NO_ACCESS,
    REASON_OBSTACLE,
    REASON_OUT_OF_BOUNDS,
    REASON_PRIORITY,
    REASON_STATION,
    STATUS_INFEASIBLE,
    SpatialContext,
    ceil_3,
)

#: 合法策略集合
STRATEGIES: tuple[str, ...] = ("keep_current", "aisle_adjacent", "grid")
#: 默认策略
DEFAULT_STRATEGIES: tuple[str, ...] = ("keep_current", "aisle_adjacent")

#: 槽位生成统计用的排除原因键（与实施指令一致）
EXCLUDED_REASON_KEYS: tuple[str, ...] = (
    "outOfBounds",
    "obstacleCollision",
    "fixedStationOverlap",
    "aisleOverlap",
    "hardGateDistance",
    "noAisleAccess",
    "deduped",
)

#: 共享内核原因键 → 槽位统计键
_REASON_KEY_MAP: dict[str, str] = {
    REASON_OUT_OF_BOUNDS: "outOfBounds",
    REASON_OBSTACLE: "obstacleCollision",
    REASON_STATION: "fixedStationOverlap",
    REASON_AISLE: "aisleOverlap",
    REASON_HARD_GATE: "hardGateDistance",
    REASON_NO_ACCESS: "noAisleAccess",
}

#: 默认权重（无模板时用于装配标准 solver_opt）
DEFAULT_OBJECTIVE_WEIGHTS: dict[str, float] = {
    "tvdActual": 1.0,
    "handlingHours": 10.0,
    "crossings": 2.0,
    "relocationPenalty": 0.1,
}


# ---------------------------------------------------------------------------
# 参数校验
# ---------------------------------------------------------------------------


def _validate_params(
    case: CasePackage,
    context: SpatialContext,
    movable_role_ids: Sequence[str],
    strategies: Sequence[str],
    step_m: float,
    aisle_clearance_m: float,
    min_slot_spacing_m: float,
    max_slots: int,
    allowed_rotations_deg: Sequence[float],
) -> tuple[list[str], list[str], list[float]]:
    """校验全部入参，非法一律抛 ``ValueError``（中文原因）。"""
    if not movable_role_ids:
        raise ValueError("movable_role_ids 不能为空，至少需要 1 个可移动工位。")
    movable: list[str] = []
    for raw in movable_role_ids:
        role_id = str(raw)
        if role_id in movable:
            raise ValueError(f"可移动工位重复：{role_id}")
        if role_id not in context.roles:
            raise ValueError(f"工位未在主锚点中登记：{role_id}")
        if role_id not in context.placements:
            raise ValueError(f"工位未在当前平面图中放置：{role_id}")
        if bool(context.placements[role_id].get("isLocked", False)):
            raise ValueError(
                f"工位「{context.display_name(role_id)}」已锁定（isLocked=true），不能作为可移动工位。"
            )
        movable.append(role_id)

    if not strategies:
        raise ValueError("strategies 不能为空，至少需要 1 种采样策略。")
    normalized_strategies: list[str] = []
    for raw in strategies:
        name = str(raw)
        if name not in STRATEGIES:
            raise ValueError(f"strategies 仅支持 {list(STRATEGIES)}，收到：{name!r}")
        if name not in normalized_strategies:
            normalized_strategies.append(name)

    if not (0.5 - 1e-9 <= float(step_m) <= 5.0 + 1e-9):
        raise ValueError(f"step_m 仅支持 [0.5, 5.0] m，收到：{step_m!r}")
    if not (0.0 - 1e-9 <= float(aisle_clearance_m) <= 3.0 + 1e-9):
        raise ValueError(f"aisle_clearance_m 仅支持 [0.0, 3.0] m，收到：{aisle_clearance_m!r}")
    if not (0.5 - 1e-9 <= float(min_slot_spacing_m) <= 10.0 + 1e-9):
        raise ValueError(f"min_slot_spacing_m 仅支持 [0.5, 10.0] m，收到：{min_slot_spacing_m!r}")
    if not isinstance(max_slots, int) or isinstance(max_slots, bool):
        raise ValueError(f"max_slots 必须为整数，收到：{max_slots!r}")
    if not (1 <= int(max_slots) <= 60):
        raise ValueError(f"max_slots 仅支持 [1, 60]，收到：{max_slots!r}")

    if not allowed_rotations_deg:
        raise ValueError("allowed_rotations_deg 不能为空。")
    rotations: list[float] = []
    for raw in allowed_rotations_deg:
        value = float(raw)
        if not any(abs(value - item) <= 1e-9 for item in ALL_ROTATIONS_DEG):
            raise ValueError(
                f"allowed_rotations_deg 仅支持 {list(ALL_ROTATIONS_DEG)} 的非空子集，收到：{raw!r}"
            )
        if not any(abs(value - item) <= 1e-9 for item in rotations):
            rotations.append(value)
    if not rotations:
        raise ValueError("allowed_rotations_deg 不能为空。")

    # case 仅用于保持与调用方一致的签名；此处无需额外校验
    _ = case
    return movable, normalized_strategies, rotations


# ---------------------------------------------------------------------------
# 候选点采样
# ---------------------------------------------------------------------------


def _half_depths(
    context: SpatialContext, movable: Sequence[str], rotations: Sequence[float]
) -> list[float]:
    """可移动工位轮廓的典型半深集合（外包宽高各取一半，去重后升序）。"""
    depths: set[float] = set()
    for role_id in movable:
        base = context.placements[role_id]
        for rotation in rotations:
            polygon = geo.placement_world_polygon(
                context.candidate_placement(role_id, float(base["posX"]), float(base["posY"]), rotation)
            )
            x0, y0, x1, y1 = geo.bounding_box(polygon)
            depths.add(round((x1 - x0) / 2.0, 3))
            depths.add(round((y1 - y0) / 2.0, 3))
    return sorted(depths)


def _aisle_adjacent_points(
    layout: dict[str, Any],
    step_m: float,
    aisle_clearance_m: float,
    half_depths: Sequence[float],
) -> list[tuple[float, float]]:
    """沿每条走廊边等距采样（含首尾端点）并向两侧法向偏移。"""
    nodes = rt.build_nodes(layout)
    points: list[tuple[float, float]] = []
    for raw in layout.get("aisleGraph", {}).get("edges", []):
        start = nodes.get(str(raw["fromNodeId"]))
        end = nodes.get(str(raw["toNodeId"]))
        if start is None or end is None:
            continue
        dx, dy = end[0] - start[0], end[1] - start[1]
        length = math.hypot(dx, dy)
        if length <= 1e-9:
            continue
        nx, ny = -dy / length, dx / length
        samples = max(1, int(math.floor(length / step_m + 1e-9)))
        half_width = float(raw["widthM"]) / 2.0 + float(aisle_clearance_m)
        for index in range(samples + 1):
            ratio = index / samples
            base_x = start[0] + dx * ratio
            base_y = start[1] + dy * ratio
            for side in (1.0, -1.0):
                for half_depth in half_depths:
                    offset = half_width + float(half_depth)
                    points.append(
                        (base_x + nx * side * offset, base_y + ny * side * offset)
                    )
    return points


def _grid_points(floor: Sequence[geo.Point], step_m: float) -> list[tuple[float, float]]:
    """厂房外包盒内的正交网格点（含首尾端点，等距）。"""
    x0, y0, x1, y1 = geo.bounding_box(list(floor))
    nx = int(math.floor((x1 - x0) / step_m + 1e-9)) + 1
    ny = int(math.floor((y1 - y0) / step_m + 1e-9)) + 1
    return [
        (x0 + ix * step_m, y0 + iy * step_m)
        for ix in range(max(1, nx))
        for iy in range(max(1, ny))
    ]


# ---------------------------------------------------------------------------
# 对外主入口
# ---------------------------------------------------------------------------


def generate_candidate_slots(
    case: CasePackage,
    scenario: ScenarioPackage,
    *,
    layout_override: dict[str, Any] | None = None,
    movable_role_ids: Sequence[str],
    strategies: Sequence[str] = DEFAULT_STRATEGIES,
    step_m: float = 2.0,
    aisle_clearance_m: float = 0.2,
    min_slot_spacing_m: float = 1.5,
    max_slots: int = 24,
    allowed_rotations_deg: Sequence[float] = (0.0, 90.0),
    require_aisle_access: bool = True,
) -> dict[str, Any]:
    """生成自动候选槽位（纯内存确定性计算，零写盘）。

    返回 ``{caseId, scenarioId, candidateSlots, stats, excludedReasons, warnings}``；
    ``candidateSlots`` 可直接装配进标准 ``views/solver_opt.json``（见 :func:`build_solver_opt`）。
    """
    layout = layout_override if layout_override is not None else scenario.layout
    context = SpatialContext(case, layout, aisle_clearance_m=aisle_clearance_m)
    movable, strategy_list, rotations = _validate_params(
        case,
        context,
        movable_role_ids,
        strategies,
        step_m,
        aisle_clearance_m,
        min_slot_spacing_m,
        max_slots,
        allowed_rotations_deg,
    )
    movable_set = set(movable)
    fixed_ids = sorted(role_id for role_id in context.placements if role_id not in movable_set)

    warnings: list[str] = []
    excluded: dict[str, int] = {key: 0 for key in EXCLUDED_REASON_KEYS}

    # 1) 采样候选点：(x, y, is_original)
    candidates: list[tuple[float, float, bool]] = []
    if "keep_current" in strategy_list:
        for role_id in movable:
            base = context.placements[role_id]
            candidates.append((float(base["posX"]), float(base["posY"]), True))
    if "aisle_adjacent" in strategy_list:
        depths = _half_depths(context, movable, rotations)
        for point in _aisle_adjacent_points(layout, step_m, aisle_clearance_m, depths):
            candidates.append((point[0], point[1], False))
    if "grid" in strategy_list:
        for point in _grid_points(context.floor, step_m):
            candidates.append((point[0], point[1], False))

    # 2) 逐点初筛：原位点无条件保留，其余点取全部合法 (工位, 朝向)
    original_points: list[tuple[float, float, list[tuple[str, float]]]] = []
    auto_points: list[tuple[float, float, list[tuple[str, float]]]] = []
    seen_original: set[tuple[float, float]] = set()
    legal_point_count = 0
    for x, y, is_original in candidates:
        if is_original:
            key = (round(x, 4), round(y, 4))
            if key in seen_original:
                continue
            seen_original.add(key)
            legal = [(role_id, rotation) for role_id in movable for rotation in rotations]
            original_points.append((x, y, legal))
            continue
        legal = []
        primary_keys: list[str] = []
        for role_id in movable:
            for rotation in rotations:
                result = context.screen_placement(
                    role_id,
                    x,
                    y,
                    rotation,
                    other_role_ids=fixed_ids,
                    require_aisle_access=bool(require_aisle_access),
                    rule_severities=("hard_gate",),
                )
                if result.status != STATUS_INFEASIBLE:
                    legal.append((role_id, rotation))
                elif result.primary is not None:
                    primary_keys.append(result.primary)
        if not legal:
            primary = next((key for key in REASON_PRIORITY if key in primary_keys), None)
            if primary is not None:
                excluded[_REASON_KEY_MAP[primary]] += 1
            continue
        legal_point_count += 1
        auto_points.append((round(x, 4), round(y, 4), legal))

    # 3) 去重与上限：原位全保留，其余按坐标升序贪心剔除过近点
    kept: list[tuple[float, float, list[tuple[str, float]], bool]] = []
    for x, y, legal in original_points:
        kept.append((x, y, legal, True))
    auto_points.sort(key=lambda item: (item[0], item[1]))
    truncated = 0
    for x, y, legal in auto_points:
        if any(
            math.hypot(x - kept_x, y - kept_y) < float(min_slot_spacing_m) - 1e-9
            for kept_x, kept_y, _legal, _original in kept
        ):
            excluded["deduped"] += 1
            continue
        if len(kept) >= int(max_slots):
            truncated += 1
            continue
        kept.append((x, y, legal, False))

    # 4) 命名与槽位尺寸（外包宽高最大值，向上取整到 3 位小数）
    slots: list[dict[str, Any]] = []
    original_slot_count = 0
    auto_slot_count = 0
    for x, y, legal, is_original in kept:
        max_width = 0.0
        max_length = 0.0
        for role_id, rotation in legal:
            polygon = geo.placement_world_polygon(
                context.candidate_placement(role_id, x, y, rotation)
            )
            bx0, by0, bx1, by1 = geo.bounding_box(polygon)
            max_width = max(max_width, bx1 - bx0)
            max_length = max(max_length, by1 - by0)
        if is_original:
            original_slot_count += 1
            slot_id = f"slot-orig-{original_slot_count:02d}"
        else:
            auto_slot_count += 1
            slot_id = f"slot-auto-{auto_slot_count:02d}"
        slots.append(
            {
                "slotId": slot_id,
                "x": float(x),
                "y": float(y),
                "maxWidthM": ceil_3(max_width),
                "maxLengthM": ceil_3(max_length),
            }
        )

    # 5) 中文告警
    if truncated > 0:
        warnings.append(
            f"候选槽位已达上限 {int(max_slots)} 个，其余 {truncated} 个合法点未纳入。"
        )
    if len(original_points) > int(max_slots):
        warnings.append(
            f"原位槽位 {len(original_points)} 个已超过 maxSlots={int(max_slots)}，"
            "原位槽位按约定全部保留。"
        )
    for role_id in movable:
        base = context.placements[role_id]
        base_rotation = float(base.get("rotationDeg", 0.0))
        if not any(abs(base_rotation - rotation) <= 1e-9 for rotation in rotations):
            warnings.append(
                f"工位「{context.display_name(role_id)}」当前朝向 {base_rotation:.0f}° 不在允许朝向集合内，"
                "原位槽位无法形成零搬迁放置。"
            )
        has_legal = any(
            any(item_role == role_id for item_role, _rotation in legal)
            for _x, _y, legal, _original in kept
        )
        if not has_legal:
            warnings.append(
                f"工位「{context.display_name(role_id)}」在全部候选点与朝向下均无合法槽位。"
            )

    stats = {
        "movableRoleCount": len(movable),
        "fixedRoleCount": len(fixed_ids),
        "requestedStrategies": list(strategy_list),
        "allowedRotationsDeg": [float(item) for item in rotations],
        "candidatePointCount": len(candidates),
        "originalPointCount": len(original_points),
        "legalPointCount": legal_point_count,
        "keptSlotCount": len(slots),
        "originalSlotCount": original_slot_count,
        "autoSlotCount": auto_slot_count,
        "truncatedPointCount": truncated,
        "stepM": float(step_m),
        "aisleClearanceM": float(aisle_clearance_m),
        "minSlotSpacingM": float(min_slot_spacing_m),
        "maxSlots": int(max_slots),
        "requireAisleAccess": bool(require_aisle_access),
    }

    return {
        "caseId": case.case_id,
        "scenarioId": scenario.scenario_id,
        "candidateSlots": slots,
        "stats": stats,
        "excludedReasons": excluded,
        "warnings": warnings,
    }


def build_solver_opt(
    case: CasePackage,
    *,
    candidate_slots: Sequence[dict[str, Any]],
    movable_role_ids: Sequence[str],
    allowed_rotations_deg: Sequence[float] = (0.0, 90.0),
    solver_opt_template: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """把自动槽位装配成标准 ``views/solver_opt.json``（零 Schema 变更）。

    ``solverOptTemplate`` 缺省时使用 ``qap_cp_sat`` / 30 秒 / Top-3 与默认权重；
    ``movableRoles`` 的 ``targetRef`` 一律取自主锚点，``relocationPenalty`` 沿用模板（缺省 0）。
    """
    template = dict(solver_opt_template or {})
    roles = {str(role["id"]): role for role in case.anchors.get("manufacturingRoles", [])}
    penalties = {
        str(item["targetRef"]["id"]): float(item.get("relocationPenalty", 0.0) or 0.0)
        for item in template.get("movableRoles", []) or []
    }
    movable_roles = []
    for role_id in movable_role_ids:
        role = roles[str(role_id)]
        movable_roles.append(
            {
                "targetRef": {
                    "kind": str(role["kind"]),
                    "id": str(role["id"]),
                    "revision": str(role["revision"]),
                },
                "relocationPenalty": penalties.get(str(role_id), 0.0),
            }
        )
    weights = dict(template.get("objectiveWeights") or DEFAULT_OBJECTIVE_WEIGHTS)
    return {
        "viewDomain": "solver_opt",
        "schemaVersion": str(template.get("schemaVersion") or "0.1.0"),
        "solverMethod": str(template.get("solverMethod") or "qap_cp_sat"),
        "timeLimitSec": int(template.get("timeLimitSec") or 30),
        "topN": int(template.get("topN") or 3),
        "movableRoles": movable_roles,
        "candidateSlots": [dict(slot) for slot in candidate_slots],
        "allowedRotationsDeg": [float(item) for item in allowed_rotations_deg],
        "objectiveWeights": {key: float(value) for key, value in weights.items()},
    }


__all__ = [
    "DEFAULT_OBJECTIVE_WEIGHTS",
    "DEFAULT_STRATEGIES",
    "EXCLUDED_REASON_KEYS",
    "STRATEGIES",
    "build_solver_opt",
    "generate_candidate_slots",
]
