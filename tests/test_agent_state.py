"""图状态：通道表、唯一的那个 reducer、去重键，以及「摘一轮」到底摘没摘掉。

`state.py` 的模块 docstring 列了六条本机实测的接口事实，本文件把其中最容易被人「顺手改回去」
的四条写成断言。最有价值的是第 3 节那两条**反证**：它们跑的是 `add_messages` 本尊，证明
「返回一个更短的列表」在合并语义下是一条**零删除**的无效动作——那条写法编译通过、类型正确、
测试若只断返回值就会全绿，而 R7 的预算闸从此形同虚设。

节点侧的行为（每一步写哪些键、容器是不是 list）归 `test_agent_nodes.py`；图的形状归
`test_agent_graph.py`。这里只测这一个模块自己的语义。
"""

from __future__ import annotations

from dataclasses import fields
from types import MappingProxyType
from typing import Annotated, ClassVar, get_args, get_origin, get_type_hints

import pytest
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langgraph.graph.message import add_messages

from kb.llm.toolcall import MessageRemoval, ToolCall
from kb.services.agent.state import (
    KEY_SEPARATOR,
    ROUTE_COMPLETE,
    ROUTE_DECIDE,
    ROUTE_TOOLS,
    AgentState,
    call_key,
    call_parts,
    remove_oldest_round,
    state_from_updates,
)

#: 声明通道的**字面清单**。不用 `len(fields(...)) == 14` 那种计数：计数挡不住「换掉一个字段」，
#: 而这里每一个都有读者（`AgentState` 的类 docstring 逐个点名），改名或漏掉都要红。
_DECLARED = [
    "messages",
    "question",
    "pending",
    "tool_calls_used",
    "steps",
    "citations",
    "facts",
    "codes",
    "trace",
    "seen",
    "started_at",
    "budget_seconds",
    "route",
    "answer",
]


def _round() -> list[BaseMessage]:
    """一轮真实的工具往返：助手发两个并行调用，回灌两条，中间夹一条无关消息。

    两个调用而不是一个，是为了让「孤儿工具消息」那个形状可测——若只发一条调用，
    「摘了一条助手消息但漏了回灌」与「全摘了」在条数上一样。
    """
    return [
        HumanMessage(content="差旅标准是什么", id="m-question"),
        AIMessage(
            content="",
            id="m-call",
            tool_calls=[
                {
                    "name": "kb_search",
                    "args": {"query": "差旅"},
                    "id": "call-1",
                    "type": "tool_call",
                },
                {
                    "name": "expense",
                    "args": {"period": "2026-12"},
                    "id": "call-2",
                    "type": "tool_call",
                },
            ],
        ),
        ToolMessage(content="第一段结果", tool_call_id="call-1", id="m-tool-1"),
        HumanMessage(content="（评估反馈）", id="m-feedback"),
        ToolMessage(content="第二段结果", tool_call_id="call-2", id="m-tool-2"),
    ]


def _reducer_of(name: str) -> object | None:
    """一个通道上挂的那个 reducer，没挂就是 None。"""
    hints = get_type_hints(AgentState, include_extras=True)
    annotation = hints[name]
    if get_origin(annotation) is not Annotated:
        return None
    for extra in get_args(annotation)[1:]:
        if callable(extra):
            return extra
    return None


# ---------------------------------------------------------------- 1. 通道表


def test_the_declared_channels_are_exactly_the_readers() -> None:
    """十四通道，逐名核对，且声明序与读者一一对应。

    加一个字段要连带加用例（`state.py` 模块 docstring 第 3 条：未声明的键被框架**静默丢弃**，
    所以「加了但没人读」与「加了但拼错名字」在这一层是同一种消失）。
    """
    assert [entry.name for entry in fields(AgentState)] == _DECLARED


def test_messages_is_the_only_channel_with_a_reducer():
    """合并语义只许出现在 `messages` 上（定案 6）。

    其余字段是整值替换，因此节点返回值里出现两个同名字段的不同版本时，**最后写的那个赢**，
    不会像 `citations` 若也挂 add 型 reducer 那样攒出跨轮重复的引用（那会直接顶掉
    「编号来自同一次装配」那条不变式）。这条断的是元数据形状，比读 docstring 硬。
    """
    reducers = {name: _reducer_of(name) for name in _DECLARED}

    assert reducers["messages"] is add_messages
    assert [name for name, reducer in reducers.items() if reducer is not None] == ["messages"]


