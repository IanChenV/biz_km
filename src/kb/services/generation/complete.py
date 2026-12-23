"""装配之后的那半条链：预算、生成、按 `Action` 分派，最后结算成一条 `AnswerOutcome`。

定案 2：**分派表只搬不抄**。本模块的分支逐条来自 `answer.py` 里 `build_prompt` 之后那一段
（含 `_generate` / `_Generated` / `_last_success_model` / `GenerationUnavailableError`），
判据一字未改，`answer()` 现在调它。搬的理由不是复用省事——agent 的收尾节点与固定管线必须
给出**同一形状**的答案账目，而两张分派表迟早会在「交接后到底有没有正文」这一支上漂移；
漂移的那一侧把一次网关故障读成一条正常答案，那比报错更坏。

本模块与 `answer()` 的分工只有一条：`answer()` 负责**装配之前**（检索、引用回查、以及那两条
只有检索结果能判的拒答），本模块负责**装配之后**。所以那张表里最容易塌在一起的三行
（`no_relevant_sources` / `all_citations_dropped` / `RetrievalUnavailableError`）仍然住在
`answer.py`，其口径见那里的第 1 条。

四条会静默出错的口径（2、3 是从 `answer.py` 一起搬过来的，原文未改）：

1. **`budget` 与 `chain` 都是入参，不在这里读 `ModelProfile`。** 两个理由：`chain` 是
   `requested` 的唯一来源（`chain.models[0]`），若本模块自己从 profile 再推一遍，就有了
   「两条链」的形状；而 budget 走 profile 会把 `ModelProfile` 拽进这一层唯一的纯装配入口，
   agent 侧要给的其实只是「这一步允许用多少 token」这一个数。
2. **交接前的 `ModelCallError` 只有一个分支可以变成拒答**：`Action.REFUSE_WITH_SOURCES`。
   `FAIL_FAST`（认证、参数、内容审查）原样上抛——把它们吞成一条 200 的拒答，运维就再也
   看不见「key 被吊销了」，而用户会反复重问一个永远不可能答上来的问题。
3. **交接后的失败不看异常类型，看有没有正文。** `chat.py` 的那个 catch 调完
   `settle_stream_failure` 就**原样上抛**（它自己从不产 `ModelCallError`），所以这里的
   `except Exception` 收到的就是上游的原始异常。有正文 → `stream_aborted`（交半截真答案）；
   一个字都没有 → 上抛 502，因为那不是「半截答案」，把它伪装成话术会让用户以为
   知识库故意不答。**判据是 `ModelCallError` 这个类型，不是 `waited_ms`**——后者
   （`call.py` 口径 3）虽是「交接前后」的账目证据，但异常类型才是不会漂移的那一个。
4. **`prefilled_codes` 必须在生成之前进账，且只快照一次。** 传进来的是**别的层**已经确证的
   降级事实（业务网关挂了 / 工具输出被截 / 检索层透传的码）。把它们丢掉，用户看到的就是一条
   满血的假答案——正文里那句「您本月机票已超标」其实来自一个没返回的内部系统。本模块因此
   在入口处 `list(prefilled_codes)` 拷一份，之后只往自己那份里追加；`settle` 交出的是
   `tuple` 快照，调用方随后改自己的 list 改不到已经结算的答案。

`facts` 与来源争预算的先后次序不在这里判（见 `prompt.py` 口径 5）；这里只把它算出的四个数
翻成四个码：`dropped_count` → `context_shrunk`，`dropped_facts` → `facts_dropped`，
`dropped_history` → `history_dropped`，`clipped_history` → `history_truncated`。
两个闸两个旋钮，混成一个码就等于告诉运维「有个地方被截了，你自己猜哪个」。

零来源在这里有**两副面孔**，而 `answer()` 那一侧永远看不到第二副：装配完既没有来源也没有
事实，才是 `context_overflow`（指令刚说过「只能依据来源与业务事实作答」，两者都空就是让模型
凭空编）；只有零**来源**而事实在场，是一条合法答案——「标准我不知道，但这个月你确实超了」
正是本轮要能答的形状。把它一并拒掉的表现是：知识库越空、越没人知道自己接了业务系统。
"""

from __future__ import annotations

import random
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from kb.core.errors import UpstreamError
from kb.llm.call import CallChain, CallReport, ModelCallError
from kb.llm.chat import TokenUsage, chunk_text, chunk_usage, stream_chat
from kb.llm.policy import Action

