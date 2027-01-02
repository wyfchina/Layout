"""FastAPI 应用装配：CORS、统一错误信封、异常处理器与健康检查。

启动方式（在项目根目录）::

    python -m uvicorn web.api.main:app --host 127.0.0.1 --port 8000
"""

from __future__ import annotations

import json
import os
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


def cors_origins() -> list[str]:
    """本地开发放行 Vite 源；可用 ``LAYOUT_CORS_ORIGINS`` 覆写（逗号分隔）。"""
    raw = os.environ.get("LAYOUT_CORS_ORIGINS", "")
    origins = [item.strip() for item in raw.split(",") if item.strip()]
    return origins or list(DEFAULT_CORS_ORIGINS)


app = FastAPI(
    title="Layout 布局规划工作台后端",
    version=ENGINE_VERSION,
    description="阶段 6A-1：51 个 REST 接口，全部计算复用阶段 1 确定性引擎。",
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
