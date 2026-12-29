"""BL-006 Phase 2（LAYOUT-CDM-01）：Layout 边界适配层 R1–R6 准入门禁测试。"""

from __future__ import annotations

import ast
import copy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
from typing import Any

import pytest

from engine.contracts import validate_case_directory
from engine.parsers.case_loader import load_case
from engine.solvers import evaluator
from integrations.cdm_uns import (
    LayoutCdmImportError,
    export_layout_simulation_bundle,
    fetch_and_import_anchor_bundle,
    import_anchor_bundle_to_layout_case,
)
from sc_cdm_core import (
    ANCHOR_BUNDLE_VERSION,
    CdmUnsReadonlyClient,
    build_hash_receipt,
    run_app_integration_gates,
    verify_anchor_bundle_local,
)

ROOT_DIR = Path(__file__).resolve().parents[1]


def _base_meta(
    kind: str,
    obj_id: str,
    *,
    data_origin: str = "production",
    authority_status: str | None = None,
) -> dict[str, Any]:
    resolved_authority = (
        authority_status
        if authority_status is not None
        else ("approved" if data_origin == "production" else "candidate_not_approved")
    )
    return {
        "kind": kind,
        "id": obj_id,
        "revision": "rev-001",
        "dataOrigin": data_origin,
        "authorityStatus": resolved_authority,
        "temporalGroup": "historical_current_state",
        "sourceSystem": "VSMTool",
        "sourceRecordId": f"SRC-{obj_id}",
        "occurredAt": "2026-12-01T00:00:00Z",
        "receivedAt": "2026-12-01T00:00:00Z",
        "recordedAt": "2026-12-01T00:00:00Z",
        "standardMapping": {
            "sourceStandard": "ISA-95",
            "standardEntity": kind,
            "mappingType": "profile_subset",
        },
    }


def _sample_bundle(*, data_origin: str = "production") -> dict[str, Any]:
    anchors = {
        "Site": [
            {
                **_base_meta("Site", "site-plant", data_origin=data_origin),
                "siteCode": "PLANT-01",
                "displayName": "示范工厂",
                "siteType": "FACTORY",
            }
        ],
        "ManufacturingRole": [
            {
                **_base_meta("ManufacturingRole", "role-p1", data_origin=data_origin),
                "roleCode": "p1",
                "displayName": "粗加工",
                "hierarchyScope": {"enterprise": "demo", "site": "s1", "area": "line1"},
            },
            {
                **_base_meta("ManufacturingRole", "role-p2", data_origin=data_origin),
                "roleCode": "p2",
                "displayName": "装配",
                "hierarchyScope": {"enterprise": "demo", "site": "s1", "area": "line1"},
            },
        ],
        "OperationDefinition": [
            {
                **_base_meta("OperationDefinition", "op-p1", data_origin=data_origin),
                "operationCode": "OP-P1",
                "operationName": "粗加工",
                "standardCycleTimeSec": 45.0,
                "standardChangeoverSec": 600.0,
                "standardYieldRate": 0.98,
            },
            {
                **_base_meta("OperationDefinition", "op-p2", data_origin=data_origin),
                "operationCode": "OP-P2",
                "operationName": "装配",
                "standardCycleTimeSec": 60.0,
                "standardChangeoverSec": 300.0,
                "standardYieldRate": 0.99,
            },
        ],
        "MaterialDefinition": [
            {
                **_base_meta("MaterialDefinition", "mat-fin", data_origin=data_origin),
                "materialCode": "FIN-01",
                "displayName": "总成件",
                "materialClass": "finished_good",
                "materialFamily": "valve",
                "baseUnit": "ea",
            }
        ],
        "BOPRoute": [
            {
                **_base_meta("BOPRoute", "bop-01", data_origin=data_origin),
                "routeCode": "BOP-01",
                "productCode": "SKU-01",
                "materialRef": {"kind": "MaterialDefinition", "id": "mat-fin", "revision": "rev-001"},
                "operations": [
                    {"sequenceNo": 10, "operationRef": {"kind": "OperationDefinition", "id": "op-p1", "revision": "rev-001"}},
                    {"sequenceNo": 20, "operationRef": {"kind": "OperationDefinition", "id": "op-p2", "revision": "rev-001"}},
                ],
            }
        ],
        "CalendarProfile": [
            {
                **_base_meta("CalendarProfile", "cal-01", data_origin=data_origin),
                "calendarCode": "CAL-01",
                "displayName": "双班制",
                "workdaysPerWeek": 5,
                "shifts": [
                    {"shiftCode": "S1", "startHHMM": "08:00", "endHHMM": "16:00", "breakMinutes": 30, "durationHours": 7.5},
                    {"shiftCode": "S2", "startHHMM": "16:00", "endHHMM": "24:00", "breakMinutes": 30, "durationHours": 7.5},
                ],
                "effectiveHoursPerDay": 15.0,
            }
        ],
        "OrderDemand": [
            {
                **_base_meta("OrderDemand", "dem-01", data_origin=data_origin),
                "traceId": "TR-01",
                "customerSiteRef": {"kind": "Site", "id": "site-plant", "revision": "rev-001"},
                "materialRef": {"kind": "MaterialDefinition", "id": "mat-fin", "revision": "rev-001"},
                "qty": 500.0,
                "uom": "件",
                "createdAt": "2026-12-01T00:00:00Z",
                "dueAt": "2026-12-02T00:00:00Z",
            }
        ],
    }
    domain_views = {
        "planning_scenario": {
            "viewDomain": "planning_scenario",
            "records": [
                {
                    "targetRef": {"kind": "MaterialDefinition", "id": "mat-fin", "revision": "rev-001"},
                    "planning_plannedVolumePerPeriod": 650.0,
                    "planning_periodUnit": "per_day",
                }
            ],
        },
        "vsm_canvas": {
            "viewDomain": "vsm_canvas",
            "vsm_flow_edges": [
                {"edgeId": "e1", "source": "p1", "target": "p2", "flowKind": "push", "label": "加工到装配"}
            ],
            "records": [
                {
                    "targetRef": {"kind": "ManufacturingRole", "id": "role-p1", "revision": "rev-001"},
                    "canvas_nodeId": "p1",
                    "vsm_productName": "总成件",
                },
                {
                    "targetRef": {"kind": "ManufacturingRole", "id": "role-p2", "revision": "rev-001"},
                    "canvas_nodeId": "p2",
                    "vsm_productName": "总成件",
                },
            ],
        },
    }
    assumptions = {
        "assumptions": [
            {"assumptionId": "a1", "authorityStatus": "candidate_not_approved", "conceptualDemand": 650.0}
        ]
    }
    bundle = {
        "bundleVersion": ANCHOR_BUNDLE_VERSION,
        "siteId": "site-plant",
        "temporalGroup": "historical_current_state",
        "asOf": "2026-12-01T08:00:00Z",
        "anchors": anchors,
        "relations": [],
        "externalIdMaps": [
            {
                "externalSystem": "VSMTool",
                "externalId": "node:p1",
                "externalVersion": "1.0",
                "mappingRef": "vsm:p1",
                "targetRef": {"kind": "ManufacturingRole", "id": "role-p1", "revision": "rev-001"},
                "status": "ACTIVE",
            }
        ],
        "domainViews": domain_views,
        "assumptions": assumptions,
    }
    bundle["hashReceipt"] = build_hash_receipt(
        anchors,
        assumptions=assumptions,
        domain_views=domain_views,
        envelope=bundle,
    )
    return bundle


