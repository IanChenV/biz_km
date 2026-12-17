"""部门树的写侧与读侧：建一个节点补齐闭包、同父同名按重放收、平铺翻页、判活给另两模块用。

**证明范围**：SQLite 文件库 + 直调服务层，不起 `TestClient`。端点那一层的形状
（必填键、边界、渲染）在 `tests/test_api_roster.py`，本文件证的是「写进去的树对不对」。

四族断言各挡一种具体的假绿：

1. **闭包行逐字钉，不钉条数**。`closure_rows == 3` 放过「少一行 `(root, 新, 2)`、
   多一行 `(root, 新, 1)`」——两者都是三行，而后者让打在 root 上的授权对孙子不可见（口径二）。
   所以断的是 `(ancestor_id, depth)` 的完整集合，外加祖先侧那一半。
2. **写侧与夹具是同一条不变式的两处实现**（`_write_closure` 的 docstring 自己点名了这件事），
   于是单独钉一次两棵树**按结构同构**。夹具那侧被本仓几十处调用：它漂了，
   所有「用夹具种树」的用例证的都是一棵生产建不出来的树。
3. **重放判定要看到「回的是库里那一行」**。`already` 那一支若回显请求值，
   大小写不同的那次提交会让调用方以为 `R&D` 是他这次起的名字（口径三）。
4. **`already` 那一支零写入**，按语句清单钉而不是按「行数没变」钉：
   后者放过了「顺手 UPDATE 一遍 `updated_at`」——那是本模块唯一一处
   会把「他真改过树」与「他重发了一次」折成同形的动作。
"""

from __future__ import annotations

import ast
import dataclasses
import inspect
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select, text

import factories as f
import roster_support as rs
import sql_trace_support
from kb.core.errors import ConflictError, PermissionDeniedError, ValidationError
from kb.db.models import Department, DepartmentClosure
from kb.services.acl.guards import _NOT_ROSTER_ADMIN_MESSAGE
from kb.services.roster import (
    DEPARTMENT_MAX_DEPTH,
    create_department,
    list_departments,
    require_live_departments,
)

_SRC_ROOT = Path(__file__).resolve().parents[1] / "src" / "kb"
_DEPT_SOURCE = _SRC_ROOT / "services" / "roster" / "departments.py"


def _create(world: rs.World, *, operator_id: int, name: str, **kwargs: Any) -> Any:
    """建一次并提交。测试自己 commit 的理由见 `roster_support.World.session` 的 docstring。"""
    with world.session() as session:
        change = create_department(
            session,
            tenant_id=world.tenant_id,
            operator_id=operator_id,
            name=name,
            **kwargs,
        )
        session.commit()
    return change


def _closure_of(world: rs.World, department_id: int) -> tuple[tuple[int, int], ...]:
    return world.closure_rows(department_id)


def _soft_delete(world: rs.World, department_id: int) -> None:
    """给一行打上墓碑。走裸 SQL：名册里**没有**软删的写端（口径四），没有服务函数可用。"""
    with world.session() as session:
        session.execute(
            text("UPDATE department SET deleted_at = '2026-12-16 00:00:00' WHERE id = :id"),
            {"id": department_id},
        )
        session.commit()


# ---------------------------------------------------------------------- 建：闭包形状


def test_a_root_department_writes_only_its_self_row(tmp_path: Path) -> None:
    """顶级节点：一行自反，`depth=0`，`level=1`。

    `level` 与闭包的 `depth` 是两列：前者给人看，后者算权限差值。
    这里两列各断一次，因为它们各自都可能被写歪成「拿另一列顶替」。
    """
    world = rs.make_world(tmp_path)

    change = _create(world, operator_id=world.admin_id, name="平台部")

    assert change.result.value == "created"
    assert change.level == 1
    assert change.parent_id is None
    assert change.closure_rows == 1
    assert _closure_of(world, change.department_id) == ((change.department_id, 0),)


def test_a_child_gets_the_parents_whole_chain_plus_one(tmp_path: Path) -> None:
    """三层链上的第三个节点：闭包里 root/父/自己三行齐，深度分别 2/1/0。

    种子用的是夹具（`world.child_dept_id` 挂在 `root_dept_id` 下），
    所以这一发同时证「写侧读得懂夹具种的树」——与下一条互为正反。
    """
    world = rs.make_world(tmp_path)

    change = _create(
        world, operator_id=world.admin_id, name="存储组", parent_id=world.child_dept_id
    )

    assert change.level == 3
    assert change.closure_rows == 3
    assert _closure_of(world, change.department_id) == (
        (world.root_dept_id, 2),
        (world.child_dept_id, 1),
        (change.department_id, 0),
    )
    # 父一侧也要长出这一行：口径二说的「打在父身上的授权对整棵子树可见」靠的就是它。
    assert (change.department_id, 1) in world.ancestor_rows(world.child_dept_id)
    assert (change.department_id, 2) in world.ancestor_rows(world.root_dept_id)


