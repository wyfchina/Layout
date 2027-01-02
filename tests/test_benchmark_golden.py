"""黄金基准 bm_mfg_wh_01 的 6 条必过验收断言（对照 docs/benchmark-mfg-wh-01-spec.md 表 1~表 6）。"""

from __future__ import annotations

import copy
import dataclasses
import json
import shutil
from pathlib import Path

import pytest
from conftest import LEGACY_FLOW_SCOPE, with_flow_scope  # 阶段 7A-1 历史轨显式口径

from engine import contracts
from engine.contracts import validate_anchors, validate_receipt
from engine.parsers.case_loader import load_case
from engine.solvers import evaluator
from engine.solvers import metrics as mx

# ---------------------------------------------------------------------------
# 断言 1：契约封口与隔离门禁
# ---------------------------------------------------------------------------


def test_golden_1_contract_closure(benchmark_case, benchmark_results):
    anchors = benchmark_case.anchors
    for bad_key in ("canvasColor", "blenderAsset", "conceptualCapex"):
        mutated = copy.deepcopy(anchors)
        mutated["materialDefinitions"][0][bad_key] = "x"
        assert validate_anchors(mutated), f"{bad_key} 未被拦截"

    # 视图 targetRef 必须命中已登记锚点
    layout = copy.deepcopy(benchmark_case.scenario("s01_baseline").layout)
    layout["placements"][0]["targetRef"]["id"] = "role-unknown"
    issues = contracts.validate_view(layout, "layout_2d", anchors)
    assert any(i.code == "DANGLING_TARGET_REF" for i in issues)

    # 引擎真实回执全部通过 calculation_receipt Schema
    for res in benchmark_results.values():
        assert validate_receipt(res.receipt) == []


# ---------------------------------------------------------------------------
# 断言 2：同键流线合并累加
# ---------------------------------------------------------------------------


def test_golden_2_same_key_flows_are_summed_not_duplicated(benchmark_results):
    for sid in ("s01_baseline", "s02_improved", "s03_fault_injection"):
        res = benchmark_results[sid]
        group = next(a for a in res.aggregates if "flow-pr-02a" in a.flow_ids)
        assert set(group.flow_ids) == {"flow-pr-02a", "flow-pr-02b"}
        # F = 20 + 10 = 30（而非 20×10=200 的错误连乘）
        assert group.intensity == pytest.approx(30.0)

        flows = {f.flow_id: f for f in res.flows}
        assert flows["flow-pr-02a"].intensity == pytest.approx(20.0)
        assert flows["flow-pr-02b"].intensity == pytest.approx(10.0)
        # 合并边权只出现一次
        keys = [a.key for a in res.aggregates if a.flow_type == "process_routing"]
        assert len(keys) == len(set(keys))

    for sid in ("s01_baseline", "s02_improved"):
        flows = {f.flow_id: f for f in benchmark_results[sid].flows}
        assert flows["flow-pr-02a"].actual_distance_m == pytest.approx(5.0)
        assert flows["flow-pr-02b"].actual_distance_m == pytest.approx(5.0)
        # 合并后 TVD 贡献 = 30 × 5 = 150 m/日
        assert flows["flow-pr-02a"].actual_contribution + flows["flow-pr-02b"].actual_contribution == pytest.approx(150.0)


# ---------------------------------------------------------------------------
# 断言 3：限宽绕行（叉车不得穿 1.8 m 窄门）
# ---------------------------------------------------------------------------


