"""阶段 6A-1 任务二：计划 vs 实际物流偏差诊断单测。

覆盖：中文模板导出与往返解析、UTF-8 / GB18030 CSV 与 `CDM_UNS` 实际快照 JSON 解析、
四类偏差判定（含反向存在计划流线时的 ``isSuspectedRework``）、未命中行归入 ``unmatchedRows[]``、
数据来源可信度占比合计 100%、5 MB 大小门禁与扩展名门禁。

全部用例只读基准案例包或使用内存字节串，不写盘、不改冻结资产。
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest
from conftest import LEGACY_FLOW_SCOPE, with_flow_scope  # 阶段 7A-1 历史轨显式口径
from openpyxl import load_workbook

from engine.parsers.actual_logistics import (
    MAX_ACTUAL_FILE_BYTES,
    SHEET_GUIDE,
    SHEET_LEDGER,
    ActualLogisticsError,
    compare_actual_with_plan,
    export_actual_logistics_template_bytes,
    parse_actual_logistics_file,
)
from engine.parsers.case_loader import CasePackage, ScenarioPackage, load_case
from engine.solvers import metrics as mx

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CASE_ID = "bm_mfg_wh_01"
BENCHMARK_CASE = PROJECT_ROOT / "cases" / "benchmarks" / CASE_ID
SCENARIO_ID = "s01_baseline"

#: 基准案例中的中文工位名
DOCK_IN = "收货月台"
WH_RAW = "原料货架区"
CNC_01 = "CNC 粗加工区"
CNC_02 = "CNC 精加工区"

CSV_HEADER = "起点工位,终点工位,实际周期车次,搬运方式/设备（可选）,数据来源（可选）,备注（可选）"
#: 计划车次：收货月台→原料货架区 20、原料货架区→CNC 粗加工区 30、CNC 粗加工区→CNC 精加工区 20
LEDGER_ROWS: tuple[str, ...] = (
    f"{DOCK_IN},{WH_RAW},40,2 吨电动叉车,实际业务记录,超计划",
    f"{WH_RAW},{CNC_01},5,2 吨电动叉车,实际观测,低于计划",
    f"{CNC_01},{CNC_02},22,,生产推算,基本一致",
    f"{WH_RAW},{DOCK_IN},8,,现场调查,计划外逆流",
    f"{CNC_02},{DOCK_IN},6,,,缺省来源",
    f"不存在的工位,{WH_RAW},10,,,未命中工位",
    f"{DOCK_IN},{DOCK_IN},10,,,起终点相同",
    f"{DOCK_IN},{WH_RAW},abc,,,车次非法",
    f"{DOCK_IN},{WH_RAW},-5,,,车次为负",
)


@pytest.fixture(scope="module")
def case() -> CasePackage:
    # 阶段 7A-1 历史轨：显式 legacy_all_sum（内存副本，不改磁盘与冻结资产）
    return with_flow_scope(load_case(BENCHMARK_CASE), LEGACY_FLOW_SCOPE)


@pytest.fixture(scope="module")
def scenario(case: CasePackage) -> ScenarioPackage:
    return case.scenario(SCENARIO_ID)


def _csv_bytes(*, encoding: str = "utf-8-sig") -> bytes:
    text = "\r\n".join([CSV_HEADER, *LEDGER_ROWS]) + "\r\n"
    return text.encode(encoding)


def _csv_from_rows(rows: list[str], *, encoding: str = "utf-8-sig") -> bytes:
    """按给定数据行构造台账 CSV（列头固定，缺列按空处理）。"""
    text = "\r\n".join([CSV_HEADER, *rows]) + "\r\n"
    return text.encode(encoding)


def _full_coverage_rows(case: CasePackage) -> list[str]:
    """按当前情景计划构造「全覆盖」台账（实际车次 = 计划车次，不指定设备）。"""
    roles = {str(r["id"]): str(r.get("displayName", r["id"])) for r in case.anchors.get("manufacturingRoles", [])}
    computed_flows, _aggregates, _warnings = mx.compute_flow_states(case.anchors, case.case_meta)
    pairs: dict[tuple[str, str], float] = {}
    for cf in computed_flows:
        if cf.flow_type == "subjective_opinion":
            continue
        key = (cf.from_role_id, cf.to_role_id)
        pairs[key] = pairs.get(key, 0.0) + float(cf.intensity)
    return [
        f"{roles[from_id]},{roles[to_id]},{trips},,,全覆盖"
        for (from_id, to_id), trips in sorted(pairs.items())
    ]


def _deviation(payload: dict[str, Any], from_name: str, to_name: str) -> dict[str, Any]:
    return next(
        row
        for row in payload["deviations"]
        if row["fromRoleName"] == from_name and row["toRoleName"] == to_name
    )


def test_template_export_and_round_trip(case: CasePackage, scenario: ScenarioPackage) -> None:
    """模板含 2 页签与真实中文示例行，复读再上传可完整往返。"""
    template = export_actual_logistics_template_bytes(case, with_samples=True)
    workbook = load_workbook(io.BytesIO(template))
    assert workbook.sheetnames == [SHEET_LEDGER, SHEET_GUIDE]

    ledger_rows = list(workbook[SHEET_LEDGER].iter_rows(values_only=True))
    assert ledger_rows[0][:3] == ("起点工位", "终点工位", "实际周期车次")
    assert 3 <= len(ledger_rows) - 1 <= 5
    guide_text = "\n".join(str(row[0]) for row in workbook[SHEET_GUIDE].iter_rows(values_only=True))
    assert DOCK_IN in guide_text
    assert "实际业务记录" in guide_text and "待确认估算" in guide_text

    payload = compare_actual_with_plan(case, scenario, template, filename="实际搬运台账模板.xlsx")
    assert payload["rowCount"] == len(ledger_rows) - 1
    assert payload["matchedRowCount"] == len(ledger_rows) - 1
    assert payload["unmatchedRows"] == []
    assert payload["summary"]["actualTripsTotal"] > 0


def test_template_without_samples_has_header_only(case: CasePackage) -> None:
    """``with_samples=False`` 时只有列头，解析后零记录。"""
    template = export_actual_logistics_template_bytes(case, with_samples=False)
    records = parse_actual_logistics_file(template, filename="template.xlsx")
    assert records == []


@pytest.mark.parametrize("encoding", ["utf-8-sig", "gb18030"])
def test_csv_parsing_supports_chinese_encodings(
    case: CasePackage, scenario: ScenarioPackage, encoding: str
) -> None:
    """UTF-8 与 GB18030 中文 CSV 均可解析，且工位匹配成功。"""
    payload = compare_actual_with_plan(
        case, scenario, _csv_bytes(encoding=encoding), filename="ledger.csv"
    )
    assert payload["rowCount"] == len(LEDGER_ROWS)
    assert payload["matchedRowCount"] == 5
    assert len(payload["unmatchedRows"]) == 4
    assert payload["deviationThresholdPct"] == pytest.approx(25.0)


def test_deviation_categories_and_rework_flag(
    case: CasePackage, scenario: ScenarioPackage
) -> None:
    """四类偏差判定准确，反向存在计划流线时置 ``isSuspectedRework``。"""
    payload = compare_actual_with_plan(case, scenario, _csv_bytes(), filename="ledger.csv")

    surge = _deviation(payload, DOCK_IN, WH_RAW)
    assert surge["category"] == "SURGE_OVER_PLAN"
    assert surge["categoryLabel"] == "超计划搬运"
    assert surge["deltaPct"] == pytest.approx(100.0)
    assert "核查" in surge["checkHint"]

    under = _deviation(payload, WH_RAW, CNC_01)
    assert under["category"] == "UNDER_PLAN"
    assert under["categoryLabel"] == "低于计划"
    assert under["deltaPct"] < -25.0

    matched = _deviation(payload, CNC_01, CNC_02)
    assert matched["category"] == "MATCHED"
    assert matched["categoryLabel"] == "基本一致"
    assert abs(matched["deltaPct"]) < 25.0

    unplanned = _deviation(payload, WH_RAW, DOCK_IN)
    assert unplanned["category"] == "UNPLANNED_ROUTE"
    assert unplanned["plannedTrips"] == pytest.approx(0.0)
    assert unplanned["isSuspectedRework"] is True
    assert "返工" in unplanned["checkHint"]

    # 反向无计划流线的计划外路线不应误标返工
    reverse_free = _deviation(payload, CNC_02, DOCK_IN)
    assert reverse_free["category"] == "UNPLANNED_ROUTE"
    assert reverse_free["isSuspectedRework"] is False

    summary = payload["summary"]
    assert summary["surgeOverPlanCount"] >= 1
    assert summary["underPlanCount"] >= 1
    assert summary["matchedCount"] >= 1
    assert summary["unplannedRouteCount"] >= 2


def test_unmatched_rows_are_never_dropped(
    case: CasePackage, scenario: ScenarioPackage
) -> None:
    """未命中工位、起终点相同、车次非法/为负的行全部进 ``unmatchedRows[]`` 并带中文原因。"""
    payload = compare_actual_with_plan(case, scenario, _csv_bytes(), filename="ledger.csv")
    reasons = [row["reason"] for row in payload["unmatchedRows"]]
    assert len(reasons) == 4
    assert any("未在当前案例中登记" in reason for reason in reasons)
    assert any("同一个工位" in reason for reason in reasons)
    assert any("大于 0 的有限数值" in reason for reason in reasons)
    for row in payload["unmatchedRows"]:
        assert row["rowNo"] >= 2
        assert "rawFrom" in row and "rawTo" in row and "rawTrips" in row


def test_trust_summary_shares_sum_to_100(case: CasePackage, scenario: ScenarioPackage) -> None:
    """数据来源可信度占比合计 100%，缺省来源归入「待确认估算」。"""
    payload = compare_actual_with_plan(case, scenario, _csv_bytes(), filename="ledger.csv")
    trust = payload["trustSummary"]
    assert [row["level"] for row in trust] == [
        "wms_task",
        "rtls_track",
        "mes_completion",
        "field_survey",
        "manual_estimate",
    ]
    assert sum(row["tripSharePct"] for row in trust) == pytest.approx(100.0, abs=0.01)
    by_level = {row["level"]: row for row in trust}
    assert by_level["wms_task"]["label"] == "实际业务记录"
    assert by_level["manual_estimate"]["rowCount"] == 1
    assert by_level["field_survey"]["rowCount"] == 1


def test_cdm_uns_snapshot_json_is_whitelisted(
    case: CasePackage, scenario: ScenarioPackage
) -> None:
    """`CDM_UNS` 实际快照集合按白名单抽取，未识别字段与集合被忽略而不报错。"""
    snapshot = {
        "snapshotId": "snap-6a1",
        "standard": "ISA-95 / CDM_UNS",
        "actualTrips": [
            {
                "fromRoleRef": "role-dock-in",
                "toRoleRef": "role-wh-raw",
                "tripCountPerPeriod": 40,
                "equipmentProfileRef": "eqp-forklift-2t",
                "dataSource": "wms_task",
                "unknownField": "忽略",
            },
            {
                "from": WH_RAW,
                "to": CNC_01,
                "trips": 5,
                "dataSource": "rtls_track",
            },
        ],
        "fromToTrips": [
            {"fromRoleRef": {"kind": "ManufacturingRole", "id": "role-cnc-01"}, "toRoleRef": {"kind": "ManufacturingRole", "id": "role-cnc-02"}, "trips": 22}
        ],
        "unrelatedCollection": [{"foo": "bar"}],
    }
    raw = json.dumps(snapshot, ensure_ascii=False).encode("utf-8")
    payload = compare_actual_with_plan(case, scenario, raw, filename="actual-snapshot.json")

    assert payload["rowCount"] == 3
    assert payload["matchedRowCount"] == 3
    assert payload["unmatchedRows"] == []
    assert _deviation(payload, DOCK_IN, WH_RAW)["category"] == "SURGE_OVER_PLAN"
    assert _deviation(payload, WH_RAW, CNC_01)["category"] == "UNDER_PLAN"
    assert _deviation(payload, CNC_01, CNC_02)["category"] == "MATCHED"


def test_standard_records_json_structure(case: CasePackage, scenario: ScenarioPackage) -> None:
    """标准 ``{"records": [...]}`` 结构同样可解析。"""
    payload = {
        "records": [
            {"起点工位": DOCK_IN, "终点工位": WH_RAW, "实际周期车次": 20, "数据来源": "实际业务记录"}
        ]
    }
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    result = compare_actual_with_plan(case, scenario, raw, filename="records.json")
    assert result["matchedRowCount"] == 1
    assert _deviation(result, DOCK_IN, WH_RAW)["category"] == "MATCHED"


def test_distance_and_edge_deviation_mapping(
    case: CasePackage, scenario: ScenarioPackage
) -> None:
    """通道距离对比与高偏差通道段排行可用，且按 ``abs(deltaTrips)`` 降序。"""
    payload = compare_actual_with_plan(case, scenario, _csv_bytes(), filename="ledger.csv")
    distance = payload["distance"]
    assert distance["plannedTotalDistanceM"] > 0
    assert distance["actualTotalDistanceM"] > 0
    assert distance["distanceDeltaPct"] is not None

    edges = payload["edgeDeviations"]
    assert edges
    deltas = [abs(float(row["deltaTrips"])) for row in edges]
    assert deltas == sorted(deltas, reverse=True)
    for row in edges:
        assert row["deltaTrips"] == pytest.approx(
            float(row["actualTrips"]) - float(row["plannedTrips"]), abs=1e-6
        )


def test_oversized_file_is_rejected(case: CasePackage) -> None:
    """超过 5 MB 的文件抛 ``FILE_TOO_LARGE``（接口层转 413）。"""
    oversized = b"x" * (MAX_ACTUAL_FILE_BYTES + 1)
    with pytest.raises(ActualLogisticsError) as excinfo:
        parse_actual_logistics_file(oversized, filename="ledger.csv")
    assert excinfo.value.error_code == "FILE_TOO_LARGE"


def test_unsupported_extension_is_rejected() -> None:
    """非法扩展名抛 ``UNSUPPORTED_EXTENSION``（接口层转 400）。"""
    with pytest.raises(ActualLogisticsError) as excinfo:
        parse_actual_logistics_file(b"a,b,c\n", filename="ledger.txt")
    assert excinfo.value.error_code == "UNSUPPORTED_EXTENSION"


def test_malformed_file_is_rejected() -> None:
    """畸形文件抛 ``INVALID_ACTUAL_FILE``（接口层转 422）。"""
    with pytest.raises(ActualLogisticsError) as excinfo:
        parse_actual_logistics_file(b"not-a-json", filename="ledger.json")
    assert excinfo.value.error_code == "INVALID_ACTUAL_FILE"

    with pytest.raises(ActualLogisticsError) as missing_columns:
        parse_actual_logistics_file("甲,乙\n1,2\n".encode("utf-8"), filename="ledger.csv")
    assert missing_columns.value.error_code == "INVALID_ACTUAL_FILE"


@pytest.mark.parametrize("threshold", [0.5, 200.5, -1.0, "25"])
def test_invalid_threshold_raises_value_error(
    case: CasePackage, scenario: ScenarioPackage, threshold: Any
) -> None:
    """偏差阈值越界或类型非法抛 ValueError（中文原因）。"""
    with pytest.raises(ValueError) as excinfo:
        compare_actual_with_plan(
            case, scenario, _csv_bytes(), filename="ledger.csv", deviation_threshold_pct=threshold
        )
    assert "偏差阈值" in str(excinfo.value)


# ---------------------------------------------------------------------------
# 阶段 5A–6A 审计 P1-01：全计划总距 vs 已覆盖同范围两套距离口径
# ---------------------------------------------------------------------------


def test_p101_single_row_ledger_reports_full_plan_and_covered_scope(
    case: CasePackage, scenario: ScenarioPackage
) -> None:
    """单条抽样台账：全计划 6090.0 m、全量偏差 -92.12%、同范围计划 240.0 m / +100%、部分抽样。"""
    payload = compare_actual_with_plan(
        case,
        scenario,
        _csv_from_rows([f"{DOCK_IN},{WH_RAW},40,2 吨电动叉车,实际业务记录,超计划"]),
        filename="ledger.csv",
    )
    distance = payload["distance"]

    # 全计划客观总距（兼容键 plannedTotalDistanceM 已修正为全计划，不再是抽样 240 m）
    assert distance["fullPlannedTotalDistanceM"] == pytest.approx(6090.0)
    assert distance["plannedTotalDistanceM"] == pytest.approx(6090.0)
    assert distance["actualTotalDistanceM"] == pytest.approx(480.0)
    assert distance["fullDistanceDeltaPct"] == pytest.approx(-92.118227, abs=1e-4)
    assert distance["distanceDeltaPct"] == pytest.approx(-92.118227, abs=1e-4)

    # 已覆盖同范围口径
    assert distance["coveredPlannedTotalDistanceM"] == pytest.approx(240.0)
    assert distance["coveredDistanceDeltaPct"] == pytest.approx(100.0)

    # 计划覆盖率与部分抽样标记
    assert distance["plannedPairCount"] == 11
    assert distance["coveredPlannedPairCount"] == 1
    assert distance["plannedRouteCoveragePct"] == pytest.approx(9.090909, abs=1e-4)
    assert distance["plannedTripsCoveragePct"] == pytest.approx(7.692308, abs=1e-4)
    assert distance["isPartialSample"] is True
    assert any("仅覆盖部分计划路线" in warning for warning in payload["warnings"])
    assert any("全量总距与同范围对比口径已分别列示" in warning for warning in payload["warnings"])


def test_p101_partial_ledger_fills_planned_edges_of_uncovered_routes(
    case: CasePackage, scenario: ScenarioPackage
) -> None:
    """缺失多条计划路线时：未出现在台账里的计划路线通道段也必须带计划车次。"""
    payload = compare_actual_with_plan(
        case,
        scenario,
        _csv_from_rows([f"{DOCK_IN},{WH_RAW},40", f"{WH_RAW},{CNC_01},5"]),
        filename="ledger.csv",
    )
    distance = payload["distance"]
    assert distance["plannedPairCount"] == 11
    assert distance["coveredPlannedPairCount"] == 2
    assert distance["plannedRouteCoveragePct"] == pytest.approx(18.181818, abs=1e-4)
    assert distance["isPartialSample"] is True
    assert distance["coveredPlannedTotalDistanceM"] < distance["fullPlannedTotalDistanceM"]

    # 台账未覆盖的计划路线通道段：计划车次 > 0、实际车次 = 0
    uncovered_edges = [
        row
        for row in payload["edgeDeviations"]
        if float(row["plannedTrips"]) > 0.0 and float(row["actualTrips"]) == 0.0
    ]
    assert uncovered_edges
    assert any("仅覆盖部分计划路线" in warning for warning in payload["warnings"])


def test_p101_ledger_equipment_override_keeps_full_plan_objective(
    case: CasePackage, scenario: ScenarioPackage
) -> None:
    """台账指定不同搬运设备：同范围口径按台账设备，全计划总距仍按计划设备（不随台账漂移）。"""
    payload = compare_actual_with_plan(
        case,
        scenario,
        _csv_from_rows([f"{DOCK_IN},{WH_RAW},40,人工手推周转车,实际业务记录,设备变化"]),
        filename="ledger.csv",
    )
    distance = payload["distance"]
    deviation = _deviation(payload, DOCK_IN, WH_RAW)
    assert deviation["equipmentId"] == "eqp-cart-manual"

    # 全计划总距与设备无关，仍为计划设备口径
    assert distance["fullPlannedTotalDistanceM"] == pytest.approx(6090.0)

    # 同范围口径使用台账设备路线距离
    ledger_distance_m = float(deviation["distanceM"])
    assert distance["coveredPlannedTotalDistanceM"] == pytest.approx(20.0 * ledger_distance_m, abs=1e-4)
    assert distance["actualTotalDistanceM"] == pytest.approx(40.0 * ledger_distance_m, abs=1e-4)


def test_p101_full_coverage_ledger_has_no_partial_flag(
    case: CasePackage, scenario: ScenarioPackage
) -> None:
    """全覆盖台账：覆盖率 100%、同范围计划总距 = 全计划总距、不标部分抽样、无抽样警告。"""
    payload = compare_actual_with_plan(
        case, scenario, _csv_from_rows(_full_coverage_rows(case)), filename="ledger.csv"
    )
    distance = payload["distance"]
    assert distance["plannedPairCount"] == 11
    assert distance["coveredPlannedPairCount"] == 11
    assert distance["plannedRouteCoveragePct"] == pytest.approx(100.0)
    assert distance["plannedTripsCoveragePct"] == pytest.approx(100.0)
    assert distance["isPartialSample"] is False
    assert distance["coveredPlannedTotalDistanceM"] == pytest.approx(
        distance["fullPlannedTotalDistanceM"]
    )
    assert not any("仅覆盖部分计划路线" in warning for warning in payload["warnings"])
    assert payload["unmatchedRows"] == []
