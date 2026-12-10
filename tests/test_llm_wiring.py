"""配置到策略对象的翻译，以及跨字段约束在配置层就要失败。"""

from __future__ import annotations

from dataclasses import replace

import pytest
from pydantic import ValidationError

from kb.core.config import Settings
from kb.domain.model_profile import ModelProfile
from kb.llm.breaker import BreakerPolicy
from kb.llm.chat import ChatSpec
from kb.llm.embeddings import EmbeddingSpec
from kb.llm.policy import RetryPolicy, TimeoutPolicy
from kb.llm.rerank import RerankSpec
from kb.llm.wiring import (
    agent_mcp_allowed_tools_from_settings,
    breaker_policy_from_settings,
    chat_spec_from_profile,
    decision_chat_spec_from_profile,
    default_profile_from_settings,
    embedding_retry_policy_from_settings,
    embedding_spec_from_settings,
    rerank_base_url_from_settings,
    rerank_retry_policy_from_settings,
    rerank_spec_from_profile,
    retry_policy_from_settings,
    timeout_policy_from_settings,
)


def build(**overrides: object) -> Settings:
    return Settings(_env_file=None, **overrides)  # type: ignore[call-arg]


def _profile(**overrides: object) -> ModelProfile:
    kwargs: dict[str, object] = {
        "profile_id": "p-short",
        "display_name": "短答案",
        "llm_model": "qwen3.7-plus",
        "rerank_model": "rerank-from-profile",
        "temperature": 0.7,
        "max_output_tokens": 256,
        "enable_thinking": True,
    }
    kwargs.update(overrides)
    return ModelProfile.create(**kwargs)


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


def test_chat_spec_projects_every_profile_field_that_shapes_the_request() -> None:
    """档位里的三个生成参数必须**逐个**出现在请求形状里。

    漏一个不报错：管理员在后台勾了「思考模式」而模型根本没思考（`enable_thinking` 走
    `extra_body`，写错位置就是静默的）。同时钉住 spec **没有** model 字段——生成有降级链，
    链上是谁由 `CallChain` 说，两处都有模型名就是两个真值来源。
    """
    profile = _profile(temperature=1.3, max_output_tokens=512, enable_thinking=False)

    spec = chat_spec_from_profile(profile)

    assert isinstance(spec, ChatSpec)
    assert (spec.temperature, spec.max_output_tokens, spec.enable_thinking) == (1.3, 512, False)
    assert not hasattr(spec, "model")

    # 正向对照：勾上思考模式确实翻到了 False→True，而不是恒为某个常量
    assert chat_spec_from_profile(_profile(enable_thinking=True)).enable_thinking is True


def test_the_decision_spec_overrides_thinking_and_nothing_else() -> None:
    """决策档 = 生成档**只**在 `enable_thinking` 上不同，其余逐字段相等。

    两个方向各有静默失败。不覆盖思考模式：决策步走非流式，而外部口径称思考模式要求增量流式
    （计划 R2），症状是「决策整条路 400 → `FAIL_FAST` → 每次问答 502」，排查的人会先翻图装配。
    反过来若把它写成手工重建的字段清单（而不是 `replace`），日后 `ModelProfile` 加一个影响请求的
    字段，生成侧带上了、决策侧静默少带——`== ` 这一条正是那个漂移的探测器，故断的是**整份相等**
    而不是逐个字段。正对照取生成侧同档位：`chat_spec_from_profile` 那边思考模式确实是 True，
    说明 False 是我们**盖掉**的，不是两处都读不到档位。
    """
    profile = _profile(enable_thinking=True, temperature=1.1, max_output_tokens=321)

    decision = decision_chat_spec_from_profile(profile)
    generative = chat_spec_from_profile(profile)

    assert decision.enable_thinking is False
    assert generative.enable_thinking is True
    assert replace(decision, enable_thinking=True) == generative


def test_rerank_spec_takes_the_model_from_the_profile_not_the_settings_default() -> None:
    """两个来源各给一个不同的模型名，才看得出接的是哪一根线。

    读错成 `Settings.rerank_model` 不会报错——请求照发、结果照回，只是某个知识库改了自己的
    重排模型而线上仍用全局那个。超时反向：它属于运维口径（集群负载），不属于档位。
    """
    settings = build(rerank_model="rerank-global", rerank_timeout_seconds=3.5)
    profile = _profile()

    spec = rerank_spec_from_profile(profile, settings)

    assert isinstance(spec, RerankSpec)
    assert spec.model == "rerank-from-profile"
    assert spec.model != settings.rerank_model
    assert spec.timeout_seconds == 3.5


