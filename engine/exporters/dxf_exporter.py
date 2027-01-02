"""分层 DXF 工程导出器。

DXF 是可选依赖。所有坐标均来自现有 layout_2d 视图和 geometry 纯函数，
导出器不改变案例文件或数据库。
"""

from __future__ import annotations

import math
import re
from datetime import datetime
from typing import Any, Iterable

from engine.parsers.dxf_importer import ENGINE_GUIDANCE, _import_ezdxf
from engine.solvers import geometry as geo
from engine.solvers import metric_policy as mp

STANDARD_LAYERS = (
    "LAYOUT-BUILDING",
    "LAYOUT-OBSTACLE",
    "LAYOUT-AISLE",
    "LAYOUT-EQUIPMENT",
    "LAYOUT-LABEL",
    "LAYOUT-FLOW",
    "LAYOUT-VIOLATION",
    "LAYOUT-OLD",
    "LAYOUT-MOVE",
    "LAYOUT-TITLEBLOCK",
)
#: 物流统计来源（物理范围）→ 中文业务说明（阶段 7A-1 第三次复审规范建议 3：图签不出现技术枚举）
DXF_SCOPE_LABELS = {
    "pr_only": "仅工艺路线（PR）",
    "ft_only": "仅起止趟次（FT）",
    "physical_pr_ft": "工艺路线 + 起止趟次（已确认互不重叠）",
    "legacy_all_sum": "历史兼容全量合计",
    "subjective_only": "仅主观关系（SU，不含物理搬运）",
}
#: 物理聚合口径状态 → 中文业务说明
DXF_AGGREGATE_LABELS = {
    "ok": "完整可用",
    "ambiguous_pr_ft": "待选择物流统计口径（PR 与 FT 未确认互不重叠）",
    "subjective_only": "仅主观关系，不含物理搬运",
    "no_valid_data": "无有效物理数据",
    "incomplete_period_conversion": "周期换算不完整",
    "partial_unreachable": "存在不可达断路流线，口径不完整",
}
#: 独立且默认隐藏的审计图层（存放机器可检索值，默认关闭不污染业务图签）
AUDIT_LAYER = "LAYOUT-AUDIT"
LAYER_STYLE = {
    "LAYOUT-BUILDING": (7, "CONTINUOUS"),
    "LAYOUT-OBSTACLE": (8, "CONTINUOUS"),
    "LAYOUT-AISLE": (4, "DASHED"),
    "LAYOUT-EQUIPMENT": (5, "CONTINUOUS"),
    "LAYOUT-LABEL": (7, "CONTINUOUS"),
    "LAYOUT-FLOW": (3, "CONTINUOUS"),
    "LAYOUT-VIOLATION": (1, "DASHED"),
    "LAYOUT-OLD": (9, "DASHED"),
    "LAYOUT-MOVE": (30, "CONTINUOUS"),
    "LAYOUT-TITLEBLOCK": (7, "CONTINUOUS"),
    AUDIT_LAYER: (8, "CONTINUOUS"),
}
PRESET_LAYERS = {
    "layout": (
        "LAYOUT-BUILDING",
        "LAYOUT-OBSTACLE",
        "LAYOUT-AISLE",
        "LAYOUT-EQUIPMENT",
        "LAYOUT-LABEL",
        "LAYOUT-VIOLATION",
        "LAYOUT-TITLEBLOCK",
    ),
    "flow": (
        "LAYOUT-BUILDING",
        "LAYOUT-OBSTACLE",
        "LAYOUT-AISLE",
        "LAYOUT-EQUIPMENT",
        "LAYOUT-LABEL",
        "LAYOUT-FLOW",
        "LAYOUT-VIOLATION",
        "LAYOUT-TITLEBLOCK",
    ),
    "relocation": (
        "LAYOUT-BUILDING",
        "LAYOUT-OBSTACLE",
        "LAYOUT-AISLE",
        "LAYOUT-EQUIPMENT",
        "LAYOUT-LABEL",
        "LAYOUT-VIOLATION",
        "LAYOUT-OLD",
        "LAYOUT-MOVE",
        "LAYOUT-TITLEBLOCK",
    ),
}


