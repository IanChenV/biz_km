"""用户主档的写侧与读侧：建号带口令、PUT 全量替换四格、停权同批撤票。

**证明范围**：SQLite 文件库 + 直调服务层，不起 `TestClient`。请求体形状（必填、边界、
渲染）在 `tests/test_api_roster.py`；本文件证的是「账面上落成了什么」。

七族断言各挡一种具体的假绿：

1. **回执是库里那一行，不是请求回显**。`username` 入库前被归一化（口径三）、`left_at`
   由 `status` 推导（口径四）——回显请求值时调用方以为账上躺着 `Alice`，而下次重放
   会判成「改了」再写一遍。所以每族写用例都拿 `world.user_row()` 对拍一次字面值。
2. **撤销只看写完的状态，不看 `changed`**（口径五）。`unchanged` 那一支也撤——这是
   2026-12-16 裁定的后半句，而它在「什么都没改」的分支上最容易漏，于是单独一发把
   现役票种上再重放 PUT，断票当场没了。
3. **两枚脏枚举的读者方向相反**（口径一）。脏 `role` 走比较那一侧是 fail-**closed**
   （认不出就算「要过闸」），脏值走回显那一侧是原样吐出。两条各钉一次，因为它们各自
   都能被「顺手改成另一个方向」而全绿。回显那一侧今天有**两枚读者**（列表 `list_users`
   与步 A-4 的 `read_actor_facts`），两枚各钉一次——它们住在不同函数里，改一处不会让另一处红。
4. **守卫次序按不可枚举性钉**。被拒的那一发必须**零写入**，且非管理员拿到的是 403
   而不是「这一格填错了」的 422——后者等于让越权者免费探测字段规则。
6. **数的是现役而不是在册**（2026-12-17 步 D' 接住交付前复核移交的那一格）。停掉最后一枚
   能登的超管之后谁也升不回来，所以「还有没有别人」必须成对钉：唯一时拒、第二枚在场时放行,
   而**第二枚若已停权 / 状态脏 / 带墓碑都不算数**——只断拒的那一侧会放过「把闸写成
   `role == super` 一律不许停」那种砍掉交接通路的写法。
7. **三件事只能按源码守**：零 commit（规矩 5）、`with_for_update` 只许出现在**点名的两处**
   （SQLite 上 `FOR UPDATE` 是编译期 no-op，行为用例证不出「有没有取锁」；原先那句
   「恰好一处」在 2026-12-17 步 D' 之后按名字钉，改判据的理由写在那一发用例的 docstring 里）、
   `update` 语句不碰 `username` / `password_hash`（口径六：那是射程边界，不是漏写）。
   **同一条闸因此兼任 `read_actor_facts` 的「不取锁」锚**：那枚集合按名字相等说话，
   2026-12-17 步 A-4 加的第三处角色读（回显读，`whoami` 用）不在里面，把它「顺手统一」成锁定读
   当场红——取向相反的理由在 `users.py` 口径九，不在这里重述。
"""

from __future__ import annotations

import ast
import dataclasses
import inspect
import re
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

import roster_support as rs
import sql_trace_support
from kb.core.credentials import (
    PASSWORD_MAX_CHARS,
    PASSWORD_MIN_CHARS,
    verify_password,
)
from kb.core.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)
from kb.db.models import Department, DepartmentMembership, User
from kb.db.models.auth import REVOKE_DEPARTED, REVOKE_DISABLED
from kb.db.models.enums import UserRole, UserStatus
from kb.db.models.identity import DISPLAY_NAME_MAX_LENGTH, USERNAME_MAX_LENGTH
from kb.services.acl.guards import _NOT_ROLE_ADMIN_MESSAGE, _NOT_ROSTER_ADMIN_MESSAGE
from kb.services.auth.sessions import issue_session
from kb.services.roster import (
    ActorFacts,
    UserChange,
    UserEntry,
    UserResult,
    create_user,
    list_users,
    read_actor_facts,
    resolve_user,
    update_user,
)
from kb.services.roster import users as users_module

_SRC_ROOT = Path(__file__).resolve().parents[1] / "src" / "kb"
_USERS_SOURCE = _SRC_ROOT / "services" / "roster" / "users.py"

#: 建号用的口令。**长度判据在 `core/credentials.password_length_issue`，本文件不复制数字**
#: （那枚函数的 docstring 说「全仓只有那一处」——测试里写死 12 就是第二处）。
_PASSWORD = "strawberry-fields-42"
#: 比 `PASSWORD_MIN_CHARS` 短一格的口令，专门喂给拒止那一发。长度在模块加载期核对，
#: 于是「那枚常量变了」红在 import 而不是红在一发看不懂的断言上。
_SHORT_PASSWORD = "01234567890"
assert len(_SHORT_PASSWORD) == PASSWORD_MIN_CHARS - 1
#: 墓碑与「过去的时刻」。唯一真值住在 `roster_support`（部门与用户两侧都要造墓碑），
#: 这里是别名。纪律：**只做输入，不做断言的右值**——裸 SQL 写进去的时间在两方言上回吐
#: 形状不同（SQLite 原样串、MySQL 经 `DATETIME(6)`），拿它比字符串就是测方言而不是测行为。
#: 要证「没被改动」用改档前后两读对照，判据在
#: `test_suspending_does_not_touch_the_departure_column`。
_TOMBSTONE_MOMENT = rs.TOMBSTONE_MOMENT
_STRAYED_MOMENT = "2026-01-02 03:04:05"


# ---------------------------------------------------------------------- 量具


def _create(
    world: rs.World,
    *,
    operator_id: int,
    username: str,
    password: str = _PASSWORD,
    **kwargs: Any,
) -> Any:
    """建一个号并提交。测试自己 commit 的理由见 `roster_support.World.session` 的 docstring。

    `password` 是**具名**形参而不是塞进 `**kwargs`：口令族用例要换口令，
    走 kwargs 会撞「got multiple values for keyword argument」——那红话读起来像我传错了
    被测函数，其实是我传错了量具。
    """
    with world.session() as session:
        change = create_user(
            session,
            tenant_id=world.tenant_id,
            operator_id=operator_id,
            username=username,
            password=password,
            **kwargs,
        )
        session.commit()
    return change


def _update(
    world: rs.World, *, operator_id: int, user_id: int, **kwargs: Any
) -> Any:
    with world.session() as session:
        change = update_user(
            session,
            tenant_id=world.tenant_id,
            operator_id=operator_id,
            user_id=user_id,
            **kwargs,
        )
        session.commit()
    return change


def _as_put(world: rs.World, user_id: int) -> dict[str, Any]:
    """把账面现值拼成一次 PUT 的四格。

    `update_user` 是 PUT 全量替换（口径二），四个参数**全部必填**，所以每一发改一格的用例
    都得先读出另外三格。这里刻意读库而不是记内存值——那同时钉住「回执与库一致」，
    且脏枚举用户走这条拼法会撞 422，那一族因此是这条 helper 的副产品（见下面那发用例）。
    """
    _username, display_name, role, status, _left_at = world.user_row(user_id)
    return {
        "display_name": display_name,
        "role": role,
        "status": status,
        "primary_dept_id": world.primary_dept(user_id),
    }


