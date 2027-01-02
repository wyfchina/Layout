"""阶段 2A/2B FastAPI 接口回归测试（TestClient + ``tmp_path`` 隔离工作区与 SQLite）。

覆盖范围：14 个接口正常通路、``bm_mfg_wh_01`` 三情景数值校验、只读基准 403 与基准 JSON
SHA-256 不变、契约写前 422 拦截、clone → 拖动 evaluate（无副作用）→ PUT 落盘与回执入库、
heatmap 分视图哈希隔离、新增工位/流线双校验与草稿身份强制标记、草稿删除工位/流线闭环；
阶段 3A 追加：寻优任务生命周期与候选采纳、敏感性/拥堵无副作用推演、治理审查签认与过期、
导出报告的治理门控提示与签认附录；阶段 4C-1 追加：#38 DXF 矢量直读导入（全状态码分支）、
#39 导入资产读取（白名单 + 越界校验）、#40 映射配置列表与 #35 的 ``dxfImport`` 能力字段；
阶段 6A-1 追加：#47 真实物流双口径核算、#48 计划实际偏差诊断、#49 中文台账模板下载、
#50 Simio 标准包导出、#51 两阶段写回与 #10 ``simioByScenario`` / ``isStale`` 兼容扩展。
"""

from __future__ import annotations

import copy
import hashlib
import io
import json
import sqlite3
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from PIL import Image

from engine.exporters.dxf_exporter import DxfExportError
from engine.exporters.hexaly_excel_exporter import SHEET_DASHBOARD, SHEET_NAMES
from engine.exporters.template_exporter import SHEET_FLOWS, export_template_bytes
from engine.parsers.case_loader import load_case
from engine.solvers.evaluator import evaluate_scenario
from engine.storage.sqlite_store import LayoutStore
from web.api.deps import Settings, get_settings, scenario_with_layout
from web.api.jobs import load_job_row, shutdown_job_managers
from web.api.main import app
from web.api.routers import dxf_export as dxf_export_router

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CASE_ID = "bm_mfg_wh_01"
BENCHMARK_CASE = PROJECT_ROOT / "cases" / "benchmarks" / CASE_ID
DRAFT_ID = "draft-01"
SOLVER_OPT_PATH = BENCHMARK_CASE / "scenarios" / "s02_improved" / "views" / "solver_opt.json"
TERMINAL_JOB_STATUSES = ("completed", "failed", "cancelled")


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


@pytest.fixture(autouse=True)
def _reset_job_managers() -> Iterator[None]:
    """每个用例结束后关闭后台寻优线程池，避免临时目录被占用。"""
    yield
    shutdown_job_managers(wait=True)


def _solver_opt() -> dict[str, Any]:
    return json.loads(SOLVER_OPT_PATH.read_text(encoding="utf-8"))


def _wait_for_job(client: TestClient, job_id: str, timeout_sec: float = 60.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_sec
    payload: dict[str, Any] = {}
    while time.monotonic() < deadline:
        response = client.get(f"/api/jobs/{job_id}")
        assert response.status_code == 200, response.text
        payload = response.json()
        if payload["status"] in TERMINAL_JOB_STATUSES:
            return payload
        time.sleep(0.05)
    raise AssertionError(f"寻优任务超时未结束：{payload}")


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
    s01 = client.get(
        f"/api/cases/{CASE_ID}/scenarios/s01_baseline",
        params={"flowScope": "legacy_all_sum"},
    )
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

    s02 = client.get(
        f"/api/cases/{CASE_ID}/scenarios/s02_improved",
        params={"flowScope": "legacy_all_sum"},
    ).json()
    assert s02["evaluation"]["receipt"]["metrics"]["tvdActualPr"] == pytest.approx(3160.0)

    s03 = client.get(
        f"/api/cases/{CASE_ID}/scenarios/s03_fault_injection",
        params={"flowScope": "legacy_all_sum"},
    ).json()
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
    response = client.post(
        f"/api/cases/{CASE_ID}/compare", json={"flowScope": "legacy_all_sum"}
    )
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
        json={
            "scenarioIds": ["s01_baseline", "s02_improved"],
            "persistReport": True,
            "flowScope": "legacy_all_sum",
        },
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


# ---------------------------------------------------------------------------
# 17-21：寻优参数视图、异步寻优任务、取消与候选采纳
# ---------------------------------------------------------------------------


def test_put_solver_opt_readonly_guard_and_contract(client: TestClient, settings: Settings) -> None:
    before = _benchmark_hashes()

    forbidden = client.put(
        f"/api/cases/{CASE_ID}/scenarios/s02_improved/views/solver_opt",
        json=_solver_opt(),
    )
    assert forbidden.status_code == 403
    assert forbidden.json()["errorCode"] == "FORBIDDEN_READONLY_BENCHMARK"
    assert _benchmark_hashes() == before

    _clone(client)
    view_path = settings.workspaces_dir / CASE_ID / "scenarios" / DRAFT_ID / "views" / "solver_opt.json"
    original_view = view_path.read_text(encoding="utf-8")

    invalid = client.put(
        f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}/views/solver_opt",
        json={**_solver_opt(), "unknownField": 1},
    )
    assert invalid.status_code == 422
    assert invalid.json()["errorCode"] == "CONTRACT_VIOLATION"
    assert view_path.read_text(encoding="utf-8") == original_view

    updated = {**_solver_opt(), "topN": 2}
    saved = client.put(
        f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}/views/solver_opt",
        json=updated,
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["viewDomain"] == "solver_opt"
    assert body["isReadOnly"] is False
    assert body["inputHashes"]["solverViewSha256"]
    assert json.loads(view_path.read_text(encoding="utf-8")) == updated


def test_optimize_requires_solver_opt_or_valid_override(client: TestClient) -> None:
    missing = client.post(f"/api/cases/{CASE_ID}/scenarios/s01_baseline/optimize", json={})
    assert missing.status_code == 422
    assert missing.json()["errorCode"] == "SOLVER_OPT_MISSING"

    invalid = client.post(
        f"/api/cases/{CASE_ID}/scenarios/s01_baseline/optimize",
        json={"solverOptOverride": {**_solver_opt(), "unknownField": 1}},
    )
    assert invalid.status_code == 422
    assert invalid.json()["errorCode"] == "CONTRACT_VIOLATION"

    unknown_field = client.post(
        f"/api/cases/{CASE_ID}/scenarios/s01_baseline/optimize",
        json={"solverOptOverride": _solver_opt(), "notAField": True},
    )
    assert unknown_field.status_code == 422


def test_optimize_job_lifecycle_and_adopt(client: TestClient, settings: Settings) -> None:
    benchmark_before = _benchmark_hashes()

    submitted = client.post(
        f"/api/cases/{CASE_ID}/scenarios/s01_baseline/optimize",
        json={"solverOptOverride": _solver_opt(), "physicalDistanceScope": "legacy_all_sum"},
    )
    assert submitted.status_code == 202, submitted.text
    accepted = submitted.json()
    assert accepted["status"] == "queued"
    assert accepted["solverMethod"] == "qap_cp_sat"
    job_id = accepted["jobId"]

    job = _wait_for_job(client, job_id)
    assert job["status"] == "completed", job["error"]
    assert job["progress"] == 1.0
    assert len(job["candidates"]) == 3
    best = job["candidates"][0]
    assert best["rank"] == 1
    assert best["metrics"]["tvdActualPr"] == pytest.approx(4218.725865914974, abs=1e-6)
    assert best["receipt"]["violations"] == []
    assert best["deltaVsBaseline"]["tvdActualPrPct"] < 0
    assert job["baseline"]["receiptId"].startswith("rcpt-")

    # 已完成任务取消为幂等操作
    cancelled = client.post(f"/api/jobs/{job_id}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "completed"

    adopted = client.post(
        f"/api/jobs/{job_id}/candidates/1/adopt",
        json={"newScenarioId": "opt-adopted-01", "scenarioName": "寻优候选 1"},
    )
    assert adopted.status_code == 201, adopted.text
    body = adopted.json()
    assert body["authorityStatus"] == "candidate_not_approved"
    assert body["temporalGroup"] == "projected_suggestion"
    assert body["dataOrigin"] == "simulation"
    assert body["parentScenarioId"] == "s01_baseline"
    assert body["jobId"] == job_id
    assert body["isReadOnly"] is False
    assert body["source"] == "workspace"
    assert body["evaluation"]["receipt"]["scenarioId"] == "opt-adopted-01"

    scenario_dir = settings.workspaces_dir / CASE_ID / "scenarios" / "opt-adopted-01"
    assert (scenario_dir / "views" / "layout_2d.json").exists()
    scenario_yaml = (scenario_dir / "scenario.yaml").read_text(encoding="utf-8")
    assert f"jobId: {job_id}" in scenario_yaml
    assert "parentScenarioId: s01_baseline" in scenario_yaml
    assert "authorityStatus: candidate_not_approved" in scenario_yaml

    detail = client.get(f"/api/cases/{CASE_ID}")
    adopted_summary = next(
        item for item in detail.json()["scenarios"] if item["scenarioId"] == "opt-adopted-01"
    )
    assert adopted_summary["isReadOnly"] is False
    assert adopted_summary["authorityStatus"] == "candidate_not_approved"

    duplicate = client.post(
        f"/api/jobs/{job_id}/candidates/1/adopt",
        json={"newScenarioId": "opt-adopted-01", "scenarioName": "重复采纳"},
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["errorCode"] == "SCENARIO_ALREADY_EXISTS"

    missing_rank = client.post(
        f"/api/jobs/{job_id}/candidates/9/adopt",
        json={"newScenarioId": "opt-adopted-09", "scenarioName": "不存在的候选"},
    )
    assert missing_rank.status_code == 404
    assert missing_rank.json()["errorCode"] == "CANDIDATE_NOT_FOUND"

    unknown_job = client.get("/api/jobs/job-not-exist")
    assert unknown_job.status_code == 404
    assert unknown_job.json()["errorCode"] == "JOB_NOT_FOUND"

    # 采纳只写工作区草稿，基准 9 份 JSON 零变化
    assert _benchmark_hashes() == benchmark_before


def test_optimize_cancel_queued_job(client: TestClient) -> None:
    submitted = client.post(
        f"/api/cases/{CASE_ID}/scenarios/s01_baseline/optimize",
        json={
            "solverOptOverride": {**_solver_opt(), "timeLimitSec": 1},
            "physicalDistanceScope": "legacy_all_sum",
        },
    )
    assert submitted.status_code == 202
    job_id = submitted.json()["jobId"]

    cancel = client.post(f"/api/jobs/{job_id}/cancel")
    assert cancel.status_code == 200
    assert cancel.json()["status"] in ("queued", "running", "cancelled")

    job = _wait_for_job(client, job_id)
    assert job["status"] in ("cancelled", "completed", "failed")


# ---------------------------------------------------------------------------
# 22-23：敏感性压测与高峰拥堵（无副作用）
# ---------------------------------------------------------------------------


def test_sensitivity_and_congestion_endpoints(client: TestClient) -> None:
    benchmark_before = _benchmark_hashes()

    sweep = client.post(
        f"/api/cases/{CASE_ID}/scenarios/s01_baseline/sensitivity",
        json={"mode": "volume_sweep", "multipliers": [1.0, 2.5], "flowScope": "legacy_all_sum"},
    )
    assert sweep.status_code == 200, sweep.text
    payload = sweep.json()
    assert payload["isHypothetical"] is True
    assert len(payload["rows"]) == 2
    assert len(payload["fleetStepChanges"]) == 1

    closure = client.post(
        f"/api/cases/{CASE_ID}/scenarios/s01_baseline/sensitivity",
        json={"mode": "edge_closure", "closedEdgeIds": ["e-door"], "flowScope": "legacy_all_sum"},
    )
    assert closure.status_code == 200, closure.text
    assert closure.json()["tvdActualDelta"]["total"] == pytest.approx(1200.0)
    assert closure.json()["newlyUnreachableFlows"] == []

    fleet = client.post(
        f"/api/cases/{CASE_ID}/scenarios/s01_baseline/sensitivity",
        json={
            "mode": "fleet_reduction",
            "fleetDelta": [{"equipmentId": "eqp-forklift-2t", "deltaQty": -2}],
            "flowScope": "legacy_all_sum",
        },
    )
    assert fleet.status_code == 200, fleet.text
    row = next(item for item in fleet.json()["rows"] if item["equipmentId"] == "eqp-forklift-2t")
    assert row["grade"] == "over"
    assert row["shortfallQty"] == 1

    empty = client.post(
        f"/api/cases/{CASE_ID}/scenarios/s01_baseline/sensitivity",
        json={"mode": "edge_closure"},
    )
    assert empty.status_code == 400
    assert empty.json()["errorCode"] == "INVALID_PARAMETER"

    unknown_mode = client.post(
        f"/api/cases/{CASE_ID}/scenarios/s01_baseline/sensitivity",
        json={"mode": "not-a-mode"},
    )
    assert unknown_mode.status_code == 422

    congestion = client.post(
        f"/api/cases/{CASE_ID}/scenarios/s02_improved/congestion",
        json={"flowScope": "legacy_all_sum"},
    )
    assert congestion.status_code == 200, congestion.text
    body = congestion.json()
    assert body["hasDesSim"] is False
    assert body["assumptions"]["isUnapprovedAssumption"] is True
    assert body["assumptions"]["capacitySource"] == "default_reference"
    assert body["summary"]["greenCount"] == 15

    assert _benchmark_hashes() == benchmark_before


# ---------------------------------------------------------------------------
# 24-26：治理审查、列表动态过期、逐条签认与导出附录
# ---------------------------------------------------------------------------


def test_governance_review_acknowledge_and_export(client: TestClient) -> None:
    benchmark_before = _benchmark_hashes()

    created = client.post(
        f"/api/cases/{CASE_ID}/scenarios/s02_improved/governance/review",
        json={"flowScope": "legacy_all_sum"},
    )
    assert created.status_code == 201, created.text
    review = created.json()
    review_id = review["reviewId"]
    assert review["reviewMode"] == "deterministic_only"
    assert review["llm"]["used"] is False
    assert review["gateStatus"] == "pending"
    mandatory = review["mandatoryFindingIds"]
    assert {
        "adv-premise-unapproved-capex",
        "adv-premise-avg-masks-peak",
        "adv-premise-handling-time-dominated",
        "adv-premise-incomplete-opex-or-mixed-traffic",
    } <= set(mandatory)

    listed = client.get(f"/api/cases/{CASE_ID}/scenarios/s02_improved/governance/reviews")
    assert listed.status_code == 200
    listing = listed.json()
    # 阶段 7A-1 迁移登记：currentHashes 由 3 键扩为 5 键（新增两个生效配置 / 需求覆盖摘要）
    assert set(listing["currentHashes"]) == {
        "anchorSha256",
        "assumptionsSha256",
        "layout2dViewSha256",
        "effectiveConfigSha256",
        "demandOverrideSha256",
    }
    assert len(listing["reviews"]) == 1
    assert listing["reviews"][0]["isStale"] is False
    assert listing["reviews"][0]["gateStatus"] == "pending"

    # 阶段 3B 新增只读接口 #27：按 reviewId 取回完整审查（签认台刷新后继续签认）
    fetched = client.get(f"/api/governance/reviews/{review_id}")
    assert fetched.status_code == 200, fetched.text
    full = fetched.json()
    assert full["reviewId"] == review_id
    assert full["isStale"] is False
    assert full["mandatoryFindingIds"] == mandatory
    assert set(full["modules"]) == {"knowledge", "diagnosis", "compliance", "adversarial"}
    assert full["modules"]["adversarial"]["findings"]

    missing_review = client.get("/api/governance/reviews/rev-not-exist")
    assert missing_review.status_code == 404
    assert missing_review.json()["errorCode"] == "GOVERNANCE_REVIEW_NOT_FOUND"

    unknown_review = client.post(
        "/api/governance/reviews/rev-not-exist/acknowledge",
        json={
            "findingId": mandatory[0],
            "action": "plan_fix",
            "rationale": "不存在",
            "signerName": "张三",
        },
    )
    assert unknown_review.status_code == 404
    assert unknown_review.json()["errorCode"] == "GOVERNANCE_REVIEW_NOT_FOUND"

    unknown_finding = client.post(
        f"/api/governance/reviews/{review_id}/acknowledge",
        json={
            "findingId": "adv-not-exist",
            "action": "plan_fix",
            "rationale": "不存在",
            "signerName": "张三",
        },
    )
    assert unknown_finding.status_code == 404
    assert unknown_finding.json()["errorCode"] == "FINDING_NOT_FOUND"

    bad_action = client.post(
        f"/api/governance/reviews/{review_id}/acknowledge",
        json={
            "findingId": mandatory[0],
            "action": "not-an-action",
            "rationale": "非法动作",
            "signerName": "张三",
        },
    )
    assert bad_action.status_code == 422

    for finding_id in mandatory:
        acknowledged = client.post(
            f"/api/governance/reviews/{review_id}/acknowledge",
            json={
                "findingId": finding_id,
                "action": "waive_with_evidence",
                "rationale": "已附工程部报价与安全评估依据。",
                "signerName": "李四",
            },
        )
        assert acknowledged.status_code == 200, acknowledged.text
    assert acknowledged.json()["gateStatus"] == "cleared"

    refreshed = client.get(f"/api/cases/{CASE_ID}/scenarios/s02_improved/governance/reviews")
    summary = refreshed.json()["reviews"][0]
    assert summary["gateStatus"] == "cleared"
    assert summary["acknowledgedCount"] == summary["mandatoryCount"]

    # 签认完成后按 reviewId 重新读取：签认记录随审查一并返回（刷新页面不丢签认）
    resumed = client.get(f"/api/governance/reviews/{review_id}")
    assert resumed.status_code == 200
    assert resumed.json()["gateStatus"] == "cleared"
    assert len(resumed.json()["acknowledgments"]) == len(mandatory)

    exported = client.get(
        f"/api/cases/{CASE_ID}/export/html", params={"flowScope": "legacy_all_sum"}
    )
    assert exported.status_code == 200
    html = exported.text
    assert "治理门控状态" in html
    assert "已完成必答门控签认" in html
    assert "治理质询与人工签认附录" in html
    assert "已附工程部报价与安全评估依据。" in html
    # 未发起审查的情景给出未签认提示
    assert "未完成必答门控签认" in html

    assert _benchmark_hashes() == benchmark_before


def test_governance_review_becomes_stale_after_layout_change(
    client: TestClient, settings: Settings
) -> None:
    _clone(client)
    created = client.post(
        f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}/governance/review",
        json={},
    )
    assert created.status_code == 201, created.text
    review = created.json()
    review_id = review["reviewId"]
    first_finding = review["mandatoryFindingIds"][0]

    detail = client.get(f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}")
    assert detail.status_code == 200
    moved = _moved_layout(detail.json()["views"]["layout_2d"])
    saved = client.put(
        f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}/views/layout_2d",
        json=moved,
    )
    assert saved.status_code == 200, saved.text

    listed = client.get(f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}/governance/reviews")
    assert listed.status_code == 200
    summary = listed.json()["reviews"][0]
    assert summary["isStale"] is True
    assert summary["gateStatus"] == "stale"

    stale_full = client.get(f"/api/governance/reviews/{review_id}")
    assert stale_full.status_code == 200
    assert stale_full.json()["isStale"] is True
    assert stale_full.json()["gateStatus"] == "stale"

    rejected = client.post(
        f"/api/governance/reviews/{review_id}/acknowledge",
        json={
            "findingId": first_finding,
            "action": "plan_fix",
            "rationale": "布局已变更后尝试补签。",
            "signerName": "张三",
        },
    )
    assert rejected.status_code == 409
    assert rejected.json()["errorCode"] == "REVIEW_STALE"

    exported = client.get(f"/api/cases/{CASE_ID}/export/html")
    assert exported.status_code == 200
    assert "布局已变更，历史签认已过期" in exported.text
    assert not (settings.workspaces_dir / CASE_ID / "scenarios" / "s02_improved").exists()