def test_the_state_is_immutable_down_to_having_no_instance_dict() -> None:
    """frozen **且** slots：`state.steps = 5` 与 `state.__dict__["steps"] = 5` 都写不出来。

    只 frozen 不 slots 的话，「顺手改一下」仍然可以绕 identity map 走 `__dict__`——而 LangGraph
    的节点契约鼓励的就是这种「就地攒」的写法，这一层要挡的是它。
    """
    state = AgentState()

    with pytest.raises(Exception, match=r"cannot assign|read-only"):
        state.steps = 5  # type: ignore[misc]
    assert not hasattr(state, "__dict__")


def test_the_two_derived_reads_are_not_channels() -> None:
    """`deadline` 是派生属性：写成字段就有两个真值来源，长任务里必然分叉且零报错。"""
    state = AgentState(started_at=100.0, budget_seconds=30.0)

    assert "deadline" not in _DECLARED
    assert "has_pending_calls" not in _DECLARED
    assert state.deadline == 130.0
    assert state.has_pending_calls is False
    assert state.pending == ()


# ---------------------------------------------------------------- 2. 出口还原


def test_an_absent_channel_rebuilds_to_its_default_not_to_none() -> None:
    """实测事实 6 的处置：`.invoke()` 的返回字典只含被写过的通道。

    按 `.get(name)` 还原会把 `citations` 读成 `None`（下游 `len()` 直接 TypeError，炸得响），
    把 `question` 读成 `None` 再被 `str(None)` 接住变成 `"None"` 进提示（炸不响，坏）。
    这条断的是「缺席 → 默认值」，而 `answer` 那一支刻意相反（见下一条）。
    """
    rebuilt = state_from_updates({})

    assert rebuilt.question == ""
    assert rebuilt.citations == ()
    assert rebuilt.facts == ()
    assert rebuilt.codes == ()
    assert rebuilt.trace == ()
    assert rebuilt.seen == frozenset()
    assert rebuilt.steps == 0
    assert rebuilt.route == ""


def test_only_the_answer_channel_reads_absence_as_a_real_fact() -> None:
    """`answer is None` 的含义是「收尾节点还没跑」，它是兜底闸的判据，不能被空值惯例吞掉。

    因此「缺席还原成 None」对 `answer` 是**正确**语义，对其余通道是错误语义——两侧都要钉：
    把还原函数改成「缺席一律填空值」，`graph.py` 的 `last.answer is None` 就永远为假，
    超限那条分支从此把一条没答案的运行当成有答案，交出去的是一句空话而不是降级拒答。
    """
    assert state_from_updates({}).answer is None
    assert state_from_updates({"answer": None}).answer is None


def test_unknown_keys_are_ignored_rather_than_raised() -> None:
    """出口不是校验点（注册期与节点才是）。

    框架换了键语义时在这里造一个 `ValueError`，用户看到的是问答 500，而真正该修的那处
    在装配点——那句报错除了把故障搬晚一层之外不携带任何信息。
    """
    rebuilt = state_from_updates({"steps": 3, "not_in_schema": object()})

    assert rebuilt.steps == 3
    assert not hasattr(rebuilt, "not_in_schema")


# ---------------------------------------------------------------- 3. 摘历史（R7 的承重墙）


def test_removing_a_round_actually_shortens_the_channel() -> None:
    """正解：发 `RemoveMessage`，`add_messages` 真的把那三条摘掉了。

    跑的是 reducer 本尊而不是我们的返回值——`isinstance(…, MessageRemoval)` 那种断法
    在「返回更短列表」的实现下照样绿（那条根本没构造 MessageRemoval，但它也不报错）。
    断的是**结果**：剩下的 id 集里既没有助手消息，也没有两条回灌，而夹在中间的无关反馈留下。
    """
    history = _round()

    merged = add_messages(history, list(remove_oldest_round(history)))

    assert [item.id for item in merged] == ["m-question", "m-feedback"]


