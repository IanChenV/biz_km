"""归属边：整批替换、清空、逐条 savepoint，与「主部门不在集合里」那格不对称。

**证明范围**：SQLite 文件库 + 直调服务层，不起 `TestClient`。请求体形状（`max_length` 上界、
`is_primary` 的渲染期推导、必填项）在 `tests/test_api_roster.py`；本文件证的是
「边表上落成了什么」与「哪些语句根本没发」。

七族断言各挡一种具体的假绿：

1. **回执是库里那些行，不是请求回显**。`department_ids` / `added` / `removed` 三个集合都来自
   回读（规矩 12），所以每一发写用例都拿 `world.edges()` 与 `world.edge_rows()` 对拍一次，
   且入参刻意乱序 + 带重复（请求顺序既不等于账面顺序，也不等于「插了几行」）。
   这一族**当场量出夹具一处缺陷**：`roster_support.edges` 原先不带租户谓词，而它的 docstring
   已经写着「被测读端的同形读法」——跨租户脏行那一发把它逼了出来（不带谓词的读法把
   「回执少了东西」与「库里本来就有」读成同一个结果），已补上谓词，不带租户的那一枚仍是
   `edge_rows`。
2. **重放零写入**（口径二）。断的不是「行数没变」而是「一条写语句都没发」——
   `TimestampMixin.updated_at` 会因任何一次 UPDATE 前移，而「管理员点了保存但什么都没改」
   与「他真改了」在审计回看里是两件事。
3. **失败半径：一条边上，且少写不许变成 200**（口径四，以及 `_apply_edges` 那段「批量语句撞键
   整条回滚」）。撞键的输入用**跨租户的脏行**造，不用同连接注入：`uq_membership_user_department`
   只有 `(user_id, department_id)` 两列（不含 `tenant_id`，那笔结构性矛盾在册、本步不动），
   所以一条别家租户写的行就能让「读前态看不见、插入时撞键」在**已提交数据**上成立——
   比注入更诚实，因为它同时把那条唯一键的代价量成一条读数（见
   `test_a_cross_tenant_row_turns_the_replacement_into_a_conflict`）。
   该发从前钉的是「静默少一行」的现行为，2026-12-16 交付前的复核把它换成钉 409——
   那一版 docstring 自己写了「那格改动必须让这一发红」，落的就是那一格。同一族的另外两支：
   回读解释不了的 `IntegrityError` 必须上抛
   （`test_an_unexpected_edge_violation_is_not_dressed_as_a_collision`），
   以及 `join` 少带一半租户谓词会把差集算歪
   （`test_the_read_skips_an_edge_pointing_at_another_tenants_department`）。
4. **主部门与边是两件独立的事**（模块头第一段与口径五）。改边不碰 `user` 那一行；
   清空边之后主部门仍在，回执把它带回来，于是「他不在任何部门却看得到那个部门的文档」
   在账面上可见，而不是要靠人翻库。
5. **`is_primary` 那一列零读零写**（口径一）。三发各钉一层：列的现值、`.values(...)` 的键集、
   全 `src/kb` 的属性访问扫描。第三发是**判据本体**——原先 docstring 里那句
   `grep -rn is_primary src/kb 只有两处命中` 已过期（本步往 `api/roster.py` 写了四处渲染期
   字段名），所以那句改成指向这一发的测试名。
6. **只有源码能守的三件**：零 commit（规矩 5）、本模块自己零 `with_for_update`（锁只在
   `users.resolve_user` 那一处，口径四）、DELETE 只打在边表上。`FOR UPDATE` 在 SQLite 上是
   编译期 no-op，「读端到底锁没锁住锚点行」这半边只有真库档能证
   （`tests/test_roster_mysql.py`；本步未量 ⇒ 别读成已验）。
7. **上界住在两侧的共同下游**（`MEMBERSHIP_MAX`）。从前它只写在 `api/roster.py` 的 `Body` 上，
   而名册服务层被本仓点名为「有绕开 pydantic 的调用方」（步 D' 的 bootstrap），且
   `_apply_edges` 是逐条 savepoint——列表长度直接等于语句条数。两支各钉一次，计数口径**同形**
   （看提交的条目数，不看去重后的集合数），否则「界面上建不出、运维脚本建得出」那一族
   在这里重演一遍。
"""

from __future__ import annotations

import ast
import dataclasses
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

import roster_support as rs
import sql_trace_support
from kb.core.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)
from kb.db.models import DepartmentMembership, User
from kb.db.models.enums import UserRole, UserStatus
from kb.services.acl.guards import _NOT_ROSTER_ADMIN_MESSAGE
from kb.services.roster import (
    MembershipChange,
    MembershipResult,
    MembershipView,
    UserDepartmentEntry,
    UserResult,
    read_user_departments,
    replace_user_departments,
)
from kb.services.roster import memberships as memberships_module

_SRC_ROOT = Path(__file__).resolve().parents[1] / "src" / "kb"
_MEMBERSHIPS_SOURCE = _SRC_ROOT / "services" / "roster" / "memberships.py"

#: 一个不存在的用户坐标。**必须落在 BIGINT 范围内**：越界 id 在 SQLite 绑定期就抛
#: `OverflowError`，那一发的红话会是 500 而不是 404，读起来像我传错了坐标（上界闸住在
#: `guards.positive_id`）。
_ABSENT_USER_ID = 999999


# ---------------------------------------------------------------------- 量具


def _person(world: rs.World, username: str, **cols: Any) -> int:
    """不经被测路径种一个账号，返回 id（`user.password_hash` 可空是 B' 的判定）。

    名册的用户写侧有 `tests/test_roster_users.py` 整份钉着；本文件的被测对象是**边**，
    所以人一律用 ORM 直接种。理由与 `roster_support` 模块头第 2 段同一条：种子走被测路径，
    红话会从「这一格不对」变成「种不出世界」。
    """
    with world.session() as session:
        row = User(
            tenant_id=world.tenant_id,
            username=username,
            role=cols.pop("role", UserRole.MEMBER),
            status=cols.pop("status", UserStatus.ACTIVE),
            **cols,
        )
        session.add(row)
        session.flush()
        user_id = int(row.id)
        session.commit()
    return user_id


def _seed_edges(world: rs.World, user_id: int, department_ids: tuple[int, ...]) -> None:
    """直接落若干条**本租户**的边（裸 ORM）。

    要造「别的租户的行挂着同一个 `user_id`」那种脏形状走 `_foreign_edge`——那是另一族判据。
    """
    with world.session() as session:
        for department_id in department_ids:
            session.add(
                DepartmentMembership(
                    tenant_id=world.tenant_id, user_id=user_id, department_id=department_id
                )
            )
        session.commit()


def _foreign_dept_edge(world: rs.World, user_id: int, department_id: int) -> None:
    """种一条**本租户、指向别家部门**的边。正常通路建不出它：

    `require_live_departments` 按 `Department.tenant_id` 过滤，所以 PUT 那一发在写之前就被
    422 挡掉，这一行只能来自 SQL 侧（与 `memberships._rows` 少带一半租户谓词时受害的形状一一对应）。
    """
    with world.session() as session:
        session.execute(
            text(
                "INSERT INTO department_membership "
                "(tenant_id, user_id, department_id, is_primary, created_at, updated_at) "
                "VALUES (:tenant_id, :user_id, :department_id, 0, :when, :when)"
            ),
            {
                "tenant_id": world.tenant_id,
                "user_id": user_id,
                "department_id": department_id,
                "when": rs.TOMBSTONE_MOMENT,
            },
        )
        session.commit()


