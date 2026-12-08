"""对象存储网关的离线断言（替身在 `tests/storage_fakes.py`）。

替身不模拟 S3 协议本身——SigV4 能不能与 RustFS 互通是 `test_storage_rustfs.py` 与真容器的事，
桩件跑绿不能替代它（见 CLAUDE.md「验证结论要分层」）。这里能证的是三件会静默出错的事：

1. **对象键只由整数 id 组成**：一旦把原始文件名拼进 key，路径穿越与文件名泄漏就同时进来，
   而且同一个文档换名重传会落两个对象，`ir_object_key` 与真相脱钩。
2. **错误必须分类**：缺 key 与「网络/签名/权限失败」要分成两类异常。全 catch 成一种，
   上层就没法区分「索引说对象在但存储说没有」和「存储此刻不可用」——前者要修数据，
   后者要重试。
3. **响应体要关**：minio 的 `get_object` 返回的是带连接的 urllib3 响应，不读不关会漏连接。
"""

from __future__ import annotations

import inspect
from typing import Any

import pytest
from minio import Minio
from urllib3 import HTTPResponse

from kb.core.errors import AppError, UpstreamError
from kb.services.storage.config import ObjectStoreConfig
from kb.services.storage.s3 import (
    IR_OBJECT_SUFFIX,
    ObjectNotFoundError,
    ObjectResponse,
    ObjectStorage,
    build_ir_object_key,
    ensure_bucket,
    fetch_bytes,
    open_client,
    put_bytes,
)
from storage_fakes import BUCKET, _Response, _s3_error, _StubStorage

#: 协议自己声明的方法名。**不写死清单**：加了协议方法却不写死，上面两条参数名门禁会自动覆盖它；
#: 写死了就会漏——漏掉的那条恰好是下一次漂移发生的地方。
_PROTOCOL_METHODS = frozenset(
    name
    for name, member in inspect.getmembers(ObjectStorage, inspect.isfunction)
    if not name.startswith("_")
)


def _config(**overrides: Any) -> ObjectStoreConfig:
    base: dict[str, Any] = {
        "endpoint": "127.0.0.1:9000",
        "access_key": "akdemo123",
        "secret_key": "secretsecret1",
        "bucket": BUCKET,
        "secure": False,
    }
    return ObjectStoreConfig(**{**base, **overrides})


def test_object_key_is_built_only_from_ids() -> None:
    key = build_ir_object_key(tenant_id=7, document_id=42, version_id=9)

    assert key == f"ir/7/42/9{IR_OBJECT_SUFFIX}"
    assert not key.startswith("/")
    assert ".." not in key


@pytest.mark.parametrize(
    ("tenant_id", "document_id", "version_id"), [(0, 1, 1), (-1, 1, 1), (1, 0, 1), (1, 1, -3)]
)
def test_non_positive_ids_are_rejected(tenant_id: int, document_id: int, version_id: int) -> None:
    """id ≤ 0 说明上游传错了（自增主键从 1 起），拼进 key 就是两个不同实体共用一个对象。"""
    with pytest.raises(ValueError, match="id"):
        build_ir_object_key(tenant_id=tenant_id, document_id=document_id, version_id=version_id)


def test_object_key_stays_inside_the_column_limit() -> None:
    key = build_ir_object_key(
        tenant_id=2**63,
        document_id=2**63,
        version_id=2**63,
    )

    assert len(key) <= 1024  # 对齐 DocumentVersion.ir_object_key


def test_put_then_fetch_round_trips_the_payload() -> None:
    client = _StubStorage()
    key = build_ir_object_key(tenant_id=1, document_id=2, version_id=3)

    put_bytes(client, bucket=BUCKET, key=key, payload=b'{"nodes":[]}')
    fetched = fetch_bytes(client, bucket=BUCKET, key=key)

    assert fetched == b'{"nodes":[]}'
    put = next(kwargs for name, kwargs in client.calls if name == "put_object")
    assert put["length"] == len(b'{"nodes":[]}')  # 长度错了 SDK 会静默截断


def test_fetch_closes_the_response_stream() -> None:
    client = _StubStorage()
    key = "ir/1/2/3/ir.json"
    client.objects[(BUCKET, key)] = b"x"

    fetch_bytes(client, bucket=BUCKET, key=key)

    assert "read" in client.track
    assert "close" in client.track


def test_missing_object_raises_a_typed_not_found_error() -> None:
    client = _StubStorage()

    with pytest.raises(ObjectNotFoundError) as info:
        fetch_bytes(client, bucket=BUCKET, key="ir/1/2/3/ir.json")

    assert isinstance(info.value, AppError)
    assert info.value.code == "object_not_found"


def test_service_side_s3_errors_surface_as_upstream_failures() -> None:
    """SignatureDoesNotMatch / AccessDenied / 5xx 不能冒充「对象不存在」——
    否则一次凭据轮换会看起来像整批 IR 丢失。"""
    for code in ("SignatureDoesNotMatch", "AccessDenied", "InternalError", "BucketNotFound"):
        client = _StubStorage(fetch_error=_s3_error(code))

        with pytest.raises(UpstreamError):
            fetch_bytes(client, bucket=BUCKET, key="ir/1/2/3/ir.json")


def test_transport_errors_also_surface_as_upstream_failures() -> None:
    client = _StubStorage(fetch_error=OSError("connection refused"))

    with pytest.raises(UpstreamError):
        fetch_bytes(client, bucket=BUCKET, key="ir/1/2/3/ir.json")


