"""角色闸**并列**钉：同一份角色读、各自的话术、同一个失败划分。

**现量八枚闸**（判据 `grep -c '^_NOT_.*_MESSAGE = ' src/kb/services/acl/guards.py`）。
**2026-12-22 格 23 起多出 `mcp_admin`**，它把上一格那种「本文件此前没有的形状」**从一次变成一族**：
`_MCP_ADMIN_ROLES` 与 `_SUPER_ONLY_ROLES` 的成员也逐字相同（只有 `super_admin`），于是本文件
现在有两对「共享判定而不共享裁决」的常量，`is not` 那一锚从一发变成两发。
**两对的分叉轴不同，而第二对的代价更硬**：ops / audit 那对若并成一枚常量，将来「运维开放给值班」
会连带放开审计；role_admin / mcp_admin 这对若并掉，将来「把 MCP 管理开给 `kb_admin`」会连带把
**设定别人的角色**也开给 `kb_admin`——那是 `_SUPER_ONLY_ROLES` 注释里那条唯一的自我升格通路。
所以这一对的独立常量不是「两种能力」的抽象主张，是一条具体的越权线。
另有一格刻意**不做**：不因为「两对形状相同」就把 `is not` 抽成一发参数化——两对要挡的坏法长在
不同两处代码上，合成一发后红话只说得出「有对常量被并了」而说不出哪一族，修法因此也定不下来。

**2026-12-20 格 8 起本文件收七枚闸**（多出 `ops_reader`）。这一枚带来的是本文件此前没有的一种
靶子：**两枚闸的放行集成员逐字相同，而它们是两枚独立常量**。那种形状下所有成员断言都会照绿
（成员确实相同），所以「共享判定而不共享裁决」这句话只能靠**常量身份**钉——
`test_the_ops_reader_set_is_a_separate_constant_with_the_same_members` 里那发 `is not` 是本文件
唯一读得出这件事的断言。它挡的坏法恰好是最省事的写法：`_OPS_READER_ROLES = _AUDIT_READER_ROLES`
一行搞定，五枚成员断言一字不改而语义已经合并，下一次「审计只留给合规」会连带改掉运维面。
另一格刻意**不做**：不在取样表上追求「每枚闸取不同角色」——两枚读侧闸今天能拒的有内容的档位
就只有 `kb_admin`，硬造差异只能靠摘掉一个真成员，那是拿测试改写裁决。分叉留给集合常量那一格管。

**2026-12-20 格 4 起本文件收六枚闸**（多出 `audit_reader`）。这一步在本文件里留下一条比新闸本身
更要紧的改动：下面那发「三种失败同句」原本把 `insufficient_role` 的取样角色**写死成 `auditor`**，
那等于把「auditor 在每一枚闸上都是那个不够格的人」当成公理钉在测试里——它是 `guards.py` 里
「`auditor` 同理不在」那句话的测试化身。放行 auditor 的第一笔真实成本不在新端点、不在新页面，
而在**把这条隐含假设改成按闸显式取样**（`INSUFFICIENT_ROLE_SAMPLE`），两种偷懒的绕法各自的坏法
写在那张表的注释里。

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
    _AUDIT_READER_ROLES,
    _MCP_ADMIN_ROLES,
    _NOT_AUDIT_READER_MESSAGE,
    _NOT_DOCUMENT_ADMIN_MESSAGE,
    _NOT_GRANT_ADMIN_MESSAGE,
    _NOT_KB_ADMIN_MESSAGE,
    _NOT_MCP_ADMIN_MESSAGE,
    _NOT_OPS_READER_MESSAGE,
    _NOT_ROLE_ADMIN_MESSAGE,
    _NOT_ROSTER_ADMIN_MESSAGE,
    _OPS_READER_ROLES,
    _SUPER_ONLY_ROLES,
    require_audit_reader,
    require_document_admin,
    require_grant_admin,
    require_knowledge_base_admin,
    require_mcp_admin,
    require_ops_reader,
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
#: **2026-12-17 步 A 起这里是五枚，与 `guards.py` 的公开闸齐平；2026-12-20 格 4 起六枚，
#: 同日格 8 起七枚，2026-12-22 格 23 起八枚。**「与公开闸齐平」这句话自步 A 起就不是靠人记得，
#: 而是由 `test_every_public_gate_is_registered_here` 按 AST 钉着——下面那段「静默族」是它上任前
#: 唯一的现场证据。
#: 此前只登记两枚——步 C' 加 `roster_admin` / `role_admin` 时没回来加这里，那两枚因此
#: 吃不到下面那套「三种失败同句 + `gate` 点名 + 不回显脏值」的电池，**不红，是静默族**
#: （判据两条：`grep -c "^def require_" src/kb/services/acl/guards.py` 与本 dict 的枚数）。
#: 本步补登记时逐条核过那三发的谓词对 `role_admin` 仍然成立：
#: 当年 `insufficient_role` 那格取 `auditor`，它在 `_SUPER_ONLY_ROLES` 之外，照拒；
#: `unknown_user` 与 `unrecognized_role` 两格与放行集无关。
#: **那句「取 auditor」到格 4 不再对所有闸成立**（`audit_reader` 放行 auditor），
#: 取样因此从写死一枚换成按闸 keyed 的 `INSUFFICIENT_ROLE_SAMPLE`——
#: 上面那句「核过成立」读的是当时那五枚，别把它当成一条与放行集无关的通则。
#: **唯一不能并进来的是放行集本身**——那一族断言住在下面的 `_SHARED_SET_GATES`，只收读
#: `_ADMIN_ROLES` 的四枚；`audit_reader` 读另一枚，它的开合划分单发钉。
#: 枚数守恒由 `test_every_public_gate_is_registered_here` 钉，不再靠人记得。
GATES: dict[str, Callable[..., None]] = {
    "grant_admin": require_grant_admin,
    "document_admin": require_document_admin,
    "roster_admin": require_roster_admin,
    "role_admin": require_role_admin,
    "knowledge_base_admin": require_knowledge_base_admin,
    "audit_reader": require_audit_reader,
    "ops_reader": require_ops_reader,
    "mcp_admin": require_mcp_admin,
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
    "audit_reader": _NOT_AUDIT_READER_MESSAGE,
    "ops_reader": _NOT_OPS_READER_MESSAGE,
    "mcp_admin": _NOT_MCP_ADMIN_MESSAGE,
}


#: 每枚闸上「身份对、权限不够」那一格的取样角色。**2026-12-20 格 4 从写死一枚改成按闸 keyed。**
#:
#: 原样是 `insufficient_role: world.user_of[UserRole.AUDITOR]`，五枚闸共用——那把「auditor 在每一枚
#: 闸上都不够格」当成公理钉进了测试。它与 `guards.py` 里「`auditor` 同理不在」是同一句话的两种写法，
#: 因此放行 auditor 的代价**不在新端点也不在新页面**，在这条假设必须显式化（模块 docstring 有账）。
#:
#: 两种偷懒的绕法各自坏在哪，写在这里是为了下一个人在红话面前不必重新推：
#: - **把 auditor 从 `_AUDIT_READER_ROLES` 里摘掉**：那是用测试改写裁决——用户 2026-12-20 明的
#:   边界正是「让 auditor 第一次有实效」，摘掉它等于把这一格的验收项删掉来让旧用例通过。
#: - **给那一发加豁免（`if gate_name == "audit_reader": continue`）**：跳过的是「三种失败同句 +
#:   `gate` 点名 + 话术不借用」整族覆盖，而那一族的存在理由就是「写歪了不报错」。新闸恰好是唯一
#:   没被它照过的闸，是本文件最不该静默的一格。
#:
#: 所以 `audit_reader` 换 **`kb_admin`** 取样。它在新放行集之外，且今天确实进得去其余四枚管理面——
#: 是一个**有内容**的拒绝样例：拿 `member` 取样只能证「这个人到处都不够格」，证不出两枚放行集
#: 真的在某一档上分叉过。**这张表因此同时是裁决的记录**：哪一档人被哪一枚闸挡在外面，逐格在册。
#: 少登记一枚会红在 `test_every_public_gate_is_registered_here`（不靠 `KeyError` 半路炸）。
#:
#: **`ops_reader` 也取 `kb_admin`，这不是抄上一行**：两枚读侧闸的成员集今天逐字相同，
#: 所以「被它挡住且有内容的那一档」今天只能是同一档。这一格的意图写在别处——
#: 两枚闸的**分叉**由 `test_the_ops_reader_set_is_a_separate_constant_with_the_same_members`
#: 钉（常量身份与对管理面的交集），而不是由取样表钉；取样表钉的是「每一枚闸确实拒了某个
#: 有角色的人」。等有一天两枚集合真分叉（例如运维开放给 `kb_admin` 而审计不开放），
#: 这张表会跟着分叉，而那一刻正是它该红一次的时候。
#:
#: **`mcp_admin` 也取 `kb_admin`，但它的理由与上面那格不是同一条**：上面那格是「两枚读侧闸成员
#: 恰好相同，所以有内容的拒绝样例今天只能是同一档」；这一格是**按能力挑的**——`kb_admin` 能建库、
#: 能改名册、能删文档，就是不能配外部服务，也不能设定别人的角色。所以它是「MCP 管理面凭什么不放行
#: `kb_admin`」这句话唯一有内容的行为读数（取 `member` 只能证「这人到处都不够格」）。
#: 顺带一格形状：`role_admin` 与 `mcp_admin` 的放行集逐字相同而取样档位不同（前者 `auditor`、
#: 后者 `kb_admin`）——那正是「这张表按闸说话、不按集合说话」的第一次兑现，别把它读成不一致。
INSUFFICIENT_ROLE_SAMPLE: dict[str, UserRole] = {
    "grant_admin": UserRole.AUDITOR,
    "document_admin": UserRole.AUDITOR,
    "roster_admin": UserRole.AUDITOR,
    "role_admin": UserRole.AUDITOR,
    "knowledge_base_admin": UserRole.AUDITOR,
    "audit_reader": UserRole.KB_ADMIN,
    "ops_reader": UserRole.KB_ADMIN,
    "mcp_admin": UserRole.KB_ADMIN,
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

    **`auditor` 不在这一枚里，从今天起不等于「它填进 `user.role` 不改变任何判定」**——
    `guards._AUDIT_READER_ROLES` 是 `rules/acl.md` 那格「骨架在、通路无」的第一次兑现。
    本句只说「审计读端不是管理面」，那一半的读数钉在下面那发，**别把这两枚集合的差读成一处疏漏**。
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


def test_the_audit_reader_set_is_exactly_the_two_audit_roles() -> None:
    """`_AUDIT_READER_ROLES == {auditor, super_admin}`，且它与 `_ADMIN_ROLES` **不是同一个集合**。

    形状与上面那发字面值锚逐字同构（`_ADMIN_ROLES` 单独钉、开合一致性另发钉，两个方向相反的变异
    各命中一发）。要分开钉的理由在这一枚更强：**把 `auditor` 并进 `_ADMIN_ROLES`** 与
    **把 `kb_admin` 并进 `_AUDIT_READER_ROLES`** 是两次方向相反的扩权，而两枚集合一旦相等，
    下面那发开合锚就再也分不出它们——只剩这一发红，且它红的时候说的是「两件事又并成一件事了」。

    最后一格断的是**交集恰为 `super_admin`**：这是「能改东西」与「能看所有人的 ip / 登录时刻 /
    工具轨迹是两种能力」这句话唯一的集合级写法。它比 `!=` 强——`!=` 在「两边只差一档」与
    「两边完全无关」上同红，而这一格的意图是**只有那一枚全局角色两边都过**。
    """
    assert frozenset({UserRole.AUDITOR, UserRole.SUPER_ADMIN}) == _AUDIT_READER_ROLES
    assert UserRole.KB_ADMIN not in _AUDIT_READER_ROLES
    assert UserRole.DEPT_ADMIN not in _AUDIT_READER_ROLES
    assert _AUDIT_READER_ROLES != _ADMIN_ROLES
    assert frozenset({UserRole.SUPER_ADMIN}) == _AUDIT_READER_ROLES & _ADMIN_ROLES


@pytest.mark.parametrize("role", list(UserRole))
def test_the_audit_reader_gate_opens_only_for_the_audit_roles(world: World, role: UserRole) -> None:
    """`audit_reader` 的开合逐字等于 `role in _AUDIT_READER_ROLES`。

    **这是 `auditor` 第一次有任何一格判定读它**——此前这个角色在 `src/` 里只出现在枚举声明与
    一句注释里，填进 `user.role` 不改变任何一格的判定结果。所以这一发不是「又一枚闸的行为证明」，
    它是 `rules/acl.md` 那个三档状态里第三档（骨架在、通路无）向第二档移动的那一格读数。

    与 `_SHARED_SET_GATES` 那一发刻意分成两发：那几枚断的是「同一批人在几枚闸上逐字同形」，
    本枚断的是「这一枚的划分与它们**不同**」。合成一发的话，「把 audit_reader 也读 `_ADMIN_ROLES`」
    会让两发一起绿（因为共用集合正是那种坏法本身）。
    `kb_admin` 是这一发最承重的一档：它在管理面上到处放行、在这里被拒，是「两种能力」这句话
    在行为上唯一可量的形状。
    """
    refusal = world.refuse(require_audit_reader, user_id=world.user_of[role])
    expected_open = role in _AUDIT_READER_ROLES
    assert (refusal is None) is expected_open, f"{role} 在 audit_reader 闸上下场不对"
    if refusal is not None:
        assert refusal.detail["reason"] == "insufficient_role"
        assert refusal.detail["gate"] == "audit_reader"


def test_the_ops_reader_set_is_a_separate_constant_with_the_same_members() -> None:
    """`_OPS_READER_ROLES` 的成员与审计那枚今天逐字相同，而它是**另一枚对象**。

    本格唯一新形状的锚，四格各挡一种漂移：
    - **字面值**：挡「顺手把 `kb_admin` 并进运维面」（那是把「能改东西」当成「能看运营账」，
      与第六枚摘 `kb_admin` 是同一条理由的第二次兑现）。
    - **`is not`**：挡「省事写成 `_OPS_READER_ROLES = _AUDIT_READER_ROLES`」。这一格是**唯一**
      读得出「两枚闸共享判定而不共享裁决」的断言——成员断言在别名写法下全部照绿，
      因为成员确实相同。少了它，「今天同集不等于同一件事」这句话就只有注释没有牙齿。
    - **与 `_ADMIN_ROLES` 的交集恰为 `super_admin`**：与审计那枚同构，挡的是方向相反的扩权。
    - **不断两枚读侧集合相等**：那会把「审计留给合规、运维开放给值班」那次**正当的**收窄钉成常红。
      分叉的代价由上面的 `is not` 与下面那发按成员开合的锚分别承担，不需要一条相等断言代管。
    """
    assert frozenset({UserRole.AUDITOR, UserRole.SUPER_ADMIN}) == _OPS_READER_ROLES
    assert UserRole.KB_ADMIN not in _OPS_READER_ROLES
    assert UserRole.DEPT_ADMIN not in _OPS_READER_ROLES
    assert _OPS_READER_ROLES is not _AUDIT_READER_ROLES, "两枚读侧闸共用了同一枚集合常量"
    assert _OPS_READER_ROLES != _ADMIN_ROLES
    assert frozenset({UserRole.SUPER_ADMIN}) == _OPS_READER_ROLES & _ADMIN_ROLES


@pytest.mark.parametrize("role", list(UserRole))
def test_the_ops_reader_gate_opens_only_for_the_ops_roles(world: World, role: UserRole) -> None:
    """`ops_reader` 的开合逐字等于 `role in _OPS_READER_ROLES`。

    与审计那枚分成两发而不是并成一发的理由同 `audit_reader` 那发的末段：**并进来会让
    「两枚闸读同一枚集合」这种坏法一起绿**——而这一枚上那种坏法有了新形状（成员相同、
    常量分开），行为锚只能证「开合划分对」，证不了「它们各自是一张独立的表」。
    所以这一发与上一发是两件事：这里量行为，那里量常量身份。
    """
    refusal = world.refuse(require_ops_reader, user_id=world.user_of[role])
    expected_open = role in _OPS_READER_ROLES
    assert (refusal is None) is expected_open, f"{role} 在 ops_reader 闸上下场不对"
    if refusal is not None:
        assert refusal.detail["reason"] == "insufficient_role"
        assert refusal.detail["gate"] == "ops_reader"


def test_the_mcp_admin_set_is_a_separate_constant_with_the_same_members_as_role_admin() -> None:
    """`_MCP_ADMIN_ROLES` 今天与 `_SUPER_ONLY_ROLES` 成员逐字相同，而它是**另一枚对象**。

    与运维那发同构，但挡的是另一条通路，所以四格各改一处：
    - **字面值**：挡「顺手把 `kb_admin` 并进 MCP 管理面」。这一格不是抽象的扩权——它是本仓
      唯一那条自我升格通路的旁支：能配外部服务的人若同时是 `kb_admin`，他手上就凑齐了
      「改授权 + 建库 + 配一条把远端工具塞进问答的 allowlist」，而拦着他的本来只剩
      「设定角色」那一档。
    - **`is not`**：挡 `guards.py` 里最省事的那种写法（`_MCP_ADMIN_ROLES = _SUPER_ONLY_ROLES`）。
      成员断言在别名上**全部照绿**——成员确实相同，所以这一格是这里唯一读得出「两枚闸共享判定
      而不共享裁决」的断言。少了它，「放开 MCP 不等于放开设定角色」就只有注释没有牙齿。
    - **三档 not-in**：`kb_admin` / `dept_admin` / `auditor` 各钉一次。前一个是本闸唯一**有内容**的
      拒绝样例（其余四枚管理面都放行它），后两个是为了让「只有 `super_admin`」这句不靠枚数说话——
      只断 `kb_admin` 的那份字面量若被改成 `{kb_admin, super_admin}`，not-in 那一格会跟着失效。
    - **不断它与 `_SUPER_ONLY_ROLES` 相等**：与运维那发同一条理由。把两枚集合的**相等**钉成断言，
      就等于把「MCP 开放给值班 SRE 而设定角色不开放」那次正当收窄钉成常红。
      分叉的代价由上面的 `is not` 与下面那发按成员开合的锚分别承担。
    """
    assert frozenset({UserRole.SUPER_ADMIN}) == _MCP_ADMIN_ROLES
    assert UserRole.KB_ADMIN not in _MCP_ADMIN_ROLES
    assert UserRole.DEPT_ADMIN not in _MCP_ADMIN_ROLES
    assert UserRole.AUDITOR not in _MCP_ADMIN_ROLES
    assert _MCP_ADMIN_ROLES is not _SUPER_ONLY_ROLES, "两枚只放 super 的闸共用了同一枚集合常量"


@pytest.mark.parametrize("role", list(UserRole))
def test_the_mcp_admin_gate_opens_only_for_super_admin(world: World, role: UserRole) -> None:
    """`mcp_admin` 的开合逐字等于 `role in _MCP_ADMIN_ROLES`。

    **它是本包唯一一枚「按角色逐档钉」的只放 super 的闸**——`role_admin` 自 2026-12-16 起只在
    取样表里吃一档（`auditor`）。这条不对称是刻意的而不是抄漏：逐档扫在这里只有五发成本，
    而它挡住的是「给 MCP 管理面加一档放行」这种**没有任何别处会红**的扩权
    （`role_admin` 那一族的同形状由 `tests/test_roster_users.py` 与 `test_api_roster.py` 从端点侧
    挡着，落点不同，别拿那边的读数顶这里）。

    不并进 `_SHARED_SET_GATES`：那几枚断的是「同一批人在几枚闸上逐字同形」，而本枚的划分与它们
    **本来就不同**（`kb_admin` 在管理面放行、在这里被拒），并进去会让下面那发共享集合的锚变成
    一条错断言——`rules/acl.md` 里 `role_admin` 被排除在同一张表外时写的就是这一句。
    """
    refusal = world.refuse(require_mcp_admin, user_id=world.user_of[role])
    expected_open = role in _MCP_ADMIN_ROLES
    assert (refusal is None) is expected_open, f"{role} 在 mcp_admin 闸上下场不对"
    if refusal is not None:
        assert refusal.detail["reason"] == "insufficient_role"
        assert refusal.detail["gate"] == "mcp_admin"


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
        # 按闸取样：这枚闸上「身份对而权限不够」的那一档人是登记表里的，不是全局假设。
        "insufficient_role": world.user_of[INSUFFICIENT_ROLE_SAMPLE[gate_name]],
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


def _detail_dict_keys(fn: ast.FunctionDef) -> set[str]:
    """函数体内 dict 字面量的**字符串常量键**集合。

    调用方按 `"reason" in ...` 筛「谁在造 detail」，而不是「谁写过 dict」——后者会让任何
    顺手建一个无关 dict 的函数假红在这一发上，而假红的那一发指向的是错的那件事。
    只认常量键：`detail={**base, "gate": gate}` 那种拼装仍命中（它带常量键），而
    `detail=some_mapping_variable` 不命中——要绕过本闸得先把常量键那一格拆走，拆走就等于
    漏掉 `gate`，那一半由行为用例（逐格断 `detail["gate"]`）兜住。
    """
    keys: set[str] = set()
    for node in ast.walk(fn):
        if not isinstance(node, ast.Dict):
            continue
        for key in node.keys:
            if isinstance(key, ast.Constant) and isinstance(key.value, str):
                keys.add(key.value)
    return keys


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
    """`guards.py` 里每一枚公开闸都必须出现在 `GATES`、`GATE_MESSAGES` 与取样表里。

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
    # 取样表也在这一发里，不另起一发：它漏一格的坏法与话术表漏一格**逐字同形**——
    # 「三种失败」那一发按 `sorted(GATES)` 参数化，少一格就是那一格安静地不吃电池。
    # 让它红在这里而不是在 `KeyError` 上，是因为 KeyError 会指向测试代码写坏了，
    # 而事实是「新闸没登记」——修的方向不同（`rules/acl.md` 的口径分册理由同此）。
    assert set(INSUFFICIENT_ROLE_SAMPLE) == set(GATES), "不够格取样表与登记表分叉"


