"""身份域：租户、用户、部门与闭包。

权限模型的权威源是**本项目自己维护的自建组织树**（2026-12-15 裁定：企业微信、钉钉、飞书
三家全部移出范围，登录 / 通讯录同步 / 变更回调 / 机器人入口整族作废，不是延后也不是换一家）。
本文件因此不再有任何「外部 ID」列：用户以 `(tenant_id, username)` 为业务唯一键，
部门以自增主键 + `parent_id` 成树，子树判定走 `department_closure`。

沿革要留一句，否则后来人会以为这些列是「还没做」：**曾经**的设计是 User 主档以企微 userid
为业务主键、其余平台只做登录映射（落在 `external_identity` 上），那套列名与约束已由
`migrations/versions/0006_im_layer_removed` 全部撤掉。撤的理由不是「用得少」而是
**权威源换了**——一个没有映射对象的 `platform` 列不是「暂时无值」，是概念上不存在。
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
from .auth import PASSWORD_HASH_MAX_LENGTH
from .common import BigIntPK, SoftDeleteMixin, TenantMixin, TimestampMixin, UTCDateTime, table_args
from .enums import TenantStatus, UserRole, UserStatus, enum_column

#: 两个登录标识的列宽。**提成命名常量而不是留在行内**的理由与
#: `db/models/auth.py:PASSWORD_HASH_MAX_LENGTH` 同一条：它们各有第二个消费者
#: （`api/auth.py` 的请求体上界），行内字面值会让「改了列宽」与「改了这个端点拒多长」
#: 分在两次提交里。漏改的方向是不对称的：改宽了不改闸 ⇒ 一个本可 422 的形状走到
#: `func.lower()` 比对、永不命中；改窄了不改闸 ⇒ 真库里已有的账号登不进来。
TENANT_SLUG_MAX_LENGTH = 64
USERNAME_MAX_LENGTH = 64

#: `tenant.name` 的列宽，2026-12-17 步 D' 从行内字面值提成常量。消费者是
#: `services/roster/seed.py:_checked_tenant_name`——引导 CLI 不走 pydantic，
#: 唯一能挡住「超长在真 MySQL 上是 1406 而 SQLite 静默存下」的地方就是服务层那一判。
#: 与下面那两枚同一条：渲染逐字相同，双流对拍不受影响。
TENANT_NAME_MAX_LENGTH = 128

#: 名册侧的两枚列宽，2026-12-16 步 C' 从行内字面值提成常量，消费者是
#: `services/roster/departments.py` / `services/roster/users.py` 的形状判据与
#: `api/roster.py` 的 `Body(max_length=…)`。上面那两句在这里同样成立，且多一条：
#: 这两列**没有唯一键兜着**，超长在真 MySQL 上是 1406（`Strict` 模式下报错）而在
#: SQLite 上静默存下——替身级绿、上线红的那一族。提成常量是让它只有一处可改。
#: 提常量**没有改变 DDL**（`String(128)` 与 `String(DEPARTMENT_NAME_MAX_LENGTH)` 渲染逐字
#: 相同），所以 `tests/test_migrations.py` 的双流对拍不受影响。
DEPARTMENT_NAME_MAX_LENGTH = 128
DISPLAY_NAME_MAX_LENGTH = 128


class Tenant(TimestampMixin, Base):
    """单企业阶段只有一行，但所有业务表都带 tenant_id，避免日后全量改写。"""

    __tablename__ = "tenant"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(TENANT_NAME_MAX_LENGTH), nullable=False)
    slug: Mapped[str] = mapped_column(String(TENANT_SLUG_MAX_LENGTH), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(
        enum_column(TenantStatus), nullable=False, default=TenantStatus.ACTIVE.value
    )

    __table_args__ = table_args()


class Department(TimestampMixin, TenantMixin, SoftDeleteMixin, Base):
    """部门树。parent_id 只描述直接父子，子树判定走 department_closure。

    没有 `is_partial`：那个概念说的是「外部通讯录的授权范围不足，拿回来的整棵树是残缺的」，
    必须显式标记而不能静默当空权限。自建组织树**必然完整**——它就是真相本身，
    不存在「只同步到一半」这种状态。留一列永远 False 反而读起来像「还能残缺」，
    所以按「改文档不改数据」的相反方向处理：**列删掉，判定消失**。

    2026-12-16 步 C' 起本表有第一个 ORM 写者（`services/roster/departments.py`），
    配套的 `department_closure` 同批写。**没有改名与删除的通路**：本步只交付「建」与「列」，
    所以 `parent_id` 一经写下不再变——移动一个部门要重写 O(子树 x 深度) 行闭包，
    而那一族改动今天没有用例兜着（口径写在 `rules/acl.md` 的名册一节）。
    """

    __tablename__ = "department"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    parent_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("department.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(DEPARTMENT_NAME_MAX_LENGTH), nullable=False)
    level: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    __table_args__ = table_args()


class DepartmentClosure(TenantMixin, Base):
    """闭包表：一次移动部门要重写 O(子树 x 深度) 行，但权限判定是常数级查表。

    检索链路每次都要判断「用户是否属于某部门的子树」，用递归 CTE 会把成本
    压在查询路径上；闭包表把这个成本挪到写侧（自建组织后是「管理员改一次树」，
    不再是「同步批处理」，见 `docs/progress.md` 的 P7 行）。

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
    """用户主档。手机号与邮箱只存摘要与尾号，明文不落库。

    **这张表到今天仍零生产写者**（唯一的构造点在测试工厂与 `eval_seed` 里）——步 B' 落地后
    这句话要读准：B' 给的是**读端与验端**（登录期按 `(tenant_id, username)` 窄读本行、
    验 `password_hash`），**建行与写口令的通路仍是步 C' 的建号端点与步 D' 的 CLI**。
    因此「B' 已交付」不等于「今天能登进来」：一个空的 `user` 表上所有登录都落在同句 401。
    运行期认人从此有三档（`disabled` / `trusted_headers` / `session`），前两者的口径没变。
    写口径时不要把本文件读成「谁真的进得来」——那由 `docs/api.md` 的身份章节与
    `rules/http-entry.md` 的「自建登录与服务端会话」那一节说话。

    **2026-12-16 步 C'：上面那句「零生产写者」是 B' 那一刻的现量，到这一步换了口径。**
    第一个写者是 `services/roster/users.py`（建号写 `username` / `password_hash` / `display_name`
    与 `role` 默认档；改档写 `role` / `status` / `left_at` / `primary_dept_id`），
    成员关系那一半住在同包的 `memberships.py`。**建行有写者了，`password_hash` 仍然可能为空**——
    上面那段「有账号无凭据是合法中间态」没有作废：`services/roster` 建的每一个号都带口令，
    而库里 B' 之前就在的那些行不带。所以「今天能登进来」仍然不等于「能登进来的是谁」，
    判据在 `rules/http-entry.md`，不在这段注释。

    **2026-12-17 步 D' 让上面那句「步 D' 的 CLI」从期货变成现量，并给写者名单添第二枚**：
    `services/roster/seed.py` 是**库里第一行 `user`** 的写者，也是第一行 `tenant` 的唯一写者
    （判据 `grep -rn "Tenant[(]" src/kb/` 现量 2 处而其中一处是类声明）。
    **括号写成字符类是有原因的**：写成裸 `Tenant` 再加一个开括号，那条 grep 会抓到本句自己，
    于是这句报「2 处」的话在写下的当场返回 3——规矩 25 那族「散文举出自己排除的形状」在这里
    多一种形状：**引用的模式串本身就是它要数的那个串**。也别改成反斜杠转义，
    本机 grep 是 ugrep 7.8.4，用反斜杠逃括号那种写法当场报 `mismatched ( )` 而不是返回 0。

    `password_hash` 那一列的口径不变：引导建的号仍带口令，与 C' 那句「建的每一个号都带口令」
    一致；差别只在通路——`seed.py` 不走任何角色闸。
    所以「有账号无凭据」这一合法中间态今天**只能由历史行或手工写库造出**，
    两条生产通路（建号端点、引导 CLI）都写不出它。
    """

    __tablename__ = "user"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    #: 登录标识。`(tenant_id, username)` 就是登录唯一键（`uq_user_tenant_username`），
    #: 自建后不再有「外部 userid 才是权威业务键」那一层——那条唯一键已随 0006 撤掉。
    #:
    #: **这一列在两个引擎上不是同一个等值语义**：MySQL 侧 `utf8mb4_0900_ai_ci` 折叠大小写与
    #: 重音（`'Alice' = 'alice'` 为真），SQLite 默认区分。所以 `Alice` 与 `alice` 在真库上是
    #: 同一个账号、在替身级用例里可以是两行——不显式处理的下场是「测试绿、上线撞 1062」。
    #: 裁决是**按不区分大小写说话**（与生产库一致，也让改名不能靠换大小写绕过唯一键）：
    #: 登录查询两侧套 `func.lower()`，写侧的拒绝留给那条唯一键本身。
    #: 口径与判据见 `rules/http-entry.md` 的「自建登录与服务端会话」那一节，
    #: 真库读数在 `tests/test_auth_mysql.py`。
    username: Mapped[str] = mapped_column(String(USERNAME_MAX_LENGTH), nullable=False)
    #: 口令的自描述 scrypt 串（`core/credentials.py` 定义串形，列宽同源在 `db/models/auth.py`）。
    #:
    #: **可空是判定不是缺口**：库里已经有的 user 行没有口令，而写下口令的通路是步 D' 的 CLI
    #: （`processes/bootstrap.py`）与步 C' 的建号端点——B' 落的是「怎么验」，不是「谁写」。
    #: 因此「有账号无凭据」是合法中间态，判据是**登录期同句 401**（与「用户名不存在」「口令错」
    #: 逐字同形），而不是给这一列加 `NOT NULL` 把已有的行挡在建表期。
    #: 反过来的写法要付两笔代价：一枚 `NOT NULL` 列让 0007 在**有历史行的库**上直接失败，
    #: 而「没有凭据所以拒绝这个人存在」会把一个运维中间态说成一条账号事实。
    #:
    #: 明文口令、可逆密文、以及任何「先加密着备用」的形态在本列都不存在——
    #: 与 `phone_digest` 同取向：库里没有「看到就能用」的东西。
    password_hash: Mapped[str | None] = mapped_column(String(PASSWORD_HASH_MAX_LENGTH))
    display_name: Mapped[str | None] = mapped_column(String(DISPLAY_NAME_MAX_LENGTH))
    primary_dept_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("department.id", ondelete="SET NULL")
    )
    role: Mapped[str] = mapped_column(
        enum_column(UserRole), nullable=False, default=UserRole.MEMBER.value
    )
    status: Mapped[str] = mapped_column(
        enum_column(UserStatus), nullable=False, default=UserStatus.ACTIVE.value
    )
    phone_digest: Mapped[str | None] = mapped_column(String(64), index=True)
    phone_last4: Mapped[str | None] = mapped_column(String(4))
    email_digest: Mapped[str | None] = mapped_column(String(64), index=True)
    avatar_url: Mapped[str | None] = mapped_column(String(512))
    # naive UTC + 微秒精度，全库时间列只有一个类型，见 common.UTCDateTime
    # 没有 synced_at：那一列记的是「上一次从外部通讯录刷新的时刻」，而自建名册不是刷新出来的，
    # 是写出来的。写侧的时间戳已经在 `TimestampMixin.updated_at` 里，不需要第二个同义列。
    left_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    departments: Mapped[list[DepartmentMembership]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )

    __table_args__ = table_args(
        UniqueConstraint("tenant_id", "username", name="uq_user_tenant_username"),
    )


class DepartmentMembership(TimestampMixin, Base):
    """用户与部门的多对多关系：一人可在多个部门，但只有一个主部门（`user.primary_dept_id`）。

    「多部门 + 单主部门」这个形状是从外部通讯录继承下来的，自建后**保留**：档位基线按主部门
    算，兼职靠成员关系补可见性，两件事分开才有「调岗」这种可解释的动作。
    """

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


# 这里**曾经**有 `class ExternalIdentity`（`platform / corp_id / external_user_id / union_id`
# 四列加一条 `(platform, tenant_id, corp_id, external_user_id)` 唯一约束），作用是把三家 IM 的
# 账号映射回同一个 User 主档。2026-12-15 三家整族作废后它没有任何映射对象，已由
# `migrations/versions/0006_im_layer_removed` 连表带约束一起 DROP。
#
# 留这段注释而不是什么都不留，是因为 `uq_external_identity_scope` 曾是**全库最宽的唯一索引
# （四列）**，`rules/migrations.md` 那批被钉死的算术按它算过一版；删表要连带的重算写在
# `docs/progress/p7-round2.md` 的 A'-2 一节。
