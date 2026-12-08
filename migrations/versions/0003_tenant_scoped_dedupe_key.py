"""dedupe_key 的唯一作用域：从全库收到租户内

Revision ID: 0003_tenant_scoped_dedupe_key
Revises: 0002_chunk_plan_columns
Create Date: 2026-12-08

`ingest_job.dedupe_key` 与 `outbox_event.dedupe_key` 在 0001 里都是**全局** UNIQUE。键由调用方
拼，而调用方手里只有本租户的 id，所以两个租户用同一个形状（`parse-1`）撞车是必然，不是异常。
后果分两种，都坏：

1. `workers/queue.py` 的前置查询不带 tenant 谓词时，B 租户入队会**取回 A 租户那一行**——
   B 的任务从没排过队（API 返回 200，永远没人跑），而 A 的行会被 B 侧的 worker 领走，
   按 A 的 payload 与 version_id 执行。顺带把「别的租户有没有排过这个键」做成可探测的。
2. 只补谓词不改索引，则 B 的 INSERT 撞全局 UNIQUE，报成一个 `IntegrityError`（500）。

所以两半必须一起改：本迁移把索引改成 `(tenant_id, dedupe_key)`，`queue._find_by_dedupe_key`
带上同一个谓词。只改一侧的用例是
`tests/test_workers_claim.py::test_the_same_dedupe_key_in_two_tenants_is_two_jobs`。

口径与边界：

1. **NULL 仍不参与去重**，与改之前一样：MySQL 的唯一索引容纳多个 NULL，`tenant_id` 虽是
   NOT NULL，元组里有一列为 NULL 就不构成重复。所以「无键 = 每次都新建」这条事实不变，
   见 `workers/queue.py` 模块 docstring。
2. **不改列的排序规则**。唯一性因此继续跟着 `utf8mb4_0900_ai_ci` 折叠大小写（实测
   `'a'='A'` 为真），`parse-1` 与 `PARSE-1` 在同一租户内仍是同一个键。键应当由整数 id 与
   枚举 value 拼出来，不要把原始文件名当键。
3. **MySQL 上 UNIQUE 约束就是 UNIQUE 索引**：`op.drop_constraint(type_="unique")` 编译成
   `ALTER TABLE ... DROP INDEX ...`（见 `sqlalchemy/dialects/mysql/base.py:2318`），
   删掉约束会连带删掉那个索引，反之亦然，不存在「约束没了索引还留着」的中间态。
   新的一侧声明成 `UniqueConstraint`，与库里其余 20 个复合唯一键同一种写法。
4. **改名不是重建**（这里没得选）：MySQL 不支持 `RENAME CONSTRAINT` 用于唯一键，只能
   drop + add。**假设**目标库里两张表为空（worker 与投递器尚未上线，本轮没有去核实运维那份
   `.env` 对应的库现状）——空表下既不锁表也不会因重复键失败；INPLACE 与否**本机未测**，
   见文末。有数据的库里跑本迁移前要先自查
   `GROUP BY tenant_id, dedupe_key HAVING count(*) > 1`——反向（全局唯一 → 租户内唯一）永不失败，
   正向放宽，因此 **downgrade 才是危险方向**：两个租户共用同键时旧索引建不起来，迁移会失败回滚，
   这比悄悄放行好。
5. downgrade 按 upgrade 的**逆序**写（先 outbox 后 ingest），回到 0001 的全局唯一形状。

生成方式：手写，与 0002 同一条理由（`migrations/env.py:24` 在 import 期反射真实 MySQL，
本机没有跑着的库；四条语句的形状全是上面几条决定的直接结果）。与模型的一致性仍由
`tests/test_migrations.py` 的两条 DDL 流离线比对把关——**该门禁本轮为此新增了约束级 ALTER 的
折叠**：模型把复合唯一渲染进 `CREATE TABLE`，迁移侧是独立的 `ADD CONSTRAINT` / `DROP INDEX`，
不折就必然红。折叠只改语句的**位置/形状**、不改定义文本，且约束那一维只作用在迁移侧，
详见 `tests/test_migrations.py: _AlterFold`。

真实 MySQL 8.4 复核：**本轮未跑**。与 0002 不同，本文件写完后还没有在容器化 MySQL 上执行过
`upgrade head` → `downgrade base`，`DROP INDEX` 与 `ADD CONSTRAINT UNIQUE` 在 8.4 上的实际形状、
以及「有数据的表上重建唯一索引」是否真的 INPLACE，都属于**待验**，见 CLAUDE.md 与本文件末尾。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0003_tenant_scoped_dedupe_key"
down_revision: str | None = "0002_chunk_plan_columns"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("uq_ingest_job_dedupe_key", "ingest_job", type_="unique")
    op.create_unique_constraint(
        "uq_ingest_job_tenant_dedupe_key", "ingest_job", ["tenant_id", "dedupe_key"]
    )
    op.drop_constraint("uq_outbox_event_dedupe_key", "outbox_event", type_="unique")
    op.create_unique_constraint(
        "uq_outbox_event_tenant_dedupe_key", "outbox_event", ["tenant_id", "dedupe_key"]
    )


def downgrade() -> None:
    op.drop_constraint("uq_outbox_event_tenant_dedupe_key", "outbox_event", type_="unique")
    op.create_unique_constraint("uq_outbox_event_dedupe_key", "outbox_event", ["dedupe_key"])
    op.drop_constraint("uq_ingest_job_tenant_dedupe_key", "ingest_job", type_="unique")
    op.create_unique_constraint("uq_ingest_job_dedupe_key", "ingest_job", ["dedupe_key"])