def test_the_sampling_table_records_a_real_divergence(world: World) -> None:
    """取样表不是走过场：**它登记的每一档人确实被对应那枚闸挡着，且不同闸取样过不同角色**。

    这一发守的是 `INSUFFICIENT_ROLE_SAMPLE` 自己的两种坏法，两者都不会让别的用例红：
    - **取样取到放行集里的人**：`insufficient_role` 那一格会变成「放行了」而红在参数化那发，
      但红话指向的是那枚闸而不是这张表——这一发把归因提前，并逐格点名。
    - **整表退化成同一个角色**（有人「统一一下」把六格全写回 `auditor`）：那是把
      「两枚放行集分叉」这件事从测试里抹掉，而抹掉的正是本文件为格 4 新买的那点射程。
      所以这里断「表里至少有一格与其余不同」这个结构性质，而不是只断行为。
    """
    sampled = set(INSUFFICIENT_ROLE_SAMPLE.values())
    assert len(sampled) >= 2, f"取样表退化成一档角色：{sampled}"

    for gate_name, role in INSUFFICIENT_ROLE_SAMPLE.items():
        refusal = world.refuse(GATES[gate_name], user_id=world.user_of[role])
        assert refusal is not None, f"{role} 在 {gate_name} 上其实放行，取样不对"
        assert refusal.detail["reason"] == "insufficient_role", (
            f"{gate_name} 对 {role} 报的不是权限不够：{refusal.detail}"
        )


