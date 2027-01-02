"""阶段 7A-1 **第三次**独立复审的永久回归测试（9 项规格问题 + 4 项规范建议）。

每项反例均按《阶段 7A-1 第三次独立复审与返修指令》复现；返修前快照上失败、返修后通过。
只用内存对象、基准案例的临时副本与临时 SQLite：不连接真实 ``output/layout.db``、
不写仓库、不改冻结资产、不放宽既有断言、不特判案例编号。

规格：

1. 纯主观目标的推荐资格**双向**正确（有有效 SU → 135 分候选可推荐；删掉全部 SU → 不可推荐、前沿为空）。
2. 两种纯主观表述（``tvdActualSu`` 与纯 SU 权重的 ``objectiveScore``）的 Pareto 都成功且轮询到终态；
   真正依赖物理来源的混合目标仍在**提交前**拦截。
3. 布局不变 / 零投资时基线与候选**经济同源**：两个成本都按 FT、节约为 0、回收期为空；
   无法同源时经济差值与回收期一律为空；有搬迁的档位仍可产生真实节约（禁止把零预算硬编码为零）。
4. 命令行与比较 API 共用**计算前**解析：同一 FT 排名指标的两种等价表达结论一致；PR 反向同样成立；
   未决时显示「待选」，不得输出占位成本与回收期。
5. 失效校准在**克隆 / 采纳 / 导出（JSON 与 XLSX）**时不得重新生效；有效同源校准与手工输入继续保留。
6. 比较与拥堵对同一校准同判：按已解析的物理来源计算校准依赖（等价 PR 请求同判、真正切 FT 继续阻断），
   并分别识别「当前生效编号」与「最近上传编号」及各自状态。
7. 两次不同回传不得共用编号互相覆盖：数据库与磁盘都能分别回读，原有效记录不被替换。
8. 生效视图 + 核验侧车 + 留档 + 数据库视为一次逻辑更新：首个文件 / 第二个文件 / 落库失败均整体回滚；
   恢复不了时必须阻断使用。
9. Pareto 顶层与子任务区分**嵌套声明**与**生效值**；同档两个走廊组合各自可追溯最终复核分与生效配置，
   失败或无候选时记录原因。

规范建议：

1. 命令行不得自行组装比较请求（与规格 4 同一修复）。
2. 生效目标及其依赖只解析一次（``resolve_effective_objective``），预检 / 执行 / 资格判断共用。
3. 默认报告与 DXF 图签的周期 / 来源 / 可比状态用中文业务说明，机器值保留在审计明细与结构化输出。
4. 签认记录「最新一条」的排序条件只维护一份（保留同秒多次签认语义）。
"""

from __future__ import annotations

import io
import json
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from engine.adapters import simio_bridge as br
from engine.exporters.report_exporter import render_html
from engine.parsers.case_loader import CasePackage, ScenarioPackage, load_case
from engine.solvers import evaluator as ev
from engine.solvers import metric_policy as mp
from engine.solvers.optimizer import optimize
from engine.solvers.pareto import optimize_pareto
from engine.solvers.sensitivity import congestion
from engine.storage.sqlite_store import (
    GOVERNANCE_LATEST_ORDER_BY,
    LayoutStore,
    latest_governance_review_readonly,
)
from web.api.deps import Settings, get_settings
from web.api.jobs import shutdown_job_managers
from web.api.main import app

ROOT = Path(__file__).resolve().parents[1]
CASE_ID = "bm_mfg_wh_01"
CASE_DIR = ROOT / "cases" / "benchmarks" / CASE_ID
S01 = "s01_baseline"
S02 = "s02_improved"
FIXED = "2026-12-25T06:30:00+08:00"
FT_ONLY_OPEX = 9635.416666666666
PURE_SU_WEIGHTS = {
    "tvdActual": 0.0,
    "subjectivePreference": 1.0,
    "handlingHours": 0.0,
    "crossings": 0.0,
    "relocationPenalty": 0.0,
}
MIXED_WEIGHTS = {
    "tvdActual": 1.0,
    "subjectivePreference": 1.0,
    "handlingHours": 0.0,
    "crossings": 0.0,
    "relocationPenalty": 0.0,
}
TERMINAL_JOB_STATUSES = ("completed", "failed", "cancelled")


# ---------------------------------------------------------------------------
# 夹具与工具
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def raw_case() -> CasePackage:
    """基准案例原样加载：``prFtOverlapStatus`` 缺省 → PR/FT 未确认互不重叠。"""
    return load_case(CASE_DIR)


@pytest.fixture(scope="module")
def merged_case(raw_case: CasePackage) -> CasePackage:
    """内存副本：确认 PR/FT 互不重叠（不改磁盘、不改冻结资产）。"""
    return replace(raw_case, case_meta={**raw_case.case_meta, "prFtOverlapStatus": "disjoint_confirmed"})


@pytest.fixture(scope="module")
def pr_only_case(raw_case: CasePackage) -> CasePackage:
    """内存副本：删除全部主观关系（只留 PR），用于「缺 SU 不得推荐」负例。"""
    specs = [
        flow
        for flow in raw_case.anchors["materialFlowSpecs"]
        if str(flow.get("flowType")) == "process_routing"
    ]
    return replace(raw_case, anchors={**raw_case.anchors, "materialFlowSpecs": specs})


@pytest.fixture(scope="module")
def s02(raw_case: CasePackage) -> ScenarioPackage:
    return raw_case.scenario(S02)