def test_golden_3_forklift_never_uses_narrow_door(benchmark_results):
    s01 = {f.flow_id: f for f in benchmark_results["s01_baseline"].flows}
    for fid in ("flow-pr-03", "flow-pr-07", "flow-pr-09"):
        assert "e-door" not in s01[fid].edge_path
        assert "n-door-l" not in s01[fid].node_path and "n-door-r" not in s01[fid].node_path
    assert s01["flow-pr-03"].node_path == ["n-w-m", "n-m-n1", "n-m-n2", "n-e-m"]
    assert s01["flow-pr-03"].actual_distance_m == pytest.approx(46.0)
    assert s01["flow-pr-07"].node_path == ["n-w-s", "n-w-m", "n-m-n1", "n-m-n2", "n-e-m", "n-qa-acc", "n-e-e"]
    assert s01["flow-pr-07"].actual_distance_m == pytest.approx(62.0)
    assert s01["flow-pr-09"].node_path == ["n-e-m", "n-m-n2", "n-m-n1", "n-w-m", "n-w-s"]
    assert s01["flow-pr-09"].actual_distance_m == pytest.approx(54.0)

    # 允许走窄门的手推车流线
    for fid in ("flow-pr-06", "flow-pr-08"):
        assert "e-door" in s01[fid].edge_path
    assert s01["flow-pr-06"].actual_distance_m == pytest.approx(35.0)
    assert s01["flow-pr-08"].actual_distance_m == pytest.approx(21.0)

    # 改进方案同样受限宽约束：叉车流线不经 n-wash-acc 直穿，改走北侧主通道
    s02 = {f.flow_id: f for f in benchmark_results["s02_improved"].flows}
    assert s02["flow-pr-03"].node_path == ["n-w-m", "n-m-n1", "n-m-n2", "n-e-m", "n-wash-acc"]
    assert s02["flow-pr-03"].actual_distance_m == pytest.approx(50.0)
    assert s02["flow-pr-07"].actual_distance_m == pytest.approx(12.0)
    assert s02["flow-pr-09"].actual_distance_m == pytest.approx(12.0)
    assert "e-door" in s02["flow-pr-08"].edge_path


# ---------------------------------------------------------------------------
# 断言 4：数值精度（表 4）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "sid,expected",
    [
        (
            "s01_baseline",
            {
                "tvdEuclidPr": 3574.1831,
                "tvdActualPr": 5840.0,
                "aisleEffectivenessPrPct": 61.20,
                "tvdEuclidFt": 180.5610,
                "tvdActualFt": 250.0,
                "aisleEffectivenessFtPct": 72.22,
                "tvdEuclidSu": 70.2922,
                "tvdActualSu": 99.0,
                "annualOpex": 103204.86,
            },
        ),
        (
            "s02_improved",
            {
                "tvdEuclidPr": 1776.1250,
                "tvdActualPr": 3160.0,
                "aisleEffectivenessPrPct": 56.21,
                "tvdEuclidFt": 336.1248,
                "tvdActualFt": 780.0,
                "aisleEffectivenessFtPct": 43.09,
                "tvdEuclidSu": 100.6231,
                "tvdActualSu": 135.0,
                "annualOpex": 95114.58,
            },
        ),
    ],
)
def test_golden_4_numeric_precision(benchmark_results, sid, expected):
    metrics = benchmark_results[sid].receipt["metrics"]
    for key, value in expected.items():
        tol = 1e-4 if key.startswith("tvd") else 1e-2
        assert metrics[key] == pytest.approx(value, abs=tol), f"{sid}.{key}: {metrics[key]} vs {value}"


def test_golden_4_handling_hours_fleet_and_opex(benchmark_results):
    s01 = benchmark_results["s01_baseline"].receipt["metrics"]
    assert s01["handlingHoursByEquipment"]["eqp-forklift-2t"] == pytest.approx(3.309028, abs=1e-4)
    assert s01["handlingHoursByEquipment"]["eqp-cart-manual"] == pytest.approx(1.365278, abs=1e-4)
    assert s01["requiredFleetByEquipment"] == {"eqp-forklift-2t": 1, "eqp-cart-manual": 1}
    assert s01["annualOpex"] == pytest.approx(103204.86, abs=1e-2)

    s02 = benchmark_results["s02_improved"].receipt["metrics"]
    assert s02["handlingHoursByEquipment"]["eqp-forklift-2t"] == pytest.approx(3.135417, abs=1e-4)
    assert s02["handlingHoursByEquipment"]["eqp-cart-manual"] == pytest.approx(1.115278, abs=1e-4)
    assert s02["requiredFleetByEquipment"] == {"eqp-forklift-2t": 1, "eqp-cart-manual": 1}
    assert s02["annualOpex"] == pytest.approx(95114.58, abs=1e-2)