class DxfExportError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 422, details: list[Any] | None = None):
        super().__init__(message)
        self.code, self.message, self.status_code, self.details = code, message, status_code, details or []


def _conflict_candidates_text(conflict_errors: list[dict[str, Any]]) -> str:
    """把换算冲突候选去重渲染为「中文设置名 参数值（倍率）」列表（阶段 7A-1 第六次复审规范 3）。

    供图签正文使用：只出现中文设置名与实际参数值 / 倍率，机器路径值留在 LAYOUT-AUDIT 层。
    """
    seen: list[tuple[str, str, str]] = []
    for item in conflict_errors:
        for cand in item.get("candidates") or []:
            if not isinstance(cand, dict):
                continue
            factor = cand.get("factor")
            factor_text = f"{float(factor):.6g}" if isinstance(factor, (int, float)) else "未知"
            values = cand.get("paramValues") or {}
            params = [str(p) for p in (cand.get("params") or [])] or [str(k) for k in values]
            for key in params:
                label = mp.PERIOD_CONVERSION_KEY_LABELS.get(key, key)
                raw_value = values.get(key) if isinstance(values, dict) else None
                if isinstance(raw_value, (int, float)):
                    value_text = f"{float(raw_value):g}"
                else:
                    value_text = str(raw_value) if raw_value is not None else "未登记"
                entry = (label, value_text, factor_text)
                if entry not in seen:
                    seen.append(entry)
    if not seen:
        return "各折算路径倍率不一致"
    return "、".join(f"{label} {value}（倍率 {factor}）" for label, value, factor in seen)


def _scale(unit: str) -> tuple[float, int]:
    if unit == "mm":
        return 1000.0, 4
    if unit == "m":
        return 1.0, 6
    raise DxfExportError("CONTRACT_VIOLATION", "exportUnit 只能是 mm 或 m。")


def _points(items: Iterable[dict[str, float]], factor: float) -> list[tuple[float, float]]:
    return [(float(p["x"]) * factor, float(p["y"]) * factor) for p in items]


def _layer(doc: Any, name: str) -> None:
    if name not in doc.layers:
        color, ltype = LAYER_STYLE[name]
        doc.layers.add(name=name, color=color, linetype=ltype)


def _poly(msp: Any, layer: str, points: list[tuple[float, float]], closed: bool = True) -> None:
    if len(points) >= 2:
        msp.add_lwpolyline(points, close=closed, dxfattribs={"layer": layer})


def _text(msp: Any, layer: str, text: str, point: tuple[float, float], height: float) -> None:
    msp.add_text(str(text), dxfattribs={"layer": layer, "height": height}).set_placement(point)


def _arrow(msp: Any, layer: str, a: tuple[float, float], b: tuple[float, float], size: float) -> None:
    msp.add_line(a, b, dxfattribs={"layer": layer})
    ang = math.atan2(b[1] - a[1], b[0] - a[0])
    tips = []
    for delta in (math.pi * 0.8, -math.pi * 0.8):
        p = (b[0] + size * math.cos(ang + delta), b[1] + size * math.sin(ang + delta))
        tips.append(p)
    if layer == "LAYOUT-MOVE":
        msp.add_solid([b, *tips], dxfattribs={"layer": layer})
    else:
        for tip in tips:
            msp.add_line(b, tip, dxfattribs={"layer": layer})


def _role_names(anchors: dict[str, Any]) -> dict[str, str]:
    return {str(x["id"]): str(x.get("displayName", x["id"])) for x in anchors.get("manufacturingRoles", [])}


