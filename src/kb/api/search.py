r"""`POST /v1/search`：混合检索的 HTTP 入口。

链路早就在（`services/retrieval`），缺的是装配点：`retrieve_by_text` 此前只有一个消费者
（`services/agent/tools/kb_search.py`，即机器人走的工具）。这一节把它接进 API 面，同时把三件
「只在装配点才知道」的事定下来：**档位从哪来、读侧的重试预算是几条、失败的形状落在哪个码上**。

三个不显然的口径。

**一、`top_k` 是端点侧截断，绝不塞进 `RetrievalConfig.rerank_top_n`。**
`retrieve_by_text` 的次序是「先套调用方的 config，**后** `applied_profile(profile)`」
（`ask.py` 里那句「套档位 → 对账 → 构造查询 → embed → retrieve」），而 `applied_profile`
只覆盖 `rerank_top_n` 一个字段。把 `top_k` 写进 config 的那一格，会被档位的同一个字段**静默顶掉**：
客户端说 3 条、档位说 5 条，响应给 5 条，且全程零报错。截断摆在重排之后也不改变排序质量——
重排看到的是融合全集（`pipeline.py` 的硬次序），先截再排才是把混合检索的收益作废。

**二、命中的正文与标题来自 MySQL，不来自索引。**
Milvus 那条记录里没有标题（集合字段只有 `dense / sparse / text / principals / chunk_id` 加若干
动态列），而 `visibility_expression` 也不含软删谓词——只读索引会给出一篇**已删除文档**的正文，
标题却查不到，那是「存在性预言机」在检索面上的翻版（同一族，见 `docs/progress.md` 的步 R）。
所以命中一律过 `load_citations`：它与生成层用的是**同一份判据**（八个撤销点），于是
「`/search` 召得回而 `/chat` 引不了」这种分叉在结构上不存在。代价是多四条批量 SQL，
而它们本来就在问答路径上跑着。

顺带一条必须写死的口径：**丢弃只报分布、不报 id**。`Dropped` 带着 `chunk_id` 与 `document_id`，
把它们放进响应就等于交付一个「问『这篇文档的第 12 块是不是被权限摘掉了』」的接口——被摘掉
这件事本身就泄露了那行的存在。响应里只有 `dropped: {原因: 条数}`。

**三、`visibility` 与 `principals` 不外发。**
前者是内部约束对象（租户、主体集、embedding 模型），后者是每条命中自带的主体串集合。
`_LEAKY_SUFFIXES` 那把闸只作用 `whoami`，但同一条判据在这里更硬：主体集是「谁能看这篇」的
答案，检索端点没有资格回答它（`whoami` 只给计数，理由写在它的 docstring 里）。

`def` 而不是 `async def`：与 `/readyz` 同一条理由——同步 driver（pymilvus、pymysql）与同步
模型客户端会在事件循环里阻塞，`def` 端点由 starlette 丢进线程池，阻塞的是工作线程而不是整个进程。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Annotated, Any

from fastapi import APIRouter, Body, Depends, Request
from pydantic import Field
from sqlalchemy.orm import Session

from ..core.config import Settings
from ..core.db_sync import get_session
from ..core.observability import EventName, sink_for
from ..db.models.common import BIGINT_SIGNED_MAX
from ..llm.wiring import read_retry_policy_from_settings
from ..services.agent.tools.kb_search import MAX_QUERY_CHARS
from ..services.retrieval.ask import retrieve_by_text
from ..services.retrieval.citations import load_citations
from ..services.retrieval.config import CANDIDATE_WIDTH, RetrievalConfig
from .identity import ActorDep
from .wiring import EmbedderDep, IndexClientDep, make_reranker, resolve_profile

if TYPE_CHECKING:
    from ..services.retrieval.citations import Citation, Dropped
    from ..services.retrieval.query import RetrievedChunk

router = APIRouter(tags=["search"])

#: 两个事件名的发射器。绑在模块级而不是每次请求现造：`sink_for` 把事件名钉进闭包（口径：
#: 「调用点写 `emit(EventName.ANSWER, dropped)` 类型完全合法、产出的是字段对不上号的垃圾」），
#: 闭包本身无状态。做成模块级名字还有一层用处——用例可以替换 `search._DROP_SINK`
#: 直接断「发了哪几条」，而不必去 parse 日志行。
#:
#: 这两格是 `CITATION_DROP` 与 `EMBED_BATCH` 在 HTTP 侧的第一次生产绑定。
#: `rules/generation.md` 末尾那笔「`DropReason` 分布既不到响应也不到日志」从这一行起销掉
#: （分布现在**两处都到**：响应里的 `dropped` 计数 + 逐条事件）。
_EMBED_SINK = sink_for(EventName.EMBED_BATCH)
_DROP_SINK = sink_for(EventName.CITATION_DROP)

#: 一条命中正文外发的字符数。**这是截断而不是筛选**：正文全文始终在 MySQL，问答端点的引用
#: 拿的是完整 `Citation.text`。取 240 的理由是「结果列表一格容得下三到四行中文」——
#: 分块侧的单块上限在索引舒适区那一档（约 12288 字符），五条全量外发就是一次 60K 字符的响应，
#: 而检索列表要的是「先判断这条是不是我要的」，不是读完它。
#:
#: 必须与 `snippet_truncated` 同时出现：规矩 10 说的是「截断不许静默」，用户看到一段没有句号
#: 的正文以为是全文，就会拿它去做判断。
SNIPPET_MAX_CHARS = 240

#: 请求体里的 id 列表元素类型。`strict=True` 是**承重**的，不是风格：
#: 实测（FastAPI 0.165 / pydantic v2 宽松模式）`list[int]` 会把 `[true]` 静默变成 `[1]`，
#: 于是 `ask.py:_positive_ids` 那道专门挡 bool 的闸**在 HTTP 边上根本来不及拦**——它拿到的是
#: 已经是 1 的 int。不 strict 就等于给「一个布尔顶替一个库 id」留了一条通路。
#: 顺带挡掉 `"1"` 与 `1.0`：JSON 体里的形状错误该由客户端改，不该由我们猜。
#: 上界与 `api/documents.py:91` 同一个（`BIGINT_SIGNED_MAX`）：`kb_ids` 要进
#: `resolve_profile` 的 `IN` 谓词，超界的整数在 SQLite 是绑定期 `OverflowError`、在 MySQL 是
#: 列值越界，两者都是**我方** 500 而不是调用方的 422。
#:
#: 这一层用 `Field` 而端点签名的顶层用 `Body`，不是笔误：`Field` 只在**嵌套模型**的字段上生效，
#: 顶层标量标 `Field` 会被 FastAPI 推断成 query 参数（`?query=...`），于是同一个请求体字段
#: 在两个位置都能传，而 OpenAPI 只描述其中一处。列表**元素**是嵌套结构，所以那里是 `Field`。
_RequestId = Annotated[int, Field(gt=0, le=BIGINT_SIGNED_MAX, strict=True)]

#: `top_k` 缺省即档位的 `rerank_top_n`，上限即候选宽度（比它大的请求永远拿不满，放行它等于
#: 让客户端以为自己要多一点就多一些）。
#:
#: 可空写法必须是 `Annotated[int | None, Body(...)]` 而**不是** `Annotated[int, Body(...)] | None`。
#: 后者本机实测（FastAPI 0.165）是个坏形状：`top_k: 0` 不报 422 而是给 200 且值为 `None`——
#: 约束随联合类型一起失效了。症状恰好是这一族最怕的那一种：越界的请求被当成「没传」。
_TopK = Annotated[int | None, Body(ge=1, le=CANDIDATE_WIDTH)]


def _count_by_reason(dropped: Sequence[Dropped], sink: Callable[[Dropped], None]) -> dict[str, int]:
    """丢弃分布，同时逐条发 `citation_drop` 事件。

    两份投影不是两个真值来源：**账目对象只有一个**（`load_citations` 的产出），一份进响应、
    一份进日志。`kb_search.py` 早就是这个形状（逐条发，不等「全丢」那一支），因为它要的是
    「留了 7 条、悄悄摘了 1 条」这条预警，而只在零命中时才发就看不见它。
    """
    counts: dict[str, int] = {}
    for item in dropped:
        sink(item)
        key = item.reason.value
        counts[key] = counts.get(key, 0) + 1
    return counts


@router.post("/v1/search")
def search(
    request: Request,
    actor: ActorDep,
    index: IndexClientDep,
    embedder: EmbedderDep,
    session: Annotated[Session, Depends(get_session)],
    query: Annotated[str, Body(min_length=1, max_length=MAX_QUERY_CHARS)],
    kb_ids: Annotated[list[_RequestId] | None, Body()] = None,
    exclude_document_ids: Annotated[list[_RequestId] | None, Body()] = None,
    top_k: _TopK = None,
) -> dict[str, Any]:
    """一句话 → 若干条可引用的命中。身份只来自 `ActorDep`，请求体里**没有任何主体字段**。

    入参只有四个，且分界线是硬的：`kb_ids` 说的是「在哪些库里找」，`visibility` 说的是
    「这个人能看什么」——后者永远不由调用方携带。伪造一个主体集需要同时编出 `user_id` /
    `dept_ids` / `label_ids` 并过 `principals_for_user`，而端点手里只有一个已经算好的
    `PrincipalView`（`ask.py` 口径 4 把这件事写进了参数类型）。

    响应 `data`：`chunks`（命中列表）+ `RetrievalResult` 的四个计数 + `degraded`（降级码）
    + `dropped`（引用层的丢弃分布）。`len(chunks) <= top_k`，且可以更少——被引用层摘掉的不补。
    """
    settings: Settings = request.app.state.settings
    ids = tuple(kb_ids or ())

    # 档位排在任何 RPC 之前：它决定重排模型与最终条数，而 `retrieval_config_error`（500）这类
    # 「装配就错了」的判定必须早于烧掉一次 embedding（`ask.py` 的硬次序）。
    profile = resolve_profile(session, settings=settings, tenant_id=actor.tenant_id, kb_ids=ids)
    reranker = make_reranker(request, profile)
    limit = profile.rerank_top_n if top_k is None else top_k

    result = retrieve_by_text(
        index,
        embedder=embedder,
        retry=read_retry_policy_from_settings(settings),
        text=query,
        tenant_id=actor.tenant_id,
        principal_view=actor.principal_view,
        config=RetrievalConfig.from_settings(settings),
        profile=profile,
        reranker=reranker,
        kb_ids=ids,
        exclude_document_ids=tuple(exclude_document_ids or ()),
        on_report=_EMBED_SINK,
    )

    ordered = result.chunks[:limit]
    loaded = load_citations(
        session,
        tenant_id=actor.tenant_id,
        chunks=ordered,
        visibility=result.visibility,
    )
    # `load_citations` 的 kept 是输入的**子集**（按 chunk_id 去重后逐条判，不造新行），
    # 所以这里查表不会落空。它同时把输入序带到引用上（`Citation` 自己不带 `final_score`，
    # 分数只住在 `RetrievedChunk` 那一侧），因此必须按 `loaded.citations` 迭代而不是按 `ordered`。
    by_id = {chunk.chunk_id: chunk for chunk in ordered}
    hits = [_hit(citation, by_id[citation.chunk_id]) for citation in loaded.citations]

    return {
        "success": True,
        "data": {
            "chunks": hits,
            "dense_hits": result.dense_hits,
            "sparse_hits": result.sparse_hits,
            "fused_candidates": result.fused_candidates,
            "acl_dropped": result.acl_dropped,
            "degraded": [reason.value for reason in result.degraded],
            "dropped": _count_by_reason(loaded.dropped, _DROP_SINK),
        },
    }


def _hit(citation: Citation, source: RetrievedChunk) -> dict[str, Any]:
    """一条命中。`score` 取的是 `final_score`，且必须与 `source` 一起看。

    `RetrievedChunk` 没有 `score` 字段：`final_score` 在 `source="reranked"` 时是模型给的
    相关性分，在 `source="fused"` 时是 RRF 融合分——两个数不同量纲，只吐一个 `score` 会让
    调用方以为可以跨响应比大小。`source` 因此是**解释 `score` 的必需列**，不是装饰。

    引用层的展示列里 `heading` / `section_path` / `page_start` / `page_end` 不带出去：那一组
    服务的是「跳到原文那一处」（问答的角标与日后的文档阅读端点），检索列表用不上，
    而多一列就多一条要长期维持的对外契约。`text_sha256` 同理——它是引用回查的身份列，
    不是给调用方做缓存键的。
    """
    snippet = citation.text[:SNIPPET_MAX_CHARS]
    return {
        "chunk_id": citation.chunk_id,
        "document_id": citation.document_id,
        "version_id": citation.version_id,
        "ordinal": citation.ordinal,
        "kind": citation.kind,
        "title": citation.title,
        "score": source.final_score,
        "source": source.source.value,
        "snippet": snippet,
        "snippet_truncated": len(citation.text) > SNIPPET_MAX_CHARS,
    }
