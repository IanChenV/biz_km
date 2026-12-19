"""`run_tool_attempt` 把既有那三样（重试环 / 熔断桶 / 分类表）套在工具那一跳上，所以三样都得真跑。

断言的重点不是「有没有重试」，而是那些**只有把两件事放一起才看得出来**的形状：

1. **到点停下的是 deadline，不是次数。** 路线图那一格要的是「工具级超时先于整轮预算触发」，
   所以本文件的钟全是手拨的（`AgentState.deadline` 同一个数系）。用例刻意把
   `max_attempts` 调到跑不满（上界五次，实际两次就被截住），否则「停了」有两种解释，
   而其中一种（次数用尽）恰好是这格要否证的东西。
2. **超时不新增 `FailureKind`（规矩 8）**：携带的既有成员带来三件连带（不可重试 / 进 transport 桶 /
   语义同源），这几件必须逐个真读，否则「复用了」只是一句意图。
3. **「一次都没打出去」不进桶**（口径 5）。入口那一支与 attempt ≥ 2 那一支都抛同一个信号，
   但对熔断是两种账——只断「抛了 `ToolTimeoutError`」分不出这两支，而写错的代价是
   「一个健康工具被停派 30 秒」。
4. **异常契约**（口径 6）：`reflow._executed` 的两条既有分支靠的是「工具自己抛的那个异常原样回来」，
   所以这里断的是**对象身份**与 `__cause__` 的身份，不是类型名。`from exc` 与 `from None` 两种
   「看起来更规范」的写法都会把 `tools/upstream.py` 特意留下的那条成因链改掉，而
   `classify` 只追 `__cause__`。

末尾两节是接线之外的两条纪律：桶键前缀在源码里只许出现一次（口径 4），时钟只许从注入缝进来
（定案 12，与本仓其余 AST 门禁同样按节点数不按子串——本文件的 docstring 里就写着 `tool:`）。
"""

from __future__ import annotations

import ast
from pathlib import Path

import httpx
import openai
import pytest

from kb.llm import policy as policy_module
from kb.llm import tool_attempt as tool_attempt_module
from kb.llm.breaker import (
    FAILURE_GROUP_TRANSPORT,
    BreakerPolicy,
    CircuitBreaker,
)
from kb.llm.call import ModelCallError
from kb.llm.classify import classify_exception, failure_group, is_breaker_relevant
from kb.llm.policy import (
    Action,
    FailureKind,
    KindedFailureError,
    RetryPolicy,
    StreamFailureError,
    ToolTimeoutError,
    is_retryable,
)
from kb.llm.tool_attempt import TOOL_TARGET_PREFIX, AttemptBudget, run_tool_attempt, tool_target
from kb.services.agent.tool import ToolExecutionError

#: 被测模块的源文件——三处按 AST 的判据都读它，不读 `Path(__file__)` 拼出来的相对路径。
_SOURCE = Path(tool_attempt_module.__file__ or "").read_text(encoding="utf-8")

_NAME = "kb_search"
_TARGET = "tool:kb_search"
_URL = "https://dashscope.invalid/compatible-mode/v1/chat/completions"


class _Clock:
    """工具级超时全靠时钟推进来兑现，所以这里的 `now` 是测试手拨的（定案 12）。"""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class _SpyBreaker(CircuitBreaker):
    """真状态机 + 一本调用账。只加记录，不改行为。"""

    def __init__(self, policy: BreakerPolicy, clock: _Clock) -> None:
        super().__init__(policy, clock)
        self.failures: list[tuple[str, str]] = []
        self.successes: list[tuple[str, str]] = []

    def record_failure(self, model: str, group: str = "server") -> None:
        self.failures.append((model, group))
        super().record_failure(model, group)

    def record_success(self, model: str, group: str = "server") -> None:
        self.successes.append((model, group))
        super().record_success(model, group)