def test_g1_ast_isolation() -> None:
    forbidden = {"core", "ledger", "control_plane", "adapters", "httpx", "requests", "fastapi"}
    violations: list[str] = []
    for py_file in (ROOT_DIR / "integrations" / "cdm_uns").glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split(".")[0] in forbidden:
                        violations.append(f"{py_file.name}: {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                if node.module.split(".")[0] in forbidden:
                    violations.append(f"{py_file.name}: {node.module}")
    assert not violations, violations


def test_g2_to_g6_and_full_layout_evaluation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bundle = _sample_bundle()

    # G2–G5
    mutated_plan = copy.deepcopy(bundle["domainViews"]["planning_scenario"])
    mutated_plan["records"][0]["planning_plannedVolumePerPeriod"] = 800.0
    gates = run_app_integration_gates(
        bundle=bundle,
        mutated_view_domain="planning_scenario",
        mutated_view_doc=mutated_plan,
    )
    assert gates["overallPassed"] is True, gates

    # G2 篡改包拒绝写盘
    tampered = copy.deepcopy(bundle)
    tampered["hashReceipt"]["inputHashes"]["anchorSha256"] = "0" * 64
    out_dir = tmp_path / "cases"
    with pytest.raises(LayoutCdmImportError) as exc_hash:
        import_anchor_bundle_to_layout_case(tampered, out_dir, case_id="tampered")
    assert exc_hash.value.code == "E_ANCHOR_BUNDLE_HASH_MISMATCH"
    assert not (out_dir / "tampered").exists()

    # G6 非生产默认拒绝
    sim_bundle = _sample_bundle(data_origin="simulation")
    with pytest.raises(LayoutCdmImportError) as exc_sim:
        import_anchor_bundle_to_layout_case(sim_bundle, out_dir, case_id="sim-blocked")
    assert exc_sim.value.code == "E_NON_PRODUCTION_FORBIDDEN"

    # 模式 A：真实本地 HTTP 拉取（含失效 HTTP_PROXY 验证回环免代理）+ 案例校验 + 评估
    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:  # noqa: N802
            raw = json.dumps(bundle, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.delenv("NO_PROXY", raising=False)
    try:
        client = CdmUnsReadonlyClient(f"http://127.0.0.1:{port}")
        receipt = fetch_and_import_anchor_bundle(
            client,
            site_id="site-plant",
            output_dir=out_dir,
            case_id="layout-bl006-demo",
        )
    finally:
        server.shutdown()
        server.server_close()

    case_dir = Path(receipt["caseDir"])
    assert receipt["validationIssuesCount"] == 0
    assert validate_case_directory(case_dir) == []
    # 验证计划产量取自 planning_scenario 视图（650.0），而非 OrderDemand（500.0）
    anchors_written = json.loads((case_dir / "anchors.json").read_text(encoding="utf-8"))
    assert anchors_written["materialDefinitions"][0]["plannedVolumePerPeriod"] == 650.0

    case_obj = load_case(case_dir)
    eval_res = evaluator.evaluate_scenario(case_obj, case_obj.scenarios["s01_baseline"])
    assert eval_res is not None

    # 模式 D：回流包保持 anchorSha256 不变，且评估假设标记 simulation + candidate_not_approved
    sim_out = export_layout_simulation_bundle(
        bundle,
        case_dir,
        evaluation_summary={"reachableFlows": 1},
    )
    assert verify_anchor_bundle_local(sim_out).passed is True
    assert (
        sim_out["hashReceipt"]["inputHashes"]["anchorSha256"]
        == bundle["hashReceipt"]["inputHashes"]["anchorSha256"]
    )
    last_asm = sim_out["assumptions"]["assumptions"][-1]
    assert last_asm["dataOrigin"] == "simulation"
    assert last_asm["authorityStatus"] == "candidate_not_approved"