def test_the_refusal_vocabulary_has_one_construction_site_and_three_words() -> None:
    """`detail` 只有一处构造、`reason` 只有三个词。**八枚闸共用，枚数涨而这两个数不动**。

    为什么是 AST 而不是注释里的一条 grep：本格的初稿给的就是两条文本判据，**两条各自被自己否证**
    ——注释正文写出了被数的那个形状，于是那条 grep 抓到它自己要排除的东西（一次报 2 一次仍报 2，
    真值是 3 与 1）。规矩 25 说「复扫用的散文自己不许举一个被排除的形状」，同一个坑在计数判据上
    一模一样且更阴：数对不上时人倾向改代码而不是改判据。按节点数之后，注释写什么都抓不到。

    两个数各挡一种漂移（构造点按「谁的 dict 里有 `reason` 这一格」认，不按「谁写过 dict」认——
    后者会让任何一个顺手建无关 dict 的函数假红在这里，而那指向的是错的那件事）：
    - **构造点 > 1**：有人绕过 `_refused` 直接 `raise PermissionDeniedError(detail=…)`，
      那正是「同一件事两个真值来源」——`gate` 键会在其中一处漏掉，而漏的那处的日志与另一枚闸
      逐字节相同（`core/errors.py` 那句不打 message）。
    - **词 > 3**：新增一档 reason。三种成因在八枚闸上是同一件事，第四种词要新维护一张
      「哪个闸报哪种」的对照表，而那张表没有任何一发用例能证它填全了。
    """
    tree = _tree()
    functions = _functions(tree)

    builders = [name for name, body in functions.items() if "reason" in _detail_dict_keys(body)]
    assert builders == ["_refused"], f"造 detail 的不止一处：{builders}"

    words = {
        arg.value
        for call in ast.walk(functions["_require_role"])
        if isinstance(call, ast.Call)
        and isinstance(call.func, ast.Name)
        and call.func.id == "_refused"
        for arg in call.args[2:3]
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str)
    }
    assert words == {"unknown_user", "insufficient_role", "unrecognized_role"}, (
        f"闸内失败划分变了：{sorted(words)}"
    )


def test_the_registered_messages_are_pairwise_distinct() -> None:
    """八枚话术两两不同。**规矩 10 在话术这一面的直接判据**。

    单独一发而不是并进上面那发：上一发红时说的是「少一枚」，这一发红说的是「两枚顶了一句」，
    两种坏法的修法方向相反（补登记 vs 改文案）。合成一发的话，红话只有一条能读出来，
    而读的人不知道自己是缺名字还是缺差异。

    **新立 `audit_reader` 那一句必须与其余五句不同**：闸名虽进 `detail.gate`，
    但 message 是会进响应体的（`core/errors.py`），把「无权查看审计记录」写成
    「无权修改知识库」会让排查的人去翻 `knowledge_base` 表，而那一发从未碰过它。
    """
    messages = list(GATE_MESSAGES.values())
    assert len(set(messages)) == len(messages), "两枚闸共用了同一句话术"


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    with build_world(tmp_path) as built:
        yield built
