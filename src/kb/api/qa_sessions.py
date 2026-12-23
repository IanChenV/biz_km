r"""问答历史会话的 HTTP 面：按人列会话、按会话读消息。两枚只读端点。

业务判断全在 `services/qanswer/reads.py`（归属谓词、游标方向、脏值下场、JSON 收敛），
这里只做三件事：把 URL 与查询串翻成参数、把值对象渲染成信封、把形状挡在 pydantic 里。
抄的是 `api/knowledge_bases.py` 与 `api/documents.py` 那两族的形状，不是判据。

四条只在端点成立的口径。

**一、`owner_id` 只来自 `ActorDep`，查询串里不开这一格。**
与 `POST /v1/chat/stream` 同一判据，而读侧的代价更大：开了 `?owner_id=` 就等于交付一个
「按人读别人问答正文」的端点，而本轮用户的裁定恰恰是**只读自己**（管理员也不给跨人读数）。
一个能被查询串改写的归属键，将来一定会被当成「管理员视图的开关」顺手用起来。

**二、两枚端点都不设角色闸。** 与读端那一族的整体裁决一致（`knowledge_bases/reads.py` 口径一）。
这一枚连「不设」都不太需要——谓词已经把可见集收到本人，`super_admin` 在这里与 `member`
拿到逐字相同的响应。配一发对拍用例：同一坐标、两种角色、同一个 404。

**三、读不到的四种事实一律 404 同一句「会话不存在」**（不存在 / 跨租户 / 别人的 /
`owner_id` 已被级联抹平）。与 `services/qanswer/records.py:load_qa_session` 逐字同句同码——
那是刻意的：同一枚坐标在写侧与读侧必须长成同一个形状，否则「这个 id 存在但不属于你」
在两个端点上给出不同的话，就又是一台存在性预言机。**已关闭的会话不走这一支**
（`reads.py` 口径二）。四种里「跨租户」那一支原先写作「经 HTTP **不可达**」，那句从 2026-12-23 起
**按形状收窄**：身份层挡的只是**头自相矛盾**那一支（本租户的人改 `x-tenant-id`，或头里的 `user_id`
不属于头里的租户），它确实是 403；而**另一租户自己的合法主体**拿着本租户的坐标过来时，接缝看不出
任何异常（它只判 `(tenant_id, user_id)` 这一对，与路径坐标无关），于是走到归属谓词、回 404。
同一套接缝下的这一发在归因读端上已现量（
`tests/test_api_qa_trace.py::test_another_tenants_owner_reading_my_coordinate_gets_the_same_404`），
本模块未复跑它——所以对外话说一半：从本模块**改头**打不到那一支，从别租户的合法主体打得到。
两种下场都是不可枚举的（同一句 404 / 同一句 403，且 403 说的是身份而不是这条坐标存在）。

**四、成功码恒 200，空页也是 200 + 空数组。** 全仓 `src/kb/api/` 只有 `health.py` 写过响应
状态码（现量 `grep -rn "status_code" src/kb/api/`），本模块延续；canonical 在 `api/roster.py`
模块头第四条。「这一页没有」与「这篇读不到」是两件事，后者才归 404 那族同句。

两枚游标方向不同（会话 DESC / 消息 ASC），因此前端**不共用封装**——判据在
`services/qanswer/reads.py` 口径五，界面侧的后果在 `.claude/rules/web.md`。
`page_size` 的默认值只能写 Python 默认值（FastAPI 0.165 在 `Query` 里放默认值会在**装饰期**
抛 `AssertionError`，实测记录在 `api/documents.py`）。
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Path, Query

from ..core.db_sync import SessionDep
from ..db.models.common import BIGINT_SIGNED_MAX
from ..services.qanswer import QaMessageRow, QaSessionEntry, list_qa_sessions, read_qa_messages
from .identity import ActorDep

router = APIRouter(tags=["qa-sessions"])

#: 两枚列表共用的分页形状。**与文档列表是两套常量**（`DOCUMENTS_PAGE_SIZE_*` 的 20/100）：
#: 历史会话与消息都是「一个人一屏要看全」的量级，而与知识库那族同取 100 是因为界面上
#: 侧栏一次拉满比翻三页便宜。上界 500 挡的是「一发请求把整场对话读进内存」——
#: `page_size` 会进 `limit()`，无上界时它是唯一一个由调用方决定的成本项。
#: 越界**报 422 而不是夹取**（`api/documents.py` 那条注释的理由：游标上夹取会让
#: `has_more` 与实际条数跟着两套数走）。
_PAGE_SIZE_DEFAULT = 100
_PAGE_SIZE_MAX = 500

#: 路径里的会话坐标。**不带 `strict=True`**，与 `api/fields.py:DocumentIdPath` 同一条理由
#: （路径值永远是字符串，带 strict 会让 `/7` 恒 422），canonical 在那份文件里。
_SessionIdPath = Annotated[int, Path(gt=0, le=BIGINT_SIGNED_MAX)]


@router.get("/v1/qa-sessions")
def read_qa_sessions(
    actor: ActorDep,
    session: SessionDep,
    page_size: Annotated[int, Query(ge=1, le=_PAGE_SIZE_MAX)] = _PAGE_SIZE_DEFAULT,
    before_id: Annotated[int | None, Query(gt=0, le=BIGINT_SIGNED_MAX)] = None,
) -> dict[str, Any]:
    """列**我自己**的历史会话，创建序倒排。

    排序键是 `qa_session.id` 的降序，**不是** `last_message_at`：后者要「时间 + id」的复合游标
    才能打破并列，而本仓没有时间游标先例（`reads.py` 口径五）。后果如实写在这里——
    一个很久以前开、今天还在用的会话会排在列表后面，翻过第一页才看得见。

    行里八格，**没有 `message_count`**：计数是聚合，逐行现算会把一次浏览变成 N 条 `COUNT`
    （`reads.py:QaSessionEntry`）。界面上「这一场有多少条」因此不显示，不是漏做。

    `is_closed` 今天恒 `false`（零写者，`reads.py` 口径二），`channel` 今天恒 `"web"`
    （`SessionChannel.ROBOT` 随三家 IM 入口作废，无生产者）——两格都交，因为它们是账面事实。
    """
    page = list_qa_sessions(
        session,
        tenant_id=actor.tenant_id,
        owner_id=actor.actor_user_id,
        page_size=page_size,
        before_id=before_id,
    )
    return {
        "success": True,
        "data": {"sessions": [_session_row(item) for item in page.items]},
        "meta": {"has_more": page.has_more, "next_before_id": page.next_before_id},
    }


@router.get("/v1/qa-sessions/{session_id}/messages")
def read_qa_session_messages(
    actor: ActorDep,
    session: SessionDep,
    session_id: _SessionIdPath,
    page_size: Annotated[int, Query(ge=1, le=_PAGE_SIZE_MAX)] = _PAGE_SIZE_DEFAULT,
    after_ordinal: Annotated[int | None, Query(ge=0, le=BIGINT_SIGNED_MAX)] = None,
) -> dict[str, Any]:
    """读某一会话的一页消息，会话内序号**升序**（旧 → 新）。

    字段表逐字等于 SSE `done` 帧的十二键另加 `message_id` / `created_at`——同一轮问答
    「流里看到的」与「库里读回来的」是同一套键，界面因此只有一种渲染输入
    （`api/stream.py:done_frame`，对拍用例点名见 `reads.py:QaMessageRow`）。
    用户行也带全十四格，答案独有的那些取列默认（`null` / `false` / `[]`）。

    **第一页是这场对话的开头**，不是最近几条：跳到最新要反向游标，未做（在册）。
    续翻读 `meta.next_after_ordinal`，停不停判 `has_more`。

    `after_ordinal` 的下界是 `ge=0` 而不是 `gt=0`——`ordinal` 从 0 起，
    「从序号 0 之后续翻」是一个合法游标位。照抄 `before_id` 那族的 `gt=0` 会把这一下标 422 掉，
    于是**第二页永远读不出来**（客户端只能反复拿第一页），而它看起来完全像一个正常的边界校验。
    """
    page = read_qa_messages(
        session,
        tenant_id=actor.tenant_id,
        owner_id=actor.actor_user_id,
        session_id=session_id,
        page_size=page_size,
        after_ordinal=after_ordinal,
    )
    return {
        "success": True,
        "data": {"messages": [_message_row(item) for item in page.items]},
        "meta": {"has_more": page.has_more, "next_after_ordinal": page.next_after_ordinal},
    }


def _session_row(entry: QaSessionEntry) -> dict[str, Any]:
    """`QaSessionEntry` → 对外八格。

    显式逐键而不是 `dataclasses.asdict`，与 `api/documents.py:_document_list_row` 同一条理由：
    值对象没有构造期闸时，`asdict` 会把「服务层多取一列」静默变成「对外多承诺一列」——
    而 `tests/test_api_docs.py` 的字段表闸只比 `data` 顶层，元素内部的列没有机器闸。

    时间两枚：naive UTC 的 ISO 串，不带 `Z` 也不带 `+00:00`（库里存的就是裸值）。
    `last_message_at` **可空**（会话从没有过消息时不刷），与 `created_at` 不同判。
    """
    return {
        "session_id": entry.session_id,
        "title": entry.title,
        "channel": entry.channel,
        "profile_id": entry.profile_id,
        "kb_ids": entry.kb_ids,
        "is_closed": entry.is_closed,
        "created_at": entry.created_at.isoformat(),
        "last_message_at": (
            None if entry.last_message_at is None else entry.last_message_at.isoformat()
        ),
    }


def _message_row(row: QaMessageRow) -> dict[str, Any]:
    """`QaMessageRow` → 对外十四格（`done` 帧的键集 + 两枚坐标）。"""
    return {
        "message_id": row.message_id,
        "ordinal": row.ordinal,
        "role": row.role,
        "content": row.content,
        "model": row.model,
        "requested_model": row.requested_model,
        "is_degraded": row.is_degraded,
        "refusal_reason": row.refusal_reason,
        "degraded_codes": row.degraded_codes,
        "citations": row.citations,
        "tokens_input": row.tokens_input,
        "tokens_output": row.tokens_output,
        "latency_ms": row.latency_ms,
        "created_at": row.created_at.isoformat(),
    }


__all__ = ["read_qa_session_messages", "read_qa_sessions", "router"]
