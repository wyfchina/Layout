"""阶段 4B-1 任务 2/3：Hexaly 6 页签 Excel 导出与回传权威复核回归测试。

覆盖：6 页签结构、``xl/workbook.xml`` 隐藏定义名（引擎 / 目标 / 决策区 / 显式上下界 / 整数
约束 / 时限）、公式兼容性（无 ``#REF!`` / ``#NAME?``、禁用 Excel 365 独有函数）、回传双路径
读值（缓存值优先 + 决策格兜底）、阶段 1 权威复核黄金值、源指纹失配告警、落盘强制未批准草稿
标记与重名冲突，以及非法选项 / 缺失工位 / 重复槽位 / 扩展名与体积门禁。

全部读写均隔离在内存与 ``tmp_path``，**不写入项目 ``output/``，不触碰只读基准**。
"""

from __future__ import annotations

import io
import itertools
import json
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

import pytest
from openpyxl import load_workbook

from engine.exporters.hexaly_excel_exporter import (
    SHEET_DASHBOARD,
    SHEET_IMPORT,
    SHEET_NAMES,
    export_hexaly_workbook,
)
from engine.parsers.case_builder import CaseConflictError
from engine.parsers.hexaly_excel_importer import (
    MAX_WORKBOOK_BYTES,
    HexalyImportError,
    import_hexaly_workbook,
)
from engine.solvers.optimizer import AssignmentModel

BENCHMARK_DIR = Path(__file__).resolve().parents[1] / "cases" / "benchmarks" / "bm_mfg_wh_01"
SOLVER_OPT_PATH = BENCHMARK_DIR / "scenarios" / "s02_improved" / "views" / "solver_opt.json"
FIXED_COMPUTED_AT = "2026-12-25T06:30:00+08:00"
EXPORTED_AT = "2026-12-26T10:00:00+08:00"
NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}

#: 起点情景经阶段 1 权威复核的 TVD_actual(PR) 黄金值与混行/逆流冲突数
GOLDEN_TVD_PR = {"s01_baseline": 4218.725865914974, "s02_improved": 3160.0}
GOLDEN_CONFLICTS = {"s01_baseline": 7, "s02_improved": 9}
#: 两基准的最优决策索引（工位内选项序号，1 起）
OPTIMAL_LOCAL_IDX = {"role-cnc-02": 3, "role-wash-01": 1, "role-asm-01": 5}
#: 共享同一槽位的两个选项（用于重复槽位校验）
SHARED_SLOT_IDX = {"role-cnc-02": 3, "role-asm-01": 3}

SCENARIO_IDS = ["s01_baseline", "s02_improved"]


