"""名册七枚端点的 HTTP 面：键集、必填无默认、两侧形状闸的话术差、渲染期推导。

**证明范围**：SQLite 文件库 + `TestClient`，`IDENTITY_SOURCE=trusted_headers`。服务层那三格
的业务判断（守卫次序、savepoint 半径、闭包补齐）住在本文件之外：
`tests/test_roster_users.py` / `tests/test_roster_departments.py` /
`tests/test_roster_memberships.py`。本文件证的是**越过 pydantic 之后还剩下什么**：
状态码、键集、默认值、上界、身份来源。真依赖读数（真 MySQL 上的大小写折叠、`FOR UPDATE`
串行化、脏枚举折空串）在 `tests/test_roster_mysql.py`——两批不因对方改口径（规矩 13）。

七族断言各自的存在理由：

1. **422 之后库里那一格没被默认值改掉**（`api/roster.py` 口径二）。只断状态码挡不住
   「pydantic 先填默认、校验排在写之后」：那一发同样红在状态码上，而 `status` 已经被写成
   `active`。所以每发缺字段用例都配一次「前后两读逐字相等」，且先把那一格真改成别的值。
2. **两侧形状闸说两句不同的话**（口径三）。pydantic 认精确值、服务层 strip + lower，
   `" Super_Admin "` 在 HTTP 侧就该 422。这里断的是**话术与 meta 形状不同形**，
   不是断「谁先拒」——把服务层那层摘掉在 HTTP 面看不出差别，而它护的是不走请求体的
   那两个入口（步 D' 的 CLI、运维脚本）。所以另配一发直调，证服务层那层还在。
3. **`PUT /v1/users/{id}/departments` 的体是裸数组**。它是本仓七枚写端里唯一一枚「顶层就是
   一个集合」的体：`department_ids` 是**唯一**的 `Body` 参数，FastAPI 对单参数不套对象壳。
   这不是笔误也不打算改（界面的「保存归属」本来就只交一个集合），但它是**契约事实**：
   `docs/api.md` 的请求形状若写成 `{"department_ids": [...]}`，照抄就恒 422。
   形状错误在 pydantic 那侧落在 `field="body"`，元素级落在 `field="body.0"`——两级分开断。
4. **`is_primary` 是渲染期推导**（`memberships.py` 口径一的对外那一半）。断的不是「有一格叫
   `is_primary`」，而是「它跟着 `user.primary_dept_id` 走、不跟着边表那一列走」——
   后者今天恒 False。两半各挡一种坏法：镜像那一列、或界面看不见主部门。
5. **操作人只来自 `ActorDep`**（口径一）。测法是在请求体里塞一枚 `operator_id`：头里是
   member 时仍 403（体里那位管理员没被读），头里是 admin 时仍 200（体里那位 member 没背锅）。
   FastAPI 默认丢弃未声明的体字段，所以这两发钉的是「**没有**人把这格接进签名」。
6. **PII 三列既不在键里也不在值里**。只扫键名会放过「把摘要塞进 `display_name`」；
   所以先把三列**真填上**（库里不填等于断「列是空的」），再断那些字面串不出现在序列化文本里。
7. **成功码恒 200、本模块不出现 201**（口径四）。行为用例只能逐枚断 200（漏一枚无人发现），
   而状态码写在装饰器参数里——所以这一族拿 AST 一次钉全模块。
"""

from __future__ import annotations

import ast
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.routing import APIRoute
from sqlalchemy import String, cast, create_engine, func, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from starlette.testclient import TestClient

import kb.db.models  # noqa: F401  # 登记全部模型，否则 create_all 漏表
import roster_support as rs
from kb.api import roster as roster_module
from kb.core.config import Settings
from kb.core.db_sync import build_session_factory
from kb.db.base import Base
from kb.db.models import IngestJob, User
from kb.db.models.common import BIGINT_SIGNED_MAX
from kb.db.models.enums import UserRole, UserStatus
from kb.main import create_app
from kb.services.acl.guards import _NOT_ROSTER_ADMIN_MESSAGE
from kb.services.auth import sessions as sessions_module
from kb.services.roster import memberships as memberships_module
from kb.services.roster import users as users_module

#: 上界与常量**按字面值写死**，不直接引用被测模块的常量：引用它就等于让「常量写错」与
# 「用例跟着一起错」互相印证。代价由 `test_the_frozen_literals_still_match_the_source` 偿还。
_MEMBERSHIP_MAX = 100
_PAGE_SIZE_DEFAULT = 100
_PAGE_SIZE_MAX = 500
_PASSWORD_MIN = 12

_DEPARTMENTS = "/v1/departments"
_USERS = "/v1/users"
#: 一发合法的建号口令：过长度下界，且不含任何会被其它策略挡下的形状。
_GOOD_PASSWORD = "correct-horse-battery"

#: 三列 PII 的填充值。**必须是无歧义的字面串**，因为它们同时是「不该出现在响应里」的搜索词。
#: `phone_last4` 取五位是判定：尾号的语义是「后四位」，写四位会让「响应里带上了尾号」与
# 「某个四位数字恰好撞车」混成一谈。
_PII_MARKERS = {
    "phone_digest": "digest-phone-0123456789",
    "phone_last4": "43215",
    "email_digest": "digest-email-0123456789",
}

_ROSTER_PATHS = {
    ("POST", "/v1/departments"),
    ("GET", "/v1/departments"),
    ("POST", "/v1/users"),
    ("GET", "/v1/users"),
    ("PUT", "/v1/users/{user_id}"),
    ("GET", "/v1/users/{user_id}/departments"),
    ("PUT", "/v1/users/{user_id}/departments"),
}

#: 逐枚端点的成功键集。**写在这里而不是只靠 `tests/test_api_docs.py` 与 `docs/api.md` 对拍**：
#: 那边证「文档与代码同步」，这一处证「这一次真写进库的那几个事实，端点有没有交回来」——
#: 一个把 `added` 换成请求回显的实现照样过文档那一侧。
_KEYS = {
    "department_change": {"result", "department_id", "parent_id", "name", "level", "closure_rows"},
    "department_entry": {"department_id", "parent_id", "name", "level", "sort_order"},
    "user_entry": {"user_id", "username", "display_name", "role", "status", "primary_dept_id"},
    "user_change": {
        "result",
        "user_id",
        "username",
        "display_name",
        "role",
        "status",
        "primary_dept_id",
        "sessions_still_active",
    },
    "membership_view": {"user_id", "primary_dept_id", "departments"},
    "membership_row": {"department_id", "name", "level", "is_primary"},
    "membership_change": {
        "result",
        "user_id",
        "department_ids",
        "added",
        "removed",
        "primary_dept_id",
    },
}

_ENDPOINT_NAMES = {
    "create_a_department",
    "read_departments",
    "create_a_user",
    "read_users",
    "replace_user",
    "read_user_departments_endpoint",
    "replace_user_departments_endpoint",
}


