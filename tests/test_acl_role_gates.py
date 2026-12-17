"""角色闸**并列**钉：同一份角色读、各自的话术、同一个失败划分。

**2026-12-17 步 A 起本文件收五枚闸，与 `guards.py` 的公开闸齐平**（此前只收两枚，
`roster_admin` / `role_admin` 自步 C' 起一直在电池外面——不红，是静默族）。
「谁没登记」这一格从此由 `test_every_public_gate_is_registered_here` 按 AST 钉，
不再靠人记得：那枚闸是新闸漏登记的**唯一**形状，漏掉的那一发不会在任何别的用例上红。

**证明范围**：SQLite 文件库 + 直调服务层，不起 `TestClient`。这一步证的不是「删文档要 403」
（那格在删除端点的用例里，随 `tests/test_api_documents_delete.py` 落），而是**多枚闸并存之后
不许分叉的三件事**：放行集、闸内失败划分、以及「判定读只有一条」。

为什么值得单独一份，而不是往 `test_api_acl.py` 那 46 条里塞两条：那批按端点组织，删除端点
进来以后它就成了「授权用例里混着一枚删除闸」，而这里要断的是**两枚闸之间的关系**——那种断言
天然成对，放在按端点切的文件里会一半绿一半找不到地方。

四族断言各自的存在理由：

1. **放行集与话术分两格钉**。`_ADMIN_ROLES` 的字面值单独钉一次（`dept_admin` / `auditor` 不在
   是裁决不是巧合，`rules/acl.md`），两枚闸的一致性单独钉一次（同一批人开合）。合成一发的话，
   「两枚闸都改成放行 `dept_admin`」也能过——那是一次没人审的扩权。
2. **三种失败同句、但 reason 不同，且 `detail.gate` 点名是谁拒的**。HTTP 侧那句日志不带
   message（`core/errors.py:134` 只打 `code` 与 `detail`），所以少了 `gate` 两枚闸在同 reason
   上的日志逐字节相同——那是规矩 10 的静默那一面，光断状态码查不出来。
3. **越界坐标 422 且不触库**。断「没发 SELECT」而不是只断异常类型：放过 0 或负数的实现同样
   抛 `ValidationError` 之前先把 `tenant_id=-1` 塞进谓词，行为上看不出来，库里却已经跑过一次
   绑定越界整数的语句（真 MySQL 上是哪种下场仍未验，见 `rules/http-entry.md` 步 E 那节）。
4. **角色读的条数按 AST 守**。这一族**没法用行为用例替代**：把 `require_document_admin` 写成
   自己 `session.get(User, …)`，在 SQLite 上与正确实现逐字同构（脏值那支在替身级只有窄列 +
   自己判才回 403，而整实体读撞的是行加载期 `LookupError`，本文件造的那一行脏值两种写法都不
   报错才怪——差别只在**哪一侧先红**）。真差异在 MySQL：整实体读会静默折成空串、不等于任何
   一档，于是走进「谁都不匹配」那条分支且零报错。所以只能按语句条数与函数体守写法。
"""

from __future__ import annotations

import ast
import inspect
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

import factories as f
import kb.db.models  # noqa: F401  # 登记全部模型，否则 create_all 漏表
import kb.services.acl.guards as guards_module
import sql_trace_support
from kb.core.db_sync import build_session_factory
from kb.core.errors import PermissionDeniedError, ValidationError
from kb.db.base import Base
from kb.db.models import Tenant
from kb.db.models.common import BIGINT_SIGNED_MAX
from kb.db.models.enums import UserRole
from kb.services.acl.guards import (
    _ADMIN_ROLES,
    _NOT_DOCUMENT_ADMIN_MESSAGE,
    _NOT_GRANT_ADMIN_MESSAGE,
    _NOT_KB_ADMIN_MESSAGE,
    _NOT_ROLE_ADMIN_MESSAGE,
    _NOT_ROSTER_ADMIN_MESSAGE,
    require_document_admin,
    require_grant_admin,
    require_knowledge_base_admin,
    require_role_admin,
    require_roster_admin,
)

