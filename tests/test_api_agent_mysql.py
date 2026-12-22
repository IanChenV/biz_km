r"""agent 链在**真 MySQL 8.4** 上端到端：跨连接的提交与回滚、审计 detail 的 JSON 列、外键行
**证明范围**：本档只把 **MySQL 换成真库**（`mysql8_engine` + 已升到 head 的 scratch 库），向量与生成
仍是替身（`SearchStub` + `StubEmbedder` + `AgenticChatStub`）。所以它证的是**落库那一侧**——闸序、
上下文收缩、预算、模型答得好不好，本档一个字都不主张。四样前置都真、且要「固定管线与 agent 两条链
同问句同身份」的对比读数那一档是 `tests/test_agent_flow_server.py`，本档不顶它。

**为什么另起一份装配而不是借 `build_world`**：那一份的引擎写死 `create_engine("sqlite:///…")`，
没有换库的缝（它的 `chat_factory` 那一格换的是**注入件**而不是库）。本文件因此**借字段表不借装配**：
`World` 与它的 `arm` / `post` / `headers` 从对面 import，`engine` 与 `factory` 两格换成真库。
借而不是重抄的理由与 `tests/test_api_agent.py` 同源——两条链路是**同一枚端点的同一批落库行**，
再养一份现场就是给「一次 agent 问答写几行」找第二个真值源。代价同族登记：**改 `test_api_chat.py`
的 `World` 字段表会红到这一档**（`rules/evaluation.md` 那条同款）。
租户 id 必须显式给：工厂不开放 `Tenant.id`，而自增号会让 `_wipe` 的 `where tenant_id = :t`
删不到本轮的行。

**四发各自只在真库上有答案**（每格替身级为什么出不来写在它自己的 docstring 里，这里是索引）：

1. 一次 agent 问答落下的五行（1 行会话 + 2 行消息 + 2 行工具账）在**第二根物理连接**上
   同时可见——那处提交点真的提交过，而不是「我这条会话还没忘」。
2. `audit_log.detail` 的**嵌套**形状（`arguments` 是映射、`codes` 是数组且有一枚空数组）落进真库的
   JSON 列。`audit_log` 的真库写者此前只有登录那一族（`tests/test_auth_mysql.py`），而它递的是
   **平铺** detail——`[]` 与 `NULL` 分不分得开在那一族上压根不成为问题。
3. 答案行 INSERT 失败时审计行 flush 过但**从未提交给任何人**（回滚跨连接成立），且摘掉注入后同一条
   链照样写得出那五行——否则「0 行」可以是「链压根没跑」。
4. `audit_log.actor_id` 那条外键在真 InnoDB 上**存在**，且 `ON DELETE SET NULL` 的落法是「人没了、
   账还在」。同族对照格（`test_the_sqlite_control_keeps_a_dangling_actor_id`）把 SQLite 那一侧一并
   取回来：没开 `foreign_keys` 的引擎删人后把 `actor_id` **原样留着**，于是「SET NULL」在那一档
   不是恒真而是**问不出这个问题**（本仓替身档正是那种引擎，现量方 `tests/test_roster_support.py`）。

**三处不进结论**：`elapsed_ms` 与整发墙钟是读数不是契约（别据此设 SLO，同 `rules/model-access.md`
步 X 那条）；`mysql8_engine` 的两道 skip（没配口令 / 不是 8.x）在本档**仍是 skip 而不是 fail**——
看 passed 数不要看退出码（规矩 24）。最后一条是反证那通的读法：`MYSQL_PORT=1` 那一通是
`4 errors + 1 passed`，**那 1 passed 是第 5 格的 SQLite 对照**，它不碰真库因此照跑——
别把它读成「MySQL 还是通了一半」。
"""

from __future__ import annotations

import os
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from starlette.testclient import TestClient

