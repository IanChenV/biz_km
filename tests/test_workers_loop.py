"""部署轮的常驻循环：`while True` + 周期回收 + 按结果定间隔（`workers/loop.py`）。

这一层补的是领取循环最后一段断链：`run_once` 只推进一步，`reclaim_stale` 只扫一次。
没有常驻循环，「进程崩过的任务」就永远躺在 running——`claim_next_jobs` 只认 pending，
所以回收器不被周期调用，那条链根本不闭合（`test_the_loop_recovers_a_row_orphaned_by_a_crash`
就是这条链的机器证据）。心跳（`heartbeat.py`）是同一条链的另一半：只有常驻循环才让
「一条 job 的心跳」有意义。

刻意**不做**的三件事，都有理由，别当成疏漏：

- **不注册信号、不 `sys.exit`、不打日志**。`signal.signal` 是进程全局的（会覆盖调用方的处置），
  而且在非主线程直接 `ValueError`；退出码与日志目的地属于入口脚本。这里只给一个 `should_stop`
  谓词和一份返回值，由部署侧把 SIGTERM 翻译成前者、把账目写进它自己的 logger。
  `test_the_loop_reports_instead_of_owning_the_process` 按源码形状钉住这一条。
- **不在 handler 跑一半时打断**。stop 只在两轮之间检查：杀掉正在写的 handler 会把业务表留在
  半截状态，而那条 job 的租约（若开了心跳）还会一直被续，看起来像「活着且一直在做」，
  回收器永远够不到它——比多等一轮糟糕得多。
- **不在测试里睡真实时间**。时钟与 sleeper 都可注入，所以本文件断言的是「睡了多久、
  按什么顺序」，不是「等了多久墙上时间」。一轮只读一次时钟：回收的过期判定与 claim / settle
  写进去的时刻必须同源，否则同一轮里会出现「按 A 时刻判过期、按 B 时刻续租」。
"""

from __future__ import annotations

import ast
import inspect
from collections.abc import Callable
from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import kb.workers as workers_pkg
from kb.db.models import IngestJob
from kb.db.models.enums import JobKind, JobStatus
from kb.db.models.job import CLAIM_TIMEOUT_SECONDS, DEFAULT_MAX_ATTEMPTS
from kb.workers import (
    BACKOFF_BASE_SECONDS,
    BATCH_LIMIT_MAX,
    CLAIM_BATCH_LIMIT,
    WORKER_FAILURE_BACKOFF_SECONDS,
    WORKER_IDLE_POLL_SECONDS,
    WORKER_MAX_CONSECUTIVE_FAILURES,
    WORKER_RECLAIM_EVERY_SECONDS,
    ClaimedJob,
    JobHandler,
    JobRunResult,
    LoopStop,
    LoopSummary,
    enqueue,
    reclaim_stale,
    run_worker,
)
from kb.workers import loop as loop_module
from kb.workers.runner import RUN_ONCE_BATCH

T0 = datetime(2026, 5, 1, 9, 0, 0)
WORKER = "worker-a"
OTHER = "worker-b"


class _Clock:
    """每轮前进一个步长的时钟。`calls` 用来证「一轮只读一次」。"""

    def __init__(self, start: datetime = T0, step: timedelta = timedelta(seconds=10)) -> None:
        self._moment = start
        self._step = step
        self.calls = 0

    def __call__(self) -> datetime:
        self.calls += 1
        current = self._moment
        self._moment = current + self._step
        return current


class _Sleeper:
    """记录每轮之后睡了多久，**不真的睡**。这是本文件不 flaky 的前提。"""

    def __init__(self) -> None:
        self.slept: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.slept.append(seconds)

    def stop_after(self, times: int) -> Callable[[], bool]:
        """睡够 `times` 次就要求退出：常驻循环在测试里唯一的出口就是注入的谓词。

        不把自己兼职成 `should_stop`：那是一个可调用对象的两种签名，`__bool__` 骗不过
        「循环直接 `should_stop()` 调用」这一句，而把两个职责塞进一个替身，报错只会是
        「缺位置参数」而不是「停止条件写错了」。
        """
        return lambda: len(self.slept) >= times


class _TransactionAwareSleeper:
    """睡的那一刻顺手记下 Session 的事务状态。

    不改成在循环里插探针：那要动被测代码。「在真正要睡的那一刻读一次」是这个夹具唯一的存在理由
    ——缺陷的形状正是「带着事务去睡」，而在别处读事务状态都读不到那一格。
    """

    def __init__(self, session: Session) -> None:
        self._session = session
        self.at_sleep: list[bool] = []

    def __call__(self, seconds: float) -> None:
        del seconds
        self.at_sleep.append(self._session.in_transaction())


class _Flag:
    """`should_stop` 的替身：部署侧用的是信号处理里被置起来的那个 Event。"""

    def __init__(self, value: bool = False) -> None:
        self.value = value

    def __call__(self) -> bool:
        return self.value


