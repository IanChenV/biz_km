"""ingest_job.status 追加 `rejected`：永久性失败从此不再烧 max_attempts

Revision ID: 0005_job_rejected_status
Revises: 0004_qa_degraded_codes
Create Date: 2026-12-12

步 F（结算侧永久失败通道）需要一个新的终态：handler 抛出「重试不可能改变结果」的错误时，作业
直接判死，而不是退避三次、每次把一个内容错误重新排队一遍。它与 `failed` 必须分家——两者的
排查方向相反（前者看退避与上游健康，后者看这份输入本身为什么不该进来），混在一列里等于把
「该动哪个旋钮」这条线索抹掉（CLAUDE.md 规矩 10）。

**只有一件事**：`ALTER TABLE ingest_job MODIFY status ENUM(...,'rejected') NOT NULL`（离线渲染的
实际文本，`alembic upgrade 0004:head --sql` 实测；MySQL 的 `COLUMN` 关键字可省，Alembic 省了）。

口径与边界：

1. **新值追加在末尾**，不插在 `failed` 之后。MySQL 对 ENUM/SET 定义**末尾**追加成员可以原地改
   元数据，插到中间则改变既有成员的序号、而磁盘上存的是序号，于是必须重建整表。两句都在
   2026-12-13 真 MySQL 8.4.13 上量过（量具见文末），并且**修正了本文件首稿的一处断言**：
   首稿按 8.0 的印象写「`ALGORITHM=INSTANT` 不行」，实测 8.4.13 上末尾追加连
   `ALGORITHM=INSTANT` 都接受，且 `information_schema.innodb_tables.table_id` 不变；
   `ALGORITHM=INPLACE, LOCK=NONE` 同样通过、table_id 也不变（⇒ 确实没复制全表）；
   而插到中间时 `INPLACE` 被拒（1846 `Cannot change column type INPLACE`），改走 `COPY` 能通过
   但 table_id 变了（1140 → 1141，物理上换了一张表）。**规矩一条不改**，改的只是它便宜的程度。
   枚举成员的**书写序因此是物理契约**，
   与 `db/models/enums.py:JobStatus` 的成员序必须一致——这一点由 `tests/test_migrations.py` 的
   双流比对钉住（ENUM 定义两侧逐字符相等），不靠人眼。**「插到中间」曾是这条门禁唯一的盲区**：
   模型的 CREATE 与本文件的 MODIFY 会一起改掉，两侧照样逐字符相等，而库里已有行的序号被挪了
   （2026-12-15 量到这个盲区，读数在 `docs/archive/p7-round1.md.2026-12-15.md` 的读数 A-1）。
   它现在由同文件里的 `test_no_enum_column_moves_a_live_value` 按**互为前缀**挡：本文件那枚
   MODIFY 走的就是同一条链（0001 的五值串 → 本 revision 的六值串），末尾追加放过、挪中间红。
   「只追加一枚 `rejected`」这件事因此不再靠一族一条守卫，而是被三处交集钉住：下面那两组
   逐字冻结的字面量、双流比对（模型终态必须与本 revision 落到同一个串）、以及上面那条前缀链。
2. **两版取值集合冻结在本文件里**，不 import `JobStatus`（与 0001–0004 都不引 `kb.*` 一致）。
   引用活枚举等于让「今天代码里有哪些成员」改写历史：日后加一个成员，从没跑过 0005 的新库会把
   它一并加进这道从未被评审的 ALTER，于是两个不同时刻建出来的库定义不同，且没有地方说这件事。
3. **不回填、不动任何既有行**。新值只是允许域变宽，`pending/running/succeeded/failed/canceled`
   五个值一个都没变，历史行原样可读。反过来说：`rejected` 这一行今天零生产者之外还有个下场——
   `workers/claim.py` 只领 `pending`，所以判死后它天然不可领，不需要额外的谓词。
4. **必须重述 NOT NULL**。MySQL 的 `MODIFY` 是整列定义替换，不是补丁：不写 `NOT NULL` 就静默把
   这一列放宽成可空（`nullable=False` 只存在于 ORM 声明里，DDL 不带）。两个 kwarg 因此是**冗余的**
   而不是各有分工：2026-12-15 拿四发变异量过这一形状（只摘 `nullable=` / 只摘
   `existing_nullable=` / 两个都摘 / 把后者直接写错成 `True`），
   **任给其一都渲染 `NOT NULL` 且双流比对全绿，只有两个都不给才渲染 `NULL` 并红在
   `test_migration_ddl_is_equivalent_to_model_ddl`**。逐条渲染结果、以及它们各跑在哪一枚
   revision 上，留在归档台账 `docs/archive/p7-round1.md.2026-12-15.md` 的读数 A-2——
   本文件不复述枚数，那批量具有一部分落在一枚后来撤档的 revision 上。
   本文件此前那句「Alembic 靠 `existing_nullable` 决定渲染时是否重述，给错不会崩、会改错」
   **是错的**——写错它并不改错。口径不变（两个一起给），改的是它的理由：给两个是为了
   「摘掉任一个仍是对的」，不是为了「第二个另有职责」——没有任何一道闸在守这两个 kwarg，
   所以这里的冗余是便宜的保险而不是装饰，别把它收敛成一处。同一形状下
   `COMMENT` 也属于「不重述就被抹掉」的那一维：`ingest_job.status` 今天没有列注释（模型没声明），
   所以本文件不需要重述它；**给这一列加注释的下一位必须同时把它加进这里的 type 之外**，否则
   `upgrade head` 之后注释静默消失，而模型侧仍声明着它。
5. **`ix_ingest_job_status_run_after` / `ix_ingest_job_kind_status` 不动**。索引按值建，枚举加
   成员不改索引形状；`rejected` 行不会写 `run_after`（`settle.abandon` 刻意不写：终态给一个
   「下次可跑时间」是假承诺），所以也不会进那两条索引的热区。
6. downgrade 只把定义收窄回五个值，**不先删行**：库里存在 `rejected` 行时这条 ALTER 在 strict
   模式下会撞 1265（`Data truncated`）而失败——这是**故意让它失败**，把「有作业的终态要被抹掉」
   变成一次显式的运维决定，而不是悄悄把它们的 status 洗成 ''。运维顺序是先清/改那些行再降级。
   2026-12-13 在真库上按这条跑过：`alembic downgrade 0004_qa_degraded_codes` 报
   `(1265, "Data truncated for column 'status' at row 1")`，SQL 就是本文件渲染出的那条 ALTER，
   且失败后 `alembic current` 仍停在 `0005_job_rejected_status (head)`、那行 `rejected` 原样还在
   （DDL 非事务，但版本戳是 DML 且随事务回滚——所以「半途降级」这个担心在这里不成立）。
   要把 1265 与「有人写了个非法枚举值」区分开只能靠上下文：**两者是同一个错误码、同一句话**
   （同一轮量到 `insert ... values ('parse','not_a_status',…)` 也是 1265 同一文案）。

生成方式：手写，与 0002 / 0003 / 0004 同一条理由（`migrations/env.py:24` 在 import 期反射真实
MySQL，本机不一定有跑着的库）。与模型的一致性由 `tests/test_migrations.py` 的两条 DDL 流离线
比对把关——本 revision 让折叠器第一次认 `MODIFY COLUMN` 这一形：它**只折迁移侧**（把 CREATE
TABLE 里那一列的定义原地替换成 ALTER 的文本），模型侧仍拿自己声明的那条去比，所以「迁移改的
枚举串与模型不一致」照旧红。配套 `test_folding_of_modify_does_not_hide_a_spec_drift` 钉住这点。

真实 MySQL 8.4 复核：**2026-12-13 已跑**（8.4.13，`make up-local-stack` 起的一次性隔离栈，
库 `kb_mig_probe`，量具是一段一次性 pymysql 脚本 + `uv run alembic`，读数汇总见
`rules/migrations.md`）。`rejected` 这个值域在真库上写进去并回读成功过（裸 INSERT，不是业务写
路径——后者属步 L 的整链用例）；末尾追加 INPLACE/INSTANT 两侧与 downgrade 的 1265 形状都见上面
第 1、6 条。**仍待验**的只剩业务写路径：`settle.abandon` 真把一行判死写进真库、以及那行此后
不再被 `claim` 领走。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0005_job_rejected_status"
down_revision: str | None = "0004_qa_degraded_codes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: 本 revision 前后两版取值集合，都**逐字冻结**在这里，不由 `JobStatus` 反推。
#:
#: 理由是迁移的不可变性：revision 引用活模型，等于让「今天代码里有哪些成员」改写历史。P7 若再加
#: 一个 `JobStatus.XXX`，一个从没跑过 0005 的新库会把它一并加进 0005 的 DDL 里——那道 ALTER 从未
#: 被评审过，而两个不同时刻建出来的库定义不同，没有任何地方会说这件事。冻结之后同一件事变成
#: 门禁红：模型的 CREATE 有 6 个值、迁移侧最后落到的定义只有 5 个，`test_migrations.py` 立刻不认
#: （新值只可能追加在末尾这一维由 `test_no_enum_column_moves_a_live_value` 按前缀链钉，全族同一条）。
_PREVIOUS_VALUES = ("pending", "running", "succeeded", "failed", "canceled")
_REJECTED_VALUES = (*_PREVIOUS_VALUES, "rejected")


def _enum(values: tuple[str, ...]) -> sa.Enum:
    """与 `enum_column` 同形：落库存 value（小写串），不建命名类型（`name=None`）。

    这里不能直接用 `db/models/enums.py:enum_column`——它接的是枚举**类**，那正是上面要避免的
    活引用。MySQL 的 `ENUM` 是内联定义，`name=None` 挡掉 SQLAlchemy 给 PostgreSQL 起名那套。
    """
    return sa.Enum(*values, name=None, native_enum=True)


def upgrade() -> None:
    op.alter_column(
        "ingest_job",
        "status",
        existing_type=_enum(_PREVIOUS_VALUES),
        type_=_enum(_REJECTED_VALUES),
        existing_nullable=False,
        nullable=False,
    )


def downgrade() -> None:
    op.alter_column(
        "ingest_job",
        "status",
        existing_type=_enum(_REJECTED_VALUES),
        type_=_enum(_PREVIOUS_VALUES),
        existing_nullable=False,
        nullable=False,
    )
