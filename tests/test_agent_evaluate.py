"""Evaluator 的四条判据：位置、边界、以及「预算先于充分性」这条顺序到底在防什么。

本模块不发模型调用、不读时钟、不碰配置（定案 5 / 定案 8），所以每条分支都能直接调到一个。
断言因此全部是**取值**而不是副作用——副作用归 `test_agent_nodes.py`，图里走哪条边归
`test_agent_graph.py`。

计划点名的比较符一族在这里成对写反方向：`deadline` 用 `>`（恰好到期不算超），
`steps` 用 `>=`（读到上限就算超），`quota_exhausted` 用 `>=`。三处方向不同是刻意的，
各配一条边界值用例；只测「明显超了」与「明显没超」测不出比较符写反（`test_config.py` 同规矩）。
"""

from __future__ import annotations

import pytest

from kb.llm.toolcall import ToolCall
from kb.services.agent.evaluate import (
    Verdict,
    has_evidence,
    judge,
    quota_exhausted,
    route_after_decide,
    tool_seconds,
)
from kb.services.agent.outcome import ToolTrace
from kb.services.agent.state import ROUTE_COMPLETE, ROUTE_DECIDE, ROUTE_TOOLS, AgentState
from kb.services.generation.outcome import GenerationCode

STEPS_EXHAUSTED = GenerationCode.STEPS_EXHAUSTED.value


def _call(call_id: str = "call-1") -> ToolCall:
    return ToolCall(call_id=call_id, name="kb_search", arguments={"query": "差旅"})


# ---------------------------------------------------------------- 1. Verdict 的取值域


@pytest.mark.parametrize("route", [ROUTE_DECIDE, ROUTE_TOOLS, ROUTE_COMPLETE])
def test_a_verdict_may_name_any_of_the_three_nodes(route: str) -> None:
    assert Verdict(route).route == route


@pytest.mark.parametrize("route", ["", "again", "Evaluate", "decide "])
def test_a_fourth_destination_is_refused_at_construction(route: str) -> None:
    """条件边拿到不认识的名字时，langgraph 报的是它自己的 KeyError，那句话里没有线索。

    报错要**回显**那个值（`!r`）：`route` 是从状态通道读出来的，「谁写进去的」只能靠值本身认。
    四个取值各挡一种放宽：空串是没写过、`again` 是实测的那个 KeyError 触发值、
    大小写与尾空格是手搓字符串。
    """
    with pytest.raises(ValueError, match="未知的路由目标") as excinfo:
        Verdict(route)

    assert repr(route) in str(excinfo.value)


def test_verdict_codes_are_frozen_to_a_tuple() -> None:
    """传 list 也存成 tuple：frozen dataclass 挡不住「列表字段被外面改」。"""
    given = ["a", "b"]
    verdict = Verdict(ROUTE_COMPLETE, given)  # type: ignore[arg-type]
    given.append("c")

    assert verdict.codes == ("a", "b")


# ---------------------------------------------------------------- 2. 判据 2：证据充分性


def test_evidence_is_either_kind_never_both_required() -> None:
    """「有引用**或**有业务事实」。四格全断，因为 `or` 写成 `and` 只在一格上红。

    只数引用会把「超标明细已经拿到」判成不充分，于是每问一次业务问题都白烧一次决策调用；
    只数事实则是把知识库路径判成永不充分。两个方向的错都是「能跑但一直不充分」。
    """
    assert has_evidence(["c"], []) is True
    assert has_evidence([], ["f"]) is True
    assert has_evidence(["c"], ["f"]) is True
    assert has_evidence([], []) is False


# ---------------------------------------------------------------- 3. 判据 3：配额


def test_the_quota_gate_is_inclusive_and_fails_closed_on_zero() -> None:
    """`>=` 而不是 `>`；`limit <= 0` 是「一条都不许跑」而不是「无上限」。

    配额为 3 意味着第 4 条不许发出去，写成 `>` 会放出第 4 条且**零报错**，只是多烧一次上游。
    而把 0 读成「无上限」正好是运维想要的反面——`agent_max_tool_calls=0` 是想关这个功能。
    """
    assert quota_exhausted(2, limit=3) is False
    assert quota_exhausted(3, limit=3) is True
    assert quota_exhausted(4, limit=3) is True
    assert quota_exhausted(0, limit=0) is True
    assert quota_exhausted(0, limit=-1) is True
    assert quota_exhausted(0, limit=1) is False


