"""阶段 7A-1 **第九次独立复审**的永久回归测试（统一数值契约）。

对应复审意见：§22.6 列出的数值入口仍有未受控异常风险，应纳入修复与回归——

- 规格 1：``period_switch._annual_view`` 对 ``handlingHoursByEquipment`` 的值直接 ``float()``；
  超大整数仍抛裸 ``OverflowError``（本轮预检测试未覆盖工时字典）。按**数据值容错契约**返回
  ``None``，派生乘积溢出为非有限时同样按缺失处理，**不得**让 ``Infinity`` 进入预检报告。
- 规格 2：``metric_policy.normalize_period_conversion`` 直接转换换算参数；超大整数可从案例
  ``periodConversion`` 配置进入真实评估路径并绕过只捕获 ``MetricPolicyError`` 的换算错误处理。
  非有限换算配置一律抛**受控策略错误**（``NON_FINITE_CONFIG_VALUE``），不得静默降级为「缺参」，
  也不得抛裸 ``OverflowError``。
- 规格 3：``period_switch`` 对日历倍率、显式周期工时与年度周期数仍有直接转换；超大整数抛裸溢出，
  ``Infinity`` 也可能进入预检结果。显式用户参数与周期换算配置必须返回受控策略错误。

约束：只用内存对象与基准案例只读加载；不连接真实 ``output/layout.db``、不写仓库、不改冻结资产、
不静默改既有断言。
"""

from __future__ import annotations

import copy
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from engine.parsers.case_loader import CasePackage, load_case
from engine.solvers import evaluator as ev
from engine.solvers import metric_policy as mp
from engine.solvers import period_switch as ps

ROOT = Path(__file__).resolve().parents[1]
CASE_DIR = ROOT / "cases" / "benchmarks" / "bm_mfg_wh_01"
S02 = "s02_improved"
FIXED_COMPUTED_AT = "2026-12-25T06:30:00+08:00"

#: 无法折算为 float 的超大整数：``float(10**10000)`` 抛 ``OverflowError``
HUGE_INT = 10**10000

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
    return load_case(CASE_DIR)


def _scoped(case: CasePackage, scope: str) -> CasePackage:
    return replace(case, case_meta={**case.case_meta, "defaultPhysicalFlowScope": scope})