class _NoTouchSession:
    """任何属性访问都算「已经碰过库」。

    构造期校验必须早于第一次取连接：坏配置应该报「这个参数不对」，而不是「连上了库然后
    什么都没做」——后者与连不上库长得一样，排查时会先怀疑网络。
    """

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"入参该在触库之前被拒，却碰了 session.{name}")


def _pending(session: Session) -> int:
    """建一条到点的 pending job 并提交：常驻循环复用同一个 Session，未提交的东西会串到下一轮。"""
    job = enqueue(session, tenant_id=1, kind=JobKind.PARSE)
    session.commit()
    return job.id


def _row(session: Session, job_id: int) -> IngestJob:
    session.expire_all()
    row = session.get(IngestJob, job_id)
    assert row is not None
    return row


def _orphan(session: Session, job_id: int) -> None:
    """把一行做成「崩溃 worker 留下的过期租约」：running + 远早于现在的 `locked_at`。

    走裸赋值而不是 `claim_next_jobs(now=T0 - 一天)`：后者还会把 `attempts` 加一，夹具要的是
    最裸的那一行——领取已提交、进程被杀，只剩一行留着 running。
    """
    row = _row(session, job_id)
    row.status = JobStatus.RUNNING
    row.locked_by = OTHER
    row.locked_at = T0 - timedelta(seconds=CLAIM_TIMEOUT_SECONDS + 1)
    row.attempts = 1
    session.commit()


def _noop_handler(session: Session, job: ClaimedJob) -> None:
    del session, job


def _run(
    session: Session,
    *,
    handler: JobHandler | None = None,
    **kwargs: Any,
) -> LoopSummary:
    """按本文件的默认口径跑：注入时钟与 sleeper、跑两轮、parse 有个空 handler。"""
    knobs: dict[str, Any] = {
        "clock": _Clock(),
        "sleeper": _Sleeper(),
        "max_rounds": 2,
        "handlers": {JobKind.PARSE: handler or _noop_handler},
    }
    knobs.update(kwargs)
    return run_worker(session, worker_id=WORKER, **knobs)


def _ok(job_id: int = 1) -> JobRunResult:
    """伪造一条「这轮跑成了」的结果，用来测故障预算的清零，不碰库。"""
    return JobRunResult(
        job_id=job_id,
        kind=JobKind.PARSE,
        succeeded=True,
        settled_as=JobStatus.SUCCEEDED,
        error=None,
    )


# ---------------------------------------------------------------------------
# 1. 口径与构造期
# ---------------------------------------------------------------------------


def test_the_reclaim_cadence_leaves_room_inside_the_lease() -> None:
    """回收间隔必须由租期兜着，且**不留第二个 900 的字面量**。

    扫得比租期还慢，崩溃的任务要等「租期 + 一个扫描周期」才能回来；改 `CLAIM_TIMEOUT_SECONDS`
    的人只改模型那一处，这里的比例必须跟着动，否则回收节奏与租约脱钩、队列愈合时间悄悄变长。
    空转轮询必须比回收间隔勤：否则「有新任务」的发现延迟被维护动作的间隔绑住。
    失败预算 >1 同理——一次网络抖动就把 worker 退出，等于把故障放大成重启风暴。
    """
    assert loop_module.CLAIM_TIMEOUT_SECONDS is CLAIM_TIMEOUT_SECONDS
    assert WORKER_RECLAIM_EVERY_SECONDS * loop_module.RECLAIM_CADENCE_TO_LEASE_RATIO <= (
        CLAIM_TIMEOUT_SECONDS
    )
    assert WORKER_IDLE_POLL_SECONDS < WORKER_RECLAIM_EVERY_SECONDS
    assert WORKER_IDLE_POLL_SECONDS < CLAIM_TIMEOUT_SECONDS
    assert WORKER_FAILURE_BACKOFF_SECONDS > 0
    assert WORKER_MAX_CONSECUTIVE_FAILURES > 1