CLOCK = datetime(2026, 12, 14, 15, 46, 27, 348921)

#: 脏 `user.role` 值。**不是合法成员**是它的全部意义（规矩 11）。造它必须走裸 SQL：
#: `enum_column` 的绑定处理会先把枚举外的值拒掉（`LookupError`），写得进去的那两条路都不经过 ORM。
DIRTY_ROLE = "overlord"

#: 登记在册的闸与被测的那枚内部件。**按名字取而不是直接 import 那枚私有函数**：AST 那一族断言的
#: 对象是源码文本，取模块对象才拿得到。
#:
#: **2026-12-17 步 A 起这里是五枚，与 `guards.py` 的公开闸齐平。**
#: 此前只登记两枚——步 C' 加 `roster_admin` / `role_admin` 时没回来加这里，那两枚因此
#: 吃不到下面那套「三种失败同句 + `gate` 点名 + 不回显脏值」的电池，**不红，是静默族**
#: （判据两条：`grep -c "^def require_" src/kb/services/acl/guards.py` 与本 dict 的枚数）。
#: 本步补登记时逐条核过那三发的谓词对 `role_admin` 仍然成立：
#: `insufficient_role` 那格用的是 `auditor`，它在 `_SUPER_ONLY_ROLES` 之外，照拒；
#: `unknown_user` 与 `unrecognized_role` 两格与放行集无关。**唯一不能并进来的是放行集本身**——
#: 那一族断言住在下面的 `_SHARED_SET_GATES`，只收读 `_ADMIN_ROLES` 的四枚。
#: 枚数守恒由 `test_every_public_gate_is_registered_here` 钉，不再靠人记得。
GATES: dict[str, Callable[..., None]] = {
    "grant_admin": require_grant_admin,
    "document_admin": require_document_admin,
    "roster_admin": require_roster_admin,
    "role_admin": require_role_admin,
    "knowledge_base_admin": require_knowledge_base_admin,
}

#: 每枚闸自己的话术。**从三元表达式换成表是有原因的**：两枚闸时 `gate_name == "grant_admin"`
#: 的三元还读得懂，五枚就变成四层嵌套，而嵌套的末支一旦写歪（漏 else），
#: 「删除侧借用了知识库那句」这种恰好是本族唯一要抓的坏法会以「断言通过」的形式隐身。
#: 少登记一枚的下场同形——`GATE_MESSAGES[gate_name]` 会 `KeyError` 而不是安静通过，
#: 这是刻意选的：宁可红在收集期，不要绿着少测一枚。
GATE_MESSAGES: dict[str, str] = {
    "grant_admin": _NOT_GRANT_ADMIN_MESSAGE,
    "document_admin": _NOT_DOCUMENT_ADMIN_MESSAGE,
    "roster_admin": _NOT_ROSTER_ADMIN_MESSAGE,
    "role_admin": _NOT_ROLE_ADMIN_MESSAGE,
    "knowledge_base_admin": _NOT_KB_ADMIN_MESSAGE,
}

#: `positive_id` 认得的四种坏形状。两枚闸各自都要过同一道自查，越界的下场必须是 422
#: （客户端笔误）而不是 403（权限问题）或 500（绑定参数期 `OverflowError`）。
BROKEN_COORDINATES: tuple[object, ...] = (0, -1, True, "7", BIGINT_SIGNED_MAX + 1, None)

#: 「调用方没指定租户」的缺省哨兵。**不能拿 None 当缺省**：`None` 本身是被测的坏坐标之一
#: （上面那 tuple 里就有），用它当哨兵会让「tenant_id=None 那一发」悄悄变成「跑本租户」，
#: 于是那一格从 422 断言退化成放行，而红话看着像 seed 没问题。
_DEFAULT_TENANT = object()