# ---------------------------------------------------------------------------
# 阶段 3 收口：并发请求下 SQLite 连接跨线程回归
# ---------------------------------------------------------------------------


def test_concurrent_reads_never_return_500(settings: Settings) -> None:
    """并发只读请求不得因 SQLite 连接跨线程使用而返回 500。

    ``get_store`` 是生成器依赖：连接在 ``run_in_threadpool(cm.__enter__)`` 的工作线程创建、
    端点函数在另一线程使用、``finally: store.close()`` 又在第三线程；未显式关闭
    ``check_same_thread`` 时并发请求会抛 ``sqlite3.ProgrammingError``。
    """
    app.dependency_overrides[get_settings] = lambda: settings
    paths = (
        f"/api/cases/{CASE_ID}/receipts",
        f"/api/cases/{CASE_ID}/scenarios/s02_improved/governance/reviews",
    )

    def _status(path: str) -> int:
        return concurrent_client.get(path).status_code

    try:
        # raise_server_exceptions=False：把未捕获异常转成 500 响应，便于按状态码断言
        with TestClient(app, raise_server_exceptions=False) as concurrent_client:
            with ThreadPoolExecutor(max_workers=8) as pool:
                statuses = list(pool.map(_status, [paths[index % 2] for index in range(32)]))
    finally:
        app.dependency_overrides.clear()

    assert statuses.count(500) == 0, f"出现 {statuses.count(500)} 次 500：{statuses}"
    assert set(statuses) == {200}, statuses


# ---------------------------------------------------------------------------
# 阶段 4A-1：新建案例 / Excel 模板与两阶段导入 / CDM_UNS 快照 / 底图 / 删除（#28–#34）
# ---------------------------------------------------------------------------

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
NEW_CASE_ID = "ws-4a1-01"


def _png_bytes(width: int = 64, height: int = 48, image_format: str = "PNG") -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), "white").save(buffer, format=image_format)
    return buffer.getvalue()


def _new_case_payload(case_id: str = NEW_CASE_ID, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "caseId": case_id,
        "caseName": "接口新建车间",
        "floorWidthM": 40.0,
        "floorLengthM": 24.0,
        "evaluationPeriod": "per_day",
        "periodWorkHours": 8.0,
        "periodsPerYear": 250,
        "targetUtilization": 0.85,
        "dataOrigin": "production",
    }
    payload.update(overrides)
    return payload


def _create_workspace_case(client: TestClient, case_id: str = NEW_CASE_ID) -> dict[str, Any]:
    response = client.post("/api/cases", json=_new_case_payload(case_id))
    assert response.status_code == 201, response.text
    return response.json()


def _broken_template() -> bytes:
    """把示例流线的起点工位改成不存在的名字，制造一条逐行中文报错。"""
    workbook = load_workbook(io.BytesIO(export_template_bytes(with_samples=True)))
    workbook[SHEET_FLOWS].cell(row=3, column=4, value="不存在的工位")
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _workspace_entries(settings: Settings) -> list[str]:
    """工作区目录可能尚未创建（dry-run 零写盘），统一按「空」处理。"""
    directory = settings.workspaces_dir
    return sorted(item.name for item in directory.iterdir()) if directory.is_dir() else []


def test_business_route_count_is_51() -> None:
    """阶段 6A-1 后业务接口为 51 条，含健康检查共 52 条。"""
    business = [
        route.path
        for route in app.routes
        if getattr(route, "path", "").startswith("/api") and route.path != "/api/health"
    ]
    assert len(business) == 51
    assert app.description.endswith("51 个 REST 接口，全部计算复用阶段 1 确定性引擎。")
    assert "/api/solvers/capabilities" in business
    assert "/api/cases/{case_id}/scenarios/{scenario_id}/export/hexaly-excel" in business
    assert "/api/cases/{case_id}/scenarios/{scenario_id}/import/hexaly-excel" in business
    assert "/api/cases/{case_id}/scenarios/{scenario_id}/import/dxf" in business
    assert "/api/cases/{case_id}/assets/dxf/{filename}" in business
    assert "/api/cases/{case_id}/import/dxf/mappings" in business
    # #44/#45/#46：阶段 5B-1 新增三条路由
    assert "/api/cases/{case_id}/scenarios/{scenario_id}/solver/generate-slots" in business
    assert "/api/cases/{case_id}/scenarios/{scenario_id}/feasibility-map" in business
    assert "/api/cases/{case_id}/scenarios/{scenario_id}/optimize/pareto" in business
    # #47–#51：阶段 6A-1 新增五条路由
    assert "/api/cases/{case_id}/scenarios/{scenario_id}/logistics/realistic" in business
    assert "/api/cases/{case_id}/scenarios/{scenario_id}/logistics/actual-compare" in business
    assert "/api/cases/{case_id}/logistics/actual-template" in business
    assert "/api/cases/{case_id}/scenarios/{scenario_id}/export/simio" in business
    assert "/api/cases/{case_id}/scenarios/{scenario_id}/import/simio" in business
    # #41：情景级 DELETE 与既有 GET 同路径不同方法，需按 methods 断言
    delete_scenario = [
        route
        for route in app.routes
        if getattr(route, "path", "") == "/api/cases/{case_id}/scenarios/{scenario_id}"
        and "DELETE" in (getattr(route, "methods", None) or set())
    ]
    assert len(delete_scenario) == 1
    assert len([route for route in app.routes if getattr(route, "path", "").startswith("/api")]) == 52


def test_stage5a1_dxf_export_and_from_to_routes(client: TestClient, settings: Settings) -> None:
    capabilities = client.get("/api/solvers/capabilities")
    assert capabilities.status_code == 200
    assert "dxfExport" in capabilities.json()
    exported = client.post(f"/api/cases/{CASE_ID}/scenarios/s02_improved/export/dxf", json={"includeLayers": ["LAYOUT-BUILDING"]})
    assert exported.status_code == 200, exported.text
    assert exported.headers["content-type"].startswith("application/dxf")
    assert b"LAYOUT-BUILDING" in exported.content
    assert not settings.db_path.exists()
    invalid_layer = client.post(f"/api/cases/{CASE_ID}/scenarios/s02_improved/export/dxf", json={"includeLayers": ["UNSAFE-LAYER"]})
    assert invalid_layer.status_code == 422
    missing = client.post(f"/api/cases/{CASE_ID}/scenarios/no-such-scenario/export/dxf", json={})
    assert missing.status_code == 404
    readonly = client.put(f"/api/cases/{CASE_ID}/scenarios/s02_improved/elements/from-to-matrix", json={"defaultEquipmentId": "eqp-forklift-2t", "cells": []})
    assert readonly.status_code == 403
    _clone(client)
    review = client.post(
        f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}/governance/review",
        json={"flowScope": "legacy_all_sum"},
    )
    assert review.status_code == 201
    payload = review.json()
    for finding in payload["mandatoryFindingIds"]:
        ack = client.post(
            f"/api/governance/reviews/{payload['reviewId']}/acknowledge",
            json={"findingId": finding, "action": "accepted_risk", "rationale": "仅供隔离测试验证签认失效", "signerName": "测试员"},
        )
        assert ack.status_code == 200
    url = f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}/export/dxf"
    assert "治理门控：已签认放行" in client.post(
        url, json={"preset": "relocation", "flowScope": "legacy_all_sum"}
    ).content.decode()
    db_before = settings.db_path.read_bytes()
    anchors_path = settings.workspaces_dir / CASE_ID / "anchors.json"
    before = anchors_path.read_bytes()
    request = {"dryRun": True, "defaultEquipmentId": "eqp-forklift-2t", "cells": [{"fromRoleId": "role-asm-01", "toRoleId": "role-qa-01", "tripCountPerPeriod": 3}]}
    preview = client.put(f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}/elements/from-to-matrix", json=request)
    assert preview.status_code == 200 and preview.json()["valid"] is True
    assert anchors_path.read_bytes() == before and settings.db_path.read_bytes() == db_before
    request["dryRun"] = False
    saved = client.put(f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}/elements/from-to-matrix", json=request)
    assert saved.status_code == 200 and saved.json()["summary"]["created"] == 1
    assert isinstance(saved.json()["issues"], list)
    assert anchors_path.read_bytes() != before
    reviews = client.get(f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}/governance/reviews").json()["reviews"]
    assert reviews[0]["gateStatus"] == "stale"
    assert "治理门控：已过期" in client.post(
        url, json={"flowScope": "legacy_all_sum"}
    ).content.decode()
    invalid = {"dryRun": False, "defaultEquipmentId": "eqp-forklift-2t", "cells": [{"fromRoleId": "missing-role", "toRoleId": "role-qa-01", "tripCountPerPeriod": -1}]}
    current = anchors_path.read_bytes()
    rejected = client.put(f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}/elements/from-to-matrix", json=invalid)
    assert rejected.status_code == 422 and anchors_path.read_bytes() == current