def _seed_user(world: rs.World, username: str, **cols: Any) -> int:
    """不经被测路径种一个账号，返回 id。

    **走裸 ORM 不是绕开判定**：`user.password_hash` 可空是 B' 的判定（库里已有 user 行、
    D' 之前没有建号通路，「有账号无凭据」是合法中间态），所以这一行是真库里存在过的形状。
    反过来，建号用例一律走 `create_user`——那才是被测对象。
    这里也不付 scrypt 的 74ms：读端用例需要的是「库里有几个人」，不是「口令能不能验」。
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


def _issue_tickets(world: rs.World, user_id: int, *, count: int) -> list[str]:
    """给一个人落几张现役票，返回明文 token（用例不读它，只保证行存在）。"""
    tokens: list[str] = []
    with world.session() as session:
        for _ in range(count):
            issued = issue_session(
                session, tenant_id=world.tenant_id, user_id=user_id, ttl_seconds=3600
            )
            tokens.append(issued.raw_token)
        session.commit()
    return tokens


def _raw_update(world: rs.World, user_id: int, **cols: Any) -> None:
    """直接写 `user` 的若干列。存在的理由是**造被测路径造不出的形状**：
    `left_at` 只能由 `status` 推导（口径四），于是「`active` + `left_at` 非空」那一行
    只能从 SQL 侧种；墓碑同理（本步没有删除通路）。
    """
    assignments = ", ".join(f"{column} = :{column}" for column in cols)
    with world.session() as session:
        session.execute(
            text(f"UPDATE user SET {assignments} WHERE id = :id"),
            {**cols, "id": user_id},
        )
        session.commit()


def _seed_user_ids(world: rs.World) -> list[int]:
    """夹具种在**本租户**的 id 全集（`foreign_admin_id` 不在里面）。

    翻页一族按「整表遍历后集合相等」说话，期望集因此必须含夹具自带的行。这里列**具名**
    而不是现查库：查库拿到的正好是被测读端算出来的那一集，用它当期望等于自证。
    """
    return [
        world.super_id,
        world.admin_id,
        world.member_id,
        world.auditor_id,
        world.dept_admin_id,
        world.poisoned_user_id,
        world.poisoned_status_user_id,
    ]


def _password_hash_of(world: rs.World, user_id: int) -> str | None:
    with world.session() as session:
        return session.execute(
            text("SELECT password_hash FROM user WHERE id = :id"), {"id": user_id}
        ).scalar_one_or_none()


def _user_count(world: rs.World) -> int:
    """`user` 表的行数。用于「零写入」的第二个方向：语句清单之外，行也不许多出来。

    裸 SQL 而不是 `select(func.count())`：这一格读的是**只有一列的计数**，
    不碰任何枚举列，所以不必走 ORM 的结果处理器（与 `world.user_row` 必须 `cast`
    是同一族判断的两侧——那里读枚举，这里不读）。
    """
    with world.session() as session:
        return int(
            session.execute(text("SELECT COUNT(id) FROM user")).scalar_one()
        )


def _raw_column(world: rs.World, user_id: int, column: str) -> Any:
    """按 id 取 `user` 的**单列原样值**，绕过结果处理器。

    存在的理由：脏值种子的「确实躺在库里」这条前提不能由窄读来证——窄读带 `cast`，
    它返回原样值既可能是「库里就是原样」也可能是「处理器放过了它」，两种成因在这里同形。
    只走裸 SQL 才读到的是列里那串字节。列名走白名单，不接受任意输入。
    """
    if column not in {"role", "status"}:
        raise AssertionError(f"量具白名单里没有列 {column!r}")
    with world.session() as session:
        return session.execute(
            text(f"SELECT {column} FROM user WHERE id = :id"), {"id": user_id}
        ).scalar_one()


# ---------------------------------------------------------------------- 建号：落库形状


def test_a_new_account_lands_as_active_member_with_a_verifiable_hash(tmp_path: Path) -> None:
    """建号一次，四个默认各自钉住：`role=member`、`status=active`、`left_at=None`、散列可验。

    这四格是后面所有用例的基线，所以在这里一次钉死。散列那一格走真 `verify_password`：
    「写进去了一个字符串」不等于「写进去的是这串口令的散列」——把 `_PASSWORD` 直接落库
    也满足前者，而那正是本发用例要挡的那一种。
    """
    world = rs.make_world(tmp_path)

    change = _create(world, operator_id=world.admin_id, username="carol")

    assert change.result is UserResult.CREATED
    assert change.role == "member"
    assert change.status == "active"
    assert change.sessions_still_active is None
    stored = world.user_row(change.user_id)
    assert stored[0] == "carol"
    assert stored[2] == "member"
    assert stored[3] == "active"
    assert stored[4] is None
    digest = _password_hash_of(world, change.user_id)
    assert digest is not None and digest != _PASSWORD
    assert verify_password(_PASSWORD, digest)


def test_the_default_role_is_also_the_baseline_the_second_gate_reads() -> None:
    """`create_user` 的 `role` 默认值**就是** `_DEFAULT_ROLE` 那个对象。

    口径一那句「判据是 `role != member` 而不是「请求里出现了这一格」」的前提是基准线固定。
    默认值若可配（或由调用方传 `None` 再在函数里兜），绕开角色闸就变成「把默认档改成一档
    需要权限的」。所以断的是**同一个枚举成员**，不是「等于 member」——后者放过了
    「默认值与闸里的基准线是两份常量」这种日后一定会分叉的写法。
    """
    default = inspect.signature(create_user).parameters["role"].default

    assert default is users_module._DEFAULT_ROLE
    assert default is UserRole.MEMBER


def test_creating_someone_above_the_default_role_needs_a_super_admin(tmp_path: Path) -> None:
    """`kb_admin` 建一个 `super_admin` ⇒ 403，且**一个字节都没写**。

    这一发挡的形状不是报错而是「多了一个谁也管不了的人」：`require_role_admin` 的放行集
    只有 `super_admin`，而建号若不过这道闸，`kb_admin` 就经「先建后不改」绕开了第四枚闸。
    零写入按语句清单钉——只断状态码会放过「先插再拒」。
    """
    world = rs.make_world(tmp_path)
    before = _user_count(world)

    with world.session() as session, sql_trace_support.traced(session) as captured:
        with pytest.raises(PermissionDeniedError) as raised:
            create_user(
                session,
                tenant_id=world.tenant_id,
                operator_id=world.admin_id,
                username="backup",
                password=_PASSWORD,
                role=UserRole.SUPER_ADMIN,
            )
        writes = sql_trace_support.writes(captured)

    assert str(raised.value) == _NOT_ROLE_ADMIN_MESSAGE
    assert raised.value.detail["gate"] == "role_admin"
    assert writes == []
    assert _user_count(world) == before


def test_a_super_admin_can_create_above_the_default_role(tmp_path: Path) -> None:
    """对照组：同一发改由 `super_admin` 提交 ⇒ 成，且角色落的是提交的那一档。

    没有这一发，上一条就只是「建号会 403」——放行侧与拒止侧必须成对，否则谁都不知道自己
    把放行集写空了。
    """
    world = rs.make_world(tmp_path)

    change = _create(
        world, operator_id=world.super_id, username="secondboss", role=UserRole.KB_ADMIN
    )

    assert change.result is UserResult.CREATED
    assert change.role == "kb_admin"
    assert world.user_row(change.user_id)[2] == "kb_admin"


def test_creating_at_the_default_role_does_not_ask_the_role_gate(tmp_path: Path) -> None:
    """按**差值**说话而不是按「这一格里有 role」说话（口径一末句）。

    两档管理员各发一次不带 `role` 的建号：都成。放行集写成「出现了 role 这一格就过闸」时，
    `kb_admin` 连普通号都建不了——那是把口径二的 PUT 全量误读成建号也全量。
    """
    world = rs.make_world(tmp_path)

    by_admin = _create(world, operator_id=world.admin_id, username="plain1")
    by_super = _create(world, operator_id=world.super_id, username="plain2")

    assert by_admin.role == by_super.role == "member"


@pytest.mark.parametrize(
    ("operator", "label"),
    [("member_id", "member"), ("auditor_id", "auditor"), ("dept_admin_id", "dept_admin")],
)
def test_the_three_non_admin_roles_cannot_write_the_master_file(
    tmp_path: Path, operator: str, label: str
) -> None:
    """名册闸的放行集没有悄悄扩：三档各撞一次 403，话术与部门侧**同一句**。

    `label` 只进用例 id。三档共用的理由不同（member 无管理职能、auditor 只读审计、
    dept_admin 缺「范围判定」那一半），但对外是一句——分开报就等于报告「差哪一档」。
    """
    world = rs.make_world(tmp_path)

    with pytest.raises(PermissionDeniedError) as raised:
        _create(world, operator_id=getattr(world, operator), username="ghost")

    assert str(raised.value) == _NOT_ROSTER_ADMIN_MESSAGE
    assert label != ""  # 参数化 id 用它，别让 ruff 说这个形参没读


def test_an_admin_of_another_tenant_cannot_create_accounts_here(tmp_path: Path) -> None:
    world = rs.make_world(tmp_path)

    with pytest.raises(PermissionDeniedError) as raised:
        _create(world, operator_id=world.foreign_admin_id, username="alien2")

    assert str(raised.value) == _NOT_ROSTER_ADMIN_MESSAGE
    assert raised.value.detail["user_id"] == world.foreign_admin_id


# ---------------------------------------------------------------------- 建号：登录标识的形状


def test_the_login_name_is_stripped_and_lowered_before_it_lands(tmp_path: Path) -> None:
    """入库的是归一化之后的串，回执也是（口径三）。

    两侧空白在界面上看不出来却会让重放判定失效；大小写这一半在两个引擎上是**两种折叠**
    （真库靠 collation，SQLite 靠我们写进去的形状）。所以断的是库里那一行，不是回执。
    """
    world = rs.make_world(tmp_path)

    change = _create(world, operator_id=world.admin_id, username="  Alice.M  ")

    assert change.username == "alice.m"
    assert world.user_row(change.user_id)[0] == "alice.m"
    again = _create(world, operator_id=world.admin_id, username="ALICE.M")
    assert again.result is UserResult.ALREADY
    assert again.user_id == change.user_id


#: 登录名形状闸只有两句话术（空白 / 字符集与首字符），逐字钉死而不是断「非空」。
#: 次序也是判据的一部分：`"   "` 先去空白支而**不是**先去字符集支（`.` 那支会先放过空白）。
_BLANK_NAME_MESSAGE = "登录名不能为空白"
_SHAPE_NAME_MESSAGE = "登录名只能用字母、数字与 . _ @ -，且首字符须为字母或数字"


@pytest.mark.parametrize(
    ("username", "expected"),
    [
        pytest.param("", _BLANK_NAME_MESSAGE, id="空白"),
        pytest.param("   ", _BLANK_NAME_MESSAGE, id="空白-续行"),
        pytest.param("\t\n", _BLANK_NAME_MESSAGE, id="空白-控制符"),
        pytest.param(".lead", _SHAPE_NAME_MESSAGE, id="首字符"),
        pytest.param("-lead", _SHAPE_NAME_MESSAGE, id="首字符-连字符"),
        pytest.param("_lead", _SHAPE_NAME_MESSAGE, id="首字符-下划线"),
        pytest.param("@lead", _SHAPE_NAME_MESSAGE, id="首字符-at"),
        pytest.param("a b", _SHAPE_NAME_MESSAGE, id="字符集-空格"),
        pytest.param("a+b", _SHAPE_NAME_MESSAGE, id="字符集-加号"),
        pytest.param("a/b", _SHAPE_NAME_MESSAGE, id="字符集-斜杠"),
        pytest.param("研发部", _SHAPE_NAME_MESSAGE, id="字符集-中文"),
        pytest.param("näme", _SHAPE_NAME_MESSAGE, id="字符集-重音"),
    ],
)
def test_an_unusable_login_name_is_refused_by_shape(
    tmp_path: Path, username: str, expected: str
) -> None:
    """字符集与首字符两族各钉一次，且**零写入**。

    首字符那一族单列：`_USERNAME_PATTERN` 故意排除 `._@-`，因为登录名不该长成一条相对路径
    或一个 flag（两类东西在日志与 shell 里有自己的含义）。话术在这一族是合并的
    （`checked_username` 一句「只能用字母、数字与 . _ @ -」），分开发言属过度设计。

    `expected` 不是 id 的别名而是断言的右值：只断「抛了 `ValidationError`」会放过
    「空白那一支被顺手删掉而 `""` 走进字符集话术」——对客户端是两句不同的指导，
    对读侧是同一种坏，只有逐字对拍分得开。
    """
    world = rs.make_world(tmp_path)
    before = _user_count(world)

    with pytest.raises(ValidationError) as raised:
        _create(world, operator_id=world.admin_id, username=username)

    assert str(raised.value) == expected
    assert _user_count(world) == before


def test_a_non_string_login_name_is_422_not_attributeerror(tmp_path: Path) -> None:
    """`username=123` 不能走到 `.strip()` 上炸成 `AttributeError`。

    规矩 21：逃出 pydantic 的 `ValueError` 是我方 bug（生产侧 500）。`AttributeError` 更糟——
    它连 `errors.py` 的映射表都不在。服务层还有 CLI 与运维脚本两个不走 pydantic 的调用方
    （`checked_username` 的 docstring 点名步 D'），所以形状闸必须自己兜住类型。
    """
    world = rs.make_world(tmp_path)

    with pytest.raises(ValidationError):
        _create(world, operator_id=world.admin_id, username=123)  # type: ignore[arg-type]


def test_an_overlong_login_name_reports_length_not_charset(tmp_path: Path) -> None:
    """判据次序：**先 strip 再比长度**，且长度那一格先于字符集。

    写反的下场是把「64 字符加一个尾随空格」说成「超长」——真实原因是那个看不见的空格。
    这里给的是 65 个合法字符，所以只有长度那一格能命中；再给一枚「短而带非法字符」的
    对照，两句话术各自出现一次，次序就钉住了。
    """
    world = rs.make_world(tmp_path)

    with pytest.raises(ValidationError) as long_name:
        _create(world, operator_id=world.admin_id, username="k" * (USERNAME_MAX_LENGTH + 1))
    with pytest.raises(ValidationError) as illegal:
        _create(world, operator_id=world.admin_id, username="k+" * 3)

    assert str(USERNAME_MAX_LENGTH) in str(long_name.value)
    assert "登录名只能用" in str(illegal.value)


def test_the_boundary_login_name_of_exactly_the_column_width_is_accepted(tmp_path: Path) -> None:
    """`USERNAME_MAX_LENGTH` 本身放行：夹的是「超过」而不是「等于」。

    列宽与判据同源（都指 `db/models/identity.py` 那枚常量），所以这一发同时证
    「判据没有比列更紧」——收紧一格的下场是界面上建得出、库里放不下，那要等 MySQL
    报 1406 才知道。
    """
    world = rs.make_world(tmp_path)

    change = _create(world, operator_id=world.admin_id, username="u" * USERNAME_MAX_LENGTH)

    assert change.result is UserResult.CREATED
    assert len(change.username) == USERNAME_MAX_LENGTH


# ---------------------------------------------------------------------- 建号：口令与显示名


def test_a_password_below_the_bound_is_refused_and_names_the_bound(tmp_path: Path) -> None:
    """短口令 422，且话术里有那枚数字。

    判据**不在本文件重写**（见 `_PASSWORD` 上方注释）：这里只断「11 字符被拒、12 字符被收」
    这一条边界，数字从 `credentials` 取。两发同一枚函数的边界在 `test_core_credentials.py`，
    这一发证的是「建号确实调了它」。
    """
    world = rs.make_world(tmp_path)

    with world.session() as session, pytest.raises(ValidationError) as raised:
        create_user(
            session,
            tenant_id=world.tenant_id,
            operator_id=world.admin_id,
            username="shorty",
            password=_SHORT_PASSWORD,
        )

    assert str(PASSWORD_MIN_CHARS) in str(raised.value)


def test_a_password_above_the_bound_is_refused(tmp_path: Path) -> None:
    """上界也拒。**不为此在生产签名里加旋钮**，参数化现拼一条超长串。

    上界的意义不是强度而是「一次请求体把 CPU 吃在 scrypt 上」的成本上限——
    登录侧同一个界（`services/auth/login.py` 用它做请求体上界），两侧共用一个常量
    因此不会漂成「界面上登不进的口令，建号却建得出」。
    """
    world = rs.make_world(tmp_path)

    with pytest.raises(ValidationError):
        _create(
            world,
            operator_id=world.admin_id,
            username="toolong",
            password="k" * (PASSWORD_MAX_CHARS + 1),
        )


def test_a_guessable_password_is_refused_when_creating(tmp_path: Path) -> None:
    """长度够而**猜得到**的口令在建号侧就被拒，且拿到的是可猜性那句话。

    这一发证的是接线真的在跑：`test_core_password_policy.py` 的调用式闸说明 `users.py`
    调了策略入口，而这里证的是「调了以后确实拦得住」——把调用换成直接调长度那枚，
    上面两发长度用例一字不改仍然全绿，而弱口令悄悄进了库（规矩 24 的「红灯位置」那一课）。
    锚「常见」而不是整句：措辞可以整理，档位不能。
    """
    world = rs.make_world(tmp_path)

    with world.session() as session, pytest.raises(ValidationError) as raised:
        create_user(
            session,
            tenant_id=world.tenant_id,
            operator_id=world.admin_id,
            username="ops-lead",
            password="Password-2026",
        )

    assert "常见" in str(raised.value), str(raised.value)


def test_a_password_equal_to_the_username_is_refused(tmp_path: Path) -> None:
    """口令等于登录名 ⇒ 拒。**长度够**，所以拒它的只能是身份那一档。

    `_PASSWORD` 那一批在册口令都是「角色名 + 词」的形状（`second-admin-password` 那一型），
    所以这一档只判整串相等；这里造的是一串真的等于登录名的。
    反过来说，本模块**判不到**「口令等于租户 slug」——`create_user` 手上只有 `tenant_id`，
    为那一档加一次库读等于把策略判据接进数据库。那条射程登记在册
    （`docs/handoff/2026-12-22-在册未收口项.md`），引导侧那发对照在 `test_roster_seed.py`。
    """
    world = rs.make_world(tmp_path)
    login_name = "operations-lead"

    with world.session() as session, pytest.raises(ValidationError) as raised:
        create_user(
            session,
            tenant_id=world.tenant_id,
            operator_id=world.admin_id,
            username=login_name,
            password=login_name,
        )

    assert "登录名" in str(raised.value), str(raised.value)


def test_the_password_never_reaches_the_receipt_or_the_error_detail(tmp_path: Path) -> None:
    """口令只穿过函数边界：回执字段表里没有它，被拒那发的 `detail` 里也没有。

    两半各挡一种：字段表里出现 `password` 是把它回显给调用方；`detail` 里带原口令
    （「收到 xxx」那种顺手写法）是把它写进日志（`core/errors.py` 那条 `logger.warning`
    带的就是 `detail`）。第二半用 `str(exc)` 与 `exc.detail` 双向扫。
    """
    world = rs.make_world(tmp_path)
    # needle 本身要**够短**：这一发靠「被拒」拿到 detail，够长的口令根本不会抛，
    # 于是三行断言全绿而什么都没扫过。选词刻意避开任何会在话术里出现的子串
    # （`str(PASSWORD_MIN_CHARS)` 那种「消息里恰好有这个数字」的假阳性）。
    secret = "needle-77"
    assert len(secret) < PASSWORD_MIN_CHARS

    with world.session() as session, pytest.raises(ValidationError) as raised:
        create_user(
            session,
            tenant_id=world.tenant_id,
            operator_id=world.admin_id,
            username="needle",
            password=secret,
        )

    # 扫的是**回执**的字段表（`UserChange`）：`UserResult` 是结果档位的枚举，
    # 对它调 `dataclasses.fields` 直接抛 TypeError——写错这一格的下一位会以为是量具坏了。
    # 顺带扫 `left_at`：它是 `status` 的推导结果，进回执就有「回执与库里不一致」的第二份真相。
    receipt = {field.name for field in dataclasses.fields(UserChange)}
    assert not receipt & {"password", "password_hash", "left_at"}
    assert "username" in receipt  # 字段表确实被读到了，不是空集合让上一条恒真。
    assert secret not in str(raised.value)
    assert secret not in str(raised.value.detail)


def test_an_empty_display_name_becomes_none_and_long_names_are_refused(tmp_path: Path) -> None:
    """显示名：`""` 与空白归一成 `None`，中文照收，超列宽拒。

    归一而不报错（`checked_display_name` 的口径：界面清空输入框交回来的恰好是 `""`）；
    不收字符集与 `username` 相反——**这一格存在的意义就是写中文姓名**。
    """
    world = rs.make_world(tmp_path)

    blank = _create(world, operator_id=world.admin_id, username="blanky", display_name="   ")
    chinese = _create(world, operator_id=world.admin_id, username="hanming", display_name="陈小明")

    assert blank.display_name is None
    assert world.user_row(blank.user_id)[1] is None
    assert chinese.display_name == "陈小明"
    with pytest.raises(ValidationError):
        _create(
            world,
            operator_id=world.admin_id,
            username="toolongname",
            display_name="名" * (DISPLAY_NAME_MAX_LENGTH + 1),
        )


def test_a_non_string_display_name_is_422(tmp_path: Path) -> None:
    """与登录名同一族：类型闸排在 `.strip()` 之前。"""
    world = rs.make_world(tmp_path)

    with pytest.raises(ValidationError):
        _create(world, operator_id=world.admin_id, username="intname", display_name=7)


# ---------------------------------------------------------------------- 建号：重放与墓碑


def test_a_replayed_login_name_returns_the_stored_row_and_pays_no_hashing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`already` 那一支：零写入、零散列，且回的是**库里那一行**。

    三件事分别挡三种假绿：
    - 零写入：挡「顺手 UPDATE 一遍 `updated_at`」（重放与真改折成同形）。
    - 零散列：挡「先建后比」那一类写法。这一支**不比口令**，比了就成了
      「用户名 + 口令对不对」的探针，绕开 `services/auth/login.py` 的全部设计。
      数调用次数是唯一能同时证「没比」与「没算」的读法。
    - 回库里那一行：大小写不同的那次提交若回显请求值，调用方以为账上躺着 `ALICE`。
    """
    world = rs.make_world(tmp_path)
    first = _create(world, operator_id=world.admin_id, username="dave")
    calls: list[str] = []

    def stub(password: str) -> str:
        calls.append(password)
        return "scrypt$stub"

    monkeypatch.setattr(users_module, "hash_password", stub)

    with world.session() as session, sql_trace_support.traced(session) as captured:
        again = create_user(
            session,
            tenant_id=world.tenant_id,
            operator_id=world.admin_id,
            username="DAVE",
            password="a-completely-different-secret",
        )
        writes = sql_trace_support.writes(captured)

    assert again.result is UserResult.ALREADY
    assert again.user_id == first.user_id
    assert again.username == "dave"
    assert writes == []
    assert calls == []


