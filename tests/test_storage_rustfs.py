"""RustFS 真容器复核（默认 skip）。

    RUN_INTEGRATION=1 uv run pytest tests/test_storage_rustfs.py -q

配置走 `Settings` → `ObjectStoreConfig.from_settings`，也就是**生产同一条配置路径**：
这样这一层顺带证明了「`.env` 里的 s3_* 形状能通过本模块的校验」，而不是测试自己拼一套。

为什么必须有这一层：`test_storage_s3.py` 的替身只验调用形状，它证不了 SigV4 能不能与
RustFS 1.0.7 互通、覆盖写是不是真覆盖、删不存在的 key 报不报错。这三件事在生产里都以
「偶发丢失 / 陈旧副本」的形态出现，而在桩件里永远绿（见 CLAUDE.md「验证结论要分层」）。

`raw_store` 的四条操作（建键 / 存 / 读 / 删）也在这一层真跑一遍，替身级用例在
`test_storage_raw_store.py`。这里只补**只有服务端能回答**的那几件：对象头里的 content-type
实际是什么、桶有没有开版本控制（它决定「重传覆盖」与「删除即消失」是否成立）、以及缺 key 时
服务端回的码是不是我们 `_MISSING_OBJECT_CODES` 里那个 `NoSuchKey`（回别的码就等于把一次
「行在对象不在」路由成可重试的上游故障）。

凭据只来自环境变量 / `.env`，本文件里没有任何默认密钥，断言也不回显凭据。
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterator
from io import BytesIO
from typing import Any

import pytest
from minio.error import S3Error

from kb.core.config import Settings
from kb.core.errors import UpstreamError
from kb.services.parsing import digest_document, normalized_text
from kb.services.parsing.encoding import DecodedText
from kb.services.parsing.markdown import parse_markdown
from kb.services.storage.config import ObjectStoreConfig
from kb.services.storage.ir_store import IrIntegrityError, IrLocation, load_ir, store_ir
from kb.services.storage.raw_store import (
    RawIntegrityError,
    build_raw_object_key,
    delete_raw,
    load_raw,
    store_raw,
)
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

#: 与 SOURCE **逐字节等长**的另一版：两处替换各换四个字（UTF-8 下各 12 字节），markdown 结构一字
#: 不动。等长是刻意的——`load_ir` 先比长度再比摘要，长度若不同就永远走不到摘要那一问，而 PARSE 重放
#: 恰好就是「长度可能相同、内容一定不同」那一族（改几个字的重新导入）。
SOURCE_ALT = SOURCE.replace("国内出差", "国外出差").replace("未经审批", "无需审批")

#: 固定 id：重跑覆盖同一对象，不会在桶里堆测试垃圾
IDS = {"tenant_id": 900_001, "document_id": 900_002, "version_id": 900_003}

#: 原件键按文档建（`raw_store` 口径 1），所以这里没有版本段可传
RAW_KEY = build_raw_object_key(tenant_id=IDS["tenant_id"], document_id=IDS["document_id"])

#: 原件的真实形状：不是文本。含 NUL、非 UTF-8 高位字节与 zip 魔数，约 256KiB。
#: 拿一段中文当样本会漏掉两类只有二进制才暴露的错——服务端按 content-type 转码，
#: 以及 SDK 在长度与实发字节不一致时的静默截断。
RAW_SAMPLE = bytes(range(256)) * 1024 + b"\x00PK\x03\x04"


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
    for key in (*_PROBE_KEYS, build_ir_object_key(**IDS), RAW_KEY):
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


def test_ir_replay_overwrites_and_a_stale_location_fails_loud(client: Any) -> None:
    """PARSE 重放（同 tenant/document/version 再写一次 IR）在真桶上的三件后果。

    替身级那一份只证了「`build_ir_object_key` 是纯函数」，而纯函数不等于服务端真覆盖——
    `docs/progress/p6-round2.md:225` 在册的正是这一格。三件各挡一种坏法：

    1. **键不变、只有一个对象**：若桶开了版本控制或网关「同名另存」，重放会留下两份而
       `ir_object_key` 只指一份，重建索引时读到陈旧那份且不报错。列举 + `version_id is None`
       一起断（同 `test_re_uploading_the_same_document_replaces_the_object` 的口径）。
    2. **`size_bytes` 相同而 `sha256` 不同**：这是「长度闸门让位给摘要闸门」的前置，也是本格与
       上一条删除用例的分工——那里测「对象没了」，这里测「对象换了内容」。
    3. **陈旧坐标必须报错而不是读到新字节**：`load_ir(stale)` 走的是「列里记的指纹与桶里那份
       不符」，报 `IrIntegrityError`（409）且 message 点名**摘要**而不是长度。反过来说，
       `load_ir(fresh)` 正常读出新版内容。若真桶上顺序反了（先读到再校验），症状是「用旧摘要校验
       新字节」那一档永远不出现，而 worker 侧会把它当成功——那才是本文件要防的静默。

    这一格同时是步 U 第 3 格（租约易主后赢家覆盖同一对象）的存储侧半截：库侧的「列里的摘要等于桶里
    那份字节」在 `tests/test_ingest_hop_race_mysql.py` 断，桶侧的「覆盖真发生且旧坐标不可读」在这里
    断。
    """
    config = _config()
    key = build_ir_object_key(**IDS)
    stale = store_ir(client, digest=digest_document(_document()), bucket=config.bucket, **IDS)
    second = parse_markdown(SOURCE_ALT, decoded=DecodedText(SOURCE_ALT, "utf-8", False))
    fresh = store_ir(client, digest=digest_document(second), bucket=config.bucket, **IDS)

    assert fresh.object_key == stale.object_key == key
    assert fresh.size_bytes == stale.size_bytes, (
        "两版 IR 不再等长：本格的长度闸门前提变了，摘要那一问根本没被走到"
    )
    assert fresh.sha256 != stale.sha256
    prefix = f"ir/{IDS['tenant_id']}/"
    listing = list(client.list_objects(config.bucket, prefix=prefix, recursive=True))

    assert [obj.object_name for obj in listing] == [key], (
        f"重放留下了多个对象：{[obj.object_name for obj in listing]}"
    )
    assert client.stat_object(config.bucket, key).version_id is None
    assert normalized_text(load_ir(client, fresh)) == normalized_text(second)

    with pytest.raises(IrIntegrityError) as raised:
        load_ir(client, stale)
    assert "摘要" in str(raised.value), f"报的是长度那一档：等长前提没落住：{raised.value}"
    assert raised.value.http_status == 409
    assert raised.value.code == "ir_integrity_error"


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


# ---------------------------------------------------------------- 原件（raw_store 四条操作）


def test_raw_bytes_round_trip_through_the_real_server(client: Any) -> None:
    """store + load 在真服务端把一份**二进制原件**走一遍。

    桩件证不了的两件事在这里才成立：SigV4 真打通过（替身没有签名这一层），以及 `put_bytes`
    写的 `length` 与实发字节一致。后者是刻意的断法——长度写错时 SDK 的表现是「静默截断或卡住」
    （见 `s3.py`），而截断后的字节照样能算出一个 sha256，只是与我们记的那个不同，于是
    「列 `file_sha256` 可信」这句话在截断发生时就是假的。所以断**回读逐字相等**，
    再拿服务端的 `content-length` 做第三方核对。
    """
    config = _config()

    location = store_raw(
        client,
        payload=RAW_SAMPLE,
        bucket=config.bucket,
        tenant_id=IDS["tenant_id"],
        document_id=IDS["document_id"],
    )
    stat = client.stat_object(config.bucket, location.object_key)

    assert load_raw(client, location) == RAW_SAMPLE
    assert location.sha256 == hashlib.sha256(RAW_SAMPLE).hexdigest()
    assert stat.size == location.size_bytes == len(RAW_SAMPLE)


def test_the_object_header_is_ours_not_a_client_claimed_mime(client: Any) -> None:
    """口径 2（mime 不进对象头）的实证。

    桩件记下的是**我们传给 SDK 的 kwargs**，只有服务端能说「SDK 真发出去了、网关真照原样回」。
    断字面值而不是断「不等于某个客户端报上来的类型」：如果 RustFS 或 SDK 把它换成别的写法
    （S3 对未声明类型的常见值是 `binary/octet-stream`），这条会红，那正是要人看一眼的时刻——
    预签名下载那天，浏览器拿到的就是这一个头。
    """
    config = _config()

    store_raw(
        client,
        payload=RAW_SAMPLE,
        bucket=config.bucket,
        tenant_id=IDS["tenant_id"],
        document_id=IDS["document_id"],
    )
    stat = client.stat_object(config.bucket, RAW_KEY)

    assert stat.content_type == "application/octet-stream"


def test_re_uploading_the_same_document_replaces_the_object(client: Any) -> None:
    """按文档建键的全部理由是「重传覆盖」，而这只有在真桶上才验得出来。

    桩件里那是一次 dict 赋值；真服务端可能是「另存一个版本、把当前指针挪过去」。那个形状
    坏得很难看：`load_raw` 读到陈旧那份，`document.file_sha256` 记的是新的，两侧对不上，
    而它**只在重传之后**出现——第一轮跑测永远看不见。所以列举 + 回读内容 + 版本号三样一起断。

    `version_id is None` 不只是读数，它还是下面那条删除用例的前置：桶上真开着版本控制时，
    删除只是写一个 delete marker，「对象真没了」那句话就不成立了。
    """
    config = _config()

    store_raw(
        client,
        payload=RAW_SAMPLE,
        bucket=config.bucket,
        tenant_id=IDS["tenant_id"],
        document_id=IDS["document_id"],
    )
    updated = RAW_SAMPLE + b"\x00re-take"
    location = store_raw(
        client,
        payload=updated,
        bucket=config.bucket,
        tenant_id=IDS["tenant_id"],
        document_id=IDS["document_id"],
    )
    # 前缀限定到本租户：桶里若留着别人（或上一次中断的运行）的对象，全局列举就会假失败
    prefix = f"raw/{IDS['tenant_id']}/"
    # `recursive=True` 是实测逼出来的：默认（非递归）那一档在本机回的是 common prefix
    # `raw/900001/900002/`（一条 size 0 的伪条目）而不是对象本身。将来写孤儿清理任务的人若照抄
    # 默认档，会拿着一个从来不是对象键的「键」去删，而删除幂等——报表全绿、孤儿一个没少。
    listing = list(client.list_objects(config.bucket, prefix=prefix, recursive=True))

    assert [obj.object_name for obj in listing] == [RAW_KEY]
    assert load_raw(client, location) == updated
    assert client.stat_object(config.bucket, RAW_KEY).version_id is None


def test_a_deleted_object_is_unreadable_and_reads_back_as_an_integrity_error(client: Any) -> None:
    """delete + load 的联合形状，也是「409 而不是 404」这个映射唯一的实证。

    分两个方向断：① 存储侧真没有——`stat_object` 报的码必须是 `NoSuchKey`，因为它同时排除了
    delete marker 那种「删除成功但仍能读到旧版」的形状；② `load_raw` 把同一个缺 key 翻成
    `RawIntegrityError`（409）。第 ② 点替身证不了：桩件抛的是我们自己造的 `S3Error`，
    它证明不了真服务端缺 key 时回的就是 `s3._MISSING_OBJECT_CODES` 里那个码。若回的是别的码，
    一次真实的「行在、对象不在」会落进 `UpstreamError` 被重试逻辑吞掉，永远修不好。
    """
    config = _config()
    location = store_raw(
        client,
        payload=RAW_SAMPLE,
        bucket=config.bucket,
        tenant_id=IDS["tenant_id"],
        document_id=IDS["document_id"],
    )

    delete_raw(client, bucket=config.bucket, object_key=RAW_KEY)

    with pytest.raises(S3Error) as missing:
        client.stat_object(config.bucket, RAW_KEY)
    assert missing.value.code == "NoSuchKey"

    with pytest.raises(RawIntegrityError) as raised:
        load_raw(client, location)
    assert raised.value.http_status == 409
    assert raised.value.code == "raw_integrity_error"

    # 幂等删除（已实测的形状）再走一遍：补偿路径可能被重放，第二次报错会让受理失败盖住真因
    delete_raw(client, bucket=config.bucket, object_key=RAW_KEY)
