"""图的装配与驱动：拓扑、两个闸的换算、values 出口、以及兜底闸那条一次性分支。

分工决定了这里断什么：判据住 `evaluate.py`、执行住 `nodes.py`，本模块只剩接线。所以这里的
断言全是**形状与顺序**——有几个节点、路由值从哪读、超限那一刻交出的是什么。计划「验证」一节
推荐数节点执行次数（`stream_mode="updates"`）而不是数「LLM 被调了几次」，本文件两处真跑都照
这个口径写：只有数节点才能证明 `recursion_limit` 的降级路径真的被执行过（用例 8）。

`tests/test_agent_layering.py` 那条集合断言只看顶层包名，看不出「langgraph 被哪几个文件
import」，所以那份职责在这里（见第 1 节）。
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from dataclasses import fields
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

import kb.services.agent as agent_pkg
from factories import make_tenant, make_user
from kb.db.models.audit import AuditLog
from kb.llm.call import CallChain
from kb.llm.policy import RetryPolicy, TimeoutPolicy
from kb.services.agent.context import ActorContext
from kb.services.agent.evaluate import Verdict
from kb.services.agent.graph import (
    FINISHING_STEPS,
    NODE_EVALUATE,
    RECURSION_SLACK,
    SPARE_ROUNDS,
    STEPS_PER_ROUND,
    AgentRunner,
    as_state,
    build_runner,
    compile_agent_graph,
    recursion_limit_of,
    route_after_evaluate,
    soft_max_steps,
)
from kb.services.agent.nodes import AgentNodes
from kb.services.agent.state import (
    ROUTE_COMPLETE,
    ROUTE_DECIDE,
    ROUTE_TOOLS,
    AgentState,
)
from kb.services.agent.tool import ToolRegistry
from kb.services.generation.outcome import GenerationCode, RefusalReason
from kb.services.retrieval.principals import PrincipalView
from stubs import DecisionStub, assistant_with_calls, assistant_with_text

#: 一条永远不存在的工具调用。选它是刻意的：未知工具不进第 4 道闸之后的执行分支，
#: 于是 `tool_calls_used` 恒为 0，配额闸与充分性闸都不会让它收尾——只剩步数闸在刹。
#: 这正是「模型反复调一个不存在的东西」那个形状，也是 `SPARE_ROUNDS` 存在的理由。
_UNKNOWN_CALL = assistant_with_calls([("nope", {}, "c1")])

#: 收尾那一拍：不再要工具。
_PLAIN_TEXT = assistant_with_text("我不需要再查了。")


class _NeverChat:
    """开了流就是错：本文件的两条真跑都走零证据拒答分支，一条模型调用都不该发。

    计划用例 4 的「拒答不烧模型」在主链层断，这里断的是它的 agent 侧——`finish_outcome`
    第一、二条分支直接 `settle`，`chat` 只在第三条出现。
    """

    def __init__(self) -> None:
        self.opens = 0

    def stream(self, model: str, messages: tuple[Any, ...]) -> Iterator[object]:
        del messages
        self.opens += 1
        raise AssertionError(f"零证据的收尾不该开模型流，却开了：{model}")
        yield  # pragma: no cover


class _AuditSink:
    """只接 `add_all` / `flush` 的假 Session，用于**不查库**的那些用例。

    真 Session 的那一份在第 7 节（`db_session`）——那里要断的是行真的落住了。分成两层是
    `tests/stubs.py` 的既有口径：替身编码 RPC 契约，真库编码持久化契约，混在一起的话
    「flush 了但没写进去」这一类错误就没有地方暴露。
    """

    def __init__(self) -> None:
        self.rows: list[Any] = []
        self.flushes = 0

    def add_all(self, rows: Any) -> None:
        self.rows.extend(rows)

    def flush(self) -> None:
        self.flushes += 1


def _agent_modules() -> list[Path]:
    root = Path(agent_pkg.__file__).resolve().parent
    return sorted(root.rglob("*.py"))


def _langgraph_imports(path: Path) -> set[str]:
    """一个文件里 import 的 langgraph **子模块**全名。

    按 AST 而不是按字面搜：`evaluate.py` 的注释里逐字写着 `langgraph/graph/_branch.py:70`，
    `state.py` 的 docstring 写着「langgraph 1.3.0」，`tool.py` 写着「本轮反对 langgraph
    `ToolNode`」。按字面数出现位置会把三条 prose 算成依赖，而这条守卫要说的恰好是
    「框架 API 只出现在两个文件里」——判据必须是 import，否则它一开始就是假的。
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names if alias.name.startswith("langgraph"))
        elif isinstance(node, ast.ImportFrom) and (node.module or "").startswith("langgraph"):
            found.add(node.module or "")
    return found


