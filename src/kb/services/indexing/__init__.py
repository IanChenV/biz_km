"""入库层：把分块产物写进 MySQL，并把向量该算哪几行说清楚。

这一层与 `services/chunking` 的分界是**刻意的不对称**：分块层是纯函数（只吃
`ParsedDocument`、只吐 `ChunkDraft`，签名里没有 ORM 类型与 Session），而这里的第一参数
就是 `Session`，并且 import `kb.db.models`。理由是分层的目的——「改切块口径不必碰数据库、
也不必碰配置」只在分块那一侧成立才有价值；一旦要落库，身份列（租户、文档、版本）
与事务边界必须由一个承认它们是事实的地方持有，否则每个调用点各自拼 `Chunk(...)`，
列宽与两遍协议的口径就会分叉。所以本层的契约是：**分块决定内容，这里决定身份与顺序。**

两个决定要留在这里，别当成疏漏「顺手改掉」：

1. **同步 `Session`，不是 `AsyncSession`。** 三条事实合起来是当前唯一可证的做法：
   `aiosqlite` 未安装（`uv.lock` 零命中），异步 DB 代码在现有 `tests/conftest.py` 的
   `db_session` fixture 上一行都跑不了；入库天然是独立 worker 进程，异步对它没有收益；
   `Settings.mysql_sync_dsn` 已存在（`migrations/env.py:24` 在用），`pymilvus.MilvusClient`
   本身也是同步客户端（`vectorstore/client.py`）。Web 侧继续用 `core/db.py` 的异步引擎，
   互不牵动。**翻案条件**：装上 `aiosqlite` 且 worker 改异步时才重评这一条。
2. **事务边界属于调用方。** 本层只 `flush` 不 `commit`：worker 要把「写块」与
   「记 job 进度」放进同一个 unit of work。在这一层 commit 会让上层的失败恢复无从下手。

本轮（P3-2 第一轮）到此为止：**不调 embedding、不碰 Milvus**。
`ChunkWriteResult.inserted_ordinals` 就是下一轮「要 embed 哪几行」，
`reused_ordinals` 是「向量可留」——这两列分开，是为了让 embedding 那一轮不需要回头改这里的签名。
`DocumentVersion.status` 与 `indexed_at` 同样不碰：本轮写完只是「块落住了」，
说 READY 是假声明。
"""

from __future__ import annotations

from .chunks import ChunkWriteResult, write_chunks
from .errors import ChunkUnstorableError, ChunkWriteStateError
from .target import EMBEDDING_MODEL_MAX_LENGTH, ChunkWriteTarget

__all__ = [
    "EMBEDDING_MODEL_MAX_LENGTH",
    "ChunkUnstorableError",
    "ChunkWriteResult",
    "ChunkWriteStateError",
    "ChunkWriteTarget",
    "write_chunks",
]
