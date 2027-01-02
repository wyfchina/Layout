"""阶段 5B-1 支柱三 + 四：预算 ε-约束 Pareto 与备选走廊 0-1 联合寻优回归测试。

覆盖：CP-SAT 与 Gurobi 在紧预算 + ``max_relocated_count=1`` 下最优值一致、``max_relocation_budget=0``
返回零搬迁原位解、备选走廊四类非法情形（穿墙 / 出厂房含 L 型缺口 / 悬空节点 / 超 5 条）结构化拒绝、
合法快捷走廊在预算充足时被选中且严格优于仅搬工位方案、故障注入情景强制经济性为 ``None``、
非法预算档位与 ``maxOpenCorridors`` 抛 ``ValueError``、以及 ``cancel_event`` 已置位时不抛异常且标 ``cancelled``。
"""

from __future__ import annotations

import copy
import json
import threading
from pathlib import Path
from typing import Any

import pytest
from conftest import LEGACY_FLOW_SCOPE, with_flow_scope  # 阶段 7A-1 历史轨显式口径

from engine.parsers.case_loader import CasePackage, ScenarioPackage, load_case
from engine.solvers.gurobi_solver import probe_gurobi
from engine.solvers.optimizer import optimize
from engine.solvers.pareto import (
    CODE_BLOCKED,
    CODE_DANGLING_NODE,
    CODE_OUT_OF_BOUNDS,
    CODE_TOO_MANY,
    MAX_BUDGET_LEVELS,
    MAX_CANDIDATE_CORRIDORS,
    CorridorValidationError,
    optimize_pareto,
    validate_candidate_corridors,
)
from engine.solvers.slot_generator import build_solver_opt, generate_candidate_slots

ROOT = Path(__file__).resolve().parents[1]
CASE_DIR = ROOT / "cases" / "benchmarks" / "bm_mfg_wh_01"
MOVABLE: tuple[str, ...] = ("role-cnc-02", "role-wash-01", "role-asm-01")
S02_SOLVER_OPT_PATH = CASE_DIR / "scenarios" / "s02_improved" / "views" / "solver_opt.json"

LEGAL_CORRIDOR: dict[str, Any] = {
    "corridorId": "corr-door-heavy",
    "label": "中央窄门重载旁路",
    "fromNode": {"nodeId": "n-door-l"},
    "toNode": {"nodeId": "n-door-r"},
    "widthM": 3.0,
    "costMultiplier": 1.0,
    "allowedModes": ["forklift", "agv", "manual_cart", "pedestrian"],
    "heightLimitM": 4.5,
    "constructionCost": 50000.0,
    "oneWay": False,
}


@pytest.fixture(scope="module")
def case() -> CasePackage:
    # 阶段 7A-1 历史轨：显式 legacy_all_sum（内存副本，不改磁盘与冻结资产）
    return with_flow_scope(load_case(CASE_DIR), LEGACY_FLOW_SCOPE)


@pytest.fixture(scope="module")
def s02_solver_opt() -> dict[str, Any]:
    return json.loads(S02_SOLVER_OPT_PATH.read_text(encoding="utf-8"))


def _corridor(
    corridor_id: str,
    from_node: dict[str, Any],
    to_node: dict[str, Any],
    *,
    construction_cost: float = 10000.0,
) -> dict[str, Any]:
    return {
        "corridorId": corridor_id,
        "label": f"测试走廊 {corridor_id}",
        "fromNode": from_node,
        "toNode": to_node,
        "widthM": 3.0,
        "costMultiplier": 1.0,
        "allowedModes": ["forklift", "agv", "manual_cart", "pedestrian"],
        "constructionCost": construction_cost,
    }


def _six_valid_corridors() -> list[dict[str, Any]]:
    pairs = [
        ("n-w-s", "n-w-m"),
        ("n-w-m", "n-door-l"),
        ("n-door-r", "n-e-m"),
        ("n-e-m", "n-qa-acc"),
        ("n-qa-acc", "n-e-e"),
        ("n-w-n", "n-m-n1"),
    ]
    return [
        _corridor(f"corr-{index:02d}", {"nodeId": start}, {"nodeId": end})
        for index, (start, end) in enumerate(pairs, start=1)
    ]


