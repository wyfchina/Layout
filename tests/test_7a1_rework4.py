"""阶段 7A-1 **第四次**独立复审的永久回归测试（14 项规格 + 3 项规范 + 重试契约）。

每项反例均按《阶段 7A-1 第四次独立复审与返修指令》构造；只使用内存对象、
基准案例的临时副本与临时 SQLite，绝不触碰真实 ``output/layout.db`` 或冻结资产。
"""

from __future__ import annotations

import copy
import io
import json
import re
import shutil
import subprocess
import sys
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

from engine.adapters import simio_bridge as br
from engine.exporters import dxf_exporter
from engine.exporters.report_exporter import render_html
from engine.parsers.case_loader import CasePackage, ScenarioPackage, load_case
from engine.solvers import evaluator as ev
from engine.solvers import metric_policy as mp
from engine.solvers.optimizer import optimize
from engine.solvers.pareto import optimize_pareto
from engine.solvers.sensitivity import congestion
from engine.storage.sqlite_store import LayoutStore
from web.api.deps import Settings, get_settings
from web.api.jobs import shutdown_job_managers
from web.api.main import app
from web.api.routers import compare as compare_router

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


def _simio_bytes(input_hashes: dict[str, Any] | None, *, peak_factor: float = 6.0) -> bytes:
    payload: dict[str, Any] = {
        "sourceRunId": f"simio-run-p{peak_factor:g}",
        "modelVersion": "1.0.0",
        "sourceTimestamp": "2027-01-01T00:00:00+08:00",
        "desSim": {
            "shiftCalendar": {"shiftsPerDay": 2, "hoursPerShift": 4.0},
            "peakFactor": peak_factor,
            "aisleCapacities": [],
            "equipmentReliability": [],
            "replicationCount": 5,
        },
        "dynamicMetrics": {
            "dailyThroughput": 100.0,
            "avgWip": 12.0,
            "avgLeadTimeHr": 1.5,
        },
    }
    if input_hashes is not None:
        payload["inputHashes"] = dict(input_hashes)
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


@pytest.fixture
def isolated_client(tmp_path: Path) -> Iterator[tuple[TestClient, Path]]:
    workspaces = tmp_path / "workspaces"
    workspaces.mkdir(parents=True, exist_ok=True)
    db_path = tmp_path / "layout.db"
    settings = Settings(
        project_root=ROOT,
        benchmarks_dir=ROOT / "cases" / "benchmarks",
        examples_dir=ROOT / "cases" / "examples",
        workspaces_dir=workspaces,
        db_path=db_path,
    )
    app.dependency_overrides[get_settings] = lambda: settings
    try:
        with TestClient(app) as client:
            yield client, workspaces
    finally:
        app.dependency_overrides.clear()
        shutdown_job_managers()


def _clone_to_workspace(client: TestClient, src: str = S02, new_id: str = "draft-r4") -> str:
    resp = client.post(
        f"/api/cases/{CASE_ID}/scenarios/{src}/clone",
        json={"newScenarioId": new_id, "scenarioName": "第四次复审隔离草稿"},
    )
    assert resp.status_code == 201, resp.text
    return new_id


def _poll_job(client: TestClient, job_id: str, timeout: float = 20.0) -> dict[str, Any]:
    deadline = time.perf_counter() + timeout
    last: dict[str, Any] = {}
    while time.perf_counter() < deadline:
        resp = client.get(f"/api/jobs/{job_id}")
        assert resp.status_code == 200, resp.text
        last = resp.json()
        if last.get("status") in TERMINAL_JOB_STATUSES:
            return last
        time.sleep(0.1)
    raise AssertionError(f"任务 {job_id} 超时未结束：{last}")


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


def _max_rho(congestion_payload: dict[str, Any]) -> float:
    return float(congestion_payload["summary"]["maxRhoPeak"])


# ---------------------------------------------------------------------------
# 规格 1：固定工位间硬性净距违约不得进入推荐前沿
# ---------------------------------------------------------------------------


