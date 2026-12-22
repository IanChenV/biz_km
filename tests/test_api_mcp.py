"""MCP 管理端两枚端点的 HTTP 面：信封、键集、闸的次序、以及「连不上也是 200」。

**证明范围**：SQLite 文件库 + `TestClient` + `IDENTITY_SOURCE=trusted_headers`，到**替身级**
（规矩 24）。子进程是真的——本文件有**两发真起进程**（一台写标记后立刻退出的进程），因为
「闸排在子进程之前」这句话在没有子进程可起的夹具上是量不出来的。真百炼、真第三方 server
那一档仍然零读数，与 `docs/progress/p8-round3.md` 格 22 的 D 格限定一致。

服务层那一半（缺席成格、三态 `unused`、归属闭合、快照语义）在 `tests/test_mcp_reads.py`，
本文件不重复——这里证的是**只有经 HTTP 才成立**的东西：信封、路由树、状态码、响应文本里
到底出现了哪些串。

八族断言：

1. **路由与信封**：`/v1/mcp/**` 下恰好两枚路由；成功体恰 `success` + `data` 两键，没有 `meta`
   也没有 `total`。挡的是「把审计那一族的分页抄过来」。
2. **三张键表按字面重写**：`data` 顶层三键、`servers[]` 元素八键、`turn`/`probe` 八键。
   不用 `asdict` 对 `asdict`——那样「渲染函数改成直出」就永远不会红。代价由
   `test_the_frozen_key_tables_still_match_the_value_objects` 偿还。
3. **角色闸（承重）**：四档不够格的角色各打两枚端点，逐发断 **403** 且 **没起子进程**、
   没读业务表、账一字未动。正对照是同一份声明下够格那一发真的起了进程（第 6 族）。
   另钉一条更阴的：不够格的人打**不存在的那台**也得 403 而不是 404——404 是一台枚举器。
4. **404 不回显那串名字**：路径参数是客户端写的，响应体里不许出现它（`errors.py` 把 message
   原样写进体，回显等于一次页面反射）。
5. **409 只在「同一台正被测」时出现**：由测试线程占住 `app.state.mcp_ledger` 那把按台锁，
   再打端点。挡的是两件事——把锁摘掉（本发不会红在 409 上而会起重叠进程），
   以及把 409 折成 200 + 一行（「正在被测」与「连不上」就并成一句了，规矩 10）。
6. **连不上是 200**：那一台的 `verdict=unreachable` 且 `stage` 在场，而 `turn` 栏仍是
   `never_probed`——探针只写自己那一栏，这一条在 HTTP 上再钉一次。
7. **`env` 的值不出现在响应文本里**（整份 JSON 做子串断言，不按字段名扫），而键名在场。
   台账 格 22 §4 点名的第一枚 D 格变异靶在 HTTP 面的执行者。
8. **这是进程级事实**：另一租户的超管读到**同一份**声明（200 且台名逐字相同）。
   `api/mcp.py` 与 `services/mcp/reads.py` 各写了一句「不许静默」，本发是它们的执行者。

另有三枚 AST 负断言（端点侧零角色闸调用、零 `commit()`、零 `asdict`），与 `api/ops.py` 同族。

预期红位置（规矩 24）：本文件在 `src/kb/api/mcp.py` 存在之前应当**整文件红在收集期**
（`ModuleNotFoundError: kb.api.mcp`）。第 3、5 两族的红位置是 `assert not api.spawn_seen()`
那一行（进程起了说明闸排在它之后）；第 6 族的红位置是 **反向**的 `assert api.spawn_seen()`
（标记文件不在说明声明里的 argv 压根没被执行，那多半是本文件夹具的问题而不是被测代码的问题）。
"""

from __future__ import annotations

import ast
import json
import sys
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from starlette.responses import Response
from starlette.testclient import TestClient

import factories as f
import kb.db.models  # noqa: F401  # 登记全部模型，否则 create_all 漏表
import roster_support as rs
from kb.core.config import Settings
from kb.core.db_sync import build_session_factory
from kb.db.base import Base
from kb.db.models import Tenant
from kb.main import create_app
from kb.services.mcp import SOURCE_TURN, McpLedger, McpServerRead, McpSourceRead

