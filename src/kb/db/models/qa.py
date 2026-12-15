"""问答会话：会话、消息、反馈。

两处刻意的设计：

1. 模型与降级状态记在**每条消息**上，不是会话上。一次会话里可能前半段走
   正常档位、后半段熔断降级；「降级不静默」要求能从回答本身看出用了什么模型。
2. 反馈必须有实名投票人并唯一，否则同一条回答可以被刷成任意好评率，
   而这些数据将来直接进评测集与排序。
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
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..base import Base
from .common import BigIntPK, TenantMixin, TimestampMixin, UTCDateTime, table_args
from .enums import FeedbackTriage, FeedbackVote, MessageRole, SessionChannel, enum_column

COMMENT_MAX_LENGTH = 2000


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

    session: Mapped[QaSession] = relationship(back_populates="messages")

    __table_args__ = table_args(
        UniqueConstraint("session_id", "ordinal", name="uq_qa_message_session_ordinal"),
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