def test_spec01_fixed_pair_hard_gate_violation_blocks_recommendation() -> None:
    base_case = load_case(CASE_DIR)
    scenario = base_case.scenario(S02)
    solver_opt = _base_solver_opt(scenario, weights=PURE_SU_WEIGHTS)

    # 1) 构造两个固定工位间硬性净距违约（实测 17.720045 m < 100 m）
    anchors_hard = copy.deepcopy(base_case.anchors)
    rule = anchors_hard["spatialConstraintRules"][0]
    rule["roleARef"]["id"] = "role-cnc-01"
    rule["roleBRef"]["id"] = "role-qa-01"
    rule["distanceBasis"] = "edge_to_edge"
    rule["minDistanceM"] = 100.0
    rule["severity"] = "hard_gate"
    case_hard = replace(base_case, anchors=anchors_hard)

    res_hard = optimize_pareto(
        case_hard,
        scenario,
        solver_opt,
        budget_levels=[0.0],
        pareto_metric="tvdActualSu",
        computed_at=FIXED,
    )
    assert res_hard.status == "completed"
    assert res_hard.frontier == []
    assert len(res_hard.all_points) == 1
    diag = res_hard.all_points[0]
    assert diag.metric_value == pytest.approx(135.0)
    assert diag.is_eligible_for_recommendation is False
    assert any("硬性" in reason for reason in diag.ineligible_reasons)
    assert any(
        v.severity == "hard_gate" and v.violation_type == "MIN_DISTANCE_VIOLATION"
        for v in diag.candidate.evaluation.violations
    )

    # 2) 仅 warning 预警对照：允许继续推荐 135 分
    anchors_warn = copy.deepcopy(anchors_hard)
    anchors_warn["spatialConstraintRules"][0]["severity"] = "warning"
    res_warn = optimize_pareto(
        replace(base_case, anchors=anchors_warn),
        scenario,
        solver_opt,
        budget_levels=[0.0],
        pareto_metric="tvdActualSu",
        computed_at=FIXED,
    )
    assert len(res_warn.frontier) == 1
    assert res_warn.frontier[0].metric_value == pytest.approx(135.0)

    # 3) 恢复合法间距：仍得 135 分并进入推荐前沿
    res_ok = optimize_pareto(
        base_case,
        scenario,
        solver_opt,
        budget_levels=[0.0],
        pareto_metric="tvdActualSu",
        computed_at=FIXED,
    )
    assert len(res_ok.frontier) == 1
    assert res_ok.frontier[0].metric_value == pytest.approx(135.0)


# ---------------------------------------------------------------------------
# 规格 2：选定来源缺失时禁止切换为主观目标与回落 PR 成本
# ---------------------------------------------------------------------------


def test_spec02_empty_selected_physical_source_never_falls_back_to_su_or_pr_cost() -> None:
    base_case = load_case(CASE_DIR)
    no_ft = _with_flows(base_case, lambda f: f.get("flowType") != "from_to_trip")
    scenario = no_ft.scenario(S02)

    # 物理权重 + 显式 ft_only（FT 为空）：不得切 subjective_only、不得推荐、不得回落 PR 成本
    opt_phys = _base_solver_opt(scenario, weights=PHYSICAL_WEIGHTS, scope="ft_only")
    res_phys = optimize_pareto(
        no_ft,
        scenario,
        opt_phys,
        budget_levels=[0.0],
        pareto_metric="objectiveScore",
        computed_at=FIXED,
    )
    assert res_phys.frontier == []
    assert len(res_phys.all_points) == 1
    cand = res_phys.all_points[0].candidate
    assert cand.is_eligible_for_recommendation is False
    assert cand.objective["effectiveObjectiveMode"] == mp.OBJECTIVE_MODE_NO_VALID_DATA
    summary = cand.evaluation.receipt["metricSummary"]
    assert summary["resolvedScope"] is None
    assert summary["metricAvailability"]["annualOpex"]["available"] is False
    assert summary["businessMetrics"]["annualOpex"] is None

    # 纯 SU 目标 + 显式 ft_only（FT 为空）：SU 可评分，但 FT 成本仍须不可用（绝不回落 PR 85,479.17）
    opt_su = _base_solver_opt(scenario, weights=PURE_SU_WEIGHTS, scope="ft_only")
    res_su = optimize_pareto(
        no_ft,
        scenario,
        opt_su,
        budget_levels=[0.0],
        pareto_metric="objectiveScore",
        computed_at=FIXED,
    )
    assert len(res_su.all_points) == 1
    su_summary = res_su.all_points[0].candidate.evaluation.receipt["metricSummary"]
    assert su_summary["metricAvailability"]["annualOpex"]["available"] is False
    assert su_summary["businessMetrics"]["annualOpex"] is None
    assert res_su.all_points[0].annual_opex_saving is None


# ---------------------------------------------------------------------------
# 规格 3 & 4 & 规范 1 & 3：无效成本隐藏、派生指标打印、默认业务正文去内部字段
# ---------------------------------------------------------------------------


