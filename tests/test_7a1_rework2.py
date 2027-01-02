"""阶段 7A-1 **第二次**独立复审的永久回归测试（8 项规格问题 + 2 项规范建议）。

每项先在返修前快照上失败、返修后通过；只用内存对象、基准案例内存副本与临时 SQLite，
不连接真实 ``output/layout.db``、不写仓库、不改冻结资产、不放宽既有断言。

1. 案例默认排名不得在评价**之后**才生效（显式单源优先；仅合法默认单源指标时先选源再计算；
   尚需选择时无推荐 / 无可用合计 / 无经济结论；未确认独立不得输出合并排名百分比）。
2. 无有效需求 / 仅 X 意见 / 选择不存在的来源 / 全部断路时，所有候选不可推荐且汇总资格为假；
   Pareto 逐档先筛资格再比较得分。
3. 保留 FT 原值只改变 FT 数量规则，工作日历继续按周期换算（缺日历换算依据即报缺项）。
4. 旧客户端只看 ``isStale`` 时，未核验与已过期都必须给出保守阻断信号。
5. 标为阻断的 Simio 回传不得改变当前计算（峰值 / 容量 / 日历），原始回传独立留档，
   以来源**实际声明**的依赖核验；旧版补填的 ``boundHashes`` 不得判为已核验。
6. 改变结果的调用级覆盖参数（搬迁单价 / 覆盖成本 / 预算等）必须进入有效配置快照与回执编号。
7. 预检 / 普通寻优 / Pareto 内层对范围与权重的合并顺序一致（纯 SU 不依赖物理选源；
   混合目标需物理来源时必须明确或拒绝；顶层显式范围优先）。
8. 回执 Schema 约束新字段内部类型、状态枚举与错误数组（旧回执仍可读）。
"""

from __future__ import annotations

import copy
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from engine.parsers.case_loader import CasePackage, load_case
from engine.solvers import evaluator
from engine.solvers import metric_policy as mp
from engine.solvers.period_switch import preview_period_switch

ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = ROOT
CASE_ID = "bm_mfg_wh_01"
CASE_DIR = ROOT / "cases" / "benchmarks" / CASE_ID
FIXED_COMPUTED_AT = "2026-12-25T06:30:00+08:00"
S01 = "s01_baseline"
S02 = "s02_improved"
FT_ONLY_OPEX = 9635.416666666666
PR_ONLY_OPEX = 85479.16666666667


@pytest.fixture(scope="module")
def raw_case() -> CasePackage:
    """基准案例原样加载：``prFtOverlapStatus`` 缺省 → PR/FT 未确认互不重叠。"""
    return load_case(CASE_DIR)


def _with_meta(case: CasePackage, **overrides: Any) -> CasePackage:
    return replace(case, case_meta={**case.case_meta, **overrides})


def _ft_trip_total(case: CasePackage) -> float:
    """独立按锚点累加 FT 趟次（不调用被测实现）。"""
    return sum(
        float(flow.get("tripCountPerPeriod") or 0.0)
        for flow in case.anchors["materialFlowSpecs"]
        if str(flow.get("flowType")) == mp.FROM_TO_TRIP
    )


# ---------------------------------------------------------------------------
# 3. 保留 FT 趟次时不得冻结工作日历
# ---------------------------------------------------------------------------


def test_rework2_period_switch_keeps_calendar_conversion_when_ft_kept(raw_case: CasePackage) -> None:
    """保留 FT 原值只改 FT 数量规则：工作日历必须继续按周期换算（AC-10）。"""
    report = preview_period_switch(
        raw_case,
        raw_case.scenario(S02),
        target_period_unit="per_week",
        period_conversion={"daysPerWeek": 5},
        keep_ft_original=True,
        flow_scope=mp.SCOPE_FT_ONLY,
        computed_at=FIXED_COMPUTED_AT,
    )

    # 日历：8 小时/日 × 5 日 = 40 小时/周；250 日/年 ÷ 5 = 50 周/年
    assert report["to"]["periodWorkHours"] == pytest.approx(40.0)
    assert report["to"]["periodsPerYear"] == pytest.approx(50.0)
    assert report["periodWorkHours"]["changed"] is True
    assert report["periodsPerYear"]["changed"] is True

    # FT 数量规则：周期趟次保持原值（业务量已变，必须列出年度影响）
    assert report["ftTrips"]["mode"] == "kept_original"
    assert report["ftTrips"]["factor"] == pytest.approx(1.0)
    assert report["equivalent"] is False

    trips = _ft_trip_total(raw_case)
    assert sum(report["ftTrips"]["annualBefore"].values()) == pytest.approx(trips * 250.0)
    assert sum(report["ftTrips"]["annualAfter"].values()) == pytest.approx(trips * 50.0)

    after = report["annualVolume"]["after"]
    # FT 年距 780 m/周期 × 50 周 = 39,000 m（冻结日历会误算为 195,000 m）
    assert after["annualDistanceM"]["tvdActualFt"] == pytest.approx(39000.0)
    # FT 年运行成本 9,635.42 ÷ 5 = 1,927.08 元（冻结日历会误算为 9,635.42 元）
    assert report["annualEconomics"]["after"]["annualOpex"] == pytest.approx(
        FT_ONLY_OPEX / 5.0
    )
    # 年度工时必须按新年度周期数折算
    for equipment_id, hours in after["periodHandlingHoursByEquipment"].items():
        assert after["annualHandlingHoursByEquipment"][equipment_id] == pytest.approx(
            hours * 50.0
        )
    # 台数按新周期工时判定，且必须给出整数台数
    assert report["annualEconomics"]["after"]["requiredFleetByEquipment"]
    for fleet in report["annualEconomics"]["after"]["requiredFleetByEquipment"].values():
        assert float(fleet) >= 1.0


def test_rework2_period_switch_keeps_pr_annual_distance_when_ft_kept(
    raw_case: CasePackage,
) -> None:
    """PR 口径下保留 FT 原值不得放大 PR 年度搬运距离（790,000 m 而非 3,950,000 m）。"""
    report = preview_period_switch(
        raw_case,
        raw_case.scenario(S02),
        target_period_unit="per_week",
        period_conversion={"daysPerWeek": 5},
        keep_ft_original=True,
        flow_scope=mp.SCOPE_PR_ONLY,
        computed_at=FIXED_COMPUTED_AT,
    )
    assert report["to"]["periodsPerYear"] == pytest.approx(50.0)
    assert report["annualVolume"]["after"]["annualDistanceM"]["tvdActualPr"] == pytest.approx(
        790000.0
    )
    assert report["annualVolume"]["before"]["annualDistanceM"]["tvdActualPr"] == pytest.approx(
        790000.0
    )


def test_rework2_period_switch_keeping_ft_still_requires_calendar_factor(
    raw_case: CasePackage,
) -> None:
    """保留 FT 原值但缺少日历换算依据时必须报缺项，不得静默冻结日历。"""
    with pytest.raises(mp.MetricPolicyError) as exc:
        preview_period_switch(
            raw_case,
            raw_case.scenario(S02),
            target_period_unit="per_week",
            keep_ft_original=True,
            flow_scope=mp.SCOPE_PR_ONLY,
            computed_at=FIXED_COMPUTED_AT,
        )
    assert exc.value.error_code == mp.CODE_PERIOD_CONVERSION_MISSING
    assert exc.value.details["missingKeys"]


def test_rework2_period_switch_calendar_factor_reported(raw_case: CasePackage) -> None:
    """输出必须同时给出日历倍率与 FT 数量倍率，二者语义分开。"""
    report = preview_period_switch(
        raw_case,
        raw_case.scenario(S02),
        target_period_unit="per_week",
        period_conversion={"daysPerWeek": 5},
        keep_ft_original=True,
        flow_scope=mp.SCOPE_PR_ONLY,
        computed_at=FIXED_COMPUTED_AT,
    )
    assert report["calendar"]["factor"] == pytest.approx(5.0)
    assert report["calendar"]["path"] == ["per_day->per_week"]
    assert report["calendar"]["params"] == ["daysPerWeek"]
    assert report["ftTrips"]["factor"] == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# 1. 案例默认排名不得在评价**之后**才生效
