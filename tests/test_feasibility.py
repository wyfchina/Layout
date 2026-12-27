"""阶段 5B-1 支柱二：单工位红黄绿可行域与最近吸附（``engine.solvers.feasibility``）回归测试。

覆盖：三态齐备、``reasons`` 纯中文且不泄漏内部编号、非法草稿下 ``currentStatus`` 判不可行且
``nearestFeasible`` 可吸附并复检通过、``allowRotationSearch`` 在同朝向无解时遍历全部其余朝向并按
距离择近、4000 点上限自动放大步长并给中文告警、以及非法入参抛 ``ValueError``。
"""

from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any

import pytest

from engine.parsers.case_loader import CasePackage, ScenarioPackage, load_case
from engine.solvers.feasibility import (
    ALL_ROTATIONS_DEG,
    CODE_BY_REASON,
    MAX_GRID_POINTS,
    STATUS_FEASIBLE,
    STATUS_INFEASIBLE,
    STATUS_WARNING,
    SpatialContext,
    compute_feasibility_map,
)

ROOT = Path(__file__).resolve().parents[1]
CASE_DIR = ROOT / "cases" / "benchmarks" / "bm_mfg_wh_01"
CJK = re.compile(r"[\u4e00-\u9fff]")
INTERNAL_ID_TOKENS = ("role-", "obs-", "slot-", "corr-", "hard_gate", "warning_", "e-", "n-")


@pytest.fixture(scope="module")
def case() -> CasePackage:
    return load_case(CASE_DIR)


@pytest.fixture(scope="module")
def s01(case: CasePackage) -> ScenarioPackage:
    return case.scenario("s01_baseline")


def _draft_with_role_at(
    scenario: ScenarioPackage, role_id: str, pos_x: float, pos_y: float
) -> dict[str, Any]:
    """把指定工位挪到给定坐标的内存草稿平面（零写盘）。"""
    draft = copy.deepcopy(scenario.layout)
    for placement in draft["placements"]:
        if placement["targetRef"]["id"] == role_id:
            placement["posX"] = float(pos_x)
            placement["posY"] = float(pos_y)
            return draft
    raise AssertionError(f"基准平面中不存在工位：{role_id}")


def _narrow_strip_draft(scenario: ScenarioPackage, role_id: str) -> dict[str, Any]:
    """5.5 m 宽竖条厂房：6 m 宽工位在 0°/180° 下必然越界，90°/270° 下可容纳。"""
    draft = copy.deepcopy(scenario.layout)
    draft["floorBoundary"] = [
        {"x": 0.0, "y": 0.0},
        {"x": 5.5, "y": 0.0},
        {"x": 5.5, "y": 24.0},
        {"x": 0.0, "y": 24.0},
    ]
    draft["obstacles"] = []
    draft["placements"] = [
        {
            **copy.deepcopy(placement),
            "posX": 2.0,
            "posY": 12.0,
            "rotationDeg": 0,
        }
        for placement in scenario.layout["placements"]
        if placement["targetRef"]["id"] == role_id
    ]
    draft["aisleGraph"] = {
        "nodes": [
            {"nodeId": "n-strip-a", "label": "竖条通道西端", "nodeType": "waypoint", "x": 1.0, "y": 23.0},
            {"nodeId": "n-strip-b", "label": "竖条通道东端", "nodeType": "waypoint", "x": 4.0, "y": 23.0},
        ],
        "edges": [
            {
                "edgeId": "e-strip",
                "label": "竖条厂房顶部通道",
                "fromNodeId": "n-strip-a",
                "toNodeId": "n-strip-b",
                "lengthM": 3.0,
                "widthM": 1.0,
                "allowedModes": ["manual_cart", "pedestrian"],
                "oneWay": False,
                "costMultiplier": 1.0,
            }
        ],
    }
    return draft