def test_the_written_tree_and_the_fixture_tree_are_structurally_identical(
    tmp_path: Path,
) -> None:
    """服务侧建的三层链与 `tests/factories.py:build_closure` 种的三层链，按**名字**同构。

    比的是 `{后代名: {(祖先名, depth)}}` 而不是比 id：两棵树住在不同租户、id 天然不同，
    而不变式说的是形状。这一发不是冗余——`_write_closure` 按父的闭包行**递推**，
    夹具按**显式祖先列表**从 1 起编号，两处对同一棵树必须给出同一批行。
    夹具那侧还是「最近祖先在前」（`tests/test_db_identity.py` 的 `[tech, root]` 同序）：
    顺序传反会让整棵夹具树**看起来是平的**——每层都只差深度而不差行数。
    """
    world = rs.make_world(tmp_path)
    names = ("甲", "乙", "丙")

    parent_id: int | None = None
    for name in names:
        parent_id = _create(
            world, operator_id=world.admin_id, name=name, parent_id=parent_id
        ).department_id
    via_service = _shape_by_name(world, tenant_id=world.tenant_id, names=names)

    with world.session() as session:
        beta = f.make_tenant(session, "beta")
        dept_a = f.make_department(session, beta, "甲")
        dept_b = f.make_department(session, beta, "乙", parent=dept_a)
        dept_c = f.make_department(session, beta, "丙", parent=dept_b)
        f.build_closure(session, dept_a, [])
        f.build_closure(session, dept_b, [dept_a])
        f.build_closure(session, dept_c, [dept_b, dept_a])
        # 标量必须在提交**之前**取：commit 会 expire 全部实体，之后再碰 `.id`
        # 是在一条已关闭的会话上重读整行（`roster_support` 模块 docstring 第 2 条同一判据）。
        beta_id = int(beta.id)
        session.commit()
    via_fixture = _shape_by_name(world, tenant_id=beta_id, names=names)

    assert via_service == via_fixture
    # 同构不等于「两边都空」，所以正例自己也写一遍字面读数。
    assert via_service["丙"] == frozenset({("丙", 0), ("乙", 1), ("甲", 2)})


def test_deepening_a_chain_costs_one_row_per_ancestor(tmp_path: Path) -> None:
    """闭包行数随**链长**线性增长，而不是随子树大小。

    这是当初选闭包表而不是嵌套集/递归 CTE 那笔账的读数
    （`db/models/identity.py:DepartmentClosure`）。断「第 n 层 = n 行」而不是断「四行」本身：
    后者放过「实现改成把整棵子树复制一遍」那种写法。
    """
    world = rs.make_world(tmp_path)
    parent_id = world.root_dept_id
    for depth in range(2, 5):
        change = _create(
            world, operator_id=world.admin_id, name=f"第{depth}层", parent_id=parent_id
        )
        assert change.level == depth
        assert change.closure_rows == depth
        parent_id = change.department_id


# ---------------------------------------------------------------------- 建：重放判定


def test_the_same_name_under_the_same_parent_is_a_replay(tmp_path: Path) -> None:
    """同父同名 ⇒ `already`、回库里那一行的坐标、**闭包一行都不多**，且零写入语句。"""
    world = rs.make_world(tmp_path)
    first = _create(
        world, operator_id=world.admin_id, name="内核二组", parent_id=world.root_dept_id
    )

    with world.session() as session, sql_trace_support.traced(session) as captured:
        second = create_department(
            session,
            tenant_id=world.tenant_id,
            operator_id=world.admin_id,
            name="内核二组",
            parent_id=world.root_dept_id,
        )
        session.flush()
        writes = [
            sql
            for sql, _ in captured
            if sql.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))
        ]

    assert second.result.value == "already"
    assert second.department_id == first.department_id
    assert second.closure_rows == 0
    assert writes == []
    assert _closure_of(world, first.department_id) == (
        (world.root_dept_id, 1),
        (first.department_id, 0),
    )


def test_case_difference_alone_still_counts_as_the_same_name(tmp_path: Path) -> None:
    """`R&D` 与 `r&d` 算同一次提交（口径三）。

    这条在 SQLite 上**只有显式 `func.lower()` 才成立**——真库靠 `utf8mb4_0900_ai_ci` 自动折叠。
    所以它同时是那条 collation 口径在替身级的替身：哪天有人摘掉 `func.lower()`，
    这一发红，而不是「上线那天建出两行」。
    """
    world = rs.make_world(tmp_path)
    upper = _create(world, operator_id=world.admin_id, name="R&D", parent_id=world.root_dept_id)

    again = _create(world, operator_id=world.admin_id, name="r&d", parent_id=world.root_dept_id)

    assert again.result.value == "already"
    assert again.department_id == upper.department_id
    # 回显的是**库里那一行**的名字，不是这次提交的写法。
    assert again.name == "R&D"


def test_the_same_name_under_a_different_parent_is_a_new_department(tmp_path: Path) -> None:
    """重放判据带 `parent_id`。少了那一格，「根下的财务部」会让任何子部门里都建不出财务部。"""
    world = rs.make_world(tmp_path)
    root_level = _create(world, operator_id=world.admin_id, name="财务组")

    child_level = _create(
        world, operator_id=world.admin_id, name="财务组", parent_id=world.root_dept_id
    )

    assert root_level.department_id != child_level.department_id
    assert child_level.result.value == "created"
    assert child_level.level == 2


def test_a_soft_deleted_sibling_does_not_block_a_new_one(tmp_path: Path) -> None:
    """重放判据带 `deleted_at IS NULL`：墓碑不参与同名判定。

    漏了那一格的下场是**部门建不出来**（一直回 `already`，指向一个已撤的 id），
    而界面上看是「点了没反应」。这一族在替身级最容易漏，因为种子通常不软删。
    """
    world = rs.make_world(tmp_path)
    dead = _create(world, operator_id=world.admin_id, name="临时组")
    _soft_delete(world, dead.department_id)

    fresh = _create(world, operator_id=world.admin_id, name="临时组")

    assert fresh.result.value == "created"
    assert fresh.department_id != dead.department_id


@pytest.mark.parametrize("bad_name", ["", "   ", "\t\n", "x" * 129])
def test_an_unusable_name_is_rejected_before_any_department_read(
    tmp_path: Path, bad_name: str
) -> None:
    """空白名与超长名：422，且**没碰过 `department` 表**。

    超长走的是 `_checked_name` 而不是 pydantic——服务层必须自己挡，因为 CLI 是第二个入口（步 D'）。
    `129` 是 `DEPARTMENT_NAME_MAX_LENGTH + 1`，取恰好越界那一格：以内不红、以外必红。
    """
    world = rs.make_world(tmp_path)
    with world.session() as session, sql_trace_support.traced(session) as captured:
        with pytest.raises(ValidationError):
            create_department(
                session, tenant_id=world.tenant_id, operator_id=world.admin_id, name=bad_name
            )
        tables = _tables_read(captured)

    assert "department" not in tables


