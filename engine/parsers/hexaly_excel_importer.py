"""Hexaly / Analytic Solver Excel 排布回传解析与阶段 1 权威复核（阶段 4B-1）。

严格按 ``docs/stage4b-advanced-solvers-and-excel-export-design.md``（v0.1）§4 实施：

- **限制**：仅接受 ``.xlsx`` 且 ``≤ 10 MB``；
- **双路径读值**：优先读 ``6_回传导入表`` 的缓存值（``data_only=True``）；公式缓存为空
  （例如脚本只改了决策格未触发 Excel 重算）时，回退读 ``1_高管看板与决策`` 的整数决策格
  ``opt_idx[i]`` 并结合 ``3_可行选项清单`` 还原 ``(roleId, slotId, rotationDeg)``；
- **来源核对**：比对 ``sourceCaseId`` / ``sourceScenarioId`` / ``anchorSha256`` /
  ``layout2dViewSha256``，不一致只产出 ``SOURCE_HASH_MISMATCH`` 告警，不阻断；
- **合法性校验**：可移动工位无缺失、无重复，槽位与朝向必须是平台候选集中的合法选项，
  且不同工位不得占用同一槽位；
- **强制权威复核**：内存构造 ``layout_2d`` → ``validate_view(..., "layout_2d")`` →
  ``evaluate_scenario()`` + ``compute_crossings()``，**绝不采用 Excel 自算指标**；
- **两阶段落盘**：``dry_run=True`` 零写盘只返回复核结果；``dry_run=False`` 仅写入
  ``output/workspaces/<case_id>/scenarios/<newScenarioId>/``，强制
  ``candidate_not_approved`` + ``projected_suggestion`` + ``simulation``，
  记录 ``parentScenarioId`` 与 ``importSource: hexaly_excel``，绝不覆写只读基准。
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from openpyxl import load_workbook

from engine.contracts import sha256_bytes, validate_view
from engine.exporters.hexaly_excel_exporter import (
    META_KEYS,
    SHEET_DASHBOARD,
    SHEET_IMPORT,
    SHEET_OPTIONS,
)
from engine.parsers.case_builder import CaseConflictError
from engine.parsers.case_loader import CasePackage, ScenarioPackage, load_case
from engine.solvers import metric_policy as mp
from engine.solvers import metrics as mx
from engine.solvers.evaluator import evaluate_scenario, resolve_effective_config
from engine.solvers.optimizer import (
    AssignmentModel,
    OptimizationCandidate,
    PlacementOption,
    _delta_vs_baseline,
    authoritative_objective,
    layout_hash_bytes,
)

#: 回传文件大小上限（10 MB）
MAX_WORKBOOK_BYTES = 10 * 1024 * 1024
#: 允许的扩展名
ALLOWED_SUFFIX = ".xlsx"

#: 草稿强制标记（与 ``web.api.routers.scenarios`` 保持一致）
DRAFT_AUTHORITY = "candidate_not_approved"
DRAFT_TEMPORAL = "projected_suggestion"
DRAFT_DATA_ORIGIN = "simulation"
IMPORT_SOURCE = "hexaly_excel"

#: 落盘情景 ID 规则（与 ``web/api/deps.py`` 的 ``ID_PATTERN`` 保持一致，不含点号）
_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


class HexalyImportError(Exception):
    """回传解析与复核期的结构化错误（``status_code`` 供接口层映射 HTTP 状态码）。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int = 422,
        details: list[Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = int(status_code)
        self.details = details or []


@dataclass(frozen=True)
class _OptionEntry:
    """``3_可行选项清单`` 中的单行（仅保留还原排布所需字段）。"""

    role_id: str
    local_opt_idx: int
    slot_id: str
    rotation_deg: float


@dataclass
class _ParsedWorkbook:
    source_meta: dict[str, str] = field(default_factory=dict)
    selections: list[tuple[str, str, float]] = field(default_factory=list)
    read_path: str = "decision_cells"


# ---------------------------------------------------------------------------
# 读值工具
# ---------------------------------------------------------------------------


def _load_workbook(payload: bytes, *, data_only: bool):
    try:
        return load_workbook(io.BytesIO(payload), data_only=data_only)
    except HexalyImportError:  # pragma: no cover - 防御性
        raise
    except Exception as exc:  # noqa: BLE001 - openpyxl 异常类型较多，统一转结构化错误
        raise HexalyImportError(
            "INVALID_WORKBOOK", f"无法解析上传的 .xlsx 文件：{exc}", status_code=422
        ) from exc


def _find_header_row(ws, required: tuple[str, ...]) -> tuple[int, dict[str, int]]:
    """按表头文本定位表头行，返回 ``(行号, {表头: 列号})``。"""
    max_row = min(int(ws.max_row or 0), 60)
    max_col = min(int(ws.max_column or 0), 40)
    for row in range(1, max_row + 1):
        found: dict[str, int] = {}
        for col in range(1, max_col + 1):
            value = ws.cell(row=row, column=col).value
            if isinstance(value, str) and value.strip():
                found.setdefault(value.strip(), col)
        if all(name in found for name in required):
            return row, found
    raise HexalyImportError(
        "WORKBOOK_STRUCTURE",
        f"页签「{ws.title}」缺少必需表头：{'、'.join(required)}。",
    )


def _read_option_table(ws) -> list[_OptionEntry]:
    header_row, cols = _find_header_row(ws, ("工位ID", "工位内选项序号", "槽位ID", "朝向(°)"))
    entries: list[_OptionEntry] = []
    for row in range(header_row + 1, int(ws.max_row or 0) + 1):
        role = ws.cell(row=row, column=cols["工位ID"]).value
        idx = ws.cell(row=row, column=cols["工位内选项序号"]).value
        slot = ws.cell(row=row, column=cols["槽位ID"]).value
        rot = ws.cell(row=row, column=cols["朝向(°)"]).value
        if role is None or idx is None or slot is None or rot is None:
            continue
        entries.append(_OptionEntry(str(role), int(idx), str(slot), float(rot)))
    if not entries:
        raise HexalyImportError("WORKBOOK_STRUCTURE", "「3_可行选项清单」中没有任何选项行。")
    return entries


def _read_import_table(ws) -> list[tuple[str, str, float]] | None:
    """读 ``6_回传导入表`` 缓存值；任一行缓存缺失即返回 ``None`` 触发回退路径。"""
    try:
        header_row, cols = _find_header_row(ws, ("工位ID", "槽位ID", "朝向(°)"))
    except HexalyImportError:
        return None
    rows: list[tuple[str, str, float]] = []
    for row in range(header_row + 1, int(ws.max_row or 0) + 1):
        role = ws.cell(row=row, column=cols["工位ID"]).value
        slot = ws.cell(row=row, column=cols["槽位ID"]).value
        rot = ws.cell(row=row, column=cols["朝向(°)"]).value
        if role is None and slot is None and rot is None:
            continue
        if role is None or slot is None or rot is None:
            return None
        try:
            rows.append((str(role), str(slot), float(rot)))
        except (TypeError, ValueError):
            return None
    return rows or None


def _read_decision_cells(ws, movable_ids: list[str]) -> dict[str, int]:
    """扫描 ``1_高管看板与决策``：B 列命中可移动工位 ID 且 D 列为整数的行即决策行。

    空单元格（``None`` / 纯空白字符串）跳过，保持下游按缺失工位报 ``ROLE_MISSING``；
    任何非法非数字值（布尔、文本、非整数浮点）立即报 ``OPTION_INDEX_INVALID`` 并点明单元格。
    """
    decisions: dict[str, int] = {}
    for row in range(1, int(ws.max_row or 0) + 1):
        role = ws.cell(row=row, column=2).value
        if not isinstance(role, str) or role not in movable_ids:
            continue
        raw = ws.cell(row=row, column=4).value
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            continue
        if isinstance(raw, bool) or not isinstance(raw, (int, float)) or float(raw) != int(raw):
            raise HexalyImportError(
                "OPTION_INDEX_INVALID",
                f"工位 {role} 的决策格（D{row}）必须为整数，收到：{raw!r}",
            )
        decisions[role] = int(raw)
    return decisions


def _read_source_meta(ws) -> dict[str, str]:
    meta: dict[str, str] = {}
    for row in range(1, int(ws.max_row or 0) + 1):
        key = ws.cell(row=row, column=1).value
        if isinstance(key, str) and key.strip() in META_KEYS:
            value = ws.cell(row=row, column=2).value
            meta[key.strip()] = "" if value is None else str(value)
    return meta


def _parse_workbook(payload: bytes, *, movable_ids: list[str]) -> _ParsedWorkbook:
    workbook = _load_workbook(payload, data_only=True)
    for name in (SHEET_IMPORT, SHEET_DASHBOARD, SHEET_OPTIONS):
        if name not in workbook.sheetnames:
            raise HexalyImportError(
                "WORKBOOK_STRUCTURE", f"回传工作簿缺少页签「{name}」，请上传平台导出的原始工作簿。"
            )

    entries = _read_option_table(workbook[SHEET_OPTIONS])
    parsed = _ParsedWorkbook(source_meta=_read_source_meta(workbook[SHEET_IMPORT]))

    table_rows = _read_import_table(workbook[SHEET_IMPORT])
    if table_rows:
        parsed.selections = table_rows
        parsed.read_path = "import_table"
        return parsed

    decisions = _read_decision_cells(workbook[SHEET_DASHBOARD], movable_ids)
    if not decisions:
        raise HexalyImportError(
            "WORKBOOK_STRUCTURE",
            "回传工作簿既没有可用的「6_回传导入表」缓存值，也没有可识别的整数决策格。",
        )
    selections: list[tuple[str, str, float]] = []
    for role_id in movable_ids:
        if role_id not in decisions:
            continue
        idx = decisions[role_id]
        entry = next((e for e in entries if e.role_id == role_id and e.local_opt_idx == idx), None)
        if entry is None:
            raise HexalyImportError(
                "OPTION_INDEX_INVALID",
                f"工位 {role_id} 的决策格序号 {idx} 不在「3_可行选项清单」中。",
            )
        selections.append((role_id, entry.slot_id, entry.rotation_deg))
    parsed.selections = selections
    parsed.read_path = "decision_cells"
    return parsed


# ---------------------------------------------------------------------------
# 校验与权威复核
# ---------------------------------------------------------------------------


def _resolve_assignment(
    model: AssignmentModel,
    selections: list[tuple[str, str, float]],
) -> dict[str, PlacementOption]:
    movable = list(model.movable_order)
    seen_roles: dict[str, int] = {}
    for role_id, _slot, _rot in selections:
        seen_roles[role_id] = seen_roles.get(role_id, 0) + 1
    duplicated = sorted(role for role, count in seen_roles.items() if count > 1)
    if duplicated:
        raise HexalyImportError(
            "DUPLICATE_ROLE", f"回传排布中工位重复出现：{'、'.join(duplicated)}。"
        )
    unknown = sorted(set(seen_roles) - set(movable))
    if unknown:
        raise HexalyImportError(
            "ROLE_NOT_MOVABLE", f"回传排布包含非可移动工位：{'、'.join(unknown)}。"
        )
    missing = [role for role in movable if role not in seen_roles]
    if missing:
        raise HexalyImportError(
            "ROLE_MISSING", f"回传排布缺少可移动工位：{'、'.join(missing)}。"
        )

    assignment: dict[str, PlacementOption] = {}
    used_slots: dict[str, str] = {}
    for role_id, slot_id, rotation_deg in selections:
        option = next(
            (
                opt
                for opt in model.options[role_id]
                if opt.slot_id == slot_id and abs(float(opt.rotation_deg) - float(rotation_deg)) <= 1e-9
            ),
            None,
        )
        if option is None:
            raise HexalyImportError(
                "OPTION_NOT_ALLOWED",
                f"工位 {role_id} 的槽位 {slot_id} @ {rotation_deg}° 不在平台候选集中。",
            )
        if slot_id in used_slots:
            raise HexalyImportError(
                "DUPLICATE_SLOT",
                f"槽位 {slot_id} 被工位 {used_slots[slot_id]} 与 {role_id} 同时占用。",
            )
        used_slots[slot_id] = role_id
        assignment[role_id] = option
    return assignment


def _write_json_atomic(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _unique_scenario_id(workspace_case_dir: Path, base: str) -> str:
    candidate = base
    index = 2
    while (workspace_case_dir / "scenarios" / candidate).exists():
        candidate = f"{base}-{index}"
        index += 1
    return candidate


# ---------------------------------------------------------------------------
# 对外入口
# ---------------------------------------------------------------------------


def import_hexaly_workbook(
    case: CasePackage,
    scenario: ScenarioPackage,
    payload: bytes,
    *,
    filename: str = "upload.xlsx",
    solver_opt: dict[str, Any] | None = None,
    dry_run: bool = True,
    new_scenario_id: str | None = None,
    scenario_name: str | None = None,
    workspaces_dir: Path | None = None,
    subjective_mode: str | None = None,
    computed_at: str | None = None,
    flow_scope: str | None = None,
) -> dict[str, Any]:
    """解析回传 ``.xlsx`` 并强制执行阶段 1 权威复核。

    参数
    ----
    case / scenario
        导出时的源案例与源情景包。
    payload / filename
        上传文件的字节流与原始文件名（用于扩展名与大小门禁）。
    solver_opt
        平台侧 ``views/solver_opt.json``；缺失时抛 ``SOLVER_OPT_MISSING``。
    dry_run
        ``True`` 只做权威复核、零写盘；``False`` 落盘为未批准草稿情景。
    new_scenario_id / scenario_name
        落盘情景 ID 与名称；``new_scenario_id`` 省略时自动生成不重名的 ID。
    workspaces_dir
        ``dry_run=False`` 时的落盘根目录（默认 ``output/workspaces``）。
    """
    suffix = Path(str(filename or "")).suffix.lower()
    if suffix != ALLOWED_SUFFIX:
        raise HexalyImportError(
            "INVALID_EXTENSION",
            f"仅支持上传 .xlsx 文件，收到：{filename}",
            status_code=400,
        )
    if len(payload) > MAX_WORKBOOK_BYTES:
        raise HexalyImportError(
            "FILE_TOO_LARGE",
            f"回传文件超过 10 MB 上限（{len(payload)} 字节）。",
            status_code=413,
        )
    if solver_opt is None:
        solver_opt = scenario.view("solver_opt")
    if solver_opt is None:
        raise HexalyImportError(
            "SOLVER_OPT_MISSING",
            "该情景未配置 views/solver_opt.json，无法校验回传排布的合法候选。",
        )

    model = AssignmentModel(
        case, scenario, solver_opt, subjective_mode=subjective_mode, flow_scope=flow_scope
    )
    parsed = _parse_workbook(payload, movable_ids=list(model.movable_order))

    warnings: list[dict[str, Any]] = []
    current_hashes = case.input_hashes(scenario.scenario_id)
    effective_config = resolve_effective_config(
        case, scenario, subjective_mode=subjective_mode, flow_scope=flow_scope
    )
    effective_config_sha256 = str(effective_config.get("effectiveConfigSha256") or "")
    current_hashes["effectiveConfigSha256"] = effective_config_sha256
    current_hashes["demandOverrideSha256"] = current_hashes.get("demandOverrideSha256")
    mismatches: list[str] = []
    if parsed.source_meta.get("sourceCaseId") not in (None, case.case_id):
        mismatches.append("sourceCaseId")
    if parsed.source_meta.get("sourceScenarioId") not in (None, scenario.scenario_id):
        mismatches.append("sourceScenarioId")
    if parsed.source_meta.get("anchorSha256") not in (None, current_hashes.get("anchorSha256")):
        mismatches.append("anchorSha256")
    if parsed.source_meta.get("layout2dViewSha256") not in (
        None,
        current_hashes.get("layout2dViewSha256"),
    ):
        mismatches.append("layout2dViewSha256")
    exported_config_sha = parsed.source_meta.get("effectiveConfigSha256")
    if exported_config_sha not in (None, effective_config_sha256):
        mismatches.append("effectiveConfigSha256")
    if mismatches:
        warnings.append(
            {
                "code": "SOURCE_HASH_MISMATCH",
                "message": "回传工作簿的来源标识或输入指纹与当前情景不一致，请人工复核后再采纳。",
                "details": mismatches,
            }
        )
    if not exported_config_sha:
        warnings.append(
            {
                "code": "SOURCE_CONFIG_UNVERIFIED",
                "message": "历史配置未核验：回传工作簿未携带生效配置指纹，权威复核结果仅供查看，不得作为当前有效签认。",
                "details": ["effectiveConfigSha256"],
            }
        )

    assignment = _resolve_assignment(model, parsed.selections)
    layout = model.candidate_layout(assignment)

    issues = validate_view(layout, "layout_2d", case.anchors, root_path="views/layout_2d.json")
    if issues:
        raise HexalyImportError(
            "CONTRACT_VIOLATION",
            "回传排布生成的 layout_2d 未通过契约校验，未写入磁盘。",
            status_code=422,
            details=[issue.to_dict() if hasattr(issue, "to_dict") else str(issue) for issue in issues],
        )

    hashes = dict(current_hashes)
    hashes["layout2dViewSha256"] = sha256_bytes(layout_hash_bytes(layout))
    candidate_scenario = ScenarioPackage(
        scenario_id=scenario.scenario_id,
        scenario_dir=scenario.scenario_dir,
        meta=scenario.meta,
        views={**scenario.views, "layout_2d": layout},
        view_paths=dict(scenario.view_paths),
    )
    evaluation = evaluate_scenario(
        case,
        candidate_scenario,
        subjective_mode=subjective_mode,
        computed_at=computed_at,
        input_hashes_override=hashes,
        flow_scope=flow_scope,
    )
    crossing = mx.compute_crossings(
        evaluation.flows,
        model.graph.edges,
        active_flow_types=model.sources.active_physical_flow_types,
        legacy_include_subjective=model.sources.is_legacy_replay,
    )
    baseline = evaluate_scenario(
        case, scenario, subjective_mode=subjective_mode, computed_at=computed_at, flow_scope=flow_scope
    )
    baseline_crossing = mx.compute_crossings(
        baseline.flows,
        model.graph.edges,
        active_flow_types=model.sources.active_physical_flow_types,
        legacy_include_subjective=model.sources.is_legacy_replay,
    )
    relocation = sum(
        model.movable_penalties[role_id] for role_id, option in assignment.items() if option.is_relocated
    )
    objective = authoritative_objective(
        evaluation,
        crossing,
        relocation_penalty=relocation,
        policy=model.objective_policy,
        sources=model.sources,
    )
    delta = _delta_vs_baseline(
        baseline,
        int(baseline_crossing["summary"]["totalConflicts"]),
        evaluation,
        int(crossing["summary"]["totalConflicts"]),
    )

    candidate = OptimizationCandidate(
        rank=1,
        assignment=assignment,
        layout=layout,
        evaluation=evaluation,
        crossing=crossing,
        objective=objective,
        delta_vs_baseline=delta,
        proxy_score=None,
    )
    review = candidate.to_dict()

    result: dict[str, Any] = {
        "caseId": case.case_id,
        "scenarioId": scenario.scenario_id,
        "dryRun": bool(dry_run),
        "readPath": parsed.read_path,
        "sourceMeta": parsed.source_meta,
        "warnings": warnings,
        "placements": [
            {
                "roleId": role_id,
                "slotId": assignment[role_id].slot_id,
                "rotationDeg": float(assignment[role_id].rotation_deg),
                "posX": float(assignment[role_id].pos_x),
                "posY": float(assignment[role_id].pos_y),
                "isRelocated": bool(assignment[role_id].is_relocated),
            }
            for role_id in model.movable_order
        ],
        "inputHashes": hashes,
        "policyVersion": mp.POLICY_VERSION,
        "logisticsScope": {
            "resolvedScope": model.sources.resolved_scope,
            "activePhysicalFlowTypes": list(model.sources.active_physical_flow_types),
            "isLegacyReplay": model.sources.is_legacy_replay,
        },
        "objectivePolicy": model.objective_policy.to_dict(),
        "review": review,
        "metrics": review["metrics"],
        "objective": objective,
        "deltaVsBaseline": delta,
        "crossingSummary": crossing["summary"],
        "crossingConflicts": crossing["crossingConflicts"],
        "kpiCounts": review["kpiCounts"],
    }

    if dry_run:
        return result

    if workspaces_dir is None:
        raise HexalyImportError(
            "WORKSPACE_REQUIRED", "落盘模式必须提供 workspaces_dir。", status_code=500
        )
    if new_scenario_id is not None and not _ID_RE.match(str(new_scenario_id)):
        raise HexalyImportError(
            "INVALID_SCENARIO_ID",
            f"newScenarioId 仅允许字母、数字、下划线与连字符（1–64 位）：{new_scenario_id}",
        )

    workspace_case_dir = Path(workspaces_dir) / case.case_id
    if new_scenario_id is None:
        target_id = _unique_scenario_id(workspace_case_dir, f"{scenario.scenario_id}-hexaly")
    else:
        target_id = str(new_scenario_id)
    target_dir = workspace_case_dir / "scenarios" / target_id
    if target_dir.exists():
        raise CaseConflictError(f"工作区已存在同名情景：{target_id}")

    if not (workspace_case_dir / "case.yaml").exists():
        workspace_case_dir.mkdir(parents=True, exist_ok=True)
        for name in ("case.yaml", "anchors.json", "assumptions.json"):
            source_file = case.case_dir / name
            if source_file.exists():
                shutil.copyfile(source_file, workspace_case_dir / name)

    views_dir = target_dir / "views"
    views_dir.mkdir(parents=True, exist_ok=True)
    for view_path in sorted((scenario.scenario_dir / "views").glob("*.json")):
        if view_path.stem == "layout_2d":
            continue
        shutil.copyfile(view_path, views_dir / view_path.name)
    _write_json_atomic(views_dir / "layout_2d.json", layout)

    name = scenario_name or f"{scenario.scenario_id}（Hexaly Excel 回传）"
    meta = {
        "scenarioId": target_id,
        "scenarioName": name,
        "scenarioType": "candidate",
        "authorityStatus": DRAFT_AUTHORITY,
        "temporalGroup": DRAFT_TEMPORAL,
        "dataOrigin": DRAFT_DATA_ORIGIN,
        "parentScenarioId": scenario.scenario_id,
        "importSource": IMPORT_SOURCE,
        "description": "由 Analytic Solver / Hexaly Excel 回传工作簿生成的未批准候选草稿，"
        "全部指标已按阶段 1 权威引擎重新复核。",
    }
    (target_dir / "scenario.yaml").write_text(
        yaml.safe_dump(meta, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )

    reloaded = load_case(workspace_case_dir)
    reloaded_result = evaluate_scenario(
        reloaded,
        reloaded.scenario(target_id),
        subjective_mode=subjective_mode,
        computed_at=computed_at,
    )

    result.update(
        {
            "newScenarioId": target_id,
            "scenarioName": name,
            "authorityStatus": DRAFT_AUTHORITY,
            "temporalGroup": DRAFT_TEMPORAL,
            "dataOrigin": DRAFT_DATA_ORIGIN,
            "importSource": IMPORT_SOURCE,
            "parentScenarioId": scenario.scenario_id,
            "workspacePath": str(target_dir),
            "persistedEvaluation": {
                "receipt": reloaded_result.receipt,
                "inputHashes": reloaded_result.input_hashes,
            },
        }
    )
    return result


__all__ = [
    "ALLOWED_SUFFIX",
    "DRAFT_AUTHORITY",
    "DRAFT_DATA_ORIGIN",
    "DRAFT_TEMPORAL",
    "HexalyImportError",
    "IMPORT_SOURCE",
    "MAX_WORKBOOK_BYTES",
    "import_hexaly_workbook",
]