@dataclass(frozen=True, slots=True)
class World:
    """一次用例的世界。id 全部在 seed Session 关闭前取成标量（同 `test_api_acl.py:World` 的理由：
    脏值用例会把行 expire，之后再碰 ORM 属性会重载整行，撞上枚举列的行加载期炸点）。"""

    factory: sessionmaker[Session]
    tenant_id: int
    other_tenant_id: int
    #: 每档角色一枚本租户用户。键是枚举实例（`StrValueEnum`，与裸串同哈希），取值用 `.value`。
    user_of: dict[UserRole, int]
    #: 已软删的 kb_admin 与另一租户的 super_admin。
    deleted_admin_id: int
    foreign_admin_id: int
    #: 库里压根没有这行，且落在 id 空间的空段（不与 seed 出来的任何主键相邻）。
    missing_user_id: int
    #: 角色列被涂成枚举外值的那位。
    poisoned_user_id: int

    def probe(
        self,
        gate: Callable[..., None],
        *,
        user_id: object,
        tenant_id: object = _DEFAULT_TENANT,
    ) -> tuple[Exception | None, list[str]]:
        """跑一枚闸，带回「它抛了什么」与「这一步真发过的 SELECT」。

        两件事一起取是判定的：**只看异常，两种实现给得出同样的下场**——「先查库再判坐标」与
        「先判坐标再查库」都抛 `ValidationError`，但后者的语句清单是空的（越界整数压根没进绑定
        参数，真 MySQL 上那支的下场还没量过，见 `rules/http-entry.md` 步 E 一节）。
        """
        with self.factory() as session, sql_trace_support.traced(session) as captured:
            error: Exception | None = None
            try:
                gate(
                    session,
                    tenant_id=(  # type: ignore[arg-type]
                        self.tenant_id if tenant_id is _DEFAULT_TENANT else tenant_id
                    ),
                    user_id=user_id,  # type: ignore[arg-type]
                )
            except (PermissionDeniedError, ValidationError) as exc:
                error = exc
            selects = [sql for sql, _ in captured if sql.lstrip().upper().startswith("SELECT")]
        return error, selects

    def refuse(
        self,
        gate: Callable[..., None],
        *,
        user_id: int,
        tenant_id: object = _DEFAULT_TENANT,
    ) -> PermissionDeniedError | None:
        """跑一枚闸，返回它抛的那条 403；放行则 None。

        `user_id` 必填——默认值会把「测的是哪一个人」藏进量具里，而这一族的断言全是按人组织的。
        `tenant_id` 可省（绝大多数用例跑在本租户），只有跨租户那一格需要显式换。
        拿到 422 时它**红在这里**而不是伪装成放行：那一族有专门的用例，走这条路说明坐标不对。
        """
        error, _ = self.probe(gate, user_id=user_id, tenant_id=tenant_id)
        if error is None:
            return None
        assert isinstance(error, PermissionDeniedError), f"闸给的不是 403：{error!r}"
        return error

    def poison_role(self, user_id: int, raw_value: str = DIRTY_ROLE) -> None:
        with self.factory() as session:
            session.execute(
                text("UPDATE user SET role = :value WHERE id = :id"),
                {"value": raw_value, "id": user_id},
            )
            session.commit()


