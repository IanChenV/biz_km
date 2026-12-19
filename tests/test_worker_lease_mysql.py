"""两个持有者各自的心跳线程在真 MySQL 8.4 上并跑（默认 skip）。

互不踩、不误判丢租、易主后旧持有者那一拍打不进去——三件事各一格，读数打在 `-s` 的输出里。

跑法（只有 MySQL 必须真。**库名那一格是占位**：本文件不建表也不迁移，要指一枚**已在 head**
的 scratch 库——2026-12-14 那批读数用的 `kb_p6r4` 自 2026-12-19 起已不在主栈，在册清单与
口径见 `.claude/rules/environment.md`「主栈在册库清单」一节）：

    RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=3306 MYSQL_USER=kb \\
      MYSQL_PASSWORD=xxx MYSQL_DATABASE=<已在 head 的 scratch 库> \\
      uv run pytest tests/test_worker_lease_mysql.py -q --no-cov

**这一份补的是哪一格。** `tests/test_worker_processes_mysql.py` 起的是真子进程，它证进程级那三样
（信号、装配根、退码），但**证不了心跳**：间隔由 `CLAIM_TIMEOUT_SECONDS // 3` 算出来 = 300 秒
墙上时钟（`workers/heartbeat.py:82`），而 `main(argv)` 只透传 `--heartbeat` 开关、没有任何
间隔/时钟缝（`processes/worker.py:582`）⇒ 想在子进程里看见第二拍就得真睡五分钟。
**本轮不为读数加运维旋钮**（给测试开生产旗标是拿产品面换读数），所以这一格挪到进程内：
同进程起两条线程各跑一个 `LeaseHeartbeat`，间隔与时钟都在手上。代价写明白——它仍是**同进程**，
「真进程里心跳线程把 `locked_at` 推前」这一格本轮不证，指名属下一轮，前提是先给 `main(argv)`
一个间隔缝。

**为什么必须是真库而不是 SQLite。** `workers/heartbeat.py` 自己记着这件事：SQLite 是库级写锁，
「handler 正在写业务表、心跳照常续租」在那个引擎上表现为 UPDATE 等满 busy timeout 后报
`database is locked`（2026-12-08 实测 5.22 秒）。所以 `tests/test_workers_heartbeat.py` 那批
替身级用例只能证「独立连接 + 自己提交即对第三方可见」，**并行性与假丢租这两件事结构上给不出**。
`tests/test_workers_claim_mysql.py:521-567` 把它补成了**单持有者**版本，本文件是**双持有者**版本。

**时钟口径（写错会得到一条假绿）。** 同一个 job 的 `claim` / `reclaim` / `renew` 必须走**同一把
时钟**：`claim.renew` 有 `_require_clock_moves_forward` 方向守卫，注入时钟 claim + 墙上时钟 renew
会把 `locked_at` **往回**推 ⇒ 每一拍都 `ValueError`，于是「两个心跳互不踩」退化成「两个心跳一拍
都没打成」，而后者在 `lost is False` 这个断言下**照样绿**。第一格因此全程用墙上时钟（`utc_now`），
只断「推前了」与「归属没串」，不断具体时刻；第二、三格才换注入时钟，且把领取 / 回收 / 续租串在
同一条时间轴上。第四格反过来**故意**混两把时钟——那是 `.claude/rules/workers.md` 记着的那条活
隐患的正身，不是笔误。
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import Any, NamedTuple

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from kb.core.config import Settings
from kb.db.models import IngestJob
from kb.db.models.common import utc_now
from kb.db.models.enums import JobKind, JobStatus
from kb.db.models.job import CLAIM_TIMEOUT_SECONDS
from kb.workers import (
    ClaimedJob,
    LeaseHeartbeat,
    claim_next_jobs,
    enqueue,
    reclaim_stale,
    run_once,
)

pytestmark = pytest.mark.integration

if os.environ.get("RUN_INTEGRATION") != "1":
    pytest.skip(
        "集成测试需显式开启：RUN_INTEGRATION=1（且 MYSQL_* 指得到一个真 MySQL）",
        allow_module_level=True,
    )

#: 本文件专用的租户哨件，清场只按它删
_TENANT = 990_101

#: 固定基准时间：naive UTC，与 `UTCDateTime` 的存储口径一致
T0 = datetime(2026, 5, 1, 12, 0, 0)

HOLDER_A = "lease-a"
HOLDER_B = "lease-b"

#: 心跳间隔。取 0.2 秒是为了在一格里拿到**多拍**（母本只等得到立即那一拍），整格跑完不到一秒
#: 而不是五分钟。`_loop` 是「先拍后等」，所以第一拍在 `start()` 后即刻发生。
_BEAT_INTERVAL_SECONDS = 0.2

#: handler 按住未提交的写的时长，同时是「两拍之间」。取 1 秒：够打五拍，又不至于被
#: `HEARTBEAT_JOIN_TIMEOUT_SECONDS = 10.0` 追上。
_HOLD_SECONDS = 1.0

#: 等线程回来的上限。**这是防挂死**：`join(timeout)` + `Barrier(timeout)` 而不是裸等，
#: 失败时是一条干净的断言，不是整条门禁停在那里。
_JOIN_TIMEOUT_SECONDS = 30.0


class _State(NamedTuple):
    """租约四列 + 退避列。只取列不取实体：绕开 identity map，读到的一定是服务端可见的值。"""

    status: str
    locked_by: str | None
    attempts: int
    locked_at: datetime | None
    run_after: datetime | None


def _wipe(eng: Engine) -> None:
    with eng.begin() as conn:
        conn.execute(text("delete from ingest_job where tenant_id = :t"), {"t": _TENANT})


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
        _wipe(eng)
        eng.dispose()


@pytest.fixture(autouse=True)
def clean(engine: Engine) -> Iterator[None]:
    _wipe(engine)
    yield
    _wipe(engine)


@pytest.fixture
def sessions(engine: Engine) -> Iterator[tuple[Session, Session]]:
    """两条独立连接。`NullPool` 让「一个 Session 一条物理连接」是事实而不是假设。"""
    first = _locked_session(engine)
    second = _locked_session(engine)
    try:
        yield first, second
    finally:
        for session in (first, second):
            session.rollback()
            session.close()


def _locked_session(engine: Engine) -> Session:
    """新连接 + 锁等待压到 3 秒。

    超时是**防卡死而不是防错**：有人把 `renew` 的 `SKIP LOCKED` 摘掉之后，两条心跳会互相等到
    InnoDB 默认的 50 秒——那会让门禁挂住而不是变红。压到 3 秒，回归就表现为一次干净的
    `Lock wait timeout exceeded`。
    """
    session = Session(engine)
    session.execute(text("set session innodb_lock_wait_timeout = 3"))
    return session


def _seed(session: Session, count: int) -> list[int]:
    """建 `count` 条 pending 行并**提交**——不提交的话另一条连接根本看不见它们。"""
    ids = [
        enqueue(
            session,
            tenant_id=_TENANT,
            kind=JobKind.PARSE,
            payload={"probe": index},
            max_attempts=3,
        ).id
        for index in range(count)
    ]
    session.commit()
    return ids


def _state(engine: Engine, job_id: int) -> _State:
    """新连接读一行。每格都新开连接：复用持有者的 Session 会读到它自己未提交的快照。"""
    with _locked_session(engine) as session:
        row = session.execute(
            select(
                IngestJob.status,
                IngestJob.locked_by,
                IngestJob.attempts,
                IngestJob.locked_at,
                IngestJob.run_after,
            ).where(IngestJob.id == job_id)
        ).one()
    return _State(str(row[0]), row[1], int(row[2]), row[3], row[4])


class _Clock:
    """只前进的注入时钟。同一个 job 的 claim / reclaim / renew 共用它（见模块 docstring）。"""

    def __init__(self, start: datetime) -> None:
        self._now = start

    def __call__(self) -> datetime:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now = self._now + timedelta(seconds=seconds)


# ---------------------------------------------------------------------------
# 1. 两个持有者、两条心跳、两份未提交的写：各自推前自己那行，谁也没被误判
# ---------------------------------------------------------------------------


def test_two_live_holders_advance_their_own_lease_without_touching_the_other(
    engine: Engine,
) -> None:
    """两个持有者并跑：各自的 `locked_at` 被**自己**的心跳推前，谁也没被误判丢租。

    本文件的主格，也是 `test_workers_claim_mysql.py:521-567`（单持有者）缺的那一半。
    形状照 `runner._run_one`：**持有者的事务从头到尾不提交**（handler 的业务写入与结算在同一个
    事务里跑完才提交），心跳在另一条连接上自己提交。四件事同时成立才算数：

    1. 两条心跳都在「本方事务持着未提交的写、另一持有者也在写」的窗口里打成了拍——SQLite 上
       这条给不出（库级写锁）；
    2. 两侧账目干净：`renewals >= 2`（**多拍**，不只是立即那一拍）、`failures == ()`
       （没有等锁等出的抖动）、`lost is False`（**没有假丢租**——两条心跳同时在敲库，
       任何「把对方未提交的写当成易主」的形状都会让它变 True）；
    3. 归属没串：每人手里两条 job，心跳那条 `locked_at` 动了、handler 写的那条**一个字节没动**
       （`locked_at` 停在领取那一刻）⇒ 续租的 UPDATE 严格只打在 `job_id` 那一行上；
    4. 四条行的 `attempts` 都还是领取那一次——**没有任何回收把活着的持有者踢出去**。

    全程用墙上时钟：这一格要的是「两个持有者真的同时在写库」，比具体时刻更有意义的是它动了。
    """
    readings = _run_two_holders(engine)
    print(json.dumps(readings, ensure_ascii=False, sort_keys=True))


def _run_two_holders(engine: Engine) -> dict[str, Any]:
    """跑一遍两个持有者并跑的形状，返回逐侧读数（断言在内，读数是给台账的）。"""
    holder_a = _locked_session(engine)
    holder_b = _locked_session(engine)
    beat_a, write_a, beat_b, write_b = _seed(holder_a, 4)

    claimed_at: set[Any] = set()
    for name, session, ids in (
        (HOLDER_A, holder_a, (beat_a, write_a)),
        (HOLDER_B, holder_b, (beat_b, write_b)),
    ):
        claimed = claim_next_jobs(session, worker_id=name, now=utc_now(), limit=2)
        session.commit()
        # 两条连接各领两条且不重叠：这一步错了后面全是自欺
        assert sorted(job.job_id for job in claimed) == sorted(ids)
        claimed_at |= {_state(engine, job_id).locked_at for job_id in ids}

    entered = threading.Barrier(2, timeout=_JOIN_TIMEOUT_SECONDS)
    reports: dict[str, Any] = {}
    crashed: list[BaseException] = []

    def run_holder(name: str, session: Session, beat_id: int, write_id: int) -> None:
        try:
            beat = LeaseHeartbeat(
                lambda: _locked_session(engine),
                job_id=beat_id,
                worker_id=name,
                interval_seconds=_BEAT_INTERVAL_SECONDS,
                clock=utc_now,
            )
            with beat:
                # handler 的业务写入：同一个事务、跑完才提交。这一句的行锁一直持到 `with` 结束，
                # 于是心跳必须能在「本方有未提交的写」的前提下打进另一行——SQLite 上等的就是这里
                session.execute(
                    text("update ingest_job set last_error = :tag where id = :job"),
                    {"tag": f"{name} 正在跑 handler", "job": write_id},
                )
                entered.wait()  # 两方都进入「事务开着 + 心跳在跑」之后才继续
                time.sleep(_HOLD_SECONDS)
            reports[name] = beat.report
        except BaseException as exc:  # 线程里的异常要原样带回主线程，不能只让 join 通过
            crashed.append(exc)

    threads = [
        threading.Thread(target=run_holder, args=(HOLDER_A, holder_a, beat_a, write_a)),
        threading.Thread(target=run_holder, args=(HOLDER_B, holder_b, beat_b, write_b)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(_JOIN_TIMEOUT_SECONDS)
        assert not thread.is_alive(), "持有者线程没收回：那一拍还在写 locked_at，账目不可解释"
    assert not crashed, f"持有者线程里抛了：{crashed!r}"

    readings: dict[str, Any] = {}
    for name, session, beat_id, write_id in (
        (HOLDER_A, holder_a, beat_a, write_a),
        (HOLDER_B, holder_b, beat_b, write_b),
    ):
        report = reports[name]
        assert report.renewals >= 2, f"{name} 只续了 {report.renewals} 拍：多拍这一维没跑到"
        assert report.failures == (), f"{name} 的心跳在并发写入下抖了：{report.failures}"
        assert report.lost is False, f"{name} 被判丢租，但进程还活着——两条心跳互相误判"
        assert report.stopped is True, f"{name} 的心跳线程没在 join 时限内退出"

        session.commit()  # 结束 handler 那个事务，让下面的新连接读到定格值
        moved = _state(engine, beat_id)
        still = _state(engine, write_id)
        assert moved.status == JobStatus.RUNNING.value
        assert moved.locked_by == name, f"{beat_id} 的持有者写串了：{moved.locked_by!r}"
        assert moved.attempts == 1, f"{beat_id} 的 attempts={moved.attempts}：活持有者被回收过"
        assert moved.locked_at is not None and moved.locked_at not in claimed_at, (
            f"{name} 的 locked_at 停在领取那一刻：心跳没落到服务端"
        )
        assert still.locked_at in claimed_at, (
            f"{name} 的心跳把 locked_at 写到了 handler 正在处理的另一行上（续租的 WHERE 越界）"
        )
        assert still.locked_by == name and still.status == JobStatus.RUNNING.value
        readings[name] = {
            "renewals": report.renewals,
            "failures": len(report.failures),
            "lost": report.lost,
            "beat_moved": str(moved.locked_at),
            "write_frozen": str(still.locked_at),
        }

    holder_a.close()
    holder_b.close()
    return readings


# ---------------------------------------------------------------------------
# 2. 易主：回收 + 重新领取之后，旧持有者那一拍打不进去，新持有者照常
# ---------------------------------------------------------------------------


def test_a_reclaimed_job_stops_answering_the_old_holder(
    sessions: tuple[Session, Session], engine: Engine
) -> None:
    """注入时钟把租约推过 cutoff：回收、重新领取、旧持有者续租失败，全在同一条时间轴上。

    这条是「租约易主」的形状（计划里进程级第三格的进程内版本），三个读数各防一种坏法：

    - **回收不吃预算、重新领取才吃**：`reclaim_stale` 明写不再 +1（`settle.py:287-289`，
      「被 OOM 杀掉」不该比「正常抛异常」双倍消耗）。所以列上从 1 变 2 的是 b 那一次**领取**；
    - 回收把 `run_after` 推到将来（按 attempts 退避）⇒ b 不能立刻领走它。这里不自己算那个时刻，
      直接把库里写着的 `run_after` 读出来当 claim 的 `now`——算一遍就是第二套退避口径；
    - 旧持有者 `tick()` 返回 False 且账上 `lost is True` 而**不抛错**：这是 `runner` 结算时抛
      `LeaseLostError` 的前因，替身级只能证「返回值被读对了」。
    """
    first, _ = sessions
    clock = _Clock(T0)
    # 只灌一条：灌两条的话下面「重新领取」会领到另一条从没动过的 pending 行（它排在退避之后），
    # 那一格就变成「领到了别的 job」而不是「领回了被回收的那一条」
    job_id = _seed(first, 1)[0]

    claim_next_jobs(first, worker_id=HOLDER_A, now=clock(), limit=1)
    first.commit()
    assert _state(engine, job_id).locked_by == HOLDER_A

    beat = LeaseHeartbeat(
        lambda: _locked_session(engine),
        job_id=job_id,
        worker_id=HOLDER_A,
        interval_seconds=_BEAT_INTERVAL_SECONDS,
        clock=clock,
    )
    clock.advance(60)
    assert beat.tick() is True, "同一条时钟下第一拍就该续上，续不上说明形状先错了"
    assert _state(engine, job_id).locked_at == T0 + timedelta(seconds=60)

    # 「a 进程死了」：只有租约到点这一件事发生，没人给它结算
    clock.advance(CLAIM_TIMEOUT_SECONDS + 1)
    stale = reclaim_stale(first, now=clock(), limit=5)
    first.commit()
    assert stale.requeued == (job_id,), f"回收账目不对：{stale}"
    requeued = _state(engine, job_id)
    assert requeued.status == JobStatus.PENDING.value
    assert requeued.locked_by is None, "回收没清持有者：下一拍会以为还在自己手里"
    assert requeued.attempts == 1, f"回收吃了预算（attempts={requeued.attempts}）"
    assert requeued.locked_at is None
    assert requeued.run_after is not None and requeued.run_after > clock(), (
        "回收没写退避：这条行会立刻被抢回，白扔一次重试"
    )

    second = _locked_session(engine)
    claimed = claim_next_jobs(second, worker_id=HOLDER_B, now=requeued.run_after, limit=1)
    second.commit()
    assert [job.job_id for job in claimed] == [job_id]
    taken = _state(engine, job_id)
    assert taken.locked_by == HOLDER_B, "新持有者没接上手"
    assert taken.attempts == 2, f"attempts={taken.attempts}：吃预算的不是领取"

    # 旧持有者回来了。库里那一行的 locked_at 已经是 b 的领取时刻，比注入时钟还晚，
    # 所以这一拍要在**方向守卫之前**就被持有者谓词挡掉——否则会得到 ValueError 而不是 False，
    # 那是「形状错」的分诊，与「易主」完全不是一回事。
    assert beat.tick() is False, "旧持有者还续得上：renew 的谓词漏了持有者或状态"
    report = beat.stop()
    assert report.lost is True, "旧持有者账上没记丢租——runner 那边就没人知道该停"
    assert report.renewals == 1, f"历史账目被抹平了：{report.renewals}"
    assert report.failures == (), f"挡下旧持有者靠的是异常而不是谓词：{report.failures}"
    after = _state(engine, job_id)
    assert after.locked_by == HOLDER_B and after.locked_at == taken.locked_at, (
        "旧持有者那一拍改了行：续租写侧越界"
    )
    print(
        json.dumps(
            {
                "attempts": [requeued.attempts, taken.attempts],
                "backoff_seconds": (
                    int((requeued.run_after - clock()).total_seconds())
                    if requeued.run_after
                    else None
                ),
                "old_holder": {
                    "renewals": report.renewals,
                    "failures": len(report.failures),
                    "lost": report.lost,
                },
                "row_after_old_tick": str(after.locked_at),
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    first.close()
    second.close()


# ---------------------------------------------------------------------------
# 3. 同一行两个续租者：非持有者那一报 lost，且一个字节都不写
# ---------------------------------------------------------------------------


def test_a_second_beat_on_the_same_row_loses_without_writing(
    sessions: tuple[Session, Session], engine: Engine
) -> None:
    """同一行上两个续租者：非持有者那一拍返回 False 且**不改动任何列**。

    与第二格的区别值得写清：第二格走完整易主（回收 → 重新领取），这一格**没有回收**——行仍稳稳
    在 a 手里，b 只是拿错了 `worker_id`。那正是生产里最坏的形状：一个进程以为自己还持有某条
    job（租约没到点、也没被回收），于是它的心跳一直在敲。

    要防的坏法是「`renew` 的谓词只按 id 不按持有者」：那种形状下 b 的每一拍都会**成功**，
    `lost` 永远是 False，于是两个进程同时结算同一条 job。SQLite 上看不见这一族，所以这里有读数：

    - `impostor.tick()` 是 False 且账上 `lost is True`（不是抛错，也不是静默续上）；
    - 四列逐字没动 ⇒ **b 那一拍连一次 UPDATE 都没落下去**；
    - a 的下一拍照常 True：**挡住冒名者的那一条判据没把真持有者一起挡掉**（另一头的写反）。
    """
    first, _ = sessions
    clock = _Clock(T0)
    job_id = _seed(first, 1)[0]
    claim_next_jobs(first, worker_id=HOLDER_A, now=clock(), limit=1)
    first.commit()

    holder_a = LeaseHeartbeat(
        lambda: _locked_session(engine),
        job_id=job_id,
        worker_id=HOLDER_A,
        interval_seconds=_BEAT_INTERVAL_SECONDS,
        clock=clock,
    )
    impostor = LeaseHeartbeat(
        lambda: _locked_session(engine),
        job_id=job_id,
        worker_id=HOLDER_B,
        interval_seconds=_BEAT_INTERVAL_SECONDS,
        clock=clock,
    )
    assert holder_a.tick() is True
    stamped = _state(engine, job_id)
    assert stamped.locked_at == clock(), "第一拍没落库：后面比时刻没有基准"

    clock.advance(60)
    assert stamped.locked_by == HOLDER_A

    assert impostor.tick() is False
    assert impostor.snapshot().lost is True
    assert _state(engine, job_id) == stamped, "非持有者那一拍改了行：续租没有按持有者收窄"

    clock.advance(30)
    assert holder_a.tick() is True, "挡住冒名者的那一拍同时把真持有者也判死了"
    moved = _state(engine, job_id)
    assert moved.locked_at == clock(), (
        f"真持有者推到的时刻是 {moved.locked_at}，共享时钟说 {clock()}"
    )
    assert moved.locked_by == HOLDER_A and moved.attempts == stamped.attempts
    print(
        json.dumps(
            {
                "stamped": str(stamped.locked_at),
                "moved": str(moved.locked_at),
                "impostor_renewals": impostor.snapshot().renewals,
                "impostor_lost": impostor.snapshot().lost,
                "impostor_failures": list(impostor.snapshot().failures),
                "holder_failures": len(holder_a.snapshot().failures),
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    holder_a.stop()
    impostor.stop()


# ---------------------------------------------------------------------------
# 4. 混两把时钟：注入时钟超前于墙上时钟时，`renew` 拒的是**方向**而不是租约
# ---------------------------------------------------------------------------


def test_run_once_with_a_future_now_makes_the_heartbeat_self_stop(
    sessions: tuple[Session, Session], engine: Engine
) -> None:
    """`run_once(now=未来)` + 心跳用墙上时钟 ⇒ 续租被方向守卫拒掉，心跳提前收摊但**不算丢租**。

    `.claude/rules/workers.md:176-177` 记着这条活隐患的正身，本文件第一次给它真库读数。
    形状是「调用方注入了一把超前的时钟」——生产不会这样，但任何拿 `now=` 做幂等编排的调用方
    都会（回填脚本、测试、按业务时间推进的批次）。防线在 `claim.renew` 的
    `_require_clock_moves_forward`，它抛 `ValueError`，而 `heartbeat.py` 的三态分诊把
    `ValueError` 族判成**永久**（下一拍输入一模一样，继续敲只是把续租做成压测）于是停线程。

    断的是分诊方向没写反，四个数各挡一种反法：

    - `renewals == 0` 且 `failures[0]` 以 `ValueError` 打头：确实是形状错，不是连接抖动
      （抖动的类型名不是它，而且不会停线程）；
    - `len(failures) == 1`：**一拍之后不再敲库**；
    - `lost is False`：**租约没丢**，行还是这个 worker 的——把它当易主会让 `runner` 抛
      `LeaseLostError`，而正确的行为是「照常结算，只是不再续租」；
    - `succeeded is True` 且 `stopped is True`。

    后果要认账：`locked_at` 从此停在超前的那一刻，回收器按 `locked_at < cutoff` **永远追不上**
    它。所以「没有超时就没有心跳」是前置条件——别给不带 deadline 的 handler 开心跳。
    """
    first, _ = sessions
    far_future = utc_now() + timedelta(days=365)
    _seed(first, 1)

    def handler(session: Session, claimed: ClaimedJob) -> None:
        del session, claimed  # 不写业务表：这一格要看的只有心跳的分诊

    results = run_once(
        first,
        worker_id=HOLDER_A,
        now=far_future,
        handlers={JobKind.PARSE: handler},
        heartbeat_session_factory=lambda: _locked_session(engine),
    )
    first.commit()
    assert len(results) == 1, "一行都没领到：前面的清场/灌数形状变了"
    job_id = results[0].job_id
    beat = results[0].heartbeat
    assert beat is not None, "开了心跳却没给出账目：与「没开心跳」混成了一件事"

    assert beat.renewals == 0
    assert len(beat.failures) == 1, f"一拍之后还在敲库：{beat.failures}"
    assert beat.failures[0].startswith("ValueError"), beat.failures[0]
    assert beat.lost is False
    assert beat.stopped is True
    assert results[0].succeeded is True, "续租被拒被判成了失败：分诊把形状错当成了易主"

    state = _state(engine, job_id)
    assert state.status == JobStatus.SUCCEEDED.value
    assert state.locked_at is not None and state.locked_at > utc_now(), (
        "locked_at 没停在超前那一刻：回收器追不上这一笔的读数不成立"
    )
    print(
        json.dumps(
            {
                "failures": list(beat.failures),
                "renewals": beat.renewals,
                "lost": beat.lost,
                "settled": results[0].settled_as,
                "locked_at_days_ahead": round(
                    (state.locked_at - utc_now()).total_seconds() / 86_400, 3
                ),
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
