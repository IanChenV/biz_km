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
    #: 重试不可能改变结果——只有 `PermanentFailureError` 及其子类置真，默认一律可重试。
    #: 这一维只给 worker 的结算用（`workers/settle.py:abandon`），HTTP 侧不读它。
    is_permanent: bool = False

    def __init__(self, message: str, *, detail: Any = None) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail


class PermanentFailureError(AppError):
    """**重跑同一行、同一份输入，必然得到同一个结果**的错误族。

    判据不是 `http_status`，尽管两者今天看着重合。「409 一族都该判死」这句话里有两个方向相反
    的错：409 里大多数是**两侧读到不一致**（`JobStateError` / `LeaseLostError` /
    `StateConflictError` / `VectorWriteStateError`），那是竞争，退避之后重跑正是解法，判死等于
    把可自愈的抖动变成人工工单；而 422/413/415 里也藏着永久项（格式不支持、草案装不进列宽），
    按状态码划就把它们漏在重试里白烧三次预算。所以永久性由**这一族的成因**声明，不由状态码推断。

    也不要拿它当「用户的错」：`ValueError` 越界过来的是我方 bug（规矩 21），裸
    `SQLAlchemyError` 可能是瞬时抖动，两者都不带这个标记，一律走重试。

    判死之后恢复路径只剩人工重跑（`workers/keys.py:hop_dedupe_key` 带 `attempt`，所以重跑是新
    行而不是复活这一行），因此这一族必须把成因留在 `last_error` 里——`runner._failure_text`
    折 detail 正是为此。
    """

    is_permanent = True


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


#: 未知失败对外的固定话术。原文只进日志（`_unexpected` 那行 `unhandled_error`）。
_INTERNAL_CODE = "internal_error"
_INTERNAL_MESSAGE = "服务内部错误"


def failure_reads(exc: BaseException) -> tuple[str, str]:
    """一次失败 → 对外可见的 `(code, message)`。**流式与非流式共用这一份投影。**

    立项理由是同一个失败在这条链上有**两个出口**：首字之前它是 HTTP 信封里的
    `error.code` / `error.message`（`error_envelope`），首字之后响应已经开始流、状态码改不动，
    它只能进 SSE 的 `error` 帧（`api/stream.py`）。两处各写一遍判据，第一个改坏的样子是
    「信封说是 `generation_unavailable`，帧里说成 `internal_error`」——客户端按码分支，
    于是同一次故障有两条路径，而没人会去查为什么。

    **只认 `AppError`**，其余一律折成固定话术：规矩 21 那句「越过 pydantic 逃出来的
    `ValueError` 是我方 bug」在这里同样成立——异常文本可能带 SQL、连接串或用户正文，
    它进不了响应体。`detail` 也不进（它本来就是 log-only 的，与 `_app_error` 同一读法）。
    """
    if isinstance(exc, AppError):
        return exc.code, exc.message
    return _INTERNAL_CODE, _INTERNAL_MESSAGE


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
        code, message = failure_reads(exc)
        return error_envelope(code, message, exc.http_status)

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
        # 未知异常不回显原始信息，避免泄漏内部结构。这两个字面值不住在这里，住在
        # `failure_reads`——流式那半边（`api/chat.py` 的 `error` 帧）要报同一句话。
        logger.exception("unhandled_error", error=repr(exc))
        code, message = failure_reads(exc)
        return error_envelope(code, message, 500)
