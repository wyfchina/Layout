"""阶段 7A-1 **第七次**独立复审的永久回归测试（3 项返修）。

对应《阶段 7A-1 第七次独立复审意见》的三项必修问题：

- 规范 1：``scripts/layout_cli.py`` 的 ``calculate`` 命令必须按
  ``metricSummary.metricAvailability`` 显示完整指标；不可达 / 换算不完整时保留的
  **部分结果**只允许出现在明确标注的诊断区（补 CLI 断路场景测试）。
- 规格 1：换算错误门禁必须按**生效排名指标所依赖的类别**判断——按 ``tvdActualFt``
  排名且 FT 数据完整时，无关的 PR 换算异常不得连坐（补「FT 可用、PR 换算异常」对照测试）；
  归属未知的历史回执（只有布尔标记 / 条目缺 ``flowCategory``）保守阻断，不得放宽。
- 规格 2：整案切周期预检的年度视图必须保留各指标可用性；相关物流或经济指标不完整时
  **不得**给出年度等效结论（补断路场景测试）。

约束：只用内存对象、基准案例的临时副本与临时目录；不连接真实 ``output/layout.db``、
不写仓库、不改冻结资产、不静默改既有断言。
"""

from __future__ import annotations

import copy
import json
import shutil
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from engine.parsers.case_loader import CasePackage, load_case
from engine.solvers import evaluator as ev
from engine.solvers import metric_policy as mp
from engine.solvers.period_switch import preview_period_switch

ROOT = Path(__file__).resolve().parents[1]
CASE_DIR = ROOT / "cases" / "benchmarks" / "bm_mfg_wh_01"
S01 = "s01_baseline"
S02 = "s02_improved"
S03 = "s03_fault_injection"
FIXED_COMPUTED_AT = "2026-12-25T06:30:00+08:00"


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


def _run_cli(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "layout_cli.py"), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=str(ROOT),
        check=False,
    )


def _broken_case_dir(tmp_path: Path) -> Path:
    """基准案例的临时副本：前两种物料改为周产量（PR 换算缺失），不触碰冻结资产。"""
    dst = tmp_path / "broken_case"
    shutil.copytree(CASE_DIR, dst)
    anchors_path = dst / "anchors.json"
    anchors = json.loads(anchors_path.read_text(encoding="utf-8"))
    for material in anchors["materialDefinitions"][:2]:
        material["periodUnit"] = "per_week"
    anchors_path.write_text(json.dumps(anchors, ensure_ascii=False, indent=2), encoding="utf-8")
    return dst


class _ReceiptResult:
    """仅供排名策略读取的最小结果外壳（历史回执回放用）。"""

    def __init__(self, receipt: dict[str, Any]) -> None:
        self.receipt = receipt
        self.scenario_id = str(receipt.get("scenarioId") or "")
        self.violations = list(receipt.get("violations") or [])


# ---------------------------------------------------------------------------
# 规范 1：CLI 按可用性显示完整指标，部分结果只进诊断区
# ---------------------------------------------------------------------------


def test_rework7_cli_gates_partial_results_into_diagnostic_area(tmp_path: Path) -> None:
    """断路 / 换算不完整时 CLI 不得把部分结果打印成完整指标。"""
    case_dir = _broken_case_dir(tmp_path)
    proc = _run_cli(
        [
            "calculate",
            "--case",
            str(case_dir),
            "--scenario",
            S02,
            "--out",
            str(tmp_path / "out"),
            "--no-store",
            "--flow-scope",
            "pr_only",
        ]
    )
    assert proc.returncode == 0, proc.stderr
    lines = [line.strip() for line in proc.stdout.splitlines()]

    # 正文只出现「不可用」，部分结果只允许出现在明确标注的诊断区
    pr_lines = [line for line in lines if "TVD_actual（PR）" in line]
    assert len(pr_lines) == 2
    assert pr_lines[0].startswith("TVD_euclid / TVD_actual（PR）：不可用")
    assert pr_lines[1].startswith("[诊断] PR：TVD_euclid / TVD_actual（PR）：")
    assert any(line.startswith("—— 部分结果诊断区") for line in lines)


