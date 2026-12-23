r"""`POST /v1/chat/stream`：问答的流式出口，也是 `qa_message` 的第一个写者。

链路的另一半早就在（`services/generation/answer.py`），缺的是这个装配点。它要同时定下四件
「只在端点才知道」的事：**session 归谁、首字前的失败长什么样、账在什么时候落、断流之后落不落**。

一、session 从交给线程那刻起只归线程（规矩 5 的两处提交点之一）

带 yield 的依赖在响应体开始消费**之前**就退出了（Starlette 0.106+ 的语义，实测前提 1），所以
`get_session` 那一格在这个端点上只做**读**（解析档位），它 commit 的是一个只读事务。写的那半
另起一个 Session：`app.state.session_factory()` 现造，交给答案线程，端点手里一份都不留。

这不是「换个地方拿 Session」，是本轮唯一一处**主动偏离** HTTP 侧旧口径的地方，理由写在
`core/db_sync.py` 决定 4 与 `.claude/rules/http-entry.md`：流式响应的生命周期比依赖长，
要么端点自己持有一个，要么把账推迟到下一次请求去补——后者就是「有答案没账」。

三条跟着来的硬口径：

- **不把 `actor.session` 递给线程。** `ActorContext.session` 是 `get_actor` 依赖注入的那个请求
  Session，它已经 commit + close 了。线程只用 `actor` 里的三个身份标量与 `principal_view`
  （主体集在请求期就物化好了，不占 session）。读错那一格的表现是
  「Session 在另一个线程里被复用」—— SQLAlchemy 的 Session 既非线程安全也非可重入。
- **提交点只有一个，且排在终帧之前**（`RelayDone` 的 docstring：先落账再交帧）。反过来写，
  客户端会拿着一个还没提交的 `session_id` 去查历史。
- **`except BaseException`**，与 `get_session` 同一读法：线程里没有任何人接得住异常，
  而 anyio 的取消、`MemoryError` 都不在 `Exception` 里。

二、首字之前的失败**不进帧**

端点返回 `StreamingResponse` 之前先同步 peek 队首（`_await_head`）。是失败就原样 raise，
由 `register_error_handlers` 落成统一信封 + 正确状态码——那时还没有响应体，规矩 20 不破。
peek 等到的是 `RelayHead` 才开流。于是同一次失败有两条出口，且**分界线是明确的**：
问答两行还没落住（会话不存在、越权、缺凭据、索引开不出来）⇒ 信封；已经落住 ⇒ `error` 帧。
形状词汇两边共用 `core/errors.py:failure_reads`，所以不会出现「信封说 A、帧里说 B」。

三、客户端走了，账还是要落

生成器的 `finally` 只 `relay.stop()`（set 旗标），**不等线程、不取消线程**。答案线程照旧跑完
`answer()` 并 commit 那两行。这是对早前草稿「宁缺半账」的改判：指针给规矩 10——留痕不许静默，
而一次已经烧掉 embedding 与生成的问答，其账目恰恰是「为什么这次没答上来」的唯一证据。
代价要说清：断流后我们仍在上游继续读完整段（`is_retryable(stream_started=True)` 已锁死不重试，
但没有「客户端走了就掐上游」这回事），那笔 token 已经花了。

四、`on_delta` 交的是 `DeltaRelay.offer` 的适配器，**永不抛**

前提 4：`complete.py` 外面那个 `except Exception` 会把任何从注入位逃出来的异常收成
`stream_aborted`，于是「我们的队列满了」会被记成「上游断了」。队列有界（容量 1）是有意的，
满了就等一拍再看停止旗标，而不是丢弃、也不是扩容。

五、一个端点两条链路，`mode` 是**逐请求**选的，不是进程开关

`mode="fixed"`（缺省）走 P4 固定管线，`mode="agent"` 走 Agentic 那张图。放在请求体而不是
`Settings`，是「本机配错静默换链路」这一族的正面回避：环境变量路线下，一次 `.env` 改动会让
所有问答悄悄换一条链，而两条链的**读数**（引用数、降级码、墙钟）本来就是要拿来比的——
一条比另一条好这件事必须由同一时刻、同一身份、同一问句的两发来回答，而不是由部署机上的一行值
回答。缺省仍是固定管线：新链路不靠「默认就是它」获得流量。

跟着来的三条，每条对应一种写歪：

- **两条链共用同一个提交点与同一批观测缝**（`tests/test_app.py::_COMMIT_QUOTA` 给
  `api/chat.py` 的配额仍是 1）。`mode` 换的是**生成那一段**怎么跑，不换账落在哪一事务里；
  为 agent 另开一处 commit 就是把「有答案没账」重新请回来。`on_call` / `on_answer` /
  `on_drop` / `on_embed` 四格取自同一份 `QaSinks`，`on_trace` 另取一枚 `TOOL_CALL` 的 sink
  （它不在 `QaSinks` 里：那四格的名字与 `answer()` 的关键字名逐字相同是一条契约，
  见 `services/qanswer/records.py:QaSinks` 的 docstring，agent 独有的第五格不能挤进去）。
- **审计行的命运是结构性决定的，不是这里新写的**：`services/agent/nodes.py` 在批边界调
  `record_tool_traces`（只 flush），于是它随下面那次 `session.commit()` 一起提交，
  随 `_run_turn` 的 `except BaseException: session.rollback()` 一起回滚。这兑现
  `services/agent/ledger.py` 模块头那句「接线那个人要自己决定」——**决定是「随答案同批」**，
  理由是孤儿行会让合规查询说假话，而「图跑挂但工具真被执行过」这一格今天只能靠日志找回。
- **两条链在帧形上从此同形，而它们仍然不是同一条链**（2026-12-21 任务 2 改口；此前这一格写的是
  「两处差异本轮不抹平」，那两样是 agent 那一档的中间帧与历史消费。**更正只写转述**——原句字面量
  抄回来会让复扫的 grep 抓到更正自己（同一课见 `rules/http-entry.md` 的复扫三条纪律）。两处都由
  `tests/test_api_agent.py` 钉成断言，断言随实现一起翻了向）：
  ① `complete()` 现在拿到 `on_delta`，agent 档也逐块外吐；② 历史由**两条链各自**读一次
  （同一个 `recent_turns`、同一组坐标，坐标由分派点按关键字递入），agent 那份再经装配点交给图。
  「在分派点读一次、递给两链」是 RED 时并列的另一条合法路线，GREEN 没选它，取舍与代价写在
  `docs/progress/p8-round3.md` 格 11。于是两档的帧序都是
  `meta → delta* → done`，**「这一段是谁答的」在响应里只剩 `meta` 的 `chain` 那一格说得出**——
  这就是它 2026-12-21 起必填的理由，也是它不许由帧形反推的理由。
  仍然不等价的是**证据形状**（工具轨迹、`facts` 段、`degraded_codes` 的组成），那正是要拿来比的
  东西，不是要抹平的东西。

`def` 而不是 `async def`：与 `/readyz`、`/v1/search` 同一条理由——同步 driver 与同步模型客户端
会阻塞事件循环，`def` 端点由 starlette 丢进线程池。
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Literal

from fastapi import APIRouter, Body, Request
from fastapi.responses import StreamingResponse

from ..core.config import Settings
from ..core.db_sync import SessionDep
from ..core.logging import bind_request_context, clear_request_context, get_logger
from ..core.observability import EventName, sink_for
from ..db.models.common import BIGINT_SIGNED_MAX
from ..db.models.enums import MessageRole
from ..llm.policy import model_chain
from ..llm.wiring import (
    agent_mcp_allowed_tools_from_settings,
    read_retry_policy_from_settings,
    retry_policy_from_settings,
    timeout_policy_from_settings,
)
from ..services.acl.index_state import acl_version_of
from ..services.agent.assembly import build_agent_nodes
from ..services.agent.graph import build_runner
from ..services.agent.tools.kb_search import MAX_QUERY_CHARS
from ..services.generation import answer as run_answer
from ..services.mcp import mcp_turn
from ..services.qanswer import (
    build_sink_callbacks,
    load_qa_session,
    next_ordinal,
    open_qa_session,
    recent_turns,
    record_answer,
    record_question,
    record_retrieval_trace,
)
from ..services.retrieval.config import RetrievalConfig
from .fields import RequestId
from .identity import ActorDep
from .stream import (
    SSE_MEDIA_TYPE,
    SSE_RESPONSE_HEADERS,
    DeltaRelay,
    RelayDelta,
    RelayDone,
    RelayFailure,
    RelayHead,
    delta_frame,
    done_frame,
    error_frame,
    meta_frame,
)
from .wiring import (
    EmbedderDep,
    borrowed_index_client,
    make_chat,
    make_decision_client,
    make_reranker,
    resolve_profile,
)

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker

    from ..domain.model_profile import ModelProfile
    from ..llm.breaker import CircuitBreaker
    from ..llm.chat import ChatClient
    from ..llm.embeddings import Embedder
    from ..llm.toolcall import ToolDecisionClient
    from ..services.agent.outcome import ToolTrace
    from ..services.generation import AnswerOutcome
    from ..services.mcp import McpLedger, StdioServer
    from ..services.qanswer import QaSinks
    from ..services.retrieval.principals import PrincipalView
    from ..services.retrieval.rerank import Reranker

router = APIRouter(tags=["chat"])
logger = get_logger(__name__)

#: 答案线程的名字前缀。带上它不是好看：`threading.enumerate()` 出现在 py-spy 与
#: faulthandler 的转储里时，「有一串叫 `kb-chat-*` 的线程挂在 MySQL 上」就是断流与慢查询的
#: 第一现场，而一条匿名 `Thread-7` 什么也说不出来。
_THREAD_PREFIX = "kb-chat"

#: 终帧里的角色。它**不是**从 `AnswerOutcome` 或请求里推出来的，而是指向 `record_answer` 写进
#: 那一列的同一个枚举成员：帧与行说的是同一个角色，靠的是共用 `MessageRole.ASSISTANT`，
#: 不是靠两处都写 `"assistant"`——字面量那份会随枚举改名而静默对不上号（规矩 10 的同族）。
_ANSWER_ROLE = MessageRole.ASSISTANT.value

#: 这个端点认识的两条链路。字面量在 `ChatMode` 里声明一次，`Body()` 的默认值与端点里的
#: 分派都引用这两个名字——**不允许多处再写一遍 `"agent"`**，否则「加了第三档而没接上分派」
#: 这种形状在 pydantic 那边通过、在我方这里静默走固定管线。
#: `tests/test_api_agent.py` 按 `typing.get_args(ChatMode)` 与两枚常量双向对拍，钉的是
#: 「声明的档位集合 == 代码里真分派的档位集合」，而不是任何一份字面量清单。
ChatMode = Literal["fixed", "agent"]
CHAT_MODE_FIXED: ChatMode = "fixed"
CHAT_MODE_AGENT: ChatMode = "agent"


@dataclass(frozen=True, slots=True)
class _AgentTurn:
    """agent 档独有的装配件，`mode` 不是它时整格为 `None`。

    单独一个类型，而不是把 `decision_client`、那些闸值与 `on_trace` 摊进 `_Turn`：
    固定管线不该带着它一辈子读不到的字段。

    闸值在这里**已经是标量**（`settings.agent_*` 在端点体里读），不带 `Settings` 进线程：
    `services/agent/**` 全树禁 import `kb.core.config`（`tests/test_agent_layering.py`），
    翻译只许发生在入口（`assembly.py` 模块头规矩 1，取向同 `processes/worker.py:build_handlers`）。

    `tool_timeout_seconds` 是这一格里唯一的**超时上界**，而配套的重试策略
    **不在**这里——`RetryPolicy` 在装配点由 `wiring.retry_policy_from_settings` 现造（同
    `retry` 那一枚的处理）：把策略对象存进 `_AgentTurn` 等于让端点体承担「谁决定退避曲线」，
    而那个决定只住在 `llm/wiring.py`。标量与策略分开走，是这两格不同源的唯一理由。

    `on_trace` 与 `sinks` 里那四格不同源，是刻意的：`QaSinks` 的字段名与 `answer()` 的关键字名
    逐字相同是一条契约（`services/qanswer/records.py` 模块头），agent 独有的第五格挤进去就把那条
    契约改成了「四格跟 answer 同名、第五格跟谁同名」。它只由 `core/observability.sink_for` 造。

    `breaker` 是这一格里**唯一不由本请求构造、也不随请求作废**的一枚：它取
    `request.app.state.breaker`，即 `main.create_app` 装配期挂上的那一张进程级熔断器。
    写在这里而不是在装配点现造，是 `services/agent/assembly.py` 口径 3 的兑现方——每请求一枚
    熔断器永远跳不了闸，而它读起来像有保护。取对象而不是取 `Request`：`app.state` 的寿命归进程，
    同 `factory=request.app.state.session_factory` 是一族（`_Turn` 那条「不把 Request 递进线程」
    挡的是请求作用域，不是进程作用域）。

    `mcp_servers` 与 `mcp_ledger` 是同一族的第二对，且**它们的取向相反**——这一对是「进程级对象
    递给一轮」，那一族是「一轮的数据递给进程」。配置声明只在 `main.create_app` 解析一次
    （坏配置 ⇒ 进程起不来，规矩 23），账也只在同一处开一次；两者都不许在请求期重解析一遍，
    否则「配了哪台」就有了两个答案，而 `GET /v1/mcp/servers` 读的是第一个。
    **这里交的是声明而不是会话**：会话由 `_run_agent` 里那个 `with mcp_turn(...)` 每轮新开
    （`services/mcp/stdio.py` 模块头拒绝进程级常驻会话的理由在那儿），存进 `_AgentTurn` 的
    必须是一件能跨线程安全读的东西。
    """

    decision_client: ToolDecisionClient
    max_tool_calls: int
    tool_result_max_chars: int
    facts_max_chars: int
    budget_seconds: float
    tool_timeout_seconds: float
    breaker: CircuitBreaker
    on_trace: Callable[[ToolTrace], None]
    mcp_servers: tuple[StdioServer, ...]
    mcp_ledger: McpLedger


@dataclass(frozen=True, slots=True)
class _Turn:
    """一次问答要的全部东西，在**端点体内**算好，之后线程只读不写。

    为什么不把 `Request` 递进线程：请求对象的生命周期归 HTTP，线程持有它等于在读一个
    可能已经被回收的对象（`request.app.state` 今天还活着，但 `request.state` 那一格不是契约）。
    所以这里逐项翻成标量与值对象——多写一次显式投影，换来「线程能碰的东西全都看得见」。

    `index_injected` 单独一格而不是把 `Request` 留下：索引客户端必须**在线程里**开
    （见 `wiring.borrowed_index_client`），而「用注入的替身还是现开」这件事只有装配根知道。
    """

    factory: sessionmaker[Session]
    relay: DeltaRelay
    settings: Settings
    sinks: QaSinks
    tenant_id: int
    owner_id: int
    request_id: str
    question: str
    session_id: int | None
    kb_ids: tuple[int, ...]
    profile: ModelProfile
    #: 请求期就物化好的主体视图（`ActorContext` 里那一格，frozen 值对象）。跨线程递它而不是
    #: 递 `actor.session`：视图已经是**结果**，不再需要数据库。
    principal_view: PrincipalView
    chat: ChatClient
    embedder: Embedder
    reranker: Reranker
    index_injected: object | None
    #: 这一轮走哪条链。它随请求进来（`mode` 字段），不是进程配置——见模块 docstring 第五节。
    mode: ChatMode = CHAT_MODE_FIXED
    #: `mode` 是 agent 时**必须**非 `None`，两者在端点体里成对写。`_generate` 按 `mode` 分派
    #: 而不是按「这格在不在」分派：后者会把一次装配错误静默洗成「这条链答得差」，而本轮交付的
    #: 恰恰是两条链的对比读数。
    agent: _AgentTurn | None = None


@router.post("/v1/chat/stream")
def chat_stream(
    request: Request,
    actor: ActorDep,
    session: SessionDep,
    embedder: EmbedderDep,
    question: Annotated[str, Body(min_length=1, max_length=MAX_QUERY_CHARS)],
    session_id: Annotated[int | None, Body(gt=0, le=BIGINT_SIGNED_MAX, strict=True)] = None,
    kb_ids: Annotated[list[RequestId] | None, Body()] = None,
    mode: Annotated[ChatMode, Body()] = CHAT_MODE_FIXED,
) -> StreamingResponse:
    """一个问题 + 一个会话 → 一串 SSE 帧，顺带把问答两行落进 MySQL。

    入参只有四个，前三个的分界线与 `/v1/search` 逐字相同：`kb_ids` 说的是「在哪些库里找」，
    主体集由 `ActorDep` 在请求期物化好，**请求体里没有任何主体、部门、标签字段**。
    第四个 `mode` 只在两条链路之间选一条，**不改任何权限判定**（它在 `ChatMode` 里枚举，
    所以 `"hybrid"` 与显式 `null` 都是 422 而不是「读成缺省」——可空写法会让越界值被 FastAPI
    读成「没传」，`api/search.py` 那条实测同族）。
    `session_id` 缺省即开新会话（新会话的 id 只在 `meta` 帧里出现，所以断流的客户端
    至少拿到一次），带值即续聊，归属不符则是 404 而不是帧。

    两个 id 入参都是**严格**整数形状（元素判据与 `/v1/search` 共用 `api/fields.py:RequestId`）：
    宽松模式下 `{"kb_ids": [true]}` 会静默变成 `[1]`，把服务层那道专门挡布尔的闸绕过去；
    `{"session_id": true}` 同理会被读成「续聊会话 1」而不是被拒。

    四件事都排在返回响应之前，各自挡一种坏法：

    1. `resolve_profile`——档位决定链首与预算，「装配就错了」必须早于任何写入。
    2. `load_qa_session`——越权/不存在的会话**根本不该起线程**。这也是那条 404 走信封的
       唯一原因：此时一个字节都还没发出去。
    3. `make_chat` / `make_reranker`，以及 `mode="agent"` 时多一枚 `make_decision_client`——
       缺凭据在这里抛裸 `RuntimeError`（→ 500），于是「部署没配好」不会变成一帧 `error`。
       它**只在 agent 档调**：固定管线那一档的既有形状因此一字不变，包括「没配百炼 key 的部署
       仍能把问答跑成缺省那条链」这件事。
    4. `_await_head`——见模块 docstring 第二节。

    **本轮未挡的一种输入**：`question=" "`（只有空白）能过 `min_length=1`，于是白烧一次
    embedding。`/v1/search` 同形，两处一起收进 `rules/http-entry.md` 的未收口项，
    不在这里单边加一道闸——那会让两个入口对同一个服务层给出不同的话。
    """
    settings: Settings = request.app.state.settings
    ids = tuple(kb_ids or ())

    profile = resolve_profile(session, settings=settings, tenant_id=actor.tenant_id, kb_ids=ids)
    if session_id is not None:
        load_qa_session(
            session, tenant_id=actor.tenant_id, owner_id=actor.actor_user_id, session_id=session_id
        )

    relay = DeltaRelay()
    # 只有 agent 档才现造决策客户端与那些闸值：固定管线不许为它付一次 `require_dashscope_key()`，
    # 也不许在 `_Turn` 上带着一辈子读不到的格子（模块 docstring 第五节第一条）。
    agent: _AgentTurn | None = None
    if mode == CHAT_MODE_AGENT:
        agent = _AgentTurn(
            decision_client=make_decision_client(request, profile),
            max_tool_calls=settings.agent_max_tool_calls,
            tool_result_max_chars=settings.agent_tool_result_max_chars,
            facts_max_chars=settings.agent_facts_max_chars,
            budget_seconds=settings.agent_total_budget_seconds,
            tool_timeout_seconds=settings.agent_tool_timeout_seconds,
            # 进程级那一枚，不是本请求现造的（`assembly.py` 口径 3 的唯一兑现方）
            breaker=request.app.state.breaker,
            on_trace=sink_for(EventName.TOOL_CALL),
            # 同取向：声明与账都归进程，会话归本轮（`_run_agent` 那个 `with mcp_turn`）。
            mcp_servers=request.app.state.mcp_servers,
            mcp_ledger=request.app.state.mcp_ledger,
        )
    turn = _Turn(
        factory=request.app.state.session_factory,
        relay=relay,
        settings=settings,
        sinks=build_sink_callbacks(),
        tenant_id=actor.tenant_id,
        owner_id=actor.actor_user_id,
        request_id=actor.request_id,
        question=question,
        session_id=session_id,
        kb_ids=ids,
        profile=profile,
        principal_view=actor.principal_view,
        chat=make_chat(request, profile),
        embedder=embedder,
        reranker=make_reranker(request, profile),
        index_injected=request.app.state.index_client,
        mode=mode,
        agent=agent,
    )
    # `daemon=True` 不是省事：停机时不 join 一条还在读上游的线程，否则优雅停机的下界
    # 就是 `llm_total_budget_seconds`。代价要写明——SIGTERM 之后**正在跑的那次问答会丢账**
    # （线程随进程一起没，事务从未提交）。它与「客户端走了、账照落」不是一回事：后者是进程
    # 活着时同一个线程跑完，前者没有地方能跑完。本轮接受这个范围。
    threading.Thread(
        target=_run_turn, args=(turn,), name=f"{_THREAD_PREFIX}-{turn.owner_id}", daemon=True
    ).start()

    head = _await_head(relay)
    return StreamingResponse(
        _frames(
            relay,
            head,
            # `model_chain(profile)[0]` 与 `complete()` 里的 `chain.models[0]` 是同一个表达式、
            # 同一个输入，所以首帧说的「你以为在用谁」与终帧的 `requested_model` 恒等
            model=model_chain(profile)[0],
            acl_version=acl_version_of(turn.principal_view.refs),
            # 交的是**本轮实际走的那条链**，取自端点入参而不是 `_generate` 里再判一次：
            # 后者会把档位写成第二处真值（`tests/test_api_agent.py` 那条按 AST 数档位字面串的锚）。
            chain=turn.mode,
        ),
        media_type=SSE_MEDIA_TYPE,
        headers=SSE_RESPONSE_HEADERS,
    )


def _await_head(relay: DeltaRelay) -> RelayHead:
    """同步等首帧的原料。**这是全仓唯一一处「响应已经开始之前还可以改状态码」的窗口**。

    `take()` 不带 timeout：这里没有入口级 deadline（与 `DeltaRelay.take` 记的是同一笔欠账，
    要加得先给 `run_call` 装总预算），所以「端点压着不放」的上界是上游自己的超时。
    """
    event = relay.take()
    if isinstance(event, RelayFailure):
        # 原样上抛，不翻译：状态码与 code 由 `register_error_handlers` 按异常本体定，
        # 在这里折成 `internal_error` 就把一次 404 说成了 500
        raise event.error
    if not isinstance(event, RelayHead):
        # 只有「线程在写两行之前就投终局」才会走到这里，那是我方的顺序 bug（规矩 21）
        msg = "问答线程在首帧之前投了别的东西"
        raise RuntimeError(msg)
    return event


def _frames(
    relay: DeltaRelay, head: RelayHead, *, model: str, acl_version: int, chain: str
) -> Iterator[str]:
    """把通道里的事件渲染成帧。**除了 `finally` 那句 `stop()`，这里不做任何业务判断。**

    `finally` 在客户端断开时由 starlette 关生成器触发（`GeneratorExit`），它**只**封口：
    不 join、不取消、不回滚——账由线程落，理由见模块 docstring 第三节。

    一次 `RelayFailure` 或 `RelayDone` 之后立刻 `return`，于是「终帧之后还有 delta」
    在结构上不成立（封口之后线程再投也进不来）。
    """
    try:
        yield meta_frame(
            session_id=head.session_id,
            message_id=head.message_id,
            model=model,
            acl_version=acl_version,
            chain=chain,
        )
        while True:
            event = relay.take()
            if event is None:  # 只有带 timeout 的 take 会回 None，本端点不带
                continue
            if isinstance(event, RelayDelta):
                yield delta_frame(event.text)
            elif isinstance(event, RelayDone):
                yield done_frame(outcome=event.outcome, role=event.role, ordinal=event.ordinal)
                return
            elif isinstance(event, RelayFailure):
                yield error_frame(event.error)
                return
            else:
                # 第二次 `RelayHead`：两行落了两次，账已经不可信了，续着流装没事更糟
                msg = "问答线程投了第二个首帧"
                raise RuntimeError(msg)
    finally:
        relay.stop()


def _run_turn(turn: _Turn) -> None:
    """答案线程的正文：**一个事务、一个提交点、一条失败出口**。

    顺序是承重的，三处各挡一件事：

    - `next_ordinal` 锁住父会话行**之后**才写两行 ⇒ `(session_id, ordinal)` 的唯一约束退化为
      兜底而不是第一道闸（`records.py` 口径 3）。代价写在同一处：那把锁横跨整段生成。
    - `RelayHead` 排在 `answer()` **之前**：`meta` 帧必须早于任何正文，否则断流的客户端
      拿到一串没主的 delta。
    - `commit()` 排在 `RelayDone` **之前**：反过来就是「客户端查一条还没提交的会话」。
    - 历史读排在 `next_ordinal` **之后**：反过来是在真 InnoDB 上给自己挖一条唯一约束撞号的路
      （一致读视图会在拿锁之前建立，`FOR UPDATE` 挡不住它读到旧快照）。

    索引客户端在本线程里开（`borrowed_index_client`）——HTTP 依赖那一份早就关掉了。
    """
    session = turn.factory()
    try:
        bind_request_context(turn.request_id)
        with borrowed_index_client(turn.index_injected, turn.settings) as index:
            _settle_turn(turn, session, index)
    except BaseException as exc:  # 线程里没有任何人接得住，转成事件是这条链唯一出口
        session.rollback()
        # 两条日志的关系：首帧之前失败时，端点也会把那一个异常交给 handler 记一次
        # （`app_error`）。这里这一条说的是「线程侧已经知道这次问答废了」，受众不同，不合并。
        # 只记类型名：异常文本可能带 SQL 与用户正文（`failure_reads` 同一判据）。
        logger.warning("chat_turn_failed", error_type=type(exc).__name__)
        turn.relay.offer(RelayFailure(exc))
    finally:
        clear_request_context()
        session.close()


def _settle_turn(turn: _Turn, session: Session, index: object) -> None:
    """会话行 → 取号 → 问题行 → 首帧 → 生成（两条链之一）→ 答案行 → 归因行 → 提交 → 终帧。

    「归因行」是 2026-12-23 任务 3 加的第七步，而它**不新增提交点**——它挤进答案行之后、
    那一次既有 commit 之前。这不是省事：路线图上那句「不许新增事务提交点」是判定，
    `tests/test_app.py` 的配额表因此一字未动，而「新表就得新开一次提交」是它要挡的推理。

    `turn.request_id` 递给**两处**落库（问题行与答案行，0009 同批），而它同样零新提交点——
    它只是既有那两条 INSERT 多带一列。为什么不只盖答案行：归因读端**不判 `role`**
    （`services/qanswer/traces.py` 口径 6），只有答案行带值会让问题行那枚 `NULL` 同时说
    「这是问题行」与「这行没有 id」。钉它的是
    `tests/test_qa_trace_persistence.py::test_the_http_wiring_passes_the_turns_request_id_to_both_writers`
    （按 AST 数关键字参，不数文本——本函数上面那段话里就有 `commit` 二字）。

    中间那一格的名字**在 2026-12-21 换回来**：原是「历史 → 生成」，任务 2 之前那一段时间里
    历史只属于固定管线那一条，于是改名成「生成（两条链之一）」以免读成两条都吃历史；
    现在两条都吃，而**读历史这一句在两个分支里各写一次**（不在本函数里——它需要 `session_id`
    与 `ordinal`，而这两格是 `_generate` 往下递的坐标）。所以次序里仍不该出现「历史」这一格：
    它在分叉的**内侧**，不在共用的这一段上。
    前后七步两条链共用，一格都没有分叉——这正是 `_COMMIT_QUOTA` 给本文件的配额仍是 1 的原因。
    """
    session_id = (
        turn.session_id
        if turn.session_id is not None
        else open_qa_session(
            session,
            tenant_id=turn.tenant_id,
            owner_id=turn.owner_id,
            profile_id=turn.profile.profile_id,
            kb_ids=turn.kb_ids,
            title_seed=turn.question,
        )
    )
    ordinal = next_ordinal(session, tenant_id=turn.tenant_id, session_id=session_id)
    question_id = record_question(
        session,
        tenant_id=turn.tenant_id,
        session_id=session_id,
        ordinal=ordinal,
        content=turn.question,
        request_id=turn.request_id,
    )
    turn.relay.offer(RelayHead(session_id=session_id, message_id=question_id))

    outcome = _generate(turn, session, index, session_id=session_id, ordinal=ordinal)

    answer_ordinal = ordinal + 1
    answer_id = record_answer(
        session,
        tenant_id=turn.tenant_id,
        session_id=session_id,
        ordinal=answer_ordinal,
        outcome=outcome,
        request_id=turn.request_id,
    )
    # 归因行挂在**这一次已有的提交**上，不开第二个提交点（硬规矩 5 的配额按数量钉，
    # 判据 `tests/test_app.py::_COMMIT_QUOTA` 那三张表一字未动）。同提交 ⇒ 答案与榜同生同死；
    # 分开提交会造出「答案在而榜不在」，而那一格在行上与「这条本来就没榜」（agent 档）逐字同形，
    # 于是「落库失败」会被读成「没有榜可出示」（`services/qanswer/traces.py` 口径 2）。
    # 排在 commit 之前是必然的：`qa_retrieval_trace.message_id` 是答案行的外键。
    record_retrieval_trace(
        session,
        tenant_id=turn.tenant_id,
        message_id=answer_id,
        outcome=outcome,
    )
    session.commit()
    turn.relay.offer(RelayDone(outcome=outcome, role=_ANSWER_ROLE, ordinal=answer_ordinal))


def _generate(
    turn: _Turn, session: Session, index: object, *, session_id: int, ordinal: int
) -> AnswerOutcome:
    """两条链的唯一分派点。两边都交回一个 `AnswerOutcome`，所以后面六步不用知道走的是哪条。

    抽成一格而不是在 `_settle_turn` 里 if/else，是为了让「分叉只有生成这一段」在源码上只剩一种读法。

    分派按 `turn.mode`，**不按 `turn.agent` 在不在**：后者会让一次装配错误（说 agent 而没带零件）
    静默退化成「固定管线答了一遍」，而本轮交付的恰恰是两条链的对比读数——那种退化的症状是
    「agent 档的引用数与固定管线一模一样」，看起来像一条读数，实际是一条假读数。
    """
    if turn.mode == CHAT_MODE_AGENT:
        if turn.agent is None:
            # 端点体里两格成对写，所以这里不可达；不可达不等于可以写成静默兜底（规矩 21）。
            msg = "mode 是 agent 而装配件缺席"
            raise RuntimeError(msg)
        return _run_agent(turn, turn.agent, session, index, session_id=session_id, ordinal=ordinal)
    return _run_fixed(turn, session, index, session_id=session_id, ordinal=ordinal)


def _run_fixed(
    turn: _Turn, session: Session, index: object, *, session_id: int, ordinal: int
) -> AnswerOutcome:
    """P4 那条固定管线。本函数与格 3 之前**逐字相同**，只是搬了位置。"""
    # 历史读**必须排在 `next_ordinal` 之后**（`rules/generation.md` 步 V 那句「锁是正确性来源」的
    # 未写出前提：本事务在拿锁之前不得已经建立一致读视图）。把这一发挪到取号之前不会在替身级变红，
    # 只会在真 MySQL 上让同一会话的并发问答撞 `uq_qa_message_session_ordinal`。
    # 也排在 `RelayHead` 之后：多一条 SELECT 不该进首字节延迟。
    # `before_ordinal=ordinal` 是「不含本轮那一问」的谓词——`record_question` 已经把它落进事务了。
    history = recent_turns(
        session,
        tenant_id=turn.tenant_id,
        session_id=session_id,
        before_ordinal=ordinal,
    )

    return run_answer(
        turn.question,
        session=session,
        index=index,
        embedder=turn.embedder,
        chat=turn.chat,
        profile=turn.profile,
        history=history,
        principal_view=turn.principal_view,
        tenant_id=turn.tenant_id,
        config=RetrievalConfig.from_settings(turn.settings),
        # 两个旋钮各自独立传同一个值对象：读侧只有一条重试预算（`llm/wiring.py` 那条硬编码为 1
        # 的口径），而**参数是两个**这件事本身是承重的——合成一个，「把 embedding 的重试调小」
        # 会顺手改掉生成的重试（`answer.py` 口径 4）。
        retry=read_retry_policy_from_settings(turn.settings),
        embed_retry=read_retry_policy_from_settings(turn.settings),
        timeout=timeout_policy_from_settings(turn.settings),
        reranker=turn.reranker,
        kb_ids=turn.kb_ids,
        on_delta=_delta_sink(turn.relay),
        **turn.sinks.as_kwargs(),
    )


def _run_agent(
    turn: _Turn,
    agent: _AgentTurn,
    session: Session,
    index: object,
    *,
    session_id: int,
    ordinal: int,
) -> AnswerOutcome:
    """Agentic 那张图：装配（`assembly.build_agent_nodes`）→ 建图 → 跑 → 取它交回的那一个答案。

    **两条链在「历史」与「流式」两格上从此同形**（2026-12-21 任务 2，此前那两格是 agent 侧的
    既有差异，两处都由 `tests/test_api_agent.py` 钉成断言——断言从那天起翻了向）：

    - **历史读在这里，不在图里**：取数仍走 `services/qanswer/records.py:recent_turns`——
      **不给 agent 侧造第二个历史真值源**。坐标由分派点按关键字递进来（`session_id` / `ordinal`），
      于是 `AgentRunner.run(question)` 的签名不必动（住 runner 的是问句，住装配点的是上下文）。
      次序前提与 `_run_fixed` 那一段逐字相同：必须排在 `next_ordinal` 与 `RelayHead` 之后。
    - **delta 走同一枚 `_delta_sink`**：把 relay 投出去的唯一缝还是那一处，只是 agent 档现在也
      递它。它接的是**生成那一跳**（`complete()` 里的 `on_delta`），**不是决策那一跳**——
      模型自述的中间文本不是正文，把它外吐会让客户端先看到一段后来被引用装配推翻的话
      （口径在 `services/agent/nodes.py` 的 `on_delta` 字段注释）。

    `retry` 只有一枚（固定管线那两枚 `retry` / `embed_retry` 在这里合成一枚）：`assembly` 的
    docstring 明写「`retry` 一条给两链，并同样给检索工具」，理由是一次问答里工具内的 RPC 与图内的
    RPC 面对同一个上游。两个旋钮在这里退化成一个，是装配点的裁决，本函数只是照它传。

    **但 `retry` 与 `tool_retry` 是两枚，且必须来自不同的调用式。** 前者是读侧
    （`read_retry_policy_from_settings`，`max_attempts` 硬编码 1），后者是写侧
    （`retry_policy_from_settings`，`LLM_MAX_ATTEMPTS` 默认 3）。读侧那句「1 次」的理由是
    「没有入口级 deadline，多打一次就把交互式检索从 60s 拖到 180s」——而工具那一跳**有**
    deadline（`tool_attempt.AttemptBudget.deadline_of`），所以那条理由在这里不成立，
    拿同一枚去填两格就是让「工具级重试」这件事在形状上存在、在次数上永远是 1。
    钉它的是 `tests/test_api_agent.py` 里那发按 AST 比调用式的锚。

    **审计行不在这里写**：`nodes.py` 在批边界调 `ledger.record_tool_traces`（只 flush），
    于是它随 `_settle_turn` 那次 `session.commit()` 一起提交，随 `_run_turn` 的
    `except BaseException: session.rollback()` 一起回滚。决定是「随答案同批」，
    理由与代价写在模块 docstring 第五节第二条。
    """
    # 与 `_run_fixed` 同一枚读端、同一组坐标、同一条次序前提（排在取号与首帧之后）。
    history = recent_turns(
        session,
        tenant_id=turn.tenant_id,
        session_id=session_id,
        before_ordinal=ordinal,
    )
    # MCP 的作用域罩到图跑完而不是只罩到装配那一行：`mcp.tools` 里那几枚工具的 `call` 会回到
    # 本块持有的会话上，块一退就是「工具还在注册表里而它背后的子进程已经拆了」——那种现场
    # 交回的是 `tool_unavailable`，把一次我方作用域错误说成一次远端故障（规矩 10）。
    # 零声明时 `mcp_turn` 整跳短路（不建会话、不摸文件系统、不写账），默认部署不受影响。
    with mcp_turn(
        agent.mcp_servers,
        allowed=agent_mcp_allowed_tools_from_settings(turn.settings),
        max_chars=agent.tool_result_max_chars,
        ledger=agent.mcp_ledger,
    ) as mcp:
        nodes = build_agent_nodes(
            session=session,
            tenant_id=turn.tenant_id,
            actor_user_id=turn.owner_id,
            principal_view=turn.principal_view,
            request_id=turn.request_id,
            index=index,
            embedder=turn.embedder,
            reranker=turn.reranker,
            config=RetrievalConfig.from_settings(turn.settings),
            profile=turn.profile,
            chat=turn.chat,
            history=history,
            decision_client=agent.decision_client,
            retry=read_retry_policy_from_settings(turn.settings),
            tool_retry=retry_policy_from_settings(turn.settings),
            timeout=timeout_policy_from_settings(turn.settings),
            max_tool_calls=agent.max_tool_calls,
            tool_result_max_chars=agent.tool_result_max_chars,
            facts_max_chars=agent.facts_max_chars,
            budget_seconds=agent.budget_seconds,
            tool_timeout_seconds=agent.tool_timeout_seconds,
            breaker=agent.breaker,
            # 两枚都取自上面那个 `with` 的产出，不在这里现造（`assembly.py` 口径 6）：
            # 「接了却没从装配那一路取」是静默的，所以这两行的来源由
            # `tests/test_api_agent.py` 按调用式钉，不靠 review。
            mcp_tools=mcp.tools,
            mcp_codes=mcp.degraded_codes,
            on_call=turn.sinks.on_call,
            on_answer=turn.sinks.on_answer,
            on_trace=agent.on_trace,
            on_drop=turn.sinks.on_drop,
            on_embed=turn.sinks.on_embed,
            # `on_delta` 与上面五枚不是一族：那五格是**观测**（只落事件账，不影响响应），
            # 这一格是**对外正文通道**。它复用固定管线那同一个绑定，于是「发射点全仓一处」
            # 这句话在两条链上共享一个构造函数，而不是各写一份（`rules/generation.md` 口径）。
            on_delta=_delta_sink(turn.relay),
        )
        return build_runner(nodes).run(turn.question).answer


def _delta_sink(relay: DeltaRelay) -> Callable[[str], None]:
    """`on_delta` 的生产绑定：**只投不抛**。写成本地函数而不是 lambda，是为了让
    「这里没有任何 try/except」这件事在源码上可读（前提 4 的整个论证就挂在那一句上）。
    """

    def offer(text: str) -> None:
        relay.offer(RelayDelta(text))

    return offer


__all__ = ["CHAT_MODE_AGENT", "CHAT_MODE_FIXED", "ChatMode", "router"]
