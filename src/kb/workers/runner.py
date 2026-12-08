"""单步执行器：领取 -> 调 handler -> 结算。不做常驻 daemon 循环，**但它是这一层唯一管事务的地方**。

本轮要的是「一次调用推进一步」的可测语义，所以这里**不 sleep、不轮询、不管信号**。
常驻循环属于部署轮（supervisor / systemd / k8s Job），它需要的只是把本函数放在一个
`while True` 里，并按 `RunOutcome` 决定下一轮的间隔。

四条口径：

1. **只跑注册过的 kind。** `claim_next_jobs` 的 `kinds` 直接取 `handlers` 的键集。混池部署里
   一个只装了 parse 的 worker 如果能把 embed 任务领走，它就会按「没有 handler」把别人的
   任务烧到 failed——所以这不是优化，是隔离。代价是「某类 kind 全系统都没人注册」会变成
   任务永远 pending，因此 `unhandled_kinds` 把这个缺口点名出来，供部署侧启动时断言或告警。
2. **只捕 `Exception`。** `KeyboardInterrupt` / `SystemExit` 是「进程要退出」，不是「这条任务
   失败了」。吞掉它会让 worker 关不掉，而正确处置是让 job 留在 running、由 `reclaim_stale`
   在租约到期后捞回来。
3. **提交点在这里，共两处：领取之后、每条 job 结算之后。** 原语层（`claim` / `settle` /
   `queue`）继续只 flush——它们要能被调用方拼进自己的 unit of work。这条分工是 2026-12-08
   从「run_once 也只 flush」改过来的，因为原来那个边界让本模块第 2 条与 `claim.py` 关于
   「attempts 挂在领取上」的整套说法**都不成立**：领取没提交，别的 worker 就看不见 running，
   `reclaim_stale` 也就永远够不到那条卡死的行（它只扫 running）；而进程一崩，连接被服务端
   回滚，`attempts` 归零，于是崩溃型 handler 无限重跑，`max_attempts` 形同虚设。
   改成两处提交后，原子单位是「一条 job」：handler 的业务写入与它的结算一起落住，跑成跑坏
   都只影响这一条，前面几条已落住的结果不会被后面一次失败掀掉。
4. **handler 抛异常时先回滚再结算。** 失败的 flush 会把 Session 置成「必须 rollback」的状态，
   不回滚就直接 `fail()` 会抛 `PendingRollbackError`（2026-12-08 实测），既丢了原始异常又掀掉
   整批。回滚之所以**安全**，正是因为第 3 条把领取单独提交了：这一次回滚作废的只有 handler
   自己写下的东西，租约与计数碰不到。于是「抛异常」与「进程崩溃」两种形状得到同一个结果
   （业务写入不留、记账留下），不再有「崩溃全丢、抛异常全留」那种不一致。

调用方仍需注意两件事：`reclaim_stale` 的写入不在本函数的提交范围里（它是全局维护动作，
账目不同，见 `settle.py`），部署循环要自己提交；以及 `succeed` / `fail` 抛出的
`LeaseLostError` / `JobStateError` 会**穿过**本函数外泄——那是刻意的（租约被抢走必须被看见），
但意味着那一条 job 的 handler 写入会随调用方的回滚一起丢弃，而剩下的几条不会跑。

异常不外抛、也不吞：handler 的异常原样进 `JobRunResult.error`，由调用方带 traceback 记日志。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from sqlalchemy.orm import Session

from ..db.models.enums import JobKind, JobStatus
from .claim import ClaimedJob, claim_next_jobs
from .settle import fail, succeed

__all__ = ["JobHandler", "JobRunResult", "run_once", "unhandled_kinds"]

#: 一次推进最多跑几条。默认 1：本轮要的是「单步」，批量由调用方显式抬
RUN_ONCE_BATCH = 1


class JobHandler(Protocol):
    """一条任务怎么跑。签名里给的是 `Session` 与领取快照，不是 ORM 实体。

    handler 直接用同一个 `Session` 写业务表，**不必**自己管可见性：它的写入与这条 job 的结算
    落在同一个事务里，`run_once` 在结算之后一并提交。因此「handler 返回」就是「这批写入算数」，
    「handler 抛异常」就是「这批写入一条都不留」（回滚，见模块 docstring 第 4 条）——
    半完成的业务状态不会被提交掉再重跑一遍。
    handler **不得**自己 commit 或 rollback：那会拆掉上面这个原子单位，还会把别的 job 的
    未结算写入一起落住。
    """

    def __call__(self, session: Session, job: ClaimedJob) -> None: ...


@dataclass(frozen=True, slots=True)
class JobRunResult:
    """一条 job 被推进之后的落点。

    `settled_as` 是结算后那一行的真实状态，不是本函数的意图：失败可能退回 pending（还能重试），
    也可能直接 failed（预算用尽）。把两者合成一个 bool 就没法回答「这条还要不要等」。

    `error` 存的是异常对象本身而不是文案：调用方要的是能 `logger.exception` 的 traceback，
    而 `last_error` 那一列已经被裁到 1024 字符了。
    """

    job_id: int
    kind: JobKind
    succeeded: bool
    settled_as: JobStatus
    error: BaseException | None


def unhandled_kinds(handlers: Mapping[JobKind, JobHandler]) -> tuple[JobKind, ...]:
    """全系统枚举里没有任何 handler 注册的 kind，按 value 升序返回。

    存在的理由是把「某类任务永远 pending」变成可断言的东西。部署侧应当在启动时
    `assert not unhandled_kinds(...)`，或把它打进日志——否则缺口只会以「导入莫名卡住」
    的形态被发现，而这正是本仓库最不愿再见到的那类静默。
    """
    return tuple(sorted((kind for kind in JobKind if kind not in handlers), key=lambda k: k.value))


def run_once(
    session: Session,
    *,
    worker_id: str,
    now: datetime,
    handlers: Mapping[JobKind, JobHandler],
    limit: int = RUN_ONCE_BATCH,
) -> tuple[JobRunResult, ...]:
    """推进一步：领最多 `limit` 条、逐条跑掉、按结果结算。返回每条的落点（领取顺序）。

    没有任务时返回空 tuple；队列里有但 kind 不匹配也返回空 tuple（不是错误）。
    **此时不提交**——本函数只为自己的那两步（领取、结算）负责，调用方塞进来的未提交工作
    不该被一次空跑顺手落库。同理，部署循环里 `reclaim_stale` 的写入要自己提交。

    有任务时的两处提交见模块 docstring 第 3 条。领取先提交，因此 handler 跑到一半被回收器
    抢走是**可能**的（租约到期），此时 `succeed` 抛 `LeaseLostError` 外泄，那一条的 handler
    写入随调用方的回滚丢弃——把我们的结果写在别人正在跑的那一行上才是更坏的选择。
    """
    claimed = claim_next_jobs(
        session,
        worker_id=worker_id,
        now=now,
        kinds=tuple(handlers),
        limit=limit,
    )
    if not claimed:
        return ()
    session.commit()

    results: list[JobRunResult] = []
    for job in claimed:
        results.append(_run_one(session, job, handlers, now))
        # 一条一个原子单位：业务写入 + 结算一起落住，后面那条怎么坏都掀不掉已经跑完的
        session.commit()
    return tuple(results)


def _run_one(
    session: Session,
    job: ClaimedJob,
    handlers: Mapping[JobKind, JobHandler],
    now: datetime,
) -> JobRunResult:
    """跑一条并结算。handler 的异常在这里被接住，转换成一等公民的返回值。

    只 flush，提交在外层循环。失败分支先回滚：那次失败的 flush 已经把 Session 标成
    「等 rollback」，不回滚就结算会撞 `PendingRollbackError`，原始异常也就丢了。
    """
    handler = handlers.get(job.kind)
    if handler is None:
        # claim 已按 kinds 过滤，正常路径到不了这里；到了就是 handlers 在领取后被并发改过
        settled = fail(
            session,
            job_id=job.job_id,
            worker_id=job.worker_id,
            now=now,
            error=f"没有为 kind={job.kind} 注册 handler",
        )
        return JobRunResult(
            job_id=job.job_id,
            kind=job.kind,
            succeeded=False,
            settled_as=JobStatus(settled.status),
            error=LookupError(f"kind {job.kind} 没有 handler"),
        )

    try:
        handler(session, job)
    except Exception as exc:
        # 只捕 Exception：单步执行器的职责就是把一条坏任务关在原地，见模块 docstring 第 2 条
        session.rollback()
        settled = fail(
            session,
            job_id=job.job_id,
            worker_id=job.worker_id,
            now=now,
            error=f"{type(exc).__name__}: {exc}",
        )
        return JobRunResult(
            job_id=job.job_id,
            kind=job.kind,
            succeeded=False,
            settled_as=JobStatus(settled.status),
            error=exc,
        )

    settled = succeed(session, job_id=job.job_id, worker_id=job.worker_id, now=now)
    return JobRunResult(
        job_id=job.job_id,
        kind=job.kind,
        succeeded=True,
        settled_as=JobStatus(settled.status),
        error=None,
    )
