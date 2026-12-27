"""阶段 6A-1 任务三：Layout ↔ Simio 双向数据桥（导出包 / Excel / 回传两阶段写回）。

职责边界：

- **导出方向** :func:`build_simio_package` + :func:`export_simio_excel_bytes`：纯内存生成
  Simio 标准 JSON 包与 6 页签中文 ``.xlsx``，零写盘、零入库；
- **回传方向** :func:`import_simio_results`：解析 Simio 回传 JSON，组装白名单封口的
  ``views/des_sim.json`` 候选，执行冻结 Schema 与隔离门禁校验，输出拥堵前后预演，并按
  ``dry_run`` 两阶段门禁决定「零写盘预检」或「草稿原子写回 + ``simio_runs`` 入库」。

诚实口径：任何校验失败都进 ``issues[]`` 并阻断写回；来源指纹不一致只进 ``warnings[]``
（提示重新导出），不阻塞预检；只读基准情景一律拒绝写回。
"""

from __future__ import annotations

import copy
import io
import json
import math
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from openpyxl import Workbook

from engine.contracts import compute_input_hashes, sha256_bytes, validate_view
from engine.parsers.case_loader import CasePackage, ScenarioPackage
from engine.solvers import geometry as geo
from engine.solvers import metrics as mx
from engine.solvers import routing as rt
from engine.solvers import sensitivity
from engine.solvers.evaluator import ENGINE_VERSION, _resolve_port_point, evaluate_scenario
from engine.solvers.realistic_logistics import evaluate_realistic_logistics

#: 回传文件大小上限（5 MB）
MAX_SIMIO_FILE_BYTES = 5 * 1024 * 1024
#: 导出 Excel 的 6 个中文页签（顺序即页签顺序）
SHEET_PROJECT = "项目与班次"
SHEET_STATIONS = "工位清单"
SHEET_DISTANCE = "通道距离矩阵"
SHEET_DEMANDS = "搬运需求清单"
SHEET_EQUIPMENT = "设备与可靠度"
SHEET_FINGERPRINT = "校验指纹"
EXCEL_SHEETS: tuple[str, ...] = (
    SHEET_PROJECT,
    SHEET_STATIONS,
    SHEET_DISTANCE,
    SHEET_DEMANDS,
    SHEET_EQUIPMENT,
    SHEET_FINGERPRINT,
)
#: `des_sim` 视图固定 Schema 版本
DES_SIM_SCHEMA_VERSION = "1.0.0"
#: `des_sim` 视图白名单顶层字段
DES_SIM_FIELDS: tuple[str, ...] = (
    "shiftCalendar",
    "peakFactor",
    "aisleCapacities",
    "equipmentReliability",
    "replicationCount",
)
#: 动态指标白名单（标量 / 映射）
DYNAMIC_SCALAR_METRICS: tuple[str, ...] = ("dailyThroughput", "avgWip", "avgLeadTimeHr")
DYNAMIC_MAP_METRICS: tuple[str, ...] = ("vehicleWaitPctByEquipment", "avgQueueLengthByEdge")


class SimioBridgeError(Exception):
    """Simio 桥文件级 / 门禁级错误，由接口层按 ``error_code`` 转 400 / 403 / 413 / 422。"""

    def __init__(self, message: str, *, error_code: str = "INVALID_SIMIO_PAYLOAD"):
        super().__init__(message)
        self.error_code = error_code


def _round(value: float | None) -> float | None:
    return None if value is None else round(float(value), 6)


def _write_json_atomic(path: Path, payload: Any) -> None:
    """原子写 JSON（先写同目录 ``.tmp`` 再 ``os.replace``），避免半截文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _write_bytes_atomic(path: Path, data: bytes) -> None:
    """原子写原始字节（先写同目录 ``.tmp`` 再 ``os.replace``），用于跨存储失败回滚。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# 导出方向
# ---------------------------------------------------------------------------


def _footprint_size(polygon: list[dict[str, Any]]) -> tuple[float, float]:
    """由局部外轮廓多边形取外接矩形 ``(宽, 长)``。"""
    xs = [float(p["x"]) for p in polygon]
    ys = [float(p["y"]) for p in polygon]
    return (max(xs) - min(xs), max(ys) - min(ys)) if xs and ys else (0.0, 0.0)


