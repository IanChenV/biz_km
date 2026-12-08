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
from kb.workers import BACKOFF_BASE_SECONDS, claim_next_jobs, enqueue, reclaim_stale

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
    assert declared["status"] == "enum('pending','running','succeeded','failed','canceled')"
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
    assert dict(snapshot.payload) == payload
    assert isinstance(snapshot.payload["max_tokens"], int)
    assert snapshot.payload["标记"] == ["甲", "乙"]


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