from .outcome import AnswerCitation, AnswerOutcome, GenerationCode, RefusalReason
from .prompt import build_prompt, dangling_markers, refusal_text

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from kb.llm.breaker import CircuitBreaker
    from kb.llm.chat import ChatClient, ChatMessage
    from kb.llm.policy import RetryPolicy, TimeoutPolicy
    from kb.services.retrieval.citations import Citation
    from kb.services.retrieval.trace import RetrievalTrace

    from .prompt import PriorTurn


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


def settle(
    content: str,
    *,
    requested: str,
    started_at: float,
    clock: Callable[[], float],
    citations: Sequence[AnswerCitation] = (),
    model: str | None = None,
    usage: TokenUsage | None = None,
    refusal: RefusalReason | None = None,
    codes: Sequence[str] = (),
    estimated_prompt_tokens: int = 0,
    trace: RetrievalTrace | None = None,
) -> AnswerOutcome:
    """答案账目的**唯一**出口：延迟、码快照、usage 的 None 语义都只在这里定一次。

    `trace` 在这里而不是在调用方 `dataclasses.replace` 上去，是为了兑现「唯一出口」那句话：
    `on_answer` 收到的对象与函数返回的对象必须是**同一个**，否则归因账与答案账会在
    注入缝上分叉（有人漏传时表现是「有答案而 trace 永远查不到行」，两处都不报错）。

    从 `answer()` 的局部闭包提成模块级函数，是因为 agent 侧有一条不经生成的拒答
    （`tool_queries_unresolved`）也要交出同样的账。留在闭包里就有第二份 `AnswerOutcome(...)`
    装配点，而 `latency_ms` 的算法、`usage=None → 两列 None`、`codes` 取快照这三条口径
    正是「两处各写一遍迟早不一致」的那三条。

    `started_at` 必填而不是这里 `clock()`：起点在调用方（`answer` 是「进了函数就算开始」，
    agent 还要减去工具耗时）。默认值会变成「两个真值来源」——本模块读一次钟、上层读一次钟，
    中间隔着的 RPC 时间归谁就没人说得清。
    """
    return AnswerOutcome(
        content=content,
        citations=tuple(citations),
        requested_model=requested,
        model=model,
        refusal_reason=refusal,
        degraded_codes=tuple(codes),
        tokens_input=None if usage is None else usage.input_tokens,
        tokens_output=None if usage is None else usage.output_tokens,
        latency_ms=int((clock() - started_at) * 1000),
        estimated_prompt_tokens=estimated_prompt_tokens,
        trace=trace,
    )