def test_whitespace_around_a_name_is_not_part_of_the_key(tmp_path: Path) -> None:
    """存 strip 之后的串，且「研发部」与「研发部␣」是同一个部门。

    两侧空白在界面上看不出来，却会让重放判定失效（口径三）。断言分两半：
    **落库的 `name` 是干净的**（否则下一次比对仍然不等），且第二次提交判成重放。
    """
    world = rs.make_world(tmp_path)
    first = _create(world, operator_id=world.admin_id, name="  研发部  ")

    second = _create(world, operator_id=world.admin_id, name="研发部")

    assert first.name == "研发部"
    assert second.result.value == "already"
    assert second.department_id == first.department_id
    with world.session() as session:
        stored = session.execute(
            select(Department.name).where(Department.id == first.department_id)
        ).scalar_one()
    assert stored == "研发部"


# ---------------------------------------------------------------------- 建：父节点那一侧


def test_a_parent_without_a_self_row_is_refused(tmp_path: Path) -> None:
    """父缺自反闭包行 ⇒ **409 点名**，而不是安静写出一棵半通的树（口径二）。

    这条 409 的形状值得停下来看：它不是「客户端填错了」（那是 422），
    而是「库里有一行是坏的」。回 422 会让客户端重试同一发并永远撞同一处。
    坏种子只能靠 `with_closure=False` 造——写侧建不出这种行，这正是它不可达的证明。
    """
    world = rs.make_world(tmp_path)
    broken = rs.make_department_row(world, "孤儿部门", with_closure=False)

    with pytest.raises(ConflictError) as raised:
        _create(world, operator_id=world.admin_id, name="它的子部门", parent_id=broken)

    assert raised.value.detail["reason"] == "closure_self_row_missing"
    assert raised.value.detail["department_id"] == broken
    assert raised.value.detail["field"] == "parent_id"
    with world.session() as session:
        children = session.execute(
            select(Department.id).where(Department.name == "它的子部门")
        ).all()
    assert children == []


def test_a_department_whose_row_is_whole_can_still_host_a_child(tmp_path: Path) -> None:
    """对照发：同一个位置把自反行补上，同一发建号就成功。

    没有这一发，上一条只证了「传一个坏 id 会 409」——而那与「判据是不是真在读闭包表」
    是两件事（把判据写成「`parent_id` 落在某个黑名单里就 409」也过得了上一条）。
    """
    world = rs.make_world(tmp_path)
    broken = rs.make_department_row(world, "待补部门", with_closure=False)
    with world.session() as session:
        session.add(
            DepartmentClosure(
                tenant_id=world.tenant_id, ancestor_id=broken, descendant_id=broken, depth=0
            )
        )
        session.commit()

    change = _create(world, operator_id=world.admin_id, name="它的子部门", parent_id=broken)

    assert change.result.value == "created"
    assert change.level == 2
    assert _closure_of(world, change.department_id) == ((broken, 1), (change.department_id, 0))


@pytest.mark.parametrize(
    ("parent_id", "expected_fragment"),
    [
        (0, "必须为正整数"),
        (-1, "必须为正整数"),
        (2**63, "超出 id 的取值范围"),
        (10**12, "不存在或已删除"),
    ],
)
def test_an_unusable_parent_coordinate_is_422_not_500(
    tmp_path: Path, parent_id: int, expected_fragment: str
) -> None:
    """四种坏父坐标**全是 422**，而话术分两类——分类是有意的。

    `0` / `-1` / `2**63` 是「这个数根本不是坐标」（`positive_id` 那一层），
    `10**12` 是「坐标合法但本租户没有这一行」（`_live_levels`）。合成一句就分不清
    「客户端拼错了 id」与「那行被人删了」。上界那一格尤其要紧：2026-12-13 实测过
    越界 id 在 SQLite 绑定期抛 `OverflowError`（不在 `AppError` 映射表里 ⇒ 用户侧 500）。
    """
    world = rs.make_world(tmp_path)

    with pytest.raises(ValidationError) as raised:
        _create(world, operator_id=world.admin_id, name="任意", parent_id=parent_id)

    assert expected_fragment in str(raised.value)


def test_a_foreign_or_soft_deleted_parent_is_not_visible(tmp_path: Path) -> None:
    """跨租户与已软删的父都按「不存在」处理 ⇒ 422 同一句。

    合成一句是判定（不可枚举），但**两个种子都得种**：只测跨租户会放过
    「谓词漏了 `deleted_at IS NULL`」，只测软删会放过「谓词漏了 `tenant_id`」——
    后者是规矩 14 的直接违反，而它在同租户的种子上永远看不出来。
    """
    world = rs.make_world(tmp_path)
    foreign = rs.make_department_row(world, "别家的部门", tenant_id=world.other_tenant_id)
    dead = rs.make_department_row(world, "已撤的部门")
    _soft_delete(world, dead)

    for parent_id in (foreign, dead):
        with pytest.raises(ValidationError) as raised:
            _create(world, operator_id=world.admin_id, name="子", parent_id=parent_id)
        assert "在本租户内不存在或已删除" in str(raised.value)


# ---------------------------------------------------------------------- 建：深度上界


def test_a_chain_stops_at_the_depth_cap(tmp_path: Path) -> None:
    """链建到第 `DEPARTMENT_MAX_DEPTH` 层成立，再往下一层拒 ⇒ **上界含端点**。

    「建成」与「拒绝」写在同一发里是判定而不是节省：两支共用同一个边界比较，
    分成两发时把 `parent_level + 1 >` 写成 `>=`，两发照样全绿——那发拒只是撞在低一层上，
    红话不指向端点而指向「第 31 层建不出来」。合在一发，端点塌了才红。

    上界挡的是可核对的账而不是整洁：闭包行数随链长线性增长
    （`test_deepening_a_chain_costs_one_row_per_ancestor` 那条读数），而本包**没有改名、
    移动与删除**（口径四），一条无界的链建出来后只能靠 SQL 收拾——那正是台账 8.3 移交的这一格。
    """
    world = rs.make_world(tmp_path)
    deepest = _chain_to_level(world, level=DEPARTMENT_MAX_DEPTH)
    before = _department_count(world)

    with pytest.raises(ValidationError) as raised:
        _create(world, operator_id=world.admin_id, name="够不着的一层", parent_id=deepest)

    message = str(raised.value)
    assert str(DEPARTMENT_MAX_DEPTH) in message
    assert _department_count(world) == before