def _flow_points(flow: Any, case: Any, layout: dict[str, Any], factor: float) -> list[tuple[float, float]]:
    by_id = {
        str(n["nodeId"]): (float(n["x"]), float(n["y"]))
        for n in layout.get("aisleGraph", {}).get("nodes", [])
    }
    placements = {str(p["targetRef"]["id"]): p for p in layout.get("placements", [])}
    src = placements.get(str(flow.from_role_id))
    dst = placements.get(str(flow.to_role_id))
    if src is None or dst is None:
        return []
    src_poly, dst_poly = geo.placement_world_polygon(src), geo.placement_world_polygon(dst)
    a = geo.polygon_centroid(src_poly)
    b = geo.polygon_centroid(dst_poly)
    source_id = str(getattr(flow, "flow_id", ""))
    source = next((f for f in case.anchors.get("materialFlowSpecs", []) if str(f.get("id")) == source_id), {})
    src_port = source.get("fromPortId")
    dst_port = source.get("toPortId")
    if src.get("ioPorts"):
        port = next(
            (p for p in src["ioPorts"] if p.get("portId") == src_port),
            next(
                (p for p in src["ioPorts"] if p.get("portType") in {"out", "bidirectional"}),
                src["ioPorts"][0],
            ),
        )
        a = geo.placement_port_world(src, port)
    if dst.get("ioPorts"):
        port = next(
            (p for p in dst["ioPorts"] if p.get("portId") == dst_port),
            next(
                (p for p in dst["ioPorts"] if p.get("portType") in {"in", "bidirectional"}), dst["ioPorts"][0]
            ),
        )
        b = geo.placement_port_world(dst, port)
    routed_nodes = [by_id[n] for n in flow.node_path if n in by_id]
    if routed_nodes:
        # 评估器已验证端口接入段不穿阻断障碍。保留投影节点，避免把实际
        # 避障接入路线误画成端口到通道中心节点的长直线。
        pts = [a, routed_nodes[0], *routed_nodes[1:], b]
    else:
        pts = [a, b]
    return [(x * factor, y * factor) for x, y in pts]


