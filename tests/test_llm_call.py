"""`run_call` 是把 policy / breaker / classify 接成一条循环的地方，所以三者都得真跑。

断言的重点不是「调了几次」，而是那些**看起来对、其实错**的形状：
探测配额被闸门白烧（模型对本进程永久锁死）、成功后只结算一个失败族（另两族的半开配额
永不回落）、`FALLBACK` 在没有下一个模型时被实现成「同一模型再来一遍」（无限循环）、
以及把上游原文带进 `message`（会顺着响应体与 `ingest_job.last_error` 泄出去）。

末尾那一节是流式接进来之后补的：`stream_started` 必须传到 `decide`（不传就是「半截答案
后来一遍」），而交接后的结算点只能记族、只能发一条账、永远不许产出重试——动作交出去给
调用方看，没有下一环可执行。
"""

from __future__ import annotations

from typing import Any

import httpx
import openai
import pytest

from kb.llm.breaker import FAILURE_GROUPS, BreakerPolicy, BreakerState, CircuitBreaker
from kb.llm.call import (
    BREAKER_GROUPS,
    CallChain,
    CallReport,
    ModelCallError,
    blocking_groups,
    run_call,
    settle_stream_failure,
)
from kb.llm.policy import Action, FailureKind, RetryPolicy

_URL = "https://dashscope.invalid/compatible-mode/v1/embeddings"


class _Clock:
    """熔断器的时间由测试推进，不靠真睡。"""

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


class _Script:
    """逐步脚本：异常实例就抛，其余值就返回。超出脚本长度直接炸。"""

    def __init__(self, *steps: object) -> None:
        self.steps = list(steps)
        self.seen: list[str] = []

    def __call__(self, model: str) -> object:
        self.seen.append(model)
        if not self.steps:
            raise AssertionError(f"{model} 上的调用超出了脚本长度")
        step = self.steps.pop(0)
        if isinstance(step, BaseException):
            raise step
        return step


def _chain(*models: str) -> CallChain:
    return CallChain(models)


def _timeout() -> openai.APITimeoutError:
    return openai.APITimeoutError(httpx.Request("POST", _URL))


def _network() -> openai.APIConnectionError:
    return openai.APIConnectionError(request=httpx.Request("POST", _URL))


def _status_error(
    cls: type[openai.APIStatusError],
    status_code: int,
    headers: dict[str, str] | None = None,
) -> openai.APIStatusError:
    response = httpx.Response(
        status_code,
        request=httpx.Request("POST", _URL),
        headers=headers or {},
        json={"error": {"message": "upstream text"}},
    )
    return cls("upstream text", response=response, body=None)


def _rate_limited(hint: str | None = None) -> openai.RateLimitError:
    headers = {"retry-after": hint} if hint is not None else None
    return _status_error(openai.RateLimitError, 429, headers)


def _bad_request() -> openai.BadRequestError:
    return _status_error(openai.BadRequestError, 400)


def _policy(attempts: int = 3, cap_ms: int = 800) -> RetryPolicy:
    return RetryPolicy(max_attempts=attempts, backoff_base_ms=100, backoff_cap_ms=cap_ms)


def _breaker(*, threshold: int = 5, probes: int = 1) -> tuple[_SpyBreaker, _Clock]:
    clock = _Clock()
    breaker = _SpyBreaker(
        BreakerPolicy(
            failure_threshold=threshold,
            min_calls=threshold,
            open_seconds=30.0,
            max_open_seconds=120.0,
            half_open_max_probes=probes,
        ),
        clock,
    )
    return breaker, clock


def _open_bucket(breaker: _SpyBreaker, model: str, group: str) -> None:
    for _ in range(breaker.policy.failure_threshold):
        breaker.record_failure(model, group)
    assert breaker.state(model, group) is BreakerState.OPEN


def _run(script: _Script, **kwargs: Any) -> object:
    """公共参数收口，让每条用例只写自己要变的那一维。"""
    kwargs.setdefault("chain", _chain("m"))
    kwargs.setdefault("retry", _policy())
    kwargs.setdefault("sleeper", lambda _seconds: None)
    kwargs.setdefault("rng", lambda: 1.0)
    return run_call(script, **kwargs)


# --- 链本身的形状 --------------------------------------------------------------


