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


class InvalidCredentialsError(UnauthorizedError):
    """口令不对，或**根本没有凭据**，或租户不可用。

    它是六支同句 401 汇成的那一枚码（`services/auth/login.py`）：租户查无 / 租户状态认不出 /
    租户停用 / 用户名不存在 / 无凭据 / 口令错六者的 `message` 逐字相同，且**每支都恰好跑一次
    scrypt**——少跑任何一半，
    响应就成为一个账号枚举器（时间差 74ms 比错误消息好测得多）。

    挂在 `UnauthorizedError` 之下而不是平级：`except UnauthorizedError` 那一路的既有语义
    （「身份没有建立」）对它成立，而独立 `code` 让看板能把「口令不对」与「没带凭据」分开。
    **非永久**（`is_permanent` 继承 `False`）：判据是「重跑同一行、同一份输入必然同一个结果」，
    而换一个口令就换一个结果。它也不该进 `PERMANENT_JOB_CODES`——登录失败不产生作业。
    """

    code = "invalid_credentials"


class AccountStoppedError(UnauthorizedError):
    """口令是对的，但这一行已经不再能进来（`left` / `disabled` / `left_at` / `deleted_at`
    四条痕迹，再加一档「`status` 的值认不出」的兜底——真 MySQL 上成员外的值被 `mysql.ENUM`
    静默折成空串，正落这一支，见规矩 11）。

    它是**六支同句 401 之外唯一故意不同句的那一枚**。分开不是为了指认，是因为修复动作在
    另一头：`invalid_credentials` 的出路是「再试一次」，这一枚的出路是「找管理员」——
    留同一句话会让离职的人无限重试自己的旧口令，而那正是最不该消耗 scrypt 预算的形状
    （`core/credentials.py` 模块头第 4 条）。

    它不构成账号枚举器，判据是**次序**：这一支排在口令校验之后（`services/auth/login.py`
    模块头第三条），所以只有已经证明自己知道口令的人才听得到。把判据提到口令之前，
    就等于给出一份不需要口令的名册。

    非永久：换一次口令、或管理员把人改回 `active`，重跑就换一个结果；且登录不产生作业。
    """

    code = "account_stopped"


class SessionExpiredError(UnauthorizedError):
    """没带会话凭据，或带了但已过期 / 已撤销 / 库里查不到。

    与 `InvalidCredentialsError` 分开的理由是**修复动作不同**：前者是「你输入的东西不对」，
    后者是「你手里那张票失效了，去重新登录」。合并的下场是界面无法区分「留在登录页报错」
    与「跳回登录页」，而这两个是两种交互。

    反过来，「没带 cookie」「过期」「已撤销」三者**必须同句**——它们对客户端没有可区分的
    动作，而区分开等于给「哪些会话曾经存在」一个探针。

    非永久：同一张票重跑还是失效，但「重跑」的正确形状是拿一张新票，那是客户端的一次新请求。
    """

    code = "session_expired"


class CsrfCheckFailedError(UnauthorizedError):
    """会话票是对的，但与之配对的那枚 CSRF 令牌缺失或不对。

    它是**故意与 `SessionExpiredError` 分开**的：两条判据是 AND，但失败的下场不同——
    票失效要重新登录，令牌不对要界面上取一次（同一个会话仍然有效）。合并的后果是把一个
    前端 bug 报成「请重新登录」，用户被踢出而排查的人看不到为什么。

    `message` 不含提交的令牌值（`error.message` 原样出到客户端，而同样的值此刻正躺在
    对方的存储里）。仍是 401 而不是 403：这里没有「身份清楚了但无权」——身份那一半清楚了，
    请求的**来源**不清楚，属凭据问题。
    """

    code = "csrf_check_failed"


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
