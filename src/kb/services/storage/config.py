"""对象存储配置值对象。

只有五个字段，全部来自环境变量（`Settings.s3_*`），本模块在运行时不 import `Settings`
（见 `services/__init__.py` 的约定，`from_settings` 接受鸭子类型）。在这里把形状钉死，
是因为这三类写错都不会在配置时报错，而是在第一次请求时以一个和原因隔了两层的形态出现：

- **endpoint 带 scheme**：minio SDK 期望 `host[:port]`，`http://host:9000` 会被当成主机名
  去做 DNS，报错是「名字解析失败」，看不出是多了个前缀。
- **凭据太短**：RustFS 1.0.7 的启动下限是 access ≥3 字节、secret ≥8 字节，低于它就 FATAL
  退出（2026-12-08 实测）。更糟的是**完全不给凭据时它只打 WARN 并回落到内置账号
  `rustfsadmin`**，容器照样 healthy——所以编排文件用的是必填插值（`${S3_ACCESS_KEY:?...}`），
  本机这层再拦一次，两端都不给静默空间。
- **密钥进 repr**：配置对象会被打进日志和异常上下文，密钥出现在 repr 里就是静默泄漏。

桶名规则按 S3 的口径来（RustFS 沿用 S3 命名），不是凭喜好挑刺：`KB-Documents` 与
`kb_documents` 在 SigV4 的 virtual-host 拼接下会变成不可解析的主机名。本项目走 path-style
（不设 `RUSTFS_SERVER_DOMAINS`），但把规则前置到构造期仍然便宜，且换后端时不用重学。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:  # pragma: no cover - 仅类型检查期
    from kb.core.config import Settings

__all__ = ["MIN_ACCESS_KEY_BYTES", "MIN_SECRET_KEY_BYTES", "ObjectStoreConfig"]

#: 2026-12-08 在 rustfs/rustfs:1.0.7 上实测的启动下限（低于它容器直接 FATAL 退出）
MIN_ACCESS_KEY_BYTES = 3
MIN_SECRET_KEY_BYTES = 8

#: `host[:port]`：允许点号、连字符、下划线（主机名与容器服务名）；也接受方括号形式的
#: IPv6 字面量（`[::1]:9000`）——不加这条的话本机调试用 IPv6 回环会被判成非法配置。
#: 端口先按 1-5 位放行，数值范围由 `_MAX_PORT` 再判一次：正则写不出「≤65535」。
_ENDPOINT_RE = re.compile(r"\A(?:[A-Za-z0-9][A-Za-z0-9._-]*|\[[0-9A-Fa-f:.]+\])(?::\d{1,5})?\Z")
#: TCP 端口上界。`host:99999` 能通过正则，但故障要推迟到第一次连接才出现，与本模块立意相悖
_MAX_PORT = 65_535
#: S3 桶名：3-63 字符，首尾必须是字母或数字，中间只允许小写字母 / 数字 / `.` / `-`
_BUCKET_RE = re.compile(r"\A[a-z0-9][a-z0-9.\-]{1,61}[a-z0-9]\Z")
#: 点分四段看起来像 IPv4，S3 明确禁止（会让 virtual-host 拼接产生歧义）
_IPV4_LIKE_RE = re.compile(r"\A\d{1,3}(?:\.\d{1,3}){3}\Z")


def _port_of(endpoint: str) -> int | None:
    """末段是不是端口。方括号 IPv6 要先排除：`[::1]` 里也有冒号，按最后一个冒号切会把
    `1]` 当端口读，而它其实是地址的一部分（`[::1]:9000` 的端口在 `]` 之后，切法正确）。
    """
    if endpoint.endswith("]"):
        return None
    _head, sep, tail = endpoint.rpartition(":")
    if not sep or not tail.isdigit():
        return None
    return int(tail)


class _S3Settings(Protocol):
    """`from_settings` 依赖的最小面：五个字段，不关心它是不是 `Settings` 实例。"""

    s3_endpoint: str
    s3_access_key: str
    s3_secret_key: str
    s3_bucket: str
    s3_secure: bool


@dataclass(frozen=True)
class ObjectStoreConfig:
    """一个对象存储端点 + 一对凭据 + 一个桶。`secure` 只控制 TLS，不控制校验强度。"""

    endpoint: str
    bucket: str
    secure: bool = False
    #: 密钥不参与 repr / eq 之外的输出；`field(repr=False)` 是硬要求，不是风格
    access_key: str = field(default="", repr=False)
    secret_key: str = field(default="", repr=False)

    def __post_init__(self) -> None:
        # 非字符串先拦下：直接进正则会得到 `TypeError: expected string or bytes-like object`，
        # 进 `.encode()` 会得到 `AttributeError`。这一层的约定是「形状错 ⇒ ValueError」，
        # 与 parsing / chunking 各层一致（`core/errors.py` 只把 AppError 映射成 4xx，
        # 而配置错误本就该在构造期以明确的字段名失败）
        for name in ("endpoint", "bucket", "access_key", "secret_key"):
            value = getattr(self, name)
            if not isinstance(value, str):
                raise ValueError(f"{name} 必须是字符串（收到 {type(value).__name__}）")

        # `secure` 收非布尔同样要拦：它决定 http/https，`"false"` 是真值，会被当成开 TLS
        secure = self.secure
        if not isinstance(secure, bool):
            raise ValueError(f"secure 必须是布尔值（收到 {type(secure).__name__}）")

        self._validate_endpoint(self.endpoint)
        self._validate_bucket(self.bucket)
        self._validate_credentials(self.access_key, self.secret_key)

    @classmethod
    def from_settings(cls, settings: Settings | _S3Settings) -> ObjectStoreConfig:
        """把配置翻译成值对象。调用点在组装根（`main.py` / worker 入口），不在网关内部。"""
        return cls(
            endpoint=settings.s3_endpoint,
            access_key=settings.s3_access_key,
            secret_key=settings.s3_secret_key,
            bucket=settings.s3_bucket,
            secure=settings.s3_secure,
        )

    @staticmethod
    def _validate_endpoint(endpoint: str) -> None:
        # 故意不做 strip：环境变量里混进空白本身就是该修的错，静默修好会让下一次部署再犯
        if not _ENDPOINT_RE.match(endpoint):
            raise ValueError(
                "endpoint 必须是裸 host[:port]，不能带 scheme、路径或查询串："
                f"收到 {endpoint!r}（带 scheme 时 SDK 会把它当主机名解析）"
            )
        port = _port_of(endpoint)
        if port is not None and not 1 <= port <= _MAX_PORT:
            raise ValueError(f"endpoint 的端口必须在 1-{_MAX_PORT} 之间，收到 {endpoint!r}")

    @staticmethod
    def _validate_bucket(bucket: str) -> None:
        if not _BUCKET_RE.match(bucket) or ".." in bucket or _IPV4_LIKE_RE.match(bucket):
            raise ValueError(
                "bucket 必须符合 S3 桶名规则（3-63 位小写字母 / 数字 / `.` / `-`，"
                f"首尾是字母或数字，不得相邻点号或形似 IPv4）：收到 {bucket!r}"
            )

    @staticmethod
    def _validate_credentials(access_key: str, secret_key: str) -> None:
        # 消息里只出现长度，绝不回显凭据本身——错误文本会进日志
        if len(access_key.encode("utf-8")) < MIN_ACCESS_KEY_BYTES or (
            len(secret_key.encode("utf-8")) < MIN_SECRET_KEY_BYTES
        ):
            raise ValueError(
                f"凭据长度低于服务端下限（access ≥{MIN_ACCESS_KEY_BYTES} 字节、"
                f"secret ≥{MIN_SECRET_KEY_BYTES} 字节）：当前 "
                f"access={len(access_key.encode('utf-8'))} secret={len(secret_key.encode('utf-8'))}"
                "。凭据缺失时 RustFS 只 WARN 并回落到内置账号，绝不能靠默认值蒙过去"
            )