def _build_nodes(
    script: list[Any],
    session: Any,
    *,
    max_steps: int = 14,
    tenant_id: int = 1,
    actor_user_id: int = 7,
    on_call: Any = None,
    on_answer: Any = None,
    on_trace: Any = None,
) -> tuple[AgentNodes, DecisionStub, _NeverChat]:
    """装配一份最小可用的节点集。

    `budget_seconds` 给到 600、时钟恒 0：本文件的超限**只**由步数闸触发，这样「步数闸在配额闸
    之外补了一格刹车」这件事是单独可数的（墙钟那一支归 `test_agent_evaluate.py`）。
    恒 0 的钟同时让 P8 第二轮格 2 第五道闸也永不触发（生效上界是
    `min(600, 0 + tool_timeout)`，而 `now` 永远是 0）——本文件因此不证任何工具级超时，
    那一族判据在 `test_agent_reflow.py` 与 `test_llm_tool_attempt.py`。

    `on_call` / `on_answer` / `on_trace` 是第 8 节那批观测缝用例的注入点，默认 `None`——
    本文件其余每一条都跑在「没接线」的形状上，那正是清单 5 要守的默认装配。

    两个 id 是形参而不是写死的字面量：不查库的用例里它们只是过 `ActorContext` 的构造期校验，
    而第 7 节那份真 `db_session` 里它们必须是**真实行**的 id（`actor_id` 带 FK，PRAGMA 是开的）。
    """
    client = DecisionStub(script)
    chat = _NeverChat()
    actor = ActorContext(
        tenant_id=tenant_id,
        actor_user_id=actor_user_id,
        principal_view=PrincipalView(
            user_id=actor_user_id,
            refs=(f"user:{actor_user_id}",),
            dept_ids=(),
            label_ids=(),
        ),
        request_id="req-graph",
        session=session,
    )
    nodes = AgentNodes(
        registry=ToolRegistry(),
        actor=actor,
        decision_client=client,
        decision_chain=CallChain(("decision",)),
        generation_chain=CallChain(("answer",)),
        chat=chat,
        retry=RetryPolicy(max_attempts=1, backoff_base_ms=1, backoff_cap_ms=1),
        tool_retry=RetryPolicy(max_attempts=1, backoff_base_ms=1, backoff_cap_ms=1),
        timeout=TimeoutPolicy(1.0, 1.0, 1.0, 10.0),
        token_budget=100_000,
        max_tool_calls=3,
        max_steps=max_steps,
        facts_max_chars=4_000,
        budget_seconds=600.0,
        tool_timeout_seconds=30.0,
        clock=lambda: 0.0,
        sleeper=lambda _seconds: None,
        rng=lambda: 0.0,
        on_call=on_call,
        on_answer=on_answer,
        on_trace=on_trace,
    )
    return nodes, client, chat


# ------------------------------------------------------------------ 1. langgraph 的 import 面


