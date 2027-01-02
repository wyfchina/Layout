"""阶段 7A-2b 回归测试：``update_anchors`` 全案配置替换事务 + 无歧义完整目录清单哈希 +
``previewToken`` + 覆盖全部 19 个工作区写盘路由的共享写锁 + 启动期单 worker 门禁。

全部落盘隔离到 ``tmp_path``，不触碰项目 ``output/`` 与 13 份冻结基准。
"""

from __future__ import annotations

import hashlib
import inspect
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from PIL import Image

from engine.adapters import cdm_uns_adapter
from engine.contracts import ContractIssue, ContractViolationError
from engine.exporters.template_exporter import (
    PROJECT_OPTIONAL_HEADERS,
    RULE_OPTIONAL_HEADERS,
    SHEET_PROJECT,
    SHEET_RULES,
    export_template_bytes,
)
from engine.parsers import case_builder, excel_importer, workspace_manifest
from engine.parsers.case_loader import validate_case_package
from engine.parsers.case_lock import canonical_case_key, workspace_case_write_lock
from engine.parsers.excel_importer import (
    PeriodSwitchNotAllowedError,
    PreviewStaleError,
    PreviewTokenRequiredError,
    import_excel,
)
from engine.parsers.workspace_manifest import (
    MANIFEST_SCHEMA,
    WorkspaceIntegrityError,
    build_workspace_manifest,
    compute_preview_token,
    compute_workspace_case_version,
)
from web.api.deps import Settings, get_settings
from web.api.jobs import shutdown_job_managers
from web.api.main import (
    acquire_workspaces_process_lock,
    app,
    assert_single_worker_config,
    release_workspaces_process_lock,
    workspaces_lock_path,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CASE_ID = "demo-shop-01"
SCENARIO_ID = "s01_baseline"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


# ---------------------------------------------------------------------------
# 夹具与工具
# ---------------------------------------------------------------------------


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
    yield
    shutdown_job_managers(wait=True)


def _template() -> bytes:
    return export_template_bytes(with_samples=True)


def _set_project_cell(data: bytes, label: str, value: Any) -> bytes:
    workbook = load_workbook(io.BytesIO(data))
    sheet = workbook[SHEET_PROJECT]
    headers = [cell.value for cell in sheet[1]]
    sheet.cell(row=3, column=headers.index(label) + 1, value=value)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _clear_project_cells(data: bytes, labels: tuple[str, ...]) -> bytes:
    workbook = load_workbook(io.BytesIO(data))
    sheet = workbook[SHEET_PROJECT]
    headers = [cell.value for cell in sheet[1]]
    for label in labels:
        sheet.cell(row=3, column=headers.index(label) + 1, value=None)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _clear_rule_optional_cells(data: bytes) -> bytes:
    workbook = load_workbook(io.BytesIO(data))
    sheet = workbook[SHEET_RULES]
    headers = [cell.value for cell in sheet[1]]
    for label in RULE_OPTIONAL_HEADERS:
        if label in headers:
            sheet.cell(row=3, column=headers.index(label) + 1, value=None)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _dir_hashes(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _leftovers(workspaces: Path) -> list[str]:
    if not workspaces.is_dir():
        return []
    return sorted(
        item.name for item in workspaces.iterdir() if item.name.startswith((".staging-", ".backup-"))
    )


def _moved_layout(layout: dict[str, Any], dx: float = 0.5) -> dict[str, Any]:
    moved = json.loads(json.dumps(layout, ensure_ascii=False))
    for placement in moved["placements"]:
        placement["posX"] = float(placement["posX"]) + dx
    return moved


def _png_bytes(width: int = 32, height: int = 24) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), "white").save(buffer, format="PNG")
    return buffer.getvalue()


def _simio_payload(
    input_hashes: dict[str, Any], *, edge_ids: list[str], equipment_ids: list[str]
) -> dict[str, Any]:
    """按当前案例真实通道 / 设备编号构造合法 Simio 回传负载。"""
    des_sim: dict[str, Any] = {
        "shiftCalendar": {"shiftsPerDay": 2, "hoursPerShift": 4.0},
        "peakFactor": 1.35,
        "replicationCount": 30,
    }
    if edge_ids:
        des_sim["aisleCapacities"] = [{"edgeId": edge_ids[0], "capacityTripsPerHr": 24.0}]
    if equipment_ids:
        des_sim["equipmentReliability"] = [
            {"equipmentId": equipment_ids[0], "mtbfSec": 7200.0, "mttrSec": 600.0}
        ]
    dynamic: dict[str, Any] = {"dailyThroughput": 320.0, "avgWip": 18.5, "avgLeadTimeHr": 2.4}
    if equipment_ids:
        dynamic["vehicleWaitPctByEquipment"] = {equipment_ids[0]: 12.5}
    if edge_ids:
        dynamic["avgQueueLengthByEdge"] = {edge_ids[0]: 0.8}
    return {
        "meta": {
            "sourceRunId": "simio-run-7a2b",
            "modelVersion": "Simio 15.2",
            "sourceTimestamp": "2026-12-27T10:00:00+08:00",
        },
        "inputHashes": input_hashes,
        "desSim": des_sim,
        "dynamicMetrics": dynamic,
    }


# ---- HTTP 侧 ----


def _excel_post(
    client: TestClient,
    data: bytes,
    *,
    dry_run: bool,
    target: str | None = None,
    token: str | None = None,
    mode: str = "update_anchors",
):
    form: dict[str, str] = {"dryRun": "true" if dry_run else "false", "mode": mode}
    if target is not None:
        form["targetCaseId"] = target
    if token is not None:
        form["previewToken"] = token
    return client.post(
        "/api/cases/import/excel",
        files={"file": ("template.xlsx", data, XLSX_MIME)},
        data=form,
    )


