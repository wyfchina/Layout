"""阶段 7A-1 **第六次**独立复审的永久回归测试（收敛块 A / B / C / D）。

每项反例均按《阶段 7A-1 第六次独立复审与返修指令》构造；只使用内存对象、基准案例的
临时副本与临时 SQLite，绝不触碰真实 ``output/layout.db`` 或冻结资产。

分组：
- 收敛块 A：基线复用唯一校验门禁（规格 1 · 高优先级）；
- 收敛块 B：Simio 写前严格快照守卫 / 侧车登记视图缺失即阻断 / 重试响应以实时状态为唯一
  活跃态真相源（补验 2、3、4 · 高优先级），以及维护建议 5、6；
- 收敛块 C：换算冲突候选路径、不可比热力差值门控与排名资格说明（规范 1、4 + 规格 2、3）；
- 收敛块 D：报告主表按可用性渲染 / 四态口径标题 / 热力脚注，以及 DXF 冲突与缺参分组渲染
  （补验 1 + 规范 1、2、3、4 + 规格 2、3、4）。
"""

from __future__ import annotations

import copy
import io
import json
import re
import shutil
import sys
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import ezdxf
import pytest

from engine.adapters import simio_bridge as br
from engine.exporters.dxf_exporter import export_dxf
from engine.exporters.report_exporter import render_html
from engine.parsers.case_loader import CasePackage, ScenarioPackage, load_case
from engine.solvers import evaluator as ev
from engine.solvers import metric_policy as mp
from engine.solvers.optimizer import _validate_baseline_result, optimize
from engine.solvers.sensitivity import congestion
from engine.storage.sqlite_store import LayoutStore

ROOT = Path(__file__).resolve().parents[1]
CASE_ID = "bm_mfg_wh_01"
CASE_DIR = ROOT / "cases" / "benchmarks" / CASE_ID
S01 = "s01_baseline"
S02 = "s02_improved"
FIXED = "2026-12-25T06:30:00+08:00"
PHYSICAL_WEIGHTS = {
    "tvdActual": 1.0,
    "subjectivePreference": 0.0,
    "handlingHours": 0.0,
    "crossings": 0.0,
    "relocationPenalty": 0.0,
}


# ---------------------------------------------------------------------------
# 夹具与工具
# ---------------------------------------------------------------------------


def _copy_case(tmp_path: Path, name: str = "case") -> Path:
    dst = tmp_path / name
    shutil.copytree(CASE_DIR, dst)
    return dst


def _get(target: Path) -> tuple[CasePackage, ScenarioPackage]:
    case = load_case(target)
    return case, case.scenario(S02)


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


def _broken_scenario(scenario: ScenarioPackage) -> ScenarioPackage:
    """去掉一条通道边，使依赖它的工艺路线流线断路（其余来源仍可达）。"""
    layout = copy.deepcopy(scenario.layout)
    layout["aisleGraph"]["edges"] = [
        edge for edge in layout["aisleGraph"]["edges"] if edge["edgeId"] != "e-wash-em"
    ]
    return replace(scenario, views={**scenario.views, "layout_2d": layout})


def _strip_details(html_text: str) -> str:
    return re.sub(r"<details\b[^>]*>.*?</details>", "", html_text, flags=re.S | re.I)