# ---------------------------------------------------------------------------

FT_ONLY_SAVING = -1854.1666666666652


def _compare_with_default(
    case: CasePackage,
    metric: str | None,
    scope: str | None,
    *,
    metas: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """与接口层同源：**计算前**解析（显式单源优先于案例默认），再评价，再排名。"""
    case_metas = metas if metas is not None else [case.case_meta, case.case_meta]
    resolved = evaluator.resolve_evaluation_request(metric or "auto", scope, case_metas=case_metas)
    results = [
        evaluator.evaluate_scenario(
            case,
            case.scenario(sid),
            computed_at=FIXED_COMPUTED_AT,
            flow_scope=resolved.scope_request,
            ranking_metric=resolved.eval_metric,
        )
        for sid in (S01, S02)
    ]
    return evaluator.compare(
        results,
        case,
        requested_metric=resolved.metric_request,
        requested_scope=resolved.scope_request,
        case_metas=case_metas,
        resolved_request=resolved,
        request_audit={"rankingMetric": metric, "flowScope": scope},
    )


def _row(payload: dict[str, Any], scenario_id: str) -> dict[str, Any]:
    return next(row for row in payload["scenarios"] if row["scenarioId"] == scenario_id)


def test_rework2_explicit_source_wins_over_case_default_ranking(raw_case: CasePackage) -> None:
    """显式单源优先于案例默认排名：PR / FT 两个方向都必须排名与经济同源。"""
    ft_default = _with_meta(raw_case, defaultRankingMetric="tvdActualFt")
    pr_default = _with_meta(raw_case, defaultRankingMetric="tvdActualPr")

    # 案例默认 FT 排名 + 显式 PR 来源 → 必须按 PR 排名、PR 成本（不得出现「FT 排名 + PR 成本」）
    pr_only = _compare_with_default(ft_default, None, mp.SCOPE_PR_ONLY)
    explicit_pr = _compare_with_default(raw_case, "tvdActualPr", None)
    assert pr_only["activeMetricKey"] == "tvdActualPr"
    assert pr_only["rankingRequest"]["overriddenCaseDefault"] == "tvdActualFt"
    assert pr_only["rankingRequest"]["appliedCaseDefault"] is False
    assert _row(pr_only, S02)["metrics"]["annualOpex"] == pytest.approx(PR_ONLY_OPEX)
    assert _row(pr_only, S02)["deltaVsBaseline"]["annualOpexSaving"] == pytest.approx(
        _row(explicit_pr, S02)["deltaVsBaseline"]["annualOpexSaving"]
    )
    assert pr_only["recommendedScenarioIds"] == explicit_pr["recommendedScenarioIds"]

    # 对称方向：案例默认 PR 排名 + 显式 FT 来源 → 必须按 FT 排名、FT 成本
    ft_only = _compare_with_default(pr_default, None, mp.SCOPE_FT_ONLY)
    explicit_ft = _compare_with_default(raw_case, "tvdActualFt", None)
    assert ft_only["activeMetricKey"] == "tvdActualFt"
    assert ft_only["rankingRequest"]["overriddenCaseDefault"] == "tvdActualPr"
    assert _row(ft_only, S02)["metrics"]["annualOpex"] == pytest.approx(FT_ONLY_OPEX)
    assert _row(ft_only, S02)["deltaVsBaseline"]["annualOpexSaving"] == pytest.approx(
        FT_ONLY_SAVING
    )
    assert ft_only["recommendedScenarioIds"] == explicit_ft["recommendedScenarioIds"]

    # 两项都显式且矛盾 → 仍必须结构化拦截
    with pytest.raises(mp.MetricPolicyError) as exc:
        _compare_with_default(ft_default, "tvdActualFt", mp.SCOPE_PR_ONLY)
    assert exc.value.error_code == mp.CODE_SCOPE_METRIC_MISMATCH


def test_rework2_case_default_single_source_selects_source_before_computing(
    raw_case: CasePackage,
) -> None:
    """仅有合法默认单源指标时：先据此选源再计算（排名与经济必须同源）。"""
    ft_default = _with_meta(raw_case, defaultRankingMetric="tvdActualFt")
    auto_ft = _compare_with_default(ft_default, None, None)
    explicit_ft = _compare_with_default(raw_case, "tvdActualFt", None)

    assert auto_ft["requiresUserChoice"] is False
    assert auto_ft["activeMetricKey"] == "tvdActualFt"
    assert auto_ft["rankingRequest"]["appliedCaseDefault"] is True
    assert auto_ft["rankingRequest"]["caseDefaultMetric"] == "tvdActualFt"
    # 口径必须与显式 FT 完全一致（年成本 9,635.42、年节约 −1,854.17）
    assert _row(auto_ft, S02)["metrics"]["annualOpex"] == pytest.approx(FT_ONLY_OPEX)
    assert _row(auto_ft, S02)["metrics"]["tvdActualFt"] == pytest.approx(780.0)
    assert _row(auto_ft, S02)["deltaVsBaseline"]["annualOpexSaving"] == pytest.approx(
        FT_ONLY_SAVING
    )
    assert auto_ft["recommendedScenarioIds"] == explicit_ft["recommendedScenarioIds"]

    # 对称方向：默认 PR 单源指标
    pr_default = _with_meta(raw_case, defaultRankingMetric="tvdActualPr")
    auto_pr = _compare_with_default(pr_default, None, None)
    assert auto_pr["activeMetricKey"] == "tvdActualPr"
    assert _row(auto_pr, S02)["metrics"]["annualOpex"] == pytest.approx(PR_ONLY_OPEX)
    assert _row(auto_pr, S02)["metrics"]["tvdActualPr"] == pytest.approx(3160.0)


def test_rework2_pending_choice_has_no_recommendation_aggregate_or_economics(
    raw_case: CasePackage,
) -> None:
    """尚需选择物流统计口径时：不得有推荐、不得有可用合计、不得有经济结论。"""
    merged_default = _with_meta(raw_case, defaultRankingMetric="tvdActualPhysical")
    for case in (raw_case, merged_default):
        payload = _compare_with_default(case, None, None)
        assert payload["requiresUserChoice"] is True
        assert payload["activeMetricKey"] is None
        assert payload["recommendedScenarioIds"] == []
        assert payload["rankingPolicy"]["noRecommendationReason"]
        # 未确认独立：不得输出合并排名百分比
        assert payload["compareRankPctByMetric"]["tvdActualPhysical"] == {}
        for row in payload["scenarios"]:
            assert row["isEligibleForRanking"] is False
            assert row["paybackYears"] is None
            if row["deltaVsBaseline"] is not None:
                assert row["deltaVsBaseline"]["annualOpexSaving"] is None
                assert row["deltaVsBaseline"]["annualOpexDeltaPct"] is None
            availability = row["metricSummary"]["metricAvailability"]
            assert availability["tvdActualPhysical"]["available"] is False
            assert availability["annualOpex"]["available"] is False


def test_rework2_conflicting_case_defaults_are_not_applied(raw_case: CasePackage) -> None:
    """跨案例默认排名指标不一致：不得套用任何默认值（零猜测）。"""
    metas = [
        {**raw_case.case_meta, "defaultRankingMetric": "tvdActualFt"},
        {**raw_case.case_meta, "defaultRankingMetric": "tvdActualPr"},
    ]
    resolved = evaluator.resolve_evaluation_request(None, None, case_metas=metas)
    assert resolved.metric_request == mp.RANKING_METRIC_AUTO
    assert resolved.scope_request is None
    assert resolved.applied_case_default is False
    assert any("不一致" in note for note in resolved.notes)

    results = [
        evaluator.evaluate_scenario(raw_case, raw_case.scenario(sid), computed_at=FIXED_COMPUTED_AT)
        for sid in (S01, S02)
    ]
    payload = evaluator.compare(
        results,
        raw_case,
        requested_metric=resolved.metric_request,
        requested_scope=resolved.scope_request,
        case_metas=metas,
    )
    assert payload["rankingPolicy"]["appliedCaseDefault"] is False
    assert set(payload["rankingPolicy"]["caseDefaultRankingMetrics"]) == {
        "tvdActualFt",
        "tvdActualPr",
    }
    assert payload["activeMetricKey"] is None
    assert payload["recommendedScenarioIds"] == []


def test_rework2_policy_never_applies_default_contradicting_resolved_scope(
    raw_case: CasePackage,
) -> None:
    """引擎直调兜底：案例默认排名指标与实际生效来源矛盾时不得事后套用。"""
    metas = [{**raw_case.case_meta, "defaultRankingMetric": "tvdActualFt"}] * 2
    results = [
        evaluator.evaluate_scenario(
            raw_case, raw_case.scenario(sid), computed_at=FIXED_COMPUTED_AT, flow_scope=mp.SCOPE_PR_ONLY
        )
        for sid in (S01, S02)
    ]
    policy = mp.resolve_ranking_policy(
        results, metas, requested_metric="auto", requested_scope=mp.SCOPE_PR_ONLY
    )
    assert policy["activeMetricKey"] == "tvdActualPr"
    assert policy["appliedCaseDefault"] is False


def test_rework2_unconfirmed_overlap_never_outputs_merged_ranking(raw_case: CasePackage) -> None:
    """未确认独立：合并排名百分比必须为空；已确认独立后才允许出现。"""
    ambiguous = [
        evaluator.evaluate_scenario(raw_case, raw_case.scenario(sid), computed_at=FIXED_COMPUTED_AT)
        for sid in (S01, S02)
    ]
    policy = mp.resolve_ranking_policy(ambiguous, [raw_case.case_meta] * 2)
    assert policy["compareRankPctByMetric"]["tvdActualPhysical"] == {}

    # 单源口径下也不得把 PR 与 FT 相加伪造「合并总距」
    scoped = [
        evaluator.evaluate_scenario(
            raw_case,
            raw_case.scenario(sid),
            computed_at=FIXED_COMPUTED_AT,
            flow_scope=mp.SCOPE_PR_ONLY,
        )
        for sid in (S01, S02)
    ]
    scoped_policy = mp.resolve_ranking_policy(
        scoped, [raw_case.case_meta] * 2, requested_metric="auto", requested_scope=mp.SCOPE_PR_ONLY
    )
    assert scoped_policy["compareRankPctByMetric"]["tvdActualPhysical"] == {}
    assert all(
        mp._metric_value(result, "tvdActualPhysical") is None for result in scoped
    )

    confirmed_case = _with_meta(raw_case, prFtOverlapStatus="disjoint_confirmed")
    confirmed = [
        evaluator.evaluate_scenario(
            confirmed_case, confirmed_case.scenario(sid), computed_at=FIXED_COMPUTED_AT
        )
        for sid in (S01, S02)
    ]
    confirmed_policy = mp.resolve_ranking_policy(confirmed, [confirmed_case.case_meta] * 2)
    assert confirmed_policy["compareRankPctByMetric"]["tvdActualPhysical"]


def test_rework2_api_compare_and_html_use_precomputed_default_scope(tmp_path: Path) -> None:
    """接口层：比较响应与 HTML 报告实际内容都必须按计算前解析的来源输出。"""
    import shutil

    from fastapi.testclient import TestClient

    from web.api.deps import Settings, get_settings
    from web.api.jobs import shutdown_job_managers
    from web.api.main import app

    benchmarks = tmp_path / "benchmarks"
    case_dir = benchmarks / "bm_mfg_wh_01"
    shutil.copytree(CASE_DIR, case_dir)
    case_yaml = case_dir / "case.yaml"
    case_yaml.write_text(
        case_yaml.read_text(encoding="utf-8") + "\ndefaultRankingMetric: tvdActualFt\n",
        encoding="utf-8",
    )

    settings = Settings(
        project_root=ROOT,
        benchmarks_dir=benchmarks,
        examples_dir=ROOT / "cases" / "examples",
        workspaces_dir=tmp_path / "workspaces",
        db_path=tmp_path / "layout.db",
    )
    app.dependency_overrides[get_settings] = lambda: settings
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/cases/bm_mfg_wh_01/compare",
                json={"scenarioIds": [S01, S02]},
            )
            assert response.status_code == 200, response.text
            payload = response.json()
            assert payload["requiresUserChoice"] is False
            assert payload["activeMetricKey"] == "tvdActualFt"
            assert payload["rankingRequest"]["appliedCaseDefault"] is True
            assert payload["rankingRequest"]["original"]["rankingMetric"] is None
            s02 = next(row for row in payload["scenarios"] if row["scenarioId"] == S02)
            assert s02["metrics"]["annualOpex"] == pytest.approx(FT_ONLY_OPEX)
            assert s02["deltaVsBaseline"]["annualOpexSaving"] == pytest.approx(FT_ONLY_SAVING)

            html = client.get(
                "/api/cases/bm_mfg_wh_01/export/html",
                params={"scenarioIds": f"{S01},{S02}"},
            )
            assert html.status_code == 200, html.text
            text = html.text
            assert "9,635.42" in text
            assert "85,479.17" not in text
    finally:
        app.dependency_overrides.clear()
        shutdown_job_managers(wait=True)