LIST_PATH = "/v1/mcp/servers"
PROBE_NAME = "crm"

#: `env` 的值。出现在响应任何一处都是一次凭据外流（`api/mcp.py` 口径三）。
SENTINEL_VALUE = "sk-live-4f7c1d8e2b6a"
SENTINEL_KEY = "MCP_DEMO_TOKEN"

#: 配置里没有的那台的名字。**它不许回显**——见第 4 族。
GHOST_NAME = "zznotdeclared"

#: 本端点一概不读的表。用来判「读端顺手 join 了一张业务表」——`_COMMIT_QUOTA` 只数提交，
#: 那种漂移在它眼里是绿的。`user` 不在名单里：角色闸那条窄读是唯一被放行的读。
FOREIGN_TABLES = (
    "audit_log",
    "chunk",
    "department",
    "document",
    "document_version",
    "feedback",
    "ingest_job",
    "kb",
    "label",
    "qa_message",
    "qa_session",
    "user_session",
)

#: `data` 顶层三键。与 `docs/api.md` 那张表同源，按字面值重写（理由见模块 docstring 第 2 族）。
DATA_KEYS = ("generated_at", "servers", "unassigned_rows")
SERVER_KEYS = (
    "server",
    "command",
    "args",
    "cwd",
    "env_keys",
    "allowed_rows",
    "turn",
    "probe",
)
SOURCE_KEYS = (
    "verdict",
    "at",
    "elapsed_ms",
    "discovered",
    "bridged",
    "denied_count",
    "unused",
    "stage",
)


class _Api:
    """文件库 SQLite + 名册世界 + 一台**真会起、立刻退**的 MCP 声明 + 一条 SQL 监听。

    四个形状值得单独说：

    1. **文件库而不是内存库**：`def` 端点跑在 starlette 线程池，而 `sqlite://` 每条连接是一个
       独立空库（`tests/test_api_audit.py` 同一条）。
    2. **声明里的 `command` 是一枚标记进程**：它写一个文件然后 `sys.exit(3)`。于是「这一跳起没
       起子进程」有一个**盘上**的读数，而不是一句 mock 的自陈——mock 的调用记录在漏接闸时同样
       是零，而那是因为它压根没被接进去。立刻退出是为了让握手**快速**失败（走「连不上」那一档），
       而不是让探针阻塞到 `open_timeout`。
    3. **`settings_kwargs` 是覆盖口而不是第二份配置**：在同一枚 `Settings(...)` 调用式里展开，
       构造期那道跨字段闸（规矩 23）照旧生效。
    4. **`slug` 分开两台库**：`seed_world` 种的是固定用户名，同库再种一次会撞唯一键，
       所以「换一份配置」必须是换一台库而不是复用同一个 `app`。
    """

    def __init__(
        self,
        tmp_path: Path,
        *,
        slug: str = "mcp",
        settings_kwargs: Mapping[str, Any] | None = None,
    ) -> None:
        self.marker = tmp_path / f"{slug}-child-spawned"
        self.engine: Engine = create_engine(f"sqlite:///{tmp_path / f'{slug}.db'}")
        Base.metadata.create_all(self.engine)
        self.statements: list[str] = []
        event.listen(self.engine, "before_cursor_execute", self._note_statement)
        self.factory: sessionmaker[Session] = build_session_factory(self.engine)
        self.world = rs.seed_world(self.factory)
        # 覆盖口在**同一枚字典**里合并，不在调用式上并列 `**`：并列会让「覆盖一个字段」变成
        # `TypeError: got multiple values for keyword argument`——那是一种「夹具坏了」的红，
        # 而它读起来像「配置组合被拒」，正好撞上规矩 23 那道构造期闸的形状。
        overrides: dict[str, Any] = {
            "identity_source": "trusted_headers",
            "agent_mcp_servers": self._declaration(),
            "agent_mcp_allowed_tools": "crm_ping, wiki_page, orphan_row",
            **(settings_kwargs or {}),
        }
        self.app = create_app(
            Settings(_env_file=None, **overrides),
            session_factory=self.factory,
        )
        self.client = TestClient(self.app, raise_server_exceptions=False)

    def _declaration(self) -> str:
        """一台「写标记再退 3」的声明：不是替身，是一条真的 argv。"""
        # 三条语句用 `join` 而不是相邻字符串字面量拼：后者会被 `ruff format` 折回一行，
        # 折完就顶到 E501 的 100 字红线——那两个工具对同一份代码给出互斥的写法。
        script = ";".join(
            (
                "import pathlib, sys",
                f"pathlib.Path({str(self.marker)!r}).write_text('1')",
                "sys.exit(3)",
            )
        )
        return json.dumps(
            [
                {
                    "server": PROBE_NAME,
                    "command": sys.executable,
                    "args": ["-c", script],
                    "env": {SENTINEL_KEY: SENTINEL_VALUE},
                }
            ]
        )

    def _note_statement(self, *_listener_args: object) -> None:
        self.statements.append(str(_listener_args[2]))

    def close(self) -> None:
        event.remove(self.engine, "before_cursor_execute", self._note_statement)
        self.engine.dispose()

    # ------------------------------------------------------------------ 发请求

    def headers(self, user_id: int, tenant_id: int | None = None) -> dict[str, str]:
        return {"x-tenant-id": str(tenant_id or self.world.tenant_id), "x-user-id": str(user_id)}

    def as_super(self) -> dict[str, str]:
        return self.headers(self.world.super_id)

    def watch(self) -> None:
        self.statements.clear()

    @property
    def ledger(self) -> McpLedger:
        return self.app.state.mcp_ledger  # type: ignore[no-any-return]

    def spawn_seen(self) -> bool:
        return self.marker.exists()

    def clear_marker(self) -> None:
        self.marker.unlink(missing_ok=True)

    def probe_url(self, server: str = PROBE_NAME) -> str:
        return f"/v1/mcp/servers/{server}/probe"