def _l_notch_layout(scenario: ScenarioPackage) -> dict[str, Any]:
    """带 L 型缺口（凹多边形）的内存草稿平面。"""
    draft = copy.deepcopy(scenario.layout)
    draft["floorBoundary"] = [
        {"x": 0.0, "y": 0.0},
        {"x": 30.0, "y": 0.0},
        {"x": 30.0, "y": 8.0},
        {"x": 40.0, "y": 8.0},
        {"x": 40.0, "y": 24.0},
        {"x": 0.0, "y": 24.0},
    ]
    return draft


def test_cp_sat_and_gurobi_agree_under_tight_budget(
    case: CasePackage, s02_solver_opt: dict[str, Any]
) -> None:
    """紧预算 + 最多搬迁 1 个工位时，CP-SAT 与 Gurobi 12 的最优 tvdActualPr 与目标分必须一致。"""
    capability = probe_gurobi(refresh=True)
    if not capability["available"]:
        pytest.skip(f"本机 Gurobi 不可用，跳过一致性比对：{capability['reason']}")

    s01 = case.scenario("s01_baseline")
    slots = generate_candidate_slots(case, s01, movable_role_ids=MOVABLE)
    mip_opt = build_solver_opt(
        case,
        candidate_slots=slots["candidateSlots"],
        movable_role_ids=MOVABLE,
        solver_opt_template={
            **s02_solver_opt,
            "solverMethod": "qap_mip",
            "timeLimitSec": 20,
            "topN": 1,
        },
    )
    costs = {role_id: 100.0 for role_id in MOVABLE}

    results: dict[str, tuple[float, float, list[str]]] = {}
    for backend in ("ortools", "gurobi"):
        result = optimize(
            case,
            s01,
            mip_opt,
            mip_backend=backend,
            max_relocation_budget=150.0,
            max_relocated_count=1,
            relocation_cost_by_role=costs,
        )
        assert result.status == "completed", f"{backend} 未求出可行解"
        best = result.candidates[0]
        results[backend] = (
            float(best.evaluation.receipt["metrics"]["tvdActualPr"]),
            float(best.objective["score"]),
            sorted(
                role_id for role_id, option in best.assignment.items() if option.is_relocated
            ),
        )

    assert results["ortools"][0] == pytest.approx(results["gurobi"][0], abs=1e-6)
    assert results["ortools"][1] == pytest.approx(results["gurobi"][1], abs=1e-6)
    assert results["ortools"][2] == results["gurobi"][2]
    tvd, score, relocated = results["ortools"]
    assert tvd == pytest.approx(5965.481083, abs=1e-6)
    assert score == pytest.approx(6393.485558, abs=1e-6)
    assert relocated == ["role-wash-01"]


def test_zero_budget_returns_zero_relocation_solution(
    case: CasePackage, s02_solver_opt: dict[str, Any]
) -> None:
    """``max_relocation_budget=0`` 必须返回零搬迁原位解（s02 原位解 tvdActualPr = 3160.0）。"""
    s02 = case.scenario("s02_improved")
    result = optimize(case, s02, s02_solver_opt, max_relocation_budget=0.0)

    assert result.status == "completed", result.status
    best = result.candidates[0]
    assert best.evaluation.receipt["metrics"]["tvdActualPr"] == pytest.approx(3160.0, abs=1e-6)
    assert [role_id for role_id, option in best.assignment.items() if option.is_relocated] == []


