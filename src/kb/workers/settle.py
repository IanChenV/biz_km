"""结算与超时回收：running -> succeeded / pending / failed / rejected，以及把过期租约捞回来。

与 `claim.py` 的分工是「谁改状态」：领取只写 running，结算只写终态或退回 pending，
回收是唯一一个「替别人结算」的入口（原持有者已经不在了）。三条不交叉，才不会有两处
把同一行改回 pending。

终态有**三个来源**（2026-12-14 步 AC 起），分家是刻意的（规矩 10）：`fail` 在预算用尽时落
`failed`——「跑坏了」，排查方向是退避与上游健康；`abandon` 直接落 `rejected`——「压根不该跑」，
排查方向是这份输入本身。两者的**账目形状**也相反：前者由 `attempts >= max_attempts` 驱动，
后者根本不看计数。混成一列就失去了「该动哪个旋钮」的线索，所以 0005 才单独加了枚举值。
第三枚是 `discard_pending`——同落 `rejected`，但**它不是 worker 通道**：写它的人是 HTTP 侧的
软删端点，目标行是 pending 而不是 running，因而既没有 `worker_id` 也没有持有者校验（它靠的是
谓词 + 行锁）。前三枚都是「跑的人结算自己那一行」，第四枚是「没人跑，一行被判给未来」——
把它的判定并到 `abandon` 里会让「谁有权判死」这件事在本模块出现两种答案。

持有者校验的两种失败形状，加上第四枚通道的「压根不校验」，故意用了三种不同的处理方式：

- `renew` 返回 `False`：续租失败是常规分支，调用方按「我该放弃了」处理。
- `succeed` / `fail` / `abandon` 抛 `LeaseLostError`（409）：结算时不持有租约意味着**两个 worker
  都跑完了同一条 job**，那是必须被看见的事件（租约太短 / handler 卡死 / 时钟不一致）。静默返回
  False 会让僵尸 worker 把自己的结果写成「什么都没发生」，而它的副作用已经落库了。
- `discard_pending` **压根不做持有者校验**，这是第四枚通道的形状而不是漏掉的一闸：它的调用方
  不是跑这条 job 的人，「持有者是谁」在 pending 行上恒为空（`claim` 写入 `locked_by` 的那一刻
  才把它交给某个人）。要它校验就得让调用方伪造一个 worker 标识，而伪造出来的东西会被写进留痕——
  规矩 10 说的那一族。替代闸门是**谓词 + 行锁**：tenant / document / kind 白名单 / `status ==
  PENDING` 四件，加一发 `FOR UPDATE` 把候选按住（领取侧走 `SKIP LOCKED`，于是 worker 是**绕开**
  这些行而不是被卡住）。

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

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import ColumnElement, or_, select, update
from sqlalchemy.orm import Session

from ..db.models import IngestJob
from ..db.models.enums import JobKind, JobStatus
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
    "discard_pending",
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


def _require_kind_whitelist(kinds: Collection[JobKind]) -> tuple[JobKind, ...]:
    """白名单：非空、逐个是成员、按声明序归一。三件事各挡一种静默。

    **空集合必须报错而不是当成「什么都不做」。** 传空的人以为自己什么都没判掉，实际拿到的是一个
    长度 0 的返回元组——与「本篇确实没有 pending 作业」逐字相同。`checks.require_limit` 的
    `limit=0` 那条是同一家族：下界一放开，故障就长得跟正常结果一样。

    **只认成员，不做裸串归一**（与 `claim._coerce_kinds` 刻意不同）。那一枚的入参来自 worker 的
    handler 注册表，链路上可能有配置与命令行，容错裸串有实际收益；这里的 `kinds` 是**我们自己
    模块里的一个常量**（软删白名单，见 `services/documents/removal.py`），容错它只会多养一份
    「什么算合法 kind」的判据——而这类判据有两份时，改的那一份通常是没人查的那一份。
    裸串的真下场也不是静默：`enum_column` 的绑定层会抛 `LookupError`，loud 但形状难看（规矩 21
    那族：我方 bug 走 500）。mypy 与绑定层两处都在，本函数因此不再重复第三遍。

    **归一到声明序**是为了让落到 SQL 的 `IN (...)` 逐字稳定。集合的迭代次序带
    `PYTHONHASHSEED`（`JobKind` 的哈希按成员名走），跨进程会漂；一旦有人拿语句文本对拍
    （`tests/sql_trace_support.py` 那族断言就是），绑定参数的顺序漂移会红成「谓词变了」。
    """
    wanted: set[JobKind] = set()
    for item in kinds:
        if not isinstance(item, JobKind):
            raise ValueError(f"kind 必须是 JobKind 成员（收到 {item!r}）")
        wanted.add(item)
    if not wanted:
        raise ValueError("kinds 不能为空：空集合一条也不会冻结，却返回一个看着正常的空元组")
    return tuple(kind for kind in JobKind if kind in wanted)


def discard_pending(
    session: Session,
    *,
    tenant_id: int,
    document_id: int,
    kinds: Collection[JobKind],
    now: datetime,
    error: str,
) -> tuple[int, ...]:
    """软删一篇文档时，把它**仍 pending** 的作业定点判死，返回真被翻成 `rejected` 的 id。

    这是第四枚终态通道，也是唯一一枚**调用方不是 worker** 的通道。分给它的只有一族事实：
    「这一行压根不必再跑，因为它的目标对象已经被删了」——与 `abandon` 那句「压根不该跑」同源，
    所以落同一个枚举值 `REJECTED`，**不用 `CANCELED`**（那一档全仓零写者、零读者、零成文语义，
    用它等于让删除端点成为一个没人定义过的状态的唯一产地；`canceled` 留给「用户主动取消作业」
    那一轮去定义）。

    **不能复用 `abandon`，两格都不满足**（这条推翻「永久通道已经落地，所以直接调它」那个顺手预期，
    是把它写进 docstring 的理由）：`abandon` 先过 `require_worker_id`——HTTP 侧没有 worker 身份，
    硬塞一个会抛裸 `ValueError`（越过 pydantic 的 `ValueError` 按规矩 21 是 500，把「运维配错」
    的形状都不给）；再走 `_require_holder`，那闸要 `status == RUNNING` **且**
    `locked_by == worker_id`，而目标行此刻是 pending、`locked_by` 恒 NULL，两格都撞，得到的是
    `LeaseLostError`——一句「租约被抢」的假话，真现场是压根没有过租约。伪造持有者还会污染留痕：
    判死这一行的人是一个 HTTP 调用方，那件事必须能从 `last_error` 读出来，而不是读成一个不存在的
    worker。

    三步形状照规矩 12（不信 rowcount，回读再判定）：

    1. `select(IngestJob.id)` 窄读 + `FOR UPDATE` 拿到候选 id。只取 id 一列：候选行不进 identity
       map，也就不需要 `populate_existing`（规矩 15 那句「别人已经改完」在这里由行锁与第二、三步
       的谓词一起挡）。
    2. `update(IngestJob).where(id IN 候选, tenant_id, status == PENDING)` 一次批量写
       `status / last_error / finished_at`。带 `status == PENDING` 的**第二遍**是安全网：万一候选
       在读与写之间被别处领走（真库上锁挡住了，SQLite 上 `FOR UPDATE` 是 no-op），那行不该被覆盖——
       覆盖掉一次已经发生的真实结果比留一条没判死的行更坏。
    3. 回读只筛 `id IN 候选 AND status == REJECTED`，翻成功的才算数。**rowcount 在这里答不出
       「判死了几条」**：本仓两侧（SQLAlchemy 的 MySQL dialect 连接期硬 OR 进 `CLIENT.FOUND_ROWS`，
       故与 SQLite 同为**匹配数**，2026-12-16 步 C' 现量，规矩 12 那句旧归因已撤）报的都是
       「谓词匹配到几行」，而匹配数把「本来就是 pending 但 UPDATE 写回同一个值」那一类算进去，
       拿它当 `jobs_rejected` 就是把计数建在一个不含「真的变了」这个信息的数上。

    **键是 `document_id`，不是 `version_id`。** 四条 hop 行两列都带，而 `ACL_RECOMPUTE` 行的
    `version_id` **恒 NULL**（`workers/dispatch.py`，理由是「带 version 就是只刷这一版那个滞留
    形状」）——按版本过滤恰好漏掉软删最该清的那一族：已删文档的主体集重算作业跑起来只会撞
    materialize 的 409，一路烧到 `failed`（fail-closed 但是噪声）。

    **只判 pending，不动 running。** 正在跑那一跳的持有者还在写 MySQL，把它强写成终态会让它的
    `succeed` / `fail` 撞 `_require_holder`，且那一次真实结果一起丢。running 那一支由 handler
    入口的软删判据在它**排下一跳之前**接住（同一轮的 worker 侧半件，落 `job_document_deleted`）。

    保留不写的列，逐条与 `abandon` 同一条取舍：`run_after` 不清（终态上给一个「下次可跑时间」是
    假承诺，旧值当留痕），`attempts` 不改（**pending 行也可能 attempts > 0**——`fail` 退回 pending
    时留着真实计数，这里判死同样不该篡改「这条被跑过几次」），租约列不动。**最后那条要读成空转的
    真话**：pending 行的 `locked_by` / `locked_at` 由 `claim` 的语义保证恒 NULL，我们既没保留也没
    清掉什么，只是没碰。写成「主动保留租约留痕」就是假话——留痕在那一列上压根不存在。

    文本由调用方给，本函数**不改写、不补前缀**，只过 `truncate_error_text`（列宽 `String(1024)`）。
    理由是留痕的整体形状只能有一个产地：`runner._failure_text` 折的是「异常类名: 消息 detail={…}」，
    这一族是 HTTP 侧的另一句人话；两处各拼一半，运维就没法知道 grep 什么能搜到这一列。

    **只 flush 不提交。** 提交点由两张 AST 配额表按数量钉：HTTP 侧唯一两处（普通请求的
    `get_session`、问答流式端点的答案线程），worker 侧全在 `workers/` 的 runner / heartbeat / loop
    三格里。本模块不在 worker 配额表里，**那是 `(0, 0)` 的默认值而不是豁免**——这里多一处
    `commit` 会红在 `test_only_the_step_driver_opens_a_transaction`，改表不是修法。

    **并发那一维只能到替身级。** SQLite 上 `FOR UPDATE` 被静默丢掉，「删除事务与 worker 领取同时
    盯着同一批 pending 行」这个交错在文件库上结构上跑不起来（库级写锁，见 `rules/workers.md` 心跳
    那一节）。SQLite 用例证的是**语句形状**（锁子句出现在 SQL 里、谓词带 tenant、回读真的发了），
    真库上的实际串行性属步 AC 的 `*_mysql.py` 档。
    """
    moment = require_naive_utc(now, "now")
    scope = require_positive_id("tenant_id", tenant_id)
    target = require_positive_id("document_id", document_id)
    wanted = _require_kind_whitelist(kinds)

    candidates = tuple(
        session.scalars(
            select(IngestJob.id)
            .where(
                IngestJob.tenant_id == scope,
                IngestJob.document_id == target,
                IngestJob.kind.in_(wanted),
                IngestJob.status == JobStatus.PENDING,
            )
            .order_by(IngestJob.id.asc())
            .with_for_update()
        ).all()
    )
    if not candidates:
        # 早退不发 UPDATE：本篇没有待判死的行是正常结果（重放第二发、或全链早已跑完）。
        # 但「没候选」与「没查」在返回值上同形，所以调用方只在真的调过之后取这个数。
        return ()

    session.execute(
        update(IngestJob)
        .where(
            IngestJob.id.in_(candidates),
            IngestJob.tenant_id == scope,
            IngestJob.status == JobStatus.PENDING,
        )
        .values(
            status=JobStatus.REJECTED,
            last_error=truncate_error_text(error),
            finished_at=moment,
        )
    )

    return tuple(
        session.scalars(
            select(IngestJob.id)
            .where(
                IngestJob.id.in_(candidates),
                IngestJob.status == JobStatus.REJECTED,
            )
            .order_by(IngestJob.id.asc())
        ).all()
    )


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
