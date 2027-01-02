"""阶段 7A-1 **第八次独立复审**的永久回归测试（2 项 P2 边界）。

对应复审意见的两项必修问题：

- 规格 1：共享权重解析入口（``metric_policy._weights``）对整数直接 ``float(value)``，传入
  ``10**10000`` 会抛**裸** ``OverflowError``；必须按约定映射为受控策略错误
  ``NON_FINITE_CONFIG_VALUE``（与 ``NaN`` / ``±Infinity`` 同级），不得让未受控异常逃逸出共享入口。
  同类加固：``metric_policy._as_number`` 的 ``float(value)`` 同样未捕获溢出，按其既有容错契约返回
  ``None``（快照构造不得被裸 ``OverflowError`` 中断）。
- 规格 2：切周期预检的 ``period_switch._as_float`` 未捕获 ``OverflowError``，异常数值进入预检会直接
  中断流程；按该函数的容错契约返回 ``None``。

约束：只用内存对象与基准案例只读加载；不连接真实 ``output/layout.db``、不写仓库、不改冻结资产、
不静默改既有断言。
"""

from __future__ import annotations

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
    opex: Any = 1000.0,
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
            "tvdActualPr": 100.0,
            "tvdActualFt": 50.0,
            "tvdActualSu": None,
            "handlingHoursByEquipment": {"E1": 10.0},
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


# ---------------------------------------------------------------------------
# 规格 1：共享权重解析入口必须把溢出映射为受控策略错误
# ---------------------------------------------------------------------------


def test_rework9_shared_weights_maps_overflow_to_policy_error() -> None:
    """超大整数权重必须抛 ``NON_FINITE_CONFIG_VALUE``，不得抛裸 ``OverflowError``。"""
    with pytest.raises(mp.MetricPolicyError) as excinfo:
        mp._weights({"tvdActual": HUGE_INT})
    assert excinfo.value.error_code == mp.CODE_NON_FINITE_CONFIG_VALUE
    assert excinfo.value.details.get("weightKey") == "tvdActual"
    assert excinfo.value.details.get("reason") == "overflow"
    # 错误消息不得把超大整数原文塞进报文（避免超长响应体）
    assert len(str(excinfo.value)) < 200


def test_rework9_public_weight_entries_map_overflow_to_policy_error() -> None:
    """经公开入口进入的溢出权重同样必须映射为受控策略错误。"""
    with pytest.raises(mp.MetricPolicyError) as excinfo:
        mp.resolve_effective_objective({"tvdActual": HUGE_INT})
    assert excinfo.value.error_code == mp.CODE_NON_FINITE_CONFIG_VALUE

    with pytest.raises(mp.MetricPolicyError) as snapshot_excinfo:
        mp.build_effective_config_snapshot(
            {"evaluationPeriod": "per_day"},
            mp.SCOPE_PR_ONLY,
            "normalized",
            False,
            requested_objective_weights={"tvdActual": HUGE_INT},
        )
    assert snapshot_excinfo.value.error_code == mp.CODE_NON_FINITE_CONFIG_VALUE


def test_rework9_weights_finite_and_non_numeric_behaviour_unchanged() -> None:
    """有限权重与非数值键行为不得回归（既有口径保持不变）。"""
    assert mp._weights({"tvdActual": 1.0, "note": "x", "flag": True}) == {"tvdActual": 1.0}
    objective = mp.resolve_effective_objective({"tvdActual": 1.0, "note": "x"})
    assert objective.requested_weights == {"tvdActual": 1.0}

    # 第七轮返修的 NaN / ±Infinity 拦截不得回归
    for bad in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(mp.MetricPolicyError) as excinfo:
            mp._weights({"tvdActual": bad})
        assert excinfo.value.error_code == mp.CODE_NON_FINITE_CONFIG_VALUE


def test_rework9_as_number_returns_none_on_overflow() -> None:
    """同类加固：``_as_number`` 遇溢出按既有容错契约返回 ``None``。"""
    assert mp._as_number(HUGE_INT) is None
    assert mp._as_number(2) == 2.0
    assert mp._as_number(2.5) == 2.5
    assert mp._as_number(True) is None
    assert mp._as_number("x") is None
    assert mp._as_number(float("inf")) is None


# ---------------------------------------------------------------------------
# 规格 2：切周期预检的数值转换不得被超大整数打断
# ---------------------------------------------------------------------------


def test_rework9_period_switch_as_float_tolerates_overflow() -> None:
    """``_as_float`` 遇溢出返回 ``None``，既有容错契约不变。"""
    assert ps._as_float(HUGE_INT) is None
    assert ps._as_float(None) is None
    assert ps._as_float(True) is None
    assert ps._as_float("abc") is None
    assert ps._as_float(1.5) == 1.5
    assert ps._as_float("2.5") == 2.5


def test_rework9_preview_not_interrupted_by_huge_int_values(
    raw_case: CasePackage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """异常数值进入预检时流程不得中断（按容错契约视为缺失值）。"""
    _install_stub(
        monkeypatch,
        [
            _stub_receipt(
                active_types=[mp.PROCESS_ROUTING],
                opex=HUGE_INT,
                periods_per_year=HUGE_INT,
            )
            for _ in range(2)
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
    assert isinstance(report["equivalent"], bool)
    assert report["equivalenceStatus"] in {"equivalent", "undetermined", "not_equivalent"}