def test_only_assembly_and_state_import_langgraph() -> None:
    """编排框架的 API 只许出现在装配处（定案 4 / 定案 6 的结构性版本）。

    `graph.py` 取拓扑与 `GraphRecursionError`，`state.py` 取 `add_messages`——后者是**唯一**
    一个不由我们实现的 reducer，也是本轮唯一一处「框架语义渗进数据模型」的地方。节点、工具、
    审计、判据四侧都不 import 它，才有「换掉 LangGraph 只动两个文件」这句话。

    断的是 import 集合而不是集合里的包名（层禁那条已经断过 `{sqlalchemy, langgraph}`）：
    前者才回答「在哪个文件」。
    """
    by_file = {path.name: _langgraph_imports(path) for path in _agent_modules()}
    importers = sorted(name for name, modules in by_file.items() if modules)

    assert importers == ["graph.py", "state.py"], by_file
    assert by_file["graph.py"] == {
        "langgraph.errors",
        "langgraph.graph",
        "langgraph.graph.state",
    }
    assert by_file["state.py"] == {"langgraph.graph.message"}


def test_no_module_reaches_for_a_checkpointer() -> None:
    """定案 6：本轮零持久化。`langgraph.checkpoint` 出现在这里就是那条定案被推翻的地方。

    单独一条而不是并进上面那个集合断言：上面那条红的时候，排查的人要先数集合；这条红的时候
    直接说出「谁 import 了 checkpoint 子模块」，而那是唯一一处需要回到定案讨论的写法。
    """
    reachers = [
        (path.name, module)
        for path in _agent_modules()
        for module in _langgraph_imports(path)
        if ".checkpoint" in module
    ]
    assert reachers == []


def test_the_import_scan_catches_a_planted_dependency(tmp_path: Path) -> None:
    """判据本身要测：一个恒为空的扫描与「确实只有两个文件」在断言上长得一样。

    把 `importers == [...]` 的判据改成 `== []`（或把 `_langgraph_imports` 的 `startswith`
    写成一个匹配不上的前缀），上面两条会同时变绿。这条喂一份含 checkpoint 的源码过去，
    要求扫描器报出来。
    """
    probe = tmp_path / "planted.py"
    probe.write_text(
        "from langgraph.checkpoint.memory import MemorySaver\n"
        "from kb.llm import toolcall\n"
        "import json\n",
        encoding="utf-8",
    )

    assert _langgraph_imports(probe) == {"langgraph.checkpoint.memory"}


# ------------------------------------------------------------------ 2. 拓扑与命名同一性


def test_the_graph_has_exactly_four_of_our_nodes() -> None:
    """四节点，且 `__start__` 是框架自己加的那一个（不是我们注册的）。

    多一个节点要回答「它判什么」，少一个则说明某个闸被搬进了装配处。`__start__` 一起断是
    因为它不出现在本节其余任何命名里，只看我们的常量就会漏掉「入口边指向 decide」这一条。
    """
    nodes, _client, _chat = _build_nodes([_UNKNOWN_CALL], _AuditSink())
    graph = compile_agent_graph(nodes)

    assert set(graph.nodes) == {
        "__start__",
        ROUTE_DECIDE,
        ROUTE_TOOLS,
        NODE_EVALUATE,
        ROUTE_COMPLETE,
    }


def test_evaluate_is_not_a_routing_target() -> None:
    """`NODE_EVALUATE` 是 `tools` 的固定后继，不是 `judge` 能判出来的第三个目的地。

    给一个 ROUTE_* 名字会让人以为存在第三条分支，而它的实际形状是「`Verdict` 当场拒」。
    这条同时钉住两侧：常量与节点名同源（上面那条），以及判据的取值域比节点名更窄。
    """
    with pytest.raises(ValueError, match="未知的路由目标"):
        Verdict(NODE_EVALUATE)


@pytest.mark.parametrize("route", ["", "again", "decide ", "TOOLS"])
def test_an_unreadable_route_folds_to_complete(route: str) -> None:
    """读不懂路由时收尾，而不是原样交出去（fail-closed 的一侧）。

    原样交出去得到的是 langgraph 自己的 `KeyError: 'again'`（实测），那句话里没有「route 是从
    状态读的」这条线索，排查的人会先翻图装配。四个取值各挡一种「顺手放宽」：空串是节点没写过
    route（初值），带尾空格与大小写不符是有人改成手写串，`again` 是那个实测的 KeyError 触发值。
    """
    assert route_after_evaluate(AgentState(route=route)) == ROUTE_COMPLETE


