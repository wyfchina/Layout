"""阶段 7A-1 独立复审（针对**第七轮返修**）的永久回归测试（3 项返修）。

对应复审意见的三项必修问题：

- 规格 1：``flowCategory`` 归属**未知**必须保守处理——缺失、空白以及**任何不属于 PR / FT / SU
  的取值**（如 ``"XYZ"``）一律按未知处理，视为影响全部类别；``metric_policy`` 的门禁与
  ``period_switch`` 的范围内换算错误都不得把非法类别当成普通类别而漏过。
- 规格 2：切周期预检的 ``equivalenceStatus`` 必须**先过数据完整性门禁**——存在不完整指标 /
  范围内换算错误 / 无有效数据时，即使同时存在年度差异或显式日历变更，也只能返回
  ``undetermined``，不得误报为「确定不等效」。
- 规格 3：API 目标权重必须拒绝**非有限数**（NaN / ±Infinity，含 ``1e999`` 这类超大指数输入）；
  共享权重解析入口与配置摘要入口同样必须有防御检查，不得让非标准 ``Infinity`` 进入快照序列化。

约束：只用内存对象、基准案例的临时副本与临时目录；不连接真实 ``output/layout.db``、
不写仓库、不改冻结资产、不静默改既有断言。
"""

from __future__ import annotations

import copy
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from engine.parsers.case_loader import CasePackage, load_case
from engine.solvers import evaluator as ev
from engine.solvers import metric_policy as mp
from engine.solvers import period_switch as ps
from web.api.schemas import OptimizeRequest, ParetoOptimizeRequest

ROOT = Path(__file__).resolve().parents[1]
CASE_DIR = ROOT / "cases" / "benchmarks" / "bm_mfg_wh_01"
S02 = "s02_improved"
FIXED_COMPUTED_AT = "2026-12-25T06:30:00+08:00"

#: 年度等效判定涉及的指标键（与 ``period_switch.EQUIVALENCE_METRIC_KEYS`` 同源）
EQUIVALENCE_KEYS = (
    "tvdActualPr",
    "tvdActualFt",
    "handlingHoursByEquipment",
    "requiredFleetByEquipment",
    "annualOpex",
)


# ---------------------------------------------------------------------------
# 夹具与工具
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def raw_case() -> CasePackage:
    """基准案例原样加载：``prFtOverlapStatus`` 缺省 → PR/FT 未确认互不重叠。"""
    return load_case(CASE_DIR)


def _scoped(case: CasePackage, scope: str) -> CasePackage:
    return replace(case, case_meta={**case.case_meta, "defaultPhysicalFlowScope": scope})


def _weekly_materials_case(case: CasePackage) -> CasePackage:
    """把前两种物料改为周产量、案例仍按日且缺换算表 → PR 流线换算缺失。"""
    anchors = copy.deepcopy(case.anchors)
    for material in anchors["materialDefinitions"][:2]:
        material["periodUnit"] = "per_week"
    return replace(case, anchors=anchors)


def _evaluate(case: CasePackage, scenario_id: str, scope: str):
    return ev.evaluate_scenario(
        _scoped(case, scope),
        case.scenario(scenario_id),
        flow_scope=scope,
        computed_at=FIXED_COMPUTED_AT,
    )


class _ReceiptResult:
    """仅供排名策略读取的最小结果外壳（历史 / 异常回执回放用）。"""

    def __init__(self, receipt: dict[str, Any]) -> None:
        self.receipt = receipt
        self.scenario_id = str(receipt.get("scenarioId") or "")
        self.violations = list(receipt.get("violations") or [])


def _complete_availability() -> dict[str, dict[str, Any]]:
    return {
        key: {"available": True, "sourcePresent": True, "dataComplete": True}
        for key in EQUIVALENCE_KEYS
    }


