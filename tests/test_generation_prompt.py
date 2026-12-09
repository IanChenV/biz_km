"""提示装配：预算账、尾部收缩、编号同源，以及「装不下」与「没有来源」的分界。

这个模块的错**全都不报错**。拼出一个零来源的提示，模型照样回一段读起来很顺的话；
少算一个前缀，只是多塞一条来源；沿用检索原号，正文里的 `[3]` 与 `[1]` 长得一模一样。
所以下面每条用例都在断一个**结构后果**，不是断文本好不好看。

三条主线：

- 预算算的是**整块**（`[n] 来源：` + 身份行 + 正文）。只按 `citation.text` 计费的实现
  会在每一块上少算，形状与正确实现完全一样，只有 `dropped_count` 差一。
- 丢的是尾段。跳开一条大的去装后面小的，会让模型看到第 4 条而看不到第 2 条，
  「前 k 条最相关」这个前提失效，重排白做。
- 块首印的编号与 `sources` 里的编号来自同一个变量，截断后是稠密的 1..k。
"""

from __future__ import annotations

import pytest

from kb.llm.chat import ChatRole
from kb.services.chunking.tokens import estimate_token_count
from kb.services.generation.outcome import RefusalReason
from kb.services.generation.prompt import (
    _FRAMING_TOKENS,
    build_prompt,
    dangling_markers,
    refusal_text,
    source_block,
)
from kb.services.retrieval.citations import Citation

_WIDE_ENOUGH = 4096


def _source(**kwargs: object) -> Citation:
    payload: dict[str, object] = {
        "chunk_id": 101,
        "document_id": 11,
        "version_id": 21,
        "ordinal": 0,
        "title": "差旅制度",
        "text": "差旅报销需要提供发票原件与审批单。",
        "kind": "text",
        "text_sha256": "a" * 64,
        "section_path": "报销/差旅",
        "page_start": 3,
        "page_end": 4,
    }
    payload.update(kwargs)
    return Citation(**payload)  # type: ignore[arg-type]


def _fixed(question: str) -> int:
    """指令 + 问题 + 封装的固定开销，从**空来源装配**的账里反推。

    不去 import `_INSTRUCTION` 自己算一遍：那样这条辅助函数就与实现共用了同一个常量表，
    改指令文本时两边一起动，用例照绿。空来源时 `system_text` 就是指令本身，
    所以 `estimated_tokens + _FRAMING_TOKENS` 正是 `fixed`。
    """
    return build_prompt(question, (), budget=_WIDE_ENOUGH).estimated_tokens + _FRAMING_TOKENS


def _cost(citation: Citation, number: int) -> int:
    return estimate_token_count(source_block(citation, number))


def test_the_identity_prefix_is_charged_for_every_source() -> None:
    """预算吃的是整块，不是正文。

    只按 `citation.text` 计费的实现能过掉这里除本条以外的每一条用例——它拼出的消息形状
    完全正确，只是每一块少算了 `[n] 来源：标题 · 章节 · 页码` 这一行。表现是提示超出上游
    窗口，而那发生在**触网之后**，正是要靠预算算术避免的那件事。
    """
    question = "差旅报销要什么材料"
    sources = [_source(title=f"制度{i}") for i in range(3)]
    block = _cost(sources[0], 1)
    text_only = estimate_token_count(sources[0].text)
    assert block > text_only, "前缀没有真实开销，这条用例就退化成恒真"

    # 够两块整块 + 一块正文：按整块算装得下 2 条，按正文算装得下 3 条
    budget = _fixed(question) + 2 * block + text_only
    plan = build_prompt(question, sources, budget=budget)

    assert [item.title for item in plan.sources] == ["制度0", "制度1"]
    assert plan.dropped_count == 1


def test_the_prompt_prints_the_number_a_source_will_be_cited_by() -> None:
    """截断后块首印的编号必须停在 k，且与 `sources` 的编号逐个对上。

    不印编号时模型只能按出现顺序猜，而它不知道第 3 条已被丢掉；沿用检索原号（留洞）同样是
    越界。两种实现都会产出一段「看起来正常」的正文，只有把提示里的标记与 `sources` 摆在一起
    比才看得出来。反向对照就在同一用例末尾：真越界时 `dangling_markers` 必须报。
    """
    question = "报销时限"
    sources = [_source(title=f"制度{i}", text=f"正文{i}") for i in range(4)]
    head = _fixed(question) + _cost(sources[0], 1) + _cost(sources[1], 2)
    plan = build_prompt(question, sources, budget=head)

    system = plan.messages[0].content
    assert [item.number for item in plan.sources] == [1, 2]
    assert "[1] 来源：制度0" in system
    assert "[2] 来源：制度1" in system
    assert "[3]" not in system and "[4]" not in system
    assert dangling_markers("按制度走 [1]，另见 [2]。", len(plan.sources)) == ()
    # 正对照的另一侧：沿用检索原号就是越界，判据得认出来
    assert dangling_markers("按制度走 [1]，另见 [3]。", len(plan.sources)) == (3,)