def test_golden_4_compare_rank_saving_and_payback(benchmark_case, benchmark_results):
    """排名资格与回收期口径（收尾补丁 1）。

    - s01 存在 1 条硬约束阻断 → 不参与排名，``compareRankPrPct`` 为 None；
    - s02 无违约且无断路 → 是唯一合格情景，排名基准取它自身，得分 100%；
    - s03 存在不可达断路流线 → 工时与运行成本口径不完整，回收期与年度节约一律置空。

    说明：规格表 4 中 s01 的 CompareRank 54.11% 来自「全体情景取最小值」旧口径，
    本轮按复核要求改为「仅合格情景取最小值」，因此 s01 不再输出排名得分。
    """
    comparison = evaluator.compare(list(benchmark_results.values()), benchmark_case)
    rows = {r["scenarioId"]: r for r in comparison["scenarios"]}

    s01 = rows["s01_baseline"]
    assert s01["isEligibleForRanking"] is False
    assert s01["compareRankPrPct"] is None
    assert s01["paybackYears"] is None

    s02 = rows["s02_improved"]
    assert s02["isEligibleForRanking"] is True
    assert s02["compareRankPrPct"] == pytest.approx(100.0, abs=1e-9)
    delta = s02["deltaVsBaseline"]
    assert delta["annualOpexSaving"] == pytest.approx(8090.28, abs=0.01)
    assert s02["paybackYears"] == pytest.approx(14.83, abs=0.01)

    s03 = rows["s03_fault_injection"]
    assert s03["isEligibleForRanking"] is False
    assert s03["compareRankPrPct"] is None
    assert s03["paybackYears"] is None
    assert s03["deltaVsBaseline"]["annualOpexSaving"] is None
    assert s03["deltaVsBaseline"]["annualOpexDeltaPct"] is None


def test_compare_all_ineligible_scenarios_yield_no_rank(benchmark_case, benchmark_results):
    """全部情景都不合格时排名基准不存在，所有 ``compareRankPrPct`` 必须为 None。"""
    injected = []
    for res in benchmark_results.values():
        fake = evaluator.ViolationDetail(
            violation_type="MIN_DISTANCE_VIOLATION",
            severity="hard_gate",
            measured_value_m=1.0,
            required_value_m=2.0,
            message="单测注入的硬约束违约",
            affected_roles=[],
            rule_id=None,
        )
        injected.append(dataclasses.replace(res, violations=[*res.violations, fake]))

    comparison = evaluator.compare(injected, benchmark_case)
    assert comparison["scenarios"]
    for row in comparison["scenarios"]:
        assert row["isEligibleForRanking"] is False
        assert row["compareRankPrPct"] is None


def test_edge_loads_door_edge_carries_only_manual_cart(benchmark_case, benchmark_results):
    """通道段负荷：s01 的 1.8 m 窄门边只承载手推车车次，叉车车次为 0。"""
    res = benchmark_results["s01_baseline"]
    layout = benchmark_case.scenario("s01_baseline").layout
    assert [e.edge_id for e in res.edge_loads] == [e["edgeId"] for e in layout["aisleGraph"]["edges"]]

    loads = {e.edge_id: e for e in res.edge_loads}
    door = loads["e-door"]
    assert door.width_m == pytest.approx(1.8)
    assert door.total_trips > 0
    assert set(door.trips_by_mode) == {"manual_cart"}
    assert "forklift" not in door.trips_by_mode
    assert door.flow_ids

    # 与断言 3 一致：可达叉车流线不经过窄门
    forklift_flows = [f for f in res.flows if f.transport_mode == "forklift" and f.reachable]
    assert forklift_flows
    assert all("e-door" not in f.edge_path for f in forklift_flows)

    # 总车次 = 分方式车次之和
    for e in res.edge_loads:
        assert e.total_trips == pytest.approx(sum(e.trips_by_mode.values()))

    # 不可达流线不归属任何通道边
    s03 = benchmark_results["s03_fault_injection"]
    unreachable = {u["flowRef"]["id"] for u in s03.receipt["unreachableFlows"]}
    assert unreachable
    for e in s03.edge_loads:
        assert not (set(e.flow_ids) & unreachable)


