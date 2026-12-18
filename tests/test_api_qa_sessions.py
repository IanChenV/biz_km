"""问答历史两枚只读端点的 HTTP 面：归属四支、两枚反向游标、脏值回显、JSON 三列。

**证明范围**：SQLite 文件库 + `TestClient`，`IDENTITY_SOURCE=trusted_headers`。真 MySQL 那一档
（`mysql.ENUM` 把成员外的值静默折成空串、JSON 列上 `[]` 与 `NULL` 的方言差、`utf8mb4_0900_ai_ci`
对 `title` 的折叠）本轮**未跑**，前置与欠账点名在 `docs/progress/p8-round1.md`。替身级全绿对那一档
一个字都不证（规矩 13 / 24），所以本文件里所有「脏值」用例断的都是 SQLite 那一支坏法
（行加载期抛裸 `LookupError`），而它恰好是 MySQL 那支（静默折空串）的**反面**——
两档不因对方改口径。

与知识库那批（`tests/test_api_knowledge_bases.py`）不同，本文件有一格**结构上只能在这里证**：
归属谓词。知识库读端只到租户边界，这一族的谓词是 `tenant_id + owner_id`，于是「同坐标两角色
同一个 404」与「四种读不到的事实逐字同句」两族用例是本格的全部安全内容——把它们删掉，
剩下的就只是一份形状测试，而越权恰恰是形状测试看不见的那一半（`api/qa_sessions.py` 模块头第二、
三条）。

九族断言各自的存在理由：

1. **四支 404 逐字同句**（不存在 / 跨租户 / 别人的 / `owner_id` 被 `SET NULL` 抹平）。第四支
   最容易被漏：外键是 `SET NULL`，那一行**还在库里**且 `tenant_id` 仍对，只有归属格空了——
   少一道 `owner_id` 谓词它就 200，而分开发话等于交付一台「这个会话存在但不在你名下」的预言机。
2. **两枚游标方向相反且不可互相顶替**：会话 `id DESC`、消息 `ordinal ASC`。方向写反在「只有一页」
   的世界裡完全看不出来，所以两族各配**多页走查**（种子行数刻意大于 `page_size`）。
3. **`has_more` 由多取一行判**，且**末页也给游标**（「停不停」只看 `has_more`）——把游标在末页
   折成 `None` 会让客户端多打一发空请求，而那一发返回空数组，看起来像「数据被删了」。
4. **`after_ordinal` 的下界是 `ge=0`**：`ordinal` 从 0 起。照抄 `before_id` 那族的 `gt=0` 会把
   「从序号 0 之后续翻」这一下标 422 掉，于是**第二页永远读不出来**，而它长得完全像一个正常的
   边界校验。这一格单独立一发，因为它是最容易被「顺手统一」掉的那一个。
5. **JSON 三列认不出时交 `null` 而不是 `[]`**：`[]` 已经在说「确实一个都没有」（`db/models/qa.py`
   立的口径），复用它就等于把「记录读不出」与「没有记录」压成同一格（规矩 10）。两档各配一发，
   且**不抛不修数据**——那三列没有第二处真值可以拿来重算。
6. **脏 `role` / `channel` 原样交出**，与 `recent_turns` 的 409 **恰好相反**。同一枚脏值串
   （`"robot"`）在两发用例里各出现一次：判定读抛 `conflict`（`tests/test_qanswer_records.py`
   的 `test_a_dirty_role_on_a_history_row_is_refused_rather_than_guessed`），回显读交出 `"robot"`。
   合并两者会同时毁掉两种正确性——把 409 搬来会让运维看不见自己塞了什么，把回显搬去喂模型
   就是「脏行被当成用户说的话」。
7. **`done` 帧与读回的行键集对拍**（`reads.py:QaMessageRow` docstring 点名了这一发的名字）。
   它是「同一轮问答，流里看到的与库里读回来的是同一套键」这句对外承诺的唯一量具——
   界面因此只有一种渲染输入。
8. **读端不筛 `is_closed`**，而写端筛（`records.py:load_qa_session` 带 `is_closed.is_(False)`）。
   今天全仓零写者把它改回 true，所以这一格**在产品线路上不可观测**，前态由裸 SQL 造；
   用例钉的是「读侧谓词的形状」而不是「今天有人关过会话」（`reads.py` 口径二）。
9. **零新提交点由 AST 钉**，且目标含 `services/qanswer/__init__.py`——那份文件的 docstring 里
   成段写着 `session.commit()` 的解释，按子串计数会把解释本身数成违规（同 `tests/test_app.py`
   那条既有取舍）。

`page_size` 的两枚常量与键集字面量在本文件里**按字面值重写一遍**，不引用被测模块的常量——
引用它就等于让「常量写错」与「用例跟着一起错」互相印证；代价由
`test_the_frozen_literals_still_match_the_source` 偿还。
"""

from __future__ import annotations

import ast
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from sqlalchemy import String, cast, create_engine, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from starlette.testclient import TestClient

import factories as f
import kb.db.models  # noqa: F401  # 登记全部模型，否则 create_all 漏表
import roster_support as rs
from kb.api import qa_sessions as qa_module
from kb.api.stream import DELTA_DONE, done_frame
from kb.core.config import Settings
from kb.core.db_sync import build_session_factory
from kb.db.base import Base
from kb.db.models import QaMessage, QaSession, Tenant
from kb.db.models.common import BIGINT_SIGNED_MAX
from kb.db.models.enums import MessageRole
from kb.main import create_app
from kb.services.generation import AnswerOutcome
from kb.services.qanswer import reads
from kb.services.qanswer.records import touch_qa_session

#: 上界与键集按字面值写死，理由见模块 docstring 末段。
_PAGE_SIZE_DEFAULT = 100
_PAGE_SIZE_MAX = 500

_QA_PATHS = {
    ("GET", "/v1/qa-sessions"),
    ("GET", "/v1/qa-sessions/{session_id}/messages"),
}
_ENDPOINT_NAMES = {"read_qa_sessions", "read_qa_session_messages"}

_SESSION_KEYS = {
    "session_id",
    "title",
    "channel",
    "profile_id",
    "kb_ids",
    "is_closed",
    "created_at",
    "last_message_at",
}
#: `done` 帧的十二键（`AnswerOutcome.column_values()` 十键 + `role` / `ordinal`）另加两枚坐标。
_MESSAGE_KEYS = {
    "message_id",
    "ordinal",
    "role",
    "content",
    "model",
    "requested_model",
    "is_degraded",
    "refusal_reason",
    "degraded_codes",
    "citations",
    "tokens_input",
    "tokens_output",
    "latency_ms",
    "created_at",
}
_SESSION_META_KEYS = {"has_more", "next_before_id"}
_MESSAGE_META_KEYS = {"has_more", "next_after_ordinal"}

_NOT_FOUND_MESSAGE = "会话不存在"

#: 与 `tests/test_qanswer_records.py` 那发判定读用例**同一枚脏值串**。不是巧合：两族用例比的是
#: 「同一列同一脏值在两条通路上的两种下场」，换两个值就比不成了。
_DIRTY_ROLE = "robot"
_DIRTY_CHANNEL = "carrier_pigeon"


