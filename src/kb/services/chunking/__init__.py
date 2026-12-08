"""分块层：结构化 IR → 检索块草案（`ChunkDraft`）。

这一层是纯函数：只吃 `parsing.ParsedDocument`，只吐 `ChunkPlan`。不 import SQLAlchemy 的
ORM、不 import Milvus、运行时不 import `Settings`——所以 `serialize.from_json_bytes` 读回的
历史 IR 可以在没有数据库的进程里重切（「改切块口径但不重解析」那条路径靠这一点成立）。
唯一的例外是 `ChunkKind`：它与 IR 的 `node.chunk_kind` 同源，重定义一份映射就是分叉。

四条口径，改任何一条都要抬 `config.CHUNK_RULES_REVISION`：

- **不丢字**：一个节点的正文要么整块进某个草案，要么被切成若干草案后仍可拼回原样。宁可
  发一块超预算的原子单元（一行表格、一段代码），也不截断——截断让那部分内容永久检索不到，
  而报告里不会有任何异常。
- **节点到 kind 只读 `node.chunk_kind`**，`Heading` 的 `chunk_kind is None` 就是它不成块的
  唯一依据；本层不再推一遍映射，也不接受裸字符串 kind。
- **预算按估算 token**（`tokens.ESTIMATOR_VERSION`），块身份 `text_sha256` 按装配后的确切
  文本逐字节算，两者不是同一套单位，不要混用。字节硬闸在装配后统一判，只挂 note。
- **确定性**：同一份 IR + 同一份 config 必须逐字节产出同一个计划。金标准见
  `tests/test_chunking_engine.py`，它跨进程才有效，是哈希序漂移的唯一探测器。

`SectionStack` 与 `chunk_document` 一起导出：前者是「兄弟标题互相污染面包屑」这类静默错的
唯一可单测把手，藏在私有符号后面会让它没法被直接钉。
"""

from __future__ import annotations

from .config import CHUNK_RULES_REVISION, MILVUS_TEXT_SAFE_BYTES, ChunkConfig
from .draft import ChunkDraft, ChunkNote, ChunkNoteCode, ChunkPlan
from .engine import SectionStack, chunk_document
from .tokens import estimate_token_count

__all__ = [
    "CHUNK_RULES_REVISION",
    "MILVUS_TEXT_SAFE_BYTES",
    "ChunkConfig",
    "ChunkDraft",
    "ChunkNote",
    "ChunkNoteCode",
    "ChunkPlan",
    "SectionStack",
    "chunk_document",
    "estimate_token_count",
]
