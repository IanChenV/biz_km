"""`services/acl` 内部共用的入参守卫，以及授权写侧的角色闸。

为什么要单独一个文件而不是各写一份：这一层有两个入口会拿同样的坐标
（`index_state.read_acl_index_state` 读物化结果、`materialize.materialize_document_acl` 写物化
结果），两边对「tenant_id / document_id 长什么样」的判断必须**逐字相同**。分两处写迟早分叉，
而分叉的形状是「一侧收下 0、另一侧拒」——那正好绕过了谓词里的租户条件。

为什么这里的报错是 `ValidationError`（422）而 `workers/checks.py` 的是裸 `ValueError`：
worker 那几个入口只被常驻循环与 runner 调用，坏入参是我们自己的代码写错，不需要 HTTP 形状；
ACL 这一层将来会被后台 REST 直接调（改档位、加授权），「id 不是正整数」在那条路上是
**用户提交的内容**，必须是 422 而不是 500。两处都对，别互相抄。

**2026-12-13 步 Q 起这里多一件职责：角色闸。** 分界是两句话——「这个人是不是本租户的成员」归
`api/identity.py`（它在依赖里就已经判完了，端点拿到的 `ActorContext` 是既成事实），
「这个成员**够不够格改授权**」归这里。闸放服务层而不放端点：`services/acl` 是权限判定的唯一
住处（CLAUDE.md 规矩 2），三个写端点各调一次 `require_grant_admin` 就漏不了，而放端点侧则是
「新增第四个授权端点时忘写那一行」——忘写的形状是 **200 而不是 403**，零报错。

**2026-12-14 步 AC 起这里有两枚闸，但角色读只有一份。** `require_document_admin` 是软删那枚端点的
闸：放行集与授权端点相同，**话术不同**——删文档的人听到「无权修改文档授权」是把两件事顶成一件
（规矩 10 在话术这一面的形状）。抽出来的内部件叫 `_require_role`，窄列 + 自己 `UserRole(...)`
那段判定**全仓只有这一处**：复制成两份就是两个真值来源，而这两份不会同时变红——改了 A 忘了 B，
表现是「同一句脏值在授权侧 403、在删除侧 500」，要两枚端点各撞一次才看得见。
两枚闸传的是**同一枚常量** `_ADMIN_ROLES` 而不是各写一份字面量，理由同向：今天它们确实同集，
真要分叉（`dept_admin` 那条范围判定落地时就会）得改这枚常量，那是一次显式的、要过 review 的
扩权动作，而不是「顺手把另一枚的集合改一改」。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import String, cast, select

from kb.core.errors import PermissionDeniedError, ValidationError
from kb.db.models import User
from kb.db.models.common import BIGINT_SIGNED_MAX
from kb.db.models.enums import UserRole

if TYPE_CHECKING:
    from sqlalchemy.orm import Session


def positive_id(value: object, *, name: str) -> None:
    """租户 id、文档 id、主体 id 只可能是已落库的正整数，且不超过 BIGINT 上限。

    `bool` 单独挡：它是 `int` 的子类，不挡就会把 `tenant_id=True` 安静当成租户 1——
    而这一层的谓词靠 `tenant_id` 做隔离，猜错租户不是报错而是读到别人的授权。
    与 `principals.principal_ref`、`workers/handlers.py:require_job_id` 同一口径。

    **上界也在这里判，不只判「正」。** 理由是 2026-12-13 实测的那条反直觉形状：越界的 id
    在 SQLite 绑定参数期就抛 `OverflowError`（从 `cursor.execute`，不在 `AppError` 映射表里
    ⇒ 用户侧 500），真 MySQL 上是哪种下场仍未验。HTTP 侧那一层（`api/acl.py` 的 `le=`、
    `api/fields.py:RequestId`、`api/identity.py:_identity_value`）挡的是**这次请求**，挡不住
    服务层的直调方（本轮步 C' 的名册写端、运维脚本都绕过 pydantic；2026-12-15 之前这里点名的是
    「P7 通讯录回调」，那一族随三家 IM 整族作废）。上界的唯一真值住在
    `db/models/common.py:BIGINT_SIGNED_MAX`，此处只 import 不另写常数。
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{name} 应为整数，收到 {type(value).__name__}")
    if value <= 0:
        raise ValidationError(f"{name} 必须为正整数，收到 {value}")
    if value > BIGINT_SIGNED_MAX:
        raise ValidationError(f"{name} 超出 id 的取值范围")


