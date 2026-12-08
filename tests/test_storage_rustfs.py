"""RustFS 真容器复核（默认 skip）。

    RUN_INTEGRATION=1 uv run pytest tests/test_storage_rustfs.py -q

配置走 `Settings` → `ObjectStoreConfig.from_settings`，也就是**生产同一条配置路径**：
这样这一层顺带证明了「`.env` 里的 s3_* 形状能通过本模块的校验」，而不是测试自己拼一套。

为什么必须有这一层：`test_storage_s3.py` 的替身只验调用形状，它证不了 SigV4 能不能与
RustFS 1.0.7 互通、覆盖写是不是真覆盖、删不存在的 key 报不报错。这三件事在生产里都以
「偶发丢失 / 陈旧副本」的形态出现，而在桩件里永远绿（见 CLAUDE.md「验证结论要分层」）。

凭据只来自环境变量 / `.env`，本文件里没有任何默认密钥，断言也不回显凭据。
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterator
from io import BytesIO
from typing import Any

import pytest

from kb.core.config import Settings
from kb.core.errors import UpstreamError
from kb.services.parsing import digest_document, normalized_text
from kb.services.parsing.encoding import DecodedText
from kb.services.parsing.markdown import parse_markdown
from kb.services.storage.config import ObjectStoreConfig
from kb.services.storage.ir_store import IrLocation, load_ir, store_ir
from kb.services.storage.s3 import (
    ObjectNotFoundError,
    build_ir_object_key,
    ensure_bucket,
    fetch_bytes,
    open_client,
    put_bytes,
)

pytestmark = pytest.mark.integration

_PROBE_KEYS = ("probe/empty", "probe/meta", "probe/overwrite", "probe/etag", "probe/absent")

SOURCE = """# 差旅报销制度

国内出差需提前在系统里申请，**未经审批**的行程一律不予报销。

## 申请流程

1. 提交出差申请单。
2. 主管审批通过后预订机票。

| 职级 | 上限 |
| --- | --- |
| 一般 | 300元 |

