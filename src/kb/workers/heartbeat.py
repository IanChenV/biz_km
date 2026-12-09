"""租约心跳：另一条连接、自己提交、与 handler 并行跑的续租线程。

它要消除的形态很具体（`claim.renew` 的旧注释记的就是这个）：`renew` 用的是 worker 自己的
Session，而 `runner.run_once` 把「handler 的业务写入 + 结算」圈在**一个事务里、跑完才提交**。
于是 handler 中途写的 `locked_at` 在 job 结束前对别的连接根本不可见，`reclaim_stale` 照旧按
领取那一刻判过期——一条要跑 20 分钟的 embed 会被当成「worker 死了」反复抢走，而
`attempts` 挂在领取上，抢三次就烧掉三次重试预算。所以「独立连接 + 自己提交」不是风格偏好，
是心跳有没有用的分水岭；能同时满足两者的形状只剩一个：**另开 Session 的后台线程**。

三条会写错的口径，改之前先读：

1. **每拍一个新 Session**，不是一条长连接用到底。共用一条就等于把「独立」重新变成「共享」：
   池里长期占着一条连接，而 identity map 会把上一拍的副本留在内存里——`renew` 已经因此
   错过一次易主（见 `claim.py` 里 `session.get` 那段实测）。
2. **第一拍立刻打**，不等一个间隔。理由不是快，是早失败：如果这条连接根本连不上库，
   现在就知道，而不是等满 300 秒后才发现租约早就被回收了。
3. **停与不停按永久性分诊，不按「出没出异常」。** 三种形状三个答案：`renew` 返回 False 是终局
   判定（行不存在 / 不是我的 / 已结算），停；`ValueError` 族（时钟回拨、时钟带时区、入参坏）
   是调用方的 bug，下一拍的输入一模一样，所以也停——继续敲只是把续租做成压测；其余异常只是抖动，
   把它当「租约没了」会把**进程还活着**的任务交给回收器判死，那正是本轮要消除的误回收，所以不停。
   两个方向各有一条用例（`test_a_failing_tick_is_recorded_and_the_loop_keeps_trying` /
   `test_a_shape_error_stops_the_loop_instead_of_hammering_the_db`），只测一边挡不住分诊写反。

**能证到哪一步（2026-12-08 本机实测，不是推断）**：文件库 + 默认 `QueuePool` 下同进程两个
Session 是两条物理连接，心跳提交后第三条连接立刻读得到，所以「独立连接 + 提交即可见」这一维
在 SQLite 上可测（`tests/test_workers_heartbeat.py`）。而门禁用的内存库 `sqlite://` 是
`SingletonThreadPool`：同线程两个 Session 共用一条连接（心跳的 `commit()` 会把调用方未提交的
业务写入一起落掉，正是它必须避免的事），换个线程则拿到一个空库（实测 `no such table`）。
**这就是工厂由调用方传入、不从 `session.get_bind()` 自己造的原因**——后者在门禁里全绿、
在生产里悄悄续不上。「handler 正在写业务表时心跳照常续租」SQLite 证不了（库级写锁，实测另一
条连接持有未提交的写时本线程 UPDATE 等满 5.22 秒后报 `database is locked`），MySQL 的行锁 +
MVCC 下才成立，那条在 `tests/test_workers_claim_mysql.py`。

`interval_seconds` 与 `join_timeout_seconds` 的「有限正秒数」判据住在 `checks.require_seconds`，
与 `loop.py` 的轮询 / 回收 / 退避间隔共用同一份——两个 NaN 各写一次判据迟早分叉。

两个新引入的取舍要认账：

- **挂了不再由租约兜底。** 以前「handler 挂死但进程还活着」的上界是 `CLAIM_TIMEOUT_SECONDS`
  ——租约到点被回收。开了心跳，那一行会一直新鲜，挂死的任务可以无限期占着。上界挪到
  handler **自己的超时**（LLM 走 `llm_total_budget_seconds`，embedding 与 HTTP 同理），
  所以「没有超时就没有心跳」不是矛盾句而是前置条件：handler 不带 deadline 时别开心跳。
- **两个时钟在写同一列。** `run_once` 的 `now` 由调用方注入，心跳用的是 `clock`（默认
  `utc_now`）。生产里两者是同一个墙上时钟；测试与任何「注入过去时刻」的调用方会让两者分叉。
  防线在 `claim.renew`：`_require_clock_moves_forward` 拒绝把 `locked_at` 写旧（相等放过），
  抛 `ValueError`。本模块据此把那种失败分诊成**永久**并停线程——于是「租约被回拨」变成
  「心跳提前收摊 + 一行 `failures`」，而不是「正在跑的行被回收器抢走」。
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from types import TracebackType

from sqlalchemy.orm import Session

from ..db.models.common import utc_now
from ..db.models.job import CLAIM_TIMEOUT_SECONDS
from .checks import (
    require_naive_utc,
    require_positive_id,
    require_seconds,
    require_worker_id,
)
from .claim import ClaimedJob, renew

__all__ = [
    "HEARTBEAT_FAILURE_HISTORY_LIMIT",
    "HEARTBEAT_JOIN_TIMEOUT_SECONDS",
    "LEASE_HEARTBEAT_INTERVAL_SECONDS",
    "HeartbeatReport",
    "Lease",
    "LeaseHeartbeat",
    "NullHeartbeat",
    "SessionFactory",
    "open_lease",
]

LEASE_HEARTBEAT_INTERVAL_SECONDS = CLAIM_TIMEOUT_SECONDS // 3
"""两拍之间等多久。**由租期算出来，不留第二个字面量**：写死 300 的话改租期的人只会改
`CLAIM_TIMEOUT_SECONDS`，心跳从此按旧租期的比例敲库，偏慢就误回收、偏快就多打 UPDATE，
两种都不报错。取三分之一是「允许连续丢掉两拍」——第三次还没到，回收就已经判死了。"""

#: 失败记录条数上限。不设上限，一条永远连不上的库会让心跳把内存吃光
HEARTBEAT_FAILURE_HISTORY_LIMIT = 8

#: `stop()` 等线程退出的上限（秒）
HEARTBEAT_JOIN_TIMEOUT_SECONDS = 10.0
"""比 pysqlite 默认的 busy timeout（实测 5 秒）长，所以 SQLite 上等锁的那一拍通常能在窗口内
回来；比 MySQL 默认的 `innodb_lock_wait_timeout`（50 秒）短得多——真库上撞锁时我们选择如实
报告「没停下来」，而不是把结算拖满 50 秒。"""

#: 溢出时的最后一条记录。文案里的「后续失败不再逐条记录」是用例钉住的字符串，改要同时改测试
_TRUNCATION_NOTE = "…后续失败不再逐条记录（累计 {count} 次，最后一条：{last}）"


SessionFactory = Callable[[], Session]
"""每拍用来换一条独立连接的工厂。**不是**一个现成的 Session：给它 Session 就等于共享连接。"""


@dataclass(frozen=True, slots=True)
class HeartbeatReport:
    """一条心跳跑完之后的账目。随 `JobRunResult` 交给调用方去记日志与判读。

    四个数各自回答一个运维问题，混成一个 bool 就都答不上：

    - `renewals`：续上了几次。为 0 说明「压根没续」——工厂配错、时钟被拒、连接不通都在这一类。
    - `lost`：是否中途发现已不是持有者。为 True 时**这一条 job 的结果不该被采纳**，
      结算会抛 `LeaseLostError`，而这里给的是「为什么抛」的前因。
    - `failures`：拍与拍之间的异常文本（有上限，见 `_TRUNCATION_NOTE`）。非空但 `lost` 为
      False 表示「悬空过一段时间」，是排查误回收时的第一手线索。类型名在文本里，所以判读要看着
      它：`ValueError` 打头说明心跳**已因形状错提前停**（那一拍之后不再敲库），其余类型才是抖动。
    - `stopped`：线程是否在 join 时限内真退出。False 意味着后面可能**还有一拍在写**
      `locked_at`，而结算已经在路上——那是本模块最需要被看见的一种不干净。
    - `started`：`start()` 是否被调用过。用来区分「没开心跳」与「开了但一拍都没打成」。
    """

    renewals: int
    lost: bool
    failures: tuple[str, ...]
    stopped: bool
    started: bool


class LeaseHeartbeat:
    """替一条已领取的 job 续租，直到 `stop()`。

    构造期就校验（job_id / worker_id / interval），**且不会碰工厂**：参数错要在开连接之前
    报，否则坏配置的表现是「连上一条库然后什么都不做」，与连不上无法区分。
    """

    def __init__(
        self,
        session_factory: SessionFactory,
        *,
        job_id: int,
        worker_id: str,
        interval_seconds: float = LEASE_HEARTBEAT_INTERVAL_SECONDS,
        clock: Callable[[], datetime] = utc_now,
        join_timeout_seconds: float = HEARTBEAT_JOIN_TIMEOUT_SECONDS,
    ) -> None:
        self._job_id = require_positive_id("job_id", job_id)
        self._worker_id = require_worker_id(worker_id)
        self._interval = require_seconds(interval_seconds, "interval_seconds")
        self._join_timeout = require_seconds(join_timeout_seconds, "join_timeout_seconds")
        self._factory = session_factory
        self._clock = clock
        # 计数器被两条线程读写：主线程 snapshot()/stop()，心跳线程 tick()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._started = False
        self._renewals = 0
        self._failures: list[str] = []
        self._failure_count = 0
        self._lost = False
        self._final: HeartbeatReport | None = None

    # 刻意不给 `worker_id` / `interval_seconds` 开只读属性：`snapshot()` 已经给出全部账目，
    # 而持有者与间隔**唯一的消费点**是它自己打的每一拍。多两个没人读的属性就是多两处
    # 「改错了也不会红」的死表面——归一化是否生效，判据是 `tick()` 续没续上，不是它长得对不对。

    @property
    def report(self) -> HeartbeatReport | None:
        """`stop()` 之后给出的账目；还没停就是 None。

        `runner` 只在 `with` 块结束后读它，而那个顺序正是「结算前先停线程」的落点。
        """
        return self._final

    def tick(self) -> bool:
        """同步打一拍：新连接 -> `renew` -> 提交。返回是否续上，异常原样给调用方。

        时钟**先于**连接读：tz-aware 的时钟值是调用方的 bug，不该为它付一次连接，
        更不该让 `renew` 收到一个类型都不对的时间去报一个不相干的错。
        """
        moment = require_naive_utc(self._clock(), "clock")
        with self._factory() as session:
            held = renew(session, job_id=self._job_id, worker_id=self._worker_id, now=moment)
            session.commit()
        with self._lock:
            if held:
                self._renewals += 1
            else:
                self._lost = True
        return held

    def start(self) -> None:
        """起线程。**只能起一次**：两个续租者写同一行时，`renewals` 这个共享计数再也对不上
        任何一个线程的行为，而这本模块存在的意义就是让那个数可解释。
        """
        with self._lock:
            if self._thread is not None:
                raise RuntimeError(
                    f"LeaseHeartbeat 已经启动（job {self._job_id}）；"
                    "要重跑请新造一个，不要复用已停下的实例"
                )
            thread = threading.Thread(
                # daemon：心跳不该拖住进程退出——信号到达时正卡在某一拍上的话，
                # 非 daemon 会让 shutdown 多等一个 join 时限。代价是退出瞬间可能有一拍在飞，
                # 那条租约会在到期后被回收，这正是租约本来该干的事。
                target=self._loop,
                name=f"LeaseHeartbeat-{self._job_id}",
                daemon=True,
            )
            self._thread = thread
            self._started = True
        thread.start()

    def stop(self) -> HeartbeatReport:
        """发停止信号并等线程退出。没 start 过也返回账目而不是抛错——`run_once` 的失败分支
        可能只构造未启动（工厂在 start 之前抛），那里同样要结算。
        """
        self._stop.set()
        with self._lock:
            thread = self._thread
        # join 在锁外：那一拍正等着同一把锁写计数，锁内 join 就是拿 join 时限赌一次死锁
        if thread is not None:
            thread.join(self._join_timeout)
        with self._lock:
            report = self._snapshot_locked()
            self._final = report
        return report

    def snapshot(self) -> HeartbeatReport:
        """跑动中的账目副本（frozen dataclass，元组，不暴露内部 list）。"""
        with self._lock:
            return self._snapshot_locked()

    def _snapshot_locked(self) -> HeartbeatReport:
        thread = self._thread
        return HeartbeatReport(
            renewals=self._renewals,
            lost=self._lost,
            failures=tuple(self._failures),
            stopped=thread is None or not thread.is_alive(),
            started=self._started,
        )

    def __enter__(self) -> LeaseHeartbeat:
        self.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        # 返回 None 而不是 True：handler 的异常必须原样穿过，心跳不该吞掉任何东西
        self.stop()

    def _loop(self) -> None:
        while not self._stop.is_set():
            if not self._beat():
                return
            if self._stop.wait(self._interval):
                return

    def _beat(self) -> bool:
        """一拍，返回「是否还要继续」。分诊看的是**永久性**，不是「有没有出异常」。

        - `ValueError` 族 = 形状 / 时钟错（`checks.require_*` 与 `renew` 的方向守卫都走这一族）。
          下一拍的输入一模一样，它不会自愈；继续敲等于把续租做成对 `ingest_job` 的压测，而账目里
          只剩一串重复文本。所以**留痕之后停线程**：租约不再被推前，那一行回到「到期由
          `reclaim_stale` 捞回」这个旧兜底——也就是心跳压根没开时的行为，严格更安全的一侧。
        - 其余异常 = 抖动（连不上、撞锁、驱动层报错）。把它当「租约没了」会自己制造本轮要消除的
          误回收，所以只记账、继续敲。理由见模块 docstring 第 3 条。

        丢行不经过这里：`renew` 返回 False 本身就是终局判定。
        """
        try:
            return self.tick()
        except ValueError as exc:
            # 必须排在 `except Exception` 之前，否则永远进不来。
            # 判据成立的前提是「库侧的坏不到 ValueError 这一族」：2026-12-09 逐个查过
            # `sqlalchemy.exc`（SQLAlchemyError / DBAPIError / StatementError / OperationalError /
            # InterfaceError / ProgrammingError / DisconnectionError / TimeoutError）、
            # `sqlite3` 与 `pymysql.err` 的整套 DBAPI 异常，`issubclass(x, ValueError)` 全为 False。
            # 所以这一支不会把一次抖动误判成坏配置；真误判了，代价也只是心跳早停，由租约兜住。
            self._record_failure(exc)
            return False
        except Exception as exc:
            self._record_failure(exc)
            return True

    def _record_failure(self, exc: BaseException) -> None:
        with self._lock:
            self._failure_count += 1
            text = f"{type(exc).__name__}: {exc}"
            if len(self._failures) < HEARTBEAT_FAILURE_HISTORY_LIMIT - 1:
                self._failures.append(text)
            else:
                # 溢出后最后一个槽固定放「截断声明」，而不是悄悄丢掉记录：
                # 只留 8 条而不说「此后还有」，运维读到的是「只坏了 8 次」，与实际坏多久无关
                self._failures[:] = self._failures[: HEARTBEAT_FAILURE_HISTORY_LIMIT - 1]
                self._failures.append(_TRUNCATION_NOTE.format(count=self._failure_count, last=text))


class NullHeartbeat:
    """没开心跳时的替身：与 `LeaseHeartbeat` 同形，什么都不做。

    有它是因为 `runner._run_one` 要在**两处**读账目（成功与异常分支）。写成
    `beat.report if beat is not None else None` 就会有两份可能分叉的判空——而漏掉一处
    的形态是「失败时不带心跳账目」，恰好是最需要它的那次。
    """

    def __enter__(self) -> NullHeartbeat:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        return None

    @property
    def report(self) -> HeartbeatReport | None:
        return None


Lease = LeaseHeartbeat | NullHeartbeat
"""`with` 之后能读 `.report` 的那两类。"""


def open_lease(session_factory: SessionFactory | None, *, job: ClaimedJob) -> Lease:
    """按领取快照造心跳；没给工厂就造替身。

    `worker_id` 取 `job.worker_id` 而不是调用方再传一次：续租的持有者必须与**领取那一刻**
    一致。传进来另一个串就等于替别人续租，而 `renew` 的持有者校验正是为挡这个而存在。
    """
    if session_factory is None:
        return NullHeartbeat()
    return LeaseHeartbeat(
        session_factory,
        job_id=job.job_id,
        worker_id=job.worker_id,
    )
