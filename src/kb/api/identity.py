"""请求身份的唯一接缝：HTTP 请求 → `PrincipalView` → `ActorContext`。

全仓只允许这一处把「一次 HTTP 请求」翻成「谁在问」。端点自己读 `x-user-id` 的后果不是重复代码，
而是**两处判据各自演进**：今天这里是「纯 ASCII 十进制」，明天某个端点写成「`int()` 转得了就行」。
而 Python 的 `int()` 认全角数字——一个全角写法的「1」在它手里也是正常的 1，
于是它进了主体集。两边都不报错，差别只在谁能召回什么。

四条会在日后被写歪的口径：

1. **`identity_source=disabled`（默认）一律 401，不看头。** 这个开关的安全含义是「谁能往进程上
   打 `x-user-id`，谁就是那个人」——越权由 `principals_for_user` **正确地**展开出来，响应完全正常，
   所以配错的一侧没有任何报错（风险表 R1）。默认关 + 开的时候装配期一条 warning，是这个形状唯一
   的防线。注意承重点是**那个默认值本身**而不是「传 disabled 的行为」——`config.py` 那一行被改动
   时，只有 `test_an_unconfigured_deploy_is_closed_by_default` 会红（变异复验 M1：把默认改成
   `trusted_headers`，带全头的请求直接拿到 200 和别人的主体集）。
   P7 换真登录时换的是凭据来源，本接缝不动。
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
from kb.core.errors import UnauthorizedError, ValidationError
from kb.core.logging import get_logger
from kb.db.models.audit import IP_MAX_LENGTH, USER_AGENT_MAX_LENGTH
from kb.db.models.common import BIGINT_SIGNED_MAX
from kb.services.agent.context import ActorContext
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
    """一次请求的传输侧事实，为将来的写操作审计准备。

    **本轮已定义但零生产消费者**：唯一的端点 `whoami` 是读操作，不进 `audit_log`。留着它而不
    「等用到再写」，是因为 `ip` / `user_agent` 两列已经在 `audit_log` 上（零迁移），真正缺的是
    「从哪个对象取、超宽了怎么办」这份判据——接线那一天不必重新发现一次真库 1406。
    这条欠账点名在 CLAUDE.md，不留白。

    `ip` 可为 `None`（ASGI scope 没给 client，如 Unix socket / 测试直接构造）：列本身可空，
    而空串在「按 IP 查是谁」的合规查询里会长得像一个真实的空值来源。
    """

    ip: str | None
    user_agent: str

    def audit_columns(self) -> dict[str, str | None]:
        """摊平成 `audit_log` 的列名。写审计的那一轮直接 `**` 展开，不必再记一次列宽。"""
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


def warn_trusted_identity(settings: Settings) -> None:
    """开 `trusted_headers` 时在装配点留一句话。

    它不挡误用（默认值已经挡了），它挡的是「知情之后仍然不留痕」：一次部署事件如果只在某个人的
    终端里出现过，半年后没人能回答「这个身份头是谁给的」。
    """
    if settings.identity_source != "trusted_headers":
        return
    logger.warning(
        "identity_source_trusted_headers",
        identity_source=settings.identity_source,
        tenant_header=TENANT_HEADER,
        user_header=USER_HEADER,
        detail="进程接受客户端自报身份：这等价于把身份交给网络边界，"
        "必须部署在不可直接公网访问的位置，且入口网关负责覆盖这两个头",
    )


def _identity_value(request: Request, header: str, missing_message: str) -> int:
    """把一个身份头翻成正整数 id：缺 → 401，形状错或**出现多次** → 422，且都在任何查询之前。

    「出现多次」这条不是洁癖而是顶号面：`Headers.get` 取**第一个**匹配（2026-12-12 实测，
    fastapi 0.165.2 + starlette 1.10.0），所以客户端抢先塞一条 `x-user-id` 就能在网关**追加**
    而不是覆盖时挑走身份。开关那句话（`warn_trusted_identity`）把「网关负责覆盖」当成部署前提，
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


def resolve_actor(request: Request, *, session: Session, settings: Settings) -> ActorContext:
    """本次请求的身份。签名里没有 `ActorContext` 可绕过的入口：主体集只由库裁决。

    `request_id` 取的是**中间件已经定下来**的那个（`main.py` 写进 `request.state`），不在这里
    再造一个 uuid——否则一条请求的日志、响应头与审计行会各挂一个 id，而 `audit_log.request_id`
    是索引列，正是用来把它们串起来的。
    """
    if settings.identity_source != "trusted_headers":
        # 不看头：`disabled` 的含义是「这个进程不接受任何自报身份」，而不是「优先用别的来源、
        # 没有再退回头」。后一种写法会让一个未配真登录的部署悄悄接受头。
        raise UnauthorizedError(_DISABLED_IDENTITY_MESSAGE)

    tenant_id = _identity_value(request, TENANT_HEADER, _MISSING_IDENTITY_MESSAGE)
    user_id = _identity_value(request, USER_HEADER, _MISSING_IDENTITY_MESSAGE)

    # 从这里开始不再判任何「身份事实」：存在性、租户归属、在职状态、闭包与标签，全部由这一次
    # 展开裁决（`_load_user` 的 403 与离职的同句文案是唯一的判据来源）。
    view = principals_for_user(session, tenant_id=tenant_id, user_id=user_id)

    request_id = str(getattr(request.state, "request_id", "") or "")
    return ActorContext(
        tenant_id=tenant_id,
        actor_user_id=user_id,
        principal_view=view,
        request_id=request_id,
        session=session,
    )


def get_actor(request: Request, session: SessionDep) -> ActorContext:
    """端点侧的依赖包装：把 `resolve_actor` 挂到 FastAPI 的注入上。

    端点因此**拿不到**裸的身份头——它能拿到的只有 `ActorContext`。这是第 1 条「只有一处接缝」
    在类型层面的兑现：想绕过接缝，得先显式地去读 `request.headers`，那一行在 review 里看得见。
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
    "request_meta",
    "resolve_actor",
    "warn_trusted_identity",
]
