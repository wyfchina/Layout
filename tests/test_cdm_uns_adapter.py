"""阶段 4A-1 `CDM_UNS` 静态快照只读适配器回归测试（零网络、落盘隔离到 ``tmp_path``）。

覆盖：集合别名映射与 ``coverageReport`` 统计、未知集合/多余字段登记、默认值补齐与
``authorityStatus`` 降级、派生流线与直映流线优先级、无法解析对象跳过、两阶段预检与原子落盘、
重名冲突、体积/JSON 守卫、空快照报错。
"""

from __future__ import annotations

import json
import socket
from pathlib import Path
from typing import Any

import pytest

from engine.adapters.cdm_uns_adapter import (
    DEFAULT_SOURCE_STANDARD,
    MAX_SNAPSHOT_BYTES,
    SOURCE_SYSTEM,
    CdmUnsError,
    convert_snapshot,
    import_snapshot,
)
from engine.parsers.case_builder import CaseConflictError
from engine.parsers.case_loader import validate_case_package

SNAPSHOT: dict[str, Any] = {
    "snapshotId": "uns-shop-01",
    "caseName": "UNS 快照车间",
    "standardMapping": {"sourceStandard": "ISA-95 / CDM_UNS"},
    "exportedAt": "2026-12-20T08:00:00+08:00",
    "floor": {"widthM": 40, "lengthM": 24},
    "equipment": [
        {
            "id": "EQ-DOCK-IN",
            "name": "收货月台",
            "class": "dock",
            "footprint": {"widthM": 6, "lengthM": 5},
            "position": {"x": 6, "y": 6},
            "assetSerialNumber": "SN-0001",
            "modelName": "DK-200",
            "manufacturer": "ACME",
            "calibrationStatus": "valid",
            "extraVendorField": "ignore-me",
        },
        {
            "id": "EQ-CNC-01",
            "name": "粗加工中心",
            "class": "machine",
            "footprint": {"widthM": 6, "lengthM": 5},
            "position": {"x": 16, "y": 8},
        },
        {"id": "EQ-QA-01", "name": "成品检验区", "class": "inspection", "footprint": {"widthM": 4, "lengthM": 4}},
    ],
    "materials": [
        {"id": "MAT-A", "name": "A 型铝合金壳体", "category": "finished", "plannedQty": 400, "unitWeightKg": 4.5}
    ],
    "materialHandlingEquipment": [
        {
            "id": "TR-FORK-01",
            "name": "2t 电动叉车",
            "transportMode": "forklift",
            "speedMps": 1.2,
            "unitLoad": 24,
            "quantity": 2,
            "costModel": {"capitalCost": 180000, "energyCostPerHr": 12, "laborCostPerHr": 45},
        }
    ],
    "bopRoutes": [
        {
            "id": "RT-01",
            "name": "壳体工艺路线",
            "productCode": "MAT-A",
            "operations": [
                {"code": "OP-10", "name": "机加工", "roleRef": "EQ-CNC-01", "capabilities": ["milling"]},
                {"code": "OP-20", "name": "检验", "roleRef": "EQ-QA-01", "capabilities": ["inspection"]},
            ],
        }
    ],
    "constraints": [
        {
            "id": "RL-01",
            "name": "机加与检验净距",
            "category": "noise",
            "roleA": "EQ-CNC-01",
            "roleB": "EQ-QA-01",
            "minDistanceM": 2.0,
            "severity": "hard",
        }
    ],
    "toolSpecificExtension": {"foo": 1},
    "unknownCollection": [{"a": 1}, {"a": 2}],
}


@pytest.fixture()
def workspaces(tmp_path: Path) -> Path:
    directory = tmp_path / "workspaces"
    directory.mkdir()
    return directory


# ---------------------------------------------------------------------------
# 纯转换（零写盘）
# ---------------------------------------------------------------------------


def test_convert_snapshot_maps_collections_and_reports_coverage() -> None:
    conversion = convert_snapshot(SNAPSHOT)

    assert conversion.case_name == "UNS 快照车间"
    assert (conversion.floor_width_m, conversion.floor_length_m) == (40.0, 24.0)
    assert conversion.source_standard == DEFAULT_SOURCE_STANDARD
    assert conversion.has_errors is False
    assert conversion.staged_role_ids == ["role-eq-qa-01"]

    mapped = conversion.coverage_report["mappedCounts"]
    assert mapped["manufacturingRoles"] == 3
    assert mapped["physicalAssets"] == 1
    assert mapped["bopRoutes"] == 1
    assert mapped["operationDefinitions"] == 2
    assert mapped["materialDefinitions"] == 1
    assert mapped["handlingEquipmentProfiles"] == 1
    assert mapped["materialFlowSpecs"] == 1
    assert mapped["spatialConstraintRules"] == 1

    assert conversion.coverage_report["sourceStandard"] == DEFAULT_SOURCE_STANDARD
    assert conversion.coverage_report["stagedRoleIds"] == ["role-eq-qa-01"]
    assert "equipment.extraVendorField" in conversion.ignored_fields
    assert {item["collection"] for item in conversion.skipped_collections} >= {
        "toolSpecificExtension",
        "unknownCollection",
    }
    assert conversion.coverage_report["defaultedFields"]


