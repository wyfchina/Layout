"""Layout 模式 A/D 边界适配器（sc-cdm-core >= 0.3.0）。

覆盖：
- 模式 A（消费主档）：拉取或接收标准 `AnchorBundle` → 前置离线全量验签（G2/G3/G4）
  → 生产来源隔离（G6）→ 将计划产量严格从 `planning_scenario` 视图或 `OrderDemand × BOM`
  投影（绝不读取 `sc-cdm-core` `MaterialDefinition` 上的计划字段）→ 落盘合法 Layout 案例包并通过
  `engine.contracts.validate_case_directory()` 零问题验收；
- 模式 D（仿真回流）：基于最新 `layout_2d` 视图与评估结果生成带 `dataOrigin="simulation"`、
  `authorityStatus="candidate_not_approved"` 的回流包，保证 `anchorSha256` 严格不变。
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any

import yaml

from engine.contracts import validate_case_directory
from sc_cdm_core import (
    CdmUnsReadonlyClient,
    ExternalIdLookup,
    build_hash_receipt,
    verify_anchor_bundle_local,
)

DEFAULT_EXTERNAL_SYSTEM = "Layout"
_BASE_KEEP_KEYS = (
    "kind",
    "id",
    "revision",
    "dataOrigin",
    "authorityStatus",
    "temporalGroup",
    "sourceSystem",
    "sourceRecordId",
    "occurredAt",
    "receivedAt",
    "recordedAt",
    "standardMapping",
)


class LayoutCdmImportError(Exception):
    """Layout 导入/导出 `AnchorBundle` 失败异常。"""

    def __init__(self, code: str, message: str, *, details: Any = None) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.details = details


def _slug(value: str, fallback: str = "item") -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", str(value).lower()).strip("-")
    return cleaned or fallback


def _strip_base(obj: dict[str, Any]) -> dict[str, Any]:
    return {k: copy.deepcopy(obj[k]) for k in _BASE_KEEP_KEYS if k in obj}


def _dump_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _resolve_planned_volumes(
    bundle: dict[str, Any],
) -> tuple[dict[str, tuple[float, str, str]], list[str]]:
    """按优先级从 `planning_scenario` 视图或 `OrderDemand × BOMDefinition` 推导物料计划量。"""
    anchors = bundle.get("anchors") or {}
    materials = anchors.get("MaterialDefinition") or []
    demands = anchors.get("OrderDemand") or []
    boms = anchors.get("BOMDefinition") or []
    views = bundle.get("domainViews") or {}
    resolved: dict[str, tuple[float, str, str]] = {}
    warnings: list[str] = []

    # 优先级 1：planning_scenario 视图（严格遵守 R4）
    planning_view = views.get("planning_scenario")
    if isinstance(planning_view, dict) and isinstance(planning_view.get("records"), list):
        for rec in planning_view["records"]:
            if not isinstance(rec, dict):
                continue
            tref = rec.get("targetRef") or {}
            if tref.get("kind") != "MaterialDefinition" or not tref.get("id"):
                continue
            vol = rec.get("planning_plannedVolumePerPeriod")
            unit = rec.get("planning_periodUnit") or "per_day"
            if vol is not None:
                resolved[str(tref["id"])] = (
                    float(vol),
                    str(unit),
                    "domainViews.planning_scenario",
                )

    # 优先级 2：OrderDemand × BOMDefinition 推导补齐
    if demands:
        demand = demands[0]
        mat_id = str((demand.get("materialRef") or {}).get("id") or "")
        qty = float(demand.get("qty") or 0.0)
        if mat_id and mat_id not in resolved:
            resolved[mat_id] = (qty, "per_day", f"OrderDemand:{demand.get('id')}.qty")
        if boms:
            bom = boms[0]
            parent_id = str((bom.get("parentMaterialRef") or {}).get("id") or "")
            if parent_id and parent_id not in resolved:
                resolved[parent_id] = (qty, "per_day", f"BOMDefinition:{bom.get('id')}.parent")
            for comp in bom.get("components") or []:
                cid = str((comp.get("componentMaterialRef") or {}).get("id") or "")
                ratio = float(comp.get("qtyPerParent") or 1.0)
                if cid and cid not in resolved:
                    resolved[cid] = (
                        qty * ratio,
                        "per_day",
                        f"OrderDemand:{demand.get('id')}×BOM:{bom.get('id')}[{cid}]",
                    )

    fallback_qty = float(demands[0].get("qty") or 100.0) if demands else 100.0
    for mat in materials:
        mid = str(mat.get("id") or "")
        if mid and mid not in resolved:
            resolved[mid] = (
                fallback_qty,
                "per_day",
                "default_from_primary_demand_fallback",
            )
            warnings.append(
                f"物料 {mid} 未在 planning_scenario 或 BOM 中显式定义计划量，暂按主需求 {fallback_qty} per_day 回退"
            )
    return resolved, warnings


def _build_layout_2d_fallback(
    role_ids: list[str],
    *,
    allowed_mode: str = "manual_cart",
) -> dict[str, Any]:
    """当上游未附带原生 `layout_2d` 几何视图时生成确定性无碰撞基线布局与通道图。"""
    cols = max(1, min(len(role_ids), 8))
    rows = max(1, (len(role_ids) + cols - 1) // cols)
    floor_w = max(40.0, cols * 4.0 + 8.0)
    floor_l = max(20.0, rows * 7.0 + 13.0)

    placements: list[dict[str, Any]] = []
    for idx, rid in enumerate(role_ids):
        col_i = idx % cols
        row_i = idx // cols
        px = 4.0 + col_i * 4.0
        py = 13.0 + row_i * 7.0
        placements.append(
            {
                "targetRef": {"kind": "ManufacturingRole", "id": rid, "revision": "rev-001"},
                "posX": float(px),
                "posY": float(py),
                "rotationDeg": 0.0,
                "footprintPolygon": [
                    {"x": -0.9, "y": -0.9},
                    {"x": 0.9, "y": -0.9},
                    {"x": 0.9, "y": 0.9},
                    {"x": -0.9, "y": 0.9},
                ],
                "ioPorts": [
                    {
                        "portId": "p-io",
                        "portType": "bidirectional",
                        "localX": 0.0,
                        "localY": -0.9,
                        "normalAngleDeg": -90,
                    }
                ],
                "heightM": 2.5,
                "isLocked": True,
            }
        )

    node_count = max(2, cols + 1)
    aisle_nodes = [
        {
            "nodeId": f"n-aisle-{i:02d}",
            "label": f"主通道-{i:02d}",
            "x": float(2.0 + i * 4.0),
            "y": 8.0,
            "nodeType": "intersection",
        }
        for i in range(node_count)
    ]
    aisle_edges = [
        {
            "edgeId": f"e-aisle-{i:02d}-{i + 1:02d}",
            "fromNodeId": aisle_nodes[i]["nodeId"],
            "toNodeId": aisle_nodes[i + 1]["nodeId"],
            "lengthM": 4.0,
            "widthM": 3.0,
            "heightLimitM": 4.5,
            "allowedModes": [allowed_mode],
            "oneWay": False,
            "costMultiplier": 1.0,
        }
        for i in range(len(aisle_nodes) - 1)
    ]
    return {
        "viewDomain": "layout_2d",
        "schemaVersion": "0.1.0",
        "coordinateSystem": {
            "unit": "m",
            "handedness": "right_handed_z_up",
            "rotationPositive": "ccw",
            "originLabel": "BL-006 派生基线布局左下角 (0, 0)",
        },
        "floorBoundary": [
            {"x": 0.0, "y": 0.0},
            {"x": floor_w, "y": 0.0},
            {"x": floor_w, "y": floor_l},
            {"x": 0.0, "y": floor_l},
        ],
        "obstacles": [],
        "placements": placements,
        "aisleGraph": {"nodes": aisle_nodes, "edges": aisle_edges},
        "flowOverrides": [],
    }


def _normalize_hierarchy_scope(raw_scope: Any, role_id: str) -> dict[str, str]:
    scope = dict(raw_scope) if isinstance(raw_scope, dict) else {}
    return {
        "enterprise": _slug(scope.get("enterprise") or "default-enterprise"),
        "site": _slug(scope.get("site") or "default-site"),
        "area": _slug(scope.get("area") or "production-area"),
        "workCenter": _slug(scope.get("workCenter") or "line-main"),
        "workUnit": _slug(scope.get("workUnit") or role_id),
    }


def import_anchor_bundle_to_layout_case(
    bundle: dict[str, Any],
    output_dir: Path,
    *,
    case_id: str,
    case_name: str | None = None,
    scenario_id: str = "s01_baseline",
    allow_non_production: bool = False,
    include_default_handling_fixture: bool = True,
) -> dict[str, Any]:
    """前置验签 `AnchorBundle` 并转换为通过 Layout 契约校验的声明式案例包。"""
    # G2/G3/G4：前置全量离线验签（任何篡改/渗漏/映射冲突均在写盘前拦截）
    local_check = verify_anchor_bundle_local(bundle)
    if not local_check.passed:
        code = (
            "E_ANCHOR_BUNDLE_HASH_MISMATCH"
            if any("$.hashReceipt" in err for err in local_check.errors)
            else "E_ANCHOR_BUNDLE_INVALID"
        )
        raise LayoutCdmImportError(
            code,
            "；".join(local_check.errors),
            details=local_check.to_dict(),
        )

    anchors = bundle.get("anchors") or {}
    # G6：生产来源隔离
    if not allow_non_production:
        non_prod = [
            f"{kind}:{item.get('id')} ({item.get('dataOrigin')})"
            for kind, items in anchors.items()
            for item in items
            if isinstance(item, dict) and item.get("dataOrigin") != "production"
        ]
        if non_prod:
            raise LayoutCdmImportError(
                "E_NON_PRODUCTION_FORBIDDEN",
                f"默认禁止将非生产来源主锚点导入 Layout 案例：{', '.join(non_prod)}",
                details={"nonProductionAnchors": non_prod},
            )

    raw_roles = anchors.get("ManufacturingRole") or []
    if not raw_roles:
        raise LayoutCdmImportError(
            "E_NO_ROLES",
            "AnchorBundle 中不含任何 ManufacturingRole，无法构建 Layout 案例",
        )
    raw_ops = anchors.get("OperationDefinition") or []
    raw_routes = anchors.get("BOPRoute") or []
    raw_materials = anchors.get("MaterialDefinition") or []
    raw_calendars = anchors.get("CalendarProfile") or []
    raw_demands = anchors.get("OrderDemand") or []
    domain_views = bundle.get("domainViews") or {}

    first_ts = (
        (raw_demands[0].get("createdAt") if raw_demands else None)
        or bundle.get("asOf")
        or _utc_now()
    )

    # --- 1) 转换主锚点（显式裁剪 sc-cdm 专有字段，补齐 Layout 必填字段） ---
    layout_roles: list[dict[str, Any]] = []
    role_rev_by_id: dict[str, str] = {}
    dropped_fields: list[dict[str, str]] = []
    for r in raw_roles:
        rid = str(r["id"])
        role_rev_by_id[rid] = str(r["revision"])
        if "siteRef" in r:
            dropped_fields.append({"kind": "ManufacturingRole", "id": rid, "field": "siteRef"})
        item = _strip_base(r)
        item.update(
            {
                "roleCode": _slug(r.get("roleCode") or rid),
                "displayName": str(r.get("displayName") or rid),
                "hierarchyScope": _normalize_hierarchy_scope(r.get("hierarchyScope"), rid),
                "spaceClass": str(r.get("spaceClass") or ("storage" if "inv" in rid else "workstation")),
                "capabilityTags": list(r.get("capabilityTags") or [f"cap-{_slug(rid)}"]),
            }
        )
        layout_roles.append(item)

    role_ids = [r["id"] for r in layout_roles]
    role_id_set = set(role_ids)

    layout_ops: list[dict[str, Any]] = []
    op_to_role: dict[str, str] = {}
    for op in raw_ops:
        oid = str(op["id"])
        for f in ("standardCycleTimeSec", "standardChangeoverSec", "standardYieldRate"):
            if f in op:
                dropped_fields.append({"kind": "OperationDefinition", "id": oid, "field": f})
        item = _strip_base(op)
        caps = list(op.get("requiredRoleCapabilities") or [f"cap-{_slug(oid)}"])
        item.update(
            {
                "operationCode": str(op.get("operationCode") or oid.upper()),
                "operationName": str(op.get("operationName") or oid),
                "requiredRoleCapabilities": caps,
                "standardRefs": list(op.get("standardRefs") or []),
            }
        )
        layout_ops.append(item)
        # 按 op-xxx → role-xxx 规则尝试关联角色
        candidate_role = oid.replace("op-", "role-", 1)
        if candidate_role in role_id_set:
            op_to_role[oid] = candidate_role

    layout_routes: list[dict[str, Any]] = []
    primary_sku = str(raw_routes[0].get("productCode")) if raw_routes and raw_routes[0].get("productCode") else None
    for rt in raw_routes:
        rt_id = str(rt["id"])
        for f in ("materialRef",):
            if f in rt:
                dropped_fields.append({"kind": "BOPRoute", "id": rt_id, "field": f})
        item = _strip_base(rt)
        clean_ops = []
        for step in rt.get("operations") or []:
            clean_ops.append(
                {
                    "sequenceNo": int(step["sequenceNo"]),
                    "operationRef": copy.deepcopy(step["operationRef"]),
                }
            )
            if "parallelGroup" in step or "predecessorOperationRefs" in step:
                dropped_fields.append({"kind": "BOPRoute.operations", "id": rt_id, "field": "parallelTopology"})
        item.update(
            {
                "routeCode": str(rt.get("routeCode") or rt_id.upper()),
                "productCode": str(rt.get("productCode") or primary_sku or "PRODUCT"),
                "operations": clean_ops,
            }
        )
        layout_routes.append(item)

    # 计划产量仅从 planning_scenario 视图或 OrderDemand × BOM 推导
    planned_volumes, volume_warnings = _resolve_planned_volumes(bundle)
    volume_provenance: list[dict[str, Any]] = []
    layout_materials: list[dict[str, Any]] = []
    mat_by_name: dict[str, str] = {}
    for m in raw_materials:
        mid = str(m["id"])
        for f in ("materialFamily", "baseUnit"):
            if f in m:
                dropped_fields.append({"kind": "MaterialDefinition", "id": mid, "field": f})
        vol, unit, src = planned_volumes[mid]
        volume_provenance.append(
            {
                "materialId": mid,
                "plannedVolumePerPeriod": vol,
                "periodUnit": unit,
                "provenance": src,
            }
        )
        item = _strip_base(m)
        item.update(
            {
                "materialCode": str(m.get("materialCode") or mid.upper()),
                "displayName": str(m.get("displayName") or mid),
                "materialClass": str(m.get("materialClass") or "wip"),
                "plannedVolumePerPeriod": float(vol),
                "periodUnit": unit,
            }
        )
        layout_materials.append(item)
        mat_by_name[item["displayName"]] = mid
    if primary_sku and layout_materials:
        mat_by_name.setdefault(primary_sku, layout_materials[0]["id"])

    # --- 2) 搬运设备与物流流线 ---
    handling_profiles: list[dict[str, Any]] = []
    eqp_id = "eqp-layout-handcart"
    if include_default_handling_fixture:
        handling_profiles.append(
            {
                "kind": "HandlingEquipmentProfile",
                "id": eqp_id,
                "revision": "rev-001",
                "dataOrigin": "synthetic_demo",
                "authorityStatus": "candidate_not_approved",
                "temporalGroup": "historical_current_state",
                "sourceSystem": "LAYOUT-ADAPTER-FIXTURE",
                "sourceRecordId": "FIXTURE-CART-01",
                "occurredAt": first_ts,
                "receivedAt": first_ts,
                "recordedAt": first_ts,
                "standardMapping": {
                    "sourceStandard": "Layout Planning Extension",
                    "standardEntity": "HandlingEquipmentProfile",
                    "mappingType": "enterprise_extension",
                },
                "profileCode": "layout-handcart",
                "displayName": "默认手推周转车（上游无搬运设备主数据时补齐）",
                "transportMode": "manual_cart",
                "ratedSpeedMps": 1.0,
                "pickUpDropOffTimeSec": 30.0,
                "defaultUnitLoad": 100.0,
                "effectivenessFactor": 1.0,
                "clearanceWidthM": 1.0,
                "clearanceHeightM": 1.8,
                "turningRadiusM": 1.0,
                "costModel": {"capitalCost": 0.0, "energyCostPerHr": 0.0, "laborCostPerHr": 60.0},
                "fleetAvailableQty": 1,
            }
        )

    layout_flows: list[dict[str, Any]] = []
    vsm_canvas = domain_views.get("vsm_canvas") if isinstance(domain_views, dict) else None
    default_mat_id = layout_materials[0]["id"] if layout_materials else None
    if isinstance(vsm_canvas, dict) and isinstance(vsm_canvas.get("vsm_flow_edges"), list):
        canvas_by_node = {
            str(rec.get("canvas_nodeId")): rec
            for rec in (vsm_canvas.get("records") or [])
            if isinstance(rec, dict) and rec.get("canvas_nodeId")
        }
        for edge in vsm_canvas["vsm_flow_edges"]:
            if edge.get("flowKind") not in ("push", "pull"):
                continue
            src = str(edge.get("source") or "")
            tgt = str(edge.get("target") or "")
            from_role = f"role-{_slug(src)}"
            to_role = f"role-{_slug(tgt)}"
            if from_role not in role_id_set or to_role not in role_id_set or not default_mat_id:
                continue
            prod_name = str(canvas_by_node.get(src, {}).get("vsm_productName") or "")
            mid = mat_by_name.get(prod_name, default_mat_id)
            layout_flows.append(
                {
                    "kind": "MaterialFlowSpec",
                    "id": f"flow-{_slug(src)}-to-{_slug(tgt)}",
                    "revision": "rev-001",
                    "dataOrigin": "production" if not allow_non_production else "simulation",
                    "authorityStatus": "candidate_not_approved",
                    "temporalGroup": "historical_current_state",
                    "sourceSystem": "CDM_UNS",
                    "sourceRecordId": f"vsm_canvas:edge/{edge.get('edgeId', src + '-' + tgt)}",
                    "occurredAt": first_ts,
                    "receivedAt": first_ts,
                    "recordedAt": first_ts,
                    "standardMapping": {
                        "sourceStandard": "Layout Planning Extension",
                        "standardEntity": "MaterialFlowSpec",
                        "mappingType": "enterprise_extension",
                    },
                    "flowCode": f"{_slug(src)}-to-{_slug(tgt)}",
                    "displayName": str(edge.get("label") or f"{src} -> {tgt}"),
                    "flowType": "process_routing",
                    "fromRoleRef": {"kind": "ManufacturingRole", "id": from_role, "revision": role_rev_by_id[from_role]},
                    "toRoleRef": {"kind": "ManufacturingRole", "id": to_role, "revision": role_rev_by_id[to_role]},
                    "fromPortId": "p-io",
                    "toPortId": "p-io",
                    "materialRef": {"kind": "MaterialDefinition", "id": mid, "revision": "rev-001"},
                    "partName": prod_name or mid,
                    "equipmentProfileRef": {"kind": "HandlingEquipmentProfile", "id": eqp_id, "revision": "rev-001"},
                    "flowFactor": 1.0,
                    "unitLoad": 100.0,
                }
            )
    elif raw_routes and default_mat_id:
        # 回退：按 BOPRoute 连续工序生成搬运流
        steps = raw_routes[0].get("operations") or []
        for idx in range(len(steps) - 1):
            src_op = str((steps[idx].get("operationRef") or {}).get("id") or "")
            tgt_op = str((steps[idx + 1].get("operationRef") or {}).get("id") or "")
            r_src = op_to_role.get(src_op)
            r_tgt = op_to_role.get(tgt_op)
            if not r_src or not r_tgt or r_src == r_tgt:
                continue
            layout_flows.append(
                {
                    "kind": "MaterialFlowSpec",
                    "id": f"flow-{_slug(r_src)}-to-{_slug(r_tgt)}",
                    "revision": "rev-001",
                    "dataOrigin": "production" if not allow_non_production else "simulation",
                    "authorityStatus": "candidate_not_approved",
                    "temporalGroup": "historical_current_state",
                    "sourceSystem": "CDM_UNS",
                    "sourceRecordId": f"bop_route:{raw_routes[0].get('id')}#{idx}",
                    "occurredAt": first_ts,
                    "receivedAt": first_ts,
                    "recordedAt": first_ts,
                    "standardMapping": {
                        "sourceStandard": "Layout Planning Extension",
                        "standardEntity": "MaterialFlowSpec",
                        "mappingType": "enterprise_extension",
                    },
                    "flowCode": f"{_slug(r_src)}-to-{_slug(r_tgt)}",
                    "displayName": f"{r_src} -> {r_tgt}",
                    "flowType": "process_routing",
                    "fromRoleRef": {"kind": "ManufacturingRole", "id": r_src, "revision": role_rev_by_id[r_src]},
                    "toRoleRef": {"kind": "ManufacturingRole", "id": r_tgt, "revision": role_rev_by_id[r_tgt]},
                    "fromPortId": "p-io",
                    "toPortId": "p-io",
                    "materialRef": {"kind": "MaterialDefinition", "id": default_mat_id, "revision": "rev-001"},
                    "partName": default_mat_id,
                    "equipmentProfileRef": {"kind": "HandlingEquipmentProfile", "id": eqp_id, "revision": "rev-001"},
                    "flowFactor": 1.0,
                    "unitLoad": 100.0,
                }
            )

    layout_anchors = {
        "schemaVersion": "0.1.0",
        "manufacturingRoles": layout_roles,
        "physicalAssets": [],
        "bopRoutes": layout_routes,
        "operationDefinitions": layout_ops,
        "materialDefinitions": layout_materials,
        "handlingEquipmentProfiles": handling_profiles,
        "materialFlowSpecs": layout_flows,
        "spatialConstraintRules": [],
        "zoneObservations": [],
        "evaluatorProfiles": [],
        "canonicalRelations": [],
    }

    # --- 3) 优先保留上游原生 layout_2d 几何视图，否则生成确定性网格基线 ---
    native_layout = domain_views.get("layout_2d") if isinstance(domain_views, dict) else None
    if isinstance(native_layout, dict) and isinstance(native_layout.get("placements"), list):
        layout_2d = copy.deepcopy(native_layout)
        layout_2d["schemaVersion"] = "0.1.0"
        layout_2d_source = "bundle.domainViews.layout_2d"
    else:
        layout_2d = _build_layout_2d_fallback(role_ids)
        layout_2d_source = "derived_grid_baseline"

    period_work_hours = float(raw_calendars[0].get("effectiveHoursPerDay") or 16.0) if raw_calendars else 16.0
    case_dir = Path(output_dir) / case_id
    scenario_dir = case_dir / "scenarios" / scenario_id
    case_dir.mkdir(parents=True, exist_ok=True)
    (scenario_dir / "views").mkdir(parents=True, exist_ok=True)

    case_yaml = {
        "caseId": case_id,
        "caseName": case_name or f"CDM_UNS 导入案例 ({bundle.get('siteId')})",
        "schemaVersion": "0.1.0",
        "industry": "discrete_manufacturing",
        "dataOrigin": "production" if not allow_non_production else "simulation",
        "unitSystem": "SI",
        "lengthUnit": "m",
        "areaUnit": "m2",
        "timeUnit": "s",
        "evaluationPeriod": "per_day",
        "periodWorkHours": period_work_hours,
        "periodsPerYear": 250,
        "targetUtilization": 0.85,
        "subjectiveModeDefault": "normalized",
        "description": f"由 BL-006 Layout 边界适配器从 AnchorBundle (siteId={bundle.get('siteId')}) 生成。",
    }
    (case_dir / "case.yaml").write_text(
        yaml.safe_dump(case_yaml, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    _dump_json(case_dir / "anchors.json", layout_anchors)

    scenario_yaml = {
        "scenarioId": scenario_id,
        "scenarioName": f"{case_name or case_id} 基线情景",
        "scenarioType": "baseline",
        "authorityStatus": "candidate_not_approved",
        "temporalGroup": "historical_current_state",
        "dataOrigin": "production" if not allow_non_production else "simulation",
        "parentScenarioId": None,
        "description": f"由 BL-006 Layout 边界适配器生成；layout_2d 来源：{layout_2d_source}。",
    }
    (scenario_dir / "scenario.yaml").write_text(
        yaml.safe_dump(scenario_yaml, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )

    assumptions_doc = {
        "schemaVersion": "0.1.0",
        "assumptions": [
            {
                "assumptionId": f"asm-layout-{_slug(case_id)}-import",
                "assumptionKey": "conceptualLayoutImportBaseline",
                "category": "other",
                "value": period_work_hours,
                "unit": "h/period",
                "authorityStatus": "candidate_not_approved",
                "temporalGroup": "projected_suggestion",
                "dataOrigin": "simulation" if allow_non_production else "production",
                "rationale": f"本案例 layout_2d（来源：{layout_2d_source}）与搬运设备默认参数在正式现场测量前保持未批准候选状态。",
            }
        ],
    }
    _dump_json(case_dir / "assumptions.json", assumptions_doc)
    _dump_json(scenario_dir / "views" / "layout_2d.json", layout_2d)

    # --- 4) 生成 Layout 外部编号映射与回执，并调用 Layout 契约校验 ---
    layout_maps = [
        {
            "externalSystem": DEFAULT_EXTERNAL_SYSTEM,
            "externalId": f"{case_id}:role:{r['id']}",
            "externalVersion": "0.1.0",
            "mappingRef": f"layout:{case_id}/anchors.json#manufacturingRoles/{r['id']}",
            "targetRef": {
                "kind": "ManufacturingRole",
                "id": r["id"],
                "revision": role_rev_by_id[r["id"]],
            },
            "status": "ACTIVE",
        }
        for r in layout_roles
    ]
    lookup = ExternalIdLookup.from_records(layout_maps)

    issues = validate_case_directory(case_dir)
    if issues:
        raise LayoutCdmImportError(
            "E_LAYOUT_CASE_INVALID",
            f"生成的 Layout 案例包未通过契约校验（{len(issues)} 项问题）",
            details={"issues": [str(i) for i in issues]},
        )

    receipt = {
        "caseId": case_id,
        "caseDir": str(case_dir),
        "scenarioId": scenario_id,
        "sourceSiteId": bundle.get("siteId"),
        "sourceAsOf": bundle.get("asOf"),
        "sourceHashReceipt": bundle.get("hashReceipt"),
        "layout2dSource": layout_2d_source,
        "plannedVolumeProvenance": volume_provenance,
        "droppedFields": dropped_fields,
        "warnings": volume_warnings,
        "externalIdMaps": lookup.to_records(),
        "validationIssuesCount": 0,
    }
    _dump_json(case_dir / "cdm_uns_import_receipt.json", receipt)
    return receipt


def fetch_and_import_anchor_bundle(
    client: CdmUnsReadonlyClient,
    *,
    site_id: str,
    output_dir: Path,
    case_id: str,
    temporal_group: str = "historical_current_state",
    as_of: str | None = None,
    allow_non_production: bool = False,
    case_name: str | None = None,
    scenario_id: str = "s01_baseline",
) -> dict[str, Any]:
    """模式 A 在线入口：经轻客户端拉取并离线验签，再导入为 Layout 案例包。"""
    bundle = client.fetch_anchor_bundle(
        site_id=site_id,
        temporal_group=temporal_group,
        as_of=as_of,
        allow_non_production=allow_non_production,
        verify_local=True,
    )
    return import_anchor_bundle_to_layout_case(
        bundle,
        output_dir,
        case_id=case_id,
        case_name=case_name,
        scenario_id=scenario_id,
        allow_non_production=allow_non_production,
    )


def export_layout_simulation_bundle(
    source_bundle: dict[str, Any],
    case_dir: Path,
    *,
    evaluation_summary: dict[str, Any] | None = None,
    scenario_id: str = "s01_baseline",
) -> dict[str, Any]:
    """模式 D 回流：输出更新后的 `layout_2d` 与带 `simulation` 标识的假设，严禁改写主锚点。"""
    out_bundle = copy.deepcopy(source_bundle)
    layout_2d_path = Path(case_dir) / "scenarios" / scenario_id / "views" / "layout_2d.json"
    if not layout_2d_path.is_file():
        raise LayoutCdmImportError("E_LAYOUT_VIEW_MISSING", f"未找到 {layout_2d_path}")
    layout_2d_doc = json.loads(layout_2d_path.read_text(encoding="utf-8"))
    layout_2d_doc["viewDomain"] = "layout_2d"

    domain_views = dict(out_bundle.get("domainViews") or {})
    domain_views["layout_2d"] = layout_2d_doc
    out_bundle["domainViews"] = domain_views

    base_assumptions_raw = out_bundle.get("assumptions")
    if isinstance(base_assumptions_raw, dict) and isinstance(base_assumptions_raw.get("assumptions"), list):
        asm_list = copy.deepcopy(base_assumptions_raw["assumptions"])
    elif isinstance(base_assumptions_raw, list):
        asm_list = copy.deepcopy(base_assumptions_raw)
    else:
        asm_list = []

    asm_list.append(
        {
            "assumptionId": f"asm-layout-eval-{scenario_id}",
            "assumptionKey": "conceptualLayoutEvaluation",
            "dataOrigin": "simulation",
            "authorityStatus": "candidate_not_approved",
            "temporalGroup": "projected_suggestion",
            "scenarioId": scenario_id,
            "evaluationSummary": copy.deepcopy(evaluation_summary or {}),
        }
    )
    assumptions_doc = {
        "schemaVersion": "0.3.0",
        "assumptions": asm_list,
    }
    out_bundle["assumptions"] = assumptions_doc
    out_bundle["hashReceipt"] = build_hash_receipt(
        out_bundle["anchors"],
        assumptions=assumptions_doc,
        domain_views=domain_views,
        envelope=out_bundle,
    )

    check = verify_anchor_bundle_local(out_bundle)
    if not check.passed:
        raise LayoutCdmImportError(
            "E_SIMULATION_BUNDLE_INVALID",
            "；".join(check.errors),
            details=check.to_dict(),
        )
    return out_bundle
