"""阶段 4C-1 DXF 矢量直读引擎回归测试（``tmp_path`` 全隔离，零项目写入）。

覆盖：可选依赖探测与缺包 503、文件门禁（``.dwg`` / 超限 / 实体上限 / 损坏）、
``$INSUNITS`` 未指定不默认、模式 1 图层清单零写盘、刚体保真变换（平移 + 旋转 90°）、
比例尺核验阻断、十字与 T 字走廊 planar noding 连通性、圆柱正 12 边形、
未闭合障碍拒收与显式 ``wallThicknessM`` 偏置、自交/退化多边形拒收、
圆弧 ``approximate`` / ``reject``、块嵌套 > 3 与缺失 XREF、底图精确两点校准、
非矩形 L 型厂房边界、``dryRun=True`` 零写盘、``dryRun=False`` 落盘未批准草稿且只读基准指纹不变、
既有工位撞新墙只告警、中文图层名 slug 无碰撞、映射复用指纹告警、幂等确定性。
"""

from __future__ import annotations

import hashlib
import io
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from engine.parsers import dxf_importer as dxf_module
from engine.parsers.case_builder import CaseConflictError
from engine.parsers.case_loader import CasePackage, ScenarioPackage, load_case
from engine.parsers.dxf_importer import DxfImportError, import_dxf, probe_dxf
from engine.solvers import geometry as geo

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CASE_ID = "bm_mfg_wh_01"
BENCHMARK_CASE = PROJECT_ROOT / "cases" / "benchmarks" / CASE_ID
SCENARIO_ID = "s01_baseline"
ID_PATTERN = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


def _require_ezdxf() -> Any:
    return pytest.importorskip("ezdxf", reason="本轮 DXF 测试需要 ezdxf>=1.3")


def _dxf_bytes(build: Callable[[Any, Any], None], *, insunits: int | None = 4) -> bytes:
    """用 ezdxf 在内存中生成 DXF（``insunits=None`` 表示 ``$INSUNITS = 0`` 未指定）。"""
    ezdxf = _require_ezdxf()
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 0 if insunits is None else insunits
    build(doc, doc.modelspace())
    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode("utf-8")


def _standard_build(doc: Any, msp: Any) -> None:
    """标准夹具：厂房 40 m × 30 m（mm）、一面墙、一个圆柱、十字 + T 字走廊、工位块与标注。"""
    msp.add_lwpolyline([(0, 0), (40000, 0), (40000, 30000), (0, 30000)], close=True, dxfattribs={"layer": "FLOOR"})
    msp.add_lwpolyline([(5000, 5000), (9000, 5000), (9000, 9000), (5000, 9000)], close=True, dxfattribs={"layer": "WALL"})
    msp.add_circle((30000, 20000), 500, dxfattribs={"layer": "COLUMN"})
    msp.add_line((0, 15000), (40000, 15000), dxfattribs={"layer": "AISLE"})
    msp.add_line((20000, 0), (20000, 30000), dxfattribs={"layer": "AISLE"})
    msp.add_line((10000, 15000), (10000, 25000), dxfattribs={"layer": "AISLE"})
    msp.add_text("CNC-01", dxfattribs={"layer": "LABEL", "insert": (12000, 12000)})
    block = doc.blocks.new(name="STATION_A")
    block.add_circle((0, 0), 100)
    msp.add_blockref("STATION_A", (12000, 12000), dxfattribs={"layer": "STATION"})
    msp.add_line((0, 0), (100, 0), dxfattribs={"layer": "TITLEBLOCK"})


def _mapping(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "unit": "mm",
        "origin": {
            "label": "厂房西南角内墙交点",
            "dxfX": 0.0,
            "dxfY": 0.0,
            "worldX": 0.0,
            "worldY": 0.0,
            "rotationDeg": 0.0,
        },
        "layers": [
            {"layer": "FLOOR", "role": "floor_boundary"},
            {"layer": "WALL", "role": "obstacle", "obstacleType": "wall", "blocksRouting": True},
            {"layer": "COLUMN", "role": "obstacle", "obstacleType": "column", "blocksRouting": True},
            {
                "layer": "AISLE",
                "role": "aisle",
                "widthM": 3.0,
                "allowedModes": ["forklift", "agv"],
                "oneWay": False,
                "costMultiplier": 1.0,
            },
            {"layer": "STATION", "role": "station_hint"},
            {"layer": "LABEL", "role": "label_hint"},
            {"layer": "TITLEBLOCK", "role": "ignore"},
        ],
        "arcPolicy": "approximate",
        "mergePolicy": "replace_mapped",
        "renderFloorplanPng": False,
    }
    base.update(overrides)
    return base


def _codes(result: dict[str, Any]) -> list[str]:
    """汇总问题码（``issues`` 含全部条目；模式 1 只有 ``warnings``）。"""
    items = list(result.get("issues", [])) + list(result.get("warnings", []))
    return [str(item["code"]) for item in items]


def _benchmark_hashes() -> dict[str, str]:
    return {
        path.relative_to(BENCHMARK_CASE).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(BENCHMARK_CASE.rglob("*.json"))
    }


@pytest.fixture()
def case_package() -> CasePackage:
    return load_case(BENCHMARK_CASE)


@pytest.fixture()
def scenario(case_package: CasePackage) -> ScenarioPackage:
    return case_package.scenario(SCENARIO_ID)


@pytest.fixture()
def payload() -> bytes:
    return _dxf_bytes(_standard_build)


# ---------------------------------------------------------------------------
# 可选依赖与能力探测
# ---------------------------------------------------------------------------


def test_probe_reports_missing_package(monkeypatch: pytest.MonkeyPatch, case_package: CasePackage, scenario: ScenarioPackage) -> None:
    def _raise() -> Any:
        raise ImportError("No module named 'ezdxf'")

    monkeypatch.setattr(dxf_module, "_import_ezdxf", _raise)

    assert probe_dxf() == {"available": False, "version": None, "reason": "EZDXF_NOT_INSTALLED"}
    with pytest.raises(DxfImportError) as excinfo:
        import_dxf(case_package, scenario, b"0\nSECTION\n", filename="plant.dxf")
    assert excinfo.value.status_code == 503
    assert excinfo.value.code == "DXF_ENGINE_UNAVAILABLE"


def test_probe_reports_installed_version() -> None:
    probe = probe_dxf()
    assert probe["available"] is True
    assert isinstance(probe["version"], str) and probe["version"]
    assert probe["reason"] is None