def _budget(
    *,
    clock: _Clock,
    timeout_seconds: float = 30.0,
    attempts: int = 3,
    breaker: CircuitBreaker | None = None,
    reports: list[object] | None = None,
) -> tuple[AttemptBudget, list[float]]:
    """一份预算 + 它的 sleeper 账。`sleeper` 只记账不推钟：退避时长那条链在
    `test_llm_call.py` 已经钉过，这里要钉的是「到点就别再试」。"""
    sleeps: list[float] = []
    budget = AttemptBudget(
        retry=RetryPolicy(max_attempts=attempts, backoff_base_ms=100, backoff_cap_ms=400),
        timeout_seconds=timeout_seconds,
        clock=clock,
        sleeper=sleeps.append,
        rng=lambda: 1.0,
        breaker=breaker,
        on_report=reports.append if reports is not None else None,
    )
    return budget, sleeps


def _network() -> openai.APIConnectionError:
    return openai.APIConnectionError(request=httpx.Request("POST", _URL))


def _tool_failure(*, chained: BaseException | None = None) -> ToolExecutionError:
    """工具自己的失败：`tools/upstream.py:call_upstream` 的形状是 `raise ... from 上游异常`。"""
    try:
        if chained is not None:
            raise chained
        raise RuntimeError("工具里的一行真 bug")
    except BaseException as exc:  # 就是要造一个带成因的自有异常，不是宽捕
        raise ToolExecutionError("工具执行失败") from exc


# --- 桶键与账（口径 4 / 7）--------------------------------------------------------


def test_the_bucket_and_the_ledger_both_use_the_prefixed_name() -> None:
    """注册名进桶必须带前缀，且**只**带前缀那一个形状。

    裸名会与模型桶同族不同键，两处拼前缀则会让桶静默分裂成两个——表现是「熔断器好像从来不开闸」，
    而没有任何一行报错。账那一侧同理：看板按前缀把模型账与工具账分开，漏前缀就是工具尝试冒充模型。
    """
    clock = _Clock()
    breaker = _SpyBreaker(BreakerPolicy(), clock)
    reports: list[object] = []
    budget, _sleeps = _budget(clock=clock, breaker=breaker, reports=reports)

    got = run_tool_attempt(lambda: "答案", name=_NAME, budget=budget, hard_deadline=clock.now + 180)
    assert got == "答案"

    assert [report.model for report in reports] == [_TARGET]  # type: ignore[attr-defined]
    assert {model for model, _group in breaker.successes} == {_TARGET}
    assert breaker.failures == []
    # 反证：那条串自己一次都没光着出现过
    assert tool_target(_NAME) == _TARGET
    assert _NAME not in {model for model, _group in breaker.successes}


def test_the_prefix_literal_is_written_once() -> None:
    """前缀字面量在全模块只许出现一次（口径 4）。

    按 AST 数常量而不是按子串扫源码：本文件的 docstring 与 `run_tool_attempt` 的文案里都写着
    `tool:`，按子串判会把说明文字数成违规，而漏掉的恰恰是「有人直接写了个字面量」那一种。
    """
    tree = ast.parse(_SOURCE)
    # 只数**整串相等**的字面量：模块 docstring 里成段写着 `tool:<注册名>`，按「包含」判会把
    # 说明文字数成违规。整串相等恰好抓住真正要抓的那两种写法——`"tool:" + name`
    # 与 `f"tool:{name}"`（f-string 在 AST 里就是一段常量 + 一段表达式）。
    bare = [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value == "tool:"
    ]
    # 一次是 `TOOL_TARGET_PREFIX = "tool:"` 的定义本身
    assert len(bare) == 1, f"前缀字面量出现 {len(bare)} 次，桶键会有两个解释者"
    assert TOOL_TARGET_PREFIX == "tool:", "常量值改了而这里有字面量，上面的计数就不成立了"


# --- 重试：复用既有那张决策表（口径 1）--------------------------------------------