class _Api:
    """文件库 SQLite + 名册世界 + 关掉的异常上抛。

    三件事的理由与 `tests/test_api_knowledge_bases.py::_Api` 逐字同（内存库在线程池下是每条连接
    一个独立空库；`raise_server_exceptions=False` 才量得到 500 的生产形状；本文件不测会话票）。
    """

    def __init__(self, tmp_path: Path) -> None:
        self.engine: Engine = create_engine(f"sqlite:///{tmp_path / 'qa_sessions.db'}")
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
        return {
            "x-tenant-id": str(tenant_id or self.world.tenant_id),
            "x-user-id": str(user_id),
        }

    def as_admin(self) -> dict[str, str]:
        return self.headers(self.world.admin_id)

    # ------------------------------------------------------------------ 造前态

    def seed_session(
        self,
        *,
        owner_id: int | None,
        tenant_id: int | None = None,
        **kwargs: object,
    ) -> int:
        with self.factory() as session:
            tenant = session.get(Tenant, tenant_id or self.world.tenant_id)
            assert tenant is not None
            qa = f.make_qa_session(session, tenant, owner_id, **kwargs)
            session.commit()
            return int(qa.id)

    def seed_message(
        self,
        session_id: int,
        *,
        ordinal: int,
        role: str = MessageRole.USER.value,
        content: str = "差旅报销标准是什么？",
        **kwargs: object,
    ) -> int:
        """往某一会话里插一行。返回消息 id（游标用的是 `ordinal`，不是它）。

        **这一发会加载 `QaSession` 实体**，因此它会读 `channel` 那一列——也就是说「先把 `channel`
        涂脏、再来造消息」在这一发上会当场抛 `LookupError`（规矩 11 的 SQLite 那一支）。本文件
        的用例一律「先造后涂」，顺序反了会红在夹具而不是红在契约上，这正是要留住的差别。
        """
        with self.factory() as session:
            tenant = session.get(Tenant, self.world.tenant_id)
            qa = session.get(QaSession, session_id)
            assert tenant is not None and qa is not None
            message = f.make_qa_message(
                session, tenant, qa, ordinal=ordinal, role=role, content=content, **kwargs
            )
            session.commit()
            return int(message.id)

    def seed_thread(self, *, owner_id: int, turns: int, **kwargs: object) -> int:
        """一问一答成对造 `turns` 轮，序号连续从 0 起（`uq_qa_message_session_ordinal` 的要求）。"""
        session_id = self.seed_session(owner_id=owner_id, **kwargs)
        for index in range(turns):
            self.seed_message(
                session_id,
                ordinal=index * 2,
                content=f"第 {index} 问",
            )
            self.seed_message(
                session_id,
                ordinal=index * 2 + 1,
                role=MessageRole.ASSISTANT.value,
                content=f"第 {index} 答",
            )
        return session_id

    def touch(self, session_id: int) -> None:
        """走**真写者**刷 `last_message_at`，而不是裸 SQL 造一个假值。

        这一发同时是「读端原样交出这一列」的正对照；它不参与排序（`reads.py` 口径五 /
        `records.py:touch_qa_session` 的收窄说明）。
        """
        with self.factory() as session:
            touch_qa_session(session, tenant_id=self.world.tenant_id, session_id=session_id)
            session.commit()

    def null_owner(self, session_id: int) -> None:
        """把归属格抹平——`user` 行被删时外键 `SET NULL` 的下场。

        裸 SQL 而不删用户：`rs.seed_world` 的人选被 `audit_log` 之类的外键牵着，删人会连带一片，
        而本格要造的只是「那一列现在是 NULL」这一个事实。
        """
        with self.factory() as session:
            session.execute(
                text("UPDATE qa_session SET owner_id = NULL WHERE id = :id"),
                {"id": session_id},
            )
            session.commit()

    def close_session(self, session_id: int) -> None:
        """`qa_session.is_closed` 今天**零写者**（`grep -rn is_closed src/kb/`
        只有模型与两处谓词），
        所以「已关闭」这一格只能裸 SQL 造。它不是产品通路，用例 docstring 要点名这件事。
        """
        with self.factory() as session:
            session.execute(
                text("UPDATE qa_session SET is_closed = 1 WHERE id = :id"),
                {"id": session_id},
            )
            session.commit()

    def poison(self, table: str, column: str, row_id: int, value: object) -> None:
        """枚举列/JSON 列涂脏的唯一通路（`enum_column` 的绑定处理会先拒枚举外的值）。

        表名与列名是本文件里的字面常量，不来自用例输入。**涂层跨表撞号**这件事挡不住：
        把消息 id 喂给 `qa_session` 那一支会改到同号的会话行（同
        `tests/test_api_knowledge_bases.py::tombstone_document` 那条教训），所以调用点一律走
        下面三个**绑死表名**的具名方法。
        """
        with self.factory() as session:
            session.execute(
                text(f"UPDATE {table} SET {column} = :bad WHERE id = :id"),
                {"bad": value, "id": row_id},
            )
            session.commit()

    def poison_channel(self, session_id: int, value: str = _DIRTY_CHANNEL) -> None:
        self.poison("qa_session", "channel", session_id, value)

    def poison_role(self, message_id: int, value: str = _DIRTY_ROLE) -> None:
        self.poison("qa_message", "role", message_id, value)

    def poison_kb_ids(self, session_id: int, raw_json: str) -> None:
        self.poison("qa_session", "kb_ids", session_id, raw_json)

    def poison_citations(self, message_id: int, raw_json: str) -> None:
        self.poison("qa_message", "citations", message_id, raw_json)

    def poison_degraded_codes(self, message_id: int, raw_json: str) -> None:
        self.poison("qa_message", "degraded_codes", message_id, raw_json)

    # ------------------------------------------------------------------ 断言用的窄读

    def read_channel(self, session_id: int) -> str | None:
        """规矩 11：窄列 + `cast(..., String())`，整实体加载在脏值上会炸。"""
        with self.factory() as session:
            return session.scalar(
                select(cast(QaSession.channel, String())).where(QaSession.id == session_id)
            )

    def read_role(self, message_id: int) -> str | None:
        with self.factory() as session:
            return session.scalar(
                select(cast(QaMessage.role, String())).where(QaMessage.id == message_id)
            )


@pytest.fixture
def api(tmp_path: Path) -> Iterator[_Api]:
    harness = _Api(tmp_path)
    try:
        yield harness
    finally:
        harness.close()


def _send(
    api: _Api,
    method: str,
    path: str,
    headers: dict[str, str] | None = None,
) -> Any:
    call = getattr(api.client, method)
    return call(path, headers=headers if headers is not None else api.as_admin())


def _message(response: Any) -> str:
    return str(response.json()["error"]["message"])


def _code(response: Any) -> str:
    return str(response.json()["error"]["code"])


def _data(response: Any) -> dict[str, Any]:
    return dict(response.json()["data"])


def _meta(response: Any) -> dict[str, Any]:
    return dict(response.json()["meta"])


def _sessions(response: Any) -> list[dict[str, Any]]:
    return [dict(item) for item in response.json()["data"]["sessions"]]


def _messages(response: Any) -> list[dict[str, Any]]:
    return [dict(item) for item in response.json()["data"]["messages"]]


def _problem_fields(response: Any) -> list[str]:
    """pydantic 422 与服务层 422 共用 `validation_failed`，`meta.problems` 是唯一的分辨器。"""
    meta = response.json().get("meta") or {}
    return [str(item["field"]) for item in meta.get("problems") or []]


def _frame_payload(frame: str) -> dict[str, Any]:
    """`done_frame` 的字节形状 → 键集。拆帧这件事只做一次，界面上那一份在 `sse/frameParser.ts`。"""
    lines = [line for line in frame.split("\n\n")[0].split("\n") if line]
    assert lines[0] == f"event: {DELTA_DONE}", lines
    raw = lines[1].removeprefix("data: ")
    payload = json.loads(raw)
    assert isinstance(payload, dict)
    return payload


