"""阶段 7A-1 **第十一次独立复审**的永久回归测试（透传结构的非有限值过滤）。

对应复审意见：

- 规格 1（P2）：预检报告的非有限值过滤没有覆盖**所有返回字段**——``periodConversionErrors`` /
  ``periodConversionsApplied`` 从回执读取后原样返回，``metricAvailability`` 直接进入年度视图；
  若这些嵌套字段含 ``NaN`` / ``±Infinity``，最终报告仍可能带出非有限数，与设计文档 §2.4 与
  ``AC-10``「报告不含 Infinity / NaN」的承诺冲突。新增测试此前只覆盖 ``metrics`` 与
  ``configSnapshot`` 的数值字段。
- 规范 1（P3）：设计文档把未加固 ``float()`` 入口指向证据 §24.5，实际残留说明位于 §24.6
  （§24.5 是改动文件清单）——文档交叉引用已订正，不属代码断言。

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
    summary_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """切周期预检用的最小回执；``summary_overrides`` 用于注入透传结构里的异常数值。"""
    summary: dict[str, Any] = {
        "activePhysicalFlowTypes": list(active_types),
        "periodConversionErrors": [],
        "periodConversionsApplied": [],
        "metricAvailability": {
            key: {"available": True, "sourcePresent": True, "dataComplete": True}
            for key in EQUIVALENCE_KEYS
        },
        "physicalAggregateStatus": ev.AGGREGATE_OK,
    }
    if summary_overrides:
        summary.update(summary_overrides)
    return {
        "receiptId": "stub-receipt",
        "scenarioId": S02,
        "configSnapshot": {
            "evaluationPeriod": "per_day",
            "periodWorkHours": 8.0,
            "periodsPerYear": 250.0,
        },
        "metrics": {
            "tvdActualPr": 100.0,
            "tvdActualFt": 50.0,
            "tvdActualSu": None,
            "handlingHoursByEquipment": {"E1": 10.0},
            "requiredFleetByEquipment": {"E1": 1.0},
            "annualOpex": 1000.0,
        },
        "metricSummary": summary,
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


def _preview(case: CasePackage) -> dict[str, Any]:
    return ps.preview_period_switch(
        _scoped(case, mp.SCOPE_PR_ONLY),
        case.scenario(S02),
        target_period_unit="per_week",
        period_conversion={"daysPerWeek": 5},
        flow_scope=mp.SCOPE_PR_ONLY,
        computed_at=FIXED_COMPUTED_AT,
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
# 规格 1：透传结构（metricAvailability / 换算错误 / 已应用换算）不得带出非有限数
# ---------------------------------------------------------------------------


def test_rework12_sanitize_structure_filters_nested_non_finite() -> None:
    """递归过滤只替换非有限浮点数；键、顺序、容器类型与其它取值保持不变。"""
    payload: dict[str, Any] = {
        "a": float("nan"),
        "b": [float("inf"), 1.0, "x", True, None],
        "c": {"d": (float("-inf"), 2.0)},
        "e": 3,
        "f": "text",
    }
    sanitized = ps._sanitize_structure(payload)
    assert sanitized == {
        "a": None,
        "b": [None, 1.0, "x", True, None],
        "c": {"d": (None, 2.0)},
        "e": 3,
        "f": "text",
    }
    assert isinstance(sanitized["c"]["d"], tuple)
    # 幂等：已过滤结构再次过滤不改变结果
    assert ps._sanitize_structure(sanitized) == sanitized


@pytest.mark.parametrize("bad", [float("inf"), float("-inf"), float("nan")])
def test_rework12_preview_report_excludes_non_finite_passthrough_structures(
    raw_case: CasePackage,
    monkeypatch: pytest.MonkeyPatch,
    bad: float,
) -> None:
    """回执摘要的透传结构含非有限数时，报告不得带出非有限数，且结构与门禁语义不变。"""
    overrides = {
        "periodConversionErrors": [
            {
                "flowCategory": "PR",
                "flowCode": "M1",
                "detail": bad,
                "nested": {"values": [bad, 1.0]},
            }
        ],
        "periodConversionsApplied": [{"flowCode": "M1", "factor": bad, "path": [bad]}],
        "metricAvailability": {
            key: {
                "available": True,
                "sourcePresent": True,
                "dataComplete": True,
                "value": bad,
                "nested": {"x": [bad]},
            }
            for key in EQUIVALENCE_KEYS
        },
    }
    _install_stub(
        monkeypatch,
        [
            _stub_receipt(active_types=[mp.PROCESS_ROUTING], summary_overrides=overrides)
            for _ in range(2)
        ],
    )

    report = _preview(raw_case)
    assert _non_finite_numbers(report) == []

    # 换算错误：条目与归属保留，非有限叶子按缺失处理
    errors = report["conversionErrors"]
    assert len(errors) == 1
    assert errors[0]["flowCategory"] == "PR"
    assert errors[0]["flowCode"] == "M1"
    assert errors[0]["detail"] is None
    assert errors[0]["nested"]["values"] == [None, 1.0]
    # 范围内筛选语义不变（PR 属当前有效统计范围）
    assert len(report["inScopeConversionErrors"]) == 1

    # 已应用换算：结构保留，非有限叶子按缺失处理
    applied = report["materialConversions"]
    assert len(applied) == 1
    assert applied[0]["flowCode"] == "M1"
    assert applied[0]["factor"] is None
    assert applied[0]["path"] == [None]

    # 年度视图的可用性结构同样过滤
    availability = report["annualVolume"]["before"]["metricAvailability"]
    assert availability["tvdActualPr"]["available"] is True
    assert availability["tvdActualPr"]["value"] is None
    assert availability["tvdActualPr"]["nested"]["x"] == [None]

    assert report["equivalenceStatus"] in {"equivalent", "undetermined", "not_equivalent"}


def test_rework12_preview_passthrough_structures_unchanged_when_finite(
    raw_case: CasePackage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """对照：透传结构为有限值时原样保留（不注入 None），范围外换算错误仍不连坐。"""
    errors = [{"flowCategory": "FT", "flowCode": "M2", "detail": 1.5}]
    applied = [{"flowCode": "M2", "factor": 2.5}]
    overrides = {
        "periodConversionErrors": errors,
        "periodConversionsApplied": applied,
        "metricAvailability": {
            key: {
                "available": True,
                "sourcePresent": True,
                "dataComplete": True,
                "value": 2.5,
            }
            for key in EQUIVALENCE_KEYS
        },
    }
    _install_stub(
        monkeypatch,
        [
            _stub_receipt(active_types=[mp.PROCESS_ROUTING], summary_overrides=overrides)
            for _ in range(2)
        ],
    )

    report = _preview(raw_case)
    assert _non_finite_numbers(report) == []
    assert report["conversionErrors"] == errors
    assert report["materialConversions"] == applied
    assert report["annualVolume"]["before"]["metricAvailability"]["tvdActualPr"]["value"] == 2.5
    # FT 不在当前有效统计范围（仅 PR）：不进入范围内阻断项
    assert report["inScopeConversionErrors"] == []
    assert report["equivalenceStatus"] in {"equivalent", "undetermined", "not_equivalent"}
