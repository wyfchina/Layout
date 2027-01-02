"""阶段 7A-1 **第五次**独立复审的永久回归测试（10 项规格 + 5 项规范建议）。

每项反例均按《阶段 7A-1 第五次独立复审与返修指令》构造；只使用内存对象、
基准案例的临时副本与临时 SQLite，绝不触碰真实 ``output/layout.db`` 或冻结资产。

分组：
- 规格 1–3：求解引擎与指标口径（Pareto 嵌套声明 / 预计算基线 / 不可用指标）；
- 规格 4–6：接口层校准状态（克隆与采纳 / 主观模式切换 / 拥堵阻断状态）；
- 规格 7–10：Simio 校准写入一致性（回滚 / 连续失败 / 重复上传 / 同秒恢复）；
- 规范 1–5：报告正文可读性与「导入 / 恢复共用写入提交实现」。
"""

from __future__ import annotations

import copy
import json
import re
import shutil
import subprocess
import sys
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from engine.adapters import simio_bridge as br
from engine.exporters.report_exporter import render_html
from engine.parsers.case_loader import CasePackage, ScenarioPackage, load_case
from engine.solvers import evaluator as ev
from engine.solvers.optimizer import optimize
from engine.solvers.pareto import optimize_pareto
from engine.solvers.sensitivity import congestion
from engine.storage.sqlite_store import LayoutStore
from web.api.deps import Settings, get_settings
from web.api.jobs import shutdown_job_managers
from web.api.main import app

ROOT = Path(__file__).resolve().parents[1]
CASE_ID = "bm_mfg_wh_01"
CASE_DIR = ROOT / "cases" / "benchmarks" / CASE_ID
S01 = "s01_baseline"
S02 = "s02_improved"
S03 = "s03_fault_injection"
FIXED = "2026-12-25T06:30:00+08:00"
PURE_SU_WEIGHTS = {
    "tvdActual": 0.0,
    "subjectivePreference": 1.0,
    "handlingHours": 0.0,
    "crossings": 0.0,
    "relocationPenalty": 0.0,
}
PHYSICAL_WEIGHTS = {
    "tvdActual": 1.0,
    "subjectivePreference": 0.0,
    "handlingHours": 0.0,
    "crossings": 0.0,
    "relocationPenalty": 0.0,
}
TERMINAL_JOB_STATUSES = ("completed", "failed", "cancelled")


# ---------------------------------------------------------------------------
# 夹具与工具
# ---------------------------------------------------------------------------


def _copy_case(tmp_path: Path, name: str = "case") -> Path:
    dst = tmp_path / name
    shutil.copytree(CASE_DIR, dst)
    return dst


def _base_solver_opt(
    scenario: ScenarioPackage,
    *,
    weights: dict[str, float] | None = None,
    scope: str | None = None,
    method: str = "qap_cp_sat",
) -> dict[str, Any]:
    opt = copy.deepcopy(scenario.view("solver_opt"))
    if weights is not None:
        opt["objectiveWeights"] = dict(weights)
    if scope is None:
        opt.pop("physicalDistanceScope", None)
    else:
        opt["physicalDistanceScope"] = scope
    opt["solverMethod"] = method
    opt["topN"] = 1
    opt["timeLimitSec"] = 10
    return opt


def _with_case_meta(case: CasePackage, **overrides: Any) -> CasePackage:
    return replace(case, case_meta={**case.case_meta, **overrides})


def _with_flows(case: CasePackage, predicate: Any) -> CasePackage:
    anchors = copy.deepcopy(case.anchors)
    anchors["materialFlowSpecs"] = [
        flow for flow in anchors.get("materialFlowSpecs", []) if predicate(flow)
    ]
    return replace(case, anchors=anchors)


def _with_first_material_period(case: CasePackage, period_unit: str) -> CasePackage:
    anchors = copy.deepcopy(case.anchors)
    anchors["materialDefinitions"][0]["periodUnit"] = period_unit
    return replace(case, anchors=anchors)


def _run_cli(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "layout_cli.py"), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=str(ROOT),
        check=False,
    )


def _strip_details(html_text: str) -> str:
    return re.sub(r"<details\b[^>]*>.*?</details>", "", html_text, flags=re.S | re.I)


