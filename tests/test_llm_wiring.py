"""配置到策略对象的翻译，以及跨字段约束在配置层就要失败。"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from kb.core.config import Settings
from kb.llm.breaker import BreakerPolicy
from kb.llm.embeddings import EmbeddingSpec
from kb.llm.policy import RetryPolicy, TimeoutPolicy
from kb.llm.wiring import (
    breaker_policy_from_settings,
    default_profile_from_settings,
    embedding_retry_policy_from_settings,
    embedding_spec_from_settings,
    retry_policy_from_settings,
    timeout_policy_from_settings,
)


def build(**overrides: object) -> Settings:
    return Settings(_env_file=None, **overrides)  # type: ignore[call-arg]


def test_timeout_policy_carries_all_four_deadlines() -> None:
    settings = build(
        llm_connect_timeout_seconds=2,
        llm_first_token_timeout_seconds=8,
        llm_inter_chunk_timeout_seconds=4,
        llm_total_budget_seconds=30,
    )

    policy = timeout_policy_from_settings(settings)

    assert isinstance(policy, TimeoutPolicy)
    assert policy.connect_seconds == 2
    assert policy.first_token_seconds == 8
    assert policy.inter_chunk_seconds == 4
    assert policy.total_budget_seconds == 30


def test_retry_and_breaker_policies_map_field_names() -> None:
    settings = build(
        llm_max_attempts=2,
        llm_retry_base_ms=150,
        llm_retry_cap_ms=900,
        breaker_failure_threshold=7,
        breaker_min_calls=20,
        breaker_open_seconds=45,
        breaker_max_open_seconds=240,
    )

    retry = retry_policy_from_settings(settings)
    breaker = breaker_policy_from_settings(settings)

    assert isinstance(retry, RetryPolicy) and isinstance(breaker, BreakerPolicy)
    assert (retry.max_attempts, retry.backoff_base_ms, retry.backoff_cap_ms) == (2, 150, 900)
    assert (
        breaker.failure_threshold,
        breaker.min_calls,
        breaker.open_seconds,
        breaker.max_open_seconds,
    ) == (7, 20, 45, 240)


def test_default_profile_uses_configured_models_and_fallback() -> None:
    settings = build(llm_model="qwen3.7-max", llm_fallback_model="qwen3.7-plus")

    profile = default_profile_from_settings(settings)

    assert profile.llm_model == "qwen3.7-max"
    assert profile.fallback_llm_model == "qwen3.7-plus"
    assert profile.rerank_model == settings.rerank_model


def test_embedding_spec_maps_the_four_transport_fields() -> None:
    settings = build(
        embedding_model="emb-x",
        embedding_dim=512,
        embedding_batch_size=7,
        embedding_timeout_seconds=12.5,
    )

    spec = embedding_spec_from_settings(settings)

    assert isinstance(spec, EmbeddingSpec)
    assert (spec.model, spec.dim, spec.batch_size, spec.timeout_seconds) == ("emb-x", 512, 7, 12.5)


def test_embedding_retry_policy_splits_attempts_and_shares_backoff() -> None:
    """次数是 embedding 自己的，退避曲线跟着 LLM 走。

    两个方向都要钉：`embedding_max_attempts` 与 `llm_max_attempts` 各给不同值才证明没接错线，
    而 base/cap 取自 `llm_retry_*` 是**刻意的共用**（本仓只有一条上游捶打的节奏，两套退避迟早
    漂移）。以后要拆成独立字段时，这条会红，红得有理。
    """
    settings = build(
        embedding_max_attempts=2,
        llm_max_attempts=4,
        llm_retry_base_ms=150,
        llm_retry_cap_ms=900,
    )

    embedding = embedding_retry_policy_from_settings(settings)
    generation = retry_policy_from_settings(settings)

    assert isinstance(embedding, RetryPolicy)
    assert embedding.max_attempts == 2
    assert generation.max_attempts == 4
    assert (embedding.backoff_base_ms, embedding.backoff_cap_ms) == (150, 900)


def test_a_blank_embedding_model_fails_in_the_spec_not_here() -> None:
    """翻译层不预先清洗：空模型名由 `EmbeddingSpec` 拒，抄一份 strip 就是第二套口径。"""
    settings = build(embedding_model="   ")

    with pytest.raises(ValueError, match="不能为空"):
        embedding_spec_from_settings(settings)


@pytest.mark.parametrize(
    "overrides",
    [
        {"llm_total_budget_seconds": 5, "llm_first_token_timeout_seconds": 15},
        {"llm_retry_base_ms": 5000, "llm_retry_cap_ms": 1000},
        {"breaker_failure_threshold": 9, "breaker_min_calls": 3},
        {"breaker_open_seconds": 600, "breaker_max_open_seconds": 300},
        {"llm_model": "qwen3.7-plus", "llm_fallback_model": "qwen3.7-plus"},
    ],
)
def test_inconsistent_resilience_settings_are_rejected(overrides: dict[str, object]) -> None:
    # 这类配置错误不会立刻报错，只会在故障时表现为「降级没生效」，必须启动就挡
    with pytest.raises(ValidationError):
        build(**overrides)


def test_defaults_are_self_consistent() -> None:
    """照默认值就能装配：这一条挡的是「模板齐了但起不来」，不是某个取值的合理性。

    `embedding_batch_size` 的默认 10 是**保守占位**（compatible-mode 的真实上限本机无凭据只有
    401，见 CLAUDE.md「模型接入」与 `tools/probe_embeddings.py`），所以这里只断它落在合法区间，
    不断它是最优值——把未实测的数当事实钉进断言，探针量出别的值时这条会变成长期的假失败。
    """
    settings = build()

    assert timeout_policy_from_settings(settings).total_budget_seconds > 0
    assert retry_policy_from_settings(settings).max_attempts >= 1
    assert default_profile_from_settings(settings).has_fallback is False
    assert 1 <= embedding_spec_from_settings(settings).batch_size <= 256
    assert embedding_retry_policy_from_settings(settings).max_attempts >= 1
