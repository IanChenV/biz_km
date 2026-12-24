"""任务与事件表：入库编排的持久化队列与对外广播。

为什么是两张表而不是一张：

- `ingest_job` 是「我要做的事」——内部执行计划，可以被领取、重试、取消，
  执行完就进入终态，重复执行由 dedupe_key 拦住。
- `outbox_event` 是「我已经做成的事」——事务提交后要向 Milvus / 通知侧广播的
  事实。MySQL 事务与向量库写入无法原子，只能落库后由投递器至少一次推送，
  消费方自己按 dedupe_key 幂等。

两张表的领取查询形状不同（前者按 status+run_after，后者按 status+next_retry_at），
索引分别建，不要为了省一个索引把它们合表。

两张表的 `dedupe_key` 都是 **(tenant_id, dedupe_key) 唯一**，不是全库唯一（0003 之前是）。
键由调用方拼，而调用方手里只有本租户的 id——全库唯一等于让 A 租户的键决定 B 租户的行：
`services/acl/recompute.dedupe_key` 这类键看着安全（内嵌全局唯一的 document_id），
但名册侧的键内嵌的是 `username` 一类的**登录标识**——`(tenant_id, username)` 才是唯一键，
`username` 本身不全局唯一（`db/models/identity.py`），撞上就是跨租户取回别人的行。
谓词侧的同一条口径写在 `workers/queue.py`。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from ..base import Base
from .common import BigIntPK, TenantMixin, TimestampMixin, UTCDateTime, table_args
from .enums import JobKind, JobStatus, OutboxStatus, enum_column

DEFAULT_MAX_ATTEMPTS = 3
CLAIM_TIMEOUT_SECONDS = 900
"""领取后多久未回写即视为进程崩溃，可被其他 worker 重新领取。"""

REQUEST_ID_MAX_LENGTH = 64
"""`ingest_job.request_id` 的列宽，**按数值复制**自
`services/agent/context.py:REQUEST_ID_MAX_CHARS`（与 `db/models/qa.py` 同一处来源、同一个理由：
那一侧是写入方的上界，这一侧是列宽，两者必须同数）。由 `tests/test_agent_context.py` 反射核对。
"""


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
    # 幂等入队键：同一版本重复点导入只排一次队。作用域是**本租户**，见下面的唯一约束
    dedupe_key: Mapped[str | None] = mapped_column(String(128))
    # 排这一条作业的请求 id，与审计账同源（0010）。**摆在 dedupe_key 之后是判定**：这两列都由
    # 调用方给、都不参与 worker 的领取判定，而下面那一整块 attempts→last_error 是「跑起来之后
    # 发生了什么」的账——把归因坐标塞进那一块会让人以为它也是执行状态的一格。
    # 列在 0010 才出现，迁移侧只能 ADD COLUMN 追加到物理末尾，与这里的声明序分叉是**预期**：
    # 位置由 `tests/test_migrations.py` 的折叠器放宽，定义不放宽（理由与 0009 逐字相同）。
    request_id: Mapped[str | None] = mapped_column(
        String(REQUEST_ID_MAX_LENGTH),
        index=True,
        comment="排这一条作业的请求 id，与审计账同源；0010 之前的历史行为 NULL",
    )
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
        # 键的作用域必须是租户，不是全库：键由调用方拼（`parse-{version_id}` 一类整数），
        # 而 `version_id` 在租户内唯一才是它的本意。只按 dedupe_key 建全局唯一，A 租户排过的
        # 键会让 B 租户要么**取回 A 那一行**（入队成了空操作，且拿别人的 payload 去跑），
        # 要么撞成 IntegrityError。NULL 仍不参与去重（MySQL 唯一索引容纳多个 NULL）
        UniqueConstraint("tenant_id", "dedupe_key", name="uq_ingest_job_tenant_dedupe_key"),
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
    # 幂等键，作用域同样是本租户（见模块 docstring 与 IngestJob 上那条唯一约束的理由）
    dedupe_key: Mapped[str | None] = mapped_column(String(128))
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=DEFAULT_MAX_ATTEMPTS)
    next_retry_at: Mapped[datetime | None] = mapped_column(UTCDateTime, index=True)
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_error: Mapped[str | None] = mapped_column(String(1024))

    __table_args__ = table_args(
        Index("ix_outbox_event_status_retry", "status", "next_retry_at"),
        # 死信排查：只看某主题下投递失败的事件
        Index("ix_outbox_event_topic_status", "topic", "status"),
        UniqueConstraint("tenant_id", "dedupe_key", name="uq_outbox_event_tenant_dedupe_key"),
    )
