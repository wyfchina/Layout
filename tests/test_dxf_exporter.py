from __future__ import annotations

import io
from dataclasses import replace

import pytest

from engine.exporters import dxf_exporter
from engine.exporters.dxf_exporter import STANDARD_LAYERS, DxfExportError, export_dxf
from engine.parsers.case_loader import load_case
from engine.parsers.dxf_importer import import_dxf
from engine.solvers.evaluator import evaluate_scenario


def test_three_presets_and_units_are_deterministic() -> None:
    ezdxf = pytest.importorskip("ezdxf")
    case = load_case("cases/benchmarks/bm_mfg_wh_01")
    scenario = case.scenario("s02_improved")
    result = evaluate_scenario(case, scenario, computed_at="2026-12-26T00:00:00+08:00")
    a = export_dxf(case, scenario, result, exported_at="2026-12-26T00:00:00+08:00")
    metric_export = export_dxf(
        case, scenario, result, export_unit="m", exported_at="2026-12-26T00:00:00+08:00"
    )
    assert a == export_dxf(case, scenario, result, exported_at="2026-12-26T00:00:00+08:00")
    assert b"AC1024" in a and b"$INSUNITS" in a
    assert b"$INSUNITS" in metric_export
    mm_doc = ezdxf.read(io.StringIO(a.decode("utf-8")))
    m_doc = ezdxf.read(io.StringIO(metric_export.decode("utf-8")))
    assert mm_doc.header["$INSUNITS"] == 4
    assert m_doc.header["$INSUNITS"] == 6
    assert any(
        "1 DXF 单位 = 1 米 (m)" in e.dxf.text for e in m_doc.modelspace() if e.dxftype() == "TEXT"
    )
    assert set(STANDARD_LAYERS) <= {layer.dxf.name for layer in mm_doc.layers}
    assert len(STANDARD_LAYERS) == 10
    assert "治理门控：未审查" in [e.dxf.text for e in mm_doc.modelspace() if e.dxftype() == "TEXT"]
    assert any(
        "1 DXF 单位 = 1 毫米 (mm)" in e.dxf.text for e in mm_doc.modelspace() if e.dxftype() == "TEXT"
    )
    mm_floor = next(e for e in mm_doc.modelspace() if e.dxf.layer == "LAYOUT-BUILDING")
    m_floor = next(e for e in m_doc.modelspace() if e.dxf.layer == "LAYOUT-BUILDING")
    assert max(x for x, _ in mm_floor.get_points("xy")) == 40000.0
    assert max(x for x, _ in m_floor.get_points("xy")) == 40.0
    assert b"LAYOUT-BUILDING" in a and b"LAYOUT-EQUIPMENT" in a
    baseline = case.scenario("s01_baseline")
    relocation = export_dxf(
        case,
        scenario,
        result,
        preset="relocation",
        baseline_scenario=baseline,
        exported_at="2026-12-26T00:00:00+08:00",
    )
    flow = export_dxf(case, scenario, result, preset="flow", exported_at="2026-12-26T00:00:00+08:00")
    assert b"LAYOUT-OLD" in relocation and b"LAYOUT-MOVE" in relocation
    assert ezdxf.read(io.StringIO(relocation.decode())).modelspace().query("SOLID")
    assert b"LAYOUT-FLOW" in flow
    for state, expected in (("pending", "待签认"), ("cleared", "已签认放行"), ("stale", "已过期")):
        governed = export_dxf(
            case,
            scenario,
            result,
            governance={"gateStatus": state},
            exported_at="2026-12-26T00:00:00+08:00",
        )
        governed_doc = ezdxf.read(io.StringIO(governed.decode("utf-8")))
        assert f"治理门控：{expected}" in [
            e.dxf.text for e in governed_doc.modelspace() if e.dxftype() == "TEXT"
        ]


