"""统一错误信封与错误码。API 层只允许从这里抛出的业务错误逃逸到响应体。"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .logging import get_logger

logger = get_logger(__name__)


class AppError(Exception):
    """业务错误基类。code 用于前端分支处理，message 面向用户，detail 仅进日志。"""

    http_status: int = 400
    code: str = "app_error"

    def __init__(self, message: str, *, detail: Any = None) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail


class NotFoundError(AppError):
    http_status = 404
    code = "not_found"


class UnauthorizedError(AppError):
    """身份**没有建立**：缺凭据、凭据无效、或进程根本没接身份来源。

    与下面的 `PermissionDeniedError` 是两码，且刻意不合并（P6 第一轮的定案）：401 说的是
    「去取身份」，403 说的是「身份清楚了但无权」。合成一个码，看板上的「网关没转发身份头」
    与「这人被停权」就并成一个格子——前者要改部署，后者要改授权，是完全不同的修复动作。
    """

    http_status = 401
    code = "unauthorized"


class PermissionDeniedError(AppError):
    http_status = 403
    code = "permission_denied"


class ConflictError(AppError):
    http_status = 409
    code = "conflict"


class ValidationError(AppError):
    http_status = 422
    code = "validation_failed"


class UpstreamError(AppError):
    """模型服务、对象存储、三方开放平台等外部依赖失败。"""

    http_status = 502
    code = "upstream_error"


class RateLimitedError(AppError):
    http_status = 429
    code = "rate_limited"


def error_envelope(code: str, message: str, status_code: int, *, meta: Any = None) -> JSONResponse:
    body: dict[str, Any] = {
        "success": False,
        "data": None,
        "error": {"code": code, "message": message},
    }
    if meta is not None:
        body["meta"] = meta
    return JSONResponse(status_code=status_code, content=body)


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError) -> JSONResponse:
        if exc.detail is not None:
            logger.warning("app_error", code=exc.code, detail=exc.detail)
        return error_envelope(exc.code, exc.message, exc.http_status)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        # 只回传字段路径与原因，不回传收到的原始值，避免把用户数据带进响应
        problems = [
            {"field": ".".join(str(part) for part in err["loc"]), "reason": err["msg"]}
            for err in exc.errors()
        ]
        return error_envelope(
            "validation_failed", "请求参数校验失败", 422, meta={"problems": problems}
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        return error_envelope("http_error", str(exc.detail), exc.status_code)

    @app.exception_handler(Exception)
    async def _unexpected(_: Request, exc: Exception) -> JSONResponse:
        # 未知异常不回显原始信息，避免泄漏内部结构
        logger.exception("unhandled_error", error=repr(exc))
        return error_envelope("internal_error", "服务内部错误", 500)