import factories as f
import kb.db.models  # noqa: F401  # 登记全部模型，对照格那句 create_all 要它
from kb.api.chat import CHAT_MODE_AGENT
from kb.core.db_sync import build_session_factory
from kb.db.base import Base
from kb.db.models import Tenant
from kb.db.models.acl import DocumentAcl
from kb.db.models.audit import AuditLog
from kb.db.models.enums import AclSource, PrincipalType
from kb.llm.policy import model_chain
from kb.llm.wiring import default_profile_from_settings, embedding_spec_from_settings
from kb.main import create_app
from kb.services.agent.ledger import AUDIT_ACTION, AUDIT_TARGET_TYPE
from kb.services.agent.tools.mock import MOCK_SEEDED_MONTH
from kb.services.generation.outcome import GenerationCode
from kb.services.retrieval.citations import text_digest
from mysql_race_support import mysql8_engine
from stubs import (
    AgenticChatStub,
    ChatChunk,
    SearchStub,
    StubEmbedder,
    assistant_with_calls,
    identity_reranker,
)
from test_api_chat import (
    ANSWER,
    QUESTION,
    TEXTS,
    World,
    chat_settings,
    frame_of,
    frames_of,
    names,
)

pytestmark = pytest.mark.integration

if os.environ.get("RUN_INTEGRATION") != "1":
    pytest.skip(
        "集成测试需显式开启：RUN_INTEGRATION=1（且 MYSQL_* 指得到一个真 MySQL）",
        allow_module_level=True,
    )

REPO_ROOT = Path(__file__).resolve().parents[1]

#: 真库档现量未占用的号（判据 `grep -rn "^_TENANT = " tests/*.py`：到 990_117 与 991_001 已占）。
_TENANT = 990_121

_LOCK_WAIT_SECONDS = 2
_LOCK_WAIT_STATEMENT = "set session innodb_lock_wait_timeout = {seconds}"

_SCHEMA_SCOPE = "table_schema = database()"

#: 注入用的一枚哨件串：它同时是「红话里有没有回显异常原文」的判据。
_MARKER = "哨件正文不得外泄"

_INTERNAL_MESSAGE = "服务内部错误"

#: agent 决策剧本：一条检索 + 一条业务网关，与 `tests/test_api_agent.py` 同形状。
#: 写成**函数**而不是模块常量——`add_messages` 按消息 id 合并，两发请求复用同一条对象会互相吃掉。
_SEARCH_QUERY = "差旅报销 发票 额度标准"


def _decisions() -> Sequence[Any]:
    return (
        assistant_with_calls(
            [
                ("kb_search", {"query": _SEARCH_QUERY}, "call-kb"),
                ("expense_report", {"period": MOCK_SEEDED_MONTH.as_string()}, "call-expense"),
            ]
        ),
    )


#: 清场次序按**现量的**外键边排（不是按表名猜，`rules/evaluation.md` 那条口径）：
#: `qa_message.session_id` 挂着 `qa_session` 且是 CASCADE，所以把它排在前面**不是必需而是纪律**——
#: 靠级联顺手清会把「漏删一张表」洗成绿（同 2026-12-17 步 E' 的 S4）。
_WIPE_TABLES = (
    "audit_log",
    "qa_message",
    "qa_session",
    "document_acl",
    "chunk",
    "document_version",
    "document",
    "knowledge_base",
    "label_assignment",
    "department_closure",
    "department_membership",
    "department",
    "user",
)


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
def world(engine: Engine) -> Iterator[World]:
    """每发一份新现场。

    不 dispose 引擎——模块级那份才是所有者；`test_api_chat.build_world` 之所以 dispose，
    是因为它自己造的 SQLite 引擎只活一发放。
    """
    _wipe(engine)
    built = _build(engine)
    try:
        yield built
    finally:
        _wipe(engine)


def _wipe(eng: Engine) -> None:
    """只删本文件那一枚租户。表名是写死的字面量，不是外来输入。"""
    with eng.begin() as conn:
        for table in _WIPE_TABLES:
            conn.execute(text(f"delete from {table} where tenant_id = :t"), {"t": _TENANT})
        conn.execute(text("delete from tenant where id = :t"), {"t": _TENANT})


