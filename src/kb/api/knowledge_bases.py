r"""知识库的 HTTP 面：建档、列表、详情、改名/改档/归档。四枚端点。

业务判断全在 `services/knowledge_bases/`（标识派生、撞键分档、归档语义、回读判定），
这里只做三件事：把 URL 与请求体翻成参数、把值对象渲染成信封、把形状挡在 pydantic 里。
与 `api/roster.py` 是同一套分工，抄的是形状不是判据。

五条只在端点成立的口径。

**一、操作人只来自 `ActorDep`，请求体里不开 `created_by` 这一格。**
名册侧写过同一条，但本模块多一层理由：`knowledge_base.created_by` 是这张表上**唯一**的
审计列（没有 `updated_by`，也没有 `audit_log` 承接改档），所以「谁建的」只有这一处证据。
写进签名就迟早会被当成可用输入（`services/knowledge_bases/writes.py` 口径六）。

**二、`slug` 建后不可改，因此 PUT 的字段表里根本没有这一格。**
看着像漏了一个字段（`name` 能改为什么 `slug` 不能），实际是判据不同：`slug` 是
`(tenant_id, slug)` 那条唯一键的持有者，改它要连带回答「归档与重命名之间撞了别人的键算谁」，
属独立一格（`writes.py` 口径七）。端点因此**不接受**这个键——多收一格再丢弃是更坏的形状，
它会让调用方以为改成了。

**三、`status` 用枚举类型收，服务层再判一次。** 与 `roster.py` 口径三同形，但这一枚的
两侧话术**恰好一致**（不像名册侧那句「pydantic 认精确值而服务层会 strip + lower」）：
`checked_kb_status` 走 `KnowledgeBaseStatus(raw)`，成员外一律拒且不归一化，所以
`"archived "` 与 `"ARCHIVED"` 在两层都是 422 `validation_failed`，只有 `detail` 的形状不同
（pydantic 那支带 `meta.problems`，服务层那支是 `ValidationError` 的一句话）。
服务层那一判**不是冗余**：它护的是不走请求体的直调方（运维脚本、将来的 CLI），
与 `api/roster.py` 那条「三个入口」的论证同族。

**四、PUT 的三格全部必填、没有默认值。** 与 `roster.py` 口径二同判，而这一枚的下场更安静：
`description` 一旦可省略，`update_knowledge_base` 的默认值就会把「没填」读成「清空」，
一发只想归档库名请求会顺手抹掉 1000 字的描述，且 `unchanged` / `updated` 两档都是 200——
不报错的丢数据。允许 `null` 与要求出现是两件事：显式 `null` 是「我要清空」，
省略是这次请求不合法（`pydantic` 直接 422「Field required」）。

**五、成功码恒 200，四档 `result` 都是 200，本模块不出现 201。**
`created` / `already` / `updated` / `unchanged` 对客户端的下一步动作是同一件（「账上现在这样」），
而重放恰恰是 `already` 与 `unchanged` 存在的理由。现量：全仓 `src/kb/api/` 只有 `health.py`
写过响应状态码。canonical 在 `api/roster.py` 模块头第四条，此处不复述。

回执交**全六格**（`result` + 五格账面现状）而不是计划表里列的五格：`KbChange` 的字段表就是
六格，少交 `description` 会让界面在 PUT 之后看不见描述的真实值——那正是「回显请求而不是回读库」
最容易滑回去的地方（规矩 12 在这一层的形状）。

分页那枚列表端点的形状是 `meta` 里的 `{has_more, next_after_id}`，游标为 id **升序**的
`after_id`，与 roster 两枚列表同族而**不是**文档列表那族 `before_id`/DESC；
判据在 `services/knowledge_bases/reads.py:KbPage`。
`page_size` 的默认值只能写 Python 默认值（FastAPI 0.165 在 `Query` 里放默认值会在**装饰期**
抛 `AssertionError`，实测记录在 `api/documents.py`）。

路径注解 `KbIdPath` 只在本文件用（两枚带坐标的端点），所以不住进 `api/fields.py`——
那里的搬动条件是「第二个消费者出现在另一个文件里」（`fields.py` 模块头），今天没到。
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Body, Path, Query

from ..core.db_sync import SessionDep
from ..db.models.common import BIGINT_SIGNED_MAX
from ..db.models.content import (
    KB_DESCRIPTION_MAX_LENGTH,
    KB_NAME_MAX_LENGTH,
    KB_SLUG_MAX_LENGTH,
)
from ..db.models.enums import KnowledgeBaseStatus
from ..services.knowledge_bases import (
    KbChange,
    KbDetail,
    KbEntry,
    create_knowledge_base,
    list_knowledge_bases,
    read_knowledge_base_detail,
    update_knowledge_base,
)
from .identity import ActorDep

router = APIRouter(tags=["knowledge-bases"])

#: 知识库列表的分页形状。**与文档列表是两套常量**（`DOCUMENTS_PAGE_SIZE_*` 的 20/100），
#: 理由与名册那两枚同向：一个租户的知识库是几枚到几十枚，界面上「选库」要一眼看全，
#: 而文档是几万。上界 500 挡的是「一发请求把全表读进内存」——`page_size` 会进 `limit()`，
#: 无上界时它是唯一一个由调用方决定的成本项。
_PAGE_SIZE_DEFAULT = 100
_PAGE_SIZE_MAX = 500

#: 路径里的知识库坐标。**不带 `strict=True`**，与 `api/fields.py:DocumentIdPath` 同一条理由
#: （路径值永远是字符串，带 strict 会让 `/7` 恒 422），canonical 在那份文件里。
KbIdPath = Annotated[int, Path(gt=0, le=BIGINT_SIGNED_MAX)]

#: 三格的上界一律 import 自模型（列宽只有一个定义处）。服务层另有同形判据
#: （`checked_kb_name` / `checked_kb_description` / `checked_kb_slug`），两侧各挡一次、
#: 不互相顶替——走 pydantic 的这一发早退在任何库读之前，不走 pydantic 的那一发由后者兜住。
_KB_NAME_MAX_CHARS = KB_NAME_MAX_LENGTH
_KB_SLUG_MAX_CHARS = KB_SLUG_MAX_LENGTH
_KB_DESCRIPTION_MAX_CHARS = KB_DESCRIPTION_MAX_LENGTH


@router.post("/v1/knowledge-bases")
def create_a_knowledge_base(
    actor: ActorDep,
    session: SessionDep,
    name: Annotated[str, Body(min_length=1, max_length=_KB_NAME_MAX_CHARS)],
    slug: Annotated[str | None, Body(max_length=_KB_SLUG_MAX_CHARS)] = None,
    description: Annotated[str | None, Body(max_length=_KB_DESCRIPTION_MAX_CHARS)] = None,
) -> dict[str, Any]:
    """建一个知识库。新建行的状态恒为 `active`——归档是另一个动作（`writes.py` 口径五）。

    `slug` **可不填**，缺省由 `name` 派生（小写 ASCII，派生不出就走确定性摘要那一支，
    所以纯中文库名会得到 `kb-<12 位十六进制>` 这样的标识，界面上显示的仍是 `name`）。
    这一格**不写 `min_length=1`**，是判定而不是疏忽：空串的出路有两条语义（省略 = 派生、
    显式空 = 客户端没清干净），而只有服务层那句 `checked_kb_slug` 把「留空即由知识库名派生」
    说给调用方听；pydantic 那句「String should have at least 1 character」只说太短。
    所以 `""` 照样进得来，在形状判据处 422，**早于任何一次库读**。

    同标识同名回 200 + `result="already"`，且 `knowledge_base_id` 是库里那一行的；
    同标识异名回 409 `conflict` + `detail.reason="slug_taken"`。两档不合并：
    前者的下一步是「拿这个 id 去传文档」，后者的下一步是「改请求重发」
    （`writes.py` 口径三，规矩 10 在 reason 这一面的形状）。

    角色闸排在任何库读之前：非管理员拿一个已经存在的 `slug` 得到 403 而不是 409。
    """
    change = create_knowledge_base(
        session,
        tenant_id=actor.tenant_id,
        actor_id=actor.actor_user_id,
        name=name,
        slug=slug,
        description=description,
    )
    return {"success": True, "data": _change_reads(change)}


@router.get("/v1/knowledge-bases")
def read_knowledge_bases(
    actor: ActorDep,
    session: SessionDep,
    page_size: Annotated[int, Query(ge=1, le=_PAGE_SIZE_MAX)] = _PAGE_SIZE_DEFAULT,
    after_id: Annotated[int | None, Query(gt=0, le=BIGINT_SIGNED_MAX)] = None,
) -> dict[str, Any]:
    """平铺列出租户的现役知识库。**读端不设角色闸**。

    可见性只到租户边界，与部门树、用户列表、文档详情同一条用户裁决：看不见库就选不了库，
    而选库是检索与问答的前置。代价点名（不是漏设）：**任何登录用户都能列出本租户全部知识库
    的名字、标识与状态**。canonical 在 `services/knowledge_bases/reads.py` 口径一。

    行里**只有四格，没有 `description`**：那一列 1000 字，列表拿它是「一屏几十行乘以 1000 字」
    的载荷。描述在详情里交。`status` 在场是硬的——归档的库仍出现在列表里，
    而 `PUT` 是唯一能把状态改回来的通路，界面上看不见就等于单向门（口径二）。
    """
    page = list_knowledge_bases(
        session,
        tenant_id=actor.tenant_id,
        page_size=page_size,
        after_id=after_id,
    )
    return {
        "success": True,
        "data": {"knowledge_bases": [_kb_row(item) for item in page.items]},
        "meta": {"has_more": page.has_more, "next_after_id": page.next_after_id},
    }


@router.get("/v1/knowledge-bases/{kb_id}")
def read_one_knowledge_base(
    actor: ActorDep,
    session: SessionDep,
    kb_id: KbIdPath,
) -> dict[str, Any]:
    """单库详情，七键。「不存在」「跨租户」「已软删」**同一句 404**（可枚举性）。

    归档的库**能**读到详情，且这是它必须能被读到的那一发：界面上要点得到「改回来」。
    与 `POST /v1/documents` 那句「已归档 ⇒ 409 `state_conflict`」是两个动作，
    前者要调用方换库、后者要找管理员（`reads.py:read_knowledge_base_detail`）。

    `document_count` 是**现算的聚合**而不是列：它只数未软删的文档行、不分文档状态、
    不数版本。三条限定读的是「这个数不是它看起来的意思」——
    它不等于「有几篇能搜到」（那要 join `document_version.is_active`），
    且并发上传下两次详情之间会变（`reads.py` 的 `KbDetail` 字段表）。
    """
    detail = read_knowledge_base_detail(
        session, tenant_id=actor.tenant_id, kb_id=kb_id
    )
    return {"success": True, "data": _detail_reads(detail)}


@router.put("/v1/knowledge-bases/{kb_id}")
def replace_knowledge_base(
    actor: ActorDep,
    session: SessionDep,
    kb_id: KbIdPath,
    name: Annotated[str, Body(min_length=1, max_length=_KB_NAME_MAX_CHARS)],
    description: Annotated[str | None, Body(max_length=_KB_DESCRIPTION_MAX_CHARS)],
    status: Annotated[KnowledgeBaseStatus, Body()],
) -> dict[str, Any]:
    """全量替换一个库的三格。**碰不到 `slug`，也碰不到归属**（口径二）。

    三格**全部必填、无默认**（口径四）：`description` 一旦可省略，「只想归档」就会顺手
    清空描述，而两档 `result` 都是 200——那是本模块唯一一处不报错的丢数据。

    `status` 写成 `archived` 是**全仓第一个**把 `KnowledgeBaseStatus.ARCHIVED` 落库的通路。
    连带后果必须在这里就写明，因为它不像报错那样会自己找上门：**归档只挡新上传，
    不收回已入库文档的可见性**——库里的文档仍然搜得到、仍然能问答（`writes.py` 口径五）。
    界面上的归档确认框要把这句原样呈现，否则用户读到的「归档」是「下线」。

    与账上一字不差时回 `result="unchanged"`（判定做在 Python 侧的三格比较上，
    不做在「UPDATE 影响了几行」上，规矩 12）。不存在的 id → 404，跨租户 → 同句 404。
    """
    change = update_knowledge_base(
        session,
        tenant_id=actor.tenant_id,
        actor_id=actor.actor_user_id,
        kb_id=kb_id,
        name=name,
        description=description,
        status=status.value,
    )
    return {"success": True, "data": _change_reads(change)}


def _change_reads(change: KbChange) -> dict[str, Any]:
    """`KbChange` → 对外六格。取 `.value` 而不是 `asdict`，理由逐字见 `api/acl.py`。

    字段全部是**回读出来的库里现值**：`already` 那一档里 `slug` 是库里躺着的那串而不是请求里
    那串（`writes.py:KbChange` docstring 说的就是这个区分在这里承重）。
    """
    return {
        "result": change.result.value,
        "knowledge_base_id": change.knowledge_base_id,
        "name": change.name,
        "slug": change.slug,
        "description": change.description,
        "status": change.status,
    }


def _kb_row(entry: KbEntry) -> dict[str, Any]:
    return {
        "knowledge_base_id": entry.knowledge_base_id,
        "name": entry.name,
        "slug": entry.slug,
        "status": entry.status,
    }


def _detail_reads(detail: KbDetail) -> dict[str, Any]:
    """详情七键。`profile_id` 恒 `null` 是诚实的——本包不写那一列（`writes.py` 口径六），
    它的含义是「回落默认档位」而不是「坏了一格」。"""
    return {
        "knowledge_base_id": detail.knowledge_base_id,
        "name": detail.name,
        "slug": detail.slug,
        "description": detail.description,
        "status": detail.status,
        "profile_id": detail.profile_id,
        "document_count": detail.document_count,
    }


__all__ = [
    "KbIdPath",
    "create_a_knowledge_base",
    "read_knowledge_bases",
    "read_one_knowledge_base",
    "replace_knowledge_base",
    "router",
]
