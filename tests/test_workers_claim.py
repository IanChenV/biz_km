"""`ingest_job` 的自建领取循环：幂等入队、领取谓词、租约、退避、回收、单步执行。

这一层刻意不用队列中间件（arq / dramatiq / Celery / Redis 队列），队列就是 `ingest_job`
表本身。理由与代价都在 `src/kb/workers/__init__.py` 的 docstring 里；本文件负责把那些
说法变成能变红的断言。

**本文件证的是状态机、谓词、退避、回收、幂等与持有者校验，不证并发正确性。**
SQLite 会把 `FOR UPDATE SKIP LOCKED` 静默丢掉（`test_sqlite_drops_the_row_lock_clause`
把这件事本身钉住：它不是报错，是编译结果里没有那一段），所以「两个 worker 不重领同一行」
只能在真 MySQL 上看 `tests/test_workers_claim_mysql.py`。用「同一个 SQLite 文件上开两个
Session 交错 claim」去冒充并发证明是假绿——SQLite 是单写者的文件锁，那种写法测到的是
文件锁而不是行锁。

用例分组（编号即下方注释的小节）：

1. 时间口径：`now` 必须是 naive UTC，带时区或非 datetime 的一律拒（混用 `func.now()` 会错
   整个会话时区）；`worker_id` 必须是字符串，否则持有者校验比不出等号
2. 入队幂等：**按 `(tenant_id, dedupe_key)`** 命中返回既有行——键的作用域是本租户，
   跨租户同键必须是两条任务（列上那条复合唯一在 `tests/test_db_ops.py` 单独钉，
   两边分开才分得清是查询漏了谓词还是索引写回了全库唯一）；NULL 键不参与去重
   （MySQL 的 UNIQUE 不管多个 NULL）；`document_id` / `version_id` 的引用校验走 409
   而不是让外键炸成 500；`kind` / `dedupe_key` 的形状错误走 ValueError；
   兜底回读也解释不了的冲突原样外抛
3. 领取谓词：`run_after IS NULL` 必须可领——漏掉这个分支是 SQL 三值逻辑的静默黑洞；
   交出去的 payload 快照逐层只读，非 Mapping 的 payload 在触库前就拒；`limit` 有**上下**两界
   （批量入口锁的是行，不是读几列）；三个复制进本层的列宽常量按**列名**与模型比对——
   注释里不写 `job.py` 的行号，那种坐标自己会烂；`ClaimedJob` 的 `request_id`（0010 起）
   只有这里有一发载体（四跳用例自己手搓快照，够不到 `claim.py`）
4. 续租：只有当前持有者能续，其余一律 False 且不改行；时钟**只许变新不许变旧**（相等放过），
   判序是先持有者后方向——把回拨伪装成易主会让 worker 白丢一次已跑完的结果
5. 结算：`attempts` 在**领取时** +1，所以 `fail` 的边界是 `attempts >= max_attempts`；出口是
   `JobSettlement` 快照而不是实体，因此凡要断言列值（`run_after` / `last_error` / `locked_by`）
   一律走 `_reload` 回库读
6. 退避纯函数：单调不减、有上限、天文数字的 attempts 不溢出
7. 超时回收：租约未到不得回收，`locked_at IS NULL` 的 running 行必须能回收（同 3 那一类）
8. 单步执行器：异常走退避而不是掀掉事务；`BaseException` 不属于任务失败；**提交点在这一层
   且在领取之后**（否则进程一崩连「跑过几轮」都归零，`max_attempts` 拦不住崩溃型 handler）
9. 层边界：不 import `Settings`；原语只 flush，只有单步驱动器管事务，提交点数量由源码钉住
"""

from __future__ import annotations

import ast
import dataclasses
from collections.abc import Iterator
from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy
from sqlalchemy import UniqueConstraint, func, select, text
from sqlalchemy.exc import IntegrityError, StatementError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import DetachedInstanceError

import kb.workers as workers_pkg
from factories import make_document, make_kb, make_tenant, make_version
from kb.db.models import IngestJob, Tenant
from kb.db.models.enums import JobKind, JobStatus
from kb.db.models.job import CLAIM_TIMEOUT_SECONDS, DEFAULT_MAX_ATTEMPTS
from kb.workers import (
    BACKOFF_BASE_SECONDS,
    BACKOFF_CAP_SECONDS,
    BACKOFF_FACTOR,
    BATCH_LIMIT_MAX,
    CLAIM_BATCH_LIMIT,
    DEDUPE_KEY_MAX_LENGTH,
    ERROR_TEXT_MAX_LENGTH,
    WORKER_ID_MAX_LENGTH,
    ClaimedJob,
    JobHandler,
    JobSettlement,
    JobStateError,
    LeaseLostError,
    ReclaimResult,
    claim_next_jobs,
    enqueue,
    fail,
    next_run_after,
    reclaim_stale,
    renew,
    run_once,
    succeed,
    unhandled_kinds,
)

#: 全文件固定基准时间：naive UTC，与 `UTCDateTime` 的存储口径一致
T0 = datetime(2026, 5, 1, 12, 0, 0)
WORKER = "worker-a"
#: 只在「领取快照带 0010 那一列」那条用例里用。它与 `test_workers_queue_request_id.py`
#: 的基准串刻意不同值：共享一枚常量后两处一起改，就分不开「读的是库」与「读的是内存对象」。
CLAIMED_REQUEST = "req-claimed-9001"


def _job(
    session: Session,
    *,
    kind: JobKind = JobKind.PARSE,
    status: JobStatus = JobStatus.PENDING,
    run_after: datetime | None = None,
    **kwargs: Any,
) -> IngestJob:
    """绕过服务层直接建行，用来造「服务层自己不会产生」的状态（终态、脏 attempts、NULL 租约）。"""
    job = IngestJob(
        tenant_id=kwargs.pop("tenant_id", 1),
        kind=kind,
        status=status.value,
        payload=kwargs.pop("payload", {}),
        run_after=run_after,
        **kwargs,
    )
    session.add(job)
    session.flush()
    return job


def _reload(session: Session, job_id: int) -> IngestJob:
    """读回库里真值而不是 identity map 里的内存对象——否则断言的是「我们刚赋的值」。"""
    session.expire_all()
    row = session.get(IngestJob, job_id)
    assert row is not None
    return row


def _slug_count(session: Session, slug: str) -> int:
    """按 slug 数 tenant 行。handler 的业务写入用这个查，断言才落在「库里有没有」而不是
    「内存对象列表里有没有」。"""
    return int(
        session.scalar(select(func.count()).select_from(Tenant).where(Tenant.slug == slug)) or 0
    )


def _handed_over(session: Session, job_id: int, new_holder: str) -> None:
    """把行的持有者在**本 Session 不知情**的情况下换人。

    这模拟的是生产里真实存在的一条时序：领取已提交、本 worker 卡死过租期、回收器把行退回、
    另一个 worker 领走。此时本 Session 的 identity map 里还留着「我持有」那份旧副本。
    必须走裸 SQL：`row.locked_by = ...` 会同时改掉内存副本，那就把要测的分叉抹平了。
    也不换连接——SQLite 单写者，另开连接会撞文件锁而不是行锁（见模块 docstring）。
    """
    session.execute(
        text("UPDATE ingest_job SET locked_by = :who WHERE id = :i"),
        {"who": new_holder, "i": job_id},
    )


def _target(session: Session, slug: str = "acme") -> tuple[int, int, int]:
    """建一条真实的 tenant / document / version 链，返回三个 id。

    为什么不用裸整数：`ingest_job.document_id` 与 `version_id` 是**真外键**，而
    `tests/conftest.py` 打开了 `PRAGMA foreign_keys=ON`——凭空写的 id 在 SQLite 上就会撞
    1452 式的约束错，而这正是 `enqueue` 要提前拦成 409 的那个形状。所以凡是要带这两个字段的
    用例都得拿真行，顺带让「外键确实生效」成为用例成立的前提而不是巧合。
    """
    tenant = make_tenant(session, slug=slug)
    kb = make_kb(session, tenant)
    document = make_document(session, tenant, kb)
    version = make_version(session, tenant, document)
    return tenant.id, document.id, version.id


class _Recorder:
    """既当 handler 用，也记录它收到的快照。"""

    def __init__(self) -> None:
        self.seen: list[ClaimedJob] = []

    def __call__(self, session: Session, job: ClaimedJob) -> None:
        assert session is not None
        self.seen.append(job)


class _RegistryThatChangesItsMind(dict[JobKind, JobHandler]):
    """`tuple(handlers)` 时还有 parse，`handlers.get(kind)` 时已经撤掉。

    `run_once` 的领取谓词取自 `tuple(handlers)`，所以正常路径下 handler 一定在；唯一能
    走到防御分支的形状是注册表在领取与执行之间被改过（热更新，或调用方传了个可变 Mapping）。
    这里用 dict 子类而不是自造 Mapping 桩件，是为了让 `run_once` 的签名不用将就，同时把
    「变脸」这个时机显式写在 `get` 里——它不是随手 mock 出来的 None。
    """

    def __init__(self) -> None:
        super().__init__({JobKind.PARSE: _Recorder()})
        self._before_claim = True

    def __iter__(self) -> Iterator[JobKind]:
        return iter([JobKind.PARSE]) if self._before_claim else super().__iter__()

    def get(  # type: ignore[override]
        self, _kind: JobKind, _default: JobHandler | None = None
    ) -> JobHandler | None:
        self._before_claim = False
        return _default


# ---------------------------------------------------------------------------
# 1. 时间口径
# ---------------------------------------------------------------------------


def test_aware_now_is_rejected_by_every_entry_point(db_session: Session) -> None:
    """带时区的 `now` 在每个入口都被拒——不是偏好，是 `now()` 取会话时区这条实测事实的防线。

    正向用例（naive 一律可用）散落在下面各组里，这里只钉反方向：一旦有人把
    `datetime.now(UTC)` 直接传进来，naive UTC 列里就会写进一个「数字看着对、时刻差 8 小时」
    的值，租约与退避全部错位且不报错。
    """
    aware = datetime(2026, 5, 1, 12, 0, 0, tzinfo=UTC)
    session = db_session
    job = enqueue(session, tenant_id=1, kind=JobKind.PARSE)

    calls = (
        lambda: claim_next_jobs(session, worker_id=WORKER, now=aware),
        lambda: reclaim_stale(session, now=aware),
        lambda: next_run_after(aware, 1),
        lambda: enqueue(session, tenant_id=1, kind=JobKind.PARSE, run_after=aware),
        lambda: renew(session, job_id=job.id, worker_id=WORKER, now=aware),
        lambda: succeed(session, job_id=job.id, worker_id=WORKER, now=aware),
        lambda: fail(session, job_id=job.id, worker_id=WORKER, now=aware, error="x"),
        lambda: run_once(
            session, worker_id=WORKER, now=aware, handlers={JobKind.PARSE: _Recorder()}
        ),
    )
    rejected = 0
    for call in calls:
        with pytest.raises(ValueError, match="naive"):
            call()
        rejected += 1
    # 元组空了会让上面整组断言形同虚设，所以条数本身要钉住
    assert len(calls) >= 8
    assert rejected == len(calls)
    assert session.scalar(select(func.count()).select_from(IngestJob)) == 1


def test_naive_now_is_accepted_and_not_rewritten(db_session: Session) -> None:
    """naive 的 `now` 原样落列，不做任何时区换算（`UTCDateTime` 存的就是裸值）。"""
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE, run_after=T0)
    assert _reload(db_session, job.id).run_after == T0


def test_a_non_datetime_now_is_rejected_before_the_predicate_runs(
    db_session: Session,
) -> None:
    """`now` 传成字符串/整数/日期时拒收，而不是丢给 SQL 去比较。

    aware 那一档测的是「时钟用错了」，这一档测的是「参数传错了」（`utc_now().isoformat()`、
    `time.time()`）。不挡的失败形状取决于方言：SQLite 的 `DATETIME` 列可以直接与字符串比，
    谓词结果变成按字典序排（`'2026-05-01T12:00:00'` 与 `'2026-05-01 12:00:00.000000'`
    在 ISO 的 `T` 处就分开了），到点与否看着随机，而 MySQL 侧可能只是把值静默转换掉。
    """
    for bad in (T0.isoformat(), T0.timestamp(), T0.date(), None):
        with pytest.raises(ValueError, match="datetime"):
            claim_next_jobs(db_session, worker_id=WORKER, now=bad)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="datetime"):
        reclaim_stale(db_session, now="2026-05-01T12:00:00")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="datetime"):
        next_run_after(int(T0.timestamp()), 1)  # type: ignore[arg-type]
    assert db_session.scalar(select(func.count()).select_from(IngestJob)) == 0


def test_a_non_string_worker_id_is_rejected(db_session: Session) -> None:
    """`worker_id=123` 是调用方把进程号原样传了进来：触库前就要拒。

    非 strict 的 MySQL 会把它存成 `'123'`，而持有者校验比的是 `row.locked_by != worker_id`
    ——`'123' != 123` 永远成立，于是这条任务谁也续不上租、谁也结算不了，只能等租约超时，
    而报错文案里完全看不出根因是一个整数入参。
    """
    with pytest.raises(ValueError, match="worker_id"):
        claim_next_jobs(db_session, worker_id=123, now=T0)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="worker_id"):
        renew(db_session, job_id=1, worker_id=123, now=T0)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="worker_id"):
        succeed(db_session, job_id=1, worker_id=123, now=T0)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="worker_id"):
        fail(db_session, job_id=1, worker_id=123, now=T0, error="x")  # type: ignore[arg-type]
    assert db_session.scalar(select(func.count()).select_from(IngestJob)) == 0


