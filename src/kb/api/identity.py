"""请求身份的唯一接缝：HTTP 请求 → `PrincipalView` → `ActorContext`。

全仓只允许这一处把「一次 HTTP 请求」翻成「谁在问」。**唯一的例外是登录与登出**
（`api/auth.py`）：登录发生在「谁在问」还没有答案的时候，挂上 `ActorDep` 会写出一个永远 401
的登录端点。例外不是破例——它读 Cookie 走的还是本模块的 `session_cookie_of`，
所以「一条凭据出现两次怎么办」这份判据仍然只有一份。端点自己读 `x-user-id` 的后果不是重复代码，
而是**两处判据各自演进**：今天这里是「纯 ASCII 十进制」，明天某个端点写成「`int()` 转得了就行」。
而 Python 的 `int()` 认全角数字——一个全角写法的「1」在它手里也是正常的 1，
于是它进了主体集。两边都不报错，差别只在谁能召回什么。

五条会在日后被写歪的口径：

1. **`identity_source=disabled`（默认）一律 401，不看头。** 这个开关的安全含义是「谁能往进程上
   打 `x-user-id`，谁就是那个人」——越权由 `principals_for_user` **正确地**展开出来，响应完全正常，
   所以配错的一侧没有任何报错（风险表 R1）。默认关 + 开的时候装配期一条 warning，是这个形状唯一
   的防线。注意承重点是**那个默认值本身**而不是「传 disabled 的行为」——`config.py` 那一行被改动
   时，只有 `test_an_unconfigured_deploy_is_closed_by_default` 会红（变异复验 M1：把默认改成
   `trusted_headers`，带全头的请求直接拿到 200 和别人的主体集）。
   2026-12-15 步 A'-3c 把「接真登录时换的是凭据来源、本接缝不动」写成预留，那一天是
   2026-12-16 的步 B'：第三档加在**同一个** `resolve_actor` 里，本条的语义一字未改。见第 5 条。
2. **形状闸排在查询之前**，而不是之后。`principals_for_user` 对非正 id 报
   `PermissionDeniedError`（403，「主体标识不合法，拒绝展开权限」）。放它过闸的下场是把一个客户端
   写法问题说成权限问题，排查的人会去查授权而不是查网关——而且这一步已经烧了一次
   `SELECT user`，形状错于是有了可被计数的数据库活动，与「不可枚举」的方向相反。
   `tests/test_api_identity.py` 因此断的是**调用次数为 0**，不只断状态码（变异复验 M2：把顺序
   换成「先查库再判形状」，十条形状用例一起红）。
3. **绝不重复查询层已经做过的裁决。** 不在这里判「用户在不在 / 离职了没 / 属不属于该租户」。
   `_unknown_user()` 那句刻意让「不存在」「跨租户」「软删」**逐字同句**，好让 user id 不可枚举；
   在这里补一句 `session.get(User, …)` 就会让两种下场有了可区分的响应，把那道防线拆掉。
   （变异复验 M3 就是这条：加一次存在性检查，用例立刻红。）
4. **401 与 403 不合并**（`core/errors.py:UnauthorizedError`）。同理，「缺头」与「开关关着」虽然
   同为 401，话术要分开：一个是运维改部署，一个是客户端没带凭据。反过来「跨租户」与「不存在」
   **必须**同句——区别只在我们看得见，而看见的人就能枚举。
   `session` 档另加的那一句「会话凭据无效或已失效」与上面三句都不同形，因为它的修复动作
   是第四种：**去登录**（既不是改部署、也不是补头、更不是找管理员）。

5. **`session` 档不接受身份头，也仍然不判停权。** 两半各自对应一种写歪：

   *前半*——加档不等于放开。这一档只读 Cookie，`x-user-id` / `x-tenant-id` 带上也不作数
   （留一条 warning 而不静默忽略：那多半意味着有人以为部署还跑在 `trusted_headers` 上，
   而它的症状恰好是「头带对了却 401」）。判据按**出现次数**那条（`_identity_value` 的顶号
   面）在这里换成了 Cookie 名，见 `session_cookie_of`——**同一判据只有一份**，
   登录端点与接缝共用它，两各写一份的下场是「登录认第一条、运行期认第二条」。

   *后半*——**票现役不等于人还在**。一张在停权之前签发、既没过期也没被撤的票打到业务端点时，
   本函数照旧只展开主体集，下场是 `principals_for_user` 的 403 而不是 401。所以 B' 之后
   仍然没有「票一停权就当场失效」这回事，有的是「票还在也看不到东西」；那句
   「撤销现役会话」落在**写停权的那一刻**（`services/auth/login.py` 模块头第四条、步 C'），
   不在这条接缝里。把停权判据搬进接缝等于给第 3 条开特例，并开出第二份真值来源。

归一化与拒收的分界照 ACL 主体标识那条（`services/acl/principals.py` 的定案 2）：语义无歧义的写法
（两端空白、前导零）归一，有歧义或越界的（字母、全角数字、负号、零、超 BIGINT）当场 422。

但**判据各写一份**是刻意的，不是漏了复用。两边输入的性质不同，因此「不合法」的下场也不同：
ACL 那条吃的是**我们自己库里存下的数值 id**（`principal_ref` 拼的是 `<类型>:<十进制正整数>`，
`everyone` 走占位符 `*`；2026-12-15 之前这里写的是「库里存下的 `external_id`」，而那张
`external_identity` 表已被 `0006_im_layer_removed` 整表 DROP），它不合法意味着数据坏了，
报 409 让人去修数据；
本条吃的是**网络上来的字节串**，它不合法意味着客户端或网关写错，要在烧任何一次查询之前当场拒掉。
真去 import `principal_ref` 的话，它抛的是裸 `ValueError`，而 `core/errors.py` 没有 `ValueError`
映射（定案 6「`ValueError` 不是 API 面」）——一个 `x-user-id: abc` 会变成 500「服务内部错误」，
把一次客户端笔误记成我方故障，还会进 `unhandled_error` 的异常日志。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from kb.core.config import Settings
from kb.core.db_sync import SessionDep
from kb.core.errors import SessionExpiredError, UnauthorizedError, ValidationError
from kb.core.logging import get_logger
from kb.db.models.audit import IP_MAX_LENGTH, USER_AGENT_MAX_LENGTH
from kb.db.models.common import BIGINT_SIGNED_MAX
from kb.services.agent.context import ActorContext
from kb.services.auth import (
    SESSION_COOKIE_NAME,
    SESSION_EXPIRED_MESSAGE,
    resolve_session,
)
from kb.services.retrieval.principals import principals_for_user

logger = get_logger(__name__)

#: 身份头的名字。**唯一改动点**——真实网关的命名（`X-Tenant` / `x-tenant-id` / `X-Auth-Tenant`）
#: 与这里漂移时，改这两个常量而不是各端点。starlette 的 headers 映射本身大小写不敏感。
TENANT_HEADER = "x-tenant-id"
USER_HEADER = "x-user-id"

#: id 的字符上限。它是**形状闸**而不是列宽（`user.id` 是 `BigInteger`）：真列宽装不下 65 位十进制
#: 早在 BIGINT 那条判据上就拒了，这里挡的是「一个 100KB 的头值进 `int()`」这种无谓开销。
ID_MAX_CHARS = 64

#: 身份头的上界用 `BIGINT_SIGNED_MAX`（住在 `db/models/common.py`，与它校验的那一列同一个
#: 文件）。这里不另写一份字面值：`api/documents.py` 的 `kb_id` 是第二个消费者，两处各抄
#: 一遍迟早有一位忘了改，而漏的那一位的下场是驱动层越界报错 ⇒ 一个查不到原因的 500。

#: 纯 ASCII 十进制。**不用 `str.isdigit()`**：它对全角数字与阿拉伯-印度数字都返回 `True`，
#: 而 `int()` 照样认它们——一条 `isdigit()` 判据会让一个全角写法的「1」变成合法身份，
#: 且与 ASCII 的 `x-user-id: 1` 是**同一个人**（两处归一不同形，接缝就白设了）。
#: 也不用 `int()` + `try`：那会把 `-1` 与 `+1` 一起收下，再靠后面的判据兜，形状就散了。
_ASCII_DIGITS = re.compile(r"\A[0-9]+\Z")

#: 与「开关关着」两种 401 话术分开（见头注释第 4 条）：这句指向客户端，那句指向部署。
_MISSING_IDENTITY_MESSAGE = "请求未携带身份标识，请通过网关访问"
_DISABLED_IDENTITY_MESSAGE = "身份来源未启用（IDENTITY_SOURCE=disabled），进程不接受任何身份头"


@dataclass(frozen=True, slots=True)
class RequestMeta:
    """一次请求的传输侧事实，供写操作审计取用。

    **第一个 HTTP 面的消费者是 2026-12-16 步 B' 的登录与登出**（`api/auth.py` →
    `services/auth/audit.py:record_auth_event`）。此前这里是「已定义但零消费者」，那句欠账点名在
    `CLAUDE.md` 与本文件的用例；本步划掉的是**这一半**——`ip` / `user_agent` 从此真的被写进库里。
    另一半的措辞要留着写准：`audit_log` 在 B' 之前并非整表零构造点，
    `services/agent/ledger.py:record_tool_traces` 早就在写它，但那张图当时**没有路由**
    （台账 A'-3d 现量：`api/` 目录零 agent 路由 ⇒「图是活的、HTTP 面碰不到它」同时成立）。
    所以「审计的第一个 HTTP 写者是登录」与「`audit_log` 有过非 HTTP 的写者」两句都真，
    写成任一句单独的样子都会骗人。
    **上面那两句的主语是「B' 之前」，不是今天**：2026-12-19 P8 第一轮格 3 起，
    `api/chat.py` 的 `mode="agent"` 那一档会让 `record_tool_traces` 在 HTTP 请求里被调到，
    「HTTP 面碰不到它」从此为假。但本段的结论不受影响——那条通路**不经本类**，
    它只带 `ActorContext.request_id`，`ip` / `user_agent` 两列仍只有 `api/auth.py` 一个写者，
    所以「审计的第一（也是唯一）个带传输侧事实的 HTTP 写者是登录」今天仍成立。
    当年「留着而不等用到再写」的理由仍然值得复述一遍：`ip` / `user_agent` 两列早就在
    `audit_log` 上（零迁移），真正缺的是「从哪个对象取、超宽了怎么办」这份判据——
    接线那一天不必重新发现一次真库 1406。

    `ip` 可为 `None`（ASGI scope 没给 client，如 Unix socket / 测试直接构造）：列本身可空，
    而空串在「按 IP 查是谁」的合规查询里会长得像一个真实的空值来源。
    """

    ip: str | None
    user_agent: str

    def audit_columns(self) -> dict[str, str | None]:
        """摊平成 `audit_log` 的列名。写审计的那一轮直接 `**` 展开，不必再记一次列宽。

        它的第一个也是今天唯一的消费者是登出那一发（`api/auth.py:logout`）。登录那一发**不走**
        这里：它把两个值经 `authenticate(..., ip=…, user_agent=…)` 的具名形参交给服务层，
        因为 `services/**` 的签名里出现一个 API 层的 dataclass 就是把分层方向倒过来。
        键名由 `tests/test_api_identity.py` 反射 `AuditLog` 钉成**真列名**——
        这条 `**` 展开的价值全在这个钉上：改名不红的写法是手拼两个 kwarg。
        """
        return {"ip": self.ip, "user_agent": self.user_agent}


def _clamp(value: str | None, max_chars: int) -> str | None:
    """按列宽截断，而不是让它撞到 INSERT。

    与 `ledger.py` 对 `request_id` 的取向**相反**，这是刻意的：`request_id` 是关联键，截断会把
    一次请求的若干审计行劈成两段（比丢几个字符严重得多），所以那里构造期就拒；`user_agent` 是
    一段自述文本，没有任何地方拿它做等值比较，截了仍然可用。
    """
    if value is None:
        return None
    return value[:max_chars]


def request_meta(request: Request) -> RequestMeta:
    """取传输侧事实并按列宽钳制。宽度 import 自模型常量，不在这里复制数值。

    `agent/context.py` 的 `REQUEST_ID_MAX_CHARS` 走的是另一条路（抄数值 + 测试反射钉漂移），
    那是为了不把 ORM 拉进那一层的运行时 import 图；本模块在 API 层，`kb.db.models` 本来就在
    图里（`principals_for_user` 就要读它），所以直接取源，少留一次「改了列宽忘了改钳制」的机会。
    """
    client = request.client
    return RequestMeta(
        ip=_clamp(client.host if client is not None else None, IP_MAX_LENGTH),
        user_agent=_clamp(request.headers.get("user-agent"), USER_AGENT_MAX_LENGTH) or "",
    )


def warn_identity_source(settings: Settings) -> None:
    """装配期为「开了哪一档身份来源」留一句话。

    它不挡误用（默认值已经挡了），它挡的是「知情之后仍然不留痕」：一次部署事件如果只在某个人的
    终端里出现过，半年后没人能回答「这个身份头是谁给的」。

    **函数名从 `warn_trusted_identity` 改过**（2026-12-16 步 B'）：旧名字说的是
    「我们信了客户端自报」，而 `session` 档信的是**我们自己签出去又读回来的行**，
    那句警告的内容因此完全不同（不是「谁都能扮成别人」而是「这要求 https 与不可公网直连」）。
    留着旧名会让读日志的人以为两档讲的是同一件事——这正是本函数存在的理由的反面。

    `disabled` 那一句**故意不说**：默认值是绝大多数部署的终态，为它留一条 warning 的话，
    这句话在每台机器上每天出现一次，然后就等于没有（同上面那句判断）。
    """
    if settings.identity_source == "trusted_headers":
        logger.warning(
            "identity_source_trusted_headers",
            identity_source=settings.identity_source,
            tenant_header=TENANT_HEADER,
            user_header=USER_HEADER,
            detail="进程接受客户端自报身份：这等价于把身份交给网络边界，"
            "必须部署在不可直接公网访问的位置，且入口网关负责覆盖这两个头",
        )
    elif settings.identity_source == "session":
        # 两枚**部署前提**而不是凭据值：`Secure` cookie 在没有 TLS 的入口上等于把会话票放进
        # 明文 HTTP（`auth_cookie_secure` 的默认值挡的是忘了开，不是忘了部署），
        # 而登录端点约 13 QPS 就能吃满一核（`core/credentials.py` 模块头第 4 条）。
        #
        # **这一句从「本轮未落限流」改口（2026-12-22 P8 第三轮 任务 5）**，改的是分工而不是结论：
        # 那一枚端点从此有进程内滑动窗（`core/rate_limit.py`，按 `(租户, 用户名)` 计），
        # 于是「不得直接暴露公网」从**唯一的**兜法降成**第二层**兜法——它现在兜的是窗兜不住的
        # 那一段：多副本各一份窗（n 枚 = n 倍额度）、重启清空所有窗、以及按用户名轮换的喷洒
        # （`max_principals` 一到就淘汰最旧的桶，失败开）。**这一段仍然只有这一行日志和一个
        # 默认值在守**：本仓没有任何读数证明某个部署真的配了边界。
        logger.warning(
            "identity_source_session",
            identity_source=settings.identity_source,
            cookie_name=SESSION_COOKIE_NAME,
            cookie_secure=settings.auth_cookie_secure,
            ttl_seconds=settings.auth_session_ttl_seconds,
            detail="运行期身份来自服务端会话：这要求入口走 https（否则 Secure cookie 不生效，"
            "会话票会随明文 HTTP 出去），且进程不得直接暴露公网——登录是 scrypt 的 CPU 放大面，"
            "本进程已按 (租户, 用户名) 装了滑动窗，而窗长与额度是 LOGIN_RATE_* 三项配置、"
            "每副本各一份且重启清空，公网暴露面因此仍归部署层兜",
        )


def request_id_of(request: Request) -> str:
    """中间件在装配点定下来那个串（`main.py` 写进 `request.state`）。

    收成一处之前，它只在 `resolve_actor` 里以 `getattr(request.state, "request_id", "")`
    的形式内联出现。步 B' 起 auth 的两枚端点也要写审计行，而**审计行的 `request_id`
    必须与同一发请求的日志、响应头是同一个串**（`main.py` 为这件事写了一整段注释）——
    两处各 `getattr` 一份，日后一处加了 `or uuid4()` 之类的兜底，就会出现
    「同一个请求两条不相关的审计行」，而那是 `audit_log.request_id` 建索引的唯一理由失效的形状。
    """
    return str(getattr(request.state, "request_id", "") or "")


def session_cookie_of(request: Request) -> str | None:
    """取那一条会话 cookie；出现两次即 422；没有则 `None`。

    **判据只有一份**：登录端点（撤哪一张）与本接缝（认哪一张）都调它。两处各写一份的下场
    是「登录认第一条、运行期认第二条」——那比任何注入都安静，因为两半各自都是绿的。

    不走 `request.cookies`：它是**一个字典**，同名会静默留一格，而且 starlette 只从
    **第一个** `Cookie:` 头构造它（多个 `Cookie:` 头的后一半直接看不见）。两条都是
    客户端可控的排序，症状是「我们认了排在前面的那一张」，与 `_identity_value`
    数身份头次数挡的是同一件事。

    这里**不判**票的真伪，只判「带了几条」：拿到的串交给 `resolve_session` 按摘要比对。
    值本身也不做形状校验——一张被改过的票走到摘要就查无此行，回同一句话；
    在这一层加正则会把「格式不对」与「库里没有」劈成两句，而那是本轮明确不要的差异
    （`services/auth/sessions.py` 模块头第 5 条）。

    切分只在一条前提下成立：我们签出的值是 `secrets.token_urlsafe` 的输出
    （字母、数字、`-`、`_`），不含 `;` `=` `"` 与空白，所以不需要 `http.cookies.SimpleCookie`
    那一套引号与转义。**换熵源或换编码要回来改这里**——那是一次会静默改变「哪一张票算数」的改动。
    """
    values: list[str] = []
    for header in request.headers.getlist("cookie"):
        for chunk in header.split(";"):
            name, _, value = chunk.partition("=")
            if name.strip() == SESSION_COOKIE_NAME:
                values.append(value.strip())

    if len(values) > 1:
        # 不报次数也不报值：两者都是「我们读到了哪一条」的旁证，而 message 原样出到客户端
        raise ValidationError("会话凭据出现多次，无法判定身份")
    return values[0] if values else None


def _identity_value(request: Request, header: str, missing_message: str) -> int:
    """把一个身份头翻成正整数 id：缺 → 401，形状错或**出现多次** → 422，且都在任何查询之前。

    「出现多次」这条不是洁癖而是顶号面：`Headers.get` 取**第一个**匹配（2026-12-12 实测，
    fastapi 0.165.2 + starlette 1.10.0），所以客户端抢先塞一条 `x-user-id` 就能在网关**追加**
    而不是覆盖时挑走身份。开关那句话（`warn_identity_source`）把「网关负责覆盖」当成部署前提，
    而接缝自己不验证它——`whoami` 时代这只是看错计数，`POST /v1/documents` 起它会写进
    `document.created_by` 与 `owner_dept_id`，归属伪造事后不可追。判据按**次数**不按「第一条
    是否可解析」：出现两次就拒，哪怕第二条是垃圾。
    """
    values = request.headers.getlist(header)
    if len(values) > 1:
        # 不报次数也不报值：两者都是「我们读到了哪一条」的旁证，而 message 原样出到客户端
        raise ValidationError(f"身份头 {header} 出现多次，无法判定身份")
    raw = values[0] if values else None
    # 前导/尾部空白不算内容：HTTP 自己就把 OWS 折掉（`h11` 到 uvicorn 那条路上已经剥过一遍），
    # 在 ASGI 层留着它只会让「直连进程」与「经网关」对同一个头给出不同答案。
    text = raw.strip() if raw is not None else ""
    if not text:
        raise UnauthorizedError(missing_message)

    if not _ASCII_DIGITS.match(text) or len(text) > ID_MAX_CHARS:
        # 不回显值本身：它是身份声明，而 `error.message` 原样出到客户端。
        # 与 `errors.py` 的校验 handler「只回字段路径与原因」同一口径。
        raise ValidationError(f"身份头 {header} 不是纯 ASCII 十进制整数")

    value = int(text)
    if value <= 0:
        raise ValidationError(f"身份头 {header} 必须是正整数")
    if value > BIGINT_SIGNED_MAX:
        raise ValidationError(f"身份头 {header} 超出 id 的取值范围")
    return value


def _session_ids(request: Request, session: Session) -> tuple[int, int]:
    """`session` 档的两个 id：来自**我们签出去又读回来的那一行**，不来自请求。

    这两行是两个档位的**唯一实质差别**。`trusted_headers` 交出的 `(tenant_id, user_id)`
    是客户端自报的，安全完全押在「网关覆盖那两个头」这句部署契约上；这里交出的是
    `user_session` 表里某一行的两列，客户端能影响的只有一枚 256 位随机值的像。
    下游（`principals_for_user`）看不出区别——这是刻意的：接缝的下游不该关心身份怎么来的，
    否则「换一档来源」会变成一次跨层改动。

    **身份头带上也不作数**，但要留一条 warning：`session` 档还在发 `x-user-id` 的请求，
    多半是把「加档」读成了「放开」（`trusted_headers` 是永久网关契约，两档并存于配置里但不并存
    于一次请求）。不静默忽略的理由同 `main.py` 那句「知情之后仍然不留痕」。
    不回显头值：它是身份声明，而这条 warning 出到的是集中日志。
    """
    for header in (TENANT_HEADER, USER_HEADER):
        if request.headers.getlist(header):
            logger.warning(
                "identity_header_ignored",
                header=header,
                identity_source="session",
                detail="该档只认会话 Cookie：带身份头不会让人变成那个人。"
                "若确实需要网关自报身份，那是 IDENTITY_SOURCE=trusted_headers，另一档",
            )

    raw = session_cookie_of(request)
    if raw is None:
        # 与「票查无此行 / 已撤销 / 已过期」同一句话（`services/auth/sessions.py` 模块头第 5 条）：
        # 这一档**不用** _MISSING_IDENTITY_MESSAGE——那句指向网关，这一句指向登录页。
        raise SessionExpiredError(SESSION_EXPIRED_MESSAGE)

    found = resolve_session(session, raw_token=raw)
    return found.tenant_id, found.user_id


def resolve_actor(request: Request, *, session: Session, settings: Settings) -> ActorContext:
    """本次请求的身份。签名里没有 `ActorContext` 可绕过的入口：主体集只由库裁决。

    `request_id` 取的是**中间件已经定下来**的那个（`main.py` 写进 `request.state`），不在这里
    再造一个 uuid——否则一条请求的日志、响应头与审计行会各挂一个 id，而 `audit_log.request_id`
    是索引列，正是用来把它们串起来的。

    三档的形状是 `if / elif / else` 而**不是「先试 cookie 再退回头」**：任何一种「退而求其次」
    都会让一个没配真登录的部署悄悄接受自报身份（第 1 条与第 5 条各自的一半）。
    `else` 那一句吃的是 `disabled`，也吃任何将来才出现的未知档位——**默认关**这个语义
    由 fallthrough 而不是由「等于 disabled」实现，所以加第四档不会悄悄把它变成开。
    """
    source = settings.identity_source
    if source == "trusted_headers":
        tenant_id = _identity_value(request, TENANT_HEADER, _MISSING_IDENTITY_MESSAGE)
        user_id = _identity_value(request, USER_HEADER, _MISSING_IDENTITY_MESSAGE)
    elif source == "session":
        tenant_id, user_id = _session_ids(request, session)
    else:
        # 不看头也不看 cookie：`disabled` 的含义是「这个进程不接受任何身份」，
        # 而不是「优先用别的来源、没有再退回头」。
        raise UnauthorizedError(_DISABLED_IDENTITY_MESSAGE)

    # 从这里开始不再判任何「身份事实」：存在性、租户归属、在职状态、闭包与标签，全部由这一次
    # 展开裁决（`_load_user` 的 403 与离职的同句文案是唯一的判据来源）。
    # `session` 档同样不例外——一张现役票 + 一个已离职的人，走的是这一句的 403，不是 401。
    view = principals_for_user(session, tenant_id=tenant_id, user_id=user_id)

    return ActorContext(
        tenant_id=tenant_id,
        actor_user_id=user_id,
        principal_view=view,
        request_id=request_id_of(request),
        session=session,
    )


def get_actor(request: Request, session: SessionDep) -> ActorContext:
    """端点侧的依赖包装：把 `resolve_actor` 挂到 FastAPI 的注入上。

    端点因此**拿不到**裸的身份头——它能拿到的只有 `ActorContext`。这是第 1 条「只有一处接缝」
    在类型层面的兑现：想绕过接缝，得先显式地去读 `request.headers`，那一行在 review 里看得见。
    看得见的还有第 3 条：挂了这个依赖的端点**不会**再自己判「这个人在不在 / 离职了没」。
    """
    return resolve_actor(request, session=session, settings=request.app.state.settings)


ActorDep = Annotated[ActorContext, Depends(get_actor)]

__all__ = [
    "ID_MAX_CHARS",
    "TENANT_HEADER",
    "USER_HEADER",
    "ActorDep",
    "RequestMeta",
    "get_actor",
    "request_id_of",
    "request_meta",
    "resolve_actor",
    "session_cookie_of",
    "warn_identity_source",
]
