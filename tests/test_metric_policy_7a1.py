"""阶段 7A-1 专项（一）：口径策略模块 ``engine.solvers.metric_policy`` 验收测试。

覆盖范围（策略层）：
- AC-01 纯 FT 排名；AC-02 纯 SU 排名与主观目标缺省权重；
- AC-03 PR/FT 重叠未确认的阻断、分列与显式单源；AC-04 无有效数据；
- AC-05 并列最优与容差；AC-06 五种周期单位与跨周期换算；
- AC-11 排名资格门禁与跨口径不可比；AC-12 目标分解、Pareto 指标与内层透传配置。

引擎 / 存储 / 外围联动（AC-08、AC-09、AC-10、AC-13）见
``tests/test_reproducibility_7a1.py``。

实现说明：``resolve_ranking_policy`` 只读取 ``result.receipt['metricSummary']``、
``result.receipt['metrics']``、``result.violations`` 与 ``result.scenario_id``，
因此本文件用**纯内存桩结果**精确构造各口径组合：零写盘、不连接真实
``output/layout.db``、不触碰任何冻结资产。
"""

from __future__ import annotations

from typing import Any

import pytest

from engine.solvers import metric_policy as mp

# ---------------------------------------------------------------------------
# 内存桩（仅提供排名策略实际读取的字段）
# ---------------------------------------------------------------------------


class _Violation:
    def __init__(self, severity: str) -> None:
        self.severity = severity


class _StubResult:
    def __init__(
        self,
        scenario_id: str,
        *,
        metrics: dict[str, Any],
        metric_summary: dict[str, Any],
        config_snapshot: dict[str, Any] | None = None,
        violations: tuple[str, ...] = (),
    ) -> None:
        self.scenario_id = scenario_id
        self.receipt = {
            "scenarioId": scenario_id,
            "metrics": dict(metrics),
            "metricSummary": dict(metric_summary),
            "configSnapshot": dict(config_snapshot or {}),
        }
        self.violations = [_Violation(severity) for severity in violations]


def _availability(*, unavailable: dict[str, str] | None = None) -> dict[str, dict[str, Any]]:
    keys = (
        "tvdActualPr",
        "tvdActualFt",
        "tvdActualSu",
        "tvdActualPhysical",
        "handlingHoursByEquipment",
        "requiredFleetByEquipment",
        "annualOpex",
    )
    unavailable = unavailable or {}
    return {key: {"available": key not in unavailable, "reason": unavailable.get(key)} for key in keys}


def _summary(
    *,
    resolved_scope: str | None,
    physical_aggregate_status: str = "ok",
    requires_user_choice: bool = False,
    is_legacy_replay: bool = False,
    has_period_conversion_error: bool = False,
    unreachable: tuple[str, ...] = (),
    unavailable: dict[str, str] | None = None,
) -> dict[str, Any]:
    return {
        "policyVersion": mp.POLICY_VERSION,
        "resolvedScope": resolved_scope,
        "physicalAggregateStatus": physical_aggregate_status,
        "requiresUserChoice": requires_user_choice,
        "isLegacyReplay": is_legacy_replay,
        "hasPeriodConversionError": has_period_conversion_error,
        "unreachableInActiveScope": list(unreachable),
        "metricAvailability": _availability(unavailable=unavailable),
    }


def _meta(period: str = "per_day", default_ranking_metric: str = "auto") -> dict[str, Any]:
    return {"evaluationPeriod": period, "defaultRankingMetric": default_ranking_metric}


def _metrics(pr: float = 0.0, ft: float = 0.0, su: float = 0.0) -> dict[str, float]:
    return {"tvdActualPr": pr, "tvdActualFt": ft, "tvdActualSu": su}


#: 有效正向需求的三类流线记录（强度口径与评价一致：只认 > 0 的正向需求）
PR_FT_SU_FLOWS: list[dict[str, Any]] = [
    {"flowType": "process_routing", "intensity": 10.0},
    {"flowType": "from_to_trip", "intensity": 5.0},
    {"flowType": "subjective_opinion", "intensity": 3.0},
]
FT_ONLY_FLOWS: list[dict[str, Any]] = [{"flowType": "from_to_trip", "intensity": 5.0}]
SU_ONLY_FLOWS: list[dict[str, Any]] = [{"flowType": "subjective_opinion", "intensity": 3.0}]
#: 仅含不产生正向得分的 X 级意见
X_ONLY_FLOWS: list[dict[str, Any]] = [{"flowType": "subjective_opinion", "intensity": 0.0}]


# ---------------------------------------------------------------------------
# 策略常量与周期元数据（AC-06 前置）
# ---------------------------------------------------------------------------


