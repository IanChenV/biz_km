"""自建登录的 HTTP 面：进来与出去。两枚端点，且**都不挂 `ActorDep`**。

第二句是本模块存在的理由，不是实现细节：`api/identity.py` 那条接缝判「你是谁」，
而登录发生在「你是谁」还没有答案的时候。给它挂上 `ActorDep` 会写出一个永远 401 的登录端点。
登出同理——**未登录也要能幂等地退**（见下面第四条），所以它自读 cookie，不走接缝。
全仓因此有两种「取身份」的写法，而它们不是同一件事的两种实现：接缝取的是**已建立的**身份，
本文件取的是**正在建立的**身份。

五处会静默出错的形状。

**一、`Set-Cookie` 只能靠 `response` 形参写。** 端点返回的是字典（错误信封由
`core/errors.py` 的 handler 统一构造，规矩 20），而 FastAPI 会把声明为 `Response` 的那个形参上
设的头合并进真响应。这条通路的失效形状是「测试全绿而浏览器从不带 cookie」——`TestClient`
不校验 cookie 的属性组合，所以只有**逐条断那串头**（`tests/test_api_auth.py` 数 `set-cookie` 里的
`HttpOnly` / `SameSite=lax` / `Secure` / `Path=/` / `Max-Age=`）守得住，
断「响应里有 cookie」是不够的。

**二、`Secure` 可关，`HttpOnly` 与 `SameSite=Lax` 不可关。**
`auth_cookie_secure` 默认开；关掉它**只为本机 http 起栈**，生产关掉等于把会话票放进明文 HTTP。
另两枚没有开关：`HttpOnly` 挡的是「一个 XSS 顺手读走票」，`SameSite=Lax` 挡的是
「别的站点带着你的票发 GET」——两枚一旦可关，就会被关。
**不带 `__Host-` 前缀**是判定不是遗漏：那个前缀要求 https 且禁止 `Domain`，
本机 http 下浏览器会**直接拒绝写入**，于是开发路径整条断掉；登记为在册收紧项
（`docs/progress/p7-round2.md` 的步 B' 未验项）。
`Path=/` 与 `Max-Age` 也有各自的失效形状：路径写窄了下一次请求不发；不写 `Max-Age` 就成了
会话 cookie，浏览器重启前不失效，于是与库里那一列 `expires_at` 分叉——**库里那一列才是判据**，
`Max-Age` 只是让浏览器不必带一张注定失效的票。

**三、票出现多次一律 422，且判据不在本文件。** 走的是 `api/identity.py:session_cookie_of`，
与身份头那条顶号判据同族（那条数 `x-user-id` 的次数，这条数 Cookie 名）。
**同一判据不许有两份**：登录端点认第一条、运行期接缝认第二条，是这一族最安静的坏法。

**四、登出是三档而不是两档。** 无票 / 票已失效 ⇒ `200 {"revoked": false}`；
票有效但 CSRF 不对 ⇒ 401 `csrf_check_failed`；两者都对 ⇒ 撤销。**CSRF 那一档必须排在撤销之前**：
意图是「任何第三方站点不该能用一发被诱导的 POST 把别人的会话登出」——CSRF 的经典危害不是
读数据而是**改状态**，而登出就是改状态。
**这一条今天有两处独立机制在兜，是量出来的**（2026-12-16 步 B' 变异复验）：单独把 `_require_csrf`
挪到 `revoke_session` 之后，`tests/test_api_auth.py` 全绿——因为 CSRF 那一支走的是 `raise`，
而 `core/db_sync.py:get_session` 在异常路径上回滚，那次撤销**从未落库**。要让它现形得同时把
`except` 分支的 `rollback()` 改成 `commit()`（两点变异 T1，红落在该族四档全部）。
**这不是「次序可以省」的理由，恰好相反**：兜住它的第二处机制是异常路径的回滚，而本仓已经
论证过「把 401 从 raise 改成 return」是一条有吸引力的改动（`services/auth/login.py` 模块头第四条
专门为此写了禁令）——那一天到来时，两处兜法就只剩次序这一处，而它写在端点里、不在框架里。
反过来，「票已失效」那一档**不判 CSRF**：那一发没有
任何可损害的状态，做成 401 会让界面上的「退出」按钮在会话自然过期时报错，
而那正是幂等这一档要消掉的东西。

**五、两枚端点零提交、零行锁。** 提交点在 `core/db_sync.py:get_session` 的 teardown
（规矩 5，`tests/test_app.py` 按 AST 钉数量）；会话点查走全表唯一键 + 状态谓词，
不需要 `FOR UPDATE`。登录写的是**新行**，不是「改一行」——没有并发对手，也就没有该锁的东西。

限流**不在这一格**（2026-12-16 用户裁决）：登录端点约 13 QPS 就能吃满一核
（`core/credentials.py` 模块头第 4 条），代价改写成部署面的一句硬要求——**进程与界面都不得
直接暴露公网**。这句话今天在代码里只有一处载体：装配期那条
`identity_source_session` warning（`api/identity.py:warn_identity_source`）。
这笔债点名在 `CLAUDE.md`「仍在后面」，写成未验项而不是「已缓解」。
"""