def _foreign_edge(world: rs.World, user_id: int, department_id: int) -> None:
    """种一条**租户写错**的边：`tenant_id` 是别家，`user_id` 与 `department_id` 各自合法。

    正常数据里造不出这一行（`user.id` 全库自增，一个人的 `user_id` 不会同时属于两个租户），
    所以只能从 SQL 侧种。它同时是两族判据的唯一输入：

    1. 「DELETE 谓词带不带 `tenant_id`」——只有不带租户的读法才看得见误删；
    2. 「撞键那条边读前态看不见」——`uq_membership_user_department` 不含 `tenant_id`，
       于是这一行会撞上本租户要插的那条边（savepoint 那一族的失败半径）。
    """
    with world.session() as session:
        session.execute(
            text(
                "INSERT INTO department_membership "
                "(tenant_id, user_id, department_id, is_primary, created_at, updated_at) "
                "VALUES (:tenant_id, :user_id, :department_id, 0, :when, :when)"
            ),
            {
                "tenant_id": world.other_tenant_id,
                "user_id": user_id,
                "department_id": department_id,
                "when": rs.TOMBSTONE_MOMENT,
            },
        )
        session.commit()


def _replace(
    world: rs.World, *, operator_id: int, user_id: int, department_ids: list[Any]
) -> MembershipChange:
    """替换并提交（规矩 5 里**属于调用方那一半**，见 `World.session` 的 docstring）。"""
    with world.session() as session:
        change = replace_user_departments(
            session,
            tenant_id=world.tenant_id,
            operator_id=operator_id,
            user_id=user_id,
            department_ids=department_ids,
        )
        session.commit()
    return change


def _read(world: rs.World, user_id: int) -> MembershipView:
    with world.session() as session:
        return read_user_departments(session, tenant_id=world.tenant_id, user_id=user_id)


def _primary_of(world: rs.World, user_id: int) -> int | None:
    with world.session() as session:
        return session.execute(
            text("SELECT primary_dept_id FROM user WHERE id = :id"), {"id": user_id}
        ).scalar_one_or_none()


def _edge_updated_at(world: rs.World, user_id: int, department_id: int) -> Any:
    """一条边的 `updated_at` 原样值。**只做两读对照**，不与字面量比（方言差）。"""
    with world.session() as session:
        return session.execute(
            text(
                "SELECT updated_at FROM department_membership "
                "WHERE user_id = :user_id AND department_id = :department_id"
            ),
            {"user_id": user_id, "department_id": department_id},
        ).scalar_one()


def _edge_count(world: rs.World) -> int:
    """全表行数，**不带租户谓词**。量具说谎（种了没提交）在这一枚上最先露形。"""
    with world.session() as session:
        return int(
            session.execute(text("SELECT COUNT(id) FROM department_membership")).scalar_one()
        )


def _memberships_syntax() -> ast.Module:
    return ast.parse(_MEMBERSHIPS_SOURCE.read_text(encoding="utf-8"))


def _name_and_attr_hits(tree: ast.AST) -> tuple[set[str], set[str]]:
    """一棵语法树里出现过的**名字**与**属性名**（两族一起取，源码闸都读它们）。"""
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    attributes = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    return names, attributes


def _src_files() -> list[Path]:
    return sorted(_SRC_ROOT.rglob("*.py"))


def _attribute_and_keyword_files(attr: str) -> tuple[set[str], set[str]]:
    """全 `src/kb` 里对一个名字的**属性访问**与**关键字实参**所在文件（相对路径）。

    两种节点分开数，是因为「谁读/写这一列」只能由属性访问回答，而 `vectorstore/schema.py`
    里 Milvus 的主键标志是**同名关键字实参**（无关命中）——不分开就会把两族折成一个数，
    而那个数正是 `memberships.py` 口径一原先那句过期 grep 的形状。
    返回文件集合而不是 `路径:行号`：活文档不写行号（规矩 25），测试里的期望值同理——
    钉住行号等于给下一次无关排版埋一发假红。
    """
    attributes: set[str] = set()
    keywords: set[str] = set()
    for path in _src_files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr == attr:
                attributes.add(str(path.relative_to(_SRC_ROOT)))
            if isinstance(node, ast.keyword) and node.arg == attr:
                keywords.add(str(path.relative_to(_SRC_ROOT)))
    return attributes, keywords


# ---------------------------------------------------------------------- 替换的落库形状


def test_a_replacement_lands_exactly_the_requested_set(tmp_path: Path) -> None:
    """目标集合落成边，不多不少，且顺序按部门 id 升序。

    入参刻意**乱序 + 带重复**：`require_live_departments` 去重升序，所以「请求顺序」与
    「账面顺序」是两件事；照请求顺序断言的那一发会在一次无害的重排上红。
    """
    world = rs.make_world(tmp_path)
    person = _person(world, "edge")
    wanted = (world.other_dept_id, world.root_dept_id, world.child_dept_id)

    change = _replace(
        world,
        operator_id=world.admin_id,
        user_id=person,
        department_ids=[wanted[0], wanted[1], wanted[0], wanted[2]],
    )

    expected = tuple(sorted(wanted))
    assert change.result is MembershipResult.REPLACED
    assert change.user_id == person
    assert change.department_ids == expected
    assert world.edges(person) == expected


def test_added_and_removed_are_differences_of_two_reads(tmp_path: Path) -> None:
    """差集按「前态与后态两次回读」算，不按「我提交的那一列减去我记得的那一列」。

    保留的那条边既不在 `added` 也不在 `removed`：界面上要显示的就是这两个数。
    """
    world = rs.make_world(tmp_path)
    person = _person(world, "diff")
    _seed_edges(world, person, (world.root_dept_id, world.child_dept_id))

    change = _replace(
        world,
        operator_id=world.admin_id,
        user_id=person,
        department_ids=[world.child_dept_id, world.other_dept_id],
    )

    assert change.added == (world.other_dept_id,)
    assert change.removed == (world.root_dept_id,)
    assert change.department_ids == tuple(sorted((world.child_dept_id, world.other_dept_id)))
    assert world.edges(person) == change.department_ids


def test_adding_to_an_account_without_edges_reports_added_only(tmp_path: Path) -> None:
    """从空集合出发的那一发：`removed` 必须是空元组而不是 `None`。

    `None` 在 JSON 里是 `null`，而 `docs/api.md` 的字段表按运行时键集对拍——一个时而是
    `null` 时而是数组的字段会让界面自己写两遍判空，而契约里那一格会永远留着两种形状。
    """
    world = rs.make_world(tmp_path)
    person = _person(world, "first")

    change = _replace(
        world, operator_id=world.admin_id, user_id=person, department_ids=[world.root_dept_id]
    )

    assert change.result is MembershipResult.REPLACED
    assert change.added == (world.root_dept_id,)
    assert change.removed == ()
    assert world.edges(person) == (world.root_dept_id,)


