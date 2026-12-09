"""问答编排的入口：检索 → 引用 → 装配 → 流式生成 → 结算成一个 `AnswerOutcome`。

本轮**不落库、不开 HTTP**（都属 P6）。这个函数存在的意义是把「哪些失败该变成拒答、
哪些必须上抛」一次性定下来——那张表一旦散落到各入口，第一个抄错的入口就会把基础设施
故障读成「知识库里没有答案」。

五条会静默出错的口径：

1. **`RetrievalUnavailableError` 上抛，不折成拒答。** 双路召回全挂是 502；折成
   `no_relevant_sources` 就是把故障伪装成内容缺失，而这正是 `pipeline.py` 花力气避免的
   形状。同理 `all_citations_dropped` 与 `no_relevant_sources` 的处置人不同（前者查
   权限/索引，后者查知识库内容），两条码必须分着发。
2. **交接前的 `ModelCallError` 只有一个分支可以变成拒答**：`Action.REFUSE_WITH_SOURCES`。
   `FAIL_FAST`（认证、参数、内容审查）原样上抛——把它们吞成一条 200 的拒答，运维就再也
   看不见「key 被吊销了」，而用户会反复重问一个永远不可能答上来的问题。
3. **交接后的失败不看异常类型，看有没有正文。** `chat.py` 的那个 catch 调完
   `settle_stream_failure` 就**原样上抛**（它自己从不产 `ModelCallError`），所以这里的
   `except Exception` 收到的就是上游的原始异常。有正文 → `stream_aborted`（交半截真答案）；
   一个字都没有 → 上抛 502，因为那不是「半截答案」，把它伪装成话术会让用户以为
   知识库故意不答。**判据是 `ModelCallError` 这个类型，不是 `waited_ms`**——后者
   （`call.py` 口径 3）虽是「交接前后」的账目证据，但异常类型才是不会漂移的那一个。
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
from dataclasses import dataclass
from typing import TYPE_CHECKING

from kb.core.errors import UpstreamError
from kb.llm.call import CallChain, CallReport, ModelCallError
from kb.llm.chat import TokenUsage, chunk_text, chunk_usage, stream_chat
from kb.llm.policy import Action, model_chain
from kb.services.retrieval.ask import retrieve_by_text
from kb.services.retrieval.citations import load_citations

from .outcome import AnswerCitation, AnswerOutcome, GenerationCode, RefusalReason
from .prompt import build_prompt, dangling_markers, refusal_text

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

    from sqlalchemy.orm import Session

    from kb.domain.model_profile import ModelProfile
    from kb.llm.breaker import CircuitBreaker
    from kb.llm.chat import ChatClient, ChatMessage
    from kb.llm.embeddings import Embedder
    from kb.llm.policy import RetryPolicy, TimeoutPolicy
    from kb.services.retrieval.config import RetrievalConfig
    from kb.services.retrieval.principals import PrincipalView
    from kb.services.retrieval.rerank import Reranker


class GenerationUnavailableError(UpstreamError):
    """交接之后立刻失败、一个字都没吐出来。

    与 `ModelCallError` 分开：后者是「重试环跑完了」，这一类是「环已经交出了流，流死了」。
    两者对用户都是 502，但 code 不同才能告警分派——前者看模型健康度，后者看网关与连接层。
    `detail` 只放类名，原始异常靠 `raise ... from` 留在链上；正文与用户问题都不进日志。
    """

    code = "generation_unavailable"


@dataclass(frozen=True)
class _Generated:
    """一次流式生成的原始产出，未经过「算不算拒答」的裁决。

    `aborted` 装的是上游的原始异常对象而不是「是否中断」的布尔值——上抛时要 `from` 它，
    丢掉它就把一次网关故障变成一条没有原因的 502。
    """

    content: str
    usage: TokenUsage
    model: str | None
    aborted: Exception | None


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
    模型调用」——`SHRINK_CONTEXT` 在这里执行，不是在那里（见 `prompt.py` 模块 docstring）。

    本函数**只 flush 不 commit**，也不新建 `QaMessage`：落库与提交属调用方的 unit of work
    （与 `workers/runner.py` 同一口径，一处一个事务）。
    """
    started = clock()
    chain = CallChain(model_chain(profile))
    requested = chain.models[0]
    codes: list[str] = []

    def settle(
        content: str,
        *,
        citations: Sequence[AnswerCitation] = (),
        model: str | None = None,
        usage: TokenUsage | None = None,
        refusal: RefusalReason | None = None,
        estimated_prompt_tokens: int = 0,
    ) -> AnswerOutcome:
        """唯一的出口。`degraded_codes` 在**此刻**取快照，所以调用前追加的码一定算数。"""
        return AnswerOutcome(
            content=content,
            citations=tuple(citations),
            requested_model=requested,
            model=model,
            refusal_reason=refusal,
            degraded_codes=tuple(codes),
            tokens_input=None if usage is None else usage.input_tokens,
            tokens_output=None if usage is None else usage.output_tokens,
            latency_ms=int((clock() - started) * 1000),
            estimated_prompt_tokens=estimated_prompt_tokens,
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
        return settle(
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
        return settle(
            refusal_text(RefusalReason.ALL_CITATIONS_DROPPED),
            refusal=RefusalReason.ALL_CITATIONS_DROPPED,
        )

    plan = build_prompt(question, loaded.citations, budget=profile.chat_token_budget)
    if plan.overflow or not plan.has_sources:
        # 两个读法都要看，理由在 `PromptPlan` 的 docstring：只看 overflow 会拼出一个
        # 零来源的提示交给模型，而指令刚说过「只能依据来源作答」
        return settle(
            refusal_text(RefusalReason.CONTEXT_OVERFLOW),
            refusal=RefusalReason.CONTEXT_OVERFLOW,
        )
    if plan.dropped_count:
        codes.append(GenerationCode.CONTEXT_SHRUNK.value)

    try:
        generated = _generate(
            plan.messages,
            chat=chat,
            chain=chain,
            retry=retry,
            timeout=timeout,
            breaker=breaker,
            clock=clock,
            sleeper=sleeper,
            rng=rng,
        )
    except ModelCallError as exc:
        if exc.action is not Action.REFUSE_WITH_SOURCES:
            raise
        # 整条链没跑成且没有退路：交来源让用户自己看，比交一个编出来的答案好
        return settle(
            refusal_text(RefusalReason.MODEL_EXHAUSTED),
            citations=plan.sources,
            refusal=RefusalReason.MODEL_EXHAUSTED,
            estimated_prompt_tokens=plan.estimated_tokens,
        )

    if generated.model is not None and generated.model != requested:
        codes.append(GenerationCode.MODEL_FALLBACK.value)

    if generated.aborted is not None:
        if not generated.content:
            raise GenerationUnavailableError(
                "生成在吐出第一个字之前中断",
                detail={"reason": type(generated.aborted).__name__},
            ) from generated.aborted
        # 半截正文是真正文，不是话术，所以 `refusal_text` 在这里不参与（见 outcome 口径 3）
        return settle(
            generated.content,
            citations=plan.sources,
            model=generated.model,
            usage=generated.usage,
            refusal=RefusalReason.STREAM_ABORTED,
            estimated_prompt_tokens=plan.estimated_tokens,
        )

    # 越界角标只在**跑完**的答案上判：中断那条的最后一个标记可能是被截断的半个数字，
    # 报成「引用了不存在的来源」会把人引向模型幻觉，而实际原因是连接断了
    if dangling_markers(generated.content, len(plan.sources)):
        codes.append(GenerationCode.CITATION_MARKER_DANGLING.value)
    return settle(
        generated.content,
        citations=plan.sources,
        model=generated.model,
        usage=generated.usage,
        estimated_prompt_tokens=plan.estimated_tokens,
    )


def _generate(
    messages: Sequence[ChatMessage],
    *,
    chat: ChatClient,
    chain: CallChain,
    retry: RetryPolicy,
    timeout: TimeoutPolicy,
    breaker: CircuitBreaker | None,
    clock: Callable[[], float],
    sleeper: Callable[[float], None],
    rng: Callable[[], float],
) -> _Generated:
    """把整条流跑完，攒正文与计费数，并取出「实际跑通的是哪个模型」。

    成功模型只能从 `on_report` 的最后一条 success 账里取（`run_call` 不回传它，
    `chat.py` 口径 2）——按链首猜会让「降级到了 B」在库里说成 A，且零报错。

    这里**不做任何拒答判断**：裁决需要知道攒下了多少正文，而那只有循环结束（或中断）之后
    才知道。把两件事分开的另一个好处是 `_generate` 没有任何分支依赖拒答码表。
    """
    pieces: list[str] = []
    reports: list[CallReport] = []
    usage = TokenUsage()
    aborted: Exception | None = None
    try:
        for chunk in stream_chat(
            messages,
            client=chat,
            chain=chain,
            retry=retry,
            policy=timeout,
            breaker=breaker,
            clock=clock,
            sleeper=sleeper,
            rng=rng,
            on_report=reports.append,
        ):
            text = chunk_text(chunk)
            if text:
                pieces.append(text)
            counted = chunk_usage(chunk)
            if counted is not None:
                usage = usage.merged(counted)
    except ModelCallError:
        # 交接前的失败：还没吐过字，重试与换模型仍归 `run_call`，交给调用方按 Action 分派
        raise
    except Exception as exc:
        # 交接后：`chat.py` 已结算完（熔断、账），我们要的只剩「已经攒下的那部分」
        aborted = exc
    return _Generated(
        content="".join(pieces),
        usage=usage,
        model=_last_success_model(reports),
        aborted=aborted,
    )


def _last_success_model(reports: Sequence[CallReport]) -> str | None:
    """最后一条成功账的模型名；一条都没有就是 `None`（别拿链首顶替）。"""
    for report in reversed(reports):
        if report.is_success:
            return report.model
    return None


__all__ = ["GenerationUnavailableError", "answer"]