@pytest.fixture(scope="module")
def solver_opt(s02: ScenarioPackage) -> dict[str, Any]:
    return s02.view("solver_opt")


@pytest.fixture()
def api_settings(tmp_path: Path) -> Settings:
    return Settings(
        project_root=ROOT,
        benchmarks_dir=ROOT / "cases" / "benchmarks",
        examples_dir=ROOT / "cases" / "examples",
        workspaces_dir=tmp_path / "workspaces",
        db_path=tmp_path / "layout.db",
    )


@pytest.fixture()
def client(api_settings: Settings) -> Iterator[TestClient]:
    app.dependency_overrides[get_settings] = lambda: api_settings
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    shutdown_job_managers(wait=True)


def _case_path(scenario_id: str) -> str:
    return f"/api/cases/{CASE_ID}/scenarios/{scenario_id}"


def _wait_job(client: TestClient, job_id: str, timeout_sec: float = 180.0) -> dict[str, Any]:
    """轮询异步任务至**终态**（第三次复审规格 2：永久测试必须轮询到终态）。"""
    deadline = time.monotonic() + timeout_sec
    payload: dict[str, Any] = {}
    while time.monotonic() < deadline:
        response = client.get(f"/api/jobs/{job_id}")
        assert response.status_code == 200, response.text
        payload = response.json()
        if payload["status"] in TERMINAL_JOB_STATUSES:
            return payload
        time.sleep(0.05)
    raise AssertionError(f"异步任务超时未结束：{payload}")


