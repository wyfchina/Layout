"""阶段 3A 任务 3：敏感性推演与高峰拥堵回归测试。

全部推演为纯内存 hypothetical：输出必须标 ``isHypothetical``，且基准目录 JSON
SHA-256 在推演前后保持零变化。
"""

from __future__ import annotations

import dataclasses
import hashlib
from pathlib import Path

import pytest

from engine.solvers import sensitivity as sv

BENCHMARK_DIR = Path(__file__).resolve().parents[1] / "cases" / "benchmarks" / "bm_mfg_wh_01"
FIXED_COMPUTED_AT = "2026-12-25T06:30:00+08:00"
BASELINE = "s01_baseline"
IMPROVED = "s02_improved"
FORKLIFT = "eqp-forklift-2t"
CART = "eqp-cart-manual"


def _hashes() -> dict[str, str]:
    return {
        path.relative_to(BENCHMARK_DIR).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(BENCHMARK_DIR.rglob("*.json"))
    }


@pytest.fixture(scope="module")
def baseline_scenario(benchmark_case):
    return benchmark_case.scenario(BASELINE)


def test_volume_sweep_matrix(benchmark_case, baseline_scenario) -> None:
    result = sv.volume_sweep(benchmark_case, baseline_scenario, computed_at=FIXED_COMPUTED_AT)
    assert result["mode"] == "volume_sweep"
    assert result["isHypothetical"] is True

    rows = {row["multiplier"]: row for row in result["rows"]}
    assert sorted(rows) == [0.8, 1.0, 1.2, 1.5]
    assert rows[1.0]["tvdActual"]["total"] == pytest.approx(6189.0)
    assert rows[1.0]["tvdActual"]["PR"] == pytest.approx(5840.0)
    assert rows[1.0]["annualOpex"] == pytest.approx(103204.861111, abs=1e-4)
    assert rows[1.2]["tvdActual"]["total"] == pytest.approx(7407.0)
    assert rows[1.2]["annualOpex"] == pytest.approx(123845.83, abs=0.01)
    assert rows[1.5]["tvdActual"]["PR"] == pytest.approx(8760.0)

    totals = [rows[multiplier]["tvdActual"]["total"] for multiplier in sorted(rows)]
    assert totals == sorted(totals)
    # 默认倍率区间内不触发需求台数跳变
    assert result["fleetStepChanges"] == []
    assert all(row["unreachableFlowCount"] == 0 for row in result["rows"])


def test_volume_sweep_detects_fleet_step_change(benchmark_case, baseline_scenario) -> None:
    result = sv.volume_sweep(
        benchmark_case, baseline_scenario, multipliers=[1.0, 2.5], computed_at=FIXED_COMPUTED_AT
    )
    steps = result["fleetStepChanges"]
    assert len(steps) == 1
    assert steps[0]["equipmentId"] == FORKLIFT
    assert (steps[0]["fromQty"], steps[0]["toQty"]) == (1, 2)
    assert (steps[0]["previousMultiplier"], steps[0]["multiplier"]) == (1.0, 2.5)


def test_volume_sweep_material_filter(benchmark_case, baseline_scenario) -> None:
    material_id = str(benchmark_case.anchors["materialDefinitions"][0]["id"])
    filtered = sv.volume_sweep(
        benchmark_case,
        baseline_scenario,
        multipliers=[1.0, 1.2],
        material_ids=[material_id],
        computed_at=FIXED_COMPUTED_AT,
    )
    full = sv.volume_sweep(
        benchmark_case, baseline_scenario, multipliers=[1.0, 1.2], computed_at=FIXED_COMPUTED_AT
    )
    assert filtered["materialIds"] == [material_id]
    assert filtered["rows"][0]["tvdActual"]["total"] == pytest.approx(
        full["rows"][0]["tvdActual"]["total"]
    )
    assert filtered["rows"][1]["tvdActual"]["total"] < full["rows"][1]["tvdActual"]["total"]


def test_edge_closure_reroutes_without_new_unreachable(benchmark_case, baseline_scenario) -> None:
    result = sv.edge_closure(
        benchmark_case, baseline_scenario, closed_edge_ids=["e-door"], computed_at=FIXED_COMPUTED_AT
    )
    assert result["mode"] == "edge_closure"
    assert result["isHypothetical"] is True
    assert result["missingEdgeIds"] == []
    assert result["newlyUnreachableFlows"] == []
    assert result["tvdActualDelta"]["total"] == pytest.approx(1200.0)
    assert result["tvdActualIncreasePct"] == pytest.approx(19.389239, abs=1e-6)

    rerouted = {item["flowId"]: item for item in result["reroutedFlows"]}
    assert set(rerouted) == {"flow-pr-06", "flow-pr-08"}
    assert (rerouted["flow-pr-06"]["baselineDistanceM"], rerouted["flow-pr-06"]["closedDistanceM"]) == (
        35.0,
        59.0,
    )
    assert (rerouted["flow-pr-08"]["baselineDistanceM"], rerouted["flow-pr-08"]["closedDistanceM"]) == (
        21.0,
        45.0,
    )
    assert result["handlingHoursDeltaByEquipment"][CART] == pytest.approx(0.333333, abs=1e-6)
    assert result["handlingHoursDeltaByEquipment"][FORKLIFT] == pytest.approx(0.0)