def test_shrinking_drops_the_tail_instead_of_reaching_around() -> None:
    """第二条很大时必须就此终止，不许跳过它去装第三、四条。

    贪心装箱（先装大的再试小的）在这种形状上会多塞两条内容更弱的来源，而提示里看不出区别——
    正文通顺、编号稠密、`dropped_count` 也自洽。坏掉的只有「前 k 条最相关」这个前提，
    而那是重排花力气换来的唯一东西。
    """
    question = "报销范围"
    small = _source(title="短句0", text="正文")
    huge = _source(title="超长制度", text="很" * 60)
    sources = [
        small,
        huge,
        _source(title="短句2", text="正文"),
        _source(title="短句3", text="正文"),
    ]

    # 预算正好够第 1 条 + 第 3 条，但绝不够第 2 条
    budget = _fixed(question) + _cost(small, 1) + _cost(sources[2], 3)
    plan = build_prompt(question, sources, budget=budget)

    assert [item.title for item in plan.sources] == ["短句0"]
    assert plan.dropped_count == 3
    for title in ("超长制度", "短句2", "短句3"):
        assert title not in plan.messages[0].content


def test_a_question_over_budget_is_never_answered_by_dropping_sources() -> None:
    """收缩的是引用，不是问题。问题超预算时 `overflow` 必须为真，且问题原样保留。

    「截掉半截问题再问」是这一支最像样的误修：答案会看起来正常而指向另一个问题，
    而库里留下的 `content` 与用户实际问的东西从此对不上号。所以两半都要断——
    既断它被识别出来了，也断没人偷偷动过问题文本。
    """
    question = "这" * 200
    sources = [_source(title=f"制度{i}") for i in range(5)]
    plan = build_prompt(question, sources, budget=_fixed(question) - 1)

    assert plan.overflow is True
    assert plan.has_sources is False
    assert plan.dropped_count == 5
    assert plan.messages[1].content == question


def test_no_room_and_no_sources_are_two_different_shapes() -> None:
    """`overflow` 与 `has_sources` 不能合成一个旗标，三种形状要能分辨。

    合成一个的话，第 (2) 种（来源有但一条都装不下）会走「不超限」那一支，于是交出一个
    **零来源**的提示给模型，而指令刚说过「只能依据来源作答」——那就是让模型凭空编。
    """
    question = "报销时限"
    sources = [_source()]
    cost = _cost(sources[0], 1)
    base = _fixed(question)

    plenty = build_prompt(question, sources, budget=_WIDE_ENOUGH)
    first_block_too_big = build_prompt(question, sources, budget=base + cost - 1)
    scaffold_too_big = build_prompt(question, sources, budget=base - 1)

    assert (plenty.overflow, plenty.has_sources) == (False, True)
    assert (first_block_too_big.overflow, first_block_too_big.has_sources) == (False, False)
    assert (scaffold_too_big.overflow, scaffold_too_big.has_sources) == (True, False)
    assert first_block_too_big.dropped_count == 1


def test_a_non_positive_budget_is_rejected_before_any_assembly() -> None:
    """`budget=0` 不是「不给预算」而是接错了线。

    放过去会静默拼出一个零来源提示（`fixed > 0` 恒成立 ⇒ 每条来源都装不下），
    于是每一次问答都变成 `context_overflow` 拒答，而看起来像是知识库没内容。
    """
    for budget in (0, -1):
        with pytest.raises(ValueError, match="正数"):
            build_prompt("报销时限", [_source()], budget=budget)


def test_the_message_pair_is_system_then_user_with_the_question_verbatim() -> None:
    """两条消息、顺序固定、问题一字不改（含首尾空白）。

    角色顺序在部分网关上决定指令的权重；而 `strip()` 掉的问题会让 `content_sha256` 之外
    又多一处「用户说的与库里记的不一样」。正对照是指令确实在系统消息里——否则
    「只发了一条用户消息」这种实现也能过角色断言。
    """
    question = "  报销时限是多久  "
    plan = build_prompt(question, [_source()], budget=_WIDE_ENOUGH)

    assert [message.role for message in plan.messages] == [ChatRole.SYSTEM, ChatRole.USER]
    assert plan.messages[1].content == question
    assert plan.messages[0].content.startswith("你是企业知识库问答助手")
    assert estimate_token_count(plan.messages[0].content) > 0


