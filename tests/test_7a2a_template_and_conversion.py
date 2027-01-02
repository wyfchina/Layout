"""阶段 7A-2a：模板与导入契约扩展 + ``create_case`` 全口径与十条换算边闭环回归。

覆盖范围：

- 标准化 6 页签模板新增 9 个可选列（1_项目信息 8 列 + 6_空间约束规则 1 列），
  换算参数列与 ``metric_policy.PERIOD_CONVERSION_KEYS`` / ``PERIOD_CONVERSION_KEY_LABELS`` 严格 1:1；
- 旧 4A 模板（缺 9 列）继续可用：``prFtOverlapStatus="unknown"``、规则 ``isActive=True``；
- 十条有向换算边 + 多跳 + 按日派生 + 冲突反例，全部经 Excel 导入建案后核对评估换算倍率；
- 导入层比策略层更严：换算参数非数值 / 布尔 / 非有限 / 溢出 / ``<= 0`` 一律行/列级中文错误，
  ``dryRun=False`` 返 ``422 IMPORT_VALIDATION_FAILED`` 且零写盘、不建 SQLite；
- 策略层 ``normalize_period_conversion`` 对 ``<= 0`` 仍按缺参丢弃（证明未越界修改策略层）；
- 口径组合冲突（合并口径 + 未确认互不重叠）与规则停用（``isActive``）闭环；
- ``initial_receipt_summary()`` 纯内存评估，回执摘要含 ``policyVersion`` / ``configSnapshot`` /
  ``metricSummary`` / ``inputHashes.effectiveConfigSha256``。
"""

from __future__ import annotations

import io
import math
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from engine.exporters.template_exporter import (
    PERIOD_CONVERSION_COLUMNS,
    PROJECT_OPTIONAL_HEADERS,
    RULE_OPTIONAL_HEADERS,
    SHEET_MATERIALS,
    SHEET_PROJECT,
    SHEET_ROLES,
    SHEET_RULES,
    build_template_workbook,
    canonical_header,
    spec_by_name,
)
from engine.parsers.case_loader import load_case
from engine.parsers.excel_importer import _finite_number, import_excel
from engine.solvers import metric_policy as mp
from engine.solvers.evaluator import evaluate_scenario
from web.api.deps import Settings, get_settings
from web.api.main import app

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_ROW = 3
XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
CONVERSION_LABEL_BY_KEY = dict(PERIOD_CONVERSION_COLUMNS)


# ---------------------------------------------------------------------------
# 夹具与工具
# ---------------------------------------------------------------------------


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    return Settings(
        project_root=PROJECT_ROOT,
        benchmarks_dir=PROJECT_ROOT / "cases" / "benchmarks",
        examples_dir=PROJECT_ROOT / "cases" / "examples",
        workspaces_dir=tmp_path / "workspaces",
        db_path=tmp_path / "layout.db",
    )


@pytest.fixture()
def client(settings: Settings) -> Iterator[TestClient]:
    app.dependency_overrides[get_settings] = lambda: settings
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _column_index(worksheet: Any, header: str) -> int:
    for index, cell in enumerate(worksheet[1], start=1):
        if canonical_header(cell.value) == header:
            return index
    raise AssertionError(f"模板缺少表头：{header}")


def _set(worksheet: Any, header: str, value: Any, *, row: int = DATA_ROW) -> None:
    worksheet.cell(row=row, column=_column_index(worksheet, header), value=value)


def _workbook_bytes(mutate: Any = None) -> bytes:
    workbook = build_template_workbook()
    if mutate is not None:
        mutate(workbook)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _period_workbook(
    *,
    case_period: str,
    material_period: str,
    params: dict[str, float] | None = None,
    periods_per_year: int | None = None,
) -> bytes:
    """按「案例评价周期 + 物料产量周期 + 换算参数」生成台账字节流。"""

    def mutate(workbook: Any) -> None:
        project = workbook[SHEET_PROJECT]
        materials = workbook[SHEET_MATERIALS]
        _set(project, "评价周期", case_period)
        _set(materials, "产量周期", material_period)
        if periods_per_year is not None:
            _set(project, "年周期数", periods_per_year)
        for key, value in (params or {}).items():
            _set(project, CONVERSION_LABEL_BY_KEY[key], value)

    return _workbook_bytes(mutate)


