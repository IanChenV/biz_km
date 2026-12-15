"""权限域：声明式授权与物化后的生效授权集。

判定逻辑本身只存在于 `services/acl`，这里只提供两张形状不同的表：

- `acl_grant` 是人写的意图：这个文档额外授权给某用户/部门/标签。
- `document_acl` 是机器算的结果：把 acl_level + acl_grant 展开成一张扁平的
  (主体类型, 主体标识) 集合。检索时只做集合相交，不在查询路径上重算规则。
- `label` / `label_assignment` 是标签的主体本身与**归属**。归属端必须存在：
  只有 acl_grant 的 label 而没有 label_assignment，等于「授权给一个没人持有的
  主体」，那些文档会对所有人不可见——不报错，只是查不到，比报错更难发现。

**主体存符号，不存展开结果**（这条决定了重算的触发范围）：
document_acl 里放 `department:12`，而不是该部门下的每一个用户。用户侧的主体集合
在查询时由闭包表展开（我 ∈ 哪些部门的子树）。于是：

- 部门移动、用户调岗、标签改归属 → **不触碰** document_acl 与向量库，只让查询期
  缓存失效。组织树变动不会引起 Milvus 重写，这是本设计最主要的好处。
- 只有文档侧事实变化（acl_level、归属部门、授权增删）才需要重算并同步向量库。

粒度刻意停在**文档级**，不做分块级：权限来源是自建组织树与导入时的标签，两者都是
文档级概念，分块之间没有权限差异。做成 chunk_acl 会让物化表行数膨胀 N 倍，
且 Milvus 侧每行仍然要携带同一个主体集合。
"""

from __future__ import annotations

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..base import Base
from .common import (
    BigIntPK,
    OwnedMixin,
    SoftDeleteMixin,
    TenantMixin,
    TimestampMixin,
    table_args,
)
from .enums import AclSource, PrincipalType, enum_column

# 列型是字符串只有两个理由：`everyone` 的占位标识是 `*`，以及 (主体类型, 主体标识) 两列要
# 能进同一个复合唯一索引。**内容**上 user / department / label 一律是十进制数值 id——闸门在
# `services/acl/principals.principal_ref`，它在拼串处就把 slug 与全角数字拒掉，因为一个召不回
# 的串不报错，只让那篇文档对所有人静默失踪。宽度按「类型名 + 冒号 + id」留余量
PRINCIPAL_REF_MAX_LENGTH = 128

EVERYONE_REF = "*"
"""PrincipalType.EVERYONE 的占位标识，避免 NULL 参与唯一约束与索引比较。"""

GRANT_REASON_MAX_LENGTH = 255
"""`acl_grant.reason` 的列宽，**授权写侧的两道闸共读这一个数**。

住在模型侧而不是 `services/acl/grants.py`：列宽是 schema 事实，`api/acl.py` 的 pydantic
`max_length` 与服务层的判据都必须跟着它，两边各写一份 255 就是两个真值来源——把列放宽到 512
而端点仍挡 255，症状是「客户端按文档传 300 字一直 422」，而库里明明装得下。
`tests/test_api_docs.py` 拍不到这个（它只拍字段名集合）。
"""


class AclGrant(TimestampMixin, TenantMixin, OwnedMixin, Base):
    """导入时或后台里显式添加的授权。created_by 即授权人。"""

    __tablename__ = "acl_grant"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("document.id", ondelete="CASCADE"), nullable=False, index=True
    )
    principal_type: Mapped[str] = mapped_column(enum_column(PrincipalType), nullable=False)
    principal_ref: Mapped[str] = mapped_column(
        String(PRINCIPAL_REF_MAX_LENGTH),
        nullable=False,
        comment="user/department/label 一律存数值 id，everyone 存 '*'；"
        "存 slug 会让改名等于悄悄收权，见 services/acl/principals",
    )
    # 授权理由要留痕：半年后「为什么他能看」必须有答案，否则只能靠猜或全量收权。
    # 列**可空**是给历史与导入通路的口子；后台写端点要求非空，判据在 services/acl/grants.py。
    reason: Mapped[str | None] = mapped_column(String(GRANT_REASON_MAX_LENGTH))

    __table_args__ = table_args(
        UniqueConstraint(
            "document_id", "principal_type", "principal_ref", name="uq_acl_grant_document_principal"
        ),
    )