def _station_rows(case: CasePackage, scenario: ScenarioPackage) -> list[dict[str, Any]]:
    roles = {str(r["id"]): r for r in case.anchors.get("manufacturingRoles", [])}
    rows: list[dict[str, Any]] = []
    for placement in scenario.layout.get("placements", []):
        role_id = str(placement["targetRef"]["id"])
        role = roles.get(role_id, {})
        width_m, length_m = _footprint_size(placement.get("footprintPolygon", []) or [])
        rows.append(
            {
                "roleId": role_id,
                "displayName": str(role.get("displayName", role_id)),
                "spaceClass": str(role.get("spaceClass", "")),
                "posX": _round(float(placement["posX"])),
                "posY": _round(float(placement["posY"])),
                "rotationDeg": _round(float(placement.get("rotationDeg", 0.0))),
                "widthM": _round(width_m),
                "lengthM": _round(length_m),
                "heightM": _round(float(placement.get("heightM", 0.0))),
                "isLocked": bool(placement.get("isLocked", False)),
            }
        )
    return rows


def _distance_matrix(
    case: CasePackage,
    scenario: ScenarioPackage,
    *,
    subjective_mode: str | None,
) -> list[dict[str, Any]]:
    """对所有已放置工位有序对执行真实避障寻路，输出通道距离矩阵。"""
    anchors = case.anchors
    layout = scenario.layout
    equipments = {str(e["id"]): e for e in anchors.get("handlingEquipmentProfiles", [])}
    default_equipment_id = next(iter(equipments), None)

    computed_flows, _aggregates, _warnings = mx.compute_flow_states(
        anchors, case.case_meta, subjective_mode=subjective_mode
    )
    pair_equipment: dict[tuple[str, str], str | None] = {}
    pair_ports: dict[tuple[str, str], tuple[str | None, str | None]] = {}
    pair_ref: dict[tuple[str, str], dict[str, Any]] = {}
    for cf in computed_flows:
        key = (cf.from_role_id, cf.to_role_id)
        pair_equipment.setdefault(key, cf.equipment_profile_id)
        pair_ports.setdefault(key, (cf.from_port_id, cf.to_port_id))
        pair_ref.setdefault(key, cf.representative)

    overrides: dict[tuple[str, str, str], dict[str, Any]] = {}
    for ov in layout.get("flowOverrides", []) or []:
        ref = ov["targetRef"]
        overrides[(str(ref["kind"]), str(ref["id"]), str(ref["revision"]))] = ov

    graph = rt.RoadGraph(layout)
    blocking = rt.blocking_obstacles(layout)
    placements = list(layout.get("placements", []))
    placement_by_role = {str(p["targetRef"]["id"]): p for p in placements}
    world_polys = {str(p["targetRef"]["id"]): geo.placement_world_polygon(p) for p in placements}
    role_ids = [str(p["targetRef"]["id"]) for p in placements]

    rows: list[dict[str, Any]] = []
    for from_id in role_ids:
        for to_id in role_ids:
            if from_id == to_id:
                continue
            key = (from_id, to_id)
            equipment_id = pair_equipment.get(key) or default_equipment_id
            eqp = equipments.get(str(equipment_id)) if equipment_id else None
            src_pl, dst_pl = placement_by_role[from_id], placement_by_role[to_id]
            from_port_id, to_port_id = pair_ports.get(key, (None, None))
            src_point = _resolve_port_point(src_pl, world_polys[from_id], from_port_id, prefer="out")
            dst_point = _resolve_port_point(dst_pl, world_polys[to_id], to_port_id, prefer="in")
            euclid = math.dist(src_point, dst_point)

            if eqp is None:
                rows.append(
                    {
                        "fromRoleId": from_id,
                        "toRoleId": to_id,
                        "equipmentId": equipment_id,
                        "reachable": False,
                        "actualDistanceM": None,
                        "euclidDistanceM": _round(euclid),
                        "edgeCount": 0,
                        "reasonCode": "NO_EQUIPMENT",
                    }
                )
                continue

            spec = rt.ClearanceSpec(
                str(eqp["transportMode"]), float(eqp["clearanceWidthM"]), float(eqp["clearanceHeightM"])
            )
            waypoints: list[str] = []
            rep = pair_ref.get(key)
            if rep is not None:
                ov = overrides.get((str(rep["kind"]), str(rep["id"]), str(rep["revision"])))
                if ov is not None:
                    waypoints.extend(str(w) for w in ov.get("mandatoryWaypoints", []))
                    for edge_id in ov.get("lockedEdgeIds", []) or []:
                        edge = graph.edge_by_id.get(str(edge_id))
                        if edge is not None:
                            waypoints.extend([edge.from_node, edge.to_node])

            route_result = rt.route(
                graph, src_point, dst_point, spec, mandatory_waypoints=waypoints, obstacles=blocking
            )
            rows.append(
                {
                    "fromRoleId": from_id,
                    "toRoleId": to_id,
                    "equipmentId": str(equipment_id),
                    "reachable": bool(route_result.reachable),
                    "actualDistanceM": _round(route_result.distance_m) if route_result.reachable else None,
                    "euclidDistanceM": _round(euclid),
                    "edgeCount": len(route_result.edge_path),
                    "reasonCode": route_result.reason_code,
                }
            )
    return rows


