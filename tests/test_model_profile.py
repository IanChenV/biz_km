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


def test_cache_key_distinguishes_every_field_that_shapes_the_request() -> None:
    """客户端缓存键漏掉任何一个影响请求形状的字段，都是「拿到别人的参数且零报错」。

    `max_output_tokens` 是 P4 生成层补上的一项：同模型同温、只有输出上限不同的两个档位，
    此前共享同一个键，先建的客户端会把另一个档位的上限盖掉。正对照（同参数必同键）与
    `max_context_tokens` 的反向断言同样必要——前者挡住「键里塞满无关字段也算通过」，
    后者钉住「不进请求的字段不该在键里」，否则一个纯粹的预算改动会让客户端白白重建。
    """
    base = make()
    hotter = make(temperature=0.9)
    thinking = make(enable_thinking=True)
    longer = make(max_output_tokens=4096)
    same = make()
    budget_only = make(max_context_tokens=8192)

    assert base.cache_key != hotter.cache_key
    assert base.cache_key != thinking.cache_key
    assert base.cache_key != longer.cache_key
    assert base.cache_key == same.cache_key
    assert base.cache_key == budget_only.cache_key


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