# ---------------------------------------------------------------------------
# 6. 改变结果的覆盖参数必须进入生效配置快照与回执编号
# ---------------------------------------------------------------------------


def _penalty_candidate(raw_case: CasePackage, penalty: float):
    """复审同款算例：仅保留 CNC-02 一个可搬迁工位与一个候选槽，只改搬迁单价。"""
    from engine.contracts import validate_view
    from engine.solvers.optimizer import optimize

    solver_opt = json.loads(
        (CASE_DIR / "scenarios" / S02 / "views" / "solver_opt.json").read_text(encoding="utf-8")
    )
    solver_opt["movableRoles"] = solver_opt["movableRoles"][:1]
    solver_opt["movableRoles"][0]["relocationPenalty"] = penalty
    solver_opt["candidateSlots"] = solver_opt["candidateSlots"][:1]
    solver_opt["allowedRotationsDeg"] = [0]
    assert not validate_view(solver_opt, "solver_opt", raw_case.anchors)

    result = optimize(
        raw_case,
        raw_case.scenario(S02),
        solver_opt,
        flow_scope=mp.SCOPE_PR_ONLY,
        computed_at=FIXED_COMPUTED_AT,
    )
    candidate = result.candidates[0]
    return candidate, candidate.evaluation.receipt


def test_rework2_relocation_penalty_enters_snapshot_and_receipt_id(raw_case: CasePackage) -> None:
    """搬迁单价改变得分时，生效配置摘要与回执编号必须同时变化。"""
    low, low_receipt = _penalty_candidate(raw_case, 100.0)
    high, high_receipt = _penalty_candidate(raw_case, 500.0)

    assert low.assignment["role-cnc-02"].is_relocated is True
    assert high.objective["score"] - low.objective["score"] == pytest.approx(40.0)

    assert low_receipt["receiptId"] != high_receipt["receiptId"]
    assert (
        low_receipt["inputHashes"]["effectiveConfigSha256"]
        != high_receipt["inputHashes"]["effectiveConfigSha256"]
    )
    low_overrides = low_receipt["configSnapshot"]["callOverrides"]["objectiveOverrides"]
    high_overrides = high_receipt["configSnapshot"]["callOverrides"]["objectiveOverrides"]
    assert low_overrides["objectiveRelocationPenaltyByRole"]["role-cnc-02"] == pytest.approx(100.0)
    assert high_overrides["objectiveRelocationPenaltyByRole"]["role-cnc-02"] == pytest.approx(500.0)
    assert low_overrides["effectiveRelocationCostByRole"]["role-cnc-02"] == pytest.approx(100.0)
    assert high_overrides["effectiveRelocationCostByRole"]["role-cnc-02"] == pytest.approx(500.0)
    assert low_overrides["solverOptSha256"] != high_overrides["solverOptSha256"]

    # 同一单价重复求解必须逐位可复现
    again, again_receipt = _penalty_candidate(raw_case, 100.0)
    assert again_receipt["receiptId"] == low_receipt["receiptId"]
    assert again.objective["score"] == pytest.approx(low.objective["score"])