def _source_tree() -> ast.Module:
    return ast.parse(Path(qa_module.__file__).read_text(encoding="utf-8"))


# ---------------------------------------------------------------- 一、路由与事务边界


def _qa_routes(app: FastAPI) -> set[tuple[str, str]]:
    """装配后的运行时路由树里，问答历史那一族的 `(方法, 路径)`。

    **必须递归**：FastAPI 0.165 的 `include_router` 不扁平化，真路由挂在顶层 `_IncludedRouter` 的
    `original_router.routes` 里；只扫顶层会一枚都收不到，于是这一发退成「空集合与空集合比对」的
    假绿。canonical walker 在 `tests/test_api_docs.py::_leaf_api_routes`，这是第三份抄本，
    坏法由下面那句非空守卫兜住。
    """
    found: set[tuple[str, str]] = set()

    def walk(routes: object) -> None:
        for route in routes if isinstance(routes, list) else []:
            if isinstance(route, APIRoute):
                for method in route.methods or ():
                    if method != "HEAD":
                        found.add((method, route.path))
            inner = getattr(getattr(route, "original_router", None), "routes", None)
            if inner:
                walk(inner)

    walk(app.routes)
    qa_only = {key for key in found if key[1].startswith("/v1/qa-sessions")}
    assert qa_only, "一枚历史读端路由都没收到，量具在跟空集合比"
    return qa_only


def test_the_router_declares_the_two_read_endpoints_and_nothing_else(api: _Api) -> None:
    """路由集合与常量同集：多挂一枚、少挂一枚、路径写歪一枚，都在这里红。

    两条量具故意不同形：一条读**应用装配后**的运行时路由树（`api/router.py` 的挂载位写错就抓不到），
    一条数 `qa_module.router.routes`（往 router 里塞一枚不挂上装配的也会被抓到）。
    """
    assert _qa_routes(api.app) == _QA_PATHS
    assert len(qa_module.router.routes) == len(_QA_PATHS)


def test_every_read_endpoint_takes_the_actor_dependency(api: _Api) -> None:
    """`actor` 在**每一个**端点签名里——这一族的归属谓词只有一个输入源，少一处就是没人填 `owner_id`。

    按 AST 数装饰过的函数而不是数模块里的函数：两个渲染助手（`_session_row` / `_message_row`）
    也在同一份文件里，不带装饰，把它们算进来会让「漏接 `ActorDep`」这一格失去判定点。
    """
    decorated: set[str] = set()
    for node in ast.walk(_source_tree()):
        if not isinstance(node, ast.FunctionDef):
            continue
        if any(_route_decorator(item) for item in node.decorator_list):
            decorated.add(node.name)
            args = [item.arg for item in node.args.args]
            assert "actor" in args, node.name

    assert decorated == _ENDPOINT_NAMES


def _route_decorator(node: ast.expr) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in {"get", "post", "put", "delete"}
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "router"
    )


def test_no_endpoint_declares_a_response_status_code(api: _Api) -> None:
    """成功码恒 200：装饰器里没有 `status_code`，整份文件也没有 `201` 字面量。

    现量事实是 `src/kb/api/` 只有 `health.py` 写过响应状态码。写 201 的下场不是难看，是
    「空页 200 / 有页 201」这种把布尔事实编码进状态码的分支，客户端每个列表页都要写一遍
    （`api/qa_sessions.py` 模块头第四条）。
    """
    for node in ast.walk(_source_tree()):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            assert "status_code" not in {kw.arg for kw in node.keywords if kw.arg}, node.lineno
        if isinstance(node, ast.Constant) and node.value == 201:
            raise AssertionError(f"第 {node.lineno} 行出现了 201 字面量")


def test_the_read_path_opens_no_commit_anywhere_it_touches(api: _Api) -> None:
    """端点与**整个 `services/qanswer/` 包**零 `.commit()` 零 `.begin`。

    目标点名到包而不是只点 `reads.py`：本格是只读通路，出现提交点的形状是「有人在读端里顺手
    补一个写」，而那个写会落在 `get_session` 的提交之外（规矩 5 的 HTTP 侧两处配额一字未动，
    `tests/test_app.py::_COMMIT_QUOTA` 里这两个文件都不在表内因此配额就是 0）。

    必须按 **AST** 数：`services/qanswer/__init__.py` 的 docstring 里成段写着
    「只 flush，不 commit」并带 `session.commit()` 原文，按子串计数会把解释本身数成违规。
    """
    root = Path(qa_module.__file__).parent.parent / "services" / "qanswer"
    targets = [Path(qa_module.__file__), *sorted(root.glob("*.py"))]
    assert any(item.name == "__init__.py" for item in targets), "量具漏掉了那份带解释的 docstring"

    offenders: list[str] = []
    for path in targets:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in {"commit", "begin", "rollback"}
            ):
                offenders.append(f"{path.name}:{node.lineno} {node.func.attr}")

    assert offenders == []


def test_the_frozen_literals_still_match_the_source(api: _Api) -> None:
    """把本文件抄了一遍的字面值与被测模块对拍；三条区分各挡一种坏法。

    1. `BIGINT_SIGNED_MAX` 是 **import 来的同一个对象** → `is` 是真判据（挡「在本模块另抄一份
       上界」，同 `rules/http-entry.md` 那句「单一真值」）。
    2. 两枚 `page_size` 常量**不是** import 来的，它们住在端点里，本文件是抄录，因此**只能 `==`**：
       两处各写一个字面 `500` 时 CPython 给的是两个对象（缓存只到 256），`is` 会在两边数值相同
       时当场红——那不是判据而是量具坏掉。`100` 反过来恒 `is`，同样不区分。
    3. 不做 `x is x` 这类自我确认——那恒真，不挡任何东西。

    （本条第 2 点是被自己的第一版否证后改写的：那一版想让 500 走 `is` 以「区分两种输入」，
    于是写成了 `is not None` + `str(...) == str(...)` 两段废码——它挡不住任何漂移，
    因为两处字面量不相等时 `str` 比的是同一对字符串。）
    """
    assert qa_module.BIGINT_SIGNED_MAX is BIGINT_SIGNED_MAX
    assert qa_module._PAGE_SIZE_DEFAULT == _PAGE_SIZE_DEFAULT
    assert qa_module._PAGE_SIZE_MAX == _PAGE_SIZE_MAX


# ---------------------------------------------------------------- 二、身份与归属


@pytest.mark.parametrize(
    "path",
    ["/v1/qa-sessions", "/v1/qa-sessions/1/messages"],
)
def test_an_anonymous_request_is_refused_on_both(api: _Api, path: str) -> None:
    """两枚都要身份。缺头是 401 `unauthorized`，**不是** 404——空归属集与「没有这个人」是两件事。"""
    response = _send(api, "get", path, headers={})

    assert response.status_code == 401
    assert _code(response) == "unauthorized"


def test_a_member_reads_back_only_their_own_sessions(api: _Api) -> None:
    """可见范围是「只读自己」：本人列得到自己那一行，同租户的另一位（含管理员）列到的是空。

    这一发是用户对本格的裁定本身（#13 裁「管理员也不给跨人读数」），所以它必须断**两侧**——
    只断「本人看得见」挡不住「谓词漏了 `owner_id`」，那一改这一侧仍然绿。
    """
    mine = api.seed_session(owner_id=api.world.member_id, title="我的报销问题")
    theirs = api.seed_session(owner_id=api.world.admin_id, title="管理员自己的")

    as_member = _sessions(
        _send(api, "get", "/v1/qa-sessions", headers=api.headers(api.world.member_id))
    )
    as_admin = _sessions(_send(api, "get", "/v1/qa-sessions"))

    assert [item["session_id"] for item in as_member] == [mine]
    assert [item["session_id"] for item in as_admin] == [theirs]
    assert [item["title"] for item in as_admin] == ["管理员自己的"]


