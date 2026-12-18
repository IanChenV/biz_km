r"""`POST /v1/chat/stream` 的真依赖读数。

量具是真 MySQL 8.4 + 真 RustFS + 真 Milvus standalone + 真百炼生成。跑法（前置：
`make up-local-stack` 起的隔离栈六件 healthy，**新卷要先 `alembic upgrade head`**；
MySQL/S3 口令是一次性生成的临时值，只进进程环境，本文件从不读 `.env`；`DASHSCOPE_API_KEY` 走
`Settings()` 的 env 文件通路，本文件也不读它）::

    set -a; . /tmp/<前缀>.env; set +a
    RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=13337 \\
        S3_ENDPOINT=127.0.0.1:19030 MILVUS_URI=http://127.0.0.1:19533 \\
        uv run pytest tests/test_api_chat_server.py -q --no-cov -rs -s

`tests/test_api_chat.py`（替身级）证的是**端点形状**：五帧的次序与封口、`meta` 早于任何正文、首字前
失败走信封、`on_delta` 永不抛、delta 拼接串是 `content` 前缀、四道身份闸、越权会话 404。那些判据
不需要真依赖，本文件**一条都不重抄**。本文件只量只有真依赖给得出的七件事：

1. **`degraded_codes` 与 `citations` 在真 MySQL 的 JSON 列上落住了**（前提 6）。那两列只有 Python 侧
   `default=list`、无 `server_default`（MySQL 8.4 的 JSON 列不接受字面量 DEFAULT，裸 INSERT 撞 1364
   已在 `rules/migrations.md` 的步 L 读数里量过）。SQLite 上默认值兜得住，所以「写侧漏带 list」这种
   bug 在替身级**结构上不可能被发现**；这里读回的是列上真值，`[]` 与 `NULL` 第一次分得开。
2. **元组进不了 pymysql 的 JSON 编码器**这件事由真通路量掉：`column_values()` 交 `list[dict]`
   （`outcome.py:as_row` 的注释点名了这一列），而替身级的 SQLite 会把元组照收，于是那条注释在替身级
   只是声明。
3. **`answer` 事件第一次真发射**（P4 挂到现在的「观测面与响应装配一起补」那笔）。判据是**双层**的：
   `answer` 那一行在场且 `content_chars` 等于库里的正文字符数，同时**正文本身不在捕获到的日志里**
   ——后者有牙齿是因为 `core/logging.py:LOG_JSON_RENDERER = JSONRenderer(ensure_ascii=False)`（中文
   原样落盘）；换成默认渲染器时 `\uXXXX` 会让同一条子串判定恒不命中，那条负断言就退化成装饰。
4. **同会话续聊的序号在真 MySQL 上是 2/3**，且 `next_ordinal` 的 `FOR UPDATE` + `MAX(ordinal)+1`
   第一次落在真 InnoDB 上。`qa_session` 仍是一行、`last_message_at` 前移、`kb_ids` 与 `title`
   在 JSON / String(255) 上原样往返。
5. **拒答那条也落账**：局外人拿不到引用，但 `qa_session` + 两行 `qa_message` 照写——「没答上来」
   在账上可查，是规矩 10 在问答侧的形状。
6. **存在性预言机在真库上成立**：局外人拿作者的 `session_id` 与拿一个不存在的 id，**逐字同句同码**，
   且这两发一条消息都不多写。替身级比的是两个响应对象，这里比的是两条谓词各自的读数。
7. **历史回灌真的走到了线上，且估算上限在真上游上兜得住**。两格：宽裕那一格断第二问的
   `tokens_input` **严格大于**第一问（替身级的 `ChatStub` 不记账，这一格在 SQLite 上恒为 None），
   并断两枚历史码**都不出现**——「历史进去了」在 API 面是拿不到的事实，只有上游回 usage 才量得出；
   挤爆那一格种一条超长旧答案再问，断**至少一枚历史码在场**（缺席就是「整段没记忆」与「给了上下文」
   同形，规矩 10 那一族）且**没有烧成 `context_overflow`**——`_HISTORY_TOKEN_CAP` 是估算出来的，
   真 tokenizer 说多少只有真上游知道（`chunking/tokens.py` 那句「估算不是计费口径」在这里兑现）。

档位名**不继承 Settings 的默认值**（理由写在 `_MODEL` 自己的注释上）：步 N 的六格读数见
`.claude/rules/model-access.md`；步 O 用 `llm_model="qwen-plus"` 自建档位是同处置先例。
终帧与库里都回读到 `_MODEL` 且 `is_degraded is False`——即这一发真走了公网百炼，而不是替身里那个
恒出块的 `ChatStub`。

一条**量具自身的限制**要写在最前面：`TestClient` 的传输层在 portal 跑完后**一次性交整个响应体**，
所以逐行读回来的「第一个 delta 出现在第几秒」不是首字延迟。本文件因此**不主张任何 TTFB 数字**，
只 report 整段墙钟；要量首字得真起 uvicorn 再 `curl -N`，属下一轮的未验项。

它**不主张**的东西，逐条是范围而不是遗漏：并发（同一会话两个请求撞 `next_ordinal` 的父行锁、
断流后线程仍落账——用户裁决整族排除，属下一轮）；**答案质量**（只断 `[1]` 在场、正文非空、可回溯，
不断那句话对不对，也不断 `[1]` 指向的是否语义上最该引的那块）；`stream_aborted` 与降级链的真触发
（需要上游断流，没量到就不编造条件）；`ping` 帧（无发射点，见 `api/stream.py:ping_frame`）；
`feedback` 表仍零写者；撤销可见性等价（规矩 13）。
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import String, cast, func, select, text
from sqlalchemy.orm import Session, sessionmaker

import factories as f
import mainline_stack_support as sp
from kb.api.identity import TENANT_HEADER, USER_HEADER
from kb.db.models import Chunk, Document, QaMessage, QaSession
from kb.db.models.enums import MessageRole, VersionStatus
from kb.main import create_app
from kb.processes import worker
from kb.services.generation.outcome import AnswerOutcome, RefusalReason
from kb.services.qanswer import next_ordinal, record_answer, record_question
from kb.services.storage import ObjectStoreConfig, ensure_bucket
from kb.vectorstore import client as vc
from kb.workers import JobRunResult
from server_gate import module_gate

module_gate(
    flag=os.environ.get("RUN_INTEGRATION"),
    milvus_uri=sp.SETTINGS.milvus_uri,
    mysql_password=sp.SETTINGS.mysql_password,
    s3_access_key=sp.SETTINGS.s3_access_key,
    dashscope_api_key=sp.SETTINGS.dashscope_api_key,
    skip_reason=(
        "`/v1/chat/stream` 真跑需 RUN_INTEGRATION=1 + 真 MySQL / RustFS / Milvus standalone + "
        "真百炼生成 key（`make up-local-stack` 起的隔离栈），四样前置由 server_gate 点名"
    ),
)

#: 本文件自己的两个租户。不与 `sp.SLUGS`、也不与步 O 那对共用：teardown 按租户删行，
#: 共用就会把别人的账带走，而本文件的主张里有「`qa_session` 恰有一行」这类计数。
_SLUGS = ("l1apichat-author", "l1apichat-odd")
_URL = "/v1/chat/stream"
#: 2026-12-13 探针已证的可用档位名（六格读数在 `.claude/rules/model-access.md`）。写死而不是读
#: `sp.CHAIN.llm_model`：后者是**生产默认值**，那一格本轮刚被换过；用例要钉的是「这一发用的模型」，
#: 跟着默认值漂就会把账号问题读成链路问题（旧默认 `qwen3.7-plus` 在当前凭据上恒回 403）。
_MODEL = "qwen3.8-flash"
CHAT = sp.CHAIN.model_copy(update={"llm_model": _MODEL})

#: 第一问取自样本正文的「审批流程」一节，答案唯一；续聊那问取自「打款时间」一节。
_FIRST_QUESTION = "单笔超过两千元的报销需要谁审批？"
_FOLLOWUP_QUESTION = "报销款是每周几集中打款？"
#: 与任何真会话 id 都不相撞的越界值：在 `le=BIGINT_SIGNED_MAX` 之内，而库里没有这一行。
_ABSENT_SESSION_ID = 10**12

#: 历史回灌那一格种进去的超长旧答案。长度取「远超 `_HISTORY_TOKEN_CAP` 的估算」而不是某个临界值：
#: 临界值需要知道线上那一批 sources 有多长，而那是这一格**要量的东西**，不能拿来当选样前提。
_LONG_HISTORY_QUESTION = "补充一下住宿标准"
_LONG_HISTORY_ANSWER = "住宿标准按城市档次分档报销。" * 250
#: 两枚历史码（`GenerationCode.HISTORY_DROPPED` / `HISTORY_TRUNCATED` 的 value）。抄字面量而不
#: import 枚举：抄错的那一侧会让断言恒假、当场红，而 import 之后码改名会让这一格**静默变绿**。
_HISTORY_CODES = ("history_dropped", "history_truncated")


@dataclass(frozen=True)
class World:
    """一条跑通的导入链留下的坐标。整模块共用——真上传 + 五跳 drain 很贵。"""

    tenant_id: int
    kb_id: int
    author_id: int
    outsider_id: int
    document_id: int
    version_id: int


@dataclass(frozen=True)
class Stream:
    """一发流式请求的**原始读数**（判据留在用例，夹具只取数）。"""

    status_code: int
    headers: dict[str, str]
    frames: tuple[tuple[str, dict[str, Any]], ...]
    seconds: float
    log_text: str


@dataclass(frozen=True)
class Turn:
    """作者第一问：流 + 库里那一行，同批取回。"""

    session_id: int
    question_id: int
    stream: Stream
    content: str
    row_citations: tuple[dict[str, Any], ...]


# --- 夹具：真客户端出自生产装配根，HTTP 侧一处注入都不给 ------------------------


@pytest.fixture(scope="module")
def conns() -> Iterator[worker.Connections]:
    with worker.open_connections(CHAT, ObjectStoreConfig.from_settings(CHAT)) as opened:
        yield opened


@pytest.fixture(scope="module")
def index(conns: worker.Connections) -> Iterator[Any]:
    vc.ensure_collection(conns.index_client, collection=sp.COLLECTION, dim=sp.SPEC.dim)
    try:
        yield conns.index_client
    finally:
        vc.drop_collection(conns.index_client, collection=sp.COLLECTION)


@pytest.fixture(scope="module")
def store(conns: worker.Connections) -> tuple[Any, str]:
    ensure_bucket(conns.store_client, bucket=conns.store_bucket)
    return conns.store_client, conns.store_bucket


@pytest.fixture(scope="module")
def http(conns: worker.Connections) -> Iterator[TestClient]:
    """真应用，**上游缝一处都不注入**，档位名是 `_MODEL`。

    `api/wiring.py:make_chat` 因此在请求期真造 `BailianChatClient`；`object_storage` 也不注入，
    与步 O 同一处置（那一发上传因此真开真关一个 S3 客户端）。
    """
    factory = conns.session_factory
    assert isinstance(factory, sessionmaker)
    with TestClient(create_app(CHAT, session_factory=factory)) as client:
        yield client


@pytest.fixture(scope="module")
def world(
    conns: worker.Connections, index: Any, store: tuple[Any, str], http: TestClient
) -> Iterator[World]:
    """真字节 → 真五跳 → READY，整模块复用。

    **必须是生成器夹具**（步 O 首跑炸的那条，2026-12-13）：写成 `return` + `try/finally` 会在建立
    当刻就把自己的租户删掉，症状不是夹具报错，而是每条用例 403「用户不存在或不属于当前租户」。
    """
    sp.wipe(conns, sp.SLUGS + _SLUGS)
    with conns.session_factory() as scope:
        tenant = f.make_tenant(scope, _SLUGS[0])
        kb = f.make_kb(scope, tenant, slug="handbook")
        dept = f.make_department(scope, tenant, "平台部")
        other = f.make_department(scope, tenant, "无关部门")
        author = f.make_user(scope, tenant, "l1apichat-author", primary_dept_id=dept.id)
        outsider = f.make_user(scope, tenant, "l1apichat-outsider", primary_dept_id=other.id)
        scope.commit()

        response = sp.upload(
            http,
            tenant_id=tenant.id,
            user_id=author.id,
            kb_id=kb.id,
            file_name="差旅报销制度.md",
            payload=sp.MAIN_MD.encode("utf-8"),
            mime="text/markdown",
        )
        assert response.status_code == 200, response.text
        body = response.json()["data"]
        version_id = int(body["version_id"])
        document_id = int(body["document_id"])

        handlers = worker.build_handlers(
            CHAT, client=index, store=store[0], bucket=store[1], sinks=worker.build_sinks()
        )

        def observe(result: JobRunResult, elapsed: float) -> None:
            assert result.succeeded, f"{result.kind.value} 没跑成：{result.error!r}"

        sp.drain(scope, handlers, worker_id="l1apichat", observe=observe)
        assert sp.status_of(scope, version_id)[0] == VersionStatus.READY.value
        rows = sp.index_rows(conns.index_client, tenant_id=tenant.id, document_id=document_id)
        assert rows, "索引侧零行：后面的问答没有可引的块"
        sp.report(
            f"链路就位：版本 {version_id} 文档 {document_id}，索引侧 {len(rows)} 行，"
            f"chunk 表 {len(sp.chunk_ids(scope, version_id))} 行，档位 llm_model={_MODEL}"
        )

        yield World(
            tenant_id=int(tenant.id),
            kb_id=int(kb.id),
            author_id=int(author.id),
            outsider_id=int(outsider.id),
            document_id=document_id,
            version_id=version_id,
        )
    sp.wipe(conns, _SLUGS)


@pytest.fixture
def session(conns: worker.Connections) -> Iterator[Session]:
    with conns.session_factory() as opened:
        opened.execute(text("set session innodb_lock_wait_timeout = 3"))
        yield opened


# --- 读件 ---------------------------------------------------------------------


def _headers(world: World, user_id: int) -> dict[str, str]:
    return {TENANT_HEADER: str(world.tenant_id), USER_HEADER: str(user_id)}


def _parse_frames(lines: Sequence[str]) -> list[tuple[str, dict[str, Any]]]:
    """把逐行读回来的 SSE 拆成 (帧名, data)。哑解析器，判据不在这里。"""
    frames: list[tuple[str, dict[str, Any]]] = []
    name = ""
    payload = ""
    for line in lines:
        if not line.strip():
            if name and payload:
                frames.append((name, dict(json.loads(payload))))
            name = ""
            payload = ""
            continue
        if line.startswith("event: "):
            name = line[len("event: ") :]
        elif line.startswith("data: "):
            payload = line[len("data: ") :]
    if name and payload:
        frames.append((name, dict(json.loads(payload))))
    return frames


def _ask(
    http: TestClient,
    world: World,
    user_id: int,
    question: str,
    *,
    session_id: int | None = None,
    capture_stdout: bool = False,
) -> Stream:
    """真打一发问答。`capture_stdout` 是给「`answer` 事件真发射」那一格开的窗口。

    答案事件由**问答线程**发出，而 `structlog.PrintLogger` 在**调用时**才解析 `sys.stdout`
    （`core/observability.py:event_logger` 的实测注），而 `sys.stdout` 是进程级的——所以主线程
    `redirect_stdout` 对那个线程同样成立。

    首字延迟**不在这里量**（模块 docstring 的量具限制：portal 交的是整段体）。
    """
    body: dict[str, Any] = {"question": question}
    if session_id is not None:
        body["session_id"] = session_id
    holder = io.StringIO()
    lines: list[str] = []
    started = time.perf_counter()
    with (
        http.stream("POST", _URL, headers=_headers(world, user_id), json=body) as response,
        contextlib.redirect_stdout(holder),
    ):
        status = response.status_code
        headers = dict(response.headers)
        for line in response.iter_lines():
            lines.append(line)
        seconds = time.perf_counter() - started
    return Stream(
        status,
        headers,
        tuple(_parse_frames(lines)),
        seconds,
        holder.getvalue() if capture_stdout else "",
    )


def _frame(stream: Stream, name: str) -> dict[str, Any]:
    hits = [data for event, data in stream.frames if event == name]
    assert len(hits) == 1, f"帧 `{name}` 应恰好一条，实得 {len(hits)}：{_names(stream)}"
    return hits[0]


def _names(stream: Stream) -> list[str]:
    return [event for event, _ in stream.frames]


def _messages(session: Session, session_id: int) -> list[tuple[int, str, str]]:
    """(ordinal, role, content)。`role` 走窄列 `cast(..., String())`（规矩 11：不加载实体）。"""
    rows = session.execute(
        select(QaMessage.ordinal, cast(QaMessage.role, String()), QaMessage.content)
        .where(QaMessage.session_id == session_id)
        .order_by(QaMessage.ordinal)
    ).all()
    return [(int(row[0]), str(row[1]), str(row[2])) for row in rows]


def _owned_rows(session: Session, owner_id: int) -> tuple[int, int]:
    """(会话数, 消息数)。存在性预言机那条按**数量**判「这两发什么都没写」。"""
    mine = select(QaSession.id).where(QaSession.owner_id == owner_id)
    sessions = int(session.scalar(select(func.count()).select_from(mine.subquery())) or 0)
    messages = int(
        session.scalar(select(func.count(QaMessage.id)).where(QaMessage.session_id.in_(mine))) or 0
    )
    return sessions, messages


def _json_lines(text: str) -> tuple[dict[str, Any], ...]:
    """捕获到的 stdout 里那些 JSON 账。非 JSON 的行（`[stack]` 那类 report）不参与判定。"""
    rows: list[dict[str, Any]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("{"):
            continue
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            rows.append(parsed)
    return tuple(rows)


def _history_codes(done: dict[str, Any]) -> list[str]:
    """终帧账目里那两枚历史码。空列表说的是「历史整段原样进场」，不是「这列没记」。"""
    return [str(code) for code in done["degraded_codes"] if code in _HISTORY_CODES]


def _envelope(http: TestClient, world: World, user_id: int, session_id: int) -> dict[str, Any]:
    """404 那两发的信封正文（缓冲读，不当流处理）。"""
    response = http.post(
        _URL,
        headers=_headers(world, user_id),
        json={"question": _FIRST_QUESTION, "session_id": session_id},
    )
    assert response.status_code == 404, response.text
    return dict(response.json())


# --- 作者的第一问（①②③共用，整模块只为此烧一发生成） ----------------------------


@pytest.fixture(scope="module")
def turn(http: TestClient, conns: worker.Connections, world: World) -> Turn:
    stream = _ask(http, world, world.author_id, _FIRST_QUESTION)
    assert stream.status_code == 200, f"{stream.status_code}：{_names(stream)}"
    meta = _frame(stream, "meta")
    session_id = int(meta["session_id"])
    with conns.session_factory() as scope:
        scope.execute(text("set session innodb_lock_wait_timeout = 3"))
        row = scope.execute(
            select(QaMessage.content, QaMessage.citations).where(
                QaMessage.session_id == session_id,
                QaMessage.role == MessageRole.ASSISTANT,
            )
        ).one()
    return Turn(
        session_id=session_id,
        question_id=int(meta["message_id"]),
        stream=stream,
        content=str(row[0]),
        row_citations=tuple(row[1]),
    )


# --- 1. 流式本身：帧序、响应头、delta 与库里的正文 -------------------------------


def test_the_stream_is_sse_meta_first_and_ends_on_one_done_frame(turn: Turn) -> None:
    stream = turn.stream
    names = _names(stream)
    assert names[0] == "meta" and names.count("meta") == 1, names
    assert names.count("done") == 1 and names[-1] == "done", names
    assert "error" not in names and "ping" not in names, f"真链路里出现了终/心跳帧：{names}"
    assert names.count("delta") >= 1, names
    assert stream.headers["content-type"].startswith("text/event-stream")
    assert stream.headers["x-accel-buffering"] == "no", "中间代理会把这串流攒成一段"
    assert "no-cache" in stream.headers["cache-control"]
    deltas = "".join(str(data["text"]) for event, data in stream.frames if event == "delta")
    assert deltas and turn.content.startswith(deltas), "delta 拼接串不是落库正文的前缀"
    sp.report(
        f"整段墙钟 {stream.seconds * 1000:.0f}ms（**不是 TTFB**，见模块 docstring），"
        f"{names.count('delta')} 个 delta 共 {len(deltas)} 字符，落库正文 {len(turn.content)} 字符",
        # 样本正文只进这里（`sp.report` 是给跑这一步的人看的量，不是应用留痕——见它的 docstring）。
        # 记它是为了「答案短」这个事实本身：档位换名后回答收窄到一句话，属质量口径，不进断言。
        f"正文样本：{turn.content[:80]!r}",
    )


def test_the_terminal_frame_names_the_model_that_actually_answered(turn: Turn) -> None:
    """终帧的两个模型列与身份列说的是同一个真上游。"""
    done = _frame(turn.stream, "done")
    assert done["requested_model"] == _MODEL, done["requested_model"]
    assert done["model"] == _MODEL, f"实际出图的不是请求的档位：{done['model']}"
    assert done["is_degraded"] is False, f"真链路上降级了：{done}"
    assert done["refusal_reason"] is None
    assert done["role"] == MessageRole.ASSISTANT.value
    assert done["ordinal"] == 1, f"新会话的答案行序号应是 1，实得 {done['ordinal']}"
    assert done["citations"], "终帧没有引用"
    assert done["content"] == turn.content, "终帧的正文列与库里那行不是同一份"
    assert "[1]" in turn.content, (
        "答案正文里没有角标——`dangling_markers` 只判越界、不判缺失，所以这一格只有用例在判："
        f"{turn.content[:200]}"
    )


# --- 2. 真 MySQL 上的账：两行、JSON 列、非 NULL --------------------------------


def test_the_two_rows_landed_and_the_json_columns_are_not_null(
    session: Session, turn: Turn
) -> None:
    """前提 6 那一格的唯一读数位置。"""
    rows = _messages(session, turn.session_id)
    assert [ordinal for ordinal, _, _ in rows] == [0, 1], rows
    assert [role for _, role, _ in rows] == [
        MessageRole.USER.value,
        MessageRole.ASSISTANT.value,
    ], rows
    assert rows[0][2] == _FIRST_QUESTION, "问题行落库的不是原话"

    answer = session.execute(
        select(
            QaMessage.degraded_codes,
            QaMessage.citations,
            QaMessage.tokens_input,
            QaMessage.tokens_output,
            QaMessage.latency_ms,
            QaMessage.requested_model,
            QaMessage.model,
        )
        .where(QaMessage.session_id == turn.session_id, QaMessage.role == MessageRole.ASSISTANT)
        .order_by(QaMessage.ordinal)
        .limit(1)
    ).one()
    codes = answer[0]
    assert codes is not None, (
        "`degraded_codes` 落成了 NULL——写侧漏带 list；真库上没炸只是因为压根没写"
    )
    assert codes == [], f"未降级却记了码：{codes}"
    assert isinstance(answer[1], list) and answer[1], f"`citations` 不是非空 list：{answer[1]!r}"
    assert answer[5] == _MODEL and answer[6] == _MODEL
    sp.report(
        f"两行落住；citations {len(answer[1])} 项；tokens in/out {answer[2]}/{answer[3]}；"
        f"latency {answer[4]}ms（`tokens_output` 为 None 说的是上游没回 usage，不是 0）"
    )


def test_citations_point_at_real_chunks_and_carry_the_mysql_title(
    session: Session, world: World, turn: Turn
) -> None:
    """引用能对回 `chunk` 表与 `Document.title`，且与终帧是同一批。"""
    done = _frame(turn.stream, "done")
    assert len(turn.row_citations) == len(done["citations"]), "帧与行的引用条数不一致"

    ordinal_by_chunk = dict(
        session.execute(
            select(Chunk.id, Chunk.ordinal).where(Chunk.version_id == world.version_id)
        ).all()
    )
    assert ordinal_by_chunk, "chunk 表零行"
    title = str(
        session.execute(select(Document.title).where(Document.id == world.document_id)).scalar_one()
    )
    assert title, "文档标题是空的，下面那条对账就是空转"
    for item in turn.row_citations:
        chunk_id = int(item["chunk_id"])
        assert chunk_id in ordinal_by_chunk, f"引用指向不属于本版本的块：{chunk_id}"
        assert int(item["ordinal"]) == int(ordinal_by_chunk[chunk_id]), (
            f"引用里的块序与库里不等：{item['ordinal']} vs {ordinal_by_chunk[chunk_id]}"
        )
        assert (int(item["document_id"]), int(item["version_id"])) == (
            world.document_id,
            world.version_id,
        )
        assert item["title"] == title, f"引用标题不是 MySQL 那一列：{item['title']!r}"
    numbers = [int(item["number"]) for item in turn.row_citations]
    assert numbers == list(range(1, len(numbers) + 1)), f"角标断档：{numbers}"
    sp.report(f"引用 {len(turn.row_citations)} 项，块 id / 块序 / 标题全部对上真库；标题 `{title}`")


# --- 3. 观测面：answer 事件真发射，且不落正文 ------------------------------------


def test_the_answer_event_is_emitted_once_and_carries_no_body(
    http: TestClient, conns: worker.Connections, world: World
) -> None:
    """自己打一发自带捕获的流：捕获窗口必须罩住整发请求才有效。"""
    stream = _ask(http, world, world.author_id, _FIRST_QUESTION, capture_stdout=True)
    assert stream.status_code == 200, f"{stream.status_code}：{_names(stream)}"
    lines = _json_lines(stream.log_text)
    hits = [row for row in lines if row.get("event") == "answer"]
    assert len(hits) == 1, (
        f"`answer` 事件应恰好一条，实得 {len(hits)}；捕获到 {len(lines)} 行 JSON 账"
    )
    event = hits[0]
    assert "content" not in event, f"日志里出现了 `content` 键：{sorted(event)}"
    assert not [row for row in lines if row.get("event") == "chat_turn_failed"]

    session_id = int(_frame(stream, "meta")["session_id"])
    with conns.session_factory() as scope:
        scope.execute(text("set session innodb_lock_wait_timeout = 3"))
        content = str(
            scope.execute(
                select(QaMessage.content).where(
                    QaMessage.session_id == session_id,
                    QaMessage.role == MessageRole.ASSISTANT,
                )
            ).scalar_one()
        )
    assert content
    assert event["content_chars"] == len(content), (
        f"事件记的字符数与库里正文不等：{event['content_chars']} vs {len(content)}"
    )
    assert event["citations_count"] == len(_frame(stream, "done")["citations"])
    assert event["degraded_codes"] == "" and event["degraded_count"] == 0
    assert event["model"] == _MODEL
    assert content[:80] not in stream.log_text, "答案正文进了日志"
    sp.report(f"`answer` 事件的键：{sorted(event)}（正文不落，定案 7）")


# --- 4. 局外人：拒答但账照落 -----------------------------------------------------


def test_the_outsider_is_refused_and_still_billed(
    http: TestClient, session: Session, world: World
) -> None:
    stream = _ask(http, world, world.outsider_id, _FIRST_QUESTION)
    names = _names(stream)
    assert stream.status_code == 200, f"{stream.status_code}：{names}"
    assert names[0] == "meta" and names.count("done") == 1 and "error" not in names, names
    assert "delta" not in names, f"局外人拿到了正文：{names}"
    done = _frame(stream, "done")
    assert done["refusal_reason"] == RefusalReason.NO_RELEVANT_SOURCES.value, done
    assert done["citations"] == []
    assert done["model"] is None, "没烧生成，`model` 该是 NULL 而不是拿链首顶替"
    assert done["is_degraded"] is True, "拒答本身就是降级口径（`outcome.is_degraded`）"

    rows = _messages(session, int(_frame(stream, "meta")["session_id"]))
    assert [ordinal for ordinal, _, _ in rows] == [0, 1], f"拒答不落账：{rows}"
    assert rows[0][2] == _FIRST_QUESTION and rows[1][2], "拒答话术没落进答案行"
    sp.report(f"局外人拒答 `{done['refusal_reason']}`，会话仍落两行，答案行 {len(rows[1][2])} 字符")


# --- 5. 同会话续聊：序号、单行会话、last_message_at ------------------------------


def test_a_second_turn_in_the_same_session_extends_the_ordinary_numbers(
    http: TestClient, conns: worker.Connections, session: Session, world: World, turn: Turn
) -> None:
    with conns.session_factory() as scope:
        before = scope.execute(
            select(QaSession.last_message_at).where(QaSession.id == turn.session_id)
        ).scalar_one()
    assert isinstance(before, datetime), f"首发之后 `last_message_at` 没写：{before!r}"

    stream = _ask(
        http,
        world,
        world.author_id,
        _FOLLOWUP_QUESTION,
        session_id=turn.session_id,
    )
    assert stream.status_code == 200, f"{stream.status_code}：{_names(stream)}"
    meta = _frame(stream, "meta")
    done = _frame(stream, "done")
    assert int(meta["session_id"]) == turn.session_id, "续聊换了会话"
    assert int(meta["message_id"]) != turn.question_id, "问题行没新开"
    assert done["ordinal"] == 3, f"续聊答案序号应是 3，实得 {done['ordinal']}"

    rows = _messages(session, turn.session_id)
    assert [ordinal for ordinal, _, _ in rows] == [0, 1, 2, 3], rows
    assert [role for _, role, _ in rows] == [
        MessageRole.USER.value,
        MessageRole.ASSISTANT.value,
        MessageRole.USER.value,
        MessageRole.ASSISTANT.value,
    ], rows
    session_row = session.execute(
        select(QaSession.kb_ids, QaSession.title, QaSession.last_message_at).where(
            QaSession.id == turn.session_id
        )
    ).one()
    assert isinstance(session_row[0], list) and session_row[0] == [], (
        f"`kb_ids` 的 JSON 往返不是空 list：{session_row[0]!r}"
    )
    assert session_row[1] == _FIRST_QUESTION[:255], f"标题不是首问的截断：{session_row[1]!r}"
    after = session_row[2]
    assert isinstance(after, datetime) and after > before, (
        f"`last_message_at` 没前移：{before} → {after}"
    )
    sp.report(
        f"续聊就位：四行序号 0..3，`last_message_at` 前移 {after - before}，"
        f"标题 {len(str(session_row[1]))} 字符"
    )


# --- 6. 存在性预言机：别人的会话与不存在的会话逐字同句 ----------------------------


def test_an_outsider_holding_a_real_session_id_gets_the_same_sentence_as_a_missing_one(
    http: TestClient, session: Session, world: World, turn: Turn
) -> None:
    """这条在真库上第一次可比：两条谓词各自的读数，且一条消息都不多写。"""
    before = _owned_rows(session, world.outsider_id)
    stolen = _envelope(http, world, world.outsider_id, turn.session_id)
    absent = _envelope(http, world, world.outsider_id, _ABSENT_SESSION_ID)
    for payload in (stolen, absent):
        assert payload["success"] is False, payload
        assert payload["error"]["code"] == "not_found", payload["error"]
    assert stolen["error"] == absent["error"], (
        f"两种失败的对外话术不同：{stolen['error']} vs {absent['error']}"
    )
    assert _owned_rows(session, world.outsider_id) == before, (
        "越权续聊写出了行：会话/消息计数在两次 404 之间变了"
    )
    sp.report(f"404 逐字同句 `{stolen['error']['message']}`，局外人的账仍是 {before}")


# --- 7. 历史回灌：同一问句两遍的 usage 差额，与超长旧答案落的那一枚码 ----------------


def test_the_same_question_costs_more_once_a_previous_turn_is_included(
    http: TestClient, world: World, turn: Turn
) -> None:
    """「历史进去了」在 API 面拿不到，只有上游回 usage 才量得出——替身级那一格恒为 None。

    对照刻意做成**同一句话问两遍**：第一遍就是 `turn` 那一发（新会话，库里还没有任何轮），
    第二遍排在同一会话之后（历史里有一轮）。换成两个不同问句，就会把「检索到的来源变了」
    与「历史进去了」压进同一个差额里，归因当场失效，那条严格大于也成了随样本内容漂的断言。
    """
    bare = _frame(turn.stream, "done")
    assert bare["refusal_reason"] is None, bare
    assert isinstance(bare["tokens_input"], int), f"上游没回 usage，这一格量不出东西：{bare}"
    assert _history_codes(bare) == [], f"新会话的第一问拿到了历史码：{bare['degraded_codes']}"

    second = _ask(http, world, world.author_id, _FIRST_QUESTION, session_id=turn.session_id)
    assert second.status_code == 200, f"{second.status_code}：{_names(second)}"
    done = _frame(second, "done")
    assert done["refusal_reason"] is None, done
    assert isinstance(done["tokens_input"], int), done

    bare_cost = int(bare["tokens_input"])
    cost = int(done["tokens_input"])
    assert cost > bare_cost, (
        f"同一问句带一轮历史，输入 token 没有变大（{bare_cost} → {cost}）"
        "——历史没进线上 prompt。替身级那几发只数消息条数，量不到这件事"
    )
    assert _history_codes(done) == [], f"一轮正常长度的历史不该被挤掉：{done['degraded_codes']}"
    sp.report(
        f"同一问句：无历史 {bare_cost} token，带一轮历史 {cost} token，差额 {cost - bare_cost}"
    )


def test_an_overlong_previous_turn_reports_a_code_and_still_answers(
    conns: worker.Connections, http: TestClient, world: World, turn: Turn
) -> None:
    """估算上限在真 tokenizer 上兜不兜得住，只有真上游知道（`chunking/tokens.py` 那句硬话）。

    旧答案用**生产写端**种进去而不是手搓 INSERT：`recent_turns` 读的正是那张表的窄列，
    绕过写端就等于绕过了「账面形状」这一半。必须 `commit()`——下一发的历史读发生在
    `api/chat.py` 答案线程自己的 Session 里，未提交它根本看不见这几行。

    断言只写「至少一枚历史码在场」而不点名哪一枚：落的是 `history_truncated`（截半进场）
    还是 `history_dropped`（整轮不要）取决于线上那批 sources 占了多大预算，而那是本格的
    **输入**不是结论——把它钉进断言等于让用例去复述一个未量的数。承重的两件事是：
    **有码**（否则「整段没记忆」与「给了上下文」同形，规矩 10 那一族）、
    **没烧成 `context_overflow`**（估算要是压不住真 prompt，这里就是一次真拒答）。
    """
    with conns.session_factory() as scope:
        scope.execute(text("set session innodb_lock_wait_timeout = 3"))
        ordinal = next_ordinal(scope, tenant_id=world.tenant_id, session_id=turn.session_id)
        record_question(
            scope,
            tenant_id=world.tenant_id,
            session_id=turn.session_id,
            ordinal=ordinal,
            content=_LONG_HISTORY_QUESTION,
        )
        record_answer(
            scope,
            tenant_id=world.tenant_id,
            session_id=turn.session_id,
            ordinal=ordinal + 1,
            outcome=AnswerOutcome(
                content=_LONG_HISTORY_ANSWER,
                requested_model=_MODEL,
                model=_MODEL,
            ),
        )
        scope.commit()

    stream = _ask(http, world, world.author_id, _FIRST_QUESTION, session_id=turn.session_id)
    assert stream.status_code == 200, f"{stream.status_code}：{_names(stream)}"
    done = _frame(stream, "done")
    codes = _history_codes(done)
    assert codes, f"超长旧答案进场后一个历史码都没有：{done['degraded_codes']}"
    assert done["refusal_reason"] is None, (
        f"估算上限没兜住，超长历史挤成了真拒答 {done['refusal_reason']}：{done}"
    )
    assert done["is_degraded"] is True, "落了降级码却没标降级，响应自相矛盾"
    assert done["model"] == _MODEL, done
    sp.report(
        f"{len(_LONG_HISTORY_ANSWER)} 字符的旧答案落 `{codes}`，"
        f"全部降级码 {done['degraded_codes']}，输入 {done['tokens_input']} token，仍拿到答案"
    )