def test_policy_version_and_period_meta_cover_five_units() -> None:
    assert mp.POLICY_VERSION == "7a.1"
    assert set(mp.PERIOD_META) == {"per_shift", "per_day", "per_week", "per_month", "per_year"}
    for meta in mp.PERIOD_META.values():
        assert meta["name"] and meta["distanceUnit"] and meta["tripUnit"] and meta["hoursUnit"]
    assert mp.metric_unit_for("tvdActualPr", "per_week") == mp.PERIOD_META["per_week"]["distanceUnit"]
    assert mp.metric_unit_for("tvdActualSu", "per_day") == mp.SUBJECTIVE_UNIT
    assert mp.PARETO_METRICS == mp.RANKING_METRICS + ("objectiveScore",)
    assert mp.TIE_TOLERANCE == 1e-6


# ---------------------------------------------------------------------------
# AC-01 纯 FT
# ---------------------------------------------------------------------------


def _ft_result(scenario_id: str, ft: float, pr: float = 0.0) -> _StubResult:
    return _StubResult(
        scenario_id,
        metrics=_metrics(pr=pr, ft=ft),
        metric_summary=_summary(resolved_scope=mp.SCOPE_FT_ONLY),
    )


def test_ac01_pure_ft_ranks_by_tvd_actual_ft_and_ignores_pr_zeros() -> None:
    a = _ft_result("A", 1200.0, pr=0.0)
    b = _ft_result("B", 800.0, pr=0.0)
    policy = mp.resolve_ranking_policy([a, b], [_meta(), _meta()])

    assert policy["activeMetricKey"] == "tvdActualFt"
    assert policy["comparabilityStatus"] == "comparable"
    assert set(policy["recommendedScenarioIds"]) == {"B"}
    assert policy["isTie"] is False
    assert all(item["isEligibleForRanking"] for item in policy["eligibility"].values())
    # PR 零值不参与排名，也不产生「PR 更优」的假象
    assert policy["compareRankPctByMetric"]["tvdActualFt"]["B"] == 100.0
    assert policy["compareRankPctByMetric"]["tvdActualFt"]["A"] == pytest.approx(800.0 / 1200.0 * 100.0)

    # 输入顺序不影响推荐集合与活动指标
    reversed_policy = mp.resolve_ranking_policy([b, a], [_meta(), _meta()])
    assert reversed_policy["activeMetricKey"] == "tvdActualFt"
    assert set(reversed_policy["recommendedScenarioIds"]) == {"B"}
    assert reversed_policy["isTie"] is False


# ---------------------------------------------------------------------------
# AC-02 纯 SU
# ---------------------------------------------------------------------------


def _su_result(scenario_id: str, su: float) -> _StubResult:
    return _StubResult(
        scenario_id,
        metrics=_metrics(su=su),
        metric_summary=_summary(
            resolved_scope=mp.SCOPE_SUBJECTIVE_ONLY,
            physical_aggregate_status="subjective_only",
            unavailable={
                "handlingHoursByEquipment": "暂无物理搬运需求。",
                "requiredFleetByEquipment": "暂无物理搬运需求。",
                "annualOpex": "暂无物理搬运需求。",
            },
        ),
    )


def test_ac02_pure_subjective_ranks_by_su_with_zero_physical() -> None:
    a = _su_result("A", 420.0)
    b = _su_result("B", 260.0)
    policy = mp.resolve_ranking_policy([a, b], [_meta(), _meta()])

    assert policy["activeMetricKey"] == "tvdActualSu"
    assert set(policy["recommendedScenarioIds"]) == {"B"}
    assert policy["isTie"] is False
    for result in (a, b):
        assert result.receipt["metrics"]["tvdActualPr"] == 0.0
        assert result.receipt["metrics"]["tvdActualFt"] == 0.0


def test_ac02_subjective_only_objective_uses_default_weight() -> None:
    policy = mp.resolve_objective_policy(
        resolved_scope=mp.SCOPE_SUBJECTIVE_ONLY,
        active_physical_flow_types=(),
        requested_weights={"tvdActual": 1.0, "handlingHours": 1.0, "crossings": 1.0},
        subjective_available=True,
    )
    assert policy.mode == mp.OBJECTIVE_MODE_SUBJECTIVE_ONLY
    assert policy.subjective_weight == mp.DEFAULT_SUBJECTIVE_WEIGHT == 1.0
    assert policy.default_subjective_weight_applied is True
    assert policy.physical_weight == 0.0
    assert policy.handling_hours_weight == 0.0
    assert policy.crossings_weight == 0.0

    # 用户显式设置正值时尊重用户值
    explicit = mp.resolve_objective_policy(
        resolved_scope=mp.SCOPE_SUBJECTIVE_ONLY,
        active_physical_flow_types=(),
        requested_weights={"subjectivePreference": 2.5},
        subjective_available=True,
    )
    assert explicit.subjective_weight == 2.5
    assert explicit.default_subjective_weight_applied is False