def test_a_name_owned_by_a_tombstone_is_a_conflict_not_already(tmp_path: Path) -> None:
    """墓碑占着名字：409 `username_reserved_by_deleted_user`，不是 `already`。

    `already` 会让调用方以为「拿到了一个人」，而紧接着的 `resolve_user` 对同一个 id 报 404——
    同一个名字在一发请求里既「已存在」又「不存在」是账面自相矛盾。422 则把库里躺着什么
    说成客户端填错了。墓碑今天只能手工写库造（本步没有删除通路），所以种子走裸 SQL。
    """
    world = rs.make_world(tmp_path)
    dead = _seed_user(world, "walking-dead")
    _raw_update(world, dead, deleted_at=_TOMBSTONE_MOMENT)

    with world.session() as session, pytest.raises(ConflictError) as raised:
        create_user(
            session,
            tenant_id=world.tenant_id,
            operator_id=world.admin_id,
            username="walking-dead",
            password=_PASSWORD,
        )

    assert raised.value.detail["reason"] == "username_reserved_by_deleted_user"
    assert raised.value.detail["user_id"] == dead


def test_an_unexpected_constraint_violation_is_not_dressed_as_idempotency(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """撞唯一键以外的那一发**原样上抛**，不粉成 `already`。

    本夹具的引擎没开 `foreign_keys` pragma（`tests/roster_support.py:make_factory`；
    **全仓不是这样**——`tests/conftest.py` 的 `db_session` 夹具在 connect 事件里开了它。
    两个前提今天都由 `tests/test_roster_support.py` **读库里的实际值**钉住，不再靠 grep：
    上一版这里写的是「判据 `grep -rln "PRAGMA foreign_keys" tests/`」，那条数的是**提到**而不是
    **执行**（11 份命中里只有 7 份真开），而且**把判据抄进散文这一步本身就把数改了**——
    本仓又一发**判据自污染**（名单住在 `CLAUDE.md` 现状段与台账 A'-3c 那格，本句不复数——
    要复数就得带判据，而那条 grep 第一件事就是抓到本句）。夹具名同理：原句写 `session`，
    conftest 里那枚叫 `db_session`，2026-12-17 步 E' 改口）。所以外键那一族「撞非预期约束」
    在这个档位上**没有自然的现场**：这里证的是分支而不是场景——预检被谎称「没有」，
    INSERT 真的撞了那条用户名唯一键（唯一键与 pragma 无关，SQLite 恒约束），
    而回读又被谎称「没有」。三件事合起来正是「撞的不是我们预期的那条」的代码形状，
    那一支的处置是 `raise`（换 500 + 日志）。
    """
    world = rs.make_world(tmp_path)
    _seed_user(world, "zed")
    monkeypatch.setattr(users_module, "_find_username", lambda *_a, **_kw: None)

    with (
        world.session() as session,
        pytest.raises(IntegrityError),
    ):
        create_user(
            session,
            tenant_id=world.tenant_id,
            operator_id=world.admin_id,
            username="zed",
            password=_PASSWORD,
        )


def test_a_race_on_the_unique_key_still_reports_already(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """预检漏了、INSERT 撞 1062：savepoint 回滚后回读，收成 `already`。

    这是 `_insert_user` 里那枚 `begin_nested()` 的**唯一**理由（`departments.py` 没这层，
    差别来自「数据库挡不挡得住」而不是风格）。形状是「第一次预检撒谎、第二次不撒」——
    模拟并发建号在两次读之间插了一行。真并发属真库那一档（`tests/test_roster_mysql.py`）。
    """
    world = rs.make_world(tmp_path)
    raced = _seed_user(world, "runner")
    real = users_module._find_username
    seen = {"n": 0}

    def flaky(session: Any, *, tenant_id: int, username: str) -> Any:
        seen["n"] += 1
        if seen["n"] == 1:
            return None
        return real(session, tenant_id=tenant_id, username=username)

    monkeypatch.setattr(users_module, "_find_username", flaky)

    with world.session() as session:
        change = create_user(
            session,
            tenant_id=world.tenant_id,
            operator_id=world.admin_id,
            username="runner",
            password=_PASSWORD,
        )
        session.commit()

    assert change.result is UserResult.ALREADY
    assert change.user_id == raced
    assert seen["n"] == 2


# ---------------------------------------------------------------------- 建号：主部门坐标


def test_a_primary_department_must_be_a_live_one(tmp_path: Path) -> None:
    """不存在 / 跨租户 / 已软删三种坏引用都是 422，且**一句都不点名是哪种**。

    与 `require_live_departments` 的判据同一条：那是客户端这次填错的引用（409 留给
    「库里那一行本身是坏的」）。三种坏法同句是刻意的——点名「跨租户」等于允许人拿
    端点探测某个 id 是不是别家的。
    """
    world = rs.make_world(tmp_path)
    tomb = rs.make_department_row(world, "已销")
    rs.tombstone_department(world, tomb)
    alien = rs.make_department_row(world, "别家", tenant_id=world.other_tenant_id)

    for department_id in (4242, alien, tomb):
        with pytest.raises(ValidationError) as raised:
            _create(
                world,
                operator_id=world.admin_id,
                username=f"hooked-{department_id}",
                primary_dept_id=department_id,
            )
        assert "primary_dept_id" in str(raised.value)


def test_a_department_whose_closure_row_is_missing_cannot_host_a_person(tmp_path: Path) -> None:
    """坐标对、行坏 ⇒ 409。422 会让客户端重试同一发并永远撞同一处。

    这一发与上一条的分界是名册整族里最容易被抹平的一格（两种失败在调用方看来都是
    「挂不上」），所以两发都在：坏引用拒在形状层，坏数据拒在库层。
    判据与 `_parent_level` 共用同一条函数，因此部门树那一侧改判据时这里会一起动。
    """
    world = rs.make_world(tmp_path)
    broken = rs.make_department_row(world, "缺行", with_closure=False)

    with pytest.raises(ConflictError) as raised:
        _create(
            world,
            operator_id=world.admin_id,
            username="unhostable",
            primary_dept_id=broken,
        )

    assert raised.value.detail["field"] == "primary_dept_id"
    assert raised.value.detail["department_id"] == broken


def test_a_live_department_lands_and_no_membership_row_is_written(tmp_path: Path) -> None:
    """建号收 `primary_dept_id`，但**不建成员关系行**。

    模块 docstring 明写这一发不补齐 `department_membership`：主部门是「主要算哪一份」，
    成员关系是「还在哪些部门」，各有写入口。合成一发的下场是「只改主部门」变成
    「重放整个集合」。这条只能按现值钉——多建/少建一条边都不会让别的用例变红。
    """
    world = rs.make_world(tmp_path)

    change = _create(
        world, operator_id=world.admin_id, username="filed", primary_dept_id=world.root_dept_id
    )

    assert change.primary_dept_id == world.root_dept_id
    assert world.primary_dept(change.user_id) == world.root_dept_id
    assert world.edges(change.user_id) == ()


def test_a_bool_primary_department_is_rejected_before_the_database_looks(tmp_path: Path) -> None:
    """`primary_dept_id=True` 不是「部门 1」。与 `positive_id` 那条布尔判据同族。"""
    world = rs.make_world(tmp_path)

    with pytest.raises(ValidationError):
        _create(
            world,
            operator_id=world.admin_id,
            username="boolean-dept",
            primary_dept_id=True,
        )


def test_a_bad_login_name_is_refused_before_the_role_gate_is_asked(tmp_path: Path) -> None:
    """次序：形状闸在第二枚角色闸**之前**。

    `kb_admin` 建一个非法名的 `super_admin` 得到的是 422 而不是 403。这一条与「不可枚举」
    不冲突：调用者已经在放行集里，他不需要靠报错次序推断自己差哪一格。反过来说，
    **非管理员**拿非法名必须得到 403（下一条），否则字段规则成了免鉴权的探测面。
    """
    world = rs.make_world(tmp_path)

    with pytest.raises(ValidationError):
        _create(
            world,
            operator_id=world.admin_id,
            username="bad name",
            role=UserRole.SUPER_ADMIN,
        )


def test_the_gate_answers_before_the_shape(tmp_path: Path) -> None:
    """非管理员 + 非法名 ⇒ 403。越权者拿不到「这一格怎么填才对」。"""
    world = rs.make_world(tmp_path)

    with pytest.raises(PermissionDeniedError):
        _create(world, operator_id=world.member_id, username="bad name")


# ---------------------------------------------------------------------- 改档


def test_a_put_replaces_every_field_it_carries(tmp_path: Path) -> None:
    """全量替换四格：显示名、角色、状态、主部门一次写完，回执逐字等于库里那一行。"""
    world = rs.make_world(tmp_path)
    target = _seed_user(world, "tobenamed")

    change = _update(
        world,
        operator_id=world.admin_id,
        user_id=target,
        display_name="改名后",
        role="member",
        status="active",
        primary_dept_id=world.child_dept_id,
    )

    assert change.result is UserResult.UPDATED
    assert change.display_name == "改名后"
    assert change.primary_dept_id == world.child_dept_id
    assert world.user_row(target)[1] == "改名后"
    assert world.primary_dept(target) == world.child_dept_id


def test_a_put_with_no_change_writes_nothing(tmp_path: Path) -> None:
    """重放同一发 PUT ⇒ `unchanged` 且**零写语句**。

    `changed` 的判定含 `left_at`（推导出来的那一格），所以「客户端没提这一格」不代表
    库里没变——那条 diff 是口径四「PUT 自带修数据效果」的另一面。这里给的是完全一致的
    四格，所以两侧都该是空的。
    """
    world = rs.make_world(tmp_path)
    target = _seed_user(world, "static", display_name="原地")
    payload = _as_put(world, target)

    with world.session() as session, sql_trace_support.traced(session) as captured:
        change = update_user(
            session,
            tenant_id=world.tenant_id,
            operator_id=world.admin_id,
            user_id=target,
            **payload,
        )
        writes = sql_trace_support.writes(captured)

    assert change.result is UserResult.UNCHANGED
    assert change.sessions_still_active is None
    assert writes == []


def test_an_empty_string_clears_the_display_name(tmp_path: Path) -> None:
    """PUT 之下没有「不改」这一档，所以 `""` 只能是「清空」。

    口径二那条歧义的落点：用 `None` 兼表「不改」与「显式清空」时 `primary_dept_id`
    永远清不掉。这里钉的是同一枚判据在显示名那一格上的形状。
    """
    world = rs.make_world(tmp_path)
    target = _seed_user(world, "cleared", display_name="原来有")

    change = _update(world, operator_id=world.admin_id, user_id=target, display_name="", **{
        "role": "member",
        "status": "active",
        "primary_dept_id": None,
    })

    assert change.display_name is None
    assert world.user_row(target)[1] is None


def test_clearing_the_primary_department_needs_no_second_argument(tmp_path: Path) -> None:
    """`primary_dept_id=None` 真的清掉：这是选 PUT 而不是 PATCH 换来的能力。

    单独一发而不是并到上一条，是因为它是口径二那句「None 兼表两义」的**唯一**反证。
    `UserChange.primary_dept_id` 与 `user.primary_dept_id` 双向断，回执撒谎在这一格最常见。
    """
    world = rs.make_world(tmp_path)
    target = _create(
        world, operator_id=world.admin_id, username="moved-away", primary_dept_id=world.root_dept_id
    )
    assert world.primary_dept(target.user_id) == world.root_dept_id

    change = _update(
        world,
        operator_id=world.admin_id,
        user_id=target.user_id,
        display_name=None,
        role="member",
        status="active",
        primary_dept_id=None,
    )

    assert change.primary_dept_id is None
    assert world.primary_dept(target.user_id) is None


def test_changing_someones_role_needs_a_super_admin(tmp_path: Path) -> None:
    """改**别人**的角色过第二道闸：`kb_admin` 403、零写入。

    与建号那一发不同，这里的判据是「提交值与库里前态不相等」——所以种子的当前角色
    必须是合法的 `member`，否则脏值会让这一发变成 fail-closed 那一族（下面单独钉）。
    """
    world = rs.make_world(tmp_path)
    target = _seed_user(world, "promote-me")
    before = world.user_row(target)

    with world.session() as session, sql_trace_support.traced(session) as captured:
        with pytest.raises(PermissionDeniedError) as raised:
            update_user(
                session,
                tenant_id=world.tenant_id,
                operator_id=world.admin_id,
                user_id=target,
                display_name=before[1],
                role="auditor",
                status="active",
                primary_dept_id=None,
            )
        writes = sql_trace_support.writes(captured)

    assert str(raised.value) == _NOT_ROLE_ADMIN_MESSAGE
    assert writes == []
    assert world.user_row(target) == before


def test_a_super_admin_can_change_someones_role(tmp_path: Path) -> None:
    world = rs.make_world(tmp_path)
    target = _seed_user(world, "promotable")

    change = _update(
        world,
        operator_id=world.super_id,
        user_id=target,
        display_name=None,
        role=UserRole.AUDITOR,
        status="active",
        primary_dept_id=None,
    )

    assert change.result is UserResult.UPDATED
    assert change.role == "auditor"
    assert world.user_row(target)[2] == "auditor"


def test_a_dirty_role_makes_the_put_pass_the_gate_even_when_it_looks_like_a_noop(
    tmp_path: Path,
) -> None:
    """库里 `role` 是脏值时**fail-closed**：认不出就算「要过闸」。

    反向的写法（「认不出就算没改」）等于让一行脏数据把设定角色的闸绕开——那是本文件
    最想要的一发用例，因为它挡的是「数据状态改变控制流」。修复通路也钉在这里：
    `super_admin` 提交一个合法值就能把它写回账上，而这要求窄读先能读动那一行（规矩 11）。
    """
    world = rs.make_world(tmp_path)

    with pytest.raises(PermissionDeniedError) as denied:
        _update(
            world,
            operator_id=world.admin_id,
            user_id=world.poisoned_user_id,
            display_name=None,
            role="member",
            status="active",
            primary_dept_id=None,
        )
    assert str(denied.value) == _NOT_ROLE_ADMIN_MESSAGE

    fixed = _update(
        world,
        operator_id=world.super_id,
        user_id=world.poisoned_user_id,
        display_name=None,
        role="member",
        status="active",
        primary_dept_id=None,
    )
    assert fixed.result is UserResult.UPDATED
    assert world.user_row(world.poisoned_user_id)[2] == "member"


def test_a_dirty_role_cannot_be_put_back_verbatim(tmp_path: Path) -> None:
    """读端原样回显的脏值，写端不认：**回显与入参判据故意不对称**。

    拿 `list_users` 看到的那一格原样 PUT 回来会得到 422（点名合法取值）。这不是 bug：
    422 的话术是给已过完两道闸的管理员看的「该填哪个词」，而回显那一侧的任务是
    如实报告库里躺着什么。合成一侧的下场要么是「脏值无法被修」要么是「脏值出到响应里」。
    """
    world = rs.make_world(tmp_path)
    with world.session() as session:
        page = list_users(session, tenant_id=world.tenant_id, page_size=50)
    echoed = [entry.role for entry in page.items if entry.user_id == world.poisoned_user_id]

    # 先把「回显那一侧原样吐出」钉住，否则下面那一发 PUT 传的是常量而不是「看到的那一格」。
    assert echoed == [rs.DIRTY_ROLE]

    with pytest.raises(ValidationError) as raised:
        _update(
            world,
            operator_id=world.super_id,
            user_id=world.poisoned_user_id,
            display_name=None,
            role=echoed[0],
            status="active",
            primary_dept_id=None,
        )

    assert "role" in str(raised.value)
    assert "member" in str(raised.value)


def test_a_dirty_status_makes_every_put_a_change(tmp_path: Path) -> None:
    """脏 `status` 那一侧没有 fail-open 可钉（客户端提交的值必过枚举闸），但它改变 diff。

    库里是 `vanished` 时，任何合法提交都「与前态不等」⇒ `updated` 而不是 `unchanged`。
    这一发同时是给 `roster_support.DIRTY_STATUS` 那句注释记账：它写的是
    「`_STOPPING_STATUSES` 认不出脏状态时按不停权算」，而**名册写侧走不到那一支**
    （判据读的是客户端提交的、已收窄的值）；真正按库里的脏 status 决定停不停的是
    `services/auth/login.py` 与 `retrieval/principals.py`，在别处钉。
    """
    world = rs.make_world(tmp_path)

    change = _update(
        world,
        operator_id=world.admin_id,
        user_id=world.poisoned_status_user_id,
        display_name=None,
        role="member",
        status="active",
        primary_dept_id=None,
    )

    assert change.result is UserResult.UPDATED
    assert world.user_row(world.poisoned_status_user_id)[3] == "active"


# ---------------------------------------------------------------------- 改档：status 与 left_at


def test_leaving_writes_the_moment_once_and_a_replay_does_not_move_it(tmp_path: Path) -> None:
    """`left ⇒ 写 left_at`，且已有值**不覆写**（口径四）。

    离职时刻是事实，重放一次 PUT 不该把它推到今天。第二发会判成 `unchanged`（四格一致），
    所以这一发同时证「`left_at` 进了 diff 判定」。
    """
    world = rs.make_world(tmp_path)
    target = _seed_user(world, "retiring")

    first = _update(
        world,
        operator_id=world.super_id,
        user_id=target,
        display_name=None,
        role="member",
        status="left",
        primary_dept_id=None,
    )
    moment = world.user_row(target)[4]
    second = _update(
        world,
        operator_id=world.super_id,
        user_id=target,
        display_name=None,
        role="member",
        status="left",
        primary_dept_id=None,
    )

    assert first.result is UserResult.UPDATED
    assert moment is not None
    assert second.result is UserResult.UNCHANGED
    assert world.user_row(target)[4] == moment


def test_suspending_does_not_touch_the_departure_column(tmp_path: Path) -> None:
    """`disabled` **不碰** `left_at`：停用可逆，离职给出时刻是两件事。

    给一个没离开的人写一个离开时刻，读侧那句 `left_at IS NOT NULL` 就会替我们做出
    「按离职处理」的判定——`UserStatus` 那三档的区分全在这一格。两侧都种：原本为空与
    原本有值（后者走裸 SQL，被测路径造不出「active 但带时刻」那一行）。
    """
    world = rs.make_world(tmp_path)
    fresh = _seed_user(world, "paused")
    stray = _seed_user(world, "paused-but-stamped")
    _raw_update(world, stray, left_at=_STRAYED_MOMENT)
    stamped = world.user_row(stray)[4]
    assert stamped is not None

    _update(
        world,
        operator_id=world.super_id,
        user_id=fresh,
        display_name=None,
        role="member",
        status="disabled",
        primary_dept_id=None,
    )
    kept = _update(
        world,
        operator_id=world.super_id,
        user_id=stray,
        display_name=None,
        role="member",
        status="disabled",
        primary_dept_id=None,
    )

    assert world.user_row(fresh)[4] is None
    assert kept.status == "disabled"
    # 断的是「与改档前那一格逐字相等」而不是「等于我写进去的那个串」：裸 SQL 写的时间
    # 在两方言上回吐形状不同（SQLite 原样串、MySQL 经 `DATETIME(6)` 带微秒），
    # 拿字面串比较测的是方言而不是行为。前后对照同样能挡「顺手覆写」，且跟着列型走。
    assert world.user_row(stray)[4] == stamped


def test_returning_to_active_clears_a_strayed_departure_moment(tmp_path: Path) -> None:
    """PUT 全量替换自带修数据：把漂了的行改回 `active` 顺手清空 `left_at`。

    这是口径四那条「永远登不进来而界面显示在职」的**唯一**修复通路（两处读侧都只判、
    不报，所以没人会知道有这一行）。断 `updated` 而不是 `unchanged`：提交的 status 与
    库里一致，但推导出的 `left_at` 不一致——只看四格入参会把它误判成无操作。
    """
    world = rs.make_world(tmp_path)
    # 漂行要**两列一起裸写**：`_seed_user` 走裸 ORM，不经 `_next_left_at`，
    # 所以「先种成 left 再翻回 active」得到的是 `active` + `left_at` 为空——那是正常行，
    # 于是这一发原本在断一句没发生过的事（第一行 assert 当场把它暴露出来）。
    stray = _seed_user(world, "strayed")
    _raw_update(world, stray, left_at=_STRAYED_MOMENT)
    assert world.user_row(stray)[3] == "active"
    assert world.user_row(stray)[4] is not None

    change = _update(
        world,
        operator_id=world.admin_id,
        user_id=stray,
        display_name=None,
        role="member",
        status="active",
        primary_dept_id=None,
    )

    assert change.result is UserResult.UPDATED
    assert world.user_row(stray)[4] is None
    assert world.user_row(stray)[3] == "active"


def test_a_left_at_cannot_be_written_directly() -> None:
    """`update_user` 的签名里没有 `left_at`，`create_user` 的也没有。

    那一格只能被推导（`_next_left_at`）。给它一个入参就造得出「active + 有时刻」那一行,
    而读侧对它的判定与界面显示互相矛盾且零报错。做成签名不存在，API 面上就没有这个入口。
    """
    for fn in (create_user, update_user):
        assert "left_at" not in inspect.signature(fn).parameters


# ---------------------------------------------------------------------- 改档：停权与撤票


def test_suspending_revokes_every_live_ticket(tmp_path: Path) -> None:
    """停权 ⇒ 同批撤全部现役票，回执报 0。

    2026-12-16 裁定「拒登 + 撤销现役会话」的后半句在这里落地（`login.py` 模块头第四条：
    要撤的那一刻是管理员改档的那一刻，而那一发是正常提交的 200）。断的是逐行形状
    （`revoked_at` 非空），不是条数——`revoked_count` 从内存推是规矩 12 要挡的那一种。
    """
    world = rs.make_world(tmp_path)
    target = _seed_user(world, "two-tickets")
    _issue_tickets(world, target, count=2)

    change = _update(
        world,
        operator_id=world.admin_id,
        user_id=target,
        display_name=None,
        role="member",
        status="disabled",
        primary_dept_id=None,
    )

    assert change.sessions_still_active == 0
    rows = world.sessions_of(target)
    assert len(rows) == 2
    assert all(row[0] is not None for row in rows)


def test_departure_and_suspension_get_different_reason_codes(tmp_path: Path) -> None:
    """撤销原因按档分派，**不许互相顶替**（规矩 10）。

    合成一码的代价要等到合规回看那天才显形：「因离职被撤」与「被停用」长成同一种,
    而那两件事在审计上的含义相反（一个不可逆、一个可逆）。
    """
    world = rs.make_world(tmp_path)
    leaver = _seed_user(world, "leaver")
    paused = _seed_user(world, "paused-reason")
    _issue_tickets(world, leaver, count=1)
    _issue_tickets(world, paused, count=1)

    for user_id, status, reason in (
        (leaver, "left", REVOKE_DEPARTED),
        (paused, "disabled", REVOKE_DISABLED),
    ):
        _update(
            world,
            operator_id=world.super_id,
            user_id=user_id,
            display_name=None,
            role="member",
            status=status,
            primary_dept_id=None,
        )
        # **逐档当场对拍**：循环外再一起断会放过「两档写成同一枚码」——那正是这一发要挡的。
        rows = world.sessions_of(user_id)
        assert len(rows) == 1
        assert rows[0][0] is not None
        assert rows[0][1] == reason

    # 两枚常量本身不许塌成一枚，否则上面那一族断言恒真（`sessions.py` 的模块常量，非枚举列）。
    assert REVOKE_DEPARTED != REVOKE_DISABLED


def test_an_unchanged_put_still_revokes(tmp_path: Path) -> None:
    """撤销**不看 `changed`**（口径五）：重放一次停权 PUT 也是一次无害的清理。

    库里今天可能留着「停权者的一张现役票」——B' 之前写下的停权行没有撤销通路。
    按 `if changed:` 包裹撤销，那条历史票就永远撤不掉，除非有人想到去改一次别的内容。
    这一发同时钉住「`unchanged` + `sessions_still_active=0` 读起来像什么都没做而做了事」
    那句代价：所以它进响应而不是进日志。
    """
    world = rs.make_world(tmp_path)
    target = _seed_user(world, "already-out", status="disabled")
    _issue_tickets(world, target, count=1)

    change = _update(world, operator_id=world.super_id, user_id=target, **_as_put(world, target))

    assert change.result is UserResult.UNCHANGED
    assert change.sessions_still_active == 0
    assert world.sessions_of(target)[0][0] is not None


def test_an_active_put_revokes_nothing(tmp_path: Path) -> None:
    """对照组：`active` 不撤销，回执那一格是 `None` 而不是 0。

    `None` 与 `0` 的差别是要给界面读的：前者说「这一发没做撤销」，后者说「撤干净了」。
    合并成一格（都回 0）会让「没撤」与「撤完」在响应里长成一个样——规矩 10 那一族。
    """
    world = rs.make_world(tmp_path)
    target = _seed_user(world, "staying-in")
    _issue_tickets(world, target, count=2)

    change = _update(world, operator_id=world.admin_id, user_id=target, **_as_put(world, target))

    assert change.sessions_still_active is None
    assert all(row[0] is None for row in world.sessions_of(target))


# ---------------------------------------------------------------------- 改档：自改


def test_an_admin_cannot_demote_or_stop_themselves(tmp_path: Path) -> None:
    """唯一的 super_admin 把自己降级或停用 ⇒ 409，且库里一字未动。

    判据不是「防误操作」：`require_role_admin` 的放行集只有 `super_admin`，所以这一发一旦
    放行，**整个租户再没人能满足那道闸**，而恢复它需要直接写 MySQL。停用还叠第二层——
    他自己立刻登不进来，连「让他自己改回来」都没有。
    """
    world = rs.make_world(tmp_path)
    before = world.user_row(world.super_id)

    cases = (
        ("member", "active"),
        ("super_admin", "disabled"),
        ("super_admin", "left"),
    )
    for role, status in cases:
        with pytest.raises(ConflictError) as raised:
            _update(
                world,
                operator_id=world.super_id,
                user_id=world.super_id,
                display_name=before[1],
                role=role,
                status=status,
                primary_dept_id=None,
            )
        assert raised.value.detail["reason"] == "self_change_refused"

    assert world.user_row(world.super_id) == before


def test_a_self_put_that_changes_nothing_is_not_a_lockout(tmp_path: Path) -> None:
    """自改那一支判的是「变了没有」，不是「这一格里出现了 role」。

    `super_admin` 把自己写成 `super_admin` 是无操作（口径二避免的「按出现说话」），
    只改显示名/主部门也不该被挡——否则管理员连给自己归个档都要另一个人操作。
    """
    world = rs.make_world(tmp_path)

    change = _update(
        world,
        operator_id=world.super_id,
        user_id=world.super_id,
        display_name="总管理员",
        role="super_admin",
        status="active",
        primary_dept_id=world.root_dept_id,
    )

    assert change.result is UserResult.UPDATED
    assert change.user_id == world.super_id
    assert world.user_row(world.super_id)[1] == "总管理员"


def test_editing_your_own_role_is_refused_before_the_gate_answers(tmp_path: Path) -> None:
    """`kb_admin` 给自己升格 ⇒ 409（自改那一支排在角色闸之前），不是 403。

    次序是刻意的：这一发对他说「你不能动自己」比说「你不够格」准确——后者会让他以为
    换个更强的角色就行了。这不构成枚举面：他说的是**自己的**账号，那格值他本来就能读。
    """
    world = rs.make_world(tmp_path)

    with pytest.raises(ConflictError) as raised:
        _update(
            world,
            operator_id=world.admin_id,
            user_id=world.admin_id,
            display_name=None,
            role="super_admin",
            status="active",
            primary_dept_id=None,
        )

    assert raised.value.detail["reason"] == "self_change_refused"


def test_stopping_another_admin_is_allowed(tmp_path: Path) -> None:
    """对照：改**别人**（哪怕对方也是管理员）不受自改那一支限制。

    没有这一发，上一条会被读成「管理员不能停任何人」，而那是把判据写宽了还全绿——
    自改闸的判据是 `operator_id == user_id`，只有这一发能把它与「判据写成了 role」分开。
    """
    world = rs.make_world(tmp_path)

    change = _update(
        world,
        operator_id=world.super_id,
        user_id=world.admin_id,
        display_name=None,
        role="kb_admin",
        status="disabled",
        primary_dept_id=None,
    )

    assert change.result is UserResult.UPDATED
    assert change.sessions_still_active == 0


# ---------------------------------------------------------------------- 改档：最后一个超管


#: `FROM user` 的词边界。**必须带边界**：`user_session` 以 `user` 开头，
#: 前缀匹配会把两张表混成一谈（与 `sql_trace_support.update_head` 那句词边界同一条纪律）。
_FROM_USER = re.compile(r"\bFROM\s+user\b", re.IGNORECASE)


def _user_reads(captured: list[tuple[str, Any]]) -> list[str]:
    """录下的语句里那些**读 `user` 表**的 SELECT，按发射序。

    只数 `user` 而不数全部 SELECT：撤销那两发打在 `user_session` 上，把它们的读法算进来，
    「计数读只在停权那一族跑」这条判据就会随撤销内部改动而假红——量具不能与被测邻居耦合。
    """
    return [
        statement
        for statement in sql_trace_support.statement_heads(captured, "SELECT")
        if _FROM_USER.search(statement)
    ]


def test_the_last_live_super_admin_cannot_be_stopped_by_another_admin(
    tmp_path: Path,
) -> None:
    """`kb_admin` 停本租户唯一一枚现役 `super_admin` ⇒ 409，且一张票都没撤。

    2026-12-16 交付前复核移交的那一格（台账 8.3）：角色闸只看操作者不看目标档位，于是
    `kb_admin` 一发 PUT 就能把最后一个过得了 `require_role_admin` 的人写下停权，
    此后**谁也升不回来**——恢复手段是直接写 MySQL。

    可达的那一发是「`role` 交回库里那一档」：`update_user` 只在
    `checked_role.value != current.role` 时才补第二枚闸，所以这一发**根本不碰角色闸**。
    修法因此不是扩角色闸（`kb_admin` 交 `role=member` 就把扩法绕过去了），而是数人。

    三族断言各挡一种写歪：
    - `reason` 逐字 `last_super_admin_refused`，**不许顶用 `self_change_refused`**——
      「你不能动自己」与「动了就没人能动」在界面上是两个动作，两套文案（规矩 10）；
    - 两档（`disabled` / `left`）逐档当场判，循环外一起断会放过「只判了其中一档」；
    - 库里那一行逐字未动 + 现役票逐张仍在。
    """
    world = rs.make_world(tmp_path)
    before = world.user_row(world.super_id)
    _issue_tickets(world, world.super_id, count=2)

    for status in ("disabled", "left"):
        with pytest.raises(ConflictError) as raised:
            _update(
                world,
                operator_id=world.admin_id,
                user_id=world.super_id,
                display_name=before[1],
                role="super_admin",
                status=status,
                primary_dept_id=None,
            )

        assert raised.value.detail["reason"] == "last_super_admin_refused"
        assert raised.value.detail["user_id"] == world.super_id

    assert world.user_row(world.super_id) == before
    assert all(row[0] is None for row in world.sessions_of(world.super_id))


def test_a_second_live_super_lifts_the_floor(tmp_path: Path) -> None:
    """第二枚现役超管在场，`kb_admin` 就能停掉原来那枚（放行侧对照）。

    缺这一发，上一条就只是「`kb_admin` 停不了任何人」——把闸写成「非 super 不许停 super」
    同样全绿，而那一刀砍掉的是**交接**（先升接班人再停老人）这条正常通路。
    升档走 `update_user` 自己（operator 是 super，过角色闸），所以这一发顺带钉住
    「判据数的是库里的现役态，不是 PUT 提交前读到的那份快照」。
    """
    world = rs.make_world(tmp_path)
    _update(
        world,
        operator_id=world.super_id,
        user_id=world.member_id,
        display_name=None,
        role="super_admin",
        status="active",
        primary_dept_id=None,
    )

    change = _update(
        world,
        operator_id=world.admin_id,
        user_id=world.super_id,
        display_name=None,
        role="super_admin",
        status="disabled",
        primary_dept_id=None,
    )

    assert change.result is UserResult.UPDATED
    assert change.sessions_still_active == 0


def test_a_stopped_super_does_not_lift_the_floor(tmp_path: Path) -> None:
    """第二枚超管**已在停权档** ⇒ 仍然拒。判据数的是现役而不是在册。

    这一格才是那条不变式的实际内容：「还剩一个能登进来的人」，不是「还剩一行
    `role=super_admin`」。数在册的写法（只带 `deleted_at IS NULL` 而不管状态）在这里通不过。
    """
    world = rs.make_world(tmp_path)
    _seed_user(world, "paused-boss", role=UserRole.SUPER_ADMIN, status=UserStatus.DISABLED)

    with pytest.raises(ConflictError) as raised:
        _update(
            world,
            operator_id=world.admin_id,
            user_id=world.super_id,
            display_name=None,
            role="super_admin",
            status="disabled",
            primary_dept_id=None,
        )

    assert raised.value.detail["reason"] == "last_super_admin_refused"


def test_an_unrecognized_status_does_not_count_as_a_live_super(tmp_path: Path) -> None:
    """脏 `status` 的那枚 super 不算现役 ⇒ 仍然拒（fail-closed，与读侧同向）。

    两种写法在这里分岔，且**只有这一发能分开它们**：
    `status == 'active'`（正向相等）把脏值算成「不现役」；
    `status NOT IN _STOPPING_STATUSES` 把脏值算成「现役」，于是「库里还剩一个超管」
    成立，`kb_admin` 就能把真正还能登的那枚停掉——停完之后两枚 super 一个进得来都没有。
    取向与 `services/auth/login.py:_stop_reason` 和 `retrieval/principals.py:_load_user`
    同侧（认不出的 status **停权**，越权比查不到贵）。
    """
    world = rs.make_world(tmp_path)
    dirty = _seed_user(world, "vanishing-boss", role=UserRole.SUPER_ADMIN)
    _raw_update(world, dirty, status=rs.DIRTY_STATUS)

    with pytest.raises(ConflictError) as raised:
        _update(
            world,
            operator_id=world.admin_id,
            user_id=world.super_id,
            display_name=None,
            role="super_admin",
            status="left",
            primary_dept_id=None,
        )

    assert raised.value.detail["reason"] == "last_super_admin_refused"


def test_a_tombstoned_super_does_not_count_as_a_live_one(tmp_path: Path) -> None:
    """带墓碑的第二枚 super 不算现役 ⇒ 仍然拒。

    **诚实标注**：`user.deleted_at` 今天零写者（`users.py` 口径六之后仍无删除通路），
    所以这一格与谓词里那条 `deleted_at IS NULL` 都在「不可被生产用例区分」那一族里
    ——留着它是判定，不是为了绿：真做软删那天，一个墓碑不该算「还有人能登」。
    形状只能裸 SQL 种（`_raw_update`），与被测路径造不出这一行是同一件事的两面。
    """
    world = rs.make_world(tmp_path)
    ghost = _seed_user(world, "ghost-boss", role=UserRole.SUPER_ADMIN)
    _raw_update(world, ghost, deleted_at=_TOMBSTONE_MOMENT)

    with pytest.raises(ConflictError) as raised:
        _update(
            world,
            operator_id=world.admin_id,
            user_id=world.super_id,
            display_name=None,
            role="super_admin",
            status="disabled",
            primary_dept_id=None,
        )

    assert raised.value.detail["reason"] == "last_super_admin_refused"


def test_the_super_count_read_only_runs_on_a_stopping_put(tmp_path: Path) -> None:
    """数人那一发只在**停权档**的 PUT 上跑：改名那一发一次都不读 `user` 的现役集合。

    判据是**差额**而不是绝对值——一个 PUT 通路本来就发若干条 `user` 读（操作者档、目标行、
    写完回读），把绝对条数写死会让「撤销内部加一发读」这类无关改动假红。
    两发都打同一个人、只差 `status` 那一格，于是差额恰好是这一发计数读。

    这一格挡的写歪方向是「每次 PUT 都数人」：那是给一次纯改名付一条范围锁，
    而名册的读端与写端同库，锁的代价不该由改显示名的人付。
    """
    world = rs.make_world(tmp_path)
    target = _seed_user(world, "rename-me")

    with world.session() as session, sql_trace_support.traced(session) as renamed:
        update_user(
            session,
            tenant_id=world.tenant_id,
            operator_id=world.admin_id,
            user_id=target,
            display_name="只改名",
            role="member",
            status="active",
            primary_dept_id=None,
        )
        session.commit()
    with world.session() as session, sql_trace_support.traced(session) as stopped:
        update_user(
            session,
            tenant_id=world.tenant_id,
            operator_id=world.admin_id,
            user_id=target,
            display_name="只改名",
            role="member",
            status="disabled",
            primary_dept_id=None,
        )
        session.commit()

    before, after = len(_user_reads(renamed)), len(_user_reads(stopped))
    assert after == before + 1


def test_the_super_floor_speaks_after_the_self_gate_and_before_the_write() -> None:
    """闸门次序按源码钉：计数读排在锁定读之前，拒的语句排在自改闸之后、任何写之前。

    行为用例证不出这三条，各有各的原因：

    1. **计数读在 `resolve_user` 之前**——SQLite 把 `FOR UPDATE` 整段丢掉，锁序无从观察；
       而在真 MySQL 上「先 PK 后范围」与「先范围后 PK」两种并发 PUT 的差别是撞不撞 1213,
       这一格把范围 → 主键钉成一条，改次序要过 review。
    2. **拒在 `_refuse_self_change` 之后**——否则 `super_admin` 停自己会拿到
       `last_super_admin_refused` 而不是 `self_change_refused`，那条既有断言就被顶掉了
       （两枚 reason 各有界面文案，顶掉等于丢一句人话）。
    3. **拒在 `update` 与 `revoke_all_active_for_user` 之前**——异常路径整体回滚让
       「先写后拒」在替身级不可见（`test_core_db_sync.py` 那条钉着），
       所以撤销有没有跑过只能按源码次序读。
    """
    tree = ast.parse(_USERS_SOURCE.read_text(encoding="utf-8"))
    body = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "update_user"
    )

    def _call_line(name: str) -> int:
        return min(
            node.lineno
            for node in ast.walk(body)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == name
        )

    def _attr_line(attr: str) -> int:
        return min(
            node.lineno
            for node in ast.walk(body)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == attr
        )

    refused = min(
        node.lineno
        for node in ast.walk(body)
        if isinstance(node, ast.Constant) and node.value == "last_super_admin_refused"
    )

    assert _call_line("_live_super_admin_ids") < _call_line("resolve_user")
    assert _call_line("_refuse_self_change") < refused
    assert refused < _attr_line("values")
    assert refused < _call_line("revoke_all_active_for_user")


# ---------------------------------------------------------------------- 改档：目标定位


def test_a_missing_foreign_or_tombstoned_target_is_the_same_404(tmp_path: Path) -> None:
    """不存在 / 跨租户 / 已软删三种目标同句 404。

    与 `api/identity.py` 把三种下场并成同一句 403 是同一条不可枚举判据；不同的是码——
    这里的读者在改**别人的**账面，「这个人不在本租户」对他是「你指的坐标不对」。
    墓碑单独种：本步没有删除通路，而对着墓碑做 PUT 会写出一个「账面存在、四处读不到」的人。
    """
    world = rs.make_world(tmp_path)
    tomb = _seed_user(world, "gone")
    _raw_update(world, tomb, deleted_at=_TOMBSTONE_MOMENT)
    alien = User(
        tenant_id=world.other_tenant_id,
        username="alien-user",
        role="member",
        status="active",
    )
    with world.session() as session:
        session.add(alien)
        session.flush()
        alien_id = int(alien.id)
        session.commit()

    messages = set()
    for target in (4242, alien_id, tomb):
        with pytest.raises(NotFoundError) as raised:
            _update(
                world,
                operator_id=world.super_id,
                user_id=target,
                display_name=None,
                role="member",
                status="active",
                primary_dept_id=None,
            )
        messages.add(str(raised.value))

    assert messages == {"用户不存在"}


@pytest.mark.parametrize(
    ("bad_id", "phrase"),
    [
        (0, "必须为正整数"),
        (-5, "必须为正整数"),
        (2**63, "超出 id 的取值范围"),
        ("7", "应为整数"),
        (None, "应为整数"),
        (True, "应为整数"),
    ],
)
def test_a_bad_target_coordinate_is_422_not_500(tmp_path: Path, bad_id: Any, phrase: str) -> None:
    """越界 id 夹在**绑定之前**。

    `2**63` 那一档是实测过的形状：越界整数在 SQLite 绑定参数期抛 `OverflowError`,
    而它不在 `AppError` 映射表里 ⇒ 用户侧 500（`guards.positive_id` 的 docstring 点名 2026-12-13
    那次读数）。`True` 与 `None` 各挡一种静默：布尔是 `int` 的子类，`None` 在部分谓词构造器里
    会翻成 `IS NULL` 从而「恰好匹配不到」而报 404——把客户端笔误说成这个人不存在。
    """
    world = rs.make_world(tmp_path)

    with pytest.raises(ValidationError) as raised:
        _update(
            world,
            operator_id=world.super_id,
            user_id=bad_id,
            display_name=None,
            role="member",
            status="active",
            primary_dept_id=None,
        )

    assert phrase in str(raised.value)


def test_the_gate_answers_before_the_target_is_looked_up(tmp_path: Path) -> None:
    """非管理员 + 不存在的 `user_id` ⇒ 403 而不是 404。

    否则「这个 id 在不在」成了一条不需要权限的探针。这一发与 `require_roster_admin` 的
    docstring 同形，而名册里三枚写端各有一份次序，所以要各钉一次。
    """
    world = rs.make_world(tmp_path)

    with pytest.raises(PermissionDeniedError):
        _update(
            world,
            operator_id=world.member_id,
            user_id=4242,
            display_name=None,
            role="member",
            status="active",
            primary_dept_id=None,
        )


def test_resolve_reports_the_stored_value_without_reformatting_it(tmp_path: Path) -> None:
    """`resolve_user` 的锁定读**窄读到脏值不炸**，且同会话可重复。

    （原句这里还带一句「本包唯一一处 `FOR UPDATE`」——那句自 2026-12-17 步 D' 起不成立，
    数量与名字的账移交上面的 `test_the_module_writes_no_commit_and_locks_only_the_two_named_reads`，
    行为用例不重复钉源码形状。）

    挡的是整实体加载：它在 SQLite 上会于行加载期抛裸 `LookupError`（⇒ 500），
    在真 MySQL 上静默折成空串——而「修一行脏角色」的通路恰恰是本模块的 PUT，
    读不动就读不到坐标，窄读在这里不是风格而是**可达性**。
    """
    world = rs.make_world(tmp_path)

    with world.session() as session:
        row = resolve_user(session, tenant_id=world.tenant_id, user_id=world.poisoned_user_id)
        # 锁要随会话收尾才放，所以读数在 with 里取、断言在外面做（会话是量具，不是被测面）。
        again = resolve_user(session, tenant_id=world.tenant_id, user_id=world.poisoned_user_id)

    assert row.role == rs.DIRTY_ROLE
    assert row.user_id == world.poisoned_user_id
    # 同一条会话里读两次都成：`with_for_update` 不改变后续读，也不把行读没了。
    assert again == row


# ---------------------------------------------------------------------- 列人


def test_the_list_pages_without_gaps_or_overlap(tmp_path: Path) -> None:
    """`page_size=1` 走完整个租户：每人恰好出现一次。

    游标分页的两种经典坏法各自都能过「翻两页看看」：游标条件写成 `>=` 会重复一条，
    写成 `>` 但排序与游标列不一致会漏一条。所以按整表遍历断集合相等，而不是断某一页。
    """
    world = rs.make_world(tmp_path)
    names = ("p1", "p2", "p3", "p4", "p5")
    ids = [_seed_user(world, name) for name in names]
    expected = sorted(_seed_user_ids(world) + ids)

    seen: list[int] = []
    cursor: int | None = None
    pages = 0
    while pages < len(expected) + 5:
        with world.session() as session:
            page = list_users(session, tenant_id=world.tenant_id, page_size=1, after_id=cursor)
        pages += 1
        if not page.items:
            break
        seen.extend(entry.user_id for entry in page.items)
        cursor = page.next_after_id

    assert sorted(seen) == expected
    assert pages == len(expected) + 1


def test_the_last_full_page_reports_has_more_false(tmp_path: Path) -> None:
    """整除时末页 `has_more is False` 且仍回游标。

    `limit(page_size + 1)` 这一寸多余是这一族的唯一判据：漏了 `+1` 会把「正好一页」报成
    「还有下一页」，客户端于是白翻一页拿到空集——症状是「翻页到最后再点一次」，很难归因。
    """
    world = rs.make_world(tmp_path)
    # 人数从夹具推、不写死：补到 4 的倍数，「整除」这一前提才跟着种子走。
    # 原稿写的是「种两个人然后 `page_size=2` 取首页」——在自带 7 人的库上那一页是**首页**
    # 而不是末页，`has_more` 恒 True，断言与它想证的那件事毫无关系。
    total = len(_seed_user_ids(world))
    index = 0
    while total % 4:
        _seed_user(world, f"q{index}")
        index += 1
        total += 1

    page_size = 4
    cursor: int | None = None
    while True:
        with world.session() as session:
            page = list_users(
                session, tenant_id=world.tenant_id, page_size=page_size, after_id=cursor
            )
        assert page.items, "翻页翻空了：末页判定没有拿到一整页"
        if not page.has_more:
            break
        cursor = page.next_after_id

    assert len(page.items) == page_size
    assert page.next_after_id == page.items[-1].user_id


def test_an_empty_page_returns_no_cursor(tmp_path: Path) -> None:
    """空页的 `next_after_id` 是 `None`。

    回一个「上次那个游标」会让客户端的 `while cursor:` 循环永不停止——空页那一步恰恰是
    循环唯一的出口，所以它必须同时交出「结束」的信号。
    """
    world = rs.make_world(tmp_path)

    with world.session() as session:
        page = list_users(session, tenant_id=world.tenant_id, page_size=10, after_id=2**62)

    assert page.items == ()
    assert page.has_more is False
    assert page.next_after_id is None


def test_a_tombstoned_account_leaves_the_list_but_a_stopped_one_stays(tmp_path: Path) -> None:
    """两个过滤条件**不同形**，且反向的那个是承重的一半。

    列表只按 `deleted_at` 过滤：停权的人必须还在，否则管理员就再也找不到那行去把他改回来
    （而 `resolve_user` 把墓碑判成「不存在」是同一条理由的反面——墓碑修不回来，也不该修）。
    """
    world = rs.make_world(tmp_path)
    retired = _seed_user(world, "retired", status="left")
    erased = _seed_user(world, "erased")
    _raw_update(world, erased, deleted_at=_TOMBSTONE_MOMENT)

    with world.session() as session:
        page = list_users(session, tenant_id=world.tenant_id, page_size=100)

    listed = {entry.user_id for entry in page.items}
    assert retired in listed
    assert erased not in listed


def test_dirty_enum_values_are_echoed_instead_of_blowing_up_the_column(tmp_path: Path) -> None:
    """两枚脏值原样吐出，**不像 `list_grants` 那样整列 409**。

    两处的读者动作不同：脏授权的处理是「撤掉那条」而 DELETE 不读 `principal_type`；
    脏账号的处理是「PUT 覆盖掉它」，而 PUT 的坐标只能从这份列表拿。列表在这里炸掉，
    管理员就再也够不着那一行——「报错挡住修数据的路」比「脏值出到响应里」更坏。
    """
    world = rs.make_world(tmp_path)
    _seed_user(world, "clean")

    with world.session() as session:
        page = list_users(session, tenant_id=world.tenant_id, page_size=100)

    by_id = {entry.user_id: entry for entry in page.items}
    assert by_id[world.poisoned_user_id].role == rs.DIRTY_ROLE
    assert by_id[world.poisoned_status_user_id].status == rs.DIRTY_STATUS


def test_the_list_stays_inside_the_tenant(tmp_path: Path) -> None:
    """跨租户那一位不出现在列表里（规矩 14：谓词必须带 tenant）。"""
    world = rs.make_world(tmp_path)
    with world.session() as session:
        alien = User(
            tenant_id=world.other_tenant_id, username="far", role="member", status="active"
        )
        session.add(alien)
        session.flush()
        alien_id = int(alien.id)
        session.commit()

    with world.session() as session:
        page = list_users(session, tenant_id=world.tenant_id, page_size=100)

    assert alien_id not in {entry.user_id for entry in page.items}


def test_the_cursor_is_clamped_rather_than_rejected(tmp_path: Path) -> None:
    """游标两端都夹：下溢等价首页，上溢翻到头。

    与 `list_departments` 逐字同形、同一条理由：夹列挡不住绑定期的 `OverflowError`。
    下溢那一支不报错而是**当作首页**是判定——`id > 负数` 匹配全部，不如实回就是撒谎。
    """
    world = rs.make_world(tmp_path)
    first = _seed_user(world, "c1")
    everyone = sorted([*_seed_user_ids(world), first])

    with world.session() as session:
        negative = list_users(session, tenant_id=world.tenant_id, page_size=10, after_id=-1)
        homepage = list_users(session, tenant_id=world.tenant_id, page_size=10, after_id=None)
        over = list_users(session, tenant_id=world.tenant_id, page_size=10, after_id=2**63)

    # 下溢「等价首页」要连首页一起对拍：只断「第一枚是谁」放过了「夹完还多滤掉一行」。
    assert [entry.user_id for entry in negative.items] == everyone
    assert [entry.user_id for entry in homepage.items] == everyone
    assert over.items == ()
    assert over.has_more is False


@pytest.mark.parametrize("bad", [0, -1, True, "5", None, 2.5])
def test_an_unusable_page_size_is_a_bare_valueerror(tmp_path: Path, bad: Any) -> None:
    """列表的入参闸走裸 `ValueError`，不走 `ValidationError`。

    这不是破规矩 21，而是它的前提在这里不成立：`list_users` 没有 HTTP 调用方直接递这些值
    （端点侧 `api/fields.py` 的查询参数已收窄），能走到的只有服务层的直调方。
    与 `list_departments` 同一条裁决；把两侧改成 `ValidationError` 反而会让端点那层的
    pydantic 边界变成装饰。**翻这一条要同时翻部门那一侧**。
    """
    world = rs.make_world(tmp_path)

    with world.session() as session, pytest.raises(ValueError):
        list_users(session, tenant_id=world.tenant_id, page_size=bad)


@pytest.mark.parametrize("bad", ["7", True, 2.5, [1]])
def test_a_non_integer_cursor_is_a_bare_valueerror(tmp_path: Path, bad: Any) -> None:
    """游标的类型闸与页大小同族（夹取只对整数有意义：`min(max("7", 0))` 是 `TypeError`）。

    `None` **不在这一族里**：它是首页的合法哨兵（签名默认值就是它），把它当非法值钉一发
    等于把「不带游标」这一条正常通路判成 bug。`bool` 在——`isinstance(True, int)` 为真，
    所以「是不是整数」这一句必须显式排除它，否则 `after_id=True` 会静默变成 `after_id=1`。
    """
    world = rs.make_world(tmp_path)

    with world.session() as session, pytest.raises(ValueError):
        list_users(session, tenant_id=world.tenant_id, page_size=5, after_id=bad)


def test_the_read_side_takes_no_operator_argument_at_all() -> None:
    """「读端不设角色闸」这件事只能按签名钉（用户裁：读端可见性 = 租户边界）。

    行为用例证不出「没有闸」——不传操作者的调用会一路成功，而那正是我们要的。
    把 `operator_id` 加回签名就会红这一发，于是「加一道读端闸」重新变成一个
    要改签名、因此要过 review 的动作，而不是端点里偷偷加的一行。
    """
    parameters = inspect.signature(list_users).parameters

    assert "operator_id" not in parameters
    assert "user_id" not in parameters


def test_a_list_row_carries_six_cells_and_no_credential() -> None:
    """列表行的键集恰好六格，且没有任何一格像凭据。

    按字段名扫是因为这一族的坏形状是「顺手多带一列」：`email_digest` / `phone_digest`
    连设计上的读者都没有（步 A'-3b 现量），把它们带进列表等于给一个可以离线比对的
    摘要开了一条外发通路。断「不含凭据子串」而不是逐个点名——后者漏一列仍然绿。
    """
    names = {field.name for field in dataclasses.fields(UserEntry)}
    forbidden = ("password", "hash", "digest", "token", "email", "phone", "left_at")

    assert names == {
        "user_id",
        "username",
        "display_name",
        "role",
        "status",
        "primary_dept_id",
    }
    assert not any(bad in name for name in names for bad in forbidden)


# ---------------------------------------------------------------------- 结果表与回执


def test_all_four_outcomes_are_reported_and_none_of_them_is_an_error(tmp_path: Path) -> None:
    """四值全覆盖一次：created / already / updated / unchanged。

    四值都在场是判据，不是清单——少覆盖一支（比如 `unchanged`）就等于让那一支的
    撤销语义没人钉（口径五恰恰长在 `unchanged` 上）。
    """
    world = rs.make_world(tmp_path)

    created = _create(world, operator_id=world.admin_id, username="four")
    already = _create(world, operator_id=world.admin_id, username="four")
    updated = _update(
        world,
        operator_id=world.admin_id,
        user_id=created.user_id,
        display_name="四",
        role="member",
        status="active",
        primary_dept_id=None,
    )
    unchanged = _update(
        world,
        operator_id=world.admin_id,
        user_id=created.user_id,
        **_as_put(world, created.user_id),
    )

    assert [r.result for r in (created, already, updated, unchanged)] == [
        UserResult.CREATED,
        UserResult.ALREADY,
        UserResult.UPDATED,
        UserResult.UNCHANGED,
    ]


def test_the_receipt_carries_exactly_the_read_back_fields() -> None:
    """回执字段表：八格，且三个出口的字段**同一张表**（`_change` 的存在理由）。

    手抄三遍的下场是其中一路少带 `primary_dept_id`，而端点的响应字段表按最齐的那一路写
    （`tests/test_api_docs.py` 比的是键集，缺键那一路在夹具里恰好不走，对拍不出来）。
    """
    assert {field.name for field in dataclasses.fields(UserChange)} == {
        "result",
        "user_id",
        "username",
        "display_name",
        "role",
        "status",
        "primary_dept_id",
        "sessions_still_active",
    }


# ------------------------------------------------- 回显读（2026-12-17 步 A-4，口径九）


def test_the_echo_carries_exactly_two_cells() -> None:
    """`ActorFacts` 的字段表：两格，且**不含 `status`**。

    多带一格在这里不是「信息更全」而是**换命题**：`status` 一进来，
    「库里查不到那一行 ⇒ 两格 `null`」与「查到了但这人已停权」就在响应里长得一样，
    而这两件事的修法相反（前者是接缝没放行、后者是管理员要改档）。
    「谁可被认」只住 `api/identity.py`，本模块不带它。
    """
    assert {field.name for field in dataclasses.fields(ActorFacts)} == {
        "role",
        "display_name",
    }


def test_the_echo_hands_back_the_callers_own_two_cells(tmp_path: Path) -> None:
    world = rs.make_world(tmp_path)
    target = _seed_user(world, "echo", role="kb_admin", display_name="回声管理员")

    with world.session() as session:
        facts = read_actor_facts(session, tenant_id=world.tenant_id, user_id=target)

    assert facts is not None
    assert (facts.role, facts.display_name) == ("kb_admin", "回声管理员")


def test_a_blank_display_name_echoes_as_none_not_as_the_word_none(tmp_path: Path) -> None:
    """没填显示名的人必须回 `None`。

    那枚 `None if … else str(…)` 看着像多余的防御——去掉它，`str(None)` 出的是四字符串
    `"None"`，界面上就是一个叫「None」的同事。SQLite 与 MySQL 都存 NULL，替身级当场能红，
    所以这一发不需要真库背书。
    """
    world = rs.make_world(tmp_path)
    target = _seed_user(world, "nameless")

    with world.session() as session:
        facts = read_actor_facts(session, tenant_id=world.tenant_id, user_id=target)

    assert facts is not None
    assert facts.display_name is None
    assert facts.role == "member"


def test_the_echo_read_stays_inside_the_tenant(tmp_path: Path) -> None:
    """两个方向各钉一次：拿外租户的 id 读本租户、拿本租户的 id 读外租户，一律 `None`。

    谓词里少了 `tenant_id` 时第一个方向照样返回值（`id` 全局唯一），而那正是规矩 14
    要挡的形状——键作用域写在读端，而不是指望接缝先把住关。
    """
    world = rs.make_world(tmp_path)

    with world.session() as session:
        alien_here = read_actor_facts(
            session, tenant_id=world.tenant_id, user_id=world.foreign_admin_id
        )
        local_there = read_actor_facts(
            session, tenant_id=world.other_tenant_id, user_id=world.member_id
        )

    assert alien_here is None
    assert local_there is None


def test_the_echo_read_returns_none_for_a_row_that_is_not_there(tmp_path: Path) -> None:
    """行不在回 `None` 而**不抛**：本模块没有 `NotFoundError` 这条路（`resolve_user` 才有）。

    把「查不到」翻成异常是把判定权交回调用方，而端点那一侧的处置是 `null` + 界面隐藏入口
    （`whoami` 不新造可达码，理由写在 `api/whoami.py` 头注释第 3 条）。
    """
    world = rs.make_world(tmp_path)
    with world.session() as session:
        assert read_actor_facts(session, tenant_id=world.tenant_id, user_id=999_999) is None


def test_the_echo_read_still_answers_for_a_tombstoned_row(tmp_path: Path) -> None:
    """谓词里**没有** `deleted_at.is_(None)`——这是判定不是漏写。

    与 `list_users`（滤墓碑）和 `resolve_user`（墓碑判成「不存在」）三处不同形，方向也相反：
    本读端只答「这一行上写的两格是什么」，不管这一行还算不算人。漏一层过滤在这里之所以不坏，
    是因为能走到这一步的调用者已经过 `api/identity.py` 那道闸（墓碑 → 403），
    剩下的唯一成因是「读主体集之后、读这两格之前被并发软删」。
    钉死它的理由：将来有人「顺手补上软删过滤」，那一格的下场是响应里两格变 `null`
    而状态码仍 200——界面会把一个合法登录者画成没有角色。
    """
    world = rs.make_world(tmp_path)
    target = _seed_user(world, "gone", display_name="已故者")
    _raw_update(world, target, deleted_at=_TOMBSTONE_MOMENT)

    with world.session() as session:
        facts = read_actor_facts(session, tenant_id=world.tenant_id, user_id=target)

    assert facts is not None
    assert facts.display_name == "已故者"


def test_a_dirty_role_is_handed_over_verbatim_rather_than_raised(tmp_path: Path) -> None:
    """脏 `role` 原样交出，且**窄读 + `cast` 是它不炸的全部原因**。

    `roster_support.World.user_row` 已经量过：`enum_column` 是真 `Enum`，
    列级 select 同样走结果处理器，所以 `select(User.role)` 在 SQLite 上对脏值行抛裸
    `LookupError`（规矩 11 的第一种坏法），`cast(..., String())` 才回 `'overlord'`。
    两条判据一起跑：裸 SQL 证「库里确实躺着那串」（`_raw_column`），窄读证「本读端把它交出
    来了」。只跑后者会把「处理器放过了它」与「库里就是这串」读成同一件事。

    翻成 409/500 是第三种坏法：回显不参与判定，而 `whoami` 是唯一消费者——把它炸掉等于
    让一个已经登录的管理员连自己的角色都看不到，正是「报错挡住修数据的路」。
    """
    world = rs.make_world(tmp_path)

    with world.session() as session:
        facts = read_actor_facts(session, tenant_id=world.tenant_id, user_id=world.poisoned_user_id)

    assert facts is not None
    assert facts.role == rs.DIRTY_ROLE
    assert _raw_column(world, world.poisoned_user_id, "role") == rs.DIRTY_ROLE


# ---------------------------------------------------------------------- 写法闸（源码）


def _call_attributes() -> set[str]:
    tree = ast.parse(_USERS_SOURCE.read_text(encoding="utf-8"))
    return {
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }


def test_the_module_writes_no_commit_and_locks_only_the_two_named_reads() -> None:
    """零 commit / 零 rollback（规矩 5），`with_for_update` **只出现在点名的两处**。

    这一格原先按**数量**钉（恰好一处），2026-12-17 步 D' 改成按**名字**钉，理由是
    「唯一」在第二个合法写者出现之后就成了一句假话，而数量闸会把「加第二处锁定读」
    与「锁面扩到读端」两件事折成同一种红。改成点名之后两个方向仍然都在：
    集合里多出一个名字是扩面（列表翻页会串行化），少一个是「PUT 的读前态失去锚点」
    （两个管理员并发改同一个人，后写盖掉前写的角色格）。

    第二处为什么合法（不是「读端加锁」）：`_live_super_admin_ids` 答的是「写下去以后
    还有没有人能登」，而这个问题的答案在两个并发 PUT 上会同时是「还有别人」——
    不取锁就是规矩 15 那句「锁挡得住别人同时改」的反面。它与 `resolve_user` 同属
    **写之前必须先知道库里是什么**这一族。

    2026-12-17 步 A-4 在本模块加了**第三处角色读** `read_actor_facts`，它不在上面那个集合里，
    而且是**判定**：那是 `GET /v1/whoami` 的回显读，给它加锁等于把全站最热的只读端点排在
    管理员 PUT 的行锁后面（三条取向的差别与代价写在 `users.py` 口径九）。所以这句
    「只出现在点名的两处」数的是**锁定读**，不是「本模块所有的角色读」——别把它读成后者，
    也别把它读成将来所有角色读都得锁。

    按源码守而不是按行为守的理由与本仓既有那条一致：SQLite 把 `FOR UPDATE` 整段丢掉。
    """
    tree = ast.parse(_USERS_SOURCE.read_text(encoding="utf-8"))
    attributes = _call_attributes()

    for forbidden in ("commit", "rollback"):
        assert forbidden not in attributes

    holders = {
        function.name
        for function in tree.body
        if isinstance(function, ast.FunctionDef)
        and any(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "with_for_update"
            for node in ast.walk(function)
        )
    }
    assert holders == {"resolve_user", "_live_super_admin_ids"}


def test_the_update_statement_touches_exactly_five_columns() -> None:
    """PUT 的那条 `update(User).values(...)` 只写五列。

    口径六（口令不属本步）与「`username` 不可改」在 API 面上是**没有入参**，
    但服务层的写法是整条 UPDATE——所以这一族只能用源码钉：多写一列 `username`
    照样是 200，行为用例看不见。列名清单写死，改列要同时改用例（这是判定，不是脆弱）。
    """
    tree = ast.parse(_USERS_SOURCE.read_text(encoding="utf-8"))
    values_calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "values"
    ]

    assert len(values_calls) == 1
    written = {keyword.arg for keyword in values_calls[0].keywords}
    assert written == {"role", "status", "display_name", "primary_dept_id", "left_at"}


