r"""登录判定：`(租户, 用户名, 口令)` → 一张现役会话。

本模块存在的**唯一理由**是它的次序与话术，不是它做的事——「查一行、比个哈希」谁都会写。
写歪的形状有四种，前三种都不报错：

**一、每支拒登都必须付同一次 scrypt。** `password_hash` 是**自描述**的串形
（`core/credentials.py`），校验一次就是 74ms 量级的 CPU。如果「用户不存在」那一支直接返回
（它不需要算任何东西），**响应时间本身就成了账号枚举器**——不存在的账号快、存在的账号慢，
这比任何错误消息都好用。所以本模块有一条铁律：**每一次拒登恰好跑一次 scrypt**，
有真哈希的那一支跑真哈希，其余跑 `DUMMY_PASSWORD_HASH`。「恰好一次」由
`tests/test_api_auth.py` 数 `verify_password` 的调用次数钉住，不只断状态码——
断状态码挡不住「少算一次」这种写法。

**二、六支凭据拒登逐字同句。** 租户查无 / 租户状态认不出 / 租户停用 / 用户名不存在 /
有账号无凭据 / 口令错六支共用 `_DENIED_MESSAGE`（判据是 `_deny` 与 `_deny_refused` 的
`reason=` 取值数，别照这句话数），且**不回显**用户名的任何片段（`error.message` 原样出到客户端）。
理由与 `services/retrieval/principals.py:_unknown_user` 同一条：能区分「这个人在不在」，
就已经是把名册交出去。

**三、停权那一支故意不同句，且排在口令校验之后。** 这一条与第二句看着矛盾，其实是一件事的两半：
次序是「先验口令，再判这行还能不能用」，所以只有**已经证明自己知道口令的人**才听得到
「账号已停用」——他不属于枚举者，他是本人或已沦陷的凭据，而后一种情况下运维要给出的恰好是
「找管理员」而不是「再试一次」。把停权判据提到口令之前会同时坏掉两件事：
给枚举器开一个不需要口令的口子；以及让「任何人凭一个用户名就能吊销那个人的会话」成立
（撤销若写在拒绝路径上就是这个下场，见下面第四条），那是拒绝服务而不是安全。

**四、停权那一支不做「顺手撤销现役会话」——这一句是对 2026-12-16 用户裁定的一处实现位置调整，
必须写明，否则后来人会以为它在工作。** 裁定是「拒登 + 撤销现役会话」，前半句在这里兑现；
后半句**落在写停权的那一刻**（步 C' 的用户停用端点与步 D'）。两条理由，一条是机制、一条是语义，
缺一条这个挪动都不成立：

*机制*：`core/db_sync.py:get_session` 在异常路径上回滚，而这件事有用例钉着
（`tests/test_core_db_sync.py::test_a_failing_request_rolls_the_flushed_write_back`）——
所以登录期任何写在 `raise` 之前 flush 过都会**随异常一起消失**。要让它持久只有两条路：
给 HTTP 侧开第三处提交点（翻案规矩 5，本步明令不做），或让端点对这一支**不抛而是 return**
`error_envelope`。后者今天不红任何闸——`tests/test_api_docs.py` 的错误码对拍按
**全局声明集合**比（`test_the_error_tables_covers_every_declared_code`），不按端点追可达性；
而「不红任何闸」正是不能选它的理由：它把「401 怎么产出」劈成 raise 与 return 两种机制，
而其中一种没有任何东西在钉着。

*语义*：更要紧的是，**登录期撤销在时间上就是错的**。一个已经离职的人不会再来登录，
所以「等他自己来敲门时撤掉」这条通路对绝大多数离职者一次都不会触发；真正需要撤销的时刻是
管理员把 status 改成 `left` 的那一刻，而那一刻是一发会正常提交的 200。把撤销写在那里，
它才第一次真的去做它该做的事。**代价仍然要点名**：库里会留着「停权者的一张现役票」到自然过期，
今天兜住它的是读侧——`principals_for_user` 对四档停权逐次重判并回 403，那张票打到的
每个业务端点都是空的。所以撤销是**账面整洁 + 纵深**，不是承重墙。
`sessions.py` 这一格因此**不交付批量撤销**——一个只有「未来的调用方」的库函数，
正是本轮点名要销的那笔债（台账 §8 R2）。

于是本模块也是 2026-12-15 步 A'-3b 那笔「离职什么时候判」的裁决落点：读侧早就对
`left` / `disabled` / `left_at` / `deleted_at` 四档停权，这里把同一个判定**前移到登录期**，
「离职即失权」从在册禁令改口为已兑现（限登录这一侧）。
`services/acl/grants.py:add_grant` 仍**不补**第二份判据——判据只住在 `services/acl`（规矩 2），
本模块判的是「能不能进来」不是「能看什么」。

时钟与提交沿用本包纪律：过期判据用应用侧 `utc_now()`（`sessions.py` 模块头末段），
全程**只 flush**，提交点是 HTTP 层的 `get_session` teardown（规矩 5）。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, NoReturn

from sqlalchemy import String, cast, func, select

from kb.core.credentials import DUMMY_PASSWORD_HASH, verify_password
from kb.core.errors import AccountStoppedError, InvalidCredentialsError
from kb.core.logging import get_logger
from kb.db.models import Tenant, User
from kb.db.models.enums import TenantStatus, UserStatus
from kb.services.auth.audit import LOGIN_ACTION, record_auth_event
from kb.services.auth.sessions import IssuedSession, issue_session

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

logger = get_logger(__name__)

#: 六支凭据拒登共用的一句话。措辞刻意不指认「哪一半不对」，也不含用户名的任何片段，
#: 也**不含租户字样**——把「租户」写进文案等于宣布「这一支是租户那一半错了」，
#: 而六支合并的全部意义就是让客户端分不出是哪一支。
_DENIED_MESSAGE = "用户名或口令不正确"

#: 停权那一族共用的一句话（四条痕迹 `left` / `disabled` / `left_at` 非空 / `deleted_at` 非空，
#: 再加一档「`status` 的值认不出」的兜底，见 `_stop_reason`）。
#: 与上面那句分开是**承重**的，理由见模块头第三条；这几档之间不分开是因为
#: 「停用」与「离职」对当事人是同一个动作（找管理员），差异只在我们看得见——
#: 差异进结构化日志，不进响应。
_STOPPED_MESSAGE = "账号已停用，请联系管理员"

#: 停权判定。**与 `services/retrieval/principals.py` 那一族同向而不同处**：
#: 那边判「还能不能展开主体」（403），这边判「还能不能再进来」（401）。
#: 两份判据今天恰好覆盖同一批列，将来会分叉（读侧要加闭包与标签，登录期不加）——
#: 合并成一处的代价是「403 那一族被登录端点复用」，那等于把 ACL 判据搬出 `services/acl`。
_STOPPED_STATUSES = (UserStatus.LEFT.value, UserStatus.DISABLED.value)
_KNOWN_STATUSES = frozenset(member.value for member in UserStatus)
_KNOWN_TENANT_STATUSES = frozenset(member.value for member in TenantStatus)

#: `user.role` **不在这里判**：「够不够格改权限」归 `services/acl/guards.py`，
#: 登录只判「进不进得来」。把角色读进这一层就是第二份真值来源。


@dataclass(frozen=True, slots=True)
class AuthenticatedPrincipal:
    """验通过的坐标 + 刚签发的票。

    这里**没有** `display_name` / `role`：登录响应体只有两格（`expires_at` 与 `csrf_token`），
    界面上要身份就去调 `GET /v1/whoami`。少带一格就少一处「按响应字段名做差分」的面。
    """

    tenant_id: int
    user_id: int
    session: IssuedSession


@dataclass(frozen=True, slots=True)
class _TenantRow:
    id: int
    status: str


@dataclass(frozen=True, slots=True)
class _UserRow:
    id: int
    status: str
    left_at: datetime | None
    deleted_at: datetime | None
    password_hash: str | None


def _read_tenant(session: Session, slug: str) -> _TenantRow | None:
    """窄读 `tenant`：只取 id 与 `status` 的原始串。

    `status` 走 `cast(..., String)`（规矩 11）——整实体加载在 SQLite 上会于行加载期抛裸
    `LookupError`（→ 用户侧 500），在真 MySQL 上由 `mysql.ENUM` 把成员外的值**静默折成空串**，
    于是那行既不等于 `active` 也不等于 `suspended`，走进「谁都不匹配」而零报错。
    `tenant` **没有** `deleted_at`：这张表不走软删，别照 `user` 抄那一支。

    `slug` 两侧 `lower()` 与 `username` 同一族理由（MySQL 的 `utf8mb4_0900_ai_ci` 折叠大小写而
    SQLite 区分）。两引擎同形优先于「少写一次函数」。
    """
    row = session.execute(
        select(Tenant.id, cast(Tenant.status, String()).label("status")).where(
            func.lower(Tenant.slug) == slug.lower()
        )
    ).one_or_none()
    if row is None:
        return None
    return _TenantRow(id=int(row.id), status=str(row.status))


def _read_user(session: Session, *, tenant_id: int, username: str) -> _UserRow | None:
    """窄读 `user` 的五列：`id / status / left_at / deleted_at / password_hash`。

    **逐列取，不 `select(User)`**（规矩 11，`status` 是枚举列）。

    谓词是 `tenant_id` 等值 + `LOWER(username)`。后者在 MySQL 上用不上
    `uq_user_tenant_username` 的第二段，索引退化成「按 `tenant_id` 前缀扫该租户的用户」——
    这是**已知且接受**的代价：登录是低 QPS 端点，而同一发请求里那 74ms 的 scrypt 比一次
    租户内索引扫描贵几个量级。换回索引的写法是让两引擎的等值语义不同形，那笔账更贵。
    口径的 canonical 在 `rules/http-entry.md` 的「自建登录与服务端会话」那一节，
    真库读数在 `tests/test_auth_mysql.py`。

    命中多行在结构上不可能（那条唯一键就是它），所以 `one_or_none()` 是诚实的：
    真出现多行说明键被绕过，那该炸成 `MultipleResultsFound`（→ 500 + 日志），
    而不是被 `.first()` 静默挑一行——挑中的那一行决定了后面验哪个口令。
    """
    row = session.execute(
        select(
            User.id,
            cast(User.status, String()).label("status"),
            User.left_at,
            User.deleted_at,
            User.password_hash,
        ).where(
            User.tenant_id == tenant_id,
            func.lower(User.username) == username.lower(),
        )
    ).one_or_none()
    if row is None:
        return None
    return _UserRow(
        id=int(row.id),
        status=str(row.status),
        left_at=row.left_at,
        deleted_at=row.deleted_at,
        password_hash=None if row.password_hash is None else str(row.password_hash),
    )


def authenticate(
    session: Session,
    *,
    tenant_slug: str,
    username: str,
    password: str,
    ttl_seconds: int,
    request_id: str = "",
    ip: str | None = None,
    user_agent: str | None = None,
) -> AuthenticatedPrincipal:
    """五步，次序是本格的全部价值。

    1. 窄读租户：不存在 / 状态认不出 / 非 `active` → 同句 401（跑 dummy scrypt）。
    2. 窄读用户：不存在 / 有账号无凭据 → 同句 401（跑 dummy）；口令错 → 同句 401（跑真哈希）。
    3. 停权（四条痕迹 + 值认不出那一档兜底）→ **另一句话**的 401（`account_stopped`）。
       排在口令之后，理由见模块头第三条。
    4. 签发票据（`sessions.issue_session`）。
    5. 写审计。**只有到这一步才落 `audit_log`**——失败的不对称是刻意的，见 `audit.py` 模块头。

    `tenant_slug` / `username` 在这里 strip：两端空白在两个 collation 下都是「同一个账号」的
    写法之一，归一化属输入形状（`api/identity.py` 对身份头同口径），而不是「用户名的一部分」。
    空串不在这里特判——它会走到第 2 步与真哈希比一次，拒登照样付满一次 scrypt。

    空口令同样没有特判：「不许给空口令建凭据」属建号侧（步 C' 的端点与步 D' 的 CLI），
    在这里加一条 if 只会让空口令比错口令**快**，而快就是可枚举。
    """
    slug = tenant_slug.strip()
    login_name = username.strip()

    # ---- 1. 租户 ----
    tenant = _read_tenant(session, slug)
    if tenant is None:
        # 不区分「租户不存在」与「租户停用」：前者是一个可枚举的坐标（公司名），
        # 后者在这里也不需要单独一句话——被停用的租户没有可登录的成员。
        _deny(password, reason="tenant_absent", tenant_slug=slug)
    if str(tenant.status) not in _KNOWN_TENANT_STATUSES:
        # 认不出的值停权而不是放行：这一列决定「这个租户还开不开」，猜错的代价是继续放人进来。
        # 真 MySQL 上成员外的值会**静默折成空串**（规矩 11），空串正好落进这一支。
        _deny(password, reason="tenant_status_unrecognized", tenant_slug=slug)
    if str(tenant.status) != TenantStatus.ACTIVE.value:
        _deny(password, reason="tenant_suspended", tenant_slug=slug, tenant_id=tenant.id)

    tenant_id = int(tenant.id)

    # ---- 2. 用户与口令 ----
    user = _read_user(session, tenant_id=tenant_id, username=login_name)
    if user is None:
        # 这一支照样跑一次 scrypt（模块头第一条）：`DUMMY_PASSWORD_HASH` 是合法的现行串形，
        # 所以它与真校验同价。那枚常量写成垃圾串的下场是 `tests/test_core_credentials.py` 红。
        _deny(password, reason="user_absent", tenant_slug=slug, tenant_id=tenant_id)
    if user.password_hash is None:
        # 「有账号无凭据」是合法中间态：建行与写口令属步 C' / 步 D'（`db/models/identity.py`
        # 那一列的可空判定）。这句话不能读成「该账号不存在」，也不能读成「口令不对」，
        # 所以它只进日志；对客户端它与其余五支逐字同句。
        _deny(
            password,
            reason="no_credential",
            tenant_slug=slug,
            tenant_id=tenant_id,
            user_id=user.id,
        )

    password_ok = verify_password(password, user.password_hash)
    if not password_ok:
        # 真哈希已经算过，不再补 dummy：两支的开销天然相等（模块头第一条要的是「恰好一次」，
        # 不是「两次」）。
        _deny_refused(reason="bad_password", tenant_slug=slug, tenant_id=tenant_id, user_id=user.id)

    user_id = int(user.id)

    # ---- 3. 停权（四条痕迹 + 值认不出那一档兜底）----
    reason = _stop_reason(user)
    if reason is not None:
        logger.warning(
            "auth_login_denied",
            reason=reason,
            tenant_slug=slug,
            tenant_id=tenant_id,
            user_id=user_id,
        )
        raise AccountStoppedError(_STOPPED_MESSAGE)

    # ---- 4. 发票 ----
    issued = issue_session(session, tenant_id=tenant_id, user_id=user_id, ttl_seconds=ttl_seconds)

    # ---- 5. 审计 ----
    record_auth_event(
        session,
        tenant_id=tenant_id,
        actor_id=user_id,
        action=LOGIN_ACTION,
        request_id=request_id,
        ip=ip,
        user_agent=user_agent,
        target_id=str(issued.session_id),
        detail={"expires_at": issued.expires_at.isoformat()},
    )

    return AuthenticatedPrincipal(tenant_id=tenant_id, user_id=user_id, session=issued)


def _stop_reason(user: _UserRow) -> str | None:
    """把停权折成**五个原因码之一**（给日志），不返回就是「还能进来」。

    前四个是账面写法（`deleted_at` / `left_at` / `status=left` / `status=disabled`），第五个是
    **值认不出**那一档的兜底。读侧同有一档：`services/retrieval/principals.py` 模块头那句
    「四条痕迹」数的也是账面写法，而它自己的第 3 条另有「认不出的 `status` 停权」——
    两侧因此都是「四条痕迹 + 一档兜底」，别把「四」读成上限。
    优先级是刻意的：`deleted_at` 先于 `left_at` 先于 `status`。理由是三种写法的**成因**不同
    （删除是墓碑、离职是时间戳、停用是档位），运维要看的是「这行被谁怎么停的」；
    对客户端五者共用一句话，所以这里不需要为「不可枚举」做任何折让。
    """
    if user.deleted_at is not None:
        return "deleted"
    if user.left_at is not None:
        return "left"
    if user.status in _STOPPED_STATUSES:
        return f"status_{user.status}"
    if user.status not in _KNOWN_STATUSES:
        # 认不出的 status 停权，与 `principals._load_user` 同一方向：这一列决定「还在不在」，
        # 猜错的代价是让一个已经不在的人继续登得进来。
        return "status_unrecognized"
    return None


def _deny(
    password: str,
    *,
    reason: str,
    tenant_slug: str,
    tenant_id: int | None = None,
    user_id: int | None = None,
) -> NoReturn:
    """拒登（**还没算过** scrypt 的那些支）：先付一次 dummy，再抛那一句。

    `password` 的唯一用途是喂给 `verify_password`——它不进 `detail`、不进日志、
    不进异常对象。签名上收着它而不是收着它的哈希，正是因为「算一次但不看结果」这件事
    必须在代码里显形：写成 `_deny(reason=…)` 的下场是有人删掉那次调用（它看着像多余的），
    而删掉的后果是响应时间变成枚举器（模块头第一条）。

    返回类型是 `NoReturn` 而不是 `None`：调用点靠它做控制流（`if user is None: _deny(...)`
    之后还要用 `user`），标成 `None` 会让类型检查器要求后面补一句「这里到不了」，
    而人写的「这里到不了」正是日后改错次序时最安静的一种失效。
    """
    verify_password(password, DUMMY_PASSWORD_HASH)
    _deny_refused(reason=reason, tenant_slug=tenant_slug, tenant_id=tenant_id, user_id=user_id)


def _deny_refused(
    *, reason: str, tenant_slug: str, tenant_id: int | None = None, user_id: int | None = None
) -> NoReturn:
    """拒登的后半句：结构化日志留原因，响应体只给同一句话。"""
    logger.warning(
        "auth_login_denied",
        reason=reason,
        tenant_slug=tenant_slug,
        tenant_id=tenant_id,
        user_id=user_id,
    )
    raise InvalidCredentialsError(_DENIED_MESSAGE)


__all__ = ["AuthenticatedPrincipal", "authenticate"]
