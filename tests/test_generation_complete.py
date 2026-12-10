"""`complete()`：装配之后那张分派表，以及 `prefilled_codes` 这一条新边。

定案 2 把 `answer.py` 里 `build_prompt` 之后那一段搬到这里，`answer()` 与 agent 共用。
因此本文件**不重跑那张表**（每一行仍由 `test_generation_answer.py` 在整链上钉着——搬动
不该让覆盖率掉下来，那是搬坏了的形状），只钉这次搬动**新增**的三件事：

1. `prefilled_codes` 进 `degraded_codes` 且**不改调用方传进来的序列**——业务工具挂了但
   答案照出时，用户看到的必须是一条带降级证据的答案，而不是「满血的假答案」；
2. `facts` 与来源争预算时的码：挤掉事实发 `facts_dropped`，**不**发 `context_overflow`
   （那是错误归因——超预算的文本是我们自己生成的，用户精简问题也无济于事）；
3. 零来源的两副面孔：`facts` 也为空才是 `context_overflow`，「知识库没内容而业务系统答了」
   是一条合法答案。这一支在固定管线上永远走不到（`answer()` 在装配前就拒了零来源），
   所以它只能在 complete 这一层直接钉。

夹具与 `test_generation_prompt.py` 同一口径：预算由**被测实现用的同一批渲染件**算出来
（`_INSTRUCTION` / `source_block` / `fact_line` 逐块相加），不是照屏幕上的字数猜的数。
这里刻意 import 私有常量，理由与那里相同——不 import 就得自己重述一遍指令文本，
而指令改一个字就让夹具的算术假掉。
"""

from __future__ import annotations

from importlib import import_module

import httpx
import openai
import pytest

from kb.llm.call import CallChain, ModelCallError
from kb.llm.chat import stream_chat
from kb.llm.policy import Action, RetryPolicy, TimeoutPolicy
from kb.services.chunking.tokens import estimate_token_count
from kb.services.generation.complete import complete, settle
from kb.services.generation.outcome import GenerationCode, RefusalReason
from kb.services.generation.prompt import (
    _FACTS_HEADING,
    _FRAMING_TOKENS,
    _INSTRUCTION,
    fact_line,
    source_block,
)
from kb.services.retrieval.citations import Citation
from stubs import ChatChunk, ChatStub, two_step_clock

#: 注入点搬家的守卫用（见最后一条用例）：两个模块都要拿到**模块对象**，
#: 而 `from kb.services.generation import answer` 拿到的是那个出口函数。
answer_module = import_module("kb.services.generation.answer")
complete_module = import_module("kb.services.generation.complete")

QUESTION = "这个月报销有没有超标"
PRIMARY = "qwen-max"
FALLBACK = "qwen-plus"
#: 两条事实等长，`fact_line` 的逐条成本因此相同——夹具的算术要的是「第二条要花多少」
#: 可预判，不是「两条各花多少」。
FACTS = ("机票舱位限额已用 1288.55 元，超出标准 88.55 元。", "本月餐饮共 4 笔，合计 600.00 元。")


def _fixed(question: str = QUESTION) -> int:
    """指令 + 问题 + 消息封装——与 `build_prompt` 里的 `fixed` 同一算法。"""
    return estimate_token_count(_INSTRUCTION) + estimate_token_count(question) + _FRAMING_TOKENS


def _citation(number: int) -> Citation:
    return Citation(
        chunk_id=100 + number,
        document_id=11,
        version_id=21,
        ordinal=number - 1,
        title="差旅制度",
        text="差旅报销需提供发票原件与审批单据。",
        kind="text",
        text_sha256="a" * 64,
        section_path="报销/差旅",
        page_start=3,
        page_end=4,
    )


def _source_cost(number: int = 1) -> int:
    return estimate_token_count(source_block(_citation(number), number))


def _facts_cost(facts: tuple[str, ...]) -> int:
    if not facts:
        return 0
    return estimate_token_count(_FACTS_HEADING) + sum(
        estimate_token_count(fact_line(fact)) for fact in facts
    )


