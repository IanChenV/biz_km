"""熔断器：开闸门槛、冷却恢复、半开探测与失败族隔离。"""

from __future__ import annotations

import pytest

from kb.llm.breaker import (
    FAILURE_GROUP_RATE_LIMIT,
    FAILURE_GROUP_SERVER,
    BreakerPolicy,
    BreakerState,
    CircuitBreaker,
)


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def make_breaker(
    clock: FakeClock,
    **overrides: object,
) -> CircuitBreaker:
    base: dict[str, object] = {
        "failure_threshold": 3,
        "min_calls": 3,
        "open_seconds": 30,
        "max_open_seconds": 120,
        "half_open_max_probes": 1,
    }
    base.update(overrides)
    return CircuitBreaker(BreakerPolicy(**base), clock=clock)  # type: ignore[arg-type]


def test_closed_by_default() -> None:
    breaker = make_breaker(FakeClock())

    assert breaker.allow("qwen3.7-plus") is True
    assert breaker.state("qwen3.7-plus") is BreakerState.CLOSED


def test_opens_after_consecutive_failures_reaching_threshold() -> None:
    breaker = make_breaker(FakeClock())

    breaker.record_failure("qwen3.7-plus")
    breaker.record_failure("qwen3.7-plus")
    assert breaker.allow("qwen3.7-plus") is True

    breaker.record_failure("qwen3.7-plus")

    assert breaker.allow("qwen3.7-plus") is False
    assert breaker.state("qwen3.7-plus") is BreakerState.OPEN


def test_success_resets_consecutive_failures() -> None:
    breaker = make_breaker(FakeClock())

    breaker.record_failure("qwen3.7-plus")
    breaker.record_failure("qwen3.7-plus")
    breaker.record_success("qwen3.7-plus")
    breaker.record_failure("qwen3.7-plus")
    breaker.record_failure("qwen3.7-plus")

    assert breaker.state("qwen3.7-plus") is BreakerState.CLOSED


def test_open_circuit_stays_closed_before_cooldown_elapses() -> None:
    clock = FakeClock()
    breaker = make_breaker(clock)
    for _ in range(3):
        breaker.record_failure("qwen3.7-plus")

    clock.advance(29)

    assert breaker.allow("qwen3.7-plus") is False


def test_half_open_admits_one_probe_then_blocks_the_rest() -> None:
    clock = FakeClock()
    breaker = make_breaker(clock)
    for _ in range(3):
        breaker.record_failure("qwen3.7-plus")

    clock.advance(31)

    assert breaker.allow("qwen3.7-plus") is True
    assert breaker.allow("qwen3.7-plus") is False


def test_probe_success_closes_circuit() -> None:
    clock = FakeClock()
    breaker = make_breaker(clock)
    for _ in range(3):
        breaker.record_failure("qwen3.7-plus")
    clock.advance(31)
    assert breaker.allow("qwen3.7-plus") is True

    breaker.record_success("qwen3.7-plus")

    assert breaker.state("qwen3.7-plus") is BreakerState.CLOSED
    assert breaker.allow("qwen3.7-plus") is True


def test_probe_failure_doubles_the_cooldown_window() -> None:
    clock = FakeClock()
    breaker = make_breaker(clock)
    for _ in range(3):
        breaker.record_failure("qwen3.7-plus")
    clock.advance(31)
    breaker.allow("qwen3.7-plus")

    breaker.record_failure("qwen3.7-plus")
    clock.advance(31)
    assert breaker.allow("qwen3.7-plus") is False, "60s 窗口尚未结束"

    clock.advance(30)
    assert breaker.allow("qwen3.7-plus") is True


def test_buckets_are_isolated_per_model_and_failure_group() -> None:
    breaker = make_breaker(FakeClock())
    for _ in range(3):
        breaker.record_failure("qwen3.7-plus", FAILURE_GROUP_SERVER)

    assert breaker.allow("qwen3.7-plus", FAILURE_GROUP_SERVER) is False
    assert breaker.allow("qwen3.7-plus", FAILURE_GROUP_RATE_LIMIT) is True
    assert breaker.allow("qwen3.7-flash", FAILURE_GROUP_SERVER) is True


def test_low_traffic_does_not_open_circuit() -> None:
    # 样本不足时开闸，会把一次偶发抖动放大成整段不可用
    breaker = make_breaker(FakeClock(), failure_threshold=2, min_calls=10)
    breaker.record_failure("qwen3.7-plus")
    breaker.record_failure("qwen3.7-plus")

    assert breaker.state("qwen3.7-plus") is BreakerState.CLOSED


def test_unknown_failure_group_is_rejected() -> None:
    breaker = make_breaker(FakeClock())

    with pytest.raises(ValueError, match="unknown failure group"):
        breaker.allow("qwen3.7-plus", "typo_group")


def test_invalid_policy_is_rejected() -> None:
    with pytest.raises(ValueError):
        BreakerPolicy(failure_threshold=5, min_calls=3)
