r"""运维快照读端在真 MySQL 8.4 上的读数（默认 skip）。

`tests/test_api_ops_metrics.py` 那批跑在 SQLite + `TestClient` 上，钉的是**契约形状**：角色闸排在
八张表任何一次聚合读之前、六档状态与 `JobStatus` 成员全集同集、`_tally` 的两种定序、
窗口只折第③④区、`window_hours` 两支不同码、有界读越界那发 422。本文件一条都不重复，
只取 SQLite 结构性给不出的读数——每一发旁边写着「为什么替身级出不来」。
`src/kb/services/ops/reads.py` 有两处 docstring 按名字点了这个文件（`_enumerated` 的逐格读数、
`_summed` 的「两种非空形状来自两台引擎」），本文件就是那两张支票的兑现方。

八组读数：

1. **库形状与会话前提**（S1）。`ingest_job.status` 在库里**此刻**真是六成员 ENUM 且**声明序**
   与 `JobStatus` 逐字相同（DDL 与代码是两条独立来源，替身级只比得上代码那一半），而它的
   `information_schema.columns.collation_name` **非 NULL**（`utf8mb4_0900_ai_ci`）——首跑红过一发，
   否证的是本发自己的前提「ENUM 列不该有串排序规则」。ENUM 在 MySQL 里就是串类型，而这一格正是
   S6 那笔大小写折叠的机制所在：折叠打在**列**的排序规则上。与规矩 11 那条
   「`column_default IS NULL` 不等于没有默认值」同族而方向相反；
   `qa_message.refusal_reason` 是 `varchar(64) utf8mb4_0900_ai_ci` 而不是枚举（S6 折叠的另一因）；
   以及四条**后几发的承重前提**做成断言而不是模块头说明：应用那条连接的 `@@collation_connection`
   是 `utf8mb4_0900_ai_ci`、`@@sql_mode` 同时含 `STRICT_TRANS_TABLES` 与 `ONLY_FULL_GROUP_BY`、
   `@@transaction_isolation` 是 `REPEATABLE-READ`、`@@time_zone` 是 `SYSTEM`（我方连接不自设时区，
   这是 `reads.py` 口径七那句「MySQL 的 `now()` 取会话时区」在本通路成立的前提）。
2. **脏 status 折叠后的闭合性**（S2，`_enumerated` 那段承诺的本体）。非严格模式把 `'bogus'`
   静默折成空串（严格模式同句撞 1265，两档都量），于是库里存的**不是**写进去的那串；快照把它数进
   `unrecognized_status_rows` 且六档相加 + 未建模 = 裸 SQL 独立数出的总行数（闭合性靠独立通路，
   不靠 tally 自己相加）。**最尖的一格是它只被数到一次**：同一行进了 `unrecognized_status_rows`
   却对 `by_kind` 整个隐身——`by_kind` 的谓词带 `status in (pending, running)`，脏值不是 live 档，
   于是 `by_kind.unrecognized` 也回 0。「按 kind 看积压」这一格对它是**瞎的**，而响应里没有任何
   一句话说这件事（规矩 10：两格各说一件事，这里缺的是第三句）。
3. **会话时钟偏移在**读端**的后果**（S3）。一条把 `time_zone` 拨到 `+08:00` 的连接写下的
   `now(6)` 落进 `run_after`，而读端比的是应用侧 `utc_now()`（naive UTC）——于是一条**根本没延迟**
   的作业被数成 `deferred=1`，`oldest_pending_at` 落在 `generated_at` **之后**约 8 小时（界面积压
   算出来是负数），而一条真被卡住的 `running` 行因 `locked_at` 在未来而**永不进** `stale_running`。
   最后那一格的代价不止运维看不见：`workers` 侧回收滞留作业的谓词同形，所以那行也**不会被重领**。
4. **同一形状写在 UTC 钟上三格全部正常**（S4，S3 的对照）。同一枚偏钟连接上改用
   `utc_timestamp(6)` 写同样两行 → `deferred=0`、`oldest_pending_at <= generated_at`、
   `stale_running=1`。没有这一发，S3 只能说明「我们的读法奇怪」而不能说明**成因在写侧的钟**。
5. **`SUM()` 在这台引擎上的形状**（S5，兑现 `_summed` 那句「不是防御性写法」）。有行时
   `sum(int 列)` 回 `Decimal`、`sum(case … else 0)` 回 `Decimal('0')`、`count(*)` 回 `int`、
   空集回 `None`；而快照交出的对应字段 `type(...) is int`。SQLite 只给得出 `int` 与 `None` 那两态，
   所以「`Decimal` 也折得动」这件事在替身级是**恒真**的断言。
6. **开放集 tally 的分组吃排序规则折叠**（S6）。两行只差大小写的 `refusal_reason` 在
   `refusal_reasons.entries` 里**并成一档**（现量 1 条 count=2）而 `refused_answers` 仍是 2
   （计数闭合而拆分丢失）；同一分组套 `cast(... as binary)` 就分得开（现量 2 行）。
   **这一发放宽了 `tests/test_api_audit_mysql.py` 格 6 那句「折叠打在等值过滤器上」**——
   分组也吃，于是「两种写法各占一行」这个界面预期在真库上不成立。
7. **`ONLY_FULL_GROUP_BY` 真 armed 而读端躲过它**（S7）。同一 Session 里发一条「select 带 cast /
   group by 不带」的等价语句撞 1055（旗标不是装饰），而 `_status_bucket` 那种「软删桶 + 状态档」
   合并分组照跑通过并交出闭合的文档账面。**顺带否证 `_status_bucket` 那句因果**：把同一个表达式
   **按相同文本写两遍**（select 与 group_by 各一份）**不报 1055**——报的是「两侧表达式不一致」，
   不是「两次独立构造」。复用同一对象挡的是漂移，不是必然报错。
8. **一次快照就是同一个读视图**（S8）。本层第一条触表读是**角色闸那条**（`_require_role` 的窄读，
   不带 `FOR UPDATE`），它一建立一致性视图，后面的聚合读与第二次快照就都看不见别处提交的变更——
   所以 `reads.py` 口径六那句「五区之间**可能不闭合**」在默认隔离级下**不成立**（登记为改口项）；
   换一条 Session 才读到新账，而同一条事务里**平铺的** `for update` 读到的是**最新**（规矩 15 那句
   「锁挡得住别人同时改，挡不住别人已经改完」的反向那半：视图管普通读，不管锁定读）。
   **另交一条立项没有的形状**（首跑红过一发，MySQL 8.4.13）：同一句锁定读把谓词包进**派生表**，
   回来的却是旧账——派生表按本事务的一致读视图物化，`for update` 锁的是那枚临时表而不是基表行，
   且零报错。所以规矩 15 那句修法有一条**写法前提**：锁定读不许经派生表。这一条与优化器计划绑定，
   换版本要重读而不是改断言。

**本文件的破坏范围**：只在指定库上跑 `alembic upgrade head`（不 downgrade；指到的库若已在 head
这一句就是空转），删除范围**只有自己的两枚租户**（990_120 / 990_122）。占用判据**必须排除本文件**：
`grep -rhn "^_\(OTHER_\)\?TENANT = " tests/*.py --exclude=test_api_ops_metrics_mysql.py`
`| sed 's/.*= //' | sort -u` 现量回 `1`、990_001、990_101~990_105、990_107~990_119、990_121、
991_001 与一枚派生 `_TENANT + 1`（120 / 122 因此未占）。夹具指到主栈那个 `kb` 库或空库名时**当场
skip**——与 `tests/test_api_audit_mysql.py` 同一条口径。**本文件不建库也不删库，也不发任何改
`auto_increment` 的写**；脏值那一族只在 S2 的两枚非严格模式 INSERT 上发生，且都落在自己的租户里。

**一切读数只走应用那条连接**（规矩 12）：`mysql` 命令行那根管子的 `@@collation_connection` 是
`latin1_swedish_ci`（PAD SPACE），同一句比较会给出相反的答案——本档 S1 / S6 / S7 的断言全都建立在
串比较上，用 CLI 读数当依据会当场造出假事实。

跑法（口令取法见 `.claude/rules/environment.md`）：

    RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=3306 MYSQL_USER=kb \
      MYSQL_PASSWORD=xxx MYSQL_DATABASE=kb_p7r3 \
      uv run pytest tests/test_api_ops_metrics_mysql.py -q --no-cov -rs

`mysql8_engine` 那两道 skip（没配口令 / 不是 8.x）在本档**仍是 skip 而不是 fail**——
看 passed 数不要看退出码（规矩 24）。S8 的视图读数依赖 `REPEATABLE-READ`（S1 已把它钉成断言），
换隔离级那一发会红在前提上而不是红在一次偶然的旧账上。
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

import factories as f
from kb.db.models import Tenant
from kb.db.models.common import utc_now
from kb.db.models.enums import JobKind, JobStatus, MessageRole
from kb.db.models.job import CLAIM_TIMEOUT_SECONDS
from kb.services.acl.guards import require_ops_reader
from kb.services.ops.reads import read_ops_snapshot
from mysql_race_support import SessionBook, mysql8_engine

pytestmark = pytest.mark.integration

if os.environ.get("RUN_INTEGRATION") != "1":
    pytest.skip(
        "集成测试需显式开启：RUN_INTEGRATION=1（且 MYSQL_* 指得到一个真 MySQL）",
        allow_module_level=True,
    )

REPO_ROOT = Path(__file__).resolve().parents[1]

_TENANT = 990_120
#: S5 的「空集那一支」要真有一个人能过闸、而账面一条内容都没有的租户：直接拿一个不存在的
#: `tenant_id` 过不了角色闸（`unknown_user` → 403），而 `_summed` 的 NULL→0 翻译恰好只能从
#: **跑通了的那次快照**里读出来。
_OTHER_TENANT = 990_122

#: 行锁超时。S8 末发要拿一条 `for update` 读到最新值，等满 1205 就成了另一件事；两秒是
#: 「真在等」与「压根不等」的分界（同 `test_api_audit_mysql.py` 的取向）。
_LOCK_WAIT_SECONDS = 2
_LOCK_WAIT_STATEMENT = "set session innodb_lock_wait_timeout = {seconds}"

#: S2 的脏值只能由**摘掉严格模式**的写者造成（生产写者走 ORM，永远交合法档）。只在**那一条
#: Session** 上生效，`NullPool` 下活不过提交——所以回读排在新会话里，判据是「值已落库」
#: 而不是「会话变量还挂着」。
_LENIENT_MODE = "NO_ENGINE_SUBSTITUTION"

#: S1 的四条前提：后五发每一发的承重都挂在它们上面，做成断言而不是模块头说明。
_APP_COLLATION = "utf8mb4_0900_ai_ci"
_REQUIRED_SQL_MODE = ("STRICT_TRANS_TABLES", "ONLY_FULL_GROUP_BY")
_REQUIRED_ISOLATION = "REPEATABLE-READ"

_MYSQL_ENUM_VALUE_CODE = 1265
_MYSQL_GROUP_BY_CODE = 1055

#: S3 / S4 的靶子钟区。与 `test_api_audit_mysql.py` 的 R3b 同值同理由：刻意拨而不是等它偏——
#: 本机 `system_time_zone=UTC` 是容器的运气，不是我方的设置（全仓零处设 `time_zone`）。
_OFFSET_ZONE = "+08:00"
_OFFSET_HOURS = 8
#: 那行 `running` 自认「30 分钟前被领走」。比 `CLAIM_TIMEOUT_SECONDS`（15 分钟）宽一倍，
#: 于是「本该算滞留」在两种口径下都不含糊。
_STUCK_MINUTES = 30

#: S2 的脏串与 S6 的两枚拼写：都是**库里出现过的形状**而不是刁钻构造（`refusal_reason` 那两枚
#: 是同一条降级码在两个写者手里的两种大小写写法）。
_DIRTY_STATUS = "bogus"
_REFUSAL_SPELLINGS = ("No_Content", "no_content")

#: S7 负对照的两段分组表达式：**文本一致**与**文本不一致**是两个下场，本发要把分界量出来。
_BUCKET_TEXT = (
    "case when deleted_at is not null then :lit else cast(status as char) end"
)
_SPLIT_TEXT = "case when deleted_at is not null then :lit else status end"


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    eng = mysql8_engine(lock_wait_seconds=_LOCK_WAIT_SECONDS, statement=_LOCK_WAIT_STATEMENT)
    database = str(eng.url.database or "")
    if database in ("", "kb"):
        pytest.skip(
            f"MYSQL_DATABASE 指向 {database!r}：本文件会跑 alembic upgrade head，"
            "只允许指已升到 head（或可被升到 head）的 scratch 库"
        )
    config = Config()
    config.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    command.upgrade(config, "head")
    _wipe(eng)
    yield eng
    _wipe(eng)
    eng.dispose()


@pytest.fixture()
def book(engine: Engine) -> Iterator[SessionBook]:
    holder = SessionBook(engine)
    _wipe(engine)
    yield holder
    holder.close_all()
    _wipe(engine)


def _wipe(eng: Engine) -> None:
    """只删本文件的两枚租户。表名是写死的字面量，不是外来输入；别家的库与租户一个字都不碰。

    次序按外键边来：`chunk` / `document_version` / `ingest_job` 挂着 `document`，
    `document` 挂着 `knowledge_base`（RESTRICT），`qa_message` 挂着 `qa_session` 而后者挂着
    `user`。先叶子后根，反过来会被 RESTRICT 拦住——**拦住也不会报错给调用方**，只会让下一发
    在残留行上读出一份不属于它的账面。
    """
    with eng.begin() as conn:
        for table in (
            "ingest_job",
            "chunk",
            "document_version",
            "document",
            "knowledge_base",
            "qa_message",
            "qa_session",
            "user",
        ):
            for tenant in (_TENANT, _OTHER_TENANT):
                conn.execute(text(f"delete from {table} where tenant_id = :t"), {"t": tenant})
        for tenant in (_TENANT, _OTHER_TENANT):
            conn.execute(text("delete from tenant where id = :t"), {"t": tenant})


# --------------------------------------------------------------- 共用量具


def _column(
    book: SessionBook, table: str, column: str
) -> tuple[str, str, str | None]:
    """库里**此刻**的 `(data_type, column_type, collation)`。

    走 `information_schema` 而不是引建形语句：`0005_job_rejected_status` 那条 ALTER 在线渲染出的
    ENUM 列表是一回事，这座库被升到 head 之后真正长出的成员表是另一回事——本档要审的是后者
    （`tests/test_migrations.py` 那条离线比对已经管过前者）。
    """
    session = book.make()
    found = session.execute(
        text(
            "select data_type, column_type, collation_name from information_schema.columns "
            "where table_schema = database() and table_name = :t and column_name = :c"
        ),
        {"t": table, "c": column},
    ).all()
    assert len(found) == 1, f"{table}.{column} 在库里出现 {len(found)} 次"
    data_type, column_type, collation = found[0]
    return str(data_type), str(column_type), None if collation is None else str(collation)


def _session_var(book: SessionBook, name: str) -> str:
    """应用那条连接上的会话变量。**刻意不**从 `mysql` 命令行取（模块头那条纪律）。"""
    session = book.make()
    return str(session.execute(text(f"select @@{name}")).scalar())


def _errno(error: BaseException | None) -> int | None:
    """从异常里取 MySQL 错误号；取不到回 `None`（成功那一支就是 `None`）。"""
    if error is None:
        return None
    original = getattr(error, "orig", None)
    args = getattr(original, "args", ())
    if args and isinstance(args[0], int):
        return int(args[0])
    match = re.search(r"\((\d{3,5}),", str(error))
    return int(match.group(1)) if match else None


def _attempt(book: SessionBook, statement: str, **params: object) -> int | None:
    """在一条新会话上跑裸 SQL，回 MySQL 错误号（成功回 `None`）。

    刻意不重抛也不断言：本档的读数就是错误号本身。而 `None` 只说「这条语句没报错」——
    规矩 12 要求写完回读，所以「落没落」一律由调用方另发一条 SELECT 判。
    """
    session = book.make()
    try:
        session.execute(text(statement), params)
        session.commit()
    except SQLAlchemyError as exc:
        session.rollback()
        return _errno(exc)
    return None


def _write_off_mode(book: SessionBook, statement: str, **params: object) -> int | None:
    """先摘掉严格模式再写（S2 唯一的入库通路）。

    两句必须落在**同一条物理连接**上，`NullPool` 下才成立（一个 Session 一条连接）。
    """
    session = book.make()
    session.execute(text(f"set session sql_mode = '{_LENIENT_MODE}'"))
    try:
        session.execute(text(statement), params)
        session.commit()
    except SQLAlchemyError as exc:
        session.rollback()
        return _errno(exc)
    return None


def _write_shifted_clock(
    book: SessionBook, statement: str, zone: str, **params: object
) -> int | None:
    """把这条连接的钟拨到 `zone` 再写（S3 / S4 的入库通路）。

    `zone=""` 读作「不拨」——用于 S4 里那些**根本不碰会话钟**的写句，避免两发用两套建立方式。
    """
    session = book.make()
    if zone:
        session.execute(text(f"set session time_zone = '{zone}'"))
    try:
        session.execute(text(statement), params)
        session.commit()
    except SQLAlchemyError as exc:
        session.rollback()
        return _errno(exc)
    return None


def _scalar(book: SessionBook, statement: str, **params: object) -> Any:
    """在新会话上取一个标量（回读通道，与写通道不同连接）。"""
    session = book.make()
    return session.execute(text(statement), params).scalar()


@dataclass(frozen=True, slots=True)
class _World:
    """一发快照需要的最小账面：两枚租户各一个人（第二枚租户**只有人**，零内容行）。"""

    auditor_id: int
    blank_auditor_id: int


def _seed(book: SessionBook) -> _World:
    """建账面并**提交**：后面的格子用另一条 Session 读（`NullPool` ⇒ 另一条物理连接）。

    人走 `f.make_user` 而不是名册的 `create_user`——后者要口令，而本档一发都不验凭据。
    租户**直构**：`f.make_tenant` 既不收 `id` 也不收 `name`，而本档全部 `tenant_id` 谓词与
    `_wipe` 都按两枚固定号点名。`_OTHER_TENANT` 也放一枚 auditor，理由见 `_OTHER_TENANT` 的注释。
    """
    session = book.make()
    tenant = Tenant(id=_TENANT, name="运维快照复核", slug=f"p8r3-ops-{_TENANT}")
    blank = Tenant(id=_OTHER_TENANT, name="空账面租户", slug=f"p8r3-ops-{_OTHER_TENANT}")
    session.add_all([tenant, blank])
    session.flush()
    auditor = f.make_user(session, tenant, "ops-reader", role="auditor")
    blank_auditor = f.make_user(session, blank, "ops-reader", role="auditor")
    world = _World(
        auditor_id=int(auditor.id),
        blank_auditor_id=int(blank_auditor.id),
    )
    session.commit()
    return world


def _snapshot(book: SessionBook, world: _World) -> Any:
    """在**一条新 Session、因此一个新事务**上跑一次快照（各发刻意不传 `window_hours`）。

    「新 Session」这一格在 S8 里是断言对象而不是方便写法：界面「刷新一次」拿到新数的前提是
    新事务，不是新请求。
    刻意不传 `breaker`：那一格**与库无关**——熔断状态活在进程内存的锁内字典里，不落任何一张表，
    所以真库档一律走「不装配」那一支（`instrumented is False`）。装配了会交出什么，由
    `tests/test_api_ops_metrics.py` 验 HTTP 通路、`tests/test_llm_breaker.py` 验投影本身。
    """
    return read_ops_snapshot(
        book.make(),
        tenant_id=_TENANT,
        operator_id=world.auditor_id,
    )


def _insert_job(
    book: SessionBook,
    *,
    kind: str = JobKind.PARSE.value,
    status: str = JobStatus.PENDING.value,
    zone: str = "",
    created_at: str = "",
    run_after: str = "",
    locked_at: str = "",
) -> int | None:
    """排一行作业，回错误号。

    三个时间列收的是 **SQL 片段而不是时刻**——本档要的正是「写侧用自己的钟写下的一列」，
    把它翻成 Python 侧的 `datetime` 就等于替写者把时区修好，S3 那一发会因此恒绿。
    `created_at` 留空是**故意的**：让 DDL 那个 `server_default=func.now()` 兑现，那正是一个
    不写时间列的普通 INSERT 在偏钟连接上的真实下场（同 `test_api_audit_mysql.py` R3b 那条机制，
    换了张表）。S4 显式给它 UTC 片段——否则它仍吃偏钟默认，`oldest_pending_at` 那一格还是旧账。
    """
    columns = ["tenant_id", "kind", "status", "payload", "attempts", "max_attempts"]
    values = [":t", ":k", ":s", "json_object()", "0", "3"]
    for name, fragment in (
        ("created_at", created_at),
        ("run_after", run_after),
        ("locked_at", locked_at),
    ):
        if fragment:
            columns.append(name)
            values.append(fragment)
    statement = (
        f"insert into ingest_job ({', '.join(columns)}) values ({', '.join(values)})"
    )
    return _write_shifted_clock(
        book, statement, zone, t=_TENANT, k=kind, s=status
    )


def _seed_chunk_chain(book: SessionBook, tokens: tuple[int, ...]) -> None:
    """库 → 文档 → 版本 → 块，走工厂（ORM 通路，带微秒的 `created_at`）。

    用工厂而不是裸 SQL：本档第②区要的是「生产写者真落下的形状」，而 `chunk.token_count` 的
    默认值、`is_active` 的默认值都是写侧口径的一部分——裸 SQL 会把它们替我填成我猜的数。
    """
    session = book.make()
    tenant = session.get(Tenant, _TENANT)
    assert tenant is not None
    kb = f.make_kb(session, tenant, slug="ops")
    document = f.make_document(session, tenant, kb)
    version = f.make_version(session, tenant, document)
    for ordinal, token_count in enumerate(tokens):
        f.make_chunk(
            session,
            tenant,
            version,
            ordinal=ordinal,
            token_count=token_count,
            # 第一枚算「可见」，其余关着：`chunk_rows` 与 `chunk_visible_rows` 的差额
            # 要真有值，否则两格恒等，读端那条「差额不是丢了的块」的承诺没有样本。
            is_active=ordinal == 0,
        )
    session.commit()


def _seed_answers(book: SessionBook, world: _World, reasons: tuple[str, ...]) -> None:
    """窗口内 N 条 assistant 答案，逐条带一枚 `refusal_reason`。"""
    session = book.make()
    tenant = session.get(Tenant, _TENANT)
    assert tenant is not None
    qa = f.make_qa_session(session, tenant, world.auditor_id)
    for ordinal, reason in enumerate(reasons):
        f.make_qa_message(
            session,
            tenant,
            qa,
            ordinal=ordinal * 2 + 1,
            role=MessageRole.ASSISTANT.value,
            refusal_reason=reason,
            latency_ms=100 + ordinal,
            tokens_output=40,
        )
    session.commit()


# ------------------------------------------------------------------ S1 库形状


def test_the_library_shape_and_session_preconditions_underneath_the_snapshot(
    book: SessionBook,
) -> None:
    """S1：这座库此刻真的长什么样，以及应用那条连接真的带着哪些旗标。

    **替身级给不出**：SQLite 上 `ingest_job.status` 就是 `VARCHAR` + 一个 CHECK（或干脆没有），
    「库里有没有这一档」与「代码里有没有这一档」在替身级是**同一件事**，所以那条对拍只能证代码
    自洽；而会话变量在 SQLite 上压根不存在——`ONLY_FULL_GROUP_BY` 与 `REPEATABLE-READ` 是 S7 /
    S8 整组的承重前提，前提不成立时那两发红得毫无信息量，故在此先钉。

    ENUM 成员**按声明序**逐字比：`enums.py` 那句「追加在末尾而非插在 `FAILED` 之后」讲的是
    MySQL 只在末尾追加成员才可 INPLACE，而这句话只有读库此刻的成员序才量得到。

    **本发跑红过一次，否证的是它自己的前提**（2026-12-21）：原先写的是「ENUM 列不该有串排序规则」
    并断 `collation_name` 为 NULL——实得 `utf8mb4_0900_ai_ci`。ENUM 在 MySQL 里**就是串类型**，
    带列级排序规则。这一格因此不是装饰而是 S6 那笔折叠的**机制所在**：大小写折叠打在**列**的排序
    规则上，与连接那枚恰好同名。同族方向相反的一条是规矩 11 那句「`column_default IS NULL` 不等于
    没有默认值」——`information_schema` 的两列都不按「枚举不是串 / 无 DEFAULT 子句」说话。
    """
    data_type, column_type, collation = _column(book, "ingest_job", "status")
    members = tuple(re.findall(r"'([^']*)'", column_type))

    assert data_type == "enum", f"库里的 status 不是 ENUM 而是 {data_type}：S2 整组失效"
    assert collation == _APP_COLLATION, (
        f"ingest_job.status 的列排序规则是 {collation}：S6 那笔折叠的射程要按列重算"
    )
    assert members == tuple(status.value for status in JobStatus), (
        f"库里的成员表 {members} 与代码声明序不一致（`rejected` 必须追加在末尾）"
    )

    reason_type, reason_definition, reason_collation = _column(
        book, "qa_message", "refusal_reason"
    )
    assert reason_type == "varchar", f"refusal_reason 实为 {reason_type}：S6 的折叠前提变了"
    assert reason_collation == _APP_COLLATION, (
        f"refusal_reason 的排序规则是 {reason_collation}，S6 的读数不再成立"
    )
    assert "(64)" in reason_definition, f"列宽读数不是 varchar(64)：{reason_definition}"

    assert _session_var(book, "collation_connection") == _APP_COLLATION
    sql_mode = _session_var(book, "sql_mode")
    for flag in _REQUIRED_SQL_MODE:
        assert flag in sql_mode, f"这座库的 sql_mode 缺 {flag}（实为 {sql_mode}）：S2 / S7 失效"
    assert _session_var(book, "transaction_isolation") == _REQUIRED_ISOLATION
    # 口径七的接缝：读端不自设时区，所以「偏钟写者」只能来自库外那条通路。
    assert _session_var(book, "time_zone") == "SYSTEM"


# -------------------------------------------------- S2 脏 status 折叠后的闭合性


def test_a_status_outside_the_enum_folds_to_empty_string_and_lands_in_unrecognized(
    book: SessionBook,
) -> None:
    """S2：`_enumerated` 那句「匹配是逐字相等」在真库上到底匹配掉了什么。

    三件事一次量齐：非成员值**进了库**（非严格模式折成空串而不是拒写）、读端**数得到它**、
    数到它的那一格**只有** `unrecognized_status_rows`。闭合性那条按裸 SQL 独立数出的总行比对，
    不拿 tally 自己相加——否则「六档全 0 + 未建模 0」也能自证闭合。

    **替身级给不出**：SQLite 侧同一行脏值要么在行加载期抛裸 `LookupError`（⇒ 500），要么
    原样读回 `'bogus'`（⇒ 落进未建模但**库里存的还是写进去的那串**）。「库里存的不是写进去的」
    这一族只在真 MySQL 上有载体。
    """
    world = _seed(book)
    strict = (
        "insert into ingest_job (tenant_id, kind, status, payload, attempts, max_attempts) "
        "values (:t, :k, :s, json_object(), 0, 3)"
    )
    #: 正对照：严格模式**拒写**，且拒了就是没落（回读而不是信 rowcount，规矩 12）。
    assert _attempt(book, strict, t=_TENANT, k=JobKind.EMBED.value, s=_DIRTY_STATUS) == (
        _MYSQL_ENUM_VALUE_CODE
    )
    assert _scalar(
        book,
        "select count(*) from ingest_job where tenant_id = :t and kind = 'embed'",
        t=_TENANT,
    ) == 0

    assert _write_off_mode(
        book, strict, t=_TENANT, k=JobKind.EMBED.value, s=_DIRTY_STATUS
    ) is None
    #: 库里那一列此刻是空串，而不是 `'bogus'`、也不是 `NULL`。
    folded = _scalar(
        book,
        "select cast(status as char) from ingest_job where tenant_id = :t and kind = 'embed'",
        t=_TENANT,
    )
    assert str(folded) == "", f"折叠后的库里值不是空串而是 {folded!r}"

    queue = _snapshot(book, world).queue
    assert queue.unrecognized_status_rows == 1
    declared = (
        queue.pending,
        queue.running,
        queue.succeeded,
        queue.failed,
        queue.canceled,
        queue.rejected,
    )
    assert declared == (0, 0, 0, 0, 0, 0), "脏值串进了某一档：匹配不再逐字相等"
    total = _scalar(book, "select count(*) from ingest_job where tenant_id = :t", t=_TENANT)
    assert sum(declared) + queue.unrecognized_status_rows == int(str(total))

    #: 本发最尖的一格：同一行对 `by_kind` **完全隐身**——它的 status 不是 live 档，被
    #: `status in (pending, running)` 挡在分组之外，于是连 `by_kind.unrecognized` 都不数它。
    #: 响应里没有任何一句话说「按 kind 看的那一格漏了一条」，界面把 by_kind 画成空表时，
    #: 运维读到的是「没有活着的作业」而不是「有一行读不懂的作业」。
    assert all(count == 0 for _, count in queue.by_kind.entries)
    assert queue.by_kind.unrecognized == 0, (
        "by_kind 也数到了脏值：上面那句「隐身」不再成立，reads.py 的口径要跟着改"
    )


# ------------------------------------------------------- S3 / S4 会话时钟的偏移


def test_rows_written_on_a_shifted_session_clock_read_as_not_yet_due(
    book: SessionBook,
) -> None:
    """S3：一条 `time_zone=+08:00` 的写者落下两行，读端三格全部反过来。

    **替身级结构上给不出**：SQLite 的 `now()` 回的是 UTC 串且**不认会话时区**，所以「写侧的钟
    与读侧的钟不是同一个」这件事在替身级无法被造出来——而 `reads.py` 口径七专门为了避免它才
    选了应用侧 `utc_now()`。这一发证的是那枚选择**剩下的**风险：读端没错，错的是它读到的行。

    三格各说一件事（规矩 10）：`deferred` 把没延迟的作业数成延迟；`oldest_pending_at` 让界面积压
    算成负数；`stale_running` 让真卡住的作业永远不进滞留那一格。**最后一格最贵**，因为
    `workers` 侧回收滞留作业的谓词同形，那一行因此也不会被重领。
    """
    world = _seed(book)
    assert _insert_job(
        book,
        status=JobStatus.PENDING.value,
        zone=_OFFSET_ZONE,
        run_after="now(6)",
    ) is None
    assert _insert_job(
        book,
        status=JobStatus.RUNNING.value,
        zone=_OFFSET_ZONE,
        locked_at=f"now(6) - interval {_STUCK_MINUTES} minute",
    ) is None

    snapshot = _snapshot(book, world)
    queue = snapshot.queue

    assert queue.pending == 1 and queue.running == 1
    assert queue.deferred == 1, "一条没延迟的作业被数成延迟"
    assert queue.oldest_pending_at is not None
    skew = queue.oldest_pending_at - snapshot.generated_at
    assert skew > timedelta(0), "积压时刻落在 generated_at 之前：S3 的靶子没打上"
    assert timedelta(hours=_OFFSET_HOURS - 1) < skew < timedelta(hours=_OFFSET_HOURS + 1), (
        f"偏移量不是 8 小时量级而是 {skew}：会话钟那条机制今天变了"
    )
    assert queue.stale_running == 0

    #: 那行 running 在库自己的 UTC 视图里 `locked_at` 还在**未来**，而且未来超过一个租约——
    #: 「本该算滞留」这句话不是我按写者意图猜的，是拿 UTC 钟与 `CLAIM_TIMEOUT_SECONDS` 比出来的。
    drift = _scalar(
        book,
        "select timestampdiff(second, locked_at, utc_timestamp(6)) from ingest_job "
        "where tenant_id = :t and status = 'running'",
        t=_TENANT,
    )
    assert int(str(drift)) < -CLAIM_TIMEOUT_SECONDS, (
        f"locked_at 相对 UTC 只偏了 {drift} 秒，不构成「租约早已过而读端看不见」的形状"
    )


def test_the_same_shape_written_on_a_utc_clock_is_not_deferred(
    book: SessionBook,
) -> None:
    """S4：同一枚偏钟连接上改用手写 `utc_timestamp(6)`，三格全部正常。

    少了这一发，S3 只证到「我们的读法对不上」而不能归因——写一句 UTC 表达式就能翻案这件事，
    才是「成因在写侧的钟而不在我方的比较口径」的证据。**同一连接**仍然带 `+08:00`，
    所以翻案的变量只有「用哪个钟写」一枚；`created_at` 也显式走 UTC，否则它照旧吃 DDL 那个
    `func.now()` 的偏钟默认，`oldest_pending_at <= generated_at` 那一格就成了 S3 的旧账。
    """
    world = _seed(book)
    assert _insert_job(
        book,
        status=JobStatus.PENDING.value,
        zone=_OFFSET_ZONE,
        created_at="utc_timestamp(6)",
        run_after="utc_timestamp(6)",
    ) is None
    assert _insert_job(
        book,
        status=JobStatus.RUNNING.value,
        zone=_OFFSET_ZONE,
        created_at="utc_timestamp(6)",
        locked_at=f"utc_timestamp(6) - interval {_STUCK_MINUTES} minute",
    ) is None

    snapshot = _snapshot(book, world)
    queue = snapshot.queue

    assert queue.deferred == 0
    assert queue.oldest_pending_at is not None
    assert queue.oldest_pending_at <= snapshot.generated_at
    assert queue.stale_running == 1
    drift = _scalar(
        book,
        "select timestampdiff(second, locked_at, utc_timestamp(6)) from ingest_job "
        "where tenant_id = :t and status = 'running'",
        t=_TENANT,
    )
    assert int(str(drift)) > CLAIM_TIMEOUT_SECONDS


# ------------------------------------------------------- S5 SUM() 的两台引擎形状


def test_sum_comes_back_as_decimal_and_the_read_side_folds_it_to_int(
    book: SessionBook,
) -> None:
    """S5：`_summed` 标注里那「两种非空形状」在本引擎上真是 `Decimal`。

    逐列点名，不打包成一个 dict：四态各有一个不同的坏法——`count` 变 `Decimal` 说明驱动换了
    （pymysql 的 DECIMAL→Decimal 映射是这条链的地基）；`sum(case)` 回 `int` 说明 MySQL 改了
    聚合返回类型；空集回 `0` 而不是 `NULL` 会让 `_summed` 那层翻译变成死代码，而它的注释
    （「否则 `null` 会被界面读成这一格坏了」）从此是假话。

    **替身级只给得出两态**（`int` 与 `None`），所以「`Decimal` 也折得动」在 SQLite 上是恒真断言。
    诚实记一句：末段那次空账面对照**替身级也给得出**（`tests/test_api_ops_metrics.py` 的空库那发
    就是它），本发在这里重跑是因为 `Decimal` 那一半只有真库给得出，两半同发才配得上「兑现」。
    """
    world = _seed(book)
    _seed_chunk_chain(book, (120, 80, 40))
    session = book.make()
    counted, summed, case_summed = tuple(
        session.execute(
            text(
                "select count(*), sum(token_count), sum(case when 0 then 1 else 0 end) "
                "from chunk where tenant_id = :t"
            ),
            {"t": _TENANT},
        ).one()
    )
    assert type(counted) is int, f"count(*) 回 {type(counted).__name__}：驱动映射变了"
    assert isinstance(summed, Decimal), f"sum(int 列) 回 {type(summed).__name__}，非 Decimal"
    assert summed == 240
    assert isinstance(case_summed, Decimal), (
        f"sum(case … else 0) 回 {type(case_summed).__name__}，非 Decimal"
    )
    assert case_summed == 0

    #: 空集那一支：`NULL` 而不是 `0`，且这一支**不靠第二枚租户**——谓词打空即可。
    empty = _scalar(
        book,
        "select sum(token_count) from chunk where tenant_id = :t",
        t=_OTHER_TENANT,
    )
    assert empty is None, f"空集上 sum 回 {empty!r} 而不是 NULL：_summed 的翻译成了死代码"

    #: 走真读端：那三态折完之后都是 `int`，且 `type(...) is int` 而不是「等于某个整数」。
    content = _snapshot(book, world).content
    assert content.chunk_rows == 3
    assert content.chunk_visible_rows == 1
    assert type(content.chunk_tokens_estimate) is int
    assert content.chunk_tokens_estimate == 240

    #: 空账面那次快照：`sum` 交 NULL 而字段交 `0`（口径五末段在真库上的兑现），
    #: 分位数则刻意相反——那里 `None` 才是对的（「没有样本」与「样本说是 0 毫秒」相反）。
    blank = read_ops_snapshot(
        book.make(), tenant_id=_OTHER_TENANT, operator_id=world.blank_auditor_id
    )
    assert blank.content.chunk_rows == 0
    assert type(blank.content.chunk_tokens_estimate) is int
    assert blank.content.chunk_tokens_estimate == 0
    assert blank.queue.deferred == 0
    assert blank.answer.latency_p50_ms is None
    assert blank.answer.latency_samples == 0


# --------------------------------------------- S6 开放集分组的排序规则折叠


def test_the_open_set_tally_groups_by_collation_not_by_bytes(
    book: SessionBook,
) -> None:
    """S6：`refusal_reasons` 的分组吃 `utf8mb4_0900_ai_ci` 的大小写折叠。

    两条通路并排读同一批行：`group by refusal_reason`（读端用的那枚）回**一行**，
    `group by cast(refusal_reason as binary)` 回**两行**。于是「并档」是排序规则做的，
    不是我们分组前做了什么归一化——这句话只有并排那两行才是读数，否则只是猜测。

    **这一发放宽了一条既有口径**：`tests/test_api_audit_mysql.py` 格 6 把折叠记在
    「等值过滤器」上（`request_id` / `action` 的 `=`），本发证**分组也吃**。
    **替身级给不出**：SQLite 的 `=` 与 `group by` 都是字节比较，替身档那批用例结构上只会回两档，
    所以「界面别把两种写法画成两档」这类预期在替身级既测不到也挡不住。

    计数仍闭合（`refused_answers` 是 2）而**拆分丢失**：这两件事不许互相顶替（规矩 10）——
    并档不是少数了几条，是让「有两种写法在流通」这个事实从视图里消失。
    """
    world = _seed(book)
    _seed_answers(book, world, _REFUSAL_SPELLINGS)

    session = book.make()
    folded = session.execute(
        text(
            "select refusal_reason, count(*) from qa_message where tenant_id = :t "
            "group by refusal_reason"
        ),
        {"t": _TENANT},
    ).all()
    bytewise = session.execute(
        text(
            "select cast(refusal_reason as binary), count(*) from qa_message "
            "where tenant_id = :t group by cast(refusal_reason as binary)"
        ),
        {"t": _TENANT},
    ).all()
    assert len(folded) == 1, f"按排序规则分组回 {len(folded)} 行，折叠今天不发生：口径要改"
    assert len(bytewise) == 2, f"按字节分组只回 {len(bytewise)} 行，本发的靶子没打上"

    answer = _snapshot(book, world).answer
    assert answer.refused_answers == 2, "计数不闭合：并档把条数也吞了"
    assert len(answer.refusal_reasons.entries) == 1
    key, count = answer.refusal_reasons.entries[0]
    assert count == 2
    #: 留下的是**哪一枚**拼写由库里第一行的序决定，不是契约——钉成员而不钉等值。
    assert key in _REFUSAL_SPELLINGS, f"并档后留下的键不是那两枚写法之一：{key!r}"
    assert answer.answers == 2
    assert answer.questions == 0


# ------------------------------------- S7 ONLY_FULL_GROUP_BY armed 而读端躲过


def test_the_group_by_gate_is_armed_yet_the_shared_bucket_expression_passes_it(
    book: SessionBook,
) -> None:
    """S7：`_status_bucket` 的分组在 armed 的 `ONLY_FULL_GROUP_BY` 下真的过关。

    三段各有分工：
    ① 负对照证明**旗标不是装饰**——同一条连接上把 select 侧的 `cast` 从分组侧摘掉就撞 1055；
    ② 相同文本写两遍**不报错**，于是 `_status_bucket` 那句「写成两次独立构造在 MySQL 上会因
    文本不同而报 1055」的**因果是错的**：报的是「两侧表达式不一致」，不是「构造了两次」。
    复用同一对象挡的是**漂移**（改一处忘改另一处），不是必然报错——这句话要落回 reads.py。
    ③ 真读端交出闭合的文档账面：墓碑桶与状态桶同批数出，且相加等于独立数出的总行数。

    **替身级给不出**：SQLite 没有 `ONLY_FULL_GROUP_BY`，`select` 与 `group by` 表达式不一致时
    它挑任意一行的值静默交出来——替身档那批用例对这一族既不会红也不会有读数。
    """
    world = _seed(book)
    session = book.make()
    tenant = session.get(Tenant, _TENANT)
    assert tenant is not None
    kb = f.make_kb(session, tenant, slug="ops-docs")
    # `Document.status` 的列默认是 `draft`，所以「在册」那一格必须显式给 active——
    # 否则三行全落进同一档，桶账面测不出分组，而 `_status_bucket` 的 else_ 支也白跑。
    f.make_document(session, tenant, kb, title="在册", status="active")
    f.make_document(session, tenant, kb, title="已删", status="active", deleted_at=utc_now())
    f.make_document(session, tenant, kb, title="草稿", status="draft")
    session.commit()

    assert _attempt(
        book,
        f"select {_BUCKET_TEXT} b, count(*) from document "
        f"where tenant_id = :t group by {_SPLIT_TEXT}",
        t=_TENANT,
        lit="soft_deleted",
    ) == _MYSQL_GROUP_BY_CODE

    assert _attempt(
        book,
        f"select {_BUCKET_TEXT} b, count(*) from document "
        f"where tenant_id = :t group by {_BUCKET_TEXT}",
        t=_TENANT,
        lit="soft_deleted",
    ) is None

    content = _snapshot(book, world).content
    assert content.document_soft_deleted == 1
    assert content.documents.unrecognized == 0
    assert dict(content.documents.entries)["active"] == 1
    assert dict(content.documents.entries)["draft"] == 1
    total = _scalar(book, "select count(*) from document where tenant_id = :t", t=_TENANT)
    assert sum(dict(content.documents.entries).values()) + content.document_soft_deleted == int(
        str(total)
    )


# ------------------------------------------------- S8 一次快照就是同一个读视图


def test_the_snapshot_is_one_read_view_anchored_by_the_role_gate(
    book: SessionBook,
) -> None:
    """S8：视图锚在**角色闸那条窄读**上，于是「区与区之间不闭合」这句话读不出来。

    本层第一条触表读是 `guards._require_role` 的那一枚 `select cast(user.role …)`——它不带
    `FOR UPDATE`（口径七说了「本层不取锁」，而闸那条也刻意不是锁定读）。InnoDB 在 REPEATABLE READ
    下把一致性视图冻在**第一条触表普通读**上（规矩 15 的库侧事实），于是：

    - 闸跑完之后别处提交的变更，本条 Session 的聚合读**读不到**——不只是「区与区之间闭合」，
      而是整个快照停在闸那一刻；
    - 因此 `reads.py` 口径六那句「五区之间**可能不闭合**（读到 pending 少了三条而 succeeded
      没涨是完全合法的中间形状）」在默认隔离级下**不成立**：那种形状从本通路的一次快照里根本
      读不出来。登记为改口项——仍然真的对不上的只是「快照与**此刻的库**」，而不是「区与区之间」；
    - 换一条 Session 才见新账：界面「刷新一次」拿到新数的前提是**新事务**，不是新请求；
    - 同一条已锚定视图的事务里补一发 `for update` 读到的是**最新**（规矩 15 那句的反向那半：
      视图管普通读，不管锁定读），而它**不推进**那个视图。

    **替身级给不出**：SQLite 每条读都是此刻的库，没有 MVCC 快照，这四种形状一个都造不出来。

    **首跑读数（2026-12-21，MySQL 8.4.13，`kb_p7r3`）**：前三发**绿**——视图确实冻在角色闸那次
    窄读上，`reads.py` 口径六那句「五区之间可能不闭合」在本通路的**一次**快照里读不出来（登记为
    改口项，见上）。第四发**红过**，而红的不是 InnoDB 而是自己的写法：`for update` 经派生表拿到
    的是旧账。那一条量到的是本发原先没打算证的东西，已就地写成第五个断言并把因果钉住——
    别把它读成「锁定读不可靠」，平铺那一支读到最新（第四发）。
    """
    world = _seed(book)
    for _ in range(2):
        assert _insert_job(book, status=JobStatus.PENDING.value) is None

    #: 锚点：这条连接上第一次触表读就是角色闸那次窄读（`read_ops_snapshot` 内部还会再调一次，
    #: 但视图早已在第一句冻住，第二次不改变它）。
    session = book.make()
    require_ops_reader(session, tenant_id=_TENANT, user_id=world.auditor_id)

    changed = book.make()
    changed.execute(
        text("update ingest_job set status = 'failed' where tenant_id = :t"), {"t": _TENANT}
    )
    changed.commit()

    first = read_ops_snapshot(session, tenant_id=_TENANT, operator_id=world.auditor_id)
    assert first.queue.pending == 2 and first.queue.failed == 0, (
        f"闸之后别处提交的变更进了第一次快照（pending={first.queue.pending} "
        f"failed={first.queue.failed}）：视图不锚在角色闸那条读上，口径六原句成立"
    )
    second = read_ops_snapshot(session, tenant_id=_TENANT, operator_id=world.auditor_id)
    assert second.queue.pending == 2 and second.queue.failed == 0, (
        "同一条 Session 的第二次快照读到了新账：视图没有闭合在锚点上"
    )

    #: 新事务立刻见新账——所以「刷新」这件事的真前提是提交点落在哪，不是请求发了几次。
    fresh = _snapshot(book, world)
    assert fresh.queue.pending == 0 and fresh.queue.failed == 2

    #: 反向那半：锁定读读到最新，而它**不推进**同一条事务的一致读视图。
    again = book.make()
    again.execute(
        text("update ingest_job set status = 'succeeded' where tenant_id = :t"), {"t": _TENANT}
    )
    again.commit()
    flat = session.execute(
        text(
            "select cast(status as char) from ingest_job "
            "where tenant_id = :t order by id for update"
        ),
        {"t": _TENANT},
    ).scalars().all()
    assert [str(value) for value in flat] == ["succeeded", "succeeded"], (
        f"平铺的锁定读读到的是 {flat!r} 而不是最新值：那条读根本不是锁定读，或它锚在了旧视图上"
    )

    #: **本发跑红过一次，量到一条原先不知道的形状**（2026-12-21，MySQL 8.4.13）：同一句话把
    #: 谓词包进派生表再加 `for update`，回来的却是**旧账**——派生表按本事务的一致读视图物化，
    #: `for update` 锁的是那枚临时表而不是基表行。所以规矩 15 那句「要读库里现在是什么就必须
    #: `FOR UPDATE`」有一条**写法前提**：锁定读不许经派生表，经了就静默退回快照值（不报错）。
    #: 这条断言与优化器计划绑定，换 MySQL 版本要重读而不是改断言。
    via_derived = session.execute(
        text(
            "select cast(status as char) from ("
            "  select id, status from ingest_job where tenant_id = :t"
            ") seen for update"
        ),
        {"t": _TENANT},
    ).scalars().all()
    assert [str(value) for value in via_derived] == ["pending", "pending"], (
        f"派生表那一支读到的是 {via_derived!r}：计划不再物化派生表，那条「静默退回快照」的形状变了"
    )

    third = read_ops_snapshot(session, tenant_id=_TENANT, operator_id=world.auditor_id)
    assert third.queue.pending == 2, "锁定读推进了一致读视图：口径六要另写一段"
