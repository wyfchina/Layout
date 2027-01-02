"""阶段 6A-1 任务一：真实搬运双口径核算单测。

覆盖：装载率取整（Q=1050 / U=100 / η=0.75 → 14 趟）、退化恒等式（与阶段 1 基准逐位一致）、
空车回程（γ=1.0 时逐流线空驶车次 == 有效车次、传送带不产生空驶）、单向通道导致空车回程不可达时的
诚实门控（``opexComparable=False`` + ``annualOpexDelta=None`` + 中文告警）、以及全部参数越界校验。

所有用例只读基准案例包或使用**内存副本**（``dataclasses.replace``），不写盘、不改冻结资产。
"""

from __future__ import annotations

import copy
import dataclasses
import json
from pathlib import Path
from typing import Any

import pytest
from conftest import LEGACY_FLOW_SCOPE, with_flow_scope  # 阶段 7A-1 历史轨显式口径

from engine.parsers.case_loader import CasePackage, ScenarioPackage, load_case
from engine.solvers.evaluator import evaluate_scenario
from engine.solvers.realistic_logistics import evaluate_realistic_logistics

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CASE_ID = "bm_mfg_wh_01"
BENCHMARK_CASE = PROJECT_ROOT / "cases" / "benchmarks" / CASE_ID
SCENARIO_ID = "s01_baseline"
#: 装载率取整用例使用的流线与设备（见 §1.2 验收）
LOAD_FACTOR_FLOW_ID = "flow-pr-01"
LOAD_FACTOR_MATERIAL_ID = "mat-housing-a"
LOAD_FACTOR_UNIT_LOAD = 100.0
LOAD_FACTOR_VOLUME = 1050.0


@pytest.fixture(scope="module")
def case() -> CasePackage:
    # 阶段 7A-1 历史轨：显式 legacy_all_sum（内存副本，不改磁盘与冻结资产）
    return with_flow_scope(load_case(BENCHMARK_CASE), LEGACY_FLOW_SCOPE)


@pytest.fixture(scope="module")
def scenario(case: CasePackage) -> ScenarioPackage:
    return case.scenario(SCENARIO_ID)


def _with_anchors(case: CasePackage, anchors: dict[str, Any]) -> CasePackage:
    return dataclasses.replace(case, anchors=anchors)


def _with_layout(scenario: ScenarioPackage, layout: dict[str, Any]) -> ScenarioPackage:
    return dataclasses.replace(scenario, views={**scenario.views, "layout_2d": layout})


def _flow_row(payload: dict[str, Any], flow_id: str) -> dict[str, Any]:
    return next(row for row in payload["flows"] if row["flowId"] == flow_id)


def _load_factor_case(case: CasePackage) -> CasePackage:
    """把 ``flow-pr-01`` 调整为 Q=1050、U=100（基准强度 10.5 趟/周期）。"""
    anchors = copy.deepcopy(case.anchors)
    for material in anchors["materialDefinitions"]:
        if material["id"] == LOAD_FACTOR_MATERIAL_ID:
            material["plannedVolumePerPeriod"] = LOAD_FACTOR_VOLUME
    for flow in anchors["materialFlowSpecs"]:
        if flow["id"] == LOAD_FACTOR_FLOW_ID:
            flow["unitLoad"] = LOAD_FACTOR_UNIT_LOAD
    return _with_anchors(case, anchors)


def test_load_factor_rounds_trips_up(case: CasePackage, scenario: ScenarioPackage) -> None:
    """Q=1050、U=100、η=0.75 → 14 趟；ceil_trips=False → 14.0；η=0.8 时取整到 14。"""
    tuned = _load_factor_case(case)

    rounded = evaluate_realistic_logistics(
        tuned, scenario, load_factor=0.75, ceil_trips=True, empty_return_ratio=0.0
    )
    row = _flow_row(rounded, LOAD_FACTOR_FLOW_ID)
    assert row["baseTrips"] == pytest.approx(10.5, abs=1e-9)
    assert row["effectiveTrips"] == pytest.approx(14.0, abs=1e-9)

    unrounded = evaluate_realistic_logistics(
        tuned, scenario, load_factor=0.75, ceil_trips=False, empty_return_ratio=0.0
    )
    assert _flow_row(unrounded, LOAD_FACTOR_FLOW_ID)["effectiveTrips"] == pytest.approx(14.0, abs=1e-9)

    fractional = evaluate_realistic_logistics(
        tuned, scenario, load_factor=0.8, ceil_trips=True, empty_return_ratio=0.0
    )
    # 1050 / (100 × 0.8) = 13.125 → 向上取整为 14 趟
    assert _flow_row(fractional, LOAD_FACTOR_FLOW_ID)["effectiveTrips"] == pytest.approx(14.0, abs=1e-9)
    fractional_raw = evaluate_realistic_logistics(
        tuned, scenario, load_factor=0.8, ceil_trips=False, empty_return_ratio=0.0
    )
    assert _flow_row(fractional_raw, LOAD_FACTOR_FLOW_ID)["effectiveTrips"] == pytest.approx(13.125, abs=1e-9)


