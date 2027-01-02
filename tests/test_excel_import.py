"""阶段 4A-1 Excel 模板与两阶段导入器回归测试（落盘隔离到 ``tmp_path``，不触碰项目 ``output/``）。

覆盖：6 页签模板结构与下拉/冻结/隐藏元数据页签、dry-run 严格零写盘、逐行中文报错、
原子落盘与初始回执、重名冲突、扩展名/体积/authorityStatusDefault 守卫、
``update_anchors`` 模式保留既有坐标与假设、新增工位入暂存带。
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest
from openpyxl import load_workbook

from engine.exporters.template_exporter import (
    DROPDOWN_FIRST_ROW,
    INSTRUCTION_MARKER,
    META_SHEET,
    SHEET_EQUIPMENT,
    SHEET_FLOWS,
    SHEET_PROJECT,
    SHEET_ROLES,
    SHEET_SPECS,
    build_template_workbook,
    canonical_header,
    export_template_bytes,
    sample_rows_from_workbook,
    spec_by_name,
)
from engine.parsers.case_builder import CaseConflictError
from engine.parsers.case_loader import validate_case_package
from engine.parsers.excel_importer import (
    ALLOWED_AUTHORITY_DEFAULTS,
    MAX_FILE_BYTES,
    ExcelImportError,
    PreviewTokenRequiredError,
    import_excel,
)

EXPECTED_FILES = [
    "anchors.json",
    "assumptions.json",
    "case.yaml",
    "scenarios/s01_baseline/scenario.yaml",
    "scenarios/s01_baseline/views/layout_2d.json",
]


@pytest.fixture()
def workspaces(tmp_path: Path) -> Path:
    directory = tmp_path / "workspaces"
    directory.mkdir()
    return directory


@pytest.fixture()
def template_bytes() -> bytes:
    return export_template_bytes(with_samples=True)


def _mutate(data: bytes, edits: list[tuple[str, int, int, Any]]) -> bytes:
    """按 (页签, 行, 列, 值) 改写模板并重新序列化为字节流。"""
    workbook = load_workbook(io.BytesIO(data))
    for sheet, row, column, value in edits:
        workbook[sheet].cell(row=row, column=column, value=value)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _preview_token(data: bytes, workspaces: Path, target_case_id: str = "demo-shop-01") -> str:
    """阶段 7A-2b：``update_anchors`` 正式提交前必须先预检取 ``previewToken``（两阶段流程）。"""
    preview = import_excel(
        data,
        filename="preview.xlsx",
        workspaces_dir=workspaces,
        dry_run=True,
        mode="update_anchors",
        target_case_id=target_case_id,
    )
    assert preview["valid"] is True
    assert preview["targetCaseVersion"]
    return str(preview["previewToken"])


# ---------------------------------------------------------------------------
# 模板生成器
# ---------------------------------------------------------------------------


def test_template_has_six_business_sheets_plus_hidden_meta() -> None:
    workbook = build_template_workbook(with_samples=True)
    assert workbook.sheetnames == [*[spec.name for spec in SHEET_SPECS], META_SHEET]
    assert workbook[META_SHEET].sheet_state == "hidden"

    for spec in SHEET_SPECS:
        worksheet = workbook[spec.name]
        headers = [cell.value for cell in worksheet[1]]
        assert headers == list(spec.headers)
        assert worksheet.freeze_panes == "A2"
        assert str(worksheet.cell(row=2, column=1).value).startswith(INSTRUCTION_MARKER)
        assert len(worksheet.data_validations.dataValidation) == len(spec.dropdowns)
        assert worksheet.max_row == DROPDOWN_FIRST_ROW + len(spec.samples) - 1

    assert sample_rows_from_workbook(workbook) == {
        spec.name: set(range(DROPDOWN_FIRST_ROW, DROPDOWN_FIRST_ROW + len(spec.samples)))
        for spec in SHEET_SPECS
    }


def test_template_without_samples_has_no_data_rows() -> None:
    workbook = build_template_workbook(with_samples=False)
    assert all(workbook[spec.name].max_row == 2 for spec in SHEET_SPECS)
    assert sample_rows_from_workbook(workbook) == {}


def test_canonical_header_normalizes_aliases() -> None:
    assert canonical_header("厂房宽度(m)") == "厂房宽(m)"
    assert canonical_header(" 中心X ") == "中心X(m)"
    assert canonical_header("工位名称") == "工位名称"
    assert canonical_header(None) == ""


def test_spec_by_name_rejects_unknown_sheet() -> None:
    assert spec_by_name(SHEET_PROJECT).name == SHEET_PROJECT
    with pytest.raises(KeyError):
        spec_by_name("7_不存在")


# ---------------------------------------------------------------------------
# dry-run 预检
# ---------------------------------------------------------------------------


def test_dry_run_is_valid_and_writes_nothing(workspaces: Path, template_bytes: bytes) -> None:
    result = import_excel(template_bytes, filename="template.xlsx", workspaces_dir=workspaces, dry_run=True)

    assert result["valid"] is True
    assert result["dryRun"] is True
    assert result["mode"] == "create_case"
    assert result["caseId"] == "demo-shop-01"
    assert result["summary"]["roleCount"] == 3
    assert result["summary"]["materialCount"] == 1
    assert result["summary"]["equipmentCount"] == 2
    assert result["summary"]["flowCount"] == 2
    assert result["summary"]["ruleCount"] == 1
    assert result["summary"]["stagedRoleIds"] == ["role-qa-final"]
    assert any("暂存带" in text for text in result["summary"]["warnings"])

    preview = result["preview"]
    assert preview["anchorCounts"]["manufacturingRoles"] == 3
    assert len(preview["placements"]) == 3
    assert preview["aisle"] == {"nodeCount": 4, "edgeCount": 4}
    assert list(workspaces.iterdir()) == []


def test_dry_run_reports_row_level_chinese_errors(workspaces: Path, template_bytes: bytes) -> None:
    """起点工位不存在 + 额定速度为负：逐行逐列报中文错误，且零写盘。"""
    broken = _mutate(
        template_bytes,
        [
            (SHEET_FLOWS, 3, 4, "不存在的工位"),
            (SHEET_EQUIPMENT, 3, 4, -1.0),
        ],
    )
    result = import_excel(broken, filename="broken.xlsx", workspaces_dir=workspaces, dry_run=True)

    assert result["valid"] is False
    errors = [issue for issue in result["issues"] if issue["severity"] == "error"]
    assert {issue["sheet"] for issue in errors} >= {SHEET_FLOWS, SHEET_EQUIPMENT}
    row_level = [issue for issue in errors if issue["sheet"] != "契约校验"]
    assert row_level and all(issue["row"] >= DROPDOWN_FIRST_ROW for issue in row_level)
    assert any("找不到名为「不存在的工位」" in issue["message"] for issue in errors)
    assert any("额定速度" in issue["message"] for issue in errors)
    assert list(workspaces.iterdir()) == []


def test_empty_template_fails_precheck(workspaces: Path) -> None:
    result = import_excel(
        export_template_bytes(with_samples=False),
        filename="empty.xlsx",
        workspaces_dir=workspaces,
        dry_run=True,
    )
    assert result["valid"] is False
    errors = [issue for issue in result["issues"] if issue["severity"] == "error"]
    assert len(errors) >= 2
    assert any("没有任何数据行" in issue["message"] for issue in errors)
    assert list(workspaces.iterdir()) == []


def test_ignore_sample_rows_leaves_no_data(workspaces: Path, template_bytes: bytes) -> None:
    result = import_excel(
        template_bytes,
        filename="template.xlsx",
        workspaces_dir=workspaces,
        dry_run=True,
        ignore_sample_rows=True,
    )
    assert result["valid"] is False
    assert result["summary"]["roleCount"] == 0


# ---------------------------------------------------------------------------
# 原子落盘
# ---------------------------------------------------------------------------


def test_commit_writes_package_and_returns_receipt(workspaces: Path, template_bytes: bytes) -> None:
    result = import_excel(template_bytes, filename="template.xlsx", workspaces_dir=workspaces, dry_run=False)

    assert result["valid"] is True
    case_dir = workspaces / "demo-shop-01"
    assert sorted(p.relative_to(case_dir).as_posix() for p in case_dir.rglob("*") if p.is_file()) == EXPECTED_FILES
    assert validate_case_package(case_dir) == []

    receipt = result["receiptSummary"]
    assert receipt is not None
    assert receipt["scenarioId"] == "s01_baseline"
    assert receipt["unreachableFlowCount"] == 0
    assert receipt["violationCount"] == 0
    assert len(receipt["metrics"]) == 12
    assert result["summary"]["evaluationWarnings"] == []

    layout = json.loads((case_dir / "scenarios" / "s01_baseline" / "views" / "layout_2d.json").read_text("utf-8"))
    assert len(layout["placements"]) == 3
    assert len(layout["aisleGraph"]["nodes"]) == 4


def test_failed_commit_returns_issues_and_writes_nothing(workspaces: Path, template_bytes: bytes) -> None:
    broken = _mutate(template_bytes, [(SHEET_FLOWS, 3, 4, "不存在的工位")])
    result = import_excel(broken, filename="broken.xlsx", workspaces_dir=workspaces, dry_run=False)

    assert result["valid"] is False
    assert result["dryRun"] is False
    assert list(workspaces.iterdir()) == []


def test_duplicate_case_id_conflicts(workspaces: Path, template_bytes: bytes) -> None:
    import_excel(template_bytes, filename="template.xlsx", workspaces_dir=workspaces, dry_run=False)

    again = import_excel(template_bytes, filename="template.xlsx", workspaces_dir=workspaces, dry_run=True)
    assert again["valid"] is False
    assert any("已存在" in issue["message"] for issue in again["issues"])

    with pytest.raises(CaseConflictError):
        import_excel(template_bytes, filename="template.xlsx", workspaces_dir=workspaces, dry_run=False)


def test_reserved_case_id_is_rejected(workspaces: Path, template_bytes: bytes) -> None:
    reserved = _mutate(template_bytes, [(SHEET_PROJECT, 3, 2, "bm_mfg_wh_01")])
    result = import_excel(
        reserved,
        filename="reserved.xlsx",
        workspaces_dir=workspaces,
        dry_run=True,
        reserved_case_ids=("bm_mfg_wh_01",),
    )
    assert result["valid"] is False
    assert any("只读基准" in issue["message"] for issue in result["issues"])


# ---------------------------------------------------------------------------
# 参数与文件守卫
# ---------------------------------------------------------------------------


def test_rejects_non_xlsx_extension(workspaces: Path, template_bytes: bytes) -> None:
    with pytest.raises(ExcelImportError) as excinfo:
        import_excel(template_bytes, filename="template.csv", workspaces_dir=workspaces, dry_run=True)
    assert excinfo.value.error_code == "INVALID_FILE"


def test_rejects_oversized_file(workspaces: Path) -> None:
    with pytest.raises(ExcelImportError) as excinfo:
        import_excel(b"x" * (MAX_FILE_BYTES + 1), filename="big.xlsx", workspaces_dir=workspaces, dry_run=True)
    assert excinfo.value.error_code == "FILE_TOO_LARGE"


def test_rejects_approved_authority_default(workspaces: Path, template_bytes: bytes) -> None:
    assert "approved" not in ALLOWED_AUTHORITY_DEFAULTS
    with pytest.raises(ExcelImportError) as excinfo:
        import_excel(
            template_bytes,
            filename="template.xlsx",
            workspaces_dir=workspaces,
            dry_run=True,
            authority_status_default="approved",
        )
    assert excinfo.value.error_code == "INVALID_PARAMETER"


# ---------------------------------------------------------------------------
# update_anchors 模式
# ---------------------------------------------------------------------------


def test_update_anchors_keeps_placements_and_assumptions(workspaces: Path, template_bytes: bytes) -> None:
    import_excel(template_bytes, filename="template.xlsx", workspaces_dir=workspaces, dry_run=False)
    case_dir = workspaces / "demo-shop-01"
    assumptions_before = (case_dir / "assumptions.json").read_bytes()

    result = import_excel(
        template_bytes,
        filename="template.xlsx",
        workspaces_dir=workspaces,
        dry_run=False,
        mode="update_anchors",
        target_case_id="demo-shop-01",
        preview_token=_preview_token(template_bytes, workspaces),
    )

    assert result["valid"] is True
    assert result["summary"]["keptPlacementCount"] == 3
    assert result["summary"]["stagedRoleIds"] == []
    assert result["summary"]["addedRoleIds"] == []
    assert result["summary"]["removedRoleIds"] == []
    assert result["summary"]["staleHint"]
    assert any("暂存带" in text for text in result["summary"]["warnings"])
    assert (case_dir / "assumptions.json").read_bytes() == assumptions_before
    assert validate_case_package(case_dir) == []

    layout = json.loads((case_dir / "scenarios" / "s01_baseline" / "views" / "layout_2d.json").read_text("utf-8"))
    assert len(layout["placements"]) == 3


def test_update_anchors_stages_newly_added_role(workspaces: Path, template_bytes: bytes) -> None:
    import_excel(template_bytes, filename="template.xlsx", workspaces_dir=workspaces, dry_run=False)
    case_dir = workspaces / "demo-shop-01"

    with_new_role = _mutate(
        template_bytes,
        [
            (SHEET_ROLES, 6, 1, "新增打磨区"),
            (SHEET_ROLES, 6, 2, "grinding-01"),
            (SHEET_ROLES, 6, 3, "工位"),
            (SHEET_ROLES, 6, 4, 4.0),
            (SHEET_ROLES, 6, 5, 4.0),
            (SHEET_ROLES, 6, 6, 30.0),
            (SHEET_ROLES, 6, 7, 20.0),
        ],
    )
    result = import_excel(
        with_new_role,
        filename="with-new-role.xlsx",
        workspaces_dir=workspaces,
        dry_run=False,
        mode="update_anchors",
        target_case_id="demo-shop-01",
        preview_token=_preview_token(with_new_role, workspaces),
    )

    assert result["valid"] is True
    assert result["summary"]["addedRoleIds"] == ["role-grinding-01"]
    assert result["summary"]["stagedRoleIds"] == ["role-grinding-01"]
    assert result["summary"]["keptPlacementCount"] == 3

    layout = json.loads((case_dir / "scenarios" / "s01_baseline" / "views" / "layout_2d.json").read_text("utf-8"))
    staged = next(item for item in layout["placements"] if item["targetRef"]["id"] == "role-grinding-01")
    # 更新模式不采用台账坐标，新增工位一律入暂存带
    assert staged["posX"] != 30.0
    assert validate_case_package(case_dir) == []
    assert sorted(p.name for p in workspaces.iterdir()) == ["demo-shop-01"]


def test_update_anchors_requires_existing_target(workspaces: Path, template_bytes: bytes) -> None:
    """预检阶段就要暴露目标案例不存在（不写盘、不抛异常，返回 error issue）。"""
    result = import_excel(
        template_bytes,
        filename="template.xlsx",
        workspaces_dir=workspaces,
        dry_run=True,
        mode="update_anchors",
        target_case_id="missing-case",
    )
    assert result["valid"] is False
    assert any("missing-case" in issue["message"] for issue in result["issues"])
    # 目标不存在时不发放 previewToken（无目录清单可承诺）
    assert "previewToken" not in result
    assert list(workspaces.iterdir()) == []

    # 阶段 7A-2b：正式提交缺 token → PREVIEW_TOKEN_REQUIRED（零写盘）
    with pytest.raises(PreviewTokenRequiredError):
        import_excel(
            template_bytes,
            filename="template.xlsx",
            workspaces_dir=workspaces,
            dry_run=False,
            mode="update_anchors",
            target_case_id="missing-case",
        )
    assert list(workspaces.iterdir()) == []

    # 携带 token 时仍走既有「目标不存在」错误路径（零写盘）
    committed = import_excel(
        template_bytes,
        filename="template.xlsx",
        workspaces_dir=workspaces,
        dry_run=False,
        mode="update_anchors",
        target_case_id="missing-case",
        preview_token="stale-or-arbitrary-token",
    )
    assert committed["valid"] is False
    assert list(workspaces.iterdir()) == []