def _demand_rows(
    case: CasePackage,
    scenario: ScenarioPackage,
    *,
    include_realistic: bool,
    load_factor: float,
    empty_return_ratio: float,
    subjective_mode: str | None,
) -> list[dict[str, Any]]:
    result = evaluate_scenario(case, scenario, subjective_mode=subjective_mode)
    realistic_by_flow: dict[str, dict[str, Any]] = {}
    if include_realistic:
        realistic = evaluate_realistic_logistics(
            case,
            scenario,
            load_factor=load_factor,
            empty_return_ratio=empty_return_ratio,
            subjective_mode=subjective_mode,
        )
        realistic_by_flow = {str(row["flowId"]): row for row in realistic["flows"]}

    rows: list[dict[str, Any]] = []
    for fe in result.flows:
        if fe.flow_type == "subjective_opinion":
            continue
        row: dict[str, Any] = {
            "flowId": fe.flow_id,
            "flowCode": fe.flow_code,
            "displayName": fe.display_name,
            "flowType": fe.flow_type,
            "fromRoleId": fe.from_role_id,
            "toRoleId": fe.to_role_id,
            "fromRoleName": fe.from_role_name,
            "toRoleName": fe.to_role_name,
            "equipmentId": fe.equipment_id,
            "transportMode": fe.transport_mode,
            "tripsPerPeriod": _round(float(fe.intensity)),
            "actualDistanceM": _round(fe.actual_distance_m),
            "reachable": bool(fe.reachable),
            "reasonCode": fe.reason_code,
        }
        if include_realistic:
            extra = realistic_by_flow.get(fe.flow_id, {})
            row["effectiveTrips"] = extra.get("effectiveTrips")
            row["emptyTrips"] = extra.get("emptyTrips")
            # 空驶距离两套口径并列：emptyLegDistanceM 为单趟回程距离，emptyDistanceM 为周期累计空驶距离
            row["emptyLegDistanceM"] = extra.get("emptyLegDistanceM")
            row["emptyDistanceM"] = extra.get("emptyDistanceM")
            row["emptyReturnUnreachable"] = extra.get("emptyReturnUnreachable")
        rows.append(row)
    return rows


def _equipment_rows(case: CasePackage, scenario: ScenarioPackage) -> list[dict[str, Any]]:
    des_sim = scenario.view("des_sim") or {}
    reliability = {
        str(item["targetRef"]["id"]): item
        for item in (des_sim.get("equipmentReliability") or [])
        if isinstance(item, dict) and isinstance(item.get("targetRef"), dict)
    }
    rows: list[dict[str, Any]] = []
    for eqp in case.anchors.get("handlingEquipmentProfiles", []):
        eqp_id = str(eqp["id"])
        item = reliability.get(eqp_id, {})
        cost_model = eqp.get("costModel") or {}
        rows.append(
            {
                "equipmentId": eqp_id,
                "displayName": str(eqp.get("displayName", eqp_id)),
                "transportMode": str(eqp.get("transportMode", "")),
                "ratedSpeedMps": _round(float(eqp.get("ratedSpeedMps", 0.0))),
                "pickUpDropOffTimeSec": _round(float(eqp.get("pickUpDropOffTimeSec", 0.0))),
                "defaultUnitLoad": _round(float(eqp.get("defaultUnitLoad", 0.0))),
                "effectivenessFactor": _round(float(eqp.get("effectivenessFactor", 1.0))),
                "clearanceWidthM": _round(float(eqp.get("clearanceWidthM", 0.0))),
                "clearanceHeightM": _round(float(eqp.get("clearanceHeightM", 0.0))),
                "turningRadiusM": _round(float(eqp.get("turningRadiusM", 0.0))),
                "fleetAvailableQty": int(eqp.get("fleetAvailableQty", 0) or 0),
                "capitalCost": _round(float(cost_model.get("capitalCost", 0.0))),
                "energyCostPerHr": _round(float(cost_model.get("energyCostPerHr", 0.0))),
                "laborCostPerHr": _round(float(cost_model.get("laborCostPerHr", 0.0))),
                "mtbfSec": _round(item.get("mtbfSec")) if item.get("mtbfSec") is not None else None,
                "mttrSec": _round(item.get("mttrSec")) if item.get("mttrSec") is not None else None,
            }
        )
    return rows