def test_every_interval_is_an_argument_not_a_literal_at_the_call_site() -> None:
    """四个间隔、两个上限与三个注入点都必须是关键字入参：调参不该需要改代码重发版。

    分两组断言，因为两组的要求正好相反。可调项要**带默认值**——否则入口脚本被迫抄一遍模块
    常量，抄出来的那份和常量迟早分叉。`worker_id` 与 `handlers` 要**没有默认值**——给
    `handlers` 兜一个 `{}` 就等于允许「永远空转且看起来健康」的进程起来（见
    `test_an_empty_handler_table_is_refused_because_it_spins_forever`），
    漏传必须是 TypeError 而不是一个能跑的坏值。
    """
    signature = inspect.signature(run_worker)
    for name in (
        "idle_poll_seconds",
        "reclaim_every_seconds",
        "failure_backoff_seconds",
        "max_consecutive_failures",
        "max_rounds",
        "limit",
        "reclaim_limit",
        "clock",
        "sleeper",
        "should_stop",
        "heartbeat_session_factory",
    ):
        assert name in signature.parameters, f"{name} 没有作为入参暴露"
        assert signature.parameters[name].default is not inspect.Parameter.empty, (
            f"{name} 没有默认值：调用方被迫抄一遍模块常量"
        )
    for name in ("worker_id", "handlers"):
        assert signature.parameters[name].default is inspect.Parameter.empty, (
            f"{name} 有默认值：漏传它会得到一个能跑但语义错的 worker"
        )
    for name, param in signature.parameters.items():
        if name == "session":
            continue
        assert param.kind is inspect.Parameter.KEYWORD_ONLY, (
            f"{name} 可以按位置传：入参顺序一旦变动就是静默错位"
        )


def test_an_absurd_knob_is_refused_before_touching_the_database() -> None:
    """0 / 负数 / NaN / inf / 非数字一律在拿连接之前拒。

    `idle_poll_seconds=0` 是本文件最贵的一种坏：它把「空转时轮询数据库」做成不带空隙的忙等，
    **队列越闲敲得越狠**，看着像负载高其实是配错。NaN 更阴——它不报错，但「下一次回收时刻」
    永远比不过，于是回收一次都不跑，崩溃的任务永远回不来。inf 则是永远不再轮询，队列停摆。
    """
    # handlers 必须给**真值**：空 mapping 自己在构造期就报 ValueError，拿它当陪跑入参会让
    # 这九组坏值全部「因为错误的原因」通过——测的就不是被点名的那个旋钮了。
    registered = {JobKind.PARSE: _noop_handler}
    for name in ("idle_poll_seconds", "reclaim_every_seconds", "failure_backoff_seconds"):
        for bad in (0, -1.0, float("nan"), float("inf"), "5", True):
            with pytest.raises(ValueError, match=name):
                run_worker(
                    _NoTouchSession(),  # type: ignore[arg-type]
                    worker_id=WORKER,
                    handlers=registered,
                    **{name: bad},
                )
    for name in ("max_consecutive_failures", "max_rounds", "limit", "reclaim_limit"):
        for bad in (0, -3, "2"):
            with pytest.raises(ValueError, match=name):
                run_worker(
                    _NoTouchSession(),  # type: ignore[arg-type]
                    worker_id=WORKER,
                    handlers=registered,
                    **{name: bad},
                )
    with pytest.raises(ValueError, match="worker_id"):
        run_worker(_NoTouchSession(), worker_id="   ", handlers=registered)  # type: ignore[arg-type]


def test_an_over_cap_batch_is_refused_without_touching_the_database() -> None:
    """批量旋钮有上界，且与 `limit=0` 那一族共用 `_NoTouchSession` 证「不碰库」。

    上界的理由不是性能而是锁：`run_once` 里的领取是 `SELECT ... FOR UPDATE` 紧跟一次
    `UPDATE status=running`，所以 `limit=10**6` 不是「一次多拿点」，是**一条语句锁住一百万行**
    并把它包进一个事务——`SKIP LOCKED` 想解决的 worker 争用被换成了全表级别的阻塞。
    常驻循环里这两个数还是运维旋钮（写进部署配置的那种），拼错一个 0 就能把队列打死，
    而进程看起来完全正常。
    """
    registered = {JobKind.PARSE: _noop_handler}
    for name in ("limit", "reclaim_limit"):
        with pytest.raises(ValueError, match=name) as exc_info:
            run_worker(
                _NoTouchSession(),  # type: ignore[arg-type]
                worker_id=WORKER,
                handlers=registered,
                **{name: BATCH_LIMIT_MAX + 1},
            )
        assert str(BATCH_LIMIT_MAX) in str(exc_info.value)


def test_an_empty_handler_table_is_refused_because_it_spins_forever(
    db_session: Session,
) -> None:
    """`handlers={}` 不是「什么都不干」，是**永远空转且看起来健康**。

    `run_once` 的 `kinds` 取的是键集，空表意味着一条也领不到：队列全在 pending 里烂掉，
    而进程活着、日志安静、监控全绿。这一条与上面那组同族（都是「坏值长成正常结果」），
    但它必须单独钉——上面那组现在传的是真表，挡不住有人把它退回 `{}` 当默认值。
    """
    with pytest.raises(ValueError, match="非空"):
        run_worker(db_session, worker_id=WORKER, handlers={})
    with pytest.raises(ValueError, match="JobKind"):
        run_worker(db_session, worker_id=WORKER, handlers={"parse": _noop_handler})  # type: ignore[dict-item]
    with pytest.raises(ValueError, match="不可调用"):
        run_worker(db_session, worker_id=WORKER, handlers={JobKind.PARSE: None})  # type: ignore[dict-item]


