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
   `Settings.mysql_sync_dsn` 已存在（`migrations/env.py` 里 `set_main_option` 那一处在用），
   `pymilvus.MilvusClient` 本身也是同步客户端（`vectorstore/client.py`）。P6 第一轮起 Web
   侧**也是**这一条通路（`core/db_sync.py`，异步那套已删），全仓只剩一条 Session 装配。
   **翻案条件**：装上 `aiosqlite` 且服务层签名改异步——**两处一起动**才翻，只动一处会得到「异步引擎 +
   同步服务层」这种两边都不成立的形状，见 `core/db_sync.py` docstring 第 1 条。
2. **事务边界属于调用方。** 本层只 `flush` 不 `commit`：worker 要把「写块」与
   「记 job 进度」放进同一个 unit of work。在这一层 commit 会让上层的失败恢复无从下手。

P3-2 第一轮到此为止：`write_chunks` **不调 embedding、不碰 Milvus**，也不写
`DocumentVersion.status` / `indexed_at`——写完只是「块落住了」，说 READY 是假声明。
`ChunkWriteResult.inserted_ordinals` / `reused_ordinals` 分开记，第一轮就说过它们的去处：
向量那一轮不必回头改这里的签名。**但要说清它们不再是判定依据**——`vectorize.py` 判「向量
可复用」读的是**索引里的现状**（`IndexedRow.embedding_model` + `text_sha256`），不是
`chunk.embedding_model`：`_refresh_kept` 对复用行也重写那一列，它记的是「该用哪个模型」，
不是「索引里那批向量是谁算的」。换模型时只有索引那一侧说真话。

第二轮（`vectorize.py`）接着走完 `chunk.text → Embedding → 索引 → READY`。两个模块共用
本层的两条边界：同步 `Session`、只 flush 不 commit。

ACL 物化轮加了第三个模块 `acl_sync.py`，它**刻意不收 `Session`**——上面那句「本层的第一参数
就是 Session」对它不成立，别当疏漏补齐。它需要的 MySQL 事实全部已在 `Materialization` 里，
而多开一条读会让权限同步在事务上多一个悬置状态（跑一半失败时调用方要回滚的是 ACL 作业
那一侧，不是这里）。它在作业链上读的库事实由 `vectorize.py` 自己取。

P5 评测轮加了第四个模块 `inventory.py`：一份**只读**的分块清单（`chunk_id / version_id /
ordinal / is_active`），给索引与真相源的对账当 MySQL 半边。它与 `vectorize.py` 的取数刻意
不合并——那边按 version 取、要正文摘要、要求版本行存在，是写入协议的一环；这边按 document 取、
不过滤 `is_active`（那列正是被核对的对象），是一次跨版本的一致性扫描。合并会让「重嵌一版」
与「核对整篇」共用一份谓词，而两者对版本范围与可见性的要求恰好相反。
"""

from __future__ import annotations

from .acl_sync import AclSyncOutcome, AclSyncResult, sync_document_principals
from .chunks import ChunkWriteResult, write_chunks
from .errors import (
    ChunkNothingToIndexError,
    ChunkNotIndexableError,
    ChunkUnstorableError,
    ChunkWriteStateError,
    VectorWriteStateError,
)
from .inventory import ChunkTruth, read_document_chunk_truth
from .target import EMBEDDING_MODEL_MAX_LENGTH, ChunkWriteTarget, VectorWriteTarget
from .vectorize import (
    ChunkSource,
    VectorSyncPlan,
    VectorWriteResult,
    plan_vector_sync,
    vectorize_version,
)

__all__ = [
    "EMBEDDING_MODEL_MAX_LENGTH",
    "AclSyncOutcome",
    "AclSyncResult",
    "ChunkNotIndexableError",
    "ChunkNothingToIndexError",
    "ChunkSource",
    "ChunkTruth",
    "ChunkUnstorableError",
    "ChunkWriteResult",
    "ChunkWriteStateError",
    "ChunkWriteTarget",
    "VectorSyncPlan",
    "VectorWriteResult",
    "VectorWriteStateError",
    "VectorWriteTarget",
    "plan_vector_sync",
    "read_document_chunk_truth",
    "sync_document_principals",
    "vectorize_version",
    "write_chunks",
]
