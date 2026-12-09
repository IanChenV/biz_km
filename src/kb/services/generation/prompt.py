"""提示装配：编号来源、预算收缩、角标同一性，以及「装不下」与「没有来源」的分界。

本模块是 `Action.SHRINK_CONTEXT` 在仓库里**唯一**的执行位置——不是漏接，是它本来就不该由
`llm/policy` 执行：`classify.py:14-16` 写明「`CONTEXT_TOO_LONG` 无法从异常推出」，而
`run_call` 拿到 `SHRINK_CONTEXT` 时**不执行**它（`test_llm_call.py` 钉着）。超限在这里是
**预算算术**（触网前就能算出来），不是模型失败，所以不该走异常通道，也不该进熔断账。

四条会静默出错的口径：

1. **收缩的是引用，不是问题。** 问题超预算时裁任何引用都无济于事，而把问题截半再问，
   答案会看起来正常而指向另一个问题。因此 `overflow` 只在「脚手架本身装不下」时为真。
2. **前缀拟合 == 反复自裁。** 从尾部丢、丢到装得下为止，与「拼一次 → 超限 → 再拼一次」
   解的是同一个不等式，但一遍就出结果，且不存在「第二次仍超」这个需要额外分支的状态。
   丢掉的是**整条**来源，不截半条：半条正文仍带完整的 `chunk_id` 与 `text_sha256`，
   于是 `[3]` 会指向一段库里不存在的文本——引用闸刚验过的那个身份就此失真。
3. **编号与提示词里的 `[n]` 必须来自同一次装配。** 编号是**印在来源块首**的（`[3] 来源：…`），
   不是靠块的先后次序隐含——模型看不到次序与编号的对应关系时只能猜，而猜出来的角标越界
   与真引用在正文里长得一模一样。因此 `build_prompt` 同时交回 `sources`（带编号）与 `messages`，
   两处用同一个 `len(sources) + 1`，调用方不得自己再 enumerate 一遍。截断后重编号是**稠密的
   1..k**，不留悬空角标：留原号会让模型引用一个从没见过的 `[7]`，而那是答案里唯一可数的东西。
4. **token 是估算，且方向是少发。** 逐块估算对拼接后的真值只会**高估**（切开会打断
   ASCII 连续段，`ceil(a/4)+ceil(b/4) >= ceil((a+b)/4)`），与唯一估算器对中文高估
   1.2-1.6 倍同一取向——宁可少给一条引用，不可撑爆上游。因此本模块**不**声称拼出的提示
   落在预算内，只声称「按 `ESTIMATOR_V1` 的量法它落得下」。真词表接入时只换
   `estimate_token_count`，这里的判据不用改。

指令文本里**不写来源条数**：那个数随收缩变化，写进去就要在循环里重算指令的 token，
把一遍的不等式变成不动点迭代。

弃流与 close 的责任不在这里，在 `llm/chat.py`；本模块只产消息元组。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from kb.llm.chat import ChatMessage, ChatRole

from ..chunking.tokens import estimate_token_count
from .outcome import AnswerCitation, RefusalReason

if TYPE_CHECKING:
    from collections.abc import Sequence

    from kb.services.retrieval.citations import Citation

#: 正文里的角标。`\d{1,3}` 而非 `\d+`：四位以上多半是年份或编号（`[2024]`），
#: 把它当角标判越界会让一个正常答案带上降级码。反向的漏判（模型真吐了 `[1000]`）
#: 只在来源数接近 1000 时可能发生，而 `rerank_top_n` 的上界远在那之前。
_MARKER_PATTERN = re.compile(r"\[(\d{1,3})\]")

#: 来源之间的分隔。空白在 `ESTIMATOR_V1` 下记 0，所以它不必逐条计入预算
_SOURCE_SEPARATOR = "\n\n"

#: 两条消息的角色标记与边界开销。「[n] 来源：」前缀**不**在这一项里——它逐条随正文一起估
#: （见 `source_block`），只计一次会让整块计数偏低。取 8 是估算而非精确值，方向与口径 4
#: 一致：多算几个 token 只会少发一条引用，不会撑爆上游。
_FRAMING_TOKENS = 8

_INSTRUCTION = (
    "你是企业知识库问答助手。只能依据下面给出的编号来源作答，不得使用来源之外的知识，"
    "不得编造来源。\n"
    "引用某条来源的句子末尾标注其编号，形如 [2]；一句话可以带多个编号。\n"
    "如果来源不足以回答，直接说明知识库里没有找到相关内容，不要道歉式套话，也不要猜测。\n"
    "回答语言与问题语言一致。"
)


def refusal_text(reason: RefusalReason) -> str:
    """拒答话术。**半截正文不走这里**（`stream_aborted` 不在 `SPOKEN_REFUSALS` 里）。

    写成函数而不是常量表，是为了让「新加一个码但忘了给话术」在类型检查期就红：
    参数没有默认值，且每一条都显式列出——`dict` 少一个键只会得到 `KeyError`，
    而那发生在运行时的拒答分支里，正是最不容易被测试覆盖到的位置。
    """
    if reason is RefusalReason.NO_RELEVANT_SOURCES:
        return "知识库里没有找到与这个问题相关的内容。"
    if reason is RefusalReason.ALL_CITATIONS_DROPPED:
        return "找到了可能相关的内容，但你没有查看它们的权限，因此无法作答。"
    if reason is RefusalReason.CONTEXT_OVERFLOW:
        return "这个问题太长，超出生成时可用的上下文预算，请精简后重问。"
    if reason is RefusalReason.MODEL_EXHAUSTED:
        return "生成服务暂时不可用，以下来源可供自行查阅。"
    if reason is RefusalReason.STREAM_ABORTED:
        # 正常路径下调用方不会走到这里（那一档交的是真正文）。留这一支是为了让上面的
        # 「每条都显式列出」成立，也挡住将来有人把 stream_aborted 挪进 SPOKEN_REFUSALS 时
        # 拿到一个空串正文。
        return "回答在生成过程中被打断了，以上是已经生成的部分。"
    raise ValueError(f"没有为拒答码准备话术：{reason}")  # pragma: no cover - 枚举新成员才会到


@dataclass(frozen=True)
class PromptPlan:
    """一次装配的产出：消息、带编号的来源，以及预算账。

    `overflow` 与 `has_sources` 是**两个**读法，别合成一个：前者只看脚手架（指令 + 问题），
    与传进来自几条来源无关；后者在「来源有但一条都装不下」时为假，而那时 `overflow` 是假。
    调用方（`answer.answer`）要拒 `context_overflow` 得两个都看——只看 `overflow` 会拼出一个
    零来源的提示交给模型，而指令刚说过「只能依据来源作答」，那就是让模型凭空编且带着降级。
    """

    messages: tuple[ChatMessage, ...]
    sources: tuple[AnswerCitation, ...]
    #: 被预算挤掉的来源条数。非零就是 `GenerationCode.CONTEXT_SHRUNK` 的触发条件
    dropped_count: int
    #: 拼完之后的估算值，含指令与问题
    estimated_tokens: int
    #: 指令 + 问题（零来源）就超预算
    overflow: bool

    @property
    def has_sources(self) -> bool:
        return bool(self.sources)


def source_block(citation: Citation, number: int) -> str:
    """一条来源的渲染：`[编号] 来源：` + 身份行 + 正文。

    编号印在块首把「照抄」变成了可能，不印就只能按出现顺序猜：截断后我们重排成稠密的
    1..k，而模型不知道第 3 条已经被丢掉，于是它写出的 `[4]` 在正文里与真引用长得一模一样，
    `dangling_markers` 只会把它报成一次幻觉引用。

    身份行带标题、章节路径与页码——模型要在答案里说「见第 3 页」，就只能靠这一行，
    IR 的页码不进提示就等于把引用页码变成编造。`kind` 不进：表格块的正文已经是
    渲染过的行，再冠一个 "table" 对模型没有信息量，白占预算。

    `[n] 来源：` 前缀是**逐条**带的，不只在拼装处写一次表头。分词器不是字符级的，一个只在
    表头出现过一次的词会带歪整块的计数；而那条计数就是引用预算的唯一闸。
    """
    details: list[str] = [citation.title]
    if citation.section_path:
        details.append(citation.section_path)
    pages = _page_caption(citation.page_start, citation.page_end)
    if pages:
        details.append(pages)
    head = f"[{number}] 来源：{' · '.join(details)}"
    return f"{head}\n{citation.text}"


def _page_caption(page_start: int | None, page_end: int | None) -> str:
    """页码口径来自 IR：从 1 开始，`None` 表示该格式没有页概念（见 parsing 层契约）。"""
    if page_start is None:
        return ""
    if page_end is None or page_end == page_start:
        return f"第 {page_start} 页"
    return f"第 {page_start}-{page_end} 页"


def dangling_markers(text: str, source_count: int) -> tuple[int, ...]:
    """正文里指向 `1..source_count` 之外的角标，升序去重。

    判据是「越界」而不是「模型有没有幻觉」——后者判不了。返回空元组是常态。
    误报方向是保守的：正文里出现一个四位以下的括号数字（少见的编号写法）会被报一次降级码，
    而**漏报**的代价是用户点一个不存在的引用。所以宁可多报。
    """
    found = {int(match.group(1)) for match in _MARKER_PATTERN.finditer(text)}
    known = set(range(1, source_count + 1))
    return tuple(sorted(found - known))


def build_prompt(
    question: str,
    citations: Sequence[Citation],
    *,
    budget: int,
) -> PromptPlan:
    """按 `chat_token_budget` 拼提示，装不下就从尾部丢来源。

    `budget` 必填且必须为正：它是 `ModelProfile.chat_token_budget`（派生属性，
    `max_context_tokens - max_output_tokens`）。传 0 或负数不是「不给预算」而是接错了线——
    那样会静默拼出一个零来源的提示，把每次问答变成 `context_overflow` 拒答。
    """
    if budget <= 0:
        raise ValueError(f"提示预算必须为正数，收到 {budget}")

    # 固定开销：指令 + 问题 + 消息封装。逐块算再相加，与来源同一口径（只会高估）
    fixed = estimate_token_count(_INSTRUCTION) + estimate_token_count(question) + _FRAMING_TOKENS
    taken: list[str] = []
    sources: list[AnswerCitation] = []
    spent = fixed
    for citation in citations:
        # 只算一次，块首印的编号与 sources 里的编号因此不可能分叉
        number = len(sources) + 1
        block = source_block(citation, number)
        cost = estimate_token_count(block)
        if spent + cost > budget:
            # 丢的是**尾段**而不是挑着丢：进来的次序就是相关性次序，跳过一条大的去装后面小的，
            # 会让模型看到第 7 条而看不到第 3 条——「前 k 条最相关」这个前提就此失效，
            # 而重排白做了。第一条就装不下时这里直接终止，`sources` 为空、`overflow` 为假，
            # 那是调用方要一并拒掉的另一种形状（见 `PromptPlan` 的 docstring）。
            break
        taken.append(block)
        spent += cost
        sources.append(AnswerCitation.numbered(citation, number))

    body = _SOURCE_SEPARATOR.join(taken)
    system_text = f"{_INSTRUCTION}{_SOURCE_SEPARATOR}{body}" if body else _INSTRUCTION
    messages = (
        ChatMessage(role=ChatRole.SYSTEM, content=system_text),
        ChatMessage(role=ChatRole.USER, content=question),
    )
    return PromptPlan(
        messages=messages,
        sources=tuple(sources),
        dropped_count=len(citations) - len(sources),
        estimated_tokens=estimate_token_count(system_text) + estimate_token_count(question),
        overflow=fixed > budget,
    )


__all__ = [
    "PromptPlan",
    "build_prompt",
    "dangling_markers",
    "refusal_text",
    "source_block",
]