def test_the_module_never_touches_the_job_layer() -> None:
    """名册写端一个 ACL 作业都不派（口径一），四个面一起扫。

    与部门侧同一条闸、同一条理由：多排一条作业不会让行为用例变红。这里额外扫
    `kb.services.auth` 之外的**授权写端**（`grants`）——本模块改的是 `user.role`，
    而 `add_grant` 的角色闸读的就是这一列，名册若反过来去写 `acl_grant`，两处判据会
    在同一发请求里互相踩（`.claude/rules/acl.md`「判据只在 services/acl」）。
    """
    tree = ast.parse(_USERS_SOURCE.read_text(encoding="utf-8"))

    forbidden = {"dispatch_acl_change", "JobKind", "enqueue", "add_grant", "revoke_grant"}
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in node.names
    }
    attributes = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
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


def test_the_password_verdict_is_not_rewritten_here() -> None:
    """本模块**不持有任何口令判据**，只调策略入口那一枚。

    这一发原先钉的是「长度判据只住 `core/credentials`，本模块调它」——那是策略只有长度
    那一档时的形状。2026-12-24 落了可猜性那六档之后，判据的入口换到
    `core/password_policy.password_policy_issue`，于是本模块连 `password_length_issue`
    都不该再见到：留一枚 import 却不调用它，就是给下一位留一个「也可以只判长度」的口子，
    而分界的下场仍写在 `password_length_issue` 的 docstring 里——
    「界面上建不出的口令，CLI 建得出」，症状要等那个人登录那天才出现。

    三枚常量与两枚判据函数一起禁：`PASSWORD_MAX_CHARS` 在端点侧（`api/roster.py`）
    只做请求体上界，那是另一件事，住在本模块就是第二份长度判据开始生长的地方。
    """
    tree = ast.parse(_USERS_SOURCE.read_text(encoding="utf-8"))
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    attributes = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
    }

    assert "password_policy_issue" in names
    banned = {
        "password_length_issue",
        "password_guessability_issue",
        "PASSWORD_MIN_CHARS",
        "PASSWORD_MAX_CHARS",
    }
    assert not names & banned, names & banned
    assert not attributes & banned, attributes & banned
    assert not imported & banned, imported & banned


