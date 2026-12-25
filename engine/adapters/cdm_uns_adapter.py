"""阶段 4A-1：`CDM_UNS` 静态快照只读适配器（零网络、纯文件级、白名单封口）。

- 输入：上游 `CDM_UNS` 导出的标准 `.json` 静态快照（**不直连**任何线上数据库或 MQTT/UNS Broker）；
- 输出：本平台纯主锚点集合（`anchors.json`）+ 平面布局草稿 + 结构化映射覆盖率报告；
- 严守白名单封口：未识别集合记入 ``skippedCollections``，对象内未消费字段记入 ``ignoredFields``，
  缺少必填属性而无法映射的对象记入 ``skippedItems``，一律不写入主锚点；
- 溯源：``sourceSystem="cdm-uns-snapshot"``、``sourceRecordId`` 保留上游原始 ID、
  ``standardMapping.sourceStandard`` 优先保留上游声明（缺省 ``ISA-95 / CDM_UNS``）；
- 权威状态：``authorityStatus`` 最高 ``field_verified``，凡有默认值补齐项的对象一律降为
  ``candidate_not_approved``（严禁 ``approved``）。
"""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.contracts import validate_anchors, validate_assumptions, validate_view
from engine.parsers.case_builder import (
    BASELINE_SCENARIO_ID,
    CASE_ID_PATTERN,
    CLEARANCE_DEFAULTS,
    DATA_ORIGINS,
    DEFAULT_REVISION,
    DEFAULT_ROLE_HEIGHT_M,
    DEFAULT_ROLE_LENGTH_M,
    DEFAULT_ROLE_WIDTH_M,
    EVALUATION_PERIODS,
    RULE_EXPLANATION_DEFAULTS,
    CaseConflictError,
    IdRegistry,
    StagingSpaceError,
    base_entity,
    build_case_meta,
    build_scenario_meta,
    case_files,
    compose_layout_with_staging,
    empty_anchors,
    empty_assumptions,
    initial_receipt_summary,
    slugify,
    update_workspace_case_anchors,
    write_case_package,
)

SOURCE_SYSTEM = "cdm-uns-snapshot"
DEFAULT_SOURCE_STANDARD = "ISA-95 / CDM_UNS"
TEMPORAL_GROUP_DEFAULT = "historical_current_state"
MAX_SNAPSHOT_BYTES = 5 * 1024 * 1024
DEFAULT_HIERARCHY_VALUE = "unspecified"
DEFAULT_FLOOR_WIDTH_M = 40.0
DEFAULT_FLOOR_LENGTH_M = 24.0
IMPORT_MODES: tuple[str, ...] = ("create_case", "update_anchors")

ROLE_COLLECTIONS: tuple[str, ...] = ("equipment", "workUnits", "workCenters", "locations")
MATERIAL_COLLECTIONS: tuple[str, ...] = ("materials", "products")
EQUIPMENT_COLLECTIONS: tuple[str, ...] = ("materialHandlingEquipment", "transporters")
ROUTE_COLLECTIONS: tuple[str, ...] = ("bopRoutes", "routings")
OPERATION_COLLECTIONS: tuple[str, ...] = ("operations",)
FLOW_COLLECTIONS: tuple[str, ...] = ("materialFlows", "fromToTrips")
CONSTRAINT_COLLECTIONS: tuple[str, ...] = ("constraints", "safetyRules")
META_KEYS: tuple[str, ...] = (
    "snapshotId",
    "caseId",
    "caseName",
    "name",
    "exportedAt",
    "generatedAt",
    "source",
    "sourceSystem",
    "standard",
    "standardMapping",
    "version",
    "schemaVersion",
    "meta",
    "metadata",
    "description",
    "dataOrigin",
    "floor",
    "floorPlan",
    "site",
)
RECOGNIZED_COLLECTIONS: tuple[str, ...] = (
    ROLE_COLLECTIONS
    + MATERIAL_COLLECTIONS
    + EQUIPMENT_COLLECTIONS
    + ROUTE_COLLECTIONS
    + OPERATION_COLLECTIONS
    + FLOW_COLLECTIONS
    + CONSTRAINT_COLLECTIONS
)

SPACE_CLASS_ALIASES: dict[str, str] = {
    "workstation": "workstation",
    "work_center": "workstation",
    "workcenter": "workstation",
    "work_centre": "workstation",
    "machine": "workstation",
    "equipment": "workstation",
    "cell": "workstation",
    "storage": "storage",
    "warehouse": "storage",
    "store": "storage",
    "rack": "storage",
    "dock": "dock",
    "dock_door": "dock",
    "loading_dock": "dock",
    "receiving": "dock",
    "shipping": "dock",
    "buffer": "buffer",
    "wip_buffer": "buffer",
    "staging": "buffer",
    "queue": "buffer",
    "inspection": "inspection",
    "qc": "inspection",
    "qa": "inspection",
    "test": "inspection",
    "utility": "utility",
    "office": "utility",
    "auxiliary": "utility",
    "support": "utility",
    "maintenance": "utility",
}
MATERIAL_CLASS_ALIASES: dict[str, str] = {
    "finished_good": "finished_good",
    "finished": "finished_good",
    "fg": "finished_good",
    "wip": "wip",
    "work_in_progress": "wip",
    "semi_finished": "wip",
    "raw_material": "raw_material",
    "raw": "raw_material",
    "rm": "raw_material",
    "sku": "sku",
    "stock_keeping_unit": "sku",
}
TRANSPORT_MODE_ALIASES: dict[str, str] = {
    "manual_cart": "manual_cart",
    "manualcart": "manual_cart",
    "hand_cart": "manual_cart",
    "trolley": "manual_cart",
    "pallet_jack": "pallet_jack",
    "palletjack": "pallet_jack",
    "hand_pallet_truck": "pallet_jack",
    "forklift": "forklift",
    "fork_lift": "forklift",
    "agv": "agv",
    "amr": "agv",
    "conveyor": "conveyor",
    "belt_conveyor": "conveyor",
    "crane": "crane",
    "overhead_crane": "crane",
    "pedestrian": "pedestrian",
    "walk": "pedestrian",
    "operator": "pedestrian",
}
FLOW_TYPE_ALIASES: dict[str, str] = {
    "process_routing": "process_routing",
    "process": "process_routing",
    "routing": "process_routing",
    "route": "process_routing",
    "from_to_trip": "from_to_trip",
    "from_to": "from_to_trip",
    "trip": "from_to_trip",
    "transport": "from_to_trip",
    "subjective_opinion": "subjective_opinion",
    "subjective": "subjective_opinion",
    "opinion": "subjective_opinion",
    "closeness": "subjective_opinion",
}
RULE_CATEGORY_ALIASES: dict[str, str] = {
    "safety_separation": "safety_separation",
    "safety": "safety_separation",
    "separation": "safety_separation",
    "contamination": "contamination",
    "cleanliness": "contamination",
    "noise_heat_vibration": "noise_heat_vibration",
    "noise": "noise_heat_vibration",
    "vibration": "noise_heat_vibration",
    "heat": "noise_heat_vibration",
    "fire_code": "fire_code",
    "fire": "fire_code",
    "process_proximity": "process_proximity",
    "proximity": "process_proximity",
    "process": "process_proximity",
}
SEVERITY_ALIASES: dict[str, str] = {
    "hard_gate": "hard_gate",
    "hard": "hard_gate",
    "blocking": "hard_gate",
    "critical": "hard_gate",
    "mandatory": "hard_gate",
    "warning": "warning",
    "soft": "warning",
    "advisory": "warning",
}
DISTANCE_BASIS_ALIASES: dict[str, str] = {
    "edge_to_edge": "edge_to_edge",
    "edge": "edge_to_edge",
    "clearance": "edge_to_edge",
    "center_to_center": "center_to_center",
    "center": "center_to_center",
    "centre_to_centre": "center_to_center",
}
CALIBRATION_ALIASES: dict[str, str] = {
    "valid": "VALID",
    "ok": "VALID",
    "due": "DUE",
    "due_soon": "DUE",
    "expired": "EXPIRED",
    "overdue": "EXPIRED",
    "not_required": "NOT_REQUIRED",
    "none": "NOT_REQUIRED",
    "n_a": "NOT_REQUIRED",
}
CLOSENESS_GRADES: tuple[str, ...] = ("A", "E", "I", "O", "U", "X")


