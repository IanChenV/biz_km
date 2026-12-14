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

#: MySQL 有符号 64 位的上界，也就是 `BigIntPK` 那一列能装下的最大 id。
#:
#: 它与本模块的关系是「生产者与校验者读同一句话」（同 `require_naive_utc` 的理由）：
#: 凡是让**外部给的** id 进 `WHERE id == :v` 的地方都要挡在它之前，不是因为越界值会
#: 「匹配不到」（那确实匹配不到），而是因为**绑定参数本身**在驱动层就炸——
#: 2026-12-12 本机实测：SQLite 递 `2**70` 抛 `OverflowError: Python int too large to
#: convert to SQLite INTEGER`，从 `cursor.execute` 抛出，我们的 `errors.py` 只映射
#: `AppError` ⇒ 用户侧一个查不到原因的 500。**真 MySQL 那半边未验**（本机没有可达实例）：
#: 按 pymysql 的客户端拼串形态推测会落进 SQL 字面量、由服务端报越界或无匹配，但那是推测，
#: 未验项写在 `docs/progress/p6-round2.md` 的未验清单。无论哪种都不该是 500，
#: 所以这里的闸与 SQLite 侧实测同值。
#:
#: 两个消费者：`api/identity.py`（身份头）与 `api/documents.py`（表单里的 `kb_id`）。
#: 判据写成 `le=` / `value >` 而不是截断或取模——一个装不进列的 id 就是不存在，
#: 把它折叠成另一个值是编造。
BIGINT_SIGNED_MAX = 9_223_372_036_854_775_807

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


def require_naive_utc(value: datetime, name: str) -> datetime:
    """naive UTC 才收。tz-aware 的入参是调用方的 bug，不是用户的输入。

    守卫放在这里（紧挨 `utc_now` 与 `UTCDateTime`）而不是某个调用层，是因为**生产者与校验者
    必须读同一句话**：这一列怎么存，入参就得怎么给。分开放迟早分叉——`workers/checks.py`
    先写过一份，`services/indexing` 要用时面临三个选择（import worker 层、抄第三份、
    悄悄少校验），前两个都破坏分层，第三个会写错时间。现在 worker 层从这儿 re-export。

    不「顺手 `value.replace(tzinfo=None)`」：一个 aware 入参说明上游已经混了两套时钟，
    把它洗成 naive 就是把故障藏起来。`now()` 取的是**会话时区**（实测把 MySQL 会话设成
    `+08:00` 后立刻偏移 8 小时），所以偏移 8 小时的租约在元数据上完全看不出来。

    抛 `ValueError` 而非 `AppError`：那是我们代码的形状 bug，不该伪装成一次 4xx。
    """
    if not isinstance(value, datetime):
        raise ValueError(f"{name} 必须是 datetime（收到 {type(value).__name__}）")
    if value.tzinfo is not None:
        raise ValueError(
            f"{name} 必须是 naive UTC（收到带时区的 {value.isoformat()}），"
            "这一层的时间列按裸 UTC 存储，不做任何时区换算"
        )
    return value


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
