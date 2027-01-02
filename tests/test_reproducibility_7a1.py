"""阶段 7A-1 专项（二）：引擎 / 存储 / 外围联动的口径一致性与可复现性验收测试。

覆盖范围：
- AC-02（引擎侧）：「成本确为 0」与「暂无物理搬运需求」两种状态必须可区分；
- AC-08：同一混合算例四种口径（仅 PR / 仅 FT / 确认合并 / 未选源）逐项核对，且
  主观关系（SU）对物理统计贡献恒为零；
- AC-09：配置变更可复现（摘要 / 快照 / 编号 / 存储）、旧回执保留、治理与 Simio 失效、
  旧库重复升级幂等、历史未核验记录不得放行；
- AC-10：日周等效（数值链 + 基准案例端到端等价）；
- AC-13：空间规则「省略 → 启用 → 停用 → 重新启用」的引擎前置一致性。

约束：全部使用内存对象、基准案例的内存副本与临时 SQLite 库；**不连接真实
``output/layout.db``**、不向仓库写盘、不修改任何冻结资产（``case.yaml`` 与 9 份冻结 JSON）。
"""

from __future__ import annotations

import copy
import json
import sqlite3
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from engine.adapters.simio_bridge import build_simio_package
from engine.ai_governance import (
    BOUND_HASH_KEYS,
    VERIFICATION_STALE,
    VERIFICATION_UNVERIFIED_HISTORY,
    VERIFICATION_VERIFIED,
    can_acknowledge,
    present,
    verification_state,
)
from engine.contracts import compute_input_hashes
from engine.parsers.actual_logistics import (
    compare_actual_with_plan,
    export_actual_logistics_template_bytes,
)
from engine.parsers.case_loader import CasePackage, load_case
from engine.solvers import evaluator
from engine.solvers import metric_policy as mp
from engine.solvers import metrics as mx
from engine.solvers import routing as rt
from engine.solvers.feasibility import STATUS_INFEASIBLE, SpatialContext, compute_feasibility_map
from engine.solvers.realistic_logistics import evaluate_realistic_logistics
from engine.solvers.slot_generator import generate_candidate_slots
from engine.storage.sqlite_store import LayoutStore

ROOT = Path(__file__).resolve().parents[1]
CASE_DIR = ROOT / "cases" / "benchmarks" / "bm_mfg_wh_01"
FIXED_COMPUTED_AT = "2026-12-25T06:30:00+08:00"
S01 = "s01_baseline"
S02 = "s02_improved"
MOVABLE: tuple[str, ...] = ("role-cnc-02", "role-wash-01", "role-asm-01")
RULE_UNDER_TEST = "rule-sep-wash-qa"

#: 指令 §5.2 数值锚点（基准副本复核）
PR_ONLY_TVD_M = 3160.0
FT_ONLY_TVD_M = 780.0
MERGED_TVD_M = 3940.0
SU_TVD = 135.0
PR_ONLY_OPEX = 85479.16666666667
FT_ONLY_OPEX = 9635.416666666666
MERGED_OPEX = 95114.58333333333
MERGED_OPEX_AT_200_PERIODS = 76091.66666666667


# ---------------------------------------------------------------------------
# 夹具与内存变体
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def raw_case() -> CasePackage:
    """基准案例原样加载：``prFtOverlapStatus`` 缺省 → ``unknown``（PR/FT 未定）。"""
    return load_case(CASE_DIR)


def _with_meta(case: CasePackage, **overrides: Any) -> CasePackage:
    return replace(case, case_meta={**case.case_meta, **overrides})


def _scoped(case: CasePackage, scope: str) -> CasePackage:
    return _with_meta(case, defaultPhysicalFlowScope=scope)


def _merged(case: CasePackage) -> CasePackage:
    return _with_meta(case, prFtOverlapStatus="disjoint_confirmed")


def _evaluate(case: CasePackage, scenario_id: str = S02):
    return evaluator.evaluate_scenario(
        case, case.scenario(scenario_id), computed_at=FIXED_COMPUTED_AT
    )


@pytest.fixture(scope="module")
def scope_results(raw_case: CasePackage) -> dict[str, Any]:
    return {
        "pr_only": _evaluate(_scoped(raw_case, "pr_only")),
        "ft_only": _evaluate(_scoped(raw_case, "ft_only")),
        "merged": _evaluate(_merged(raw_case)),
        "unselected": _evaluate(raw_case),
    }


def _su_flow_ids(result: Any) -> set[str]:
    return {flow.flow_id for flow in result.flows if flow.flow_type == "subjective_opinion"}


# ---------------------------------------------------------------------------
# AC-08 四种口径逐项核对
# ---------------------------------------------------------------------------


def test_ac08_distance_hours_fleet_and_opex_per_scope(scope_results: dict[str, Any]) -> None:
    pr = scope_results["pr_only"].receipt
    ft = scope_results["ft_only"].receipt
    merged = scope_results["merged"].receipt

    # 搬运距离
    assert pr["metrics"]["tvdActualPr"] == PR_ONLY_TVD_M
    assert ft["metrics"]["tvdActualFt"] == FT_ONLY_TVD_M
    assert merged["metrics"]["tvdActualPr"] + merged["metrics"]["tvdActualFt"] == MERGED_TVD_M

    # 主观关系评分单独成列，且不进入任何物理距离
    for receipt in (pr, ft, merged):
        assert receipt["metrics"]["tvdActualSu"] == SU_TVD

    # 工时 / 台数 / 年运行成本
    assert pr["metrics"]["annualOpex"] == pytest.approx(PR_ONLY_OPEX)
    assert ft["metrics"]["annualOpex"] == pytest.approx(FT_ONLY_OPEX)
    assert merged["metrics"]["annualOpex"] == pytest.approx(MERGED_OPEX)
    assert pr["metrics"]["annualOpex"] + ft["metrics"]["annualOpex"] == pytest.approx(
        merged["metrics"]["annualOpex"]
    )
    for receipt in (pr, ft, merged):
        assert set(receipt["metrics"]["requiredFleetByEquipment"]) == {
            "eqp-forklift-2t",
            "eqp-cart-manual",
        }
        assert all(count == 1 for count in receipt["metrics"]["requiredFleetByEquipment"].values())

    # 口径与状态
    assert pr["metricSummary"]["resolvedScope"] == mp.SCOPE_PR_ONLY
    assert ft["metricSummary"]["resolvedScope"] == mp.SCOPE_FT_ONLY
    assert merged["metricSummary"]["resolvedScope"] == mp.SCOPE_PHYSICAL_PR_FT
    assert merged["metricSummary"]["metricAvailability"]["tvdActualPhysical"]["available"] is True
    assert pr["metricSummary"]["metricAvailability"]["tvdActualPhysical"]["available"] is False
    assert all(receipt["policyVersion"] == mp.POLICY_VERSION for receipt in (pr, ft, merged))


