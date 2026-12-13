"""`ingest_job` 领取循环在真 MySQL 8.4 上的复核（默认 skip）。

    RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=13307 \\
      MYSQL_USER=kb MYSQL_PASSWORD=xxx MYSQL_DATABASE=kb_claim \\
      uv run pytest tests/test_workers_claim_mysql.py -q

配置走 `Settings` → `mysql_sync_dsn`，与 `migrations/env.py:30` 完全同一条路径，所以这里
验的是**生产用的那串 DSN**，不是测试自己拼的。

**这一层不是可选项。** `tests/test_workers_claim.py` 的用例在 SQLite 上跑，而 SQLite 会把
`FOR UPDATE SKIP LOCKED` 静默丢掉（那边有一条用例专门钉「编译结果里没有那一段」）——也就是
说整套状态机用例对「两个 worker 会不会抢到同一行」**零覆盖能力**。并发正确性只有 InnoDB 的
行锁能证，所以本文件与那些用例是**两个不同的结论**，不能互相顶替：

- SQLite 那侧证：状态机、谓词、退避、回收、幂等、持有者校验。
- 这里证：行锁确实生效、`SKIP LOCKED` 确实不阻塞、ENUM / `datetime(6)` / 排序规则这些
  SQLite 上根本不存在的类型语义。

心跳那三条（上面第 3 节）属于第二类，而且是**结构上给不出**而不是「没写」：SQLite 是库级写锁，
「handler 正在写、心跳照常续租」这个形状在 SQLite 上表现为 UPDATE 等满 busy timeout 后报
`database is locked`（2026-12-08 实测 5.22 秒），所以在单元测试里把它写成用例只会测到文件锁。
`tests/test_workers_heartbeat.py` 因此只证「独立连接 + 自己提交即对第三方可见」，
并行性与假丢租这两件事留在这里。

**口径：全文件 15 条已在带凭据的环境上真跑过**（2026-12-11，一次性隔离栈 `kbp6-*` 上的
MySQL 8.4，`RUN_INTEGRATION=1 uv run pytest tests/test_workers_claim_mysql.py -q` →
`15 passed in 2.52s`）。写入时代码第 3 节那三条是「沿用 1-2 节的夹具与前提但未跑」，那句
欠账已销；但**读它要限定住**：这里的并发是**两条真连接**（`poolclass=NullPool`），
证的是行锁与 `SKIP LOCKED` 的语义，**不是**「两个常驻 worker 进程并跑」——后者的交叠还包含
领取外的东西（信号、心跳线程、`run_once` 的两处提交），仍归 `tests/test_workers_claim.py`
的替身级结论 + 生产环境的观察，本文件不主张。

**严禁**用「同一 SQLite 文件上开两个 Session 交错 claim」冒充并发证明：SQLite 是单写者的
文件锁，那种写法测到的是文件锁。所以本文件的并发用例必须是**两条真连接**，且第一条的事务
保持未提交（锁还在手上，才是那条被防住的竞态）。

连接刻意用 `poolclass=NullPool`：连接池会把「两条独立连接」变成一个隐含前提（两次 checkout
可能拿到同一条物理连接），而整份文件的价值就压在这个前提上。
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.dialects import mysql
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from kb.core.config import Settings
from kb.db.models import IngestJob
from kb.db.models.enums import JobKind, JobStatus
from kb.db.models.job import CLAIM_TIMEOUT_SECONDS
from kb.workers import (
    BACKOFF_BASE_SECONDS,
    ClaimedJob,
    LeaseHeartbeat,
    claim_next_jobs,
    enqueue,
    reclaim_stale,
    run_once,
    succeed,
)

pytestmark = pytest.mark.integration

if os.environ.get("RUN_INTEGRATION") != "1":
    pytest.skip(
        "集成测试需显式开启：RUN_INTEGRATION=1（且 MYSQL_* 指得到一个真 MySQL）",
        allow_module_level=True,
    )

#: 本文件专用的租户哨件：清场只按它删，绝不碰别人的数据
_TENANT = 990_001
_TENANT_OTHER = 990_002
_TENANTS = (_TENANT, _TENANT_OTHER)

#: 全文件固定基准时间：naive UTC，与 `UTCDateTime` 的存储口径一致
T0 = datetime(2026, 5, 1, 12, 0, 0)
WORKER_A = "worker-a"
WORKER_B = "worker-b"

#: 第二条连接的行锁等待上限（秒）。**这是防卡死而不是防错**：有人把 `skip_locked=True` 摘掉
#: 之后，第二条连接会一直等到 InnoDB 默认的 50 秒超时——那会让门禁挂住而不是变红。压到 3 秒，
#: 回归就表现为一次干净的 `Lock wait timeout exceeded`。
_LOCK_WAIT_SECONDS = 3

#: 「多行不重领」的池子深度，必须明显大于两次领取的 limit 之和
_SEED_ROWS = 12

#: 开心跳那条用例里 handler 的时长。要盖住的只有「立即的第一拍」（建连接 + 两条语句的量级），
#: 取 1 秒是慢机器上的余量，不是「等多拍」——`LEASE_HEARTBEAT_INTERVAL_SECONDS` 是 300 秒，
#: 照它等会把一份集成门禁变成五分钟，而等到的还是同一拍。
_HANDLER_SECONDS = 1.0


def _wipe_tenants(eng: Engine) -> None:
    with eng.begin() as conn:
        for tenant in _TENANTS:
            conn.execute(text("delete from ingest_job where tenant_id = :t"), {"t": tenant})


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    settings = Settings()
    if not settings.mysql_password:
        pytest.skip("mysql_password 未配置，跳过真库复核")
    eng = create_engine(settings.mysql_sync_dsn, poolclass=NullPool, future=True)
    with eng.connect() as probe:
        version = probe.execute(text("select @@version")).scalar()
    if not isinstance(version, str) or not version.startswith("8."):
        pytest.skip(f"DSN 指向的不是 MySQL 8.x（{version!r}），本文件只审 8.4 的形状")
        return
    try:
        yield eng
    finally:
        _wipe_tenants(eng)
        eng.dispose()


@pytest.fixture(autouse=True)
def clean(engine: Engine) -> Iterator[None]:
    """每例前后各清一次：多条用例按 `count()` 断言，用例顺序不能影响结果。"""
    _wipe_tenants(engine)
    yield
    _wipe_tenants(engine)


@pytest.fixture
def sessions(engine: Engine) -> Iterator[tuple[Session, Session]]:
    """两条各自独立的连接。`NullPool` 保证「一个 Session 一条物理连接」是事实而非假设。"""
    first = Session(engine)
    second = Session(engine)
    try:
        yield first, second
    finally:
        # 先回滚再关：未提交的领取必须整体作废，否则残留的 running 行会污染下一例
        for session in (first, second):
            session.rollback()
            session.close()


def _seed(session: Session, count: int, **kwargs: Any) -> list[int]:
    """建 `count` 条 pending 行并提交——不提交的话另一条连接根本看不见它们。"""
    ids = [
        enqueue(session, tenant_id=_TENANT, kind=JobKind.PARSE, **kwargs).id for _ in range(count)
    ]
    session.commit()
    return ids


def _short_lock_wait(session: Session) -> None:
    session.execute(text(f"set session innodb_lock_wait_timeout = {_LOCK_WAIT_SECONDS}"))


def _status_of(session: Session, job_id: int) -> str | None:
    """只取列、不取实体：绕开 identity map，读到的一定是服务端可见的值。"""
    return session.scalar(select(IngestJob.status).where(IngestJob.id == job_id))


def _row(session: Session, job_id: int) -> IngestJob:
    session.expire_all()
    row = session.get(IngestJob, job_id)
    assert row is not None
    return row


# ---------------------------------------------------------------------------
# 1. `FOR UPDATE SKIP LOCKED` 的真语义（SQLite 完全证不了的一块）
# ---------------------------------------------------------------------------


def test_the_row_lock_clause_reaches_the_mysql_dialect() -> None:
    """SQLAlchemy 在 MySQL 方言上真的把 `FOR UPDATE SKIP LOCKED` 发了出去。

    本文件其余并发断言都以此为前提：那句在 SQLite 上被静默丢掉，所以「子句存在」必须在
    MySQL 侧单独钉一次。哪天方言或构造方式变了，领取会退化成无锁扫描而**照样全绿**。
    """
    stmt = (
        select(IngestJob.id)
        .where(IngestJob.status == JobStatus.PENDING.value)
        .with_for_update(skip_locked=True)
    )
    assert "FOR UPDATE SKIP LOCKED" in str(stmt.compile(dialect=mysql.dialect()))


def test_two_live_connections_never_claim_the_same_row(sessions: tuple[Session, Session]) -> None:
    """A 领取后不提交，B 紧接着领取：两批必须互不相交，且 B **不能**被阻塞。

    两个断言是一件事的两面，缺一个都是假绿：

    - 只断「不相交」：B 阻塞到 A 提交之后也可能返回不相交的行，那是等待不是跳过。
    - 只断「很快返回」：B 拿不到锁而返回空集同样很快。

    所以这里同时要求 B 拿到**满 limit**、与 A 不相交、并且远快于 `_LOCK_WAIT_SECONDS`。
    """
    first, second = sessions
    _seed(first, _SEED_ROWS)

    held = claim_next_jobs(first, worker_id=WORKER_A, now=T0, limit=4)
    assert len(held) == 4  # 且**不提交**：锁在手上才是本用例的前提

    _short_lock_wait(second)
    started = time.monotonic()
    got = claim_next_jobs(second, worker_id=WORKER_B, now=T0, limit=4)
    elapsed = time.monotonic() - started

    assert len(got) == 4, "B 没拿到满批：SKIP LOCKED 可能没生效，或池子太浅"
    assert {c.job_id for c in held}.isdisjoint({c.job_id for c in got})
    assert elapsed < 1.0, f"B 等了 {elapsed:.2f}s：行锁是被等待的，不是被跳过的"

    # A 的快照里看不到 B 未提交的写入——顺带证明两条真是独立连接而不是同一个会话换了个壳
    for claimed in got:
        assert _status_of(first, claimed.job_id) == JobStatus.PENDING.value


def test_a_committed_claim_is_not_claimable_by_another_worker(
    sessions: tuple[Session, Session],
) -> None:
    """A 提交领取之后 B 领不到东西：拦住 B 的是 `status = pending`，不是行锁。

    与上一条刻意分开收口，因为两者依赖的是不同机制（谓词 vs 锁）。合成一条的话，
    「谓词写错但锁还管用」这种半对状态会看起来是绿的。
    """
    first, second = sessions
    ids = _seed(first, 3)

    held = claim_next_jobs(first, worker_id=WORKER_A, now=T0, limit=3)
    first.commit()
    assert {c.job_id for c in held} == set(ids)

    assert claim_next_jobs(second, worker_id=WORKER_B, now=T0) == ()
    for job_id in ids:
        assert _status_of(second, job_id) == JobStatus.RUNNING.value


def test_a_running_job_inside_the_lease_is_left_alone_on_the_real_server(
    sessions: tuple[Session, Session],
) -> None:
    """租约未到的 running 行不可领取、也不可回收；刚过期就必须被回收。

    跨连接跑这一条是因为「别的进程看不到你的写入」才是生产里的形状：同一 Session 内
    identity map 会把 running 直接给你，测不出谓词是不是真的进了 SQL。
    """
    first, second = sessions
    ids = _seed(first, 1)
    claim_next_jobs(first, worker_id=WORKER_A, now=T0, limit=1)
    first.commit()

    inside = T0 + timedelta(seconds=CLAIM_TIMEOUT_SECONDS - 1)
    assert claim_next_jobs(second, worker_id=WORKER_B, now=inside) == ()
    assert reclaim_stale(second, now=inside).total == 0
    assert _status_of(second, ids[0]) == JobStatus.RUNNING.value

    past = T0 + timedelta(seconds=CLAIM_TIMEOUT_SECONDS, microseconds=1)
    assert reclaim_stale(second, now=past).requeued == tuple(ids)


def test_a_running_row_with_a_null_lease_is_reclaimed_on_mysql(
    sessions: tuple[Session, Session],
) -> None:
    """`locked_at IS NULL` 的 running 行在真库上必须被回收，否则它是永动的僵尸。

    生产里这个形状来自库外写入（手工 SQL 置过 RUNNING、迁移前的历史行）。三值逻辑本身
    两边一致，这里要证的是那条 `OR locked_at IS NULL` 分支在 InnoDB 上真的能匹配到行——
    `FOR UPDATE SKIP LOCKED` 与 NULL 谓词的组合只在服务端才有意义。
    """
    first, second = sessions
    job_id = _seed(first, 1)[0]
    # 绕过领取层直接置 RUNNING：正常 claim 一定同时写 locked_at，所以这个形状只能来自库外
    first.execute(
        text("update ingest_job set status = 'running', locked_at = null where id = :i"),
        {"i": job_id},
    )
    first.commit()

    result = reclaim_stale(second, now=T0)
    assert result.requeued == (job_id,)
    row = _row(second, job_id)
    assert row.status == JobStatus.PENDING.value
    assert row.attempts == 0, "回收不该再给 attempts +1"


def test_a_null_run_after_sorts_before_a_due_one_on_mysql(
    sessions: tuple[Session, Session],
) -> None:
    """`ORDER BY run_after ASC` 在 InnoDB 上把 NULL 排最前，「无延迟 = 最急」因此成立。

    标准 SQL 把 NULL 的位次留给实现，两边一致只是巧合级别的事实，而 `claim.py` 的排序口径
    直接压在它上面：若排序退化成「NULL 排最后」，那些行虽然**能**被谓词领走，却会在一个有
    积压的队列里饿死——谓词放行、顺序饿死，这种组合没有任何报错。
    先建「已到点」那条、再建 NULL 那条，让 `id` 序与期望结果**相反**，这样这条断言测的确实是
    `run_after` 的 NULL 位次，而不是主键顺序。
    """
    first, _ = sessions
    due_id = _seed(first, 1, run_after=T0 - timedelta(seconds=30))[0]
    null_id = _seed(first, 1)[0]
    assert null_id > due_id

    claimed = claim_next_jobs(first, worker_id=WORKER_A, now=T0, limit=2)
    assert [c.job_id for c in claimed] == [null_id, due_id]


# ---------------------------------------------------------------------------
# 2. 只有服务端才有的列语义
# ---------------------------------------------------------------------------


def test_the_queue_columns_are_real_enums_on_mysql(engine: Engine) -> None:
    """`kind` / `status` 在真库里是 ENUM，`run_after` 带微秒精度。

    这两件事 SQLite 侧都不存在（ENUM 落成一列 VARCHAR，datetime 是文本），所以只能在
    information_schema 上看。ENUM 的取值集合就是这套状态机的取值域：`values_callable`
    若哪天改成写 name 而不是 value，这里会红，而桩件永远绿。
    """
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "select column_name, data_type, column_type from information_schema.columns "
                "where table_schema = database() and table_name = 'ingest_job' "
                "and column_name in ('kind', 'run_after', 'status') order by column_name"
            )
        ).all()

    types = {row[0]: row[1] for row in rows}
    assert types == {"kind": "enum", "run_after": "datetime", "status": "enum"}
    declared = {row[0]: row[2] for row in rows}
    # `rejected` 必须在**末尾**：磁盘上存的是序号，插在中间会把既有五档的序号一起挪掉，
    # 而这条断言只比字符串集合与顺序，比不出「库里存量行读出来变了含义」。判死通道的书写序
    # 契约由 `tests/test_migrations.py::test_status_enum_only_grows_at_the_end` 在离线侧钉，
    # 这一条是它在真库上的那一半（形状对不对，看的是 `information_schema` 而不是模型）。
    # 2026-12-13 步 L 修：0005 落地后这里仍是五值字面，任何在 head 库上跑本文件的真跑都会红——
    # 而本文件受门控，默认路径永远看不见它，正是规矩 24 说的那种静默。
    assert declared["status"] == (
        "enum('pending','running','succeeded','failed','canceled','rejected')"
    )
    assert declared["kind"] == (
        "enum('parse','chunk','embed','index','acl_recompute','reindex_all')"
    )
    assert declared["run_after"] == "datetime(6)"


def test_the_dedupe_key_collation_folds_case_on_the_real_server(
    sessions: tuple[Session, Session],
) -> None:
    """`dedupe_key` 是 `utf8mb4_0900_ai_ci`：大小写不同的键在真库上是**同一个键**。

    这条差异只在服务端存在（SQLite 侧是 BINARY 排序，两个写法会建成两行），而它直接决定键
    怎么拼——`queue.py` 的 docstring 因此要求键由整数 id 与枚举 value 组成，别拿原始文件名
    当键。把差异本身钉进用例，免得后来人按本地测试的行为推断生产。
    """
    first, _ = sessions
    lower = enqueue(first, tenant_id=_TENANT, kind=JobKind.PARSE, dedupe_key="mcl-case-fold")
    first.commit()
    upper = enqueue(first, tenant_id=_TENANT, kind=JobKind.PARSE, dedupe_key="MCL-CASE-FOLD")

    assert upper.id == lower.id, "折叠大小写的排序规则下应当返回同一行"
    assert (
        first.scalar(
            select(func.count())
            .select_from(IngestJob)
            .where(IngestJob.tenant_id == _TENANT, IngestJob.dedupe_key.is_not(None))
        )
        == 1
    )


def test_a_null_dedupe_key_does_not_deduplicate_on_mysql(sessions: tuple[Session, Session]) -> None:
    """两个 `dedupe_key=None` 的行在真库上并存——MySQL 的 UNIQUE 不管 NULL。

    「无键即不幂等」这句话的服务端依据。桩件那边也成立，但那条用例同时在防 `col == None`
    被重写成 `IS NULL`；这里单独留一份，避免有人以为 NULL 会被去重是某个引擎的特性。
    """
    first, _ = sessions
    one = enqueue(first, tenant_id=_TENANT, kind=JobKind.PARSE)
    two = enqueue(first, tenant_id=_TENANT, kind=JobKind.PARSE)
    first.commit()

    assert one.id != two.id
    assert (
        first.scalar(
            select(func.count())
            .select_from(IngestJob)
            .where(IngestJob.tenant_id == _TENANT, IngestJob.dedupe_key.is_(None))
        )
        == 2
    )


def test_microsecond_precision_survives_the_column(sessions: tuple[Session, Session]) -> None:
    """晚 1 微秒的那一行不该被当成到点。

    SQLite 的 DATETIME 以文本存取，边界用例在那边可能因为「写进去本来就带微秒」而假通过。
    真库这一条同时钉住两件事：列确实是 `datetime(6)`（微秒没被截成秒），以及谓词用的是
    `<=` 而不是更松的比较。截成秒的形状最阴——它会让更多行「提前可领」，而不是报错。
    """
    first, _ = sessions
    later = T0 + timedelta(microseconds=1)
    job_id = _seed(first, 1, run_after=later)[0]

    assert claim_next_jobs(first, worker_id=WORKER_A, now=T0) == ()
    assert _row(first, job_id).run_after == later, "微秒被列截掉了，边界用例就是假的"

    claimed = claim_next_jobs(first, worker_id=WORKER_A, now=later)
    assert [c.job_id for c in claimed] == [job_id]


def test_the_payload_round_trips_chinese_and_numbers(sessions: tuple[Session, Session]) -> None:
    """JSON 负载带中文与数字往返一次：列确实是 JSON，形状与写入一致。

    `payload` 装的是分块策略、批次大小这类执行参数，handler 读回来的类型必须可信。
    SQLite 侧 JSON 就是 TEXT，测不出 MySQL 的 JSON 规范化（数字、布尔、数组）带来的差异。
    """
    first, _ = sessions
    payload = {"策略": "按节切", "max_tokens": 600, "比率": 0.25, "标记": ["甲", "乙"]}
    job_id = enqueue(first, tenant_id=_TENANT, kind=JobKind.CHUNK, payload=payload).id
    first.commit()

    claimed = claim_next_jobs(first, worker_id=WORKER_A, now=T0, kinds=[JobKind.CHUNK], limit=1)
    assert [c.job_id for c in claimed] == [job_id]
    snapshot = claimed[0]
    assert dict(snapshot.payload) == {**payload, "标记": ("甲", "乙")}
    assert isinstance(snapshot.payload["max_tokens"], int)
    # list 在快照里是 tuple：领取层逐层冻结（`workers/payload.py`），不是 MySQL 的 JSON 规范化。
    # 写在这里是因为它会以「类型对不上」的形态出现在 handler 侧，而那时没人会往这里想。
    assert snapshot.payload["标记"] == ("甲", "乙")


# ---------------------------------------------------------------------------
# 3. 心跳（`heartbeat.py`）——SQLite 结构上给不出的那半边
# ---------------------------------------------------------------------------


def test_a_tick_sails_past_an_open_write_on_another_row(
    sessions: tuple[Session, Session], engine: Engine
) -> None:
    """调用方的事务里有一条未提交的写入时，心跳照样把租约续上了，且第三方立刻看得见。

    **这条是 SQLite 给不出来的**：那边是库级写锁，同样的形状实测等满 busy timeout 后报
    `database is locked`（2026-12-08，5.22 秒），所以 `tests/test_workers_heartbeat.py` 只能
    证「独立连接 + 提交即可见」，证不了「与调用方的写并行」。InnoDB 的行锁 + MVCC 下两行
    互不相干，这才是生产里 handler 的真实处境——它一边写 chunk / document_version，
    心跳一边动 ingest_job 那一行。

    写入刻意落在**同一张表的另一行**：换表反而测不到点子上，行锁按行生效，同表不同行才是
    最容易误判成「会撞」的形状。`elapsed` 那条界限是给「锁粒度」看的：这里被等到的不该有任何东西，
    一旦等到就说明锁的不是那一行而是整张表（或心跳被改回去共用了调用方的连接）——SQLite 上
    那个形状实测要等满 5.22 秒，而本用例连 3 秒的 `innodb_lock_wait_timeout` 都不该碰。
    """
    first, second = sessions
    job_id = _seed(first, 1)[0]
    claim_next_jobs(first, worker_id=WORKER_A, now=T0, limit=1)
    first.commit()

    # handler 跑在一半时的锁局面：同一个事务里已有一条未提交的写入。
    # 走 `enqueue` 而不是手写 INSERT——列清单是模型的私有事，抄一份在这里只会随模型漂移。
    enqueue(first, tenant_id=_TENANT_OTHER, kind=JobKind.PARSE)

    beat = LeaseHeartbeat(
        lambda: _session_with_short_lock_wait(engine),
        job_id=job_id,
        worker_id=WORKER_A,
        clock=lambda: T0 + timedelta(seconds=120),
    )
    started = time.monotonic()
    renewed = beat.tick()
    elapsed = time.monotonic() - started

    assert renewed is True, "心跳被调用方在另一行上的写挡住了：那意味着锁的是表不是行"
    assert elapsed < 1.0, f"续租等了 {elapsed:.2f}s：它把别行上的写当成了要等的锁"

    # 先收尾再读：REPEATABLE READ 的快照在事务第一条语句时就定下了（本文件上面那条
    # 「非阻塞领取读不到对方未提交的写入」正是同一件事的另一面），不先结束事务就可能
    # 拿着心跳提交**之前**的快照，把「可见」判成「不可见」。
    second.commit()
    assert _locked_at(second, job_id) == T0 + timedelta(seconds=120), (
        "续上了租，另一条连接读到的还是领取那一刻"
    )


def test_a_tick_against_a_settling_row_reports_lost_instead_of_raising(
    sessions: tuple[Session, Session], engine: Engine
) -> None:
    """结算正锁着那一行时，心跳返回 False 而**不报错**——所以「先停心跳再结算」是硬要求。

    `succeed` / `fail` 走 `FOR UPDATE`（阻塞），`renew` 走 `SKIP LOCKED`（不阻塞）：两者并发时
    心跳拿不到锁就当成「不是我的了」。SQLite 上这个区别看不见（那句被整段丢掉），只有真库能证
    「它不阻塞、不抛错、只给你一个 False」。
    这个 False 是**假**的丢失——行还是我的，只是正在被我自己结算。所以顺序由
    `tests/test_workers_heartbeat.py::test_the_step_settles_only_after_the_heartbeat_stopped`
    在源码层钉死，这条只负责说明那条纪律防的是真枪。
    """
    first, _ = sessions
    job_id = _seed(first, 1)[0]
    claim_next_jobs(first, worker_id=WORKER_A, now=T0, limit=1)
    first.commit()

    # 真实结算路径：`_lock_job` 的 FOR UPDATE 已拿到，但事务**尚未提交**
    succeed(first, job_id=job_id, worker_id=WORKER_A, now=T0)

    beat = LeaseHeartbeat(
        lambda: _session_with_short_lock_wait(engine),
        job_id=job_id,
        worker_id=WORKER_A,
        clock=lambda: T0 + timedelta(seconds=60),
    )
    started = time.monotonic()
    renewed = beat.tick()
    elapsed = time.monotonic() - started

    assert renewed is False
    assert elapsed < 1.0, f"心跳等了 {elapsed:.2f}s：它没有跳过被锁的行，而是去等锁了"
    assert beat.snapshot().lost is True


def test_a_live_heartbeat_lets_the_step_settle_without_losing_the_lease(
    sessions: tuple[Session, Session], engine: Engine
) -> None:
    """接线：开心跳跑完一条 job，租约列上是心跳写的那一刻，且 `lost is False`。

    前两条测零件，这条测整条 `run_once(..., heartbeat_session_factory=...)`。两个断言各自防的
    是不同的坏法：

    - `locked_at > T0`：续租真的一次性写到了服务端，而不是停在 handler 自己的事务里
      （SQLite 那半边只能证「工厂给的连接上提交了」，这里证的是它经由 runner 也照样成立）。
    - `lost is False`：**这是「先停心跳再结算」这条纪律在真库上的运行时证据**。上一条用例说明
      结算进行中打一拍必然得到假的 False；跑完整条 job 仍然是 False，才说明顺序确实对。
      哪天有人把 `with` 挪到结算里面，这条会在真库上红，而不只在源码形状上红。

    handler 只等 `_HANDLER_SECONDS`：默认的间隔是 `LEASE_HEARTBEAT_INTERVAL_SECONDS`
    （= 租期的三分之一，300 秒），所以等的是**立即那一拍**，不是等多拍——`renewals` 断 `>= 1`
    而不是等于 1，是给慢机器留余地。
    """
    first, second = sessions
    job_id = _seed(first, 1)[0]

    def handler(session: Session, claimed: ClaimedJob) -> None:
        del session, claimed  # 不写业务表：这一条要看的只有租约那一列
        time.sleep(_HANDLER_SECONDS)

    results = run_once(
        first,
        worker_id=WORKER_A,
        now=T0,
        handlers={JobKind.PARSE: handler},
        heartbeat_session_factory=lambda: _session_with_short_lock_wait(engine),
    )
    first.commit()

    assert [r.job_id for r in results] == [job_id]
    assert results[0].succeeded is True
    heartbeat = results[0].heartbeat
    assert heartbeat is not None
    assert heartbeat.renewals >= 1
    assert heartbeat.failures == ()
    assert heartbeat.lost is False, "跑完整条 job 却报了丢租：with 的退出顺序可能挪到了结算之后"
    assert heartbeat.stopped is True

    # 心跳用的是注入的 `utc_now`（墙上时钟），不是 runner 的注入时间，所以这一刻远晚于 T0
    second.commit()
    assert _locked_at(second, job_id) > T0


def _session_with_short_lock_wait(engine: Engine) -> Session:
    """心跳用的 Session：每拍一条新连接，且锁等待压到 `_LOCK_WAIT_SECONDS`。

    与生产的 `LeaseHeartbeat(heartbeat_session_factory)` 同形——工厂每拍被调一次，不共用连接。
    设超时是防卡死：本文件的断言要么快要么干净地红，不能挂 50 秒。
    """
    session = Session(engine)
    _short_lock_wait(session)
    return session


def _locked_at(session: Session, job_id: int) -> datetime | None:
    """只取那一列：绕开 identity map，读到的就是服务端可见的值（同 `_status_of`）。"""
    return session.scalar(select(IngestJob.locked_at).where(IngestJob.id == job_id))


def test_reclaim_reports_the_backoff_step_on_the_real_server(
    sessions: tuple[Session, Session],
) -> None:
    """过期回收写回的 `run_after` 等于「观测时刻 + 基础退避」，且微秒不丢。

    退避算错的后果是重试节奏凭空快一档或慢一档，只能拿真库读回来的值比；顺手核对回收
    清掉了持有者两列——留着旧值会让下一轮 `renew` 长出不存在的第三个分支。
    """
    first, _ = sessions
    ids = _seed(first, 1)
    held = claim_next_jobs(first, worker_id=WORKER_A, now=T0, limit=1)
    first.commit()

    at = T0 + timedelta(seconds=CLAIM_TIMEOUT_SECONDS, microseconds=7)
    result = reclaim_stale(first, now=at)
    assert result.requeued == tuple(c.job_id for c in held)
    assert result.requeued == tuple(ids)

    row = _row(first, ids[0])
    assert row.run_after == at + timedelta(seconds=BACKOFF_BASE_SECONDS)
    assert row.status == JobStatus.PENDING.value
    assert row.locked_by is None
    assert row.locked_at is None
    assert row.attempts == 1, "attempts 只在领取时 +1，回收不再记一次"
