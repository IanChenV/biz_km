r"""`qa_retrieval_trace` 的写者与读者：一次问答的四档名次快照。

`records.py` 是 `qa_message` 的写者，本模块是它**旁证**的写者。两件事分文件的理由不是行数：
`records.py` 写的行是**状态**（答案本身，读不到就等于丢了），本模块写的行是**证据**
（整段丢掉，那条答案一字不变）。路线图示意 §3② 把这条写成了「必须能用一条断言证明」，
兑现的是 `tests/test_qa_trace_persistence.py` 里那句「清空本表之后问答链的断言全绿」。

七条会静默出错的口径，按「写错谁会看不见」排序：

1. **只 flush，不 commit。** 本模块唯一的写者调用点站在 `api/chat.py:_settle_turn` 那次
   **既有**提交之前（`record_answer` 之后、`session.commit()` 之前）。在这里出现 `commit()`
   就是第四个提交点，而问答流式端点那一格从 P6 起就是一枚**显式裁决**（硬规矩 5）——
   配额表按数量钉，不由本模块的需求放宽。判据是 AST：
   `tests/test_qa_trace_persistence.py::test_the_trace_writer_opens_no_transaction_of_its_own`。
2. **榜为 `None` 时写零行，且不写占位行。** 于是「没有榜」（agent 那条链，它压根不产榜）与
   「交了一张空榜」（固定管线召回为空）在**落库层面同形**——都是零行。这句话是射程声明，
   不是缺陷：两者在 `qa_message` 上分得开（后者带 `refusal_reason=no_relevant_sources`），
   而分得开的那个位置才是该读的地方。**别为了消掉这个同形去写占位行**——那会让
   「榜是空的」变成「榜上有一行且那行是假的」，是更坏的一种。
3. **`kept` 取自 `AnswerOutcome.citations`，不取自检索层。** 检索层不知道自己后来被摘掉谁
   （引用回查会因权限、索引漂移、预算整段撤掉一些块），而 `kept` 说的是「最终进了提示词」。
   取检索层的 `chunks` 会让 `kept` 恒真——那一列当场失去意义，而它是归因判定链唯一可靠的一侧。
   连带一条结构事实：`kept` 是**块**的属性而不是「某一档的一格」，所以一枚进了提示词的块在
   它有行数的每一档上都标真；不变式落在**块**上——凡 `kept=True` 的块必出现在 `reranked` 档里
   （钉它的用例
   `tests/test_qa_trace_persistence.py::test_a_kept_row_is_always_inside_the_reranked_board`），
   它同时是「`kept` 没被写成别的榜」的探针。
4. **本模块不写正文，也不读正文。** 落的只有 id 与名次（`stage` / `ordinal` / `chunk_id` /
   `kept` / `truncated`）。标题与段落走 `services/retrieval/citations.py:load_citations`
   的回查通路——那条已经存在，且在权限闸后面。把正文复制进归因表等于**开第二个泄露面**
   （本表没有 ACL 谓词，只有 owner 谓词），并把 MySQL 65535 的列宽红线变成日常风险。
   判据是 AST：写侧的 ORM 构造参数集合逐字钉死，见
   `tests/test_qa_trace_persistence.py::test_the_written_columns_are_exactly_the_board_shape`。
5. **档级事实 `truncated` 落在每一行上，读回时取该档第一行。** 同一档同值是写侧不变式
   （一个 `StageRanking` 只出一个 `truncated`），库里出现冲突只能来自绕过本模块的写入。
   「取第一行」而不是「取 any」是判定：把冲突收敛成真是拿读端替写端编一个结论（规矩 10）。
6. **归属谓词按 `message_id` 走 join，且**不判 `role`**。四种读不到（消息不存在 / 跨租户 /
   别人的 / 那是问题行）一律同一句 `NotFoundError`——分开报就把这枚端点做成
   「某个 message_id 属于谁 / 是哪一类」的存在性预言机（与 `reads.py:_require_own_session`
   同一族）。**不判 `role` 是同一个理由的下半场**：若问题行报 404 而答案行报 200 空榜，
   这两者本身就是「这是问题还是答案」的读数，而那不该由一枚按 id 直取的门读出来。
   `role` 是枚举列，本模块连 WHERE 都不必写它——不读就同时避开规矩 11 那两种坏法。
7. **归属那次窄读顺带取回 `request_id`，且原样交出 `None`。** 榜只认 `message_id`，
   日志只认 `request_id`，两侧没有对方的坐标——缺这一格，「10 分钟定位」就得先按时刻猜
   库里哪一行对应日志里那一发。它不进榜的键集、不做默认值兜底：`None` 说的是
   「这一行落地时还没有这一列」（迁移前的历史行），翻成空串就是无中生有（规矩 10）。
   取它排在归属判定**之内**而不是另发一次读：同一条 `SELECT` 已经锁定了那一行的租户与主人，
   再读一次就是给同一行开两个可能不一致的读数。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy import select

from kb.core.errors import NotFoundError
from kb.db.models import QaMessage, QaRetrievalTrace, QaSession
from kb.db.models.common import BIGINT_SIGNED_MAX
from kb.services.retrieval.trace import RetrievalTrace, TraceStage
from kb.workers.checks import require_positive_id

if TYPE_CHECKING:
    from collections.abc import Iterable

    from sqlalchemy.orm import Session

    from kb.services.generation.outcome import AnswerOutcome

#: 一次问答最多落这么多行（四档各 `TRACE_WIDTH`）。它不是配置，是**上界**：
#: 读端按它挡「这张榜比规矩允许的宽」那种库外写入，而不是挡正常读数。
_TRACE_ROW_CEILING = len(TraceStage) * RetrievalTrace().width

_MESSAGE_MISSING = "消息不存在"
"""四种读不到共用的一句。与 `reads.py` 那句「会话不存在」同族同规：分开发话就是发预言机。"""


def record_retrieval_trace(
    session: Session,
    *,
    tenant_id: int,
    message_id: int,
    outcome: AnswerOutcome,
) -> int:
    """把一次问答的四档名次落成行；回落了几行（**不是我方数出来的行数，不是判定**）。

    返回值只用于观测与断言，不参与任何判定——判定要看库里有没有那些行，而这里既不回读也不
    该回读：同一个事务里回读自己刚 flush 的行读不到任何东西（`records.py` 口径 3 那笔
    「不信 rowcount」的账在这里以「根本不拿它当证据」的方式结掉）。

    `message_id` 必须是**答案行**的 id：榜解释的是「这一条答案凭什么这么答」，挂在问题行上
    等于把证据接到一个还没有答案的坐标上。调用点（`api/chat.py`）手里同时有两个 id，
    因此这一枚是必填关键字参数而不是从 `outcome` 里推——推不出来。

    榜为 `None` 直接回 0，不碰 session（口径 2）。空榜同样落 0 行，
    因为 `RetrievalTrace.entries()` 对空档**不产出**条目——不是这里额外判空的。
    """
    trace = outcome.trace
    if trace is None:
        return 0

    kept: frozenset[int] = frozenset(citation.chunk_id for citation in outcome.citations)
    rows = [
        QaRetrievalTrace(
            tenant_id=tenant_id,
            message_id=message_id,
            stage=stage,
            ordinal=ordinal,
            chunk_id=chunk_id,
            kept=chunk_id in kept,
            truncated=truncated,
        )
        for stage, ordinal, chunk_id, truncated in trace.entries()
    ]
    if not rows:
        return 0
    session.add_all(rows)
    session.flush()
    return len(rows)


@dataclass(frozen=True, slots=True)
class TraceEntry:
    """榜上的一格。刻意不含标题与正文（口径 4）。"""

    ordinal: int
    chunk_id: int
    kept: bool


@dataclass(frozen=True, slots=True)
class TraceStageView:
    """一档榜。`entries` 的次序就是 `ordinal` 的次序——位次是本档的到达序，不做二次排序。"""

    stage: str
    truncated: bool
    entries: tuple[TraceEntry, ...]


@dataclass(frozen=True, slots=True)
class TraceReading:
    """一条答案的归因读数。

    `request_id` 取自归属那一次窄读，不另发一次查询（口径 7）。`None` 只说一件事
    「这一行落地时还没有那一列」——它**不**说「这不是问答链产的行」，那一格在 `role` 上而本层不读。

    `stages` 为空元组说的是「这一条没有榜可出示」，与「榜是空的」同形（口径 2）。
    档的次序恒为 `TraceStage` 的声明序（dense → sparse → fused → reranked），
    库里缺哪档就没有哪一档——补一个空档等于宣称「这一档跑过而里面一个都没有」，
    那是编造（`retrieval/trace.py` 模块 docstring 第 4 条同一句话在读侧的翻版）。
    """

    message_id: int
    request_id: str | None
    stages: tuple[TraceStageView, ...]


def read_retrieval_trace(
    session: Session,
    *,
    tenant_id: int,
    owner_id: int,
    message_id: int,
) -> TraceReading:
    """按消息 id 取那张榜，且只取**本人**那条答案的。

    先判归属再读榜（口径 6）：谓词把 `qa_message` 与 `qa_session` 一起过，跨租户与别人的
    消息都落进同一句 `NotFoundError`。这一步**不加载实体**——只取 `qa_message` 的两个标量列
    （`id` 与 `request_id`，口径 7），于是 `role` 那枚枚举列根本不过行（`records.py` 口径 2
    的同一判据）。

    榜本身走窄列读取：本表无枚举列（`stage` 是 `VARCHAR`，0008 口径 3），所以整实体读今天
    不会炸，但仍不这么写——响应只用到五格，把 ORM 实体交给上层等于给将来任何
    「顺手多读一列」留门（`reads.py` 口径三那句「别让上游有机会读不该读的东西」）。
    """
    require_positive_id("tenant_id", tenant_id)
    require_positive_id("owner_id", owner_id)
    if isinstance(message_id, bool) or not isinstance(message_id, int):
        # 非整数是我方装配错，不是用户的输入：它在 pydantic 之前就该被挡住，
        # 走到这里说明调用点传错了类型（规矩 21 ⇒ 生产侧 500 + 日志，不折成 404）
        raise ValueError(f"message_id 必须是整数（收到 {message_id!r}）")
    if not 1 <= message_id <= BIGINT_SIGNED_MAX:
        # 越界整数不可能是任何一行的主键（`audit/reads.py:_plausible_id` 同一判据）：
        # 绑进谓词在 SQLite 上会于驱动层抛 OverflowError（⇒ 500），在真 MySQL 上匹配空集，
        # 两种下场都不是「没有这一条」。所以先判掉，落进与跨租户**同一句** 404。
        raise NotFoundError(_MESSAGE_MISSING)

    owned = session.execute(
        select(QaMessage.id, QaMessage.request_id)
        .join(
            QaSession,
            (QaSession.id == QaMessage.session_id) & (QaSession.tenant_id == QaMessage.tenant_id),
        )
        .where(
            QaMessage.id == message_id,
            QaMessage.tenant_id == tenant_id,
            QaSession.owner_id == owner_id,
        )
        .limit(1)
    ).first()
    if owned is None:
        raise NotFoundError(_MESSAGE_MISSING)
    # `owned[0]`（那一行的 id）与入参 `message_id` 恒等，故不取；取的是 `owned[1]`——
    # 「谁问的、哪一次问的」只有这一行知道，而它不在榜上（口径 7）。
    row_request_id: str | None = owned[1]

    rows = session.execute(
        select(
            QaRetrievalTrace.stage,
            QaRetrievalTrace.ordinal,
            QaRetrievalTrace.chunk_id,
            QaRetrievalTrace.kept,
            QaRetrievalTrace.truncated,
        )
        .where(
            QaRetrievalTrace.message_id == message_id,
            QaRetrievalTrace.tenant_id == tenant_id,
        )
        .order_by(QaRetrievalTrace.stage, QaRetrievalTrace.ordinal)
        .limit(_TRACE_ROW_CEILING + 1)
    ).all()
    if len(rows) > _TRACE_ROW_CEILING:
        # 超上界只可能是绕过写侧的库外写入。静默截断会被当成「榜本来就短」（规矩 12 那一族），
        # 所以报错——它同时是「今天这张表的行数还落在榜宽这件事管得到范围内」的读数。
        raise AssertionError(
            f"消息 {message_id} 的归因行超过 {len(rows)} 条，超出四档各"
            f" {RetrievalTrace().width} 行的上界：库里有人绕过了写侧"
        )

    return TraceReading(message_id=message_id, request_id=row_request_id, stages=_group(rows))


def _group(rows: Iterable[tuple[str, int, int, bool, bool]]) -> tuple[TraceStageView, ...]:
    """按档聚拢，档序取 `TraceStage` 声明序。

    SQL 按 `stage` 字面量排过一遍（那是字母序：dense / fused / reranked / sparse），
    与本模块对外的承诺（到达序）不同，所以这里按声明序重排。**不在 `TraceStage` 里的值
    原样交出去**并排在已知档之后：这是回显读，判派归界面（`reads.py` 口径三同一条），
    在此抛错会让一整张榜因为一格脏值而彻底读不到。
    """
    by_stage: dict[str, list[TraceEntry]] = {}
    truncated_by_stage: dict[str, bool] = {}
    for stage, ordinal, chunk_id, kept, truncated in rows:
        by_stage.setdefault(stage, []).append(
            TraceEntry(ordinal=ordinal, chunk_id=chunk_id, kept=kept)
        )
        # 口径 5：同档同值是写侧不变式，冲突时取第一行而不是收敛成真
        truncated_by_stage.setdefault(stage, truncated)

    known = [stage.value for stage in TraceStage]
    ordered = [*known, *(stage for stage in by_stage if stage not in known)]
    return tuple(
        TraceStageView(
            stage=stage,
            truncated=truncated_by_stage.get(stage, False),
            entries=tuple(by_stage[stage]),
        )
        for stage in ordered
        if stage in by_stage
    )


__all__ = [
    "TraceEntry",
    "TraceReading",
    "TraceStageView",
    "read_retrieval_trace",
    "record_retrieval_trace",
]
