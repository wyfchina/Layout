"""契约校验与主锚点/外挂视图分离门禁（阶段 1）。

职责：
1. 使用 ``jsonschema.Draft202012Validator`` + ``referencing.Registry`` 加载
   ``profiles/schemas/`` 下全部 JSON Schema（以 ``urn:layout:schema:...`` 注册）；
2. 校验 ``anchors.json``、``assumptions.json``、各情景 ``views/*.json`` 以及
   生成的 ``calculation_receipt``；
3. 落实主锚点与外挂视图分离的 5 条检查（白名单封口、单向 targetRef、
   权威属性单一落脚点、命名空间前缀禁区、规范关系门禁）；
4. 提供分视图文件 SHA-256 摘要计算（严格匹配 ``InputHashes`` 结构）。

本模块不硬编码任何具体案例的业务数据。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

# ---------------------------------------------------------------------------
# 常量（来自 docs/data-contract-and-views.md 与 metrics-and-routing-spec.md）
# ---------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PROFILES_DIR = PROJECT_ROOT / "profiles"
SCHEMAS_DIR = PROFILES_DIR / "schemas"
RELATIONS_REGISTRY_PATH = PROFILES_DIR / "canonical_relations.json"

#: 主锚点禁止出现的键前缀（双向命名空间禁区扫描）
FORBIDDEN_ANCHOR_KEY_PREFIXES: tuple[str, ...] = (
    "canvas",
    "svg",
    "dxf",
    "wmf",
    "heatmap",
    "color",
    "solver",
    "simio",
    "des",
    "vc",
    "blender",
    "gltf",
    "usd",
    "mesh",
    "camera",
    "conceptual",
)

#: 锚点种类 -> anchors.json 中的集合键
ANCHOR_COLLECTION_BY_KIND: dict[str, str] = {
    "ManufacturingRole": "manufacturingRoles",
    "PhysicalAsset": "physicalAssets",
    "BOPRoute": "bopRoutes",
    "OperationDefinition": "operationDefinitions",
    "MaterialDefinition": "materialDefinitions",
    "HandlingEquipmentProfile": "handlingEquipmentProfiles",
    "MaterialFlowSpec": "materialFlowSpecs",
    "SpatialConstraintRule": "spatialConstraintRules",
    "ZoneObservation": "zoneObservations",
    "EvaluatorProfile": "evaluatorProfiles",
}

#: 视图文件名/域 -> 对应 Schema 资源键
VIEW_DOMAIN_FILE: dict[str, str] = {
    "layout_2d": "layout_2d",
    "heatmap_viz": "heatmap_viz",
    "solver_opt": "solver_opt",
    "des_sim": "des_sim",
    "blender_3d": "blender_3d",
}

#: 权威业务属性：只允许在其归属主锚点（anchors.json）中出现，禁止在外挂视图重定义
AUTHORITATIVE_KEYS_FORBIDDEN_IN_VIEWS: frozenset[str] = frozenset(
    {
        "roleCode",
        "hierarchyScope",
        "capabilityTags",
        "spaceClass",
        "plannedVolumePerPeriod",
        "periodUnit",
        "unitWeightKg",
        "subjectiveWeight",
        "ratedSpeedMps",
        "pickUpDropOffTimeSec",
        "defaultUnitLoad",
        "effectivenessFactor",
        "clearanceWidthM",
        "clearanceHeightM",
        "turningRadiusM",
        "costModel",
        "fleetAvailableQty",
        "minDistanceM",
        "maxDistanceM",
        "ruleCategory",
        "observedValue",
        "engineeringUnit",
        "flowFactor",
        "tripCountPerPeriod",
        "closenessGrade",
        "assetSerialNumber",
        "assetClass",
        "calibrationStatus",
    }
)

FORBIDDEN_BROAD_RELATIONS: tuple[str, ...] = (
    "includesMember",
    "hasMember",
    "containsMember",
    "linksEvidence",
    "hasEvidence",
    "relatedTo",
    "associatedWith",
)

#: InputHashes 字段 vs 相对案例包的视图文件名
VIEW_HASH_FILES: dict[str, str | None] = {
    "anchorSha256": "anchors.json",
    "assumptionsSha256": "assumptions.json",
    "layout2dViewSha256": "views/layout_2d.json",
    "heatmapViewSha256": "views/heatmap_viz.json",
    "solverViewSha256": "views/solver_opt.json",
    "desViewSha256": "views/des_sim.json",
    "blender3dViewSha256": "views/blender_3d.json",
}

#: 阶段 7A-1 情景级需求覆盖文件（相对情景目录；存在时计入 ``demandOverrideSha256``）
DEMAND_OVERRIDE_REL = "views/demand_override.json"


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ContractIssue:
    """一条结构化契约校验错误。"""

    code: str
    path: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "path": self.path, "message": self.message}


class ContractViolationError(Exception):
    """契约校验未通过时抛出，携带结构化错误列表。"""

    def __init__(self, issues: Iterable[ContractIssue]):
        self.issues: list[ContractIssue] = list(issues)
        lines = [f"[{i.code}] {i.path}: {i.message}" for i in self.issues[:20]]
        more = "" if len(self.issues) <= 20 else f"\n... 其余 {len(self.issues) - 20} 条省略"
        super().__init__("契约校验未通过：\n" + "\n".join(lines) + more)

    def to_dicts(self) -> list[dict[str, str]]:
        return [i.to_dict() for i in self.issues]


# ---------------------------------------------------------------------------
# Schema 加载与注册
# ---------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _load_all_schemas_cached() -> dict[str, dict[str, Any]]:
    schemas: dict[str, dict[str, Any]] = {}
    for path in sorted(SCHEMAS_DIR.rglob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        schema_id = data.get("$id")
        if not schema_id:
            raise ValueError(f"Schema 缺少 $id: {path}")
        schemas[schema_id] = data
    return schemas


def load_all_schemas() -> dict[str, dict[str, Any]]:
    """返回 ``{$id: schema}`` 字典（共 19 份：common 1 + objects 10 + views 5 + bundles 3）。"""
    return _load_all_schemas_cached()


def _schema_id(suffix: str) -> str:
    return f"urn:layout:schema:{suffix}"


@lru_cache(maxsize=1)
def _registry_cached() -> Registry:
    resources: list[tuple[str, Resource]] = []
    for schema_id, schema in load_all_schemas().items():
        resources.append((schema_id, Resource.from_contents(schema, default_specification=DRAFT202012)))
    return Registry().with_resources(resources)


@lru_cache(maxsize=1)
def _relations_registry_cached() -> dict[str, Any]:
    return json.loads(RELATIONS_REGISTRY_PATH.read_text(encoding="utf-8"))


def _validator(schema_id: str) -> Draft202012Validator:
    schema = load_all_schemas()[schema_id]
    return Draft202012Validator(schema, registry=_registry_cached(), format_checker=FormatChecker())


def validate_against_schema(schema_id: str, instance: Any, *, root_path: str = "$") -> list[ContractIssue]:
    """按指定 Schema 校验实例，返回结构化错误列表（路径为 JSON Pointer 风格）。"""
    issues: list[ContractIssue] = []
    validator = _validator(schema_id)
    for err in sorted(validator.iter_errors(instance), key=lambda e: (list(e.absolute_path), e.message)):
        loc = "/".join(str(p) for p in err.absolute_path)
        issues.append(
            ContractIssue(
                code="SCHEMA_VALIDATION",
                path=f"{root_path}/{loc}" if loc else root_path,
                message=err.message,
            )
        )
    return issues


SCHEMA_ANCHORS = _schema_id("bundles/anchors_bundle.schema.json")
SCHEMA_ASSUMPTIONS = _schema_id("bundles/assumptions_bundle.schema.json")
SCHEMA_RECEIPT = _schema_id("bundles/calculation_receipt.schema.json")
SCHEMA_METADATA = _schema_id("common/metadata.schema.json")


def view_schema_id(view_domain: str) -> str:
    if view_domain not in VIEW_DOMAIN_FILE:
        raise KeyError(f"未知视图域: {view_domain}")
    return _schema_id(f"views/{view_domain}.schema.json")


# ---------------------------------------------------------------------------
# 锚点白名单并集（代码层双保险）
# ---------------------------------------------------------------------------


@lru_cache(maxsize=1)
def anchor_whitelist_by_kind() -> dict[str, frozenset[str]]:
    """计算每种主锚点允许的键白名单：``BaseEntity.properties ∪ allOf[1].properties``。"""
    schemas = load_all_schemas()
    base_props = set(schemas[SCHEMA_METADATA]["$defs"]["BaseEntity"]["properties"].keys())
    result: dict[str, frozenset[str]] = {}
    for kind in ANCHOR_COLLECTION_BY_KIND:
        obj_schema = schemas[_schema_id(f"objects/{kind}.schema.json")]
        branch_props = set(obj_schema["allOf"][1].get("properties", {}).keys())
        result[kind] = frozenset(base_props | branch_props)
    return result


def anchor_index(anchors: dict[str, Any]) -> dict[tuple[str, str, str], dict[str, Any]]:
    """建立 ``(kind, id, revision) -> 对象`` 索引。"""
    index: dict[tuple[str, str, str], dict[str, Any]] = {}
    for kind, collection in ANCHOR_COLLECTION_BY_KIND.items():
        for item in anchors.get(collection, []) or []:
            if isinstance(item, dict):
                index[(str(item.get("kind")), str(item.get("id")), str(item.get("revision")))] = item
    return index


# ---------------------------------------------------------------------------
# 各分离检查
# ---------------------------------------------------------------------------


def _iter_keys(obj: Any, path: str = "$", *, skip_subtrees: frozenset[str] = frozenset()) -> Iterable[tuple[str, str]]:
    """递归遍历 dict 键，返回 (键名, 所在路径)；``skip_subtrees`` 中的键不向下展开。"""
    if isinstance(obj, dict):
        for key, value in obj.items():
            yield str(key), f"{path}/{key}"
            if key in skip_subtrees:
                continue
            yield from _iter_keys(value, f"{path}/{key}", skip_subtrees=skip_subtrees)
    elif isinstance(obj, list):
        for idx, value in enumerate(obj):
            yield from _iter_keys(value, f"{path}/{idx}", skip_subtrees=skip_subtrees)


def check_anchor_whitelist_and_prefix(anchors: dict[str, Any]) -> list[ContractIssue]:
    """检查 1 + 检查 4：主对象白名单封口、命名空间前缀禁区扫描。"""
    issues: list[ContractIssue] = []
    whitelist = anchor_whitelist_by_kind()
    for kind, collection in ANCHOR_COLLECTION_BY_KIND.items():
        allowed = whitelist[kind]
        for idx, item in enumerate(anchors.get(collection, []) or []):
            base = f"anchors.json/{collection}/{idx}"
            if not isinstance(item, dict):
                continue
            for key in item.keys():
                if key not in allowed:
                    issues.append(
                        ContractIssue(
                            "ANCHOR_WHITELIST_VIOLATION",
                            f"{base}/{key}",
                            f"{kind} 主锚点出现白名单并集之外的键 '{key}'（疑似夹带外挂/图形/假设字段）。",
                        )
                    )
            # 前缀禁区递归扫描（localExtensions 为受控本地扩展区，允许自定义键）
            for key, key_path in _iter_keys(item, base, skip_subtrees=frozenset({"localExtensions"})):
                if key == "localExtensions":
                    continue
                low = key.lower()
                for prefix in FORBIDDEN_ANCHOR_KEY_PREFIXES:
                    if low.startswith(prefix):
                        issues.append(
                            ContractIssue(
                                "FORBIDDEN_NAMESPACE_PREFIX",
                                key_path,
                                f"主锚点键 '{key}' 命中命名空间禁区前缀 '{prefix}'。",
                            )
                        )
                        break
    return issues


def _collect_target_refs(obj: Any, path: str = "$") -> Iterable[tuple[str, dict[str, Any]]]:
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key == "targetRef" and isinstance(value, dict):
                yield f"{path}/targetRef", value
            yield from _collect_target_refs(value, f"{path}/{key}")
    elif isinstance(obj, list):
        for idx, value in enumerate(obj):
            yield from _collect_target_refs(value, f"{path}/{idx}")


def check_view_isolation(
    view: dict[str, Any],
    view_domain: str,
    anchors: dict[str, Any] | None,
    *,
    root_path: str = "$",
) -> list[ContractIssue]:
    """检查 2 + 检查 3：视图 targetRef 单向存在性、权威属性禁漏与顶层字段白名单。"""
    issues: list[ContractIssue] = []
    index = anchor_index(anchors) if anchors is not None else None

    # 顶层字段白名单（与 Schema 的 additionalProperties:false 互为双保险）
    schema_props = set(load_all_schemas()[view_schema_id(view_domain)].get("properties", {}).keys())
    for key in view.keys():
        if key not in schema_props:
            issues.append(
                ContractIssue(
                    "VIEW_FIELD_NOT_ALLOWED",
                    f"{root_path}/{key}",
                    f"{view_domain} 视图出现契约白名单外的顶层字段 '{key}'。",
                )
            )

    # targetRef 单向引用必须命中已登记主锚点（含 revision 精确匹配）
    for ref_path, ref in _collect_target_refs(view, root_path):
        if index is None:
            continue
        if not all(k in ref for k in ("kind", "id", "revision")):
            continue  # 结构缺失由 Schema 报告
        key = (str(ref["kind"]), str(ref["id"]), str(ref["revision"]))
        if key not in index:
            issues.append(
                ContractIssue(
                    "DANGLING_TARGET_REF",
                    ref_path,
                    f"targetRef 指向未登记的主锚点 {ref['kind']}/{ref['id']}@{ref['revision']}。",
                )
            )

    # 权威属性禁止在视图重定义
    for key, key_path in _iter_keys(view, root_path):
        if key in AUTHORITATIVE_KEYS_FORBIDDEN_IN_VIEWS:
            issues.append(
                ContractIssue(
                    "AUTHORITY_LEAK_TO_VIEW",
                    key_path,
                    f"权威业务属性 '{key}' 只允许定义在 anchors.json 归属对象中，禁止在视图重定义。",
                )
            )
    return issues


def check_canonical_relations(
    anchors: dict[str, Any],
    relations_registry: dict[str, Any] | None = None,
    *,
    formal_zone: bool = True,
) -> list[ContractIssue]:
    """检查 5：规范关系门禁（宽泛关系禁用、端点类型对白名单、writeStatus 门禁、双端存在性）。"""
    issues: list[ContractIssue] = []
    registry = relations_registry or _relations_registry_cached()
    families: dict[str, Any] = registry.get("relationFamilies", {})
    forbidden = set(registry.get("forbiddenBroadRelations", FORBIDDEN_BROAD_RELATIONS))
    index = anchor_index(anchors)
    seen_ids: set[str] = set()

    for idx, rel in enumerate(anchors.get("canonicalRelations", []) or []):
        base = f"anchors.json/canonicalRelations/{idx}"
        if not isinstance(rel, dict):
            continue
        rel_id = rel.get("relationId")
        family = rel.get("relationFamily")
        write_status = rel.get("writeStatus")
        if rel_id in seen_ids:
            issues.append(ContractIssue("DUPLICATE_RELATION_ID", f"{base}/relationId", f"relationId '{rel_id}' 重复。"))
        seen_ids.add(str(rel_id))

        if family in forbidden or family in FORBIDDEN_BROAD_RELATIONS:
            issues.append(
                ContractIssue("FORBIDDEN_BROAD_RELATION", f"{base}/relationFamily", f"禁止使用宽泛关系 '{family}'。")
            )
            continue
        spec = families.get(str(family))
        if spec is None:
            issues.append(
                ContractIssue("UNKNOWN_RELATION_FAMILY", f"{base}/relationFamily", f"关系族 '{family}' 未在注册表登记。")
            )
            continue

        # writeStatus 门禁
        family_status = spec.get("writeStatus")
        if write_status == "pendingReview" and formal_zone:
            issues.append(
                ContractIssue(
                    "PENDING_RELATION_IN_FORMAL_ZONE",
                    f"{base}/writeStatus",
                    f"关系族 '{family}' 为 pendingReview，仅允许留在候选区，禁止写入正式数据区。",
                )
            )
        if write_status == "approved" and family_status != "approved":
            issues.append(
                ContractIssue(
                    "WRITE_STATUS_GATE",
                    f"{base}/writeStatus",
                    f"关系族 '{family}' 的注册状态为 {family_status}，不允许以 approved 写入。",
                )
            )

        # 端点类型对白名单
        source, target = rel.get("source") or {}, rel.get("target") or {}
        pairs = [(p.get("sourceKind"), p.get("targetKind")) for p in spec.get("approvedEndpointPairs", [])]
        if (source.get("kind"), target.get("kind")) not in pairs:
            issues.append(
                ContractIssue(
                    "ENDPOINT_KIND_NOT_ALLOWED",
                    f"{base}/relationFamily",
                    f"关系族 '{family}' 不允许端点对 {source.get('kind')} → {target.get('kind')}。",
                )
            )

        # 双端锚点存在性（kind + id + revision 精确匹配）
        for role, end in (("source", source), ("target", target)):
            key = (str(end.get("kind")), str(end.get("id")), str(end.get("revision")))
            if key not in index:
                issues.append(
                    ContractIssue(
                        "RELATION_ENDPOINT_MISSING",
                        f"{base}/{role}",
                        f"关系端点 {end.get('kind')}/{end.get('id')}@{end.get('revision')} 在 anchors.json 中不存在。",
                    )
                )
    return issues


def validate_anchors(anchors: dict[str, Any], *, root_path: str = "anchors.json") -> list[ContractIssue]:
    """锚点集合全量校验：Schema + 白名单封口 + 前缀禁区 + 规范关系门禁。"""
    issues = validate_against_schema(SCHEMA_ANCHORS, anchors, root_path=root_path)
    issues.extend(check_anchor_whitelist_and_prefix(anchors))
    issues.extend(check_canonical_relations(anchors))
    # 主锚点身份唯一性（kind,id,revision）
    seen: dict[tuple[str, str, str], int] = {}
    for kind, collection in ANCHOR_COLLECTION_BY_KIND.items():
        for idx, item in enumerate(anchors.get(collection, []) or []):
            if not isinstance(item, dict):
                continue
            key = (str(item.get("kind")), str(item.get("id")), str(item.get("revision")))
            if key in seen:
                issues.append(
                    ContractIssue(
                        "DUPLICATE_ANCHOR_IDENTITY",
                        f"{root_path}/{collection}/{idx}",
                        f"主锚点身份重复：{key[0]}/{key[1]}@{key[2]}。",
                    )
                )
            seen[key] = idx
    return issues


def validate_assumptions(assumptions: dict[str, Any], *, root_path: str = "assumptions.json") -> list[ContractIssue]:
    """假设集合校验：Schema（强制 candidate_not_approved + projected_suggestion）+ 键名不得伪装主锚点。"""
    issues = validate_against_schema(SCHEMA_ASSUMPTIONS, assumptions, root_path=root_path)
    seen_ids: set[str] = set()
    for idx, item in enumerate(assumptions.get("assumptions", []) or []):
        if not isinstance(item, dict):
            continue
        base = f"{root_path}/assumptions/{idx}"
        aid = item.get("assumptionId")
        if aid in seen_ids:
            issues.append(ContractIssue("DUPLICATE_ASSUMPTION_ID", f"{base}/assumptionId", f"assumptionId '{aid}' 重复。"))
        seen_ids.add(str(aid))
        if item.get("authorityStatus") != "candidate_not_approved":
            issues.append(
                ContractIssue("ASSUMPTION_MUST_BE_CANDIDATE", f"{base}/authorityStatus", "未批准假设必须标记 candidate_not_approved。")
            )
    return issues


def validate_view(
    view: dict[str, Any],
    view_domain: str,
    anchors: dict[str, Any] | None,
    *,
    root_path: str = "$",
) -> list[ContractIssue]:
    issues = validate_against_schema(view_schema_id(view_domain), view, root_path=root_path)
    issues.extend(check_view_isolation(view, view_domain, anchors, root_path=root_path))
    return issues


def validate_receipt(receipt: dict[str, Any], *, root_path: str = "receipt.json") -> list[ContractIssue]:
    return validate_against_schema(SCHEMA_RECEIPT, receipt, root_path=root_path)


def validate_view_file(rel_path: str, view: dict[str, Any], anchors: dict[str, Any] | None) -> list[ContractIssue]:
    """按文件相对路径推断视图域并校验。"""
    domain = Path(rel_path).stem
    return validate_view(view, domain, anchors, root_path=rel_path)


def validate_case_directory(case_dir: Path) -> list[ContractIssue]:
    """对磁盘上的声明式案例包执行全量契约与隔离校验（仅读文件，不依赖引擎实现）。"""
    case_dir = Path(case_dir)
    issues: list[ContractIssue] = []
    anchors: dict[str, Any] | None = None
    anchors_path = case_dir / "anchors.json"
    assumptions_path = case_dir / "assumptions.json"

    if anchors_path.exists():
        anchors = json.loads(anchors_path.read_text(encoding="utf-8"))
        issues.extend(validate_anchors(anchors, root_path="anchors.json"))
    else:
        issues.append(ContractIssue("MISSING_FILE", "anchors.json", "缺少 anchors.json。"))

    if assumptions_path.exists():
        assumptions = json.loads(assumptions_path.read_text(encoding="utf-8"))
        issues.extend(validate_assumptions(assumptions, root_path="assumptions.json"))
    else:
        issues.append(ContractIssue("MISSING_FILE", "assumptions.json", "缺少 assumptions.json。"))

    scenarios_dir = case_dir / "scenarios"
    if not scenarios_dir.exists():
        issues.append(ContractIssue("MISSING_DIR", "scenarios", "缺少 scenarios/ 目录。"))
        return issues

    for scenario_dir in sorted(p for p in scenarios_dir.iterdir() if p.is_dir()):
        rel_scn = f"scenarios/{scenario_dir.name}"
        if not (scenario_dir / "scenario.yaml").exists():
            issues.append(ContractIssue("MISSING_FILE", f"{rel_scn}/scenario.yaml", "缺少 scenario.yaml。"))
        views_dir = scenario_dir / "views"
        if not views_dir.exists():
            issues.append(ContractIssue("MISSING_DIR", f"{rel_scn}/views", "缺少 views/ 目录。"))
            continue
        for view_path in sorted(views_dir.glob("*.json")):
            domain = view_path.stem
            rel = f"{rel_scn}/views/{view_path.name}"
            if domain not in VIEW_DOMAIN_FILE:
                issues.append(ContractIssue("UNKNOWN_VIEW_DOMAIN", rel, f"未登记的视图域 '{domain}'。"))
                continue
            view = json.loads(view_path.read_text(encoding="utf-8"))
            issues.extend(validate_view(view, domain, anchors, root_path=rel))
        if not (views_dir / "layout_2d.json").exists():
            issues.append(ContractIssue("MISSING_FILE", f"{rel_scn}/views/layout_2d.json", "每个情景必须含 layout_2d.json。"))
    return issues


# ---------------------------------------------------------------------------
# 分视图 SHA-256 摘要
# ---------------------------------------------------------------------------


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(Path(path).read_bytes())


def compute_input_hashes(
    case_dir: Path,
    scenario_dir: Path | None = None,
    *,
    effective_config_sha256: str | None = None,
) -> dict[str, str | None]:
    """计算严格匹配 ``InputHashes`` 结构的分视图 SHA-256 摘要（7 项既有 + 阶段 7A-1 两项）。

    ``scenario_dir`` 为 ``cases/<case>/scenarios/<scenario>`` 目录；为 ``None`` 时视图哈希均为 ``None``。

    阶段 7A-1 新增：

    - ``demandOverrideSha256``：情景存在 ``views/demand_override.json`` 时取其摘要，否则 ``None``；
    - ``effectiveConfigSha256``：由调用方传入的生效配置快照摘要（无快照时为 ``None``）。
    """
    case_dir = Path(case_dir)
    result: dict[str, str | None] = {}
    for key, rel in VIEW_HASH_FILES.items():
        if rel is None:
            result[key] = None
            continue
        if rel.startswith("views/"):
            if scenario_dir is None:
                result[key] = None
                continue
            path = Path(scenario_dir) / rel
        else:
            path = case_dir / rel
        result[key] = sha256_file(path) if path.exists() else None

    override_path = None if scenario_dir is None else Path(scenario_dir) / DEMAND_OVERRIDE_REL
    result["demandOverrideSha256"] = (
        sha256_file(override_path) if override_path is not None and override_path.exists() else None
    )
    result["effectiveConfigSha256"] = effective_config_sha256
    return result


#: 分视图有效性范围（哪些输入哈希变化会使对应计算结果失效）
VALIDITY_SCOPE: dict[str, tuple[str, ...]] = {
    "routingAndTvd": (
        "anchorSha256",
        "layout2dViewSha256",
        "effectiveConfigSha256",
        "demandOverrideSha256",
    ),
    "costAndFleet": (
        "anchorSha256",
        "assumptionsSha256",
        "layout2dViewSha256",
        "effectiveConfigSha256",
        "demandOverrideSha256",
    ),
    "heatmapRender": (
        "anchorSha256",
        "heatmapViewSha256",
        "effectiveConfigSha256",
        "demandOverrideSha256",
    ),
    "blenderExport": ("anchorSha256", "layout2dViewSha256", "blender3dViewSha256"),
}


def scope_changed(
    old_hashes: dict[str, str | None],
    new_hashes: dict[str, str | None],
    scope: str,
) -> bool:
    """判断指定有效性范围内的输入哈希是否发生变化。"""
    keys = VALIDITY_SCOPE[scope]
    return any(old_hashes.get(k) != new_hashes.get(k) for k in keys)