def test_a_replay_issues_no_write_statement_at_all(tmp_path: Path) -> None:
    """重放同一批 ⇒ 结果 `unchanged`、零写语句、零 savepoint。

    断语句清单而不是断行数：行数不变的那一发**照样能 UPDATE 一遍**，而 `updated_at` 前移
    会把「他真改了」与「他重发了一次」折成同一个时刻（模块口径二末段）。
    """
    world = rs.make_world(tmp_path)
    person = _person(world, "replay")
    _seed_edges(world, person, (world.root_dept_id,))

    with world.session() as session, sql_trace_support.traced(session) as captured:
        change = replace_user_departments(
            session,
            tenant_id=world.tenant_id,
            operator_id=world.admin_id,
            user_id=person,
            department_ids=[world.root_dept_id],
        )
        session.commit()

    assert change.result is MembershipResult.UNCHANGED
    assert change.department_ids == (world.root_dept_id,)
    assert (change.added, change.removed) == ((), ())
    assert sql_trace_support.writes(captured) == []
    assert sql_trace_support.statement_heads(captured, "SAVEPOINT") == []


def test_a_replay_leaves_the_edge_timestamp_alone(tmp_path: Path) -> None:
    """上一发的另一半：库里那条边的 `updated_at` 两读相等。

    语句清单证「没发写」，这一发证「即使发了也看不见痕迹」的那一面。时间值**不做字面量
    比较**（SQLite 原样串、MySQL 经 `DATETIME(6)`），只比前后两读。
    """
    world = rs.make_world(tmp_path)
    person = _person(world, "clock")
    _seed_edges(world, person, (world.other_dept_id,))
    before = _edge_updated_at(world, person, world.other_dept_id)

    change = _replace(
        world, operator_id=world.admin_id, user_id=person, department_ids=[world.other_dept_id]
    )

    assert change.result is MembershipResult.UNCHANGED
    assert _edge_updated_at(world, person, world.other_dept_id) == before


def test_every_insert_gets_its_own_savepoint(tmp_path: Path) -> None:
    """两条新边 ⇒ 两个 SAVEPOINT + 两条 INSERT + 两次 RELEASE。

    钉的是「逐条插、逐条套 savepoint」这个形状本身：改成一条批量 INSERT 后语句条数会变
    （一条 INSERT 带两组绑定参数），红话会点名条数。失败半径的**后果**在下面那一族。
    """
    world = rs.make_world(tmp_path)
    person = _person(world, "savepoints")

    with world.session() as session, sql_trace_support.traced(session) as captured:
        replace_user_departments(
            session,
            tenant_id=world.tenant_id,
            operator_id=world.admin_id,
            user_id=person,
            department_ids=[world.root_dept_id, world.child_dept_id],
        )
        session.commit()

    assert len(sql_trace_support.statement_heads(captured, "SAVEPOINT")) == 2
    assert len(sql_trace_support.statement_heads(captured, "RELEASE SAVEPOINT")) == 2
    inserts = sql_trace_support.statement_heads(captured, "INSERT INTO department_membership")
    assert len(inserts) == 2


# ---------------------------------------------------------------------- 失败半径


def test_a_kept_edge_is_the_same_row_after_a_replacement(tmp_path: Path) -> None:
    """保留下来的那条边是**同一行**，不是「删掉再插回来」。

    实现形状是「DELETE 不在目标里的 + 逐条 INSERT 全部目标」，所以保留的那条边一定会被
    重插一次并撞 `uq_membership_user_department`。那一撞是**预期内**的，靠 savepoint 兜住，
    可观测后果是原行的 `updated_at` 纹丝不动。若哪天改成 delete-all-then-insert-all，
    账面上的集合一模一样，只有这个时刻会漂——那一格没有别的用例能抓。
    """
    world = rs.make_world(tmp_path)
    person = _person(world, "kept")
    _seed_edges(world, person, (world.root_dept_id, world.child_dept_id))
    before = _edge_updated_at(world, person, world.child_dept_id)

    with world.session() as session, sql_trace_support.traced(session) as captured:
        change = replace_user_departments(
            session,
            tenant_id=world.tenant_id,
            operator_id=world.admin_id,
            user_id=person,
            department_ids=[world.child_dept_id],
        )
        session.commit()

    assert change.department_ids == (world.child_dept_id,)
    assert change.added == ()
    assert change.removed == (world.root_dept_id,)
    assert len(sql_trace_support.statement_heads(captured, "ROLLBACK TO SAVEPOINT")) == 1
    assert _edge_updated_at(world, person, world.child_dept_id) == before
    assert world.edges(person) == (world.child_dept_id,)


def test_a_cross_tenant_row_turns_the_replacement_into_a_conflict(
    tmp_path: Path,
) -> None:
    """撞键的那条边**读前态看不见**：savepoint 牺牲那一条，而末尾的集合判把牺牲说成 409。

    脏行撞的是 `uq_membership_user_department` 不含 `tenant_id` 那一格（在册的结构性矛盾，
    登记在 `docs/progress/p7-round2.md` 步 C'）。**这一发原来是钉「静默少一行」的现行为的**，
    2026-12-16 交付前的复核把它换成钉拒绝——那一版 docstring 自己写了「那格改动必须让这一发红」，
    改动落的就是那一格（`replace_user_departments` 末尾判 `target ⊆ after`）。它一次量到三件事：

    1. **savepoint 不是装饰**：换成一条批量 INSERT，撞键会让整条语句回滚，`second` 也插不进去，
       于是 `_apply_edges` 那段话唯一可观测的后果变成「整批没插」而不是「少插一条」。
       本发用 `second` 那一行的确证（409 之前它真的插上了，随 HTTP 层的回滚一起消失）。
    2. **少写的边不再被 200 掩盖**：回执从前是 `replaced` + `department_ids=(second,)`，
       管理员要的是两格而账面只给一格，且整条链子零报错。
    3. **拒绝是整批退回**，不是「交出一半」：DELETE 与另一条 INSERT 一起回滚，
       库回到替换前的形状（口径二那句「没有部分成功这一档」在失败分支上也成立）。
    """
    world = rs.make_world(tmp_path)
    person = _person(world, "clash")
    first, second = sorted((world.root_dept_id, world.child_dept_id))
    _foreign_edge(world, person, first)

    with pytest.raises(ConflictError) as raised, world.session() as session:
        replace_user_departments(
            session,
            tenant_id=world.tenant_id,
            operator_id=world.admin_id,
            user_id=person,
            department_ids=[first, second],
        )
        session.commit()

    assert raised.value.detail["reason"] == "membership_edges_not_applied"
    assert raised.value.detail["department_ids"] == [first]
    assert raised.value.detail["user_id"] == person
    # 回滚后本租户一条边都没有：跨租户那条原样留着，`second` 随这一发一起退回。
    assert world.edges(person) == ()
    assert world.edge_rows(person) == ((world.other_tenant_id, first),)
    assert _edge_count(world) == 1


