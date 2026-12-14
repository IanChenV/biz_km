r"""跨端点复用的参数形状：JSON/表单里的整数 id 元素，与路径里的坐标。

存在的理由是「同一个判据只有一处真值」。今天里面住两枚形状，各自守一条会漂移的通路：

**`RequestId`——「一个 JSON 布尔顶替一个库 id」这条通路在两个读端点上是同一条**
（`POST /v1/search` 与 `POST /v1/chat/stream` 都收 `kb_ids`）。判据写两遍，早晚会有一遍在
被改到的那一次没跟上，而表现是「某个端点忽然又开始接受 `true`」——服务层专门挡布尔的那道闸
（`services/retrieval/ask.py:_positive_ids`）拿到的是已经是 `1` 的 int，连日志都不会多一行。

**`DocumentIdPath`——一篇文档的坐标同时被授权三枚端点与详情端点使用**。它从 `api/acl.py`
搬进来（2026-12-14 步 AA）：`GET /v1/documents/{document_id}` 与 `.../acl` 那一族的
`document_id` 是**同一个坐标、同一对边界、同一条不带 `strict=True` 的理由**，再定义一份
就是两个真值来源。搬动的触发条件与 `RequestId` 当初同形——第二个消费者出现在另一个文件里；
route 文件之间不互相 import（`search.py` / `chat.py` 从本文件取 `RequestId` 是既有先例），
所以「从隔壁 route 借一枚注解」这条路在本仓没有也不该有。

顶层参数标 `Body` / `Form`、列表**元素**标 `Field`，不是笔误（这条在 search 落地时踩过）：
FastAPI 对顶层标量的 `Field` 会推断成 query 参数，于是同一个请求体字段在两个位置都能传，
而 OpenAPI 只描述其中一处。列表元素是嵌套结构，所以那里回到 `Field`。
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Path
from pydantic import Field

from ..db.models.common import BIGINT_SIGNED_MAX

__all__ = ["DocumentIdPath", "RequestId"]

#: 请求体里一个库/会话/文档 id 的元素形状。
#:
#: `strict=True` 是**承重**的：实测（FastAPI 0.165 / pydantic v2 宽松模式）`list[int]` 会把
#: `[true]` 静默变成 `[1]`，也把 `["1"]` 收成 `[1]`。JSON 体里的形状错误该由客户端改，
#: 不该由我们猜。
#:
#: 上界与上传端点的 `kb_id` 表单字段同一个来源（`db/models/common.py` 的 `BIGINT_SIGNED_MAX`，
#: 本文件 import 的就是它）：这些 id 要进 SQL 的 `IN` 谓词，超界的整数在 SQLite 是绑定期
#: `OverflowError`、在 MySQL 是列值越界，两者都是**我方** 500 而不是调用方的 422。
RequestId = Annotated[int, Field(gt=0, le=BIGINT_SIGNED_MAX, strict=True)]

#: 路径里的文档坐标（`GET /v1/documents/{document_id}` 与 `.../acl` 一族共用）。
#:
#: **不带 `strict=True`，与上面 `RequestId` 恰好相反——两枚并列在同一个文件里不是巧合，
#: 对照本身就是口径**（此前它们分居 `acl.py` 与 `fields.py`，读者看不到这个反差，
#: 「顺手统一成 strict」就没有东西挡着）。不带的原因是实测的：路径值**永远是字符串**，
#: 2026-12-13 本机实测（fastapi 0.165.2）把带 `strict=True` 的整数注解放在路径参数上，
#: `/7` 这样的合法请求直接 422「Input should be a valid integer（input_type 'str',
#: input `'7'`）」——端点恒不可用，且红话看着像客户端写错了。JSON 体里「布尔冒充 id」是
#: 形状错误，该客户端改；路径串里「字符串长得像整数」不是形状错误，HTTP 没有别的形式。
#:
#: 上下界仍两条都要，各挡一种 500：下界挡服务层 `require_positive_id` 抛裸 `ValueError`
#: （规矩 21）；上界挡「`2**70` 在 SQLite 绑定参数期抛 `OverflowError` → 用户侧 500」
#: 那条实测（`rules/http-entry.md` 的 `BIGINT_SIGNED_MAX` 一节）。端点挡的是这次请求，
#: 服务层那道同形自查（`services/documents/reads.py`）挡的是绕开 pydantic 的直调方，
#: 两侧各挡一次、不互相顶替。
DocumentIdPath = Annotated[int, Path(gt=0, le=BIGINT_SIGNED_MAX)]
