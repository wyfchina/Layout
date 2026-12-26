from __future__ import annotations

import copy

from engine.contracts import compute_input_hashes
from engine.parsers.case_loader import load_case
from engine.parsers.from_to_matrix import apply_from_to_matrix
from engine.solvers.evaluator import evaluate_scenario


def test_matrix_dry_run_does_not_mutate_and_preserves_other_flow_types() -> None:
    case = load_case("cases/benchmarks/bm_mfg_wh_01")
    scenario = case.scenario("s02_improved")
    before = [
        (x["id"], x.get("flowType"), x.get("tripCountPerPeriod")) for x in case.anchors["materialFlowSpecs"]
    ]
    result = apply_from_to_matrix(
        case.anchors,
        [{"fromRoleId": "role-asm-01", "toRoleId": "role-qa-01", "tripCountPerPeriod": 4}],
        default_equipment_id="eqp-forklift-2t",
        created_at="2026-12-26T00:00:00+08:00",
        dry_run=True,
        case=case,
        scenario=scenario,
        evaluator=evaluate_scenario,
    )
    assert result["valid"] is True and result["dryRun"] is True
    assert (
        result["evaluation"].receipt["inputHashes"]["anchorSha256"]
        != compute_input_hashes(case.case_dir, scenario.scenario_dir)["anchorSha256"]
    )
    assert [
        (x["id"], x.get("flowType"), x.get("tripCountPerPeriod")) for x in case.anchors["materialFlowSpecs"]
    ] == before
    assert any(x["flowType"] == "subjective_opinion" for x in case.anchors["materialFlowSpecs"])


def test_matrix_validation_errors_are_aggregated() -> None:
    case = load_case("cases/benchmarks/bm_mfg_wh_01")
    result = apply_from_to_matrix(
        case.anchors,
        [
            {"fromRoleId": "missing", "toRoleId": "role-qa-01", "tripCountPerPeriod": -1},
            {"fromRoleId": "role-asm-01", "toRoleId": "role-asm-01", "tripCountPerPeriod": 2},
        ],
        default_equipment_id="eqp-forklift-2t",
        created_at="2026-12-26T00:00:00+08:00",
    )
    codes = {x["code"] for x in result["issues"]}
    assert {"DANGLING_ROLE_REF", "NEGATIVE_TRIP_COUNT", "SELF_LOOP_NOT_ALLOWED"} <= codes


def test_matrix_rejects_duplicate_and_dangling_equipment_and_ambiguous_pairs() -> None:
    case = load_case("cases/benchmarks/bm_mfg_wh_01")
    duplicate = apply_from_to_matrix(
        case.anchors,
        [
            {"fromRoleId": "role-asm-01", "toRoleId": "role-qa-01", "tripCountPerPeriod": 1},
            {"fromRoleId": "role-asm-01", "toRoleId": "role-qa-01", "tripCountPerPeriod": 2},
        ],
        default_equipment_id="eqp-forklift-2t",
        created_at="2026-12-26T00:00:00+08:00",
    )
    assert "DUPLICATE_MATRIX_CELL" in {issue["code"] for issue in duplicate["issues"]}

    dangling = apply_from_to_matrix(
        case.anchors,
        [
            {
                "fromRoleId": "role-asm-01",
                "toRoleId": "role-qa-01",
                "tripCountPerPeriod": 1,
                "equipmentProfileId": "missing-equipment",
            }
        ],
        default_equipment_id="eqp-forklift-2t",
        created_at="2026-12-26T00:00:00+08:00",
    )
    assert "DANGLING_EQUIPMENT_REF" in {issue["code"] for issue in dangling["issues"]}

    ambiguous_anchors = copy.deepcopy(case.anchors)
    original = next(
        flow
        for flow in ambiguous_anchors["materialFlowSpecs"]
        if flow.get("flowType") == "from_to_trip"
    )
    original_equipment_id = original["equipmentProfileRef"]["id"]
    alternate_equipment_id = next(
        profile["id"]
        for profile in ambiguous_anchors["handlingEquipmentProfiles"]
        if profile["id"] != original_equipment_id
    )
    second = copy.deepcopy(original)
    second["id"] = "flow-ft-extra"
    second["flowCode"] = "ft-extra"
    second["equipmentProfileRef"] = {
        "kind": "HandlingEquipmentProfile",
        "id": alternate_equipment_id,
        "revision": "rev-001",
    }
    ambiguous_anchors["materialFlowSpecs"].append(second)
    pair = {
        "fromRoleId": original["fromRoleRef"]["id"],
        "toRoleId": original["toRoleRef"]["id"],
        "tripCountPerPeriod": 5,
    }
    ambiguous = apply_from_to_matrix(
        ambiguous_anchors,
        [pair],
        default_equipment_id="eqp-forklift-2t",
        created_at="2026-12-26T00:00:00+08:00",
    )
    assert "AMBIGUOUS_EXISTING_FLOW" in {issue["code"] for issue in ambiguous["issues"]}