def _import(data: bytes, workspaces: Path, *, dry_run: bool = False) -> dict[str, Any]:
    return import_excel(
        data,
        filename="7a2a.xlsx",
        workspaces_dir=workspaces,
        dry_run=dry_run,
        mode="create_case",
    )


def _evaluate(case_dir: Path) -> Any:
    package = load_case(case_dir)
    scenario_id = sorted(package.scenarios)[0]
    return evaluate_scenario(package, package.scenario(scenario_id))


def _errors(result: dict[str, Any]) -> list[dict[str, Any]]:
    return [issue for issue in result["issues"] if issue["severity"] == "error"]


def _upload(client: TestClient, data: bytes, *, dry_run: bool) -> Any:
    return client.post(
        "/api/cases/import/excel",
        files={"file": ("7a2a.xlsx", data, XLSX_MEDIA_TYPE)},
        data={"dryRun": "true" if dry_run else "false", "mode": "create_case"},
    )


# ---------------------------------------------------------------------------
# 1. 模板契约：9 个可选列 + 换算参数 1:1
# ---------------------------------------------------------------------------


def test_template_exposes_nine_optional_columns_aligned_with_metric_policy() -> None:
    project = spec_by_name(SHEET_PROJECT)
    rules = spec_by_name(SHEET_RULES)

    assert len(PROJECT_OPTIONAL_HEADERS) == 8
    assert RULE_OPTIONAL_HEADERS == ("是否启用",)
    assert tuple(header for _key, header in PERIOD_CONVERSION_COLUMNS) == tuple(
        mp.PERIOD_CONVERSION_KEY_LABELS[key] for key in mp.PERIOD_CONVERSION_KEYS
    )
    # 可选列不进必需表头（旧 4A 模板缺列不报错）
    assert set(PROJECT_OPTIONAL_HEADERS).isdisjoint(project.required_headers)
    assert set(RULE_OPTIONAL_HEADERS).isdisjoint(rules.required_headers)
    assert len(project.headers) == len(project.instructions) == 17
    assert len(rules.headers) == len(rules.instructions) == 13
    # 枚举列带 Excel 下拉
    for header in ("PR/FT重叠状态", "默认物理来源", "默认排名指标"):
        assert header in project.dropdowns
    assert "是否启用" in rules.dropdowns


def test_old_template_without_new_columns_still_creates_case(tmp_path: Path) -> None:
    def mutate(workbook: Any) -> None:
        for sheet_name, optional in (
            (SHEET_PROJECT, PROJECT_OPTIONAL_HEADERS),
            (SHEET_RULES, RULE_OPTIONAL_HEADERS),
        ):
            worksheet = workbook[sheet_name]
            for index in sorted((_column_index(worksheet, header) for header in optional), reverse=True):
                worksheet.delete_cols(index)

    result = _import(_workbook_bytes(mutate), tmp_path / "workspaces")
    assert result["valid"] is True, result["issues"]

    package = load_case(tmp_path / "workspaces" / result["caseId"])
    assert package.case_meta["prFtOverlapStatus"] == mp.OVERLAP_UNKNOWN
    assert package.case_meta["defaultPhysicalFlowScope"] == mp.SCOPE_AUTO
    assert package.case_meta["defaultRankingMetric"] == mp.RANKING_METRIC_AUTO
    assert "periodConversion" not in package.case_meta
    assert [rule["isActive"] for rule in package.anchors["spatialConstraintRules"]] == [True]


# ---------------------------------------------------------------------------
# 2. 十条有向换算边 + 多跳 + 按日派生
# ---------------------------------------------------------------------------