def test_a_user_row_and_a_list_entry_agree_on_the_stored_value(tmp_path: Path) -> None:
    """同一个人经两条读路给出的六格逐字相等，**且对脏值种子也成立**。

    这一发证的是「窄读 + `cast(..., String())` 在两条 SQL 上给的是同一个串」——
    两条路各写一次 cast 时，漏掉 cast 的那一条在 SQLite 上会抛 `LookupError`、
    在 MySQL 上静默折成空串（规矩 11 的两种坏法），而**只有对拍能看出两不一致**。

    必须带上 `poisoned_user_id`：合法枚举值在**漏 cast 的情况下也返回同一个串**（处理器
    认得它），所以只对干净行做对拍，这一发根本抓不到 cast 缺失。原稿只测了新建的干净号，
    是一发「docstring 说挡的那件事它挡不住」的用例。
    """
    world = rs.make_world(tmp_path)
    target = _create(
        world,
        operator_id=world.admin_id,
        username="tworeads",
        display_name="两读",
        primary_dept_id=world.other_dept_id,
    )

    for user_id in (target.user_id, world.poisoned_user_id):
        with world.session() as session:
            listed = next(
                entry
                for entry in list_users(
                    session, tenant_id=world.tenant_id, page_size=100
                ).items
                if entry.user_id == user_id
            )
            resolved = resolve_user(session, tenant_id=world.tenant_id, user_id=user_id)

        assert (
            listed.user_id,
            listed.username,
            listed.display_name,
            listed.role,
            listed.status,
        ) == (
            resolved.user_id,
            resolved.username,
            resolved.display_name,
            resolved.role,
            resolved.status,
        )
        assert listed.primary_dept_id == resolved.primary_dept_id

    assert target.primary_dept_id == world.other_dept_id