def test_returning_a_filtered_list_is_a_no_op_under_the_merger() -> None:
    """反证，本文件存在的主要理由：把「摘一轮」写成返回过滤后的列表，一条都不少。

    计划点名要跑这条变异（`把摘历史的 RemoveMessage 换成返回过滤后的列表`）。只断
    「函数返回了什么」的用例对两种写法都绿，因为过滤后的列表**看起来**就是摘完的样子。
    这一条要求同一份 reducer、同一种传法，长度不变——于是「返回更短列表」这个写法在本仓
    被证伪成一次静默零动作，而不是一种等价的替代实现。
    """
    history = _round()
    filtered = [item for item in history if not getattr(item, "tool_calls", None)]

    assert len(filtered) < len(history)
    merged = add_messages(history, filtered)

    assert [item.id for item in merged] == [item.id for item in history]


def test_a_round_is_assistant_plus_every_matching_tool_reply() -> None:
    """并行 tool_calls 的一条助手消息带 n 条工具消息：一轮就是 n+1 条，一条不许漏。

    漏摘回灌的后果是历史里出现**孤儿 tool 消息**（没有对应的 assistant tool_call），上游直接
    400，被 classify 成 `BAD_REQUEST → FAIL_FAST`——看起来像「模型抽风」，实际是我们摘了一半。
    夹在两条回灌之间的那条反馈消息不在本轮 id 集里，因此必须在场：按位置截断
    （「摘到第二条工具消息为止」）是这一族实现最自然的错法。
    """
    victims = remove_oldest_round(_round())

    assert [entry.id for entry in victims] == ["m-call", "m-tool-1", "m-tool-2"]
    assert all(isinstance(entry, MessageRemoval) for entry in victims)


def test_only_the_oldest_round_goes() -> None:
    """一步摘一轮，不是摘到底（`state.py` 的口径）：一次摘光会连本轮要参考的证据一起清掉。

    第二轮的助手消息与它的回灌必须原样在场——否则「摘历史」在两轮以上时退化成
    「清空工具历史」，模型下一步只会重新发同样的调用，白烧配额。
    """
    history = [
        *_round(),
        AIMessage(
            content="",
            id="m-call-2",
            tool_calls=[{"name": "order", "args": {}, "id": "call-9", "type": "tool_call"}],
        ),
        ToolMessage(content="订单", tool_call_id="call-9", id="m-tool-9"),
    ]

    victims = remove_oldest_round(history)

    assert [entry.id for entry in victims] == ["m-call", "m-tool-1", "m-tool-2"]


def test_a_history_without_tool_rounds_has_nothing_to_drop() -> None:
    """摘无可摘返回**空**而不是抛：那是「问句本身就把预算吃完了」，判据归调用点。

    上抛在这里是错的——`nodes.decide` 会把它当成一次普通的缩历史失败，而真实情况是
    「缩了也没用」，那条路要走 `SHRINK_CONTEXT → 装不下 → 拒答`，不是重试。
    """
    assert remove_oldest_round([HumanMessage(content="甲"), AIMessage(content="乙")]) == ()
    assert remove_oldest_round([]) == ()


def test_a_tool_reply_whose_id_is_not_in_the_round_survives() -> None:
    """`ids.discard(None)` 那一支的可见形状：读不出 id 的调用不会把无关回灌一起摘掉。

    这里喂的是**自有对象**而不是 `AIMessage`，因为实测 `AIMessage(tool_calls=[{"name", "args"}])`
    在 langchain 构造期就抛 `TypeError: tool_call() missing 1 required keyword-only argument:
    'id'`（② 实测第 3 节的同一件事，本文件重写时又炸出来一次）。所以「带 id 缺失的调用」这一支
    只能从非 langchain 形状进来——而 `call_parts` 兼容两种形状，正是为了那一处。

    反过来说更要紧：如果哪天有人嫌 `discard(None)` 多余而删掉它，`None in ids` 会让**所有**
    带 `tool_call_id=None` 的消息（合法的孤儿形状）被一起摘走。这条钉住「不摘」。
    """

    class AssistantWithoutCallId:
        id = "m-call"
        tool_calls = ({"name": "x", "args": {}},)

    class OrphanReply:
        id = "m-orphan"
        tool_call_id = "call-other"

    victims = remove_oldest_round([AssistantWithoutCallId(), OrphanReply()])

    assert [entry.id for entry in victims] == ["m-call"]


