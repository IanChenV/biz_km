"""原始字节的落盘与回读契约（替身客户端；真容器版在 `test_storage_rustfs.py`）。

`ir_store` 管「解析产物」，这一层管「用户上传的那份原文件」。四条口径与 IR 不同，每条都在此钉住：

- **键里没有版本段**（`raw/{tenant}/{document}/source`）。`Document.object_key` 是一列，而
  `document_version` 侧没有任何原始文件列（下面那条 `test_document_version_has_no_raw_columns`
  钉的就是这件事）——按版本建键会让每次重传留下一个**没有任何行指向的对象**：没人列举它，
  也就没人删它。按文档建键则「一行一个对象」，重传覆盖。
- **键里也没有文件名**（`s3.py` 约定 1 的同一条：路径穿越面 + 日志泄漏面）。因此
  `store_raw` 的签名里压根没有 `file_name` / `mime_type` 的位置，并由一条按 `inspect.signature`
  的断言守住——想加参数就得先改掉那条断言，也就是先做一次显式裁决。
- **摘要自算，不信 etag**。RustFS 的 etag 实测是 MD5（长 32），拿它当 sha256 等于没有校验。
- **`content_type` 恒 `application/octet-stream`**。原文件的 mime 住在 `Document.mime_type`，
  对象头上再放一份就是第二个真相源；且那个值是客户端报上来的，让它进对象头意味着将来做
  预签名下载时，上传方能决定浏览器以什么类型渲染这坨字节。
"""

from __future__ import annotations

import hashlib
import inspect
from typing import Any

import pytest

from kb.db.models.content import Document, DocumentVersion
from kb.services.storage.raw_store import (
    RAW_OBJECT_KEY_MAX_LENGTH,
    RAW_SHA256_HEX_LENGTH,
    RawIntegrityError,
    RawLocation,
    build_raw_object_key,
    delete_raw,
    load_raw,
    store_raw,
)
from storage_fakes import BUCKET, _s3_error, _StubStorage

#: 一份「原文件」的样子：UTF-8 中文字节，不是 JSON、也不是能被反序列化成 IR 的东西
PAYLOAD = "# 差旅报销制度\n\n国内出差需提前申请，**未经审批**的行程不予报销。\n".encode()


def _ids(**overrides: int) -> dict[str, int]:
    base = {"tenant_id": 7, "document_id": 42}
    return {**base, **overrides}


def _store(client: _StubStorage, **overrides: Any) -> RawLocation:
    kwargs: dict[str, Any] = {"payload": PAYLOAD, "bucket": BUCKET, **_ids()}
    return store_raw(client, **{**kwargs, **overrides})


def _location(**overrides: Any) -> RawLocation:
    base: dict[str, Any] = {
        "bucket": BUCKET,
        "object_key": "raw/7/42/source",
        "sha256": hashlib.sha256(PAYLOAD).hexdigest(),
        "size_bytes": len(PAYLOAD),
    }
    return RawLocation(**{**base, **overrides})


# ---------------------------------------------------------------- 键的形状


def test_the_key_is_per_document_and_carries_no_version_segment() -> None:
    key = build_raw_object_key(tenant_id=7, document_id=42)

    assert key == "raw/7/42/source"
    assert not key.startswith("/")
    assert ".." not in key


def test_the_key_builder_takes_exactly_two_ids() -> None:
    """按**参数名集合**断言，不是「不含 version_id」。

    后者挡不住把它改名塞回来（`vid=` / `version=`）；而这里 union 掉两个入口的形参后，
    多一个少一个都要经过这条——想给键加第三段，得先在这里说清它从哪一列来。
    """
    names = set(inspect.signature(build_raw_object_key).parameters) | set(
        inspect.signature(store_raw).parameters
    )

    assert names == {"tenant_id", "document_id", "client", "payload", "bucket"}


@pytest.mark.parametrize(
    ("tenant_id", "document_id"),
    [
        (0, 1),
        (-1, 1),
        (1, 0),
        (1, -3),
        # `True` 是 int 的子类，会拼出 `/1/` 去和真租户 1 抢同一个对象
        (True, 1),
        (1, True),
        # `1.0` 让同一文档落出两个键，「重传覆盖」变成「重传留一份孤儿」
        (1.0, 2),
        ("7", 2),
    ],
)
def test_ids_that_are_not_positive_ints_are_rejected(tenant_id: Any, document_id: Any) -> None:
    with pytest.raises(ValueError, match="id"):
        build_raw_object_key(tenant_id=tenant_id, document_id=document_id)


def test_the_key_stays_inside_the_column_limit() -> None:
    key = build_raw_object_key(tenant_id=2**63 - 1, document_id=2**63 - 1)

    assert len(key) <= RAW_OBJECT_KEY_MAX_LENGTH


def test_the_document_table_has_no_bucket_column() -> None:
    """桶名**不进库**：它由装配根的 `ObjectStoreConfig` 给出，所以每次回读都要显式带上。

    这条钉的是「别顺手加一列」——加了就要迁移，而本轮的迁移预算已经在 0004 上花完。
    """
    columns = Document.__table__.columns

    assert "bucket" not in columns
    assert "object_bucket" not in columns


