"""阶段 2A/2B FastAPI 接口回归测试（TestClient + ``tmp_path`` 隔离工作区与 SQLite）。

覆盖范围：14 个接口正常通路、``bm_mfg_wh_01`` 三情景数值校验、只读基准 403 与基准 JSON
SHA-256 不变、契约写前 422 拦截、clone → 拖动 evaluate（无副作用）→ PUT 落盘与回执入库、
heatmap 分视图哈希隔离、新增工位/流线双校验与草稿身份强制标记、草稿删除工位/流线闭环。
"""

from __future__ import annotations

import copy
import hashlib
import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from engine.parsers.case_loader import load_case
from engine.solvers.evaluator import evaluate_scenario
from web.api.deps import Settings, get_settings, scenario_with_layout
from web.api.main import app

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CASE_ID = "bm_mfg_wh_01"
BENCHMARK_CASE = PROJECT_ROOT / "cases" / "benchmarks" / CASE_ID
DRAFT_ID = "draft-01"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _benchmark_hashes() -> dict[str, str]:
    return {
        path.relative_to(BENCHMARK_CASE).as_posix(): _sha256(path)
        for path in sorted(BENCHMARK_CASE.rglob("*.json"))
    }


def _draft_layout_path(settings: Settings, scenario_id: str = DRAFT_ID) -> Path:
    return settings.workspaces_dir / CASE_ID / "scenarios" / scenario_id / "views" / "layout_2d.json"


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