# ---------------------------------------------------------------------------
# 2. 入队幂等
# ---------------------------------------------------------------------------


def test_enqueue_lands_a_pending_row_ready_to_be_claimed(db_session: Session) -> None:
    tenant_id, document_id, version_id = _target(db_session)
    job = enqueue(
        db_session,
        tenant_id=tenant_id,
        kind=JobKind.EMBED,
        dedupe_key="embed-7-1",
        document_id=document_id,
        version_id=version_id,
        payload={"batch": 16},
    )
    fresh = _reload(db_session, job.id)
    assert fresh.status == JobStatus.PENDING.value
    assert fresh.attempts == 0
    assert fresh.max_attempts == DEFAULT_MAX_ATTEMPTS
    assert fresh.run_after is None
    assert fresh.locked_by is None
    assert fresh.started_at is None
    assert fresh.finished_at is None
    assert fresh.tenant_id == tenant_id
    assert (fresh.document_id, fresh.version_id) == (document_id, version_id)
    assert dict(fresh.payload) == {"batch": 16}


def test_the_same_dedupe_key_returns_the_existing_row(db_session: Session) -> None:
    """重复点导入只排一次队：返回既有那一行，不新增、不覆盖既有行的任何字段。

    「不抛 500」是本轮的硬要求——幂等键撞车是常态路径，不是异常。
    """
    first = enqueue(
        db_session, tenant_id=1, kind=JobKind.PARSE, dedupe_key="parse-9", payload={"v": 1}
    )
    second = enqueue(
        db_session, tenant_id=1, kind=JobKind.CHUNK, dedupe_key="parse-9", payload={"v": 2}
    )

    assert second.id == first.id
    assert second.kind is JobKind.PARSE
    assert dict(_reload(db_session, first.id).payload) == {"v": 1}
    assert db_session.scalar(select(func.count()).select_from(IngestJob)) == 1


def test_the_same_dedupe_key_in_two_tenants_is_two_jobs(db_session: Session) -> None:
    """幂等键的口径是「本租户内唯一」，不是全库唯一。

    两种错法都会被这条用例抓住。谓词不带 tenant：B 拿到的是 **A 那一行**——B 的入队变成空
    操作（API 返回 200，任务永远不按 B 的口径跑），而 A 的行会被 B 侧的 worker 领走，
    拿着 A 的 payload 与 version_id 执行；顺带把「别的租户有没有排过这个键」做成了可探测的。
    谓词带了但列上是全局 UNIQUE：撞成 `IntegrityError`，一个 500。
    """
    a_tenant, a_document, a_version = _target(db_session, slug="alpha")
    b_tenant, b_document, b_version = _target(db_session, slug="beta")

    first = enqueue(
        db_session,
        tenant_id=a_tenant,
        kind=JobKind.PARSE,
        dedupe_key="parse-1",
        document_id=a_document,
        version_id=a_version,
    )
    second = enqueue(
        db_session,
        tenant_id=b_tenant,
        kind=JobKind.PARSE,
        dedupe_key="parse-1",
        document_id=b_document,
        version_id=b_version,
    )

    assert second.id != first.id
    assert second.tenant_id == b_tenant
    assert (second.document_id, second.version_id) == (b_document, b_version)
    assert db_session.scalar(select(func.count()).select_from(IngestJob)) == 2


def test_a_null_dedupe_key_never_deduplicates(db_session: Session) -> None:
    """NULL 键不参与幂等：两条都得建成功。

    这里钉的是两个不同的坑。数据库那一侧：MySQL 的 UNIQUE 对多个 NULL 不去重，所以
    `dedupe_key=None` 天生不幂等（事实，不是 bug）。Python 这一侧：SQLAlchemy 把
    `col == None` 重写成 `col IS NULL`，于是「按键查既有行」只要忘了提前返回，就会命中
    **任意一条**无键行并把入队变成空操作——表现是「任务提交成功了但永远没人跑」。
    """
    first = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE)
    second = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE)

    assert first.id != second.id
    assert db_session.scalar(select(func.count()).select_from(IngestJob)) == 2


