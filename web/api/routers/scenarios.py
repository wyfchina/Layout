"""情景级接口：读取、无副作用草稿试算、克隆为草稿、视图保存与草稿元素增删。

安全边界（``docs/web-workbench-design.md`` §2.1）：

- 只读基准情景的 ``PUT`` / ``POST elements`` / ``DELETE elements`` 一律 ``403 FORBIDDEN_READONLY_BENCHMARK``；
- 所有写入前先过 ``engine.contracts`` 契约门禁，未通过返回 ``422`` 且磁盘保持原样；
- 草稿情景与新增主锚点强制 ``candidate_not_approved`` + ``projected_suggestion``；
- ``POST .../evaluate`` 为无副作用预览：不写磁盘、不写 SQLite。
"""

from __future__ import annotations

import copy
import shutil
from pathlib import Path
from typing import Any

import yaml
from fastapi import APIRouter, Body, Depends, Query

from engine.adapters.simio_bridge import copy_scenario_calibration_artifacts
from engine.contracts import (
    ANCHOR_COLLECTION_BY_KIND,
    ContractIssue,
    compute_input_hashes,
    validate_anchors,
    validate_view,
)
from engine.parsers.case_loader import CasePackage
from engine.parsers.from_to_matrix import apply_from_to_matrix
from engine.solvers.evaluator import evaluate_scenario
from engine.storage.sqlite_store import LayoutStore
from web.api.deps import (
    SOURCE_WORKSPACE,
    ApiError,
    Settings,
    evaluation_payload,
    get_settings,
    get_store,
    is_case_dir,
    load_package,
    now_iso,
    raise_contract_violation,
    receipt_with_draft_hash,
    resolve_case,
    resolve_scenario,
    scenario_with_layout,
    subjective_mode_or_400,
    validate_identifier,
    workspace_write_lock,
    write_json_atomic,
)
from web.api.schemas import (
    CloneRequest,
    EvaluateRequest,
    FlowElementRequest,
    FromToMatrixRequest,
    StationElementRequest,
)

router = APIRouter(prefix="/api/cases", tags=["scenarios"])

#: 新建草稿工位的默认外轮廓（宽, 深），单位米；局部坐标以放置点为中心
_FOOTPRINT_DEFAULTS: dict[str, tuple[float, float]] = {
    "workstation": (6.0, 4.0),
    "storage": (8.0, 4.0),
    "dock": (6.0, 4.0),
    "buffer": (4.0, 4.0),
    "inspection": (4.0, 3.0),
    "utility": (3.0, 3.0),
}

#: 草稿新增主锚点的统一身份标记
_DRAFT_AUTHORITY = "candidate_not_approved"
_DRAFT_TEMPORAL = "projected_suggestion"
_DRAFT_DATA_ORIGIN = "simulation"
_DRAFT_SOURCE_SYSTEM = "LAYOUT-WORKBENCH"
_DRAFT_STANDARD_MAPPING = {
    "sourceStandard": "Layout Planning Extension",
    "standardEntity": "ManufacturingRole",
    "mappingType": "enterprise_extension",
}
_DRAFT_FLOW_STANDARD_MAPPING = {
    "sourceStandard": "Layout Planning Extension",
    "standardEntity": "MaterialFlowSpec",
    "mappingType": "enterprise_extension",
}


def _require_writable(ref: Any, action: str) -> None:
    if ref.is_read_only:
        raise ApiError(
            403,
            "FORBIDDEN_READONLY_BENCHMARK",
            f"只读基准情景禁止{action}；请先克隆为草稿后再编辑。",
        )


def _next_draft_id(existing: set[str], prefix: str) -> str:
    index = 1
    while f"{prefix}-{index:02d}" in existing:
        index += 1
    return f"{prefix}-{index:02d}"


def _default_footprint(space_class: str | None) -> list[dict[str, float]]:
    width, depth = _FOOTPRINT_DEFAULTS.get(space_class or "", (4.0, 3.0))
    half_w, half_d = width / 2.0, depth / 2.0
    return [
        {"x": -half_w, "y": -half_d},
        {"x": half_w, "y": -half_d},
        {"x": half_w, "y": half_d},
        {"x": -half_w, "y": half_d},
    ]


def _default_ports() -> list[dict[str, Any]]:
    return [
        {
            "portId": "p-io",
            "portType": "bidirectional",
            "localX": 0.0,
            "localY": 0.0,
            "normalAngleDeg": 0.0,
        }
    ]


