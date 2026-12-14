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
    服务层的直调方（P7 通讯录回调、运维脚本都绕过 pydantic）。上界的唯一真值住在
    `db/models/common.py:BIGINT_SIGNED_MAX`，此处只 import 不另写常数。
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{name} 应为整数，收到 {type(value).__name__}")
    if value <= 0:
        raise ValidationError(f"{name} 必须为正整数，收到 {value}")
    if value > BIGINT_SIGNED_MAX:
        raise ValidationError(f"{name} 超出 id 的取值范围")


#: 放行角色。**`dept_admin` 刻意不在这里**：它的语义是「只管本部门那份」，需要一条
#: 「这篇文档归哪个部门」的范围判定，而本函数手里只有「调用者是谁」。放行它等于把部门管理员
#: 直接升成全局管理员——那是**扩权**，且是放行时看不出、只有越权事后才看得见的那一种。
#: 范围判定属下一轮，已写进 `.claude/rules/acl.md` 的未收口项。
#:
#: `auditor` 同理不在：它的既有语义是「读审计」，从没承诺过能改授权。
_GRANT_ADMIN_ROLES: frozenset[UserRole] = frozenset({UserRole.KB_ADMIN, UserRole.SUPER_ADMIN})

#: 闸内三种失败共用一句话。「查无此人」与「角色不够」与「角色列里躺着读不懂的值」若是三种话术，
#: 调用方就能拿响应文案**枚举租户内的角色分布**——那与本轮刻意挡住的
#: 可枚举性同形（`api/identity.py` 定案 5 把「跨租户」与「不存在」并成同句是同一条理由）。
#: 真正的区分只进 `detail`，走 `register_error_handlers` 那句 `logger.warning`
#: 与 worker 侧的 `last_error`（规矩 10：不静默，但对运维可见与对客户端可见是两件事）。
#:
#: **这一句与身份层那句不同**（`用户不存在或不属于当前租户`），别把它读成「与身份层四种下场同句」：
#: 身份层先跑，已保证这个人属于本租户且未停权未软删，所以经 HTTP 只有 `insufficient_role` 与
#: 脏 `user.role` 的 `unrecognized_role` 两支可达，`unknown_user` 是给不走 `ActorDep` 的调用方
#: （P7 回调、脚本）留的。两族分开报是刻意的——「你是不是本租户的人」与「你够不够格」是两件事，
#: 合成一句运维就分不清该加人还是该改角色。不可枚举性靠的是**闸内同句** + **闸排在文档读之前**
#: 这个次序，不靠与身份层同句。用例：`tests/test_api_acl.py` 的
#: `test_the_gate_answers_before_the_document_exists` 与 `test_missing_identity_is_401_...`。
_NOT_GRANT_ADMIN_MESSAGE = "该用户无权修改文档授权"


def require_grant_admin(session: Session, *, tenant_id: int, user_id: int) -> None:
    """这个人有没有资格改某篇文档的授权。没有则 403。

    **全仓第一次读 `user.role`**，因此形状照 `materialize._read_document_facts`：
    `select(cast(User.role, String()))` 取窄列，不 `session.get(User, …)`。理由是规矩 11——
    枚举列的读下场**分方言两种**：SQLite 在**行加载期**抛裸 `LookupError`，而 `core/errors.py`
    只映射 `AppError`，于是「DBA 手工往 role 列塞了一个新值」会变成用户侧 500；MySQL 那支
    不抛、静默折成空串（机制在 `ingest_job.status` 上量过，本列未单独实测，见
    `rules/acl.md`）。窄列 + 自己 `UserRole(...)` 把**两支**意外都变成一条**可归因的 403**
    （`unrecognized_role` 进 detail），且顺手避开加载整行带来的 `phone_digest` 等无关列。

    与身份层的分工：那层判「你是谁」（401/403 的**存在性**），这里只判「够不够格」。
    所以这里**不重复** `status` / `left_at` 那套裁决（`api/identity.py` 口径：绝不重复查询层
    已做过的裁决），只把软删放进 WHERE 谓词——不是「再判一次」，而是「那行在本闸眼里不存在」，
    与缺行走同一支。

    `user_id` 与 `tenant_id` 先过 `positive_id`：本函数的谓词靠 `tenant_id` 做隔离，
    放过 0 或负数不会报错，只会**恰好匹配不到行**而报 403——把客户端笔误说成权限问题。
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
        raise _not_grant_admin("unknown_user", user_id=user_id)
    raw_role = str(row.role)
    try:
        role = UserRole(raw_role)
    except ValueError:
        # 不回显 raw_role 到 message：那是库里存的东西，不是客户端能改的参数
        raise _not_grant_admin("unrecognized_role", user_id=user_id) from None
    if role not in _GRANT_ADMIN_ROLES:
        raise _not_grant_admin("insufficient_role", user_id=user_id)


def _not_grant_admin(reason: str, *, user_id: int) -> PermissionDeniedError:
    return PermissionDeniedError(
        _NOT_GRANT_ADMIN_MESSAGE,
        detail={"reason": reason, "user_id": user_id},
    )


__all__ = ["positive_id", "require_grant_admin"]
