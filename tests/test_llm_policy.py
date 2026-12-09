"""失败分类与降级决策：重试边界、降级链、拒答兜底。"""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from kb.domain.model_profile import ModelProfile
from kb.llm.policy import (
    Action,
    FailureKind,
    RetryPolicy,
    TimeoutPolicy,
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
