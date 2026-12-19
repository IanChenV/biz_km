"""工具尝试段的失败控制单点：超时 + 重试 + 熔断，三样全部**复用**既有那套。

存在的理由是路线图阶段 2 第 4 项（详版「任务 3（简版）」）那句话——
「复用 `llm/` 既有单点，禁止在工具调用点自拼
try/except + sleep（规矩 6）」。今天工具那一跳的现状是：`reflow._executed` 只捕两条自有异常
并折成话术，**一次都不重试、没有工具级超时、也不进任何熔断桶**——桶是按 `(模型名, 失败族)` 分的，
而工具的名字压根不在任何一次 `run_call` 里出现过。于是一条反复挂起的检索网关会被模型点多少次
就打多少次，`agent_total_budget_seconds=180` 是唯一的止损，而它在**节点之间**才生效。

七条口径，每条都对应一个「看起来更简单的写法」：

1. **决策仍只走 `policy.decide`，本模块不出现第二个「该不该再试一次」。** 实现方式是把这一次
   工具调用当成一条**单成员链**喂给 `run_call`：`chain=CallChain((target,))` ⇒
   `has_fallback` 恒为假 ⇒ 不可重试的 kind 一律落到 `REFUSE_WITH_SOURCES`，可重试的 kind 走
   `RETRY_SAME_MODEL`（睡退避、再打一次）。所以「重试」这件事没有任何一行是新写的，
   `backoff_delay_ms` / `retry_after_ms` / `estimated_backoff_total_ms` 全部照旧生效。
   自写一个 `for attempt in range(n)` 环的话，`Retry-After` 与全抖动退避就各有一份漂移的机会。
2. **超时是协作式的，抢占不了线程**——本模块最大的有损项，读结论时先看这条。判据只在**尝试边界**
   上：进 `run_call` 之前一次、每次 attempt 之前一次。因此「工具真的挂在那儿不返回」时
   `timeout_seconds` **不会**把它打断，那一发的墙钟上界是工具自己那次 RPC 的传输超时
   （`kb_search` 里是 `llm/` 那条通路，MCP 那一族是它自己的客户端超时）。
   真抢占要另起线程并把 `Session` 改成工厂（`ActorContext.session` 的 docstring 末段写的就是
   这条边），而那会同时废掉「审计的 `step` 序 == 副作用序」（定案 5 串行执行的前提）。
   本模块兑的是另一半：**不让一次工具把整轮预算烧穿**——它给 `run_call` 的重试环加了一条
   「到点就别再试」的边界，以及一个把超时折进既有分类表的信号。
3. **不新增 `FailureKind`（规矩 8）**：`policy.ToolTimeoutError` 携带 `FIRST_TOKEN_TIMEOUT`。
   连带的三件事（不可重试 / 进 transport 桶 / 语义同源）都写在它自己的 docstring 里。
   新增一个成员的代价是「该重试的不重试」与「熔断永远空桶」，都比多一个枚举成员难查。
4. **桶键是 `tool:<注册名>`，与模型桶同族不同前缀。** 前缀字面量只在本模块出现一次
   （`tool_target`），调用点不许自己拼——两处拼前缀的话，改一处会让桶静默分裂成两个，
   表现是「熔断器好像从来不开闸」。名字必须来自注册表（`ResolvedTool.spec.name`，注册期过了
   `gate.check_identifier`），**不能是模型回传的那串**：让模型控制熔断桶的键，等于给它一条
   「每次换个名字就能把一个挂掉的工具打到永远」的通路，而那条串的长度也不受 `audit_log.target_id`
   的 64 约束。
5. **「一次都没打出去」不进工具桶。** 入口那一支（deadline 已过）在 `run_call` **之前**抛，
   因为 `run_call` 对任何 attempt 异常都会 `record_failure`；一次没派发的超时若记进 transport 桶，
   累积五次（`BreakerPolicy.failure_threshold` 的默认）就会把一个健康的工具停派 30 秒，
   而运维看到的是「熔断开了」但日志里没有一次真故障。反之**尝试之间的**那次超时
   （attempt ≥ 2）**会**记一笔——它至少跟在一次真失败之后，「反复打不完预算的工具正该被停派」
   是这个方向上更好的默认，代价是阈值上「一次真故障 + 一次止损 = 两笔」，
   而两笔在 `model_call` 事件里仍分得开（kind 不同：NETWORK / CONNECT_TIMEOUT vs
   FIRST_TOKEN_TIMEOUT）。
6. **异常契约：把 `run_call` 包起来的那层壳拆掉。** `ModelCallError` 是**模型调用**的外壳，
   工具调用点认不出它底下是「参数没过闸」还是「上游挂了」还是「我们自己的 bug」。所以这里把
   `__cause__` 原样交回去：`ToolArgumentError` / `ToolExecutionError` / 一个 `TypeError`
   都照实冒泡（`reflow._executed` 的两条既有分支因此一字不改地继续成立），
   只有 `__cause__ is None` 那一种外壳会漏到调用点——那是**熔断未放行**，
   `run_call` 里唯一不带成因的终态。反过来让调用点自己认 `ModelCallError` 再去 `__cause__` 里翻，
   就是把「这条链有没有下一环」这个判据抄一份到 `services/`。
7. **账照旧走 `on_report`，不新增第七类事件。** 一次工具尝试的每一拍都会发一条 `CallReport`，
   它的 `model` 就是 `tool:<注册名>` ⇒ 既有的 `model_call` 事件天然多出「工具那一行」，
   看板按前缀就能把模型账与工具账分开。加一类 `tool_attempt` 事件或给 `ToolTrace` 加一个
   `attempts` 字段都是第二份真值：轨迹说「这条调用花了多久、成没成」，账说「它打了几次、
   每次谁判的」，两个问题不该由同一行答。

**重试次数取哪一份策略**：复用 `wiring.retry_policy_from_settings`（`LLM_MAX_ATTEMPTS`，默认 3），
不新增 `AGENT_TOOL_MAX_ATTEMPTS`。三条理由：(a) 退避曲线全仓只有一套（`llm_retry_base_ms` /
`llm_retry_cap_ms` 被 embedding、rerank、读侧共用），再开一个「工具专用次数」就是让同一把节奏
多一个解释者；(b) 那个数的正确取值不随部署变，随「有没有人在等」变——而工具那一跳**有人等**
（一问一答的流里），所以读侧那条 `_READ_MAX_ATTEMPTS = 1` 的理由在这里不成立，写侧那套 3 才对；
(c) **次数只是上界，deadline 才是执法者**：本模块真正收紧的是「到点就别再试」，
把次数做成可配旋钮会让人以为调它就能控制延迟，而控制延迟的是 `agent_tool_timeout_seconds`。
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import NoReturn

from .breaker import CircuitBreaker
from .call import CallChain, CallReport, ModelCallError, run_call
from .policy import RetryPolicy, ToolTimeoutError

#: 熔断桶与 `model_call` 账里的工具前缀。**只此一处**（口径 4）。
TOOL_TARGET_PREFIX = "tool:"


def tool_target(name: str) -> str:
    """注册过的工具名 → 熔断桶键与账里的 `model` 列。

    收的是**注册名**而不是模型回传的字节（口径 4）。空串在 `CallChain.__post_init__` 那一层
    就会被拒（「调用链里有空模型名」），所以这里不重复判——重复判的下场是两处的判据漂移，
    而漂移的方向永远是更宽的那一侧。
    """
    return TOOL_TARGET_PREFIX + name


@dataclass(frozen=True, slots=True)
class AttemptBudget:
    """一次工具尝试的预算与注入缝。

    收成**一个**对象而不是把五个缝散在函数签名上，是为了让「时钟、退避、熔断器、账」这四样
    在装配点只有一个来源：`AgentNodes` 已经持有 `clock` / `sleeper` / `rng` / `breaker` /
    `on_call`，散着传就会长出「工具用注入钟而退避用真 `time.sleep`」这种一半真一半替身的组合
    （那正是 `tests/test_agent_nodes.py` 里最难查的一类：用例全绿而生产行为不同）。

    frozen + slots 与 `AgentNodes` / `ActorContext` 同一取向：它会被同一轮里的每条工具调用共享，
    就地改它等于让「同一轮问答里前后两条工具的超时不一样」成为可能。
    """

    #: 重试次数与退避曲线（见模块 docstring 末段：复用写侧那一份）
    retry: RetryPolicy
    #: 单次工具尝试的墙钟上界（秒）。**协作式**，见口径 2
    timeout_seconds: float
    #: `time.monotonic` 口径，与 `AgentState.started_at` / `deadline` 同一个数系（定案 12）
    clock: Callable[[], float]
    sleeper: Callable[[float], None] = time.sleep
    rng: Callable[[], float] = random.random
    breaker: CircuitBreaker | None = None
    on_report: Callable[[CallReport], None] | None = None

    def __post_init__(self) -> None:
        if isinstance(self.timeout_seconds, bool) or self.timeout_seconds <= 0:
            msg = f"timeout_seconds 须是正数，收到 {self.timeout_seconds!r}"
            raise ValueError(msg)
        for label, hook in (("clock", self.clock), ("sleeper", self.sleeper), ("rng", self.rng)):
            if not callable(hook):
                raise ValueError(f"{label} 必须可调用——本层不读墙上时钟，一律由装配点注入")

    def deadline_of(self, started: float, hard_deadline: float) -> float:
        """本次尝试的生效 deadline = `min(整轮 deadline, 起点 + 工具超时)`。

        取 `min` 而不是只用工具超时：`agent_tool_timeout_seconds` 是一个**上界旋钮**，
        它不该有能力把整轮预算放宽。反过来只用 `hard_deadline`，工具级超时那件事就没有落地——
        两个数必须一起读，所以这个函数是它们唯一的合流处（写两遍 `min(...)` 就会漂移）。
        """
        return min(hard_deadline, started + self.timeout_seconds)


def run_tool_attempt[T](
    action: Callable[[], T],
    *,
    name: str,
    budget: AttemptBudget,
    hard_deadline: float,
) -> T:
    """跑一次工具调用：超时边界 + 既有重试环 + 既有熔断桶，返回工具自己的结果。

    `action` 是**零参闭包**（与 `tools/upstream.py:call_upstream` 同一取舍）：传参数就要收
    `*args, **kwargs`，而那样 `action(*args)` 的类型彻底退化成 `Any`。调用点写
    `lambda: resolved.call(dict(call.arguments), actor)` 一行就够。

    `name` 是注册名，桶键由 `tool_target(name)` 算（口径 4）。`hard_deadline` 是整轮那一条
    （`AgentState.deadline`），与 `clock` 同一个数系。

    抛出的形状（口径 6）：
    - 工具自己抛的异常原样冒泡（含 `ToolArgumentError` / `ToolExecutionError` / 任何真 bug）；
    - 我们的时钟到点 → `policy.ToolTimeoutError`；
    - 熔断未放行 → `ModelCallError`（`kind is None`、`detail["blocking_groups"]` 有值、
      一次都没打出去）。**只有这一种**外壳会漏到调用点。
    """
    target = tool_target(name)
    started = budget.clock()
    deadline = budget.deadline_of(started, hard_deadline)
    if started >= deadline:
        # 在 run_call 之前抛：这一支一次都没打出去，不该记进工具桶（口径 5）
        raise _timeout(target, budget.timeout_seconds, deadline - started)

    def _attempt(_model: str) -> T:
        # 唯一一处「到点就别再试」：它让 run_call 的重试环有了时间边界，而判据仍然只有一条
        if budget.clock() >= deadline:
            raise _timeout(target, budget.timeout_seconds, 0.0)
        return action()

    try:
        return run_call(
            _attempt,
            chain=CallChain((target,)),
            retry=budget.retry,
            breaker=budget.breaker,
            sleeper=budget.sleeper,
            rng=budget.rng,
            on_report=budget.on_report,
        )
    except ModelCallError as exc:
        _propagate(exc)


def _propagate(exc: ModelCallError) -> NoReturn:
    """拆掉 `run_call` 的壳，交回工具自己抛出的那一个异常（口径 6）。

    写成独立函数而不是在 handler 里 `raise _unwrap(exc)`，是为了**不写 `from`**：
    B904 会要求 `raise ... from err`，而这里任何 `from` 都是破坏性的——`from exc` 会把
    `ToolExecutionError.__cause__` 改写成 ModelCallError，`from None` 会把它清成 None，
    而那条链是 `tools/upstream.py:call_upstream` 用 `from exc` 特意留下的排查线索，
    也是 `classify` 唯一认得的东西（它只追 `__cause__`，不追 `__context__`）。
    裸重抛只动 `__context__`（实测：`__cause__` 逐字保留），而 `__context__` 不参与任何判定。
    """
    cause = exc.__cause__
    if cause is None:
        # run_call 里唯一不带成因的终态：熔断未放行，一次都没打出去（口径 5）
        raise exc
    raise cause


def _timeout(target: str, timeout_seconds: float, remaining: float) -> ToolTimeoutError:
    """超时信号的文案。**不含上游原文**（`call.py` 口径 7 的同一条），只含我们自己配的两个数。"""
    return ToolTimeoutError(
        f"工具 {target} 的墙钟已到点（上限 {timeout_seconds}s，剩余预算 {remaining:.3f}s）"
    )


__all__ = [
    "TOOL_TARGET_PREFIX",
    "AttemptBudget",
    "run_tool_attempt",
    "tool_target",
]