def test_from_to_trip_keeps_base_trips_unless_opted_in(
    case: CasePackage, scenario: ScenarioPackage
) -> None:
    """``from_to_trip`` 默认不套用装载率，显式开启后才按 η 折算。"""
    default = evaluate_realistic_logistics(case, scenario, load_factor=0.5, ceil_trips=False)
    row = _flow_row(default, "flow-ft-01")
    assert row["baseTrips"] == pytest.approx(15.0, abs=1e-9)
    assert row["effectiveTrips"] == pytest.approx(15.0, abs=1e-9)

    opted_in = evaluate_realistic_logistics(
        case, scenario, load_factor=0.5, ceil_trips=False, apply_load_factor_to_from_to=True
    )
    assert _flow_row(opted_in, "flow-ft-01")["effectiveTrips"] == pytest.approx(30.0, abs=1e-9)


def test_degenerate_identity_matches_stage1_baseline(
    case: CasePackage, scenario: ScenarioPackage
) -> None:
    """η=1.0、不取整、γ=0.0 时与阶段 1 基准逐位一致（误差 < 1e-6）。

    阶段 7A-1 迁移登记：真实物流从逐条流线排除主观关系（SU），物理总距不再含 SU；
    原期望 ``PR+FT+SU``（s01=6189.0）→ 新期望 ``PR+FT``（s01=6090.0），
    并断言 ``excludedSubjectiveFlowCount`` 与 ``logisticsScope``。
    """
    baseline = evaluate_scenario(case, scenario)
    metrics = baseline.receipt["metrics"]
    baseline_tvd = float(metrics["tvdActualPr"]) + float(metrics["tvdActualFt"])

    payload = evaluate_realistic_logistics(
        case, scenario, load_factor=1.0, ceil_trips=False, empty_return_ratio=0.0
    )
    assert payload["isHypothetical"] is True
    assert payload["policyVersion"] == "7a.1"
    assert payload["logisticsScope"]["isLegacyReplay"] is True
    assert payload["excludedSubjectiveFlowCount"] >= 1
    assert all(row["flowType"] != "subjective_opinion" for row in payload["flows"])
    assert payload["realistic"]["tvdTotalM"] == pytest.approx(baseline_tvd, abs=1e-6)
    assert payload["realistic"]["annualOpexTotal"] == pytest.approx(
        float(metrics["annualOpex"]), abs=1e-6
    )
    assert payload["realistic"]["tvdEmptyM"] == pytest.approx(0.0, abs=1e-9)

    for row in payload["equipmentSummary"]:
        assert row["totalHours"] == pytest.approx(
            float(metrics["handlingHoursByEquipment"][row["equipmentId"]]), abs=1e-6
        )
        assert row["requiredFleetDelta"] == 0

    assert payload["delta"]["tvdDeltaM"] == pytest.approx(0.0, abs=1e-6)
    assert payload["delta"]["hoursDelta"] == pytest.approx(0.0, abs=1e-6)
    assert payload["delta"]["annualOpexDelta"] == pytest.approx(0.0, abs=1e-6)
    assert payload["delta"]["opexComparable"] is True
    assert payload["realistic"]["unreachableLoadedCount"] == 0
    assert payload["realistic"]["unreachableEmptyCount"] == 0


