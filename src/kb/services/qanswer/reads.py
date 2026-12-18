r"""问答会话的回显读端：按人列历史会话、按会话分页读消息。

`records.py` 是这两张表的第一批写者，本模块是第一批**读者**。它们存在的理由只有一句：
`POST /v1/chat/stream` 从 P6 起就把两行写进账上，而全仓没有一条读回来的路——于是
「保存历史会话」在界面上只能做成刷新即失忆（`frontend/src/features/chat/ChatPage.vue`
此前的界面文案就是这么自认的），而用户刷新一次页面就永久看不见自己上一轮问过什么。

五条只在读侧成立的口径。

**一、可见范围只到「本人 + 本租户」，且不给管理员开缝。**
`load_qa_session`（写侧）用的是同一对谓词，2026-12-18 用户裁定把它原样带进读侧：问答管理页
**看不到别人问了什么**。这与知识库、文档、名册三族读端「只到租户边界」是**相反**的选择，
因此不是「照抄形状」而是两处独立裁决——问答正文是个人的，库与文档是租户的资产。
代价点名：将来任何「管理员看全部问答」的需求都要新授权 + 新审计列，不能靠收窄本模块的谓词实现。
`owner_id` 的可空一半顺势成立：用户行被删时该列被 `ondelete="SET NULL"` 抹平，
于是那些会话从此**任何人都读不到**——那正是「只读自己」的下半场，不是漏设的缝。

**二、读端不筛 `is_closed`，写端筛。** 两条谓词不同因此两枚函数，共用的是**话术**。
`load_qa_session` 挡关闭会话是对的（往关闭的线程里追加消息会让序号与已展示过的对话打架），
但读端跟着挡就把「关闭」做成了删除——历史读不到，而界面上没有任何通路把它读回来。
现量：`is_closed` 今天**零写者**把它改成 true（唯一的写点是 `open_qa_session` 那句
`is_closed=False`，判据 `grep -rn "is_closed" src/kb/ | grep -v models/qa.py`），
所以这一条今天不可观测——**它是为写端到位那天预备的读侧谓词**，与
`knowledge_base.deleted_at`「读侧谓词先就位、写端还没有」同一族，别读成「已经验过」。

**三、`role` 与 `channel` 走窄列 + `cast(..., String())`，且脏值原样交出去。**
整实体加载在两种方言上是两种坏法（规矩 11）。但本模块与 `records.py:recent_turns` **判定相反**，
这处不对称是刻意的、必须说清：`recent_turns` 是**判定读**——它要把「这一句是谁说的」喂给模型，
认不出来就只能 409（把一条脏 role 当用户说过的话回灌是最坏的一支）；本模块是**回显读**——
脏值抛 409 的下场是「一整页历史因为一行读不懂而全部看不见」，那比把脏值交出去更坏。
交出去的判据与 `knowledge_bases/reads.py` 口径三逐字相同：回显读让运维看见自己塞进去的是什么，
而分派交给界面按「∉ 放行集」处理（`.claude/rules/web.md` 那条硬规矩）。
**同一张表的同一列，两枚函数两个下场**——合并它们会同时毁掉两种正确性。

**四、两块 JSON 列（`degraded_codes` / `citations`）不是 list 时交 `null`，不抛也不收敛成 `[]`。**
`[]` 说的是「确实一个都没有」（`db/models/qa.py` 那句注释立的口径），`null` 在这里说的是
「这一格记录读不出」，两件事不许顶替（规矩 10）。不抛的理由同上：一页历史里有一行坏，
不该让整页 500。`kb_ids` 走同一判据。**这里不修数据也不报警**——本仓没有「读端顺手写回」的通路，
修它是运维动作，报警属观测面（在册）。

**五、两枚游标方向不同，且不可互相顶替。**
会话列表是 `before_id` **DESC**（照 `services/documents/reads.py:list_documents`，最新在前），
消息是 `after_ordinal` **ASC**（照 `services/knowledge_bases/reads.py:list_knowledge_bases`
的升序那一族，但键是**会话内序号**而不是主键）。消息为什么用 `ordinal`：它被
`uq_qa_message_session_ordinal` 保证会话内唯一，因此排序键 = 游标键 = 全序，且它是
`meta` / `done` 帧已经在对外承诺的那个坐标——用主键会让「第几轮」出现两套数。
会话列表为什么**不**用 `last_message_at`：活跃序要「时间 + id」的复合游标才能打破并列，
而本仓今天没有任何时间游标先例，naive UTC 串在两个方言上的截断与并列未验——
于是排序键退回**创建序**（`BigIntPK` 自增单调即时间序）。
`records.py:touch_qa_session` 那句「历史会话列表的排序键」因此要收窄：列在刷新，
本轮的列表不读它。已就地改口，在册的是「活跃序 + 复合游标」那一格。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import String, cast, select

from kb.core.errors import NotFoundError
from kb.db.models.common import BIGINT_SIGNED_MAX
from kb.db.models.qa import QaMessage, QaSession
from kb.workers.checks import require_positive_id

if TYPE_CHECKING:
    from sqlalchemy.orm import Session


@dataclass(frozen=True, slots=True)
class QaSessionEntry:
    """会话列表里的一行，八格。

    **没有 `message_count`**：计数是聚合，逐行现算会把一次浏览变成 N 条 `COUNT`
    （`knowledge_bases/reads.py:KbDetail` 那条「计数只进详情不进列表」的同一分界），
    而本模块**不另开详情端点**——列表 + 消息分页已经够界面用（点一行 → 读它的话题）。
    将来真要计数，正解是对本页 id 集一条 `GROUP BY`，不是逐行。

    `channel` 与 `is_closed` 在外但今天恒为 `"web"` / `false`：前者因 `SessionChannel.ROBOT`
    零生产者（三家 IM 入口作废），后者因写端还没有（口径二）。**交出去仍然对**——
    它们是账面事实，界面按值分派而不是按「反正恒真」硬编码。
    """

    session_id: int
    title: str | None
    channel: str
    profile_id: str | None
    kb_ids: list[int] | None
    is_closed: bool
    created_at: datetime
    last_message_at: datetime | None


@dataclass(frozen=True, slots=True)
class QaSessionPage:
    """一页历史会话。游标形状照 `DocumentPage`（DESC + `before_id`）。

    `next_before_id` 的契约与文档列表逐字相同：**空页 ⇒ `None`，非空页 ⇒ 本页末项**，
    末页也给数——「停不停」由 `has_more` 判，两种信号合并成一种会让「恰好整页的末页」
    与「还有下一页」在响应上同形。
    """

    items: tuple[QaSessionEntry, ...]
    has_more: bool
    next_before_id: int | None


@dataclass(frozen=True, slots=True)
class QaMessageRow:
    """一条消息，十四格。

    **字段表与 SSE 的 `done` 帧同集**（十二格来自
    `AnswerOutcome.column_values()` + `role` + `ordinal`，见 `api/stream.py:done_frame`），
    另加两格坐标（`message_id` / `created_at`）。这不是巧合而是裁决：同一轮问答在
    「流里看到的」与「从库里读回来的」必须是同一套键，否则界面要为历史另写一套渲染分支，
    而两套分支在下一次加列时静默分叉。对拍住在
    `tests/test_api_qa_sessions.py::test_a_read_back_message_carries_exactly_the_done_frame_keys`。

    **用户行也带全十四格**，答案独有的那几格取列默认（`model` / `requested_model` /
    `refusal_reason` / `tokens_input` / `tokens_output` / `latency_ms` 皆 `null`，
    `is_degraded` 为 `false`，两块 JSON 为 `[]`）。这是「键恒在、值可 null」而不是
    「按 role 换键集」——后者会让客户端必须先判角色才知道有哪些键（`deduped` 那族同一个取舍）。

    `message_id` 在场是为了**渲染键**与下游：`feedback.message_id` 是它的第一个预定消费者
    （今天零写者，在册），而 Vue 的 `:key` 需要一个跨页稳定的 id——`ordinal` 只在会话内唯一，
    把多个会话的消息拼进一个列表时它不唯一。
    """

    message_id: int
    ordinal: int
    role: str
    content: str
    model: str | None
    requested_model: str | None
    is_degraded: bool
    refusal_reason: str | None
    degraded_codes: list[str] | None
    citations: list[dict[str, Any]] | None
    tokens_input: int | None
    tokens_output: int | None
    latency_ms: int | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class QaMessagePage:
    """一页消息，升序（旧 → 新）。

    **第一页是这场对话的开头**，不是最近几条。这与列表那枚 DESC 游标方向相反且是故意的：
    读一段对话要按读的次序拿，而「跳到最新」要的是反向游标（又一枚游标件，未做，在册）。
    页大小默认量够绝大多数个人会话一轮装完，界面上「还有后续」由 `has_more` 明说。
    """

    items: tuple[QaMessageRow, ...]
    has_more: bool
    next_after_ordinal: int | None


def _json_list(raw: object) -> list[Any] | None:
    """JSON 列 → list，认不出的交 `null`（口径四）。

    只判「是不是 list」，不判元素类型：`citations` 的元素形状由
    `services/retrieval/citations.py` 决定，本模块不重抄一份 schema（那会是第二个真值源，
    且它红的时候恰恰说明库里的东西与代码不同——那种事该由写侧的测试挡，不该由读侧猜）。
    """
    return list(raw) if isinstance(raw, list) else None


def _require_own_session(
    session: Session, *, tenant: int, owner_id: int, session_id: int
) -> None:
    """确认「这一会话属于这个人」，否则按「没有」说。

    与 `records.py:load_qa_session` 同一句话术、同一个码，四种事实（不存在 / 跨租户 /
    别人的 / `owner_id` 已被级联抹平）一律「会话不存在」——分开报就把这枚端点做成
    「会话 id 是否属于别人」的存在性预言机。

    只取一个整数、不加载实体（口径三）。不取 `FOR UPDATE`：本模块全是只读投影，
    没有一处「读前态 → 算差集 → 写」的算术，规矩 15 在这里说明的是它**不够**而不是它必要。
    """
    found = session.scalar(
        select(QaSession.id)
        .where(
            QaSession.id == session_id,
            QaSession.tenant_id == tenant,
            QaSession.owner_id == owner_id,
        )
        .limit(1)
    )
    if found is None:
        raise NotFoundError("会话不存在")


def list_qa_sessions(
    session: Session,
    *,
    tenant_id: int,
    owner_id: int,
    page_size: int,
    before_id: int | None = None,
) -> QaSessionPage:
    """列**这个人**的历史会话，创建序倒排 + 整数游标。

    分页六条口径逐条镜射 `services/documents/reads.py`（游标不页号、无 total、`has_more`
    靠多取一行、越界分治、`page_size < 1` 挡），差异只有归属谓词（口径一）与不筛软删
    （`qa_session` 没有墓碑列，关闭也不隐藏——口径二）。

    **页大小的默认值与上界不住在这一层**，住在 `api/qa_sessions.py`：pydantic 挡这次请求，
    服务层挡绕开 pydantic 的直调方，而「默认给多少」是端点属性。

    `tenant_id` / `owner_id` 坏法走裸 `ValueError`（来自 `ActorContext`，坏成非正是我方装配错，
    规矩 21）；`page_size < 1` 必须挡：放行 0 的下场不是报错而是**游标停住**——多取一行变
    `limit(1)`，空数组配 `has_more=true`，翻页的客户端永远停在同一位置。
    """
    tenant = require_positive_id("tenant_id", tenant_id)
    owner = require_positive_id("owner_id", owner_id)
    if isinstance(page_size, bool) or not isinstance(page_size, int) or page_size < 1:
        raise ValueError(f"page_size 必须是正整数（收到 {page_size!r}）")

    conditions = [QaSession.tenant_id == tenant, QaSession.owner_id == owner]
    if before_id is not None:
        if isinstance(before_id, bool) or not isinstance(before_id, int):
            raise ValueError(f"before_id 是整数游标（收到 {before_id!r}）")
        # 夹的是游标本身而不是再加一条列上界：越界整数在 SQLite 绑定参数期就抛
        # `OverflowError`，而它不在 `core/errors.py` 的映射表里 ⇒ 用户侧 500。
        # 下溢（`before_id <= 0`）照发——谓词 `id < 0` 匹配空集，如实回空页比改回首页诚实。
        conditions.append(QaSession.id < min(before_id, BIGINT_SIGNED_MAX))

    rows = session.execute(
        select(
            QaSession.id,
            QaSession.title,
            cast(QaSession.channel, String()).label("channel"),
            QaSession.profile_id,
            QaSession.kb_ids,
            QaSession.is_closed,
            QaSession.created_at,
            QaSession.last_message_at,
        )
        .where(*conditions)
        # 排序键与游标键同一列（全序自洽，链才不重不漏）
        .order_by(QaSession.id.desc())
        .limit(page_size + 1)
    ).all()

    has_more = len(rows) > page_size
    items = tuple(
        QaSessionEntry(
            session_id=int(row.id),
            title=None if row.title is None else str(row.title),
            channel=str(row.channel),
            profile_id=None if row.profile_id is None else str(row.profile_id),
            kb_ids=_json_list(row.kb_ids),
            is_closed=bool(row.is_closed),
            created_at=row.created_at,
            last_message_at=row.last_message_at,
        )
        for row in rows[:page_size]
    )
    return QaSessionPage(
        items=items,
        has_more=has_more,
        next_before_id=None if not items else items[-1].session_id,
    )


def read_qa_messages(
    session: Session,
    *,
    tenant_id: int,
    owner_id: int,
    session_id: int,
    page_size: int,
    after_ordinal: int | None = None,
) -> QaMessagePage:
    """读**这个人**某一会话的一页消息，会话内序号升序。

    归属判定排在任何消息读之前：否则「别人的会话 id」会先跑一次分页读、再翻成 404，
    把一次越权探测的成本转嫁给库（也让「空会话」与「不是你的会话」在耗时上分得开）。

    `after_ordinal` **允许 `>= 0` 全量**而不是只许正整数：`ordinal` 从 0 起，
    「从第 0 条开始」是一个合法游标位；负数经 HTTP 到不了这里（查询注解 `ge=0` 先跑 422），
    服务层只挡非整数。上溢夹到 `BIGINT_SIGNED_MAX`——**注意这里夹的是游标比较值而不是谓词上界**：
    消息主键与序号都是 `Integer`，`ordinal > 2**63` 在 SQLite 上会撞绑定期
    `OverflowError`（⇒ 500），
    而真 MySQL 的 `INT` 列上它匹配空集，两种下场都不是「翻到头」。
    """
    tenant = require_positive_id("tenant_id", tenant_id)
    owner = require_positive_id("owner_id", owner_id)
    if isinstance(page_size, bool) or not isinstance(page_size, int) or page_size < 1:
        raise ValueError(f"page_size 必须是正整数（收到 {page_size!r}）")
    session_id = require_positive_id("session_id", session_id)

    _require_own_session(session, tenant=tenant, owner_id=owner, session_id=session_id)

    conditions = [QaMessage.session_id == session_id, QaMessage.tenant_id == tenant]
    if after_ordinal is not None:
        if isinstance(after_ordinal, bool) or not isinstance(after_ordinal, int):
            raise ValueError(f"after_ordinal 是整数游标（收到 {after_ordinal!r}）")
        conditions.append(QaMessage.ordinal > min(max(after_ordinal, -1), BIGINT_SIGNED_MAX))

    rows = session.execute(
        select(
            QaMessage.id,
            QaMessage.ordinal,
            cast(QaMessage.role, String()).label("role"),
            QaMessage.content,
            QaMessage.model,
            QaMessage.requested_model,
            QaMessage.is_degraded,
            QaMessage.refusal_reason,
            QaMessage.degraded_codes,
            QaMessage.citations,
            QaMessage.tokens_input,
            QaMessage.tokens_output,
            QaMessage.latency_ms,
            QaMessage.created_at,
        )
        .where(*conditions)
        # 排序键与游标键同一列；升序 = 阅读次序
        .order_by(QaMessage.ordinal.asc())
        .limit(page_size + 1)
    ).all()

    has_more = len(rows) > page_size
    items = tuple(
        QaMessageRow(
            message_id=int(row.id),
            ordinal=int(row.ordinal),
            # 脏 role 原样交出（口径三）：窄读之后**不判**是本模块与 `recent_turns` 唯一的
            # 判定分歧，那里必须判因为要把值喂给模型。
            role=str(row.role),
            content=str(row.content),
            model=None if row.model is None else str(row.model),
            requested_model=None if row.requested_model is None else str(row.requested_model),
            is_degraded=bool(row.is_degraded),
            refusal_reason=None if row.refusal_reason is None else str(row.refusal_reason),
            degraded_codes=_json_list(row.degraded_codes),
            citations=_json_list(row.citations),
            tokens_input=None if row.tokens_input is None else int(row.tokens_input),
            tokens_output=None if row.tokens_output is None else int(row.tokens_output),
            latency_ms=None if row.latency_ms is None else int(row.latency_ms),
            created_at=row.created_at,
        )
        for row in rows[:page_size]
    )
    return QaMessagePage(
        items=items,
        has_more=has_more,
        next_after_ordinal=None if not items else items[-1].ordinal,
    )


__all__ = [
    "QaMessagePage",
    "QaMessageRow",
    "QaSessionEntry",
    "QaSessionPage",
    "list_qa_sessions",
    "read_qa_messages",
]