def test_ac02_x_only_opinion_never_creates_valid_objective() -> None:
    policy = mp.resolve_objective_policy(
        resolved_scope=None,
        active_physical_flow_types=(),
        requested_weights={"tvdActual": 1.0, "subjectivePreference": 1.0},
        subjective_available=False,
    )
    assert policy.mode == mp.OBJECTIVE_MODE_NO_VALID_DATA
    assert policy.physical_weight == 0.0
    assert policy.subjective_weight == 0.0
    assert policy.handling_hours_weight == 0.0
    assert policy.crossings_weight == 0.0


# ---------------------------------------------------------------------------
# AC-03 PR + FT 同时有效
# ---------------------------------------------------------------------------


def test_ac03_sources_are_ambiguous_until_overlap_confirmed() -> None:
    sources = mp.resolve_effective_logistics_sources(PR_FT_SU_FLOWS, {})
    assert sources.status == mp.STATUS_AMBIGUOUS_PR_FT
    assert sources.resolved_scope is None
    assert sources.requires_user_choice is True
    assert sources.reason_code == "PR_FT_OVERLAP_UNCONFIRMED"
    assert sources.active_physical_flow_types == ()
    assert sources.has_physical is False


def test_ac03_unselected_source_actions_raise_ambiguous_code() -> None:
    with pytest.raises(mp.MetricPolicyError) as excinfo:
        mp.resolve_effective_logistics_sources(PR_FT_SU_FLOWS, {}, require_resolved_physical=True)
    assert excinfo.value.error_code == mp.CODE_AMBIGUOUS_PR_FT_OVERLAP


def test_ac03_forced_merge_without_confirmation_raises_conflict_code() -> None:
    with pytest.raises(mp.MetricPolicyError) as excinfo:
        mp.resolve_effective_logistics_sources(PR_FT_SU_FLOWS, {}, request_scope="physical_pr_ft")
    assert excinfo.value.error_code == mp.CODE_SCOPE_CONFLICT_PR_FT_OVERLAP

    with pytest.raises(mp.MetricPolicyError) as metric_exc:
        mp.resolve_effective_logistics_sources(PR_FT_SU_FLOWS, {}, ranking_metric="tvdActualPhysical")
    assert metric_exc.value.error_code == mp.CODE_SCOPE_CONFLICT_PR_FT_OVERLAP


def test_ac03_explicit_single_source_is_allowed_and_call_level_wins() -> None:
    pr_only = mp.resolve_effective_logistics_sources(PR_FT_SU_FLOWS, {}, request_scope="pr_only")
    assert pr_only.status == mp.STATUS_OK
    assert pr_only.resolved_scope == mp.SCOPE_PR_ONLY
    assert pr_only.active_physical_flow_types == ("process_routing",)
    assert pr_only.requires_user_choice is False

    # 调用级 > 情景级 > 案例级
    call_wins = mp.resolve_effective_logistics_sources(
        PR_FT_SU_FLOWS, {"defaultPhysicalFlowScope": "ft_only"}, scenario_scope="ft_only", request_scope="pr_only"
    )
    assert call_wins.resolved_scope == mp.SCOPE_PR_ONLY
    assert call_wins.requested_scopes["case"] == "ft_only"
    assert call_wins.requested_scopes["scenario"] == "ft_only"
    assert call_wins.requested_scopes["request"] == "pr_only"


def test_ac03_confirmed_disjoint_allows_merged_physical_scope() -> None:
    sources = mp.resolve_effective_logistics_sources(
        PR_FT_SU_FLOWS, {"prFtOverlapStatus": "disjoint_confirmed"}
    )
    assert sources.status == mp.STATUS_OK
    assert sources.resolved_scope == mp.SCOPE_PHYSICAL_PR_FT
    assert sources.active_physical_flow_types == mp.PHYSICAL_FLOW_TYPES
    assert sources.requires_user_choice is False


def test_ac03_metric_and_source_mismatch_is_blocked() -> None:
    with pytest.raises(mp.MetricPolicyError) as excinfo:
        mp.resolve_effective_logistics_sources(
            PR_FT_SU_FLOWS, {}, request_scope="ft_only", ranking_metric="tvdActualPr"
        )
    assert excinfo.value.error_code == mp.CODE_SCOPE_METRIC_MISMATCH


def test_ac03_explicit_legacy_replay_is_marked() -> None:
    sources = mp.resolve_effective_logistics_sources(PR_FT_SU_FLOWS, {}, request_scope="legacy_all_sum")
    assert sources.is_legacy_replay is True
    assert sources.resolved_scope == mp.SCOPE_LEGACY_ALL_SUM
    assert sources.requires_user_choice is False
    assert sources.reason_code == "LEGACY_REPLAY"


