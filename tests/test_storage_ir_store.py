"""IR 落库/回读的契约测试（替身客户端，真容器版在 test_storage_rustfs.py）。

这里最要紧的是**摘要口径**与**校验顺序**两件事：

- `DocumentVersion` 有两条摘要，`ir_sha256` 含解析器标识（用来筛「需重解析」），
  `content_sha256` 只含规范化正文（用来判「向量可复用」）。对象存储的完整性校验必须用
  前者——它才是「这堆字节」的指纹。拿 `content_sha256` 去校验字节，两份不同解析器产出的
  同正文会互通过，损坏与替换就一起被放过去了。
- 校验必须在 `from_json_bytes` 之前：半个 IR 送去重建索引，比直接报错难查得多
  （它会先静默产出一批缺块的 Chunk，再在最不可解释的地方炸）。
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

import pytest

from kb.db.models.content import DocumentVersion
from kb.services.parsing import digest_document, from_json_bytes, normalized_text
from kb.services.parsing.encoding import DecodedText
from kb.services.parsing.markdown import parse_markdown
from kb.services.storage.ir_store import (
    IR_BUCKET_MAX_LENGTH,
    IR_OBJECT_KEY_MAX_LENGTH,
    IrIntegrityError,
    IrLocation,
    load_ir,
    store_ir,
)
from kb.services.storage.s3 import build_ir_object_key
from storage_fakes import BUCKET, _s3_error, _StubStorage

SOURCE = """# 差旅报销制度

国内出差需提前在系统里申请，**未经审批**的行程一律不予报销。

## 申请流程

1. 提交出差申请单。
2. 主管审批通过后预订机票。

