"""结算与超时回收：running -> succeeded / pending / failed / rejected，以及把过期租约捞回来。

与 `claim.py` 的分工是「谁改状态」：领取只写 running，结算只写终态或退回 pending，
回收是唯一一个「替别人结算」的入口（原持有者已经不在了）。三条不交叉，才不会有两处
把同一行改回 pending。

终态有两个来源，分家是刻意的（规矩 10）：`fail` 在预算用尽时落 `failed`——「跑坏了」，
排查方向是退避与上游健康；`abandon` 直接落 `rejected`——「压根不该跑」，排查方向是这份输入
本身。两者的**账目形状**也相反：前者由 `attempts >= max_attempts` 驱动，后者根本不看计数。
混成一列就失去了「该动哪个旋钮」的线索，所以 0005 才单独加了枚举值。

持有者校验的两种失败形状，故意用了不同的处理方式：

- `renew` 返回 `False`：续租失败是常规分支，调用方按「我该放弃了」处理。
- `succeed` / `fail` / `abandon` 抛 `LeaseLostError`（409）：结算时不持有租约意味着**两个 worker
  都跑完了同一条 job**，那是必须被看见的事件（租约太短 / handler 卡死 / 时钟不一致）。静默返回
  False 会让僵尸 worker 把自己的结果写成「什么都没发生」，而它的副作用已经落库了。

`started_at` 与 `last_error` 在结算后都**保留**：前者是「第一次开跑的时刻」，后者对一条
最终成功的重试任务来说是「曾经错在哪」的唯一线索。清掉它们换来的是一张干净的表和一摊
无法归因的重试。

出参与 `claim.py` 是同一条边界：`succeed` / `fail` 返回 `JobSettlement` 快照，不是那一行本身
（两条理由写在 `JobSettlement` 的 docstring 里）。后果要记着：**断言列值必须回库重读**——
快照里的 `status` / `attempts` 是刚写完的值，而 `run_after` / `last_error` 压根不在快照里，
「我们给它赋过值」不等于「库里写住了」。

回收不再给 `attempts` +1：领取时已经记过一次，再加一次会让「进程被 OOM 杀掉」比
「handler 正常抛异常」多消耗一倍重试预算——两种失败在账目上不该有区别。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import ColumnElement, or_, select
from sqlalchemy.orm import Session

from ..db.models import IngestJob
from ..db.models.enums import JobStatus
from ..db.models.job import CLAIM_TIMEOUT_SECONDS
from .backoff import next_run_after
from .checks import (
    require_limit,
    require_naive_utc,
    require_positive_id,
    require_worker_id,
    truncate_error_text,
)
from .claim import CLAIM_BATCH_LIMIT
from .errors import JobStateError, LeaseLostError

__all__ = [
    "JobSettlement",
    "ReclaimResult",
    "abandon",
    "fail",
    "reclaim_stale",
    "succeed",
]

#: 回收时写进 `last_error` 的话。要点名「租约」与「秒数」，否则运维只会看到一条莫名重试的任务
_STALE_ERROR = "租约超时：超过 {seconds} 秒未结算，由回收器退回重试"


@dataclass(frozen=True, slots=True)
class JobSettlement:
    """一次结算的落点。与 `ClaimedJob` 同一条边界：**给调用方快照，不给行本身**。

    原先 `succeed` / `fail` 直接返回 `IngestJob` 实体，于是有两个坏处：

    1. 调用方 `settled.status = ...` 就能改状态机，而「谁能写状态」正是本模块与 `claim.py`
       分工的全部内容。实体在 Session 里，赋值就是一次待 flush 的 UPDATE。
    2. `run_once` 每条 job 结算后都提交一次，而提交会 expire 实例——调用方之后读 `.status`
       要么触发一次没人预期的 reload，要么在连接已关时直接 `DetachedInstanceError`。
       结算结果恰恰是调用方最想在跑完一批之后拿来对账的东西。

    只带**被消费的**三列：`status` 是唯一的落点，`attempts` 是「还剩几次预算」，
    `job_id` 用于对回调用方自己的账。刻意不加 `is_terminal` / `will_retry` 这类
    「以后大概用得上」的派生属性——那都是改错了也不会红的死表面。

    列值（`run_after` / `last_error` / `locked_by` / `finished_at`）**不在**这里，这是有意为之
    而不是嫌麻烦：快照字段只能证明「我们刚给它赋过值」，证明不了「库里写住了」。要断言后者
    就得重新读库，本文件的结算用例因此一律走 `_reload`。
    """

    job_id: int
    status: JobStatus
    attempts: int


@dataclass(frozen=True, slots=True)
class ReclaimResult:
    """一次回收的账目。两个字段都是升序 tuple（「确定性靠纯返回元组」的既有口径）。

    分开计数是刻意的：`requeued` 还在队里、只是慢下来，`exhausted` 已经判死、要人去查为什么。
    合成一个「回收了 N 条」就分不清哪一批该进告警。
    """

    requeued: tuple[int, ...]
    exhausted: tuple[int, ...]

    @property
    def total(self) -> int:
        return len(self.requeued) + len(self.exhausted)


def _lock_job(session: Session, job_id: int) -> IngestJob:
    """按 id 锁一行再改，并且**读的是库里的真值**。行不存在要报 409，不能悄悄当 no-op。

    用 `SELECT ... FOR UPDATE` 而不是 `session.get`：结算与回收可能同时盯着同一行
    （僵尸 worker 回来了，回收器刚把它退回 pending），先读后写的窗口必须被行锁盖住，
    否则僵尸那一次 `fail` 会在回收器写好的 pending 行上再退一次避。

    `populate_existing=True` 与那把行锁**各管一半，少一半就是错的**：锁保证「别人不能同时改」，
    但它挡不住「别人已经改完了」。SQLAlchemy 在 identity map 命中时不会用新读到的列值覆盖内存
    对象（`loading.py:1135-1142` 只在 refresh 路径上强制），而常驻 worker 的 Session 里几乎
    一定留着这一行——领取就是它自己写的。不 populate_existing，`_require_holder` 比的就是
    「我上次写的持有者」，永远等于我自己：租约过期、行被回收重领之后，僵尸照样能把别人正在跑的
    行判成自己的终态。用例 `test_a_row_taken_over_behind_our_back_is_not_settleable` 是这一条
    的 RED 帧（2026-12-08 实测：不加时 `renew` 返回 True、`succeed` 无异常）。
    """
    row = session.scalars(
        select(IngestJob)
        .where(IngestJob.id == require_positive_id("job_id", job_id))
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one_or_none()
    if row is None:
        raise JobStateError(
            f"任务 {job_id} 不存在，无法结算",
            detail={"job_id": job_id},
        )
    return row


def _require_holder(row: IngestJob, worker_id: str, action: str) -> None:
    """结算前的两道闸：必须在 running，且必须是我领的。"""
    if row.status != JobStatus.RUNNING:
        raise JobStateError(
            f"任务 {row.id} 当前是 {row.status}，不能被 {action}",
            detail={"job_id": row.id, "status": str(row.status), "action": action},
        )
    if row.locked_by != worker_id:
        raise LeaseLostError(
            f"任务 {row.id} 的持有者是 {row.locked_by!r}，不是 {worker_id!r}，拒绝 {action}",
            detail={
                "job_id": row.id,
                "locked_by": row.locked_by,
                "worker_id": worker_id,
                "action": action,
            },
        )


def _settlement(row: IngestJob) -> JobSettlement:
    """把刚写完的行折成结算快照。唯一一处「行 → 状态」的转换点。

    `JobStatus(row.status)` 不是多余的包装：列是 `enum_column`，读路径给的是成员，但调用方
    也可能拿裸串赋过值（`row.status = "running"` 在 ORM 里合法且不会报错）。在**边界**上归一
    一次，消费侧就不必各自再包一层——原先 `runner.py` 有三处 `JobStatus(settled.status)`。
    """
    return JobSettlement(job_id=row.id, status=JobStatus(row.status), attempts=row.attempts)


def succeed(session: Session, *, job_id: int, worker_id: str, now: datetime) -> JobSettlement:
    """跑完了：落 succeeded 终态并写 `finished_at`。

    不清 `locked_by` / `locked_at`——终态上它们是「谁在什么时候做成的」的最后一手线索，
    而 claim 只认 pending、reclaim 只认 running，留着不会让这一行被误领。
    不碰 `DocumentVersion.status` / `indexed_at`：一条 job 成功不等于版本就绪，
    那是编排层在整条链跑完后判定的事。

    返回 `JobSettlement` 而不是那一行本身，理由见该类的 docstring。
    """
    worker = require_worker_id(worker_id)
    moment = require_naive_utc(now, "now")
    row = _lock_job(session, job_id)
    _require_holder(row, worker, "succeed")

    row.status = JobStatus.SUCCEEDED
    row.finished_at = moment
    session.flush()
    return _settlement(row)


def fail(
    session: Session,
    *,
    job_id: int,
    worker_id: str,
    now: datetime,
    error: str,
) -> JobSettlement:
    """没跑成：未到上限就带退避退回 pending，到上限就落 failed 终态。

    边界是 `attempts >= max_attempts`（不是 `>`）。`attempts` 在领取时 +1，所以
    `max_attempts=2` 的正解是「跑两次，第二次失败即终态」；写成 `>` 会多跑一轮。
    正反两个方向都有用例钉着（`test_the_attempt_cap_boundary_is_a_pair`）。

    退回 pending 时清 `locked_by` / `locked_at`：这一行此刻**不属于任何人**，留着旧持有者
    会让下一轮 `renew` 的判定长出第三个分支。`run_after` 只在退回分支写——落终态的行不该
    再被赋一个「将来某刻可以再领」的时刻，那是假承诺。
    """
    worker = require_worker_id(worker_id)
    moment = require_naive_utc(now, "now")
    row = _lock_job(session, job_id)
    _require_holder(row, worker, "fail")

    row.last_error = truncate_error_text(error)
    if row.attempts >= row.max_attempts:
        row.status = JobStatus.FAILED
        row.finished_at = moment
    else:
        row.status = JobStatus.PENDING
        row.locked_by = None
        row.locked_at = None
        row.run_after = next_run_after(moment, row.attempts)
    session.flush()
    return _settlement(row)


def abandon(
    session: Session,
    *,
    job_id: int,
    worker_id: str,
    now: datetime,
    error: str,
) -> JobSettlement:
    """永久性失败：直接落 `rejected` 终态，不进重试、不烧 `max_attempts`。

    与 `fail` 只差**三处**，其余（`FOR UPDATE` + `populate_existing` 的权威读、两道租约闸、
    `truncate_error_text`、快照出口、只 flush 不提交）逐字共用，不开第二条结算路径：

    1. **不看 `attempts`**。判据是「重跑同一行、同一份输入必然得到同一结果」，由错误类的
       `AppError.is_permanent` 声明（见 `core/errors.py:PermanentFailureError`），不是次数量。
       所以 `max_attempts=3` 的第一次运行就能判死，而 `attempts` 保留真值 1——判死不篡改历史。
    2. **不写 `run_after`**，也不清它。终态给一个「下次可跑时间」是假承诺；而旧值作为
       「上次退避」的留痕保留，与 `fail` 落终态那一支、与本模块「终态保留租约列」同一条取舍。
       `claim` 只认 pending，所以留着不会让它复活。
    3. 落 `REJECTED` 而不是 `FAILED`。

    **判死之后的恢复路径只剩人工重跑**：`workers/keys.py:hop_dedupe_key` 带 `attempt`，重跑是新
    行而不是复活这一行。所以 `error` 这一列是这条 job 唯一的现场——调用方（`runner._run_one`）
    必须传折过 `detail` 的文本，而不是裸 message。

    不碰 `DocumentVersion.status`：作业判死与版本处于哪一态是两个主体的事实，联动需要一个
    新的降级码（属下一步），在这里顺手推一把会把「该动哪个旋钮」再度混同。
    """
    worker = require_worker_id(worker_id)
    moment = require_naive_utc(now, "now")
    row = _lock_job(session, job_id)
    _require_holder(row, worker, "abandon")

    row.last_error = truncate_error_text(error)
    row.status = JobStatus.REJECTED
    row.finished_at = moment
    session.flush()
    return _settlement(row)


def _stale_predicate(moment: datetime) -> ColumnElement[bool]:
    """过期租约 = 严格早于 `now - CLAIM_TIMEOUT`，或者 `locked_at IS NULL`。

    NULL 那一半是本模块里的第二个三值逻辑坑：正常 claim 一定同时写 status 与 locked_at，
    所以 running + NULL 只可能来自库外写入（手工 SQL、迁移前的历史行）。不带上它，
    `NULL < cutoff` 求值为 UNKNOWN，那一行就**永远既不被回收也不被领取**——队列里一个
    不动的 running，且零报错。
    """
    cutoff = moment - timedelta(seconds=CLAIM_TIMEOUT_SECONDS)
    return or_(IngestJob.locked_at < cutoff, IngestJob.locked_at.is_(None))


def reclaim_stale(
    session: Session,
    *,
    now: datetime,
    limit: int = CLAIM_BATCH_LIMIT,
) -> ReclaimResult:
    """把租约已到期的 running 任务按 `fail` 的语义收回来。进程崩溃后队列不靠它自己愈合。

    与 `fail` 的两点区别要说清：

    1. **不做持有者校验**，也**不再给 `attempts` +1**。原持有者已经不在了；计数在领取时记过，
       再记一次会让「被 OOM 杀掉」比「正常抛异常」双倍消耗预算。
    2. 走的是同一套退避与终态规则（`attempts >= max_attempts` 即判死），所以两种失败的形状一致。

    调用方是 `loop.py` 的常驻循环，不是 `run_once`：回收是全局维护动作，与「推进一步」的账目
    不同，混进一次调用会让它改动的行数无法预测。**由于 claim 只认 pending，这一步必须周期执行**
    （`loop.py` 的口径：启动第一轮必扫，之后每 `WORKER_RECLAIM_EVERY_SECONDS` 扫一次，不是每轮
    都扫——回收谓词带 filesort），否则崩溃过的任务要等到下一次回收才可能回来。
    本函数只 flush，**提交在调用方**（`_run_round` 那一处，配额见 `__init__.py` 决定 3）。

    `FOR UPDATE SKIP LOCKED` 在这里同样必要：两个 worker 同时回收会互相把对方刚领走的行
    再退回 pending。SQLite 上这个子句被静默丢掉，所以只有真库能证。

    成本口径（2026-12-08 真 MySQL 8.4 实测，20 万行 / 4000 行 running）：谓词走
    `ix_ingest_job_status_run_after` 的 `status` 前缀（`type=ref`），随后对 `locked_at` 做
    **filesort**——那一列上没有索引，`ORDER BY locked_at, id` 只能排完再截 `limit` 条。
    所以这一步的代价与「当前 running 的行数」成正比，而不是与全表成正比：4000 行时约 7ms，
    与 claim 那条（走 range、无 filesort，约 0.9ms）不在一个量级。真要压这一项，该加的是
    `(status, locked_at)`，**本轮不加**（索引取舍归部署轮，且回收是周期维护动作、不在每条
    任务的延迟路径上）。
    """
    moment = require_naive_utc(now, "now")
    count = require_limit(limit)

    rows = list(
        session.scalars(
            select(IngestJob)
            .where(IngestJob.status == JobStatus.RUNNING, _stale_predicate(moment))
            .order_by(IngestJob.locked_at.asc(), IngestJob.id.asc())
            .limit(count)
            .with_for_update(skip_locked=True)
            # 谓词在 SQL 里求值，所以「选不选得中」不受内存副本影响；影响的是选中之后那句
            # `attempts >= max_attempts`。副本停在旧值就会把该判死的任务一直退回 pending，
            # 队列里多一条永远到不了终态的行——同 `_lock_job` 那一族。
            .execution_options(populate_existing=True)
        )
    )

    requeued: list[int] = []
    exhausted: list[int] = []
    reason = _STALE_ERROR.format(seconds=CLAIM_TIMEOUT_SECONDS)
    for row in rows:
        row.last_error = truncate_error_text(reason)
        if row.attempts >= row.max_attempts:
            row.status = JobStatus.FAILED
            row.finished_at = moment
            exhausted.append(row.id)
        else:
            row.status = JobStatus.PENDING
            row.locked_by = None
            row.locked_at = None
            row.run_after = next_run_after(moment, row.attempts)
            requeued.append(row.id)
    session.flush()

    return ReclaimResult(requeued=tuple(sorted(requeued)), exhausted=tuple(sorted(exhausted)))