class _Api:
    """把 `roster_support` 的世界接到一台应用上。

    复用同一份种子（`rs.seed_world`）而不是再造一个世界，理由写在 `roster_support` 模块头。
    这里用 `seed_world` 而非 `make_world`，因为本文件要持有 `Engine` 以便收尾 `dispose`：
    文件库的连接不显式关掉，`tmp_path` 的清理在部分平台上会留下活句柄。
    """

    def __init__(self, tmp_path: Path) -> None:
        self.engine: Engine = create_engine(f"sqlite:///{tmp_path / 'api.db'}")
        Base.metadata.create_all(self.engine)
        self.factory: sessionmaker[Session] = build_session_factory(self.engine)
        self.world = rs.seed_world(self.factory)
        self.app = create_app(
            Settings(_env_file=None, identity_source="trusted_headers"),
            session_factory=self.factory,
        )
        self.client = TestClient(self.app, raise_server_exceptions=False)

    def close(self) -> None:
        self.engine.dispose()

    def headers(self, user_id: int, tenant_id: int | None = None) -> dict[str, str]:
        return {"x-tenant-id": str(tenant_id or self.world.tenant_id), "x-user-id": str(user_id)}

    def as_admin(self) -> dict[str, str]:
        return self.headers(self.world.admin_id)

    def seed_person(self, username: str = "victim", **cols: Any) -> int:
        """种一个不经被测路径的账号（本文件的被测对象是**端点**，不是建号服务）。"""
        with self.factory() as session:
            row = User(
                tenant_id=self.world.tenant_id,
                username=username,
                role=UserRole.MEMBER,
                status=UserStatus.ACTIVE,
                **cols,
            )
            session.add(row)
            session.flush()
            user_id = int(row.id)
            session.commit()
        return user_id

    def seed_pii(self, user_id: int) -> None:
        """把三列 PII **真填上**——库里不填，「响应里没有它」就只是断「列是空的」。

        走 bulk UPDATE 而不是 ORM 属性赋值：那三列今天没有生产写者
        （步 A'-3b 现量 `phone_digest` / `email_digest` 连设计上的读者也没有），
        从实体改它们要凭空造一条通路。bulk 语句同时**绕开 identity map**，
        所以下面 `pii_of` 那句回读是必需的——不回读时「种子没落库」与「响应干净」会一起绿。
        """
        with self.factory() as session:
            session.execute(update(User).where(User.id == user_id).values(**_PII_MARKERS))
            session.commit()

    def pii_of(self, user_id: int) -> tuple[Any, ...]:
        """回填三列 PII 的原样值，作为「种子真落库」的前置判据（否则下一族的空断言会假绿）。"""
        columns = User.__table__.c
        with self.factory() as session:
            row = session.execute(
                select(columns.phone_digest, columns.phone_last4, columns.email_digest).where(
                    columns.id == user_id
                )
            ).one()
        return tuple(row)

    def status_of(self, user_id: int) -> str:
        """`user.status` 的原样串。逐列 + `cast(..., String())`（规矩 11）。"""
        with self.factory() as session:
            return str(
                session.execute(
                    select(cast(User.status, String())).where(User.id == user_id)
                ).scalar_one()
            )

    def job_count(self) -> int:
        with self.factory() as session:
            return int(session.scalar(select(func.count()).select_from(IngestJob)) or 0)


@pytest.fixture
def api(tmp_path: Path) -> Iterator[_Api]:
    harness = _Api(tmp_path)
    try:
        yield harness
    finally:
        harness.close()


def _put_body(**over: Any) -> dict[str, Any]:
    """一发合法的 PUT 体：四格全在，默认「什么都不改」。"""
    body: dict[str, Any] = {
        "display_name": None,
        "role": "member",
        "status": "active",
        "primary_dept_id": None,
    }
    body.update(over)
    return body


def _without(body: dict[str, Any], key: str) -> dict[str, Any]:
    return {name: value for name, value in body.items() if name != key}


def _send(
    api: _Api,
    method: str,
    path: str,
    payload: Any = None,
    headers: dict[str, str] | None = None,
) -> Any:
    """打一发，返回原始响应——状态码与信封由用例自己读，别在这里预取。

    `payload` 是 `Any` 不是 dict：归属那一枚端点的体是裸数组（docstring 第 3 族）。
    """
    call = getattr(api.client, method)
    sent = headers if headers is not None else api.as_admin()
    if payload is None and method == "get":
        return call(path, headers=sent)
    return call(path, headers=sent, json=payload)


def _codes(response: Any) -> str:
    return str(response.json()["error"]["code"])


def _data(response: Any) -> dict[str, Any]:
    return dict(response.json()["data"])


def _problem_fields(response: Any) -> list[str]:
    """pydantic 那一侧的字段名列表；服务层的 422 **没有 `meta`**，此时返回空表。

    写成工具函数是因为「两侧不同形」这个判定在本文件出现五次，各写一份
    `.get("meta", {})` 迟早有一份漏掉 `None` 那一支。
    """
    meta = response.json().get("meta") or {}
    return [str(item["field"]) for item in meta.get("problems") or []]


def _sink(recorded: list[str]) -> Any:
    """一个「记下入参、返回固定串」的散列替身。

    写成具名工厂而不是 `lambda: calls.append(x) or "x"`：后者让 `append` 的返回值参与 `or`，
    读起来像笔误，而这一族用例的整个价值就在「次数」这一个数字上——量具本身要一眼能读。
    """

    def _record(value: str) -> str:
        recorded.append(value)
        return "x"

    return _record


def _issue_session(api: _Api, user_id: int) -> None:
    """直调 B' 的发票函数种一张现役票（**不走登录端点**：本文件不测认证，且种子人没有口令）。"""
    with api.factory() as session:
        sessions_module.issue_session(
            session,
            tenant_id=api.world.tenant_id,
            user_id=user_id,
            ttl_seconds=3600,
        )
        session.commit()


# ---------------------------------------------------------------------- 路由与信封


def test_the_router_declares_exactly_the_seven_roster_coordinates() -> None:
    """路由表按 `(方法, 路径)` 集合钉死。

    断集合而不是断枚数：枚数那句话在本轮已经漂过一次（计划写四枚、实交付七枚，登记在
    台账步 C'），而集合的红话会直接点名**多出来或少掉的是哪一条**。这也补上 `docs/api.md`
    那侧的一个缺口——它按小节对拍路由树，于是「加一枚端点 + 加一节文档」在两处一起绿。
    """
    api_routes = [route for route in roster_module.router.routes if isinstance(route, APIRoute)]
    # 上一句按类型过滤，所以还要证「过滤没丢掉东西」：`Mount` 一类非 APIRoute 藏进路由表时
    # 下面那个集合看起来完全正常。两句合起来才是「恰好这七条」。
    assert len(api_routes) == len(roster_module.router.routes) == len(_ROSTER_PATHS)

    # 展开成「每条路由的每个方法」再剔掉 HEAD：starlette 的 `Route.__init__` 给每个 GET 路由
    # 自动补一枚 HEAD，所以按「一条路由一个方法」写判据（单元素解包）会当场炸在正确的代码上。
    # 剔 HEAD 而不是剔进期望集合：`OPTIONS` 一类的意外多挂仍然会红在这里。
    declared = {
        (method, route.path)
        for route in api_routes
        for method in (route.methods or set()) - {"HEAD"}
    }
    assert declared == _ROSTER_PATHS