def test_the_recognised_routes_pass_through_unchanged() -> None:
    """反方向：认得的两个值必须原样交出去。

    只测 fail-closed 那一侧，把判据写成 `return ROUTE_COMPLETE` 也能全绿——而那样图永远只跑
    一轮，多轮规划在测试里不存在。
    """
    assert route_after_evaluate(AgentState(route=ROUTE_DECIDE)) == ROUTE_DECIDE
    assert route_after_evaluate(AgentState(route=ROUTE_COMPLETE)) == ROUTE_COMPLETE


def test_a_decision_without_tools_skips_the_tools_node() -> None:
    """模型不再要工具时，图走的是 `decide → complete` 这条边（`route_after_decide` 不看配额）。

    数节点而不是数模型调用：`tools` 一次都没执行是这条的全部断言。若把它写成条件边的
    第三种取值（有人会给它加个「额度没了直接收尾」的分支），这条会红，而那条分支的产物是
    「一条没被回灌的 tool_calls」——下一发请求 400（R6）。
    """
    nodes, _client, _chat = _build_nodes([_PLAIN_TEXT], _AuditSink())
    graph = compile_agent_graph(nodes)

    events = list(
        graph.stream(
            nodes.new_state("标准是什么"),
            config={"recursion_limit": recursion_limit_of(nodes.max_steps)},
            stream_mode="updates",
        )
    )

    assert [sorted(event) for event in events] == [["decide"], ["complete"]]


# ------------------------------------------------------------------ 3. 两个闸的换算


def test_the_soft_step_cap_is_computed_from_the_quota() -> None:
    """`max_tool_calls=3` → 14 步，且这个 14 是从具名常量算出来的，不是拍出来的。

    字面量 14 与具名常量的展开式同时断：只断字面量，改常量的人会看见一条红但不知道自己也
    一起改了「一轮几个节点」；只断展开式，把 `SPARE_ROUNDS` 改成 0 它照样绿。
    """
    assert soft_max_steps(3) == 14
    assert soft_max_steps(3) == STEPS_PER_ROUND * (3 + SPARE_ROUNDS) + FINISHING_STEPS
    assert soft_max_steps(0) == STEPS_PER_ROUND * SPARE_ROUNDS + FINISHING_STEPS


def test_the_backstop_always_sits_outside_the_soft_gate() -> None:
    """对**任意**配额，兜底闸都晚于软闸（R10 的那条保证不能只对 Q=3 成立）。

    P6 会调这个旋钮。若 `RECURSION_SLACK` 只对我们自己算出的那个取值够（软闸恒 ≡ 2 mod 3 时
    +2 就够），改一次旋钮就把「软闸先说话」变成运气——而运气坏掉时的表现是用户收到一条
    超限降级而不是「额度用尽」那条正常收尾。
    """
    for quota in range(0, 17):
        max_steps = soft_max_steps(quota)
        assert recursion_limit_of(max_steps) > max_steps
        assert recursion_limit_of(max_steps) == max_steps + RECURSION_SLACK


@pytest.mark.parametrize(
    ("call", "mentions"),
    [
        # bool 单独挡：`True` 是 `int` 的子类，不挡就会算出 soft_max_steps(True) == 8，
        # 而「把配额当旗标传错」的下场是一个能跑但没人配过的上限。
        (lambda: soft_max_steps(True), "max_tool_calls"),
        (lambda: soft_max_steps(2.0), "max_tool_calls"),
        (lambda: soft_max_steps(-1), "负数"),
        (lambda: recursion_limit_of(0), "max_steps"),
        (lambda: recursion_limit_of(-3), "max_steps"),
    ],
)
def test_a_bogus_bound_is_refused_where_it_is_written(call: Any, mentions: str) -> None:
    """坏上限在**换算处**拒，而不是等到第一次问答。

    报错文本要点出字段名：这一层的取值全部来自装配点（`Settings` 的翻译在 `llm/wiring.py`），
    一句「须是正整数」会让人去翻节点，而该改的是那个旋钮。
    """
    with pytest.raises(ValueError, match=mentions):
        call()