def test_spec03_spec04_norm01_norm03_cli_html_dxf_outputs(tmp_path: Path) -> None:
    # 1) 确认 PR+FT 独立 → CLI compare --ranking-metric tvdActualPhysical 打印 6,090 / 3,940
    disjoint_dir = _copy_case(tmp_path, "disjoint")
    yaml_path = disjoint_dir / "case.yaml"
    yaml_path.write_text(
        yaml_path.read_text(encoding="utf-8") + "\nprFtOverlapStatus: disjoint_confirmed\n",
        encoding="utf-8",
    )
    proc_phys = _run_cli(
        [
            "compare",
            "--case",
            str(disjoint_dir),
            "--scenario",
            S01,
            "--scenario",
            S02,
            "--ranking-metric",
            "tvdActualPhysical",
            "--no-store",
            "--out",
            str(tmp_path / "out-phys"),
        ]
    )
    assert proc_phys.returncode == 0, proc_phys.stderr
    assert "6,090.0000" in proc_phys.stdout
    assert "3,940.0000" in proc_phys.stdout

    # 2) 部分物料跨周期缺换算 → CLI 与 HTML 不得输出占位成本 11,125，正文不含 daysPerWeek
    partial_dir = _copy_case(tmp_path, "partial_conv")
    anchors_path = partial_dir / "anchors.json"
    anchors = json.loads(anchors_path.read_text(encoding="utf-8"))
    anchors["materialDefinitions"][0]["periodUnit"] = "per_week"
    anchors_path.write_text(json.dumps(anchors, ensure_ascii=False, indent=2), encoding="utf-8")
    p_yaml = partial_dir / "case.yaml"
    p_yaml.write_text(
        p_yaml.read_text(encoding="utf-8") + "\nprFtOverlapStatus: disjoint_confirmed\n",
        encoding="utf-8",
    )
    proc_partial = _run_cli(
        [
            "compare",
            "--case",
            str(partial_dir),
            "--scenario",
            S01,
            "--scenario",
            S02,
            "--no-store",
            "--out",
            str(tmp_path / "out-partial"),
        ]
    )
    assert proc_partial.returncode == 0, proc_partial.stderr
    assert "11,125" not in proc_partial.stdout
    assert "不可用" in proc_partial.stdout

    html_text = (tmp_path / "out-partial" / "comparison.html").read_text(encoding="utf-8")
    body_without_details = _strip_details(html_text)
    assert "daysPerWeek" not in body_without_details
    assert "可给出排名与经济结论" not in body_without_details
    assert "每周工作天数" in body_without_details
    # 折叠块中仍保留机器可检索值
    assert "daysPerWeek" in html_text

    # 3) DXF 可见图签不含机器字段，默认隐藏层 LAYOUT-AUDIT 保留机器可检索值
    ezdxf = pytest.importorskip("ezdxf")
    partial_case = load_case(partial_dir)
    partial_scn = partial_case.scenario(S02)
    partial_eval = ev.evaluate_scenario(partial_case, partial_scn, flow_scope="pr_only")
    dxf_bytes = dxf_exporter.export_dxf(
        partial_case, partial_scn, partial_eval, exported_at=FIXED
    )
    doc = ezdxf.read(io.StringIO(dxf_bytes.decode("utf-8")))
    title_texts = [
        e.dxf.text for e in doc.modelspace() if e.dxftype() == "TEXT" and e.dxf.layer == "LAYOUT-TITLEBLOCK"
    ]
    joined_title = "\n".join(title_texts)
    assert "daysPerWeek" not in joined_title
    assert "resolvedScope=" not in joined_title
    assert "每周工作天数" in joined_title

    audit_layer = doc.layers.get("LAYOUT-AUDIT")
    assert audit_layer.is_off()
    audit_texts = "\n".join(
        e.dxf.text for e in doc.modelspace() if e.dxftype() == "TEXT" and e.dxf.layer == "LAYOUT-AUDIT"
    )
    assert "resolvedScope=pr_only" in audit_texts
    assert "daysPerWeek" in audit_texts

    # 4) 待选态、空 FT、断路 s03 CLI 与 HTML 均不得输出占位成本；真实零成本对照仍 available=True
    base_case = load_case(CASE_DIR)
    amb_results = [ev.evaluate_scenario(base_case, base_case.scenario(S02))]
    amb_cmp = ev.compare(amb_results, base_case)
    amb_html = _strip_details(render_html(base_case, amb_results, amb_cmp, FIXED))
    assert "可给出排名与经济结论" not in amb_html

    proc_amb = _run_cli(
        [
            "compare",
            "--case",
            str(CASE_DIR),
            "--scenario",
            S01,
            "--scenario",
            S02,
            "--no-store",
            "--out",
            str(tmp_path / "out-amb"),
        ]
    )
    assert proc_amb.returncode == 0, proc_amb.stderr
    assert "年化成本 待选" in proc_amb.stdout
    assert "0.00 元/年" not in proc_amb.stdout

    # 空 FT 案例 CLI：年化成本不可用，不得显示 0.00 元/年 占位
    no_ft_dir = _copy_case(tmp_path, "no_ft_cli")
    nf_anchors_path = no_ft_dir / "anchors.json"
    nf_anchors = json.loads(nf_anchors_path.read_text(encoding="utf-8"))
    kept_flows = [f for f in nf_anchors["materialFlowSpecs"] if f.get("flowType") != "from_to_trip"]
    kept_ids = {f["id"] for f in kept_flows}
    nf_anchors["materialFlowSpecs"] = kept_flows
    nf_anchors["canonicalRelations"] = [
        rel
        for rel in nf_anchors.get("canonicalRelations", [])
        if (rel.get("target") or {}).get("kind") != "MaterialFlowSpec"
        or (rel.get("target") or {}).get("id") in kept_ids
    ]
    nf_anchors_path.write_text(json.dumps(nf_anchors, ensure_ascii=False, indent=2), encoding="utf-8")
    proc_empty_ft = _run_cli(
        [
            "calculate",
            "--case",
            str(no_ft_dir),
            "--scenario",
            S02,
            "--flow-scope",
            "ft_only",
            "--no-store",
            "--out",
            str(tmp_path / "out-empty-ft"),
        ]
    )
    assert proc_empty_ft.returncode == 0, proc_empty_ft.stderr
    assert "年化运行成本：不可用" in proc_empty_ft.stdout
    assert "0.00 元/年" not in proc_empty_ft.stdout

    # 断路情景 s03：不得报出 91,421.37 占位成本
    proc_s03 = _run_cli(
        [
            "compare",
            "--case",
            str(disjoint_dir),
            "--scenario",
            S03,
            "--no-store",
            "--out",
            str(tmp_path / "out-s03"),
        ]
    )
    assert proc_s03.returncode == 0, proc_s03.stderr
    assert "91,421" not in proc_s03.stdout
    assert "不可用" in proc_s03.stdout

    zero_cost_dir = _copy_case(tmp_path, "zero_cost_cli")
    zc_anchors_path = zero_cost_dir / "anchors.json"
    zc_anchors = json.loads(zc_anchors_path.read_text(encoding="utf-8"))
    for eqp in zc_anchors["handlingEquipmentProfiles"]:
        eqp["costModel"]["laborCostPerHr"] = 0.0
        eqp["costModel"]["energyCostPerHr"] = 0.0
    zc_anchors_path.write_text(json.dumps(zc_anchors, ensure_ascii=False, indent=2), encoding="utf-8")
    zero_eval = ev.evaluate_scenario(load_case(zero_cost_dir), load_case(zero_cost_dir).scenario(S02), flow_scope="ft_only")
    assert zero_eval.receipt["metricSummary"]["metricAvailability"]["annualOpex"]["available"] is True
    assert zero_eval.receipt["metricSummary"]["businessMetrics"]["annualOpex"] == pytest.approx(0.0)
    proc_zero = _run_cli(
        [
            "calculate",
            "--case",
            str(zero_cost_dir),
            "--scenario",
            S02,
            "--flow-scope",
            "ft_only",
            "--no-store",
            "--out",
            str(tmp_path / "out-zero"),
        ]
    )
    assert proc_zero.returncode == 0, proc_zero.stderr
    assert "年化运行成本：0.00 元/年" in proc_zero.stdout