def test_empty_return_generates_reverse_trips(case: CasePackage, scenario: ScenarioPackage) -> None:
    """γ=1.0 时每条非主观可达流线的空驶车次 == 有效车次，且空驶总距与工时为正。"""
    payload = evaluate_realistic_logistics(
        case, scenario, load_factor=1.0, ceil_trips=False, empty_return_ratio=1.0
    )
    # 阶段 7A-1 迁移登记：SU 恒不进入真实物流流线明细（原期望含主观流线行 → 新期望不含，
    # 改由 excludedSubjectiveFlowCount 计数）
    assert not [row for row in payload["flows"] if row["flowType"] == "subjective_opinion"]
    assert payload["excludedSubjectiveFlowCount"] >= 1

    hauling_rows = [row for row in payload["flows"] if row["flowType"] != "subjective_opinion"]
    assert hauling_rows
    for row in hauling_rows:
        assert row["reachable"] is True
        assert row["emptyReturnUnreachable"] is False
        assert row["emptyTrips"] == pytest.approx(row["effectiveTrips"], abs=1e-6)
        assert row["emptyDistanceM"] > 0

    assert payload["realistic"]["tvdEmptyM"] > 0
    assert payload["realistic"]["emptyHours"] > 0
    assert payload["realistic"]["tvdTotalM"] == pytest.approx(
        payload["realistic"]["tvdLoadedM"] + payload["realistic"]["tvdEmptyM"], abs=1e-6
    )
    for row in payload["equipmentSummary"]:
        assert row["emptyHours"] > 0
        assert row["totalHours"] == pytest.approx(row["loadedHours"] + row["emptyHours"], abs=1e-6)


def test_conveyor_equipment_has_no_empty_return(
    case: CasePackage, scenario: ScenarioPackage
) -> None:
    """传送带设备默认不产生空驶；显式分设备比例可覆盖该默认。"""
    anchors = copy.deepcopy(case.anchors)
    for equipment in anchors["handlingEquipmentProfiles"]:
        if equipment["id"] == "eqp-cart-manual":
            equipment["transportMode"] = "conveyor"
    layout = copy.deepcopy(scenario.layout)
    for edge in layout["aisleGraph"]["edges"]:
        modes = list(edge.get("allowedModes", []))
        if "conveyor" not in modes:
            modes.append("conveyor")
        edge["allowedModes"] = modes

    tuned_case = _with_anchors(case, anchors)
    tuned_scenario = _with_layout(scenario, layout)

    payload = evaluate_realistic_logistics(
        tuned_case, tuned_scenario, load_factor=1.0, ceil_trips=False, empty_return_ratio=1.0
    )
    conveyor_rows = [row for row in payload["flows"] if row["equipmentId"] == "eqp-cart-manual"]
    assert conveyor_rows
    for row in conveyor_rows:
        assert row["reachable"] is True
        assert row["emptyTrips"] == pytest.approx(0.0, abs=1e-9)
        assert row["emptyReturnUnreachable"] is False

    forklift_rows = [row for row in payload["flows"] if row["equipmentId"] == "eqp-forklift-2t"]
    assert forklift_rows
    for row in forklift_rows:
        assert row["emptyTrips"] == pytest.approx(row["effectiveTrips"], abs=1e-6)

    overridden = evaluate_realistic_logistics(
        tuned_case,
        tuned_scenario,
        load_factor=1.0,
        ceil_trips=False,
        empty_return_ratio=1.0,
        empty_return_ratio_by_equipment={"eqp-cart-manual": 0.5},
    )
    for row in overridden["flows"]:
        if row["equipmentId"] == "eqp-cart-manual":
            assert row["emptyTrips"] == pytest.approx(row["effectiveTrips"] * 0.5, abs=1e-6)


def test_one_way_aisle_blocks_empty_return_and_gates_opex(
    case: CasePackage, scenario: ScenarioPackage
) -> None:
    """单向通道使空车回程不可达：计入 ``unreachableEmptyCount``、门控关闭、给出中文告警。"""
    layout = copy.deepcopy(scenario.layout)
    forward = next(f for f in evaluate_scenario(case, scenario).flows if f.flow_id == "flow-pr-01")
    keep_edge_id = forward.edge_path[0]
    from_node, to_node = forward.node_path[0], forward.node_path[1]

    for edge in layout["aisleGraph"]["edges"]:
        if edge["edgeId"] != keep_edge_id:
            continue
        if (edge["fromNodeId"], edge["toNodeId"]) != (from_node, to_node):
            edge["fromNodeId"], edge["toNodeId"] = to_node, from_node
        edge["oneWay"] = True
    layout["aisleGraph"]["edges"] = [
        edge for edge in layout["aisleGraph"]["edges"] if edge["edgeId"] == keep_edge_id
    ]

    payload = evaluate_realistic_logistics(
        case, _with_layout(scenario, layout), load_factor=1.0, ceil_trips=False, empty_return_ratio=1.0
    )
    row = _flow_row(payload, "flow-pr-01")
    assert row["reachable"] is True, "正向重车路径应仍然可达"
    assert row["emptyReturnUnreachable"] is True
    assert row["emptyReturnReason"]
    assert row["emptyTrips"] == pytest.approx(0.0, abs=1e-9)
    assert row["emptyDistanceM"] == pytest.approx(0.0, abs=1e-9)

    assert payload["realistic"]["unreachableEmptyCount"] >= 1
    assert payload["delta"]["opexComparable"] is False
    assert payload["delta"]["annualOpexDelta"] is None
    assert any("空车回程不可达" in warning for warning in payload["warnings"])


