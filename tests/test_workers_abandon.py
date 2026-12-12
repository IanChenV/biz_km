"""永久失败通道：`settle.abandon` 与 `runner._run_one` 的分诊。

与 `tests/test_workers_claim.py` 分开写是因为那边已 2100+ 行（超本仓库的单文件口径），
另起一文件的先例见 `tests/test_workers_failure_text.py`。基准时刻与 `_reload` 的写法在这里重抄
一份而不是抽公共模块：把两个测试文件绑在一起会让「改 T0」变成一次跨文件改动，而这两个常量
本身没有需要保持一致的理由。

这一族用例存在的根因是 `handlers.py` 里那条已销的记账：「版本行不存在」这类任务跑一百次也不会
变好，此前只能先烧完 `max_attempts` 再落 `failed`。分家的理由（以及新值为什么必须追加在 ENUM
末尾）写在 `migrations/versions/0005_job_rejected_status.py`；判据为什么挂在错误类上而不是
`http_status` 上，写在 `tests/test_core_error_permanence.py`。这里只管落库之后的形状。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.orm import Session

from factories import make_document, make_kb, make_tenant, make_version
from kb.core.errors import AppError
from kb.db.models import DocumentVersion, IngestJob
from kb.db.models.enums import JobKind, JobStatus
from kb.db.models.job import CLAIM_TIMEOUT_SECONDS
from kb.services.parsing.errors import UnsupportedFormatError
from kb.workers import (
    JobHandler,
    JobSettlement,
    JobStateError,
    LeaseLostError,
    claim_next_jobs,
    enqueue,
    reclaim_stale,
    run_once,
)
from kb.workers.settle import abandon

#: 与 `test_workers_claim.py` 同一基准时刻（本文件独立，不复用那个模块的私有常量）
T0 = datetime(2026, 5, 1, 12, 0, 0)
WORKER = "worker-a"

#: 租约已过、且远够不到回收器的扫描线
LEASE_OVER = T0 + timedelta(seconds=CLAIM_TIMEOUT_SECONDS + 1)


def _reload(session: Session, job_id: int) -> IngestJob:
    """读回库里真值而不是 identity map 里的内存对象（同 `test_workers_claim.py` 的理由）。"""
    session.expire_all()
    row = session.get(IngestJob, job_id)
    assert row is not None
    return row


def _claimed(db_session: Session, *, max_attempts: int = 3, **kwargs: object) -> IngestJob:
    """建一条已被我领走的 running 行：结算的三道前置（存在、running、我是持有者）齐了。"""
    job = enqueue(
        db_session,
        tenant_id=1,
        kind=JobKind.PARSE,
        max_attempts=max_attempts,
        **kwargs,  # type: ignore[arg-type]
    )
    claim_next_jobs(db_session, worker_id=WORKER, now=T0)
    return job


def _raising(error: BaseException) -> JobHandler:
    def handler(_session: Session, _job: object) -> None:
        raise error

    return handler


def test_abandon_lands_the_rejected_terminal_state(db_session: Session) -> None:
    """判死落 `rejected` 并写 `finished_at`：它与 `failed` 的差别是排查方向，必须分列读得出来。"""
    job = _claimed(db_session)

    settled = abandon(
        db_session,
        job_id=job.id,
        worker_id=WORKER,
        now=T0 + timedelta(seconds=20),
        error="格式不支持",
    )
    assert settled.status is JobStatus.REJECTED

    fresh = _reload(db_session, job.id)
    assert fresh.status == JobStatus.REJECTED.value
    assert fresh.finished_at == T0 + timedelta(seconds=20)
    assert fresh.last_error == "格式不支持"


def test_abandon_does_not_burn_the_retry_budget(db_session: Session) -> None:
    """**这是本通道存在的全部理由**：`max_attempts=3` 且只跑过一次，也直接判死。

    与 `fail` 的分界正在这里——`fail` 要看 `attempts >= max_attempts`，永久失败不看计数。
    `attempts` 保留真值（1）而不是凑成 3：它是「这条被跑过几次」的唯一账，判死不该改写历史。
    """
    job = _claimed(db_session, max_attempts=3)

    settled = abandon(db_session, job_id=job.id, worker_id=WORKER, now=T0, error="不该进来")

    fresh = _reload(db_session, job.id)
    assert settled.attempts == 1
    assert fresh.attempts == 1
    assert fresh.max_attempts == 3
    assert fresh.status == JobStatus.REJECTED.value


def test_abandon_never_schedules_a_next_run(db_session: Session) -> None:
    """判死**不新写** `run_after`：终态上给一个「下次可跑时间」是假承诺（同 `fail` 落终态那一支）。

    两个方向都要测，否则把 `next_run_after(...)` 塞进 `abandon` 也能让本条的一半通过：
    NULL 的行判死后仍是 NULL（没凭空造出时刻）；原本带退避时刻的行判死后仍是**那个旧值**
    （历史留痕，与 `test_the_attempt_cap_boundary_is_a_pair` 同一条取舍）。清掉它是第三种策略，
    本模块已有「终态保留租约列」的先例，不在此处开第四种。
    """
    clean = _claimed(db_session)
    stale = _claimed(db_session)
    stale.run_after = T0 - timedelta(minutes=5)
    db_session.flush()

    abandon(db_session, job_id=clean.id, worker_id=WORKER, now=T0, error="撞红线")
    abandon(db_session, job_id=stale.id, worker_id=WORKER, now=T0, error="撞红线")

    assert _reload(db_session, clean.id).run_after is None
    assert _reload(db_session, stale.id).run_after == T0 - timedelta(minutes=5)


def test_a_rejected_row_is_neither_claimable_nor_reclaimable(db_session: Session) -> None:
    """`claim` 只认 pending、`reclaim` 只扫 running——判死的行天然出队，不需要新增谓词。

    这一条是 0005 口径 3（「不回填、不动既有行」）的实际兑现处。若哪天 `claim` 放宽成
    「pending 或 rejected」，这里会红，而那句改动要的是一次重新裁决，不是顺手。
    """
    job = _claimed(db_session)
    abandon(db_session, job_id=job.id, worker_id=WORKER, now=T0, error="判死")

    assert claim_next_jobs(db_session, worker_id="worker-b", now=LEASE_OVER) == ()
    assert reclaim_stale(db_session, now=LEASE_OVER + timedelta(days=30)).total == 0
    assert _reload(db_session, job.id).status == JobStatus.REJECTED.value


def test_the_lease_columns_stay_on_a_rejected_row_as_forensics(db_session: Session) -> None:
    """不清 `locked_by` / `locked_at`：判死这条路上没人会重领它，留着就是「谁在何时判的」。

    与 `succeed` / `fail` 落终态那一支同一条取舍（见 `settle.py` 模块 docstring）。这里钉的是
    「新通道不许开第三种清理策略」，理由与上一条里那句「第三种策略」是同一件事的两面。
    """
    job = _claimed(db_session)

    abandon(db_session, job_id=job.id, worker_id=WORKER, now=T0, error="判死")

    fresh = _reload(db_session, job.id)
    assert fresh.locked_by == WORKER
    assert fresh.locked_at == T0


def test_a_non_holder_cannot_abandon(db_session: Session) -> None:
    """非持有者 → `LeaseLostError`。三条结算共用 `_lock_job` + `_require_holder`，
    **不开第二条租约判定路径**：多一处自己判持有者，就多一处判错的自由。

    与下一条分开写是因为两句红话对应运维两种处置：这里说的是「两个 worker 撞上了」，
    那里说的是「这一行根本不该再被结算」。
    """
    job = _claimed(db_session)

    with pytest.raises(LeaseLostError):
        abandon(db_session, job_id=job.id, worker_id="worker-b", now=T0, error="僵尸判的死")
    assert _reload(db_session, job.id).status == JobStatus.RUNNING.value


@pytest.mark.parametrize(
    "status",
    [JobStatus.PENDING, JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.REJECTED],
)
def test_abandon_only_works_on_a_running_row(db_session: Session, status: JobStatus) -> None:
    """非 running 一律 `JobStateError`。带 `REJECTED` 自己：判死不可重复施加，
    否则「第二次判死」会把 `finished_at` 与 `last_error` 换成另一套说法，审计就对不上账。
    """
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE)
    job.status = status
    job.locked_by = WORKER
    job.locked_at = T0
    db_session.flush()

    with pytest.raises(JobStateError):
        abandon(db_session, job_id=job.id, worker_id=WORKER, now=T0, error="boom")
    assert _reload(db_session, job.id).status == status.value


def test_abandon_on_an_absent_job_is_a_state_error(db_session: Session) -> None:
    with pytest.raises(JobStateError):
        abandon(db_session, job_id=999_999, worker_id=WORKER, now=T0, error="boom")


def test_abandon_keeps_the_settlement_snapshot_shape(db_session: Session) -> None:
    """出口与原语一致：`JobSettlement` 快照，不是 `IngestJob` 实体（否则调用方能改状态机）。"""
    job = _claimed(db_session)

    settled = abandon(db_session, job_id=job.id, worker_id=WORKER, now=T0, error="boom")

    assert isinstance(settled, JobSettlement)
    assert not isinstance(settled, IngestJob)


def test_abandon_validates_now_and_worker_id_before_touching_the_row(
    db_session: Session,
) -> None:
    """入参校验与另两条结算同一条边界：带时区的 `now`、非字符串的 `worker_id` 在触库前就拒。"""
    job = _claimed(db_session)

    with pytest.raises(ValueError):
        abandon(db_session, job_id=job.id, worker_id=WORKER, now=T0.replace(tzinfo=UTC), error="x")
    with pytest.raises(ValueError):
        abandon(db_session, job_id=job.id, worker_id=7, now=T0, error="x")  # type: ignore[arg-type]
    assert _reload(db_session, job.id).status == JobStatus.RUNNING.value


# ---------------------------------------------------------------------------
# runner 的分诊
# ---------------------------------------------------------------------------


def test_run_once_abandons_on_a_permanent_error(db_session: Session) -> None:
    """handler 抛永久族 → 判死，且**第一轮就判**：不退避、不重排。"""
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE, max_attempts=3)

    results = run_once(
        db_session,
        worker_id=WORKER,
        now=T0,
        handlers={JobKind.PARSE: _raising(UnsupportedFormatError("扩展名与 magic bytes 对不上"))},
    )

    assert [r.settled_as for r in results] == [JobStatus.REJECTED]
    assert results[0].succeeded is False
    fresh = _reload(db_session, job.id)
    assert fresh.status == JobStatus.REJECTED.value
    assert fresh.attempts == 1


def test_run_once_keeps_the_cause_on_a_row_that_gets_no_second_chance(
    db_session: Session,
) -> None:
    """`error` 仍是异常对象本身（调用方要能 `logger.exception`），且折出来的文本要带 detail。

    判死的行没有第二次运行去暴露更多线索，`last_error` 因此是这一列上唯一的现场——
    `_failure_text` 折 detail 在这一族上比在重试族上重要，这条钉的是那个「更重要」不是巧合。
    """
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE)
    boom = UnsupportedFormatError("伪装扩展名", detail={"magic": "MZ"})

    results = run_once(
        db_session, worker_id=WORKER, now=T0, handlers={JobKind.PARSE: _raising(boom)}
    )

    assert results[0].error is boom
    stored = _reload(db_session, job.id).last_error or ""
    assert "伪装扩展名" in stored
    assert "MZ" in stored


def test_run_once_still_requeues_on_a_retryable_app_error(db_session: Session) -> None:
    """哨兵：状态族 409（`LeaseLostError`）从 handler 里抛出时**继续走重试**。

    这条防的是最省事的错写法——`isinstance(exc, ConflictError)` 或 `http_status == 409` 就判死。
    `LeaseLostError` 恰是 409，且正是「下一次跑就能化解」的形状。
    """
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE, max_attempts=3)

    results = run_once(
        db_session,
        worker_id=WORKER,
        now=T0,
        handlers={JobKind.PARSE: _raising(LeaseLostError("拿不准是不是我的行"))},
    )

    assert [r.settled_as for r in results] == [JobStatus.PENDING]
    fresh = _reload(db_session, job.id)
    assert fresh.status == JobStatus.PENDING.value
    assert fresh.run_after is not None


def test_run_once_still_requeues_on_a_bare_value_error(db_session: Session) -> None:
    """规矩 21：越过 pydantic 逃出来的 `ValueError` 是我方 bug，不是内容非法。

    bug 会被修，所以它天然可重试——判死等于让一次代码缺陷永久占一行终态，
    而运维读到的是「这个文件有问题」，方向完全错。
    """
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE, max_attempts=3)

    results = run_once(
        db_session,
        worker_id=WORKER,
        now=T0,
        handlers={JobKind.PARSE: _raising(ValueError("脏 ordinal"))},
    )

    assert [r.settled_as for r in results] == [JobStatus.PENDING]
    assert _reload(db_session, job.id).status == JobStatus.PENDING.value


def test_run_once_still_exhausts_the_budget_on_a_transient_failure(db_session: Session) -> None:
    """`fail` 的老路径一条没动：可重试失败仍烧预算、到上限落 `failed`（不是 `rejected`）。

    两个终态并存之后最坏的事是它们悄悄互换——那会让「上游坏了」与「这文件不该进来」
    在同一条 SQL 里读不出来（规矩 10）。
    """
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE, max_attempts=1)

    run_once(
        db_session,
        worker_id=WORKER,
        now=T0,
        handlers={JobKind.PARSE: _raising(AppError("上游 503"))},
    )

    fresh = _reload(db_session, job.id)
    assert fresh.status == JobStatus.FAILED.value
    assert fresh.attempts == 1


def test_abandoning_leaves_the_version_row_alone(db_session: Session) -> None:
    """判死不推 `DocumentVersion.status`：作业与版本是两个主体的状态，联动要一个新的降级码
    （`degraded_codes` 那一族），属下一步。今天留下的形状是「job rejected、版本停在原状态」——
    这条把它钉成**已知**而不是待查。
    """
    tenant = make_tenant(db_session, slug="abandon-forensics")
    kb = make_kb(db_session, tenant)
    document = make_document(db_session, tenant, kb)
    version = make_version(db_session, tenant, document)
    job = enqueue(
        db_session,
        tenant_id=tenant.id,
        kind=JobKind.PARSE,
        document_id=document.id,
        version_id=version.id,
    )
    claim_next_jobs(db_session, worker_id=WORKER, now=T0)
    before = db_session.get(DocumentVersion, version.id)
    assert before is not None
    before_status = before.status

    abandon(db_session, job_id=job.id, worker_id=WORKER, now=T0, error="格式不支持")

    db_session.expire_all()
    after = db_session.get(DocumentVersion, version.id)
    assert after is not None
    assert after.status == before_status
    assert _reload(db_session, job.id).status == JobStatus.REJECTED.value
