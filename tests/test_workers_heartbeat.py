"""心跳续租：独立连接、自己提交、与 handler 并行跑（`workers/heartbeat.py`）。

要修的形态是这一个：`renew` 用的是 worker 自己的 Session，而 `run_once` 把「handler 的写入 +
结算」圈在一个事务里、跑完才提交——于是 handler 中途写的 `locked_at` 在 job 结束前对**别的连接
根本不可见**，回收器照旧按领取那一刻判过期。心跳唯一有用的形状是「另一条连接 + 自己提交」，
再加一条能与卡死的 handler 并行的线程（handler 卡住时它自己不可能再调用任何东西）。

**本文件能证到哪一步，以及为什么自带一个文件库 fixture**（2026-12-08 实测，不是推断）：

- 文件库 + 默认 `QueuePool`：同进程里两个 Session 拿到的是**两条不同的物理连接**（比对
  `session.connection()` 的 identity，实测不等）。所以「独立连接 + 提交即可见」这一维在
  SQLite 上**能**证，不必等真库。
- 换到 `db_session` 那个内存库（`sqlite://`，`SingletonThreadPool`）两个前提同时不成立：
  同线程两个 Session 共用一条连接（于是心跳的 `commit()` 会把调用方未提交的业务写入一起落掉，
  正是它必须避免的事），换个线程则拿到一个**空库**（实测报 `no such table: ingest_job`）。
  这也是 `run_once` 不自己从 `session.get_bind()` 造 Session 的理由——那种写法在门禁里全绿，
  在生产里悄悄续不上。
- 「handler 正在写业务表时心跳照常续租」SQLite 证不了：它是库级写锁，实测另一条连接持有未提交
  的写时，本线程的 UPDATE 等满 pysqlite 默认 5 秒后报 `OperationalError: database is locked`
  （5.22s）。MySQL 是行级锁 + MVCC，不冲突。那一条进 `tests/test_workers_claim_mysql.py`。

用例分组：

1. 口径与构造期：间隔由 `CLAIM_TIMEOUT_SECONDS` 算出来（不留第二个 900）；非法 interval、
   tz-aware 的 clock、坏 job_id / worker_id 一律在触库之前拒
2. 一次 tick：提交后别的连接立刻读得到（核心性质）；**同 Session 续租读不到**（反向对照，
   就是本轮修掉的形态）；心跳不提交调用方的事务；易主 / 已结算的行返回 False 且不写任何东西
3. 线程：会持续续租且 `stop()` 后线程真退出；失败按**永久 / 瞬时**分诊——`ValueError` 族（时钟、
   入参这类调用方 bug）记账后停心跳，其余异常（抖动）记账后继续敲，两个方向各一条用例；
   发现易主就不再敲库；被卡住的那一拍要如实报「没停下来」
4. 与 `run_once` 的接线：handler 还在跑时租约已在动；不传工厂则一条线程都不起；失败分支不留
   线程；结算必须排在心跳停下之后；账目随 `JobRunResult` 交给调用方
"""

from __future__ import annotations

import ast
import inspect
import math
import textwrap
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

import kb.workers as workers_pkg
from kb.db.base import Base
from kb.db.models import IngestJob
from kb.db.models.enums import JobKind, JobStatus
from kb.db.models.job import CLAIM_TIMEOUT_SECONDS
from kb.workers import (
    HEARTBEAT_FAILURE_HISTORY_LIMIT,
    HEARTBEAT_JOIN_TIMEOUT_SECONDS,
    LEASE_HEARTBEAT_INTERVAL_SECONDS,
    HeartbeatReport,
    LeaseHeartbeat,
    claim_next_jobs,
    renew,
    run_once,
)
from kb.workers import claim as claim_module
from kb.workers import heartbeat as heartbeat_module
from kb.workers.runner import _run_one

#: 与 `tests/test_workers_claim.py` 同一基准时刻：naive UTC
T0 = datetime(2026, 5, 1, 21, 0, 0)
WORKER = "worker-a"
OTHER = "worker-b"

#: 线程用例里的续租间隔。生产值是 300 秒，这里只要「循环会转」这件事成立
FAST_INTERVAL = 0.01