def test_ac03_ambiguous_results_are_listed_without_recommendation() -> None:
    a = _StubResult(
        "A",
        metrics=_metrics(pr=3160.0, ft=780.0, su=135.0),
        metric_summary=_summary(
            resolved_scope=None,
            physical_aggregate_status="ambiguous_pr_ft",
            requires_user_choice=True,
            unavailable={
                "tvdActualPhysical": "未确认工艺路线与起止趟次互不重叠，不能合并物理总距。",
                "handlingHoursByEquipment": "待选择物流统计口径。",
                "requiredFleetByEquipment": "待选择物流统计口径。",
                "annualOpex": "待选择物流统计口径。",
            },
        ),
    )
    b = _StubResult(
        "B",
        metrics=_metrics(pr=2100.0, ft=640.0, su=120.0),
        metric_summary=_summary(
            resolved_scope=None,
            physical_aggregate_status="ambiguous_pr_ft",
            requires_user_choice=True,
            unavailable={
                "tvdActualPhysical": "未确认工艺路线与起止趟次互不重叠，不能合并物理总距。",
                "handlingHoursByEquipment": "待选择物流统计口径。",
                "requiredFleetByEquipment": "待选择物流统计口径。",
                "annualOpex": "待选择物流统计口径。",
            },
        ),
    )
    policy = mp.resolve_ranking_policy([a, b], [_meta(), _meta()])

    assert policy["activeMetricKey"] is None
    assert policy["recommendedScenarioIds"] == []
    assert policy["requiresUserChoice"] is True
    assert "待选择物流统计口径" in str(policy["noRecommendationReason"])
    for item in policy["eligibility"].values():
        assert item["isEligibleForRanking"] is False
        assert any("待选择物流统计口径" in reason for reason in item["ineligibleReasons"])


# ---------------------------------------------------------------------------
# AC-04 无有效数据
# ---------------------------------------------------------------------------


def test_ac04_all_scenarios_without_valid_data_yield_empty_recommendation() -> None:
    def _empty(scenario_id: str) -> _StubResult:
        return _StubResult(
            scenario_id,
            metrics=_metrics(),
            metric_summary=_summary(resolved_scope=None, physical_aggregate_status="no_valid_data"),
        )

    policy = mp.resolve_ranking_policy([_empty("A"), _empty("B")], [_meta(), _meta()])
    assert policy["activeMetricKey"] is None
    assert policy["recommendedScenarioIds"] == []
    assert policy["isTie"] is False
    assert "无有效物流数据" in str(policy["noRecommendationReason"])
    for item in policy["eligibility"].values():
        assert item["isEligibleForRanking"] is False
        assert any("无有效物流数据" in reason for reason in item["ineligibleReasons"])


def test_ac04_x_only_opinion_and_empty_selection_are_no_valid_data() -> None:
    x_only = mp.resolve_effective_logistics_sources(X_ONLY_FLOWS, {})
    assert x_only.status == mp.STATUS_NO_VALID_DATA
    assert x_only.requires_user_choice is False
    assert x_only.reason_code == "NO_POSITIVE_DEMAND"

    # 显式选择不存在的来源：不得静默改用其他来源
    selected_empty = mp.resolve_effective_logistics_sources(FT_ONLY_FLOWS, {}, request_scope="pr_only")
    assert selected_empty.status == mp.STATUS_NO_VALID_DATA
    assert selected_empty.resolved_scope is None
    assert selected_empty.reason_code == "SELECTED_SOURCE_EMPTY"


def test_ac04_no_eligible_candidate_reports_reason() -> None:
    blocked = _StubResult(
        "A",
        metrics=_metrics(pr=100.0),
        metric_summary=_summary(resolved_scope=mp.SCOPE_PR_ONLY),
        violations=("hard_gate",),
    )
    policy = mp.resolve_ranking_policy([blocked], [_meta()])
    assert policy["recommendedScenarioIds"] == []
    assert policy["noRecommendationReason"] == "无满足排名资格的方案。"


def test_ac04_empty_input_is_safe() -> None:
    policy = mp.resolve_ranking_policy([], [])
    assert policy["activeMetricKey"] is None
    assert policy["recommendedScenarioIds"] == []
    assert policy["comparabilityStatus"] == "comparable"


# ---------------------------------------------------------------------------
# AC-05 并列最优
# ---------------------------------------------------------------------------


def _pr_result(scenario_id: str, pr: float) -> _StubResult:
    return _StubResult(
        scenario_id,
        metrics=_metrics(pr=pr),
        metric_summary=_summary(resolved_scope=mp.SCOPE_PR_ONLY),
    )


def test_ac05_tie_recommends_all_best_within_tolerance() -> None:
    a, b, c = _pr_result("A", 960.0), _pr_result("B", 960.0), _pr_result("C", 1100.0)
    policy = mp.resolve_ranking_policy([a, b, c], [_meta(), _meta(), _meta()])

    assert set(policy["recommendedScenarioIds"]) == {"A", "B"}
    assert policy["isTie"] is True
    assert policy["eligibility"]["C"]["isEligibleForRanking"] is True

    # 换序不改变推荐集合
    reordered = mp.resolve_ranking_policy([c, b, a], [_meta(), _meta(), _meta()])
    assert set(reordered["recommendedScenarioIds"]) == {"A", "B"}
    assert reordered["isTie"] is True