def test_the_race_between_lookup_and_insert_returns_the_winner(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SELECT 与 INSERT 之间被别人抢先写入同一个键时，仍然返回既有那条而不是 500。

    真并发只能在 MySQL 上看，这里用 monkeypatch 把前置查询强制打空来复现同一条形状态
    （IntegrityError 由唯一索引真抛）。存盘点（`begin_nested`）是关键：少了它，失败的
    INSERT 会让外层事务整体报废，调用方的其余工作一起 500。
    """
    existing = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE, dedupe_key="parse-3")

    from kb.workers import queue as enqueue_module

    real_lookup = enqueue_module._find_by_dedupe_key
    calls: list[tuple[int, str]] = []

    def blind_once(session: Session, tenant_id: int, key: str) -> IngestJob | None:
        """只让**第一次**查询瞎掉：模拟「我查的时候还没有」，之后恢复正常。

        不能一路都返回 None——那等于把「撞了之后回读」这条兜底也一起 patch 掉了，测到的
        是异常直接外抛，而本用例要证的正是兜底。计数就是这条区分的证据：必须问两次。
        记下的第二个元素是 tenant：兜底回读也必须带租户谓词，漏了它就是跨租户回读。
        """
        calls.append((tenant_id, key))
        if len(calls) == 1:
            return None
        return real_lookup(session, tenant_id, key)

    monkeypatch.setattr(enqueue_module, "_find_by_dedupe_key", blind_once)
    again = enqueue(db_session, tenant_id=1, kind=JobKind.CHUNK, dedupe_key="parse-3")

    assert again.id == existing.id
    assert again.kind is JobKind.PARSE
    assert db_session.scalar(select(func.count()).select_from(IngestJob)) == 1
    assert calls == [(1, "parse-3"), (1, "parse-3")]

    # 外层事务没被那次失败污染：还能继续写、能读到既有行
    later = enqueue(db_session, tenant_id=1, kind=JobKind.INDEX, dedupe_key="index-3")
    assert later.id != existing.id
    assert db_session.scalar(select(func.count()).select_from(IngestJob)) == 2


def test_the_payload_is_copied_not_aliased(db_session: Session) -> None:
    """调用方之后再改它那个 dict，改不到已入队的那一行。"""
    payload = {"attempt": 1}
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE, payload=payload)
    payload["attempt"] = 99

    assert job.payload is not payload
    assert dict(_reload(db_session, job.id).payload) == {"attempt": 1}


def test_a_nested_payload_is_copied_too(db_session: Session) -> None:
    """深到**内层容器**才算拷贝过：改调用方那个 list，已入队的那一行不能动。

    上一条只比顶层，`dict(payload)` 那样的浅拷贝也算通过。而浅拷贝恰恰是真实故障形状——
    `payload["ids"]` 仍是同一个 list 对象，调用方 append 之后这一行的内存副本就跟着变，
    但 JSON 列没有变更跟踪，于是库里那一行与内存里那一行悄悄分叉（既不 UPDATE 也不报错）。
    """
    payload: dict[str, Any] = {"ids": [1, 2], "opts": {"separator": "/"}}
    job = enqueue(db_session, tenant_id=1, kind=JobKind.CHUNK, payload=payload)

    payload["ids"].append(3)
    payload["opts"]["separator"] = "::"
    assert job.payload is not payload
    assert job.payload["ids"] is not payload["ids"]
    assert dict(_reload(db_session, job.id).payload) == {
        "ids": [1, 2],
        "opts": {"separator": "/"},
    }


def test_the_snapshot_reaches_the_written_payload_after_a_commit(db_session: Session) -> None:
    """快照里的 payload 取的是**列里那一份**，不是调用方手里那个 dict 的现值。

    入队后先落库再领取，中途把原 dict 改成别的形状，领取到的仍是库里那一条——这条与上一条
    合起来才说明「拷贝」发生在入队那一刻，而不是靠后面的复制补救。
    """
    payload: dict[str, Any] = {"ids": [7]}
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE, payload=payload)
    db_session.commit()
    payload["ids"] = [8]

    claimed = claim_next_jobs(db_session, worker_id=WORKER, now=T0, limit=1)
    assert [c.job_id for c in claimed] == [job.id]
    assert claimed[0].payload["ids"] == (7,)


def test_the_claimed_snapshot_carries_the_row_request_id(db_session: Session) -> None:
    """`ClaimedJob.request_id` 的**唯一载体在这里**，而不在四跳那几份用例里。

    它是 2026-12-24 变异复验现量出来的缺口：把 `workers/claim.py` 里那一行改成 `request_id=None`，
    `tests/test_workers_parse.py` 57 发全绿——因为四跳用例自己手搓 `ClaimedJob`，根本不经过这里。
    于是「领取侧漏读一列」在替身级是**静默的**：不报错、不改终态，只有从 id 找回一条链时才发现
    它从第二跳起就是空的（规矩 10 那一族的形状）。
    两档一起做才完整：带值的行要交回那枚串（挡「恒 None」），历史行要交回 `None` 而不是空串
    （挡「把没有请求上下文洗成一枚可等值匹配的空串」）。
    """
    keyed = enqueue(
        db_session,
        tenant_id=1,
        kind=JobKind.PARSE,
        dedupe_key="parse-keyed",
        request_id=CLAIMED_REQUEST,
    )
    legacy = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE, dedupe_key="parse-legacy")
    db_session.commit()

    claimed = claim_next_jobs(db_session, worker_id=WORKER, now=T0, limit=2)
    by_id = {int(item.job_id): item for item in claimed}
    assert by_id[int(keyed.id)].request_id == CLAIMED_REQUEST
    assert by_id[int(legacy.id)].request_id is None


def test_missing_payload_becomes_an_empty_dict(db_session: Session) -> None:
    """`payload` 列 NOT NULL：不传要落 `{}` 而不是 None（None 会在 MySQL 上撞 1048）。"""
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE)
    assert _reload(db_session, job.id).payload == {}


def test_a_set_inside_the_payload_dies_at_the_flush(db_session: Session) -> None:
    """`payload.py` 那句「set 不递归」的前提在这里，别让它变成民间说法。

    两个拷贝函数只认 Mapping 与 list/tuple，`set` 原样透出。之所以敢这样，是因为 JSON 列的
    序列化器就是 `json.dumps`，它遇到 set 在 flush 期就炸——于是「库里的 payload 含 set」这个
    形状经本层写入路径不存在，领取侧也就永远冻不到一个 set。**如果哪天这个前提变了**（比如换
    了自定义 serializer 或 SQLAlchemy 开始把 set 串化），`freeze_payload` 会悄悄交出一个可变的
    set，那条只读承诺就漏了一个洞——所以这一条要红给人看。
    """
    job = IngestJob(tenant_id=1, kind=JobKind.PARSE, payload={"ids": {1, 2}})
    db_session.add(job)

    with pytest.raises(StatementError) as exc_info:
        db_session.flush()
    assert isinstance(exc_info.value.orig, TypeError)
    assert "set" in str(exc_info.value.orig)


@pytest.mark.parametrize(
    ("kwargs", "reason"),
    [
        ({"tenant_id": 0}, "tenant_id"),
        ({"tenant_id": -1}, "tenant_id"),
        ({"tenant_id": True}, "tenant_id"),
        ({"document_id": 0}, "document_id"),
        ({"version_id": -3}, "version_id"),
        ({"dedupe_key": ""}, "dedupe_key"),
        ({"dedupe_key": "   "}, "dedupe_key"),
        ({"dedupe_key": "x" * 129}, "dedupe_key"),
        ({"max_attempts": 0}, "max_attempts"),
        ({"max_attempts": -1}, "max_attempts"),
        ({"limit": 0}, "limit"),
    ],
)
def test_bad_shapes_fail_before_touching_the_database(
    db_session: Session, kwargs: dict[str, Any], reason: str
) -> None:
    """形状错误（我们的代码 bug）走 ValueError，不伪装成 4xx，也不能先写脏行。

    `limit` 不属于入队参数，单独走 `claim_next_jobs` 校验，见下面那条分支。
    """
    if reason == "limit":
        with pytest.raises(ValueError, match="limit"):
            claim_next_jobs(db_session, worker_id=WORKER, now=T0, limit=kwargs["limit"])
        return
    args: dict[str, Any] = {"tenant_id": 1, "kind": JobKind.PARSE}
    args.update(kwargs)
    with pytest.raises(ValueError, match=reason):
        enqueue(db_session, **args)
    assert db_session.scalar(select(func.count()).select_from(IngestJob)) == 0


def test_a_whitespace_dedupe_key_is_trimmed_to_the_same_key(db_session: Session) -> None:
    """首尾空白会被 strip：`"parse-1 "` 与 `"parse-1"` 必须是同一个幂等键。

    不 strip 的话，一个来自配置或拼接的尾空格就会让同一次导入排两次队。
    """
    first = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE, dedupe_key="parse-1")
    second = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE, dedupe_key="  parse-1  ")
    assert second.id == first.id


def test_a_real_target_is_accepted(db_session: Session) -> None:
    """正向对照：真实的 document/version 链必须入队成功并原样带上两个 id。

    没有这条，下面三条「坏引用被拦」的用例可能只是恰好被外键或别的错误挡下来，测不到
    `_require_target` 本身。
    """
    tenant_id, document_id, version_id = _target(db_session)
    job = enqueue(
        db_session,
        tenant_id=tenant_id,
        kind=JobKind.CHUNK,
        document_id=document_id,
        version_id=version_id,
    )
    assert (_reload(db_session, job.id).document_id, job.version_id) == (document_id, version_id)


def test_an_absent_document_reference_is_a_conflict_not_a_five_hundred(db_session: Session) -> None:
    """编出来的 `document_id` 报 409，而不是让它撞外键变成 500。

    不挡的话 MySQL 抛 1452 / SQLite 抛 FOREIGN KEY constraint failed，文案里既没有「哪一侧
    错了」也看不出这是入队参数的问题——在 worker 里它长得像内部故障，没人会去查调用方。
    """
    tenant_id, _, _ = _target(db_session)
    with pytest.raises(JobStateError, match="document"):
        enqueue(db_session, tenant_id=tenant_id, kind=JobKind.PARSE, document_id=999999)
    assert db_session.scalar(select(func.count()).select_from(IngestJob)) == 0


def test_an_absent_version_reference_is_a_conflict_not_a_five_hundred(db_session: Session) -> None:
    tenant_id, document_id, _ = _target(db_session)
    with pytest.raises(JobStateError, match="version"):
        enqueue(
            db_session,
            tenant_id=tenant_id,
            kind=JobKind.PARSE,
            document_id=document_id,
            version_id=999999,
        )
    assert db_session.scalar(select(func.count()).select_from(IngestJob)) == 0


def test_a_version_from_another_tenant_is_not_visible_to_the_caller(db_session: Session) -> None:
    """跨租户的 version_id 与「不存在」走同一条 409，不能把它探测成「存在但不属于你」。"""
    tenant_id, _, _ = _target(db_session, slug="acme")
    other_id, _, other_version = _target(db_session, slug="other")

    with pytest.raises(JobStateError, match="version"):
        enqueue(db_session, tenant_id=tenant_id, kind=JobKind.PARSE, version_id=other_version)
    # 反向对照：带着它自己的租户就能入队，说明被拦的原因是租户而不是 id 形状
    ok = enqueue(db_session, tenant_id=other_id, kind=JobKind.PARSE, version_id=other_version)
    assert ok.tenant_id == other_id


def test_a_document_and_version_that_do_not_match_are_rejected(db_session: Session) -> None:
    """两个 id 各自都存在、但在同一租户下互不属于对方——外键不会拦，只有语义谓词会拦。

    这是唯一能真正走到「不属于」分支的形状：跨租户的 version 会先被租户谓词拦成「不存在」，
    把那条分支测成它。同租户的两份文档才让「version 挂错了 document」这件事暴露出来。
    """
    tenant = make_tenant(db_session)
    kb = make_kb(db_session, tenant)
    left = make_document(db_session, tenant, kb, title="甲")
    right = make_document(db_session, tenant, kb, title="乙")
    right_version = make_version(db_session, tenant, right)

    with pytest.raises(JobStateError, match="不属于"):
        enqueue(
            db_session,
            tenant_id=tenant.id,
            kind=JobKind.PARSE,
            document_id=left.id,
            version_id=right_version.id,
        )
    assert db_session.scalar(select(func.count()).select_from(IngestJob)) == 0


def test_enqueue_coerces_a_kind_value_string_and_rejects_garbage(
    db_session: Session,
) -> None:
    """入队侧也收 value 串（配置里拿到的是字符串），但拼错必须当场报错。

    与 `claim` 侧的 `test_kinds_are_coerced_and_garbage_is_rejected` 是两个入口，各自都得挡：
    这里漏掉的话 `"emebd"` 会直接进 ENUM 列——SQLite 照收，MySQL strict 下是 1265 截断，
    两种结局之后 `kind IN (...)` 永远匹配不上它，任务安静地躺在 pending 且零报错。
    """
    job = enqueue(db_session, tenant_id=1, kind="chunk")  # type: ignore[arg-type]
    assert job.kind is JobKind.CHUNK

    with pytest.raises(ValueError, match="kind"):
        enqueue(db_session, tenant_id=1, kind="emebd")  # type: ignore[arg-type]
    assert db_session.scalar(select(func.count()).select_from(IngestJob)) == 1


def test_a_non_string_dedupe_key_is_rejected(db_session: Session) -> None:
    """把 `version_id` 当键直接传（整数）要报错，不能靠字符串化蒙过去。

    字符串化的话 `7` 与 `"7"` 撞成同一个键，两条语义不同的任务共享一条 job——
    表现是其中一种从来没被排过队，而 `dedupe_key` 那一列看着完全正常。
    """
    with pytest.raises(ValueError, match="dedupe_key"):
        enqueue(db_session, tenant_id=1, kind=JobKind.PARSE, dedupe_key=7)  # type: ignore[arg-type]
    assert db_session.scalar(select(func.count()).select_from(IngestJob)) == 0


def test_a_conflict_the_fallback_cannot_explain_is_reraised(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """唯一索引说「撞了」、回读说「没有这一条」时，异常原样外抛，不编一个假返回值。

    上面那条抢先用例走的是兜底成功的路径，这条钉它的反面。吞掉这个形状（比如「撞了就
    随便返回一条」）会让调用方以为排上了队，而库里根本没有那一行——比一个难看的
    `IntegrityError` 糟得多。形状靠「两次查询都瞎」复现：前置查询放行、INSERT 真撞已有的键、
    回读仍然返回 None。
    """
    enqueue(db_session, tenant_id=1, kind=JobKind.PARSE, dedupe_key="parse-blind")

    from kb.workers import queue as enqueue_module

    def blind(_session: Session, _tenant_id: int, _key: str) -> None:
        """两次都答「没有这一条」：前置查询与兜底回读同时瞎掉。"""
        return

    monkeypatch.setattr(enqueue_module, "_find_by_dedupe_key", blind)
    with pytest.raises(IntegrityError):
        enqueue(db_session, tenant_id=1, kind=JobKind.CHUNK, dedupe_key="parse-blind")
    assert db_session.scalar(select(func.count()).select_from(IngestJob)) == 1

    # 那次失败的建行没有留下「等着被再插一遍」的对象：存盘点回滚已把它摘出 session。
    # 这条断言同时说明 `_insert` 里那句 `expunge` 在当前 SQLAlchemy 上是防御性的
    # （实测 `session.new` 已为空，那一行不执行），留着它是防版本差异，不是忘了删。
    assert len(db_session.new) == 0
    db_session.flush()
    db_session.commit()
    assert db_session.scalar(select(func.count()).select_from(IngestJob)) == 1


# ---------------------------------------------------------------------------
# 3. 领取谓词
# ---------------------------------------------------------------------------


def test_a_null_run_after_is_claimable(db_session: Session) -> None:
    """`run_after IS NULL`（新入队的默认形状）必须能领到。

    漏掉 `OR run_after IS NULL` 分支的话，`NULL <= now` 求值为 UNKNOWN，新任务**永远领不到**，
    而且不报错、不超时、后台里就是一排安静的 pending。这一条与下面那条是成对的：
    只测「NULL 能领」测不出谓词写成了 `run_after IS NOT NULL`，只测「未到点不能领」
    测不出把 NULL 一起挡掉了。
    """
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE)
    claimed = claim_next_jobs(db_session, worker_id=WORKER, now=T0)

    assert [c.job_id for c in claimed] == [job.id]


def test_a_future_run_after_is_not_claimable_but_a_past_one_is(db_session: Session) -> None:
    later = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE, run_after=T0 + timedelta(days=1))
    past = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE, run_after=T0 - timedelta(seconds=1))

    claimed = claim_next_jobs(db_session, worker_id=WORKER, now=T0)
    assert [c.job_id for c in claimed] == [past.id]
    assert _reload(db_session, later.id).status == JobStatus.PENDING.value


def test_the_due_boundary_is_inclusive(db_session: Session) -> None:
    """`run_after == now` 算到点（`<=` 而非 `<`）：退避后的第一次重试不该白等一个 tick。"""
    exact = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE, run_after=T0)

    assert [c.job_id for c in claim_next_jobs(db_session, worker_id=WORKER, now=T0)] == [exact.id]


def test_one_microsecond_later_is_stuck(db_session: Session) -> None:
    """反方向：`run_after` 比 `now` 晚 1 微秒就不能领（`DATETIME(6)` 有微秒精度，边界真能踩到）。"""
    job = enqueue(
        db_session, tenant_id=1, kind=JobKind.PARSE, run_after=T0 + timedelta(microseconds=1)
    )

    assert claim_next_jobs(db_session, worker_id=WORKER, now=T0) == ()
    assert _reload(db_session, job.id).status == JobStatus.PENDING.value
    assert _reload(db_session, job.id).attempts == 0


def test_claim_only_takes_pending_rows(db_session: Session) -> None:
    """running / succeeded / failed / canceled 都不能被领走，pending 是对照组。

    「租约未到的 running 行不被第二个 worker 领走」是靠**谓词只认 pending** 实现的，不是靠
    `locked_at` 判断——把 running 纳入 claim 谓词会让租期判定在两处并存、迟早分叉。
    这里给每条非 pending 行都配一个「早已到点、租约正在进行中」的形状，确保「领不到」不是
    因为 run_after 挡着（那会掩盖真正的 kind/status 谓词错误）。
    """
    held = {
        status: _job(
            db_session, status=status, locked_by="worker-other", locked_at=T0 - timedelta(seconds=1)
        )
        for status in JobStatus
        if status is not JobStatus.PENDING
    }
    pending = _job(db_session, status=JobStatus.PENDING)

    claimed = claim_next_jobs(db_session, worker_id=WORKER, now=T0)
    assert [c.job_id for c in claimed] == [pending.id]
    for status, row in held.items():
        fresh = _reload(db_session, row.id)
        assert fresh.status == status.value
        assert fresh.locked_by == "worker-other"
        assert fresh.attempts == 0, f"{status} 行被 claim 改写过 attempts"


def test_claim_marks_running_and_counts_the_attempt(db_session: Session) -> None:
    """领取即记账：status/locked_by/locked_at/attempts/started_at 五件事在同一条 UPDATE 之前完成。

    `attempts` 在**领取时** +1 而不是失败时 +1：否则一个每次把进程搞崩的 job 永远不消耗重试
    预算，会无限重跑。这条决定连带 `fail` 的边界（`>=`）见第 5 组。
    """
    job = enqueue(db_session, tenant_id=1, kind=JobKind.INDEX)

    claimed = claim_next_jobs(db_session, worker_id=WORKER, now=T0)
    assert len(claimed) == 1
    fresh = _reload(db_session, job.id)
    assert fresh.status == JobStatus.RUNNING.value
    assert fresh.locked_by == WORKER
    assert fresh.locked_at == T0
    assert fresh.attempts == 1
    assert fresh.started_at == T0
    assert claimed[0].attempts == 1


def test_a_reclaim_does_not_move_started_at(db_session: Session) -> None:
    """重领不覆盖 `started_at`：否则「排队多久」与「跑了多久」就分不开了。"""
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE)
    claim_next_jobs(db_session, worker_id=WORKER, now=T0)
    first_started = _reload(db_session, job.id).started_at

    # 手工退回 pending（模拟 fail 之后的重排），再晚一点被另一个 worker 领走
    _reload(db_session, job.id).status = JobStatus.PENDING.value
    db_session.flush()
    claim_next_jobs(db_session, worker_id="worker-b", now=T0 + timedelta(minutes=5))

    fresh = _reload(db_session, job.id)
    assert fresh.started_at == first_started == T0
    assert fresh.locked_at == T0 + timedelta(minutes=5)
    assert fresh.locked_by == "worker-b"
    assert fresh.attempts == 2


def test_claim_order_is_run_after_then_id(db_session: Session) -> None:
    """排序确定：`run_after` 升序（NULL 在最前，即「无延迟 = 最急」）再按 id 升序。

    顺序不是审美问题：不带 id 兜底时，同 `run_after` 的多行由优化器决定先后，
    两个 worker 的领取次序会随执行计划变化，压测与排查都对不上号。
    """
    tie_first = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE, run_after=T0)
    tie_second = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE, run_after=T0)
    urgent = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE)  # run_after 为 NULL
    soon = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE, run_after=T0 - timedelta(hours=1))

    claimed = claim_next_jobs(db_session, worker_id=WORKER, now=T0)
    assert [c.job_id for c in claimed] == [
        urgent.id,
        soon.id,
        tie_first.id,
        tie_second.id,
    ]


def test_kinds_narrows_the_claim_and_an_empty_kind_set_claims_nothing(
    db_session: Session,
) -> None:
    """`kinds=()` 是「这个 worker 只跑这些 kind，而这批里没有」，必须返回空。

    退化成「空集合 = 不加过滤」会让一个只注册了 parse 的 worker 把 embed 任务领走，
    然后按「没有 handler」失败掉——白烧一次重试预算，还把别人的任务打成 FAILED。
    """
    parse = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE)
    embed = enqueue(db_session, tenant_id=1, kind=JobKind.EMBED)

    assert [
        c.job_id
        for c in claim_next_jobs(db_session, worker_id=WORKER, now=T0, kinds=[JobKind.EMBED])
    ] == [embed.id]
    assert (
        claim_next_jobs(db_session, worker_id=WORKER, now=T0 + timedelta(seconds=1), kinds=()) == ()
    )
    assert _reload(db_session, parse.id).status == JobStatus.PENDING.value


def test_kinds_are_coerced_and_garbage_is_rejected(db_session: Session) -> None:
    """kind 收 `JobKind` 也收它的 value 串；不认识的值立刻报错，而不是静默领不到东西。"""
    embed = enqueue(db_session, tenant_id=1, kind=JobKind.EMBED)
    assert [
        c.job_id for c in claim_next_jobs(db_session, worker_id=WORKER, now=T0, kinds=["embed"])
    ] == [embed.id]
    with pytest.raises(ValueError, match="kind"):
        claim_next_jobs(db_session, worker_id=WORKER, now=T0, kinds=["not_a_kind"])  # type: ignore[list-item]


def test_limit_caps_the_batch_and_defaults_to_the_module_constant(db_session: Session) -> None:
    # 池子要明显深于 limit：第一批被 limit=3 领走后，剩下的仍够默认上限领满一次，
    # 否则第二个断言测到的是「队列空了」而不是「上限生效」。
    total = 2 * CLAIM_BATCH_LIMIT + 3
    for _ in range(total):
        enqueue(db_session, tenant_id=1, kind=JobKind.PARSE)

    first = claim_next_jobs(db_session, worker_id=WORKER, now=T0, limit=3)
    second = claim_next_jobs(db_session, worker_id=WORKER, now=T0)
    assert len(first) == 3
    assert len(second) == CLAIM_BATCH_LIMIT
    assert {c.job_id for c in first}.isdisjoint({c.job_id for c in second})
    remaining = db_session.scalar(
        select(func.count())
        .select_from(IngestJob)
        .where(IngestJob.status == JobStatus.PENDING.value)
    )
    assert remaining == total - len(first) - len(second)


def test_the_batch_limit_has_a_ceiling_and_the_boundary_still_passes(
    db_session: Session,
) -> None:
    """`limit` 只有下界是不够的：`limit=10**6` 会把「一条语句锁一百万行」当成合法请求。

    领取不是只读查询——它同时 `UPDATE ... status=running`，所以过大的批量意味着长时间持有
    大量行锁与一个巨大的事务，直接把 `SKIP LOCKED` 想解决的争用变成全表级别的。原先只有
    `require_positive_id` 挡得住 0 和负数。

    两个方向都测：只测超限**测不出比较符写反**（`>=` 与 `>` 一错就把合法值挡在外面），
    所以恰好等于上界必须真领得到。
    """
    for _ in range(BATCH_LIMIT_MAX):
        enqueue(db_session, tenant_id=1, kind=JobKind.PARSE)

    at_ceiling = claim_next_jobs(db_session, worker_id=WORKER, now=T0, limit=BATCH_LIMIT_MAX)
    assert len(at_ceiling) == BATCH_LIMIT_MAX

    with pytest.raises(ValueError, match="limit") as exc_info:
        claim_next_jobs(db_session, worker_id=WORKER, now=T0, limit=BATCH_LIMIT_MAX + 1)
    # 报错要说清上限是谁、收到的是多少——只说「too large」等于让调用方去猜该改哪一侧
    assert str(BATCH_LIMIT_MAX) in str(exc_info.value)
    assert str(BATCH_LIMIT_MAX + 1) in str(exc_info.value)

    # 回收走同一个上界：它同样是一次带谓词的批量 UPDATE
    with pytest.raises(ValueError, match="limit"):
        reclaim_stale(db_session, now=T0, limit=BATCH_LIMIT_MAX + 1)


def test_the_snapshot_payload_is_read_only_at_every_depth(db_session: Session) -> None:
    """handler 往 payload 里塞中间结果，必须在**任何深度**都是 TypeError，而不是静默丢弃。

    只冻顶层时 `job.payload["opts"]["stage"] = "done"` 会写进库里的内层 dict 却不会 UPDATE
    （JSON 列没有变更跟踪），于是 handler 以为记上了、下一轮领取又看不见——比报错难查一个数量级。
    list 冻成 tuple 因此不是洁癖：它是「这一份是只读快照」唯一的机器证据。
    """
    enqueue(
        db_session,
        tenant_id=1,
        kind=JobKind.PARSE,
        payload={"opts": {"stage": "start"}, "ids": [1, 2]},
    )

    snapshot = claim_next_jobs(db_session, worker_id=WORKER, now=T0, limit=1)[0]
    with pytest.raises(TypeError):
        snapshot.payload["added"] = 1  # type: ignore[index]
    with pytest.raises(TypeError):
        snapshot.payload["opts"]["stage"] = "done"  # type: ignore[index]
    with pytest.raises(AttributeError):
        snapshot.payload["ids"].append(3)  # type: ignore[attr-defined]
    assert snapshot.payload["ids"] == (1, 2)
    assert _reload(db_session, snapshot.job_id).payload["opts"] == {"stage": "start"}


def test_a_non_string_payload_is_refused_before_the_flush(db_session: Session) -> None:
    """payload 的形状是 JSON **对象**：给 list / 字符串要在触库前报 ValueError。

    不挡的话，报错会落到 SQLAlchemy 的 JSON 序列化或 MySQL 1525 那一族，栈顶离入队点很远，
    而事实只是「调用方传错了形状」——与本层「形状错误走 ValueError 且挡在触库之前」同一条。
    """
    with pytest.raises(ValueError, match="payload"):
        enqueue(db_session, tenant_id=1, kind=JobKind.PARSE, payload=["a", "b"])  # type: ignore[arg-type]
    assert db_session.scalar(select(func.count()).select_from(IngestJob)) == 0


def test_a_negative_worker_id_shape_is_rejected(db_session: Session) -> None:
    """`worker_id` 是 `String(64)`，空白或超长必须在触库前拒。

    超长的进程名在非 strict 模式下会被截断，两个 worker 的 `locked_by` 变得相同之后，
    持有者校验就形同虚设（`renew`/`fail` 会替别人改写行）。
    """
    with pytest.raises(ValueError, match="worker_id"):
        claim_next_jobs(db_session, worker_id="   ", now=T0)
    with pytest.raises(ValueError, match="worker_id"):
        claim_next_jobs(db_session, worker_id="w" * 65, now=T0)


def test_the_copied_column_widths_still_match_the_orm() -> None:
    """三个列宽常量是**复制**进本层的，这一条就是那次复制的承诺（沿用 `draft.py:9-13` 那套）。

    脱钩的形状不是报错而是走到 INSERT 才炸（MySQL strict 下 1406），或更坏：常量被调小后
    本层提前拒了一个模型其实收得下的值，谁都不知道宽容量白扣了一份。

    注释里刻意**不写 `job.py` 的行号**——本轮清掉的四条旧引用正是这种自己会烂的坐标
    （`locked_by` 早已不在第 62 行）。列名不会腐，而这里正是把它变成机器断言的地方。
    """
    table = IngestJob.__table__

    assert table.c.locked_by.type.length == WORKER_ID_MAX_LENGTH
    assert table.c.last_error.type.length == ERROR_TEXT_MAX_LENGTH
    assert table.c.dedupe_key.type.length == DEDUPE_KEY_MAX_LENGTH
    # 幂等键的列宽必须与 `uq_ingest_job_tenant_dedupe_key` 指认的是同一列：
    # 常量对上了列、列却不是唯一索引那一列，`enqueue` 的前置查询就在替另一列把关
    assert "dedupe_key" in {
        column.name
        for constraint in table.constraints
        if isinstance(constraint, UniqueConstraint)
        for column in constraint.columns
    }


def test_dirty_attempts_do_not_make_a_job_unclaimable(db_session: Session) -> None:
    """谓词刻意**不看** `attempts < max_attempts`。

    加上它，一条脏数据（手工把 attempts 写成 99 而 status 还是 pending）会变成「永远 pending
    且零报错」——正是本文件第 3 组在防的那类静默。让它能被领一次，下一次 `fail` 就直接落
    FAILED（99 >= 3），账目有出口。
    """
    job = _job(db_session, attempts=99, max_attempts=DEFAULT_MAX_ATTEMPTS)

    claimed = claim_next_jobs(db_session, worker_id=WORKER, now=T0)
    assert [c.job_id for c in claimed] == [job.id]
    assert _reload(db_session, job.id).attempts == 100


def test_claim_counts_from_the_stored_attempts_not_the_memory_copy(
    db_session: Session,
) -> None:
    """领取时的 `attempts + 1` 必须加在**库里的值**上，不是本 Session 那份旧副本上。

    常驻 worker 复用同一个 Session，所以「上一轮我自己结算过的那行」会留在 identity map 里。
    中间别的 worker 烧掉一轮重试，本 Session 再领它就会把 2 写回成 2（内存是 1，+1=2）而不是
    3——重试预算被静默低估，`max_attempts` 这道闸就多放行几轮。与 `test_a_row_taken_over_...`
    同一族：读要权威，不能信内存。
    """
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE, max_attempts=5)
    claim_next_jobs(db_session, worker_id=WORKER, now=T0)
    fail(db_session, job_id=job.id, worker_id=WORKER, now=T0, error="第一轮")

    # 另一个进程领走又退回：库里的 attempts 变成 2，本 Session 不知情
    db_session.execute(
        text(
            "UPDATE ingest_job SET attempts = 2, locked_by = NULL, locked_at = NULL WHERE id = :i"
        ),
        {"i": job.id},
    )

    claim_next_jobs(db_session, worker_id="worker-b", now=T0 + timedelta(minutes=1))
    assert _reload(db_session, job.id).attempts == 3, "要在库里的 2 之上 +1，不是内存的 1"


def test_sqlite_drops_the_row_lock_clause(db_session: Session) -> None:
    """把「SQLite 上没有 SKIP LOCKED 对应物」这条事实钉进测试里。

    它不报错——编译结果里那一段直接消失（见 `Session.with_for_update` 在 SQLite 方言下的
    `for_update_clause`）。本文件的用例因此只证状态机，不证并发；如果哪天 SQLAlchemy 改成
    抛异常，这条会先红，提醒我们不是「并发已验」。
    """
    stmt = (
        select(IngestJob.id)
        .where(IngestJob.status == JobStatus.PENDING.value)
        .with_for_update(skip_locked=True)
    )
    compiled = str(stmt.compile(db_session.bind))

    assert "FOR UPDATE" not in compiled.upper()
    assert "SKIP LOCKED" not in compiled.upper()


# ---------------------------------------------------------------------------
# 4. 续租
# ---------------------------------------------------------------------------


def test_the_holder_can_push_the_lease_forward(db_session: Session) -> None:
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE)
    claim_next_jobs(db_session, worker_id=WORKER, now=T0)

    assert renew(db_session, job_id=job.id, worker_id=WORKER, now=T0 + timedelta(minutes=2)) is True
    assert _reload(db_session, job.id).locked_at == T0 + timedelta(minutes=2)


def test_a_non_holder_cannot_renew(db_session: Session) -> None:
    """续租只认当前持有者，且**返回 False 而不是抛错**。

    选 False 的理由：续租失败在 worker 循环里是常规分支（租约被回收后，自己的下一步就是
    放弃这条任务），把它做成异常会让「正常的竞争结果」变成每条都要 try/except 的异常路径。
    调用方**必须**检查返回值——不检查就等于在替别人干活。
    """
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE)
    claim_next_jobs(db_session, worker_id=WORKER, now=T0)

    assert (
        renew(db_session, job_id=job.id, worker_id="worker-b", now=T0 + timedelta(minutes=2))
        is False
    )
    fresh = _reload(db_session, job.id)
    assert fresh.locked_at == T0
    assert fresh.locked_by == WORKER
    assert fresh.status == JobStatus.RUNNING.value


@pytest.mark.parametrize("status", list(JobStatus))
def test_renew_only_works_on_a_running_row(db_session: Session, status: JobStatus) -> None:
    """非 running（以及不存在的 id）一律 False，且不改行。"""
    job = _job(db_session, status=status, locked_by=WORKER, locked_at=T0)
    at = T0 + timedelta(minutes=1)

    assert renew(db_session, job_id=job.id, worker_id=WORKER, now=at) is (
        status is JobStatus.RUNNING
    )
    assert _reload(db_session, job.id).locked_at == (at if status is JobStatus.RUNNING else T0)


def test_a_backwards_clock_cannot_rewind_the_lease(db_session: Session) -> None:
    """`renew` 只许把 `locked_at` 写**新**，写旧要报错，不能静默回拨。

    要挡的形态：`run_once` 的 `now` 由调用方注入，心跳用的是自己的 `clock`（默认 `utc_now`），
    于是**两个时钟在写同一列**。后一拍若拿到更旧的值，租约就被往回拨——而 `reclaim_stale` 的谓词
    是 `locked_at < now - CLAIM_TIMEOUT`，一次回拨能让一条**正在跑**的行立刻被判过期并被别人抢走，
    两个 worker 各跑一遍同一个 handler，账面上一切正常。

    三个选项里为什么选报错：

    - **返回 False 不行**：False 的语义是「我已不是持有者，放弃这条任务」，而此刻我确实是持有者，
      只是手里的时钟坏了。伪装成易主会让 worker 丢弃已经跑出来的结果去重跑一遍。
    - **照旧写进去不行**：那是把故障推迟成误回收，而误回收在这里不可逆（`attempts` 挂在领取上，
      抢一次烧一次预算）。
    - **不用 `AppError`/409**：409 那一族在本层说的是「两侧不一致 / 租约真的没了」，那是可恢复的
      运行期状态；注入一个过去的时间是**调用方的 bug**，与 `checks.require_*` 同族走 ValueError。
    """
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE)
    claim_next_jobs(db_session, worker_id=WORKER, now=T0)
    ahead = T0 + timedelta(minutes=5)
    assert renew(db_session, job_id=job.id, worker_id=WORKER, now=ahead) is True

    earlier = T0 + timedelta(minutes=1)
    with pytest.raises(ValueError, match="locked_at") as exc_info:
        renew(db_session, job_id=job.id, worker_id=WORKER, now=earlier)
    # 报错要点名两侧，调用方才分得清是心跳的时钟坏了还是注入的 now 坏了
    assert ahead.isoformat() in str(exc_info.value)
    assert earlier.isoformat() in str(exc_info.value)
    # 而且是**先判后写**：半截回拨比干脆拒绝难查得多
    assert _reload(db_session, job.id).locked_at == ahead


def test_the_lease_clock_may_stay_put_rather_than_rewind(db_session: Session) -> None:
    """与上一条成对：判据是「不许变旧」，不是「必须严格变新」，所以相等必须放过。

    写成 `<=` 会挡掉正常路径——`run_once` 用同一个注入的 `now` 走完领取，测试里也常拿固定时刻
    连打几拍。而报错的样子与「时钟真的坏了」完全一样，那种假故障比漏判更难归因。
    """
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE)
    claim_next_jobs(db_session, worker_id=WORKER, now=T0)

    assert renew(db_session, job_id=job.id, worker_id=WORKER, now=T0) is True
    assert _reload(db_session, job.id).locked_at == T0


def test_a_backwards_clock_from_a_non_holder_is_still_just_false(db_session: Session) -> None:
    """顺序是刻意的：**先判持有者，再判时钟方向**。

    反过来会让「行早被别人领走 + 我手里的时钟也旧」这个组合抛 ValueError——把一个常规的竞争结果
    变成异常路径，而 `renew` 返回 False 的整条契约就是「正常竞争不该 try/except」。
    """
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE)
    claim_next_jobs(db_session, worker_id=WORKER, now=T0)
    _handed_over(db_session, job.id, "worker-b")

    assert renew(db_session, job_id=job.id, worker_id=WORKER, now=T0 - timedelta(hours=1)) is False


def test_a_running_row_without_a_lease_stamp_still_accepts_any_clock(db_session: Session) -> None:
    """`locked_at IS NULL` 的 running 行没有基准可比，不能因为比不出来就拒绝续租。

    这种行只可能来自库外写入（`_job` 直接造），`reclaim_stale` 已把 NULL 当「最该回收」处理。
    续租这一侧若拿 NULL 报 ValueError，那条脏行就**永远修不好**：持有者每敲一拍都被拒，
    `locked_at` 照旧是 NULL。没有基准时的正确做法是接受并写下第一个值。
    """
    job = _job(db_session, status=JobStatus.RUNNING, locked_by=WORKER, locked_at=None)

    assert renew(db_session, job_id=job.id, worker_id=WORKER, now=T0) is True
    assert _reload(db_session, job.id).locked_at == T0


def test_renew_on_an_absent_job_is_false(db_session: Session) -> None:
    assert renew(db_session, job_id=424242, worker_id=WORKER, now=T0) is False


# ---------------------------------------------------------------------------
# 5. 结算
# ---------------------------------------------------------------------------


def test_succeed_lands_the_terminal_state(db_session: Session) -> None:
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE)
    claim_next_jobs(db_session, worker_id=WORKER, now=T0)

    done = succeed(db_session, job_id=job.id, worker_id=WORKER, now=T0 + timedelta(seconds=30))
    assert done.status is JobStatus.SUCCEEDED
    assert done.attempts == 1
    row = _reload(db_session, job.id)
    assert row.finished_at == T0 + timedelta(seconds=30)


def test_the_settlement_is_a_snapshot_not_the_row(db_session: Session) -> None:
    """`succeed` / `fail` 交出去的是结算 DTO，不是 `IngestJob` 实体。

    返回实体时调用方 `settled.status = JobStatus.PENDING` 就能把状态机改掉——而「谁能写状态」
    正是 `settle.py` 与 `claim.py` 分工的全部内容（领取只写 running，结算只写终态或退回）。
    与 `ClaimedJob` 是同一条边界，只是这一半之前漏了。

    第二个理由是「提交之后还读不读得动」：`run_once` 结算完就 commit，SQLAlchemy 会 expire
    实例，之后再碰实体属性要么触发一次没人预期的 reload、要么在 Session 已关时直接
    `DetachedInstanceError`。结算结果恰恰是调用方最想在跑完一批之后拿着做账的东西。
    """
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE)
    claim_next_jobs(db_session, worker_id=WORKER, now=T0)

    settled = succeed(db_session, job_id=job.id, worker_id=WORKER, now=T0)
    assert isinstance(settled, JobSettlement)
    assert not isinstance(settled, IngestJob)
    # 没有任何 ORM 仪表：它不是被 instrumented 的行，读它永远不会回库
    assert sqlalchemy.inspect(settled, raiseerr=False) is None

    with pytest.raises(FrozenInstanceError):
        settled.status = JobStatus.PENDING  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        settled.attempts = 99  # type: ignore[misc]
    assert _reload(db_session, job.id).status == JobStatus.SUCCEEDED.value


def test_the_settlement_still_reads_after_the_row_leaves_the_session(
    db_session: Session,
) -> None:
    """提交并逐出实例之后，结算快照必须照样读得动——这正是不返回实体的可观测差别。

    `commit()` 默认 expire 所有实例，`expunge_all()` 再把它们与 Session 脱钩：换成返回实体，
    此处读 `.status` 就是 `DetachedInstanceError`。这条不是洁癖：`run_once` 每条 job 结算后
    都提交一次，调用方拿到返回值时行**必然**已经处于这个状态。
    """
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE, max_attempts=1)
    claim_next_jobs(db_session, worker_id=WORKER, now=T0)

    job_id = job.id  # 后面 job 会与 Session 脱钩，那时连 `.id` 都读不动
    settled = fail(db_session, job_id=job_id, worker_id=WORKER, now=T0, error="上游 502")
    db_session.commit()
    db_session.expunge_all()

    # 同一时刻读实体就是 DetachedInstanceError——本用例第一版把 `job.id` 读在了逐出之后，
    # 当场炸出这个错（2026-12-09 实测）。快照不受影响，因为它压根没有可 reload 的列。
    with pytest.raises(DetachedInstanceError):
        _ = job.status
    assert settled.job_id == job_id
    assert settled.status is JobStatus.FAILED
    assert settled.attempts == 1


def test_the_settlement_carries_only_the_columns_someone_actually_consumes() -> None:
    """字段集是钉死的三个：`job_id / status / attempts`。

    刻意**不加** `is_terminal` / `will_retry` / `finished_at` 这类「看起来总会用到」的属性——
    生产代码只消费 `status`（`runner.py` 的 `settled_as`）与 `attempts`，多出来的每一个属性都
    是一处「改错了也不会红」的死表面。同样的裁决见 `heartbeat.py` 的 `HeartbeatReport`。

    列值（`run_after` / `last_error` / `locked_by` / `finished_at`）**不在**这里：那些要断言
    「写进库了吗」，而断言快照对象的字段证不了这件事——重新读库才是证据，见本文件其余结算用例
    一律走 `_reload`。
    """
    names = tuple(field.name for field in dataclasses.fields(JobSettlement))
    assert names == ("job_id", "status", "attempts")


def test_a_zombie_worker_cannot_settle(db_session: Session) -> None:
    """不是持有者就不能结算，succeed 与 fail 都报 `LeaseLostError`（409）。

    与 `renew` 相反，这里选**抛错**：结算时不持有租约意味着「两个 worker 都跑完了同一条
    job」，那是必须被看见的异常（要么租约太短、要么 handler 卡死过），静默返回 False 会让
    僵尸 worker 把自己的结果写成「什么都没发生」。
    """
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE)
    claim_next_jobs(db_session, worker_id=WORKER, now=T0)

    with pytest.raises(LeaseLostError):
        succeed(db_session, job_id=job.id, worker_id="worker-b", now=T0)
    with pytest.raises(LeaseLostError):
        fail(db_session, job_id=job.id, worker_id="worker-b", now=T0, error="boom")
    fresh = _reload(db_session, job.id)
    assert fresh.status == JobStatus.RUNNING.value
    assert fresh.locked_by == WORKER


def test_a_row_taken_over_behind_our_back_is_not_settleable(db_session: Session) -> None:
    """**行真的易主**时持有者校验必须拦住——上一那条只是换了个 worker_id 字符串，没让库里的
    真值变过，所以它证不到这里。

    踩的坑是 SQLAlchemy 的 identity map：`SELECT ... FOR UPDATE` 命中已在 session 里的行时
    **不会**用新读到的列值覆盖内存对象（要 `populate_existing`）。于是 `_lock_job` 比的是本
    Session 上次自己写的那个值，不是库里的真值——僵尸 worker 会把别人正在跑的行判成自己的
    终态，而且不报错。`renew` 更直接：它原本用 `session.get`，那是**连 SQL 都不发**的纯内存查表。
    """
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE, max_attempts=3)
    claim_next_jobs(db_session, worker_id=WORKER, now=T0)
    _handed_over(db_session, job.id, "worker-b")

    assert renew(db_session, job_id=job.id, worker_id=WORKER, now=T0 + timedelta(minutes=2)) is (
        False
    )
    with pytest.raises(LeaseLostError):
        succeed(db_session, job_id=job.id, worker_id=WORKER, now=T0 + timedelta(minutes=3))
    with pytest.raises(LeaseLostError):
        fail(
            db_session,
            job_id=job.id,
            worker_id=WORKER,
            now=T0 + timedelta(minutes=3),
            error="僵尸的失败不该被记账",
        )

    fresh = _reload(db_session, job.id)
    assert fresh.status == JobStatus.RUNNING.value, "别人在跑的行不能被僵尸判成终态"
    assert fresh.locked_by == "worker-b"
    assert fresh.attempts == 1, "重领那一次归 worker-b，本 Session 不该再动计数"


def test_the_authoritative_read_still_sees_our_own_pending_change(db_session: Session) -> None:
    """与上一条配对：修「读旧副本」不能顺手把正常路径改成永远 LeaseLost。

    `populate_existing` 用库里的值覆盖内存值，而 `claim_next_jobs` 在返回前就 flush 过，
    所以正常路径的自持行读回来仍是自己。若哪天有人把那句 flush 挪到快照之后，这一条会红，
    而只测「易主被拦」的那一条测不到——它会一起变绿。
    """
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE)
    claim_next_jobs(db_session, worker_id=WORKER, now=T0)

    later = T0 + timedelta(seconds=5)
    assert renew(db_session, job_id=job.id, worker_id=WORKER, now=later) is True
    settled = succeed(db_session, job_id=job.id, worker_id=WORKER, now=later)
    assert settled.status is JobStatus.SUCCEEDED
    # locked_at 只能回库读：快照字段证明不了库里写住了
    assert _reload(db_session, job.id).locked_at == later


#: 显式列表而不是 `list(JobStatus)`：`RUNNING` 是唯一可结算的那一态，展开会自动把它带进来，
#: 于是「running 能结算」这条正命题被写成一条自相矛盾的负命题。代价是新终态不会自动进这里，
#: 所以 `REJECTED` 是手工补的——`test_workers_abandon.py` 有它自己的同一组参数化。
@pytest.mark.parametrize(
    "status",
    [
        JobStatus.PENDING,
        JobStatus.SUCCEEDED,
        JobStatus.FAILED,
        JobStatus.CANCELED,
        JobStatus.REJECTED,
    ],
)
def test_settling_a_row_that_is_not_running_is_a_state_error(
    db_session: Session, status: JobStatus
) -> None:
    """终态不可被改写，pending（没领过）也不能直接结算。"""
    job = _job(db_session, status=status, locked_by=WORKER, locked_at=T0)
    with pytest.raises(JobStateError):
        succeed(db_session, job_id=job.id, worker_id=WORKER, now=T0)
    with pytest.raises(JobStateError):
        fail(db_session, job_id=job.id, worker_id=WORKER, now=T0, error="boom")


def test_settling_an_absent_job_is_a_state_error(db_session: Session) -> None:
    with pytest.raises(JobStateError):
        succeed(db_session, job_id=999_999, worker_id=WORKER, now=T0)


def test_fail_below_the_attempt_cap_requeues_with_backoff(db_session: Session) -> None:
    """未到上限：回 pending、写退避后的 run_after、清掉持有者、记 last_error。"""
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE, max_attempts=3)
    claim_next_jobs(db_session, worker_id=WORKER, now=T0)

    again = fail(db_session, job_id=job.id, worker_id=WORKER, now=T0, error="embedding 上游 502")
    assert again.status is JobStatus.PENDING
    assert again.attempts == 1
    # 列一律回库读：`fail` 返回的是 `JobSettlement` 快照，不带这些列
    fresh = _reload(db_session, job.id)
    assert fresh.status == JobStatus.PENDING.value
    assert fresh.run_after == T0 + timedelta(seconds=BACKOFF_BASE_SECONDS)
    assert fresh.locked_by is None
    assert fresh.locked_at is None
    assert fresh.last_error == "embedding 上游 502"
    # started_at 留着：它说的是「第一次开跑的时刻」，不是「现在在跑」
    assert fresh.started_at == T0


def test_the_attempt_cap_boundary_is_a_pair(db_session: Session) -> None:
    """`attempts >= max_attempts` 落终态，`<` 回 pending——比较符写反只测一个方向测不出来。

    `max_attempts=2` 的正解是「跑两次，第二次失败即 FAILED」：
    领第一次 attempts=1（1 < 2 → pending），领第二次 attempts=2（2 >= 2 → failed）。
    写成 `>` 就会多跑一轮，写成 `attempts > max_attempts - 2` 之类就少跑一轮。
    """
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE, max_attempts=2)

    claim_next_jobs(db_session, worker_id=WORKER, now=T0)
    first = fail(db_session, job_id=job.id, worker_id=WORKER, now=T0, error="第一次")
    assert first.status is JobStatus.PENDING, "attempts=1 < max_attempts=2 必须还能重试"
    first_run_after = _reload(db_session, job.id).run_after

    claim_next_jobs(db_session, worker_id=WORKER, now=T0 + timedelta(minutes=1))
    second = fail(
        db_session, job_id=job.id, worker_id=WORKER, now=T0 + timedelta(minutes=1), error="第二次"
    )
    assert second.status is JobStatus.FAILED, "attempts=2 >= max_attempts=2 必须落终态"
    assert second.attempts == 2
    fresh = _reload(db_session, job.id)
    assert fresh.run_after == first_run_after, "落终态不该再改 run_after，它是上次退避的历史值"
    assert fresh.finished_at == T0 + timedelta(minutes=1)
    assert fresh.last_error == "第二次"


def test_a_crash_loop_still_terminates(db_session: Session) -> None:
    """「崩溃重领也消耗重试预算」这条决定的直接结论：handler 从不返回、进程反复崩的 job 会到终态。

    模拟方式是领完不结算，交给 `reclaim_stale` 回收；三轮之后落 FAILED。若把 attempts 的
    自增挪到失败时，这个循环永远跑不完。
    """
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE, max_attempts=2)
    lease = timedelta(seconds=CLAIM_TIMEOUT_SECONDS)

    for round_index in range(2):
        at = T0 + round_index * (lease + timedelta(minutes=1))
        claim_next_jobs(db_session, worker_id=f"worker-{round_index}", now=at)
        reclaimed = reclaim_stale(db_session, now=at + lease + timedelta(seconds=1))
        if round_index == 0:
            assert reclaimed.requeued == (job.id,)
            assert _reload(db_session, job.id).status == JobStatus.PENDING.value
        else:
            assert reclaimed.exhausted == (job.id,)
            assert _reload(db_session, job.id).status == JobStatus.FAILED.value
    assert _reload(db_session, job.id).attempts == 2


def test_the_error_text_is_capped_at_the_column_width(db_session: Session) -> None:
    """`last_error` 是 `String(1024)`：一条超长 traceback 既不能撑爆 INSERT（MySQL 1406），
    也不能被静默截成没有尾巴的空话——要留截断痕迹。"""
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE)
    claim_next_jobs(db_session, worker_id=WORKER, now=T0)
    huge = "上游炸了：" + "x" * 5000

    fail(db_session, job_id=job.id, worker_id=WORKER, now=T0, error=huge)
    stored = _reload(db_session, job.id).last_error or ""
    assert len(stored) <= 1024
    assert stored.startswith("上游炸了：")
    assert "截断" in stored


def test_last_error_survives_a_later_success(db_session: Session) -> None:
    """成功不清 `last_error`：对一个最终成功的重试任务，它是「曾经错在哪」的唯一线索。

    钉住这个选择是为了让它**可见**——有人觉得「成功就该干净」顺手清掉，排查重试抖动时
    就只剩一个 attempts 数字。
    """
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE)
    claim_next_jobs(db_session, worker_id=WORKER, now=T0)
    fail(db_session, job_id=job.id, worker_id=WORKER, now=T0, error="第一次错了")
    claim_next_jobs(db_session, worker_id=WORKER, now=T0 + timedelta(minutes=1))
    done = succeed(db_session, job_id=job.id, worker_id=WORKER, now=T0 + timedelta(minutes=1))

    assert done.status is JobStatus.SUCCEEDED
    assert _reload(db_session, job.id).last_error == "第一次错了"


def test_settlement_leaves_the_lease_columns_as_forensics_on_a_terminal_row(
    db_session: Session,
) -> None:
    """终态上 `locked_by` 不清空（谁做成的），但回到 pending 时必须清（见上面那条 requeue 用例）。

    两者不矛盾：claim/reclaim 的谓词只看 pending/running，留着不会让终态行被误领。
    """
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE)
    claim_next_jobs(db_session, worker_id=WORKER, now=T0)
    done = succeed(db_session, job_id=job.id, worker_id=WORKER, now=T0)

    assert done.status is JobStatus.SUCCEEDED
    assert _reload(db_session, job.id).locked_by == WORKER
    assert claim_next_jobs(db_session, worker_id="worker-b", now=T0 + timedelta(hours=1)) == ()
    assert reclaim_stale(db_session, now=T0 + timedelta(days=30)).requeued == ()


# ---------------------------------------------------------------------------
# 6. 退避纯函数
# ---------------------------------------------------------------------------


def test_backoff_constants_are_the_documented_ones() -> None:
    """三个常量是运维口径，改动要抬这里——不是随手调数值的地方。"""
    assert (BACKOFF_BASE_SECONDS, BACKOFF_FACTOR, BACKOFF_CAP_SECONDS) == (5, 2, 3600)


def test_backoff_is_monotonic_and_saturates() -> None:
    prev = T0
    for attempts in range(1, 60):
        nxt = next_run_after(T0, attempts)
        assert nxt >= T0
        assert nxt >= prev, f"attempts={attempts} 的退避比上一次短，序列必须单调不减"
        assert (nxt - T0).total_seconds() <= BACKOFF_CAP_SECONDS
        prev = nxt
    assert (prev - T0).total_seconds() == BACKOFF_CAP_SECONDS


def test_backoff_first_step_is_the_base_and_the_step_doubles() -> None:
    assert next_run_after(T0, 1) == T0 + timedelta(seconds=BACKOFF_BASE_SECONDS)
    assert next_run_after(T0, 2) == T0 + timedelta(seconds=BACKOFF_BASE_SECONDS * BACKOFF_FACTOR)
    assert next_run_after(T0, 3) == T0 + timedelta(seconds=BACKOFF_BASE_SECONDS * BACKOFF_FACTOR**2)


def test_backoff_does_not_overflow_on_absurd_attempts() -> None:
    """attempts 来自库里的一行，可能是脏数据。`2 ** 10**9` 不会报错，但会把 CPU 吃掉。

    所以指数超过饱和点要提前退到 cap，而不是先算完再 min。这条用例同时钉「结果对」与
    「算得快」（快由 pytest-timeout 之外的隐式约束保证：它必须与相邻 attempts 同值）。
    """
    huge = next_run_after(T0, 10**9)
    assert huge == T0 + timedelta(seconds=BACKOFF_CAP_SECONDS)
    assert huge == next_run_after(T0, BACKOFF_CAP_SECONDS * 10)


@pytest.mark.parametrize("attempts", [0, -1, -(10**9)])
def test_backoff_clamps_nonpositive_attempts(attempts: int) -> None:
    """attempts <= 0 只可能是脏数据或「还没跑过就失败」的调用错误，退到最短一档而不是负数时长。"""
    assert next_run_after(T0, attempts) == T0 + timedelta(seconds=BACKOFF_BASE_SECONDS)


def test_backoff_returns_a_new_value_and_does_not_move_the_input() -> None:
    """纯函数：入参时刻原样不动，返回的是一个新值。

    `datetime` 本身不可变，所以这条防的不是「改到对象内部」，而是有人把实现写成
    `now = now + ...` 之外再顺手把结果与入参搞成同一个对象（返回 `now` 本身在
    `delay == 0` 的分支里是可能的）——那样调用方之后再拿同一个 `now` 算别的就会串味。
    """
    moment = datetime(2026, 5, 1, 12, 0, 0)
    got = next_run_after(moment, 3)
    assert got is not moment
    # attempts=3 → 第 3 档 = base * factor**2（指数是 attempts-1，见 backoff 模块 docstring）
    assert got == moment + timedelta(seconds=BACKOFF_BASE_SECONDS * BACKOFF_FACTOR**2)
    assert got > moment


def test_backoff_rejects_a_negative_budget() -> None:
    """负的 base/cap 在算之前就拒，而不是算出一个**过去的** `run_after`。

    那是把退避静默反转成「越失败催得越紧」：`now + (-3600)` 永远满足 `run_after <= now`，
    一条持续失败的 job 会变成每轮轮询都被领一次，而配置项的名字看着完全正常。
    运维把 `BACKOFF_CAP_SECONDS` 抄成负数是可想象的输入错误，所以挡在构造期。
    """
    with pytest.raises(ValueError, match="不能为负"):
        next_run_after(T0, 1, base_seconds=-1)
    with pytest.raises(ValueError, match="不能为负"):
        next_run_after(T0, 2, cap_seconds=-5)


# ---------------------------------------------------------------------------
# 7. 超时回收
# ---------------------------------------------------------------------------


def test_a_running_job_past_the_lease_is_requeued_without_burning_an_extra_attempt(
    db_session: Session,
) -> None:
    """回收按 `fail` 的语义走，但**不再 +1**：领取时已经记过一次了。

    再加一次会让「进程被 OOM 杀掉」比「handler 正常抛异常」多消耗一倍预算，
    两种失败在 attempts 上不该有区别。
    """
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE)
    claim_next_jobs(db_session, worker_id=WORKER, now=T0)
    at = T0 + timedelta(seconds=CLAIM_TIMEOUT_SECONDS, microseconds=1)

    result = reclaim_stale(db_session, now=at)
    assert result.requeued == (job.id,)
    assert result.exhausted == ()
    fresh = _reload(db_session, job.id)
    assert fresh.status == JobStatus.PENDING.value
    assert fresh.attempts == 1
    assert fresh.run_after == at + timedelta(seconds=BACKOFF_BASE_SECONDS)
    assert fresh.locked_by is None
    assert "租约" in (fresh.last_error or "")


def test_a_running_job_inside_the_lease_is_left_alone(db_session: Session) -> None:
    """租约未到不得回收；顺带确认它也不会被别的 worker 领走（第 3 组那条谓词的连带结果）。"""
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE)
    claim_next_jobs(db_session, worker_id=WORKER, now=T0)
    inside = T0 + timedelta(seconds=CLAIM_TIMEOUT_SECONDS - 1)

    assert reclaim_stale(db_session, now=inside).requeued == ()
    fresh = _reload(db_session, job.id)
    assert fresh.status == JobStatus.RUNNING.value
    assert fresh.locked_by == WORKER
    assert claim_next_jobs(db_session, worker_id="worker-b", now=inside) == ()
    assert _reload(db_session, job.id).locked_by == WORKER


def test_the_lease_boundary_is_a_pair(db_session: Session) -> None:
    """过期判据是「严格早于 `now - CLAIM_TIMEOUT`」：压线不回收，观测时刻再晚 1 微秒就回收。

    与 `run_after` 那条同族（那条是 `<=`，这条是 `<`）：边界比较符写反的后果是租期凭空差
    一格，而两侧都能跑通冒烟，所以只有把同一时刻的正反两面都写进用例才拦得住。
    """
    edge = _job(db_session, status=JobStatus.RUNNING, locked_by="worker-edge", locked_at=T0)
    stale = _job(
        db_session,
        status=JobStatus.RUNNING,
        locked_by=WORKER,
        locked_at=T0 - timedelta(microseconds=1),
    )
    now = T0 + timedelta(seconds=CLAIM_TIMEOUT_SECONDS)

    result = reclaim_stale(db_session, now=now)
    assert result.requeued == (stale.id,)
    assert _reload(db_session, edge.id).status == JobStatus.RUNNING.value

    later = reclaim_stale(db_session, now=now + timedelta(microseconds=1))
    assert later.requeued == (edge.id,)


def test_a_running_row_with_a_null_lease_is_reclaimed(db_session: Session) -> None:
    """`locked_at IS NULL` 的 running 行必须能回收，否则它就永远卡住。

    这是第 3 组那个三值逻辑坑的另一处变体：`NULL < cutoff` 求值为 UNKNOWN，只写
    `locked_at < cutoff` 会让「手工置过 RUNNING」或「迁移前的历史行」成为队列里的僵尸。
    正常 claim 不会产出这种形状（`locked_at` 与 status 同一条 UPDATE 写），所以它只可能
    来自库外写入——正因此，回收它是唯一能自愈的路径。
    """
    job = _job(db_session, status=JobStatus.RUNNING, locked_by=WORKER, locked_at=None)

    result = reclaim_stale(db_session, now=T0)
    assert result.requeued == (job.id,)
    assert _reload(db_session, job.id).status == JobStatus.PENDING.value


@pytest.mark.parametrize(
    "status",
    [
        JobStatus.PENDING,
        JobStatus.SUCCEEDED,
        JobStatus.FAILED,
        JobStatus.CANCELED,
        JobStatus.REJECTED,
    ],
)
def test_terminal_and_pending_rows_are_never_reclaimed(
    db_session: Session, status: JobStatus
) -> None:
    """回收只动 running。给终态行一个远古的 locked_at 也不许复活它。"""
    job = _job(
        db_session,
        status=status,
        locked_by=WORKER,
        locked_at=T0 - timedelta(days=10),
        finished_at=T0 - timedelta(days=10),
    )

    result = reclaim_stale(db_session, now=T0)
    assert (result.requeued, result.exhausted) == ((), ())
    fresh = _reload(db_session, job.id)
    assert fresh.status == status.value
    assert fresh.run_after is None


def test_reclaim_takes_the_exhausted_branch_at_the_cap(db_session: Session) -> None:
    """预算已用尽的过期任务直接落 FAILED 并写 finished_at，不再回 pending 转圈。"""
    job = _job(
        db_session,
        status=JobStatus.RUNNING,
        attempts=2,
        max_attempts=2,
        locked_by=WORKER,
        locked_at=T0,
    )
    at = T0 + timedelta(seconds=CLAIM_TIMEOUT_SECONDS, microseconds=1)

    result = reclaim_stale(db_session, now=at)
    assert result.exhausted == (job.id,)
    fresh = _reload(db_session, job.id)
    assert fresh.status == JobStatus.FAILED.value
    assert fresh.finished_at == at
    assert fresh.run_after is None


def test_reclaim_judges_the_branch_from_the_stored_attempts(db_session: Session) -> None:
    """回收的「判死还是退回」也要按库里的 attempts 算——否则过期任务会永远退不回终态。

    形状与本 Session 认领过的那行相同：谓词在 SQL 里求值，所以**选不选得中**不受内存影响；
    受影响的是选中之后那一句 `attempts >= max_attempts`。别的 worker 把预算烧光了而本
    Session 的副本还停在 1，回收就会一直「退回 pending」，一条该判死的任务在队列里无限转圈。
    """
    job = _job(
        db_session,
        status=JobStatus.RUNNING,
        attempts=1,
        max_attempts=3,
        locked_by=WORKER,
        locked_at=T0,
    )
    db_session.execute(text("UPDATE ingest_job SET attempts = 3 WHERE id = :i"), {"i": job.id})
    at = T0 + timedelta(seconds=CLAIM_TIMEOUT_SECONDS, microseconds=1)

    result = reclaim_stale(db_session, now=at)
    assert result.exhausted == (job.id,), "库里预算已用尽，不能按内存里的 1 退回 pending"
    assert _reload(db_session, job.id).status == JobStatus.FAILED.value


def test_reclaim_reports_both_lists_in_ascending_order(db_session: Session) -> None:
    """`ReclaimResult` 的两个字段都是升序 tuple：确定性靠纯返回元组，不靠 set 遍历序。"""
    ids: list[int] = []
    for index in range(4):
        ids.append(
            _job(
                db_session,
                status=JobStatus.RUNNING,
                attempts=index + 1,
                max_attempts=index + 1,
                locked_by=WORKER,
                locked_at=T0 - timedelta(days=1),
            ).id
        )
    fresh = _job(
        db_session, status=JobStatus.RUNNING, locked_by=WORKER, locked_at=T0 - timedelta(days=1)
    )

    result = reclaim_stale(db_session, now=T0)
    assert result.requeued == tuple(sorted([fresh.id]))
    assert result.exhausted == tuple(sorted(ids))


def test_reclaim_respects_limit(db_session: Session) -> None:
    for _ in range(3):
        _job(
            db_session, status=JobStatus.RUNNING, locked_by=WORKER, locked_at=T0 - timedelta(days=1)
        )

    result = reclaim_stale(db_session, now=T0, limit=2)
    assert len(result.requeued) == 2
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(IngestJob)
            .where(IngestJob.status == JobStatus.RUNNING.value)
        )
        == 1
    )


def test_reclaim_result_total_is_the_sum_of_both_lists() -> None:
    """`total` 是两个列表之和，不是第三个独立计数。

    分开记（`requeued` / `exhausted`）是刻意的：前者还在队里、只是慢下来，后者已经判死要人查。
    这条只钉「求和」这一个算术，避免哪天有人把 `total` 改成「扫到的行数」而在两处之间漂移。
    """
    result = ReclaimResult(requeued=(1, 4), exhausted=(2, 3, 5))
    assert result.total == 5
    assert (result.requeued, result.exhausted) == ((1, 4), (2, 3, 5))
    assert ReclaimResult(requeued=(), exhausted=()).total == 0


# ---------------------------------------------------------------------------
# 8. 单步执行器
# ---------------------------------------------------------------------------


def test_run_once_claims_runs_and_settles(db_session: Session) -> None:
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE)
    recorder = _Recorder()

    results = run_once(db_session, worker_id=WORKER, now=T0, handlers={JobKind.PARSE: recorder})

    assert [r.job_id for r in results] == [job.id]
    assert [r.succeeded for r in results] == [True]
    assert [r.settled_as for r in results] == [JobStatus.SUCCEEDED]
    assert recorder.seen[0].job_id == job.id
    assert recorder.seen[0].kind is JobKind.PARSE
    assert _reload(db_session, job.id).status == JobStatus.SUCCEEDED.value


def test_run_once_returns_nothing_on_an_empty_queue(db_session: Session) -> None:
    assert (
        run_once(db_session, worker_id=WORKER, now=T0, handlers={JobKind.PARSE: _Recorder()}) == ()
    )


def test_run_once_does_not_touch_jobs_of_kinds_it_does_not_handle(db_session: Session) -> None:
    """只跑注册过的 kind：混池部署里两个 worker 不能互相烧对方的重试预算。"""
    other = enqueue(db_session, tenant_id=1, kind=JobKind.EMBED)

    assert (
        run_once(db_session, worker_id=WORKER, now=T0, handlers={JobKind.PARSE: _Recorder()}) == ()
    )
    fresh = _reload(db_session, other.id)
    assert fresh.status == JobStatus.PENDING.value
    assert fresh.attempts == 0


def test_unhandled_kinds_exposes_the_coverage_gap() -> None:
    """没注册 handler 的 kind 得能被点名，否则「任务永远 pending」是无声的。"""
    assert unhandled_kinds({}) == tuple(sorted(JobKind, key=lambda k: k.value))
    assert unhandled_kinds({JobKind.PARSE: _Recorder()}) == tuple(
        sorted((k for k in JobKind if k is not JobKind.PARSE), key=lambda k: k.value)
    )
    assert unhandled_kinds({k: _Recorder() for k in JobKind}) == ()


def test_a_handler_exception_backs_off_instead_of_raising(db_session: Session) -> None:
    """handler 抛异常 → 走 `fail` 的退避语义，异常对象交给调用方记日志，run_once 本身不外抛。

    常驻循环如果第一条坏任务就掀桌，整个队列就停在那里了。
    """
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE, max_attempts=3)

    def boom(_session: Session, _claimed: ClaimedJob) -> None:
        raise RuntimeError("上游 502")

    results = run_once(db_session, worker_id=WORKER, now=T0, handlers={JobKind.PARSE: boom})

    assert len(results) == 1
    assert results[0].succeeded is False
    assert results[0].settled_as is JobStatus.PENDING
    assert isinstance(results[0].error, RuntimeError)
    fresh = _reload(db_session, job.id)
    assert fresh.status == JobStatus.PENDING.value
    assert fresh.run_after == T0 + timedelta(seconds=BACKOFF_BASE_SECONDS)
    assert "RuntimeError" in (fresh.last_error or "")


def test_the_last_attempt_failure_settles_as_terminal(db_session: Session) -> None:
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE, max_attempts=1)

    def boom(_session: Session, _claimed: ClaimedJob) -> None:
        raise RuntimeError("最后一次")

    results = run_once(db_session, worker_id=WORKER, now=T0, handlers={JobKind.PARSE: boom})
    assert results[0].settled_as is JobStatus.FAILED
    assert _reload(db_session, job.id).status == JobStatus.FAILED.value


def test_a_base_exception_is_not_a_task_failure(db_session: Session) -> None:
    """KeyboardInterrupt / SystemExit 要外抛：那是「进程要退出」，不是「这条任务失败了」。

    把它吞进退避会让 worker 关不掉（信号被吃在一次 sleep 之前），而 job 留在 running 里
    等租约超时回收——那才是正确的处置路径。
    """
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE)

    def interrupt(_session: Session, _claimed: ClaimedJob) -> None:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_once(db_session, worker_id=WORKER, now=T0, handlers={JobKind.PARSE: interrupt})

    assert _reload(db_session, job.id).status == JobStatus.RUNNING.value
    assert _reload(db_session, job.id).attempts == 1


def test_the_step_is_durable_so_a_later_rollback_cannot_undo_it(db_session: Session) -> None:
    """`run_once` 返回后这一步已经落住，调用方随后的 rollback 抹不掉账目。

    取代原来的 `test_run_once_flushes_but_does_not_commit`：那条钉的是「run_once 不提交」，
    而不提交正是这一层最贵的一处静默。事务边界从此**只属于单步驱动器**：`runner.py` 里两个
    提交点（领取之后、每条 job 结算之后），原语层（claim / settle / queue）照旧只 flush。
    """
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE)

    results = run_once(db_session, worker_id=WORKER, now=T0, handlers={JobKind.PARSE: _Recorder()})
    assert results[0].succeeded

    db_session.rollback()
    row = _reload(db_session, job.id)
    assert row.status == JobStatus.SUCCEEDED.value
    assert row.attempts == 1
    assert row.finished_at == T0


def test_a_crashed_step_leaves_a_reclaimable_lease_behind(db_session: Session) -> None:
    """进程被打断之后，那行必须停在**已提交的** running 上等回收，而不是悄悄回到 pending。

    模块 docstring 第 2 条与 `settle.py` 都写着这条处置（「让 job 留在 running、由
    `reclaim_stale` 在租约到期后捞回来」），而领取与结算同处一个未提交事务时它是**假的**：
    进程一崩，连接被服务端回滚，`running` / `locked_by` / `attempts` 一起消失，那一行回到
    pending 且计数归零——于是「每次把进程搞崩的 handler」永远重跑，`max_attempts` 永远碰不到，
    而 `claim.py` 把自增挂在领取上那条理由（正是为了拦住这种 handler）也就一并失效。
    2026-12-08 实测：改之前这条是 pending / attempts=0 / locked_by=None。
    """
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE)

    def interrupt(_session: Session, _claimed: ClaimedJob) -> None:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_once(db_session, worker_id=WORKER, now=T0, handlers={JobKind.PARSE: interrupt})
    db_session.rollback()  # 调用方在进程被信号打断后能做的就只有这个

    row = _reload(db_session, job.id)
    assert row.status == JobStatus.RUNNING.value
    assert row.attempts == 1
    assert row.locked_by == WORKER
    assert row.locked_at == T0

    # 回收器因此真能把它捞回来（租约未到之前不能，到了必须能）
    assert reclaim_stale(db_session, now=T0).total == 0
    past = T0 + timedelta(seconds=CLAIM_TIMEOUT_SECONDS, microseconds=1)
    assert reclaim_stale(db_session, now=past).requeued == (job.id,)


def test_a_handler_that_breaks_the_flush_still_gets_settled(db_session: Session) -> None:
    """handler 撞唯一索引之后，结算必须照样跑得下去，而不是把整批掀掉。

    这是 `fail()` 之前少一道存盘/回滚的直接后果：失败的 flush 会把 Session 置成
    「必须 rollback」的状态，于是 `fail` 的 UPDATE 抛 `PendingRollbackError` 而不是
    `IntegrityError`，异常从 `run_once` 外掀——这一批里已经跑完的那些 job 的结算跟着作废，
    报错文本还是「pending rollback」这种看不出是谁弄坏的话。
    2026-12-08 实测：改之前这条抛 `PendingRollbackError`。
    """
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE)
    seen: list[BaseException] = []

    def break_the_flush(session: Session, _claimed: ClaimedJob) -> None:
        try:
            session.add(Tenant(name="甲", slug="dup-slug"))
            session.flush()
            session.add(Tenant(name="乙", slug="dup-slug"))
            session.flush()  # IntegrityError：slug 上是 UNIQUE
        except IntegrityError as exc:  # 抓住只是为了留下原始异常，随后原样交回 run_once
            seen.append(exc)
            raise

    results = run_once(
        db_session, worker_id=WORKER, now=T0, handlers={JobKind.PARSE: break_the_flush}
    )

    assert len(seen) == 1 and isinstance(seen[0], IntegrityError)
    assert len(results) == 1
    assert not results[0].succeeded
    assert results[0].error is seen[0]
    row = _reload(db_session, job.id)
    assert row.status == JobStatus.PENDING.value
    assert "IntegrityError" in (row.last_error or "")
    assert row.attempts == 1
    assert row.run_after == T0 + timedelta(seconds=BACKOFF_BASE_SECONDS)


def test_a_failed_handler_leaves_no_partial_business_write(db_session: Session) -> None:
    """handler 没跑完，它的业务写入一条都不该落住——结算照常退避。

    「跑失败了却把半个 handler 的写入提交掉，然后重跑一遍」是把幂等责任推给每一个 handler，
    而这一层的重跑是**常态路径**（`attempts` / `max_attempts` 就在为此服务）。所以口径是：
    handler 的写入只有在 handler 返回之后才随结算一起提交；「抛异常」与「进程崩溃」两种形状
    因此得到同一种结果（都不留业务写入），不再有今天这种「崩溃全丢、抛异常全留」的不一致。
    """
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE)
    marker = "handler-partial-write"

    def half_done(session: Session, _claimed: ClaimedJob) -> None:
        session.add(Tenant(name="半成品", slug=marker))
        session.flush()  # 落库了，但 handler 还没返回
        raise RuntimeError("第二步炸了")

    results = run_once(db_session, worker_id=WORKER, now=T0, handlers={JobKind.PARSE: half_done})

    assert not results[0].succeeded
    assert results[0].settled_as == JobStatus.PENDING
    assert _slug_count(db_session, marker) == 0
    assert _reload(db_session, job.id).attempts == 1


def test_a_successful_handler_is_committed_together_with_the_settlement(
    db_session: Session,
) -> None:
    """配对用例：handler 返回之后，它的写入与结算落在同一个事务里，一起可见。

    只钉「失败丢弃」会把这条也一起改掉——那等于把 `JobHandler` 协议里
    「handler 用同一个 Session 写业务表，跑成功才记账」那句承诺废掉。
    """
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE)
    marker = "handler-committed-write"

    def write_business_row(session: Session, _claimed: ClaimedJob) -> None:
        session.add(Tenant(name="写成功", slug=marker))

    results = run_once(
        db_session, worker_id=WORKER, now=T0, handlers={JobKind.PARSE: write_business_row}
    )

    assert results[0].succeeded
    assert _slug_count(db_session, marker) == 1
    row = _reload(db_session, job.id)
    assert row.status == JobStatus.SUCCEEDED.value
    assert row.finished_at == T0


def test_run_once_passes_the_row_snapshot_to_the_handler(db_session: Session) -> None:
    """handler 拿到的是 frozen DTO 的快照，改不动 job 行本身。"""
    tenant_id, document_id, version_id = _target(db_session)
    enqueue(
        db_session,
        tenant_id=tenant_id,
        kind=JobKind.CHUNK,
        document_id=document_id,
        version_id=version_id,
        payload={"config_digest": "a" * 64},
    )
    recorder = _Recorder()
    run_once(db_session, worker_id=WORKER, now=T0, handlers={JobKind.CHUNK: recorder})

    snapshot = recorder.seen[0]
    assert snapshot.tenant_id == tenant_id
    assert (snapshot.document_id, snapshot.version_id) == (document_id, version_id)
    assert dict(snapshot.payload) == {"config_digest": "a" * 64}
    assert snapshot.worker_id == WORKER
    assert snapshot.claimed_at == T0
    assert snapshot.started_at == T0
    assert snapshot.max_attempts == DEFAULT_MAX_ATTEMPTS
    with pytest.raises((TypeError, AttributeError)):
        snapshot.job_id = 7  # type: ignore[misc]
    with pytest.raises(TypeError):
        snapshot.payload["injected"] = True


def test_run_once_hands_the_same_session_to_the_handler(db_session: Session) -> None:
    """同一个 Session 传进去，handler 才能把业务写入与 job 结算放进一个事务。

    第二个断言比 `is` 更实：handler 用这个 Session 能读到 claim 刚写的那一行的 RUNNING 状态，
    说明它拿到的是同一个 unit of work，而不是一个看不见未提交写入的新会话。换成独立会话时
    `run_once` 仍然能跑通冒烟，但「跑成功才记账」的原子性就没了。
    """
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE)
    seen: list[Session] = []

    def handler(session: Session, claimed: ClaimedJob) -> None:
        seen.append(session)
        row = session.get(IngestJob, claimed.job_id)
        assert row is not None
        assert row.status == JobStatus.RUNNING.value

    run_once(db_session, worker_id=WORKER, now=T0, handlers={JobKind.PARSE: handler})
    assert seen == [db_session]
    assert _reload(db_session, job.id).status == JobStatus.SUCCEEDED.value


def test_run_once_processes_up_to_the_limit(db_session: Session) -> None:
    for _ in range(4):
        enqueue(db_session, tenant_id=1, kind=JobKind.PARSE)

    results = run_once(
        db_session, worker_id=WORKER, now=T0, handlers={JobKind.PARSE: _Recorder()}, limit=3
    )
    assert len(results) == 3
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(IngestJob)
            .where(IngestJob.status == JobStatus.PENDING.value)
        )
        == 1
    )


def test_run_once_survives_a_registry_that_changed_under_it(db_session: Session) -> None:
    """领取后才发觉没有 handler：按失败结算并写清原因，不让 KeyError 掀掉这一步。

    炸掉进程会让这一行停在 running，等满整个租期（900 秒）才被回收，比退避慢 180 倍，
    而且 `last_error` 是空的——排查时看不出任务为什么一直没动。
    """
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE)

    results = run_once(
        db_session, worker_id=WORKER, now=T0, handlers=_RegistryThatChangesItsMind(), limit=1
    )

    assert len(results) == 1
    assert results[0].job_id == job.id
    assert not results[0].succeeded
    assert results[0].settled_as == JobStatus.PENDING
    assert isinstance(results[0].error, LookupError)

    row = _reload(db_session, job.id)
    assert row.status == JobStatus.PENDING.value
    assert "handler" in row.last_error
    # 记账没丢：attempts 仍然只在领取时 +1 一次
    assert row.attempts == 1
    assert row.run_after == T0 + timedelta(seconds=BACKOFF_BASE_SECONDS)


# ---------------------------------------------------------------------------
# 9. 层边界
# ---------------------------------------------------------------------------


def test_the_worker_layer_never_imports_settings() -> None:
    """不 import `Settings`：`CLAIM_TIMEOUT_SECONDS` 取模型常量，退避是本模块常量，
    `worker_id` 与 `now` 由调用方传入。

    这与「`config_digest` 由调用方显式传入、写路径不 `from_settings`」是同一条边界。
    用 AST 查 import 语句而不是查 `sys.modules`——别的测试早就把 `kb.core.config` 拉进来了，
    按模块表判定会恒真。
    """
    root = Path(workers_pkg.__file__).resolve().parent
    offenders: list[str] = []
    for path in sorted(root.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                if "core.config" in node.module or node.module.endswith("config"):
                    offenders.append(f"{path.name}:{node.lineno} from {node.module}")
                if any(alias.name == "Settings" for alias in node.names):
                    offenders.append(f"{path.name}:{node.lineno} Settings")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if "kb.core.config" in alias.name:
                        offenders.append(f"{path.name}:{node.lineno} import {alias.name}")
    assert offenders == []


#: 每个文件允许的「提交 / 回滚」**调用**数。改这张表就是重新裁决事务边界，要人的判断，
#: 不该由一次顺手改动代劳，所以它写成字面量而不是从别处推导。
_TRANSACTION_QUOTA: dict[str, tuple[int, int]] = {
    # 领取一处 + 结算一处；回滚只在 handler 失败分支
    "runner.py": (2, 1),
    # 续租必须落库才有效；回滚为零（with 关闭时未提交的部分已经回滚掉了）
    "heartbeat.py": (1, 0),
    # 回收那一步（`reclaim_stale` 只 flush）；回滚在三支（两轮级失败 + 一空手）共用的
    # `_end_round_transaction` 里——**一个调用点，所以配额仍是 1**。空手那一支不是可选的：
    # 领取那句 `FOR UPDATE` 开的事务若带着睡，InnoDB 的 supremum 锁会挡死 `ingest_job` 的 INSERT。
    "loop.py": (1, 1),
}


def _transaction_calls(source: str) -> tuple[int, int]:
    """按 AST 数真调用，**不数文本**。

    本层的 docstring 有成段的口径叙述，其中就有「整层只有那一个 `session.rollback()` 调用点」
    这种句子；按子串计数会把解释本身算成一处违规（上一版就是这么写着的，靠运气才没红）。
    只看属性名而不看接收者：这一层的 Session 变量一律叫 `session`，真要出现第二个持有者，
    「多了一处提交」这件事本身就该被数到。
    """
    commits = rollbacks = 0
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr == "commit":
            commits += 1
        elif node.func.attr == "rollback":
            rollbacks += 1
    return commits, rollbacks


def test_only_the_step_driver_opens_a_transaction() -> None:
    """提交点只允许出现在 `runner.py`（两处）、`heartbeat.py`（一处）与 `loop.py`（一处）。

    分工是「原语只 flush，单步驱动器管事务」：`claim_next_jobs` / `succeed` / `fail` /
    `reclaim_stale` / `enqueue` 要能被调用方拼进自己的 unit of work（`enqueue` 尤其必须——
    它通常与「落 version 行」「记审计」同事务），一旦它们在内部提交，调用方的原子性就被
    悄悄废掉，而这不会有任何报错。
    钉**数量**而不是只钉位置：今天往 runner 里再加一处提交（例如「结算前先提交」）就会红，
    那正是需要重新裁决边界的时候，不该由一次顺手改动代劳。
    `session.rollback()` 也只在 runner 的失败分支成立，且前提是领取已经提交——原样搬到
    原语层就会把调用方的工作一起回滚掉，所以那一侧继续全禁。

    `heartbeat.py` 的那一处是**已裁决的例外**（见 `workers/__init__.py` 决定 3）：心跳不提交
    就等于没续租，而它跑在另一条连接上，因此调用方 unit of work 的边界一条都没被触及。
    配额给死是一处而不是「允许若干」——第二处提交（例如「顺手提交业务写入」）就是越界。
    回滚继续为零：`with self._factory() as session` 关闭时已经回滚了未提交的部分，
    显式回滚只会掩盖「这一拍到底写没写进去」。

    `loop.py` 的一进一退同样已裁决，且都只在「一条 job 的原子单位」之外：提交归给回收那一步
    （`reclaim_stale` 是全局维护动作，原语只 flush，不提交就等于「回收要等下一条任务的结算
    才生效」，而队里可能根本没有下一条）；回滚归给**三支共用**的 `_end_round_transaction`
    （两支轮级失败 + 一支空手；一次失败的 flush 会把 Session 标成待回滚，不回滚则下一轮每条语句
    都抛 `PendingRollbackError`，而空手那一支要丢的是领取那句加锁读开出来的事务——它被带进睡眠
    就是拿 supremum 上的锁挡受理端点的 INSERT，`tests/test_worker_idle_lock_mysql.py`）。
    **三支共用一个调用点，所以配额仍是 1**：抬到 2 等于允许有人再加一处「顺手提交前先回滚」，
    那才是重新裁决边界。**领取与结算仍然一处都不许在 loop.py 里提交**——那是 runner 的边界，
    挪上来就等于把 job 的原子单位拆成两半。
    """
    root = Path(workers_pkg.__file__).resolve().parent
    present: set[str] = set()
    for path in sorted(root.glob("*.py")):
        present.add(path.name)
        quota = _TRANSACTION_QUOTA.get(path.name, (0, 0))
        actual = _transaction_calls(path.read_text(encoding="utf-8"))
        assert actual == quota, f"{path.name} 的事务调用是 {actual}，配额是 {quota}"
    # 配额表里的文件被改名或删掉时，那条配额会静默失效（(0, 0) 的默认值顶上去），
    # 于是「loop 有一处提交」这条裁决不再被任何断言守着。显式核对表本身还在覆盖真实文件。
    stale = set(_TRANSACTION_QUOTA) - present
    assert not stale, f"配额表里有不存在的文件：{stale}"


def test_the_claim_lease_constant_comes_from_the_model() -> None:
    """租期只在 `db/models/job.py` 定义一次；这一层再写一个 900 就是两处口径。"""
    from kb.workers import claim as claim_module

    assert claim_module.CLAIM_TIMEOUT_SECONDS is CLAIM_TIMEOUT_SECONDS


def test_the_queue_shape_survives_a_raw_round_trip(db_session: Session) -> None:
    """列口径自检：`run_after` 落库后仍是微秒精度的裸 UTC 值，退避的 1 微秒边界才成立。

    这条看着琐碎，但它是上面几条边界用例的前提——如果列只有秒精度，
    「晚 1 微秒不能领」与「租期边界」两组断言在真库上会塌成同一格。
    """
    at = T0 + timedelta(microseconds=123456)
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE, run_after=at)
    assert _reload(db_session, job.id).run_after == at
    raw = db_session.execute(
        text("SELECT run_after FROM ingest_job WHERE id = :i"), {"i": job.id}
    ).scalar_one()
    assert str(raw) in {at.strftime("%Y-%m-%d %H:%M:%S.%f"), at.isoformat(sep=" ")}
