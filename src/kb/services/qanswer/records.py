"""`qa_session` / `qa_message` 的第一批写者。

这一层的存在理由只有一句：`db/models/qa.py` 从 P1 起就建好了整套列，而 `src/` 里**零个 ORM
构造点**——列在等写者，不是等迁移。所以本模块的每个函数都在答一个问题「这行的身份从哪来」，
而不是「这列怎么建」。

五条会静默出错的口径：

1. **只 flush，不 commit。** 提交点是 `api/chat.py` 的 answer 线程（规矩 5 的两处之一，
   由 `tests/test_app.py` 的 AST 配额表钉住）。这里出现 `commit()` 就是第三个提交点，
   而「服务层自己提交」正是 `db_sync.py` 决定 2 花了一整段挡掉的东西。
2. **本层没有一处加载实体。** `channel` 与 `role` 是枚举列，外部取值在行加载期是两种坏法
   （规矩 11）：SQLite 抛裸 `LookupError` 而 `core/errors.py` 只映射 `AppError` ⇒ 用户侧 500；
   MySQL 静默折成空串 ⇒ 零报错。归属判定只需要「有没有这一行」，那就只取那一个整数；
   历史回灌**必须**读 `role`，所以它取的是 `cast(role, String())` 并自己判档（见
   `recent_turns`）——窄读之后不判，等于把 500 换成沉默。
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

from sqlalchemy import String, cast, func, select, update
from sqlalchemy.orm import Session

from kb.core.errors import ConflictError, NotFoundError
from kb.core.observability import EventName, sink_for
from kb.db.models import QaMessage, QaSession
from kb.db.models.common import utc_now
from kb.db.models.enums import MessageRole, SessionChannel
from kb.services.generation.prompt import PriorTurn

if TYPE_CHECKING:
    from kb.llm.call import CallReport
    from kb.llm.embeddings import BatchReport
    from kb.services.generation.outcome import AnswerOutcome
    from kb.services.retrieval.citations import Dropped

#: 会话标题取的是**第一问的前若干个字符**，`qa_session.title` 是 `String(255)`。
#: 截断在写侧做：留到 INSERT 才撞 MySQL 1406，报错就发生在问答落库上而不是「标题太长」上，
#: 而后者才是调用方能改的东西（`ActorContext.request_id` 同一口径）。
SESSION_TITLE_MAX_CHARS = 255

#: 一次问答回灌多少轮历史（记忆甲 L0 的读侧上限）。住在模块常量而不是 Settings：与
#: `SESSION_TITLE_MAX_CHARS` 同一理由——让基线在他机不可复现的配置项不值得开一个环境变量，
#: 而且这一枚改的是**行为**不是**取值**（抬高它 = 每一发问答的输入 token 一起涨）。
#: 它决定发多少行回应用层；「这些行装不装得进预算」由 `generation/prompt.py` 单独裁决，
#: 两处各一枚常量、各对应一个码（`history_dropped` 的成因可能是这两枚中的任意一枚）。
HISTORY_MAX_TURNS = 6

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
    request_id: str | None = None,
) -> int:
    """落用户那一行，回它的 id（SSE 的 `meta.message_id` 用的就是这个 id）。

    回 id 而不是回实体：调用方拿到的是整数，没法在响应装配期顺手读到一个枚举列上去
    （口径 2 的同一判据在另一端也成立——**别让上游有机会读不该读的东西**）。
    答案行的列由 `AnswerOutcome` 填，这一行只有正文与身份：把 `model` 之类的列在用户消息上
    写成空串，与写成 NULL 说的是两件事（`outcome.py` 口径 2），这里一律不写、走列默认。

    `request_id` 同取向：**默认 `None` 而不是必填**（0009 同批）。必填会让 18 处测试调用点
    各改一行，而「漏传」在替身级的症状只是库里多一枚 NULL——那一条已由
    `tests/test_qa_trace_persistence.py::test_the_http_wiring_passes_the_turns_request_id_to_both_writers`
    按 AST 钉在生产接线点上，比在这里多一个位置参数更挡得住改法。**别把空串当缺省**：
    `ActorContext` 在构造期就拒空串，落进库里就成了「id 是空串」这一格不存在的事实（规矩 10）。
    """
    record = QaMessage(
        tenant_id=tenant_id,
        session_id=session_id,
        ordinal=ordinal,
        role=MessageRole.USER.value,
        content=content,
        degraded_codes=[],
        citations=[],
        request_id=request_id,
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
    request_id: str | None = None,
) -> int:
    """落模型那一行：`AnswerOutcome.column_values()` 原样展开，另加本层负责的身份列。

    `**column_values()` 是**唯一的**列来源（1:1 映射由
    `tests/test_generation_outcome.py` 钉住），本层不逐列再抄一遍清单——抄的那一份会在
    加列时静默落后，而「答案账落全了没有」正是 `degraded_codes` 这类列存在的意义。
    两个 dict 的键不相交（`role` / `ordinal` / `session_id` 不在 `PRODUCED_COLUMNS` 里），
    所以展开不会互相覆盖；`tenant_id` 走参数而不是 `TenantMixin` 的默认，因为**写入路径上
    的隔离键必须是调用方显式给的那个**（规矩 14）。

    `request_id` 同样走参数而不进 `column_values()`：那一块是「模型这一跳花掉什么」的账
    （十一列，`outcome.py` 的 `PRODUCED_COLUMNS`），而请求 id 是**调用方**从身份层带来的，
    生成链根本不该知道它。键仍不相交，所以展开不会覆盖它。默认值与不传的理由见
    `record_question` 的同名参数（两处一体，由同一发 AST 用例钉）。

    返回行的 id 而不是实体，同 `record_question`。
    """
    record = QaMessage(
        tenant_id=tenant_id,
        session_id=session_id,
        ordinal=ordinal,
        role=MessageRole.ASSISTANT.value,
        request_id=request_id,
        **outcome.column_values(),
    )
    session.add(record)
    session.flush()
    touch_qa_session(session, tenant_id=tenant_id, session_id=session_id)
    return int(record.id)


def touch_qa_session(session: Session, *, tenant_id: int, session_id: int) -> None:
    """刷新 `last_message_at`。

    原话写的是「历史会话列表的排序键」，2026-12-18 读端落地时**收窄**：
    `GET /v1/qa-sessions` 排的是创建序（`id DESC`）而不是这一列——活跃序要「时间 + id」的
    复合游标才能打破并列，本仓没有时间游标先例。列仍在刷新，因为它是**将来那一格的输入**，
    而一旦停止刷新，补做活跃序时历史读数就再也回不来。判据在
    `services/qanswer/reads.py` 模块头口径五。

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