def test_the_frozen_literals_still_match_the_source() -> None:
    """本文件写死的三枚常量与源码对拍。

    这是「按字面值写死」那枚取舍的**代价偿还**：字面值挡得住「常量写错而用例跟着一起错」，
    挡不住「常量改了而用例没改」。口令下界不在这里对拍——它 import 自
    `core/credentials` 而不是本模块的私有常量，改它会连带红认证那一族。
    """
    assert roster_module._PAGE_SIZE_DEFAULT == _PAGE_SIZE_DEFAULT
    assert roster_module._PAGE_SIZE_MAX == _PAGE_SIZE_MAX
    # 上界断的是**身份**而不是相等：常量定义住在 `services/roster/memberships.py`，
    # `api/roster.py` 只 import。写成第二个 `= 100` 之后 `is` 立刻假（100 不在小整数缓存里），
    # 而 `==` 挡不住——两侧各写一份、改一侧忘另一侧，正是「界面上建不出、运维脚本建得出」那一族。
    assert roster_module.MEMBERSHIP_MAX is memberships_module.MEMBERSHIP_MAX
    assert memberships_module.MEMBERSHIP_MAX == _MEMBERSHIP_MAX


def test_every_endpoint_answers_200_with_a_non_empty_data_on_success(api: _Api) -> None:
    """七枚各成功一次：200、`success: true`、`data` 非空。

    `data` 非空那条不是形式：`data: null` 与 `data: {}` 在界面上是两种坏法，而
    `tests/test_api_docs.py::assert_data_keys` 明确拒绝空 dict——这一发证的是七枚**都真填了**。
    """
    person = api.seed_person()
    calls: list[tuple[str, str, Any]] = [
        ("post", _DEPARTMENTS, {"name": "平台组"}),
        ("get", _DEPARTMENTS, None),
        ("get", _USERS, None),
        ("post", _USERS, {"username": "newbie", "password": _GOOD_PASSWORD}),
        ("put", f"{_USERS}/{person}", _put_body()),
        ("get", f"{_USERS}/{person}/departments", None),
        ("put", f"{_USERS}/{person}/departments", []),
    ]
    for method, path, payload in calls:
        response = _send(api, method, path, payload)
        assert response.status_code == 200, (method, path, response.text)
        body = response.json()
        assert body["success"] is True
        assert body["data"], (method, path)


def test_each_endpoint_returns_exactly_its_documented_keys(api: _Api) -> None:
    """七枚端点的键集逐字对拍（不多一格、不少一格）。

    多出来的一格比少一格更难查：`docs/api.md` 的字段表按运行时键集对拍，所以「顺手多回显
    `email_digest`」在文档那侧是**同步的**（人会把它抄进契约），只有这一处挡得住。
    """
    person = api.seed_person()
    _send(api, "put", f"{_USERS}/{person}/departments", [api.world.root_dept_id])

    created = _data(_send(api, "post", _DEPARTMENTS, {"name": "键集组"}))
    listed = _data(_send(api, "get", _DEPARTMENTS))
    users = _data(_send(api, "get", _USERS))
    made = _data(_send(api, "post", _USERS, {"username": "keyset", "password": _GOOD_PASSWORD}))
    replaced = _data(_send(api, "put", f"{_USERS}/{person}", _put_body()))
    view = _data(_send(api, "get", f"{_USERS}/{person}/departments"))
    change = _data(_send(api, "put", f"{_USERS}/{person}/departments", []))

    assert set(created) == _KEYS["department_change"]
    assert {frozenset(row) for row in listed["departments"]} == {
        frozenset(_KEYS["department_entry"])
    }
    assert {frozenset(row) for row in users["users"]} == {frozenset(_KEYS["user_entry"])}
    assert set(made) == _KEYS["user_change"]
    assert set(replaced) == _KEYS["user_change"]
    assert set(view) == _KEYS["membership_view"]
    assert {frozenset(row) for row in view["departments"]} == {frozenset(_KEYS["membership_row"])}
    assert set(change) == _KEYS["membership_change"]


def test_the_pii_columns_reach_no_roster_response(api: _Api) -> None:
    """三列 PII 填上之后，任何一枚名册响应的**序列化文本**里都搜不到它们。

    扫文本而不是扫键名：`_user_row` 少写一格与「把摘要改名塞进 `display_name`」在键集对拍上
    是两种形状，后者只有搜文本才抓得到。
    前置那句是必需的：`seed_pii` 走的是裸 `update()`，静默失败时后面五发全绿而库里根本没有值。
    """
    person = api.seed_person()
    api.seed_pii(person)
    api.seed_pii(api.world.admin_id)
    assert set(api.pii_of(person)) == set(_PII_MARKERS.values())

    bodies = [
        _send(api, "get", _USERS),
        _send(api, "post", _USERS, {"username": "leak", "password": _GOOD_PASSWORD}),
        _send(api, "put", f"{_USERS}/{person}", _put_body()),
        _send(api, "get", f"{_USERS}/{person}/departments"),
        _send(api, "put", f"{_USERS}/{person}/departments", []),
    ]
    for response in bodies:
        assert response.status_code == 200, response.text
        blob = json.dumps(response.json(), ensure_ascii=False)
        for marker in _PII_MARKERS.values():
            assert marker not in blob
        assert "digest" not in blob


# ---------------------------------------------------------------------- 必填无默认（口径二）


@pytest.mark.parametrize("missing", ["display_name", "role", "status", "primary_dept_id"])
def test_the_put_body_needs_every_one_of_its_four_fields(api: _Api, missing: str) -> None:
    """缺一格 ⇒ 422，且**库里那一格没被任何默认值写过**（前后两读逐字相等）。

    只断 422 挡不住「pydantic 先填默认、校验排在写之后」：那一发同样红在状态码上，
    而 `status` 已经被写成 `active`。所以这里先把 `status` 真改成 `left`——
    默认值漏进来时它会变回 `active`，那是权限与凭据两族同时的后果。
    """
    person = api.seed_person()
    _send(api, "put", f"{_USERS}/{person}", _put_body(display_name="离职的张三", status="left"))
    before = api.world.user_row(person)
    assert api.status_of(person) == UserStatus.LEFT.value  # 前置真落库，否则下一句是空断言

    response = _send(api, "put", f"{_USERS}/{person}", _without(_put_body(), missing))

    assert response.status_code == 422
    assert _codes(response) == "validation_failed"
    assert _problem_fields(response) == [f"body.{missing}"]
    assert api.world.user_row(person) == before
    assert api.status_of(person) == UserStatus.LEFT.value