def test_an_unexpected_edge_violation_is_not_dressed_as_a_collision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """回读说「那条不在账上」的 `IntegrityError` **原样上抛**，不粉成「已在、跳过」。

    `_apply_edges` 从前是无条件 `pass`，注释断言「别的约束（外键 / 非空）照样从这里上抛」——
    那句为假：两种方言都把外键与非空违例折成 `IntegrityError`，于是它们走进同一支被吞掉，
    后果是「插了一条判活过的部门却违反外键」这种 schema 漂，被降格成回执少一行而 HTTP 仍 200。
    修法与 `users.py:_insert_user` 同形：撞了先回读**那条唯一键的列**，回读说真在才认碰撞。

    与用户侧那一发同一条诚实话：`tests/roster_support.py` 的引擎没开 `foreign_keys` pragma，
    所以「非唯一键违例」在替身级**没有自然现场**（开它的那些文件的名额今天由
    `tests/test_roster_support.py` **逐份读实际值**给出，不再靠 grep 数「提到」——
    上一版这里写的是「本仓另有十份测试文件开了它」，那个数**既没有判据命令也不区分提到与执行**，
    2026-12-17 步 E' 按台账同一批口径摘掉）。
    这里证的是分支：真的撞了键，而回读被谎称「没有」。真库上的外键那一档属
    `tests/test_roster_mysql.py`，本步未量。
    """
    world = rs.make_world(tmp_path)
    person = _person(world, "unexplained")
    first, second = sorted((world.root_dept_id, world.child_dept_id))
    _foreign_edge(world, person, first)
    monkeypatch.setattr(memberships_module, "_edge_row_present", lambda *_a, **_kw: False)

    with (
        pytest.raises(IntegrityError),
        world.session() as session,
    ):
        replace_user_departments(
            session,
            tenant_id=world.tenant_id,
            operator_id=world.admin_id,
            user_id=person,
            department_ids=[first, second],
        )


# ---------------------------------------------------------------------- 清空分支


def test_clearing_every_edge_emits_no_not_in_predicate(tmp_path: Path) -> None:
    """空目标 ⇒ 一条不带 `NOT IN` 的 DELETE，边清零。

    模块口径五与 `require_live_departments` 都点过「`NOT IN (())` 在 MySQL 上**永真**」。
    这里连语句文本一起钉：写成 `not_in(())` 之后 SQLite 渲染成恒真、语义也对，
    于是行为用例全绿而方言差留在语句里——只有看编译出的 WHERE 才知道少一列比巧一列好。
    """
    world = rs.make_world(tmp_path)
    person = _person(world, "wipe")
    _seed_edges(world, person, (world.root_dept_id, world.child_dept_id))

    with world.session() as session, sql_trace_support.traced(session) as captured:
        change = replace_user_departments(
            session,
            tenant_id=world.tenant_id,
            operator_id=world.admin_id,
            user_id=person,
            department_ids=[],
        )
        session.commit()

    deletes = sql_trace_support.statement_heads(captured, "DELETE FROM department_membership")
    assert len(deletes) == 1
    predicate = sql_trace_support.where_clause(deletes[0]).lower()
    assert " not in " not in predicate
    assert "department_membership.tenant_id = ?" in predicate
    assert "department_membership.user_id = ?" in predicate
    assert change.result is MembershipResult.REPLACED
    assert change.department_ids == ()
    assert change.removed == tuple(sorted((world.root_dept_id, world.child_dept_id)))
    assert change.added == ()
    assert world.edges(person) == ()


def test_an_empty_target_skips_the_liveness_queries(tmp_path: Path) -> None:
    """空集合不查 `department_closure`（`require_live_departments` 早退）。

    判据挑 `department_closure` 这张表：本模块只有判活那一支会摸它，所以「命中零次」
    比数 `SELECT department...` 的条数稳——后者与边的 join 读同形，量具自己就先说不清。
    """
    world = rs.make_world(tmp_path)
    person = _person(world, "noliveness")

    with world.session() as session, sql_trace_support.traced(session) as captured:
        replace_user_departments(
            session,
            tenant_id=world.tenant_id,
            operator_id=world.admin_id,
            user_id=person,
            department_ids=[],
        )
        session.commit()

    assert [sql for sql, _params in captured if "department_closure" in sql] == []
    assert sql_trace_support.writes(captured) == []


def test_clearing_an_account_without_edges_is_unchanged(tmp_path: Path) -> None:
    """空 ⇒ 空是 `unchanged`，不是 `replaced`。

    「什么都没改」这一档是审计的分界（口径二末段）；把两支合成 `replaced` 的后果是
    每次打开弹窗再点保存都留一行痕迹。
    """
    world = rs.make_world(tmp_path)
    person = _person(world, "alreadyempty")

    change = _replace(world, operator_id=world.admin_id, user_id=person, department_ids=[])

    assert change.result is MembershipResult.UNCHANGED
    assert change.department_ids == ()
    assert (change.added, change.removed) == ((), ())
    assert world.edges(person) == ()


# ---------------------------------------------------------------------- 主部门与边独立


def test_replacing_edges_does_not_touch_the_user_row(tmp_path: Path) -> None:
    """改边不写 `user` 表：五格逐字不动，语句里也没有 `UPDATE user`。

    两半各挡一种坏形状：语句那一半挡住「顺手把 `primary_dept_id` 刷成集合里的某一条」，
    值那一半挡住「UPDATE 了一条但写回同一个值」（`updated_at` 会漂，审计上就成了改过人）。
    """
    world = rs.make_world(tmp_path)
    person = _person(world, "independent", primary_dept_id=world.root_dept_id)
    row_before = world.user_row(person)

    with world.session() as session, sql_trace_support.traced(session) as captured:
        change = replace_user_departments(
            session,
            tenant_id=world.tenant_id,
            operator_id=world.admin_id,
            user_id=person,
            department_ids=[world.child_dept_id, world.other_dept_id],
        )
        session.commit()

    assert sql_trace_support.updates(captured, "user") == []
    assert world.user_row(person) == row_before
    assert change.primary_dept_id == world.root_dept_id
    assert change.department_ids == tuple(sorted((world.child_dept_id, world.other_dept_id)))


def test_an_edge_set_need_not_contain_the_primary_department(tmp_path: Path) -> None:
    """主部门不在归属集合里**不报错**：两半各有写入口，读侧取的是并集。

    校验「主部门必须在集合里」会把两件独立的事绑成一个必须同时成立的不变式，而
    `retrieval/principals.py:_seed_department_ids` 根本不要求它成立（模块头第一段）。
    """
    world = rs.make_world(tmp_path)
    person = _person(world, "outside", primary_dept_id=world.other_dept_id)

    change = _replace(
        world, operator_id=world.admin_id, user_id=person, department_ids=[world.root_dept_id]
    )

    assert change.department_ids == (world.root_dept_id,)
    assert change.primary_dept_id == world.other_dept_id
    assert world.edges(person) == (world.root_dept_id,)
    assert _primary_of(world, person) == world.other_dept_id


def test_clearing_the_edges_leaves_the_primary_department_visible(tmp_path: Path) -> None:
    """口径五那格不对称：清空边之后主部门仍在，且**回执把它带回来**。

    后果是读侧的并集仍会 seed 出那个部门（「他不在任何部门，却看得到那个部门的文档」）——
    那是并集的直接结果而不是 bug。回执带回 `primary_dept_id` 是为了让它**账面可见**。
    """
    world = rs.make_world(tmp_path)
    person = _person(world, "stray", primary_dept_id=world.child_dept_id)
    _seed_edges(world, person, (world.child_dept_id,))

    change = _replace(world, operator_id=world.admin_id, user_id=person, department_ids=[])
    view = _read(world, person)

    assert change.department_ids == ()
    assert change.primary_dept_id == world.child_dept_id
    assert _primary_of(world, person) == world.child_dept_id
    assert view.primary_dept_id == world.child_dept_id
    assert view.items == ()


