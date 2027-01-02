"""阶段 5B-1 支柱一：自动候选槽位采样器（``engine.solvers.slot_generator``）回归测试。

覆盖：自动槽位装配后 100% 过 ``solver_opt`` 契约、原位槽位全保留、排除统计非空、
同输入两次调用逐位一致、自动槽位可直接求解且权威复核 0 硬约束违约、L 型缺口内 0 合法槽位、
以及锁定工位 / 非法策略 / 越界步长等非法入参一律抛 ``ValueError``。

口径说明（与 ``docs/evidence/stage5b1-verification.md`` 的「微调/待拍板项」一致）：

- 原位槽位（``keep_current``）无条件保留、不参与初筛：基准算例的南北向竖直通道几何上穿过北排工位，
  按走廊安全包络初筛会把现状摆放判为不可行，从而导致「零搬迁原位解」永不可得；真正落位仍由
  ``optimizer`` 的静态可行性（含 hard_gate）把关；
- 槽位初筛只判 ``hard_gate`` 净距，``warning`` 级建议净距不排除槽位（与
  ``optimizer.AssignmentModel._static_reject_reason`` 同口径），因此自动槽位解可能出现 warning 级违约；
  本文件中的「0 违约」一律指「0 硬约束违约」，warning 数量如实断言不作放宽。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from conftest import LEGACY_FLOW_SCOPE, with_flow_scope  # 阶段 7A-1 历史轨显式口径

from engine.contracts import validate_view
from engine.parsers.case_loader import CasePackage, ScenarioPackage, load_case
from engine.solvers import geometry as geo
from engine.solvers.evaluator import evaluate_scenario
from engine.solvers.feasibility import STATUS_INFEASIBLE, SpatialContext
from engine.solvers.optimizer import optimize
from engine.solvers.slot_generator import (
    DEFAULT_STRATEGIES,
    EXCLUDED_REASON_KEYS,
    STRATEGIES,
    build_solver_opt,
    generate_candidate_slots,
)

ROOT = Path(__file__).resolve().parents[1]
CASE_DIR = ROOT / "cases" / "benchmarks" / "bm_mfg_wh_01"
MOVABLE: tuple[str, ...] = ("role-cnc-02", "role-wash-01", "role-asm-01")
S02_SOLVER_OPT_PATH = CASE_DIR / "scenarios" / "s02_improved" / "views" / "solver_opt.json"


@pytest.fixture(scope="module")
def case() -> CasePackage:
    # 阶段 7A-1 历史轨：显式 legacy_all_sum（内存副本，不改磁盘与冻结资产）
    return with_flow_scope(load_case(CASE_DIR), LEGACY_FLOW_SCOPE)


@pytest.fixture(scope="module")
def s01(case: CasePackage) -> ScenarioPackage:
    return case.scenario("s01_baseline")


def _with_layout(scenario: ScenarioPackage, layout: dict[str, Any]) -> ScenarioPackage:
    """用内存版 ``layout_2d`` 替换情景视图（零写盘）。"""
    return ScenarioPackage(
        scenario_id=scenario.scenario_id,
        scenario_dir=scenario.scenario_dir,
        meta=scenario.meta,
        views={**scenario.views, "layout_2d": layout},
        view_paths=dict(scenario.view_paths),
    )


def _s02_solver_opt() -> dict[str, Any]:
    return json.loads(S02_SOLVER_OPT_PATH.read_text(encoding="utf-8"))


def _placements_by_role(layout: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(item["targetRef"]["id"]): item for item in layout["placements"]}


def test_generated_slots_pass_solver_opt_contract(case: CasePackage, s01: ScenarioPackage) -> None:
    """自动槽位装配成标准 ``solver_opt`` 后必须 100% 过契约门禁。"""
    result = generate_candidate_slots(case, s01, movable_role_ids=MOVABLE)

    assert result["caseId"] == case.case_id
    assert result["scenarioId"] == s01.scenario_id
    slots = result["candidateSlots"]
    assert slots, "至少应产出 1 个候选槽位"

    slot_ids = [slot["slotId"] for slot in slots]
    assert len(slot_ids) == len(set(slot_ids)), "槽位 ID 必须唯一"
    original_ids = [item for item in slot_ids if item.startswith("slot-orig-")]
    auto_ids = [item for item in slot_ids if item.startswith("slot-auto-")]
    assert slot_ids == original_ids + auto_ids, "原位槽位在前、自动槽位在后"
    assert original_ids == sorted(original_ids) and auto_ids == sorted(auto_ids)
    for slot in slots:
        assert set(slot) == {"slotId", "x", "y", "maxWidthM", "maxLengthM"}
        assert slot["maxWidthM"] > 0 and slot["maxLengthM"] > 0

    solver_opt = build_solver_opt(
        case, candidate_slots=slots, movable_role_ids=MOVABLE, solver_opt_template=_s02_solver_opt()
    )
    issues = validate_view(solver_opt, "solver_opt", case.anchors)
    assert issues == [], f"自动槽位装配后未过 solver_opt 契约：{issues}"

    stats = result["stats"]
    assert stats["movableRoleCount"] == len(MOVABLE)
    assert stats["requestedStrategies"] == list(DEFAULT_STRATEGIES)
    assert stats["keptSlotCount"] == len(slots)
    assert stats["originalSlotCount"] + stats["autoSlotCount"] == len(slots)


def test_original_slots_are_all_kept(case: CasePackage, s01: ScenarioPackage) -> None:
    """``keep_current`` 原位槽位必须无条件全部保留（零搬迁原位解的前提）。"""
    result = generate_candidate_slots(case, s01, movable_role_ids=MOVABLE)
    slots = result["candidateSlots"]
    original = [slot for slot in slots if slot["slotId"].startswith("slot-orig-")]
    assert [slot["slotId"] for slot in original] == [
        f"slot-orig-{index:02d}" for index in range(1, len(MOVABLE) + 1)
    ]

    placements = _placements_by_role(s01.layout)
    expected = sorted(
        (float(placements[role_id]["posX"]), float(placements[role_id]["posY"]))
        for role_id in MOVABLE
    )
    assert sorted((slot["x"], slot["y"]) for slot in original) == expected
    assert result["stats"]["originalPointCount"] == len(MOVABLE)
    assert result["stats"]["originalSlotCount"] == len(MOVABLE)


def test_excluded_reason_stats_are_populated(case: CasePackage, s01: ScenarioPackage) -> None:
    """排除统计键齐全，且本次采样确有被排除的候选点。"""
    result = generate_candidate_slots(case, s01, movable_role_ids=MOVABLE)
    excluded = result["excludedReasons"]

    assert set(excluded) == set(EXCLUDED_REASON_KEYS)
    assert all(isinstance(value, int) and value >= 0 for value in excluded.values())
    assert sum(excluded.values()) > 0, "本次采样不应零排除"
    assert excluded["outOfBounds"] > 0
    assert excluded["fixedStationOverlap"] > 0

    stats = result["stats"]
    assert stats["candidatePointCount"] == stats["originalPointCount"] + (
        stats["legalPointCount"] + sum(
            value for key, value in excluded.items() if key != "deduped"
        )
    )


def test_generation_is_deterministic(case: CasePackage, s01: ScenarioPackage) -> None:
    """同一输入两次调用，输出 JSON 逐位一致。"""
    first = generate_candidate_slots(case, s01, movable_role_ids=MOVABLE)
    second = generate_candidate_slots(case, s01, movable_role_ids=MOVABLE)
    assert json.dumps(first, ensure_ascii=False, sort_keys=True) == json.dumps(
        second, ensure_ascii=False, sort_keys=True
    )


def test_auto_slots_solve_and_recheck_has_no_hard_gate_violation(
    case: CasePackage, s01: ScenarioPackage
) -> None:
    """自动槽位可直接求解，且经 ``evaluate_scenario()`` 权威复核 0 硬约束违约。

    warning 级建议净距不排除槽位，因此 warning 数量如实断言（基准 s01 存在 1 条建议净距预警），
    不把「0 违约」放宽为「0 预警」。
    """
    slots = generate_candidate_slots(case, s01, movable_role_ids=MOVABLE)
    solver_opt = build_solver_opt(
        case,
        candidate_slots=slots["candidateSlots"],
        movable_role_ids=MOVABLE,
        solver_opt_template={**_s02_solver_opt(), "timeLimitSec": 10, "topN": 1},
    )

    result = optimize(case, s01, solver_opt)
    assert result.status == "completed", result.status
    assert result.candidates, "自动槽位应至少产出 1 个候选"

    best = result.candidates[0]
    rechecked = evaluate_scenario(case, _with_layout(s01, best.layout))
    hard_gate = [item for item in rechecked.violations if item.severity == "hard_gate"]
    assert hard_gate == [], f"权威复核出现硬约束违约：{hard_gate}"
    assert rechecked.receipt["unreachableFlows"] == []

    candidate_warnings = [
        item for item in best.evaluation.violations if item.severity != "hard_gate"
    ]
    rechecked_warnings = [item for item in rechecked.violations if item.severity != "hard_gate"]
    assert len(rechecked_warnings) == len(candidate_warnings)


def test_l_shaped_notch_has_no_legal_slot(case: CasePackage, s01: ScenarioPackage) -> None:
    """L 型缺口（凹多边形）内不得出现任何合法槽位，且已计入 ``outOfBounds``。"""
    draft = copy.deepcopy(s01.layout)
    draft["floorBoundary"] = [
        {"x": 0.0, "y": 0.0},
        {"x": 30.0, "y": 0.0},
        {"x": 30.0, "y": 8.0},
        {"x": 40.0, "y": 8.0},
        {"x": 40.0, "y": 24.0},
        {"x": 0.0, "y": 24.0},
    ]

    result = generate_candidate_slots(
        case,
        s01,
        layout_override=draft,
        movable_role_ids=MOVABLE,
        strategies=("grid",),
        step_m=1.0,
        max_slots=60,
    )
    assert result["excludedReasons"]["outOfBounds"] > 0
    assert result["stats"]["originalSlotCount"] == 0, "未启用 keep_current 时不应有原位槽位"

    slots = result["candidateSlots"]
    assert slots, "L 型厂房内仍应有合法槽位"
    for slot in slots:
        assert not (slot["x"] > 30.0 and slot["y"] < 8.0), f"槽位落入 L 型缺口：{slot}"

    context = SpatialContext(case, draft)
    fixed_ids = sorted(role_id for role_id in context.placements if role_id not in MOVABLE)
    for slot in slots:
        for role_id in MOVABLE:
            for rotation in (0.0, 90.0):
                screened = context.screen_placement(
                    role_id,
                    slot["x"],
                    slot["y"],
                    rotation,
                    other_role_ids=fixed_ids,
                    rule_severities=("hard_gate",),
                )
                if screened.status == STATUS_INFEASIBLE:
                    continue
                polygon = geo.placement_world_polygon(
                    context.candidate_placement(role_id, slot["x"], slot["y"], rotation)
                )
                assert context.inside_floor(polygon), (
                    f"合法槽位越出厂房边界（含凹角穿角）：{slot} / {role_id} / {rotation}"
                )


def test_locked_and_illegal_params_raise_value_error(
    case: CasePackage, s01: ScenarioPackage
) -> None:
    """锁定工位、非法策略、越界步长与非法朝向一律抛 ``ValueError``（中文原因）。"""
    with pytest.raises(ValueError, match="已锁定"):
        generate_candidate_slots(case, s01, movable_role_ids=("role-dock-in",))

    with pytest.raises(ValueError, match="strategies"):
        generate_candidate_slots(case, s01, movable_role_ids=MOVABLE, strategies=("random",))

    with pytest.raises(ValueError, match="strategies"):
        generate_candidate_slots(case, s01, movable_role_ids=MOVABLE, strategies=())

    with pytest.raises(ValueError, match="step_m"):
        generate_candidate_slots(case, s01, movable_role_ids=MOVABLE, step_m=0.4)

    with pytest.raises(ValueError, match="step_m"):
        generate_candidate_slots(case, s01, movable_role_ids=MOVABLE, step_m=5.5)

    with pytest.raises(ValueError, match="aisle_clearance_m"):
        generate_candidate_slots(case, s01, movable_role_ids=MOVABLE, aisle_clearance_m=3.5)

    with pytest.raises(ValueError, match="min_slot_spacing_m"):
        generate_candidate_slots(case, s01, movable_role_ids=MOVABLE, min_slot_spacing_m=0.4)

    with pytest.raises(ValueError, match="max_slots"):
        generate_candidate_slots(case, s01, movable_role_ids=MOVABLE, max_slots=61)

    with pytest.raises(ValueError, match="allowed_rotations_deg"):
        generate_candidate_slots(case, s01, movable_role_ids=MOVABLE, allowed_rotations_deg=(45.0,))

    with pytest.raises(ValueError, match="不能为空"):
        generate_candidate_slots(case, s01, movable_role_ids=())

    with pytest.raises(ValueError, match="未在主锚点中登记"):
        generate_candidate_slots(case, s01, movable_role_ids=("role-not-exist",))

    with pytest.raises(ValueError, match="重复"):
        generate_candidate_slots(case, s01, movable_role_ids=("role-cnc-02", "role-cnc-02"))

    assert set(STRATEGIES) == {"keep_current", "aisle_adjacent", "grid"}
