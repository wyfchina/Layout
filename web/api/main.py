"""FastAPI 应用装配：CORS、统一错误信封、异常处理器与健康检查。

启动方式（在项目根目录）::

    python -m uvicorn web.api.main:app --host 127.0.0.1 --port 8000
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from engine.contracts import ContractViolationError
from engine.solvers.evaluator import ENGINE_VERSION
from engine.solvers.metric_policy import MetricPolicyError
from web.api.deps import ApiError, Settings, get_settings, list_case_summaries
from web.api.routers import (
    advanced_solvers,
    cases,
    compare,
    dxf_export,
    dxf_import,
    governance,
    import_cases,
    logistics_simio,
    optimize,
    scenarios,
)
from web.api.schemas import HealthResponse

DEFAULT_CORS_ORIGINS: tuple[str, ...] = ("http://localhost:5173", "http://127.0.0.1:5173")

#: 阶段 7A-2b：单 worker 部署门禁读取的环境变量（任一 > 1 即拒绝启动）
WORKER_ENV_KEYS: tuple[str, ...] = ("WEB_CONCURRENCY", "UVICORN_WORKERS")

#: 同 workspaces_dir 的进程内锁引用计数：key = 规范绝对路径，value = (文件句柄, 引用计数)
_PROCESS_LOCKS: dict[str, tuple[Any, int]] = {}


def assert_single_worker_config() -> None:
    """配置门禁：任一 worker 数环境变量 > 1 → 抛中文 ``RuntimeError`` 拒绝启动。"""
    for key in WORKER_ENV_KEYS:
        raw = str(os.environ.get(key) or "").strip()
        if not raw:
            continue
        try:
            value = int(raw)
        except ValueError as exc:
            raise RuntimeError(
                f"单 worker 部署门禁：环境变量 {key} 必须为整数，收到：{raw!r}。"
                "本服务禁止多进程部署，请改为单进程启动（uvicorn --workers 1）。"
            ) from exc
        if value > 1:
            raise RuntimeError(
                f"单 worker 部署门禁：检测到 {key}={value}（> 1），拒绝启动。"
                "同一 workspaces_dir 的多进程写入会互相覆盖并产生脏写；"
                "请改为单进程启动（uvicorn --workers 1），跨进程互斥由启动期排他锁强制保证。"
            )


def workspaces_lock_path(workspaces_dir: Path) -> Path:
    """锁文件放系统临时目录（按 workspaces_dir 绝对路径摘要命名），不污染 ``output/``。"""
    digest = hashlib.sha256(str(Path(workspaces_dir).resolve()).encode("utf-8")).hexdigest()[:16]
    return Path(tempfile.gettempdir()) / f"layout-workspaces-{digest}.lock"


def _acquire_os_lock(path: Path) -> Any | None:
    """非阻塞获取 OS 级排他锁；已被其他进程持有时返回 ``None``。"""
    handle = path.open("a+b")
    try:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def _release_os_lock(handle: Any) -> None:
    try:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        handle.close()


def acquire_workspaces_process_lock(workspaces_dir: Path) -> str:
    """跨进程排他锁：同一 ``workspaces_dir`` 的第二个工作进程立即失败（进程内引用计数）。"""
    key = os.path.normcase(str(Path(workspaces_dir).resolve()))
    state = _PROCESS_LOCKS.get(key)
    if state is not None:
        handle, count = state
        _PROCESS_LOCKS[key] = (handle, count + 1)
        return key
    path = workspaces_lock_path(workspaces_dir)
    handle = _acquire_os_lock(path)
    if handle is None:
        raise RuntimeError(
            "单 worker 部署门禁：同一 workspaces_dir "
            f"（{Path(workspaces_dir).resolve()}）已被另一个工作进程持有排他锁"
            f"（锁文件：{path}）。本服务禁止多进程部署，请先停止另一进程后重试。"
        )
    _PROCESS_LOCKS[key] = (handle, 1)
    return key


def release_workspaces_process_lock(key: str) -> None:
    state = _PROCESS_LOCKS.get(key)
    if state is None:
        return
    handle, count = state
    if count > 1:
        _PROCESS_LOCKS[key] = (handle, count - 1)
        return
    _PROCESS_LOCKS.pop(key, None)
    _release_os_lock(handle)


@asynccontextmanager
async def lifespan(app_instance: FastAPI) -> AsyncIterator[None]:
    """阶段 7A-2b：启动期双重门禁（配置门禁 + 同 workspaces_dir 跨进程排他锁）。

    设置来源与请求期保持一致：优先取 ``app.dependency_overrides[get_settings]``（测试隔离工作区），
    否则取 ``get_settings()``（部署环境的 ``LAYOUT_*`` 环境变量）。
    """
    assert_single_worker_config()
    override = getattr(app_instance, "dependency_overrides", {}).get(get_settings)
    settings = override() if override is not None else get_settings()
    key = acquire_workspaces_process_lock(settings.workspaces_dir)
    try:
        yield
    finally:
        release_workspaces_process_lock(key)


def cors_origins() -> list[str]:
    """本地开发放行 Vite 源；可用 ``LAYOUT_CORS_ORIGINS`` 覆写（逗号分隔）。"""
    raw = os.environ.get("LAYOUT_CORS_ORIGINS", "")
    origins = [item.strip() for item in raw.split(",") if item.strip()]
    return origins or list(DEFAULT_CORS_ORIGINS)


app = FastAPI(
    title="Layout 布局规划工作台后端",
    version=ENGINE_VERSION,
    description="阶段 6A-1：51 个 REST 接口，全部计算复用阶段 1 确定性引擎。",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition"],
)


@app.exception_handler(ApiError)
async def handle_api_error(_request: Request, exc: ApiError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content=exc.to_payload())


@app.exception_handler(ContractViolationError)
async def handle_contract_violation(_request: Request, exc: ContractViolationError) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content={
            "errorCode": "CONTRACT_VIOLATION",
            "message": "契约校验未通过，未执行任何写入。",
            "issues": exc.to_dicts(),
        },
    )


@app.exception_handler(MetricPolicyError)
async def handle_metric_policy_error(_request: Request, exc: MetricPolicyError) -> JSONResponse:
    """口径裁决阻断（阶段 7A-1）：统一 422 + 标准信封，附结构化明细。

    覆盖 ``AMBIGUOUS_PR_FT_OVERLAP`` / ``SCOPE_CONFLICT_PR_FT_OVERLAP`` /
    ``PERIOD_CONVERSION_MISSING`` 等错误码；明细按 ``issues[].path`` 逐项给出。
    """
    issues = [
        {
            "code": exc.error_code,
            "path": key,
            "message": json.dumps(value, ensure_ascii=False, default=str),
        }
        for key, value in sorted(exc.details.items())
    ]
    return JSONResponse(
        status_code=422,
        content={"errorCode": exc.error_code, "message": str(exc), "issues": issues},
    )


@app.exception_handler(RequestValidationError)
async def handle_request_validation(_request: Request, exc: RequestValidationError) -> JSONResponse:
    """请求体字段不符合接口契约：统一 422 + ``CONTRACT_VIOLATION``（与视图门禁同口径）。"""
    issues = [
        {
            "code": "REQUEST_BODY_INVALID",
            "path": "/".join(str(part) for part in error.get("loc", ())),
            "message": str(error.get("msg", "")),
        }
        for error in exc.errors()
    ]
    return JSONResponse(
        status_code=422,
        content={
            "errorCode": "CONTRACT_VIOLATION",
            "message": "请求体字段不符合接口契约，未执行任何写入。",
            "issues": issues,
        },
    )


@app.exception_handler(Exception)
async def handle_unexpected_error(_request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(
        status_code=500,
        content={
            "errorCode": "INTERNAL_ERROR",
            "message": f"后端内部错误：{type(exc).__name__}",
            "issues": [],
        },
    )


@app.get("/api/health", response_model=HealthResponse, tags=["system"])
def health(settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    return {
        "status": "ok",
        "engineVersion": ENGINE_VERSION,
        "caseCount": len(list_case_summaries(settings)),
    }


app.include_router(cases.router)
app.include_router(cases.receipts_router)
app.include_router(scenarios.router)
app.include_router(compare.router)
app.include_router(optimize.router)
app.include_router(optimize.jobs_router)
app.include_router(governance.router)
app.include_router(governance.reviews_router)
app.include_router(import_cases.router)
app.include_router(advanced_solvers.router)
app.include_router(dxf_import.router)
app.include_router(dxf_export.router)
app.include_router(logistics_simio.router)
