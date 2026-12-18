"""常驻 worker 循环：回收 -> 推进一步 -> 按结果定间隔。

`runner.run_once` 刻意只做一步，`settle.reclaim_stale` 刻意只扫一次——**把两者接成常驻循环是
本模块唯一的工作**，也是「进程崩过的任务能自己回来」这条链真正闭合的地方：
`claim_next_jobs` 只认 pending，所以没有周期回收，一条 running 的尸体就永远留在库里。

六条口径，改之前先读：

1. **一轮只读一次时钟**，读到的 `moment` 同时喂给回收、领取与结算。分两次读，同一轮里就可能
   出现「按 A 时刻判定某行租约已过期，却按 B 时刻给它盖上新的 `locked_at`」——租期被自己刚写
   的值抹平，而且全程零报错。`tests/test_workers_loop.py::test_the_clock_is_read_once_per_round`
   按调用次数钉住这一条（构造期不探测时钟，就是为了那个数能被数出来）。
2. **回收的节奏与租期成比例**（比例写在 `RECLAIM_CADENCE_TO_LEASE_RATIO`，
   默认值与**注入值**都要过 `_require_reclaim_cadence`）。启动第一轮立刻扫：重启最常见的
   场景就是「上次崩了」，等一个周期等于把所有积压任务再压 60 秒。但**不是每轮都扫**——
   回收那条谓词带 filesort（实测 `locked_at` 上没索引，代价与当前 running 行数成正比），
   把它放进每条任务的延迟路径不划算。
3. **空转才睡轮询间隔，且睡之前先交出事务**。写成「每轮都睡」的话，一次导入 5000 条要按 5000 x
   间隔才排空：队列看着健康，吞吐被一个与负载无关的常数钉死。反过来，队里没东西时必须睡——
   不睡就是「队列越闲敲库越狠」的忙等，监控上看着像负载高，其实是自己把自己的池占满。
   睡之前先确认「还有下一轮」：被 stop 打断是常驻进程最常见的退出方式，不该每次都白等一个
   间隔（那也是 shutdown 的延迟上界，入口脚本要真快就把 `sleeper` 换成 `Event.wait`）。
   **另一件睡之前要做的事是 `_end_round_transaction`**：空手一轮时 `run_once` 刻意不提交（没有 job
   可结算），于是领取那句 `SELECT … FOR UPDATE SKIP LOCKED` 开的事务还挂着——InnoDB 在「扫到 0 行」
   时照样给 supremum 伪记录加 X 锁，而那把锁正挡着 `ingest_job` 的 INSERT。带着它睡就是**拿队列的
   空转期去阻塞受理端点**：用户点上传要等满 `innodb_lock_wait_timeout` 才拿到 1205，接口回 500。
   SQLite 没有间隙锁，这一族在替身级结构上不可见，所以由真库用例
   `tests/test_worker_idle_lock_mysql.py` 钉；与第 4 条**共用同一个调用点**，不是一个「丢写入」
   加一个「交事务」。
4. **`AppError` 不算基础设施故障**。`LeaseLostError` 穿过 `run_once` 是常规竞争结果（行被回收器
   判给了别人），把它计入故障预算，一个长任务密集的队列就会把 worker 判死重启。但两种都必须
   **先回滚**：`run_once` 让那些异常原样穿出，handler 半途的写入还挂在事务里，不回滚就会在下一轮
   的 claim 里被 flush 出去——我们替别人正在跑的那一行改写了持有者。回滚走 `_end_round_transaction`，
   整层只有那一个 `session.rollback()` 调用点（配额由
   `test_only_the_step_driver_opens_a_transaction` 按数量钉住）。
5. **故障预算数的是连续值**，一次跑成的轮次清零它。按累计算，一台跑了一整天、只抖过三次的
   worker 会被判死——而抖动本来就该由退避吸收。
6. **不注册信号、不 `sys.exit`、不打日志**。`signal.signal` 是进程全局的且只能在主线程装；
   退出码与日志目的地是入口脚本的决定。这一层的出口只有一个返回值：`LoopSummary`。
   `worker_id` 用 `os.getpid()`、`should_stop` 用 SIGTERM 翻起来的 Event——那些写在入口，不写在这里。

**提交点在这里比 `run_once` 多一处，且只多 reclaim 那一条**：`reclaim_stale` 是全局维护动作，
不在「推进一条 job」的原子单位里（见 `__init__.py` 决定 3），它写完只 flush，落库必须由本模块
负责。原样搬到调用方的 unit of work 里就等于「回收要等下一条任务的结算才生效」，而队里可能
根本没有下一条。反向的那一侧只有一个 rollback 调用点（`_end_round_transaction`），但它的**调用方
是三支而不两支**——两支失败加一支空手；把空手那一支漏掉，形状不是崩溃而是「上传等满锁超时」。

能测到哪一步要说清：本模块在 SQLite 上跑的是**顺序语义**（节奏、计数、回滚、退出原因），
注入的 clock / sleeper 让这些都变成确定的。「两个常驻 worker 同时跑」不属于这个能力范围——
那要真 MySQL 的 `FOR UPDATE SKIP LOCKED`，见 `tests/test_workers_claim_mysql.py`。
「空手一轮会不会挡住 `ingest_job` 的 INSERT」同样超出 SQLite 的能力（它没有间隙锁），
那一格在 `tests/test_worker_idle_lock_mysql.py`。
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum

from sqlalchemy.orm import Session

from ..db.models.common import utc_now
from ..db.models.enums import JobKind
from ..db.models.job import CLAIM_TIMEOUT_SECONDS
from .checks import (
    require_limit,
    require_naive_utc,
    require_positive_id,
    require_seconds,
    require_worker_id,
)
from .claim import CLAIM_BATCH_LIMIT
from .errors import AppError
from .heartbeat import SessionFactory
from .runner import RUN_ONCE_BATCH, JobHandler, run_once, unhandled_kinds
from .settle import reclaim_stale

__all__ = [
    "RECLAIM_CADENCE_TO_LEASE_RATIO",
    "WORKER_FAILURE_BACKOFF_SECONDS",
    "WORKER_IDLE_POLL_SECONDS",
    "WORKER_MAX_CONSECUTIVE_FAILURES",
    "WORKER_RECLAIM_EVERY_SECONDS",
    "LoopStop",
    "LoopSummary",
    "run_worker",
]

WORKER_IDLE_POLL_SECONDS = 5.0
"""空转时多久再看一眼队列。5 秒是「用户点完导入到 worker 开始干活」的可接受延迟上界，
再小就是拿队列表当轮询靶子，再大用户会觉得「没反应」。"""

WORKER_RECLAIM_EVERY_SECONDS = 60.0
"""多久扫一次过期租约。必须是 `CLAIM_TIMEOUT_SECONDS` 的几分之一（`_require_reclaim_cadence`
在构造期挡，注入值也挡）：比租期慢，崩溃的任务要多等「租期 + 一个扫描周期」才能回来。"""

WORKER_FAILURE_BACKOFF_SECONDS = 2.0
"""一次**轮级**故障之后的短暂停顿，与 job 的退避（`backoff.next_run_after`）无关。