def test_a_transient_fault_is_retried_under_the_same_target() -> None:
    """可重试的 kind 在同一条单成员链上走 `RETRY_SAME_MODEL`——没有一行新写的重试环。"""
    clock = _Clock()
    reports: list[object] = []
    budget, sleeps = _budget(clock=clock, attempts=3, reports=reports)
    calls: list[int] = []

    def action() -> str:
        calls.append(len(calls))
        if len(calls) < 3:
            raise _network()
        return "第三次才通"

    got = run_tool_attempt(action, name=_NAME, budget=budget, hard_deadline=clock.now + 180)
    assert got == "第三次才通"

    assert len(calls) == 3
    assert len(sleeps) == 2, "两次退避，第三次成功前不再睡"
    kinds = [(report.kind, report.action) for report in reports]  # type: ignore[attr-defined]
    assert kinds == [
        (FailureKind.NETWORK, Action.RETRY_SAME_MODEL),
        (FailureKind.NETWORK, Action.RETRY_SAME_MODEL),
        (None, None),
    ]
    assert {report.model for report in reports} == {_TARGET}  # type: ignore[attr-defined]


def test_a_tool_failure_the_classifier_cannot_place_gets_one_attempt() -> None:
    """裸 `ToolExecutionError`（无成因）落 `UNKNOWN` ⇒ 一次都不重试。

    这一条挡的是「双重重试嵌套」：`kb_search` 把检索失败包成自有异常时用的是
    `from RetrievalUnavailableError`，而 `classify` 认不出 `AppError` 系 ⇒ UNKNOWN。
    若这里自己再套一层 `for attempt in range(3)`，工具内的 3 跳会与这里的 3 跳乘成 9 跳。
    """
    clock = _Clock()
    reports: list[object] = []
    budget, sleeps = _budget(clock=clock, attempts=3, reports=reports)
    calls = 0

    def action() -> str:
        nonlocal calls
        calls += 1
        raise _tool_failure()

    with pytest.raises(ToolExecutionError):
        run_tool_attempt(action, name=_NAME, budget=budget, hard_deadline=clock.now + 180)

    assert calls == 1
    assert sleeps == []
    assert [report.kind for report in reports] == [FailureKind.UNKNOWN]  # type: ignore[attr-defined]


def test_the_tool_exception_bubbles_up_with_its_cause_intact() -> None:
    """交回调用点的是**工具那一个对象**，且 `__cause__` 逐字保留（口径 6）。

    `reflow._executed` 靠 `except ToolExecutionError` 分派话术与 `dispatched`；让它去认
    `ModelCallError` 再翻 `__cause__`，等于把「这条链有没有下一环」抄进 `services/`。
    断身份不断类型：`from exc` 那种「更规范」的写法会造出一个同类型但成因被改写的对象。
    """
    clock = _Clock()
    breaker = _SpyBreaker(BreakerPolicy(), clock)
    root = _network()
    budget, _sleeps = _budget(clock=clock, attempts=3, breaker=breaker)
    calls = 0

    def action() -> str:
        nonlocal calls
        calls += 1
        raise _tool_failure(chained=root)

    with pytest.raises(ToolExecutionError) as caught:
        run_tool_attempt(action, name=_NAME, budget=budget, hard_deadline=clock.now + 180)

    # 成因是 NETWORK（可重试）⇒ 烧满三次，第三次仍交回同一个工具异常
    assert calls == 3
    assert caught.value.__cause__ is root
    assert type(caught.value.__context__) is ModelCallError, "裸重抛只动 __context__"
    assert [model for model, _group in breaker.failures] == [_TARGET] * 3
    assert {group for _model, group in breaker.failures} == {FAILURE_GROUP_TRANSPORT}


# --- 超时：deadline 才是执法者（口径 2）------------------------------------------


def test_the_effective_deadline_is_the_tighter_of_the_two() -> None:
    """`min(整轮 deadline, 起点 + 工具超时)`：工具超时是**上界旋钮**，不能放宽整轮预算。"""
    budget, _sleeps = _budget(clock=_Clock(), timeout_seconds=30.0)

    assert budget.deadline_of(started=1000.0, hard_deadline=1180.0) == 1030.0
    assert budget.deadline_of(started=1000.0, hard_deadline=1005.0) == 1005.0


