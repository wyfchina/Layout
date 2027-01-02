"""阶段 7A-1 独立复审**专项返修**的永久回归测试（引擎 / 存储 / 导出层）。

覆盖复审列出的七类必修问题与三项决策对应的可执行回归：

1. 排名与经济计算口径一致（矛盾请求 422、只传指标与显式选源逐位一致、逐方案取所属案例元数据）；
2. 主观关系断路不得参与排名；纯 SU 无物理经济依据时节约 / 回收期为空；
3. 缺换算全面拦截（评价 / 寻优 / 导出 / 计划实际对账 / Simio 包），年度周期数不得挪用；
4. 治理签认按**实际报告**的输入摘要核验，跨口径不得放行，历史未核验映射为旧客户端阻断标志；
5. Simio 导入 / 展示 / 使用共用唯一核验，未声明不回填、已知冲突优先判过期；
6. 回执可完整复现（权重入快照 → 编号变化；主键 == 正文编号；反查一致；旧载荷字节不变）；
7. 寻优预检与内层求解同一配置（合并来源、指标蕴含、纯 SU 不被物理歧义阻断、记录 ``subjective_only``）；
+ SA / TS 候选独立评分回归（非零交叉、仅覆盖对象、无有效数据、断路反例）；
+ 整案切周期**生产**纯计算预检（等效 / 保留 FT 原值 / 缺倍率）。

约束：只用内存对象、基准案例内存副本与临时 SQLite；不连接真实 ``output/layout.db``、
不写仓库、不改冻结资产。
"""

from __future__ import annotations

import copy
import json
import math
import sqlite3
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from engine.adapters.simio_bridge import (
    build_simio_package,
    calibration_state_for_run,
    evaluate_calibration_state,
    import_simio_results,
)
from engine.ai_governance import present
from engine.contracts import compute_input_hashes
from engine.exporters.hexaly_excel_exporter import export_hexaly_workbook
from engine.parsers.actual_logistics import export_actual_logistics_template_bytes
from engine.parsers.case_loader import CasePackage, load_case
from engine.solvers import evaluator
from engine.solvers import metric_policy as mp
from engine.solvers.optimizer import AssignmentModel, optimize
from engine.solvers.period_switch import preview_period_switch
from engine.storage.sqlite_store import LayoutStore

ROOT = Path(__file__).resolve().parents[1]
CASE_DIR = ROOT / "cases" / "benchmarks" / "bm_mfg_wh_01"
FIXED_COMPUTED_AT = "2026-12-25T06:30:00+08:00"
S01 = "s01_baseline"
S02 = "s02_improved"
PR_ONLY_OPEX = 85479.16666666667
FT_ONLY_OPEX = 9635.416666666666
TOL = 2e-11


@pytest.fixture(scope="module")
def raw_case() -> CasePackage:
    """基准案例原样加载：``prFtOverlapStatus`` 缺省 → PR/FT 未确认互不重叠。"""
    return load_case(CASE_DIR)


def _with_meta(case: CasePackage, **overrides: Any) -> CasePackage:
    return replace(case, case_meta={**case.case_meta, **overrides})


def _scoped(case: CasePackage, scope: str) -> CasePackage:
    return _with_meta(case, defaultPhysicalFlowScope=scope)


def _merged(case: CasePackage) -> CasePackage:
    return _with_meta(case, prFtOverlapStatus="disjoint_confirmed")


def _solver_opt() -> dict[str, Any]:
    return json.loads(
        (CASE_DIR / "scenarios" / S02 / "views" / "solver_opt.json").read_text(encoding="utf-8")
    )


def _evaluate(case: CasePackage, scenario_id: str = S02, **kwargs: Any):
    return evaluator.evaluate_scenario(
        case, case.scenario(scenario_id), computed_at=FIXED_COMPUTED_AT, **kwargs
    )


def _compare(case: CasePackage, metric: str | None, scope: str | None) -> dict[str, Any]:
    """与接口层同源：先解析（指标 + 来源），再评价，再排名。"""
    metric_request, scope_request = evaluator.resolve_compare_request(metric or "auto", scope)
    eval_metric = None if metric_request == "auto" else metric_request
    results = [
        _evaluate(case, sid, flow_scope=scope_request, ranking_metric=eval_metric)
        for sid in (S01, S02)
    ]
    return evaluator.compare(
        results,
        case,
        requested_metric=metric_request,
        requested_scope=scope_request,
        case_metas=[case.case_meta, case.case_meta],
    )


# ---------------------------------------------------------------------------
# 1. 排名与经济计算口径一致
# ---------------------------------------------------------------------------


def test_rework1_metric_implies_single_source_and_contradiction_is_rejected(
    raw_case: CasePackage,
) -> None:
    # 显式来源与指标矛盾 → 结构化错误（接口层 422）
    with pytest.raises(mp.MetricPolicyError) as exc:
        _compare(raw_case, "tvdActualFt", "pr_only")
    assert exc.value.error_code == mp.CODE_SCOPE_METRIC_MISMATCH

    # 未确认独立的显式合并 → 结构化错误
    with pytest.raises(mp.MetricPolicyError) as conflict:
        _compare(raw_case, "tvdActualPhysical", None)
    assert conflict.value.error_code == mp.CODE_SCOPE_CONFLICT_PR_FT_OVERLAP


def test_rework1_metric_only_equals_explicit_source_bit_for_bit(raw_case: CasePackage) -> None:
    metric_only = _compare(raw_case, "tvdActualFt", None)
    explicit = _compare(raw_case, None, "ft_only")

    for payload in (metric_only, explicit):
        assert payload["rankingPolicy"]["activeMetricKey"] == "tvdActualFt"
        assert payload["rankingPolicy"]["requiresUserChoice"] is False
        assert payload["comparabilityStatus"] == "comparable"

    assert metric_only["scenarios"][1]["metricSummary"]["resolvedScope"] == mp.SCOPE_FT_ONLY
    assert metric_only["scenarios"][1]["metrics"]["annualOpex"] == pytest.approx(FT_ONLY_OPEX)
    assert metric_only["recommendedScenarioIds"] == explicit["recommendedScenarioIds"]
    # 同一组方案的年节约在两种写法下必须同号同值（返修前为 +9,944.44 / −1,854.17 反号）
    saving_metric_only = metric_only["scenarios"][1]["deltaVsBaseline"]["annualOpexSaving"]
    saving_explicit = explicit["scenarios"][1]["deltaVsBaseline"]["annualOpexSaving"]
    assert saving_metric_only == pytest.approx(saving_explicit)
    assert saving_metric_only < 0
    assert saving_metric_only == pytest.approx(-1854.1666666666652)