def test_one_way_aisle_forces_longer_empty_detour(
    case: CasePackage, scenario: ScenarioPackage
) -> None:
    """必经通道改单行后，空车回程绕行更远路程（不得静默按原路折返）。"""
    layout = copy.deepcopy(scenario.layout)
    forward = next(f for f in evaluate_scenario(case, scenario).flows if f.flow_id == "flow-pr-01")
    for index, edge_id in enumerate(forward.edge_path):
        from_node, to_node = forward.node_path[index], forward.node_path[index + 1]
        edge = next(e for e in layout["aisleGraph"]["edges"] if e["edgeId"] == edge_id)
        if (edge["fromNodeId"], edge["toNodeId"]) != (from_node, to_node):
            edge["fromNodeId"], edge["toNodeId"] = to_node, from_node
        edge["oneWay"] = True

    payload = evaluate_realistic_logistics(
        case, _with_layout(scenario, layout), load_factor=1.0, ceil_trips=False, empty_return_ratio=1.0
    )
    row = _flow_row(payload, "flow-pr-01")
    assert row["reachable"] is True
    assert row["emptyReturnUnreachable"] is False
    assert row["emptyDistanceM"] > row["loadedDistanceM"] / row["effectiveTrips"]


def test_empty_hours_exclude_pickup_dropoff_time(
    case: CasePackage, scenario: ScenarioPackage
) -> None:
    """空驶工时只计行驶时间（不含装卸固定时间），且距离 / 工时 / 需求台数随真实口径上升。"""
    equipment = next(
        e for e in case.anchors["handlingEquipmentProfiles"] if e["id"] == "eqp-forklift-2t"
    )
    speed = float(equipment["ratedSpeedMps"]) * float(equipment["effectivenessFactor"])
    fixed_sec = float(equipment["pickUpDropOffTimeSec"])
    assert fixed_sec > 0

    payload = evaluate_realistic_logistics(
        case, scenario, load_factor=0.75, ceil_trips=True, empty_return_ratio=1.0
    )
    row = _flow_row(payload, "flow-pr-01")
    # 阶段 5A–6A 审计 P1-04：emptyDistanceM 已是周期累计口径，工时按单趟回程距离 emptyLegDistanceM 折算
    expected_empty_hours = row["emptyTrips"] * (row["emptyLegDistanceM"] / speed) / 3600.0
    assert row["emptyHours"] == pytest.approx(expected_empty_hours, abs=1e-6)
    with_fixed_hours = (
        row["emptyTrips"] * (fixed_sec + row["emptyLegDistanceM"] / speed) / 3600.0
    )
    assert row["emptyHours"] < with_fixed_hours

    assert payload["realistic"]["tvdTotalM"] > payload["baseline"]["tvdTotalM"]
    assert payload["realistic"]["totalHours"] > sum(
        payload["baseline"]["handlingHoursByEquipment"].values()
    )
    assert payload["delta"]["requiredFleetDeltaTotal"] >= 0
    assert payload["realistic"]["emptyHours"] > 0


def test_edge_loads_expose_empty_trips(case: CasePackage, scenario: ScenarioPackage) -> None:
    """通道段汇总含空驶车次，且总车次 = 重车 + 空驶。"""
    payload = evaluate_realistic_logistics(
        case, scenario, load_factor=1.0, ceil_trips=False, empty_return_ratio=0.5
    )
    assert payload["edgeLoads"]
    for row in payload["edgeLoads"]:
        assert row["totalTrips"] == pytest.approx(row["loadedTrips"] + row["emptyTrips"], abs=1e-6)
        assert row["deltaTrips"] == pytest.approx(row["totalTrips"] - row["baseTrips"], abs=1e-6)
    assert any(row["emptyTrips"] > 0 for row in payload["edgeLoads"])