def test_stage5a1_dxf_route_maps_missing_engine_to_503(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unavailable(*_args: Any, **_kwargs: Any) -> bytes:
        raise DxfExportError(
            "DXF_ENGINE_UNAVAILABLE",
            "本机未安装 DXF 解析依赖 ezdxf，请先安装可选依赖。",
            status_code=503,
        )

    monkeypatch.setattr(dxf_export_router, "export_dxf", unavailable)
    response = client.post(f"/api/cases/{CASE_ID}/scenarios/s02_improved/export/dxf", json={})
    assert response.status_code == 503
    assert response.json()["errorCode"] == "DXF_ENGINE_UNAVAILABLE"


def test_create_case_returns_business_summary(client: TestClient, settings: Settings) -> None:
    created = _create_workspace_case(client)

    assert created["caseId"] == NEW_CASE_ID
    assert created["source"] == "workspace"
    assert created["isReadOnly"] is False
    assert created["hasWorkspace"] is True
    assert created["scenarioIds"] == ["s01_baseline"]
    assert created["floorWidthM"] == 40.0
    assert created["evaluationPeriod"] == "per_day"
    assert "case.yaml" not in json.dumps(created)
    assert (settings.workspaces_dir / NEW_CASE_ID / "case.yaml").exists()

    listed = client.get(f"/api/cases/{NEW_CASE_ID}")
    assert listed.status_code == 200

    duplicate = client.post("/api/cases", json=_new_case_payload())
    assert duplicate.status_code == 409
    assert duplicate.json()["errorCode"] == "CASE_ALREADY_EXISTS"

    reserved = client.post("/api/cases", json=_new_case_payload(CASE_ID))
    assert reserved.status_code == 409
    assert reserved.json()["errorCode"] == "CASE_ALREADY_EXISTS"

    invalid_id = client.post("/api/cases", json=_new_case_payload("bad id!"))
    assert invalid_id.status_code == 400
    assert invalid_id.json()["errorCode"] == "INVALID_PATH_PARAM"

    extra_field = client.post("/api/cases", json={**_new_case_payload("ws-4a1-02"), "unknown": 1})
    assert extra_field.status_code == 422


def test_readonly_benchmark_rejects_new_write_paths(client: TestClient) -> None:
    before = _benchmark_hashes()

    upload = client.post(
        f"/api/cases/{CASE_ID}/assets/floorplan",
        files={"file": ("floor.png", _png_bytes(), "image/png")},
    )
    assert upload.status_code == 403
    assert upload.json()["errorCode"] == "FORBIDDEN_READONLY_BENCHMARK"

    deleted = client.delete(f"/api/cases/{CASE_ID}")
    assert deleted.status_code == 403
    assert deleted.json()["errorCode"] == "FORBIDDEN_READONLY_BENCHMARK"

    imported = client.post(
        "/api/cases/import/excel",
        files={"file": ("template.xlsx", export_template_bytes(), XLSX_MIME)},
        data={"dryRun": "true", "mode": "update_anchors", "targetCaseId": CASE_ID},
    )
    assert imported.status_code == 403
    assert imported.json()["errorCode"] == "FORBIDDEN_READONLY_BENCHMARK"

    assert _benchmark_hashes() == before


def test_excel_template_download(client: TestClient) -> None:
    response = client.get("/api/templates/excel")
    assert response.status_code == 200
    assert response.headers["content-type"] == XLSX_MIME
    assert response.headers["content-disposition"].startswith("attachment;")
    assert response.content[:2] == b"PK"

    empty = client.get("/api/templates/excel", params={"withSamples": "false"})
    assert empty.status_code == 200
    workbook = load_workbook(io.BytesIO(empty.content))
    assert all(workbook[name].max_row == 2 for name in workbook.sheetnames if not name.startswith("_"))


def test_excel_import_dry_run_then_commit(client: TestClient, settings: Settings) -> None:
    template = export_template_bytes(with_samples=True)

    precheck = client.post(
        "/api/cases/import/excel",
        files={"file": ("template.xlsx", template, XLSX_MIME)},
        data={"dryRun": "true"},
    )
    assert precheck.status_code == 200, precheck.text
    body = precheck.json()
    assert body["valid"] is True
    assert body["dryRun"] is True
    assert body["summary"]["stagedRoleIds"] == ["role-qa-final"]
    assert body["preview"]["aisle"] == {"nodeCount": 4, "edgeCount": 4}
    assert _workspace_entries(settings) == []

    committed = client.post(
        "/api/cases/import/excel",
        files={"file": ("template.xlsx", template, XLSX_MIME)},
        data={"dryRun": "false"},
    )
    assert committed.status_code == 201, committed.text
    payload = committed.json()
    assert payload["receiptSummary"]["unreachableFlowCount"] == 0
    assert (settings.workspaces_dir / "demo-shop-01" / "case.yaml").exists()

    conflict = client.post(
        "/api/cases/import/excel",
        files={"file": ("template.xlsx", template, XLSX_MIME)},
        data={"dryRun": "false"},
    )
    assert conflict.status_code == 409
    assert conflict.json()["errorCode"] == "CASE_ALREADY_EXISTS"


def test_excel_import_guards_and_validation_failure(client: TestClient, settings: Settings) -> None:
    template = export_template_bytes(with_samples=True)

    approved = client.post(
        "/api/cases/import/excel",
        files={"file": ("template.xlsx", template, XLSX_MIME)},
        data={"dryRun": "true", "authorityStatusDefault": "approved"},
    )
    assert approved.status_code == 400
    assert approved.json()["errorCode"] == "INVALID_PARAMETER"

    wrong_ext = client.post(
        "/api/cases/import/excel",
        files={"file": ("template.csv", template, "text/csv")},
        data={"dryRun": "true"},
    )
    assert wrong_ext.status_code == 400
    assert wrong_ext.json()["errorCode"] == "INVALID_FILE"

    oversized = client.post(
        "/api/cases/import/excel",
        files={"file": ("big.xlsx", b"x" * (5 * 1024 * 1024 + 1), XLSX_MIME)},
        data={"dryRun": "true"},
    )
    assert oversized.status_code == 413
    assert oversized.json()["errorCode"] == "FILE_TOO_LARGE"

    failed = client.post(
        "/api/cases/import/excel",
        files={"file": ("broken.xlsx", _broken_template(), XLSX_MIME)},
        data={"dryRun": "false"},
    )
    assert failed.status_code == 422
    assert failed.json()["errorCode"] == "IMPORT_VALIDATION_FAILED"
    assert failed.json()["issues"]
    assert _workspace_entries(settings) == []


def test_cdm_uns_import_accepts_json_and_multipart(client: TestClient, settings: Settings) -> None:
    snapshot = {
        "snapshotId": "uns-api-01",
        "caseName": "UNS 接口车间",
        "floor": {"widthM": 40, "lengthM": 24},
        "equipment": [
            {
                "id": "EQ-API-01",
                "name": "收货月台",
                "class": "dock",
                "footprint": {"widthM": 6, "lengthM": 5},
                "position": {"x": 6, "y": 6},
            }
        ],
    }

    precheck = client.post("/api/cases/import/cdm-uns", json={"snapshot": snapshot, "dryRun": True})
    assert precheck.status_code == 200, precheck.text
    body = precheck.json()
    assert body["valid"] is True
    assert body["coverageReport"]["mappedCounts"]["manufacturingRoles"] == 1
    assert _workspace_entries(settings) == []

    inline = client.post("/api/cases/import/cdm-uns", json={**snapshot, "dryRun": True})
    assert inline.status_code == 200
    assert inline.json()["valid"] is True

    committed = client.post(
        "/api/cases/import/cdm-uns",
        files={"file": ("snapshot.json", json.dumps(snapshot).encode("utf-8"), "application/json")},
        data={"dryRun": "false"},
    )
    assert committed.status_code == 201, committed.text
    assert (settings.workspaces_dir / "uns-api-01" / "case.yaml").exists()

    conflict = client.post("/api/cases/import/cdm-uns", json={"snapshot": snapshot, "dryRun": False})
    assert conflict.status_code == 409
    assert conflict.json()["errorCode"] == "CASE_ALREADY_EXISTS"

    invalid = client.post("/api/cases/import/cdm-uns", content=b"not-json", headers={"content-type": "application/json"})
    assert invalid.status_code == 400
    assert invalid.json()["errorCode"] == "INVALID_SNAPSHOT"


def test_floorplan_upload_read_and_guards(client: TestClient, settings: Settings) -> None:
    _create_workspace_case(client)
    data = _png_bytes()

    uploaded = client.post(
        f"/api/cases/{NEW_CASE_ID}/assets/floorplan",
        files={"file": ("平面图.png", data, "image/png")},
    )
    assert uploaded.status_code == 201, uploaded.text
    asset = uploaded.json()
    assert asset["filename"].startswith("floorplan_") and asset["filename"].endswith(".png")
    assert asset["widthPx"] == 64 and asset["heightPx"] == 48
    assert asset["sizeBytes"] == len(data)
    assert asset["url"] == f"/api/cases/{NEW_CASE_ID}/assets/{asset['filename']}"
    assert (settings.workspaces_dir / NEW_CASE_ID / "assets" / asset["filename"]).read_bytes() == data

    fetched = client.get(asset["url"])
    assert fetched.status_code == 200
    assert fetched.headers["content-type"] == "image/png"
    assert fetched.content == data

    disguised = client.post(
        f"/api/cases/{NEW_CASE_ID}/assets/floorplan",
        files={"file": ("fake.png", b"not-an-image", "image/png")},
    )
    assert disguised.status_code == 400
    assert disguised.json()["errorCode"] == "INVALID_IMAGE"

    mismatched = client.post(
        f"/api/cases/{NEW_CASE_ID}/assets/floorplan",
        files={"file": ("mismatch.png", _png_bytes(image_format="JPEG"), "image/png")},
    )
    assert mismatched.status_code == 400
    assert mismatched.json()["errorCode"] == "INVALID_IMAGE"

    unsupported = client.post(
        f"/api/cases/{NEW_CASE_ID}/assets/floorplan",
        files={"file": ("floor.gif", b"GIF89a", "image/gif")},
    )
    assert unsupported.status_code == 400
    assert unsupported.json()["errorCode"] == "INVALID_IMAGE"

    oversized = client.post(
        f"/api/cases/{NEW_CASE_ID}/assets/floorplan",
        files={"file": ("big.png", b"x" * (10 * 1024 * 1024 + 1), "image/png")},
    )
    assert oversized.status_code == 413
    assert oversized.json()["errorCode"] == "FILE_TOO_LARGE"

    traversal = client.get(f"/api/cases/{NEW_CASE_ID}/assets/case.yaml")
    assert traversal.status_code == 400
    assert traversal.json()["errorCode"] == "INVALID_PATH_PARAM"

    illegal_name = client.get(f"/api/cases/{NEW_CASE_ID}/assets/floorplan_x.txt")
    assert illegal_name.status_code == 400
    assert illegal_name.json()["errorCode"] == "INVALID_PATH_PARAM"

    missing = client.get(f"/api/cases/{NEW_CASE_ID}/assets/floorplan_deadbeef.png")
    assert missing.status_code == 404
    assert missing.json()["errorCode"] == "ASSET_NOT_FOUND"


def test_delete_workspace_case_keeps_benchmark_untouched(client: TestClient, settings: Settings) -> None:
    before = _benchmark_hashes()
    _create_workspace_case(client)
    client.post(
        f"/api/cases/{NEW_CASE_ID}/assets/floorplan",
        files={"file": ("floor.png", _png_bytes(), "image/png")},
    )

    deleted = client.delete(f"/api/cases/{NEW_CASE_ID}")
    assert deleted.status_code == 200
    assert deleted.json() == {"caseId": NEW_CASE_ID, "deleted": True}
    assert not (settings.workspaces_dir / NEW_CASE_ID).exists()

    gone = client.get(f"/api/cases/{NEW_CASE_ID}")
    assert gone.status_code == 404

    again = client.delete(f"/api/cases/{NEW_CASE_ID}")
    assert again.status_code == 404
    assert again.json()["errorCode"] == "CASE_NOT_FOUND"

    hashes = _benchmark_hashes()
    assert hashes == before
    assert len(hashes) == 9
    assert hashes["anchors.json"] == "6cdf741a854c6793a6651298a696922891752f4ee9eddc90d50030c27b603452"


# ---------------------------------------------------------------------------
# 阶段 4C 补丁：#41 删除工作区草稿情景（级联清理 SQLite 记录 + 三道门禁）
# ---------------------------------------------------------------------------


def test_delete_workspace_scenario_purges_records_and_keeps_benchmark(
    client: TestClient, settings: Settings
) -> None:
    before = _benchmark_hashes()
    _clone(client)

    scenario = client.get(f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}").json()
    saved = client.put(
        f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}/views/layout_2d",
        json=_moved_layout(scenario["views"]["layout_2d"]),
    )
    assert saved.status_code == 200, saved.text
    review = client.post(f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}/governance/review", json={})
    assert review.status_code == 201, review.text

    scenario_dir = settings.workspaces_dir / CASE_ID / "scenarios" / DRAFT_ID
    assert scenario_dir.is_dir()
    assert client.get(f"/api/cases/{CASE_ID}/receipts").json()

    deleted = client.delete(f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}")
    assert deleted.status_code == 200, deleted.text
    body = deleted.json()
    assert body["caseId"] == CASE_ID
    assert body["scenarioId"] == DRAFT_ID
    assert body["deleted"] is True
    assert body["removedRecords"]["receipts"] >= 1
    assert body["removedRecords"]["governance_reviews"] == 1
    assert DRAFT_ID not in body["remainingScenarioIds"]
    assert "s01_baseline" in body["remainingScenarioIds"]
    # 工作区已无任何情景：空壳目录一并清理，案例回退为只读基准包
    assert body["workspaceCaseRemoved"] is True
    assert not (settings.workspaces_dir / CASE_ID).exists()

    # 磁盘目录与该情景的 SQLite 记录一并清理，避免同 ID 重建后串历史
    assert not scenario_dir.exists()
    assert client.get(f"/api/cases/{CASE_ID}/receipts").json() == []
    with sqlite3.connect(settings.db_path) as conn:
        for table in ("receipts", "solver_jobs", "governance_reviews"):
            count = conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE case_id = ? AND scenario_id = ?",
                (CASE_ID, DRAFT_ID),
            ).fetchone()[0]
            assert count == 0, table

    # 情景已不存在；同案例只读基准情景不受影响
    gone = client.get(f"/api/cases/{CASE_ID}/scenarios/{DRAFT_ID}")
    assert gone.status_code == 404
    assert gone.json()["errorCode"] == "SCENARIO_NOT_FOUND"
    assert client.get(f"/api/cases/{CASE_ID}/scenarios/s01_baseline").status_code == 200
    assert DRAFT_ID not in [
        item["scenarioId"] for item in client.get(f"/api/cases/{CASE_ID}").json()["scenarios"]
    ]

    assert _benchmark_hashes() == before