def test_an_empty_chain_is_refused_at_construction() -> None:
    # 空链不是「什么都不干」：run_call 无模型可试，返回值与抛错都说不清
    with pytest.raises(ValueError, match="至少"):
        _chain()


def test_a_blank_model_name_is_refused() -> None:
    with pytest.raises(ValueError, match="空"):
        _chain("  ")


def test_a_repeated_model_is_refused() -> None:
    # next_after 靠「第一次出现的位置」步进，重复项会让链在同一模型上打转
    with pytest.raises(ValueError, match="重复"):
        _chain("a", "b", "a")


def test_has_fallback_and_next_after_agree_with_position() -> None:
    chain = _chain("a", "b")

    assert chain.has_fallback is True
    assert chain.next_after("a") == "b"
    assert chain.next_after("b") is None
    assert _chain("a").has_fallback is False


def test_next_after_refuses_a_model_that_is_not_in_the_chain() -> None:
    # 静默返回 None 会把「我们认错了模型」洗成「链到此为止」，失败原因就查不出来了
    with pytest.raises(ValueError, match="不在调用链"):
        _chain("a", "b").next_after("z")


def test_the_group_tuple_is_an_ordered_view_of_the_breaker_groups() -> None:
    # breaker 侧是 frozenset，遍历序不保证；闸门要按固定顺序报「哪个族挡住的」
    assert set(BREAKER_GROUPS) == FAILURE_GROUPS
    assert len(BREAKER_GROUPS) == len(FAILURE_GROUPS)
    assert list(BREAKER_GROUPS) == sorted(BREAKER_GROUPS)


# --- 成功路径 ------------------------------------------------------------------


def test_a_first_try_success_returns_without_sleeping() -> None:
    sleeps: list[float] = []
    reports: list[CallReport] = []
    script = _Script("向量")

    result = run_call(
        script,
        chain=_chain("m"),
        retry=_policy(),
        sleeper=sleeps.append,
        on_report=reports.append,
    )

    assert result == "向量"
    assert script.seen == ["m"]
    assert sleeps == []
    assert reports[0].is_success is True
    assert reports[0] == CallReport("m", 1, None, None, 0)


def test_a_later_success_resets_every_bucket_group() -> None:
    # 一次成功对三个族都是证据。只结算失败那一族的话，另两族里被 allow() 记过的
    # probes_in_flight 永不回落，攒够配额后模型对本进程永久拒绝。
    # 闸门本身不记配额（见 test_consulting_the_gate_does_not_burn_a_probe_slot），
    # 这一条守的是「将来有人接并发调用方改回 allow()」时的另一半账。
    breaker, _clock = _breaker(threshold=5)
    script = _Script(_timeout(), "ok")

    assert _run(script, chain=_chain("m"), breaker=breaker) == "ok"

    assert breaker.successes == [("m", group) for group in BREAKER_GROUPS]
    assert breaker.failures == [("m", "transport")]
    for group in BREAKER_GROUPS:
        assert breaker.state("m", group) is BreakerState.CLOSED


def test_the_report_sequence_follows_the_events() -> None:
    reports: list[CallReport] = []
    script = _Script(_timeout(), "ok")

    _run(script, chain=_chain("m"), on_report=reports.append)

    assert [(r.attempt, r.kind, r.action) for r in reports] == [
        (1, FailureKind.CONNECT_TIMEOUT, Action.RETRY_SAME_MODEL),
        (2, None, None),
    ]
    assert reports[0].waited_ms == 100  # rng 固定为 1.0 ⇒ 全抖动取上界


def test_the_report_lands_before_the_sleep() -> None:
    # 账目发在睡之前：进程在退避中途被杀，日志里仍留有「这次决定等多久」，
    # 否则最坏情况只剩一条「任务卡住后消失」的记录，查不出是谁让它等的
    order: list[str] = []
    script = _Script(_timeout(), "ok")

    _run(
        script,
        chain=_chain("m"),
        on_report=lambda report: order.append(f"report{report.attempt}"),
        sleeper=lambda _seconds: order.append("sleep"),
    )

    assert order == ["report1", "sleep", "report2"]


def test_reports_survive_an_absent_sink() -> None:
    # on_report 默认不收集；漏掉判空会让每次调用都 TypeError
    assert _run(_Script("ok"), chain=_chain("m")) == "ok"


