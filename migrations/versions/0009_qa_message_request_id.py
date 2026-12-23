"""qa_message 补 `request_id`：一次问答在库里第一次能被自己的请求 id 认出来

Revision ID: 0009_qa_message_request_id
Revises: 0008_qa_retrieval_trace
Create Date: 2026-12-23

路线图示意的第 ③ 件（`request_id` 贯通）在库侧只落到这里：**同一轮问答的问题行与答案行
带上同一枚 id**。它做的事只有「把日志里那一发请求与库里这两行缝起来」，不做全链路 trace 系统
——那句限定不是谦虚，是本文件的射程：零新表、零新列族、`ingest_job` 一侧今天不动（口径 5）。

**两句**：`ALTER TABLE qa_message ADD COLUMN request_id VARCHAR(64) NULL` 与
`CREATE INDEX ix_qa_message_request_id ON qa_message (request_id)`。

口径与边界（逐条对应 `kb/db/models/qa.py:QaMessage` 的列注释）：

1. **宽度 64 是按数值复制，不是 import。** `services/agent/context.py:REQUEST_ID_MAX_CHARS`
   是同一枚宽度的真值，而本文件与 `db/models/**` 都不 import `kb.services`（口径见 0008 第 6 条
   与 `auth.py` 那两枚宽度的先例）。复制就会漂，钉它的是反射用例
   `tests/test_agent_context.py::test_the_local_constant_matches_the_column_width`——本文件把它
   从 `AuditLog` 两列扩到三列。**这里不复述那个数字是几**：复述会让「改常量不改这里」这类漂移
   在两份文本里各留一个自洽的读数。
2. **可空，且空只允许是 NULL。** `ActorContext.__post_init__` 在构造期就拒空串与纯空白，
   所以「写者传了值」那一侧不可能落进空串；剩下的 `NULL` 只有一种成因——**迁移之前落的那些行**。
   选 NULL 而不是 `DEFAULT ''` 与 0004 那句「`chunk.chunking_config_sha256` 取 `DEFAULT ''`
   是相反的选择」同一条判据：空串会说「id 是空串」，而它要说的是「这一行落地时还没有这一列」
   （规矩 10，两类事实不许顶替）。代价如实记：`request_id = X` 永远匹配不到 NULL，
   与 `audit/reads.py` 口径里那条 auth 族的同形事实是同一件事（那一格已写明）。
3. **加索引，且这是本文件唯一一处「顺手」被允许的地方**——0002 / 0004 那句「加列顺手加索引会把
   零收益的决定变成永久成本」在这里不成立，因为**谓词形状是现成的**：
   `audit_log.request_id` 从 0001 起就带 `ix_audit_log_request_id`，且它在 2026-12-20 的真库
   `EXPLAIN` 上被现量兑现过（`tests/test_api_audit_mysql.py`）。本轮要打通的正是「拿着日志里的
   request_id 找回那一轮问答」，不加索引就是让那条读法在全表扫上跑——`qa_message` 是唯一会
   随使用线性增长的消息表。今天**没有端点**用它（归因读端按主键直取），读者是运维与 SQL，
   这一格写在这里是为了别让下一个人以为索引是给某个 API 用的。
4. **两行都盖，不是一行。** 迁移只管列，盖法住在写者（`services/qanswer/records.py` 两枚函数）
   与接线（`api/chat.py` 两处调用）。为什么问题行也要：归因读端**不判 `role`**
   （`services/qanswer/traces.py` 口径 6），若只有答案行带值，那枚 `NULL` 就同时说
   「这是问题行」与「这行没有 id」。钉它的是
   `tests/test_qa_trace_persistence.py::test_both_rows_of_a_turn_carry_the_request_id_that_wrote_them`
   与 `...::test_the_http_wiring_passes_the_turns_request_id_to_both_writers`（后者挡「接线被改回不传」——
   那不传在替身级不报错，只在库里静默留 NULL）。
5. **`ingest_job` 一侧不加**（同一件要求的作业半边，本文件零兑现，不是遗漏）：现量
   `grep -rn "request_id" src/kb/workers src/kb/processes` → 0 命中，而问答链今天
   **零入队**（`enqueue` 的调用方只有 intake 与 worker 四跳），所以「同一次问答链 + 它触发的
   作业」在问答通路上是**空集**——为一格空集加列，会让 `ingest_job` 永久背上一枚零写者的列
   与一个「作业带请求 id」的假承诺。射程声明与后续入口一并登记在 `docs/progress/p8-round3.md`。
6. **本文件不 import `kb.*`**（与 0001–0008 同一条纪律），宽度与形状逐字写死；`String(64)`
   在 MySQL 侧是 `VARCHAR(64)`，在 SQLite 侧渲染为 `VARCHAR(64)`（本仓不用方言变体，同 0004）。
   与模型的一致性由 `tests/test_migrations.py` 的两条 DDL 流离线比对把关：列级 ALTER 从 0002 起
   就位（只放宽位置、不放宽定义），`CREATE INDEX` 那一条两侧各出**一条独立语句**，
   靠 `_statements` 的排序对齐（不新增折叠形状）——**这是本文件对量具的唯一新期待**，
   它若红在「未识别的形状」，那是量具的洞，按 `migrations.md` 的口径扩折叠器而不是改本文件。
   模型侧声明序同批改 `test_qa_message_column_order_is_pinned`（列名清单加 `request_id`）。
7. **downgrade 先 `drop_index` 再 `drop_column`。** 顺序是判定不是风格：MySQL 上带索引的列
   `DROP COLUMN` 会连带摘掉索引，于是「显式 drop_index + drop_column」与「只 drop_column」
   在终态上同形而语句数不等（双流比对立刻红）。反向的担忧（1553「needed in a foreign key
   constraint」）在这里不适用——`request_id` 上没有外键，`qa_message` 的外键列是 `session_id`，
   本文件一根手指都不碰它（0004 口径 5 那条教训仍在）。

库形状的连带账（**本文件落地即过期，读数待真库现量**）：`tests/test_migrations_mysql.py` 与
`tests/test_mainline_stack_server.py` 各冻结了一份 head 之后的表数 / 列数（同一对数字的两处
副本），0008 那批是 **23 / 265**（那一对本身也还是推出来的）。按声明形状推，head 挪到 0009 后
是 **23 / 266**（表数不变，本列 +1），两处字面量同批改，`alembic_version.version_num` 随 head
变成 `0009_qa_message_request_id`。索引数两处都没有冻结字面量，只在
`rules/migrations.md`「0007 之后的库形状」那张带日期的表里（**按日期锚点认，不当今天的数读**）。

真实 MySQL 8.4 复核：**本文件写入时未跑**（写在前面，免得读的人把上面当成读数）。要跑的是
`kb-migration-change` §3 那份清单，其中属于本文件的两格：`ADD COLUMN` 带 `index=True` 这个
组合在 8.4 上执行通过（且 `information_schema.statistics` 里出现
`ix_qa_message_request_id` 而**没有**自动补的单列索引），以及**表里有数据时**
`downgrade base` 仍然通过（口径 7 那个顺序只在有数据的库上才谈得上炸）。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0009_qa_message_request_id"
down_revision: str | None = "0008_qa_retrieval_trace"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "qa_message",
        sa.Column(
            "request_id",
            sa.String(length=64),
            nullable=True,
            comment="这一次问答的请求 id，与审计账同源；迁移前的历史行为 NULL",
        ),
    )
    op.create_index(
        op.f("ix_qa_message_request_id"),
        "qa_message",
        ["request_id"],
        unique=False,
    )


def downgrade() -> None:
    # 口径 7：先摘索引再摘列——反过来在 MySQL 上仍然成功，但迁移侧会少出一条独立语句。
    op.drop_index(op.f("ix_qa_message_request_id"), table_name="qa_message")
    op.drop_column("qa_message", "request_id")