def test_an_idless_tool_call_cannot_even_be_constructed() -> None:
    """把上面那句「实测」留在代码里，而不是只写在注释里。

    它决定了 `remove_oldest_round` 的判据形状：状态里的助手消息**恒**带 id，所以
    `discard(None)` 挡的不是现网数据，而是「有人绕过 `assistant_message` 自己拼了一个 dict 塞进
    增量」这一类装配错误。用 TypeError 钉住它，是因为把它改成「允许缺 id」会连带改掉
    回灌方向的 id 对应契约（R6），那一处不在本文件的射程内。
    """
    with pytest.raises(TypeError, match="required keyword-only argument"):
        AIMessage(content="", id="m-x", tool_calls=[{"name": "x", "args": {}}])  # type: ignore[list-item]


# ---------------------------------------------------------------- 4. 去重键


def test_semantically_identical_arguments_get_one_key() -> None:
    """规范化是这条闸的全部效力：键序与空白不同 → 同一个键。

    不做规范化的话去重闸对这种重复**永不命中**，表现是静默多烧一次上游调用，
    而 `duplicate_tool_call` 这个码看起来像没生效。
    """
    assert call_key("kb_search", {"query": "差旅", "top_k": 3}) == call_key(
        "kb_search", {"top_k": 3, "query": "差旅"}
    )


def test_the_key_still_distinguishes_what_it_has_to() -> None:
    """反方向：折叠不能把不同的调用折成一个（只断上一条会把闸做成「一次调用只许发一次」）。

    中文按原字符入串（`ensure_ascii=False`），因此这里也顺带钉住「非 ASCII 值参与区分」——
    转义与不转义得到的键不同，一旦两侧写法不一致，去重就只对某一种语言生效。
    """
    base = call_key("kb_search", {"query": "差旅"})

    assert call_key("kb_search", {"query": "机票"}) != base
    assert call_key("expense", {"query": "差旅"}) != base
    assert call_key("kb_search", {"query": "差旅 "}) != base


def test_the_separator_cannot_be_forgeable_from_the_argument_values() -> None:
    """键里恰好一个分隔符：换行既不能来自工具名，也不能来自参数值。

    分隔符的作用是「把两个来源隔开」。若一个参数值里的 `\\n` 能原样进串，
    `("a", {"x": "b"})` 就能伪装成 `("a\\nx", …)` 的形状，去重键不再唯一对应一次调用。
    `json.dumps` 会把值里的换行转义成 `\\n` 两字符，工具名另有 `gate.NAME_PATTERN` 挡——
    这条断的是**结果**（恰好一个分隔符），而不是去信那两句说明。
    """
    forged = call_key("kb_search", {"query": f"a{KEY_SEPARATOR}b", "n": {"k": 1}})

    assert forged.count(KEY_SEPARATOR) == 1


def test_the_repr_fallback_still_separates_different_values() -> None:
    """兜底那一支带上值：两个**不同**的不可序列化参数不能得到同一个键。

    只按键名折的话，第二次那次语义不同的调用会被误判成重复而**被拒**——那是比漏判更难查的
    形状（漏判多烧一次钱，误判是「查了却说没查」）。这里用集合值触发 `TypeError` 分支。
    """
    first = call_key("t", {"x": {1, 2}})
    second = call_key("t", {"x": {3, 4}})

    assert first != second
    assert first.count(KEY_SEPARATOR) == 1


def test_the_real_caller_takes_the_json_branch_not_the_fallback() -> None:
    """`ToolCall.arguments` 是 `MappingProxyType`，它必须与等值 dict 算出**同一个**键。

    json 的 C 编码器不认 mappingproxy，不先 `dict(...)` 就每次都抛 `TypeError` 落进兜底分支——
    于是「JSON 规范化」只剩 docstring，线上跑的是 `repr` 那一条。两侧都保键序稳定，所以
    **去重今天不会错**，错的是上面的按 dict 断的用例全在测一条没有生产调用者的路径：
    改兜底分支的人看不见下面那两条断言变红。正对照是同一次调用直接给 dict。
    """
    proxy = MappingProxyType({"query": "差旅", "top_k": 3})

    assert call_key("kb_search", proxy) == call_key("kb_search", {"query": "差旅", "top_k": 3})
    assert call_key("kb_search", proxy) == 'kb_search\n{"query":"差旅","top_k":3}'