PERIOD_EDGES: tuple[tuple[str, str, dict[str, float], float], ...] = (
    ("per_shift", "per_day", {"shiftsPerDay": 2}, 2.0),
    ("per_day", "per_shift", {"shiftsPerDay": 2}, 0.5),
    ("per_day", "per_week", {"daysPerWeek": 5}, 5.0),
    ("per_week", "per_day", {"daysPerWeek": 5}, 0.2),
    ("per_week", "per_month", {"weeksPerMonth": 4}, 4.0),
    ("per_month", "per_week", {"weeksPerMonth": 4}, 0.25),
    ("per_month", "per_year", {"monthsPerYear": 12}, 12.0),
    ("per_year", "per_month", {"monthsPerYear": 12}, 1.0 / 12.0),
    ("per_day", "per_year", {"daysPerYear": 250}, 250.0),
    ("per_year", "per_day", {"daysPerYear": 250}, 0.004),
    ("per_month", "per_day", {"weeksPerMonth": 4, "daysPerWeek": 5}, 0.05),
)


@pytest.mark.parametrize(
    ("material_period", "case_period", "params", "expected"),
    PERIOD_EDGES,
    ids=[f"{src}->{dst}" for src, dst, _params, _expected in PERIOD_EDGES],
)
def test_period_conversion_edges_via_excel_import(
    tmp_path: Path,
    material_period: str,
    case_period: str,
    params: dict[str, float],
    expected: float,
) -> None:
    data = _period_workbook(case_period=case_period, material_period=material_period, params=params)
    result = _import(data, tmp_path / "workspaces")
    assert result["valid"] is True, result["issues"]

    package = load_case(tmp_path / "workspaces" / result["caseId"])
    assert package.case_meta["periodConversion"] == params

    receipt = _evaluate(tmp_path / "workspaces" / result["caseId"]).receipt
    applied = receipt["metricSummary"]["periodConversionsApplied"]
    assert applied, "跨周期物料必须留下换算明细"
    for item in applied:
        assert item["fromPeriod"] == material_period
        assert item["toPeriod"] == case_period
        assert item["factor"] == pytest.approx(expected, rel=1e-12)
    assert receipt["metricSummary"]["periodConversionErrors"] == []


def test_derived_per_year_to_per_day_uses_case_period_unit(tmp_path: Path) -> None:
    """按日案例：``periodsPerYear`` 参与 ``per_year -> per_day``（不填 ``daysPerYear``）。"""
    data = _period_workbook(
        case_period="per_day",
        material_period="per_year",
        params={},
        periods_per_year=250,
    )
    result = _import(data, tmp_path / "workspaces")
    assert result["valid"] is True, result["issues"]

    package = load_case(tmp_path / "workspaces" / result["caseId"])
    assert "daysPerYear" not in (package.case_meta.get("periodConversion") or {})

    receipt = _evaluate(tmp_path / "workspaces" / result["caseId"]).receipt
    applied = receipt["metricSummary"]["periodConversionsApplied"]
    assert applied and applied[0]["factor"] == pytest.approx(0.004, rel=1e-12)
    assert applied[0]["params"] == ["periodsPerYear"]


def test_non_daily_case_does_not_misuse_periods_per_year(tmp_path: Path) -> None:
    """按周案例：``periodsPerYear`` 不得充当「年工作日数」候选（缺参必须报缺失）。"""
    data = _period_workbook(
        case_period="per_week",
        material_period="per_year",
        params={},
        periods_per_year=250,
    )
    result = _import(data, tmp_path / "workspaces", dry_run=True)
    assert result["valid"] is False
    issue = _errors(result)[0]
    assert issue["code"] == mp.CODE_PERIOD_CONVERSION_MISSING
    assert "冲突" not in issue["message"]


def test_missing_conversion_params_listed_in_chinese(tmp_path: Path) -> None:
    data = _period_workbook(case_period="per_day", material_period="per_week", params={})
    result = _import(data, tmp_path / "workspaces", dry_run=True)
    assert result["valid"] is False
    issue = _errors(result)[0]
    assert issue["sheet"] == SHEET_MATERIALS
    assert issue["row"] == DATA_ROW
    assert issue["column"] == "产量周期"
    assert issue["code"] == mp.CODE_PERIOD_CONVERSION_MISSING
    assert mp.PERIOD_CONVERSION_KEY_LABELS["daysPerWeek"] in issue["message"]
    assert "补充缺失参数" not in issue["message"]


# ---------------------------------------------------------------------------
# 3. 冲突反例：422 零写盘、中文列出冲突路径与倍率
# ---------------------------------------------------------------------------