def test_delete_workspace_scenario_keeps_workspace_when_other_drafts_remain(
    client: TestClient, settings: Settings
) -> None:
    _clone(client, new_id="draft-keep")
    _clone(client, new_id="draft-drop")

    deleted = client.delete(f"/api/cases/{CASE_ID}/scenarios/draft-drop")
    assert deleted.status_code == 200, deleted.text
    body = deleted.json()
    assert body["workspaceCaseRemoved"] is False
    assert "draft-keep" in body["remainingScenarioIds"]
    assert not (settings.workspaces_dir / CASE_ID / "scenarios" / "draft-drop").exists()
    assert (settings.workspaces_dir / CASE_ID / "scenarios" / "draft-keep").is_dir()
    assert client.get(f"/api/cases/{CASE_ID}/scenarios/draft-keep").status_code == 200


def test_delete_scenario_guards_readonly_missing_last_and_busy(
    client: TestClient, settings: Settings
) -> None:
    before = _benchmark_hashes()

    readonly = client.delete(f"/api/cases/{CASE_ID}/scenarios/s01_baseline")
    assert readonly.status_code == 403
    assert readonly.json()["errorCode"] == "FORBIDDEN_READONLY_BENCHMARK"

    missing = client.delete(f"/api/cases/{CASE_ID}/scenarios/draft-not-exist")
    assert missing.status_code == 404
    assert missing.json()["errorCode"] == "SCENARIO_NOT_FOUND"

    # 自建案例只有一个情景：拒绝删除最后一个情景，目录保持原样
    _create_workspace_case(client)
    last = client.delete(f"/api/cases/{NEW_CASE_ID}/scenarios/s01_baseline")
    assert last.status_code == 409
    assert last.json()["errorCode"] == "LAST_SCENARIO_NOT_DELETABLE"
    assert (settings.workspaces_dir / NEW_CASE_ID / "scenarios" / "s01_baseline").is_dir()

    # 该情景仍有排队 / 运行中的寻优任务：拒绝删除
    _clone(client, new_id="draft-busy")
    store = LayoutStore(settings.db_path)
    try:
        store.save_job(
            {
                "jobId": "job-busy-01",
                "caseId": CASE_ID,
                "scenarioId": "draft-busy",
                "solverMethod": "qap_cp_sat",
                "status": "queued",
                "requestPayload": {},
                "createdAt": "2026-12-26T00:00:00+00:00",
                "updatedAt": "2026-12-26T00:00:00+00:00",
            }
        )
    finally:
        store.close()
    busy = client.delete(f"/api/cases/{CASE_ID}/scenarios/draft-busy")
    assert busy.status_code == 409
    assert busy.json()["errorCode"] == "SCENARIO_BUSY"
    assert (settings.workspaces_dir / CASE_ID / "scenarios" / "draft-busy").is_dir()

    assert _benchmark_hashes() == before


# ---------------------------------------------------------------------------
# 阶段 4B-1：接口 #35–#37（可选求解后端能力、Hexaly Excel 导出与回传）
# ---------------------------------------------------------------------------

#: 两基准的最优决策索引（工位内选项序号，1 起）
HEXALY_OPTIMAL_IDX = {"role-cnc-02": 3, "role-wash-01": 1, "role-asm-01": 5}


def _set_hexaly_decisions(payload: bytes, values: dict[str, int]) -> bytes:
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


def test_solver_capabilities_endpoint(client: TestClient) -> None:
    response = client.get("/api/solvers/capabilities")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["cpSat"]["available"] is True
    assert body["localSearch"]["available"] is True
    assert body["hexalyExcelExport"]["available"] is True
    assert set(body["gurobi"]) == {"available", "version", "reason"}
    assert isinstance(body["gurobi"]["available"], bool)


def test_hexaly_export_endpoint_streams_workbook(client: TestClient) -> None:
    before = _benchmark_hashes()

    missing = client.post(f"/api/cases/{CASE_ID}/scenarios/s01_baseline/export/hexaly-excel")
    assert missing.status_code == 422
    assert missing.json()["errorCode"] == "SOLVER_OPT_MISSING"

    exported = client.post(
        f"/api/cases/{CASE_ID}/scenarios/s01_baseline/export/hexaly-excel",
        json={
            "solverOptOverride": _solver_opt(),
            "timeLimitSec": 90,
            "maxNoImproveSec": 45,
            "physicalDistanceScope": "legacy_all_sum",
        },
    )
    assert exported.status_code == 200, exported.text
    assert exported.headers["content-type"].startswith(XLSX_MIME)
    assert exported.headers["content-disposition"].startswith("attachment;")
    assert exported.content[:2] == b"PK"
    workbook = load_workbook(io.BytesIO(exported.content))
    assert workbook.sheetnames == list(SHEET_NAMES)

    invalid = client.post(
        f"/api/cases/{CASE_ID}/scenarios/s01_baseline/export/hexaly-excel",
        json={"solverOptOverride": {**_solver_opt(), "unknownField": 1}},
    )
    assert invalid.status_code == 422
    assert invalid.json()["errorCode"] == "CONTRACT_VIOLATION"

    # 零写盘：只读基准指纹不变
    assert _benchmark_hashes() == before


def test_hexaly_import_endpoint_roundtrip_and_guards(
    client: TestClient, settings: Settings
) -> None:
    before = _benchmark_hashes()
    import_url = f"/api/cases/{CASE_ID}/scenarios/s02_improved/import/hexaly-excel"

    exported = client.post(
        f"/api/cases/{CASE_ID}/scenarios/s02_improved/export/hexaly-excel",
        json={"physicalDistanceScope": "legacy_all_sum"},
    )
    assert exported.status_code == 200, exported.text
    solved = _set_hexaly_decisions(exported.content, HEXALY_OPTIMAL_IDX)

    dry = client.post(
        import_url,
        files={"file": ("solved.xlsx", solved, XLSX_MIME)},
        data={"dryRun": "true", "physicalDistanceScope": "legacy_all_sum"},
    )
    assert dry.status_code == 200, dry.text
    body = dry.json()
    assert body["dryRun"] is True
    assert body["readPath"] == "decision_cells"
    assert body["warnings"] == []
    assert body["metrics"]["tvdActualPr"] == pytest.approx(3160.0, abs=1e-6)
    assert not (settings.workspaces_dir / CASE_ID).exists()

    bad_extension = client.post(
        import_url,
        files={"file": ("solved.xlsm", solved, XLSX_MIME)},
        data={"dryRun": "true", "physicalDistanceScope": "legacy_all_sum"},
    )
    assert bad_extension.status_code == 400
    assert bad_extension.json()["errorCode"] == "INVALID_EXTENSION"

    oversize = client.post(
        import_url,
        files={"file": ("huge.xlsx", b"x" * (10 * 1024 * 1024 + 1), XLSX_MIME)},
        data={"dryRun": "true", "physicalDistanceScope": "legacy_all_sum"},
    )
    assert oversize.status_code == 413
    assert oversize.json()["errorCode"] == "FILE_TOO_LARGE"

    invalid_option = client.post(
        import_url,
        files={
            "file": (
                "invalid.xlsx",
                _set_hexaly_decisions(exported.content, {**HEXALY_OPTIMAL_IDX, "role-asm-01": 99}),
                XLSX_MIME,
            )
        },
        data={"dryRun": "true", "physicalDistanceScope": "legacy_all_sum"},
    )
    assert invalid_option.status_code == 422
    assert invalid_option.json()["errorCode"] == "OPTION_INDEX_INVALID"

    missing_solver_opt = client.post(
        f"/api/cases/{CASE_ID}/scenarios/s01_baseline/import/hexaly-excel",
        files={"file": ("solved.xlsx", solved, XLSX_MIME)},
        data={"dryRun": "true", "physicalDistanceScope": "legacy_all_sum"},
    )
    assert missing_solver_opt.status_code == 422
    assert missing_solver_opt.json()["errorCode"] == "SOLVER_OPT_MISSING"

    committed = client.post(
        import_url,
        files={"file": ("solved.xlsx", solved, XLSX_MIME)},
        data={
            "dryRun": "false",
            "newScenarioId": "hexaly-api-01",
            "scenarioName": "回传草稿",
            "physicalDistanceScope": "legacy_all_sum",
        },
    )
    assert committed.status_code == 201, committed.text
    created = committed.json()
    assert created["newScenarioId"] == "hexaly-api-01"
    assert created["authorityStatus"] == "candidate_not_approved"
    assert created["temporalGroup"] == "projected_suggestion"
    assert created["dataOrigin"] == "simulation"
    assert created["importSource"] == "hexaly_excel"
    assert (
        settings.workspaces_dir / CASE_ID / "scenarios" / "hexaly-api-01" / "views" / "layout_2d.json"
    ).exists()

    duplicate = client.post(
        import_url,
        files={"file": ("solved.xlsx", solved, XLSX_MIME)},
        data={
            "dryRun": "false",
            "newScenarioId": "hexaly-api-01",
            "physicalDistanceScope": "legacy_all_sum",
        },
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["errorCode"] == "SCENARIO_ALREADY_EXISTS"

    # 只读基准零变动
    assert _benchmark_hashes() == before


def test_optimize_accepts_mip_backend_options(client: TestClient, settings: Settings) -> None:
    submitted = client.post(
        f"/api/cases/{CASE_ID}/scenarios/s02_improved/optimize",
        json={"mipBackend": "gurobi", "gurobiThreads": 2, "physicalDistanceScope": "legacy_all_sum"},
    )
    assert submitted.status_code == 202, submitted.text
    job_id = submitted.json()["jobId"]
    job = _wait_for_job(client, job_id)
    assert job["status"] == "completed"
    # 任务行必须如实记录后端选择（接口响应按业务视角脱敏，不暴露请求载荷）
    row = load_job_row(settings.db_path, job_id)
    assert row is not None
    assert row["requestPayload"]["mipBackend"] == "gurobi"
    assert row["requestPayload"]["gurobiThreads"] == 2

    invalid_backend = client.post(
        f"/api/cases/{CASE_ID}/scenarios/s02_improved/optimize",
        json={"mipBackend": "cplex"},
    )
    assert invalid_backend.status_code == 422

    out_of_range = client.post(
        f"/api/cases/{CASE_ID}/scenarios/s02_improved/optimize",
        json={"gurobiThreads": 999},
    )
    assert out_of_range.status_code == 422


def test_hexaly_import_accepts_solver_opt_override_for_scenario_without_view(
    client: TestClient, settings: Settings
) -> None:
    """基准 s01 没有 ``views/solver_opt.json``，须靠 ``solverOptOverride`` 才能回传。"""
    before = _benchmark_hashes()
    import_url = f"/api/cases/{CASE_ID}/scenarios/s01_baseline/import/hexaly-excel"

    exported = client.post(
        f"/api/cases/{CASE_ID}/scenarios/s01_baseline/export/hexaly-excel",
        json={"solverOptOverride": _solver_opt(), "physicalDistanceScope": "legacy_all_sum"},
    )
    assert exported.status_code == 200, exported.text
    solved = _set_hexaly_decisions(exported.content, HEXALY_OPTIMAL_IDX)
    override = json.dumps(_solver_opt(), ensure_ascii=False)

    dry = client.post(
        import_url,
        files={"file": ("solved.xlsx", solved, XLSX_MIME)},
        data={
            "dryRun": "true",
            "solverOptOverride": override,
            "physicalDistanceScope": "legacy_all_sum",
        },
    )
    assert dry.status_code == 200, dry.text
    body = dry.json()
    assert body["readPath"] == "decision_cells"
    assert body["warnings"] == []
    assert body["metrics"]["tvdActualPr"] == pytest.approx(4218.725865914974, abs=1e-6)
    assert not (settings.workspaces_dir / CASE_ID).exists()

    committed = client.post(
        import_url,
        files={"file": ("solved.xlsx", solved, XLSX_MIME)},
        data={
            "dryRun": "false",
            "newScenarioId": "hexaly-api-s01",
            "scenarioName": "s01 回传草稿",
            "solverOptOverride": override,
            "physicalDistanceScope": "legacy_all_sum",
        },
    )
    assert committed.status_code == 201, committed.text
    created = committed.json()
    assert created["newScenarioId"] == "hexaly-api-s01"
    assert created["authorityStatus"] == "candidate_not_approved"
    assert created["parentScenarioId"] == "s01_baseline"
    assert (
        settings.workspaces_dir / CASE_ID / "scenarios" / "hexaly-api-s01" / "views" / "layout_2d.json"
    ).exists()

    malformed = client.post(
        import_url,
        files={"file": ("solved.xlsx", solved, XLSX_MIME)},
        data={"dryRun": "true", "solverOptOverride": "{不是 JSON"},
    )
    assert malformed.status_code == 400
    assert malformed.json()["errorCode"] == "INVALID_PARAMETER"

    not_object = client.post(
        import_url,
        files={"file": ("solved.xlsx", solved, XLSX_MIME)},
        data={"dryRun": "true", "solverOptOverride": "[1, 2, 3]"},
    )
    assert not_object.status_code == 400
    assert not_object.json()["errorCode"] == "INVALID_PARAMETER"

    invalid_contract = client.post(
        import_url,
        files={"file": ("solved.xlsx", solved, XLSX_MIME)},
        data={
            "dryRun": "true",
            "solverOptOverride": json.dumps({**_solver_opt(), "unknownField": 1}, ensure_ascii=False),
        },
    )
    assert invalid_contract.status_code == 422
    assert invalid_contract.json()["errorCode"] == "CONTRACT_VIOLATION"

    # 只读基准零变动
    assert _benchmark_hashes() == before


# ---------------------------------------------------------------------------
# 阶段 4C-1：接口 #38–#40（DXF 矢量直读导入、导入资产读取、映射配置列表）
# ---------------------------------------------------------------------------

DXF_MIME = "application/dxf"
DXF_IMPORT_URL = f"/api/cases/{CASE_ID}/scenarios/s01_baseline/import/dxf"


def _dxf_payload() -> bytes:
    """内存生成 DXF 夹具（mm）：厂房 40×30 m、一面墙、一个圆柱、十字走廊、工位块与标注。"""
    ezdxf = pytest.importorskip("ezdxf", reason="DXF 接口测试需要 ezdxf>=1.3")
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 4
    msp = doc.modelspace()
    msp.add_lwpolyline([(0, 0), (40000, 0), (40000, 30000), (0, 30000)], close=True, dxfattribs={"layer": "FLOOR"})
    msp.add_lwpolyline([(5000, 5000), (9000, 5000), (9000, 9000), (5000, 9000)], close=True, dxfattribs={"layer": "WALL"})
    msp.add_circle((30000, 20000), 500, dxfattribs={"layer": "COLUMN"})
    msp.add_line((0, 15000), (40000, 15000), dxfattribs={"layer": "AISLE"})
    msp.add_line((20000, 0), (20000, 30000), dxfattribs={"layer": "AISLE"})
    msp.add_text("CNC-01", dxfattribs={"layer": "LABEL", "insert": (12000, 12000)})
    block = doc.blocks.new(name="STATION_A")
    block.add_circle((0, 0), 100)
    msp.add_blockref("STATION_A", (12000, 12000), dxfattribs={"layer": "STATION"})
    msp.add_line((0, 0), (100, 0), dxfattribs={"layer": "TITLEBLOCK"})
    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode("utf-8")


def _dxf_mapping() -> dict[str, Any]:
    return {
        "unit": "mm",
        "origin": {
            "label": "厂房西南角内墙交点",
            "dxfX": 0.0,
            "dxfY": 0.0,
            "worldX": 0.0,
            "worldY": 0.0,
            "rotationDeg": 0.0,
        },
        "layers": [
            {"layer": "FLOOR", "role": "floor_boundary"},
            {"layer": "WALL", "role": "obstacle", "obstacleType": "wall", "blocksRouting": True},
            {"layer": "COLUMN", "role": "obstacle", "obstacleType": "column", "blocksRouting": True},
            {
                "layer": "AISLE",
                "role": "aisle",
                "widthM": 3.0,
                "allowedModes": ["forklift", "agv"],
                "oneWay": False,
                "costMultiplier": 1.0,
            },
            {"layer": "STATION", "role": "station_hint"},
            {"layer": "LABEL", "role": "label_hint"},
            {"layer": "TITLEBLOCK", "role": "ignore"},
        ],
        "arcPolicy": "approximate",
        "mergePolicy": "replace_mapped",
        "renderFloorplanPng": False,
    }


def _dxf_mapping_form(**overrides: Any) -> str:
    mapping = _dxf_mapping()
    mapping.update(overrides)
    return json.dumps(mapping, ensure_ascii=False)


def test_solver_capabilities_reports_dxf_import(client: TestClient) -> None:
    response = client.get("/api/solvers/capabilities")
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body["dxfImport"]) == {"available", "version", "reason"}
    assert isinstance(body["dxfImport"]["available"], bool)
    if body["dxfImport"]["available"]:
        assert isinstance(body["dxfImport"]["version"], str)
        assert body["dxfImport"]["reason"] is None
    else:
        assert body["dxfImport"]["reason"] == "EZDXF_NOT_INSTALLED"