def _create_case_via_excel(client: TestClient) -> dict[str, Any]:
    response = _excel_post(client, _template(), dry_run=False, mode="create_case")
    assert response.status_code == 201, response.text
    return response.json()


def _preview_body(client: TestClient, data: bytes, target: str = CASE_ID) -> dict[str, Any]:
    response = _excel_post(client, data, dry_run=True, target=target)
    assert response.status_code == 200, response.text
    return response.json()


def _receipt_payload(db_path: Path, receipt_id: str) -> str:
    with sqlite3.connect(db_path) as connection:
        row = connection.execute(
            "SELECT payload FROM receipts WHERE receipt_id = ?", (receipt_id,)
        ).fetchone()
    assert row is not None, f"回执不存在：{receipt_id}"
    return str(row[0])


def _receipt_count(db_path: Path) -> int:
    with sqlite3.connect(db_path) as connection:
        row = connection.execute("SELECT COUNT(*) FROM receipts").fetchone()
    return int(row[0])


# ---- 引擎侧 ----


def _engine_create(workspaces: Path, data: bytes) -> None:
    import_excel(data, filename="template.xlsx", workspaces_dir=workspaces, dry_run=False)


def _engine_preview(workspaces: Path, data: bytes, target: str = CASE_ID) -> dict[str, Any]:
    return import_excel(
        data,
        filename="template.xlsx",
        workspaces_dir=workspaces,
        dry_run=True,
        mode="update_anchors",
        target_case_id=target,
    )


# ---------------------------------------------------------------------------
# 1. 无歧义完整目录清单哈希与 previewToken
# ---------------------------------------------------------------------------


def test_manifest_version_is_stable_and_sensitive_to_every_change(tmp_path: Path) -> None:
    case_dir = tmp_path / "case"
    (case_dir / "views").mkdir(parents=True)
    (case_dir / "a.json").write_text("{}", encoding="utf-8")

    v0 = compute_workspace_case_version(case_dir)
    assert v0 == compute_workspace_case_version(case_dir), "同一目录两次计算必须稳定"

    (case_dir / "a.json").write_text('{"x":1}', encoding="utf-8")
    v1 = compute_workspace_case_version(case_dir)
    assert v1 != v0, "文件内容变化必须改变摘要"

    (case_dir / "b.json").write_text("[]", encoding="utf-8")
    v2 = compute_workspace_case_version(case_dir)
    assert v2 != v1, "新增文件必须改变摘要"

    (case_dir / "empty").mkdir()
    v3 = compute_workspace_case_version(case_dir)
    assert v3 != v2, "新增空子目录必须改变摘要"

    (case_dir / "b.json").unlink()
    v4 = compute_workspace_case_version(case_dir)
    assert v4 != v3, "删除文件必须改变摘要"

    manifest = build_workspace_manifest(case_dir)
    assert manifest["schema"] == MANIFEST_SCHEMA
    assert manifest["dirs"] == ["empty", "views"], "目录清单必须含空子目录且字典序升序"
    assert [item["path"] for item in manifest["files"]] == ["a.json"]
    assert set(manifest["files"][0]) == {"path", "size", "sha256"}


class _FakeDirEntry:
    """只实现 ``build_workspace_manifest`` 用到的 ``os.DirEntry`` 子集。"""

    def __init__(self, path: Path, *, symlink: bool = False, directory: bool = False, file: bool = False):
        self.path = str(path)
        self._symlink = symlink
        self._directory = directory
        self._file = file

    def is_symlink(self) -> bool:
        return self._symlink

    def is_dir(self, follow_symlinks: bool = True) -> bool:  # noqa: ARG002
        return self._directory

    def is_file(self, follow_symlinks: bool = True) -> bool:  # noqa: ARG002
        return self._file


def test_manifest_aborts_on_symlink_entry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    case_dir = tmp_path / "case"
    case_dir.mkdir()
    (case_dir / "a.json").write_text("{}", encoding="utf-8")
    real_scandir = os.scandir

    def fake_scandir(path: Any) -> Any:
        if Path(path) == case_dir:
            return [_FakeDirEntry(case_dir / "link.json", symlink=True)]
        return real_scandir(path)

    monkeypatch.setattr(workspace_manifest.os, "scandir", fake_scandir)
    with pytest.raises(WorkspaceIntegrityError) as excinfo:
        build_workspace_manifest(case_dir)
    assert "符号链接" in str(excinfo.value)


def test_manifest_aborts_on_non_regular_entry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    case_dir = tmp_path / "case"
    case_dir.mkdir()
    real_scandir = os.scandir

    def fake_scandir(path: Any) -> Any:
        if Path(path) == case_dir:
            return [_FakeDirEntry(case_dir / "fifo")]
        return real_scandir(path)

    monkeypatch.setattr(workspace_manifest.os, "scandir", fake_scandir)
    with pytest.raises(WorkspaceIntegrityError) as excinfo:
        build_workspace_manifest(case_dir)
    assert "既非普通文件也非目录" in str(excinfo.value)


