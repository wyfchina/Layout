"""异步寻优任务管理器（阶段 3A）。

基于有界 ``ThreadPoolExecutor`` 管理求解任务生命周期（``queued → running →
completed | failed | cancelled``），维护 ``job_id -> cancel_event`` 映射，并把任务与
候选结果持久化到 ``solver_jobs``。

并发约定（设计 §5）：后台线程**不跨线程复用** FastAPI 请求线程的 ``sqlite3.Connection``，
每个任务自行打开短生命周期 :class:`~engine.storage.sqlite_store.LayoutStore`。
"""

from __future__ import annotations

import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.parsers.case_loader import load_case
from engine.solvers.optimizer import optimize
from engine.solvers.pareto import optimize_pareto
from engine.storage.sqlite_store import LayoutStore

#: 有界线程池规模（求解为 CPU 密集型，避免挤占 Web 请求线程）
MAX_WORKERS = 2
#: 任务终态
TERMINAL_STATUSES: tuple[str, ...] = ("completed", "failed", "cancelled")
#: 粗粒度进度（求解器内部不暴露细粒度进度）
PROGRESS_BY_STATUS: dict[str, float] = {
    "queued": 0.0,
    "running": 0.5,
    "completed": 1.0,
    "failed": 1.0,
    "cancelled": 1.0,
}


def _now_iso() -> str:
    from datetime import datetime

    return datetime.now().astimezone().isoformat(timespec="seconds")


@dataclass
class JobState:
    """单个寻优任务的内存态（同时用于持久化）。"""

    job_id: str
    case_id: str
    scenario_id: str
    solver_method: str
    status: str
    request_payload: dict[str, Any]
    created_at: str
    updated_at: str
    case_dir: Path | None = None
    cancel_event: threading.Event = field(default_factory=threading.Event)
    elapsed_sec: float = 0.0
    error_message: str | None = None
    result_payload: dict[str, Any] | None = None

    def to_row(self) -> dict[str, Any]:
        return {
            "jobId": self.job_id,
            "caseId": self.case_id,
            "scenarioId": self.scenario_id,
            "solverMethod": self.solver_method,
            "status": self.status,
            "requestPayload": self.request_payload,
            "resultPayload": self.result_payload,
            "errorMessage": self.error_message,
            "createdAt": self.created_at,
            "updatedAt": self.updated_at,
        }


def job_view(job: dict[str, Any]) -> dict[str, Any]:
    """把持久化行转成 ``GET /api/jobs/{job_id}`` 的响应结构。"""
    result = job.get("resultPayload") or {}
    request = job.get("requestPayload") or {}
    status = str(job["status"])

    def _pick(key: str) -> Any:
        """Pareto 摘要字段：result 优先，缺省回退 request（历史任务行兼容）。"""
        value = result.get(key)
        return value if value is not None else request.get(key)

    return {
        "jobId": job["jobId"],
        "caseId": job["caseId"],
        "scenarioId": job["scenarioId"],
        "solverMethod": job["solverMethod"],
        "status": status,
        "progress": PROGRESS_BY_STATUS.get(status, 0.0),
        "elapsedSec": round(float(result.get("elapsedSec", 0.0) or 0.0), 6),
        "candidates": result.get("candidates", []),
        "baseline": result.get("baseline"),
        "warnings": result.get("warnings", []),
        "solverStats": result.get("solverStats", {}),
        "error": job.get("errorMessage"),
        "createdAt": job["createdAt"],
        "updatedAt": job["updatedAt"],
        # 阶段 5B-1：Pareto / 备选走廊任务的可选透出字段（历史任务行缺省为 single）
        "jobKind": str(request.get("jobKind") or result.get("jobKind") or "single"),
        "paretoFrontier": result.get("paretoFrontier"),
        "allBudgetPoints": result.get("allBudgetPoints"),
        "corridorSummaries": result.get("corridorSummaries"),
        "investmentIsUnapproved": result.get("investmentIsUnapproved"),
        # 阶段 5A–6A 审计 P2-03：Pareto 扫描摘要字段补全（result 优先，request 回退）
        "budgetLevels": _pick("budgetLevels"),
        "maxOpenCorridors": _pick("maxOpenCorridors"),
        "maxInvestment": _pick("maxInvestment"),
        "paretoMetric": _pick("paretoMetric"),
        # 阶段 7A-1：口径策略版本、生效来源与目标分解（历史任务行为 None）
        "policyVersion": result.get("policyVersion"),
        "logisticsScope": result.get("logisticsScope"),
        "objectivePolicy": result.get("objectivePolicy"),
    }