def test_heatmap_summary_intensity_and_baseline_delta(benchmark_case, benchmark_results):
    """工位搬运强度：出站 + 入站 = 合计；对比行带相对基线差值（基线自身为 0）。"""
    res = benchmark_results["s01_baseline"]
    roles = [r["id"] for r in benchmark_case.anchors["manufacturingRoles"]]
    assert [s.role_id for s in res.heatmap_summary] == roles
    for s in res.heatmap_summary:
        assert s.total_intensity == pytest.approx(s.outbound_intensity + s.inbound_intensity)
        assert s.total_intensity == pytest.approx(sum(s.by_category.values()))
    assert any(s.total_intensity > 0 for s in res.heatmap_summary)

    comparison = evaluator.compare(list(benchmark_results.values()), benchmark_case)
    rows = {r["scenarioId"]: r for r in comparison["scenarios"]}
    base = {item["roleId"]: item["totalIntensity"] for item in rows["s01_baseline"]["heatmapSummary"]}
    for row in rows.values():
        assert [item["roleId"] for item in row["heatmapSummary"]] == roles
        for item in row["heatmapSummary"]:
            assert "deltaTotalIntensity" in item
    for item in rows["s01_baseline"]["heatmapSummary"]:
        assert item["deltaTotalIntensity"] == pytest.approx(0.0)
    for item in rows["s02_improved"]["heatmapSummary"]:
        expected = item["totalIntensity"] - base[item["roleId"]]
        assert item["deltaTotalIntensity"] == pytest.approx(expected, abs=1e-6)


def test_golden_legacy_subjective_mode(benchmark_case):
    """历史对标口径（不归一化）：SU 强度 36，TVD_actual = 36×11 = 396。"""
    res = evaluator.evaluate_scenario(
        benchmark_case,
        benchmark_case.scenario("s01_baseline"),
        subjective_mode="legacy_unnormalized",
        computed_at="2026-12-25T06:30:00+08:00",
    )
    su = next(f for f in res.flows if f.flow_type == "subjective_opinion")
    assert su.intensity == pytest.approx(36.0)
    assert res.receipt["metrics"]["tvdActualSu"] == pytest.approx(396.0)
    # 历史对标口径下欧氏参考总距 = 36 × 7.8102 = 281.1690（与归一化口径 70.2922 不同）
    assert res.receipt["metrics"]["tvdEuclidSu"] == pytest.approx(36.0 * 7.810249676, abs=1e-3)


# ---------------------------------------------------------------------------
# 断言 5：负例门控与零穿墙回退（表 5）
# ---------------------------------------------------------------------------


def test_golden_5_fault_injection_four_findings(benchmark_results):
    res = benchmark_results["s03_fault_injection"]
    receipt = res.receipt

    # 1) 重叠：dock-in (4,6) 与 wh-raw (8,6) 重叠 4.0 m²，hard_gate
    overlap = [v for v in receipt["violations"] if v["violationType"] == "STATION_OVERLAP"]
    assert len(overlap) == 1
    assert overlap[0]["severity"] == "hard_gate"
    assert overlap[0]["measuredValueM"] == pytest.approx(4.0)
    assert {r["id"] for r in overlap[0]["affectedRoles"]} == {"role-dock-in", "role-wh-raw"}
    assert set(overlap[0]["businessExplanation"]) == {"trigger", "systemAction", "shopfloorHandling"}

    # 2) 断路：flow-pr-07 UNREACHABLE
    assert len(receipt["unreachableFlows"]) == 1
    broken = receipt["unreachableFlows"][0]
    assert broken["flowRef"]["id"] == "flow-pr-07"
    assert broken["reasonCode"] == "NO_AISLE_ACCESS"
    assert "flow-pr-07" not in [f.flow_id for f in res.flows if f.reachable]

    # 3) 硬约束净距：wash-01 距 qa-01 实测 2.0 m < 4.0 m（hard_gate）
    hard = [v for v in receipt["violations"] if v["violationType"] == "MIN_DISTANCE_VIOLATION" and v["severity"] == "hard_gate"]
    assert len(hard) == 1
    assert hard[0]["ruleRef"]["id"] == "rule-sep-wash-qa"
    assert hard[0]["measuredValueM"] == pytest.approx(2.0)
    assert hard[0]["requiredValueM"] == pytest.approx(4.0)

    # 4) 预警净距：cnc-02 距 qa-01 实测 5.0990 m < 6.0 m（warning）
    warn = [v for v in receipt["violations"] if v["violationType"] == "MIN_DISTANCE_VIOLATION" and v["severity"] == "warning"]
    assert len(warn) == 1
    assert warn[0]["ruleRef"]["id"] == "rule-sep-cnc-qa"
    assert warn[0]["measuredValueM"] == pytest.approx(5.0990, abs=1e-4)
    assert warn[0]["requiredValueM"] == pytest.approx(6.0)

    # 结构说明：负例共检出 4 项门控发现 = 3 条违约（重叠 + 2 条净距）+ 1 条不可达断路
    assert len(receipt["violations"]) == 3
    assert len(receipt["unreachableFlows"]) == 1


