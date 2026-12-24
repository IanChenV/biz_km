"""领取与续租：一条 `SELECT ... FOR UPDATE SKIP LOCKED` 加同事务内的状态改写。

谓词的三条口径，每一条都对应一个「建出来看着对、其实队列在静默死亡」的形态：

1. **只认 `status = pending`。** 模型 docstring 里那句 `WHERE status IN (pending, running)`
   描述的是索引形状，不是领取条件。把 running 纳进来就需要第二个租期判定，而
   `reclaim_stale` 已经有一个——两处判同一件事，迟早分叉，分叉的方向是「第二个 worker
   领走了正在跑的任务」。代价是「崩溃过、租约已到期的任务」必须先被 `reclaim_stale` 退回
   pending 才可能被再领，所以**常驻循环必须周期调用回收**（`loop.py` 的
   `WORKER_RECLAIM_EVERY_SECONDS`，启动第一轮必扫），否则那条任务永远躺在 running。
2. **`run_after IS NULL` 必须可领。** 列默认就是 NULL（`IngestJob.run_after`），漏掉
   `OR ... IS NULL`
   分支时 `NULL <= now` 求值为 UNKNOWN，**新入队的任务一条都领不到**，且不报错、不超时、
   后台里只是一排安静的 pending。这是本模块最贵的一行。
3. **`ORDER BY run_after, id`。** `run_after` 升序时 NULL 排在最前（2026-12-08 在 MySQL 8.4
   上复核：`ORDER BY run_after ASC` 的首批行全是 `run_after IS NULL`），语义是「无延迟 = 最急」。
   不带 `id` 兜底的话同 `run_after` 的多行由优化器决定先后，两个 worker 的领取次序随执行计划漂，
   压测与排查对不上号。这个兜底**不额外付排序成本**：实测两个候选计划（`(status, run_after)`
   与 `(run_after)`）的 EXPLAIN 里都没有 filesort——InnoDB 二级索引末尾隐含主键，正好接着
   `run_after` 给出 `id` 序。

`attempts` 在**领取时** +1，不在失败时 +1。这条决定连着 `settle.py` 的 `>= max_attempts`：
一个每次把进程搞崩的 handler 从不「失败」，只在回收时被发现，如果计数挂在失败上，它就会
无限重跑。

`locked_at` 与 `started_at` 都由**调用方传入的 naive UTC** 写，不用 `func.now()`：`now()` 取
会话时区（实测设成 `+08:00` 立刻偏 8 小时），而租约判定是拿它跟应用侧时间比的，混用会让
租期凭空差 8 小时——方向取决于会话时区，可能永远不超时，也可能刚领走就被回收。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import ColumnElement, or_, select
from sqlalchemy.orm import Session

from ..db.models import IngestJob
from ..db.models.enums import JobKind, JobStatus
from ..db.models.job import CLAIM_TIMEOUT_SECONDS
from .checks import require_limit, require_naive_utc, require_positive_id, require_worker_id
from .payload import freeze_payload

__all__ = [
    "CLAIM_BATCH_LIMIT",
    "CLAIM_TIMEOUT_SECONDS",
    "ClaimedJob",
    "claim_next_jobs",
    "renew",
]

#: 一次轮询最多领几条。不是并发度——并发度由进程数与 `run_once(limit=...)` 决定。
#: 它是**默认值**；调用方能显式传到多大由 `checks.BATCH_LIMIT_MAX` 那个上界决定，两者不是一回事：
#: 领取带 `FOR UPDATE`，上界挡的是「一条语句锁多少行」，不是「默认领几条」。
CLAIM_BATCH_LIMIT = 10


@dataclass(frozen=True, slots=True)
class ClaimedJob:
    """领取到那一刻的行快照。

    给 handler 的是 DTO 而不是 ORM 实体：实体在 session 里，handler 顺手 `job.status = ...`
    就能把状态机改掉，而状态机只允许本模块写。

    `payload` 走 `freeze_payload`（`payload.py`）——**逐层**只读的深拷贝。只拷顶层不够：
    内层那个 list 还是库里那一行的同一个对象，handler `append` 一下就写进了 JSON 列的内存副本，
    而 JSON 列不带变更跟踪，于是那次写入既不会落库、也不会出现在下一次领取里，两侧静默分叉。
    反过来，只深拷贝不冻结也不够：写进去会「成功」再被丢掉。冻结后 handler 拿到的是 `TypeError`。

    `attempts` 是**本次领取之后**的计数（与库里那一行一致），所以「第 1 次跑」是 1。

    `request_id`（0010 起）是**上一格那句裁决的例外，且是有意开的那一格**：`api/jobs.py` 那条读端
    当年写明「不扩 `ClaimedJob`」，挡的是把**执行状态**（`status` / `finished_at` / `last_error`）
    塞进领取快照——那些列在领取之后会被别人改，快照里的那份必然旧，而把它交出去就等于用一份
    冻结的账回答「现在跑到哪儿了」。本列不同：**它是关联坐标不是状态**，领取之后没有任何人改它
    （唯一的写者是 `queue._insert`，只在新建那一行时写），所以快照与库里那一行恒等。四跳要往下传
    它就得以它为字段而不是让每跳自己去 `session.get(IngestJob, job_id)` 回读——那一读既多一次往返，
    又要各跳自己想清楚「读的是不是我这一条」，是五个调用点各自重做同一件事。
    原裁决登记在 `rules/http-entry.md`「作业进度读端」一节（那里那句「不扩 `ClaimedJob`」从今天起
    要按「不扩**执行状态**」读），本字段同批在 `rules/workers.md`「领取循环的跨层规矩」补一格。
    改它等于重新裁决这个 DTO 的边界。
    """

    job_id: int
    tenant_id: int
    kind: JobKind
    document_id: int | None
    version_id: int | None
    payload: Mapping[str, object]
    attempts: int
    max_attempts: int
    dedupe_key: str | None
    request_id: str | None
    started_at: datetime | None
    worker_id: str
    claimed_at: datetime


def _snapshot(row: IngestJob, worker_id: str, now: datetime) -> ClaimedJob:
    return ClaimedJob(
        job_id=row.id,
        tenant_id=row.tenant_id,
        kind=JobKind(row.kind),
        document_id=row.document_id,
        version_id=row.version_id,
        payload=freeze_payload(row.payload),
        attempts=row.attempts,
        max_attempts=row.max_attempts,
        dedupe_key=row.dedupe_key,
        # 从**已加载的那一行**取，不多一次 SQL：`claim_next_jobs` 已经把实体读进 session 了
        request_id=row.request_id,
        started_at=row.started_at,
        worker_id=worker_id,
        claimed_at=now,
    )


def _coerce_kinds(kinds: Sequence[JobKind] | None) -> tuple[JobKind, ...] | None:
    """None = 不按 kind 过滤；给了就逐个转成枚举，不认识的值当场报错。

    报错而不是让它退化成「不过滤」：`kinds=["emebd"]` 这种拼写错误如果静默通过，
    结果是全队任务都能领，一个只装了 embed handler 的 worker 会把 parse 任务领到失败终态。
    """
    if kinds is None:
        return None
    coerced: list[JobKind] = []
    for kind in kinds:
        if isinstance(kind, JobKind):
            coerced.append(kind)
            continue
        try:
            coerced.append(JobKind(kind))
        except ValueError as exc:
            raise ValueError(f"kind 必须是 JobKind 或其 value（收到 {kind!r}）") from exc
    return tuple(coerced)


def _due_clause(now: datetime) -> ColumnElement[bool]:
    """到点 = `run_after IS NULL` 或 `run_after <= now`。NULL 那一半不是可选项。"""
    return or_(IngestJob.run_after.is_(None), IngestJob.run_after <= now)


def claim_next_jobs(
    session: Session,
    *,
    worker_id: str,
    now: datetime,
    kinds: Sequence[JobKind] | None = None,
    limit: int = CLAIM_BATCH_LIMIT,
) -> tuple[ClaimedJob, ...]:
    """领走最多 `limit` 条到点的 pending 任务，置为 running 并返回快照。

    `FOR UPDATE SKIP LOCKED`：别的 worker 正锁着的行**直接跳过而不是等锁**——worker 池里
    排队等锁会让每条任务的处理延迟变成「前面所有人之和」，而这里根本不需要那几行。
    **SQLite 会静默丢掉这个子句**（不报错，编译结果里没有它），所以本函数的并发正确性
    只能在真 MySQL 上证，见 `tests/test_workers_claim_mysql.py`。
    2026-12-08 在 MySQL 8.4 上的实测：连接 A 领 10 条不提交，连接 B 同样语句 1.9ms 领到
    另外 10 条、与 A **零重叠**；把 `SKIP LOCKED` 去掉后 B 等满 `innodb_lock_wait_timeout`
    被服务端拒成 1205——这一句才是「不重领」的真正来源，`FOR UPDATE` 单独存在只保证互斥。

    只 `flush` 不 `commit`：本函数是原语，要能被调用方拼进自己的 unit of work。**提交点由
    `runner.run_once` 负责**（领取之后一处）。这不是细节偏好：租约若不与 handler 的写入拆开
    落库，别的 worker 与 `reclaim_stale` 都看不见这条 running，于是「进程崩了靠回收捞回来」
    退化成「连崩几次都不会被捞回来」，而下面那句「`attempts` 挂在领取上」也就拦不住任何崩溃。
    先提交换来的一条「没人持有、等满整个租期（900 秒）才被回收」的 running **不是缺陷**，
    而是我们对「handler 挂死但进程还活着」唯一能有的上界——`renew` 停下来就是租约到期的信号。
    """
    worker = require_worker_id(worker_id)
    moment = require_naive_utc(now, "now")
    count = require_limit(limit)
    wanted = _coerce_kinds(kinds)
    if wanted is not None and not wanted:
        # 空集合是「这个 worker 只跑这些 kind」，不是「不加过滤」
        return ()

    conditions = [IngestJob.status == JobStatus.PENDING, _due_clause(moment)]
    if wanted is not None:
        conditions.append(IngestJob.kind.in_(wanted))

    rows = list(
        session.scalars(
            select(IngestJob)
            .where(*conditions)
            .order_by(IngestJob.run_after.asc(), IngestJob.id.asc())
            .limit(count)
            .with_for_update(skip_locked=True)
            # 常驻 worker 复用同一个 Session，上一轮自己结算过的那行还在 identity map 里。
            # 不 populate_existing，下面的 `attempts + 1` 就是加在内存旧值上：别的进程烧掉的
            # 那一轮被抹平，`max_attempts` 因此静默多放行几轮。
            .execution_options(populate_existing=True)
        )
    )

    claimed: list[ClaimedJob] = []
    for row in rows:
        row.status = JobStatus.RUNNING
        row.locked_by = worker
        row.locked_at = moment
        row.attempts = row.attempts + 1
        # 只在首次置位：重领覆盖它就把「排队多久」与「跑了多久」合成一个数了
        if row.started_at is None:
            row.started_at = moment
        claimed.append(_snapshot(row, worker, moment))
    session.flush()
    return tuple(claimed)


def _require_clock_moves_forward(row: IngestJob, moment: datetime) -> None:
    """同一行的 `locked_at` 只许变新。写旧是调用方的 bug，当场拒。

    为什么这一列必须单调：**两个时钟在写它**。`run_once` 的 `now` 由调用方注入，心跳用的是自己的
    `clock`（默认 `utc_now`）——生产里两者是同一个墙上时钟，测试与任何「注入过去时刻」的调用方会
    让它们分叉。后果不是「时间不好看」：`reclaim_stale` 的谓词是 `locked_at < now - 租期`，一次
    回拨能让一条**正在跑**的行立刻被判过期并被别的 worker 抢走，两个进程各跑一遍同一个 handler，
    而 `attempts` 挂在领取上，抢一次烧一次重试预算。

    三个口径：

    - **相等放过**（严格 `<` 才拒）。判据是「不许变旧」不是「必须变新」：`run_once` 用同一个注入
      的 `now` 走完领取，测试里也常拿固定时刻连打几拍，写成 `<=` 会把正常路径变成假故障。
    - **NULL 没有基准**，直接接受。`locked_at IS NULL` 的 running 行只来自库外写入，
      拿它报错等于让那条脏行永远修不好（每拍都被拒，列照旧是 NULL）。
    - **抛 ValueError 而不是返回 False / 不是 AppError**。False 说的是「我已不是持有者」，而此刻
      持有者就是我；409 那一族在本层说的是「两侧不一致 / 租约真的没了」，那是可恢复的运行期状态。
      注入一个过去的时间是调用方的 bug，与 `checks.require_*` 同族。心跳据此把它分诊成**永久**
      失败并停下线程（`heartbeat._beat`）。

    放在持有者校验**之后**：别人已经领走的行不该因为我的时钟旧而抛异常，那会把常规竞争结果
    做成异常路径。
    """
    current = row.locked_at
    if current is not None and moment < current:
        raise ValueError(
            f"续租时刻 {moment.isoformat()} 早于任务 {row.id} 现有的 locked_at "
            f"{current.isoformat()}：租约只许变新。注入的 now 与心跳的 clock 在写同一列，"
            "往回拨会让正在跑的行被 reclaim_stale 立刻判过期并被抢走"
        )


def renew(session: Session, *, job_id: int, worker_id: str, now: datetime) -> bool:
    """把租约推前到 `now`。返回是否续上了。

    租期不从这里进参数：`CLAIM_TIMEOUT_SECONDS` 是「多久没回写算崩溃」的唯一口径，再开一个
    `lease_seconds` 就等于允许两者不一致，而它俩一旦不一致，回收与续租就各说各话。

    **返回 bool 而不是抛错**：续租失败在 worker 循环里是常规分支（租约已被回收，下一步就该
    放弃这条任务），做成异常会让每个正常竞争结果都要 try/except。但调用方**必须**检查返回值：
    `False` 意味着你已经不是持有者，接下来既不该 `succeed` 也不该 `fail`（那两者会抛
    `LeaseLostError`），只该丢弃自己手里的工作结果。

    读法与 `settle._lock_job` 一致：`FOR UPDATE` + `populate_existing`。这里原来用的是
    `session.get`——那是**连 SQL 都不发**的纯 identity map 查表，于是「行已被别人领走」在
    本 Session 里根本读不出来，续租会把租约从新持有者手里抢回来（实测：易主后仍返回 True）。
    加锁不只是顺手：`renew` 与 `reclaim_stale` 之间存在读后写窗口，无锁的续租会在回收器
    刚写好的那一行上再盖一次 `locked_at`。

    **本函数是原语，不是心跳。** 直接拿 worker 手里的 Session 调它只能同步改内存副本：
    `runner.run_once` 把「handler 的写入 + 结算」圈在一个事务里、跑完才提交，于是这次
    `locked_at` 更新在 job 结束前对别的连接根本不可见，回收器照旧按领取那一刻判过期
    （`tests/test_workers_heartbeat.py::test_renewing_on_the_handlers_own_session_stays_invisible`
    钉的就是这个无效形状，别把它「修好」）。真正会动租约的是 `heartbeat.py: LeaseHeartbeat`
    ——另开连接 + 自己提交 + 一条与 handler 并行的线程，由
    `run_once(..., heartbeat_session_factory=...)` 打开。本函数仍是它的内部实现：
    判断「我还持有吗」的口径只有这一处，心跳不另写一套。

    **时钟方向**：本函数也是 `locked_at` 的唯一权威写入点，所以「只许变新」这条不变式写在它
    身上（`_require_clock_moves_forward`）。领取那一步不判——它建立的正是基准，而且重领时
    `locked_at` 要么已被退回逻辑清成 NULL，要么本来就该被新持有者覆盖。

    同一族的诱惑是「给长任务（embed）单独放宽租期」：心跳没开时，把 900 秒调到 30 分钟只是
    把「误回收一条还在跑的任务」换成「一条真死掉的行要等 30 分钟才被捞回来」，方向同样是错的。
    开了心跳之后这个常数就不敏感了（它只决定「多久没拍算死」），所以要动长任务的租期，
    先确认那一类 handler 带了 deadline 并开了心跳，而不是抬这个数。
    """
    worker = require_worker_id(worker_id)
    moment = require_naive_utc(now, "now")
    row = session.scalars(
        select(IngestJob)
        .where(IngestJob.id == require_positive_id("job_id", job_id))
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    ).one_or_none()
    if row is None:
        # 不存在，或正被别的事务锁着（`SKIP LOCKED` 直接跳过）——两种都不是「我该继续跑」
        return False
    if row.status != JobStatus.RUNNING or row.locked_by != worker:
        return False
    _require_clock_moves_forward(row, moment)
    row.locked_at = moment
    session.flush()
    return True