from __future__ import annotations

import hmac
from typing import Annotated, Any

from fastapi import APIRouter, Body, Request, Response

from ..core.credentials import PASSWORD_MAX_CHARS
from ..core.db_sync import SessionDep
from ..core.errors import CsrfCheckFailedError, ValidationError
from ..db.models.auth import REVOKE_LOGOUT
from ..db.models.identity import TENANT_SLUG_MAX_LENGTH, USERNAME_MAX_LENGTH
from ..services.auth import (
    CSRF_HEADER_NAME,
    LOGOUT_ACTION,
    SESSION_COOKIE_NAME,
    ActiveSession,
    authenticate,
    read_session,
    record_auth_event,
    revoke_session,
)
from .identity import request_id_of, request_meta, session_cookie_of

router = APIRouter(tags=["auth"])

# 口令的上界从 `core/credentials.py` import 并在 `__all__` 里 re-export。
#
# **它原本定义在本文件，2026-12-16 步 C' 挪了家。** 原因不是整理，是那句「口令策略属建号侧」
# 被兑现之后出现的一条硬依赖：建号侧必须拒**同一个上界**，否则名册端点建出一个 600 字符口令的
# 账号，登录端点会在 `Body(max_length=…)` 处把它挡掉——**我们自己建出一个永远登不进来的账号，
# 而两端各自回 200 与 422、零报错**。分层闸禁止 `services/**` import `api/**`，所以上界只能住在
# 两侧共同下游的那一层。re-export 留在原地是因为 `tests/test_api_auth.py` 那发反射断言
# （`assert PASSWORD_MAX_CHARS == 512`）从本模块取它——改常量的人被迫回到那一发重判，
# 理由写在那一发的 docstring 里。
#
# 下面那个 `Body(max_length=PASSWORD_MAX_CHARS)` 仍然是「挡请求体大小」而不是「定口令策略」：
# 它不是列宽（口令不落库，`user.password_hash` 落的是散列），scrypt 的成本与口令长度基本无关，
# 所以长度不是防御维度，但请求体大小是。**下限（`PASSWORD_MIN_CHARS`）不在登录这一侧用**——
# 库里可能留着下限落地之前的短口令，登录期加下限会把一个 `verify_password` 验得过的账号
# 变成登不进来。「登录端点没有资格定义什么算一个好口令」这句仍然成立，
# 成立的方式是它只借上界、不借下界。

#: 两个标识的上界 import 自模型（列宽只有一个定义处，同 `api/identity.py` 取
#: `IP_MAX_LENGTH` 的方式）。超长一定匹配不到任何行，所以这一格**不改变任何判定**——
#: 它改的是「多长的串会被送去比」：让 422 早于那 74ms 的 scrypt 发生。
_TENANT_MAX_CHARS = TENANT_SLUG_MAX_LENGTH
_USERNAME_MAX_CHARS = USERNAME_MAX_LENGTH

#: 缺 CSRF 头与 CSRF 头不对**同一句话**：两者对客户端是同一个动作（回界面重取一次令牌）。
#: 它与「票无效」那句分开是有名字的——`core/errors.py:CsrfCheckFailedError`。
_CSRF_HINT = "缺少或不是本次会话的 CSRF 令牌，请刷新界面后重试"


@router.post("/v1/auth/login")
def login(
    request: Request,
    response: Response,
    session: SessionDep,
    tenant: Annotated[str, Body(min_length=1, max_length=_TENANT_MAX_CHARS)],
    username: Annotated[str, Body(min_length=1, max_length=_USERNAME_MAX_CHARS)],
    password: Annotated[str, Body(min_length=1, max_length=PASSWORD_MAX_CHARS)],
) -> dict[str, Any]:
    """`(租户, 用户名, 口令)` → 一张现役会话 + 一枚同步令牌。

    **`data` 只有两格**：`expires_at` 与 `csrf_token`。不回 `user_id` / `display_name` /
    `role`：界面上要身份就去调 `GET /v1/whoami`，而多带一格就多一处「按响应字段名做差分」
    的面（`tests/test_api_docs.py` 那族按字段名 keyed 的泄露闸同样不希望在这里开口子）。
    `data` 不许为空——`tests/test_api_docs.py` 明确拒绝空 dict，whoami 因此有特例分支。

    三个 `min_length=1` **不削弱拒登侧的时间平摊**（`services/auth/login.py` 模块头第一条）：
    422 与账号存在与否无关，所以它不携带那一条信息；带满长度而口令错的那一发照样付一次 scrypt。

    成功路径上本函数留下三样东西：会话行、审计行、`Set-Cookie`。前两条同批提交
    （`get_session` teardown），所以不存在「票已落而没人知道」的形状。
    """
    settings = request.app.state.settings
    meta = request_meta(request)
    ttl = int(settings.auth_session_ttl_seconds)

    principal = authenticate(
        session,
        tenant_slug=tenant,
        username=username,
        password=password,
        ttl_seconds=ttl,
        request_id=request_id_of(request),
        ip=meta.ip,
        user_agent=meta.user_agent,
    )

    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=principal.session.raw_token,
        max_age=ttl,
        path="/",
        secure=bool(settings.auth_cookie_secure),
        httponly=True,
        samesite="lax",
    )

    return {
        "success": True,
        "data": {
            "expires_at": principal.session.expires_at.isoformat(),
            "csrf_token": principal.session.csrf_token,
        },
    }


