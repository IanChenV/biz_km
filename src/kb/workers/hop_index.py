"""INDEX 这一跳：把版本放行（激活）→ 同事务排一条 `ACL_RECOMPUTE`。

六条跨 handler 的口径住在 `handlers.py` 的模块 docstring 里；「激活与物化的次序、只做首版、
零索引 RPC、只 flush」四条住在 `services/ingest/activation.py` 的模块 docstring 里。本文件只放
**壳**这一层独有的四处，它们都是接线形状而不是业务判据：

- **先写完激活列，再排下游。** `activate_version` 与 `dispatch_acl_change` 那两行的先后是本壳
  唯一的顺序内容：激活被拒（兄弟版本占位、档位不对、坐标缺）时一条 job 都不许排。反过来排的
  代价不在提交后的终态里（`runner.run_once` 抛出时回滚整个 unit of work，两种排法落库相同），
  只在「抛出那一刻」看得见——`hop_chunk` 的 16 发变异里唯一存活的那一发就是「推档与排下一跳
  换序」，补的正是这一族断言。同一事务内的先后不需要并发就能观察。
- **派发留在 workers 侧，不塞进 `activation.py`。** 换来两件事：`activation` 保持零 `workers/*`
  业务依赖（它只借 `workers/checks.py` 的形状守卫，与 `keys.py` / `intake.py` 同例），以及提交权
  仍然只在 `runner.run_once`（口径 2，本文件的 AST 配额是默认的 `(0, 0)`）。
- **本跳零索引 RPC。** 因此参数表里没有 `client` / `bucket` / 向量侧依赖——这不是还没接，是设计
  声明，由 `tests/test_workers_index.py::test_the_handler_takes_no_object_store_or_vector_client`
  钉住形状。CLAUDE.md 规矩 13（索引侧读要显式 `Strong`）在这一跳根本不适用。

- **这一跳排出的下游继承上游那一行的 `request_id`（0010 起），且它继承的不是「自己这一跳」的。**
  worker 这一跳没有请求——常驻循环在进程里跑，`ActorContext` 不在栈上。所以这里传的是
  `job.request_id`，也就是**排起 INDEX 那一跳的上游作业**记着的那枚（链上是受理那次请求的）。
  换一种写法（worker 自己造一枚）会把「没有请求」说成「有一个我们造的请求」，而那一枚 id 从此
  与上游链断开——`request_id` 唯一的用途就是「按它把一条链找回来」，断一处就找不回整条。
  `None` 也照样传：上游若是 0010 之前的历史行或没有请求上下文的通路，继承到的就是 NULL，
  本层不许兜底（`queue._require_request_id` 与 `dispatch` 那两处都是透传位，理由同源）。

`dispatch_acl_change` 在这里第一次有了生产调用方（该模块此前自陈「零生产调用方」）。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime

from sqlalchemy.orm import Session

from ..db.models.common import utc_now
from ..db.models.enums import JobKind
from ..services.acl import AclTrigger
from ..services.ingest import ActivationResult, activate_version
from ..services.ingest.keys import hop_dedupe_key
from .claim import ClaimedJob
from .dispatch import dispatch_acl_change
from .handlers import require_document_alive, require_job_id, resolve_document_id
from .runner import JobHandler

__all__ = ["build_index_handler"]

#: `on_drift` 的三族留痕原因。写成常量：这是给人读也给人比的串，散着写迟早各自改一次。
#: 三族话术刻意不共用关键词（空主体 / 重放 / 回滚）——按 reason 分族 grep 是运维唯一的读法，
#: 合并成一句「激活完成」在功能上无感，在意的是留痕侧（规矩 10），所以互斥性由用例钉住。
_REASON_EMPTIED = "物化出空主体集（收权结果不是错误，仍照激活，见 activation 的裁决）"
_REASON_REPLAY = "租约易主后重放：这一版本来就已生效，本次没有新放行"
_REASON_ROLLBACK = "把 STALE 版本回滚放行（INDEX 是唯一能走这条迁移边的写者）"

#: 三族话术的合集，供「互不顶替」那条用例按集合比而不是按下标比。
_REASONS: tuple[str, ...] = (_REASON_EMPTIED, _REASON_REPLAY, _REASON_ROLLBACK)


def build_index_handler(
    *,
    clock: Callable[[], datetime] = utc_now,
    on_drift: Callable[[Mapping[str, object]], None] | None = None,
) -> JobHandler:
    """装出一个 INDEX handler：激活版本 + 物化主体集 + 同事务排 `ACL_RECOMPUTE`。

    `clock` 必须给 naive UTC，且**一次运行只读一次**：激活写的时间戳与物化写的是同一时刻，分两次
    读会让同一批 `document_acl` 行跨秒长出两种时间戳（与 `loop.py` 第一条口径同一件事）。传了 aware
    的会在 `activate_version` 入口以 `ValueError` 拒掉，且排在任何写入之前。

    批次的幂等段用**本跳自己的幂等键**（`hop_dedupe_key(INDEX, version_id, job.attempts)`）：同
    attempt 重放折叠成一条 `ACL_RECOMPUTE`，换新 attempt 自然重排。轮次段取 `job.attempts`（领取后
    的计数）而不是 `FIRST_ATTEMPT`——写死第一轮会让「第 2 轮重放排出的那条」撞上第一轮已终态的行，
    `enqueue` 回读旧行直接返回，表现是「激活重跑了、索引主体集没重刷」且零报错。

    `on_drift` 排在派发**之后**：它说的是「这次激活里有什么值得说」，而派发失败时整个 unit of work
    会回滚，一条随回滚一起丢的痕本来就不是读数。它一概不参与判定，也不能抛（`handlers.py` 口径 4）。
    """

    def handle(session: Session, job: ClaimedJob) -> None:
        version_id = require_job_id("version_id", job.version_id, job=job)
        document_id = resolve_document_id(session, job=job, version_id=version_id)
        # 这一跳的墓碑判定最靠近「对外可见」：activate_version 是 Document.is_active 与
        # document.current_version_id 的唯一写者，放行就等于把已删文档翻成现役并排出 ACL 重写。
        require_document_alive(session, job=job, document_id=document_id)
        result = activate_version(
            session,
            tenant_id=job.tenant_id,
            document_id=document_id,
            version_id=version_id,
            now=clock(),
        )
        dispatch_acl_change(
            session,
            tenant_id=job.tenant_id,
            trigger=AclTrigger.VERSION_ACTIVATED,
            document_id=document_id,
            batch=hop_dedupe_key(JobKind.INDEX, version_id, job.attempts),
            # 四跳里只有 INDEX 这一跳会**再排一条别的族的作业**，所以「链上同一枚 id」在这里
            # 断成一跳是有可能的：这条 ACL_RECOMPUTE 挂的是**受理那次请求**的 id，不是 INDEX
            # 这一跳自己的（worker 这一跳没有请求）。这正是继承要的形状——见本文件模块口径
            request_id=job.request_id,
        )
        if on_drift is not None:
            _report_activation_drift(on_drift, job=job, version_id=version_id, result=result)

    return handle


def _report_activation_drift(
    on_drift: Callable[[Mapping[str, object]], None],
    *,
    job: ClaimedJob,
    version_id: int,
    result: ActivationResult,
) -> None:
    """三族痕：空主体、重放、回滚。三族可以同时成立（一次 STALE 的重放确实既回滚又重放），
    所以**不 early-return**——与 `hop_parse` / `hop_chunk` / `hop_acl` 同一形状。

    干净的首次激活一条都不发：否则每篇新文档自带一条噪声，而噪声一多没人看。首版激活在这条链上
    是常态，它的「什么都没发生」就是最该沉默的那种完成。
    """
    materialized = result.materialized
    if materialized.emptied:
        on_drift(
            {
                "job_id": job.job_id,
                "version_id": version_id,
                "document_id": result.document_id,
                "reason": _REASON_EMPTIED,
            }
        )
    if result.replayed:
        on_drift(
            {
                "job_id": job.job_id,
                "version_id": version_id,
                "document_id": result.document_id,
                "reason": _REASON_REPLAY,
                "acl_version": materialized.acl_version,
            }
        )
    if result.rolled_back:
        on_drift(
            {
                "job_id": job.job_id,
                "version_id": version_id,
                "document_id": result.document_id,
                "reason": _REASON_ROLLBACK,
                "status_before": result.status_before,
            }
        )