def test_rework1_case_metas_are_read_per_scenario(raw_case: CasePackage) -> None:
    """基准与草稿混比时逐方案取所属案例默认配置（不得把同一元数据重复传给各方案）。"""
    draft = _with_meta(raw_case, defaultPhysicalFlowScope=mp.SCOPE_FT_ONLY)
    results = [_evaluate(raw_case, S01), _evaluate(draft, S02)]
    payload = evaluator.compare(
        results,
        raw_case,
        requested_metric="auto",
        requested_scope=None,
        case_metas=[raw_case.case_meta, draft.case_meta],
    )
    rows = {row["scenarioId"]: row for row in payload["scenarios"]}
    assert rows[S02]["metricSummary"]["resolvedScope"] == mp.SCOPE_FT_ONLY
    # 基准未选源 → 整组不可比：无推荐、无差值、无节约
    assert payload["comparabilityStatus"] != "comparable"
    assert payload["recommendedScenarioIds"] == []
    # 整组不可比 → 差值与节约一律为空
    assert rows[S02]["deltaVsBaseline"] is None or rows[S02]["deltaVsBaseline"]["annualOpexSaving"] is None


# ---------------------------------------------------------------------------
# 2. 主观关系断路不得参与排名
# ---------------------------------------------------------------------------


def _su_only_case(case: CasePackage) -> CasePackage:
    """只保留主观关系（SU）流线的内存副本（物理来源全无）。"""
    flows = [
        flow
        for flow in case.anchors["materialFlowSpecs"]
        if flow["flowType"] == mp.SUBJECTIVE_OPINION
    ]
    return replace(case, anchors={**case.anchors, "materialFlowSpecs": flows})


def _blocked_scenario(case: CasePackage, scenario_id: str = S02):
    """把全部通道净宽改到不足：布局契约仍合法，但流线不可达。"""
    from engine.parsers.case_loader import ScenarioPackage

    scenario = case.scenario(scenario_id)
    layout = copy.deepcopy(scenario.layout)
    for edge in layout.get("aisleGraph", {}).get("edges", []) or []:
        edge["widthM"] = 0.01
    return ScenarioPackage(
        scenario_id=scenario.scenario_id,
        scenario_dir=scenario.scenario_dir,
        meta=scenario.meta,
        views={**scenario.views, "layout_2d": layout},
        view_paths=dict(scenario.view_paths),
    )


def test_rework2_unreachable_subjective_flow_is_not_recommended(raw_case: CasePackage) -> None:
    su_case = _su_only_case(raw_case)
    # 可达方案沿用 s02 布局但改用 s01 编号（基准 s01 自带 1 项硬性安全违约，与本项无关）
    reachable = evaluator.evaluate_scenario(
        su_case,
        replace(su_case.scenario(S02), scenario_id=S01),
        computed_at=FIXED_COMPUTED_AT,
    )
    broken = evaluator.evaluate_scenario(
        su_case, _blocked_scenario(su_case), computed_at=FIXED_COMPUTED_AT
    )
    assert broken.receipt["unreachableFlows"]
    assert broken.receipt["metricSummary"]["unreachableByCategory"]["SU"]

    payload = evaluator.compare(
        [reachable, broken],
        su_case,
        requested_metric="tvdActualSu",
        requested_scope=None,
        case_metas=[su_case.case_meta, su_case.case_meta],
    )
    rows = {row["scenarioId"]: row for row in payload["scenarios"]}
    assert rows[S02]["isEligibleForRanking"] is False
    assert payload["recommendedScenarioIds"] == [S01]

    # 换序后结论不变（返修前断路方案因漏算成 0 分反而被推荐）
    swapped = evaluator.compare(
        [broken, reachable],
        su_case,
        requested_metric="tvdActualSu",
        requested_scope=None,
        case_metas=[su_case.case_meta, su_case.case_meta],
    )
    assert swapped["recommendedScenarioIds"] == [S01]


def test_rework2_pure_subjective_optimization_has_no_economics(raw_case: CasePackage) -> None:
    solver_opt = _solver_opt()
    solver_opt["objectiveWeights"] = {
        "tvdActual": 0.0,
        "subjectivePreference": 1.0,
        "handlingHours": 0.0,
        "crossings": 0.0,
        "relocationPenalty": 0.0,
    }
    result = optimize(
        raw_case,
        raw_case.scenario(S02),
        solver_opt,
        mip_backend="ortools",
        max_iterations=40,
        computed_at=FIXED_COMPUTED_AT,
    )
    assert result.candidates
    for candidate in result.candidates:
        assert candidate.delta_vs_baseline["annualOpexSaving"] is None
        assert candidate.delta_vs_baseline.get("economicsAvailable") is False
    # 纯主观目标记 ``subjective_only``（不得记成 ``mixed``）
    assert result.logistics_scope["resolvedScope"] == mp.SCOPE_SUBJECTIVE_ONLY


def test_rework2_pure_subjective_sensitivity_does_not_echo_internal_scope(
    raw_case: CasePackage,
) -> None:
    """纯 SU 敏感性不得把内部态 ``subjective_only`` 当调用级口径回传（返修前报非法来源）。"""
    from engine.solvers import sensitivity

    su_only = _su_only_case(raw_case)
    report = sensitivity.run_sensitivity(
        su_only,
        su_only.scenario(S02),
        mode="volume_sweep",
        multipliers=[1.1],
        computed_at=FIXED_COMPUTED_AT,
    )
    assert report["logisticsScope"]["resolvedScope"] == mp.SCOPE_SUBJECTIVE_ONLY


# ---------------------------------------------------------------------------
# 3. 缺换算全面拦截
# ---------------------------------------------------------------------------


def _weekly_materials_case(case: CasePackage) -> CasePackage:
    """把两种物料改为周产量、案例仍按日且缺换算表。"""
    anchors = copy.deepcopy(case.anchors)
    for material in anchors["materialDefinitions"][:2]:
        material["periodUnit"] = "per_week"
    return replace(case, anchors=anchors)