def test_ac05_tolerance_boundary_is_respected() -> None:
    inside = mp.resolve_ranking_policy(
        [_pr_result("A", 960.0), _pr_result("B", 960.0 + 5e-7)], [_meta(), _meta()]
    )
    assert set(inside["recommendedScenarioIds"]) == {"A", "B"}
    assert inside["isTie"] is True

    outside = mp.resolve_ranking_policy(
        [_pr_result("A", 960.0), _pr_result("B", 960.001)], [_meta(), _meta()]
    )
    assert set(outside["recommendedScenarioIds"]) == {"A"}
    assert outside["isTie"] is False


# ---------------------------------------------------------------------------
# AC-06 周期单位与跨周期换算
# ---------------------------------------------------------------------------


def test_ac06_week_to_day_conversion_uses_inverse_days_per_week() -> None:
    assert mp.resolve_period_conversion_factor("per_week", "per_day", {"daysPerWeek": 5}) == pytest.approx(0.2)
    assert mp.resolve_period_conversion_factor("per_day", "per_week", {"daysPerWeek": 5}) == pytest.approx(5.0)
    assert mp.resolve_period_conversion_factor("per_shift", "per_day", {"shiftsPerDay": 2}) == pytest.approx(2.0)
    assert mp.resolve_period_conversion_factor("per_day", "per_shift", {"shiftsPerDay": 2}) == pytest.approx(0.5)
    assert mp.resolve_period_conversion_factor("per_day", "per_year", {"daysPerYear": 250}) == pytest.approx(250.0)
    assert mp.resolve_period_conversion_factor("per_year", "per_day", {"daysPerYear": 250}) == pytest.approx(0.004)
    # 同周期恒为 1（不需要任何参数）
    assert mp.resolve_period_conversion_factor("per_day", "per_day", {}) == 1.0


def test_ac06_periods_per_year_is_an_extra_day_year_candidate() -> None:
    """年度周期数**只有在案例评估周期确为按日时**才可当作「年工作日数」候选。"""
    assert mp.resolve_period_conversion_factor(
        "per_day", "per_year", {}, periods_per_year=250, case_period_unit="per_day"
    ) == pytest.approx(250.0)
    assert mp.resolve_period_conversion_factor(
        "per_year", "per_day", {}, periods_per_year=250, case_period_unit="per_day"
    ) == pytest.approx(0.004)


def test_ac06_periods_per_year_is_not_a_day_year_candidate_for_other_case_periods() -> None:
    """按年 / 按周 / 按月建案时，``periodsPerYear`` 表示「每年案例周期数」，不得挪用为日↔年换算。"""
    for case_period in ("per_year", "per_week", "per_month", "per_shift"):
        with pytest.raises(mp.MetricPolicyError) as excinfo:
            mp.resolve_period_conversion_factor(
                "per_day", "per_year", {}, periods_per_year=1, case_period_unit=case_period
            )
        assert excinfo.value.error_code == mp.CODE_PERIOD_CONVERSION_MISSING
    # 未声明案例周期时同样不得挪用（零猜测）
    with pytest.raises(mp.MetricPolicyError):
        mp.resolve_period_conversion_factor("per_day", "per_year", {}, periods_per_year=1)


def test_ac06_conversion_path_and_factor_are_recorded() -> None:
    resolved = mp.resolve_period_conversion(
        "per_week",
        "per_day",
        {"daysPerWeek": 5},
        case_period_unit="per_day",
    )
    assert resolved["factor"] == pytest.approx(0.2)
    assert resolved["path"] == ["per_week->per_day"]
    assert resolved["params"] == ["daysPerWeek"]
    assert resolved["source"] == "periodConversion"


def test_ac06_missing_conversion_reports_missing_keys() -> None:
    with pytest.raises(mp.MetricPolicyError) as excinfo:
        mp.resolve_period_conversion_factor("per_week", "per_day", {})
    assert excinfo.value.error_code == mp.CODE_PERIOD_CONVERSION_MISSING
    assert "daysPerWeek" in excinfo.value.details["missingKeys"]


def test_ac06_conflicting_conversion_paths_are_blocked() -> None:
    with pytest.raises(mp.MetricPolicyError) as excinfo:
        mp.resolve_period_conversion_factor(
            "per_day",
            "per_year",
            {"daysPerYear": 250, "daysPerWeek": 5, "weeksPerMonth": 4, "monthsPerYear": 12},
            periods_per_year=200,
            case_period_unit="per_day",
        )
    assert excinfo.value.error_code == mp.CODE_PERIOD_CONVERSION_CONFLICT


def test_ac06_invalid_period_unit_is_rejected() -> None:
    with pytest.raises(mp.MetricPolicyError) as excinfo:
        mp.resolve_period_conversion_factor("per_hour", "per_day", {})
    assert excinfo.value.error_code == mp.CODE_INVALID_PERIOD_UNIT


