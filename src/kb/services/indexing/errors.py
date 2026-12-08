"""入库写路径的错误类型。

沿用 `services/parsing/errors.py` 的分界：**数据边界事实**用 `AppError` 子类（有确定的
code 与 http_status，P6 的端点直接映射），**形状错误**用 `ValueError`（那是我们代码的 bug，
不该伪装成 4xx）。两类混用的代价是排查方向错——把「运维传错了预算」说成 500，
或把「列宽常量对不上」说成用户的文件有问题。
"""

from __future__ import annotations

from ...core.errors import AppError

__all__ = ["ChunkUnstorableError", "ChunkWriteStateError"]


class ChunkUnstorableError(AppError):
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