def _build(engine: Engine) -> World:
    """真库上的问答现场，逐格与 `test_api_chat.build_world` 同形（只有库不同）。"""
    factory = build_session_factory(engine)
    with factory() as session:
        seeded = _seed(session)
    tenant_id, alice_id, bob_id, kb_id, document_id, version_id, chunk_ids = seeded

    settings = chat_settings()
    spec = embedding_spec_from_settings(settings)
    index = SearchStub()
    embedder = StubEmbedder(spec=spec, log=[])
    profile = default_profile_from_settings(settings)
    # 剧本按**档位模型链**逐名给：只写链首的话，降级分支一旦被走到就是替身里的 KeyError
    chat = AgenticChatStub(
        _decisions(), {name: [[ChatChunk(ANSWER)]] for name in model_chain(profile)}
    )
    app = create_app(
        settings,
        session_factory=factory,
        index_client=index,
        embedder=embedder,
        reranker=identity_reranker(),
        chat=chat,
    )
    return World(
        client=TestClient(app),
        app=app,
        index=index,
        embedder=embedder,
        chat=chat,
        factory=factory,
        engine=engine,
        settings=settings,
        tenant_id=tenant_id,
        alice_id=alice_id,
        bob_id=bob_id,
        kb_id=kb_id,
        document_id=document_id,
        version_id=version_id,
        chunk_ids=chunk_ids,
    )


def _seed(session: Session) -> tuple[int, int, int, int, int, int, tuple[int, ...]]:
    """租户 + 两部门两人 + 一篇两块的知识库，外加 alice 的一条 `document_acl`。

    与对面那档唯一的不同是 `Tenant(id=_TENANT, …)` 显式带号（清场要按号删）。
    id 在会话关闭前取成标量：流式响应会 expire 对象，之后再碰主键会为读 id 重载整行，
    撞上枚举列的行加载期炸点（规矩 11）。
    """
    tenant = Tenant(id=_TENANT, name="Acme", slug="agent-mysql")
    session.add(tenant)
    session.flush()
    finance = f.make_department(session, tenant, "财务部")
    legal = f.make_department(session, tenant, "法务部")
    alice = f.make_user(session, tenant, "alice", primary_dept_id=finance.id)
    bob = f.make_user(session, tenant, "bob", primary_dept_id=legal.id)
    kb = f.make_kb(session, tenant, "hr")
    document = f.make_document(session, tenant, kb, title="差旅报销制度")
    version = f.make_version(session, tenant, document, chunk_count=len(TEXTS), is_active=True)
    chunks = [
        f.make_chunk(session, tenant, version, ordinal=position, text=text)
        for position, text in enumerate(TEXTS)
    ]
    for chunk in chunks:
        # 工厂把 `text_sha256` 钉成 `0`*64 且不收这个 kwarg，只能事后赋值。
        # 不改成真摘要，每条命中都判成 `text_drift`，整批发就红在引用层而不是被测形状上。
        chunk.text_sha256 = text_digest(chunk.text)
    session.add(
        DocumentAcl(
            tenant_id=tenant.id,
            document_id=document.id,
            principal_type=PrincipalType.USER.value,
            principal_ref=str(alice.id),
            source=AclSource.LEVEL.value,
        )
    )
    seeded = (
        int(tenant.id),
        int(alice.id),
        int(bob.id),
        int(kb.id),
        int(document.id),
        int(version.id),
        tuple(int(chunk.id) for chunk in chunks),
    )
    session.commit()
    return seeded


def _ask(world: World) -> tuple[str, list[tuple[str, dict[str, Any]]]]:
    """打**一发** agent 请求，回 `(request_id, 帧表)`。

    只发一发的理由是断言要落在同一批行上：第一版在这里又补了一发取 `meta`，于是「一次问答
    写几行」被自己写成两发，会话计数恒红（红得对，但红在量具上）。
    """
    world.arm(0, 1)
    response = world.post(mode=CHAT_MODE_AGENT)
    assert response.status_code == 200, response.text
    request_id = str(response.headers.get("x-request-id") or "")
    assert request_id, "响应没带 x-request-id——审计行的归属键就没了"
    return request_id, frames_of(response)