def test_the_retry_stops_at_the_tool_deadline_not_at_the_attempt_cap() -> None:
    """路线图那一格的机制本体：每跳都「成功地把预算烧掉一段」的挂起工具，被工具超时截住。

    `max_attempts=5` 而实际只打了 2 次，所以「停了」不能读成「次数用尽」。整轮预算
    （`agent_total_budget_seconds=180`）在钟上还剩一大截时工具级超时已经触发——
    这正是「先于整轮预算」那一句的替身级形状。
    """
    clock = _Clock()
    reports: list[object] = []
    budget, _sleeps = _budget(clock=clock, timeout_seconds=30.0, attempts=5, reports=reports)
    hard_deadline = clock.now + 180
    calls = 0

    def action() -> str:
        """每跳 25s 后抛一个可重试的传输故障：单看每一跳都没坏，合起来烧穿预算。"""
        nonlocal calls
        calls += 1
        clock.advance(25.0)
        raise _network()

    with pytest.raises(ToolTimeoutError) as caught:
        run_tool_attempt(action, name=_NAME, budget=budget, hard_deadline=hard_deadline)

    assert calls == 2, "第三次进门前就该被 deadline 截住，而不是烧满五次上界"
    assert clock.now < hard_deadline, "工具级超时先于整轮预算触发"
    assert caught.value.kind is FailureKind.FIRST_TOKEN_TIMEOUT
    kinds = [report.kind for report in reports]  # type: ignore[attr-defined]
    assert kinds == [FailureKind.NETWORK, FailureKind.NETWORK, FailureKind.FIRST_TOKEN_TIMEOUT]


def test_the_round_budget_wins_when_it_is_tighter_than_the_tool_timeout() -> None:
    """整轮只剩 5s 而工具上限 30s：生效的是 5s，工具没有把预算放宽的能力。"""
    clock = _Clock()
    hard_deadline = clock.now + 5
    budget, _sleeps = _budget(clock=clock, timeout_seconds=30.0, attempts=5)
    calls = 0

    def action() -> str:
        nonlocal calls
        calls += 1
        clock.advance(10.0)
        raise _network()

    with pytest.raises(ToolTimeoutError):
        run_tool_attempt(action, name=_NAME, budget=budget, hard_deadline=hard_deadline)

    assert calls == 1


def test_an_expired_budget_touches_neither_the_tool_nor_the_breaker() -> None:
    """入口那一支（deadline 已过）在 `run_call` **之前**抛：一次都没打出去就不该记桶（口径 5）。

    写进桶的代价是累积五次就把健康工具停派 30 秒，而日志里一次真故障都没有。
    """
    clock = _Clock()
    breaker = _SpyBreaker(BreakerPolicy(), clock)
    reports: list[object] = []
    budget, _sleeps = _budget(clock=clock, breaker=breaker, reports=reports)
    calls = 0

    def action() -> str:
        nonlocal calls
        calls += 1
        return "不该跑到这儿"

    with pytest.raises(ToolTimeoutError):
        run_tool_attempt(action, name=_NAME, budget=budget, hard_deadline=clock.now)

    assert calls == 0
    assert breaker.failures == []
    assert reports == [], "一次没派发的止损不该在 `model_call` 账上冒充一次尝试"


def test_a_timeout_between_attempts_does_reach_the_transport_bucket() -> None:
    """与上一条**同信号、相反记账**：attempt ≥ 2 的那次止损跟在一次真失败之后，正该计数。

    两支撑在一起才叫判据：只留上面那条，「反复打不完预算的工具」就永远不会被停派；
    只留这条，一次没打出去的止损会把健康工具关进 30 秒的黑屋。
    """
    clock = _Clock()
    breaker = _SpyBreaker(BreakerPolicy(), clock)
    budget, _sleeps = _budget(clock=clock, timeout_seconds=30.0, attempts=5, breaker=breaker)

    def action() -> str:
        clock.advance(40.0)
        raise _network()

    with pytest.raises(ToolTimeoutError):
        run_tool_attempt(action, name=_NAME, budget=budget, hard_deadline=clock.now + 180)

    assert breaker.failures == [(_TARGET, FAILURE_GROUP_TRANSPORT)] * 2