def _simio_payload(input_hashes: dict[str, Any], *, peak_factor: float = 1.35) -> dict[str, Any]:
    """构造合法 Simio 回传负载（指纹取自 ``#50`` 导出包）。"""
    return {
        "meta": {
            "sourceRunId": "simio-run-7a1-rework3",
            "modelVersion": "Simio 15.2",
            "sourceTimestamp": "2026-12-27T10:00:00+08:00",
        },
        "inputHashes": input_hashes,
        "desSim": {
            "shiftCalendar": {"shiftsPerDay": 2, "hoursPerShift": 4.0},
            "peakFactor": peak_factor,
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


def _simio_bytes(input_hashes: dict[str, Any], *, peak_factor: float = 1.35) -> bytes:
    return json.dumps(
        _simio_payload(input_hashes, peak_factor=peak_factor), ensure_ascii=False
    ).encode("utf-8")


def _upload(
    client: TestClient,
    scenario_id: str,
    input_hashes: dict[str, Any],
    *,
    peak_factor: float,
    flow_scope: str = "pr_only",
    keep_meta: bool = True,
) -> dict[str, Any]:
    payload = _simio_payload(input_hashes, peak_factor=peak_factor)
    if not keep_meta:
        payload["meta"] = {}
    response = client.post(
        f"{_case_path(scenario_id)}/import/simio",
        files={"file": ("simio.json", json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json")},
        data={"dryRun": "false", "flowScope": flow_scope},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _export_hashes(client: TestClient, scenario_id: str, flow_scope: str) -> dict[str, Any]:
    response = client.post(f"{_case_path(scenario_id)}/export/simio", json={"format": "json", "flowScope": flow_scope})
    assert response.status_code == 200, response.text
    return response.json()["inputHashes"]


def _congestion(client: TestClient, scenario_id: str, flow_scope: str) -> dict[str, Any]:
    response = client.post(f"{_case_path(scenario_id)}/congestion", json={"flowScope": flow_scope})
    assert response.status_code == 200, response.text
    return response.json()


def _compare_simio(client: TestClient, scenario_id: str, body: dict[str, Any]) -> dict[str, Any]:
    response = client.post(
        f"/api/cases/{CASE_ID}/compare", json={**body, "scenarioIds": [scenario_id]}
    )
    assert response.status_code == 200, response.text
    return response.json()["simioByScenario"][scenario_id]


def _clone(client: TestClient, new_id: str, source: str = S02) -> None:
    response = client.post(
        f"{_case_path(source)}/clone",
        json={"newScenarioId": new_id, "scenarioName": f"复审草稿 {new_id}", "description": "pytest"},
    )
    assert response.status_code == 201, response.text


def _copy_case(tmp_path: Path) -> Path:
    target = tmp_path / CASE_ID
    shutil.copytree(CASE_DIR, target)
    return target


def _load_comparison(out_dir: Path) -> dict[str, Any]:
    for path in sorted(out_dir.rglob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(data, dict) and "comparison" in data:
            return data["comparison"]
    raise AssertionError(f"未找到 comparison.json：{out_dir}")


def _run_cli(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "layout_cli.py"), *args],
        capture_output=True,
        encoding="utf-8",
        cwd=str(cwd),
    )


# ---------------------------------------------------------------------------
# 规格 1：纯主观目标的推荐资格双向正确
# ---------------------------------------------------------------------------


def test_rework3_pure_subjective_eligibility_is_bidirectional(
    raw_case: CasePackage,
    pr_only_case: CasePackage,
    s02: ScenarioPackage,
    solver_opt: dict[str, Any],
) -> None:
    """有有效 SU：135 分候选必须可推荐；删除全部 SU：任何候选都不得进入推荐。"""
    opt = {**solver_opt, "objectiveWeights": PURE_SU_WEIGHTS}

    usable = optimize(raw_case, s02, opt, computed_at=FIXED)
    assert usable.solver_stats["hasEligibleCandidate"] is True
    best = usable.candidates[0]
    assert best.objective["score"] == pytest.approx(135.0)
    assert best.is_eligible_for_recommendation is True
    assert best.ineligible_reasons == []

    missing = optimize(pr_only_case, s02, opt, computed_at=FIXED)
    assert missing.solver_stats["hasEligibleCandidate"] is False
    assert missing.candidates, "负例仍应保留诊断候选（不得删除候选代替修复）"
    assert all(not candidate.is_eligible_for_recommendation for candidate in missing.candidates)
    assert all(candidate.ineligible_reasons for candidate in missing.candidates)


@pytest.mark.parametrize("metric", ["tvdActualSu", "objectiveScore"])
def test_rework3_pure_subjective_frontier_matches_data_availability(
    raw_case: CasePackage,
    pr_only_case: CasePackage,
    s02: ScenarioPackage,
    solver_opt: dict[str, Any],
    metric: str,
) -> None:
    """两种纯主观表述：有效 SU → 前沿 1 点；缺 SU → 前沿 0 点（不得反向）。"""
    opt = {**solver_opt, "objectiveWeights": PURE_SU_WEIGHTS} if metric == "objectiveScore" else solver_opt

    usable = optimize_pareto(
        raw_case, s02, opt, pareto_metric=metric, budget_levels=[0], computed_at=FIXED
    ).to_dict()
    assert len(usable["paretoFrontier"]) == 1

    missing = optimize_pareto(
        pr_only_case, s02, opt, pareto_metric=metric, budget_levels=[0], computed_at=FIXED
    ).to_dict()
    assert missing["paretoFrontier"] == []


# ---------------------------------------------------------------------------
# 规格 2：纯主观任务不得「预检通过、后台失败」；混合目标仍须提交前拦截
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("metric", ["tvdActualSu", "objectiveScore"])
def test_rework3_pareto_job_polls_to_terminal_success(
    client: TestClient, solver_opt: dict[str, Any], metric: str
) -> None:
    """接口层：两种纯主观表述都提交成功并**轮询到终态 completed**（不得后台失败）。"""
    override = {**solver_opt, "objectiveWeights": PURE_SU_WEIGHTS}
    response = client.post(
        f"{_case_path(S02)}/optimize/pareto",
        json={
            "paretoMetric": metric,
            "budgetLevels": [0],
            "mipBackend": "ortools",
            "solverOptOverride": override,
        },
    )
    assert response.status_code == 202, response.text
    job = _wait_job(client, response.json()["jobId"])
    assert job["status"] == "completed", job.get("error")
    assert len(job.get("candidates") or []) >= 1


def test_rework3_mixed_objective_needing_physical_source_is_blocked_before_submit(
    client: TestClient, solver_opt: dict[str, Any]
) -> None:
    """真正依赖物理来源的混合目标：PR/FT 未确认互不重叠时必须在**提交前**拦截（422）。"""
    response = client.post(
        f"{_case_path(S02)}/optimize/pareto",
        json={
            "paretoMetric": "objectiveScore",
            "budgetLevels": [0],
            "mipBackend": "ortools",
            "solverOptOverride": {**solver_opt, "objectiveWeights": MIXED_WEIGHTS},
        },
    )
    assert response.status_code == 422, response.text
    assert response.json()["errorCode"] == "AMBIGUOUS_PR_FT_OVERLAP"


# ---------------------------------------------------------------------------
# 规格 3：布局不变时基线与候选经济必须同源
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("metric", ["tvdActualSu", "objectiveScore"])
def test_rework3_unchanged_layout_reports_zero_saving_from_same_source(
    merged_case: CasePackage, s02: ScenarioPackage, solver_opt: dict[str, Any], metric: str
) -> None:
    """零预算、布局完全不变：两个成本都按 FT 核算，节约为 0，回收期为空。"""
    opt = {**solver_opt, "objectiveWeights": PURE_SU_WEIGHTS} if metric == "objectiveScore" else solver_opt
    result = optimize_pareto(
        merged_case,
        s02,
        opt,
        flow_scope="ft_only",
        pareto_metric=metric,
        budget_levels=[0],
        computed_at=FIXED,
    )
    point = result.all_points[0]
    candidate = point.candidate

    assert candidate.layout["placements"] == s02.layout["placements"]
    assert point.total_investment == pytest.approx(0.0)
    assert candidate.evaluation.receipt["metricSummary"]["resolvedScope"] == "ft_only"

    baseline = ev.evaluate_scenario(merged_case, s02, flow_scope="ft_only", computed_at=FIXED)
    baseline_opex = baseline.receipt["metrics"]["annualOpex"]
    candidate_opex = candidate.evaluation.receipt["metrics"]["annualOpex"]
    # 同源：基线与候选都按 FT 核算，且数值相同
    assert baseline_opex == pytest.approx(FT_ONLY_OPEX)
    assert candidate_opex == pytest.approx(FT_ONLY_OPEX)
    assert point.annual_opex_saving == pytest.approx(0.0)
    assert point.payback_years is None


def test_rework3_economics_are_empty_when_source_cannot_be_shared(
    raw_case: CasePackage, s02: ScenarioPackage, solver_opt: dict[str, Any]
) -> None:
    """无法同源（纯主观口径、未确定物理来源）时经济差值与回收期一律为空。"""
    opt = {**solver_opt, "objectiveWeights": PURE_SU_WEIGHTS}
    result = optimize_pareto(
        raw_case, s02, opt, pareto_metric="objectiveScore", budget_levels=[0], computed_at=FIXED
    )
    for point in result.all_points:
        assert point.annual_opex_saving is None
        assert point.payback_years is None


def test_rework3_relocation_budget_still_produces_real_same_source_economics(
    merged_case: CasePackage, s02: ScenarioPackage, solver_opt: dict[str, Any]
) -> None:
    """对照：有搬迁预算时仍按同源口径给出真实节约（禁止把零预算结果硬编码为零）。"""
    result = optimize_pareto(
        merged_case,
        s02,
        solver_opt,
        flow_scope="ft_only",
        pareto_metric="tvdActualFt",
        budget_levels=[0, 50000],
        computed_at=FIXED,
    )
    baseline = ev.evaluate_scenario(merged_case, s02, flow_scope="ft_only", computed_at=FIXED)
    baseline_opex = baseline.receipt["metrics"]["annualOpex"]

    invested = [point for point in result.all_points if point.total_investment > 0]
    assert invested, "有搬迁预算的档位应产生真实搬迁（对照用例）"
    for point in result.all_points:
        if point.annual_opex_saving is None:
            continue
        candidate_opex = point.candidate.evaluation.receipt["metrics"]["annualOpex"]
        assert point.candidate.evaluation.receipt["metricSummary"]["resolvedScope"] == "ft_only"
        assert point.annual_opex_saving == pytest.approx(baseline_opex - candidate_opex)


# ---------------------------------------------------------------------------
# 规格 4 + 规范建议 1：命令行复用计算前解析
# ---------------------------------------------------------------------------


def test_rework3_cli_equivalent_ft_expressions_agree(tmp_path: Path) -> None:
    """同一 FT 排名指标的两种等价表达必须得到同一经济结论（−1,854.17 元）。"""
    src = _copy_case(tmp_path)
    case_yaml = src / "case.yaml"
    case_yaml.write_text(
        case_yaml.read_text(encoding="utf-8") + "\ndefaultPhysicalFlowScope: pr_only\n",
        encoding="utf-8",
    )

    observed: list[tuple[str, str, float]] = []
    for index, args in enumerate(
        (["--ranking-metric", "tvdActualFt"], ["--flow-scope", "ft_only"])
    ):
        out_dir = tmp_path / f"out-{index}"
        proc = _run_cli(
            ["compare", "--case", str(src), "--out", str(out_dir), "--no-store", *args],
            cwd=ROOT,
        )
        assert proc.returncode == 0, proc.stderr
        comparison = _load_comparison(out_dir)
        row = next(item for item in comparison["scenarios"] if item["scenarioId"] == S02)
        observed.append(
            (
                comparison["activeMetricKey"],
                row["metricSummary"]["resolvedScope"],
                round(row["deltaVsBaseline"]["annualOpexSaving"], 2),
            )
        )

    assert observed[0] == observed[1] == ("tvdActualFt", "ft_only", -1854.17)


def test_rework3_cli_pr_expression_uses_pr_source(tmp_path: Path) -> None:
    """PR 反向：显式 PR 排名指标必须先选 PR 来源再计算，且节约等于同源差额。"""
    src = _copy_case(tmp_path)
    case_yaml = src / "case.yaml"
    case_yaml.write_text(
        case_yaml.read_text(encoding="utf-8") + "\ndefaultPhysicalFlowScope: ft_only\n",
        encoding="utf-8",
    )
    out_dir = tmp_path / "out-pr"
    proc = _run_cli(
        ["compare", "--case", str(src), "--out", str(out_dir), "--no-store", "--ranking-metric", "tvdActualPr"],
        cwd=ROOT,
    )
    assert proc.returncode == 0, proc.stderr
    comparison = _load_comparison(out_dir)
    rows = {item["scenarioId"]: item for item in comparison["scenarios"]}
    row = rows[S02]
    baseline_row = rows[comparison["baselineScenarioId"]]

    assert comparison["activeMetricKey"] == "tvdActualPr"
    assert row["metricSummary"]["resolvedScope"] == "pr_only"
    assert baseline_row["metricSummary"]["resolvedScope"] == "pr_only"
    expected = baseline_row["metrics"]["annualOpex"] - row["metrics"]["annualOpex"]
    assert row["deltaVsBaseline"]["annualOpexSaving"] == pytest.approx(expected)


def test_rework3_cli_undecided_scope_shows_pending_without_placeholder_costs(tmp_path: Path) -> None:
    """未决（PR/FT 未确认互不重叠且未显式选择）：显示「待选」，不输出占位成本与回收期。"""
    src = _copy_case(tmp_path)
    out_dir = tmp_path / "out-undecided"
    proc = _run_cli(["compare", "--case", str(src), "--out", str(out_dir), "--no-store"], cwd=ROOT)
    assert proc.returncode == 0, proc.stderr

    comparison = _load_comparison(out_dir)
    assert comparison["requiresUserChoice"] is True
    for row in comparison["scenarios"]:
        assert row["deltaVsBaseline"] is None or row["deltaVsBaseline"]["annualOpexSaving"] is None
        assert row["paybackYears"] is None

    assert "待选" in proc.stdout
    assert "元/年" not in proc.stdout


# ---------------------------------------------------------------------------
# 规格 5：失效校准不得在克隆 / 采纳 / 导出时重新生效
# ---------------------------------------------------------------------------


def test_rework3_derived_scenarios_and_exports_do_not_resurrect_expired_calibration(
    client: TestClient, solver_opt: dict[str, Any]
) -> None:
    """克隆、采纳与两种导出都必须与拥堵共用同一核验结果；原草稿的正向校准继续有效。"""
    parent = "origin-a"
    _clone(client, parent)

    pr_hashes = _export_hashes(client, parent, "pr_only")
    first = _upload(client, parent, pr_hashes, peak_factor=9)
    assert first["calibrationStatus"] == "verified"

    # 正向：同源 PR 请求继续使用已核验的 9
    assert _congestion(client, parent, "pr_only")["assumptions"]["peakFactor"] == pytest.approx(9.0)
    # 反向：真正切到 FT 必须阻断
    assert _congestion(client, parent, "ft_only")["assumptions"]["peakFactor"] != pytest.approx(9.0)

    # 导出 JSON / XLSX 与拥堵共用核验结果
    exported = client.post(
        f"{_case_path(parent)}/export/simio", json={"format": "json", "flowScope": "ft_only"}
    )
    assert exported.status_code == 200, exported.text
    assert (exported.json().get("desSimConfig") or {}).get("peakFactor") != 9
    assert exported.json()["calibrationStatus"] == "stale"

    workbook_bytes = client.post(
        f"{_case_path(parent)}/export/simio", json={"format": "xlsx", "flowScope": "ft_only"}
    ).content
    workbook = load_workbook(io.BytesIO(workbook_bytes), read_only=True, data_only=True)
    assert not any(
        row[0] == "尖峰系数" and row[1] == 9 for row in workbook["项目与班次"].values
    )

    # 派生：克隆草稿必须重新核验（不得退回「无记录」旧行为）
    _clone(client, "child-a", source=parent)
    child = _congestion(client, "child-a", "ft_only")
    assert child["assumptions"]["peakFactor"] != pytest.approx(9.0)
    assert child["simioIsBlocked"] is True

    # 派生：采纳寻优候选同样必须重新核验
    job_response = client.post(
        f"{_case_path(parent)}/optimize",
        json={"physicalDistanceScope": "ft_only", "mipBackend": "ortools"},
    )
    assert job_response.status_code == 202, job_response.text
    job = _wait_job(client, job_response.json()["jobId"])
    assert job["status"] == "completed", job.get("error")
    assert job.get("candidates"), "采纳前置条件：任务应产生候选"
    adopted = client.post(
        f"/api/jobs/{job['jobId']}/candidates/1/adopt",
        json={"newScenarioId": "adopted-a", "scenarioName": "采用试算布局"},
    )
    assert adopted.status_code == 201, adopted.text
    adopted_state = _congestion(client, "adopted-a", "ft_only")
    assert adopted_state["assumptions"]["peakFactor"] != pytest.approx(9.0)
    assert adopted_state["simioIsBlocked"] is True


def test_rework3_manual_des_sim_without_record_keeps_previous_behavior(tmp_path: Path) -> None:
    """手工输入（无校准侧车）继续保留：``unrecorded`` 不阻断，导出仍带原值。"""
    src = _copy_case(tmp_path)
    scenario_dir = src / "scenarios" / S02
    views_dir = scenario_dir / "views"
    views_dir.mkdir(parents=True, exist_ok=True)
    (views_dir / "des_sim.json").write_text(
        json.dumps(
            {
                "viewDomain": "des_sim",
                "schemaVersion": "1.0.0",
                "shiftCalendar": {"shiftsPerDay": 2, "hoursPerShift": 4.0},
                "peakFactor": 1.5,
                "aisleCapacities": [],
                "equipmentReliability": [],
                "replicationCount": 10,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    case = load_case(src)
    scenario = case.scenario(S02)
    state = br.des_sim_calibration_state(case, scenario, flow_scope="pr_only")
    assert state["verificationStatus"] == "unrecorded"
    assert state["isBlocked"] is False

    package = br.build_simio_package(case, scenario, flow_scope="pr_only")
    assert package["desSimConfig"]["peakFactor"] == pytest.approx(1.5)
    assert package["calibration"]["isBlocked"] is False


# ---------------------------------------------------------------------------
# 规格 6：比较与拥堵对同一校准同判，并区分生效编号与最近上传编号
# ---------------------------------------------------------------------------


def test_rework3_compare_and_congestion_agree_on_calibration_state(client: TestClient) -> None:
    """等价 PR 请求同判；真正切 FT 继续阻断；A/B 并存时分别识别生效与最近上传。"""
    parent = "origin-b"
    _clone(client, parent)
    pr_hashes = _export_hashes(client, parent, "pr_only")
    verified = _upload(client, parent, pr_hashes, peak_factor=9)
    assert verified["calibrationStatus"] == "verified"

    by_scope = _compare_simio(client, parent, {"flowScope": "pr_only"})
    by_metric = _compare_simio(client, parent, {"rankingMetric": "tvdActualPr"})
    for record in (by_scope, by_metric):
        assert record["calibrationStatus"] == "verified"
        assert record["isBlocked"] is False
        assert record["effectiveCalibrationStatus"] == "verified"

    by_ft = _compare_simio(client, parent, {"flowScope": "ft_only"})
    assert by_ft["isBlocked"] is True
    assert by_ft["calibrationStatus"] != "verified"

    # 有效回传 A 之后收到未核验 B：必须能分别识别
    incomplete = {
        key: value
        for key, value in pr_hashes.items()
        if key not in ("effectiveConfigSha256", "demandOverrideSha256")
    }
    blocked = _upload(client, parent, incomplete, peak_factor=6, keep_meta=False)
    assert blocked["calibrationStatus"] == "unverified"

    record = _compare_simio(client, parent, {"flowScope": "pr_only"})
    assert record["effectiveRunId"] == verified["runId"]
    assert record["effectiveCalibrationStatus"] == "verified"
    assert record["effectiveIsBlocked"] is False
    assert record["latestRunId"] == blocked["runId"]
    assert record["latestIsBlocked"] is True
    # 拥堵继续使用生效校准 A 的 9
    assert _congestion(client, parent, "pr_only")["assumptions"]["peakFactor"] == pytest.approx(9.0)


# ---------------------------------------------------------------------------
# 规格 7：不同回传不得共用编号互相覆盖
# ---------------------------------------------------------------------------


def test_rework3_distinct_returns_get_distinct_run_ids(tmp_path: Path) -> None:
    """同一天、相同依赖下三次不同回传：数据库 3 条记录、磁盘归档分别可读、原有效 9 未被替换。"""
    src = _copy_case(tmp_path)
    case = load_case(src)
    scenario = case.scenario(S02)
    full_hashes = ev.evaluate_scenario(case, scenario, flow_scope="pr_only").receipt["inputHashes"]
    incomplete = {
        key: value
        for key, value in full_hashes.items()
        if key not in ("effectiveConfigSha256", "demandOverrideSha256")
    }

    with LayoutStore(tmp_path / "runs.db") as store:
        first = br.import_simio_results(
            case,
            scenario,
            _simio_bytes(full_hashes, peak_factor=9),
            dry_run=False,
            store=store,
            flow_scope="pr_only",
        )
        second = br.import_simio_results(
            case,
            scenario,
            _simio_bytes(incomplete, peak_factor=6),
            dry_run=False,
            store=store,
            flow_scope="pr_only",
        )
        third = br.import_simio_results(
            case,
            scenario,
            _simio_bytes(incomplete, peak_factor=7),
            dry_run=False,
            store=store,
            flow_scope="pr_only",
        )

        assert first["calibrationStatus"] == "verified"
        assert second["calibrationStatus"] == "unverified"
        assert third["calibrationStatus"] == "unverified"
        assert len({first["runId"], second["runId"], third["runId"]}) == 3
        assert second["archivedReturnPath"] != third["archivedReturnPath"]

        rows = store.list_simio_runs(CASE_ID, S02)
        assert len(rows) == 3
        peaks = {row["runId"]: row["payload"]["desSim"]["peakFactor"] for row in rows}
        assert peaks[first["runId"]] == pytest.approx(9.0)
        assert peaks[second["runId"]] == pytest.approx(6.0)
        assert peaks[third["runId"]] == pytest.approx(7.0)

        # 磁盘留档分别回读：第一次被阻断的载荷（6）不得被 7 覆盖
        for result, expected_peak in ((second, 6.0), (third, 7.0)):
            archived = json.loads(Path(result["archivedReturnPath"]).read_text(encoding="utf-8"))
            assert archived["rawPayload"]["desSim"]["peakFactor"] == pytest.approx(expected_peak)

        # 完全相同的原始字节重复上传：幂等落到同一编号（处理约定）
        repeat = br.import_simio_results(
            case,
            scenario,
            _simio_bytes(incomplete, peak_factor=7),
            dry_run=False,
            store=store,
            flow_scope="pr_only",
        )
        assert repeat["runId"] == third["runId"]
        assert len(store.list_simio_runs(CASE_ID, S02)) == 3


# ---------------------------------------------------------------------------
# 规格 8：视图 + 侧车 + 留档 + 数据库为一次逻辑更新
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("fail_at", ["view", "sidecar", "store"])
def test_rework3_failed_write_restores_previous_state(tmp_path: Path, fail_at: str) -> None:
    """首个文件 / 第二个文件 / 数据库落库失败：整体回滚，原 PR 仍为 9，数据库仅原记录。"""
    src = _copy_case(tmp_path)
    case = load_case(src)
    scenario = case.scenario(S02)
    des_sim_path = Path(scenario.scenario_dir) / "views" / "des_sim.json"
    sidecar_path = br.calibration_sidecar_path(scenario)

    pr_hashes = ev.evaluate_scenario(case, scenario, flow_scope="pr_only").receipt["inputHashes"]
    ft_hashes = ev.evaluate_scenario(case, scenario, flow_scope="ft_only").receipt["inputHashes"]

    store = LayoutStore(tmp_path / "atomic.db")
    try:
        first = br.import_simio_results(
            case,
            scenario,
            _simio_bytes(pr_hashes, peak_factor=9),
            dry_run=False,
            store=store,
            flow_scope="pr_only",
        )
        assert first["calibrationStatus"] == "verified"
        previous_view = des_sim_path.read_bytes()
        previous_sidecar = sidecar_path.read_bytes()

        original_write = br._write_json_atomic

        def _failing_write(path: Path, payload: Any) -> None:
            target = Path(path)
            if fail_at == "view" and target == des_sim_path:
                raise OSError("synthetic view write failure")
            if fail_at == "sidecar" and target == sidecar_path:
                raise OSError("synthetic sidecar write failure")
            return original_write(path, payload)

        class _FailingStore:
            def save_simio_run(self, payload: dict[str, Any]) -> str:  # noqa: D102 - 故障注入桩
                raise sqlite3.OperationalError("injected failure")

        target_store: Any = _FailingStore() if fail_at == "store" else store
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(br, "_write_json_atomic", _failing_write)
            with pytest.raises((OSError, sqlite3.OperationalError)):
                br.import_simio_results(
                    case,
                    scenario,
                    _simio_bytes(ft_hashes, peak_factor=6),
                    dry_run=False,
                    store=target_store,
                    flow_scope="ft_only",
                )

        assert des_sim_path.read_bytes() == previous_view
        assert sidecar_path.read_bytes() == previous_sidecar

        reloaded = load_case(src)
        reloaded_scenario = reloaded.scenario(S02)
        assert (
            br.des_sim_calibration_state(reloaded, reloaded_scenario, flow_scope="pr_only")[
                "verificationStatus"
            ]
            == "verified"
        )
        assert congestion(reloaded, reloaded_scenario, flow_scope="pr_only")["assumptions"][
            "peakFactor"
        ] == pytest.approx(9.0)
        assert len(store.list_simio_runs(CASE_ID, S02)) == 1
    finally:
        store.close()


def test_rework3_unrestorable_failure_blocks_calibration(tmp_path: Path) -> None:
    """恢复不了时必须阻断使用：新数值绝不能借旧核验记录生效。"""
    src = _copy_case(tmp_path)
    case = load_case(src)
    scenario = case.scenario(S02)
    des_sim_path = Path(scenario.scenario_dir) / "views" / "des_sim.json"

    pr_hashes = ev.evaluate_scenario(case, scenario, flow_scope="pr_only").receipt["inputHashes"]
    ft_hashes = ev.evaluate_scenario(case, scenario, flow_scope="ft_only").receipt["inputHashes"]

    with LayoutStore(tmp_path / "unrestorable.db") as store:
        br.import_simio_results(
            case,
            scenario,
            _simio_bytes(pr_hashes, peak_factor=9),
            dry_run=False,
            store=store,
            flow_scope="pr_only",
        )

        original_write = br._write_json_atomic

        def _failing_write(path: Path, payload: Any) -> None:
            if Path(path) == br.calibration_sidecar_path(scenario):
                raise OSError("synthetic sidecar write failure")
            return original_write(path, payload)

        def _failing_bytes_write(path: Path, data: bytes) -> None:
            raise OSError("synthetic restore failure")

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(br, "_write_json_atomic", _failing_write)
            patch.setattr(br, "_write_bytes_atomic", _failing_bytes_write)
            with pytest.raises(br.SimioBridgeError) as excinfo:
                br.import_simio_results(
                    case,
                    scenario,
                    _simio_bytes(ft_hashes, peak_factor=6),
                    dry_run=False,
                    store=store,
                    flow_scope="ft_only",
                )
        assert excinfo.value.error_code == "SIMIO_STATE_RESTORE_FAILED"

    assert not des_sim_path.exists()
    reloaded = load_case(src)
    reloaded_scenario = reloaded.scenario(S02)
    state = br.des_sim_calibration_state(reloaded, reloaded_scenario, flow_scope="pr_only")
    assert state["isBlocked"] is True or state["verificationStatus"] == "unrecorded"
    assert congestion(reloaded, reloaded_scenario, flow_scope="pr_only")["assumptions"][
        "peakFactor"
    ] != pytest.approx(6.0)


# ---------------------------------------------------------------------------
# 规格 9：Pareto 顶层与子任务区分声明与生效值；同档两个走廊组合可追溯
# ---------------------------------------------------------------------------


def _corridor(corridor_id: str, start: str, end: str, *, cost: float = 10000.0) -> dict[str, Any]:
    return {
        "corridorId": corridor_id,
        "label": f"复审走廊 {corridor_id}",
        "fromNode": {"nodeId": start},
        "toNode": {"nodeId": end},
        "widthM": 3.0,
        "costMultiplier": 1.0,
        "allowedModes": ["forklift", "agv", "manual_cart", "pedestrian"],
        "constructionCost": cost,
    }


def test_rework3_same_budget_two_corridor_combos_are_traceable(
    raw_case: CasePackage, s02: ScenarioPackage, solver_opt: dict[str, Any]
) -> None:
    """同档两个走廊组合：各自可追溯最终复核分 / 回执 / 生效配置；顶层区分声明与生效范围。"""
    corridors = [
        _corridor("corr-r3-a", "n-w-s", "n-w-m"),
        _corridor("corr-r3-b", "n-door-r", "n-e-m"),
    ]
    nested = {**solver_opt, "physicalDistanceScope": "pr_only"}
    payload = optimize_pareto(
        raw_case,
        s02,
        nested,
        budget_levels=[0, 100000],
        max_open_corridors=1,
        candidate_corridors=corridors,
        pareto_metric="objectiveScore",
        flow_scope="ft_only",
        computed_at=FIXED,
    ).to_dict()

    stats = payload["solverStats"]
    assert stats["innerPhysicalDistanceScope"] == "ft_only"
    assert stats["declaredPhysicalDistanceScope"] == "pr_only"

    same_level = [item for item in stats["subSolves"] if item["budgetLevel"] == 100000]
    combos = {tuple(item["corridorIds"]) for item in same_level}
    assert {("corr-r3-a",), ("corr-r3-b",)} <= combos
    for item in same_level:
        assert item["innerPhysicalDistanceScope"] == "ft_only"
        if item.get("finalReviewScore") is None:
            assert item["failureReason"], "失败或无候选的子任务必须记录原因"
        else:
            assert item["receiptId"]
            assert item["effectiveConfigSha256"]
            assert item["finalReviewMetricValue"] is not None


# ---------------------------------------------------------------------------
# 规范建议 2：生效目标及其依赖只解析一次
# ---------------------------------------------------------------------------


def test_rework3_effective_objective_is_resolved_once() -> None:
    """预检 / 执行 / 资格判断共用同一份生效目标解析结果。"""
    pure = mp.resolve_effective_objective(PURE_SU_WEIGHTS)
    assert pure.is_pure_subjective is True
    assert pure.needs_physical_source is False
    assert mp.objective_needs_physical_source(PURE_SU_WEIGHTS) is False
    assert mp.objective_requests_subjective(PURE_SU_WEIGHTS) is True

    mixed = mp.resolve_effective_objective(MIXED_WEIGHTS)
    assert mixed.needs_physical_source is True
    assert mixed.requests_subjective is True
    assert mixed.is_pure_subjective is False
    assert mp.objective_needs_physical_source(MIXED_WEIGHTS) is True


# ---------------------------------------------------------------------------
# 规范建议 3：默认报告与 DXF 图签用中文业务说明
# ---------------------------------------------------------------------------


def test_rework3_html_report_body_uses_chinese_labels(
    merged_case: CasePackage, solver_opt: dict[str, Any]
) -> None:
    """正文不出现周期 / 来源 / 可比状态的技术枚举；机器值保留在审计明细折叠块。"""
    results = [
        ev.evaluate_scenario(merged_case, merged_case.scenario(sid), flow_scope="ft_only", computed_at=FIXED)
        for sid in (S01, S02)
    ]
    comparison = ev.compare(
        results,
        merged_case,
        requested_metric="tvdActualFt",
        requested_scope="ft_only",
        case_metas=[merged_case.case_meta for _ in results],
    )
    html = render_html(merged_case, results, comparison, FIXED)
    body = re.sub(r"<details>.*?</details>", "", html, flags=re.S)

    assert "仅起止趟次（FT）" in body
    assert "可比（可给出排名与经济结论）" in body
    for technical in ("ft_only", "comparable", str(merged_case.case_meta.get("evaluationPeriod"))):
        assert technical not in body, f"正文不得出现技术枚举：{technical}"

    assert "审计明细：口径机器值" in html
    assert "resolvedScope:" in html
    assert "comparabilityStatus" in html


def test_rework3_dxf_titleblock_uses_chinese_labels(merged_case: CasePackage) -> None:
    """DXF 图签的来源 / 周期 / 聚合状态用中文业务说明；机器值只保留在「审计明细」行。"""
    from engine.exporters import dxf_exporter

    assert dxf_exporter.DXF_SCOPE_LABELS["ft_only"] == "仅起止趟次（FT）"
    assert dxf_exporter.DXF_AGGREGATE_LABELS["no_valid_data"] == "无有效物理数据"

    ft_case = replace(
        merged_case, case_meta={**merged_case.case_meta, "defaultPhysicalFlowScope": "ft_only"}
    )
    scenario = ft_case.scenario(S02)
    result = ev.evaluate_scenario(ft_case, scenario, computed_at=FIXED)
    dxf = dxf_exporter.export_dxf(ft_case, scenario, result, exported_at=FIXED).decode("utf-8", "ignore")

    assert "物流统计口径：仅起止趟次（FT）" in dxf
    assert "物流统计口径：ft_only" not in dxf
    assert "审计明细（机器值）" in dxf
    assert "resolvedScope=ft_only" in dxf
    assert "pr_only" not in dxf


# ---------------------------------------------------------------------------
# 规范建议 4：签认「最新一条」排序条件只维护一份
# ---------------------------------------------------------------------------


def test_rework3_governance_latest_order_is_shared(tmp_path: Path) -> None:
    """只读导出与存储层共用同一排序定义；同秒多次签认仍取最后写入的那条。"""
    assert "created_at DESC" in GOVERNANCE_LATEST_ORDER_BY
    assert "rowid DESC" in GOVERNANCE_LATEST_ORDER_BY

    db_path = tmp_path / "governance.db"
    created_at = "2026-12-25T06:30:00+08:00"
    with LayoutStore(db_path) as store:
        for index in (1, 2, 3):
            review_id = f"review-{index}"
            store.save_governance_review(
                {
                    "reviewId": review_id,
                    "caseId": CASE_ID,
                    "scenarioId": S02,
                    "receiptId": f"receipt-{index}",
                    "gateStatus": "pending",
                    "reviewMode": "manual",
                    "createdAt": created_at,
                    "updatedAt": created_at,
                    "boundHashes": {},
                    "marker": index,
                }
            )
        latest = store.latest_governance_review(CASE_ID, S02)

    readonly = latest_governance_review_readonly(db_path, CASE_ID, S02)
    assert latest is not None and readonly is not None
    assert latest["reviewId"] == "review-3"
    assert readonly["reviewId"] == latest["reviewId"]