CONFLICT_CASES: tuple[tuple[str, dict[str, float], int], ...] = (
    ("periodsPerYear-vs-daysPerYear", {"daysPerYear": 300}, 250),
    ("multihop-240-vs-daysPerYear-300", {"daysPerWeek": 5, "weeksPerMonth": 4, "monthsPerYear": 12, "daysPerYear": 300}, 240),
)


@pytest.mark.parametrize(
    ("_name", "params", "periods_per_year"),
    CONFLICT_CASES,
    ids=[name for name, _params, _ppy in CONFLICT_CASES],
)
def test_conflicting_conversion_paths_blocked_zero_write(
    tmp_path: Path,
    _name: str,
    params: dict[str, float],
    periods_per_year: int,
) -> None:
    data = _period_workbook(
        case_period="per_day",
        material_period="per_year",
        params=params,
        periods_per_year=periods_per_year,
    )
    workspaces = tmp_path / "workspaces"
    result = _import(data, workspaces, dry_run=True)
    assert result["valid"] is False
    issue = _errors(result)[0]
    assert issue["code"] == mp.CODE_PERIOD_CONVERSION_CONFLICT
    assert issue["sheet"] == SHEET_MATERIALS
    assert issue["row"] == DATA_ROW
    assert "折算倍率" in issue["message"]
    assert "补充缺失参数" not in issue["message"]
    assert not workspaces.exists() or not any(workspaces.iterdir())


def test_conflicting_conversion_paths_return_422_without_writing(
    client: TestClient,
    settings: Settings,
) -> None:
    data = _period_workbook(
        case_period="per_day",
        material_period="per_year",
        params={"daysPerYear": 300},
        periods_per_year=250,
    )
    response = _upload(client, data, dry_run=False)
    assert response.status_code == 422, response.text
    payload = response.json()
    assert payload["errorCode"] == "IMPORT_VALIDATION_FAILED"
    assert any(issue["code"] == mp.CODE_PERIOD_CONVERSION_CONFLICT for issue in payload["issues"])
    assert not (settings.workspaces_dir / "demo-shop-01").exists()
    assert not settings.db_path.exists()


# ---------------------------------------------------------------------------
# 4. 导入层更严：换算参数 <= 0 / 非数值 / 布尔 / 非有限 / 溢出
# ---------------------------------------------------------------------------

INVALID_CONVERSION_VALUES: tuple[tuple[str, Any], ...] = (
    ("zero", 0),
    ("negative", -5),
    ("text", "abc"),
    ("bool", True),
    ("nan", "NaN"),
    ("infinity", "Infinity"),
    ("negative-infinity", "-Infinity"),
    ("overflow-text", "1e999"),
)


@pytest.mark.parametrize(
    ("_name", "value"),
    INVALID_CONVERSION_VALUES,
    ids=[name for name, _value in INVALID_CONVERSION_VALUES],
)
def test_invalid_conversion_values_reported_at_cell(tmp_path: Path, _name: str, value: Any) -> None:
    def mutate(workbook: Any) -> None:
        _set(workbook[SHEET_PROJECT], mp.PERIOD_CONVERSION_KEY_LABELS["daysPerWeek"], value)

    result = _import(_workbook_bytes(mutate), tmp_path / "workspaces", dry_run=True)
    assert result["valid"] is False
    issue = next(item for item in _errors(result) if item["column"] == mp.PERIOD_CONVERSION_KEY_LABELS["daysPerWeek"])
    assert issue["sheet"] == SHEET_PROJECT
    assert issue["row"] == DATA_ROW
    assert issue["code"] == "INVALID_PERIOD_CONVERSION_VALUE"
    assert "有限正数" in issue["message"]
    assert "补充缺失参数" not in issue["message"]


def test_non_positive_conversion_value_returns_422_without_writing(
    client: TestClient,
    settings: Settings,
) -> None:
    def mutate(workbook: Any) -> None:
        _set(workbook[SHEET_PROJECT], mp.PERIOD_CONVERSION_KEY_LABELS["shiftsPerDay"], -5)

    response = _upload(client, _workbook_bytes(mutate), dry_run=False)
    assert response.status_code == 422, response.text
    assert response.json()["errorCode"] == "IMPORT_VALIDATION_FAILED"
    assert not (settings.workspaces_dir / "demo-shop-01").exists()
    assert not settings.db_path.exists()


