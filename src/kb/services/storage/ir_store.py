"""IR 的落库与回读：`DocumentVersion.ir_*` 四列的唯一生产者 / 消费者。

这是「MySQL 是唯一真相源，其余皆可重建」那条铁律里**重建**的那一半：解析一次，IR 字节落
对象存储，之后重切块 / 重嵌向量都从 `load_ir` 拿回同一份 IR，不再重跑解析器。因此这里的
两个口径必须钉死：

- **完整性摘要用 `ir_sha256`（`IrDigest.sha256`），不是 `content_sha256`。** 两条摘要口径不同
  且不能互换：`ir_sha256` 含解析器标识，是「这堆字节」的指纹；`content_sha256` 只含规范化
  正文，用来判「向量可复用」。拿后者去校验字节，两份不同解析器产出的同正文会互通过，
  损坏与被替换就一起被放过去了。
- **先校验再反序列化。** 读回半个 IR 交给分块，比直接报错坏得多：它会先静默产出一批缺块的
  `ChunkDraft`，再在最难归因的地方炸。顺序是「长度 → 摘要 → `from_json_bytes`」，且反序列化
  只走 `parsing.from_json_bytes` 这一个入口——否则 IR 的兼容性口径会分叉。

错误分类与 `s3.py` 刻意不同：`load_ir` 把「对象不存在」也报成 `IrIntegrityError`（409）。
因为走到这里意味着 MySQL 已经记录了位置，此时「存储说没有」是**两侧不一致**，不是「资源不
存在」——映射成 404 会让用户以为文档被删了，映射成 409 才指向该修的那一侧。传输失败仍然透传
`UpstreamError`（502）：那是此刻不可用，重试就好，不是数据坏了。
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from kb.core.errors import AppError
from kb.services.parsing import IrDigest, ParsedDocument, from_json_bytes

from .s3 import (
    ObjectNotFoundError,
    ObjectStorage,
    build_ir_object_key,
    fetch_bytes,
    object_coords,
    put_bytes,
)

__all__ = [
    "IR_BUCKET_MAX_LENGTH",
    "IR_OBJECT_KEY_MAX_LENGTH",
    "IrIntegrityError",
    "IrLocation",
    "load_ir",
    "store_ir",
]

#: 对齐 `db/models/content.py:220` 的 `ir_bucket`（该列复用了 `SHA256_HEX_MAX_LENGTH` = 64）
IR_BUCKET_MAX_LENGTH = 64
#: 对齐 `db/models/content.py:221` 的 `ir_object_key`（`OBJECT_KEY_MAX_LENGTH`）
IR_OBJECT_KEY_MAX_LENGTH = 1024

#: 列宽是 String(64)，摘要口径换算法就得同时改模型，所以在此硬钉
_SHA256_HEX_RE = re.compile(r"\A[0-9a-f]{64}\Z")


class IrIntegrityError(AppError):
    """IR 字节与库里记录的指纹不符，或对象根本不在。HTTP 409。"""

    http_status = 409
    code = "ir_integrity_error"


@dataclass(frozen=True)
class IrLocation:
    """`DocumentVersion` 里那四列的快照。

    构造期就校验：列宽越界在 MySQL strict 下是插入 500，能在这一层拦住就不要留到 INSERT。
    """

    bucket: str
    object_key: str
    sha256: str
    size_bytes: int

    def __post_init__(self) -> None:
        _require_str("bucket", self.bucket)
        if not self.bucket or len(self.bucket) > IR_BUCKET_MAX_LENGTH:
            raise ValueError(
                f"bucket 名长度必须在 1-{IR_BUCKET_MAX_LENGTH} 之间，收到 {len(self.bucket)}"
            )
        _check_object_key(self.object_key)
        _require_str("sha256", self.sha256)
        if not _SHA256_HEX_RE.match(self.sha256):
            raise ValueError("sha256 必须是 64 位小写十六进制串")
        # 与 `s3.build_ir_object_key` 同一口径：`<= 0` 之外还要挡 bool（`int` 的子类）与非整数。
        # `size_bytes` 是 `load_ir` 的长度闸门，落成 `True` 就是「1 字节」，读回任何真实 IR 都会
        # 报成摘要不符——一个和原因隔了三层的错
        size = self.size_bytes
        if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
            raise ValueError(f"size_bytes 必须是正整数，收到 {size!r}")


def _require_str(name: str, value: object) -> str:
    """三列字符串的形状闸门：非 str 一律 `ValueError` 并把值带回去（顺带收窄类型）。

    不判类型时漏出去的是 `TypeError`（`len(True)`）或 `AttributeError`（`True.startswith`），
    而同一类错误在 `ChunkDraft.__post_init__` / `ObjectStoreConfig` 那边都是 `ValueError`。
    两侧都走 `core/errors.py` 的兜底 handler（`ValueError` 并没有专门映射，仍是 500），所以差别
    不在 HTTP 码，而在两件事：调用方能不能用一种异常接住「形状不对」，以及消息里有没有字段名
    ——`object of type 'bool' has no len()` 三个字段都能报出来，认不出是哪个。
    """
    if isinstance(value, str):
        return value
    raise ValueError(f"{name} 必须是字符串，收到 {type(value).__name__}")


def _check_object_key(key: object) -> None:
    key = _require_str("object_key", key)
    if not key or key.startswith("/"):
        raise ValueError("object_key 不能为空或以 `/` 开头")
    if ".." in key.split("/"):
        raise ValueError("object_key 不能包含 `..` 段")
    if len(key) > IR_OBJECT_KEY_MAX_LENGTH:
        raise ValueError(f"object_key 长度超过列宽 {IR_OBJECT_KEY_MAX_LENGTH}，收到 {len(key)}")


def store_ir(
    client: ObjectStorage,
    *,
    digest: IrDigest,
    bucket: str,
    tenant_id: int,
    document_id: int,
    version_id: int,
) -> IrLocation:
    """把 IR 字节写进对象存储，返回可直接写进 `DocumentVersion.ir_*` 的四列。

    同一组 id 重跑会覆盖同一个 key（`s3.build_ir_object_key` 是纯函数），所以一次崩溃后的
    重放不会留下「两个对象、库里只记得一个」的悬空态。
    """
    key = build_ir_object_key(tenant_id=tenant_id, document_id=document_id, version_id=version_id)
    payload = digest.payload
    if not payload:
        # 空对象不是「一份合法的空 IR」：写进去之后 load 会以更难解释的形态失败，在此拦住。
        # （`digest.size_bytes == len(payload)` 由 `IrDigest.__post_init__` 保证，不再重查一遍）
        raise IrIntegrityError("IR 字节为空，拒绝落盘", detail=object_coords(bucket, key))
    actual = hashlib.sha256(payload).hexdigest()
    if actual != digest.sha256:
        # 写侧拦住比读侧发现便宜：写进去就等于让 `ir_sha256` 指向一个校验不过的对象。
        # 看着像重复校验（`digest_document` 成对产出 payload 与摘要），但 `IrDigest` 是普通
        # frozen dataclass，它的 `__post_init__` 只查摘要长度与 `size_bytes == len(payload)`，
        # **不查摘要是否等于 payload 的 sha256**。直接构造的 digest（重建索引时拿库里记的
        # sha256 配新读到的字节拼一个，是最顺手的写法）能带着不自洽的字段走到这里
        raise IrIntegrityError(
            "IR 摘要与字节不符，拒绝落盘",
            detail={
                **object_coords(bucket, key),
                "recorded_sha256": digest.sha256,
                "actual_sha256": actual,
            },
        )

    put_bytes(client, bucket=bucket, key=key, payload=payload, content_type="application/json")
    return IrLocation(
        bucket=bucket, object_key=key, sha256=digest.sha256, size_bytes=digest.size_bytes
    )


def load_ir(client: ObjectStorage, location: IrLocation) -> ParsedDocument:
    """按位置取回 IR 并重建 `ParsedDocument`。校验不过一律 `IrIntegrityError`，不降级返回。"""
    coords = object_coords(location.bucket, location.object_key)
    try:
        raw = fetch_bytes(client, bucket=location.bucket, key=location.object_key)
    except ObjectNotFoundError as exc:
        # MySQL 说这个对象在，存储说不在：这是两侧不一致，要让修复动作指向「重解析 + 重写」
        raise IrIntegrityError(
            "IR 对象缺失",
            detail={**coords, "sha256": location.sha256},
        ) from exc

    # 三条不符都只把「哪一类不符」写进 message：`message` 会原样进响应体，而键含
    # tenant/document/version 三个 id，摘要更是内容指纹——那些是日志侧的东西（`object_coords`）
    if len(raw) != location.size_bytes:
        raise IrIntegrityError(
            f"IR 长度不符：记为 {location.size_bytes} 字节，读到 {len(raw)} 字节",
            detail=coords,
        )
    actual = hashlib.sha256(raw).hexdigest()
    if actual != location.sha256:
        raise IrIntegrityError(
            "IR 摘要不符",
            detail={**coords, "recorded_sha256": location.sha256, "actual_sha256": actual},
        )
    return from_json_bytes(raw)
