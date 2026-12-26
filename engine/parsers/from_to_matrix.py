"""From-To 矩阵的纯确定性两阶段更新。"""

from __future__ import annotations

import copy
import json
import math
from typing import Any

from engine.contracts import compute_input_hashes, sha256_bytes, validate_anchors


def _issue(code: str, message: str, severity: str = "error", path: str = "") -> dict[str, str]:
    return {"code": code, "severity": severity, "path": path, "message": message}


def _ref(kind: str, item: dict[str, Any]) -> dict[str, str]:
    return {"kind": kind, "id": str(item["id"]), "revision": str(item.get("revision", "rev-001"))}


def _next_id(flows: list[dict[str, Any]]) -> str:
    existing = {str(f.get("id")) for f in flows}
    i = 1
    while f"flow-ft-draft-{i:04d}" in existing:
        i += 1
    return f"flow-ft-draft-{i:04d}"


def apply_from_to_matrix(
    anchors: dict[str, Any],
    cells: list[dict[str, Any]],
    *,
    default_equipment_id: str,
    created_at: str,
    zero_policy: str = "set_zero",
    dry_run: bool = True,
    case: Any | None = None,
    scenario: Any | None = None,
    evaluator: Any | None = None,
) -> dict[str, Any]:
    """在内存中更新 anchors，返回预检或落盘所需的完整结果。"""
    if zero_policy not in {"set_zero", "delete_draft"}:
        return {
            "valid": False,
            "dryRun": dry_run,
            "summary": {},
            "changes": [],
            "issues": [_issue("CONTRACT_VIOLATION", "zeroPolicy 只能是 set_zero 或 delete_draft。")],
            "anchors": anchors,
        }
    work = copy.deepcopy(anchors)
    roles = {str(x.get("id")): x for x in work.get("manufacturingRoles", [])}
    equipment = {str(x.get("id")): x for x in work.get("handlingEquipmentProfiles", [])}
    issues: list[dict[str, str]] = []
    if default_equipment_id not in equipment:
        issues.append(
            _issue(
                "DANGLING_EQUIPMENT_REF",
                f"默认搬运设备不存在：{default_equipment_id}",
                path="defaultEquipmentId",
            )
        )
    flows = work.setdefault("materialFlowSpecs", [])
    existing = [f for f in flows if f.get("flowType") == "from_to_trip"]
    by_key: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    by_pair: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for f in existing:
        a, b = str(f.get("fromRoleRef", {}).get("id")), str(f.get("toRoleRef", {}).get("id"))
        e = str(f.get("equipmentProfileRef", {}).get("id", ""))
        by_key.setdefault((a, b, e), []).append(f)
        by_pair.setdefault((a, b), []).append(f)
    seen: set[tuple[str, str, str]] = set()
    effective_equipment_ids: list[str] = []
    for idx, cell in enumerate(cells):
        path = f"cells/{idx}"
        a, b = str(cell.get("fromRoleId", "")), str(cell.get("toRoleId", ""))
        pair_devices = {str(x.get("equipmentProfileRef", {}).get("id")) for x in by_pair.get((a, b), [])}
        if cell.get("equipmentProfileId") is not None:
            e = str(cell["equipmentProfileId"])
        else:
            e = default_equipment_id
        effective_equipment_ids.append(e)
        try:
            value = float(cell.get("tripCountPerPeriod"))
        except (TypeError, ValueError):
            value = -1.0
        if a not in roles:
            issues.append(_issue("DANGLING_ROLE_REF", f"起点工位不存在：{a}", path=f"{path}/fromRoleId"))
        if b not in roles:
            issues.append(_issue("DANGLING_ROLE_REF", f"终点工位不存在：{b}", path=f"{path}/toRoleId"))
        if a == b:
            issues.append(_issue("SELF_LOOP_NOT_ALLOWED", "From-To 单元格不允许自环。", path=path))
        if not math.isfinite(value) or value < 0:
            issues.append(
                _issue("NEGATIVE_TRIP_COUNT", "趟次必须是有限的非负数。", path=f"{path}/tripCountPerPeriod")
            )
        if e not in equipment:
            issues.append(
                _issue("DANGLING_EQUIPMENT_REF", f"搬运设备不存在：{e}", path=f"{path}/equipmentProfileId")
            )
        key = (a, b, e)
        if key in seen:
            issues.append(
                _issue("DUPLICATE_MATRIX_CELL", f"同一 From-To-设备单元格重复：{a}→{b} / {e}", path=path)
            )
        seen.add(key)
        if len(by_key.get(key, [])) > 1 or (cell.get("equipmentProfileId") is None and len(pair_devices) > 1):
            issues.append(
                _issue(
                    "AMBIGUOUS_EXISTING_FLOW",
                    f"{a}→{b} 存在多条匹配记录，请明确搬运设备或核对重复记录。",
                    path=path,
                )
            )
    summary = {"created": 0, "updated": 0, "zeroed": 0, "deleted": 0, "unchanged": 0}
    changes: list[dict[str, Any]] = []
    if issues:
        return {
            "valid": False,
            "dryRun": dry_run,
            "summary": summary,
            "changes": changes,
            "issues": issues,
            "anchors": anchors,
        }
    for idx, cell in enumerate(cells):
        a, b = str(cell["fromRoleId"]), str(cell["toRoleId"])
        e = effective_equipment_ids[idx]
        value = float(cell["tripCountPerPeriod"])
        matches = by_key.get((a, b, e), [])
        current = matches[0] if matches else None
        if current is None and value == 0:
            summary["unchanged"] += 1
            changes.append({"index": idx, "action": "unchanged", "fromRoleId": a, "toRoleId": b})
            continue
        if current is None:
            flow_id = _next_id(flows)
            now = created_at
            flow = {
                "kind": "MaterialFlowSpec",
                "id": flow_id,
                "revision": "rev-001",
                "dataOrigin": "simulation",
                "authorityStatus": "candidate_not_approved",
                "temporalGroup": "projected_suggestion",
                "sourceSystem": "LAYOUT-WORKBENCH",
                "sourceRecordId": f"DRAFT-{flow_id.upper()}",
                "occurredAt": now,
                "receivedAt": now,
                "recordedAt": now,
                "standardMapping": {
                    "sourceStandard": "Layout Planning Extension",
                    "standardEntity": "MaterialFlowSpec",
                    "mappingType": "enterprise_extension",
                },
                "flowCode": flow_id.replace("flow-", ""),
                "displayName": f"{roles[a].get('displayName', a)} → {roles[b].get('displayName', b)}（From-To）",
                "flowType": "from_to_trip",
                "fromRoleRef": _ref("ManufacturingRole", roles[a]),
                "toRoleRef": _ref("ManufacturingRole", roles[b]),
                "equipmentProfileRef": _ref("HandlingEquipmentProfile", equipment[e]),
                "tripCountPerPeriod": value,
            }
            flows.append(flow)
            by_key.setdefault((a, b, e), []).append(flow)
            summary["created"] += 1
            changes.append(
                {"index": idx, "action": "created", "flowId": flow_id, "tripCountPerPeriod": value}
            )
            continue
        old = float(current.get("tripCountPerPeriod", 0))
        if value == 0 and zero_policy == "delete_draft":
            referenced = any(
                str(x.get("target", {}).get("id")) == str(current.get("id"))
                or str(x.get("source", {}).get("id")) == str(current.get("id"))
                for x in work.get("canonicalRelations", [])
            )
            layouts = case.scenarios.values() if case is not None else ([scenario] if scenario else [])
            for item in layouts:
                referenced = referenced or any(
                    str(x.get("targetRef", {}).get("id")) == str(current.get("id"))
                    for x in (item.layout.get("flowOverrides", []) or [])
                )
            if current.get("authorityStatus") == "candidate_not_approved" and not referenced:
                flows.remove(current)
                summary["deleted"] += 1
                changes.append({"index": idx, "action": "deleted", "flowId": current.get("id")})
                continue
            if old == 0:
                summary["unchanged"] += 1
                changes.append(
                    {
                        "index": idx,
                        "action": "unchanged",
                        "flowId": current.get("id"),
                        "warning": "DELETE_DOWNGRADED_TO_ZERO",
                    }
                )
                issues.append(
                    _issue(
                        "DELETE_DOWNGRADED_TO_ZERO",
                        "该流线已批准或仍被引用，不能删除，保持为零。",
                        severity="warning",
                        path=f"cells/{idx}",
                    )
                )
                continue
            current["tripCountPerPeriod"] = 0.0
            summary["zeroed"] += 1
            changes.append(
                {
                    "index": idx,
                    "action": "zeroed",
                    "flowId": current.get("id"),
                    "warning": "DELETE_DOWNGRADED_TO_ZERO",
                }
            )
            issues.append(
                _issue(
                    "DELETE_DOWNGRADED_TO_ZERO",
                    "该流线已批准或仍被引用，不能删除，已安全降级为置零。",
                    severity="warning",
                    path=f"cells/{idx}",
                )
            )
            continue
        if value == old:
            summary["unchanged"] += 1
            changes.append({"index": idx, "action": "unchanged", "flowId": current.get("id")})
            continue
        current["tripCountPerPeriod"] = value
        if value == 0:
            summary["zeroed"] += 1
            action = "zeroed"
        else:
            summary["updated"] += 1
            action = "updated"
        changes.append(
            {"index": idx, "action": action, "flowId": current.get("id"), "from": old, "to": value}
        )
    contract = validate_anchors(work)
    if contract:
        issues.extend(
            {"code": x.code, "severity": "error", "path": x.path, "message": x.message} for x in contract
        )
    valid = not any(x.get("severity") == "error" for x in issues)
    if not valid:
        return {
            "valid": False,
            "dryRun": dry_run,
            "summary": summary,
            "changes": changes,
            "issues": issues,
            "anchors": anchors,
        }
    evaluation = None
    if case is not None and scenario is not None and evaluator is not None:
        from dataclasses import replace

        mem_case = replace(case, anchors=work)
        preview_hashes = compute_input_hashes(case.case_dir, scenario.scenario_dir)
        preview_hashes["anchorSha256"] = sha256_bytes(
            json.dumps(work, ensure_ascii=False, indent=2).encode("utf-8")
        )
        evaluation = evaluator(mem_case, scenario, input_hashes_override=preview_hashes)
    return {
        "valid": True,
        "dryRun": dry_run,
        "summary": summary,
        "changes": changes,
        "issues": issues,
        "anchors": work,
        "evaluation": evaluation,
    }


update_from_to_matrix = apply_from_to_matrix