# ---------------------------------------------------------------------------
# 规格 5：Pareto 统计区分原声明、内层实参和最终解析值
# ---------------------------------------------------------------------------


def test_spec05_pareto_stats_separate_declared_inner_and_resolved_scope() -> None:
    base_case = load_case(CASE_DIR)
    disjoint = _with_case_meta(base_case, prFtOverlapStatus="disjoint_confirmed")
    scenario = disjoint.scenario(S02)

    # 1) 顶层传 ft_only、嵌套声明 pr_only
    opt_override = _base_solver_opt(scenario, weights=PHYSICAL_WEIGHTS, scope="pr_only")
    res_override = optimize_pareto(
        disjoint,
        scenario,
        opt_override,
        budget_levels=[0.0],
        pareto_metric="objectiveScore",
        flow_scope="ft_only",
        computed_at=FIXED,
    )
    top_stats = res_override.solver_stats
    assert top_stats["declaredPhysicalDistanceScope"] == "pr_only"
    assert top_stats["requestedFlowScope"] == "ft_only"
    assert top_stats["innerPhysicalDistanceScope"] == "ft_only"
    assert top_stats["resolvedScope"] == "ft_only"
    sub = top_stats["subSolves"][0]
    assert sub["declaredPhysicalDistanceScope"] == "pr_only"
    assert sub["innerPhysicalDistanceScope"] == "ft_only"
    assert sub["resolvedScope"] == "ft_only"

    # 2) 确认独立后 auto 自动合并：effectiveInnerPhysicalDistanceScope 与 resolvedScope 均为 physical_pr_ft
    opt_auto = _base_solver_opt(scenario, weights=PHYSICAL_WEIGHTS, scope=None)
    res_auto = optimize_pareto(
        disjoint,
        scenario,
        opt_auto,
        budget_levels=[0.0],
        pareto_metric="objectiveScore",
        computed_at=FIXED,
    )
    assert res_auto.solver_stats["effectiveInnerPhysicalDistanceScope"] == "physical_pr_ft"
    assert res_auto.solver_stats["resolvedScope"] == "physical_pr_ft"
    assert res_auto.solver_stats["subSolves"][0]["effectiveInnerPhysicalDistanceScope"] == "physical_pr_ft"
    assert res_auto.solver_stats["subSolves"][0]["resolvedScope"] == "physical_pr_ft"


# ---------------------------------------------------------------------------
# 规格 6 & 规范 2：缺失来源在提交前直接 422（不返 202 到后台失败）
# ---------------------------------------------------------------------------