def test_the_depth_refusal_carries_no_reason_code(tmp_path: Path) -> None:
    """深度那一拒**不带 `detail.reason`**，话术带两个数——与归属上界同侧而不是同形。

    形状抄 `memberships.py` 的 `MEMBERSHIP_MAX` 那一支：同为「这条请求的形状不合法」的 422，
    同不带 reason。这不是偷懒，是有意的不对称——`closure_self_row_missing` 带 reason 因为它的
    坏处在**库里**（运维要按 reason 知道去哪张表补行），而深度超限的出路只有一条：换父节点。
    代价点名：`docs/api.md` 的 reason 清单因此不因本格变化，界面上只能按 HTTP 文本提示。
    """
    world = rs.make_world(tmp_path)
    deepest = _chain_to_level(world, level=DEPARTMENT_MAX_DEPTH)

    with pytest.raises(ValidationError) as raised:
        _create(world, operator_id=world.admin_id, name="够不着的一层", parent_id=deepest)

    assert raised.value.detail is None


def test_the_cap_reads_the_stored_level_not_the_closure_depth(tmp_path: Path) -> None:
    """判据读 `department.level` 那一列，不读闭包深度——**这条不对称是选出来的**。

    父的 `level` 已经在 `_live_levels` 那次读里拿到，取闭包深度要再发一条 join；
    两列今天由同一次写维护（`_write_closure` 的 docstring：同生同灭但**不互相顶替**）。
    这一发把父的 `level` 手工涂成上界而闭包链仍只有一层：若实现改成数闭包，它就绿而这里红。

    形状今天不可达（写侧建不出两列不一致的行，`make_department_row` 是唯一能种的），
    留着的理由是它是**判定**而不是待复现的缺陷——同 `users.py` 里 `deleted_at IS NULL` 那一条。
    """
    world = rs.make_world(tmp_path)
    shallow_but_labeled_deep = rs.make_department_row(
        world, "涂歪了深度的部门", parent_id=world.root_dept_id, level=DEPARTMENT_MAX_DEPTH
    )
    assert _closure_of(world, shallow_but_labeled_deep) == ((shallow_but_labeled_deep, 0),)

    with pytest.raises(ValidationError):
        _create(
            world,
            operator_id=world.admin_id,
            name="按闭包算只第二层",
            parent_id=shallow_but_labeled_deep,
        )


def test_a_broken_parent_still_409s_before_the_depth_cap(tmp_path: Path) -> None:
    """父既缺自反行又处在最深一层 ⇒ 先 **409 点名闭包**，不是先 422 说深度。

    台账 8.2 那句「深度上界排在判活之前因为它不必读库」在这里为假，本发是它的偿还：
    深度**要**读父节点，所以次序仍是「判活/取 level → 深度」。翻过来的下场是把一行库里坏了
    的数据报成「你请求的形状不对」——客户端会重发同一发并永远撞在同一处（口径二的同一条判据）。
    """
    world = rs.make_world(tmp_path)
    broken = rs.make_department_row(
        world, "缺自反行的深部门", level=DEPARTMENT_MAX_DEPTH, with_closure=False
    )

    with pytest.raises(ConflictError) as raised:
        _create(world, operator_id=world.admin_id, name="子", parent_id=broken)

    assert raised.value.detail["reason"] == "closure_self_row_missing"


def test_the_role_gate_still_speaks_before_the_depth_cap(tmp_path: Path) -> None:
    """非管理员拿一个够深的父仍得 **403**，不是 422。

    这条钉的是「闸串的第一句没被深度插队」：放行集之外的人连「这条链有多深」都不该知道
    （与 `test_a_non_admin_cannot_create_a_department` 同族，但那里用的是可达的父，
    用的是深度父才有牙——把深度判定挪到角色闸之前，只有这一发红）。
    """
    world = rs.make_world(tmp_path)
    deepest = _chain_to_level(world, level=DEPARTMENT_MAX_DEPTH)

    with pytest.raises(PermissionDeniedError):
        _create(world, operator_id=world.member_id, name="子", parent_id=deepest)


def test_a_top_level_department_never_hits_the_cap(tmp_path: Path) -> None:
    """顶级部门不吃上界：`parent_id is None` 时深度判据根本不参与。

    这一发同时是 bootstrap 的对照——`seed.py` 自己写根而不走 `create_department`，
    所以「M-2 挡住引导」只在**判定面**成立（两条通路的形状一样），在**动作面**不成立。
    """
    world = rs.make_world(tmp_path)
    deepest = _chain_to_level(world, level=DEPARTMENT_MAX_DEPTH)

    change = _create(world, operator_id=world.admin_id, name="另一棵树")

    assert change.result.value == "created"
    assert change.level == 1
    assert change.parent_id is None
    assert deepest != change.department_id


