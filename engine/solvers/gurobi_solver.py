"""可选 Python Gurobi 求解后端（阶段 4B-1）。

**零侵入边界**：

- 本模块**不在导入期**引入 ``gurobipy``：:func:`probe_gurobi` 在函数体内动态 ``import``，
  缺包返回 ``GUROBI_NOT_INSTALLED``、授权不可用返回 ``GUROBI_LICENSE_ERROR``，因此未安装
  Gurobi 的电脑仍可全量运行（自动回退 OR-Tools CP-SAT）；
- 建模口径与 :func:`engine.solvers.optimizer._solve_cp_sat` 完全同构（同一批硬约束、同一批
  AND 辅助变量与混行/逆流布尔指示变量、同一整数化目标系数），保证代理分与阶段 1 权威复核分
  逐位一致；每套候选返回前仍由 ``optimize()`` 强制过 ``evaluate_scenario()``。

**双模式建模**（按 ``objectiveWeights.crossings`` 自动选择）：

- ``crossings > 0`` → **线性化 MILP**：与 CP-SAT 同构（``y`` 辅助变量 + 通道边布尔指示变量），
  目标系数沿用 ``OBJECTIVE_SCALE`` 整数化，确保与 CP-SAT 的 Top-N 逐位一致；
- ``crossings == 0`` → **原生二次整数规划（MIQP）**：目标函数直接写 ``x_a * x_b`` 二次项，
  免去展开海量 ``y`` 辅助变量，系数保持浮点原值（与 ``AssignmentModel.proxy_objective`` 逐位同口径）。
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict
from typing import Any

from engine.solvers import metrics as mx
from engine.solvers.optimizer import (
    OBJECTIVE_SCALE,
    AssignmentModel,
    FlowLeg,
    OptionKey,
    PlacementOption,
    _edge_direction,
)

#: Gurobi 状态码 → 可读名称（仅列出求解 MIP/MIQP 时可能出现的状态）
_STATUS_NAMES: dict[int, str] = {
    1: "LOADED",
    2: "OPTIMAL",
    3: "INFEASIBLE",
    4: "INF_OR_UNBD",
    5: "UNBOUNDED",
    6: "CUTOFF",
    7: "ITERATION_LIMIT",
    8: "NODE_LIMIT",
    9: "TIME_LIMIT",
    10: "SOLUTION_LIMIT",
    11: "INTERRUPTED",
    12: "NUMERIC",
    13: "MEM_LIMIT",
    14: "USER_OBJ_LIMIT",
}

#: 探测结果进程内缓存（避免每次寻优重复初始化授权）
_PROBE_CACHE: dict[str, Any] | None = None
_PROBE_LOCK = threading.Lock()


def _import_gurobi() -> Any:
    """动态导入 ``gurobipy``（缺包时抛 ``ImportError``，由调用方决定回退）。"""
    import gurobipy  # noqa: PLC0415 - 必须动态导入，禁止成为强依赖

    return gurobipy


def _probe_once() -> dict[str, Any]:
    try:
        gurobipy = _import_gurobi()
    except Exception:  # noqa: BLE001 - 缺包或导入期异常一律按未安装处理
        return {"available": False, "version": None, "reason": "GUROBI_NOT_INSTALLED"}

    version = ".".join(str(part) for part in gurobipy.gurobi.version())
    model = None
    try:
        model = gurobipy.Model("layout-gurobi-probe")
        model.Params.OutputFlag = 0
        var = model.addVar(vtype=gurobipy.GRB.BINARY, name="probe")
        model.setObjective(var, gurobipy.GRB.MINIMIZE)
        model.optimize()
        available = int(model.Status) == int(gurobipy.GRB.OPTIMAL)
        reason = None if available else "GUROBI_LICENSE_ERROR"
    except Exception:  # noqa: BLE001 - 授权缺失/过期/受限一律按授权错误处理
        available, reason = False, "GUROBI_LICENSE_ERROR"
    finally:
        if model is not None:
            try:
                model.dispose()
            except Exception:  # noqa: BLE001 - 释放失败不影响探测结论
                pass
    return {"available": available, "version": version, "reason": reason}


def probe_gurobi(*, refresh: bool = False) -> dict[str, Any]:
    """探测本机 Gurobi 可用性，返回 ``{available, version, reason}``（进程内缓存）。

    - 缺包：``{"available": False, "version": None, "reason": "GUROBI_NOT_INSTALLED"}``；
    - 授权不可用：``{"available": False, "version": "12.0.0", "reason": "GUROBI_LICENSE_ERROR"}``；
    - 可用：``{"available": True, "version": "12.0.0", "reason": None}``。
    """
    global _PROBE_CACHE
    with _PROBE_LOCK:
        if _PROBE_CACHE is None or refresh:
            _PROBE_CACHE = _probe_once()
        return dict(_PROBE_CACHE)


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def solve_qap_gurobi(
    model: AssignmentModel,
    *,
    top_n: int,
    time_limit_sec: float,
    cancel_event: threading.Event | None = None,
    threads: int = 1,
) -> tuple[list[dict[str, PlacementOption]], dict[str, Any]]:
    """用 Gurobi 求解槽位指派模型，返回 Top-N 互异可行解与逐轮质量诊断。

    参数：

    - ``threads``：``max(0, int(threads))``，默认 ``1`` 保障逐位可复现；传 ``0`` 允许 Gurobi
      自行使用全部核心（多核模式下次优解可能略有差异）；
    - ``cancel_event``：在 callback 中检查并调用 ``terminate()``，轮次之间亦会复查。

    返回 ``(solutions, stats)``，``stats["rounds"]`` 逐轮记录
    ``status / objective / bestBound / mipGap / nodeCount / wallTimeSec``。
    """
    gurobipy = _import_gurobi()
    grb = gurobipy.GRB
    quicksum = gurobipy.quicksum
    crossings_weight = float(model.objective_policy.crossings_weight)
    use_miqp = crossings_weight <= 0.0
    scale = 1.0 if use_miqp else float(OBJECTIVE_SCALE)

    gp = gurobipy.Model("layout-qap")
    try:
        gp.Params.OutputFlag = 0
        gp.Params.Seed = 42
        gp.Params.Threads = max(0, int(threads))
        gp.Params.MIPGap = 0.0

        def _new_var(name: str) -> Any:
            """新增 0-1 变量并立即 ``update()``：变量入模后才有索引，才能作为字典键。"""
            var = gp.addVar(vtype=grb.BINARY, name=name)
            gp.update()
            return var

        x: dict[OptionKey, Any] = {}
        for role_id in model.movable_order:
            for option in model.options[role_id]:
                x[option.key] = _new_var(
                    f"x[{role_id}|{option.slot_id}|{option.rotation_deg:.0f}]"
                )

        # 每可移动工位恰好 1 槽位 1 朝向
        for role_id in model.movable_order:
            gp.addConstr(quicksum(x[option.key] for option in model.options[role_id]) == 1)
        # 每槽位至多 1 工位
        for slot_id in model.slot_order:
            keys = [
                option.key
                for role_id in model.movable_order
                for option in model.options[role_id]
                if option.slot_id == slot_id
            ]
            if len(keys) > 1:
                gp.addConstr(quicksum(x[key] for key in keys) <= 1)
        # 两两几何 / hard_gate 净距冲突
        for pair in sorted(model.conflicts, key=lambda item: sorted(item)):
            key_a, key_b = sorted(pair)
            gp.addConstr(x[key_a] + x[key_b] <= 1)

        # 阶段 5B-1：可选搬迁预算上限与最多搬迁数上限（MILP / MIQP 两分支共用；未传参时整段跳过）
        relocated_options = [
            option
            for role_id in model.movable_order
            for option in model.options[role_id]
            if option.is_relocated
        ]
        if getattr(model, "max_relocation_budget", None) is not None and relocated_options:
            gp.addConstr(
                quicksum(
                    float(model.relocation_costs[option.role_id]) * x[option.key]
                    for option in relocated_options
                )
                <= float(model.max_relocation_budget) + 1e-6
            )
        if getattr(model, "max_relocated_count", None) is not None and relocated_options:
            gp.addConstr(
                quicksum(x[option.key] for option in relocated_options)
                <= int(model.max_relocated_count)
            )

        # 线性化 MILP 分支的 AND 辅助变量（MIQP 分支不展开，直接写二次项）
        y: dict[tuple[OptionKey, OptionKey], Any] = {}

        def y_var(key_a: OptionKey, key_b: OptionKey) -> Any:
            canonical = (key_a, key_b) if key_a[0] <= key_b[0] else (key_b, key_a)
            var = y.get(canonical)
            if var is None:
                var = _new_var(
                    f"y[{canonical[0][0]}|{canonical[0][1]}|{canonical[0][2]:.0f}"
                    f"→{canonical[1][0]}|{canonical[1][1]}|{canonical[1][2]:.0f}]"
                )
                y[canonical] = var
                gp.addConstr(var <= x[canonical[0]])
                gp.addConstr(var <= x[canonical[1]])
                gp.addConstr(var >= x[canonical[0]] + x[canonical[1]] - 1)
            return var

        linear: dict[Any, float] = defaultdict(float)
        quadratic: dict[tuple[OptionKey, OptionKey], float] = defaultdict(float)
        constant = 0.0

        # 每条流线、每条边的「使用性」线性表达式：(常数项, {变量: 系数})
        presence: dict[tuple[int, str], tuple[float, dict[Any, float]]] = {}
        forward: dict[tuple[int, str], tuple[float, dict[Any, float]]] = {}
        reverse: dict[tuple[int, str], tuple[float, dict[Any, float]]] = {}

        def _add(
            bucket: dict[tuple[int, str], tuple[float, dict[Any, float]]],
            key: tuple[int, str],
            var: Any | None,
        ) -> None:
            const, coefs = bucket.get(key, (0.0, {}))
            if var is None:
                const = 1.0
            elif var not in coefs:
                # 同一流线重复经过同一条边时只计一次「使用性」，保证表达式取值落在 {0,1}
                coefs[var] = 1.0
            bucket[key] = (const, coefs)

        edge_endpoints = {e.edge_id: (e.from_node, e.to_node) for e in model.graph.edges}
        edge_order = [e.edge_id for e in model.graph.edges]

        def _register_leg(index: int, leg: FlowLeg, var: Any | None) -> None:
            for position, edge_id in enumerate(leg.edge_path):
                _add(presence, (index, edge_id), var)
                is_forward = _edge_direction(edge_endpoints, edge_id, leg.node_path, position)
                _add(forward if is_forward else reverse, (index, edge_id), var)

        def _leg_cost(routing: Any, leg: FlowLeg) -> float:
            # 阶段 7A-1：与 CP-SAT / 代理目标 / 权威复核同一权重分解
            cost = model.tvd_weight_for(routing) * routing.intensity * leg.distance_m
            hours_weight = model.hours_weight_for(routing)
            if hours_weight > 0 and routing.equipment is not None:
                cost += (
                    hours_weight
                    * routing.intensity
                    * mx.trip_time_seconds(leg.distance_m, routing.equipment)
                    / 3600.0
                )
            return cost

        for routing in model.routings:
            if routing.flow.flow_type not in model.objective_dependent_flow_types:
                # 阶段 7A-1 第四次复审规格 10：非目标依赖流线不得施加可达性硬禁止约束
                continue
            if routing.always_unreachable:
                # 任何指派下都不可达（端点未放置或通道图不连通）：既不计入目标，也不产生禁止约束
                continue
            index = routing.index
            if routing.constant is not None:
                leg = routing.constant
                if leg.reachable:
                    constant += _leg_cost(routing, leg)
                    _register_leg(index, leg, None)
            elif routing.by_pair is not None:
                for (key_from, key_to), leg in routing.by_pair.items():
                    if not leg.reachable:
                        gp.addConstr(x[key_from] + x[key_to] <= 1)
                        continue
                    cost = _leg_cost(routing, leg)
                    if use_miqp:
                        canonical = (key_from, key_to) if key_from[0] <= key_to[0] else (key_to, key_from)
                        quadratic[canonical] += cost
                    else:
                        var = y_var(key_from, key_to)
                        linear[var] += cost
                        _register_leg(index, leg, var)
            else:
                legs = routing.by_from if routing.by_from is not None else routing.by_to
                assert legs is not None
                for key, leg in legs.items():
                    if not leg.reachable:
                        gp.addConstr(x[key] == 0)
                        continue
                    linear[x[key]] += _leg_cost(routing, leg)
                    _register_leg(index, leg, x[key])

        # 搬迁惩罚：离开原位（位置或朝向变化）才计费
        for role_id in model.movable_order:
            penalty = model.movable_penalties[role_id]
            if penalty <= 0:
                continue
            for option in model.options[role_id]:
                if option.is_relocated:
                    linear[x[option.key]] += model.objective_policy.relocation_penalty_weight * penalty

        # 混行与逆流交叉冲突：按边存在性线性化（仅 MILP 分支；MIQP 分支权重为 0 不展开）
        if not use_miqp:

            def _expr(const: float, coefs: dict[Any, float]) -> Any:
                expr = quicksum(coef * var for var, coef in coefs.items())
                return expr + const if const else expr

            def _non_empty(const: float, coefs: dict[Any, float]) -> bool:
                return bool(coefs) or const > 0

            for edge_id in edge_order:
                for conflict_kind in ("mixed", "counter"):
                    if conflict_kind == "mixed":
                        class_buckets = (
                            [
                                routing.index
                                for routing in model.crossing_routings
                                if routing.spec.transport_mode in mx.HEAVY_TRANSPORT_MODES
                            ],
                            [
                                routing.index
                                for routing in model.crossing_routings
                                if routing.spec.transport_mode in mx.LIGHT_TRANSPORT_MODES
                            ],
                        )
                        buckets = (presence, presence)
                    else:
                        class_buckets = (
                            [routing.index for routing in model.crossing_routings],
                            [routing.index for routing in model.crossing_routings],
                        )
                        buckets = (forward, reverse)
                    flags: list[Any] = []
                    usable = True
                    for flow_indices, bucket in zip(class_buckets, buckets):
                        exprs = [bucket.get((i, edge_id), (0.0, {})) for i in flow_indices]
                        if not any(_non_empty(const, coefs) for const, coefs in exprs):
                            usable = False
                            break
                        flag = _new_var(f"{conflict_kind}[{edge_id}|{len(flags)}]")
                        for const, coefs in exprs:
                            if _non_empty(const, coefs):
                                gp.addConstr(flag >= _expr(const, coefs))
                        gp.addConstr(flag <= quicksum(_expr(const, coefs) for const, coefs in exprs))
                        flags.append(flag)
                    if not usable or len(flags) != 2:
                        continue
                    conflict = _new_var(f"{conflict_kind}-conflict[{edge_id}]")
                    gp.addConstr(conflict <= flags[0])
                    gp.addConstr(conflict <= flags[1])
                    gp.addConstr(conflict >= flags[0] + flags[1] - 1)
                    linear[conflict] += crossings_weight

        if use_miqp:
            objective = quicksum(coef * var for var, coef in linear.items())
            objective += quicksum(coef * x[key_a] * x[key_b] for (key_a, key_b), coef in quadratic.items())
            objective += constant
        else:
            objective = quicksum(int(round(coef * OBJECTIVE_SCALE)) * var for var, coef in linear.items())
            objective += int(round(constant * OBJECTIVE_SCALE))
        gp.setObjective(objective, grb.MINIMIZE)

        def _callback(gp_model: Any, _where: int) -> None:
            if cancel_event is not None and cancel_event.is_set():
                gp_model.terminate()

        solutions: list[dict[str, PlacementOption]] = []
        stats: list[dict[str, Any]] = []
        deadline = time.perf_counter() + max(1.0, float(time_limit_sec))
        option_by_key = {
            option.key: option for role_id in model.movable_order for option in model.options[role_id]
        }

        for round_index in range(max(1, top_n)):
            if cancel_event is not None and cancel_event.is_set():
                break
            remaining = deadline - time.perf_counter()
            if remaining <= 0.05:
                break
            gp.Params.TimeLimit = float(remaining)
            try:
                gp.optimize(_callback)
            except gurobipy.GurobiError as exc:  # pragma: no cover - 数值异常兜底
                stats.append({"round": round_index + 1, "status": f"ERROR:{exc}"})
                break

            status = int(gp.Status)
            status_name = _STATUS_NAMES.get(status, str(status))
            if int(gp.SolCount) <= 0:
                stats.append({"round": round_index + 1, "status": status_name})
                break

            assignment: dict[str, PlacementOption] = {}
            for role_id in model.movable_order:
                for option in model.options[role_id]:
                    if round(float(x[option.key].X)) == 1:
                        assignment[role_id] = option_by_key[option.key]
                        break
            if len(assignment) != len(model.movable_order):  # pragma: no cover - 防御性
                stats.append({"round": round_index + 1, "status": "INCONSISTENT"})
                break

            solutions.append(assignment)
            try:
                mip_gap = _finite(gp.MIPGap)
            except Exception:  # noqa: BLE001 - 非 MIP 模型不暴露 MIPGap
                mip_gap = None
            raw_objective = _finite(gp.ObjVal) or 0.0
            raw_bound = _finite(gp.ObjBound)
            stats.append(
                {
                    "round": round_index + 1,
                    "status": status_name,
                    "objective": round(raw_objective / scale, 6),
                    "bestBound": None if raw_bound is None else round(raw_bound / scale, 6),
                    "mipGap": mip_gap,
                    "nodeCount": int(_finite(gp.NodeCount) or 0),
                    "wallTimeSec": round(_finite(gp.Runtime) or 0.0, 6),
                }
            )
            # no-good 排除割：禁止再次选出同一套指派
            gp.addConstr(
                quicksum(x[option.key] for option in assignment.values()) <= len(assignment) - 1
            )

        return solutions, {
            "backend": "gurobi",
            "branch": "native_miqp" if use_miqp else "linearized_milp",
            "version": ".".join(str(part) for part in gurobipy.gurobi.version()),
            "threads": max(0, int(threads)),
            "seed": 42,
            "rounds": stats,
        }
    finally:
        gp.dispose()


__all__ = ["probe_gurobi", "solve_qap_gurobi"]