def test_spec06_norm02_missing_ft_rejected_synchronously_with_422(
    isolated_client: tuple[TestClient, Path],
) -> None:
    client, workspaces = isolated_client
    draft_id = _clone_to_workspace(client, S02, "draft-noft")
    anchors_path = workspaces / CASE_ID / "anchors.json"
    anchors = json.loads(anchors_path.read_text(encoding="utf-8"))
    anchors["materialFlowSpecs"] = [
        f for f in anchors["materialFlowSpecs"] if f.get("flowType") != "from_to_trip"
    ]
    anchors_path.write_text(json.dumps(anchors, ensure_ascii=False, indent=2), encoding="utf-8")

    case_yaml = workspaces / CASE_ID / "case.yaml"
    case_yaml.write_text(
        case_yaml.read_text(encoding="utf-8") + "\nprFtOverlapStatus: disjoint_confirmed\n",
        encoding="utf-8",
    )

    loaded = load_case(workspaces / CASE_ID)
    opt = _base_solver_opt(loaded.scenario(draft_id), weights=PHYSICAL_WEIGHTS)

    for bad_metric in ("tvdActualFt", "tvdActualPhysical"):
        resp = client.post(
            f"/api/cases/{CASE_ID}/scenarios/{draft_id}/optimize/pareto",
            json={
                "paretoMetric": bad_metric,
                "budgetLevels": [0.0],
                "solverOptOverride": opt,
            },
        )
        assert resp.status_code == 422, f"{bad_metric}: {resp.status_code} {resp.text}"

    # 有效纯 SU 双请求仍 202 并完成
    for su_metric, su_weights in (("tvdActualSu", PHYSICAL_WEIGHTS), ("objectiveScore", PURE_SU_WEIGHTS)):
        su_opt = _base_solver_opt(loaded.scenario(draft_id), weights=su_weights)
        resp = client.post(
            f"/api/cases/{CASE_ID}/scenarios/{draft_id}/optimize/pareto",
            json={
                "paretoMetric": su_metric,
                "budgetLevels": [0.0],
                "solverOptOverride": su_opt,
            },
        )
        assert resp.status_code == 202, resp.text
        done = _poll_job(client, resp.json()["jobId"])
        assert done["status"] == "completed", done


# ---------------------------------------------------------------------------
# 规格 7 & 8：等价 PR 请求同判、派生草稿继承侧车、subjectiveMode 失效感知
# ---------------------------------------------------------------------------


def test_spec07_spec08_calibration_equivalence_inherited_draft_and_subjective_mode(
    tmp_path: Path,
) -> None:
    src = _copy_case(tmp_path)
    case = _with_case_meta(load_case(src), defaultPhysicalFlowScope="pr_only")
    scenario = case.scenario(S02)
    store = LayoutStore(tmp_path / "r4.db")
    try:
        pr_hashes = ev.evaluate_scenario(case, scenario, flow_scope="pr_only").receipt["inputHashes"]
        imported = br.import_simio_results(
            case,
            scenario,
            _simio_bytes(pr_hashes, peak_factor=9.0),
            dry_run=False,
            store=store,
            flow_scope="pr_only",
        )
        assert imported["calibrationStatus"] == "verified"

        # 规格 7：等价省略范围与显式 pr_only 同判 verified
        h_explicit = br.current_calibration_hashes(case, scenario, flow_scope="pr_only")
        h_auto = br.current_calibration_hashes(case, scenario, flow_scope=None)
        assert h_explicit["effectiveConfigSha256"] == h_auto["effectiveConfigSha256"]

        # 模拟 compare._simio_by_scenario 省略范围
        fake_ref = type("Ref", (), {"package": case, "scenario": scenario})()
        simio_map = compare_router._simio_by_scenario(store, CASE_ID, [fake_ref], resolved_scope=None)
        entry = simio_map[S02]
        assert entry["effectiveCalibrationStatus"] == "verified"
        assert entry["latestCalibrationStatus"] == "verified"
        assert entry["isStale"] is False

        # 派生草稿无本地 simio_runs 记录但继承侧车 → 仍暴露 effective* 状态
        derived_dir = src / "scenarios" / "derived_copy"
        shutil.copytree(scenario.scenario_dir, derived_dir)
        scn_yaml = derived_dir / "scenario.yaml"
        scn_yaml.write_text(
            scn_yaml.read_text(encoding="utf-8").replace(f"scenarioId: {S02}", "scenarioId: derived_copy"),
            encoding="utf-8",
        )
        derived_case = _with_case_meta(load_case(src), defaultPhysicalFlowScope="pr_only")
        derived_ref = type("Ref", (), {"package": derived_case, "scenario": derived_case.scenario("derived_copy")})()
        derived_map = compare_router._simio_by_scenario(
            store, CASE_ID, [derived_ref], resolved_scope="pr_only"
        )
        assert "derived_copy" in derived_map
        assert derived_map["derived_copy"]["effectiveCalibrationStatus"] == "verified"
        assert derived_map["derived_copy"]["latestRunId"] is None

        # 规格 8：导出改 subjectiveMode=legacy_unnormalized → 旧校准判 stale 并排除峰值 9
        reloaded_case = _with_case_meta(load_case(src), defaultPhysicalFlowScope="pr_only")
        reloaded_scn = reloaded_case.scenario(S02)
        pkg_norm = br.build_simio_package(
            reloaded_case, reloaded_scn, flow_scope="pr_only", subjective_mode="normalized"
        )
        pkg_legacy = br.build_simio_package(
            reloaded_case, reloaded_scn, flow_scope="pr_only", subjective_mode="legacy_unnormalized"
        )
        assert pkg_norm["inputHashes"]["effectiveConfigSha256"] != pkg_legacy["inputHashes"]["effectiveConfigSha256"]
        assert pkg_norm["desSimConfig"]["peakFactor"] == pytest.approx(9.0)
        assert "peakFactor" not in (pkg_legacy["desSimConfig"] or {})
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 规格 9：多重故障（含残留 des_sim.json 删不掉）重启后仍阻断
# ---------------------------------------------------------------------------


