"""IM 层残留全清：一张表、八列、三枚唯一约束、一枚枚举末尾值

Revision ID: 0006_im_layer_removed
Revises: 0005_job_rejected_status
Create Date: 2026-12-15

2026-12-15 用户裁定「企业微信、钉钉、飞书都不要了」「全走自建组织」，三家 IM 的登录、通讯录同步、
变更回调、机器人入口**整族作废**（不是延后、不是换一家）。本文件清的是那次裁定留下的 schema 残留：
`external_identity` 这张外部账号映射表整张撤掉，八个「从外部系统抄回来的」列撤掉，
以及 `document.source` 里那个机器人档位在**声明序末尾**因此可以摘掉。

它与 `db/models/` 的同批改动是一对，不是两件独立的事：`tests/test_migrations.py` 的两条 DDL 流
离线比对让「删代码不删 schema」结构上不存在（模型侧不再声明而迁移侧仍建，红在「多出来」那一侧；
反过来也红）。所以评审本文件时要连着看 `db/models/identity.py` 与 `db/models/enums.py`。

清单（upgrade 的方向就是删）：

- 表：`external_identity`（连带它的 `uq_external_identity_scope`、两条外键、两条索引）。
- 列：`tenant.wecom_corp_id`、`user.wecom_userid`、`user.synced_at`、`user.source`、
  `department.external_dept_id`、`department.is_partial`、`qa_session.external_key`、
  `knowledge_base.is_default`。
- 约束：`uq_user_tenant_wecom_userid`、`uq_department_tenant_external`、
  `uq_qa_session_tenant_external_key`。
- 枚举取值：`documentsource` 摘掉末尾的 `robot`（`SessionChannel.ROBOT` **不动**，见口径 5）。

口径按「写错会静默出错」排序：

1. **零回填，且这里不需要回填。** 与「先 UPDATE 再收窄」那套次序无关——那句属于**收窄成一档留着**
   的岔口（`user.source` 曾考虑保留成恒真列），本文件走的是整列 DROP，被删的列不再存在于任何
   后续语句里，回填没有对象。真正的数据风险只有一处，见口径 4。
2. **三枚唯一约束必须先显式摘，再删列。** 这不是格式要求而是 MySQL 的一条沉默语义：
   `ALTER TABLE ... DROP COLUMN` 会把该列从索引里摘掉而**不删索引本身**（只剩它一列时才连带删）。
   这三枚都是 `(tenant_id, X)` 的复合唯一，于是漏写 `drop_constraint` 的下场是库里留下
   `UNIQUE(tenant_id)`——「一个租户只能有一个用户 / 一个部门 / 一个会话」，写第二行撞 1062。
   它不在本文件的双流比对射程内（比对两侧都是「这条约束不存在」，逐字符相等），只在真库上现形，
   所以 2026-12-15 的真库复核专门量了它。**顺序也是内容**：`drop_constraint` 排在 `drop_column`
   之前由 `test_downgrade_undoes_everything_the_upgrade_creates` 的对称断言核对，但两侧的**先后**
   今天没有闸，靠本条与 review。
3. **`external_identity` 整表 DROP，不给它单独写 `drop_index` / `drop_constraint`。**
   `DROP TABLE` 自带索引与约束，显式去摘外键列上唯一的那个索引会撞 1553
   （`Cannot drop index ...: needed in a foreign key constraint`，`rules/migrations.md` 记过这一族，
   0004 是同一条）。这条离线文本比对看不见——语句本身合法——只在真库执行时炸。
   顺带一笔：这张表的 `uq_external_identity_scope` 是 `rules/migrations.md` 那句「全库最宽索引
   （四列）」的指代对象，本文件撤掉它之后那句算术与那句「最宽」都要重算（属步 A'-3 的文档面）。
4. **`documentsource` 摘的是末尾值，安全条件是「库里没有 `robot` 行」，而这件事必须先清点。**
   摘末尾不动任何存活取值的序号（`upload=1 / manual=2` 原地不变），这是它**能**摘的理由，
   与 `tests/test_migrations.py::test_no_enum_column_moves_a_live_value` 的前缀链一致。
   但收窄允许域在**有历史行**时的下场是分模式的：strict（本库 `sql_mode` 含 `STRICT_TRANS_TABLES`）
   下那条 ALTER 撞 1265 而失败；非严格模式下它**静默把那一行折成空串**——空串不等于任何一档，
   正是 CLAUDE.md 规矩 11 那一族，且这次是 upgrade 方向，不是 0005 那种「降级才炸」。
   今天生产 `document` 表里 `robot` 零写者（`docs/api.md` 那句「后两档今天零写者」），所以两条
   下场都落不到现有部署上；**但这句只在开发库上成立**，真上线前这一列要先 `count(*)` 一次。
   downgrade 侧同样不先删行：库里存在 `robot` 行时反向那条 MODIFY 会把它抹成空串（非 strict）
   或撞 1265（strict），与 0005 第 6 条同一取舍——**故意不做「悄悄洗数据」**。
5. **`SessionChannel.ROBOT` 留在原地。** 它与 `DocumentSource.ROBOT` 同族（都是「机器人」）而答案
   相反：`SessionChannel = (web, robot, api)`，`robot` 在**中间**，摘它会把 `api` 的序号从 2 前移
   成 1，而 MySQL 的 ENUM 落库存的是序号，于是已入库的 `api` 会话读出来就成了 `robot`。
   判据是**声明序里的位置**，不是「还有没有人用」。钉它的是
   `tests/test_migrations.py::test_no_enum_column_moves_a_live_value`（两侧同改也红，
   因为它比对的是沿链的互为前缀而不是等价文本）。
6. **两版取值集合逐字冻结在本文件里，不 import `kb.*`**（与 0001–0005 同一条纪律）。理由与 0005
   第 2 条同形：引用活枚举等于让「今天代码里有哪些成员」改写历史。
7. **必须重述 `NOT NULL`，且 `type_` 与 `existing_type` 两个都给。** 同 0005 第 4 条：MySQL 的
   `MODIFY` 是整列定义替换而不是补丁，不写 `NOT NULL` 就静默放宽成可空；那两个 kwarg 是冗余的
   保险而不是各有分工（四发变异量过这件事，读数在 `docs/archive/p7-round1.md.2026-12-15.md`）。
   `document.source` 今天没有列注释（模型没声明），所以本文件不需要重述 `COMMENT`；
   给这一列加注释的下一位必须同时把它加进这里，否则 `upgrade head` 之后注释静默消失。
8. **`0006` 这个号在本轮换过一次内容。** 它原先是 `0006_job_contact_sync_kind`（给 `JobKind`
   追加 `contact_sync`），随那次交付一起作废并**删档**而非补一枚撤销迁移——三条独立证明取交集：
   主栈 `kb` 库的 `alembic_version` 停在 `0001`、`ingest_job.kind` 的 ENUM 定义里连 `contact_sync`
   的字符都不存在且该表零行、那个提交从未推送。所以复用是干净的，但**按号段推断历史会读成
   「0006 加过一个 job kind」**，这句沿革因此写在这里而不是只写在台账里。

生成方式：手写，与 0002–0005 同一条理由（`migrations/env.py` 在 import 期反射真实 MySQL，
本机不一定有跑着的库）。与模型的一致性由 `tests/test_migrations.py` 的两条 DDL 流离线比对把关；
本 revision 让折叠器第一次认 `DROP TABLE` 这一形——净效果是「这张表在 head 之后不存在」，
所以迁移侧为它建的 CREATE TABLE 与索引一并从比对里摘掉，模型侧仍只拿自己声明的那批表去比
（模型若还声明它，比对立刻红在「模型有而迁移没有」那一侧，方向不对称是刻意的）。

真实 MySQL 8.4 复核：**已跑**（2026-12-15，scratch 库 `kb_p7r2`，量具 `tests/test_migrations_mysql.py`
六发；逐条读数与变异复验在 `docs/progress/p7-round2.md` 的步 A'-2 那一节）。四件都有下场：

- **口径 2 那条沉默语义确认没有兑现**：全库扫唯一索引，**没有任何一张表留下 `UNIQUE(tenant_id)`**。
  判据是 `test_no_unique_index_is_left_alone_on_tenant_id`，它扫的是全库而不是那三张表。
  反向的一对着陆：`user` 除主键外只剩 `uq_user_tenant_username (tenant_id, username)`，逐字还在
  （`test_the_dropped_constraint_leaves_the_surviving_keys`）。
- **口径 3 的 1553 没有出现**：`external_identity` 整表 `DROP TABLE` 一次通过，upgrade 全程零报错。
  这一件没有独立断言，由「库能升到 head」承担。
- **`alembic check` 报 no new operations**：升完 head 之后反射库面与模型 `Base.metadata` 合流
  （`test_the_migrated_database_matches_the_model_metadata`）。
- **`downgrade base` 走干净**：库里只剩 `alembic_version`，随后 `upgrade head` 复绿
  （`test_downgrade_to_base_empties_the_database`，因此本档对指定库是破坏性的）。

head 之后的库形状现量：**21 张表 / 245 列**（含 `alembic_version`；仅模型表 20 / 244）、
**31 个外键**（此前 32，差的那一条是 `fk_external_identity_user_id_user`）、
`information_schema.statistics` 出行 135 而 `count(distinct table_name, index_name)` 106。
两枚「机器人」的相反裁决在库里读得回来：`document.source` 是 `enum('upload','manual')`，
`qa_session.channel` 仍是 `enum('web','robot','api')`（`information_schema.columns.column_type`，
服务端解析后的定义串，见 `test_the_enum_columns_kept_and_narrowed_read_back`）。

**仍未量的两件**，别把上面的读数读宽：(a) 序号稳定性——scratch 库的 `document` 零行，
「摘末尾不动存活取值序号」在这里是由**形状推出来的**，不是拿历史行验出来的；
(b) 口径 4 那句「有历史行时 strict 撞 1265 / 非 strict 折空串」同样只在有行的库上才量得到。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import mysql

from alembic import op

revision: str = "0006_im_layer_removed"
down_revision: str | None = "0005_job_rejected_status"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: `document.source` 摘值前后的两版取值，逐字冻结（口径 6）。
_PREVIOUS_SOURCE = ("upload", "manual", "robot")
_MANUAL_SOURCE = ("upload", "manual")


def _enum(values: tuple[str, ...]) -> sa.Enum:
    """与 `enum_column` 同形：落库存 value，不建命名类型（`name=None`）。"""
    return sa.Enum(*values, name=None, native_enum=True)


def _datetime() -> sa.DateTime:
    """0001 那两批时间列的形状：MySQL 侧 `DATETIME(6)`，其余方言裸 `DATETIME`。

    downgrade 要按**原形状**加回来，写成 `sa.DateTime()` 会在 MySQL 上退化成秒精度——
    那是 0001 从未有过的库，而离线比对看不见（它比的是 upgrade 侧）。
    """
    return sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql")


def upgrade() -> None:
    # --- user：三列 + 一枚复合唯一（口径 2 的先摘后删）-----------------------
    op.drop_constraint("uq_user_tenant_wecom_userid", "user", type_="unique")
    op.drop_column("user", "wecom_userid")
    op.drop_column("user", "synced_at")
    # 整列撤掉而不是收窄成 `ENUM('manual')`：留一个恒真的列读起来像「还有第二种来源」，
    # 而那正是已经作废的说法（用户裁定的「全走自建组织」）。
    op.drop_column("user", "source")

    # --- tenant / department / qa_session / knowledge_base ------------------
    op.drop_column("tenant", "wecom_corp_id")

    op.drop_constraint("uq_department_tenant_external", "department", type_="unique")
    op.drop_column("department", "external_dept_id")
    # `is_partial` 的语义是「授权范围不全导致整棵子树残缺」——自建组织树必然完整，
    # 这个概念不再存在，留成「永远 False」反而是给下一位读代码的人一个假旋钮。
    op.drop_column("department", "is_partial")

    op.drop_constraint("uq_qa_session_tenant_external_key", "qa_session", type_="unique")
    op.drop_column("qa_session", "external_key")

    op.drop_column("knowledge_base", "is_default")

    # --- document.source 摘末尾值（口径 4、7）------------------------------
    op.alter_column(
        "document",
        "source",
        existing_type=_enum(_PREVIOUS_SOURCE),
        type_=_enum(_MANUAL_SOURCE),
        existing_nullable=False,
        nullable=False,
    )

    # --- 外部账号映射整表（口径 3：不给它单独 drop_index / drop_constraint）--
    op.drop_table("external_identity")


def downgrade() -> None:
    op.create_table(
        "external_identity",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), autoincrement=True, nullable=False),
        sa.Column("platform", sa.Enum("wecom", "dingtalk", "feishu", name="platform"), nullable=False),
        sa.Column("corp_id", sa.String(length=64), nullable=False),
        sa.Column("external_user_id", sa.String(length=128), nullable=False),
        sa.Column("union_id", sa.String(length=128), nullable=True),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("created_at", _datetime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", _datetime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("tenant_id", sa.BigInteger(), nullable=False, comment="租户隔离键；单企业阶段恒为 1，暂不建外键"),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"], name=op.f("fk_external_identity_user_id_user"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_external_identity")),
        sa.UniqueConstraint("platform", "tenant_id", "corp_id", "external_user_id", name="uq_external_identity_scope"),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
        mysql_engine="InnoDB",
    )
    op.create_index(op.f("ix_external_identity_tenant_id"), "external_identity", ["tenant_id"], unique=False)
    op.create_index(op.f("ix_external_identity_user_id"), "external_identity", ["user_id"], unique=False)

    op.alter_column(
        "document",
        "source",
        existing_type=_enum(_MANUAL_SOURCE),
        type_=_enum(_PREVIOUS_SOURCE),
        existing_nullable=False,
        nullable=False,
    )

    op.add_column("knowledge_base", sa.Column("is_default", sa.Boolean(), nullable=False))

    op.add_column("qa_session", sa.Column("external_key", sa.String(length=128), nullable=True))
    op.create_unique_constraint(
        "uq_qa_session_tenant_external_key", "qa_session", ["tenant_id", "external_key"]
    )

    op.add_column(
        "department",
        sa.Column(
            "is_partial",
            sa.Boolean(),
            nullable=False,
            comment="该子树是否因授权范围不全而残缺",
        ),
    )
    op.add_column(
        "department",
        sa.Column(
            "external_dept_id",
            sa.BigInteger(),
            nullable=False,
            comment="通讯录侧部门 ID；企微/钉钉根部门为 1，飞书为 0",
        ),
    )
    op.create_unique_constraint(
        "uq_department_tenant_external", "department", ["tenant_id", "external_dept_id"]
    )

    op.add_column("tenant", sa.Column("wecom_corp_id", sa.String(length=64), nullable=True))

    op.add_column(
        "user",
        sa.Column("source", sa.Enum("wecom", "manual", name="identitysource"), nullable=False),
    )
    op.add_column("user", sa.Column("synced_at", _datetime(), nullable=True))
    op.add_column("user", sa.Column("wecom_userid", sa.String(length=64), nullable=True))
    op.create_unique_constraint("uq_user_tenant_wecom_userid", "user", ["tenant_id", "wecom_userid"])