def test_the_four_ways_to_miss_a_session_all_say_the_same_thing(api: _Api) -> None:
    """读不到会话的三种事实逐字同句同码，分开报就是一台存在性预言机。

    第三支最容易被漏：`user` 行删掉后那一行**还在**且 `tenant_id` 仍对，只有 `owner_id` 成了
    `NULL`。少一道 `owner_id` 谓词它就是 200，而调用方读到的是一段**别人的对话正文**。

    跨租户那一支**不在这里**——它在身份层就被 403 挡掉
    （`test_a_cross_tenant_actor_is_403_not_404`），
    所以本发的「三种」是这一族的三种，而 `reads.py:_require_own_session` 的 docstring 说的是
    同一枚谓词能到达的四种事实。别把两处枚数读成一处漏改。
    """
    someone_else = api.seed_session(owner_id=api.world.member_id)
    orphaned = api.seed_session(owner_id=api.world.member_id)
    api.null_owner(orphaned)

    cases = {
        "absent": (api.world.super_id, 999_999),
        "other_owner": (api.world.super_id, someone_else),
        "owner_nulled": (api.world.member_id, orphaned),
    }
    for label, (user_id, session_id) in cases.items():
        response = _send(
            api,
            "get",
            f"/v1/qa-sessions/{session_id}/messages",
            headers=api.headers(user_id),
        )
        assert response.status_code == 404, label
        assert _code(response) == "not_found", label
        assert _message(response) == _NOT_FOUND_MESSAGE, label
    # 正对照：同一枚会话在本人名下时是 200，否则上面三支可以靠「端点恒 404」蒙过这一发。
    assert (
        _send(
            api,
            "get",
            f"/v1/qa-sessions/{someone_else}/messages",
            headers=api.headers(api.world.member_id),
        ).status_code
        == 200
    )


def test_a_cross_tenant_actor_is_403_not_404(api: _Api) -> None:
    """另一租户的人拿本租户的会话坐标 ⇒ **身份层 403**，与本族那句 404 **不合并**。

    这不是分支细节而是两条防线的接缝：身份层那句「用户不存在或不属于当前租户」同时覆盖
    「不存在的人」与「别人的租户」，把它并进 404 就等于让客户端能分清「我没登录错」与
    「这个会话不是我的」——那正是上面那一发要挡的预言机，只是从另一侧被拆开。
    运维据此分得清该查部署（身份）还是该查数据（坐标），同 `api/jobs.py` 那条取舍。
    """
    mine = api.seed_session(owner_id=api.world.member_id)

    response = _send(
        api,
        "get",
        f"/v1/qa-sessions/{mine}/messages",
        headers=api.headers(api.world.foreign_admin_id),
    )
    absent_actor = _send(
        api, "get", f"/v1/qa-sessions/{mine}/messages", headers=api.headers(999_999)
    )

    assert response.status_code == 403
    assert _code(response) == "permission_denied"
    assert _message(response) == "用户不存在或不属于当前租户"
    assert absent_actor.json() == response.json()


def test_the_same_coordinate_gives_two_roles_the_byte_identical_answer(api: _Api) -> None:
    """`super_admin` 与 `member` 在别人的会话上拿到**逐字相同**的响应体。

    这是 `api/qa_sessions.py` 模块头第二条承诺的对拍：这一族不设角色闸，因为谓词已经把可见集
    收到本人。把「管理员视图」顺手接进来最可能的写法是给端点加一道 `require_*`，而这一发的红话
    会直接指向那一句（两个 body 不再相等）。
    """
    owned_by_member = api.seed_session(owner_id=api.world.member_id)

    as_super = _send(
        api,
        "get",
        f"/v1/qa-sessions/{owned_by_member}/messages",
        headers=api.headers(api.world.super_id),
    )
    as_member = _send(
        api,
        "get",
        f"/v1/qa-sessions/{owned_by_member}/messages",
        headers=api.headers(api.world.auditor_id),
    )

    assert as_super.status_code == as_member.status_code == 404
    assert as_super.json() == as_member.json()

    listed_super = _sessions(
        _send(api, "get", "/v1/qa-sessions", headers=api.headers(api.world.super_id))
    )
    assert listed_super == []


def test_two_tenants_never_see_each_others_thread_titles(api: _Api) -> None:
    """跨租户那一格在**列表**侧也要断：上面几发断的是明细侧，而列表侧漏 `tenant_id` 时明细仍然挡住。

    同 `CLAUDE.md` 规矩 14（隔离键不能只靠 owner 推）：两租户各自的用户 `id` 是独立数列，
    只按 `owner_id` 过滤就会跨租户列出别人的会话标题——标题取自首个问题正文，是内容不是坐标。
    """
    mine = api.seed_session(owner_id=api.world.member_id, title="本租户的报销问题")
    other_seed = api.seed_session(
        owner_id=api.world.foreign_admin_id,
        tenant_id=api.world.other_tenant_id,
        title="另一租户的年假",
    )

    as_member = _sessions(
        _send(api, "get", "/v1/qa-sessions", headers=api.headers(api.world.member_id))
    )
    as_other_tenant = _sessions(
        _send(
            api,
            "get",
            "/v1/qa-sessions",
            headers=api.headers(api.world.foreign_admin_id, api.world.other_tenant_id),
        )
    )

    assert [item["session_id"] for item in as_member] == [mine]
    assert [item["session_id"] for item in as_other_tenant] == [other_seed]
    assert [item["title"] for item in as_member] == ["本租户的报销问题"]
    assert [item["title"] for item in as_other_tenant] == ["另一租户的年假"]


# ---------------------------------------------------------------- 三、列表行的形状与默认值


def test_a_session_row_carries_exactly_the_eight_keys(api: _Api) -> None:
    """八格键集写死在这里：**没有 `message_count`**
    （计数是聚合，逐行现算会把浏览变成 N 条 `COUNT`）。

    `created_at` 必有、`last_message_at` 可为 null——两枚不同判，所以两枚各断一次而不是只断「时间戳
    格式合法」。界面上「这一场多少条」因此不显示，那是取舍不是漏做
    （`api/qa_sessions.py` 那条注释）。
    """
    session_id = api.seed_session(owner_id=api.world.admin_id, title="差旅制度")

    entry = _sessions(_send(api, "get", "/v1/qa-sessions"))[0]

    assert set(entry) == _SESSION_KEYS
    assert entry["session_id"] == session_id
    assert entry["title"] == "差旅制度"
    assert entry["created_at"] is not None
    assert entry["last_message_at"] is None


def test_the_row_echoes_the_column_defaults_without_inventing_values(api: _Api) -> None:
    """`channel` 恒 `"web"`、`is_closed` 恒 `false`、`kb_ids` 恒 `[]`、`profile_id` 为 null。

    这四格今天都是账面事实（`SessionChannel.ROBOT` 零生产者、`is_closed` 零写者、历史通路不选库），
    但**照常外发**——把「今天恒真」读成「这一格没用」会让下一位顺手把它从契约里摘掉，
    而摘掉之后接上的那一半就没有对拍对象了。`[]` 与 null 在这里分得很清：`kb_ids` 是 JSON 列，
    默认是**空清单**（真的一个都没选），不是「读不出」。
    """
    api.seed_session(owner_id=api.world.admin_id)

    entry = _sessions(_send(api, "get", "/v1/qa-sessions"))[0]

    assert entry["channel"] == "web"
    assert entry["is_closed"] is False
    assert entry["kb_ids"] == []
    assert entry["profile_id"] is None