@contextmanager
def build_world(tmp_path: Path) -> Iterator[World]:
    """只开数据库的世界：两枚闸读的是 `user` 一行，不需要应用、索引、对象存储或模型凭据。

    这一点本身就是口径——**判「这个人够不够格」不该需要 embedding 凭据**（同
    `tests/test_api_documents_detail.py:build_world` 钉的那件事）。
    """
    engine: Engine = create_engine(f"sqlite:///{tmp_path / 'gates.db'}")
    Base.metadata.create_all(engine)
    factory = build_session_factory(engine)
    with factory() as session:
        tenant = f.make_tenant(session, "acme")
        other = f.make_tenant(session, "globex")
        user_of = {role: _user(session, tenant, role) for role in UserRole}
        deleted_admin = f.make_user(session, tenant, "ghost-admin", role=UserRole.KB_ADMIN)
        foreign_admin = f.make_user(session, other, "elsewhere-admin", role=UserRole.SUPER_ADMIN)
        poisoned = f.make_user(session, tenant, "poisoned", role=UserRole.KB_ADMIN)
        tenant_id = tenant.id
        other_tenant_id = other.id
        session.commit()
    # 软删与脏值都在 seed 之外补：`deleted_at` 用显式常量（`utc_now()` 的漂移会让「逐字相等」退化）
    with factory() as session:
        session.execute(
            text("UPDATE user SET deleted_at = :at WHERE id = :id"),
            {"at": CLOCK, "id": deleted_admin.id},
        )
        session.commit()
    yield World(
        factory=factory,
        tenant_id=int(tenant_id),
        other_tenant_id=int(other_tenant_id),
        user_of=user_of,
        deleted_admin_id=int(deleted_admin.id),
        foreign_admin_id=int(foreign_admin.id),
        # seed 出来的 id 从 1 递增，这一枚取一段够不到的大数：它必须**没有**行，
        # 而不是碰巧有一行属于别人。
        missing_user_id=990_980_001,
        poisoned_user_id=int(poisoned.id),
    )


def _user(session: Session, tenant: Tenant, role: UserRole) -> int:
    user = f.make_user(session, tenant, f"user-{role.value}", role=role)
    return int(user.id)


# ------------------------------------------------------------------ 放行集与话术


def test_the_allow_set_is_exactly_the_two_global_roles() -> None:
    """`dept_admin` 与 `auditor` **不在**放行集，这是裁决不是巧合。

    `dept_admin` 缺的是「这篇文档归哪个部门」那条范围判定，闸手里只有「调用者是谁」——放行它
    等于当场把部门管理员升成全局管理员（扩权，且放行时看不出）。`auditor` 的既有语义从没承诺过
    能改授权或删文档。字面值钉在这里，两枚闸的一致性钉在下一发：分成两发的理由是**两个方向相反的
    变异**——「两枚都放宽一档」只有这一发红，「两枚各读一份集合」只有下一发红。
    """
    assert frozenset({UserRole.KB_ADMIN, UserRole.SUPER_ADMIN}) == _ADMIN_ROLES


#: 共用 `_ADMIN_ROLES` 那一枚放行集的闸。**`require_role_admin` 不在这张表里**：
#: 它读 `_SUPER_ONLY_ROLES`，开合划分与其余几枚**本来就不该相同**，把它并进来会让下面那发
#: 变成错断言（而且错的方向是「红了没人知道为什么」——`kb_admin` 在角色闸上就该被拒）。
#: 枚数判据 `grep -c "allowed=_ADMIN_ROLES" src/kb/services/acl/guards.py`：
#: 2026-12-17 步 A 起为 4。
_SHARED_SET_GATES: dict[str, Callable[..., None]] = {
    "grant_admin": require_grant_admin,
    "document_admin": require_document_admin,
    "roster_admin": require_roster_admin,
    "knowledge_base_admin": require_knowledge_base_admin,
}


