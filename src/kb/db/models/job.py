"""任务与事件表：入库编排的持久化队列与对外广播。

为什么是两张表而不是一张：

- `ingest_job` 是「我要做的事」——内部执行计划，可以被领取、重试、取消，
  执行完就进入终态，重复执行由 dedupe_key 拦住。
- `outbox_event` 是「我已经做成的事」——事务提交后要向 Milvus / 通知侧广播的
  事实。MySQL 事务与向量库写入无法原子，只能落库后由投递器至少一次推送，
  消费方自己按 dedupe_key 幂等。

两张表的领取查询形状不同（前者按 status+run_after，后者按 status+next_retry_at），
索引分别建，不要为了省一个索引把它们合表。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, BigInteger, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from ..base import Base
from .common import BigIntPK, TenantMixin, TimestampMixin, UTCDateTime, table_args
from .enums import JobKind, JobStatus, OutboxStatus, enum_column

DEFAULT_MAX_ATTEMPTS = 3
CLAIM_TIMEOUT_SECONDS = 900
"""领取后多久未回写即视为进程崩溃，可被其他 worker 重新领取。"""


class IngestJob(TimestampMixin, TenantMixin, Base):
    """导入流水线的一个步骤。

    索引形状就是 worker 的轮询语句：`WHERE status IN (pending, running) AND
    run_after <= now() ORDER BY run_after`。缺这个索引时队列表会全表扫，
    队列越长越慢，表现为「导入莫名变慢」。
    """

    __tablename__ = "ingest_job"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(enum_column(JobKind), nullable=False)
    status: Mapped[str] = mapped_column(
        enum_column(JobStatus), nullable=False, default=JobStatus.PENDING.value
    )
    # 目标对象可空：REINDEX_ALL 这类任务不挂在单个文档上
    document_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("document.id", ondelete="SET NULL"), index=True
    )
    version_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("document_version.id", ondelete="SET NULL"), index=True
    )
    # 任务参数（分块策略、批次大小等）。执行时以快照为准，不改配置就不重跑
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False, default=dict)
    # 幂等入队键：同一版本重复点导入只排一次队
    dedupe_key: Mapped[str | None] = mapped_column(String(128), unique=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=DEFAULT_MAX_ATTEMPTS)
    # 退避与延时都靠它，不在应用侧 sleep
    run_after: Mapped[datetime | None] = mapped_column(UTCDateTime, index=True)
    # 领取者标识（进程 id）。崩溃后锁超时即可被重领，不会永久卡住队列
    locked_by: Mapped[str | None] = mapped_column(String(64))
    locked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_error: Mapped[str | None] = mapped_column(String(1024))

    __table_args__ = table_args(
        Index("ix_ingest_job_status_run_after", "status", "run_after"),
        Index("ix_ingest_job_kind_status", "kind", "status"),
    )


class OutboxEvent(TimestampMixin, TenantMixin, Base):
    """已提交事务的对外事件。投递器按 (status, next_retry_at) 领取。"""

    __tablename__ = "outbox_event"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    topic: Mapped[str] = mapped_column(String(128), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(
        enum_column(OutboxStatus), nullable=False, default=OutboxStatus.PENDING.value
    )
    dedupe_key: Mapped[str | None] = mapped_column(String(128), unique=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=DEFAULT_MAX_ATTEMPTS)
    next_retry_at: Mapped[datetime | None] = mapped_column(UTCDateTime, index=True)
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_error: Mapped[str | None] = mapped_column(String(1024))

    __table_args__ = table_args(
        Index("ix_outbox_event_status_retry", "status", "next_retry_at"),
        # 死信排查：只看某主题下投递失败的事件
        Index("ix_outbox_event_topic_status", "topic", "status"),
    )