def test_ac08_unselected_source_keeps_columns_but_blocks_economics(scope_results: dict[str, Any]) -> None:
    receipt = scope_results["unselected"].receipt
    summary = receipt["metricSummary"]

    assert summary["physicalAggregateStatus"] == "ambiguous_pr_ft"
    assert summary["requiresUserChoice"] is True
    assert summary["resolvedScope"] is None
    # 分列仍可读（不得整体拦截历史案例）
    assert receipt["metrics"]["tvdActualPr"] == PR_ONLY_TVD_M
    assert receipt["metrics"]["tvdActualFt"] == FT_ONLY_TVD_M
    assert receipt["metrics"]["tvdActualSu"] == SU_TVD
    # 经济结论不可用：原始回执中的占位值不得被当作结论
    availability = summary["metricAvailability"]
    assert availability["tvdActualPhysical"]["available"] is False
    assert availability["handlingHoursByEquipment"]["available"] is False
    assert availability["requiredFleetByEquipment"]["available"] is False
    assert availability["annualOpex"]["available"] is False
    assert receipt["metrics"]["annualOpex"] == 0.0
    assert receipt["metrics"]["handlingHoursByEquipment"] == {}


def test_ac08_subjective_never_contributes_to_physical_statistics(
    raw_case: CasePackage, scope_results: dict[str, Any]
) -> None:
    scenario = raw_case.scenario(S02)
    graph = rt.RoadGraph(scenario.layout)

    for scope in ("pr_only", "ft_only", "merged"):
        result = scope_results[scope]
        summary = result.receipt["metricSummary"]
        su_ids = _su_flow_ids(result)
        assert su_ids, "基准案例含主观关系流线"

        # 经济分项只按物理来源统计
        assert set(summary["perSource"]) <= {"PR", "FT"}

        # 通道负荷不含主观流线
        for load in result.edge_loads:
            assert not (set(load.flow_ids) & su_ids)

        # 交叉冲突：只消费有效物理来源，冲突中不出现主观流线
        active = tuple(summary["activePhysicalFlowTypes"])
        scoped = mx.compute_crossings(result.flows, graph.edges, active_flow_types=active)
        default = mx.compute_crossings(result.flows, graph.edges)
        for payload in (scoped, default):
            for conflict in payload["crossingConflicts"]:
                assert not (set(conflict["flowIds"]) & su_ids)

        if scope == "merged":
            # 已确认合并：显式物理口径与缺省物理口径（PR+FT）一致
            assert scoped["summary"] == default["summary"]

        # 主观关系只在历史兼容复现轨才允许进入冲突统计
        legacy = mx.compute_crossings(result.flows, graph.edges, legacy_include_subjective=True)
        assert legacy["summary"]["totalConflicts"] >= scoped["summary"]["totalConflicts"]

    # 未选源时不得输出任何物理聚合
    unselected = scope_results["unselected"]
    assert unselected.receipt["metricSummary"]["activePhysicalFlowTypes"] == []
    assert mx.compute_crossings(
        unselected.flows,
        graph.edges,
        active_flow_types=tuple(unselected.receipt["metricSummary"]["activePhysicalFlowTypes"]),
    )["summary"]["totalConflicts"] == 0


def test_ac08_peripherals_share_the_same_source_selection(raw_case: CasePackage) -> None:
    totals: dict[str, float] = {}
    for scope in (mp.SCOPE_PR_ONLY, mp.SCOPE_FT_ONLY):
        case = _scoped(raw_case, scope)
        scenario = case.scenario(S02)

        realistic = evaluate_realistic_logistics(
            case,
            scenario,
            load_factor=0.75,
            ceil_trips=True,
            empty_return_ratio=0.5,
            empty_speed_multiplier=1.1,
        )
        assert realistic["policyVersion"] == mp.POLICY_VERSION
        assert realistic["logisticsScope"]["resolvedScope"] == scope
        assert realistic["excludedSubjectiveFlowCount"] >= 1
        assert {row["flowType"] for row in realistic["flows"]} <= set(mp.PHYSICAL_FLOW_TYPES)
        totals[scope] = float(realistic["baseline"]["tvdTotalM"])

        package = build_simio_package(case, scenario)
        assert package["policyVersion"] == mp.POLICY_VERSION
        assert package["logisticsScope"]["resolvedScope"] == scope
        assert package["excludedSubjectiveFlowCount"] >= 1
        assert {row["flowType"] for row in package["demands"]} <= set(mp.PHYSICAL_FLOW_TYPES)
        assert len(package["inputHashes"]) == 9
        assert package["inputHashes"]["effectiveConfigSha256"]

        template = export_actual_logistics_template_bytes(case, with_samples=True)
        compared = compare_actual_with_plan(
            case, scenario, template, filename="actual-template.xlsx"
        )
        assert compared["policyVersion"] == mp.POLICY_VERSION
        assert compared["logisticsScope"]["resolvedScope"] == scope
        assert compared["rowCount"] >= 1

    # 真实物流与计划聚合随口径变化（不是只改标签）
    assert totals[mp.SCOPE_PR_ONLY] == pytest.approx(PR_ONLY_TVD_M)
    assert totals[mp.SCOPE_FT_ONLY] == pytest.approx(FT_ONLY_TVD_M)


def test_ac08_unselected_source_blocks_source_requiring_actions(raw_case: CasePackage) -> None:
    scenario = raw_case.scenario(S02)

    with pytest.raises(mp.MetricPolicyError) as realistic_exc:
        evaluate_realistic_logistics(raw_case, scenario)
    assert realistic_exc.value.error_code == mp.CODE_AMBIGUOUS_PR_FT_OVERLAP

    with pytest.raises(mp.MetricPolicyError) as simio_exc:
        build_simio_package(raw_case, scenario)
    assert simio_exc.value.error_code == mp.CODE_AMBIGUOUS_PR_FT_OVERLAP

    with pytest.raises(mp.MetricPolicyError) as template_exc:
        export_actual_logistics_template_bytes(raw_case, with_samples=True)
    assert template_exc.value.error_code == mp.CODE_AMBIGUOUS_PR_FT_OVERLAP

    # 展示态不阻断：评估与来源解析仍可读
    config = evaluator.resolve_effective_config(raw_case, scenario)
    assert config["sources"].requires_user_choice is True
    assert config["effectiveConfigSha256"]


def test_ac08_forced_merge_without_confirmation_is_blocked(raw_case: CasePackage) -> None:
    with pytest.raises(mp.MetricPolicyError) as excinfo:
        evaluator.resolve_effective_config(
            raw_case, raw_case.scenario(S02), flow_scope=mp.SCOPE_PHYSICAL_PR_FT
        )
    assert excinfo.value.error_code == mp.CODE_SCOPE_CONFLICT_PR_FT_OVERLAP


# ---------------------------------------------------------------------------
# AC-02（引擎侧）零成本与无物理需求必须可区分
# ---------------------------------------------------------------------------


def test_ac02_zero_hourly_cost_is_a_real_zero_not_missing_demand(raw_case: CasePackage) -> None:
    anchors = copy.deepcopy(raw_case.anchors)
    for equipment in anchors["handlingEquipmentProfiles"]:
        cost_model = equipment.setdefault("costModel", {})
        cost_model["laborCostPerHr"] = 0.0
        cost_model["energyCostPerHr"] = 0.0
    case = replace(_scoped(raw_case, mp.SCOPE_PR_ONLY), anchors=anchors)

    receipt = _evaluate(case).receipt
    summary = receipt["metricSummary"]

    assert receipt["metrics"]["annualOpex"] == 0.0
    assert receipt["metrics"]["tvdActualPr"] > 0.0
    assert summary["physicalAggregateStatus"] == "ok"
    assert summary["metricAvailability"]["annualOpex"]["available"] is True
    assert summary["metricAvailability"]["handlingHoursByEquipment"]["available"] is True