@pytest.mark.parametrize("role", list(UserRole))
def test_the_shared_set_gates_open_and_shut_for_the_same_people(
    world: World, role: UserRole
) -> None:
    """同一批人：共用放行集的那几枚闸开合划分逐字相同，且等于 `role in _ADMIN_ROLES`。

    这是「复用放行集」的**行为**证明。它挡的是分叉（给删除侧多放一档 = 扩权，少放一档 =
    同一句脏值在几枚端点上给出不同下场），挡不了「两份集合都写错」——那一半由上面那钉字面值负责。

    **2026-12-17 步 A 从两枚扩到四枚**，顺带补上 `GATES` 那个在册缺口的一小块：
    `roster_admin` 与 `knowledge_base_admin` 都是读同一枚 `_ADMIN_ROLES` 的闸，
    所以这一发的射程对它们成立（而 `role_admin` 刻意排除，理由在 `_SHARED_SET_GATES` 的注释里）。
    """
    user_id = world.user_of[role]

    refusals = {
        gate_name: world.refuse(gate, user_id=user_id)
        for gate_name, gate in _SHARED_SET_GATES.items()
    }
    for gate_name, refusal in refusals.items():
        assert (refusal is None) is (role in _ADMIN_ROLES), f"{role} 在 {gate_name} 闸上的下场不对"
    assert len({refusal is None for refusal in refusals.values()}) == 1, "几枚闸的开合划分分叉了"


def test_a_denial_from_the_delete_gate_does_not_borrow_the_grant_sentence(
    world: World,
) -> None:
    """两枚拒的**话术不同**——本步新立的那条判据，也是 AC 整格里唯一「写反了不报错」的一处。

    删文档的人收到「该用户无权修改文档授权」，运维会去翻 `acl_grant` 表并在那里找不到原因
    （规矩 10：话术互相顶替与静默同族）。这条用例的存在理由就是一次具体变异：把
    `require_document_admin` 改成复用 `require_grant_admin`（少写一份文案，行为看着全对）——
    这一发红，而 `test_api_acl.py` 那 46 条**仍然全绿**，因为那边压根没有删除端点。
    """
    member_id = world.user_of[UserRole.MEMBER]

    grant_refusal = world.refuse(require_grant_admin, user_id=member_id)
    document_refusal = world.refuse(require_document_admin, user_id=member_id)

    assert grant_refusal is not None and document_refusal is not None
    assert grant_refusal.message == _NOT_GRANT_ADMIN_MESSAGE
    assert document_refusal.message == _NOT_DOCUMENT_ADMIN_MESSAGE
    assert grant_refusal.message != document_refusal.message
    assert _NOT_GRANT_ADMIN_MESSAGE != _NOT_DOCUMENT_ADMIN_MESSAGE
    # code 仍同：分开的是话术，不是错误族（前端拿 code 分支、拿 message 做人话）
    assert grant_refusal.code == document_refusal.code == "permission_denied"
    assert grant_refusal.http_status == document_refusal.http_status == 403


# ------------------------------------------------------------------ 闸内三种失败


@pytest.mark.parametrize("gate_name", sorted(GATES))
def test_the_three_refusals_inside_a_gate_share_one_sentence_but_not_one_reason(
    world: World, gate_name: str
) -> None:
    """三种成因对外同一句话、对内三个 reason + 一个 `gate`。

    同句挡的是「拿响应文案枚举租户内角色分布」；三个 reason 与 `gate` 是运维侧的归因——
    HTTP 日志只带 `code` 与 `detail`（`core/errors.py:134`），所以 `gate` 少了这一键，两枚闸在
    同 reason 上的日志就是逐字节相同的一串，「谁拒的」只能靠猜。
    """
    gate = GATES[gate_name]
    expected_message = GATE_MESSAGES[gate_name]

    world.poison_role(world.poisoned_user_id)
    cases = {
        "unknown_user": world.missing_user_id,
        "insufficient_role": world.user_of[UserRole.AUDITOR],
        "unrecognized_role": world.poisoned_user_id,
    }
    seen: set[str] = set()
    for reason, user_id in cases.items():
        refusal = world.refuse(gate, user_id=user_id)
        assert refusal is not None, f"{gate_name} 对 {reason} 那格放行了"
        assert refusal.message == expected_message, f"{reason} 换了话术"
        detail = refusal.detail
        assert isinstance(detail, dict)
        assert detail["reason"] == reason
        assert detail["gate"] == gate_name, "日志里分不清是哪枚闸拒的"
        assert detail["user_id"] == user_id
        seen.add(reason)
    assert seen == set(cases)