def test_manifest_aborts_when_resolved_path_escapes_case_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case_dir = tmp_path / "case"
    case_dir.mkdir()
    (case_dir / "a.json").write_text("{}", encoding="utf-8")
    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="utf-8")
    real_resolve = Path.resolve

    def fake_resolve(self: Path, *args: Any, **kwargs: Any) -> Path:
        if self.name == "a.json" and self.parent == case_dir:
            return outside
        return real_resolve(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", fake_resolve)
    with pytest.raises(WorkspaceIntegrityError) as excinfo:
        build_workspace_manifest(case_dir)
    assert "越出案例目录边界" in str(excinfo.value)


def test_manifest_aborts_on_read_oserror(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    case_dir = tmp_path / "case"
    case_dir.mkdir()
    (case_dir / "a.json").write_text("{}", encoding="utf-8")

    def boom(self: Path, *args: Any, **kwargs: Any) -> Any:
        raise OSError("模拟读盘失败")

    monkeypatch.setattr(Path, "open", boom)
    with pytest.raises(WorkspaceIntegrityError) as excinfo:
        build_workspace_manifest(case_dir)
    assert "读取文件失败" in str(excinfo.value)


def test_preview_token_binds_version_upload_bytes_and_switches() -> None:
    base: dict[str, Any] = {
        "target_case_id": "demo-shop-01",
        "target_case_version": "v1",
        "upload_sha256": "u1",
        "ignore_sample_rows": False,
        "authority_status_default": "candidate_not_approved",
    }
    token = compute_preview_token(**base)
    assert token == compute_preview_token(**base)
    assert token != compute_preview_token(**{**base, "target_case_version": "v2"})
    assert token != compute_preview_token(**{**base, "upload_sha256": "u2"})
    assert token != compute_preview_token(**{**base, "ignore_sample_rows": True})
    assert token != compute_preview_token(**{**base, "target_case_id": "other"})
    assert token != compute_preview_token(**{**base, "authority_status_default": "draft"})


# ---------------------------------------------------------------------------
# 2. previewToken 两阶段门禁
# ---------------------------------------------------------------------------


def test_commit_requires_preview_token_and_preview_is_zero_write(
    client: TestClient, settings: Settings
) -> None:
    _create_case_via_excel(client)
    case_dir = settings.workspaces_dir / CASE_ID
    data = _template()
    before = _dir_hashes(case_dir)

    for token in (None, "", "   "):
        response = _excel_post(client, data, dry_run=False, target=CASE_ID, token=token)
        assert response.status_code == 422, response.text
        assert response.json()["errorCode"] == "PREVIEW_TOKEN_REQUIRED"
    assert _dir_hashes(case_dir) == before, "缺 token 必须零写盘"

    preview = _preview_body(client, data)
    assert preview["valid"] is True
    assert preview["targetCaseVersion"] == compute_workspace_case_version(case_dir)
    assert preview["previewToken"]
    assert _dir_hashes(case_dir) == before, "预检必须零写盘"

    committed = _excel_post(
        client, data, dry_run=False, target=CASE_ID, token=str(preview["previewToken"])
    )
    assert committed.status_code == 200, committed.text
    assert validate_case_package(case_dir) == []
    assert _leftovers(settings.workspaces_dir) == []


def test_engine_commit_without_token_raises_and_writes_nothing(tmp_path: Path) -> None:
    workspaces = tmp_path / "workspaces"
    data = _template()
    _engine_create(workspaces, data)
    case_dir = workspaces / CASE_ID
    before = _dir_hashes(case_dir)

    with pytest.raises(PreviewTokenRequiredError):
        import_excel(
            data,
            filename="template.xlsx",
            workspaces_dir=workspaces,
            dry_run=False,
            mode="update_anchors",
            target_case_id=CASE_ID,
        )
    assert _dir_hashes(case_dir) == before
    assert _leftovers(workspaces) == []


# ---------------------------------------------------------------------------
# 3. 跨入口过期：#08 保存布局 / #32 上传底图 / #51 导入 Simio
# ---------------------------------------------------------------------------


def test_token_invalidated_by_three_other_write_entries(
    client: TestClient, settings: Settings
) -> None:
    _create_case_via_excel(client)
    case_dir = settings.workspaces_dir / CASE_ID
    data = _template()
    layout_path = case_dir / "scenarios" / SCENARIO_ID / "views" / "layout_2d.json"

    # 入口一：#08 保存布局
    token = str(_preview_body(client, data)["previewToken"])
    scenario = client.get(f"/api/cases/{CASE_ID}/scenarios/{SCENARIO_ID}").json()
    saved = client.put(
        f"/api/cases/{CASE_ID}/scenarios/{SCENARIO_ID}/views/layout_2d",
        json=_moved_layout(scenario["views"]["layout_2d"]),
    )
    assert saved.status_code == 200, saved.text
    layout_bytes = layout_path.read_bytes()
    stale = _excel_post(client, data, dry_run=False, target=CASE_ID, token=token)
    assert stale.status_code == 409, stale.text
    assert stale.json()["errorCode"] == "PREVIEW_STALE"
    assert layout_path.read_bytes() == layout_bytes, "另一入口写入零丢失"

    # 入口二：#32 上传底图（改 assets/）
    token = str(_preview_body(client, data)["previewToken"])
    uploaded = client.post(
        f"/api/cases/{CASE_ID}/assets/floorplan",
        files={"file": ("floor.png", _png_bytes(), "image/png")},
    )
    assert uploaded.status_code == 201, uploaded.text
    asset_name = str(uploaded.json()["filename"])
    asset_path = case_dir / "assets" / asset_name
    asset_bytes = asset_path.read_bytes()
    stale = _excel_post(client, data, dry_run=False, target=CASE_ID, token=token)
    assert stale.status_code == 409, stale.text
    assert stale.json()["errorCode"] == "PREVIEW_STALE"
    assert asset_path.read_bytes() == asset_bytes, "底图写入零丢失"

    # 入口三：#51 导入 Simio（改 views/des_sim.json）
    token = str(_preview_body(client, data)["previewToken"])
    exported = client.post(
        f"/api/cases/{CASE_ID}/scenarios/{SCENARIO_ID}/export/simio",
        json={"format": "json", "flowScope": "legacy_all_sum"},
    )
    assert exported.status_code == 200, exported.text
    layout = json.loads(layout_path.read_text(encoding="utf-8"))
    anchors = json.loads((case_dir / "anchors.json").read_text(encoding="utf-8"))
    raw = json.dumps(
        _simio_payload(
            exported.json()["inputHashes"],
            edge_ids=[str(edge["edgeId"]) for edge in (layout.get("aisleGraph") or {}).get("edges", [])],
            equipment_ids=[
                str(item["id"]) for item in anchors.get("handlingEquipmentProfiles", []) or []
            ],
        ),
        ensure_ascii=False,
    ).encode("utf-8")
    imported = client.post(
        f"/api/cases/{CASE_ID}/scenarios/{SCENARIO_ID}/import/simio",
        files={"file": ("simio.json", raw, "application/json")},
        data={"dryRun": "false", "flowScope": "legacy_all_sum"},
    )
    assert imported.status_code == 200, imported.text
    des_sim_path = case_dir / "scenarios" / SCENARIO_ID / "views" / "des_sim.json"
    des_sim_bytes = des_sim_path.read_bytes()
    stale = _excel_post(client, data, dry_run=False, target=CASE_ID, token=token)
    assert stale.status_code == 409, stale.text
    assert stale.json()["errorCode"] == "PREVIEW_STALE"
    assert des_sim_path.read_bytes() == des_sim_bytes, "Simio 校准写入零丢失"
    assert _leftovers(settings.workspaces_dir) == []


# ---------------------------------------------------------------------------
# 4. 并发：同一 token 恰一成功；#30 与 #08 屏障竞争串行
# ---------------------------------------------------------------------------


def test_two_threads_with_same_token_yield_exactly_one_commit(tmp_path: Path) -> None:
    workspaces = tmp_path / "workspaces"
    template = _template()
    _engine_create(workspaces, template)
    mutated = _set_project_cell(template, "年周期数", 300)
    token = str(_engine_preview(workspaces, mutated)["previewToken"])

    barrier = threading.Barrier(2)
    guard = threading.Lock()
    outcomes: list[str] = []

    def worker() -> None:
        barrier.wait()
        try:
            import_excel(
                mutated,
                filename="mutated.xlsx",
                workspaces_dir=workspaces,
                dry_run=False,
                mode="update_anchors",
                target_case_id=CASE_ID,
                preview_token=token,
            )
            outcome = "committed"
        except PreviewStaleError:
            outcome = "stale"
        except BaseException as exc:  # noqa: BLE001 - 记录非预期异常供断言暴露
            outcome = f"error:{type(exc).__name__}:{exc}"
        with guard:
            outcomes.append(outcome)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)

    assert sorted(outcomes) == ["committed", "stale"], outcomes
    assert validate_case_package(workspaces / CASE_ID) == []
    assert _leftovers(workspaces) == []


def test_update_and_layout_save_barrier_competition_is_serialized(
    client: TestClient, settings: Settings
) -> None:
    _create_case_via_excel(client)
    case_dir = settings.workspaces_dir / CASE_ID
    layout_path = case_dir / "scenarios" / SCENARIO_ID / "views" / "layout_2d.json"
    data = _set_project_cell(_template(), "年周期数", 300)
    token = str(_preview_body(client, data)["previewToken"])

    scenario = client.get(f"/api/cases/{CASE_ID}/scenarios/{SCENARIO_ID}").json()
    moved = _moved_layout(scenario["views"]["layout_2d"], dx=0.5)
    original_x = [float(item["posX"]) for item in scenario["views"]["layout_2d"]["placements"]]

    barrier = threading.Barrier(2)
    results: dict[str, Any] = {}

    # 阶段 7A-2b 复审后最小加固：屏障加超时、线程改守护、线程异常写入 results，
    # 避免个别线程卡死时把「失败」放大成进程挂死（不改任何断言）
    def do_update() -> None:
        try:
            barrier.wait(timeout=60)
            results["update"] = _excel_post(client, data, dry_run=False, target=CASE_ID, token=token)
        except BaseException as exc:  # noqa: BLE001 - 交由既有断言暴露，避免线程静默退出
            results["update"] = exc

    def do_save() -> None:
        try:
            barrier.wait(timeout=60)
            results["save"] = client.put(
                f"/api/cases/{CASE_ID}/scenarios/{SCENARIO_ID}/views/layout_2d", json=moved
            )
        except BaseException as exc:  # noqa: BLE001 - 同上
            results["save"] = exc

    threads = [
        threading.Thread(target=do_update, daemon=True),
        threading.Thread(target=do_save, daemon=True),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=180)

    assert results["save"].status_code == 200, results["save"].text
    update_status = results["update"].status_code
    assert update_status in (200, 409), results["update"].text
    if update_status == 409:
        assert results["update"].json()["errorCode"] == "PREVIEW_STALE"

    # 串行且无半截损坏：整包仍过契约门禁、无暂存/备份残骸、#08 的改动完好
    assert validate_case_package(case_dir) == []
    assert _leftovers(settings.workspaces_dir) == []
    final_layout = json.loads(layout_path.read_text(encoding="utf-8"))
    final_x = [float(item["posX"]) for item in final_layout["placements"]]
    assert final_x == [value + 0.5 for value in original_x], "后入者必须基于最新态落盘且改动完好"


# ---------------------------------------------------------------------------
# 5. 禁静默切周期
# ---------------------------------------------------------------------------


def test_period_switch_is_blocked_with_zero_write(tmp_path: Path) -> None:
    workspaces = tmp_path / "workspaces"
    template = _template()
    _engine_create(workspaces, template)
    case_dir = workspaces / CASE_ID
    before = _dir_hashes(case_dir)

    switched = _set_project_cell(template, "评价周期", "每月")
    preview = _engine_preview(workspaces, switched)
    assert preview["valid"] is False
    assert any(
        issue["code"] == "PERIOD_SWITCH_NOT_ALLOWED_IN_EXCEL_UPDATE" for issue in preview["issues"]
    ), preview["issues"]
    assert _dir_hashes(case_dir) == before, "预检必须零写盘"

    with pytest.raises(PeriodSwitchNotAllowedError) as excinfo:
        import_excel(
            switched,
            filename="switched.xlsx",
            workspaces_dir=workspaces,
            dry_run=False,
            mode="update_anchors",
            target_case_id=CASE_ID,
            preview_token=str(preview["previewToken"]),
        )
    assert "专用切周期治理流程" in str(excinfo.value)
    assert _dir_hashes(case_dir) == before, "切周期企图必须零写盘"
    assert _leftovers(workspaces) == []


def test_period_switch_over_http_returns_422(client: TestClient, settings: Settings) -> None:
    _create_case_via_excel(client)
    case_dir = settings.workspaces_dir / CASE_ID
    before = _dir_hashes(case_dir)
    switched = _set_project_cell(_template(), "评价周期", "每月")

    switched_preview = _excel_post(client, switched, dry_run=True, target=CASE_ID)
    assert switched_preview.status_code == 200, switched_preview.text
    assert switched_preview.json()["valid"] is False
    token = str(switched_preview.json()["previewToken"])
    response = _excel_post(client, switched, dry_run=False, target=CASE_ID, token=token)
    assert response.status_code == 422, response.text
    assert response.json()["errorCode"] == "PERIOD_SWITCH_NOT_ALLOWED_IN_EXCEL_UPDATE"
    assert _dir_hashes(case_dir) == before
    assert not settings.db_path.exists(), "#30 不得建库"


# ---------------------------------------------------------------------------
# 6. 旧 4A 模板保留既有口径 / 换算参数
# ---------------------------------------------------------------------------


def test_old_template_update_keeps_existing_overlap_status_and_period_conversion(
    tmp_path: Path,
) -> None:
    workspaces = tmp_path / "workspaces"
    template = _template()
    _engine_create(workspaces, template)
    case_dir = workspaces / CASE_ID
    case_yaml = case_dir / "case.yaml"
    before_meta = case_builder.yaml.safe_load(case_yaml.read_text(encoding="utf-8"))
    assert before_meta.get("prFtOverlapStatus")
    # 既有案例已配置换算参数（旧模板更新不得覆盖 / 清空）
    before_meta["periodConversion"] = {
        "shiftsPerDay": 2.0,
        "daysPerWeek": 5.0,
        "weeksPerMonth": 4.0,
        "monthsPerYear": 12.0,
        "daysPerYear": 240.0,
    }
    case_yaml.write_text(
        case_builder.yaml.safe_dump(
            before_meta, allow_unicode=True, sort_keys=False, default_flow_style=False
        ),
        encoding="utf-8",
    )
    assert before_meta.get("periodConversion")

    old_template = _clear_rule_optional_cells(
        _clear_project_cells(
            template,
            (*PROJECT_OPTIONAL_HEADERS, "周期工时(h)", "年周期数"),
        )
    )
    preview = _engine_preview(workspaces, old_template)
    assert preview["valid"] is True, preview["issues"]
    import_excel(
        old_template,
        filename="old-4a.xlsx",
        workspaces_dir=workspaces,
        dry_run=False,
        mode="update_anchors",
        target_case_id=CASE_ID,
        preview_token=str(preview["previewToken"]),
    )

    after_meta = case_builder.yaml.safe_load(case_yaml.read_text(encoding="utf-8"))
    assert after_meta["prFtOverlapStatus"] == before_meta["prFtOverlapStatus"]
    assert after_meta["periodConversion"] == before_meta["periodConversion"]
    assert after_meta["defaultPhysicalFlowScope"] == before_meta["defaultPhysicalFlowScope"]
    assert after_meta["defaultRankingMetric"] == before_meta["defaultRankingMetric"]
    assert after_meta["evaluationPeriod"] == before_meta["evaluationPeriod"]
    assert validate_case_package(case_dir) == []


# ---------------------------------------------------------------------------
# 7. 预检 / 422 / 409 / 403 零建库、零父目录
# ---------------------------------------------------------------------------


def test_preview_and_failures_never_create_parent_dir_or_sqlite(tmp_path: Path) -> None:
    missing_parent = tmp_path / "nonexistent"
    settings = Settings(
        project_root=PROJECT_ROOT,
        benchmarks_dir=PROJECT_ROOT / "cases" / "benchmarks",
        examples_dir=PROJECT_ROOT / "cases" / "examples",
        workspaces_dir=tmp_path / "workspaces",
        db_path=missing_parent / "layout.db",
    )
    app.dependency_overrides[get_settings] = lambda: settings
    try:
        with TestClient(app) as client:
            _create_case_via_excel(client)
            data = _template()

            preview = _excel_post(client, data, dry_run=True, target=CASE_ID)
            assert preview.status_code == 200, preview.text

            missing_token = _excel_post(client, data, dry_run=False, target=CASE_ID)
            assert missing_token.status_code == 422
            assert missing_token.json()["errorCode"] == "PREVIEW_TOKEN_REQUIRED"

            token = str(preview.json()["previewToken"])
            uploaded = client.post(
                f"/api/cases/{CASE_ID}/assets/floorplan",
                files={"file": ("floor.png", _png_bytes(), "image/png")},
            )
            assert uploaded.status_code == 201, uploaded.text
            stale = _excel_post(client, data, dry_run=False, target=CASE_ID, token=token)
            assert stale.status_code == 409
            assert stale.json()["errorCode"] == "PREVIEW_STALE"

            readonly = _excel_post(
                client, data, dry_run=True, target="bm_mfg_wh_01"
            )
            assert readonly.status_code == 403
            assert readonly.json()["errorCode"] == "FORBIDDEN_READONLY_BENCHMARK"
    finally:
        app.dependency_overrides.clear()

    assert not missing_parent.exists(), "不得创建数据库父目录"
    assert list(tmp_path.rglob("*.db")) == [], "不得创建 SQLite 文件"


# ---------------------------------------------------------------------------
# 8. 事务失败原子性：暂存清理 + 目标目录逐字节不变
# ---------------------------------------------------------------------------


def test_staging_validation_failure_cleans_staging_and_keeps_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspaces = tmp_path / "workspaces"
    template = _template()
    _engine_create(workspaces, template)
    case_dir = workspaces / CASE_ID
    before = _dir_hashes(case_dir)
    token = str(_engine_preview(workspaces, _set_project_cell(template, "年周期数", 300))["previewToken"])

    monkeypatch.setattr(
        case_builder,
        "validate_case_package",
        lambda _path: [ContractIssue(code="INJECTED", path="case.yaml", message="注入的契约问题")],
    )
    with pytest.raises(ContractViolationError):
        import_excel(
            _set_project_cell(template, "年周期数", 300),
            filename="mutated.xlsx",
            workspaces_dir=workspaces,
            dry_run=False,
            mode="update_anchors",
            target_case_id=CASE_ID,
            preview_token=token,
        )
    assert _dir_hashes(case_dir) == before, "目标目录全文件 SHA-256 必须不变"
    assert _leftovers(workspaces) == [], "暂存目录必须清理"


def test_replace_failure_before_landing_keeps_target_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspaces = tmp_path / "workspaces"
    template = _template()
    _engine_create(workspaces, template)
    case_dir = workspaces / CASE_ID
    before = _dir_hashes(case_dir)
    mutated = _set_project_cell(template, "年周期数", 300)
    token = str(_engine_preview(workspaces, mutated)["previewToken"])

    def boom(_staging: Path, _target: Path) -> None:
        raise OSError("模拟替换前异常")

    monkeypatch.setattr(case_builder, "_land_staging", boom)
    with pytest.raises(OSError):
        import_excel(
            mutated,
            filename="mutated.xlsx",
            workspaces_dir=workspaces,
            dry_run=False,
            mode="update_anchors",
            target_case_id=CASE_ID,
            preview_token=token,
        )
    assert _dir_hashes(case_dir) == before
    assert _leftovers(workspaces) == []


# ---------------------------------------------------------------------------
# 9. 19 个工作区写盘路由覆盖同一把锁
# ---------------------------------------------------------------------------

ROUTE_LEVEL_LOCKED: tuple[tuple[str, str], ...] = (
    ("POST", "/api/cases/{case_id}/assets/floorplan"),
    ("DELETE", "/api/cases/{case_id}"),
    ("POST", "/api/cases/{case_id}/scenarios/{scenario_id}/clone"),
    ("DELETE", "/api/cases/{case_id}/scenarios/{scenario_id}"),
    ("PUT", "/api/cases/{case_id}/scenarios/{scenario_id}/views/layout_2d"),
    ("PUT", "/api/cases/{case_id}/scenarios/{scenario_id}/views/heatmap_viz"),
    ("POST", "/api/cases/{case_id}/scenarios/{scenario_id}/elements/station"),
    ("POST", "/api/cases/{case_id}/scenarios/{scenario_id}/elements/flow"),
    ("DELETE", "/api/cases/{case_id}/scenarios/{scenario_id}/elements/station/{role_id}"),
    ("DELETE", "/api/cases/{case_id}/scenarios/{scenario_id}/elements/flow/{flow_id}"),
    ("PUT", "/api/cases/{case_id}/scenarios/{scenario_id}/elements/from-to-matrix"),
    ("PUT", "/api/cases/{case_id}/scenarios/{scenario_id}/views/solver_opt"),
    ("POST", "/api/jobs/{job_id}/candidates/{rank}/adopt"),
    ("POST", "/api/cases/{case_id}/scenarios/{scenario_id}/import/hexaly-excel"),
    ("POST", "/api/cases/{case_id}/scenarios/{scenario_id}/import/dxf"),
    ("POST", "/api/cases/{case_id}/scenarios/{scenario_id}/import/simio"),
)

ENGINE_LEVEL_LOCKED: tuple[tuple[str, str], ...] = (
    ("POST", "/api/cases"),
    ("POST", "/api/cases/import/excel"),
    ("POST", "/api/cases/import/cdm-uns"),
)


def test_nineteen_workspace_write_routes_take_the_same_case_lock() -> None:
    routes = [
        route
        for route in app.routes
        if getattr(route, "path", "").startswith("/api") and getattr(route, "methods", None)
    ]
    locked_names = {"workspace_write_lock", "adopt_workspace_write_lock"}

    for method, path in ROUTE_LEVEL_LOCKED:
        matches = [route for route in routes if route.path == path and method in route.methods]
        assert matches, f"路由不存在：{method} {path}"
        names = {
            dependency.dependency.__name__
            for dependency in matches[0].dependencies
            if getattr(dependency, "dependency", None) is not None
        }
        assert locked_names & names, f"{method} {path} 未接入工作区写锁：{names}"

    for method, path in ENGINE_LEVEL_LOCKED:
        assert any(route.path == path and method in route.methods for route in routes), (
            f"路由不存在：{method} {path}"
        )

    assert len(ROUTE_LEVEL_LOCKED) + len(ENGINE_LEVEL_LOCKED) == 19

    # 引擎层：整包写入 / 更新事务 / Excel 提交路径本身加锁，CDM_UNS 快照经由同一批受锁函数落盘
    assert "workspace_case_write_lock" in inspect.getsource(case_builder.write_case_package)
    assert "workspace_case_write_lock" in inspect.getsource(case_builder.update_workspace_case_anchors)
    assert "workspace_case_write_lock" in inspect.getsource(excel_importer.import_excel)
    snapshot_source = inspect.getsource(cdm_uns_adapter.import_snapshot)
    assert "write_case_package" in snapshot_source or "update_workspace_case_anchors" in snapshot_source


def test_lock_is_keyed_by_canonical_path_and_reentrant(tmp_path: Path) -> None:
    target = tmp_path / "case"
    target.mkdir()
    assert canonical_case_key(target) == canonical_case_key(target / ".." / "case")

    with workspace_case_write_lock(target) as acquired:
        assert acquired is True
        with workspace_case_write_lock(target, blocking=False) as reentrant:
            assert reentrant is True, "同一线程必须可重入"

    holder_ready = threading.Event()
    release = threading.Event()

    def hold() -> None:
        with workspace_case_write_lock(target):
            holder_ready.set()
            release.wait(timeout=30)

    thread = threading.Thread(target=hold)
    thread.start()
    holder_ready.wait(timeout=30)
    try:
        with workspace_case_write_lock(target, blocking=False) as acquired:
            assert acquired is False, "另一线程持锁时非阻塞获取必须失败"
    finally:
        release.set()
        thread.join(timeout=30)


# ---------------------------------------------------------------------------
# 10. 启动期单 worker 门禁
# ---------------------------------------------------------------------------


def test_worker_env_gate_rejects_multi_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("WEB_CONCURRENCY", "UVICORN_WORKERS"):
        monkeypatch.setenv(key, "2")
        with pytest.raises(RuntimeError) as excinfo:
            assert_single_worker_config()
        assert "单 worker 部署门禁" in str(excinfo.value)
        assert key in str(excinfo.value)

        monkeypatch.setenv(key, "1")
        assert_single_worker_config()

        monkeypatch.setenv(key, "abc")
        with pytest.raises(RuntimeError):
            assert_single_worker_config()
        monkeypatch.delenv(key)

    monkeypatch.setenv("WEB_CONCURRENCY", "2")
    with pytest.raises(RuntimeError) as excinfo:
        with TestClient(app):
            pass
    assert "拒绝启动" in str(excinfo.value)


def test_same_process_refcount_allows_multiple_lifespans(tmp_path: Path) -> None:
    workspaces = tmp_path / "workspaces"
    workspaces.mkdir()
    key = acquire_workspaces_process_lock(workspaces)
    second = acquire_workspaces_process_lock(workspaces)
    assert key == second
    release_workspaces_process_lock(second)
    release_workspaces_process_lock(key)
    # 释放后可再次获取（引用计数归零）
    again = acquire_workspaces_process_lock(workspaces)
    release_workspaces_process_lock(again)


def test_second_process_on_same_workspaces_dir_is_rejected(tmp_path: Path) -> None:
    workspaces = tmp_path / "workspaces"
    workspaces.mkdir()
    script = tmp_path / "hold_lock.py"
    script.write_text(
        "import sys, time\n"
        "from pathlib import Path\n"
        "from web.api.main import acquire_workspaces_process_lock\n"
        "acquire_workspaces_process_lock(Path(sys.argv[1]))\n"
        "print('LOCKED', flush=True)\n"
        "time.sleep(60)\n",
        encoding="utf-8",
    )
    env = {**os.environ, "PYTHONPATH": str(PROJECT_ROOT), "PYTHONUTF8": "1"}

    first = subprocess.Popen(  # noqa: S603
        [sys.executable, str(script), str(workspaces)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        # 子进程以 PYTHONUTF8=1 输出 UTF-8；父进程必须显式按 UTF-8 解码，
        # 否则 Windows 默认 GBK 环境会在读取 stderr 时抛 UnicodeDecodeError
        encoding="utf-8",
        env=env,
        cwd=str(PROJECT_ROOT),
    )
    try:
        assert first.stdout is not None
        assert first.stdout.readline().strip() == "LOCKED"
        second = subprocess.run(  # noqa: S603
            [sys.executable, str(script), str(workspaces)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            cwd=str(PROJECT_ROOT),
            timeout=180,
        )
        assert second.returncode != 0
        assert "单 worker 部署门禁" in second.stderr
        assert "已被另一个工作进程持有排他锁" in second.stderr
    finally:
        first.terminate()
        first.wait(timeout=60)

    lock_path = workspaces_lock_path(workspaces)
    assert lock_path.parent == Path(tempfile.gettempdir()), "锁文件必须放系统临时目录"
    assert PROJECT_ROOT not in lock_path.parents, "锁文件不得污染 output/"
    assert not list((PROJECT_ROOT / "output").rglob("*.lock")) if (PROJECT_ROOT / "output").is_dir() else True


# ---------------------------------------------------------------------------
# 11. 真实回执不覆盖 + 治理 / Simio 三方失效闭环
# ---------------------------------------------------------------------------


def test_receipts_preserved_and_governance_simio_invalidated_after_update(
    client: TestClient, settings: Settings
) -> None:
    _create_case_via_excel(client)
    case_dir = settings.workspaces_dir / CASE_ID

    # ① #08 持久化旧回执（SQLite 行数 N 与旧回执原始 JSON 字节）
    scenario = client.get(f"/api/cases/{CASE_ID}/scenarios/{SCENARIO_ID}").json()
    saved = client.put(
        f"/api/cases/{CASE_ID}/scenarios/{SCENARIO_ID}/views/layout_2d",
        json=_moved_layout(scenario["views"]["layout_2d"]),
    )
    assert saved.status_code == 200, saved.text
    old_effective_config = str(saved.json()["inputHashes"].get("effectiveConfigSha256") or "")
    receipts = client.get(f"/api/cases/{CASE_ID}/receipts").json()
    assert len(receipts) == 1
    old_receipt_id = str(receipts[0]["receipt_id"])
    old_payload = _receipt_payload(settings.db_path, old_receipt_id)
    rows_before = _receipt_count(settings.db_path)

    # ② #24 治理审查 + 全部必答条目签认（gateStatus=cleared）
    review = client.post(f"/api/cases/{CASE_ID}/scenarios/{SCENARIO_ID}/governance/review", json={})
    assert review.status_code == 201, review.text
    review_id = str(review.json()["reviewId"])
    for finding in review.json()["mandatoryFindingIds"]:
        ack = client.post(
            f"/api/governance/reviews/{review_id}/acknowledge",
            json={
                "findingId": finding,
                "action": "waive_with_evidence",
                "rationale": "已附工程部报价与安全评估依据。",
                "signerName": "李四",
            },
        )
        assert ack.status_code == 200, ack.text
    assert ack.json()["gateStatus"] == "cleared"
    assert client.get(f"/api/governance/reviews/{review_id}").json()["isStale"] is False

    # ③ #51 Simio 校准落盘且 isStale=False
    exported = client.post(
        f"/api/cases/{CASE_ID}/scenarios/{SCENARIO_ID}/export/simio",
        json={"format": "json", "flowScope": "legacy_all_sum"},
    )
    assert exported.status_code == 200, exported.text
    layout = json.loads(
        (case_dir / "scenarios" / SCENARIO_ID / "views" / "layout_2d.json").read_text(encoding="utf-8")
    )
    anchors = json.loads((case_dir / "anchors.json").read_text(encoding="utf-8"))
    raw = json.dumps(
        _simio_payload(
            exported.json()["inputHashes"],
            edge_ids=[str(edge["edgeId"]) for edge in (layout.get("aisleGraph") or {}).get("edges", [])],
            equipment_ids=[
                str(item["id"]) for item in anchors.get("handlingEquipmentProfiles", []) or []
            ],
        ),
        ensure_ascii=False,
    ).encode("utf-8")
    imported = client.post(
        f"/api/cases/{CASE_ID}/scenarios/{SCENARIO_ID}/import/simio",
        files={"file": ("simio.json", raw, "application/json")},
        data={"dryRun": "false", "flowScope": "legacy_all_sum"},
    )
    assert imported.status_code == 200, imported.text
    compare_before = client.post(
        f"/api/cases/{CASE_ID}/compare",
        json={"scenarioIds": [SCENARIO_ID], "flowScope": "legacy_all_sum"},
    ).json()
    assert compare_before["simioByScenario"][SCENARIO_ID]["isStale"] is False

    # ④ #30 预检 + 正式更新（改年周期数 → 生效配置变化）
    updated = _set_project_cell(_template(), "年周期数", 300)
    token = str(_preview_body(client, updated)["previewToken"])
    committed = _excel_post(client, updated, dry_run=False, target=CASE_ID, token=token)
    assert committed.status_code == 200, committed.text
    summary = committed.json()["receiptSummary"]
    assert summary["policyVersion"]
    assert summary["configSnapshot"]
    assert summary["metricSummary"]
    assert summary["inputHashes"]["effectiveConfigSha256"]
    if old_effective_config:
        assert summary["inputHashes"]["effectiveConfigSha256"] != old_effective_config
    assert _receipt_count(settings.db_path) == rows_before, "#30 不得写 SQLite 回执行"

    # ⑤ 立即查 #27 治理转 stale、#10 / #23 Simio isStale=True
    stale_review = client.get(f"/api/governance/reviews/{review_id}").json()
    assert stale_review["isStale"] is True
    assert stale_review["gateStatus"] == "stale"
    compare_after = client.post(
        f"/api/cases/{CASE_ID}/compare",
        json={"scenarioIds": [SCENARIO_ID], "flowScope": "legacy_all_sum"},
    ).json()
    assert compare_after["simioByScenario"][SCENARIO_ID]["isStale"] is True
    congestion = client.post(
        f"/api/cases/{CASE_ID}/scenarios/{SCENARIO_ID}/congestion",
        json={"flowScope": "legacy_all_sum"},
    )
    assert congestion.status_code == 200, congestion.text
    assert congestion.json()["calibration"]["isStale"] is True

    # ⑥ 再次 #08 持久化新回执：行数 N+1、新旧回执编号不同、旧回执正文逐字节未覆盖
    scenario_after = client.get(f"/api/cases/{CASE_ID}/scenarios/{SCENARIO_ID}").json()
    saved_again = client.put(
        f"/api/cases/{CASE_ID}/scenarios/{SCENARIO_ID}/views/layout_2d",
        json=_moved_layout(scenario_after["views"]["layout_2d"], dx=0.25),
    )
    assert saved_again.status_code == 200, saved_again.text
    assert _receipt_count(settings.db_path) == rows_before + 1
    receipts_after = client.get(f"/api/cases/{CASE_ID}/receipts").json()
    new_ids = {str(item["receipt_id"]) for item in receipts_after}
    assert old_receipt_id in new_ids
    assert len(new_ids) == rows_before + 1
    assert new_ids - {old_receipt_id}, "必须产生新的回执编号"
    assert _receipt_payload(settings.db_path, old_receipt_id) == old_payload, "旧回执正文不得被覆盖"
    assert validate_case_package(case_dir) == []
    assert _leftovers(settings.workspaces_dir) == []
