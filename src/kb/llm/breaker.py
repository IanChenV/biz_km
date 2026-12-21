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


@dataclass(frozen=True, slots=True)
class BreakerBucket:
    """一枚桶的**只读**投影，给运维出口渲染用（2026-12-20 P8 第二轮 格 8）。

    与内部 `_Bucket` 分开的两件事：

    - **不带 `opened_at`**。那是 `time.monotonic()` 的浮点数，对墙钟与对另一个进程都没有意义——
      把它交出去就会有人拿它算「开了多久」，而那个减法在跨重启后是负的。开闸多久改由
      `open_for_seconds`（冷却窗口本身，配置量）说，「现在还开着吗」由 `state` 说。
    - `state` 走 `_view` 而不是直接取字段：冷却已到但没人来调用的桶，**内部仍写着 OPEN**
      （`allow()` 才会把它翻成 HALF_OPEN 并写回）。运维读的是「现在会不会放行」，
      所以出示 HALF_OPEN 才是真话；而 `state()` 那一条既有通路也是这么做的，两者同源。
    """

    model: str
    group: str
    state: BreakerState
    consecutive_failures: int
    total_calls: int
    probes_in_flight: int
    open_for_seconds: float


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

    def snapshot(self) -> tuple[BreakerBucket, ...]:
        """本进程此刻所有桶的只读投影，按 `(model, group)` 定序。

        **一条副作用都不许有**，所以这里只走 `_view`（渲染）而不走 `allow`（会写回桶并占用
        half-open 的探测额度）。拿 `allow()` 逐桶探一遍来实现快照是这一格最省字的写法，
        也是错的：一次运维页面刷新就会把若干枚桶的探测额度吃光，让本该放行的第一个真实请求
        被拒——**读端把线上行为改了**，而这在任何日志里都看不见（同一族的「留痕不许静默」）。

        空 tuple 有两种成因且都是真话：本进程从没打过山上（桶表为空），或所有桶都 closed。
        区分它们的不是这里而是调用方的 `instrumented` 旗标（`services/ops/reads.py` 第⑤区）。
        迭代在锁内做：`_buckets` 的每次替换都在 `self._lock` 下发生，因此锁内看不到半更新字典，
        而 `_view` 不取锁（同 `state()` 的用法），不会自锁。
        """
        with self._lock:
            return tuple(
                BreakerBucket(
                    model=model,
                    group=group,
                    state=bucket.state,
                    consecutive_failures=bucket.consecutive_failures,
                    total_calls=bucket.total_calls,
                    probes_in_flight=bucket.probes_in_flight,
                    open_for_seconds=bucket.open_for,
                )
                for (model, group), bucket in sorted(
                    ((key, self._view(*key)) for key in self._buckets),
                    key=lambda item: item[0],
                )
            )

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
