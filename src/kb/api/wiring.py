r"""HTTP 侧的运行时装配：索引客户端、embedding / 重排 / 生成与工具决策客户端、档位解析。

与 `llm/wiring.py` 分两个文件，不是「大小写之分」而是**方向不同**：那边把 `Settings` 翻成值对象
（`RetryPolicy` / `EmbeddingSpec` / `ChatSpec`），进程里任何位置都能调；这边把 `Settings` 翻成
**请求期客户端**，因此要 `Request` 与 `app.state`。合并的下场是 worker 为了拿一条 `RetryPolicy`
而 import 到 FastAPI，而 `workers/` 那条「不得 import Settings」的 AST 门禁管不住「间接 import
了整个 HTTP 栈」。

四个注入缝的读法与 `api/storage.py` 逐字同构——**`None` 是「用真默认实现」，不是「关掉这一项」**
（`chat` 那一格从 Agentic 通路起有**两个消费者**：生成通路取它的 `stream`，工具决策步取它的
`invoke`。同一个 `BailianChatClient` 天然满足两个协议，所以那是**一格两读**而不是第五格）：

1. **不在装配期开**。`create_app()` 期间构造客户端意味着每次装配都要按 `Settings` 建连接，而
   测试用的 `Settings(_env_file=None)` 凭据恒为空，`BailianEmbedder` / `BailianReranker` 的
   `__init__` 在空 key 上是**构造期**抛 `RuntimeError`——于是「装配一个应用」变成一件必须先配好
   百炼才能做的事，`make test` 全红（`tests/test_health.py` 与 `tests/test_app.py` 各钉一条）。
2. **不挂 `app.state` 常驻**。Session 不挂（`core/db_sync.py` 第 3 条），索引客户端与重排客户端
   也不挂：挂上之后「换凭据要重启」从运维事实变成代码事实，而索引那条的 `close()` 就没有调用点。
3. **注入了就不关**。替身没有池可清；更硬的理由是「谁开的谁关」（`main.py:lifespan` 里对
   `db_engine` 同一句话）。关掉注入方递进来的客户端，等于在用例之间拆别人的连接。

**缺凭据不翻译成业务码**：`settings.require_dashscope_key()` 在没配 `DASHSCOPE_API_KEY` 时抛
`RuntimeError`，经 `register_error_handlers` 落成 500 `internal_error`（原文只进日志）。这看着
不友好，但它与 `api/storage.py` 里 `ObjectStoreConfig` 空凭据抛裸 `ValueError` 是同一个形状：
「部署没配好」不是一个客户端能分支的条件，给它一个专属码会让看板把它归进业务失败率，
而正确处置永远是「去配 .env，然后重启」。规矩 21 那句「`ValueError` 不是 API 面」同样适用于它。

`resolve_profile` 住在这里而不在 `services/`：它要读 `knowledge_base.profile_id`，而
`services/retrieval/ask.py` 刻意不收 `Session`（那层的 `profile` 是调用方**已经解析好**的值对象）。
把解析放进 `ask.py` 等于给检索入口开一条通往 ORM 的路，而「档位怎么来」是部署期的事，不是算法口径。
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.config import Settings
from ..db.models.content import KnowledgeBase, ModelProfileRecord
from ..domain.model_profile import ModelProfile
from ..llm.chat import BailianChatClient, ChatClient
from ..llm.embeddings import BailianEmbedder, Embedder
from ..llm.rerank import BailianReranker
from ..llm.toolcall import ToolDecisionClient
from ..llm.wiring import (
    chat_spec_from_profile,
    decision_chat_spec_from_profile,
    default_profile_from_settings,
    embedding_spec_from_settings,
    read_retry_policy_from_settings,
    rerank_base_url_from_settings,
    rerank_spec_from_profile,
    timeout_policy_from_settings,
)
from ..services.retrieval.rerank import Reranker
from ..vectorstore.client import open_client

__all__ = [
    "EmbedderDep",
    "IndexClientDep",
    "borrowed_index_client",
    "get_embedder",
    "get_index_client",
    "make_chat",
    "make_decision_client",
    "make_reranker",
    "resolve_profile",
]


@contextmanager
def borrowed_index_client(injected: object | None, settings: Settings) -> Iterator[object]:
    """索引客户端「开与关」的**唯一**构造点。

    为什么要有这一层，而不是让 `get_index_client` 自己 `yield` 完事：问答端点的流在 HTTP 依赖
    teardown **之后**才开始跑（Starlette 0.106 起，带 yield 的依赖在响应体消费前就退出），
    所以那个线程必须自己开一个客户端、自己关。两处各写一遍 `open_client` + `finally close`
    就会漂成「依赖那条关了、线程那条没关」——症状是 grpc 通道数随问答量单调增长，
    而它不在任何响应里可见。现在 `get_index_client` 只是它的一层薄适配器。

    与 `api/storage.py` 同一读法：**注入的替身不关**（谁开的谁关）。
    """
    if injected is not None:
        yield injected
        return

    client = open_client(settings)
    try:
        yield client
    finally:
        client.close()


def get_index_client(request: Request) -> Iterator[object]:
    """每请求一个索引客户端，正常返回与抛异常都关。

    开与关的口径在上面那一层，这里只负责把 `app.state` 里的两格递进去（用例读的是本函数，
    真值住在 `borrowed_index_client`）。检索失败（502 `retrieval_unavailable`）正是「索引坏了」
    的形态，`close()` 不在 `finally` 里就会在请求量上漏一条 grpc 通道。

    `api/health.py:probe_index` 已经证明这条路可行，但它多一条**为什么现在要改**的话：探针是
    每秒一次的一次性 `has_collection`，现开现关的代价可以忽略；检索要发两跳 `search`
    （dense + sparse）还要重排，连接复用的收益开始可测。这一轮仍按现开现关走，长持客户端
    留给「后台看板 / 批量重建」那一轮——那时才有真摊销，而且那一轮会连带要回答
    「换凭据怎么办」这个今天不存在的问题。
    """
    with borrowed_index_client(
        request.app.state.index_client, request.app.state.settings
    ) as client:
        yield client


IndexClientDep = Annotated[object, Depends(get_index_client)]


def get_embedder(request: Request) -> Embedder:
    """每请求构造一个 embedder。**没有对应的关闭动作**，所以它不是生成器依赖。

    `BailianEmbedder` 内部是 `OpenAIEmbeddings`（langchain 持一个 httpx 客户端），构造本身
    不建连接，第一跳才发——与 `BailianChatClient` 的 docstring 记的是同一件事。它没有 `close`
    这个公开成员，也就没有 `close_client` 那样的显式调用点；给它加一个会把它拖出 `Embedder`
    协议（协议刻意只有 `spec` + `embed` 两格，多一格就是「每个调用方都得会关」）。

    单条查询 embedding 的 httpx 连接由 httpx 自己的连接池在垃圾回收时收。真到「每请求造一个
    客户端」变成瓶颈，改的是加缓存（先回去看 `ModelProfile.cache_key` 是否覆盖了全部影响请求
    形状的字段），不是给协议补 `close`。
    """
    injected: Embedder | None = request.app.state.embedder
    if injected is not None:
        return injected

    settings: Settings = request.app.state.settings
    return BailianEmbedder(
        api_key=settings.require_dashscope_key(),
        base_url=settings.dashscope_base_url,
        spec=embedding_spec_from_settings(settings),
    )


EmbedderDep = Annotated[Embedder, Depends(get_embedder)]


def make_reranker(request: Request, profile: ModelProfile) -> Reranker:
    """按**这个请求解析出来的档位**造重排器。它是函数不是依赖：档位每请求才算得出来。

    `get_reranker(request)` 做成 FastAPI 依赖的话，档位要么在依赖里重新解析一遍（两处读
    `knowledge_base.profile_id`，分叉的方向是「两个库同一份配置但排序条数不同」），要么由依赖图
    反向传递（`resolve_profile` 变成 `Depends`，端点就得在两个依赖之间排先后）。两种都比
    「端点拿到档位后调一次这个函数」贵，而后者只多一行。

    `base_url` 走 `rerank_base_url_from_settings` 而不是 `settings.dashscope_base_url`：后者是
    OpenAI 兼容端点，重排要的是原生 `/api/v1`。拿错不报错——请求照发、回 404、一次
    `RERANK_FAILED` 降级，答案照出只是排序变差，没人会去查配置（那条口径住在
    `llm/wiring.py`，这里只是不重复它）。

    重试走读侧那条 `read_retry_policy_from_settings`（单次尝试）而**不是**
    `rerank_retry_policy_from_settings`（默认 2 跳）：重排在读路径是可选修饰，失败退回融合序，
    多烧一跳是把用户的答案往后推 8 秒。写侧（入库重排）没有人在等，那条 2 跳仍是对的。
    """
    injected: Reranker | None = request.app.state.reranker
    if injected is not None:
        return injected

    settings: Settings = request.app.state.settings
    return BailianReranker(
        api_key=settings.require_dashscope_key(),
        base_url=rerank_base_url_from_settings(settings),
        spec=rerank_spec_from_profile(profile, settings),
        retry=read_retry_policy_from_settings(settings),
    )


def make_chat(request: Request, profile: ModelProfile) -> ChatClient:
    """按**这个请求解析出来的档位**造生成客户端。它同样不是依赖，理由与 `make_reranker` 一致。

    与那一条不同的一点，也是这里唯一会写错的地方：**没有对应的关闭动作**，所以它可以安全地
    在端点体内造好、递给 answer 线程。`BailianChatClient` 没有 `close` 这个公开成员
    （`llm/chat.py` 每次调用现构一个 `ChatOpenAI`，构造本身不建连接，第一跳才发），因此不存在
    「线程用完要不要关」这个问题——而索引客户端有（见 `borrowed_index_client`）。把两者当成
    同一族、给 chat 也套一层 `try/finally close`，就会撞上 AttributeError，且只在真跑生成时炸。

    `policy` 走 `timeout_policy_from_settings` 而不是档位：`chat_spec_from_profile` 刻意不含
    超时（运维调的是集群负载，管理员调的是答案质量，两条线不该在同一个对象里交叉），而**它也不含
    model**——链上是哪几个模型由 `CallChain` 说，在 `services/generation/answer.py` 里由
    `model_chain(profile)` 拼。这里塞一个模型名进去就是两个真值来源。

    缺凭据不翻译成业务码：`require_dashscope_key()` 抛裸 `RuntimeError` → 500，口径写在模块
    docstring 末段。它发生在**开流之前**，问答端点因此仍走统一信封而不是 `error` 帧（前提见
    `api/chat.py` 的「首字前失败不进帧」）。
    """
    injected: ChatClient | None = request.app.state.chat
    if injected is not None:
        return injected

    settings: Settings = request.app.state.settings
    return BailianChatClient(
        api_key=settings.require_dashscope_key(),
        base_url=settings.dashscope_base_url,
        spec=chat_spec_from_profile(profile),
        policy=timeout_policy_from_settings(settings),
    )


def make_decision_client(request: Request, profile: ModelProfile) -> ToolDecisionClient:
    """按**这个请求解析出来的档位**造工具决策客户端。与 `make_chat` 同族，也不同族。

    两件事只有在这一格成立，写歪的形状都不是报错：

    1. **`spec` 只许走 `decision_chat_spec_from_profile`**（恒 `enable_thinking=False`）。跟随档位
       的话，症状是「决策步整条路 400」→ `BAD_REQUEST → FAIL_FAST` → 每次问答 502，而排查的人
       会先去翻图装配而不是翻档位。推理与「探针证明可行时改的是那一行、不是往 `ModelProfile`
       里加 agent 专用字段」的口径在 `llm/wiring.py`，这里只保证这一格不绕过它——装配点自拼
       `ChatSpec` 就是第二个真值来源。
    2. **它复用 `app.state.chat`，`create_app` 因此没有第九格**。理由不是省事而是那个类天然满足
       两个协议：`BailianChatClient` 同时有 `stream`（`ChatClient`）与 `invoke`
       （`ToolDecisionClient`），而 `llm/toolcall.py` 的协议 docstring 明写「图与节点的替身实现
       这一个即可」。**连带一条注入方的义务**：占住这一格的替身**必须自己有
       `invoke`**——只实现 `stream` 的 `ChatStub` 喂给 Agentic 通路，红法是请求期
       `AttributeError` → 500 `internal_error`，而不是「这个缝没接对」。合体的替身是
       `tests/stubs.py:AgenticChatStub`，别为此加宽 `ChatStub`（那会让全部问答用例的替身悄悄
       长出一个没人声明的能力）。

    与 `make_chat` 相同的那一半不再复述：没有对应的关闭动作（`BailianChatClient` 无 `close`
    公开成员，构造不建连接），所以可以在请求体内现造、递给整张图；`policy` 同样走
    `timeout_policy_from_settings` 而非档位；缺凭据抛裸 `RuntimeError` → 500，不翻译成业务码。
    """
    injected: ToolDecisionClient | None = request.app.state.chat
    if injected is not None:
        return injected

    settings: Settings = request.app.state.settings
    return BailianChatClient(
        api_key=settings.require_dashscope_key(),
        base_url=settings.dashscope_base_url,
        spec=decision_chat_spec_from_profile(profile),
        policy=timeout_policy_from_settings(settings),
    )


def resolve_profile(
    session: Session, *, settings: Settings, tenant_id: int, kb_ids: Sequence[int]
) -> ModelProfile:
    """这批知识库该用哪个档位。`kb_ids` 为空即「不限库」，走 Settings 推导的默认档位。

    **结果必须显式传进 `retrieve_by_text(profile=...)`。** 那个入参漏传不报错
    （`services/retrieval/ask.py` 口径：P5 评测与压测按全局默认跑是特权），生产读路径漏传的表现
    是「某个库把最终条数调成 3，而线上仍交 5 条」——没有任何一处会说这件事。本函数存在的一半
    理由就是让端点有一个能拿到档位的地方，另一半是让「查不到档位」有一个确定的下场。

    三件会写错的事：

    - **带 `tenant_id` 谓词**。`knowledge_base.id` 是全库自增的，不带租户就等于「拿别人的
      `profile_id` 给自己定档位」，而档位会改最终条数与重排模型。索引侧的表达式挡不住这一跳：
      它挡的是**行**，这里读的是**配置**。
    - **多库不合并成「平均档位」，取最宽的那一个**，并把 `profile_id` 字典序当并列的破手。
      跨库检索今天只有一趟 RPC，一趟只能有一个 `rerank_top_n` 与一个重排模型。取最宽的理由是
      「宁可多召回几条、让客户端按 `top_k` 截」，而不是「哪个库先写就用哪个」（那会随请求里的
      `kb_ids` 顺序变，同一份请求发两次给两种排序，违反检索层的确定性口径）。
      **按库分别定序属后续轮**：那要每库一趟检索再归并，是另一个代价模型。
    - **档位行缺失回落到默认档位**（`profile_id` 指向的 `model_profile` 行不存在）。生产侧外键
      挡得住，但 SQLite 默认不强制外键，而「查不到就抛」会让一次库迁移的中间态变成整个检索
      面 500。回落是确定的、可观测的（响应里 `chunks` 条数会变），不是静默丢数据。

    **未收口**：`ModelProfileRecord.is_enabled` 今天不判。它的写者在档位管理端点上，那一轮还没做
    （全仓零写入点），所以「停用的档位仍生效」在生产上不可达。接上档位写端那天必须回来判，
    且要一并决定「停用了回落默认还是报 409」——那是产品决定，不该由检索端点顺手拍。

    只选 `profile_id` 一列而不是整个 `KnowledgeBase` 实体：那张表有 `status` 枚举列
    （`enum_column(KnowledgeBaseStatus)`），整实体加载是**两种坏法**（规矩 11）：SQLite
    在行加载期抛裸 `LookupError`，早于任何判定；MySQL 静默折成空串——两支都必须窄读。
    （CAST 口径同 `citations_rows.py`。）
    """
    if not kb_ids:
        return default_profile_from_settings(settings)

    bound = {
        str(profile_id)
        for profile_id in session.scalars(
            select(KnowledgeBase.profile_id).where(
                KnowledgeBase.tenant_id == tenant_id,
                KnowledgeBase.id.in_(tuple(int(kb_id) for kb_id in kb_ids)),
            )
        )
        if profile_id
    }
    if not bound:
        return default_profile_from_settings(settings)

    records = session.scalars(
        select(ModelProfileRecord).where(ModelProfileRecord.profile_id.in_(sorted(bound)))
    ).all()
    if not records:
        return default_profile_from_settings(settings)

    # 最宽优先，`profile_id` 字典序破并列：`min` 而不是 `max` 只为了让键的正负号读起来顺
    widest = min(records, key=lambda record: (-record.rerank_top_n, record.profile_id))
    return widest.to_domain()