def test_two_cells_are_required_and_nullable_are_the_other_two(api: _Api) -> None:
    """`role: null` / `status: null` 是 422，`display_name: null` / `primary_dept_id: null` 是 200。

    **必填**与**可空**是两件事（口径二），而它们的坏形状是同一条：有人给 `role` 补一个
    `| None` 让界面少判一次。那一步在语义上把 PUT 改成了 PATCH——「不改」在这一形状里
    本来不存在，补上 null 等于凭空造出第三种意图。
    """
    person = api.seed_person()
    for cell in ("role", "status"):
        response = _send(api, "put", f"{_USERS}/{person}", _put_body(**{cell: None}))
        assert response.status_code == 422, cell
        # 断**出处**而不只断 422：`role` 若被改成可空，`None` 会过 pydantic、进服务层再撞
        # 「role 只能是…」那一发——同样是 422，但没有 `meta`。只比状态码时这一坏形正好被顶替掉
        # （变异 M4 实测：`role: UserRole | None = None` 时本发仍绿，靠的就是补这一句）。
        assert _problem_fields(response) == [f"body.{cell}"], cell

    assert _send(api, "put", f"{_USERS}/{person}", _put_body()).status_code == 200


def test_the_post_defaults_role_to_member_without_touching_the_role_gate(api: _Api) -> None:
    """省略 `role` 建号 ⇒ 200 且 `role == "member"`；**`kb_admin` 显式要 super_admin ⇒ 403**。

    钉的是那句「默认值是承重的」：它不是「客户端没填就不设」，而是「没填时这一发不需要过
    `require_role_admin`」（`users.py:_gate_role_change` 那句 `is not _DEFAULT_ROLE`）。
    两半各挡一种坏法：改成 `role: UserRole | None = None` 会让默认那一发撞角色闸（前半红）；
    把角色闸摘掉会让后半从 403 变 200，而 `kb_admin` 能建 `super_admin` 的下场不是报错，
    是多了一个谁也管不了的人。后半顺带断 `kb_admin` 自己那行没被改——
    「越权失败」与「越权成功但把自己降了级」在审计回看里是三件事。
    """
    default = _send(api, "post", _USERS, {"username": "plain", "password": _GOOD_PASSWORD})
    assert default.status_code == 200
    assert _data(default)["role"] == UserRole.MEMBER.value

    escalated = _send(
        api,
        "post",
        _USERS,
        {"username": "bossy", "password": _GOOD_PASSWORD, "role": "super_admin"},
    )
    assert escalated.status_code == 403
    assert _codes(escalated) == "permission_denied"
    assert api.world.user_row(api.world.admin_id)[2] == UserRole.KB_ADMIN.value


# ---------------------------------------------------------------------- 两侧形状闸的话术差


@pytest.mark.parametrize("cell", ["role", "status"])
def test_pydantic_refuses_what_the_service_layer_would_normalize(api: _Api, cell: str) -> None:
    """`" Super_Admin "` 在 HTTP 侧 422，而服务层会 strip + lower 收下——这不是矛盾。

    这一发同时钉**话术与不回显原值**：pydantic 那一侧是 `"请求参数校验失败"` +
    `meta.problems=[{field, reason}]`，且 `core/errors.py` 明写「不回传收到的原始值」；
    服务层那一侧自拼一句、**没有 `meta`**。断到这一层，将来有人「统一两侧文案」会红在
    这里，而不是悄悄把服务层那层摘掉。
    """
    person = api.seed_person()
    value = " Super_Admin " if cell == "role" else " Active "
    response = _send(api, "put", f"{_USERS}/{person}", _put_body(**{cell: value}))

    assert response.status_code == 422
    assert response.json()["error"]["message"] == "请求参数校验失败"
    assert _problem_fields(response) == [f"body.{cell}"]
    assert value not in json.dumps(response.json(), ensure_ascii=False)


def test_the_service_layer_gate_is_still_reachable_and_says_another_sentence(api: _Api) -> None:
    """不经 pydantic 的那一发：服务层收到 `"overlord"` 仍 422，且话术不是 pydantic 那句。

    上一发的**另一半**——它证明服务层那层没被摘掉。写法走直调（步 D' 的 CLI 形状），
    值取一个只有服务层会拒的串。断「点名合法取值」的**开头**而不是整句：
    `_unknown_member` 的判据是让管理员少翻源码，逐字抄那句话会让下一次改文案红在这里，
    而文案本来就该改。
    """
    from kb.core.errors import ValidationError

    with api.factory() as session:
        with pytest.raises(ValidationError) as raised:
            users_module.create_user(
                session,
                tenant_id=api.world.tenant_id,
                operator_id=api.world.super_id,
                username="cli-shape",
                password=_GOOD_PASSWORD,
                role="overlord",
            )
        session.rollback()

    message = str(raised.value)
    assert message.startswith("role 只能是 ")
    assert "overlord" in message
    assert "请求参数校验失败" not in message


# ---------------------------------------------------------------------- 归属那一枚的体形状


def test_the_membership_body_is_a_bare_list_not_an_object(api: _Api) -> None:
    """`PUT /v1/users/{id}/departments` 收裸数组，`{"department_ids": [...]}` 恒 422。

    这是本文件现量出来的**契约事实**（不是设计选择）：`department_ids` 是该端点唯一的
    `Body` 参数，FastAPI 因此不给它套对象壳。它必须有用例钉着，理由有两层：
    (a) `docs/api.md` 的请求形状若照其它端点写成对象，照抄的人只会拿到一句
    `"Input should be a valid list"`，而那句话不点名「体应该是数组」；
    (b) 若有人日后加第二个 `Body` 参数（比如 `operator_id`），体形状会**静默翻回对象**——
    那是同一枚端点两种可达请求形状，而界面上线才炸。这一发让那次改动当场红。
    """
    person = api.seed_person()
    wrapped = _send(api, "put", f"{_USERS}/{person}/departments", {"department_ids": []})

    assert wrapped.status_code == 422
    assert _problem_fields(wrapped) == ["body"]
    assert _send(api, "put", f"{_USERS}/{person}/departments", []).status_code == 200


def test_an_over_long_membership_list_is_refused_before_any_write(api: _Api) -> None:
    """101 个部门坐标 ⇒ 422（`field="body"`，顶层那一格），且库里一条边都没动。

    上界的理由不是「客户端不守规矩」而是**逐条 savepoint 让列表长度直接等于语句条数**
    （`memberships._apply_edges`）。断「零写入」而不只断 422：把 `max_length` 挪进服务层
    也算「拦住了」，而那时 DELETE 已经在库里跑过一轮——那才是真丢数据。
    """
    person = api.seed_person()
    _send(api, "put", f"{_USERS}/{person}/departments", [api.world.root_dept_id])
    before = api.world.edges(person)

    response = _send(
        api, "put", f"{_USERS}/{person}/departments", list(range(1, _MEMBERSHIP_MAX + 2))
    )

    assert response.status_code == 422
    assert _problem_fields(response) == ["body"]
    assert api.world.edges(person) == before