def test_ac02_subjective_only_case_reports_no_physical_demand(raw_case: CasePackage) -> None:
    anchors = copy.deepcopy(raw_case.anchors)
    anchors["materialFlowSpecs"] = [
        flow for flow in anchors["materialFlowSpecs"] if flow["flowType"] == "subjective_opinion"
    ]
    case = replace(raw_case, anchors=anchors)

    result = _evaluate(case)
    receipt = result.receipt
    summary = receipt["metricSummary"]

    assert summary["physicalAggregateStatus"] == "subjective_only"
    assert summary["resolvedScope"] == mp.SCOPE_SUBJECTIVE_ONLY
    assert summary["requiresUserChoice"] is False
    assert receipt["metrics"]["tvdActualPr"] == 0.0
    assert receipt["metrics"]["tvdActualFt"] == 0.0
    assert receipt["metrics"]["tvdActualSu"] > 0.0
    # 与「成本确为 0」不同：此处经济指标明确不可用
    assert summary["metricAvailability"]["annualOpex"]["available"] is False
    assert summary["metricAvailability"]["handlingHoursByEquipment"]["available"] is False

    package = build_simio_package(case, case.scenario(S02))
    assert package["demands"] == []
    assert package["logisticsScope"]["resolvedScope"] == mp.SCOPE_SUBJECTIVE_ONLY


# ---------------------------------------------------------------------------
# AC-09 可复现、存储保留、治理与 Simio 失效、旧库升级
# ---------------------------------------------------------------------------


def test_ac09_config_change_changes_snapshot_digest_receipt_and_cost(raw_case: CasePackage) -> None:
    base_case = _merged(raw_case)
    base = _evaluate(base_case).receipt
    changed = _evaluate(_with_meta(base_case, periodsPerYear=200)).receipt

    assert base["metrics"]["annualOpex"] == pytest.approx(MERGED_OPEX)
    assert changed["metrics"]["annualOpex"] == pytest.approx(MERGED_OPEX_AT_200_PERIODS)
    assert base["configSnapshot"]["periodsPerYear"] == 250.0
    assert changed["configSnapshot"]["periodsPerYear"] == 200.0
    assert base["inputHashes"]["effectiveConfigSha256"] != changed["inputHashes"]["effectiveConfigSha256"]
    assert base["receiptId"] != changed["receiptId"]

    # 同配置重算：摘要与编号稳定
    again = _evaluate(base_case).receipt
    assert again["inputHashes"]["effectiveConfigSha256"] == base["inputHashes"]["effectiveConfigSha256"]
    assert again["receiptId"] == base["receiptId"]


def test_ac09_receipts_are_retained_and_never_overwritten(
    raw_case: CasePackage, tmp_path: Path
) -> None:
    base_case = _merged(raw_case)
    first = _evaluate(base_case).receipt
    second = _evaluate(_with_meta(base_case, periodsPerYear=200)).receipt
    assert first["receiptId"] != second["receiptId"]

    with LayoutStore(tmp_path / "layout-7a1.db") as store:
        first_id = store.save_receipt(first)
        second_id = store.save_receipt(second)
        assert first_id == first["receiptId"]
        assert second_id == second["receiptId"]

        listed = store.list_receipts(case_id=first["caseId"], scenario_id=first["scenarioId"])
        assert {row["receipt_id"] for row in listed} == {first_id, second_id}
        assert len(listed) == 2

        # 旧载荷逐字节不变，且仍可按原编号查到原配置与原成本
        stored_first = store.get_receipt(first_id)
        assert stored_first == first
        assert stored_first["metrics"]["annualOpex"] == pytest.approx(MERGED_OPEX)
        assert stored_first["configSnapshot"]["periodsPerYear"] == 250.0

        # 同编号不同内容：保留原记录，新负载另立编号
        tampered = copy.deepcopy(first)
        tampered["metrics"]["annualOpex"] = 1.0
        tampered_id = store.save_receipt(tampered)
        assert tampered_id == f"{first_id}-2"
        assert store.get_receipt(first_id) == first
        assert store.get_receipt(tampered_id)["metrics"]["annualOpex"] == 1.0

        # 同编号同负载：幂等
        assert store.save_receipt(first) == first_id