def test_the_depth_cap_is_a_service_constant_and_not_a_request_field() -> None:
    """常量住在服务层并被包 re-export，而 `api/roster.py` **一处都不提它**。

    与 `MEMBERSHIP_MAX` 在 HTTP 面 `Body(max_length=…)` 那一支**不同形**，而差别必须钉住：
    归属条数是客户端交上来的数，所以两侧都要夹；深度是**推出来的**（父的 `level + 1`），
    请求里没有那一格，在 `Body` 上写一份等于凭空造一个可交字段。
    正对照与反对照同批跑：只断「没有 `DEPARTMENT_MAX_DEPTH`」的 AST 扫，
    在扫描器根本不认识任何标识符时同样绿——所以先断 `MEMBERSHIP_MAX` 确实在场。
    """
    api_source = (_SRC_ROOT / "api" / "roster.py").read_text(encoding="utf-8")
    tree = ast.parse(api_source)
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in node.names
    }
    attributes = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    touched = names | imported | attributes

    assert "MEMBERSHIP_MAX" in touched
    assert "DEPARTMENT_MAX_DEPTH" not in touched
    # 常量不只**定义**在服务层，它被 `create_department` 的函数体读到——否则上面那两半
    # 只证了「入口层没用它」，没证「写侧真在判它」（一个定义了却没人用的常量同样过前两断）。
    dept_tree = ast.parse(_DEPT_SOURCE.read_text(encoding="utf-8"))
    body_names = {
        node.id
        for fn in ast.walk(dept_tree)
        if isinstance(fn, ast.FunctionDef) and fn.name == "create_department"
        for node in ast.walk(fn)
        if isinstance(node, ast.Name)
    }
    assert "DEPARTMENT_MAX_DEPTH" in body_names
    # 字面值钉一次：台账与 `rules/acl.md` 都按 32 写，改了数要连文档一起改。
    assert DEPARTMENT_MAX_DEPTH == 32


# ---------------------------------------------------------------------- 建：谁能建


@pytest.mark.parametrize("role_holder", ["member_id", "auditor_id", "dept_admin_id"])
def test_the_three_non_admin_roles_cannot_write_the_tree(
    tmp_path: Path, role_holder: str
) -> None:
    """名册闸的放行集是 `_ADMIN_ROLES` 那两档，其余三档一律 403。

    `dept_admin` 单独看这一发：它的语义是「只管本部门那份」，放行它等于把部门管理员升成
    全局管理员，而**放行时看不出、只有越权事后才看得见**。
    """
    world = rs.make_world(tmp_path)

    with pytest.raises(PermissionDeniedError):
        _create(world, operator_id=getattr(world, role_holder), name="不该建出来的")


def test_both_admin_roles_can_write_the_tree(tmp_path: Path) -> None:
    """`super_admin` 与 `kb_admin` 是放行集的全部两档，**两档都要种**。

    与上面三枚合成起来才是「放行集恰好是这两档」：只测拒止侧会放过
    「有人把 `kb_admin` 从集合里摘掉」——那看起来像在收紧权限。
    """
    world = rs.make_world(tmp_path)

    for operator_id in (world.admin_id, world.super_id):
        change = _create(world, operator_id=operator_id, name=f"放行{operator_id}")
        assert change.result.value == "created"


def test_a_foreign_admin_cannot_write_this_tenants_tree(tmp_path: Path) -> None:
    """另一租户的 `kb_admin` 在本租户眼里没有行 ⇒ 403（同一句话术）。

    与「本租户的 member」不同形：那人是员工但不够格，那人是够格的人但不在这儿。
    合成一句是对的（不可枚举），**分开种也是对的**——少任何一枚，
    「谓词漏 `tenant_id`」与「放行集漏 `kb_admin`」就各自能活下来。
    """
    world = rs.make_world(tmp_path)

    with pytest.raises(PermissionDeniedError) as raised:
        _create(world, operator_id=world.foreign_admin_id, name="外来的")

    assert str(raised.value) == _NOT_ROSTER_ADMIN_MESSAGE


def test_the_role_gate_speaks_before_any_department_row(tmp_path: Path) -> None:
    """闸排在任何部门读之前：非管理员拿一个不存在的父，得到 **403 而不是 422**。

    这条顺序是本模块唯一一处「响应码泄漏存在性」的防线。判据按**语句清单**钉：
    只看异常的话，「先查部门再判角色」与「先判角色再查部门」给得出同样的下场。
    """
    world = rs.make_world(tmp_path)
    with world.session() as session, sql_trace_support.traced(session) as captured:
        with pytest.raises(PermissionDeniedError):
            create_department(
                session,
                tenant_id=world.tenant_id,
                operator_id=world.member_id,
                name="任意",
                parent_id=999_999,
            )
        tables = _tables_read(captured)

    assert "department" not in tables
    assert "user" in tables


# ---------------------------------------------------------------------- 建：sort_order


def test_sort_order_defaults_to_zero_and_the_bound_is_the_column_type(tmp_path: Path) -> None:
    """`sort_order` 的默认与区间。上界取 **32 位**而不是 64 位（模块常量注释）。

    两枚边界各发一次：`2**31 - 1` 放行、`2**31` 拒。放行侧证明这不是「随手写了个 100」，
    拒止侧证明真挡在写之前——MySQL 的 `INT` 越界是 1264（我方 500），SQLite 是静默存下再回绕。
    """
    world = rs.make_world(tmp_path)
    default = _create(world, operator_id=world.admin_id, name="默认序")

    assert default.result.value == "created"
    edge = _create(world, operator_id=world.admin_id, name="边界内", sort_order=2**31 - 1)
    assert edge.result.value == "created"
    with pytest.raises(ValidationError):
        _create(world, operator_id=world.admin_id, name="边界外", sort_order=2**31)


def test_a_bool_sort_order_is_rejected(tmp_path: Path) -> None:
    """`sort_order=True` 不是「1」。`isinstance(True, int)` 为真，所以判据必须显式排除布尔。

    这一族在本仓已有三处先例：`list_departments` 的 `page_size` 与 `after_id`，
    以及 `guards.positive_id` 本体。每加一枚整数入参就要重做一次——
    漏一次的形状是「JSON 里的 true 变成了一个排序位」。
    """
    world = rs.make_world(tmp_path)

    with pytest.raises(ValidationError):
        _create(world, operator_id=world.admin_id, name="布尔序", sort_order=True)