def export_dxf(
    case: Any,
    scenario: Any,
    result: Any,
    *,
    preset: str = "layout",
    export_unit: str = "mm",
    include_layers: list[str] | None = None,
    baseline_scenario: Any | None = None,
    governance: dict[str, Any] | None = None,
    exported_at: str | None = None,
) -> bytes:
    """导出 DXF 字节。``case``/``scenario`` 为 CasePackage/ScenarioPackage。"""
    if preset not in PRESET_LAYERS:
        raise DxfExportError("CONTRACT_VIOLATION", "preset 只能是 layout、flow 或 relocation。")
    factor, insunits = _scale(export_unit)
    allowed = set(STANDARD_LAYERS)
    if include_layers is not None and any(x not in allowed for x in include_layers):
        raise DxfExportError("CONTRACT_VIOLATION", "includeLayers 含有未定义的标准图层。")
    # 固定十层始终在 CAD 图层表内。图种通过实体内容控制展示，白名单请求
    # 则只创建用户明确选中的图层。
    layers = tuple(include_layers) if include_layers is not None else STANDARD_LAYERS
    if preset == "relocation" and baseline_scenario is None:
        baseline_scenario = next(
            (s for s in case.scenarios.values() if s.meta.get("scenarioType") == "baseline"), None
        )
    if preset == "relocation" and baseline_scenario is None:
        raise DxfExportError("BASELINE_REQUIRED", "搬迁图必须提供基线情景。")
    try:
        ezdxf = _import_ezdxf()
    except Exception as exc:
        raise DxfExportError("DXF_ENGINE_UNAVAILABLE", ENGINE_GUIDANCE, 503) from exc
    doc = ezdxf.new("R2010", setup=True)
    doc.header["$INSUNITS"] = insunits
    doc.header["$MEASUREMENT"] = 1
    # ezdxf 默认在每次 new() 时生成 GUID。固定 GUID 后，给定输入和 exported_at
    # 的实体顺序与字节流保持确定，便于审计哈希和回归测试。
    doc.header["$FINGERPRINTGUID"] = "{00000000-0000-0000-0000-000000000005}"
    doc.header["$VERSIONGUID"] = "{00000000-0000-0000-0000-000000000006}"
    for name in layers:
        _layer(doc, name)
    msp = doc.modelspace()
    layout = scenario.layout
    if "LAYOUT-BUILDING" in layers:
        _poly(msp, "LAYOUT-BUILDING", _points(layout.get("floorBoundary", []), factor))
    if "LAYOUT-OBSTACLE" in layers:
        for obs in layout.get("obstacles", []):
            _poly(msp, "LAYOUT-OBSTACLE", _points(obs.get("polygon", []), factor))
    if "LAYOUT-AISLE" in layers:
        nodes = {
            str(n["nodeId"]): (float(n["x"]) * factor, float(n["y"]) * factor)
            for n in layout.get("aisleGraph", {}).get("nodes", [])
        }
        for edge in layout.get("aisleGraph", {}).get("edges", []):
            a, b = nodes.get(str(edge["fromNodeId"])), nodes.get(str(edge["toNodeId"]))
            if a and b:
                msp.add_line(a, b, dxfattribs={"layer": "LAYOUT-AISLE"})
                label = (
                    ("→ " if edge.get("oneWay") else "")
                    + f"净宽 {edge.get('widthM', 0):g} m"
                    + (" / 单行" if edge.get("oneWay") else "")
                )
                _text(
                    msp,
                    "LAYOUT-AISLE",
                    label,
                    ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2),
                    factor * 0.12,
                )
    roles = _role_names(case.anchors)
    if "LAYOUT-EQUIPMENT" in layers or "LAYOUT-LABEL" in layers:
        for p in layout.get("placements", []):
            rid = str(p["targetRef"]["id"])
            polygon = [(x * factor, y * factor) for x, y in geo.placement_world_polygon(p)]
            if "LAYOUT-EQUIPMENT" in layers:
                _poly(msp, "LAYOUT-EQUIPMENT", polygon)
                for port in p.get("ioPorts", []):
                    x, y = geo.placement_port_world(p, port)
                    msp.add_circle(
                        (x * factor, y * factor),
                        0.08 * factor,
                        dxfattribs={"layer": "LAYOUT-EQUIPMENT"},
                    )
            if "LAYOUT-LABEL" in layers:
                c = geo.polygon_centroid(geo.placement_world_polygon(p))
                _text(
                    msp,
                    "LAYOUT-LABEL",
                    roles.get(rid, rid),
                    (c[0] * factor, c[1] * factor),
                    factor * 0.15,
                )
    for flow in result.flows:
        pts = _flow_points(flow, case, layout, factor)
        if preset == "flow" and "LAYOUT-FLOW" in layers:
            if flow.reachable and len(pts) >= 2:
                msp.add_lwpolyline(pts, dxfattribs={"layer": "LAYOUT-FLOW"})
                _arrow(msp, "LAYOUT-FLOW", pts[-2], pts[-1], factor * 0.1)
                mid = pts[len(pts) // 2]
                _text(msp, "LAYOUT-FLOW", f"{flow.intensity:g}", mid, factor * 0.12)
        if not flow.reachable and "LAYOUT-VIOLATION" in layers:
            endpoints = (pts[0], pts[-1]) if len(pts) >= 2 else tuple(pts)
            for x, y in endpoints:
                r = 0.3 * factor
                msp.add_circle((x, y), r, dxfattribs={"layer": "LAYOUT-VIOLATION"})
                msp.add_line((x - r, y - r), (x + r, y + r), dxfattribs={"layer": "LAYOUT-VIOLATION"})
                msp.add_line((x - r, y + r), (x + r, y - r), dxfattribs={"layer": "LAYOUT-VIOLATION"})
            if endpoints:
                _text(msp, "LAYOUT-VIOLATION", "路径不可达", endpoints[0], factor * 0.15)
    if "LAYOUT-VIOLATION" in layers:
        for v in getattr(result, "violations", []):
            roles_v = list(v.affected_roles)
            if v.violation_type == "MIN_DISTANCE_VIOLATION" and len(roles_v) >= 2:
                pos = {
                    str(p["targetRef"]["id"]): geo.polygon_centroid(geo.placement_world_polygon(p))
                    for p in layout.get("placements", [])
                }
                a, b = pos.get(str(roles_v[0].get("id"))), pos.get(str(roles_v[1].get("id")))
                if a and b:
                    msp.add_line(
                        (a[0] * factor, a[1] * factor),
                        (b[0] * factor, b[1] * factor),
                        dxfattribs={"layer": "LAYOUT-VIOLATION"},
                    )
                    _text(
                        msp,
                        "LAYOUT-VIOLATION",
                        f"净距不足 {v.measured_value_m:.2f} m",
                        ((a[0] + b[0]) * factor / 2, (a[1] + b[1]) * factor / 2),
                        factor * 0.1,
                    )
            elif v.violation_type in {"STATION_OVERLAP", "OUT_OF_BOUNDS", "OBSTACLE_COLLISION"}:
                positions = {str(p["targetRef"]["id"]): p for p in layout.get("placements", [])}
                for role_ref in roles_v:
                    placement = positions.get(str(role_ref.get("id")))
                    if placement:
                        _poly(
                            msp,
                            "LAYOUT-VIOLATION",
                            [(x * factor, y * factor) for x, y in geo.placement_world_polygon(placement)],
                        )
    if preset == "relocation" and baseline_scenario is not None:
        old = {str(p["targetRef"]["id"]): p for p in baseline_scenario.layout.get("placements", [])}
        new = {str(p["targetRef"]["id"]): p for p in layout.get("placements", [])}
        for rid, np in new.items():
            op = old.get(rid)
            if op is None:
                continue
            oldpoly = [(x * factor, y * factor) for x, y in geo.placement_world_polygon(op)]
            oc = geo.polygon_centroid(geo.placement_world_polygon(op))
            nc = geo.polygon_centroid(geo.placement_world_polygon(np))
            moved = (
                abs(oc[0] - nc[0]) > 1e-9
                or abs(oc[1] - nc[1]) > 1e-9
                or float(op.get("rotationDeg", 0)) != float(np.get("rotationDeg", 0))
            )
            if moved and "LAYOUT-OLD" in layers:
                _poly(msp, "LAYOUT-OLD", oldpoly)
            if moved and "LAYOUT-MOVE" in layers:
                _arrow(
                    msp,
                    "LAYOUT-MOVE",
                    (oc[0] * factor, oc[1] * factor),
                    (nc[0] * factor, nc[1] * factor),
                    factor * 0.1,
                )
                _text(
                    msp,
                    "LAYOUT-MOVE",
                    f"位移 {math.dist(oc, nc):.2f} m / 旋转 {float(np.get('rotationDeg', 0)) - float(op.get('rotationDeg', 0)):.0f}°",
                    (nc[0] * factor, nc[1] * factor),
                    factor * 0.12,
                )
    if "LAYOUT-TITLEBLOCK" in layers:
        floor = _points(layout.get("floorBoundary", []), factor)
        maxx = max((p[0] for p in floor), default=100.0)
        miny = min((p[1] for p in floor), default=0.0)
        x0, y0 = maxx + 2 * factor, miny
        receipt = getattr(result, "receipt", {}) or {}
        metrics = receipt.get("metrics", {})
        summary = receipt.get("metricSummary") or {}
        availability = summary.get("metricAvailability") or {}
        auth = scenario.meta.get("authorityStatus", "candidate_not_approved")
        auth_text = {
            "approved": "已批准",
            "field_verified": "现场已核实",
            "candidate_not_approved": "候选未批准",
        }.get(auth, "候选未批准")
        gate = (governance or {}).get("gateStatus", "未审查")
        gate_text = {"cleared": "已签认放行", "pending": "待签认", "stale": "已过期"}.get(gate, "未审查")
        hs = sum(1 for v in getattr(result, "violations", []) if v.severity == "hard_gate")
        ws = sum(1 for v in getattr(result, "violations", []) if v.severity == "warning")
        unreachable = len(receipt.get("unreachableFlows", []))
        preset_label = {
            "layout": "当前平面定位图",
            "flow": "物流路径与强度分析图",
            "relocation": "设备搬迁对比图",
        }[preset]
        unit_label = "毫米" if export_unit == "mm" else "米"

        # 阶段 7A-1：单位取自评价周期（禁止固定「米/日」），物理指标按来源分列并标注不可用原因
        period_key = str(
            (receipt.get("configSnapshot") or {}).get("evaluationPeriod")
            or case.case_meta.get("evaluationPeriod")
            or ""
        )
        period_meta = mp.PERIOD_META.get(period_key, {})
        dist_unit = period_meta.get("distanceUnit", "m/周期")

        def _metric_line(label: str, key: str, unit: str) -> str:
            entry = availability.get(key)
            if isinstance(entry, dict) and not entry.get("available", True):
                return f"{label}：不可用（{entry.get('reason') or '口径不可用'}）"
            value = metrics.get(key)
            if isinstance(value, (int, float)):
                return f"{label}：{float(value):,.2f} {unit}"
            return f"{label}：未生成"

        aggregate_status = summary.get("physicalAggregateStatus")
        # 阶段 7A-1 第三次复审规范建议 3：来源 / 周期 / 聚合状态在图签用中文业务说明，
        # 机器值保留在回执与结构化输出中。
        scope_label = DXF_SCOPE_LABELS.get(str(summary.get("resolvedScope") or ""), "未裁决")
        scope_line = (
            f"物流统计口径：{scope_label}"
            f"（策略 {receipt.get('policyVersion') or mp.POLICY_VERSION}）"
        )
        if summary.get("isLegacyReplay"):
            scope_line += "｜历史混加口径，仅供回归复现"
        if summary.get("requiresUserChoice"):
            scope_line += "｜待选择物流统计口径"
        lines = [
            str(case.case_meta.get("caseName", case.case_id)),
            str(scenario.meta.get("scenarioName", scenario.scenario_id)),
            f"权威状态：{auth_text}",
            f"治理门控：{gate_text}",
            f"回执号：{receipt.get('receiptId', '未生成')}",
            f"评价周期：{period_meta.get('name', '未登记')}（{dist_unit}）",
            scope_line,
            _metric_line("工艺路线实际总距 PR", "tvdActualPr", dist_unit),
            _metric_line("起止趟次实际总距 FT", "tvdActualFt", dist_unit),
            _metric_line("主观关系实际总距 SU", "tvdActualSu", "权重·m"),
        ]
        if aggregate_status and aggregate_status != "ok":
            reason = "物理聚合口径不可用"
            for key in ("annualOpex", "handlingHoursByEquipment"):
                entry = availability.get(key)
                if isinstance(entry, dict) and entry.get("reason"):
                    reason = str(entry["reason"])
                    break
            lines.append(
                "物理聚合："
                + DXF_AGGREGATE_LABELS.get(str(aggregate_status), "不可用")
                + f"（{reason}）"
            )
        conflict_errors: list[dict[str, Any]] = []
        missing_errors: list[dict[str, Any]] = []
        missing: list[str] = []
        if summary.get("hasPeriodConversionError"):
            errors = list(summary.get("periodConversionErrors") or [])
            conflict_errors = [
                item
                for item in errors
                if str(item.get("errorCode") or "") == mp.CODE_PERIOD_CONVERSION_CONFLICT
            ]
            missing_errors = [
                item
                for item in errors
                if str(item.get("errorCode") or "") == mp.CODE_PERIOD_CONVERSION_MISSING
            ]
            missing = sorted({str(key) for item in errors for key in (item.get("missingKeys") or [])})
            # 阶段 7A-1 第六次复审规范 3：冲突与缺参**分别独立渲染**（彻底取消 if/else 互吞），
            # 冲突行去重列出中文设置名 + 具体参数值 + 不同倍率，并明确「勿继续补录参数」。
            if conflict_errors:
                lines.append(
                    "周期换算设置冲突："
                    + _conflict_candidates_text(conflict_errors)
                    + "；请先统一周期与年度设置，勿继续补录参数"
                )
            if missing_errors:
                missing_zh = mp.format_missing_period_keys_zh(missing)
                lines.append(
                    "周期换算缺失："
                    + (missing_zh if missing_zh else "存在未换算流线")
                    + "（请在案例设置 → 周期换算参数中补填）"
                )
        lines.extend(
            [
                f"硬约束/预警/不可达：{hs}/{ws}/{unreachable}",
                f"图种：{preset_label}，单位：1 DXF 单位 = 1 {unit_label} ({export_unit})",
                f"导出时间：{exported_at or datetime.now().astimezone().isoformat(timespec='seconds')}",
            ]
        )
        width, height = 24 * factor, (len(lines) + 1) * 0.7 * factor
        _poly(
            msp,
            "LAYOUT-TITLEBLOCK",
            [(x0, y0), (x0 + width, y0), (x0 + width, y0 + height), (x0, y0 + height)],
        )
        for i, line in enumerate(lines):
            _text(
                msp,
                "LAYOUT-TITLEBLOCK",
                line,
                (x0 + 0.5 * factor, y0 + (height - (i + 1) * 0.7 * factor)),
                factor * 0.1,
            )
        # 规范 1：机器可检索值写入独立且默认隐藏的 LAYOUT-AUDIT 图层，不污染可见业务图签
        _layer(doc, AUDIT_LAYER)
        doc.layers.get(AUDIT_LAYER).off()
        audit_lines = [
            "审计明细（机器值）",
            f"resolvedScope={summary.get('resolvedScope') or '未裁决'}",
            f"evaluationPeriod={period_key or '未登记'}",
            f"physicalAggregateStatus={aggregate_status or 'ok'}",
            f"policyVersion={receipt.get('policyVersion') or mp.POLICY_VERSION}",
        ]
        if missing:
            audit_lines.append("missingConversionKeys=" + ",".join(missing))
        if conflict_errors:
            # 阶段 7A-1 第六次复审规范 3：隐藏审计层同步写入冲突路径 / 参数值 / 倍率机器值
            conflict_machine: list[str] = []
            for item in conflict_errors:
                for cand in item.get("candidates") or []:
                    if not isinstance(cand, dict):
                        continue
                    path_text = "/".join(str(p) for p in (cand.get("path") or []))
                    values = cand.get("paramValues") or {}
                    params_text = ",".join(
                        f"{key}={values.get(key)}" for key in (cand.get("params") or [])
                    )
                    conflict_machine.append(f"{path_text}[{params_text}]x{cand.get('factor')}")
            audit_lines.append("periodConversionConflictPaths=" + ";".join(conflict_machine))
        for j, aline in enumerate(audit_lines):
            _text(
                msp,
                AUDIT_LAYER,
                aline,
                (x0 + 0.5 * factor, y0 - (j + 1) * 0.6 * factor),
                factor * 0.08,
            )
    import io

    stream = io.StringIO()
    doc.write(stream, fmt="asc")
    text = stream.getvalue().replace("\r\n", "\n")
    text = re.sub(
        r"(?m)(\$FINGERPRINTGUID\n\s*2\n)\{[^\n]+\}", r"\1{00000000-0000-0000-0000-000000000005}", text
    )
    text = re.sub(r"(?m)(\$VERSIONGUID\n\s*2\n)\{[^\n]+\}", r"\1{00000000-0000-0000-0000-000000000006}", text)
    text = re.sub(r"(?m)(\n  1\n\d+\.\d+\.\d+ @ )[^\n]+", r"\1deterministic-export", text)
    text = re.sub(r"(?m)(\$(?:TDCREATE|TDUPDATE|TDUCREATE|TDUUPDATE)\n\s*40\n)[^\n]+", r"\g<1>2451544.5", text)
    return text.encode("utf-8")
