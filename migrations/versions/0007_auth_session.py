"""自建登录落库：`user_session` 一张表，加 `user.password_hash` 一列

Revision ID: 0007_auth_session
Revises: 0006_im_layer_removed
Create Date: 2026-12-16

2026-12-15 裁定三家 IM 整族作废、全走自建组织；本文件兑现那次裁定腾空的**权限来源**那一半：
「进来的 user id 已可信」这个假设第一次有了兑现方（`api/auth.py` 发凭据、`api/identity.py`
的 `session` 档读凭据）。它与 `db/models/auth.py` + `db/models/identity.py` 的同批改动是一对
——`tests/test_migrations.py` 的两条 DDL 流离线比对让「删代码不删 schema」与「建 schema 不建代码」
两个方向都当场红，所以评审本文件要连着看那两个模型文件。

口径按「写错会静默出错」排序：

1. **`password_hash` 可空，且这里没有回填这一步。** 需要「先 UPDATE 再收窄」的是**收窄成非空**
   那一族（`rules/migrations.md` 记过次序）；本列直接以可空落地，被拒的写法是 `nullable=False`：
   库里已经有的 `user` 行没有口令，非空会让 0007 在**有历史行的库**上直接失败——而那正是它
   第一次落到真实部署时面对的形状。「有账号无凭据」是合法的中间态，写下口令的通路属步 D'
   （CLI 冷启动）与步 C'（建号端点），判据是登录期同句 401，不是建表期的约束。
2. **`revoke_reason` 是普通 `VARCHAR(32)` 而不是新 ENUM。** 这条不是省事，是**不扩比对射程**：
   `tests/test_migrations.py::test_no_enum_column_moves_a_live_value`（2026-12-15 步 A'-1b 立的）
   沿整条链按**声明序**读每一枚 ENUM 列，新增一枚就把「只能末尾追加」这条约束永久套在一个
   只有三档、且没有任何地方对它做集合运算的列上。取值逐字冻结在 `db/models/auth.py` 的常量里。
3. **外键 `user_id` 的索引由声明的那条复合索引承担。** `ix_user_session_user_id_tenant_id`
   以 `user_id` **打头**，InnoDB 因此直接复用它做外键索引，不再自动建单列的那一枚。
   若写成 `tenant_id` 打头，功能完全相同而库里多出一枚无人声明的索引——
   `rules/migrations.md` 那笔「外键 31 = 11 自动 + 20 被兜住」的算术会在没人动它的时候漂一格，
   而那批算术本轮已经为「自动索引点名清单」重算过一次（步 A'-3a）。**这条形状在离线比对里看不见**
   （两侧都是「声明了这条索引」），只有真库 `information_schema.statistics` 读得回来。
4. **本文件零 ENUM 改动**，因此 A'-1b 那三条链闸应当一字不动地仍绿；它们若红，说明本文件
   写出了第 2 条明令避免的形状，或折叠器对新表的某种语句不认——那是量具的洞，不是本步的判据。
5. **`downgrade` 只有 `drop_table` + `drop_column`，不给被删表单独 `drop_index`。**
   同 0006 口径 3：`DROP TABLE` 自带索引与约束，显式去摘外键列上那条被复用的复合索引会撞 1553
   （`Cannot drop index ...: needed in a foreign key constraint`）。顺序上也**不需要**先摘
   `uq_user_session_token_digest`：它是**单列**唯一，`DROP TABLE` 连表一起带走；
   0006 那句「先显式摘约束」针对的是 `(tenant_id, X)` 复合唯一被 `DROP COLUMN` 劈开那一族。
6. **不 import `kb.*`**（与 0001–0006 同一条纪律）：迁移里引用活枚举 / 活常量等于让「今天代码里
   有什么」改写历史。本文件因此把 `VARCHAR` 宽度与 `DATETIME(6)` 形状逐字写死。
7. **`created_at` / `updated_at` 的 `server_default` 必须写，且时间类型必须是 `DATETIME(6)`。**
   同 `TimestampMixin` 那条理由（MySQL 的 `DEFAULT (now())` 只到秒，同秒写入的行会失去排序依据），
   也同 0006 downgrade 的 `_datetime()`——写成裸 `sa.DateTime()` 在 MySQL 上退化成秒精度，
   而离线比对看不见（它两侧都渲染同一个错形状）。

库形状的连带账（**本文件落地即过期，读数待真库现量**）：`tests/test_migrations_mysql.py`
与 `tests/test_mainline_stack_server.py` 各冻结了一份「head 之后的表数 / 列数」字面量
（同一对数字的两处副本），此前是 **21 张表 / 245 列**（含 `alembic_version`）。
按声明形状推，head 挪到 0007 后应当是 **22 张表 / 255 列**（新表 10 列，`user` 加 1 列）——
这句是**推出来的**，不是量出来的，按口径 3 一样以真库 `information_schema` 现量为准。
`alembic_version` 那一列随 head 变成 `0007_auth_session`，两处字面量同批改。

真实 MySQL 8.4 复核：**未跑**。本轮的读端用例是 `tests/test_auth_mysql.py`（scratch 库，
默认 skip），它量的是摘要唯一键、用户名大小写折叠、`DATETIME(6)` 与 UTC 口径、批量撤销回读；
本文件的双流比对与 downgrade 对称性由 `tests/test_migrations.py` 覆盖（替身级，两引擎 DDL 文本）。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import mysql

from alembic import op

revision: str = "0007_auth_session"
down_revision: str | None = "0006_im_layer_removed"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _datetime() -> sa.DateTime:
    """naive UTC + 微秒，全库时间列只有一个类型（口径 7）。"""
    return sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql")


def upgrade() -> None:
    op.add_column(
        "user",
        sa.Column("password_hash", sa.String(length=255), nullable=True),
    )

    op.create_table(
        "user_session",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("token_digest", sa.String(length=64), nullable=False),
        sa.Column("csrf_token", sa.String(length=64), nullable=False),
        sa.Column("expires_at", _datetime(), nullable=False),
        sa.Column("revoked_at", _datetime(), nullable=True),
        sa.Column("revoke_reason", sa.String(length=32), nullable=True),
        sa.Column("created_at", _datetime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", _datetime(), server_default=sa.text("now()"), nullable=False),
        sa.Column(
            "tenant_id",
            sa.BigInteger(),
            nullable=False,
            comment="租户隔离键；单企业阶段恒为 1，暂不建外键",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["user.id"], name=op.f("fk_user_session_user_id_user"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_session")),
        sa.UniqueConstraint("token_digest", name="uq_user_session_token_digest"),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
        mysql_engine="InnoDB",
    )
    op.create_index(
        "ix_user_session_user_id_tenant_id",
        "user_session",
        ["user_id", "tenant_id", "id"],
        unique=False,
    )
    op.create_index(op.f("ix_user_session_tenant_id"), "user_session", ["tenant_id"], unique=False)


def downgrade() -> None:
    # 口径 5：不给 user_session 单独 drop_index / drop_constraint，DROP TABLE 自带。
    op.drop_table("user_session")
    op.drop_column("user", "password_hash")