def test_the_runner_refuses_a_non_positive_limit() -> None:
    """`limit=0` 不是「不限制」，是「一步都不许走」——而图会立刻抛超限，产物是一条假降级。

    把 0 读成「无上限」是这一族参数最常见的想当然，所以构造期就拒（与 `AgentNodes` 的
    `_require_count` 同一条纪律）。
    """
    nodes, _client, _chat = _build_nodes([_UNKNOWN_CALL], _AuditSink())
    graph = compile_agent_graph(nodes)

    with pytest.raises(ValueError, match="recursion_limit"):
        AgentRunner(nodes=nodes, graph=graph, limit=0)


def test_the_default_limit_comes_from_the_soft_gate_alone() -> None:
    """只有一个真值来源：`build_runner` 缺省的 `limit` 就是 `recursion_limit_of(max_steps)`。

    若这里改成读 `Settings`，P6 就会出现「软闸来自一个旋钮、兜底闸来自另一个」的解耦，
    上面那条「兜底闸永远在外」的保证随之失效且零报错。
    """
    nodes, _client, _chat = _build_nodes([_UNKNOWN_CALL], _AuditSink())

    assert build_runner(nodes).limit == recursion_limit_of(nodes.max_steps) == 18


# ------------------------------------------------------------------ 4. values 出口的三个形状


def test_as_state_passes_an_instance_through_and_rebuilds_a_mapping() -> None:
    """实测事实 1：节点收到实例、values 事件是 dict，两种都必须是同一条出口。

    `is` 断言是有意的——还原出一个新实例会让人以为 reducer 又跑了一遍，而排查的人会去翻
    `add_messages`。Mapping 那一侧则要证明「缺键不等于 None」：`question` 缺席是空串、
    `answer` 缺席是 None（那个字段唯一一个合法的 None），不是 `AttributeError`。
    """
    seed = AgentState(question="甲", steps=4)
    assert as_state(seed) is seed

    rebuilt = as_state({"steps": 4})
    assert rebuilt.steps == 4
    assert rebuilt.question == ""
    assert rebuilt.citations == ()
    assert rebuilt.answer is None


def test_as_state_names_the_shape_it_could_not_read() -> None:
    """第三种形状直接炸，而且要说清是哪个类型。

    把它当空状态用的下场是「一条正常问答读成零引用、零事实」，产出一条
    `no_relevant_sources` 的假拒答——那个静默比一句没人看得懂的框架类型名坏得多。
    """
    for event in (None, "state", ["steps"], 7):
        with pytest.raises(ValueError) as excinfo:
            as_state(event)  # type: ignore[arg-type]

        assert type(event).__name__ in str(excinfo.value)


def test_the_seed_state_reaches_the_stream_with_every_channel() -> None:
    """实测事实 2：入口给完整实例时，values 事件带齐全部声明通道。

    这条不是在夸框架，是在钉我们依赖的那个性质——出口读 `last.citations` 时，
    「键不存在」与「值为空」必须不是两种情况。因此驱动侧恒传 `new_state(...)` 那个实例。
    """
    nodes, _client, _chat = _build_nodes([_PLAIN_TEXT], _AuditSink())
    graph = compile_agent_graph(nodes)
    declared = {item.name for item in fields(AgentState)}

    first = next(
        iter(
            graph.stream(
                nodes.new_state("标准是什么"),
                config={"recursion_limit": nodes.max_steps + RECURSION_SLACK},
                stream_mode="values",
            )
        )
    )

    assert set(first) == declared
    assert as_state(first).question == "标准是什么"


# --------------------------------------------------------- 5. 真跑：软闸先说话（计划用例 8 的反面）


