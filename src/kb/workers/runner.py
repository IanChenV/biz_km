"""单步执行器：领取 -> 调 handler -> 结算。不做常驻循环。

**「一条 job 的事务」只在本模块里管**——提交点见下面第 3 条；两处例外都在这个原子单位之外：
心跳在**另一条连接**上提交，`loop.py` 在调用方连接上只多提交**回收那一步**。

本模块刻意只做一步，所以这里**不 sleep、不轮询、不管信号**。常驻循环住在 `loop.py:run_worker`，
它把本函数放在一个 `while True` 里、按结果决定下一轮的间隔，并负责周期回收（本函数不扫过期租约，
那不属于「推进一条 job」）。把循环做进本函数是不行的：那样一来「一次调用」就没有可断言的边界，
测试要么真睡、要么 monkeypatch 自己。（心跳线程不算「常驻循环」：它只活到
这一条 job 结算之前，且从不决定下一步做什么。）

五条口径：

1. **只跑注册过的 kind。** `claim_next_jobs` 的 `kinds` 直接取 `handlers` 的键集。混池部署里
   一个只装了 parse 的 worker 如果能把 embed 任务领走，它就会按「没有 handler」把别人的
   任务烧到 failed——所以这不是优化，是隔离。代价是「某类 kind 全系统都没人注册」会变成
   任务永远 pending，因此 `unhandled_kinds` 把这个缺口点名出来，供部署侧启动时断言或告警。
2. **只捕 `Exception`。** `KeyboardInterrupt` / `SystemExit` 是「进程要退出」，不是「这条任务
   失败了」。吞掉它会让 worker 关不掉，而正确处置是让 job 留在 running、由 `reclaim_stale`
   在租约到期后捞回来。
3. **本模块在调用方那条连接上一共提交两处：领取之后、每条 job 结算之后。** 原语层（`claim` /
   `settle` / `queue`）继续只 flush——它们要能被调用方拼进自己的 unit of work。
   同一条连接上的第三处提交在 `loop.py`，属于「一轮」而非「一条 job」（回收那一步），
   配额与理由写在 `tests/test_workers_claim.py::_TRANSACTION_QUOTA`。
   **另一条连接上的例外是心跳**（`heartbeat.py`，由 `heartbeat_session_factory` 显式打开）：它在
   **另一条连接**上自己提交，不提交就等于没续租；因为它不碰调用方的 Session，那两处提交
   的语义与原子单位都没变。这条分工 2026-12-08 从「run_once 也只 flush」改过来，因为原来
   那个边界让本模块第 2 条与 `claim.py` 关于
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
5. **失败结算分两条通道，判据在错误类上。** `_is_permanent(exc)` 为真走 `abandon`（落
   `rejected`，不烧 `max_attempts`），否则走 `fail`（退避重试）。两者共用同一道回滚、同一个
   `_failure_text`、同一次提交，**只有落点不同**——所以「永久」这一维不许散落到本模块的条件里
   （不写 `http_status == 409`，理由见 `_is_permanent`）。缺 handler 那条分支仍是 `fail`：
   「没注册 handler」是部署配错，不是内容非法，改完配置就该重跑。

调用方仍需注意两件事：`reclaim_stale` 的写入不在本函数的提交范围里（它是全局维护动作，
账目不同，见 `settle.py`）——`loop.py` 的 `_run_round` 已为它单独提交，直接自己调回收的调用方
仍要自己提交；以及 `succeed` / `fail` / `abandon` 抛出的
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

from ..core.errors import AppError
from ..db.models.enums import JobKind, JobStatus
from .claim import ClaimedJob, claim_next_jobs
from .heartbeat import HeartbeatReport, Lease, SessionFactory, open_lease
from .settle import abandon, fail, succeed

__all__ = ["JobHandler", "JobRunResult", "run_once", "unhandled_kinds"]

#: 一次推进最多跑几条。默认 1：本轮要的是「单步」，批量由调用方显式抬
RUN_ONCE_BATCH = 1


def _failure_text(exc: BaseException) -> str:
    """`ingest_job.last_error` 的文本：异常类型名 + message（+ `AppError` 的 detail）。

    `detail` 原本只有两处出口——HTTP 的 `app_error` 日志与 traceback，worker 两者都不落库。
    而「寻址坐标只进 detail」这条分层（见 `services/storage/s3.py:object_coords`）在 HTTP 侧
    成立的前提，是**这里把它接回去**：否则同一个异常在响应里少一个键、在这一列也少一个键，
    留痕随着 message 一起被清掉，那次改动就是把一种静默换成另一种静默（规矩 10）。
    折成 `detail={...}` 的文本形态而不是拆成列，是因为这一列给人读、不参与查询。

    两个刻意保持不变：不带 `detail` 的普通异常、以及 `detail` 为空（None / `{}`）的
    `AppError`——给全仓失败文本统一挂一个 ` detail=None` 尾巴，会把既有按文本归类的看板与
    grep 一起改写，而收益是零。裁剪住在 `settle.truncate_error_text`（本函数是它的输入），
    所以「先折后裁」由 `tests/test_workers_failure_text.py` 钉，超长不会撑破 `String(1024)`。
    """
    head = f"{type(exc).__name__}: {exc}"
    if not isinstance(exc, AppError) or not exc.detail:
        return head
    return f"{head} detail={exc.detail}"


def _is_permanent(exc: BaseException) -> bool:
    """这条失败是否「重跑也不会变」。判据住在错误类上（`core/errors.py:PermanentFailureError`），
    本函数只做读取——**不在此处补状态码判断**。

    写成 `exc.http_status == 409` 是最省事也最错的一种写法：409 里大多数是两侧读到不一致
    （`LeaseLostError` / `JobStateError` / `VectorWriteStateError`），退避重跑正是它们的解法，
    判死等于把可自愈的抖动换成人工工单。反过来 413/415/422 里藏着永久项，按码划会把它们
    漏在重试里白烧预算。`tests/test_core_error_permanence.py` 钉的是「同一个状态码两侧都有」，
    那正是任何按码捷径都过不了的情形。

    裸 `Exception` / `ValueError`（我方 bug，规矩 21）/ `SQLAlchemyError`（可能瞬时）都不是
    `AppError`，一律落到重试——默认值必须是「再试一次」，因为判错的代价是一条数据永久出不来。
    """
    return isinstance(exc, AppError) and exc.is_permanent


class JobHandler(Protocol):
    """一条任务怎么跑。签名里给的是 `Session` 与领取快照，不是 ORM 实体。

    handler 直接用同一个 `Session` 写业务表，**不必**自己管可见性：它的写入与这条 job 的结算
    落在同一个事务里，`run_once` 在结算之后一并提交。因此「handler 返回」就是「这批写入算数」，
    「handler 抛异常」就是「这批写入一条都不留」（回滚，见模块 docstring 第 4 条）——
    半完成的业务状态不会被提交掉再重跑一遍。
    handler **不得**自己 commit 或 rollback：那会拆掉上面这个原子单位，还会把别的 job 的
    未结算写入一起落住。

    开心跳时（`heartbeat_session_factory`）还有一条要认：`ingest_job.locked_at` 会在 handler
    跑动中被**另一条连接**推前。所以别把这一列当「本轮的领取时刻」读，更别整行 refresh——
    本轮要跑多久由 handler 自己的 deadline 决定，租约那一列现在是心跳的输出，不是输入。
    """

    def __call__(self, session: Session, job: ClaimedJob) -> None: ...


@dataclass(frozen=True, slots=True)
class JobRunResult:
    """一条 job 被推进之后的落点。

    `settled_as` 是结算后那一行的真实状态，不是本函数的意图：失败可能退回 pending（还能重试）、
    落 failed（预算用尽）、或落 rejected（永久失败，见模块第 5 条）。把三者合成一个 bool
    就没法回答「这条还要不要等」——`rejected` 不用等，但它与 `failed` 要查的东西完全相反。

    `settled_as` 直接取 `JobSettlement.status`（`settle.py`）——那已经是枚举成员，边界上归一
    一次即可，不必在这里再包一层 `JobStatus(...)`。原先三处各包一次，等于三个可能分叉的口径。

    `error` 存的是异常对象本身而不是文案：调用方要的是能 `logger.exception` 的 traceback，
    而 `last_error` 那一列已经被裁到 1024 字符了。

    `heartbeat` 是这条 job 期间心跳的账目，没开心跳则为 None（不是「零拍的报告」——那两种情况
    在日志里必须能分开）。`settled_as` 再正常，`heartbeat.lost` 为 True 也说明中途被抢过，
    `stopped` 为 False 说明结算时可能还有一拍在写；两者都不改结算结果，但都必须进日志。
    """

    job_id: int
    kind: JobKind
    succeeded: bool
    settled_as: JobStatus
    error: BaseException | None
    heartbeat: HeartbeatReport | None = None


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
    heartbeat_session_factory: SessionFactory | None = None,
) -> tuple[JobRunResult, ...]:
    """推进一步：领最多 `limit` 条、逐条跑掉、按结果结算。返回每条的落点（领取顺序）。

    没有任务时返回空 tuple；队列里有但 kind 不匹配也返回空 tuple（不是错误）。
    **此时不提交**——本函数只为自己的那两步（领取、结算）负责，调用方塞进来的未提交工作
    不该被一次空跑顺手落库。同理，`reclaim_stale` 的写入要由调它的一方提交（`loop.py` 已在
    每轮里替自己提交那一次）。

    有任务时的两处提交见模块 docstring 第 3 条。领取先提交，因此 handler 跑到一半被回收器
    抢走是**可能**的（租约到期），此时 `succeed` 抛 `LeaseLostError` 外泄，那一条的 handler
    写入随调用方的回滚丢弃——把我们的结果写在别人正在跑的那一行上才是更坏的选择。

    `heartbeat_session_factory` 给了才开心跳，**默认关**：心跳每条 job 占一条连接，短任务上
    它只是开销。工厂是「每拍造一个 Session」的 callable，不是现成的 Session——传 Session 就
    退化成 `claim.renew` 那个无效形状（同一连接、跟着调用方的事务走，别的连接什么都看不见）。
    开工前先读 `heartbeat.py` 的两条取舍，尤其「挂了不再由租约兜底」：没有 deadline 的 handler
    配上心跳，会把「一条卡死的行 900 秒后被捞回来」换成「它永远卡在那儿且看起来活着」。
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
        results.append(_run_one(session, job, handlers, now, heartbeat_session_factory))
        # 一条一个原子单位：业务写入 + 结算一起落住，后面那条怎么坏都掀不掉已经跑完的
        session.commit()
    return tuple(results)


