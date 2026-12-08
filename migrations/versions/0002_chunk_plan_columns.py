"""chunk 补齐到能承载 ChunkPlan：重切摘要 + IR 节点溯源

Revision ID: 0002_chunk_plan_columns
Revises: 0001_initial
Create Date: 2026-12-08

P3-2 第一轮。分块层（`services/chunking`）的产物 `ChunkDraft` 有两个字段今天无处可落：
`ChunkConfig.digest()`（重切闸）与 `node_indices`（引用溯源，已参与计划指纹）。
本迁移只补这两列，不加索引、不回填数据。

口径与边界（逐条对应 `kb/db/models/content.py:Chunk` 的列注释）：

1. `chunking_config_sha256` 是 **NOT NULL + `DEFAULT ''`**，不是可空。它是筛选谓词
   （重切扫描写 `!= :digest`），可空会让 `NULL != 'x'` 求值为 UNKNOWN，把历史行整批
   静默排除在「需重切」之外。空串是有意的「未记录」哨件，与仓库一般偏好相反，
   这一列上的代价写在模型里。
2. `node_indices` 是 **JSON NULL**。不是因为「可以缺」，而是因为 MySQL 8.4 的 JSON 列
   不接受字面量 DEFAULT——要 NOT NULL 只能写 `server_default=text("(json_array())")`，
   而那串在测试用的 SQLite 上不是合法 DDL（`tests/conftest.py` 直接 `create_all`）。
   写路径（`services/indexing`）恒赋值，NULL 只可能来自迁移前的历史行或手工写入。
3. 两列**都不建索引**：前者全库通常只有一两个取值（选择度接近 0，索引只拖慢写入），
   后者从不进谓词。这一条由 `tests/test_indexing_chunks.py` 钉住索引集合不变。
4. downgrade 是真回退（删列不可逆，数据丢失在评审中已确认：`chunk` 表当前无生产数据，
   写路径本迁移才引入）。两条 `drop_column` 按 upgrade 的**逆序**写，与模型声明序一致。

生成方式：手写而非 `make revision`。`migrations/env.py:24` 在 import 期就把
`Settings.mysql_sync_dsn` 塞进去并反射真实 MySQL，本机没有跑着的库；而两列的形状
（默认值、可空性、注释）都是上面几条决定的直接结果，没有需要 autogenerate 才发现的部分。
与模型的一致性仍由 `tests/test_migrations.py` 的两条 DDL 流离线比对把关——
该文件本轮为此从「单 revision」升级成「遍历全部 revision」。

真实 MySQL 8.4 复核（2026-12-08，mirror 起库，实测 8.4.13）——本文件**已真跑过，不再是未验证**：

- `upgrade head` → `downgrade base` → `upgrade head` → `alembic check` 全通过，最后一句报
  `No new upgrade operations detected`；`downgrade base` 之后库里只剩 `alembic_version`。
- `downgrade` 是在**表里已有数据**（`chunk` 2 行）的前提下跑的，不是空表——「`ALTER TABLE`
  在有数据的表上删列」这一条原本是本文件最后剩下的未验证项，现在结清。
- `ALTER TABLE chunk ADD COLUMN node_indices JSON NULL` 在 8.4 上直接执行通过；写回 `[0]`
  后 `json_type` 为 `ARRAY`。这确认了「可空 JSON 是唯一能在两侧 DDL 流都成立的形状」，
  而不只是「没炸」。
- `chunking_config_sha256` 的中文列注释从 `information_schema` 逐字回来（MySQL 客户端直连
  会显示成 `?????`，那是客户端字符集问题不是库的问题——复核要走带 `charset=utf8mb4` 的连接）。

这批**不随提交重跑**（CI 无 MySQL）。改模型或改本文件后需按 CLAUDE.md 环境约束节那一套
（mirror 镜像 + `DOCKER_CONFIG` + 显式 socket）手工再跑一轮。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy import text as sa_text

from alembic import op

revision: str = "0002_chunk_plan_columns"
down_revision: str | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "chunk",
        sa.Column(
            "chunking_config_sha256",
            sa.String(length=64),
            server_default=sa_text("''"),
            nullable=False,
            comment="重切闸：本行由哪个 ChunkConfig.digest 切出，空串表示历史行未记录",
        ),
    )
    op.add_column(
        "chunk",
        sa.Column(
            "node_indices",
            sa.JSON(),
            nullable=True,
            comment="贡献本块的 IR 节点下标，升序；NULL 表示迁移前的历史行",
        ),
    )


def downgrade() -> None:
    op.drop_column("chunk", "node_indices")
    op.drop_column("chunk", "chunking_config_sha256")
