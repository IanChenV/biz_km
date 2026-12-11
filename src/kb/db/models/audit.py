"""审计日志：只追加，不修改，不软删。

三个与其他表不同的地方，都是刻意的：

1. 不用 TimestampMixin——没有 updated_at 和 onupdate，任何「改审计行」的路径
   本身就是漏洞；行一旦写入就只有 created_at。
2. target_id 是字符串且不建外键。被审计的对象常常已经不存在（文档被删、用户
   离职墓碑化），外键会把审计行一起带走，等于把证据删了。
3. 不建软删列。审计不需要「隐藏」，需要的是保留期策略由运维层（分区/归档）
   处理，而不是业务层的 deleted_at。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, BigInteger, ForeignKey, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column

from ..base import Base
from .common import BigIntPK, TenantMixin, UTCDateTime, table_args

ACTION_MAX_LENGTH = 64
IP_MAX_LENGTH = 45
"""IPv6 最长表示形式（含 IPv4 映射）的长度。"""
USER_AGENT_MAX_LENGTH = 255
"""User-Agent 的存放下限。取常量而不是内联数值，是为了让**钳制方**（`api/identity.py`）
与列宽同源：抄一份数值的话，「改列宽」与「改钳制」就是两次独立编辑，而它们的失败点是
真库 INSERT 的 1406（与 `agent/context.py` 记的 R16 同族）。"""


class AuditLog(TenantMixin, Base):
    """一条审计记录：谁、在什么请求里、对什么、做了什么、结果细节。"""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    # 系统任务（同步、重算）没有操作人，此时为空
    actor_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("user.id", ondelete="SET NULL"), index=True
    )
    # 请求 id 与结构化日志对齐：一条请求可能产出多条审计行
    request_id: Mapped[str | None] = mapped_column(String(64), index=True)
    action: Mapped[str] = mapped_column(String(ACTION_MAX_LENGTH), nullable=False, index=True)
    target_type: Mapped[str | None] = mapped_column(String(ACTION_MAX_LENGTH))
    target_id: Mapped[str | None] = mapped_column(String(64))
    # 变更前后值只放必要字段：不要把整份文档塞进来，审计表会膨胀到不可查
    detail: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False, default=dict)
    ip: Mapped[str | None] = mapped_column(String(IP_MAX_LENGTH))
    user_agent: Mapped[str | None] = mapped_column(String(USER_AGENT_MAX_LENGTH))
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, server_default=func.now()
    )

    __table_args__ = table_args(
        # 合规查询的主形状：某租户某段时间内做了哪些操作
        Index("ix_audit_log_tenant_created_at", "tenant_id", "created_at"),
        Index("ix_audit_log_target", "target_type", "target_id"),
    )