@pytest.fixture
def api(tmp_path: Path) -> Iterator[_Api]:
    instance = _Api(tmp_path)
    try:
        yield instance
    finally:
        instance.close()


def _leaf_routes(app: FastAPI) -> list[APIRoute]:
    """递归收全部 `APIRoute`（与 `tests/test_api_docs.py::_leaf_api_routes` 同一条实测事实）。

    fastapi 0.165 的 `include_router` **不扁平化**：`app.routes` 顶层只有四枚自带 `Route` 加一枚
    `_IncludedRouter`，真路由挂在它的 `original_router.routes` 里。按顶层直读，本文件第一版
    量到的是 `set()` ——「两枚路由都不在」与「路由树读不到」在断言上逐字同形，
    差别只在正对照那一发（`_Api` 造出的应用确实有 `/v1/mcp` 路由）。
    """

    def walk(routes: Iterable[object]) -> list[APIRoute]:
        found: list[APIRoute] = []
        for route in routes:
            if isinstance(route, APIRoute):
                found.append(route)
            inner = getattr(getattr(route, "original_router", None), "routes", None)
            if inner:
                found.extend(walk(inner))
        return found

    return walk(app.routes)


def _error_code(response: Response) -> str:
    """信封里那一格码。`error` 是一个两键对象 `{code, message}`（`core/errors.py:error_envelope`），

    所以「断码」必须点进 `code`：直接比整个 `error` 会让红话说出 message 里的中文文案，
    而那句文案不是本文件的靶子（它住 `NO_SUCH_SERVER_MESSAGE` 那一族常量）。
    """
    return str(response.json()["error"]["code"])


def _foreign_reads(statements: list[str]) -> list[str]:
    """命中任一业务表的语句。按 `FROM <表> ` 粗判即可——本端点够格路径上一枚都不该有。

    不写正则：`FROM user` 与 `FROM user_session` 靠尾部空格就分得开，而误判的方向是
    「把 `user_session` 算成 `user`」，那只会让断言更严不会更松。
    """
    return [
        statement
        for statement in statements
        if any(f"FROM {table} " in statement for table in FOREIGN_TABLES)
    ]


# ---------------------------------------------------------------- 路由与信封