@pytest.fixture(scope="module")
def solver_opt() -> dict[str, Any]:
    return json.loads(SOLVER_OPT_PATH.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------


def _export(case, scenario_id: str, solver_opt: dict[str, Any], **kwargs: Any) -> bytes:
    return export_hexaly_workbook(
        case,
        case.scenario(scenario_id),
        solver_opt,
        exported_at=EXPORTED_AT,
        **kwargs,
    )


def _defined_names(payload: bytes) -> dict[str, tuple[str, str, str]]:
    """直接解析最终 ``.xlsx`` 二进制中的 ``xl/workbook.xml`` 定义名。"""
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        root = ET.fromstring(archive.read("xl/workbook.xml"))
    return {
        node.get("name"): (
            node.get("localSheetId") or "",
            node.get("hidden") or "",
            (node.text or "").strip(),
        )
        for node in root.findall(".//m:definedName", NS)
    }


def _formulas(payload: bytes) -> list[str]:
    workbook = load_workbook(io.BytesIO(payload))
    return [
        cell.value
        for sheet in workbook.worksheets
        for row in sheet.iter_rows()
        for cell in row
        if isinstance(cell.value, str) and cell.value.startswith("=")
    ]


def _resolve_ref(payload: bytes, ref: str) -> Any:
    """把 ``'页签'!$C$40`` 形式的引用解析为单元格值。"""
    sheet, _, cell = ref.rpartition("!")
    workbook = load_workbook(io.BytesIO(payload))
    return workbook[sheet.strip("'")][cell.replace("$", "")].value


def _set_decisions(payload: bytes, values: dict[str, int]) -> bytes:
    """改写 ``1_高管看板与决策`` 的整数决策格（Excel 侧求解器唯一可改的一列）。"""
    workbook = load_workbook(io.BytesIO(payload))
    sheet = workbook[SHEET_DASHBOARD]
    for row in range(1, int(sheet.max_row or 0) + 1):
        role = sheet.cell(row=row, column=2).value
        if role in values:
            sheet.cell(row=row, column=4).value = values[role]
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _drop_role_row(payload: bytes, role_id: str) -> bytes:
    """抹掉某个可移动工位的决策行（模拟回传缺失工位）。"""
    workbook = load_workbook(io.BytesIO(payload))
    sheet = workbook[SHEET_DASHBOARD]
    for row in range(1, int(sheet.max_row or 0) + 1):
        if sheet.cell(row=row, column=2).value == role_id:
            sheet.cell(row=row, column=2).value = None
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _write_import_table(payload: bytes, rows: list[tuple[str, str, float]]) -> bytes:
    """把 ``6_回传导入表`` 的公式联动结果改写为字面缓存值（模拟 Excel 重算后保存）。"""
    workbook = load_workbook(io.BytesIO(payload))
    sheet = workbook[SHEET_IMPORT]
    header_row = next(
        row
        for row in range(1, int(sheet.max_row or 0) + 1)
        if sheet.cell(row=row, column=1).value == "工位ID"
    )
    for offset, (role_id, slot_id, rotation) in enumerate(rows, start=1):
        row = header_row + offset
        sheet.cell(row=row, column=1).value = role_id
        sheet.cell(row=row, column=3).value = slot_id
        sheet.cell(row=row, column=4).value = rotation
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _optimal_local_indices(case, scenario, solver_opt: dict[str, Any]) -> dict[str, int]:
    """暴力枚举全部合法指派，返回最优解对应的工位内选项序号。"""
    model = AssignmentModel(case, scenario, solver_opt)
    best_score: float | None = None
    best_assignment: dict[str, Any] | None = None
    for combo in itertools.product(*[model.options[role] for role in model.movable_order]):
        assignment = dict(zip(model.movable_order, combo))
        if model.hard_violations(assignment) > 0:
            continue
        score = float(model.proxy_objective(assignment)["score"])
        if best_score is None or score < best_score:
            best_score, best_assignment = score, assignment
    assert best_assignment is not None
    indices: dict[str, int] = {}
    for role_id, option in best_assignment.items():
        for idx, candidate in enumerate(model.options[role_id], start=1):
            if candidate.key == option.key:
                indices[role_id] = idx
                break
    return indices


# ---------------------------------------------------------------------------
# 任务 2：导出器
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("scenario_id", SCENARIO_IDS)
def test_export_has_six_sheets_and_hidden_solver_names(
    benchmark_case, solver_opt: dict[str, Any], scenario_id: str
) -> None:
    payload = _export(benchmark_case, scenario_id, solver_opt)
    workbook = load_workbook(io.BytesIO(payload))
    assert workbook.sheetnames == list(SHEET_NAMES)

    names = _defined_names(payload)
    # 全部定义名必须落在首页签且隐藏
    assert all(local == "0" and hidden == "1" for local, hidden, _ in names.values())
    assert names["solver_eng"][2] == "15"
    assert names["solver_ver"][2] == "17"
    assert names["solver_typ"][2] == "2"
    assert names["solver_lin"][2] == "2"
    assert names["solver_ntr"][2] == "2"
    assert names["solver_neg"][2] == "1"
    assert names["hexaly_sur_limit"][2] == "0"
    assert names["solver_opt"][2].startswith(f"'{SHEET_DASHBOARD}'!$C$")
    assert names["solver_adj"][2].startswith(f"'{SHEET_DASHBOARD}'!$D$")
    assert ":" in names["solver_adj"][2]

    time_limit = int(solver_opt["timeLimitSec"])
    assert names["solver_tim"][2] == str(time_limit)
    assert names["solver_mni"][2] == str(max(60, time_limit))

    constraint_count = int(names["solver_num"][2])
    assert constraint_count >= 12
    rels = [names[f"solver_rel{idx}"][2] for idx in range(1, constraint_count + 1)]
    assert len(rels) == constraint_count
    assert set(rels) <= {"1", "2", "3", "4"}
    # 显式下界（>=）、上界（<=）与整数约束（int）齐备
    assert {"1", "3", "4"} <= set(rels)
    for idx in range(1, constraint_count + 1):
        assert names[f"solver_lhs{idx}"][2].startswith(f"'{SHEET_DASHBOARD}'!")
        assert names[f"solver_rhs{idx}"][2].startswith(f"'{SHEET_DASHBOARD}'!")

    # 槽位重复数（COUNTIF）必须被「<= 1」约束覆盖
    slot_guard = [
        idx
        for idx in range(1, constraint_count + 1)
        if "$K$" in names[f"solver_lhs{idx}"][2] and names[f"solver_rel{idx}"][2] == "1"
    ]
    assert slot_guard, "缺少槽位互斥（COUNTIF <= 1）约束"
    assert _resolve_ref(payload, names[f"solver_rhs{slot_guard[0]}"][2]) == 1


@pytest.mark.parametrize("scenario_id", SCENARIO_IDS)
def test_export_formulas_are_standard_and_countif_present(
    benchmark_case, solver_opt: dict[str, Any], scenario_id: str
) -> None:
    payload = _export(benchmark_case, scenario_id, solver_opt)
    formulas = _formulas(payload)
    assert formulas, "工作簿应包含公式联动"
    for formula in formulas:
        assert "#REF!" not in formula
        assert "#NAME?" not in formula
        assert "XLOOKUP(" not in formula
        assert "LET(" not in formula
        assert "_xlfn" not in formula
    assert any(formula.startswith("=COUNTIF(") for formula in formulas)
    assert any("INDEX(" in formula and "MATCH(" in formula for formula in formulas)


def test_export_time_limit_override_reaches_defined_names(
    benchmark_case, solver_opt: dict[str, Any]
) -> None:
    payload = _export(
        benchmark_case, "s01_baseline", solver_opt, time_limit_sec=120, max_no_improve_sec=45
    )
    names = _defined_names(payload)
    assert names["solver_tim"][2] == "120"
    assert names["solver_mni"][2] == "45"


# ---------------------------------------------------------------------------
# 任务 3：回传解析与权威复核
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("scenario_id", SCENARIO_IDS)
def test_roundtrip_dry_run_matches_authoritative_values(
    benchmark_case, solver_opt: dict[str, Any], scenario_id: str, tmp_path: Path
) -> None:
    scenario = benchmark_case.scenario(scenario_id)
    optimal = _optimal_local_indices(benchmark_case, scenario, solver_opt)
    assert optimal == OPTIMAL_LOCAL_IDX

    payload = _set_decisions(_export(benchmark_case, scenario_id, solver_opt), optimal)
    workspaces = tmp_path / "workspaces"
    result = import_hexaly_workbook(
        benchmark_case,
        scenario,
        payload,
        filename="roundtrip.xlsx",
        solver_opt=solver_opt,
        dry_run=True,
        workspaces_dir=workspaces,
        computed_at=FIXED_COMPUTED_AT,
    )

    assert result["readPath"] == "decision_cells", "公式缓存为空时必须走决策格兜底路径"
    assert result["dryRun"] is True
    assert "newScenarioId" not in result
    assert result["warnings"] == []
    assert result["metrics"]["tvdActualPr"] == pytest.approx(GOLDEN_TVD_PR[scenario_id], abs=1e-6)
    assert result["crossingSummary"]["totalConflicts"] == GOLDEN_CONFLICTS[scenario_id]
    assert result["objective"]["score"] > 0
    # 零写盘
    assert not workspaces.exists()


def test_roundtrip_prefers_import_table_cached_values(
    benchmark_case, solver_opt: dict[str, Any]
) -> None:
    scenario = benchmark_case.scenario("s01_baseline")
    model = AssignmentModel(benchmark_case, scenario, solver_opt)
    rows = [
        (
            role_id,
            model.options[role_id][OPTIMAL_LOCAL_IDX[role_id] - 1].slot_id,
            float(model.options[role_id][OPTIMAL_LOCAL_IDX[role_id] - 1].rotation_deg),
        )
        for role_id in model.movable_order
    ]
    payload = _write_import_table(_export(benchmark_case, "s01_baseline", solver_opt), rows)
    result = import_hexaly_workbook(
        benchmark_case,
        scenario,
        payload,
        filename="cached.xlsx",
        solver_opt=solver_opt,
        dry_run=True,
        computed_at=FIXED_COMPUTED_AT,
    )
    assert result["readPath"] == "import_table"
    assert result["metrics"]["tvdActualPr"] == pytest.approx(GOLDEN_TVD_PR["s01_baseline"], abs=1e-6)


def test_tampered_source_hash_triggers_warning(
    benchmark_case, solver_opt: dict[str, Any]
) -> None:
    payload = _set_decisions(
        _export(benchmark_case, "s01_baseline", solver_opt), OPTIMAL_LOCAL_IDX
    )
    workbook = load_workbook(io.BytesIO(payload))
    sheet = workbook[SHEET_IMPORT]
    for row in range(1, int(sheet.max_row or 0) + 1):
        if sheet.cell(row=row, column=1).value == "anchorSha256":
            sheet.cell(row=row, column=2).value = "0" * 64
    buffer = io.BytesIO()
    workbook.save(buffer)

    result = import_hexaly_workbook(
        benchmark_case,
        benchmark_case.scenario("s01_baseline"),
        buffer.getvalue(),
        filename="tampered.xlsx",
        solver_opt=solver_opt,
        dry_run=True,
        computed_at=FIXED_COMPUTED_AT,
    )
    codes = [warning["code"] for warning in result["warnings"]]
    assert "SOURCE_HASH_MISMATCH" in codes
    mismatch = next(w for w in result["warnings"] if w["code"] == "SOURCE_HASH_MISMATCH")
    assert "anchorSha256" in mismatch["details"]
    # 告警不阻断权威复核
    assert result["metrics"]["tvdActualPr"] > 0


def test_commit_writes_only_tmp_workspace_and_marks_draft(
    benchmark_case, solver_opt: dict[str, Any], tmp_path: Path
) -> None:
    scenario = benchmark_case.scenario("s01_baseline")
    payload = _set_decisions(
        _export(benchmark_case, "s01_baseline", solver_opt), OPTIMAL_LOCAL_IDX
    )
    workspaces = tmp_path / "workspaces"
    result = import_hexaly_workbook(
        benchmark_case,
        scenario,
        payload,
        filename="commit.xlsx",
        solver_opt=solver_opt,
        dry_run=False,
        new_scenario_id="hexaly-draft-01",
        scenario_name="回传草稿",
        workspaces_dir=workspaces,
        computed_at=FIXED_COMPUTED_AT,
    )

    assert result["newScenarioId"] == "hexaly-draft-01"
    assert result["authorityStatus"] == "candidate_not_approved"
    assert result["temporalGroup"] == "projected_suggestion"
    assert result["dataOrigin"] == "simulation"
    assert result["importSource"] == "hexaly_excel"
    assert result["parentScenarioId"] == "s01_baseline"

    target = workspaces / benchmark_case.case_id / "scenarios" / "hexaly-draft-01"
    assert (target / "views" / "layout_2d.json").exists()
    meta = (target / "scenario.yaml").read_text(encoding="utf-8")
    assert "candidate_not_approved" in meta
    assert "projected_suggestion" in meta
    assert "simulation" in meta
    assert "hexaly_excel" in meta
    assert "s01_baseline" in meta
    # 只读基准未被触碰
    assert not (BENCHMARK_DIR / "scenarios" / "hexaly-draft-01").exists()
    assert sorted(path.name for path in (BENCHMARK_DIR / "scenarios").iterdir()) == [
        "s01_baseline",
        "s02_improved",
        "s03_fault_injection",
    ]

    with pytest.raises(CaseConflictError):
        import_hexaly_workbook(
            benchmark_case,
            scenario,
            payload,
            filename="commit.xlsx",
            solver_opt=solver_opt,
            dry_run=False,
            new_scenario_id="hexaly-draft-01",
            workspaces_dir=workspaces,
            computed_at=FIXED_COMPUTED_AT,
        )


def test_invalid_option_index_is_rejected(benchmark_case, solver_opt: dict[str, Any]) -> None:
    payload = _set_decisions(
        _export(benchmark_case, "s01_baseline", solver_opt),
        {**OPTIMAL_LOCAL_IDX, "role-asm-01": 99},
    )
    with pytest.raises(HexalyImportError) as excinfo:
        import_hexaly_workbook(
            benchmark_case,
            benchmark_case.scenario("s01_baseline"),
            payload,
            filename="invalid.xlsx",
            solver_opt=solver_opt,
            dry_run=True,
        )
    assert excinfo.value.code == "OPTION_INDEX_INVALID"
    assert excinfo.value.status_code == 422


def _set_decision_cell(payload: bytes, role_id: str, value: Any) -> tuple[bytes, int]:
    """把某个可移动工位的决策格改写为任意值（``None`` 表示清空），返回新字节与行号。"""
    workbook = load_workbook(io.BytesIO(payload))
    sheet = workbook[SHEET_DASHBOARD]
    row = next(
        row
        for row in range(1, int(sheet.max_row or 0) + 1)
        if sheet.cell(row=row, column=2).value == role_id
    )
    sheet.cell(row=row, column=4).value = value
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue(), row


def test_non_numeric_decision_cell_is_rejected(benchmark_case, solver_opt: dict[str, Any]) -> None:
    """P2-05：决策格填非数字文本 → 422 OPTION_INDEX_INVALID，提示点明 D 列单元格。"""
    payload = _set_decisions(_export(benchmark_case, "s01_baseline", solver_opt), OPTIMAL_LOCAL_IDX)
    payload, row = _set_decision_cell(payload, "role-asm-01", "abc")
    with pytest.raises(HexalyImportError) as excinfo:
        import_hexaly_workbook(
            benchmark_case,
            benchmark_case.scenario("s01_baseline"),
            payload,
            filename="text-cell.xlsx",
            solver_opt=solver_opt,
            dry_run=True,
        )
    assert excinfo.value.code == "OPTION_INDEX_INVALID"
    assert excinfo.value.status_code == 422
    assert f"D{row}" in excinfo.value.message
    assert "abc" in excinfo.value.message


def test_blank_decision_cell_still_reports_role_missing(benchmark_case, solver_opt: dict[str, Any]) -> None:
    """P2-05：空单元格不算非法值，仍按缺失工位报 ROLE_MISSING。"""
    payload = _set_decisions(_export(benchmark_case, "s01_baseline", solver_opt), OPTIMAL_LOCAL_IDX)
    payload, _row = _set_decision_cell(payload, "role-asm-01", None)
    with pytest.raises(HexalyImportError) as excinfo:
        import_hexaly_workbook(
            benchmark_case,
            benchmark_case.scenario("s01_baseline"),
            payload,
            filename="blank-cell.xlsx",
            solver_opt=solver_opt,
            dry_run=True,
        )
    assert excinfo.value.code == "ROLE_MISSING"


def test_missing_movable_role_is_rejected(benchmark_case, solver_opt: dict[str, Any]) -> None:
    payload = _drop_role_row(_export(benchmark_case, "s01_baseline", solver_opt), "role-wash-01")
    with pytest.raises(HexalyImportError) as excinfo:
        import_hexaly_workbook(
            benchmark_case,
            benchmark_case.scenario("s01_baseline"),
            payload,
            filename="missing.xlsx",
            solver_opt=solver_opt,
            dry_run=True,
        )
    assert excinfo.value.code == "ROLE_MISSING"


def test_duplicate_slot_is_rejected(benchmark_case, solver_opt: dict[str, Any]) -> None:
    payload = _set_decisions(
        _export(benchmark_case, "s01_baseline", solver_opt),
        {**OPTIMAL_LOCAL_IDX, **SHARED_SLOT_IDX},
    )
    with pytest.raises(HexalyImportError) as excinfo:
        import_hexaly_workbook(
            benchmark_case,
            benchmark_case.scenario("s01_baseline"),
            payload,
            filename="duplicate.xlsx",
            solver_opt=solver_opt,
            dry_run=True,
        )
    assert excinfo.value.code == "DUPLICATE_SLOT"


def test_extension_and_size_guards(benchmark_case, solver_opt: dict[str, Any]) -> None:
    scenario = benchmark_case.scenario("s01_baseline")
    with pytest.raises(HexalyImportError) as excinfo:
        import_hexaly_workbook(
            benchmark_case,
            scenario,
            b"not-a-workbook",
            filename="layout.xlsm",
            solver_opt=solver_opt,
        )
    assert excinfo.value.code == "INVALID_EXTENSION"
    assert excinfo.value.status_code == 400

    with pytest.raises(HexalyImportError) as excinfo:
        import_hexaly_workbook(
            benchmark_case,
            scenario,
            b"x" * (MAX_WORKBOOK_BYTES + 1),
            filename="huge.xlsx",
            solver_opt=solver_opt,
        )
    assert excinfo.value.code == "FILE_TOO_LARGE"
    assert excinfo.value.status_code == 413
