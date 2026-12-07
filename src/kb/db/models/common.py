"""表公共基元：主键类型、时间列、租户列与 MySQL 表参数。

三个容易写错、且写错后不报错的点：

1. 时间统一 naive UTC。MySQL 的 DATETIME 不带时区，`DateTime(timezone=True)`
   只是声明，落库时区信息丢失；如果应用侧写入带 tz 的对象，aiomysql 会按连接
   会话时区换算，多副本时区不一致就会错位。所以统一 `utc_now()` 产出 naive UTC。
2. 排序规则必须全局一致。join 列 collation 不同会让索引静默失效（全表扫，
   不报错），因此所有表统一 utf8mb4 / utf8mb4_0900_ai_ci。
3. tenant_id 是隔离键，不建外键。单企业阶段它恒为 1，建 FK 只会把建表顺序
   和迁移脚本绑死；真正的归属关系（kb/document/version/chunk）才建 FK。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, ForeignKey, Integer, func
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column

# SQLite 不接受 BIGINT 自增主键；本机无 Docker 时用 SQLite 校验 schema 与关系
BigIntPK = BigInteger().with_variant(Integer, "sqlite")

# MySQL 侧精度到微秒：同一秒内导入多个分块时排序依赖它
UTCDateTime = DateTime().with_variant(DATETIME(fsp=6), "mysql")

MYSQL_TABLE_KWARGS: dict[str, Any] = {
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_0900_ai_ci",
    "mysql_engine": "InnoDB",
}


def utc_now() -> datetime:
    """naive UTC，与 UTCDateTime 的存储口径一致。"""
    return datetime.now(UTC).replace(tzinfo=None)


def table_args(*constraints: Any) -> tuple[Any, ...]:
    """把约束与 MySQL 表参数拼成 __table_args__ 期望的形状（不改传入对象）。"""
    return (*constraints, dict(MYSQL_TABLE_KWARGS))


class TimestampMixin:
    """created_at / updated_at。updated_at 由 ORM onupdate 维护，不依赖触发器。

    两个默认值缺一不可：`server_default` 让 DDL 和绕过 ORM 的写入有兜底，`default`
    才提供微秒。MySQL 的 `DEFAULT (now())` 只到秒，写进 DATETIME(6) 恒为 `.000000`
    （本机 MySQL 8.4 实测 `MICROSECOND(created_at)=0`），同秒批量写入的行会失去排序依据。
    """

    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=utc_now, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime,
        nullable=False,
        default=utc_now,
        server_default=func.now(),
        onupdate=utc_now,
    )


class TenantMixin:
    """隔离键。所有业务表都带，检索与后台列表一律显式带上它过滤。"""

    tenant_id: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        index=True,
        comment="租户隔离键；单企业阶段恒为 1，暂不建外键",
    )


class SoftDeleteMixin:
    """墓碑删除：权限重算需要知道「曾经存在」的行，硬删会丢审计线索。"""

    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class OwnedMixin:
    """创建人归属，用于审计与「我上传的文档」列表。"""

    created_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("user.id", ondelete="SET NULL"), nullable=True
    )