def _stub_receipt(
    *,
    active_types: list[str],
    conversion_errors: list[dict[str, Any]] | None = None,
    availability: dict[str, dict[str, Any]] | None = None,
    pr_distance: float = 100.0,
    ft_distance: float = 50.0,
    opex: float = 1000.0,
) -> dict[str, Any]:
    """切周期预检用的最小回执（只保留预检读取的字段）。"""
    return {
        "receiptId": "stub-receipt",
        "scenarioId": S02,
        "configSnapshot": {
            "evaluationPeriod": "per_day",
            "periodWorkHours": 8.0,
            "periodsPerYear": 250.0,
        },
        "metrics": {
            "tvdActualPr": pr_distance,
            "tvdActualFt": ft_distance,
            "tvdActualSu": None,
            "handlingHoursByEquipment": {"E1": 10.0},
            "requiredFleetByEquipment": {"E1": 1.0},
            "annualOpex": opex,
        },
        "metricSummary": {
            "activePhysicalFlowTypes": list(active_types),
            "periodConversionErrors": list(conversion_errors or []),
            "periodConversionsApplied": [],
            "metricAvailability": availability or _complete_availability(),
            "physicalAggregateStatus": ev.AGGREGATE_OK,
        },
    }


def _install_stub(monkeypatch: pytest.MonkeyPatch, receipts: list[dict[str, Any]]) -> None:
    """按调用顺序替换 ``period_switch.evaluate_scenario``（预检只读回执，不落盘）。"""
    calls = {"n": 0}

    class _StubResult:
        def __init__(self, receipt: dict[str, Any]) -> None:
            self.receipt = receipt

    def _fake(case: Any, scenario: Any, **kwargs: Any) -> _StubResult:
        index = min(calls["n"], len(receipts) - 1)
        calls["n"] += 1
        return _StubResult(receipts[index])

    monkeypatch.setattr(ps, "evaluate_scenario", _fake)


# ---------------------------------------------------------------------------
# 规格 1：未知 / 非法 flowCategory 一律保守处理
# ---------------------------------------------------------------------------


def test_rework8_illegal_flow_category_normalizes_to_unknown() -> None:
    """任何不属于 PR / FT / SU 的取值（含非空非法值）都必须归为未知。"""
    unknown = (mp.UNKNOWN_CONVERSION_CATEGORY, False)
    assert mp.normalize_conversion_category("XYZ") == mp.UNKNOWN_CONVERSION_CATEGORY
    assert mp.normalize_conversion_category("") == mp.UNKNOWN_CONVERSION_CATEGORY
    assert mp.normalize_conversion_category(None) == mp.UNKNOWN_CONVERSION_CATEGORY
    assert mp.normalize_conversion_category(" pr ") == "PR"
    assert mp.normalize_conversion_category("ft") == "FT"

    assert mp.conversion_error_scopes(
        [{"flowCategory": "XYZ", "errorCode": mp.CODE_PERIOD_CONVERSION_MISSING}]
    ) == (unknown,)
    assert mp.conversion_error_scopes([{"flowCategory": "  "}]) == (unknown,)
    assert mp.conversion_error_scopes([{"flowCategory": None}]) == (unknown,)
    assert mp.conversion_error_scopes([{"flowCategory": 123}]) == (unknown,)
    # 条目结构异常（非字典）同样按未知保守处理，不得静默放行
    assert mp.conversion_error_scopes(["非字典条目"]) == (unknown,)

    # 已知类别仍按原口径归属（大小写 / 空白归一）
    assert mp.conversion_error_scopes([{"flowCategory": " pr "}]) == (("PR", False),)
    assert mp.conversion_error_scopes([{"flowCategory": "ft"}]) == (("FT", False),)
    assert mp.conversion_error_scopes(
        [{"flowCategory": "SU", "errorCode": mp.CODE_PERIOD_CONVERSION_CONFLICT}]
    ) == (("SU", True),)
    # 无条目且无布尔标记：没有任何换算错误
    assert mp.conversion_error_scopes([]) == ()
    assert mp.conversion_error_scopes(None) == ()


