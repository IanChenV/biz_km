r"""一次问答的在线归因读端：`GET /v1/qa/messages/{message_id}/trace`。一枚只读端点。

补的是「有离线消融能力（重跑才知道）、无在线归因能力（看一眼就知道）」那一格里
**对外的那一半**：榜自 2026-12-23 起落进 `qa_retrieval_trace`（迁移 0008），而一张
没有读端的表等于没有归因能力——运维得会写 SQL。业务判断全在
`services/qanswer/traces.py:read_retrieval_trace`（归属谓词、档序、行数上界），
这里只做两件事：把 URL 与身份翻成参数、把值对象渲染成信封。

形状抄 `api/qa_sessions.py`，判据不抄——本格有四处与它不同，每一处都会被下一个人「顺手统一」：

**一、路径前缀是 `/v1/qa/messages/…` 而不是 `/v1/qa-sessions/{id}/…`。** 归属粒度换了主体：
`qa_sessions` 两枚按**会话**取，本枚按**消息**取（一张榜解释一条答案凭什么这么答，
它的自然坐标是答案行而不是会话——会话下有 N 条答案，按会话读就得再发一次「是哪一条」）。
因此不能塞进 `qa_sessions.py`：那里的游标、分页、`page_size` 两枚常量在这里一个都用不上，
而共用一份文件会让「`owner_id` 谓词打在 `qa_session` 上」与「打在 `qa_message` join 上」
两种形状在同一个模块里并存（`services/qanswer/__init__.py` 那句「归属谓词只有一份」
已为本格收窄成「同一对条件、三种形状」）。

**二、没有分页也没有 `meta`。** 一屏最多 40 行（四档各留 `TRACE_WIDTH` 名），上界由写侧的榜宽
定死而不是由调用方决定，所以 `page_size` 这类「成本由客户端挑」的参数在这里没有对应物。
真要给榜加分页，加的是「只看某一档」的过滤器，不是游标——而今天没有那个需求，
开一个空过滤器等于给将来「按档读别人的榜」留门。

**三、读不到的四种事实一律 404 同一句「消息不存在」**（不存在 / 别人的 /
**另一租户的合法主体** / `owner_id` 被级联抹平），与 `qa_sessions` 那句「会话不存在」
**同族不同句**——同一枚坐标在会话端点上说「会话不存在」、在榜端点上说「消息不存在」是对的，
因为客户端传的确实是不同的东西；把它们并成一句反而会让「哪个 id 传错了」读不出来。

跨租户这一格与 `qa_sessions` 模块头第三条**刻意不同**，且那是本格的现量否证：那份文件写
「跨租户那一支经 HTTP 不可达（身份接缝先 403）」，而今天从端点**打得到**谓词——用另一租户
自己的合法主体（`x-tenant-id` 与 `x-user-id` 自洽）拿本租户的消息坐标过来，身份接缝放行、
谓词回 404（判据 `tests/test_api_qa_trace.py` 里那一发
`test_another_tenants_owner_reading_my_coordinate_gets_the_same_404`）。
那句话只在「本租户的人改头」这个形状上成立，而那个形状仍然回 403（同文件另一发）。
**两句话不许合并**：403 说的是身份没建立，404 说的是这条榜不归你——本模块的归属判定
只对后者负责。

**四、成功体是裸 dict `{success, data}`，不经 `error_envelope`**（规矩 20 那句「构造点全仓
唯一」指的是失败体），与 `api/acl.py` / `api/qa_sessions.py` 同形。**响应里没有正文族**：
本表只有 owner 谓词、没有 ACL 谓词（`traces.py` 口径 4），把标题或片段回显进来就是
第二个泄露面——那一格由 `tests/test_api_qa_trace.py` 的键集断言钉，不靠这里的克制。

零新提交点：本模块与被它调用的读端全程不碰事务（`_COMMIT_QUOTA` 按 `.get(path, 0)` 取值，
两份新文件都不在表内正是想要的行为，**别给它们补表项**——补表项等于批准，读端不需要批准）。
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Path

from ..core.db_sync import SessionDep
from ..db.models.common import BIGINT_SIGNED_MAX
from ..services.qanswer import TraceStageView, read_retrieval_trace
from .identity import ActorDep

#: OpenAPI 分组名。**不复用 `qa-sessions`**（那是按会话取的两枚，本枚按消息取，
#: 混进同一组会让「这一组的路径前缀相同」这条读法失效），也不叫 `qa`（全仓没有这枚 tag，
#: 而 `chat.py` 用的是 `chat`——新开一枚只覆盖一路径的 tag 是最小的那种代价）。
router = APIRouter(tags=["qa-trace"])

#: 路径里的消息坐标。**不带 `strict=True`**（路径值永远是字符串，带 strict 会让 `/7` 恒 422），
#: 双界照给：`gt=0` 挡服务层 `require_positive_id` 的裸 `ValueError`（⇒ 500），
#: `le=BIGINT_SIGNED_MAX` 挡 `2**70` 在 SQLite 绑定参数期的 `OverflowError`（⇒ 500）。
#: canonical 在 `api/fields.py` 与 `db/models/common.py`（`BIGINT_SIGNED_MAX` 是单一真值，
#: 本模块因此**不写**那个字面整数）。
_MessageIdPath = Annotated[int, Path(gt=0, le=BIGINT_SIGNED_MAX)]


@router.get("/v1/qa/messages/{message_id}/trace")
def read_message_trace(
    actor: ActorDep,
    session: SessionDep,
    message_id: _MessageIdPath,
) -> dict[str, Any]:
    """读回某一条消息的四档名次榜，且只读**我自己**那条。

    `data.request_id` 是第三格（0009 同批，`traces.py` 口径 7）：榜只认 `message_id`，
    日志只认 `request_id`，缺这一格两侧就没有对方的坐标，「看一眼就知道」会退化成
    「先按时刻猜库里哪一行是日志里那一发」。它是**回显**而不是新信息——这一枚 id 本来就在
    同一次问答的 `x-request-id` 响应头上交到过客户端，且归属谓词保证读到的只有本人那一行，
    所以它与口径 4 那句「响应里没有正文族」不冲突（正文族的问题是会带 ACL 才看得到的内容，
    而请求 id 不带任何别人的东西）。**`null` 原样交**：它说的是「这一行落地时还没有那一列」，
    翻成空串就是无中生有，而界面把 `null` 画成空串会让「历史行」与「id 是空串」同形。

    归属谓词排在任何榜读之前（`traces.py` 口径 6）：越权探测不会先把榜读一遍再拒。
    读端**不判 `role`**——问题行与答案行在这一枚端点上同形，因为「这是问题还是答案」
    不该由一枚按 id 直取的门读出来（分开报就是一台存在性预言机）。

    「没有榜」是 **200 + `stages: []`**，不是 404：agent 那条链压根不产榜、拒答交空榜、
    榜被整表清空（它是派生数据，这正是它能为派生数据的理由），三种事实在这里同形且
    **该**同形——分得开的那一格在 `qa_message.refusal_reason` 上。

    榜的档序是**到达序**（dense → sparse → fused → reranked），不是 `stage` 的字母序；
    库里缺哪档就没有哪一档，补一个空档等于宣称「这一档跑过而里面一个都没有」。
    """
    reading = read_retrieval_trace(
        session,
        tenant_id=actor.tenant_id,
        owner_id=actor.actor_user_id,
        message_id=message_id,
    )
    return {
        "success": True,
        "data": {
            "message_id": reading.message_id,
            "request_id": reading.request_id,
            "stages": [_stage_block(view) for view in reading.stages],
        },
    }


def _stage_block(view: TraceStageView) -> dict[str, Any]:
    """一档榜 → 对外三格。**逐键显式而不是 `dataclasses.asdict`**，与
    `api/qa_sessions.py:_message_row` 同一条理由：`asdict` 会把「服务层多取一列」
    静默变成「对外多承诺一列」，而 `tests/test_api_docs.py` 的字段表闸只比 `data` 顶层。

    `entries` 的次序就是 `ordinal` 的次序，这里不再排一次——名次是当时那个榜的事实，
    在读端重排会把「榜被截过」与「榜本来短」洗成同一格（`retrieval/trace.py` 口径 2）。
    """
    return {
        "stage": view.stage,
        "truncated": view.truncated,
        "entries": [
            {"ordinal": entry.ordinal, "chunk_id": entry.chunk_id, "kept": entry.kept}
            for entry in view.entries
        ],
    }


__all__ = ["read_message_trace", "router"]