def _east_wall_strip_draft(scenario: ScenarioPackage, role_id: str) -> dict[str, Any]:
    """5.5 m 宽竖条厂房 + 东侧隔墙：0°/180° 必然越界，90° 仅隔墙以北可接入通道、270° 全程可接入。

    工位唯一端口在局部坐标 ``(0, -2)``，旋转 90° 后落在东侧、270° 后落在西侧；东侧隔墙
    （``blocksRouting=True``）只截断东侧端口的接入段，因此 90° 的绿格全部位于隔墙以北、
    270° 的绿格覆盖当前摆放附近，用于验证多朝向「择近」而非「首个命中」。
    """
    draft = copy.deepcopy(scenario.layout)
    draft["floorBoundary"] = [
        {"x": 0.0, "y": 0.0},
        {"x": 5.5, "y": 0.0},
        {"x": 5.5, "y": 24.0},
        {"x": 0.0, "y": 24.0},
    ]
    draft["obstacles"] = [
        {
            "obstacleId": "obs-east-wall",
            "displayName": "东侧隔墙",
            "obstacleType": "wall",
            "heightM": 3.0,
            "blocksRouting": True,
            "polygon": [
                {"x": 2.75, "y": 11.5},
                {"x": 5.5, "y": 11.5},
                {"x": 5.5, "y": 12.5},
                {"x": 2.75, "y": 12.5},
            ],
        }
    ]
    draft["placements"] = [
        {
            **copy.deepcopy(placement),
            "posX": 2.0,
            "posY": 3.0,
            "rotationDeg": 0,
        }
        for placement in scenario.layout["placements"]
        if placement["targetRef"]["id"] == role_id
    ]
    draft["aisleGraph"] = {
        "nodes": [
            {
                "nodeId": "n-strip-top",
                "label": "竖条通道北端",
                "nodeType": "waypoint",
                "x": 2.75,
                "y": 23.0,
            }
        ],
        "edges": [],
    }
    return draft


def test_three_states_and_chinese_reasons(case: CasePackage, s01: ScenarioPackage) -> None:
    """可行 / 预警 / 不可行三态齐备，且 ``reasons`` 纯中文、不泄漏内部编号。"""
    payload = compute_feasibility_map(case, s01, "role-cnc-02")
    counts = payload["counts"]

    assert counts[STATUS_FEASIBLE] > 0
    assert counts[STATUS_WARNING] > 0
    assert counts[STATUS_INFEASIBLE] > 0
    assert counts["total"] == len(payload["cells"])
    assert counts["total"] == sum(
        counts[key] for key in (STATUS_FEASIBLE, STATUS_WARNING, STATUS_INFEASIBLE)
    )

    allowed_codes = set(CODE_BY_REASON.values())
    for cell in payload["cells"]:
        assert cell["status"] in (STATUS_FEASIBLE, STATUS_WARNING, STATUS_INFEASIBLE)
        assert len(cell["reasons"]) == len(cell["reasonCodes"])
        assert set(cell["reasonCodes"]) <= allowed_codes
        for reason in cell["reasons"]:
            assert CJK.search(reason), f"原因必须为中文：{reason!r}"
            for token in INTERNAL_ID_TOKENS:
                assert token not in reason, f"业务文案泄漏内部编号 {token!r}：{reason!r}"
        if cell["status"] == STATUS_FEASIBLE:
            assert cell["reasons"] == [] and cell["reasonCodes"] == []
        else:
            assert cell["reasons"] and cell["reasonCodes"]

    assert payload["roleId"] == "role-cnc-02"
    assert payload["requestedGridStepM"] == 1.0
    assert payload["effectiveGridStepM"] == 1.0
    assert payload["warnings"] == []
    assert payload["elapsedMs"] > 0