# ---------------------------------------------------------------------------
# 文件门禁
# ---------------------------------------------------------------------------


def test_rejects_dwg_with_chinese_guidance(case_package: CasePackage, scenario: ScenarioPackage) -> None:
    with pytest.raises(DxfImportError) as excinfo:
        import_dxf(case_package, scenario, b"AC1032", filename="plant.dwg")
    assert excinfo.value.status_code == 400
    assert excinfo.value.code == "INVALID_FILE"
    assert "另存为" in excinfo.value.message
    assert "DXF" in excinfo.value.message


def test_rejects_other_extensions(case_package: CasePackage, scenario: ScenarioPackage) -> None:
    with pytest.raises(DxfImportError) as excinfo:
        import_dxf(case_package, scenario, b"x", filename="plant.pdf")
    assert excinfo.value.status_code == 400
    assert excinfo.value.code == "INVALID_FILE"


def test_file_too_large(
    monkeypatch: pytest.MonkeyPatch, case_package: CasePackage, scenario: ScenarioPackage, payload: bytes
) -> None:
    monkeypatch.setattr(dxf_module, "MAX_DXF_BYTES", 16)
    with pytest.raises(DxfImportError) as excinfo:
        import_dxf(case_package, scenario, payload, filename="plant.dxf")
    assert excinfo.value.status_code == 413
    assert excinfo.value.code == "FILE_TOO_LARGE"


def test_entity_limit_exceeded(
    monkeypatch: pytest.MonkeyPatch, case_package: CasePackage, scenario: ScenarioPackage, payload: bytes
) -> None:
    monkeypatch.setattr(dxf_module, "MAX_MODELSPACE_ENTITIES", 2)
    with pytest.raises(DxfImportError) as excinfo:
        import_dxf(case_package, scenario, payload, filename="plant.dxf")
    assert excinfo.value.status_code == 422
    assert excinfo.value.code == "ENTITY_LIMIT_EXCEEDED"


def test_corrupt_dxf_is_invalid_file(case_package: CasePackage, scenario: ScenarioPackage) -> None:
    with pytest.raises(DxfImportError) as excinfo:
        import_dxf(case_package, scenario, b"this is not a dxf at all", filename="plant.dxf")
    assert excinfo.value.status_code == 400
    assert excinfo.value.code == "INVALID_FILE"


# ---------------------------------------------------------------------------
# 模式 1：图层清单（严格零写盘）
# ---------------------------------------------------------------------------


def test_layers_mode_reports_stats_and_writes_nothing(
    case_package: CasePackage, scenario: ScenarioPackage, payload: bytes, tmp_path: Path
) -> None:
    result = import_dxf(case_package, scenario, payload, filename="plant.dxf", workspaces_dir=tmp_path / "ws")

    assert result["mode"] == "layers"
    assert result["insunits"] == 4
    assert result["insunitsName"] == "Millimeters"
    assert result["modelspaceEntityCount"] == 9
    stats = {item["layer"]: item for item in result["layerStats"]}
    assert stats["FLOOR"]["entityCount"] == 1
    assert stats["FLOOR"]["closedCount"] == 1
    assert stats["AISLE"]["byType"] == {"LINE": 3}
    assert stats["COLUMN"]["circleCount"] == 1
    assert stats["STATION"]["blockNames"] == ["STATION_A"]
    assert stats["FLOOR"]["bbox"] == [0.0, 0.0, 40000.0, 30000.0]
    assert result["blockHints"][0]["blockName"] == "STATION_A"
    assert not (tmp_path / "ws").exists()


def test_layers_mode_reports_paperspace_entities(
    case_package: CasePackage, scenario: ScenarioPackage
) -> None:
    def build(doc: Any, msp: Any) -> None:
        msp.add_line((0, 0), (1000, 0), dxfattribs={"layer": "FLOOR"})
        layout = doc.layouts.new("A1")
        layout.add_line((0, 0), (100, 0), dxfattribs={"layer": "TITLEBLOCK"})

    result = import_dxf(case_package, scenario, _dxf_bytes(build), filename="plant.dxf")
    assert result["paperspaceEntityCount"] == 1
    stats = {item["layer"]: item for item in result["layerStats"]}
    assert stats["TITLEBLOCK"]["paperspaceEntityCount"] == 1
    assert stats["TITLEBLOCK"]["entityCount"] == 0


def test_insunits_unspecified_never_defaults(case_package: CasePackage, scenario: ScenarioPackage) -> None:
    payload = _dxf_bytes(_standard_build, insunits=None)

    layers = import_dxf(case_package, scenario, payload, filename="plant.dxf")
    assert layers["insunits"] == 0
    assert layers["insunitsName"] == "未指定"
    assert "INSUNITS_UNSPECIFIED" in _codes(layers)

    preview = import_dxf(case_package, scenario, payload, filename="plant.dxf", mapping=_mapping(), dry_run=True)
    assert "INSUNITS_UNSPECIFIED" in _codes(preview)
    # 单位只能来自映射表，缺 unit 时必须报错而不是默认
    broken = _mapping()
    broken.pop("unit")
    invalid = import_dxf(case_package, scenario, payload, filename="plant.dxf", mapping=broken, dry_run=True)
    assert invalid["valid"] is False
    assert "UNIT_REQUIRED" in _codes(invalid)


# ---------------------------------------------------------------------------
# 模式 2：刚体保真变换
# ---------------------------------------------------------------------------


def test_rigid_transform_translation_and_rotation_90(
    case_package: CasePackage, scenario: ScenarioPackage
) -> None:
    def build(_doc: Any, msp: Any) -> None:
        msp.add_lwpolyline([(0, 0), (10000, 0), (10000, 10000), (0, 10000)], close=True, dxfattribs={"layer": "FLOOR"})

    mapping = _mapping(
        origin={"label": "原点", "dxfX": 0.0, "dxfY": 0.0, "worldX": 5.0, "worldY": 5.0, "rotationDeg": 90.0},
        layers=[{"layer": "FLOOR", "role": "floor_boundary"}],
    )
    result = import_dxf(case_package, scenario, _dxf_bytes(build), filename="plant.dxf", mapping=mapping, dry_run=True)

    assert result["valid"] is True
    assert result["scaleFactor"] == 0.001
    boundary = [(point["x"], point["y"]) for point in result["geometryPreview"]["floorBoundary"]]
    assert boundary == [(5.0, 5.0), (5.0, 15.0), (-5.0, 15.0), (-5.0, 5.0)]