def test_matrix_preserves_process_and_subjective_flows_and_counts_unchanged_cells() -> None:
    case = load_case("cases/benchmarks/bm_mfg_wh_01")
    special_before = copy.deepcopy(
        [
            flow
            for flow in case.anchors["materialFlowSpecs"]
            if flow.get("flowType") in {"process_routing", "subjective_opinion"}
        ]
    )
    existing = next(
        flow
        for flow in case.anchors["materialFlowSpecs"]
        if flow.get("flowType") == "from_to_trip"
    )
    used_pairs = {
        (flow.get("fromRoleRef", {}).get("id"), flow.get("toRoleRef", {}).get("id"))
        for flow in case.anchors["materialFlowSpecs"]
        if flow.get("flowType") == "from_to_trip"
    }
    roles = [role["id"] for role in case.anchors["manufacturingRoles"]]
    unused_pairs = [
        (from_id, to_id)
        for from_id in roles
        for to_id in roles
        if from_id != to_id and (from_id, to_id) not in used_pairs
    ]
    created_pair, zero_pair = unused_pairs[:2]
    result = apply_from_to_matrix(
        case.anchors,
        [
            {
                "fromRoleId": existing["fromRoleRef"]["id"],
                "toRoleId": existing["toRoleRef"]["id"],
                "equipmentProfileId": existing["equipmentProfileRef"]["id"],
                "tripCountPerPeriod": existing["tripCountPerPeriod"],
            },
            {
                "fromRoleId": created_pair[0],
                "toRoleId": created_pair[1],
                "tripCountPerPeriod": 2,
            },
            {
                "fromRoleId": zero_pair[0],
                "toRoleId": zero_pair[1],
                "tripCountPerPeriod": 0,
            },
        ],
        default_equipment_id="eqp-forklift-2t",
        created_at="2026-12-26T00:00:00+08:00",
    )
    assert result["valid"] is True
    assert result["summary"]["unchanged"] == 2
    assert result["summary"]["created"] == 1
    special_after = [
        flow
        for flow in result["anchors"]["materialFlowSpecs"]
        if flow.get("flowType") in {"process_routing", "subjective_opinion"}
    ]
    assert special_after == special_before


def test_existing_single_equipment_is_updated_and_delete_policy_is_safe() -> None:
    case = load_case("cases/benchmarks/bm_mfg_wh_01")
    scenario = case.scenario("s02_improved")
    cell = [{"fromRoleId": "role-asm-01", "toRoleId": "role-wh-raw", "tripCountPerPeriod": 19}]
    existing_flow = next(flow for flow in case.anchors["materialFlowSpecs"] if flow.get("id") == "flow-ft-01")
    existing_equipment_id = existing_flow["equipmentProfileRef"]["id"]
    updated = apply_from_to_matrix(
        case.anchors,
        cell,
        default_equipment_id=existing_equipment_id,
        created_at="2026-12-26T00:00:00+08:00",
    )
    assert updated["summary"]["updated"] == 1
    assert (
        next(x for x in updated["anchors"]["materialFlowSpecs"] if x["id"] == "flow-ft-01")[
            "tripCountPerPeriod"
        ]
        == 19
    )

    default_equipment_id = next(
        profile["id"]
        for profile in case.anchors["handlingEquipmentProfiles"]
        if profile["id"] != existing_equipment_id
    )
    defaulted = apply_from_to_matrix(
        case.anchors,
        [{"fromRoleId": "role-asm-01", "toRoleId": "role-wh-raw", "tripCountPerPeriod": 20}],
        default_equipment_id=default_equipment_id,
        created_at="2026-12-26T00:00:00+08:00",
    )
    assert defaulted["summary"]["created"] == 1
    created_id = defaulted["changes"][0]["flowId"]
    created_flow = next(flow for flow in defaulted["anchors"]["materialFlowSpecs"] if flow["id"] == created_id)
    assert created_flow["equipmentProfileRef"]["id"] == default_equipment_id

    draft = copy.deepcopy(case.anchors)
    flow = next(x for x in draft["materialFlowSpecs"] if x["id"] == "flow-ft-01")
    flow["authorityStatus"] = "candidate_not_approved"
    deleted = apply_from_to_matrix(
        draft,
        [{"fromRoleId": "role-asm-01", "toRoleId": "role-wh-raw", "tripCountPerPeriod": 0}],
        default_equipment_id=existing_equipment_id,
        zero_policy="delete_draft",
        created_at="2026-12-26T00:00:00+08:00",
        scenario=scenario,
    )
    assert deleted["summary"]["deleted"] == 1
    assert not any(x["id"] == "flow-ft-01" for x in deleted["anchors"]["materialFlowSpecs"])

    approved = apply_from_to_matrix(
        case.anchors,
        [{"fromRoleId": "role-asm-01", "toRoleId": "role-wh-raw", "tripCountPerPeriod": 0}],
        default_equipment_id=existing_equipment_id,
        zero_policy="delete_draft",
        created_at="2026-12-26T00:00:00+08:00",
        scenario=scenario,
    )
    assert approved["summary"]["zeroed"] == 1
    assert any(x["code"] == "DELETE_DOWNGRADED_TO_ZERO" for x in approved["issues"])


def test_referenced_draft_cannot_be_deleted() -> None:
    case = load_case("cases/benchmarks/bm_mfg_wh_01")
    anchors = copy.deepcopy(case.anchors)
    flow = next(item for item in anchors["materialFlowSpecs"] if item.get("id") == "flow-ft-01")
    flow["authorityStatus"] = "candidate_not_approved"
    relation = next(
        item for item in anchors["canonicalRelations"] if item["relationFamily"] == "EVALUATOR_AUTHORS_RECORD"
    )
    relation["target"] = {
        "kind": "MaterialFlowSpec",
        "id": "flow-ft-01",
        "revision": flow["revision"],
    }
    result = apply_from_to_matrix(
        anchors,
        [{"fromRoleId": "role-asm-01", "toRoleId": "role-wh-raw", "tripCountPerPeriod": 0}],
        default_equipment_id=flow["equipmentProfileRef"]["id"],
        zero_policy="delete_draft",
        created_at="2026-12-26T00:00:00+08:00",
    )
    assert result["summary"]["zeroed"] == 1
    assert result["summary"]["deleted"] == 0
    assert any(issue["code"] == "DELETE_DOWNGRADED_TO_ZERO" for issue in result["issues"])