def build_simio_package(
    case: CasePackage,
    scenario: ScenarioPackage,
    *,
    include_realistic: bool = False,
    load_factor: float = 1.0,
    empty_return_ratio: float = 0.0,
    subjective_mode: str | None = None,
) -> dict[str, Any]:
    """生成 Simio 标准导出 JSON 包（纯内存，零写盘）。"""
    layout = scenario.layout
    aisle_graph = layout.get("aisleGraph", {}) or {}
    return {
        "meta": {
            "caseId": case.case_id,
            "caseName": case.case_meta.get("caseName"),
            "scenarioId": scenario.scenario_id,
            "scenarioName": scenario.meta.get("scenarioName"),
            "engineVersion": ENGINE_VERSION,
            "exportedAt": datetime.now().astimezone().isoformat(timespec="seconds"),
            "evaluationPeriod": case.case_meta.get("evaluationPeriod"),
            "periodWorkHours": case.case_meta.get("periodWorkHours"),
            "periodsPerYear": case.case_meta.get("periodsPerYear"),
            "targetUtilization": case.case_meta.get("targetUtilization"),
        },
        "inputHashes": compute_input_hashes(case.case_dir, scenario.scenario_dir),
        "stations": _station_rows(case, scenario),
        "aisleGraph": {
            "nodes": copy.deepcopy(aisle_graph.get("nodes", []) or []),
            "edges": copy.deepcopy(aisle_graph.get("edges", []) or []),
        },
        "distanceMatrix": _distance_matrix(case, scenario, subjective_mode=subjective_mode),
        "demands": _demand_rows(
            case,
            scenario,
            include_realistic=include_realistic,
            load_factor=load_factor,
            empty_return_ratio=empty_return_ratio,
            subjective_mode=subjective_mode,
        ),
        "equipment": _equipment_rows(case, scenario),
        "desSimConfig": scenario.view("des_sim"),
    }


def export_simio_excel_bytes(package: dict[str, Any]) -> bytes:
    """把导出包渲染为 6 页签中文 ``.xlsx``（纯内存，零写盘）。"""
    meta = package.get("meta", {}) or {}
    hashes = package.get("inputHashes", {}) or {}
    des_sim = package.get("desSimConfig") or {}
    calendar = des_sim.get("shiftCalendar") or {}

    workbook = Workbook()

    project = workbook.active
    project.title = SHEET_PROJECT
    project.append(["项目与班次"])
    project.append(["字段", "取值"])
    for label, key in (
        ("案例编号", "caseId"),
        ("案例名称", "caseName"),
        ("情景编号", "scenarioId"),
        ("情景名称", "scenarioName"),
        ("引擎版本", "engineVersion"),
        ("导出时间", "exportedAt"),
        ("评估周期", "evaluationPeriod"),
        ("周期工时（小时）", "periodWorkHours"),
        ("年周期数", "periodsPerYear"),
        ("目标利用率", "targetUtilization"),
    ):
        project.append([label, meta.get(key)])
    project.append(["每日班次数", calendar.get("shiftsPerDay")])
    project.append(["每班工时（小时）", calendar.get("hoursPerShift")])
    project.append(["尖峰系数", des_sim.get("peakFactor")])
    project.append(["重复次数", des_sim.get("replicationCount")])

    stations = workbook.create_sheet(SHEET_STATIONS)
    stations.append(
        ["工位ID", "中文名", "空间类别", "X（米）", "Y（米）", "旋转角（度）", "宽（米）", "长（米）", "高（米）", "是否锁定"]
    )
    for row in package.get("stations", []):
        stations.append(
            [
                row["roleId"],
                row["displayName"],
                row["spaceClass"],
                row["posX"],
                row["posY"],
                row["rotationDeg"],
                row["widthM"],
                row["lengthM"],
                row["heightM"],
                "是" if row["isLocked"] else "否",
            ]
        )

    distance = workbook.create_sheet(SHEET_DISTANCE)
    distance.append(
        ["起点工位ID", "终点工位ID", "搬运设备ID", "是否可达", "实际距离（米）", "欧氏距离（米）", "通道段数", "不可达原因码"]
    )
    for row in package.get("distanceMatrix", []):
        distance.append(
            [
                row["fromRoleId"],
                row["toRoleId"],
                row["equipmentId"],
                "是" if row["reachable"] else "否",
                row["actualDistanceM"],
                row["euclidDistanceM"],
                row["edgeCount"],
                row["reasonCode"],
            ]
        )

    demands = workbook.create_sheet(SHEET_DEMANDS)
    demands.append(
        [
            "流线编号",
            "流线名称",
            "流线类型",
            "起点工位",
            "终点工位",
            "搬运设备ID",
            "搬运方式",
            "周期车次",
            "实际距离（米）",
            "是否可达",
            "有效车次",
            "空驶车次",
            "单趟回程距离（米）",
            "周期空驶距离（米）",
        ]
    )
    for row in package.get("demands", []):
        demands.append(
            [
                row["flowCode"],
                row["displayName"],
                row["flowType"],
                row["fromRoleName"],
                row["toRoleName"],
                row["equipmentId"],
                row["transportMode"],
                row["tripsPerPeriod"],
                row["actualDistanceM"],
                "是" if row["reachable"] else "否",
                row.get("effectiveTrips"),
                row.get("emptyTrips"),
                row.get("emptyLegDistanceM"),
                row.get("emptyDistanceM"),
            ]
        )

    equipment = workbook.create_sheet(SHEET_EQUIPMENT)
    equipment.append(
        [
            "设备ID",
            "中文名",
            "搬运方式",
            "额定速度（米/秒）",
            "装卸固定时间（秒）",
            "默认载量",
            "效率系数",
            "净宽（米）",
            "净高（米）",
            "转弯半径（米）",
            "可用台数",
            "MTBF（秒）",
            "MTTR（秒）",
        ]
    )
    for row in package.get("equipment", []):
        equipment.append(
            [
                row["equipmentId"],
                row["displayName"],
                row["transportMode"],
                row["ratedSpeedMps"],
                row["pickUpDropOffTimeSec"],
                row["defaultUnitLoad"],
                row["effectivenessFactor"],
                row["clearanceWidthM"],
                row["clearanceHeightM"],
                row["turningRadiusM"],
                row["fleetAvailableQty"],
                row["mtbfSec"],
                row["mttrSec"],
            ]
        )

    fingerprint = workbook.create_sheet(SHEET_FINGERPRINT)
    fingerprint.append(["校验指纹（SHA-256）"])
    fingerprint.append(["字段", "取值"])
    for key in sorted(hashes):
        fingerprint.append([key, hashes[key]])

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# 回传方向
# ---------------------------------------------------------------------------