#: 等一条线程做出反应的上限（秒）。到点即失败，不用真实等待冒充验证
WAIT_SECONDS = 5.0


# ---------------------------------------------------------------------------
# fixture 与探针
# ---------------------------------------------------------------------------


@pytest.fixture
def queue_engine(tmp_path: Path) -> Iterator[Engine]:
    """文件库：每个 Session 一条独立连接，跨连接 / 跨线程的可见性因此可测。

    不用 `db_session`——内存库上「独立连接」与「独立线程」两个前提同时不成立（模块 docstring）。
    撞锁由 pysqlte 默认的 5 秒 busy timeout 兜住，用例里的轮询都远短于它。
    """
    import kb.db.models  # noqa: F401  # 登记全部模型，否则表不存在

    engine = create_engine(f"sqlite:///{tmp_path / 'heartbeat.db'}")

    @event.listens_for(engine, "connect")
    def _enable_fk(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def job_id(queue_engine: Engine) -> int:
    """一条已领取且**已提交**的 running 任务——提交之后才有「别的连接看得见」这个前提。"""
    with Session(queue_engine) as session:
        job = IngestJob(tenant_id=1, kind=JobKind.PARSE.value, status=JobStatus.PENDING.value)
        session.add(job)
        session.commit()
        # id 在 Session 关掉之前取出来：出块后那一行已 detached，读它会炸
        new_id = job.id
        claimed = claim_next_jobs(session, worker_id=WORKER, now=T0, limit=1)
        assert [c.job_id for c in claimed] == [new_id]
        session.commit()
    return new_id


@pytest.fixture
def pending_job_id(queue_engine: Engine) -> int:
    """一条**还没人领**的 pending 任务，供 `run_once` 的用例自己走领取那一步。

    与 `job_id` 分开是必要的：那个已经领完并提交了，`claim_next_jobs` 只认 pending，
    拿它跑 `run_once` 会得到空结果，然后所有断言都在断「什么都没发生」。
    """
    with Session(queue_engine) as session:
        job = IngestJob(tenant_id=1, kind=JobKind.PARSE.value, status=JobStatus.PENDING.value)
        session.add(job)
        session.commit()
        new_id = job.id
    return new_id


class _Clock:
    """可控时钟：每次调用前进一分钟，于是「第几拍」在 `locked_at` 上直接看得见。

    起点刻意比领取时刻新：第一拍若还写 T0，用例里「租约动了没有」就比不出来。
    """

    def __init__(self, start: datetime = T0, step: timedelta = timedelta(minutes=1)) -> None:
        self._step = step
        self._moment = start + step

    def __call__(self) -> datetime:
        current = self._moment
        self._moment = current + self._step
        return current


class _RewindingClock:
    """第一拍新于领取时刻、第二拍回到过去：正好命中 `renew` 的时钟方向守卫。

    不能只用一个固定旧时刻——那样第一拍就失败，测到的是「一拍都没打成」，
    而这里要的是「续上过，然后撞上形状错」。
    """

    def __init__(self) -> None:
        self._ticks = 0

    def __call__(self) -> datetime:
        self._ticks += 1
        if self._ticks == 1:
            return T0 + timedelta(minutes=9)
        return T0 + timedelta(minutes=1)


def _heartbeat(
    engine: Engine,
    job: int,
    *,
    clock: Callable[[], datetime] | None = None,
    interval: float = FAST_INTERVAL,
    worker: str = WORKER,
    join_timeout: float = HEARTBEAT_JOIN_TIMEOUT_SECONDS,
) -> LeaseHeartbeat:
    """按生产形状造心跳：工厂每轮返回一个**新** Session（一条连接只活一拍）。"""
    return LeaseHeartbeat(
        lambda: Session(engine),
        job_id=job,
        worker_id=worker,
        interval_seconds=interval,
        clock=clock or _Clock(),
        join_timeout_seconds=join_timeout,
    )


def _locked_at(engine: Engine, job: int) -> datetime | None:
    """新开一条连接读 `locked_at`：读到的一定是**已提交**的值，不是谁的内存副本。"""
    with Session(engine) as probe:
        return probe.scalar(select(IngestJob.locked_at).where(IngestJob.id == job))


def _holder(engine: Engine, job: int) -> str | None:
    with Session(engine) as probe:
        return probe.scalar(select(IngestJob.locked_by).where(IngestJob.id == job))


def _wait_for(predicate: Callable[[], bool], *, within: float = WAIT_SECONDS) -> float:
    """轮询到条件成立并返回耗时；超时直接失败，不留下一个「大概跑过了」的断言。"""
    started = time.monotonic()
    while time.monotonic() - started < within:
        if predicate():
            return time.monotonic() - started
        time.sleep(0.005)
    raise AssertionError(f"等待超过 {within}s，谓词仍未成立")


def _hand_over(engine: Engine, job: int, holder: str = OTHER) -> None:
    """在**另一条连接**上把持有者换掉：模拟租约到期、被回收、被别的 worker 领走。

    必须走独立连接的已提交事务。用 worker 自己的 Session 改就等于抹掉「本进程不知情」这个前提，
    而那正是心跳要发现的东西。
    """
    with Session(engine) as other:
        row = other.get(IngestJob, job)
        assert row is not None
        row.locked_by = holder
        other.commit()


def _heartbeat_threads() -> list[str]:
    return [t.name for t in threading.enumerate() if "LeaseHeartbeat" in t.name]


# ---------------------------------------------------------------------------
# 1. 口径与构造期
# ---------------------------------------------------------------------------


def test_the_interval_is_derived_from_the_lease_not_a_second_constant() -> None:
    """间隔必须由 `CLAIM_TIMEOUT_SECONDS` 算出来，且留得出「允许连续丢掉两拍」的余量。

    写成第二个字面量 300 的话，改租期的人只会改模型那一处，心跳从此按旧租期的比例敲库：
    偏慢就误回收、偏快就多打一条无意义的 UPDATE，两种都不报错。
    """
    assert heartbeat_module.CLAIM_TIMEOUT_SECONDS is CLAIM_TIMEOUT_SECONDS
    assert LEASE_HEARTBEAT_INTERVAL_SECONDS == CLAIM_TIMEOUT_SECONDS // 3
    assert 3 * LEASE_HEARTBEAT_INTERVAL_SECONDS <= CLAIM_TIMEOUT_SECONDS


def test_an_absurd_interval_is_refused_rather_than_hammering_the_db() -> None:
    """0、负数、NaN、inf 全拒。

    NaN 最阴：`Event.wait(nan)` 立刻返回，心跳于是变成不留空隙的 UPDATE 死循环，把「续租」
    做成对队列表的压测。inf 则是**永远不续**，租约照旧到点被回收。两种在测试里都只表现为
    「什么都没发生」，所以只能在构造期挡。
    """
    for bad in (0, -1.0, float("nan"), math.inf, -math.inf):
        with pytest.raises(ValueError, match="interval"):
            LeaseHeartbeat(lambda: None, job_id=1, worker_id=WORKER, interval_seconds=bad)


def test_a_non_number_interval_is_refused_not_coerced() -> None:
    """`True` / `"60"` / `None` 要拒，不要「能转成数就算过」。

    bool 那一档最容易被放过：`True` 在 Python 里就是 `1`，于是「间隔 1 秒」的心跳能构造成功，
    每三秒租期的比例敲库敲成一条 UPDATE 流水线。挡在构造期是因为它到运行期只会表现成
    「数据库很忙」，没人会往这里查。字符串与 None 同理——`float("60")` 转得过去，
    但那是配置写错了该说出来的事，不是心跳该替调用方兜的事。
    """
    for bad in (True, False, "60", None, [60]):
        with pytest.raises(ValueError, match="必须是秒数"):
            LeaseHeartbeat(lambda: None, job_id=1, worker_id=WORKER, interval_seconds=bad)  # type: ignore[arg-type]


def test_a_bad_holder_is_refused_before_touching_the_database(
    queue_engine: Engine, job_id: int
) -> None:
    """`job_id` / `worker_id` 复用 `checks`，且必须发生在工厂被调用之前。

    工厂被调用过一次就说明「先连库再发现参数是错的」——这一层的其它入口都是先校验后触库。
    """
    calls: list[int] = []

    def factory() -> Session:
        calls.append(1)
        return Session(queue_engine)

    with pytest.raises(ValueError):
        LeaseHeartbeat(factory, job_id=0, worker_id=WORKER)
    with pytest.raises(ValueError):
        LeaseHeartbeat(factory, job_id=job_id, worker_id="   ")
    assert calls == []


def test_a_tz_aware_clock_raises_instead_of_writing_a_shifted_lease() -> None:
    """时钟返回带时区的值就炸，不顺手 `replace(tzinfo=None)` 洗掉。

    `tick()` 是同步入口，异常原样给调用方；后台线程里同一件事进 `failures` 记账（第 3 组）。
    """
    beat = LeaseHeartbeat(lambda: None, job_id=1, worker_id=WORKER, clock=lambda: datetime.now(UTC))
    with pytest.raises(ValueError, match="naive"):
        beat.tick()


# ---------------------------------------------------------------------------
# 2. 一次 tick 的可见性（本轮的核心性质）
# ---------------------------------------------------------------------------


def test_a_tick_is_visible_to_another_connection_immediately(
    queue_engine: Engine, job_id: int
) -> None:
    """心跳提交完，第三条连接立刻读得到新的 `locked_at`——回收器看到的就是这个值。

    worker 自己的 Session 此刻事务还开着（handler 没跑完），所以这一条同时证了两件事：
    走的是**另一条连接**，且它**自己提交**了。
    """
    before = _locked_at(queue_engine, job_id)
    assert before == T0

    with Session(queue_engine) as worker_session:
        # 领取已提交；这里另开一个事务并**不提交**，模拟 handler 正在跑
        assert worker_session.get(IngestJob, job_id) is not None
        assert _heartbeat(queue_engine, job_id).tick() is True
        assert _locked_at(queue_engine, job_id) > before
        worker_session.rollback()


def test_renewing_on_the_handlers_own_session_stays_invisible(
    queue_engine: Engine, job_id: int
) -> None:
    """反向对照：同一个 Session 里 `renew` 成功，别的连接**读不到**——这就是被修掉的形态。

    缺了它，上一条可能只是因为「提交恰好做得很快」而通过。有了它，「必须独立连接 + 自己提交」
    不再是偏好：谁把心跳改成复用 worker 的 Session，这条就红。
    """
    before = _locked_at(queue_engine, job_id)
    with Session(queue_engine) as worker_session:
        advanced = renew(
            worker_session, job_id=job_id, worker_id=WORKER, now=T0 + timedelta(minutes=9)
        )
        assert advanced is True
        assert _locked_at(queue_engine, job_id) == before, "同事务内的续租不该被别的连接看见"


def test_a_tick_does_not_commit_the_callers_pending_work(queue_engine: Engine, job_id: int) -> None:
    """心跳那句 `commit()` 只算数它自己那条连接：调用方未提交的业务写入必须仍然看不见。

    共享连接时这件事静默坏掉（内存库那条 fixture 正是那个形状）：一次 commit 就把 handler 跑到
    一半的业务状态落库，重跑留下重复行。所以它是「独立连接」的另一半理由，不是顺便验一下。

    跑的是**丢行那一拍**（易主后 `renew` 只读不写），不是续上那一拍：SQLite 是库级写锁，调用方
    一旦有未提交的写，任何来自别条连接的 UPDATE 都会撞死（实测 5.22 秒后 `database is locked`），
    于是「要写」的那种拍在这里根本跑不出来。但被证的是同一句 `session.commit()`——它在两条分支上
    都执行，「不带走别人的事务」这件事与它写没写那一行无关。
    「调用方正在写、心跳照常续租」是 MySQL 行锁 + MVCC 下的行为，进
    `tests/test_workers_claim_mysql.py`。
    """
    _hand_over(queue_engine, job_id)
    with Session(queue_engine) as worker_session:
        worker_session.add(
            IngestJob(tenant_id=2, kind=JobKind.CHUNK.value, status=JobStatus.PENDING.value)
        )
        worker_session.flush()

        assert _heartbeat(queue_engine, job_id).tick() is False
        assert worker_session.scalar(select(IngestJob.id).where(IngestJob.tenant_id == 2))
        with Session(queue_engine) as probe:
            assert probe.scalar(select(IngestJob.id).where(IngestJob.tenant_id == 2)) is None
        worker_session.rollback()


def test_losing_the_row_mid_flight_is_reported_and_leaves_the_row_alone(
    queue_engine: Engine, job_id: int
) -> None:
    """易主之后 `tick()` 返回 False 且不写任何列——心跳不能把租约从新持有者手里抢回来。"""
    _hand_over(queue_engine, job_id)

    assert _heartbeat(queue_engine, job_id).tick() is False
    assert _locked_at(queue_engine, job_id) == T0
    assert _holder(queue_engine, job_id) == OTHER


def test_a_tick_on_a_finished_row_says_the_lease_is_gone(queue_engine: Engine, job_id: int) -> None:
    """已结算的行不在心跳的职责范围里：返回 False，让持有者去走结算路径。

    这条挡的是「handler 跑完、结算已落库，而心跳还剩最后一拍在跑」那个窗口——此刻写什么都是
    在改一条终态行。
    """
    with Session(queue_engine) as session:
        row = session.get(IngestJob, job_id)
        assert row is not None
        row.status = JobStatus.SUCCEEDED.value
        session.commit()

    assert _heartbeat(queue_engine, job_id).tick() is False
    assert _locked_at(queue_engine, job_id) == T0, "终态行的租约列不该再被心跳改动"


# ---------------------------------------------------------------------------
# 3. 线程
# ---------------------------------------------------------------------------


def test_the_thread_keeps_renewing_and_really_stops(queue_engine: Engine, job_id: int) -> None:
    """跑起来会连续续租，`stop()` 之后线程不再存在。

    「线程真的退出」是本模块唯一外部可见的代价：`run_once` 每条 job 起一条线程，漏一次 stop
    就是每跑一条任务泄漏一条线程，而那要跑到几千条才看得出来。
    """
    beat = _heartbeat(queue_engine, job_id, interval=FAST_INTERVAL)
    before = _locked_at(queue_engine, job_id)
    beat.start()
    _wait_for(lambda: _locked_at(queue_engine, job_id) > before)
    report = beat.stop()

    assert isinstance(report, HeartbeatReport)
    assert report.renewals >= 1
    assert report.lost is False
    assert report.failures == ()
    assert report.stopped is True
    assert _heartbeat_threads() == []


def test_a_failing_tick_is_recorded_and_the_loop_keeps_trying(
    queue_engine: Engine, job_id: int
) -> None:
    """单轮失败只记账，不杀循环。

    一次抖动就把心跳停掉，等于把「进程还活着」的任务交给回收器判死——那正是本轮要消除的误回收。
    真正的止损条件是「租约到期后 `renew` 返回 False」，不是「连不上一次」。
    """
    attempts: list[int] = []

    def factory() -> Session:
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("connection reset by peer")
        return Session(queue_engine)

    beat = LeaseHeartbeat(
        factory,
        job_id=job_id,
        worker_id=WORKER,
        interval_seconds=FAST_INTERVAL,
        clock=_Clock(),
    )
    beat.start()
    _wait_for(lambda: beat.snapshot().renewals >= 1)
    report = beat.stop()

    assert len(attempts) >= 2, "第一轮失败后循环必须继续"
    assert report.failures, "第一轮失败要留下痕迹，否则运维不知道租约曾悬空过一整个间隔"
    assert "connection reset by peer" in report.failures[0]
    assert report.stopped is True


def test_a_shape_error_stops_the_loop_instead_of_hammering_the_db(
    queue_engine: Engine, job_id: int
) -> None:
    """**永久性**失败（`ValueError` 族）停心跳，**瞬时性**失败（其余异常）继续敲——两者必须分开。

    与上面那条 `RuntimeError` 的用例成对。形状错不会自愈：时钟回拨、时钟带时区、worker_id 坏掉，
    每一拍的输入都一样，于是「记账之后继续」会把心跳变成一条**永远失败、每 10 毫秒敲一次库**的
    循环，把续租做成对 `ingest_job` 的压测，而账目里只有一堆重复文本。

    停掉是严格更安全的方向：租约不再被推前，那一行回到「到期由 `reclaim_stale` 捞回」这个旧兜底
    ——也就是心跳没开时的行为。反过来若把形状错也当抖动，唯一的表现是「日志里多了几行」，
    而队列里躺着一卡到底的行。
    """
    calls: list[int] = []

    def factory() -> Session:
        calls.append(1)
        return Session(queue_engine)

    beat = LeaseHeartbeat(
        factory,
        job_id=job_id,
        worker_id=WORKER,
        interval_seconds=FAST_INTERVAL,
        clock=_RewindingClock(),
    )
    beat.start()
    _wait_for(lambda: len(calls) >= 2)
    report = beat.stop()

    assert report.renewals == 1, "第一拍必须真的续上，否则测的是连不上库而不是时钟坏了"
    assert report.lost is False, "形状错不是易主——记成 lost 会把调用方引向「放弃这条任务」"
    assert report.failures, "停掉之前必须留痕，否则运维只看到一个不再动的租约"
    assert "locked_at" in report.failures[0]
    assert len(calls) == 2, "形状错不会自愈，还继续开连接就是对队列表压测"
    assert report.stopped is True


def test_losing_the_row_stops_the_loop_from_touching_the_database(
    queue_engine: Engine, job_id: int
) -> None:
    """发现自己不再是持有者之后就不再敲库。

    续租失败是终局判定（`renew` 只在「不存在 / 不是我的 / 不在 running」返回 False），继续每
    10 毫秒试一次只是给队列表加锁压力。数工厂被调用的次数：丢行之后不再增长。
    """
    calls: list[int] = []

    def factory() -> Session:
        calls.append(1)
        return Session(queue_engine)

    _hand_over(queue_engine, job_id)
    beat = LeaseHeartbeat(
        factory,
        job_id=job_id,
        worker_id=WORKER,
        interval_seconds=FAST_INTERVAL,
        clock=_Clock(),
    )
    beat.start()
    _wait_for(lambda: len(calls) >= 1)
    settled_at = len(calls)
    time.sleep(10 * FAST_INTERVAL)
    report = beat.stop()

    assert report.lost is True
    assert report.renewals == 0
    assert len(calls) == settled_at, "已经丢了那行还在反复开连接"


def test_a_blocked_tick_is_reported_as_not_stopped() -> None:
    """正卡在一拍里时，`stop()` 不能谎报「线程已退出」。

    这里用工厂直接卡住来代替真锁（确定性地复现「一拍迟迟不返回」）。生产里让它卡住的是
    另一条连接持有的行锁 / SQLite 的库级写锁。意义在报告被交给调用方的那一刻：
    `stopped is False` 意味着后面可能还有一拍会写 `locked_at`，而结算已经在路上。
    """
    released = threading.Event()

    def factory() -> Session:
        released.wait(10)
        raise AssertionError("卡住的那一拍不该在测试期间返回")

    beat = LeaseHeartbeat(
        factory,
        job_id=1,
        worker_id=WORKER,
        interval_seconds=FAST_INTERVAL,
        clock=_Clock(),
        join_timeout_seconds=0.05,
    )
    beat.start()
    try:
        _wait_for(lambda: beat.snapshot().started is True)
        report = beat.stop()
        assert report.stopped is False
        assert report.renewals == 0
    finally:
        released.set()
    _wait_for(lambda: not _heartbeat_threads())


def test_stop_is_safe_without_start_and_twice(queue_engine: Engine, job_id: int) -> None:
    """没 start 就 stop、以及 stop 两次都要给出一份账目而不是抛错。

    `run_once` 的失败分支可能只构造未启动（工厂在 start 之前抛错），那里同样要结算；
    而 `with` 与显式 stop 两种写法并存时，第二次 stop 不该炸掉调用方。
    """
    never_started = _heartbeat(queue_engine, job_id)
    assert never_started.stop() == HeartbeatReport(
        renewals=0, lost=False, failures=(), stopped=True, started=False
    )
    assert _locked_at(queue_engine, job_id) == T0

    beat = _heartbeat(queue_engine, job_id)
    beat.start()
    first = beat.stop()
    second = beat.stop()
    assert second.stopped is True
    assert second.renewals >= first.renewals


def test_starting_twice_is_refused(queue_engine: Engine, job_id: int) -> None:
    """一条心跳只能有一条线程。

    允许 start 两次就会有两个续租者写同一行，而 `renewals` 是共享计数——排查时看到的「续了 n
    次」再也对不上任何一个线程的行为。
    """
    beat = _heartbeat(queue_engine, job_id)
    beat.start()
    try:
        with pytest.raises(RuntimeError, match="已经启动"):
            beat.start()
    finally:
        report = beat.stop()
    assert report.stopped is True


def test_failures_are_capped_so_a_broken_database_cannot_grow_memory(
    queue_engine: Engine, job_id: int
) -> None:
    """失败记录有条数上限，且被截断这件事本身要看得见。

    一条永远连不上的库不该让心跳把内存吃光；但截断后若不声明，运维读到的是「只坏了 8 次」，
    与实际坏多久无关——那是把留痕做成了误导。
    """

    def factory() -> Session:
        raise RuntimeError("database is locked")

    beat = LeaseHeartbeat(
        factory,
        job_id=job_id,
        worker_id=WORKER,
        interval_seconds=FAST_INTERVAL,
        clock=_Clock(),
    )
    beat.start()
    _wait_for(lambda: len(beat.snapshot().failures) >= HEARTBEAT_FAILURE_HISTORY_LIMIT, within=10.0)
    report = beat.stop()

    assert len(report.failures) == HEARTBEAT_FAILURE_HISTORY_LIMIT
    assert "后续失败不再逐条记录" in report.failures[-1]


# ---------------------------------------------------------------------------
# 4. 与 run_once 的接线
# ---------------------------------------------------------------------------


class _Observer:
    """handler 桩件：在 handler **内部**观察租约是否被另一条连接推前。

    观察点必须在 handler 里面——在外面看结果无法区分「心跳跑在 handler 之前」与「并行跑着」。
    """

    def __init__(self, engine: Engine, job: int) -> None:
        self.engine = engine
        self.job = job
        self.renewed: datetime | None = None
        self.error: BaseException | None = None

    def __call__(self, session: Session, claimed: Any) -> None:
        del session  # 本桩件不写业务表：SQLite 的库级写锁会让心跳那一拍假失败
        baseline = claimed.claimed_at
        try:
            _wait_for(lambda: _locked_at(self.engine, self.job) > baseline)
        except BaseException as exc:
            self.error = exc
            return
        self.renewed = _locked_at(self.engine, self.job)


def test_run_once_renews_while_the_handler_is_still_running(
    queue_engine: Engine, pending_job_id: int
) -> None:
    """端到端：handler 还在跑，租约已经在另一条连接上被推前了。

    这才是本轮要交付的性质，前面几条都是它的零件。默认间隔 300 秒，而第一拍是立刻打的
    （见 `LeaseHeartbeat.start` 的口径），所以这条不需要把间隔调小就能跑通。
    """
    observer = _Observer(queue_engine, pending_job_id)
    with Session(queue_engine) as session:
        results = run_once(
            session,
            worker_id=WORKER,
            now=T0,
            handlers={JobKind.PARSE: observer},
            heartbeat_session_factory=lambda: Session(queue_engine),
        )
        session.commit()

    assert observer.error is None, f"handler 期间租约没动过：{observer.error}"
    assert observer.renewed is not None and observer.renewed > T0
    assert len(results) == 1
    assert results[0].succeeded is True
    assert results[0].heartbeat is not None
    assert results[0].heartbeat.renewals >= 1
    assert results[0].heartbeat.stopped is True


def test_run_once_without_a_heartbeat_factory_spawns_no_thread(
    queue_engine: Engine, pending_job_id: int
) -> None:
    """不传工厂就是原来的行为：不起线程、租约停在领取那一刻。

    默认关闭是刻意的——心跳要占一条连接，短任务上它只带来开销。这条同时挡住「顺手把默认值
    打开」：那会让每条轻任务多开一条连接，而好坏只在真库上看得出来。
    `locked_at` 断成 `T0`（领取写下的）而不是「比 T0 新」：只有「没有第二拍」才说明替身真的
    什么都没干，只断「不是 None」会放过一个空转的线程。
    """
    baseline = len(threading.enumerate())

    def handler(session: Session, claimed: Any) -> None:
        del session, claimed

    with Session(queue_engine) as session:
        results = run_once(session, worker_id=WORKER, now=T0, handlers={JobKind.PARSE: handler})
        session.commit()

    assert len(threading.enumerate()) == baseline
    assert _locked_at(queue_engine, pending_job_id) == T0
    assert results[0].heartbeat is None


def test_the_thread_is_gone_when_the_handler_raises(
    queue_engine: Engine, pending_job_id: int
) -> None:
    """handler 抛异常也不能漏线程：`with` 的退出早于回滚与结算。

    漏掉的线程会接着写 `locked_at`，而这一行即将被 `fail` 退回 pending——一条不属于任何人的
    行被反复盖租约，回收与重领就开始互相看不见。
    """

    def handler(session: Session, claimed: Any) -> None:
        del session, claimed
        raise RuntimeError("handler 炸了")

    with Session(queue_engine) as session:
        results = run_once(
            session,
            worker_id=WORKER,
            now=T0,
            handlers={JobKind.PARSE: handler},
            heartbeat_session_factory=lambda: Session(queue_engine),
        )
        session.commit()

    assert results[0].succeeded is False
    assert results[0].heartbeat is not None
    assert results[0].heartbeat.stopped is True
    assert _heartbeat_threads() == []


def test_the_step_settles_only_after_the_heartbeat_stopped() -> None:
    """结算必须排在心跳停下之后，否则最后一拍的 `SKIP LOCKED` 会误判成「租约没了」。

    `succeed` / `fail` 走 `_lock_job`（`FOR UPDATE`，阻塞），心跳走 `SKIP LOCKED`（不阻塞）。
    两者并发时心跳拿不到锁就返回 False，于是报告里多出一条**假**的 lost，而真实后果是
    `succeed` 拒绝结算。这个顺序在 SQLite 上只能靠时序撞运气，测出来的是 flaky；
    所以按源码结构钉——与 `test_only_the_step_driver_opens_a_transaction` 同一手法。
    """
    tree = ast.parse(textwrap.dedent(inspect.getsource(_run_one)))
    blocks = [node for node in ast.walk(tree) if isinstance(node, ast.With)]
    assert blocks, "handler 的调用必须被心跳的 with 块包住"

    for block in blocks:
        inner = {
            node.func.id
            for node in ast.walk(block)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        }
        assert "succeed" not in inner and "fail" not in inner, "结算不能发生在心跳还活着的时候"
        assert "handler" in inner, "with 块里包的应当只有 handler 调用"


def test_the_heartbeat_never_imports_settings() -> None:
    """`heartbeat.py` 在 `workers` 包里，同样不许 import `Settings`。

    这条单独留一份是因为心跳天然带着一个诱惑：「间隔可配」。把它接进 Settings 就是把这一层
    绑在一份可用配置上，而 worker 进程的配置恰恰是最容易缺的那一份。
    """
    tree = ast.parse((Path(workers_pkg.__file__).resolve().parent / "heartbeat.py").read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            assert "core.config" not in node.module
            assert "Settings" not in {alias.name for alias in node.names}


def test_the_old_note_in_renew_now_points_at_the_heartbeat() -> None:
    """`claim.renew` 里那句「别在 handler 里用同一个 Session 续租」要留着，但它必须指向
    本轮交付的真心跳——否则下一次改动会照着旧结论（「那属于部署轮，本机证不了」）把它删掉。
    """
    doc = heartbeat_module.__doc__ or ""
    renew_doc = claim_module.renew.__doc__ or ""

    assert "独立连接" in doc and "自己提交" in doc
    assert "LeaseHeartbeat" in renew_doc
    assert "本模块的调用点" in renew_doc or "heartbeat.py" in renew_doc