# --- 熔断未放行：唯一漏到调用点的外壳（口径 5 / 6）--------------------------------


def test_a_blocked_tool_surfaces_the_shell_without_any_dispatch() -> None:
    """`__cause__ is None` 是 `run_call` 里唯一不带成因的终态，也就是「一次都没打出去」。

    调用点因此可以只判形状不判文案。它必须**不被拆掉**：`reflow` 要把它折成
    「工具当前不可派」而不是「工具坏了」——前者的处置是等熔断冷却，后者是去查上游。
    """
    clock = _Clock()
    breaker = _SpyBreaker(BreakerPolicy(failure_threshold=1, min_calls=1, open_seconds=30.0), clock)
    breaker.record_failure(_TARGET, FAILURE_GROUP_TRANSPORT)
    reports: list[object] = []
    budget, _sleeps = _budget(clock=clock, breaker=breaker, reports=reports)
    calls = 0

    def action() -> str:
        nonlocal calls
        calls += 1
        return "不该跑到这儿"

    with pytest.raises(ModelCallError) as caught:
        run_tool_attempt(action, name=_NAME, budget=budget, hard_deadline=clock.now + 180)

    assert calls == 0
    assert caught.value.__cause__ is None
    assert caught.value.kind is None
    assert caught.value.detail["blocking_groups"] == [FAILURE_GROUP_TRANSPORT]
    # 熔断挡下也算一次尝试的账：不发账就成了「这次调用一条记录都没有」
    assert [report.action for report in reports] == [Action.FALLBACK_MODEL]  # type: ignore[attr-defined]


def test_a_block_after_a_real_failure_hands_back_the_tool_error() -> None:
    """阈值=1 时，第一次失败当场开闸，第二次被挡——交回的是**工具那个异常**，不是外壳。

    这一格是上一条的边界：外壳只在「零次派发」时漏出来。写错成「凡被挡皆抛外壳」会让
    `reflow` 把一次真失败读成「熔断冷却中」，处置方向整个反过来。
    """
    clock = _Clock()
    breaker = _SpyBreaker(BreakerPolicy(failure_threshold=1, min_calls=1, open_seconds=30.0), clock)
    budget, _sleeps = _budget(clock=clock, attempts=5, breaker=breaker)
    calls = 0

    def action() -> str:
        nonlocal calls
        calls += 1
        raise _tool_failure(chained=_network())

    with pytest.raises(ToolExecutionError):
        run_tool_attempt(action, name=_NAME, budget=budget, hard_deadline=clock.now + 180)

    assert calls == 1, "第二次进门前就被熔断挡住，不该再捶上游"
    assert breaker.state(_TARGET, FAILURE_GROUP_TRANSPORT).name == "OPEN"


# --- 不新增 FailureKind（口径 3 / 规矩 8）----------------------------------------


def test_the_timeout_signal_carries_an_existing_kind_and_its_three_consequences() -> None:
    """复用 `FIRST_TOKEN_TIMEOUT` 的三件连带逐个真读，别把「复用了」写成意图。

    1. 不可重试 ⇒ 到点后不再重跑工具；2. 进 transport 桶 ⇒ 反复挂起的通路会被停派；
    3. 它是 `KindedFailureError` 但**不是**流式信号——基类存在的全部理由就是这件事
    （`classify` 只认基类一个名字，工具那一族不是流）。
    """
    signal = ToolTimeoutError("工具墙钟到点")

    assert signal.kind is FailureKind.FIRST_TOKEN_TIMEOUT
    assert issubclass(ToolTimeoutError, KindedFailureError)
    assert not issubclass(ToolTimeoutError, StreamFailureError)
    assert classify_exception(signal) is FailureKind.FIRST_TOKEN_TIMEOUT
    assert is_retryable(signal.kind) is False
    assert is_breaker_relevant(signal.kind) is True
    assert failure_group(signal.kind) == FAILURE_GROUP_TRANSPORT


