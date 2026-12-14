"""文档主档的服务层：读（详情 + 列表）与软删。

为什么不塞进 `services/ingest`：那一包管的是「一份文件凭什么进入这条链、现在走到哪一档」——
链路语义；本包读的是 **MySQL 主档本身**（目录语义）。「碰 document 表就进 ingest」会把那包
变成杂物间，连带 `.claude/rules/ingest.md` 的 `paths:` 命中错到不该命中的文件上。
`progress.py` 住在 `services/ingest` 是因为它读 `ingest_job`——那是链路账目，不是主档。

2026-12-14 步 AC 起本包两个模块：`reads.py`（详情 + 列表）与 `removal.py`（软删落墓碑 + 调
`workers/settle.discard_pending` 冻住本篇仍 pending 的作业）。`Session` 与 ORM 模型允许出现在
服务层，与 `chunking` / `parsing` / `evaluation` 三个纯函数层的门禁相反。

**本包一个提交点都没有**——写侧的提交点仍然只有 `core/db_sync.get_session` 与
`workers/runner.run_once` 两处，`removal.py` 虽然写库也只 flush（HTTP 事务由 `get_session`
收尾）。这件事由 `tests/test_app.py::_COMMIT_QUOTA` 按**数量**钉：新模块不在配额表里 ⇒ 默认 0，
加一处提交就红。别「因为这是个写端点」就往表里加键，那是重新裁决事务边界。

出口面与模块面是分开的两件事：`reads.py.__all__` 收了 `is_plausible_id` 与
`document_not_found`（同包内 `removal.py` 要共用，私有命名挡不住第二份），本包的 `__all__`
**只出四个入口与三个值对象**——判据与话术是包内共享件，不是对外能力面。
"""

from __future__ import annotations

from .reads import (
    DocumentDetail,
    DocumentListItem,
    DocumentPage,
    list_documents,
    read_document_detail,
)
from .removal import DocumentRemoval, soft_delete_document

__all__ = [
    "DocumentDetail",
    "DocumentListItem",
    "DocumentPage",
    "DocumentRemoval",
    "list_documents",
    "read_document_detail",
    "soft_delete_document",
]