def test_scale_check_mismatch_blocks_without_stretching(
    case_package: CasePackage, scenario: ScenarioPackage, payload: bytes
) -> None:
    mapping = _mapping(scaleCheck={"dxfX2": 1000.0, "dxfY2": 0.0, "expectedDistanceM": 2.0})
    result = import_dxf(case_package, scenario, payload, filename="plant.dxf", mapping=mapping, dry_run=True)

    assert result["valid"] is False
    assert "SCALE_CHECK_MISMATCH" in _codes(result)
    # 坐标绝不被拉伸：仍是 1 mm = 0.001 m
    boundary = [(point["x"], point["y"]) for point in result["geometryPreview"]["floorBoundary"]]
    assert boundary == [(0.0, 0.0), (40.0, 0.0), (40.0, 30.0), (0.0, 30.0)]

    ok = _mapping(scaleCheck={"dxfX2": 1000.0, "dxfY2": 0.0, "expectedDistanceM": 1.0})
    passed = import_dxf(case_package, scenario, payload, filename="plant.dxf", mapping=ok, dry_run=True)
    assert "SCALE_CHECK_MISMATCH" not in _codes(passed)


# ---------------------------------------------------------------------------
# 走廊 planar noding
# ---------------------------------------------------------------------------


def test_aisle_noding_cross_and_tee_connectivity(
    case_package: CasePackage, scenario: ScenarioPackage, payload: bytes
) -> None:
    result = import_dxf(case_package, scenario, payload, filename="plant.dxf", mapping=_mapping(), dry_run=True)

    assert result["valid"] is True
    geometry = result["geometryPreview"]
    assert geometry["splitIntersectionCount"] == 2
    assert geometry["nodeCount"] == 7
    assert geometry["edgeCount"] == 6

    graph = _aisle_graph_of(case_package, scenario, payload)
    nodes = {node["nodeId"]: (node["x"], node["y"]) for node in graph["nodes"]}
    assert len(nodes) == 7
    assert (20.0, 15.0) in nodes.values()
    assert (10.0, 15.0) in nodes.values()

    # 连通性：所有节点从任一节点出发均可到达
    adjacency: dict[str, set[str]] = {node_id: set() for node_id in nodes}
    for edge in graph["edges"]:
        adjacency[edge["fromNodeId"]].add(edge["toNodeId"])
        adjacency[edge["toNodeId"]].add(edge["fromNodeId"])
    start = next(iter(nodes))
    seen = {start}
    stack = [start]
    while stack:
        current = stack.pop()
        for neighbour in adjacency[current]:
            if neighbour not in seen:
                seen.add(neighbour)
                stack.append(neighbour)
    assert seen == set(nodes)

    # 路口度数：十字路口 4 条边、T 型路口 3 条边、其余为端点
    degree = {node_id: len(adjacency[node_id]) for node_id in nodes}
    assert sorted(degree.values()) == [1, 1, 1, 1, 1, 3, 4]

    for edge in graph["edges"]:
        expected = geo_point_distance(nodes[edge["fromNodeId"]], nodes[edge["toNodeId"]])
        assert edge["lengthM"] == pytest.approx(expected, abs=1e-6)
        assert edge["widthM"] == 3.0
        assert edge["allowedModes"] == ["forklift", "agv"]
        assert edge["oneWay"] is False
        assert edge["costMultiplier"] == 1.0
    pairs = {
        (min(edge["fromNodeId"], edge["toNodeId"]), max(edge["fromNodeId"], edge["toNodeId"]))
        for edge in graph["edges"]
    }
    assert len(pairs) == len(graph["edges"])


def geo_point_distance(a: tuple[float, float], b: tuple[float, float]) -> float:
    return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5


def _aisle_graph_of(case_package: CasePackage, scenario: ScenarioPackage, payload: bytes) -> dict[str, Any]:
    """复用引擎内部合并结果，取出本次生成的走廊骨架（与落盘布局一致）。"""
    from engine.parsers.dxf_importer import (  # noqa: PLC0415
        _build_aisle_graph,
        _extract_geometry,
        _merge_layout,
        _read_document,
        _scan_document,
        _Transform,
        _validate_mapping,
    )

    doc = _read_document(payload)
    scan = _scan_document(doc)
    parsed, issues = _validate_mapping(_mapping())
    assert parsed is not None and not issues
    transform = _Transform(parsed.scale, parsed.origin)
    extracted = _extract_geometry(scan, parsed, transform, [])
    graph, _events, _stats = _build_aisle_graph(extracted.aisle_segments, [])
    merged = _merge_layout(scenario.layout, extracted, parsed, graph, None)
    return merged["aisleGraph"]


# ---------------------------------------------------------------------------
# 障碍：圆柱、未闭合单线墙、自交与退化
# ---------------------------------------------------------------------------


def test_circle_becomes_regular_12_gon(case_package: CasePackage, scenario: ScenarioPackage) -> None:
    def build(_doc: Any, msp: Any) -> None:
        msp.add_circle((5000, 5000), 500, dxfattribs={"layer": "COLUMN"})

    mapping = _mapping(layers=[{"layer": "COLUMN", "role": "obstacle", "obstacleType": "column", "blocksRouting": True}])
    result = import_dxf(case_package, scenario, _dxf_bytes(build), filename="plant.dxf", mapping=mapping, dry_run=True)

    assert result["valid"] is True
    assert result["geometryPreview"]["circleApproximatedCount"] == 1
    assert "CIRCLE_APPROXIMATED" in _codes(result)
    polygon = _obstacle_polygon(case_package, scenario, _dxf_bytes(build), mapping, "COLUMN-1")
    assert len(polygon) == 12
    assert polygon[0] == pytest.approx((5.5, 5.0), abs=1e-9)
    assert geo.signed_area(polygon) > 0


def _obstacle_polygon(
    case_package: CasePackage,
    scenario: ScenarioPackage,
    payload: bytes,
    mapping: dict[str, Any],
    obstacle_id: str,
) -> list[tuple[float, float]]:
    from engine.parsers.dxf_importer import (  # noqa: PLC0415
        _build_aisle_graph,
        _extract_geometry,
        _merge_layout,
        _read_document,
        _scan_document,
        _Transform,
        _validate_mapping,
    )

    scan = _scan_document(_read_document(payload))
    parsed, issues = _validate_mapping(mapping)
    assert parsed is not None and not issues
    extracted = _extract_geometry(scan, parsed, _Transform(parsed.scale, parsed.origin), [])
    graph = None
    if any(entry.role == "aisle" for entry in parsed.layers):
        graph, _events, _stats = _build_aisle_graph(extracted.aisle_segments, [])
    merged = _merge_layout(scenario.layout, extracted, parsed, graph, None)
    for item in merged["obstacles"]:
        if item["obstacleId"] == obstacle_id:
            return [(point["x"], point["y"]) for point in item["polygon"]]
    raise AssertionError(f"未找到障碍 {obstacle_id}")