class DocumentAcl(TimestampMixin, TenantMixin, Base):
    """生效授权集：`acl_grant` 与文档事实的**投影**，由 ACL_RECOMPUTE 作业逐文档对齐重建。

    写入点只有 `services/acl/materialize.materialize_document_acl` 一处（`tests/
    test_acl_layer_boundaries.py` 按构造调用挡第二处）。不是「整批 delete + reinsert」而是按
    `(主体类型, 主体标识)` 对齐：缺的插、多的删、只有来源变的走 UPDATE——于是 `id` 与
    `created_at` 留得住，审计答得出「这条授权何时建立」。

    绕过 materialize 直写本表是**可达的**（没有数据库层约束挡着），后果不是报错而是下一轮重算
    把那行收掉——所以「手工补一行授权」在这套口径下不成立，要授权就写 `acl_grant` 再排队重算。
    """

    __tablename__ = "document_acl"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("document.id", ondelete="CASCADE"), nullable=False, index=True
    )
    principal_type: Mapped[str] = mapped_column(enum_column(PrincipalType), nullable=False)
    principal_ref: Mapped[str] = mapped_column(String(PRINCIPAL_REF_MAX_LENGTH), nullable=False)
    # 来源记的是「这条主体**为什么**在集合里」，不是「这一行归谁管」：重算的对齐写不按 source
    # 分批删（`services/acl/materialize.py`），档位调整后显式授权盖住基线的那一行会留成 grant，
    # 于是「改了 acl_level 顺手撤掉管理员单开的一条」不再可能。想撤权请删 `acl_grant` 行。
    source: Mapped[str] = mapped_column(
        enum_column(AclSource), nullable=False, default=AclSource.LEVEL.value
    )

    __table_args__ = table_args(
        UniqueConstraint(
            "document_id",
            "principal_type",
            "principal_ref",
            name="uq_document_acl_document_principal",
        ),
        # 反向查询：某人能看到哪些文档 / 离职时批量收权，都是这个形状
        Index("ix_document_acl_tenant_principal", "tenant_id", "principal_type", "principal_ref"),
    )


class Label(TimestampMixin, TenantMixin, SoftDeleteMixin, Base):
    """授权用的标签主体。

    归属由后台管理员维护（P6）：标签是本系统自己的实体，不是外部系统的镜像。
    2026-12-15 之前这里的理由是「企微/钉钉/飞书的企业成员标签能力不足以支撑按标签授权」——
    三家整族作废后结论不变而**依据换了**：外部账号到主体的映射（`external_identity`）已随
    `0006_im_layer_removed` 撤掉，不再有任何外部标识能落到 `principal_ref` 上，
    所以这件事从「三家都不够强」变成「结构性没有通路」。
    slug 只为 URL 与展示稳定，进 principal_ref 的一律是 id。
    """

    __tablename__ = "label"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    slug: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str | None] = mapped_column(String(255))

    assignments: Mapped[list[LabelAssignment]] = relationship(
        back_populates="label", cascade="all, delete-orphan"
    )

    __table_args__ = table_args(
        UniqueConstraint("tenant_id", "slug", name="uq_label_tenant_slug"),
    )


class LabelAssignment(TimestampMixin, TenantMixin, Base):
    """标签归属：打在**人**上或打在**部门**上，二选一。

    打在部门上表示「该部门子树内的人都持有」，展开走 department_closure，
    因此这里不预先展开成用户行——一次部门移动会重写大量归属行，而符号化存储
    不需要。约束用两个可空外键 + CHECK，而不是 (target_type, target_id) 的
    多态列：多态列没有外键，删除用户后留下悬空归属，判定时按「谁都不持有」
    处理看似安全，实则让管理员在后台看到一条永远不生效的授权。
    """

    __tablename__ = "label_assignment"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    label_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("label.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("user.id", ondelete="CASCADE")
    )
    department_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("department.id", ondelete="CASCADE")
    )

    label: Mapped[Label] = relationship(back_populates="assignments")

    __table_args__ = table_args(
        # 命名约定是 ck_%(table_name)s_%(constraint_name)s，所以这里只给语义片段，
        # 写全名会变成 ck_label_assignment_ck_label_assignment_... 这种双前缀
        CheckConstraint(
            "(user_id IS NULL) <> (department_id IS NULL)",
            name="exactly_one_target",
        ),
        # MySQL 的唯一索引允许多个 NULL，正好让「同一标签的部门归属」不受限制
        UniqueConstraint("label_id", "user_id", name="uq_label_assignment_user"),
        UniqueConstraint("label_id", "department_id", name="uq_label_assignment_department"),
        Index("ix_label_assignment_department_id", "department_id"),
    )