#: 两枚闸共用的放行角色。**`dept_admin` 刻意不在这里**：它的语义是「只管本部门那份」，需要一条
#: 「这篇文档归哪个部门」的范围判定，而闸手里只有「调用者是谁」。放行它等于把部门管理员
#: 直接升成全局管理员——那是**扩权**，且是放行时看不出、只有越权事后才看得见的那一种。
#: 范围判定属下一轮，已写进 `.claude/rules/acl.md` 的未收口项。
#:
#: `auditor` 同理不在：它的既有语义是「读审计」，从没承诺过能改授权或删文档。
#:
#: **名字不带闸名是有意的**：它今天被两枚闸共读，命名成 `_GRANT_ADMIN_ROLES` 会让「删除侧也读它」
#: 看着像串用，于是下一个人更可能复制一份自己的集合出来——那正是本文件要挡的那两个真值来源。
#: 两枚闸真要分叉时，改这枚常量是一次显式的扩权动作（会同时改到两枚端点，过一次 review），
#: 而不是「顺手把另一枚的集合改一改」。
_ADMIN_ROLES: frozenset[UserRole] = frozenset({UserRole.KB_ADMIN, UserRole.SUPER_ADMIN})

#: 闸内三种失败共用一句话。「查无此人」与「角色不够」与「角色列里躺着读不懂的值」若是三种话术，
#: 调用方就能拿响应文案**枚举租户内的角色分布**——那与本轮刻意挡住的
#: 可枚举性同形（`api/identity.py` 定案 5 把「跨租户」与「不存在」并成同句是同一条理由）。
#: 真正的区分只进 `detail`，走 `register_error_handlers` 那句 `logger.warning`
#: 与 worker 侧的 `last_error`（规矩 10：不静默，但对运维可见与对客户端可见是两件事）。
#:
#: **这一句与身份层那句不同**（`用户不存在或不属于当前租户`），别把它读成「与身份层四种下场同句」：
#: 身份层先跑，已保证这个人属于本租户且未停权未软删，所以经 HTTP 只有 `insufficient_role` 与
#: 脏 `user.role` 的 `unrecognized_role` 两支可达，`unknown_user` 是给不走 `ActorDep` 的调用方
#: （本轮步 C' 的名册写端、步 D' 的 `processes/bootstrap.py`、运维脚本）留的——2026-12-15 之前
#: 这里点名的是「P7 回调」，回调一族随三家 IM 整族作废，而「有人绕过 `ActorDep` 直调」这个形状没变。
#: 两族分开报是刻意的——「你是不是本租户的人」与「你够不够格」是两件事，
#: 合成一句运维就分不清该加人还是该改角色。不可枚举性靠的是**闸内同句** + **闸排在文档读之前**
#: 这个次序，不靠与身份层同句。用例：`tests/test_api_acl.py` 的
#: `test_the_gate_answers_before_the_document_exists` 与 `test_missing_identity_is_401_...`。
_NOT_GRANT_ADMIN_MESSAGE = "该用户无权修改文档授权"

#: 删除侧的话术。**它与上面那句不是一句**，而两枚闸共用同一套 `detail.reason` 词汇——
#: 分开的是「对客户端说了什么」，不是「我们自己知道什么」。把「无权修改文档授权」回给一个想删
#: 文档的人，运维会去翻 `acl_grant` 表并在那里找不到原因（规矩 10：话术互相顶替与静默同族）。
#: 反过来若不新造 reason 名，是因为 `unknown_user` / `insufficient_role` / `unrecognized_role`
#: 三种成因在两枚闸上确实是同一件事；两套词汇只会让不可枚举性多维护一份对照表。
_NOT_DOCUMENT_ADMIN_MESSAGE = "该用户无权删除文档"


def require_grant_admin(session: Session, *, tenant_id: int, user_id: int) -> None:
    """这个人有没有资格改某篇文档的授权。没有则 403。

    判定本体住在 `_require_role`——窄列怎么读、为什么先过 `positive_id`、三种失败为什么同句、
    与身份层怎么分工，逐条写在那一处。这一枚只带自己的放行集与话术；删除侧的姊妹闸见
    `require_document_admin`，它读的是同一个角色来源。
    """
    _require_role(
        session,
        tenant_id=tenant_id,
        user_id=user_id,
        allowed=_ADMIN_ROLES,
        message=_NOT_GRANT_ADMIN_MESSAGE,
        gate="grant_admin",
    )