def test_unclosed_obstacle_rejected_unless_wall_thickness_given(
    case_package: CasePackage, scenario: ScenarioPackage
) -> None:
    def build(_doc: Any, msp: Any) -> None:
        msp.add_lwpolyline([(0, 0), (10000, 0), (10000, 10000)], close=False, dxfattribs={"layer": "WALL"})

    payload = _dxf_bytes(build)
    without = _mapping(layers=[{"layer": "WALL", "role": "obstacle", "obstacleType": "wall", "blocksRouting": True}])
    rejected = import_dxf(case_package, scenario, payload, filename="plant.dxf", mapping=without, dry_run=True)
    assert rejected["valid"] is False
    assert "UNCLOSED_OBSTACLE" in _codes(rejected)

    with_thickness = _mapping(
        layers=[
            {
                "layer": "WALL",
                "role": "obstacle",
                "obstacleType": "wall",
                "blocksRouting": True,
                "wallThicknessM": 0.2,
            }
        ]
    )
    accepted = import_dxf(case_package, scenario, payload, filename="plant.dxf", mapping=with_thickness, dry_run=True)
    assert accepted["valid"] is True
    assert "WALL_OFFSET_APPLIED" in _codes(accepted)
    assert accepted["geometryPreview"]["wallOffsetCount"] == 1
    assert accepted["geometryPreview"]["obstacleCount"] == 2
    first = _obstacle_polygon(case_package, scenario, payload, with_thickness, "WALL-1")
    assert len(first) == 4
    assert geo.polygon_area(first) == pytest.approx(10.0 * 0.2, rel=1e-6)


def test_self_intersecting_and_degenerate_polygons_rejected(
    case_package: CasePackage, scenario: ScenarioPackage
) -> None:
    def self_intersecting(_doc: Any, msp: Any) -> None:
        msp.add_lwpolyline(
            [(0, 0), (10000, 0), (10000, 10000), (5000, -5000), (0, 10000)],
            close=True,
            dxfattribs={"layer": "FLOOR"},
        )

    def degenerate(_doc: Any, msp: Any) -> None:
        msp.add_lwpolyline([(0, 0), (1, 0), (0, 1)], close=True, dxfattribs={"layer": "FLOOR"})

    mapping = _mapping(layers=[{"layer": "FLOOR", "role": "floor_boundary"}])
    crossed = import_dxf(
        case_package, scenario, _dxf_bytes(self_intersecting), filename="plant.dxf", mapping=mapping, dry_run=True
    )
    assert crossed["valid"] is False
    assert "SELF_INTERSECTING_POLYGON" in _codes(crossed)

    tiny = import_dxf(
        case_package, scenario, _dxf_bytes(degenerate), filename="plant.dxf", mapping=mapping, dry_run=True
    )
    assert tiny["valid"] is False
    assert "DEGENERATE_POLYGON" in _codes(tiny)


def test_floor_boundary_must_be_single_and_closed(
    case_package: CasePackage, scenario: ScenarioPackage
) -> None:
    def two_boundaries(_doc: Any, msp: Any) -> None:
        msp.add_lwpolyline([(0, 0), (10000, 0), (10000, 10000), (0, 10000)], close=True, dxfattribs={"layer": "FLOOR"})
        msp.add_lwpolyline([(20000, 0), (30000, 0), (30000, 10000)], close=True, dxfattribs={"layer": "FLOOR"})

    def open_boundary(_doc: Any, msp: Any) -> None:
        msp.add_lwpolyline([(0, 0), (10000, 0), (10000, 10000)], close=False, dxfattribs={"layer": "FLOOR"})

    mapping = _mapping(layers=[{"layer": "FLOOR", "role": "floor_boundary"}])
    duplicated = import_dxf(
        case_package, scenario, _dxf_bytes(two_boundaries), filename="plant.dxf", mapping=mapping, dry_run=True
    )
    assert duplicated["valid"] is False
    assert "MULTIPLE_FLOOR_BOUNDARY" in _codes(duplicated)

    opened = import_dxf(
        case_package, scenario, _dxf_bytes(open_boundary), filename="plant.dxf", mapping=mapping, dry_run=True
    )
    assert opened["valid"] is False
    assert "UNCLOSED_FLOOR_BOUNDARY" in _codes(opened)


def test_l_shaped_floor_boundary(case_package: CasePackage, scenario: ScenarioPackage) -> None:
    def build(_doc: Any, msp: Any) -> None:
        msp.add_lwpolyline(
            [(0, 0), (40000, 0), (40000, 15000), (20000, 15000), (20000, 30000), (0, 30000)],
            close=True,
            dxfattribs={"layer": "FLOOR"},
        )

    mapping = _mapping(layers=[{"layer": "FLOOR", "role": "floor_boundary"}])
    result = import_dxf(case_package, scenario, _dxf_bytes(build), filename="plant.dxf", mapping=mapping, dry_run=True)

    assert result["valid"] is True
    boundary = [(point["x"], point["y"]) for point in result["geometryPreview"]["floorBoundary"]]
    assert len(boundary) == 6
    assert geo.polygon_area(boundary) == pytest.approx(40.0 * 15.0 + 20.0 * 15.0, rel=1e-9)
    assert geo.signed_area(boundary) > 0


# ---------------------------------------------------------------------------
# 圆弧策略
# ---------------------------------------------------------------------------


def test_arc_policy_approximate_and_reject(case_package: CasePackage, scenario: ScenarioPackage) -> None:
    def build(_doc: Any, msp: Any) -> None:
        msp.add_lwpolyline([(0, 0, 0.5), (10000, 0, 0.0)], format="xyb", close=False, dxfattribs={"layer": "AISLE"})

    payload = _dxf_bytes(build)
    approximate = import_dxf(
        case_package, scenario, payload, filename="plant.dxf", mapping=_mapping(arcPolicy="approximate"), dry_run=True
    )
    assert approximate["valid"] is True
    assert "ARC_APPROXIMATED" in _codes(approximate)
    assert approximate["geometryPreview"]["arcApproximatedCount"] == 1
    assert approximate["geometryPreview"]["edgeCount"] >= 1

    rejected = import_dxf(
        case_package, scenario, payload, filename="plant.dxf", mapping=_mapping(arcPolicy="reject"), dry_run=True
    )
    assert rejected["valid"] is False
    assert "ARC_NOT_SUPPORTED" in _codes(rejected)