def test_the_gate_never_echoes_the_value_stored_in_the_role_column(world: World) -> None:
    """脏值不回显。那是**库里存的东西**，不是客户端能改的参数——两枚闸都不能带它出 detail。"""
    world.poison_role(world.poisoned_user_id)

    for gate in GATES.values():
        refusal = world.refuse(gate, user_id=world.poisoned_user_id)
        assert refusal is not None
        assert DIRTY_ROLE not in refusal.message
        assert DIRTY_ROLE not in str(refusal.detail)


def test_a_soft_deleted_admin_is_absent_rather_than_insufficient(world: World) -> None:
    """软删行走 `unknown_user` 那一支：不是「再判一次状态」，而是「那行在本闸眼里不存在」。

    判据住在 WHERE（`User.deleted_at.is_(None)`），所以它与缺行同支、同句。分成两支会把
    「这人已被删」泄给一个连够不够格都没过的调用方。
    """
    for gate_name, gate in GATES.items():
        refusal = world.refuse(gate, user_id=world.deleted_admin_id)
        assert refusal is not None, f"{gate_name} 放行了一个已软删的管理员"
        assert refusal.detail["reason"] == "unknown_user"


def test_an_admin_of_another_tenant_is_not_an_admin_here(world: World) -> None:
    """跨租户的 super_admin 在本租户眼里没有行——谓词带 `tenant_id`，且**这条 SELECT 真带那一列**。

    只断「403 + unknown_user」对一个漏掉租户条件的实现同样过（两行都匹配不上是因为别人不存在），
    所以这里回读语句形状（同 `sql_trace_support` 的一般主张）。另带一发同用例内的正对照：
    同一个人回自己那个租户必须放行——否则「跨租户挡住了」与「这位压根不是管理员」分不开。
    """
    for gate in GATES.values():
        home = world.refuse(gate, user_id=world.foreign_admin_id, tenant_id=world.other_tenant_id)
        assert home is None, "同一个人回自己租户也被拒了：那不是租户隔离，是 seed 坏了"

        refusal, selects = world.probe(
            gate, user_id=world.foreign_admin_id, tenant_id=world.tenant_id
        )
        assert isinstance(refusal, PermissionDeniedError), f"跨租户那一发没拒：{refusal!r}"
        assert refusal.detail["reason"] == "unknown_user"
        assert len(selects) == 1, f"预期恰好一条窄读，实得 {selects}"
        assert "user" in selects[0].lower()
        assert "tenant_id" in selects[0].lower()


@pytest.mark.parametrize("gate_name", sorted(GATES))
@pytest.mark.parametrize("broken", BROKEN_COORDINATES)
def test_a_broken_coordinate_is_422_before_any_select(
    world: World, gate_name: str, broken: object
) -> None:
    """越界/非整数坐标 → 422 且**一条语句都不发**。

    `positive_id` 排在角色读之前：放过 0 或负数不报错，只会恰好匹配不到行而报 403——
    把客户端笔误说成权限问题。`True` 单独挡（`bool` 是 `int` 子类，不挡就成了「租户 1 的
    一个人」，而这一层的谓词靠租户做隔离）。不发 SELECT 是这一发的全部牙齿所在。
    """
    gate = GATES[gate_name]
    admin_id = world.user_of[UserRole.KB_ADMIN]
    tenant_case = world.probe(gate, user_id=admin_id, tenant_id=broken)
    user_case = world.probe(gate, user_id=broken)

    for label, (error, selects) in (("tenant_id", tenant_case), ("user_id", user_case)):
        assert isinstance(error, ValidationError), f"坏 {label} 给的不是 422：{error!r}"
        assert selects == [], f"坏 {label} 在被拒之前已经查过库：{selects}"


# ------------------------------------------------------------------ 结构证明：一份角色读