class JobManager:
    """有界线程池 + 内存任务表 + SQLite 持久化。"""

    def __init__(self, db_path: str | Path, *, max_workers: int = MAX_WORKERS):
        self.db_path = Path(db_path)
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="layout-opt")
        self._lock = threading.Lock()
        self._jobs: dict[str, JobState] = {}

    # -- 提交与查询 -------------------------------------------------------

    def submit(
        self,
        *,
        case_id: str,
        scenario_id: str,
        case_dir: Path,
        solver_opt: dict[str, Any],
        subjective_mode: str | None = None,
        mip_backend: str = "auto",
        gurobi_threads: int = 1,
        max_relocation_budget: float | None = None,
        max_relocated_count: int | None = None,
        relocation_cost_by_role: dict[str, float] | None = None,
        flow_scope: str | None = None,
    ) -> JobState:
        """登记任务并立即返回（``queued``）；实际求解在后台线程执行。"""
        created = _now_iso()
        state = JobState(
            job_id=f"job-{uuid.uuid4().hex[:12]}",
            case_id=case_id,
            scenario_id=scenario_id,
            solver_method=str(solver_opt["solverMethod"]),
            status="queued",
            request_payload={
                "jobKind": "single",
                "solverOpt": solver_opt,
                "subjectiveMode": subjective_mode,
                "mipBackend": mip_backend,
                "gurobiThreads": gurobi_threads,
                "maxRelocationBudget": max_relocation_budget,
                "maxRelocatedCount": max_relocated_count,
                "relocationCostByRole": relocation_cost_by_role,
                "flowScope": flow_scope,
            },
            created_at=created,
            updated_at=created,
            case_dir=Path(case_dir),
        )
        with self._lock:
            self._jobs[state.job_id] = state
        self._persist(state)
        self._executor.submit(self._run, state, subjective_mode)
        return state

    def submit_pareto(
        self,
        *,
        case_id: str,
        scenario_id: str,
        case_dir: Path,
        solver_opt: dict[str, Any],
        subjective_mode: str | None = None,
        mip_backend: str = "auto",
        gurobi_threads: int = 1,
        budget_levels: list[float] | None = None,
        max_open_corridors: int = 1,
        candidate_corridors: list[dict[str, Any]] | None = None,
        relocation_cost_by_role: dict[str, float] | None = None,
        max_relocated_count: int | None = None,
        pareto_metric: str = "auto",
        flow_scope: str | None = None,
    ) -> JobState:
        """登记 Pareto / 备选走廊联合寻优任务（``jobKind = "pareto"``）。"""
        created = _now_iso()
        state = JobState(
            job_id=f"job-{uuid.uuid4().hex[:12]}",
            case_id=case_id,
            scenario_id=scenario_id,
            solver_method=str(solver_opt["solverMethod"]),
            status="queued",
            request_payload={
                "jobKind": "pareto",
                "solverOpt": solver_opt,
                "subjectiveMode": subjective_mode,
                "mipBackend": mip_backend,
                "gurobiThreads": gurobi_threads,
                "budgetLevels": budget_levels,
                "maxOpenCorridors": max_open_corridors,
                "candidateCorridors": candidate_corridors or [],
                "relocationCostByRole": relocation_cost_by_role,
                "maxRelocatedCount": max_relocated_count,
                "paretoMetric": pareto_metric,
                "flowScope": flow_scope,
            },
            created_at=created,
            updated_at=created,
            case_dir=Path(case_dir),
        )
        with self._lock:
            self._jobs[state.job_id] = state
        self._persist(state)
        self._executor.submit(self._run, state, subjective_mode)
        return state

    def get(self, job_id: str) -> JobState | None:
        with self._lock:
            return self._jobs.get(job_id)

    def snapshot(self, job_id: str) -> dict[str, Any] | None:
        """在锁内读取任务持久化行（任务不在本进程内存表时返回 ``None``）。"""
        with self._lock:
            state = self._jobs.get(job_id)
            return state.to_row() if state is not None else None

    def cancel(self, job_id: str) -> JobState | None:
        """置取消标志；求解器在轮次 / 迭代步之间响应取消。"""
        state = self.get(job_id)
        if state is None:
            return None
        with self._lock:
            if state.status not in TERMINAL_STATUSES:
                state.cancel_event.set()
        return state

    def shutdown(self, wait: bool = False) -> None:
        self._executor.shutdown(wait=wait, cancel_futures=True)

    # -- 后台执行 ---------------------------------------------------------

    def _persist(self, state: JobState) -> None:
        with self._lock:
            row = state.to_row()
        store = LayoutStore(self.db_path)
        try:
            store.save_job(row)
        finally:
            store.close()

    def _run(self, state: JobState, subjective_mode: str | None) -> None:
        started = time.perf_counter()
        with self._lock:
            state.status = "running"
            state.updated_at = _now_iso()
        self._persist(state)
        try:
            if state.cancel_event.is_set():
                with self._lock:
                    state.status = "cancelled"
                    state.error_message = "任务在排队阶段被取消。"
                return
            case = load_case(state.case_dir)
            scenario = case.scenario(state.scenario_id)
            payload = state.request_payload
            if str(payload.get("jobKind") or "single") == "pareto":
                result = optimize_pareto(
                    case,
                    scenario,
                    payload["solverOpt"],
                    budget_levels=payload.get("budgetLevels"),
                    max_open_corridors=int(payload.get("maxOpenCorridors", 1) or 0),
                    candidate_corridors=payload.get("candidateCorridors") or [],
                    relocation_cost_by_role=payload.get("relocationCostByRole"),
                    max_relocated_count=payload.get("maxRelocatedCount"),
                    pareto_metric=str(payload.get("paretoMetric") or "auto"),
                    flow_scope=payload.get("flowScope"),
                    cancel_event=state.cancel_event,
                    subjective_mode=subjective_mode,
                    mip_backend=str(payload.get("mipBackend", "auto")),
                    gurobi_threads=int(payload.get("gurobiThreads", 1) or 0),
                )
                with self._lock:
                    state.result_payload = result.to_dict()
                    if result.status == "cancelled":
                        state.status = "cancelled"
                        state.error_message = "任务已取消。"
                    elif result.status == "completed":
                        # 阶段 7A-1 第四次复审规格 12：扫描完成但无合格点（前沿为空、诊断保留在
                        # allBudgetPoints）仍属 completed，不得误标为 failed / infeasible。
                        state.status = "completed"
                    else:
                        state.status = "failed"
                        state.error_message = "未找到任何可行候选（infeasible）。"
            else:
                result = optimize(
                    case,
                    scenario,
                    payload["solverOpt"],
                    cancel_event=state.cancel_event,
                    subjective_mode=subjective_mode,
                    mip_backend=str(payload.get("mipBackend", "auto")),
                    gurobi_threads=int(payload.get("gurobiThreads", 1) or 0),
                    max_relocation_budget=payload.get("maxRelocationBudget"),
                    max_relocated_count=payload.get("maxRelocatedCount"),
                    relocation_cost_by_role=payload.get("relocationCostByRole"),
                    flow_scope=payload.get("flowScope"),
                )
                with self._lock:
                    state.result_payload = result.to_dict()
                    if result.status == "cancelled":
                        state.status = "cancelled"
                        state.error_message = "任务已取消。"
                    elif result.status == "completed":
                        state.status = "completed"
                    else:
                        state.status = "failed"
                        state.error_message = "未找到任何可行候选（infeasible）。"
        except Exception as exc:  # noqa: BLE001 - 后台线程必须兜底并落库
            with self._lock:
                state.status = "failed"
                state.error_message = f"{type(exc).__name__}: {exc}"
        finally:
            elapsed = time.perf_counter() - started
            with self._lock:
                state.elapsed_sec = elapsed
                state.updated_at = _now_iso()
                if state.result_payload is not None:
                    state.result_payload["elapsedSec"] = round(elapsed, 6)
            self._persist(state)


# ---------------------------------------------------------------------------
# 进程级管理器（按 DB 路径复用，测试可用 reset 清理）
# ---------------------------------------------------------------------------

_MANAGERS: dict[Path, JobManager] = {}
_MANAGERS_LOCK = threading.Lock()


def get_job_manager(db_path: str | Path) -> JobManager:
    key = Path(db_path).resolve()
    with _MANAGERS_LOCK:
        manager = _MANAGERS.get(key)
        if manager is None:
            manager = JobManager(key)
            _MANAGERS[key] = manager
        return manager


def shutdown_job_managers(wait: bool = False) -> None:
    """关闭并清空全部管理器（测试收尾与进程退出前调用）。"""
    with _MANAGERS_LOCK:
        managers = list(_MANAGERS.values())
        _MANAGERS.clear()
    for manager in managers:
        manager.shutdown(wait=wait)


def load_job_row(db_path: str | Path, job_id: str) -> dict[str, Any] | None:
    """从 SQLite 读取任务行（支持进程重启后查询与采纳）。"""
    store = LayoutStore(db_path)
    try:
        return store.get_job(job_id)
    finally:
        store.close()
