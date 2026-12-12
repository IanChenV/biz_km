"""入库写路径的错误类型。

沿用 `services/parsing/errors.py` 的分界：**数据边界事实**用 `AppError` 子类（有确定的
code 与 http_status，P6 的端点直接映射），**形状错误**用 `ValueError`（那是我们代码的 bug，
不该伪装成 4xx）。两类混用的代价是排查方向错——把「运维传错了预算」说成 500，
或把「列宽常量对不上」说成用户的文件有问题。

本层的四条**不在**永久失败族里对齐，而是按成因分两半，这正是「判据不能挂在 http_status 上」的
现场证据：`ChunkWriteStateError` / `VectorWriteStateError` 是 409 却**可重试**（两侧读到不一致，
往往是并发结算还没提交完，退避后重跑是解法）；`ChunkUnstorableError` / `ChunkNotIndexableError`
是 422/409 却**永久**（计划由 IR + 配置快照确定性算出，同一行重跑必然撞同一道红线）。
"""

from __future__ import annotations

from ...core.errors import AppError, PermanentFailureError

__all__ = [
    "ChunkNotIndexableError",
    "ChunkUnstorableError",
    "ChunkWriteStateError",
    "VectorWriteStateError",
]


class ChunkUnstorableError(PermanentFailureError):
    """有分块草案装不进 `Chunk.text` 的列容量红线，整个计划被拒收。HTTP 422。

    拒整版而不是摘掉那一块，是本轮的裁决：`ChunkPlan` 要求 ordinal 从 0 稠密
    （`chunking/draft.py:250-254`），摘一块就破坏稠密性、且节点覆盖不再完整，
    而计划本身没有「安全摘除一块」的操作。分块层只留痕（`ChunkNote`），
    真正的处置（拆块、判失败、还是放行）要等 P3-2b 有 worker 与后台展示时再定。
    """

    http_status = 422
    code = "chunk_unstorable"


class ChunkWriteStateError(AppError):
    """库里的现状与写路径的前提对不上。HTTP 409。

    三种触发都是「两侧不一致，该修的是调用方」而不是「你的请求写错了」：
    版本行不存在、版本不属于这个租户/文档、已有行的 ordinal 不稠密。
    与 `storage/ir_store.py:IrIntegrityError` 同族——走到这一步说明 MySQL 自己矛盾了。
    """

    http_status = 409
    code = "chunk_write_state"


class VectorWriteStateError(AppError):
    """向量这一侧的前提与库/索引的现状对不上。HTTP 409。

    与 `ChunkWriteStateError` 分开而不是复用 code：两者的**处置**不同。前者是「重切没跑成」，
    修的是分块作业；后者常见形态是「`document_acl` 还没物化」「索引已放行但 MySQL 没就绪」，
    修的是授权作业或结算事务。混成一个 code，告警就分不清该叫谁。

    409 而不是 422：走到这里说明请求本身没有明显问题，是两侧读出来的事实互相矛盾。
    """

    http_status = 409
    code = "vector_write_state"


class ChunkNotIndexableError(PermanentFailureError):
    """已落库的分块正文超过索引那一侧的列宽，整版拒收。HTTP 409。

    与 `ChunkUnstorableError`（422，草案装不进 `chunk.text` 的列）是**两道不同的门**：
    `CHUNK_TEXT_MAX_STORE_BYTES`(65535) 是 MySQL 的红线，`TEXT_MAX_LENGTH`(16384) 是索引的
    舒适区，前者宽后者窄，所以一块合法落库的正文完全可能进不了索引。422 说的是「这个计划
    本身不合法」，这里说的是「库里有一行，索引接不住」——该修哪一侧要由运维裁决
    （拆块、放行不嵌、还是把正文截进引用范围），本层不替它决定。

    必须在算向量**之前**判：否则一块 17KB 的正文先烧完整版的 embedding，再在写索引时被
    `prepared_row` 拒掉，那是最贵的一种失败。
    """

    http_status = 409
    code = "chunk_not_indexable"