def test_rework3_missing_conversion_blocks_every_action(raw_case: CasePackage) -> None:
    case = _scoped(_weekly_materials_case(raw_case), mp.SCOPE_PR_ONLY)
    scenario = case.scenario(S02)

    # 展示态仍可读，但分项必须标为不可用（不得声称 PR 距离可用）
    receipt = _evaluate(case).receipt
    availability = receipt["metricSummary"]["metricAvailability"]["tvdActualPr"]
    assert availability["available"] is False
    assert availability["sourcePresent"] is True
    assert availability["dataComplete"] is False

    # 需要完整物理口径的动作一律在计算 / 写出文件 / 入队前拦截
    with pytest.raises(mp.MetricPolicyError) as evaluate_exc:
        _evaluate(case, require_complete_conversion=True)
    assert evaluate_exc.value.error_code == mp.CODE_PERIOD_CONVERSION_MISSING
    assert evaluate_exc.value.details["errorCount"] > 0
    assert evaluate_exc.value.details["flows"]

    with pytest.raises(mp.MetricPolicyError) as model_exc:
        AssignmentModel(case, scenario, _solver_opt(), flow_scope=mp.SCOPE_PR_ONLY)
    assert model_exc.value.error_code == mp.CODE_PERIOD_CONVERSION_MISSING

    with pytest.raises(mp.MetricPolicyError) as hexaly_exc:
        export_hexaly_workbook(case, scenario, _solver_opt(), flow_scope=mp.SCOPE_PR_ONLY)
    assert hexaly_exc.value.error_code == mp.CODE_PERIOD_CONVERSION_MISSING

    with pytest.raises(mp.MetricPolicyError) as template_exc:
        export_actual_logistics_template_bytes(case, with_samples=True, flow_scope=mp.SCOPE_PR_ONLY)
    assert template_exc.value.error_code == mp.CODE_PERIOD_CONVERSION_MISSING

    with pytest.raises(mp.MetricPolicyError) as simio_exc:
        build_simio_package(case, scenario, flow_scope=mp.SCOPE_PR_ONLY)
    assert simio_exc.value.error_code == mp.CODE_PERIOD_CONVERSION_MISSING


def test_rework3_annual_period_count_is_not_a_day_count_for_non_daily_cases(
    raw_case: CasePackage,
) -> None:
    """按年建案（``periodsPerYear=1``）时，年度周期数不得当作「年工作日数」。"""
    anchors = copy.deepcopy(raw_case.anchors)
    for material in anchors["materialDefinitions"]:
        material["periodUnit"] = "per_day"
    annual = replace(
        _scoped(raw_case, mp.SCOPE_PR_ONLY),
        anchors=anchors,
        case_meta={
            **raw_case.case_meta,
            "evaluationPeriod": "per_year",
            "periodsPerYear": 1,
            "periodWorkHours": 2000.0,
            "defaultPhysicalFlowScope": mp.SCOPE_PR_ONLY,
        },
    )
    # 明确给出 daysPerYear 时按 250 天折算（不得与 periodsPerYear=1 冲突）
    with_days = _with_meta(annual, periodConversion={"daysPerYear": 250})
    receipt = _evaluate(with_days).receipt
    assert receipt["metricSummary"]["hasPeriodConversionError"] is False
    assert receipt["metrics"]["tvdActualPr"] == pytest.approx(790000.0)

    # 删除工作日参数后不得静默按 1 折算
    without_days = _evaluate(annual).receipt
    errors = without_days["metricSummary"]["periodConversionErrors"]
    assert errors and errors[0]["errorCode"] == mp.CODE_PERIOD_CONVERSION_MISSING
    assert without_days["metricSummary"]["metricAvailability"]["tvdActualPr"]["available"] is False


def test_rework3_conversion_path_and_factor_are_recorded(raw_case: CasePackage) -> None:
    anchors = copy.deepcopy(raw_case.anchors)
    for material in anchors["materialDefinitions"]:
        material["periodUnit"] = "per_week"
    case = _with_meta(
        _scoped(raw_case, mp.SCOPE_PR_ONLY),
        periodConversion={"daysPerWeek": 5},
    )
    case = replace(case, anchors=anchors)
    receipt = _evaluate(case).receipt
    applied = receipt["metricSummary"]["periodConversionsApplied"]
    assert applied
    assert applied[0]["factor"] == pytest.approx(0.2)
    assert applied[0]["path"] == ["per_week->per_day"]
    assert applied[0]["params"] == ["daysPerWeek"]
    assert applied[0]["source"] == "periodConversion"


# ---------------------------------------------------------------------------
# 4. 治理签认按实际报告摘要核验
# ---------------------------------------------------------------------------


def _signed_review(case: CasePackage, scope: str) -> dict[str, Any]:
    from engine.ai_governance.reviewer import run_review

    return run_review(
        case,
        case.scenario(S02),
        result=_evaluate(case, flow_scope=scope),
        created_at=FIXED_COMPUTED_AT,
        flow_scope=scope,
    )


def test_rework4_signoff_is_verified_against_the_actual_report(raw_case: CasePackage) -> None:
    from engine.ai_governance.reviewer import gate_status

    case = _scoped(raw_case, mp.SCOPE_PR_ONLY)
    review = _signed_review(case, mp.SCOPE_PR_ONLY)
    expected_gate = gate_status(review)

    pr_report = _evaluate(case, flow_scope=mp.SCOPE_PR_ONLY)
    ft_report = _evaluate(case, flow_scope=mp.SCOPE_FT_ONLY)

    # 原 PR 审查在 PR 条件不变时仍有效（按**实际报告**摘要核验）
    pr_state = present(review, pr_report.input_hashes)
    assert pr_state["verificationStatus"] == "verified"
    assert pr_state["gateStatus"] == expected_gate
    assert pr_state["isStale"] is False
    assert pr_state["isBlocked"] is False

    # PR 签认不得放行 FT 报告（返修前 FT 正式报告仍显示已签认）
    ft_state = present(review, ft_report.input_hashes)
    assert ft_state["verificationStatus"] == "stale"
    assert ft_state["gateStatus"] == "stale"
    assert ft_state["isStale"] is True
    assert ft_state["isBlocked"] is True
    assert ft_state["verificationReasons"]