def complete(
    question: str,
    citations: Sequence[Citation],
    *,
    chat: ChatClient,
    chain: CallChain,
    budget: int,
    retry: RetryPolicy,
    timeout: TimeoutPolicy,
    started_at: float,
    facts: Sequence[str] = (),
    history: Sequence[PriorTurn] = (),
    prefilled_codes: Sequence[str] = (),
    trace: RetrievalTrace | None = None,
    breaker: CircuitBreaker | None = None,
    clock: Callable[[], float] = time.monotonic,
    sleeper: Callable[[float], None] = time.sleep,
    rng: Callable[[], float] = random.random,
    on_call: Callable[[CallReport], None] | None = None,
    on_delta: Callable[[str], None] | None = None,
    on_answer: Callable[[AnswerOutcome], None] | None = None,
) -> AnswerOutcome:
    """已装配的证据 → 一条可直接落 `qa_message` 的答案账目。

    顺序是硬的：**预算 → 生成 → 裁决**。`SHRINK_CONTEXT` 在触网前执行（`prompt.py` 立意），
    装不下就一次模型都不烧。`requested` 取 `chain.models[0]`——它是「用户以为在用谁」，
    而链在这里只被 `run_call` 消费一次，两处推不出不同的值。

    失败仍可能从这一层穿出（`ModelCallError` 的非 `REFUSE_WITH_SOURCES` 分支、
    `GenerationUnavailableError`）：那是有意的——「基础设施故障不伪装成内容缺失」是
    `answer.py` 口径 1 的下半场，本层的上抛与那里的上抛同一条理由。

    **两个观测缝（`on_call` / `on_answer`）默认 None，且只有装配点显式注入才发事件**
    （计划清单第 5 条「默认形状守恒」）。事件名不在这里传——由
    `core/observability.py:sink_for` 在造回调那一刻绑定，理由见那里的 docstring。
    `on_answer` 覆盖**四个出口**（溢出拒答 / 链耗尽拒答 / 流中断半截正文 / 正常），
    靠的是下面那个 `settled` 尾巴：漏掉任何一个出口，「一条问答对应恰好一条答案账」
    就在最难复现的那一档上破了（拒答恰恰是看板最想看的那几条）。
    `on_call` 直接透传给 `_generate`，与 `reports.append` 共用同一个记录点——
    两个注入位各自接 `stream_chat(on_report=)` 会出现「一份账发两遍、另一份漏发」。

    `trace` 是检索层那份四档榜，**同样覆盖四个出口**（与 `settled` 那条同一个理由：
    溢出拒答与链耗尽恰恰是归因表上最想看的两格——榜在手而答案没出来）。它由 `settle` 挂上
    `AnswerOutcome`，本函数不做任何加工，也不落库（`outcome.py` 口径 4）。

    `on_delta` 是**逐块外吐**的接缝（P6 的 SSE 端点消费），三条口径绑在它身上：

    - **发射点只有 `_generate` 里那一处**，紧跟在 `pieces.append(text)` 之后。从
      `stream_chat` 那一层发要重抄一遍 `chunk_text` 的判据，于是「什么算正文」有两个真值来源，
      而 usage-only 块与思考块恰好落在那个判据的边界上（`llm/chat.py` 口径 3、5）。
    - **它不参与聚合**：落库与终帧只用 `on_answer` 交出的 `AnswerOutcome`。让 delta 通道
      也能结算，就会有一个「客户端看到的」与「库里存的」分叉的窗口。
    - **话术类拒答一律不发 delta**：`context_overflow` 与 `model_exhausted` 两条早退
      分别排在 `_generate` 之前与「一个字都没吐」之后，`no_relevant_sources` /
      `all_citations_dropped` 在 `answer()` 里就结了。于是「一个 delta 都没收到、
      终帧带着话术」是合法形状，前端必须能只靠 `done` 渲染。唯一的例外是
      `stream_aborted`——它的 delta 拼接串**等于**正文（那半截是真吐出来的）。
      这条恒等关系由 `tests/test_generation_delta.py` 直接断，不靠这段注释。
    """
    requested = chain.models[0]
    codes: list[str] = list(prefilled_codes)

    def settled(outcome: AnswerOutcome) -> AnswerOutcome:
        """交账之前先记一笔。不注入时原样返回，与改动前逐字节等价。"""
        if on_answer is not None:
            on_answer(outcome)
        return outcome

    plan = build_prompt(question, citations, budget=budget, facts=facts, history=history)
    if plan.overflow or not (plan.has_sources or plan.has_facts):
        # 两个读法都要看，理由在模块 docstring 末段与 `PromptPlan` 的 docstring：
        # 只看 overflow 会拼出一个零来源零事实的提示交给模型
        return settled(
            settle(
                refusal_text(RefusalReason.CONTEXT_OVERFLOW),
                requested=requested,
                started_at=started_at,
                clock=clock,
                refusal=RefusalReason.CONTEXT_OVERFLOW,
                codes=codes,
                trace=trace,
            )
        )
    if plan.dropped_count:
        codes.append(GenerationCode.CONTEXT_SHRUNK.value)
    if plan.dropped_facts:
        codes.append(GenerationCode.FACTS_DROPPED.value)
    # 两条历史码各管一个旋钮，且**不顶替**上面两条（`prompt.py` 口径 6 其三、其四）：
    # dropped 说「一轮都没给」，此时本轮的上下文形状与没传历史逐字相同；truncated 说
    # 「兜底那一轮被我们截过尾」。合码的后果是「关联性为 0」与「关联性只到前半段」同曲线。
    if plan.dropped_history:
        codes.append(GenerationCode.HISTORY_DROPPED.value)
    if plan.clipped_history:
        codes.append(GenerationCode.HISTORY_TRUNCATED.value)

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
            on_call=on_call,
            on_delta=on_delta,
        )
    except ModelCallError as exc:
        if exc.action is not Action.REFUSE_WITH_SOURCES:
            raise
        # 整条链没跑成且没有退路：交来源让用户自己看，比交一个编出来的答案好
        return settled(
            settle(
                refusal_text(RefusalReason.MODEL_EXHAUSTED),
                requested=requested,
                started_at=started_at,
                clock=clock,
                citations=plan.sources,
                refusal=RefusalReason.MODEL_EXHAUSTED,
                codes=codes,
                estimated_prompt_tokens=plan.estimated_tokens,
                trace=trace,
            )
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
        return settled(
            settle(
                generated.content,
                requested=requested,
                started_at=started_at,
                clock=clock,
                citations=plan.sources,
                model=generated.model,
                usage=generated.usage,
                refusal=RefusalReason.STREAM_ABORTED,
                codes=codes,
                estimated_prompt_tokens=plan.estimated_tokens,
                trace=trace,
            )
        )

    # 越界角标只在**跑完**的答案上判：中断那条的最后一个标记可能是被截断的半个数字，
    # 报成「引用了不存在的来源」会把人引向模型幻觉，而实际原因是连接断了
    if dangling_markers(generated.content, len(plan.sources)):
        codes.append(GenerationCode.CITATION_MARKER_DANGLING.value)
    return settled(
        settle(
            generated.content,
            requested=requested,
            started_at=started_at,
            clock=clock,
            citations=plan.sources,
            model=generated.model,
            usage=generated.usage,
            codes=codes,
            estimated_prompt_tokens=plan.estimated_tokens,
            trace=trace,
        )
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
    on_call: Callable[[CallReport], None] | None = None,
    on_delta: Callable[[str], None] | None = None,
) -> _Generated:
    """把整条流跑完，攒正文与计费数，并取出「实际跑通的是哪个模型」。

    成功模型只能从 `on_report` 的最后一条 success 账里取（`run_call` 不回传它，
    `chat.py` 口径 2）——按链首猜会让「降级到了 B」在库里说成 A，且零报错。

    这里**不做任何拒答判断**：裁决需要知道攒下了多少正文，而那只有循环结束（或中断）之后
    才知道。把两件事分开的另一个好处是 `_generate` 没有任何分支依赖拒答码表。

    `on_delta` 在 `pieces.append(text)` 之后发，**顺序承重的理由与 `recorded` 那条一样**：
    先攒后发，delta 通道就只能看到「已经算进正文的那一段」，于是「外吐串是落库正文的前缀」
    在结构上成立。反过来发就有个窗口——客户端收到了一个字，而那个字因为随后中断没进 `content`。
    """
    pieces: list[str] = []
    reports: list[CallReport] = []
    usage = TokenUsage()
    aborted: Exception | None = None

    def recorded(report: CallReport) -> None:
        """记账与发事件共用**同一个**注入点。

        先 `append` 后发事件：`_last_success_model(reports)` 是成功模型的唯一来源，
        顺序反过来意味着一个注入的 sink 可以在账本落地前打断它。
        不在这里包 try/except——`sink_for` 造的闭包不抛（未知事件名在绑定那一刻就排除了，
        字段问题在 `emit` 内部转成拒发 + 一行 warning），再包一层只会吞掉装配点自己的 bug。
        要记的一条副作用：sink 真抛时会被下面的 `except Exception` 收成 `aborted`，
        表现是「流中断 + 已攒下的半截正文」而不是「日志坏了」——那是**假**的流中断，
        所以注入位只接受 `sink_for` 的产物，不接受随手写的回调。
        """
        reports.append(report)
        if on_call is not None:
            on_call(report)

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
            on_report=recorded,
        ):
            text = chunk_text(chunk)
            if text:
                pieces.append(text)
                # 唯一的 delta 发射点，且**判据只有这一个 `if text:`**：思考块与 usage-only
                # 块在这里天然不发（前者在 langchain 的转换里就被丢掉、后者 `chunk_text` 判空，
                # 见 `llm/chat.py` 口径 3 与 5），帧层因此不需要再过滤一遍（`api/stream.py`
                # 的 `delta_frame` 是哑管道）。不包 try/except 与 `recorded` 同一口径——
                # 注入位只接受 `api/stream.py` 的 `DeltaRelay.offer`（永不抛）或等价产物。
                if on_delta is not None:
                    on_delta(text)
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
    """最后一条成功账的模型名；一条都没有就是 `None`（别拿链首顶替）。

    取「最后一条」而不是「第一条」今天看不出差别——`run_call` 一成功就 return，
    且一次 `complete()` 只跑一趟 `_generate`，所以一份 `reports` 里最多一条 success。
    差别只在于**换掉来源**这一侧：按链首猜会让「降级到 B」在库里写成 A 且零报错，
    那是这条唯一真正在挡的错法（变异复验 M6 用的就是它，锚点是 `model=` 那一行）。
    """
    for report in reversed(reports):
        if report.is_success:
            return report.model
    return None


__all__ = ["GenerationUnavailableError", "complete", "settle"]