# ---------------------------------------------------------------------- 列


def test_the_list_orders_by_id_and_pages_without_gaps_or_overlap(tmp_path: Path) -> None:
    """整表翻页：拼起来恰好等于全表，**不重不漏**。

    游标分页的经典坏法是「排序键与游标键不同列」，`page_size=1` 最容易暴露它，
    所以这里刻意取 1 而不是 20。第二件被这一发挡住的是 `has_more` 的差一：
    多取一行法若写成 `limit(page_size)`，最后一页会 `has_more=True` 而 items 为空，
    翻页的客户端会一直转圈。
    """
    world = rs.make_world(tmp_path)
    created = [
        _create(world, operator_id=world.admin_id, name=f"部门{index:02d}").department_id
        for index in range(7)
    ]
    expected = sorted([*created, world.root_dept_id, world.child_dept_id, world.other_dept_id])

    seen: list[int] = []
    after_id: int | None = None
    pages = 0
    for _ in range(len(expected) + 2):  # 循环上界本身就是断言：真翻页翻不出这个圈
        pages += 1
        with world.session() as session:
            page = list_departments(
                session, tenant_id=world.tenant_id, page_size=1, after_id=after_id
            )
        if not page.items:
            assert page.has_more is False
            break
        assert len(page.items) == 1
        seen.append(page.items[0].department_id)
        after_id = page.next_after_id

    assert seen == expected
    assert after_id == expected[-1]
    assert pages == len(expected) + 1  # 多出来的那一页是「空且 has_more=False」


def test_the_last_full_page_reports_has_more_false(tmp_path: Path) -> None:
    """`page_size` 恰好等于总数 ⇒ `has_more=False`，而 `next_after_id` 仍回最后一格。

    差一在这一发上是两种坏法：`limit(page_size)` 会让「正好一页」谎报 `has_more=True`；
    把 `next_after_id` 一并置 None 会让客户端以为到底了却又少一行。
    """
    world = rs.make_world(tmp_path)
    total = _department_count(world)

    with world.session() as session:
        page = list_departments(session, tenant_id=world.tenant_id, page_size=total)

    assert len(page.items) == total
    assert page.has_more is False
    assert page.next_after_id == page.items[-1].department_id


def test_a_zero_page_size_is_refused_because_it_would_stall_the_cursor(
    tmp_path: Path,
) -> None:
    """`page_size < 1` 必须是错而不是「空页」。

    放行 0 的下场不是报错而是**游标停住**：`limit(1)` 取到一行、`items` 裁成空、
    `has_more=True`、`next_after_id=None`——客户端翻不动，也收不到任何异常（模块 docstring）。
    抛的是裸 `ValueError` 而不是 422，因为它是我方装配错（规矩 21）：
    `page_size` 不来自客户端，端点那一层自己收窄（见 `tests/test_api_roster.py`）。
    """
    world = rs.make_world(tmp_path)

    for bad in (0, -1, True, "5", None):
        with world.session() as session, pytest.raises(ValueError):
            list_departments(
                session, tenant_id=world.tenant_id, page_size=bad  # type: ignore[arg-type]
            )


def test_a_non_integer_cursor_is_refused_but_a_negative_one_is_not(tmp_path: Path) -> None:
    """`after_id=-1` 照发（等价于首页），`after_id="7"` 抛错。

    这一对不对称是判定：下溢的整数**不会**让任何一行漏掉，而字符串游标是我方装配 bug
    （`docs/api.md` 承诺的是整数游标，客户端拿到它再传回来）。
    上溢那一格另有一处：`BIGINT_SIGNED_MAX` 之上夹进取，
    否则 SQLite 在绑定期抛 `OverflowError` ⇒ 500（与 `positive_id` 那条实测同族）。
    """
    world = rs.make_world(tmp_path)
    with world.session() as session:
        from_negative = list_departments(
            session, tenant_id=world.tenant_id, page_size=50, after_id=-1
        )
        from_none = list_departments(session, tenant_id=world.tenant_id, page_size=50)
        from_overflow = list_departments(
            session, tenant_id=world.tenant_id, page_size=50, after_id=2**63
        )

    assert [item.department_id for item in from_negative.items] == [
        item.department_id for item in from_none.items
    ]
    assert from_overflow.items == ()
    assert from_overflow.has_more is False

    with world.session() as session, pytest.raises(ValueError):
        list_departments(
            session, tenant_id=world.tenant_id, page_size=5, after_id="7"  # type: ignore[arg-type]
        )


def test_a_soft_deleted_department_leaves_the_list(tmp_path: Path) -> None:
    """软删的部门不列。**只断列表，不断闭包**——墓碑的闭包行今天没有任何通路会清它。

    「删除一个部门是否级联子树」属独立一格（口径四），所以这里同时登记一件事：
    本用例之后库里仍留着那个部门的闭包行，那是**已知形状**而不是漏检。
    """
    world = rs.make_world(tmp_path)
    before = _department_count(world)
    _soft_delete(world, world.other_dept_id)

    with world.session() as session:
        page = list_departments(session, tenant_id=world.tenant_id, page_size=50)
        # 那张表没有自增主键（`(ancestor_id, descendant_id)` 是复合键），所以数行得挑一列。
        live_closure = session.execute(
            select(DepartmentClosure.ancestor_id).where(
                DepartmentClosure.descendant_id == world.other_dept_id
            )
        ).all()

    assert _department_count(world) == before - 1
    assert world.other_dept_id not in [item.department_id for item in page.items]
    assert len(live_closure) == 1