def test_invalid_draft_is_infeasible_and_snaps_to_nearest_feasible(
    case: CasePackage, s01: ScenarioPackage
) -> None:
    """非法草稿（清洗区贴近三坐标检验区）判不可行，最近吸附点复检 0 硬约束违约且为可行。"""
    draft = _draft_with_role_at(s01, "role-wash-01", 30.0, 6.0)
    payload = compute_feasibility_map(case, s01, "role-wash-01", layout_override=draft)

    current = payload["currentStatus"]
    assert current["posX"] == 30.0 and current["posY"] == 6.0
    assert current["status"] == STATUS_INFEASIBLE
    assert "HARD_GATE_DISTANCE" in current["reasonCodes"]
    assert any("硬约束" in reason for reason in current["reasons"])

    nearest = payload["nearestFeasible"]
    assert nearest is not None, "非法摆放必须能吸附到最近可行格"
    assert nearest["rotated"] is False
    assert nearest["distanceM"] > 0

    context = SpatialContext(case, draft)
    rechecked = context.screen_placement(
        "role-wash-01",
        nearest["posX"],
        nearest["posY"],
        nearest["rotationDeg"],
        other_role_ids=sorted(context.placements),
    )
    assert rechecked.status == STATUS_FEASIBLE, rechecked.reasons
    assert "HARD_GATE_DISTANCE" not in rechecked.codes
    assert rechecked.codes == ()


def test_rotation_search_finds_rotated_green_cell(
    case: CasePackage, s01: ScenarioPackage
) -> None:
    """同朝向完全无绿格时，``allowRotationSearch`` 必须找到旋转后的最近绿格。"""
    draft = _narrow_strip_draft(s01, "role-cnc-02")

    maps = {
        rotation: compute_feasibility_map(
            case, s01, "role-cnc-02", layout_override=draft, rotation_deg=rotation
        )
        for rotation in ALL_ROTATIONS_DEG
    }
    no_green = [
        rotation
        for rotation, payload in maps.items()
        if not any(cell["status"] == STATUS_FEASIBLE for cell in payload["cells"])
    ]
    assert no_green, "5.5 m 竖条厂房下应至少有一个朝向完全无绿格"
    assert all(
        any(cell["status"] == STATUS_FEASIBLE for cell in maps[rotation]["cells"])
        for rotation in ALL_ROTATIONS_DEG
        if rotation not in no_green
    )

    blocked_rotation = no_green[0]
    assert maps[blocked_rotation]["nearestFeasible"] is None

    searched = compute_feasibility_map(
        case,
        s01,
        "role-cnc-02",
        layout_override=draft,
        rotation_deg=blocked_rotation,
        allow_rotation_search=True,
    )
    nearest = searched["nearestFeasible"]
    assert nearest is not None, "允许旋转搜索时必须给出旋转后的最近可行格"
    assert nearest["rotated"] is True
    assert nearest["rotationDeg"] != blocked_rotation
    assert any(cell["status"] == STATUS_FEASIBLE for cell in maps[nearest["rotationDeg"]]["cells"])


def test_rotation_search_picks_nearest_across_all_rotations(
    case: CasePackage, s01: ScenarioPackage
) -> None:
    """90° 与 270° 均有绿格时，必须按欧氏距离择近返回 270°，而不是先遍历到的 90°。"""
    draft = _east_wall_strip_draft(s01, "role-cnc-02")

    maps = {
        rotation: compute_feasibility_map(
            case, s01, "role-cnc-02", layout_override=draft, rotation_deg=rotation
        )
        for rotation in ALL_ROTATIONS_DEG
    }
    assert not any(
        cell["status"] == STATUS_FEASIBLE for cell in maps[0.0]["cells"]
    ), "0° 在 5.5 m 竖条厂房下必须无绿格，否则不会触发旋转搜索"
    assert maps[0.0]["nearestFeasible"] is None

    greens_90 = [cell for cell in maps[90.0]["cells"] if cell["status"] == STATUS_FEASIBLE]
    greens_270 = [cell for cell in maps[270.0]["cells"] if cell["status"] == STATUS_FEASIBLE]
    assert greens_90, "90° 必须有绿格，否则无法区分「择近」与「首个命中」"
    assert greens_270, "270° 必须有绿格"

    nearest_90 = maps[90.0]["nearestFeasible"]
    nearest_270 = maps[270.0]["nearestFeasible"]
    assert nearest_90 is not None and nearest_270 is not None
    assert nearest_270["distanceM"] < nearest_90["distanceM"], (
        f"构造前提不成立：270° 最近绿格应更近（90°={nearest_90['distanceM']} / "
        f"270°={nearest_270['distanceM']}）"
    )

    searched = compute_feasibility_map(
        case,
        s01,
        "role-cnc-02",
        layout_override=draft,
        rotation_deg=0.0,
        allow_rotation_search=True,
    )
    nearest = searched["nearestFeasible"]
    assert nearest is not None, "允许旋转搜索时必须给出旋转后的最近可行格"
    assert nearest["rotated"] is True
    assert nearest["rotationDeg"] == 270.0, f"应择近返回 270°，实际 {nearest['rotationDeg']}"
    assert nearest["distanceM"] == nearest_270["distanceM"]
    assert (nearest["posX"], nearest["posY"]) == (nearest_270["posX"], nearest_270["posY"])