# ---------------------------------------------------------------- 4. 判据 1：位置


def test_pending_calls_route_to_tools_even_when_the_quota_is_gone() -> None:
    """`route_after_decide` **不看配额**，这条是 R6 的落点。

    配额到顶时仍然进 `tools`，由那个节点给每一条调用回灌一条 id 对应的「未执行」tool 消息。
    跳过节点直接收尾会留下一条带 `tool_calls` 而无任何回灌的助手消息：本轮不再发第二次决策
    所以不会 400，但那次调用在审计与轨迹里凭空消失——而「拒执行也要留痕」正是 R6 要的。
    """
    state = AgentState(pending=(_call(),), tool_calls_used=99)

    assert route_after_decide(state) == ROUTE_TOOLS


def test_an_empty_pending_routes_straight_to_the_exit() -> None:
    """没有调用就不进 `tools`：不发一次空执行，也不写一行空审计。"""
    assert route_after_decide(AgentState(pending=())) == ROUTE_COMPLETE


# ---------------------------------------------------------------- 5. judge 的分支与顺序


def test_the_budget_gate_beats_the_sufficiency_gate() -> None:
    """**顺序**用例，本文件最重要的一条：配额见底而证据没到手 → 收尾，不是再规划。

    反过来的话「证据还没到手而配额已见底」会被判成「不充分 → 再规划一轮」，于是每一步都白烧
    一次决策调用，直到撞上 `recursion_limit` 那条兜底边——而那条边的产物是排查时会先怀疑图装配。
    注意这条与「不充分且未超限 → decide」的**唯一**差别是配额，判据放反只在这一格上红。
    """
    state = AgentState(tool_calls_used=3, citations=(), facts=())

    verdict = judge(state, max_tool_calls=3, max_steps=99, now=0.0)

    assert verdict.route == ROUTE_COMPLETE
    assert verdict.codes == (STEPS_EXHAUSTED,)


def test_running_out_of_budget_with_evidence_closes_cleanly() -> None:
    """有证据时超限**不**发码：那不需要向用户解释任何东西。

    同一个码在两处都发会让 `degraded_codes` 出现一条与答案质量无关的降级（定案 14 的
    「码要说对事」）。这条与上一条只差 `citations` 一格，成对才能钉住那个 `if sufficient`。
    """
    state = AgentState(tool_calls_used=3, citations=("一条引用",))

    verdict = judge(state, max_tool_calls=3, max_steps=99, now=0.0)

    assert verdict.route == ROUTE_COMPLETE
    assert verdict.codes == ()


def test_sufficient_evidence_closes_before_any_quota_is_spent() -> None:
    """凑够就收尾，哪怕还剩两个配额——继续查是白烧钱，也是把次序搞乱的那件事。"""
    state = AgentState(tool_calls_used=0, facts=("机票已用 1288.55 元",))

    verdict = judge(state, max_tool_calls=3, max_steps=99, now=0.0)

    assert verdict == Verdict(ROUTE_COMPLETE)


def test_insufficient_evidence_with_budget_left_sends_it_back() -> None:
    """重新规划那条边：三个上限都没碰、证据为空。

    `budget_seconds` 必须显式给：默认值是 0，而 `deadline = started_at + budget` 会是 0，
    任何 `now > 0` 的取值都让这条用例其实测的是墙钟分支。
    """
    state = AgentState(
        citations=(),
        facts=(),
        tool_calls_used=1,
        steps=2,
        started_at=0.0,
        budget_seconds=10.0,
    )

    verdict = judge(state, max_tool_calls=3, max_steps=14, now=1.0)

    assert verdict == Verdict(ROUTE_DECIDE)


@pytest.mark.parametrize(
    ("state", "now"),
    [
        # 三条超限来源各一条，取值都让「充分性」为假，否则红的时候分不清是码没发还是路由错了。
        (AgentState(started_at=0.0, budget_seconds=10.0, tool_calls_used=0, steps=0), 11.0),
        (AgentState(started_at=0.0, budget_seconds=10.0, tool_calls_used=3, steps=0), 1.0),
        (AgentState(started_at=0.0, budget_seconds=10.0, tool_calls_used=0, steps=14), 1.0),
    ],
)
def test_every_exhaustion_source_routes_to_the_exit(state: AgentState, now: float) -> None:
    """墙钟、配额、步数三个来源，落到的**边**必须是同一条。

    三个来源合成一个码是刻意的（`evaluate.py` 末段：分清该动哪个旋钮读的是
    `tool_calls_used` 与 `ToolTrace.elapsed_ms`，不是这个码）。这条按来源参数化，
    少接一个来源就会红——只测一条的话，另两条写成 `pass` 也是绿的。
    """
    verdict = judge(state, max_tool_calls=3, max_steps=14, now=now)

    assert verdict.route == ROUTE_COMPLETE
    assert verdict.codes == (STEPS_EXHAUSTED,)