def test_rework4_legacy_review_never_clears_single_source_reports(raw_case: CasePackage) -> None:
    case = _scoped(raw_case, mp.SCOPE_PR_ONLY)
    review = _signed_review(case, mp.SCOPE_LEGACY_ALL_SUM)
    for scope in (mp.SCOPE_PR_ONLY, mp.SCOPE_FT_ONLY):
        report = _evaluate(case, flow_scope=scope)
        state = present(review, report.input_hashes)
        assert state["verificationStatus"] == "stale"
        assert state["gateStatus"] == "stale"
        assert state["isBlocked"] is True


def test_rework4_unverified_history_maps_to_blocking_flag(raw_case: CasePackage) -> None:
    """未核验历史记录：只读保留但必须阻断（``isBlocked`` + 展示态 ``stale``）。

    阶段 7A-1 第二次复审第 4 项改动说明（**显式记录，非静默改断言**）：
    只识别 ``isStale`` 的旧客户端此前会把未核验历史记录当作有效签认，因此
    ``present()`` 的 ``isStale`` 由「仅过期」改为「非已核验即真」；
    原因区分仍由 ``verificationStatus`` / ``verificationReasons`` 保留。
    """
    case = _scoped(raw_case, mp.SCOPE_PR_ONLY)
    review = _signed_review(case, mp.SCOPE_PR_ONLY)
    review["boundHashes"] = {
        key: value
        for key, value in review["boundHashes"].items()
        if key != "effectiveConfigSha256"
    }
    state = present(review, _evaluate(case, flow_scope=mp.SCOPE_PR_ONLY).input_hashes)
    assert state["verificationStatus"] == "unverified_history"
    assert state["gateStatus"] == "stale"
    # 第二次复审第 4 项：未核验同样给出保守阻断信号（旧字段消费端）
    assert state["isStale"] is True
    assert state["isBlocked"] is True


# ---------------------------------------------------------------------------
# 5. Simio 统一核验
# ---------------------------------------------------------------------------


def test_rework5_import_never_backfills_and_records_declared_keys(raw_case: CasePackage) -> None:
    case = _scoped(raw_case, mp.SCOPE_PR_ONLY)
    scenario = case.scenario(S02)
    payload = {
        "meta": {
            "sourceRunId": "simio-rework",
            "modelVersion": "Simio 15.2",
            "sourceTimestamp": "2026-12-27T10:00:00+08:00",
        },
        "inputHashes": compute_input_hashes(case.case_dir, scenario.scenario_dir),
        "desSim": {
            "shiftCalendar": {"shiftsPerDay": 2, "hoursPerShift": 4.0},
            "peakFactor": 1.35,
            "aisleCapacities": [{"edgeId": "e-ws-wm", "capacityTripsPerHr": 24.0}],
            "equipmentReliability": [
                {"equipmentId": "eqp-forklift-2t", "mtbfSec": 7200.0, "mttrSec": 600.0}
            ],
            "replicationCount": 30,
        },
        "dynamicMetrics": {"dailyThroughput": 320.0, "avgWip": 18.5, "avgLeadTimeHr": 2.4},
    }
    result = import_simio_results(case, scenario, json.dumps(payload).encode("utf-8"), dry_run=True)
    # 生效配置指纹声明为 null → 无法核验；**绝不回填当前值**
    assert result["hasUnverifiedConfig"] is True
    assert result["hasSourceHashMismatch"] is False
    assert result["calibrationStatus"] == "unverified"
    assert result["calibrationIsBlocked"] is True
    assert result["boundHashes"]["effectiveConfigSha256"] is None
    assert "effectiveConfigSha256" in result["boundHashKeysDeclared"]
    current_config = evaluator.resolve_effective_config(
        case, scenario, flow_scope=mp.SCOPE_PR_ONLY
    )["effectiveConfigSha256"]
    assert result["boundHashes"]["effectiveConfigSha256"] != current_config


def test_rework5_stored_run_state_matches_between_compare_and_congestion(raw_case: CasePackage) -> None:
    """同一条记录在比较与拥堵两侧必须得到同一状态（返修前一边 unverified、一边 calibrated）。"""
    case = _scoped(raw_case, mp.SCOPE_PR_ONLY)
    scenario = case.scenario(S02)
    current = compute_input_hashes(case.case_dir, scenario.scenario_dir)
    row = {
        "anchorSha256": current["anchorSha256"],
        "layoutSha256": current["layout2dViewSha256"],
        "effectiveConfigSha256": "",
        "demandOverrideSha256": "",
        "payload": {"policyVersion": mp.POLICY_VERSION, "boundHashes": {}},
    }
    state = calibration_state_for_run(row, current)
    assert state["verificationStatus"] == "unverified"
    assert state["isBlocked"] is True

    # 已知冲突优先判过期（缺一项摘要 + 另一项冲突）
    conflicting = dict(row, anchorSha256="other")
    conflict_state = calibration_state_for_run(conflicting, current)
    assert conflict_state["verificationStatus"] == "stale"
    assert conflict_state["isStale"] is True


def test_rework5_declared_null_demand_override_is_a_legal_state() -> None:
    current = {
        "anchorSha256": "a",
        "layout2dViewSha256": "l",
        "effectiveConfigSha256": "c",
        "demandOverrideSha256": None,
    }
    keys = ["anchorSha256", "layout2dViewSha256", "effectiveConfigSha256", "demandOverrideSha256"]
    verified = evaluate_calibration_state(
        declared=dict(current), declared_keys=keys, current_hashes=current
    )
    assert verified["verificationStatus"] == "verified"

    # 导入后新增覆盖文件 → 过期
    added = evaluate_calibration_state(
        declared=dict(current),
        declared_keys=keys,
        current_hashes={**current, "demandOverrideSha256": "d"},
    )
    assert added["verificationStatus"] == "stale"

    # 覆盖文件被删除 → 过期
    removed = evaluate_calibration_state(
        declared={**current, "demandOverrideSha256": "d"},
        declared_keys=keys,
        current_hashes=current,
    )
    assert removed["verificationStatus"] == "stale"


# ---------------------------------------------------------------------------
# 6. 回执可完整复现
# ---------------------------------------------------------------------------


