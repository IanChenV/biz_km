"""ingest_job 补 `request_id`：作业第一次能被「排它的那一次请求」认出来

Revision ID: 0010_ingest_job_request_id
Revises: 0009_qa_message_request_id
Create Date: 2026-12-24

路线图示意的第 ③ 件（`request_id` 贯通）的**作业半边**。0009 落地时把这一半判为不做，本文件
翻的是那一条判定（口径 1 逐字引它，并说清翻的是哪一半、留的是哪一半）。它做的事仍只有「把日志
与 HTTP 回执里那一发请求，和库里被它排出的作业缝起来」，不做全链路 trace 系统，也不给作业新增
任何执行状态——**零新表、一列、一枚索引、零新提交点**。

**两句**：`ALTER TABLE ingest_job ADD COLUMN request_id VARCHAR(64) NULL` 与
`CREATE INDEX ix_ingest_job_request_id ON ingest_job (request_id)`。

口径与边界：

1. **本文件是对 0009 口径 5 的改口，且只改一半。** 那一条原文：「**`ingest_job` 一侧不加**
   （同一件要求的作业半边，本文件零兑现，不是遗漏）：现量 `grep -rn "request_id" src/kb/workers
   src/kb/processes` → 0 命中，而问答链今天**零入队**（`enqueue` 的调用方只有 intake 与 worker
   四跳），所以「同一次问答链 + 它触发的作业」在问答通路上是**空集**——为一格空集加列，会让
   `ingest_job` 永久背上一枚零写者的列与一个「作业带请求 id」的假承诺。」
   它的前提**今天仍逐字成立**（那条 grep 在本文件写入时仍是 0 命中——本次改动正是来兑现它的），
   被推翻的是那句「零写者的列」：`enqueue` 的调用方里 **intake 那一支本身就在一次 HTTP 请求内**
   （`services/ingest/intake.py:accept_upload` 排 PARSE，`services/acl/grants.py` 两枚授权端点经
   `workers/dispatch.dispatch_acl_change` 排 ACL_RECOMPUTE），而 `ActorContext.request_id` 在那些
   调用点的栈上**已经在场**，只是没人把它往下传。所以写者不是空集，是**现成而断在一跳之外**。
   **留下的一半要说白**：「同一次问答链 + 它触发的作业」在问答通路上**仍是空集**——问答链今天
   零入队这件事本文件不改（`src/kb/services/qanswer/` 一字未动），所以本列今天的值是
   「受理与授权那两类请求排出的作业带 id」，**不是**「问答能串到作业」。逐格归属写在
   `docs/progress/p8-round3.md` 的格 43，`docs/handoff/2026-12-22-在册未收口项.md` 里
   「`request_id` 不跨进程」那句随之改口，改口的是**作业侧**，问答侧那半句仍挂在册。
2. **宽度 64 是按数值复制，不是 import。** 真值在 `services/agent/context.py:REQUEST_ID_MAX_CHARS`，
   本文件与 `db/models/**` 都不 import `kb.services`（同 0009 口径 1 与 0008 口径 6）。复制就会漂，
   钉它的是 `tests/test_agent_context.py::test_the_local_constant_matches_the_column_width`——
   本文件把那枚反射用例从三列扩到四列（`AuditLog` 两列 + `QaMessage` + `IngestJob`）。
   **这里不复述那个数字是几**，理由与 0009 同：复述会让漂移在两份文本里各留一个自洽的读数。
3. **可空，且空只允许是 NULL。** 与 0009 口径 2 同一条判据：`ActorContext.__post_init__` 在构造期
   就拒空串与纯空白，所以「写者传了值」那一侧落不进空串；剩下的 `NULL` 有两种成因，**且这两种
   比 qa_message 那一种多**——① 迁移之前的历史行；② **迁移之后仍然没有请求上下文的入队**
   （常驻 worker 的四跳继承的是上游那行的值，上游若是 ① 或是不带 id 的通路，它继承到的就是
   `None`）。选 `NULL` 而不是 `DEFAULT ''` 因此更硬：空串会说「这一条作业属于一枚空 id」，
   而它要说的是「排它的东西不是一次带 id 的请求」（规矩 10，两类事实不许顶替）。
4. **加索引，且谓词形状是现成的**——与 0009 口径 3 同一个理由：`ix_audit_log_request_id` 从 0001
   起就在，且 `ingest_job` 是**唯一随导入量线性增长**的作业表，「拿着 request_id 找回它排了哪些
   作业」正是本列唯一的读法；不加索引就是让那条读法在全表扫上跑。**今天没有端点按它查**
   （`GET /v1/jobs/{job_id}` 按主键直取，本列只是被顺带渲染出去），这一格写在这里是为了别让
   下一个人以为索引是给某个 API 用的。索引是单列的（照 `audit_log` / `qa_message` 两枚同族列的
   形状，三列一致比「这一列更聪明」值钱），**但查询谓词仍必须带 tenant**——规矩 14 说的是谓词，
   不是索引形状，窄化谓词不能靠换索引换回来。
5. **模型声明序与库里物理列序分叉是预期**（同 `rules/migrations-08.md` 那条「`ADD COLUMN` 只能
   追加到末尾」）：`request_id` 在 `db/models/job.py` 里排在 `dedupe_key` 之后、`attempts` 之前，
   理由是「这两列都由调用方给、都不参与领取判定」；而在迁移后的库里它是**末列**。位置由
   `tests/test_migrations.py` 的折叠器放宽、定义不放宽，声明序同批改
   `test_ingest_job_column_order_is_pinned`（列名清单加 `request_id`）。**真库档若要断列位，
   按 ordinal 写而不是按声明序写。**
6. **本文件不 import `kb.*`**（与 0001–0009 同一条纪律），宽度与注释逐字写死，注释文本与模型侧
   那个 `comment=` **必须逐字符相等**——折叠器只放宽位置，注释漂移会立刻红（这是本文件对流量的
   预期，不是新形状：`ADD COLUMN` + `CREATE INDEX` 两族 0009 已过一次）。
7. **downgrade 先 `drop_index` 再 `drop_column`**，顺序是判定不是风格（0009 口径 7 逐字同一条）。
   1553 那一族在这里同样不适用：`request_id` 上没有外键，`ingest_job` 的外键列是 `document_id` /
   `version_id`，本文件一根手指都不碰它们。

库形状的连带账（**本文件落地即过期，读数待真库现量**）：`tests/test_migrations_mysql.py` 的
`_COLUMNS_AT_HEAD` 与 `tests/test_mainline_stack_server.py` 那枚断言同源，0009 之后是
**23 / 266**；本文件只给既有表追加一列，表数不动，故两处同批改 **23 / 267**。head 字面量三处
（`test_migrations_mysql.py`、`test_mainline_stack_server.py`、`test_bootstrap_mysql.py` 的
`_HEAD_REVISION`）与 `alembic_version.version_num` 一起变成
`0010_ingest_job_request_id`。索引数两处都没有冻结字面量，只在 `rules/migrations.md`
「0007 之后的库形状」那张带日期的表里（**按日期锚点认，不当今天的数读**）。
`tests/test_api_qa_sessions_mysql.py` 那枚**穷举**的索引集合只覆盖 `qa_message`，本文件不动那张表，
故不复现 0009 那次「过期了整四格才被读到」的形状——但同一族守卫仍在：加索引时把受影响那张表的
穷举集按名重数一遍（判据命令在 `rules/migrations-08.md`）。本文件影响的表是 `ingest_job`，
它的索引穷举集现量在册于 `tests/test_db_ops.py`（按列撞唯一键那一族，不枚索引名）。

真实 MySQL 8.4 复核：**本文件写入时未跑**（写在前面，免得读的人把上面当成读数）。要跑的是
`kb-migration-change` §3 那份清单，其中属于本文件的三格：`ADD COLUMN` 带 `index=True` 这个组合在
8.4 上执行通过（且 `information_schema.statistics` 里出现 `ix_ingest_job_request_id` 而**没有**
自动补的第二枚单列索引）、新列上 strict 模式的行为（超长值撞 1406 而不是静默截断）、以及
**表里有数据时** `downgrade base` 仍然通过（口径 7 那个顺序只在有数据的库上才谈得上炸）。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0010_ingest_job_request_id"
down_revision: str | None = "0009_qa_message_request_id"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "ingest_job",
        sa.Column(
            "request_id",
            sa.String(length=64),
            nullable=True,
            comment="排这一条作业的请求 id，与审计账同源；0010 之前的历史行为 NULL",
        ),
    )
    op.create_index(
        op.f("ix_ingest_job_request_id"),
        "ingest_job",
        ["request_id"],
        unique=False,
    )


def downgrade() -> None:
    # 口径 7：先摘索引再摘列——反过来在 MySQL 上仍然成功，但迁移侧会少出一条独立语句。
    op.drop_index(op.f("ix_ingest_job_request_id"), table_name="ingest_job")
    op.drop_column("ingest_job", "request_id")
