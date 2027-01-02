"""阶段 6A-1 任务三：Layout ↔ Simio 双向桥与 ``simio_runs`` 单测。

覆盖：导出包与 6 页签 Excel、``include_realistic`` 空驶附加、回传预检零写盘、
``EDGE_NOT_FOUND`` / ``EQUIPMENT_NOT_FOUND`` / ``SOURCE_HASH_MISMATCH``、
草稿两阶段写回过冻结 Schema、``simio_runs`` 落库与 ``isStale`` 判定、只读基准拒绝写回。

写回用例只操作 ``tmp_path`` 下的案例副本，基准案例包零改动。
"""

from __future__ import annotations

import io
import json
import shutil
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from conftest import LEGACY_FLOW_SCOPE, with_flow_scope  # 阶段 7A-1 历史轨显式口径
from openpyxl import load_workbook

from engine.adapters.simio_bridge import (
    EXCEL_SHEETS,
    MAX_SIMIO_FILE_BYTES,
    SimioBridgeError,
    build_simio_package,
    evaluate_calibration_state,
    export_simio_excel_bytes,
    import_simio_results,
)
from engine.contracts import compute_input_hashes, validate_view
from engine.parsers.case_loader import CasePackage, ScenarioPackage, load_case
from engine.solvers import sensitivity
from engine.solvers.evaluator import resolve_effective_config
from engine.storage.sqlite_store import LayoutStore

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CASE_ID = "bm_mfg_wh_01"
BENCHMARK_CASE = PROJECT_ROOT / "cases" / "benchmarks" / CASE_ID
SCENARIO_ID = "s01_baseline"


@pytest.fixture(scope="module")
def case() -> CasePackage:
    # 阶段 7A-1 历史轨：显式 legacy_all_sum（内存副本，不改磁盘与冻结资产）
    return with_flow_scope(load_case(BENCHMARK_CASE), LEGACY_FLOW_SCOPE)


@pytest.fixture(scope="module")
def scenario(case: CasePackage) -> ScenarioPackage:
    return case.scenario(SCENARIO_ID)


@pytest.fixture()
def draft_case(tmp_path: Path) -> CasePackage:
    """把基准案例整包复制到 ``tmp_path`` 作为可写草稿。"""
    target = tmp_path / "case"
    shutil.copytree(BENCHMARK_CASE, target)
    # 阶段 7A-1 历史轨：显式 legacy_all_sum（内存副本）
    return with_flow_scope(load_case(target), LEGACY_FLOW_SCOPE)