def test_a_scan_slower_than_the_lease_is_refused_by_naming_both_knobs(
    db_session: Session,
) -> None:
    """回收间隔慢过「租期 / 5」就拒，且报错要说清**两个**该改的地方。

    比默认值更要紧的是比注入值：`reclaim_every_seconds=200` 与「回收器压根没跑」长得一模一样
    （running 的行不动、pending 的行不动、日志安静），只是崩溃的任务要多等两倍租期才回来。
    只测超限挡不住比较符写反，所以这里同时钉边界：`900 / 5 = 180` 必须**通过**。
    """
    with pytest.raises(ValueError, match="reclaim_every_seconds"):
        run_worker(
            _NoTouchSession(),  # type: ignore[arg-type]
            worker_id=WORKER,
            handlers={JobKind.PARSE: _noop_handler},
            reclaim_every_seconds=200,
        )
    with pytest.raises(ValueError, match="CLAIM_TIMEOUT_SECONDS"):
        run_worker(
            _NoTouchSession(),  # type: ignore[arg-type]
            worker_id=WORKER,
            handlers={JobKind.PARSE: _noop_handler},
            reclaim_every_seconds=200,
        )
    # 边界值本身要能跑起来，否则「留余量」那条比例就变成实际的下限
    summary = _run(db_session, reclaim_every_seconds=180.0, max_rounds=1)
    assert summary.rounds == 1


def test_a_tz_aware_clock_is_refused_before_touching_the_database() -> None:
    """带时区的时钟值在**第一轮之前**炸，不是跑完一轮才发现回不来。

    这一层所有时间列存的是裸 UTC（`UTCDateTime`），混进 aware 值会让租期凭空差一个时区。
    """
    for bad_clock in ((lambda: datetime.now(UTC)), (lambda: "2026-05-01")):
        with pytest.raises(ValueError, match=r"naive|datetime"):
            run_worker(
                _NoTouchSession(),  # type: ignore[arg-type]
                worker_id=WORKER,
                handlers={JobKind.PARSE: _noop_handler},
                clock=bad_clock,  # type: ignore[arg-type]
            )


def test_the_loop_reports_instead_of_owning_the_process() -> None:
    """信号处置、退出码与日志目的地都属于入口脚本，不属于这一层。

    `signal.signal` 在非主线程直接 `ValueError`，而且会覆盖调用方已装的处置；`sys.exit` 在测试
    里是 `SystemExit`，会把「跑完返回账目」变成「进程没了」。打日志同样是进程级的决定——
    workers 层今天不 import logging（`runner.py` 把异常对象交给调用方去 `logger.exception`），
    这里破坏那条分工就等于给这一层开了第二个出口。
    """
    source = (Path(workers_pkg.__file__).resolve().parent / "loop.py").read_text(encoding="utf-8")
    # 按 **AST 形状** 判，不按子串判：本模块的 docstring 就在写「不注册信号、不 `sys.exit`、
    # 不打日志」，按字符串禁等于把解释自己的那句话判成违规（上一版就是这么红的）。
    imported: set[str] = set()
    raised: set[str] = set()
    called: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add((node.module or "").split(".")[0])
        elif isinstance(node, ast.Raise):
            exc = node.exc
            while isinstance(exc, ast.Call):
                exc = exc.func
            if isinstance(exc, ast.Name):
                raised.add(exc.id)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            called.add(node.func.id)
    assert not imported & {"signal", "os", "sys", "logging"}, (
        f"loop.py 导入了进程级模块：{imported}"
    )
    assert "SystemExit" not in raised, "loop.py 直接结束进程，绕过了 LoopSummary"
    assert not called & {"print", "exit", "quit"}, f"loop.py 调用了进程级函数：{called}"


# ---------------------------------------------------------------------------
# 2. 空转与有活
# ---------------------------------------------------------------------------


def test_an_idle_round_sleeps_the_poll_interval(db_session: Session) -> None:
    """队里没东西：跑一轮就睡一个轮询间隔，而不是把 CPU 烧在轮询上。

    「空转也要有 sleep」是队列层最容易写反的一条：不睡时队列越闲数据库越忙，而监控上看不出
    区别，直到连接池被自己的 worker 占满。
    """
    sleeper = _Sleeper()

    summary = _run(
        db_session,
        sleeper=sleeper,
        should_stop=sleeper.stop_after(2),
        max_rounds=None,
    )

    assert summary.stop_reason is LoopStop.STOPPED
    assert summary.rounds == 2
    assert summary.claimed == 0
    assert summary.error is None
    assert sleeper.slept == [WORKER_IDLE_POLL_SECONDS, WORKER_IDLE_POLL_SECONDS]