def test_spec09_multifault_unrestorable_calibration_stays_blocked(tmp_path: Path) -> None:
    src = _copy_case(tmp_path)
    case = load_case(src)
    scenario = case.scenario(S02)
    des_sim_path = Path(scenario.scenario_dir) / "views" / "des_sim.json"
    sidecar_path = br.calibration_sidecar_path(scenario)
    store = LayoutStore(tmp_path / "mf.db")
    try:
        pr_hashes = ev.evaluate_scenario(case, scenario, flow_scope="pr_only").receipt["inputHashes"]
        ft_hashes = ev.evaluate_scenario(case, scenario, flow_scope="ft_only").receipt["inputHashes"]
        br.import_simio_results(
            case, scenario, _simio_bytes(pr_hashes, peak_factor=9.0), dry_run=False, store=store, flow_scope="pr_only"
        )

        orig_write_json = br._write_json_atomic
        orig_write_bytes = br._write_bytes_atomic
        orig_unlink = Path.unlink

        def _fail_sidecar(path: Path, payload: Any) -> None:
            if Path(path) == sidecar_path:
                raise OSError("injected sidecar write failure")
            return orig_write_json(path, payload)

        def _fail_restore_view(path: Path, data: bytes) -> None:
            if Path(path) == des_sim_path and b'"peakFactor": 9' in data:
                raise OSError("injected restore view failure")
            return orig_write_bytes(path, data)

        def _fail_unlink_view(self: Path, missing_ok: bool = False) -> None:
            if self == des_sim_path:
                raise OSError("injected unlink failure")
            return orig_unlink(self, missing_ok=missing_ok)

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(br, "_write_json_atomic", _fail_sidecar)
            patch.setattr(br, "_write_bytes_atomic", _fail_restore_view)
            patch.setattr(Path, "unlink", _fail_unlink_view)
            with pytest.raises(br.SimioBridgeError) as exc:
                br.import_simio_results(
                    case,
                    scenario,
                    _simio_bytes(ft_hashes, peak_factor=6.0),
                    dry_run=False,
                    store=store,
                    flow_scope="ft_only",
                )
        assert exc.value.error_code == "SIMIO_STATE_RESTORE_FAILED"

        # 重载后必须仍然阻断，不得把残留新峰值 6 当成 unrecorded 手工视图放行
        reloaded = load_case(src)
        reloaded_scn = reloaded.scenario(S02)
        cal = br.des_sim_calibration_state(reloaded, reloaded_scn, flow_scope="pr_only")
        assert cal["isBlocked"] is True
        assert cal["verificationStatus"] == "unverified"
        cg = congestion(reloaded, reloaded_scn, flow_scope="pr_only")
        assert cg["assumptions"]["isUnapprovedAssumption"] is True
        pkg = br.build_simio_package(reloaded, reloaded_scn, flow_scope="pr_only")
        assert "peakFactor" not in (pkg["desSimConfig"] or {})

        # 对照：合法历史手工 views/des_sim.json（无侧车无 pending 锁）仍为 unrecorded
        manual_dir = _copy_case(tmp_path, "manual")
        manual_case = load_case(manual_dir)
        manual_scn = manual_case.scenario(S02)
        manual_view = Path(manual_scn.scenario_dir) / "views" / "des_sim.json"
        manual_des_sim = json.loads(_simio_bytes(None, peak_factor=3.0).decode("utf-8"))["desSim"]
        manual_des_sim["viewDomain"] = "des_sim"
        manual_des_sim["schemaVersion"] = "1.0.0"
        manual_view.write_text(json.dumps(manual_des_sim), encoding="utf-8")
        manual_cal = br.des_sim_calibration_state(load_case(manual_dir), load_case(manual_dir).scenario(S02))
        assert manual_cal["verificationStatus"] == "unrecorded"
        assert manual_cal["isBlocked"] is False
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 规格 10：纯主观寻优更换经济来源不得从 135 分变无解
# ---------------------------------------------------------------------------


def test_spec10_pure_su_remains_feasible_when_economic_edge_removed() -> None:
    base_case = load_case(CASE_DIR)
    scenario = base_case.scenario(S02)
    layout = copy.deepcopy(scenario.layout)
    layout["aisleGraph"]["edges"] = [
        e for e in layout["aisleGraph"]["edges"] if e.get("edgeId") != "e-mn1-mn2"
    ]
    broken_scn = replace(scenario, views={**scenario.views, "layout_2d": layout})

    for overlap, scope in (
        ("unknown", None),
        ("unknown", "pr_only"),
        ("unknown", "ft_only"),
        ("disjoint_confirmed", None),
    ):
        case = _with_case_meta(base_case, prFtOverlapStatus=overlap)
        opt = _base_solver_opt(broken_scn, weights=PURE_SU_WEIGHTS, scope=scope)
        res = optimize_pareto(
            case,
            broken_scn,
            opt,
            budget_levels=[0.0],
            pareto_metric="tvdActualSu",
            computed_at=FIXED,
        )
        assert res.status == "completed", (overlap, scope)
        assert len(res.frontier) == 1, (overlap, scope)
        assert res.frontier[0].metric_value == pytest.approx(135.0)
        if overlap == "disjoint_confirmed" or scope in ("pr_only", "ft_only"):
            # 断路经济来源须限制经济结论（不得输出有效年节约/回收期）
            assert res.frontier[0].annual_opex_saving is None
            assert res.frontier[0].payback_years is None

    # 四个后端对同一断路纯 SU 输入的资格一致性（均得 135 分可行推荐解）
    pr_case = _with_case_meta(base_case, prFtOverlapStatus="unknown")
    for method, mip_backend in (
        ("qap_cp_sat", "auto"),
        ("qap_mip", "gurobi"),
        ("simulated_annealing", "auto"),
        ("tabu_search", "auto"),
    ):
        opt = _base_solver_opt(broken_scn, weights=PURE_SU_WEIGHTS, scope="pr_only", method=method)
        single = optimize(
            pr_case,
            broken_scn,
            opt,
            mip_backend=mip_backend,
            computed_at=FIXED,
        )
        assert single.status == "completed", (method, mip_backend)
        assert single.candidates, (method, mip_backend)
        top = single.candidates[0]
        assert top.is_eligible_for_recommendation is True, (method, mip_backend, top.ineligible_reasons)
        assert top.objective["score"] == pytest.approx(135.0), (method, mip_backend)