def _valid_payload(hashes: dict[str, Any]) -> dict[str, Any]:
    return {
        "meta": {
            "sourceRunId": "simio-run-6a1",
            "modelVersion": "Simio 15.2",
            "sourceTimestamp": "2026-12-27T10:00:00+08:00",
        },
        "inputHashes": hashes,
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


def _bytes(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def test_build_package_and_excel_sheets(case: CasePackage, scenario: ScenarioPackage) -> None:
    """导出包含真实避障距离矩阵、输入指纹与 6 页签 Excel。"""
    package = build_simio_package(case, scenario)

    meta = package["meta"]
    assert meta["caseId"] == CASE_ID
    assert meta["scenarioId"] == SCENARIO_ID
    assert meta["engineVersion"] == "0.1.0"
    assert meta["periodWorkHours"] == pytest.approx(8.0)
    # 阶段 7A-1 迁移登记：inputHashes 契约向后兼容扩展为 9 键
    # （新增 effectiveConfigSha256 / demandOverrideSha256）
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
    assert package["logisticsScope"]["isLegacyReplay"] is True
    assert package["desSimConfig"] is None

    stations = package["stations"]
    assert len(stations) == 8
    assert stations[0]["displayName"] == "收货月台"
    assert stations[0]["spaceClass"] == "dock"
    assert stations[0]["widthM"] == pytest.approx(4.0)

    matrix = package["distanceMatrix"]
    assert len(matrix) == 8 * 7
    assert all(row["fromRoleId"] != row["toRoleId"] for row in matrix)
    reachable = [row for row in matrix if row["reachable"]]
    assert reachable
    for row in reachable:
        assert row["actualDistanceM"] >= row["euclidDistanceM"] - 1e-6
        assert row["edgeCount"] >= 0
    # 基准流线 pr-01（收货月台 → 原料货架区）实际距离与阶段 1 口径一致
    pr01 = next(
        row for row in matrix if row["fromRoleId"] == "role-dock-in" and row["toRoleId"] == "role-wh-raw"
    )
    assert pr01["actualDistanceM"] == pytest.approx(12.0)

    demands = package["demands"]
    assert len(demands) == 12
    assert all(row["flowType"] != "subjective_opinion" for row in demands)
    assert demands[0]["tripsPerPeriod"] == pytest.approx(20.0)

    assert len(package["equipment"]) == 2
    assert package["aisleGraph"]["edges"]
    assert package["aisleGraph"]["nodes"]

    workbook = load_workbook(io.BytesIO(export_simio_excel_bytes(package)))
    assert tuple(workbook.sheetnames) == EXCEL_SHEETS
    assert workbook["工位清单"].max_row == len(stations) + 1
    assert workbook["通道距离矩阵"].max_row == len(matrix) + 1
    assert workbook["搬运需求清单"].max_row == len(demands) + 1


def test_package_with_realistic_appends_empty_trips(
    case: CasePackage, scenario: ScenarioPackage
) -> None:
    """``include_realistic=True`` 时需求清单附带有效车次与空驶趟次。"""
    package = build_simio_package(
        case, scenario, include_realistic=True, load_factor=0.75, empty_return_ratio=0.5
    )
    pr01 = next(row for row in package["demands"] if row["flowId"] == "flow-pr-01")
    assert pr01["effectiveTrips"] == pytest.approx(27.0)
    assert pr01["emptyTrips"] == pytest.approx(13.5)
    # 阶段 5A–6A 审计 P1-04：单趟回程距离与周期累计空驶距离并列，避免误用
    assert pr01["emptyLegDistanceM"] == pytest.approx(12.0)
    assert pr01["emptyDistanceM"] == pytest.approx(13.5 * 12.0)
    assert pr01["emptyReturnUnreachable"] is False


def test_import_dry_run_zero_write(case: CasePackage, scenario: ScenarioPackage) -> None:
    """预检零写盘零入库，且拥堵预演显示校准后不再是未批准假设。"""
    payload = _valid_payload(compute_input_hashes(case.case_dir, scenario.scenario_dir))
    result = import_simio_results(case, scenario, _bytes(payload), dry_run=True)

    assert result["valid"] is True
    assert result["issues"] == []
    assert result["persisted"] is False
    assert result["runId"] is None
    assert not (Path(scenario.scenario_dir) / "views" / "des_sim.json").exists()

    preview = result["congestionPreview"]
    assert preview["before"]["hasDesSim"] is False
    assert preview["before"]["isUnapprovedAssumption"] is True
    # 未携带 effectiveConfigSha256 的回传不会生效：after 维持实际生效状态，假设试算在 hypotheticalAfter
    assert preview["effectiveWillApply"] is False
    assert preview["after"]["hasDesSim"] is False
    assert preview["after"]["isUnapprovedAssumption"] is True
    assert preview["hypotheticalAfter"]["hasDesSim"] is True
    assert preview["hypotheticalAfter"]["isUnapprovedAssumption"] is False
    assert preview["hypotheticalAfter"]["maxRhoPeak"] > 0

    assert result["dynamicMetrics"]["dailyThroughput"] == pytest.approx(320.0)
    assert result["dynamicMetrics"]["vehicleWaitPctByEquipment"] == {"eqp-forklift-2t": 12.5}
    # 白名单封口后的 des_sim 只保留 7 个契约字段
    assert set(result["desSim"]) == {
        "viewDomain",
        "schemaVersion",
        "shiftCalendar",
        "peakFactor",
        "aisleCapacities",
        "equipmentReliability",
        "replicationCount",
    }


def test_import_reports_edge_and_equipment_not_found(
    case: CasePackage, scenario: ScenarioPackage
) -> None:
    """非法通道段 / 设备分别报 ``EDGE_NOT_FOUND`` / ``EQUIPMENT_NOT_FOUND`` 并阻断写回。"""
    payload = _valid_payload(compute_input_hashes(case.case_dir, scenario.scenario_dir))
    payload["desSim"]["aisleCapacities"][0]["edgeId"] = "e-not-exist"
    payload["desSim"]["equipmentReliability"][0]["equipmentId"] = "eqp-unknown"

    result = import_simio_results(case, scenario, _bytes(payload), dry_run=True)
    codes = {issue["code"] for issue in result["issues"]}
    assert result["valid"] is False
    assert "EDGE_NOT_FOUND" in codes
    assert "EQUIPMENT_NOT_FOUND" in codes
    assert result["congestionPreview"]["after"] is None

    with pytest.raises(SimioBridgeError) as excinfo:
        import_simio_results(case, scenario, _bytes(payload), dry_run=False)
    assert excinfo.value.error_code == "SIMIO_VALIDATION_FAILED"
    assert not (Path(scenario.scenario_dir) / "views" / "des_sim.json").exists()


def test_tampered_source_hash_only_warns(
    case: CasePackage, scenario: ScenarioPackage
) -> None:
    """篡改输入指纹只记 ``SOURCE_HASH_MISMATCH`` 告警，不阻塞预检。"""
    payload = _valid_payload(compute_input_hashes(case.case_dir, scenario.scenario_dir))
    payload["inputHashes"]["anchorSha256"] = "0" * 64

    result = import_simio_results(case, scenario, _bytes(payload), dry_run=True)
    assert result["valid"] is True
    assert any("SOURCE_HASH_MISMATCH" in warning for warning in result["warnings"])
    assert result["congestionPreview"]["after"] is not None


def test_missing_des_sim_is_validation_failure(
    case: CasePackage, scenario: ScenarioPackage
) -> None:
    """``desSim`` 缺失记 ``DES_SIM_MISSING``，提交阶段抛 ``SIMIO_VALIDATION_FAILED``。"""
    result = import_simio_results(case, scenario, _bytes({"meta": {}}), dry_run=True)
    assert result["valid"] is False
    assert result["issues"][0]["code"] == "DES_SIM_MISSING"

    with pytest.raises(SimioBridgeError) as excinfo:
        import_simio_results(case, scenario, _bytes({"meta": {}}), dry_run=False)
    assert excinfo.value.error_code == "SIMIO_VALIDATION_FAILED"


def test_oversized_and_malformed_payloads(case: CasePackage, scenario: ScenarioPackage) -> None:
    """超 5 MB 转 413、非法 JSON 转 400。"""
    with pytest.raises(SimioBridgeError) as too_large:
        import_simio_results(case, scenario, b"x" * (MAX_SIMIO_FILE_BYTES + 1), dry_run=True)
    assert too_large.value.error_code == "FILE_TOO_LARGE"

    with pytest.raises(SimioBridgeError) as malformed:
        import_simio_results(case, scenario, b"{not-json", dry_run=True)
    assert malformed.value.error_code == "INVALID_SIMIO_PAYLOAD"


def test_read_only_benchmark_refuses_commit(
    case: CasePackage, scenario: ScenarioPackage
) -> None:
    """只读基准在提交阶段拒绝写回（接口层另有 403 门禁）。"""
    payload = _valid_payload(compute_input_hashes(case.case_dir, scenario.scenario_dir))
    with pytest.raises(SimioBridgeError) as excinfo:
        import_simio_results(case, scenario, _bytes(payload), dry_run=False, is_read_only=True)
    assert excinfo.value.error_code == "FORBIDDEN_READONLY_BENCHMARK"
    assert not (Path(scenario.scenario_dir) / "views" / "des_sim.json").exists()


def test_commit_writes_draft_and_persists_run(draft_case: CasePackage, tmp_path: Path) -> None:
    """草稿写回过冻结 Schema、落库 ``simio_runs``，重跑拥堵即为已校准状态。

    阶段 7A-1 第二次复审改动说明（**显式记录，非静默放宽断言**）：
    未核验（缺 ``effectiveConfigSha256`` / ``demandOverrideSha256``）回传不再写入生效视图
    ``views/des_sim.json``，只独立留档；因此本用例改为**已核验对照组**——按当前生效配置
    声明完整指纹后再导入，断言强度与原先一致（生效视图写入 + 拥堵采用 Simio 校准）。
    未核验导入的阻断与留档行为由 ``tests/test_7a1_rework2.py`` 第 5 节覆盖。
    """
    scenario = draft_case.scenario(SCENARIO_ID)
    scenario_dir = Path(scenario.scenario_dir)
    effective = resolve_effective_config(draft_case, scenario)["effectiveConfigSha256"]
    payload = _valid_payload(
        compute_input_hashes(
            draft_case.case_dir, scenario_dir, effective_config_sha256=effective
        )
    )

    store = LayoutStore(tmp_path / "layout.db")
    try:
        result = import_simio_results(
            draft_case, scenario, _bytes(payload), dry_run=False, store=store
        )
        assert result["persisted"] is True
        assert result["runId"]
        assert result["inputHashes"]["desViewSha256"] is not None

        des_sim_path = scenario_dir / "views" / "des_sim.json"
        assert des_sim_path.exists()
        written = json.loads(des_sim_path.read_text(encoding="utf-8"))
        assert validate_view(written, "des_sim", draft_case.anchors, root_path="views/des_sim.json") == []

        row = store.latest_simio_run(CASE_ID, SCENARIO_ID)
        assert row is not None
        assert row["runId"] == result["runId"]
        assert row["sourceRunId"] == "simio-run-6a1"
        assert row["modelVersion"] == "Simio 15.2"
        assert row["payload"]["dynamicMetrics"]["avgWip"] == pytest.approx(18.5)
        assert len(store.list_simio_runs(CASE_ID)) == 1
        assert store.list_simio_runs(CASE_ID, "s02_improved") == []
    finally:
        store.close()

    reloaded = with_flow_scope(load_case(draft_case.case_dir), LEGACY_FLOW_SCOPE)
    report = sensitivity.congestion(reloaded, reloaded.scenario(SCENARIO_ID))
    assert report["hasDesSim"] is True
    assert report["assumptions"]["isUnapprovedAssumption"] is False
    assert report["assumptions"]["peakFactor"] == pytest.approx(1.35)
    assert report["assumptions"]["capacitySource"] == "des_sim"
    assert report["equipmentReliability"][0]["equipmentId"] == "eqp-forklift-2t"


def test_bound_hashes_detect_layout_change(draft_case: CasePackage, tmp_path: Path) -> None:
    """改草稿布局后，与 ``simio_runs`` 绑定的指纹不一致即判定 ``isStale``。"""
    scenario = draft_case.scenario(SCENARIO_ID)
    scenario_dir = Path(scenario.scenario_dir)
    bound = compute_input_hashes(draft_case.case_dir, scenario_dir)

    store = LayoutStore(tmp_path / "layout.db")
    try:
        import_simio_results(
            draft_case,
            scenario,
            _bytes(_valid_payload(bound)),
            dry_run=False,
            store=store,
        )
        row = store.latest_simio_run(CASE_ID, SCENARIO_ID)
        assert row is not None
        assert row["anchorSha256"] == bound["anchorSha256"]
        assert row["layoutSha256"] == bound["layout2dViewSha256"]

        layout_path = scenario_dir / "views" / "layout_2d.json"
        layout = json.loads(layout_path.read_text(encoding="utf-8"))
        layout["placements"][0]["posX"] = float(layout["placements"][0]["posX"]) + 0.5
        layout_path.write_text(json.dumps(layout, ensure_ascii=False, indent=2), encoding="utf-8")

        after = compute_input_hashes(draft_case.case_dir, scenario_dir)
        assert after["layout2dViewSha256"] != bound["layout2dViewSha256"]
        is_stale = row["anchorSha256"] != after["anchorSha256"] or row["layoutSha256"] != after[
            "layout2dViewSha256"
        ]
        assert is_stale is True
        # 布局改动后案例包仍需通过契约校验（仅平移一个工位）
        with_flow_scope(load_case(draft_case.case_dir), LEGACY_FLOW_SCOPE)
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 阶段 5A–6A 审计 P1-02：来源指纹保留（旧包重提不得洗白）
# ---------------------------------------------------------------------------


def test_p102_old_package_keeps_source_fingerprint_and_stays_stale(
    draft_case: CasePackage, tmp_path: Path
) -> None:
    """布局 A 的仿真包重新提交给布局 B：绑定指纹仍为来源 A，必须持续判定过期。"""
    scenario = draft_case.scenario(SCENARIO_ID)
    scenario_dir = Path(scenario.scenario_dir)
    hashes_a = compute_input_hashes(draft_case.case_dir, scenario_dir)
    raw = _bytes(_valid_payload(hashes_a))

    store = LayoutStore(tmp_path / "layout.db")
    try:
        first = import_simio_results(draft_case, scenario, raw, dry_run=False, store=store)
        assert first["persisted"] is True
        assert first["hasSourceHashMismatch"] is False
        assert first["sourceInputHashes"]["layout2dViewSha256"] == hashes_a["layout2dViewSha256"]

        # 布局改为 B
        layout_path = scenario_dir / "views" / "layout_2d.json"
        layout = json.loads(layout_path.read_text(encoding="utf-8"))
        layout["placements"][0]["posX"] = float(layout["placements"][0]["posX"]) + 0.5
        layout_path.write_text(json.dumps(layout, ensure_ascii=False, indent=2), encoding="utf-8")
        reloaded = with_flow_scope(load_case(draft_case.case_dir), LEGACY_FLOW_SCOPE)
        hashes_b = compute_input_hashes(reloaded.case_dir, scenario_dir)
        assert hashes_b["layout2dViewSha256"] != hashes_a["layout2dViewSha256"]

        # 旧包（来源 A）重新提交给布局 B
        second = import_simio_results(
            reloaded, reloaded.scenario(SCENARIO_ID), raw, dry_run=False, store=store
        )
        assert second["persisted"] is True
        assert second["hasSourceHashMismatch"] is True
        assert second["sourceInputHashes"]["layout2dViewSha256"] == hashes_a["layout2dViewSha256"]
        assert second["importedAtHashes"]["layout2dViewSha256"] == hashes_b["layout2dViewSha256"]

        row = store.latest_simio_run(CASE_ID, SCENARIO_ID)
        assert row is not None
        assert row["anchorSha256"] == hashes_a["anchorSha256"]
        assert row["layoutSha256"] == hashes_a["layout2dViewSha256"]
        payload = row["payload"]
        assert payload["sourceInputHashes"]["layout2dViewSha256"] == hashes_a["layout2dViewSha256"]
        assert payload["importedAtHashes"]["layout2dViewSha256"] == hashes_b["layout2dViewSha256"]
        assert payload["hasSourceHashMismatch"] is True

        # 绑定指纹（A）≠ 当前指纹（B）→ 持续过期，绝不洗白
        is_stale = (
            row["anchorSha256"] != hashes_b["anchorSha256"]
            or row["layoutSha256"] != hashes_b["layout2dViewSha256"]
        )
        assert is_stale is True
    finally:
        store.close()


def test_p102_missing_source_fingerprints_never_backfill_current_values(
    draft_case: CasePackage,
) -> None:
    """阶段 7A-1 返修：回传未携带 ``inputHashes`` 时**不得回填当前值**，只读保留为未核验。

    旧实现把当前布局 / 配置摘要写进 ``boundHashes``，等于把当前配置记成历史校准；
    现在未声明即未核验（``isBlocked``），旧客户端按阻断处理。
    """
    scenario = draft_case.scenario(SCENARIO_ID)
    payload = _valid_payload(compute_input_hashes(draft_case.case_dir, scenario.scenario_dir))
    payload.pop("inputHashes")

    result = import_simio_results(draft_case, scenario, _bytes(payload), dry_run=True)
    assert result["valid"] is True
    assert result["sourceInputHashes"] is None
    # 无已知冲突 → 不判过期；但证据缺失 → 未核验且阻断
    assert result["hasSourceHashMismatch"] is False
    assert result["hasUnverifiedConfig"] is True
    assert result["calibrationStatus"] == "unverified"
    assert result["calibrationIsBlocked"] is True
    assert result["boundHashes"] == {}
    assert result["boundHashKeysDeclared"] == []
    assert any("不得作为当前有效校准结果" in warning for warning in result["warnings"])


def test_7a1_calibration_state_distinguishes_declared_states() -> None:
    """统一核验：区分未声明 / 声明无覆盖 / 声明具体摘要，已知冲突优先判过期。"""
    current = {
        "anchorSha256": "a",
        "layout2dViewSha256": "l",
        "effectiveConfigSha256": "c",
        "demandOverrideSha256": None,
    }
    all_keys = ["anchorSha256", "layout2dViewSha256", "effectiveConfigSha256", "demandOverrideSha256"]

    # 声明「无需求覆盖」且当前也无覆盖 → 已核验
    verified = evaluate_calibration_state(
        declared={**current},
        declared_keys=all_keys,
        current_hashes=current,
    )
    assert verified["verificationStatus"] == "verified"
    assert verified["isBlocked"] is False

    # 声明无覆盖但当前新增了覆盖文件 → 已知冲突 → 过期
    added = evaluate_calibration_state(
        declared={**current},
        declared_keys=all_keys,
        current_hashes={**current, "demandOverrideSha256": "d"},
    )
    assert added["verificationStatus"] == "stale"
    assert added["isStale"] is True

    # 旧包缺一项摘要，但另一项已知冲突 → 优先判过期
    partial_conflict = evaluate_calibration_state(
        declared={"anchorSha256": "other", "layout2dViewSha256": "l"},
        declared_keys=["anchorSha256", "layout2dViewSha256"],
        current_hashes=current,
    )
    assert partial_conflict["verificationStatus"] == "stale"
    assert partial_conflict["isStale"] is True
    assert "effectiveConfigSha256" in partial_conflict["missingKeys"]

    # 旧包缺摘要且无冲突 → 未核验（只读保留 + 阻断）
    partial = evaluate_calibration_state(
        declared={"anchorSha256": "a", "layout2dViewSha256": "l"},
        declared_keys=["anchorSha256", "layout2dViewSha256"],
        current_hashes=current,
    )
    assert partial["verificationStatus"] == "unverified"
    assert partial["isStale"] is False
    assert partial["isBlocked"] is True


# ---------------------------------------------------------------------------
# 阶段 5A–6A 审计 P1-03：写盘与 SQLite 落库跨存储失败自动回滚
# ---------------------------------------------------------------------------


class _FailingStore:
    """故障注入：``save_simio_run`` 一律抛 ``sqlite3.OperationalError``。"""

    def save_simio_run(self, payload: dict[str, Any]) -> None:  # noqa: D102 - 故障注入桩
        raise sqlite3.OperationalError("injected failure")


def test_p103_rollback_removes_new_file_when_store_fails(draft_case: CasePackage) -> None:
    """原无 ``des_sim.json`` 时落库失败：异常抛出且磁盘不得残留新文件。"""
    scenario = draft_case.scenario(SCENARIO_ID)
    des_sim_path = Path(scenario.scenario_dir) / "views" / "des_sim.json"
    assert not des_sim_path.exists()

    payload = _valid_payload(compute_input_hashes(draft_case.case_dir, scenario.scenario_dir))
    with pytest.raises(sqlite3.OperationalError):
        import_simio_results(
            draft_case, scenario, _bytes(payload), dry_run=False, store=_FailingStore()
        )
    assert not des_sim_path.exists()


def test_p103_rollback_restores_previous_file_when_store_fails(draft_case: CasePackage) -> None:
    """原有旧 ``des_sim.json``（``peakFactor=1.2``）时落库失败：磁盘内容必须完整回滚。"""
    scenario = draft_case.scenario(SCENARIO_ID)
    des_sim_path = Path(scenario.scenario_dir) / "views" / "des_sim.json"
    previous = {
        "viewDomain": "des_sim",
        "schemaVersion": 1,
        "peakFactor": 1.2,
        "marker": "原始内容",
    }
    des_sim_path.write_text(json.dumps(previous, ensure_ascii=False, indent=2), encoding="utf-8")
    previous_bytes = des_sim_path.read_bytes()

    payload = _valid_payload(compute_input_hashes(draft_case.case_dir, scenario.scenario_dir))
    with pytest.raises(sqlite3.OperationalError):
        import_simio_results(
            draft_case, scenario, _bytes(payload), dry_run=False, store=_FailingStore()
        )

    assert des_sim_path.read_bytes() == previous_bytes
    restored = json.loads(des_sim_path.read_text(encoding="utf-8"))
    assert restored["peakFactor"] == pytest.approx(1.2)
    assert restored["marker"] == "原始内容"