def _run_one(
    session: Session,
    job: ClaimedJob,
    handlers: Mapping[JobKind, JobHandler],
    now: datetime,
    heartbeat: SessionFactory | None,
) -> JobRunResult:
    """跑一条并结算。handler 的异常在这里被接住，转换成一等公民的返回值。

    只 flush，提交在外层循环。失败分支先回滚：那次失败的 flush 已经把 Session 标成
    「等 rollback」，不回滚就结算会撞 `PendingRollbackError`，原始异常也就丢了。

    失败结算的落点由 `_is_permanent` 选，**两条通道在回滚、文本、提交上完全一致**——把分诊写成
    「永久分支少做一次回滚」是这里最容易顺手犯、也最难发现的错：判死的那一行会带着
    `PendingRollbackError` 抛出，而 handler 的半成品写入留在 Session 里等下一次提交落住。

    心跳的 `with` 块**只包 handler**：`__exit__` 里的 `stop()` 因此一定早于 `succeed` /
    `fail`。这不是排版偏好——结算走 `_lock_job`（`FOR UPDATE`，阻塞），心跳走 `SKIP LOCKED`
    （不阻塞），两者并发时最后一拍拿不到锁就返回 False，于是账目里多出一条**假**的 `lost`，
    而真实后果是 `succeed` 拒绝结算。顺序在 SQLite 上只能靠时序撞运气，所以它由
    `tests/test_workers_heartbeat.py::test_the_step_settles_only_after_the_heartbeat_stopped`
    按源码结构钉住。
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
            settled_as=settled.status,
            error=LookupError(f"kind {job.kind} 没有 handler"),
        )

    lease: Lease = open_lease(heartbeat, job=job)
    try:
        with lease:
            handler(session, job)
    except Exception as exc:
        # 只捕 Exception：单步执行器的职责就是把一条坏任务关在原地，见模块 docstring 第 2 条
        session.rollback()
        settle_failure = abandon if _is_permanent(exc) else fail
        settled = settle_failure(
            session,
            job_id=job.job_id,
            worker_id=job.worker_id,
            now=now,
            error=_failure_text(exc),
        )
        return JobRunResult(
            job_id=job.job_id,
            kind=job.kind,
            succeeded=False,
            settled_as=settled.status,
            error=exc,
            heartbeat=lease.report,
        )

    settled = succeed(session, job_id=job.job_id, worker_id=job.worker_id, now=now)
    return JobRunResult(
        job_id=job.job_id,
        kind=job.kind,
        succeeded=True,
        settled_as=settled.status,
        error=None,
        heartbeat=lease.report,
    )