def test_rework2_relocation_budget_and_cost_override_enter_snapshot(raw_case: CasePackage) -> None:
    """调用级搬迁预算 / 数量上限 / 按工位搬迁费同样必须进入快照与回执编号。"""
    from engine.solvers.optimizer import optimize

    solver_opt = json.loads(
        (CASE_DIR / "scenarios" / S02 / "views" / "solver_opt.json").read_text(encoding="utf-8")
    )
    plain = optimize(
        raw_case,
        raw_case.scenario(S02),
        solver_opt,
        flow_scope=mp.SCOPE_PR_ONLY,
        computed_at=FIXED_COMPUTED_AT,
    ).candidates[0].evaluation.receipt
    overridden = optimize(
        raw_case,
        raw_case.scenario(S02),
        solver_opt,
        flow_scope=mp.SCOPE_PR_ONLY,
        computed_at=FIXED_COMPUTED_AT,
        max_relocation_budget=1000.0,
        relocation_cost_by_role={"role-cnc-02": 250.0},
    ).candidates[0].evaluation.receipt

    assert plain["receiptId"] != overridden["receiptId"]
    overrides = overridden["configSnapshot"]["callOverrides"]["objectiveOverrides"]
    assert overrides["maxRelocationBudget"] == pytest.approx(1000.0)
    assert overrides["relocationCostByRole"]["role-cnc-02"] == pytest.approx(250.0)
    assert overrides["effectiveRelocationCostByRole"]["role-cnc-02"] == pytest.approx(250.0)


# ---------------------------------------------------------------------------
# 5. 标为阻断的 Simio 回传不得改变当前计算
# ---------------------------------------------------------------------------


def _simio_body(hashes: dict[str, Any], *, peak: float = 9.0) -> dict[str, Any]:
    return {
        "meta": {"sourceRunId": "qa-check"},
        "inputHashes": dict(hashes),
        "desSim": {
            "shiftCalendar": {"shiftsPerDay": 2, "hoursPerShift": 4.0},
            "peakFactor": peak,
            "aisleCapacities": [{"edgeId": "e-ws-wm", "capacityTripsPerHr": 24.0}],
            "equipmentReliability": [
                {"equipmentId": "eqp-forklift-2t", "mtbfSec": 7200.0, "mttrSec": 600.0}
            ],
            "replicationCount": 30,
        },
        "dynamicMetrics": {"dailyThroughput": 320.0},
    }


def _congestion(case: CasePackage, scenario_id: str = S02) -> dict[str, Any]:
    from engine.solvers import sensitivity

    return sensitivity.congestion(case, case.scenario(scenario_id), flow_scope=mp.SCOPE_PR_ONLY)


def _draft_case(tmp_path: Path) -> CasePackage:
    import shutil

    target = tmp_path / "case"
    shutil.copytree(CASE_DIR, target)
    return load_case(target)


def test_rework2_blocked_upload_never_changes_current_calculation(tmp_path: Path) -> None:
    """有效 → 无效上传：阻断记录独立留档，当前计算继续使用原有可证明有效的校准。"""
    from engine.adapters.simio_bridge import current_calibration_hashes, import_simio_results
    from engine.storage.sqlite_store import LayoutStore

    case = _draft_case(tmp_path)
    scenario = case.scenario(S02)
    before = _congestion(case)
    assert before["assumptions"]["peakFactor"] == pytest.approx(1.25)
    assert before["summary"]["maxRhoPeak"] == pytest.approx(0.520833)
    assert before["summary"]["redCount"] == 0

    hashes = current_calibration_hashes(case, scenario, flow_scope=mp.SCOPE_PR_ONLY)
    with LayoutStore(tmp_path / "sim.db") as store:
        valid = import_simio_results(
            case,
            scenario,
            json.dumps(_simio_body(hashes)).encode("utf-8"),
            dry_run=False,
            store=store,
            flow_scope=mp.SCOPE_PR_ONLY,
        )
        assert valid["calibrationIsBlocked"] is False
        assert valid["activeViewWritten"] is True

        active = _congestion(load_case(case.case_dir))
        assert active["desSimUsed"] is True
        assert active["calibration"]["verificationStatus"] == "verified"
        assert active["assumptions"]["peakFactor"] == pytest.approx(9.0)
        assert active["assumptions"]["capacitySource"] == "des_sim"
        assert active["summary"]["maxRhoPeak"] == pytest.approx(3.75)
        assert active["summary"]["redCount"] == 3

        # 缺指纹（未核验）上传：阻断、独立留档、不写入生效视图
        missing = _simio_body(hashes)
        missing["inputHashes"].pop("effectiveConfigSha256")
        missing["inputHashes"].pop("demandOverrideSha256")
        blocked = import_simio_results(
            case,
            scenario,
            json.dumps(missing).encode("utf-8"),
            dry_run=False,
            store=store,
            flow_scope=mp.SCOPE_PR_ONLY,
        )
        assert blocked["calibrationStatus"] == "unverified"
        assert blocked["calibrationIsBlocked"] is True
        assert blocked["activeViewWritten"] is False
        archived = json.loads(Path(blocked["archivedReturnPath"]).read_text(encoding="utf-8"))
        assert archived["rawPayload"]["desSim"]["peakFactor"] == pytest.approx(9.0)
        assert archived["declaredKeys"] == ["anchorSha256", "layout2dViewSha256"]

        after = _congestion(load_case(case.case_dir))
        assert after["desSimUsed"] is True
        assert after["calibration"]["verificationStatus"] == "verified"
        assert after["assumptions"]["peakFactor"] == pytest.approx(9.0)
        assert after["summary"]["maxRhoPeak"] == pytest.approx(3.75)
        assert after["summary"]["redCount"] == 3

        # 指纹冲突（过期）上传：同样阻断且不改变当前计算
        conflict = _simio_body(hashes)
        conflict["inputHashes"]["effectiveConfigSha256"] = "a" * 64
        blocked_conflict = import_simio_results(
            case,
            scenario,
            json.dumps(conflict).encode("utf-8"),
            dry_run=False,
            store=store,
            flow_scope=mp.SCOPE_PR_ONLY,
        )
        assert blocked_conflict["calibrationStatus"] == "stale"
        assert blocked_conflict["calibrationIsBlocked"] is True
        assert blocked_conflict["activeViewWritten"] is False

        after_conflict = _congestion(load_case(case.case_dir))
        assert after_conflict["desSimUsed"] is True
        assert after_conflict["assumptions"]["peakFactor"] == pytest.approx(9.0)
        assert after_conflict["summary"]["maxRhoPeak"] == pytest.approx(3.75)


