"""文档主档的服务层：读（详情 + 列表）与后续的软删。

为什么不塞进 `services/ingest`：那一包管的是「一份文件凭什么进入这条链、现在走到哪一档」——
链路语义；本包读的是 **MySQL 主档本身**（目录语义）。「碰 document 表就进 ingest」会把那包
变成杂物间，连带 `.claude/rules/ingest.md` 的 `paths:` 命中错到不该命中的文件上。
`progress.py` 住在 `services/ingest` 是因为它读 `ingest_job`——那是链路账目，不是主档。

今天只有 `reads.py` 一个模块；步 AC 会加 `removal.py`（软删 + 调 `workers/settle.discard_pending`
的排点）。`Session` 与 ORM 模型允许出现在服务层，与 `chunking` / `parsing` / `evaluation`
三个纯函数层的门禁相反。本包只读不提交——写侧的提交点仍然只有 `core/db_sync.get_session`
与 `workers/runner.run_once` 两处（提交点配额表按数量钉，多一处就是重新裁决事务边界）。
"""

from __future__ import annotations

from .reads import (
    DocumentDetail,
    DocumentListItem,
    DocumentPage,
    list_documents,
    read_document_detail,
)

__all__ = [
    "DocumentDetail",
    "DocumentListItem",
    "DocumentPage",
    "list_documents",
    "read_document_detail",
]