# ---------------------------------------------------------------- 5. 两种消息词汇的取值


def test_call_parts_reads_both_the_dict_and_the_object_shape() -> None:
    """状态里的 `tool_calls` 是 dict，我们的 `AssistantTurn.calls` 是实例，取法只许有一份。

    只认 dict 的版本遇到对象会**静默返回 None**，于是那条工具消息摘不掉，历史里留下一条
    孤儿回灌——形状与「没摘」完全不可区分（R7 的最坏形状）。
    """
    as_dict = {"id": "call-1", "name": "kb_search", "args": {"query": "x"}}
    as_object = ToolCall(call_id="call-1", name="kb_search", arguments={"query": "x"})

    assert call_parts(as_dict) == call_parts(as_object) == ("call-1", "kb_search", {"query": "x"})


def test_call_parts_reports_unreadable_as_none_and_never_as_an_empty_string() -> None:
    """`None` 恒等于「这条读不出」。

    把读不出折成空串的话，`remove_oldest_round` 的 `discard(None)` 就失去作用，而
    `estimate_history` 会把一个名字读不出的调用算成「长度 0」——两处都是**安静地少算**。
    """
    assert call_parts({"id": 7, "name": None}) == (None, None, None)
    assert call_parts(object()) == (None, None, None)
    assert call_parts({"name": "x"}) == (None, "x", None)


def test_a_call_object_with_only_an_id_field_is_still_readable() -> None:
    """`call_id` 与 `id` 两条取法：替身与真实值对象各带一种，漏一条就静默返回 None。"""

    class IdOnly:
        id = "call-9"
        name = "expense"
        arguments: ClassVar[dict[str, object]] = {}

    assert call_parts(IdOnly())[0] == "call-9"


def test_call_id_wins_over_id_when_a_shape_carries_both() -> None:
    """我们的值对象字段叫 `call_id`，langchain 的叫 `id`。

    两者都在场时（有人给 `ToolCall` 加了个 `id` 属性做兼容）取**自己的**那个：读回一个陌生的
    `id` 会让去重与摘历史对不上号，而这条优先级一旦反过来写就没人在测试里发现。
    """

    class Both:
        call_id = "ours"
        id = "theirs"

    assert call_parts(Both())[0] == "ours"


# ---------------------------------------------------------------- 6. 路由常量


def test_the_route_vocabulary_is_three_plain_strings() -> None:
    """路由值是字符串而不是枚举：它要原样穿过 `.invoke()` 的那个给人读的字典。

    三个值互不相同且与节点名同源（`graph.py` 直接用它们当节点名）——这条同时钉住
    「`route` 通道拼不出第四种值也不会与节点名分叉」，那是 `route_after_evaluate`
    的 fail-closed 分支唯一能被绕过的方式。
    """
    assert (ROUTE_DECIDE, ROUTE_TOOLS, ROUTE_COMPLETE) == ("decide", "tools", "complete")
    assert len({ROUTE_DECIDE, ROUTE_TOOLS, ROUTE_COMPLETE}) == 3


def test_the_reducer_probe_finds_a_reducer_on_the_channel_that_has_one() -> None:
    """判据本身要测：`_reducer_of` 恒返回 None 的话，第 2 节那条会变成假绿。

    `from __future__ import annotations` 之下 `AgentState.__annotations__` 里是字符串，
    必须走 `get_type_hints(include_extras=True)` 才拿得到 `Annotated[...]` 的那个 reducer——
    写成 `fields(AgentState).metadata` 或漏掉 `include_extras` 都会让解析静默变空。
    因此这里正着断一次「取到了」，而不是只在集合断言里顺带用一次。
    """
    assert _reducer_of("messages") is add_messages
    assert _reducer_of("steps") is None