def test_the_touch_writer_shows_up_on_the_read_side(api: _Api) -> None:
    """走真写者 `touch_qa_session` 刷一次，回显立刻有值——这一发是「原样交出这一列」的正对照。

    它**不**证明排序用了这一列（恰恰相反：`records.py:touch_qa_session` 的
    收窄说明里写着读端不排它）。
    列仍在刷是因为它是将来活跃序那一格的输入，停止刷新会让补做时的历史读数再也回不来。
    """
    newest = api.seed_session(owner_id=api.world.admin_id, title="先开的")
    older = api.seed_session(owner_id=api.world.admin_id, title="后开的")
    api.touch(newest)

    entries = _sessions(_send(api, "get", "/v1/qa-sessions"))

    assert [item["session_id"] for item in entries] == [older, newest]
    touched = {item["session_id"]: item["last_message_at"] for item in entries}
    assert touched[newest] is not None
    assert touched[older] is None


def test_the_timestamps_are_naive_utc_iso_without_a_zone_marker(api: _Api) -> None:
    """两枚时间串**不带 `Z` 也不带 `+00:00`**（库里存的就是 naive UTC 裸值）。

    这不是格式洁癖：`new Date("2026-12-18T03:04:05")` 按**本地时间**解析（ECMAScript 规范如此），
    所以界面侧只许走 `frontend/src/api/time.ts` 一根管子补 `Z`。本发把这对外承诺的形状钉住——
    后端哪天改成带偏移量的串，那一侧的补 `Z` 就会造出一个非法时间，而症状是差 8 小时且没有闸会响
    （`.claude/rules/web.md` 的「时间只走一根管子」）。
    """
    session_id = api.seed_session(owner_id=api.world.admin_id)
    api.touch(session_id)

    entry = _sessions(_send(api, "get", "/v1/qa-sessions"))[0]

    for key in ("created_at", "last_message_at"):
        value = str(entry[key])
        assert not value.endswith("Z"), key
        assert "+" not in value, key
        assert "T" in value, key


# ---------------------------------------------------------------- 四、会话游标（降序）


def test_the_session_cursor_walks_newest_first_without_gaps_or_repeats(api: _Api) -> None:
    """种子行数刻意**大于** `page_size`：只种三行时「方向写反」与「只有一页」在断言上同形。

    105 行、默认页 100 → 第一页是 id 最大的 100 枚（降序），第二页是剩下的 5 枚且仍按降序，
    两页并起来不重不漏且恰是全集的反序。这一发同时钉住「排序键 = 游标键 = `id`」那句口径。
    """
    ids = [
        api.seed_session(owner_id=api.world.admin_id, title=f"会话 {index}")
        for index in range(_PAGE_SIZE_DEFAULT + 5)
    ]

    first = _send(api, "get", "/v1/qa-sessions")
    first_ids = [item["session_id"] for item in _sessions(first)]
    second = _send(api, "get", f"/v1/qa-sessions?before_id={_meta(first)['next_before_id']}")
    second_ids = [item["session_id"] for item in _sessions(second)]

    assert first_ids == sorted(ids, reverse=True)[:_PAGE_SIZE_DEFAULT]
    assert second_ids == sorted(ids, reverse=True)[_PAGE_SIZE_DEFAULT:]
    assert _meta(first) == {"has_more": True, "next_before_id": first_ids[-1]}
    assert _meta(second) == {"has_more": False, "next_before_id": second_ids[-1]}


def test_a_full_page_reports_has_more_and_the_last_page_still_gives_a_cursor(api: _Api) -> None:
    """`has_more` 由**多取一行**判（`limit(page_size + 1)`），且末页**也给**游标。

    两件事各挡一种坏法：数第二遍库会让 `has_more` 与第一页看到不同的库（规矩 12 同族）；
    把末页游标折成 `None` 会让客户端多发一发空请求，那一发回空数组，读起来像「数据被人删了」。
    停不停只看 `has_more`，这是本仓两族游标共用的对外语义。

    降序那两行是「本页**末项**」而不是「本页首项」：三行 1/2/3 的第一页是 `[3, 2]`，
    所以 `next_before_id` 是 **2**。第一版按升序族的直觉写成了 `[2, 1]` / 游标 1，
    于是它红在一件不存在的事上——那笔错算术已按台账第四槽登记。
    """
    ids = [api.seed_session(owner_id=api.world.admin_id) for _ in range(3)]

    first = _send(api, "get", "/v1/qa-sessions?page_size=2")
    cursor = _meta(first)["next_before_id"]
    last = _send(api, "get", f"/v1/qa-sessions?page_size=2&before_id={cursor}")

    assert [item["session_id"] for item in _sessions(first)] == [ids[2], ids[1]]
    assert _meta(first) == {"has_more": True, "next_before_id": ids[1]}
    assert [item["session_id"] for item in _sessions(last)] == [ids[0]]
    assert _meta(last) == {"has_more": False, "next_before_id": ids[0]}


def test_an_empty_page_reports_no_cursor(api: _Api) -> None:
    """空页是 200 + 空数组 + `next_before_id: null`。「这一页没有」不是 404（端点模块头第四条）。"""
    response = _send(api, "get", "/v1/qa-sessions")

    assert response.status_code == 200
    assert _data(response) == {"sessions": []}
    assert _meta(response) == {"has_more": False, "next_before_id": None}


def test_the_upper_bound_cursor_returns_the_newest_page_not_an_empty_one(api: _Api) -> None:
    """`before_id = BIGINT_SIGNED_MAX` 合法，而它的下场与升序那一族**相反**：不是空页而是第一页。

    `tests/test_api_knowledge_bases.py::test_an_upper_bound_cursor_is_clamped_into_an_empty_page`
    量的是 `after_id`（谓词 `id > 上界` ⇒ 什么都匹配不到）。这一枚是 `id < 上界` ⇒ 什么都匹配得上。
    两族同名的「上界那一档」结局不同，所以这发必须存在——它挡的是「把升序那族的结论抄过来」，
    而下场是 `has_more` 与游标同时说谎（回空页看起来像「翻到头」，而库里明明还有会话）。
    """
    newest = api.seed_session(owner_id=api.world.admin_id, title="还在")

    response = _send(api, "get", f"/v1/qa-sessions?before_id={BIGINT_SIGNED_MAX}")

    assert response.status_code == 200
    assert [item["session_id"] for item in _sessions(response)] == [newest]
    assert _meta(response) == {"has_more": False, "next_before_id": newest}


# ---------------------------------------------------------------- 五、消息分页（升序）


def test_a_message_row_carries_exactly_the_fourteen_keys(api: _Api) -> None:
    """十四格，且**用户行也带全十四格**（答案独有的列取列默认）。

    「分支里少几列」是这一族最难查的坏法：`tests/test_api_docs.py` 的字段表只比 `data` 顶层，
    元素内部的列没有机器闸，而界面上 `msg.model ?? 「未记账」` 这类写法在键缺席与值为 null 时
    表现不同（规矩 10：一格两种含义）。
    """
    session_id = api.seed_session(owner_id=api.world.admin_id)
    api.seed_message(session_id, ordinal=0)

    row = _messages(_send(api, "get", f"/v1/qa-sessions/{session_id}/messages"))[0]

    assert set(row) == _MESSAGE_KEYS
    assert row["ordinal"] == 0
    assert row["role"] == MessageRole.USER.value
    assert row["model"] is None
    assert row["is_degraded"] is False
    assert row["tokens_input"] is None