def test_document_version_has_no_raw_columns() -> None:
    """没有版本级的原始文件列 ⇒ 键也不能有版本段。这两个事实必须一起改。"""
    columns = DocumentVersion.__table__.columns

    assert "raw_object_key" not in columns
    assert "raw_sha256" not in columns
    assert "object_key" not in columns


def test_location_field_lengths_fit_the_orm_columns() -> None:
    """复制过来的列宽必须与 ORM 对上，否则构造期合法、插入期 1406。"""
    columns = Document.__table__.columns

    assert columns["object_key"].type.length == RAW_OBJECT_KEY_MAX_LENGTH == 1024
    assert columns["file_sha256"].type.length == RAW_SHA256_HEX_LENGTH == 64


# ---------------------------------------------------------------- 写


def test_store_returns_the_three_columns_verbatim() -> None:
    client = _StubStorage()

    location = _store(client)

    assert location.bucket == BUCKET
    assert location.object_key == build_raw_object_key(**_ids())
    assert location.sha256 == hashlib.sha256(PAYLOAD).hexdigest()
    assert location.size_bytes == len(PAYLOAD)


def test_the_digest_is_self_computed_not_the_etag() -> None:
    """替身的 etag 是 `0`*32（真 RustFS 回的是 MD5，32 位十六进制）。

    location.sha256 若取自 etag，这条就红；它同时说明 `size_bytes` 也不是从响应头读的。
    """
    client = _StubStorage()

    location = _store(client)

    assert location.sha256 != "0" * 32
    assert len(location.sha256) == 64


def test_stored_bytes_are_exactly_what_was_handed_in() -> None:
    client = _StubStorage()

    _store(client)

    assert client.objects[(BUCKET, build_raw_object_key(**_ids()))] == PAYLOAD


def test_raw_bytes_are_never_tagged_with_a_guessed_content_type() -> None:
    """即使字节内容就是一段 HTML，对象头上也是 `application/octet-stream`。

    用 HTML 做样本不是随手挑的：它是「猜对 mime 会有人受益」的唯一情形（浏览器直接渲染），
    也正是「客户端报上来的 mime 将来被服务端照抄」最坏的那一种。
    """
    client = _StubStorage()
    html = b"<html><body><script>alert(1)</script></body></html>"

    _store(client, payload=html)

    options = client.options[(BUCKET, build_raw_object_key(**_ids()))]
    assert options["content_type"] == "application/octet-stream"


def test_an_empty_payload_is_refused_before_any_write() -> None:
    """空文件不是一次合法上传。它在此拦下是**策略**而非存储限制——
    `test_storage_rustfs.py` 已实测 0 字节对象在 RustFS 上能完整往返，
    所以「写不进去」不可能是理由；理由是回读那侧 `size_bytes > 0` 的闸门会把空对象
    永远读成「长度不符」，一个解释不了的 409。"""
    client = _StubStorage()

    with pytest.raises(RawIntegrityError):
        _store(client, payload=b"")

    assert client.objects == {}
    assert client.names().count("put_object") == 0


def test_a_str_payload_is_refused_before_any_write() -> None:
    """`str` 过不了字节闸门：`hashlib.sha256("x")` 是 TypeError，而这一层的口径是
    「形状错 = ValueError」，且**不能已经写进去**。"""
    client = _StubStorage()

    with pytest.raises(ValueError, match="payload"):
        _store(client, payload=PAYLOAD.decode("utf-8"))

    assert client.objects == {}


def test_re_storing_the_same_document_overwrites_the_same_key() -> None:
    """重传落回同一个对象：否则一次崩溃就留下两个对象，而 `document.object_key` 只记得一个。"""
    client = _StubStorage()

    first = _store(client)
    second = _store(client, payload=PAYLOAD + b"\n")

    assert first.object_key == second.object_key
    assert len(client.objects) == 1
    assert client.names().count("put_object") == 2


def test_two_documents_never_share_an_object() -> None:
    client = _StubStorage()

    _store(client, **_ids(document_id=42))
    _store(client, **_ids(document_id=43))

    assert len(client.objects) == 2


# ---------------------------------------------------------------- 读


def test_load_round_trips_the_exact_bytes() -> None:
    client = _StubStorage()
    location = _store(client)

    assert load_raw(client, location) == PAYLOAD


def test_a_tampered_payload_fails_the_digest_check() -> None:
    """**等长**替换一个字节：长度闸门放行，唯一还能发现它被改过的就是摘要。"""
    client = _StubStorage()
    location = _store(client)
    raw = client.objects[(BUCKET, location.object_key)]
    tampered = bytes([raw[0] ^ 0x20]) + raw[1:]
    assert len(tampered) == len(raw)
    client.objects[(BUCKET, location.object_key)] = tampered

    with pytest.raises(RawIntegrityError) as info:
        load_raw(client, location)

    assert "摘要" in str(info.value)


def test_a_short_read_is_reported_as_a_length_mismatch() -> None:
    client = _StubStorage()
    location = _store(client)
    client.objects[(BUCKET, location.object_key)] = PAYLOAD[:-3]

    with pytest.raises(RawIntegrityError) as info:
        load_raw(client, location)

    assert "长度" in str(info.value)