def _timeout() -> TimeoutPolicy:
    return TimeoutPolicy(
        connect_seconds=5.0,
        first_token_seconds=15.0,
        inter_chunk_seconds=10.0,
        total_budget_seconds=45.0,
    )


def _complete(
    chat: ChatStub,
    citations: tuple[Citation, ...],
    *,
    budget: int = 4096,
    facts: tuple[str, ...] = (),
    prefilled: object = (),
    chain: CallChain | None = None,
    models: tuple[str, ...] = (PRIMARY,),
) -> object:
    """`clock()` 在被调前读一次，于是 `two_step_clock` 的 2000ms 形状与 `answer` 那边一致。"""
    clock = two_step_clock()
    started = clock()
    return complete(
        QUESTION,
        citations,
        chat=chat,
        chain=chain if chain is not None else CallChain(models),
        budget=budget,
        retry=RetryPolicy(max_attempts=1),
        timeout=_timeout(),
        started_at=started,
        facts=facts,
        prefilled_codes=prefilled,  # type: ignore[arg-type]
        clock=clock,
        sleeper=lambda _: None,
        rng=lambda: 0.5,
    )


# ------------------------------------------------------------------ prefilled_codes


def test_a_broken_gateway_still_delivers_the_answer_but_not_as_a_full_strength_one() -> None:
    """`prefilled_codes` 的全部立意：正文是模型真好不容易跑出来的，账目上却是降级的。

    两者必须同时成立——只断 `is_degraded` 会放过「把 prefilled 直接丢掉、靠 refusal 撑
    degraded」的实现，只断正文会放过「干脆拒答」的实现。正对照在同一用例里：一条都不 prefill
    时同一条链跑完是 `degraded_codes == ()`，否则「恒降级」也能过前一半。
    """
    script = {PRIMARY: [[ChatChunk("机票已超标 88.55 元。")]]}
    chat = ChatStub(script)

    outcome = _complete(chat, (_citation(1),), prefilled=("tool_unavailable",))
    clean = _complete(ChatStub(script), (_citation(1),))

    assert outcome.content == "机票已超标 88.55 元。"
    assert outcome.refusal_reason is None
    assert outcome.degraded_codes == ("tool_unavailable",)
    assert outcome.is_degraded is True
    assert clean.degraded_codes == ()
    assert clean.is_degraded is False


def test_the_prefilled_sequence_is_snapshotted_not_aliased() -> None:
    """调用方随后往自己那个 list 里追加，不得改写已经交出去的答案账目。

    `AnswerOutcome` 是 frozen，但 `degraded_codes` 只要还**引用**着调用方的 list，
    「结算完之后账目还在变」就成立——`is_degraded` 是派生的，于是后台读到的降级状态
    取决于谁最后碰了那个 list。断的是快照：结算之后再改，outcome 不变。
    """
    codes: list[str] = ["steps_exhausted"]
    chat = ChatStub({PRIMARY: [[ChatChunk("答案。")]]})

    outcome = _complete(chat, (_citation(1),), prefilled=codes)
    codes.append("duplicate_tool_call")

    assert outcome.degraded_codes == ("steps_exhausted",)
    assert outcome.content == "答案。"


def test_the_prefilled_codes_come_before_the_ones_this_layer_adds() -> None:
    """码序是确定的：先证据（工具 / 检索透传），后本层事实（预算挤掉了什么）。

    拼成一个集合读不出「谁先发生」；`audit_log` 与看板要按成因顺序排一次降级说明。
    这里造的是「pre-filled + context_shrunk」同时在场：预算只够一条来源，第二条被挤掉。
    """
    budget = _fixed() + _source_cost(1)
    chat = ChatStub({PRIMARY: [[ChatChunk("答案。")]]})

    outcome = _complete(
        chat, (_citation(1), _citation(2)), budget=budget, prefilled=("tool_output_truncated",)
    )

    assert outcome.degraded_codes == ("tool_output_truncated", GenerationCode.CONTEXT_SHRUNK.value)