def test_a_read_back_message_carries_exactly_the_done_frame_keys(api: _Api) -> None:
    """同一轮问答：SSE `done` 帧的键集与库里读回来的行**只差两枚坐标**。

    这是 `reads.py:QaMessageRow` docstring 点名承诺的那一发。算术是现量的：
    `AnswerOutcome.column_values()` 十键 → `done_frame` 加 `role` / `ordinal` = 十二键 →
    `_message_row` 再加 `message_id` / `created_at` = 十四键。所以这一发断的是
    `done ⊂ row` 且差集恰为那两枚——**双向**，两个方向各挡一件事：
    少一枚意味着「流里见过、刷新历史就没了」，多一枚意味着界面要为同一件事写两种渲染输入。

    对拍用 `done_frame(...)` 真函数而不是手抄清单：抄清单就退化成「两份清单互证」，
    而加一列 `qa_message` 时真正会漂的是 `column_values()`（`api/stream.py` 那句「键集现拼」）。
    """
    session_id = api.seed_session(owner_id=api.world.admin_id)
    api.seed_message(session_id, ordinal=0)
    api.seed_message(
        session_id, ordinal=1, role=MessageRole.ASSISTANT.value, content="按额度报销。"
    )

    frame = done_frame(outcome=AnswerOutcome(content="按额度报销。"), role="assistant", ordinal=1)
    done_keys = set(_frame_payload(frame))
    row_keys = set(_messages(_send(api, "get", f"/v1/qa-sessions/{session_id}/messages"))[1])

    assert done_keys | {"message_id", "created_at"} == row_keys
    assert row_keys - done_keys == {"message_id", "created_at"}


def test_the_message_cursor_walks_oldest_first_and_starts_at_the_head(api: _Api) -> None:
    """**第一页是这场对话的开头**，不是最近几条；续翻读 `next_after_ordinal`。

    与知识库那族相反的方向（那一族列表是 id 升序但详情另说）。这一格容易写歪的形状是「按 ordinal
    降序取一页」——它看起来更像「最近消息」，而 `ordinal` 是 `meta` / `done` 帧已经对外承诺的坐标，
    于是流里 0,1,2 的顺序与历史页 2,1,0 的顺序会在同一个界面上打架。
    种子给 5 行、页给 2 才量得到方向。
    """
    session_id = api.seed_thread(owner_id=api.world.admin_id, turns=3)

    first = _send(api, "get", f"/v1/qa-sessions/{session_id}/messages?page_size=2")
    second = _send(
        api,
        "get",
        f"/v1/qa-sessions/{session_id}/messages?page_size=2&after_ordinal={_meta(first)['next_after_ordinal']}",
    )
    walked = [item["ordinal"] for item in _messages(first)] + [
        item["ordinal"] for item in _messages(second)
    ]
    contents = [item["content"] for item in _messages(first) + _messages(second)]

    assert walked == [0, 1, 2, 3]
    assert contents == ["第 0 问", "第 0 答", "第 1 问", "第 1 答"]
    assert _meta(first) == {"has_more": True, "next_after_ordinal": 1}
    assert _meta(second) == {"has_more": True, "next_after_ordinal": 3}


def test_the_zero_cursor_skips_the_first_row_rather_than_replaying(api: _Api) -> None:
    """`after_ordinal=0` 是合法游标，而它的语义是「从第 0 条**之后**续」⇒ 第一条用户消息读不回来。

    这一发与上一发合起来才是那条 `ge=0` 的完整证据：`ge=0` 放行 0，放行之后它是「跳过第 0 条」。
    如果哪天有人改成 `gt=0`，被 422 掉的恰好是这个合法游标位，症状是第二页永远读不出来。

    名字里刻意写「skips」而不是「replays the whole thread」——0 不是「从头」，它是「从头之后」。
    把它叫「重放整场」会让下一位以为 `after_ordinal=0` 等价于不传游标，而配了正对照（不传那一发
    拿回 `[0, 1]`）正是为了让这一格反差留在用例里而不是留在注释里。
    """
    session_id = api.seed_thread(owner_id=api.world.admin_id, turns=1)

    from_zero = _send(api, "get", f"/v1/qa-sessions/{session_id}/messages?after_ordinal=0")
    untouched = _send(api, "get", f"/v1/qa-sessions/{session_id}/messages")

    assert from_zero.status_code == 200
    assert [item["ordinal"] for item in _messages(from_zero)] == [1]
    assert [item["ordinal"] for item in _messages(untouched)] == [0, 1]


def test_an_empty_thread_is_a_200_with_no_rows(api: _Api) -> None:
    """有会话没消息（引导后一个字都没问）⇒ 200 + `{"messages": []}`。

    这一格与「会话读不到」必须分得开：前者是「这场对话没有内容」，后者是坐标不对。
    把两者压成 404 会让界面上的历史列表里每一场空会话都渲染成「加载失败」。
    """
    session_id = api.seed_session(owner_id=api.world.admin_id)

    response = _send(api, "get", f"/v1/qa-sessions/{session_id}/messages")

    assert response.status_code == 200
    assert _data(response) == {"messages": []}
    assert _meta(response) == {"has_more": False, "next_after_ordinal": None}


# ---------------------------------------------------------------- 六、参数越界


@pytest.mark.parametrize("raw", ["0", "-1", str(_PAGE_SIZE_MAX + 1)])
@pytest.mark.parametrize(
    "path",
    ["/v1/qa-sessions", "/v1/qa-sessions/1/messages"],
)
def test_an_out_of_range_page_size_is_a_pydantic_422(api: _Api, path: str, raw: str) -> None:
    """越界**不夹取**：夹取会让 `has_more` 与游标跟着实际条数走，翻页步长成两套数。

    `meta.problems` 在场是「这是 pydantic 产的而不是服务层那发裸 `ValueError` 被 local 档糖成
    422」的唯一分辨器（`rules/http-entry.md` 那条等价变异：两种 422 在替身级状态码同形）。
    """
    response = _send(api, "get", f"{path}?page_size={raw}")

    assert response.status_code == 422, raw
    assert _problem_fields(response) == ["query.page_size"], raw


def test_the_two_cursors_have_different_lower_bounds(api: _Api) -> None:
    """两枚游标的**下界不同**，而且是三种结局：会话负数 422、会话 0 也 422、消息 0 是 200。

    这一发是那条 `ge=0` 与 `gt=0` 的分界本身。它最容易被「顺手统一」掉——两枚都叫游标、
    都在同一个文件里相隔三十行，而写成一致后**没有任何编译错误**：改 `ge`→`gt` 会让
    「从序号 0 之后续翻」这个合法游标位 422 掉，症状是第二页永远读不出来，看起来完全像
    一条正常的边界校验。反向改 `gt`→`ge` 会让 `before_id=0` 过闸，而自增主键从 1 起，
    `id < 0` 恒假 ⇒ 空页，读起来像「数据被删了」。

    消息那一支的 422 由下面 `test_an_out_of_range_cursor_upper_bound_is_422` 之外另给的
    负数档钉（`after_ordinal=-1` ⇒ 422），两半合起来才画出那一条开区间下界。
    """
    session_id = api.seed_thread(owner_id=api.world.admin_id, turns=1)

    negative = _send(api, "get", "/v1/qa-sessions?before_id=-1")
    zero_session = _send(api, "get", "/v1/qa-sessions?before_id=0")
    zero_message = _send(api, "get", f"/v1/qa-sessions/{session_id}/messages?after_ordinal=0")
    negative_message = _send(api, "get", f"/v1/qa-sessions/{session_id}/messages?after_ordinal=-1")

    assert negative.status_code == zero_session.status_code == 422
    assert _problem_fields(negative) == ["query.before_id"]
    assert _problem_fields(zero_session) == ["query.before_id"]
    assert zero_message.status_code == 200
    assert [item["ordinal"] for item in _messages(zero_message)] == [1]
    assert negative_message.status_code == 422
    assert _problem_fields(negative_message) == ["query.after_ordinal"]