def test_ac06_invalid_scope_and_metric_are_rejected() -> None:
    with pytest.raises(mp.MetricPolicyError) as scope_exc:
        mp.resolve_effective_logistics_sources(PR_FT_SU_FLOWS, {}, request_scope="pr_and_ft")
    assert scope_exc.value.error_code == mp.CODE_INVALID_SCOPE

    with pytest.raises(mp.MetricPolicyError) as metric_exc:
        mp.resolve_ranking_policy([_pr_result("A", 1.0)], [_meta()], requested_metric="tvdEuclidPr")
    assert metric_exc.value.error_code == mp.CODE_INVALID_RANKING_METRIC


def test_ac06_missing_conversion_disables_ranking_eligibility() -> None:
    broken = _StubResult(
        "A",
        metrics=_metrics(pr=100.0),
        metric_summary=_summary(
            resolved_scope=mp.SCOPE_PR_ONLY,
            physical_aggregate_status="incomplete_period_conversion",
            has_period_conversion_error=True,
        ),
    )
    policy = mp.resolve_ranking_policy([broken], [_meta()])
    assert policy["eligibility"]["A"]["isEligibleForRanking"] is False
    assert any("跨周期换算缺失" in reason for reason in policy["eligibility"]["A"]["ineligibleReasons"])
    assert policy["recommendedScenarioIds"] == []


# ---------------------------------------------------------------------------
# AC-11 排名资格与可比性
# ---------------------------------------------------------------------------


def test_ac11_hard_gate_unreachable_and_conversion_block_eligibility() -> None:
    hard = _StubResult(
        "A",
        metrics=_metrics(pr=100.0),
        metric_summary=_summary(resolved_scope=mp.SCOPE_PR_ONLY),
        violations=("hard_gate",),
    )
    unreachable = _StubResult(
        "B",
        metrics=_metrics(pr=90.0),
        metric_summary=_summary(resolved_scope=mp.SCOPE_PR_ONLY, unreachable=("flow-pr-09",)),
    )
    policy = mp.resolve_ranking_policy([hard, unreachable], [_meta(), _meta()])

    assert policy["eligibility"]["A"]["isEligibleForRanking"] is False
    assert any("硬性安全违约" in reason for reason in policy["eligibility"]["A"]["ineligibleReasons"])
    assert policy["eligibility"]["B"]["isEligibleForRanking"] is False
    assert any("不可达流线" in reason for reason in policy["eligibility"]["B"]["ineligibleReasons"])
    assert policy["recommendedScenarioIds"] == []


def test_ac11_mixed_periods_make_the_whole_group_incomparable() -> None:
    daily = _pr_result("A", 100.0)
    weekly = _pr_result("B", 500.0)
    policy = mp.resolve_ranking_policy([daily, weekly], [_meta("per_day"), _meta("per_week")])

    assert policy["comparabilityStatus"] == "incompatible_period_or_scope"
    assert policy["incomparableReasons"]
    assert policy["recommendedScenarioIds"] == []
    for item in policy["eligibility"].values():
        assert item["isEligibleForRanking"] is False
        assert any("不可比" in reason for reason in item["ineligibleReasons"])


def test_ac11_mixed_physical_scopes_make_the_whole_group_incomparable() -> None:
    pr = _pr_result("A", 100.0)
    ft = _ft_result("B", 80.0)
    policy = mp.resolve_ranking_policy([pr, ft], [_meta(), _meta()])

    assert policy["comparabilityStatus"] == "incompatible_period_or_scope"
    assert policy["recommendedScenarioIds"] == []
    assert policy["activeMetricKey"] is None


def test_ac11_case_default_ranking_metric_is_honoured() -> None:
    a = _StubResult(
        "A",
        metrics=_metrics(pr=300.0, su=10.0),
        metric_summary=_summary(resolved_scope=mp.SCOPE_PHYSICAL_PR_FT),
    )
    b = _StubResult(
        "B",
        metrics=_metrics(pr=200.0, su=20.0),
        metric_summary=_summary(resolved_scope=mp.SCOPE_PHYSICAL_PR_FT),
    )
    by_su = mp.resolve_ranking_policy([a, b], [_meta(default_ranking_metric="tvdActualSu"), _meta(default_ranking_metric="tvdActualSu")])
    assert by_su["activeMetricKey"] == "tvdActualSu"
    assert set(by_su["recommendedScenarioIds"]) == {"A"}


# ---------------------------------------------------------------------------
# AC-12 目标分解与 Pareto
# ---------------------------------------------------------------------------


