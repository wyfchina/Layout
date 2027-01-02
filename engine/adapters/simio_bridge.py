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
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from openpyxl import Workbook

from engine.contracts import compute_input_hashes, sha256_bytes, validate_view
from engine.parsers.case_loader import CasePackage, ScenarioPackage
from engine.solvers import geometry as geo
from engine.solvers import metric_policy as mp
from engine.solvers import metrics as mx
from engine.solvers import routing as rt
from engine.solvers import sensitivity
from engine.solvers.evaluator import (
    ENGINE_VERSION,
    _resolve_port_point,
    evaluate_scenario,
    resolve_effective_config,
)
from engine.solvers.realistic_logistics import evaluate_realistic_logistics

#: 回传文件大小上限（5 MB）
MAX_SIMIO_FILE_BYTES = 5 * 1024 * 1024
#: 生效校准侧车（情景根目录，非视图域）：记录**来源实际声明**的指纹与来源运行标识
CALIBRATION_SIDECAR_FILENAME = "simio_calibration.json"
#: 写入待完成锁（情景根目录）：替换 ``views/des_sim.json`` 前先持久化，成功或完整回滚后删除；
#: 重启后只要存在该锁，即说明上次写入未完成或恢复失败，必须阻断校准使用（规格 9）。
CALIBRATION_PENDING_FILENAME = "simio_calibration.pending.json"
#: 阻断回传的独立留档目录（情景根目录下；只读保留原始回传，绝不进入生效视图）
SIMIO_RETURNS_DIRNAME = "simio_returns"
#: 无侧车记录的历史 ``views/des_sim.json``：无声明可核验，按「无校准记录」保留原行为
CALIBRATION_UNRECORDED = "unrecorded"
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
#: 导入校准值中**依赖核验**的字段（阶段 7A-1 第三次复审规格 5）：
#: 导出 / 派生时若记录未通过核验，这些字段不得作为有效输入进入导出包。
CALIBRATION_DEPENDENT_DES_SIM_FIELDS: tuple[str, ...] = (
    "peakFactor",
    "shiftCalendar",
    "aisleCapacities",
    "equipmentReliability",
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


#: 严格前置快照哨兵：**仅当确认文件确实不存在**（FileNotFoundError）时使用；
#: 任何其他 OSError（读失败）必须立即中止本次写入，绝不与「原先不存在」混记为 None
#: （阶段 7A-1 第六次复审补验 2：否则回滚会删除原本有效的阻断标记或旧视图）。
_FILE_ABSENT = object()


def _json_bytes(payload: Any) -> bytes:
    """统一的 JSON 序列化字节生成（UTF-8 + 缩进 2，不做平台换行转换）。

    写入、摘要与回滚共用同一实现，保证「序列化结果」与「磁盘字节」逐位一致，
    侧车 ``desSimSha256`` 可由序列化结果直接推出，无需写后再回读。
    """
    return json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")


def _write_json_atomic(path: Path, payload: Any) -> None:
    """原子写 JSON（先写同目录 ``.tmp`` 再 ``os.replace``），避免半截文件。

    统一按 UTF-8 + ``\\n`` 直接写**字节**（不做平台换行转换），保证「序列化结果」与
    「磁盘字节」在任何平台完全一致：摘要（如侧车 ``desSimSha256``）可由序列化结果直接
    推出，无需写后再回读；生效视图也继续走本函数，保留既有故障注入点（``_write_json_atomic``）。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(_json_bytes(payload))
    os.replace(tmp, path)


def _write_bytes_atomic(path: Path, data: bytes) -> None:
    """原子写原始字节（先写同目录 ``.tmp`` 再 ``os.replace``），用于跨存储失败回滚。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def calibration_pending_path(scenario: ScenarioPackage) -> Path:
    """待完成写入锁路径（与侧车同属情景根目录）。"""
    return Path(scenario.scenario_dir) / CALIBRATION_PENDING_FILENAME


def copy_scenario_calibration_artifacts(src_dir: Path | str, dst_dir: Path | str) -> list[str]:
    """克隆 / 采纳情景时复制「校准侧车 + pending 锁」（阶段 7A-1 第六次复审维护建议 5）。

    ``web/api/routers/scenarios.py``（克隆）与 ``web/api/routers/optimize.py``（采纳）共用本实现，
    保证「派生情景必须连同阻断状态一起继承」的口径唯一；缺失文件静默跳过，
    返回实际复制的文件名列表。
    """
    src_root = Path(src_dir)
    dst_root = Path(dst_dir)
    copied: list[str] = []
    for name in (CALIBRATION_SIDECAR_FILENAME, CALIBRATION_PENDING_FILENAME):
        src_file = src_root / name
        if not src_file.exists():
            continue
        dst_root.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src_file, dst_root / name)
        copied.append(name)
    return copied


def _block_unrestorable_calibration(
    des_sim_path: Path, sidecar_path: Path, pending_path: Path | None = None
) -> None:
    """写入失败且原状态**无法恢复**时的阻断兜底（阶段 7A-1 第四次复审规格 9）。

    恢复不了就必须持续阻断使用（含重启后）：
    1. 先尝试删除残留生效视图 ``views/des_sim.json``；
    2. 尝试写入「未声明任何指纹」且 ``restoreFailed=True`` 的阻断侧车；
    3. **严禁**在 ``des_sim.json`` 仍存在时删除侧车（否则会被误判为合法手工视图 unrecorded）；
    4. 若 ``pending_path`` 存在，保持在磁盘上，确保任何情况下重启后仍阻断。
    """
    view_removed = False
    try:
        des_sim_path.unlink(missing_ok=True)
        view_removed = not des_sim_path.exists()
    except OSError:
        view_removed = not des_sim_path.exists()
    try:
        _write_json_atomic(
            sidecar_path,
            {
                "schemaVersion": "1.0",
                "calibrationStatus": CALIBRATION_UNVERIFIED,
                "restoreFailed": True,
                "declaredKeys": [],
                "declaredHashes": {},
                "note": "上一次校准写入失败且原状态无法恢复：该情景的校准不得作为有效输入使用。",
            },
        )
    except OSError:
        # 只有在确认生效视图已删除时才可移除旧侧车；若视图仍残留在磁盘，严禁删除侧车。
        if view_removed:
            try:
                sidecar_path.unlink(missing_ok=True)
            except OSError:
                pass
    if pending_path is not None and not pending_path.exists():
        try:
            _write_json_atomic(
                pending_path,
                {
                    "schemaVersion": "1.0",
                    "status": "restore_failed",
                    "note": "上一次校准写入失败且原状态无法恢复，已锁定阻断使用。",
                },
            )
        except OSError:
            pass


@dataclass(frozen=True)
class _CalibrationWritePlan:
    """一次 Simio 校准逻辑更新的写入计划（普通导入与显式恢复**共用**同一提交 / 恢复实现）。

    阶段 7A-1 第五次复审规范 5：两条路径原先各自维护写入、提交与失败处理，实测出现相同故障，
    现统一为同一段一致性代码，各自只保留业务语义（``run_row`` / 留档内容不同）。
    """

    des_sim_path: Path
    sidecar_path: Path
    pending_path: Path
    archive_path: Path | None = None
    pending_payload: dict[str, Any] | None = None
    view_payload: dict[str, Any] | None = None
    view_bytes: bytes | None = None
    sidecar_payload: dict[str, Any] | None = None
    archive_payload: dict[str, Any] | None = None
    run_row: dict[str, Any] | None = None
    touched_active_view: bool = False