def test_the_membership_bound_itself_is_not_a_shape_error(api: _Api) -> None:
    """边界值 100 个元素**不被 pydantic 挡**（上界写歪成 99 时上一发照旧绿）。

    这一发不断 200：那 100 个 id 在库里大多不存在，过完形状闸之后由
    `require_live_departments` 判 422——那是服务层的账。所以断的恰好是**两侧不同形**那一件：
    红话不在 pydantic 侧（`meta` 缺席 ⇒ `_problem_fields` 返回空表），而消息点名了字段。
    这一发同时是上一发的对照：同样的 422，一个有 `meta` 一个没有。
    """
    person = api.seed_person()
    response = _send(
        api, "put", f"{_USERS}/{person}/departments", list(range(1, _MEMBERSHIP_MAX + 1))
    )

    assert response.status_code == 422
    assert _problem_fields(response) == []
    assert "department_ids" in response.json()["error"]["message"]


@pytest.mark.parametrize("bad", [[True], ["1"], [1.5], [None], [[1]], [0], [-3]])
def test_membership_elements_must_be_plain_positive_integers(api: _Api, bad: list[Any]) -> None:
    """元素级形状：`[true]` / `["1"]` / `[1.5]` / `[0]` ⇒ 422（`field="body.0"`）且库里零边。

    元素走 `api/fields.py:RequestId`（`strict=True` + `gt=0`）。宽松模式实测会把 `true` 静默
    变成 `1`、把 `"1"` 收成 `1`——那一发过了 pydantic 之后由服务层 `positive_id` 兜住，
    所以这一族在 HTTP 侧断的是**没进服务层**（库里零边）。
    `[0]` 与 `[-3]` 是同一枚注解的另一半：少了 `gt=0`，服务层会收到一次 `positive_id` 的
    422——同码不同句，且多跑一句查询，而「0 在 SQL 里合法、在坐标上不合法」这件事就此
    只在深处说话。
    字段名断 `body.0` 而不是 `body`：顶层与元素是两种坏法，混成一个字段名的信封让界面
    没法把红话回指到那一行输入框。
    """
    person = api.seed_person()
    response = _send(api, "put", f"{_USERS}/{person}/departments", bad)
    assert response.status_code == 422, bad
    assert _problem_fields(response) == ["body.0"]
    assert api.world.edges(person) == ()


@pytest.mark.parametrize("path", [_DEPARTMENTS, _USERS])
@pytest.mark.parametrize("page_size", [0, -1, _PAGE_SIZE_MAX + 1])
def test_the_page_size_bounds_are_checked_on_both_list_endpoints(
    api: _Api, path: str, page_size: int
) -> None:
    """`page_size` 的两侧边界：`ge=1` 与 `le=500`。

    这一格会进 `limit()`，是「唯一一个由调用方决定的成本项」（常量注释）。
    两枚列表端点参数化在一起：它们是同一条口径的两处副本，各写一份早晚会漂。
    顺带断默认值那一发仍 200，挡住「把默认写坏成 0」——那会让两枚列表端点恒空。
    """
    assert _send(api, "get", path).status_code == 200
    bad = api.client.get(f"{path}?page_size={page_size}", headers=api.as_admin())
    assert bad.status_code == 422, (path, page_size)
    assert _problem_fields(bad) == ["query.page_size"]


@pytest.mark.parametrize("path", [_DEPARTMENTS, _USERS])
@pytest.mark.parametrize("cursor", ["0", "-1", str(BIGINT_SIGNED_MAX + 1)])
def test_a_cursor_coordinate_out_of_range_is_422_not_500(api: _Api, path: str, cursor: str) -> None:
    """游标越界：0 与负数被 `gt=0` 挡，超过 BIGINT 上界被 `le=` 挡。

    上界那一发不是形式主义：放过去不是 422 而是绑定期越界（`rules/http-entry.md` 的
    `BIGINT_SIGNED_MAX` 一节记着「`2**70` 在 SQLite 绑定期抛 `OverflowError` ⇒ 用户侧 500」
    那条实测）。
    写成查询串而不是 JSON——这两个是 **query 参数**，`api/fields.py` 末段那条
    「顶层标 Body、元素标 Field」的规则在这里不适用；两族用例各测一处位置，别互相抄。
    """
    response = api.client.get(f"{path}?after_id={cursor}", headers=api.as_admin())
    assert response.status_code == 422, (path, cursor)
    assert _problem_fields(response) == ["query.after_id"]


@pytest.mark.parametrize("user_id", ["0", "-1", str(BIGINT_SIGNED_MAX + 1), "abc", "1.5"])
def test_a_path_coordinate_out_of_shape_is_422_not_500(api: _Api, user_id: str) -> None:
    """路径里的用户坐标：同一条上下界（`UserIdPath`），且**不带 `strict=True`**。

    与 `api/fields.py:DocumentIdPath` 同一条取舍：路径值永远是字符串，带 strict 会让
    **一切合法请求恒 422**（fastapi 0.165.2 的实测记在那份文件里）。所以这里 `"abc"` 与
    `"1.5"` 靠 int 解析红，而 `"7"` 是绿的。
    两枚写端都打：`PUT /v1/users/{id}` 与 `PUT .../departments` 共用 `UserIdPath`，
    各自都可能被「顺手换成 `RequestId`」（带 strict）而恒不可用——两枚的体形状不同形
    （对象 / 裸数组），所以各带自己那一枚合法体。
    带合法体是有意的：不带体时「缺体」与「路径坏」都红在 422，用例分不清拦住了什么。
    """
    for tail, payload in (("", _put_body()), ("/departments", [])):
        response = _send(api, "put", f"{_USERS}/{user_id}{tail}", payload)
        assert response.status_code == 422, (user_id, tail)
        assert _problem_fields(response) == ["path.user_id"]


# ---------------------------------------------------------------------- is_primary 是渲染期推导


def test_the_membership_view_derives_is_primary_from_the_user_column(api: _Api) -> None:
    """主部门**不在归属集合里**时，视图每行 `is_primary` 都是 False，而边表那一列也全 False。

    这是 `memberships.py` 口径一那句「列零读者」与「界面看得见主部门」同时成立的兑现形状：
    旗子跟着 `user.primary_dept_id` 现推，而两者此刻没有交集。两半都要——只断视图那一半，
    挡不住「有人开始镜像那一列」（边表全 True 而视图照旧 ⇒ 只有 `is_primary_column` 会红）。
    """
    person = api.seed_person()
    _send(api, "put", f"{_USERS}/{person}", _put_body(primary_dept_id=api.world.other_dept_id))
    _send(
        api,
        "put",
        f"{_USERS}/{person}/departments",
        [api.world.root_dept_id, api.world.child_dept_id],
    )

    view = _data(_send(api, "get", f"{_USERS}/{person}/departments"))
    assert view["primary_dept_id"] == api.world.other_dept_id
    assert [row["is_primary"] for row in view["departments"]] == [False, False]
    assert api.world.is_primary_column(person) == (False, False)

    _send(api, "put", f"{_USERS}/{person}/departments", [api.world.other_dept_id])
    flagged = _data(_send(api, "get", f"{_USERS}/{person}/departments"))
    assert [row["is_primary"] for row in flagged["departments"]] == [True]
    assert api.world.is_primary_column(person) == (False,)