@router.post("/v1/auth/logout")
def logout(request: Request, response: Response, session: SessionDep) -> dict[str, Any]:
    """撤掉手上这一张票。三档语义见模块头第四条。

    一发真撤销会读摘要**三次**（一次取坐标、一次是 `revoke_session` 的写前判、
    一次是它的写后回读），这是刻意的重复而不是疏忽：坐标的两次读换来的是
    「返回值不来自 `rowcount`」（规矩 12，`services/auth/sessions.py` 模块头第 4 条），
    而「撤一张已撤的票」那一档**不来自任何 rowcount**——本仓两侧给的都是匹配数
    （2026-12-16 步 C' 现量：那条 UPDATE 的谓词带 `revoked_at IS NULL`，重放时匹配的就是 0 行，
    两种口径同数，所以那发 0 什么也证不了；规矩 12 原先那句「MySQL 报改变数」的归因已撤）。
    那个「撤没撤到」是写前点读与写后回读各自判出来的，压成一条语句省事，省掉的正是唯一需要证的那一格。

    审计只在**真撤掉一张**时写：并发下别人已经撤过的话，这一发一个字节都没改，
    留一行「某人登出了」会把两次事实记成三次。
    """
    settings = request.app.state.settings
    raw = session_cookie_of(request)
    if raw is None:
        return {"success": True, "data": {"revoked": False}}

    found = read_session(session, raw_token=raw)
    if found is None:
        # 库里查无此票 / 已撤销 / 已过期——同一条幂等退，且**不判 CSRF**（模块头第四条）。
        # 仍然清 cookie：那张票在浏览器里已经是垃圾，留着只会让下一次登录前的每一发都带上它。
        _clear_session_cookie(response, secure=bool(settings.auth_cookie_secure))
        return {"success": True, "data": {"revoked": False}}

    _require_csrf(request, found)

    revoked = revoke_session(session, raw_token=raw, reason=REVOKE_LOGOUT)
    if revoked:
        meta = request_meta(request)
        record_auth_event(
            session,
            tenant_id=found.tenant_id,
            actor_id=found.user_id,
            action=LOGOUT_ACTION,
            request_id=request_id_of(request),
            target_id=str(found.session_id),
            detail={"expires_at": found.expires_at.isoformat()},
            **meta.audit_columns(),
        )
    _clear_session_cookie(response, secure=bool(settings.auth_cookie_secure))
    return {"success": True, "data": {"revoked": revoked}}


def _require_csrf(request: Request, found: ActiveSession) -> None:
    """同步令牌比对。缺失与不符**同一句话**（见 `_CSRF_HINT` 上面那句）。

    比对走 `hmac.compare_digest`：期望值是我们自己写进库里的一枚 256 位随机串的文本形式，
    逐字节短路比较会把「前缀对不对」变成可测的信号。这里用不上几个 CPU（一发登出一发比对），
    而省下它的理由在本模块不存在。

    头出现多次按 422 而不是「取第一条」：starlette 的 `Headers.get` 取第一个匹配，
    客户端抢先塞一条就能挑走我们比对的那一格——与 `identity.py:_identity_value` 同族。
    """
    values = request.headers.getlist(CSRF_HEADER_NAME)
    if len(values) > 1:
        # 不回显任何一条值：它与票同族，而 `error.message` 原样出到客户端
        raise ValidationError(f"请求头 {CSRF_HEADER_NAME} 出现多次，无法判定来源")
    submitted = (values[0].strip() if values else "").encode("utf-8")
    if not submitted or not hmac.compare_digest(submitted, found.csrf_token.encode("utf-8")):
        raise CsrfCheckFailedError(_CSRF_HINT)


def _clear_session_cookie(response: Response, *, secure: bool) -> None:
    """下发一枚 `Max-Age=0`。属性要与签发那一发**逐字对齐**，否则浏览器不认这是同一枚。

    这是本模块第二处会静默失效的形状：`path` 写成 `/v1`、或签发时带 `Secure` 而清除时不带，
    某些浏览器会留着原 cookie 不删——症状是「登出了但下一发仍然 200」，
    而库里那张票确实已经撤了（`revoked_at` 非空），于是排查的人会去查撤销而不是查 cookie。
    """
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        secure=secure,
        httponly=True,
        samesite="lax",
    )


__all__ = ["PASSWORD_MAX_CHARS", "login", "logout", "router"]