# --- 重试与退避 ----------------------------------------------------------------


def test_retries_are_capped_at_max_attempts_per_model() -> None:
    sleeps: list[float] = []
    script = _Script(*[_timeout()] * 5)

    with pytest.raises(ModelCallError):
        run_call(
            script,
            chain=_chain("m"),
            retry=_policy(attempts=2),
            sleeper=sleeps.append,
            rng=lambda: 1.0,
        )

    assert script.seen == ["m", "m"]
    assert len(sleeps) == 1  # 最后一次失败之后不再睡


def test_the_backoff_uses_the_injected_rng_and_sleeps_in_seconds() -> None:
    # sleeper 吃秒（time.sleep 的口径），传毫秒会把退避放大一千倍且没人报错
    sleeps: list[float] = []
    script = _Script(_timeout(), _timeout(), "ok")

    _run(script, chain=_chain("m"), rng=lambda: 0.5, sleeper=sleeps.append)

    assert sleeps == [0.075, 0.15]


def test_a_server_hint_beats_our_own_backoff() -> None:
    sleeps: list[float] = []
    script = _Script(_rate_limited(hint="2"), "ok")

    _run(script, chain=_chain("m"), retry=_policy(cap_ms=5000), sleeper=sleeps.append)

    assert sleeps == [2.0]  # 不用 rng，退避不再是 100ms 那一档


def test_the_hint_is_still_bounded_by_the_cap() -> None:
    # 「优先尊重服务端」不等于「服务端可以让我们睡五分钟」
    sleeps: list[float] = []
    script = _Script(_rate_limited(hint="9999"), "ok")

    _run(script, chain=_chain("m"), sleeper=sleeps.append)

    assert sleeps == [0.8]


def test_rate_limiting_retries_while_a_bad_request_does_not() -> None:
    script = _Script(_rate_limited(), "ok")
    assert _run(script, chain=_chain("m")) == "ok"
    assert script.seen == ["m", "m"]

    fast = _Script(_bad_request(), "不该被调用")
    with pytest.raises(ModelCallError) as caught:
        _run(fast, chain=_chain("m"))

    assert caught.value.kind is FailureKind.BAD_REQUEST
    assert fast.seen == ["m"]


# --- 分类与失败族 --------------------------------------------------------------


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        (_bad_request(), FailureKind.BAD_REQUEST),
        (_status_error(openai.AuthenticationError, 401), FailureKind.AUTH),
    ],
)
def test_a_terminal_kind_never_enters_the_breaker(error: Exception, kind: FailureKind) -> None:
    # 一次运维改错 base_url 不该把模型判死；这类失败由 is_breaker_relevant 挡在门外
    breaker, _clock = _breaker(threshold=1)

    with pytest.raises(ModelCallError) as caught:
        _run(_Script(error), chain=_chain("m"), breaker=breaker)

    assert caught.value.kind is kind
    assert breaker.failures == []


def test_a_failure_counts_only_in_its_own_group() -> None:
    breaker, _clock = _breaker(threshold=5)

    with pytest.raises(ModelCallError):
        _run(_Script(*[_rate_limited()] * 3), chain=_chain("m"), breaker=breaker)

    assert breaker.failures == [("m", "rate_limit")] * 3
    assert breaker.state("m", "rate_limit") is BreakerState.CLOSED
    assert breaker.state("m", "server") is BreakerState.CLOSED


def test_an_unclassifiable_failure_fails_fast_instead_of_shrinking() -> None:
    # decide 对 CONTEXT_TOO_LONG 会说「缩上下文」，那是生成层的事；本层没有上下文可缩。
    # 这里用 UNKNOWN 走同一条「既不重试也不降级」的分支：照实抛错，交编排层处置
    reports: list[CallReport] = []

    with pytest.raises(ModelCallError) as caught:
        _run(
            _Script(ValueError("dim mismatch")),
            chain=_chain("m"),
            on_report=reports.append,
        )

    assert caught.value.kind is FailureKind.UNKNOWN
    assert caught.value.action is Action.REFUSE_WITH_SOURCES
    assert reports[-1].waited_ms == 0


# --- 降级链 --------------------------------------------------------------------


