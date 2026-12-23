"""问答会话：会话、消息、反馈。

两处刻意的设计：

1. 模型与降级状态记在**每条消息**上，不是会话上。一次会话里可能前半段走
   正常档位、后半段熔断降级；「降级不静默」要求能从回答本身看出用了什么模型。
2. 反馈必须有实名投票人并唯一，否则同一条回答可以被刷成任意好评率，
   而这些数据将来直接进评测集与排序。

第三张表 `qa_retrieval_trace` 与前两张不同类：前两张是**状态**，它是**证据**——只追加、
永不更新、整段丢掉不影响任何一条答案。它的形状为什么照 `audit.py` 而不是照本文件另两张，
写在 `QaRetrievalTrace` 的类 docstring 里。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..base import Base
from .common import BigIntPK, TenantMixin, TimestampMixin, UTCDateTime, table_args, utc_now
from .enums import FeedbackTriage, FeedbackVote, MessageRole, SessionChannel, enum_column

COMMENT_MAX_LENGTH = 2000

#: `qa_retrieval_trace.stage` 的列宽。取 16 而不是「现在最长那枚是 8」：
#: 加长一档的名字（`reranked` → `cross_enc reranked` 一类）不该先改 DDL，
#: 而它不建索引，只受 65535 的红线约束（规矩 18 那两枚红线不互相顶替）。
#: **取值全集不在这里**——住在 `services/retrieval/trace.py:TraceStage`，理由见那个类的 docstring。
TRACE_STAGE_MAX_LENGTH = 16

#: `qa_message.request_id` 的列宽，**按数值复制**自
#: `services/agent/context.py:REQUEST_ID_MAX_CHARS`（0009 同批）。复制就会漂，而本包不 import
#: `kb.services`（依赖单向，理由见 `QaRetrievalTrace` 的类 docstring 与本文件
#: `TRACE_STAGE_MAX_LENGTH` 那句「取值全集不在这里」），所以钉它的是反射而不是注释：
#: `tests/test_agent_context.py::test_the_local_constant_matches_the_column_width`。
#: 先例是 `db/models/audit.py` 的 `String(64)`——同一枚宽度在两张表上各自逐字写死。
REQUEST_ID_MAX_LENGTH = 64


class QaSession(TimestampMixin, TenantMixin, Base):
    """一次连续问答。owner 用 owner_id 显式命名，不复用 created_by。

    形状比 `user` 表更贴本轮的新增表（步 B' 的服务端会话照这一张长：`TimestampMixin +
    TenantMixin` + 一条「按人取最近」的复合索引）。

    曾有 `external_key` 加 `(tenant_id, external_key)` 唯一约束，用来让机器人会话找回
    同一线程（那一列的 docstring 自己写明「网页会话没有外部键，留空」）。机器人入口随三家
    IM 一起作废后它**没有任何剩余生产者**，2026-12-15 由 0006 连列带约束 DROP。
    线程找回这件事回到它本来的位置：`id` 就是会话标识，界面带着它回来。
    """

    __tablename__ = "qa_session"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    channel: Mapped[str] = mapped_column(
        enum_column(SessionChannel), nullable=False, default=SessionChannel.WEB.value
    )
    owner_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("user.id", ondelete="SET NULL"), index=True
    )
    title: Mapped[str | None] = mapped_column(String(255))
    # 档位与检索范围都存快照：事后改配置不能改写历史答案的成因
    profile_id: Mapped[str | None] = mapped_column(String(64))
    kb_ids: Mapped[list[int]] = mapped_column(JSON, nullable=False, default=list)
    last_message_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    is_closed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    messages: Mapped[list[QaMessage]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        order_by="QaMessage.ordinal",
        foreign_keys="QaMessage.session_id",
    )

    __table_args__ = table_args(
        # 「我的历史会话」列表按人 + 最近活跃排序
        Index("ix_qa_session_owner_last_message", "owner_id", "last_message_at"),
    )


class QaMessage(TimestampMixin, TenantMixin, Base):
    """一条消息。用户问与模型答同表，用 role 区分。"""

    __tablename__ = "qa_message"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    session_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("qa_session.id", ondelete="CASCADE"), nullable=False, index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False, comment="会话内序号，从 0 开始")
    role: Mapped[str] = mapped_column(enum_column(MessageRole), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # 实际出图的模型名，不是请求的模型名：熔断降级后两者会不一致
    model: Mapped[str | None] = mapped_column(String(128))
    requested_model: Mapped[str | None] = mapped_column(String(128))
    is_degraded: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # 拒答时给出原因码，前端据此决定是否展示「仅列来源」的答案
    refusal_reason: Mapped[str | None] = mapped_column(String(64))
    # 降级码集合落 JSON list 而不是逗号串：库里没有「日志只吃标量」那条约束，
    # 而 `JSON_CONTAINS` 可查、`LIKE '%code%'` 不可查（会命中 `not_model_fallback`）。
    # 空集落 `[]` 不是 NULL——NULL 与「这列没写」同形，`[]` 说的是「确实一个都没有」，
    # 与 `is_degraded=False` 自洽。因此它只有 Python 侧默认值：MySQL 8.4 的 JSON 列
    # 不接受字面量 DEFAULT，`server_default` 写不了（0002 的 `node_indices` 同一事实，
    # 那一列靠可空绕开，这一列靠 NOT NULL + 无历史行绕开——qa_message 至今零生产者）。
    degraded_codes: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list, comment="降级成因码，空 list 表示一个都没有"
    )
    citations: Mapped[list[dict[str, object]]] = mapped_column(JSON, nullable=False, default=list)
    tokens_input: Mapped[int | None] = mapped_column(Integer)
    tokens_output: Mapped[int | None] = mapped_column(Integer)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    # 请求 id：把「这一条答案」缝回日志里那一发请求（路线图 §3③，0009）。它**不**属于
    # `AnswerOutcome.column_values()` 那十一列（`PRODUCED_COLUMNS`）——那一块是「模型这一跳
    # 花掉什么」的账，而本列是「谁问的、哪一次问的」，由调用方给，因此声明在它之后。
    # 可空只剩一种成因「这一行落地时还没有这一列」：写者非空由 `ActorContext.__post_init__`
    # 保证（空串与纯空白在构造期就拒），所以这里不写空串——空串会让「没有 id」与
    # 「id 是空串」同形（规矩 10）。索引是给运维那条读法用的（按日志里的 id 找回那一轮），
    # 今天没有端点用它，端点按主键直取。
    request_id: Mapped[str | None] = mapped_column(
        String(REQUEST_ID_MAX_LENGTH),
        index=True,
        comment="这一次问答的请求 id，与审计账同源；迁移前的历史行为 NULL",
    )

    session: Mapped[QaSession] = relationship(back_populates="messages")

    __table_args__ = table_args(
        UniqueConstraint("session_id", "ordinal", name="uq_qa_message_session_ordinal"),
    )


class QaRetrievalTrace(TenantMixin, Base):
    """一次问答的四档名次快照：一行 = `(message, stage, ordinal)`。

    **只追加，永不更新**——形状照 `audit.py:AuditLog`（不用 `TimestampMixin`，只有
    `created_at`，没有 `updated_at`）：这一张表里没有一次合法的 UPDATE，留一列零写者的
    `updated_at` 等于宣称「行会被改」，而它恰恰会被读成「有人回填过名次」。

    为什么是新表而不是 `qa_message` 上的一枚 JSON 列（路线图示意的第 3 条选了前者，三条理由
    在这里逐字兑现）：

    1. **列宽**：一次问答最多四档各 `TRACE_WIDTH` 行，摊进一列就是一段随榜宽线性增长的 JSON，
       而 `MySQL` 那一侧的红线是 65535 字节（规矩 18）——把「查一次问题的留痕成本」压进
       一行消息的字段里，早晚会让一次调宽变成一次截断。
    2. **可按 stage 聚合**：`group by stage` 在 JSON 列上要先把整列读回来再拆，
       而在线归因最想问的正是「这一档整体掉了多少」。
    3. **派生性**：这张表整段丢掉不影响任何一条答案——它是**证据**不是**状态**。
       这句话不是注释，`tests/test_qa_trace.py` 与 `tests/test_api_qa_trace.py` 各有一发
       断言钉它（清空全表后问答链的断言一字不变）。`AnswerOutcome.trace` 因此带
       `compare=False`（`services/generation/outcome.py` 口径 4）。

    `stage` 是普通 `VARCHAR` 而不是新 ENUM——遵迁移 0007 定案 2（新枚举一律 VARCHAR +
    取值逐字冻结），取值全集的**唯一**真值住在 `services/retrieval/trace.py:TraceStage`，
    冻结它的锚是 `tests/test_qa_trace.py::test_the_verdict_set_is_closed_and_has_no_fusion_bucket`
    那句成员集合字面量。`db/models/**` 不 import `kb.services`（依赖单向，同 `auth.py` 那句
    「那一层不能反过来 import 模型层」的反向事实），所以这里不重抄一遍取值，只钉宽度。
    """

    __tablename__ = "qa_retrieval_trace"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    #: CASCADE 是判定：一行答案被删（连同 `qa_session` 的级联）时不留悬空的归因行。
    #: 它是本表唯一的外键——`chunk_id` **刻意不建外键**（同 `AuditLog.target_id` 的理由，
    #: 只是方向相反）：分块会被重建（重新切分、重新索引），而建 trace 的那一刻要回答的是
    #: 「当时它排在第几」，chunk 行没了这个事实仍然成立。挂上外键就等于让一次重建
    #: 静默抹掉历史归因，而那张表恰恰是给「事后回看」用的。
    message_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("qa_message.id", ondelete="CASCADE"),
        nullable=False,
        comment="所属答案消息",
    )
    stage: Mapped[str] = mapped_column(
        String(TRACE_STAGE_MAX_LENGTH),
        nullable=False,
        comment="名次属于哪一档：dense / sparse / fused / reranked",
    )
    ordinal: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        comment="该档内的名次，从 1 起；位次就是该档自己的到达序，不做二次排序",
    )
    chunk_id: Mapped[int] = mapped_column(
        BigInteger, nullable=False, comment="只存 id，正文经 load_citations 回查"
    )
    #: 来自引用回查（`AnswerOutcome.citations`），不来自检索层——检索层不知道后来摘掉了谁。
    kept: Mapped[bool] = mapped_column(Boolean, nullable=False, comment="该块最终进了提示词")
    #: **档级事实落在行上**（一次榜的截断状态，同一档的每一行同值）。
    #: 没有这一列，「榜刚好记满 10 名」与「榜有 40 名而只记了前 10」在库里逐字同形，
    #: 于是「它不在榜上」会被读成「它没被召回」——那是一格假归因（规矩 10 的反面）。
    truncated: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        comment="该档有名次的行数超过留痕宽度（榜尾被截）",
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime,
        nullable=False,
        default=utc_now,
        server_default=func.now(),
        comment="落行时刻；微秒靠 ORM 默认，server_default 只到秒",
    )

    __table_args__ = table_args(
        # 首列取 `message_id` 而不是 `tenant_id`（路线图示意的唯一键把 tenant_id 排在首位）：
        # InnoDB 要求外键列是子表某条索引的**首列**，否则自动补一枚无人声明的索引。
        # 让 message_id 打头，这条唯一键就同时承担了那条外键索引，声明与库里对象数一致
        # （同 0007 口径 3 那条 `ix_user_session_user_id_tenant_id` 的算术）。
        # tenant_id 仍在键里（规矩 14）：读端与写端的谓词都带它，跨租户不可能同 message_id。
        UniqueConstraint(
            "message_id",
            "tenant_id",
            "stage",
            "ordinal",
            name="uq_qa_retrieval_trace_message_tenant_stage_ordinal",
        ),
    )


class Feedback(TimestampMixin, TenantMixin, Base):
    """对某条回答的评价。投票人实名，一人一条只能一票，改票走 upsert。"""

    __tablename__ = "feedback"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    message_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("qa_message.id", ondelete="CASCADE"), nullable=False, index=True
    )
    voter_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True
    )
    vote: Mapped[str] = mapped_column(enum_column(FeedbackVote), nullable=False)
    comment: Mapped[str | None] = mapped_column(String(COMMENT_MAX_LENGTH))
    triage: Mapped[str] = mapped_column(
        enum_column(FeedbackTriage), nullable=False, default=FeedbackTriage.NEW.value
    )
    triaged_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("user.id", ondelete="SET NULL")
    )
    triaged_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # 治理备注与分派结论，进后台展示，不混进 comment（comment 是用户原话）
    triage_note: Mapped[str | None] = mapped_column(String(COMMENT_MAX_LENGTH))

    __table_args__ = table_args(
        UniqueConstraint("message_id", "voter_id", name="uq_feedback_message_voter"),
        # 后台待处理队列：按分派状态 + 时间倒序
        Index("ix_feedback_triage_created_at", "triage", "created_at"),
    )
