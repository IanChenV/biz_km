r"""空转的 worker 会不会挡住受理端点——真 MySQL 8.4 上的读数（默认 skip）。

    RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=13348 MYSQL_USER=kb \
      MYSQL_PASSWORD=xxx MYSQL_DATABASE=kb \
      uv run pytest tests/test_worker_idle_lock_mysql.py -q --no-cov

补的是 `workers/loop.py` 第 3 条后半句那一族：空手一轮时 `run_once` 刻意不提交（没有 job 可
结算），于是领取那句 `SELECT … FOR UPDATE SKIP LOCKED` 开出来的事务还挂着。**InnoDB 在「扫到
0 行」时照样给 supremum 伪记录加 X 锁**，而 INSERT 的插入意向锁与间隙锁相冲突——带着它去睡就是
拿队列的空转期阻塞 `ingest_job` 的写入，用户点上传要等满 `innodb_lock_wait_timeout` 才拿到
1205，接口回 500。

**为什么这一族非真库不可**：SQLite 没有间隙锁，替身级那发
`tests/test_workers_loop.py::test_an_idle_round_hands_the_transaction_back_before_sleeping`
读的是 `session.in_transaction()`（一个进程内的布尔），它对「库那头到底锁住了什么」零主张。
两档不是同一句话的两种写法：替身级证**顺序**（先交事务再睡），这里证**后果**（不交就真的挡住
别人的 INSERT）。所以本文件不重复任何替身级断言，只取只有 InnoDB 给得出的三件：

1. **机制本身**（`test_an_unended_idle_claim_blocks_the_intake_insert`）：一笔未交出的空手领取
   事务，在另一条连接上把 `enqueue` 的 INSERT 挡到 1205；`rollback` 之后同一发立刻通过。
   这一格是**反面对照**——它手写「不修」的形状，好让第二格那句「没挡住」有参照物。
2. **产品形状**（`test_the_worker_loop_does_not_sleep_on_the_intake_lock`）：真跑 `run_worker`，
   在 sleeper 被调用的当口去插一行。测的正是缺陷的时刻本身，而不是「跑完之后一切正常」。
3. **连带**（`test_the_reclaim_commit_survives_the_idle_rollbacks`）：空手那一支的 rollback
   不许把回收那一步已提交的结果抹掉。配额表 `loop.py (1, 1)` 说的就是「一支提交、一支回滚」，
   两者若哪天被并成一个原子单位，症状是**回收静默失效**——running 的尸体回到 pending 又弹回去，
   日志一个字都不说。

**前置二件，缺任一件读数不可信**：

- **同库不得有别的常驻 worker 在跑**（`make worker` / `python -m kb.processes.worker`）。
  第 1、2 格断的是「交出事务之后插入就通」，而另一台进程的空转领取会自己再开一笔同样挡住
  INSERT 的事务——那会把一次**正确的修复读成一次失败的修复**。红话里带这句提示。
- **`ingest_job` 里不得有 pending 行**（含别的租户的）。第 2 格用**默认 kinds** 领取，即生产
  那一串谓词；有 pending 行就会真被领走，并被本文件的哨 handler 结算掉。不满足是 **skip
  而不是 fail**：那是环境前提，不是我方缺陷。

读数刻意用「等满超时」而不是「读锁」：本账号在 `performance_schema.data_locks` 上是 1142、
`information_schema.innodb_trx` 上是 1227（现测记录见 `tests/test_api_documents_delete_mysql.py`
文件头），所以锁的**模式**（gap / next-key / supremum）没有直读到，本文件只主张
「这笔事务真的挡住了别人的 INSERT」，**不主张它锁的是哪一种记录**。这一边界与 `rules/workers.md`
「候选读的那把锁只有源码级证据、没有行为级证据」是同一族——两处的量具都只到「挡住 / 没挡住」。
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from kb.db.models import IngestJob
from kb.db.models.enums import JobKind, JobStatus
from kb.db.models.job import CLAIM_TIMEOUT_SECONDS
from kb.workers import claim_next_jobs, enqueue, run_worker
from kb.workers.backoff import BACKOFF_BASE_SECONDS
from kb.workers.claim import ClaimedJob
from mysql_race_support import SessionBook, mysql8_engine

pytestmark = pytest.mark.integration

if os.environ.get("RUN_INTEGRATION") != "1":
    pytest.skip(
        "集成测试需显式开启：RUN_INTEGRATION=1（且 MYSQL_* 指得到一个真 MySQL）",
        allow_module_level=True,
    )

#: 本文件专用的租户哨件：清场只按它删，绝不碰别人的数据。
#: 990_115 是全仓真库档现量未占用的号（delete 占 990_110、discard 一族占到 990_114）。
#: 判据：`grep -rho "990_[0-9]*" tests/*.py | sort -n | uniq -c`
_TENANT = 990_115

#: 锁超时钉在 2 秒：生产默认 50 秒，而本文件的读数本体就是「等满」这件事，压短只为让门禁跑得完。
#: 语句形状与 `tests/test_api_documents_delete_mysql.py` 同一条——`NullPool` 下 `commit()` 真的关
#: 连接，所以这个变量必须由 `mysql8_engine` 的 connect 事件在**每条新物理连接**上重打一次。
_LOCK_WAIT_SECONDS = 2
_LOCK_WAIT_STATEMENT = "set session innodb_lock_wait_timeout = {seconds}"

#: 等满超时的下界（留 0.5 秒调度余量）。低于它就不是排队，是「压根没锁上」——那是第一格的否证。
_WAIT_FLOOR_SECONDS = _LOCK_WAIT_SECONDS - 0.5

#: 没排队时的上界。第二格靠它把「挡住」与「没挡住」分得很开：2 秒与 20 毫秒之间没有中间态。
_NO_WAIT_SECONDS = 1.0

#: 全文件固定基准时间：naive UTC。第 2 格整轮喂同一个时刻，好让「回收只在第一轮发生」成为事实
#: （`next_reclaim = moment + reclaim_every` 之后每一轮都不再 due），空手那一支因此能连续出现。
T0 = datetime(2026, 5, 1, 12, 0, 0)

_WORKER = "worker-idle-lock-mysql"
_WORKER_DEAD = "worker-that-never-returned"

#: 回收格的时钟：晚于租期，那一行才真的算过期。再往后加 1 微秒，防的是「`<` 还是 `<=`」那一格。
_T_RECLAIM = T0 + timedelta(seconds=CLAIM_TIMEOUT_SECONDS, microseconds=1)

#: 第 2 格跑几轮。3 轮里第一轮回收并提交，后两轮纯空手——sleeper 因此恰好被调两次（最后一轮
#: 跑到上界不再睡），与替身级那一发的读数同形。
_ROUNDS = 3


@dataclass(frozen=True, slots=True)
class _Probe:
    """一次「此刻插得进去吗」的读数。

    两个字段各挡一种假绿：只看 `elapsed` 会把「插入成功但很慢」与「等满超时」混成一谈，
    只看 `blocked` 则读不出「没排队」到底有多快。
    """

    elapsed: float
    blocked: bool


class _IntakeProbe:
    """把受理端点的那一发 INSERT 挪到「循环决定要睡」的当口去打。

    为什么不能改成「跑完循环之后再去插」：缺陷的形状是**睡的那一刻**锁还挂着，醒来后的世界
    与它无从区分（下一轮领取又会开一笔新的）。sleeper 是循环里唯一能读到那一格的缝，
    这也是 `run_worker` 当初留它的理由——替身级同一族用例走的是同一条路。
    """

    def __init__(self, book: SessionBook) -> None:
        self._book = book
        self.readings: list[_Probe] = []

    def __call__(self, seconds: float) -> None:
        del seconds  # 睡多久不是本格的读数，睡的那一刻能不能插进去才是
        probe = self._book.make()
        started = time.monotonic()
        try:
            enqueue(probe, tenant_id=_TENANT, kind=JobKind.PARSE)
            self.readings.append(_Probe(elapsed=time.monotonic() - started, blocked=False))
        except OperationalError as exc:
            blocked = "1205" in str(exc)
            self.readings.append(_Probe(elapsed=time.monotonic() - started, blocked=blocked))
            if not blocked:
                raise
        finally:
            # 回滚而不是提交：本格的读数是「锁有没有挡住」，不需要留下一行 pending
            # （留下了下一轮就会被循环自己领走，把第二格改成另一件事）
            probe.rollback()
            self._book.forget(probe)


def _refusing_handler(session: Session, job: ClaimedJob) -> None:
    """哨 handler：被调到就说明前提破了（队里不该有可领的行）。

    它抛出的异常会被 `run_once` 结算成 `failed`——**那已经是伤害**，所以前提检查放在夹具里
    而不是靠这里兜：本文件用默认 kinds 领取，与生产同一条谓词，任何残留的 pending 行都会真的
    被领走。红话落在下一格（`summary.claimed != 0`），这里只负责不装作没事。

    形参名跟着 `runner.JobHandler` 那纸 Protocol 走（`session` / `job`）：它不是 positional-only，
    名字写歪在 mypy 眼里就是「不是这个协议」。
    """
    del session
    raise AssertionError(f"空转格里领到了 job={job.job_id}：队列前提不成立")


def _pending_total(eng: Engine) -> int:
    """全表 pending 数（不分租户）——第 2 格用默认 kinds 领取，别人的 pending 也会被领走。"""
    with eng.connect() as probe:
        row = probe.execute(text("select count(*) from ingest_job where status = 'pending'"))
        return int(row.scalar() or 0)


def _wipe(eng: Engine) -> None:
    """只按本文件的租户删作业行。表名是写死的字面量，别家的库与租户一个字都不碰。"""
    with eng.begin() as conn:
        conn.execute(text("delete from ingest_job where tenant_id = :t"), {"t": _TENANT})


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    eng = mysql8_engine(lock_wait_seconds=_LOCK_WAIT_SECONDS, statement=_LOCK_WAIT_STATEMENT)
    _wipe(eng)
    pending = _pending_total(eng)
    if pending:
        pytest.skip(
            f"同库还有 {pending} 条 pending 作业：本文件用默认 kinds 领取，会真把它们领走。"
            "请先停掉常驻 worker 并排空队列（或指着一份已排空的 head 库跑）"
        )
        return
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


def _status_of(session: Session, job_id: int) -> str | None:
    """只取列、不取实体：绕开 identity map，读到的一定是服务端可见的值。"""
    return session.scalar(select(IngestJob.status).where(IngestJob.id == job_id))


# --------------------------------------------------------------- 1. 机制本身


def test_an_unended_idle_claim_blocks_the_intake_insert(book: SessionBook) -> None:
    """一笔没交出的空手领取事务，把另一条连接的 INSERT 挡到 1205；交出后同一发立刻通过。

    这一格**不调 `run_worker`**，手写的是「不修」的形状。它存在的理由有两层：

    - 让第二格那句「没挡住」有参照物。只跑第二格，绿可能意味着「InnoDB 本来就不挡」——
      那正是要排除的假设，而排除它的唯一办法是让同一对连接也走一次被挡的路线。
    - 它钉的是 supremum / 间隙锁这件事**存在**，而空手领取的谓词与生产逐字相同
      （默认 kinds、`status = pending`）。哪天领取改成不带 `FOR UPDATE`，这一格当场红，
      而第二格会因为「压根没锁」而假绿。

    后半段（`holder.rollback()` 之后再插一次）挡的是第三种误读：「插不进去是这张表本身有问题」。
    """
    holder = book.make()
    assert claim_next_jobs(holder, worker_id=_WORKER, now=T0) == (), "本文件要求队列是空的"
    assert holder.in_transaction(), "空手领取没开事务：那后面那一半就没有对象了"

    waiter = book.make()
    started = time.monotonic()
    with pytest.raises(OperationalError) as blocked:
        enqueue(waiter, tenant_id=_TENANT, kind=JobKind.PARSE)
    waited = time.monotonic() - started

    assert "1205" in str(blocked.value), f"红的不是锁超时：{blocked.value}"
    assert waited >= _WAIT_FLOOR_SECONDS, (
        f"只等了 {waited:.2f}s：空手领取没在 `ingest_job` 上留下挡住 INSERT 的锁，"
        "本格的否证不成立（也意味着第二格的绿读不出任何东西）"
    )

    holder.rollback()
    assert not holder.in_transaction()

    waiter.rollback()  # 失败的那条语句把会话置成待回滚，不先滚就写不进去
    started = time.monotonic()
    seeded = enqueue(waiter, tenant_id=_TENANT, kind=JobKind.PARSE)
    released = time.monotonic() - started
    assert released < _NO_WAIT_SECONDS, (
        f"锁已交出却还等 {released:.2f}s：另有持锁者（见文件头前置）"
    )
    assert seeded.id > 0
    waiter.rollback()


# ------------------------------------------------------- 2. 循环睡之前交出事务


def test_the_worker_loop_does_not_sleep_on_the_intake_lock(book: SessionBook) -> None:
    """跑真的 `run_worker`：在「决定要睡」那一刻，受理端点的 INSERT 必须插得进去。

    与第一格的分工要说清：第一格证**锁存在**（手写一笔不交出的事务），这一格证**产品没有
    留下那种事务**。摘掉 `loop.py` 空手分支里的 `_end_round_transaction(session)`，两格读数
    会分叉——第一格照样绿（它本来就不走循环），只有这一格红，且红话直指「睡的那一刻被挡住」。
    反过来把那一调用挪到 `sleeper(poll)` **之后**（顺序写反而不是崩溃而是「挡满一个间隔」），
    红的也是这一格，不是替身级那一发以外的别的东西。

    `summary.claimed == 0` 与 `failures == 0` 是前提格：如果循环其实领到了活、或者以轮级故障
    退出，那它根本没走过空手那一支，后面两条读数就全是空的。
    """
    worker = book.make()
    prober = _IntakeProbe(book)

    summary = run_worker(
        worker,
        worker_id=_WORKER,
        handlers={JobKind.PARSE: _refusing_handler},
        clock=lambda: T0,
        sleeper=prober,
        max_rounds=_ROUNDS,
    )

    assert summary.claimed == 0, "循环领到了活：本格测的不是空手那一支"
    assert summary.failures == 0 and summary.aborted == 0, (
        f"循环以故障退出（{summary.last_failure}），空手分支没被执行到"
    )
    assert summary.rounds == _ROUNDS
    assert len(prober.readings) == _ROUNDS - 1, (
        f"睡了 {len(prober.readings)} 次，期望 {_ROUNDS - 1}：最后一轮跑到上界不该再睡"
    )
    for index, reading in enumerate(prober.readings, start=1):
        assert not reading.blocked, (
            f"第 {index} 次入睡时 INSERT 等满了锁超时：空手那一支把领取事务带进了睡眠"
            "（若同库还有常驻 worker 在跑，先停它——见文件头前置）"
        )
        assert reading.elapsed < _NO_WAIT_SECONDS, (
            f"第 {index} 次插入花了 {reading.elapsed:.2f}s：没有排队不该是这个量级"
        )
    assert not worker.in_transaction(), "循环返回时事务还开着：最后一轮把锁带出了进程"


# ------------------------------------------- 3. 空手那一支的 rollback 不吃掉回收


def test_the_reclaim_commit_survives_the_idle_rollbacks(book: SessionBook) -> None:
    """回收那一步的提交在两轮空手 rollback 之后仍然落在库里，且另一条连接读得到。

    `tests/test_workers_claim.py::_TRANSACTION_QUOTA` 给 `loop.py` 的是 `(1, 1)`——一支提交
    （回收）、一支回滚（三支共用的 `_end_round_transaction`）。**配额数的是调用点个数，
    管不住两者的先后与互相作用**：若哪天有人把回收那句提交挪进 try 之外、或让空手分支改成
    `session.close()` / 提前 rollback，回收就会静默失效——running 的行弹回 pending 又弹回去，
    进程日志安静，而「崩过的任务能自己回来」这条链正好在这一环断掉。

    为什么这件事替身级证不了：SQLite 上 `reclaim_stale` 的效果在同一个 Session 里也读得到
    （identity map + 同一笔事务），「另一条连接看不看得到」这个维度压根不存在。这里用
    `book.make()` 新取一条物理连接读，证的正是**已提交**而不是「已 flush」。

    时刻选 `_T_RECLAIM`（晚于租期）而不是 `T0`：第一轮回收之后 `run_after = 时刻 + 退避`，
    而 clock 恒定，于是那一行**回到 pending 却仍然不可领**——后续两轮因此必然走空手分支，
    这正是本格的构造。
    """
    seeder = book.make()
    job_id = enqueue(seeder, tenant_id=_TENANT, kind=JobKind.PARSE).id
    seeder.commit()

    dead = book.make()
    assert [c.job_id for c in claim_next_jobs(dead, worker_id=_WORKER_DEAD, now=T0)] == [job_id]
    dead.commit()

    midway = book.make()
    assert _status_of(midway, job_id) == JobStatus.RUNNING.value
    book.forget(midway)

    worker = book.make()
    prober = _IntakeProbe(book)
    summary = run_worker(
        worker,
        worker_id=_WORKER,
        handlers={JobKind.PARSE: _refusing_handler},
        clock=lambda: _T_RECLAIM,
        sleeper=prober,
        max_rounds=2,
    )

    assert summary.reclaimed == 1, "回收没发生：这一格剩下的断言都是在读一个空前提"
    assert summary.claimed == 0, "回收出来的行被同一轮领走了：退避时刻或谓词与预期不符"
    assert not worker.in_transaction()

    fresh = book.make()
    row = fresh.get(IngestJob, job_id)
    assert row is not None
    assert row.status == JobStatus.PENDING.value, (
        "回收被空手的 rollback 抹掉了：另一条连接仍读回 running"
    )
    assert row.run_after == _T_RECLAIM + timedelta(seconds=BACKOFF_BASE_SECONDS)
    assert row.locked_by is None and row.locked_at is None
    assert row.attempts == 1, "回收不该再给 attempts +1，涨数的是领取"
    book.forget(fresh)