class CdmUnsError(Exception):
    """快照文件级错误（大小 / 解析 / 结构），由接口层转 400 或 413。"""

    def __init__(self, message: str, *, error_code: str = "INVALID_SNAPSHOT"):
        super().__init__(message)
        self.error_code = error_code


def _norm(value: Any) -> str:
    text = str(value or "").strip().lower()
    for char in (" ", "-", "/", "."):
        text = text.replace(char, "_")
    while "__" in text:
        text = text.replace("__", "_")
    return text.strip("_")


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _alias(value: Any, aliases: Mapping[str, str], default: str | None) -> tuple[str | None, bool]:
    """返回 ``(枚举值, 是否命中别名表)``；未命中时返回 ``(default, False)``。"""
    key = _norm(value)
    if not key:
        return default, False
    if key in aliases:
        return aliases[key], True
    return default, False


@dataclass
class _Tracker:
    """映射过程的结构化统计（默认值补齐 / 忽略字段 / 跳过集合与对象 / 中文问题）。"""

    defaulted_fields: set[str] = field(default_factory=set)
    ignored_fields: set[str] = field(default_factory=set)
    skipped_collections: list[dict[str, Any]] = field(default_factory=list)
    skipped_items: list[dict[str, Any]] = field(default_factory=list)
    issues: list[dict[str, Any]] = field(default_factory=list)

    def default(self, path: str) -> None:
        self.defaulted_fields.add(path)

    def ignore(self, path: str) -> None:
        self.ignored_fields.add(path)

    def skip_collection(self, name: str, item_count: int, reason: str) -> None:
        self.skipped_collections.append({"collection": name, "itemCount": item_count, "reason": reason})

    def skip_item(self, collection: str, upstream_id: str, reason: str) -> None:
        self.skipped_items.append({"collection": collection, "upstreamId": upstream_id, "reason": reason})
        self.issue("warning", collection, upstream_id, reason)

    def issue(self, severity: str, collection: str, upstream_id: str, message: str, field_name: str = "") -> None:
        self.issues.append(
            {
                "collection": collection,
                "upstreamId": upstream_id,
                "field": field_name,
                "severity": severity,
                "message": message,
            }
        )


class _Item:
    """单个上游对象包装：按别名取值并登记已消费键，未消费键在 :meth:`finish` 记入忽略清单。"""

    def __init__(self, collection: str, raw: Any, tracker: _Tracker, index: int) -> None:
        self.collection = collection
        self.raw: dict[str, Any] = dict(raw) if isinstance(raw, Mapping) else {}
        self.tracker = tracker
        self.index = index
        self.consumed: set[str] = set()
        self.upstream_id = self._first_text(("id", "code", "uid", "key", "name")) or f"{collection}#{index}"

    def _first_text(self, names: Sequence[str]) -> str:
        for name in names:
            if name in self.raw and self.raw[name] is not None:
                return str(self.raw[name]).strip()
        return ""

    def get(self, *names: str, default: Any = None) -> Any:
        for name in names:
            if name in self.raw:
                self.consumed.add(name)
                return self.raw[name]
        return default

    def text(self, *names: str, default: str = "") -> str:
        value = self.get(*names, default=None)
        if value is None:
            return default
        return str(value).strip()

    def number(self, *names: str) -> float | None:
        return _num(self.get(*names, default=None))

    def mapping(self, *names: str) -> dict[str, Any]:
        value = self.get(*names, default=None)
        return dict(value) if isinstance(value, Mapping) else {}

    def sequence(self, *names: str) -> list[Any]:
        value = self.get(*names, default=None)
        if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
            return list(value)
        return []

    def finish(self) -> None:
        for key in sorted(set(self.raw) - self.consumed):
            self.tracker.ignore(f"{self.collection}.{key}")