def _tree() -> ast.Module:
    return ast.parse(inspect.getsource(guards_module))


def _functions(tree: ast.Module) -> dict[str, ast.FunctionDef]:
    return {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}


def _call_names(node: ast.AST) -> list[str]:
    """节点内出现的全部调用名。属性调用取末段（`session.get(...)` → `get`）。

    **只取名字不取绑定**，这是有意的收窄：本文件要挡的是「闸里内联了一次自己的读」，那种写法
    不管叫什么名字都会留下一条 `select` / `get` / `execute`。按绑定折算（`test_acl_layer_boundaries`
    的口径）会多认一层别名解析，而这里没有那个风险面——`guards.py` 不 import 第二个 ORM 入口。
    """
    names: list[str] = []
    for call in ast.walk(node):
        if not isinstance(call, ast.Call):
            continue
        func = call.func
        if isinstance(func, ast.Name):
            names.append(func.id)
        elif isinstance(func, ast.Attribute):
            names.append(func.attr)
    return names


def _select_calls(node: ast.AST) -> list[ast.Call]:
    """节点子树里发出的 `select(...)` 调用。按名字认，不按 `session.execute` 的返回推断。"""
    return [
        call
        for call in ast.walk(node)
        if isinstance(call, ast.Call)
        and isinstance(call.func, ast.Name)
        and call.func.id == "select"
    ]


def _dunder_all(tree: ast.Module) -> set[str]:
    """模块级 `__all__` 的字面量成员。认不出的形状判死，不当「没导出」。"""
    for statement in tree.body:
        if not isinstance(statement, ast.Assign):
            continue
        if not any(
            isinstance(target, ast.Name) and target.id == "__all__" for target in statement.targets
        ):
            continue
        if not isinstance(statement.value, (ast.List, ast.Tuple)):
            raise AssertionError("__all__ 不是字面量列表/元组，本闸读不动它")
        return {
            item.value
            for item in statement.value.elts
            if isinstance(item, ast.Constant) and isinstance(item.value, str)
        }
    raise AssertionError("guards.py 没有 __all__")


def test_the_role_read_lives_in_exactly_one_function() -> None:
    """**本文件内**读 `user.role` 的判定只有一条，且登记的公开闸只是转发。

    措辞在 2026-12-17 步 A 从「全仓」收窄成「本文件」——旧那句**从来就不是它断的东西**：
    `_tree()` 只解析 `guards.py`，而 `services/roster/users.py` 另有五条 `cast(User.role, …)`
    （`list_users` 的回显、`resolve_user` 的写前快照、`_find_username` 的撞名预检、
    `_live_super_admin_ids` 的谓词，判据
    `grep -c "cast(User[.]role" src/kb/services/roster/users.py` → **5**；枚数从 4 变 5 是
    2026-12-17 步 A-4 添的 `read_actor_facts`，**它不红本闸**——本闸按单文件解析，
    跨文件加读结构上看不见，那条角色读的锚在
    `tests/test_roster_users.py` 而非这里）。那些读的是「库里躺着什么」，
    语义不是「站在这道闸前够不够格」，分界写在 `guards.py:_require_role` 函数头。
    留着「全仓」两个字会让下一个加展示读的人以为自己在违反一条闸，于是去绕开它——
    **一条名字比射程宽的守卫，比没有守卫更容易被绕**。

    这一族**测行为测不到**（见模块 docstring 第 4 条：差异只在真 MySQL 的静默折空串上），
    所以按写法守。三格各自挡一种漂移：
    - `select` 恰一条且在 `_require_role` 里 → 挡「新闸自带一份窄读」（两个真值来源，
      改了 A 忘了 B 的表现是「同一句脏值在两枚端点上给不同下场」）；
    - 登记的公开闸体内只调 `_require_role` → 挡「在闸里内联 `session.get(User, …)`」，
      那是规矩 11 整实体读的形状；
    - `__all__` 含各枚闸 → 挡「新闸写了但没登记」，`from ... import *` 的通路会静默少一枚。
    """
    tree = _tree()
    functions = _functions(tree)

    assert len(_select_calls(tree)) == 1, "guards.py 内读 user.role 的那条窄读不止一处"
    owners = [name for name, body in functions.items() if _select_calls(body)]
    assert owners == ["_require_role"], f"发 SELECT 的不是那唯一一处：{owners}"

    # 名单从 `GATES` 推而不是再抄一份字面量：抄第二份就是给「新闸进了 GATES 没进这里」
    # 留一个缝，而上面那发 `test_every_public_gate_is_registered_here` 管的是 GATES 对 guards，
    # 管不到这一格。
    for gate_name in GATES:
        calls = _call_names(functions[f"require_{gate_name}"])
        assert calls == ["_require_role"], f"require_{gate_name} 不再只是转发：{sorted(set(calls))}"

    # `__all__` 那一格不再在这里抄名单——`test_every_public_gate_is_registered_here`
    # 按同一份 AST 覆盖它，且覆盖的是「全部」而不是一个手写的子集（手写的子集正是漏登记
    # 会长出来的地方）。这里只留 `positive_id`：它不是闸，那一族的名单不认它。
    assert "positive_id" in _dunder_all(tree)