# ---------------------------------------------------------------------------
# 块参照与文字
# ---------------------------------------------------------------------------


def test_block_nesting_too_deep_and_missing_xref(case_package: CasePackage, scenario: ScenarioPackage) -> None:
    def build(doc: Any, msp: Any) -> None:
        for name in ("B1", "B2", "B3", "B4"):
            doc.blocks.new(name=name)
        doc.blocks.get("B4").add_circle((0, 0), 10)
        doc.blocks.get("B3").add_blockref("B4", (0, 0))
        doc.blocks.get("B2").add_blockref("B3", (0, 0))
        doc.blocks.get("B1").add_blockref("B2", (0, 0))
        msp.add_blockref("B1", (1000, 1000), dxfattribs={"layer": "STATION"})
        msp.add_blockref("GHOST", (2000, 2000), dxfattribs={"layer": "STATION"})

    mapping = _mapping(
        layers=[
            {"layer": "STATION", "role": "station_hint"},
            {"layer": "WALL", "role": "obstacle", "obstacleType": "wall", "blocksRouting": True},
        ]
    )
    result = import_dxf(case_package, scenario, _dxf_bytes(build), filename="plant.dxf", mapping=mapping, dry_run=True)

    assert result["valid"] is False
    assert "BLOCK_NESTING_TOO_DEEP" in _codes(result)
    assert "MISSING_XREF" in _codes(result)
    assert {hint["blockName"] for hint in result["stationHints"]} == {"B1", "GHOST"}


def test_station_hints_never_become_placements(
    case_package: CasePackage, scenario: ScenarioPackage, payload: bytes
) -> None:
    result = import_dxf(case_package, scenario, payload, filename="plant.dxf", mapping=_mapping(), dry_run=True)

    assert result["stationHints"]
    assert result["stationHints"][0]["label"] == "CNC-01"
    assert result["stationHints"][0]["worldX"] == pytest.approx(12.0)
    assert result["stationHints"][0]["worldY"] == pytest.approx(12.0)
    assert "placements" not in json.dumps(result["geometryPreview"])


# ---------------------------------------------------------------------------
# 合并策略与忽略清单
# ---------------------------------------------------------------------------


def test_replace_mapped_preserves_unmapped_domains(
    case_package: CasePackage, scenario: ScenarioPackage, payload: bytes
) -> None:
    mapping = _mapping(
        layers=[{"layer": "WALL", "role": "obstacle", "obstacleType": "wall", "blocksRouting": True}]
    )
    result = import_dxf(case_package, scenario, payload, filename="plant.dxf", mapping=mapping, dry_run=True)

    assert result["valid"] is True
    assert result["geometryPreview"]["obstacleCount"] == 1
    # 未映射域保持源情景原样：厂房边界与走廊骨架不被替换
    assert result["geometryPreview"]["floorBoundary"] == [
        {"x": 0.0, "y": 0.0},
        {"x": 40.0, "y": 0.0},
        {"x": 40.0, "y": 24.0},
        {"x": 0.0, "y": 24.0},
    ]
    assert result["geometryPreview"]["nodeCount"] == 0
    # 未映射图层与显式忽略图层都进入忽略清单
    ignored_layers = {item["layer"] for item in result["ignored"]["layers"]}
    assert {"FLOOR", "AISLE", "COLUMN", "STATION", "LABEL", "TITLEBLOCK"} <= ignored_layers
    assert result["ignored"]["entityCount"] >= 8


def test_existing_station_hits_new_wall_only_warns(
    case_package: CasePackage, scenario: ScenarioPackage
) -> None:
    def build(_doc: Any, msp: Any) -> None:
        # 覆盖基准工位 role-cnc-01（世界坐标 9–15 × 13–17 m）
        msp.add_lwpolyline([(11000, 14000), (13000, 14000), (13000, 16000), (11000, 16000)], close=True, dxfattribs={"layer": "WALL"})

    mapping = _mapping(layers=[{"layer": "WALL", "role": "obstacle", "obstacleType": "wall", "blocksRouting": True}])
    result = import_dxf(case_package, scenario, _dxf_bytes(build), filename="plant.dxf", mapping=mapping, dry_run=True)

    assert result["valid"] is True
    assert "STATION_OVERLAPS_NEW_OBSTACLE" in _codes(result)
    assert result["errorCount"] == 0


def _station_issues(result: dict[str, Any], code: str) -> list[dict[str, Any]]:
    items = list(result.get("issues", [])) + list(result.get("warnings", []))
    return [item for item in items if str(item["code"]) == code]


def test_station_overlap_warning_uses_chinese_business_name(
    case_package: CasePackage, scenario: ScenarioPackage
) -> None:
    """P2-02：重叠告警正文用中文业务名，role_id 只保留在 handle 供工程视角核对。"""

    def build(_doc: Any, msp: Any) -> None:
        msp.add_lwpolyline(
            [(11000, 14000), (13000, 14000), (13000, 16000), (11000, 16000)],
            close=True,
            dxfattribs={"layer": "WALL"},
        )

    mapping = _mapping(layers=[{"layer": "WALL", "role": "obstacle", "obstacleType": "wall", "blocksRouting": True}])
    result = import_dxf(case_package, scenario, _dxf_bytes(build), filename="plant.dxf", mapping=mapping, dry_run=True)

    items = _station_issues(result, "STATION_OVERLAPS_NEW_OBSTACLE")
    assert items
    for item in items:
        assert "CNC 粗加工区" in item["message"]
        assert "role-cnc-01" not in item["message"]
        assert item["handle"] == "role-cnc-01"