def test_rework2_config_change_invalidates_active_calibration(tmp_path: Path) -> None:
    """有效 → 配置变化 → 重新加载：失效记录的峰值 / 容量 / 日历不得用于当前计算。"""
    from engine.adapters.simio_bridge import current_calibration_hashes, import_simio_results
    from engine.solvers import sensitivity
    from engine.storage.sqlite_store import LayoutStore

    case = _draft_case(tmp_path)
    scenario = case.scenario(S02)
    hashes = current_calibration_hashes(case, scenario, flow_scope=mp.SCOPE_PR_ONLY)
    with LayoutStore(tmp_path / "sim.db") as store:
        valid = import_simio_results(
            case,
            scenario,
            json.dumps(_simio_body(hashes)).encode("utf-8"),
            dry_run=False,
            store=store,
            flow_scope=mp.SCOPE_PR_ONLY,
        )
        assert valid["activeViewWritten"] is True

    # 配置变化：改动平面布局（校准实际依赖的物理输入）
    layout_path = Path(scenario.scenario_dir) / "views" / "layout_2d.json"
    layout = json.loads(layout_path.read_text(encoding="utf-8"))
    layout["placements"][0]["posX"] = float(layout["placements"][0]["posX"]) + 0.5
    layout_path.write_text(json.dumps(layout, ensure_ascii=False, indent=2), encoding="utf-8")

    changed = load_case(case.case_dir)
    report = _congestion(changed)
    assert report["hasDesSim"] is True
    assert report["desSimUsed"] is False
    assert report["calibration"]["verificationStatus"] == "stale"
    assert report["calibration"]["isBlocked"] is True
    assert report["assumptions"]["peakFactor"] == pytest.approx(1.25)
    assert report["assumptions"]["peakFactorSource"] == "assumptions.json:conceptualPeakFactor"
    assert report["assumptions"]["capacitySource"] == "default_reference"
    assert report["assumptions"]["shiftCalendar"] is None
    assert report["equipmentReliability"] == []
    assert any("不得用于当前计算" in warning for warning in report["warnings"])

    # 与「完全没有 Simio 视图」的对照逐位一致
    control_scenario = changed.scenario(S02)
    without = sensitivity.congestion(
        changed,
        replace(
            control_scenario,
            views={k: v for k, v in control_scenario.views.items() if k != "des_sim"},
        ),
        flow_scope=mp.SCOPE_PR_ONLY,
    )
    assert report["summary"] == without["summary"]
    assert report["edgeCongestion"] == without["edgeCongestion"]


def test_rework2_legacy_backfilled_row_is_not_verified() -> None:
    """旧版已补填 ``boundHashes`` 但原始来源仅声明锚点与布局：不得判为已核验。"""
    from engine.adapters.simio_bridge import calibration_state_for_run

    current = {
        "anchorSha256": "a",
        "layout2dViewSha256": "l",
        "effectiveConfigSha256": "c",
        "demandOverrideSha256": None,
    }
    row = {
        "anchorSha256": "a",
        "layoutSha256": "l",
        "effectiveConfigSha256": "c",
        "demandOverrideSha256": "",
        "payload": {
            "policyVersion": mp.POLICY_VERSION,
            "sourceInputHashes": {"anchorSha256": "a", "layout2dViewSha256": "l"},
            "boundHashes": {
                "anchorSha256": "a",
                "layout2dViewSha256": "l",
                "effectiveConfigSha256": "c",
                "demandOverrideSha256": None,
            },
            "hasUnverifiedConfig": True,
        },
    }
    state = calibration_state_for_run(row, current)
    assert state["verificationStatus"] == "unverified"
    assert state["isBlocked"] is True
    assert state["declaredKeys"] == ["anchorSha256", "layout2dViewSha256"]
    assert "effectiveConfigSha256" in state["missingKeys"]

    # 对照：来源确实声明了全部指纹的记录仍可核验通过
    verified_row = dict(
        row,
        payload={
            "policyVersion": mp.POLICY_VERSION,
            "boundHashKeysDeclared": [
                "anchorSha256",
                "layout2dViewSha256",
                "effectiveConfigSha256",
                "demandOverrideSha256",
            ],
            "boundHashes": {
                "anchorSha256": "a",
                "layout2dViewSha256": "l",
                "effectiveConfigSha256": "c",
                "demandOverrideSha256": None,
            },
        },
    )
    verified = calibration_state_for_run(verified_row, current)
    assert verified["verificationStatus"] == "verified"
    assert verified["isBlocked"] is False


# ---------------------------------------------------------------------------
# 4. 历史记录阻断标志：只有旧字段的消费端也必须被阻断
# ---------------------------------------------------------------------------


def _api_client(tmp_path: Path) -> tuple[Any, Any]:
    from fastapi.testclient import TestClient

    from web.api.deps import Settings, get_settings
    from web.api.main import app

    settings = Settings(
        project_root=PROJECT_ROOT,
        benchmarks_dir=PROJECT_ROOT / "cases" / "benchmarks",
        examples_dir=PROJECT_ROOT / "cases" / "examples",
        workspaces_dir=tmp_path / "workspaces",
        db_path=tmp_path / "layout.db",
    )
    app.dependency_overrides[get_settings] = lambda: settings
    return TestClient(app), settings


def test_rework2_unverified_review_gives_legacy_blocking_signal(raw_case: CasePackage) -> None:
    """未核验历史签认：``isStale`` 也必须为真（原因区分保留在 ``verificationStatus``）。"""
    from engine.ai_governance.reviewer import present, review_summary
    from engine.solvers.evaluator import evaluate_scenario

    case = _with_meta(raw_case, defaultPhysicalFlowScope=mp.SCOPE_PR_ONLY)
    report = evaluate_scenario(case, case.scenario(S02), flow_scope=mp.SCOPE_PR_ONLY)
    hashes = dict(report.input_hashes)
    review = {
        "reviewId": "rev-rework2",
        "caseId": case.case_id,
        "scenarioId": S02,
        "receiptId": report.receipt["receiptId"],
        "createdAt": "2026-12-25T00:00:00+08:00",
        "updatedAt": "2026-12-25T00:00:00+08:00",
        "reviewMode": "deterministic_only",
        "gateStatus": "pending",
        "boundHashes": dict(hashes),
        "mandatoryFindingIds": [],
        "acknowledgments": {},
        "modules": {},
    }

    verified = present(review, hashes)
    assert verified["verificationStatus"] == "verified"
    assert verified["isStale"] is False
    assert verified["isBlocked"] is False

    unverified_review = dict(review)
    unverified_review["boundHashes"] = {
        key: value for key, value in hashes.items() if key != "effectiveConfigSha256"
    }
    unverified = present(unverified_review, hashes)
    assert unverified["verificationStatus"] == "unverified_history"
    assert unverified["isStale"] is True
    assert unverified["isBlocked"] is True
    assert unverified["gateStatus"] == "stale"
    assert review_summary(unverified_review, hashes)["isStale"] is True

    stale_current = dict(hashes, layout2dViewSha256="f" * 64)
    stale = present(review, stale_current)
    assert stale["verificationStatus"] == "stale"
    assert stale["isStale"] is True
    assert stale["isBlocked"] is True