def test_rework7_cli_prints_complete_metrics_when_available(tmp_path: Path) -> None:
    """数据完整时仍按完整指标打印，且不出现 PR 诊断行。"""
    proc = _run_cli(
        [
            "calculate",
            "--case",
            str(CASE_DIR),
            "--scenario",
            S02,
            "--out",
            str(tmp_path / "out"),
            "--no-store",
            "--flow-scope",
            "pr_only",
        ]
    )
    assert proc.returncode == 0, proc.stderr
    lines = [line.strip() for line in proc.stdout.splitlines()]
    assert any(line.startswith("TVD_euclid / TVD_actual（PR）：") for line in lines)
    assert not any(line.startswith("[诊断] PR：") for line in lines)


# ---------------------------------------------------------------------------
# 规格 1：换算错误门禁按生效指标的依赖范围判断
# ---------------------------------------------------------------------------


def test_rework7_conversion_error_records_flow_category(raw_case: CasePackage) -> None:
    """回执的换算错误必须带指标分组归属（供依赖范围门禁与审计使用）。"""
    result = _evaluate(_weekly_materials_case(raw_case), S02, mp.SCOPE_PR_ONLY)
    errors = result.receipt["metricSummary"]["periodConversionErrors"]
    assert errors
    assert {err["flowCategory"] for err in errors} == {"PR"}


def test_rework7_ft_ranking_survives_out_of_scope_pr_conversion_error(
    raw_case: CasePackage,
) -> None:
    """FT 可用、PR 换算异常：按 ``tvdActualFt`` 排名时不得被无关 PR 异常阻断。"""
    broken = _weekly_materials_case(raw_case)
    results = [_evaluate(broken, sid, mp.SCOPE_FT_ONLY) for sid in (S01, S02)]
    metas = [_scoped(broken, mp.SCOPE_FT_ONLY).case_meta] * 2

    summary = results[1].receipt["metricSummary"]
    assert summary["hasPeriodConversionError"] is True
    assert summary["metricAvailability"]["tvdActualFt"]["available"] is True
    assert summary["metricAvailability"]["tvdActualPr"]["available"] is False

    policy = mp.resolve_ranking_policy(results, metas)
    assert policy["activeMetricKey"] == "tvdActualFt"
    reasons = policy["eligibility"][S02]["ineligibleReasons"]
    assert reasons == []
    assert policy["eligibility"][S02]["isEligibleForRanking"] is True
    assert policy["recommendedScenarioIds"] == [S02]


def test_rework7_pr_ranking_still_blocked_by_own_conversion_error(
    raw_case: CasePackage,
) -> None:
    """同一案例按 PR 排名：依赖口径自身的换算异常仍必须阻断。"""
    broken = _weekly_materials_case(raw_case)
    results = [_evaluate(broken, sid, mp.SCOPE_PR_ONLY) for sid in (S01, S02)]
    metas = [_scoped(broken, mp.SCOPE_PR_ONLY).case_meta] * 2

    policy = mp.resolve_ranking_policy(results, metas)
    assert policy["activeMetricKey"] == "tvdActualPr"
    for sid in (S01, S02):
        reasons = policy["eligibility"][sid]["ineligibleReasons"]
        assert policy["eligibility"][sid]["isEligibleForRanking"] is False
        assert any("跨周期换算缺失" in reason for reason in reasons)
    assert policy["recommendedScenarioIds"] == []


def test_rework7_out_of_scope_conversion_error_keeps_economics_available(
    raw_case: CasePackage,
) -> None:
    """范围外换算异常不得使本口径的工时 / 台数 / 年运行成本不可用。"""
    result = _evaluate(_weekly_materials_case(raw_case), S02, mp.SCOPE_FT_ONLY)
    summary = result.receipt["metricSummary"]
    assert summary["physicalAggregateStatus"] == ev.AGGREGATE_OK
    for key in ("handlingHoursByEquipment", "requiredFleetByEquipment", "annualOpex"):
        assert summary["metricAvailability"][key]["available"] is True
    assert any("仅涉及当前有效统计范围之外" in note for note in summary["notes"])


def test_rework7_conversion_error_scopes_are_conservative() -> None:
    """归属未知（只有布尔标记 / 条目缺 ``flowCategory``）必须保守视为影响全部类别。"""
    assert mp.conversion_error_scopes(None) == ()
    assert mp.conversion_error_scopes([], has_error=False) == ()
    assert mp.conversion_error_scopes([], has_error=True) == (
        (mp.UNKNOWN_CONVERSION_CATEGORY, False),
    )
    assert mp.conversion_error_scopes([{"errorCode": "PERIOD_CONVERSION_MISSING"}]) == (
        (mp.UNKNOWN_CONVERSION_CATEGORY, False),
    )
    assert mp.conversion_error_scopes(
        [{"flowCategory": "PR", "errorCode": mp.CODE_PERIOD_CONVERSION_CONFLICT}]
    ) == (("PR", True),)


