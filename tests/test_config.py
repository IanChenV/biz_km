"""配置校验：维度、日志级别与连接串是后续所有阶段的依赖前提。"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from kb.core.config import Settings


def build(**overrides: object) -> Settings:
    # _env_file=None：单测不受本机 .env 影响
    return Settings(_env_file=None, **overrides)  # type: ignore[call-arg]


def test_defaults_target_milvus_lite_when_uri_missing() -> None:
    settings = build()

    assert settings.use_milvus_lite is True
    assert settings.milvus_target == settings.milvus_lite_path


def test_explicit_uri_switches_to_server_mode() -> None:
    settings = build(milvus_uri="http://milvus:19530")

    assert settings.use_milvus_lite is False
    assert settings.milvus_target == "http://milvus:19530"


def test_log_level_is_normalized() -> None:
    assert build(log_level=" debug ").log_level == "DEBUG"


def test_invalid_log_level_is_rejected() -> None:
    with pytest.raises(ValidationError):
        build(log_level="verbose")


@pytest.mark.parametrize("dim", [256, 512, 768, 1024, 1536, 2048, 2560])
def test_supported_embedding_dims_are_accepted(dim: int) -> None:
    assert build(embedding_dim=dim).embedding_dim == dim


@pytest.mark.parametrize("dim", [0, 300, 4096])
def test_unsupported_embedding_dims_are_rejected(dim: int) -> None:
    # 维度不匹配会在写入向量时报错，配置阶段就要拦下
    with pytest.raises(ValidationError):
        build(embedding_dim=dim)


def test_dsn_carries_utf8mb4() -> None:
    settings = build(mysql_password="secret-pw")

    assert settings.mysql_async_dsn.startswith("mysql+aiomysql://kb:secret-pw@")
    assert settings.mysql_sync_dsn.startswith("mysql+pymysql://kb:secret-pw@")
    assert settings.mysql_async_dsn.endswith("charset=utf8mb4")
    assert settings.mysql_sync_dsn.endswith("charset=utf8mb4")


def test_dashscope_key_is_required_at_call_site() -> None:
    with pytest.raises(RuntimeError, match="DASHSCOPE_API_KEY"):
        build(dashscope_api_key="  ").require_dashscope_key()

    assert build(dashscope_api_key="sk-x").require_dashscope_key() == "sk-x"


def test_settings_are_immutable() -> None:
    settings = build()

    with pytest.raises(ValidationError):
        settings.app_port = 9000  # type: ignore[misc]


#: 互相制约的配置对：(overrides, 报错里必须同时出现的**两个** env 键名)
_CONSTRAINED_PAIRS: tuple[tuple[dict[str, object], tuple[str, ...]], ...] = (
    (
        {"llm_total_budget_seconds": 5, "llm_first_token_timeout_seconds": 15},
        ("LLM_TOTAL_BUDGET_SECONDS", "LLM_FIRST_TOKEN_TIMEOUT_SECONDS"),
    ),
    (
        {"llm_retry_cap_ms": 100, "llm_retry_base_ms": 200},
        ("LLM_RETRY_CAP_MS", "LLM_RETRY_BASE_MS"),
    ),
    (
        {"breaker_min_calls": 2, "breaker_failure_threshold": 5},
        ("BREAKER_MIN_CALLS", "BREAKER_FAILURE_THRESHOLD"),
    ),
    (
        {"breaker_open_seconds": 60, "breaker_max_open_seconds": 30},
        ("BREAKER_MAX_OPEN_SECONDS", "BREAKER_OPEN_SECONDS"),
    ),
    (
        {"llm_model": "qwen-x", "llm_fallback_model": "qwen-x"},
        ("LLM_FALLBACK_MODEL", "LLM_MODEL"),
    ),
    (
        {"chunk_max_tokens": 80, "chunk_min_tokens": 512},
        ("CHUNK_MIN_TOKENS", "CHUNK_MAX_TOKENS"),
    ),
)


@pytest.mark.parametrize(("overrides", "mentions"), _CONSTRAINED_PAIRS)
def test_contradictory_budgets_fail_at_construction(
    overrides: dict[str, object], mentions: tuple[str, ...]
) -> None:
    """互相矛盾的数值必须在 `Settings()` 当场炸，而不是等到第一次调用。

    这些分支此前一句测试都没有（`--cov` 显示 `_validate_model_resilience` 的五个 `if`
    全是 miss）——「有校验」与「校验会触发」是两件事，后者只有测过才知道没写反方向。

    报错文本必须点出**两个** env 键名，所以这里逐个 assert，而不是把第一个名字塞进
    `pytest.raises(match=...)` 就完事：只提一侧的报错会把排障推回读源码那一层——运维看着
    `BREAKER_MIN_CALLS 太小`去翻 `.env`，而真正该改的是 `BREAKER_FAILURE_THRESHOLD`。
    原先 `match=` 只 checked 一个名字，docstring 却写着「必须点出两个」，那条承诺是空的。
    """
    with pytest.raises(ValidationError) as excinfo:
        build(**overrides)

    message = str(excinfo.value)
    for key in mentions:
        assert key in message, f"报错文本没点出 {key}：{message}"


@pytest.mark.parametrize(
    "overrides",
    [
        {"llm_total_budget_seconds": 60, "llm_first_token_timeout_seconds": 15},
        {"llm_retry_cap_ms": 4000, "llm_retry_base_ms": 200},
        {"breaker_min_calls": 10, "breaker_failure_threshold": 5},
        {"breaker_open_seconds": 30, "breaker_max_open_seconds": 300},
        {"llm_model": "qwen-x", "llm_fallback_model": "qwen-y"},
        {"chunk_max_tokens": 512, "chunk_min_tokens": 80},
    ],
)
def test_matching_budgets_are_accepted(overrides: dict[str, object]) -> None:
    """反方向也要测：把 `<=` 写成 `>=` 时，只有正例能让它变红。"""
    build(**overrides)  # 不抛即通过


# ---------------------------------------------------------------------------
# Embedding 的传输形状：单边界的三个字段
# ---------------------------------------------------------------------------

#: (字段, 边界值)。四个都是「刚好在闸口上」的取值——只测中间值测不出 `le` 写成了 `lt`。
_EMBEDDING_EDGES: tuple[tuple[str, object], ...] = (
    ("embedding_batch_size", 1),
    ("embedding_batch_size", 256),
    ("embedding_timeout_seconds", 0.001),
    ("embedding_max_attempts", 1),
    ("embedding_max_attempts", 5),
)

#: (字段, 越界值)。`0` 那一族是「不抛就等于允许一次请求发 0 条正文」的形状。
_EMBEDDING_VIOLATIONS: tuple[tuple[str, object], ...] = (
    ("embedding_batch_size", 0),
    ("embedding_batch_size", 257),
    ("embedding_timeout_seconds", 0),
    ("embedding_timeout_seconds", -1.0),
    ("embedding_max_attempts", 0),
    ("embedding_max_attempts", 6),
)


@pytest.mark.parametrize(("field", "value"), _EMBEDDING_EDGES)
def test_embedding_budget_edges_are_accepted(field: str, value: object) -> None:
    assert getattr(build(**{field: value}), field) == value


@pytest.mark.parametrize(("field", "value"), _EMBEDDING_VIOLATIONS)
def test_embedding_budget_violations_name_the_field_they_came_from(
    field: str, value: object
) -> None:
    """越界要当场炸，且报错点得出**是哪个字段**。

    `EMBEDDING_BATCH_SIZE=0` 若被收下，表现不是启动失败而是「一次请求发 0 条正文」，一路走到
    `embed_batch` 才以空向量或除零的形状出现——那一串里没有 env 键名，运维无从连回配置。
    pydantic 自己就带字段路径（这里是 `ValueError` 分支才需要手写大写键名），因此断的是
    小写字段名，不是再造一条文案。
    """
    with pytest.raises(ValidationError) as excinfo:
        build(**{field: value})

    assert field in str(excinfo.value)