def test_convert_snapshot_marks_defaulted_objects_as_not_approved() -> None:
    conversion = convert_snapshot(SNAPSHOT)
    roles = conversion.anchors["manufacturingRoles"]

    assert {role["sourceSystem"] for role in roles} == {SOURCE_SYSTEM}
    assert {role["authorityStatus"] for role in roles} <= {"candidate_not_approved", "field_verified"}
    # 本快照的工位都缺 heightM / 层级字段，一律降级为未批准候选
    assert all(role["authorityStatus"] == "candidate_not_approved" for role in roles)
    assert roles[0]["standardMapping"]["mappingType"] == "direct"

    flows = conversion.anchors["materialFlowSpecs"]
    assert flows[0]["standardMapping"]["mappingType"] == "enterprise_extension"
    assert flows[0]["sourceRecordId"] == "RT-01#step1->step2"
    assert flows[0]["flowType"] == "process_routing"
    assert flows[0]["flowFactor"] == 1.0

    assets = conversion.anchors["physicalAssets"]
    assert assets[0]["standardMapping"]["mappingType"] == "profile_subset"
    assert assets[0]["assetSerialNumber"] == "SN-0001"


def test_fully_specified_role_keeps_field_verified_status() -> None:
    snapshot = {
        "snapshotId": "uns-full-01",
        "caseName": "字段完整快照",
        "floor": {"widthM": 40, "lengthM": 24},
        "equipment": [
            {
                "id": "EQ-FULL-01",
                "name": "完整工位",
                "class": "dock",
                "hierarchy": {
                    "enterprise": "demo-mfg",
                    "site": "plant-01",
                    "area": "shop",
                    "workCenter": "line",
                    "workUnit": "dock-in",
                },
                "footprint": {"widthM": 6, "lengthM": 5},
                "heightM": 3.0,
                "position": {"x": 6, "y": 6},
            }
        ],
    }
    conversion = convert_snapshot(snapshot)
    role = conversion.anchors["manufacturingRoles"][0]

    assert role["authorityStatus"] == "field_verified"
    assert role["hierarchyScope"]["workUnit"] == "dock-in"
    assert conversion.staged_role_ids == []
    assert role["id"] in {spec["roleId"] for spec in conversion.role_specs}


def test_direct_flows_take_priority_over_derived_routes() -> None:
    snapshot = {
        **SNAPSHOT,
        "fromToTrips": [
            {
                "id": "TRIP-01",
                "name": "月台直送检验",
                "from": "EQ-DOCK-IN",
                "to": "EQ-QA-01",
                "transporter": "TR-FORK-01",
                "trips": 12,
            }
        ],
    }
    conversion = convert_snapshot(snapshot)

    flows = conversion.anchors["materialFlowSpecs"]
    assert len(flows) == 1
    assert flows[0]["flowType"] == "from_to_trip"
    assert flows[0]["tripCountPerPeriod"] == 12.0
    assert flows[0]["standardMapping"]["mappingType"] == "direct"


def test_unresolvable_flow_endpoint_is_skipped_not_written() -> None:
    snapshot = {
        **SNAPSHOT,
        "fromToTrips": [
            {
                "id": "TRIP-BAD",
                "from": "EQ-NOT-EXIST",
                "to": "EQ-QA-01",
                "transporter": "TR-FORK-01",
                "trips": 6,
            }
        ],
    }
    conversion = convert_snapshot(snapshot)

    assert conversion.anchors["materialFlowSpecs"] == []
    skipped = conversion.coverage_report["skippedItems"]
    assert any(item["upstreamId"] == "TRIP-BAD" for item in skipped)
    assert any(issue["severity"] == "warning" for issue in conversion.issues)