def test_golden_5_unreachable_flow_excluded_from_actual_metrics(benchmark_results):
    res = benchmark_results["s03_fault_injection"]
    metrics = res.receipt["metrics"]
    broken = next(f for f in res.flows if f.flow_id == "flow-pr-07")
    assert not broken.reachable
    assert broken.actual_distance_m is None
    assert broken.euclid_distance_m == pytest.approx(32.0)
    assert broken.euclid_contribution == pytest.approx(640.0)
    # 可达集合对齐：不计入 TVD_actual，也不计入 TVD_euclid
    assert metrics["tvdActualPr"] == pytest.approx(4908.3282, abs=1e-3)
    assert metrics["tvdEuclidPr"] == pytest.approx(2934.8015, abs=1e-3)
    assert metrics["aisleEffectivenessPrPct"] == pytest.approx(59.79, abs=0.01)
    # 若错误地把不可达流线的欧氏距计入，会得到 3574.8015
    assert metrics["tvdEuclidPr"] + broken.euclid_contribution == pytest.approx(3574.8015, abs=1e-3)


def test_golden_5_no_silent_wall_fallback_on_any_scenario(benchmark_results):
    """所有可达流线的路径必须由可行边组成，且边序列连续、总长与距离闭合。"""
    for res in benchmark_results.values():
        for f in res.flows:
            if not f.reachable:
                assert f.actual_distance_m is None
                continue
            assert f.node_path, f"{f.flow_id} 缺少节点序列"
            assert len(f.edge_path) == max(len(f.node_path) - 1, 0)
            access_total = (f.access_start_m or 0.0) + (f.access_end_m or 0.0)
            assert f.actual_distance_m >= access_total - 1e-9


# ---------------------------------------------------------------------------
# 断言 6：分视图哈希隔离（表 6）
# ---------------------------------------------------------------------------


