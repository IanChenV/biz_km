"""把配置翻译成运行时策略对象。

配置里是一堆扁平的环境变量，策略对象是带约束的值对象；这层翻译让两者互不污染：
policy.py 与 breaker.py 不需要知道 Settings 的存在，Settings 也不必承担校验
跨字段约束之外的构造职责。

`services/` 与 `workers/` 都禁止 import `Settings`（前者是分块层定下的边界，后者由
`test_the_worker_layer_never_imports_settings` 按 glob 守），所以这两层的调用点拿到的必须
已经是这里的产物。**装配 `BailianEmbedder` 本身不在这一层**：它要凭据，而凭据的唯一出口是
`Settings.require_dashscope_key()`，那个调用属于进程入口（P6 的注册点）而不是策略翻译——
放在这里等于让本模块决定「什么时候该因为缺 key 而起不来」。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..domain.model_profile import ModelProfile, build_default_profile
from .breaker import BreakerPolicy
from .embeddings import EmbeddingSpec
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


def embedding_spec_from_settings(settings: Settings) -> EmbeddingSpec:
    """向量作业的传输形状：模型、维度、批大小、单次超时。

    `dim` 与 `model` 是**声明值**——`EmbeddingSpec` 的职责是「回来的每条向量长度必须等于它」，
    所以这里传错不会报错，只会让入库那一批行的 `dense` 与集合 schema 对不上（或更坏：对得上但
    语义空间不是声明的那个）。`EmbeddingSpec.__post_init__` 是唯一的探测器，因此本函数**不预先
    清洗**：空串与带空白的模型名要让它自己拒，抄一份 strip 就等于把那条守卫变成第二套口径。
    """
    return EmbeddingSpec(
        model=settings.embedding_model,
        dim=settings.embedding_dim,
        batch_size=settings.embedding_batch_size,
        timeout_seconds=settings.embedding_timeout_seconds,
    )


def embedding_retry_policy_from_settings(settings: Settings) -> RetryPolicy:
    """Embedding 的重试预算：次数是自己的，退避曲线与 LLM 共用。

    刻意**只**分 `max_attempts` 一个字段：批大小与单次超时已经各自成键，再给一条独立的退避
    就是四个数互相解释。而 `llm_retry_base_ms` / `llm_retry_cap_ms` 说的是「同一把上游捶打的
    节奏」，分两套迟早漂移，漂移的表现是「这次为什么等了 4 秒」有两个答案。
    """
    return RetryPolicy(
        max_attempts=settings.embedding_max_attempts,
        backoff_base_ms=settings.llm_retry_base_ms,
        backoff_cap_ms=settings.llm_retry_cap_ms,
    )


def default_profile_from_settings(settings: Settings) -> ModelProfile:
    """知识库未绑定档位时的兜底档位。"""
    return build_default_profile(
        llm_model=settings.llm_model,
        rerank_model=settings.rerank_model,
        fallback_llm_model=settings.llm_fallback_model,
    )