def test_every_public_gate_is_registered_here() -> None:
    """`guards.py` 里每一枚公开闸都必须出现在 `GATES` 与 `GATE_MESSAGES` 里。

    **这是本文件唯一挡「新闸漏登记」的用例**，而漏登记恰好是长出来最安静的一种坏法：
    `GATES` 只喂参数化，少一枚就是少几发用例，`make test` 的 passed 数变少而**没有任何一发红**
    ——步 C' 加的两枚就是这么在电池外待了一整步（`git log` 里那格的台账也没登记这笔）。
    行为用例挡不住它：没登记的闸照样按 `_require_role` 正确拒登，缺的只是「三种失败同句」
    那一族的覆盖，而那族的存在理由正是「写歪了不报错」。

    按 AST 数而不是按 `dir(guards_module)`：后者会把 `positive_id` 一类的公开件也带进来，
    于是名单要维护一份「哪些算闸」的第二真值。**判据只有一条形状**：模块级、公开、
    名字以 `require_` 开头。加一枚不符这个命名法的闸，先在这里红，而不是静默逃出射程。
    """
    declared = {
        node.name
        for node in _tree().body
        if isinstance(node, ast.FunctionDef) and not node.name.startswith("_")
    }
    gates = {name for name in declared if name.startswith("require_")}

    # `GATES` 的键是**闸名**（进 `detail.gate` 那一串，不带 `require_` 前缀），
    # AST 数出来的是**函数名**。两边不在同一层，所以下面那两发各自换形再比——
    # 直接 `gates == set(GATES)` 会在写完的当场红（本文件第一红就是这么来的）。
    assert gates == {f"require_{name}" for name in GATES}, (
        f"闸的名单与本文件的登记表分叉：{gates ^ {f'require_{name}' for name in GATES}}"
    )
    assert set(GATE_MESSAGES) == set(GATES), "话术表与登记表分叉"
    assert gates <= _dunder_all(_tree()), "有闸没进 `__all__`"


def test_the_registered_messages_are_pairwise_distinct() -> None:
    """五枚话术两两不同。**规矩 10 在话术这一面的直接判据**。

    单独一发而不是并进上面那发：上一发红时说的是「少一枚」，这一发红说的是「两枚顶了一句」，
    两种坏法的修法方向相反（补登记 vs 改文案）。合成一发的话，红话只有一条能读出来，
    而读的人不知道自己是缺名字还是缺差异。
    """
    messages = list(GATE_MESSAGES.values())
    assert len(set(messages)) == len(messages), "两枚闸共用了同一句话术"


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    with build_world(tmp_path) as built:
        yield built