def test_an_idle_round_hands_the_transaction_back_before_sleeping(db_session: Session) -> None:
    """空手一轮必须**先交出事务再去睡**：这是「拿队列的空转期去阻塞受理端点」那一族的替身级锚。

    `run_once` 在没有 job 可结算时**刻意不提交**（它没有东西可结算），于是领取那句
    `SELECT … FOR UPDATE SKIP LOCKED` 开出来的事务一直挂着。SQLite 没有间隙锁，所以这里看不见
    真库上的下场——受理端点的 `INSERT INTO ingest_job` 等满 `innodb_lock_wait_timeout` 拿 1205、
    接口回 500（那一格在 `tests/test_worker_idle_lock_mysql.py`）。这里能读的是**载体**：
    `in_transaction()` 为真就意味着连接上挂着一笔未结束的事务，而那正是锁的持有期。

    摘掉空手分支里那次 `_end_round_transaction` 调用，两格读数一起翻红：睡的那一刻为真（前两轮的
    锁持有期），以及循环返回时仍为真（最后一轮不睡，但事务照样带出门）。
    """
    sleeper = _TransactionAwareSleeper(db_session)

    summary = _run(db_session, sleeper=sleeper, max_rounds=3)

    assert summary.claimed == 0, "队里该是空的——这条测的就是空手那一支"
    assert summary.rounds == 3
    assert sleeper.at_sleep == [False, False], (
        f"睡的那一刻仍带着事务（{sleeper.at_sleep}）：真库上这就是挡 INSERT 的那把锁"
    )
    assert not db_session.in_transaction(), "循环返回时事务还开着：最后一轮把锁带出了进程"


def test_a_busy_round_does_not_sleep_before_the_next_batch(db_session: Session) -> None:
    """有活得接着干：跑掉一批之后**不睡**，排空了才开始轮询。

    写成「每轮都睡」的话，一次导入 5000 条要 5000 x 5 秒才排空——队列看着健康，实际吞吐被
    一个与负载无关的常数钉死。这里 `limit=1` 且队里有两条：前两轮各领一条不睡，
    第三轮空转睡一次，第四轮已到期不再睡。
    """
    first = _pending(db_session)
    second = _pending(db_session)
    sleeper = _Sleeper()
    seen: list[int] = []

    def handler(session: Session, job: ClaimedJob) -> None:
        del session
        seen.append(job.job_id)

    summary = _run(db_session, handler=handler, sleeper=sleeper, limit=1, max_rounds=4)

    assert seen == [first, second]
    assert summary.claimed == 2
    assert summary.succeeded == 2
    assert summary.stop_reason is LoopStop.ROUNDS_EXHAUSTED
    assert sleeper.slept == [WORKER_IDLE_POLL_SECONDS]
    for job_id in (first, second):
        assert _row(db_session, job_id).status == JobStatus.SUCCEEDED.value


def test_the_last_round_does_not_sleep_before_exiting(db_session: Session) -> None:
    """睡之前先确认「还有下一轮」：最后一轮不该为一次不会再发生的轮询多等。

    这不是洁癖。常驻循环每天被 stop 信号打断的次数远多于自然跑完，而 shutdown 的等待上界
    恰恰就是这个间隔——每次退出都白等一轮，乘上重启次数就是纯粹的拖延。
    """
    sleeper = _Sleeper()
    summary = _run(db_session, sleeper=sleeper, max_rounds=2)

    assert summary.rounds == 2
    assert summary.stop_reason is LoopStop.ROUNDS_EXHAUSTED
    assert sleeper.slept == [WORKER_IDLE_POLL_SECONDS]


def test_a_stop_that_arrives_mid_round_does_not_sleep_on_the_way_out(db_session: Session) -> None:
    """信号落在一轮**中间**：这一轮跑完就退，不要再睡一个轮询间隔。

    这是常驻进程最常见的退出路径（SIGTERM 到达时几乎总在某轮里），而它的等待上界就是这个
    间隔。写成「睡完再检查」等于给每次部署滚动发布都加 5 秒，乘上实例数就是发布拖延。
    夹具是「第 2 次查询起就返回 True」，模拟顶部检查通过后信号才到达。
    """
    checks = {"n": 0}

    def stop_on_second_call() -> bool:
        checks["n"] += 1
        return checks["n"] > 1

    sleeper = _Sleeper()
    summary = _run(
        db_session,
        sleeper=sleeper,
        should_stop=stop_on_second_call,
        max_rounds=None,
    )

    assert summary.stop_reason is LoopStop.STOPPED
    assert summary.rounds == 1
    assert sleeper.slept == []


def test_the_clock_is_read_once_per_round(db_session: Session) -> None:
    """一轮一个时刻：回收的判据与 claim / settle 写进去的值必须同源。

    分两次读时钟，同一轮里就可能出现「按 A 时刻判定某行已过期，却按 B 时刻给它盖上新的
    `locked_at`」——租期被自己刚写的值抹平，而且没有任何报错。
    """
    _pending(db_session)
    _pending(db_session)
    clock = _Clock()

    summary = _run(db_session, clock=clock, max_rounds=3)

    assert summary.rounds == 3
    assert clock.calls == 3, "每轮多读了一次时钟：回收与领取用的不是同一刻"