def test_rework8_illegal_flow_category_blocks_ranking_conservatively(
    raw_case: CasePackage,
) -> None:
    """非法类别（如 ``"XYZ"``）必须保守阻断排名，不得被当成普通类别而漏过。"""
    broken = _weekly_materials_case(raw_case)
    result = _evaluate(broken, S02, mp.SCOPE_FT_ONLY)
    receipt = copy.deepcopy(result.receipt)
    for error in receipt["metricSummary"]["periodConversionErrors"]:
        error["flowCategory"] = "XYZ"

    policy = mp.resolve_ranking_policy(
        [_ReceiptResult(receipt)],
        [_scoped(broken, mp.SCOPE_FT_ONLY).case_meta],
    )
    assert policy["activeMetricKey"] == "tvdActualFt"
    eligibility = policy["eligibility"][S02]
    assert eligibility["isEligibleForRanking"] is False
    assert any("跨周期换算缺失" in reason for reason in eligibility["ineligibleReasons"])
    assert policy["recommendedScenarioIds"] == []


def test_rework8_known_out_of_scope_category_still_does_not_block(
    raw_case: CasePackage,
) -> None:
    """对照：已知且在范围外的类别（仅 FT 口径下的 PR）仍不得连坐。"""
    broken = _weekly_materials_case(raw_case)
    result = _evaluate(broken, S02, mp.SCOPE_FT_ONLY)
    receipt = copy.deepcopy(result.receipt)
    for error in receipt["metricSummary"]["periodConversionErrors"]:
        error["flowCategory"] = "PR"

    policy = mp.resolve_ranking_policy(
        [_ReceiptResult(receipt)],
        [_scoped(broken, mp.SCOPE_FT_ONLY).case_meta],
    )
    eligibility = policy["eligibility"][S02]
    assert eligibility["isEligibleForRanking"] is True
    assert eligibility["ineligibleReasons"] == []