def test_the_mcp_surface_is_exactly_two_routes(api: _Api) -> None:
    """`/v1/mcp/**` 下恰好两枚：一枚列表、一枚手测。多一枚就得同时改这份名单与 `docs/api.md`。

    按 `(method, path)` 而不是按函数名点——**对外承诺的是路由**，改名不该让它漏出去。
    """
    leaves = _leaf_routes(api.app)
    routes = {
        (method, route.path)
        for route in leaves
        for method in route.methods
        if route.path.startswith("/v1/mcp")
    }

    # 正对照：递归 walk 收到东西了。少了它，「叶子集合为空」会让这一发永远绿（本文件第一版
    # 就是这么绿的——按 `app.routes` 直读顶层，量到空集合）。
    assert any(route.path.startswith("/v1/") for route in leaves), "路由树没读到叶子，本发是空转"
    assert routes == {("GET", LIST_PATH), ("POST", "/v1/mcp/servers/{server}/probe")}, routes


def test_the_success_envelope_has_no_meta_and_no_pagination(api: _Api) -> None:
    """成功体恰两键；`data` 恰三键；没有 `meta` 也没有 `total`（`api/mcp.py` 口径四）。

    这一格与 `tests/test_frontend_stub_contract.py` 那条 AST 反向闸是一对：那条守「后端加了
    `meta` 键而前端类型没补」，这一条守「本端点一枚都不发」。
    """
    body = api.client.get(LIST_PATH, headers=api.as_super()).json()

    assert set(body) == {"success", "data"}
    assert body["success"] is True
    assert list(body["data"]) == list(DATA_KEYS)


def test_the_frozen_key_tables_still_match_the_value_objects() -> None:
    """偿还模块头第 2 族那笔债：本文件重写键表，就要证明它没过期。

    比的是值对象的字段名而不是渲染函数的输出——后者会让「渲染器漏一格」与「本表漏一格」
    互相印证（同 `tests/test_api_ops_metrics.py` 那条同名理由）。
    """
    assert tuple(McpServerRead.__dataclass_fields__) == SERVER_KEYS
    assert tuple(McpSourceRead.__dataclass_fields__) == SOURCE_KEYS


# ---------------------------------------------------------------- 角色闸（承重）


@pytest.mark.parametrize("shape", ["list", "probe"])
@pytest.mark.parametrize("role_attr", ["member_id", "admin_id", "dept_admin_id", "auditor_id"])
def test_an_unqualified_role_gets_403_and_starts_no_subprocess(
    api: _Api, role_attr: str, shape: str
) -> None:
    """承重那一发：四档角色各打两枚端点 ⇒ 403，且**没起子进程**、没读业务表、账一字未动。

    四条断言各挡一种坏法：
    - 只断 403 ⇒ 漏接闸而恰好抛了别的 4xx 也能过（先 404 那一支见下一发）。
    - 断标记文件 ⇒ 挡「闸写在起进程之后」——那一档的 403 是真的，而它已经花掉一条进程，
      并把「一次页面刷新变成 N 条子进程」变成任何人都不必负责的事。
    - 断语句 ⇒ 挡「先读账再判够不够格」（`api/ops.py` 同族，量具同一枚）。
    - 断账为空 ⇒ 挡探针端点在闸之前就记了一行。
    """
    api.clear_marker()
    api.watch()
    url = LIST_PATH if shape == "list" else api.probe_url()

    response = api.client.request(
        "GET" if shape == "list" else "POST",
        url,
        headers=api.headers(getattr(api.world, role_attr)),
    )

    assert response.status_code == 403, role_attr
    assert _error_code(response) == "permission_denied"
    assert not api.spawn_seen()
    assert not _foreign_reads(api.statements), api.statements
    assert api.ledger.snapshot(source=SOURCE_TURN) == ()


def test_an_unqualified_caller_never_gets_a_404(api: _Api) -> None:
    """不够格的人打**不存在的那台**也得 403，不是 404。

    这是 `api/mcp.py` 口径一那句「连顺手的前置校验都不写」的执行者：404 与 403 两个码就能
    二分出配置里有哪些台——一次越权读不到账，但仍然读得到**名单**。
    """
    response = api.client.post(api.probe_url(GHOST_NAME), headers=api.headers(api.world.member_id))

    assert response.status_code == 403
    assert _error_code(response) == "permission_denied"