def test_ac12_objective_policy_modes_and_weights() -> None:
    physical = mp.resolve_objective_policy(
        resolved_scope=mp.SCOPE_PR_ONLY,
        active_physical_flow_types=("process_routing",),
        requested_weights={"tvdActual": 1.0, "handlingHours": 2.0, "crossings": 3.0, "relocationPenalty": 4.0},
    )
    assert physical.mode == mp.OBJECTIVE_MODE_PHYSICAL_ONLY
    assert physical.subjective_weight == 0.0
    assert physical.effective_weights() == {
        "tvdActual": 1.0,
        "subjectivePreference": 0.0,
        "handlingHours": 2.0,
        "crossings": 3.0,
        "relocationPenalty": 4.0,
    }

    mixed = mp.resolve_objective_policy(
        resolved_scope=mp.SCOPE_PR_ONLY,
        active_physical_flow_types=("process_routing",),
        requested_weights={"tvdActual": 1.0, "subjectivePreference": 0.5},
        subjective_available=True,
    )
    assert mixed.mode == mp.OBJECTIVE_MODE_MIXED
    assert mixed.subjective_weight == 0.5

    legacy = mp.resolve_objective_policy(
        resolved_scope=mp.SCOPE_LEGACY_ALL_SUM,
        active_physical_flow_types=mp.PHYSICAL_FLOW_TYPES,
        requested_weights={"tvdActual": 1.0},
        is_legacy_replay=True,
    )
    assert legacy.mode == mp.OBJECTIVE_MODE_LEGACY_ALL_SUM
    assert legacy.is_legacy_replay is True
    # 历史口径：主观项沿用同一 tvdActual 权重（复现旧 PR+FT+SU 混加）
    assert legacy.subjective_weight == 1.0


def test_ac12_objective_breakdown_keeps_subjective_out_of_physical_term() -> None:
    policy = mp.resolve_objective_policy(
        resolved_scope=mp.SCOPE_PR_ONLY,
        active_physical_flow_types=("process_routing",),
        requested_weights={"tvdActual": 1.0, "subjectivePreference": 0.0},
    )
    breakdown = mp.build_objective_breakdown(
        physical_tvd=3160.0,
        subjective_tvd=135.0,
        handling_hours=3.84,
        crossings=2.0,
        relocation_penalty=0.0,
        policy=policy,
        period_unit="per_day",
    )
    terms = {item["term"]: item for item in breakdown["terms"]}
    assert terms["physicalDistance"]["rawValue"] == 3160.0
    assert terms["physicalDistance"]["weightedContribution"] == 3160.0
    # 主观权重为 0 → 对综合目标贡献为零，但原始值仍如实保留
    assert terms["subjectivePreference"]["rawValue"] == 135.0
    assert terms["subjectivePreference"]["weightedContribution"] == 0.0
    assert breakdown["totalScore"] == pytest.approx(3160.0)
    assert breakdown["policyVersion"] == mp.POLICY_VERSION


def test_ac12_objective_breakdown_never_divides_by_zero() -> None:
    policy = mp.resolve_objective_policy(
        resolved_scope=None,
        active_physical_flow_types=(),
        requested_weights={},
        subjective_available=False,
    )
    breakdown = mp.build_objective_breakdown(
        physical_tvd=0.0,
        subjective_tvd=0.0,
        handling_hours=0.0,
        crossings=0.0,
        relocation_penalty=0.0,
        policy=policy,
    )
    assert breakdown["totalScore"] == 0.0
    assert all(item["sharePct"] is None for item in breakdown["terms"])


def _sources_for(scope: str) -> mp.EffectiveLogisticsSources:
    return mp.resolve_effective_logistics_sources(PR_FT_SU_FLOWS, {}, request_scope=scope)


def test_ac12_pareto_auto_metric_follows_resolved_scope() -> None:
    assert mp.resolve_pareto_metric("auto", _sources_for("pr_only")) == "tvdActualPr"
    assert mp.resolve_pareto_metric("auto", _sources_for("ft_only")) == "tvdActualFt"
    confirmed = mp.resolve_effective_logistics_sources(
        PR_FT_SU_FLOWS, {"prFtOverlapStatus": "disjoint_confirmed"}
    )
    assert mp.resolve_pareto_metric("auto", confirmed) == "tvdActualPhysical"
    su_only = mp.resolve_effective_logistics_sources(SU_ONLY_FLOWS, {})
    assert mp.resolve_pareto_metric("auto", su_only) == "tvdActualSu"


def test_ac12_pareto_blocks_ambiguous_and_unconfirmed_merge() -> None:
    ambiguous = mp.resolve_effective_logistics_sources(PR_FT_SU_FLOWS, {})
    with pytest.raises(mp.MetricPolicyError) as ambiguous_exc:
        mp.resolve_pareto_metric("auto", ambiguous)
    assert ambiguous_exc.value.error_code == mp.CODE_AMBIGUOUS_PR_FT_OVERLAP

    with pytest.raises(mp.MetricPolicyError) as merge_exc:
        mp.resolve_pareto_metric("tvdActualPhysical", _sources_for("pr_only"))
    assert merge_exc.value.error_code == mp.CODE_SCOPE_CONFLICT_PR_FT_OVERLAP

    with pytest.raises(mp.MetricPolicyError) as mismatch_exc:
        mp.resolve_pareto_metric("tvdActualFt", _sources_for("pr_only"))
    assert mismatch_exc.value.error_code == mp.CODE_SCOPE_METRIC_MISMATCH

    with pytest.raises(mp.MetricPolicyError) as invalid_exc:
        mp.resolve_pareto_metric("tvdEuclidPr", _sources_for("pr_only"))
    assert invalid_exc.value.error_code == mp.CODE_INVALID_RANKING_METRIC