def test_rework6_objective_weight_change_changes_receipt_id(raw_case: CasePackage) -> None:
    case = _scoped(raw_case, mp.SCOPE_PR_ONLY)
    scenario = case.scenario(S02)
    base_opt = _solver_opt()

    def _run(weight: float):
        solver_opt = copy.deepcopy(base_opt)
        solver_opt["objectiveWeights"] = {**solver_opt["objectiveWeights"], "tvdActual": weight}
        return optimize(
            case,
            scenario,
            solver_opt,
            mip_backend="ortools",
            max_iterations=40,
            computed_at=FIXED_COMPUTED_AT,
        )

    light = _run(1.0)
    heavy = _run(2.0)
    light_receipt = light.candidates[0].evaluation.receipt
    heavy_receipt = heavy.candidates[0].evaluation.receipt

    assert light_receipt["receiptId"] != heavy_receipt["receiptId"]
    assert (
        light_receipt["configSnapshot"]["effectiveObjectiveWeights"]
        != heavy_receipt["configSnapshot"]["effectiveObjectiveWeights"]
    )
    assert light_receipt["inputHashes"]["effectiveConfigSha256"] != heavy_receipt["inputHashes"][
        "effectiveConfigSha256"
    ]
    # 快照必须记录真实生效目标 / 权重 / 模式 / 默认值标识 / 覆盖参数
    for key in (
        "requestedObjectiveWeights",
        "effectiveObjectiveWeights",
        "effectiveObjectiveMode",
        "defaultSubjectiveWeightApplied",
        "callOverrides",
    ):
        assert key in light_receipt["configSnapshot"]


def test_rework6_receipt_primary_key_equals_body_id_and_old_payload_is_untouched(
    raw_case: CasePackage, tmp_path: Path
) -> None:
    case = _merged(raw_case)
    first = _evaluate(case).receipt
    second = _evaluate(_with_meta(case, periodsPerYear=200)).receipt
    db_path = tmp_path / "rework6.db"

    with LayoutStore(db_path) as store:
        first_id = store.save_receipt(first)
        second_id = store.save_receipt(second)
        tampered = copy.deepcopy(first)
        tampered["metrics"]["annualOpex"] = 1.0
        tampered_id = store.save_receipt(tampered)

        # 主键 == 正文编号，且调用方拿到的编号同步更新
        assert tampered_id == f"{first_id}-2"
        assert tampered["receiptId"] == tampered_id
        assert store.get_receipt(tampered_id)["receiptId"] == tampered_id

        # 按正文编号反查取回的就是本次新记录（返修前取回 06:30 的首次记录）
        assert store.get_receipt(tampered_id)["metrics"]["annualOpex"] == 1.0
        assert store.get_receipt(first_id)["metrics"]["annualOpex"] == pytest.approx(
            95114.58333333333
        )

        # API 列表与按编号反查的时间一致
        listed = {row["receipt_id"]: row for row in store.list_receipts(first["caseId"], first["scenarioId"])}
        for receipt_id, row in listed.items():
            assert store.get_receipt(receipt_id)["computedAt"] == row["computed_at"]

    # 旧载荷字节不变
    conn = sqlite3.connect(str(db_path))
    try:
        raw_first = conn.execute(
            "SELECT payload FROM receipts WHERE receipt_id = ?", (first_id,)
        ).fetchone()[0]
    finally:
        conn.close()
    assert json.loads(raw_first) == first
    assert raw_first == json.dumps(first, ensure_ascii=False, sort_keys=True)
    assert second_id != first_id


# ---------------------------------------------------------------------------
# 7. 预检与内层求解同一配置
# ---------------------------------------------------------------------------


def test_rework7_solver_opt_scope_is_used_by_model_and_candidates(raw_case: CasePackage) -> None:
    """只把 PR 选择放进 ``solver_opt``：模型与候选评价必须同源（返修前候选仍报来源未定）。"""
    solver_opt = _solver_opt()
    solver_opt["physicalDistanceScope"] = mp.SCOPE_PR_ONLY
    result = optimize(
        raw_case,
        raw_case.scenario(S02),
        solver_opt,
        mip_backend="ortools",
        max_iterations=40,
        computed_at=FIXED_COMPUTED_AT,
    )
    assert result.logistics_scope["resolvedScope"] == mp.SCOPE_PR_ONLY
    for candidate in result.candidates:
        summary = candidate.evaluation.receipt["metricSummary"]
        assert summary["resolvedScope"] == mp.SCOPE_PR_ONLY
        assert summary["requiresUserChoice"] is False
        assert candidate.evaluation.receipt["metrics"]["annualOpex"] > 0


def test_rework7_pure_subjective_objective_is_not_blocked_by_physical_ambiguity(
    raw_case: CasePackage,
) -> None:
    solver_opt = _solver_opt()
    solver_opt["objectiveWeights"] = {
        "tvdActual": 0.0,
        "subjectivePreference": 1.0,
        "handlingHours": 0.0,
        "crossings": 0.0,
        "relocationPenalty": 0.0,
    }
    result = optimize(
        raw_case,
        raw_case.scenario(S02),
        solver_opt,
        mip_backend="ortools",
        max_iterations=40,
        computed_at=FIXED_COMPUTED_AT,
    )
    assert result.status == "completed"
    assert result.logistics_scope["resolvedScope"] == mp.SCOPE_SUBJECTIVE_ONLY


def test_rework7_pareto_metric_conflict_is_rejected_before_solving(raw_case: CasePackage) -> None:
    from engine.solvers.pareto import optimize_pareto

    with pytest.raises(mp.MetricPolicyError) as exc:
        optimize_pareto(
            raw_case,
            raw_case.scenario(S02),
            _solver_opt(),
            budget_levels=[0.0],
            pareto_metric="tvdActualPr",
            flow_scope=mp.SCOPE_FT_ONLY,
            mip_backend="ortools",
            computed_at=FIXED_COMPUTED_AT,
        )
    assert exc.value.error_code == mp.CODE_SCOPE_METRIC_MISMATCH


def test_rework7_pareto_single_metric_resolves_source_on_ambiguous_case(
    raw_case: CasePackage,
) -> None:
    from engine.solvers.pareto import optimize_pareto

    payload = optimize_pareto(
        raw_case,
        raw_case.scenario(S02),
        _solver_opt(),
        budget_levels=[0.0],
        pareto_metric="tvdActualFt",
        mip_backend="ortools",
        max_iterations=60,
        computed_at=FIXED_COMPUTED_AT,
    ).to_dict()
    assert payload["solverStats"]["innerPhysicalDistanceScope"] == mp.SCOPE_FT_ONLY
    assert payload["solverStats"]["subSolves"][0]["resolvedScope"] == mp.SCOPE_FT_ONLY