def _issue(code: str, path: str, message: str) -> dict[str, str]:
    return {"code": code, "path": path, "message": message}


def _non_negative_finite(value: Any) -> bool:
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(float(value))
        and float(value) >= 0.0
    )


def _extract_dynamic_metrics(
    payload: dict[str, Any], issues: list[dict[str, str]], warnings: list[str]
) -> dict[str, Any] | None:
    raw = payload.get("dynamicMetrics")
    if raw is None:
        return None
    if not isinstance(raw, dict):
        issues.append(_issue("DYNAMIC_METRIC_INVALID", "dynamicMetrics", "dynamicMetrics 必须是 JSON 对象。"))
        return None

    ignored = sorted(str(key) for key in raw if key not in DYNAMIC_SCALAR_METRICS + DYNAMIC_MAP_METRICS)
    if ignored:
        warnings.append(f"dynamicMetrics 中未识别的字段已按白名单忽略：{'、'.join(ignored)}。")

    metrics: dict[str, Any] = {}
    for key in DYNAMIC_SCALAR_METRICS:
        if key not in raw:
            continue
        if not _non_negative_finite(raw[key]):
            issues.append(
                _issue("DYNAMIC_METRIC_INVALID", f"dynamicMetrics/{key}", f"动态指标 {key} 必须是非负有限数值。")
            )
            continue
        metrics[key] = _round(float(raw[key]))

    for key in DYNAMIC_MAP_METRICS:
        if key not in raw:
            continue
        value = raw[key]
        if not isinstance(value, dict):
            issues.append(
                _issue("DYNAMIC_METRIC_INVALID", f"dynamicMetrics/{key}", f"动态指标 {key} 必须是键值映射。")
            )
            continue
        cleaned: dict[str, float] = {}
        for item_key, item_value in value.items():
            if not _non_negative_finite(item_value):
                issues.append(
                    _issue(
                        "DYNAMIC_METRIC_INVALID",
                        f"dynamicMetrics/{key}/{item_key}",
                        f"动态指标 {key} 的条目 {item_key} 必须是非负有限数值。",
                    )
                )
                continue
            cleaned[str(item_key)] = _round(float(item_value))
        metrics[key] = cleaned
    return metrics