# ---------------------------------------------------------------------------
# 规格 11：已确认独立断路时不得误报 PR/FT 重叠
# ---------------------------------------------------------------------------


def test_spec11_disjoint_confirmed_unreachable_does_not_misreport_overlap() -> None:
    base_case = _with_case_meta(load_case(CASE_DIR), prFtOverlapStatus="disjoint_confirmed")
    scenario = base_case.scenario(S03)
    opt = _base_solver_opt(base_case.scenario(S02), weights=PHYSICAL_WEIGHTS)
    res = optimize_pareto(
        base_case,
        scenario,
        opt,
        budget_levels=[0.0, 300.0],
        pareto_metric="tvdActualPhysical",
        computed_at=FIXED,
    )
    assert res.status == "completed"
    assert res.frontier == []
    assert len(res.all_points) >= 1
    assert all(not p.is_eligible_for_recommendation for p in res.all_points)

    # 真正未确认重叠时仍须拦截
    amb_case = _with_case_meta(load_case(CASE_DIR), prFtOverlapStatus="unknown")
    with pytest.raises(mp.MetricPolicyError) as exc:
        optimize_pareto(
            amb_case,
            amb_case.scenario(S02),
            opt,
            budget_levels=[0.0],
            pareto_metric="tvdActualPhysical",
            computed_at=FIXED,
        )
    assert exc.value.error_code in (mp.CODE_AMBIGUOUS_PR_FT_OVERLAP, mp.CODE_SCOPE_CONFLICT_PR_FT_OVERLAP)


# ---------------------------------------------------------------------------
# 规格 12：已完成但无推荐前沿的异步任务不得误报 failed
# ---------------------------------------------------------------------------


def test_spec12_async_pareto_empty_frontier_with_diagnostic_is_completed(
    isolated_client: tuple[TestClient, Path],
) -> None:
    client, workspaces = isolated_client
    draft_id = _clone_to_workspace(client, S02, "draft-pr-only")
    anchors_path = workspaces / CASE_ID / "anchors.json"
    anchors = json.loads(anchors_path.read_text(encoding="utf-8"))
    anchors["materialFlowSpecs"] = [
        f for f in anchors["materialFlowSpecs"] if f.get("flowType") == "process_routing"
    ]
    kept_flow_ids = {f["id"] for f in anchors["materialFlowSpecs"]}
    anchors["canonicalRelations"] = [
        rel
        for rel in anchors.get("canonicalRelations", [])
        if (rel.get("target") or {}).get("kind") != "MaterialFlowSpec"
        or (rel.get("target") or {}).get("id") in kept_flow_ids
    ]
    anchors_path.write_text(json.dumps(anchors, ensure_ascii=False, indent=2), encoding="utf-8")

    loaded = load_case(workspaces / CASE_ID)
    su_opt = _base_solver_opt(loaded.scenario(draft_id), weights=PURE_SU_WEIGHTS)
    resp = client.post(
        f"/api/cases/{CASE_ID}/scenarios/{draft_id}/optimize/pareto",
        json={
            "paretoMetric": "objectiveScore",
            "budgetLevels": [0.0],
            "solverOptOverride": su_opt,
        },
    )
    assert resp.status_code == 202, resp.text
    done = _poll_job(client, resp.json()["jobId"])
    assert done["status"] == "completed", done
    assert done["paretoFrontier"] == []
    assert len(done["allBudgetPoints"]) == 1


# ---------------------------------------------------------------------------
# 规格 13 + 4 组重试契约（跨口径、跨日、A→B→A、显式恢复）
# ---------------------------------------------------------------------------