def _audit_view(eng: Engine, request_id: str) -> list[dict[str, Any]]:
    """**另一根物理连接**上按 `(租户, 请求)` 取审计行的库侧读数。

    `mysql8_engine` 走 `NullPool`：每次 `connect()` 都是一根新连接，所以这里读到的是「别的连接
    此刻也看得见」的东西，不是「我这条会话还没忘」。三列 JSON 侧的读数（`step` / `codes_kind` /
    `argument_query`）走 MySQL 的 JSON 路径函数——替身档那一列是 TEXT，这几句压根没有对应的问题。
    不 `select *`：`detail` 要的是**串**（判 JSON 与 TEXT 的分工），其余字段各自点名。
    """
    statement = text(
        "select id, action, target_type, target_id, actor_id, "
        "cast(json_extract(detail, '$.step') as unsigned) as step, "
        "json_type(json_extract(detail, '$.codes')) as codes_kind, "
        "json_unquote(json_extract(detail, '$.arguments.query')) as argument_query, "
        "cast(detail as char) as detail_text "
        "from audit_log where tenant_id = :t and request_id = :r order by id"
    )
    with eng.connect() as conn:
        found = conn.execute(statement, {"t": _TENANT, "r": request_id})
        return [dict(row._mapping) for row in found]


def _typed_details(eng: Engine, request_id: str) -> list[dict[str, Any]]:
    """同一批行的**类型化**读数：走 ORM 的 `JSON` 列，所以 `codes` 回来就是 Python 对象。

    与 `_audit_view` 分开是刻意的：前者问「库里那一列怎么存」，后者问「我们读出来是什么」。
    空数组在后者上是 `[]`、在前者上是 `ARRAY`——合成一列就看不出「`[]` 被读成 `None`」那一族坏法。
    定序在这里取 `id`（`_audit_view` 同款），它与 `detail.step` 的同序由第 1 格钉住。
    """
    statement = (
        select(AuditLog.detail)
        .where(AuditLog.tenant_id == _TENANT, AuditLog.request_id == request_id)
        .order_by(AuditLog.id)
    )
    with Session(eng) as session:
        return [dict(row[0]) for row in session.execute(statement).all()]


# ---------------------------------------------------------------- 1 端到端：五行在第二根连接上


def test_one_agent_turn_lands_five_rows_a_second_connection_reads(world: World) -> None:
    """agent 链在真 InnoDB 上写满五行，且**另一根物理连接**同时读得到。

    替身级出不来这一格：`build_world` 的读回走的是**同一个会话工厂**，SQLite 上也没有 InnoDB 的
    连接级隔离，所以「别人看得见的五行」与「我自己还没忘的五行」在那一档是同一句话。
    真库上它们是两个命题——`_run_turn` 里那句 `session.commit()` 只在真库上被第二根连接验过。

    对账同时覆盖对外那两枚 id：`meta.session_id` 必须就是库里的会话行，否则界面拿到的是一枚
    指向不存在记录的指针（`qa_session.id` 是自增主键，编不出来）。
    """
    request_id, frames = _ask(world)
    meta = frame_of(frames, "meta")
    done = frame_of(frames, "done")
    # 只判首尾：agent 档自 2026-12-21 起也发 delta（`tests/test_api_agent.py` 那发恒等锚管枚数），
    # 而这一发的承重格是「另一根连接读得到那五行」；把 delta 枚数抄在这里，就是给
    # 同一个事实开出第二处真值源。
    order = names(frames)
    assert order[0] == "meta" and order[-1] == "done", order

    with world.engine.connect() as conn:
        sessions = conn.execute(
            text("select id, title, owner_id from qa_session where tenant_id = :t"),
            {"t": _TENANT},
        ).all()
        messages = conn.execute(
            text(
                "select role, ordinal, content from qa_message where tenant_id = :t "
                "order by session_id, ordinal"
            ),
            {"t": _TENANT},
        ).all()
    audit = _audit_view(world.engine, request_id)

    assert len(sessions) == 1, f"一次问答写出 {len(sessions)} 行会话"
    assert int(sessions[0][0]) == int(meta["session_id"]), "meta 报的会话号在库里不存在"
    # 逐字相等是这一格的真读数：`utf8mb4_0900_ai_ci` 下中文标题与正文既不截也不换码点。
    assert str(sessions[0][1]) == QUESTION
    assert int(sessions[0][2]) == world.alice_id

    booked = [(str(row[0]), int(row[1]), str(row[2])) for row in messages]
    assert booked == [("user", 0, QUESTION), ("assistant", 1, ANSWER)], f"两行落库形状是 {booked}"
    assert done["role"] == "assistant"
    assert done["ordinal"] == 1

    assert [str(row["target_id"]) for row in audit] == ["kb_search", "expense_report"]
    assert [int(str(row["step"])) for row in audit] == [1, 2]
    assert {str(row["action"]) for row in audit} == {AUDIT_ACTION}
    assert {str(row["target_type"]) for row in audit} == {AUDIT_TARGET_TYPE}
    assert [int(str(row["actor_id"])) for row in audit] == [world.alice_id, world.alice_id]

    # `audit_log.id` 与 `detail.step` 同序只是**本轮**的读数（同一事务内串行插入），不是契约：
    # 定序依据永远是 `step`（`services/agent/ledger.py` 那条口径，`created_at` 只有秒精度）。
    ids = [int(str(row["id"])) for row in audit]
    assert ids == sorted(ids)