def _assemble_des_sim(
    case: CasePackage,
    scenario: ScenarioPackage,
    raw_des_sim: Any,
    issues: list[dict[str, str]],
) -> dict[str, Any] | None:
    """组装白名单封口的 ``des_sim`` 候选；未知通道 / 设备记 issue 并剔除。"""
    if not isinstance(raw_des_sim, dict):
        issues.append(_issue("DES_SIM_MISSING", "desSim", "回传缺少 desSim 对象，无法组装 views/des_sim.json。"))
        return None

    des_sim: dict[str, Any] = {"viewDomain": "des_sim", "schemaVersion": DES_SIM_SCHEMA_VERSION}
    for field in DES_SIM_FIELDS:
        if field in raw_des_sim:
            des_sim[field] = copy.deepcopy(raw_des_sim[field])

    edge_ids = {
        str(edge["edgeId"]) for edge in (scenario.layout.get("aisleGraph", {}) or {}).get("edges", []) or []
    }
    if "aisleCapacities" in des_sim:
        raw_caps = des_sim["aisleCapacities"]
        if not isinstance(raw_caps, list):
            issues.append(_issue("SCHEMA_VALIDATION", "desSim/aisleCapacities", "aisleCapacities 必须是数组。"))
            des_sim["aisleCapacities"] = []
        else:
            kept: list[dict[str, Any]] = []
            for index, item in enumerate(raw_caps):
                if not isinstance(item, dict):
                    issues.append(
                        _issue("SCHEMA_VALIDATION", f"desSim/aisleCapacities/{index}", "通道能力条目必须是对象。")
                    )
                    continue
                edge_id = str(item.get("edgeId", ""))
                if edge_id not in edge_ids:
                    issues.append(
                        _issue(
                            "EDGE_NOT_FOUND",
                            f"desSim/aisleCapacities/{index}/edgeId",
                            f"通道段 {edge_id or '（空）'} 在当前情景通道图中不存在，请重新导出 Simio 包。",
                        )
                    )
                    continue
                kept.append({"edgeId": edge_id, "capacityTripsPerHr": item.get("capacityTripsPerHr")})
            des_sim["aisleCapacities"] = kept

    equipments = {str(e["id"]): e for e in case.anchors.get("handlingEquipmentProfiles", [])}
    if "equipmentReliability" in des_sim:
        raw_reliability = des_sim["equipmentReliability"]
        if not isinstance(raw_reliability, list):
            issues.append(
                _issue("SCHEMA_VALIDATION", "desSim/equipmentReliability", "equipmentReliability 必须是数组。")
            )
            des_sim["equipmentReliability"] = []
        else:
            kept_items: list[dict[str, Any]] = []
            for index, item in enumerate(raw_reliability):
                if not isinstance(item, dict):
                    issues.append(
                        _issue(
                            "SCHEMA_VALIDATION",
                            f"desSim/equipmentReliability/{index}",
                            "设备可靠度条目必须是对象。",
                        )
                    )
                    continue
                eqp_id = ""
                if isinstance(item.get("targetRef"), dict):
                    eqp_id = str(item["targetRef"].get("id", ""))
                if not eqp_id:
                    eqp_id = str(item.get("equipmentId", ""))
                anchor = equipments.get(eqp_id)
                if anchor is None:
                    issues.append(
                        _issue(
                            "EQUIPMENT_NOT_FOUND",
                            f"desSim/equipmentReliability/{index}",
                            f"搬运设备 {eqp_id or '（空）'} 未在主锚点中登记，无法构造 targetRef。",
                        )
                    )
                    continue
                kept_items.append(
                    {
                        "targetRef": {
                            "kind": str(anchor["kind"]),
                            "id": str(anchor["id"]),
                            "revision": str(anchor["revision"]),
                        },
                        "mtbfSec": item.get("mtbfSec"),
                        "mttrSec": item.get("mttrSec"),
                    }
                )
            des_sim["equipmentReliability"] = kept_items
    return des_sim


def _congestion_brief(report: dict[str, Any] | None) -> dict[str, Any] | None:
    if report is None:
        return None
    return {
        "hasDesSim": report["hasDesSim"],
        "isUnapprovedAssumption": report["assumptions"]["isUnapprovedAssumption"],
        "maxRhoPeak": report["summary"]["maxRhoPeak"],
        "redCount": report["summary"]["redCount"],
        "amberCount": report["summary"]["amberCount"],
        "greenCount": report["summary"]["greenCount"],
    }