def test_spec13_and_retry_contract_preserve_history_and_active_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = _copy_case(tmp_path)
    case = load_case(src)
    scenario = case.scenario(S02)
    store = LayoutStore(tmp_path / "retry.db")
    try:
        pr_hashes = ev.evaluate_scenario(case, scenario, flow_scope="pr_only").receipt["inputHashes"]
        raw_a = _simio_bytes(pr_hashes, peak_factor=9.0)
        raw_b = _simio_bytes(pr_hashes, peak_factor=4.0)

        class _Clock:
            current = datetime(2027, 1, 1, 23, 58, 0, tzinfo=timezone.utc)

            @classmethod
            def now(cls, tz: Any = None) -> datetime:
                return cls.current

        monkeypatch.setattr(br, "datetime", _Clock)

        # 1) 上传 A（PR 核验生效，峰值 9）
        r_a = br.import_simio_results(case, scenario, raw_a, dry_run=False, store=store, flow_scope="pr_only")
        assert r_a["calibrationStatus"] == "verified"
        assert r_a["isCurrentlyActive"] is True

        # 2) 同一原始文件 A 换 FT 口径提交 → 独立编号留痕，原 PR 记录保持 verified 未被覆写
        r_a_ft = br.import_simio_results(case, scenario, raw_a, dry_run=False, store=store, flow_scope="ft_only")
        assert r_a_ft["calibrationStatus"] == "stale"
        assert r_a_ft["activeViewWritten"] is False
        assert r_a_ft["runId"] != r_a["runId"]
        orig_pr = store.get_simio_run(r_a["runId"])
        assert orig_pr is not None
        assert orig_pr["payload"]["calibrationStatus"] == "verified"
        assert orig_pr["payload"]["activeViewWritten"] is True

        # 3) 跨日同上下文重试 A → 返回原编号，不新增行、不改 storedAt
        _Clock.current = datetime(2027, 1, 2, 0, 0, 20, tzinfo=timezone.utc)
        r_a_retry = br.import_simio_results(case, scenario, raw_a, dry_run=False, store=store, flow_scope="pr_only")
        assert r_a_retry["runId"] == r_a["runId"]
        assert r_a_retry["isDuplicateRetry"] is True
        assert r_a_retry["storedAt"] == r_a["storedAt"]
        assert len(store.list_simio_runs(CASE_ID, S02)) == 2

        # 4) 上传 B（峰值 4）使 B 生效，再重试 A（A→B→A）→ 返回 A 原记录、当前仍为 B（峰值 4）
        r_b = br.import_simio_results(case, scenario, raw_b, dry_run=False, store=store, flow_scope="pr_only")
        assert r_b["isCurrentlyActive"] is True
        r_aba = br.import_simio_results(case, scenario, raw_a, dry_run=False, store=store, flow_scope="pr_only")
        assert r_aba["runId"] == r_a["runId"]
        assert r_aba["isDuplicateRetry"] is True
        assert r_aba["isCurrentlyActive"] is False
        assert r_aba["activeRunId"] == r_b["runId"]
        assert br.read_calibration_sidecar(scenario)["runId"] == r_b["runId"]
        current_view = json.loads((Path(scenario.scenario_dir) / "views" / "des_sim.json").read_text("utf-8"))
        assert current_view["peakFactor"] == pytest.approx(4.0)

        # 5) 显式恢复历史版本 A → 重验通过后切换并独立留痕
        _Clock.current = datetime(2027, 1, 2, 0, 5, 0, tzinfo=timezone.utc)
        restored = br.restore_simio_run(
            case, scenario, r_a["runId"], store=store, flow_scope="pr_only"
        )
        assert restored["isRestore"] is True
        assert restored["restoredFromRunId"] == r_a["runId"]
        assert restored["runId"] != r_a["runId"]
        restored_view = json.loads((Path(scenario.scenario_dir) / "views" / "des_sim.json").read_text("utf-8"))
        assert restored_view["peakFactor"] == pytest.approx(9.0)
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 规格 14：校准预览与正式重算使用同一峰值
# ---------------------------------------------------------------------------


def test_spec14_calibration_preview_matches_committed_recalculation(tmp_path: Path) -> None:
    src = _copy_case(tmp_path)
    case = load_case(src)
    scenario = case.scenario(S02)
    store = LayoutStore(tmp_path / "p14.db")
    try:
        pr_hashes = ev.evaluate_scenario(case, scenario, flow_scope="pr_only").receipt["inputHashes"]
        ft_hashes = ev.evaluate_scenario(case, scenario, flow_scope="ft_only").receipt["inputHashes"]
        br.import_simio_results(
            case, scenario, _simio_bytes(pr_hashes, peak_factor=9.0), dry_run=False, store=store, flow_scope="pr_only"
        )

        ft_payload = _simio_bytes(ft_hashes, peak_factor=6.0)
        preview = br.import_simio_results(case, scenario, ft_payload, dry_run=True, flow_scope="ft_only")
        committed = br.import_simio_results(
            case, scenario, ft_payload, dry_run=False, store=store, flow_scope="ft_only"
        )
        reloaded_cg = congestion(load_case(src), load_case(src).scenario(S02), flow_scope="ft_only")

        expected_rho = _max_rho(reloaded_cg)
        assert preview["congestionPreview"]["effectiveWillApply"] is True
        assert preview["congestionPreview"]["after"]["maxRhoPeak"] == pytest.approx(expected_rho)
        assert preview["congestionPreview"]["after"]["isUnapprovedAssumption"] is False
        assert committed["congestionPreview"]["after"]["maxRhoPeak"] == pytest.approx(expected_rho)
        assert committed["congestionPreview"]["after"]["isUnapprovedAssumption"] is False
        assert expected_rho == pytest.approx(0.5)
    finally:
        store.close()