def test_the_read_path_touches_no_business_table(api: _Api) -> None:
    """够格那一发的语句里**只有**角色闸那条窄读：MCP 通路不碰任何业务表。

    正对照在场（`FROM user` 命中），否则「零命中」也可以由「这次请求压根没到库」给出。
    """
    api.watch()
    response = api.client.get(LIST_PATH, headers=api.as_super())

    assert response.status_code == 200
    assert not _foreign_reads(api.statements), api.statements
    assert any("FROM user" in statement for statement in api.statements), api.statements


# ---------------------------------------------------------------- 三档结局


def test_an_undeclared_server_is_404_without_echoing_the_name(api: _Api) -> None:
    """查无此台 ⇒ 404，且响应体里**找不到那串客户端写的名字**（第 4 族）。"""
    response = api.client.post(api.probe_url(GHOST_NAME), headers=api.as_super())

    assert response.status_code == 404
    assert _error_code(response) == "not_found"
    assert GHOST_NAME not in response.text


def test_a_held_probe_slot_is_409_and_costs_nothing(api: _Api) -> None:
    """同一台正被另一发占着 ⇒ 409，且这一发起不了进程，也没留下一行账。

    台账 格 22 §4 点名的第三枚 D 格变异靶（探针锁换成无锁）在 HTTP 面的执行者：摘掉锁之后
    这一发不会红在 409 上，而会变成 200 + 一次真起进程——`not api.spawn_seen()` 那一行抓住它。
    锁由**测试线程**持有：`app.state.mcp_ledger` 与端点读的是同一枚对象，而 `probe_slot` 是
    非阻塞获取，所以第二发不等、直接拒。
    """
    api.clear_marker()
    with api.ledger.probe_slot(PROBE_NAME):
        response = api.client.post(api.probe_url(), headers=api.as_super())

    assert response.status_code == 409
    assert _error_code(response) == "conflict"
    assert not api.spawn_seen()
    assert api.ledger.snapshot(source=SOURCE_TURN) == ()


def test_a_probe_that_fails_is_200_and_says_where_it_died(api: _Api) -> None:
    """连不上也是 200 + 那一行：`verdict=unreachable`、`stage` 在场、`turn` 栏一字不动。

    这一发起的是**真进程**（标记文件即证据，见 `_Api` 第 2 条）。它是本文件对
    「`*_server.py` 那一族之外还有一处真执行」的一处补记：读端不再只读替身账。
    """
    api.clear_marker()
    response = api.client.post(api.probe_url(), headers=api.as_super())

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert list(data) == list(SERVER_KEYS)
    assert data["server"] == PROBE_NAME
    assert data["probe"]["verdict"] == "unreachable"
    assert data["probe"]["stage"]
    assert data["probe"]["unused"] is None
    assert data["turn"]["verdict"] == "never_probed"
    assert api.spawn_seen()


def test_the_absent_column_renders_null_and_not_zero(api: _Api) -> None:
    """`never_probed` 那一栏的八格逐格是 `null`（服务层已判，这一发钉**过 JSON 之后仍在**）。

    中间隔了一次序列化：`None` 变 `null`、空 tuple 变 `[]`，而「缺席」与「零值」在 JSON 上
    是最容易塌在一起的两档。正对照是同一份 `data` 里 `servers` 非空——空表会让这一发读成绿。
    """
    data = api.client.get(LIST_PATH, headers=api.as_super()).json()["data"]
    column = data["servers"][0]["turn"]

    assert data["servers"]
    assert list(column) == list(SOURCE_KEYS)
    assert column["verdict"] == "never_probed"
    assert [column[key] for key in SOURCE_KEYS[1:]] == [None] * 7


# ---------------------------------------------------------------- 配置面那三问


def test_the_declaration_and_the_allowlist_are_both_answered(api: _Api) -> None:
    """第三问与第五问在 HTTP 上各自有格子：配了什么、哪行 allowlist 没生效。

    `wiki_page` 与 `orphan_row` 都属于「没有一台认领」——前者像本台而分隔符不在，
    后者压根不是任何一台的前缀。两枚都进 `unassigned_rows`，且 `crm` 名下**只有** `crm_ping`。
    """
    data = api.client.get(LIST_PATH, headers=api.as_super()).json()["data"]
    server = data["servers"][0]

    assert data["unassigned_rows"] == ["orphan_row", "wiki_page"]
    assert server["allowed_rows"] == ["crm_ping"]
    assert server["args"][0] == "-c"
    assert server["cwd"] is None