def test_golden_6_view_hash_isolation(tmp_path: Path, benchmark_dir: Path, benchmark_results):
    copied = tmp_path / "case_copy"
    shutil.copytree(benchmark_dir, copied)
    scenario_dir = copied / "scenarios" / "s01_baseline"

    old_hashes = contracts.compute_input_hashes(copied, scenario_dir)
    assert old_hashes["anchorSha256"] == "6cdf741a854c6793a6651298a696922891752f4ee9eddc90d50030c27b603452"
    assert old_hashes["layout2dViewSha256"] == "ec0651712dc4a84f11cf3b0cd7b1c3c8772528a8c85f78dd7014a2dc3f8034bb"
    assert old_hashes["heatmapViewSha256"] == "9895fc5249d7637189dd46be063b1c5e21b949390bfe7082429501f287675779"
    assert old_hashes["blender3dViewSha256"] == "3299330b081bf2493fea9f3f045989cb871427e31019398e224e3bab02058b56"
    assert old_hashes["solverViewSha256"] is None

    # 修改热力图配色与 Blender 相机参数
    heatmap_path = scenario_dir / "views" / "heatmap_viz.json"
    heatmap = json.loads(heatmap_path.read_text(encoding="utf-8"))
    heatmap["colorPalettes"][0]["bins"][0]["fillColorHex"] = "#FFFFFF"
    heatmap_path.write_text(json.dumps(heatmap, ensure_ascii=False, indent=2), encoding="utf-8")

    blender_path = scenario_dir / "views" / "blender_3d.json"
    blender = json.loads(blender_path.read_text(encoding="utf-8"))
    blender["cameraPresets"][0]["focalLengthMm"] = 50.0
    blender_path.write_text(json.dumps(blender, ensure_ascii=False, indent=2), encoding="utf-8")

    new_hashes = contracts.compute_input_hashes(copied, scenario_dir)
    # 主锚点与 2D 布局哈希不变
    assert new_hashes["anchorSha256"] == old_hashes["anchorSha256"]
    assert new_hashes["layout2dViewSha256"] == old_hashes["layout2dViewSha256"]
    # 仅对应视图哈希失效
    assert new_hashes["heatmapViewSha256"] != old_hashes["heatmapViewSha256"]
    assert new_hashes["blender3dViewSha256"] != old_hashes["blender3dViewSha256"]
    # 有效性范围：寻路与 TVD、成本与台数不失效；热力图渲染与 3D 导出失效
    assert not contracts.scope_changed(old_hashes, new_hashes, "routingAndTvd")
    assert not contracts.scope_changed(old_hashes, new_hashes, "costAndFleet")
    assert contracts.scope_changed(old_hashes, new_hashes, "heatmapRender")
    assert contracts.scope_changed(old_hashes, new_hashes, "blenderExport")

    # 修改热力图/Blender 视图后重新计算，回执中的距离与工时类指标完全一致
    # 阶段 7A-1 迁移登记：与 benchmark_results 同口径（历史轨显式 legacy_all_sum），
    # 否则默认 ambiguous_pr_ft 下不输出合并工时 / 台数 / 年成本
    case_mod = with_flow_scope(load_case(copied), LEGACY_FLOW_SCOPE)
    res_mod = evaluator.evaluate_scenario(
        case_mod, case_mod.scenario("s01_baseline"), computed_at="2026-12-25T06:30:00+08:00"
    )
    old_metrics = benchmark_results["s01_baseline"].receipt["metrics"]
    for key, value in old_metrics.items():
        assert res_mod.receipt["metrics"][key] == value, f"指标 {key} 不应受热力图/Blender 视图修改影响"
    # 但热力图与 Blender 哈希已反映为失效
    assert res_mod.receipt["inputHashes"]["heatmapViewSha256"] == new_hashes["heatmapViewSha256"]

    # 反证：修改 2D 布局使寻路范围失效
    layout_path = scenario_dir / "views" / "layout_2d.json"
    layout = json.loads(layout_path.read_text(encoding="utf-8"))
    layout["placements"][0]["posX"] += 0.5
    layout_path.write_text(json.dumps(layout, ensure_ascii=False, indent=2), encoding="utf-8")
    layout_hashes = contracts.compute_input_hashes(copied, scenario_dir)
    assert contracts.scope_changed(new_hashes, layout_hashes, "routingAndTvd")
    assert contracts.scope_changed(new_hashes, layout_hashes, "costAndFleet")


def test_golden_2_and_4_two_phase_aggregation_is_pure(benchmark_case):
    """两阶段纯函数：同键聚合只由锚点 + case 元信息决定，可独立调用。"""
    flows, aggregates, warnings = mx.compute_flow_states(benchmark_case.anchors, benchmark_case.case_meta)
    assert warnings == []
    assert all(a.intensity > 0 for a in aggregates)
    pr = [f for f in flows if f.flow_type == "process_routing"]
    assert sum(f.intensity * 5.0 for f in pr if f.flow_id in ("flow-pr-02a", "flow-pr-02b")) == pytest.approx(150.0)
