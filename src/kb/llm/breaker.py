"""模型级熔断：上游已经挂了就别继续捶它，同时把请求导向降级链。

熔断维度必须是 (model, 失败族)：限流(429)是容量问题，服务端 5xx 是故障，
两者共享计数会在限流时错误地判死模型，或在故障时因为限流样本而迟迟不开。

这里的状态是刻意可变的——熔断器本质就是一段共享的滑动记忆。不可变约束
用于领域值对象，不用于这种有状态组件；对外只暴露查询与记录，不暴露内部字段。
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

FAILURE_GROUP_RATE_LIMIT = "rate_limit"
FAILURE_GROUP_SERVER = "server"
FAILURE_GROUP_TRANSPORT = "transport"
FAILURE_GROUPS = frozenset(
    {FAILURE_GROUP_RATE_LIMIT, FAILURE_GROUP_SERVER, FAILURE_GROUP_TRANSPORT}
)


class BreakerState(StrEnum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


@dataclass(frozen=True)
class BreakerPolicy:
    """开闸与恢复的判据。"""

    failure_threshold: int = 5
    min_calls: int = 10
    open_seconds: float = 30.0
    max_open_seconds: float = 300.0
    half_open_max_probes: int = 2

    def __post_init__(self) -> None:
        if self.failure_threshold < 1 or self.min_calls < self.failure_threshold:
            raise ValueError("min_calls 不得小于 failure_threshold")
        if self.open_seconds <= 0 or self.max_open_seconds < self.open_seconds:
            raise ValueError("熔断时长区间非法")
        if self.half_open_max_probes < 1:
            raise ValueError("half_open_max_probes 至少为 1")


@dataclass(frozen=True)
class _Bucket:
    """单个 (model, group) 的记忆。"""

    consecutive_failures: int
    total_calls: int
    state: BreakerState
    opened_at: float | None
    open_for: float
    probes_in_flight: int


def _new_bucket() -> _Bucket:
    return _Bucket(
        consecutive_failures=0,
        total_calls=0,
        state=BreakerState.CLOSED,
        opened_at=None,
        open_for=0.0,
        probes_in_flight=0,
    )


class CircuitBreaker:
    """按 (model, failure_group) 分桶的熔断器。非分布式：每个进程各自判定。"""

    def __init__(
        self,
        policy: BreakerPolicy | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._policy = policy or BreakerPolicy()
        self._clock = clock or _monotonic
        self._buckets: dict[tuple[str, str], _Bucket] = {}
        self._lock = threading.Lock()

    @property
    def policy(self) -> BreakerPolicy:
        return self._policy

    def state(self, model: str, group: str = FAILURE_GROUP_SERVER) -> BreakerState:
        """默认失败族与 allow/record_* 保持一致，否则同一次调用查询和放行会看到不同的桶。"""
        _require_group(group)
        with self._lock:
            return self._view(model, group).state

    def allow(self, model: str, group: str = FAILURE_GROUP_SERVER) -> bool:
        """现在是否还可以调用该模型。OPEN 时调用方应转向降级链而不是排队等待。"""
        _require_group(group)
        with self._lock:
            bucket = self._buckets.get((model, group), _new_bucket())
            now = self._clock()

            if bucket.state is BreakerState.CLOSED:
                return True
            if bucket.opened_at is None or now - bucket.opened_at < bucket.open_for:
                return False
            # 冷却结束：只放有限探测请求，其余仍拒绝
            if bucket.probes_in_flight >= self._policy.half_open_max_probes:
                return False
            self._buckets[(model, group)] = _replace(
                bucket,
                state=BreakerState.HALF_OPEN,
                probes_in_flight=bucket.probes_in_flight + 1,
            )
            return True

    def record_success(self, model: str, group: str = FAILURE_GROUP_SERVER) -> None:
        _require_group(group)
        with self._lock:
            bucket = self._buckets.get((model, group), _new_bucket())
            self._buckets[(model, group)] = _replace(
                bucket,
                consecutive_failures=0,
                total_calls=bucket.total_calls + 1,
                state=BreakerState.CLOSED,
                opened_at=None,
                open_for=0.0,
                probes_in_flight=0,
            )

    def record_failure(self, model: str, group: str = FAILURE_GROUP_SERVER) -> None:
        _require_group(group)
        with self._lock:
            bucket = self._buckets.get((model, group), _new_bucket())
            failures = bucket.consecutive_failures + 1
            calls = bucket.total_calls + 1
            now = self._clock()

            should_open = bucket.state is BreakerState.HALF_OPEN or (
                failures >= self._policy.failure_threshold and calls >= self._policy.min_calls
            )
            if not should_open:
                self._buckets[(model, group)] = _replace(
                    bucket,
                    consecutive_failures=failures,
                    total_calls=calls,
                )
                return

            # 半开态再失败 → 熔断窗口翻倍，给上游喘息
            open_for = self._policy.open_seconds
            if bucket.state is BreakerState.HALF_OPEN and bucket.open_for > 0:
                open_for = min(bucket.open_for * 2, self._policy.max_open_seconds)
            self._buckets[(model, group)] = _replace(
                bucket,
                consecutive_failures=failures,
                total_calls=calls,
                state=BreakerState.OPEN,
                opened_at=now,
                open_for=open_for,
                probes_in_flight=0,
            )

    def _view(self, model: str, group: str) -> _Bucket:
        bucket = self._buckets.get((model, group), _new_bucket())
        if bucket.state is not BreakerState.OPEN or bucket.opened_at is None:
            return bucket
        if self._clock() - bucket.opened_at >= bucket.open_for:
            return _replace(bucket, state=BreakerState.HALF_OPEN)
        return bucket


def _replace(bucket: _Bucket, **changes: object) -> _Bucket:
    """不可变更新：返回新桶，不改原对象。"""
    values = {
        "consecutive_failures": bucket.consecutive_failures,
        "total_calls": bucket.total_calls,
        "state": bucket.state,
        "opened_at": bucket.opened_at,
        "open_for": bucket.open_for,
        "probes_in_flight": bucket.probes_in_flight,
    }
    values.update(changes)
    return _Bucket(**values)  # type: ignore[arg-type]


def _require_group(group: str) -> None:
    if group not in FAILURE_GROUPS:
        raise ValueError(f"unknown failure group: {group}")


def _monotonic() -> float:
    return time.monotonic()