def test_station_outside_new_floor_warning_uses_chinese_business_name(
    case_package: CasePackage, scenario: ScenarioPackage
) -> None:
    """P2-02：越界告警正文同样使用中文业务名，不暴露 role-*。"""

    def build(_doc: Any, msp: Any) -> None:
        # 新厂房边界只覆盖 0–12 m × 0–12 m，基准工位多数落在其外
        msp.add_lwpolyline(
            [(0, 0), (12000, 0), (12000, 12000), (0, 12000)], close=True, dxfattribs={"layer": "FLOOR"}
        )

    mapping = _mapping(layers=[{"layer": "FLOOR", "role": "floor_boundary"}])
    result = import_dxf(case_package, scenario, _dxf_bytes(build), filename="plant.dxf", mapping=mapping, dry_run=True)

    items = _station_issues(result, "STATION_OUTSIDE_NEW_FLOOR")
    assert items
    names = {str(role["displayName"]) for role in case_package.anchors["manufacturingRoles"]}
    for item in items:
        assert "role-" not in item["message"]
        assert any(name in item["message"] for name in names)
        assert item["handle"].startswith("role-")


def test_chinese_layer_names_produce_unique_slugs(
    case_package: CasePackage, scenario: ScenarioPackage
) -> None:
    def build(_doc: Any, msp: Any) -> None:
        msp.add_lwpolyline([(0, 0), (10000, 0), (10000, 10000), (0, 10000)], close=True, dxfattribs={"layer": "墙体"})
        msp.add_lwpolyline([(20000, 0), (30000, 0), (30000, 10000), (20000, 10000)], close=True, dxfattribs={"layer": "墙体2"})

    mapping = _mapping(
        layers=[
            {"layer": "墙体", "role": "obstacle", "obstacleType": "wall", "blocksRouting": True},
            {"layer": "墙体2", "role": "obstacle", "obstacleType": "wall", "blocksRouting": True},
        ]
    )
    result = import_dxf(case_package, scenario, _dxf_bytes(build), filename="plant.dxf", mapping=mapping, dry_run=True)

    assert result["valid"] is True
    assert "ID_COLLISION" not in _codes(result)
    assert "ID_INVALID" not in _codes(result)
    assert result["geometryPreview"]["obstacleCount"] == 2


def test_generated_ids_satisfy_pattern(case_package: CasePackage, scenario: ScenarioPackage, payload: bytes) -> None:
    from engine.parsers.dxf_importer import (  # noqa: PLC0415
        _build_aisle_graph,
        _extract_geometry,
        _merge_layout,
        _read_document,
        _scan_document,
        _Transform,
        _validate_mapping,
    )

    scan = _scan_document(_read_document(payload))
    parsed, _issues = _validate_mapping(_mapping())
    assert parsed is not None
    extracted = _extract_geometry(scan, parsed, _Transform(parsed.scale, parsed.origin), [])
    graph, _events, _stats = _build_aisle_graph(extracted.aisle_segments, [])
    merged = _merge_layout(scenario.layout, extracted, parsed, graph, None)

    for item in merged["obstacles"]:
        assert ID_PATTERN.fullmatch(item["obstacleId"])
    for node in merged["aisleGraph"]["nodes"]:
        assert ID_PATTERN.fullmatch(node["nodeId"])
    for edge in merged["aisleGraph"]["edges"]:
        assert ID_PATTERN.fullmatch(edge["edgeId"])
    assert {item["obstacleId"] for item in merged["obstacles"]} == {"WALL-1", "COLUMN-1"}


# ---------------------------------------------------------------------------
# 映射表校验
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("mutate", "expected"),
    [
        (lambda m: m.update(unit="foot"), "UNIT_INVALID"),
        (lambda m: m.pop("origin"), "ORIGIN_REQUIRED"),
        (lambda m: m["origin"].update(label=""), "ORIGIN_LABEL_REQUIRED"),
        (lambda m: m["origin"].update(rotationDeg=720), "ROTATION_INVALID"),
        (lambda m: m.update(arcPolicy="guess"), "ARC_POLICY_INVALID"),
        (lambda m: m.update(mergePolicy="append"), "MERGE_POLICY_INVALID"),
        (lambda m: m.update(renderFloorplanPng="yes"), "RENDER_FLAG_INVALID"),
        (lambda m: m["layers"].append({"layer": "FLOOR", "role": "ignore"}), "LAYER_DUPLICATED"),
        (lambda m: m["layers"].append({"layer": "X", "role": "unknown"}), "ROLE_INVALID"),
    ],
)
def test_mapping_structure_errors(
    case_package: CasePackage,
    scenario: ScenarioPackage,
    payload: bytes,
    mutate: Callable[[dict[str, Any]], Any],
    expected: str,
) -> None:
    mapping = _mapping()
    mutate(mapping)
    result = import_dxf(case_package, scenario, payload, filename="plant.dxf", mapping=mapping, dry_run=True)
    assert result["valid"] is False
    assert expected in _codes(result)


def test_aisle_and_obstacle_required_attributes(
    case_package: CasePackage, scenario: ScenarioPackage, payload: bytes
) -> None:
    mapping = _mapping(
        layers=[
            {"layer": "AISLE", "role": "aisle", "allowedModes": ["forklift"], "oneWay": False, "costMultiplier": 1.0},
            {"layer": "WALL", "role": "obstacle", "blocksRouting": True},
        ]
    )
    result = import_dxf(case_package, scenario, payload, filename="plant.dxf", mapping=mapping, dry_run=True)
    assert result["valid"] is False
    codes = _codes(result)
    assert "AISLE_WIDTH_REQUIRED" in codes
    assert "OBSTACLE_TYPE_REQUIRED" in codes

    illegal_mode = _mapping(
        layers=[
            {
                "layer": "AISLE",
                "role": "aisle",
                "widthM": 3.0,
                "allowedModes": ["spaceship"],
                "oneWay": False,
                "costMultiplier": 1.0,
            }
        ]
    )
    invalid = import_dxf(case_package, scenario, payload, filename="plant.dxf", mapping=illegal_mode, dry_run=True)
    assert "AISLE_MODE_INVALID" in _codes(invalid)


def test_mapping_without_geometry_is_rejected(
    case_package: CasePackage, scenario: ScenarioPackage, payload: bytes
) -> None:
    mapping = _mapping(layers=[{"layer": "LABEL", "role": "label_hint"}], renderFloorplanPng=False)
    result = import_dxf(case_package, scenario, payload, filename="plant.dxf", mapping=mapping, dry_run=True)
    assert result["valid"] is False
    assert "NO_GEOMETRY_PRODUCED" in _codes(result)