# ------------------------------------------------------------------ 2 审计 detail 落在真 JSON 列


def test_the_nested_detail_lands_in_a_real_json_column(world: World) -> None:
    """`detail` 的嵌套映射与**空数组**在真库上落成 JSON，且 `[]` 与 `NULL` 分得开。

    这一格量的东西在替身级不存在，而不是「替身级没量准」：SQLite 把 `JSON` 渲染成 TEXT，
    于是「这一列是不是 JSON 类型」「`json_type()` 回什么」两个问题都没有答案。
    `audit_log` 的真库写者此前只有登录那一族（`tests/test_auth_mysql.py`），而它递的是平铺 detail——
    数组那一半（`codes`）今天第一次进真库，**恰好是空数组那一枚**，也就是最容易和 `NULL`
    混成一档的形状。

    脱敏负断言一并留在这里而不是另开一发：它判的是**库里那一串**，与列类型同一个观测量。
    检索那一发的参数含空白 ⇒ 整串遮成 `<masked:N chars>`；业务工具那一发不含空白 ⇒ 原样。
    """
    request_id, _ = _ask(world)

    with world.engine.connect() as conn:
        column = conn.execute(
            text(
                "select data_type from information_schema.columns "
                f"where {_SCHEMA_SCOPE} and table_name = 'audit_log' and column_name = 'detail'"
            )
        ).scalar_one()
    assert str(column) == "json", f"audit_log.detail 此刻的列类型是 {column!r}，不是 json"

    rows = _audit_view(world.engine, request_id)
    assert [str(row["codes_kind"]) for row in rows] == ["ARRAY", "ARRAY"], (
        f"库侧 codes 的形状：{[row['codes_kind'] for row in rows]}"
    )
    assert str(rows[0]["argument_query"]) == f"<masked:{len(_SEARCH_QUERY)} chars>"

    details = _typed_details(world.engine, request_id)
    keys = sorted({"step", "call_id", "ok", "elapsed_ms", "arguments", "codes"})
    assert [sorted(detail) for detail in details] == [keys, keys]
    assert details[0]["codes"] == [], "空数组被读成了别的东西——那一格与「没降级」就不是一回事了"
    assert details[1]["codes"] == [GenerationCode.BUSINESS_DATA_SIMULATED.value]
    assert details[0]["arguments"] == {"query": f"<masked:{len(_SEARCH_QUERY)} chars>"}
    assert details[1]["arguments"] == {"period": MOCK_SEEDED_MONTH.as_string()}
    assert details[0]["ok"] is True
    assert details[1]["ok"] is True

    dumped = "".join(str(row["detail_text"]) for row in rows)
    assert QUESTION not in dumped
    assert ANSWER not in dumped