def test_env_values_never_appear_in_the_response_text(api: _Api) -> None:
    """整份响应文本里搜不到哨兵值，而键名在场（第 7 族，变异靶①的 HTTP 执行者）。

    按整份文本扫而不是按字段扫：`api/mcp.py` 口径三写的那条「拼一行能复制的完整命令」的诱惑，
    恰好会造出一个**没有对应字段**的泄漏位，按字段名的断言抓不到它。
    """
    response = api.client.get(LIST_PATH, headers=api.as_super())

    assert SENTINEL_VALUE not in response.text
    assert SENTINEL_KEY in response.json()["data"]["servers"][0]["env_keys"]


def test_an_empty_declaration_is_200_and_still_reports_unclaimed_rows(tmp_path: Path) -> None:
    """没配 server ⇒ 200 + `servers: []`，而 **allowlist 那几行照样交出来**。

    两件事分开是有意的（这一格是本文件写断言时**被实现否证**的地方，如实登记）：我原先断的是
    `unassigned_rows == []`，跑出来是三行。实现是对的——「没配任何 server」与「配了而 allowlist
    全归了谁」是两件配置事实，把它们合成一个空列表等于让界面说「allowlist 是空的」，
    而运维真写了三行、只是没有一台认领（第五问）。合并成「全空」正是规矩 10 反对的那一族。
    「没配」也不是 404：后者说的是「这枚端点不存在」。用新夹具而不是改这台——
    `app.state.mcp_ledger` 的键集在装配期就固定，改配置等于改装配（`_Api` 第 4 条）。
    """
    instance = _Api(tmp_path, slug="empty", settings_kwargs={"agent_mcp_servers": ""})
    try:
        body = instance.client.get(LIST_PATH, headers=instance.as_super()).json()

        assert body["success"] is True
        assert body["data"]["servers"] == []
        assert body["data"]["unassigned_rows"] == ["crm_ping", "orphan_row", "wiki_page"]
    finally:
        instance.close()


def test_a_super_admin_of_another_tenant_reads_the_same_declaration(api: _Api) -> None:
    """另一租户的超管读到**同一份**声明（进程级事实，`reads.py` 口径六）。

    刻意不写成 403 也不写成空表：空表会让界面说「没有配任何 MCP」，那是比越权更糟的一句假话。
    这一发把那条裁定钉成断言，好让下一位读者知道它是**选**的而不是漏的。
    """
    with api.factory() as session:
        other = session.get(Tenant, api.world.other_tenant_id)
        assert other is not None
        abroad = f.make_user(session, other, "root-abroad", role="super_admin")
        session.commit()
        abroad_id = int(abroad.id)

    response = api.client.get(LIST_PATH, headers=api.headers(abroad_id, api.world.other_tenant_id))

    assert response.status_code == 200, response.text
    assert [row["server"] for row in response.json()["data"]["servers"]] == [PROBE_NAME]


# ---------------------------------------------------------------- 结构负断言


def test_the_endpoint_module_writes_no_gate_no_commit_and_no_asdict() -> None:
    """端点侧按调用式扫：零角色闸、零 `commit()`、零 `asdict`（与 `api/ops.py` 同族那两发）。

    闸在服务层第一句，本模块出现 `require_*` 调用就意味着**两处各判一次**（而两处的失效半径
    不同：端点那处一旦先跑，`reads.py` 的次序裁定就形同虚设）。提交点同理——`test_app.py`
    的 `_COMMIT_QUOTA` 不给本文件表项、按默认零配额判，这里钉的是**代码里也确实没有**。
    `asdict` 那一句钉 `api/mcp.py` 口径五：直出会让「服务层多取一格」静默变成「对外多承诺一格」。
    """
    tree = ast.parse(Path("src/kb/api/mcp.py").read_text(encoding="utf-8"))
    calls = {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    attributes = {
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }

    assert not {name for name in calls if name.startswith("require_")}, calls
    assert "commit" not in attributes, attributes
    assert "asdict" not in calls, calls