# ------------------------------------------------------------------ facts 与预算


def test_business_facts_take_no_citation_number_and_cost_no_degradation() -> None:
    """预算给足时：事实逐字进提示、排在来源之后、不带 `[n]`，且**一个降级码都不发**。

    断的是开流那一刻的 messages（与 `test_generation_answer.py` 同一理由：装配返回值与
    交给模型的东西可以是两份）。`f"[{...}] 来源"` 不在事实行前，挡的是「给业务事实也编个号」
    ——那会让 `dangling_markers` 之外的第二条引用链指向库里不存在的文本。
    """
    budget = _fixed() + _source_cost(1) + _facts_cost(FACTS)
    chat = ChatStub({PRIMARY: [[ChatChunk("机票超了 88.55 元。")]]})

    outcome = _complete(chat, (_citation(1),), budget=budget, facts=FACTS)
    system = chat.calls[0][1][0].content

    assert _FACTS_HEADING in system
    for fact in FACTS:
        assert fact_line(fact) in system
    assert system.index("[1] 来源：") < system.index(_FACTS_HEADING)
    assert "- [1]" not in system and "[9] " not in system
    assert outcome.degraded_codes == ()
    assert [item.number for item in outcome.citations] == [1]


def test_facts_squeezed_out_by_the_budget_are_dropped_without_blaming_the_question() -> None:
    """挤掉事实发 `facts_dropped`，**不**发 `context_overflow`（计划用例 5）。

    预算正好等于「脚手架 + 一条来源」：事实一条都装不下，而来源装得下。两种错法这一条都能
    抓住——把事实算进 `overflow` 判据（→ 用户被要求精简问题，而超预算的是我们的附加文本），
    以及「静默丢掉事实」（→ 用户以为答案里没有超标结论是因为制度没写）。
    正对照：同一个世界多给一段事实的预算，`facts_dropped` 就必须消失。
    """
    answer = "机票按制度报。"
    chat = ChatStub({PRIMARY: [[ChatChunk(answer)]]})
    tight = _complete(chat, (_citation(1),), budget=_fixed() + _source_cost(1), facts=FACTS)
    roomy = _complete(
        ChatStub({PRIMARY: [[ChatChunk(answer)]]}),
        (_citation(1),),
        budget=_fixed() + _source_cost(1) + _facts_cost(FACTS),
        facts=FACTS,
    )

    assert tight.refusal_reason is not RefusalReason.CONTEXT_OVERFLOW
    assert tight.content == answer
    assert GenerationCode.FACTS_DROPPED.value in tight.degraded_codes
    assert GenerationCode.CONTEXT_SHRUNK.value not in tight.degraded_codes
    assert FACTS[0] not in chat.calls[0][1][0].content
    assert roomy.degraded_codes == ()


def test_the_first_fact_yields_before_the_first_source_does() -> None:
    """预算只够「一条来源」或「一段事实」时，让位的是**事实**。

    反过来的形状是真事故：事实挤掉第一条来源，`has_sources` 为假，调用方拒成
    `context_overflow`——用户被要求精简问题，而装不下的是我们自己生成的结论行。
    这里给的预算连一条事实都装不下（少一个 token），断的正是「来源仍在场」。
    """
    budget = _fixed() + _source_cost(1) + _facts_cost((FACTS[0],)) - 1
    chat = ChatStub({PRIMARY: [[ChatChunk("机票按制度报 [1]。")]]})

    outcome = _complete(chat, (_citation(1),), budget=budget, facts=(FACTS[0],))
    system = chat.calls[0][1][0].content

    assert _FACTS_HEADING not in system
    assert "[1] 来源：" in system
    assert outcome.refusal_reason is None
    assert [item.number for item in outcome.citations] == [1]
    assert outcome.degraded_codes == (GenerationCode.FACTS_DROPPED.value,)


# ------------------------------------------------------------------ 零来源的两副面孔


