"""图的装配与驱动：`START → decide → (tools → evaluate → decide | complete) | complete → END`。

本模块只做三件事：把 `AgentNodes` 的四个方法接到 `StateGraph` 上、算出两个上限之间的换算关系、
把图跑完之后（或跑不完时）的状态还原成一条 `AgentOutcome`。判据一条都不在这里——它们住在
`evaluate.py`（路由）与 `nodes.py`（执行），这里只接线。

四条本机实测的接口事实（langgraph 1.3.0，`/tmp/probe_graph_values.py`，2026-12-10），
每条都会改变实现的形状而不是注释的语气：

1. **节点拿到的是 `AgentState` 实例，`stream(mode="values")` 交回来的却是普通 dict。**
   实测节点内 `type(state).__name__ == "AgentState"`，而每一个 values 事件都是 `dict`。
   所以出口不能写 `event.citations`（AttributeError，炸得响，还算好），更不能
   `event.get("citations")`——那条在「入口只塞了 dict」时会静默拿到 `None`，读起来像
   「这轮没攒到引用」，而那是本模块最贵的一种错（`state.py` 模块 docstring 第 6 条）。
   统一走 `state_from_updates`，并由 `as_state` 同时认实例与认 Mapping。
2. **入口给完整实例时，values 事件带齐全部 14 个声明通道**（实测含从没被任何节点写过的
   `answer: None` 与 `trace: ()`）；入口给 dict 时只回「被写过的那几个键」。因此驱动侧
   **恒传 `nodes.new_state(question)` 那个实例**——不是为了好看，是为了让出口看到的是一个
   完整的通道集，而不是一个「缺键即事实不存在」的部分视图。
3. **`recursion_limit` 只认 config 顶层。** 实测 `config={"configurable": {"recursion_limit": 3}}`
   完全不生效（图照跑到 END，零报错），而顶层那个键在耗尽时抛
   `GraphRecursionError: Recursion limit of 3 reached without hitting a stop condition`。
   「写错位置的后果不是报错而是静默放宽」——这一条是 R10 能悄悄复发的原因。
4. **条件边与节点函数的注解会被运行时求值。** `add_node` 与 `add_conditional_edges` 都跑
   `get_type_hints`（`langgraph/graph/state.py:826-838`、`_branch.py:70`），所以注册进图的函数
   其注解里出现的类型必须在定义处**运行时**可见——`AgentState` 在 `evaluate.py` 里从
   TYPE_CHECKING 挪到运行时 import 就是被这条炸出来的（装配期 `NameError`，不是静默）。
   实测另一件：path 函数返回一个不在 `path_map` 里的名字 → langgraph 抛它自己的
   `KeyError: 'again'`（`_branch.py:203`），不是我们的错。`route_after_evaluate` 因此把
   不认识的值折向 `complete` 而不是原样交出去。

`compile(checkpointer=None)` 是显式写的而不是省略（定案 6）：本轮零迁移、零持久化，
「没有跨调用记忆」是一个要留在代码里的决定，而不是一个默认值。缺 checkpointer 只影响
`interrupt()` 与跨调用恢复，本轮两者都不用；真有人日后加 `thread_id`，框架会报
`MISSING_CHECKPOINTER` 而不是静默丢状态。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from langgraph.errors import GraphRecursionError
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from kb.services.generation.outcome import GenerationCode

from .evaluate import route_after_decide
from .nodes import AgentNodes
from .outcome import AgentOutcome
from .state import ROUTE_COMPLETE, ROUTE_DECIDE, ROUTE_TOOLS, AgentState, state_from_updates

#: 节点名，同时也是 `evaluate` 写进状态的**路由值**。
#:
#: `ROUTE_DECIDE` / `ROUTE_TOOLS` / `ROUTE_COMPLETE` 复用 `state.py` 的那三个常量不是巧合：
#: 节点名与路由值刻意同字面，条件边的目标串与 `Verdict.route` 因此是同一个来源。分成两套命名
#: 迟早漂移成「judge 判的是语义名、图注册的是另一个字符串」，而那次漂移的表现是分支永久走不到。
#:
#: `NODE_EVALUATE` **不在** `Verdict` 允许的取值里，因为它不是路由目标而是 `tools` 的固定后继
#: ——`judge` 从不判「去 evaluate」。给它一个 ROUTE_* 名字会让人以为存在第三条分支。
NODE_EVALUATE = "evaluate"

#: 一轮完整往返烧掉的超步数：`decide` + `tools` + `evaluate`。
#:
#: 计数单位是 **super-step（节点执行次数）**，边与条件边不计数（① 实测：`START→a→END` 的
#: 节点里 `langgraph_step == 1`）。这是「预算按工具调用条数计」与「`recursion_limit` 按步数计」
#: 之间唯一的换算桥梁。
STEPS_PER_ROUND = 3

#: 软闸之外的余量轮数。
#:
#: 存在的理由是「配额没烧但步数在烧」这一类形状：模型反复调一个不存在的工具时，拒执闸
#: 一条都没放行，`tool_calls_used` 恒为 0，于是配额闸与充分性闸都不会让它收尾。没有这格余量，
#: 唯一的刹车就是 `recursion_limit`——而那条边的产物是一次异常穿过图边界。
SPARE_ROUNDS = 1

#: 收尾所需的额外超步数：最后一次 `decide`（模型不再要工具）+ `complete`。
FINISHING_STEPS = 2

#: 兜底闸相对软闸的位置。**4 而不只是 `soft_max_steps` 那形状需要的 2**，理由见
#: `recursion_limit_of` 的推导——常量必须对**任意** `max_steps` 成立，不能只对我们自己
#: 算出来的那个取值成立，否则 P6 调旋钮时会把「软闸先说话」变成运气。
RECURSION_SLACK = 4

#: 装配好的图。**参数序是 `StateT, ContextT, InputT, OutputT`**（实测自
#: `langgraph/graph/state.py`，与 `StateGraph` 同一串），所以 `ContextT` 在第二位——把它按
#: 「状态、输入、输出、上下文」的直觉写一遍，mypy 会在 `compile()` 的返回处报
#: `Incompatible return value type`，而那句话读起来像是我们少了一层转换。
#:
#: `ContextT` 恒为 `None` 是事实而不是妥协：我们只给 `StateGraph(AgentState)` 传了状态
#: schema，没传 `context_schema`，图里也就没有任何一处读运行期上下文。写成 `AgentState`
#: 会宣布一个不存在的第二真值来源（`build_runner` 那两个字段引用的必须是同一个形状，
#: 所以它是一个别名而不是三处各写一遍的下标）。
AgentGraph = CompiledStateGraph[AgentState, None, AgentState, AgentState]


def soft_max_steps(max_tool_calls: int) -> int:
    """软闸的步数上限，由配额算出（**不是拍一个常数**，计划对 `recursion_limit` 的同一要求）。

    `STEPS_PER_ROUND * (Q + SPARE_ROUNDS) + FINISHING_STEPS`，Q=3 时得 14。

    读法是：最多 Q 次工具调用，若模型每次只发一条（最费轮的形状）就是 Q 轮完整往返；再留
    `SPARE_ROUNDS` 给「烧了额度但没拿到证据」的轮次；最后 `FINISHING_STEPS` 给收尾。
    轮数上界其实由「每轮至少烧一条额度」给出，但那条推断在被拒执行的调用上不成立
    （决策 A：拒执不计入配额），所以步数闸不能省——它挡的正是那种零配额的空转。
    """
    if isinstance(max_tool_calls, bool) or not isinstance(max_tool_calls, int):
        raise ValueError("max_tool_calls 须是整数：步数上限由它算出")
    if max_tool_calls < 0:
        raise ValueError(f"max_tool_calls 不能是负数，收到 {max_tool_calls}")
    return STEPS_PER_ROUND * (max_tool_calls + SPARE_ROUNDS) + FINISHING_STEPS


def recursion_limit_of(max_steps: int) -> int:
    """把软闸换算成兜底闸，且**保证软闸先说话**。

    推导（全部基于「节点写的是 `steps + 1`，而 `evaluate` 判的是**进来时**那个值」这一件事）：
    设第 k 轮 evaluate 读到的步数为 `3k-1`。它判「继续」的条件是 `3k-1 < max_steps`，于是最后一
    个判「继续」的轮次记作 `k*`，它满足 `3k* ≤ max_steps`（整式上界）。从那一刻起图还要再跑
    `decide`、`tools`、`evaluate`、`complete` 四步才到 END，所以最坏总步数 ≤ `max_steps + 4`。

    代回我们的实际取值（`soft_max_steps` 恒 ≡ 2 mod 3）只需 +2，但那个 2 依赖「max_steps 是我
    自己算出来的」这个前提。留 4 是为了让「软闸先说话」在 P6 手调 `max_steps` 之后仍然成立——
    兜底闸晚一点到位的代价是多跑两个节点，而它提前到位的代价是一条 500 之外的降级路径被当成
    正常路径来读。两者不对称。
    """
    if max_steps < 1:
        raise ValueError(f"max_steps 须是正整数，收到 {max_steps}")
    return max_steps + RECURSION_SLACK


def route_after_evaluate(state: AgentState) -> str:
    """`evaluate` 出口：读它自己写进状态的 `route`（定案 6 让这件事在流快照里可数）。

    这里**重新判一次取值**而不是直接 `return state.route`：不认识的值原样交出去会得到
    langgraph 的一句 `KeyError`（实测），那句话里没有「route 是从状态读的」这条线索，排查的人
    会先去翻图装配。折向 `complete` 是 fail-closed 的一侧——读不懂路由时继续跑图才是危险的那一侧
    （多跑一轮 = 多烧一次模型调用，而收尾至少交出一个有账可查的答案）。

    不写成 `raise`：这条分支的触发前提是「有人往状态里塞了个没见过的串」，而那时答案已经
    不该再依赖状态里的其他字段了。
    """
    if state.route in (ROUTE_DECIDE, ROUTE_COMPLETE):
        return state.route
    return ROUTE_COMPLETE


def as_state(event: object) -> AgentState:
    """把 values 事件还原成 `AgentState`（实测事实 1：它通常是 dict，但节点收到的是实例）。

    两种形状都认，是因为「入口给实例、出口给 dict」这件事是**当前版本**的观测，而不是框架承诺；
    真换成只交实例时，这里不该跟着红。

    第三种形状直接 `ValueError`：拿不到状态就**不能**当空状态用——那会把一次正常问答读成
    「零引用、零事实」，产出一条 `no_relevant_sources` 的假拒答。那种静默比在这里炸一句
    没人看得懂的框架内部类型名更坏。
    """
    if isinstance(event, AgentState):
        return event
    if isinstance(event, Mapping):
        return state_from_updates(event)
    raise ValueError(f"图交回来的状态形状不认识：{type(event).__name__}")


def compile_agent_graph(nodes: AgentNodes) -> AgentGraph:
    """装配四节点。拓扑是本节 docstring 那句箭头的逐字翻译。

    `decide` 与 `evaluate` 的出口是**条件边**，`tools → evaluate` 与 `complete → END` 是**固定边**：
    前者要判「这一轮有没有工具 / 证据够不够」，后者没有第二种可能，写成条件边就等于给一个
    永真的判据留一个可以判错的口子。

    `path_map` 传的是**节点名清单**（list 形式，实测可用）而不是 `{值: 节点名}` 字典：
    因为路由值本身就是节点名（上面那条命名同一性），给一个恒等映射只是多写一份真值来源。
    """
    graph: StateGraph[AgentState, None, AgentState, AgentState] = StateGraph(AgentState)
    graph.add_node(ROUTE_DECIDE, nodes.decide)
    graph.add_node(ROUTE_TOOLS, nodes.tools)
    graph.add_node(NODE_EVALUATE, nodes.evaluate)
    graph.add_node(ROUTE_COMPLETE, nodes.finish)

    graph.add_edge(START, ROUTE_DECIDE)
    graph.add_conditional_edges(ROUTE_DECIDE, route_after_decide, [ROUTE_TOOLS, ROUTE_COMPLETE])
    graph.add_edge(ROUTE_TOOLS, NODE_EVALUATE)
    graph.add_conditional_edges(NODE_EVALUATE, route_after_evaluate, [ROUTE_DECIDE, ROUTE_COMPLETE])
    graph.add_edge(ROUTE_COMPLETE, END)
    return graph.compile(checkpointer=None)


def _outcome(nodes: AgentNodes, last: AgentState, *, exhausted: bool) -> AgentOutcome:
    """状态 → `AgentOutcome`。两条入口共用一个出口，区别只在要不要补一次收尾。

    `answer is None` 的含义是「收尾节点没跑过」（`AgentState.answer` 的成员注释：这是状态里
    唯一一个 `None` 合法的字段，也是它的用途）。兜底闸接住超限时就属于这种——已经攒下的证据
    还在状态里，**该交的答案仍在该交**，只是它必须带着超限那条码，否则用户看到的是一条
    看起来正常而实际缺了半程推理的答案（定案 2 的 `prefilled_codes` 同一条理由）。

    `steps` 在两条路上的口径不同，且这是有意的：它说的是「图执行的超步数」，而补出来的这次
    收尾发生在图**外**，所以不计数。把它 +1 会让「`AgentOutcome.steps` 对 `max_steps`」这张
    表出现一个不可能发生的取值（等于 max_steps+1），看板上会被读成软闸漏判了一次。

    收尾本身可能抛 `ModelCallError` / `GenerationUnavailableError`：与 `nodes.finish` 同一条
    分派——基础设施故障不在这里伪装成内容缺失，让它穿出图边界由 `core/errors.py` 翻成 502。
    """
    answer = last.answer
    if answer is None:
        extra = (GenerationCode.STEPS_EXHAUSTED.value,) if exhausted else ()
        answer = nodes.finish_outcome(last, extra_codes=extra)
    return AgentOutcome(
        answer=answer,
        trace=last.trace,
        tool_calls_used=last.tool_calls_used,
        steps=last.steps,
    )


@dataclass(frozen=True, slots=True)
class AgentRunner:
    """装配好的图 + 驱动它的那点参数。

    分「装配一次」与「跑多次」两级是刻意的：`compile` 是每次问答都做还是启动时做一次，
    在语义上没有区别（图是无状态的，状态全在 `AgentState` 里），但在 P6 的常驻进程里
    每请求重建一次图会把拓扑校验挪到热路径上。所以这里导出 `build_runner` 而不是让入口自己
    拼 `compile_agent_graph` + `stream`。

    `limit` 与 `nodes.max_steps` 是**两个**字段而不是一个派生属性，这一条是给用例 8 留的口子：
    要跑通「`GraphRecursionError` 那条一辈子只执行一次的分支」，就得能把兜底闸调到软闸之前
    （`max_steps` 给到极大、`limit` 给到 3）。若 `limit` 是从 `max_steps` 算出来的只读属性，
    那条分支就只能靠 monkeypatch 才进得去——而 monkeypatch 出来的绿不算绿。
    """

    nodes: AgentNodes
    graph: AgentGraph
    limit: int

    def __post_init__(self) -> None:
        if self.limit < 1:
            raise ValueError(f"recursion_limit 须是正整数，收到 {self.limit}")

    def run(self, question: str) -> AgentOutcome:
        """跑完一次问答。**出口形状是「跑完返回 `AgentOutcome`」**。

        签名里只有 `question` 一格，而这句话今天比它写下时更承重：会话历史与逐块外吐**都已经在这张
        图里发生**（2026-12-21，走 `AgentNodes.history` / `AgentNodes.on_delta` 两枚字段），但它们
        **不进这里的参数**——历史是装配期的事实，住在节点上而不是住在一次 `run` 的入参里。
        原句「逐块外吐的面留给 P6」从那天起为假：面已经在了，只是它由 `on_delta` 回调往外走，
        不从 `run` 的返回值里走。把它读成「所以 agent 档不发 delta」是本仓最怕的那种过期推论
        （帧形两档从此同形，能分「谁答的」的只剩 `meta` 的 `chain` 一格）。

        `stream_mode="values"` 而不是 `.invoke()`：两者对我们唯一有区别的地方是超限那一刻——
        `.invoke()` 抛异常时我们手里什么都没留下，values 模式下循环已经攒到最后一次完整快照，
        于是兜底闸那一条支仍能交出已收集的证据（`_outcome` 读的就是它）。节点执行次数也从这条
        流里数（计划「验证」一节推荐的方式）。

        每拍都 `as_state(event)` 而不是只留原始 event：`_outcome` 要的是 `AgentState`，
        而把「dict 还是实例」这个分叉留在最后一次还原处，会把形状判断推到判据里去。
        """
        state = self.nodes.new_state(question)
        last = state
        exhausted = False
        try:
            for event in self.graph.stream(
                state,
                config={"recursion_limit": self.limit},
                stream_mode="values",
            ):
                last = as_state(event)
        except GraphRecursionError:
            # 只有「还没收尾」才补一次收尾。已经收尾过说明 complete 之后又跑了一步——今天的
            # 拓扑到不了这里（complete 的唯一出边是 END），留着是因为若有人给 complete 加一条回边，
            # 这里不该把一条**已经做好的**答案换成第二次模型调用。
            exhausted = last.answer is None
        return _outcome(self.nodes, last, exhausted=exhausted)


def build_runner(
    nodes: AgentNodes,
    *,
    graph: AgentGraph | None = None,
    limit: int | None = None,
) -> AgentRunner:
    """装配点用的那一个入口。

    `limit` 缺省时由 `nodes.max_steps` 算出（`recursion_limit_of`）——**只有一个真值来源**：
    若这里改成读 `Settings` 或另接一个参数，P6 就会出现「软闸来自一个旋钮、兜底闸来自另一个」
    的解耦，而 `RECURSION_SLACK` 那句「软闸先说话」的保证随之失效。
    """
    return AgentRunner(
        nodes=nodes,
        graph=graph if graph is not None else compile_agent_graph(nodes),
        limit=limit if limit is not None else recursion_limit_of(nodes.max_steps),
    )


__all__ = [
    "FINISHING_STEPS",
    "NODE_EVALUATE",
    "RECURSION_SLACK",
    "SPARE_ROUNDS",
    "STEPS_PER_ROUND",
    "AgentGraph",
    "AgentRunner",
    "as_state",
    "build_runner",
    "compile_agent_graph",
    "recursion_limit_of",
    "route_after_evaluate",
    "soft_max_steps",
]