def test_rework7_legacy_receipt_without_flow_category_still_blocks(
    raw_case: CasePackage,
) -> None:
    """历史回执（条目缺 ``flowCategory``）保守阻断：不得因本次改动放宽既有门禁。"""
    broken = _weekly_materials_case(raw_case)
    result = _evaluate(broken, S02, mp.SCOPE_FT_ONLY)
    legacy_receipt = copy.deepcopy(result.receipt)
    for error in legacy_receipt["metricSummary"]["periodConversionErrors"]:
        error.pop("flowCategory", None)

    policy = mp.resolve_ranking_policy(
        [_ReceiptResult(legacy_receipt)],
        [_scoped(broken, mp.SCOPE_FT_ONLY).case_meta],
    )
    assert policy["activeMetricKey"] == "tvdActualFt"
    reasons = policy["eligibility"][S02]["ineligibleReasons"]
    assert policy["eligibility"][S02]["isEligibleForRanking"] is False
    assert any("跨周期换算缺失" in reason for reason in reasons)


# ---------------------------------------------------------------------------
# 规格 2：切周期预检不得把不完整结果判成年度等效
# ---------------------------------------------------------------------------


def test_rework7_period_switch_refuses_equivalence_on_partial_results(
    raw_case: CasePackage,
) -> None:
    """断路场景：切换前后都是相同的可达子集部分结果时不得给出等效结论。"""
    report = preview_period_switch(
        _scoped(raw_case, mp.SCOPE_PR_ONLY),
        raw_case.scenario(S03),
        target_period_unit="per_week",
        period_conversion={"daysPerWeek": 5},
        flow_scope=mp.SCOPE_PR_ONLY,
        computed_at=FIXED_COMPUTED_AT,
    )
    assert report["equivalent"] is False
    assert report["equivalenceStatus"] == "undetermined"
    assert "tvdActualPr" in report["incompleteMetrics"]
    assert any("不得给出年度等效结论" in reason for reason in report["reasons"])


def test_rework7_period_switch_annual_view_keeps_availability(
    raw_case: CasePackage,
) -> None:
    """年度视图必须保留各指标可用性（区分完整年度量与部分结果）。"""
    report = preview_period_switch(
        _scoped(raw_case, mp.SCOPE_PR_ONLY),
        raw_case.scenario(S03),
        target_period_unit="per_week",
        period_conversion={"daysPerWeek": 5},
        flow_scope=mp.SCOPE_PR_ONLY,
        computed_at=FIXED_COMPUTED_AT,
    )
    for side in ("before", "after"):
        availability = report["annualVolume"][side]["metricAvailability"]
        assert availability["tvdActualPr"]["available"] is False
        assert availability["tvdActualPr"]["dataComplete"] is False
        assert availability["annualOpex"]["available"] is False


def test_rework7_period_switch_keeps_equivalence_for_complete_case(
    raw_case: CasePackage,
) -> None:
    """数据完整且只改变计量周期时仍判等效（不得误伤既有结论）。"""
    report = preview_period_switch(
        _scoped(raw_case, mp.SCOPE_PR_ONLY),
        raw_case.scenario(S02),
        target_period_unit="per_week",
        period_conversion={"daysPerWeek": 5},
        flow_scope=mp.SCOPE_PR_ONLY,
        computed_at=FIXED_COMPUTED_AT,
    )
    assert report["equivalent"] is True
    assert report["equivalenceStatus"] == "equivalent"
    assert report["incompleteMetrics"] == []
    assert report["differences"] == []


def test_rework7_period_switch_ignores_out_of_scope_conversion_error(
    raw_case: CasePackage,
) -> None:
    """范围外（仅 FT 口径下的 PR）换算异常不得进入本次等效判定的换算阻断项。"""
    broken = _weekly_materials_case(raw_case)
    report = preview_period_switch(
        _scoped(broken, mp.SCOPE_FT_ONLY),
        broken.scenario(S02),
        target_period_unit="per_week",
        period_conversion={"daysPerWeek": 5},
        flow_scope=mp.SCOPE_FT_ONLY,
        computed_at=FIXED_COMPUTED_AT,
    )
    assert report["inScopeConversionErrors"] == []
    assert report["incompleteMetrics"] == []
    assert not any("存在未完成的周期换算" in reason for reason in report["reasons"])
