"""把配置翻译成运行时策略对象。

配置里是一堆扁平的环境变量，策略对象是带约束的值对象；这层翻译让两者互不污染：
policy.py 与 breaker.py 不需要知道 Settings 的存在，Settings 也不必承担校验
跨字段约束之外的构造职责。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..domain.model_profile import ModelProfile, build_default_profile
from .breaker import BreakerPolicy
from .policy import RetryPolicy, TimeoutPolicy

if TYPE_CHECKING:
    from ..core.config import Settings


def timeout_policy_from_settings(settings: Settings) -> TimeoutPolicy:
    return TimeoutPolicy(
        connect_seconds=settings.llm_connect_timeout_seconds,
        first_token_seconds=settings.llm_first_token_timeout_seconds,
        inter_chunk_seconds=settings.llm_inter_chunk_timeout_seconds,
        total_budget_seconds=settings.llm_total_budget_seconds,
    )


def retry_policy_from_settings(settings: Settings) -> RetryPolicy:
    return RetryPolicy(
        max_attempts=settings.llm_max_attempts,
        backoff_base_ms=settings.llm_retry_base_ms,
        backoff_cap_ms=settings.llm_retry_cap_ms,
    )


def breaker_policy_from_settings(settings: Settings) -> BreakerPolicy:
    return BreakerPolicy(
        failure_threshold=settings.breaker_failure_threshold,
        min_calls=settings.breaker_min_calls,
        open_seconds=settings.breaker_open_seconds,
        max_open_seconds=settings.breaker_max_open_seconds,
    )


def default_profile_from_settings(settings: Settings) -> ModelProfile:
    """知识库未绑定档位时的兜底档位。"""
    return build_default_profile(
        llm_model=settings.llm_model,
        rerank_model=settings.rerank_model,
        fallback_llm_model=settings.llm_fallback_model,
    )