def test_other_numeric_columns_reject_non_finite(tmp_path: Path) -> None:
    def mutate(workbook: Any) -> None:
        _set(workbook[SHEET_MATERIALS], "计划产量", "NaN")

    result = _import(_workbook_bytes(mutate), tmp_path / "workspaces", dry_run=True)
    assert result["valid"] is False
    issue = next(item for item in _errors(result) if item["column"] == "计划产量")
    assert issue["sheet"] == SHEET_MATERIALS
    assert issue["code"] == "INVALID_NUMERIC_VALUE"
    assert "非有限数" in issue["message"]


def test_finite_number_rejects_overflowing_huge_integer() -> None:
    number, reason = _finite_number(10**400)
    assert number is None
    assert reason == "溢出超大整数"
    assert _finite_number(True) == (None, None)
    assert _finite_number(None) == (None, None)
    assert _finite_number("") == (None, None)


def test_strategy_layer_still_drops_non_positive_conversion_params() -> None:
    """策略层未被越界修改：``<= 0`` 仍按缺参丢弃。"""
    assert mp.normalize_period_conversion({"daysPerWeek": 0}) == {}
    assert mp.normalize_period_conversion({"daysPerWeek": -5}) == {}
    with pytest.raises(mp.MetricPolicyError) as excinfo:
        mp.resolve_period_conversion("per_day", "per_week", {"daysPerWeek": 0})
    assert excinfo.value.error_code == mp.CODE_PERIOD_CONVERSION_MISSING


# ---------------------------------------------------------------------------
# 5. 口径组合与规则停用
# ---------------------------------------------------------------------------


def _merged_workbook(*, is_active: str | None = None, place_roles: bool = True) -> bytes:
    def mutate(workbook: Any) -> None:
        project = workbook[SHEET_PROJECT]
        _set(project, "PR/FT重叠状态", "已确认互不重叠")
        _set(project, "默认物理来源", "工艺与起止合并")
        _set(project, "默认排名指标", "合并物理总距")
        if place_roles:
            roles = workbook[SHEET_ROLES]
            _set(roles, "中心X(m)", 21.5, row=5)
            _set(roles, "中心Y(m)", 8.0, row=5)
        if is_active is not None:
            _set(workbook[SHEET_RULES], "是否启用", is_active)

    return _workbook_bytes(mutate)


def test_disjoint_confirmed_physical_pr_ft_ranks_by_merged_pr_and_ft(tmp_path: Path) -> None:
    result = _import(_merged_workbook(), tmp_path / "workspaces")
    assert result["valid"] is True, result["issues"]

    case_dir = tmp_path / "workspaces" / result["caseId"]
    package = load_case(case_dir)
    assert package.case_meta["prFtOverlapStatus"] == mp.OVERLAP_DISJOINT_CONFIRMED
    assert package.case_meta["defaultPhysicalFlowScope"] == mp.SCOPE_PHYSICAL_PR_FT
    assert package.case_meta["defaultRankingMetric"] == "tvdActualPhysical"

    receipt = _evaluate(case_dir).receipt
    snapshot = receipt["configSnapshot"]
    summary = receipt["metricSummary"]
    assert snapshot["effectiveLogisticsScope"] == mp.SCOPE_PHYSICAL_PR_FT
    assert snapshot["prFtOverlapStatus"] == mp.OVERLAP_DISJOINT_CONFIRMED
    assert summary["resolvedScope"] == mp.SCOPE_PHYSICAL_PR_FT
    assert set(summary["activePhysicalFlowTypes"]) == {mp.PROCESS_ROUTING, mp.FROM_TO_TRIP}
    assert summary["metricAvailability"]["tvdActualPhysical"]["available"] is True
    assert receipt["metrics"]["tvdActualPr"] > 0
    assert receipt["metrics"]["tvdActualFt"] > 0


