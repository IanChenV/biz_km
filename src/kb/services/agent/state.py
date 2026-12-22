"""图状态：一个 frozen 累加器，加唯一一个带 reducer 的 `messages` 通道（定案 6）。

LangGraph 的节点返回「状态增量」，这与本仓的不可变性规矩正面冲突。解法不是把增量攒成可变
对象，而是把冲突面收到最小：**只有 `messages` 需要合并语义**（框架要求它是带 reducer 的那一个
通道），其余字段全是整值替换——节点返回新值，旧值由 `dataclass_replace` 式的重建留档，任何
一处「顺手 `state.used += 1`」在结构上写不出来（frozen + slots）。

六条会让状态**静默**说假话的接口事实，都在这条链上（全部本机实测，langgraph 1.3.0，
`/tmp/probe_chan*.py`，2026-12-10；不是印象）：

1. **`add_messages` 是按 id 合并，不是追加。** 同 id 覆盖、删除**只能**靠 `RemoveMessage`
   （实测：四条历史里发两条 `RemoveMessage(id=…)`，结果真的只剩两条，被摘的 id 不再在场）。
   于是「摘掉最旧的一轮工具往返」若写成返回一个更短的列表，是一个**看起来完全正确、实际
   什么都不删**的无效动作——历史照涨，R7 的预算闸形同虚设，而 `remove_oldest_round` 的返回值
   类型是 `tuple[MessageRemoval, ...]` 这件事本身就是防线。
   注意「缺 id 自动补」这句官方说法对**工具调用**不成立：实测 `tool_calls` 里缺 `id` 直接
   `TypeError`，给了 `id=""` 就原样带进 body（见 `toolcall.py` 的实测第 3 节）。
2. **给 `messages` 通道传 tuple 会炸，且炸点不在我们这边。** 实测 `add_messages` 先做
   `if not isinstance(right, list): right = [right]`——tuple 不是 list，于是
   `(AIMessage, ToolMessage)` 被包成**一个元素**，再往下 `convert_to_messages` 把那个内层
   tuple 当成 `(role, template)` 对，报 `TypeError: unhashable type: 'AIMessage'`。报错指向
   langchain 而不是我们的返回语句，所以节点侧一律 `list(...)`（`nodes.py` 的每一次
   `{"messages": ...}` 都是），并由用例钉住「更新字典里那个容器是 list」。
3. **未声明的 state 键被静默丢弃。** 实测节点返回 `{"not_in_schema": 1}` 之后什么都拿不到，
   所以字段名拼错不会报错，只会让下一步读到默认值——下面每个字段都有读者，加字段要连带加用例。
4. **`ToolCall` 的 `rejected` 必须另存。** 状态里的 `AIMessage` 是被 langchain 规范化过的
   （`assistant_message` 把被拒调用的 `args` 重写成 `{}`），从消息里读不回「这条是畸形 args」。
   不存 `pending` 的话，`tools` 节点分不出「工具本来就无必填参数」与「模型发的不是合法
   JSON」，`tool_arguments_rejected` 这个码就失去依据（② 实测表的第 4 行同一件事）。
5. **节点收到的是 schema 实例，不是字典。** 实测 `type(state).__name__ == "St"`，属性可直接读，
   没人写过的字段带着 dataclass 默认值在场。所以节点里写 `state.question` 是对的，
   而**图的出口不是节点**——见下一条。
6. **`.invoke()` 返回的字典只含「被写过的通道」，而「被写过」包含入口传进去的那些。** 实测：
   入口给 dict `{"messages": …}` 时，一个从没被任何节点写过的字段**不在**返回值里
   （`out["never"]` → `KeyError`）；入口给**完整实例**时，全部声明字段都在。
   这条决定了两件事：`graph.py` 的入口恒传 `AgentState` 实例（不是 dict），以及出口仍走
   `state_from_updates` 而不是 `out["citations"]`——因为后者在入口形状退化成 dict 时，
   最坏形状**不是报错而是 `.get()` 拿到 `None`**，读起来像「这轮没攒到引用」，与「用户确实
   没被召回到东西」不可区分。那是本模块最贵的一种错：它看起来是一条合法的空答案。

`deadline` 是**派生**属性而不是字段：写成两个字段（`deadline` 与 `budget_seconds`）就有两个真值
来源，节点若在某处重算一次 `started_at + budget`，两者会在长任务里分叉且都不报错。

`started_at` 存的是 `time.monotonic` 口径（与 `generation.complete` 的 `started_at` 同一个数），
不是墙上时钟——跨节点算的是「过了多久」，不是「现在是几点」。
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import Field, dataclass, field, fields
from typing import Annotated, Any

from langgraph.graph.message import add_messages

from kb.llm.toolcall import AgentMessage, MessageRemoval, ToolCall, remove_message
from kb.services.generation.outcome import AnswerOutcome
from kb.services.retrieval.citations import Citation

from .outcome import ToolTrace

#: `evaluate` 节点的结论，也是它写进状态 `route` 通道的三个取值之一。
#: 写成模块常量而不是枚举：状态要能被 `.invoke()` 的返回值原样带出来，而那个字典是给人读的。
ROUTE_DECIDE = "decide"
ROUTE_TOOLS = "tools"
ROUTE_COMPLETE = "complete"

#: 去重键里工具名与规范化 args 的分隔符。工具名过 `gate.NAME_PATTERN`（不含换行），
#: 规范化后的 JSON 也不含裸换行（`separators` 去掉全部空白），所以这一列把两个来源隔开且不会
#: 被任何一方伪造出「第二个键」。
KEY_SEPARATOR = "\n"


def call_key(name: str, arguments: Mapping[str, object]) -> str:
    """一次工具调用的去重键：`(tool, args)`，其中 args 先做 **JSON 规范化**。

    规范化不是美学：模型完全可能两轮发出语义相同、字节不同的参数（键序不同、多一个空格），
    不做规范化的话去重闸对这种重复**永不命中**，表现是「静默多烧一次上游调用与一份钱」，
    而 `duplicate_tool_call` 这个码看起来像没生效。

    `sort_keys=True` 折平键序，`separators` 折平空白，`ensure_ascii=False` 让中文按原字符入串
    （与摘要无关，只是少一层转义歧义）。`repr` 兜底挡的是不可 JSON 化的值：`select` 只交付
    声明过的标量，走到这里出现容器是上游的意外，宁可让键变得难看也不要在这里抛 `TypeError`——
    去重是省钱的闸，它不该有把一次正常调用炸成 500 的权力。

    兜底那一支**带上值**而不是只带键名：只按键名折会让 `{"x": 一个集合}` 与 `{"x": 另一个集合}`
    得到同一个键，于是第二次那次**语义不同**的调用被误判成重复而被拒——那是比漏判更难查的形状
    （漏判多烧一次钱，误判是「查了却说没查」）。带 `!r` 就足够可分，且仍然不抛。

    **先 `dict(arguments)` 再 dumps，这一手是承重的**（2026-12-10 本机实测）：`ToolCall.arguments`
    是 `_freeze` 的产物，顶层恒为 `MappingProxyType`，而 json 的 C 编码器**不认** mappingproxy
    （`TypeError: Object of type mappingproxy is not JSON serializable`）。不转就直接把唯一
    的真实调用者（`reflow.run_one`）永远送进兜底分支，于是「JSON 规范化」只是一句写在 docstring
    里的话，而线上跑的是 `repr` 那一条。两条分支都保键序稳定，所以 dedup **今天不会错**——
    错的是「用例吃 dict、生产吃 proxy，两侧算出不同的键」：`tests/test_agent_state.py` 那几条
    按 dict 断的用例因此全在测一条没有生产调用者的路径。顶层浅拷贝就够，嵌套值仍是 mappingproxy
    时（`select` 今天交付不出）照旧落进兜底分支，那是那条分支本来的用途。
    """
    try:
        payload = json.dumps(
            dict(arguments), sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
    except (TypeError, ValueError):
        payload = repr(sorted(f"{key}={value!r}" for key, value in arguments.items()))
    return f"{name}{KEY_SEPARATOR}{payload}"


@dataclass(frozen=True, slots=True)
class AgentState:
    """一次问答的累加器。

    每个字段都有一个明确的读者，没有一个是「先留着」：

    - `messages`：决策步的对话历史（框架通道，唯一被合并的字段）。
    - `question`：用户原句。`complete` 要的正是它，而**不是**最后一条 human 消息——历史被摘过
      之后那条可能已经不是问句了。
    - `pending`：本轮待执行的 `ToolCall`（含 `rejected` 标记，见模块 docstring 第 4 条）。
    - `tool_calls_used`：配额按**条数**计而不是按轮数（一轮并行返回 2 个就烧 2 个）。
    - `steps`：我们自己数的节点执行次数。`recursion_limit` 在节点内读不到（① 实测：
      `config["recursion_limit"]` 是 KeyError，默认值还是个哨件），所以软闸只能自己数。
    - `citations` / `facts`：两条链攒下的证据，最终交给 `build_prompt`。**决策历史与最终装配
      是两次装配**（定案 1）：这里攒的是「跨轮累加的产物」，不是「发给模型的历史」。
    - `codes`：跨轮攒下的降级码，进 `complete(..., prefilled_codes=...)`。
      **起点不必是空**——装配期就已成立的证据（今天唯一的来源是「配置里某台 MCP 没连上」）由
      `AgentNodes.new_state` 种在这里。于是「状态里有码」不等于「某个节点发过码」，而零证据拒答
      那一支也因此带得出它（那一支不经过任何节点级 `fold_codes`）。
    - `trace`：工具轨迹，`AgentOutcome.trace` 与审计行的唯一来源。
    - `seen`：去重键集合（`frozenset` 而不是 `set`：frozen 容器的浅拷贝语义更清楚）。
    - `started_at` / `budget_seconds`：整条图的墙钟预算，节点间判，过冲上界是一整次 `run_call`。
    - `route`：`evaluate` 的结论。存进状态是为了让「谁决定去 complete」在流模式里可数，
      而不是只活在一次条件边返回值里。
    - `answer`：`complete` 的产物。**`None` 有含义**：「收尾节点还没跑」。它是兜底闸的判据
      （`graph.py` 接住 `GraphRecursionError` 时读的就是这个），所以不能折进「codes 非空」之类
      的间接读法——那两处会在「超限但已产出答案」时分叉，而分叉的形状是把一条好答案重烧一遍。
      这个字段是今天**唯一**一个 `None` 合法的通道，因此它在 `state_from_updates` 里缺席时
      还原成 `None` 而不是空值：与 `citations` 那条「缺席不等于空」的读法刻意相反，
      因为这里的缺席恰好**就是**那个事实。
    """

    messages: Annotated[list[AgentMessage], add_messages] = field(default_factory=list)
    question: str = ""
    pending: tuple[ToolCall, ...] = ()
    tool_calls_used: int = 0
    steps: int = 0
    citations: tuple[Citation, ...] = ()
    facts: tuple[str, ...] = ()
    codes: tuple[str, ...] = ()
    trace: tuple[ToolTrace, ...] = ()
    seen: frozenset[str] = frozenset()
    started_at: float = 0.0
    budget_seconds: float = 0.0
    route: str = ""
    answer: AnswerOutcome | None = None

    @property
    def deadline(self) -> float:
        """预算到期的 `monotonic` 时刻。派生而不是字段（见类 docstring）。"""
        return self.started_at + self.budget_seconds

    @property
    def has_pending_calls(self) -> bool:
        """本轮是否真的需要进 `tools` 节点。空 `pending` 直接收尾，不发一次空执行。"""
        return bool(self.pending)


#: `AgentState` 的字段表，模块级算一次。下面那个重建函数按它取默认值，因此**加字段不需要
#: 改函数体**——这正是要点：`state_from_updates` 若把默认值逐个字面量写一遍，新加一个字段而
#: 忘了在这里补一行，出口就会在缺席时抛 `KeyError`（或 `.get` 出 `None`），而那是一个只在
#: 「某个节点恰好没写这个通道」时才现形的间歇性故障。
_STATE_FIELDS: tuple[Field[Any], ...] = fields(AgentState)


def state_from_updates(updates: Mapping[str, object]) -> AgentState:
    """把 `.invoke()` 返回的那个字典还原成 `AgentState`。

    存在的唯一理由是模块 docstring 第 6 条：**缺席的通道不等于空值**。按字段表逐个
    `updates.get(name, <该字段的默认值>)`，于是「没写过」重建回它的默认值，而不是 `None`——
    对 `citations` / `facts` 这类元组字段，`None` 会让下游的 `len()` 与 `for` 直接 TypeError
    （炸得响，好），而对 `question` 这类 str 字段，`None` 会被 `str(None)` 静默接住变成
    `"None"` 进提示（炸不响，坏）。两种都挡在这一处。

    未知的键被忽略而不是报错：langgraph 自己就不接受未声明键（实测第 3 条），所以能出现在这里的
    键一定来自字段表；真出现别的东西说明框架换了语义，那种时候**忽略**也比在这里造一个
    没人读得懂的 `ValueError` 更稳（出口不是校验点，注册期与节点才是）。
    """
    values: dict[str, Any] = {}
    for entry in _STATE_FIELDS:
        if entry.name in updates:
            values[entry.name] = updates[entry.name]
    return AgentState(**values)


def remove_oldest_round(messages: Sequence[AgentMessage]) -> tuple[MessageRemoval, ...]:
    """摘掉**最旧的一轮工具往返**。

    一轮 = 一条带 `tool_calls` 的助手消息，加上它那些 `tool_call_id` 对上的工具消息。

    返回 tuple 而不是 list 是有意的：`add_messages` 对 tuple 的处理是「当成一条消息包一层」
    （模块 docstring 第 2 条），所以调用点必须显式 `list(...)`——把那个转换留在离框架最近的
    一行，而不是让这个函数替调用方决定容器类型。

    只摘**一轮**（不是「摘到装得下为止」）：调用点每步决策前只预检一次，一步摘一轮，配合
    `steps` 上限收敛。一次摘到底会把这一轮决策要参考的证据也清空，模型下一步只会重新发问，
    白烧配额。

    一轮 = 一条助手消息及其工具回灌，**不按条数**算：并行 tool_calls 的一条助手消息带 n 条工具
    消息，只发一条就摘一条的话，历史里的「孤儿工具消息」会让上游直接 400（`chat` 侧的 id 对应
    契约，同 R6）。

    找不到可摘的一轮就返回空——那是「问句本身就把预算吃完了」，摘无可摘。此时上抛让
    `SHRINK_CONTEXT` 走到 `ModelCallError` 是正确的：把它伪装成「历史正常，继续试」会让下一拍
    再撞一次同样的长度。
    """
    for index, message in enumerate(messages):
        calls = getattr(message, "tool_calls", None) or ()
        if not calls:
            continue
        victims = [message]
        ids = {call_parts(call)[0] for call in calls}
        ids.discard(None)
        for later in messages[index + 1 :]:
            if getattr(later, "tool_call_id", None) in ids:
                victims.append(later)
        return tuple(remove_message(victim) for victim in victims)
    return ()


def call_parts(call: object) -> tuple[str | None, str | None, object]:
    """从一条 tool_call 里取 `(id, name, arguments)`，兼容 dict 与对象两种形状。

    状态里的 `AIMessage.tool_calls` 是 dict（langchain 的规范化产物），而我们自己的
    `AssistantTurn.calls` 是 `ToolCall` 实例。两个读者（`remove_oldest_round` 取 id、
    `nodes.estimate_history` 取 name + args）都同时可能碰到两种形状，所以取法只写一遍——
    分成两个私有函数迟早漂移成两套判据，而只认 dict 的版本遇到对象会静默返回 `None`：
    于是那条工具消息摘不掉，历史里留下一条孤儿回灌，形状与「没摘」完全不可区分（R7）。

    返回的是**原始三元组**而不是摘要：`arguments` 可能是任意形状（上游撒谎时的字符串、
    我们解析过的字典），取值方自己决定怎么消费。`str | None` 的 `None` 恒等于「这条读不出」，
    调用方要么丢弃（`remove_oldest_round` 的 `discard(None)`）要么自己判缺形，
    不允许把 `None` 当空串拼进去。
    """
    if isinstance(call, Mapping):
        return _mapping_get(call, "id"), _mapping_get(call, "name"), call.get("args")
    return (
        _attribute_str(call, "call_id") or _attribute_str(call, "id"),
        _attribute_str(call, "name"),
        getattr(call, "arguments", None),
    )


def _mapping_get(call: Mapping[str, object], key: str) -> str | None:
    value = call.get(key)
    return value if isinstance(value, str) else None


def _attribute_str(owner: object, name: str) -> str | None:
    value = getattr(owner, name, None)
    return value if isinstance(value, str) else None


__all__ = [
    "KEY_SEPARATOR",
    "ROUTE_COMPLETE",
    "ROUTE_DECIDE",
    "ROUTE_TOOLS",
    "AgentState",
    "call_key",
    "call_parts",
    "remove_oldest_round",
    "state_from_updates",
]
