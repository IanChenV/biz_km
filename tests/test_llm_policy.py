"""失败分类与降级决策：重试边界、降级链、拒答兜底、交接后的不可重试分区。

末尾那一节是流式接进来之后补的：`stream_started` 一旦为真，「同一模型再来一遍」就永远
不是正确答案——已吐给用户的内容收不回来。那张分区表因此写成**两个方向**的字面量断言：
「黑名单漏一类」（曾经的 `CONNECT_TIMEOUT`）与「整表被关掉」在单向断言下长得一模一样。

同一节还覆盖 `ToolTimeoutError`（P8 第二轮起，工具尝试段借用了「携带 kind」这一族）：它带的是
既有成员而不是新枚举，而规矩 8 的那两代价（该重试的不重试 / 熔断永远空桶）由下面那张分区表
逐成员断，所以这里只补「它不是流式信号」这一格分界。
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from kb.domain.model_profile import ModelProfile
from kb.llm.policy import (
    Action,
    FailureKind,
    FirstTokenTimeoutError,
    KindedFailureError,
    RetryPolicy,
    StreamEmptyError,
    StreamFailureError,
    StreamStalledError,
    TimeoutPolicy,
    ToolTimeoutError,
    backoff_delay_ms,
    decide,
    estimated_backoff_total_ms,
    is_retryable,
    model_chain,
)


def profile(**overrides: object) -> ModelProfile:
    base: dict[str, object] = {
        "profile_id": "pro",
        "display_name": "高质档",
        "llm_model": "qwen3.7-plus",
        "rerank_model": "qwen3.7-text-rerank",
    }
    base.update(overrides)
    return ModelProfile(**base)  # type: ignore[arg-type]


def test_timeout_policy_rejects_non_positive_values() -> None:
    with pytest.raises(ValueError):
        TimeoutPolicy(
            connect_seconds=3,
            first_token_seconds=0,
            inter_chunk_seconds=5,
            total_budget_seconds=20,
        )


def test_timeout_policy_requires_budget_above_ttfb() -> None:
    with pytest.raises(ValueError):
        TimeoutPolicy(
            connect_seconds=3,
            first_token_seconds=30,
            inter_chunk_seconds=5,
            total_budget_seconds=20,
        )


@pytest.mark.parametrize(
    "kind",
    [
        FailureKind.CONNECT_TIMEOUT,
        FailureKind.RATE_LIMITED,
        FailureKind.UPSTREAM_ERROR,
        FailureKind.NETWORK,
    ],
)
def test_transient_failures_are_retryable(kind: FailureKind) -> None:
    assert is_retryable(kind) is True


@pytest.mark.parametrize(
    "kind",
    [
        FailureKind.BAD_REQUEST,
        FailureKind.AUTH,
        FailureKind.CONTENT_FILTERED,
        FailureKind.CONTEXT_TOO_LONG,
        FailureKind.UNKNOWN,
    ],
)
def test_terminal_failures_are_not_retryable(kind: FailureKind) -> None:
    assert is_retryable(kind) is False


def test_never_retry_after_streaming_started() -> None:
    # 已经吐给用户的 token 收不回来，重试会变成两段重复答案
    assert is_retryable(FailureKind.STREAM_STALLED, stream_started=True) is False
    assert is_retryable(FailureKind.UPSTREAM_ERROR, stream_started=True) is False


def test_backoff_respects_server_retry_after() -> None:
    policy = RetryPolicy(backoff_cap_ms=1500)

    assert backoff_delay_ms(1, policy, retry_after_ms=900, rng=lambda: 0.5) == 900
    assert backoff_delay_ms(1, policy, retry_after_ms=99999, rng=lambda: 0.5) == 1500


def test_backoff_grows_and_stays_capped() -> None:
    policy = RetryPolicy(backoff_base_ms=200, backoff_cap_ms=1000)

    first = backoff_delay_ms(1, policy, rng=lambda: 1.0)
    second = backoff_delay_ms(2, policy, rng=lambda: 1.0)
    far = backoff_delay_ms(9, policy, rng=lambda: 1.0)

    assert first == 200
    assert second == 400
    assert far == 1000


def test_full_jitter_keeps_delay_within_half_to_full_window() -> None:
    policy = RetryPolicy(backoff_base_ms=1000, backoff_cap_ms=8000)

    low = backoff_delay_ms(1, policy, rng=lambda: 0.0)
    high = backoff_delay_ms(1, policy, rng=lambda: 0.999)

    assert low == 500
    assert 500 <= high <= 1000


def test_bad_request_fails_fast_instead_of_retrying() -> None:
    action = decide(FailureKind.BAD_REQUEST, profile(), RetryPolicy(), attempt=1)

    assert action is Action.FAIL_FAST


def test_context_too_long_shrinks_context() -> None:
    action = decide(FailureKind.CONTEXT_TOO_LONG, profile(), RetryPolicy(), attempt=1)

    assert action is Action.SHRINK_CONTEXT


def test_retries_stop_at_max_attempts_then_fallback() -> None:
    policy = RetryPolicy(max_attempts=2)
    with_fallback = profile(fallback_llm_model="qwen3.7-flash")

    assert decide(FailureKind.UPSTREAM_ERROR, with_fallback, policy, attempt=1) is (
        Action.RETRY_SAME_MODEL
    )
    assert decide(FailureKind.UPSTREAM_ERROR, with_fallback, policy, attempt=2) is (
        Action.FALLBACK_MODEL
    )


def test_exhausted_without_fallback_refuses_with_sources() -> None:
    # 没退路时给来源，不给编造的答案
    action = decide(FailureKind.RATE_LIMITED, profile(), RetryPolicy(max_attempts=1), attempt=1)

    assert action is Action.REFUSE_WITH_SOURCES


@dataclass(frozen=True)
class _BareChain:
    """只有 `has_fallback` 一个字段：`FallbackCapable` 承诺的最小面。"""

    has_fallback: bool


def test_decide_reads_nothing_but_the_fallback_bit() -> None:
    # 注解放宽成协议之后，这条得在运行时也成立：否则「Embedding 链能喂进来」只是注释。
    # 用 dataclass 字段而非 property，mypy 的鸭子判定同样通过，正是这里要的形状。
    no_budget = RetryPolicy(max_attempts=1)

    assert decide(FailureKind.UPSTREAM_ERROR, _BareChain(True), no_budget, attempt=1) is (
        Action.FALLBACK_MODEL
    )
    assert decide(FailureKind.UPSTREAM_ERROR, _BareChain(False), no_budget, attempt=1) is (
        Action.REFUSE_WITH_SOURCES
    )


def test_model_chain_is_ordered_and_deduplicated() -> None:
    assert model_chain(profile()) == ("qwen3.7-plus",)
    assert model_chain(profile(fallback_llm_model="qwen3.7-flash")) == (
        "qwen3.7-plus",
        "qwen3.7-flash",
    )


def test_retry_budget_is_visible_for_latency_checks() -> None:
    # 重试总等待要能被整轮超时预算容纳，否则 max_attempts 只是纸面数字
    policy = RetryPolicy(max_attempts=3, backoff_base_ms=200, backoff_cap_ms=4000)

    assert estimated_backoff_total_ms(policy) == 600


# --- 我方携带 kind 的信号与那张分区表 ------------------------------------------

#: 三个信号各自承载的 kind。**复用既有枚举成员而不是新增成员**：新增要连带改下面那张
#: 可重试分区表与 `classify.py` 的熔断族分区，那两处的错分别是「该重试的不重试」与
#: 「熔断永远空桶」，都比多一个枚举成员难查得多。
_SIGNAL_KINDS: tuple[tuple[type[StreamFailureError], FailureKind], ...] = (
    (FirstTokenTimeoutError, FailureKind.FIRST_TOKEN_TIMEOUT),
    (StreamStalledError, FailureKind.STREAM_STALLED),
    (StreamEmptyError, FailureKind.UPSTREAM_ERROR),
)

#: 未交接时**唯一**值得同一模型再来一遍的四类。写成字面量而不是差集：新增 `FailureKind`
#: 成员时必须在这里做一次显式决定（同 test_llm_classify.py 那条熔断族分区字面量用例）。
_RETRYABLE_BEFORE_HANDOFF = {
    FailureKind.CONNECT_TIMEOUT,
    FailureKind.RATE_LIMITED,
    FailureKind.UPSTREAM_ERROR,
    FailureKind.NETWORK,
}


def test_every_stream_signal_carries_a_declared_kind() -> None:
    for cls, kind in _SIGNAL_KINDS:
        assert issubclass(cls, StreamFailureError)
        assert cls("一条说明性的文案").kind is kind


def test_an_empty_stream_is_an_upstream_fault_not_a_new_kind() -> None:
    # 空流 = 上游答了个空，语义上就属于「模型服务故障」。为它单开一个成员，等于把
    # 分区表与熔断族同时重新判一遍，而判错的代价比省下的那一行枚举大
    assert StreamEmptyError("没有产出任何块").kind is FailureKind.UPSTREAM_ERROR
    assert {kind for _, kind in _SIGNAL_KINDS} <= set(FailureKind)


def test_the_tool_attempt_signal_carries_a_kind_without_being_a_stream_signal() -> None:
    """工具尝试段那支借用同一族基类，但它**不是**流式过程——两条分界一起断。

    只断「在基类之下」，有人把它挂进 `StreamFailureError` 也绿，而那条读起来是「工具超时
    发生在流里」，会把排查支到 `streaming.py`。只断「带的是既有成员」，有人顺手把它挪出基类
    也绿，而 `classify` 按基类认，挪出去就洗成 `UNKNOWN`（熔断永远空桶那一格）。
    """
    assert issubclass(ToolTimeoutError, KindedFailureError)
    assert not issubclass(ToolTimeoutError, StreamFailureError)
    assert ToolTimeoutError("一条说明性的文案").kind is FailureKind.FIRST_TOKEN_TIMEOUT
    # 规矩 8：复用成员的**后果**要真读，否则「不新增 kind」只是一句没有代价的话
    assert is_retryable(ToolTimeoutError("x").kind) is False


@pytest.mark.parametrize("kind", list(FailureKind))
def test_the_retry_partition_is_pinned_in_both_directions(kind: FailureKind) -> None:
    """两个方向写在同一条里：只测「这四类可重试」测不出集合被写成恒真。

    交接后一律 False 是**整表关掉**的形状——判据是「有没有吐出过 token」，不是
    「异常像不像传输故障」，所以它不该再是一张按 kind 列举的黑名单。
    """
    assert is_retryable(kind) is (kind in _RETRYABLE_BEFORE_HANDOFF)
    assert is_retryable(kind, stream_started=True) is False


def test_a_mid_stream_read_timeout_is_not_a_second_chance() -> None:
    """`CONNECT_TIMEOUT` 曾经不在那张「交接后不可重试」黑名单里，而它恰恰最常撞上。

    交接后的读超时从 `next()` 里抛出来，`classify` 给的就是 `CONNECT_TIMEOUT`；放它过表
    的表现是「用户看到半截答案之后又来一整段」——重复输出正是这一条要避免的东西。
    """
    assert is_retryable(FailureKind.CONNECT_TIMEOUT) is True
    assert is_retryable(FailureKind.CONNECT_TIMEOUT, stream_started=True) is False


def test_a_first_token_timeout_switches_model_instead_of_waiting_again() -> None:
    # 与 CONNECT_TIMEOUT 的不对称是刻意的：连不上（同模型再试一次很廉价）与连上了但
    # 迟迟不出字（再等满 15s 的期望收益低，降级模型可能立刻出字）是两件事
    policy = RetryPolicy(max_attempts=3)

    assert decide(FailureKind.FIRST_TOKEN_TIMEOUT, _BareChain(True), policy, attempt=1) is (
        Action.FALLBACK_MODEL
    )
    assert decide(FailureKind.CONNECT_TIMEOUT, _BareChain(True), policy, attempt=1) is (
        Action.RETRY_SAME_MODEL
    )


@pytest.mark.parametrize("kind", list(FailureKind))
def test_decide_never_asks_for_a_repeat_once_the_stream_is_out(kind: FailureKind) -> None:
    # 「结算返回的动作不被执行」成立的前提是这里根本产不出 RETRY；有退路与没退路
    # 两个分支都要过，否则「只在 has_fallback 为真时漏判」这一半没人看
    assert decide(kind, _BareChain(True), RetryPolicy(), attempt=1, stream_started=True) is not (
        Action.RETRY_SAME_MODEL
    )
    assert decide(kind, _BareChain(False), RetryPolicy(), attempt=1, stream_started=True) is not (
        Action.RETRY_SAME_MODEL
    )
