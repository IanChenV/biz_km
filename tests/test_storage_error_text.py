"""对外 message 与日志 detail 的分层：寻址坐标与内容指纹不许出现在客户端那一侧。

判据是 `core/errors.py` 自己写的那句话——「code 用于前端分支处理，message 面向用户，detail
仅进日志」，而 `error_envelope` 把 `exc.message` 原样写进响应体。于是「把排障坐标顺手拼进
message」等于把桶名、对象键（形状 `raw/{tenant}/{document}/source`）与内容摘要一起交给调用方
——那一侧可能是另一个租户，也可能只是一个只该看到 404 的请求。

**两侧都断**：message 不含、detail 必含。只断前者时「把 detail 也删掉」照样全绿，那不是在修
泄漏，是在把留痕一起抹掉（规矩 10）。同一份坐标在 worker 那一侧怎么续上账，见
`tests/test_workers_failure_text.py`——那条断言才是这里敢清空 message 的前提。

`_check_bucket` / `IrLocation.__post_init__` 那些形状报错刻意**不在**本文件射程内：它们抛的是
`ValueError`，而 `ValueError` 不是 API 面（规矩 21，生产侧 500 + 日志，不回显原文）。
"""

from __future__ import annotations

from typing import Any

import pytest

from kb.core.errors import AppError, UpstreamError
from kb.services.parsing.serialize import IrDigest
from kb.services.storage.ir_store import IrIntegrityError, IrLocation, load_ir, store_ir
from kb.services.storage.raw_store import RawIntegrityError, RawLocation, load_raw, store_raw
from kb.services.storage.s3 import (
    ObjectNotFoundError,
    delete_bytes,
    ensure_bucket,
    fetch_bytes,
    put_bytes,
)
from storage_fakes import _s3_error, _StubStorage

#: 一眼可辨的桶名。所有断言都拿它做探针，所以它绝不能出现在任何 message 里。
BUCKET_MARKER = "leakprobe-bucket"
#: 与 `build_ir_object_key` 同形状但带探针段的键；`raw_store` / `ir_store` 自产的键由下面两条判。
KEY_MARKER = "leakprobe/42/9/source"

#: 坐标出现的形式：参数名写进 message 就是泄漏的形状（`bucket=` / `key=` 是本轮实测到的两种写法）。
_COORDINATE_MARKERS = (BUCKET_MARKER, KEY_MARKER, "leakprobe", "bucket=", "key=")


def _assert_log_only(exc: AppError, **expected: Any) -> None:
    """message 干净、detail 带得上坐标，两件事一起断。

    `expected` 是「这条错误**应该**在日志侧留下哪些坐标」，逐项比对而不是只判非空——
    把 detail 写成 `{"hint": "..."}` 也算非空，但那样什么都没留住。
    """
    assert isinstance(exc.detail, dict), f"detail 必须是结构化字典，实得 {exc.detail!r}"
    for name, needle in expected.items():
        assert exc.detail[name] == needle, f"detail 少了 {name}={needle!r}"
    for marker in _COORDINATE_MARKERS:
        assert marker not in exc.message, f"message 带出了坐标 {marker!r}：{exc.message}"