def test_a_kind_carrying_class_that_forgets_its_kind_is_an_error_not_a_silent_unknown() -> None:
    """漏写 `kind` 必须是报错，不是静默落 `UNKNOWN`（否则「熔断永远空桶」重新成立）。

    两半一起断才叫闸：**(a)** 真造一个忘记覆盖的子类，读 `.kind` 当场 `AttributeError`；
    **(b)** 基类那一行**只有注解没有赋值**——给它一个默认值（哪怕是 `UNKNOWN`）就会让 (a)
    变成「悄悄不熔断」。基类住在 `policy.py` 而不是本模块，所以判据读那份源文件。
    """

    class _ForgetfulError(KindedFailureError):
        pass

    forgetful = _ForgetfulError("一条说明性的文案")
    with pytest.raises(AttributeError):
        assert forgetful.kind  # type: ignore[attr-defined]

    policy_source = Path(policy_module.__file__ or "").read_text(encoding="utf-8")
    declared = [
        node
        for node in ast.walk(ast.parse(policy_source))
        if isinstance(node, ast.AnnAssign)
        and isinstance(node.target, ast.Name)
        and node.target.id == "kind"
    ]
    assert len(declared) == 1, "基类那行注解不见了，或被复制成了第二处"
    assert declared[0].value is None, "基类给了默认 kind，等于让漏写变成一个静默决定"


# --- 构造期闸与注入缝 -------------------------------------------------------------


@pytest.mark.parametrize("bad", [0, 0.0, -1.0, True, False])
def test_the_budget_construction_rejects_timeouts_that_would_disable_themselves(
    bad: object,
) -> None:
    """`timeout_seconds` 必须是正数。

    `True` 那一格不是洁癖：`bool` 是 `int` 的子类，`True <= 0` 为假，于是「一分钟都不许等」
    会变成一个「1 秒」的静默配置。0 更坏——它会让入口那一支恒真，工具一次都跑不到。
    """
    with pytest.raises(ValueError, match="正数"):
        AttemptBudget(retry=RetryPolicy(), timeout_seconds=bad, clock=_Clock())  # type: ignore[arg-type]


@pytest.mark.parametrize("hook", ["clock", "sleeper", "rng"])
def test_the_injection_seams_are_all_checked(hook: str) -> None:
    """三枚钩子不可调用就直接拒：本层不读墙上时钟，一半真一半替身的组合最难查。"""
    fields: dict[str, object] = {
        "retry": RetryPolicy(),
        "timeout_seconds": 30.0,
        "clock": _Clock(),
        "sleeper": lambda _seconds: None,
        "rng": lambda: 0.5,
    }
    fields[hook] = "not-callable"

    with pytest.raises(ValueError, match="可调用"):
        AttemptBudget(**fields)  # type: ignore[arg-type]


def test_the_module_keeps_time_behind_the_injected_clock() -> None:
    """只有 `sleeper` 的默认值允许碰 `time`，别处一律走 `budget.clock`（定案 12）。

    顺手 `time.monotonic()` 的写法在替身级不会红——它只是让「到没到点」变成不可控的时序，
    于是那发验收用例（工具级超时先于整轮预算）会在慢机器上偶发红，而红话指向不了成因。
    """
    tree = ast.parse(_SOURCE)
    called = {
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "time"
    }
    referenced = {
        node.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "time"
    }
    imports = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }

    assert called == set(), "本模块一次都不自己读钟、也不自己睡——两者都只在注入的缝上发生"
    # `sleeper` 的默认值 `time.sleep` 是**取值**而不是调用，它是这里唯一允许出现的 `time.*`
    assert referenced == {"sleep"}
    assert "datetime" not in imports