# ------------------------------------------------------------------ 3 flush 过但从未提交给任何人


def test_the_flushed_audit_rows_never_reach_another_connection_when_the_answer_fails(
    world: World,
) -> None:
    """答案行 INSERT 失败 ⇒ 审计行在**第二根连接**上是零行；摘掉注入后同一条链写得出五行。

    替身级的同款断言（`tests/test_api_agent.py` 差异 3 那一发）数的是同一个工厂出来的会话，
    它只能说「我这条会话看不见」。真库上这句话强得多：`NullPool` 下回读那根是**另一根物理连接**，
    于是「flush 过但没提交」这个中间态被证明**从未对外可见**——这才是「孤儿审计行」的定义性判据
    （那张表是合规回看的唯一凭据，`services/auth/audit.py` 模块头同款取舍）。

    正对照是承重的而不是凑数：没有它，「0 行」与「注入压根没生效 / 链压根没跑」同形。
    空转闸 `counter == 2` 挡的是另一头（注入打在问题行上就测不到这里）。
    """
    counter = {"messages": 0}

    def trip_on_second(
        _conn: Any,
        _cursor: Any,
        statement: str,
        _parameters: Any,
        _context: Any,
        _executemany: Any,
    ) -> None:
        if not statement.lstrip().upper().startswith("INSERT INTO QA_MESSAGE"):
            return
        counter["messages"] += 1
        if counter["messages"] == 2:
            raise RuntimeError(_MARKER)

    world.arm(0, 1)
    event.listen(world.engine, "before_cursor_execute", trip_on_second)
    try:
        response = world.post(mode=CHAT_MODE_AGENT)
    finally:
        event.remove(world.engine, "before_cursor_execute", trip_on_second)

    failed_id = str(response.headers.get("x-request-id") or "")
    frames = frames_of(response)
    # 同上：注入点排在整段生成之后，所以 `error` 之前会有一串 delta——「吐出去的收不回去」
    # 在真库上同样成立，而这一发的承重格是「审计行随答案一起回滚」。
    order = names(frames)
    assert order[0] == "meta" and order[-1] == "error", order
    error = frame_of(frames, "error")
    assert error["code"] == "internal_error"
    assert error["message"] == _INTERNAL_MESSAGE
    assert _MARKER not in str(error)
    assert counter["messages"] == 2, "注入点没打在该打的那一发上，这条用例是空转"

    assert _audit_view(world.engine, failed_id) == []
    with world.engine.connect() as conn:
        leftovers = conn.execute(
            text(
                "select (select count(*) from qa_session where tenant_id = :t), "
                "(select count(*) from qa_message where tenant_id = :t)"
            ),
            {"t": _TENANT},
        ).one()
    assert [int(str(value)) for value in leftovers] == [0, 0], (
        f"回滚后库里还剩 {leftovers} 行，那处提交点不是原子的"
    )

    # 正对照：同一条链摘掉注入照样写满，且同一根回读通路读得出来（只数消息与工具账四行）。
    request_id, _ = _ask(world)
    assert len(_audit_view(world.engine, request_id)) == 2
    with world.engine.connect() as conn:
        booked = conn.scalar(
            text("select count(*) from qa_message where tenant_id = :t"), {"t": _TENANT}
        )
    assert int(str(booked)) == 2


# -------------------------------------------------------- 4 外键在真库上存在，它挡的是人不是账