def _draft_hierarchy_scope(anchors: dict[str, Any], work_unit: str) -> dict[str, str]:
    """沿用案例既有工位的 enterprise/site 层级，避免在引擎层硬编码具体案例编号。"""
    for role in anchors.get("manufacturingRoles", []) or []:
        scope = role.get("hierarchyScope")
        if isinstance(scope, dict):
            return {
                "enterprise": str(scope.get("enterprise", "draft")),
                "site": str(scope.get("site", "draft")),
                "area": "draft",
                "workCenter": "draft",
                "workUnit": work_unit,
            }
    return {
        "enterprise": "draft",
        "site": "draft",
        "area": "draft",
        "workCenter": "draft",
        "workUnit": work_unit,
    }


def _build_draft_role(
    role_id: str,
    display_name: str,
    space_class: str,
    anchors: dict[str, Any],
) -> dict[str, Any]:
    slug = role_id.replace("role-", "")
    timestamp = now_iso()
    return {
        "kind": "ManufacturingRole",
        "id": role_id,
        "revision": "rev-001",
        "dataOrigin": _DRAFT_DATA_ORIGIN,
        "authorityStatus": _DRAFT_AUTHORITY,
        "temporalGroup": _DRAFT_TEMPORAL,
        "sourceSystem": _DRAFT_SOURCE_SYSTEM,
        "sourceRecordId": f"DRAFT-{role_id.upper()}",
        "occurredAt": timestamp,
        "receivedAt": timestamp,
        "recordedAt": timestamp,
        "standardMapping": dict(_DRAFT_STANDARD_MAPPING),
        "roleCode": slug,
        "displayName": display_name,
        "hierarchyScope": _draft_hierarchy_scope(anchors, slug),
        "spaceClass": space_class,
    }


def _anchor_revision(anchors: dict[str, Any], collection: str, anchor_id: str) -> str | None:
    for item in anchors.get(collection, []) or []:
        if str(item.get("id")) == anchor_id:
            return str(item.get("revision", "rev-001"))
    return None


def _identity_ref(kind: str, anchor_id: str, revision: str) -> dict[str, str]:
    return {"kind": kind, "id": anchor_id, "revision": revision}


def _build_draft_flow(flow_id: str, body: FlowElementRequest, anchors: dict[str, Any]) -> dict[str, Any]:
    slug = flow_id.replace("flow-", "")
    timestamp = now_iso()
    from_revision = _anchor_revision(anchors, "manufacturingRoles", body.fromRoleId) or "rev-001"
    to_revision = _anchor_revision(anchors, "manufacturingRoles", body.toRoleId) or "rev-001"

    spec: dict[str, Any] = {
        "kind": "MaterialFlowSpec",
        "id": flow_id,
        "revision": "rev-001",
        "dataOrigin": _DRAFT_DATA_ORIGIN,
        "authorityStatus": _DRAFT_AUTHORITY,
        "temporalGroup": _DRAFT_TEMPORAL,
        "sourceSystem": _DRAFT_SOURCE_SYSTEM,
        "sourceRecordId": f"DRAFT-{flow_id.upper()}",
        "occurredAt": timestamp,
        "receivedAt": timestamp,
        "recordedAt": timestamp,
        "standardMapping": dict(_DRAFT_FLOW_STANDARD_MAPPING),
        "flowCode": slug,
        "displayName": body.displayName,
        "flowType": body.flowType,
        "fromRoleRef": _identity_ref("ManufacturingRole", body.fromRoleId, from_revision),
        "toRoleRef": _identity_ref("ManufacturingRole", body.toRoleId, to_revision),
    }

    optional_fields = {
        "fromPortId": body.fromPortId,
        "toPortId": body.toPortId,
        "partName": body.partName,
        "flowFactor": body.flowFactor,
        "unitLoad": body.unitLoad,
        "tripCountPerPeriod": body.tripCountPerPeriod,
        "closenessGrade": body.closenessGrade,
    }
    for key, value in optional_fields.items():
        if value is not None:
            spec[key] = value

    reference_fields = (
        ("materialRef", "MaterialDefinition", "materialDefinitions", body.materialId),
        ("equipmentProfileRef", "HandlingEquipmentProfile", "handlingEquipmentProfiles", body.equipmentProfileId),
        ("evaluatorRef", "EvaluatorProfile", "evaluatorProfiles", body.evaluatorId),
    )
    for field, kind, collection, anchor_id in reference_fields:
        if anchor_id is None:
            continue
        revision = _anchor_revision(anchors, collection, anchor_id)
        if revision is not None:
            spec[field] = _identity_ref(kind, anchor_id, revision)
    return spec