def _commit_calibration_write(plan: _CalibrationWritePlan, *, store: Any | None) -> None:
    """统一的写入 / 提交 / 失败恢复（阶段 7A-1 第五次复审规范 5、规格 7 与规格 8）。

    - **严格前置快照守卫**（第六次复审补验 2）：在触碰任何磁盘文件或 SQLite **之前**，
      对全部目标路径执行只读快照采集；仅 ``FileNotFoundError`` 记为 :data:`_FILE_ABSENT`，
      任何其他 ``OSError``（如旧阻断锁 / 旧 ``des_sim.json`` 读失败）立即中止并抛
      ``SIMIO_SNAPSHOT_READ_FAILED``——零写盘、零删文件、原状态 100% 保留；
    - **提交点**：数据库记录落库且 pending 锁清理成功，才算本次逻辑更新完成；
    - **任一步失败**：磁盘（生效视图 / 核验侧车 / 阻断留档 / **pending 锁**）恢复**完整旧状态**，
      并撤销本次已提交的数据库行——失败操作不得占用成功重试记录；
    - **无法恢复或无法撤销**：持续阻断（保留 pending 锁 + 阻断侧车），直至成功重验。
    """
    previous: list[tuple[Path, Any]] = []
    targets: list[Path] = []
    if plan.view_bytes is not None or plan.view_payload is not None:
        targets.append(plan.des_sim_path)
    if plan.sidecar_payload is not None:
        targets.append(plan.sidecar_path)
    if plan.archive_payload is not None and plan.archive_path is not None:
        targets.append(plan.archive_path)
    if plan.pending_payload is not None:
        targets.append(plan.pending_path)
    for path in targets:
        # 快照读取必须**直接**发生在本函数内（保持既有故障注入点按调用方帧判定），
        # 且只在确认文件不存在时记 _FILE_ABSENT；读失败一律原地中止，绝不写盘或删文件。
        try:
            previous.append((path, path.read_bytes()))
        except FileNotFoundError:
            previous.append((path, _FILE_ABSENT))
        except OSError as exc:
            raise SimioBridgeError(
                f"Simio 校准写入前无法读取旧文件快照（{path.name}：{exc}）："
                "已中止本次写入，原状态（生效视图 / 侧车 / 阻断锁 / 留档）保持不变，请稍后重试。",
                error_code="SIMIO_SNAPSHOT_READ_FAILED",
            ) from exc

    def _restore_all() -> list[str]:
        failures: list[str] = []
        for path, prev in previous:
            try:
                if prev is _FILE_ABSENT:
                    path.unlink(missing_ok=True)
                else:
                    _write_bytes_atomic(path, prev)
            except Exception as restore_exc:  # noqa: BLE001 - 恢复失败必须显式阻断
                failures.append(f"{path.name}: {restore_exc}")
        return failures

    db_committed = False
    try:
        if plan.pending_payload is not None:
            _write_json_atomic(plan.pending_path, plan.pending_payload)
        if plan.archive_payload is not None and plan.archive_path is not None:
            _write_json_atomic(plan.archive_path, plan.archive_payload)
        if plan.view_payload is not None:
            # 生效视图沿用 ``_write_json_atomic``（既有故障注入点），字节与 ``view_bytes`` 一致
            _write_json_atomic(plan.des_sim_path, plan.view_payload)
        elif plan.view_bytes is not None:
            _write_bytes_atomic(plan.des_sim_path, plan.view_bytes)
        if plan.sidecar_payload is not None:
            _write_json_atomic(plan.sidecar_path, plan.sidecar_payload)
        if plan.run_row is not None and store is not None:
            store.save_simio_run(plan.run_row)
            db_committed = True
        if plan.touched_active_view:
            # 提交点：清理 pending 锁失败即视为本次逻辑更新未完成，必须整体回滚
            plan.pending_path.unlink(missing_ok=True)
    except Exception as exc:
        failures = _restore_all()
        if db_committed and plan.run_row is not None and store is not None:
            try:
                store.delete_simio_run(str(plan.run_row["runId"]))
            except Exception as undo_exc:  # noqa: BLE001 - 撤销失败同样必须阻断
                failures.append(f"simio_runs: {undo_exc}")
        if failures:
            _block_unrestorable_calibration(plan.des_sim_path, plan.sidecar_path, plan.pending_path)
            raise SimioBridgeError(
                "Simio 校准写入失败且原状态无法恢复（"
                + "；".join(failures)
                + "）：已阻断该情景的校准使用，请人工核对后重新导入。",
                error_code="SIMIO_STATE_RESTORE_FAILED",
            ) from exc
        raise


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

    computed_flows, _aggregates, _warnings, _applied, _errors = mx.compute_flow_states_detailed(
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
    flow_scope: str | None,
    allowed_types: set[str],
) -> tuple[list[dict[str, Any]], int]:
    """搬运需求行：只输出生效物理来源的流线；主观关系（SU）恒不产生物理需求行。

    返回 ``(需求行, 被排除的主观流线数)``。
    """
    result = evaluate_scenario(
        case, scenario, subjective_mode=subjective_mode, flow_scope=flow_scope
    )
    realistic_by_flow: dict[str, dict[str, Any]] = {}
    if include_realistic:
        realistic = evaluate_realistic_logistics(
            case,
            scenario,
            load_factor=load_factor,
            empty_return_ratio=empty_return_ratio,
            subjective_mode=subjective_mode,
            flow_scope=flow_scope,
        )
        realistic_by_flow = {str(row["flowId"]): row for row in realistic["flows"]}

    rows: list[dict[str, Any]] = []
    excluded_subjective = 0
    for fe in result.flows:
        if fe.flow_type == "subjective_opinion":
            excluded_subjective += 1
            continue
        if fe.flow_type not in allowed_types:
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
    return rows, excluded_subjective