class _Converter:
    """把 `CDM_UNS` 快照单向映射为本平台主锚点集合。"""

    def __init__(self, snapshot: Mapping[str, Any]) -> None:
        self.snapshot = dict(snapshot)
        self.tracker = _Tracker()
        self.registry = IdRegistry()
        self.anchors = empty_anchors()
        self.assumptions = empty_assumptions()
        self.role_lookup: dict[str, str] = {}
        self.material_lookup: dict[str, str] = {}
        self.equipment_lookup: dict[str, str] = {}
        self.evaluator_lookup: dict[str, str] = {}
        self.operation_lookup: dict[str, str] = {}
        self.role_specs: list[dict[str, Any]] = []
        self.has_direct_flows = False

        declared = self.snapshot.get("standardMapping")
        declared_standard = ""
        if isinstance(declared, Mapping):
            declared_standard = str(declared.get("sourceStandard") or "").strip()
        self.source_standard = declared_standard or str(self.snapshot.get("standard") or "").strip() or (
            DEFAULT_SOURCE_STANDARD
        )
        raw_origin = _norm(self.snapshot.get("dataOrigin"))
        self.data_origin = raw_origin if raw_origin in DATA_ORIGINS else "production"

    # -- 基础工具 ---------------------------------------------------------

    def _entity(
        self,
        kind: str,
        entity_id: str,
        *,
        source_record_id: str,
        standard_entity: str,
        mapping_type: str,
        defaulted: bool,
    ) -> dict[str, Any]:
        entity = base_entity(
            kind,
            entity_id,
            data_origin=self.data_origin,
            authority_status="candidate_not_approved" if defaulted else "field_verified",
            temporal_group=TEMPORAL_GROUP_DEFAULT,
            source_system=SOURCE_SYSTEM,
            source_record_id=source_record_id,
            standard_entity=standard_entity,
            source_standard=self.source_standard,
        )
        entity["standardMapping"]["mappingType"] = mapping_type
        return entity

    @staticmethod
    def _reference(kind: str, entity_id: str) -> dict[str, str]:
        return {"kind": kind, "id": entity_id, "revision": DEFAULT_REVISION}

    def _register(self, lookup: dict[str, str], keys: Collection[str], entity_id: str) -> None:
        for key in keys:
            text = str(key or "").strip()
            if text:
                lookup.setdefault(text, entity_id)
                lookup.setdefault(text.lower(), entity_id)

    @staticmethod
    def _resolve(lookup: Mapping[str, str], raw: str) -> str | None:
        text = str(raw or "").strip()
        if not text:
            return None
        return lookup.get(text) or lookup.get(text.lower())

    def _collection(self, name: str) -> list[Any]:
        value = self.snapshot.get(name)
        if value is None:
            return []
        if isinstance(value, Mapping):
            return [value]
        if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
            return list(value)
        return []

    # -- 工位与物理资产 ---------------------------------------------------

    def convert_roles(self) -> None:
        for collection in ROLE_COLLECTIONS:
            for index, raw in enumerate(self._collection(collection), start=1):
                self._convert_role(collection, raw, index)

    def _convert_role(self, collection: str, raw: Any, index: int) -> None:
        item = _Item(collection, raw, self.tracker, index)
        name = item.text("name", "displayName", "label")
        code_raw = item.text("code", "id", "roleCode", "equipmentCode", "workUnitCode")
        if not name and not code_raw:
            self.tracker.skip_item(collection, item.upstream_id, "缺少名称与编码，无法映射为工位。")
            item.finish()
            return

        role_code = self.registry.unique(slugify(code_raw or name, fallback="role"))
        role_id = f"role-{role_code}"
        defaulted = False

        space_class, matched = _alias(item.text("class", "type", "spaceClass"), SPACE_CLASS_ALIASES, "workstation")
        if not matched:
            defaulted = True
            self.tracker.default(f"{collection}.spaceClass")

        hierarchy_raw = item.mapping("hierarchy", "isa95Scope", "scope")
        hierarchy: dict[str, str] = {}
        for key, aliases in (
            ("enterprise", ("enterprise", "company", "organization")),
            ("site", ("site", "plant", "factory")),
            ("area", ("area", "shop", "workshop", "department")),
            ("workCenter", ("workCenter", "work_center", "line", "cell")),
            ("workUnit", ("workUnit", "work_unit", "unit")),
        ):
            value = ""
            for alias in aliases:
                if alias in hierarchy_raw and hierarchy_raw[alias] is not None:
                    value = str(hierarchy_raw[alias]).strip()
                    break
            if not value:
                value = item.text(*aliases)
            if not value:
                value = role_code if key == "workUnit" else DEFAULT_HIERARCHY_VALUE
                defaulted = True
                self.tracker.default(f"{collection}.hierarchyScope.{key}")
            hierarchy[key] = slugify(value)

        tags = [str(tag).strip() for tag in item.sequence("capabilities", "capabilityTags", "skills") if str(tag).strip()]

        dims = item.mapping("footprint", "dimensions", "size", "footprintM")
        width = _num(dims.get("widthM", dims.get("width"))) or item.number("widthM", "width")
        length = _num(dims.get("lengthM", dims.get("length"))) or item.number("lengthM", "length")
        if width is None or width <= 0:
            width = DEFAULT_ROLE_WIDTH_M
            defaulted = True
            self.tracker.default(f"{collection}.footprint.widthM")
        if length is None or length <= 0:
            length = DEFAULT_ROLE_LENGTH_M
            defaulted = True
            self.tracker.default(f"{collection}.footprint.lengthM")

        height = item.number("heightM", "height")
        if height is None or height < 0:
            height = DEFAULT_ROLE_HEIGHT_M
            defaulted = True
            self.tracker.default(f"{collection}.heightM")

        position = item.mapping("position", "location", "coordinates", "center", "centre")
        pos_x = _num(position.get("x", position.get("posX")))
        pos_y = _num(position.get("y", position.get("posY")))
        if pos_x is None:
            pos_x = item.number("x", "posX")
        if pos_y is None:
            pos_y = item.number("y", "posY")

        rotation = item.number("rotationDeg", "rotation") or 0.0
        locked_raw = item.get("isLocked", "locked", default=False)
        is_locked = bool(locked_raw) if not isinstance(locked_raw, str) else _norm(locked_raw) in ("true", "yes", "1")

        entity = self._entity(
            "ManufacturingRole",
            role_id,
            source_record_id=item.upstream_id,
            standard_entity="HierarchyScope / EquipmentRole",
            mapping_type="direct",
            defaulted=defaulted,
        )
        role: dict[str, Any] = {
            **entity,
            "roleCode": role_code,
            "displayName": name or code_raw or role_code,
            "hierarchyScope": hierarchy,
            "spaceClass": space_class or "workstation",
        }
        if tags:
            role["capabilityTags"] = tags
        self.anchors["manufacturingRoles"].append(role)
        self._register(
            self.role_lookup,
            {name, code_raw, role_code, role_id, item.upstream_id},
            role_id,
        )
        self.role_specs.append(
            {
                "roleId": role_id,
                "displayName": role["displayName"],
                "widthM": width,
                "lengthM": length,
                "posX": pos_x,
                "posY": pos_y,
                "rotationDeg": rotation,
                "heightM": height,
                "isLocked": is_locked,
            }
        )

        self._convert_asset(collection, item, role_code)
        item.finish()

    def _convert_asset(self, collection: str, item: _Item, role_code: str) -> None:
        serial = item.text("assetSerialNumber", "serialNumber", "assetNumber", "serial")
        model = item.text("modelName", "model")
        manufacturer = item.text("manufacturer", "vendor", "maker")
        if not (serial or model or manufacturer):
            return

        defaulted = False
        asset_serial = serial or f"{role_code}-asset"
        if not serial:
            defaulted = True
            self.tracker.default(f"{collection}.assetSerialNumber")
        asset_class = item.text("assetClass") or item.text("class", "type") or "equipment"
        if not item.text("assetClass"):
            defaulted = True
            self.tracker.default(f"{collection}.assetClass")
        calibration, matched = _alias(
            item.text("calibrationStatus", "calibration"),
            CALIBRATION_ALIASES,
            "NOT_REQUIRED",
        )
        if not matched:
            defaulted = True
            self.tracker.default(f"{collection}.calibrationStatus")

        asset_id = f"asset-{self.registry.unique(slugify(asset_serial, fallback='asset'))}"
        entity = self._entity(
            "PhysicalAsset",
            asset_id,
            source_record_id=item.upstream_id,
            standard_entity="PhysicalAsset",
            mapping_type="profile_subset",
            defaulted=defaulted,
        )
        asset: dict[str, Any] = {
            **entity,
            "assetSerialNumber": asset_serial,
            "assetClass": asset_class,
            "calibrationStatus": calibration or "NOT_REQUIRED",
        }
        if manufacturer:
            asset["manufacturer"] = manufacturer
        if model:
            asset["modelName"] = model
        self.anchors["physicalAssets"].append(asset)

    # -- 物料 -------------------------------------------------------------

    def convert_materials(self) -> None:
        for collection in MATERIAL_COLLECTIONS:
            for index, raw in enumerate(self._collection(collection), start=1):
                item = _Item(collection, raw, self.tracker, index)
                name = item.text("name", "displayName", "label")
                code_raw = item.text("code", "id", "materialCode", "productCode", "sku")
                if not name and not code_raw:
                    self.tracker.skip_item(collection, item.upstream_id, "缺少名称与编码，无法映射为物料。")
                    item.finish()
                    continue

                defaulted = False
                material_code = code_raw or slugify(name, fallback="mat")
                material_id = f"mat-{self.registry.unique(slugify(code_raw or name, fallback='mat'))}"
                material_class, matched = _alias(
                    item.text("category", "materialClass", "class", "type"),
                    MATERIAL_CLASS_ALIASES,
                    "wip",
                )
                if not matched:
                    defaulted = True
                    self.tracker.default(f"{collection}.materialClass")

                volume = item.number("plannedQty", "plannedVolumePerPeriod", "plannedVolume", "quantity")
                if volume is None or volume < 0:
                    volume = 0.0
                    defaulted = True
                    self.tracker.default(f"{collection}.plannedVolumePerPeriod")

                period_unit = _norm(item.text("periodUnit", "period"))
                if period_unit not in EVALUATION_PERIODS:
                    period_unit = "per_day"
                    defaulted = True
                    self.tracker.default(f"{collection}.periodUnit")

                entity = self._entity(
                    "MaterialDefinition",
                    material_id,
                    source_record_id=item.upstream_id,
                    standard_entity="MaterialDefinition",
                    mapping_type="direct",
                    defaulted=defaulted,
                )
                material: dict[str, Any] = {
                    **entity,
                    "materialCode": material_code,
                    "displayName": name or code_raw or material_code,
                    "materialClass": material_class or "wip",
                    "plannedVolumePerPeriod": volume,
                    "periodUnit": period_unit,
                }
                unit_weight = item.number("unitWeightKg", "unitWeight", "weightKg")
                if unit_weight is not None and unit_weight >= 0:
                    material["unitWeightKg"] = unit_weight
                elif unit_weight is not None:
                    self.tracker.issue(
                        "warning",
                        collection,
                        item.upstream_id,
                        f"单件重为负数（{unit_weight}），已忽略该字段。",
                        "unitWeightKg",
                    )
                subjective_weight = item.number("subjectiveWeight")
                if subjective_weight is not None and subjective_weight >= 0:
                    material["subjectiveWeight"] = subjective_weight
                self.anchors["materialDefinitions"].append(material)
                self._register(
                    self.material_lookup,
                    {name, code_raw, material_code, material_id, item.upstream_id},
                    material_id,
                )
                item.finish()

    # -- 搬运设备 ---------------------------------------------------------

    def convert_equipment(self) -> None:
        for collection in EQUIPMENT_COLLECTIONS:
            for index, raw in enumerate(self._collection(collection), start=1):
                item = _Item(collection, raw, self.tracker, index)
                name = item.text("name", "displayName", "label")
                code_raw = item.text("code", "id", "profileCode", "equipmentCode")
                if not name and not code_raw:
                    self.tracker.skip_item(collection, item.upstream_id, "缺少名称与编码，无法映射为搬运设备。")
                    item.finish()
                    continue

                defaulted = False
                profile_code = self.registry.unique(slugify(code_raw or name, fallback="eqp"))
                profile_id = f"eqp-{profile_code}"
                mode, matched = _alias(
                    item.text("transportMode", "mode", "type"),
                    TRANSPORT_MODE_ALIASES,
                    "manual_cart",
                )
                if not matched:
                    defaulted = True
                    self.tracker.default(f"{collection}.transportMode")
                mode = mode or "manual_cart"
                default_width, default_height, default_turning = CLEARANCE_DEFAULTS.get(mode, (1.5, 2.0, 1.5))

                def pick(field_names: Sequence[str], fallback: float, *, positive: bool = False) -> float:
                    nonlocal defaulted
                    value = item.number(*field_names)
                    if value is None or (positive and value <= 0) or (not positive and value < 0):
                        defaulted = True
                        self.tracker.default(f"{collection}.{field_names[0]}")
                        return fallback
                    return value

                speed = pick(("ratedSpeedMps", "speedMps", "speed"), 1.0, positive=True)
                handling = pick(("pickUpDropOffTimeSec", "handlingTimeSec", "loadUnloadSec"), 0.0)
                unit_load = pick(("defaultUnitLoad", "unitLoad", "capacity", "payload"), 1.0, positive=True)
                effectiveness = item.number("effectivenessFactor", "effectiveness", "efficiency")
                if effectiveness is None or not 0 < effectiveness <= 1:
                    effectiveness = 0.85
                    defaulted = True
                    self.tracker.default(f"{collection}.effectivenessFactor")
                clearance_width = pick(("clearanceWidthM", "clearanceWidth", "aisleWidthM"), default_width, positive=True)
                clearance_height = pick(
                    ("clearanceHeightM", "clearanceHeight", "heightLimitM"),
                    default_height,
                    positive=True,
                )
                turning = pick(("turningRadiusM", "turningRadius"), default_turning)
                fleet = pick(("fleetAvailableQty", "fleetQty", "quantity", "count"), 0.0)

                cost_raw = item.mapping("costModel", "cost")
                costs: dict[str, float] = {}
                for field_name, key in (
                    ("capitalCost", "capitalCost"),
                    ("energyCostPerHr", "energyCostPerHr"),
                    ("laborCostPerHr", "laborCostPerHr"),
                ):
                    value = _num(cost_raw.get(field_name))
                    if value is None:
                        value = item.number(field_name)
                    if value is None or value < 0:
                        value = 0.0
                        defaulted = True
                        self.tracker.default(f"{collection}.costModel.{field_name}")
                    costs[key] = value

                entity = self._entity(
                    "HandlingEquipmentProfile",
                    profile_id,
                    source_record_id=item.upstream_id,
                    standard_entity="HandlingEquipmentProfile",
                    mapping_type="direct",
                    defaulted=defaulted,
                )
                profile: dict[str, Any] = {
                    **entity,
                    "profileCode": profile_code,
                    "displayName": name or code_raw or profile_code,
                    "transportMode": mode,
                    "ratedSpeedMps": speed,
                    "pickUpDropOffTimeSec": handling,
                    "defaultUnitLoad": unit_load,
                    "effectivenessFactor": effectiveness,
                    "clearanceWidthM": clearance_width,
                    "clearanceHeightM": clearance_height,
                    "turningRadiusM": turning,
                    "costModel": costs,
                    "fleetAvailableQty": int(round(fleet)),
                }
                self.anchors["handlingEquipmentProfiles"].append(profile)
                self._register(
                    self.equipment_lookup,
                    {name, code_raw, profile_code, profile_id, item.upstream_id},
                    profile_id,
                )
                item.finish()

    # -- 工序与工艺路线 ---------------------------------------------------

    def _operation(self, collection: str, raw: Any, index: int) -> tuple[str | None, str]:
        """把一个上游工序步骤映射为 ``OperationDefinition``，返回 ``(主锚点 ID | None, 关联工位原始引用)``。"""
        item = _Item(collection, raw, self.tracker, index)
        code_raw = item.text("code", "id", "operationCode", "opCode")
        name = item.text("name", "operationName", "label")
        role_raw = item.text("roleRef", "role", "workUnit", "equipment", "workCenter", "location")
        if not code_raw and not name:
            self.tracker.skip_item(collection, item.upstream_id, "缺少工序编码与名称，无法映射为工序定义。")
            item.finish()
            return None, role_raw

        cache_key = (code_raw or name).lower()
        if cache_key in self.operation_lookup:
            item.finish()
            return self.operation_lookup[cache_key], role_raw

        defaulted = False
        operation_code = self.registry.unique(slugify(code_raw or name, fallback="op"))
        operation_id = f"op-{operation_code}"
        capabilities = [
            str(cap).strip()
            for cap in item.sequence("requiredRoleCapabilities", "capabilities", "skills")
            if str(cap).strip()
        ]
        if not capabilities:
            capabilities = ["general"]
            defaulted = True
            self.tracker.default(f"{collection}.requiredRoleCapabilities")

        standard_refs: list[dict[str, str]] = []
        for ref in item.sequence("standardRefs", "standards"):
            if not isinstance(ref, Mapping):
                continue
            kind = str(ref.get("kind") or "").strip()
            ref_id = str(ref.get("id") or "").strip()
            if not kind or not ref_id:
                continue
            standard_refs.append(
                {"kind": kind, "id": ref_id, "revision": str(ref.get("revision") or DEFAULT_REVISION)}
            )

        entity = self._entity(
            "OperationDefinition",
            operation_id,
            source_record_id=item.upstream_id,
            standard_entity="OperationDefinition",
            mapping_type="direct",
            defaulted=defaulted,
        )
        self.anchors["operationDefinitions"].append(
            {
                **entity,
                "operationCode": operation_code,
                "operationName": name or code_raw or operation_code,
                "requiredRoleCapabilities": capabilities,
                "standardRefs": standard_refs,
            }
        )
        self.operation_lookup[cache_key] = operation_id
        item.finish()
        return operation_id, role_raw

    def convert_routes(self) -> None:
        for collection in ROUTE_COLLECTIONS:
            for index, raw in enumerate(self._collection(collection), start=1):
                self._convert_route(collection, raw, index)

    def _convert_route(self, collection: str, raw: Any, index: int) -> None:
        item = _Item(collection, raw, self.tracker, index)
        code_raw = item.text("code", "id", "routeCode")
        name = item.text("name", "displayName", "label")
        steps = item.sequence("operations", "steps", "sequence")
        if not steps:
            self.tracker.skip_item(collection, item.upstream_id, "缺少工序步骤列表，无法映射为工艺路线。")
            item.finish()
            return

        defaulted = False
        route_code = self.registry.unique(slugify(code_raw or name, fallback="route"))
        product_code = item.text("productCode", "product", "materialCode", "material")
        if not product_code:
            product_code = "UNKNOWN-PRODUCT"
            defaulted = True
            self.tracker.default(f"{collection}.productCode")

        operations: list[dict[str, Any]] = []
        role_sequence: list[tuple[int, str | None]] = []
        for step_index, step_raw in enumerate(steps, start=1):
            operation_id, role_raw = self._operation(f"{collection}.operations", step_raw, step_index)
            if operation_id is None:
                continue
            sequence_no = step_index
            if isinstance(step_raw, Mapping):
                raw_sequence = _num(step_raw.get("sequenceNo", step_raw.get("sequence")))
                if raw_sequence is not None and raw_sequence >= 1:
                    sequence_no = int(round(raw_sequence))
            operations.append(
                {"sequenceNo": sequence_no, "operationRef": self._reference("OperationDefinition", operation_id)}
            )
            role_sequence.append((sequence_no, self._resolve(self.role_lookup, role_raw)))

        if not operations:
            self.tracker.skip_item(collection, item.upstream_id, "所有工序步骤均无法映射，工艺路线已跳过。")
            item.finish()
            return

        entity = self._entity(
            "BOPRoute",
            f"route-{route_code}",
            source_record_id=item.upstream_id,
            standard_entity="BOPRoute",
            mapping_type="direct",
            defaulted=defaulted,
        )
        self.anchors["bopRoutes"].append(
            {
                **entity,
                "routeCode": route_code,
                "productCode": product_code,
                "operations": operations,
            }
        )

        if not self.has_direct_flows:
            self._derive_flows(collection, item, route_code, product_code, role_sequence)
        item.finish()

    def _derive_flows(
        self,
        collection: str,
        item: _Item,
        route_code: str,
        product_code: str,
        role_sequence: Sequence[tuple[int, str | None]],
    ) -> None:
        """按相邻工序派生 ``process_routing`` 流线（仅当上游未直接提供流线集合时）。"""
        material_id = self._resolve(self.material_lookup, product_code)
        if material_id is None:
            self.tracker.issue(
                "warning",
                collection,
                item.upstream_id,
                f"工艺路线「{route_code}」的产品编码「{product_code}」找不到对应物料，未派生流线。",
                "productCode",
            )
            return
        profile_ids = sorted(str(profile["id"]) for profile in self.anchors["handlingEquipmentProfiles"])
        if not profile_ids:
            self.tracker.issue(
                "warning",
                collection,
                item.upstream_id,
                f"工艺路线「{route_code}」缺少可用搬运设备，未派生流线。",
                "operations",
            )
            return
        equipment_id = profile_ids[0]
        flow_factor = item.number("flowFactor", "factor")
        if flow_factor is None or flow_factor <= 0:
            flow_factor = 1.0
            self.tracker.default(f"{collection}.flowFactor")

        for (seq_a, role_a), (seq_b, role_b) in zip(role_sequence, role_sequence[1:], strict=False):
            if not role_a or not role_b or role_a == role_b:
                continue
            flow_code = self.registry.unique(slugify(f"{route_code}-seg-{seq_a}-{seq_b}", fallback="flow"))
            entity = self._entity(
                "MaterialFlowSpec",
                f"flow-{flow_code}",
                source_record_id=f"{item.upstream_id}#step{seq_a}->step{seq_b}",
                standard_entity="MaterialFlowSpec",
                mapping_type="enterprise_extension",
                defaulted=True,
            )
            self.anchors["materialFlowSpecs"].append(
                {
                    **entity,
                    "flowCode": flow_code,
                    "displayName": f"{route_code} 工序 {seq_a}→{seq_b}",
                    "flowType": "process_routing",
                    "fromRoleRef": self._reference("ManufacturingRole", role_a),
                    "toRoleRef": self._reference("ManufacturingRole", role_b),
                    "materialRef": self._reference("MaterialDefinition", material_id),
                    "equipmentProfileRef": self._reference("HandlingEquipmentProfile", equipment_id),
                    "flowFactor": flow_factor,
                }
            )
            self.tracker.default("materialFlowSpecs.equipmentProfileRef")

    def convert_operations(self) -> None:
        for collection in OPERATION_COLLECTIONS:
            for index, raw in enumerate(self._collection(collection), start=1):
                self._operation(collection, raw, index)

    # -- 物料流线 ---------------------------------------------------------

    def _evaluator(self, name: str, collection: str, upstream_id: str) -> str:
        display_name = name or "默认评估人"
        existing = self.evaluator_lookup.get(display_name)
        if existing:
            return existing
        evaluator_code = self.registry.unique(slugify(display_name, fallback="eval"))
        evaluator_id = f"eval-{evaluator_code}"
        entity = self._entity(
            "EvaluatorProfile",
            evaluator_id,
            source_record_id=upstream_id,
            standard_entity="EvaluatorProfile",
            mapping_type="enterprise_extension",
            defaulted=True,
        )
        self.anchors["evaluatorProfiles"].append(
            {
                **entity,
                "evaluatorCode": evaluator_code,
                "displayName": display_name,
                "assignedWeight": 1.0,
            }
        )
        self.evaluator_lookup[display_name] = evaluator_id
        self.tracker.default(f"{collection}.evaluatorRef")
        return evaluator_id

    def convert_flows(self) -> None:
        for collection in FLOW_COLLECTIONS:
            for index, raw in enumerate(self._collection(collection), start=1):
                self._convert_flow(collection, raw, index)

    def _convert_flow(self, collection: str, raw: Any, index: int) -> None:
        item = _Item(collection, raw, self.tracker, index)
        if collection == "fromToTrips":
            flow_type = "from_to_trip"
        else:
            flow_type, matched = _alias(item.text("flowType", "type", "kind"), FLOW_TYPE_ALIASES, None)
            if not matched or flow_type is None:
                self.tracker.skip_item(collection, item.upstream_id, "无法识别流线类型，已跳过。")
                item.finish()
                return

        from_raw = item.text("fromRoleRef", "from", "fromRole", "source", "fromCode", "start")
        to_raw = item.text("toRoleRef", "to", "toRole", "target", "toCode", "end")
        from_id = self._resolve(self.role_lookup, from_raw)
        to_id = self._resolve(self.role_lookup, to_raw)
        if not from_id or not to_id:
            self.tracker.skip_item(
                collection,
                item.upstream_id,
                f"起点「{from_raw or '空'}」或终点「{to_raw or '空'}」找不到对应工位，已跳过。",
            )
            item.finish()
            return
        if from_id == to_id:
            self.tracker.skip_item(collection, item.upstream_id, "起点与终点是同一个工位，已跳过。")
            item.finish()
            return

        material_raw = item.text("materialRef", "material", "materialCode", "product")
        material_id = self._resolve(self.material_lookup, material_raw)
        equipment_raw = item.text("equipmentProfileRef", "equipment", "equipmentCode", "transporter")
        equipment_id = self._resolve(self.equipment_lookup, equipment_raw)

        if flow_type in ("process_routing", "subjective_opinion") and material_id is None:
            self.tracker.skip_item(collection, item.upstream_id, "缺少可解析的物料引用，已跳过。")
            item.finish()
            return
        if flow_type in ("process_routing", "from_to_trip") and equipment_id is None:
            self.tracker.skip_item(collection, item.upstream_id, "缺少可解析的搬运设备引用，已跳过。")
            item.finish()
            return

        defaulted = False
        flow: dict[str, Any] = {}
        if flow_type == "process_routing":
            flow_factor = item.number("flowFactor", "factor")
            if flow_factor is None or flow_factor <= 0:
                flow_factor = 1.0
                defaulted = True
                self.tracker.default(f"{collection}.flowFactor")
            flow["flowFactor"] = flow_factor
        elif flow_type == "from_to_trip":
            trips = item.number("tripCountPerPeriod", "trips", "tripCount")
            if trips is None or trips <= 0:
                self.tracker.skip_item(collection, item.upstream_id, "缺少大于 0 的周期车次，已跳过。")
                item.finish()
                return
            flow["tripCountPerPeriod"] = trips
        else:
            grade = item.text("closenessGrade", "grade", "closeness").upper()
            if grade not in CLOSENESS_GRADES:
                self.tracker.skip_item(collection, item.upstream_id, "缺少合法的密切度等级（A/E/I/O/U/X），已跳过。")
                item.finish()
                return
            flow["closenessGrade"] = grade
            flow["evaluatorRef"] = self._reference(
                "EvaluatorProfile",
                self._evaluator(item.text("evaluator", "evaluatorName"), collection, item.upstream_id),
            )

        unit_load = item.number("unitLoad", "loadPerTrip")
        if unit_load is not None and unit_load > 0:
            flow["unitLoad"] = unit_load

        code_raw = item.text("code", "id", "flowCode")
        name = item.text("name", "displayName", "label")
        flow_code = self.registry.unique(slugify(code_raw or name, fallback="flow"))
        entity = self._entity(
            "MaterialFlowSpec",
            f"flow-{flow_code}",
            source_record_id=item.upstream_id,
            standard_entity="MaterialFlowSpec",
            mapping_type="direct",
            defaulted=defaulted,
        )
        flow_payload: dict[str, Any] = {
            **entity,
            "flowCode": flow_code,
            "displayName": name or code_raw or flow_code,
            "flowType": flow_type,
            "fromRoleRef": self._reference("ManufacturingRole", from_id),
            "toRoleRef": self._reference("ManufacturingRole", to_id),
            **flow,
        }
        if material_id:
            flow_payload["materialRef"] = self._reference("MaterialDefinition", material_id)
        if equipment_id:
            flow_payload["equipmentProfileRef"] = self._reference("HandlingEquipmentProfile", equipment_id)
        self.anchors["materialFlowSpecs"].append(flow_payload)
        item.finish()

    # -- 空间约束规则 -----------------------------------------------------

    def convert_constraints(self) -> None:
        for collection in CONSTRAINT_COLLECTIONS:
            for index, raw in enumerate(self._collection(collection), start=1):
                self._convert_constraint(collection, raw, index)

    def _convert_constraint(self, collection: str, raw: Any, index: int) -> None:
        item = _Item(collection, raw, self.tracker, index)
        name = item.text("name", "displayName", "label")
        code_raw = item.text("code", "id", "ruleCode")
        role_a_raw = item.text("roleARef", "roleA", "a", "from", "fromRole")
        role_b_raw = item.text("roleBRef", "roleB", "b", "to", "toRole")
        role_a = self._resolve(self.role_lookup, role_a_raw)
        role_b = self._resolve(self.role_lookup, role_b_raw)
        if not role_a or not role_b:
            self.tracker.skip_item(
                collection,
                item.upstream_id,
                f"工位A「{role_a_raw or '空'}」或工位B「{role_b_raw or '空'}」找不到对应工位，已跳过。",
            )
            item.finish()
            return
        if role_a == role_b:
            self.tracker.skip_item(collection, item.upstream_id, "工位A 与工位B 是同一个工位，已跳过。")
            item.finish()
            return

        defaulted = False
        category, matched = _alias(
            item.text("ruleCategory", "category", "type"),
            RULE_CATEGORY_ALIASES,
            "safety_separation",
        )
        if not matched:
            defaulted = True
            self.tracker.default(f"{collection}.ruleCategory")
        category = category or "safety_separation"

        severity, matched = _alias(item.text("severity", "level"), SEVERITY_ALIASES, "warning")
        if not matched:
            defaulted = True
            self.tracker.default(f"{collection}.severity")

        basis, matched = _alias(item.text("distanceBasis", "basis"), DISTANCE_BASIS_ALIASES, "edge_to_edge")
        if not matched:
            defaulted = True
            self.tracker.default(f"{collection}.distanceBasis")

        min_distance = item.number("minDistanceM", "minDistance", "distanceM")
        if min_distance is None or min_distance < 0:
            min_distance = 0.0
            defaulted = True
            self.tracker.default(f"{collection}.minDistanceM")
        max_distance = item.number("maxDistanceM", "maxDistance")
        if max_distance is not None and max_distance < 0:
            max_distance = None

        defaults = RULE_EXPLANATION_DEFAULTS[category]
        explanation_raw = item.mapping("businessExplanation", "explanation")
        explanation: dict[str, str] = {}
        for key, aliases in (
            ("trigger", ("trigger", "triggerDescription")),
            ("systemAction", ("systemAction", "system", "action")),
            ("shopfloorHandling", ("shopfloorHandling", "handling", "shopfloor")),
        ):
            value = ""
            for alias in aliases:
                if alias in explanation_raw and explanation_raw[alias]:
                    value = str(explanation_raw[alias]).strip()
                    break
            if not value:
                value = item.text(*aliases)
            if not value:
                value = defaults[key]
                defaulted = True
                self.tracker.default(f"{collection}.businessExplanation.{key}")
            explanation[key] = value

        rule_code = self.registry.unique(slugify(code_raw or name, fallback="rule"))
        entity = self._entity(
            "SpatialConstraintRule",
            f"rule-{rule_code}",
            source_record_id=item.upstream_id,
            standard_entity="SpatialConstraintRule",
            mapping_type="direct",
            defaulted=defaulted,
        )
        rule: dict[str, Any] = {
            **entity,
            "ruleCode": rule_code,
            "displayName": name or code_raw or rule_code,
            "ruleCategory": category,
            "roleARef": self._reference("ManufacturingRole", role_a),
            "roleBRef": self._reference("ManufacturingRole", role_b),
            "distanceBasis": basis or "edge_to_edge",
            "minDistanceM": min_distance,
            "severity": severity or "warning",
            "businessExplanation": explanation,
        }
        if max_distance is not None:
            rule["maxDistanceM"] = max_distance
        self.anchors["spatialConstraintRules"].append(rule)
        item.finish()

    # -- 顶层调度 ---------------------------------------------------------

    def run(self) -> None:
        for name, value in self.snapshot.items():
            if name in RECOGNIZED_COLLECTIONS or name in META_KEYS:
                continue
            count = len(value) if isinstance(value, Sequence) and not isinstance(value, (str, bytes)) else 1
            self.tracker.skip_collection(name, count, "未识别的上游集合，未写入主锚点。")

        self.has_direct_flows = any(self._collection(name) for name in FLOW_COLLECTIONS)
        self.convert_roles()
        self.convert_materials()
        self.convert_equipment()
        self.convert_routes()
        self.convert_operations()
        self.convert_flows()
        self.convert_constraints()


