"""契约校验与主锚点/外挂视图分离门禁测试（对应验收断言 1）。"""

from __future__ import annotations

import copy
import json
from pathlib import Path

from engine import contracts
from engine.contracts import (
    ContractIssue,
    validate_anchors,
    validate_assumptions,
    validate_case_directory,
    validate_receipt,
    validate_view,
)
from engine.parsers.case_loader import load_case, validate_case_package


def _codes(issues: list[ContractIssue]) -> set[str]:
    return {i.code for i in issues}


def test_all_19_schemas_registered():
    schemas = contracts.load_all_schemas()
    assert len(schemas) == 19
    ids = set(schemas)
    assert "urn:layout:schema:common/metadata.schema.json" in ids
    assert len([i for i in ids if i.startswith("urn:layout:schema:objects/")]) == 10
    assert len([i for i in ids if i.startswith("urn:layout:schema:views/")]) == 5
    assert len([i for i in ids if i.startswith("urn:layout:schema:bundles/")]) == 3


def test_benchmark_case_passes_all_contract_checks(benchmark_dir: Path):
    assert validate_case_directory(benchmark_dir) == []
    assert validate_case_package(benchmark_dir) == []
    case = load_case(benchmark_dir)
    assert set(case.scenarios) == {"s01_baseline", "s02_improved", "s03_fault_injection"}


def test_receipt_schema_accepts_engine_output(benchmark_results):
    for result in benchmark_results.values():
        assert validate_receipt(result.receipt) == []


def test_receipt_schema_rejects_missing_required_field(benchmark_results):
    receipt = copy.deepcopy(benchmark_results["s01_baseline"].receipt)
    del receipt["metrics"]["tvdActualPr"]
    issues = validate_receipt(receipt)
    assert issues and issues[0].code == "SCHEMA_VALIDATION"


def test_injected_forbidden_keys_are_blocked(benchmark_case):
    for injected in ("blenderAsset", "canvasColor", "conceptualCapex"):
        anchors = copy.deepcopy(benchmark_case.anchors)
        anchors["manufacturingRoles"][0][injected] = "hack"
        issues = validate_anchors(anchors)
        codes = _codes(issues)
        # Schema 顶层 unevaluatedProperties:false + 代码层白名单并集 + 前缀禁区三重拦截
        assert "SCHEMA_VALIDATION" in codes
        assert "ANCHOR_WHITELIST_VIOLATION" in codes
        assert "FORBIDDEN_NAMESPACE_PREFIX" in codes
        assert any(injected in i.path for i in issues if i.code == "FORBIDDEN_NAMESPACE_PREFIX")


def test_nested_prefix_key_is_scanned_but_local_extensions_allowed(benchmark_case):
    anchors = copy.deepcopy(benchmark_case.anchors)
    anchors["manufacturingRoles"][0]["hierarchyScope"]["meshId"] = "x"
    codes = _codes(validate_anchors(anchors))
    assert "FORBIDDEN_NAMESPACE_PREFIX" in codes

    anchors2 = copy.deepcopy(benchmark_case.anchors)
    anchors2["manufacturingRoles"][0]["localExtensions"] = {"extensionSchemaRef": "urn:x", "colorTag": "red"}
    issues2 = validate_anchors(anchors2)
    assert not any(i.code == "FORBIDDEN_NAMESPACE_PREFIX" for i in issues2)


def test_dangling_target_ref_is_blocked(benchmark_case):
    layout = copy.deepcopy(benchmark_case.scenario("s01_baseline").layout)
    layout["placements"][0]["targetRef"]["id"] = "role-does-not-exist"
    issues = validate_view(layout, "layout_2d", benchmark_case.anchors)
    assert "DANGLING_TARGET_REF" in _codes(issues)

    # revision 不匹配同样不允许
    layout2 = copy.deepcopy(benchmark_case.scenario("s01_baseline").layout)
    layout2["placements"][0]["targetRef"]["revision"] = "latest"
    issues2 = validate_view(layout2, "layout_2d", benchmark_case.anchors)
    assert issues2


def test_authority_leak_into_view_is_blocked(benchmark_case):
    layout = copy.deepcopy(benchmark_case.scenario("s01_baseline").layout)
    layout["placements"][0]["ratedSpeedMps"] = 9.9
    issues = validate_view(layout, "layout_2d", benchmark_case.anchors)
    assert "AUTHORITY_LEAK_TO_VIEW" in _codes(issues)


def test_heatmap_view_cannot_restate_observation_value(benchmark_case):
    heatmap = copy.deepcopy(benchmark_case.scenario("s01_baseline").view("heatmap_viz"))
    heatmap["observationBindings"][0]["observedValue"] = 123
    issues = validate_view(heatmap, "heatmap_viz", benchmark_case.anchors)
    assert "AUTHORITY_LEAK_TO_VIEW" in _codes(issues)


