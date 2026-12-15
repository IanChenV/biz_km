"""查询期的主体展开：闭包表 + 标签归属 → 一次检索可用的主体集合。

`services/acl/principals.py` 的 `user_principal_refs` 刻意不做展开（它只负责拼串，
每次检索都 join 闭包表不划算），并把展开这件事明确交给 P4 检索链路。它还有第二个
口径必须在这里补上：**它不含 `everyone:*`**。PUBLIC 文档在索引里的唯一主体就是
`everyone:*`，直接拿 `user_principal_refs` 的结果检索会让全员可见的文档一条都召不回
——不报错、只是查不到，是最难发现的那类失效。

「范围只能收窄，不能放宽」的落点在四处，逐条有用例：

- 软删的部门离开祖先链（闭包行残留也不授权）；
- 软删的标签不再授权；
- 离职/禁用/软删的用户直接停权（四条痕迹：`left_at` / `deleted_at` / `status=left` /
  `status=disabled`）；
- 角色不参与计算：`super_admin` 的 refs 与同部门普通会员**逐字相同**——
  CLAUDE.md 要求「无管理员调试绕过路径进生产」，绕过的形状就是在这里多并一个主体。

三条容易写错的口径：

1. **拼串只走 `acl.principal_ref`**。`document_acl` 的列与 Milvus 的 principals 数组是同一批
   串的两种载体，这里写一份 `f"dept:{id}"` 就会与索引侧的 `department:12` 永不相交——
   表现为「所有人都查不到」，而权限代码看起来是对的。
2. **本层自己补自反闭包行**。同步侧漏写 `(x, x, 0)` 时，只按 `ancestor_id` 查会得到
   「本部门的人看不见本部门文档」。正确性不能押在闭包表完整上，所以种子部门无条件并入。
3. **`user` 逐列读，认不出的 `status` 停权**。`select(User)` 的整体加载因
   `role / status / source` 三个 `enum_column` 在两种方言上是两种坏法（规矩 11）：SQLite
   在行加载期抛 `LookupError`（实测），脏一行就是这个人的每次检索 500；真 MySQL 不抛，
   静默折成空串（规矩 11 的 MySQL 那支）；`status` 走 `cast(..., String)` 取回后才能落到
   fail-closed 那条分支上。
   方向选停权不选放行：脏 `status` 换来越权比换到「这个人查不到」贵得多。但**用户可见文案
   与 `left` / `disabled` 同一句**——分成两句就让调用方能探测「这行数据脏了」，区分只进
   log-only 的 `detail`。本层其余四条查询（归属表 / 闭包表 / 判活 / 标签归属）只取整型 id 列，
   不经任何结果处理器，因此不存在同一档暴露面——日后若要读 `Tenant.status` 或
   `KnowledgeBase.status`，得按同一条规矩加 CAST。

查询条数是常数（不随部门深度或标签数量增长）：每条展开一次批量 `IN`，不做逐节点递归。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy import String, cast, select

from kb.core.errors import PermissionDeniedError
from kb.db.models import (
    Department,
    DepartmentClosure,
    DepartmentMembership,
    Label,
    LabelAssignment,
    User,
)
from kb.db.models.enums import PrincipalType, UserStatus
from kb.services.acl.principals import principal_ref

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

#: 员工「已经不在」的四种写法：`status` 的 left / disabled 两档、`left_at` 非空、`deleted_at` 非空。
#: 任一条命中即停权；反过来只判 `status` 会漏掉「行打了墓碑但 status 还是 active」。
#: 四种写法并存不是历史包袱而是**列各自的职责不同**（停用可逆、离职给出时刻、软删只打墓碑），
#: 而写侧今天是零生产写者（名册端点属 P7 步 C'）——所以下面这一族的判据必须按「库里是什么」写，
#: 不能按「谁写的」写。
_STOP_GRANTING_STATUSES = (UserStatus.LEFT.value, UserStatus.DISABLED.value)

#: 认得的 status 全集。不在这里的一律停权：`status` 是 `enum_column(UserStatus)`，
#: 读到枚举外的值时「当它是正常的在职」与「拒绝展开」之间只能选一个，选放行的话
#: 一条脏行就换来越权，而这条行看起来和普通行毫无区别。
_KNOWN_STATUSES = frozenset(member.value for member in UserStatus)

#: 与 `acl.principals.user_principal_refs` 的区别写在这里：那条不产出全员占位符。
_PUBLIC_REF = principal_ref(PrincipalType.EVERYONE)


@dataclass(frozen=True)
class PrincipalView:
    """一次主体展开的结果。

    `refs` 是检索要用的（升序去重元组，进 `ChunkVisibility`）；`dept_ids` / `label_ids`
    保留**原始 id**：后台要回答「他为什么看不到这篇」，只给拼好的串就得再反解一次。
    """

    user_id: int
    refs: tuple[str, ...]
    dept_ids: tuple[int, ...]
    label_ids: tuple[int, ...]


#: 「这个人不能再检索」的用户可见文案。`left` / `disabled` / 枚举外的脏值**共用这一句**：
#: 差异只在运维侧有意义（脏值要修数据，离职要移交接），而 403 的 message 会原样出到客户端。
#: 分成两句话就等于让调用方能用一次请求探测「这行的 status 是不是脏的」——那是把内部数据
#: 状态泄漏成差分响应，与「不存在」和「跨租户」必须同句是同一档理由。
#: 区分走 `AppError.detail`：`core/errors.py` 的 handler 只把 detail 写进日志，不进响应体。
_STOP_GRANTING_MESSAGE = "该用户已离职或停用，主体集合为空"


def _unknown_user() -> PermissionDeniedError:
    """「不存在」「跨租户」「已软删」共用一句话，否则用户 id 可被枚举。"""
    return PermissionDeniedError("用户不存在或不属于当前租户")


@dataclass(frozen=True)
class _UserFacts:
    """展开主体要读的 `user` 列，逐列取回而不是加载实体。

    `role` 故意不在这里：它是 `enum_column(UserRole)`，而角色**不参与**主体计算
    （`test_an_admin_gets_no_extra_principals` 钉的就是这条）。取回来只会多一个
    「脏 role 让这个人每次检索都 500」的入口。`primary_dept_id` 是身份边界的唯一出口，
    所以到此为止，调用方拿到的是值对象而不是 ORM 实例。
    """

    id: int
    primary_dept_id: int | None


def _load_user(session: Session, *, tenant_id: int, user_id: int) -> _UserFacts:
    """取一个人的事实列并裁决「还能不能展开主体」。

    **不** `select(User)`：`user` 表上 `role / status` 两列都是 `enum_column`，
    整体加载时行加载器会在**加载期**抛 `LookupError`（实测），一条脏行就把这个人的每次检索
    变成 500，而下面的 fail-closed 分支根本走不到；MySQL 那支换成静默空串（模块口径 3、
    规矩 11）。`status` 因此走 `cast(..., String)` 取回原始串；CAST 的输出只在 SQLite 上
    验过，MySQL 8.4 上未实测。
    """
    row = session.execute(
        select(
            User.id,
            User.primary_dept_id,
            cast(User.status, String()).label("status"),
            User.left_at,
            User.deleted_at,
        ).where(User.id == user_id, User.tenant_id == tenant_id)
    ).one_or_none()
    if row is None or row.deleted_at is not None:
        raise _unknown_user()
    raw_status = str(row.status)
    if raw_status not in _KNOWN_STATUSES:
        # 认不出来的 status 停权而不是放行：这一列决定「这个人还在不在」，
        # 猜错的代价是离职/收窄枚举后还能继续检索企业内容。
        # 文案与 left / disabled **同一句**（理由见 `_STOP_GRANTING_MESSAGE`），区分只进
        # detail——它是 log-only 的。不回显那个脏值本身：它来自库，而日志要的是「哪一行」
        raise PermissionDeniedError(
            _STOP_GRANTING_MESSAGE,
            detail={"reason": "unrecognized_status", "user_id": user_id},
        )
    if row.left_at is not None or raw_status in _STOP_GRANTING_STATUSES:
        # 与「不存在」分开一句话：离职是运维要主动处理的状态（回收任务、待办移交），
        # 而身份不可枚举只对「存在性探测」有意义
        raise PermissionDeniedError(
            _STOP_GRANTING_MESSAGE,
            detail={"reason": "departed", "user_id": user_id, "left_at": row.left_at is not None},
        )
    return _UserFacts(
        id=int(row.id),
        primary_dept_id=None if row.primary_dept_id is None else int(row.primary_dept_id),
    )


def _seed_department_ids(session: Session, *, tenant_id: int, facts: _UserFacts) -> tuple[int, ...]:
    """主部门与归属表的并集：`user.primary_dept_id` 由用户主档直给，归属表可能滞后。"""
    member_ids = set(
        session.scalars(
            select(DepartmentMembership.department_id).where(
                DepartmentMembership.tenant_id == tenant_id,
                DepartmentMembership.user_id == facts.id,
            )
        )
    )
    if facts.primary_dept_id is not None:
        member_ids.add(facts.primary_dept_id)
    return tuple(sorted(member_ids))


def _alive_ids(
    session: Session, *, tenant_id: int, model: type[Department] | type[Label], ids: tuple[int, ...]
) -> tuple[int, ...]:
    """批量判活：软删的行离开主体集，但**不**顺带把整条链判死（祖先仍在就是仍在）。"""
    if not ids:
        return ()
    alive = session.scalars(
        select(model.id).where(
            model.tenant_id == tenant_id,
            model.id.in_(ids),
            model.deleted_at.is_(None),
        )
    )
    return tuple(sorted(set(alive)))


def _department_ids(session: Session, *, tenant_id: int, seeds: tuple[int, ...]) -> tuple[int, ...]:
    """种子部门 + 其全部祖先，再滤掉软删的。

    `seeds` 无条件并入是「自反闭包行漏写也要看得见本部门」那条用例的落点；
    只查 `ancestor_id` 会漏掉自己。
    """
    if not seeds:
        return ()
    ancestors = set(
        session.scalars(
            select(DepartmentClosure.ancestor_id).where(
                DepartmentClosure.tenant_id == tenant_id,
                DepartmentClosure.descendant_id.in_(seeds),
            )
        )
    )
    every = ancestors | set(seeds)
    return _alive_ids(session, tenant_id=tenant_id, model=Department, ids=tuple(every))


def _label_ids(
    session: Session, *, tenant_id: int, user_id: int, dept_ids: tuple[int, ...]
) -> tuple[int, ...]:
    """用户标签与所在部门（含祖先）的标签并集；标签本体软删的不算。

    方向只有一个：标签打在**祖先**部门上才向下生效。打在子/兄弟部门上的标签不能顺着树
    漫下来，那是扩权。
    """
    clause = LabelAssignment.user_id == user_id
    if dept_ids:
        clause = clause | LabelAssignment.department_id.in_(dept_ids)
    candidates = tuple(
        session.scalars(
            select(LabelAssignment.label_id)
            .join(Label, Label.id == LabelAssignment.label_id)
            .where(
                LabelAssignment.tenant_id == tenant_id,
                clause,
                Label.deleted_at.is_(None),
            )
        )
    )
    return _alive_ids(session, tenant_id=tenant_id, model=Label, ids=candidates)


def _compose_refs(
    user_id: int, dept_ids: tuple[int, ...], label_ids: tuple[int, ...]
) -> tuple[str, ...]:
    """升序去重的元组：同一身份两次展开必须产出**同一个**表达式字符串。

    否则「语义相同、串不同」会打穿缓存与日志对比，金标准式的断言也写不出来。
    升序而不是插入序，是因为插入序取决于 SQL 返回顺序。
    """
    refs = {_PUBLIC_REF, principal_ref(PrincipalType.USER, user_id)}
    refs.update(principal_ref(PrincipalType.DEPARTMENT, dept_id) for dept_id in dept_ids)
    refs.update(principal_ref(PrincipalType.LABEL, label_id) for label_id in label_ids)
    return tuple(sorted(refs))


def principals_for_user(session: Session, *, tenant_id: int, user_id: int) -> PrincipalView:
    """展开一个用户在一次检索里的全部主体。

    非正的 `tenant_id` / `user_id` 在**任何查询之前**拒：谓词若排在查询之后，
    空会话就会因为「没有连接」而换一种错，报错形状不再是「这个身份不合法」。
    """
    if tenant_id <= 0 or user_id <= 0:
        raise PermissionDeniedError("主体标识不合法，拒绝展开权限")

    facts = _load_user(session, tenant_id=tenant_id, user_id=user_id)
    seeds = _seed_department_ids(session, tenant_id=tenant_id, facts=facts)
    dept_ids = _department_ids(session, tenant_id=tenant_id, seeds=seeds)
    label_ids = _label_ids(session, tenant_id=tenant_id, user_id=facts.id, dept_ids=dept_ids)

    return PrincipalView(
        user_id=facts.id,
        refs=_compose_refs(facts.id, dept_ids, label_ids),
        dept_ids=dept_ids,
        label_ids=label_ids,
    )


__all__ = ["PrincipalView", "principals_for_user"]