def test_rework2_api_legacy_blocking_across_surfaces(tmp_path: Path) -> None:
    """详情 / 列表 / 比较 / 拥堵四类响应：未核验记录一律给出保守阻断信号。"""
    import sqlite3

    from engine.contracts import compute_input_hashes
    from engine.storage.sqlite_store import LayoutStore
    from web.api.deps import resolve_case, resolve_scenario
    from web.api.jobs import shutdown_job_managers

    client, settings = _api_client(tmp_path)
    draft_id = "draft-rework2"
    try:
        cloned = client.post(
            f"/api/cases/{CASE_ID}/scenarios/{S02}/clone",
            json={"newScenarioId": draft_id, "scenarioName": "复审草稿", "description": "pytest"},
        )
        assert cloned.status_code == 201, cloned.text

        # 正常签认流程不受影响
        created = client.post(
            f"/api/cases/{CASE_ID}/scenarios/{draft_id}/governance/review",
            json={"flowScope": "legacy_all_sum"},
        )
        assert created.status_code == 201, created.text
        review_id = created.json()["reviewId"]
        detail = client.get(f"/api/governance/reviews/{review_id}").json()
        assert detail["verificationStatus"] == "verified"
        assert detail["isStale"] is False

        # 库内记录改为「原始仅声明锚点与布局」（旧版补填场景）
        connection = sqlite3.connect(settings.db_path)
        try:
            payload = json.loads(
                connection.execute(
                    "SELECT payload FROM governance_reviews WHERE review_id=?", (review_id,)
                ).fetchone()[0]
            )
            payload["boundHashes"].pop("effectiveConfigSha256", None)
            connection.execute(
                "UPDATE governance_reviews SET payload=? WHERE review_id=?",
                (json.dumps(payload, ensure_ascii=False), review_id),
            )
            connection.commit()
        finally:
            connection.close()

        blocked_detail = client.get(f"/api/governance/reviews/{review_id}").json()
        assert blocked_detail["verificationStatus"] == "unverified_history"
        assert blocked_detail["isStale"] is True
        assert blocked_detail["isBlocked"] is True

        listing = client.get(
            f"/api/cases/{CASE_ID}/scenarios/{draft_id}/governance/reviews"
        ).json()
        assert listing["reviews"][0]["isStale"] is True
        assert listing["reviews"][0]["verificationStatus"] == "unverified_history"

        # Simio 记录：只有旧字段、来源仅声明锚点与布局
        locator = resolve_case(settings, CASE_ID)
        ref = resolve_scenario(locator, draft_id)
        current = compute_input_hashes(ref.package.case_dir, ref.scenario.scenario_dir)
        store = LayoutStore(settings.db_path)
        try:
            store.save_simio_run(
                {
                    "runId": "simio-legacy-rework2",
                    "caseId": CASE_ID,
                    "scenarioId": draft_id,
                    "sourceRunId": "legacy-run",
                    "modelVersion": "Simio 15.2",
                    "sourceTimestamp": "2026-12-25T00:00:00+08:00",
                    "anchorSha256": current["anchorSha256"],
                    "layoutSha256": current["layout2dViewSha256"],
                    "effectiveConfigSha256": current["effectiveConfigSha256"],
                    "demandOverrideSha256": "",
                    "payload": {
                        "policyVersion": mp.POLICY_VERSION,
                        "sourceInputHashes": {
                            "anchorSha256": current["anchorSha256"],
                            "layout2dViewSha256": current["layout2dViewSha256"],
                        },
                        "boundHashes": {
                            "anchorSha256": current["anchorSha256"],
                            "layout2dViewSha256": current["layout2dViewSha256"],
                            "effectiveConfigSha256": current["effectiveConfigSha256"],
                            "demandOverrideSha256": None,
                        },
                        "hasUnverifiedConfig": True,
                        "dynamicMetrics": {"avgWip": 18.5},
                    },
                    "storedAt": "2026-12-25T00:00:00+08:00",
                }
            )
        finally:
            store.close()

        compare = client.post(
            f"/api/cases/{CASE_ID}/compare",
            json={"scenarioIds": [draft_id], "flowScope": "legacy_all_sum"},
        )
        assert compare.status_code == 200, compare.text
        record = compare.json()["simioByScenario"][draft_id]
        assert record["calibrationStatus"] == "unverified"
        assert record["isBlocked"] is True
        assert record["isStale"] is True

        congestion = client.post(
            f"/api/cases/{CASE_ID}/scenarios/{draft_id}/congestion",
            json={"flowScope": "legacy_all_sum"},
        )
        assert congestion.status_code == 200, congestion.text
        body = congestion.json()
        assert body["simioVerificationStatus"] == "unverified"
        assert body["simioIsBlocked"] is True
        assert body["simioStale"] is True
        assert body["simioCalibrationStatus"] == "unverified"
    finally:
        shutdown_job_managers(wait=True)


def test_rework2_readonly_latest_signoff_query(tmp_path: Path) -> None:
    """规范建议 #2：只读「最新签认」查询不建库、无表返回 None、同秒取最后写入。"""
    import sqlite3

    from engine.storage.sqlite_store import LayoutStore, latest_governance_review_readonly

    missing = tmp_path / "missing.db"
    assert latest_governance_review_readonly(missing, CASE_ID, S02) is None
    assert not missing.exists()

    empty = tmp_path / "empty.db"
    connection = sqlite3.connect(empty)
    connection.execute("CREATE TABLE unrelated (x INTEGER)")
    connection.commit()
    connection.close()
    assert latest_governance_review_readonly(empty, CASE_ID, S02) is None

    db_path = tmp_path / "layout.db"
    store = LayoutStore(db_path)
    try:
        for index in range(2):
            store.save_governance_review(
                {
                    "reviewId": f"rev-{index}",
                    "caseId": CASE_ID,
                    "scenarioId": S02,
                    "receiptId": "rcpt-test",
                    "createdAt": "2026-12-25T00:00:00+08:00",
                    "updatedAt": "2026-12-25T00:00:00+08:00",
                    "reviewMode": "deterministic_only",
                    "gateStatus": "pending",
                    "boundHashes": {},
                }
            )
        expected = store.latest_governance_review(CASE_ID, S02)
    finally:
        store.close()

    assert expected is not None
    latest = latest_governance_review_readonly(db_path, CASE_ID, S02)
    assert latest is not None
    assert latest["reviewId"] == "rev-1"
    assert latest["reviewId"] == expected["reviewId"]
    assert latest_governance_review_readonly(db_path, CASE_ID, "s01_baseline") is None


def test_rework2_ranking_choice_stays_out_of_calibration_validity(tmp_path: Path) -> None:
    """排名指标选择留在回执：改默认排名指标不得让已核验校准失效。"""
    from engine.adapters.simio_bridge import current_calibration_hashes, import_simio_results
    from engine.storage.sqlite_store import LayoutStore

    case = _draft_case(tmp_path)
    scenario = case.scenario(S02)
    hashes = current_calibration_hashes(case, scenario, flow_scope=mp.SCOPE_PR_ONLY)
    with LayoutStore(tmp_path / "sim.db") as store:
        result = import_simio_results(
            case,
            scenario,
            json.dumps(_simio_body(hashes)).encode("utf-8"),
            dry_run=False,
            store=store,
            flow_scope=mp.SCOPE_PR_ONLY,
        )
        assert result["activeViewWritten"] is True

    case_yaml = Path(case.case_dir) / "case.yaml"
    text = case_yaml.read_text(encoding="utf-8")
    case_yaml.write_text(
        text + "\ndefaultRankingMetric: tvdActualFt\n", encoding="utf-8"
    )

    report = _congestion(load_case(case.case_dir))
    assert report["desSimUsed"] is True
    assert report["calibration"]["verificationStatus"] == "verified"
    assert report["assumptions"]["peakFactor"] == pytest.approx(9.0)


# ---------------------------------------------------------------------------
# 8. 回执 Schema：新字段存在时校验内部类型 / 状态枚举 / 错误数组
# ---------------------------------------------------------------------------


def _receipt(raw_case: CasePackage, scope: str = mp.SCOPE_PR_ONLY) -> dict[str, Any]:
    from engine.solvers.evaluator import evaluate_scenario

    case = _with_meta(raw_case, defaultPhysicalFlowScope=scope)
    report = evaluate_scenario(case, case.scenario(S02), flow_scope=scope)
    return copy.deepcopy(report.receipt)