def test_no_sources_with_no_facts_is_an_overflow_but_with_facts_is_an_answer() -> None:
    """知识库没内容而业务系统答了，是一条合法答案，不是「问题太长」。

    `answer()` 永远走不到这里（它在装配前就按 `no_relevant_sources` / `all_citations_dropped`
    返回了），所以这一支只有 direct 用例能钉。两个方向都在同一条用例里：零来源零事实仍拒
    `context_overflow`——「指令刚说过只能依据来源作答」那半边没被放宽。
    """
    empty = ChatStub({PRIMARY: [[ChatChunk("不该被调用")]]})
    refused = _complete(empty, (), budget=4096)

    assert refused.refusal_reason is RefusalReason.CONTEXT_OVERFLOW
    assert empty.calls == []

    facts_only = ChatStub({PRIMARY: [[ChatChunk("本月机票已超标。")]]})
    answered = _complete(facts_only, (), budget=4096, facts=FACTS)

    assert answered.refusal_reason is None
    assert answered.content == "本月机票已超标。"
    assert answered.citations == ()
    assert answered.degraded_codes == ()


# ------------------------------------------------------------------ 搬动本身


def test_a_fail_fast_upstream_still_propagates_from_here() -> None:
    """分派表搬过来之后，`FAIL_FAST` 仍然**上抛**而不是折成拒答。

    这条在 `test_generation_answer.py` 里也有——刻意留双：那张表现在有两个入口，agent 侧
    没有检索层那两道前置拒答替它挡，只有这里能证「表还在」。
    """
    fault = openai.AuthenticationError(
        "bad key",
        response=httpx.Response(
            401,
            request=httpx.Request("POST", "https://example.test/chat/completions"),
            json={"error": {"message": "bad key"}},
        ),
        body=None,
    )
    chat = ChatStub({PRIMARY: [[fault]], FALLBACK: [[fault]]})

    with pytest.raises(ModelCallError) as excinfo:
        _complete(chat, (_citation(1),), models=(PRIMARY, FALLBACK))

    assert excinfo.value.action is Action.FAIL_FAST


def test_the_stream_injection_point_moved_whole_with_the_table() -> None:
    """`stream_chat` 的补丁位置随分派表一起搬到了 complete。

    `test_generation_answer.py` 有一条用例必须换掉 `stream_chat` 才能造出「已交接、零正文」。
    补丁打在搬走**之前**的模块上不会报错，只会让那条用例静默失效——`answer_module` 不再
    持有这个名字就是这一点的守卫，而 `complete_module` 持有它、且指向真的那一个。
    """
    assert complete_module.stream_chat is stream_chat
    assert not hasattr(answer_module, "stream_chat")
    assert not hasattr(answer_module, "GenerationUnavailableError")


def test_settle_snapshots_everything_it_is_handled_with() -> None:
    """`settle` 是两套链路共用的**唯一**出口：延迟、码快照、usage 的 None 语义都在这一个函数里。

    agent 侧的拒答形状（`tool_queries_unresolved`）不经生成，只能靠它产 outcome；
    这里钉的是它把 `usage=None` 落成两个 None 而不是 0（`outcome.py` 口径 2 的下半场），
    以及 `clock()` 只参与减法、不自己起钟。
    """
    clock = two_step_clock()
    started = clock()

    outcome = settle(
        "内部系统的查询没有及时返回。",
        requested=PRIMARY,
        started_at=started,
        clock=clock,
        codes=("tool_unavailable",),
        refusal=RefusalReason.TOOL_QUERIES_UNRESOLVED,
    )

    assert outcome.latency_ms == 2000
    assert outcome.requested_model == PRIMARY
    assert outcome.model is None
    assert (outcome.tokens_input, outcome.tokens_output) == (None, None)
    assert outcome.refusal_reason is RefusalReason.TOOL_QUERIES_UNRESOLVED
    assert outcome.is_refusal is True
    assert outcome.degraded_codes == ("tool_unavailable",)