def import_simio_results(
    case: CasePackage,
    scenario: ScenarioPackage,
    raw_bytes: bytes,
    *,
    dry_run: bool = True,
    is_read_only: bool = False,
    store: Any | None = None,
) -> dict[str, Any]:
    """解析 Simio 回传并按两阶段门禁决定预检或写回。

    - ``dry_run=True``：零写盘、零入库，返回预检回执（``valid`` 标记是否通过）；
    - ``dry_run=False`` 且校验通过：原子写回草稿 ``views/des_sim.json`` 并写入 ``simio_runs``；
    - ``dry_run=False`` 且校验不通过：抛 ``SIMIO_VALIDATION_FAILED``（零写盘、零入库）。

    阶段 5A–6A 审计整改：

    - P1-02：``simio_runs`` 绑定指纹记录**回传来源指纹**（``sourceInputHashes``），不再用当前布局
      哈希覆写洗白；``payload`` 同时记录 ``sourceInputHashes`` / ``importedAtHashes`` /
      ``hasSourceHashMismatch``；仅当回传未携带来源指纹时回退当前哈希并给出中文警告。
    - P1-03：``save_simio_run`` 抛异常时自动回滚磁盘（原先无文件则删除，原先有文件则原子恢复
      原始字节），保证跨存储一致后再抛出原异常。
    """
    raw = bytes(raw_bytes or b"")
    if len(raw) > MAX_SIMIO_FILE_BYTES:
        raise SimioBridgeError(
            f"回传文件大小 {len(raw)} 字节超过上限 {MAX_SIMIO_FILE_BYTES} 字节（5 MB）。",
            error_code="FILE_TOO_LARGE",
        )
    try:
        payload = json.loads(raw.decode("utf-8-sig"))
    except Exception as exc:  # noqa: BLE001 - JSON 解码异常种类多
        raise SimioBridgeError(
            f"Simio 回传不是合法 JSON：{type(exc).__name__}: {exc}", error_code="INVALID_SIMIO_PAYLOAD"
        ) from exc
    if not isinstance(payload, dict):
        raise SimioBridgeError("Simio 回传根节点必须是 JSON 对象。", error_code="INVALID_SIMIO_PAYLOAD")

    issues: list[dict[str, str]] = []
    warnings: list[str] = []
    meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
    source_run_id = str(payload.get("sourceRunId") or meta.get("sourceRunId") or "") or None
    model_version = str(payload.get("modelVersion") or meta.get("modelVersion") or "") or None
    source_timestamp = str(payload.get("sourceTimestamp") or meta.get("sourceTimestamp") or "") or None

    des_sim = _assemble_des_sim(case, scenario, payload.get("desSim"), issues)
    if des_sim is not None:
        for item in validate_view(des_sim, "des_sim", case.anchors, root_path="views/des_sim.json"):
            issues.append(item.to_dict())

    dynamic_metrics = _extract_dynamic_metrics(payload, issues, warnings)

    current_hashes = compute_input_hashes(case.case_dir, scenario.scenario_dir)
    returned_hashes = payload.get("inputHashes")
    source_hashes: dict[str, str] = {}
    if isinstance(returned_hashes, dict):
        for key, label in (("anchorSha256", "主锚点"), ("layout2dViewSha256", "平面布局视图")):
            value = returned_hashes.get(key)
            if value is None:
                continue
            source_hashes[key] = str(value)
            if str(value) != str(current_hashes.get(key)):
                warnings.append(
                    f"SOURCE_HASH_MISMATCH：回传绑定的{label}指纹与当前情景不一致，"
                    "仿真结果可能对应旧版本数据，建议重新导出 Simio 包后再回传。"
                )

    # 阶段 5A–6A 审计 P1-02：simio_runs 绑定指纹必须记录「回传来源指纹」，
    # 绝不能用当前新布局哈希覆写洗白（旧布局 A 的仿真包提交给新布局 B 时必须持续判定过期）。
    bound_hashes: dict[str, str] = {}
    missing_source_labels: list[str] = []
    for key, label in (("anchorSha256", "主锚点"), ("layout2dViewSha256", "平面布局视图")):
        source_value = source_hashes.get(key)
        if source_value is not None:
            bound_hashes[key] = source_value
        else:
            bound_hashes[key] = str(current_hashes.get(key))
            missing_source_labels.append(label)
    has_source_hash_mismatch = any(
        source_hashes.get(key) is not None
        and source_hashes[key] != str(current_hashes.get(key))
        for key in ("anchorSha256", "layout2dViewSha256")
    )
    if not source_hashes:
        warnings.append("回传包未含来源指纹，按当前布局绑定。")
    elif missing_source_labels:
        warnings.append("回传包缺少" + "、".join(missing_source_labels) + "来源指纹，已按当前布局绑定。")

    before = sensitivity.congestion(case, scenario)
    after: dict[str, Any] | None = None
    if des_sim is not None and not issues:
        temp_scenario = ScenarioPackage(
            scenario_id=scenario.scenario_id,
            scenario_dir=scenario.scenario_dir,
            meta=scenario.meta,
            views={**scenario.views, "des_sim": des_sim},
            view_paths=dict(scenario.view_paths),
        )
        after = sensitivity.congestion(case, temp_scenario)

    result: dict[str, Any] = {
        "caseId": case.case_id,
        "scenarioId": scenario.scenario_id,
        "dryRun": bool(dry_run),
        "valid": not issues,
        "issues": issues,
        "warnings": warnings,
        "desSim": des_sim,
        "dynamicMetrics": dynamic_metrics,
        "sourceRunId": source_run_id,
        "modelVersion": model_version,
        "sourceTimestamp": source_timestamp,
        "congestionPreview": {"before": _congestion_brief(before), "after": _congestion_brief(after)},
        "inputHashes": current_hashes,
        "sourceInputHashes": source_hashes or None,
        "importedAtHashes": current_hashes,
        "hasSourceHashMismatch": has_source_hash_mismatch,
        "persisted": False,
        "runId": None,
    }

    if issues:
        if dry_run:
            return result
        raise SimioBridgeError(
            "Simio 回传未通过契约校验，已拒绝写回：" + "；".join(item["message"] for item in issues[:5]),
            error_code="SIMIO_VALIDATION_FAILED",
        )

    if dry_run:
        return result

    if is_read_only:
        raise SimioBridgeError(
            "只读基准情景不允许写入 Simio 仿真校准结果。", error_code="FORBIDDEN_READONLY_BENCHMARK"
        )

    views_dir = Path(scenario.scenario_dir) / "views"
    des_sim_path = views_dir / "des_sim.json"
    # 阶段 5A–6A 审计 P1-03：写盘前保留原文件字节，SQLite 落库失败时回滚磁盘
    previous_bytes: bytes | None = des_sim_path.read_bytes() if des_sim_path.exists() else None
    _write_json_atomic(des_sim_path, des_sim)

    stored_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    digest = sha256_bytes(
        "|".join(
            [
                case.case_id,
                scenario.scenario_id,
                str(bound_hashes.get("anchorSha256")),
                str(bound_hashes.get("layout2dViewSha256")),
                str(source_run_id or ""),
                str(model_version or ""),
                str(source_timestamp or ""),
            ]
        ).encode("utf-8")
    )[:12]
    run_id = f"simio-{stored_at[:10].replace('-', '')}-{digest}"

    if store is not None:
        try:
            store.save_simio_run(
                {
                    "runId": run_id,
                    "caseId": case.case_id,
                    "scenarioId": scenario.scenario_id,
                    "sourceRunId": source_run_id,
                    "modelVersion": model_version,
                    "sourceTimestamp": source_timestamp,
                    "anchorSha256": bound_hashes.get("anchorSha256"),
                    "layoutSha256": bound_hashes.get("layout2dViewSha256"),
                    "payload": {
                        "desSim": des_sim,
                        "dynamicMetrics": dynamic_metrics,
                        "sourceRunId": source_run_id,
                        "modelVersion": model_version,
                        "sourceTimestamp": source_timestamp,
                        "sourceInputHashes": source_hashes or None,
                        "importedAtHashes": current_hashes,
                        "hasSourceHashMismatch": has_source_hash_mismatch,
                        "warnings": warnings,
                    },
                    "storedAt": stored_at,
                }
            )
        except Exception:
            # 跨存储失败回滚：磁盘与 SQLite 保持一致后再把原异常抛出
            if previous_bytes is None:
                des_sim_path.unlink(missing_ok=True)
            else:
                _write_bytes_atomic(des_sim_path, previous_bytes)
            raise

    result["persisted"] = True
    result["runId"] = run_id
    result["inputHashes"] = compute_input_hashes(case.case_dir, scenario.scenario_dir)
    return result


__all__ = [
    "DES_SIM_FIELDS",
    "DES_SIM_SCHEMA_VERSION",
    "DYNAMIC_MAP_METRICS",
    "DYNAMIC_SCALAR_METRICS",
    "EXCEL_SHEETS",
    "MAX_SIMIO_FILE_BYTES",
    "SimioBridgeError",
    "build_simio_package",
    "export_simio_excel_bytes",
    "import_simio_results",
]