# ---------------------------------------------------------------------- is_primary 那一列


def test_the_edge_column_stays_false_even_for_the_primary_department(tmp_path: Path) -> None:
    """`is_primary` 走列默认 `False`，即使这条边正好指着主部门。

    镜像它需要维持「改 `primary_dept_id` 时同步一批布尔」这条跨表不变式，而那条不变式
    今天零读者；代价是它可以静默漂（口径一）。所以「永远 False」是判定，这一发把它钉成事实。
    """
    world = rs.make_world(tmp_path)
    person = _person(world, "flag", primary_dept_id=world.root_dept_id)

    change = _replace(
        world,
        operator_id=world.admin_id,
        user_id=person,
        department_ids=[world.root_dept_id, world.other_dept_id],
    )

    assert change.primary_dept_id == world.root_dept_id
    assert world.is_primary_column(person) == (False, False)
    assert world.edges(person) == tuple(sorted((world.root_dept_id, world.other_dept_id)))


def test_the_insert_statement_does_not_name_the_is_primary_column() -> None:
    """`.values(...)` 恰好三个键，没有 `is_primary`。

    **这一发的判据是源码，不是 SQL 文本**：ORM 的 Python 侧列默认会让渲染出的语句带上
    `is_primary = 0`（本机探针实测），所以按「INSERT 里没有这一列」写断言的那一发**永远红**，
    而红的原因是量具读错了地方。要钉的是「代码里没有人写这一列」。
    """
    tree = _memberships_syntax()
    values_calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "values"
    ]

    assert len(values_calls) == 1
    written = {keyword.arg for keyword in values_calls[0].keywords}
    assert written == {"tenant_id", "user_id", "department_id"}


def test_no_production_code_reads_or_writes_the_edge_is_primary_column() -> None:
    """全 `src/kb` 扫属性访问：这一列**零读零写**（口径一的判据本体）。

    这一发取代 docstring 里那句 `grep -rn is_primary src/kb 只有两处命中`——那句已过期：
    本步往 `api/roster.py` 写了四处**渲染期字段名**（字符串键，与边表那一列无关），
    同一条 grep 现量十二处。词扫分不清「这一列」与「这个名字」，AST 能：属性访问才是读写，
    字符串键与同名关键字实参都不是。
    """
    attributes, keywords = _attribute_and_keyword_files("is_primary")

    assert attributes == set()
    # 无关命中按族登记：Milvus 表示「主键字段」的同名关键字实参。
    assert keywords == {"vectorstore/schema.py"}


# ---------------------------------------------------------------------- 读端


def test_the_view_reports_department_cells_not_edge_columns(tmp_path: Path) -> None:
    """读边却返回部门的列（`id` / `name` / `level`），界面不必再拉一次部门树自己 join。

    外键保证两张表的行一定同时存在，所以 join 不会让任何一行消失（`UserDepartmentEntry`
    的 docstring 点过这一条）。
    """
    world = rs.make_world(tmp_path)
    person = _person(world, "viewer")
    _seed_edges(world, person, (world.other_dept_id,))

    view = _read(world, person)

    assert view.user_id == person
    assert view.primary_dept_id is None
    assert len(view.items) == 1
    entry = view.items[0]
    assert entry.department_id == world.other_dept_id
    assert entry.name == "财务部"
    assert entry.level == 1


def test_the_items_are_ordered_by_department_id(tmp_path: Path) -> None:
    """集合按 `department_id` 升序，与插入顺序无关。

    「编辑归属」弹窗的勾选顺序要稳定；不排序的话两位管理员看到的顺序取决于各自的写入史。
    """
    world = rs.make_world(tmp_path)
    person = _person(world, "order")
    order = sorted((world.other_dept_id, world.child_dept_id, world.root_dept_id), reverse=True)
    _seed_edges(world, person, tuple(order))

    view = _read(world, person)

    assert [entry.department_id for entry in view.items] == sorted(order)


def test_an_unknown_or_foreign_person_is_the_same_404(tmp_path: Path) -> None:
    """跨租户的用户与根本不存在的用户**同一句** 404（复用 `users.resolve_user`）。

    两句分开就等于给越权者一枚「这个 id 存在吗」的探针；与 `users.py` 那族同一条
    不可枚举判据（差别只在码：那里的读者在改别人的账面，「不在本租户」对他就是坐标不对）。
    """
    world = rs.make_world(tmp_path)

    for user_id in (_ABSENT_USER_ID, world.foreign_admin_id):
        with pytest.raises(NotFoundError) as raised:
            _read(world, user_id)
        assert str(raised.value) == "用户不存在"

        with pytest.raises(NotFoundError):
            _replace(
                world,
                operator_id=world.admin_id,
                user_id=user_id,
                department_ids=[world.root_dept_id],
            )


def test_an_edge_to_a_tombstoned_department_is_still_listed(tmp_path: Path) -> None:
    """墓碑部门的边**照样列出来**（读端不判部门活）。

    这一发钉的是**现行为**，不是「这是对的」：本步没有删除通路，可达的只有手工写库那类。
    真做部门删除时这一行要一并判「墓碑边是过滤掉还是标出来」（`read_user_departments` 的
    docstring 已点名，登记在 `docs/progress/p7-round2.md` 步 C'）。留着这一发的价值是
    **不让那次改动悄悄发生**——过滤掉或标出来都得先改这条断言。
    """
    world = rs.make_world(tmp_path)
    person = _person(world, "tomb")
    dead = rs.make_department_row(world, "已撤销的组", level=2)
    _seed_edges(world, person, (dead,))
    rs.tombstone_department(world, dead)

    view = _read(world, person)

    assert [entry.department_id for entry in view.items] == [dead]
    assert view.items[0].name == "已撤销的组"
    assert view.items[0].level == 2


# ---------------------------------------------------------------------- 守卫次序与越权


@pytest.mark.parametrize("operator", ["member_id", "auditor_id", "dept_admin_id"])
def test_only_a_roster_admin_can_replace_edges(tmp_path: Path, operator: str) -> None:
    """放行集没有悄悄扩：`member` / `auditor` / `dept_admin` 三档一律 403，且**零写入**。

    `dept_admin` 刻意不在放行集里（`services/acl/guards.py` 的注释：放行它等于把部门管理员
    升成全局管理员，属扩权）。种子若少一档，参数化那一条会指向一枚 `member` 而照样红不了——
    所以三档的档位由 `test_the_seed_carries_every_operator_the_gate_needs` 钉住。
    """
    world = rs.make_world(tmp_path)
    person = _person(world, "victim")
    _seed_edges(world, person, (world.root_dept_id,))
    edges_before = _edge_count(world)

    with world.session() as session, sql_trace_support.traced(session) as captured:
        with pytest.raises(PermissionDeniedError) as raised:
            replace_user_departments(
                session,
                tenant_id=world.tenant_id,
                operator_id=getattr(world, operator),
                user_id=person,
                department_ids=[world.child_dept_id],
            )
        session.rollback()

    assert str(raised.value) == _NOT_ROSTER_ADMIN_MESSAGE
    assert sql_trace_support.writes(captured) == []
    assert _edge_count(world) == edges_before