@dataclass
class CdmUnsConversion:
    """适配器转换结果（内存态，尚未落盘）。"""

    anchors: dict[str, Any]
    assumptions: dict[str, Any]
    layout: dict[str, Any] | None
    coverage_report: dict[str, Any]
    skipped_collections: list[dict[str, Any]]
    ignored_fields: list[str]
    issues: list[dict[str, Any]]
    staged_role_ids: list[str]
    role_specs: list[dict[str, Any]]
    case_id: str
    case_name: str
    floor_width_m: float
    floor_length_m: float
    data_origin: str
    source_standard: str

    @property
    def has_errors(self) -> bool:
        return any(issue["severity"] == "error" for issue in self.issues)


def _floor_dims(
    snapshot: Mapping[str, Any],
    floor_width_m: float | None,
    floor_length_m: float | None,
) -> tuple[float, float, bool]:
    """返回 ``(厂房宽, 厂房长, 是否使用了缺省值)``。"""
    if floor_width_m and floor_length_m and floor_width_m > 0 and floor_length_m > 0:
        return float(floor_width_m), float(floor_length_m), False
    for key in ("floor", "floorPlan", "site"):
        raw = snapshot.get(key)
        if isinstance(raw, Mapping):
            width = _num(raw.get("widthM", raw.get("width")))
            length = _num(raw.get("lengthM", raw.get("length")))
            if width and length and width > 0 and length > 0:
                return float(width), float(length), False
    return DEFAULT_FLOOR_WIDTH_M, DEFAULT_FLOOR_LENGTH_M, True