def test_inactive_rule_does_not_trigger_violation(tmp_path: Path) -> None:
    inactive = _import(_merged_workbook(is_active="否"), tmp_path / "workspaces-inactive")
    assert inactive["valid"] is True, inactive["issues"]
    inactive_dir = tmp_path / "workspaces-inactive" / inactive["caseId"]
    package = load_case(inactive_dir)
    assert [rule["isActive"] for rule in package.anchors["spatialConstraintRules"]] == [False]
    assert _evaluate(inactive_dir).receipt["violations"] == []

    active = _import(_merged_workbook(is_active="是"), tmp_path / "workspaces-active")
    assert active["valid"] is True, active["issues"]
    active_dir = tmp_path / "workspaces-active" / active["caseId"]
    assert [rule["isActive"] for rule in load_case(active_dir).anchors["spatialConstraintRules"]] == [True]
    assert len(_evaluate(active_dir).receipt["violations"]) >= 1


def test_scope_conflict_blocks_import(tmp_path: Path) -> None:
    def mutate(workbook: Any) -> None:
        _set(workbook[SHEET_PROJECT], "默认物理来源", "工艺与起止合并")

    result = _import(_workbook_bytes(mutate), tmp_path / "workspaces", dry_run=True)
    assert result["valid"] is False
    issue = _errors(result)[0]
    assert issue["code"] == mp.CODE_SCOPE_CONFLICT_PR_FT_OVERLAP
    assert issue["sheet"] == SHEET_PROJECT
    assert issue["column"] == "默认物理来源"
    assert "互不重叠" in issue["message"]


def test_scope_conflict_returns_422_without_sqlite(client: TestClient, settings: Settings) -> None:
    def mutate(workbook: Any) -> None:
        _set(workbook[SHEET_PROJECT], "默认排名指标", "合并物理总距")

    response = _upload(client, _workbook_bytes(mutate), dry_run=False)
    assert response.status_code == 422, response.text
    assert response.json()["errorCode"] == "IMPORT_VALIDATION_FAILED"
    assert not (settings.workspaces_dir / "demo-shop-01").exists()
    assert not settings.db_path.exists()


def test_invalid_enum_value_reported_at_cell(tmp_path: Path) -> None:
    def mutate(workbook: Any) -> None:
        _set(workbook[SHEET_PROJECT], "默认物理来源", "全部相加")

    result = _import(_workbook_bytes(mutate), tmp_path / "workspaces", dry_run=True)
    assert result["valid"] is False
    issue = _errors(result)[0]
    assert issue["code"] == "INVALID_ENUM_VALUE"
    assert issue["column"] == "默认物理来源"


def test_rule_distance_range_validated(tmp_path: Path) -> None:
    def mutate(workbook: Any) -> None:
        rules = workbook[SHEET_RULES]
        _set(rules, "最小距离(m)", 5.0)
        _set(rules, "最大距离(m)", 2.0)

    result = _import(_workbook_bytes(mutate), tmp_path / "workspaces", dry_run=True)
    assert result["valid"] is False
    issue = next(item for item in _errors(result) if item["column"] == "最大距离(m)")
    assert issue["code"] == "INVALID_RULE_DISTANCE_RANGE"


# ---------------------------------------------------------------------------
# 6. create_case 落盘回执摘要（纯内存评估、不写 SQLite）
# ---------------------------------------------------------------------------


def test_receipt_summary_exposes_policy_snapshot_and_hashes(tmp_path: Path) -> None:
    result = _import(_merged_workbook(is_active="是"), tmp_path / "workspaces")
    assert result["valid"] is True, result["issues"]

    summary = result["receiptSummary"]
    assert summary is not None
    assert summary["policyVersion"] == mp.POLICY_VERSION
    assert summary["configSnapshot"]["effectiveLogisticsScope"] == mp.SCOPE_PHYSICAL_PR_FT
    assert summary["metricSummary"]["resolvedScope"] == mp.SCOPE_PHYSICAL_PR_FT
    assert summary["inputHashes"]["effectiveConfigSha256"]
    assert summary["metrics"]
    # 初始评估全程纯内存：不建 SQLite
    assert not (tmp_path / "layout.db").exists()


def test_import_writes_period_conversion_into_case_yaml(tmp_path: Path) -> None:
    data = _period_workbook(
        case_period="per_month",
        material_period="per_week",
        params={"weeksPerMonth": 4},
    )
    result = _import(data, tmp_path / "workspaces")
    assert result["valid"] is True, result["issues"]
    package = load_case(tmp_path / "workspaces" / result["caseId"])
    assert package.case_meta["periodConversion"] == {"weeksPerMonth": 4.0}
    assert math.isclose(package.case_meta["periodsPerYear"], 250.0)


