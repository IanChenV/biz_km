r"""冷启动那一发：一次写齐 `tenant` + 根部门 + 它的自反闭包行 + 首个 `super_admin`。

本模块是 2026-12-16 步 C' 命名的那把锁的**唯一钥匙**：`create_user` 的第一句是
`require_roster_admin`，而它要求一个已在册的 `super_admin`——库里没有第一个人时建不出第一个人。
`api/roster.py` 七枚端点、`services/auth/login.py` 两支端点全都在这把锁的**内侧**，
所以引导不可能是一次 HTTP 调用，只能是一段**不走任何闸**的下游写。它住在服务层而不是入口层，
理由与步 C' 把 `MEMBERSHIP_MAX` 从 `api/roster.py` 搬进服务层同一条：判据要在所有调用方的下游，
而 CLI 不走 pydantic（`.claude/rules/http-entry.md` 的提交点配额一节钉着入口才有的那一处提交）。

四条只在本模块成立的口径。

**一、写的是四行而不是三行。** `tenant` / `department` / `department_closure` / `user`。
闭包那一行是四行里唯一「漏掉以后不报错」的：`department` 有一行，界面看得见这个部门，
而 `require_live_departments` 判它 409——于是「引导成功（退 0）」之后建第二个人当场失败，
且报错指向建号那一发而不是引导。形状照 `departments.py:_write_closure` 的顶级分支
（`(d, d, 0)` 一行），**这是同一条不变式的第三处实现**（前两处是 `departments._write_closure`
与 `tests/factories.py:build_closure`），不 import 那个下划线名的理由写在
`.claude/rules/acl.md` 的名册一节：跨模块取下划线名在本仓无先例，而那两处改天要合并时
真正的账是「三处一起改」。

**二、复用而不是重写，补齐而不是报错。** 重跑同一条命令是本 CLI 的**恢复手段**（引导跑到一半
断连，运维的下一步是再敲一遍而不是先想怎么清理），所以逐格判「库里有没有」：有则复用其坐标，
无则补写。`created` 回的是**本次真正写下**的那几格，调用方由此看得出这是第一次还是补齐。
两条例外必须拒而不是补齐，因为「补齐」在它们身上等于另一种动作：
- 用户名已在册而那人**不是** `super_admin` ⇒ 409。升一个已有的人是另一格权力
  （`update_user` + 角色闸），CLI 顺手升档就把「知道某个用户名存在」变成一条提交通路。
- 同 slug 的租户已存在且**不是 `active`** ⇒ 409。`services/auth/login.py:_read_tenant` 认这一列，
  复用一个停用的租户引导完仍然谁也登不进来，而 CLI 回的是 0。

**三、口令在这里只被判一次、只被散列一次。** 判据走 `core/password_policy.password_policy_issue`
——那是建号侧唯一那枚口令判定，本模块与 `users.py` 是它仅有的两枚调用方
（这一条由 `tests/test_core_password_policy.py` 按**调用式**钉成闸）。它内部先判长度
（长度住在 `core/credentials.password_length_issue`，仍是全仓唯一那处，CLAUDE.md 硬规矩 19），
再判可猜性那六档；引导侧把 `slug` 与 `login_name` 一起传进去，所以六档判满。
登录名形状走 `users.checked_username`，显示名走 `users.checked_display_name`。
本模块**不新增任何一份策略**，也不重校字符集（口径四）。重跑时口令参数**被忽略**：
已存在的人不重算散列——静默换掉一枚运维已经抄下来的凭据，比拒绝启动更难排查。

**四、`tenant_slug` 不收字符集，只做 strip + 小写 + 列宽。** 与 `username` 那一族答案相反是有意的：
`login.py:_read_tenant` 只 `strip()` 与 `lower()`，这里加一档正则就会造出「库里存得下、
CLI 建不出」与「库里那行登得进来而我拒了」两种分叉（`users.py` 口径三那句
「不要把『我们收不了这个字符』说成『这个人不存在』」在此是同一条判据、相反的结论，
因为 `username` 侧确实有一份**下游共同**的入库归一而 slug 没有）。
读侧用 `func.lower(Tenant.slug)` 与 `_read_tenant` 逐字同形，**为的是与登录看到同一个租户**：
手工写进去的大写 slug 在折叠比对下仍算同一个租户，另建一行才是错的那一侧。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Final

from sqlalchemy import String, cast, func, select

from kb.core.credentials import hash_password
from kb.core.errors import ConflictError, ValidationError
from kb.core.password_policy import password_policy_issue
from kb.db.models import Department, DepartmentClosure, Tenant, User
from kb.db.models.enums import TenantStatus, UserRole, UserStatus
from kb.db.models.identity import (
    DEPARTMENT_NAME_MAX_LENGTH,
    TENANT_NAME_MAX_LENGTH,
    TENANT_SLUG_MAX_LENGTH,
)

from .users import checked_display_name, checked_username

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

#: 根部门的缺省名。入口层把它填进 `--department-name` 的默认值，本模块在收到空白时回落到它——
#: 两侧同一个常量，所以「帮助文本说一套、落库一套」在这一格结构上不存在。
DEFAULT_DEPARTMENT_NAME: Final = "总部"

#: 引导落下的那一档角色。**必须是显式写的**：`user.role` 的列默认是 `member`
#: （`users.py:_DEFAULT_ROLE` 同一条基准线），吃默认值的实现同样能让「建号」这一发绿，
#: 但整个租户的角色闸仍然没人能过——症状推迟到「引导成功后建第二个人时 403」。
#: 提成常量而不是写两遍字面值，是为了让「哪一档算第一等」只有一处可改（写与判同源）。
_SEED_ROLE: Final = UserRole.SUPER_ADMIN


class SeedTarget(StrEnum):
    """引导写的三格主档。闭包行**不在**其中：它是 `department` 的一部分，不是一格独立事实。"""

    TENANT = "tenant"
    DEPARTMENT = "department"
    USER = "user"


@dataclass(frozen=True, slots=True)
class SeedResult:
    """三格坐标 + 闭包行数 + 本次真正新建了哪几格。

    回执里**没有** `password` 也没有 `password_hash`：一旦被某个调用方顺手打印，
    口令就进了日志（`credentials.py` 模块头同一条纪律）。三枚 id 分开给而不是回一个对象，
    是因为入口要逐格回读——「服务层说它写了」不是「库里有那一行」（规矩 12）。
    """

    tenant_id: int
    department_id: int
    user_id: int
    closure_rows: int
    created: frozenset[SeedTarget] = field(default_factory=frozenset)


def checked_tenant_slug(slug: str) -> str:
    """租户标识的归一：strip → 小写 → 非空 → 列宽。**不含字符集判据**（口径四）。

    单独暴露它是为了让「谁在做大小写折叠」只有一个答案：写侧、读侧、`login.py` 三处
    都从这一个函数取归一后的串。判序与 `checked_username` 同一条——先 strip 再比长度，
    否则 64 字符加一个尾随空格会被判成「超长」，而真实原因是那个看不见的空格。
    """
    if not isinstance(slug, str):
        raise ValidationError(f"tenant_slug 应为字符串，收到 {type(slug).__name__}")
    token = slug.strip().lower()
    if not token:
        raise ValidationError("租户标识不能为空白")
    if len(token) > TENANT_SLUG_MAX_LENGTH:
        raise ValidationError(f"租户标识不得超过 {TENANT_SLUG_MAX_LENGTH} 字符，收到 {len(token)}")
    return token


def seed_root_bundle(
    session: Session,
    *,
    tenant_slug: str,
    tenant_name: str,
    department_name: str,
    username: str,
    password: str,
    display_name: str | None = None,
) -> SeedResult:
    """把「一个能登进来的租户」写齐。只 flush，**一处 commit 都没有**（规矩 5）。

    次序是硬的：**全部形状闸 → 复用判定 → 才碰写**。前一段跑完之前一个字节都不写，
    于是「口令太短」「租户被停用」这两种拒的代价是零——运维改完参数重跑，
    不需要先清理一次半途而废的引导。写侧的次序按依赖：`tenant` 的 id 是其余三行的
    隔离键，而 `tenant_id` **没有外键**（`db/models/common.py` 的决定 3），
    所以「先建租户」不是风格而是正确性：反过来写会留下几行指向不存在的租户的孤儿。

    `created` 与三枚 id 都取自**重放判定之后**的库内坐标（复用已有行时回的是那一行的 id），
    入口据此打印，并再各自重取一次证明它真在库里。
    """
    slug = checked_tenant_slug(tenant_slug)
    name = _checked_tenant_name(tenant_name, fallback=slug)
    dept_name = _checked_department_name(department_name)
    login_name = checked_username(username)
    checked_display = checked_display_name(display_name)
    # 引导侧六档判满：`slug` 与 `login_name` 在上面就算出来了，不必回读库。
    # `users.py` 手上只有 `tenant_id`，身份那一档在那里只判到登录名——
    # 这条不对称是射程，写在 `password_policy_issue` 的 docstring 里。
    issue = password_policy_issue(password, login_name=login_name, tenant_slug=slug)
    if issue is not None:
        raise ValidationError(issue)

    existing = _find_tenant(session, slug=slug)
    if existing is not None and existing[1] != TenantStatus.ACTIVE.value:
        # 判「能不能复用」而不是「存不存在」：`login.py` 认这一列，复用一个停用的租户
        # 引导完仍然谁也登不进来，而 CLI 回的是 0（口径二）。
        raise ConflictError(
            f"租户 {slug} 已停用，引导不会替你改状态",
            detail={
                "reason": "tenant_not_active",
                "tenant_id": existing[0],
                "stored_status": existing[1],
            },
        )

    created: set[SeedTarget] = set()
    holder: tuple[int, str | None] | None = None
    if existing is None:
        tenant = Tenant(name=name, slug=slug, status=TenantStatus.ACTIVE)
        session.add(tenant)
        session.flush()
        tenant_id = int(tenant.id)
        created.add(SeedTarget.TENANT)
    else:
        tenant_id = existing[0]
        holder = _find_user(session, tenant_id=tenant_id, username=login_name)
        if holder is not None and holder[1] != _SEED_ROLE.value:
            # 同名者不是超管：**不升档**（口径二）。这里的 role 是窄读出来的原始串，
            # 脏值与任何合法档都「不等」，于是照样落到这一支——fail-closed 与
            # `users.update_user` 那句「认不出就算没改」的相反方向同判。
            raise ConflictError(
                f"登录名 {login_name} 已属于另一名角色，引导不会替他升档",
                detail={
                    "reason": "username_holds_another_role",
                    "user_id": holder[0],
                    "stored_role": holder[1],
                },
            )

    department_id = _find_root_department(session, tenant_id=tenant_id)
    if department_id is None:
        department = Department(
            tenant_id=tenant_id,
            parent_id=None,
            name=dept_name,
            level=1,
            sort_order=0,
        )
        session.add(department)
        session.flush()
        department_id = int(department.id)
        created.add(SeedTarget.DEPARTMENT)

    closure_rows = _ensure_root_closure(session, tenant_id=tenant_id, department_id=department_id)

    if holder is None:
        user = User(
            tenant_id=tenant_id,
            username=login_name,
            # 散列在写这一刻算，且**只在这三支里跑**：重跑时口令参数被忽略（口径三）。
            password_hash=hash_password(password),
            display_name=checked_display,
            role=_SEED_ROLE,
            status=UserStatus.ACTIVE,
            primary_dept_id=department_id,
        )
        session.add(user)
        session.flush()
        user_id = int(user.id)
        created.add(SeedTarget.USER)
    else:
        user_id = holder[0]

    return SeedResult(
        tenant_id=tenant_id,
        department_id=department_id,
        user_id=user_id,
        closure_rows=closure_rows,
        created=frozenset(created),
    )


def _checked_tenant_name(tenant_name: str, *, fallback: str) -> str:
    """租户显示名：strip 后为空则回落到 slug，超列宽拒。

    回落而不是报错，是因为入口层 `--tenant-name` 的缺省**就是 slug**（`parse_args` 里做的），
    这里再收到空白只可能是别的调用方漏填——那时「和标识同名」比 422 更符合意图。
    不收字符集（与 `departments.py` 口径三同判）：租户名要能写全称。
    """
    if not isinstance(tenant_name, str):
        raise ValidationError(f"tenant_name 应为字符串，收到 {type(tenant_name).__name__}")
    token = tenant_name.strip()
    if not token:
        return fallback
    if len(token) > TENANT_NAME_MAX_LENGTH:
        raise ValidationError(f"租户名不得超过 {TENANT_NAME_MAX_LENGTH} 字符，收到 {len(token)}")
    return token


def _checked_department_name(department_name: str) -> str:
    """部门名：strip 后为空回落到 `DEFAULT_DEPARTMENT_NAME`，超列宽拒（口径一的那一行）。

    不复用 `departments._checked_name`：那一份的判据是「管理员显式敲的名字不许是空白」，
    而本模块的调用方是**一条没有必填 `--department-name` 旗标的命令**，
    空白在这里是「没填」而不是「填错」。两处判据不同，合并会把其中一侧的 422 变成另一侧的默认值。
    """
    if not isinstance(department_name, str):
        raise ValidationError(f"department_name 应为字符串，收到 {type(department_name).__name__}")
    token = department_name.strip()
    if not token:
        return DEFAULT_DEPARTMENT_NAME
    if len(token) > DEPARTMENT_NAME_MAX_LENGTH:
        raise ValidationError(
            f"部门名不得超过 {DEPARTMENT_NAME_MAX_LENGTH} 字符，收到 {len(token)}"
        )
    return token


def _find_tenant(session: Session, *, slug: str) -> tuple[int, str] | None:
    """按归一后的标识取租户 `(id, status)`；没有则 `None`。**只取不判**。

    列侧套 `func.lower()` 与 `services/auth/login.py:_read_tenant` 逐字同形（口径四）：
    引导与登录必须认出**同一个**租户，否则「CLI 以为要新建、登录以为已存在」。
    带出 `status` 是给调用方判的——`tenant.status` 是枚举列，按规矩 11 逐列
    `cast(..., String())` 取，认不出的值在调用那一支落到「不是 active」而当场拒。
    判定不写进这一支，是为了让「find」这个名字下面不存在抛错这件事。
    """
    row = session.execute(
        select(Tenant.id, cast(Tenant.status, String()).label("status")).where(
            func.lower(Tenant.slug) == slug
        )
    ).one_or_none()
    if row is None:
        return None
    return int(row.id), str(row.status)


def _find_user(session: Session, *, tenant_id: int, username: str) -> tuple[int, str | None] | None:
    """该租户下这个登录名已在册吗。取 `(id, role)`，**不过滤 `deleted_at`**。

    与 `users._find_username` 同一套判据宽度：`uq_user_tenant_username` 不含 `deleted_at`，
    一个墓碑仍然占着这个名字，过滤掉就是「预检说没有、插入撞 1062」。
    这里不复用 `_find_username` 而重写一发窄读，是因为那一份命中墓碑时会翻成
    `username_reserved_by_deleted_user` 的 409——而引导那一侧**没有**「换一个名字」以外的出路，
    把那条消息发给运维等于让人去猜一个他改不了的列。留着的差别点名：本模块不吃显示名。
    """
    row = session.execute(
        select(User.id, cast(User.role, String()).label("role")).where(
            User.tenant_id == tenant_id, func.lower(User.username) == username
        )
    ).one_or_none()
    if row is None:
        return None
    return int(row.id), None if row.role is None else str(row.role)


def _find_root_department(session: Session, *, tenant_id: int) -> int | None:
    """该租户的根部门（`parent_id IS NULL` 且未软删），取 id。多行时取最小 id。

    「多行」在今天不可达（没有第二处写根部门的通路，`departments.create_department`
    的顶级分支是唯一生产者，而它按同父同名折叠），可达的是手工写库与历史行。
    取最小 id 而不是报错，是因为重跑要**幂等**：面对一棵已经长歪的树，
    引导的正确动作是「用那棵树的根」，不是「拒绝启动」。
    """
    # 走 `scalar()` 而不是 `execute().one_or_none()`：后者回的是 `Row`，`int(Row)` 当场 TypeError。
    row = session.scalar(
        select(Department.id)
        .where(
            Department.tenant_id == tenant_id,
            Department.parent_id.is_(None),
            Department.deleted_at.is_(None),
        )
        .order_by(Department.id.asc())
        .limit(1)
    )
    return None if row is None else int(row)


def _ensure_root_closure(session: Session, *, tenant_id: int, department_id: int) -> int:
    """保证 `(d, d, 0)` 那一行在场，回**数出来**的行数。

    返回值是重取而不是「我加了一行」：规矩 12 在这一层的形状。今天 SQLite 上两种写法同数，
    真库上 flush 后重取也是 1，但「从内存推」这个习惯一旦进来，下一次就会有人拿它推
    `closure_rows == 2` 那种根本没有的分支。
    """

    def _count() -> int:
        return int(
            session.scalar(
                select(func.count())
                .select_from(DepartmentClosure)
                .where(
                    DepartmentClosure.tenant_id == tenant_id,
                    DepartmentClosure.ancestor_id == department_id,
                    DepartmentClosure.descendant_id == department_id,
                )
            )
            or 0
        )

    rows = _count()
    if rows == 0:
        session.add(
            DepartmentClosure(
                tenant_id=tenant_id,
                ancestor_id=department_id,
                descendant_id=department_id,
                depth=0,
            )
        )
        session.flush()
        rows = _count()
    return rows


__all__ = [
    "DEFAULT_DEPARTMENT_NAME",
    "SeedResult",
    "SeedTarget",
    "checked_tenant_slug",
    "seed_root_bundle",
]