def convert_snapshot(
    snapshot: Mapping[str, Any],
    *,
    floor_width_m: float | None = None,
    floor_length_m: float | None = None,
    include_perimeter_aisle: bool = True,
) -> CdmUnsConversion:
    """把 `CDM_UNS` 静态快照单向映射为主锚点 + 布局草稿 + 覆盖率报告（纯内存，不读写磁盘）。"""
    if not isinstance(snapshot, Mapping):
        raise CdmUnsError("快照根节点必须是 JSON 对象。")

    converter = _Converter(snapshot)
    converter.run()

    width, length, floor_defaulted = _floor_dims(snapshot, floor_width_m, floor_length_m)
    if floor_defaulted:
        converter.tracker.default("snapshot.floorWidthM")

    case_id_raw = str(snapshot.get("caseId") or snapshot.get("snapshotId") or "").strip()
    case_id = case_id_raw or slugify(str(snapshot.get("caseName") or snapshot.get("name") or "cdm-uns-case"), fallback="case")
    case_name = str(snapshot.get("caseName") or snapshot.get("name") or case_id).strip() or case_id

    layout: dict[str, Any] | None = None
    staged_role_ids: list[str] = []
    if converter.role_specs:
        try:
            layout, staged_role_ids, _preview = compose_layout_with_staging(
                converter.role_specs,
                floor_width_m=width,
                floor_length_m=length,
                include_perimeter_aisle=include_perimeter_aisle,
            )
        except StagingSpaceError as exc:
            converter.tracker.issue("error", "layout_2d", "-", str(exc))
    else:
        converter.tracker.issue("error", "snapshot", "-", "快照中没有任何可映射的工位集合，无法生成平面布局。")

    if not CASE_ID_PATTERN.fullmatch(case_id):
        converter.tracker.issue(
            "error",
            "snapshot",
            case_id,
            f"案例编号「{case_id}」不合法，仅允许字母、数字、下划线与连字符（1–64 字符）。",
            "caseId",
        )

    for issue in validate_anchors(converter.anchors):
        converter.tracker.issue("error", "契约校验", "-", issue.message, issue.path)
    for issue in validate_assumptions(converter.assumptions):
        converter.tracker.issue("error", "契约校验", "-", issue.message, issue.path)
    if layout is not None:
        for issue in validate_view(layout, "layout_2d", converter.anchors, root_path="views/layout_2d.json"):
            converter.tracker.issue("error", "契约校验", "-", issue.message, issue.path)

    coverage_report = {
        "sourceStandard": converter.source_standard,
        "mappedCounts": {key: len(value) for key, value in converter.anchors.items() if isinstance(value, list)},
        "defaultedFields": sorted(converter.tracker.defaulted_fields),
        "skippedCollections": converter.tracker.skipped_collections,
        "skippedItems": converter.tracker.skipped_items,
        "ignoredFields": sorted(converter.tracker.ignored_fields),
        "stagedRoleIds": staged_role_ids,
    }
    return CdmUnsConversion(
        anchors=converter.anchors,
        assumptions=converter.assumptions,
        layout=layout,
        coverage_report=coverage_report,
        skipped_collections=converter.tracker.skipped_collections,
        ignored_fields=sorted(converter.tracker.ignored_fields),
        issues=converter.tracker.issues,
        staged_role_ids=staged_role_ids,
        role_specs=list(converter.role_specs),
        case_id=case_id,
        case_name=case_name,
        floor_width_m=width,
        floor_length_m=length,
        data_origin=converter.data_origin,
        source_standard=converter.source_standard,
    )