class _PutFails(_StubStorage):
    def put_object(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
        raise _s3_error("AccessDenied")

    def remove_object(self, *_args: Any, **_kwargs: Any) -> None:
        raise _s3_error("InternalError")


class _MakeBucketFails(_StubStorage):
    def make_bucket(self, bucket_name: str) -> None:
        self.calls.append(("make_bucket", {"bucket_name": bucket_name}))
        raise _s3_error("AccessDenied")


# --- s3 网关：四个动作用同一套翻译 -----------------------------------------------


def test_a_put_failure_names_the_action_not_the_coordinates() -> None:
    with pytest.raises(UpstreamError) as info:
        put_bytes(_PutFails(), bucket=BUCKET_MARKER, key=KEY_MARKER, payload=b"x")

    _assert_log_only(
        info.value, bucket=BUCKET_MARKER, object_key=KEY_MARKER, s3_code="AccessDenied"
    )
    assert "写入对象" in info.value.message, "调用方还得看得出是哪一步坏的"


def test_a_read_failure_names_the_action_not_the_coordinates() -> None:
    client = _StubStorage(fetch_error=_s3_error("SignatureDoesNotMatch"))

    with pytest.raises(UpstreamError) as info:
        fetch_bytes(client, bucket=BUCKET_MARKER, key=KEY_MARKER)

    _assert_log_only(
        info.value, bucket=BUCKET_MARKER, object_key=KEY_MARKER, s3_code="SignatureDoesNotMatch"
    )


def test_a_delete_failure_names_the_action_not_the_coordinates() -> None:
    with pytest.raises(UpstreamError) as info:
        delete_bytes(_PutFails(), bucket=BUCKET_MARKER, key=KEY_MARKER)

    _assert_log_only(
        info.value, bucket=BUCKET_MARKER, object_key=KEY_MARKER, s3_code="InternalError"
    )


def test_an_unreachable_endpoint_keeps_coordinates_in_the_log_side() -> None:
    """传输失败的 detail 原本是 `_describe(exc)` 一个字典；坐标要么并进同一个字典，要么另开
    一层，但不能丢——「对象存储不可达」这句对运维没用，坐标才有用。"""
    client = _StubStorage(fetch_error=OSError("connection refused"))

    with pytest.raises(UpstreamError) as info:
        fetch_bytes(client, bucket=BUCKET_MARKER, key=KEY_MARKER)

    _assert_log_only(info.value, bucket=BUCKET_MARKER, object_key=KEY_MARKER)
    assert info.value.detail["error_type"] == "OSError"


def test_a_missing_object_is_404_shaped_without_echoing_the_key() -> None:
    """缺对象报的是 `ObjectNotFoundError`（404），它是**直接回给用户**的那一类：把键写进
    message 等于告诉对方对象存储内部的目录结构，而键里含 tenant_id 与 document_id。"""
    with pytest.raises(ObjectNotFoundError) as info:
        fetch_bytes(_StubStorage(), bucket=BUCKET_MARKER, key=KEY_MARKER)

    _assert_log_only(info.value, bucket=BUCKET_MARKER, object_key=KEY_MARKER, s3_code="NoSuchKey")
    assert "对象不存在" in info.value.message


def test_ensure_bucket_failure_names_the_bucket_only_in_the_log() -> None:
    """建桶没有键可报，因此 `expected` 只有 bucket——这一条同时是「detail 形状随动作变」的
    哨兵：若实现改成固定四个键，这里会得到一个 KeyError 而不是静默少一列。"""
    with pytest.raises(UpstreamError) as info:
        ensure_bucket(_MakeBucketFails(), bucket=BUCKET_MARKER)

    _assert_log_only(info.value, bucket=BUCKET_MARKER)


# --- raw_store / ir_store：把网关的坐标换成了自家的坐标 ----------------------------


def _raw_location(**overrides: Any) -> RawLocation:
    base: dict[str, Any] = {
        "bucket": BUCKET_MARKER,
        "object_key": KEY_MARKER,
        "sha256": "a" * 64,
        "size_bytes": 10,
    }
    return RawLocation(**{**base, **overrides})


def _ir_location(**overrides: Any) -> IrLocation:
    base: dict[str, Any] = {
        "bucket": BUCKET_MARKER,
        "object_key": KEY_MARKER,
        "sha256": "b" * 64,
        "size_bytes": 10,
    }
    return IrLocation(**{**base, **overrides})


def test_a_missing_raw_object_keeps_the_reason_but_not_the_location() -> None:
    """`load_raw` 把网关的 404 翻成 409（`RawIntegrityError`），翻译时**顺手重建**了一遍文案，
    于是坐标第二次进了 message。两处都得改：只改网关会让这一族漏在外面。"""
    with pytest.raises(RawIntegrityError) as info:
        load_raw(_StubStorage(), _raw_location())

    _assert_log_only(info.value, bucket=BUCKET_MARKER, object_key=KEY_MARKER, sha256="a" * 64)
    assert "原文件对象缺失" in info.value.message


def test_a_raw_length_mismatch_reports_the_numbers_not_the_key() -> None:
    """长度与摘要数值留着（那是「哪一类不符」的依据），键挪进 detail。原文件键含 document_id，
    而这条错误在读取链路上，调用方未必有权读这篇文档。"""
    client = _StubStorage()
    location = _raw_location(size_bytes=99)
    client.objects[(BUCKET_MARKER, KEY_MARKER)] = b"0123456789"

    with pytest.raises(RawIntegrityError) as info:
        load_raw(client, location)

    _assert_log_only(info.value, bucket=BUCKET_MARKER, object_key=KEY_MARKER)
    assert "长度" in info.value.message


def test_a_raw_digest_mismatch_reports_the_fact_not_the_fingerprint() -> None:
    """两条 64 位十六进制摘要留在 message 里，等于把「库里记的指纹」与「实算的指纹」一起发出去
    ——那是内容确认 oracle，比键更值得挪走。"""
    client = _StubStorage()
    location = _raw_location(size_bytes=10, sha256="c" * 64)
    client.objects[(BUCKET_MARKER, KEY_MARKER)] = b"0123456789"

    with pytest.raises(RawIntegrityError) as info:
        load_raw(client, location)

    _assert_log_only(info.value, object_key=KEY_MARKER)
    assert "c" * 64 not in info.value.message
    assert "摘要" in info.value.message


def test_an_empty_raw_payload_still_names_the_rejected_key_in_the_log() -> None:
    with pytest.raises(RawIntegrityError) as info:
        store_raw(_StubStorage(), payload=b"", bucket=BUCKET_MARKER, tenant_id=7, document_id=42)

    assert "原文件字节为空" in info.value.message
    for marker in ("raw/", "key=", "bucket="):
        assert marker not in info.value.message
    assert info.value.detail["object_key"] == "raw/7/42/source"


def test_a_missing_ir_object_keeps_the_location_in_the_log() -> None:
    with pytest.raises(IrIntegrityError) as info:
        load_ir(_StubStorage(), _ir_location())

    _assert_log_only(info.value, bucket=BUCKET_MARKER, object_key=KEY_MARKER, sha256="b" * 64)
    assert "IR 对象缺失" in info.value.message


def test_an_ir_length_mismatch_keeps_the_location_in_the_log() -> None:
    client = _StubStorage()
    client.objects[(BUCKET_MARKER, KEY_MARKER)] = b"0123456789"

    with pytest.raises(IrIntegrityError) as info:
        load_ir(client, _ir_location(size_bytes=99))

    _assert_log_only(info.value, object_key=KEY_MARKER)
    assert "长度" in info.value.message


def test_an_ir_digest_mismatch_keeps_both_fingerprints_in_the_log() -> None:
    client = _StubStorage()
    client.objects[(BUCKET_MARKER, KEY_MARKER)] = b"0123456789"

    with pytest.raises(IrIntegrityError) as info:
        load_ir(client, _ir_location(size_bytes=10, sha256="d" * 64))

    _assert_log_only(info.value, object_key=KEY_MARKER)
    assert "d" * 64 not in info.value.message
    assert "摘要" in info.value.message


def test_an_empty_ir_payload_still_names_the_rejected_key_in_the_log() -> None:
    digest = IrDigest(payload=b"", sha256="0" * 64, size_bytes=0, content_sha256="0" * 64)

    with pytest.raises(IrIntegrityError) as info:
        store_ir(
            _StubStorage(),
            digest=digest,
            bucket=BUCKET_MARKER,
            tenant_id=7,
            document_id=42,
            version_id=9,
        )

    assert "IR 字节为空" in info.value.message
    for marker in ("ir/", "key=", "bucket="):
        assert marker not in info.value.message
    assert info.value.detail["object_key"] == "ir/7/42/9/ir.json"


def test_a_write_side_digest_mismatch_still_names_the_key_in_the_log() -> None:
    """写侧拦「digest 与 payload 不符」是 `IrDigest` 那条注释承诺的：文案要改，但**键必须留**
    在日志侧，否则运维只知道「有一篇 IR 不匹配」而不知道是哪一篇。"""
    digest = IrDigest(payload=b"abc", sha256="e" * 64, size_bytes=3, content_sha256="f" * 64)

    with pytest.raises(IrIntegrityError) as info:
        store_ir(
            _StubStorage(),
            digest=digest,
            bucket=BUCKET_MARKER,
            tenant_id=7,
            document_id=42,
            version_id=9,
        )

    _assert_log_only(info.value, bucket=BUCKET_MARKER, object_key="ir/7/42/9/ir.json")
    assert "e" * 64 not in info.value.message
    assert "摘要" in info.value.message


# --- 正对照：证明上面那些「不含」不是把 detail 一起删空拿到的 -------------------------


def test_a_clean_round_trip_still_carries_no_error() -> None:
    """如果哪天有人把 `_translate` 改坏成「不抛异常」，上面全部断言都会因为压根没进入 except
    而假绿。这条走一次成功路径，钉住「正常时没有 AppError，探针键也确实写进了桶」。"""
    client = _StubStorage()
    put_bytes(client, bucket=BUCKET_MARKER, key=KEY_MARKER, payload=b"x")

    assert fetch_bytes(client, bucket=BUCKET_MARKER, key=KEY_MARKER) == b"x"
    assert client.objects[(BUCKET_MARKER, KEY_MARKER)] == b"x"


def test_the_probe_markers_are_ugly_enough_to_be_caught() -> None:
    """自校验：探针串确实会出现在「未修」的文案形状里。少了这条，上面那些断言可能只是在断
    一个永远为真的空集（比如某天有人把 marker 改成了 `""`）。"""
    leaked = UpstreamError(f"写入对象失败 bucket={BUCKET_MARKER} key={KEY_MARKER}")

    assert any(marker in leaked.message for marker in _COORDINATE_MARKERS)