def test_a_misrequest_fails_fast_even_when_a_fallback_model_exists() -> None:
    # decide 把 BAD_REQUEST 判成 FAIL_FAST，判据在 has_fallback 之前。本层不许把它
    # 翻成「换个模型再试」：一条格式不对的文本会在整条链上各烧一次，而错误依旧没人知道
    sleeps: list[float] = []
    script = _Script(_bad_request(), "降级模型不该被调用")

    with pytest.raises(ModelCallError) as caught:
        _run(script, chain=_chain("主", "降级"), sleeper=sleeps.append)

    assert caught.value.action is Action.FAIL_FAST
    assert caught.value.model == "主"
    assert script.seen == ["主"]
    assert sleeps == []


def test_each_model_gets_its_own_attempt_budget() -> None:
    # 「整条链试三次」与「每个模型试三次」差一倍以上的工作量，必须在日志里数得出来
    script = _Script(*[_timeout()] * 3, "ok")

    assert _run(script, chain=_chain("a", "b"), retry=_policy(attempts=2)) == "ok"
    assert script.seen == ["a", "a", "b", "b"]


def test_the_attempt_counter_restarts_on_the_fallback_model() -> None:
    reports: list[CallReport] = []
    script = _Script(*[_timeout()] * 3, "ok")

    _run(script, chain=_chain("a", "b"), retry=_policy(attempts=3), on_report=reports.append)

    assert [(r.model, r.attempt) for r in reports] == [
        ("a", 1),
        ("a", 2),
        ("a", 3),
        ("b", 1),
    ]


def test_a_single_model_chain_refuses_instead_of_looping_on_itself() -> None:
    # has_fallback 为 False 时 decide 给的是 REFUSE_WITH_SOURCES；把「无退路」实现成
    # 「再来一轮」会让一条挂死的模型永远跑不完
    script = _Script(*[_network()] * 3)

    with pytest.raises(ModelCallError) as caught:
        _run(script, chain=_chain("唯一"))

    assert caught.value.action is Action.REFUSE_WITH_SOURCES
    assert script.seen == ["唯一", "唯一", "唯一"]


def test_the_chain_terminates_when_the_last_model_runs_out_of_budget() -> None:
    # 最后一个模型耗尽预算时 decide 仍会说 FALLBACK（链确实有降级模型），
    # 而 next_after 已经是 None——这里必须终止，不能回头重跑
    script = _Script(*[_timeout()] * 4)

    with pytest.raises(ModelCallError) as caught:
        _run(script, chain=_chain("a", "b"), retry=_policy(attempts=2))

    assert caught.value.action is Action.FALLBACK_MODEL
    assert caught.value.model == "b"
    assert script.seen == ["a", "a", "b", "b"]


# --- 熔断闸门 ------------------------------------------------------------------


def test_blocked_groups_name_every_group_that_is_open() -> None:
    breaker, _clock = _breaker(threshold=1)
    _open_bucket(breaker, "m", "server")
    _open_bucket(breaker, "m", "transport")

    assert blocking_groups(breaker, "m") == ("server", "transport")
    assert blocking_groups(breaker, "other") == ()
    assert blocking_groups(None, "m") == ()


def test_consulting_the_gate_does_not_burn_a_probe_slot() -> None:
    # 用 allow() 做闸门的话，第 2 轮起就会被自己烧掉的配额挡住（half_open_max_probes=1），
    # 而本层是唯一调用方，没有任何 record 会去结算那笔配额——模型会被永久锁死
    breaker, clock = _breaker(threshold=1, probes=1)
    _open_bucket(breaker, "m", "server")

    for _ in range(20):
        clock.advance(31.0)
        assert blocking_groups(breaker, "m") == ()


def test_an_allow_based_gate_would_burn_the_only_probe_slot() -> None:
    # 上一条的反证，直接打在 breaker 上：allow() 在冷却结束时消耗配额，而「逐族问一遍、
    # 有一个不放行就换模型」会让那笔配额没人结算。这里两族开闸时刻差一拍，于是
    # server 先放行、transport 仍拒绝——模型被跳过，从此 server 对本进程永远返回 False
    breaker, clock = _breaker(threshold=1, probes=1)
    breaker.record_failure("m", "server")
    clock.advance(5.0)
    breaker.record_failure("m", "transport")

    # 27 落在两族冷却窗之间：server 从 1000 起算已过 30，transport 从 1005 起算还差 3
    clock.advance(27.0)
    assert breaker.allow("m", "server") is True
    assert breaker.allow("m", "transport") is False

    clock.advance(31.0)
    assert breaker.allow("m", "server") is False
    assert breaker.state("m", "server") is BreakerState.HALF_OPEN