def test_corridor_validation_rejects_illegal_corridors(
    case: CasePackage, s02_solver_opt: dict[str, Any]
) -> None:
    """穿墙 / 出厂房（含 L 型缺口）/ 悬空节点 / 超 5 条一律结构化拒绝并给中文原因。"""
    s02 = case.scenario("s02_improved")

    blocked = _corridor("corr-wall", {"x": 12.0, "y": 15.0}, {"x": 28.0, "y": 15.0})
    with pytest.raises(CorridorValidationError) as blocked_error:
        validate_candidate_corridors(case, s02, [blocked])
    assert {item["code"] for item in blocked_error.value.to_issues()} == {CODE_BLOCKED}
    blocked_messages = [item["message"] for item in blocked_error.value.to_issues()]
    assert all("obs-" not in message for message in blocked_messages), (
        f"穿墙报错不得直出内部障碍编号：{blocked_messages}"
    )
    north_wall = next(
        item for item in s02.layout["obstacles"] if str(item["obstacleId"]) == "obs-wall-north"
    )
    assert any(str(north_wall["displayName"]) in message for message in blocked_messages), (
        f"穿墙报错必须给中文障碍名称（{north_wall['displayName']}）：{blocked_messages}"
    )

    outside = _corridor("corr-outside", {"nodeId": "n-w-s"}, {"x": 45.0, "y": 10.0})
    with pytest.raises(CorridorValidationError) as outside_error:
        validate_candidate_corridors(case, s02, [outside])
    assert {item["code"] for item in outside_error.value.to_issues()} == {CODE_OUT_OF_BOUNDS}

    notch = _corridor("corr-notch", {"x": 32.0, "y": 2.0}, {"x": 38.0, "y": 2.0})
    with pytest.raises(CorridorValidationError) as notch_error:
        validate_candidate_corridors(
            case, s02, [notch], layout_override=_l_notch_layout(s02)
        )
    assert {item["code"] for item in notch_error.value.to_issues()} == {CODE_OUT_OF_BOUNDS}

    dangling = _corridor("corr-dangling", {"nodeId": "n-not-exist"}, {"nodeId": "n-door-r"})
    with pytest.raises(CorridorValidationError) as dangling_error:
        validate_candidate_corridors(case, s02, [dangling])
    assert {item["code"] for item in dangling_error.value.to_issues()} == {CODE_DANGLING_NODE}

    too_many = _six_valid_corridors()
    assert len(too_many) == MAX_CANDIDATE_CORRIDORS + 1
    with pytest.raises(CorridorValidationError) as many_error:
        validate_candidate_corridors(case, s02, too_many)
    assert CODE_TOO_MANY in {item["code"] for item in many_error.value.to_issues()}

    for error in (blocked_error, outside_error, notch_error, dangling_error, many_error):
        for item in error.value.to_issues():
            assert any("\u4e00" <= char <= "\u9fff" for char in item["message"])


def test_legal_shortcut_corridor_is_selected_and_beats_relocation_only(
    case: CasePackage, s02_solver_opt: dict[str, Any]
) -> None:
    """合法快捷走廊在预算充足时被选中，且 tvdActualPr 严格优于仅搬工位方案。"""
    s02 = case.scenario("s02_improved")
    solver_opt = {**s02_solver_opt, "timeLimitSec": 20}

    relocation_only = optimize_pareto(
        case, s02, solver_opt, budget_levels=[50000.0], max_open_corridors=0
    )
    with_corridor = optimize_pareto(
        case,
        s02,
        solver_opt,
        budget_levels=[0.0, 50000.0],
        max_open_corridors=1,
        candidate_corridors=[LEGAL_CORRIDOR],
    )

    assert relocation_only.status == "completed"
    assert with_corridor.status == "completed"
    assert relocation_only.frontier, "仅搬工位方案应至少有一个前沿点"
    best_relocation_only = min(point.metric_value for point in relocation_only.frontier)
    assert best_relocation_only == pytest.approx(3160.0, abs=1e-6)

    corridor_points = [
        point
        for point in with_corridor.frontier
        if any(item["corridorId"] == "corr-door-heavy" for item in point.opened_corridors)
    ]
    assert corridor_points, "预算充足时必须选中合法快捷走廊"
    best_with_corridor = corridor_points[0]
    assert best_with_corridor.metric_value == pytest.approx(2520.0, abs=1e-6)
    assert best_with_corridor.metric_value < best_relocation_only - 1e-6
    assert best_with_corridor.corridor_investment == pytest.approx(50000.0)
    assert best_with_corridor.total_investment == pytest.approx(
        best_with_corridor.relocation_investment + 50000.0
    )
    assert best_with_corridor.investment_is_unapproved is True
    assert best_with_corridor.payback_years is not None
    assert best_with_corridor.opened_corridors[0]["label"] == "中央窄门重载旁路"

    summaries = with_corridor.corridor_summaries
    assert len(summaries) == 1
    assert summaries[0]["corridorId"] == "corr-door-heavy"
    assert summaries[0]["frontierCount"] == 1
    assert summaries[0]["minOpenBudget"] == pytest.approx(50000.0)

    zero_point = with_corridor.frontier[0]
    assert zero_point.total_investment == 0.0
    assert zero_point.role_label == "现状零投入"
    assert zero_point.payback_years is None
    assert [point.frontier_rank for point in with_corridor.frontier] == list(
        range(1, len(with_corridor.frontier) + 1)
    )
    assert [point.candidate.rank for point in with_corridor.frontier] == [
        point.frontier_rank for point in with_corridor.frontier
    ]