def test_a_missing_object_is_an_integrity_error_not_a_404() -> None:
    """`document` 行记着 key 而存储说没有：两侧不一致，修复动作指向「重传」，不是「文档被删」。
    与 `load_ir` 同一族（那里指向「重解析」），也因此**不**复用同一个错误类。"""
    client = _StubStorage()

    with pytest.raises(RawIntegrityError) as info:
        load_raw(client, _location())

    assert info.value.http_status == 409
    assert info.value.code == "raw_integrity_error"


def test_transport_failure_is_not_mistaken_for_corruption() -> None:
    client = _StubStorage(fetch_error=OSError("connection refused"))

    with pytest.raises(Exception) as info:
        load_raw(client, _location())

    assert not isinstance(info.value, RawIntegrityError)
    assert getattr(info.value, "code", "") == "upstream_error"


@pytest.mark.parametrize("code", ["AccessDenied", "SignatureDoesNotMatch", "InternalError"])
def test_service_side_errors_propagate_as_upstream(code: str) -> None:
    """一次凭据轮换不能被读成「整批原文件丢了」。"""
    client = _StubStorage(fetch_error=_s3_error(code))

    with pytest.raises(Exception) as info:
        load_raw(client, _location())

    assert not isinstance(info.value, RawIntegrityError)


# ---------------------------------------------------------------- 删


def test_delete_removes_the_object_and_leaves_nothing_behind() -> None:
    """删除的**验证只能靠回读**：桩件没有列举能力，而真存储上「删成功」证明不了曾经存在
    （`test_storage_rustfs.py` 实测过幂等删除），所以这里断的是删完之后再读必炸。"""
    client = _StubStorage()
    location = _store(client)

    delete_raw(client, bucket=location.bucket, object_key=location.object_key)

    assert client.objects == {}
    with pytest.raises(RawIntegrityError):
        load_raw(client, location)


def test_delete_is_idempotent() -> None:
    client = _StubStorage()
    location = _store(client)
    key = location.object_key

    delete_raw(client, bucket=BUCKET, object_key=key)
    delete_raw(client, bucket=BUCKET, object_key=key)

    assert client.names().count("remove_object") == 2


def test_the_compensation_path_leaves_no_object_behind() -> None:
    """受理请求的 unit of work 回滚后，唯一不留孤儿对象的做法就是把刚写的那坨删掉。

    两个方向的泄漏是不同的错：这里防的是「对象在、库里没有指向它的行」（只有存储成本）；
    反方向「行指向一个不存在的对象」由 `load_raw` 报 409。
    """
    client = _StubStorage()
    location = _store(client)

    delete_raw(client, bucket=location.bucket, object_key=location.object_key)

    assert client.objects == {}


@pytest.mark.parametrize(
    "object_key",
    [
        "",
        "/raw/7/42/source",
        "raw/7/../42/source",
        "raw/" + ("x" * 2000),
    ],
)
def test_delete_refuses_a_key_that_could_never_have_been_written(object_key: str) -> None:
    """放行它的代价是**静默删不掉**：`remove_object` 对不存在的 key 不报错，
    于是一个拼错的键看起来就是一次成功的清理。必须在发请求之前拒。"""
    client = _StubStorage()

    with pytest.raises(ValueError):
        delete_raw(client, bucket=BUCKET, object_key=object_key)

    assert client.names().count("remove_object") == 0


def test_delete_refuses_an_empty_bucket() -> None:
    client = _StubStorage()

    with pytest.raises(ValueError, match="bucket"):
        delete_raw(client, bucket="", object_key="raw/7/42/source")

    assert client.names().count("remove_object") == 0


# ---------------------------------------------------------------- 值对象


@pytest.mark.parametrize(
    "overrides",
    [
        {"sha256": "abc"},
        {"sha256": "z" * 64},
        # 大写十六进制过不了列的比较口径（`utf8mb4_0900_ai_ci` 折叠大小写，但校验正则不折叠）
        {"sha256": "A" * 64},
        {"size_bytes": 0},
        {"size_bytes": -1},
        {"object_key": ""},
        {"object_key": "/raw/7/42/source"},
        {"object_key": "raw/7/../42/source"},
        {"object_key": "raw/" + ("x" * 2000)},
        {"bucket": ""},
        {"bucket": True},
        {"bucket": 7},
        {"object_key": None},
        {"sha256": None},
        {"size_bytes": True},
        {"size_bytes": "34"},
    ],
)
def test_location_rejects_shapes_the_database_or_the_client_would_hate(
    overrides: dict[str, Any],
) -> None:
    with pytest.raises(ValueError):
        _location(**overrides)


def test_a_text_location_is_refused_as_value_error_not_type_error() -> None:
    """与 `IrLocation` 同一口径：非字符串落 `ValueError`，消息里要点名是哪个字段。
    漏出去的是 `len(True)` 的 TypeError，认不出字段。"""
    with pytest.raises(ValueError, match="object_key"):
        _location(object_key=True)
