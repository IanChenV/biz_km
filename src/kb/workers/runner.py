"""单步执行器：领取 -> 调 handler -> 结算。不做常驻 daemon 循环。

本轮要的是「一次调用推进一步」的可测语义，所以这里**不 sleep、不轮询、不管信号**。
常驻循环属于部署轮（supervisor / systemd / k8s Job），它需要的只是把本函数放在一个
`while True` 里，并按 `RunOutcome` 决定下一轮的间隔。

三条口径：

1. **只跑注册过的 kind。** `claim_next_jobs` 的 `kinds` 直接取 `handlers` 的键集。混池部署里
   一个只装了 parse 的 worker 如果能把 embed 任务领走，它就会按「没有 handler」把别人的
   任务烧到 failed——所以这不是优化，是隔离。代价是「某类 kind 全系统都没人注册」会变成
   任务永远 pending，因此 `unhandled_kinds` 把这个缺口点名出来，供部署侧启动时断言或告警。
2. **只捕 `Exception`。** `KeyboardInterrupt` / `SystemExit` 是「进程要退出」，不是「这条任务
   失败了」。吞掉它会让 worker 关不掉，而正确处置是让 job 留在 running、由 `reclaim_stale`
   在租约到期后捞回来。
3. **事务边界仍在调用方。** 本函数只 flush（间接经 claim/settle），既不 commit 也不 rollback，
   与 `services/indexing/chunks.py:226-233` 同一口径。**由此得有一条必须遵守的运维约定**：
   handler 抛异常之后调用方应当 **commit 而不是 rollback**——回滚会把 `fail` 写进去的退避
   与 `attempts` 一起抹掉，那一行就停在 running 等满整个租期（默认 900 秒）才被回收，
   比退避慢 180 倍，而且看不出是谁弄的。要「丢弃 handler 的部分写入又保留记账」，
   得由 handler 自己用 savepoint，不在这里做。

异常不外抛、也不吞：原样进 `JobRunResult.error`，由调用方带 traceback 记日志。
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

    handler 可以直接用同一个 `Session` 写业务表——它与 job 的结算处在同一个 unit of work 里，
    这是「跑成功才记账、跑失败连退避一起落库」的前提。handler **不得**自己 commit。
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
    """
    claimed = claim_next_jobs(
        session,
        worker_id=worker_id,
        now=now,
        kinds=tuple(handlers),
        limit=limit,
    )

    results: list[JobRunResult] = []
    for job in claimed:
        results.append(_run_one(session, job, handlers, now))
    return tuple(results)


def _run_one(
    session: Session,
    job: ClaimedJob,
    handlers: Mapping[JobKind, JobHandler],
    now: datetime,
) -> JobRunResult:
    """跑一条并结算。handler 的异常在这里被接住，转换成一等公民的返回值。"""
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