def test_dxf_import_layers_and_preview(client: TestClient, settings: Settings) -> None:
    before = _benchmark_hashes()
    payload = _dxf_payload()

    layers = client.post(
        DXF_IMPORT_URL,
        files={"file": ("plant.dxf", payload, DXF_MIME)},
        data={"dryRun": "true"},
    )
    assert layers.status_code == 200, layers.text
    body = layers.json()
    assert body["mode"] == "layers"
    assert body["valid"] is True
    assert body["insunits"] == 4
    assert body["insunitsName"] == "Millimeters"
    stats = {item["layer"]: item for item in body["layerStats"]}
    assert stats["AISLE"]["byType"] == {"LINE": 2}
    assert body["blockHints"][0]["blockName"] == "STATION_A"

    preview = client.post(
        DXF_IMPORT_URL,
        files={"file": ("plant.dxf", payload, DXF_MIME)},
        data={"dryRun": "true", "mapping": _dxf_mapping_form()},
    )
    assert preview.status_code == 200, preview.text
    preview_body = preview.json()
    assert preview_body["mode"] == "preview"
    assert preview_body["dryRun"] is True
    assert preview_body["valid"] is True
    assert preview_body["errorCount"] == 0
    assert preview_body["geometryPreview"]["splitIntersectionCount"] == 1
    assert preview_body["evaluationPreview"]["receipt"]
    assert preview_body["stationHints"][0]["label"] == "CNC-01"

    # 预检严格零写盘、只读基准零变动
    assert not (settings.workspaces_dir / CASE_ID).exists()
    assert _benchmark_hashes() == before