def test_the_deadline_boundary_is_exclusive_but_the_step_boundary_is_inclusive() -> None:
    """两处比较符方向相反，各钉一条边界值。

    - `now > deadline`：恰好到期不算超。墙钟是「一次 `run_call` 的过冲上界」，
      到点这一刻仍在预算内，判超会把「刚好跑完」的那次也标成降级。
    - `steps >= max_steps`：读到上限就算超。步数是**软闸**，它的意义就是「不许再进下一轮」，
      写成 `>` 会让最坏步数变成 `max_steps + 3`，而 `graph.py` 那句「软闸先说话」
      （`recursion_limit_of` 只留 4 的余量）随之失效。
    """
    on_time = AgentState(started_at=0.0, budget_seconds=10.0)
    at_cap = AgentState(steps=14)

    assert judge(on_time, max_tool_calls=3, max_steps=99, now=10.0).route == ROUTE_DECIDE
    assert judge(on_time, max_tool_calls=3, max_steps=99, now=10.001).route == ROUTE_COMPLETE
    assert judge(at_cap, max_tool_calls=3, max_steps=14, now=0.0).route == ROUTE_COMPLETE
    assert judge(at_cap, max_tool_calls=3, max_steps=15, now=0.0).route == ROUTE_DECIDE


def test_judge_reads_no_clock_of_its_own() -> None:
    """`now` 只能是传入的标量：同一个状态，改 `now` 就翻分支，改别的什么都不动。

    本模块若自己去读 `time.monotonic`，这条会红（两次调用拿到同一个传入值 ⇒ 分支一致）。
    传墙上时钟则**不会**报错，只会让结果与进程运行时长无关地漂移——所以要钉的是「只有一个
    数字来源」，而不是「它是不是单调钟」。
    """
    state = AgentState(started_at=0.0, budget_seconds=10.0, steps=0, tool_calls_used=0)

    early = judge(state, max_tool_calls=3, max_steps=99, now=5.0)
    late = judge(state, max_tool_calls=3, max_steps=99, now=50.0)

    assert (early.route, late.route) == (ROUTE_DECIDE, ROUTE_COMPLETE)


def test_deadline_is_derived_from_the_two_channels() -> None:
    """`deadline` 不是字段，因此不可能与 `started_at` / `budget_seconds` 分叉。

    写成两个字段的话，节点里某处重算一次 `started_at + budget`，两者就会在长任务里给出不同的
    到期时刻而都不报错——`judge` 读的若是那个已失效的字段，超限时机会比运维配的早或晚，
    而从响应上看不出配错过什么。
    """
    assert AgentState(started_at=3.5, budget_seconds=1.25).deadline == pytest.approx(4.75)


# ---------------------------------------------------------------- 6. 工具耗时的读法


def test_tool_seconds_sums_milliseconds_into_seconds() -> None:
    """`latency_ms` 的口径修正量：把工具 RPC 的耗时从「模型耗时」里减掉。

    空轨迹是 0.0 而不是 0——`complete()` 拿它做 `started_at + tool_seconds(...)`，
    整数会让那个和变成整数，而下游按 float 读（`settle` 里再减一次）。
    """
    trace = (
        ToolTrace(step=1, call_id="a", tool="kb_search", elapsed_ms=1_400),
        ToolTrace(step=2, call_id="b", tool="expense", elapsed_ms=600),
    )

    assert tool_seconds(trace) == pytest.approx(2.0)
    assert tool_seconds(()) == 0.0


def test_a_refused_call_contributes_no_time() -> None:
    """被拒执行的调用**不计时**（`elapsed_ms` 恒 0，因为它压根没打上游）。

    这不是「顺手写 0」：若节点给拒执的那条也记一次耗时，`latency_ms` 会把一次没发生的
    RPC 算进模型耗时，看板上的「模型变慢了」其实是我们自己排的队。
    """
    trace = (ToolTrace(step=1, call_id="a", tool="expense", ok=False, codes=("tool_unavailable",)),)

    assert tool_seconds(trace) == 0.0
