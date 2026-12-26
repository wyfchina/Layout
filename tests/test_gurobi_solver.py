"""阶段 4B-1 任务 1：可选 Gurobi 后端回归测试。

覆盖：授权探测（可用 / 缺包两种口径）、``qap_mip`` + ``mip_backend="gurobi"`` 双基准起点
黄金值与求解质量诊断、``crossings == 0`` 原生 MIQP 分支与暴力枚举一致、``crossings > 0``
线性化 MILP 分支代理分与阶段 1 权威复核分逐位一致、缺授权时 ``auto`` 平稳回退 CP-SAT 并记
``fallbackReason``、非法 ``mip_backend`` 报错，以及取消事件响应。
"""

from __future__ import annotations

import itertools
import json
import threading
from pathlib import Path
from typing import Any

import pytest

from engine.solvers import gurobi_solver
from engine.solvers.gurobi_solver import probe_gurobi, solve_qap_gurobi
from engine.solvers.optimizer import AssignmentModel, optimize

BENCHMARK_DIR = Path(__file__).resolve().parents[1] / "cases" / "benchmarks" / "bm_mfg_wh_01"
SOLVER_OPT_PATH = BENCHMARK_DIR / "scenarios" / "s02_improved" / "views" / "solver_opt.json"
FIXED_COMPUTED_AT = "2026-12-25T06:30:00+08:00"

#: 起点情景经阶段 1 权威复核的 TVD_actual(PR) 黄金值（与 CP-SAT / 暴力枚举一致）
GOLDEN_TVD_PR = {"s01_baseline": 4218.725865914974, "s02_improved": 3160.0}


@pytest.fixture(scope="module")
def solver_opt() -> dict[str, Any]:
    return json.loads(SOLVER_OPT_PATH.read_text(encoding="utf-8"))


def _mip_opt(solver_opt: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    return {**solver_opt, "solverMethod": "qap_mip", **overrides}


def _bruteforce_best_proxy(model: AssignmentModel) -> float:
    """暴力枚举全部合法指派，返回最小代理目标分（用于核验求解器最优性）。"""
    best: float | None = None
    for combo in itertools.product(*[model.options[role] for role in model.movable_order]):
        assignment = dict(zip(model.movable_order, combo))
        if model.hard_violations(assignment) > 0:
            continue
        score = float(model.proxy_objective(assignment)["score"])
        best = score if best is None else min(best, score)
    assert best is not None, "基准案例应至少存在一套合法指派"
    return best


def test_probe_gurobi_reports_available_license() -> None:
    probe = probe_gurobi(refresh=True)
    assert probe["available"] is True
    assert probe["version"] == "12.0.0"
    assert probe["reason"] is None


def test_probe_reports_not_installed_when_package_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gurobi_solver, "_PROBE_CACHE", None)

    def _boom() -> Any:
        raise ImportError("gurobipy 未安装")

    monkeypatch.setattr(gurobi_solver, "_import_gurobi", _boom)
    assert probe_gurobi(refresh=True) == {
        "available": False,
        "version": None,
        "reason": "GUROBI_NOT_INSTALLED",
    }


@pytest.mark.parametrize("scenario_id", ["s01_baseline", "s02_improved"])
def test_gurobi_mip_matches_golden_start_values(
    benchmark_case, solver_opt: dict[str, Any], scenario_id: str
) -> None:
    result = optimize(
        benchmark_case,
        benchmark_case.scenario(scenario_id),
        _mip_opt(solver_opt),
        mip_backend="gurobi",
        computed_at=FIXED_COMPUTED_AT,
    )
    assert result.status == "completed"
    stats = result.solver_stats
    assert stats["backend"] == "gurobi", "必须真实走 Gurobi，不得被静默回退掩盖"
    assert stats["branch"] == "linearized_milp"
    assert stats["seed"] == 42
    assert stats["threads"] == 1
    assert result.elapsed_sec < 5.0

    first_round = stats["rounds"][0]
    assert first_round["status"] == "OPTIMAL"
    assert first_round["bestBound"] is not None
    assert first_round["mipGap"] == pytest.approx(0.0, abs=1e-9)

    best = result.candidates[0]
    metrics = best.evaluation.receipt["metrics"]
    assert metrics["tvdActualPr"] == pytest.approx(GOLDEN_TVD_PR[scenario_id], abs=1e-6)
    # 代理分与权威复核分逐位一致
    assert best.proxy_score == best.objective["score"]
    assert best.evaluation.receipt["violations"] == []
    assert best.evaluation.receipt["unreachableFlows"] == []


