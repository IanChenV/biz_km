"""对象存储配置的离线断言：形状、下限与「密钥不进 repr」。

这一层是 IR 落盘的唯一入口，配置错了不会立刻炸——minio SDK 会把带 scheme 的 endpoint
当成主机名的一部分，直到第一次请求才报一个和原因隔了两层的错。所以在此把形状钉死。

`from_settings` 只接受鸭子类型的对象（本模块运行时不 import `Settings`，见
`services/__init__.py` 的约定），测试里用一个具名元组传值就是在验这件事：如果哪天
实现改成 `isinstance(settings, Settings)`，这条就会红。
"""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from typing import Any

import pytest

from kb.core.config import Settings
from kb.services.storage.config import (
    MIN_ACCESS_KEY_BYTES,
    MIN_SECRET_KEY_BYTES,
    ObjectStoreConfig,
)


def _config(**overrides: Any) -> ObjectStoreConfig:
    base: dict[str, Any] = {
        "endpoint": "127.0.0.1:9000",
        "access_key": "akdemo123",
        "secret_key": "secretsecret1",
        "bucket": "kb-documents",
        "secure": False,
    }
    return ObjectStoreConfig(**{**base, **overrides})


class _DuckSettings:
    """只带这五个字段的假 Settings：证明实现没有依赖 Settings 类型本身。"""

    s3_endpoint = "rustfs:9000"
    s3_access_key = "akdemo123"
    s3_secret_key = "secretsecret1"
    s3_bucket = "kb-documents"
    s3_secure = False


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("endpoint", None),
        ("endpoint", 9000),
        ("bucket", None),
        ("access_key", None),
        ("secret_key", 123456789),
        ("secure", "false"),
    ],
)
def test_non_string_fields_fail_as_value_errors(field: str, value: Any) -> None:
    """形状错必须落 ValueError，而不是漏成 `TypeError`（正则）或 `AttributeError`（`.encode`）。

    配置来自环境变量，全部是 str 或 None；把 `S3_SECURE="false"` 当假值、或把缺失项当空串，
    都比在构造期明确报「哪个字段类型不对」难查得多。
    """
    with pytest.raises(ValueError, match=field):
        _config(**{field: value})  # type: ignore[arg-type]


def test_a_wellformed_config_round_trips_its_fields() -> None:
    config = _config()

    assert config.endpoint == "127.0.0.1:9000"
    assert config.bucket == "kb-documents"
    assert config.secure is False


def test_config_is_frozen() -> None:
    config = _config()

    with pytest.raises(FrozenInstanceError):
        config.bucket = "other"  # type: ignore[misc]


def test_from_settings_reads_the_five_s3_fields_without_importing_settings() -> None:
    config = ObjectStoreConfig.from_settings(_DuckSettings())

    assert config.endpoint == "rustfs:9000"
    assert config.secure is False


def test_from_settings_matches_the_real_defaults() -> None:
    """真 Settings 的默认值必须仍能满足本模块的校验，否则 `make up` 之后连不上。"""
    config = ObjectStoreConfig.from_settings(
        # _env_file=None：这条验的是「默认值」，不能让开发机的 .env 参与（否则换台机器结果不同）
        Settings(_env_file=None, s3_access_key="akdemo123", s3_secret_key="secretsecret1")
    )

    assert config.endpoint == "127.0.0.1:9000"
    assert config.bucket == "kb-documents"


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://127.0.0.1:9000",
        "https://127.0.0.1:9000",
        "127.0.0.1:9000/s3",
        "127.0.0.1:9000/",
        "",
        " ",
        "127.0.0.1:9000?x=1",
    ],
)
def test_endpoint_must_be_bare_host_port(endpoint: str) -> None:
    """SDK 要的是 host[:port]：带 scheme / 路径 / 查询串不会报错，而是静默连到别处。"""
    with pytest.raises(ValueError, match="endpoint"):
        _config(endpoint=endpoint)


@pytest.mark.parametrize(
    "endpoint",
    ["rustfs:9000", "127.0.0.1", "s3.internal.example.com:443", "[::1]:9000", "[::1]"],
)
def test_host_only_and_named_hosts_are_accepted(endpoint: str) -> None:
    """方括号 IPv6 字面量也要放行：本机调试用回环 `http://[::1]:9000` 时，把它判成非法配置
    等于强迫用户改成 IPv4，而报错文本还指向「不能带 scheme」——那是误导。"""
    assert _config(endpoint=endpoint).endpoint == endpoint


@pytest.mark.parametrize("endpoint", ["127.0.0.1:0", "127.0.0.1:65536", "[::1]:99999"])
def test_out_of_range_ports_fail_at_construction(endpoint: str) -> None:
    """正则只保证端口是 1-5 位数字，范围得再判一次。`host:99999` 能通过正则，
    但故障要推迟到第一次连接才出现，与本模块「形状错在构造期报」的立意相悖。"""
    with pytest.raises(ValueError, match="端口"):
        _config(endpoint=endpoint)


@pytest.mark.parametrize(
    "bucket",
    [
        "",
        "KB-Documents",  # 大写
        "ab",  # 太短
        "a" * 64,  # 太长
        "kb_documents",  # 下划线
        "kb..documents",  # 相邻点号（S3 明确禁止；相邻连字符是允许的，见下面的通过样例）
        ".kb-documents",
        "kb-documents.",
        "192.168.1.1",  # 点分数字看起来像 IP
    ],
)
def test_bucket_names_are_validated_like_s3_bucket_names(bucket: str) -> None:
    with pytest.raises(ValueError, match="bucket"):
        _config(bucket=bucket)


@pytest.mark.parametrize("bucket", ["kb-documents", "a-b", "kb--documents", "doc-ir", "x" * 63])
def test_plausible_bucket_names_pass(bucket: str) -> None:
    assert _config(bucket=bucket).bucket == bucket


@pytest.mark.parametrize(
    ("access_key", "secret_key"),
    [
        ("", "secretsecret1"),
        ("ak", "secretsecret1"),  # 低于 RustFS 的 3 字节下限
        ("akdemo123", ""),
        ("akdemo123", "short"),  # 低于 8 字节下限
    ],
)
def test_credentials_below_the_server_side_floors_are_rejected_locally(
    access_key: str, secret_key: str
) -> None:
    """RustFS 缺凭据只 WARN 并回落到内置账号，短凭据才 FATAL 退出——本机先拦，
    免得等到容器起不来再去猜是哪一端的问题。"""
    with pytest.raises(ValueError, match="凭据"):
        _config(access_key=access_key, secret_key=secret_key)


def test_the_documented_floors_are_the_measured_ones() -> None:
    """3 / 8 是 2026-12-08 在 rustfs 1.0.7 上实测出来的启动下限，不是抄来的。"""
    assert MIN_ACCESS_KEY_BYTES == 3
    assert MIN_SECRET_KEY_BYTES == 8

    _config(access_key="abc", secret_key="a" * MIN_SECRET_KEY_BYTES)


def test_secrets_never_appear_in_repr() -> None:
    """配置对象会被打进日志与异常上下文，密钥出现在 repr 里就是静默泄漏。"""
    config = _config(access_key="akdemo123", secret_key="supersecretvalue")

    rendered = repr(config)
    assert "supersecretvalue" not in rendered
    assert "akdemo123" not in rendered
    assert "127.0.0.1:9000" in rendered  # 端点不是秘密，排障时要看得见