def test_the_step_gate_ends_the_run_before_the_backstop_fires() -> None:
    """配额没烧、步数在烧：模型反复调一个不存在的工具，最后刹住它的是软闸而不是框架。

    这条把 `graph.py` 那三个常量的算术落成一次真跑：

    - 第 k 轮的 `evaluate` 读到 `3k-1`，于是 `max_steps=14` 时最后一个判「继续」的轮次是
      第 4 轮（读到 11），第 5 轮读到 14 → 收尾；总步数 = 5 * 3 + `complete` 那一步 = 16。
    - 16 既 ≤ `max_steps + RECURSION_SLACK`（兜底闸没抢先），又 > `max_steps`（软闸确实越过了）。
    - 决策跳数是 5 而不是 4：被软闸掐断那一轮仍然发了一次模型调用——这是「过冲上界是一整轮」
      （`nodes.py` 口径 4）在步数闸上的同一形状。

    数节点而不是数模型调用：`recursion_limit` 那条降级路径的覆盖靠的是节点执行次数。
    """
    sink = _AuditSink()
    nodes, client, chat = _build_nodes([_UNKNOWN_CALL], sink)
    runner = build_runner(nodes)

    outcome = runner.run("我这个月有没有超标")

    assert client.hop_count == 5
    assert outcome.steps == 16
    assert outcome.steps <= nodes.max_steps + RECURSION_SLACK
    assert runner.limit == recursion_limit_of(nodes.max_steps)
    # 被拒执行的调用不进额度（决策 A）：出口若报「已用 4 / 上限 3」就是自相矛盾的账。
    assert outcome.tool_calls_used == 0
    assert [trace.step for trace in outcome.trace] == [1, 2, 3, 4, 5]
    assert outcome.answer.refusal_reason is RefusalReason.TOOL_QUERIES_UNRESOLVED
    assert set(outcome.answer.degraded_codes) == {
        GenerationCode.TOOL_UNAVAILABLE.value,
        GenerationCode.STEPS_EXHAUSTED.value,
    }
    assert outcome.answer.citations == ()
    assert chat.opens == 0


# --------------------------------------------------- 6. 真跑：兜底闸那条一辈子只执行一次的分支


def test_the_backstop_produces_a_refusal_instead_of_an_exception() -> None:
    """把软闸调到失效，专门跑通用例 8 那条分支（计划 R10）。

    `max_steps=999` 而 `limit=3`：软闸永远不越线，超限由框架抛出。两件事必须同时成立：

    - **不抛**：`GraphRecursionError` 的 MRO 是 `RecursionError → RuntimeError`，不是
      `AppError`，而 `core/errors.py` 只映射 `AppError`——裸穿出去是 500「未知异常」。
    - **交出的是带码的拒答**：`last.answer is None` 说明收尾没跑过，而已经攒下的账仍在状态里。

    `AgentRunner.limit` 之所以是一个字段而不是从 `max_steps` 派生的只读属性，就是为了这条用例
    不必 monkeypatch——monkeypatch 出来的绿不算绿。
    """
    sink = _AuditSink()
    nodes, client, _chat = _build_nodes([_UNKNOWN_CALL], sink, max_steps=999)
    runner = build_runner(nodes, limit=3)

    outcome = runner.run("我这个月有没有超标")

    assert client.hop_count == 1
    assert outcome.steps == 3
    assert outcome.steps < nodes.max_steps  # 软闸一次都没说过话
    assert outcome.answer.refusal_reason is RefusalReason.TOOL_QUERIES_UNRESOLVED
    assert GenerationCode.STEPS_EXHAUSTED.value in outcome.answer.degraded_codes


def test_an_aborted_run_still_hands_over_the_tool_trail() -> None:
    """超限丢掉的是答案的后半程，不是已经发生的事实。

    兜底闸接住时那一轮工具调用**已经执行过**（审计已写、额度已记）。若 `_outcome` 因为
    「跑不完」就交一个空轨迹，排查的人会以为上游一次都没被打过——那正是熔断调参读不到样本
    的形状。这里断的是超限之后仍然留下的那一条：1 个节点执行过的调用、1 行轨迹。
    """
    sink = _AuditSink()
    nodes, _client, _chat = _build_nodes([_UNKNOWN_CALL], sink, max_steps=999)

    outcome = build_runner(nodes, limit=3).run("我这个月有没有超标")

    assert len(outcome.trace) == 1
    assert outcome.trace[0].tool == "nope"
    assert outcome.trace[0].ok is False
    assert len(sink.rows) == 1