# ---------------------------------------------------------------------------
# 7. HTTP 端到端提交场景：非有限值一律 422 + 零写盘 + 不建 SQLite
#    （独立复审补测：预检路径之外，必须在 HTTP 提交路径上断言）
# ---------------------------------------------------------------------------

HTTP_NON_FINITE_SCENARIOS: tuple[tuple[str, str, str, Any, str], ...] = (
    (
        "conversion-nan",
        SHEET_PROJECT,
        mp.PERIOD_CONVERSION_KEY_LABELS["daysPerWeek"],
        "NaN",
        "INVALID_PERIOD_CONVERSION_VALUE",
    ),
    (
        "conversion-infinity",
        SHEET_PROJECT,
        mp.PERIOD_CONVERSION_KEY_LABELS["shiftsPerDay"],
        "Infinity",
        "INVALID_PERIOD_CONVERSION_VALUE",
    ),
    (
        "conversion-negative-infinity",
        SHEET_PROJECT,
        mp.PERIOD_CONVERSION_KEY_LABELS["monthsPerYear"],
        "-Infinity",
        "INVALID_PERIOD_CONVERSION_VALUE",
    ),
    (
        "conversion-overflow-text",
        SHEET_PROJECT,
        mp.PERIOD_CONVERSION_KEY_LABELS["daysPerYear"],
        "1e999",
        "INVALID_PERIOD_CONVERSION_VALUE",
    ),
    (
        "numeric-column-nan",
        SHEET_MATERIALS,
        "计划产量",
        "NaN",
        "INVALID_NUMERIC_VALUE",
    ),
    (
        "numeric-column-infinity",
        SHEET_MATERIALS,
        "计划产量",
        "Infinity",
        "INVALID_NUMERIC_VALUE",
    ),
    (
        "numeric-column-overflow-text",
        SHEET_MATERIALS,
        "计划产量",
        "1e999",
        "INVALID_NUMERIC_VALUE",
    ),
)


@pytest.mark.parametrize(
    ("_name", "sheet_name", "column", "value", "expected_code"),
    HTTP_NON_FINITE_SCENARIOS,
    ids=[item[0] for item in HTTP_NON_FINITE_SCENARIOS],
)
def test_non_finite_values_return_422_without_writing(
    client: TestClient,
    settings: Settings,
    _name: str,
    sheet_name: str,
    column: str,
    value: Any,
    expected_code: str,
) -> None:
    """非有限值经 HTTP 提交（``dryRun=false``）必须 422、零写盘、不建 SQLite。"""

    def mutate(workbook: Any) -> None:
        _set(workbook[sheet_name], column, value)

    response = _upload(client, _workbook_bytes(mutate), dry_run=False)
    assert response.status_code == 422, response.text
    payload = response.json()
    assert payload["errorCode"] == "IMPORT_VALIDATION_FAILED"
    assert any(
        issue["sheet"] == sheet_name
        and issue["column"] == column
        and issue["row"] == DATA_ROW
        and issue["code"] == expected_code
        for issue in payload["issues"]
    ), payload["issues"]
    # 零写盘：案例目录未创建、工作区无任何落盘内容、SQLite 未创建
    assert not (settings.workspaces_dir / "demo-shop-01").exists()
    assert not settings.workspaces_dir.exists() or not any(settings.workspaces_dir.iterdir())
    assert not settings.db_path.exists()


def test_valid_http_import_creates_case_without_sqlite(client: TestClient, settings: Settings) -> None:
    """对照组：同一 HTTP 入口在内容合法时正常落盘，且初始评估仍不写 SQLite。"""
    response = _upload(client, _workbook_bytes(), dry_run=False)
    assert response.status_code == 201, response.text
    payload = response.json()
    assert payload["valid"] is True
    assert (settings.workspaces_dir / payload["caseId"] / "case.yaml").exists()
    assert payload["receiptSummary"]["inputHashes"]["effectiveConfigSha256"]
    assert not settings.db_path.exists()