```python
def demo():
    return "代码块也要进 IR"
```
"""

#: 固定 id：重跑覆盖同一对象，不会在桶里堆测试垃圾
IDS = {"tenant_id": 900_001, "document_id": 900_002, "version_id": 900_003}


def _settings() -> Settings:
    return Settings()


if os.environ.get("RUN_INTEGRATION") != "1":
    pytest.skip(
        "集成测试需显式开启：RUN_INTEGRATION=1（且 .env 里四个 s3_* 齐备）",
        allow_module_level=True,
    )
if not _settings().s3_access_key or not _settings().s3_secret_key:
    pytest.skip("s3_access_key / s3_secret_key 未配置，跳过真容器复核", allow_module_level=True)


def _document():
    return parse_markdown(SOURCE, decoded=DecodedText(SOURCE, "utf-8", False))


def _config() -> ObjectStoreConfig:
    """生产路径：Settings → from_settings（顺带证明 .env 里的形状满足本模块校验）。"""
    return ObjectStoreConfig.from_settings(_settings())


@pytest.fixture
def client() -> Iterator[Any]:
    config = _config()
    raw = open_client(config)
    ensure_bucket(raw, bucket=config.bucket)
    yield raw
    # 清场：测试对象留在桶里会让「列表计数」类断言变成假绿。
    # 已实测 RustFS 删不存在的 key 不报错，所以这里不需要存在性判断。
    for key in (*_PROBE_KEYS, build_ir_object_key(**IDS)):
        raw.remove_object(config.bucket, key)


def test_ir_round_trips_through_the_real_server(client: Any) -> None:
    """一份真 IR 走完整条路：解析 → store → fetch → load，回读与原文档等价。"""
    config = _config()
    document = _document()
    digest = digest_document(document)

    location = store_ir(client, digest=digest, bucket=config.bucket, **IDS)
    raw = fetch_bytes(client, bucket=config.bucket, key=location.object_key)
    reloaded = load_ir(client, location)

    assert hashlib.sha256(raw).hexdigest() == location.sha256
    assert normalized_text(reloaded) == normalized_text(document)
    assert digest_document(reloaded).sha256 == digest.sha256


def test_location_is_reconstructible_from_plain_column_values(client: Any) -> None:
    """四列要能从 MySQL 读回的标量重建，回读才不依赖进程内状态。"""
    config = _config()
    stored = store_ir(client, digest=digest_document(_document()), bucket=config.bucket, **IDS)

    rebuilt = IrLocation(
        bucket=str(stored.bucket),
        object_key=str(stored.object_key),
        sha256=str(stored.sha256),
        size_bytes=int(stored.size_bytes),
    )

    assert normalized_text(load_ir(client, rebuilt)) == normalized_text(_document())


def test_overwriting_the_same_key_leaves_exactly_one_object(client: Any) -> None:
    """桩件证不了覆盖语义：若 RustFS 实际是「同名新建版本」，重跑就留下两份对象，
    而 `ir_object_key` 只指向其中一份，重建索引时读到的是陈旧那一份。"""
    config = _config()
    key = "probe/overwrite"

    put_bytes(client, bucket=config.bucket, key=key, payload=b"first")
    put_bytes(client, bucket=config.bucket, key=key, payload=b"second")
    listing = list(client.list_objects(config.bucket, prefix="probe/overwrite"))

    assert [obj.object_name for obj in listing] == [key]
    assert fetch_bytes(client, bucket=config.bucket, key=key) == b"second"


def test_etag_is_md5_so_it_cannot_verify_a_round_trip(client: Any) -> None:
    """已实测：RustFS 的 etag 是 MD5（32 位十六进制），与我们的 sha256 不是一个算法。

    这条断言是为了拦住一种「顺手优化」：用 etag 代替 sha256 校验。看着省事，实际把完整性
    口径换成 MD5，而 MD5 对内容篡改不具对抗性。
    """
    config = _config()
    payload = b"etag-must-not-be-trusted-as-our-digest"
    sha = hashlib.sha256(payload).hexdigest()

    result = client.put_object(config.bucket, "probe/etag", BytesIO(payload), len(payload))
    etag = str(result.etag or "").strip('"')

    assert len(etag) == 32
    assert etag != sha


def test_removing_a_missing_key_is_not_an_error(client: Any) -> None:
    """已实测：删不存在的 key 返回成功。所以清理路径不能靠「删除是否报错」判断对象在不在，
    要判存在就得显式 stat / list。"""
    client.remove_object(_config().bucket, "probe/never-existed")  # 不抛即通过


def test_zero_byte_object_and_user_metadata_round_trip(client: Any) -> None:
    """0 字节对象与 `x-amz-meta-*` 都能往返——说明 `ir_store` 拒空 payload 是**策略**，
    不是服务端限制。

    两侧键名不对称，已实测（RustFS 1.0.7 + minio SDK）：`put_object` 收**裸名**（`ir-probe`），
    `stat_object` / `get_object` 返回的是 `urllib3` 的 `HTTPHeaderDict`，即**全部响应头**且带
    `x-amz-meta-` 前缀——SDK 在 HEAD 路径上不做去前缀。按裸名取会恒得 `None`，看着像「服务端
    吞了元数据」，实际是取错了键。所以这里显式带前缀取，并用同一个键名做往返断言。
    """
    config = _config()

    client.put_object(
        config.bucket,
        "probe/empty",
        BytesIO(b""),
        0,
        metadata={"ir-probe": "yes"},
    )
    stat = client.stat_object(config.bucket, "probe/empty")
    headers = {str(name).lower(): str(value) for name, value in dict(stat.metadata or {}).items()}

    # `Object` 的字段是 `size` 而不是 `length`；0 是合法值，所以不能用 `or` 兜底
    assert stat.size == 0
    assert headers.get("x-amz-meta-ir-probe") == "yes"


def test_absent_key_surfaces_as_typed_not_found(client: Any) -> None:
    """真服务端的 404 必须落到 `ObjectNotFoundError`，不是 `UpstreamError`：
    前者要修数据，后者会被重试逻辑吞掉。"""
    config = _config()

    with pytest.raises(ObjectNotFoundError):
        fetch_bytes(client, bucket=config.bucket, key="probe/absent")


def test_wrong_credentials_do_not_look_like_missing_objects(client: Any) -> None:
    """对象确实存在（用真凭据写进去），换成错凭据后必须报上游失败而不是「对象不存在」。

    一次密钥轮换若被读成「整批 IR 丢了」，修复方向就完全错了。
    """
    good = _config()
    key = "probe/absent"
    put_bytes(client, bucket=good.bucket, key=key, payload=b"present")

    bogus = ObjectStoreConfig(
        endpoint=good.endpoint,
        access_key=good.access_key,
        secret_key="wrong-secret-value",
        bucket=good.bucket,
        secure=good.secure,
    )
    with pytest.raises(UpstreamError):
        fetch_bytes(open_client(bogus), bucket=bogus.bucket, key=key)


def test_bucket_creation_is_visible_to_a_second_client(client: Any) -> None:
    """`ensure_bucket` 的幂等性要在真服务端成立两次，否则每次 worker 启动都会撞桶已存在。"""
    config = _config()
    second = open_client(config)

    ensure_bucket(second, bucket=config.bucket)
    assert second.bucket_exists(config.bucket)
