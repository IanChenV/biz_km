"""qa_message 补 `degraded_codes`：降级证据从「只有日志口径」变成可查列

Revision ID: 0004_qa_degraded_codes
Revises: 0003_tenant_scoped_dedupe_key
Create Date: 2026-12-11

P4 第二轮把 `degraded_codes` 记为「本轮已认的有损项」——它只进响应 meta 与日志，库里没有对应的
列，于是「哪些答案因 `shrunk_context` 降级」这句话在 SQL 里问不出来。P6 把它收掉。

**只有一件事**：`ALTER TABLE qa_message ADD COLUMN degraded_codes JSON NOT NULL`。

口径与边界（逐条对应 `kb/db/models/qa.py:QaMessage` 的列注释）：

1. **不带 `DEFAULT`**。MySQL 8.4 的 JSON 列拒绝字面量 DEFAULT（`0002` 已实测过的那条），因此
   可空性靠 Python 侧 `default=list` 兑现，`server_default` 留空。后果要说清：**此后任何绕过
   ORM 的手工 INSERT 缺这一列会 1364**（NO DEFAULT for generated column 之外的另一条：strict
   模式下 NOT NULL 无默认值）。2026-12-13 在真 8.4.13 上两侧都量了：省掉这一列的裸 INSERT 报
   `(1364, "Field 'degraded_codes' doesn't have a default value")`，把它补上（值 `["probe"]`）就
   写入并回读成功——`information_schema` 里它是 `json` / `NO` null / `column_default` 为 NULL。
   顺带一条对运维有用的形状：1364 按**表内列序**报第一个缺默认值的 NOT NULL 列——本表有
   `session_id / ordinal / role / content / is_degraded / citations / tenant_id / degraded_codes`
   八个这样的列，同批实测「同时省掉 `content` 与 `degraded_codes`」报的是 `content`。所以不能拿错误
   里的列名反推「只缺了这一列」，也不能拿它反推「这一列才是本轮新加的那条约束」。这与 `chunk.chunking_config_sha256` 取 `DEFAULT ''` 是**相反**的
   选择——那一列有「未记录」这个真语义所以宁可要哨件，这一列没有（空 list 就是「一个降级码都
   没有」），而且 `qa_message` 到今天**零生产者**，不存在需要回填的历史行，也就没人被这条约束
   坑到；它约束的是此后所有写法。
2. **落 JSON list 而不是逗号串**。`AnswerOutcome.as_event()` 用逗号串是被 `emit` 只吃标量逼的
   （P5 定案 7），库里没有这个约束；`JSON_CONTAINS` 可查而 `LIKE '%code%'` 不可查（它会命中
   `not_model_fallback` 这类子串）。两个投影的口径不同，别互相顶替。
3. **不加索引**。今天没有任何按这一列的谓词形状（要查的是「某码出现过」，那是 `JSON_CONTAINS`
   的全表扫，多值索引要 8.0.17+ 且我们没有这类在线查询）。与 `0002` 那句「加了列顺手加索引会把
   一个 0 收益的决定变成永久成本」同一条理由。
4. **不加的两件已核对过，不是疏漏**：
   - `uq_document_version_document_no (document_id, version_no)` **`0001_initial` 已经建了**
     （模型侧 `content.py` 也声明着）。在这里再写一条会让两条 DDL 流立刻红——模型侧只有一条内联
     项，迁移侧变成两条。版本编号的库承诺是有的。
   - `document` 上的任何唯一键。该表带软删，`(tenant_id, kb_id, file_sha256)` 会把「删掉再传同一
     文件」永久拒成 1062；MySQL 没有条件唯一索引，STORED 生成列的绕法在双流门禁下必红（SQLite 侧
     生成列语法不同）。所以上传去重是**端点义务**，见 CLAUDE.md 的导入链路一节。
5. downgrade 只有 `drop_column`，且**不为本表单独 `drop_index`**：`qa_message` 的外键列
   `session_id` 只有 `ix_qa_message_session_id` 一个索引，MySQL 会以 1553 拒绝删除（`0002` 那条
   实测教训——这条离线文本比对看不见，语句本身合法，只在真库执行时炸）。

生成方式：手写，与 0002 / 0003 同一条理由（`migrations/env.py:24` 在 import 期反射真实 MySQL，
本机不一定有跑着的库；而列的形状就是上面几条决定的直接结果）。与模型的一致性由
`tests/test_migrations.py` 的两条 DDL 流离线比对把关——列级 ALTER 折叠从 0002 起就位，
它**只放宽列位置、不放宽列定义**，因此配套新增 `test_qa_message_column_order_is_pinned`
把模型侧声明序写成列名字面量钉住。

真实 MySQL 8.4 复核：**2026-12-13 已跑**（8.4.13，`make up-local-stack` 的一次性隔离库
`kb_mig_probe`，读数汇总见 `rules/migrations.md`）。`ADD COLUMN degraded_codes JSON NOT NULL`
不带 DEFAULT 在 8.4 上执行通过（0001→0005 一路 `alembic upgrade head` 无错，随后
`alembic check` 报 no new operations）；strict 下的 1364 与「补上就写得进、且能原样读回」两侧都见
上面第 1 条。反向也量了：`downgrade base` 在有数据行的库上仍通过（`qa_message` 留有 1 行 +
`ingest_job` 1 行），第 5 条担心的那条 1553 没有触发。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0004_qa_degraded_codes"
down_revision: str | None = "0003_tenant_scoped_dedupe_key"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "qa_message",
        sa.Column(
            "degraded_codes",
            sa.JSON(),
            nullable=False,
            comment="降级成因码，空 list 表示一个都没有",
        ),
    )


def downgrade() -> None:
    op.drop_column("qa_message", "degraded_codes")