def test_put_failures_also_surface_as_upstream_failures() -> None:
    """写侧的分类与读侧对称：凭据轮换期间的 AccessDenied 不能被报成「对象没写进去所以不存在」。"""

    class _WriteFails(_StubStorage):
        def put_object(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
            raise _s3_error("AccessDenied")

    with pytest.raises(UpstreamError):
        put_bytes(_WriteFails(), bucket=BUCKET, key="ir/1/2/3/ir.json", payload=b"{}")


def test_ensure_bucket_creates_once_and_is_idempotent() -> None:
    client = _StubStorage()

    ensure_bucket(client, bucket=BUCKET)
    ensure_bucket(client, bucket=BUCKET)

    assert client.names().count("make_bucket") == 1


class _RaceOnCreate(_StubStorage):
    """`bucket_exists` 说没有，`make_bucket` 抛一个指定错误码——冷启期的 TOCTOU 形态。

    基类的 `bucket_exists` 读的是 `self.buckets`，而两个竞态分支都要「探测时确实还没有」，
    所以这里连探测一起覆写，而不是只在 `make_bucket` 里抛（那样两次调用之间桶就凭空出现了）。
    """

    code = ""

    def bucket_exists(self, bucket_name: str) -> bool:
        self.calls.append(("bucket_exists", {"bucket_name": bucket_name}))
        return False

    def make_bucket(self, bucket_name: str) -> None:
        self.calls.append(("make_bucket", {"bucket_name": bucket_name}))
        raise _s3_error(self.code)


def test_losing_the_create_race_to_ourselves_is_not_an_error() -> None:
    """两个 worker 同时冷启：先 `bucket_exists` 再 `make_bucket`，后到的那个拿到
    `BucketAlreadyOwnedByYou`。这是幂等成功，报出去会让每次部署都变成一次故障排查。"""
    client = _RaceOnCreate()
    client.code = "BucketAlreadyOwnedByYou"

    ensure_bucket(client, bucket=BUCKET)  # 不抛即通过

    assert client.names().count("make_bucket") == 1


def test_a_bucket_owned_by_someone_else_is_still_refused() -> None:
    """`BucketAlreadyExists`（名字归别人）不能与上一条一起吞：吞掉之后 IR 会静默写进一个
    不归本项目管的桶，而下次冷启 `bucket_exists` 照样返回 True，两处都不留痕。

    这也是一次「顺手简化」的哨兵——把两个码并成一个集合就能让前一条测试继续绿。
    """
    client = _RaceOnCreate()
    client.code = "BucketAlreadyExists"

    with pytest.raises(UpstreamError):
        ensure_bucket(client, bucket=BUCKET)


def test_open_client_passes_endpoint_credentials_and_tls_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}

    class _Recorder:
        def __init__(self, **kwargs: Any) -> None:
            seen.update(kwargs)

    monkeypatch.setattr("kb.services.storage.s3.Minio", _Recorder)
    config = _config(endpoint="rustfs:9000", secure=True)

    open_client(config)  # type: ignore[arg-type]

    assert seen["endpoint"] == "rustfs:9000"
    assert seen["access_key"] == "akdemo123"
    assert seen["secret_key"] == "secretsecret1"
    assert seen["secure"] is True


def test_the_real_sdk_satisfies_the_protocol() -> None:
    """`ObjectStorage` 是运行时可检查的 Protocol：SDK 升级砍掉任一方法，这条就红，
    而不是等到第一次上传时抛 AttributeError。"""
    client = Minio(
        "127.0.0.1:9000", access_key="akdemo123", secret_key="secretsecret1", secure=False
    )

    assert isinstance(client, ObjectStorage)


def test_the_stub_also_satisfies_the_protocol() -> None:
    """替身与真客户端走同一份契约，否则单元测试证明的是另一个接口。

    注意这一条只比**方法名**：`runtime_checkable` 的 `isinstance` 不检查签名，所以光有它不够，
    参数名的漂移由下面两条补。
    """
    assert isinstance(_StubStorage(), ObjectStorage)


def _protocol_params(name: str) -> list[str]:
    member = inspect.signature(getattr(ObjectStorage, name)).parameters
    return [param for param in member if param != "self"]


def _missing_params(target: object, name: str) -> list[str]:
    available = set(inspect.signature(getattr(target, name)).parameters)
    return [param for param in _protocol_params(name) if param not in available]


@pytest.mark.parametrize("method_name", sorted(_PROTOCOL_METHODS))
def test_the_stub_declares_every_protocol_parameter_name(method_name: str) -> None:
    """参数名漂移是 isinstance 抓不到的那一半：网关按**关键字**传 `content_type`，
    替身若把它吞进 `**kwargs`，桩件全绿而真 SDK 上签名对不上（本轮实测过一次）。"""
    assert _missing_params(_StubStorage(), method_name) == []


@pytest.mark.parametrize("method_name", sorted(_PROTOCOL_METHODS))
def test_the_real_sdk_declares_every_protocol_parameter_name(method_name: str) -> None:
    """SDK 改名（例如 `bucket_name` → `bucket`）时这条先红，而不是等到运行期 TypeError。"""
    assert _missing_params(Minio, method_name) == []


def test_the_response_surface_is_what_urllib3_actually_offers() -> None:
    """`fetch_bytes` 用 `with` + `read()` 打的是 urllib3 响应，方法名对不上就是漏关连接。

    两侧都验：真身 `HTTPResponse` 与替身 `_Response` 满足同一份 `ObjectResponse`，
    否则「桩件里流被关好了」这句话证的仍是另一个对象。
    """
    assert issubclass(HTTPResponse, ObjectResponse)
    assert isinstance(_Response(b"x", track=[]), ObjectResponse)
