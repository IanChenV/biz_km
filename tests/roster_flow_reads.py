r"""P7 第二轮串链（步 E'）的**库面窄读**：链上「库里现在是什么」的全部问句，两档共用一份。

它从 `roster_flow_support.py` 切出来，切法按**坏法是不是同族**而不是按行数平均：
那十二枚全是「只取列 + 枚举走 CAST」的窄读（规矩 11），共用同一套形状约束；支持件剩下的三族
（字面量、请求拼装、链驱动器）坏起来各是各的样子。动因是实打实的——支持件写完七发用例后到
913 行，超出本仓「单文件最大 800 行」那条上限，而这份是它里面最大的一块（判据
`grep -c '^def ' tests/roster_flow_reads.py` → 12）。

**为什么必须只有一份**（这段散文随函数一起搬来，canonical 在此）：真 CAST 的是
`user.role` / `user.status` / `document_acl.principal_type` 三列，落点在 `user_row_of`、
`acl_pairs_of`、`user_role_status_of` 三枚函数里；`tenant_id_of` 只取 `Tenant.id` 而**不 CAST**——
`tenant.status` 在本链上没有读者（`services/roster/seed.py` 建行时写死 `TenantStatus.ACTIVE`，
今天没有任何通路改它），所以那一侧没有「枚举脏值」这回事可防。三列都是 `enum_column`，
整实体读在 SQLite 上抛裸 `LookupError`（→ 用户侧 500），在真 MySQL 上被 `mysql.ENUM`
**静默折成空串**（→ 零信号，「谁都不匹配」那条分支走完而一声不响）。两档各写一份迟早漂成
「一份 CAST、一份整实体读」，而后者**只在真库上坏，替身级全绿**——那是本仓最贵的漂移。

**这里没有写端**：链上唯一一处写库是 `roster_flow_support.seed_kb`（那张表全仓零生产写者），
它留在支持件而不是搬进来，是为了让「读本模块不会改动任何东西」这句话按文件成立而不是靠通读成立。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import String, cast, func, select
from sqlalchemy.orm import Session, sessionmaker

from kb.db.models import (
    AclGrant,
    Department,
    DepartmentClosure,
    Document,
    DocumentAcl,
    Tenant,
    User,
    UserSession,
)
from kb.db.models.identity import DepartmentMembership

# -------------------------------------------------------------------- 库面窄读（一份）


def tenant_id_of(factory: sessionmaker[Session], slug: str) -> int | None:
    """按 slug 取租户 id。**引导之后它恰好一行**，取不到就是 `None` 而不是抛——
    「CLI 落没落下那一行」是用例要说的话，不是量具要替它下的结论。
    """
    with factory() as session:
        return session.scalar(select(Tenant.id).where(Tenant.slug == slug))


def user_row_of(
    factory: sessionmaker[Session], *, tenant_id: int, username: str
) -> tuple[int, str, str, int | None] | None:
    """(user_id, role, status, primary_dept_id)，两枚枚举列一律 CAST 成原始串。

    回 `None` 而不是抛：链上「名册里有没有这个人」本身就是被断的事（阶段 0 的 CLI 回读、
    阶段 3 的建号回读都问这一句）。
    """
    with factory() as session:
        row = session.execute(
            select(
                User.id,
                cast(User.role, String()),
                cast(User.status, String()),
                User.primary_dept_id,
            ).where(User.tenant_id == tenant_id, User.username == username)
        ).one_or_none()
    if row is None:
        return None
    return (int(row[0]), str(row[1]), str(row[2]), None if row[3] is None else int(row[3]))


def password_hash_of(factory: sessionmaker[Session], user_id: int) -> str:
    """那一行的 `password_hash` 原文。**本函数永不在任何输出里出现它**——
    链上只断它的**前缀**（自描述串形 `scrypt$`），不断也不打印内容。
    """
    with factory() as session:
        value = session.scalar(select(User.password_hash).where(User.id == user_id))
    assert value is not None, f"用户 {user_id} 没有口令散列，这一发没有可断的东西"
    return str(value)


def department_rows_of(factory: sessionmaker[Session], tenant_id: int) -> tuple[int, int]:
    """(department 行数, department_closure 行数)。阶段 2 的「树真的建起来了」就是这两个数。

    成对读而不是一枚：闭包少写祖先行时 `department` 仍计数正确，而症状要到
    「子树成员召不回」才现形——那时红话指向检索层。两个数并排才把漏的是哪一层说出来。
    """
    with factory() as session:
        depts = int(
            session.scalar(
                select(func.count())
                .select_from(Department)
                .where(Department.tenant_id == tenant_id)
            )
            or 0
        )
        closure = int(
            session.scalar(
                select(func.count())
                .select_from(DepartmentClosure)
                .where(DepartmentClosure.tenant_id == tenant_id)
            )
            or 0
        )
    return depts, closure


def department_id_of(factory: sessionmaker[Session], *, tenant_id: int, name: str) -> int:
    """按名字取该租户的部门 id。**链上后续几步要的坐标从这里取，不从回执取**（规矩 12）。

    回执里的 `department_id` 只能证明「服务层认为自己写了那一行」；下游一旦按回执 id 挂父、
    授主体，回执与库分叉时的症状是「授权永不上效」而不是「建部门失败」。查不到即红：
    链上没有「还没有这个部门」这种合法状态（那是用例自己要断的事，走 `None` 的分支属
    `user_row_of`）。
    """
    with factory() as session:
        value = session.scalar(
            select(Department.id).where(Department.tenant_id == tenant_id, Department.name == name)
        )
    assert value is not None, f"租户 {tenant_id} 名下没有名为 {name!r} 的部门"
    return int(value)


def membership_ids_of(factory: sessionmaker[Session], user_id: int) -> tuple[int, ...]:
    """归属表的边（升序）。**这张表的写者是 Core 侧 `insert()`**，ORM 构造点判据看不见它
    （canonical 在 `.claude/rules/acl.md`「名册写端不派发」），所以这里必须**真的读一次库**，
    不许用「端点回了 200」顶替（规矩 12：不信回执、回读再判）。
    """
    with factory() as session:
        rows = session.execute(
            select(DepartmentMembership.department_id)
            .where(DepartmentMembership.user_id == user_id)
            .order_by(DepartmentMembership.department_id)
        ).all()
    return tuple(int(row[0]) for row in rows)


def owner_dept_of(factory: sessionmaker[Session], document_id: int) -> int | None:
    """`document.owner_dept_id`。它是**受理期快照**，不跟 `user.primary_dept_id` 的现值走。

    链上单独读它一次：阶段 3 之后 alice 多了一条归属边，若那句快照漂成「按现值重算」，
    这一格会从「前端」变成别的值，而召回断言在子树形状下**看不出来**（两侧都在可见集里）。
    """
    with factory() as session:
        value = session.scalar(select(Document.owner_dept_id).where(Document.id == document_id))
    return None if value is None else int(value)


def flow_sessions_of(factory: sessionmaker[Session], user_id: int) -> tuple[tuple[Any, Any], ...]:
    """某人**全部**会话行的 `(revoked_at, revoke_reason)`，按 id 升序。

    **这是 `roster_support.World.sessions_of` 的第二份读端**，登记在册：本链要先有 HTTP 面与登录
    通路才谈得上会话，而那份支持件属于名册单元档、它的 `World` 里没有 client。
    两处**判据同而语句形状不同**——那一枚走 `text()` 裸 SQL，本枚走 ORM `select()`，
    同三列同排序两种写法。这正是「两处副本」坏起来的前置形状：改一处的排序，另一处不会跟着红。
    判据 `grep -rn "FROM user_session" tests/*.py` **现量 2 行而真站点只有 1**（`roster_support.py`
    那一处）——另那一行是本 docstring 自己，它为了说明这条判据而写出了判据要搜的字符串。
    与 `roster_support._OPEN_ENGINES` 注释块登记的那一发同族（同一条 grep 抓到它自己要排除的东西）。
    合并的时机是「名册单元档也起 client」那一天，今天没有。

    直读表而不用服务层：`user_session` 的读端**刻意不提供「按人取全部现役会话」**
    （`services/auth/sessions.py` 的取舍，台账 B' 那格点名），走服务层就只能拿到「还剩几张」，
    而这里要的是逐行的撤销原因——「撤于停权」与「撤于登出」必须分得开（规矩 10）。
    """
    with factory() as session:
        rows = session.execute(
            select(UserSession.revoked_at, UserSession.revoke_reason)
            .where(UserSession.user_id == user_id)
            .order_by(UserSession.id)
        ).all()
    return tuple((row[0], row[1]) for row in rows)


def session_digest_is_not_the_ticket(
    factory: sessionmaker[Session], *, user_id: int, ticket: str
) -> None:
    """库里那一列存的是**摘要**，不是发出去的票。

    单列成发而不并进 `flow_sessions_of` 的返回值：它是「只存摘要」这条口径唯一的直接断言，
    混进那枚元组就会让人以为 `flow_sessions_of` 读出来的第二格是票。
    列名是 `token_digest` 而不是 `token`（2026-12-17 读 `src/kb/db/models/auth.py:UserSession`
    现量，该列 `String(TOKEN_DIGEST_MAX_LENGTH)` 且全表唯一）。这条窄读因此**不能靠猜列名写**：
    写错的下场是 SQLAlchemy 在测试里抛「没有这一列」，读起来像 schema 坏了而不是量具坏了。
    """
    with factory() as session:
        digests = session.execute(
            select(UserSession.token_digest).where(UserSession.user_id == user_id)
        ).all()
    assert digests, f"用户 {user_id} 没有会话行，这一发什么都没量到"
    assert all(str(row[0]) != ticket for row in digests), "库里存了原始票"


def acl_pairs_of(factory: sessionmaker[Session], document_id: int) -> tuple[tuple[str, str], ...]:
    """`document_acl` 的 (principal_type, principal_ref) 集合（升序）。

    `principal_type` 是枚举列 ⇒ CAST（规矩 11）。`principal_ref` 是**原始标识串**
    （`"9"` 而不是 `"user:9"`——步 Q 那个 bug 的形状，canonical 在 `.claude/rules/acl.md`），
    所以这里把它和类型分开读而不是拼成一格：拼起来就看不见那一步「形状对了但列错了」。
    """
    with factory() as session:
        rows = session.execute(
            select(
                cast(DocumentAcl.principal_type, String()),
                DocumentAcl.principal_ref,
            )
            .where(DocumentAcl.document_id == document_id)
            .order_by(DocumentAcl.principal_type, DocumentAcl.principal_ref)
        ).all()
    return tuple((str(row[0]), str(row[1])) for row in rows)


def grant_rows_of(factory: sessionmaker[Session], document_id: int) -> tuple[int, ...]:
    """本篇在 `acl_grant` 上的 grant_id（升序）。撤权那一发要的是**库里的**坐标而不是回显的。"""
    with factory() as session:
        rows = session.execute(
            select(AclGrant.id).where(AclGrant.document_id == document_id).order_by(AclGrant.id)
        ).all()
    return tuple(int(row[0]) for row in rows)


def user_role_status_of(factory: sessionmaker[Session], user_id: int) -> tuple[str, str]:
    """按 id 读 (role, status)。阶段 7 那发（改角色不动召回集）与阶段 9（落停权档）都问这一句。

    与 `user_row_of` 分成两枚而不是加一个 `user_id=` 可选形参：两枚的**缺失语义不同**——
    前者允许「查无此人」回 `None`（那正是被断的事），后者查无此人必须当场红
    （它已经在链上跑过，查不到就是夹具坏了）。合成一开会迫使调用方在两档里各自判 `None`。
    """
    with factory() as session:
        row = session.execute(
            select(cast(User.role, String()), cast(User.status, String())).where(User.id == user_id)
        ).one_or_none()
    assert row is not None, f"用户 {user_id} 不在库里：链上有人凭空消失了"
    return (str(row[0]), str(row[1]))
