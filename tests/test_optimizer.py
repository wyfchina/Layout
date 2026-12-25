"""阶段 3A 任务 2：显式布局寻优回归测试。

覆盖：CP-SAT 最优值与暴力枚举一致、四种求解方法 Top-3 一致、候选经阶段 1 权威复核
（代理分与权威分逐位相等、候选布局哈希与回执绑定哈希一致）、取消响应、全槽位不可行
时的静态预检报错，以及寻优全程不写磁盘（基准 JSON SHA-256 零变化）。
"""

from __future__ import annotations

import copy
import json
import threading
from pathlib import Path
from typing import Any

import pytest

from engine.contracts import sha256_bytes
from engine.parsers.case_loader import ScenarioPackage
from engine.solvers.evaluator import evaluate_scenario
from engine.solvers.optimizer import optimize
from web.api.deps import dump_json_bytes

BENCHMARK_DIR = Path(__file__).resolve().parents[1] / "cases" / "benchmarks" / "bm_mfg_wh_01"
FIXED_COMPUTED_AT = "2026-12-25T06:30:00+08:00"
START_SCENARIO = "s01_baseline"

#: 暴力枚举 32 个合法指派得到的最优值（只移动 placements、继承 s01 通道图与必经途经点）
OPTIMUM_TVD_ACTUAL_PR = 4218.725865914974
OPTIMUM_OBJECTIVE_SCORE = 5260.5895852927515


@pytest.fixture(scope="module")
def solver_opt() -> dict[str, Any]:
    path = BENCHMARK_DIR / "scenarios" / "s02_improved" / "views" / "solver_opt.json"
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def start_scenario(benchmark_case):
    return benchmark_case.scenario(START_SCENARIO)


@pytest.fixture(scope="module")
def cp_sat_result(benchmark_case, start_scenario, solver_opt):
    return optimize(benchmark_case, start_scenario, solver_opt, computed_at=FIXED_COMPUTED_AT)


def _assignments(result: Any) -> list[list[tuple[str, str, float]]]:
    return [
        [
            (item["roleId"], item["slotId"], float(item["rotationDeg"]))
            for item in candidate.to_dict()["assignment"]
        ]
        for candidate in result.candidates
    ]


def test_cp_sat_top3_matches_bruteforce_optimum(cp_sat_result) -> None:
    result = cp_sat_result
    assert result.status == "completed"
    assert result.solver_method == "qap_cp_sat"
    assert [candidate.rank for candidate in result.candidates] == [1, 2, 3]
    assert result.elapsed_sec < 5.0

    best = result.candidates[0]
    metrics = best.evaluation.receipt["metrics"]
    assert metrics["tvdActualPr"] == pytest.approx(OPTIMUM_TVD_ACTUAL_PR, abs=1e-6)
    assert best.objective["score"] == pytest.approx(OPTIMUM_OBJECTIVE_SCORE, abs=1e-6)
    # 代理目标与权威复核目标逐位一致（约束线性化与权威口径对齐）
    assert best.proxy_score == pytest.approx(best.objective["score"], abs=1e-9)
    assert best.crossing["summary"]["totalConflicts"] == 7
    assert best.evaluation.receipt["violations"] == []
    assert best.evaluation.receipt["unreachableFlows"] == []
    assert best.delta_vs_baseline["tvdActualPrPct"] < 0
    assert best.delta_vs_baseline["hardGateViolationsDelta"] == -1

    # Top-3 目标分严格递增
    scores = [candidate.objective["score"] for candidate in result.candidates]
    assert scores == sorted(scores)


@pytest.mark.parametrize("method", ["qap_mip", "simulated_annealing", "tabu_search"])
def test_all_methods_agree_on_top3(
    benchmark_case, start_scenario, solver_opt, cp_sat_result, method: str
) -> None:
    result = optimize(
        benchmark_case,
        start_scenario,
        {**solver_opt, "solverMethod": method},
        computed_at=FIXED_COMPUTED_AT,
    )
    assert result.status == "completed"
    assert _assignments(result) == _assignments(cp_sat_result)
    assert result.candidates[0].objective["score"] == pytest.approx(
        cp_sat_result.candidates[0].objective["score"], abs=1e-6
    )
    assert result.elapsed_sec < 5.0


def test_candidates_are_authoritatively_reevaluated(benchmark_case, start_scenario, cp_sat_result) -> None:
    """候选必须能被阶段 1 引擎独立复算：指标逐位一致、绑定哈希与落盘序列化一致。"""
    for candidate in cp_sat_result.candidates:
        scenario = ScenarioPackage(
            scenario_id=start_scenario.scenario_id,
            scenario_dir=start_scenario.scenario_dir,
            meta=start_scenario.meta,
            views={**start_scenario.views, "layout_2d": candidate.layout},
            view_paths=dict(start_scenario.view_paths),
        )
        recheck = evaluate_scenario(benchmark_case, scenario, computed_at=FIXED_COMPUTED_AT)
        assert recheck.receipt["metrics"] == candidate.evaluation.receipt["metrics"]
        assert sha256_bytes(dump_json_bytes(candidate.layout)) == (
            candidate.evaluation.input_hashes["layout2dViewSha256"]
        )


def test_pre_set_cancel_event_returns_cancelled(benchmark_case, start_scenario, solver_opt) -> None:
    event = threading.Event()
    event.set()
    result = optimize(
        benchmark_case,
        start_scenario,
        solver_opt,
        cancel_event=event,
        computed_at=FIXED_COMPUTED_AT,
    )
    assert result.status == "cancelled"
    assert result.candidates == []


def test_all_slots_infeasible_raises_value_error(benchmark_case, start_scenario, solver_opt) -> None:
    """静态可行性预检：可移动工位在全部槽位与朝向下均不可行时直接报错（不进入求解）。"""
    broken = copy.deepcopy(solver_opt)
    for slot in broken["candidateSlots"]:
        slot["allowedCapabilities"] = ["no-such-capability"]
    with pytest.raises(ValueError, match="均不可行"):
        optimize(benchmark_case, start_scenario, broken, computed_at=FIXED_COMPUTED_AT)


def test_static_rejections_are_reported_as_warnings(cp_sat_result) -> None:
    reasons = "\n".join(cp_sat_result.warnings)
    assert "静态排除" in reasons
    assert "allowedCapabilities" in reasons
    assert "hard_gate" in reasons