def test_moving_the_primary_department_moves_the_flag_without_touching_the_edges(api: _Api) -> None:
    """改主部门 ⇒ 视图里 `is_primary` 跟着换人，**而归属集合逐字不变**。

    「真值来源只有一处」的兑现证明。若有人把 `is_primary` 改成从边表读，这一发会红在
    「移动了主部门而边没动 ⇒ 旗子没动」。反方向（改边不动旗子）由上一发与
    `test_roster_memberships.py` 那一族钉。
    """
    person = api.seed_person()
    _send(api, "put", f"{_USERS}/{person}", _put_body(primary_dept_id=api.world.root_dept_id))
    _send(
        api,
        "put",
        f"{_USERS}/{person}/departments",
        [api.world.root_dept_id, api.world.child_dept_id],
    )
    edges_before = api.world.edges(person)

    moved = _send(
        api, "put", f"{_USERS}/{person}", _put_body(primary_dept_id=api.world.child_dept_id)
    )
    view = _data(_send(api, "get", f"{_USERS}/{person}/departments"))

    assert moved.status_code == 200
    assert api.world.edges(person) == edges_before
    assert [row["department_id"] for row in view["departments"]] == list(edges_before)
    assert [row["is_primary"] for row in view["departments"]] == [False, True]


def test_clearing_edges_leaves_the_primary_visible_as_an_asymmetry(api: _Api) -> None:
    """清空归属之后 `primary_dept_id` **仍在回执里**，而它不在 `department_ids` 中。

    口径五那条不对称（清归属不等于收权）在 HTTP 面的唯一可见形状。断的是**账面可读**：
    `primary_dept_id` 若被省掉或恒填 null，界面就没有任何东西提示「他还看得到那个部门的文档」。
    """
    person = api.seed_person()
    _send(api, "put", f"{_USERS}/{person}", _put_body(primary_dept_id=api.world.root_dept_id))
    _send(api, "put", f"{_USERS}/{person}/departments", [api.world.root_dept_id])

    change = _data(_send(api, "put", f"{_USERS}/{person}/departments", []))

    assert change["department_ids"] == []
    assert change["removed"] == [api.world.root_dept_id]
    assert change["primary_dept_id"] == api.world.root_dept_id


# ---------------------------------------------------------------------- 身份来源与租户边界


def test_the_operator_comes_from_the_headers_not_the_body(api: _Api) -> None:
    """体里塞 `operator_id`，两头各钉一半：member 借管理员的 id **不生效**（仍 403），
    管理员被塞进 member 的 id 也**不背锅**（仍 200）。

    口径一在本层的兑现形状。选 `POST /v1/departments` 而不是归属那一枚做载体：后者的体是
    裸数组，**无处可塞**——那本身就是「体里带不上操作人」的一种兑现，但它证明不了「没人读」,
    只能证明「形状不允许」。对象体的端点才是这一族的射程。
    FastAPI 默认丢弃未声明的体字段，所以这两发钉的是「**没有**人把这格接进签名」。
    一旦接进去，前半从 403 变 200，而后半的部门会挂到别人名下——而它是本包唯一的追溯来源
    （`user.role` 的第一个写者，今天没有审计表承接，见 `users.py` 模块头第七条）。
    """
    smuggled = _send(
        api,
        "post",
        _DEPARTMENTS,
        {"name": "借来的", "operator_id": api.world.admin_id},
        headers=api.headers(api.world.member_id),
    )
    assert smuggled.status_code == 403
    assert _codes(smuggled) == "permission_denied"

    reversed_ = _send(
        api,
        "post",
        _DEPARTMENTS,
        {"name": "顶名的", "operator_id": api.world.member_id},
    )
    assert reversed_.status_code == 200, reversed_.text
    assert _data(reversed_)["result"] == "created"


def test_no_header_is_401_and_a_forged_id_is_403(api: _Api) -> None:
    """不带身份头 ⇒ 401 `unauthorized`；带一个库里没有的 `x-user-id` ⇒ 403 `permission_denied`。

    这一发护的是 `trusted_headers` 这一档**自己**：名册端点全依赖 `ActorDep`，接缝写歪
    （缺头时回默认租户 / 用户）会在 HTTP 面变成「匿名也能读组织结构」。
    两码**不合并**是 `api/identity.py` 定案（「缺头」说客户端没带，「查无此人」说带了但不认）；
    后者与 `services/retrieval/principals.py:_unknown_user` 逐字同句以便 user id 不可枚举。
    """
    anonymous = api.client.get(_USERS)
    assert anonymous.status_code == 401
    assert _codes(anonymous) == "unauthorized"

    forged = api.client.get(_USERS, headers=api.headers(999_999))
    assert forged.status_code == 403
    assert _codes(forged) == "permission_denied"


@pytest.mark.parametrize("role_cell", ["member_id", "auditor_id", "dept_admin_id"])
def test_the_roster_gate_rejects_every_role_outside_the_allow_list(
    api: _Api, role_cell: str
) -> None:
    """三档非放行角色打**同一枚**写端 ⇒ 403，且话术逐字同 `guards` 那一枚常量。

    与 `test_roster_memberships.py` 那族参数化同形但不同层：那边证服务层放行集，
    这边证端点没悄悄补一层「先读后判」的分支（那会把 403 变成 404/422——
    对越权者来说「这个人存在」就是一次枚举）。
    打的是**写端**：读端今天刻意不设角色闸（下一族用例钉这件事），拿读端测这一族会得 200。
    """
    person = api.seed_person()
    response = _send(
        api,
        "put",
        f"{_USERS}/{person}/departments",
        [api.world.root_dept_id],
        headers=api.headers(getattr(api.world, role_cell)),
    )
    assert response.status_code == 403
    assert response.json()["error"]["message"] == _NOT_ROSTER_ADMIN_MESSAGE


def test_a_foreign_tenant_actor_gets_the_same_404_as_an_absent_id(api: _Api) -> None:
    """别家租户的管理员**带着自己租户的头**打本租户的人 ⇒ 404「用户不存在」，与不存在的 id 同句。

    这里必须是「自己的租户头 + 别人的 user id」，不能是「别人的租户头 + 别人的 user id」：
    后者在 `api/identity.py` 那一层就吃 403（租户自洽判据），根本走不到服务层，
    于是这一发证的是接缝而不是 `resolve_user` 的租户谓词——**两句合成一句就测不到谓词**。
    漏掉 `tenant_id` 谓词的下场是 200 并交出别人的归属集合，一枚 id 探针。
    """
    person = api.seed_person()
    foreign = api.headers(api.world.foreign_admin_id, api.world.other_tenant_id)
    sentences: set[str] = set()
    for target in (person, 999_999):
        response = api.client.get(f"{_USERS}/{target}/departments", headers=foreign)
        assert response.status_code == 404, target
        assert _codes(response) == "not_found"
        sentences.add(response.json()["error"]["message"])
    assert sentences == {"用户不存在"}