def test_unreachable_flow_has_no_flow_polyline_and_missing_dependency_is_structured(monkeypatch) -> None:
    ezdxf = pytest.importorskip("ezdxf")
    case = load_case("cases/benchmarks/bm_mfg_wh_01")
    scenario = case.scenario("s03_fault_injection")
    result = evaluate_scenario(case, scenario)
    payload = export_dxf(case, scenario, result, preset="flow", exported_at="2026-12-26T00:00:00+08:00")
    doc = ezdxf.read(io.StringIO(payload.decode("utf-8")))
    flow_polylines = [e for e in doc.modelspace().query("LWPOLYLINE") if e.dxf.layer == "LAYOUT-FLOW"]
    assert len(flow_polylines) == sum(f.reachable for f in result.flows)
    assert any(e.dxftype() == "TEXT" and "路径不可达" in e.dxf.text for e in doc.modelspace())
    monkeypatch.setattr(dxf_exporter, "_import_ezdxf", lambda: (_ for _ in ()).throw(ImportError("missing")))
    with pytest.raises(DxfExportError) as exc:
        export_dxf(case, scenario, result)
    assert exc.value.status_code == 503 and exc.value.code == "DXF_ENGINE_UNAVAILABLE"


def test_include_layers_and_baseline_gate() -> None:
    case = load_case("cases/benchmarks/bm_mfg_wh_01")
    scenario = case.scenario("s02_improved")
    result = evaluate_scenario(case, scenario)
    data = export_dxf(
        case, scenario, result, include_layers=["LAYOUT-BUILDING"], exported_at="2026-12-26T00:00:00+08:00"
    )
    assert b"LAYOUT-BUILDING" in data
    try:
        export_dxf(replace(case, scenarios={}), scenario, result, preset="relocation")
    except DxfExportError as exc:
        assert exc.code == "BASELINE_REQUIRED"
    else:
        raise AssertionError("relocation 缺少基线时应拒绝")


def test_layout_export_round_trips_floor_and_aisle_topology() -> None:
    case = load_case("cases/benchmarks/bm_mfg_wh_01")
    scenario = case.scenario("s02_improved")
    result = evaluate_scenario(case, scenario)
    payload = export_dxf(case, scenario, result, export_unit="m", exported_at="2026-12-26T00:00:00+08:00")
    mapping = {
        "unit": "m",
        "origin": {"label": "西南角", "dxfX": 0, "dxfY": 0, "worldX": 0, "worldY": 0, "rotationDeg": 0},
        "layers": [
            {"layer": "LAYOUT-BUILDING", "role": "floor_boundary"},
            {"layer": "LAYOUT-OBSTACLE", "role": "obstacle", "obstacleType": "wall", "blocksRouting": True},
            {
                "layer": "LAYOUT-AISLE",
                "role": "aisle",
                "widthM": 3,
                "allowedModes": ["forklift", "agv", "manual_cart", "pedestrian"],
                "oneWay": False,
                "costMultiplier": 1.0,
            },
        ],
        "renderFloorplanPng": False,
    }
    preview = import_dxf(case, scenario, payload, filename="roundtrip.dxf", mapping=mapping, dry_run=True)
    assert preview["valid"] is True, preview.get("issues")
    geometry = preview["geometryPreview"]
    assert len(geometry["floorBoundary"]) == len(scenario.layout["floorBoundary"])
    assert geometry["obstacleCount"] == len(scenario.layout["obstacles"])
    assert geometry["nodeCount"] == len(scenario.layout["aisleGraph"]["nodes"])
    assert geometry["edgeCount"] == len(scenario.layout["aisleGraph"]["edges"])


def test_non_rectangular_floor_boundary_is_preserved() -> None:
    ezdxf = pytest.importorskip("ezdxf")
    case = load_case("cases/benchmarks/bm_mfg_wh_01")
    source = case.scenario("s02_improved")
    l_shape = [
        {"x": 0, "y": 0}, {"x": 40, "y": 0}, {"x": 40, "y": 15},
        {"x": 20, "y": 15}, {"x": 20, "y": 30}, {"x": 0, "y": 30},
    ]
    scenario = replace(source, views={**source.views, "layout_2d": {**source.layout, "floorBoundary": l_shape}})
    result = evaluate_scenario(case, source)
    payload = export_dxf(case, scenario, result, export_unit="m", exported_at="2026-12-26T00:00:00+08:00")
    doc = ezdxf.read(io.StringIO(payload.decode("utf-8")))
    boundary = next(e for e in doc.modelspace() if e.dxf.layer == "LAYOUT-BUILDING")
    assert boundary.closed and len(boundary.get_points("xy")) == 6