# ---------------------------------------------------------------------- 夹具自守


def test_the_seed_actually_has_the_five_roles_it_claims(tmp_path: Path) -> None:
    """夹具自守：五档角色各有一枚，且都不是管理员以外的人误升上来的。

    放行集/拒止集两族用例都按「这档不该过」说话；种子若少一档（比如 `auditor` 没种上），
    参数化那一条会指向一枚 `member` 而**照样红不了**。与部门侧那条量具自守同一族。
    """
    world = rs.make_world(tmp_path)

    roles = {
        name: world.user_row(getattr(world, name))[2]
        for name in (
            "admin_id",
            "super_id",
            "member_id",
            "auditor_id",
            "dept_admin_id",
        )
    }
    # 唯一一枚不住在本租户的种子，窄读要显式换租户参数（规矩 14 对量具同样成立）。
    roles["foreign_admin_id"] = world.user_row(
        world.foreign_admin_id, tenant_id=world.other_tenant_id
    )[2]

    assert roles["admin_id"] == "kb_admin"
    assert roles["super_id"] == "super_admin"
    assert roles["member_id"] == "member"
    assert roles["auditor_id"] == "auditor"
    assert roles["dept_admin_id"] == "dept_admin"
    assert roles["foreign_admin_id"] == "kb_admin"