def test_saved_mapping_config_reports_hash_mismatch(
    case_package: CasePackage, scenario: ScenarioPackage, payload: bytes
) -> None:
    saved = {"mapping": _mapping(), "sourceDxfSha256": "0" * 64, "createdAt": "2026-12-26T00:00:00+08:00", "layerCount": 7}
    result = import_dxf(case_package, scenario, payload, filename="plant.dxf", mapping=saved, dry_run=True)
    assert result["valid"] is True
    assert "SOURCE_HASH_MISMATCH" in _codes(result)


# ---------------------------------------------------------------------------
# 可选底图渲染
# ---------------------------------------------------------------------------


def test_render_floorplan_calibration_is_exact(
    case_package: CasePackage, scenario: ScenarioPackage, payload: bytes, tmp_path: Path
) -> None:
    mapping = _mapping(renderFloorplanPng=True)
    preview = import_dxf(case_package, scenario, payload, filename="plant.dxf", mapping=mapping, dry_run=True)

    assert preview["valid"] is True
    floorplan = preview["geometryPreview"]["floorplan"]
    assert floorplan["widthPx"] <= 2400 and floorplan["heightPx"] <= 2400
    background = preview["backgroundLayer"]
    assert background["sourceUri"].startswith(f"/api/cases/{CASE_ID}/assets/dxf/dxf_floorplan_")
    assert background["sourceUri"].endswith(".png")
    points = background["calibrationPoints"]
    assert len(points) == 2
    scale = floorplan["pixelsPerMeter"]
    assert points[0]["pixelX"] == 0 and points[0]["pixelY"] == 0
    assert points[1]["pixelX"] == floorplan["widthPx"]
    assert points[1]["pixelY"] == floorplan["heightPx"]
    # 两点标尺必须与像素尺寸、比例尺严格自洽
    assert points[1]["worldX"] - points[0]["worldX"] == pytest.approx(floorplan["widthPx"] / scale, rel=1e-9)
    assert points[0]["worldY"] - points[1]["worldY"] == pytest.approx(floorplan["heightPx"] / scale, rel=1e-9)
    # 已知世界点（厂房西南角 0,0）应落在标尺给出的像素位置
    pixel_x = (0.0 - points[0]["worldX"]) * scale
    pixel_y = (points[0]["worldY"] - 0.0) * scale
    assert 0 <= pixel_x <= floorplan["widthPx"]
    assert 0 <= pixel_y <= floorplan["heightPx"]

    committed = import_dxf(
        case_package,
        scenario,
        payload,
        filename="plant.dxf",
        mapping=mapping,
        dry_run=False,
        new_scenario_id="dxf-floorplan-01",
        workspaces_dir=tmp_path / "ws",
        computed_at="2026-12-26T10:00:00+08:00",
    )
    png_name = committed["assetRefs"]["floorplan"]
    png_path = tmp_path / "ws" / CASE_ID / "assets" / png_name
    assert png_path.is_file()
    from PIL import Image  # noqa: PLC0415 - 仅本用例需要

    with Image.open(png_path) as image:
        assert image.size == (floorplan["widthPx"], floorplan["heightPx"])


# ---------------------------------------------------------------------------
# 两阶段：预检零写盘 / 落盘未批准草稿
# ---------------------------------------------------------------------------


def test_dry_run_writes_nothing(
    case_package: CasePackage, scenario: ScenarioPackage, payload: bytes, tmp_path: Path
) -> None:
    workspaces = tmp_path / "ws"
    result = import_dxf(
        case_package,
        scenario,
        payload,
        filename="plant.dxf",
        mapping=_mapping(),
        dry_run=True,
        new_scenario_id="dxf-dry-01",
        workspaces_dir=workspaces,
        computed_at="2026-12-26T10:00:00+08:00",
    )

    assert result["dryRun"] is True
    assert result["valid"] is True
    assert result["evaluationPreview"] is not None
    assert not workspaces.exists()


def test_persist_creates_unapproved_draft_and_keeps_benchmark_intact(
    case_package: CasePackage, scenario: ScenarioPackage, payload: bytes, tmp_path: Path
) -> None:
    before = _benchmark_hashes()
    workspaces = tmp_path / "ws"
    result = import_dxf(
        case_package,
        scenario,
        payload,
        filename="plant.dxf",
        mapping=_mapping(),
        dry_run=False,
        new_scenario_id="dxf-commit-01",
        scenario_name="DXF 草稿",
        workspaces_dir=workspaces,
        computed_at="2026-12-26T10:00:00+08:00",
    )

    assert result["newScenarioId"] == "dxf-commit-01"
    assert result["authorityStatus"] == "candidate_not_approved"
    assert result["temporalGroup"] == "projected_suggestion"
    assert result["dataOrigin"] == "simulation"
    assert result["importSource"] == "dxf"
    assert result["parentScenarioId"] == SCENARIO_ID
    assert result["persistedEvaluation"]["receipt"]
    assert result["persistedEvaluation"]["inputHashes"]["layout2dViewSha256"]

    case_dir = workspaces / CASE_ID
    scenario_dir = case_dir / "scenarios" / "dxf-commit-01"
    meta = json.loads(json.dumps(_read_yaml(scenario_dir / "scenario.yaml")))
    assert meta["scenarioType"] == "candidate"
    assert meta["authorityStatus"] == "candidate_not_approved"
    assert meta["temporalGroup"] == "projected_suggestion"
    assert meta["parentScenarioId"] == SCENARIO_ID
    assert meta["importSource"] == "dxf"
    assert meta["importAssetRef"] == result["assetRefs"]["dxf"]
    assert meta["importMappingRef"] == result["assetRefs"]["mapping"]
    assert (case_dir / "case.yaml").exists()
    assert (case_dir / "anchors.json").exists()
    assert (case_dir / "assumptions.json").exists()
    assert (case_dir / "assets" / result["assetRefs"]["dxf"]).is_file()
    assert (case_dir / "assets" / result["assetRefs"]["mapping"]).is_file()
    assert (scenario_dir / "views" / "layout_2d.json").is_file()

    saved = json.loads((case_dir / "assets" / result["assetRefs"]["mapping"]).read_text(encoding="utf-8"))
    assert saved["sourceDxfSha256"] == result["sourceDxfSha256"]
    assert saved["layerCount"] == 7
    assert saved["createdAt"] == "2026-12-26T10:00:00+08:00"

    # 预览/落盘哈希一致：落盘文件字节的 SHA-256 即回执中的 layout2dViewSha256
    layout_bytes = (scenario_dir / "views" / "layout_2d.json").read_bytes()
    assert (
        hashlib.sha256(layout_bytes).hexdigest()
        == result["persistedEvaluation"]["inputHashes"]["layout2dViewSha256"]
    )
    assert json.loads(layout_bytes.decode("utf-8"))["viewDomain"] == "layout_2d"

    with pytest.raises(CaseConflictError):
        import_dxf(
            case_package,
            scenario,
            payload,
            filename="plant.dxf",
            mapping=_mapping(),
            dry_run=False,
            new_scenario_id="dxf-commit-01",
            workspaces_dir=workspaces,
            computed_at="2026-12-26T10:00:00+08:00",
        )

    # 只读基准零变动
    assert _benchmark_hashes() == before


