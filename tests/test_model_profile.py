"""档位值对象：非法配置必须在构造期失败，不能流到检索链路再炸。"""

from __future__ import annotations

import dataclasses

import pytest

from kb.domain.model_profile import (
    DEFAULT_PROFILE_ID,
    ModelProfile,
    ModelProfileError,
    build_default_profile,
)


def make(**overrides: object) -> ModelProfile:
    base: dict[str, object] = {
        "profile_id": "fast",
        "display_name": "低成本档",
        "llm_model": "qwen3.7-flash",
        "rerank_model": "qwen3.7-text-rerank",
    }
    base.update(overrides)
    return ModelProfile(**base)  # type: ignore[arg-type]


def test_valid_profile_is_frozen() -> None:
    profile = make()

    with pytest.raises(dataclasses.FrozenInstanceError):
        profile.llm_model = "other"  # type: ignore[misc]


@pytest.mark.parametrize("field_name", ["profile_id", "display_name", "llm_model", "rerank_model"])
def test_blank_required_fields_are_rejected(field_name: str) -> None:
    with pytest.raises(ModelProfileError):
        make(**{field_name: "   "})


@pytest.mark.parametrize("temperature", [-0.1, 2.1, 99])
def test_temperature_out_of_range_is_rejected(temperature: float) -> None:
    with pytest.raises(ModelProfileError):
        make(temperature=temperature)


def test_output_tokens_must_be_smaller_than_context() -> None:
    with pytest.raises(ModelProfileError):
        make(max_context_tokens=1024, max_output_tokens=1024)


def test_fallback_equal_to_primary_is_rejected() -> None:
    # 降级到同一个模型等于没有降级，还会掩盖真实故障
    with pytest.raises(ModelProfileError, match="自环"):
        make(llm_model="qwen3.7-plus", fallback_llm_model="qwen3.7-plus")


def test_create_strips_whitespace_without_mutating() -> None:
    profile = ModelProfile.create(
        profile_id="  pro  ",
        display_name="  高质档 ",
        llm_model=" qwen3.7-max ",
        rerank_model=" qwen3.7-text-rerank ",
        fallback_llm_model="  qwen3.7-plus ",
    )

    assert profile.profile_id == "pro"
    assert profile.llm_model == "qwen3.7-max"
    assert profile.fallback_llm_model == "qwen3.7-plus"
    assert profile.has_fallback is True


def test_chat_token_budget_excludes_output_reserve() -> None:
    profile = make(max_context_tokens=8192, max_output_tokens=1024)

    assert profile.chat_token_budget == 7168


def test_cache_key_distinguishes_thinking_and_temperature() -> None:
    base = make()
    hotter = make(temperature=0.9)
    thinking = make(enable_thinking=True)

    assert base.cache_key != hotter.cache_key
    assert base.cache_key != thinking.cache_key


def test_default_profile_falls_back_to_settings_values() -> None:
    profile = build_default_profile(llm_model="qwen3.7-plus", rerank_model="qwen3.7-text-rerank")

    assert profile.profile_id == DEFAULT_PROFILE_ID
    assert profile.has_fallback is False


def test_blank_fallback_is_normalized_to_no_fallback() -> None:
    profile = ModelProfile.create(
        profile_id="plain",
        display_name="无退路",
        llm_model="qwen3.7-plus",
        rerank_model="qwen3.7-text-rerank",
        fallback_llm_model="   ",
    )

    assert profile.has_fallback is False