@pytest.mark.parametrize("raw", [str(-7), "0", str(BIGINT_SIGNED_MAX + 1), "abc", "1.5"])
def test_an_out_of_shape_path_coordinate_is_422_not_500(api: _Api, raw: str) -> None:
    """路径里的会话坐标五档越界各配一发：坏形状该报 422，走到驱动层就是 500。

    `2**70` 那一档是既有实测的反面（SQLite 绑定参数期抛 `OverflowError`，而 `errors.py` 没有
    `ValueError`/`OverflowError` 映射 ⇒ 用户侧 500，规矩 21）。`0` 与负数由 `gt=0` 挡——
    自增主键从 1 起，`0` 匹配不到任何行，放它过闸就是把客户端笔误说成「会话不存在」。
    """
    response = _send(api, "get", f"/v1/qa-sessions/{raw}/messages")

    assert response.status_code == 422, raw
    assert _problem_fields(response) == ["path.session_id"], raw


@pytest.mark.parametrize("raw", ["0", "-1", str(BIGINT_SIGNED_MAX + 1)])
def test_an_out_of_range_cursor_upper_bound_is_422(api: _Api, raw: str) -> None:
    """游标的下界与上界都在 pydantic 挡掉（`before_id` 那一族：
    `gt=0` 与 `le=BIGINT_SIGNED_MAX`）。
    """
    response = _send(api, "get", f"/v1/qa-sessions?before_id={raw}")

    assert response.status_code == 422, raw
    assert _problem_fields(response) == ["query.before_id"], raw


# ---------------------------------------------------------------- 七、JSON 三列的 [] 与 null


def test_a_recognisable_json_list_is_echoed_element_for_element(api: _Api) -> None:
    """正对照：真清单原样交出，含元素内部的键。没有这一发，下面三发可以靠「恒 null」蒙过。"""
    session_id = api.seed_session(owner_id=api.world.admin_id, kb_ids=[7, 9])
    message_id = api.seed_message(
        session_id,
        ordinal=0,
        role=MessageRole.ASSISTANT.value,
        citations=[{"index": 1, "document_id": 3}],
        degraded_codes=["upstream_timeout"],
    )

    entry = _sessions(_send(api, "get", "/v1/qa-sessions"))[0]
    row = _messages(_send(api, "get", f"/v1/qa-sessions/{session_id}/messages"))[0]

    assert entry["kb_ids"] == [7, 9]
    assert row["citations"] == [{"index": 1, "document_id": 3}]
    assert row["degraded_codes"] == ["upstream_timeout"]
    assert message_id > 0


@pytest.mark.parametrize(
    ("poison", "key"),
    [("kb_ids", "kb_ids"), ("citations", "citations"), ("degraded_codes", "degraded_codes")],
)
def test_a_json_column_holding_an_object_reads_back_as_null(
    api: _Api, poison: str, key: str
) -> None:
    """认不出的一格交 `null`：`[]` 已经被占用了，它说的是「确实一个都没有」。

    三列各一发，因为三处的**读者不同**（会话的选库范围、答案的引用清单、降级码清单），
    而 `_json_list` 是一处共用——共用一处的判定在某一列上写歪（例如给 citations 补一句
    `or []`）只有那一发会红。行为是「不抛、不修数据、不报警」：那三列没有第二处真值可重算，
    而把它翻成 409 会让整场历史读不出来（回显读的取向，`reads.py` 口径三）。

    涂层必须是**合法 JSON**：写一坨非 JSON 文本会炸在 SQLAlchemy 的 JSON 解码器上而不是炸在
    我方判定上，那是另一种坏法且不在本轮射程。真库那一档已结：MySQL 压根不让它落下
    （`tests/test_api_qa_sessions_mysql.py::test_a_json_column_refuses_non_json_text` 现量 3140），
    所以替身级这条「塞一句人话」的演法**比生产宽**。
    """
    session_id = api.seed_session(owner_id=api.world.admin_id)
    message_id = api.seed_message(session_id, ordinal=0)
    raw = json.dumps({"not": "a list"})
    getattr(api, f"poison_{poison}")(message_id if poison != "kb_ids" else session_id, raw)

    source = (
        _sessions(_send(api, "get", "/v1/qa-sessions"))
        if key == "kb_ids"
        else _messages(_send(api, "get", f"/v1/qa-sessions/{session_id}/messages"))
    )

    assert source[0][key] is None


# ---------------------------------------------------------------- 八、脏枚举原样交出


def test_a_dirty_role_is_echoed_rather_than_refused(api: _Api) -> None:
    """判定读（`recent_turns`）遇脏 `role` 抛 409，回显读**原样交出**——同一枚脏串，两种下场。

    对照格点名：`tests/test_qanswer_records.py::test_a_dirty_role_on_a_history_row_is_refused_rather_than_guessed`。
    两侧共用 `_DIRTY_ROLE = "robot"`，所以这两发比的确实是「同一列同一值」而不是两个场景。
    为什么不统一：把 409 搬过来，运维就看不见自己塞了什么（详情读不到就修不了，与知识库
    `status` 那一格同一条理由）；把回显搬去喂模型，脏行会被当成「用户说过的话」而它是模型写的。

    后半句是这一发的另一半：界面上的分派交给「∉ 放行集」而不是 `=== null`
    （`.claude/rules/web.md`），
    因为真 MySQL（非严格模式）会把这一格折成**空串**——既不是合法档也不是 null，现量在
    `tests/test_api_qa_sessions_mysql.py::test_a_dirty_role_becomes_an_empty_string_when_strict_mode_is_off`。
    替身级交出 `"robot"`、真库交出 `""`，同一句判定两侧都得成立。
    """
    session_id = api.seed_session(owner_id=api.world.admin_id)
    message_id = api.seed_message(session_id, ordinal=0)
    api.poison_role(message_id)

    row = _messages(_send(api, "get", f"/v1/qa-sessions/{session_id}/messages"))[0]

    assert row["role"] == _DIRTY_ROLE
    assert api.read_role(message_id) == _DIRTY_ROLE


def test_a_dirty_channel_is_echoed_and_breaks_nothing(api: _Api) -> None:
    """`channel` 同理：脏值交出，且**同一页里别的行不受牵连**。

    这一发的承重处在那半句「别的行不受牵连」：详情窄读自判（一行脏 ⇒ 那一行 409）在列表上是
    不可接受的形状——一整页里一行脏就让整页 409，是 `services/documents/reads.py` 那条刻意不对称
    的同族。这里选的是「逐列窄读 + 不自判」，所以整页照常交。
    """
    dirty = api.seed_session(owner_id=api.world.admin_id, title="脏的那场")
    clean = api.seed_session(owner_id=api.world.admin_id, title="好的那场")
    api.poison_channel(dirty)

    entries = _sessions(_send(api, "get", "/v1/qa-sessions"))
    by_id = {item["session_id"]: item for item in entries}

    assert by_id[dirty]["channel"] == _DIRTY_CHANNEL
    assert by_id[clean]["channel"] == "web"
    assert api.read_channel(dirty) == _DIRTY_CHANNEL


