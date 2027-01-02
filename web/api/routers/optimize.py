"""显式布局寻优与敏感性推演接口（阶段 3A，接口 #17–#23）。

安全边界（设计 §5）：

- 寻优为异步任务（``POST .../optimize`` 返回 202 + ``jobId``），不阻塞请求、不修改当前情景；
- 候选「采纳」只在 ``output/workspaces/<case_id>/scenarios/<newScenarioId>/`` 落盘，
  强制 ``candidate_not_approved`` + ``projected_suggestion`` + ``simulation``，绝不覆写基准；
- 敏感性与拥堵推演为纯内存推演：不写磁盘、不写 SQLite，输出统一标 ``isHypothetical``；
- 写入前一律过 ``engine.contracts`` 契约门禁，未通过返回 422 且磁盘保持原样。
"""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from dataclasses import replace
from typing import Any

import yaml
from fastapi import APIRouter, Body, Depends

from engine.adapters.simio_bridge import (
    calibration_state_for_run,
    copy_scenario_calibration_artifacts,
    des_sim_calibration_state,
)
from engine.contracts import compute_input_hashes, validate_view
from engine.parsers.case_lock import workspace_case_write_lock
from engine.solvers import metric_policy as mp
from engine.solvers.evaluator import evaluate_scenario, resolve_effective_config
from engine.solvers.feasibility import compute_feasibility_map
from engine.solvers.pareto import CorridorValidationError, validate_candidate_corridors
from engine.solvers.sensitivity import congestion, run_sensitivity
from engine.solvers.slot_generator import DEFAULT_STRATEGIES, generate_candidate_slots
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
    resolve_case,
    resolve_scenario,
    subjective_mode_or_400,
    validate_identifier,
    workspace_write_lock,
    write_json_atomic,
)
from web.api.jobs import get_job_manager, job_view, load_job_row
from web.api.routers.scenarios import (
    _DRAFT_AUTHORITY,
    _DRAFT_DATA_ORIGIN,
    _DRAFT_TEMPORAL,
    _require_writable,
)
from web.api.schemas import (
    AdoptRequest,
    CongestionRequest,
    FeasibilityMapRequest,
    GenerateSlotsRequest,
    OptimizeRequest,
    ParetoOptimizeRequest,
    SensitivityRequest,
)

router = APIRouter(prefix="/api/cases", tags=["optimize"])
jobs_router = APIRouter(prefix="/api/jobs", tags=["jobs"])


def _apply_objective_weights(
    solver_opt: dict[str, Any], weights: dict[str, float] | None
) -> dict[str, Any]:
    """阶段 7A-1：把请求级目标权重覆盖合并进 ``solver_opt``（不修改入参对象）。"""
    if not weights:
        return solver_opt
    merged = dict(solver_opt)
    current = dict(merged.get("objectiveWeights") or {})
    for key, value in weights.items():
        current[str(key)] = float(value)
    merged["objectiveWeights"] = current
    return merged


def _merged_flow_scope(solver_opt: dict[str, Any], body_scope: str | None) -> str | None:
    """请求级来源缺省时回落到**合并后** ``solver_opt`` 的声明（预检与内层求解必须同参）。"""
    if body_scope:
        return body_scope
    declared = solver_opt.get("physicalDistanceScope")
    return str(declared) if declared else None


def _precheck_physical_scope(
    ref: Any,
    mode: str | None,
    flow_scope: str | None,
    *,
    metric: str | None = None,
    requested_weights: dict[str, Any] | None = None,
) -> str | None:
    """阶段 7A-1：异步入队**前**按合并后的参数与目标预判口径异常。

    预检与内层求解共用 :func:`metric_policy.resolve_request_scope_for_metric`：
    指标蕴含唯一来源时与显式来源矛盾直接 422（``MetricPolicyError`` 由全局处理器转 422），
    合法请求（只传指标、或只声明 ``solver_opt`` 级来源）不再被误拒。返回最终生效来源。

    阶段 7A-1 第二次复审第 7 项：预检与内层求解对「是否需要物理来源」必须同判——
    纯 SU 目标（只请求 ``subjectivePreference``）不依赖物理选源，不得被物理来源歧义拦截；
    需要物理来源时仍按原流程要求来源已解析。
    """
    resolved_scope = mp.resolve_request_scope_for_metric(metric, flow_scope)
    needs_physical = mp.objective_needs_physical_source(requested_weights)
    subjective_requested = mp.objective_requests_subjective(requested_weights)
    require_physical = needs_physical or not subjective_requested
    config = resolve_effective_config(
        ref.package,
        ref.scenario,
        subjective_mode=mode,
        flow_scope=resolved_scope,
        require_resolved_physical=require_physical,
        require_complete_conversion=needs_physical,
        ranking_metric=metric if metric in mp.PHYSICAL_RANKING_METRICS else None,
    )
    if metric is not None:
        # 第四次复审规范 2 & 规格 6：入队前用与 Pareto 外层完全一致的 resolve_pareto_metric
        # 核对所需来源是否真实存在，避免缺失 FT/PR 的请求返回 202 到后台才失败。
        mp.resolve_pareto_metric(metric, config["sources"], requested_weights)
    return resolved_scope