def test_persist_blocked_when_preview_has_errors(
    case_package: CasePackage, scenario: ScenarioPackage, payload: bytes, tmp_path: Path
) -> None:
    mapping = _mapping(
        layers=[{"layer": "WALL", "role": "obstacle", "blocksRouting": True}]  # 缺 obstacleType → error
    )
    with pytest.raises(DxfImportError) as excinfo:
        import_dxf(
            case_package,
            scenario,
            payload,
            filename="plant.dxf",
            mapping=mapping,
            dry_run=False,
            new_scenario_id="dxf-blocked-01",
            workspaces_dir=tmp_path / "ws",
            computed_at="2026-12-26T10:00:00+08:00",
        )
    assert excinfo.value.status_code == 422
    assert excinfo.value.code == "IMPORT_VALIDATION_FAILED"
    assert not (tmp_path / "ws").exists()


def test_invalid_new_scenario_id_is_rejected(
    case_package: CasePackage, scenario: ScenarioPackage, payload: bytes, tmp_path: Path
) -> None:
    with pytest.raises(DxfImportError) as excinfo:
        import_dxf(
            case_package,
            scenario,
            payload,
            filename="plant.dxf",
            mapping=_mapping(),
            dry_run=False,
            new_scenario_id="../escape",
            workspaces_dir=tmp_path / "ws",
            computed_at="2026-12-26T10:00:00+08:00",
        )
    assert excinfo.value.status_code == 400
    assert excinfo.value.code == "INVALID_PATH_PARAM"
    assert not (tmp_path / "ws").exists()


# ---------------------------------------------------------------------------
# 幂等确定性
# ---------------------------------------------------------------------------


def test_preview_is_deterministic(
    case_package: CasePackage, scenario: ScenarioPackage, payload: bytes, tmp_path: Path
) -> None:
    first = import_dxf(
        case_package,
        scenario,
        payload,
        filename="plant.dxf",
        mapping=_mapping(),
        dry_run=True,
        workspaces_dir=tmp_path / "ws",
        computed_at="2026-12-26T10:00:00+08:00",
    )
    second = import_dxf(
        case_package,
        scenario,
        payload,
        filename="plant.dxf",
        mapping=_mapping(),
        dry_run=True,
        workspaces_dir=tmp_path / "ws",
        computed_at="2026-12-26T10:00:00+08:00",
    )
    assert json.dumps(first, ensure_ascii=False, sort_keys=True) == json.dumps(
        second, ensure_ascii=False, sort_keys=True
    )
    assert first["summary"]["assetNames"] == second["summary"]["assetNames"]


def _read_yaml(path: Path) -> dict[str, Any]:
    import yaml  # noqa: PLC0415 - 仅本用例需要

    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


# ---------------------------------------------------------------------------
# 换行与中文编码归一化（Windows CRLF / UTF-8 BOM / GB18030）
# ---------------------------------------------------------------------------


def test_windows_crlf_dxf_matches_lf_version(case_package: CasePackage, scenario: ScenarioPackage) -> None:
    """Windows CRLF 换行必须与 LF 版逐项一致（修复前被 ezdxf 误判为 AC1009 / 模型空间 0 实体）。"""
    lf_payload = _dxf_bytes(_standard_build)
    assert b"\r\n" not in lf_payload  # 夹具默认 LF，CRLF 由本用例显式构造
    crlf_payload = lf_payload.replace(b"\n", b"\r\n")

    lf_doc = dxf_module._read_document(lf_payload)
    crlf_doc = dxf_module._read_document(crlf_payload)
    assert crlf_doc.dxfversion == lf_doc.dxfversion != "AC1009"
    assert crlf_doc.header["$INSUNITS"] == lf_doc.header["$INSUNITS"] == 4
    assert len(crlf_doc.modelspace()) == len(lf_doc.modelspace()) > 0
    assert [(item.dxftype(), item.dxf.layer) for item in crlf_doc.modelspace()] == [
        (item.dxftype(), item.dxf.layer) for item in lf_doc.modelspace()
    ]

    lf_result = import_dxf(case_package, scenario, lf_payload, filename="plant.dxf")
    crlf_result = import_dxf(case_package, scenario, crlf_payload, filename="plant.dxf")
    assert crlf_result["mode"] == "layers"
    assert crlf_result["insunits"] == lf_result["insunits"] == 4
    assert crlf_result["insunitsName"] == lf_result["insunitsName"] == "Millimeters"
    assert crlf_result["modelspaceEntityCount"] == lf_result["modelspaceEntityCount"] == 9
    assert crlf_result["layerStats"] == lf_result["layerStats"]


def test_bom_and_gb18030_chinese_layers_decode_exactly(
    case_package: CasePackage, scenario: ScenarioPackage
) -> None:
    """UTF-8 BOM 与 GB18030（ANSI_936）中文图层名必须准确解析，不出现乱码。"""

    def build(_doc: Any, msp: Any) -> None:
        msp.add_lwpolyline([(0, 0), (10000, 0), (10000, 10000), (0, 10000)], close=True, dxfattribs={"layer": "墙体"})
        msp.add_line((0, 0), (10000, 0), dxfattribs={"layer": "通道"})

    text = _dxf_bytes(build).decode("utf-8")
    payloads = {
        "utf-8-bom": b"\xef\xbb\xbf" + text.encode("utf-8"),
        "gb18030": text.encode("gb18030"),
    }
    for name, payload in payloads.items():
        result = import_dxf(case_package, scenario, payload, filename="plant.dxf")
        layers = {item["layer"] for item in result["layerStats"]}
        assert {"墙体", "通道"} <= layers, name
        assert result["insunits"] == 4, name
        assert result["insunitsName"] == "Millimeters", name
        assert result["modelspaceEntityCount"] == 2, name
