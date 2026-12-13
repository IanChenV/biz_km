"""请求体/表单里跨端点复用的参数形状。

只有一个东西，而它必须只有一处：**「一个 JSON 布尔顶替一个库 id」这条通路在两个读端点上
是同一条**（`POST /v1/search` 与 `POST /v1/chat/stream` 都收 `kb_ids`）。判据写两遍，
早晚会有一遍在被改到的那一次没跟上，而表现是「某个端点忽然又开始接受 `true`」——
服务层专门挡布尔的那道闸（`services/retrieval/ask.py:_positive_ids`）拿到的是已经是 `1` 的 int，
连日志都不会多一行。

顶层参数标 `Body` / `Form`、列表**元素**标 `Field`，不是笔误（这条在 search 落地时踩过）：
FastAPI 对顶层标量的 `Field` 会推断成 query 参数，于是同一个请求体字段在两个位置都能传，
而 OpenAPI 只描述其中一处。列表元素是嵌套结构，所以那里回到 `Field`。
"""

from __future__ import annotations

from typing import Annotated

from pydantic import Field

from ..db.models.common import BIGINT_SIGNED_MAX

__all__ = ["RequestId"]

#: 请求体里一个库/会话/文档 id 的元素形状。
#:
#: `strict=True` 是**承重**的：实测（FastAPI 0.165 / pydantic v2 宽松模式）`list[int]` 会把
#: `[true]` 静默变成 `[1]`，也把 `["1"]` 收成 `[1]`。JSON 体里的形状错误该由客户端改，
#: 不该由我们猜。
#:
#: 上界与 `api/documents.py:91` 同一个（`BIGINT_SIGNED_MAX`）：这些 id 要进 SQL 的 `IN` 谓词，
#: 超界的整数在 SQLite 是绑定期 `OverflowError`、在 MySQL 是列值越界，两者都是**我方** 500
#: 而不是调用方的 422。
RequestId = Annotated[int, Field(gt=0, le=BIGINT_SIGNED_MAX, strict=True)]