def test_an_open_breaker_sends_the_call_to_the_fallback_model() -> None:
    breaker, _clock = _breaker(threshold=1)
    _open_bucket(breaker, "主", "server")
    script = _Script("降级结果")

    assert _run(script, chain=_chain("主", "降级"), breaker=breaker) == "降级结果"
    assert script.seen == ["降级"]


def test_a_model_that_opens_mid_loop_is_abandoned_immediately() -> None:
    # 「上游已经挂了就别继续捶它」优先于「把重试预算用完」：开闸后剩下的尝试直接改道
    breaker, _clock = _breaker(threshold=1)
    script = _Script(_timeout(), "降级结果")

    assert _run(script, chain=_chain("a", "b"), breaker=breaker) == "降级结果"
    assert script.seen == ["a", "b"]
    assert breaker.failures == [("a", "transport")]


def test_a_fully_blocked_chain_fails_without_making_a_single_call() -> None:
    breaker, _clock = _breaker(threshold=1)
    for group in BREAKER_GROUPS:
        _open_bucket(breaker, "m", group)
    script = _Script("永远不该被调用")
    reports: list[CallReport] = []

    with pytest.raises(ModelCallError) as caught:
        _run(script, chain=_chain("m"), breaker=breaker, on_report=reports.append)

    assert script.seen == []
    # kind 为 None = 一次上游调用都没发出去，原因在 detail 的 blocking_groups 里
    assert caught.value.kind is None
    assert caught.value.detail["blocking_groups"] == list(BREAKER_GROUPS)
    assert reports == [CallReport("m", 1, None, Action.FALLBACK_MODEL, 0)]


def test_the_blocked_model_recovers_once_the_window_closes() -> None:
    breaker, clock = _breaker(threshold=1)
    _open_bucket(breaker, "m", "server")

    with pytest.raises(ModelCallError):
        _run(_Script("不该跑到"), chain=_chain("m"), retry=_policy(attempts=1), breaker=breaker)

    clock.advance(31.0)
    assert _run(_Script("恢复了"), chain=_chain("m"), retry=_policy(attempts=1), breaker=breaker)


# --- 失败与泄漏面 --------------------------------------------------------------


def test_base_exceptions_are_not_caught() -> None:
    # KeyboardInterrupt / SystemExit 是「进程要退出」，包成 502 会让 worker 关不掉
    class _Quit(BaseException):
        pass

    breaker, _clock = _breaker(threshold=1)

    with pytest.raises(_Quit):
        _run(_Script(_Quit()), chain=_chain("m"), breaker=breaker)

    assert breaker.failures == []


def test_the_failure_carries_no_upstream_text() -> None:
    secret = "sk-very-real-key"
    error = openai.BadRequestError(
        f"invalid request {secret}",
        response=httpx.Response(
            400,
            request=httpx.Request("POST", _URL),
            json={"error": {"message": f"echo {secret}"}},
        ),
        body=None,
    )

    with pytest.raises(ModelCallError) as caught:
        _run(_Script(error), chain=_chain("m"))

    rendered = str(caught.value) + repr(caught.value.detail)
    assert secret not in rendered


def test_the_failure_is_an_upstream_error_with_its_own_code() -> None:
    with pytest.raises(ModelCallError) as caught:
        _run(_Script(_bad_request()), chain=_chain("m"), retry=_policy(attempts=1))

    failure = caught.value
    assert failure.http_status == 502
    assert failure.code == "model_call_failed"
    assert failure.detail["attempt"] == 1
    assert failure.detail["kind"] == FailureKind.BAD_REQUEST
    assert failure.detail["model"] == "m"


# --- 交接之后：`stream_started` 与唯一的结算点 ---------------------------------