# ---------------------------------------------------------------- 九、读端不筛 is_closed


def test_a_closed_session_is_still_listed_and_still_readable(api: _Api) -> None:
    """已关闭的会话在**读侧**照常出现，正文也照读——关闭只挡新写（`records.py:load_qa_session`）。

    前态由 `api.close_session` 裸 SQL 造：`is_closed` 今天**零写者**改回 true，
    所以这一格在产品线路上
    **不可观测**，本发钉的是「读侧谓词的形状」而不是「有人关过会话」。别把它写成本轮已观测的事实
    （规矩 10 / 24，`reads.py` 口径二）。

    它挡的具体改动是给读端「顺手加一句」`is_closed.is_(False)`——那与写端同形，看起来像整理，
    而下场是历史列表少一场对话且没有任何提示（归档库必须仍在列，同一族）。
    """
    session_id = api.seed_thread(owner_id=api.world.admin_id, turns=1)
    api.close_session(session_id)

    listed = _sessions(_send(api, "get", "/v1/qa-sessions"))
    rows = _messages(_send(api, "get", f"/v1/qa-sessions/{session_id}/messages"))

    assert [item["session_id"] for item in listed] == [session_id]
    assert listed[0]["is_closed"] is True
    assert [item["ordinal"] for item in rows] == [0, 1]


# ---------------------------------------------------------------- 十、服务层直调


def test_the_service_layer_rejects_a_nonsense_page_size_and_cursor(api: _Api) -> None:
    """绕开 pydantic 的下游仍挡得住：`reads.py` 那四句裸 `ValueError` 各一发（规矩 21 的反面）。

    这条通路今天**没有 HTTP 入口**（两枚端点都带 `ge` / `gt` 标注），正是它需要服务层那道闸的理由——
    候选是运维脚本与将来的 CLI，而 `make test` 全绿对它们一个字都不证。
    断的是**异常类型**不是状态码。

    消息侧那发 `page_size` **必须单独打**：它与列表侧那句是同形状的两份拷贝（两个函数各自判形，
    不是共用一枚 helper），于是「page_size 那一族有锚」是个错觉——按名字数句子会数到两处，
    按通路数断言只有一处（2026-12-18 现量：首版就是这么漏的，判据见
    `grep -c 'page_size=0' tests/test_api_qa_sessions.py`）。
    另一格顺带量到：消息侧的判形排在 `_require_own_session` **之前**，所以
    `page_size=0` 配别人的会话 id 先到的是那句 `ValueError` 而不是 404——它不泄露存在性
    （两种下场都不回内容），但「归属永远先于形状」在这一句上**不成立**，别把它当同一族的锚。

    消息那一发**必须先 seed 一枚真会话**，这不是铺垫而是读数：`read_qa_messages` 里
    `_require_own_session` 排在游标判形**之前**，所以拿一个不存在的 `session_id` 直调，
    先到的是 404 `会话不存在` 而不是那句 `ValueError`（第一版就是这么红的）。
    归属永远先于形状——这一格顺序对了，端点才做不成「用坏游标探测会话 id 属于谁」的预言机。
    """
    session_id = api.seed_session(owner_id=api.world.admin_id)

    with api.world.factory() as session:
        with pytest.raises(ValueError, match="page_size 必须是正整数"):
            reads.list_qa_sessions(
                session, tenant_id=api.world.tenant_id, owner_id=api.world.admin_id, page_size=0
            )
        with pytest.raises(ValueError, match="before_id 是整数游标"):
            reads.list_qa_sessions(
                session,
                tenant_id=api.world.tenant_id,
                owner_id=api.world.admin_id,
                page_size=10,
                before_id="3",  # type: ignore[arg-type]
            )
        with pytest.raises(ValueError, match="after_ordinal 是整数游标"):
            reads.read_qa_messages(
                session,
                tenant_id=api.world.tenant_id,
                owner_id=api.world.admin_id,
                session_id=session_id,
                page_size=10,
                after_ordinal="3",  # type: ignore[arg-type]
            )
        with pytest.raises(ValueError, match="page_size 必须是正整数"):
            reads.read_qa_messages(
                session,
                tenant_id=api.world.tenant_id,
                owner_id=api.world.admin_id,
                session_id=session_id,
                page_size=0,
            )


def test_a_non_positive_actor_coordinate_is_a_bare_value_error(api: _Api) -> None:
    """`owner_id=0` 在服务层就抛——它不是「查无此人」而是「这个坐标本身不合法」。

    `require_positive_id` 是全仓共用的那一枚（`workers/checks.py`），`bool` 也被它收掉：
    `owner_id=False` 若放行就会安静地查「用户 0」。
    经 HTTP 到不了这一格（`ActorDep` 已保证人是正的），
    所以只能直调——这一发存在的理由是「别把两个 0 当同一个 0」。
    """
    with api.world.factory() as session:
        with pytest.raises(ValueError, match="owner_id 必须是正整数"):
            reads.list_qa_sessions(session, tenant_id=api.world.tenant_id, owner_id=0, page_size=10)
        with pytest.raises(ValueError, match="session_id 必须是正整数"):
            reads.read_qa_messages(
                session,
                tenant_id=api.world.tenant_id,
                owner_id=api.world.admin_id,
                session_id=0,
                page_size=10,
            )


def test_an_off_http_overflowing_cursor_is_clamped_rather_than_crashing(api: _Api) -> None:
    """越界游标的**夹取**只能在服务层量到：pydantic 那侧 `le=BIGINT_SIGNED_MAX` 先把它 422 掉了。

    两枚夹子各挡一种坏法，且都不是装饰：
    - `before_id` 夹上界。不夹就是把 `2**70` 直接送进 `id < :bound`——SQLite 绑定参数期
      `OverflowError` → 用户侧 500（既有实测，`rules/http-entry.md`）。夹完是「回到第一页」。
    - `after_ordinal` 夹的是**比较值**而不是谓词上界：`max(after_ordinal, -1)` 让负数落回
      「比所有序号都小」，于是自然读全量而不是空页。方向反过来（夹谓词常量）会让 `Integer` 列
      在 SQLite 上撞同一次 `OverflowError`。

    这两件事在 HTTP 面**结构上测不到**（上面几发 422 就是证据），所以本文件留一发直调。
    """
    session_id = api.seed_thread(owner_id=api.world.admin_id, turns=1)

    with api.world.factory() as session:
        newest = reads.list_qa_sessions(
            session,
            tenant_id=api.world.tenant_id,
            owner_id=api.world.admin_id,
            page_size=10,
            before_id=BIGINT_SIGNED_MAX + 1,
        )
        head = reads.read_qa_messages(
            session,
            tenant_id=api.world.tenant_id,
            owner_id=api.world.admin_id,
            session_id=session_id,
            page_size=10,
            after_ordinal=-8,
        )
        tail = reads.read_qa_messages(
            session,
            tenant_id=api.world.tenant_id,
            owner_id=api.world.admin_id,
            session_id=session_id,
            page_size=10,
            after_ordinal=BIGINT_SIGNED_MAX + 1,
        )

    assert newest.next_before_id is not None and newest.has_more is False
    assert [row.ordinal for row in head.items] == [0, 1]
    assert [row.ordinal for row in tail.items] == []
    assert tail.next_after_ordinal is None