def test_a_non_admin_with_bad_coordinates_still_gets_403(tmp_path: Path) -> None:
    """越权者拿着「不存在的用户 + 不存在的部门」得到的是 403，不是 422 也不是 404。

    守卫次序（角色闸 → 部门判活 → 人坐标）就是为这一发排的：判活那一步会说出
    「这个部门坐标填错了」，而它排在角色闸之后，所以非管理员拿不到这句话
    （`require_roster_admin` 的 docstring 同一条：「id 在不在」不该是免权限探针）。
    """
    world = rs.make_world(tmp_path)

    with world.session() as session, pytest.raises(PermissionDeniedError) as raised:
        replace_user_departments(
            session,
            tenant_id=world.tenant_id,
            operator_id=world.member_id,
            user_id=_ABSENT_USER_ID,
            department_ids=[_ABSENT_USER_ID],
        )

    assert str(raised.value) == _NOT_ROSTER_ADMIN_MESSAGE


def test_a_dead_department_is_refused_before_the_person_is_looked_up(tmp_path: Path) -> None:
    """已软删的部门 ⇒ 422，且**排在人坐标之前**：用户 id 再离谱也不会变成 404。

    这条次序的可观测后果是：管理员拿一个填错的部门坐标去改一个不存在的人，看到的是
    「部门填错了」而不是「用户不存在」。反过来排会先泄露「这个 `user_id` 在不在」。
    """
    world = rs.make_world(tmp_path)
    dead = rs.make_department_row(world, "已撤销的组")
    rs.tombstone_department(world, dead)

    with pytest.raises(ValidationError) as raised:
        _replace(
            world,
            operator_id=world.admin_id,
            user_id=_ABSENT_USER_ID,
            department_ids=[dead],
        )

    assert str(dead) in str(raised.value)
    assert str(_ABSENT_USER_ID) not in str(raised.value)


def test_a_department_without_a_closure_row_is_409_not_422(tmp_path: Path) -> None:
    """部门在、闭包自反行缺 ⇒ 409。

    两种失败分码而不是合并（规矩 10）：422 会让客户端重试同一发并永远撞同一处，
    而这一发需要的是有人去补数据。与部门侧同一发判据同形，这里是**第二个调用点**——
    共用 `require_live_departments` 才让「把人挂进一棵半通的树」与「建一个半通的节点」
    不至于漂移成两套话术。
    """
    world = rs.make_world(tmp_path)
    person = _person(world, "broken")
    broken = rs.make_department_row(world, "闭包缺行", with_closure=False)

    with pytest.raises(ConflictError) as raised:
        _replace(world, operator_id=world.admin_id, user_id=person, department_ids=[broken])

    assert str(broken) in str(raised.value)
    assert world.edges(person) == ()


def test_a_cross_tenant_department_is_not_usable(tmp_path: Path) -> None:
    """别家的部门坐标 ⇒ 422「在本租户内不存在」，而不是外键错。

    判活按 `tenant_id` 过滤，所以跨租户引用在这里就断了；漏掉那半谓词的下场是插进一条
    「人在 A 租户、边指向 B 租户部门」的边，而读侧的 join 会把它当真。
    """
    world = rs.make_world(tmp_path)
    person = _person(world, "xdept")
    foreign = rs.make_department_row(
        world, "别家的组", tenant_id=world.other_tenant_id, level=1
    )

    with pytest.raises(ValidationError):
        _replace(world, operator_id=world.admin_id, user_id=person, department_ids=[foreign])

    assert world.edges(person) == ()


@pytest.mark.parametrize("bad", [0, -1, True, "3", 2.5, None])
def test_a_bad_department_coordinate_is_422_not_500(tmp_path: Path, bad: Any) -> None:
    """部门坐标的形状闸走 `guards.positive_id`（422），不是裸 `ValueError`（500，规矩 21）。

    这一批是**客户端这次填的引用**，所以 422；`bool` 在族内（`isinstance(True, int)` 为真，
    不挡就会把 `True` 安静当成部门 1）。越界那一档不在这里重复——`positive_id` 的上界判据
    整族住在 `tests/test_acl_role_gates.py`，这里只钉「形状不对走 422 这条路」，
    且断的是**异常类型**而不是话术（话术那一半由那一族钉，两处各写一份必然漂移）。
    """
    world = rs.make_world(tmp_path)
    person = _person(world, "badid")

    with pytest.raises(ValidationError):
        _replace(world, operator_id=world.admin_id, user_id=person, department_ids=[bad])

    assert world.edges(person) == ()


def test_the_service_layer_refuses_an_oversized_set(tmp_path: Path) -> None:
    """上界不只在 pydantic：直调服务层的 101 个坐标同样拒，且**拒在写之前**。

    `api/roster.py` 的 `Body(max_length=…)` 挡的是走 HTTP 的那一发，而名册服务层被本仓点名为
    「有绕过 pydantic 的调用方」（`users.py` 口径三那句「服务层还有 CLI 与运维脚本两个绕开
    pydantic 的调用方」，兑现方是步 D' 的 bootstrap）。逐条 savepoint 让列表长度直接等于语句条数，
    所以这一格没有上界时，一发运维脚本能开出无界条数的写语句。
    两半各钉一次：`tests/test_api_roster.py` 钉 pydantic 那一发（422 早退在查询之前），这一发钉
    共同的下游。计数口径与 pydantic 同形——**数提交的条目数而不是去重后的集合数**，所以拿同一个
    活部门填 101 次也拒（否则两侧一个数一个非，正是「界面上建不出、CLI 建得出」那一族）。
    """
    world = rs.make_world(tmp_path)
    person = _person(world, "oversize")
    oversized = [world.root_dept_id] * (memberships_module.MEMBERSHIP_MAX + 1)

    with (
        world.session() as session,
        sql_trace_support.traced(session) as captured,
        pytest.raises(ValidationError) as raised,
    ):
        replace_user_departments(
            session,
            tenant_id=world.tenant_id,
            operator_id=world.admin_id,
            user_id=person,
            department_ids=oversized,
        )

    assert str(memberships_module.MEMBERSHIP_MAX) in str(raised.value)
    assert sql_trace_support.writes(captured) == []
    assert world.edges(person) == ()


def test_the_membership_cap_sits_on_the_boundary(tmp_path: Path) -> None:
    """恰好到界的那一发**不由这一格拒**：它继续往下走到判活，红话换一句。

    两句话术不同源，所以这一发钉的是「上界没有顺手把合法请求吃掉」——只钉超限那一发的话，
    把判据写成 `>= MAX` 也照样绿，而那是把一个可用的请求变成不可用。入参用 100 个**不存在**的
    部门坐标：去重后仍是合法形状，但判活那一句必然先接手，于是红话指向哪一格是可分的。
    """
    world = rs.make_world(tmp_path)
    person = _person(world, "capedge")
    at_cap = [999999] * memberships_module.MEMBERSHIP_MAX

    with pytest.raises(ValidationError) as raised:
        _replace(world, operator_id=world.admin_id, user_id=person, department_ids=at_cap)

    assert "不存在" in str(raised.value)
    assert world.edges(person) == ()


# ---------------------------------------------------------------------- 租户谓词


