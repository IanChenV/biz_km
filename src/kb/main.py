"""FastAPI 应用工厂。"""

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .api.router import api_router
from .core.config import get_settings
from .core.db import dispose_engine
from .core.errors import register_error_handlers
from .core.logging import bind_request_context, clear_request_context, get_logger, setup_logging

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    setup_logging(settings.log_level)
    logger.info(
        "app_started",
        env=settings.app_env,
        milvus_target=settings.milvus_target,
        lite=settings.use_milvus_lite,
    )
    yield
    await dispose_engine()
    logger.info("app_stopped")


def create_app() -> FastAPI:
    settings = get_settings()
    # 不依赖 lifespan 也要有结构化日志：启动期报错与未经 lifespan 的测试都走这里
    setup_logging(settings.log_level)

    app = FastAPI(
        title="biz-km",
        description="企业级智能知识库：文档导入、混合检索与 RAG 问答",
        version="0.1.0",
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex
        bind_request_context(request_id=request_id)
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception as exc:
            # 中间件里补一层日志：handler 之前抛出的异常也要可追踪
            logger.exception("request_failed", path=request.url.path, error=repr(exc))
            raise
        finally:
            elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
            logger.info(
                "request",
                method=request.method,
                path=request.url.path,
                elapsed_ms=elapsed_ms,
            )
            clear_request_context()
        response.headers["x-request-id"] = request_id
        return response

    register_error_handlers(app)
    app.include_router(api_router)

    if settings.app_env == "local":
        # 错误响应信封由 core/errors 统一构造，这里只兜住 404 之外的意外 JSON 形态
        @app.exception_handler(ValueError)
        async def _value_error(_: Request, exc: ValueError) -> JSONResponse:
            logger.warning("value_error", error=str(exc))
            return JSONResponse(
                status_code=422,
                content={
                    "success": False,
                    "data": None,
                    "error": {"code": "validation_failed", "message": str(exc)},
                },
            )

    return app


app = create_app()