def test_the_read_side_takes_no_operator_argument_at_all(tmp_path: Path) -> None:
    """读端不设角色闸（口径一），而且这件事**结构上成立**：签名里没有操作人那一格。

    行为用例证不了「没有闸」——那需要一个不存在的调用点。按签名钉，
    于是任何一次「顺手加一道闸」都要先改签名，而改签名会连带改端点与文档两处。
    这条口径是用户裁的：读端可见性 = 租户边界，部门树是企业内部的公开面。
    代价点名而不是掩盖：任何登录用户都能列出全组织的形状。
    """
    world = rs.make_world(tmp_path)

    assert "operator_id" not in inspect.signature(list_departments).parameters
    assert "operator_id" not in inspect.signature(require_live_departments).parameters

    with world.session() as session:
        page = list_departments(session, tenant_id=world.tenant_id, page_size=50)
    assert {item.department_id for item in page.items} >= {
        world.root_dept_id,
        world.child_dept_id,
        world.other_dept_id,
    }


def test_the_list_stays_inside_the_tenant(tmp_path: Path) -> None:
    """别的租户建了三个部门，本租户的列表一格不多（规矩 14 的读侧那一半）。"""
    world = rs.make_world(tmp_path)
    own = _department_count(world)
    for index in range(3):
        rs.make_department_row(world, f"别家{index}", tenant_id=world.other_tenant_id)

    with world.session() as session:
        page = list_departments(session, tenant_id=world.tenant_id, page_size=50)
        foreign = list_departments(session, tenant_id=world.other_tenant_id, page_size=50)

    assert len(page.items) == own
    assert len(foreign.items) == 3
    assert not {item.department_id for item in page.items} & {
        item.department_id for item in foreign.items
    }


def test_a_list_row_carries_coordinates_and_names_only(tmp_path: Path) -> None:
    """一行给五格，**不给祖先名串也不给「本部门几人」**。

    `DepartmentEntry` 的字段表是对外契约的一部分（`docs/api.md` 的字段表按运行时键集对拍）。
    加字段的人应当先读那段 docstring，这一发保证他不会在没人改文档的情况下把字段加进去。
    """
    world = rs.make_world(tmp_path)

    with world.session() as session:
        page = list_departments(session, tenant_id=world.tenant_id, page_size=50)

    row = next(item for item in page.items if item.department_id == world.child_dept_id)
    assert row.parent_id == world.root_dept_id
    assert row.level == 2
    assert row.name == "内核组"
    assert {field.name for field in dataclasses.fields(row)} == {
        "department_id",
        "parent_id",
        "name",
        "level",
        "sort_order",
    }


# ---------------------------------------------------------------------- 判活（供另两模块用）


def test_no_departments_means_no_query(tmp_path: Path) -> None:
    """空集合直接返回，**不发 `IN ()`**（`require_live_departments` 的 docstring）。

    这一发挡的是两种具体坏法：`IN ()` 在 SQLAlchemy 里展开成 `1 != 1`（语义对但白跑一次），
    以及有人把它「顺手改成 `NOT IN ()`」——后者在 MySQL 上永真，会把清空判成全部通过。
    """
    world = rs.make_world(tmp_path)
    with world.session() as session, sql_trace_support.traced(session) as captured:
        assert require_live_departments(session, tenant_id=world.tenant_id, department_ids=()) == ()
        selects = [sql for sql, _ in captured if sql.lstrip().upper().startswith("SELECT")]

    assert selects == []


def test_duplicates_are_collapsed_and_the_order_is_canonical(tmp_path: Path) -> None:
    """返回的是**去重升序**元组。

    去重不是便利：`memberships._apply_edges` 逐条 savepoint 插入，
    不去重就会对同一个部门插两次（第二次撞 1062 被吞掉，白付一次往返）。
    """
    world = rs.make_world(tmp_path)

    with world.session() as session:
        checked = require_live_departments(
            session,
            tenant_id=world.tenant_id,
            department_ids=(world.other_dept_id, world.root_dept_id, world.other_dept_id),
        )

    assert checked == (world.root_dept_id, world.other_dept_id)


def test_a_broken_child_is_named_by_its_smallest_id(tmp_path: Path) -> None:
    """一批里两个坏部门 ⇒ 报**最小的那个 id**（`_live_levels` 的 docstring）。

    「报最小的」而不是「报第一个遇到的」：后者取决于行的返回次序，会让同一发请求
    在不同引擎上指向不同的部门。断法是给两个都缺自反行的部门，看点名的是不是小的那个。
    """
    world = rs.make_world(tmp_path)
    low = rs.make_department_row(world, "坏甲", with_closure=False)
    high = rs.make_department_row(world, "坏乙", with_closure=False)
    assert low < high  # 入参故意给 (high, low)：种子的次序本身就是这一发的一部分

    with world.session() as session, pytest.raises(ConflictError) as raised:
        require_live_departments(
            session,
            tenant_id=world.tenant_id,
            department_ids=(high, low),
            field_name="department_ids",
        )

    assert raised.value.detail["department_id"] == low
    assert raised.value.detail["field"] == "department_ids"


def test_the_field_name_reaches_the_message(tmp_path: Path) -> None:
    """`field_name` 进 422 的话术，且报的是**最小的那个缺失 id**。

    这一枚参数的唯一存在理由是「让报错说出是哪一格填错了」。传 `department_ids`
    而报错说 `department_id` 时，界面上那个多选框的红线会画到别处——所以两侧都断字面值。
    """
    world = rs.make_world(tmp_path)

    with world.session() as session, pytest.raises(ValidationError) as raised:
        require_live_departments(
            session,
            tenant_id=world.tenant_id,
            department_ids=(world.root_dept_id, 4242, 8484),
            field_name="primary_dept_id",
        )

    assert "primary_dept_id" in str(raised.value)
    assert "4242" in str(raised.value)
    assert "8484" not in str(raised.value)


def test_a_bool_inside_the_batch_is_rejected(tmp_path: Path) -> None:
    """批里混进 `True` ⇒ 422。

    与 `positive_id` 那条布尔判据同族：`tenant_id=True` 会被安静当成租户 1，
    部门 id 这一侧的下场是「把人挂进 id 为 1 的部门」——同样是静默写错行而不是报错。
    """
    world = rs.make_world(tmp_path)

    with world.session() as session, pytest.raises(ValidationError):
        require_live_departments(
            session,
            tenant_id=world.tenant_id,
            department_ids=(world.root_dept_id, True),  # type: ignore[list-item]
            field_name="department_ids",
        )