def test_the_delete_predicate_carries_the_tenant(tmp_path: Path) -> None:
    """DELETE 谓词里的 `tenant_id`：一条租户写错的边**不被这次清空带走**。

    这条谓词在干净数据上不可观测（`user.id` 全库自增，一个人的 `user_id` 不会同时属于两个
    租户），所以只能手种脏行（`_foreign_edge`）。语句形状那一半在清空那一发已钉，这一发钉后果。
    """
    world = rs.make_world(tmp_path)
    person = _person(world, "tenantguard")
    foreign = rs.make_department_row(
        world, "别家的组", tenant_id=world.other_tenant_id, level=1
    )
    _seed_edges(world, person, (world.root_dept_id,))
    _foreign_edge(world, person, foreign)
    assert world.edge_rows(person) == tuple(
        sorted([(world.tenant_id, world.root_dept_id), (world.other_tenant_id, foreign)])
    )

    change = _replace(world, operator_id=world.admin_id, user_id=person, department_ids=[])

    assert change.department_ids == ()
    assert world.edges(person) == ()
    assert world.edge_rows(person) == ((world.other_tenant_id, foreign),)


def test_the_read_skips_an_edge_pointing_at_another_tenants_department(tmp_path: Path) -> None:
    """边的租户对、部门是别家的 ⇒ 读端不列它，差集也不算它。

    `_rows` 从前只带 `DepartmentMembership.tenant_id`，靠外键保证 `Department` 那一半同租户——
    而那条保证在跨租户脏行上不存在（`_foreign_dept_edge` 就是它的现场，且它是**本模块唯一一处**
    只在 join 侧补谓词才挡得住的形状）。同文件的 join 读是列表读与替换前后对账的共用体，
    所以漏这一半的代价不是「多显示一行」而是**差集算歪**：`before` 凭空多出一条不属于本租户的
    部门，回执于是报「删掉了它」，而写端根本没碰它（`test_the_delete_predicate_carries_the_tenant`
    已证 DELETE 带着边表租户谓词删不掉本行）——账面从此对不上，且零报错。
    """
    world = rs.make_world(tmp_path)
    person = _person(world, "depttenant")
    foreign = rs.make_department_row(
        world, "别家的组", tenant_id=world.other_tenant_id, level=1
    )
    _foreign_dept_edge(world, person, foreign)
    _seed_edges(world, person, (world.child_dept_id,))

    view = _read(world, person)
    change = _replace(
        world,
        operator_id=world.admin_id,
        user_id=person,
        department_ids=[world.child_dept_id, world.root_dept_id],
    )

    assert [entry.department_id for entry in view.items] == [world.child_dept_id]
    assert change.removed == ()
    assert change.added == (world.root_dept_id,)
    assert change.department_ids == tuple(sorted((world.child_dept_id, world.root_dept_id)))


def test_the_read_hides_a_foreign_edge_that_points_at_the_same_person(tmp_path: Path) -> None:
    """读端同样带租户谓词：那条脏边既不出现在视图里，也不参与差集。

    两半一起钉才是完整的那句「谓词里必须带 tenant」（规矩 14）：只钉写端的话，
    读端漏谓词会把别家的边算进 `removed`，而写端又不删它 ⇒ 账面永远显示「还有一条没删掉」。
    """
    world = rs.make_world(tmp_path)
    person = _person(world, "readtenant")
    foreign = rs.make_department_row(
        world, "别家的组", tenant_id=world.other_tenant_id, level=1
    )
    _foreign_edge(world, person, foreign)
    _seed_edges(world, person, (world.child_dept_id,))

    view = _read(world, person)
    change = _replace(
        world,
        operator_id=world.admin_id,
        user_id=person,
        department_ids=[world.child_dept_id],
    )

    assert [entry.department_id for entry in view.items] == [world.child_dept_id]
    assert change.result is MembershipResult.UNCHANGED
    assert (change.added, change.removed) == ((), ())
    assert world.edge_rows(person) == tuple(
        sorted([(world.tenant_id, world.child_dept_id), (world.other_tenant_id, foreign)])
    )


# ---------------------------------------------------------------------- 回执与字段表


def test_the_three_receipt_shapes_carry_no_credential() -> None:
    """三枚 dataclass 的字段表写死：视图三格、回执六格、单行三格，且没有一格像凭据。

    按字段名扫而不是逐个点名，因为这一族的坏形状是「顺手多带一列」：`email_digest` /
    `phone_digest` 连设计上的读者都没有（步 A'-3b 现量），把它们带进归属视图等于给一个
    可离线比对的摘要开一条外发通路。`docs/api.md` 的字段表按运行时键集对拍，所以多出来的
    那一格会被抄进契约，而不是被挡在门外。
    """
    forbidden = ("password", "hash", "digest", "token", "email", "phone")

    assert {field.name for field in dataclasses.fields(MembershipView)} == {
        "user_id",
        "primary_dept_id",
        "items",
    }
    assert {field.name for field in dataclasses.fields(MembershipChange)} == {
        "result",
        "user_id",
        "department_ids",
        "added",
        "removed",
        "primary_dept_id",
    }
    assert {field.name for field in dataclasses.fields(UserDepartmentEntry)} == {
        "department_id",
        "name",
        "level",
    }
    for shape in (MembershipView, MembershipChange, UserDepartmentEntry):
        names = {field.name for field in dataclasses.fields(shape)}
        assert not [name for name in names if any(bad in name for bad in forbidden)]


def test_the_two_result_enums_are_kept_apart_even_though_one_word_collides() -> None:
    """两枚结果表**不合并**，而它们确实共享 `unchanged` 这个字符串——这是判定，不是漏洞。

    `MembershipResult.UNCHANGED == UserResult.UNCHANGED` 为真（两枚都是 `StrEnum`，比较退化成
    比字符串）。记下来是因为它反直觉，且它**不是**规矩 10 说的「码互相顶替」：两枚活在两个
    端点的字段表里，没有任何一处把它们放进同一个分支比较。真要收紧，改的是**值**
    （`edges_unchanged`）而不是合并枚举——那要同批改 `docs/api.md` 的字段表。
    """
    assert {member.value for member in MembershipResult} == {"replaced", "unchanged"}
    assert {member.value for member in UserResult} == {
        "created",
        "already",
        "updated",
        "unchanged",
    }
    assert MembershipResult.UNCHANGED == UserResult.UNCHANGED
    assert MembershipResult.UNCHANGED is not UserResult.UNCHANGED


def test_both_membership_results_are_reachable_and_neither_is_an_error(tmp_path: Path) -> None:
    """两值各走到一次，且都不是异常（都是 200 的形状）。

    少覆盖一支就等于让那一支的语义没人钉，而 `unchanged` 恰恰长着「重放零写入」这条
    最容易被优化掉的分支。
    """
    world = rs.make_world(tmp_path)
    person = _person(world, "twovalues")

    replaced = _replace(
        world, operator_id=world.admin_id, user_id=person, department_ids=[world.root_dept_id]
    )
    unchanged = _replace(
        world, operator_id=world.admin_id, user_id=person, department_ids=[world.root_dept_id]
    )

    assert [change.result for change in (replaced, unchanged)] == [
        MembershipResult.REPLACED,
        MembershipResult.UNCHANGED,
    ]