def _clone(client: TestClient, new_id: str = DRAFT_ID, source: str = "s02_improved") -> dict[str, Any]:
    response = client.post(
        f"/api/cases/{CASE_ID}/scenarios/{source}/clone",
        json={"newScenarioId": new_id, "scenarioName": "接口测试草稿", "description": "pytest"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _moved_layout(layout: dict[str, Any], role_id: str = "role-asm-01", dx: float = 2.0) -> dict[str, Any]:
    draft = copy.deepcopy(layout)
    for placement in draft["placements"]:
        if placement["targetRef"]["id"] == role_id:
            placement["posX"] = float(placement["posX"]) + dx
            return draft
    raise AssertionError(f"情景中不存在工位 {role_id}")


# ---------------------------------------------------------------------------
# 1-4：健康检查、案例列表、案例详情、契约校验
# ---------------------------------------------------------------------------


def test_health_and_case_listing(client: TestClient) -> None:
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert health.json()["engineVersion"] == "0.1.0"
    assert health.json()["caseCount"] >= 1

    cases = client.get("/api/cases")
    assert cases.status_code == 200
    summary = next(item for item in cases.json() if item["caseId"] == CASE_ID)
    assert summary["source"] == "benchmark"
    assert summary["isReadOnly"] is True
    assert summary["hasWorkspace"] is False
    assert summary["scenarioCount"] == 3


def test_case_detail_and_validate(client: TestClient) -> None:
    detail = client.get(f"/api/cases/{CASE_ID}")
    assert detail.status_code == 200
    payload = detail.json()
    assert payload["caseMeta"]["caseId"] == CASE_ID
    assert "manufacturingRoles" in payload["anchors"]
    assert "assumptions" in payload["assumptions"]
    scenario_ids = {item["scenarioId"]: item for item in payload["scenarios"]}
    assert set(scenario_ids) == {"s01_baseline", "s02_improved", "s03_fault_injection"}
    assert all(item["isReadOnly"] is True for item in scenario_ids.values())
    assert scenario_ids["s02_improved"]["authorityStatus"] == "candidate_not_approved"

    validated = client.post(f"/api/cases/{CASE_ID}/validate")
    assert validated.status_code == 200
    assert validated.json()["valid"] is True
    assert validated.json()["issueCount"] == 0


# ---------------------------------------------------------------------------
# 5：情景读取与三情景黄金数值
# ---------------------------------------------------------------------------


def test_scenario_read_matches_golden_values(client: TestClient) -> None:
    s01 = client.get(f"/api/cases/{CASE_ID}/scenarios/s01_baseline")
    assert s01.status_code == 200
    body = s01.json()
    assert body["isReadOnly"] is True
    assert set(body["views"]) >= {"layout_2d", "heatmap_viz"}
    evaluation = body["evaluation"]
    metrics = evaluation["receipt"]["metrics"]
    assert metrics["tvdActualPr"] == pytest.approx(5840.0)
    assert metrics["aisleEffectivenessPrPct"] == pytest.approx(61.20176459250079)
    assert metrics["annualOpex"] == pytest.approx(103204.86111111112)
    assert len(evaluation["flows"]) == 13
    assert len(evaluation["edgeLoads"]) == 13
    assert len(evaluation["heatmapSummary"]) == 8

    door = next(edge for edge in evaluation["edgeLoads"] if edge["edgeId"] == "e-door")
    assert door["widthM"] == pytest.approx(1.8)
    assert door["totalTrips"] == pytest.approx(50.0)
    assert door["tripsByTransportMode"] == {"manual_cart": pytest.approx(50.0)}
    assert "forklift" not in door["tripsByTransportMode"]

    s02 = client.get(f"/api/cases/{CASE_ID}/scenarios/s02_improved").json()
    assert s02["evaluation"]["receipt"]["metrics"]["tvdActualPr"] == pytest.approx(3160.0)

    s03 = client.get(f"/api/cases/{CASE_ID}/scenarios/s03_fault_injection").json()
    unreachable = {item["flowRef"]["id"] for item in s03["evaluation"]["receipt"]["unreachableFlows"]}
    assert "flow-pr-07" in unreachable
    assert len(s03["evaluation"]["receipt"]["violations"]) == 3


# ---------------------------------------------------------------------------
# 只读基准防篡改
# ---------------------------------------------------------------------------


def test_readonly_benchmark_rejects_all_writes(client: TestClient) -> None:
    before = _benchmark_hashes()
    assert len(before) == 9

    attempts = [
        client.put(f"/api/cases/{CASE_ID}/scenarios/s01_baseline/views/layout_2d", json={"viewDomain": "layout_2d"}),
        client.put(
            f"/api/cases/{CASE_ID}/scenarios/s01_baseline/views/heatmap_viz",
            json={"viewDomain": "heatmap_viz"},
        ),
        client.post(
            f"/api/cases/{CASE_ID}/scenarios/s01_baseline/elements/station",
            json={"displayName": "越权工位", "spaceClass": "workstation", "posX": 20.0, "posY": 20.0},
        ),
        client.post(
            f"/api/cases/{CASE_ID}/scenarios/s01_baseline/elements/flow",
            json={
                "displayName": "越权流线",
                "flowType": "from_to_trip",
                "fromRoleId": "role-dock-in",
                "toRoleId": "role-wh-raw",
                "equipmentProfileId": "eqp-cart-manual",
                "tripCountPerPeriod": 2,
            },
        ),
    ]
    for response in attempts:
        assert response.status_code == 403
        assert response.json()["errorCode"] == "FORBIDDEN_READONLY_BENCHMARK"

    assert _benchmark_hashes() == before


# ---------------------------------------------------------------------------
# 7-9：克隆、草稿试算、视图保存
# ---------------------------------------------------------------------------


def test_clone_evaluate_put_persists_and_stores_receipt(client: TestClient, settings: Settings) -> None:
    cloned = _clone(client)
    assert cloned["authorityStatus"] == "candidate_not_approved"
    assert cloned["temporalGroup"] == "projected_suggestion"
    assert cloned["parentScenarioId"] == "s02_improved"
    assert cloned["isReadOnly"] is False

    listing = client.get("/api/cases").json()
    summary = next(item for item in listing if item["caseId"] == CASE_ID)
    assert summary["hasWorkspace"] is True
    assert summary["isReadOnly"] is False
    assert summary["scenarioCount"] == 4

    scenario = client.get(f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}").json()
    assert scenario["isReadOnly"] is False
    draft = _moved_layout(scenario["views"]["layout_2d"])

    layout_path = _draft_layout_path(settings)
    before_bytes = layout_path.read_bytes()
    assert client.get(f"/api/cases/{CASE_ID}/receipts").json() == []

    preview = client.post(
        f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}/evaluate",
        json={"layout2dDraft": draft, "subjectiveMode": "normalized", "changedRoleIds": ["role-asm-01"]},
    )
    assert preview.status_code == 200
    preview_body = preview.json()
    assert preview_body["isDraftPreview"] is True
    assert preview_body["changedRoleIds"] == ["role-asm-01"]
    assert "edgeLoads" in preview_body and "heatmapSummary" in preview_body
    # 无副作用：不写磁盘、不写 SQLite
    assert layout_path.read_bytes() == before_bytes
    assert client.get(f"/api/cases/{CASE_ID}/receipts").json() == []

    # 预览指标与阶段 1 引擎直接调用结果一致
    package = load_case(settings.workspaces_dir / CASE_ID)
    expected = evaluate_scenario(package, scenario_with_layout(package.scenario(DRAFT_ID), draft))
    assert preview_body["receipt"]["metrics"] == expected.receipt["metrics"]
    assert [flow["flowId"] for flow in preview_body["flows"]] == [flow.flow_id for flow in expected.flows]
    assert preview_body["edgeLoads"] == [edge.to_dict() for edge in expected.edge_loads]

    saved = client.put(f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}/views/layout_2d", json=draft)
    assert saved.status_code == 200
    saved_body = saved.json()
    assert saved_body["isReadOnly"] is False
    assert layout_path.read_bytes() != before_bytes
    # 预览哈希与落盘后哈希一致（同一序列化函数）
    assert (
        saved_body["inputHashes"]["layout2dViewSha256"]
        == preview_body["receipt"]["inputHashes"]["layout2dViewSha256"]
    )
    assert saved_body["evaluation"]["receipt"]["metrics"] == expected.receipt["metrics"]

    receipts = client.get(f"/api/cases/{CASE_ID}/receipts").json()
    assert len(receipts) == 1
    assert receipts[0]["scenario_id"] == DRAFT_ID
    receipt_id = receipts[0]["receipt_id"]
    single = client.get(f"/api/receipts/{receipt_id}")
    assert single.status_code == 200
    assert single.json()["receiptId"] == receipt_id
    assert single.json()["metrics"] == expected.receipt["metrics"]

    filtered = client.get(f"/api/cases/{CASE_ID}/receipts", params={"scenarioId": "s01_baseline"}).json()
    assert filtered == []


def test_layout_2d_contract_violations_return_422(client: TestClient, settings: Settings) -> None:
    _clone(client)
    layout_path = _draft_layout_path(settings)
    original = json.loads(layout_path.read_text(encoding="utf-8"))
    before_bytes = layout_path.read_bytes()

    with_unknown_field = {**original, "unexpectedTopLevelField": 1}
    response = client.put(f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}/views/layout_2d", json=with_unknown_field)
    assert response.status_code == 422
    assert response.json()["errorCode"] == "CONTRACT_VIOLATION"
    assert any(issue["code"] == "VIEW_FIELD_NOT_ALLOWED" for issue in response.json()["issues"])

    with_authority_leak = copy.deepcopy(original)
    with_authority_leak["placements"][0]["ratedSpeedMps"] = 1.2
    response = client.put(f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}/views/layout_2d", json=with_authority_leak)
    assert response.status_code == 422
    assert any(issue["code"] == "AUTHORITY_LEAK_TO_VIEW" for issue in response.json()["issues"])

    # 契约门禁未通过时磁盘保持原样
    assert layout_path.read_bytes() == before_bytes


def test_heatmap_put_only_changes_heatmap_hash(client: TestClient, settings: Settings) -> None:
    _clone(client, new_id="draft-heatmap")
    before = client.get(f"/api/cases/{CASE_ID}/scenarios/draft-heatmap").json()
    before_hashes = before["evaluation"]["receipt"]["inputHashes"]

    heatmap_path = settings.workspaces_dir / CASE_ID / "scenarios" / "draft-heatmap" / "views" / "heatmap_viz.json"
    heatmap = json.loads(heatmap_path.read_text(encoding="utf-8"))
    heatmap["colorPalettes"][0]["bins"][0]["fillColorHex"] = "#123456"

    response = client.put(f"/api/cases/{CASE_ID}/scenarios/draft-heatmap/views/heatmap_viz", json=heatmap)
    assert response.status_code == 200
    after_hashes = response.json()["inputHashes"]
    assert after_hashes["anchorSha256"] == before_hashes["anchorSha256"]
    assert after_hashes["layout2dViewSha256"] == before_hashes["layout2dViewSha256"]
    assert after_hashes["heatmapViewSha256"] != before_hashes["heatmapViewSha256"]

    after = client.get(f"/api/cases/{CASE_ID}/scenarios/draft-heatmap").json()
    assert after["evaluation"]["receipt"]["metrics"] == before["evaluation"]["receipt"]["metrics"]


# ---------------------------------------------------------------------------
# 13-14：草稿新增工位与流线（双校验 + 草稿身份强制）
# ---------------------------------------------------------------------------


def test_add_station_and_flow_elements(client: TestClient, settings: Settings) -> None:
    _clone(client)

    station = client.post(
        f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}/elements/station",
        json={"displayName": "试算缓存工位", "spaceClass": "buffer", "posX": 20.0, "posY": 20.0},
    )
    assert station.status_code == 200, station.text
    station_body = station.json()
    role_id = station_body["roleId"]
    assert role_id == "role-draft-01"
    role = next(
        item for item in station_body["anchors"]["manufacturingRoles"] if item["id"] == role_id
    )
    assert role["authorityStatus"] == "candidate_not_approved"
    assert role["temporalGroup"] == "projected_suggestion"
    assert role["spaceClass"] == "buffer"
    placement = next(
        item for item in station_body["layout_2d"]["placements"] if item["targetRef"]["id"] == role_id
    )
    assert placement["posX"] == pytest.approx(20.0)
    assert station_body["evaluation"]["receipt"]["scenarioId"] == DRAFT_ID

    anchors_path = settings.workspaces_dir / CASE_ID / "anchors.json"
    assert role_id in anchors_path.read_text(encoding="utf-8")

    flow = client.post(
        f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}/elements/flow",
        json={
            "displayName": "空托盘回收线",
            "flowType": "from_to_trip",
            "fromRoleId": "role-dock-out",
            "toRoleId": "role-wh-raw",
            "equipmentProfileId": "eqp-cart-manual",
            "tripCountPerPeriod": 4,
        },
    )
    assert flow.status_code == 200, flow.text
    flow_body = flow.json()
    flow_id = flow_body["flowId"]
    assert flow_id == "flow-draft-01"
    spec = next(
        item for item in flow_body["anchors"]["materialFlowSpecs"] if item["id"] == flow_id
    )
    assert spec["authorityStatus"] == "candidate_not_approved"
    assert spec["temporalGroup"] == "projected_suggestion"
    assert any(item["flowId"] == flow_id for item in flow_body["evaluation"]["flows"])

    # 类型必填项缺失由主锚点契约门禁拦截（422，磁盘不变）
    before_bytes = anchors_path.read_bytes()
    invalid = client.post(
        f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}/elements/flow",
        json={
            "displayName": "缺少车次的流线",
            "flowType": "from_to_trip",
            "fromRoleId": "role-dock-out",
            "toRoleId": "role-wh-raw",
            "equipmentProfileId": "eqp-cart-manual",
        },
    )
    assert invalid.status_code == 422
    assert invalid.json()["errorCode"] == "CONTRACT_VIOLATION"
    assert anchors_path.read_bytes() == before_bytes

    # 悬空引用显式拦截
    dangling = client.post(
        f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}/elements/flow",
        json={
            "displayName": "悬空端点流线",
            "flowType": "from_to_trip",
            "fromRoleId": "role-not-exist",
            "toRoleId": "role-wh-raw",
            "equipmentProfileId": "eqp-cart-manual",
            "tripCountPerPeriod": 1,
        },
    )
    assert dangling.status_code == 422
    assert any(issue["code"] == "DANGLING_ROLE_REF" for issue in dangling.json()["issues"])


