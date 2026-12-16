r"""自建名册三张表在真 MySQL 8.4 上的读数（默认 skip）。

`tests/test_roster_departments.py` / `_users.py` / `_memberships.py` 那批替身级钉的是**契约形状**：
守卫次序、同句档位、游标翻页、回执的 added/removed。本文件一条都不重复，
只取 SQLite 结构性给不出的读数——每一发旁边写着「为什么替身级出不来」：

1. **索引集与列形状**（R1）。双流比对读的是生成的**文本**，这里读 `information_schema` 里
   此刻真的建出了什么。两件事只能这样量：`uq_membership_user_department` **不含 `tenant_id`**
   （规矩 14 那条键作用域在本表上是个已知缺口），以及 `department` 上**零枚 name 索引**——
   后者当场改掉 `departments.py:_find_sibling` 理由那一半（见 R3 与本文件第 3 节措辞）。
   同一发还量到 `is_primary` **没有库侧默认**（`server_default` 缺席），兜住 `_apply_edges` 那句
   不带值 INSERT 的是 ORM 的 Core 侧默认；省略它的裸 SQL 在两侧都硬失败——**差别在通路不在方言**，
   本文件初稿那句「SQLite 上同一句永远成功」由现量否证。
2. **唯一键真咬**与**逐条 savepoint 的失败半径**（R2）。批量 INSERT 撞键会整条回滚，
   「有一条已在」会让其余该插的边也没插——那段论证此前只有源码读据。
3. **collation**（R3）。`utf8mb4_0900_ai_ci` 折叠大小写**与重音**，SQLite 两者都不折叠，
   于是「这两个名字算不算同一个部门」在两引擎上是两个答案，而 `func.lower()` 那句
   在真库上冗余、在替身级承重——一句话在两个引擎上承重相反，只有两边都跑才写得出来。
   同一发还量到 **REPEATABLE READ 的读视图**：一条 Session 建立读视图**之后**别家提交的行，它自己
   再也读不到（新 Session 才读得到）。SQLite 每语句起一个新事务，这一族在替身级**结构性出不来**，
   而它正是规矩 15「回读再判定」里那句「别人已经改完」的机制本体。
4. **同父重名的并发形状**（R4）。`_find_sibling` 是普通读，docstring 自己写着「并发下仍可能
   建出两行，登记为未收口」。SQLite 上两条写事务撞库级写锁，「两行并存」这个结果在替身级
   **出不来**，所以那条在册未验项只能由真库销。
5. **`sort_order` 的越界坏法**（R5）。同一句超界写入，严格模式是 1264，非严格模式是**静默截断到
   上界**；SQLite 的 `INTEGER` 是 64 位，原样存下。`_checked_sort_order` 那句「两引擎两种坏法」
   第一次两边都有数。
6. **`FOR UPDATE` 锚点**（R6）。`users.py:resolve_user` 取行锁、`list_users` 不取，而
   `memberships.py` 明写「`FOR UPDATE` 在 SQLite 上是 no-op……本步未量」——这一发兑现那句。
7. **脏枚举的 `user.role`**（R7）。`acl/guards.py:_require_role` 挂着「MySQL 那不抛、静默折成
   空串（机制在 `ingest_job.status` 上量过，**本列未单独实测**）」，那半句由本发销掉。
8. **`rowcount` 落在归属边上**（R8）+ **归属键的租户缺口今天被什么挡住**（R9）。R8 顺带否证
   `CLAUDE.md` 规矩 12 的**理由**那一半：MySQL 侧那个「改变数」只在**不走本仓通路**的客户端上成立——
   SQLAlchemy 的 MySQL dialect 在连接期把 `CLIENT.FOUND_ROWS` **OR** 进 `client_flag`，
   `connect_args` 摘不掉，于是同一条语句经两条通路报两个数。本发把两条都跑，
   让这句话是读数而不是断言。

**本文件的破坏范围**：只在指定库上跑 `alembic upgrade head`（不 downgrade，那是
`tests/test_migrations_mysql.py` 的职责），删除范围**只有自己的租户**（`_TENANT = 990_113`；
占用判据 `grep -rhn "^_TENANT = " tests/*.py | sort -u` 现量回 990_001~990_112 与 991_001，
故 113 未占）。夹具指到主栈那个 `kb` 库或空库名时**当场 skip**——与 `tests/test_auth_mysql.py`
同一条口径。

跑法（口令取法见 `.claude/rules/environment.md`；库由 root 建好并 `grant all`）：

    RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=3306 MYSQL_USER=kb \
      MYSQL_PASSWORD=xxx MYSQL_DATABASE=kb_p7r3 \
      uv run pytest tests/test_roster_mysql.py -q --no-cov -rs

`mysql8_engine` 那两道 skip（没配口令 / 不是 8.x）在本档**仍是 skip 而不是 fail**——
看 passed 数不要看退出码（规矩 24）。
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

# `pymysql` 不带 py.typed，也没有装存根（`make type` 只跑 `mypy src`，本文件不在射程内）。
# 这一发 import 只为拿到「驱动自己的默认 client_flag」那条对照读数，用到的接口是 `connect` /
# `cursor` 两枚，不接受任何外部值，因此不为此扩 `pyproject.toml` 的 override 名单。
import pymysql  # type: ignore[import-untyped]
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import String, cast, delete, func, select, text
from sqlalchemy.engine import CursorResult, Engine
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

import factories as f
from kb.core.errors import PermissionDeniedError, ValidationError
from kb.db.models import Department, DepartmentClosure, DepartmentMembership, Tenant, User
from kb.db.models.enums import UserRole
from kb.services.acl.guards import require_roster_admin
from kb.services.roster import (
    create_department,
    list_users,
    read_user_departments,
    replace_user_departments,
    resolve_user,
)
from mysql_race_support import SessionBook, ThreadCall, mysql8_engine

pytestmark = pytest.mark.integration

if os.environ.get("RUN_INTEGRATION") != "1":
    pytest.skip(
        "集成测试需显式开启：RUN_INTEGRATION=1（且 MYSQL_* 指得到一个真 MySQL）",
        allow_module_level=True,
    )

REPO_ROOT = Path(__file__).resolve().parents[1]

_TENANT = 990_113
_SLUG = "p7r3-roster"
#: 只用于 R9 那一发「按别的租户插同一对 id」的探针，不落库（撞键即 rollback）
_OTHER_TENANT = _TENANT + 1

#: **行锁**超时（不是 `test_auth_mysql.py` 那枚元数据锁 `lock_wait_timeout`）。
#: 本文件最重的一发（R6）等的是 InnoDB 行锁；两枚变量名差一个词而行为完全不同。
_LOCK_WAIT_SECONDS = 2
_LOCK_WAIT_STATEMENT = "set session innodb_lock_wait_timeout = {seconds}"

#: 1205（锁等待超时）与 1213（死锁回滚）同为 `OperationalError`，只看异常类型会把相反结论
#: 混成一件事。本文件预期 1205；两枚都收进集合是为了让「红的是另一枚」在红话里点名，
#: 而不是伪装成通过（同 `test_ingest_dedupe_mysql.py` 的口径）。
_LOCK_ERRNOS = frozenset({1205, 1213})
_LOCK_TIMEOUT_ERRNO = 1205

_SCHEMA_SCOPE = "table_schema = database()"

#: 关掉 `STRICT_TRANS_TABLES` 后 MySQL 才肯把成员外的枚举值写成空串、把越界整数截到上界。
#: 只在本条 Session 上生效，且 `NullPool` 下**活不过 commit**——所以配套的回读要么排在提交之前
#: （R5 走这一支），要么改用「值已经落库」这种不再依赖会话变量的判据（R7 走那一支）。
_LENIENT_MODE = "NO_ENGINE_SUBSTITUTION"

#: 严格模式下「值本身不合法」的两个错误号：1265（数据截断，枚举走这一支）、
#: 1264（越界，整数走这一支）。当**读数**断，不翻成产品契约。
_MYSQL_TRUNCATION_CODE = "1265"
_MYSQL_RANGE_CODE = "1264"
_MYSQL_DUPLICATE_CODE = "1062"
#: 严格 `sql_mode` 下「NOT NULL 列既不给值、库里又没有列默认」的错误号。
#: R1 用它把 `is_primary` 那条「地基在哪一侧」判成读数：库侧**没有**默认，兜着的是 ORM。
_MYSQL_NO_DEFAULT_CODE = "1364"

#: 一个既不在 `UserRole` 里、也不是空串的脏值（模拟非严格部署被裸 SQL 写坏，或迁移摘成员后的历史行）
_GHOST_ROLE = "founder"

#: 远超 `INT` 上界的 `sort_order`。服务层判据本该在任何 SQL 之前挡住它，R5 反着喂给数据库。
_HUGE_SORT_ORDER = 2**40
#: `INT SIGNED` 上界：非严格模式下 MySQL 把它**截断**到这里而不是报错。
_INT_SIGNED_MAX = 2**31 - 1


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    eng = mysql8_engine(lock_wait_seconds=_LOCK_WAIT_SECONDS, statement=_LOCK_WAIT_STATEMENT)
    database = str(eng.url.database or "")
    if database in ("", "kb"):
        pytest.skip(
            f"MYSQL_DATABASE 指向 {database!r}：本文件会跑 alembic upgrade head，"
            "只允许指已升到 head（或可被升到 head）的 scratch 库"
        )
    config = Config()
    config.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    command.upgrade(config, "head")
    _wipe(eng)
    yield eng
    _wipe(eng)
    eng.dispose()


@pytest.fixture()
def book(engine: Engine) -> Iterator[SessionBook]:
    holder = SessionBook(engine)
    _wipe(engine)
    yield holder
    holder.close_all()
    _wipe(engine)


def _wipe(eng: Engine) -> None:
    """只删本文件的租户。表名是写死的字面量，不是外来输入；别家的库与租户一个字都不碰。

    次序按外键来：边与闭包先走，再是部门，最后是人。倒过来把 `user` 先删会撞
    `department_membership.user_id` 那一枚外键，读数就变成夹具的形状而不是名册的形状。
    """
    with eng.begin() as conn:
        for table in ("department_membership", "department_closure", "department", "user"):
            conn.execute(text(f"delete from {table} where tenant_id = :t"), {"t": _TENANT})
        conn.execute(text("delete from tenant where id = :t"), {"t": _TENANT})


def _rows(bind: Session, statement: str, **params: object) -> list[tuple[object, ...]]:
    """`information_schema` 的读数通道（与 `test_auth_mysql.py` 同一条口径）。"""
    return [tuple(row) for row in bind.execute(text(statement), params)]


def _index_map(bind: Session, table: str) -> dict[str, tuple[str, ...]]:
    """库里**此刻**那批索引的列序。某枚名字回 `KeyError` 就是它没建出来。"""
    grouped: dict[str, list[tuple[int, str]]] = {}
    for index, seq, column in _rows(
        bind,
        f"select index_name, seq_in_index, column_name from information_schema.statistics "
        f"where {_SCHEMA_SCOPE} and table_name = :t",
        t=table,
    ):
        grouped.setdefault(str(index), []).append((int(str(seq)), str(column)))
    return {
        index: tuple(column for _, column in sorted(columns)) for index, columns in grouped.items()
    }


def _column_shape(bind: Session, table: str, column: str) -> tuple[str, str, str | None]:
    """`(类型, collation, 列默认值)`。走服务端解析后的定义，比读 `.py` 强一档。"""
    found = _rows(
        bind,
        f"select data_type, collation_name, column_default from information_schema.columns "
        f"where {_SCHEMA_SCOPE} and table_name = :t and column_name = :c",
        t=table,
        c=column,
    )
    assert len(found) == 1, f"{table}.{column} 在库里出现 {len(found)} 次"
    data_type, collation, default = found[0]
    return (str(data_type), str(collation), None if default is None else str(default))


def _errno(error: BaseException | None) -> int | None:
    """从异常里取 MySQL 错误号；取不到回 `None`（成功那一支就是 `None`）。"""
    if error is None:
        return None
    original = getattr(error, "orig", None)
    args = getattr(original, "args", ())
    if args and isinstance(args[0], int):
        return int(args[0])
    match = re.search(r"\((\d{3,5}),", str(error))
    return int(match.group(1)) if match else None


@dataclass(frozen=True, slots=True)
class _World:
    """一发名册读数需要的最小账面：租户、管理员、一个带着主部门的人、两层树。"""

    admin_id: int
    victim_id: int
    parent_id: int
    child_id: int


def _seed(book: SessionBook) -> _World:
    """建租户 + 管理员 + 一名 member + 一棵两层的树，全部经**生产通路**并**提交**。

    部门走 `create_department` 而不是工厂：那条通路会补闭包自反行，而
    `require_live_departments` 判的就是那一行——工厂造的树在这一发上会 409，
    把「名册写端」的读数变成「夹具」的读数。提交是必需的：后面的格子用另一条 Session 读
    （`NullPool` ⇒ 另一条物理连接）。

    人排在树之后而不是之前：`victim` 带 `primary_dept_id`，而那是枚外键。
    走 `f.make_user` 而不是 `create_user`——后者要口令，而本文件一发都不验凭据
    （那是 `test_auth_mysql.py` 的职责），把 scrypt 的成本混进来只会让秒数失去归因。
    """
    session = book.make()
    tenant = Tenant(id=_TENANT, name="名册复核", slug=_SLUG)
    session.add(tenant)
    session.flush()

    admin = f.make_user(session, tenant, "roster-admin", role=UserRole.SUPER_ADMIN)
    parent = create_department(
        session, tenant_id=_TENANT, operator_id=int(admin.id), name="总部"
    ).department_id
    child = create_department(
        session,
        tenant_id=_TENANT,
        operator_id=int(admin.id),
        name="研发部",
        parent_id=parent,
    ).department_id
    victim = f.make_user(
        session, tenant, "roster-victim", role=UserRole.MEMBER, primary_dept_id=child
    )
    session.commit()
    return _World(
        admin_id=int(admin.id),
        victim_id=int(victim.id),
        parent_id=int(parent),
        child_id=int(child),
    )


def _edge(session: Session, victim_id: int, department_id: int) -> None:
    """裸造一条归属边（R2 第一半要的就是「绕过服务层直接写库」那个形状）。"""
    session.add(
        DepartmentMembership(tenant_id=_TENANT, user_id=victim_id, department_id=department_id)
    )


# ------------------------------------------------------------------ R1 库形状


def test_the_roster_tables_landed_with_the_documented_key_set(book: SessionBook) -> None:
    """head 之后名册三张表的**索引集**与两枚列形状，逐字对上在册的那几条事实。

    四件事一发里出，每一件都是「离线文本比对看不见」的那一类：

    1. `uq_membership_user_department` 的列集是 **`(user_id, department_id)`，不带 `tenant_id`**。
       规矩 14 说键一律 `(tenant_id, …)` 作用域，这一枚是**已知缺口**。本发把列集钉死，
       是为了让「哪天顺手补上一列」变成一次显式的、要过双流比对的改动，
       而不是某个迁移里悄悄多出来的东西。缺口今天靠什么兜住是 R9 的读数。
    2. `department` 上**没有 name 索引**——只有主键、租户那一枚、以及外键的
       `fk_department_parent_id_department`。
    3. 于是那句 docstring 被当场改掉一半：它写「函数包裹让 MySQL 走不上 `department` 的任何
       索引，锁定读于是变成扫描到的每一行都加 next-key 锁」。**后半句为真，前半句没有对象**——
       那一列上从来没有可走的索引，包不包 `lower()` 都一样是全表扫。所以「不取锁」这个决定的
       代价比它自己写的更大：不是因为包裹失去了索引，而是**本来就没有**。
       处置是改措辞不改裁决（取锁仍然是错的决定），落点在 `departments.py` 与本格台账。
    4. `department_membership.is_primary` 的**地基在通路侧**：列声明带 `nullable=False`
       与 `default=False`，而**没有** `server_default`，于是 `column_default` 现量为 `NULL`。
       `_apply_edges` 的 INSERT
       刻意不带这一列（口径一「不写而不是镜像」），它照样落库，靠的是 SQLAlchemy **Core 侧**的列默认
       在编译期被 inline 进语句。本发把这件事判成读数：断库侧无默认，再拿一发**裸** INSERT
       （省略该列）撞出 1364。**两引擎在这里同形**——SQLite 同样拒不带值的 NOT NULL 列（已现量），
       所以差别不在方言而在**通路**：只有走 ORM/Core 才有那个默认。原措辞把它写成「替身级看不见的
       地基」，实量下来那句要改口：它是「绕开 ORM 的写通路必须显式带列」，坏法是响的不是沉默的。
    """
    world = _seed(book)
    probe = book.make()

    membership = _index_map(probe, "department_membership")
    assert membership["uq_membership_user_department"] == ("user_id", "department_id"), (
        f"归属唯一键的列集变了：{membership['uq_membership_user_department']}"
    )
    assert membership["PRIMARY"] == ("id",)
    assert set(membership) == {
        "PRIMARY",
        "uq_membership_user_department",
        "ix_department_membership_tenant_id",
        "ix_department_membership_user_id",
        "ix_department_membership_department_id",
    }, f"归属表的索引集变了：{sorted(membership)}"
    # 读数本体：`user_id` 上同时存在唯一键（打头）与一枚独立的单列索引——模型里那一列写了
    # `index=True`，而唯一键 `(user_id, department_id)` 已经覆盖同一个前缀，所以**它是冗余的**。
    # 今天不删（删它要动 `.claude/rules/migrations.md` 那批被钉死的算术，属独立一格），
    # 但把它写在断言之旁，免得下一位把它读成「外键自动建的那一枚」。
    assert membership["ix_department_membership_user_id"] == ("user_id",)

    departments = _index_map(probe, "department")
    assert set(departments) == {
        "PRIMARY",
        "ix_department_tenant_id",
        "fk_department_parent_id_department",
    }, f"department 的索引集变了：{sorted(departments)}"
    assert not any("name" in columns for columns in departments.values()), (
        "部门名上出现了索引——`_find_sibling` 那句「这一列没有索引」当场作废"
    )

    assert _index_map(probe, "department_closure")["PRIMARY"] == ("ancestor_id", "descendant_id")

    column_type, _, default = _column_shape(probe, "department_membership", "is_primary")
    assert column_type == "tinyint"
    assert default is None, (
        f"`is_primary` 冒出了库侧默认 {default!r}：那一列从此有两处真值来源，"
        "ORM 侧的列默认与库里那个不再必须一致，而 `_apply_edges` 只写着前者"
    )
    # 两侧同批判：库侧无默认 ⇒ 省略该列的裸 SQL 必须硬失败（值不合法不是截断，是 1364）。
    # `world` 提供了外键要的两个父行；这条语句**不该**成功，所以它不进事务、当场 rollback。
    bare = book.make()
    with pytest.raises(SQLAlchemyError) as refused:
        bare.execute(
            text(
                "insert into department_membership (tenant_id, user_id, department_id) "
                "values (:t, :u, :d)"
            ),
            {"t": _TENANT, "u": world.victim_id, "d": world.parent_id},
        )
    bare.rollback()
    assert _MYSQL_NO_DEFAULT_CODE in str(refused.value), (
        f"省略 `is_primary` 的裸 INSERT 没有撞 1364 而是别的东西：{refused.value}"
    )

    name_type, name_collation, _ = _column_shape(probe, "department", "name")
    assert name_type == "varchar"
    assert name_collation == "utf8mb4_0900_ai_ci"


# ------------------------------------------------------------------ R2 唯一键 + 失败半径


def test_the_membership_key_bites_and_one_collision_keeps_its_siblings(
    book: SessionBook,
) -> None:
    """归属唯一键在真库上**会咬**，而 `_apply_edges` 的逐条 savepoint 把失败半径收到一条边。

    两半各证一件事，第一半撞完即 rollback，不动第二半的账面：

    1. 同一 `(user_id, department_id)` 插两次 ⇒ 重复键，且红话点名
       `uq_membership_user_department`。「ORM 声明了它」与「库里真挡得住」的差别就在这一发——
       双流比对读的是我们自己生成的文本。
    2. 账上**已有** child 时替换成 `{child, third}`：`_apply_edges` 是「插整个 target」而不是
       「插缺的那几枚」，所以 child 那一发 INSERT 必然撞键；它被 savepoint 吞掉后
       third 仍落库，回执 `added == (third,)`。若换成**一条批量 INSERT**，撞键会整条回滚，
       third 也进不去，而 `except IntegrityError` 那一支只 `flush()` 就返回——函数会
       **静默交出一份少几行的集合**，回读出的 `added` 还诚实地说「就这些」。
       那段「本模块唯一一处账面自洽而内容不对」的论证，此前只有源码读据。
    3. savepoint 之后事务仍可继续并提交（这才是「逐条」真正的兑现：整批回滚的写法在这一发上
       会少一行）。顺带证 `is_primary` 全零——口径一那句「列零写者」的库侧读数。

    这一族的结论**不是**「SQLite 上没有唯一键」：`create_all` 渲染的是同一批 DDL。
    差别在 savepoint 与 `IntegrityError` 的抛出点不同源，且「哪些行最终进了库」这一问
    在替身级读不出与生产同形的答案。
    """
    world = _seed(book)
    session = book.make()
    third = create_department(
        session,
        tenant_id=_TENANT,
        operator_id=world.admin_id,
        name="财务组",
        parent_id=world.parent_id,
    ).department_id
    session.commit()

    twin = book.make()
    _edge(twin, world.victim_id, world.child_id)
    twin.flush()
    with pytest.raises(IntegrityError) as raised:
        _edge(twin, world.victim_id, world.child_id)
        twin.flush()
    message = str(raised.value.orig)
    assert _MYSQL_DUPLICATE_CODE in message, f"不是重复键：{message}"
    assert "uq_membership_user_department" in message, f"撞的不是那一枚键：{message}"
    twin.rollback()

    seeded = book.make()
    _edge(seeded, world.victim_id, world.child_id)
    seeded.commit()

    change = replace_user_departments(
        session,
        tenant_id=_TENANT,
        operator_id=world.admin_id,
        user_id=world.victim_id,
        department_ids=[world.child_id, third],
    )
    session.commit()

    assert change.result.value == "replaced", f"一次真改动被读成没变：{change.result}"
    assert change.added == (third,), f"撞键那一发连带吞掉了兄弟边：{change.added}"
    assert change.removed == ()

    survivor = book.make()
    stored = tuple(
        int(department_id)
        for (department_id,) in survivor.execute(
            select(DepartmentMembership.department_id)
            .where(
                DepartmentMembership.tenant_id == _TENANT,
                DepartmentMembership.user_id == world.victim_id,
            )
            .order_by(DepartmentMembership.department_id.asc())
        )
    )
    assert stored == (world.child_id, third), f"库里的集合与回执不一致：{stored}"

    flags = tuple(
        bool(flag)
        for flag in survivor.scalars(
            select(DepartmentMembership.is_primary).where(
                DepartmentMembership.tenant_id == _TENANT,
                DepartmentMembership.user_id == world.victim_id,
            )
        )
    )
    assert not any(flags), "`is_primary` 被写进了非默认值——口径一那句「零写者」当场作废"


# ------------------------------------------------------------------ R3 collation


def test_the_department_name_equality_folds_case_and_accents_on_the_real_collation(
    book: SessionBook,
) -> None:
    """部门名的「同父重名」在真库上折叠**大小写与重音**，而那句 `func.lower()` 两引擎承重相反。

    三件事只有两边都跑才写得出来：

    1. `R&D` 之后再提 `r&d` ⇒ 回 `already`，且回显的是**库里那一行**的真名。
       这一条两引擎同形，靠的就是两侧 lower——在 SQLite 上它是**唯一**让这句话成立的东西。
    2. 裸 SQL `where name = 'r&d'`（**不套 LOWER**）在真库上照样命中那一行：列自己的 collation
       就折叠。所以 `func.lower()` 在 MySQL 上是**冗余**的，而摘掉它之后替身级会红、真库仍绿
       ——「同一句话在两个引擎上承重不同」正是本档存在的理由。
    3. **重音**那一半是真正的分歧：库里存 `Café`，走生产通路提交 `cafe` ⇒ 真库判 `already`
       （`ai_ci` 连重音一起折），**而 SQLite 判 `created`**。于是替身级读到的「两个部门」
       在生产库里是一个。这不是 bug（按生产口径说话即可），但它意味着替身级那批重名用例的
       **形状**与生产不完全同构——按规矩 24，这句话只能写在两边都跑过之后。
    """
    world = _seed(book)
    session = book.make()

    upper = create_department(
        session,
        tenant_id=_TENANT,
        operator_id=world.admin_id,
        name="R&D",
        parent_id=world.parent_id,
    )
    session.commit()
    assert upper.result.value == "created"

    replayed = create_department(
        session,
        tenant_id=_TENANT,
        operator_id=world.admin_id,
        name="r&d",
        parent_id=world.parent_id,
    )
    session.commit()
    assert replayed.result.value == "already", "两侧 lower 的重放判定在真库上不成立"
    assert replayed.department_id == upper.department_id
    assert replayed.name == "R&D", f"回显的是请求里的名字而不是库里那一行：{replayed.name}"

    probe = book.make()
    hit = probe.execute(
        text("select id from department where tenant_id = :t and name = :n and parent_id = :p"),
        {"t": _TENANT, "n": "r&d", "p": world.parent_id},
    ).all()
    assert len(hit) == 1, f"不带 LOWER 的等值比较命中 {len(hit)} 行——那一列并不折叠"

    cafe = create_department(
        session,
        tenant_id=_TENANT,
        operator_id=world.admin_id,
        name="Café",
        parent_id=world.parent_id,
    ).department_id
    session.commit()
    folded = create_department(
        session,
        tenant_id=_TENANT,
        operator_id=world.admin_id,
        name="cafe",
        parent_id=world.parent_id,
    )
    session.commit()
    assert folded.result.value == "already", (
        "重音在真库上没有折叠——本条口径按 `utf8mb4_0900_ai_ci` 写，要改口"
    )
    assert folded.department_id == cafe

    # 最后那发**故意新开 Session**，并且顺带把旧的那条读成反证：`probe` 的读视图在它上面那条
    # 裸 SQL 选部门时就建立了，REPEATABLE READ 之后 `session` 提交的 `Café` 行对它是**不可见**的。
    # 本发首跑红在这里（`stored is None`），机制定位后把它留下当读数——它证的是规矩 15 那句
    # 「锁挡得住别人同时改，挡不住别人已经改完」里「已经改完」这一半，而 SQLite 每语句起新事务，
    # 这一族在替身级出不来。
    stale = probe.execute(
        text("select name from department where tenant_id = :t and id = :i"),
        {"t": _TENANT, "i": cafe},
    ).first()
    assert stale is None, (
        "旧读视图看见了后提交的行——那一层隔离不是 REPEATABLE READ，本格的归因要重写"
    )

    reader = book.make()
    stored = reader.execute(
        text("select name, lower(name) = :folded, name = :folded from department where id = :i"),
        {"folded": "cafe", "i": cafe},
    ).first()
    assert stored is not None, "新读视图仍看不见那一行：那不是快照问题，是那一发根本没提交"
    name = str(stored[0])
    folded_by_lower = int(str(stored[1]))
    folded_bare = int(str(stored[2]))
    assert name == "Café", f"库里那一行的真名被改写了：{name!r}"
    assert folded_by_lower == 1, "`LOWER(name)` 与折叠后字面量在真库上不同真"
    assert folded_bare == 1, "连 LOWER 都不需要——那一列的比较本身就折叠重音"


# ------------------------------------------------------------------ R4 重名竞态


def test_two_uncommitted_creates_with_the_same_name_leave_two_rows_and_no_error(
    book: SessionBook,
) -> None:
    """`_find_sibling` 不取锁这件事的**下场**：两条会话各建同名，库里两行、零报错。

    那句「并发下仍可能建出两行，登记为未收口」此前只是源码读据。这一发按最真实的交错跑：
    s1 建但**未提交**，s2 的重名判定看不见它，于是两边都判 `created`，两边都提交。四件事一起出：

    - 两条 Session 都回 `created`，`department_id` **不同**；
    - 提交后同名同父**两行并存**；
    - **全程没有任何 IntegrityError**——`department` 上没有 name 唯一键（R1 已量），
      数据库根本不参与这件事，判据全住在应用侧；
    - 第三发才走到那条重放判定：两行并存之后它取 `order by id limit 1` 那一行，
      并带着自己的一套闭包行，于是「同一个部门」在权限展开里 seed 出两个 id——
      **界面会让人看见两个同名部门**，那是那一格要处理的形状。

    所以「同父重名」今天防的是**顺序重放**（同一次提交点两次），防不了**并发**（两人各点一次）。
    出路在册：补 `(tenant_id, parent_id, lower(name))` 唯一键（改索引宽度，属独立一格），
    或给部门创建取一枚锚点锁（与 `resolve_user` 同族）。本步不做，只把「它今天挡不住什么」
    变成读数——**别读成「竞态已排除」**（同第四/五轮对死锁那族的裁决口径）。

    **这一发在 SQLite 上出不来**：两条写事务会撞库级写锁，第二发拿到的是 `database is locked`
    而不是「我也建了一行」，于是这条未收口项在替身级**永远绿**。
    """
    world = _seed(book)
    first = book.make()
    second = book.make()

    one = create_department(
        first,
        tenant_id=_TENANT,
        operator_id=world.admin_id,
        name="竞态组",
        parent_id=world.child_id,
    )
    two = create_department(
        second,
        tenant_id=_TENANT,
        operator_id=world.admin_id,
        name="竞态组",
        parent_id=world.child_id,
    )
    assert one.result.value == "created" and two.result.value == "created"
    assert one.department_id != two.department_id

    first.commit()
    second.commit()

    probe = book.make()
    doubled = int(
        str(
            probe.execute(
                select(func.count())
                .select_from(Department)
                .where(
                    Department.tenant_id == _TENANT,
                    Department.parent_id == world.child_id,
                    func.lower(Department.name) == "竞态组",
                )
            ).scalar_one()
        )
    )
    assert doubled == 2, f"只落了 {doubled} 行——这一族今天已经有锚点或唯一键了，本条口径要改口"

    settled = create_department(
        probe,
        tenant_id=_TENANT,
        operator_id=world.admin_id,
        name="竞态组",
        parent_id=world.child_id,
    )
    assert settled.result.value == "already"
    assert settled.department_id == min(one.department_id, two.department_id), (
        f"重放判定没落在 `order by id limit 1` 那一行：{settled.department_id}"
    )
    closure_rows = int(
        str(
            probe.execute(
                select(func.count())
                .select_from(DepartmentClosure)
                .where(
                    DepartmentClosure.tenant_id == _TENANT,
                    DepartmentClosure.descendant_id == settled.department_id,
                )
            ).scalar_one()
        )
    )
    # 深度 3（总部 → 研发部 → 竞态组）⇒ 自反一行 + 两层祖先 = 3 行。
    # 两行并存**不会**让闭包链出错，坏的只是「哪一行才是那个部门」这件事
    assert closure_rows == 3, f"并存那一行的闭包链不对：{closure_rows} 行"


# ------------------------------------------------------------------ R5 区间


def test_an_out_of_range_sort_order_is_refused_before_sql_and_clamped_by_the_server(
    book: SessionBook,
) -> None:
    """`sort_order` 越界：服务层挡在任何 SQL 之前，绕过它以后真库给的是**另一种**坏法。

    三段对应三种现实：

    1. 走生产通路 ⇒ `ValidationError`，**不发 SQL**。这就是判据存在的理由。
    2. 裸 SQL + 库当前 `sql_mode`：严格 ⇒ 1264 拒写；非严格 ⇒ 直接落库。
       两支**不预设走哪一支**（同 `test_auth_mysql.py` 对 `scrypt` 串那一发的口径）——
       服务端 `sql_mode` 不是本仓能钉的部署面，写死某一支会把另一台机器上的复核查成回归。
       所以这一支只登记读数：断「要么 1264，要么值落库且部署确实非严格」，二选一之外都算红。
    3. 裸 SQL + **显式**关掉严格模式 ⇒ **静默截断到 2147483647**，一声不响。
       这一支不依赖部署面，所以是必测的：本仓最坏的那一族是「库里躺着一个谁都没提交过的数」。

    对照另一半写在 docstring 而不是断言里（本文件不建第二个引擎）：SQLite 的 `INTEGER` 是 64 位，
    同一句**原样存下** `2**40`，哪天渲染成回绕后的数——那是 `.claude/rules/migrations.md`
    与规矩 12 的既有措辞，本发只补 MySQL 这一侧。
    """
    world = _seed(book)
    session = book.make()

    with pytest.raises(ValidationError) as refused:
        create_department(
            session,
            tenant_id=_TENANT,
            operator_id=world.admin_id,
            name="区间组",
            parent_id=world.parent_id,
            sort_order=_HUGE_SORT_ORDER,
        )
    assert "sort_order" in str(refused.value)

    created = create_department(
        session,
        tenant_id=_TENANT,
        operator_id=world.admin_id,
        name="区间组",
        parent_id=world.parent_id,
        sort_order=7,
    )
    session.commit()
    department_id = created.department_id

    statement = "update department set sort_order = :v where tenant_id = :t and id = :i"
    payload = {"v": _HUGE_SORT_ORDER, "t": _TENANT, "i": department_id}
    mode = str(book.make().execute(text("select @@session.sql_mode")).scalar_one())

    default = book.make()
    refused_by_server: str | None = None
    try:
        default.execute(text(statement), payload)
        default.commit()
    except SQLAlchemyError as exc:
        default.rollback()
        refused_by_server = str(exc)
    if refused_by_server is None:
        assert "STRICT_TRANS_TABLES" not in mode, (
            f"越界值写进去了而 sql_mode 仍含严格模式：{mode!r}——本发的归因要重写"
        )
    else:
        assert _MYSQL_RANGE_CODE in refused_by_server, (
            f"越界值不是被 1264 拒绝，而是被别的错误接走：{refused_by_server}"
        )

    lenient = book.make()
    lenient.execute(text(f"set session sql_mode = '{_LENIENT_MODE}'"))
    lenient.execute(text(statement), payload)
    lenient.flush()
    # 回读必须排在 **commit 之前**：`NullPool` 下提交会关掉连接，会话级 `sql_mode` 随之消失。
    # 这一列在 `department` 上，rollback 后落不回 7 的问题不存在（本发不提交）
    clamped = lenient.execute(
        text("select sort_order from department where tenant_id = :t and id = :i"),
        {"t": _TENANT, "i": department_id},
    ).scalar_one()
    assert int(str(clamped)) == _INT_SIGNED_MAX, (
        f"非严格模式下 `sort_order` 落成了 {clamped}——既没拒绝也没截断到上界，三分支要重写"
    )
    lenient.rollback()


# ------------------------------------------------------------------ R6 锚点


def test_the_anchor_lock_serialises_two_reads_on_the_same_person_only(book: SessionBook) -> None:
    """`resolve_user` 那枚 `FOR UPDATE` 在真库上真的串行，而 `list_users` 不参与。

    `memberships.py:read_user_departments` 明写「`FOR UPDATE` 在 SQLite 上是 no-op，
    所以这层串行化只有真库读数能证，本步未量」。四件事一起兑现
    （`innodb_lock_wait_timeout` 本夹具压到 2 秒，生产默认 50 秒——**别把这里的秒数读成生产值**）：

    1. 持有者 `resolve_user(victim)` 不提交 ⇒ 另一条会话对**同一个人**读归属等满超时，
       错误号 **1205**（不是 1213：只有一个方向在等，撞不出环）。
       这一发同时证明那枚 GET **确实**取锁——「读端也挡住在飞的 PUT」那句代价说明有数。
    2. 对**另一个人**（管理员自己）读归属**不被挡**：锚点是那一行 `user`，
       不同人的替换互不相干。
    3. 持锁期间 `list_users` 正常返回——列表读走 MVCC 普通读，
       这是「三个写入口锁锚点、列表读不锁」那条裁决在真库上的形状。
    4. 释放后同一条读立刻成功：等的是锁，不是别的。

    规矩 15 的另一半仍然成立：锁挡得住「别人同时改」，挡不住「别人已经改完」，
    所以服务层末尾还是回读。本发不测那一半（R8 测回读）。
    """
    world = _seed(book)
    holder = book.make()
    anchored = resolve_user(holder, tenant_id=_TENANT, user_id=world.victim_id)
    assert anchored.user_id == world.victim_id

    waiter = book.make()
    blocked = ThreadCall(
        lambda: read_user_departments(waiter, tenant_id=_TENANT, user_id=world.victim_id),
        name="same-person-reader",
    ).start()
    assert blocked.alive, "对面没有卡在锁上：user 行锁根本没被取到，本发的靶子不存在"
    blocked.finish()
    assert _errno(blocked.error) in _LOCK_ERRNOS, (
        f"红的不是锁类错误而是 {_errno(blocked.error)}：本格归因要重写"
    )
    assert _errno(blocked.error) == _LOCK_TIMEOUT_ERRNO, f"等出了死锁而不是锁超时：{blocked.error}"
    waiter.rollback()

    other = book.make()
    free = ThreadCall(
        lambda: read_user_departments(other, tenant_id=_TENANT, user_id=world.admin_id),
        name="other-person-reader",
    ).start_and_wait()
    assert free.error is None, f"不同人的读被同一枚锚点挡住了：{free.error}"
    assert free.value.user_id == world.admin_id

    listing = book.make()
    page = list_users(listing, tenant_id=_TENANT, page_size=10)
    assert len(page.items) >= 2, "持锁期间列表读读不出人——那条「列表不取锚点」的裁决要重写"

    holder.rollback()
    released = book.make()
    settled = read_user_departments(released, tenant_id=_TENANT, user_id=world.victim_id)
    assert settled.user_id == world.victim_id, "释放后仍读不到——等的是锁以外的东西"
    assert settled.primary_dept_id == world.child_id


# ------------------------------------------------------------------ R7 脏 user.role


def test_a_dirty_role_row_is_refused_in_strict_mode_and_blanks_out_otherwise(
    book: SessionBook,
) -> None:
    """`guards._require_role` 那句「本列未单独实测」的兑现：**`user.role` 走的是同一条沉默**。

    在册措辞是「MySQL 那不抛、静默折成空串（机制在 `ingest_job.status` 上量过，
    **本列未单独实测**，见 `.claude/rules/acl.md`）」。这一发把它从「同机制推测」升成本列读数，
    五支一起：

    1. 库当前 `sql_mode`：`update user set role='founder'` **写不进来**（1265）。
       所以「403 unrecognized_role」那一支在严格部署 + 我方写路径上是不可达的——
       它防的是非严格部署，以及**迁移摘掉成员后的历史行**（`0006_im_layer_removed` 摘
       `DocumentSource.ROBOT` 那一族正是这种形状：库里若留着成员外的行就是这一发）。
       两支不预设走哪一支，同 R5 第 2 段的口径。
    2. **非严格模式**（第一支已写入则跳过，否则显式关严格再写）：库里读回的是**空串**。
    3. 空串过不了 `UserRole(...)` ⇒ `require_roster_admin` 给 403，
       `detail["reason"] == "unrecognized_role"` 且 `gate == "roster_admin"`。
    4. **这一发同时兑现「不回显库里的值」**：detail 恰好那三键，没有 `role` 那一键。
       脏值是运维线索而不是用户线索，走的是日志那一层。
    5. 反证那一半：同一行的**整实体读**不抛 `LookupError`，给出 `role == ""`——
       一个看起来完全合法的 `str`，谁都不报错。这就是规矩 11 要求窄读的理由。

    末段补正向对照：`cast(..., String())` 在 `user.role` 上回的是 **value 串**而不是序号
    （`test_auth_mysql.py` 那一发量的是 `status`；两列各自有读者，不能互相顶替）。
    """
    world = _seed(book)

    statement = "update `user` set role = :ghost where tenant_id = :t and id = :i"
    payload = {"ghost": _GHOST_ROLE, "t": _TENANT, "i": world.victim_id}
    strict = book.make()
    already_written = False
    try:
        strict.execute(text(statement), payload)
        strict.commit()
        already_written = True
    except SQLAlchemyError as exc:
        strict.rollback()
        assert _MYSQL_TRUNCATION_CODE in str(exc), f"成员外的枚举值不是被 1265 拒绝：{exc}"

    if not already_written:
        writer = book.make()
        writer.execute(text(f"set session sql_mode = '{_LENIENT_MODE}'"))
        writer.execute(text(statement), payload)
        writer.commit()

    probe = book.make()
    raw = probe.execute(
        text("select cast(role as char) from `user` where tenant_id = :t and id = :i"),
        {"t": _TENANT, "i": world.victim_id},
    ).scalar_one()
    assert str(raw) == "", f"真库没有把脏值折成空串，而是回了 {raw!r}——规矩 11 的措辞要改口"
    assert "" not in {member.value for member in UserRole}

    with pytest.raises(PermissionDeniedError) as refused_gate:
        require_roster_admin(probe, tenant_id=_TENANT, user_id=world.victim_id)
    assert refused_gate.value.http_status == 403
    assert refused_gate.value.detail == {
        "reason": "unrecognized_role",
        "user_id": world.victim_id,
        "gate": "roster_admin",
    }, f"闸把脏值回显进了 detail：{refused_gate.value.detail}"
    assert "role" not in refused_gate.value.detail

    entity = probe.execute(
        select(User).where(User.tenant_id == _TENANT, User.id == world.victim_id)
    ).scalar_one()
    assert entity.role == "" and type(entity.role) is str, (
        f"整实体读没有静默，而是抛了别的东西：{entity.role!r}"
    )

    legal = book.make()
    admin_role = legal.execute(
        select(cast(User.role, String())).where(
            User.tenant_id == _TENANT, User.id == world.admin_id
        )
    ).scalar_one()
    assert admin_role == UserRole.SUPER_ADMIN.value, (
        f"`cast(..., String())` 在 `user.role` 上回的不是 value 串：{admin_role!r}"
    )


# ------------------------------------------------------------------ R8 rowcount


def test_the_replacement_reads_back_instead_of_trusting_the_rowcount(
    book: SessionBook,
    engine: Engine,
) -> None:
    """规矩 12 落在归属边上：同一个 MySQL 经两根管子报两个 `rowcount`，而回执只来自回读。

    三件事：

    1. 一句「把 `is_primary` 写成它已有的值」的 UPDATE，**同一条服务器、同一条语句、两个客户端
       两个数**：经本仓通路（SQLAlchemy）报 **1**（匹配数），裸 `pymysql` 报 **0**（改变数）。
       机制是 `sqlalchemy/dialects/mysql/mysqldb.py` 连接期把 `CLIENT.FOUND_ROWS` **OR** 进
       `client_flag`（`opts.get("client_flag", 0)` 之后无条件 `|=`，所以 `connect_args` 摘不掉），
       文档自己写着 "This setting is currently hardcoded"。
       **这否证了 `CLAUDE.md` 规矩 12 的理由那一半**：那句「MySQL 报改变数、SQLite 报匹配数」在
       本仓通路上不成立——两侧**都**报匹配数，所以那不是「两种方言两种坏法」而是**两种客户端
       两种坏法**。结论（不信 rowcount、回读再判定）一字不动，改的是它凭什么：真正的坑挪到
       「同一个 MySQL，换一根管子数字就不同」——运维用 `mysql` 客户端手工核对时看到的数
       **与代码里的数不一致**，谁按自己的数说话都会说对方错了。
       今天没有任何生产代码读这个数，所以这一发证的是「哪天有人写 `if result.rowcount:`」
       会错在哪一侧，以及错的那一侧不止一种。
    2. 服务层的 `removed` / `added` **不引用它**：`_apply_edges` 丢掉返回值，
       `replace_user_departments` 用两次回读求差。本发把「替换掉一条边」的结果
       与库里真少了哪一条对上。
    3. **存活边的行身份不变**：重放分支不发写语句，于是既没有删后重建造成的新行，也没有
       `updated_at` 被顶前——「管理员点了保存但什么都没改」与「他真的改过」在审计回看里
       是两件事。`is_primary` 那列今天没人写，所以行身份是唯一可分辨的痕迹。

    末段是口径五的真库形状：清干净边之后 `user.primary_dept_id` 仍在那儿（本包一个字节都不碰它），
    于是「清归属」不等于「收权」——读侧的并集会继续 seed 出那个部门。
    第 1 支两条管子各自 rollback（同值 UPDATE 本就无内容可回滚，rollback 的是**锁的持有时间**），
    不动已提交的账面。
    """
    world = _seed(book)
    session = book.make()
    replace_user_departments(
        session,
        tenant_id=_TENANT,
        operator_id=world.admin_id,
        user_id=world.victim_id,
        department_ids=[world.parent_id, world.child_id],
    )
    session.commit()

    statement = (
        "update department_membership set is_primary = 0 "
        "where tenant_id = %s and user_id = %s and department_id = %s"
    )
    bound = {"t": _TENANT, "u": world.victim_id, "d": world.child_id}

    probe = book.make()
    noop = probe.execute(
        text(
            "update department_membership set is_primary = 0 "
            "where tenant_id = :t and user_id = :u and department_id = :d"
        ),
        bound,
    )
    # `Session.execute` 声明返回 `Result`，而 `rowcount` 只在 DML 的 `CursorResult` 上——
    # 当场判住而不是让类型放宽（同 `test_auth_mysql.py` 的 A7）
    assert isinstance(noop, CursorResult)
    assert noop.rowcount == 1, (
        f"经本仓通路那条同值 UPDATE 不再报匹配数而是 {noop.rowcount}——"
        "dialect 的 FOUND_ROWS 行为变了，本格的归因要重读"
    )
    # **先放锁再打第二根管**：`probe` 那条未提交的 UPDATE 正持着那一行的排他锁，
    # 另一条连接在同刻打同一条语句会等满 `innodb_lock_wait_timeout`（本文件已设 2 秒）——
    # 那是 R6 的读数，不是这一发的。
    probe.rollback()

    url = engine.url
    raw = pymysql.connect(
        host=str(url.host or "127.0.0.1"),
        port=int(url.port or 3306),
        user=str(url.username or ""),
        password=str(url.password or ""),
        database=str(url.database or ""),
        autocommit=False,
    )
    try:
        cursor = raw.cursor()
        matched_by_driver = cursor.execute(
            statement,
            (_TENANT, world.victim_id, world.child_id),
        )
    finally:
        raw.rollback()
        raw.close()
    assert matched_by_driver == 0, (
        f"裸 pymysql 那条同值 UPDATE 不再报改变数而是 {matched_by_driver}——"
        "两根管子的差别不在 `FOUND_ROWS` 上，本格的归因要重读"
    )

    survivor = book.make()
    before = tuple(
        int(value)
        for value in survivor.scalars(
            select(DepartmentMembership.id)
            .where(
                DepartmentMembership.tenant_id == _TENANT,
                DepartmentMembership.user_id == world.victim_id,
            )
            .order_by(DepartmentMembership.id.asc())
        )
    )
    assert len(before) == 2, f"账面起点就不是两条边：{before}"

    changed = replace_user_departments(
        survivor,
        tenant_id=_TENANT,
        operator_id=world.admin_id,
        user_id=world.victim_id,
        department_ids=[world.child_id],
    )
    survivor.commit()
    assert changed.removed == (world.parent_id,), f"回读算出的差对不上：{changed.removed}"
    assert changed.added == ()

    after_reader = book.make()
    after = tuple(
        int(value)
        for value in after_reader.scalars(
            select(DepartmentMembership.id)
            .where(
                DepartmentMembership.tenant_id == _TENANT,
                DepartmentMembership.user_id == world.victim_id,
            )
            .order_by(DepartmentMembership.id.asc())
        )
    )
    assert after == before[1:], f"存活边的行身份变了（替换被写成了删后重建）：{before} -> {after}"

    replay = replace_user_departments(
        after_reader,
        tenant_id=_TENANT,
        operator_id=world.admin_id,
        user_id=world.victim_id,
        department_ids=[world.child_id],
    )
    after_reader.commit()
    assert replay.result.value == "unchanged"
    kept = tuple(
        int(value)
        for value in after_reader.scalars(
            select(DepartmentMembership.id).where(
                DepartmentMembership.tenant_id == _TENANT,
                DepartmentMembership.user_id == world.victim_id,
            )
        )
    )
    assert kept == after, "重放改了行身份——那条「不发写语句」的分支不再成立"

    emptied = replace_user_departments(
        after_reader,
        tenant_id=_TENANT,
        operator_id=world.admin_id,
        user_id=world.victim_id,
        department_ids=[],
    )
    after_reader.commit()
    assert emptied.result.value == "replaced"
    assert emptied.removed == (world.child_id,)
    still_there = after_reader.execute(
        select(User.primary_dept_id).where(User.tenant_id == _TENANT, User.id == world.victim_id)
    ).scalar_one()
    assert still_there is not None and int(str(still_there)) == world.child_id, (
        f"清归属把主部门一起改了：{still_there!r}"
    )


# ------------------------------------------------------------------ R9 键的租户缺口


def test_the_membership_key_gap_is_held_shut_by_the_key_itself(book: SessionBook) -> None:
    """`uq_membership_user_department` 不带 `tenant_id`（R1 已量）——那笔缺口今天被什么挡住。

    在册的那句是「结构性矛盾，登记不动」。这一发把它变成读数，两半：

    1. **写入侧就撞**：拿另一家的 `tenant_id` 插同一对 `(user_id, department_id)` ⇒
       重复键，撞的还是 `uq_membership_user_department`。也就是说那枚键**比它该有的更严**：
       它不只约束本租户，而是全局约束这一对 id。今天不出事的原因是
       `user_id` / `department_id` 都是全局自增，跨租户凑不出同一对——而这个「凑不出」是
       **自增分配给的**，不是任何判据给的。所以未来的通讯录导入若按外部 id 复用行，
       会撞进别人的行（而不是撞自己的键）：那才是这笔债的真身。
    2. **谓词侧带 tenant 的代价是零**：`DELETE` 那句即使去掉 `tenant_id` 也定位同一行
       （唯一键以 `user_id` 打头）。所以「为了性能去掉租户谓词」这个常见理由**没有性能可换**，
       换来的只有跨租户误删的敞口——规矩 14 在归属边上的兑现。

    两支都 rollback：本发不留下任何脏行，teardown 的 `_wipe` 仍按租户扫一遍。
    """
    world = _seed(book)
    session = book.make()
    replace_user_departments(
        session,
        tenant_id=_TENANT,
        operator_id=world.admin_id,
        user_id=world.victim_id,
        department_ids=[world.child_id],
    )
    session.commit()

    probe = book.make()
    with pytest.raises(IntegrityError) as raised:
        probe.add(
            DepartmentMembership(
                tenant_id=_OTHER_TENANT,
                user_id=world.victim_id,
                department_id=world.child_id,
            )
        )
        probe.flush()
    message = str(raised.value.orig)
    assert _MYSQL_DUPLICATE_CODE in message, f"跨租户的同键行走了别的路：{message}"
    assert "uq_membership_user_department" in message, f"撞的不是那一枚键：{message}"
    probe.rollback()

    kept = book.make()
    tenants = tuple(
        str(value)
        for (value,) in kept.execute(
            select(DepartmentMembership.tenant_id).where(
                DepartmentMembership.user_id == world.victim_id
            )
        )
    )
    assert tenants == (str(_TENANT),), f"归属行的租户归属出现了第二家：{tenants}"

    result = kept.execute(
        delete(DepartmentMembership).where(
            DepartmentMembership.tenant_id == _TENANT,
            DepartmentMembership.user_id == world.victim_id,
            DepartmentMembership.department_id == world.child_id,
        )
    )
    assert isinstance(result, CursorResult)
    assert result.rowcount == 1, f"带租户谓词的删除定位到了别处：{result.rowcount}"
    kept.rollback()