def test_the_two_poisoned_seeds_are_still_readable_by_narrow_reads(tmp_path: Path) -> None:
    """夹具自守（第二发）：两枚脏值确实躺在库里，且窄读读得出原样。

    脏值走裸 SQL 写，所以「写没写进去」本身就是一条会漂的前提——漂了的话
    fail-closed 那一族用例全部退化成「测了一次普通 PUT」。

    两侧各钉一次而不是钉一次：裸读证「列里那串字节就是脏值」，窄读证「带 `cast` 的读端
    原样回吐」。**只有裸读会放过「处理器把脏值折成别的串」，只有窄读会放过「列里根本不是它」**。
    两枚脏值是两行不同的种子，所以四发断言互不遮挡。
    """
    world = rs.make_world(tmp_path)

    assert _raw_column(world, world.poisoned_user_id, "role") == rs.DIRTY_ROLE
    assert _raw_column(world, world.poisoned_status_user_id, "status") == rs.DIRTY_STATUS
    assert world.user_row(world.poisoned_user_id)[2] == rs.DIRTY_ROLE
    assert world.user_row(world.poisoned_status_user_id)[3] == rs.DIRTY_STATUS


def test_a_department_id_and_a_membership_edge_are_not_the_same_thing(tmp_path: Path) -> None:
    """夹具自守（第三发）：本模块**不写** `department_membership`，那条边由 memberships 管。

    这一发看着像跑题，它钉的是「建一个人之后 `edges()` 是空的」这个前提在种子里成立——
    否则上面那条「不建成员关系行」的用例会因为夹具自带了边而假绿。
    """
    world = rs.make_world(tmp_path)

    with world.session() as session:
        edges = session.execute(select(DepartmentMembership.user_id)).all()
        departments = session.execute(select(Department.id)).all()

    assert edges == []
    assert len(departments) == 3