def _stub_receipt(
    *,
    active_types: list[str],
    hours: Any = None,
    pr_distance: float = 100.0,
    ft_distance: float = 50.0,
    opex: float = 1000.0,
    periods_per_year: Any = 250.0,
) -> dict[str, Any]:
    """切周期预检用的最小回执（只保留预检读取的字段）。"""
    return {
        "receiptId": "stub-receipt",
        "scenarioId": S02,
        "configSnapshot": {
            "evaluationPeriod": "per_day",
            "periodWorkHours": 8.0,
            "periodsPerYear": periods_per_year,
        },
        "metrics": {
            "tvdActualPr": pr_distance,
            "tvdActualFt": ft_distance,
            "tvdActualSu": None,
            "handlingHoursByEquipment": {"E1": 10.0} if hours is None else hours,
            "requiredFleetByEquipment": {"E1": 1.0},
            "annualOpex": opex,
        },
        "metricSummary": {
            "activePhysicalFlowTypes": list(active_types),
            "periodConversionErrors": [],
            "periodConversionsApplied": [],
            "metricAvailability": {
                key: {"available": True, "sourcePresent": True, "dataComplete": True}
                for key in EQUIVALENCE_KEYS
            },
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


def _preview(case: CasePackage, **kwargs: Any) -> dict[str, Any]:
    return ps.preview_period_switch(
        _scoped(case, mp.SCOPE_PR_ONLY),
        case.scenario(S02),
        target_period_unit="per_week",
        period_conversion={"daysPerWeek": 5},
        flow_scope=mp.SCOPE_PR_ONLY,
        computed_at=FIXED_COMPUTED_AT,
        **kwargs,
    )


def _non_finite_numbers(value: Any, path: str = "report") -> list[str]:
    """递归收集报告中所有非有限浮点数（用于「不得生成带无穷值的报告」断言）。"""
    found: list[str] = []
    if isinstance(value, bool) or value is None:
        return found
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            found.append(path)
        return found
    if isinstance(value, dict):
        for key, item in value.items():
            found.extend(_non_finite_numbers(item, f"{path}.{key}"))
        return found
    if isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            found.extend(_non_finite_numbers(item, f"{path}[{index}]"))
    return found


# ---------------------------------------------------------------------------
# 规格 2：周期换算配置必须返回受控策略错误（不得静默降级 / 不得裸溢出）
# ---------------------------------------------------------------------------


def test_rework10_conversion_params_reject_non_finite() -> None:
    """换算参数为非有限（超大整数 / NaN / ±Infinity）时必须抛受控策略错误。"""
    for bad, reason in (
        (HUGE_INT, "overflow"),
        (float("nan"), "non_finite"),
        (float("inf"), "non_finite"),
        (float("-inf"), "non_finite"),
    ):
        with pytest.raises(mp.MetricPolicyError) as excinfo:
            mp.normalize_period_conversion({"daysPerWeek": bad})
        assert excinfo.value.error_code == mp.CODE_NON_FINITE_CONFIG_VALUE
        assert excinfo.value.details.get("paramKey") == "daysPerWeek"
        assert excinfo.value.details.get("reason") == reason

        with pytest.raises(mp.MetricPolicyError) as resolve_excinfo:
            mp.resolve_period_conversion(
                "per_day", "per_week", {"daysPerWeek": bad}, 250.0, case_period_unit="per_day"
            )
        assert resolve_excinfo.value.error_code == mp.CODE_NON_FINITE_CONFIG_VALUE


def test_rework10_conversion_params_keep_dropping_non_numeric_and_non_positive() -> None:
    """既有口径不变：非数值 / 布尔 / 非正数仍被丢弃（后续按缺参处理），合法值正常保留。"""
    assert mp.normalize_period_conversion(
        {"daysPerWeek": "5", "shiftsPerDay": 0, "daysPerYear": -1, "weeksPerMonth": True}
    ) == {}
    assert mp.normalize_period_conversion({"daysPerWeek": 5}) == {"daysPerWeek": 5.0}
    assert mp.resolve_period_conversion_factor("per_day", "per_week", {"daysPerWeek": 5}) == (
        pytest.approx(5.0)
    )


def test_rework10_resolve_rejects_factor_overflow() -> None:
    """参数各自有限但连乘溢出为非有限时，不得把 Infinity 倍率交给调用方。"""
    with pytest.raises(mp.MetricPolicyError) as excinfo:
        mp.resolve_period_conversion(
            "per_shift", "per_week", {"shiftsPerDay": 1e308, "daysPerWeek": 1e308}
        )
    assert excinfo.value.error_code == mp.CODE_NON_FINITE_CONFIG_VALUE
    assert excinfo.value.details.get("reason") == "factor_overflow"


def test_rework10_resolve_rejects_non_finite_periods_per_year() -> None:
    """案例「年度周期数」同属换算配置：非有限值必须受控报错，不得静默跳过或裸溢出。"""
    for bad in (HUGE_INT, float("nan"), float("inf")):
        with pytest.raises(mp.MetricPolicyError) as excinfo:
            mp.resolve_period_conversion(
                "per_day", "per_year", {}, bad, case_period_unit="per_day"
            )
        assert excinfo.value.error_code == mp.CODE_NON_FINITE_CONFIG_VALUE
        assert excinfo.value.details.get("paramKey") == "periodsPerYear"


def test_rework10_engine_evaluation_raises_controlled_error(
    raw_case: CasePackage,
) -> None:
    """真实评估路径：案例 ``periodConversion`` 含超大整数时必须抛受控策略错误（不得裸溢出）。"""
    anchors = copy.deepcopy(raw_case.anchors)
    for material in anchors["materialDefinitions"][:2]:
        material["periodUnit"] = "per_week"
    broken = replace(
        raw_case,
        anchors=anchors,
        case_meta={**raw_case.case_meta, "periodConversion": {"daysPerWeek": HUGE_INT}},
    )
    with pytest.raises(mp.MetricPolicyError) as excinfo:
        ev.evaluate_scenario(
            _scoped(broken, mp.SCOPE_PR_ONLY),
            broken.scenario(S02),
            flow_scope=mp.SCOPE_PR_ONLY,
            computed_at=FIXED_COMPUTED_AT,
        )
    assert excinfo.value.error_code == mp.CODE_NON_FINITE_CONFIG_VALUE


# ---------------------------------------------------------------------------
# 规格 3：显式用户参数与日历倍率必须受控报错
# ---------------------------------------------------------------------------


def test_rework10_preview_rejects_non_finite_explicit_params(raw_case: CasePackage) -> None:
    """显式周期工时 / 年度周期数为非有限时必须抛受控策略错误（不得静默降级）。"""
    for bad, reason in ((HUGE_INT, "overflow"), (float("inf"), "non_finite"), (float("nan"), "non_finite")):
        with pytest.raises(mp.MetricPolicyError) as hours_excinfo:
            _preview(raw_case, period_work_hours=bad)
        assert hours_excinfo.value.error_code == mp.CODE_NON_FINITE_CONFIG_VALUE
        assert hours_excinfo.value.details.get("reason") == reason

        with pytest.raises(mp.MetricPolicyError) as ppy_excinfo:
            _preview(raw_case, periods_per_year=bad)
        assert ppy_excinfo.value.error_code == mp.CODE_NON_FINITE_CONFIG_VALUE
        assert ppy_excinfo.value.details.get("reason") == reason


def test_rework10_preview_rejects_non_finite_conversion_params(raw_case: CasePackage) -> None:
    """预检传入的换算参数为非有限时同样受控报错（不得抛裸 ``OverflowError``）。"""
    for bad in (HUGE_INT, float("inf"), float("nan")):
        with pytest.raises(mp.MetricPolicyError) as excinfo:
            ps.preview_period_switch(
                _scoped(raw_case, mp.SCOPE_PR_ONLY),
                raw_case.scenario(S02),
                target_period_unit="per_week",
                period_conversion={"daysPerWeek": bad},
                flow_scope=mp.SCOPE_PR_ONLY,
                computed_at=FIXED_COMPUTED_AT,
            )
        assert excinfo.value.error_code == mp.CODE_NON_FINITE_CONFIG_VALUE


# ---------------------------------------------------------------------------
# 规格 1：工时字典按数据值容错，且报告不得含非有限数
# ---------------------------------------------------------------------------


def test_rework10_preview_hours_dict_tolerates_huge_int(
    raw_case: CasePackage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """工时字典含超大整数时预检不得中断，按容错契约视为缺失值。"""
    _install_stub(
        monkeypatch,
        [
            _stub_receipt(active_types=[mp.PROCESS_ROUTING], hours={"E1": HUGE_INT})
            for _ in range(2)
        ],
    )

    report = _preview(raw_case)
    view = report["annualVolume"]["before"]
    assert view["periodHandlingHoursByEquipment"] == {"E1": None}
    assert view["annualHandlingHoursByEquipment"] == {"E1": None}
    assert report["equivalenceStatus"] in {"equivalent", "undetermined", "not_equivalent"}


def test_rework10_preview_report_has_no_non_finite_numbers(
    raw_case: CasePackage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """派生量溢出（有限值连乘越界）时按缺失处理，报告不得含 ``Infinity`` / ``NaN``。"""
    _install_stub(
        monkeypatch,
        [
            _stub_receipt(
                active_types=[mp.PROCESS_ROUTING],
                hours={"E1": 1e308},
                pr_distance=1e308,
                opex=1e308,
            )
            for _ in range(2)
        ],
    )

    report = _preview(raw_case)
    assert _non_finite_numbers(report) == []
    view = report["annualVolume"]["before"]
    assert view["annualHandlingHoursByEquipment"] == {"E1": None}
    assert view["annualDistanceM"]["tvdActualPr"] is None


def test_rework10_preview_baseline_report_is_finite(raw_case: CasePackage) -> None:
    """对照：正常预检报告全部数值有限（回归保护）。"""
    report = _preview(raw_case)
    assert _non_finite_numbers(report) == []
    assert report["equivalenceStatus"] in {"equivalent", "undetermined", "not_equivalent"}
