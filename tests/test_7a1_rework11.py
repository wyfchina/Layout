"""阶段 7A-1 **第十次独立复审**的永久回归测试（非有限数据值过滤 + 案例配置校验 + 倍率下溢）。

对应复审意见（三处边界）：

- 规格 1：``period_switch._as_float()`` 捕获了转换异常，但没有拒绝**成功转换出的非有限浮点值**；
  回执的 ``annualOpex`` / 距离 / 工时为 ``float("inf")`` / ``NaN`` 时会被保留进年度视图，与 v0.2.5
  「报告不含 ``Infinity`` / ``NaN``」的承诺不符。→ 数据容错转换同样过滤非有限值（按缺失处理）。
- 规格 2：``period_switch.preview_period_switch`` 把案例元数据的 ``periodsPerYear`` 先传入容错型
  ``_as_float()``，超大整数被降级为 ``None``：换算解析看不到原配置、无法按 v0.2.5 抛
  ``NON_FINITE_CONFIG_VALUE``，且可能让年度量两侧都成为 ``None`` 而被比较逻辑当成相等。
  → 案例元数据先做**配置值校验**，再使用转换结果。
- 规格 3：``metric_policy.resolve_period_conversion`` 的候选路径检查只拒绝 ``NaN`` / ``Infinity``；
  多个极大但有限的正参数经**反向连乘**可能下溢为 ``0.0`` 并被当作有效候选返回。→ 同时拒绝非正倍率。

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
    fleet: Any = None,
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
            "requiredFleetByEquipment": {"E1": 1.0} if fleet is None else fleet,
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
        case,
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
# 规格 1：回执中的 NaN / Infinity 不得进入预检报告
# ---------------------------------------------------------------------------


def test_rework11_as_float_filters_non_finite() -> None:
    """数据容错转换同样过滤非有限值；既有容错与正常取值口径不变。"""
    assert ps._as_float(float("inf")) is None
    assert ps._as_float(float("-inf")) is None
    assert ps._as_float(float("nan")) is None
    # 既有口径不回归
    assert ps._as_float(HUGE_INT) is None
    assert ps._as_float(None) is None
    assert ps._as_float(True) is None
    assert ps._as_float("abc") is None
    assert ps._as_float(1.5) == 1.5
    assert ps._as_float("2.5") == 2.5
    assert ps._as_float(0) == 0.0


@pytest.mark.parametrize("bad", [float("inf"), float("-inf"), float("nan")])
def test_rework11_preview_report_excludes_non_finite_receipt_values(
    raw_case: CasePackage,
    monkeypatch: pytest.MonkeyPatch,
    bad: float,
) -> None:
    """回执的 annualOpex / 距离 / 工时 / 台数 / 年度周期数为非有限时，报告不得含非有限数。"""
    _install_stub(
        monkeypatch,
        [
            _stub_receipt(
                active_types=[mp.PROCESS_ROUTING],
                hours={"E1": bad},
                fleet={"E1": bad},
                pr_distance=bad,
                ft_distance=bad,
                opex=bad,
                periods_per_year=bad,
            )
            for _ in range(2)
        ],
    )

    report = _preview(_scoped(raw_case, mp.SCOPE_PR_ONLY))
    assert _non_finite_numbers(report) == []

    view = report["annualVolume"]["before"]
    assert view["annualOpex"] is None
    assert view["perPeriodDistanceM"]["tvdActualPr"] is None
    assert view["annualDistanceM"]["tvdActualPr"] is None
    assert view["periodHandlingHoursByEquipment"] == {"E1": None}
    assert view["annualHandlingHoursByEquipment"] == {"E1": None}
    assert view["requiredFleetByEquipment"] == {"E1": None}
    assert view["periodsPerYear"] is None
    assert report["annualEconomics"]["before"]["annualOpex"] is None
    assert report["equivalenceStatus"] in {"equivalent", "undetermined", "not_equivalent"}


# ---------------------------------------------------------------------------
# 规格 2：案例元数据（配置值）必须先校验，不得被降级为缺失值
# ---------------------------------------------------------------------------


def test_rework11_case_meta_periods_per_year_non_finite_is_controlled(
    raw_case: CasePackage,
) -> None:
    """案例登记的年度周期数为非有限时必须受控报错（不得降级为 None 而被当成相等）。"""
    for bad, reason in (
        (HUGE_INT, "overflow"),
        (float("inf"), "non_finite"),
        (float("nan"), "non_finite"),
    ):
        case = replace(raw_case, case_meta={**raw_case.case_meta, "periodsPerYear": bad})
        with pytest.raises(mp.MetricPolicyError) as excinfo:
            _preview(_scoped(case, mp.SCOPE_PR_ONLY))
        assert excinfo.value.error_code == mp.CODE_NON_FINITE_CONFIG_VALUE
        assert excinfo.value.details.get("label") == "案例登记的年度周期数"
        assert excinfo.value.details.get("reason") == reason


def test_rework11_case_meta_period_work_hours_non_finite_is_controlled(
    raw_case: CasePackage,
) -> None:
    """案例登记的周期工时同属配置值：非有限一律受控报错。"""
    for bad, reason in (
        (HUGE_INT, "overflow"),
        (float("inf"), "non_finite"),
        (float("nan"), "non_finite"),
    ):
        case = replace(raw_case, case_meta={**raw_case.case_meta, "periodWorkHours": bad})
        with pytest.raises(mp.MetricPolicyError) as excinfo:
            _preview(_scoped(case, mp.SCOPE_PR_ONLY))
        assert excinfo.value.error_code == mp.CODE_NON_FINITE_CONFIG_VALUE
        assert excinfo.value.details.get("label") == "案例登记的周期工时"
        assert excinfo.value.details.get("reason") == reason


def test_rework11_case_meta_finite_values_unchanged(raw_case: CasePackage) -> None:
    """对照：有限案例配置仍按原值参与换算（预检端到端不回归，报告全数值有限）。"""
    report = _preview(_scoped(raw_case, mp.SCOPE_PR_ONLY))
    assert report["from"]["periodsPerYear"] == pytest.approx(250.0)
    assert report["from"]["periodWorkHours"] == pytest.approx(8.0)
    assert report["to"]["periodsPerYear"] == pytest.approx(50.0)
    assert report["to"]["periodWorkHours"] == pytest.approx(40.0)
    assert report["calendar"]["factor"] == pytest.approx(5.0)
    assert _non_finite_numbers(report) == []
    assert report["equivalenceStatus"] in {"equivalent", "undetermined", "not_equivalent"}


# ---------------------------------------------------------------------------
# 规格 3：换算倍率下溢为非正数必须被拒绝
# ---------------------------------------------------------------------------


def test_rework11_resolve_rejects_factor_underflow() -> None:
    """极大但有限的正参数经反向连乘下溢为 0.0 时必须受控拒绝（不得当作有效候选）。"""
    with pytest.raises(mp.MetricPolicyError) as excinfo:
        mp.resolve_period_conversion(
            "per_year", "per_week", {"monthsPerYear": 1e200, "weeksPerMonth": 1e200}
        )
    assert excinfo.value.error_code == mp.CODE_NON_FINITE_CONFIG_VALUE
    assert excinfo.value.details.get("reason") == "factor_underflow"
    assert excinfo.value.details.get("path") == ["per_year->per_month", "per_month->per_week"]


def test_rework11_resolve_keeps_positive_finite_factors() -> None:
    """对照：正常正倍率不受影响（正向 / 反向 / 年度周期数候选）。"""
    assert mp.resolve_period_conversion("per_day", "per_week", {"daysPerWeek": 5})[
        "factor"
    ] == pytest.approx(5.0)
    assert mp.resolve_period_conversion("per_week", "per_day", {"daysPerWeek": 5})[
        "factor"
    ] == pytest.approx(0.2)
    assert mp.resolve_period_conversion(
        "per_year", "per_day", {}, 250.0, case_period_unit="per_day"
    )["factor"] == pytest.approx(1.0 / 250.0)


def test_rework11_preview_rejects_underflow_conversion(raw_case: CasePackage) -> None:
    """预检端到端：换算参数导致倍率下溢时必须受控报错（不得把趟次折算为零）。"""
    with pytest.raises(mp.MetricPolicyError) as excinfo:
        ps.preview_period_switch(
            _scoped(raw_case, mp.SCOPE_PR_ONLY),
            raw_case.scenario(S02),
            target_period_unit="per_week",
            period_conversion={
                "daysPerYear": 1.0,
                "monthsPerYear": 1e200,
                "weeksPerMonth": 1e200,
            },
            flow_scope=mp.SCOPE_PR_ONLY,
            computed_at=FIXED_COMPUTED_AT,
        )
    assert excinfo.value.error_code == mp.CODE_NON_FINITE_CONFIG_VALUE
    assert excinfo.value.details.get("reason") == "factor_underflow"


def test_rework11_ft_trips_non_finite_not_faked_as_zero(
    raw_case: CasePackage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FT 趟次为非有限时按缺失处理：既不得让 Infinity 进报告，也不得伪造为 0。"""
    anchors = copy.deepcopy(raw_case.anchors)
    codes: list[str] = []
    for flow in anchors.get("materialFlowSpecs", []) or []:
        if str(flow.get("flowType") or flow.get("flow_type") or "") != mp.FROM_TO_TRIP:
            continue
        flow["tripCountPerPeriod"] = float("inf")
        codes.append(str(flow.get("flowCode") or flow.get("id") or ""))
    assert codes, "基准案例应含 from_to_trip 流线"

    _install_stub(
        monkeypatch,
        [_stub_receipt(active_types=[mp.PROCESS_ROUTING]) for _ in range(2)],
    )

    case = replace(raw_case, anchors=anchors)
    report = _preview(_scoped(case, mp.SCOPE_PR_ONLY))
    assert _non_finite_numbers(report) == []
    for code in codes:
        assert report["ftTrips"]["before"][code] is None
        assert report["ftTrips"]["after"][code] is None
        assert report["ftTrips"]["annualBefore"][code] is None
        assert report["ftTrips"]["annualAfter"][code] is None