def _pareto_precheck_weights(solver_opt: dict[str, Any], metric: str | None) -> dict[str, Any]:
    """Pareto 预检用的生效权重（复用 ``metric_policy`` 唯一映射）。"""
    return mp.pareto_precheck_weights(solver_opt, metric)


def _job_row(settings: Settings, job_id: str) -> dict[str, Any]:
    validate_identifier(job_id, "job_id")
    row = get_job_manager(settings.db_path).snapshot(job_id) or load_job_row(settings.db_path, job_id)
    if row is None:
        raise ApiError(404, "JOB_NOT_FOUND", f"寻优任务不存在：{job_id}")
    return row


def adopt_workspace_write_lock(job_id: str, settings: Settings = Depends(get_settings)) -> Iterator[None]:
    """阶段 7A-2b：采纳候选无 ``case_id`` 路径参数，按 job 行解析出的 caseId 取同一把工作区写锁。"""
    row = _job_row(settings, job_id)
    with workspace_case_write_lock(settings.workspaces_dir / str(row["caseId"])):
        yield


@router.put(
    "/{case_id}/scenarios/{scenario_id}/views/solver_opt",
    # 阶段 7A-2b：保存 solver_opt.json 属工作区写入口，全程持有同一把案例目录写锁
    dependencies=[Depends(workspace_write_lock)],
)
def save_solver_opt(
    case_id: str,
    scenario_id: str,
    payload: dict[str, Any] = Body(...),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """校验并保存寻优参数视图（只读基准 403；不通过契约 422 且不落盘）。"""
    locator = resolve_case(settings, case_id)
    ref = resolve_scenario(locator, scenario_id)
    _require_writable(ref, "保存寻优参数")

    issues = validate_view(payload, "solver_opt", ref.package.anchors, root_path="views/solver_opt.json")
    if issues:
        raise_contract_violation(issues, "视图契约校验未通过，未写入磁盘。")

    view_path = ref.scenario.scenario_dir / "views" / "solver_opt.json"
    write_json_atomic(view_path, payload)
    return {
        "caseId": case_id,
        "scenarioId": scenario_id,
        "isReadOnly": False,
        "viewDomain": "solver_opt",
        "inputHashes": compute_input_hashes(ref.package.case_dir, ref.scenario.scenario_dir),
    }


@router.post("/{case_id}/scenarios/{scenario_id}/optimize", status_code=202)
def submit_optimize(
    case_id: str,
    scenario_id: str,
    body: OptimizeRequest,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """提交异步寻优任务：不阻塞请求、不修改当前情景，返回 ``jobId`` 与 ``queued``。"""
    locator = resolve_case(settings, case_id)
    ref = resolve_scenario(locator, scenario_id)
    mode = subjective_mode_or_400(body.subjectiveMode)

    solver_opt = body.solverOptOverride
    if solver_opt is not None:
        issues = validate_view(
            solver_opt, "solver_opt", ref.package.anchors, root_path="solverOptOverride"
        )
        if issues:
            raise_contract_violation(issues, "寻优参数未通过契约校验，未提交任务。")
    else:
        solver_opt = ref.scenario.view("solver_opt")
        if solver_opt is None:
            raise ApiError(
                422,
                "SOLVER_OPT_MISSING",
                "该情景未配置 views/solver_opt.json，请在请求体提供 solverOptOverride。",
            )

    solver_opt = _apply_objective_weights(solver_opt, body.objectiveWeights)
    if body.objectiveWeights:
        issues = validate_view(
            solver_opt, "solver_opt", ref.package.anchors, root_path="solverOptOverride"
        )
        if issues:
            raise_contract_violation(issues, "目标权重覆盖后寻优参数未通过契约校验，未提交任务。")
    # 阶段 7A-1 返修：预检与入队用**同一**份合并后来源（请求级 > solver_opt 级）
    merged_scope = _merged_flow_scope(solver_opt, body.physicalDistanceScope)
    effective_scope = _precheck_physical_scope(
        ref, mode, merged_scope, requested_weights=solver_opt.get("objectiveWeights")
    )

    manager = get_job_manager(settings.db_path)
    state = manager.submit(
        case_id=case_id,
        scenario_id=scenario_id,
        case_dir=ref.package.case_dir,
        solver_opt=solver_opt,
        subjective_mode=mode,
        mip_backend=body.mipBackend,
        gurobi_threads=body.gurobiThreads,
        max_relocation_budget=body.maxRelocationBudget,
        max_relocated_count=body.maxRelocatedCount,
        relocation_cost_by_role=body.relocationCostByRole,
        flow_scope=effective_scope,
    )
    return {
        "jobId": state.job_id,
        "status": "queued",
        "caseId": case_id,
        "scenarioId": scenario_id,
        "solverMethod": state.solver_method,
    }


@router.post("/{case_id}/scenarios/{scenario_id}/solver/generate-slots")
def generate_slots(
    case_id: str,
    scenario_id: str,
    body: GenerateSlotsRequest,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """``#44`` 自动候选槽位采样（纯内存零写盘，不修改当前情景）。"""
    locator = resolve_case(settings, case_id)
    ref = resolve_scenario(locator, scenario_id)

    layout_override: dict[str, Any] | None = None
    if body.layout2dDraft is not None:
        issues = validate_view(
            body.layout2dDraft, "layout_2d", ref.package.anchors, root_path="layout2dDraft"
        )
        if issues:
            raise_contract_violation(issues, "草稿平面未通过契约校验，未生成候选槽位。")
        layout_override = body.layout2dDraft

    try:
        return generate_candidate_slots(
            ref.package,
            ref.scenario,
            layout_override=layout_override,
            movable_role_ids=body.movableRoleIds,
            strategies=tuple(body.strategies) if body.strategies is not None else DEFAULT_STRATEGIES,
            step_m=body.stepM,
            aisle_clearance_m=body.aisleClearanceM,
            min_slot_spacing_m=body.minSlotSpacingM,
            max_slots=body.maxSlots,
            allowed_rotations_deg=body.allowedRotationsDeg,
            require_aisle_access=body.requireAisleAccess,
        )
    except ValueError as exc:
        raise ApiError(400, "INVALID_PARAMETER", str(exc)) from exc


@router.post("/{case_id}/scenarios/{scenario_id}/feasibility-map")
def feasibility_map(
    case_id: str,
    scenario_id: str,
    body: FeasibilityMapRequest,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """``#45`` 单工位红黄绿可行域与最近吸附（纯内存零写盘）。"""
    locator = resolve_case(settings, case_id)
    ref = resolve_scenario(locator, scenario_id)

    layout_override: dict[str, Any] | None = None
    if body.layout2dDraft is not None:
        issues = validate_view(
            body.layout2dDraft, "layout_2d", ref.package.anchors, root_path="layout2dDraft"
        )
        if issues:
            raise_contract_violation(issues, "草稿平面未通过契约校验，未计算可行域。")
        layout_override = body.layout2dDraft

    layout = layout_override if layout_override is not None else ref.scenario.layout
    placed_role_ids = {
        str(item["targetRef"]["id"]) for item in layout.get("placements", [])
    }
    if body.roleId not in placed_role_ids:
        raise ApiError(404, "ROLE_NOT_FOUND", f"当前平面中不存在工位：{body.roleId}")

    try:
        payload = compute_feasibility_map(
            ref.package,
            ref.scenario,
            body.roleId,
            layout_override=layout_override,
            rotation_deg=body.rotationDeg,
            grid_step_m=body.gridStepM,
            allow_rotation_search=body.allowRotationSearch,
            aisle_clearance_m=body.aisleClearanceM,
        )
    except ValueError as exc:
        raise ApiError(400, "INVALID_PARAMETER", str(exc)) from exc

    return {"caseId": case_id, "scenarioId": scenario_id, **payload}


@router.post("/{case_id}/scenarios/{scenario_id}/optimize/pareto", status_code=202)
def submit_pareto_optimize(
    case_id: str,
    scenario_id: str,
    body: ParetoOptimizeRequest,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """``#46`` 预算 ε-约束 Pareto + 备选走廊联合寻优（异步任务；走廊校验同步执行）。"""
    locator = resolve_case(settings, case_id)
    ref = resolve_scenario(locator, scenario_id)
    mode = subjective_mode_or_400(body.subjectiveMode)

    solver_opt = body.solverOptOverride
    if solver_opt is not None:
        issues = validate_view(
            solver_opt, "solver_opt", ref.package.anchors, root_path="solverOptOverride"
        )
        if issues:
            raise_contract_violation(issues, "寻优参数未通过契约校验，未提交任务。")
    else:
        solver_opt = ref.scenario.view("solver_opt")
        if solver_opt is None:
            raise ApiError(
                422,
                "SOLVER_OPT_MISSING",
                "该情景未配置 views/solver_opt.json，请在请求体提供 solverOptOverride。",
            )

    corridors = [item.model_dump() for item in body.candidateCorridors]
    try:
        validate_candidate_corridors(ref.package, ref.scenario, corridors)
    except CorridorValidationError as exc:
        raise ApiError(
            422,
            "CORRIDOR_VALIDATION_FAILED",
            "备选走廊校验未通过，未提交任务。",
            issues=[
                {
                    "code": str(item.get("code")),
                    "path": (
                        f"candidateCorridors[{item['corridorId']}]"
                        if item.get("corridorId")
                        else "candidateCorridors"
                    ),
                    "message": str(item.get("message")),
                }
                for item in exc.to_issues()
            ],
        ) from exc

    solver_opt = _apply_objective_weights(solver_opt, body.objectiveWeights)
    if body.objectiveWeights:
        issues = validate_view(
            solver_opt, "solver_opt", ref.package.anchors, root_path="solverOptOverride"
        )
        if issues:
            raise_contract_violation(issues, "目标权重覆盖后寻优参数未通过契约校验，未提交任务。")
    # 阶段 7A-1 返修：paretoMetric 蕴含唯一来源，与显式来源矛盾必须入队前 422；
    # 只传指标（歧义案例）不再被物理来源歧义误拒。
    merged_scope = _merged_flow_scope(solver_opt, body.physicalDistanceScope)
    effective_scope = _precheck_physical_scope(
        ref,
        mode,
        merged_scope,
        metric=body.paretoMetric,
        requested_weights=_pareto_precheck_weights(solver_opt, body.paretoMetric),
    )

    manager = get_job_manager(settings.db_path)
    state = manager.submit_pareto(
        case_id=case_id,
        scenario_id=scenario_id,
        case_dir=ref.package.case_dir,
        solver_opt=solver_opt,
        subjective_mode=mode,
        mip_backend=body.mipBackend,
        gurobi_threads=body.gurobiThreads,
        budget_levels=body.budgetLevels,
        max_open_corridors=body.maxOpenCorridors,
        candidate_corridors=corridors,
        relocation_cost_by_role=body.relocationCostByRole,
        max_relocated_count=body.maxRelocatedCount,
        pareto_metric=body.paretoMetric,
        flow_scope=effective_scope,
    )
    return {
        "jobId": state.job_id,
        "status": "queued",
        "jobKind": "pareto",
        "caseId": case_id,
        "scenarioId": scenario_id,
        "solverMethod": state.solver_method,
    }


@jobs_router.get("/{job_id}")
def get_job(job_id: str, settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    """任务状态、进度与候选方案列表（候选均经阶段 1 权威复核）。"""
    return job_view(_job_row(settings, job_id))


@jobs_router.post("/{job_id}/cancel")
def cancel_job(job_id: str, settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    """置取消标志：已排队任务直接取消，运行中任务在轮次 / 迭代步之间响应。"""
    manager = get_job_manager(settings.db_path)
    state = manager.cancel(job_id)
    row = manager.snapshot(job_id) if state is not None else None
    if row is not None:
        return job_view(row)
    row = _job_row(settings, job_id)
    if row["status"] not in ("completed", "failed", "cancelled"):
        raise ApiError(409, "JOB_NOT_CANCELLABLE", "任务不在本进程内运行，无法取消。")
    return job_view(row)


@jobs_router.post(
    "/{job_id}/candidates/{rank}/adopt",
    status_code=201,
    # 阶段 7A-2b：采纳候选落盘属工作区写入口（按 job 行解析 caseId 加锁）
    dependencies=[Depends(adopt_workspace_write_lock)],
)
def adopt_candidate(
    job_id: str,
    rank: int,
    body: AdoptRequest,
    settings: Settings = Depends(get_settings),
    store: LayoutStore = Depends(get_store),
) -> dict[str, Any]:
    """把候选排布落盘为新的工作区草稿情景（强制未批准标记，绝不覆写基准与既有情景）。"""
    row = _job_row(settings, job_id)
    if row["status"] != "completed":
        raise ApiError(409, "JOB_NOT_COMPLETED", f"任务未完成，无法采纳候选：{row['status']}")

    result_payload = row.get("resultPayload") or {}
    candidate = next(
        (item for item in result_payload.get("candidates", []) if int(item.get("rank", 0)) == rank),
        None,
    )
    if candidate is None:
        raise ApiError(404, "CANDIDATE_NOT_FOUND", f"任务 {job_id} 中不存在第 {rank} 名候选。")

    new_id = validate_identifier(body.newScenarioId, "newScenarioId")
    locator = resolve_case(settings, row["caseId"])
    ref = resolve_scenario(locator, row["scenarioId"])
    layout = candidate["layout"]

    issues = validate_view(layout, "layout_2d", ref.package.anchors, root_path="views/layout_2d.json")
    if issues:
        raise_contract_violation(issues, "候选布局未通过契约校验，未写入磁盘。")

    workspace_case_dir = settings.workspaces_dir / row["caseId"]
    target_dir = workspace_case_dir / "scenarios" / new_id
    if target_dir.exists() or new_id in ref.package.scenarios:
        raise ApiError(409, "SCENARIO_ALREADY_EXISTS", f"工作区或案例已存在情景：{new_id}")

    if not is_case_dir(workspace_case_dir):
        workspace_case_dir.mkdir(parents=True, exist_ok=True)
        for name in ("case.yaml", "anchors.json", "assumptions.json"):
            source_file = ref.package.case_dir / name
            if source_file.exists():
                shutil.copyfile(source_file, workspace_case_dir / name)

    views_dir = target_dir / "views"
    views_dir.mkdir(parents=True, exist_ok=True)
    for view_path in sorted((ref.scenario.scenario_dir / "views").glob("*.json")):
        if view_path.stem == "layout_2d":
            continue
        shutil.copyfile(view_path, views_dir / view_path.name)
    write_json_atomic(views_dir / "layout_2d.json", layout)

    # 阶段 7A-1 第三次复审规格 5 / 第五次复审规格 4：采纳候选同样**保留导入值的来源**并连同
    # **阻断状态**一起继承（侧车 + pending 锁）；新布局 / 新口径下核验不通过即阻断，不得退回
    # 「无记录」旧行为把过期校准值重新当作有效输入。复制口径统一走
    # ``copy_scenario_calibration_artifacts``（与克隆路由共用，第六次复审维护建议 5）。
    copy_scenario_calibration_artifacts(ref.scenario.scenario_dir, target_dir)

    opened_corridors = list(candidate.get("openedCorridors") or [])
    description = body.description
    if not description:
        if opened_corridors:
            role_names = {
                str(role["id"]): str(role.get("displayName") or role["id"])
                for role in ref.package.anchors.get("manufacturingRoles", [])
            }
            moved = [
                role_names.get(str(item.get("roleId")), str(item.get("roleId")))
                for item in candidate.get("assignment", [])
                if item.get("isRelocated")
            ]
            corridor_names = [str(item.get("label") or item.get("corridorId")) for item in opened_corridors]
            moved_text = "、".join(moved) if moved else "无"
            corridor_text = "、".join(corridor_names) if corridor_names else "无"
            description = (
                f"由寻优任务 {job_id} 的第 {rank} 名候选采纳生成的未批准候选草稿："
                f"移动工位 {moved_text}；开启备选走廊 {corridor_text}。"
            )
        else:
            description = f"由寻优任务 {job_id} 的第 {rank} 名候选采纳生成的未批准候选草稿。"

    meta = {
        "scenarioId": new_id,
        "scenarioName": body.scenarioName,
        "scenarioType": "candidate",
        "authorityStatus": _DRAFT_AUTHORITY,
        "temporalGroup": _DRAFT_TEMPORAL,
        "dataOrigin": _DRAFT_DATA_ORIGIN,
        "parentScenarioId": row["scenarioId"],
        "jobId": job_id,
        "description": description,
    }
    (target_dir / "scenario.yaml").write_text(
        yaml.safe_dump(meta, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )

    reloaded = load_package(workspace_case_dir)
    result = evaluate_scenario(reloaded, reloaded.scenario(new_id))
    store.save_receipt(result.receipt)
    return {
        "caseId": row["caseId"],
        "scenarioId": new_id,
        "scenarioName": body.scenarioName,
        "scenarioType": meta["scenarioType"],
        "authorityStatus": meta["authorityStatus"],
        "temporalGroup": meta["temporalGroup"],
        "dataOrigin": meta["dataOrigin"],
        "parentScenarioId": meta["parentScenarioId"],
        "jobId": job_id,
        "rank": rank,
        "isReadOnly": False,
        "source": SOURCE_WORKSPACE,
        "workspacePath": str(target_dir),
        "openedCorridors": opened_corridors,
        "inputHashes": result.input_hashes,
        "evaluation": evaluation_payload(result),
    }


@router.post("/{case_id}/scenarios/{scenario_id}/sensitivity")
def run_scenario_sensitivity(
    case_id: str,
    scenario_id: str,
    body: SensitivityRequest,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """无副作用敏感性压测（纯内存推演：不写磁盘、不写 SQLite）。"""
    locator = resolve_case(settings, case_id)
    ref = resolve_scenario(locator, scenario_id)
    mode = subjective_mode_or_400(body.subjectiveMode)

    try:
        return run_sensitivity(
            ref.package,
            ref.scenario,
            mode=body.mode,
            multipliers=body.multipliers,
            material_ids=body.materialIds,
            closed_edge_ids=body.closedEdgeIds,
            fleet_delta=[item.model_dump() for item in body.fleetDelta] if body.fleetDelta else None,
            subjective_mode=mode,
            computed_at=now_iso(),
            flow_scope=body.flowScope,
        )
    except ValueError as exc:
        raise ApiError(400, "INVALID_PARAMETER", str(exc)) from exc


@router.post("/{case_id}/scenarios/{scenario_id}/congestion")
def run_scenario_congestion(
    case_id: str,
    scenario_id: str,
    body: CongestionRequest,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """无副作用高峰拥堵推演（缺 ``des_sim.json`` 时回退未批准假设并显式标注）。

    阶段 5A–6A 审计 P1-02：顶层附带 ``simioStale`` 与 ``simioCalibrationStatus``
    （``calibrated`` / ``stale`` / ``none``），与对比页 ``#10 simioByScenario.isStale`` 完全同源
    （``simio_runs`` 绑定指纹 vs 当前情景实时指纹），跨页面过期状态统一。数据库不存在时保持零副作用。
    """
    locator = resolve_case(settings, case_id)
    ref = resolve_scenario(locator, scenario_id)
    mode = subjective_mode_or_400(body.subjectiveMode)

    simio_row: dict[str, Any] | None = None
    if settings.db_path.exists():
        store = LayoutStore(settings.db_path)
        try:
            simio_row = store.latest_simio_run(case_id, scenario_id)
        finally:
            store.close()

    # 阶段 7A-1 第二次复审：**计算前**以来源实际声明的依赖核验当前校准记录；
    # 缺项 / 冲突 / 后续失效的记录，其峰值系数、通道容量与班次日历不得用于本次计算。
    # 阶段 7A-1 第五次复审规格 5 & 6：核验必须按本次**实际生效配置**（含主观模式）判定，
    # 且 pending 锁等阻断来源不得被误报成「未使用仿真校准」的普通草稿。
    sidecar_state = des_sim_calibration_state(
        ref.package,
        ref.scenario,
        flow_scope=body.flowScope,
        subjective_mode=mode,
    )
    has_unverified_config = False
    verification_status = "none"
    verification_reasons: list[str] = []
    state_blocked = False
    if sidecar_state["source"] in ("calibration_sidecar", "pending_lock"):
        state_blocked = bool(sidecar_state["isBlocked"])
        has_unverified_config = bool(sidecar_state["hasUnverifiedConfig"])
        verification_status = str(sidecar_state["verificationStatus"])
        verification_reasons = list(sidecar_state["reasons"])
    elif simio_row is not None:
        try:
            effective = resolve_effective_config(
                ref.package,
                ref.scenario,
                subjective_mode=mode,
                flow_scope=body.flowScope,
            )
            effective_sha = str(effective.get("effectiveConfigSha256") or "")
        except mp.MetricPolicyError:
            effective_sha = ""
        current_hashes = compute_input_hashes(
            ref.package.case_dir,
            ref.scenario.scenario_dir,
            effective_config_sha256=effective_sha,
        )
        # 阶段 7A-1 返修：与导入、对比页共用**唯一**核验实现，不再各自解释参数
        row_state = calibration_state_for_run(simio_row, current_hashes)
        state_blocked = bool(row_state["isBlocked"])
        has_unverified_config = bool(row_state["hasUnverifiedConfig"])
        verification_status = str(row_state["verificationStatus"])
        verification_reasons = list(row_state["reasons"])

    had_des_sim = ref.scenario.views.get("des_sim") is not None
    compute_scenario = ref.scenario
    if state_blocked and had_des_sim:
        # 阻断记录：本次计算回退到案例可证明有效的输入（不使用失效记录的峰值 / 容量 / 日历）
        compute_scenario = replace(
            ref.scenario,
            views={k: v for k, v in ref.scenario.views.items() if k != "des_sim"},
        )

    try:
        report = congestion(
            ref.package,
            compute_scenario,
            peak_factor_override=body.peakFactorOverride,
            subjective_mode=mode,
            computed_at=now_iso(),
            flow_scope=body.flowScope,
        )
    except ValueError as exc:
        raise ApiError(400, "INVALID_PARAMETER", str(exc)) from exc

    if state_blocked and had_des_sim:
        report["hasDesSim"] = True
        report["desSimUsed"] = False
        report["warnings"] = list(report.get("warnings") or []) + [
            "Simio 校准记录未通过核验（"
            + verification_status
            + "）："
            + "；".join(verification_reasons)
            + "。本次计算未采用该记录的峰值系数、通道容量与班次日历，已回退到案例可证明有效的输入。"
        ]

    if verification_status == "none":
        simio_stale = False
        calibration_status = "none"
    else:
        # 阶段 7A-1 第二次复审：未核验与已过期都给保守阻断信号（旧客户端只看 simioStale），
        # 原因区分保留在 simioVerificationStatus / simioCalibrationReasons
        simio_stale = state_blocked or verification_status != "verified"
        calibration_status = {
            "verified": "calibrated",
            "stale": "stale",
            "unverified": "unverified",
        }[verification_status]

    report["simioStale"] = simio_stale
    report["simioCalibrationStatus"] = calibration_status
    report["simioVerificationStatus"] = verification_status
    report["simioHasUnverifiedConfig"] = has_unverified_config
    report["simioCalibrationReasons"] = verification_reasons
    if verification_status not in ("none", "verified"):
        # 未核验 / 过期数据不得作为当前有效校准：旧客户端按 ``!= calibrated`` 阻断
        report["simioIsBlocked"] = True
        report["simioCalibrationNote"] = (
            "历史配置未核验或已过期：Simio 记录缺少 / 冲突于生效配置与需求覆盖指纹，"
            "可查看原结果，但不得作为当前有效签认或已校准依据。"
        )
        assumptions = report.get("assumptions")
        if isinstance(assumptions, dict):
            assumptions["isUnapprovedAssumption"] = True
            assumptions["calibrationVerificationStatus"] = verification_status
    else:
        report["simioIsBlocked"] = False
    return report