def test_ac09_legacy_database_upgrade_is_idempotent_and_keeps_history(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy-6a.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE receipts (
            receipt_id      TEXT PRIMARY KEY,
            case_id         TEXT NOT NULL,
            scenario_id     TEXT NOT NULL,
            engine_version  TEXT NOT NULL,
            computed_at     TEXT NOT NULL,
            anchor_sha256   TEXT NOT NULL,
            layout_sha256   TEXT NOT NULL,
            payload         TEXT NOT NULL,
            stored_at       TEXT NOT NULL
        );
        """
    )
    legacy_payload = json.dumps({"receiptId": "rcpt-legacy-1"}, ensure_ascii=False, sort_keys=True)
    conn.execute(
        "INSERT INTO receipts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "rcpt-legacy-1",
            "bm_mfg_wh_01",
            S02,
            "0.1.0",
            "2026-12-01T00:00:00+08:00",
            "a" * 64,
            "b" * 64,
            legacy_payload,
            "2026-12-01T00:00:00+00:00",
        ),
    )
    conn.commit()
    conn.close()

    # 连续两次初始化：升级幂等，不改写历史行
    for _ in range(2):
        store = LayoutStore(db_path)
        try:
            for table in ("receipts", "governance_reviews", "simio_runs"):
                columns = {
                    str(row["name"])
                    for row in store._conn.execute(f"PRAGMA table_info({table})").fetchall()
                }
                assert {"effective_config_sha256", "demand_override_sha256"} <= columns
            row = store._conn.execute(
                "SELECT effective_config_sha256, demand_override_sha256, payload "
                "FROM receipts WHERE receipt_id = ?",
                ("rcpt-legacy-1",),
            ).fetchone()
            # 历史行不得用当前配置倒填
            assert row["effective_config_sha256"] == ""
            assert row["demand_override_sha256"] == ""
            assert row["payload"] == legacy_payload
        finally:
            store.close()


def test_ac09_governance_verification_states(raw_case: CasePackage) -> None:
    case = _merged(raw_case)
    scenario = case.scenario(S02)
    config = evaluator.resolve_effective_config(case, scenario)
    hashes = compute_input_hashes(
        case.case_dir, scenario.scenario_dir, effective_config_sha256=config["effectiveConfigSha256"]
    )
    assert set(BOUND_HASH_KEYS) <= set(hashes)
    review = {"boundHashes": {key: hashes.get(key) for key in BOUND_HASH_KEYS}}

    state = verification_state(review, hashes)
    assert state["verificationStatus"] == VERIFICATION_VERIFIED
    allowed, code, _reason = can_acknowledge(review, hashes)
    assert allowed is True and code == ""

    # 改配置 → 治理失效
    changed_case = _with_meta(case, periodsPerYear=200)
    changed_hashes = compute_input_hashes(
        changed_case.case_dir,
        scenario.scenario_dir,
        effective_config_sha256=evaluator.resolve_effective_config(changed_case, scenario)[
            "effectiveConfigSha256"
        ],
    )
    stale = verification_state(review, changed_hashes)
    assert stale["verificationStatus"] == VERIFICATION_STALE
    allowed_stale, stale_code, stale_reason = can_acknowledge(review, changed_hashes)
    assert allowed_stale is False
    assert stale_code == "REVIEW_STALE"
    assert "已过期" in stale_reason

    # 历史记录缺生效配置摘要 → 未核验，不得作为当前有效签认
    legacy_review = {
        "boundHashes": {key: value for key, value in review["boundHashes"].items() if key != "effectiveConfigSha256"}
    }
    unverified = verification_state(legacy_review, hashes)
    assert unverified["verificationStatus"] == VERIFICATION_UNVERIFIED_HISTORY
    allowed_unverified, unverified_code, _ = can_acknowledge(legacy_review, hashes)
    assert allowed_unverified is False
    assert unverified_code == "REVIEW_UNVERIFIED"
    assert present(legacy_review, hashes)["gateStatus"] == "stale"


def test_ac09_simio_fingerprints_follow_the_effective_config(raw_case: CasePackage) -> None:
    case = _merged(raw_case)
    scenario = case.scenario(S02)
    base_package = build_simio_package(case, scenario)
    changed_package = build_simio_package(_with_meta(case, periodsPerYear=200), scenario)

    assert base_package["inputHashes"]["effectiveConfigSha256"]
    assert (
        base_package["inputHashes"]["effectiveConfigSha256"]
        != changed_package["inputHashes"]["effectiveConfigSha256"]
    )
    assert base_package["policyVersion"] == changed_package["policyVersion"] == mp.POLICY_VERSION


def test_ac09_simio_run_keeps_the_declared_source_fingerprint(
    raw_case: CasePackage, tmp_path: Path
) -> None:
    case = _merged(raw_case)
    scenario = case.scenario(S02)
    package = build_simio_package(case, scenario)
    bound = {
        "anchorSha256": package["inputHashes"]["anchorSha256"],
        "layout2dViewSha256": package["inputHashes"]["layout2dViewSha256"],
        "effectiveConfigSha256": package["inputHashes"]["effectiveConfigSha256"],
        "demandOverrideSha256": package["inputHashes"]["demandOverrideSha256"],
    }

    with LayoutStore(tmp_path / "simio-7a1.db") as store:
        store.save_simio_run(
            {
                "runId": "run-7a1-1",
                "caseId": case.case_id,
                "scenarioId": scenario.scenario_id,
                "sourceRunId": None,
                "modelVersion": "simio-1",
                "sourceTimestamp": "2026-12-25T06:30:00+08:00",
                "anchorSha256": bound["anchorSha256"],
                "layoutSha256": bound["layout2dViewSha256"],
                "effectiveConfigSha256": bound["effectiveConfigSha256"],
                "demandOverrideSha256": bound["demandOverrideSha256"],
                "boundHashes": bound,
                "payload": {"policyVersion": mp.POLICY_VERSION, "boundHashes": bound},
                "storedAt": "2026-12-25T06:30:00+08:00",
            }
        )
        stored = store.latest_simio_run(case.case_id, scenario.scenario_id)

    assert stored is not None
    assert stored["effectiveConfigSha256"] == bound["effectiveConfigSha256"]
    assert stored["payload"]["boundHashes"] == bound


# ---------------------------------------------------------------------------
# AC-10 日周等效
# ---------------------------------------------------------------------------


def test_ac10_numeric_chain_is_equivalent_between_day_and_week() -> None:
    equipment = {"eqp-1": {"costModel": {"laborCostPerHr": 60.0, "energyCostPerHr": 0.0}}}
    profile = {"ratedSpeedMps": 1.0, "effectivenessFactor": 1.0, "pickUpDropOffTimeSec": 10.0}
    trip_seconds = mx.trip_time_seconds(50.0, profile)
    assert trip_seconds == pytest.approx(60.0)  # 50 m / 1 m/s + 10 s 装卸

    def _chain(trips: float, period_hours: float, periods: float) -> dict[str, float]:
        period_handling_hours = trips * trip_seconds / 3600.0
        return {
            "periodHandlingHours": period_handling_hours,
            "annualHandlingHours": period_handling_hours * periods,
            "annualTrips": trips * periods,
            "annualDistanceM": trips * 50.0 * periods,
            "annualAvailableHours": period_hours * periods,
            "fleet": float(mx.required_fleet(period_handling_hours, period_hours, 0.85)),
            "annualOpex": mx.annual_opex({"eqp-1": period_handling_hours}, equipment, periods),
        }

    daily = _chain(100.0, 8.0, 250.0)
    weekly = _chain(500.0, 40.0, 50.0)

    assert daily["periodHandlingHours"] == pytest.approx(100.0 * 60.0 / 3600.0)
    assert daily["annualTrips"] == pytest.approx(25000.0)
    assert daily["annualDistanceM"] == pytest.approx(1_250_000.0)
    assert daily["annualAvailableHours"] == pytest.approx(2000.0)
    assert daily["annualHandlingHours"] == pytest.approx(416.6666666667, rel=1e-9)
    assert daily["fleet"] == 1.0
    assert daily["annualOpex"] == pytest.approx(25000.0)

    for key in ("annualTrips", "annualDistanceM", "annualAvailableHours", "annualHandlingHours", "fleet", "annualOpex"):
        assert weekly[key] == pytest.approx(daily[key])
    assert weekly["periodHandlingHours"] == pytest.approx(daily["periodHandlingHours"] * 5.0)

    # 周→日换算倍率 0.2（daysPerWeek=5）
    assert mp.resolve_period_conversion_factor("per_week", "per_day", {"daysPerWeek": 5}) == pytest.approx(0.2)

    # 若明确保留 100 趟/周：业务量已变，年度口径随之变化
    kept = _chain(100.0, 40.0, 50.0)
    assert kept["annualTrips"] == pytest.approx(5000.0)
    assert kept["annualOpex"] == pytest.approx(5000.0)


def test_ac10_benchmark_day_and_week_variants_are_annually_equivalent(raw_case: CasePackage) -> None:
    daily_case = _scoped(raw_case, mp.SCOPE_PR_ONLY)
    daily = _evaluate(daily_case).receipt

    anchors = copy.deepcopy(raw_case.anchors)
    for material in anchors["materialDefinitions"]:
        material["periodUnit"] = "per_week"
        material["plannedVolumePerPeriod"] = float(material["plannedVolumePerPeriod"]) * 5.0
    for flow in anchors["materialFlowSpecs"]:
        # FT 已按案例周期存储：切到周口径时由业务量同步放大，评价时不得再缩放
        if flow["flowType"] == "from_to_trip":
            flow["tripCountPerPeriod"] = float(flow["tripCountPerPeriod"]) * 5.0
    weekly_case = replace(
        daily_case,
        anchors=anchors,
        case_meta={
            **daily_case.case_meta,
            "evaluationPeriod": "per_week",
            "periodWorkHours": 40.0,
            "periodsPerYear": 50,
            "periodConversion": {"daysPerWeek": 5},
        },
    )
    weekly = _evaluate(weekly_case).receipt

    assert weekly["configSnapshot"]["evaluationPeriod"] == "per_week"
    assert weekly["configSnapshot"]["periodMeta"] == mp.PERIOD_META["per_week"]
    # 周期量按周放大 5 倍，年度口径完全一致
    assert weekly["metrics"]["tvdActualPr"] == pytest.approx(daily["metrics"]["tvdActualPr"] * 5.0)
    for equipment_id, hours in daily["metrics"]["handlingHoursByEquipment"].items():
        assert weekly["metrics"]["handlingHoursByEquipment"][equipment_id] == pytest.approx(hours * 5.0)
    assert weekly["metrics"]["requiredFleetByEquipment"] == daily["metrics"]["requiredFleetByEquipment"]
    assert weekly["metrics"]["annualOpex"] == pytest.approx(daily["metrics"]["annualOpex"])
    # 物料已按案例周期存储 → 无需再折算
    assert weekly["metricSummary"]["periodConversionsApplied"] == []
    assert weekly["metricSummary"]["hasPeriodConversionError"] is False


def test_ac10_missing_conversion_keeps_history_readable_but_incomplete(raw_case: CasePackage) -> None:
    anchors = copy.deepcopy(raw_case.anchors)
    for material in anchors["materialDefinitions"]:
        material["periodUnit"] = "per_week"
    case = replace(
        _scoped(raw_case, mp.SCOPE_PR_ONLY),
        anchors=anchors,
        case_meta={**raw_case.case_meta, "defaultPhysicalFlowScope": mp.SCOPE_PR_ONLY},
    )

    result = _evaluate(case)
    summary = result.receipt["metricSummary"]
    assert summary["hasPeriodConversionError"] is True
    assert summary["periodConversionErrors"]
    assert summary["periodConversionErrors"][0]["errorCode"] == mp.CODE_PERIOD_CONVERSION_MISSING
    assert "daysPerWeek" in summary["periodConversionErrors"][0]["missingKeys"]
    # 历史案例仍可读：不得静默按 1:1 折算
    assert summary["physicalAggregateStatus"] == "incomplete_period_conversion"
    assert result.receipt["metrics"]["tvdActualPr"] == 0.0
    assert all(flow.flow_type != "process_routing" for flow in result.flows)

    policy = mp.resolve_ranking_policy([result], [case.case_meta])
    assert policy["eligibility"][result.scenario_id]["isEligibleForRanking"] is False
    assert policy["recommendedScenarioIds"] == []


# ---------------------------------------------------------------------------
# AC-13 空间规则启用 / 停用 / 重新启用（引擎前置）
# ---------------------------------------------------------------------------


def _with_rule_state(case: CasePackage, is_active: bool | None) -> CasePackage:
    anchors = copy.deepcopy(case.anchors)
    for rule in anchors["spatialConstraintRules"]:
        if rule["id"] == RULE_UNDER_TEST:
            if is_active is None:
                rule.pop("isActive", None)
            else:
                rule["isActive"] = is_active
    return replace(case, anchors=anchors)


def _rule_state_snapshot(case: CasePackage, scenario_id: str = S01) -> dict[str, Any]:
    scenario = case.scenario(scenario_id)
    result = _evaluate(case, scenario_id)
    context = SpatialContext(case, scenario.layout)
    slots = generate_candidate_slots(case, scenario, movable_role_ids=MOVABLE)
    feasibility = compute_feasibility_map(case, scenario, "role-wash-01", grid_step_m=1.0)
    base = context.placements["role-wash-01"]
    others = sorted(set(context.placements) - {"role-wash-01"})
    screened = context.screen_placement(
        "role-wash-01",
        float(base["posX"]),
        float(base["posY"]),
        float(base.get("rotationDeg", 0.0)),
        other_role_ids=others,
        rule_severities=("hard_gate",),
    )
    return {
        "effectiveRuleIds": [rule["id"] for rule in context.rules],
        "ledgerRuleIds": [rule["id"] for rule in context.all_rules],
        "hardGateViolations": sorted(
            violation.rule_id for violation in result.violations if violation.severity == "hard_gate"
        ),
        "warningViolations": sorted(
            violation.rule_id for violation in result.violations if violation.severity == "warning"
        ),
        "candidateSlots": [slot["slotId"] for slot in slots["candidateSlots"]],
        "excludedReasons": dict(slots["excludedReasons"]),
        "feasibilityCounts": dict(feasibility["counts"]),
        "screenStatus": screened.status,
    }


def test_ac13_spatial_rule_toggle_is_consistent_across_engine_paths(raw_case: CasePackage) -> None:
    omitted = _rule_state_snapshot(_with_rule_state(raw_case, None))
    enabled = _rule_state_snapshot(_with_rule_state(raw_case, True))
    disabled = _rule_state_snapshot(_with_rule_state(raw_case, False))
    re_enabled = _rule_state_snapshot(_with_rule_state(raw_case, True))

    # 缺省 isActive 视为启用，且与显式启用逐项一致
    assert omitted == enabled
    assert RULE_UNDER_TEST in enabled["effectiveRuleIds"]
    assert RULE_UNDER_TEST in enabled["hardGateViolations"]

    # 停用：违约、可行域、候选位置与求解可行性同步变化
    assert RULE_UNDER_TEST not in disabled["effectiveRuleIds"]
    assert disabled["hardGateViolations"] == []
    assert disabled["feasibilityCounts"]["feasible"] > enabled["feasibilityCounts"]["feasible"]
    assert disabled["feasibilityCounts"]["infeasible"] < enabled["feasibilityCounts"]["infeasible"]
    assert disabled["excludedReasons"] != enabled["excludedReasons"]
    assert enabled["screenStatus"] == STATUS_INFEASIBLE
    assert disabled["screenStatus"] != STATUS_INFEASIBLE

    # 停用规则仍留在台账；其他有效规则不受影响
    assert RULE_UNDER_TEST in disabled["ledgerRuleIds"]
    assert len(disabled["ledgerRuleIds"]) == len(enabled["ledgerRuleIds"])
    assert disabled["warningViolations"] == enabled["warningViolations"]

    # 重新启用：完全回到启用态
    assert re_enabled == enabled


def test_ac13_original_anchors_are_never_mutated(raw_case: CasePackage) -> None:
    before = json.dumps(raw_case.anchors["spatialConstraintRules"], ensure_ascii=False, sort_keys=True)
    _with_rule_state(raw_case, False)
    after = json.dumps(raw_case.anchors["spatialConstraintRules"], ensure_ascii=False, sort_keys=True)
    assert before == after


# ---------------------------------------------------------------------------
# AC-12 Pareto 内层真实透传（逐预算 / 逐指标核对）
# ---------------------------------------------------------------------------


def _s02_solver_opt() -> dict[str, Any]:
    return json.loads((CASE_DIR / "scenarios" / S02 / "views" / "solver_opt.json").read_text(encoding="utf-8"))


def _run_pareto(case: CasePackage, metric: str, *, budget_levels: tuple[float, ...] = (0.0, 50000.0)):
    from engine.solvers.pareto import optimize_pareto

    return optimize_pareto(
        case,
        case.scenario(S02),
        _s02_solver_opt(),
        budget_levels=list(budget_levels),
        max_open_corridors=1,
        pareto_metric=metric,
        mip_backend="ortools",
        max_iterations=120,
        computed_at=FIXED_COMPUTED_AT,
    ).to_dict()


def test_ac12_pareto_inner_config_is_really_applied_per_budget(raw_case: CasePackage) -> None:
    case = _merged(raw_case)
    expectations = {
        "tvdActualPr": (mp.SCOPE_PR_ONLY, {"tvdActual": 1.0}),
        "tvdActualFt": (mp.SCOPE_FT_ONLY, {"tvdActual": 1.0}),
        "tvdActualPhysical": (mp.SCOPE_PHYSICAL_PR_FT, {"tvdActual": 1.0}),
        "tvdActualSu": (mp.SCOPE_AUTO, {"tvdActual": 0.0, "subjectivePreference": 1.0}),
    }
    for metric, (inner_scope, weight_expect) in expectations.items():
        payload = _run_pareto(case, metric)
        stats = payload["solverStats"]
        assert stats["policyVersion"] == mp.POLICY_VERSION
        assert stats["paretoMetric"] == metric
        assert stats["innerPhysicalDistanceScope"] == inner_scope
        for key, value in weight_expect.items():
            assert stats["innerObjectiveWeights"][key] == value
        # 单指标模式：工时 / 交叉 / 搬迁惩罚权重置零
        assert stats["innerObjectiveWeights"]["handlingHours"] == 0.0
        assert stats["innerObjectiveWeights"]["crossings"] == 0.0
        assert stats["innerObjectiveWeights"]["relocationPenalty"] == 0.0

        # 逐预算档记录内层实际口径、权重、预算与求解状态
        assert len(stats["subSolves"]) == 2
        for sub in stats["subSolves"]:
            assert sub["paretoMetric"] == metric
            assert sub["innerPhysicalDistanceScope"] == inner_scope
            assert sub["relocationBudget"] in (0.0, 50000.0)
            assert sub["resolvedScope"]
            assert sub["effectiveObjectiveMode"]
            assert sub["solveStatus"] == "exact"

        for point in payload["allBudgetPoints"]:
            assert point["metricName"] == metric
            assert point["metricValue"] == pytest.approx(point["metrics"][metric] if metric != "tvdActualPhysical" else point["metrics"]["tvdActualPr"] + point["metrics"]["tvdActualFt"])


def test_ac12_pareto_metric_choice_changes_the_actual_result(raw_case: CasePackage) -> None:
    case = _merged(raw_case)
    by_pr = _run_pareto(case, "tvdActualPr")
    by_ft = _run_pareto(case, "tvdActualFt")

    pr_best = max(by_pr["allBudgetPoints"], key=lambda item: float(item["budgetLevel"]))
    ft_best = max(by_ft["allBudgetPoints"], key=lambda item: float(item["budgetLevel"]))

    # FT 目标所得 FT 必须优于 PR 目标所得 FT；反之 PR 目标不得劣于 FT 目标的 PR
    assert ft_best["metrics"]["tvdActualFt"] < pr_best["metrics"]["tvdActualFt"]
    assert pr_best["metrics"]["tvdActualPr"] <= ft_best["metrics"]["tvdActualPr"]

    # 预算与其他硬约束仍生效（单指标模式下搬迁惩罚权重为 0，但预算仍约束可搬迁集合）
    assert ft_best["relocatedRoleIds"], "FT 目标在预算内应发生实际搬迁"
    assert by_ft["solverStats"]["innerObjectiveWeights"]["relocationPenalty"] == 0.0

    # 目标分解与所选指标一致
    assert ft_best["objective"]["objectiveBreakdown"]["effectiveObjectiveMode"] == "physical_only"
    assert ft_best["objective"]["objectiveBreakdown"]["terms"][0]["rawValue"] == pytest.approx(
        ft_best["metrics"]["tvdActualFt"]
    )


def test_ac12_pareto_objective_score_keeps_user_weights(raw_case: CasePackage) -> None:
    case = _merged(raw_case)
    payload = _run_pareto(case, "objectiveScore", budget_levels=(50000.0,))
    stats = payload["solverStats"]

    assert stats["innerObjectiveWeights"] == _s02_solver_opt()["objectiveWeights"]
    assert stats["innerPhysicalDistanceScope"] is None
    assert stats["subSolves"][0]["resolvedScope"] == mp.SCOPE_PHYSICAL_PR_FT
    point = payload["allBudgetPoints"][0]
    assert point["metricName"] == "objectiveScore"
    assert point["objective"]["objectiveBreakdown"]["totalScore"] == pytest.approx(point["metricValue"])


def test_ac12_pareto_blocks_ambiguous_and_mismatched_requests(raw_case: CasePackage) -> None:
    from engine.solvers.pareto import optimize_pareto

    solver_opt = _s02_solver_opt()
    with pytest.raises(mp.MetricPolicyError) as ambiguous_exc:
        optimize_pareto(
            raw_case,
            raw_case.scenario(S02),
            solver_opt,
            budget_levels=[0.0],
            pareto_metric="auto",
            mip_backend="ortools",
        )
    assert ambiguous_exc.value.error_code == mp.CODE_AMBIGUOUS_PR_FT_OVERLAP

    with pytest.raises(mp.MetricPolicyError) as mismatch_exc:
        optimize_pareto(
            _merged(raw_case),
            _merged(raw_case).scenario(S02),
            solver_opt,
            budget_levels=[0.0],
            pareto_metric="tvdActualPr",
            flow_scope="ft_only",
            mip_backend="ortools",
        )
    assert mismatch_exc.value.error_code == mp.CODE_SCOPE_METRIC_MISMATCH


def _enumerable_qap_opt() -> dict[str, Any]:
    """可穷举小夹具：仅移动 CNC-02，两个槽位各 0°/180°，搬迁惩罚与交叉权重均为 0。

    候选空间 2 槽位 × 2 朝向 = 4 套指派，可独立穷举复算最优值（返修前该测试走 pareto
    分支，两次求解实际都是 CP-SAT，无法证明 Gurobi 后端真的被调用）。
    """
    return {
        "viewDomain": "solver_opt",
        "schemaVersion": "0.1.0",
        "solverMethod": "qap_mip",
        "timeLimitSec": 30,
        "topN": 1,
        "movableRoles": [
            {
                "targetRef": {
                    "kind": "ManufacturingRole",
                    "id": "role-cnc-02",
                    "revision": "rev-001",
                },
                "relocationPenalty": 0.0,
            }
        ],
        "candidateSlots": [
            {
                "slotId": "slot-w-n1",
                "x": 4.0,
                "y": 15.0,
                "maxWidthM": 6.0,
                "maxLengthM": 4.0,
                "allowedCapabilities": ["cnc-milling", "final-assembly"],
            },
            {
                "slotId": "slot-e-n1",
                "x": 24.0,
                "y": 15.0,
                "maxWidthM": 6.0,
                "maxLengthM": 4.0,
                "allowedCapabilities": ["cnc-milling", "final-assembly"],
            },
        ],
        "allowedRotationsDeg": [0, 180],
        "objectiveWeights": {
            "tvdActual": 1.0,
            "handlingHours": 10.0,
            "crossings": 0.0,
            "relocationPenalty": 0.0,
        },
    }


def _bruteforce_best_proxy(case: CasePackage, scenario: Any, opt: dict[str, Any]) -> float:
    """穷举全部合法指派，返回最小代理目标分（独立于任何求解器的复算）。"""
    import itertools

    from engine.solvers.optimizer import AssignmentModel

    model = AssignmentModel(case, scenario, opt)
    best: float | None = None
    for combo in itertools.product(*[model.options[role] for role in model.movable_order]):
        assignment = dict(zip(model.movable_order, combo))
        if model.hard_violations(assignment) > 0:
            continue
        score = float(model.proxy_objective(assignment)["score"])
        best = score if best is None else min(best, score)
    assert best is not None, "夹具应至少存在一套合法指派"
    return best


def test_ac12_gurobi_alignment_uses_the_real_mip_backend(raw_case: CasePackage) -> None:
    """``qap_mip`` + 显式 ``mip_backend="gurobi"`` 与 CP-SAT 在可穷举夹具上的最优值对齐。

    必须断言**实际后端身份**、无回退与逐轮求解状态；两次运行不得都是 CP-SAT
    （返修前该测试走 pareto 分支，无法证明 Gurobi 后端真的被调用）。
    云端无 Gurobi 许可时如实跳过，**不得把替代求解器的结果记作该后端通过**。
    """
    from engine.solvers.gurobi_solver import probe_gurobi
    from engine.solvers.optimizer import optimize

    probe = probe_gurobi()
    if not probe.get("available"):
        pytest.skip(
            "当前环境 Gurobi 许可不可用"
            f"（{probe.get('reason')}）：CP-SAT 与 Gurobi 对齐未验证，不得记作通过"
        )

    case = _scoped(raw_case, mp.SCOPE_PR_ONLY)
    scenario = case.scenario(S02)
    opt = _enumerable_qap_opt()
    expected = _bruteforce_best_proxy(case, scenario, opt)

    with_gurobi = optimize(
        case, scenario, opt, mip_backend="gurobi", computed_at=FIXED_COMPUTED_AT
    )
    with_cpsat = optimize(
        case, scenario, opt, mip_backend="ortools", computed_at=FIXED_COMPUTED_AT
    )

    # 1) 实际后端身份：Gurobi 分支必须是真实 Gurobi，且没有任何回退
    gurobi_stats = with_gurobi.solver_stats
    assert gurobi_stats["backend"] == "gurobi"
    assert "fallbackReason" not in gurobi_stats
    assert str(gurobi_stats.get("version") or "").startswith("12.")

    # 2) 逐轮求解状态：首轮必须证明最优（Gap 0，最优界等于最优值）
    rounds = gurobi_stats.get("rounds") or []
    assert rounds, "必须记录逐轮求解诊断"
    assert rounds[0]["status"] == "OPTIMAL"
    assert rounds[0]["mipGap"] == pytest.approx(0.0, abs=1e-9)
    assert rounds[0]["bestBound"] == pytest.approx(rounds[0]["objective"], abs=1e-6)

    # 3) 对照组确实是 CP-SAT（两次运行不得都是同一个后端）
    cpsat_stats = with_cpsat.solver_stats
    assert cpsat_stats["backend"] == "ortools_cp_sat_fallback"
    assert cpsat_stats["fallbackReason"] == "EXPLICIT_ORTOOLS"

    # 4) 最优值三方对齐：Gurobi == CP-SAT == 独立穷举
    gurobi_best = with_gurobi.candidates[0]
    cpsat_best = with_cpsat.candidates[0]
    assert gurobi_best.proxy_score == pytest.approx(expected, abs=1e-9)
    assert cpsat_best.proxy_score == pytest.approx(expected, abs=1e-9)
    assert gurobi_best.proxy_score == pytest.approx(cpsat_best.proxy_score, abs=1e-9)
    # 代理分与权威复核分一致
    assert gurobi_best.proxy_score == pytest.approx(gurobi_best.objective["score"], abs=1e-9)


def test_ac12_explicit_gurobi_never_falls_back_to_cp_sat(raw_case: CasePackage) -> None:
    """显式 ``mip_backend="gurobi"`` 在许可不可用时必须报错，不得静默回退 CP-SAT。"""
    from engine.solvers import gurobi_solver
    from engine.solvers.optimizer import GurobiBackendUnavailableError, optimize

    case = _scoped(raw_case, mp.SCOPE_PR_ONLY)
    scenario = case.scenario(S02)
    opt = _enumerable_qap_opt()

    if gurobi_solver.probe_gurobi().get("available"):
        pytest.skip("当前环境 Gurobi 可用：本用例只覆盖无许可时的显式报错分支")

    with pytest.raises(GurobiBackendUnavailableError) as exc:
        optimize(case, scenario, opt, mip_backend="gurobi", computed_at=FIXED_COMPUTED_AT)
    assert "GUROBI" in str(exc.value)


# ---------------------------------------------------------------------------
# AC-06 非日周期的实际 HTML / DXF 渲染（导出端不得固定 PR 或「米/日」）
# ---------------------------------------------------------------------------


def _weekly_variant(case: CasePackage) -> CasePackage:
    """把已按案例周期存储的物料与 FT 业务量同步放大 5 倍，切到周口径。"""
    anchors = copy.deepcopy(case.anchors)
    for material in anchors["materialDefinitions"]:
        material["periodUnit"] = "per_week"
        material["plannedVolumePerPeriod"] = float(material["plannedVolumePerPeriod"]) * 5.0
    for flow in anchors["materialFlowSpecs"]:
        if flow["flowType"] == "from_to_trip":
            flow["tripCountPerPeriod"] = float(flow["tripCountPerPeriod"]) * 5.0
    return replace(
        case,
        anchors=anchors,
        case_meta={
            **case.case_meta,
            "evaluationPeriod": "per_week",
            "periodWorkHours": 40.0,
            "periodsPerYear": 50,
            "periodConversion": {"daysPerWeek": 5},
        },
    )


def _export_pair(case: CasePackage):
    from engine.exporters.dxf_exporter import export_dxf
    from engine.exporters.report_exporter import render_html

    results = [evaluator.evaluate_scenario(case, case.scenario(S02), computed_at=FIXED_COMPUTED_AT)]
    comparison = evaluator.compare(results, case)
    html = render_html(case, results, comparison, FIXED_COMPUTED_AT)
    dxf = export_dxf(
        case, case.scenario(S02), results[0], exported_at=FIXED_COMPUTED_AT
    ).decode("utf-8", "ignore")
    return results, comparison, html, dxf


def test_ac06_html_and_dxf_render_the_actual_period_unit(raw_case: CasePackage) -> None:
    daily_case = _scoped(raw_case, mp.SCOPE_PR_ONLY)
    weekly_case = _weekly_variant(daily_case)

    for case, expected_unit, forbidden_unit in (
        (daily_case, mp.PERIOD_META["per_day"]["distanceUnit"], mp.PERIOD_META["per_week"]["distanceUnit"]),
        (weekly_case, mp.PERIOD_META["per_week"]["distanceUnit"], mp.PERIOD_META["per_day"]["distanceUnit"]),
    ):
        _results, comparison, html, dxf = _export_pair(case)
        assert expected_unit in html, "HTML 必须按案例周期渲染距离单位"
        assert expected_unit in dxf, "DXF 必须按案例周期渲染距离单位"
        assert forbidden_unit not in html
        assert forbidden_unit not in dxf
        assert mp.POLICY_VERSION in html
        assert mp.POLICY_VERSION in dxf
        assert comparison["policyVersion"] == mp.POLICY_VERSION


def test_ac06_export_does_not_fix_the_physical_source_to_pr(raw_case: CasePackage) -> None:
    ft_case = _scoped(raw_case, mp.SCOPE_FT_ONLY)
    _results, comparison, html, dxf = _export_pair(ft_case)

    assert comparison["activeMetricKey"] == "tvdActualFt"
    # DXF 记录生效口径，且不得出现另一口径标记
    assert mp.SCOPE_FT_ONLY in dxf
    assert mp.SCOPE_PR_ONLY not in dxf
    # HTML 的排名指标标签跟随生效来源，而不是固定为工艺路线
    assert "起止趟次" in html


def _independent_su_score(case: CasePackage, scenario: Any, layout: dict[str, Any]) -> float | None:
    """独立复算纯 SU 目标分：按布局通道图逐段累加距离，**不调用生产代理目标函数**。

    存在硬性安全违约或流线不可达时返回 ``None``（该摆放不参与比较）。
    """
    evaluation = evaluator.evaluate_scenario(
        case, replace(scenario, views={**scenario.views, "layout_2d": layout})
    )
    if any(violation.severity == "hard_gate" for violation in evaluation.violations):
        return None
    edge_lengths = {
        str(edge["edgeId"]): float(edge["lengthM"]) for edge in layout["aisleGraph"]["edges"]
    }
    total = 0.0
    for flow in evaluation.flows:
        if not flow.reachable:
            return None
        distance = (
            float(flow.access_start_m)
            + sum(edge_lengths[str(edge_id)] for edge_id in flow.edge_path)
            + float(flow.access_end_m)
        )
        assert distance == pytest.approx(float(flow.actual_distance_m), abs=1e-9)
        total += float(flow.intensity) * distance
    return total


def test_ac12_pure_su_known_optimum_135_is_independently_asserted(raw_case: CasePackage) -> None:
    """纯 SU 已知值 **135** 的独立断言（不调用生产代理目标、逐候选核对、不只断言首轮）。

    阶段 7A-1 第二次复审永久测试补齐要求：现枚举仍用生产代理函数、取 PR 目标、
    只断言首轮最优；本用例改为纯 SU 目标 + 独立距离复算，并核对**每个**候选。
    """
    from engine.solvers.optimizer import optimize

    su_case = replace(
        raw_case,
        anchors={
            **raw_case.anchors,
            "materialFlowSpecs": [
                flow
                for flow in raw_case.anchors["materialFlowSpecs"]
                if str(flow.get("flowType")) == "subjective_opinion"
            ],
        },
    )
    scenario = su_case.scenario(S02)
    base_opt = copy.deepcopy(scenario.view("solver_opt"))
    opt = {
        **base_opt,
        "movableRoles": base_opt["movableRoles"][:1],
        "candidateSlots": base_opt["candidateSlots"][:2],
        "objectiveWeights": {
            "tvdActual": 0.0,
            "subjectivePreference": 1.0,
            "handlingHours": 0.0,
            "crossings": 0.0,
            "relocationPenalty": 0.0,
        },
    }
    role_id = str(opt["movableRoles"][0]["targetRef"]["id"])

    enumerated: dict[tuple[float, float, float], float] = {}
    for slot in opt["candidateSlots"]:
        for rotation in opt["allowedRotationsDeg"]:
            layout = copy.deepcopy(scenario.layout)
            placement = next(
                item for item in layout["placements"] if item["targetRef"]["id"] == role_id
            )
            placement.update(posX=float(slot["x"]), posY=float(slot["y"]), rotationDeg=float(rotation))
            score = _independent_su_score(su_case, scenario, layout)
            if score is not None:
                enumerated[(float(slot["x"]), float(slot["y"]), float(rotation))] = score

    assert len(enumerated) == 4, "夹具应存在 4 组合法摆放"
    assert min(enumerated.values()) == pytest.approx(135.0)

    result = optimize(su_case, scenario, opt, computed_at=FIXED_COMPUTED_AT)
    assert result.candidates
    assert result.objective_policy["effectiveObjectiveMode"] == "subjective_only"
    for candidate in result.candidates:
        option = candidate.assignment[role_id]
        key = (float(option.pos_x), float(option.pos_y), float(option.rotation_deg))
        expected = enumerated[key]
        assert candidate.objective["score"] == pytest.approx(expected, abs=1e-9)
        assert candidate.proxy_score == pytest.approx(expected, abs=1e-9)
        assert candidate.evaluation.receipt["metrics"]["tvdActualSu"] == pytest.approx(
            expected, abs=1e-9
        )
    best = result.candidates[0]
    assert best.objective["score"] == pytest.approx(135.0)
    assert best.evaluation.receipt["metrics"]["tvdActualSu"] == pytest.approx(135.0)


def test_ac13_designated_non_original_slot_is_a_repo_regression(raw_case: CasePackage) -> None:
    """AC-13 指定非原位槽夹具入库回归（第二次复审建议）。

    清洗工位 ``role-wash-01`` 原位 (28, 6)，指定非原位槽 (30, 6.3) 与 QA 净距 0 m、
    规则要求 ≥ 4 m。规则「省略 → 启用 → 停用 → 重新启用」四态下：
    候选槽 3 / 3 / 4 / 3、该布局硬违约 1 / 1 / 0 / 1，且**仅停用时** 0° 与 90° 均合法并求解成功。
    """
    from engine.solvers.optimizer import optimize
    from engine.solvers.slot_generator import generate_candidate_slots

    scenario = raw_case.scenario(S01)
    base_opt = copy.deepcopy(raw_case.scenario(S02).view("solver_opt"))
    role_id = "role-wash-01"
    expected_slots = {None: 3, True: 3, False: 4}
    expected_hard = {None: 1, True: 1, False: 0}

    for flag in (None, True, False, True):
        anchors = copy.deepcopy(raw_case.anchors)
        rule = next(
            item for item in anchors["spatialConstraintRules"] if item["id"] == RULE_UNDER_TEST
        )
        if flag is not None:
            rule["isActive"] = flag
        case = replace(raw_case, anchors=anchors)

        slots = generate_candidate_slots(case, scenario, movable_role_ids=[role_id])[
            "candidateSlots"
        ]
        assert len(slots) == expected_slots[flag]
        assert any((float(item["x"]), float(item["y"])) == (30.0, 6.3) for item in slots) is (
            flag is False
        )

        forced = copy.deepcopy(scenario.layout)
        placement = next(
            item for item in forced["placements"] if item["targetRef"]["id"] == role_id
        )
        placement.update(posX=30.0, posY=6.3, rotationDeg=0.0)
        evaluation = evaluator.evaluate_scenario(
            case,
            replace(scenario, views={**scenario.views, "layout_2d": forced}),
            flow_scope=mp.SCOPE_PR_ONLY,
        )
        hard = [item for item in evaluation.violations if item.severity == "hard_gate"]
        assert len(hard) == expected_hard[flag]

        single = {
            **base_opt,
            "movableRoles": [base_opt["movableRoles"][1]],
            "allowedRotationsDeg": [0, 90],
            "candidateSlots": [
                {"slotId": "qa-nonoriginal", "x": 30, "y": 6.3, "maxWidthM": 4, "maxLengthM": 4}
            ],
        }
        if flag is False:
            result = optimize(
                case,
                scenario,
                single,
                flow_scope=mp.SCOPE_PR_ONLY,
                computed_at=FIXED_COMPUTED_AT,
            )
            assert result.status == "completed"
            rotations = sorted(
                float(candidate.assignment[role_id].rotation_deg) for candidate in result.candidates
            )
            assert rotations == [0.0, 90.0]
            for candidate in result.candidates:
                option = candidate.assignment[role_id]
                assert (float(option.pos_x), float(option.pos_y)) == (30.0, 6.3)
        else:
            with pytest.raises(ValueError):
                optimize(
                    case,
                    scenario,
                    single,
                    flow_scope=mp.SCOPE_PR_ONLY,
                    computed_at=FIXED_COMPUTED_AT,
                )
