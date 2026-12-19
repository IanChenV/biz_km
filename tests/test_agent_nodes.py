"""`nodes.py` 的节点半边：构造闸、四份状态增量、收尾的账目。

`tests/test_agent_history.py` 钉的是这一层的**纯函数**（预检、摘历史、折 facts、三处合并），
`tests/test_agent_graph.py` 钉的是接线（拓扑、两个闸的换算、图的出口）。中间那一格——「一个节点
吃了一状态、吐了一份增量」——两边都不落在：图用例为了让 `recursion_limit` 那条兜底分支可达，
刻意用**空注册表 + 巨大预算 + 永不开流的 chat**，于是这层最容易写错的六件事在那里一条
都不会被执行到。
六件事按「写错会静默出错」排序：

1. `tool_calls_used` 只在 `dispatched` 时自增（479 行），`seen` 只在带键时并入（481 行）。
   把两者合成一个条件，会让「跑挂的那一次」要么白占额度、要么被永久禁掉重试。
2. 审计按 `trace[len(state.trace):]` 切（486 行）。切错不是报错而是**重写别人的行**——
   第二轮把第一轮那批再 `add_all` 一次，一次问答在库里留下双份工具调用。
3. 预检超预算时发的是 `RemoveMessage` 而不是过滤后的列表（417-418 行）。后者在
   `add_messages` 的合并语义下是一个**看起来正确、实际什么都不删**的无效动作（R7）。
4. 收尾的拒答归因只看 `_TOOL_CODES` 那三个码。把 `steps_exhausted` 也算进去，
   「模型自问自答烧完预算」就会被说成「报销系统没给东西」——一次错误归因比一次错误答案更难查。
5. `fold_facts` 排在 `has_evidence` **之前**。反序的话，一个被自己的预算折空的 facts 会照常
   开流生成，交出一条零事实的答案，而 `facts_truncated` 已经在账上了——读的人以为只是截断。
6. 生成起点是 `state.started_at + tool_seconds(trace)`。漏掉那一项就把工具耗时算进模型的
   `latency_ms`，看板上的「模型变慢了」其实是我们自己在等一个挂掉的网关。

构造闸（第 1 节）挡的是**装配点**而不是运行时：那些值今天全部来自 `Settings`，而
`agent_max_tool_calls=0` 与 `=None` 在 `quota_exhausted` 里的读法相反（前者关工具、后者 TypeError
在第一个节点上）。让坏配置在 `build_runner` 那一行就炸，报错才指得动运维改哪个 env 键。
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from langgraph.graph.message import add_messages

from kb.llm.call import CallChain
from kb.llm.policy import RetryPolicy, TimeoutPolicy
from kb.llm.toolcall import (
    ToolCall,
    ToolTurn,
    human_message,
    system_message,
    tool_message,
)
from kb.services.agent.context import ActorContext
from kb.services.agent.nodes import (
    DECISION_INSTRUCTION,
    PHRASE_NEEDS_MORE_EVIDENCE,
    AgentNodes,
)
from kb.services.agent.outcome import ToolTrace
from kb.services.agent.state import ROUTE_COMPLETE, ROUTE_DECIDE, AgentState, call_key
from kb.services.agent.tool import ToolExecutionError, ToolRegistry, ToolResult, ToolSpec
from kb.services.generation.outcome import GenerationCode, RefusalReason
from kb.services.retrieval.principals import PrincipalView
from stubs import (
    ChatChunk,
    ChatStub,
    DecisionStub,
    assistant_with_calls,
    assistant_with_text,
)


class _Sink:
    """只接 `add_all` / `flush` 的假 Session。真库那一份语义在 `test_agent_ledger.py`。"""

    def __init__(self) -> None:
        self.rows: list[Any] = []
        self.flushes = 0

    def add_all(self, rows: Any) -> None:
        self.rows.extend(rows)

    def flush(self) -> None:
        self.flushes += 1


class _NeverChat:
    """拒答分支开了流就是错：本文件三条拒答用例一条模型都不该烧。"""

    def __init__(self) -> None:
        self.opens = 0

    def stream(self, model: str, messages: tuple[Any, ...]) -> Iterator[object]:
        del messages
        self.opens += 1
        raise AssertionError(f"零证据的收尾不该开模型流，却开了：{model}")
        yield  # pragma: no cover


@dataclass(frozen=True, slots=True)
class _EmptyChain:
    """`models=()` 的链替身。

    真 `CallChain` **表达不出**这条形状——它自己的构造期就写着「调用链至少要有一个模型」。
    而 `_require_models` 判的是 `getattr(chain, "models", None)`，正是为了让装配点递进来的
    任何东西（P6 若换一个自己的链对象）都在同一道闸前被量一次。空链的下场不是报错在装配处，
    而是 `complete()` 取 `chain.models[0]` 时 IndexError——那时图已跑完、审计已落库。
    """

    models: tuple[str, ...] = ()


class _FakeTool:
    """一个注册得上的合法工具，能按用例注入「跑通」或「上游挂了」。

    `ToolExecutionError` 与 `ToolArgumentError` 在 `reflow._executed` 里的 `dispatched` **刻意
    相反**（前者发过上游、后者连 `select` 都没过），所以要分开注入：一个参数就够的替身会把
    「烧额度」与「进去重集」这两件事重新并成一个条件，而那正是 479 / 481 两行各自独立的意义。
    """

    def __init__(
        self,
        *,
        name: str = "kb_search",
        error: Exception | None = None,
        result: ToolResult | None = None,
    ) -> None:
        self.spec = ToolSpec(
            name=name,
            description="在知识库里检索与问题相关的段落",
            parameters={"query": {"type": "string", "description": "检索用的问题"}},
            required=("query",),
        )
        self.calls: list[dict[str, Any]] = []
        self._error = error
        self._result = result

    def run(self, arguments: dict[str, Any], actor: ActorContext) -> ToolResult:
        del actor
        self.calls.append(dict(arguments))
        if self._error is not None:
            raise self._error
        if self._result is not None:
            return self._result
        return ToolResult(
            model_text="标准：机票经济舱。",
            facts=("机票舱位标准：经济舱。",),
            codes=("business_data_simulated",),
        )


class _SlowTool(_FakeTool):
    """每跑一发就把共享钟往前拨一段——「真网关挂起」在替身级唯一的可注入形状。

    它覆写的是 `run` 而不是包一层新类：`_FakeTool.run` 已经负责记录 `calls`，而本用例的一条
    判据恰好是「工具**只被真打了一次**」。拨钟排在抛异常**之前**，因为挂起的语义是「时间过去了
    而没结果」；先抛后拨的话，第二发判点看到的还是零，第五道闸就永远到不了。
    """

    def __init__(self, *, burn: float, seconds: list[float], **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._burn = burn
        self._seconds = seconds

    def run(self, arguments: dict[str, Any], actor: ActorContext) -> ToolResult:
        self._seconds[0] += self._burn
        return super().run(arguments, actor)


def _actor(session: Any) -> ActorContext:
    return ActorContext(
        tenant_id=1,
        actor_user_id=7,
        principal_view=PrincipalView(user_id=7, refs=("user:7",), dept_ids=(), label_ids=()),
        request_id="req-nodes",
        session=session,
    )


def _nodes(*, tool: Any = None, session: Any = None, **overrides: Any) -> AgentNodes:
    """最小可用的节点集：预算给足、时钟恒 0，让每一条用例只动它自己那一个闸。

    `clock` 恒 0 而不是注入 `two_step_clock()`：`decide_turn` 与 `stream_chat` 都读它判超时，
    常量时钟让那些闸**永不**因为「时钟自己走到」而触发，本文件的超限只能由用例显式构造。
    要测「工具耗时从生成起点里扣掉」的那条改用例自己换一个常量非零时钟。
    """
    values: dict[str, Any] = {
        "registry": ToolRegistry([tool]) if tool is not None else ToolRegistry(),
        "actor": _actor(session if session is not None else _Sink()),
        "decision_client": DecisionStub([]),
        "decision_chain": CallChain(("decision",)),
        "generation_chain": CallChain(("answer",)),
        "chat": ChatStub({}),
        "retry": RetryPolicy(max_attempts=1, backoff_base_ms=1, backoff_cap_ms=1),
        # 工具那一跳的外环与 `retry` 同为「不重试」，且与它**不同源**：本文件要的是「一条用例只动
        # 一个闸」，而 `test_api_agent.py` 那发按 AST 比调用式的锚钉的是生产装配点，不是这里。
        "tool_retry": RetryPolicy(max_attempts=1, backoff_base_ms=1, backoff_cap_ms=1),
        "timeout": TimeoutPolicy(1.0, 1.0, 1.0, 10.0),
        "token_budget": 100_000,
        "max_tool_calls": 3,
        "max_steps": 14,
        "facts_max_chars": 4_000,
        "budget_seconds": 600.0,
        # 恒 0 的钟配上这一位，第五道「墙钟」闸在本文件里永不自己触发；
        # 要测它得让钟走到，见 `tests/test_agent_reflow.py` 里那两支
        "tool_timeout_seconds": 30.0,
        "clock": lambda: 0.0,
        "sleeper": lambda _seconds: None,
        "rng": lambda: 0.0,
    }
    values.update(overrides)
    return AgentNodes(**values)


def _trace_stub(**overrides: Any) -> ToolTrace:
    values: dict[str, Any] = {
        "step": 1,
        "call_id": "c1",
        "tool": "kb_search",
        "ok": False,
        "codes": ("steps_exhausted",),
        "elapsed_ms": 0,
    }
    values.update(overrides)
    return ToolTrace(**values)


def _state(**overrides: Any) -> AgentState:
    values: dict[str, Any] = {
        "question": "我的报销超标了吗",
        "started_at": 0.0,
        "budget_seconds": 600.0,
    }
    values.update(overrides)
    return AgentState(**values)


# ---------------------------------------------------------------- 1. 构造闸


@pytest.mark.parametrize("field", ["decision_chain", "generation_chain"])
def test_an_empty_chain_is_refused_at_assembly(field: str) -> None:
    """空链在装配期拒，而不是在收尾节点装配答案时 IndexError。

    两条链各一条：`decision_chain` 空会让 `decide_turn` 在第一跳炸，`generation_chain` 空会让
    `finish_outcome` 取链首炸——后一种更坏，因为那时图已经跑完、审计已经落库，报错看起来像
    收尾节点的 bug 而不是配置错误。正对照是同位置换回一条真链。
    """
    with pytest.raises(ValueError, match=f"{field} 不能是空链"):
        _nodes(**{field: _EmptyChain()})

    assert _nodes(**{field: CallChain(("m",))}) is not None


@pytest.mark.parametrize(
    ("field", "minimum"),
    [
        ("max_tool_calls", 0),
        ("max_steps", 1),
        ("token_budget", 1),
        ("facts_max_chars", 1),
    ],
)
def test_a_budget_knob_one_step_below_its_floor_is_refused(field: str, minimum: int) -> None:
    """边界成对：`minimum` 过、`minimum - 1` 拒。

    只测超限测不出比较符写反（`test_config.py::_CONSTRAINED_PAIRS` 同一条 doctrine）。
    四个闸值里 `max_tool_calls` 的下界是 **0 而不是 1**，且 0 是合法意图（关掉工具）：把
    `minimum` 从 0 改成 1 会让那条退出路径消失，而 `agent_max_tool_calls=0` 在库里是一个
    运维真会写的值。报错文本按**字段名**匹配，不是按通用短语：四个旋钮共用一个校验函数，
    说不出「哪一个」的报错等于让运维把四个 env 键挨个试一遍。
    """
    with pytest.raises(ValueError, match=f"{field} 须是不小于"):
        _nodes(**{field: minimum - 1})

    assert getattr(_nodes(**{field: minimum}), field) == minimum


@pytest.mark.parametrize(
    "field", ["max_tool_calls", "max_steps", "token_budget", "facts_max_chars"]
)
@pytest.mark.parametrize("bad", [1.0, "3", None, True])
def test_a_budget_knob_is_an_integer_not_a_truthy_value(field: str, bad: object) -> None:
    """四种「在 Python 里都算有值」的形状各挡一种放宽。

    `None` 挡的是「配置项没读到」——它过得了 `if value < minimum` 吗？过不了（TypeError），
    但那是一条指向节点内部的报错，而错在装配点。`True` 单独挡：它是 `int` 子类，放过去等于
    「`agent_max_tool_calls=true` 在运维意思是打开工具、在我们这里意思是只许调一次」。
    """
    with pytest.raises(ValueError, match="须是不小于"):
        _nodes(**{field: bad})  # type: ignore[arg-type]


@pytest.mark.parametrize("bad", [0, -1, True, 0.0])
def test_a_non_positive_wall_clock_budget_is_refused(bad: object) -> None:
    """`budget_seconds=0` 会让 `judge` 的第一拍就判超限（`now > deadline` 只在时钟倒挂时假）。

    更准的说法是：0 预算配恒 0 时钟**不**触发（`0 > 0` 为假），配任何真实时钟都立刻触发——
    于是那条问答变成「一步都不走、直接带 steps_exhausted 收尾」，与「墙钟闸正常工作」在响应上
    不可区分。正对照 0.5：它是个荒谬的预算但形状合法，闸不该替运维裁决数值大小。

    正对照那一行**必须同时压低 `tool_timeout_seconds`**：那道「工具超时必须小于整轮预算」的闸
    排在正数闸**之后**，所以负向那半句照旧由正数闸说话；而 0.5 这个荒谬预算配上默认的工具超时，
    红话会指向另一枚旋钮——症状是「一个荒谬预算被说成配置矛盾」。这不是闸的顺序错了
    （「先说这个值非法、再说两个值不自洽」正是运维能读懂的次序），是正对照要自洽。
    """
    with pytest.raises(ValueError, match="budget_seconds 须是正数"):
        _nodes(budget_seconds=bad)  # type: ignore[arg-type]

    assert _nodes(budget_seconds=0.5, tool_timeout_seconds=0.1).budget_seconds == 0.5


@pytest.mark.parametrize("bad", [0, -1, True, 0.0])
def test_a_non_positive_tool_timeout_is_refused(bad: object) -> None:
    """`tool_timeout_seconds<=0` 与「不设工具超时」是两件事，而前者必须当场拒。

    0 或负数过了构造期会走到 `AttemptBudget.__post_init__`——它同样拒，但那道闸的红话指向
    `llm/tool_attempt.py`，而错在装配这个节点的入口。更坏的是负数若被放行，
    `deadline_of` 算出 `起点 + 负数` 恒小于起点，于是**每一次**工具调用都在派发前判超时：
    工具一整轮都不执行，而 `dispatched=False` 让它不计配额、不进熔断桶，账上干净得像没有工具。
    正对照取一个真小的正数：闸判形状不判数值大小。
    """
    with pytest.raises(ValueError, match="tool_timeout_seconds 须是正数"):
        _nodes(tool_timeout_seconds=bad)  # type: ignore[arg-type]

    assert _nodes(tool_timeout_seconds=0.001).tool_timeout_seconds == 0.001


@pytest.mark.parametrize(("timeout", "budget"), [(600.0, 600.0), (1_800.0, 600.0)])
def test_a_tool_timeout_that_outranks_the_round_budget_is_refused(
    timeout: float, budget: float
) -> None:
    """工具超时**等于**整轮预算也要拒，不只是大于。

    `deadline_of` 取的是 `min(整轮, 起点 + 工具超时)`：两者相等时 `min` 恒落在整轮那一支，
    于是这道新闸一次都不触发，而 `.env` 读起来像它在保护请求。那正是规矩 23 要挡的形状
    （跨字段矛盾活到运行期才失败，而 worker 侧的失败没有「这是配错」的形状）。
    与 `core/config.py:_validate_agent_budget` 是同一件事的两层——`services/agent/**`
    禁 import `kb.core.config`，所以 Settings 那道闸挡不住不走 HTTP 的装配点。
    """
    with pytest.raises(ValueError, match="必须小于"):
        _nodes(tool_timeout_seconds=timeout, budget_seconds=budget)

    assert _nodes(tool_timeout_seconds=budget - 0.5, budget_seconds=budget) is not None


@pytest.mark.parametrize("hook", ["clock", "sleeper", "rng"])
def test_the_three_injected_hooks_must_be_callable(hook: str) -> None:
    """本层不读墙上时钟、不自己睡、不自己掷骰子，一律由装配点注入。

    传一个非可调用对象过不了构造期，是因为 `time.monotonic` 这类真函数**不在**这一层的
    import 图里（`workers/loop.py` 的同一口径）。放行非可调用值的下场是节点里
    `self.clock()` 抛 `TypeError`——一个「每问必崩」的形状，而报错指向 `decide` 节点。
    """
    bad = 0 if hook == "rng" else None
    with pytest.raises(ValueError, match="必须可调用"):
        _nodes(**{hook: bad})  # type: ignore[arg-type]


# ---------------------------------------------------------------- 2. new_state


def test_new_state_reads_the_clock_exactly_once() -> None:
    """`started_at` 与 `deadline` 共享同一次读钟。

    读两次的话，两个字段来自两个时刻：`deadline` 会比 `started_at` 晚（或早）几微秒，而
    「墙钟预算」在长任务里的判据正是 `now > started_at + budget`。这类误差永不报错、只在
    月底那次慢查询上现形，所以判据是**读钟次数**而不是数值。断 `len(reads) == 1`。
    """
    reads: list[float] = []

    def clock() -> float:
        reads.append(1_700_000_000.5)
        return reads[-1]

    state = _nodes(clock=clock).new_state("差旅报销标准是什么")

    assert len(reads) == 1
    assert state.started_at == 1_700_000_000.5
    assert state.deadline == state.started_at + state.budget_seconds
    assert state.budget_seconds == 600.0


def test_the_seed_is_the_instruction_and_the_question_and_nothing_else() -> None:
    """种子只有两条消息，且**不塞检索结果**（定案 1）。

    决策历史是跨轮攒工具往返的那条链，最终装配是另一条。把「先检索一次垫进历史」写成这里的
    第三步很自然（固定管线就是这么干的），但那样 `decide` 每拍都带着一份它没法引用的正文，
    而 `complete` 的编号同一性（`prompt.py` 的 `[n]` 与角标同次装配）就破了。
    计数与类型名一起断：只断 `len == 2` 会放过「塞了一条 SystemMessage 垫检索结果」。
    """
    state = _nodes().new_state("我这个月的报销有没有超标？")

    assert [type(message).__name__ for message in state.messages] == [
        "SystemMessage",
        "HumanMessage",
    ]
    assert state.messages[0].content == DECISION_INSTRUCTION
    assert state.messages[1].content == "我这个月的报销有没有超标？"
    assert state.question == "我这个月的报销有没有超标？"
    assert state.steps == 0
    assert state.tool_calls_used == 0
    assert state.pending == ()
    assert state.citations == ()
    assert state.facts == ()


@pytest.mark.parametrize("blank", ["", "   ", None, 7])
def test_a_blank_question_is_refused_before_the_first_hop(blank: object) -> None:
    """`"   "` 单独钉：它过得了 `if not question`。

    空问句发出去，检索侧拿到一个无指向的请求、决策侧拿到一条没有信息的 user 消息，两边都
    **不报错**——最后交出一条「没有找到相关内容」的拒答，把一个装配 bug 伪装成内容缺失。
    """
    with pytest.raises(ValueError, match="问句不能是空串"):
        _nodes().new_state(blank)  # type: ignore[arg-type]


# ---------------------------------------------------------------- 3. decide 节点


def test_a_short_history_is_sent_untouched_and_writes_no_removals() -> None:
    """没超预算时增量里**一条 RemoveMessage 都没有**。

    断的是长度与容器类型，不是「有没有某个键」：`add_messages` 对 tuple 的处理是「当成一条消息
    包一层」，随后炸成 `TypeError: unhashable type: 'AIMessage'`——报错指向 langchain 而不是
    我们的 return 语句（`nodes.py` 模块 docstring 第 2 条）。
    另外两条是本节点**唯一**能证的东西：发给决策替身的工具声明就是注册表那份（不是节点自己
    拼的），以及 `parallel_tool_calls=False` 真的到了客户端那一步。
    """
    tool = _FakeTool()
    client = DecisionStub([assistant_with_calls([("kb_search", {"query": "甲"}, "c1")])])
    nodes = _nodes(tool=tool, session=_Sink(), decision_client=client)
    state = nodes.new_state("差旅报销标准是什么")

    increment = nodes.decide(state)

    assert len(increment["messages"]) == 1
    assert type(increment["messages"]) is list
    assert increment["codes"] == ()
    assert increment["steps"] == 1
    assert tuple(call.name for call in increment["pending"]) == ("kb_search",)
    model, history, payloads, parallel = client.calls[-1]
    assert model == "decision"
    assert parallel is False
    assert [payload["function"]["name"] for payload in payloads] == ["kb_search"]
    assert len(history) == len(state.messages)


def test_an_over_budget_history_actually_shrinks_in_the_state() -> None:
    """R7 的节点侧半截：摘完之后**状态里的消息 id 集真的变小**，且替身收到的历史变短。

    这是计划点名那条「返回更短列表是无效动作」的用例在节点层的对应物：
    `test_agent_state.py` 已在 reducer 层证过 `RemoveMessage` 有效、过滤列表无效，这里证的是
    节点**确实发的是前者**，并且把「摘除在前、新增在后」这个顺序也一起钉住——合并是按序处理的，
    反过来会让一条刚写进去的消息有机会被同批里的摘除命中。
    一轮 = 一条助手消息 + 它那些 id 对上的工具消息，所以三条摘除对三个 id，两个不可摘的留下。
    """
    tool = _FakeTool()
    client = DecisionStub([assistant_with_text("我不需要再查了。")])
    nodes = _nodes(tool=tool, session=_Sink(), decision_client=client, token_budget=1)
    round_one = assistant_with_calls(
        [("kb_search", {"query": "甲"}, "c1"), ("kb_search", {"query": "乙"}, "c2")]
    )
    state = _state(
        messages=[
            system_message("指令"),
            human_message("差旅报销标准是什么"),
            round_one,
            tool_message(ToolTurn(call_id="c1", name="kb_search", content="回灌一")),
            tool_message(ToolTurn(call_id="c2", name="kb_search", content="回灌二")),
        ]
    )

    increment = nodes.decide(state)

    assert len(increment["messages"]) == 4
    assert increment["codes"] == ("tool_output_truncated",)
    merged = add_messages(list(state.messages), increment["messages"])
    assert len(merged) == 3
    assert round_one.id not in {message.id for message in merged}
    assert [message.type for message in merged[:2]] == ["system", "human"]
    assert merged[-1].id == increment["messages"][-1].id
    assert len(client.calls[-1][1]) == 2


def test_a_question_that_eats_the_budget_itself_still_sends_the_hop() -> None:
    """摘无可摘时**照发**，且不发截断码。

    一个 4000 字的问句自己就把预算吃完了：`remove_oldest_round` 返回空，此时上抛等于把
    「历史太长」伪装成节点故障，而这一层没有一条「不烧模型就能收尾」的路。估算只会高估，
    照发的最坏结果是一次 `CONTEXT_TOO_LONG`，那才是它该去的地方。
    与上一条对照：那条发了码也摘了消息，这条两者都没发生但请求确实发出去了（`client.calls` 非空）。
    """
    client = DecisionStub([assistant_with_text("答不上来。")])
    nodes = _nodes(session=_Sink(), decision_client=client, token_budget=1)
    state = _state(messages=[system_message("指令"), human_message("很长的问句" * 40)])

    increment = nodes.decide(state)

    assert len(increment["messages"]) == 1
    assert increment["codes"] == ()
    assert len(client.calls) == 1


# ---------------------------------------------------------------- 4. tools 节点


def test_a_successful_dispatch_burns_quota_and_enters_the_dedup_set() -> None:
    """跑通一次：**额度 +1、去重集 +1、轨迹 +1、审计 +1、pending 清空**，五个数各断一次。

    这五个是 `nodes.py` 479-486 行那一段的全部产出，缺任何一个都是静默的：额度不涨等于
    「反复撞同一个上游」没有上界；去重集不涨等于每次重复查询都真花一遍钱；审计不落等于
    一次问答的工具轨迹在库里不存在（本轮是 `audit_log` 的第一个生产者）。
    `seen` 断的是**那个键本身**而不是「非空」——键的算法住在 `state.call_key`，节点若自己拼
    一份键，去重就与后续轮次的判据分叉成两套。
    """
    tool = _FakeTool()
    sink = _Sink()
    nodes = _nodes(tool=tool, session=sink)
    call = ToolCall(call_id="c1", name="kb_search", arguments={"query": "差旅"})

    increment = nodes.tools(_state(pending=(call,)))

    assert tool.calls == [{"query": "差旅"}]
    assert increment["tool_calls_used"] == 1
    assert increment["seen"] == frozenset({call_key("kb_search", {"query": "差旅"})})
    assert increment["pending"] == ()
    assert increment["steps"] == 1
    assert increment["facts"] == ("机票舱位标准：经济舱。",)
    assert increment["codes"] == ("business_data_simulated",)
    assert increment["trace"][0].ok is True
    assert increment["trace"][0].step == 1
    assert len(sink.rows) == 1
    assert sink.flushes == 1
    assert sink.rows[0].detail == {
        "step": 1,
        "call_id": "c1",
        "ok": True,
        "elapsed_ms": 0,
        "arguments": {"query": "<masked:2 chars>"},
        "codes": ["business_data_simulated"],
    }
    assert [message.tool_call_id for message in increment["messages"]] == ["c1"]


def test_an_unknown_tool_is_refused_without_touching_the_registered_tool() -> None:
    """同一轮里一条未知、一条已知：已知的照常执行，未知的回灌话术且**不烧额度**。

    两个方向都要钉：只断「未知的被挡」会放过「一整轮被第一条拒执带崩」（R6 少回灌一条就是
    下一发 400）；只断「已知的跑通」会放过「拒执也算额度」那种把出口账写成 2 的实现。
    回灌的 `tool_call_id` 逐条对应，所以两条 tool 消息都在，顺序与声明序一致（定案 5 串行）。
    """
    tool = _FakeTool()
    nodes = _nodes(tool=tool, session=_Sink())
    unknown = ToolCall(call_id="c1", name="nope", arguments={"query": "甲"})
    known = ToolCall(call_id="c2", name="kb_search", arguments={"query": "乙"})

    increment = nodes.tools(_state(pending=(unknown, known)))

    assert len(tool.calls) == 1
    assert increment["tool_calls_used"] == 1
    assert len(increment["seen"]) == 1
    assert [message.tool_call_id for message in increment["messages"]] == ["c1", "c2"]
    assert [entry.step for entry in increment["trace"]] == [1, 2]
    assert GenerationCode.TOOL_UNAVAILABLE.value in increment["codes"]
    assert increment["trace"][0].ok is False


def test_the_same_call_twice_in_one_round_is_a_duplicate_not_two_paid_queries() -> None:
    """去重闸的节点侧形状：第二条被拒执行，但**仍然回灌**，且第一条的结果还在。

    只断「两条 tool 消息」证不了去重（两条都跑也是两条消息）；判据是工具被调了 **1** 次。
    反向也钉：第二条的轨迹是 `ok=False`，第一条是 `ok=True`——若实现把重复也记成成功，
    `audit_log` 里就有两行「查到了」，而只真查过一次。
    """
    tool = _FakeTool()
    nodes = _nodes(tool=tool, session=_Sink())
    call = ToolCall(call_id="c1", name="kb_search", arguments={"query": "差旅"})

    increment = nodes.tools(_state(pending=(call, call)))

    assert len(tool.calls) == 1
    assert increment["tool_calls_used"] == 1
    assert len(increment["messages"]) == 2
    assert [entry.ok for entry in increment["trace"]] == [True, False]
    assert GenerationCode.DUPLICATE_TOOL_CALL.value in increment["codes"]
    assert increment["facts"] == ("机票舱位标准：经济舱。",)


def test_the_quota_gate_refuses_the_second_call_but_still_answers_it() -> None:
    """额度只剩一个而模型发了两条：**两条都要回灌**（R6），只有一条真花钱。

    `tool_calls_used` 出口是 1 不是 2：拒执行的那条一分钱没花，把它计进额度会让看板报出
    「已用 4 / 上限 3」这种自相矛盾的账。`steps_exhausted` 出现在这里而不是交给
    `evaluate` 判定，是因为 `run_one` 的第四道闸就要给模型一个**逐条**的说法——
    「你这条没执行」比「预算没了」更贴那条 tool 消息的位置。
    """
    tool = _FakeTool()
    nodes = _nodes(tool=tool, session=_Sink(), max_tool_calls=1)
    first = ToolCall(call_id="c1", name="kb_search", arguments={"query": "甲"})
    second = ToolCall(call_id="c2", name="kb_search", arguments={"query": "乙"})

    increment = nodes.tools(_state(pending=(first, second)))

    assert len(tool.calls) == 1
    assert increment["tool_calls_used"] == 1
    assert [message.tool_call_id for message in increment["messages"]] == ["c1", "c2"]
    assert GenerationCode.STEPS_EXHAUSTED.value in increment["codes"]


def test_a_failed_upstream_burns_quota_but_does_not_ban_the_retry() -> None:
    """跑挂了：算 dispatched（上游真被捶了一次），但**不进 seen**。

    这是 479 与 481 两行必须分开的最硬理由：合成一个条件的话，要么「失败不计额度」——
    给「反复撞同一个挂掉的网关」开了一个没有上限的循环；要么「失败进去重集」——一次正当的
    重试被判成 `duplicate_tool_call`，而模型从没拿到过那条的结果。
    第二拍用**同一个装配体**重跑，顺带钉住审计切片的边界：`trace[len(state.trace):]` 写错成
    `trace[:]` 的话，第二拍会把第一拍那行再写一遍，库里两拍共三行。
    """
    tool = _FakeTool(error=ToolExecutionError("报销网关没答", detail={"tool": "kb_search"}))
    sink = _Sink()
    nodes = _nodes(tool=tool, session=sink)
    call = ToolCall(call_id="c1", name="kb_search", arguments={"query": "差旅"})

    first = nodes.tools(_state(pending=(call,)))
    again = nodes.tools(
        _state(
            pending=(call,),
            trace=first["trace"],
            seen=first["seen"],
            tool_calls_used=first["tool_calls_used"],
            codes=first["codes"],
            facts=first["facts"],
            steps=first["steps"],
        )
    )

    assert first["tool_calls_used"] == 1
    assert first["seen"] == frozenset()
    assert first["trace"][0].ok is False
    assert GenerationCode.TOOL_UNAVAILABLE.value in first["codes"]
    assert len(tool.calls) == 2
    assert again["tool_calls_used"] == 2
    assert [entry.step for entry in again["trace"]] == [1, 2]
    assert len(sink.rows) == 2


def test_the_attempt_budget_is_built_from_the_tool_hop_fields_only() -> None:
    """`attempt_budget()` 是接线链的最后一环，而它**今天没有任何锚**——这一发补上。

    上面三条各钉一段：`test_agent_assembly.py` 证字段真落进 `AgentNodes`，
    `test_agent_reflow.py` 用它自己的预算对象证信封语义，`test_api_agent.py` 证 `chat.py` 的调用式。
    中间这一环（`nodes.py` 把字段翻成 `AttemptBudget`）若写成 `retry=self.retry` 或
    `timeout_seconds=self.budget_seconds`，**其余三档一字不红**：变异复验现量，把任一枚（乃至两枚
    一起）改坏，`tests/test_api_agent.py` + `tests/test_agent_reflow.py` +
    `tests/test_agent_assembly.py` 合跑三通都是 **71 passed**。类型合法、构造期不响，而工具那一跳
    从此不重试也不止损——`agent_tool_timeout_seconds` 变成一个只在 `.env` 里保护请求的旋钮
    （规矩 23 最怕的那一格）。

    按**值来源**逐枚断而不是按数量断：`retry` 与 `tool_retry` 同为 `RetryPolicy`，
    六个字段里写错任何一枚都是类型合法的。取一个与 `retry` 明显不同的 `tool_retry`
    （`max_attempts=5`），于是「两枚都指向 `self.retry`」连 `==` 都过不去，`is` 只是更直接。
    `clock` / `sleeper` / `rng` / `breaker` / `on_report` 五枚注入缝一起钉——
    把 `on_report` 写成 `self.on_answer` 会让工具那一跳的模型账记进答案账，两档都全绿。
    """
    seconds = [0.0]
    nodes = _nodes(
        clock=lambda: seconds[0],
        tool_retry=RetryPolicy(max_attempts=5, backoff_base_ms=7, backoff_cap_ms=9),
        tool_timeout_seconds=12.5,
    )

    budget = nodes.attempt_budget()

    assert budget.retry is nodes.tool_retry
    assert budget.retry.max_attempts == 5
    assert budget.retry is not nodes.retry
    assert budget.timeout_seconds == 12.5
    assert budget.timeout_seconds != nodes.budget_seconds
    assert budget.clock is nodes.clock
    assert budget.sleeper is nodes.sleeper
    assert budget.rng is nodes.rng
    assert budget.breaker is nodes.breaker
    assert budget.on_report is nodes.on_call


def test_the_node_burns_the_tool_line_while_the_round_budget_still_has_room() -> None:
    """路线图那条验收在**节点**这一侧的形状：工具级 30s 先于整轮 180s 触发。

    与 `tests/test_agent_reflow.py` 那一发（同名前半句，本发因此刻意换个名——两份文件里同名的
    锚会让 pytest 摘要行分不清是哪一层红的）不重叠：那发从 `run_one` 进，证的是信封与折码；
    这一发从 `nodes.tools(state)` 进，同时钉住两件只有节点才有的东西：
    `hard_deadline` 取的是 `state.deadline`（写成 `self.budget_seconds` 的话，两个数系会在
    `started_at` 非零时分叉，而那正是常驻 worker 的常态），以及 `trace` / 额度 / 码怎么落。

    量具：`_SlowTool` 每跑一发把共享钟往前拨 30.0 再抛一个**可重试**的连接超时。于是第一发真打
    出去（时间烧到 30s），重试环接着要打第二发，而第二发的判点看到 `30.0 >= 30.0` 就地止损。
    `tool_retry` 给 2 次是量具不是场景——1 次的话第二次判点结构上到不了（见 reflow 档同一条）。

    **两枚变异各量过一通，红法与写这一发时的预判不同（预判被现量否证）**：
    把 `attempt_budget()` 里的 `retry=self.tool_retry` 换成 `retry=self.retry`（变异甲）、
    `timeout_seconds=self.tool_timeout_seconds` 换成 `self.budget_seconds`（变异乙），
    三档合跑（本文件 + api_agent + reflow）各得 **2 failed / 127 passed**，红的是本文件这两发，
    而 reflow 档那一发**不红**——它自造预算对象，不经 `attempt_budget()`。所以「接线链最后一环」
    此前确实只有本文件这两发在守，而这两枚变异此前确实是零红的。
    但红法**不是**预判里那句「折成 `tool_unavailable`」，而是**异常穿出**：
    `_propagate` 在有 `__cause__` 时裸重抛 cause，而 `_executed` 只捕
    `ToolTimeoutError` / `ModelCallError` / `ToolArgumentError` / `ToolExecutionError` 四枚，
    裸 `httpx.ConnectTimeout` 不在其中 ⇒ 整发用例红在 `_FakeTool.run` 那个 `raise` 上，
    连第一条断言都到不了。生产侧不出现这个形状：三枚工具都过
    `services/agent/tools/upstream.py:call_upstream`，它把非本族异常一律翻成 502 一族的
    `ToolExecutionError`，于是那一支才会折成 `tool_unavailable`。两个说法对同一枚变异都成立，
    只是档位不同——别把其中一个单独当成结论（规矩 24）。
    要看**是哪枚字段写错了**，得读上面那发值锚的红话（变异乙逐字是 `assert 600.0 == 12.5`，
    直接指名字段）；本发只说「这一环坏了」。

    三条断言各自的牙齿（变异之外仍要它们）：
    - 码是 `tool_timed_out` 而非 `tool_unavailable`：到点与网关挂掉是两个旋钮
      （规矩 10：`agent_tool_timeout_seconds` vs 查网关日志）。
    - `len(tool.calls) == 1`：止损发生在**派发之前**，工具没被打第二遍。若是「打完了才判超时」，
      这一位会变成 2——那正是「协作式超时抢不动真挂起的线程」那一格，别让它蒙过去。
    - `elapsed_ms == 30_000` 且 `< 180_000`：账上记的是工具真烧掉的那 30s，不是整轮预算。
    """
    seconds = [0.0]
    tool = _SlowTool(
        burn=30.0,
        seconds=seconds,
        error=httpx.ConnectTimeout("连接挂起"),
    )
    sink = _Sink()
    nodes = _nodes(
        tool=tool,
        session=sink,
        clock=lambda: seconds[0],
        tool_retry=RetryPolicy(max_attempts=2, backoff_base_ms=1, backoff_cap_ms=1),
        tool_timeout_seconds=30.0,
    )
    call = ToolCall(call_id="c1", name="kb_search", arguments={"query": "差旅"})

    increment = nodes.tools(_state(pending=(call,), started_at=0.0, budget_seconds=180.0))

    assert GenerationCode.TOOL_TIMED_OUT.value in increment["codes"]
    assert GenerationCode.TOOL_UNAVAILABLE.value not in increment["codes"]
    assert len(tool.calls) == 1
    assert increment["trace"][0].ok is False
    assert increment["trace"][0].elapsed_ms == 30_000
    assert increment["trace"][0].elapsed_ms < 180_000
    # 止损那一发真打出去过，所以烧额度（口径：`dispatched` 是计量口径，与 `ok` 无关）
    assert increment["tool_calls_used"] == 1
    assert len(sink.rows) == 1
    assert [message.tool_call_id for message in increment["messages"]] == ["c1"]
    assert seconds[0] < 180.0, "整轮预算没到点，触发的只能是工具级那一枚"


def test_an_empty_pending_batch_writes_no_audit_row_and_no_round_trip() -> None:
    """`pending` 为空时节点仍被调（条件边判的是 `has_pending_calls`，但增量得是对的）。

    断三件事：消息是空 list（不是 None，`add_messages` 收 None 会 TypeError）、额度不变、
    **审计一次都没写**。最后那条是 `record_tool_traces` 的批边界与 `run_one` 的分工——
    把审计写进 `run_one` 的话，一条被拒执行的调用也会开一次 `add_all` + flush。
    """
    sink = _Sink()
    nodes = _nodes(tool=_FakeTool(), session=sink)

    increment = nodes.tools(_state())

    assert increment["messages"] == []
    assert increment["tool_calls_used"] == 0
    assert increment["trace"] == ()
    assert sink.rows == []
    assert sink.flushes == 0


# ---------------------------------------------------------------- 5. evaluate 节点


def test_the_refill_branch_hands_the_model_a_reason() -> None:
    """回炉那一拍额外补一句「我们判它不够」。

    模型此刻手里只有工具回灌，没有「被驳回」这个事实，不补就会原样重发同一条调用——
    去重闸会挡下来，但那是一次白烧的往返加一条 `duplicate_tool_call` 噪声码。
    正对照是充分那一支：**不写 messages 键**。写了就会让 `add_messages` 在同一超步里既
    收到新消息又收到一次空批，看着无害，但「route 已经定了 complete 还往历史里塞话」
    会让下一轮决策替身看到一条不属于任何工具往返的 human 消息。
    """
    nodes = _nodes(session=_Sink())

    increment = nodes.evaluate(_state(steps=2))

    assert increment["route"] == ROUTE_DECIDE
    assert increment["steps"] == 3
    assert increment["codes"] == ()
    assert len(increment["messages"]) == 1
    assert increment["messages"][0].content == PHRASE_NEEDS_MORE_EVIDENCE

    settled = nodes.evaluate(_state(steps=2, facts=("机票舱位标准：经济舱。",)))

    assert settled["route"] == ROUTE_COMPLETE
    assert "messages" not in settled


def test_exhausted_quota_completes_with_the_code_and_never_silently() -> None:
    """额度为零且零证据 → 收尾，且**必然**带 `steps_exhausted`。

    「不够但配额耗尽」与「够了」两条都路由到 complete，把它们混成一个返回值的话，用户拿到
    一条零来源的拒答而账目说「正常收尾」。正对照是同一份状态把额度放宽一格 → 回炉且零码，
    这一对同时钉住 `judge` 的 `exhausted` 与 `sufficient` 两个轴是独立的。
    """
    drained = _nodes(session=_Sink(), max_tool_calls=0)

    increment = drained.evaluate(_state(steps=1))

    assert increment["route"] == ROUTE_COMPLETE
    assert increment["codes"] == (GenerationCode.STEPS_EXHAUSTED.value,)

    roomier = _nodes(session=_Sink(), max_tool_calls=1)

    assert roomier.evaluate(_state(steps=1))["codes"] == ()


def test_evaluate_keeps_codes_already_on_the_state() -> None:
    """状态里已有的码在合并后仍在，且顺序是「已有的在前」。

    节点写的是 `_merge_codes(state.codes, verdict.codes)`。反过来（`verdict.codes` 打底）会让
    「先工具后模型」这条阅读预期失效，而 `degraded_codes` 在看板上是**取第一个**当主因。
    用 `tool_unavailable` 打底 + `steps_exhausted` 收尾这一对，两个方向都能分辨。
    """
    nodes = _nodes(session=_Sink(), max_tool_calls=0)

    increment = nodes.evaluate(_state(steps=1, codes=(GenerationCode.TOOL_UNAVAILABLE.value,)))

    assert increment["codes"] == (
        GenerationCode.TOOL_UNAVAILABLE.value,
        GenerationCode.STEPS_EXHAUSTED.value,
    )


# ---------------------------------------------------------------- 6. 收尾


@pytest.mark.parametrize(
    ("code", "reason"),
    [
        (GenerationCode.TOOL_UNAVAILABLE, RefusalReason.TOOL_QUERIES_UNRESOLVED),
        (GenerationCode.TOOL_ARGUMENTS_REJECTED, RefusalReason.TOOL_QUERIES_UNRESOLVED),
        (GenerationCode.DUPLICATE_TOOL_CALL, RefusalReason.TOOL_QUERIES_UNRESOLVED),
        (GenerationCode.BUSINESS_DATA_SIMULATED, RefusalReason.NO_RELEVANT_SOURCES),
        (GenerationCode.TOOL_OUTPUT_TRUNCATED, RefusalReason.NO_RELEVANT_SOURCES),
        (GenerationCode.FACTS_TRUNCATED, RefusalReason.NO_RELEVANT_SOURCES),
        (GenerationCode.STEPS_EXHAUSTED, RefusalReason.NO_RELEVANT_SOURCES),
    ],
)
def test_only_the_three_no_evidence_codes_blame_the_internal_system(
    code: GenerationCode, reason: RefusalReason
) -> None:
    """`_TOOL_CODES` 的成员集是拒答归因，逐条正反都跑。

    三个「内部系统没给东西」的码（未注册 / 参数被拒 / 重复）之外，任何码都不许把话术指向报销
    系统。`steps_exhausted` 是最容易被误收的一档——它确实是「工具没跑出结果」，但成因是
    「模型一直在自问自答」，算进 `_TOOL_CODES` 就是让模型烧光预算这件事甩锅给业务系统，
    运维去看板查网关，而网关一切正常。
    `tool_output_truncated` 同判：那是「模型没看全」，不是「没给」。
    """
    chat = _NeverChat()
    nodes = _nodes(session=_Sink(), chat=chat)

    answer = nodes.finish_outcome(_state(codes=(code.value,)))

    assert answer.refusal_reason is reason
    assert code.value in answer.degraded_codes
    assert chat.opens == 0
    assert answer.requested_model == "answer"


def test_the_finish_increment_carries_the_answer_and_one_step() -> None:
    """`finish` 只写两个键，且**不回写 codes**。

    多写一个键不会报错——langgraph 未声明的 state 键被静默丢弃，而节点里键名拼错同样是
    静默的（实测第 3 条）。因此判据是键集字面相等而不是「含 answer」。
    不回写 codes 是因为收尾之后没有任何节点再读它：写了就是把一次已经结算的账重新过一遍合并，
    而 `_merge_codes` 的保序在这里没有任何读者。
    """
    nodes = _nodes(session=_Sink(), chat=_NeverChat())
    state = _state(codes=(GenerationCode.STEPS_EXHAUSTED.value,))

    increment = nodes.finish(state)

    assert set(increment) == {"answer", "steps"}
    assert increment["steps"] == state.steps + 1
    assert increment["answer"].degraded_codes == (GenerationCode.STEPS_EXHAUSTED.value,)


def test_the_fold_runs_before_the_evidence_judgement() -> None:
    """被自己的预算**折空**的 facts 走零证据拒答，而不是开流生成一条零事实的答案。

    顺序反过来的话（先判证据再折），这条会照常生成、正文里一句业务事实都没有，而
    `facts_truncated` 已经在账上——看板显示「降级但答了」，读的人以为只是截断了一行明细。
    与「有 facts 且预算给足」那条正对照配对：同参数只改 `facts_max_chars`，一支拒答一支生成。
    """
    chat = _NeverChat()
    nodes = _nodes(session=_Sink(), chat=chat, facts_max_chars=1)

    answer = nodes.finish_outcome(_state(facts=("机票舱位标准：经济舱。",)))

    assert answer.refusal_reason is RefusalReason.NO_RELEVANT_SOURCES
    assert GenerationCode.FACTS_TRUNCATED.value in answer.degraded_codes
    assert chat.opens == 0


def test_facts_alone_are_enough_to_generate_and_the_prefilled_codes_survive() -> None:
    """零引用、只有业务事实 → 真的开流生成，且装配点预置的码留在账上。

    这一条是「业务事实是合法证据」的节点侧落地：`complete()` 允许零 citations 只要
    `plan.has_facts`。`extra_codes` 代表的是**别处**已经发生的事实（本轮是
    `business_data_simulated`，来自 mock 网关自声明）——它必须进最终 `degraded_codes`，
    否则用户拿到的是一条满血的假答案（定案 11 的运行时读数在这一步落地）。
    """
    chat = ChatStub({"answer": [[ChatChunk("本月机票已超标。")]]})
    nodes = _nodes(session=_Sink(), chat=chat)
    state = _state(facts=("机票舱位标准：经济舱。",), codes=("tool_output_truncated",))

    answer = nodes.finish_outcome(state, extra_codes=("business_data_simulated",))

    assert answer.content == "本月机票已超标。"
    assert answer.refusal_reason is None
    assert chat.calls[0][0] == "answer"
    assert answer.degraded_codes == (
        "tool_output_truncated",
        "business_data_simulated",
    )


def test_tool_seconds_are_subtracted_from_the_generation_start() -> None:
    """生成起点是 `started_at + 工具耗时`，不是 `started_at`。

    漏掉那一项会把三次工具 RPC 的墙钟算进模型的 `latency_ms`：看板上「模型变慢」的实际成因
    是我们自己在等一个挂掉的报销网关。判据是可算的两个数——常量时钟 10.0、`started_at` 0.0，
    一条 `elapsed_ms=2000` 的轨迹 ⇒ 8000ms；空轨迹 ⇒ 10000ms。
    两条同用例，所以「忘记减」与「减错单位（把 ms 当 s）」都会红而不是只红一侧。
    """
    nodes = _nodes(session=_Sink(), chat=_NeverChat(), clock=lambda: 10.0)
    from_tool = _state(
        facts=(),
        codes=(GenerationCode.STEPS_EXHAUSTED.value,),
        trace=(_trace_stub(elapsed_ms=2000),),
    )
    empty = _state(codes=(GenerationCode.STEPS_EXHAUSTED.value,), started_at=0.0)

    assert nodes.finish_outcome(from_tool).latency_ms == 8000
    assert nodes.finish_outcome(empty).latency_ms == 10000