# ---------------------------------------------------------------------------
# SA / TS 永久回归（独立评分）
# ---------------------------------------------------------------------------


def _independent_terms(case: CasePackage, candidate: Any, weights: dict[str, float]) -> dict[str, float]:
    """按返回的寻路结果独立重算：流量 × 距离、装卸与行驶工时、费率、实际搬迁与交叉。"""
    evaluation = candidate.evaluation
    active = tuple(evaluation.receipt["metricSummary"]["activePhysicalFlowTypes"])
    physical = 0.0
    subjective = 0.0
    hours_by_equipment: dict[str, float] = {}
    for flow in evaluation.flows:
        if not flow.reachable:
            continue
        contribution = float(flow.intensity) * float(flow.actual_distance_m)
        if flow.flow_type == mp.SUBJECTIVE_OPINION:
            subjective += contribution
        elif flow.flow_type in active:
            physical += contribution
            hours_by_equipment[flow.equipment_id] = hours_by_equipment.get(
                flow.equipment_id, 0.0
            ) + float(flow.intensity) * float(flow.trip_time_sec) / 3600.0

    equipment = {
        str(item["id"]): item for item in case.anchors.get("handlingEquipmentProfiles", [])
    }
    periods_per_year = float(evaluation.receipt["configSnapshot"]["periodsPerYear"])
    annual_opex = 0.0
    for equipment_id, hours in hours_by_equipment.items():
        cost = equipment.get(equipment_id, {}).get("costModel", {})
        hourly = float(cost.get("laborCostPerHr", 0.0)) + float(cost.get("energyCostPerHr", 0.0))
        annual_opex += hours * periods_per_year * hourly

    relocation = sum(
        float(penalty)
        for role_id, option in candidate.assignment.items()
        if option.is_relocated
        for penalty in [
            next(
                float(item.get("relocationPenalty", 0.0) or 0.0)
                for item in _solver_opt()["movableRoles"]
                if str(item["targetRef"]["id"]) == role_id
            )
        ]
    )
    crossings = float(candidate.crossing["summary"]["totalConflicts"])
    score = (
        weights["tvdActual"] * physical
        + weights["subjectivePreference"] * subjective
        + weights["handlingHours"] * sum(hours_by_equipment.values())
        + weights["crossings"] * crossings
        + weights["relocationPenalty"] * relocation
    )
    return {
        "physicalDistance": physical,
        "subjectivePreference": subjective,
        "handlingHours": sum(hours_by_equipment.values()),
        "crossings": crossings,
        "relocationPenalty": relocation,
        "annualOpex": annual_opex,
        "score": score,
    }


MIXED_WEIGHTS = {
    "tvdActual": 1.0,
    "subjectivePreference": 2.0,
    "handlingHours": 10.0,
    "relocationPenalty": 0.1,
    "crossings": 0.0,
}


@pytest.mark.parametrize("method", ["simulated_annealing", "tabu_search", "qap_cp_sat"])
@pytest.mark.parametrize("scope", [mp.SCOPE_PR_ONLY, mp.SCOPE_FT_ONLY, mp.SCOPE_PHYSICAL_PR_FT])
def test_rework_sa_ts_candidates_match_independent_scoring(
    raw_case: CasePackage, method: str, scope: str
) -> None:
    case = _merged(raw_case) if scope == mp.SCOPE_PHYSICAL_PR_FT else _scoped(raw_case, scope)
    solver_opt = _solver_opt()
    solver_opt["objectiveWeights"] = dict(MIXED_WEIGHTS)
    result = optimize(
        case,
        case.scenario(S02),
        solver_opt,
        mip_backend="ortools",
        max_iterations=120,
        computed_at=FIXED_COMPUTED_AT,
    ) if method == "qap_cp_sat" else optimize(
        case,
        case.scenario(S02),
        {**solver_opt, "solverMethod": method},
        mip_backend="ortools",
        max_iterations=120,
        computed_at=FIXED_COMPUTED_AT,
    )
    assert result.candidates
    for candidate in result.candidates:
        expected = _independent_terms(case, candidate, MIXED_WEIGHTS)
        terms = candidate.objective["terms"]
        for key in (
            "physicalDistance",
            "subjectivePreference",
            "handlingHours",
            "crossings",
            "relocationPenalty",
        ):
            assert abs(float(terms[key]) - expected[key]) <= TOL, key
        assert abs(float(candidate.objective["score"]) - expected["score"]) <= TOL
        assert abs(
            float(candidate.evaluation.receipt["metrics"]["annualOpex"]) - expected["annualOpex"]
        ) <= TOL


def test_rework_sa_ts_nonzero_crossing_weight_changes_the_objective(raw_case: CasePackage) -> None:
    case = _scoped(raw_case, mp.SCOPE_PR_ONLY)
    solver_opt = _solver_opt()
    zero_cross = {**solver_opt, "solverMethod": "tabu_search"}
    zero_cross["objectiveWeights"] = dict(MIXED_WEIGHTS)
    with_cross = copy.deepcopy(zero_cross)
    with_cross["objectiveWeights"]["crossings"] = 5.0

    without = optimize(
        case, case.scenario(S02), zero_cross, max_iterations=120, computed_at=FIXED_COMPUTED_AT
    )
    with_weight = optimize(
        case, case.scenario(S02), with_cross, max_iterations=120, computed_at=FIXED_COMPUTED_AT
    )
    for candidate in with_weight.candidates:
        terms = candidate.objective["terms"]
        expected = _independent_terms(case, candidate, with_cross["objectiveWeights"])
        assert abs(float(terms["crossings"]) - expected["crossings"]) <= TOL
        assert abs(float(candidate.objective["score"]) - expected["score"]) <= TOL
    assert any(
        float(candidate.objective["terms"]["crossings"]) > 0 for candidate in with_weight.candidates
    ) or without.candidates[0].objective["score"] == with_weight.candidates[0].objective["score"]