def test_native_miqp_branch_matches_bruteforce_and_authority(
    benchmark_case, solver_opt: dict[str, Any]
) -> None:
    """``crossings == 0`` 时走原生 MIQP（不展开 y 辅助变量），最优值与暴力枚举、权威复核一致。"""
    opt = _mip_opt(solver_opt, objectiveWeights={**solver_opt["objectiveWeights"], "crossings": 0.0})
    scenario = benchmark_case.scenario("s01_baseline")
    expected = _bruteforce_best_proxy(AssignmentModel(benchmark_case, scenario, opt))

    result = optimize(
        benchmark_case, scenario, opt, mip_backend="gurobi", computed_at=FIXED_COMPUTED_AT
    )
    assert result.status == "completed"
    assert result.solver_stats["backend"] == "gurobi"
    assert result.solver_stats["branch"] == "native_miqp"

    best = result.candidates[0]
    assert best.proxy_score == pytest.approx(expected, abs=1e-9)
    assert best.proxy_score == best.objective["score"]
    assert best.evaluation.receipt["violations"] == []


def test_linearized_milp_branch_proxy_equals_authority(
    benchmark_case, solver_opt: dict[str, Any]
) -> None:
    """``crossings > 0`` 时走线性化 MILP，代理分与权威复核分逐位一致且等于暴力枚举最优。"""
    opt = _mip_opt(solver_opt)
    scenario = benchmark_case.scenario("s01_baseline")
    expected = _bruteforce_best_proxy(AssignmentModel(benchmark_case, scenario, opt))

    result = optimize(
        benchmark_case, scenario, opt, mip_backend="gurobi", computed_at=FIXED_COMPUTED_AT
    )
    assert result.solver_stats["branch"] == "linearized_milp"
    best = result.candidates[0]
    assert best.proxy_score == best.objective["score"]
    assert best.proxy_score == pytest.approx(expected, abs=1e-9)
    assert best.crossing["summary"]["totalConflicts"] == 7


def test_auto_falls_back_to_cp_sat_when_gurobi_unavailable(
    benchmark_case, solver_opt: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        gurobi_solver,
        "probe_gurobi",
        lambda *args, **kwargs: {
            "available": False,
            "version": None,
            "reason": "GUROBI_NOT_INSTALLED",
        },
    )
    result = optimize(
        benchmark_case,
        benchmark_case.scenario("s01_baseline"),
        _mip_opt(solver_opt),
        mip_backend="auto",
        computed_at=FIXED_COMPUTED_AT,
    )
    assert result.status == "completed"
    assert result.solver_stats["backend"] == "ortools_cp_sat_fallback"
    assert result.solver_stats["fallbackReason"] == "GUROBI_NOT_INSTALLED"
    metrics = result.candidates[0].evaluation.receipt["metrics"]
    assert metrics["tvdActualPr"] == pytest.approx(GOLDEN_TVD_PR["s01_baseline"], abs=1e-6)


def test_explicit_ortools_backend_skips_gurobi(
    benchmark_case, solver_opt: dict[str, Any]
) -> None:
    result = optimize(
        benchmark_case,
        benchmark_case.scenario("s01_baseline"),
        _mip_opt(solver_opt),
        mip_backend="ortools",
        computed_at=FIXED_COMPUTED_AT,
    )
    assert result.status == "completed"
    assert result.solver_stats["backend"] == "ortools_cp_sat_fallback"
    assert result.solver_stats["fallbackReason"] == "EXPLICIT_ORTOOLS"


def test_invalid_mip_backend_raises_value_error(
    benchmark_case, solver_opt: dict[str, Any]
) -> None:
    with pytest.raises(ValueError, match="mip_backend"):
        optimize(
            benchmark_case,
            benchmark_case.scenario("s01_baseline"),
            _mip_opt(solver_opt),
            mip_backend="cplex",
            computed_at=FIXED_COMPUTED_AT,
        )


def test_cancel_event_stops_gurobi_solver_directly(
    benchmark_case, solver_opt: dict[str, Any]
) -> None:
    model = AssignmentModel(
        benchmark_case, benchmark_case.scenario("s01_baseline"), _mip_opt(solver_opt)
    )
    event = threading.Event()
    event.set()
    solutions, stats = solve_qap_gurobi(model, top_n=1, time_limit_sec=5.0, cancel_event=event)
    assert solutions == []
    assert stats["backend"] == "gurobi"
    assert stats["rounds"] == []


def test_optimize_returns_cancelled_when_event_preset(
    benchmark_case, solver_opt: dict[str, Any]
) -> None:
    event = threading.Event()
    event.set()
    result = optimize(
        benchmark_case,
        benchmark_case.scenario("s01_baseline"),
        _mip_opt(solver_opt),
        cancel_event=event,
        mip_backend="gurobi",
        computed_at=FIXED_COMPUTED_AT,
    )
    assert result.status == "cancelled"
    assert result.candidates == []
