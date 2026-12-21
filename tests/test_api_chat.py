r"""`POST /v1/chat/stream` 的端点行为：帧序、两行落库、首字前后的失败分界。

**证明范围**：SQLite 文件库 + `SearchStub` + `StubEmbedder` + 恒等重排 + `ChatStub`。这一批证的是
**端点那一层的事**——哪些请求进得来、失败在哪一侧说话、问答两行什么时候在账上。
真依赖读数（真 MySQL + 真 Milvus + 真百炼生成）在 `tests/test_api_chat_server.py`。

三处刻意不重复，各自有唯一的真值源：

- **帧的字节形状、`meta` 的四键、`done` 的键集来源、`error` 与信封共用投影、通道的封口与满**
  → `tests/test_api_stream.py`。这里只读真响应里已经流出来的东西，不再造事件对象。
- **delta 拼接 == 落库正文、中断只剩半截、预算拒答零 delta、发射点唯一**
  → `tests/test_generation_delta.py`。这里只在 HTTP 上重认一次「拼接串等于答案行的 `content`」，
  因为它同时覆盖 `answer → complete → on_delta` 的**透传**——服务层用例从 `answer()` 的返回值读
  `content`，跳过了「端点有没有把 `on_delta` 接到 relay」这一整段。
- **`qa_message` 的列形状、取号、JSON 透传、四格观测** → `tests/test_qanswer_records.py`。
  这里不直接调 `records.py` 的函数，一切经由 HTTP。

夹具自己写，不从 `test_api_search.py` 借：那一份的 `World` 带的是检索面入参
（`top_k`、`other_kb_id`、`bind_profile`），问答面一个都不读；借过来会让「改检索夹具」红在
问答用例上。与 `test_api_chat_server.py` 也不共享——那一份跑真栈，两者结构上不可能同一份代码。

**反向的一次共享是刻意的**：`build_world(..., chat_factory=…)` 是 2026-12-19 格 3 为
`tests/test_api_agent.py` 开的那一格，它被对面 import 走。分界与上面两句不矛盾——那两句挡的是
**把别的测试面的入参抄进本文件**，而 agent 档与固定管线是**同一枚端点的第二条链路**（同一个 URL、
同一批落库行、同一个提交点），另起一份 seed 就是给「`qa_message` 的列形状」养第二份现场。
代价按 `rules/evaluation.md` 那条同款登记：**改本文件的夹具会同时红在对面那一族**。
不传 `chat_factory` 时本文件的装配逐字节不变（那一格默认 `None`）。

现场是检索那四个必要条件（`is_active=True`、`Chunk.text_sha256 == text_digest(正文)`、
一条与该人相交的 `document_acl`、命中自带相交的 `principals`），缺一红在引用层而不是被测形状上。
外加问答独有的一条：**`ChatStub` 的剧本按 `model_chain(profile)` 逐名给**——只写链首的话，
一旦走到降级就是 `ChatStub.stream` 里的 `KeyError`，红话指向夹具。
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import openai
import pytest
from fastapi import FastAPI
from sqlalchemy import create_engine, event, func, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from starlette.testclient import TestClient

import factories as f
import kb.db.models  # noqa: F401  # 登记全部模型，否则 create_all 漏表
from documents_api_support import auth
from kb.api.chat import _await_head
from kb.api.stream import RelayDelta, RelayDone, RelayFailure, RelayHead
from kb.core.config import Settings
from kb.core.db_sync import build_session_factory
from kb.core.errors import NotFoundError
from kb.db.base import Base
from kb.db.models.acl import DocumentAcl
from kb.db.models.enums import AclSource, MessageRole, PrincipalType, SessionChannel
from kb.db.models.qa import QaMessage, QaSession
from kb.llm.policy import model_chain
from kb.llm.wiring import default_profile_from_settings, embedding_spec_from_settings
from kb.main import create_app
from kb.services.generation.outcome import PRODUCED_COLUMNS
from kb.services.retrieval.citations import text_digest
from stubs import (
    AgenticChatStub,
    ChatChunk,
    ChatStub,
    SearchStub,
    StubEmbedder,
    identity_reranker,
    search_hit,
)

URL = "/v1/chat/stream"

#: 装配一个应用的假凭据。问答端点里 `make_chat` 在注入时被短路，用不到它；它存在的理由是
#: 让**不注入 `chat`** 那一族用例（500 信封）能越过 `get_embedder` 那一格——否则那个 500 是
#: embedder 抛的，测不到「没配生成凭据」这件事。
_FAKE_KEY = "sk-not-a-real-key"

#: 两块的正文。两条都为「引用层放行」服务：要过摘要闸，且长度差别让次序在断言里读得出来。
SHORT = "差旅报销需提供发票原件。"
MEDIUM = "国际差旅按实际发生额报销，上限以职级表为准。"
TEXTS = (SHORT, MEDIUM)

#: 一问一答的字面。`question` 同时是 `qa_session.title` 的截断前与用户行的正文。
QUESTION = "差旅报销要什么材料"
#: 剧本正文。**带 `[1]`** 才是一条真引用答案（引用编号从 1 起），且它必须经由 delta 流出去，
#: 于是「拼接串 == 落库正文」顺带覆盖了引用标记不被吞掉。
ANSWER = "按制度需提前提交并提供发票原件 [1]。"

#: 未知异常对外的那句话（`core/errors.py:_INTERNAL_MESSAGE`）。写在这里是因为 500 那一族要断
#: 「不回显异常原文」，而判据必须是**对外那一句**，不是错误码。
_INTERNAL_MESSAGE = "服务内部错误"


def chat_settings(*, with_key: bool = True, **settings_kwargs: Any) -> Settings:
    """被注入应用与假 embedder 规格**同一份**配置。

    两份会分叉：`retrieve_by_text` 第一步对账「声明维度 == 实际向量长度」，规格若由另一份
    `Settings` 造，红会停在 500 且指向夹具。`with_key=False` 那一族要的就是「没配凭据」：
    此时 `require_dashscope_key()` 在 `make_chat` 里抛裸 `RuntimeError` → 500 信封。

    `settings_kwargs` 是**覆盖口**而不是第二份配置：它在同一枚 `Settings(...)` 调用式里展开，
    所以构造期那道跨字段闸（规矩 23）照旧生效——写一枚非法组合会在夹具里当场红，而不是
    活到 worker 或请求里才失败。命名与 `documents_api_support.build_world` 同参数一致，
    为的是「同一个概念在仓里只有一个名字」。与 `with_key` 撞名会 `TypeError`（重复关键字），
    那是笔误而不是第三种语义。
    """
    return Settings(
        _env_file=None,
        identity_source="trusted_headers",
        dashscope_api_key=_FAKE_KEY if with_key else "",
        **settings_kwargs,
    )


@dataclass(frozen=True, slots=True)
class World:
    """一次用例的世界。id 在 seed 的 Session 关闭前取成标量：流式响应会 expire 对象，
    之后再碰 ORM 主键会为读 id 重载整行，撞上枚举列的行加载期炸点（规矩 11）。

    `client` 与 `app` 并存不是冗余：默认那个 client 留着 `raise_server_exceptions=True`，
    于是任何**没打算**失败的一发都会带着真 traceback 红掉，而不是伪装成「信封形状不对」。
    要断生产那副 500 的用例自己拿 `app` 现造一个（见 `test_missing_generation_credentials...`）。
    """

    client: TestClient
    app: FastAPI
    index: SearchStub
    embedder: StubEmbedder
    #: 注入的是哪一枚生成替身。两档是两个类型而不是一个：`ChatStub` 只有 `stream`（固定管线只读
    #: 这一半），`AgenticChatStub` 另有 `invoke`（`make_decision_client` 复用 `app.state.chat`，
    #: 见 `api/wiring.py` 那条「注入方的义务」）。`None` 是「没注入」，此时端点走真默认实现。
    chat: ChatStub | AgenticChatStub | None
    factory: sessionmaker[Session]
    engine: Engine
    settings: Settings
    tenant_id: int
    alice_id: int
    bob_id: int
    kb_id: int
    document_id: int
    version_id: int
    chunk_ids: tuple[int, ...]

    @property
    def alice_ref(self) -> str:
        return f"user:{self.alice_id}"

    @property
    def chain(self) -> tuple[str, ...]:
        """默认档位（本文件的库都不绑 `profile_id`）的模型链，剧本的键集由它决定。"""
        return model_chain(default_profile_from_settings(self.settings))

    def headers(self, user_id: int | None = None) -> dict[str, str]:
        return auth(self.tenant_id, self.alice_id if user_id is None else user_id)

    def arm(self, *positions: int) -> None:
        """两路交同一批命中，正文与摘要取自真源，否则过不了引用层的摘要闸。"""
        armed = [
            search_hit(
                self.chunk_ids[position],
                principals=(self.alice_ref,),
                document_id=self.document_id,
                version_id=self.version_id,
                text=TEXTS[position],
                text_sha256=text_digest(TEXTS[position]),
            )
            for position in positions
        ]
        self.index.dense = armed
        self.index.sparse = list(armed)

    def post(self, *, as_user: int | None = None, **body: Any) -> Any:
        """缓冲式打完一整条流。

        实测 `TestClient.request()` **没有 `stream` 关键字**（传了直接 `TypeError`），
        所以「打完」与「逐帧读」是两套通路而不是一个开关：真流式那一族走 `stream()`。
        """
        return self.client.post(
            URL,
            headers=self.headers(as_user),
            json={"question": QUESTION, **body},
        )

    def stream(self) -> Any:
        """真流式的一发，交给 `with` 用。"""
        return self.client.stream("POST", URL, headers=self.headers(), json={"question": QUESTION})

    def rows(self) -> list[tuple[int, str, int, str]]:
        """(session_id, role, ordinal, content) 全表，按 (会话, 序号) 排序。

        取的是 `role` 那一列而不是整行实体：`role` 是枚举列，加载实体会对脏值抛裸
        `LookupError`（规矩 11）。这里要的是「列上写住了什么」。
        """
        with self.factory() as session:
            found = session.execute(
                select(
                    QaMessage.session_id, QaMessage.role, QaMessage.ordinal, QaMessage.content
                ).order_by(QaMessage.session_id, QaMessage.ordinal)
            ).all()
        return [(int(row[0]), str(row[1]), int(row[2]), str(row[3])) for row in found]

    def ids_by_role(self, session_id: int) -> dict[str, int]:
        """该会话下 role → 消息 id。`meta.message_id` 与答案行的对账用它，别按位置猜。"""
        with self.factory() as session:
            found = session.execute(
                select(QaMessage.role, QaMessage.id).where(QaMessage.session_id == session_id)
            ).all()
        return {str(row[0]): int(row[1]) for row in found}

    def counts(self) -> tuple[int, int]:
        with self.factory() as session:
            sessions = int(session.scalar(select(func.count(QaSession.id))) or 0)
            messages = int(session.scalar(select(func.count(QaMessage.id))) or 0)
        return sessions, messages

    def seed_session(
        self,
        *,
        owner_id: int,
        tenant_id: int | None = None,
        is_closed: bool = False,
    ) -> int:
        """直接插一行会话，给「会话不属于你 / 不属于你的租户 / 已关闭」那三种现场。"""
        with self.factory() as session:
            record = QaSession(
                tenant_id=self.tenant_id if tenant_id is None else tenant_id,
                channel=SessionChannel.WEB.value,
                owner_id=owner_id,
                title="既有会话",
                kb_ids=[self.kb_id],
                is_closed=is_closed,
            )
            session.add(record)
            session.flush()
            seeded = int(record.id)
            session.commit()
        return seeded

    def make_other_tenant(self) -> int:
        with self.factory() as session:
            other = f.make_tenant(session, "other")
            session.commit()
            return int(other.id)

    @contextmanager
    def thread_names_of(self, marker: str) -> Iterator[list[str]]:
        """收集「语句里含 `marker` 的那些条跑在哪个线程上」。

        这是「Session 从交给线程那刻起只归线程」唯一可观测的形状：不是断代码里没传
        `actor.session`（那只是一行字），而是断**真发出那些 INSERT 的线程叫什么**。
        """
        seen: list[str] = []

        def note(
            conn: Any,
            cursor: Any,
            statement: str,
            parameters: Any,
            context: Any,
            executemany: bool,
        ) -> None:
            if marker.upper() in statement.upper():
                seen.append(threading.current_thread().name)

        event.listen(self.engine, "before_cursor_execute", note)
        try:
            yield seen
        finally:
            event.remove(self.engine, "before_cursor_execute", note)

    @contextmanager
    def break_the_first_row_insert(self, error: BaseException) -> Iterator[list[str]]:
        """让问答侧**第一条 INSERT**（会话行或问题行，谁先来）抛 `error`，回实际被打断的语句名。

        这是「线程已跑起来、`RelayHead` 还没投」那唯一一格的可控缝：那两行是首帧之前的最后
        一步（`api/chat.py:_settle_turn` 的次序是 会话行 → 问题行 → 首帧），在它们上面失败就必定
        让线程的**第一个**事件是 `RelayFailure`，不需要睡、不需要猜时序。

        只放一次闸（`fired` 旗标）：同一个异常若在答案行那次 INSERT 再抛一遍，测的就不是
        peek 那一支而是别的东西了。监听器挂在 engine 上、退出即摘——不留全局 hook。
        异常**不被 SQLAlchemy 包装**（2026-12-14 量过：从 `before_cursor_execute` 抛出的
        非 DBAPI 异常原样穿过 `Session.flush()`），所以注入 `AppError` 就能断「状态码来自异常本体」
        而不是来自 handler 的兜底。
        """
        broken: list[str] = []
        fired = False

        def trip(
            _conn: Any,
            _cursor: Any,
            statement: str,
            _parameters: Any,
            _context: Any,
            _executemany: Any,
        ) -> None:
            nonlocal fired
            head = statement.lstrip().upper()
            if fired or not head.startswith(("INSERT INTO QA_SESSION", "INSERT INTO QA_MESSAGE")):
                return
            fired = True
            broken.append(head.split()[2])
            raise error

        event.listen(self.engine, "before_cursor_execute", trip)
        try:
            yield broken
        finally:
            event.remove(self.engine, "before_cursor_execute", trip)


@contextmanager
def build_world(
    tmp_path: Path,
    *,
    pages: Sequence[object] | None = None,
    inject_chat: bool = True,
    chat_factory: Callable[[Settings, list[Any]], Any] | None = None,
    settings_kwargs: Mapping[str, Any] | None = None,
) -> Iterator[World]:
    """装配一个问答面可用的应用。

    四个入参各是一族用例的注入口：`pages` 是生成剧本（默认恒出 `ANSWER` 一块）、
    `inject_chat=False` 造「没配生成凭据」那发 500、`chat_factory` 换掉**整枚**注入件、
    `settings_kwargs` 覆盖配置项（走 `chat_settings`，因此仍是一份 `Settings` 而不是第二份）。

    `settings_kwargs` 只为「必须经由配置才成立」的行为开（熔断阈值、重试次数一类）：
    它不注件、不换实现，改的是**生产判据读的那几个数**。别拿它当通用后门——
    能被注入件表达的东西一律走 `chat_factory` / `index_client`，否则用例就把「配错」与
    「代码坏」两族红混在同一枚参数里。

    `chat_factory(settings, script)` 收的是解析后的 `Settings` 与已经定好的 `pages`，返回什么
    就原样进 `create_app(chat=…)` 与 `World.chat`。它存在的唯一理由是 agent 档需要一枚
    **同时有 `stream` 与 `invoke`** 的替身（`api/wiring.py:make_decision_client` 复用同一格），
    而本文件的 `ChatStub` 只有前一半。**不传时装配逐字节不变**——`pages` 仍展开成
    `model_chain(profile)` 每个名字一份剧本，缺这份展开降级分支就会在 `ChatStub.stream`
    里 KeyError（那条坑的原文在本文件模块 docstring）。与 `inject_chat=False` 同传时
    工厂白造一枚件被丢掉，那是调用方的笔误而不是两种语义之一，本文件不为它设闸。
    """
    engine: Engine = create_engine(f"sqlite:///{tmp_path / 'chat.db'}")
    Base.metadata.create_all(engine)
    factory = build_session_factory(engine)
    with factory() as session:
        tenant = f.make_tenant(session, "acme")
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
            # 不改成真摘要，每条命中都判成 `text_drift`，于是这一整批都红在引用层
            chunk.text_sha256 = text_digest(chunk.text)
        session.flush()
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

    settings = chat_settings(with_key=inject_chat, **(settings_kwargs or {}))
    spec = embedding_spec_from_settings(settings)
    index = SearchStub()
    embedder = StubEmbedder(spec=spec, log=[])
    profile = default_profile_from_settings(settings)
    script = [ChatChunk(ANSWER)] if pages is None else list(pages)
    # 剧本按**档位模型链**逐名给：整链的名字只有 `model_chain` 知道，只写链首的话，
    # 降级分支一旦被走到就是 `ChatStub.stream` 里的 KeyError
    chat: Any = (
        ChatStub({name: [list(script)] for name in model_chain(profile)})
        if chat_factory is None
        else chat_factory(settings, list(script))
    )
    app = create_app(
        settings,
        session_factory=factory,
        index_client=index,
        embedder=embedder,
        reranker=identity_reranker(),
        # `inject_chat=False` 时这一格给 `None`：`None` 读作「用真默认实现」，于是
        # `make_chat` 会去 `require_dashscope_key()`，而那份 Settings 没配 key
        chat=chat if inject_chat else None,
    )
    try:
        yield World(
            client=TestClient(app),
            app=app,
            index=index,
            embedder=embedder,
            chat=chat if inject_chat else None,
            factory=factory,
            engine=engine,
            settings=settings,
            tenant_id=seeded[0],
            alice_id=seeded[1],
            bob_id=seeded[2],
            kb_id=seeded[3],
            document_id=seeded[4],
            version_id=seeded[5],
            chunk_ids=seeded[6],
        )
    finally:
        engine.dispose()


def frames_of(response: Any) -> list[tuple[str, dict[str, Any]]]:
    """从**真响应正文**里拆帧。

    不复用 `test_api_docs._sse_frames`：那一份「认不出的帧直接抛」是**门禁**语义——它要让
    「一帧都没拆出来」不退化成「文档与空集合比对」的假绿。本文件要的是一个哑解析器。
    """
    assert response.status_code == 200, response.text
    frames: list[tuple[str, dict[str, Any]]] = []
    for block in response.text.split("\n\n"):
        stripped = block.strip()
        if not stripped:
            continue
        name = ""
        payload = ""
        for line in stripped.splitlines():
            if line.startswith("event: "):
                name = line[len("event: ") :]
            elif line.startswith("data: "):
                payload = line[len("data: ") :]
        assert name and payload, f"帧缺事件名或缺 data：{block!r}"
        frames.append((name, dict(json.loads(payload))))
    assert frames, "真响应里一帧 SSE 都没有"
    return frames


def names(frames: Sequence[tuple[str, Any]]) -> list[str]:
    return [name for name, _ in frames]


def frame_of(frames: Sequence[tuple[str, Any]], wanted: str) -> dict[str, Any]:
    hits = [data for name, data in frames if name == wanted]
    assert len(hits) == 1, f"{wanted} 帧应有恰好一帧，实得 {len(hits)}"
    return dict(hits[0])


def _wait_until(predicate: Any, seconds: float = 5.0) -> bool:
    """轮询到条件成立。断流那一族需要它：**答案线程不比 HTTP 请求活得短**这件事是异步的，
    用定长 `sleep` 会把一条硬不变式做成时好时绿的用例。"""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return bool(predicate())


def _status_error(cls: type[openai.APIStatusError], status: int) -> openai.APIStatusError:
    """一个真会走 `classify` 的上游错误。注入裸 `RuntimeError` 会分类成 `UNKNOWN`
    （不可重试、首跳终态），量不到真实那条通路——同 `test_generation_answer.py` 的判据。"""
    response = httpx.Response(
        status,
        request=httpx.Request("POST", "https://example.test/chat/completions"),
        json={"error": {"message": "upstream said"}},
    )
    return cls("upstream said", response=response, body=None)


# ------------------------------------------------------------------ 正常路径


def test_the_stream_starts_with_meta_carrying_both_ids(tmp_path: Path) -> None:
    """首帧是 `meta`，五键齐备，且 `session_id` 对得上库里那一行。

    `message_id` 是**问题行**而不是答案行——这两行在断流之前只有前者存在，而这一帧的全部理由
    就是「断流的客户端还能把已收到的 delta 归上账」。按 role 取 id 而不是按位置取：位置假设
    在「只落一行」的失败路径上会静默错位。
    """
    with build_world(tmp_path) as world:
        world.arm(0, 1)
        frames = frames_of(world.post())

        assert names(frames)[0] == "meta"
        meta = frame_of(frames, "meta")
        # 第五键 `chain` 自 2026-12-21 起在场（`resume/project-roadmap.md` 四·任务 2 第 ③ 格）。
        # 它的**取值**不在这里钉——那是「两档分得开」这件事，归
        # `tests/test_api_agent.py::test_the_meta_frame_names_the_chain_that_actually_ran`
        # （那里两档各跑一通）。这一发只管固定档的键集与两枚 id 的对账。
        assert set(meta) == {"session_id", "message_id", "model", "acl_version", "chain"}
        assert meta["model"] == world.chain[0]
        assert isinstance(meta["acl_version"], int)

        session_id = int(meta["session_id"])
        by_role = world.ids_by_role(session_id)
        assert meta["message_id"] == by_role[MessageRole.USER.value]
        assert by_role[MessageRole.USER.value] != by_role[MessageRole.ASSISTANT.value]


def test_the_frame_sequence_is_meta_deltas_then_done(tmp_path: Path) -> None:
    """次序：`meta` → 一串 `delta` → 恰好一帧 `done`，没有第六种帧。"""
    with build_world(tmp_path) as world:
        world.arm(0, 1)
        frames = names(frames_of(world.post()))

        assert frames[0] == "meta"
        assert frames[-1] == "done"
        assert set(frames) <= {"meta", "delta", "done"}
        assert frames.count("done") == 1
        assert frames.count("delta") >= 1


def test_the_delta_concatenation_is_the_answer_row_content(tmp_path: Path) -> None:
    """流出去的 delta 拼起来 == 落库那一行的正文。

    这条与 `test_generation_delta.py` 不重复：那一份从 `answer()` 的返回值读 `content`，
    跳过了「端点有没有把 `on_delta` 接到 relay」这一整段。接错（接到 `on_answer` 上、
    或端点自己重切一遍）在那一份里是绿的。
    """
    with build_world(tmp_path) as world:
        world.arm(0, 1)
        frames = frames_of(world.post())

        streamed = "".join(str(data["text"]) for name, data in frames if name == "delta")
        assert streamed == ANSWER
        answers = [row for row in world.rows() if row[1] == MessageRole.ASSISTANT.value]
        assert len(answers) == 1
        assert answers[0][3] == streamed


def test_the_done_frame_keys_are_the_projection_plus_two_identity_columns(tmp_path: Path) -> None:
    """终帧的键集 = `AnswerOutcome.column_values()` 的键 + `role` / `ordinal`。

    判据引 `PRODUCED_COLUMNS` 而不是在这里抄一份清单：抄的那一份会在加列时静默落后，而
    「答案账落全了没有」正是 `degraded_codes` 这类列存在的意义。`role` / `ordinal` 来自
    `qa_message` 而不来自投影——那两个是会话层的身份，生成层刻意不产出它们。
    """
    with build_world(tmp_path) as world:
        world.arm(0, 1)
        done = frame_of(frames_of(world.post()), "done")

        assert set(done) == set(PRODUCED_COLUMNS) | {"role", "ordinal"}
        assert done["role"] == MessageRole.ASSISTANT.value
        assert done["ordinal"] == 1
        assert done["refusal_reason"] is None
        assert done["degraded_codes"] == []
        assert [item["number"] for item in done["citations"]] == [1, 2]


def test_the_first_turn_writes_one_session_and_two_messages(tmp_path: Path) -> None:
    """一问一答 = 一个会话行 + 两个消息行，序号 0 与 1，正文各归各位。"""
    with build_world(tmp_path) as world:
        world.arm(0)
        meta = frame_of(frames_of(world.post()), "meta")

        assert world.counts() == (1, 2)
        session_id = int(meta["session_id"])
        assert world.rows() == [
            (session_id, MessageRole.USER.value, 0, QUESTION),
            (session_id, MessageRole.ASSISTANT.value, 1, ANSWER),
        ]


def test_a_follow_up_reuses_the_session_and_walks_the_ordinals(tmp_path: Path) -> None:
    """带 `session_id` 续聊：会话行不增，序号从 2 起。

    这一条挡的是「续聊开出第二个会话」——那会让历史列表里出现两条同一次对话，而
    `(session_id, ordinal)` 的唯一约束**挡不住**它（两个会话各自从 0 起）。
    """
    with build_world(tmp_path) as world:
        world.arm(0)
        session_id = int(frame_of(frames_of(world.post()), "meta")["session_id"])

        second = frames_of(world.post(session_id=session_id))
        assert int(frame_of(second, "meta")["session_id"]) == session_id
        assert frame_of(second, "done")["ordinal"] == 3

        assert world.counts() == (1, 4)
        assert [row[2] for row in world.rows()] == [0, 1, 2, 3]


def test_a_follow_up_prompt_carries_the_earlier_turn_as_a_message_pair(tmp_path: Path) -> None:
    """接线贯通性的最后一格：端点真把读回的历史交给了模型。

    `recent_turns` 有七发用例、`build_prompt` 那一族有十几发，**都不碰这一格**——`chat.py` 里
    漏写 `history=history` 是完全合法的 Python，症状是「界面永远记不住上一句」而全库测试一字
    不红。这条正是用户报的那件缺陷（「两个问题的关联性没有」）在替身级的唯一锚。

    断在开流那一刻的 messages 上：从端点到上游之间还隔着 `answer()` 与 `complete()` 两处默认值
    `()`，任一处漏传都到不了模型，而 `done` 帧一个字都不会变。
    """
    with build_world(tmp_path) as world:
        world.arm(0, 1)
        assert world.chat is not None
        first = frame_of(frames_of(world.post(question="上限是多少")), "meta")
        session_id = int(first["session_id"])
        world.post(question="那超了怎么办", session_id=session_id)

        # 首轮没有历史可回灌：多出来的那两条只能属于「第二轮看得见第一轮」这件事
        assert [message.role.value for message in world.chat.calls[0][1]] == ["system", "user"]

        follow_up = world.chat.calls[1][1]
        assert [message.role.value for message in follow_up] == [
            "system",
            "user",
            "assistant",
            "user",
        ]
        # 历史那一对取自库里那两行，不是本轮现攒：问句逐字相等，答句带着上一轮的正文
        assert follow_up[1].content == "上限是多少"
        assert "发票原件" in follow_up[2].content
        # 上一轮的角标在归一化时被剥掉（`prompt.py` 口径 3）——那些编号在本轮没有指代对象，
        # 留着就是让模型照着不存在的来源抄
        assert "[1]" not in follow_up[2].content
        assert "那超了怎么办" in follow_up[3].content


def test_a_dirty_role_ends_the_stream_with_a_conflict_frame_and_a_200(
    tmp_path: Path,
) -> None:
    """库里那一行 `role` 认不出时：409 只能以 `error` 帧收场，HTTP 恒 200。

    这是全仓第一发**到不了信封**的 409，成因是次序而不是判定：历史读排在取号与首帧之后
    （`chat.py` 的那段注释给的排序理由），队列先进先出 ⇒ 端点 `_await_head` 永远先放行
    `RelayHead`，响应体已经开始，那时改不了状态码。所以「409 ⇒ 状态码是 409」这条直觉
    在本端点不成立，客户端只能读帧里的 `code`；按状态码判失败的网关也数不到这一族。

    两格附带的事实各挡一种写歪：
    - **不产出 `done` 帧**（把 409 静默降级成「答完了但没历史」是这一族最坏的坏法）；
    - **账不变**（问题行随那次 rollback 一起消失，会话仍是一问一答）——否则每一发失败都在
      库里留一条有问无答的行，而孤儿恰好是历史读**跳过**的形状，脏值于是会被自己冲刷掉。
    """
    with build_world(tmp_path) as world:
        world.arm(0)
        session_id = int(frame_of(frames_of(world.post()), "meta")["session_id"])

        # 手改库里那一行，绕开 ORM 直接写成员外的值（规矩 11 的现实形状：`mysql.ENUM` 静默折空串、
        # SQLite 行加载期抛裸 LookupError，两种引擎上「脏」都不是我们能靠写入端避免的）
        with world.factory() as dirty:
            dirty.execute(
                update(QaMessage)
                .where(QaMessage.session_id == session_id, QaMessage.ordinal == 1)
                .values(role="robot")
            )
            dirty.commit()

        response = world.post(session_id=session_id)
        # 这一行是本发存在的理由：409 在这里**不是**状态码
        assert response.status_code == 200
        frames = frames_of(response)
        assert [name for name, _data in frames] == ["meta", "error"]
        assert frame_of(frames, "error")["code"] == "conflict"
        # 脏值不外发（同族口径：列名与坐标进 message，值两处都不带——这一位点没有 detail 的读者）
        assert "robot" not in str(frames)
        assert world.counts() == (1, 2)


def test_the_boundary_still_excludes_this_turn_when_the_row_window_is_full(
    tmp_path: Path,
) -> None:
    """第七问带回的是**前六轮**，最旧那一问仍在里面。

    `recent_turns` 的 `before_ordinal` 若写成 `ordinal + 1`（把本轮那一问读进窗口），前六轮上
    **看不出来**：那一行有问无答，配对那一步本来就会跳过它（变异复验 W2 就是这么存活的，
    2026-12-18）。差别只在行数溢出 `HISTORY_MAX_TURNS * 2` 那道 limit 时才现形——第七问时库里
    13 行，多读进来的那一行把最旧的问句挤出窗口，于是它配对成的那一轮整个不见了，症状是
    「问到第七句忽然不记得第一句」且零报错。这正是 `records.py` 口径 3 那句「不能靠孤儿跳过
    兜住」的可观测形状。

    断的是**内容身份**而不是条数：条数在任何少一轮的截法下都会差一，而「少的是哪一轮」才指得动
    旋钮。`counts()` 那一格是正对照，挡「压根没落够六轮」使上面那条变成恒真。
    """
    questions = tuple(f"第 {n} 问：报销要什么材料" for n in range(1, 8))
    with build_world(tmp_path) as world:
        assert world.chat is not None
        world.arm(0, 1)
        session_id = int(
            frame_of(frames_of(world.post(question=questions[0])), "meta")["session_id"]
        )
        for question in questions[1:]:
            frames_of(world.post(question=question, session_id=session_id))

        assert world.counts() == (1, 14)
        carried = [
            message.content
            for message in world.chat.calls[-1][1][:-1]
            if message.role.value == "user"
        ]
        assert carried == list(questions[:6])


def test_the_two_rows_are_committed_before_the_terminal_frame(tmp_path: Path) -> None:
    """`done` 到达时两行**已提交**，而不是「晚点会落」。

    反过来写（先交帧再 commit），客户端拿着这个 `session_id` 立刻去查历史会查不到，而那个
    差额表现为「偶发的空历史」。这里走真流式通路：读到 `event: done` 那一刻换一条连接去读库。
    """
    with build_world(tmp_path) as world:
        world.arm(0)
        seen = False
        with world.stream() as response:
            for line in response.iter_lines():
                if line == "event: done":
                    seen = True
                    assert world.counts() == (1, 2)
        assert seen, "整条流读完仍没见过 done 帧"


def test_the_stream_carries_the_sse_media_type_and_no_buffer_headers(tmp_path: Path) -> None:
    """`text/event-stream` 与两个响应头。

    `X-Accel-Buffering: no` 缺了不报错——症状是「答案攒到最后一次到齐」，流式白做，
    而本机直连完全看不出来。`Cache-Control` 挡的是更坏的一种：中间层把一次答案缓存成
    所有人的答案，问答是按人授权的，缓存它等于一条绕过 ACL 的旁路。
    """
    with build_world(tmp_path) as world:
        world.arm(0)
        response = world.post()

        assert response.headers["content-type"].startswith("text/event-stream")
        assert response.headers["x-accel-buffering"] == "no"
        assert "no-cache" in response.headers["cache-control"]


def test_the_answer_rows_are_written_by_the_answer_thread(tmp_path: Path) -> None:
    """两条 `INSERT INTO qa_message` 来自 `kb-chat-*` 线程。

    「Session 从交给线程那刻起只归线程」如果只写在 docstring 里，它只是一行字。这条断的是
    可观测事实：发那些语句的线程叫什么名字。线程名与 `api/chat.py:_THREAD_PREFIX` 同源。
    """
    with build_world(tmp_path) as world:
        world.arm(0)
        with world.thread_names_of("INSERT INTO qa_message") as threads:
            assert names(frames_of(world.post()))[-1] == "done"

        assert threads, "整条链没有发出过 qa_message 的 INSERT"
        assert set(threads) == {f"kb-chat-{world.alice_id}"}


# ------------------------------------------------- 首字之前的失败：信封而不是帧


def test_chat_without_identity_is_401_and_writes_no_rows(tmp_path: Path) -> None:
    """缺身份头 → 401 信封，问答三张表一行都不多、一次 RPC 都不烧。

    后半句才承重：一个「先起线程再判身份」的实现给得出同样的 401，却在替一个进不来的请求
    烧一次 embedding 与一段生成。
    """
    with build_world(tmp_path) as world:
        world.arm(0, 1)
        response = world.client.post(URL, json={"question": QUESTION})

        assert response.status_code == 401
        assert response.json()["error"]["code"] == "unauthorized"
        assert "event:" not in response.text
        assert world.counts() == (0, 0)
        assert world.index.calls == []
        assert world.chat is not None and world.chat.calls == []


@pytest.mark.parametrize("column", ["question", "kb_ids", "session_id"])
def test_strict_shapes_are_rejected_before_any_recall(tmp_path: Path, column: str) -> None:
    """三个入参的形状闸，各挡一种宽松模式的静默改写。

    `kb_ids=[true]` 与 `session_id=true` 在宽松模式下会变成 `[1]` / `1`——服务层那道专门挡
    布尔的闸在 HTTP 边上来不及拦，于是「续聊会话 1」成了一个能被布尔值触发的写路径。
    `question` 空串过不了 `min_length=1`。三条都不许走到召回。

    码名是 `validation_failed`（`core/errors.py:146`）而不是 `validation_error`——后者是那个
    handler 的函数名，抄错会得到一条恒红的断言。
    """
    bodies: dict[str, dict[str, Any]] = {
        "question": {"question": ""},
        "kb_ids": {"kb_ids": [True]},
        "session_id": {"session_id": True},
    }
    with build_world(tmp_path) as world:
        world.arm(0)
        response = world.post(**bodies[column])

        assert response.status_code == 422, response.text
        assert response.json()["error"]["code"] == "validation_failed"
        assert world.index.calls == []
        assert world.chat is not None and world.chat.calls == []
        assert world.counts() == (0, 0)


@pytest.mark.parametrize("value", [0, -1, 2**70], ids=["zero", "negative", "over-bigint"])
def test_session_id_range_is_a_422_not_an_overflow(tmp_path: Path, value: int) -> None:
    """`session_id` 的上下界。`2**70` 那一档挡的是 SQLite 绑定参数期的 `OverflowError`
    （从 `cursor.execute` 抛出，不在 `AppError` 映射表里 ⇒ 用户侧 500，规矩 21 的反面）。"""
    with build_world(tmp_path) as world:
        world.arm(0)
        response = world.post(session_id=value)

        assert response.status_code == 422, response.text
        assert response.json()["error"]["code"] == "validation_failed"
        assert world.counts() == (0, 0)


def test_the_four_ways_a_session_is_not_yours_share_one_envelope(tmp_path: Path) -> None:
    """别人的、跨租户的、已关闭的、根本不存在——**四种下场逐字同句且都是 404 信封**。

    分开发话就把「会话 id 是否属于别人」变成了一个可查询的事实（同 `docs/progress/p6-round3.md` 步 R
    那一族存在性预言机）。这一条同时钉住「首字之前的失败不进帧」：`content-type` 是
    `application/json`，正文里没有 `event:`——此时一个字节都还没流出去。最后那半句断的是
    四种越权都**不落行**：起了线程再说「不行」的实现给得出同样的 404。
    """
    with build_world(tmp_path) as world:
        world.arm(0)
        other_tenant = world.make_other_tenant()
        absent = 900_000
        other_owner = world.seed_session(owner_id=world.bob_id)
        closed = world.seed_session(owner_id=world.alice_id, is_closed=True)
        foreign = world.seed_session(owner_id=world.alice_id, tenant_id=other_tenant)

        wanted_ids = (absent, other_owner, closed, foreign)
        bodies = [world.post(session_id=wanted) for wanted in wanted_ids]
        for response in bodies:
            assert response.status_code == 404, response.text
            assert response.headers["content-type"].startswith("application/json")
            assert "event:" not in response.text
            assert response.json()["error"]["code"] == "not_found"
        assert len({response.text for response in bodies}) == 1
        # 三行是夹具自己种的现场（跨租户那一行也算在内——`counts` 不按租户过滤），
        # 第四发用的是一个不存在的 id；消息数必须是 0：起了线程再说「不行」的实现落得下行
        assert world.counts() == (3, 0)


def test_missing_generation_credentials_is_an_envelope_not_a_frame(tmp_path: Path) -> None:
    """没配 `DASHSCOPE_API_KEY` → 500 信封，且**不是一帧 error**。

    `make_chat` 在端点体内、起线程之前抛裸 `RuntimeError`。这是规矩 21 的口径：「部署没配好」
    不是客户端能分支的条件，给它一个业务码会让看板把配置错误记进业务失败率。
    对照用例是 `test_an_upstream_failure_after_the_first_frame_is_an_error_frame`——
    同一个失败家族，两行落住之后就走帧了。分界线不是「错在哪一层」，是「响应体开始没有」。
    """
    with build_world(tmp_path, inject_chat=False) as world:
        world.arm(0)
        # 生产形状只有关掉 `raise_server_exceptions` 才量得到（同 `tests/test_app.py:107` 的取舍）：
        # 默认的 TestClient 把未处理异常原样抛回用例，那就永远看不到「500 信封长什么样」
        probe = TestClient(world.app, raise_server_exceptions=False)
        response = probe.post(URL, headers=world.headers(), json={"question": QUESTION})

        assert response.status_code == 500, response.text
        assert response.json()["error"]["message"] == _INTERNAL_MESSAGE
        assert _FAKE_KEY not in response.text
        assert world.counts() == (0, 0)


def test_a_thread_failure_before_the_head_is_an_envelope_with_its_own_code(
    tmp_path: Path,
) -> None:
    """线程已跑起来、`RelayHead` 还没投就失败：信封（404 `not_found`）而不是 200 + `error` 帧。

    这一格补的是 2026-12-14 步 S 核覆盖率时炸出来的那条欠账：`chat.py:_await_head` 里
    `isinstance(event, RelayFailure)` → `raise event.error` 那两行**此前没有任何用例走过**。
    上面那条 500 的失败发生在**起线程之前**（`make_chat` 抛裸 `RuntimeError`），下面那条上游失败
    发生在**首帧之后**，中间的「线程已经起来、两行还没落住」从来没有被测过——而 `_await_head` 是
    全仓**唯一**一处「响应开始前还可以改状态码」的窗口，也是唯一会把线程内异常交回 handler 的地方。
    **由代码顺序保证不等于由用例保证**，这是那条分界线第一次有闸。

    注入点是夹具（一次 engine 事件监听），不是生产故障的形状：生产上走到这里的是「两行写坏 /
    死锁牺牲 / 连接断」那一族（步 V 在真 MySQL 上量到过 1213 整事务回滚）。本条断的是**出口形状**，
    三件各挡一种写歪：

    - 状态码与码来自**异常本体**（404 `not_found`）——把它折成 `internal_error` 就把一次 404
      说成了 500，而这条分支的全部价值就在「不翻译」；
    - 正文里**一帧都没有**（既无 `meta` 也无 `error`）——证 peek 拿到的第一个事件就是失败，
      而不是「先流半条再补一帧」；
    - 问答两行**零落库**——`_run_turn` 的 `session.rollback()` 接得住，账不会留一半。
    """
    with build_world(tmp_path) as world:
        world.arm(0)
        probe = TestClient(world.app, raise_server_exceptions=False)
        with world.break_the_first_row_insert(NotFoundError("注入：两行还没落住")) as broken:
            response = probe.post(URL, headers=world.headers(), json={"question": QUESTION})

        assert broken, "注入的闸没被打到，那一发根本没走到首帧之前"
        assert response.status_code == 404, response.text
        assert not response.headers["content-type"].startswith("text/event-stream")
        assert response.json()["error"]["code"] == "not_found"
        assert "event: meta" not in response.text
        assert "event: error" not in response.text
        assert world.counts() == (0, 0)


class _OneEventRelay:
    """一只只装着**一个事件**的假通道，喂给 `_await_head` 直接读那一支。

    上面那条已把「首帧之前失败 ⇒ 信封」在 HTTP 上证完；这里补的是同一支里**另外两个出口**
    （拿到非失败事件就返回、拿到别的就报我方顺序 bug）。它们是规矩 21 那一族的形状，
    从 HTTP 打不进去（要让线程「第一个投 RelayDone」得改生产代码），而 `_await_head` 是
    模块私有纯函数——直接调它比再造一套夹具诚实。
    """

    def __init__(self, event: object) -> None:
        self._event = event
        self.stopped = False

    def take(self) -> object:
        event, self._event = self._event, None
        return event

    def stop(self) -> None:
        self.stopped = True


def test_the_head_peek_passes_a_head_through_and_refuses_any_other_first_event() -> None:
    """peek 的三条出口：失败原样上抛、首帧放行、别的东西算我方 bug。

    第二条那句 `raise event.error` **不带 except**：在这里翻译一次，404 就变 500（上面那条 HTTP
    用例钉的就是它）。第三条的 `RuntimeError` 不进 `AppError` 映射表 ⇒ 生产侧 500 + 日志，
    这正是规矩 21 要的：越过判据的形状是我方顺序错了，不该伪装成一种客户端能分支的失败。
    """
    failure = NotFoundError("编号 7 的会话不存在")
    with_head = _OneEventRelay(RelayHead(session_id=7, message_id=8))

    assert _await_head(with_head) == RelayHead(session_id=7, message_id=8)  # type: ignore[arg-type]

    for alien in (
        RelayFailure(failure),
        RelayDelta("半截正文"),
        RelayDone(outcome=None, role="assistant", ordinal=2),  # type: ignore[arg-type]
        None,
    ):
        relay = _OneEventRelay(alien)
        if isinstance(alien, RelayFailure):
            with pytest.raises(NotFoundError) as raised:
                _await_head(relay)  # type: ignore[arg-type]
            assert raised.value is failure
            continue
        with pytest.raises(RuntimeError):
            _await_head(relay)  # type: ignore[arg-type]


# --------------------------------------------------------- 流内失败与断流


def test_an_upstream_failure_after_the_first_frame_is_an_error_frame(tmp_path: Path) -> None:
    """首帧之后上游坏了：状态码仍 200，帧序 `[meta, error]`，且**问答两行一起回滚**。

    分界线是「两行落住没有」而不是「HTTP 成不成功」：`RelayHead` 排在 `answer()` 之前，
    `meta` 已经流出去，此时改状态码已不可能。回滚那半句才是这条的承重——「有 `error` 帧却没有
    账」与「有账却没有帧」说的是同一件事的反面：账与帧同源。
    上游原文不回显（`upstream said` 在帧里必须看不见，同 `failure_reads` 的判据）。
    """
    fault = _status_error(openai.AuthenticationError, 401)
    with build_world(tmp_path, pages=[fault]) as world:
        world.arm(0)
        frames = frames_of(world.post())

        assert names(frames) == ["meta", "error"]
        error = frame_of(frames, "error")
        assert error["code"] == "model_call_failed"
        assert "upstream said" not in json.dumps(error, ensure_ascii=False)
        assert world.counts() == (0, 0)


def test_a_disconnect_still_books_the_turn(tmp_path: Path) -> None:
    """客户端读到 `meta` 就走：账照常落。

    这是对早前草稿「宁缺半账」的改判（规矩 10）：一次已经烧掉 embedding 与生成的问答，
    其账目是「为什么这次没答上来」的唯一证据。生成线程不受消费者影响，它跑完 `answer()`
    并 commit。只读首帧**不**代表服务端掐流，`finally` 里那句 `relay.stop()` 归
    `test_api_stream.py`；这条证的是「stop 之后账还是要落」。
    """
    with build_world(tmp_path) as world:
        world.arm(0)
        with world.stream() as response:
            assert next(response.iter_lines()) == "event: meta"
        # 离开上下文 = 连接已关，生成器收到 GeneratorExit

        assert _wait_until(lambda: world.counts() == (1, 2)), world.counts()


def test_a_disconnect_still_reads_the_upstream_to_the_end(tmp_path: Path) -> None:
    """断流之后我们仍把上游读完。

    这条**不是**在夸实现，是在记一笔成本：`is_retryable(stream_started=True)` 只锁死了
    「不重试」，并没有「客户端走了就掐上游」这回事，所以那笔 token 已经花掉了。写成断言而不是
    注释，是因为将来有人加「断连即弃流」时这条会红——那时要重做的是决策，不是悄悄少读半段。

    `pulls == 2`：剧本一块 + 一次抛 `StopIteration` 的拉取（`StreamUpstream.__next__` 先计数）。
    """
    with build_world(tmp_path) as world:
        world.arm(0)
        with world.stream() as response:
            next(response.iter_lines())
        assert world.chat is not None
        assert _wait_until(lambda: world.counts() == (1, 2)), world.counts()
        assert world.chat.upstreams[0].pulls == 2


# ------------------------------------------------------- 拒答：有帧有账不烧生成


def test_zero_recall_refuses_without_burning_generation(tmp_path: Path) -> None:
    """索引里什么都没有 → `no_relevant_sources` 拒答，`done` 帧照发，**一次生成都不烧**。

    拒答也落账（两行都在）：`refusal_reason` 那一列存在的意义就是让「这次为什么没答上来」可查，
    而它只出现在有行的地方。`chat.calls == []` 是这条的承重——一条「先问模型再判要不要引用」
    的实现给得出同样的帧，只是每一次拒答都白烧一段生成。
    """
    with build_world(tmp_path) as world:
        frames = frames_of(world.post())

        assert names(frames) == ["meta", "done"]
        done = frame_of(frames, "done")
        assert done["refusal_reason"] == "no_relevant_sources"
        assert done["content"]
        assert done["citations"] == []
        assert done["ordinal"] == 1
        assert world.chat is not None and world.chat.calls == []
        assert world.counts() == (1, 2)


def test_an_outsider_gets_the_same_refusal_as_an_empty_corpus(tmp_path: Path) -> None:
    """「知识库里没有」与「被 ACL 摘光」两发拿到**逐字相同**的终帧正文。

    区分这两件事等于把「这篇文档存在」交给一个没权限的人（存在性预言机，同 `docs/api.md`
    步 R 那一族）。现场顺序承重：先在不 arm 的索引上拿「没有」那一发，再 arm 让命中真的存在，
    于是部门外那一发拿到的是「有命中但被摘光」——两发落到同一个拒答出口，那两串字在同一用例里
    才可比。索引两路照旧把命中交回来（替身不看表达式），是**结果侧** `is_visible` 拦下的，
    所以这条同时是「引用层不会被绕过」的读数，而它一次生成都不烧。
    """
    with build_world(tmp_path) as world:
        empty = frame_of(frames_of(world.post()), "done")
        world.arm(0, 1)
        outsider = frame_of(frames_of(world.post(as_user=world.bob_id)), "done")

        assert empty["refusal_reason"] == "no_relevant_sources"
        assert outsider["refusal_reason"] == empty["refusal_reason"]
        assert outsider["content"] == empty["content"]
        assert outsider["citations"] == []
        assert world.chat is not None and world.chat.calls == []
        assert world.counts() == (2, 4)