def _missing_reference_issues(body: FlowElementRequest, anchors: dict[str, Any]) -> list[ContractIssue]:
    """显式拦截悬空引用（anchors 校验只覆盖结构，不覆盖引用存在性）。"""
    issues: list[ContractIssue] = []
    role_ids = {str(role.get("id")) for role in anchors.get("manufacturingRoles", []) or []}
    for field, role_id in (("fromRoleId", body.fromRoleId), ("toRoleId", body.toRoleId)):
        if role_id not in role_ids:
            issues.append(
                ContractIssue(
                    "DANGLING_ROLE_REF",
                    field,
                    f"流线端点工位 '{role_id}' 未在主锚点中登记。",
                )
            )
    references = (
        ("equipmentProfileId", "handlingEquipmentProfiles", body.equipmentProfileId),
        ("materialId", "materialDefinitions", body.materialId),
        ("evaluatorId", "evaluatorProfiles", body.evaluatorId),
    )
    for field, collection, anchor_id in references:
        if anchor_id is None:
            continue
        if _anchor_revision(anchors, collection, anchor_id) is None:
            issues.append(
                ContractIssue(
                    "DANGLING_ANCHOR_REF",
                    field,
                    f"引用的主锚点 '{anchor_id}' 未在 {collection} 中登记。",
                )
            )
    return issues


def _reference_paths(anchors: dict[str, Any], kind: str, anchor_id: str) -> list[str]:
    """列出 ``anchors`` 中引用指定主锚点的位置（不含其自身定义），用于判断能否同步清理主锚点。"""
    collections = set(ANCHOR_COLLECTION_BY_KIND.values())
    found: list[str] = []

    def walk(node: Any, path: str, *, is_definition: bool = False) -> None:
        if isinstance(node, dict):
            if (
                not is_definition
                and node.get("kind") == kind
                and node.get("id") == anchor_id
                and "revision" in node
            ):
                found.append(path)
                return
            for key, value in node.items():
                walk(value, f"{path}/{key}")
        elif isinstance(node, list):
            for index, value in enumerate(node):
                walk(value, f"{path}/{index}")

    for key, value in anchors.items():
        if key in collections and isinstance(value, list):
            for index, item in enumerate(value):
                walk(item, f"anchors.json/{key}/{index}", is_definition=True)
        else:
            walk(value, f"anchors.json/{key}")
    return found


def _reload_and_evaluate(
    package: CasePackage,
    scenario_id: str,
    subjective_mode: str | None = None,
) -> tuple[Any, Any]:
    """写入后重新加载磁盘案例包并评估，保证回执与落盘内容严格一致。"""
    reloaded = load_package(package.case_dir)
    scenario = reloaded.scenario(scenario_id)
    result = evaluate_scenario(reloaded, scenario, subjective_mode=subjective_mode)
    return reloaded, result