def test_rework8_period_switch_treats_illegal_category_as_in_scope(
    raw_case: CasePackage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """切周期预检：非法类别的换算错误必须进入范围内阻断项（保守）。"""
    receipts = [
        _stub_receipt(
            active_types=[mp.FROM_TO_TRIP],
            conversion_errors=[
                {
                    "errorCode": mp.CODE_PERIOD_CONVERSION_MISSING,
                    "flowCategory": "XYZ",
                }
            ],
        )
        for _ in range(2)
    ]
    _install_stub(monkeypatch, receipts)

    report = ps.preview_period_switch(
        _scoped(raw_case, mp.SCOPE_FT_ONLY),
        raw_case.scenario(S02),
        target_period_unit="per_week",
        period_conversion={"daysPerWeek": 5},
        flow_scope=mp.SCOPE_FT_ONLY,
        computed_at=FIXED_COMPUTED_AT,
    )
    assert report["inScopeConversionErrors"]
    assert report["equivalent"] is False
    assert report["equivalenceStatus"] == "undetermined"
    assert any("存在未完成的周期换算" in reason for reason in report["reasons"])


def test_rework8_period_switch_known_out_of_scope_category_not_in_scope(
    raw_case: CasePackage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """对照：已知且在范围外的类别不得进入范围内阻断项。"""
    receipts = [
        _stub_receipt(
            active_types=[mp.FROM_TO_TRIP],
            conversion_errors=[
                {
                    "errorCode": mp.CODE_PERIOD_CONVERSION_MISSING,
                    "flowCategory": "PR",
                }
            ],
        )
        for _ in range(2)
    ]
    _install_stub(monkeypatch, receipts)

    report = ps.preview_period_switch(
        _scoped(raw_case, mp.SCOPE_FT_ONLY),
        raw_case.scenario(S02),
        target_period_unit="per_week",
        period_conversion={"daysPerWeek": 5},
        flow_scope=mp.SCOPE_FT_ONLY,
        computed_at=FIXED_COMPUTED_AT,
    )
    assert report["inScopeConversionErrors"] == []
    assert report["incompleteMetrics"] == []
    assert report["equivalent"] is True
    assert report["equivalenceStatus"] == "equivalent"


# ---------------------------------------------------------------------------
# 规格 2：完整性门禁优先，不完整不得误报「确定不等效」
# ---------------------------------------------------------------------------


def test_rework8_incomplete_with_differences_is_undetermined(
    raw_case: CasePackage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """不完整指标 + 年度差异同时存在：必须 ``undetermined``，不得判 ``not_equivalent``。"""
    availability = _complete_availability()
    availability["tvdActualPr"] = {
        "available": False,
        "sourcePresent": True,
        "dataComplete": False,
        "reason": "存在不可达流线，已算部分仅为部分结果",
    }
    _install_stub(
        monkeypatch,
        [
            _stub_receipt(active_types=[mp.PROCESS_ROUTING], pr_distance=100.0),
            _stub_receipt(
                active_types=[mp.PROCESS_ROUTING],
                pr_distance=120.0,
                availability=availability,
            ),
        ],
    )

    report = ps.preview_period_switch(
        _scoped(raw_case, mp.SCOPE_PR_ONLY),
        raw_case.scenario(S02),
        target_period_unit="per_week",
        period_conversion={"daysPerWeek": 5},
        flow_scope=mp.SCOPE_PR_ONLY,
        computed_at=FIXED_COMPUTED_AT,
    )
    assert report["differences"]  # 年度差异确实存在
    assert report["incompleteMetrics"] == ["tvdActualPr"]
    assert report["equivalent"] is False
    assert report["equivalenceStatus"] == "undetermined"


def test_rework8_incomplete_with_explicit_calendar_is_undetermined(
    raw_case: CasePackage,
) -> None:
    """真实断路案例 + 显式指定周期工时：结论无法确定，必须 ``undetermined``。"""
    broken = _weekly_materials_case(raw_case)
    report = ps.preview_period_switch(
        _scoped(broken, mp.SCOPE_PR_ONLY),
        broken.scenario(S02),
        target_period_unit="per_week",
        period_conversion={"daysPerWeek": 5},
        period_work_hours=40.0,
        flow_scope=mp.SCOPE_PR_ONLY,
        computed_at=FIXED_COMPUTED_AT,
    )
    assert report["equivalent"] is False
    assert report["equivalenceStatus"] == "undetermined"
    # 不完整指标与年度差异、显式日历变更同时存在：结论无法确定
    assert "tvdActualPr" in report["incompleteMetrics"]
    assert report["differences"]
    assert any("显式指定目标周期工时" in reason for reason in report["reasons"])
    assert any("不得给出年度等效结论" in reason for reason in report["reasons"])


def test_rework8_complete_with_differences_is_not_equivalent(
    raw_case: CasePackage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """对照：数据完整且确有年度差异时仍判 ``not_equivalent``（不被新门禁误伤）。"""
    _install_stub(
        monkeypatch,
        [
            _stub_receipt(active_types=[mp.PROCESS_ROUTING], pr_distance=100.0),
            _stub_receipt(active_types=[mp.PROCESS_ROUTING], pr_distance=120.0),
        ],
    )

    report = ps.preview_period_switch(
        _scoped(raw_case, mp.SCOPE_PR_ONLY),
        raw_case.scenario(S02),
        target_period_unit="per_week",
        period_conversion={"daysPerWeek": 5},
        flow_scope=mp.SCOPE_PR_ONLY,
        computed_at=FIXED_COMPUTED_AT,
    )
    assert report["differences"]
    assert report["incompleteMetrics"] == []
    assert report["equivalent"] is False
    assert report["equivalenceStatus"] == "not_equivalent"


# ---------------------------------------------------------------------------
# 规格 3：非有限目标权重必须在 API 与共享入口同时拦截
# ---------------------------------------------------------------------------


def test_rework8_api_rejects_non_finite_objective_weights() -> None:
    """两个请求模型的 ``objectiveWeights`` 必须拒绝 NaN / ±Infinity 与超大指数输入。"""
    for model in (OptimizeRequest, ParetoOptimizeRequest):
        for bad in (float("nan"), float("inf"), float("-inf")):
            with pytest.raises(ValidationError):
                model(objectiveWeights={"tvdActual": bad})
        # 超大指数输入会被 JSON 解析为 Infinity，必须同样拦截
        with pytest.raises(ValidationError):
            model.model_validate_json('{"objectiveWeights": {"tvdActual": 1e999}}')
        # 既有负数拦截不得回归
        with pytest.raises(ValidationError):
            model(objectiveWeights={"tvdActual": -1.0})


def test_rework8_api_rejects_non_finite_in_solver_opt_override() -> None:
    """``solverOptOverride`` 不得成为绕过权重有限数校验的后门。"""
    for model in (OptimizeRequest, ParetoOptimizeRequest):
        with pytest.raises(ValidationError):
            model(solverOptOverride={"objectiveWeights": {"tvdActual": float("inf")}})
        with pytest.raises(ValidationError):
            model(
                solverOptOverride={
                    "movableRoles": [{"roleId": "R1", "relocationPenalty": float("nan")}]
                }
            )
        # 非数值叶子不受影响（不得过度拦截）
        model(
            solverOptOverride={
                "solverMethod": "qap_mip",
                "note": "ok",
                "flags": [True, None],
            }
        )


def test_rework8_api_rejects_non_finite_budget_and_relocation_fields() -> None:
    """同一请求模型上其余会进入快照的数值入口同样必须为有限数。"""
    with pytest.raises(ValidationError):
        OptimizeRequest(maxRelocationBudget=float("inf"))
    with pytest.raises(ValidationError):
        ParetoOptimizeRequest(budgetLevels=[100.0, float("inf")])
    for model in (OptimizeRequest, ParetoOptimizeRequest):
        with pytest.raises(ValidationError):
            model(relocationCostByRole={"R1": float("nan")})
        with pytest.raises(ValidationError):
            model(relocationCostByRole={"R1": float("inf")})


def test_rework8_api_accepts_finite_values() -> None:
    """有限数值仍正常通过（不得误伤既有合法请求）。"""
    for model in (OptimizeRequest, ParetoOptimizeRequest):
        body = model(
            solverOptOverride={"objectiveWeights": {"tvdActual": 1.0}},
            objectiveWeights={"tvdActual": 2.5, "subjectivePreference": 0.0},
            relocationCostByRole={"R1": 100.0},
        )
        assert body.objectiveWeights["tvdActual"] == 2.5
    assert OptimizeRequest(maxRelocationBudget=1000.0).maxRelocationBudget == 1000.0
    assert ParetoOptimizeRequest(budgetLevels=[100.0, 200.0]).budgetLevels == [100.0, 200.0]


def test_rework8_shared_weight_parsing_rejects_non_finite() -> None:
    """共享权重解析入口不得静默丢弃非有限权重（请求与生效口径必须一致）。"""
    for bad in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(mp.MetricPolicyError) as excinfo:
            mp.resolve_effective_objective({"tvdActual": bad})
        assert excinfo.value.error_code == mp.CODE_NON_FINITE_CONFIG_VALUE

    with pytest.raises(mp.MetricPolicyError) as excinfo:
        mp.build_effective_config_snapshot(
            {"evaluationPeriod": "per_day"},
            mp.SCOPE_PR_ONLY,
            "normalized",
            False,
            requested_objective_weights={"tvdActual": float("inf")},
        )
    assert excinfo.value.error_code == mp.CODE_NON_FINITE_CONFIG_VALUE

    # 有限权重正常解析；非数值键保持既有忽略行为
    objective = mp.resolve_effective_objective({"tvdActual": 1.0, "note": "x"})
    assert objective.requested_weights == {"tvdActual": 1.0}


def test_rework8_config_digest_rejects_non_finite_snapshot() -> None:
    """配置摘要入口必须拒绝非有限数（不得序列化出非标准 ``Infinity`` / ``NaN``）。"""
    snapshot = mp.build_effective_config_snapshot(
        {"evaluationPeriod": "per_day"},
        mp.SCOPE_PR_ONLY,
        "normalized",
        False,
    )
    digest = mp.compute_effective_config_sha256(snapshot)
    assert len(digest) == 64
    assert mp.compute_effective_config_sha256(snapshot) == digest  # 摘要稳定

    with pytest.raises(mp.MetricPolicyError) as excinfo:
        mp.compute_effective_config_sha256(
            {
                **snapshot,
                "callOverrides": {
                    "solverOptOverride": {"objectiveWeights": {"tvdActual": float("inf")}}
                },
            }
        )
    assert excinfo.value.error_code == mp.CODE_NON_FINITE_CONFIG_VALUE

    with pytest.raises(mp.MetricPolicyError):
        mp.compute_effective_config_sha256(
            {**snapshot, "callOverrides": {"budget": [float("nan")]}}
        )