def test_edge_closure_reports_missing_edge(benchmark_case, baseline_scenario) -> None:
    result = sv.edge_closure(
        benchmark_case,
        baseline_scenario,
        closed_edge_ids=["e-door", "e-not-exist"],
        computed_at=FIXED_COMPUTED_AT,
    )
    assert result["missingEdgeIds"] == ["e-not-exist"]
    assert result["closedEdgeIds"] == ["e-door"]


def test_fleet_reduction_grades(benchmark_case, baseline_scenario) -> None:
    one = sv.fleet_reduction(
        benchmark_case,
        baseline_scenario,
        fleet_delta=[{"equipmentId": FORKLIFT, "deltaQty": -1}],
        computed_at=FIXED_COMPUTED_AT,
    )
    assert one["isHypothetical"] is True
    row = next(item for item in one["rows"] if item["equipmentId"] == FORKLIFT)
    assert row["availableQty"] == 1
    assert row["utilizationPct"] == pytest.approx(41.362847, abs=1e-6)
    assert row["grade"] == "normal"
    assert row["shortfallQty"] == 0

    zero = sv.fleet_reduction(
        benchmark_case,
        baseline_scenario,
        fleet_delta=[{"equipmentId": FORKLIFT, "deltaQty": -2}],
        computed_at=FIXED_COMPUTED_AT,
    )
    row_zero = next(item for item in zero["rows"] if item["equipmentId"] == FORKLIFT)
    assert row_zero["availableQty"] == 0
    assert row_zero["utilizationPct"] is None
    assert row_zero["grade"] == "over"
    assert row_zero["shortfallQty"] == 1


def test_congestion_falls_back_to_unapproved_assumption(benchmark_case) -> None:
    result = sv.congestion(
        benchmark_case, benchmark_case.scenario(IMPROVED), computed_at=FIXED_COMPUTED_AT
    )
    assert result["isHypothetical"] is True
    assert result["hasDesSim"] is False

    assumptions = result["assumptions"]
    assert assumptions["peakFactor"] == pytest.approx(1.25)
    assert assumptions["peakFactorSource"] == "assumptions.json:conceptualPeakFactor"
    assert assumptions["isUnapprovedAssumption"] is True
    assert "未批准假设" in assumptions["unapprovedNote"]
    assert assumptions["capacitySource"] == "default_reference"

    assert len(result["edgeCongestion"]) == 15
    assert {edge["grade"] for edge in result["edgeCongestion"]} == {"green"}
    assert result["summary"]["maxRhoPeak"] == pytest.approx(0.59375)
    assert result["summary"]["greenCount"] == 15
    assert result["summary"]["bottleneckEdgeIds"] == []

    crossing = result["crossingSummary"]
    assert crossing["totalConflicts"] == 9
    assert crossing["mixedTrafficEdgeCount"] == 3
    assert crossing["counterFlowEdgeCount"] == 6


def test_congestion_peak_factor_override_scales_rho(benchmark_case) -> None:
    result = sv.congestion(
        benchmark_case,
        benchmark_case.scenario(IMPROVED),
        peak_factor_override=2.0,
        computed_at=FIXED_COMPUTED_AT,
    )
    assert result["assumptions"]["peakFactor"] == pytest.approx(2.0)
    assert result["summary"]["maxRhoPeak"] == pytest.approx(0.59375 * 2.0 / 1.25, abs=1e-6)