def _equipment_rows(
    case: CasePackage,
    scenario: ScenarioPackage,
    *,
    des_sim: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """设备与可靠度行；``des_sim`` 显式传入时以其为准（导出侧用于排除未核验的导入值）。"""
    raw = scenario.view("des_sim") if des_sim is None else des_sim
    des_sim = raw or {}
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
    flow_scope: str | None = None,
) -> dict[str, Any]:
    """生成 Simio 标准导出 JSON 包（纯内存，零写盘）。

    阶段 7A-1：Simio 导出属「需确定来源的动作」，统一调用
    ``resolve_effective_logistics_sources(..., require_resolved_physical=True)``；
    PR/FT 未定时抛 ``AMBIGUOUS_PR_FT_OVERLAP``（接口层转 422）。搬运需求行与计划聚合、
    真实物流使用同一来源选择；纯主观（SU）案例不产生任何物理需求行。
    """
    config = resolve_effective_config(
        case,
        scenario,
        subjective_mode=subjective_mode,
        flow_scope=flow_scope,
        require_resolved_physical=True,
        require_complete_conversion=True,
    )
    sources = config["sources"]
    allowed_types = set(sources.active_physical_flow_types)
    demands, excluded_subjective = _demand_rows(
        case,
        scenario,
        include_realistic=include_realistic,
        load_factor=load_factor,
        empty_return_ratio=empty_return_ratio,
        subjective_mode=subjective_mode,
        flow_scope=flow_scope,
        allowed_types=allowed_types,
    )

    layout = scenario.layout
    aisle_graph = layout.get("aisleGraph", {}) or {}

    # 阶段 7A-1 第四次复审规格 8：导出与核验必须共用本次导出包**实际**的生效配置摘要
    # （含 subjective_mode），变更主观模式时旧校准必须立即判定过期并排除峰值系数等字段。
    export_hashes = compute_input_hashes(
        case.case_dir,
        scenario.scenario_dir,
        effective_config_sha256=config["effectiveConfigSha256"],
    )
    calibration = des_sim_calibration_state(
        case,
        scenario,
        flow_scope=flow_scope,
        subjective_mode=subjective_mode,
        current_hashes=export_hashes,
    )
    raw_des_sim = scenario.view("des_sim")
    export_warnings: list[str] = []
    if raw_des_sim is not None and calibration["isBlocked"]:
        des_sim_config: dict[str, Any] | None = _exclude_unverified_calibration(raw_des_sim)
        export_warnings.append(
            "Simio 校准记录未通过核验（"
            + str(calibration["verificationStatus"])
            + "）："
            + "；".join(str(reason) for reason in calibration["reasons"])
            + "。导出包已排除其峰值系数、班次日历、通道容量与设备可靠度，不得作为有效校准输入。"
        )
    else:
        des_sim_config = raw_des_sim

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
        "policyVersion": mp.POLICY_VERSION,
        "logisticsScope": {
            "resolvedScope": sources.resolved_scope,
            "activePhysicalFlowTypes": list(sources.active_physical_flow_types),
            "activeSources": dict(sources.active_sources),
            "isLegacyReplay": sources.is_legacy_replay,
            "requestedScopes": dict(sources.requested_scopes),
        },
        "excludedSubjectiveFlowCount": excluded_subjective,
        "inputHashes": compute_input_hashes(
            case.case_dir,
            scenario.scenario_dir,
            effective_config_sha256=config["effectiveConfigSha256"],
        ),
        "stations": _station_rows(case, scenario),
        "aisleGraph": {
            "nodes": copy.deepcopy(aisle_graph.get("nodes", []) or []),
            "edges": copy.deepcopy(aisle_graph.get("edges", []) or []),
        },
        "distanceMatrix": _distance_matrix(case, scenario, subjective_mode=subjective_mode),
        "demands": demands,
        "equipment": _equipment_rows(case, scenario, des_sim=des_sim_config),
        "desSimConfig": des_sim_config,
        "calibration": {
            "verificationStatus": calibration["verificationStatus"],
            "isBlocked": bool(calibration["isBlocked"]),
            "reasons": list(calibration["reasons"]),
            "runId": calibration.get("runId"),
            "sourceRunId": calibration.get("sourceRunId"),
        },
        "calibrationStatus": calibration["verificationStatus"],
        "warnings": export_warnings,
    }