def test_every_kept_block_survives_into_the_prompt_unchanged() -> None:
    """装配不重写正文，也不许把两块挤在同一行。

    加省略号、去换行、折叠空白都会让 `[n]` 指的文本在库里找不到——引用闸刚验过
    `text_sha256`，而答案里那句话的可信度取决于提示里那段是否与库里那段一致。
    另一半断言针对分隔符：两块粘连时第二个 `[2] 来源：` 落在上一块正文的行中，
    模型读不出一段引用的边界，而提示本身仍然逐字含有两个块（所以只断「包含」挡不住）。
    夹具里的正文不以 `[` 开头，这一点是这条判据成立的前提。
    """
    first = _source(title="制度0", text="第一行\n第二行  带空格")
    second = _source(title="制度1", text="另一段正文")
    plan = build_prompt("报销时限", [first, second], budget=_WIDE_ENOUGH)
    system = plan.messages[0].content

    assert source_block(first, 1) in system
    assert source_block(second, 2) in system
    assert first.text in system
    heads = [line for line in system.splitlines() if line.startswith("[")]
    assert [head.split(" 来源：")[0] for head in heads] == ["[1]", "[2]"]


def test_the_page_caption_follows_the_ir_page_convention() -> None:
    """页码从 1 起，`None` 是「该格式没有页概念」（md / txt / docx / xlsx）。

    把 `None` 渲染成「第 0 页」或「第 1-0 页」，模型就会在答案里写一个不存在的页码，
    而引用跳转据此指向页 0。`page_start is None` 时不看 `page_end`——那才是 IR 的锚点。
    反向对照是同一条里给了页码时必须出现「第 3 页」，否则「恒不渲染页码」也能过。
    """
    no_pages = source_block(_source(page_start=None, page_end=None), 1)
    single = source_block(_source(page_start=3, page_end=3), 1)
    span = source_block(_source(page_start=3, page_end=5), 1)
    headless_end = source_block(_source(page_start=None, page_end=5), 1)
    no_section = source_block(_source(section_path=None), 1)

    assert "页" not in no_pages
    assert "第 3 页" in single
    assert "第 3-5 页" in span
    assert "页" not in headless_end
    assert "报销/差旅" in source_block(_source(), 1)
    assert "None" not in no_section and no_section.count("来源：") == 1


def test_refusal_words_are_distinct_for_every_code() -> None:
    """五个码各说各的事：共用一句话术就把「权限不够」和「没找到」并成了一件事。

    两者的处置人不同（前者查 ACL，后者查知识库内容），运维看话术分派工单。
    `stream_aborted` 那一支正常路径走不到（交的是真正文），但它**必须在**：将来有人把它挪进
    `SPOKEN_REFUSALS` 时，拿到的该是一句话术而不是空串正文。
    """
    texts = [refusal_text(reason) for reason in RefusalReason]

    assert all(text for text in texts)
    assert len(set(texts)) == len(texts)
    assert "权限" in refusal_text(RefusalReason.ALL_CITATIONS_DROPPED)
    assert "没有找到" in refusal_text(RefusalReason.NO_RELEVANT_SOURCES)


def test_dangling_markers_only_reports_out_of_range_labels() -> None:
    r"""判据是越界，不是「模型有没有幻觉」。

    三个误报方向都要挡住：`[2024]` 这类四位编号不是角标（`\d{1,3}` 是刻意的）；
    重复引用同一个号只报一次并升序；`[0]` 不在 1..k 里，属于越界而不是「不算」。
    正对照是范围内的号必须一个都不报——否则「恒报」也能过前几条。
    """
    assert dangling_markers("见 [1] 与 [2]。", 2) == ()
    assert dangling_markers("发布于 [2024]，编号 [1]。", 2) == ()
    assert dangling_markers("", 2) == ()
    assert dangling_markers("没有角标的纯文本。", 0) == ()
    assert dangling_markers("[5] 和 [3] 还有 [5]。", 2) == (3, 5)
    assert dangling_markers("[0]", 2) == (0,)
    assert dangling_markers("[1]", 0) == (1,)


def test_the_kept_prompt_stays_inside_the_budget_it_was_given() -> None:
    """没超限的装配必须真的落在预算内——这是 SHRINK_CONTEXT 在这里执行的全部意义。

    判据本身是估算（`ESTIMATOR_V1` 对中文高估 1.2-1.6 倍），方向是少发；
    所以这条断的是「按我们的量法装得下」，不是「上游一定接受」。它挡的是反方向的手滑：
    把闸门写成 `>=` 或忘记累加 `fixed`，都会让拼出来的提示超过 `chat_token_budget`
    而零告警——线上表现是 400，且只在长答案的库上出现。
    """
    question = "报销时限与发票要求分别是什么"
    sources = [_source(title=f"制度{i}", text=f"正文内容{i}") for i in range(6)]
    for budget in (_fixed(question) + n for n in (1, 5, 20, 80, 200)):
        plan = build_prompt(question, sources, budget=budget)
        assert plan.estimated_tokens <= budget, budget
