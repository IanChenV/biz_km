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