def test_hard_deleting_the_actor_nulls_the_link_and_keeps_the_rows(world: World) -> None:
    """硬删 alice：审计行**留下**、`actor_id` 抹成 NULL；同形状的 SQLite 是另一种下场。

    两件事分开证，因为它们是两种证据：

    - **约束存在**：`information_schema.referential_constraints` 回 `SET NULL`。替身档连这一问都没有
      ——本仓 SQLite 夹具不开 `foreign_keys`（现量方 `tests/test_roster_support.py`），
      外键 DDL 照发但**不执行**。
    - **行为如声明**：`delete from user` 之后行数不变而 `actor_id` 为 NULL。
      `db/models/audit.py` 设计第 2 条（「被审计对象常常已不存在，外键会把审计行一起带走」）
      第一次拿到真库读数。

    会话那一行的 `owner_id` 同批 SET NULL 是**同一张表族上的连带读数**，不是另一条主张：
    「这条会话属于谁」从此变成「没人」，而 `services/qanswer/reads.py` 口径一说那一格与
    「会话不存在」对外同形。
    """
    request_id, _ = _ask(world)

    with world.engine.connect() as conn:
        rules = conn.execute(
            text(
                "select rc.delete_rule from information_schema.key_column_usage kcu "
                "join information_schema.referential_constraints rc "
                "on rc.constraint_schema = kcu.table_schema "
                "and rc.constraint_name = kcu.constraint_name "
                "where kcu.table_schema = database() and kcu.table_name = 'audit_log' "
                "and kcu.column_name = 'actor_id'"
            )
        ).all()
    assert [str(rule[0]) for rule in rules] == ["SET NULL"], (
        f"audit_log.actor_id 的外键规则：{rules}"
    )

    with world.engine.begin() as conn:
        conn.execute(
            text("delete from user where id = :i and tenant_id = :t"),
            {"i": world.alice_id, "t": _TENANT},
        )
    with world.engine.connect() as conn:
        after = conn.execute(
            text("select count(*), sum(actor_id is null) from audit_log where tenant_id = :t"),
            {"t": _TENANT},
        ).one()
        owner = conn.scalar(
            text("select owner_id from qa_session where tenant_id = :t"), {"t": _TENANT}
        )
    assert int(str(after[0])) == 2, f"人没了审计行也没了（剩 {after[0]} 行）——那正是这条外键要挡的"
    assert int(str(after[1])) == 2, f"`actor_id` 没被抹平：{after}"
    assert owner is None
    assert len(_audit_view(world.engine, request_id)) == 2


def test_the_sqlite_control_keeps_a_dangling_actor_id(tmp_path: Path) -> None:
    """对照格：**没开外键约束**的 SQLite 上删人不抹 `actor_id`，也不报错。

    这一发不测我方代码，测的是「为什么第 4 格必须去真库量」。形状取本仓替身档的同款
    （裸 `create_engine("sqlite://…")`，不设 `PRAGMA foreign_keys`），而不是
    `tests/test_roster_support.py` 那批夹具——这里要的是「SQLite 默认态」这个通用事实。

    读法要说准：SQLite 这格拿到的是**悬空的 id**（外键声明在 DDL 里，但没被执行），
    所以「SET NULL 生效」在那一档既不是绿也不是红，而是问不出这个问题。
    如果哪天它变成 `None`，说明有人给测试引擎开了 `foreign_keys`——那第 4 格对照那句要一起重写。
    """
    eng = create_engine(f"sqlite:///{tmp_path / 'audit-control.db'}")
    Base.metadata.create_all(eng)
    with Session(eng) as session:
        tenant = Tenant(id=_TENANT, name="Acme", slug="agent-mysql")
        session.add(tenant)
        session.flush()
        alice = f.make_user(session, tenant, "alice")
        alice_id = int(alice.id)
        session.add(
            AuditLog(
                tenant_id=_TENANT,
                actor_id=alice_id,
                request_id="req-control",
                action=AUDIT_ACTION,
                target_type=AUDIT_TARGET_TYPE,
                target_id="kb_search",
            )
        )
        session.commit()
        session.delete(alice)
        session.commit()
        found = session.execute(
            select(AuditLog.id, AuditLog.actor_id).where(AuditLog.request_id == "req-control")
        ).all()
    assert len(found) == 1, (
        f"对照格的审计行没了（{len(found)} 行）——那 SQLite 也在执行外键，本格的读法要重写"
    )
    # 悬空的 id：库里已经没人指向它，而审计行原样留着。真库上这一格是 NULL（第 4 格）。
    dangling = found[0][1]
    assert dangling is not None, "对照格读回了 NULL——那 SQLite 也在执行外键，本格的读法要重写"
    assert int(dangling) == alice_id
    eng.dispose()
