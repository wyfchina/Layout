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
        width, height = 18 * factor, 7 * factor
        _poly(
            msp,
            "LAYOUT-TITLEBLOCK",
            [(x0, y0), (x0 + width, y0), (x0 + width, y0 + height), (x0, y0 + height)],
        )
        receipt = getattr(result, "receipt", {}) or {}
        metrics = receipt.get("metrics", {})
        auth = scenario.meta.get("authorityStatus", "candidate_not_approved")
        auth_text = {
            "approved": "已批准",
            "field_verified": "现场已核实",
            "candidate_not_approved": "候选未批准",
        }.get(auth, "候选未批准")
        tvd = metrics.get("tvdActualPr")
        tvd_text = f"{float(tvd):,.2f} m/日" if isinstance(tvd, (int, float)) else "未生成"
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
        lines = [
            str(case.case_meta.get("caseName", case.case_id)),
            str(scenario.meta.get("scenarioName", scenario.scenario_id)),
            f"权威状态：{auth_text}",
            f"治理门控：{gate_text}",
            f"回执号：{receipt.get('receiptId', '未生成')}",
            f"主力工艺实际总距：{tvd_text}",
            f"硬约束/预警/不可达：{hs}/{ws}/{unreachable}",
            f"图种：{preset_label}，单位：1 DXF 单位 = 1 {unit_label} ({export_unit})",
            f"导出时间：{exported_at or datetime.now().astimezone().isoformat(timespec='seconds')}",
        ]
        for i, line in enumerate(lines):
            _text(
                msp,
                "LAYOUT-TITLEBLOCK",
                line,
                (x0 + 0.5 * factor, y0 + (height - (i + 1) * 0.7 * factor)),
                factor * 0.1,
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
