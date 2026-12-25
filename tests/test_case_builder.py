"""阶段 4A-1 新建案例包引擎回归测试（全部落盘隔离到 ``tmp_path``，不触碰项目 ``output/``）。

覆盖：空白案例包结构与契约门禁、重名冲突与暂存残留、三个可选开关、暂存带网格排布（避让与越界）、
slug/ID 去重、更新主锚点（保留坐标 / 新增入暂存带 / 移除清理 / 门禁失败零残留）、
``compose_layout_with_staging`` 与 ``initial_receipt_summary`` 的降级行为。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from engine.contracts import ContractViolationError
from engine.parsers.case_builder import (
    ANCHOR_COLLECTION_KEYS,
    BASELINE_SCENARIO_ID,
    SLUG_PATTERN,
    CaseConflictError,
    CaseNotFoundError,
    IdRegistry,
    StagingSpaceError,
    auto_place_staging_roles,
    base_entity,
    build_case_meta,
    build_layout_2d,
    build_perimeter_aisle,
    build_placement,
    build_scenario_meta,
    case_files,
    compose_layout_with_staging,
    create_workspace_case,
    default_equipment_profiles,
    empty_anchors,
    initial_receipt_summary,
    slugify,
    update_workspace_case_anchors,
    write_case_package,
)
from engine.parsers.case_loader import validate_case_package

FLOOR_WIDTH_M = 40.0
FLOOR_LENGTH_M = 24.0
CASE_ID = "case-builder-01"


def _role(role_id: str, code: str, *, revision: str = "rev-001") -> dict[str, Any]:
    entity = base_entity(
        "ManufacturingRole",
        role_id,
        data_origin="production",
        authority_status="candidate_not_approved",
        temporal_group="historical_current_state",
        source_system="pytest",
        source_record_id=code,
        standard_entity="HierarchyScope / EquipmentRole",
        revision=revision,
    )
    return {
        **entity,
        "roleCode": code,
        "displayName": f"工位 {code}",
        "hierarchyScope": {
            "enterprise": "demo-mfg",
            "site": "plant-01",
            "area": "shop",
            "workCenter": "line",
            "workUnit": code,
        },
        "spaceClass": "workstation",
    }


def _equipment() -> list[dict[str, Any]]:
    return default_equipment_profiles(
        data_origin="production",
        source_system="pytest",
        source_record_id_prefix="pytest-equipment",
    )


def _ref(kind: str, target: str, revision: str = "rev-001") -> dict[str, str]:
    return {"kind": kind, "id": target, "revision": revision}


def _flow(flow_id: str, from_role: str, to_role: str, equipment_id: str) -> dict[str, Any]:
    entity = base_entity(
        "MaterialFlowSpec",
        flow_id,
        data_origin="production",
        authority_status="candidate_not_approved",
        temporal_group="historical_current_state",
        source_system="pytest",
        source_record_id=flow_id,
        standard_entity="MaterialFlowSpec",
        source_standard="Layout Planning Extension",
    )
    return {
        **entity,
        "flowCode": flow_id,
        "displayName": f"流线 {flow_id}",
        "flowType": "from_to_trip",
        "fromRoleRef": _ref("ManufacturingRole", from_role),
        "toRoleRef": _ref("ManufacturingRole", to_role),
        "equipmentProfileRef": _ref("HandlingEquipmentProfile", equipment_id),
        "tripCountPerPeriod": 12.0,
    }


def _package_files(
    *,
    roles: list[dict[str, Any]],
    placements: list[dict[str, Any]],
    flows: list[dict[str, Any]] | None = None,
    flow_overrides: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    anchors = empty_anchors()
    anchors["manufacturingRoles"] = roles
    anchors["handlingEquipmentProfiles"] = _equipment()
    anchors["materialFlowSpecs"] = flows or []

    nodes, edges = build_perimeter_aisle(FLOOR_WIDTH_M, FLOOR_LENGTH_M)
    layout = build_layout_2d(
        floor_width_m=FLOOR_WIDTH_M,
        floor_length_m=FLOOR_LENGTH_M,
        placements=placements,
        aisle_nodes=nodes,
        aisle_edges=edges,
    )
    if flow_overrides is not None:
        layout["flowOverrides"] = flow_overrides

    return case_files(
        case_meta=build_case_meta(
            case_id=CASE_ID,
            case_name="案例构建器测试车间",
            floor_width_m=FLOOR_WIDTH_M,
            floor_length_m=FLOOR_LENGTH_M,
        ),
        anchors=anchors,
        assumptions={"schemaVersion": "0.1.0", "assumptions": []},
        scenarios={
            BASELINE_SCENARIO_ID: {
                "meta": build_scenario_meta(data_origin="production"),
                "views": {"layout_2d": layout},
            }
        },
    )


def _residue(workspaces: Path) -> list[str]:
    return sorted(p.name for p in workspaces.iterdir() if p.name.startswith((".staging-", ".backup-")))


# ---------------------------------------------------------------------------
# 新建空白案例包
# ---------------------------------------------------------------------------


def test_create_workspace_case_writes_minimal_valid_package(tmp_path: Path) -> None:
    """默认三个开关全关：5 个文件、11 个空锚点集合、4 顶点厂房边界，整包过契约门禁。"""
    case_dir = create_workspace_case(tmp_path, case_id=CASE_ID, case_name="空白车间")

    assert sorted(p.relative_to(case_dir).as_posix() for p in case_dir.rglob("*") if p.is_file()) == [
        "anchors.json",
        "assumptions.json",
        "case.yaml",
        "scenarios/s01_baseline/scenario.yaml",
        "scenarios/s01_baseline/views/layout_2d.json",
    ]
    assert validate_case_package(case_dir) == []

    anchors = json.loads((case_dir / "anchors.json").read_text(encoding="utf-8"))
    assert sorted(anchors) == sorted([*ANCHOR_COLLECTION_KEYS, "schemaVersion"])
    assert all(anchors[key] == [] for key in ANCHOR_COLLECTION_KEYS)

    layout = json.loads(
        (case_dir / "scenarios" / BASELINE_SCENARIO_ID / "views" / "layout_2d.json").read_text(encoding="utf-8")
    )
    assert layout["floorBoundary"] == [
        {"x": 0.0, "y": 0.0},
        {"x": FLOOR_WIDTH_M, "y": 0.0},
        {"x": FLOOR_WIDTH_M, "y": FLOOR_LENGTH_M},
        {"x": 0.0, "y": FLOOR_LENGTH_M},
    ]
    assert layout["placements"] == []
    assert layout["aisleGraph"]["nodes"] == []
    assert _residue(tmp_path) == []


def test_create_workspace_case_rejects_duplicate_and_leaves_no_residue(tmp_path: Path) -> None:
    """同名案例重名抛 ``CaseConflictError``，且不留下暂存/备份目录。"""
    create_workspace_case(tmp_path, case_id=CASE_ID, case_name="空白车间")
    with pytest.raises(CaseConflictError):
        create_workspace_case(tmp_path, case_id=CASE_ID, case_name="另一个名字")
    assert _residue(tmp_path) == []
    assert sorted(p.name for p in tmp_path.iterdir()) == [CASE_ID]


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"case_id": "bad id!", "case_name": "x"}, "caseId"),
        ({"case_id": CASE_ID, "case_name": "   "}, "caseName"),
        ({"case_id": CASE_ID, "case_name": "x", "floor_width_m": 0}, "厂房宽高"),
        ({"case_id": CASE_ID, "case_name": "x", "evaluation_period": "per_hour"}, "evaluationPeriod"),
        ({"case_id": CASE_ID, "case_name": "x", "data_origin": "unknown"}, "dataOrigin"),
    ],
)
def test_create_workspace_case_rejects_invalid_inputs(
    tmp_path: Path, kwargs: dict[str, Any], message: str
) -> None:
    """非法入参一律 ``ValueError`` 且零写盘。"""
    with pytest.raises(ValueError, match=message):
        create_workspace_case(tmp_path, **kwargs)
    assert list(tmp_path.iterdir()) == []


def test_create_workspace_case_optional_switches(tmp_path: Path) -> None:
    """三个开关分别注入参考设备、环形主通道与概念性尖峰假设（假设恒为未批准）。"""
    case_dir = create_workspace_case(
        tmp_path,
        case_id=CASE_ID,
        case_name="带预置内容的车间",
        include_default_equipment=True,
        include_perimeter_aisle=True,
        include_default_peak_assumption=True,
    )
    assert validate_case_package(case_dir) == []

    anchors = json.loads((case_dir / "anchors.json").read_text(encoding="utf-8"))
    profiles = anchors["handlingEquipmentProfiles"]
    assert [item["profileCode"] for item in profiles] == ["forklift-2t", "manual-cart"]
    assert {item["authorityStatus"] for item in profiles} == {"candidate_not_approved"}

    layout = json.loads(
        (case_dir / "scenarios" / BASELINE_SCENARIO_ID / "views" / "layout_2d.json").read_text(encoding="utf-8")
    )
    assert len(layout["aisleGraph"]["nodes"]) == 4
    assert len(layout["aisleGraph"]["edges"]) == 4
    assert {node["nodeId"] for node in layout["aisleGraph"]["nodes"]} == {
        "n-ring-sw",
        "n-ring-se",
        "n-ring-ne",
        "n-ring-nw",
    }

    assumptions = json.loads((case_dir / "assumptions.json").read_text(encoding="utf-8"))
    assert len(assumptions["assumptions"]) == 1
    peak = assumptions["assumptions"][0]
    assert peak["assumptionKey"] == "conceptualPeakFactor"
    assert peak["authorityStatus"] == "candidate_not_approved"
    assert peak["temporalGroup"] == "projected_suggestion"


# ---------------------------------------------------------------------------
# 纯函数：slug / ID 去重 / 暂存带排布
# ---------------------------------------------------------------------------


def test_slugify_is_deterministic_and_matches_pattern() -> None:
    for value in ("Dock In 01", "收货月台", "  ", "A/B_C"):
        slug = slugify(value)
        assert SLUG_PATTERN.fullmatch(slug), slug
        assert slug == slugify(value)


def test_id_registry_appends_numeric_suffix() -> None:
    registry = IdRegistry()
    assert registry.unique("dock-in") == "dock-in"
    assert registry.unique("dock-in") == "dock-in-2"
    assert registry.unique("dock-in") == "dock-in-3"
    assert registry.unique("Dock In") == "dock-in-4"


def test_auto_place_staging_roles_wraps_rows_and_avoids_occupied() -> None:
    """暂存带从 (2.0, 2.0) 起按实际宽高 + 1.5 m 间距排布，遇占位换行且不重叠。"""
    roles = [
        {"roleId": "role-a", "widthM": 4.0, "lengthM": 4.0},
        {"roleId": "role-b", "widthM": 4.0, "lengthM": 4.0},
    ]
    placements, staged = auto_place_staging_roles(roles, FLOOR_WIDTH_M, FLOOR_LENGTH_M)
    assert staged == ["role-a", "role-b"]
    assert placements[0]["posX"] == 4.0 and placements[0]["posY"] == 4.0
    assert placements[1]["posX"] == 9.5 and placements[1]["posY"] == 4.0

    blocked, blocked_ids = auto_place_staging_roles(
        roles,
        FLOOR_WIDTH_M,
        FLOOR_LENGTH_M,
        occupied_polygons=[[(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]],
    )
    assert blocked_ids == ["role-a", "role-b"]
    assert blocked[0]["posY"] > 10.0


def test_auto_place_staging_roles_raises_when_floor_too_small() -> None:
    with pytest.raises(StagingSpaceError):
        auto_place_staging_roles(
            [{"roleId": "role-a", "widthM": 8.0, "lengthM": 8.0}],
            4.0,
            4.0,
        )


def test_compose_layout_with_staging_marks_missing_coordinates() -> None:
    """有坐标者按坐标放置，缺坐标者入暂存带并返回预览。"""
    layout, staged, preview = compose_layout_with_staging(
        [
            {"roleId": "role-placed", "widthM": 4.0, "lengthM": 4.0, "posX": 20.0, "posY": 12.0},
            {"roleId": "role-staged", "widthM": 4.0, "lengthM": 4.0},
        ],
        floor_width_m=FLOOR_WIDTH_M,
        floor_length_m=FLOOR_LENGTH_M,
    )
    assert staged == ["role-staged"]
    assert len(layout["placements"]) == 2
    placed = {item["targetRef"]["id"]: item for item in layout["placements"]}
    assert placed["role-placed"]["posX"] == 20.0
    assert placed["role-staged"]["posX"] == 4.0
    assert len(layout["aisleGraph"]["nodes"]) == 4
    assert {item["roleId"] for item in preview} == {"role-placed", "role-staged"}


# ---------------------------------------------------------------------------
# 更新主锚点
# ---------------------------------------------------------------------------


def _seed_case(tmp_path: Path) -> Path:
    roles = [_role("role-a", "line-a"), _role("role-b", "line-b")]
    placements = [
        build_placement(role_id="role-a", pos_x=10.0, pos_y=10.0),
        build_placement(role_id="role-b", pos_x=20.0, pos_y=10.0),
    ]
    equipment_id = _equipment()[0]["id"]
    flows = [_flow("flow-a-b", "role-a", "role-b", equipment_id)]
    overrides = [
        {
            "targetRef": {"kind": "MaterialFlowSpec", "id": "flow-a-b", "revision": "rev-001"},
            "mandatoryWaypoints": ["n-ring-sw"],
        }
    ]
    files = _package_files(roles=roles, placements=placements, flows=flows, flow_overrides=overrides)
    return write_case_package(tmp_path, CASE_ID, files)


def test_update_workspace_case_anchors_keeps_positions_and_cleans_removed(tmp_path: Path) -> None:
    """保留工位坐标（同步 revision）、新增入暂存带、移除工位与流线覆盖一并清理。"""
    case_dir = _seed_case(tmp_path)
    assert validate_case_package(case_dir) == []

    new_anchors = empty_anchors()
    new_anchors["manufacturingRoles"] = [
        _role("role-a", "line-a", revision="rev-002"),
        _role("role-c", "line-c"),
    ]
    new_anchors["handlingEquipmentProfiles"] = _equipment()

    summary = update_workspace_case_anchors(
        tmp_path,
        CASE_ID,
        anchors=new_anchors,
        assumptions=None,
        role_dims={"role-c": (4.0, 4.0)},
    )

    assert summary["caseId"] == CASE_ID
    assert summary["scenarioIds"] == [BASELINE_SCENARIO_ID]
    assert summary["addedRoleIds"] == ["role-c"]
    assert summary["removedRoleIds"] == ["role-b"]
    assert summary["stagedRoleIds"] == ["role-c"]
    assert summary["keptPlacementCount"] == 1
    assert summary["staleHint"]
    assert any("暂存带" in text for text in summary["warnings"])
    assert _residue(tmp_path) == []
    assert validate_case_package(case_dir) == []

    layout = json.loads(
        (case_dir / "scenarios" / BASELINE_SCENARIO_ID / "views" / "layout_2d.json").read_text(encoding="utf-8")
    )
    placements = {item["targetRef"]["id"]: item for item in layout["placements"]}
    assert sorted(placements) == ["role-a", "role-c"]
    assert placements["role-a"]["posX"] == 10.0 and placements["role-a"]["posY"] == 10.0
    assert placements["role-a"]["targetRef"]["revision"] == "rev-002"
    assert layout["flowOverrides"] == []

    anchors = json.loads((case_dir / "anchors.json").read_text(encoding="utf-8"))
    assert sorted(item["id"] for item in anchors["manufacturingRoles"]) == ["role-a", "role-c"]
    # 更新模式不传 assumptions 时保留目标案例既有假设文件
    assert json.loads((case_dir / "assumptions.json").read_text(encoding="utf-8"))["assumptions"] == []


def test_update_workspace_case_anchors_rejects_unknown_case(tmp_path: Path) -> None:
    with pytest.raises(CaseNotFoundError):
        update_workspace_case_anchors(tmp_path, "missing-case", anchors=empty_anchors())


def test_update_workspace_case_anchors_rolls_back_on_contract_violation(tmp_path: Path) -> None:
    """新主锚点不过契约门禁时抛 ``ContractViolationError``，原案例与目录保持不变。"""
    case_dir = _seed_case(tmp_path)
    before = (case_dir / "anchors.json").read_bytes()

    broken = empty_anchors()
    broken["manufacturingRoles"] = [_role("role-a", "line-a")]
    broken["manufacturingRoles"][0]["dataOrigin"] = "not-a-frozen-enum"

    with pytest.raises(ContractViolationError):
        update_workspace_case_anchors(tmp_path, CASE_ID, anchors=broken)

    assert (case_dir / "anchors.json").read_bytes() == before
    assert _residue(tmp_path) == []
    assert sorted(p.name for p in tmp_path.iterdir()) == [CASE_ID]


# ---------------------------------------------------------------------------
# 初始评估回执摘要
# ---------------------------------------------------------------------------


def test_initial_receipt_summary_returns_metrics_for_seeded_case(tmp_path: Path) -> None:
    case_dir = _seed_case(tmp_path)
    receipt, warnings = initial_receipt_summary(case_dir)

    assert isinstance(warnings, list)
    assert receipt is not None
    assert receipt["scenarioId"] == BASELINE_SCENARIO_ID
    assert receipt["receiptId"]
    assert receipt["metrics"]
    assert "anchorSha256" in receipt["inputHashes"]


def test_initial_receipt_summary_degrades_to_warning_on_empty_case(tmp_path: Path) -> None:
    """空案例评估失败只降级为告警，不抛异常、不回滚。"""
    case_dir = create_workspace_case(tmp_path, case_id=CASE_ID, case_name="空白车间")
    receipt, warnings = initial_receipt_summary(case_dir)

    assert receipt is None or receipt["scenarioId"] == BASELINE_SCENARIO_ID
    assert isinstance(warnings, list)
