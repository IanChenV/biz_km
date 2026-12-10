"""`nodes.py` 的纯函数半边：预检、摘历史、折 facts、三处合并。

这些函数没有状态、没有时钟、没有 RPC，所以每一条断言都是「给定形状 → 给定读数」。它们住的
文件与节点用例分开，是因为四者都是**预算**：一条算错方向的预算不会报错，只会让该摘的历史没摘
（R7 的那次 502）、该留的结论被折掉（定案 14 的那次静默）。节点用例吃的是它们拼出来的增量，
看不出「量少了 3 个 token」这类**慢性的**低估——只有把量法本身单独钉住，低估才会在被依赖之前红。

`estimate_history` 三项各一条（正文 / 每条调用的名字与 args / 整份 tools 声明），且每条都配
同用例内的正对照：少算一项的形状与「历史本来就短」在读数上不可区分，只断「现在是多少」会把
一个恒等于 8 的实现放过去。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from kb.llm.toolcall import ToolCall, human_message, remove_message, system_message
from kb.services.agent.nodes import (  # 白盒：`_merge_codes` 不在 `__all__`，只在节点内部被消费
    _merge_codes,
    drop_by_id,
    estimate_history,
    fold_facts,
    merge_citations,
    merge_facts,
    shrink_history,
)
from kb.services.agent.reflow import json_shape
from kb.services.chunking.tokens import estimate_token_count
from kb.services.retrieval.citations import Citation
from stubs import assistant_with_calls


def _citation(chunk_id: int = 11, **overrides: Any) -> Citation:
    values: dict[str, Any] = {
        "document_id": 3,
        "version_id": 5,
        "ordinal": 0,
        "title": "差旅报销制度",
        "text": "市内交通费限额 100000 分",
        "kind": "text",
        "text_sha256": "a" * 64,
    }
    values.update(overrides)
    return Citation(chunk_id=chunk_id, **values)


@dataclass(frozen=True, slots=True)
class _Carrier:
    """一条 `tool_calls` 装的是 `ToolCall` **对象**的历史条目。

    为什么要自己造：`AIMessage` 会把传进去的 tool_calls 规范化成 dict，所以 langchain 类型永远
    喂不出对象形状——而 `call_parts` 的两个读者之一（`estimate_history`）同时可能碰到两种形状，
    因为 `AssistantTurn.calls` 是 `ToolCall` 实例。不造假对象就只能测 dict 那一支，另一支
    「遇到对象就静默返回 None」的旧写法不会被任何用例抓到（`state.py:call_parts` 的自述）。
    """

    content: str = ""
    tool_calls: tuple[Any, ...] = ()


# ---------------------------------------------------------------- 1. estimate_history


def test_the_body_of_every_message_is_counted() -> None:
    """正文按**文本**计，封装按**每条消息**计，两个成本分开且都可算。

    两对断言挡两种塌法：同条数不同正文（只数 `len(messages)` 的实现会让这一对相等），
    以及同正文不同条数的差值恰好是「一条消息的封装 + 那一条的正文」。那个 8 是
    `nodes._FRAMING_TOKENS_PER_MESSAGE`，这里写死字面量而**不 import 常数**：import 过来的话，
    「有人把封装成本调成 0」会让夹具跟着变小、用例照样绿，而 0 封装正是低估历史的那一型。
    它与 `prompt._FRAMING_TOKENS` 同值但刻意分开定义（一个是消息封装、一个是整张提示的骨架）。
    """
    one = estimate_history([human_message("甲")], [])
    same_text_more_chars = estimate_history([human_message("差旅报销的机票舱位标准是什么")], [])
    two = estimate_history([human_message("甲"), system_message("乙")], [])

    assert same_text_more_chars > one
    assert two - one == 8 + estimate_token_count("乙")


def test_a_tool_call_costs_its_name_and_its_arguments() -> None:
    """模型点的那次调用**不在 content 里**——只数正文就会把一轮并行调用估成一条空消息。

    判据取差值而不是绝对值：`assistant_with_calls([...])` 与 `assistant_with_calls([])` 的
    `content` 同为空串（构造默认），所以两次读数之差恰好是「名字 + args」的成本。正对照是
    那条差值必须等于 `estimate_token_count` 对名字与 `json_shape(args)` 的逐条相加——把
    `json_shape` 换成 `str(args)` 会让差值变小（单引号与 `True` 不是 JSON），而方向应当是
    **高估**：高估的代价是早摘一轮历史，低估的代价是一次 502。
    """
    quiet = assistant_with_calls([])
    loud = assistant_with_calls([("kb_search", {"query": "差旅报销标准"}, "call-1")])

    delta = estimate_history([loud], []) - estimate_history([quiet], [])

    assert delta == estimate_token_count("kb_search") + estimate_token_count(
        json_shape({"query": "差旅报销标准"})
    )
    assert delta > 0


def test_the_tool_declarations_are_counted_every_hop() -> None:
    """整份 `tools` 入 estimate：三份 schema 描述是每发都带的固定开销。

    只估消息的实现会在「工具多」的那一档先漏判——漏判的那一次就是
    `Action.SHRINK_CONTEXT` 直接上抛的那一次。正对照是空清单那条基线，它同时也是
    「加一个工具会让预检变严」的可算依据。
    """
    one = {"type": "function", "function": {"name": "kb_search", "description": "检索知识库"}}
    two = {"type": "function", "function": {"name": "expense", "description": "查询报销台账"}}
    baseline = estimate_history([human_message("甲")], [])

    assert estimate_history([human_message("甲")], [one]) > baseline
    assert estimate_history([human_message("甲")], [one, two]) > (
        estimate_history([human_message("甲")], [one])
    )


def test_key_order_and_call_shape_do_not_move_the_estimate() -> None:
    """两条独立的「不该影响读数」：dict 的键序，以及 tool_call 是 dict 还是对象。

    键序那对钉的是 `json_shape` 排序——`str(dict)` 会让同一份参数因插入序不同估成两个数，
    而摘不摘历史就取决于上游恰好怎么拼 JSON。形状那对钉的是 `call_parts` 复用：只认 dict 的
    版本遇到 `ToolCall` 对象会静默算成 0，那条工具往返于是永远摘不掉（孤儿回灌，与「没摘」
    不可区分）。而对象那一支**必然**带 `MappingProxyType`（`ToolCall.__post_init__` 冻的），
    所以这一对同时是 `json_shape` 那个 `default` 钩子的锚——没有它，把对象形状喂进预检是
    一次 `TypeError`，不是一次低估。
    """
    first = assistant_with_calls([("kb_search", {"query": "甲", "top_k": 3}, "call-1")])
    second = assistant_with_calls([("kb_search", {"top_k": 3, "query": "甲"}, "call-1")])
    object_shape = _Carrier(
        tool_calls=(
            ToolCall(call_id="call-1", name="kb_search", arguments={"query": "甲", "top_k": 3}),
        )
    )

    assert estimate_history([first], []) == estimate_history([second], [])
    assert estimate_history([object_shape], []) == estimate_history([first], [])


def test_an_opaque_argument_value_is_measured_not_fatal() -> None:
    """预检没有把一次正常调用炸成 500 的权力：认不出的取值折成文本继续量。

    `select` 只交付声明过的标量，所以容器 / 集合 / 自造对象走到这里本身就是上游的意外。
    抛 `TypeError` 的下场不是「这条估不准」，而是整个 `decide` 节点失败、一次问答 500——
    与 `call_key` 宁可让键变难看也不抛是同一条取舍。正对照：同一个形状与它的 `str` 估得一样大，
    也就是这一支确实**量了**而不是被跳过（跳过的实现会让这条与 `args={}` 同分）。
    """

    class _Opaque:
        def __str__(self) -> str:
            return "一个不能被 JSON 编码的取值"

    with_opaque = estimate_history(
        [assistant_with_calls([("kb_search", {"note": _Opaque()}, "call-1")])], []
    )
    with_text = estimate_history(
        [assistant_with_calls([("kb_search", {"note": "甲"}, "call-2")])], []
    )

    assert with_opaque > estimate_history([assistant_with_calls([])], [])
    assert with_opaque != with_text


# ---------------------------------------------------------------- 2. shrink_history


def test_shrinking_says_truncated_only_when_it_actually_removed() -> None:
    """码与动作同源：摘掉了才发 `tool_output_truncated`，没摘就不发。

    反过来（发码但没摘）会让看板显示截断而历史照涨，且下一拍仍超限、再发一次码——运维读到的是
    「一直截不断」。没摘的那一支正对照同时钉住容器是 tuple：节点把返回值直接放进
    `{"messages": [...]}` 之前的合并链里。
    """
    quiet = [human_message("甲"), system_message("乙")]
    round_one = assistant_with_calls([("kb_search", {"query": "甲"}, "call-1")])

    assert shrink_history(quiet) == ((), ())
    removals, codes = shrink_history([human_message("甲"), round_one])
    assert len(removals) == 1
    assert codes == ("tool_output_truncated",)


# ---------------------------------------------------------------- 3. drop_by_id


def test_dropping_targets_the_id_not_the_content() -> None:
    """按 id 摘，不按相等摘。

    两条内容逐字相同的消息（模型连续两次问同一个 query 是真形状）里摘一条，另一条必须留下——
    按相等过滤会多摘一条，而多摘的那条**没有对应的 tool 回灌**，形状与 R6 那条「下一发 400」
    相同。判据是长度差 1 加「被摘的那个 id 不在结果里」，另一条同内容消息仍在。
    """
    twin_a = human_message("同样的问题")
    twin_b = human_message("同样的问题")
    assert twin_a.id != twin_b.id  # 实测：langchain 给自造消息分配不同的 `lc_<uuid>`

    kept = drop_by_id([twin_a, twin_b], (remove_message(twin_a),))

    assert len(kept) == 1
    assert kept[0].id == twin_b.id


def test_nothing_to_drop_still_hands_back_a_fresh_list() -> None:
    """空摘除返回**新的 list**：恒等于 输入对象 会让节点把状态里的列表原样交出去。

    `add_messages` 一侧对容器类型挑剔（tuple 被当成一条消息包起来），所以这一支既要「内容相同」
    也要「类型是 list」，且不能是同一个对象——节点随后会 append/拼接，就地改状态里那份就是
    修改入参（本仓的不可变性规矩）。
    """
    given = (human_message("甲"),)

    result = drop_by_id(given, ())

    assert type(result) is list
    assert result is not given
    assert result == list(given)


# ---------------------------------------------------------------- 4. fold_facts


def test_the_greedy_prefix_pays_one_newline_between_kept_lines() -> None:
    """`+1` 只在**已有保留行**时计：N 行配 N-1 个换行，第一条不带隐藏开销。

    边界成对：limit=5 时 ("aa","bb") 全留（2 + 3 = 5，`>` 才拒），limit=4 时第二条装不下。
    只测一侧测不出 `>=` 与 `>` 写反——写反的那一版会「少留一行且发一个没人期待的码」。
    """
    assert fold_facts(["aa", "bb"], limit=5) == (("aa", "bb"), ())
    assert fold_facts(["aa", "bb"], limit=4) == (("aa",), ("facts_truncated",))


def test_three_shapes_that_would_silently_lie() -> None:
    """三种「看着正确」的坏读法各挡一条。

    - 三行装两行：保留的是**前缀**且发码，不是「取中间两行」也不是丢弃全部；
    - 单行就超限：折成**空集**而不是半个字符串——半个「机票超」读起来像一条完整判定；
    - 空行保留而不是过滤：facts 的行由 `tools/facts.py` 自己渲染，出现空行是渲染坏了，
      被预算函数洗成「没这条」就把一个 bug 降级成一次静默丢行。
    """
    assert fold_facts(["aa", "bb", "cc"], limit=5) == (("aa", "bb"), ("facts_truncated",))
    assert fold_facts(["很长的一行判定结论"], limit=3) == ((), ("facts_truncated",))
    assert fold_facts(["", "甲"], limit=2) == (("", "甲"), ())


def test_the_facts_gate_never_emits_the_prompt_gate_code() -> None:
    """工具侧只发 `facts_truncated`，**永不**发 `facts_dropped`（定案 14）。

    两个码指两个旋钮：前者调 `agent_facts_max_chars`，后者是 prompt 预算挤掉、要调的是
    生成侧的来源数。混起来的结果是「看板有降级但没人知道该修哪」。判据取极限形态：
    把 limit 压到 1 让每一条都装不下，那时唯一在场的码必须是 truncated。
    """
    _, codes = fold_facts(["判定行", "明细行"], limit=1)

    assert codes == ("facts_truncated",)
    assert "facts_dropped" not in codes


# ---------------------------------------------------------------- 5. 三处合并


def test_citations_merge_by_chunk_identity_and_keep_the_first_object() -> None:
    """按 `chunk_id` 首见去重，保留**先来那一个对象**。

    身份不是 `text_sha256`：同一份政策挂在两个章节下时正文相同而 `ordinal` / 页码不同，
    按正文去重会把两条不同页码的来源折成一条——那是引用页码的静默错误。所以第二条用例反过来：
    同 id 不同正文时留下的是先来那条（`is` 判引用同一性，不是判内容相等）。
    """
    same_text = _citation(chunk_id=11, text_sha256="a" * 64)
    other_block = _citation(chunk_id=12, text_sha256="a" * 64)
    assert merge_citations((same_text,), (other_block,)) == (same_text, other_block)

    rewritten = _citation(chunk_id=11, text="改过正文")
    merged = merge_citations((same_text,), (rewritten,))

    assert len(merged) == 1
    assert merged[0] is same_text


def test_facts_merge_by_literal_text() -> None:
    """facts 按**字面行**去重：两次查询返回同一条结论就只说一次。

    判据不取 hash 也不取前缀——「标准是 500 元」与「标准是 500 元（含税）」是两条不同的判定，
    按前缀去重会把后者当重复丢掉，而后者才是超标计算引用的那一句。
    """
    assert merge_facts(("标准是 500 元",), ("标准是 500 元", "标准是 500 元（含税）")) == (
        "标准是 500 元",
        "标准是 500 元（含税）",
    )
    assert merge_facts((), ("只有后一批",)) == ("只有后一批",)


def test_codes_merge_order_preserving_and_deduplicated() -> None:
    """降级码合并保序去重：`degraded_codes` 的次序是**发生次序**，看板按它读第一条降级原因。

    `set` 会打乱它，`list(existing) + list(added)` 会重复计数（同一码出现两次会被读成两次
    降级）。空的一侧也要跑：`_merge_codes((), ())` 必须是空 tuple 而不是 None——节点把它
    原样写进状态增量，`AnswerOutcome` 的构造期对 `degraded_codes` 只收序列。
    """
    assert _merge_codes(("a", "b"), ("b", "c")) == ("a", "b", "c")
    assert _merge_codes((), ()) == ()
    assert _merge_codes(("a",), ("a", "a")) == ("a",)