def test_conversion_never_touches_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _forbidden(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("CDM_UNS 适配器不得发起任何网络调用")

    monkeypatch.setattr(socket, "socket", _forbidden)
    monkeypatch.setattr(socket, "create_connection", _forbidden)
    conversion = convert_snapshot(SNAPSHOT)
    assert conversion.anchors["manufacturingRoles"]


# ---------------------------------------------------------------------------
# 两阶段导入
# ---------------------------------------------------------------------------


def test_dry_run_is_valid_and_writes_nothing(workspaces: Path) -> None:
    result = import_snapshot(json.dumps(SNAPSHOT).encode("utf-8"), workspaces_dir=workspaces, dry_run=True)

    assert result["valid"] is True
    assert result["dryRun"] is True
    assert result["caseId"] == "uns-shop-01"
    assert result["coverageReport"]["mappedCounts"]["manufacturingRoles"] == 3
    assert result["ignoredFields"] == ["equipment.extraVendorField"]
    assert result["summary"]["stagedRoleIds"] == ["role-eq-qa-01"]
    assert any("暂存带" in text for text in result["summary"]["warnings"])
    assert list(workspaces.iterdir()) == []


def test_commit_writes_package_and_returns_receipt(workspaces: Path) -> None:
    result = import_snapshot(SNAPSHOT, workspaces_dir=workspaces, dry_run=False)

    assert result["valid"] is True
    case_dir = workspaces / "uns-shop-01"
    assert (case_dir / "case.yaml").exists()
    assert validate_case_package(case_dir) == []
    assert result["receiptSummary"] is not None
    assert result["receiptSummary"]["scenarioId"] == "s01_baseline"

    layout = json.loads((case_dir / "scenarios" / "s01_baseline" / "views" / "layout_2d.json").read_text("utf-8"))
    assert len(layout["placements"]) == 3
    assert len(layout["aisleGraph"]["nodes"]) == 4


def test_duplicate_case_id_conflicts(workspaces: Path) -> None:
    import_snapshot(SNAPSHOT, workspaces_dir=workspaces, dry_run=False)

    again = import_snapshot(SNAPSHOT, workspaces_dir=workspaces, dry_run=True)
    assert again["valid"] is False
    assert any("已存在" in issue["message"] for issue in again["issues"])

    with pytest.raises(CaseConflictError):
        import_snapshot(SNAPSHOT, workspaces_dir=workspaces, dry_run=False)


def test_reserved_case_id_is_rejected(workspaces: Path) -> None:
    result = import_snapshot(
        SNAPSHOT,
        workspaces_dir=workspaces,
        dry_run=True,
        reserved_case_ids=("uns-shop-01",),
    )
    assert result["valid"] is False
    assert any("只读基准" in issue["message"] for issue in result["issues"])


def test_update_anchors_requires_existing_target(workspaces: Path) -> None:
    result = import_snapshot(
        SNAPSHOT,
        workspaces_dir=workspaces,
        dry_run=True,
        mode="update_anchors",
        target_case_id="missing-case",
    )
    assert result["valid"] is False
    assert any("missing-case" in issue["message"] for issue in result["issues"])
    assert list(workspaces.iterdir()) == []


def test_update_anchors_replaces_main_anchors(workspaces: Path) -> None:
    import_snapshot(SNAPSHOT, workspaces_dir=workspaces, dry_run=False)
    case_dir = workspaces / "uns-shop-01"

    trimmed = {**SNAPSHOT, "equipment": SNAPSHOT["equipment"][:2], "bopRoutes": [], "constraints": []}
    result = import_snapshot(
        trimmed,
        workspaces_dir=workspaces,
        dry_run=False,
        mode="update_anchors",
        target_case_id="uns-shop-01",
    )

    assert result["valid"] is True
    assert result["summary"]["removedRoleIds"] == ["role-eq-qa-01"]
    assert result["summary"]["keptPlacementCount"] == 2
    assert result["summary"]["staleHint"]
    assert validate_case_package(case_dir) == []

    anchors = json.loads((case_dir / "anchors.json").read_text("utf-8"))
    assert sorted(item["id"] for item in anchors["manufacturingRoles"]) == ["role-eq-cnc-01", "role-eq-dock-in"]


# ---------------------------------------------------------------------------
# 守卫
# ---------------------------------------------------------------------------


def test_rejects_invalid_json(workspaces: Path) -> None:
    with pytest.raises(CdmUnsError) as excinfo:
        import_snapshot(b"not-json", workspaces_dir=workspaces, dry_run=True)
    assert excinfo.value.error_code == "INVALID_SNAPSHOT"


def test_rejects_oversized_snapshot(workspaces: Path) -> None:
    with pytest.raises(CdmUnsError) as excinfo:
        import_snapshot(b"x" * (MAX_SNAPSHOT_BYTES + 1), workspaces_dir=workspaces, dry_run=True)
    assert excinfo.value.error_code == "SNAPSHOT_TOO_LARGE"


def test_rejects_unknown_mode(workspaces: Path) -> None:
    with pytest.raises(CdmUnsError) as excinfo:
        import_snapshot(SNAPSHOT, workspaces_dir=workspaces, dry_run=True, mode="append")
    assert excinfo.value.error_code == "INVALID_PARAMETER"


def test_snapshot_without_mappable_roles_reports_error(workspaces: Path) -> None:
    result = import_snapshot({"snapshotId": "empty-01"}, workspaces_dir=workspaces, dry_run=True)
    assert result["valid"] is False
    assert any("工位" in issue["message"] for issue in result["issues"])
    assert list(workspaces.iterdir()) == []