它挡的是「数据库刚炸、下一轮的 claim 立刻再炸一次」这种把一次故障变成每秒几百次的循环。
取 2 秒而不是复用 job 退避的 5 秒：轮级故障影响的是这个进程接下来的所有工作，等得越久
积压越多，而 job 那一层的重试预算本来就会替它把关持续性故障。
"""

WORKER_MAX_CONSECUTIVE_FAILURES = 5
"""连续几条轮级故障就退出，把判定权交回部署侧（重启、换实例、报警）。

**不自动恢复**是刻意的：库真的不通时，原地继续跑只会把同一句报错刷满日志；而重启至少会
重新走一遍就绪探针与配置加载。>1 的理由见模块 docstring 第 5 条。
"""


class LoopStop(StrEnum):
    """循环为什么结束。三种都是**正常退出**，区别在运维该怎么读：

    - `STOPPED`：外面要我退出（SIGTERM、`max_rounds` 之外的人为停止）。健康。
    - `ROUNDS_EXHAUSTED`：跑够了约定的轮数。一次性维护跑批与测试走这一条。健康。
    - `FAILURES_EXHAUSTED`：连续故障到上限。**不健康**，`summary.error` 里有最后那条异常，
      入口脚本应当据此给一个非零退出码，而不是假装善终。
    """

    STOPPED = "stopped"
    ROUNDS_EXHAUSTED = "rounds_exhausted"
    FAILURES_EXHAUSTED = "failures_exhausted"


@dataclass(frozen=True, slots=True)
class LoopSummary:
    """一个常驻 worker 停止后的账目。计数一律从 0 起、不用 None 表示「还没发生」。

    这些数要能直接进日志与指标，所以字段全是标量或 tuple（与 `ReclaimResult` 同一口径：
    确定性靠纯返回元组）。每个数各答一个运维问题，合成一个 bool 就一个都答不上：

    - `rounds` / `sleeps`：跑了多少轮、其中哪几轮是空转。`rounds` 大而 `claimed` 为 0 就是
      「队在饿着」，`sleeps` 全等于轮询间隔则说明这一路从没拿到过活。
    - `claimed / succeeded / failed`：job 的落点。`failed` 是**结算成失败**的任务（handler 抛异常
      或没有 handler），它是常规结果，不占故障预算。
    - `reclaimed`：被回收器退回或判死的行数。非零就意味着有 worker 没善终，
      是排查误回收的第一手线索。
    - `aborted` / `failures`：轮级中断分成两类——`aborted` 是 `AppError`（易主、状态冲突，
      别人的行为，不算这台机器的毛病），`failures` 是基础设施异常（连不上、flush 炸）。
      只有后者烧预算。
    - `last_failure`：最后那条轮级故障的文本。计数只说「坏过几次」，运维要的是「坏成什么样」。
      traceback 不在这里（列宽与日志格式都不属于这一层），`error` 那个异常对象带着它。
    - `error`：**让循环放弃**的那条异常，只在 `FAILURES_EXHAUSTED` 时非空。抖过但恢复了就是
      None——「进程最终是怎么停的」与「它坏过没有」是两个问题，别用一个字段答两个。
    - `unhandled`：全系统枚举里没人注册 handler 的 kind。不点名就会长成「某类任务永远 pending」
      的静默缺口（见 `runner.unhandled_kinds`）。
    """

    stop_reason: LoopStop
    rounds: int = 0
    claimed: int = 0
    succeeded: int = 0
    failed: int = 0
    reclaimed: int = 0
    aborted: int = 0
    failures: int = 0
    last_failure: str | None = None
    sleeps: tuple[float, ...] = ()
    unhandled: tuple[JobKind, ...] = ()
    error: BaseException | None = None


@dataclass(slots=True)
class _Tally:
    """循环内部的可变计数。交给调用方时换成 frozen 的 `LoopSummary`。

    公开类型不可变、私有累加器可变，这一分工比「八个局部变量加来加去」更难写错：
    `failures` 与 `aborted` 混成一个数的代价是——故障预算会把「别人抢走了我的行」算成
    这台机器坏了，于是 worker 在健康负载下重启风暴。
    """

    rounds: int = 0
    claimed: int = 0
    succeeded: int = 0
    failed: int = 0
    reclaimed: int = 0
    aborted: int = 0
    failures: int = 0
    last_failure: str | None = None
    sleeps: list[float] = field(default_factory=list)

    def as_summary(
        self, stop_reason: LoopStop, unhandled: tuple[JobKind, ...], error: BaseException | None
    ) -> LoopSummary:
        return LoopSummary(
            stop_reason=stop_reason,
            rounds=self.rounds,
            claimed=self.claimed,
            succeeded=self.succeeded,
            failed=self.failed,
            reclaimed=self.reclaimed,
            aborted=self.aborted,
            failures=self.failures,
            last_failure=self.last_failure,
            sleeps=tuple(self.sleeps),
            unhandled=unhandled,
            error=error,
        )


def _never_stop() -> bool:
    """默认「一直跑」。停止条件是入口脚本的职责，见模块 docstring 第 6 条。"""
    return False


def _require_handlers(handlers: object) -> Mapping[JobKind, JobHandler]:
    """非空、且每个值可调用。

    空 mapping 不是「什么都不干」而是**永远空转**：`run_once` 的 `kinds` 取的是键集，
    于是它一条也领不到，队列全在 pending 里烂掉，而进程看起来完全健康。让它在构造期就报。
    """
    if not isinstance(handlers, Mapping) or not handlers:
        raise ValueError(f"handlers 必须是非空的 kind -> handler 映射（收到 {handlers!r}）")
    for kind, handler in handlers.items():
        if not isinstance(kind, JobKind):
            raise ValueError(f"handlers 的键必须是 JobKind（收到 {kind!r}）")
        if not callable(handler):
            raise ValueError(f"kind {kind} 的 handler 不可调用（收到 {handler!r}）")
    return handlers


def _require_optional_rounds(value: object) -> int | None:
    """`max_rounds=None` 表示真正常驻（不检查轮数），给了就必须是正整数。

    这里不能用「缺省即 None」以外的哨件：0 与负数在 `while rounds < max_rounds` 里都长成
    「一轮都不跑」，与调用方以为的「不限制」正好相反，而且不报错。
    """
    if value is None:
        return None
    return require_positive_id("max_rounds", value)


#: 回收间隔与租期的最小比例：扫得比租期慢，崩溃的任务要多等「租期 + 一个扫描周期」才能回来。
#: 取 5 而不是 2 是给「连续丢掉两三拍」留余量，同时让默认 60s 远落在安全侧。
RECLAIM_CADENCE_TO_LEASE_RATIO = 5


def _require_reclaim_cadence(seconds: float) -> float:
    """`reclaim_every_seconds` 必须被租期兜着，比例口径与模块 docstring 第 2 条同源。

    这里真的比一次，而不是只让用例钉默认值：`reclaim_every_seconds` 是可注入的旋钮，
    运维传一个比租期还慢的值，得到的形状与「回收器根本没跑」完全一样——running 的行不动、
    pending 的行不动、日志安静，只是崩溃过的任务要等两倍租期以上才可能回来。
    报错点名**两个**该改的地方（间隔与 `CLAIM_TIMEOUT_SECONDS`），只说「间隔太大」等于让
    运维去调一个本来就不该动的模型常量。
    """
    if seconds * RECLAIM_CADENCE_TO_LEASE_RATIO > CLAIM_TIMEOUT_SECONDS:
        raise ValueError(
            f"reclaim_every_seconds={seconds} 相对租期太慢："
            f"{RECLAIM_CADENCE_TO_LEASE_RATIO} 个扫描周期已超过 CLAIM_TIMEOUT_SECONDS"
            f"（{CLAIM_TIMEOUT_SECONDS}）。要么调小 reclaim_every_seconds，"
            "要么先改租期再改节奏"
        )
    return seconds


def run_worker(
    session: Session,
    *,
    worker_id: str,
    handlers: Mapping[JobKind, JobHandler],
    clock: Callable[[], datetime] = utc_now,
    sleeper: Callable[[float], None] = time.sleep,
    should_stop: Callable[[], bool] = _never_stop,
    limit: int = RUN_ONCE_BATCH,
    reclaim_limit: int = CLAIM_BATCH_LIMIT,
    idle_poll_seconds: float = WORKER_IDLE_POLL_SECONDS,
    reclaim_every_seconds: float = WORKER_RECLAIM_EVERY_SECONDS,
    failure_backoff_seconds: float = WORKER_FAILURE_BACKOFF_SECONDS,
    max_consecutive_failures: int = WORKER_MAX_CONSECUTIVE_FAILURES,
    max_rounds: int | None = None,
    heartbeat_session_factory: SessionFactory | None = None,
) -> LoopSummary:
    """跑到 `should_stop()` 为真、跑满 `max_rounds`，或连续故障烧掉预算为止。返回账目。

    入参全部关键字且带默认值，是为了让入口脚本只写它真正想调的那几个；对间隔与预算的校验
    早于任何取连接（见 `checks`）——坏配置的报错形状应该是「这个参数不对」，而不是
    「连上了库然后什么都没做」，后者与连不上库无法区分。

    `sleeper` 默认是 `time.sleep`：那意味着被 stop 打断时最多还要等一个间隔。真要做到秒级退出，
    入口脚本传一个 `threading.Event.wait` 的包装进来（信号处理里 set 那个 Event 即可），
    本模块不自己发明第二套停止通道。

    `heartbeat_session_factory` 原样转给 `run_once`，循环不自己开第二条心跳路径。打开它之前
    先读 `heartbeat.py` 的两条取舍——尤其「挂了不再由租约兜底」：常驻 worker 配上没有 deadline
    的 handler，会把「卡死一行 900 秒后被捞回来」换成「它永远卡在那儿且看起来活着」。
    """
    holder = require_worker_id(worker_id)
    registered = _require_handlers(handlers)
    poll = require_seconds(idle_poll_seconds, "idle_poll_seconds")
    reclaim_every = _require_reclaim_cadence(
        require_seconds(reclaim_every_seconds, "reclaim_every_seconds")
    )
    backoff = require_seconds(failure_backoff_seconds, "failure_backoff_seconds")
    budget = require_positive_id("max_consecutive_failures", max_consecutive_failures)
    batch = require_limit(limit, "limit")
    reclaim_batch = require_limit(reclaim_limit, "reclaim_limit")
    rounds_cap = _require_optional_rounds(max_rounds)
    unhandled = unhandled_kinds(registered)

    tally = _Tally()
    next_reclaim: datetime | None = None
    streak = 0

    while True:
        if should_stop():
            return tally.as_summary(LoopStop.STOPPED, unhandled, None)
        if rounds_cap is not None and tally.rounds >= rounds_cap:
            return tally.as_summary(LoopStop.ROUNDS_EXHAUSTED, unhandled, None)

        moment = require_naive_utc(clock(), "clock")
        tally.rounds += 1
        # 本轮有没有真的领到活，靠 claimed 的差值判——不能用 `rounds > 0`，那永远为真
        claimed_before = tally.claimed
        due = next_reclaim is None or moment >= next_reclaim
        if due:
            # 下一刻度在这里推进，不交给 _run_round：谁读时钟谁维护节奏
            next_reclaim = moment + timedelta(seconds=reclaim_every)

        try:
            _run_round(
                session,
                tally=tally,
                moment=moment,
                due=due,
                worker_id=holder,
                handlers=registered,
                limit=batch,
                reclaim_limit=reclaim_batch,
                heartbeat_session_factory=heartbeat_session_factory,
            )
        except AppError:
            # 易主 / 状态冲突是**别人的行为**：回滚丢掉半途写入，但不烧预算、不退避
            _end_round_transaction(session)
            tally.aborted += 1
            continue
        except Exception as exc:
            _end_round_transaction(session)
            tally.failures += 1
            tally.last_failure = f"{type(exc).__name__}: {exc}"
            streak += 1
            if streak >= budget:
                return tally.as_summary(LoopStop.FAILURES_EXHAUSTED, unhandled, exc)
            if _keeps_going(should_stop, tally.rounds, rounds_cap):
                tally.sleeps.append(backoff)
                sleeper(backoff)
            continue

        streak = 0
        if tally.claimed == claimed_before:
            # 空手一轮：`run_once` 没提交（它没有 job 可结算），领取那句加锁读留下的事务还在。
            # 先交出它再决定睡不睡——顺序反过来就是把 supremum 上的 X 锁挂满一个轮询间隔，
            # 而那段间隔里受理端点的 `INSERT INTO ingest_job` 只能等锁（模块 docstring 第 3 条）。
            _end_round_transaction(session)
            if _keeps_going(should_stop, tally.rounds, rounds_cap):
                # 空手而归才轮询；有活就立刻进下一轮（模块 docstring 第 3 条）
                tally.sleeps.append(poll)
                sleeper(poll)


def _run_round(
    session: Session,
    *,
    tally: _Tally,
    moment: datetime,
    due: bool,
    worker_id: str,
    handlers: Mapping[JobKind, JobHandler],
    limit: int,
    reclaim_limit: int,
    heartbeat_session_factory: SessionFactory | None,
) -> None:
    """一轮：到点就回收（并自己提交），然后推进一步。异常原样给调用方去分类。

    节奏判据由调用方算好传进来（`due`），下一刻度也在调用方推进——`next_reclaim` 在这里改不动
    主循环的那份，塞一个可变状态进「一轮」反而看不出谁在维护它。时钟往回走时 `due` 只会一直不
    成立，回收就此停摆；那是注入过去时刻的调用方的 bug，与 `renew` 的时钟方向守卫同族。
    """
    if due:
        tally.reclaimed += reclaim_stale(session, now=moment, limit=reclaim_limit).total
        # 回收不在 `run_once` 的提交范围里：它是全局维护动作，账目与原子单位都不同
        session.commit()
    results = run_once(
        session,
        worker_id=worker_id,
        now=moment,
        handlers=handlers,
        limit=limit,
        heartbeat_session_factory=heartbeat_session_factory,
    )
    tally.claimed += len(results)
    tally.succeeded += sum(1 for result in results if result.succeeded)
    tally.failed += sum(1 for result in results if not result.succeeded)


def _end_round_transaction(session: Session) -> None:
    """交出这一轮剩下的事务。整层唯一的 `session.rollback()` 调用点，**三个分支共用**。

    两支是失败：一次失败的 flush 会把 Session 标成「必须 rollback」，留着它下一轮每条语句都抛
    `PendingRollbackError`——于是「一次抖动」变成「这台 worker 从此废掉」；而 `run_once` 让半途
    写入原样挂在事务里，不滚就会被下一轮的 claim flush 出去，替别人正在跑的那一行改写持有者。
    第三支是空手：它没有写入可丢，需要丢的是**领取那句加锁读开出来的事务**——不滚就把 supremum
    上的 X 锁带进睡眠，睡多久就挡多久 `ingest_job` 的 INSERT。

    三种意图共用一个调用点是刻意的：合起来才让「整层唯一的 rollback」这句口径仍然成立，
    配额也因此不必抬到 2（`test_only_the_step_driver_opens_a_transaction` 按数量钉）。
    """
    session.rollback()


def _keeps_going(should_stop: Callable[[], bool], rounds: int, rounds_cap: int | None) -> bool:
    """睡之前确认还有下一轮。被 stop 打断或已跑到上界时不该再等一个间隔。"""
    if should_stop():
        return False
    return rounds_cap is None or rounds < rounds_cap