# ------------------------------------------------------- 7. 审计：真链上真的落行（db_session）


def test_the_real_run_writes_one_audit_row_per_tool_call(db_session: Any) -> None:
    """跑完一次问答，`audit_log` 里就有 5 行，且顺序只能来自 `detail["step"]`。

    这条是⑤的第一个真生产者（此前 `audit_log` 全仓零写入点）。两件事只有跑完整条链才看得见：

    - **批边界在节点里**：`record_tool_traces` 每轮写一次，五轮五行。写进 `reflow.run_one`
      会让一条被拒执行的调用也开一次 `add_all` + `flush`。
    - **`created_at` 排不出轨迹序**：那一列的默认值只有秒精度（CLAUDE.md 已实测），所以
      步序整数是唯一能定序的东西。这里按主键序读回来必须正好是 1..5，因为写入顺序=执行顺序。

    顺带钉住「`actor_id` 只能是真实用户 id 或 None」：FK 是 `ON DELETE SET NULL`，而
    conftest 的 `db_session` 开着 FK PRAGMA，塞工号进去直接红。
    """
    tenant = make_tenant(db_session)
    actor = make_user(db_session, tenant, "asker")
    nodes, _client, _chat = _build_nodes(
        [_UNKNOWN_CALL], db_session, tenant_id=tenant.id, actor_user_id=actor.id
    )
    question = "我这个月报销有没有超标"

    outcome = build_runner(nodes).run(question)

    rows = db_session.execute(select(AuditLog).order_by(AuditLog.id)).scalars().all()
    assert len(rows) == len(outcome.trace) == 5
    assert [row.detail["step"] for row in rows] == [1, 2, 3, 4, 5]
    assert {row.action for row in rows} == {"agent_tool_call"}
    assert {row.target_type for row in rows} == {"tool"}
    assert {row.request_id for row in rows} == {"req-graph"}
    assert {row.actor_id for row in rows} == {actor.id}
    assert {row.tenant_id for row in rows} == {tenant.id}
    # 明细里不许有问句正文——那一串是用户的问题，不是审计要记的东西。
    assert all(question not in repr(row.detail) for row in rows)
    assert all(
        set(row.detail) == {"step", "call_id", "ok", "elapsed_ms", "arguments", "codes"}
        for row in rows
    )


# ------------------------------------------- 8. 观测缝：一次问答的账（P5-②）


def test_a_gated_run_bills_every_hop_and_exactly_one_answer() -> None:
    """五轮决策 → 五条 `model_call` + **一条**答案账。

    两个数各挡一种接法。**跳数不等于轮数**：`on_call` 接在 `decide_turn` 的 `on_report` 上，
    一次重试就多一条账，按 `outcome.steps` 反推条数会把「上游抖了两次」读成「多跑了一轮」。
    答案账只发一条靠的是 `on_answer` 同时接在 `settle` 与 `complete` 两侧——只接后者的话
    这条零证据链**一条都不发**，看板于是算出「问答数 > 答案数」，而差额恰好是最该看的拒答。
    """
    calls: list[Any] = []
    answers: list[Any] = []
    nodes, client, _chat = _build_nodes(
        [_UNKNOWN_CALL],
        _AuditSink(),
        on_call=calls.append,
        on_answer=answers.append,
    )

    outcome = build_runner(nodes).run("我这个月有没有超标")

    assert client.hop_count == len(calls) == 5
    assert {report.model for report in calls} == {"decision"}
    assert [report.is_success for report in calls] == [True] * 5
    assert len(answers) == 1
    assert answers[0].refusal_reason is RefusalReason.TOOL_QUERIES_UNRESOLVED
    assert answers[0].column_values()["refusal_reason"] == "tool_queries_unresolved"
    assert outcome.answer.refusal_reason is answers[0].refusal_reason