| 职级 | 上限 |
| --- | --- |
| 一般 | 300元 |
"""


def _document():
    decoded = DecodedText(text=SOURCE, encoding="utf-8", fell_back=False)
    return parse_markdown(SOURCE, decoded=decoded)


def _ids(**overrides: int) -> dict[str, int]:
    base = {"tenant_id": 7, "document_id": 42, "version_id": 9}
    return {**base, **overrides}


def test_store_returns_the_four_columns_verbatim() -> None:
    client = _StubStorage()
    document = _document()
    digest = digest_document(document)

    location = store_ir(client, digest=digest, bucket=BUCKET, **_ids())

    assert location.bucket == BUCKET
    assert location.object_key == build_ir_object_key(**_ids())
    assert location.sha256 == digest.sha256
    assert location.size_bytes == digest.size_bytes


def test_location_field_lengths_fit_the_orm_columns() -> None:
    """复制过来的列宽必须与 ORM 对上，否则构造期合法、插入期 500。"""
    columns = DocumentVersion.__table__.columns

    assert columns["ir_bucket"].type.length == IR_BUCKET_MAX_LENGTH == 64
    assert columns["ir_object_key"].type.length == IR_OBJECT_KEY_MAX_LENGTH == 1024


def test_the_integrity_digest_is_ir_sha256_not_content_sha256() -> None:
    """两条摘要最容易用错的一处：`content_sha256` 不是字节指纹。

    真夹具里两者本来就不同（`ir_sha256` 含解析器标识），所以这条不是空断言。
    """
    client = _StubStorage()
    digest = digest_document(_document())

    location = store_ir(client, digest=digest, bucket=BUCKET, **_ids())

    assert digest.sha256 != digest.content_sha256
    assert location.sha256 == digest.sha256


def test_stored_bytes_are_exactly_the_serialized_ir() -> None:
    client = _StubStorage()
    document = _document()

    store_ir(client, digest=digest_document(document), bucket=BUCKET, **_ids())

    stored = client.objects[(BUCKET, build_ir_object_key(**_ids()))]
    assert stored == digest_document(document).payload
    assert json.loads(stored.decode("utf-8"))  # 落的是合法 JSON，不是 repr
    assert len(stored) == digest_document(document).size_bytes


def test_stored_objects_are_tagged_as_json() -> None:
    """`content_type` 要透传到对象上：落进桶里的是 JSON，而默认 `application/octet-stream`
    会让任何用 S3 客户端直接翻桶排障的人先猜一轮格式。"""
    client = _StubStorage()

    store_ir(client, digest=digest_document(_document()), bucket=BUCKET, **_ids())

    options = client.options[(BUCKET, build_ir_object_key(**_ids()))]
    assert options["content_type"] == "application/json"


def test_load_round_trips_back_to_the_same_document() -> None:
    client = _StubStorage()
    document = _document()

    location = store_ir(client, digest=digest_document(document), bucket=BUCKET, **_ids())
    reloaded = load_ir(client, location)

    assert normalized_text(reloaded) == normalized_text(document)
    assert digest_document(reloaded).sha256 == digest_document(document).sha256


def test_a_tampered_payload_fails_the_digest_check_before_parsing() -> None:
    """校验顺序的哨兵：**等长**替换一个节点类型名——JSON 依旧合法、长度依旧吻合，
    唯一还能发现它被改过的就是摘要。若这里报的是「解析失败」而不是「摘要不符」，
    说明校验被放到了反序列化之后。"""
    client = _StubStorage()
    location = store_ir(client, digest=digest_document(_document()), bucket=BUCKET, **_ids())
    raw = client.objects[(BUCKET, location.object_key)]
    assert raw.count(b"paragraph") > 0
    tampered = raw.replace(b"paragraph", b"Paragraph", 1)
    assert len(tampered) == len(raw)
    client.objects[(BUCKET, location.object_key)] = tampered

    with pytest.raises(IrIntegrityError) as info:
        load_ir(client, location)

    assert "摘要" in str(info.value)


def test_a_short_read_is_reported_as_a_length_mismatch() -> None:
    """截掉一截时报「长度不符」而不是「摘要不符」：长度是免费信息，先报它能让排障的人
    一眼看出是读了半个对象，而不是以为内容被换过。"""
    client = _StubStorage()
    location = store_ir(client, digest=digest_document(_document()), bucket=BUCKET, **_ids())
    payload = client.objects[(BUCKET, location.object_key)]
    client.objects[(BUCKET, location.object_key)] = payload[:-3]

    with pytest.raises(IrIntegrityError) as info:
        load_ir(client, location)

    assert "长度" in str(info.value)


def test_a_missing_object_is_an_integrity_error_not_a_404() -> None:
    """MySQL 说有这个对象而存储说没有：这是数据不一致，不是「资源不存在」。

    映射成 404 会让用户以为文档被删了，映射成 409 才指向该修的那一侧。
    """
    client = _StubStorage()
    location = IrLocation(
        bucket=BUCKET,
        object_key="ir/7/42/9/ir.json",
        sha256="a" * 64,
        size_bytes=10,
    )

    with pytest.raises(IrIntegrityError):
        load_ir(client, location)


def test_transport_failure_is_not_mistaken_for_corruption() -> None:
    client = _StubStorage(fetch_error=OSError("connection refused"))
    location = IrLocation(
        bucket=BUCKET, object_key="ir/7/42/9/ir.json", sha256="a" * 64, size_bytes=10
    )

    with pytest.raises(Exception) as info:  # UpstreamError，不是 IrIntegrityError
        load_ir(client, location)

    assert not isinstance(info.value, IrIntegrityError)
    assert getattr(info.value, "code", "") == "upstream_error"


@pytest.mark.parametrize("code", ["AccessDenied", "SignatureDoesNotMatch", "InternalError"])
def test_service_side_errors_propagate_as_upstream(code: str) -> None:
    client = _StubStorage(fetch_error=_s3_error(code))
    location = IrLocation(
        bucket=BUCKET, object_key="ir/7/42/9/ir.json", sha256="a" * 64, size_bytes=10
    )

    with pytest.raises(Exception) as info:
        load_ir(client, location)

    assert not isinstance(info.value, IrIntegrityError)


def test_an_empty_payload_is_refused_before_any_write() -> None:
    """空对象不是「一份合法的空 IR」。写进去之后 load 会以更难解释的形态失败，
    所以在这里拦，并且不留对象。"""
    client = _StubStorage()
    digest = digest_document(_document())
    empty = type(digest)(
        payload=b"",
        sha256=hashlib.sha256(b"").hexdigest(),
        size_bytes=0,
        content_sha256=digest.content_sha256,
    )

    with pytest.raises(IrIntegrityError):
        store_ir(client, digest=empty, bucket=BUCKET, **_ids())

    assert client.objects == {}


def test_a_digest_that_disagrees_with_the_payload_is_refused_before_write() -> None:
    """写侧拦住比读侧发现便宜：落盘就等于让 `ir_sha256` 指向一个校验不过的对象，
    此后每次重建索引都会撞 409，而日志里看不到是谁写坏的。"""
    client = _StubStorage()
    digest = digest_document(_document())
    bogus = type(digest)(
        payload=digest.payload,
        sha256="c" * 64,
        size_bytes=digest.size_bytes,
        content_sha256=digest.content_sha256,
    )

    with pytest.raises(IrIntegrityError):
        store_ir(client, digest=bogus, bucket=BUCKET, **_ids())

    assert client.objects == {}


def test_re_storing_the_same_version_overwrites_the_same_key() -> None:
    """重跑同一个 version 必须落回同一个 key：否则一次崩溃就留下两个对象，
    而 `ir_object_key` 只记得其中一个。"""
    client = _StubStorage()
    digest = digest_document(_document())

    first = store_ir(client, digest=digest, bucket=BUCKET, **_ids())
    second = store_ir(client, digest=digest, bucket=BUCKET, **_ids())

    assert first == second
    assert client.names().count("put_object") == 2


@pytest.mark.parametrize(
    "overrides",
    [
        {"sha256": "abc"},  # 不是 64 位十六进制
        {"sha256": "z" * 64},
        {"size_bytes": 0},
        {"size_bytes": -1},
        {"object_key": ""},
        {"object_key": "/ir/7/42/9/ir.json"},
        {"object_key": "ir/7/../9/ir.json"},
        {"object_key": "ir/" + ("x" * 2000)},
        {"bucket": ""},
        # 非字符串要落 ValueError，而不是 `len(True)` 的 TypeError / `True.startswith` 的
        # AttributeError：这一层的口径是「构造期形状错 = ValueError」，与 chunking / parsing 一致
        {"bucket": True},
        {"bucket": 7},
        {"object_key": None},
        {"object_key": 7},
        {"sha256": None},
        {"sha256": 1},
        {"size_bytes": True},
        {"size_bytes": "12"},
    ],
)
def test_location_rejects_shapes_the_database_or_the_client_would_hate(
    overrides: dict[str, Any],
) -> None:
    bad: dict[str, Any] = {
        "bucket": BUCKET,
        "object_key": "ir/7/42/9/ir.json",
        "sha256": "a" * 64,
        "size_bytes": 12,
    }

    with pytest.raises(ValueError):
        IrLocation(**{**bad, **overrides})


def test_load_rejects_a_location_whose_digest_is_not_the_stored_one() -> None:
    """库里记的摘要与实际对象不符 ⇒ 回读不能「顺手修一下」，只能报不一致。"""
    client = _StubStorage()
    document = _document()
    payload = digest_document(document).payload
    key = build_ir_object_key(**_ids())
    client.objects[(BUCKET, key)] = payload

    location = IrLocation(
        bucket=BUCKET,
        object_key=key,
        sha256="b" * 64,
        size_bytes=len(payload),
    )

    with pytest.raises(IrIntegrityError):
        load_ir(client, location)


def test_from_json_bytes_is_the_only_deserialization_path() -> None:
    """回读走的是 parsing 的唯一入口（与「重新解析」同一条反序列化路径）。

    这条是给未来的人看的：如果 storage 里出现第二套 json→IR 的映射，IR 的兼容性就分叉了。
    """
    client = _StubStorage()
    document = _document()
    location = store_ir(client, digest=digest_document(document), bucket=BUCKET, **_ids())
    raw = client.objects[(BUCKET, location.object_key)]

    assert load_ir(client, location) == from_json_bytes(raw)
