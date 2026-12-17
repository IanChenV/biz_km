r"""名册用例共用的「世界」：一台库 + 两个租户 + 五档角色 + 三个已补齐闭包的部门。

服务层那三份（`tests/test_roster_{users,departments,memberships}.py`）之外，
`tests/test_api_roster.py` 也拿它当种子——理由是同一份不变式在两层各断一次，
各造一份种子的下场是两层的「世界」悄悄长得不一样。

为什么共用而不是三个服务测试文件各种一份：本包的不变式是**跨模块**的——
「主部门与归属边是两件独立的事」（`memberships.py` 口径五）、「脏 `role` 在比较用与回显用
两个方向上答案相反」（`users.py` 口径一）、「闭包行缺失的两种下场」（`departments.py` 口径二）。
断言它们需要同一份种子；各自种一份的下场是每个文件只种到「能过自己那几条」为止，
而那几条跨模块的恰好没人种。

种子刻意只放最小集，且**不走被测路径**：`department` 那两行用工厂 + `build_closure` 手建，
因为 `create_department` 本身是被测对象之一（种子若走被测路径，建号用例的红话会变成
「种不出世界」而不是「这一格不对」）。`tests/test_roster_departments.py` 因此自己调
`create_department`，只借用本文件给的库与租户。

两条来自既有测试的纪律沿用：

1. 跑在**文件** SQLite 上而不是内存库——`TestClient` 在工作线程里执行端点，
   内存库是 SingletonThreadPool，端点会拿到另一条连接上的空库（`tests/test_api_identity.py`）。
2. id 全部在种子会话关闭前取成标量（`tests/test_acl_role_gates.py:World` 的理由）：
   脏值用例会把行 expire，之后再碰 ORM 属性会重载整行，撞上枚举列的行加载期炸点（规矩 11）。
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import String, cast, create_engine, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

import factories as f
import kb.db.models  # noqa: F401  # 登记全部模型，否则 create_all 漏表
from kb.core.db_sync import build_session_factory
from kb.db.base import Base
from kb.db.models import Department, DepartmentClosure, DepartmentMembership, User

#: 涂脏的角色值。**不是合法成员**是它的全部意义（规矩 11）。
#: 造它必须走裸 SQL：`enum_column` 的绑定处理会先把枚举外的值拒掉（`LookupError`），
#: 写得进去的那两条路都不经过 ORM（`tests/test_acl_role_gates.py` 同一条）。
DIRTY_ROLE = "overlord"

#: 打墓碑用的时间字面量。**只做输入、不做断言的右值**：裸 SQL 写进去的时间在两方言上回吐
#: 形状不同（SQLite 原样串、MySQL 经 `DATETIME(6)`），拿它比字符串是测方言不是测行为。
#: 住在本文件而不是一份 per-file 副本，因为 `user` 与 `department` 两侧都要造墓碑（判据
#: 在 `tests/test_roster_users.py` 的 `test_a_missing_foreign_or_tombstoned_target_is_the_same_404`
#: 与 `tests/test_roster_memberships.py` 的
#: `test_an_edge_to_a_tombstoned_department_is_still_listed`）。
TOMBSTONE_MOMENT = "2026-12-16 00:00:00"

#: 涂脏的状态值。与上面同一枚理由，但它是**另一个读者**，且这里原先那两句都被否证：
#:
#: 1. 那句「`users.py` 的 `_STOPPING_STATUSES` 认不出脏状态时按不停权算」**不可达**——
#:    那一支读的是客户端提交值，而它已经过 `_checked_status` 收窄，非法名在更早处就 422。
#:    名册写侧唯一读到库里脏 status 的地方是 diff 判定，后果是「任何合法 PUT 都算改变」，
#:    由 `tests/test_roster_users.py` 那一发钉。
#: 2. 那句「fail-open 的那一侧是对的」**方向反了**。真正读库里 status 的是
#:    `services/auth/login.py:_stop_reason` 与 `services/retrieval/principals.py:_load_user`，
#:    两处都写明「认不出的 status **停权**」（越权比查不到贵），与脏 role 的 fail-closed 同向。
#:
#: 两枚脏值仍要能同时存在：一枚证写侧的 diff 与比较闸，一枚证读侧停权（在各自的文件里钉）。
DIRTY_STATUS = "vanished"


@dataclass(frozen=True, slots=True)
class World:
    """一次用例的世界。所有坐标都是标量（见模块 docstring 第 2 条）。

    `admin_id` / `super_id` / `member_id` / `auditor_id` / `dept_admin_id` 各一枚，
    对应 `UserRole` 的五档中会在名册用例里出现的五档（`kb_admin` 是名册闸的放行档，
    `super_admin` 是角色闸的**唯一**放行档，其余三档用来钉「放行集没有悄悄扩」）。
    `foreign_admin_id` 是另一租户的 `kb_admin`：跨租户那一发要的是「他看不见本租户的账」。
    `poisoned_user_id` 是 `role` 被涂脏的那位，`poisoned_status_user_id` 是 `status` 被涂脏的那位。
    """

    factory: sessionmaker[Session]
    tenant_id: int
    other_tenant_id: int
    admin_id: int
    super_id: int
    member_id: int
    auditor_id: int
    dept_admin_id: int
    foreign_admin_id: int
    poisoned_user_id: int
    poisoned_status_user_id: int
    root_dept_id: int
    child_dept_id: int
    other_dept_id: int

    @contextmanager
    def session(self) -> Iterator[Session]:
        """开一枚新会话。

        **用例里要读回写入时必须先 `session.commit()`**，不能在同一个 `with` 里换会话读——
        服务层只 flush 不 commit（规矩 5），未提交的行在另一条连接上不可见（SQLite 文件库），
        而 HTTP 侧的提交点住在 `core/db_sync.py:get_session` 的 teardown。
        所以「测试自己 commit」不是破坏纪律，是把纪律里**属于调用方那一半**显式写出来：
        红话会是「这一发提交之后库里没有那行」而不是「读不到」，那正是我们要的差别。
        """
        with self.factory() as session:
            yield session

    # ------------------------------------------------------------------ 断言用的窄读
    def user_row(self, user_id: int, *, tenant_id: int | None = None) -> tuple[Any, ...]:
        """`user` 那五格。枚举两列**必须 `cast(..., String())`**，理由是本文件自己量出来的。

        这里原先写的是「逐列取即可避开规矩 11 的两种坏法」，**那句话被探针否证**：
        `enum_column` 是真 `Enum(values_callable=...)`，列级 select 同样走 result processor，
        所以 `select(User.role)` 对脏值行在 SQLite 上照样抛裸 `LookupError`
        （`cast` 后返回 `'overlord'`）。窄读挡住的是「整实体加载」那一族炸点
        （软删列、未声明的列、`setattr` 搬炸点），挡不住枚举列本身。
        `users.py:resolve_user` / `list_users` 两处读枚举都带 `cast`，本夹具与它们同形——
        不带的话「两枚脏值种子仍可窄读」那一发自证失败，而它正是用来钉这件事的。

        `tenant_id` 形参只为一枚种子存在：`foreign_admin_id` 住在**另一个**租户，
        按本租户过滤会 `NoResultFound`。谓词仍然显式带租户（规矩 14）——量具自己就得守
        「跨租户那一发要能读出『看不见』」，留一条不带 tenant 的读端等于把它变成定位工具。
        """
        with self.factory() as session:
            row = session.execute(
                select(
                    User.username,
                    User.display_name,
                    cast(User.role, String()),
                    cast(User.status, String()),
                    User.left_at,
                )
                .where(
                    User.tenant_id == (self.tenant_id if tenant_id is None else tenant_id),
                    User.id == user_id,
                )
            ).one()
        return tuple(row)

    def primary_dept(self, user_id: int) -> int | None:
        with self.factory() as session:
            return session.execute(
                select(User.primary_dept_id).where(User.id == user_id)
            ).scalar_one_or_none()

    def closure_rows(self, department_id: int) -> tuple[tuple[int, int], ...]:
        """一个部门的全部闭包行，`(ancestor_id, depth)` 升序。

        返回元组而不是集合：`(父, 子, 1)` 与 `(父, 子, 2)` 这类漂移在集合里会**少一行而不报错**,
        而断言要的是「整批行逐字相等」。
        """
        with self.factory() as session:
            rows = session.execute(
                select(DepartmentClosure.ancestor_id, DepartmentClosure.depth)
                .where(DepartmentClosure.descendant_id == department_id)
                .order_by(DepartmentClosure.ancestor_id.asc(), DepartmentClosure.depth.asc())
            ).all()
        return tuple((int(row.ancestor_id), int(row.depth)) for row in rows)

    def ancestor_rows(self, department_id: int) -> tuple[tuple[int, int], ...]:
        """一个部门**作为祖先**贡献的闭包行，`(descendant_id, depth)` 升序。

        与 `closure_rows`（它作为后代的那一侧）成对：口径二那条「父缺自反行 ⇒ 子少一行
        `(父, 子, 1)`」的坏形状只在祖先侧可见，只看后代侧的读法永远显示「这棵树是平的」。
        """
        with self.factory() as session:
            rows = session.execute(
                select(DepartmentClosure.descendant_id, DepartmentClosure.depth)
                .where(DepartmentClosure.ancestor_id == department_id)
                .order_by(DepartmentClosure.descendant_id.asc(), DepartmentClosure.depth.asc())
            ).all()
        return tuple((int(row.descendant_id), int(row.depth)) for row in rows)

    def edges(self, user_id: int) -> tuple[int, ...]:
        """一个人的归属边（升序），**带本租户谓词**。

        `is_primary` 那一列**刻意不读**：口径一说它是零读者，这里读它就等于给「列没人写」
        那句话配了一个读者，而下一次改动会以为它有下游。

        那句租户谓词是**补进来的**，原先这里没有，而 docstring 已经写着「被测读端的同形读法」——
        `read_user_departments` 一直是带的，所以同形那句当场不成立（跨租户脏行那一族用例
        把这条量具缺陷量了出来：不带谓词的读法会把别家租户的边算进本租户的账面集合，
        于是「回执少了东西」与「库里真有」两种坏法读起来一模一样）。
        不带租户的那一枚读法仍在，就是 `edge_rows`——它的存在理由正是「看得见别的租户的行」。
        """
        with self.factory() as session:
            rows = session.execute(
                select(DepartmentMembership.department_id)
                .where(
                    DepartmentMembership.tenant_id == self.tenant_id,
                    DepartmentMembership.user_id == user_id,
                )
                .order_by(DepartmentMembership.department_id.asc())
            ).all()
        return tuple(int(row.department_id) for row in rows)

    def edge_rows(self, user_id: int) -> tuple[tuple[int, int], ...]:
        """按 `user_id` 取边的 **`(tenant_id, department_id)`** 对（升序，不带租户谓词）。

        与 `edges` 的分工是判定而不是便利：`edges` 是「这个人的归属集合」（被测读端的同形读法），
        这一枚是「有没有别的租户的行挂着同一个 `user_id`」。要证的恰好是写端谓词里那条
        `tenant_id`（`memberships._apply_edges` 的 DELETE），而它**只有在不带租户的读法上
        才看得见后果**——带租户的读法把「误删」与「没误删」读成同一个结果。
        `id` 是全库自增的，正常数据里一个人的 `user_id` 不会跨租户重复，所以那一行只能手种。
        """
        with self.factory() as session:
            rows = session.execute(
                select(DepartmentMembership.tenant_id, DepartmentMembership.department_id)
                .where(DepartmentMembership.user_id == user_id)
                .order_by(
                    DepartmentMembership.tenant_id.asc(),
                    DepartmentMembership.department_id.asc(),
                )
            ).all()
        return tuple((int(row.tenant_id), int(row.department_id)) for row in rows)

    def is_primary_column(self, user_id: int) -> tuple[bool, ...]:
        """那枚没人写的布尔列的现值。**只被两枚用例读**：钉「插入走列默认」与
        「改主部门不刷边表」。这不是口径一的反例——用例读它恰恰是为了证明生产代码不读它
        （`memberships.py` 的 AST 断言那族钉后者）。
        """
        with self.factory() as session:
            rows = session.execute(
                select(DepartmentMembership.is_primary)
                .where(DepartmentMembership.user_id == user_id)
                .order_by(DepartmentMembership.department_id.asc())
            ).all()
        return tuple(bool(row.is_primary) for row in rows)

    def sessions_of(self, user_id: int) -> tuple[tuple[Any, ...], ...]:
        """这个人全部会话行的 `(revoked_at, revoke_reason)`，按 id 升序。

        停权撤销那一族断言的落点。走 `user_session` 表而不是 `services/auth` 的读端，
        因为**那个读端刻意不提供「取某人全部现役会话」**（`services/auth/sessions.py` 的取舍），
        而这里要的恰好是「还剩几张」的逐行形状。
        """
        with self.factory() as session:
            rows = session.execute(
                text(
                    "SELECT revoked_at, revoke_reason FROM user_session "
                    "WHERE user_id = :user_id ORDER BY id"
                ),
                {"user_id": user_id},
            ).all()
        return tuple((row.revoked_at, row.revoke_reason) for row in rows)


#: 本模块开出、**尚未交还**的引擎。唯一读者是下面那两枚函数。
#:
#: 为什么登记在模块级而不是改 `make_factory` 的返回值：它被**用体内**的直接调用消费而不是被
#: 夹具消费，所以计划里那句「给夹具加 finalizer」在那四份消费者文件上无处可加——要么改
#: 一百多处体内调用点（枚数与判据只钉在 `tests/conftest.py` 那枚 autouse 夹具的 docstring，
#: 一个数一份锚，抄第二份就会漂——本段此前那份抄本正是这么漂掉的），要么在这里记一笔。
#: 登记 + 逐用例清空 = 只动夹具不动用例，清空那一头挂在 conftest 上（一份钩子覆盖全部
#: 消费者与以后新增的）。
#:
#: `make_factory` 的调用点现量（2026-12-17 步 E' 收尾复跑，判据带 `--exclude=roster_support.py`）：
#: `grep -rn "rs.make_factory(" tests/*.py --exclude=roster_support.py` → **10 行 / 3 份文件**，
#: 分解是 `test_roster_support` 8 行量具自测、`test_process_bootstrap` 与 `test_roster_seed`
#: 各 1 行仓外调用；把 `-n` 换成 `-l` 得那三份。**计划预判的「现量 4 处命中」因此只对裸名
#: 在那一刻成立过**：同一条摘掉 `rs.` 前缀今天量到 13 行，本模块自己占 3 行
#: （定义、`make_world` 内部那一处、本段），余下 10 行即上面那个数——两代并列而不是覆盖，
#: D' 与 E' 各添了消费者。**那枚 `--exclude` 不是可选的**：摘掉它，本判据从 10 变 11，
#: 多的正是本段为说明判据而写出的那个字符串——这是本仓第五条「判据自污染」
#: （前四条：步 A'-1b 的 ENUM 取值序、步 C' 的 Core 侧 `insert()`、步 C' 复核的
#: `dispatch_acl_change` 裸名、步 D' 的 `bootstrap` 六处），且它是**第一条由「登记判据的命令」
#: 自己制造的**，与前四条的「量具形状看不见」不同因。
#: 规矩 25 那句「复扫用的散文自己不许举一个被排除的形状」在这里换了一种坏法：
#: 被排除的不是坐标形状而是一个模块名前缀，所以那三形状的复扫抓不到它。
#:
#: 这不是「把对象藏起来让 ResourceWarning 不出现」：登记表在每发用例结束时**真的 `dispose()`**，
#: 清空后 `len(_OPEN_ENGINES)` 为 0 是可断的（`tests/test_roster_support.py` 钉这条）。
#: 留着不 dispose 才只是把警告推迟到解释器退出。
_OPEN_ENGINES: list[Engine] = []


def make_factory(tmp_path: Path, name: str = "roster") -> sessionmaker[Session]:
    """建表并交出一枚会话工厂。`name` 分开是为了同一发用例里能开第二台库（跨库那族不需要）。

    **步 E' 之前这里从不交还引擎**，那是台账在册那笔 warnings 的产地（`ResourceWarning:
    unclosed database in <sqlite3.Connection>`）：文件库的连接留在池里，等引擎被回收时才由
    `sqlite3.Connection.__del__` 抱怨一句。旧那句「`make_factory` 把引擎吞在工厂里」因此
    只对返回值成立——引擎现在在 `_OPEN_ENGINES` 里，由 `tests/conftest.py` 的 autouse 夹具收。
    """
    engine: Engine = create_engine(f"sqlite:///{tmp_path / f'{name}.db'}")
    Base.metadata.create_all(engine)
    _OPEN_ENGINES.append(engine)
    return build_session_factory(engine)


def dispose_open_engines() -> int:
    """交还本模块登记的全部引擎，回**交还了几台**。空表时回 0，所以重复调用无害。

    `pop()` 而不是遍历后 `clear()`：`dispose()` 自己抛时（已释放的池二次 dispose 不会，
    但真文件被平台锁住会）登记表的形状要能指出「坏在第几台」，而不是整张表连带消失。

    **调用点两处**：`tests/conftest.py` 的 autouse 夹具（每发用例一次）与
    `tests/test_roster_support.py` 的量具自测（判据
    `grep -rn "dispose_open_engines()" tests/*.py | grep -v '^tests/roster_support.py'`）。
    用例自己**不该**调它——那是夹具的职责，用例里出现它等于把「交还」重新变成逐点手写。
    """
    disposed = 0
    while _OPEN_ENGINES:
        _OPEN_ENGINES.pop().dispose()
        disposed += 1
    return disposed


def make_world(tmp_path: Path, *, name: str = "roster") -> World:
    """建一台库再种最小集。多数用例要的就是这个。"""
    return seed_world(make_factory(tmp_path, name))


def seed_world(factory: sessionmaker[Session]) -> World:
    """往**给定的**工厂里种最小集。两个部门各有完整闭包行，第三个部门（`other_dept_id`）也有——
    归属边那一族要能同时挂两个部门，而 `require_live_departments` 判的就是自反行在不在。

    **`department_closure` 三行是手工写的**（工厂 + `build_closure`），不是 `create_department`
    建的，理由在模块 docstring 第 2 段。手工写的形状与写侧产出的形状是**同一条不变式的两处实现**
    （`departments._write_closure` 的 docstring 点名了这件事），所以这里种出来的树
    与真路径建出来的树逐字相同——`tests/test_roster_departments.py` 里有一条用例专门钉它。

    拆成两枚函数是 HTTP 族用例逼出来的：`tests/test_api_roster.py` 要先拿到 `Engine`
    （测试结束要 `dispose`，否则文件库的连接在 Windows/macOS 上留活句柄），而 `make_world`
    把引擎吞在工厂里。合并成一枚时调用方只能去猜 `factory.kw["bind"]`——那是私有形状。

    **2026-12-17 步 E' 起这枚拆分的理由换了一半**：`make_factory` 现在把引擎登记在
    `_OPEN_ENGINES` 上，「拿到 `Engine` 才能 dispose」因此不再成立（`dispose_open_engines`
    就够），而「空库种子 vs 最小集种子」那半仍是两枚函数的分界。上面那句按追加式留作 C' 读数。
    """
    with factory() as session:
        tenant = f.make_tenant(session, "acme")
        other_tenant = f.make_tenant(session, "other")

        super_user = f.make_user(session, tenant, "root", role="super_admin")
        admin = f.make_user(session, tenant, "admin", role="kb_admin")
        member = f.make_user(session, tenant, "alice", role="member")
        auditor = f.make_user(session, tenant, "watcher", role="auditor")
        dept_admin = f.make_user(session, tenant, "deptboss", role="dept_admin")
        foreign_admin = f.make_user(session, other_tenant, "alien", role="kb_admin")
        poisoned = f.make_user(session, tenant, "poisoned", role="member")
        poisoned_status = f.make_user(session, tenant, "poisonedstatus", role="member")

        root = f.make_department(session, tenant, "研发中心")
        child = f.make_department(session, tenant, "内核组", parent=root)
        other = f.make_department(session, tenant, "财务部")
        f.build_closure(session, root, [])
        f.build_closure(session, child, [root])
        f.build_closure(session, other, [])

        # 涂脏两列。裸 SQL：ORM 的枚举绑定会先把成员外的值拒掉（见模块常量注释）。
        session.execute(
            text("UPDATE user SET role = :role WHERE id = :id"),
            {"role": DIRTY_ROLE, "id": poisoned.id},
        )
        session.execute(
            text("UPDATE user SET status = :status WHERE id = :id"),
            {"status": DIRTY_STATUS, "id": poisoned_status.id},
        )
        session.commit()

        return World(
            factory=factory,
            tenant_id=int(tenant.id),
            other_tenant_id=int(other_tenant.id),
            admin_id=int(admin.id),
            super_id=int(super_user.id),
            member_id=int(member.id),
            auditor_id=int(auditor.id),
            dept_admin_id=int(dept_admin.id),
            foreign_admin_id=int(foreign_admin.id),
            poisoned_user_id=int(poisoned.id),
            poisoned_status_user_id=int(poisoned_status.id),
            root_dept_id=int(root.id),
            child_dept_id=int(child.id),
            other_dept_id=int(other.id),
        )


def tombstone_department(world: World, department_id: int) -> None:
    """给一个部门打墓碑（裸 SQL：本步没有删除通路，被测路径造不出这一行）。

    **不能拿 `user` 表那条 UPDATE 代劳**：那条写死在 `user` 上，喂部门 id 进去会按 id 撞上
    **同号的用户行**并把人家软删掉——种子被悄悄改掉，而「部门已软删」那一发因为部门其实
    还活着而绿不起来。两张表同名列不等于同一个量具（`tests/test_roster_users.py` 踩过一次）。
    """
    with world.factory() as session:
        session.execute(
            text("UPDATE department SET deleted_at = :when WHERE id = :id"),
            {"when": TOMBSTONE_MOMENT, "id": department_id},
        )
        session.commit()


def make_department_row(
    world: World,
    name: str,
    *,
    parent_id: int | None = None,
    level: int = 1,
    with_closure: bool = True,
    tenant_id: int | None = None,
) -> int:
    """直接落一行 `department`（可选带自反闭包行），返回它的 id。

    存在的理由是**造坏形状**：`create_department` 不产出「缺自反行的部门」也不产出
    「跨租户的部门」，而那两枚恰好是 409 与 422 两条分支各自的唯一输入。
    `with_closure=False` 就是 409 那一支的种子。
    """
    tenant = world.tenant_id if tenant_id is None else tenant_id
    with world.factory() as session:
        department = Department(
            tenant_id=tenant, name=name, parent_id=parent_id, level=level, sort_order=0
        )
        session.add(department)
        session.flush()
        department_id = int(department.id)
        if with_closure:
            session.add(
                DepartmentClosure(
                    tenant_id=tenant,
                    ancestor_id=department_id,
                    descendant_id=department_id,
                    depth=0,
                )
            )
        session.commit()
    return department_id


__all__ = [
    "DIRTY_ROLE",
    "DIRTY_STATUS",
    "TOMBSTONE_MOMENT",
    "World",
    "dispose_open_engines",
    "make_department_row",
    "make_factory",
    "make_world",
    "seed_world",
    "tombstone_department",
]