def _exclude_unverified_calibration(des_sim: Mapping[str, Any]) -> dict[str, Any]:
    """排除**不能证明有效**的导入校准值（阶段 7A-1 第三次复审规格 5）。"""
    return {
        key: value
        for key, value in dict(des_sim).items()
        if key not in CALIBRATION_DEPENDENT_DES_SIM_FIELDS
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
    scope = package.get("logisticsScope") or {}
    project.append(["口径策略版本", package.get("policyVersion")])
    project.append(["生效物流统计口径", scope.get("resolvedScope")])
    project.append(["是否历史兼容复现", "是" if scope.get("isLegacyReplay") else "否"])
    project.append(["已排除的主观流线数", package.get("excludedSubjectiveFlowCount")])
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
    flow_scope: str | None = None,
    subjective_mode: str | None = None,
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

    # 阶段 7A-1：当前指纹含生效配置摘要与需求覆盖摘要（展示态解析失败时置空 → 未核验）
    try:
        current_config = resolve_effective_config(
            case, scenario, flow_scope=flow_scope, subjective_mode=subjective_mode
        )
        current_config_sha256: str | None = current_config["effectiveConfigSha256"]
        current_resolved_scope: str | None = current_config["sources"].resolved_scope
    except mp.MetricPolicyError:
        current_config_sha256 = None
        current_resolved_scope = None
    current_hashes = compute_input_hashes(
        case.case_dir, scenario.scenario_dir, effective_config_sha256=current_config_sha256
    )
    returned_hashes = payload.get("inputHashes")
    # 阶段 7A-1：区分「回传包未声明该指纹」（历史包 → 未核验）与「声明为 null / 空串」
    # （缺省语义：需求覆盖为「无覆盖」属合法状态；生效配置为 null 表示无法解析 → 未核验）。
    present_keys: set[str] = set(returned_hashes) if isinstance(returned_hashes, dict) else set()
    source_hashes: dict[str, str | None] = {}
    bound_key_labels: tuple[tuple[str, str], ...] = (
        ("anchorSha256", "主锚点"),
        ("layout2dViewSha256", "平面布局视图"),
        ("effectiveConfigSha256", "生效配置"),
        ("demandOverrideSha256", "需求覆盖"),
    )

    def _norm(value: Any) -> str | None:
        """null 与空串同缺省语义；其余按字符串比较（避免 ``str(None) == "None"``）。"""
        if value is None:
            return None
        text = str(value)
        return None if text == "" else text

    def _conflicts(key: str) -> bool:
        """仅在「已声明且可比」时判冲突。

        - 生效配置声明为 null：无法核验（未核验），**不算冲突**；
        - 需求覆盖声明为 null（无覆盖）而当前有覆盖：冲突；
        - 其余声明值与当前不一致：冲突。
        """
        if key not in present_keys:
            return False
        declared = source_hashes.get(key)
        current_value = _norm(current_hashes.get(key))
        if declared is None:
            return key == "demandOverrideSha256" and current_value is not None
        return declared != current_value

    for key, label in bound_key_labels:
        if key not in present_keys:
            continue
        source_hashes[key] = _norm(returned_hashes.get(key))
        if _conflicts(key):
            warnings.append(
                f"SOURCE_HASH_MISMATCH：回传绑定的{label}指纹与当前情景不一致，"
                "仿真结果可能对应旧版本数据，建议重新导出 Simio 包后再回传。"
            )

    # 阶段 5A–6A 审计 P1-02：simio_runs 绑定指纹必须记录「回传来源指纹」，
    # 绝不能用当前新布局哈希覆写洗白（旧布局 A 的仿真包提交给新布局 B 时必须持续判定过期）。
    # 阶段 7A-1 返修：**未声明的指纹一律不回填当前值**（回填会把当前配置写成历史校准），
    # 只记录「声明了哪些键」，由统一核验判定未核验 / 过期。
    declared_keys = [key for key, _label in bound_key_labels if key in present_keys]
    bound_hashes: dict[str, str | None] = {
        key: source_hashes.get(key) for key, _label in bound_key_labels if key in present_keys
    }
    missing_source_labels = [label for key, label in bound_key_labels if key not in present_keys]
    calibration_state = evaluate_calibration_state(
        declared=bound_hashes, declared_keys=declared_keys, current_hashes=current_hashes
    )
    has_source_hash_mismatch = bool(calibration_state["isStale"])
    has_unverified_config = bool(calibration_state["hasUnverifiedConfig"])
    if not present_keys:
        warnings.append("回传包未含来源指纹：记录仅只读保留，不得作为当前有效校准结果。")
    elif missing_source_labels:
        warnings.append(
            "回传包缺少" + "、".join(missing_source_labels) + "来源指纹：记录仅只读保留，不得作为当前有效校准结果。"
        )
    if has_unverified_config:
        warnings.append(
            "历史配置未核验：回传包缺少生效配置或需求覆盖指纹，该记录可查看但不得作为当前有效校准结果。"
        )
    for reason in calibration_state["reasons"]:
        warnings.append(f"CALIBRATION_{calibration_state['verificationStatus'].upper()}：{reason}")

    # 阶段 7A-1 第四次复审规格 13 & 重试契约：核验上下文指纹覆盖原始字节、来源声明与
    # **当前核验上下文**（当前指纹 / 当前生效口径 / 核验结论）。
    # - 相同字节 + 相同上下文的普通重试（含跨日、A→B→A）→ 命中原记录，不改原记录/归档/生效版本；
    # - 相同字节但不同口径或核验上下文（如先 PR 后 FT）→ 生成独立 runId 分别留痕，绝不覆写。
    # 阶段 7A-1 第五次复审规格 9：试算与提交必须**先**以相同上下文只读判断是否重复，
    # 再生成预览——预览不得先于查重，否则会声称「会生效」而实际不切换生效版本。
    content_digest = sha256_bytes(raw)[:16]
    verification_fingerprint = sha256_bytes(
        json.dumps(
            {
                "caseId": case.case_id,
                "scenarioId": scenario.scenario_id,
                "contentDigest": content_digest,
                "boundHashes": bound_hashes,
                "declaredKeys": declared_keys,
                "sourceRunId": source_run_id,
                "modelVersion": model_version,
                "sourceTimestamp": source_timestamp,
                "currentHashes": {
                    key: current_hashes.get(key) for key, _label in CALIBRATION_BOUND_KEY_LABELS
                },
                "currentResolvedScope": current_resolved_scope,
                "calibrationStatus": calibration_state["verificationStatus"],
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    )
    active_sidecar_now = read_calibration_sidecar(scenario)
    active_run_id_now = active_sidecar_now.get("runId") if active_sidecar_now else None
    existing: dict[str, Any] | None = None
    if store is not None and hasattr(store, "find_simio_run_by_fingerprint"):
        existing = store.find_simio_run_by_fingerprint(
            case.case_id, scenario.scenario_id, verification_fingerprint
        )

    before = sensitivity.congestion(
        case, scenario, flow_scope=flow_scope, subjective_mode=subjective_mode
    )
    after: dict[str, Any] | None = None
    hypothetical_after: dict[str, Any] | None = None
    effective_will_apply = bool(des_sim is not None and not issues and not calibration_state["isBlocked"])
    if des_sim is not None and not issues:
        temp_scenario = ScenarioPackage(
            scenario_id=scenario.scenario_id,
            scenario_dir=scenario.scenario_dir,
            meta=scenario.meta,
            views={**scenario.views, "des_sim": des_sim},
            view_paths=dict(scenario.view_paths),
        )
        # 假设生效结果（仅供 ``hypotheticalAfter`` 展示）：阻断记录按「若通过核验」推演
        hypothetical_after = sensitivity.congestion(
            case,
            temp_scenario,
            flow_scope=flow_scope,
            subjective_mode=subjective_mode,
            calibration_override=(
                calibration_state
                if not calibration_state["isBlocked"]
                else {
                    **calibration_state,
                    "verificationStatus": CALIBRATION_VERIFIED,
                    "isBlocked": False,
                    "isStale": False,
                    "hasUnverifiedConfig": False,
                }
            ),
        )
        if existing is not None:
            # 普通重试不切换生效版本：after 必须等于当前实际拥堵，effectiveWillApply=false
            after = before
            effective_will_apply = False
        elif not calibration_state["isBlocked"]:
            # 阶段 7A-1 第四次复审规格 14：预览必须模拟本次提交后的**实际生效核验状态**，
            # 使 dryRun 预览、提交返回与重载重算三者一致（不再误读磁盘旧侧车）。
            after = hypothetical_after
        else:
            # 不会生效的回传：after 反映实际生效结果（与 before 一致），另附 hypotheticalAfter
            after = before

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
        "congestionPreview": {
            "before": _congestion_brief(before),
            "after": _congestion_brief(after),
            "hypotheticalAfter": _congestion_brief(hypothetical_after),
            "effectiveWillApply": effective_will_apply,
        },
        "policyVersion": mp.POLICY_VERSION,
        "inputHashes": current_hashes,
        "sourceInputHashes": source_hashes or None,
        "importedAtHashes": current_hashes,
        "boundHashes": bound_hashes,
        "boundHashKeysDeclared": declared_keys,
        "hasSourceHashMismatch": has_source_hash_mismatch,
        "hasUnverifiedConfig": has_unverified_config,
        "calibrationStatus": calibration_state["verificationStatus"],
        "calibrationIsBlocked": calibration_state["isBlocked"],
        "calibrationReasons": calibration_state["reasons"],
        "activeViewWritten": False,
        "archivedReturnPath": None,
        "persisted": False,
        "runId": None,
        "isDuplicateRetry": False,
        "isCurrentlyActive": False,
        "activeRunId": None,
        "originalCalibrationStatus": calibration_state["verificationStatus"],
    }

    def _fill_duplicate(existing_row: dict[str, Any]) -> dict[str, Any]:
        """普通重试命中既有记录：只读回填，零写盘、不改原接收时间与生效版本。

        阶段 7A-1 第六次复审补验 3：历史核验结果与**当前实际生效状态**必须分别返回——
        历史字段（编号 / 首次接收时间 / 原核验状态）保持不变；当前实时生效字段一律取自
        :func:`des_sim_calibration_state`（唯一活跃态真相源），绝不只凭侧车编号相等就声称
        「正在生效」（视图被篡改 / 缺失 / 存在待清理锁时必须如实反映阻断）。
        """
        existing_payload = existing_row.get("payload") or {}
        orig_status = str(
            existing_payload.get("calibrationStatus") or calibration_state["verificationStatus"]
        )
        live_state = des_sim_calibration_state(
            case, scenario, flow_scope=flow_scope, subjective_mode=subjective_mode
        )
        result["persisted"] = True
        result["runId"] = existing_row["runId"]
        result["storedAt"] = existing_row["storedAt"]
        result["isDuplicateRetry"] = True
        result["activeViewWritten"] = False
        result["archivedReturnPath"] = existing_payload.get("archivedReturnPath")
        # 历史核验结果（保持不变）
        result["calibrationStatus"] = orig_status
        result["originalCalibrationStatus"] = orig_status
        # 当前实时生效状态（唯一真相源；试算与正式重试同样适用）
        result["calibrationIsBlocked"] = bool(live_state["isBlocked"])
        result["currentCalibrationStatus"] = live_state["verificationStatus"]
        result["currentCalibrationReasons"] = list(live_state["reasons"])
        result["activeRunId"] = live_state.get("runId") if not live_state["isBlocked"] else None
        result["isCurrentlyActive"] = bool(
            (not live_state["isBlocked"])
            and live_state["verificationStatus"] == CALIBRATION_VERIFIED
            and live_state.get("runId") == existing_row["runId"]
        )
        result["inputHashes"] = compute_input_hashes(
            case.case_dir, scenario.scenario_dir, effective_config_sha256=current_config_sha256
        )
        return result

    if issues:
        if dry_run:
            return result
        raise SimioBridgeError(
            "Simio 回传未通过契约校验，已拒绝写回：" + "；".join(item["message"] for item in issues[:5]),
            error_code="SIMIO_VALIDATION_FAILED",
        )

    if existing is not None:
        # 阶段 7A-1 第五次复审规格 9：试算与提交共用同一查重结论，重复回传不切换生效版本
        return _fill_duplicate(existing)

    if dry_run:
        return result

    if is_read_only:
        raise SimioBridgeError(
            "只读基准情景不允许写入 Simio 仿真校准结果。", error_code="FORBIDDEN_READONLY_BENCHMARK"
        )

    stored_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    digest = verification_fingerprint[:12]
    run_id = f"simio-{stored_at[:10].replace('-', '')}-{digest}"
    if store is not None and hasattr(store, "get_simio_run"):
        suffix = 2
        base_run_id = run_id
        while True:
            hit = store.get_simio_run(run_id)
            if hit is None:
                break
            hit_fp = str((hit.get("payload") or {}).get("verificationFingerprint") or "")
            if hit_fp == verification_fingerprint:
                break
            run_id = f"{base_run_id}-{suffix}"
            suffix += 1

    views_dir = Path(scenario.scenario_dir) / "views"
    des_sim_path = views_dir / "des_sim.json"
    sidecar_path = calibration_sidecar_path(scenario)
    pending_path = calibration_pending_path(scenario)
    archive_path = Path(scenario.scenario_dir) / SIMIO_RETURNS_DIRNAME / f"{run_id}.json"
    # 阶段 5A–6A 审计 P1-03 / 第四次复审规格 9：生效视图、核验侧车、阻断留档与 SQLite 记录
    # 视为一次逻辑更新；替换生效视图前先持久化 pending 锁，成功或完整回滚后才清理。
    # 阶段 7A-1 第六次复审补验 2：读取旧生效视图同样严格——只有确认文件不存在才记 None，
    # 任何其他读失败立即中止（此时尚未写盘 / 入库，原状态 100% 保留）。
    try:
        previous_view_bytes: bytes | None = des_sim_path.read_bytes()
    except FileNotFoundError:
        previous_view_bytes = None
    except OSError as exc:
        raise SimioBridgeError(
            f"Simio 校准写入前无法读取旧生效视图快照（{des_sim_path.name}：{exc}）："
            "已中止本次写入，原状态保持不变，请稍后重试。",
            error_code="SIMIO_SNAPSHOT_READ_FAILED",
        ) from exc
    touched_active_view = not bool(calibration_state["isBlocked"])

    archive_payload: dict[str, Any] | None = None
    pending_payload: dict[str, Any] | None = None
    view_payload: dict[str, Any] | None = None
    view_bytes: bytes | None = None
    sidecar_payload: dict[str, Any] | None = None
    if calibration_state["isBlocked"]:
        # 阻断记录（缺项 / 冲突）**绝不写入生效视图与生效校准侧车**，原始回传独立留档。
        archive_payload = {
            "runId": run_id,
            "storedAt": stored_at,
            "caseId": case.case_id,
            "scenarioId": scenario.scenario_id,
            "verificationFingerprint": verification_fingerprint,
            "calibrationStatus": calibration_state["verificationStatus"],
            "calibrationReasons": calibration_state["reasons"],
            "declaredKeys": declared_keys,
            "declaredHashes": bound_hashes,
            "sourceInputHashes": source_hashes or None,
            "importedAtHashes": current_hashes,
            "rawPayload": payload,
            "warnings": warnings,
        }
        result["activeViewWritten"] = False
        result["archivedReturnPath"] = str(archive_path)
    else:
        view_payload = des_sim
        view_bytes = _json_bytes(des_sim)
        des_sim_sha256 = sha256_bytes(view_bytes)
        pending_payload = {
            "schemaVersion": "1.0",
            "status": "pending",
            "runId": run_id,
            "startedAt": stored_at,
            "targetDesSimSha256": des_sim_sha256,
            "previousDesSimSha256": (
                sha256_bytes(previous_view_bytes) if previous_view_bytes is not None else None
            ),
        }
        sidecar_payload = {
            "schemaVersion": "1.0",
            "runId": run_id,
            "storedAt": stored_at,
            "verificationFingerprint": verification_fingerprint,
            "desSimSha256": des_sim_sha256,
            "sourceRunId": source_run_id,
            "modelVersion": model_version,
            "sourceTimestamp": source_timestamp,
            "declaredKeys": declared_keys,
            "declaredHashes": bound_hashes,
            "flowScope": flow_scope,
            "resolvedScope": current_resolved_scope,
            "subjectiveMode": subjective_mode,
            "importedAtHashes": current_hashes,
            "calibrationStatus": calibration_state["verificationStatus"],
            "policyVersion": mp.POLICY_VERSION,
        }
        result["activeViewWritten"] = True
        result["archivedReturnPath"] = None

    run_row: dict[str, Any] | None = None
    if store is not None:
        run_row = {
            "runId": run_id,
            "caseId": case.case_id,
            "scenarioId": scenario.scenario_id,
            "sourceRunId": source_run_id,
            "modelVersion": model_version,
            "sourceTimestamp": source_timestamp,
            "anchorSha256": bound_hashes.get("anchorSha256"),
            "layoutSha256": bound_hashes.get("layout2dViewSha256"),
            "effectiveConfigSha256": bound_hashes.get("effectiveConfigSha256"),
            "demandOverrideSha256": bound_hashes.get("demandOverrideSha256"),
            "payload": {
                "desSim": des_sim,
                "dynamicMetrics": dynamic_metrics,
                "sourceRunId": source_run_id,
                "modelVersion": model_version,
                "sourceTimestamp": source_timestamp,
                "sourceInputHashes": source_hashes or None,
                "importedAtHashes": current_hashes,
                "boundHashes": bound_hashes,
                "boundHashKeysDeclared": declared_keys,
                "hasSourceHashMismatch": has_source_hash_mismatch,
                "hasUnverifiedConfig": has_unverified_config,
                "calibrationStatus": calibration_state["verificationStatus"],
                "calibrationReasons": calibration_state["reasons"],
                "activeViewWritten": bool(result["activeViewWritten"]),
                "archivedReturnPath": result["archivedReturnPath"],
                "verificationFingerprint": verification_fingerprint,
                "resolvedScope": current_resolved_scope,
                "subjectiveMode": subjective_mode,
                "policyVersion": mp.POLICY_VERSION,
                "warnings": warnings,
            },
            "storedAt": stored_at,
        }

    _commit_calibration_write(
        _CalibrationWritePlan(
            des_sim_path=des_sim_path,
            sidecar_path=sidecar_path,
            pending_path=pending_path,
            archive_path=archive_path,
            pending_payload=pending_payload,
            view_payload=view_payload,
            view_bytes=view_bytes,
            sidecar_payload=sidecar_payload,
            archive_payload=archive_payload,
            run_row=run_row,
            touched_active_view=touched_active_view,
        ),
        store=store,
    )

    result["persisted"] = True
    result["runId"] = run_id
    result["storedAt"] = stored_at
    result["activeRunId"] = run_id if result["activeViewWritten"] else active_run_id_now
    result["isCurrentlyActive"] = bool(result["activeViewWritten"])
    result["inputHashes"] = compute_input_hashes(
        case.case_dir, scenario.scenario_dir, effective_config_sha256=current_config_sha256
    )
    return result


#: 校准绑定指纹与中文标签（导入 / 展示 / 实际使用共用同一核验）
CALIBRATION_BOUND_KEY_LABELS: tuple[tuple[str, str], ...] = (
    ("anchorSha256", "主锚点"),
    ("layout2dViewSha256", "平面布局视图"),
    ("effectiveConfigSha256", "生效配置"),
    ("demandOverrideSha256", "需求覆盖"),
)

#: 核验状态
CALIBRATION_VERIFIED = "verified"
CALIBRATION_STALE = "stale"
CALIBRATION_UNVERIFIED = "unverified"


def evaluate_calibration_state(
    *,
    declared: Mapping[str, Any] | None,
    declared_keys: Sequence[str] | None,
    current_hashes: Mapping[str, Any],
) -> dict[str, Any]:
    """**唯一**的 Simio 校准核验实现（导入、展示与实际使用共用）。

    区分三种声明状态：

    - **未声明**（键不在 ``declared_keys``）→ 证据缺失，``unverified``（只读保留，不得作为当前有效校准）；
    - **声明为 null**：``demandOverrideSha256`` 表示「无需求覆盖」（当前也无覆盖即通过；当前有覆盖即冲突）；
      其余指纹声明为 null 表示无法核验 → ``unverified``；
    - **声明具体摘要**：与当前不一致即**已知依赖冲突** → ``stale``（优先于未核验）。

    返回 ``{"verificationStatus", "isStale", "hasUnverifiedConfig", "isBlocked", "reasons",
    "declaredKeys", "missingKeys"}``；``isBlocked`` 供旧客户端按阻断处理。
    """
    declared_map = dict(declared or {})
    keys = [str(key) for key in (declared_keys if declared_keys is not None else declared_map)]
    conflicts: list[str] = []
    unverified: list[str] = []
    missing: list[str] = []

    def _norm(value: Any) -> str | None:
        if value is None:
            return None
        text = str(value)
        return None if text == "" else text

    for key, label in CALIBRATION_BOUND_KEY_LABELS:
        current_value = _norm(current_hashes.get(key))
        if key not in keys:
            missing.append(key)
            unverified.append(f"回传包未声明{label}指纹，无法核验。")
            continue
        declared_value = _norm(declared_map.get(key))
        if declared_value is None:
            if key == "demandOverrideSha256":
                if current_value is None:
                    continue  # 声明无覆盖且当前无覆盖：合法状态
                conflicts.append(f"{label}声明为「无覆盖」，但当前情景存在需求覆盖。")
            else:
                unverified.append(f"{label}指纹声明为 null，无法核验。")
            continue
        if declared_value != current_value:
            conflicts.append(f"{label}指纹与当前情景不一致。")

    if conflicts:
        status = CALIBRATION_STALE
    elif unverified:
        status = CALIBRATION_UNVERIFIED
    else:
        status = CALIBRATION_VERIFIED
    return {
        "verificationStatus": status,
        "isStale": bool(conflicts),
        "hasUnverifiedConfig": bool(unverified),
        "isBlocked": status != CALIBRATION_VERIFIED,
        "reasons": conflicts + unverified,
        "declaredKeys": keys,
        "missingKeys": missing,
    }


def calibration_sidecar_path(scenario: ScenarioPackage) -> Path:
    """生效校准侧车路径（与 ``views/des_sim.json`` 同属一个情景）。"""
    return Path(scenario.scenario_dir) / CALIBRATION_SIDECAR_FILENAME


def read_calibration_sidecar(scenario: ScenarioPackage) -> dict[str, Any] | None:
    """读取生效校准侧车；不存在或不可解析时返回 ``None``（视为无校准记录）。"""
    path = calibration_sidecar_path(scenario)
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def current_calibration_hashes(
    case: CasePackage,
    scenario: ScenarioPackage,
    *,
    flow_scope: str | None = None,
    subjective_mode: str | None = None,
) -> dict[str, Any]:
    """当前情景的校准绑定指纹（**不含排名指标选择**；包含 ``subjective_mode``）。"""
    try:
        config = resolve_effective_config(
            case, scenario, flow_scope=flow_scope, subjective_mode=subjective_mode
        )
        config_sha256: str | None = config["effectiveConfigSha256"]
    except mp.MetricPolicyError:
        config_sha256 = None
    return compute_input_hashes(
        case.case_dir, scenario.scenario_dir, effective_config_sha256=config_sha256
    )


def des_sim_calibration_state(
    case: CasePackage,
    scenario: ScenarioPackage,
    *,
    flow_scope: str | None = None,
    subjective_mode: str | None = None,
    current_hashes: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """**计算前**核验情景当前 ``views/des_sim.json`` 是否可作为有效校准参与计算。

    - 存在未完成写入锁（``simio_calibration.pending.json``）→ 立即阻断（规格 9）；
    - 无侧车记录且无写入锁（历史视图 / 内存注入视图）→ ``unrecorded``：保留既有行为；
    - 有侧车记录 → 核对 ``desSimSha256``（若记录）及来源实际声明的指纹：缺项（未核验）、
      冲突或后续失效（过期）一律 ``isBlocked=True``。
    """
    pending_path = calibration_pending_path(scenario)
    if pending_path.exists():
        return {
            "verificationStatus": CALIBRATION_UNVERIFIED,
            "isStale": False,
            "hasUnverifiedConfig": True,
            "isBlocked": True,
            "reasons": ["上次 Simio 校准写入未完成或恢复失败，已持续阻断使用，请人工核对后重新导入。"],
            "declaredKeys": [],
            "missingKeys": [key for key, _label in CALIBRATION_BOUND_KEY_LABELS],
            "source": "pending_lock",
            "sourceRunId": None,
            "runId": None,
        }
    sidecar = read_calibration_sidecar(scenario)
    if sidecar is None:
        if calibration_sidecar_path(scenario).exists():
            # 侧车存在但不可解析：无法证明其声明的依赖 → 必须阻断（不得按「无记录」沿用旧行为）
            return {
                "verificationStatus": CALIBRATION_UNVERIFIED,
                "isStale": False,
                "hasUnverifiedConfig": True,
                "isBlocked": True,
                "reasons": ["生效校准侧车存在但无法解析，无法核验其声明的依赖。"],
                "declaredKeys": [],
                "missingKeys": [key for key, _label in CALIBRATION_BOUND_KEY_LABELS],
                "source": "calibration_sidecar",
                "sourceRunId": None,
                "runId": None,
            }
        return {
            "verificationStatus": CALIBRATION_UNRECORDED,
            "isStale": False,
            "hasUnverifiedConfig": False,
            "isBlocked": False,
            "reasons": [],
            "declaredKeys": [],
            "missingKeys": [],
            "source": "unrecorded_view",
            "sourceRunId": None,
            "runId": None,
        }
    des_sim_path = Path(scenario.scenario_dir) / "views" / "des_sim.json"
    expected_view_sha = sidecar.get("desSimSha256")
    # 阶段 7A-1 第六次复审补验 4：侧车已登记生效视图摘要（或已核验）但视图文件缺失时，
    # 必须立即标为无法核验并阻断使用——否则会按「无视图」静默回退，丢失已核验校准。
    # 无侧车且无 pending 锁的合法手工 views/des_sim.json 仍走 CALIBRATION_UNRECORDED（不受影响）。
    if not des_sim_path.exists() and (
        expected_view_sha or sidecar.get("calibrationStatus") == CALIBRATION_VERIFIED
    ):
        return {
            "verificationStatus": CALIBRATION_UNVERIFIED,
            "isStale": False,
            "hasUnverifiedConfig": True,
            "isBlocked": True,
            "reasons": ["校准侧车已登记生效视图摘要，但 views/des_sim.json 缺失，无法核验并已阻断使用"],
            "declaredKeys": list(sidecar.get("declaredKeys") or []),
            "missingKeys": [],
            "source": "calibration_sidecar",
            "sourceRunId": sidecar.get("sourceRunId"),
            "runId": sidecar.get("runId"),
        }
    if expected_view_sha and des_sim_path.exists():
        try:
            actual_view_sha = sha256_bytes(des_sim_path.read_bytes())
        except OSError:
            actual_view_sha = None
        if actual_view_sha != str(expected_view_sha):
            return {
                "verificationStatus": CALIBRATION_UNVERIFIED,
                "isStale": False,
                "hasUnverifiedConfig": True,
                "isBlocked": True,
                "reasons": ["当前 views/des_sim.json 内容摘要与核验侧车不一致（疑似残留或被修改），已阻断使用。"],
                "declaredKeys": list(sidecar.get("declaredKeys") or []),
                "missingKeys": [],
                "source": "calibration_sidecar",
                "sourceRunId": sidecar.get("sourceRunId"),
                "runId": sidecar.get("runId"),
            }
    declared = sidecar.get("declaredHashes") or {}
    declared_keys = sidecar.get("declaredKeys") or []
    recorded_scope = sidecar.get("flowScope")
    recorded_resolved = sidecar.get("resolvedScope")

    reasons: list[str] = []
    if recorded_resolved:
        try:
            current_resolved = resolve_effective_config(
                case, scenario, flow_scope=flow_scope, subjective_mode=subjective_mode
            )["sources"].resolved_scope
        except mp.MetricPolicyError:
            current_resolved = None
        if current_resolved != recorded_resolved:
            reasons.append(
                "校准记录绑定的物流统计口径（"
                + str(recorded_resolved)
                + "）与当前口径（"
                + str(current_resolved)
                + "）不一致。"
            )

    # 阶段 7A-1 第五次复审规格 5：省略主观模式时必须按**案例默认**解析，不得继承历史回传的模式
    # （否则拥堵 / 比较 / 导出会对同一份记录给出不同结论）；口径形式仍按记录导入时的来源复算。
    hashes = (
        dict(current_hashes)
        if current_hashes is not None
        else current_calibration_hashes(
            case, scenario, flow_scope=recorded_scope, subjective_mode=subjective_mode
        )
    )
    state = evaluate_calibration_state(
        declared=declared, declared_keys=declared_keys, current_hashes=hashes
    )
    if reasons:
        state = dict(state)
        state["verificationStatus"] = CALIBRATION_STALE
        state["isStale"] = True
        state["isBlocked"] = True
        state["reasons"] = reasons + list(state["reasons"])
    state["source"] = "calibration_sidecar"
    state["sourceRunId"] = sidecar.get("sourceRunId")
    state["runId"] = sidecar.get("runId")
    return state


def declared_from_stored_run(row: Mapping[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """从 ``simio_runs`` 记录还原「回传包声明了哪些指纹、声明值是什么」。

    绝不回填当前值：历史记录缺键即视为**未声明**（未核验），避免把当前配置写成历史校准。
    """
    payload = row.get("payload") or {}
    bound = payload.get("boundHashes") if isinstance(payload.get("boundHashes"), dict) else {}
    declared: dict[str, Any] = {}
    declared_keys: list[str] = []
    recorded = payload.get("boundHashKeysDeclared")
    if isinstance(recorded, list):
        for key in recorded:
            name = str(key)
            declared_keys.append(name)
            if name == "anchorSha256":
                declared[name] = row.get("anchorSha256")
            elif name == "layout2dViewSha256":
                declared[name] = row.get("layoutSha256")
            else:
                declared[name] = bound.get(name)
        return declared, declared_keys

    # 历史记录（无 ``boundHashKeysDeclared``）：**只按来源实际声明**还原，
    # 绝不依据旧版补填的 ``boundHashes`` / 行内列把未声明的指纹当成已声明
    # （否则「原始仅声明锚点与布局」的记录会被误判为已核验）。
    source_declared = payload.get("sourceInputHashes")
    if isinstance(source_declared, dict) and source_declared:
        for key, label in CALIBRATION_BOUND_KEY_LABELS:
            if key in source_declared:
                declared_keys.append(key)
                declared[key] = source_declared.get(key)
        return declared, declared_keys

    declared_keys = ["anchorSha256", "layout2dViewSha256"]
    declared["anchorSha256"] = row.get("anchorSha256")
    declared["layout2dViewSha256"] = row.get("layoutSha256")
    return declared, declared_keys


def calibration_state_for_run(row: Mapping[str, Any], current_hashes: Mapping[str, Any]) -> dict[str, Any]:
    """按统一核验判定一条已入库 Simio 记录相对当前情景的状态。"""
    declared, declared_keys = declared_from_stored_run(row)
    return evaluate_calibration_state(
        declared=declared, declared_keys=declared_keys, current_hashes=current_hashes
    )


def restore_simio_run(
    case: CasePackage,
    scenario: ScenarioPackage,
    run_id: str,
    *,
    store: Any,
    flow_scope: str | None = None,
    subjective_mode: str | None = None,
    is_read_only: bool = False,
) -> dict[str, Any]:
    """显式恢复历史 Simio 核验版本（按当前依赖重验通过才切换，并独立留痕）。"""
    if is_read_only:
        raise SimioBridgeError(
            "只读基准情景不允许恢复 Simio 仿真校准结果。",
            error_code="FORBIDDEN_READONLY_BENCHMARK",
        )
    source_row = store.get_simio_run(run_id)
    if source_row is None or source_row["caseId"] != case.case_id or source_row["scenarioId"] != scenario.scenario_id:
        raise SimioBridgeError(
            f"未找到可恢复的历史 Simio 核验记录：{run_id}", error_code="SIMIO_RUN_NOT_FOUND"
        )
    source_payload = source_row.get("payload") or {}
    des_sim = source_payload.get("desSim")
    if not isinstance(des_sim, dict):
        raise SimioBridgeError(
            f"历史记录 {run_id} 缺少有效的 desSim 载荷，无法恢复。", error_code="INVALID_SIMIO_PAYLOAD"
        )
    current_config = resolve_effective_config(
        case, scenario, flow_scope=flow_scope, subjective_mode=subjective_mode
    )
    current_hashes = compute_input_hashes(
        case.case_dir,
        scenario.scenario_dir,
        effective_config_sha256=current_config["effectiveConfigSha256"],
    )
    state = calibration_state_for_run(source_row, current_hashes)
    if state["isBlocked"]:
        raise SimioBridgeError(
            f"历史记录 {run_id} 在当前依赖下未通过核验（{state['verificationStatus']}），拒绝恢复："
            + "；".join(state["reasons"]),
            error_code="SIMIO_RESTORE_VERIFICATION_FAILED",
        )

    stored_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    declared, declared_keys = declared_from_stored_run(source_row)
    des_sim_bytes = _json_bytes(des_sim)
    des_sim_sha256 = sha256_bytes(des_sim_bytes)
    restore_fp = sha256_bytes(
        json.dumps(
            {
                "action": "restore",
                "restoredFromRunId": run_id,
                "caseId": case.case_id,
                "scenarioId": scenario.scenario_id,
                "desSimSha256": des_sim_sha256,
                "currentHashes": {
                    key: current_hashes.get(key) for key, _label in CALIBRATION_BOUND_KEY_LABELS
                },
                "storedAt": stored_at,
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    )
    # 阶段 7A-1 第五次复审规格 10：秒级时间不得参与恢复编号唯一性——每次**实际切换**生成
    # 独立事件编号，并记录单调事件序号供回读先后顺序；普通上传的幂等行为保持不变。
    existing_rows = (
        store.list_simio_runs(case.case_id, scenario.scenario_id)
        if hasattr(store, "list_simio_runs")
        else []
    )
    event_seq = (
        max(
            (int((row.get("payload") or {}).get("eventSeq") or 0) for row in existing_rows),
            default=0,
        )
        + 1
    )
    base_run_id = f"simio-{stored_at[:10].replace('-', '')}-r{restore_fp[:11]}"
    new_run_id = f"{base_run_id}-e{event_seq}"
    if hasattr(store, "get_simio_run"):
        suffix = 2
        while store.get_simio_run(new_run_id) is not None:
            new_run_id = f"{base_run_id}-e{event_seq}-{suffix}"
            suffix += 1
    views_dir = Path(scenario.scenario_dir) / "views"
    des_sim_path = views_dir / "des_sim.json"
    sidecar_path = calibration_sidecar_path(scenario)
    pending_path = calibration_pending_path(scenario)

    _commit_calibration_write(
        _CalibrationWritePlan(
            des_sim_path=des_sim_path,
            sidecar_path=sidecar_path,
            pending_path=pending_path,
            pending_payload={
                "schemaVersion": "1.0",
                "status": "pending",
                "runId": new_run_id,
                "restoredFromRunId": run_id,
                "startedAt": stored_at,
                "targetDesSimSha256": des_sim_sha256,
            },
            view_payload=des_sim,
            view_bytes=des_sim_bytes,
            sidecar_payload={
                "schemaVersion": "1.0",
                "runId": new_run_id,
                "restoredFromRunId": run_id,
                "storedAt": stored_at,
                "verificationFingerprint": restore_fp,
                "desSimSha256": des_sim_sha256,
                "sourceRunId": source_row.get("sourceRunId"),
                "modelVersion": source_row.get("modelVersion"),
                "sourceTimestamp": source_row.get("sourceTimestamp"),
                "declaredKeys": declared_keys,
                "declaredHashes": declared,
                "flowScope": flow_scope,
                "resolvedScope": current_config["sources"].resolved_scope,
                "subjectiveMode": subjective_mode,
                "importedAtHashes": current_hashes,
                "calibrationStatus": CALIBRATION_VERIFIED,
                "policyVersion": mp.POLICY_VERSION,
            },
            run_row={
                "runId": new_run_id,
                "caseId": case.case_id,
                "scenarioId": scenario.scenario_id,
                "sourceRunId": source_row.get("sourceRunId"),
                "modelVersion": source_row.get("modelVersion"),
                "sourceTimestamp": source_row.get("sourceTimestamp"),
                "anchorSha256": declared.get("anchorSha256"),
                "layoutSha256": declared.get("layout2dViewSha256"),
                "effectiveConfigSha256": declared.get("effectiveConfigSha256"),
                "demandOverrideSha256": declared.get("demandOverrideSha256"),
                "payload": {
                    **source_payload,
                    "isRestore": True,
                    "restoredFromRunId": run_id,
                    "eventSeq": event_seq,
                    "verificationFingerprint": restore_fp,
                    "importedAtHashes": current_hashes,
                    "calibrationStatus": CALIBRATION_VERIFIED,
                    "calibrationReasons": [],
                    "activeViewWritten": True,
                    "resolvedScope": current_config["sources"].resolved_scope,
                    "subjectiveMode": subjective_mode,
                    "policyVersion": mp.POLICY_VERSION,
                },
                "storedAt": stored_at,
            },
            touched_active_view=True,
        ),
        store=store,
    )

    return {
        "runId": new_run_id,
        "restoredFromRunId": run_id,
        "isRestore": True,
        "eventSeq": event_seq,
        "activeViewWritten": True,
        "calibrationStatus": CALIBRATION_VERIFIED,
        "storedAt": stored_at,
        "inputHashes": current_hashes,
    }


__all__ = [
    "CALIBRATION_BOUND_KEY_LABELS",
    "CALIBRATION_PENDING_FILENAME",
    "CALIBRATION_STALE",
    "CALIBRATION_UNVERIFIED",
    "CALIBRATION_VERIFIED",
    "calibration_pending_path",
    "calibration_state_for_run",
    "declared_from_stored_run",
    "evaluate_calibration_state",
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
    "restore_simio_run",
]