def test_rework2_receipt_schema_rejects_wrong_types(raw_case: CasePackage) -> None:
    """三组负例：周期数字段改字符串、状态改整数、错误数组改字符串均必须被拦截。"""
    from engine.contracts import validate_receipt

    baseline = _receipt(raw_case)
    assert validate_receipt(baseline) == []

    periods_as_text = copy.deepcopy(baseline)
    periods_as_text["configSnapshot"]["periodsPerYear"] = "250"
    issues = validate_receipt(periods_as_text)
    assert issues, "periodsPerYear 改为字符串必须被拦截"
    assert any("periodsPerYear" in issue.path for issue in issues)

    status_as_int = copy.deepcopy(baseline)
    status_as_int["metricSummary"]["physicalAggregateStatus"] = 1
    issues = validate_receipt(status_as_int)
    assert issues, "physicalAggregateStatus 改为整数必须被拦截"
    assert any("physicalAggregateStatus" in issue.path for issue in issues)

    errors_as_text = copy.deepcopy(baseline)
    errors_as_text["metricSummary"]["periodConversionErrors"] = "none"
    issues = validate_receipt(errors_as_text)
    assert issues, "periodConversionErrors 改为字符串必须被拦截"
    assert any("periodConversionErrors" in issue.path for issue in issues)

    # 状态枚举：非枚举字符串同样拦截
    status_unknown = copy.deepcopy(baseline)
    status_unknown["metricSummary"]["physicalAggregateStatus"] = "looks_fine"
    assert validate_receipt(status_unknown), "非枚举状态必须被拦截"

    # 错误数组元素必须是对象且含必填键
    error_item = copy.deepcopy(baseline)
    error_item["metricSummary"]["periodConversionErrors"] = [{"fromPeriod": 1}]
    assert validate_receipt(error_item), "错误数组元素类型错误必须被拦截"


def test_rework2_receipt_schema_keeps_old_and_legal_payloads_valid(raw_case: CasePackage) -> None:
    """旧七键回执、合法空值与历史模式回执仍可读。"""
    from engine.contracts import validate_receipt

    baseline = _receipt(raw_case)
    assert validate_receipt(baseline) == []

    old = copy.deepcopy(baseline)
    old.pop("configSnapshot", None)
    old.pop("metricSummary", None)
    old.pop("policyVersion", None)
    assert validate_receipt(old) == [], "旧回执必须仍可读"

    legal_nulls = copy.deepcopy(baseline)
    legal_nulls["metricSummary"]["resolvedScope"] = None
    legal_nulls["metricSummary"]["periodConversionErrors"] = []
    legal_nulls["metricSummary"]["periodConversionsApplied"] = []
    legal_nulls["configSnapshot"]["rankingMetric"] = None
    legal_nulls["configSnapshot"]["effectiveObjectiveMode"] = None
    for entry in legal_nulls["metricSummary"]["metricAvailability"].values():
        entry["reason"] = None
    assert validate_receipt(legal_nulls) == [], "合法空值必须通过"

    legacy = _receipt(raw_case, mp.SCOPE_LEGACY_ALL_SUM)
    assert legacy["metricSummary"]["isLegacyReplay"] is True
    assert validate_receipt(legacy) == [], "历史兼容复现口径回执必须通过"


# ---------------------------------------------------------------------------
# 2. 无有效需求 / 仅 X 意见 / 来源不存在 / 全部断路：候选一律不可推荐
# ---------------------------------------------------------------------------


def _solver_opt(raw_case: CasePackage, scenario_id: str = S02) -> dict[str, Any]:
    return copy.deepcopy(raw_case.scenario(scenario_id).view("solver_opt"))


def _flow_specs(raw_case: CasePackage, flow_type: str) -> list[dict[str, Any]]:
    return [
        copy.deepcopy(flow)
        for flow in raw_case.anchors["materialFlowSpecs"]
        if str(flow.get("flowType")) == flow_type
    ]


def _assert_all_ineligible(result: Any, *, expect_reason: str) -> None:
    assert result.candidates, "仍应产出候选（只是不得推荐）"
    assert all(not item.is_eligible_for_recommendation for item in result.candidates)
    assert result.solver_stats["hasEligibleCandidate"] is False
    assert result.solver_stats["ineligibleCandidateCount"] == len(result.candidates)
    for item in result.candidates:
        assert any(expect_reason in reason for reason in item.ineligible_reasons), item.ineligible_reasons


def test_rework2_no_valid_demand_never_recommends(raw_case: CasePackage) -> None:
    """无有效需求、仅 X 意见、选择不存在的来源：所有候选不可推荐且汇总资格为假。"""
    from engine.solvers.optimizer import optimize

    scenario = raw_case.scenario(S02)
    solver_opt = _solver_opt(raw_case)

    no_demand = replace(raw_case, anchors={**raw_case.anchors, "materialFlowSpecs": []})
    for scope in (None, mp.SCOPE_PR_ONLY):
        result = optimize(
            no_demand, scenario, solver_opt, flow_scope=scope, computed_at=FIXED_COMPUTED_AT
        )
        _assert_all_ineligible(result, expect_reason="没有有效需求")

    x_only = replace(
        raw_case,
        anchors={
            **raw_case.anchors,
            "materialFlowSpecs": [
                dict(flow, closenessGrade="X") for flow in _flow_specs(raw_case, "subjective_opinion")
            ],
        },
    )
    x_result = optimize(
        x_only, scenario, solver_opt, flow_scope=None, computed_at=FIXED_COMPUTED_AT
    )
    _assert_all_ineligible(x_result, expect_reason="没有有效需求")

    pr_only_case = replace(
        raw_case,
        anchors={**raw_case.anchors, "materialFlowSpecs": _flow_specs(raw_case, "process_routing")},
    )
    missing_source = optimize(
        pr_only_case,
        scenario,
        solver_opt,
        flow_scope=mp.SCOPE_FT_ONLY,
        computed_at=FIXED_COMPUTED_AT,
    )
    _assert_all_ineligible(missing_source, expect_reason="没有有效需求")

    # 对照：有效需求且费用恰为零的候选仍须可用
    control = optimize(
        raw_case, scenario, solver_opt, flow_scope=mp.SCOPE_PR_ONLY, computed_at=FIXED_COMPUTED_AT
    )
    assert control.candidates
    assert all(item.is_eligible_for_recommendation for item in control.candidates)
    assert control.solver_stats["hasEligibleCandidate"] is True


def test_rework2_pareto_filters_eligibility_before_comparing_scores(raw_case: CasePackage) -> None:
    """逐档先筛资格再比较得分；无合格点时前沿为空、诊断留在 allBudgetPoints。"""
    from engine.solvers.pareto import ParetoPoint, _select_level_point, optimize_pareto

    def _point(metric_value: float, eligible: bool) -> ParetoPoint:
        return ParetoPoint(
            budget_level=0.0,
            relocation_investment=0.0,
            corridor_investment=0.0,
            total_investment=0.0,
            metric_name="tvdActualPr",
            metric_value=metric_value,
            relocated_role_ids=[],
            opened_corridors=[],
            candidate=None,  # type: ignore[arg-type]
            annual_opex_saving=None,
            payback_years=None,
            is_eligible_for_recommendation=eligible,
            ineligible_reasons=[] if eligible else ["断路"],
        )

    # 同预算两个走廊组合：断路低分不得挤掉可达解
    broken_low = _point(1.0, False)
    reachable = _point(50.0, True)
    assert _select_level_point([broken_low, reachable]) is reachable
    assert _select_level_point([broken_low]) is broken_low  # 仅作诊断
    assert _select_level_point([]) is None

    scenario = raw_case.scenario(S02)
    solver_opt = _solver_opt(raw_case)
    result = optimize_pareto(
        raw_case,
        scenario,
        solver_opt,
        flow_scope=mp.SCOPE_PR_ONLY,
        pareto_metric="tvdActualPr",
        budget_levels=[0.0],
        max_open_corridors=0,
        computed_at=FIXED_COMPUTED_AT,
    )
    assert result.frontier, "有效需求下前沿不得为空"
    assert all(point.is_eligible_for_recommendation for point in result.frontier)
    zero_investment = [point for point in result.all_points if point.total_investment == 0.0]
    assert zero_investment, "费用恰为零的对照点必须保留"
    assert all(point.is_eligible_for_recommendation for point in zero_investment)

    # 全部断路（故障注入）时前沿为空、诊断留在 allBudgetPoints：
    # 集成断言见 ``tests/test_pareto.py::test_fault_injection_forces_economics_to_none``


