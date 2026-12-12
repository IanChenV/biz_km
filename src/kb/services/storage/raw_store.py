"""原始字节的落盘与回读：`Document.object_key / file_sha256` 的唯一生产者 / 消费者。

`ir_store` 管「解析产物」，这一层管「用户上传的那份原文件」。它在链路里的位置是第一跳之前——
**原文件是唯一的可重入点**：解析器换版、IR 结构变更、分块口径调整，全都要能从这坨字节重跑。
只存 IR 不存原文件的系统是「解析器一旦升级就无法证明旧 IR 是对的」的系统。因此这里的四条
口径与 `ir_store` **刻意不同**，每条都有理由：

1. **键按文档、不按版本**：`raw/{tenant}/{document}/source`。`Document.object_key` 是一列，
   而 `document_version` 侧没有任何原始文件列（`ir_*` 四列在那里，原文件坐标不在）。按版本建键
   会让每次重传留下一个**没有任何行指向的对象**——没有列能记它，也就没有代码会删它，只有
   存储成本会一直涨。按文档建键则「一行一个对象」，重传覆盖，与 `build_ir_object_key` 的
   「同一组 id 永远得到同一个键」是同一条性质。
2. **`content_type` 恒 `application/octet-stream`**（`put_bytes` 的默认值，此处不传）。原文件的
   mime 住在 `Document.mime_type`，而那一列自 P6 第二轮起是**探测结论**
   （`services/ingest/intake.py` 取 `parsing.registry.FORMAT_MIMES[probe.format]`，
   不是客户端报上来的那串）——但**这不改变对象头的取法**：这一层不收 `mime_type` 参数，
   因为它一旦收，就会有两个产地（受理写的列 vs 落盘时传的头）在换格式、重灌、后台手工改列
   这些路径上分叉，而分叉是静默的。让头恒为八位组流，「这份字节是什么类型」在系统里就只有
   `Document.mime_type` 一个答案；将来做预签名下载时，Content-Type 由读侧从那一列现取现给，
   上传方无法决定浏览器以什么类型渲染这坨字节。
   `tests/test_storage_rustfs.py::test_the_object_header_is_ours_not_a_client_claimed_mime`
   在真容器上钉的是「头确实是 `application/octet-stream`」这一半（0 字节对象能完整往返是
   `test_zero_byte_object_and_user_metadata_round_trip` 那条，别混着引）。
3. **这一层不管大小上限**。`upload_max_bytes` 是 HTTP 边界的判断（413），不是存储层的判断；
   存储层拦不住一个大对象，也不该装作拦得住。
4. **对象在、行不在（或反之）是两个方向的漏**，各自有唯一的修法：回滚漏下的孤儿由
   `delete_raw` 补偿（调用点在受理事务的 except 分支），行指向缺失对象由 `load_raw` 报 409。
   两个方向都不静默，因为静默的一侧分别是「只有成本」和「文档再也打不开」。

错误分类与 `ir_store` 同族而**不复用同一个类**：`load_raw` 把「对象不存在」报成
`RawIntegrityError`（409）——走到这里意味着 `document` 行已经记着位置，「存储说没有」是两侧
不一致，404 会让用户以为文档被删了。不复用 `IrIntegrityError` 是因为两者的修复动作不同
（缺 IR 重解析、缺原文件要重传），一个错误码指向两个动作等于哪个都不指向。
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from kb.core.errors import AppError

from .s3 import (
    ObjectNotFoundError,
    ObjectStorage,
    delete_bytes,
    fetch_bytes,
    object_coords,
    put_bytes,
)

__all__ = [
    "RAW_OBJECT_KEY_MAX_LENGTH",
    "RAW_OBJECT_SUFFIX",
    "RAW_SHA256_HEX_LENGTH",
    "RawIntegrityError",
    "RawLocation",
    "build_raw_object_key",
    "delete_raw",
    "load_raw",
    "store_raw",
]

#: 对齐 `db/models/content.py:185` 的 `document.object_key`（`OBJECT_KEY_MAX_LENGTH`）
RAW_OBJECT_KEY_MAX_LENGTH = 1024
#: 对齐 `db/models/content.py:186` 的 `document.file_sha256`（`SHA256_HEX_MAX_LENGTH`）
RAW_SHA256_HEX_LENGTH = 64

#: 键前缀与固定后缀。`source` 不是文件类型，是「这是原件」的人读标记——原文件的类型由
#: `Document.mime_type` 与解析层的探测说了算，键里不重复表达
_RAW_KEY_PREFIX = "raw"
RAW_OBJECT_SUFFIX = "/source"

_SHA256_HEX_RE = re.compile(r"\A[0-9a-f]{64}\Z")


class RawIntegrityError(AppError):
    """原文件字节与库里记录的指纹不符，或对象根本不在。HTTP 409。"""

    http_status = 409
    code = "raw_integrity_error"


@dataclass(frozen=True)
class RawLocation:
    """`document` 里那三列（外加桶名）的快照。

    构造期校验的是**有列可对**的字段：`object_key` / `sha256` / `size_bytes` 各自对应一列，
    超宽在 MySQL strict 下是插入 500，能在这一层拦住就不要留到 INSERT。`bucket` 只判「非空
    字符串」，**不判桶名语法**——那套 S3 规则的唯一持有者是 `ObjectStoreConfig._validate_bucket`
    （装配期就拦），在这里再写一遍就是第二个判据，迟早漂移。
    """

    bucket: str
    object_key: str
    sha256: str
    size_bytes: int

    def __post_init__(self) -> None:
        _require_str("bucket", self.bucket)
        _check_bucket(self.bucket)
        _check_object_key(self.object_key)
        _require_str("sha256", self.sha256)
        if not _SHA256_HEX_RE.match(self.sha256):
            raise ValueError("sha256 必须是 64 位小写十六进制串")
        # 与 `s3.build_ir_object_key` 同一口径：`<= 0` 之外还要挡 bool（`int` 的子类）与非整数。
        # `size_bytes` 是 `load_raw` 的长度闸门，落成 `True` 就是「1 字节」，读回任何真实文件
        # 都会报成摘要不符——一个和原因隔了三层的错
        size = self.size_bytes
        if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
            raise ValueError(f"size_bytes 必须是正整数，收到 {size!r}")


def _require_str(name: str, value: object) -> str:
    """非字符串一律 `ValueError` 并点名是哪个字段（顺带收窄类型）。

    与 `ir_store._require_str` 同一口径，理由也同一条：不判类型时漏出去的是 `TypeError`
    （`len(True)`）或 `AttributeError`，而它们既不带字段名也不是这一层「形状错」的统一形态。
    两处各自持有一份而不是互相 import——`ir_store` 没有从本模块导出的理由，反向依赖更糟。
    """
    if isinstance(value, str):
        return value
    raise ValueError(f"{name} 必须是字符串，收到 {type(value).__name__}")


def _check_bucket(bucket: object) -> None:
    _require_str("bucket", bucket)
    if not bucket:
        raise ValueError("bucket 不能为空")


def _check_object_key(key: object) -> None:
    key = _require_str("object_key", key)
    if not key or key.startswith("/"):
        raise ValueError("object_key 不能为空或以 `/` 开头")
    if ".." in key.split("/"):
        raise ValueError("object_key 不能包含 `..` 段")
    if len(key) > RAW_OBJECT_KEY_MAX_LENGTH:
        raise ValueError(f"object_key 长度超过列宽 {RAW_OBJECT_KEY_MAX_LENGTH}，收到 {len(key)}")


def build_raw_object_key(*, tenant_id: int, document_id: int) -> str:
    """两段整数 id → 对象键。没有第三段，见文件头口径 1。"""
    for name, value in (("tenant_id", tenant_id), ("document_id", document_id)):
        # 只判 `value <= 0` 拦不住三种「过得了比较却仍是错」的形态，且各自坏在不同地方：
        # `True` 是 int 的子类，拼出 `/1/` 去和真租户 1 抢同一个对象；`1.5` 拼出库里不存在的
        # id 段；`1.0` 会让同一文档落出两个键——按文档建键的全部理由就是「重传覆盖」，
        # 而浮点 id 恰好把它变成「重传留一份孤儿」。类型在这里收窄，不留给 f-string 去格式化。
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ValueError(f"对象键的分段 id 必须是正整数，{name}={value!r}")
    return f"{_RAW_KEY_PREFIX}/{tenant_id}/{document_id}{RAW_OBJECT_SUFFIX}"


def store_raw(
    client: ObjectStorage,
    *,
    payload: bytes,
    bucket: str,
    tenant_id: int,
    document_id: int,
) -> RawLocation:
    """把原文件字节写进对象存储，返回可直接写进 `document` 三列的位置。

    签名里**没有** `file_name` / `mime_type` 的位置（口径见文件头第 1、2 条），也没有
    `version_id`；`tests/test_storage_raw_store.py` 按参数名集合钉住这一点，要加参数得先改那条。

    调用点要注意事务次序：本函数需要 `document_id`，所以 `document` 行得先 flush 才拿得到 id，
    而 flush 之后写对象成功、事务回滚，就会留下一个「对象在、行不在」的孤儿。那是**存储成本**
    而不是数据损坏，补偿是 `delete_raw`；反方向（行在、对象不在）由 `load_raw` 报 409。
    """
    key = build_raw_object_key(tenant_id=tenant_id, document_id=document_id)
    _require_bytes("payload", payload)
    _check_bucket(bucket)
    if not payload:
        # 空原文件不是一次合法上传。`test_storage_rustfs.py` 已实测 0 字节对象在 RustFS 上能
        # 完整往返，所以拦它**不是**「写不进去」，而是不给下游留一个解释不了的形态：回读那侧
        # `size_bytes > 0` 的闸门（`RawLocation` 构造期）会让空对象永远读不成
        raise RawIntegrityError("原文件字节为空，拒绝落盘", detail=object_coords(bucket, key))

    # 摘要自己算：RustFS 的 etag 实测是 MD5（长 32），拿它当 sha256 等于没有校验
    digest = hashlib.sha256(payload)
    put_bytes(client, bucket=bucket, key=key, payload=payload)
    return RawLocation(
        bucket=bucket, object_key=key, sha256=digest.hexdigest(), size_bytes=len(payload)
    )


def _require_bytes(name: str, value: object) -> bytes:
    """字节闸门收 `bytes` 而**不收** `bytearray` / `memoryview`。

    可变缓冲传进来意味着「写进存储的字节在写完之后还可能被调用方改」——那会让刚算出的 sha256
    与对象里的内容脱钩，而这一层的全部立意就是让那一列可信。
    """
    if isinstance(value, bytes):
        return value
    raise ValueError(f"{name} 必须是 bytes，收到 {type(value).__name__}")


def load_raw(client: ObjectStorage, location: RawLocation) -> bytes:
    """按位置取回原文件字节。校验不过一律 `RawIntegrityError`，不降级返回。

    顺序是「长度 → 摘要」，且不做反序列化——这层交出去的就是字节，格式判断属于解析层
    （`parsing.registry` 的探测）。反过来把探测搬到这里，就会有两个地方决定「这份文件是什么」。
    """
    coords = object_coords(location.bucket, location.object_key)
    try:
        raw = fetch_bytes(client, bucket=location.bucket, key=location.object_key)
    except ObjectNotFoundError as exc:
        # `document` 行记着 key 而存储说没有：修复动作是「重传」，不是「文档被删」
        raise RawIntegrityError(
            "原文件对象缺失",
            detail={**coords, "sha256": location.sha256},
        ) from exc

    if len(raw) != location.size_bytes:
        # 数值留着（那是「哪一类不符」的依据，且不含寻址信息），键挪进 detail：
        # message 会原样进响应体，而这里的调用方未必有权读这篇文档
        raise RawIntegrityError(
            f"原文件长度不符：记为 {location.size_bytes} 字节，读到 {len(raw)} 字节",
            detail=coords,
        )
    actual = hashlib.sha256(raw).hexdigest()
    if actual != location.sha256:
        raise RawIntegrityError(
            "原文件摘要不符",
            detail={
                **coords,
                "recorded_sha256": location.sha256,
                "actual_sha256": actual,
            },
        )
    return raw


def delete_raw(client: ObjectStorage, *, bucket: str, object_key: str) -> None:
    """按位置删对象。幂等，且**不返回布尔**。

    两个反直觉的口径都来自 RustFS 的实测（`test_storage_rustfs.py`）：删一个不存在的 key 不
    报错，所以「删除成功」证明不了对象曾经存在——返回 `True` 会被读成「清掉了一份」而实际什么都没
    发生。因此这里只保证两件事：请求发出去了，以及键的形状是真的。

    入参不做「对象是否存在」的前置读：那会把一次删除变成两次请求，而竞态照样存在（别人在两次
    之间删掉它）。要确认删干净了应该再读一次，那是调用点的对账，不是这一层的返回值。

    形状校验在这里**必须**做（与 `put_bytes` 不同）：放行一个拼错的键得到的是一次
    `204`——`remove_object` 对不存在的 key 不报错，于是「清理任务全部成功」而孤儿对象一个没少。
    """
    _check_bucket(bucket)
    _check_object_key(object_key)
    delete_bytes(client, bucket=bucket, key=object_key)