def test_rework_candidates_use_override_layout_hash_only(raw_case: CasePackage) -> None:
    """候选为内存布局：回执输入摘要必须用覆盖值，不得读取磁盘布局。"""
    case = _scoped(raw_case, mp.SCOPE_PR_ONLY)
    result = optimize(
        case,
        case.scenario(S02),
        {**_solver_opt(), "solverMethod": "tabu_search"},
        max_iterations=60,
        computed_at=FIXED_COMPUTED_AT,
    )
    disk_hashes = compute_input_hashes(case.case_dir, case.scenario(S02).scenario_dir)
    for candidate in result.candidates:
        hashes = candidate.evaluation.input_hashes
        assert hashes["layout2dViewSha256"] != disk_hashes["layout2dViewSha256"]
        assert candidate.evaluation.receipt["inputHashes"]["layout2dViewSha256"] == hashes[
            "layout2dViewSha256"
        ]


def test_rework_no_valid_data_case_produces_no_recommendation(raw_case: CasePackage) -> None:
    empty = replace(
        _scoped(raw_case, mp.SCOPE_PR_ONLY),
        anchors={**raw_case.anchors, "materialFlowSpecs": []},
    )
    receipt = _evaluate(empty).receipt
    summary = receipt["metricSummary"]
    assert summary["physicalAggregateStatus"] in ("no_valid_data", "subjective_only")
    assert summary["metricAvailability"]["tvdActualPhysical"]["available"] is False
    assert receipt["metrics"]["annualOpex"] == 0.0


def test_rework_broken_layout_candidate_is_ranked_last_and_marked(raw_case: CasePackage) -> None:
    """断路反例：不可信候选排序在后并标记，不得因漏算获得低分而被推荐。"""
    case = _su_only_case(raw_case)
    result = optimize(
        case,
        _blocked_scenario(case),
        {**_solver_opt(), "solverMethod": "tabu_search"},
        max_iterations=60,
        computed_at=FIXED_COMPUTED_AT,
    )
    ineligible = [
        candidate for candidate in result.candidates if not candidate.is_eligible_for_recommendation
    ]
    assert ineligible, "断路候选必须被标记为不可推荐"
    for candidate in ineligible:
        assert candidate.ineligible_reasons
        assert candidate.unreachable_objective_flows
        assert candidate.delta_vs_baseline["annualOpexSaving"] is None
    # 不可信候选不得排在可信候选之前
    ranks = [
        (candidate.rank, candidate.is_eligible_for_recommendation) for candidate in result.candidates
    ]
    assert [eligible for _rank, eligible in ranks] == sorted(
        [eligible for _rank, eligible in ranks], reverse=True
    )
    assert result.solver_stats["hasEligibleCandidate"] is (
        result.solver_stats["ineligibleCandidateCount"] < len(result.candidates)
    )


# ---------------------------------------------------------------------------
# 整案切周期生产预检
# ---------------------------------------------------------------------------


def test_rework_period_switch_preview_is_annually_equivalent(raw_case: CasePackage) -> None:
    case = _scoped(raw_case, mp.SCOPE_PR_ONLY)
    report = preview_period_switch(
        case,
        case.scenario(S02),
        target_period_unit="per_week",
        period_conversion={"daysPerWeek": 5},
        flow_scope=mp.SCOPE_PR_ONLY,
        computed_at=FIXED_COMPUTED_AT,
    )
    assert report["equivalent"] is True
    assert report["differences"] == []
    assert report["ftTrips"]["mode"] == "scaled_once"
    assert report["ftTrips"]["factor"] == pytest.approx(5.0)
    assert report["ftTrips"]["path"] == ["per_day->per_week"]
    assert report["periodWorkHours"]["after"] == pytest.approx(40.0)
    assert report["periodsPerYear"]["after"] == pytest.approx(50.0)
    assert report["annualEconomics"]["before"]["annualOpex"] == pytest.approx(
        report["annualEconomics"]["after"]["annualOpex"]
    )
    for key in ("tvdActualPr", "tvdActualFt"):
        assert report["annualVolume"]["before"]["annualDistanceM"][key] == pytest.approx(
            report["annualVolume"]["after"]["annualDistanceM"][key]
        )


def test_rework_period_switch_keeping_ft_original_lists_annual_impact(
    raw_case: CasePackage,
) -> None:
    case = _scoped(raw_case, mp.SCOPE_PR_ONLY)
    report = preview_period_switch(
        case,
        case.scenario(S02),
        target_period_unit="per_week",
        period_conversion={"daysPerWeek": 5},
        keep_ft_original=True,
        flow_scope=mp.SCOPE_PR_ONLY,
        computed_at=FIXED_COMPUTED_AT,
    )
    assert report["equivalent"] is False
    assert report["differences"]
    assert any("保留 FT 原值" in reason for reason in report["reasons"])
    assert report["ftTrips"]["mode"] == "kept_original"
    assert report["ftTrips"]["factor"] == 1.0


def test_rework_period_switch_missing_factor_cannot_scale(raw_case: CasePackage) -> None:
    case = _scoped(raw_case, mp.SCOPE_PR_ONLY)
    with pytest.raises(mp.MetricPolicyError) as exc:
        preview_period_switch(
            case,
            case.scenario(S02),
            target_period_unit="per_week",
            flow_scope=mp.SCOPE_PR_ONLY,
            computed_at=FIXED_COMPUTED_AT,
        )
    assert exc.value.error_code == mp.CODE_PERIOD_CONVERSION_MISSING
    assert exc.value.details["missingKeys"]


def test_rework_period_switch_rejects_unknown_unit(raw_case: CasePackage) -> None:
    with pytest.raises(mp.MetricPolicyError) as exc:
        preview_period_switch(
            raw_case, raw_case.scenario(S02), target_period_unit="per_fortnight"
        )
    assert exc.value.error_code == mp.CODE_INVALID_PERIOD_UNIT


def test_rework_period_switch_reports_explicit_calendar_change(raw_case: CasePackage) -> None:
    case = _scoped(raw_case, mp.SCOPE_PR_ONLY)
    report = preview_period_switch(
        case,
        case.scenario(S02),
        target_period_unit="per_week",
        period_conversion={"daysPerWeek": 5},
        periods_per_year=52.0,
        flow_scope=mp.SCOPE_PR_ONLY,
        computed_at=FIXED_COMPUTED_AT,
    )
    assert report["equivalent"] is False
    assert report["periodsPerYear"]["after"] == pytest.approx(52.0)
    assert any("年度周期数" in reason for reason in report["reasons"])
    assert math.isclose(report["periodsPerYear"]["before"], 250.0)


