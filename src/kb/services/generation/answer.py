"""问答编排的入口：检索 → 引用 → 装配 → 流式生成 → 结算成一个 `AnswerOutcome`。

本轮**不落库、不开 HTTP**（都属 P6）。这个函数存在的意义是把「哪些失败该变成拒答、
哪些必须上抛」一次性定下来——那张表一旦散落到各入口，第一个抄错的入口就会把基础设施
故障读成「知识库里没有答案」。

**定案 2 之后本文件只剩「装配之前」那半张表。** `build_prompt` 之后的那一段（预算拒答、
生成、按 `Action` 分派、交接后看有无正文、越界角标）搬进了 `complete.py`，与 agent 的收尾
节点共用一份。于是这里的口径分成两组，别再合并：

- 留在本文件的两条（`no_relevant_sources` / `all_citations_dropped`）只有**检索结果**能判，
  agent 侧走的是另一条装配路径，看不到它们；
- 搬走的那三条（`FAIL_FAST` 上抛、交接后看有无正文、越界角标）现在是两个入口共用的判据，
  这也是「只搬不抄」的全部理由——两张表在「交接后到底有没有正文」这一支上迟早漂移。

五条会静默出错的口径：

1. **`RetrievalUnavailableError` 上抛，不折成拒答。** 双路召回全挂是 502；折成
   `no_relevant_sources` 就是把故障伪装成内容缺失，而这正是 `pipeline.py` 花力气避免的
   形状。同理 `all_citations_dropped` 与 `no_relevant_sources` 的处置人不同（前者查
   权限/索引，后者查知识库内容），两条码必须分着发。
2. **交接前的 `ModelCallError` 只有一个分支可以变成拒答**：`Action.REFUSE_WITH_SOURCES`。
   判据已随分派表搬进 `complete.py`（那里第 2 条，原文未改）——留一份在两个入口各自重述，
   「把 FAIL_FAST 吞成 200 的拒答」只需要有人在新入口抄错一次。
3. **交接后的失败不看异常类型，看有没有正文。** 同上，判据在 `complete.py` 第 3 条。
4. **两个 `RetryPolicy` 是分开的**：`retry` 管生成链，`embed_retry` 管查询向量。
   合成一个，「把 embedding 的重试次数调小」就会顺手把生成的重试也改了——而这两个数
   回答的是不同的问题（一跳 RPC 的抖动 vs 整段答案的等待上界）。
5. **`profile` 必须显式传给检索入口。** `ask.py` 写明生产读路径漏传**不报错**，表现是某个
   库把最终条数调成 3 而线上仍交 5 条。本函数把它做成必填参数，不给「忘记传」这个形状
   存在的机会。

`degraded_codes` 今天**没有对应的列**（本轮零迁移）：它进响应 meta 与日志，
`is_degraded` 才是落库的那一列。这是已认的有损项，见 CLAUDE.md。
"""

from __future__ import annotations

import random
import time
from typing import TYPE_CHECKING

from kb.llm.call import CallChain
from kb.llm.policy import model_chain
from kb.services.retrieval.ask import retrieve_by_text
from kb.services.retrieval.citations import load_citations

from .complete import complete, settle
from .outcome import RefusalReason
from .prompt import refusal_text

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from sqlalchemy.orm import Session

    from kb.domain.model_profile import ModelProfile
    from kb.llm.breaker import CircuitBreaker
    from kb.llm.chat import ChatClient
    from kb.llm.embeddings import Embedder
    from kb.llm.policy import RetryPolicy, TimeoutPolicy
    from kb.services.generation.outcome import AnswerOutcome
    from kb.services.retrieval.config import RetrievalConfig
    from kb.services.retrieval.principals import PrincipalView
    from kb.services.retrieval.rerank import Reranker


def answer(
    question: str,
    *,
    session: Session,
    index: object,
    embedder: Embedder,
    chat: ChatClient,
    profile: ModelProfile,
    principal_view: PrincipalView,
    tenant_id: int,
    config: RetrievalConfig,
    retry: RetryPolicy,
    embed_retry: RetryPolicy,
    timeout: TimeoutPolicy,
    reranker: Reranker | None = None,
    breaker: CircuitBreaker | None = None,
    kb_ids: Iterable[int] = (),
    exclude_document_ids: Iterable[int] = (),
    clock: Callable[[], float] = time.monotonic,
    sleeper: Callable[[float], None] = time.sleep,
    rng: Callable[[], float] = random.random,
) -> AnswerOutcome:
    """一个问题 → 一条可直接落 `qa_message` 的答案账目。

    顺序是硬的：**检索 → 引用 → 装配 → 生成**。装配排在引用回查之后是必然的（它吃的就是
    回查产出的 `Citation`），而两者都排在生成之前，兑现的是「触网前能算出来的错不烧一次
    模型调用」——`SHRINK_CONTEXT` 在 `prompt.py` 执行，不是在那里（见它的模块 docstring）。

    本函数**只 flush 不 commit**，也不新建 `QaMessage`：落库与提交仍归调用方的 unit of work
    （与 `workers/runner.py` 同一口径，一处一个事务）。
    """
    started = clock()
    chain = CallChain(model_chain(profile))
    requested = chain.models[0]
    codes: list[str] = []

    def local_settle(
        content: str,
        *,
        refusal: RefusalReason,
    ) -> AnswerOutcome:
        """装配前那两条拒答的出口。码快照与延迟算法仍只在 `complete.settle` 定一次。"""
        return settle(
            content,
            requested=requested,
            started_at=started,
            clock=clock,
            refusal=refusal,
            codes=codes,
        )

    result = retrieve_by_text(
        index,
        embedder=embedder,
        retry=embed_retry,
        text=question,
        tenant_id=tenant_id,
        principal_view=principal_view,
        config=config,
        profile=profile,
        reranker=reranker,
        kb_ids=kb_ids,
        exclude_document_ids=exclude_document_ids,
        breaker=breaker,
        sleeper=sleeper,
        rng=rng,
    )
    # 检索层的降级码按原值透传（本层不重新编码一遍，见 `GenerationCode` 的 docstring）
    codes.extend(reason.value for reason in result.degraded)
    if not result.chunks:
        return local_settle(
            refusal_text(RefusalReason.NO_RELEVANT_SOURCES),
            refusal=RefusalReason.NO_RELEVANT_SOURCES,
        )

    loaded = load_citations(
        session,
        tenant_id=tenant_id,
        chunks=result.chunks,
        visibility=result.visibility,
    )
    if not loaded.citations:
        # 召回非空而引用全被摘掉：处置人是权限/索引，不是知识库内容，所以码不能与前一条合并
        return local_settle(
            refusal_text(RefusalReason.ALL_CITATIONS_DROPPED),
            refusal=RefusalReason.ALL_CITATIONS_DROPPED,
        )

    # 检索透传的码进 `prefilled_codes`：`complete` 在入口处拷一份，之后只往它自己那份里追加，
    # 于是「上游证据」排在「本层算出的码」之前，而本函数不必再持有那个 list
    return complete(
        question,
        loaded.citations,
        chat=chat,
        chain=chain,
        budget=profile.chat_token_budget,
        retry=retry,
        timeout=timeout,
        started_at=started,
        prefilled_codes=codes,
        breaker=breaker,
        clock=clock,
        sleeper=sleeper,
        rng=rng,
    )


__all__ = ["answer"]