def test_a_list_endpoint_never_returns_the_other_tenants_rows(api: _Api) -> None:
    """两枚列表端点按头里的租户过滤，而**读端确实不设角色闸**（member 拿到 200 全量）。

    两半都要写：只断「看不到别家」挡不住「顺手给读端加一道角色闸」——那是本仓明确记为
    **判定而非漏设**的一格（canonical 在 `services/roster/departments.py:list_departments`
    与 `memberships.py:read_user_departments`）。所以这里断 member 拿 200 且集合是本租户全量：
    日后收紧那一次改动必须先红在这里，而不是靠人在 `docs/api.md` 里改一句话。
    """
    foreign_dept = rs.make_department_row(
        api.world, "别家的组", tenant_id=api.world.other_tenant_id
    )

    as_member = api.client.get(_DEPARTMENTS, headers=api.headers(api.world.member_id))
    assert as_member.status_code == 200
    ids = {row["department_id"] for row in _data(as_member)["departments"]}
    assert ids == {api.world.root_dept_id, api.world.child_dept_id, api.world.other_dept_id}
    assert foreign_dept not in ids

    names = {row["username"] for row in _data(_send(api, "get", _USERS))["users"]}
    assert "alien" not in names
    assert "alice" in names


# ---------------------------------------------------------------------- 分页 meta


@pytest.mark.parametrize(
    ("path", "key", "id_key"),
    [(_DEPARTMENTS, "departments", "department_id"), (_USERS, "users", "user_id")],
)
def test_both_list_endpoints_walk_the_cursor_to_the_end(
    api: _Api, path: str, key: str, id_key: str
) -> None:
    """游标翻页：`meta` 恰好两格、`next_after_id` 恒为本页末行，且**能走完**、id 不重复。

    三条各挡一种坏法：(a) `next_after_id` 不是本页最后一行 ⇒ 跳着读会漏行；
    (b) 相邻两页出现重复 id ⇒ 游标谓词写成了 `>=`；(c) 翻页不终止 ⇒ `has_more` 恒真。
    **`next_after_id` 与 `has_more` 是两个独立事实**（本文件现量）：`next_after_id` 只说
    「本页最后一行是谁」，空页才是 `null`——最后一页 `has_more=false` 时它**仍然非空**。
    写成「末页两格一起归零」的用例会红在正确的代码上；界面若据此判「读完了」，
    在只有一页的租户里就永远拿不到游标。归零的语义只在空页那一侧，见下一发用例。
    """
    seen: list[int] = []
    cursor: int | None = None
    for _ in range(20):
        query = f"{path}?page_size=2" + (f"&after_id={cursor}" if cursor is not None else "")
        response = api.client.get(query, headers=api.as_admin())
        assert response.status_code == 200, response.text
        body = response.json()
        assert set(body["meta"]) == {"has_more", "next_after_id"}
        rows = body["data"][key]
        assert rows, f"{path} 在 has_more 之前就先空了"
        seen.extend(int(row[id_key]) for row in rows)
        assert body["meta"]["next_after_id"] == seen[-1]
        if not body["meta"]["has_more"]:
            break
        cursor = int(body["meta"]["next_after_id"])
    else:  # pragma: no cover - 翻页不终止就是 bug，这里要它响
        pytest.fail(f"{path} 的游标没有终止")
    assert len(seen) == len(set(seen))


def test_an_empty_page_still_carries_the_meta_envelope(api: _Api) -> None:
    """游标推到所有行之后：`data` 里是空列表而**不是 `null`**，`meta` 两格在场且归零。

    空集合写成 `null` 会让界面自己判空，而契约里那一格从此有两种形状。
    `documents` 那一族是全仓第一个带 `meta` 的成功体（步 AB），名册这两枚抄的是同一形状。
    这一发是上一发那句「归零只在空页」的另一半：这里 items 为空，游标才回落成 `null`。
    """
    last = max(api.world.root_dept_id, api.world.child_dept_id, api.world.other_dept_id)
    response = api.client.get(f"{_DEPARTMENTS}?after_id={last}", headers=api.as_admin())

    assert response.status_code == 200
    assert response.json()["data"]["departments"] == []
    assert response.json()["meta"] == {"has_more": False, "next_after_id": None}


# ---------------------------------------------------------------------- 停权撤销在 HTTP 面的读数


def test_a_stopping_status_reports_zero_active_sessions(api: _Api) -> None:
    """`status=left` 同批撤掉现役会话，回执 `sessions_still_active == 0`。

    这是 2026-12-16 那笔裁定（停权 ⇒ 拒登 + 撤销现役会话）在**名册写侧**的对外读数。
    断 0 而不是断「变小」：撤销之后再回读，非 0 意味着窗口里又有人登进来了。
    **第三档「非 0」在本文件拿不出来**——`TestClient` 在同一台 SQLite 文件库上串行，
    制造不出「撤销与登录同时」的形状。台账步 B' 风险 R3 只写了判据、未量交错，
    别把这三档读成「竞态已排除」。
    """
    person = api.seed_person()
    _issue_session(api, person)

    response = _send(api, "put", f"{_USERS}/{person}", _put_body(status=UserStatus.LEFT.value))

    assert response.status_code == 200
    assert _data(response)["sessions_still_active"] == 0
    assert api.status_of(person) == UserStatus.LEFT.value
    revoked = api.world.sessions_of(person)
    assert len(revoked) == 1
    assert revoked[0][0] is not None


def test_an_active_status_reports_null_because_it_revoked_nothing(api: _Api) -> None:
    """写完仍是 `active` ⇒ `sessions_still_active` 是 `null`，而那张现役票**没被撤**。

    `null` 与 `0` 是两种事实：前者说「这一发没做撤销」，后者说「清干净了」。
    合成一档（恒 0 或恒 null）就把「我没停他的权」与「我停了但一张都没撤掉」折成同一句话，
    而这两种在下一次排查时动的旋钮完全不同（规矩 10「码之间不许互相顶替」的同一取向）。
    """
    person = api.seed_person()
    _issue_session(api, person)

    response = _send(api, "put", f"{_USERS}/{person}", _put_body(display_name="改了个名"))

    assert response.status_code == 200
    assert _data(response)["sessions_still_active"] is None
    assert api.world.sessions_of(person) == ((None, None),)


def test_a_self_demotion_is_409_and_the_actor_keeps_his_role(api: _Api) -> None:
    """管理员 PUT **自己**降到 member ⇒ 409，且角色列没动。

    这一发在 HTTP 面存在而不是只住在服务层用例里，理由是一条端点级的坏法：若端点从请求体
    取 `operator_id`（口径一那格），`_refuse_self_change` 的 `operator_id != user_id` 就永远
    成立，自我降级会安静地成功，而整个租户从此**再没有人能满足 `require_role_admin`**
    （恢复它要直接写 MySQL）。所以这里让操作者就是被改的那个人——形状与漏洞只隔一格。
    """
    response = _send(
        api,
        "put",
        f"{_USERS}/{api.world.admin_id}",
        _put_body(role=UserRole.MEMBER.value),
    )
    assert response.status_code == 409
    assert _codes(response) == "conflict"
    assert api.world.user_row(api.world.admin_id)[2] == UserRole.KB_ADMIN.value


# ---------------------------------------------------------------------- 作业层与口令策略