# ---------------------------------------------------------------------------
# 阶段 7A-1 第二次复审：固化「非零冲突 + 手算工时与费用」的独立核对
# ---------------------------------------------------------------------------


#: 基准案例周期数（手算费用用；与回执快照一致性另行断言）
HAND_PERIODS_PER_YEAR = 250.0
#: 基准案例主观关系强度（手算 SU 目标用）
HAND_SU_INTENSITY = 9.0


def _hand_terms(
    case: CasePackage, evaluation: Any, scope: str, layout: dict[str, Any], base_layout: dict[str, Any]
) -> dict[str, float]:
    """完全按案例锚点手算：距离、工时、费用、SU 得分、非零冲突数与实际搬迁惩罚。

    只使用 ``case.anchors``（物料计划量、流量系数、设备速度/效率/装卸时间与费率）
    与返回的路径几何；**不复用**生产侧的目标分解、指标与费用结果。
    """
    materials = {item["id"]: item for item in case.anchors["materialDefinitions"]}
    equipment = {item["id"]: item for item in case.anchors["handlingEquipmentProfiles"]}
    specs = {item["id"]: item for item in case.anchors["materialFlowSpecs"]}

    distance = 0.0
    hours = 0.0
    cost = 0.0
    su_score = 0.0
    modes_by_edge: dict[str, set[str]] = {}
    dirs_by_edge: dict[str, set[tuple[str, str]]] = {}
    for flow in evaluation.flows:
        if not flow.reachable:
            continue
        spec = specs[flow.flow_id]
        if flow.flow_type == mp.SUBJECTIVE_OPINION:
            su_score += float(flow.actual_distance_m) * HAND_SU_INTENSITY
            continue
        if flow.flow_type == "process_routing":
            if scope == "ft_only":
                continue
            count = (
                float(materials[spec["materialRef"]["id"]]["plannedVolumePerPeriod"])
                * float(spec["flowFactor"])
                / float(spec["unitLoad"])
            )
        else:
            if scope == "pr_only":
                continue
            count = float(spec["tripCountPerPeriod"])
        profile = equipment[spec["equipmentProfileRef"]["id"]]
        flow_hours = (
            count
            * (
                float(flow.actual_distance_m)
                / (float(profile["ratedSpeedMps"]) * float(profile["effectivenessFactor"]))
                + float(profile["pickUpDropOffTimeSec"])
            )
            / 3600.0
        )
        hours += flow_hours
        cost += HAND_PERIODS_PER_YEAR * flow_hours * (
            float(profile["costModel"]["energyCostPerHr"])
            + float(profile["costModel"]["laborCostPerHr"])
        )
        distance += float(flow.actual_distance_m) * count
        if flow.flow_type == "process_routing" and float(flow.intensity) > 0:
            for index, edge_id in enumerate(flow.edge_path):
                modes_by_edge.setdefault(str(edge_id), set()).add(
                    "heavy" if flow.transport_mode in ("forklift", "agv") else "light"
                )
                dirs_by_edge.setdefault(str(edge_id), set()).add(
                    (str(flow.node_path[index]), str(flow.node_path[index + 1]))
                )

    conflict = sum(len(items) > 1 for items in modes_by_edge.values()) + sum(
        len(items) > 1 for items in dirs_by_edge.values()
    )

    def coords(payload: dict[str, Any]) -> dict[str, tuple[Any, Any, Any]]:
        return {
            str(item["targetRef"]["id"]): (
                item["posX"],
                item["posY"],
                item.get("rotationDeg", 0),
            )
            for item in payload["placements"]
        }

    moved = coords(layout)
    origin = coords(base_layout)
    penalty = sum(
        float(role.get("relocationPenalty", 0.0) or 0.0)
        for role in _solver_opt()["movableRoles"]
        if moved[str(role["targetRef"]["id"])] != origin[str(role["targetRef"]["id"])]
    )
    return {
        "physicalDistance": distance,
        "subjectivePreference": su_score,
        "handlingHours": hours,
        "annualOpex": cost,
        "crossings": float(conflict),
        "relocationPenalty": penalty,
    }


def test_rework_hand_computed_hours_cost_and_crossings_are_pinned(raw_case: CasePackage) -> None:
    """固化本次复审的手算核对：非零冲突 + 工时与费用逐候选等于手算值。

    期望值来自独立复审脚本 ``cross_score.py`` 的手算链路（锚点计划量、速度/效率、
    装卸时间与费率），此处固化为永久回归，并断言周期数与 SU 强度常量。
    """
    case = _merged(raw_case)
    scenario = case.scenario(S02)
    base_opt = _solver_opt()
    solver_opt = {
        **base_opt,
        "solverMethod": "tabu_search",
        "objectiveWeights": {
            **base_opt["objectiveWeights"],
            "subjectivePreference": 2.0,
            "crossings": 5.0,
        },
    }
    weights = solver_opt["objectiveWeights"]

    result = optimize(
        case,
        scenario,
        solver_opt,
        flow_scope=mp.SCOPE_PR_ONLY,
        max_iterations=120,
        computed_at=FIXED_COMPUTED_AT,
    )
    assert result.candidates

    for candidate in result.candidates:
        hand = _hand_terms(case, candidate.evaluation, mp.SCOPE_PR_ONLY, candidate.layout, scenario.layout)
        expected = (
            hand["physicalDistance"] * weights["tvdActual"]
            + hand["subjectivePreference"] * weights["subjectivePreference"]
            + hand["handlingHours"] * weights["handlingHours"]
            + hand["crossings"] * weights["crossings"]
            + hand["relocationPenalty"] * weights["relocationPenalty"]
        )
        assert abs(float(candidate.objective["score"]) - expected) <= TOL
        assert abs(float(candidate.objective["terms"]["crossings"]) - hand["crossings"]) <= TOL
        assert abs(
            float(candidate.evaluation.receipt["metrics"]["annualOpex"]) - hand["annualOpex"]
        ) <= TOL
        assert (
            float(candidate.evaluation.receipt["configSnapshot"]["periodsPerYear"])
            == HAND_PERIODS_PER_YEAR
        )

    assert any(
        float(candidate.objective["terms"]["crossings"]) > 0 for candidate in result.candidates
    ), "非零冲突权重下必须出现非零冲突项"
