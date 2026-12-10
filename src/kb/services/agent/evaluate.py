"""Evaluator：图里那个**不发模型调用**的判断节点（定案 5）。

判据全是确定性规则，时钟由调用方注入——取向照 `llm/streaming.py:judge_deadline`：判据与执行
分开，本模块不碰网络、不起线程、不读 `Settings`（定案 8），因此每条分支都能在没有框架的场景下
被直接调用到。

四条判据与它们的**唯一**归属，写重复了就会出现「两个真值来源」那一族 bug：

1. **未消化的 tool_calls** 归 `route_after_decide`（`decide` 出口的条件边），**不在** `judge` 里。
   这条计划原文列在 evaluate 名下，但它实际回答的是「模型这一轮到底要不要工具」，而那个事实只在
   `decide` 刚跑完时存在；等 `tools` 跑完，`pending` 恒为空（tools 节点为每一条调用都回灌了 tool
   消息，包括被拒执行的——R6），在 `judge` 里再读一次只会得到一个永真的 `False`。判据放错位置
   的下场不是报错，是「那条分支一辈子不执行，而它保护的正是执行不到时的兜底」。
2. **证据充分性** = 「有引用**或**有业务事实」。只数引用会把「超标明细已经拿到」判成不充分，
   于是每问一次业务问题都白烧一次决策调用；只数事实则是把知识库路径判成永不充分。
3. **配额与墙钟** 归 `judge` 做**路由**，归 `tools` 节点做**逐条执行裁决**。两处共用
   `quota_exhausted` 这一个谓词，所以「配额满了」在全图只有一种读法；配额数字本身只有一个来源
   （`state.tool_calls_used`，由 tools 节点自增）。
4. **节点步数**（`state.steps` 对 `max_steps`）是软闸的最后一格，用途是把 `recursion_limit`
   从「唯一会说话的上限」降级成兜底（R10）。

**这条天花板要写清（R4）**：本节点判的是「有没有拿到证据」，判不了「这些证据**答不答得上**这个
问题」。于是「标准查到了但答非所问」在这里是**充分**的，图会直接收尾。补足性评测（LLM-as-judge
或检索评测集）属 P5，届时按 `generation/complete.py` 的现成接缝加第四个节点，而不是在这里往
规则里塞一个模型调用——那会把本模块变成第二个 `decide`。

`steps_exhausted` 一个码盖「配额到顶」与「墙钟到顶」两类成因，**不是**本轮偷懒：`GenerationCode`
那条的成员注释从 ③ 起就写的是「走到配额/墙钟上限仍未凑够证据」。要分清该动哪个旋钮，读的是
`AgentOutcome.tool_calls_used` 对 `agent_max_tool_calls`、以及 `ToolTrace.elapsed_ms` 的和，
不是这个码本身。这条局限记在这里而不在码名上做文章，因为加一个成员要连带动三套码值集的对齐用例
（定案 14 的代价），而它换来的只是省一次查表。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from kb.services.generation.outcome import GenerationCode

from .outcome import ToolTrace

# `AgentState` 必须**运行时**可见，不是随手从 TYPE_CHECKING 里提出来：`add_conditional_edges`
# 对 path 函数跑 `get_type_hints`（`langgraph/graph/_branch.py:70`，实测在装配期抛
# `NameError: name 'AgentState' is not defined`），而 `add_node` 对节点函数同样跑一次并**按
# 第一个参数的注解推断 state schema**（`langgraph/graph/state.py:826-838`）。也就是说，
# 凡是注册进图的函数，它注解里出现的类型都得在定义处运行时解析得到。
from .state import ROUTE_COMPLETE, ROUTE_DECIDE, ROUTE_TOOLS, AgentState


@dataclass(frozen=True, slots=True)
class Verdict:
    """一次评估的结论：去哪条边，以及要追加哪些降级码。

    `route` 的取值只能是三个**节点名**之一（定案 6 把 `route` 存进状态，就是为了让「谁决定去
    complete」在 `stream_mode="updates"` 里可数）。构造期就拒第四个值：条件边拿到一个不认识的
    名字时 langgraph 报的是它自己的 KeyError，那句话里没有「route 是从状态读的」这条线索。
    """

    route: str
    codes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.route not in (ROUTE_DECIDE, ROUTE_TOOLS, ROUTE_COMPLETE):
            raise ValueError(f"未知的路由目标：{self.route!r}")
        object.__setattr__(self, "codes", tuple(self.codes))


def has_evidence(citations: Sequence[object], facts: Sequence[str]) -> bool:
    """这一轮到手的东西够不够开始作答（判据 2）。

    两个集合分开传而不是传状态：调用点是 `judge`，而它要的只是「非空」，把整个状态塞进来会让
    这个函数顺手多读几个字段，读法一旦漂到「有没有 pending」就与判据 1 撞车。
    """
    return bool(citations) or bool(facts)


def quota_exhausted(tool_calls_used: int, *, limit: int) -> bool:
    """工具调用配额是否已见底（判据 3）。

    唯一的一份「满了没有」判据：`tools` 节点按它决定**某一条**调用是执行还是回灌拒执文案，
    `judge` 按它决定**整张图**是否收尾。写成 `>=` 而不是 `>`：配额是 3 就意味着第 4 条不许发出去，
    而 `>` 会放出第 4 条——与 `tests/test_config.py::_CONSTRAINED_PAIRS` 同一族「比较符写反」的错，
    差别是这里反了以后零报错，只是多烧一次上游。

    `limit <= 0` 视为「一条都不许跑」而不是「无上限」：后者会让 `agent_max_tool_calls=0` 变成一个
    放开闸的配置，而那显然是运维想关而不是想开。
    """
    if limit <= 0:
        return True
    return tool_calls_used >= limit


def route_after_decide(state: AgentState) -> str:
    """`decide` 出口：模型这一轮声明了工具调用就去 `tools`，否则直接收尾。

    这里**不看配额**（判据 1 的那段理由）：配额到顶时仍然进 `tools`，由那个节点给每一条调用回灌
    一条 id 对应的「未执行」tool 消息。跳过节点直接收尾会留下一条带 `tool_calls` 而没有任何回灌
    的助手消息——本轮不再发第二次决策所以不会 400，但审计与轨迹里那次调用就凭空消失了，
    而 R6 要的恰是「拒执行也要留痕」。
    """
    return ROUTE_TOOLS if state.has_pending_calls else ROUTE_COMPLETE


def judge(
    state: AgentState,
    *,
    max_tool_calls: int,
    max_steps: int,
    now: float,
) -> Verdict:
    """`evaluate` 节点的判据。三个上限与一个时刻都是传入的，本函数不读配置也不读时钟。

    分支顺序是硬的：**预算先于充分性**。反过来的话「证据还没到手而配额已见底」会被判成
    「不充分 → 再规划一轮」，于是每一步都白烧一次决策调用，直到撞上 `recursion_limit`
    那条兜底边——而那条边的产物是一条 500 之外的降级拒答，排查时会先怀疑图装配而不是配额。

    `steps_exhausted` **只在没有证据时**追加：有证据就正常收尾，那不需要向用户解释任何东西；
    无证据而预算到顶才是一条「我们答不完整但仍在答」的事实。同一个码在两处都发会让
    `degraded_codes` 出现一条与答案质量无关的降级（定案 14 的「码要说对事」）。

    `now` 是 `monotonic` 口径的标量，与 `state.deadline` 同一个数系（`state.py` 模块
    docstring 末段）。传墙上时钟会让比较结果与进程运行时长无关地漂移，且不会报错。
    """
    exhausted = (
        now > state.deadline
        or quota_exhausted(state.tool_calls_used, limit=max_tool_calls)
        or state.steps >= max_steps
    )
    sufficient = has_evidence(state.citations, state.facts)
    if exhausted:
        codes = () if sufficient else (GenerationCode.STEPS_EXHAUSTED.value,)
        return Verdict(route=ROUTE_COMPLETE, codes=codes)
    if sufficient:
        return Verdict(route=ROUTE_COMPLETE)
    return Verdict(route=ROUTE_DECIDE)


def tool_seconds(trace: Sequence[ToolTrace]) -> float:
    """轨迹里累计的工具执行秒数。

    存在的理由是一条落库列的口径：`qa_message.latency_ms` 在 P4 是「进了 `answer()` 就算开始」，
    而 agent 路径里夹着若干次工具 RPC。`generation/complete.py:settle` 的 docstring 明说这一段
    要由调用方减掉，所以收尾节点把起点往前推这个数，而不是让 `latency_ms` 把工具耗时算成模型耗时。

    从 `trace` 求和而不是新加一个状态字段：`ToolTrace.elapsed_ms` 已经是每条调用的实测耗时，
    再攒一个 `tool_seconds` 就是两个真值来源，而它们会在「某条调用没进轨迹」时分叉
    （被拒执行的那条就不计时——见 `nodes.py` 的拒执分支）。
    """
    return sum(entry.elapsed_ms for entry in trace) / 1000.0


__all__ = [
    "Verdict",
    "has_evidence",
    "judge",
    "quota_exhausted",
    "route_after_decide",
    "tool_seconds",
]