# ---------------------------------------------------------------------- 写法闸（AST）


def test_the_module_writes_no_commit_and_takes_no_row_lock() -> None:
    """本模块**零 `commit`、零 `rollback`、零 `with_for_update`**。

    锁那一半按源码守而不是按行为守：`tests/test_api_jobs.py` 量过「在只读路径上加一句
    `.with_for_update()`，26 条用例全绿」——SQLite 方言在编译期把 `FOR UPDATE` 整段丢掉。
    而这里「不锁」还是判定（`_find_sibling` 的 docstring：函数包裹让 MySQL 走不上索引，
    锁定读会锁住整张部门表），判定只能用源码钉。
    """
    tree = ast.parse(_DEPT_SOURCE.read_text(encoding="utf-8"))

    calls = {
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }
    for forbidden in ("commit", "rollback", "with_for_update"):
        assert forbidden not in calls


def test_the_module_never_touches_the_job_layer() -> None:
    """名册写端**一个作业都不派**（口径一），且这条要按源码钉而不是按「没看到作业行」钉。

    行为用例证不了这件事的反面：真排了一条作业，建部门照样返回 200，
    只是 `ingest_job` 里多一行没人领的东西。AST 这一侧看不到 import 就看不到调用，
    所以四个面一起扫：符号名（import / 属性 / 裸名）与模块前缀。
    """
    tree = ast.parse(_DEPT_SOURCE.read_text(encoding="utf-8"))

    forbidden = {"dispatch_acl_change", "JobKind", "enqueue"}
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in node.names
    }
    attributes = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    # `workers/` 这一族**只允许 `checks.py`**：那是纯判据（`require_positive_id`），
    # 与派发、领取、结算没有任何关系。整目录一刀切会把这枚合法 import 一起拦掉，
    # 而写「合法的那一枚点名放行」才是这条闸真正说的话。
    worker_modules = {
        node.module or ""
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        and (node.module or "").startswith("kb.workers")
    }

    assert not forbidden & imported
    assert not forbidden & attributes
    assert not forbidden & names
    assert worker_modules <= {"kb.workers.checks"}


# ---------------------------------------------------------------------- 量具


def _chain_to_level(world: rs.World, *, level: int) -> int:
    """沿被测路径把链从 `world.root_dept_id`（第 1 层）建到指定层，回最深那一格的 id。

    走的是 `create_department` 而不是夹具：深度上界判的是写侧维护的 `level`，
    用夹具种一棵「生产建不出来的深树」会让上界那条用例证明一件没发生的事
    （同 `_write_closure` docstring 那句「两处一起改才不会漂」的反面）。
    逐层断 `change.level == depth` 是要把「层数」钉在**建的那一发**上，
    而不是等最后一步去数库——那数已经不在被测通路上。
    """
    parent_id = world.root_dept_id
    for depth in range(2, level + 1):
        change = _create(
            world, operator_id=world.admin_id, name=f"第{depth}层", parent_id=parent_id
        )
        assert change.level == depth
        parent_id = change.department_id
    return parent_id


def _shape_by_name(
    world: rs.World, *, tenant_id: int, names: Sequence[str]
) -> dict[str, frozenset[tuple[str, int]]]:
    """把一批部门的闭包行按**名字**重写成结构，用于跨租户的同构对拍。"""
    with world.session() as session:
        labels = session.execute(
            select(Department.name, Department.id).where(
                Department.tenant_id == tenant_id, Department.name.in_(list(names))
            )
        ).all()
        rows = session.execute(
            select(
                DepartmentClosure.descendant_id,
                DepartmentClosure.ancestor_id,
                DepartmentClosure.depth,
            ).where(DepartmentClosure.tenant_id == tenant_id)
        ).all()
    wanted = {int(dept_id): str(name) for name, dept_id in labels}
    shape: dict[str, set[tuple[str, int]]] = {name: set() for name in names}
    for descendant, ancestor, depth in rows:
        if int(descendant) not in wanted:
            continue
        shape[wanted[int(descendant)]].add((wanted[int(ancestor)], int(depth)))
    return {name: frozenset(pairs) for name, pairs in shape.items()}


def _tables_read(captured: list[tuple[str, Any]]) -> set[str]:
    """从语句清单里抽出出现过的表名（粗粒度，够判「碰没碰部门表」）。

    表名清单**按长名在前**排：`department_closure` 含子串 `department`，
    若先匹配短名，「只读了闭包表」会被读成「读了部门表」。
    """
    tables: set[str] = set()
    for sql, _ in captured:
        lowered = sql.lower()
        for table in ("department_closure", "department", "user"):
            if table in lowered:
                tables.add(table)
    return tables


def _department_count(world: rs.World) -> int:
    with world.session() as session:
        return len(
            session.execute(
                select(Department.id).where(
                    Department.tenant_id == world.tenant_id,
                    Department.deleted_at.is_(None),
                )
            ).all()
        )


def test_the_shape_reader_itself_returns_rows(tmp_path: Path) -> None:
    """量具自守：`_shape_by_name` 读得到东西，并且认得「根只有自反行」这个基准形状。

    存在的理由是上面那条同构断言**能以两个空字典通过**。若这个量具把祖先与后代读反、
    或者谓词漏了租户，同构那条就会安静地绿。所以这里用最小组合钉它自己的读数。
    """
    world = rs.make_world(tmp_path)

    shape = _shape_by_name(world, tenant_id=world.tenant_id, names=("研发中心", "内核组", "财务部"))

    assert shape["研发中心"] == frozenset({("研发中心", 0)})
    assert shape["内核组"] == frozenset({("内核组", 0), ("研发中心", 1)})
    assert shape["财务部"] == frozenset({("财务部", 0)})