def test_payload_is_json_serializable(case: CasePackage, scenario: ScenarioPackage) -> None:
    """返回结构可直接 JSON 序列化（接口层零加工透传）。"""
    payload = evaluate_realistic_logistics(
        case, scenario, load_factor=0.8, ceil_trips=True, empty_return_ratio=0.3
    )
    restored = json.loads(json.dumps(payload, ensure_ascii=False))
    assert restored["caseId"] == CASE_ID
    assert restored["scenarioId"] == SCENARIO_ID
    assert set(restored) >= {
        "isHypothetical",
        "assumptions",
        "baseline",
        "realistic",
        "delta",
        "flows",
        "equipmentSummary",
        "edgeLoads",
        "warnings",
    }


@pytest.mark.parametrize(
    ("kwargs", "keyword"),
    [
        ({"load_factor": 0.0}, "装载率"),
        ({"load_factor": 1.5}, "装载率"),
        ({"load_factor": -0.2}, "装载率"),
        ({"load_factor": "0.8"}, "装载率"),
        ({"load_factor": True}, "装载率"),
        ({"load_factor_by_equipment": {"eqp-unknown": 0.8}}, "未在本案例的搬运设备中登记"),
        ({"load_factor_by_equipment": {"eqp-forklift-2t": 1.2}}, "装载率"),
        ({"ceil_trips": "yes"}, "布尔值"),
        ({"apply_load_factor_to_from_to": 1}, "布尔值"),
        ({"empty_return_ratio": -0.1}, "空车回程比例"),
        ({"empty_return_ratio": 1.1}, "空车回程比例"),
        ({"empty_return_ratio": 1.5}, "空车回程比例"),
        ({"empty_return_ratio_by_equipment": {"eqp-unknown": 0.5}}, "未在本案例的搬运设备中登记"),
        ({"empty_speed_multiplier": 0.4}, "空驶速度折算系数"),
        ({"empty_speed_multiplier": 0.2}, "空驶速度折算系数"),
        ({"empty_speed_multiplier": 2.5}, "空驶速度折算系数"),
        ({"subjective_mode": "unknown_mode"}, "主观评分模式"),
    ],
)
def test_invalid_parameters_raise_value_error(
    case: CasePackage, scenario: ScenarioPackage, kwargs: dict[str, Any], keyword: str
) -> None:
    """越界或类型非法的参数一律抛 ValueError，且原因含中文业务说明。"""
    with pytest.raises(ValueError) as excinfo:
        evaluate_realistic_logistics(case, scenario, **kwargs)
    assert keyword in str(excinfo.value)


# ---------------------------------------------------------------------------
# 阶段 5A–6A 审计 P1-04：重车与空驶累计距离口径统一
# ---------------------------------------------------------------------------


def test_p104_loaded_and_empty_distance_are_period_cumulative(
    case: CasePackage, scenario: ScenarioPackage
) -> None:
    """Q=1050、U=100、η=0.75、γ=1.0：重车与空驶均为周期累计（各 168.0 m，单趟 12.0 m）。"""
    tuned = _load_factor_case(case)
    payload = evaluate_realistic_logistics(
        tuned, scenario, load_factor=0.75, ceil_trips=True, empty_return_ratio=1.0
    )
    row = _flow_row(payload, LOAD_FACTOR_FLOW_ID)
    assert row["effectiveTrips"] == pytest.approx(14.0, abs=1e-9)
    assert row["loadedLegDistanceM"] == pytest.approx(12.0, abs=1e-6)
    assert row["emptyLegDistanceM"] == pytest.approx(12.0, abs=1e-6)
    assert row["loadedDistanceM"] == pytest.approx(168.0, abs=1e-6)
    assert row["emptyDistanceM"] == pytest.approx(168.0, abs=1e-6)
    assert row["emptyDistanceM"] == pytest.approx(
        row["emptyTrips"] * row["emptyLegDistanceM"], abs=1e-6
    )


def test_p104_empty_distance_sum_matches_tvd_empty(
    case: CasePackage, scenario: ScenarioPackage
) -> None:
    """全部流线 emptyDistanceM 求和 == realistic.tvdEmptyM（误差 < 1e-4）；不可达行累计为 0。"""
    payload = evaluate_realistic_logistics(
        case, scenario, load_factor=0.75, ceil_trips=True, empty_return_ratio=1.0
    )
    total = sum(float(row["emptyDistanceM"]) for row in payload["flows"])
    assert total == pytest.approx(payload["realistic"]["tvdEmptyM"], abs=1e-4)

    for row in payload["flows"]:
        if row["reachable"]:
            assert row["loadedLegDistanceM"] is not None
        else:
            assert row["loadedDistanceM"] == 0.0
            assert row["emptyDistanceM"] == 0.0
            assert row["loadedLegDistanceM"] is None
            assert row["emptyLegDistanceM"] is None
