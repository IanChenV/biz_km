"""ingest_job.kind 追加 `contact_sync`：组织级作业第一次有落点

Revision ID: 0006_job_contact_sync_kind
Revises: 0005_job_rejected_status
Create Date: 2026-12-15

P7 第一轮（通讯录同步）的触发形态是一次作业，不是一次 HTTP 内的同步调用：一轮全量通讯录要发
N 次上游请求、要能在进程崩溃后被租约回收重跑，而 `workers/` 那一套领取 / 心跳 / 退避已经把这些
都建好了，再造第二条后台任务通路等于多一处与它语义不同的重试。所以先加一员 kind。

**只有一件事**：`ALTER TABLE ingest_job MODIFY kind ENUM(...,'contact_sync') NOT NULL`。
形状与 `0005_job_rejected_status` 完全同构，口径逐条照抄它的六条——下面只写**与 status 那一版
不同**的地方，相同的部分不再复述。

1. **新值仍只追加在末尾。** 这一列比 `status` 更值得警惕，因为 `kind` 是
   `ix_ingest_job_kind_status` 的**前导列**：ENUM 在磁盘与索引里存的都是序号，把新值插到中间会把
   既有索引项一起重新解释，「哪一类作业有多少条」这类查询会安静地答错。这句话是**推理不是本轮
   读数**——本轮真库那一份只复现「末尾追加在 8.4 上接受哪种 ALGORITHM」（`0005` 已量过 status
   那一列，kind 列的对应读数归 `tests/test_contacts_sync_mysql.py`）。挡住「插到中间」的仍是
   `test_kind_enum_only_grows_at_the_end`（`tests/test_migrations.py` 此前只有 status 那一版，
   而 `ingest_job.kind` 是双流离线比对的**同一处盲区**：模型 CREATE 与本文件 MODIFY 一起改到中间，
   两侧仍逐字符相等）。
2. **两版取值集合冻结在本文件里**，不 import `JobKind`。理由与 0005 第 2 条一字不差；这里补一条
   本轮新出现的现场：`0005` 的 docstring 预埋过「P7 若再加一个 `JobStatus.XXX`，从没跑过 0005 的
   新库会把它一并加进 0005 的 DDL 里」——本轮加的是 kind 而不是 status，那句话没被触发，但它
   描述的机制一模一样，所以新库走 0001→0006 必须落到与模型同一套列定义，由双流比对把关。
3. **不回填、不动任何既有行。** 六个既有 kind 一个都没变。反过来说：`contact_sync` 这一行天然
   不可领——`workers/claim.py` 按 handler 注册表的键集过滤 `kind IN (...)`，而注册表要到步 E
   才装第六格。所以本 revision 单独合入是安全的（先落 DDL、后落 handler 不会让作业烂在队列里，
   因为此刻还没有生产者）。
4. **必须重述 NOT NULL**（同 0005 第 4 条，且本列现场复量过一次：2026-12-15 三发变异在本文件的
   `upgrade` 上只摘 `nullable=`、只摘 `existing_nullable=` 都**不红**且仍渲染 `NOT NULL`，
   两个都摘才渲染 `NULL` 并红在双流比对——两个 kwarg 是冗余的，一起给是为了摘掉任一个仍是对的）。
   `ingest_job.kind` 今天没有列注释，模型也没声明，
   所以 `COMMENT` 那一维不需要重述——**给这一列加注释的下一位必须同时把它带进本文件**，否则
   `MODIFY` 把注释抹掉而模型侧仍声明着它。
5. **索引不动**：`ix_ingest_job_kind_status` / `ix_ingest_job_status_run_after` 按值建，加成员
   不改形状。但 `contact_sync` 的行**不挂 `document_id`**（组织级作业没有目标文档），所以它
   永远不进 `ix_ingest_job_document_id` 的热区，`workers/settle.py:discard_pending` 那条按
   `(tenant_id, document_id, kind, status)` 扫的定点判死也扫不到它——这是 `services/documents/removal.py`
   的 `_FROZEN_KINDS` 白名单里**不许**自动出现 `contact_sync` 的根因，守卫写在
   `tests/test_api_documents_delete.py`（新 kind 该由人裁一次，不该被集合差自动放行）。
6. downgrade 把定义收窄回六值，**不先删行**：库里存在 `contact_sync` 行时这条 ALTER 在 strict
   模式下撞 1265（`Data truncated`）——同样是故意让它失败。与 0005 的差别在**概率**：`rejected`
   要有人判死才出现，而 `contact_sync` 是每次同步都产一行，降级撞上的机会大得多，所以运维顺序
   （先清/改那些行再降级）在这一列上不是理论预案。注意 1265 与「有人写了个非法枚举值」分不开
   （0005 第 6 条已量：同一错误码、同一句文案）。

生成方式：手写，与 0002–0005 同一条理由（`migrations/env.py` 在 import 期反射真实 MySQL，
本机不一定有跑着的库）。与模型的一致性由 `tests/test_migrations.py` 的两条 DDL 流离线比对把关，
`MODIFY COLUMN` 的折叠器（0005 起认这一形、只折迁移侧）本轮直接复用，不需要再改。

真实 MySQL 8.4 复核：**未跑**。`0005` 那批 ALGORITHM / table_id / 1265 读数量的是 `status` 列，
不能顶替 `kind` 列——本轮的对应读数排在 `tests/test_contacts_sync_mysql.py`（P7 第一轮步 G）。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0006_job_contact_sync_kind"
down_revision: str | None = "0005_job_rejected_status"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: 本 revision 前后两版取值集合，都**逐字冻结**在这里，不由 `JobKind` 反推（理由见 docstring 第 2 条）。
#: 顺序就是 `db/models/enums.py:JobKind` 的声明序，也是库里的物理序号——两边必须同批改。
_PREVIOUS_VALUES = ("parse", "chunk", "embed", "index", "acl_recompute", "reindex_all")
_CONTACT_SYNC_VALUES = (*_PREVIOUS_VALUES, "contact_sync")


def _enum(values: tuple[str, ...]) -> sa.Enum:
    """与 `enum_column` 同形：落库存 value（小写串），不建命名类型（`name=None`）。

    不能直接用 `db/models/enums.py:enum_column`——它接的是枚举**类**，那正是上面要避免的活引用。
    """
    return sa.Enum(*values, name=None, native_enum=True)


def upgrade() -> None:
    op.alter_column(
        "ingest_job",
        "kind",
        existing_type=_enum(_PREVIOUS_VALUES),
        type_=_enum(_CONTACT_SYNC_VALUES),
        existing_nullable=False,
        nullable=False,
    )


def downgrade() -> None:
    op.alter_column(
        "ingest_job",
        "kind",
        existing_type=_enum(_CONTACT_SYNC_VALUES),
        type_=_enum(_PREVIOUS_VALUES),
        existing_nullable=False,
        nullable=False,
    )