def test_replacing_memberships_queues_no_job(api: _Api) -> None:
    """PUT 归属之后 `ingest_job` 计数不变——「不派 ACL 作业」在 HTTP 面的兑现。

    服务层那一族钉的是「本模块不 import `workers/`」（源码形状），这一发钉的是「一次真请求
    之后队里没有新行」（后果）。两边都要：`services/acl/grants.py` 那侧的**相反**判定
    （写完必须同事务排一条 `ACL_RECOMPUTE`）住在同一条链上，抄错方向的红话只有这条计数点名。
    读 `ingest_job` 走 `func.count()` 而不是取实体：枚举列 `status` / `kind` 不在射程内，
    整实体读会把规矩 11 那一族的两种坏法凭空引进来。
    `added` 那句顺带钉**返回的是回读**而不是请求回显：把请求列表原样还回去，
    在「savepoint 吞掉一条撞键边」的形状下账面自洽而内容不对（口径与 `memberships.py` 一致）。
    """
    person = api.seed_person()
    before = api.job_count()

    response = _send(
        api,
        "put",
        f"{_USERS}/{person}/departments",
        [api.world.root_dept_id, api.world.child_dept_id],
    )

    assert response.status_code == 200
    assert _data(response)["added"] == [api.world.root_dept_id, api.world.child_dept_id]
    assert api.job_count() == before


@pytest.mark.parametrize(
    ("password", "hashed", "meta_field"),
    [
        ("tiny", 0, None),  # 下界：过 pydantic（`min_length=1`），在服务层 422
        ("x" * 600, 0, "body.password"),  # 上界：在 pydantic 就红
    ],
    ids=["too_short", "too_long"],
)
def test_both_password_bounds_refuse_and_neither_costs_a_hash(
    api: _Api,
    monkeypatch: pytest.MonkeyPatch,
    password: str,
    hashed: int,
    meta_field: str | None,
) -> None:
    """两侧口令上/下界**都有**，而拒绝的出处不同形，且两侧都零次 scrypt。

    三个判定各钉一件事：
    1. 两侧都有——上界只在登录侧写、建号侧不写，就会「我们自己建出一个永远登不进来的账号，
       而两处都不报错」（`core/credentials.py` 那格记着这条迁移原因）。
    2. 出处不同形（`meta_field`）：下界走服务层 ⇒ 没有 `meta`；上界走 pydantic ⇒ 有。
       合并成一枚校验器就把这条差别抹掉，而差别本身是「策略归服务层、形状归 pydantic」的证据。
    3. 零次 scrypt——数调用次数而不是只断状态码：过短那一发不是省 CPU 的优化，是不让一个
       注定被拒的请求付 74ms。一旦有人把长度判定挪到 `_insert_user` 之后，状态码那侧全绿。

    monkeypatch 打在 `users_module` 而不是 `credentials` 上：`users.py` 用的是
    `from ..credentials import hash_password` 的**模块名绑定**，打在源头不会生效
    （而「打在源头也绿」正是这一族最容易自我安慰的假闸）。
    """
    calls: list[str] = []
    monkeypatch.setattr(users_module, "hash_password", _sink(calls))

    response = _send(api, "post", _USERS, {"username": "pw", "password": password})

    assert response.status_code == 422
    assert _codes(response) == "validation_failed"
    assert len(calls) == hashed
    if meta_field is None:
        assert str(_PASSWORD_MIN) in response.json()["error"]["message"]
        assert _problem_fields(response) == []
    else:
        assert _problem_fields(response) == [meta_field]


def test_a_duplicate_username_is_200_already_and_the_password_is_never_compared(
    api: _Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    """同名再建一次 ⇒ 200 + `result="already"`，**零次** scrypt，且交回的是库里那一行。

    「不比口令」是这一枚端点唯一能被写歪成账号-口令预言机的地方（`users.py` 那条注释点名）。
    所以这里数的是散列调用次数而不是只断 `already`：一旦有人「顺手验一下口令对不对再回
    already」，状态码与 `result` 都照旧，只有次数会响。
    计数只在第二次请求之前清零——第一次建号**本来就要**散列一次，把它算进来这条判据就废了。
    第二句断「回显的是库里那一行而不是请求值」——命中已存在时把请求里的 `display_name`
    还回去，调用方就以为他那次提交生效了（`departments.py` 口径三同一族形状）。
    """
    calls: list[str] = []
    monkeypatch.setattr(users_module, "hash_password", _sink(calls))
    made = _data(_send(api, "post", _USERS, {"username": "dup", "password": _GOOD_PASSWORD}))
    calls.clear()

    again = _send(
        api,
        "post",
        _USERS,
        {"username": "dup", "password": "another-good-password", "display_name": "别名"},
    )

    assert again.status_code == 200
    body = _data(again)
    assert body["result"] == "already"
    assert body["user_id"] == made["user_id"]
    assert body["display_name"] == made["display_name"]
    assert calls == []


# ---------------------------------------------------------------------- 源码闸（口径四）


def _source_tree() -> ast.Module:
    return ast.parse(Path(roster_module.__file__).read_text(encoding="utf-8"))


def test_no_endpoint_declares_a_response_status_code() -> None:
    """AST 判据：本模块**没有** `status_code=`，也没有字面 201。

    口径四「成功码恒 200、本模块不出现 201」。行为用例只能逐枚断 200，而状态码写在装饰器
    参数里——漏断一枚就漏掉一处，且新加端点不会有人想起要补用例。
    判据走关键字名与整数常量，**不走源码文本**：`"status_code" in text` 会被注释与
    docstring 里的同名说明顶替成假绿（本模块口径段正好提到别的模块写过 `status_code`）。
    """
    tree = _source_tree()
    keywords = {
        keyword.arg
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        for keyword in node.keywords
        if keyword.arg is not None
    }
    assert "status_code" not in keywords

    ints = {
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, int)
    }
    assert 201 not in ints


def test_every_roster_endpoint_takes_the_actor_dependency() -> None:
    """七枚端点函数都带 `@router.*` 装饰器，且签名里有**带注解的** `actor`。

    与 `test_the_operator_comes_from_the_headers_not_the_body` 是一对：那一发证「体里塞不进来」,
    这一发证「没人绕过它」。一条自拼的 `Depends()` 身份读法（不过 `ActorDep` 而直接读 header）
    会同时打掉接缝的顶号判据与 `session` 档那句「带身份头也不作数」——而它在行为用例上
    完全看不出来。判据要求的是**参数名 + 有注解**，不是注解文本：`ActorDep` 是模块级别名，
    按名字匹配字符串会把注释里的同名句子算成命中。
    """
    tree = _source_tree()
    decorated: set[str] = set()
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef):
            continue
        for item in node.decorator_list:
            if (
                isinstance(item, ast.Call)
                and isinstance(item.func, ast.Attribute)
                and isinstance(item.func.value, ast.Name)
                and item.func.value.id == "router"
            ):
                decorated.add(node.name)
    assert decorated == _ENDPOINT_NAMES

    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in _ENDPOINT_NAMES:
            params = {arg.arg: arg.annotation for arg in node.args.args}
            assert "actor" in params, node.name
            assert params["actor"] is not None, node.name