# ---------------------------------------------------------------------- 写法闸（源码）


def test_the_module_writes_no_commit_and_takes_no_lock_of_its_own() -> None:
    """零 commit / 零 rollback（规矩 5），且本模块**自己**零 `with_for_update`（口径四）。

    锁只有一处，住在 `users.resolve_user`：锚点是 `user` 那一行，不是 N 条边。按边锁要先读到
    它们才能锁，而两个管理员反向增删同一批部门时取锁次序相反 ⇒ 死锁。「到底锁住没有」这半边
    SQLite 证不出（`FOR UPDATE` 是编译期 no-op），属真库档。
    第二半同样要钉：本模块**必须**继续经 `resolve_user` 取锚点——把那一发调用摘掉会变成
    「无锁读前态 → 写」，那是把口径四整段作废而行为用例全绿。所以断的是**调用点枚数**
    而不是「这个名字出现过」：只断后者的那一发，在有人把替换那一步换成一条不带锁的直读、
    而读端那一步仍然经它时，是绿的（本文件拿变异复验量到了这个差别）。
    """
    tree = _memberships_syntax()
    names, attributes = _name_and_attr_hits(tree)

    for forbidden in ("commit", "rollback", "with_for_update"):
        assert forbidden not in attributes
        assert forbidden not in names
    anchors = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        and node.func.id == "resolve_user"
    ]
    assert len(anchors) == 2


def test_the_module_never_touches_the_job_layer() -> None:
    """改名册不派 ACL 作业，一句都不派（口径三），四个面一起扫。

    与用户侧同一条闸、同一条理由：多排一条作业不会让行为用例变红。机制上「张三调去研发部」
    对应不上任何一篇文档（`dispatch_acl_change` 的签名要 `document_id`），而读侧主体集是
    查询期现算的，所以边一变下一次检索就已是新形状。**代价点名**：今天没有任何主体缓存
    要失效（步 A'-3b 现量 `CacheScope` 四档全仓零消费者），日后真加那一格必须同批回来接
    `cache_scope`，否则「改完还看得到」会以一种不留痕的方式出现。
    """
    tree = _memberships_syntax()
    names, attributes = _name_and_attr_hits(tree)
    forbidden = {"dispatch_acl_change", "JobKind", "enqueue", "settle", "ClaimedJob"}

    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in node.names
    }
    modules = {
        node.module or ""
        for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
    }

    assert not forbidden & imported
    assert not forbidden & attributes
    assert not forbidden & names
    assert not [module for module in modules if "workers" in module or "jobs" in module]


def test_the_only_delete_targets_the_edge_table(tmp_path: Path) -> None:
    """每一次替换只发**一条** DELETE，且打在 `department_membership` 上。

    行为用例证不出「顺手也删了别的表」——删 `user` 或 `department` 会让后续读端 404，
    而那发红话指向读端，看不出是谁干的。语句形状是唯一能点名删除目标的判据。
    """
    world = rs.make_world(tmp_path)
    person = _person(world, "onlydelete")
    _seed_edges(world, person, (world.root_dept_id, world.child_dept_id))

    with world.session() as session, sql_trace_support.traced(session) as captured:
        replace_user_departments(
            session,
            tenant_id=world.tenant_id,
            operator_id=world.admin_id,
            user_id=person,
            department_ids=[world.other_dept_id],
        )
        session.commit()

    deletes = [sql for sql, _params in captured if sql.strip().upper().startswith("DELETE")]
    assert len(deletes) == 1
    assert deletes[0].strip().upper().startswith("DELETE FROM DEPARTMENT_MEMBERSHIP")


# ---------------------------------------------------------------------- 夹具自守


def test_the_seed_starts_without_edges(tmp_path: Path) -> None:
    """夹具自守：种子**没有任何边**，且三个部门都判得过活。

    前一半挡住「`added` 的期望集其实来自种子里就有的行」那种自证；后一半挡住「判活那一发
    因为部门本来就死着而恒绿」。两半都在本文件开头量，因为几乎所有期望集都建立在它们上面。
    """
    world = rs.make_world(tmp_path)

    assert _edge_count(world) == 0
    for person in (world.admin_id, world.member_id, world.super_id):
        assert world.edges(person) == ()
    with world.session() as session:
        rows = session.execute(
            text(
                "SELECT id FROM department WHERE tenant_id = :tenant_id "
                "AND deleted_at IS NULL ORDER BY id"
            ),
            {"tenant_id": world.tenant_id},
        ).all()
    assert [int(row.id) for row in rows] == sorted(
        [world.root_dept_id, world.child_dept_id, world.other_dept_id]
    )


def test_the_seed_carries_every_operator_the_gate_needs(tmp_path: Path) -> None:
    """夹具自守：参数化那三档操作者**真的**是 member / auditor / dept_admin。

    把档位写死在这里，而不是靠 `getattr(world, "member_id")` 的名字自证：种子若把
    `dept_admin_id` 建成 `kb_admin`，`test_only_a_roster_admin_can_replace_edges` 的第三条
    会以「不该 403」红，读起来像闸门松了，而坏的是种子。顺带钉 `admin_id` / `super_id`
    两档仍在放行集里（否则全部写用例都红在 403 上，红话不指向被测代码）。
    """
    world = rs.make_world(tmp_path)

    roles = {
        label: world.user_row(getattr(world, label))[2]
        for label in ("member_id", "auditor_id", "dept_admin_id", "admin_id", "super_id")
    }
    assert roles == {
        "member_id": UserRole.MEMBER.value,
        "auditor_id": UserRole.AUDITOR.value,
        "dept_admin_id": UserRole.DEPT_ADMIN.value,
        "admin_id": UserRole.KB_ADMIN.value,
        "super_id": UserRole.SUPER_ADMIN.value,
    }


def test_a_seeded_edge_is_visible_to_both_readers(tmp_path: Path) -> None:
    """夹具自守：手种的边同时被 `world.edges` 与 `world.edge_rows` 看见。

    量具说谎的形状是「种了但没提交」：那一族用例的期望集全部按「库里有这条边」算，
    而库里没有 ⇒ 每一发都以「回执少了东西」红，红话指向被测代码。
    """
    world = rs.make_world(tmp_path)
    person = _person(world, "selfcheck")
    _seed_edges(world, person, (world.child_dept_id, world.other_dept_id))

    assert world.edges(person) == tuple(sorted((world.child_dept_id, world.other_dept_id)))
    assert world.edge_rows(person) == tuple(
        sorted([(world.tenant_id, world.child_dept_id), (world.tenant_id, world.other_dept_id)])
    )
    assert [entry.department_id for entry in _read(world, person).items] == sorted(
        (world.child_dept_id, world.other_dept_id)
    )


def test_the_module_under_test_is_the_one_being_scanned() -> None:
    """源码闸的量具自守：扫的确实是 `memberships.py`，且它能解析。

    路径写错时 `ast.parse` 抛 `FileNotFoundError`（红话还算清楚），但**指到别的文件**时
    所有源码闸都会绿——那一族闸一个行为都不跑，所以自守必须在。
    """
    assert _MEMBERSHIPS_SOURCE.name == "memberships.py"
    assert memberships_module.__file__ is not None
    assert Path(memberships_module.__file__).resolve() == _MEMBERSHIPS_SOURCE.resolve()
