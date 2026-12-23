"""在线归因落库：新表 `qa_retrieval_trace`（一次问答的四档名次快照）

Revision ID: 0008_qa_retrieval_trace
Revises: 0007_auth_session
Create Date: 2026-12-23

它与 `db/models/qa.py:QaRetrievalTrace` 是同批的一对——`tests/test_migrations.py` 的两条 DDL 流
离线比对让「建 schema 不建代码」与「删代码不删 schema」两个方向都当场红，所以评审本文件要连着
看那个模型类。表侧的三条选型（新表而非 `qa_message` 的 JSON 列）逐字写在 `QaRetrievalTrace`
的类 docstring 里，本文件只记**迁移这一侧**才会踩到的东西，口径仍按「写错会静默出错」排序。

1. **唯一键首列取 `message_id`，不取 `tenant_id`。** 路线图给的骨架是
   `(tenant_id, message_id, stage, ordinal)`；那样功能相同而库里多一枚无人声明的索引——
   InnoDB 要求外键列是子表某条索引的**首列**，否则自动补一枚单列索引兜住
   `fk_qa_retrieval_trace_message_id_qa_message`。让 `message_id` 打头，这条唯一键同时承担
   那条外键索引（同 0007 口径 3 那句 `ix_user_session_user_id_tenant_id` 的算术）。
   `tenant_id` 仍在键里（规矩 14：谓词必须带 tenant，隔离键不能只靠上层拼）。
   **这条形状在离线比对里看不见**（两侧都声明了同一条唯一键），只有真库
   `information_schema.statistics` 里点名 `fk_%` 索引才读得回来。
2. **不建 `ix_qa_trace_msg (tenant_id, message_id)`。** 骨架里给了它，但它是上一条唯一键的
   **严格前缀**的超集——`message_id` 打头的那条已经能服务「按消息取整张榜」这一唯一读形状
   （读端谓词恒带 `tenant_id`，而它落在唯一键第二位，前缀仍能用于过滤）。留着它就是零收益的
   第二枚索引，且会让「声明的索引数」与「库里的索引数」分叉一格（口径 1 同一族）。
3. **`stage` 是 `VARCHAR(16)` 而不是新 ENUM，本文件零 ENUM 改动。** 同 0007 口径 2：新增一枚
   ENUM 就把「只能末尾追加」永久套在一个只有四档、且没有任何地方对它做集合运算的列上，而
   `test_no_enum_column_moves_a_live_value` 沿整条链按声明序读每一枚 ENUM 列。取值全集的
   唯一真值住在 `services/retrieval/trace.py:TraceStage`（迁移不 import `kb.*`，见口径 6，
   所以这里只钉宽度）。因此 A'-1b 那三条链闸应当一字不动地仍绿；它们若红，说明本文件写出了
   本条明令避免的形状，或折叠器对新表的某种语句不认——那是量具的洞，不是本步的判据。
4. **新增 `truncated` 一列**（骨架里没有）。它是 `kept` / `not_recalled` 那条判定链的前提：
   没有它，「榜刚好记满 `TRACE_WIDTH` 名」与「榜有几十名而只记了前 `TRACE_WIDTH`」在库里逐字
   同形，于是「它不在榜上」会被读成「它没被召回」——那是一格**假归因**，比没有归因更坏
   （规矩 10 的反面：两类事实不许顶替）。档级事实落在每一行上，同一档同值。
5. **只有 `created_at`，没有 `updated_at`。** 照 `audit.py:AuditLog`（只追加表）而不是照
   `qa_message`：本表里没有任何一次合法的 UPDATE。留一列零写者的 `updated_at` 会被读成
   「有人回填过名次」，而名次恰恰是回填了就没意义的那件事。
6. **不 import `kb.*`**（与 0001–0007 同一条纪律）：迁移里引用活枚举 / 活常量等于让「今天代码里
   有什么」改写历史。本文件因此把 `VARCHAR(16)` 宽度与 `DATETIME(6)` 形状逐字写死。代价如实记：
   列宽与 `TRACE_STAGE_MAX_LENGTH` 靠**注释同源**而不是 import 同源，钉它的是
   `tests/test_qa_trace.py` 里那句字面值对拍（同 `auth.py` 那两枚宽度常量的先例）。
7. **`downgrade` 只有 `drop_table`，不给它单独 `drop_index` / `drop_constraint`。** 同 0007
   口径 5：`DROP TABLE` 自带索引与约束，显式去摘外键列上那条被唯一键复用的索引会撞 1553
   （`Cannot drop index ...: needed in a foreign key constraint`）。这条**离线比对看不见**
   （语句本身合法），只在真库有数据时炸，所以它在 `kb-migration-change` §3 的复核清单里。
8. **`created_at` 的 `server_default` 必须写，且时间类型必须是 `DATETIME(6)`。** 同 0007 口径 7
   （MySQL 的 `DEFAULT (now())` 只到秒，一次问答的四十几行落在同一秒，秒精度会失去档内排序依据
   而 `ordinal` 是唯一键的一部分——那恰恰是本表最想被读出来的那一列）。写成裸 `sa.DateTime()`
   在 MySQL 上退化成秒精度，而离线比对看不见（两侧渲染同一个错形状）。
9. **`chunk_id` 不建外键。** 骨架里也没有。这不是省一次声明：分块会被重建（重新切分、重新索引），
   而建 trace 的那一刻要回答的是「**当时**它排在第几」，chunk 行没了这个事实仍然成立。挂上 FK
   就等于让一次重建静默抹掉历史归因（`ondelete="CASCADE"`）或让一次重建失败（`RESTRICT`），
   两个方向都打在「事后回看」这张表的存在理由上。同族先例是 `AuditLog.target_id`。

库形状的连带账（**本文件落地即过期，读数待真库现量**）：`tests/test_migrations_mysql.py`
与 `tests/test_mainline_stack_server.py` 各冻结了一份「head 之后的表数 / 列数」字面量
（同一对数字的两处副本），此前是 **22 张表 / 256 列**（含 `alembic_version`）。
按声明形状推，head 挪到 0008 后应当是 **23 张表 / 265 列**（新表九列，见
`QaRetrievalTrace` 的声明序）——这句是**推出来的**，不是量出来的，按口径 1 一样以真库
`information_schema` 现量为准。`alembic_version.version_num` 随 head 变成
`0008_qa_retrieval_trace`，两处字面量同批改。

真实 MySQL 8.4 复核：**本文件写入时未跑**（写在前面，免得读的人把下面当成读数）。
要跑的是 `kb-migration-change` §3 那份清单，其中两格只属于本表：空库上 `upgrade head` →
`alembic check` → 对象数对得上推值（尤其 `index_name like 'fk_%'` 那一栏**不应**出现本表，
那是口径 1 的兑现证据）；以及**表里有数据时** `downgrade base` 仍然通过（口径 7 只在有数据
的库上才炸）。本文件的双流比对与 downgrade 对称性由 `tests/test_migrations.py` 覆盖
（替身级，两引擎 DDL 文本），四档名次的行为级归因与 owner 谓词在 `tests/test_qa_trace.py` /
`tests/test_api_qa_trace.py`，真库那一发在 `tests/test_qa_trace_mysql.py`。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import mysql

from alembic import op

revision: str = "0008_qa_retrieval_trace"
down_revision: str | None = "0007_auth_session"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _datetime() -> sa.DateTime:
    """naive UTC + 微秒，全库时间列只有一个类型（口径 8）。"""
    return sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql")


def upgrade() -> None:
    op.create_table(
        "qa_retrieval_trace",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "message_id",
            sa.BigInteger(),
            nullable=False,
            comment="所属答案消息",
        ),
        sa.Column(
            "stage",
            sa.String(length=16),
            nullable=False,
            comment="名次属于哪一档：dense / sparse / fused / reranked",
        ),
        sa.Column(
            "ordinal",
            sa.Integer(),
            nullable=False,
            comment="该档内的名次，从 1 起；位次就是该档自己的到达序，不做二次排序",
        ),
        sa.Column(
            "chunk_id",
            sa.BigInteger(),
            nullable=False,
            comment="只存 id，正文经 load_citations 回查",
        ),
        sa.Column(
            "kept",
            sa.Boolean(),
            nullable=False,
            comment="该块最终进了提示词",
        ),
        sa.Column(
            "truncated",
            sa.Boolean(),
            nullable=False,
            comment="该档有名次的行数超过留痕宽度（榜尾被截）",
        ),
        sa.Column(
            "created_at",
            _datetime(),
            server_default=sa.text("now()"),
            nullable=False,
            comment="落行时刻；微秒靠 ORM 默认，server_default 只到秒",
        ),
        sa.Column(
            "tenant_id",
            sa.BigInteger(),
            nullable=False,
            comment="租户隔离键；单企业阶段恒为 1，暂不建外键",
        ),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["qa_message.id"],
            name=op.f("fk_qa_retrieval_trace_message_id_qa_message"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_qa_retrieval_trace")),
        sa.UniqueConstraint(
            "message_id",
            "tenant_id",
            "stage",
            "ordinal",
            name="uq_qa_retrieval_trace_message_tenant_stage_ordinal",
        ),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
        mysql_engine="InnoDB",
    )
    op.create_index(op.f("ix_qa_retrieval_trace_tenant_id"), "qa_retrieval_trace", ["tenant_id"])


def downgrade() -> None:
    # 口径 7：不给 qa_retrieval_trace 单独 drop_index / drop_constraint，DROP TABLE 自带。
    op.drop_table("qa_retrieval_trace")