def test_grid_point_cap_enlarges_step_and_warns(
    case: CasePackage, s01: ScenarioPackage
) -> None:
    """网格点数超 4000 时自动放大步长并给中文告警。"""
    draft = copy.deepcopy(s01.layout)
    draft["floorBoundary"] = [
        {"x": 0.0, "y": 0.0},
        {"x": 80.0, "y": 0.0},
        {"x": 80.0, "y": 48.0},
        {"x": 0.0, "y": 48.0},
    ]

    payload = compute_feasibility_map(
        case, s01, "role-cnc-02", layout_override=draft, grid_step_m=0.5
    )
    assert payload["requestedGridStepM"] == 0.5
    assert payload["effectiveGridStepM"] > 0.5
    assert len(payload["cells"]) <= MAX_GRID_POINTS
    assert payload["warnings"], "超上限必须给中文告警"
    assert any("上限" in warning and CJK.search(warning) for warning in payload["warnings"])
    assert any(str(MAX_GRID_POINTS) in warning for warning in payload["warnings"])


def test_single_role_map_stays_under_200ms(case: CasePackage, s01: ScenarioPackage) -> None:
    """bm_mfg_wh_01（40×24 m、gridStepM=1.0）单次可行域计算目标 < 200 ms。

    为避免并行回归时的 CPU 争用造成偶发超时，这里取「两次调用中较快的一次」与 200 ms 目标比较；
    目标值本身不放宽，实测值记录在 ``docs/evidence/stage5b1-verification.md``。
    """
    first = compute_feasibility_map(case, s01, "role-asm-01")["elapsedMs"]
    second = compute_feasibility_map(case, s01, "role-asm-01")["elapsedMs"]
    assert min(first, second) < 200.0, f"单次可行域计算耗时超 200 ms：{first} / {second}"


def test_illegal_params_raise_value_error(case: CasePackage, s01: ScenarioPackage) -> None:
    """越界步长 / 净距与不存在的工位一律抛 ``ValueError``（中文原因）。"""
    with pytest.raises(ValueError, match="grid_step_m"):
        compute_feasibility_map(case, s01, "role-cnc-02", grid_step_m=0.4)
    with pytest.raises(ValueError, match="grid_step_m"):
        compute_feasibility_map(case, s01, "role-cnc-02", grid_step_m=2.5)
    with pytest.raises(ValueError, match="aisle_clearance_m"):
        compute_feasibility_map(case, s01, "role-cnc-02", aisle_clearance_m=-0.1)
    with pytest.raises(ValueError, match="aisle_clearance_m"):
        compute_feasibility_map(case, s01, "role-cnc-02", aisle_clearance_m=3.5)
    with pytest.raises(ValueError, match="不存在工位"):
        compute_feasibility_map(case, s01, "role-not-exist")