@router.get("/{case_id}/scenarios/{scenario_id}")
def get_scenario(
    case_id: str,
    scenario_id: str,
    subjectiveMode: str | None = Query(default=None),
    flowScope: str | None = Query(default=None),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """读取情景元数据、各存在视图 JSON 与完整评估结果（实时确定性计算，不写盘）。

    阶段 7A-1 兼容扩展：可选 ``flowScope`` 查询参数（缺省按案例/情景默认口径解析）。
    """
    locator = resolve_case(settings, case_id)
    ref = resolve_scenario(locator, scenario_id)
    mode = subjective_mode_or_400(subjectiveMode)
    result = evaluate_scenario(ref.package, ref.scenario, subjective_mode=mode, flow_scope=flowScope)
    return {
        "caseId": case_id,
        "scenarioId": scenario_id,
        "scenarioMeta": ref.scenario.meta,
        "isReadOnly": ref.is_read_only,
        "source": ref.source,
        "views": ref.scenario.views,
        "evaluation": evaluation_payload(result),
    }


@router.post("/{case_id}/scenarios/{scenario_id}/evaluate")
def evaluate_draft(
    case_id: str,
    scenario_id: str,
    body: EvaluateRequest,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """无副作用草稿试算（拖拽 150ms 防抖预览核心接口）：不写磁盘、不写 SQLite。"""
    locator = resolve_case(settings, case_id)
    ref = resolve_scenario(locator, scenario_id)
    mode = subjective_mode_or_400(body.subjectiveMode)

    scenario = ref.scenario
    draft = body.layout2dDraft
    if draft is not None:
        issues = validate_view(draft, "layout_2d", ref.package.anchors, root_path="layout2dDraft")
        if issues:
            raise_contract_violation(issues, "草稿布局未通过契约校验，未执行试算。")
        scenario = scenario_with_layout(ref.scenario, draft)

    result = evaluate_scenario(
        ref.package, scenario, subjective_mode=mode, flow_scope=body.flowScope
    )
    payload = evaluation_payload(result)
    if draft is not None:
        payload["receipt"] = receipt_with_draft_hash(result.receipt, draft)
    payload["isDraftPreview"] = True
    payload["changedRoleIds"] = body.changedRoleIds or []
    return payload


@router.post(
    "/{case_id}/scenarios/{scenario_id}/clone",
    status_code=201,
    # 阶段 7A-2b：克隆落盘属工作区写入口，全程持有同一把案例目录写锁
    dependencies=[Depends(workspace_write_lock)],
)
def clone_scenario(
    case_id: str,
    scenario_id: str,
    body: CloneRequest,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """把只读基准或既有情景克隆为 ``output/workspaces/`` 下的可写草稿。"""
    locator = resolve_case(settings, case_id)
    ref = resolve_scenario(locator, scenario_id)
    new_id = validate_identifier(body.newScenarioId, "newScenarioId")

    workspace_case_dir = settings.workspaces_dir / case_id
    target_dir = workspace_case_dir / "scenarios" / new_id
    if target_dir.exists():
        raise ApiError(409, "SCENARIO_ALREADY_EXISTS", f"工作区已存在情景：{new_id}")

    if not is_case_dir(workspace_case_dir):
        workspace_case_dir.mkdir(parents=True, exist_ok=True)
        for name in ("case.yaml", "anchors.json", "assumptions.json"):
            source_file = ref.package.case_dir / name
            if source_file.exists():
                shutil.copyfile(source_file, workspace_case_dir / name)

    views_dir = target_dir / "views"
    views_dir.mkdir(parents=True, exist_ok=True)
    source_views = ref.scenario.scenario_dir / "views"
    for view_path in sorted(source_views.glob("*.json")):
        shutil.copyfile(view_path, views_dir / view_path.name)

    # 阶段 7A-1 第三次复审规格 5 / 第五次复审规格 4：派生草稿必须**保留导入值的来源**并连同
    # **阻断状态**一起继承（侧车 + pending 锁），使克隆后的过期 / 被拒绝校准继续被阻断，而不是
    # 退回「无记录」旧行为把过期值重新当作有效输入。复制口径统一走
    # ``copy_scenario_calibration_artifacts``（与采纳路由共用，第六次复审维护建议 5）。
    copy_scenario_calibration_artifacts(ref.scenario.scenario_dir, target_dir)

    source_meta = ref.scenario.meta
    meta = {
        "scenarioId": new_id,
        "scenarioName": body.scenarioName,
        "scenarioType": "candidate",
        "authorityStatus": _DRAFT_AUTHORITY,
        "temporalGroup": _DRAFT_TEMPORAL,
        "dataOrigin": source_meta.get("dataOrigin", _DRAFT_DATA_ORIGIN),
        "parentScenarioId": scenario_id,
        "description": body.description
        or f"由「{source_meta.get('scenarioName', scenario_id)}」克隆的未批准候选草稿。",
    }
    (target_dir / "scenario.yaml").write_text(
        yaml.safe_dump(meta, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )

    return {
        "caseId": case_id,
        "scenarioId": new_id,
        "scenarioName": body.scenarioName,
        "scenarioType": meta["scenarioType"],
        "authorityStatus": meta["authorityStatus"],
        "temporalGroup": meta["temporalGroup"],
        "parentScenarioId": scenario_id,
        "isReadOnly": False,
        "source": SOURCE_WORKSPACE,
        "workspacePath": str(target_dir),
    }


@router.delete(
    "/{case_id}/scenarios/{scenario_id}",
    # 阶段 7A-2b：情景目录删除与更新事务互斥
    dependencies=[Depends(workspace_write_lock)],
)
def delete_scenario(
    case_id: str,
    scenario_id: str,
    settings: Settings = Depends(get_settings),
    store: LayoutStore = Depends(get_store),
) -> dict[str, Any]:
    """删除仅存在于 ``output/workspaces/`` 的草稿情景，并级联清理其 SQLite 记录。

    边界：

    - 只读基准 / 示例情景一律 ``403 FORBIDDEN_READONLY_BENCHMARK``（``cases/`` 为冻结目录）；
    - 案例下最后一个情景 ``409 LAST_SCENARIO_NOT_DELETABLE``，避免案例变成 0 情景；
    - 该情景仍有排队 / 运行中的寻优任务时 ``409 SCENARIO_BUSY``；
    - 只删 ``workspaces_dir/{case_id}/scenarios/{scenario_id}`` 这一个目录，路径不符即拒绝；
    - 同步清理 ``receipts`` / ``solver_jobs`` / ``governance_reviews`` 中该情景的记录，
      避免同 ID 情景重建后读到已删除情景的历史；
    - 若删除后工作区案例目录下已无任何情景（只剩 ``cases/`` 只读情景可回退），
      连同空壳工作区目录一并清理，否则零情景案例包会在加载时触发 ``NO_SCENARIOS`` 契约失败。
    """
    locator = resolve_case(settings, case_id)
    ref = resolve_scenario(locator, scenario_id)
    if ref.source != SOURCE_WORKSPACE or ref.is_read_only:
        raise ApiError(
            403,
            "FORBIDDEN_READONLY_BENCHMARK",
            "只读基准与示例情景禁止删除；仅可删除工作区草稿情景。",
        )

    workspace_ids = set(locator.workspace.scenarios) if locator.workspace is not None else set()
    read_only_ids = {sid for _source, package in locator.read_only for sid in package.scenarios}
    remaining = sorted((workspace_ids - {scenario_id}) | read_only_ids)
    if not remaining:
        raise ApiError(
            409,
            "LAST_SCENARIO_NOT_DELETABLE",
            f"案例 {case_id} 只剩这一个情景，不能删除；请改用「删除当前自建案例」。",
        )

    busy = [
        job["jobId"]
        for job in store.list_jobs(case_id=case_id, scenario_id=scenario_id, limit=50)
        if job["status"] in ("queued", "running")
    ]
    if busy:
        raise ApiError(
            409,
            "SCENARIO_BUSY",
            f"情景 {scenario_id} 仍有排队或运行中的寻优任务，请等待结束或先取消后再删除。",
        )

    scenario_dir = ref.scenario.scenario_dir.resolve()
    expected_parent = (settings.workspaces_dir / case_id / "scenarios").resolve()
    if scenario_dir.parent != expected_parent or scenario_dir.name != scenario_id:
        raise ApiError(
            403,
            "FORBIDDEN_SCENARIO_PATH",
            "情景目录不在工作区预期位置，拒绝删除。",
        )

    shutil.rmtree(scenario_dir)
    removed_records = store.delete_scenario_records(case_id, scenario_id)

    # 工作区已无任何情景：清理空壳工作区目录，案例回退为只读包（避免 NO_SCENARIOS 契约失败）
    workspace_case_dir = expected_parent.parent
    workspace_case_removed = False
    if not (workspace_ids - {scenario_id}) and workspace_case_dir == (
        settings.workspaces_dir / case_id
    ).resolve():
        shutil.rmtree(workspace_case_dir)
        workspace_case_removed = True

    return {
        "caseId": case_id,
        "scenarioId": scenario_id,
        "deleted": True,
        "removedRecords": removed_records,
        "remainingScenarioIds": remaining,
        "workspaceCaseRemoved": workspace_case_removed,
    }


@router.put(
    "/{case_id}/scenarios/{scenario_id}/views/layout_2d",
    # 阶段 7A-2b：保存布局落盘属工作区写入口，全程持有同一把案例目录写锁
    dependencies=[Depends(workspace_write_lock)],
)
def save_layout_2d(
    case_id: str,
    scenario_id: str,
    payload: dict[str, Any] = Body(...),
    settings: Settings = Depends(get_settings),
    store: LayoutStore = Depends(get_store),
) -> dict[str, Any]:
    """校验并保存草稿 2D 布局，重算评估并把回执写入 ``output/layout.db``。"""
    locator = resolve_case(settings, case_id)
    ref = resolve_scenario(locator, scenario_id)
    _require_writable(ref, "保存 2D 布局")

    issues = validate_view(payload, "layout_2d", ref.package.anchors, root_path="views/layout_2d.json")
    if issues:
        raise_contract_violation(issues, "视图契约校验未通过，未写入磁盘。")

    view_path = ref.scenario.view_paths.get("layout_2d") or (
        ref.scenario.scenario_dir / "views" / "layout_2d.json"
    )
    write_json_atomic(Path(view_path), payload)

    result = evaluate_scenario(ref.package, scenario_with_layout(ref.scenario, payload))
    store.save_receipt(result.receipt)
    return {
        "caseId": case_id,
        "scenarioId": scenario_id,
        "isReadOnly": False,
        "viewDomain": "layout_2d",
        "inputHashes": result.input_hashes,
        "evaluation": evaluation_payload(result),
    }


@router.put(
    "/{case_id}/scenarios/{scenario_id}/views/heatmap_viz",
    # 阶段 7A-2b：保存热力图视图落盘属工作区写入口
    dependencies=[Depends(workspace_write_lock)],
)
def save_heatmap_viz(
    case_id: str,
    scenario_id: str,
    payload: dict[str, Any] = Body(...),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """校验并保存热力图外挂视图；``anchorSha256`` 与 ``layout2dViewSha256`` 保持不变。"""
    locator = resolve_case(settings, case_id)
    ref = resolve_scenario(locator, scenario_id)
    _require_writable(ref, "保存热力图视图")

    issues = validate_view(payload, "heatmap_viz", ref.package.anchors, root_path="views/heatmap_viz.json")
    if issues:
        raise_contract_violation(issues, "视图契约校验未通过，未写入磁盘。")

    view_path = ref.scenario.scenario_dir / "views" / "heatmap_viz.json"
    write_json_atomic(view_path, payload)
    return {
        "caseId": case_id,
        "scenarioId": scenario_id,
        "isReadOnly": False,
        "viewDomain": "heatmap_viz",
        "inputHashes": compute_input_hashes(ref.package.case_dir, ref.scenario.scenario_dir),
    }


@router.post(
    "/{case_id}/scenarios/{scenario_id}/elements/station",
    # 阶段 7A-2b：新增主锚点落盘属工作区写入口
    dependencies=[Depends(workspace_write_lock)],
)
def add_station_element(
    case_id: str,
    scenario_id: str,
    body: StationElementRequest,
    settings: Settings = Depends(get_settings),
    store: LayoutStore = Depends(get_store),
) -> dict[str, Any]:
    """在草稿工作区放置已有工位或新建草稿工位（写前过 ``validate_anchors`` + ``validate_view`` 双校验）。"""
    locator = resolve_case(settings, case_id)
    ref = resolve_scenario(locator, scenario_id)
    _require_writable(ref, "新增工位")

    anchors = copy.deepcopy(ref.package.anchors)
    layout = copy.deepcopy(ref.scenario.layout)
    roles = anchors.setdefault("manufacturingRoles", [])
    role_ids = {str(role.get("id")) for role in roles}
    placed_ids = {str(item["targetRef"]["id"]) for item in layout.get("placements", [])}

    if body.roleId:
        if body.roleId not in role_ids:
            raise ApiError(404, "ANCHOR_NOT_FOUND", f"主锚点中不存在工位：{body.roleId}")
        if body.roleId in placed_ids:
            raise ApiError(409, "ELEMENT_ALREADY_EXISTS", f"工位已在平面图中放置：{body.roleId}")
        role = next(item for item in roles if str(item.get("id")) == body.roleId)
        role_id = body.roleId
    else:
        if not body.displayName or not body.spaceClass:
            raise ApiError(400, "INVALID_PARAMETER", "新建工位必须同时提供 displayName 与 spaceClass。")
        role_id = _next_draft_id(role_ids, "role-draft")
        role = _build_draft_role(role_id, body.displayName, body.spaceClass, anchors)
        roles.append(role)

    placement = {
        "targetRef": _identity_ref("ManufacturingRole", role_id, str(role.get("revision", "rev-001"))),
        "posX": body.posX,
        "posY": body.posY,
        "rotationDeg": body.rotationDeg,
        "footprintPolygon": (
            [point.model_dump() for point in body.footprintPolygon]
            if body.footprintPolygon
            else _default_footprint(body.spaceClass)
        ),
        "ioPorts": (
            [port.model_dump() for port in body.ioPorts] if body.ioPorts else _default_ports()
        ),
        "isLocked": body.isLocked,
    }
    layout.setdefault("placements", []).append(placement)

    issues = [
        *validate_anchors(anchors),
        *validate_view(layout, "layout_2d", anchors, root_path="views/layout_2d.json"),
    ]
    if issues:
        raise_contract_violation(issues, "新增工位未通过契约双校验，未写入磁盘。")

    write_json_atomic(ref.package.case_dir / "anchors.json", anchors)
    write_json_atomic(ref.scenario.scenario_dir / "views" / "layout_2d.json", layout)

    reloaded, result = _reload_and_evaluate(ref.package, scenario_id)
    store.save_receipt(result.receipt)
    return {
        "caseId": case_id,
        "scenarioId": scenario_id,
        "isReadOnly": False,
        "roleId": role_id,
        "anchors": reloaded.anchors,
        "layout_2d": reloaded.scenario(scenario_id).layout,
        "inputHashes": result.input_hashes,
        "evaluation": evaluation_payload(result),
    }


@router.post(
    "/{case_id}/scenarios/{scenario_id}/elements/flow",
    # 阶段 7A-2b：新增物流流落盘属工作区写入口
    dependencies=[Depends(workspace_write_lock)],
)
def add_flow_element(
    case_id: str,
    scenario_id: str,
    body: FlowElementRequest,
    settings: Settings = Depends(get_settings),
    store: LayoutStore = Depends(get_store),
) -> dict[str, Any]:
    """在草稿工作区新建 ``candidate_not_approved`` 搬运流线（写前过 ``validate_anchors``）。"""
    locator = resolve_case(settings, case_id)
    ref = resolve_scenario(locator, scenario_id)
    _require_writable(ref, "新增流线")

    anchors = copy.deepcopy(ref.package.anchors)
    reference_issues = _missing_reference_issues(body, anchors)
    if reference_issues:
        raise_contract_violation(reference_issues, "新建流线引用了未登记的主锚点，未写入磁盘。")

    flows = anchors.setdefault("materialFlowSpecs", [])
    flow_id = _next_draft_id({str(item.get("id")) for item in flows}, "flow-draft")
    flows.append(_build_draft_flow(flow_id, body, anchors))

    issues = validate_anchors(anchors)
    if issues:
        raise_contract_violation(issues, "新建流线未通过主锚点契约校验，未写入磁盘。")

    write_json_atomic(ref.package.case_dir / "anchors.json", anchors)

    reloaded, result = _reload_and_evaluate(ref.package, scenario_id)
    store.save_receipt(result.receipt)
    return {
        "caseId": case_id,
        "scenarioId": scenario_id,
        "isReadOnly": False,
        "flowId": flow_id,
        "anchors": reloaded.anchors,
        "inputHashes": result.input_hashes,
        "evaluation": evaluation_payload(result),
    }


@router.delete(
    "/{case_id}/scenarios/{scenario_id}/elements/station/{role_id}",
    # 阶段 7A-2b：删除主锚点落盘属工作区写入口
    dependencies=[Depends(workspace_write_lock)],
)
def delete_station_element(
    case_id: str,
    scenario_id: str,
    role_id: str,
    settings: Settings = Depends(get_settings),
    store: LayoutStore = Depends(get_store),
) -> dict[str, Any]:
    """从草稿工作区移除未锁定工位（只读基准 403；写前过 ``validate_anchors`` + ``validate_view`` 双校验）。

    仅从 ``layout_2d.placements`` 移除放置；若该工位属草稿新增主锚点且无任何引用，
    同步清理工作区 ``anchors.json``。仍被流线/间距规则引用的工位只移除放置，
    相关流线会在重算后转为「起点或终点槽位未在平面图中放置」的不可达断路。
    """
    locator = resolve_case(settings, case_id)
    ref = resolve_scenario(locator, scenario_id)
    _require_writable(ref, "移除工位")
    validate_identifier(role_id, "role_id")

    anchors = copy.deepcopy(ref.package.anchors)
    layout = copy.deepcopy(ref.scenario.layout)
    placements = layout.get("placements", [])
    placement = next(
        (item for item in placements if str(item["targetRef"]["id"]) == role_id),
        None,
    )
    if placement is None:
        raise ApiError(404, "ELEMENT_NOT_FOUND", f"平面图中不存在工位放置：{role_id}")
    if placement.get("isLocked"):
        raise ApiError(409, "ELEMENT_LOCKED", f"工位已锁定位置，请先解锁后再移除：{role_id}")

    layout["placements"] = [item for item in placements if str(item["targetRef"]["id"]) != role_id]

    roles = anchors.get("manufacturingRoles", [])
    role = next((item for item in roles if str(item.get("id")) == role_id), None)
    removed_anchor = bool(
        role is not None
        and role.get("authorityStatus") == _DRAFT_AUTHORITY
        and role.get("temporalGroup") == _DRAFT_TEMPORAL
        and not _reference_paths(anchors, "ManufacturingRole", role_id)
    )
    if removed_anchor:
        anchors["manufacturingRoles"] = [item for item in roles if str(item.get("id")) != role_id]

    issues = [
        *validate_anchors(anchors),
        *validate_view(layout, "layout_2d", anchors, root_path="views/layout_2d.json"),
    ]
    if issues:
        raise_contract_violation(issues, "移除工位未通过契约双校验，未写入磁盘。")

    if removed_anchor:
        write_json_atomic(ref.package.case_dir / "anchors.json", anchors)
    write_json_atomic(ref.scenario.scenario_dir / "views" / "layout_2d.json", layout)

    reloaded, result = _reload_and_evaluate(ref.package, scenario_id)
    store.save_receipt(result.receipt)
    return {
        "caseId": case_id,
        "scenarioId": scenario_id,
        "isReadOnly": False,
        "roleId": role_id,
        "removedAnchor": removed_anchor,
        "anchors": reloaded.anchors,
        "layout_2d": reloaded.scenario(scenario_id).layout,
        "inputHashes": result.input_hashes,
        "evaluation": evaluation_payload(result),
    }


@router.delete(
    "/{case_id}/scenarios/{scenario_id}/elements/flow/{flow_id}",
    # 阶段 7A-2b：删除物流流落盘属工作区写入口
    dependencies=[Depends(workspace_write_lock)],
)
def delete_flow_element(
    case_id: str,
    scenario_id: str,
    flow_id: str,
    settings: Settings = Depends(get_settings),
    store: LayoutStore = Depends(get_store),
) -> dict[str, Any]:
    """从草稿工作区 ``anchors.json`` 移除指定搬运流线（只读基准 403；写前过 ``validate_anchors``）。"""
    locator = resolve_case(settings, case_id)
    ref = resolve_scenario(locator, scenario_id)
    _require_writable(ref, "移除流线")
    validate_identifier(flow_id, "flow_id")

    anchors = copy.deepcopy(ref.package.anchors)
    flows = anchors.get("materialFlowSpecs", [])
    if not any(str(item.get("id")) == flow_id for item in flows):
        raise ApiError(404, "ELEMENT_NOT_FOUND", f"主锚点中不存在流线：{flow_id}")

    anchors["materialFlowSpecs"] = [item for item in flows if str(item.get("id")) != flow_id]

    def _relation_hits(relation: Any) -> bool:
        if not isinstance(relation, dict):
            return False
        return any(
            isinstance(end, dict)
            and end.get("kind") == "MaterialFlowSpec"
            and str(end.get("id")) == flow_id
            for end in (relation.get("source"), relation.get("target"))
        )

    relations = anchors.get("canonicalRelations", []) or []
    removed_relation_ids = [str(rel.get("relationId")) for rel in relations if _relation_hits(rel)]
    if removed_relation_ids:
        anchors["canonicalRelations"] = [rel for rel in relations if not _relation_hits(rel)]

    layout = copy.deepcopy(ref.scenario.layout)
    overrides = layout.get("flowOverrides")
    layout_changed = False
    if isinstance(overrides, list):
        kept = [
            item
            for item in overrides
            if not (
                isinstance(item, dict)
                and str((item.get("targetRef") or {}).get("id")) == flow_id
            )
        ]
        if len(kept) != len(overrides):
            layout["flowOverrides"] = kept
            layout_changed = True

    issues = validate_anchors(anchors)
    if layout_changed:
        issues.extend(validate_view(layout, "layout_2d", anchors, root_path="views/layout_2d.json"))
    if issues:
        raise_contract_violation(issues, "移除流线未通过主锚点契约校验，未写入磁盘。")

    write_json_atomic(ref.package.case_dir / "anchors.json", anchors)
    if layout_changed:
        write_json_atomic(ref.scenario.scenario_dir / "views" / "layout_2d.json", layout)

    reloaded, result = _reload_and_evaluate(ref.package, scenario_id)
    store.save_receipt(result.receipt)
    return {
        "caseId": case_id,
        "scenarioId": scenario_id,
        "isReadOnly": False,
        "flowId": flow_id,
        "removedRelationIds": removed_relation_ids,
        "anchors": reloaded.anchors,
        "inputHashes": result.input_hashes,
        "evaluation": evaluation_payload(result),
    }


@router.put(
    "/{case_id}/scenarios/{scenario_id}/elements/from-to-matrix",
    # 阶段 7A-2b：from-to 矩阵落盘属工作区写入口（dryRun=true 亦取锁，行为为安全超集）
    dependencies=[Depends(workspace_write_lock)],
)
def update_from_to_matrix_route(
    case_id: str,
    scenario_id: str,
    body: FromToMatrixRequest,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    locator = resolve_case(settings, case_id)
    ref = resolve_scenario(locator, scenario_id)
    _require_writable(ref, "编辑 From-To 矩阵")
    result = apply_from_to_matrix(
        ref.package.anchors,
        [cell.model_dump() for cell in body.cells],
        default_equipment_id=body.defaultEquipmentId,
        created_at=now_iso(),
        zero_policy=body.zeroPolicy,
        dry_run=body.dryRun,
        case=ref.package,
        scenario=ref.scenario,
        evaluator=evaluate_scenario,
    )
    if not result.get("valid"):
        if body.dryRun:
            result.pop("anchors", None)
            result["evaluationPreview"] = None
            return result
        raise ApiError(422, "IMPORT_VALIDATION_FAILED", "From-To 矩阵校验失败，未写入磁盘。", result.get("issues", []))
    if body.dryRun:
        preview = result.get("evaluation")
        result.pop("anchors", None)
        result["evaluationPreview"] = evaluation_payload(preview) if preview is not None else None
        result.pop("evaluation", None)
        return result
    write_json_atomic(ref.package.case_dir / "anchors.json", result["anchors"])
    reloaded, evaluated = _reload_and_evaluate(ref.package, scenario_id)
    store = LayoutStore(settings.db_path)
    try:
        store.save_receipt(evaluated.receipt)
    finally:
        store.close()
    return {
        "valid": True,
        "dryRun": False,
        "summary": result["summary"],
        "changes": result["changes"],
        "issues": result["issues"],
        "anchors": reloaded.anchors,
        "inputHashes": evaluated.input_hashes,
        "evaluation": evaluation_payload(evaluated),
    }