# ---------------------------------------------------------------------------
# 10-12：对比、导出与错误信封
# ---------------------------------------------------------------------------


def test_compare_passthrough_and_persist(client: TestClient, settings: Settings) -> None:
    response = client.post(f"/api/cases/{CASE_ID}/compare", json={})
    assert response.status_code == 200
    payload = response.json()
    assert "rankingRule" in payload
    rows = {row["scenarioId"]: row for row in payload["scenarios"]}
    assert rows["s01_baseline"]["isEligibleForRanking"] is False
    assert rows["s01_baseline"]["compareRankPrPct"] is None
    assert rows["s02_improved"]["isEligibleForRanking"] is True
    assert rows["s02_improved"]["compareRankPrPct"] == pytest.approx(100.0)
    assert rows["s02_improved"]["paybackYears"] == pytest.approx(14.83261802575104)
    assert rows["s03_fault_injection"]["paybackYears"] is None
    assert rows["s03_fault_injection"]["deltaVsBaseline"]["annualOpexSaving"] is None
    assert rows["s02_improved"]["edgeLoads"]
    assert "deltaTotalIntensity" in rows["s02_improved"]["heatmapSummary"][0]

    subset = client.post(
        f"/api/cases/{CASE_ID}/compare",
        json={"scenarioIds": ["s01_baseline", "s02_improved"], "persistReport": True},
    )
    assert subset.status_code == 200
    assert len(subset.json()["scenarios"]) == 2
    with sqlite3.connect(settings.db_path) as connection:
        count = connection.execute("SELECT COUNT(*) FROM comparisons").fetchone()[0]
    assert count == 1