def test_a_post_handoff_failure_does_not_reconsume_the_attempt_budget() -> None:
    reports: list[CallReport] = []
    handed_off = _Script(_network(), "第二次不该发生")

    with pytest.raises(ModelCallError) as caught:
        _run(handed_off, chain=_chain("唯一"), stream_started=True, on_report=reports.append)

    assert handed_off.seen == ["唯一"]
    assert caught.value.action is Action.REFUSE_WITH_SOURCES
    assert [report.kind for report in reports] == [FailureKind.NETWORK]
    # 正对照：同一份异常在未交接（默认参数）下烧满三跳。上面那 34 条既有用例一字不改
    # 地绿，本身就是「新旗标的默认值没改变既有语义」这条断言的实证
    untouched = _Script(*[_network()] * 3)
    with pytest.raises(ModelCallError):
        _run(untouched, chain=_chain("唯一"))
    assert len(untouched.seen) == 3


def test_a_mid_stream_read_timeout_gives_each_model_exactly_one_shot() -> None:
    """断流从 `next()` 里抛出来时分类成 `CONNECT_TIMEOUT`，而它**不在**旧的黑名单里。

    放它过表就是「半截答案之后又来一整段」；这条同时挡另一个方向——它没有顺手把
    fallback 也关掉，链上每个模型仍可试一次，且一次都不睡。
    """
    sleeps: list[float] = []
    script = _Script(_timeout(), _timeout())

    with pytest.raises(ModelCallError) as caught:
        _run(script, chain=_chain("a", "b"), stream_started=True, sleeper=sleeps.append)

    assert script.seen == ["a", "b"]
    assert caught.value.kind is FailureKind.CONNECT_TIMEOUT
    assert caught.value.action is Action.FALLBACK_MODEL
    assert sleeps == []


def test_settling_records_only_the_failures_own_group() -> None:
    # 结算点也必须守族隔离：把限流记进 server 桶，一次配额告警就把模型判死
    breaker, _clock = _breaker(threshold=5)
    reports: list[CallReport] = []

    action = settle_stream_failure(
        _chain("m"),
        _policy(),
        breaker=breaker,
        model="m",
        attempt=2,
        kind=FailureKind.RATE_LIMITED,
        on_report=reports.append,
    )

    assert action is Action.REFUSE_WITH_SOURCES  # 单模型链没有退路
    assert breaker.failures == [("m", "rate_limit")]
    assert breaker.successes == []
    # 且只发一条：交接后的账目若比循环里多一条，重放排查就会数错跳数
    assert reports == [CallReport("m", 2, FailureKind.RATE_LIMITED, action, 0)]


def test_settling_a_terminal_kind_leaves_the_breaker_alone() -> None:
    # 与循环同一口径（classify.py 第 3 条）：配错不是模型故障，记进去会让一次改错
    # base_url 直接开掉整条链的闸
    breaker, _clock = _breaker(threshold=1)

    action = settle_stream_failure(
        _chain("主", "降"),
        _policy(),
        breaker=breaker,
        model="主",
        attempt=1,
        kind=FailureKind.AUTH,
    )

    assert action is Action.FAIL_FAST
    assert breaker.failures == []


def test_settling_never_asks_for_a_repeat_and_never_sleeps() -> None:
    # 「返回的动作不被执行」不配只写在注释里：这里断它**产不出** RETRY，
    # 以及报告里的等待恒为 0（交接之后没有任何一处该睡），报告的动作 == 返回的动作
    for kind in FailureKind:
        reports: list[CallReport] = []

        action = settle_stream_failure(
            _chain("m"),
            _policy(attempts=3),
            breaker=None,
            model="m",
            attempt=1,
            kind=kind,
            on_report=reports.append,
        )

        assert action is not Action.RETRY_SAME_MODEL, kind
        assert reports == [CallReport("m", 1, kind, action, 0)]


def test_settling_refuses_a_model_that_is_not_on_the_chain() -> None:
    """熔断按模型名记账：名字不在链上就是把失败记到一个从不被调用的桶里。

    真正坏掉的那个模型因此永远不开闸，而日志看起来完全正常。校验排在记账**之前**——
    参数写错不该留下一条已经记了一半的账。
    """
    breaker, _clock = _breaker(threshold=1)

    with pytest.raises(ValueError, match="不在调用链"):
        settle_stream_failure(
            _chain("a", "b"),
            _policy(),
            breaker=breaker,
            model="c",
            attempt=1,
            kind=FailureKind.UPSTREAM_ERROR,
        )

    assert breaker.failures == []