# ---------------------------------------------------------------------------
# 7. 预检 / 普通寻优 / Pareto 内层对范围与权重的合并顺序一致
# ---------------------------------------------------------------------------


def _pure_su_weights() -> dict[str, float]:
    return {
        "tvdActual": 0.0,
        "subjectivePreference": 1.0,
        "handlingHours": 0.0,
        "crossings": 0.0,
        "relocationPenalty": 0.0,
    }


def _mixed_weights() -> dict[str, float]:
    return {
        "tvdActual": 1.0,
        "subjectivePreference": 1.0,
        "handlingHours": 0.0,
        "crossings": 0.0,
        "relocationPenalty": 0.0,
    }


def test_rework2_pure_su_objective_not_blocked_by_physical_ambiguity(
    raw_case: CasePackage,
) -> None:
    """纯 SU 目标不依赖物理选源：引擎与接口预检都不得因 PR/FT 歧义拦截。"""
    from types import SimpleNamespace

    from engine.solvers.optimizer import optimize
    from web.api.routers.optimize import _precheck_physical_scope

    scenario = raw_case.scenario(S02)
    result = optimize(
        raw_case,
        scenario,
        {**_solver_opt(raw_case), "objectiveWeights": _pure_su_weights()},
        computed_at=FIXED_COMPUTED_AT,
    )
    assert result.status == "completed"
    assert result.candidates
    assert result.objective_policy["effectiveObjectiveMode"] == "subjective_only"
    assert result.logistics_scope["resolvedScope"] == "subjective_only"

    ref = SimpleNamespace(package=raw_case, scenario=scenario)
    assert _precheck_physical_scope(ref, None, None, requested_weights=_pure_su_weights()) is None

    with pytest.raises(mp.MetricPolicyError):
        _precheck_physical_scope(ref, None, None, requested_weights=_mixed_weights())


def test_rework2_mixed_objective_without_physical_source_is_explicit(raw_case: CasePackage) -> None:
    """混合目标需要物理来源：歧义时拒绝，完全没有物理流线时显式记录（不得静默丢弃）。"""
    from engine.solvers.optimizer import optimize

    scenario = raw_case.scenario(S02)
    with pytest.raises(mp.MetricPolicyError) as ambiguous:
        optimize(
            raw_case,
            scenario,
            {**_solver_opt(raw_case), "objectiveWeights": _mixed_weights()},
            computed_at=FIXED_COMPUTED_AT,
        )
    assert ambiguous.value.error_code == mp.CODE_AMBIGUOUS_PR_FT_OVERLAP

    su_only = replace(
        raw_case,
        anchors={
            **raw_case.anchors,
            "materialFlowSpecs": _flow_specs(raw_case, "subjective_opinion"),
        },
    )
    explicit = optimize(
        su_only,
        scenario,
        {**_solver_opt(raw_case), "objectiveWeights": _mixed_weights()},
        computed_at=FIXED_COMPUTED_AT,
    )
    assert explicit.objective_policy["effectiveObjectiveMode"] == "subjective_only"
    assert any("物理权重未生效" in warning for warning in explicit.warnings), explicit.warnings


def test_rework2_pareto_top_level_scope_wins_over_nested(raw_case: CasePackage) -> None:
    """顶层显式范围与嵌套声明冲突：顶层优先，且与「去掉嵌套冲突」逐档一致。"""
    from engine.solvers.pareto import optimize_pareto

    scenario = raw_case.scenario(S02)
    solver_opt = _solver_opt(raw_case)
    nested = {**solver_opt, "physicalDistanceScope": mp.SCOPE_PR_ONLY}

    conflict = optimize_pareto(
        raw_case,
        scenario,
        nested,
        flow_scope=mp.SCOPE_FT_ONLY,
        pareto_metric="objectiveScore",
        budget_levels=[0.0, 50000.0],
        mip_backend="ortools",
        computed_at=FIXED_COMPUTED_AT,
    ).to_dict()
    clean = optimize_pareto(
        raw_case,
        scenario,
        solver_opt,
        flow_scope=mp.SCOPE_FT_ONLY,
        pareto_metric="objectiveScore",
        budget_levels=[0.0, 50000.0],
        mip_backend="ortools",
        computed_at=FIXED_COMPUTED_AT,
    ).to_dict()

    conflict_values = [point["metricValue"] for point in conflict["allBudgetPoints"]]
    clean_values = [point["metricValue"] for point in clean["allBudgetPoints"]]
    assert conflict_values == clean_values
    assert all(
        sub["innerPhysicalDistanceScope"] == mp.SCOPE_FT_ONLY
        and sub["resolvedScope"] == mp.SCOPE_FT_ONLY
        for sub in conflict["solverStats"]["subSolves"]
    )
    assert any("顶层优先" in warning for warning in conflict["warnings"])


def test_rework2_pareto_per_budget_matches_sub_solve_params_and_snapshot(
    raw_case: CasePackage,
) -> None:
    """每个预算档：实际评分、基线、经济指标、子任务参数与快照必须一致。"""
    from engine.solvers.pareto import optimize_pareto

    merged = _with_meta(raw_case, prFtOverlapStatus="disjoint_confirmed")
    scenario = merged.scenario(S02)
    result = optimize_pareto(
        merged,
        scenario,
        _solver_opt(merged),
        pareto_metric="tvdActualFt",
        budget_levels=[0.0, 50000.0],
        mip_backend="ortools",
        computed_at=FIXED_COMPUTED_AT,
    ).to_dict()

    points = result["allBudgetPoints"]
    subs = result["solverStats"]["subSolves"]
    assert len(points) == len(subs) == 2
    assert [point["metricValue"] for point in points] == [780.0, 270.0]
    assert result["baseline"]["metrics"]["tvdActualFt"] == pytest.approx(780.0)

    for point, sub in zip(points, subs):
        assert sub["budgetLevel"] == point["budgetLevel"]
        assert sub["paretoMetric"] == point["metricName"] == "tvdActualFt"
        assert sub["resolvedScope"] == mp.SCOPE_FT_ONLY
        assert sub["effectiveObjectiveMode"] == "physical_only"
        assert sub["innerObjectiveWeights"]["tvdActual"] == 1.0
        assert sub["innerObjectiveWeights"]["subjectivePreference"] == 0.0
        assert point["receipt"]["metrics"]["tvdActualFt"] == pytest.approx(point["metricValue"])
        assert point["annualOpexSaving"] is not None
        assert point["receipt"]["configSnapshot"]["effectiveLogisticsScope"] == mp.SCOPE_FT_ONLY
        assert point["isEligibleForRecommendation"] is True


def test_rework2_pareto_pure_su_sub_solves_are_not_mixed(raw_case: CasePackage) -> None:
    """纯 SU 的 Pareto 子任务：口径与目标模式都必须是 subjective_only（不得记成 mixed）。"""
    from engine.solvers.pareto import optimize_pareto

    merged = _with_meta(raw_case, prFtOverlapStatus="disjoint_confirmed")
    result = optimize_pareto(
        merged,
        merged.scenario(S02),
        _solver_opt(merged),
        pareto_metric="tvdActualSu",
        budget_levels=[0.0],
        mip_backend="ortools",
        computed_at=FIXED_COMPUTED_AT,
    ).to_dict()

    assert [point["metricValue"] for point in result["allBudgetPoints"]] == [135.0]
    for sub in result["solverStats"]["subSolves"]:
        assert sub["resolvedScope"] == "subjective_only"
        assert sub["effectiveObjectiveMode"] == "subjective_only"
