"""身份域：租户、用户、部门闭包、外部平台身份映射。

权限模型的权威源是企业微信通讯录（企微/钉钉/飞书都不提供企业内全量文档 ACL），
因此 User 主档以企微 userid 为业务主键，其它平台只做登录映射，落在
external_identity 上。两条已核实的外部约束直接体现在列设计上：

- 通讯录同步 secret 与基础应用 secret 返回的字段不同（前者自 2022-08-15 起只回
  userid 不回姓名），因此 display_name 允许缺失，不能当作必填来源。
- union_id 无法跨平台合并，所以它只在 (platform, corp_id) 内唯一，不建全局唯一约束。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..base import Base
from .common import BigIntPK, SoftDeleteMixin, TenantMixin, TimestampMixin, UTCDateTime, table_args
from .enums import IdentitySource, Platform, TenantStatus, UserRole, UserStatus, enum_column

ROOT_DEPARTMENT_EXTERNAL_ID = 1
"""企微与钉钉的根部门 ID 是 1，飞书是 0；同步层负责换算，库里不假设。"""


class Tenant(TimestampMixin, Base):
    """单企业阶段只有一行，但所有业务表都带 tenant_id，避免日后全量改写。"""

    __tablename__ = "tenant"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    slug: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(
        enum_column(TenantStatus), nullable=False, default=TenantStatus.ACTIVE.value
    )
    # 企业自建应用的 corpid，多租户下与 tenant 一一对应
    wecom_corp_id: Mapped[str | None] = mapped_column(String(64))

    __table_args__ = table_args()


class Department(TimestampMixin, TenantMixin, SoftDeleteMixin, Base):
    """部门树。parent_id 只描述直接父子，子树判定走 department_closure。"""

    __tablename__ = "department"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    external_dept_id: Mapped[int] = mapped_column(
        BigInteger, nullable=False, comment="通讯录侧部门 ID；企微/钉钉根部门为 1，飞书为 0"
    )
    parent_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("department.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    level: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # 通讯录授权范围不足时整棵树是残缺的，必须显式标记而不是静默当空权限
    is_partial: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, comment="该子树是否因授权范围不全而残缺"
    )

    __table_args__ = table_args(
        UniqueConstraint("tenant_id", "external_dept_id", name="uq_department_tenant_external"),
    )


class DepartmentClosure(TenantMixin, Base):
    """闭包表：一次移动部门要重写 O(子树 x 深度) 行，但权限判定是常数级查表。

    检索链路每次都要判断「用户是否属于某部门的子树」，用递归 CTE 会把成本
    压在查询路径上；闭包表把这个成本挪到同步侧。

    tenant_id 在图边上看似冗余，但「整租户重算闭包」与「按租户清理」都不该
    为了拿隔离键去 join department，因此仍显式携带。
    """

    __tablename__ = "department_closure"

    ancestor_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("department.id", ondelete="CASCADE"), primary_key=True
    )
    descendant_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("department.id", ondelete="CASCADE"), primary_key=True
    )
    depth: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    __table_args__ = table_args(
        # 主键已保证 (ancestor, descendant) 唯一；单独索引 descendant 供反向查
        Index("ix_department_closure_descendant_id", "descendant_id"),
    )


class User(TimestampMixin, TenantMixin, SoftDeleteMixin, Base):
    """用户主档。手机号与邮箱只存摘要与尾号，明文不落库。"""

    __tablename__ = "user"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(128))
    # 权威源：企微 userid（通讯录 secret 返回的字段）
    wecom_userid: Mapped[str | None] = mapped_column(String(64))
    primary_dept_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("department.id", ondelete="SET NULL")
    )
    role: Mapped[str] = mapped_column(
        enum_column(UserRole), nullable=False, default=UserRole.MEMBER.value
    )
    status: Mapped[str] = mapped_column(
        enum_column(UserStatus), nullable=False, default=UserStatus.ACTIVE.value
    )
    source: Mapped[str] = mapped_column(
        enum_column(IdentitySource), nullable=False, default=IdentitySource.WECOM.value
    )
    phone_digest: Mapped[str | None] = mapped_column(String(64), index=True)
    phone_last4: Mapped[str | None] = mapped_column(String(4))
    email_digest: Mapped[str | None] = mapped_column(String(64), index=True)
    avatar_url: Mapped[str | None] = mapped_column(String(512))
    # naive UTC + 微秒精度，全库时间列只有一个类型，见 common.UTCDateTime
    synced_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    left_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    departments: Mapped[list[DepartmentMembership]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )

    __table_args__ = table_args(
        UniqueConstraint("tenant_id", "username", name="uq_user_tenant_username"),
        UniqueConstraint("tenant_id", "wecom_userid", name="uq_user_tenant_wecom_userid"),
    )


class DepartmentMembership(TimestampMixin, Base):
    """用户与部门的多对多关系（企微允许多部门，但只有一个主部门）。"""

    __tablename__ = "department_membership"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True
    )
    department_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("department.id", ondelete="CASCADE"), nullable=False, index=True
    )
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    user: Mapped[User] = relationship(back_populates="departments")

    __table_args__ = table_args(
        UniqueConstraint("user_id", "department_id", name="uq_membership_user_department"),
    )


class ExternalIdentity(TimestampMixin, TenantMixin, Base):
    """钉钉/飞书/企微的身份映射。不改变 User 主档，只提供「同一个外部账号是谁」。"""

    __tablename__ = "external_identity"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    platform: Mapped[str] = mapped_column(enum_column(Platform), nullable=False)
    corp_id: Mapped[str] = mapped_column(String(64), nullable=False)
    external_user_id: Mapped[str] = mapped_column(String(128), nullable=False)
    # 跨平台不可合并，只在 (platform, corp_id) 内唯一
    union_id: Mapped[str | None] = mapped_column(String(128))
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True
    )

    __table_args__ = table_args(
        UniqueConstraint(
            "platform",
            "tenant_id",
            "corp_id",
            "external_user_id",
            name="uq_external_identity_scope",
        ),
    )