def test_export_html_report(client: TestClient) -> None:
    response = client.get(f"/api/cases/{CASE_ID}/export/html")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "attachment" in response.headers["content-disposition"]
    assert "多方案确定性计算对比报告" in response.text

    filtered = client.get(
        f"/api/cases/{CASE_ID}/export/html",
        params={"scenarioIds": "s01_baseline,s02_improved", "subjectiveMode": "normalized"},
    )
    assert filtered.status_code == 200
    assert "s03_fault_injection" not in filtered.text


def test_error_envelopes_and_path_guard(client: TestClient, settings: Settings) -> None:
    invalid_id = client.get("/api/cases/bm%20mfg")
    assert invalid_id.status_code == 400
    assert invalid_id.json()["errorCode"] == "INVALID_PATH_PARAM"

    too_long = client.get(f"/api/cases/{'a' * 65}")
    assert too_long.status_code == 400

    missing_case = client.get("/api/cases/does_not_exist")
    assert missing_case.status_code == 404
    assert missing_case.json()["errorCode"] == "CASE_NOT_FOUND"

    missing_scenario = client.get(f"/api/cases/{CASE_ID}/scenarios/nope")
    assert missing_scenario.status_code == 404
    assert missing_scenario.json()["errorCode"] == "SCENARIO_NOT_FOUND"

    missing_receipt = client.get("/api/receipts/rcpt-not-exist")
    assert missing_receipt.status_code == 404

    bad_mode = client.get(
        f"/api/cases/{CASE_ID}/scenarios/s01_baseline",
        params={"subjectiveMode": "nope"},
    )
    assert bad_mode.status_code == 400
    assert bad_mode.json()["errorCode"] == "INVALID_PARAMETER"

    traversal = client.post(
        f"/api/cases/{CASE_ID}/scenarios/s01_baseline/clone",
        json={"newScenarioId": "../evil", "scenarioName": "越权"},
    )
    assert traversal.status_code == 400
    assert not (settings.workspaces_dir.parent / "evil").exists()

    _clone(client)
    duplicate = client.post(
        f"/api/cases/{CASE_ID}/scenarios/s01_baseline/clone",
        json={"newScenarioId": DRAFT_ID, "scenarioName": "重复"},
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["errorCode"] == "SCENARIO_ALREADY_EXISTS"


def test_benchmark_json_hashes_unchanged_after_all_writes(client: TestClient) -> None:
    """所有写入用例跑完后，基准 9 份 JSON 的 SHA-256 仍与阶段 0/1 黄金表一致。"""
    hashes = _benchmark_hashes()
    assert len(hashes) == 9
    assert hashes["anchors.json"] == "6cdf741a854c6793a6651298a696922891752f4ee9eddc90d50030c27b603452"
    assert (
        hashes["scenarios/s01_baseline/views/layout_2d.json"]
        == "ec0651712dc4a84f11cf3b0cd7b1c3c8772528a8c85f78dd7014a2dc3f8034bb"
    )


# ---------------------------------------------------------------------------
# 15-16：草稿删除工位与流线（只读 403 / 锁定保护 / 双校验 / 回执入库）
# ---------------------------------------------------------------------------


def test_delete_elements_rejected_on_readonly_benchmark(client: TestClient) -> None:
    """只读基准的删除请求一律 403，且基准 9 份 JSON 的 SHA-256 不变。"""
    before = _benchmark_hashes()

    station = client.delete(
        f"/api/cases/{CASE_ID}/scenarios/s01_baseline/elements/station/role-cnc-01"
    )
    assert station.status_code == 403
    assert station.json()["errorCode"] == "FORBIDDEN_READONLY_BENCHMARK"

    flow = client.delete(
        f"/api/cases/{CASE_ID}/scenarios/s01_baseline/elements/flow/flow-pr-01"
    )
    assert flow.status_code == 403
    assert flow.json()["errorCode"] == "FORBIDDEN_READONLY_BENCHMARK"

    assert _benchmark_hashes() == before


def test_delete_station_and_flow_elements(client: TestClient, settings: Settings) -> None:
    _clone(client)
    benchmark_before = _benchmark_hashes()
    anchors_path = settings.workspaces_dir / CASE_ID / "anchors.json"
    layout_path = _draft_layout_path(settings)

    # 1) 无引用的草稿工位：放置与草稿主锚点一并清理
    station = client.post(
        f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}/elements/station",
        json={"displayName": "待删除缓存工位", "spaceClass": "buffer", "posX": 20.0, "posY": 20.0},
    )
    assert station.status_code == 200, station.text
    role_id = station.json()["roleId"]
    assert role_id in anchors_path.read_text(encoding="utf-8")

    removed = client.delete(
        f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}/elements/station/{role_id}"
    )
    assert removed.status_code == 200, removed.text
    body = removed.json()
    assert body["removedAnchor"] is True
    assert role_id not in {item["targetRef"]["id"] for item in body["layout_2d"]["placements"]}
    assert all(item["id"] != role_id for item in body["anchors"]["manufacturingRoles"])
    assert role_id not in anchors_path.read_text(encoding="utf-8")
    on_disk = json.loads(layout_path.read_text(encoding="utf-8"))
    assert all(item["targetRef"]["id"] != role_id for item in on_disk["placements"])
    assert body["evaluation"]["receipt"]["scenarioId"] == DRAFT_ID

    receipts = client.get(f"/api/cases/{CASE_ID}/receipts", params={"scenarioId": DRAFT_ID})
    assert receipts.status_code == 200
    assert len(receipts.json()) >= 1

    # 2) 仍被草稿流线引用的工位：只移除放置，主锚点保留，引用流线转为不可达断路
    station_b = client.post(
        f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}/elements/station",
        json={"displayName": "被引用工位", "spaceClass": "buffer", "posX": 22.0, "posY": 20.0},
    )
    assert station_b.status_code == 200, station_b.text
    role_b = station_b.json()["roleId"]

    flow = client.post(
        f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}/elements/flow",
        json={
            "displayName": "引用草稿工位的流线",
            "flowType": "from_to_trip",
            "fromRoleId": role_b,
            "toRoleId": "role-wh-raw",
            "equipmentProfileId": "eqp-cart-manual",
            "tripCountPerPeriod": 4,
        },
    )
    assert flow.status_code == 200, flow.text
    flow_id = flow.json()["flowId"]

    removed_b = client.delete(
        f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}/elements/station/{role_b}"
    )
    assert removed_b.status_code == 200, removed_b.text
    body_b = removed_b.json()
    assert body_b["removedAnchor"] is False
    assert any(item["id"] == role_b for item in body_b["anchors"]["manufacturingRoles"])
    flow_state = next(
        item for item in body_b["evaluation"]["flows"] if item["flowId"] == flow_id
    )
    assert flow_state["reachable"] is False
    assert flow_state["reasonCode"] == "NO_AISLE_ACCESS"

    # 3) 删除流线：主锚点清理并重算
    removed_flow = client.delete(
        f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}/elements/flow/{flow_id}"
    )
    assert removed_flow.status_code == 200, removed_flow.text
    body_f = removed_flow.json()
    assert all(item["id"] != flow_id for item in body_f["anchors"]["materialFlowSpecs"])
    assert all(item["flowId"] != flow_id for item in body_f["evaluation"]["flows"])
    assert flow_id not in anchors_path.read_text(encoding="utf-8")

    # 4) 被规范关系引用的既有流线：同步清理关系，避免 RELATION_ENDPOINT_MISSING
    removed_su = client.delete(
        f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}/elements/flow/flow-su-01"
    )
    assert removed_su.status_code == 200, removed_su.text
    body_su = removed_su.json()
    assert body_su["removedRelationIds"] == ["rel-005"]
    assert all(item["id"] != "flow-su-01" for item in body_su["anchors"]["materialFlowSpecs"])
    assert all(
        item["relationId"] != "rel-005" for item in body_su["anchors"]["canonicalRelations"]
    )

    # 5) 锁定工位保护与不存在元素
    locked = client.delete(
        f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}/elements/station/role-dock-in"
    )
    assert locked.status_code == 409
    assert locked.json()["errorCode"] == "ELEMENT_LOCKED"

    missing_role = client.delete(
        f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}/elements/station/role-not-exist"
    )
    assert missing_role.status_code == 404
    assert missing_role.json()["errorCode"] == "ELEMENT_NOT_FOUND"

    missing_flow = client.delete(
        f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}/elements/flow/flow-not-exist"
    )
    assert missing_flow.status_code == 404
    assert missing_flow.json()["errorCode"] == "ELEMENT_NOT_FOUND"

    # 6) 全部删除动作只写草稿工作区，基准哈希不变
    assert _benchmark_hashes() == benchmark_before
    assert len(benchmark_before) == 9