def _load_snapshot(data: bytes | str | Mapping[str, Any]) -> dict[str, Any]:
    if isinstance(data, Mapping):
        return dict(data)
    raw = data.encode("utf-8") if isinstance(data, str) else bytes(data)
    if len(raw) > MAX_SNAPSHOT_BYTES:
        raise CdmUnsError(
            f"快照大小 {len(raw)} 字节超过上限 {MAX_SNAPSHOT_BYTES} 字节（5 MB）。",
            error_code="SNAPSHOT_TOO_LARGE",
        )
    try:
        payload = json.loads(raw.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001 - json 解析异常种类多，统一转文件级错误
        raise CdmUnsError(f"无法解析 JSON 快照：{type(exc).__name__}: {exc}") from exc
    if not isinstance(payload, dict):
        raise CdmUnsError("快照根节点必须是 JSON 对象。")
    return payload


def import_snapshot(
    data: bytes | str | Mapping[str, Any],
    *,
    workspaces_dir: Path,
    dry_run: bool = True,
    mode: str = "create_case",
    target_case_id: str | None = None,
    floor_width_m: float | None = None,
    floor_length_m: float | None = None,
    include_perimeter_aisle: bool = True,
    reserved_case_ids: Collection[str] = (),
) -> dict[str, Any]:
    """`CDM_UNS` 快照两阶段预检 / 原子导入主入口（零网络调用）。

    返回 ``{valid, dryRun, mode, caseId, coverageReport, skippedCollections, ignoredFields, issues, summary}``；
    ``dry_run=True`` 时严格零写盘。
    """
    if mode not in IMPORT_MODES:
        raise CdmUnsError(f"mode 仅支持 {list(IMPORT_MODES)}，收到：{mode!r}", error_code="INVALID_PARAMETER")

    snapshot = _load_snapshot(data)
    conversion = convert_snapshot(
        snapshot,
        floor_width_m=floor_width_m,
        floor_length_m=floor_length_m,
        include_perimeter_aisle=include_perimeter_aisle,
    )

    issues = list(conversion.issues)
    case_id = str(target_case_id or conversion.case_id)
    conflict_message: str | None = None
    if mode == "create_case" and case_id:
        if case_id in set(reserved_case_ids):
            conflict_message = f"案例编号「{case_id}」与只读基准/示例案例重名，请更换编号。"
        elif (Path(workspaces_dir) / case_id).exists():
            conflict_message = f"工作区已存在案例「{case_id}」，如需更新主锚点请改用 update_anchors 模式。"
        if conflict_message:
            issues.append(
                {
                    "collection": "snapshot",
                    "upstreamId": case_id,
                    "field": "caseId",
                    "severity": "error",
                    "message": conflict_message,
                }
            )
    if mode == "update_anchors":
        if not case_id:
            issues.append(
                {
                    "collection": "snapshot",
                    "upstreamId": "-",
                    "field": "targetCaseId",
                    "severity": "error",
                    "message": "更新主锚点模式必须提供 targetCaseId。",
                }
            )
        elif not (Path(workspaces_dir) / case_id / "case.yaml").exists():
            # 预检阶段就要暴露目标案例不存在，避免「预检通过、落盘才 404」
            issues.append(
                {
                    "collection": "snapshot",
                    "upstreamId": case_id,
                    "field": "targetCaseId",
                    "severity": "error",
                    "message": f"工作区不存在可更新的案例「{case_id}」，请先新建或导入该案例。",
                }
            )

    error_count = sum(1 for issue in issues if issue["severity"] == "error")
    warning_count = sum(1 for issue in issues if issue["severity"] == "warning")
    summary: dict[str, Any] = {
        "caseId": case_id,
        "caseName": conversion.case_name,
        "floorWidthM": conversion.floor_width_m,
        "floorLengthM": conversion.floor_length_m,
        "dataOrigin": conversion.data_origin,
        "sourceStandard": conversion.source_standard,
        "stagedRoleIds": conversion.staged_role_ids,
        "stagedRoleCount": len(conversion.staged_role_ids),
        "errorCount": error_count,
        "warningCount": warning_count,
    }
    if conversion.staged_role_ids:
        summary["warnings"] = [
            f"{len(conversion.staged_role_ids)} 个工位缺少平面坐标，已自动排入暂存带，待人工拖拽确认位置。"
        ]
    if mode == "update_anchors":
        summary["staleHint"] = "主锚点变更将使历史治理签认自动过期为 stale（按输入哈希比对），需重新发起审查与签认。"

    result: dict[str, Any] = {
        "valid": error_count == 0,
        "dryRun": dry_run,
        "mode": mode,
        "caseId": case_id,
        "coverageReport": conversion.coverage_report,
        "skippedCollections": conversion.skipped_collections,
        "ignoredFields": conversion.ignored_fields,
        "issues": issues,
        "summary": summary,
    }
    if error_count > 0 or conversion.layout is None:
        if conflict_message is not None and not dry_run:
            raise CaseConflictError(conflict_message)
        return result
    if dry_run:
        return result

    if mode == "create_case":
        files = case_files(
            case_meta=build_case_meta(
                case_id=case_id,
                case_name=conversion.case_name,
                floor_width_m=conversion.floor_width_m,
                floor_length_m=conversion.floor_length_m,
                data_origin=conversion.data_origin,
            ),
            anchors=conversion.anchors,
            assumptions=conversion.assumptions,
            scenarios={
                BASELINE_SCENARIO_ID: {
                    "meta": build_scenario_meta(data_origin=conversion.data_origin),
                    "views": {"layout_2d": conversion.layout},
                }
            },
        )
        case_dir = write_case_package(workspaces_dir, case_id, files)
        receipt_summary, eval_warnings = initial_receipt_summary(case_dir)
        result["receiptSummary"] = receipt_summary
        result["summary"]["evaluationWarnings"] = eval_warnings
        return result

    role_dims = {
        str(spec["roleId"]): (float(spec["widthM"]), float(spec["lengthM"]))
        for spec in conversion.role_specs
    }
    update_summary = update_workspace_case_anchors(
        workspaces_dir,
        case_id,
        anchors=conversion.anchors,
        assumptions=None,
        role_dims=role_dims,
    )
    result["summary"].update(
        {
            "addedRoleIds": update_summary["addedRoleIds"],
            "removedRoleIds": update_summary["removedRoleIds"],
            "stagedRoleIds": update_summary["stagedRoleIds"],
            "stagedRoleCount": len(update_summary["stagedRoleIds"]),
            "keptPlacementCount": update_summary["keptPlacementCount"],
            "scenarioIds": update_summary["scenarioIds"],
            "staleHint": update_summary["staleHint"],
        }
    )
    result["summary"].setdefault("warnings", []).extend(update_summary["warnings"])
    receipt_summary, eval_warnings = initial_receipt_summary(Path(workspaces_dir) / case_id)
    result["receiptSummary"] = receipt_summary
    result["summary"]["evaluationWarnings"] = eval_warnings
    return result


__all__ = [
    "CdmUnsConversion",
    "CdmUnsError",
    "DEFAULT_SOURCE_STANDARD",
    "MAX_SNAPSHOT_BYTES",
    "SOURCE_SYSTEM",
    "convert_snapshot",
    "import_snapshot",
]