def require_document_admin(session: Session, *, tenant_id: int, user_id: int) -> None:
    """这个人有没有资格软删一篇文档。没有则 403。

    **它是 `require_grant_admin` 的姊妹，不是它的别名**：放行集相同、内部角色读相同（同一枚
    `_ADMIN_ROLES`、同一个 `_require_role`），只有话术不同。为什么不复用那枚闸、以及为什么
    两枚闸背后只有一份角色读，理由在模块 docstring。

    为什么删除设闸而详情/列表不设——**这条不对称是判定，不是漏了**：用户裁的是读端可见性 =
    租户边界；删除的动作面比「读到一篇文档的元数据」大得多，它冻结导入链路、把本篇仍 pending 的
    作业判死、让这篇文档在**引用层**立刻引不出（`retrieval/citations_rows.live_titles` 的
    `deleted_at IS NULL`，`/v1/search` 的命中一律过 `load_citations`，所以那句话在替身级就可证。
    **索引侧的行不动**——`removal.py` 口径四写清了它证的是引用层谓词而不是索引删除），
    且今天没有撤销端点（回收站属后续轮）。日后若把角色闸也加到读端，
    要连带回答「上传者为什么读不到自己那篇」并改 `docs/api.md` 的可达码表，那是另一个裁决。

    **调用点必须排在任何 document 读之前**：非管理员拿一个不存在的 `document_id` 要得到 403 而不是
    404。这是全仓第一处刻意让「软删」与「不存在」在 HTTP 面上分叉的端点（详情把两者并成同一句
    404），所以那道闸同时是**分叉的前置条件**——读排在前头时，404 与 403 的先后本身就在报告
    「这篇存在」，把不可枚举性从写侧让渡了出去。
    """
    _require_role(
        session,
        tenant_id=tenant_id,
        user_id=user_id,
        allowed=_ADMIN_ROLES,
        message=_NOT_DOCUMENT_ADMIN_MESSAGE,
        gate="document_admin",
    )


def _require_role(
    session: Session,
    *,
    tenant_id: int,
    user_id: int,
    allowed: frozenset[UserRole],
    message: str,
    gate: str,
) -> None:
    """两枚角色闸共用的那一次角色读。全仓读 `user.role` 的唯一通路。

    **形状照 `materialize._read_document_facts`**：`select(cast(User.role, String()))` 取窄列，
    不 `session.get(User, …)`。理由是规矩 11——枚举列的读下场**分方言两种**：SQLite 在
    **行加载期**抛裸 `LookupError`，而 `core/errors.py` 只映射 `AppError`，于是「DBA 手工往 role
    列塞了一个新值」会变成用户侧 500；MySQL 那不抛、静默折成空串（机制在 `ingest_job.status`
    上量过，本列未单独实测，见 `rules/acl.md`）。窄列 + 自己 `UserRole(...)` 把**两支**意外都变成
    一条**可归因的 403**（`unrecognized_role` 进 detail），且顺手避开加载整行带来的 `phone_digest`
    等无关列。

    与身份层的分工：那层判「你是谁」（401/403 的**存在性**），这里只判「够不够格」。
    所以这里**不重复** `status` / `left_at` 那套裁决（`api/identity.py` 口径：绝不重复查询层
    已做过的裁决），只把软删放进 WHERE 谓词——不是「再判一次」，而是「那行在本闸眼里不存在」，
    与缺行走同一支。

    `user_id` 与 `tenant_id` 先过 `positive_id`：谓词靠 `tenant_id` 做隔离，放过 0 或负数不会报错，
    只会**恰好匹配不到行**而报 403——把客户端笔误说成权限问题。

    `message` 与 `gate` 由调用点传入，本函数不猜：话术是对客户端的，`gate` 是对运维的，
    两者必须同源同批，否则会出现「文案说授权、日志说删除」这种只有查现场才能分开的错位。
    """
    positive_id(tenant_id, name="tenant_id")
    positive_id(user_id, name="user_id")

    row = session.execute(
        select(cast(User.role, String()).label("role")).where(
            User.id == user_id,
            User.tenant_id == tenant_id,
            User.deleted_at.is_(None),
        )
    ).one_or_none()
    if row is None:
        raise _refused(message, gate, "unknown_user", user_id=user_id)
    raw_role = str(row.role)
    try:
        role = UserRole(raw_role)
    except ValueError:
        # 不回显 raw_role 到 message：那是库里存的东西，不是客户端能改的参数
        raise _refused(message, gate, "unrecognized_role", user_id=user_id) from None
    if role not in allowed:
        raise _refused(message, gate, "insufficient_role", user_id=user_id)


def _refused(message: str, gate: str, reason: str, *, user_id: int) -> PermissionDeniedError:
    """造那条 403。`reason` 两枚闸共用一套词汇，`gate` 说清是谁拒的。

    `gate` 那一键不是装饰：HTTP 侧那句日志是
    `logger.warning("app_error", code=exc.code, detail=exc.detail)`（`core/errors.py:134`），
    **不带 message**。所以两枚闸在同 reason 上的日志若少了 `gate`，就是逐字节相同的一串——
    「谁拒的」只能靠猜。worker 侧同样靠它：`last_error` 折的也是 detail
    （`workers/runner.py:_failure_text`）。区分只进日志、不进响应体，这是「对运维可见」
    与「对客户端可见」两件事的既有分层。
    """
    return PermissionDeniedError(
        message,
        detail={"reason": reason, "user_id": user_id, "gate": gate},
    )


__all__ = ["positive_id", "require_document_admin", "require_grant_admin"]