# --- 历史回灌（记忆甲 L0 的读端） ------------------------------------------


def recent_turns(
    session: Session,
    *,
    tenant_id: int,
    session_id: int,
    before_ordinal: int,
) -> tuple[PriorTurn, ...]:
    """本会话在 `before_ordinal` **之前**的问答轮，旧 → 新，最多 `HISTORY_MAX_TURNS` 轮。

    五件事各自都会静默出错，所以逐条点名：

    1. **窄读，且只取三列**（口径 2 的下半场）。`select(QaMessage)` 加载实体就会在行加载期把
       `role` 折成枚举成员：SQLite 对外部取值抛裸 `LookupError`（⇒ 用户侧 500），真 MySQL 静默
       折成空串（⇒ 零报错地配不上对）。取 `cast(role, String())` 是把脏值**带回来给我们自己判**
       ——规矩 11 要求窄读之后必须自己判，否则只是把 500 换成沉默。三列之外什么都不取：
       `degraded_codes` / `citations` 两块 JSON 装配提示时一个字都不读。
    2. **谓词带 `tenant_id`**（规矩 14）。`session_id` 今天全局唯一，所以这一格在替身级撞不上，
       但隔离键不能靠「反正撞不上」省掉——名册改写通路在册，将来会话挪租户时它就是串线。
    3. **`before_ordinal` 是严格早于，不是「靠孤儿跳过兜住」**。今天的调用点在 `record_question`
       之后、`record_answer` 之前读，本轮那一问确实因为「有问无答」而成不了轮——但那是**另一条
       规则的副作用**，不是本条的内容。按行数截或去掉谓词，在「落库之后才触发摘要」那第二个调用点
       （L1 在册）上就会把模型**刚说过**的答案当成上一轮历史喂回给它，表现是答案越答越像复读。
       显式谓词让这个函数在任何调用点都不把自己的那一轮读进历史。
    4. **降序取行、升序交回**。升序 `limit N` 会在长会话上永远只回灌**开头**几轮——用户越问越
       没有上下文，而这条 lane 的全部意义就是上下文。方向与 `build_prompt` 里丢最旧那一侧一致。
    5. **跳过孤儿答案时不留下任何状态**。那一支什么都不写（进入条件已经把 `pending` 判成 `None`，
       原先那里挂着一句恒等的 `pending = None`，已删——它让读代码的人以为这一支在复位什么）。
       承重的是「这一支走完时 `pending` 仍是空」：**连续两个答案行**（中间那一问被删）时，若它留下
       任何非空值，第二个答案就会配上一个空问题的轮次——那正是注释说要挡的形状，而单发孤儿答案
       看不见它（孤儿是最后一行时 `pending` 之后不再被任何人读，两种写法等价）。

    脏 role **抛 409**（`ConflictError`）而不是跳过或猜：那一行是谁说的我们不知道，把它当用户
    说过的话喂给模型是最坏的一支（它是模型写的）。孤儿半轮（有问无答）只**跳过**、不报错——
    那一轮显然没答完，把没发生过的结论喂进去才是问题，为无害的形状发一次 500 是另一种错。

    只 flush 由「本函数不写」保证；零提交点是口径 1。
    """
    rows = session.execute(
        select(
            QaMessage.ordinal,
            cast(QaMessage.role, String()),
            QaMessage.content,
        )
        .where(
            QaMessage.session_id == session_id,
            QaMessage.tenant_id == tenant_id,
            QaMessage.ordinal < before_ordinal,
        )
        .order_by(QaMessage.ordinal.desc())
        .limit(HISTORY_MAX_TURNS * 2)
    ).all()

    known = {MessageRole.USER.value, MessageRole.ASSISTANT.value}
    for row_ordinal, role, _content in rows:
        if role not in known:
            # 带上 ordinal：这一发是 409 而不是静默跳过（规矩 11「窄读之后必须自己判」），
            # 代价是那一会话此后每轮都失败——所以红话必须能直接指出**改哪一行**，
            # 否则运维只能逐列去库里猜。不带上正文：那是用户写的字，不进错误消息。
            #
            # 也**不带脏值**，与 `documents/reads.py` / `ingest/progress.py` / `acl/grants.py`
            # 同族（列名进 message、脏值截断进 detail）。这一位点比它们少一半：通路是 SSE 而不是
            # 信封，`detail` 在这一族**没有读者**——帧只带 `(code, message)`
            # （`api/stream.py:error_frame`），答案线程那条日志刻意「只记类型名」
            # （`api/chat.py` 的 `chat_turn_failed`）。于是「挪进 detail」在这里等于换一种静默，
            # 正解是两者都不带：坐标（本会话内的序号，调用方自己那格响应里也有）够把那一行查回来。
            raise ConflictError(f"会话消息的 role 不是已知档位：本会话序号 {row_ordinal}")

    turns: list[PriorTurn] = []
    pending: str | None = None
    for _ordinal, role, content in reversed(rows):
        if role == MessageRole.USER.value:
            # 上一问没有答案（被删、或答案行还没落）就整个丢掉：宁可少一轮上下文，
            # 也不把「问题 + 空」当成一轮喂进去——空答案会被模型读成「我上次什么都没答」。
            pending = content
            continue
        if pending is None:
            # 有答无问：那一句没有可归属的问，宁可少一轮也不编一个空问题给模型
            # （空问会被读成「用户上次没说话而我答了」，比缺一轮更坏）。这一支不写 pending，
            # 于是连续两个答案行时第二个仍是孤儿——见上面第 5 点。
            continue
        turns.append(PriorTurn(question=pending, answer=content))
        pending = None
    return tuple(turns[-HISTORY_MAX_TURNS:])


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
    "HISTORY_MAX_TURNS",
    "SESSION_TITLE_MAX_CHARS",
    "QaSinkKwargs",
    "QaSinks",
    "build_sink_callbacks",
    "load_qa_session",
    "next_ordinal",
    "open_qa_session",
    "recent_turns",
    "record_answer",
    "record_question",
    "touch_qa_session",
]