def test_the_backstop_branch_still_bills_one_answer() -> None:
    """兜底闸掐断的那次运行**也**结一条答案账。

    这是本节唯一一条只在图上成立的断言：超限由 `graph.py` 接住，收尾走的是 `_outcome` 而不是
    节点里的 `complete`。把 sink 只接在 `complete()` 的四个出口上，前一条用例照绿，而这条红——
    「一辈子只执行一次的分支」恰好是账最容易漏的那一支，而它留下的是 `answer=None` 那类样本，
    正是排查时最该能在账上看见的一批。
    """
    calls: list[Any] = []
    answers: list[Any] = []
    nodes, client, _chat = _build_nodes(
        [_UNKNOWN_CALL],
        _AuditSink(),
        max_steps=999,
        on_call=calls.append,
        on_answer=answers.append,
    )

    outcome = build_runner(nodes, limit=3).run("我这个月有没有超标")

    assert client.hop_count == len(calls) == 1
    assert len(answers) == 1
    assert GenerationCode.STEPS_EXHAUSTED.value in answers[0].degraded_codes
    assert answers[0].refusal_reason is RefusalReason.TOOL_QUERIES_UNRESOLVED
    assert outcome.answer.refusal_reason is RefusalReason.TOOL_QUERIES_UNRESOLVED


def test_the_tool_accounts_bill_before_the_answer_on_both_finishes() -> None:
    """工具账的条数等于轨迹条数，且**两处收尾**都发（节点里的 `complete` / 图外补的那次）。

    三条断言各挡一种接法。**接在 `tools` 节点里**：与 `audit_log` 的写入点混成一处，而那里
    数的是本轮新到的一段（`ledger.record_tool_traces` 收 `trace[len(state.trace):]`），
    一次问答几轮就有几批行，日志侧要的是整条问答的账。**接在答案之后**：`settle` 那条
    零证据分支的样本会「有答案账没有工具账」，而「工具跑了、答案仍拒了」正是这批样本要说的话。
    **兜底闸那一路**：收尾发生在图外（`graph._outcome` 直接调 `finish_outcome`），只接节点
    出口就会漏掉超限样本——它们恰恰是最需要在账上看见工具跑了什么的一批。
    """
    billed: list[tuple[str, object]] = []
    nodes, _client, _chat = _build_nodes(
        [_UNKNOWN_CALL],
        _AuditSink(),
        on_answer=lambda outcome: billed.append(("answer", outcome)),
        on_trace=lambda entry: billed.append(("tool", entry)),
    )

    outcome = build_runner(nodes).run("我这个月有没有超标")

    assert [kind for kind, _ in billed] == ["tool"] * 5 + ["answer"]
    assert [entry for kind, entry in billed if kind == "tool"] == list(outcome.trace)

    backstop: list[tuple[str, object]] = []
    gated, _gated_client, _gated_chat = _build_nodes(
        [_UNKNOWN_CALL],
        _AuditSink(),
        max_steps=999,
        on_answer=lambda outcome: backstop.append(("answer", outcome)),
        on_trace=lambda entry: backstop.append(("tool", entry)),
    )

    gated_outcome = build_runner(gated, limit=3).run("我这个月有没有超标")

    assert [kind for kind, _ in backstop] == ["tool", "answer"]
    assert backstop[0][1] is gated_outcome.trace[0]


def test_an_unwired_question_writes_nothing_to_stdout(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """三条缝都不注入时一个字都不往外写（清单 5 的 agent 侧）。

    与 `test_agent_kb_search.py` 那条同族但不同处：那边钉的是工具构造参数，这里钉的是
    `AgentNodes` 的字段。本文件其余每一条都跑在没接线的形状上，而只有这一条**看** stdout——
    「没红」不等于「没输出」，采集端接上以后没人能分清哪一行的出处是生产。
    """
    nodes, _client, _chat = _build_nodes([_UNKNOWN_CALL], _AuditSink())

    build_runner(nodes).run("我这个月有没有超标")

    assert capsys.readouterr().out == ""