def test_view_extra_top_level_field_is_blocked(benchmark_case):
    view = copy.deepcopy(benchmark_case.scenario("s01_baseline").layout)
    view["roomTemperature"] = 22
    issues = validate_view(view, "layout_2d", benchmark_case.anchors)
    assert "VIEW_FIELD_NOT_ALLOWED" in _codes(issues)
    assert "SCHEMA_VALIDATION" in _codes(issues)


def test_canonical_relations_gates(benchmark_case):
    base = benchmark_case.anchors

    # 禁用宽泛关系
    a1 = copy.deepcopy(base)
    a1["canonicalRelations"][0]["relationFamily"] = "relatedTo"
    assert "FORBIDDEN_BROAD_RELATION" in _codes(validate_anchors(a1))

    # 未登记关系族
    a2 = copy.deepcopy(base)
    a2["canonicalRelations"][0]["relationFamily"] = "ROLE_SOMETHING_NEW"
    assert "UNKNOWN_RELATION_FAMILY" in _codes(validate_anchors(a2))

    # 端点类型对不在白名单
    a3 = copy.deepcopy(base)
    a3["canonicalRelations"][0]["target"]["kind"] = "MaterialDefinition"
    a3["canonicalRelations"][0]["target"]["id"] = "mat-housing-a"
    assert "ENDPOINT_KIND_NOT_ALLOWED" in _codes(validate_anchors(a3))

    # pendingReview 不得写入正式数据区
    a4 = copy.deepcopy(base)
    a4["canonicalRelations"][0]["writeStatus"] = "pendingReview"
    assert "PENDING_RELATION_IN_FORMAL_ZONE" in _codes(validate_anchors(a4))

    # 端点锚点不存在
    a5 = copy.deepcopy(base)
    a5["canonicalRelations"][0]["source"]["id"] = "role-ghost"
    assert "RELATION_ENDPOINT_MISSING" in _codes(validate_anchors(a5))


def test_assumptions_cannot_disguise_as_approved(benchmark_case):
    assumptions = copy.deepcopy(benchmark_case.assumptions)
    assumptions["assumptions"][0]["authorityStatus"] = "approved"
    issues = validate_assumptions(assumptions)
    assert "SCHEMA_VALIDATION" in _codes(issues)
    assert "ASSUMPTION_MUST_BE_CANDIDATE" in _codes(issues)


def test_input_hashes_match_golden_table_6(benchmark_case):
    expected = {
        "s01_baseline": {
            "anchorSha256": "6cdf741a854c6793a6651298a696922891752f4ee9eddc90d50030c27b603452",
            "assumptionsSha256": "5fff2a9d60501471255ad5c02fd7501823ce49198aa3018492f492b484cc7b48",
            "layout2dViewSha256": "ec0651712dc4a84f11cf3b0cd7b1c3c8772528a8c85f78dd7014a2dc3f8034bb",
            "heatmapViewSha256": "9895fc5249d7637189dd46be063b1c5e21b949390bfe7082429501f287675779",
            "solverViewSha256": None,
            "desViewSha256": None,
            "blender3dViewSha256": "3299330b081bf2493fea9f3f045989cb871427e31019398e224e3bab02058b56",
        },
        "s02_improved": {
            "layout2dViewSha256": "7a3ffbc4f940a0253361bb187789cd842bf4e8c865e690a6d28604f81a7fc600",
            "heatmapViewSha256": "9895fc5249d7637189dd46be063b1c5e21b949390bfe7082429501f287675779",
            "solverViewSha256": "1142f6832a57b614b333ab02200daaab22d1ba377de5d5a286e2a4837185e391",
            "blender3dViewSha256": None,
        },
        "s03_fault_injection": {
            "layout2dViewSha256": "50463ff81cdfaae43aa2875e5b075cc7d85d7425908cfb65f6e20f8700781157",
            "heatmapViewSha256": None,
            "solverViewSha256": None,
            "blender3dViewSha256": None,
        },
    }
    for sid, subset in expected.items():
        hashes = benchmark_case.input_hashes(sid)
        for key, value in subset.items():
            assert hashes[key] == value, f"{sid}.{key}"


def test_case_validator_reports_structured_errors(tmp_path: Path, benchmark_dir: Path):
    import shutil

    copied = tmp_path / "case_copy"
    shutil.copytree(benchmark_dir, copied)
    anchors_path = copied / "anchors.json"
    anchors = json.loads(anchors_path.read_text(encoding="utf-8"))
    anchors["manufacturingRoles"][0]["canvasColor"] = "#000000"
    anchors_path.write_text(json.dumps(anchors, ensure_ascii=False), encoding="utf-8")
    issues = validate_case_directory(copied)
    assert issues
    assert all(isinstance(i.to_dict(), dict) for i in issues)
    assert any(i.code == "FORBIDDEN_NAMESPACE_PREFIX" for i in issues)
