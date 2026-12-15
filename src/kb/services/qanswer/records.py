"""`qa_session` / `qa_message` 的第一批写者。

这一层的存在理由只有一句：`db/models/qa.py` 从 P1 起就建好了整套列，而 `src/` 里**零个 ORM
构造点**——列在等写者，不是等迁移。所以本模块的每个函数都在答一个问题「这行的身份从哪来」，
而不是「这列怎么建」。

五条会静默出错的口径：

1. **只 flush，不 commit。** 提交点是 `api/chat.py` 的 answer 线程（规矩 5 的两处之一，
   由 `tests/test_app.py` 的 AST 配额表钉住）。这里出现 `commit()` 就是第三个提交点，
   而「服务层自己提交」正是 `db_sync.py` 决定 2 花了一整段挡掉的东西。
2. **读会话只 `select(QaSession.id)`，不加载实体。** `channel` 与 `role` 是枚举列，外部取值
   在行加载期是两种坏法（规矩 11）：SQLite 抛裸 `LookupError` 而
   `core/errors.py` 只映射 `AppError` ⇒ 用户侧 500；MySQL 静默折成空串 ⇒ 零报错。
   归属判定只需要「有没有这一行」，那就只取那一个整数。
3. **序号靠回读，不靠 rowcount，也不靠 `+1` 猜**（规矩 12）：`FOR UPDATE` 锁住父会话行之后
   `coalesce(MAX(ordinal), -1) + 1`。锁是这条的正确性来源——没有它，同一会话的两个并发请求
   会算出同一个序号，然后**其中一发**在 `(session_id, ordinal)` 唯一约束上撞死。
4. **`degraded_codes` 与 `citations` 显式带 list**（前提 6）：那两列 NOT NULL 且只有 Python 侧
   默认值（MySQL 8.4 的 JSON 列不接受字面量 DEFAULT）。真库裸 INSERT 漏掉它会撞 1364，
   而 SQLite 上默认值兜得住——所以这条在替身级看不出来，只在真 MySQL 上炸。
   `AnswerOutcome.column_values()` 交的就是 list，本层原样透传，不做第二次转换。
5. **问题行与答案行是同一个 unit of work 里的两行**，要么都在、要么都不在。早先的草稿说过
   「先落 user 行，否则断流时那问永远不在账上」——在单事务下这句话要**收窄**：`flush` 保证的
   是插入次序与「模型调用之前问题已在事务里」，不是「它单独落库」。客户端断流时线程照常跑完
   并 commit，两行都落；`answer()` 抛出时整笔回滚，两行都不落，失败痕迹住在 `model_call` /
   `answer` 事件里而不是账里。写成「先落 user 行所以断流也留得住」会和代码不符。

已认的成本（不是 bug，别顺手「优化」掉）：第 3 条那把父行锁**横跨整段生成**才释放，
于是同一会话的并发问答会串行到 `innodb_lock_wait_timeout`。这与 `acl_sync` 里「document 行锁
按住几十秒」是同一姿态：问答是单人连续对话，同会话并发本来就罕见；而 `(session_id, ordinal)`
的唯一约束是兜底，不是替代。
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, TypedDict

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from kb.core.errors import NotFoundError
from kb.core.observability import EventName, sink_for
from kb.db.models import QaMessage, QaSession
from kb.db.models.common import utc_now
from kb.db.models.enums import MessageRole, SessionChannel

if TYPE_CHECKING:
    from kb.llm.call import CallReport
    from kb.llm.embeddings import BatchReport
    from kb.services.generation.outcome import AnswerOutcome
    from kb.services.retrieval.citations import Dropped

#: 会话标题取的是**第一问的前若干个字符**，`qa_session.title` 是 `String(255)`。
#: 截断在写侧做：留到 INSERT 才撞 MySQL 1406，报错就发生在问答落库上而不是「标题太长」上，
#: 而后者才是调用方能改的东西（`ActorContext.request_id` 同一口径）。
SESSION_TITLE_MAX_CHARS = 255

#: 新会话的来源。`SessionChannel.ROBOT` 今天零生产者（机器人入口随三家 IM 一起作废，
#: P8 的验收面是自建 Web 界面），而它仍在枚举里且**不许摘**——理由写在 `db/models/enums.py`；
#: 原来给它配的那列 `qa_session.external_key` 已随 0006 DROP，线程找回回到 `qa_session.id`。
#: 在这里硬编码而不是开参数，是为了让「REST 端点写出来的会话一定标着 web」成为结构事实。
_REST_CHANNEL = SessionChannel.WEB


def open_qa_session(
    session: Session,
    *,
    tenant_id: int,
    owner_id: int,
    profile_id: str | None,
    kb_ids: Iterable[int],
    title_seed: str,
) -> int:
    """开一次新会话，回它的 id。

    `profile_id` 与 `kb_ids` 存的是**快照**而不是外键引用（`db/models/qa.py` 的注释：事后改
    配置不能改写历史答案的成因）。因此这里传的是档位字符串本身，不是 `ModelProfile` 实体——
    加载那个实体要读它的枚举列，正是本模块口径 2 在躲的东西。

    `owner_id` 与 `tenant_id` 都来自 `ActorContext`，**不来自请求体**：请求里出现
    `owner_id` 就等于把「冒充别人的一次问答」写进契约。
    """
    record = QaSession(
        tenant_id=tenant_id,
        channel=_REST_CHANNEL.value,
        owner_id=owner_id,
        title=title_seed[:SESSION_TITLE_MAX_CHARS],
        profile_id=profile_id,
        kb_ids=list(kb_ids),
        last_message_at=utc_now(),
        is_closed=False,
    )
    session.add(record)
    session.flush()
    return int(record.id)


def load_qa_session(
    session: Session,
    *,
    tenant_id: int,
    owner_id: int,
    session_id: int,
) -> int:
    """确认「这个会话属于这个人」并回它的 id；不属于就说「没有」。

    原样返回入参而不是 `None`：调用方拿到值即代表通过，忘判空的形状不存在。取不到时抛
    `NotFoundError`，且**跨租户、别人的、已关闭、根本不存在四种情况同一句话同一个码**——
    分开发话就把「会话 id 是否属于别人」变成了一个可查询的事实（与 `docs/progress/p6-round3.md` 步 R
    那条存在性预言机同一族）。

    谓词逐条都是承重的：`tenant_id`（规矩 14，隔离键不能只靠 owner 推）、`owner_id`
    （会话按人隔离）、`is_closed == False`（关闭的会话只读，写进去会让历史消息序号与
    已展示过的对话打架）。
    """
    found = session.scalar(
        select(QaSession.id)
        .where(
            QaSession.id == session_id,
            QaSession.tenant_id == tenant_id,
            QaSession.owner_id == owner_id,
            QaSession.is_closed.is_(False),
        )
        .limit(1)
    )
    if found is None:
        raise NotFoundError("会话不存在")
    return int(found)


def next_ordinal(session: Session, *, tenant_id: int, session_id: int) -> int:
    """本会话下一个消息序号（从 0 起）。

    **先锁父行再回读**（口径 3）。锁的是 `qa_session` 那一行而不是消息行——消息可能还不存在，
    没有可锁的东西，而「给还没出现的行编号」的标准做法就是锁它的父。谓词带 `tenant_id`：
    锁一个别人的会话行，本身就是那条越权路径。

    取的是 `MAX(ordinal) + 1` 而不是 `count(*)`：删一条消息之后 `count` 会与既有
    `(session_id, ordinal)` 撞唯一约束，而 `MAX + 1` 永不回退。
    """
    session.execute(
        select(QaSession.id)
        .where(QaSession.id == session_id, QaSession.tenant_id == tenant_id)
        .with_for_update()
    )
    highest = session.scalar(
        select(func.coalesce(func.max(QaMessage.ordinal), -1)).where(
            QaMessage.session_id == session_id, QaMessage.tenant_id == tenant_id
        )
    )
    return int(highest if highest is not None else -1) + 1


def record_question(
    session: Session,
    *,
    tenant_id: int,
    session_id: int,
    ordinal: int,
    content: str,
) -> int:
    """落用户那一行，回它的 id（SSE 的 `meta.message_id` 用的就是这个 id）。

    回 id 而不是回实体：调用方拿到的是整数，没法在响应装配期顺手读到一个枚举列上去
    （口径 2 的同一判据在另一端也成立——**别让上游有机会读不该读的东西**）。
    答案行的列由 `AnswerOutcome` 填，这一行只有正文与身份：把 `model` 之类的列在用户消息上
    写成空串，与写成 NULL 说的是两件事（`outcome.py` 口径 2），这里一律不写、走列默认。
    """
    record = QaMessage(
        tenant_id=tenant_id,
        session_id=session_id,
        ordinal=ordinal,
        role=MessageRole.USER.value,
        content=content,
        degraded_codes=[],
        citations=[],
    )
    session.add(record)
    session.flush()
    return int(record.id)


def record_answer(
    session: Session,
    *,
    tenant_id: int,
    session_id: int,
    ordinal: int,
    outcome: AnswerOutcome,
) -> int:
    """落模型那一行：`AnswerOutcome.column_values()` 原样展开，另加本层负责的身份列。

    `**column_values()` 是**唯一的**列来源（1:1 映射由
    `tests/test_generation_outcome.py` 钉住），本层不逐列再抄一遍清单——抄的那一份会在
    加列时静默落后，而「答案账落全了没有」正是 `degraded_codes` 这类列存在的意义。
    两个 dict 的键不相交（`role` / `ordinal` / `session_id` 不在 `PRODUCED_COLUMNS` 里），
    所以展开不会互相覆盖；`tenant_id` 走参数而不是 `TenantMixin` 的默认，因为**写入路径上
    的隔离键必须是调用方显式给的那个**（规矩 14）。

    返回行的 id 而不是实体，同 `record_question`。
    """
    record = QaMessage(
        tenant_id=tenant_id,
        session_id=session_id,
        ordinal=ordinal,
        role=MessageRole.ASSISTANT.value,
        **outcome.column_values(),
    )
    session.add(record)
    session.flush()
    touch_qa_session(session, tenant_id=tenant_id, session_id=session_id)
    return int(record.id)


def touch_qa_session(session: Session, *, tenant_id: int, session_id: int) -> None:
    """刷新 `last_message_at`（历史会话列表的排序键）。

    走批量 UPDATE 而不是加载实体再改属性：后者会读 `channel` 那一列（口径 2）。
    谓词带 `tenant_id`，不给「凭一个整数改别人的会话」留缝。

    **这里不回读判定**，因为没有任何分支依赖它的行数——它不是结算写（规矩 12 管的是结算：
    「按 rowcount 判成败」）。落空的那一种（会话被并发改成别的租户了？不可能——同一事务已锁住
    父行）不改变本层的任何结论。
    """
    session.execute(
        update(QaSession)
        .where(QaSession.id == session_id, QaSession.tenant_id == tenant_id)
        .values(last_message_at=utc_now())
    )


# --- 观测面 -----------------------------------------------------------------


class QaSinkKwargs(TypedDict):
    """`answer()` 四条观测缝的关键字形状。它是**给 mypy 用的**，不是给运行时用的。

    为什么不直接 `**dataclasses.asdict(sinks)`：那样得到的是 `dict[str, object]`，mypy 对
    `**` 展开只能报「不兼容」或（一旦有人为了过检查加 `# type: ignore`）**什么都不能报**。
    而这里要的恰恰是它报——于是键名与值类型必须写成一份静态可查的东西，`TypedDict` 是本仓
    唯一为此存在的形状（`llm/toolcall.py` 里上游返回的就是 TypedDict，同族）。

    **三处必须同步增长**：这个键集、`QaSinks` 的字段、`answer()` 的关键字签名。漂移的三种下场
    里有两种当场红（加这里不加 `answer()` → 「Unexpected keyword argument」；加这里不加
    `QaSinks` → 构造 dict 那一行缺键），第三种（加 `QaSinks` 字段忘了加这里）**今天挡不住**，
    靠 review。写成两条而不是「三条都有闸」，是因为第三条正是这类 bundling 的经典漏法。
    """

    on_call: Callable[[CallReport], None]
    on_answer: Callable[[AnswerOutcome], None]
    on_drop: Callable[[Dropped], None]
    on_embed: Callable[[BatchReport], None]


@dataclass(frozen=True, slots=True)
class QaSinks:
    """`answer()` 四条观测缝的生产绑定。

    四个字段名与 `answer()` 的关键字名**逐字相同**，是为了让端点可以写成
    `answer(**sinks.as_kwargs())` 而少发一类事件的形状不存在：改任何一个名字，红的是
    `as_kwargs()` 的返回值（键集对不上 `QaSinkKwargs`），而不是「看板少了一列」。

    绑成一张而不是四个模块级常量：这四格说的是同一件事（「这次问答的账」），
    漏接一格的形状是「看板算出问答数 > 答案数」，而 `answer()` 的 docstring 明写那种差额
    恰好是最该看的样本。
    """

    on_call: Callable[[CallReport], None]
    on_answer: Callable[[AnswerOutcome], None]
    on_drop: Callable[[Dropped], None]
    on_embed: Callable[[BatchReport], None]

    def as_kwargs(self) -> QaSinkKwargs:
        return {
            "on_call": self.on_call,
            "on_answer": self.on_answer,
            "on_drop": self.on_drop,
            "on_embed": self.on_embed,
        }


def build_sink_callbacks() -> QaSinks:
    """造四格回调。**`MODEL_CALL` / `ANSWER` / `CITATION_DROP` / `EMBED_BATCH` 的
    第一次生产绑定**（此前 `sink_for` 只有 `processes/worker.py` 用过两格）。

    事件名钉在 `sink_for` 的闭包里而不是调用点，理由见 `core/observability.py` 的口径：
    「把引用丢弃发成答案账」类型完全合法，产出的是一行字段对不上号的垃圾。

    这四处都是 `Sequence`-无关的逐条发射：`on_drop` 逐条不折集合（定案 8），
    `on_embed` 透传给检索层的 `on_report`。`CITATION_DROP` 在问答路径上由此真发射之后，
    `rules/generation.md` 末尾那笔「`DropReason` 分布既不到响应也不到日志」在问答侧一并销掉。
    """
    return QaSinks(
        on_call=sink_for(EventName.MODEL_CALL),
        on_answer=sink_for(EventName.ANSWER),
        on_drop=sink_for(EventName.CITATION_DROP),
        on_embed=sink_for(EventName.EMBED_BATCH),
    )


__all__ = [
    "SESSION_TITLE_MAX_CHARS",
    "QaSinkKwargs",
    "QaSinks",
    "build_sink_callbacks",
    "load_qa_session",
    "next_ordinal",
    "open_qa_session",
    "record_answer",
    "record_question",
    "touch_qa_session",
]
