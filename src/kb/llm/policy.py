"""模型调用的失败分类与重试/降级决策。

这里是全系统唯一的「上游失败 → 该怎么做」判定处，理由与 ACL 单点一致：
多处各自拼 retry 会漂移出不同的超时与降级语义，最后没人说得清某次拒答是
因为模型挂了还是因为检索没命中。

不在此文件做的事：真正发起网络请求、熔断状态存储（见 breaker.py）。
"""

from __future__ import annotations

import random
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from ..domain.model_profile import ModelProfile

# 重试上限刻意压低：问答链路整轮预算有限，重试不是把延迟无限放大的借口
DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_BACKOFF_BASE_MS = 200
DEFAULT_BACKOFF_CAP_MS = 4000


class FailureKind(StrEnum):
    """上游失败的语义分类。原始异常只用于日志，决策看这个。"""

    CONNECT_TIMEOUT = "connect_timeout"
    FIRST_TOKEN_TIMEOUT = "first_token_timeout"
    STREAM_STALLED = "stream_stalled"
    RATE_LIMITED = "rate_limited"
    UPSTREAM_ERROR = "upstream_error"
    NETWORK = "network"
    BAD_REQUEST = "bad_request"
    AUTH = "auth"
    CONTENT_FILTERED = "content_filtered"
    CONTEXT_TOO_LONG = "context_too_long"
    UNKNOWN = "unknown"


class Action(StrEnum):
    """决策结果。RETRY 与 FALLBACK 都可能再走一次预算检查。"""

    RETRY_SAME_MODEL = "retry_same_model"
    FALLBACK_MODEL = "fallback_model"
    SHRINK_CONTEXT = "shrink_context"
    REFUSE_WITH_SOURCES = "refuse_with_sources"
    FAIL_FAST = "fail_fast"


@dataclass(frozen=True)
class TimeoutPolicy:
    """分段超时。整段生成不设上限，改用「块间隔超时」，否则长答案会被误杀。"""

    connect_seconds: float
    first_token_seconds: float
    inter_chunk_seconds: float
    total_budget_seconds: float

    def __post_init__(self) -> None:
        for name in (
            "connect_seconds",
            "first_token_seconds",
            "inter_chunk_seconds",
            "total_budget_seconds",
        ):
            value = getattr(self, name)
            if value <= 0:
                raise ValueError(f"{name} 必须为正数，当前为 {value}")
        if self.total_budget_seconds <= self.first_token_seconds:
            raise ValueError("total_budget_seconds 必须大于 first_token_seconds")


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = DEFAULT_MAX_ATTEMPTS
    backoff_base_ms: int = DEFAULT_BACKOFF_BASE_MS
    backoff_cap_ms: int = DEFAULT_BACKOFF_CAP_MS

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts 至少为 1")
        if self.backoff_base_ms < 1 or self.backoff_cap_ms < self.backoff_base_ms:
            raise ValueError("退避区间非法")


def is_retryable(kind: FailureKind, *, stream_started: bool = False) -> bool:
    """已经向调用方吐过 token 就不再重试：重复输出比少一段更糟。"""
    if stream_started and kind in {
        FailureKind.STREAM_STALLED,
        FailureKind.FIRST_TOKEN_TIMEOUT,
        FailureKind.UPSTREAM_ERROR,
        FailureKind.NETWORK,
    }:
        return False
    return kind in {
        FailureKind.CONNECT_TIMEOUT,
        FailureKind.RATE_LIMITED,
        FailureKind.UPSTREAM_ERROR,
        FailureKind.NETWORK,
    }


def backoff_delay_ms(
    attempt: int,
    policy: RetryPolicy,
    *,
    retry_after_ms: int | None = None,
    rng: Callable[[], float] = random.random,
) -> int:
    """优先尊重服务端限流提示；否则指数退避加抖动，避免同刻齐发放大故障。"""
    if retry_after_ms is not None and retry_after_ms >= 0:
        return min(retry_after_ms, policy.backoff_cap_ms)
    if attempt < 1:
        raise ValueError("attempt 从 1 开始")
    raw = policy.backoff_base_ms * (2 ** (attempt - 1))
    capped = min(raw, policy.backoff_cap_ms)
    # 全抖动：实际等待取 [capped/2, capped]
    return int(capped / 2 + rng() * (capped / 2))


class FallbackCapable(Protocol):
    """`decide` 真正需要的全部信息：这条链上还有没有退路。

    原先形参写死 `ModelProfile`，而那是**问答**档位（必填 `profile_id` / `display_name` /
    `rerank_model`），Embedding 链路没有这些也不该造一个假的出来。抽成一个只读属性的协议后，
    `ModelProfile` 与 `llm/call.py:CallChain` 都满足它，决策表仍然只有一份。
    """

    @property
    def has_fallback(self) -> bool: ...


def decide(
    kind: FailureKind,
    chain: FallbackCapable,
    policy: RetryPolicy,
    *,
    attempt: int,
    stream_started: bool = False,
) -> Action:
    """单点决策：给定失败类型与已重试次数，决定下一步。

    `chain` 原先叫 `profile` 且类型写死 `ModelProfile`；改名是因为它现在只需要「还有没有
    退路」这一点信息，喂进来的既可以是问答档位也可以是 Embedding 的调用链。
    """
    if kind is FailureKind.CONTEXT_TOO_LONG:
        return Action.SHRINK_CONTEXT
    if kind in {FailureKind.BAD_REQUEST, FailureKind.AUTH, FailureKind.CONTENT_FILTERED}:
        # 重试同一个错误只是烧钱；这类问题必须暴露而不是被兜住
        return Action.FAIL_FAST
    if is_retryable(kind, stream_started=stream_started) and attempt < policy.max_attempts:
        return Action.RETRY_SAME_MODEL
    if chain.has_fallback:
        return Action.FALLBACK_MODEL
    # 没有退路时：宁可给出来源让用户自己判断，也不要编一个答案
    return Action.REFUSE_WITH_SOURCES


def model_chain(profile: ModelProfile) -> tuple[str, ...]:
    """主模型 → 降级模型，去重且保持顺序。"""
    chain = [profile.llm_model]
    if profile.fallback_llm_model:
        chain.append(profile.fallback_llm_model)
    return tuple(dict.fromkeys(chain))


def estimated_backoff_total_ms(policy: RetryPolicy) -> int:
    """最坏情况下重试累计等待，用于校验整轮预算是否够用。"""
    total = 0
    for attempt in range(1, policy.max_attempts):
        total += min(policy.backoff_base_ms * (2 ** (attempt - 1)), policy.backoff_cap_ms)
    return total