def test_fault_injection_forces_economics_to_none(
    case: CasePackage, s02_solver_opt: dict[str, Any]
) -> None:
    """``s03_fault_injection`` 起点含不可达流线，必须强制 ``annualOpexSaving`` / ``paybackYears`` 为 None。

    阶段 7A-1 第二次复审第 2 项改动说明（**显式记录，非静默改断言**）：
    全部候选不可推荐时推荐前沿必须为空，诊断结果保留在 ``allBudgetPoints``；
    因此本用例由「前沿非空」改为「前沿为空 + all_points 保留诊断且经济性为 None」。
    """
    s03 = case.scenario("s03_fault_injection")
    slots = generate_candidate_slots(case, s03, movable_role_ids=MOVABLE)
    solver_opt = build_solver_opt(
        case,
        candidate_slots=slots["candidateSlots"],
        movable_role_ids=MOVABLE,
        solver_opt_template={**s02_solver_opt, "timeLimitSec": 20, "topN": 1},
    )

    result = optimize_pareto(
        case, s03, solver_opt, budget_levels=[0.0, 300.0], max_open_corridors=0
    )
    assert result.status == "completed"
    assert result.baseline["kpiCounts"]["unreachableFlows"] == 1
    assert result.frontier == [], "全部候选不可推荐时推荐前沿必须为空"
    assert result.all_points, "诊断结果仍应保留在 allBudgetPoints"
    for point in result.all_points:
        assert point.is_eligible_for_recommendation is False
        assert point.annual_opex_saving is None
        assert point.payback_years is None


def test_invalid_budget_levels_and_max_open_raise(
    case: CasePackage, s02_solver_opt: dict[str, Any]
) -> None:
    """非法预算档位与 ``max_open_corridors`` 一律抛 ``ValueError``（中文原因）。"""
    s02 = case.scenario("s02_improved")

    with pytest.raises(ValueError, match="budget_levels"):
        optimize_pareto(case, s02, s02_solver_opt, budget_levels=[-1.0])
    with pytest.raises(ValueError, match="budget_levels"):
        optimize_pareto(case, s02, s02_solver_opt, budget_levels=[])
    with pytest.raises(ValueError, match="budget_levels"):
        optimize_pareto(
            case, s02, s02_solver_opt, budget_levels=[float(index) for index in range(MAX_BUDGET_LEVELS + 1)]
        )
    with pytest.raises(ValueError, match="max_open_corridors"):
        optimize_pareto(case, s02, s02_solver_opt, max_open_corridors=-1)
    with pytest.raises(ValueError, match="pareto_metric"):
        optimize_pareto(case, s02, s02_solver_opt, pareto_metric="notAMetric")


def test_budget_levels_are_deduped_sorted_and_include_zero(
    case: CasePackage, s02_solver_opt: dict[str, Any]
) -> None:
    """显式档位去重升序，且始终包含 0.0 零投入基准。"""
    s02 = case.scenario("s02_improved")
    result = optimize_pareto(
        case,
        s02,
        {**s02_solver_opt, "timeLimitSec": 20},
        budget_levels=[50000.0, 50000.0, 25000.0],
        max_open_corridors=0,
    )
    assert result.budget_levels == [0.0, 25000.0, 50000.0]
    assert result.max_open_corridors == 0
    assert len(result.all_points) <= len(result.budget_levels)


def test_cancel_event_returns_cancelled(
    case: CasePackage, s02_solver_opt: dict[str, Any]
) -> None:
    """``cancel_event`` 已置位时不抛异常，直接返回 ``cancelled`` 且前沿为空。"""
    s02 = case.scenario("s02_improved")
    cancel_event = threading.Event()
    cancel_event.set()

    result = optimize_pareto(
        case,
        s02,
        {**s02_solver_opt, "timeLimitSec": 20},
        budget_levels=[0.0, 50000.0],
        max_open_corridors=1,
        candidate_corridors=[LEGAL_CORRIDOR],
        cancel_event=cancel_event,
    )
    assert result.status == "cancelled"
    assert result.frontier == []
    assert any("取消" in warning for warning in result.warnings)
    assert result.solver_stats["subSolveCount"] == 0