def test_dxf_import_error_branches(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    payload = _dxf_payload()

    dwg = client.post(
        DXF_IMPORT_URL,
        files={"file": ("plant.dwg", b"AC1032", "application/acad")},
        data={"dryRun": "true"},
    )
    assert dwg.status_code == 400
    assert dwg.json()["errorCode"] == "INVALID_FILE"
    assert "另存为" in dwg.json()["message"]

    malformed = client.post(
        DXF_IMPORT_URL,
        files={"file": ("plant.dxf", payload, DXF_MIME)},
        data={"dryRun": "true", "mapping": "{不是 JSON"},
    )
    assert malformed.status_code == 400
    assert malformed.json()["errorCode"] == "INVALID_PARAMETER"

    not_object = client.post(
        DXF_IMPORT_URL,
        files={"file": ("plant.dxf", payload, DXF_MIME)},
        data={"dryRun": "true", "mapping": "[1, 2, 3]"},
    )
    assert not_object.status_code == 400
    assert not_object.json()["errorCode"] == "INVALID_PARAMETER"

    oversize = client.post(
        DXF_IMPORT_URL,
        files={"file": ("huge.dxf", b"0" * (20 * 1024 * 1024 + 1), DXF_MIME)},
        data={"dryRun": "true"},
    )
    assert oversize.status_code == 413
    assert oversize.json()["errorCode"] == "FILE_TOO_LARGE"

    # 实体上限用模块常量打桩（真实生成 50,000+ 实体过重）
    from engine.parsers import dxf_importer as dxf_engine

    monkeypatch.setattr(dxf_engine, "MAX_MODELSPACE_ENTITIES", 2)
    too_many = client.post(
        DXF_IMPORT_URL,
        files={"file": ("plant.dxf", payload, DXF_MIME)},
        data={"dryRun": "true"},
    )
    assert too_many.status_code == 422
    assert too_many.json()["errorCode"] == "ENTITY_LIMIT_EXCEEDED"
    monkeypatch.undo()

    # 预检有 error 时落盘必须被拦（422）
    blocked = client.post(
        DXF_IMPORT_URL,
        files={"file": ("plant.dxf", payload, DXF_MIME)},
        data={
            "dryRun": "false",
            "newScenarioId": "dxf-api-blocked",
            "mapping": json.dumps(
                {
                    **_dxf_mapping(),
                    "layers": [{"layer": "WALL", "role": "obstacle", "blocksRouting": True}],
                },
                ensure_ascii=False,
            ),
        },
    )
    assert blocked.status_code == 422
    assert blocked.json()["errorCode"] == "IMPORT_VALIDATION_FAILED"
    assert blocked.json()["issues"]

    # 缺 ezdxf 时整条链路 503
    from web.api.routers import dxf_import as dxf_router

    monkeypatch.setattr(
        dxf_router,
        "probe_dxf",
        lambda: {"available": False, "version": None, "reason": "EZDXF_NOT_INSTALLED"},
    )
    unavailable = client.post(
        DXF_IMPORT_URL,
        files={"file": ("plant.dxf", payload, DXF_MIME)},
        data={"dryRun": "true"},
    )
    assert unavailable.status_code == 503
    assert unavailable.json()["errorCode"] == "DXF_ENGINE_UNAVAILABLE"


def test_dxf_import_commit_assets_and_mappings(client: TestClient, settings: Settings) -> None:
    before = _benchmark_hashes()
    payload = _dxf_payload()

    empty = client.get(f"/api/cases/{CASE_ID}/import/dxf/mappings")
    assert empty.status_code == 200
    assert empty.json()["mappings"] == []

    committed = client.post(
        DXF_IMPORT_URL,
        files={"file": ("plant.dxf", payload, DXF_MIME)},
        data={
            "dryRun": "false",
            "newScenarioId": "dxf-api-01",
            "scenarioName": "DXF 接口草稿",
            "mapping": _dxf_mapping_form(),
        },
    )
    assert committed.status_code == 201, committed.text
    created = committed.json()
    assert created["newScenarioId"] == "dxf-api-01"
    assert created["authorityStatus"] == "candidate_not_approved"
    assert created["temporalGroup"] == "projected_suggestion"
    assert created["importSource"] == "dxf"
    assert created["parentScenarioId"] == "s01_baseline"
    assert created["persistedEvaluation"]["receipt"]

    assets_dir = settings.workspaces_dir / CASE_ID / "assets"
    dxf_name = created["assetRefs"]["dxf"]
    mapping_name = created["assetRefs"]["mapping"]
    assert (assets_dir / dxf_name).is_file()
    assert (assets_dir / mapping_name).is_file()
    assert (
        settings.workspaces_dir / CASE_ID / "scenarios" / "dxf-api-01" / "views" / "layout_2d.json"
    ).exists()

    # #39 读回（媒体类型与字节一致）
    read_dxf = client.get(f"/api/cases/{CASE_ID}/assets/dxf/{dxf_name}")
    assert read_dxf.status_code == 200
    assert read_dxf.headers["content-type"].startswith(DXF_MIME)
    assert read_dxf.content == (assets_dir / dxf_name).read_bytes()

    read_mapping = client.get(f"/api/cases/{CASE_ID}/assets/dxf/{mapping_name}")
    assert read_mapping.status_code == 200
    assert read_mapping.headers["content-type"].startswith("application/json")
    assert read_mapping.json()["sourceDxfSha256"] == created["sourceDxfSha256"]
    assert read_mapping.json()["layerCount"] == 7

    # #39 非法文件名与越界一律 400，合法但缺失 404
    for illegal in ("case.yaml", "dxf_1234abcd.exe", "dxf_mapping_1234abcd.JSON", "..%5C..%5Ccase.yaml"):
        rejected = client.get(f"/api/cases/{CASE_ID}/assets/dxf/{illegal}")
        assert rejected.status_code == 400, illegal
        assert rejected.json()["errorCode"] == "INVALID_PATH_PARAM"
    missing = client.get(f"/api/cases/{CASE_ID}/assets/dxf/dxf_00000000.dxf")
    assert missing.status_code == 404
    assert missing.json()["errorCode"] == "ASSET_NOT_FOUND"

    # #40 列示已保存映射配置（含可复用的 mapping 原文，对齐设计 §7）
    listed = client.get(f"/api/cases/{CASE_ID}/import/dxf/mappings")
    assert listed.status_code == 200
    entries = listed.json()["mappings"]
    assert len(entries) == 1
    assert entries[0]["filename"] == mapping_name
    assert entries[0]["url"] == f"/api/cases/{CASE_ID}/assets/dxf/{mapping_name}"
    assert entries[0]["sourceDxfSha256"] == created["sourceDxfSha256"]
    assert entries[0]["layerCount"] == 7
    assert entries[0]["mapping"] == _dxf_mapping()

    # 重名 409
    duplicate = client.post(
        DXF_IMPORT_URL,
        files={"file": ("plant.dxf", payload, DXF_MIME)},
        data={"dryRun": "false", "newScenarioId": "dxf-api-01", "mapping": _dxf_mapping_form()},
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["errorCode"] == "SCENARIO_ALREADY_EXISTS"

    # 只读基准零变动
    assert _benchmark_hashes() == before


def test_dxf_import_rejects_benchmark_scenario_id(client: TestClient, settings: Settings) -> None:
    """``newScenarioId`` 与只读基准情景同名时必须 409，且工作区零新增文件。"""
    before = _benchmark_hashes()
    payload = _dxf_payload()

    response = client.post(
        DXF_IMPORT_URL,
        files={"file": ("plant.dxf", payload, DXF_MIME)},
        data={"dryRun": "false", "newScenarioId": "s01_baseline", "mapping": _dxf_mapping_form()},
    )
    assert response.status_code == 409, response.text
    assert response.json()["errorCode"] == "SCENARIO_ALREADY_EXISTS"

    # 冲突判定发生在任何写入之前：工作区目录整体不存在
    assert not (settings.workspaces_dir / CASE_ID).exists()
    assert _workspace_entries(settings) == []
    assert _benchmark_hashes() == before


# ---------------------------------------------------------------------------
# 阶段 5B-1：#44 自动候选槽位 / #45 可行域 / #46 预算 Pareto 与备选走廊
# ---------------------------------------------------------------------------

#: 5B-1 测试统一使用的可移动工位（与 s02 寻优参数一致）
MOVABLE_ROLE_IDS = ["role-cnc-02", "role-wash-01", "role-asm-01"]
#: 合法快捷走廊：中央窄门重载旁路（既有门边 e-door 仅允许手动/步行且限高 2.2 m）
LEGAL_CORRIDOR = {
    "corridorId": "corr-door-heavy",
    "label": "中央窄门重载旁路",
    "fromNode": {"nodeId": "n-door-l"},
    "toNode": {"nodeId": "n-door-r"},
    "widthM": 3.0,
    "costMultiplier": 1.0,
    "allowedModes": ["forklift", "agv", "manual_cart", "pedestrian"],
    "heightLimitM": 4.5,
    "constructionCost": 50000.0,
    "oneWay": False,
}
#: 穿越北隔墙的非法走廊
BLOCKED_CORRIDOR = {
    "corridorId": "corr-wall",
    "label": "穿墙走廊",
    "fromNode": {"x": 12.0, "y": 15.0},
    "toNode": {"x": 28.0, "y": 15.0},
    "widthM": 3.0,
    "costMultiplier": 1.0,
    "allowedModes": ["forklift"],
    "constructionCost": 10000.0,
}
#: 六条几何合法的走廊（用于触发 5 条上限）
SIX_CORRIDORS = [
    {
        "corridorId": f"corr-{index:02d}",
        "label": f"测试走廊 {index:02d}",
        "fromNode": {"nodeId": start},
        "toNode": {"nodeId": end},
        "widthM": 3.0,
        "costMultiplier": 1.0,
        "allowedModes": ["forklift", "agv", "manual_cart", "pedestrian"],
        "constructionCost": 10000.0,
    }
    for index, (start, end) in enumerate(
        [
            ("n-w-s", "n-w-m"),
            ("n-w-m", "n-door-l"),
            ("n-door-r", "n-e-m"),
            ("n-e-m", "n-qa-acc"),
            ("n-qa-acc", "n-e-e"),
            ("n-w-n", "n-m-n1"),
        ],
        start=1,
    )
]


#: 独立复审收尾：两段窄门旁路共用一个**新坐标端点**（带自定义中文标签「北通道东口」），
#: 合并时两段走廊按坐标复用同一新建节点，用于验证自定义标签覆盖默认「<走廊名>起点/终点」。
BYPASS_WEST_CORRIDOR = {
    "corridorId": "corr-bypass-west",
    "label": "窄门旁路西段",
    "fromNode": {"nodeId": "n-door-l"},
    "toNode": {"x": 20.0, "y": 9.5, "label": "北通道东口"},
    "widthM": 3.0,
    "costMultiplier": 1.0,
    "allowedModes": ["forklift", "agv", "manual_cart", "pedestrian"],
    "heightLimitM": 4.5,
    "constructionCost": 25000.0,
    "oneWay": False,
}
BYPASS_EAST_CORRIDOR = {
    "corridorId": "corr-bypass-east",
    "label": "窄门旁路东段",
    "fromNode": {"x": 20.0, "y": 9.5, "label": "北通道东口"},
    "toNode": {"nodeId": "n-door-r"},
    "widthM": 3.0,
    "costMultiplier": 1.0,
    "allowedModes": ["forklift", "agv", "manual_cart", "pedestrian"],
    "heightLimitM": 4.5,
    "constructionCost": 25000.0,
    "oneWay": False,
}


def _benchmark_layout(scenario_id: str) -> dict[str, Any]:
    path = BENCHMARK_CASE / "scenarios" / scenario_id / "views" / "layout_2d.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _job_count(settings: Settings) -> int:
    store = LayoutStore(settings.db_path)
    try:
        return len(store.list_jobs())
    finally:
        store.close()


def test_generate_slots_endpoint(client: TestClient, settings: Settings) -> None:
    """``#44`` 自动候选槽位：200 + 纯内存零写盘；非法入参 400/422。"""
    before = _benchmark_hashes()
    url = f"/api/cases/{CASE_ID}/scenarios/s01_baseline/solver/generate-slots"

    response = client.post(url, json={"movableRoleIds": MOVABLE_ROLE_IDS})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["caseId"] == CASE_ID
    assert body["scenarioId"] == "s01_baseline"
    slots = body["candidateSlots"]
    assert slots and len(slots) == body["stats"]["keptSlotCount"]
    assert [slot["slotId"] for slot in slots if slot["slotId"].startswith("slot-orig-")] == [
        "slot-orig-01",
        "slot-orig-02",
        "slot-orig-03",
    ]
    assert set(body["excludedReasons"]) == {
        "outOfBounds",
        "obstacleCollision",
        "fixedStationOverlap",
        "aisleOverlap",
        "hardGateDistance",
        "noAisleAccess",
        "deduped",
    }
    assert sum(body["excludedReasons"].values()) > 0

    # 传入合法草稿平面：结果与当前平面一致（同输入逐位一致）
    drafted = client.post(
        url,
        json={"movableRoleIds": MOVABLE_ROLE_IDS, "layout2dDraft": _benchmark_layout("s01_baseline")},
    )
    assert drafted.status_code == 200, drafted.text
    assert drafted.json() == body

    # 锁定工位：引擎层拒绝 → 400
    locked = client.post(url, json={"movableRoleIds": ["role-dock-in"]})
    assert locked.status_code == 400
    assert locked.json()["errorCode"] == "INVALID_PARAMETER"
    assert "锁定" in locked.json()["message"]

    # 越界步长 / 非法策略 / 空工位列表 / 未知字段：请求体契约 → 422
    for payload in (
        {"movableRoleIds": MOVABLE_ROLE_IDS, "stepM": 0.4},
        {"movableRoleIds": MOVABLE_ROLE_IDS, "maxSlots": 61},
        {"movableRoleIds": MOVABLE_ROLE_IDS, "strategies": ["random"]},
        {"movableRoleIds": []},
        {"movableRoleIds": MOVABLE_ROLE_IDS, "notAField": True},
    ):
        rejected = client.post(url, json=payload)
        assert rejected.status_code == 422, payload

    # 非法草稿平面：契约门禁 → 422 且零写盘
    broken = client.post(
        url, json={"movableRoleIds": MOVABLE_ROLE_IDS, "layout2dDraft": {"notAView": True}}
    )
    assert broken.status_code == 422
    assert broken.json()["errorCode"] == "CONTRACT_VIOLATION"

    assert not (settings.workspaces_dir / CASE_ID).exists()
    assert _benchmark_hashes() == before


def test_feasibility_map_endpoint(client: TestClient, settings: Settings) -> None:
    """``#45`` 单工位红黄绿可行域：200 + 三态齐备；工位不存在 404；非法草稿 422。"""
    before = _benchmark_hashes()
    url = f"/api/cases/{CASE_ID}/scenarios/s01_baseline/feasibility-map"

    response = client.post(url, json={"roleId": "role-cnc-02"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["caseId"] == CASE_ID
    assert body["scenarioId"] == "s01_baseline"
    assert body["roleId"] == "role-cnc-02"
    assert body["requestedGridStepM"] == 1.0
    assert body["effectiveGridStepM"] == 1.0
    assert body["cells"] and body["counts"]["total"] == len(body["cells"])
    assert body["counts"]["feasible"] > 0
    assert body["counts"]["warning"] > 0
    assert body["counts"]["infeasible"] > 0
    assert set(body["currentStatus"]) == {
        "posX",
        "posY",
        "rotationDeg",
        "status",
        "reasons",
        "reasonCodes",
    }
    assert body["elapsedMs"] > 0
    assert body["warnings"] == []

    missing = client.post(url, json={"roleId": "role-not-exist"})
    assert missing.status_code == 404
    assert missing.json()["errorCode"] == "ROLE_NOT_FOUND"

    broken = client.post(
        url, json={"roleId": "role-cnc-02", "layout2dDraft": {"notAView": True}}
    )
    assert broken.status_code == 422
    assert broken.json()["errorCode"] == "CONTRACT_VIOLATION"

    for payload in (
        {"roleId": "role-cnc-02", "gridStepM": 0.4},
        {"roleId": "role-cnc-02", "aisleClearanceM": -0.1},
        {"roleId": ""},
    ):
        rejected = client.post(url, json=payload)
        assert rejected.status_code == 422, payload

    assert not (settings.workspaces_dir / CASE_ID).exists()
    assert _benchmark_hashes() == before


def test_optimize_with_zero_relocation_budget(client: TestClient) -> None:
    """``#18`` 透传 ``maxRelocationBudget=0``：返回零搬迁原位解，未传参时行为不变。"""
    submitted = client.post(
        f"/api/cases/{CASE_ID}/scenarios/s02_improved/optimize",
        json={"maxRelocationBudget": 0, "physicalDistanceScope": "legacy_all_sum"},
    )
    assert submitted.status_code == 202, submitted.text
    job = _wait_for_job(client, submitted.json()["jobId"])
    assert job["status"] == "completed", job["error"]
    assert job["jobKind"] == "single"
    best = job["candidates"][0]
    assert best["metrics"]["tvdActualPr"] == pytest.approx(3160.0, abs=1e-6)
    assert all(item["isRelocated"] is False for item in best["assignment"])


def test_pareto_optimize_rejects_illegal_corridors_synchronously(
    client: TestClient, settings: Settings
) -> None:
    """``#46`` 走廊校验同步执行：穿墙 / 超 5 条直接 422，不入队、不污染 ``solver_jobs``。"""
    url = f"/api/cases/{CASE_ID}/scenarios/s02_improved/optimize/pareto"

    blocked = client.post(url, json={"candidateCorridors": [BLOCKED_CORRIDOR]})
    assert blocked.status_code == 422, blocked.text
    assert blocked.json()["errorCode"] == "CORRIDOR_VALIDATION_FAILED"
    blocked_codes = {item["code"] for item in blocked.json()["issues"]}
    assert "CORRIDOR_BLOCKED_BY_OBSTACLE" in blocked_codes
    assert all(item["path"].startswith("candidateCorridors") for item in blocked.json()["issues"])

    too_many = client.post(url, json={"candidateCorridors": SIX_CORRIDORS})
    assert too_many.status_code == 422, too_many.text
    assert "TOO_MANY_CANDIDATE_CORRIDORS" in {
        item["code"] for item in too_many.json()["issues"]
    }

    # 缺 solver_opt 的情景（基准 s01）必须 422 SOLVER_OPT_MISSING
    missing_opt = client.post(
        f"/api/cases/{CASE_ID}/scenarios/s01_baseline/optimize/pareto",
        json={"candidateCorridors": [LEGAL_CORRIDOR]},
    )
    assert missing_opt.status_code == 422
    assert missing_opt.json()["errorCode"] == "SOLVER_OPT_MISSING"

    # 非法档位 / 走廊条数上限：请求体契约 → 422
    for payload in (
        {"budgetLevels": [0.0] * 9},
        {"budgetLevels": [-1.0]},
        {"maxOpenCorridors": -1},
        {"candidateCorridors": [LEGAL_CORRIDOR], "notAField": True},
    ):
        rejected = client.post(url, json=payload)
        assert rejected.status_code == 422, payload

    assert _job_count(settings) == 0
    assert not (settings.workspaces_dir / CASE_ID).exists()


def test_pareto_optimize_lifecycle_and_adopt(client: TestClient, settings: Settings) -> None:
    """``#46`` → ``#19`` 轮询拿前沿与走廊汇总 → ``#21`` 采纳落盘（含新走廊节点与边）→ 重名 409。"""
    before = _benchmark_hashes()

    submitted = client.post(
        f"/api/cases/{CASE_ID}/scenarios/s02_improved/optimize/pareto",
        json={
            "budgetLevels": [0.0, 50000.0],
            "maxOpenCorridors": 1,
            "candidateCorridors": [LEGAL_CORRIDOR],
            "physicalDistanceScope": "legacy_all_sum",
        },
    )
    assert submitted.status_code == 202, submitted.text
    accepted = submitted.json()
    assert accepted["status"] == "queued"
    assert accepted["jobKind"] == "pareto"
    job_id = accepted["jobId"]

    job = _wait_for_job(client, job_id)
    assert job["status"] == "completed", job["error"]
    assert job["jobKind"] == "pareto"
    assert job["investmentIsUnapproved"] is True
    # 阶段 5A–6A 审计 P2-03：#19 必须透出 Pareto 扫描摘要字段（result 优先，request 回退）
    assert job["budgetLevels"] == [0.0, 50000.0]
    assert job["maxOpenCorridors"] == 1
    assert job["maxInvestment"] is not None and job["maxInvestment"] > 0
    assert job["paretoMetric"]

    frontier = job["paretoFrontier"]
    assert len(frontier) == 2
    assert [point["frontierRank"] for point in frontier] == [1, 2]
    assert frontier[0]["totalInvestment"] == 0.0
    assert frontier[0]["roleLabel"] == "现状零投入"
    assert frontier[0]["paybackYears"] is None
    assert len(job["allBudgetPoints"]) == 2

    summaries = job["corridorSummaries"]
    assert len(summaries) == 1
    assert summaries[0]["corridorId"] == "corr-door-heavy"
    assert summaries[0]["frontierCount"] == 1
    assert summaries[0]["minOpenBudget"] == pytest.approx(50000.0)

    # #19 复用：candidates 即前沿
    assert [item["rank"] for item in job["candidates"]] == [1, 2]
    corridor_candidate = job["candidates"][1]
    assert corridor_candidate["openedCorridors"][0]["corridorId"] == "corr-door-heavy"
    assert corridor_candidate["metrics"]["tvdActualPr"] == pytest.approx(2520.0, abs=1e-6)
    assert corridor_candidate["metrics"]["tvdActualPr"] < frontier[0]["metricValue"] - 1e-6

    adopted = client.post(
        f"/api/jobs/{job_id}/candidates/2/adopt",
        json={"newScenarioId": "pareto-adopted-01", "scenarioName": "Pareto 候选 2"},
    )
    assert adopted.status_code == 201, adopted.text
    body = adopted.json()
    assert body["authorityStatus"] == "candidate_not_approved"
    assert body["temporalGroup"] == "projected_suggestion"
    assert body["dataOrigin"] == "simulation"
    assert body["openedCorridors"][0]["corridorId"] == "corr-door-heavy"

    scenario_dir = settings.workspaces_dir / CASE_ID / "scenarios" / "pareto-adopted-01"
    layout = json.loads((scenario_dir / "views" / "layout_2d.json").read_text(encoding="utf-8"))
    new_edge = next(
        edge for edge in layout["aisleGraph"]["edges"] if edge["edgeId"] == "corr-door-heavy"
    )
    assert new_edge["fromNodeId"] == "n-door-l"
    assert new_edge["toNodeId"] == "n-door-r"
    assert new_edge["heightLimitM"] == 4.5
    assert "forklift" in new_edge["allowedModes"]
    node_ids = {node["nodeId"] for node in layout["aisleGraph"]["nodes"]}
    assert {"n-door-l", "n-door-r"} <= node_ids

    scenario_yaml = (scenario_dir / "scenario.yaml").read_text(encoding="utf-8")
    assert "authorityStatus: candidate_not_approved" in scenario_yaml
    assert "中央窄门重载旁路" in scenario_yaml

    # 与只读基准情景同名：409（且发生在任何写入之前）
    duplicate = client.post(
        f"/api/jobs/{job_id}/candidates/2/adopt",
        json={"newScenarioId": "s01_baseline", "scenarioName": "重名采纳"},
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["errorCode"] == "SCENARIO_ALREADY_EXISTS"
    assert not (
        settings.workspaces_dir / CASE_ID / "scenarios" / "s01_baseline"
    ).exists()

    assert _benchmark_hashes() == before


def test_pareto_accepts_custom_label_on_new_coordinate_endpoint(
    client: TestClient, settings: Settings
) -> None:
    """``#46`` 接受带自定义中文标签的新坐标端点（非 422），采纳落盘的新节点用该标签。

    两段旁路共用新坐标端点 ``(20.0, 9.5)``（门洞内、不穿墙），合并时按坐标复用同一新建节点；
    端点提供 ``label="北通道东口"`` 时必须覆盖默认回退「<走廊名>起点/终点」。
    """
    before = _benchmark_hashes()

    submitted = client.post(
        f"/api/cases/{CASE_ID}/scenarios/s02_improved/optimize/pareto",
        json={
            "budgetLevels": [0.0, 50000.0],
            "maxOpenCorridors": 2,
            "candidateCorridors": [BYPASS_WEST_CORRIDOR, BYPASS_EAST_CORRIDOR],
            "physicalDistanceScope": "legacy_all_sum",
        },
    )
    assert submitted.status_code == 202, submitted.text
    assert submitted.json()["jobKind"] == "pareto"
    job_id = submitted.json()["jobId"]

    job = _wait_for_job(client, job_id)
    assert job["status"] == "completed", job["error"]

    opened = [
        candidate
        for candidate in job["candidates"]
        if {item["corridorId"] for item in candidate.get("openedCorridors", [])}
        == {"corr-bypass-west", "corr-bypass-east"}
    ]
    assert opened, f"两段旁路必须同时开启：{job['candidates']}"
    rank = opened[0]["rank"]
    assert opened[0]["metrics"]["tvdActualPr"] < 3160.0 - 1e-6

    adopted = client.post(
        f"/api/jobs/{job_id}/candidates/{rank}/adopt",
        json={"newScenarioId": "pareto-bypass-label-01", "scenarioName": "旁路自定义标签"},
    )
    assert adopted.status_code == 201, adopted.text

    scenario_dir = settings.workspaces_dir / CASE_ID / "scenarios" / "pareto-bypass-label-01"
    layout = json.loads((scenario_dir / "views" / "layout_2d.json").read_text(encoding="utf-8"))
    new_nodes = [
        node for node in layout["aisleGraph"]["nodes"] if str(node["nodeId"]).startswith("n-corr-")
    ]
    assert len(new_nodes) == 1, f"共用坐标端点必须只新建一个节点：{new_nodes}"
    assert new_nodes[0]["label"] == "北通道东口"
    assert (new_nodes[0]["x"], new_nodes[0]["y"]) == (20.0, 9.5)

    edge_ids = {str(edge["edgeId"]) for edge in layout["aisleGraph"]["edges"]}
    assert {"corr-bypass-west", "corr-bypass-east"} <= edge_ids

    assert _benchmark_hashes() == before


# ---------------------------------------------------------------------------
# 阶段 6A-1：#47–#51 真实物流核算、计划实际偏差诊断与 Simio 双向桥
# ---------------------------------------------------------------------------

DRAFT_6A1_ID = "draft-6a1"


def _simio_payload(input_hashes: dict[str, Any]) -> dict[str, Any]:
    """构造一份合法的 Simio 回传负载（指纹取自 ``#50`` 导出包）。"""
    return {
        "meta": {
            "sourceRunId": "simio-run-6a1",
            "modelVersion": "Simio 15.2",
            "sourceTimestamp": "2026-12-27T10:00:00+08:00",
        },
        "inputHashes": input_hashes,
        "desSim": {
            "shiftCalendar": {"shiftsPerDay": 2, "hoursPerShift": 4.0},
            "peakFactor": 1.35,
            "aisleCapacities": [{"edgeId": "e-ws-wm", "capacityTripsPerHr": 24.0}],
            "equipmentReliability": [
                {"equipmentId": "eqp-forklift-2t", "mtbfSec": 7200.0, "mttrSec": 600.0}
            ],
            "replicationCount": 30,
        },
        "dynamicMetrics": {
            "dailyThroughput": 320.0,
            "avgWip": 18.5,
            "avgLeadTimeHr": 2.4,
            "vehicleWaitPctByEquipment": {"eqp-forklift-2t": 12.5},
            "avgQueueLengthByEdge": {"e-ws-wm": 0.8},
        },
    }


def _simio_bytes(input_hashes: dict[str, Any]) -> bytes:
    return json.dumps(_simio_payload(input_hashes), ensure_ascii=False).encode("utf-8")


def test_stage6a1_realistic_logistics_endpoint(client: TestClient, settings: Settings) -> None:
    """``#47`` 真实物流双口径核算：200 纯内存零写盘，越界与未知字段一律 422。"""
    before = _benchmark_hashes()
    url = f"/api/cases/{CASE_ID}/scenarios/s01_baseline/logistics/realistic"

    response = client.post(
        url,
        json={
            "loadFactor": 0.75,
            "ceilTrips": True,
            "emptyReturnRatio": 0.5,
            "emptySpeedMultiplier": 1.1,
            "flowScope": "legacy_all_sum",
        },
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["caseId"] == CASE_ID
    assert payload["scenarioId"] == "s01_baseline"
    assert payload["isHypothetical"] is True
    # 阶段 7A-1 迁移登记：真实物流从逐条流线排除主观关系（SU），物理距离不再含 SU（99 m）
    # 原期望 6189.0 / 8246.0 / 12319.5 → 新期望 6090.0 / 8147.0 / 12220.5；
    # 空驶距离、差值（SU 在基准与候选中同额抵消）、成本与台数利用率均不变。
    assert payload["policyVersion"] == "7a.1"
    assert payload["excludedSubjectiveFlowCount"] >= 1
    assert all(row["flowType"] != "subjective_opinion" for row in payload["flows"])
    assert payload["baseline"]["tvdTotalM"] == pytest.approx(6090.0)
    assert payload["realistic"]["tvdLoadedM"] == pytest.approx(8147.0)
    assert payload["realistic"]["tvdEmptyM"] == pytest.approx(4073.5)
    assert payload["realistic"]["tvdTotalM"] == pytest.approx(12220.5)
    assert payload["delta"]["tvdDeltaM"] == pytest.approx(6130.5)
    assert payload["delta"]["annualOpexDelta"] == pytest.approx(47457.007576, abs=1e-3)
    assert payload["delta"]["opexComparable"] is True
    forklift = next(
        item for item in payload["equipmentSummary"] if item["equipmentId"] == "eqp-forklift-2t"
    )
    assert forklift["utilizationPct"] == pytest.approx(29.486111, abs=1e-6)
    assert forklift["grade"] == "normal"
    flow = next(item for item in payload["flows"] if item["flowId"] == "flow-pr-01")
    assert flow["baseTrips"] == pytest.approx(20.0)
    assert flow["effectiveTrips"] == pytest.approx(27.0)
    assert flow["emptyTrips"] == pytest.approx(13.5)

    # 默认参数（空请求体）等价于理论满载口径，退化为阶段 1 恒等式
    degenerate = client.post(url, json={"flowScope": "legacy_all_sum"})
    assert degenerate.status_code == 200, degenerate.text
    assert degenerate.json()["delta"]["tvdDeltaM"] == pytest.approx(0.0)

    assert client.post(url, json={"loadFactor": 0.0}).status_code == 422
    assert client.post(url, json={"emptyReturnRatio": 1.5}).status_code == 422
    assert client.post(url, json={"loadFactorByEquipment": {"eqp-unknown": 0.8}}).status_code == 422
    assert client.post(url, json={"unexpectedField": 1}).status_code == 422
    assert client.post(f"/api/cases/{CASE_ID}/scenarios/no-such/logistics/realistic").status_code == 404

    assert not settings.db_path.exists()
    assert _benchmark_hashes() == before


def test_stage6a1_actual_template_and_compare(client: TestClient, settings: Settings) -> None:
    """``#49`` 下载模板 → ``#48`` 回传诊断 200；超 5 MB 转 413、非法扩展名转 400。"""
    before = _benchmark_hashes()
    template = client.get(
        f"/api/cases/{CASE_ID}/logistics/actual-template",
        params={"flowScope": "legacy_all_sum"},
    )
    assert template.status_code == 200, template.text
    assert template.headers["content-type"].startswith(XLSX_MIME)
    assert "attachment" in template.headers["content-disposition"]
    assert len(template.content) > 1000

    url = f"/api/cases/{CASE_ID}/scenarios/s01_baseline/logistics/actual-compare"
    response = client.post(
        url,
        files={"file": ("actual.xlsx", template.content, XLSX_MIME)},
        data={"flowScope": "legacy_all_sum"},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["fileName"] == "actual.xlsx"
    assert payload["rowCount"] == 5
    assert payload["matchedRowCount"] == 5
    assert payload["unmatchedRows"] == []
    assert len(payload["trustSummary"]) == 5
    assert sum(item["tripSharePct"] for item in payload["trustSummary"]) == pytest.approx(100.0)
    assert payload["summary"]["plannedTripsTotal"] == pytest.approx(260.0)
    # 阶段 5A–6A 审计 P1-01：plannedTotalDistanceM 由「台账覆盖范围计划距离」修正为「全计划总距」，
    # 原口径改为 coveredPlannedTotalDistanceM / coveredDistanceDeltaPct 单列（同范围对比不变）。
    assert payload["distance"]["plannedTotalDistanceM"] == pytest.approx(6090.0)
    assert payload["distance"]["fullPlannedTotalDistanceM"] == pytest.approx(6090.0)
    assert payload["distance"]["actualTotalDistanceM"] == pytest.approx(1736.5)
    assert payload["distance"]["distanceDeltaPct"] == pytest.approx(
        (1736.5 - 6090.0) / 6090.0 * 100.0, abs=1e-6
    )
    assert payload["distance"]["fullDistanceDeltaPct"] == pytest.approx(
        (1736.5 - 6090.0) / 6090.0 * 100.0, abs=1e-6
    )
    assert payload["distance"]["coveredPlannedTotalDistanceM"] == pytest.approx(1510.0)
    assert payload["distance"]["coveredDistanceDeltaPct"] == pytest.approx(15.0)
    assert payload["distance"]["isPartialSample"] is True
    assert payload["distance"]["plannedPairCount"] == 11
    assert payload["distance"]["coveredPlannedPairCount"] == 4
    assert payload["deviationThresholdPct"] == pytest.approx(25.0)

    too_large = client.post(
        url, files={"file": ("big.xlsx", b"x" * (5 * 1024 * 1024 + 1), XLSX_MIME)}
    )
    assert too_large.status_code == 413
    assert too_large.json()["errorCode"] == "FILE_TOO_LARGE"

    unsupported = client.post(url, files={"file": ("note.txt", b"hello", "text/plain")})
    assert unsupported.status_code == 400
    assert unsupported.json()["errorCode"] == "UNSUPPORTED_EXTENSION"

    bad_threshold = client.post(
        url,
        files={"file": ("actual.xlsx", template.content, XLSX_MIME)},
        data={"deviationThresholdPct": "0.5"},
    )
    assert bad_threshold.status_code == 422

    assert not settings.db_path.exists()
    assert _benchmark_hashes() == before


def test_stage6a1_simio_export_zero_write(client: TestClient, settings: Settings) -> None:
    """``#50`` 导出 Simio 标准包：JSON 与 6 页签 ``.xlsx`` 均 200 且零写盘。"""
    before = _benchmark_hashes()
    url = f"/api/cases/{CASE_ID}/scenarios/s01_baseline/export/simio"

    as_json = client.post(url, json={"format": "json", "flowScope": "legacy_all_sum"})
    assert as_json.status_code == 200, as_json.text
    package = as_json.json()
    assert package["meta"]["caseId"] == CASE_ID
    assert package["meta"]["scenarioId"] == "s01_baseline"
    assert len(package["stations"]) == 8
    assert len(package["distanceMatrix"]) == 56
    assert len(package["demands"]) == 12
    assert len(package["equipment"]) == 2
    assert package["desSimConfig"] is None
    # 阶段 7A-1 迁移登记：inputHashes 由 7 键扩为 9 键（新增两个生效配置 / 需求覆盖摘要）
    assert set(package["inputHashes"]) == {
        "anchorSha256",
        "assumptionsSha256",
        "layout2dViewSha256",
        "heatmapViewSha256",
        "solverViewSha256",
        "desViewSha256",
        "blender3dViewSha256",
        "effectiveConfigSha256",
        "demandOverrideSha256",
    }
    assert package["policyVersion"] == "7a.1"

    as_xlsx = client.post(
        url,
        json={
            "format": "xlsx",
            "includeRealistic": True,
            "loadFactor": 0.75,
            "flowScope": "legacy_all_sum",
        },
    )
    assert as_xlsx.status_code == 200, as_xlsx.text
    assert as_xlsx.headers["content-type"].startswith(XLSX_MIME)
    workbook = load_workbook(io.BytesIO(as_xlsx.content))
    assert len(workbook.sheetnames) == 6

    assert client.post(url, json={"format": "pdf"}).status_code == 422
    assert not settings.db_path.exists()
    assert _benchmark_hashes() == before


def test_stage6a1_simio_import_two_phase_and_compare_stale(
    client: TestClient, settings: Settings
) -> None:
    """``#51`` 两阶段写回 + ``#10`` ``simioByScenario``：只读 403 → 预检零写盘 → 落盘 → 校准生效 → 改布局后 ``isStale``。"""
    before = _benchmark_hashes()
    exported = client.post(
        f"/api/cases/{CASE_ID}/scenarios/s01_baseline/export/simio",
        json={"format": "json", "flowScope": "legacy_all_sum"},
    )
    assert exported.status_code == 200, exported.text
    raw = _simio_bytes(exported.json()["inputHashes"])

    readonly = client.post(
        f"/api/cases/{CASE_ID}/scenarios/s01_baseline/import/simio",
        files={"file": ("simio.json", raw, "application/json")},
        data={"dryRun": "false"},
    )
    assert readonly.status_code == 403
    assert readonly.json()["errorCode"] == "FORBIDDEN_READONLY_BENCHMARK"

    # 未导入前 #10 不含任何 Simio 记录
    empty_compare = client.post(
        f"/api/cases/{CASE_ID}/compare",
        json={"scenarioIds": ["s01_baseline"], "flowScope": "legacy_all_sum"},
    )
    assert empty_compare.status_code == 200, empty_compare.text
    assert empty_compare.json()["simioByScenario"] == {}

    cloned = client.post(
        f"/api/cases/{CASE_ID}/scenarios/s01_baseline/clone",
        json={
            "newScenarioId": DRAFT_6A1_ID,
            "scenarioName": "6A-1 仿真校准草稿",
            "description": "pytest",
        },
    )
    assert cloned.status_code == 201, cloned.text

    url = f"/api/cases/{CASE_ID}/scenarios/{DRAFT_6A1_ID}/import/simio"
    des_sim_path = (
        settings.workspaces_dir / CASE_ID / "scenarios" / DRAFT_6A1_ID / "views" / "des_sim.json"
    )

    preview = client.post(
        url,
        files={"file": ("simio.json", raw, "application/json")},
        data={"dryRun": "true", "flowScope": "legacy_all_sum"},
    )
    assert preview.status_code == 200, preview.text
    preview_payload = preview.json()
    assert preview_payload["valid"] is True
    assert preview_payload["issues"] == []
    assert preview_payload["persisted"] is False
    assert preview_payload["runId"] is None
    assert preview_payload["congestionPreview"]["before"]["hasDesSim"] is False
    assert preview_payload["congestionPreview"]["after"]["hasDesSim"] is True
    assert not des_sim_path.exists()
    store = LayoutStore(settings.db_path)
    try:
        assert store.list_simio_runs(CASE_ID) == []
    finally:
        store.close()

    committed = client.post(
        url,
        files={"file": ("simio.json", raw, "application/json")},
        data={"dryRun": "false", "flowScope": "legacy_all_sum"},
    )
    assert committed.status_code == 200, committed.text
    committed_payload = committed.json()
    assert committed_payload["persisted"] is True
    assert committed_payload["runId"].startswith("simio-")
    assert des_sim_path.exists()

    congestion = client.post(
        f"/api/cases/{CASE_ID}/scenarios/{DRAFT_6A1_ID}/congestion",
        json={"flowScope": "legacy_all_sum"},
    )
    assert congestion.status_code == 200, congestion.text
    assert congestion.json()["hasDesSim"] is True
    assert congestion.json()["assumptions"]["isUnapprovedAssumption"] is False

    compare_response = client.post(
        f"/api/cases/{CASE_ID}/compare",
        json={"scenarioIds": [DRAFT_6A1_ID, "s01_baseline"], "flowScope": "legacy_all_sum"},
    )
    assert compare_response.status_code == 200, compare_response.text
    comparison = compare_response.json()
    assert set(comparison["simioByScenario"]) == {DRAFT_6A1_ID}
    record = comparison["simioByScenario"][DRAFT_6A1_ID]
    assert record["sourceRunId"] == "simio-run-6a1"
    assert record["modelVersion"] == "Simio 15.2"
    assert record["dynamicMetrics"]["avgWip"] == pytest.approx(18.5)
    # 阶段 7A-1 迁移登记：boundHashes 由 2 键扩为 4 键（新增两个生效配置摘要）
    assert set(record["boundHashes"]) == {
        "anchorSha256",
        "layout2dViewSha256",
        "effectiveConfigSha256",
        "demandOverrideSha256",
    }
    assert record["hasUnverifiedConfig"] is False
    assert record["isStale"] is False
    # 既有返回字段逐位不变：仍含阶段 1 对比口径的 9 个顶层键 + 新增扩展键
    assert {
        "caseId",
        "caseName",
        "evaluationPeriod",
        "periodWorkHours",
        "periodsPerYear",
        "baselineScenarioId",
        "capexAssumption",
        "rankingRule",
        "scenarios",
    } <= set(comparison)

    scenario = client.get(f"/api/cases/{CASE_ID}/scenarios/{DRAFT_6A1_ID}").json()
    moved = _moved_layout(scenario["views"]["layout_2d"], role_id="role-asm-01", dx=0.5)
    saved = client.put(f"/api/cases/{CASE_ID}/scenarios/{DRAFT_6A1_ID}/views/layout_2d", json=moved)
    assert saved.status_code == 200, saved.text

    stale = client.post(
        f"/api/cases/{CASE_ID}/compare",
        json={"scenarioIds": [DRAFT_6A1_ID], "flowScope": "legacy_all_sum"},
    )
    assert stale.status_code == 200, stale.text
    assert stale.json()["simioByScenario"][DRAFT_6A1_ID]["isStale"] is True

    assert _benchmark_hashes() == before


def test_stage6a1_delete_scenario_clears_simio_runs(
    client: TestClient, settings: Settings
) -> None:
    """``#41`` 删除草稿同步清理 ``simio_runs``：同名重建后 ``#10`` 不残留幽灵仿真记录。"""
    before = _benchmark_hashes()
    exported = client.post(
        f"/api/cases/{CASE_ID}/scenarios/s01_baseline/export/simio",
        json={"format": "json", "flowScope": "legacy_all_sum"},
    )
    assert exported.status_code == 200, exported.text
    raw = _simio_bytes(exported.json()["inputHashes"])

    clone_body = {
        "newScenarioId": DRAFT_6A1_ID,
        "scenarioName": "6A-1 待删除草稿",
        "description": "pytest",
    }
    cloned = client.post(f"/api/cases/{CASE_ID}/scenarios/s01_baseline/clone", json=clone_body)
    assert cloned.status_code == 201, cloned.text

    committed = client.post(
        f"/api/cases/{CASE_ID}/scenarios/{DRAFT_6A1_ID}/import/simio",
        files={"file": ("simio.json", raw, "application/json")},
        data={"dryRun": "false", "flowScope": "legacy_all_sum"},
    )
    assert committed.status_code == 200, committed.text
    assert committed.json()["persisted"] is True

    store = LayoutStore(settings.db_path)
    try:
        assert len(store.list_simio_runs(CASE_ID, DRAFT_6A1_ID)) == 1
    finally:
        store.close()

    deleted = client.delete(f"/api/cases/{CASE_ID}/scenarios/{DRAFT_6A1_ID}")
    assert deleted.status_code == 200, deleted.text
    body = deleted.json()
    assert body["deleted"] is True
    assert body["removedRecords"]["simio_runs"] == 1
    # 既有返回键保持可读：回执 / 寻优任务 / 治理审查仍在同一字典中
    assert {"receipts", "solver_jobs", "governance_reviews"} <= set(body["removedRecords"])

    store = LayoutStore(settings.db_path)
    try:
        assert store.list_simio_runs(CASE_ID, DRAFT_6A1_ID) == []
        assert store.latest_simio_run(CASE_ID, DRAFT_6A1_ID) is None
    finally:
        store.close()

    recloned = client.post(f"/api/cases/{CASE_ID}/scenarios/s01_baseline/clone", json=clone_body)
    assert recloned.status_code == 201, recloned.text
    comparison = client.post(
        f"/api/cases/{CASE_ID}/compare",
        json={"scenarioIds": [DRAFT_6A1_ID], "flowScope": "legacy_all_sum"},
    )
    assert comparison.status_code == 200, comparison.text
    assert comparison.json()["simioByScenario"] == {}

    assert _benchmark_hashes() == before


# ---------------------------------------------------------------------------
# 阶段 5A–6A 审计 P1-02：Simio 来源指纹保留与跨页面过期状态统一
# ---------------------------------------------------------------------------


def test_p102_old_simio_package_never_whitewashed_across_pages(
    client: TestClient, settings: Settings
) -> None:
    """布局 A 旧仿真包重提给布局 B：``#10`` 与 ``#23`` 必须持续判定过期（绝不洗白）。"""
    before = _benchmark_hashes()
    exported = client.post(
        f"/api/cases/{CASE_ID}/scenarios/s01_baseline/export/simio",
        json={"format": "json", "flowScope": "legacy_all_sum"},
    )
    assert exported.status_code == 200, exported.text
    raw = _simio_bytes(exported.json()["inputHashes"])

    cloned = client.post(
        f"/api/cases/{CASE_ID}/scenarios/s01_baseline/clone",
        json={
            "newScenarioId": DRAFT_6A1_ID,
            "scenarioName": "P1-02 过期校验草稿",
            "description": "pytest",
        },
    )
    assert cloned.status_code == 201, cloned.text

    import_url = f"/api/cases/{CASE_ID}/scenarios/{DRAFT_6A1_ID}/import/simio"
    congestion_url = f"/api/cases/{CASE_ID}/scenarios/{DRAFT_6A1_ID}/congestion"

    # 未导入前：#23 顶层为 none，零写盘
    empty_congestion = client.post(congestion_url, json={"flowScope": "legacy_all_sum"})
    assert empty_congestion.status_code == 200, empty_congestion.text
    assert empty_congestion.json()["simioStale"] is False
    assert empty_congestion.json()["simioCalibrationStatus"] == "none"

    committed = client.post(
        import_url,
        files={"file": ("simio.json", raw, "application/json")},
        data={"dryRun": "false", "flowScope": "legacy_all_sum"},
    )
    assert committed.status_code == 200, committed.text
    assert committed.json()["persisted"] is True
    assert committed.json()["hasSourceHashMismatch"] is False

    # 布局改为 B
    scenario = client.get(f"/api/cases/{CASE_ID}/scenarios/{DRAFT_6A1_ID}").json()
    moved = _moved_layout(scenario["views"]["layout_2d"], role_id="role-asm-01", dx=0.5)
    saved = client.put(f"/api/cases/{CASE_ID}/scenarios/{DRAFT_6A1_ID}/views/layout_2d", json=moved)
    assert saved.status_code == 200, saved.text

    stale_compare = client.post(
        f"/api/cases/{CASE_ID}/compare",
        json={"scenarioIds": [DRAFT_6A1_ID], "flowScope": "legacy_all_sum"},
    )
    assert stale_compare.status_code == 200, stale_compare.text
    assert stale_compare.json()["simioByScenario"][DRAFT_6A1_ID]["isStale"] is True
    stale_congestion = client.post(congestion_url, json={"flowScope": "legacy_all_sum"})
    assert stale_congestion.status_code == 200, stale_congestion.text
    assert stale_congestion.json()["simioStale"] is True
    assert stale_congestion.json()["simioCalibrationStatus"] == "stale"

    # 把布局 A 的旧仿真包重新提交给布局 B：绑定指纹必须仍为来源 A
    recommitted = client.post(
        import_url,
        files={"file": ("simio.json", raw, "application/json")},
        data={"dryRun": "false", "flowScope": "legacy_all_sum"},
    )
    assert recommitted.status_code == 200, recommitted.text
    body = recommitted.json()
    assert body["persisted"] is True
    assert body["hasSourceHashMismatch"] is True
    assert body["sourceInputHashes"]["layout2dViewSha256"] == exported.json()["inputHashes"][
        "layout2dViewSha256"
    ]
    assert body["importedAtHashes"]["layout2dViewSha256"] != body["sourceInputHashes"][
        "layout2dViewSha256"
    ]

    after_compare = client.post(
        f"/api/cases/{CASE_ID}/compare",
        json={"scenarioIds": [DRAFT_6A1_ID], "flowScope": "legacy_all_sum"},
    )
    assert after_compare.status_code == 200, after_compare.text
    after_record = after_compare.json()["simioByScenario"][DRAFT_6A1_ID]
    assert after_record["isStale"] is True
    assert after_record["boundHashes"]["layout2dViewSha256"] == exported.json()["inputHashes"][
        "layout2dViewSha256"
    ]

    after_congestion = client.post(congestion_url, json={"flowScope": "legacy_all_sum"})
    assert after_congestion.status_code == 200, after_congestion.text
    assert after_congestion.json()["simioStale"] is True
    assert after_congestion.json()["simioCalibrationStatus"] == "stale"

    assert _benchmark_hashes() == before