def test_congestion_uses_des_sim_calendar_capacity_and_reliability(
    benchmark_case, baseline_scenario
) -> None:
    """内存注入 des_sim 视图：班次日历、通道能力与设备可用度折算生效，且不再标记未批准假设。"""
    des_sim = {
        "viewDomain": "des_sim",
        "schemaVersion": "1.0.0",
        "shiftCalendar": {"shiftsPerDay": 2, "hoursPerShift": 3.0},
        "peakFactor": 1.5,
        "aisleCapacities": [{"edgeId": "e-door", "capacityTripsPerHr": 20.0}],
        "equipmentReliability": [
            {
                "targetRef": {
                    "kind": "HandlingEquipmentProfile",
                    "id": FORKLIFT,
                    "revision": "rev-001",
                },
                "mtbfSec": 3600.0,
                "mttrSec": 900.0,
            }
        ],
        "replicationCount": 1,
    }
    scenario = dataclasses.replace(
        baseline_scenario, views={**baseline_scenario.views, "des_sim": des_sim}
    )
    result = sv.congestion(benchmark_case, scenario, computed_at=FIXED_COMPUTED_AT)

    assert result["isHypothetical"] is True
    assert result["hasDesSim"] is True
    assert result["warnings"] == []

    assumptions = result["assumptions"]
    assert assumptions["isUnapprovedAssumption"] is False
    assert assumptions["unapprovedNote"] is None
    assert assumptions["peakFactor"] == pytest.approx(1.5)
    assert assumptions["peakFactorSource"] == "views/des_sim.json"
    assert assumptions["shiftCalendar"] == des_sim["shiftCalendar"]
    # 班次日历决定周期工时：2 班 × 3 小时 = 6 小时（覆盖 case.yaml 的 8 小时）
    assert assumptions["periodWorkHours"] == pytest.approx(6.0)
    assert assumptions["capacitySource"] == "des_sim"

    door = next(row for row in result["edgeCongestion"] if row["edgeId"] == "e-door")
    assert door["capacitySource"] == "des_sim"
    assert door["capacityTripsPerHr"] == pytest.approx(20.0)
    expected_peak = door["periodTrips"] / 6.0 * 1.5
    assert door["peakTripsPerHr"] == pytest.approx(expected_peak, abs=1e-5)
    assert door["rhoPeak"] == pytest.approx(expected_peak / 20.0, abs=1e-5)
    assert {row["capacitySource"] for row in result["edgeCongestion"]} == {
        "des_sim",
        "default_reference",
    }

    reliability = result["equipmentReliability"]
    assert len(reliability) == 1
    row = reliability[0]
    assert row["equipmentId"] == FORKLIFT
    assert row["baselineAvailableQty"] == 2
    # 可用度 = MTBF / (MTBF + MTTR)
    availability = 3600.0 / (3600.0 + 900.0)
    assert row["availability"] == pytest.approx(availability)
    assert row["effectiveAvailableQty"] == pytest.approx(2 * availability, abs=1e-6)
    expected_utilization = row["handlingHours"] / (2 * availability * 6.0) * 100.0
    assert row["effectiveUtilizationPct"] == pytest.approx(expected_utilization, abs=1e-4)


def test_run_sensitivity_dispatch_and_validation(benchmark_case, baseline_scenario) -> None:
    dispatched = sv.run_sensitivity(
        benchmark_case,
        baseline_scenario,
        mode="volume_sweep",
        multipliers=[1.0],
        computed_at=FIXED_COMPUTED_AT,
    )
    assert dispatched["mode"] == "volume_sweep"
    assert len(dispatched["rows"]) == 1

    # 空 multipliers 视为「使用默认倍率区间」
    fallback = sv.run_sensitivity(
        benchmark_case, baseline_scenario, mode="volume_sweep", multipliers=[], computed_at=FIXED_COMPUTED_AT
    )
    assert len(fallback["rows"]) == len(sv.DEFAULT_MULTIPLIERS)

    with pytest.raises(ValueError):
        sv.run_sensitivity(
            benchmark_case,
            baseline_scenario,
            mode="volume_sweep",
            multipliers=[-1.0],
            computed_at=FIXED_COMPUTED_AT,
        )
    with pytest.raises(ValueError):
        sv.run_sensitivity(
            benchmark_case, baseline_scenario, mode="edge_closure", computed_at=FIXED_COMPUTED_AT
        )
    with pytest.raises(ValueError):
        sv.run_sensitivity(
            benchmark_case, baseline_scenario, mode="fleet_reduction", computed_at=FIXED_COMPUTED_AT
        )
    with pytest.raises(ValueError):
        sv.run_sensitivity(benchmark_case, baseline_scenario, mode="unknown_mode")


def test_sensitivity_never_touches_disk(benchmark_case, baseline_scenario) -> None:
    before = _hashes()
    sv.volume_sweep(benchmark_case, baseline_scenario, computed_at=FIXED_COMPUTED_AT)
    sv.edge_closure(
        benchmark_case, baseline_scenario, closed_edge_ids=["e-door"], computed_at=FIXED_COMPUTED_AT
    )
    sv.fleet_reduction(
        benchmark_case,
        baseline_scenario,
        fleet_delta=[{"equipmentId": FORKLIFT, "deltaQty": -1}],
        computed_at=FIXED_COMPUTED_AT,
    )
    sv.congestion(benchmark_case, baseline_scenario, computed_at=FIXED_COMPUTED_AT)
    assert _hashes() == before