# ---------------------------------------------------------------------------
# 3. 回收：崩溃的任务靠这一步回来
# ---------------------------------------------------------------------------


def test_a_reclaimed_row_waits_out_its_backoff_inside_the_loop(db_session: Session) -> None:
    """回收只把行退回 pending + 挂上退避，**不在同一轮里立刻重跑**。

    同一轮重跑等于把退避吃掉：如果失败原因是「这台机器现在就是跑不动」，那就会在毫秒内再撞
    一次，`max_attempts` 在几秒内烧光。所以断的是 `run_after` 真的落在未来。
    """
    job_id = _pending(db_session)
    _orphan(db_session, job_id)

    summary = _run(db_session, max_rounds=1)

    assert summary.reclaimed == 1
    assert summary.claimed == 0
    row = _row(db_session, job_id)
    assert row.status == JobStatus.PENDING, "回收没落住：这条任务从此没人能领"
    assert row.locked_by is None
    assert row.run_after == T0 + timedelta(seconds=BACKOFF_BASE_SECONDS)
    # 回收不是重跑：计数停在尸体那一次，`max_attempts` 的预算不该被回收再吃一遍
    assert row.attempts == 1


def test_the_loop_recovers_a_row_orphaned_by_a_crash(db_session: Session) -> None:
    """**本批次存在的理由**：崩溃 worker 留下的 running 行，靠常驻循环自己跑完。

    形状是生产里最常见的一种：领取已提交、进程被杀，行留在 running 且租约到点。
    `claim_next_jobs` 只认 pending，所以这一行**永远不会被任何人再领**，除非有人周期调
    `reclaim_stale`。两轮跑完断的是它回来并跑到了终态（回收 + 退避 + 重领 + 结算一条链），
    而不是「循环跑过没报错」。
    """
    job_id = _pending(db_session)
    _orphan(db_session, job_id)

    summary = _run(db_session, max_rounds=2)

    assert summary.reclaimed == 1
    assert summary.claimed == 1
    assert summary.succeeded == 1
    row = _row(db_session, job_id)
    assert row.status == JobStatus.SUCCEEDED.value
    # 1（崩溃那一次）+ 1（这一轮重领）；回收本身不计数
    assert row.attempts == 2
    assert row.attempts < DEFAULT_MAX_ATTEMPTS, "恢复路径不该把重试预算烧光"