def test_ac12_pareto_sub_solver_opt_is_really_passed_through() -> None:
    base = {"objectiveWeights": {"tvdActual": 2.0, "subjectivePreference": 0.5, "handlingHours": 1.0}}

    pr = mp.build_pareto_sub_solver_opt(base, "tvdActualPr")
    assert pr["physicalDistanceScope"] == mp.SCOPE_PR_ONLY
    assert pr["objectiveWeights"] == {
        "tvdActual": 1.0,
        "subjectivePreference": 0.0,
        "handlingHours": 0.0,
        "crossings": 0.0,
        "relocationPenalty": 0.0,
    }

    ft = mp.build_pareto_sub_solver_opt(base, "tvdActualFt")
    assert ft["physicalDistanceScope"] == mp.SCOPE_FT_ONLY

    physical = mp.build_pareto_sub_solver_opt(base, "tvdActualPhysical")
    assert physical["physicalDistanceScope"] == mp.SCOPE_PHYSICAL_PR_FT

    su = mp.build_pareto_sub_solver_opt(base, "tvdActualSu")
    assert su["physicalDistanceScope"] == mp.SCOPE_AUTO
    assert su["objectiveWeights"]["tvdActual"] == 0.0
    assert su["objectiveWeights"]["subjectivePreference"] == 1.0

    # 综合目标：沿用用户权重与已解析口径，不改写
    objective = mp.build_pareto_sub_solver_opt(base, "objectiveScore")
    assert objective["objectiveWeights"] == base["objectiveWeights"]
    assert "physicalDistanceScope" not in objective

    # 单指标模式不得污染调用方原对象
    assert base["objectiveWeights"]["handlingHours"] == 1.0


# ---------------------------------------------------------------------------
# 快照与摘要稳定性（AC-09 前置）
# ---------------------------------------------------------------------------


def test_effective_config_sha256_is_key_order_independent() -> None:
    snapshot = mp.build_effective_config_snapshot(
        {"evaluationPeriod": "per_day", "periodWorkHours": 8.0, "periodsPerYear": 250},
        mp.SCOPE_PR_ONLY,
        "normalized",
        False,
        [{"materialId": "mat-housing-a", "factor": 0.2}],
        requested_scopes={"case": "pr_only"},
        active_physical_flow_types=("process_routing",),
        active_sources={"process_routing": True, "from_to_trip": False, "subjective_opinion": True},
    )
    reordered = {key: snapshot[key] for key in reversed(list(snapshot))}
    assert mp.compute_effective_config_sha256(snapshot) == mp.compute_effective_config_sha256(reordered)

    changed = dict(snapshot)
    changed["periodsPerYear"] = 200.0
    assert mp.compute_effective_config_sha256(changed) != mp.compute_effective_config_sha256(snapshot)


def test_effective_config_snapshot_excludes_volatile_fields() -> None:
    snapshot = mp.build_effective_config_snapshot(
        {"evaluationPeriod": "per_day"}, mp.SCOPE_PR_ONLY, "normalized", False
    )
    for volatile in ("computedAt", "receiptId", "requestId", "generatedAt"):
        assert volatile not in snapshot
    assert snapshot["policyVersion"] == mp.POLICY_VERSION
    assert snapshot["evaluationPeriod"] == "per_day"
    assert snapshot["periodMeta"] == mp.PERIOD_META["per_day"]


# ---------------------------------------------------------------------------
# 空间规则生效判定（AC-13 策略层）
# ---------------------------------------------------------------------------


def test_spatial_rule_is_active_defaults_to_true() -> None:
    assert mp.is_rule_active(None) is True
    assert mp.is_rule_active({}) is True
    assert mp.is_rule_active({"isActive": True}) is True
    assert mp.is_rule_active({"isActive": False}) is False


def test_iter_effective_spatial_rules_keeps_inactive_in_ledger_only() -> None:
    anchors = {
        "spatialConstraintRules": [
            {"id": "rule-a"},
            {"id": "rule-b", "isActive": False},
            {"id": "rule-c", "isActive": True},
        ]
    }
    effective = mp.iter_effective_spatial_rules(anchors)
    assert [rule["id"] for rule in effective] == ["rule-a", "rule-c"]
    # 原始锚点不被改写（停用规则仍留在台账）
    assert len(anchors["spatialConstraintRules"]) == 3