def _visible_text(html_text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", _strip_details(html_text)))


def _simio_payload(input_hashes: dict[str, Any]) -> dict[str, Any]:
    """构造一份合法的 Simio 回传负载（指纹取自导出包）。"""
    return {
        "meta": {
            "sourceRunId": "simio-run-7a1-rework5",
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


def _get(target: Path) -> tuple[CasePackage, ScenarioPackage]:
    case = load_case(target)
    return case, case.scenario(S02)


def _make_simio_bytes(target: Path, scope: str, peak: float) -> bytes:
    case, scenario = _get(target)
    hashes = ev.evaluate_scenario(case, scenario, flow_scope=scope).receipt["inputHashes"]
    payload = _simio_payload(hashes)
    payload["desSim"]["peakFactor"] = peak
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def _peak(target: Path, scope: str = "pr_only") -> float:
    return congestion(*_get(target), flow_scope=scope)["assumptions"]["peakFactor"]


class _Clock(datetime):
    """可控时钟：用于复现「同一秒内多次写入 / 恢复」。"""

    instant = "2027-01-01T23:58:00+00:00"

    @classmethod
    def now(cls, tz: Any = None) -> datetime:  # type: ignore[override]
        return datetime.fromisoformat(cls.instant).astimezone(tz)


@pytest.fixture(autouse=True)
def _reset_clock() -> Iterator[None]:
    _Clock.instant = "2027-01-01T23:58:00+00:00"
    yield
    _Clock.instant = "2027-01-01T23:58:00+00:00"


@pytest.fixture()
def api_client(tmp_path: Path) -> Iterator[TestClient]:
    """隔离的接口客户端：基准案例复制到临时目录，数据库与工作区均为临时路径。"""
    bench = tmp_path / "bench"
    shutil.copytree(CASE_DIR, bench / CASE_ID)
    settings = Settings(
        project_root=ROOT,
        benchmarks_dir=bench,
        examples_dir=tmp_path / "examples",
        workspaces_dir=tmp_path / "workspaces",
        db_path=tmp_path / "isolated.db",
    )
    app.dependency_overrides[get_settings] = lambda: settings
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()
    shutdown_job_managers(wait=True)


def _api_clone(client: TestClient, new_id: str, source: str = S02) -> dict[str, Any]:
    response = client.post(
        f"/api/cases/{CASE_ID}/scenarios/{source}/clone",
        json={"newScenarioId": new_id, "scenarioName": f"回归草稿 {new_id}", "description": "pytest"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _api_wait_job(client: TestClient, payload: dict[str, Any], timeout: float = 90.0) -> dict[str, Any]:
    if "jobId" not in payload:
        return {}
    deadline = time.perf_counter() + timeout
    last: dict[str, Any] = {}
    while time.perf_counter() < deadline:
        last = client.get(f"/api/jobs/{payload['jobId']}").json()
        if last.get("status") in TERMINAL_JOB_STATUSES:
            return last
        time.sleep(0.1)
    raise AssertionError(f"寻优任务超时未结束：{last}")


# ---------------------------------------------------------------------------
# 规格 1：Pareto 不得忽略嵌套 FT 声明（相同意图必须得到相同结果）
# ---------------------------------------------------------------------------


def test_spec01_pareto_nested_ft_declaration_is_equivalent() -> None:
    base = load_case(CASE_DIR)
    scenario = base.scenario(S02)
    disjoint = _with_case_meta(base, prFtOverlapStatus="disjoint_confirmed")
    noft = _with_flows(base, lambda flow: flow["flowType"] != "from_to_trip")

    for label, case in (("disjoint", disjoint), ("noft", noft)):
        for metric, weights in (
            ("auto", PHYSICAL_WEIGHTS),
            ("objectiveScore", PHYSICAL_WEIGHTS),
            ("tvdActualSu", PURE_SU_WEIGHTS),
        ):
            results = []
            for top in (None, "ft_only"):
                pareto = optimize_pareto(
                    case,
                    scenario,
                    _base_solver_opt(scenario, weights=weights, scope="ft_only"),
                    budget_levels=[0],
                    pareto_metric=metric,
                    flow_scope=top,
                    computed_at=FIXED,
                )
                point = pareto.all_points[0]
                summary = point.candidate.evaluation.receipt["metricSummary"]
                results.append(
                    [
                        pareto.pareto_metric,
                        pareto.solver_stats["resolvedScope"],
                        pareto.solver_stats["effectiveInnerPhysicalDistanceScope"],
                        summary["resolvedScope"],
                        summary["businessMetrics"]["annualOpex"],
                        len(pareto.frontier),
                        point.metric_value,
                    ]
                )
            assert results[0] == results[1], (label, metric, results)


# ---------------------------------------------------------------------------
# 规格 2：不得复用不同口径的预计算基线制造虚假年节约
# ---------------------------------------------------------------------------


def test_spec02_incompatible_precomputed_baseline_never_invents_savings() -> None:
    base = load_case(CASE_DIR)
    scenario = base.scenario(S02)
    opt = _base_solver_opt(scenario, weights=PHYSICAL_WEIGHTS, scope="ft_only")
    pr_baseline = ev.evaluate_scenario(base, scenario, flow_scope="pr_only")

    sources: list[str] = []
    for baseline in (None, pr_baseline):
        result = optimize(
            base,
            scenario,
            opt,
            baseline_result=baseline,
            max_relocation_budget=0,
            max_relocated_count=0,
            computed_at=FIXED,
        )
        candidate = result.candidates[0]
        diff = candidate.delta_vs_baseline
        # 搬迁预算为 0 → 布局完全相同 → 年节约必须为 0（返修前为 75,843.75 元虚假节约）
        assert diff["annualOpexSaving"] == 0, diff
        assert diff["annualOpexDeltaPct"] == 0, diff
        sources.append(str(result.solver_stats.get("baselineResultSource")))

    # 审计：不兼容的预计算基线按本次有效来源重算，并留下来源标记
    assert sources == ["computed", "recomputed"], sources


# ---------------------------------------------------------------------------
# 规格 3：不可用距离不得参与排名、差值与可见汇报
# ---------------------------------------------------------------------------


def test_spec03_unavailable_distance_is_not_ranked() -> None:
    base = load_case(CASE_DIR)
    scenario = base.scenario(S02)
    layout = copy.deepcopy(scenario.layout)
    layout["aisleGraph"]["edges"] = [
        edge for edge in layout["aisleGraph"]["edges"] if edge["edgeId"] != "e-wash-em"
    ]
    broken = replace(scenario, views={**scenario.views, "layout_2d": layout})

    result = ev.evaluate_scenario(base, broken, flow_scope="ft_only")
    comparison = ev.compare([result], base, requested_scope="ft_only", requested_metric="tvdActualFt")

    summary = result.receipt["metricSummary"]
    assert summary["businessMetrics"]["tvdActualPr"] is None
    assert (comparison["compareRankPctByMetric"].get("tvdActualPr") or {}).get(S02) is None
    # 正常可用的 FT 排名不受影响
    assert (comparison["compareRankPctByMetric"].get("tvdActualFt") or {}).get(S02) is not None


def test_spec03_no_secondary_ranking_under_any_missing_route() -> None:
    base = load_case(CASE_DIR)
    scenario = base.scenario(S02)
    for edge in list(scenario.layout["aisleGraph"]["edges"]):
        layout = copy.deepcopy(scenario.layout)
        layout["aisleGraph"]["edges"].remove(edge)
        broken = replace(scenario, views={**scenario.views, "layout_2d": layout})
        for scope, metric in (
            ("pr_only", "tvdActualPr"),
            ("ft_only", "tvdActualFt"),
            ("pr_only", "tvdActualSu"),
        ):
            result = ev.evaluate_scenario(base, broken, flow_scope=scope)
            summary = result.receipt["metricSummary"]
            comparison = ev.compare([result], base, requested_scope=scope, requested_metric=metric)
            for key in ("tvdActualPr", "tvdActualFt", "tvdActualSu"):
                if summary["businessMetrics"][key] is None:
                    assert not comparison["compareRankPctByMetric"].get(key), (
                        edge["edgeId"],
                        scope,
                        metric,
                        key,
                    )


def test_spec03_cli_and_html_never_show_unavailable_metric_as_improvement(tmp_path: Path) -> None:
    case_dir = _copy_case(tmp_path)
    case_yaml = case_dir / "case.yaml"
    case_yaml.write_text(
        case_yaml.read_text(encoding="utf-8") + "\nprFtOverlapStatus: disjoint_confirmed\n",
        encoding="utf-8",
    )

    for variant, other in (("unreachable", S03), ("partial", S02)):
        if variant == "partial":
            anchors_path = case_dir / "anchors.json"
            anchors = json.loads(anchors_path.read_text(encoding="utf-8"))
            anchors["materialDefinitions"][0]["periodUnit"] = "per_week"
            anchors_path.write_text(json.dumps(anchors, ensure_ascii=False), encoding="utf-8")
        out = tmp_path / variant
        proc = _run_cli(
            [
                "compare",
                "--case",
                str(case_dir),
                "--scenario",
                S01,
                "--scenario",
                other,
                "--ranking-metric",
                "tvdActualPhysical",
                "--no-store",
                "--out",
                str(out),
            ]
        )
        assert proc.returncode == 0, proc.stderr
        # CLI 不得打印不可用距离的数值
        assert "tvdActualPhysical —" in proc.stdout, proc.stdout

        row = json.loads((out / "comparison.json").read_text(encoding="utf-8"))["comparison"]["scenarios"][1]
        assert row["businessMetrics"]["tvdActualPhysical"] is None
        assert row["deltaVsBaseline"]["tvdActualPrPct"] is None
        assert row["deltaVsBaseline"]["annualOpexSaving"] is None

        stripped = _strip_details((out / "comparison.html").read_text(encoding="utf-8"))
        paragraphs = re.findall(r"相对基线变化：.*?</p>", stripped, flags=re.S)
        assert paragraphs, stripped[:2000]
        assert "工艺路线实际总距 —" in paragraphs[0]
        assert 'class="pos"' not in paragraphs[0]
        # 返修前：断路指标获得 100 分、缺换算显示改善 68.22%
        assert "68.22" not in stripped


# ---------------------------------------------------------------------------
# 规格 4 / 5 / 6：接口层校准状态（克隆与采纳 / 主观模式切换 / 拥堵阻断状态）
# ---------------------------------------------------------------------------


def _api_upload(
    client: TestClient, ref: str, raw: bytes, mode: str | None, *, allow_failure: bool = False
) -> dict[str, Any]:
    data = {"dryRun": "false", "flowScope": "pr_only"}
    if mode:
        data["subjectiveMode"] = mode
    response = client.post(
        f"/api/cases/{CASE_ID}/scenarios/{ref}/import/simio",
        files={"file": ("simio.json", raw, "application/json")},
        data=data,
    )
    if allow_failure:
        # 注入写入故障时接口按契约返回 422（SIMIO_STATE_RESTORE_FAILED）
        assert response.status_code == 422, response.text
    else:
        assert response.status_code == 200, response.text
    return response.json()


def _api_raw_for(client: TestClient, ref: str, mode: str, peak: float) -> bytes:
    response = client.post(
        f"/api/cases/{CASE_ID}/scenarios/{ref}/export/simio",
        json={"format": "json", "flowScope": "pr_only", "subjectiveMode": mode},
    )
    assert response.status_code == 200, response.text
    payload = _simio_payload(response.json()["inputHashes"])
    payload["desSim"]["peakFactor"] = peak
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def _api_display(client: TestClient, ref: str, mode: str | None) -> tuple[dict[str, Any], float, dict[str, Any], dict[str, Any]]:
    options: dict[str, Any] = {"flowScope": "pr_only"}
    if mode:
        options["subjectiveMode"] = mode
    base = f"/api/cases/{CASE_ID}"
    congestion_payload = client.post(f"{base}/scenarios/{ref}/congestion", json=options).json()
    export_payload = client.post(
        f"{base}/scenarios/{ref}/export/simio", json={"format": "json", **options}
    ).json()
    compare_payload = client.post(f"{base}/compare", json={"scenarioIds": [ref], **options}).json()
    simio_by_scenario = compare_payload.get("simioByScenario") or {}
    return (
        congestion_payload,
        float(congestion_payload["assumptions"]["peakFactor"]),
        simio_by_scenario.get(ref) or {},
        export_payload,
    )


def test_spec05_mode_switch_and_omitted_mode_stay_consistent(api_client: TestClient) -> None:
    parent = "origin-a"
    _api_clone(api_client, parent)
    normalized = "normalized"
    legacy = "legacy_unnormalized"

    for origin, other in ((normalized, legacy), (legacy, normalized)):
        _api_upload(api_client, parent, _api_raw_for(api_client, parent, origin, 9.0), origin)
        _api_display(api_client, parent, origin)
        congestion_payload, peak, _compare, _export = _api_display(api_client, parent, other)
        # 主观模式切换后：校准必须判过期，且不得继续采用原峰值
        assert congestion_payload["simioIsBlocked"] is True
        assert congestion_payload["simioVerificationStatus"] == "stale"
        assert peak != 9.0

        omitted_congestion, omitted_peak, omitted_compare, omitted_export = _api_display(
            api_client, parent, None
        )
        expected_peak = 9.0 if origin == normalized else 1.25
        expected_blocked = origin != normalized
        # 省略模式时按案例默认模式复算，拥堵 / 比较 / 导出三处判定必须同源
        assert omitted_peak == expected_peak
        assert omitted_congestion["simioIsBlocked"] is expected_blocked
        assert omitted_compare.get("effectiveIsBlocked") is expected_blocked
        assert omitted_export["calibration"]["isBlocked"] is expected_blocked


def test_spec04_and_06_blocked_calibration_survives_clone_and_adoption(api_client: TestClient) -> None:
    parent = "failed-upload"
    _api_clone(api_client, parent)
    raw = _api_raw_for(api_client, parent, "normalized", 6.0)

    real_json = br._write_json_atomic
    real_unlink = Path.unlink

    def deny_sidecar(path: Any, obj: Any) -> Any:
        if Path(path).name == br.CALIBRATION_SIDECAR_FILENAME:
            raise OSError("cannot write sidecar")
        return real_json(path, obj)

    def deny_delete(path: Any, *args: Any, **kwargs: Any) -> Any:
        if Path(path).name == "des_sim.json":
            raise OSError("cannot delete residual view")
        return real_unlink(path, *args, **kwargs)

    with patch.object(br, "_write_json_atomic", deny_sidecar), patch.object(
        br, "_write_bytes_atomic", side_effect=OSError("restore failed")
    ), patch.object(Path, "unlink", deny_delete):
        failed = _api_upload(api_client, parent, raw, "normalized", allow_failure=True)
    assert failed.get("errorCode") == "SIMIO_STATE_RESTORE_FAILED"

    congestion_payload, peak, _compare, _export = _api_display(api_client, parent, "normalized")
    # 规格 6：实际已回退，接口必须如实报告阻断状态
    assert congestion_payload["simioIsBlocked"] is True
    assert peak != 6.0

    # 规格 4：克隆不得重新启用未核验的回传数据
    _api_clone(api_client, "child-test", source=parent)
    child_congestion, child_peak, _child_compare, child_export = _api_display(
        api_client, "child-test", "normalized"
    )
    assert child_congestion["simioIsBlocked"] is True
    assert child_peak != 6.0
    assert (child_export.get("desSimConfig") or {}).get("peakFactor") != 6.0

    # 规格 4：采纳寻优候选同样不得重新启用（必须真的产生候选，避免静默跳过覆盖）
    job = _api_wait_job(
        api_client,
        api_client.post(
            f"/api/cases/{CASE_ID}/scenarios/{parent}/optimize",
            json={"physicalDistanceScope": "pr_only", "mipBackend": "ortools"},
        ).json(),
    )
    assert job.get("candidates"), job
    adopt = api_client.post(
        f"/api/jobs/{job['jobId']}/candidates/1/adopt",
        json={"newScenarioId": "adopted-test", "scenarioName": "采用试算布局"},
    )
    assert adopt.status_code == 201, adopt.text
    adopted_congestion, adopted_peak, _adopted_compare, adopted_export = _api_display(
        api_client, "adopted-test", "normalized"
    )
    assert adopted_congestion["simioIsBlocked"] is True
    assert adopted_peak != 6.0
    assert (adopted_export.get("desSimConfig") or {}).get("peakFactor") != 6.0


# ---------------------------------------------------------------------------
# 规格 7 / 8 / 9 / 10：Simio 校准写入一致性
# ---------------------------------------------------------------------------


def test_spec07_import_failure_rolls_back_database_and_files(tmp_path: Path) -> None:
    target = _copy_case(tmp_path, "example")
    with LayoutStore(tmp_path / "test.db") as store:
        raw_a = _make_simio_bytes(target, "pr_only", 9.0)
        raw_b = _make_simio_bytes(target, "pr_only", 4.0)
        with patch.object(br, "datetime", _Clock):
            br.import_simio_results(*_get(target), raw_a, dry_run=False, store=store, flow_scope="pr_only")
        _Clock.instant = "2027-01-01T23:59:00+00:00"

        lock = br.calibration_pending_path(_get(target)[1])
        real_unlink = Path.unlink
        injected: list[Path] = []

        def faulty(path: Any, *args: Any, **kwargs: Any) -> Any:
            if path == lock and not injected:
                injected.append(path)
                raise OSError("one-time pending cleanup failure")
            return real_unlink(path, *args, **kwargs)

        with patch.object(Path, "unlink", faulty):
            with pytest.raises(Exception):
                br.import_simio_results(*_get(target), raw_b, dry_run=False, store=store, flow_scope="pr_only")

        # 提交点未达成：数据库不得留下本次行，磁盘必须回到上一版（峰值 9）
        rows = store.list_simio_runs(CASE_ID, S02)
        assert len(rows) == 1, rows
        assert _peak(target) == 9.0

        retried = br.import_simio_results(*_get(target), raw_b, dry_run=False, store=store, flow_scope="pr_only")
        assert retried["isDuplicateRetry"] is False
        assert _peak(target) == 4.0


def test_spec07_restore_failure_rolls_back_database_and_files(tmp_path: Path) -> None:
    target = _copy_case(tmp_path, "restore")
    with LayoutStore(tmp_path / "restore.db") as store:
        raw_a = _make_simio_bytes(target, "pr_only", 9.0)
        raw_b = _make_simio_bytes(target, "pr_only", 4.0)
        with patch.object(br, "datetime", _Clock):
            first = br.import_simio_results(*_get(target), raw_a, dry_run=False, store=store, flow_scope="pr_only")
            _Clock.instant = "2027-01-01T23:59:00+00:00"
            br.import_simio_results(*_get(target), raw_b, dry_run=False, store=store, flow_scope="pr_only")

            lock = br.calibration_pending_path(_get(target)[1])
            real_unlink = Path.unlink
            injected: list[Path] = []

            def faulty(path: Any, *args: Any, **kwargs: Any) -> Any:
                if path == lock and not injected:
                    injected.append(path)
                    raise OSError("one-time pending cleanup failure")
                return real_unlink(path, *args, **kwargs)

            with patch.object(Path, "unlink", faulty):
                with pytest.raises(Exception):
                    br.restore_simio_run(
                        *_get(target), first["runId"], store=store, flow_scope="pr_only"
                    )

        rows = store.list_simio_runs(CASE_ID, S02)
        assert len(rows) == 2, rows
        assert _peak(target) == 4.0


def test_spec08_second_failure_keeps_prior_block(tmp_path: Path) -> None:
    """规格 8：连续两次写入失败，第二次不得解除第一次留下的阻断。

    构造与复审方 ``assertions5.py`` 第三段一致：目标目录与数据库均为全新，
    第一次导入即注入「侧车写不进去 + 残留视图删不掉」，必须留下阻断锁；
    第二次导入注入数据库写入失败，不得把已回退的峰值重新变成 9。
    """
    target = _copy_case(tmp_path, "residual")
    with LayoutStore(tmp_path / "residual.db") as store:
        raw_a = _make_simio_bytes(target, "pr_only", 9.0)
        raw_b = _make_simio_bytes(target, "pr_only", 4.0)
        _Clock.instant = "2027-01-02T00:01:00+00:00"

        side = br.calibration_sidecar_path(_get(target)[1])
        real_json = br._write_json_atomic
        real_unlink = Path.unlink

        def deny_sidecar(path: Any, obj: Any) -> Any:
            if path == side:
                raise OSError("cannot write sidecar")
            return real_json(path, obj)

        def deny_delete(path: Any, *args: Any, **kwargs: Any) -> Any:
            if Path(path).name == "des_sim.json":
                raise OSError("cannot delete residual view")
            return real_unlink(path, *args, **kwargs)

        # 第一次失败：侧车写不进去、残留视图删不掉 → 无法恢复原状，必须留下阻断锁
        with patch.object(br, "datetime", _Clock), patch.object(
            br, "_write_json_atomic", deny_sidecar
        ), patch.object(br, "_write_bytes_atomic", side_effect=OSError("restore failed")), patch.object(
            Path, "unlink", deny_delete
        ):
            with pytest.raises(Exception):
                br.import_simio_results(
                    *_get(target), raw_a, dry_run=False, store=store, flow_scope="pr_only"
                )

        def state() -> list[Any]:
            case, scenario = _get(target)
            return [
                br.calibration_pending_path(scenario).exists(),
                br.calibration_sidecar_path(scenario).exists(),
                br.des_sim_calibration_state(case, scenario, flow_scope="pr_only")["isBlocked"],
                _peak(target),
            ]

        before = state()
        # 第一次失败已留下阻断锁，且没有生效版本（峰值回落到默认 1.25）
        assert before[0] is True, before
        assert before[2] is True, before
        assert before[3] != 9.0, before

        with patch.object(br, "datetime", _Clock), patch.object(
            store, "save_simio_run", side_effect=OSError("DB failure")
        ):
            with pytest.raises(Exception):
                br.import_simio_results(
                    *_get(target), raw_b, dry_run=False, store=store, flow_scope="pr_only"
                )
        after = state()

        # 第二次失败不得解除第一次失败留下的阻断（返修前峰值会从 1.25 重新变成 9）
        assert after[0] is True, after
        assert after[2] is True, after
        assert after[3] == before[3], (before, after)


def test_spec09_duplicate_upload_preview_matches_actual(tmp_path: Path) -> None:
    target = _copy_case(tmp_path, "pristine")
    with LayoutStore(tmp_path / "second.db") as store:
        raw_a = _make_simio_bytes(target, "pr_only", 9.0)
        raw_b = _make_simio_bytes(target, "pr_only", 4.0)
        with patch.object(br, "datetime", _Clock):
            br.import_simio_results(*_get(target), raw_a, dry_run=False, store=store, flow_scope="pr_only")
            _Clock.instant = "2027-01-02T00:01:00+00:00"
            br.import_simio_results(*_get(target), raw_b, dry_run=False, store=store, flow_scope="pr_only")

            for dry in (True, False):
                retried = br.import_simio_results(
                    *_get(target), raw_a, dry_run=dry, store=store, flow_scope="pr_only"
                )
                preview = retried["congestionPreview"]
                actual = br._congestion_brief(congestion(*_get(target), flow_scope="pr_only"))
                # 重复上传：预览必须与当前实际一致，且明确「不会生效」
                assert retried["isDuplicateRetry"] is True
                assert preview["after"] == actual, (preview, actual)
                assert preview["effectiveWillApply"] is False
                # 返修前：预测饱和度 375%，实际 166.67%
                assert preview.get("hypotheticalAfter") != preview["after"]


def test_spec10_same_second_restores_keep_every_history_row(tmp_path: Path) -> None:
    target = _copy_case(tmp_path, "events")
    with LayoutStore(tmp_path / "events.db") as store:
        raw_a = _make_simio_bytes(target, "pr_only", 9.0)
        raw_b = _make_simio_bytes(target, "pr_only", 4.0)
        with patch.object(br, "datetime", _Clock):
            first = br.import_simio_results(*_get(target), raw_a, dry_run=False, store=store, flow_scope="pr_only")
            _Clock.instant = "2027-01-02T00:01:00+00:00"
            second = br.import_simio_results(*_get(target), raw_b, dry_run=False, store=store, flow_scope="pr_only")
            ids = [
                br.restore_simio_run(*_get(target), run_id, store=store, flow_scope="pr_only")["runId"]
                for run_id in (first["runId"], second["runId"], first["runId"])
            ]

        # 同秒三次显式恢复：编号必须互不相同，历史不得丢行（返修前 5 条只剩 4 条）
        assert len(set(ids)) == 3, ids
        assert len(store.list_simio_runs(CASE_ID, S02)) == 5


def test_norm05_import_and_restore_share_one_commit_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = _copy_case(tmp_path, "shared")
    calls: list[str] = []
    real_commit = br._commit_calibration_write

    def spy(plan: Any, *, store: Any) -> Any:
        calls.append(type(plan).__name__)
        return real_commit(plan, store=store)

    monkeypatch.setattr(br, "_commit_calibration_write", spy)
    with LayoutStore(tmp_path / "shared.db") as store:
        raw = _make_simio_bytes(target, "pr_only", 9.0)
        first = br.import_simio_results(*_get(target), raw, dry_run=False, store=store, flow_scope="pr_only")
        br.restore_simio_run(*_get(target), first["runId"], store=store, flow_scope="pr_only")

    # 两条路径必须共用同一提交 / 回滚实现（规范 5）
    assert calls == ["_CalibrationWritePlan", "_CalibrationWritePlan"], calls


# ---------------------------------------------------------------------------
# 规范 1–4：报告正文可读性
# ---------------------------------------------------------------------------


def _render(case: CasePackage, results: list[Any], comparison: dict[str, Any]) -> str:
    return render_html(case, results, comparison, FIXED)


def test_norm01_conflict_is_not_reported_as_missing_parameters() -> None:
    base = load_case(CASE_DIR)
    conflict = replace(
        _with_first_material_period(base, "per_year"),
        case_meta={**base.case_meta, "periodConversion": {"daysPerYear": 300}},
    )
    results = [ev.evaluate_scenario(conflict, conflict.scenario(S01), flow_scope="pr_only")]
    comparison = ev.compare(results, conflict, requested_scope="pr_only")
    text = _visible_text(_render(conflict, results, comparison))

    # 必须说明两种年度设置不一致，并列出 300 与 250
    assert "冲突" in text
    assert "300" in text and "250" in text
    # 正文不得暴露内部字段名与路径枚举
    assert "per_year->per_day" not in text
    assert "periodsPerYear" not in text
    # 冲突不得继续引导「补充缺失参数」
    assert "补填" not in text
    assert "周期换算缺失" not in text


def test_norm01_missing_conversion_still_guides_to_fill_parameters() -> None:
    base = load_case(CASE_DIR)
    missing = _with_first_material_period(base, "per_week")
    results = [ev.evaluate_scenario(missing, missing.scenario(S01), flow_scope="pr_only")]
    comparison = ev.compare(results, missing, requested_scope="pr_only")
    text = _visible_text(_render(missing, results, comparison))

    assert "周期换算缺失" in text
    assert "补填" in text
    assert "每周工作天数" in text
    assert "daysPerWeek" not in text
    assert "per_week->per_day" not in text


def test_norm02_mixed_scope_reason_uses_names_and_chinese_sources() -> None:
    base = load_case(CASE_DIR)
    results = [
        ev.evaluate_scenario(base, base.scenario(S01), flow_scope="pr_only"),
        ev.evaluate_scenario(base, base.scenario(S02), flow_scope="ft_only"),
    ]
    comparison = ev.compare(results, base)
    html = _render(base, results, comparison)
    text = _visible_text(html)

    assert "s01_baseline=pr_only" not in text
    assert "pr_only" not in text
    assert "ft_only" not in text
    assert "仅工艺路线（PR）" in text
    assert "仅起止趟次（FT）" in text
    # 审计明细仍保留机器值
    assert "resolvedScope:s01_baseline" in html
    assert "pr_only" in html


def test_norm03_body_has_no_machine_eligibility_expression() -> None:
    base = load_case(CASE_DIR)
    results = [ev.evaluate_scenario(base, base.scenario(S02), flow_scope="pr_only")]
    comparison = ev.compare(results, base, requested_scope="pr_only")
    html = _render(base, results, comparison)
    text = _visible_text(html)

    assert "isEligibleForRanking" not in text
    assert "具备排名资格" in text
    # 机器字段只在审计明细
    assert "isEligibleForRanking:s02_improved" in html


def test_norm04_empty_case_prompts_data_instead_of_scope_choice() -> None:
    base = load_case(CASE_DIR)
    empty = _with_flows(base, lambda flow: False)
    results = [ev.evaluate_scenario(empty, empty.scenario(S02), flow_scope=None)]
    comparison = ev.compare(results, empty, requested_scope=None)
    text = _visible_text(_render(empty, results, comparison))

    assert "无有效物流数据" in text
    assert "补充" in text
    # 只有多来源待选才引导选择口径；空案例不得出现该引导
    assert "待选择物流统计口径" not in text
    # 排除原因末尾不得出现空括号
    assert "（）" not in text