def test_rerank_retry_policy_splits_attempts_but_shares_the_backoff_curve() -> None:
    """与 embedding 那条同一取舍：次数各自、退避共用一条曲线。

    三个数分别来自三个键（`rerank_max_attempts` / `llm_retry_base_ms` / `llm_retry_cap_ms`），
    所以三者都取不同的值，接错任何一根都会红。
    """
    settings = build(
        rerank_max_attempts=1,
        llm_max_attempts=4,
        embedding_max_attempts=3,
        llm_retry_base_ms=150,
        llm_retry_cap_ms=900,
    )

    rerank = rerank_retry_policy_from_settings(settings)

    assert isinstance(rerank, RetryPolicy)
    assert rerank.max_attempts == 1
    assert rerank.max_attempts != retry_policy_from_settings(settings).max_attempts
    assert (rerank.backoff_base_ms, rerank.backoff_cap_ms) == (150, 900)


def test_the_rerank_base_url_setting_is_not_the_compatible_mode_one() -> None:
    """两个 base 默认就必须不同，且重排那个不带 `/compatible-mode`。

    这条钉的是**配置**，`tests/test_llm_rerank.py::test_the_request_is_the_native_rerank_path_on_our_base_url`
    钉的是**上线的 URL**——合起来才挡住「顺手把 `dashscope_base_url` 传给 `BailianReranker`」
    这种看起来省一个键的改法。两者的路径段不同（实测 `/api/v1` 与 `/compatible-mode/v1`），
    顶错就是 404，而 404 在检索层只是一次 `RERANK_FAILED` 降级。
    """
    settings = build()

    assert settings.dashscope_base_url.endswith("/compatible-mode/v1")
    assert settings.dashscope_rerank_base_url.endswith("/api/v1")
    assert settings.dashscope_rerank_base_url != settings.dashscope_base_url
    assert "compatible-mode" not in settings.dashscope_rerank_base_url


def test_the_rerank_base_accessor_hands_out_the_rerank_key_not_the_chat_one() -> None:
    """装配点唯一该调的是这个函数，而它**必须**取 `dashscope_rerank_base_url`。

    两个键各给一个不同的值才看得出接的是哪根线：读错不会有任何运行时症状——请求打到
    compatible-mode 的 404，被 `rerank_visible` 折成一次 `RERANK_FAILED` 降级，答案照出、
    只是排序停在融合序。反向那一半（顶成兼容端点就当场拒）挡的是运维照着 chat 那段抄配置。
    """
    settings = build(dashscope_rerank_base_url="https://gw.invalid/api/v1")

    assert rerank_base_url_from_settings(settings) == "https://gw.invalid/api/v1"
    assert rerank_base_url_from_settings(settings) != settings.dashscope_base_url

    with pytest.raises(ValueError, match="重排"):
        rerank_base_url_from_settings(
            build(dashscope_rerank_base_url="https://gw.invalid/compatible-mode/v1")
        )


def test_the_mcp_allowlist_is_stripped_but_keeps_order_and_duplicates() -> None:
    """逐项 strip、丢空项，但**保序且不去重**。

    三个形状各自都是一种「看起来已经对了」：带空格的名字进白名单后匹配不到任何工具，而
    `adapt` 的 `unused` 会把它报成「白名单写了但远端没这个工具」——把一个手改 `.env` 的空格
    指认成一次上游缺工具。丢空项挡的是尾随逗号：`"".split(",")` 交出 `[""]`，那个空串是一个
    **谁都不可能匹配上**的名字，会永远挂在 `unused` 里。反过来不去重是刻意的——`adapt` 按
    `frozenset` 判存在性（重复不影响放行），而 `unused` 要按运维**写下的次序**回报，去重会吃掉
    「同一个工具写了两遍」这条线索。正对照是空字符串那一支：清空旋钮必须得到空集而不是一个
    装着空串的一元组，否则「没配白名单」与「配了一个空名字」在闸门里同形。
    """
    assert agent_mcp_allowed_tools_from_settings(
        build(agent_mcp_allowed_tools=" crm.search , crm.fetch,, crm.fetch ")
    ) == ("crm.search", "crm.fetch", "crm.fetch")
    assert agent_mcp_allowed_tools_from_settings(build(agent_mcp_allowed_tools="")) == ()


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
    assert chat_spec_from_profile(default_profile_from_settings(settings)).max_output_tokens > 0
    assert rerank_spec_from_profile(default_profile_from_settings(settings), settings).model
    assert rerank_retry_policy_from_settings(settings).max_attempts >= 1
    # 两个 agent 侧翻译者在默认值下也要真的跑一次：P6 的装配点是它们唯一的调用者，
    # 「起不来」如果等到那时才现形，报错会指向 REST 进程而不是配置。
    decision = decision_chat_spec_from_profile(default_profile_from_settings(settings))
    assert decision.enable_thinking is False
    assert agent_mcp_allowed_tools_from_settings(settings) == ()