def _visible_text(html_text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", _strip_details(html_text)))


def _render(case: CasePackage, result: Any, scope: str | None) -> str:
    comparison = ev.compare([result], case, requested_scope=scope)
    return render_html(case, [result], comparison, FIXED)


def _dxf_texts(case: CasePackage, scenario: ScenarioPackage, result: Any) -> dict[str, list[str]]:
    data = export_dxf(case, scenario, result, exported_at=FIXED)
    doc = ezdxf.read(io.StringIO(data.decode("utf-8")))
    texts: dict[str, list[str]] = {}
    for entity in doc.modelspace().query("TEXT"):
        texts.setdefault(str(entity.dxf.layer), []).append(str(entity.dxf.text))
    return texts


def _view_path(scenario: ScenarioPackage) -> Path:
    return Path(scenario.scenario_dir) / "views" / "des_sim.json"


def _simio_payload(input_hashes: dict[str, Any]) -> dict[str, Any]:
    """构造一份合法的 Simio 回传负载（指纹取自导出包）。"""
    return {
        "meta": {
            "sourceRunId": "simio-run-7a1-rework6",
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


def _make_simio_bytes(target: Path, scope: str, peak: float) -> bytes:
    case, scenario = _get(target)
    hashes = ev.evaluate_scenario(case, scenario, flow_scope=scope).receipt["inputHashes"]
    payload = _simio_payload(hashes)
    payload["desSim"]["peakFactor"] = peak
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def _peak(target: Path, scope: str = "pr_only") -> float:
    return congestion(*_get(target), flow_scope=scope)["assumptions"]["peakFactor"]


class _Clock(datetime):
    """可控时钟：用于复现「同一秒内多次写入 / 重试」。"""

    instant = "2027-01-01T23:58:00+00:00"

    @classmethod
    def now(cls, tz: Any = None) -> datetime:  # type: ignore[override]
        return datetime.fromisoformat(cls.instant).astimezone(tz)


# ---------------------------------------------------------------------------
# 收敛块 A：基线复用唯一校验门禁（规格 1 · 高优先级）
# ---------------------------------------------------------------------------


def test_block_a_baseline_cache_gate_rejects_foreign_or_stale_baseline(tmp_path: Path) -> None:
    """规格 1：任何案例 / 情景 / 布局 / 需求 / 年度日历对不上的旧缓存一律拒绝复用并重算。

    零搬迁下年节约必须恒为 0——返修前「零搬迁却算出 +17,095.83 元虚假年节约」即源于此。
    """
    base = load_case(CASE_DIR)
    scenario = base.scenario(S02)

    variant_dir = tmp_path / "variant"
    shutil.copytree(CASE_DIR, variant_dir)
    case_yaml = variant_dir / "case.yaml"
    raw_yaml = case_yaml.read_text(encoding="utf-8")
    assert "periodsPerYear: 250" in raw_yaml
    case_yaml.write_text(
        raw_yaml.replace("periodsPerYear: 250", "periodsPerYear: 300"), encoding="utf-8"
    )
    variant = load_case(variant_dir)

    reasons_by_case: dict[tuple[str, str], list[str]] = {}
    for scope in ("pr_only", "ft_only"):
        opt = _base_solver_opt(scenario, weights=PHYSICAL_WEIGHTS, scope=scope)
        for label, cached_case, cached_scenario, expected in (
            ("none", None, None, "computed"),
            ("correct", base, scenario, "cached"),
            ("foreign_scenario", base, base.scenario(S01), "recomputed"),
            ("stale_inputs", variant, variant.scenario(S02), "recomputed"),
        ):
            baseline = (
                ev.evaluate_scenario(cached_case, cached_scenario, flow_scope=scope)
                if cached_case is not None and cached_scenario is not None
                else None
            )
            result = optimize(
                base,
                scenario,
                opt,
                baseline_result=baseline,
                flow_scope=scope,
                max_relocation_budget=0,
                max_relocated_count=0,
                computed_at=FIXED,
            )
            stats = result.solver_stats
            assert stats["baselineSource"] == expected, (scope, label, stats)
            # 第五轮既有字段保持兼容
            assert stats["baselineResultSource"] == expected, (scope, label, stats)
            assert stats["baselineReferenceMode"] == "cache"
            delta = result.candidates[0].delta_vs_baseline
            assert delta is not None, (scope, label)
            assert delta["annualOpexSaving"] == pytest.approx(0.0, abs=1e-7), (scope, label, delta)
            reasons = list(stats["baselineMismatchReasons"])
            if expected == "recomputed":
                assert reasons, (scope, label)
            else:
                assert reasons == [], (scope, label)
            reasons_by_case[(scope, label)] = reasons

    # 不匹配原因必须点名具体项，供审计查账
    for scope in ("pr_only", "ft_only"):
        assert any("情景不一致" in item for item in reasons_by_case[(scope, "foreign_scenario")])
        assert any("periodsPerYear" in item for item in reasons_by_case[(scope, "stale_inputs")])


def test_block_a_corridor_reference_mode_skips_layout_hash_only() -> None:
    """规格 1：走廊参照模式只跳过布局摘要，其余身份 / 来源 / 快照同样严格。"""
    base = load_case(CASE_DIR)
    scenario = base.scenario(S02)
    baseline = ev.evaluate_scenario(base, scenario, flow_scope="pr_only")
    sources = ev.resolve_effective_config(base, scenario, flow_scope="pr_only")["sources"]
    model = SimpleNamespace(sources=sources)  # 门禁只读 model.sources

    ok, reasons = _validate_baseline_result(
        baseline, case=base, scenario=scenario, model=model, subjective_mode=None, mode="cache"
    )
    assert ok is True and reasons == []

    # 人为改写布局摘要：模拟「带新走廊的子布局」对照原始未改建基线
    baseline.receipt["inputHashes"]["layout2dViewSha256"] = "0" * 64
    ok_cache, reasons_cache = _validate_baseline_result(
        baseline, case=base, scenario=scenario, model=model, subjective_mode=None, mode="cache"
    )
    assert ok_cache is False
    assert any("layout2dViewSha256" in item for item in reasons_cache)

    ok_ref, reasons_ref = _validate_baseline_result(
        baseline,
        case=base,
        scenario=scenario,
        model=model,
        subjective_mode=None,
        mode="corridor_reference",
    )
    assert ok_ref is True and reasons_ref == []

    # 身份不匹配在走廊参照模式下同样拒绝
    ok_foreign, reasons_foreign = _validate_baseline_result(
        baseline,
        case=base,
        scenario=base.scenario(S01),
        model=model,
        subjective_mode=None,
        mode="corridor_reference",
    )
    assert ok_foreign is False
    assert any("情景不一致" in item for item in reasons_foreign)

    with pytest.raises(ValueError):
        _validate_baseline_result(
            baseline,
            case=base,
            scenario=scenario,
            model=model,
            subjective_mode=None,
            mode="unknown_mode",
        )


# ---------------------------------------------------------------------------
# 收敛块 B：Simio 写前严格快照守卫 / 侧车登记视图缺失即阻断 / 重试以实时状态为真相源
# ---------------------------------------------------------------------------


def test_block_b_snapshot_read_failure_aborts_before_any_write(tmp_path: Path) -> None:
    """补验 2：快照读失败即原地中止——零写盘、零删文件，原状态 100% 保留。

    返修前连续故障回滚会删除有效阻断标记，使被拒绝的峰值 9 重新进入计算。
    """
    target = _copy_case(tmp_path, "snapshot")
    with LayoutStore(tmp_path / "snapshot.db") as store:
        raw_a = _make_simio_bytes(target, "pr_only", 9.0)
        raw_b = _make_simio_bytes(target, "pr_only", 4.0)
        with patch.object(br, "datetime", _Clock):
            first = br.import_simio_results(
                *_get(target), raw_a, dry_run=False, store=store, flow_scope="pr_only"
            )
        assert first["isCurrentlyActive"] is True
        assert _peak(target) == 9.0

        _Clock.instant = "2027-01-01T23:59:00+00:00"
        case, scenario = _get(target)
        view = _view_path(scenario)
        sidecar = br.calibration_sidecar_path(scenario)
        lock = br.calibration_pending_path(scenario)
        before_view = view.read_bytes()
        before_sidecar = sidecar.read_bytes()
        rows_before = store.list_simio_runs(CASE_ID, S02)

        real_read = Path.read_bytes

        def fail_snapshot(path: Any) -> bytes:
            # 仅在提交函数的快照采集阶段注入「非 FileNotFoundError 的 OSError」
            if path == lock and sys._getframe(1).f_code.co_name == "_commit_calibration_write":
                raise OSError("snapshot read error")
            return real_read(path)

        with patch.object(br, "datetime", _Clock), patch.object(
            Path, "read_bytes", fail_snapshot
        ), patch.object(store, "save_simio_run", side_effect=OSError("DB failure")):
            with pytest.raises(br.SimioBridgeError) as excinfo:
                br.import_simio_results(
                    *_get(target), raw_b, dry_run=False, store=store, flow_scope="pr_only"
                )
        assert excinfo.value.error_code == "SIMIO_SNAPSHOT_READ_FAILED"

        # 零写盘、零删文件：视图 / 侧车 / 锁 / 数据库全部保持原状，峰值仍为 9
        assert view.read_bytes() == before_view
        assert sidecar.read_bytes() == before_sidecar
        assert lock.exists() is False
        assert store.list_simio_runs(CASE_ID, S02) == rows_before
        assert _peak(target) == 9.0


def test_block_b_retry_reports_live_state_not_history(tmp_path: Path) -> None:
    """补验 3：普通重试的历史核验结果与当前实际生效状态必须分别返回。"""
    target = _copy_case(tmp_path, "retry")
    with LayoutStore(tmp_path / "retry.db") as store:
        raw_a = _make_simio_bytes(target, "pr_only", 9.0)
        with patch.object(br, "datetime", _Clock):
            first = br.import_simio_results(
                *_get(target), raw_a, dry_run=False, store=store, flow_scope="pr_only"
            )
        assert first["isCurrentlyActive"] is True

        _Clock.instant = "2027-01-02T00:01:00+00:00"
        view = _view_path(_get(target)[1])
        original = view.read_bytes()
        view.write_bytes(original + b" ")  # 语义不变但摘要改变（疑似被篡改）

        for dry in (True, False):
            retried = br.import_simio_results(
                *_get(target), raw_a, dry_run=dry, store=store, flow_scope="pr_only"
            )
            # 历史字段保持不变
            assert retried["isDuplicateRetry"] is True
            assert retried["runId"] == first["runId"]
            assert retried["storedAt"] == first["storedAt"]
            assert retried["originalCalibrationStatus"] == "verified"
            assert retried["activeViewWritten"] is False
            # 当前实时生效字段一律取自 des_sim_calibration_state()
            assert retried["isCurrentlyActive"] is False, dry
            assert retried["calibrationIsBlocked"] is True, dry
            assert retried["activeRunId"] is None, dry
            assert retried["currentCalibrationStatus"] == "unverified", dry
            assert retried["currentCalibrationReasons"], dry
            # 预览必须与实际拥堵一致：不会生效 → after == before
            assert retried["congestionPreview"]["after"] == retried["congestionPreview"]["before"]
            assert _peak(target) != 9.0

        # 补回原文件后重试：如实恢复为「正在生效」，且不新增历史记录
        view.write_bytes(original)
        restored = br.import_simio_results(
            *_get(target), raw_a, dry_run=False, store=store, flow_scope="pr_only"
        )
        assert restored["isCurrentlyActive"] is True
        assert restored["calibrationIsBlocked"] is False
        assert restored["activeRunId"] == first["runId"]
        assert _peak(target) == 9.0
        assert len(store.list_simio_runs(CASE_ID, S02)) == 1


def test_block_b_missing_registered_view_blocks_and_manual_view_unaffected(
    tmp_path: Path,
) -> None:
    """补验 4：侧车已登记生效视图摘要而视图缺失 → 立即标为无法核验并阻断。"""
    target = _copy_case(tmp_path, "missing")
    with LayoutStore(tmp_path / "missing.db") as store:
        raw_a = _make_simio_bytes(target, "pr_only", 9.0)
        case, scenario = _get(target)
        view = _view_path(scenario)
        sidecar = br.calibration_sidecar_path(scenario)

        # 对照 1：正常已核验
        with patch.object(br, "datetime", _Clock):
            br.import_simio_results(
                case, scenario, raw_a, dry_run=False, store=store, flow_scope="pr_only"
            )
        state = br.des_sim_calibration_state(case, scenario, flow_scope="pr_only")
        assert state["verificationStatus"] == "verified"
        assert state["isBlocked"] is False
        original = view.read_bytes()

        # 对照 2：侧车登记但视图缺失 → 立即阻断
        view.unlink()
        state = br.des_sim_calibration_state(case, scenario, flow_scope="pr_only")
        assert state["verificationStatus"] == "unverified"
        assert state["isBlocked"] is True
        assert state["hasUnverifiedConfig"] is True
        assert any("views/des_sim.json 缺失" in item for item in state["reasons"])
        assert _peak(target) != 9.0

        # 对照 3：摘要不符 → 阻断
        view.write_bytes(original + b" ")
        state = br.des_sim_calibration_state(case, scenario, flow_scope="pr_only")
        assert state["isBlocked"] is True

        # 对照 4：补回原文件 → 恢复已核验
        view.write_bytes(original)
        state = br.des_sim_calibration_state(case, scenario, flow_scope="pr_only")
        assert state["verificationStatus"] == "verified"
        assert state["isBlocked"] is False

        # 对照 5：无侧车且无 pending 锁的合法手工视图 → 仍为「无校准记录」、不阻断
        sidecar.unlink()
        state = br.des_sim_calibration_state(case, scenario, flow_scope="pr_only")
        assert state["verificationStatus"] == "unrecorded"
        assert state["isBlocked"] is False


def test_block_b_shared_copy_helper_and_unified_json_bytes(tmp_path: Path) -> None:
    """维护建议 5 / 6：克隆与采纳共用复制辅助函数；JSON 序列化字节生成单一实现。"""
    src_dir = tmp_path / "src"
    dst_dir = tmp_path / "dst"
    src_dir.mkdir()
    (src_dir / br.CALIBRATION_SIDECAR_FILENAME).write_text("{}", encoding="utf-8")
    (src_dir / br.CALIBRATION_PENDING_FILENAME).write_text("{}", encoding="utf-8")

    copied = br.copy_scenario_calibration_artifacts(src_dir, dst_dir)
    assert copied == [br.CALIBRATION_SIDECAR_FILENAME, br.CALIBRATION_PENDING_FILENAME]
    assert (dst_dir / br.CALIBRATION_SIDECAR_FILENAME).exists()
    assert (dst_dir / br.CALIBRATION_PENDING_FILENAME).exists()

    # 源目录缺失对应文件时静默跳过
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    assert br.copy_scenario_calibration_artifacts(empty_dir, tmp_path / "out") == []

    # 统一序列化：磁盘字节与 _json_bytes 逐位一致
    payload = {"a": 1, "中文": [1, 2], "nested": {"b": None}}
    target = tmp_path / "x.json"
    br._write_json_atomic(target, payload)
    assert target.read_bytes() == br._json_bytes(payload)


# ---------------------------------------------------------------------------
# 收敛块 C：换算冲突候选路径 / 不可比热力差值门控 / 排名资格说明
# ---------------------------------------------------------------------------


def test_block_c_heatmap_delta_gated_by_comparability() -> None:
    """规格 2：不可比时相对基线变化一律置空，同源可比时真实 0.0 完整保留。"""
    base = load_case(CASE_DIR)
    s01, s02 = base.scenario(S01), base.scenario(S02)

    pr_only = ev.evaluate_scenario(base, s01, flow_scope="pr_only")
    ft_only = ev.evaluate_scenario(base, s02, flow_scope="ft_only")
    incomparable = ev.compare([pr_only, ft_only], base)
    assert incomparable["comparabilityStatus"] != "comparable"
    deltas = [
        item["deltaTotalIntensity"] for item in incomparable["scenarios"][1]["heatmapSummary"]
    ]
    assert deltas
    assert all(value is None for value in deltas)

    a = ev.evaluate_scenario(base, s01, flow_scope="pr_only")
    b = ev.evaluate_scenario(base, s02, flow_scope="pr_only")
    comparable = ev.compare([a, b], base)
    assert comparable["comparabilityStatus"] == "comparable"
    same_source = [
        item["deltaTotalIntensity"] for item in comparable["scenarios"][1]["heatmapSummary"]
    ]
    assert same_source
    assert all(value == pytest.approx(0.0) for value in same_source)


def test_block_c_ranking_rule_matches_actual_results() -> None:
    """规范 1 + 规格 3：排名资格说明必须与实际结果一致（无关来源断路不连坐有效单源排名）。"""
    rule = ev.RANKING_RULE
    assert "当前生效排名指标所依赖的流线" in rule
    assert "无关来源的断路不影响有效单源排名" in rule
    assert "不可达流线为 0" not in rule

    base = load_case(CASE_DIR)
    broken = _broken_scenario(base.scenario(S02))
    r1 = ev.evaluate_scenario(base, base.scenario(S01), flow_scope="ft_only")
    r2 = ev.evaluate_scenario(base, broken, flow_scope="ft_only")
    comparison = ev.compare([r1, r2], base, requested_scope="ft_only")
    assert comparison["rankingRule"] == rule

    row = comparison["scenarios"][1]
    # 工艺路线断路不连坐起止趟次的单源排名
    assert row["isEligibleForRanking"] is True
    assert row["ineligibleReasons"] == []
    # 但依赖断路来源的指标必须如实不可用
    assert row["metricSummary"]["metricAvailability"]["tvdActualPr"]["available"] is False


def test_block_c_conversion_conflict_candidates_preserved() -> None:
    """规范 4：换算冲突保留具体冲突路径、参数与倍率供审计查账。"""
    base = load_case(CASE_DIR)
    conflict_case = _with_case_meta(
        _with_first_material_period(base, "per_year"), periodConversion={"daysPerYear": 300}
    )
    result = ev.evaluate_scenario(conflict_case, conflict_case.scenario(S01), flow_scope="pr_only")
    errors = result.receipt["metricSummary"]["periodConversionErrors"]
    conflicts = [
        item for item in errors if item["errorCode"] == mp.CODE_PERIOD_CONVERSION_CONFLICT
    ]
    assert conflicts
    for item in conflicts:
        assert item["candidates"], item
        for candidate in item["candidates"]:
            assert {"path", "params", "paramValues", "factor", "source"} <= set(candidate)
        # 参数值必须来自 case.yaml 实际设置
        assert any(
            candidate["paramValues"].get("daysPerYear") == 300 for candidate in item["candidates"]
        )

    # 仅缺参时 candidates 为空列表（字段恒定存在，向后兼容）
    missing_case = _with_first_material_period(base, "per_week")
    missing_result = ev.evaluate_scenario(
        missing_case, missing_case.scenario(S01), flow_scope="pr_only"
    )
    missing_errors = missing_result.receipt["metricSummary"]["periodConversionErrors"]
    assert missing_errors
    assert all(item["candidates"] == [] for item in missing_errors)


# ---------------------------------------------------------------------------
# 收敛块 D：报告与 DXF 统一展示消费层
# ---------------------------------------------------------------------------


def test_block_d_main_table_hides_partial_and_empty_values() -> None:
    """补验 1：主表「可用才出数、不可用标原因」，绝不把局部总距伪装成完整总距。"""
    base = load_case(CASE_DIR)
    scenario = base.scenario(S02)
    broken = _broken_scenario(scenario)
    conflict_case = _with_case_meta(
        _with_first_material_period(base, "per_year"), periodConversion={"daysPerYear": 300}
    )
    anchors = copy.deepcopy(conflict_case.anchors)
    anchors["materialDefinitions"][1]["periodUnit"] = "per_week"
    both_case = replace(conflict_case, anchors=anchors)
    empty_case = _with_flows(base, lambda flow: False)

    for name, case, sc, scope in (
        ("broken", base, broken, "pr_only"),
        ("conflict", conflict_case, conflict_case.scenario(S01), "pr_only"),
        ("both", both_case, both_case.scenario(S01), "pr_only"),
        ("empty", empty_case, empty_case.scenario(S02), None),
    ):
        result = ev.evaluate_scenario(case, sc, flow_scope=scope)
        row = ev.compare([result], case, requested_scope=scope)["scenarios"][0]
        assert row["businessMetrics"]["tvdActualPr"] is None, name
        text = _visible_text(_render(case, result, scope))
        match = re.search(r"工艺路线实际总距 m/日 ([0-9,.]+)", text)
        assert match is None, (name, match.group(1) if match else None)
        assert "不可用（" in text, name

    # 部分结果（来源存在但数据不完整）必须进入带警示标签的诊断区
    result = ev.evaluate_scenario(base, broken, flow_scope="pr_only")
    html = _render(base, result, "pr_only")
    text = _visible_text(html)
    assert "部分结果诊断（仅含可达 / 已折算流线，不可用于排名与经济结论）" in text
    assert "不可用（部分结果" in text

    # 空案例提示补充数据，而不是伪装成 0.0000
    result = ev.evaluate_scenario(empty_case, empty_case.scenario(S02), flow_scope=None)
    text = _visible_text(_render(empty_case, result, None))
    assert "无有效数据（请补充搬运或关系数据）" in text
    assert "不可用（无有效数据" in text

    # 断路变体中仍有效的起止趟次照常展示
    result = ev.evaluate_scenario(base, broken, flow_scope="ft_only")
    row = ev.compare([result], base, requested_scope="ft_only")["scenarios"][0]
    assert row["metricSummary"]["metricAvailability"]["tvdActualFt"]["available"] is True
    assert row["businessMetrics"]["tvdActualFt"] is not None


def test_block_d_four_state_rank_title_and_scope_row() -> None:
    """规范 2：排名栏标题四态；空案例提示补充数据，只有真正需要二选一时才提示「待选」。"""
    base = load_case(CASE_DIR)

    # ① 有生效指标 → 指标中文名
    s01_pr = ev.evaluate_scenario(base, base.scenario(S01), flow_scope="pr_only")
    s02_pr = ev.evaluate_scenario(base, base.scenario(S02), flow_scope="pr_only")
    text = _visible_text(
        render_html(base, [s01_pr, s02_pr], ev.compare([s01_pr, s02_pr], base), FIXED)
    )
    assert "排名得分（工艺路线实际总距（PR））" in text

    # ② 无有效数据 → 「无有效物流数据」，不得引导选择口径
    empty_case = _with_flows(base, lambda flow: False)
    empty_result = ev.evaluate_scenario(empty_case, empty_case.scenario(S02), flow_scope=None)
    empty_text = _visible_text(_render(empty_case, empty_result, None))
    assert "排名得分（无有效物流数据）" in empty_text
    assert "排名得分（待选择物流统计口径）" not in empty_text

    # ③ 口径不可比 → 「口径不可比，需统一比较口径」
    pr_only = ev.evaluate_scenario(base, base.scenario(S01), flow_scope="pr_only")
    ft_only = ev.evaluate_scenario(base, base.scenario(S02), flow_scope="ft_only")
    comparison = ev.compare([pr_only, ft_only], base)
    assert comparison["comparabilityStatus"] != "comparable"
    incomparable_text = _visible_text(
        render_html(base, [pr_only, ft_only], comparison, FIXED)
    )
    assert "排名得分（口径不可比，需统一比较口径）" in incomparable_text

    # ④ 真正需要用户二选一 → 「待选择物流统计口径」
    ambiguous_case = _with_case_meta(base, prFtOverlapStatus="unknown")
    ambiguous_result = ev.evaluate_scenario(
        ambiguous_case, ambiguous_case.scenario(S02), flow_scope=None
    )
    ambiguous_text = _visible_text(_render(ambiguous_case, ambiguous_result, None))
    assert "排名得分（待选择物流统计口径）" in ambiguous_text
    assert "待选（PR/FT 未确认互不重叠）" in ambiguous_text


def test_block_d_dxf_renders_conflict_and_missing_separately() -> None:
    """规范 3：DXF 图签同时遇到换算冲突和缺参时分组分别说明，绝不互相覆盖。"""
    base = load_case(CASE_DIR)
    conflict_case = _with_case_meta(
        _with_first_material_period(base, "per_year"), periodConversion={"daysPerYear": 300}
    )
    anchors = copy.deepcopy(conflict_case.anchors)
    anchors["materialDefinitions"][1]["periodUnit"] = "per_week"
    both_case = replace(conflict_case, anchors=anchors)

    # 仅冲突
    conflict_result = ev.evaluate_scenario(
        conflict_case, conflict_case.scenario(S01), flow_scope="pr_only"
    )
    conflict_texts = _dxf_texts(
        conflict_case, conflict_case.scenario(S01), conflict_result
    )["LAYOUT-TITLEBLOCK"]
    conflict_joined = "\n".join(conflict_texts)
    assert "周期换算设置冲突：" in conflict_joined
    assert "每年工作天数 300" in conflict_joined
    assert "每年周期数 250" in conflict_joined
    assert "请先统一周期与年度设置，勿继续补录参数" in conflict_joined
    # 只有冲突时不得渲染缺参补填指引
    assert "周期换算缺失：" not in conflict_joined

    # 冲突 + 缺参：两行同时出现
    both_scenario = both_case.scenario(S01)
    both_result = ev.evaluate_scenario(both_case, both_scenario, flow_scope="pr_only")
    texts = _dxf_texts(both_case, both_scenario, both_result)
    joined = "\n".join(texts["LAYOUT-TITLEBLOCK"])
    assert "周期换算设置冲突：" in joined
    assert "周期换算缺失：" in joined
    assert "请在案例设置 → 周期换算参数中补填" in joined

    # 隐藏审计层同步写入冲突路径 / 倍率与缺参键机器值
    audit = "\n".join(texts.get("LAYOUT-AUDIT", []))
    assert "periodConversionConflictPaths=" in audit
    assert "daysPerYear=300" in audit
    assert "missingConversionKeys=" in audit


def test_block_d_heatmap_footnote_and_incomparable_cell() -> None:
    """规格 4：热力表脚注如实说明物理搬运强度不含主观关系；不可比单元格显示「不可比」。"""
    base = load_case(CASE_DIR)

    result = ev.evaluate_scenario(base, base.scenario(S02), flow_scope="pr_only")
    text = _visible_text(_render(base, result, "pr_only"))
    assert (
        "物理搬运强度（出站 / 入站 / 合计）仅汇总当前生效物理来源车次，"
        "不含主观关系评分；主观关系（SU）已单独列示。" in text
    )
    assert "历史兼容复现轨" not in text

    # 历史复现轨才标注混加口径
    legacy = ev.evaluate_scenario(base, base.scenario(S02), flow_scope="legacy_all_sum")
    assert legacy.receipt["metricSummary"]["isLegacyReplay"] is True
    legacy_text = _visible_text(_render(base, legacy, "legacy_all_sum"))
    assert "历史兼容复现轨（PR+FT+SU 混加）" in legacy_text

    # 不可比时热力表显示「不可比」，同源可比时仍显示真实 0.0000
    pr_only = ev.evaluate_scenario(base, base.scenario(S01), flow_scope="pr_only")
    ft_only = ev.evaluate_scenario(base, base.scenario(S02), flow_scope="ft_only")
    incomparable = ev.compare([pr_only, ft_only], base)
    incomparable_html = render_html(base, [pr_only, ft_only], incomparable, FIXED)
    assert "不可比" in _visible_text(incomparable_html)
    assert re.search(r'<td class="num">不可比</td>', incomparable_html) is not None

    a = ev.evaluate_scenario(base, base.scenario(S01), flow_scope="pr_only")
    b = ev.evaluate_scenario(base, base.scenario(S02), flow_scope="pr_only")
    comparable_html = render_html(base, [a, b], ev.compare([a, b], base), FIXED)
    assert re.search(r'<td class="num">不可比</td>', comparable_html) is None