def test_reclaim_fires_at_startup_and_then_on_the_cadence(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """启动就扫一次，之后按 `reclaim_every_seconds` 扫，不是每轮都扫。

    启动即扫的理由：重启最常见的场景就是「上次崩了」，等一个周期等于把所有积压任务再压
    60 秒。每轮都扫则是把一条带 filesort 的全表维护动作（实测 `locked_at` 上没索引，
    代价与当前 running 行数成正比）搬进每条任务的延迟路径。
    时钟每轮走 10 秒、间隔 60 秒 -> 7 轮里只有第 1 与第 7 轮该扫。
    """
    moments: list[datetime] = []
    real = reclaim_stale

    def spy(session: Session, *, now: datetime, limit: int = CLAIM_BATCH_LIMIT) -> Any:
        moments.append(now)
        return real(session, now=now, limit=limit)

    monkeypatch.setattr(loop_module, "reclaim_stale", spy)
    _pending(db_session)

    summary = _run(db_session, max_rounds=7)

    assert moments == [T0, T0 + timedelta(seconds=WORKER_RECLAIM_EVERY_SECONDS)], (
        f"回收时机不对：{moments}"
    )
    assert summary.rounds == 7


# ---------------------------------------------------------------------------
# 4. 失败与退出
# ---------------------------------------------------------------------------


def test_a_failing_handler_is_a_result_not_a_loop_failure(db_session: Session) -> None:
    """handler 抛异常是**常规结果**，不烧循环的故障预算：记一条 failed，接着跑。

    重试预算挂在 job 的 `attempts / max_attempts` 上（见 `settle.fail`），不在循环上。
    如果一条任务抛了就退出，一个坏 PDF 就能让整台 worker 反复重启。
    """
    job_id = _pending(db_session)

    def handler(session: Session, job: ClaimedJob) -> None:
        del session, job
        raise RuntimeError("这份 PDF 是扫描件")

    # 时钟每轮只走 1 秒：结算把 `run_after` 写成 T0 + 5（job 退避），走 10 秒的话第二轮就会
    # 把它再领一次，`claimed == 1` 那条断言测的就不再是「一条坏任务只算一次失败」了。
    summary = _run(
        db_session,
        handler=handler,
        clock=_Clock(step=timedelta(seconds=1)),
        max_consecutive_failures=1,
    )

    assert summary.claimed == 1
    assert summary.succeeded == 0
    assert summary.failed == 1
    assert summary.aborted == 0
    assert summary.error is None, "handler 的失败不该占用循环的故障预算"
    assert summary.stop_reason is LoopStop.ROUNDS_EXHAUSTED
    # max_attempts 默认 3，所以一次失败之后还在队里，不是直接判死
    row = _row(db_session, job_id)
    assert row.status == JobStatus.PENDING.value
    assert row.attempts == 1
    assert "RuntimeError" in (row.last_error or "")


def test_a_round_aborted_by_an_app_error_rolls_back_without_burning_the_budget(
    db_session: Session,
) -> None:
    """`LeaseLostError` 是常规竞争结果（行被回收器判给别人了），不是这台机器的故障。

    把「被别人抢走」算进故障预算，一个长任务密集的队列会把 worker 判死重启，而它什么都没做错。
    但**回滚是必须的**：`run_once` 让 `LeaseLostError` 原样穿过（租约被抢走必须被看见），
    于是 handler 半途的写入还挂在事务里。不回滚，下一轮的 claim 会把那句 UPDATE flush 出去——
    我们替别人正在跑的那一行改写了持有者。这里断的正是「别人的行没被我们写坏」。
    """
    job_id = _pending(db_session)

    def handler(session: Session, job: ClaimedJob) -> None:
        session.execute(
            text("UPDATE ingest_job SET locked_by = :who WHERE id = :i"),
            {"who": OTHER, "i": job.job_id},
        )
        # 让 handler 的写入先进 flush，模拟「跑了一半已经写了东西」
        session.flush()

    summary = _run(db_session, handler=handler, max_consecutive_failures=1, max_rounds=2)

    assert summary.stop_reason is not LoopStop.FAILURES_EXHAUSTED, (
        "易主被当成了基础设施故障：预算不该由它烧"
    )
    assert summary.aborted == 1
    assert summary.error is None
    row = _row(db_session, job_id)
    assert row.status == JobStatus.RUNNING.value, "僵尸不该把别人的行判成终态"
    assert row.locked_by == WORKER, "回滚没发生：我们把别人的持有者写进去了"


def test_an_infra_failure_rolls_back_then_burns_the_budget(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """真的连不上库 / flush 炸了：回滚、退避、连续到上限就带原因返回。

    回滚不是可选项——一次失败的 flush 会把 Session 标成「必须先 rollback」，不回滚则下一轮
    每条语句都抛 `PendingRollbackError`，于是「一次抖动」变成「这台 worker 从此废掉」。
    最后那条断言就是为了证 Session 还活着。

    为什么不 raise：账目（跑了几轮、回收几条、为什么停）比一个 traceback 有用，而 traceback
    在 `summary.error` 里；退出码由入口脚本按 `stop_reason` 定。
    """
    raised: list[IntegrityError] = []

    def broken_run_once(session: Session, **kwargs: Any) -> tuple[JobRunResult, ...]:
        del kwargs
        row = _row(session, _pending(session))
        row.status = None  # NOT NULL -> flush 炸，Session 进入待回滚态
        try:
            session.flush()
        except IntegrityError as exc:
            raised.append(exc)
            raise
        raise AssertionError("flush 居然成功了，这条用例没测到任何东西")

    monkeypatch.setattr(loop_module, "run_once", broken_run_once)
    sleeper = _Sleeper()

    summary = _run(db_session, sleeper=sleeper, max_consecutive_failures=3, max_rounds=None)

    assert len(raised) == 3, "跑的不是真失败路径"
    assert summary.rounds == 3
    assert summary.stop_reason is LoopStop.FAILURES_EXHAUSTED
    assert isinstance(summary.error, IntegrityError)
    assert sleeper.slept == [WORKER_FAILURE_BACKOFF_SECONDS] * 2
    # 没回滚的话这一句直接 PendingRollbackError
    db_session.execute(text("select 1"))


def test_a_successful_round_clears_the_failure_streak(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """故障预算数的是**连续**失败，不是累计：一次成功就清零。

    按累计算，一台跑了一整天、只抖过三次的 worker 会被判死——而抖动本来就该由退避吸收。
    第 1、3、5 轮失败，第 2、4 轮成功：预算 2 不该被触达。
    """
    calls = {"n": 0}

    def flaky_run_once(session: Session, **kwargs: Any) -> tuple[JobRunResult, ...]:
        del session, kwargs
        calls["n"] += 1
        if calls["n"] % 2 == 1:
            raise RuntimeError("抖一下")
        return (_ok(job_id=calls["n"]),)

    monkeypatch.setattr(loop_module, "run_once", flaky_run_once)

    summary = _run(db_session, max_consecutive_failures=2, max_rounds=5)

    assert calls["n"] == 5
    assert summary.stop_reason is LoopStop.ROUNDS_EXHAUSTED
    assert summary.error is None
    assert summary.succeeded == 2
    assert summary.failed == 0


def test_stop_is_honoured_between_rounds_not_mid_handler(db_session: Session) -> None:
    """stop 在两轮之间生效：正在跑的 handler 一定跑完并结算。

    打断它的代价比多等一轮大得多：业务表留在半截写入，而这条 job 的租约（若开了心跳）
    还会一直被续，看起来像「活着且一直在做」，回收器永远够不到它。
    这里让 handler 在第一次被调用时置起 stop，于是第二轮不该再领任何东西。
    """
    first = _pending(db_session)
    second = _pending(db_session)
    stop = _Flag()
    seen: list[int] = []

    def handler(session: Session, job: ClaimedJob) -> None:
        del session
        seen.append(job.job_id)
        stop.value = True

    summary = _run(db_session, handler=handler, should_stop=stop, max_rounds=None)

    assert seen == [first], "stop 之后还去领了下一轮"
    assert summary.stop_reason is LoopStop.STOPPED
    assert summary.claimed == 1
    assert summary.succeeded == 1
    assert _row(db_session, second).status == JobStatus.PENDING.value


# ---------------------------------------------------------------------------
# 5. 账目与接线
# ---------------------------------------------------------------------------


def test_the_step_knobs_are_forwarded_to_the_round(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """循环不许自己发明第二步：心跳工厂、limit、worker_id、时刻全部转给 `run_once`。

    「循环里再调一次 claim」是这一层最坏的改写——它会绕开 `run_once` 的提交点与结算，
    造出「领了但没人结算」的行，而那只能靠租约超时愈合。
    """
    captured: dict[str, Any] = {}

    def spy(session: Session, **kwargs: Any) -> tuple[JobRunResult, ...]:
        captured.update(kwargs)
        return ()

    monkeypatch.setattr(loop_module, "run_once", spy)

    _run(db_session, max_rounds=1, heartbeat_session_factory=_sentinel_factory, limit=4)

    assert captured["heartbeat_session_factory"] is _sentinel_factory
    assert captured["worker_id"] == WORKER
    assert captured["now"] == T0
    assert captured["limit"] == 4


def test_the_default_limit_matches_the_step() -> None:
    """不传 limit 时用 `RUN_ONCE_BATCH`：一轮领多少是单步执行器的口径，不该有两个数。"""
    default = inspect.signature(run_worker).parameters["limit"].default
    assert default is RUN_ONCE_BATCH
    assert default == 1


def test_the_summary_names_the_kinds_nobody_handles(db_session: Session) -> None:
    """没注册 handler 的 kind 要出现在账目里：否则「某类任务永远 pending」无人知晓。

    `run_once` 只领注册过的 kind，所以缺注册的表现不是报错而是**静默不消费**——导入点下去
    一直转圈。这个缺口只有在这里能被点名（`runner.unhandled_kinds` 就是为它存在的），
    因为常驻循环才是「这台 worker 到底管哪些活」的最终裁决点。
    """
    summary = _run(db_session, max_rounds=1)
    assert summary.unhandled
    assert set(summary.unhandled) == set(JobKind) - {JobKind.PARSE}


def test_the_summary_is_a_frozen_account_of_tuples(db_session: Session) -> None:
    """返回值是账目不是句柄：frozen + slots，集合字段一律 tuple。

    常驻循环跑几小时后给出的那串数要能直接进日志与指标；带可变集合的话「谁改过它」在事后
    无法回答，而这类账目恰恰是要在事后读的。
    """
    summary = _run(db_session, max_rounds=1)
    assert isinstance(summary, LoopSummary)
    with pytest.raises(FrozenInstanceError):
        summary.rounds += 1
    for name in ("sleeps", "unhandled"):
        assert isinstance(getattr(summary, name), tuple), f"{name} 不是 tuple"
    assert isinstance(summary.stop_reason, LoopStop)
    assert not hasattr(summary, "__dict__")


def test_the_empty_account_is_zeroed_not_none() -> None:
    """每个计数字段从 0 起，不用 None 表示「还没发生」。

    计数器要进指标，`None` 会让「这一轮没跑」与「还没统计」在聚合时分不开。`stop_reason`
    是例外——它是枚举，没有 0 这个取值，所以必须显式给出（缺省反而会让「忘了设」变成
    一个看起来正常的默认值）。
    """
    summary = LoopSummary(stop_reason=LoopStop.STOPPED)
    assert summary.rounds == 0
    assert summary.claimed == 0
    assert summary.reclaimed == 0
    assert summary.sleeps == ()
    assert summary.unhandled == ()
    assert summary.error is None


def _sentinel_factory() -> Session:  # pragma: no cover - 只比 identity，从不调用
    raise AssertionError("循环不该自己开连接")
