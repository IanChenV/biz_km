"""INDEX 这一跳的薄壳（步 I，壳半边）：激活版本 → 同事务排一条 `ACL_RECOMPUTE`。

`services/ingest/activation.py` 把「这一版对外生效」写进 MySQL；本文件负责的是**接线**——从领取
快照取坐标、把时钟交下去、然后在激活落成之后调 `workers/dispatch.py`（该模块自陈「零生产调用方」，
这里是第一个）。用例分四族：

1. **排下一跳的形状**：恰一条 `ACL_RECOMPUTE`，`trigger` 是 `version_activated`，`document_id`
   走列、`version_id` 恒为 `None`（ACL 的作用域是文档，带 version 会把 EMBED 那套「一版一条」
   混进来，而那恰是撤销滞留的形状），`dedupe_key` 的 batch 段取自本跳的幂等键、轮次段取自
   `job.attempts`。
2. **顺序**：激活被拒时一条 job 都不排。这一条不靠并发就能观察（同事务内的先后），且它是全份
   用例里唯一看得见这两行先后的地方——`runner.run_once` 抛出时回滚整个 unit of work，两种排法
   的提交后终态**相同**（`hop_chunk` 的 16 发变异里唯一存活的那一发就是这个）。
3. **两条结算通道分岔**：兄弟版本占位 → `rejected` 且 `attempts == 1`；档位不对 → 退回 pending
   并写 `run_after`。同一个 runner、同一个 handler，只因错误的 `is_permanent` 不同就分岔，两条
   一起看才说明判死通道不是为某个 handler 定制的。
4. **留痕**：三族 reason 关键词互斥（空主体 / 重放 / 回滚），首切干净不发痕；`on_drift=None`
   时等于不记，本模块不 import `logging`。

参数表本身是一条断言：`build_index_handler` 只收 `clock` 与 `on_drift`——**没有** `client`、
没有 `bucket`、没有向量侧依赖。这不是省事，是「本跳零索引 RPC」这句设计声明的可执行形式（规矩 13
的显式 `Strong` 因此在本步根本不适用）。有 `test_the_handler_takes_no_object_store_or_vector_client`
钉着，免得下一个加参数的人以为这里本来就该有个 client。

**并发那一维与 activation 那一份同一取舍**：SQLite 的库级写锁让「handler 正在跑时另一连接提交」
结构上跑不起来，所以断的都是同事务内的顺序与语句形状。真串行属步 L。
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime
from inspect import signature
from typing import Any

import pytest
from sqlalchemy import String, cast, create_engine, event, select
from sqlalchemy import text as raw_sql
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

import factories as f
import kb.workers.hop_index as hop_index
from acl_materialize_support import seed_document
from kb.db.base import Base
from kb.db.models import Document, DocumentVersion, IngestJob, Tenant
from kb.db.models.enums import AclLevel, JobKind, JobStatus, VersionStatus
from kb.services.acl import AclTrigger
from kb.workers import ClaimedJob, JobHandler, enqueue, run_once
from kb.workers.hop_index import build_index_handler
from sql_trace_support import traced, transaction_verdicts, updates

#: 领取时刻：naive UTC，与 parse / chunk 两份同一基准
T0 = datetime(2026, 5, 1, 9, 0, 0)
WORKER = "worker-index"

#: 种进 INDEX 快照的请求 id（0010 起的列）。INDEX 是唯一会**再排一条别的族**的 worker 跳，
#: 所以这一枚是「继承链跨过派发」这一格唯一能喂进去的值——见下面两发放空的用例。
REQUEST = "req-index-seed"

#: 三族留痕的 reason 必含子串。按**子串**认（同 parse / chunk）：把中文文案抽成两侧共享的常量
#: 会让「改一句人读的话」红掉一条本想说「这三国互不顶替」的结构断言
EMPTY_HINT = "空主体"
REPLAY_HINT = "重放"
ROLLBACK_HINT = "回滚"


@pytest.fixture
def engine(tmp_path: Any) -> Iterator[Engine]:
    """文件库：要第二条连接的可见性与 engine 事件，内存库都给不出（同 parse / chunk 那两份）。"""
    import kb.db.models  # noqa: F401  # 登记全部模型，否则外键表不存在

    bound = create_engine(f"sqlite:///{tmp_path / 'index.db'}")

    @event.listens_for(bound, "connect")
    def _enable_fk(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bound)
    try:
        yield bound
    finally:
        bound.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    with Session(engine) as bound:
        yield bound


# ---------------------------------------------------------------------------
# 种子与探针
# ---------------------------------------------------------------------------


def seed(
    session: Session,
    *,
    status: VersionStatus = VersionStatus.READY,
    level: AclLevel = AclLevel.PUBLIC,
    indexed: bool = True,
    request_id: str | None = REQUEST,
) -> ClaimedJob:
    """一篇「块写完、向量算完、还没放行」的文档——EMBED 结算之后的真实形状。

    作者与部门都真插了行（`seed_document` 的口径），且档位默认 PUBLIC：这样物化一定非空，
    「首切干净不发痕」那条才有对照。`indexed_at` 写上：本跳一个字节都不该重述它。

    `request_id` 默认给一枚种子值而**不是** None：这一跳的快照取自库里上游那一行，而 worker 侧
    根本没有请求上下文，所以「非空」才是继承要落的形状。默认给 None 会让那条继承用例在实现
    **漏传**时照样绿（`None == None`），而「漏传」恰是这一格唯一要挡的错。放空的对照另走
    `request_id=None` 那条用例，两发放一起才分得开「继承」与「兜底造一枚」。
    """
    tenant, _kb, document, _author, _dept = seed_document(session, level=level)
    version = f.make_version(
        session,
        tenant,
        document,
        status=status,
        indexed_at=T0 if indexed else None,
    )
    session.flush()
    return ClaimedJob(  # type: ignore[arg-type]
        job_id=31,
        tenant_id=tenant.id,
        kind=JobKind.INDEX,
        document_id=document.id,
        version_id=version.id,
        payload={},
        attempts=2,
        max_attempts=3,
        dedupe_key=f"index:{version.id}:a2",
        request_id=request_id,
        started_at=T0,
        worker_id=WORKER,
        claimed_at=T0,
    )


def run_index(
    session: Session,
    job: ClaimedJob,
    *,
    clock: datetime = T0,
    drift: list[Any] | None = None,
) -> Any:
    """跑一次 handler（不 flush：事务归属在 runner，口径 2）。返回时钟是为了数调用次数。"""
    bound = _fixed_clock(clock)
    handler = build_index_handler(
        clock=bound,
        on_drift=None if drift is None else drift.append,
    )
    handler(session, job)
    return bound


def _fixed_clock(moment: datetime) -> Any:
    """可数次的常量时钟：`test_the_clock_is_read_once_per_job` 要的是调用次数。"""
    calls: list[datetime] = []

    def clock() -> datetime:
        calls.append(moment)
        return moment

    clock.calls = calls  # type: ignore[attr-defined]
    return clock


def index_handlers() -> dict[JobKind, JobHandler]:
    """runner 用例的 `handlers` 参数：只装 INDEX。

    刻意**不装** ACL_RECOMPUTE——排出来的那条 job 若在同一轮被领走，它写的账就会混进本跳的读数里。
    注册四个 hop 属步 K，这里不是遗漏。
    """
    return {JobKind.INDEX: build_index_handler(clock=_fixed_clock(T0))}


def version_view(session: Session, version_id: int) -> dict[str, Any]:
    names = ("status", "is_active", "indexed_at")
    row = session.execute(
        select(
            cast(DocumentVersion.status, String()),
            DocumentVersion.is_active,
            DocumentVersion.indexed_at,
        ).where(DocumentVersion.id == version_id)
    ).one()
    return dict(zip(names, row, strict=True))


def pointer_of(session: Session, document_id: int) -> int | None:
    value = session.execute(
        select(Document.current_version_id).where(Document.id == document_id)
    ).scalar_one()
    return None if value is None else int(value)


def acl_jobs(session: Session, tenant_id: int) -> list[dict[str, Any]]:
    """本租户下 `ACL_RECOMPUTE` 那几条的账目列，按 id 升序。逐列取数（枚举脏值不加载实体）。"""
    rows = session.execute(
        select(
            IngestJob.id,
            IngestJob.kind,
            IngestJob.document_id,
            IngestJob.version_id,
            IngestJob.dedupe_key,
            IngestJob.payload,
            IngestJob.status,
            IngestJob.request_id,
        )
        .where(IngestJob.tenant_id == tenant_id, IngestJob.kind == JobKind.ACL_RECOMPUTE.value)
        .order_by(IngestJob.id)
    ).all()
    names = (
        "id",
        "kind",
        "document_id",
        "version_id",
        "dedupe_key",
        "payload",
        "status",
        "request_id",
    )
    return [dict(zip(names, row, strict=True)) for row in rows]


def plant_active_sibling(session: Session, job: ClaimedJob) -> int:
    """同文档另一版正在生效（`is_active=True`）。生产今天产不出来，见 activation 那一份的说明。"""
    tenant = session.get(Tenant, job.tenant_id)
    document = session.get(Document, job.document_id)
    assert tenant is not None and document is not None
    sibling = f.make_version(
        session, tenant, document, 2, status=VersionStatus.READY, is_active=True
    )
    session.flush()
    return int(sibling.id)


def force_status(session: Session, version_id: int, value: str) -> None:
    """绕开 ORM 写状态列：`enum_column` 的绑定处理会拒枚举外的值，脏行本来就只从这条路进来。"""
    session.execute(
        raw_sql("UPDATE document_version SET status = :v WHERE id = :i"),
        {"v": value, "i": version_id},
    )
    session.flush()


# ---------------------------------------------------------------------------
# 1. 排下一跳的形状
# ---------------------------------------------------------------------------


def test_the_hop_activates_the_version_and_moves_the_pointer(session: Session) -> None:
    """壳把服务接通了：两列都落住，且 `indexed_at` 一个字节没动。"""
    job = seed(session)
    before = version_view(session, int(job.version_id))

    run_index(session, job)

    assert version_view(session, int(job.version_id))["is_active"] is True
    assert pointer_of(session, int(job.document_id)) == job.version_id
    assert version_view(session, int(job.version_id))["indexed_at"] == before["indexed_at"]


def test_it_queues_exactly_one_acl_recompute(session: Session) -> None:
    """`dispatch_acl_change` 的第一个生产调用点真的排出了那一行。

    这是本步在整个链路里的存在理由：在此之前权限变更排不进索引，撤销没有生效路径。
    """
    job = seed(session)
    run_index(session, job)
    queued = acl_jobs(session, job.tenant_id)
    assert len(queued) == 1
    row = queued[0]
    assert row["kind"] == JobKind.ACL_RECOMPUTE.value
    assert row["status"] == JobStatus.PENDING.value


def test_the_queued_job_carries_the_document_not_the_version(session: Session) -> None:
    """`document_id` 走列、`version_id` 恒 `None`、payload 只有 `trigger`。

    三条都在 `dispatch.py` 的口径 3 / 4 里定过，这里是它第一次被真调用方走一遍：带 version_id 会
    把 EMBED 那套「一版一条」的坐标语义混进来，而「只刷这一版」恰是撤销滞留的形状。
    """
    job = seed(session)
    run_index(session, job)
    row = acl_jobs(session, job.tenant_id)[0]
    assert row["document_id"] == job.document_id
    assert row["version_id"] is None
    assert row["payload"] == {"trigger": AclTrigger.VERSION_ACTIVATED.value}


def test_the_batch_is_this_hops_idempotency_key(session: Session) -> None:
    """batch 段是本跳的幂等键 `index:{version_id}:a{attempts}`，不是固定串。

    写死一个串（或漏掉轮次段）会让「一周后同一文档又激活一次」撞进同一批而**被幂等吃掉**——
    撤销静默不生效，正是最难查的那类越权。轮次段取 `job.attempts`（快照是 2，不是 1）。
    """
    job = seed(session)
    run_index(session, job)
    key = str(acl_jobs(session, job.tenant_id)[0]["dedupe_key"])
    assert key == f"acl_recompute:version_activated:{job.document_id}:index:{job.version_id}:a2"


def test_a_second_attempt_gets_a_fresh_batch(session: Session) -> None:
    """同一版本第 3 轮跑出来的键与第 2 轮不同：两行 job，而不是第二轮被折叠进第一轮的终态行。"""
    job = seed(session)
    run_index(session, job)
    run_index(session, replace(job, attempts=3, dedupe_key=f"index:{job.version_id}:a3"))
    keys = [str(row["dedupe_key"]) for row in acl_jobs(session, job.tenant_id)]
    assert len(keys) == 2
    assert keys[0] != keys[1]


def test_the_queued_acl_job_inherits_the_upstream_request(session: Session) -> None:
    """派发出的 `ACL_RECOMPUTE` 挂**上游那一行**的 id，不是本跳自己造的。

    这是四跳里唯一会跨派发族的一格：INDEX 这一跳没有请求（常驻循环在进程里跑，`ActorContext`
    不在栈上），所以传下去的只能是领取快照里带着的那枚——链上它属于受理那次请求。
    本跳顺手也是 `dispatch_acl_change` 的 `request_id` 透传位唯一被真调用方走的一遍。
    """
    job = seed(session)
    run_index(session, job)

    assert [row["request_id"] for row in acl_jobs(session, job.tenant_id)] == [REQUEST]


def test_an_upstream_without_request_leaves_the_acl_job_null(session: Session) -> None:
    """与上一发放空对照：上游是 NULL（0010 之前的历史行、或没有请求上下文的通路）就仍写 NULL。

    单看上一格分不清「继承」与「兜底造一枚」——`uuid4().hex` 或写死一个 worker 自造串都能过
    那一格而这里红。而自造会把「没有请求」说成「有一个我们造的请求」，那枚 id 从此与链断开。
    """
    job = seed(session, request_id=None)
    run_index(session, job)

    assert [row["request_id"] for row in acl_jobs(session, job.tenant_id)] == [None]


def test_the_handler_takes_no_object_store_or_vector_client() -> None:
    """参数表里没有 `client` / `bucket` / 向量依赖——这是设计声明，不是还没接。

    「本跳零索引 RPC」意味着规矩 13（索引读要显式 `Strong`）在这一步不适用，也意味着激活不会
    因为 Milvus 抖一下就把 MySQL 侧的生效状态卡住。把它写成注释会被绕过，写成签名断言不会。
    """
    parameters = signature(hop_index.build_index_handler).parameters
    assert list(parameters) == ["clock", "on_drift"]


def test_the_clock_is_read_once_per_job(session: Session) -> None:
    """一次运行只读一次时钟：激活与物化共享同一时刻，否则同一批写入跨秒会长出两种时间戳。"""
    job = seed(session)
    clock = _fixed_clock(T0)
    build_index_handler(clock=clock, on_drift=None)(session, job)
    assert len(clock.calls) == 1  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# 2. 顺序：激活没落成就不排下游
# ---------------------------------------------------------------------------


def test_a_refused_activation_queues_no_job(session: Session) -> None:
    """兄弟版本占位 → 判死，且抛出那一刻 `acl_jobs(...) == []`。

    这条钉的是 handler 里那两行的先后。`dispatch` 挪到激活之前时**提交后终态不变**（runner 会回滚
    整个 unit of work），所以只有「抛出瞬间」这个观察点看得见它——与 `hop_chunk` 那条
    `queued_embed_jobs(...) == []` 同形，是全份用例里唯一能分辨两种排法的地方。
    """
    job = seed(session)
    plant_active_sibling(session, job)
    with pytest.raises(Exception) as raised:
        run_index(session, job)
    assert type(raised.value).__name__ == "ActiveVersionConflictError"
    assert acl_jobs(session, job.tenant_id) == []
    assert version_view(session, int(job.version_id))["is_active"] is False


def test_a_transition_refusal_queues_no_job(session: Session) -> None:
    """同一条顺序闸的另一支：档位不对（还在 INDEXING）也是「没落成」，一样不排下游。"""
    job = seed(session, status=VersionStatus.INDEXING)
    with pytest.raises(Exception) as raised:
        run_index(session, job)
    assert raised.value.__class__.__name__ == "StateConflictError"
    assert acl_jobs(session, job.tenant_id) == []


def test_a_missing_version_id_is_refused_before_any_write(session: Session) -> None:
    """`ingest_job.version_id` 是可空列，缺了就是这条 job 本身不合格 → 409 `JobStateError`。

    报 409 而非裸 `ValueError` 的分工写在 `handlers.py:require_job_id`：修复动作是补写那一行，
    不是让调用方改参数。
    """
    job = seed(session)
    with pytest.raises(Exception) as raised:
        run_index(session, replace(job, version_id=None))
    assert raised.value.__class__.__name__ == "JobStateError"
    assert pointer_of(session, int(job.document_id)) is None
    assert acl_jobs(session, job.tenant_id) == []


def test_a_dirty_status_reaches_the_shape_conflict_not_the_entity_loader(
    session: Session,
) -> None:
    """枚举外的状态值走 409，不在行加载期抛裸 `LookupError`（规矩 11）。"""
    job = seed(session)
    force_status(session, int(job.version_id), "readyish")
    with pytest.raises(Exception) as raised:
        run_index(session, job)
    assert type(raised.value).__name__ == "StateConflictError"
    assert not isinstance(raised.value, LookupError)
    assert raised.value.detail["reason"] == "unrecognized_status"


# ---------------------------------------------------------------------------
# 3. 两条结算通道分岔
# ---------------------------------------------------------------------------


def test_the_runner_rejects_a_version_with_an_active_sibling(engine: Engine) -> None:
    """判死通道接到链路最后一跳：永久失败一轮就落 `rejected`，不烧 `max_attempts`。

    来源是第三个 handler（前两条是 PARSE 的解析族与 CHUNK 的空计划），同一条 `settle.abandon`
    在三个不同的跳上都被走通，才说明它不是为某个 handler 定制的。
    """
    with Session(engine) as active:
        job = seed(active)
        row = enqueue(
            active,
            tenant_id=job.tenant_id,
            kind=JobKind.INDEX,
            document_id=job.document_id,
            version_id=job.version_id,
        )
        job_id = row.id
        plant_active_sibling(active, job)
        active.commit()

        run_once(active, worker_id=WORKER, now=T0, handlers=index_handlers())

        status, attempts, run_after = active.execute(
            select(IngestJob.status, IngestJob.attempts, IngestJob.run_after).where(
                IngestJob.id == job_id
            )
        ).one()
        last_error = active.execute(
            select(IngestJob.last_error).where(IngestJob.id == job_id)
        ).scalar_one()

    assert str(status) == JobStatus.REJECTED.value
    assert int(attempts) == 1
    assert run_after is None
    assert "ActiveVersionConflictError" in str(last_error)
    # 可 grep 的稳定 token 是 detail 里的 reason，不是错误类的 `code`：`runner._error_text` 只折
    # message + detail（`runner.py:82-85` 那句取舍），`code` 属对外信封。与 CHUNK 那族同形——
    # 它断的 `no_retrievable_chunks` 同样是 note 码而不是 `chunk_nothing_to_index`。
    assert "sibling_active" in str(last_error)


def test_a_transition_failure_backs_off_instead_of_dying(engine: Engine) -> None:
    """同一次串接的另一半：不带永久标记的 409 退回 pending 并写 `run_after`。

    与上一条只差错误类的 `is_permanent`。等前驱落成的抖动一旦挂上永久标记，就从一个自愈合投影
    变成一个人工工单——这正是 `handlers.py` 口径 6 那句「409 一族绝大多数仍然该重试」的内容。
    """
    with Session(engine) as active:
        job = seed(active, status=VersionStatus.INDEXING)
        row = enqueue(
            active,
            tenant_id=job.tenant_id,
            kind=JobKind.INDEX,
            document_id=job.document_id,
            version_id=job.version_id,
        )
        job_id = row.id
        active.commit()

        run_once(active, worker_id=WORKER, now=T0, handlers=index_handlers())

        status, attempts, run_after = active.execute(
            select(IngestJob.status, IngestJob.attempts, IngestJob.run_after).where(
                IngestJob.id == job_id
            )
        ).one()

    assert str(status) == JobStatus.PENDING.value
    assert int(attempts) == 1
    assert run_after is not None


def test_a_dispatch_failure_leaves_the_activation_uncommitted(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """派发炸了，激活也不算落成：排下游与写生效列在同一个 unit of work 里。

    handler 不 commit（口径 2），所以这里断的是「异常穿出、事务归 runner」。真库里 runner 那次
    `rollback()` 会把两条 UPDATE 一起抹掉——本机给不出第二个连接，但**同一会话内**能断的是：
    派发抛出后没有任何一处替我们提交（`session` 里仍是未提交现场）。
    """
    job = seed(session)
    # 种子先提交：不提交的话下面那次 rollback 会连 fixture 的行一起抹掉，最后一条断言就成了
    # 「查不到行」而不是「激活没落成」。真库里 runner 回滚的也只有 handler 那一截。
    session.commit()

    def explode(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("派发不出去")

    monkeypatch.setattr(hop_index, "dispatch_acl_change", explode)
    with pytest.raises(RuntimeError):
        run_index(session, job)
    # 未提交，且本跳确实没自己收尾事务
    assert session.in_transaction()
    session.rollback()
    assert version_view(session, int(job.version_id))["is_active"] is False
    assert pointer_of(session, int(job.document_id)) is None


# ---------------------------------------------------------------------------
# 4. 留痕：三族互不顶替
# ---------------------------------------------------------------------------


def test_a_clean_first_activation_leaves_no_trace(session: Session) -> None:
    """首版、非空主体集、READY 自环——什么都没值得说。正对照：没有它，「一律发痕」也不会红。"""
    job = seed(session)
    traces: list[Any] = []
    run_index(session, job, drift=traces)
    assert traces == []


def test_an_emptied_principal_set_still_dispatches_and_leaves_a_trace(
    session: Session,
) -> None:
    """空主体集是收权结果不是错误（裁决三）：照激活、照排 job、留一条痕。

    「留痕」与「照样派发」必须钉在同一条用例里：分开各自都成立、合起来才是不变式——只发痕不派发
    等于索引侧还留着旧主体集，只派发不发痕等于收权这件事没人知道。
    """
    job = seed(session, level=AclLevel.PRIVATE)
    session.execute(
        raw_sql("UPDATE document SET created_by = NULL, owner_dept_id = NULL WHERE id = :i"),
        {"i": job.document_id},
    )
    session.flush()
    traces: list[Any] = []
    run_index(session, job, drift=traces)

    assert version_view(session, int(job.version_id))["is_active"] is True
    assert len(acl_jobs(session, job.tenant_id)) == 1
    assert len(traces) == 1
    assert EMPTY_HINT in str(traces[0])


def test_a_rollback_activation_leaves_its_own_trace(session: Session) -> None:
    """STALE → READY 是回滚，痕里的关键词与「空主体」「重放」都不同（规矩 10）。

    回滚一次发布是运维要能在作业日志里grep到的动作；把它并进「重放」那一族，就分不清「租约抖了」
    与「有人把旧版重新放行了」。
    """
    job = seed(session, status=VersionStatus.STALE)
    traces: list[Any] = []
    run_index(session, job, drift=traces)
    assert len(traces) == 1
    assert ROLLBACK_HINT in str(traces[0])
    assert all(REPLAY_HINT not in str(trace) for trace in traces)


def test_a_replayed_activation_says_so(session: Session) -> None:
    """第二轮重领：结果仍是放行态，痕说「重放」而不是「回滚」或「空主体」。"""
    job = seed(session)
    run_index(session, job)
    traces: list[Any] = []
    run_index(session, replace(job, attempts=3), drift=traces)
    assert len(traces) == 1
    assert REPLAY_HINT in str(traces[0])


def test_the_three_trace_keywords_are_mutually_exclusive() -> None:
    """三族话术各占一个关键词，谁也不含谁的。

    断的是**模块侧**的 reason 文案，不是测试里那三个探针子串：探针互不包含只说明量具选得开，
    说明不了 handler 写的话分得开。合并成一句「激活完成」在功能上无感，在意的是留痕侧——按 reason
    分族 grep 是运维唯一的读法（规矩 10）。三族互斥因此要有形状可红，而不是靠 review。
    """
    reasons = {
        EMPTY_HINT: hop_index._REASON_EMPTIED,
        REPLAY_HINT: hop_index._REASON_REPLAY,
        ROLLBACK_HINT: hop_index._REASON_ROLLBACK,
    }
    assert set(hop_index._REASONS) == set(reasons.values())
    assert len(hop_index._REASONS) == len(reasons)
    for hint, own in reasons.items():
        assert hint in own, hint
        others = [text for peer, text in reasons.items() if peer != hint]
        assert all(hint not in text for text in others), hint


def test_the_hop_never_commits(session: Session) -> None:
    """提交点唯一在 `runner.run_once`（口径 2），服务层与本壳都只 flush。

    走语句形状而不是 monkeypatch `Session.commit`：那种改法把「本跳不提交」证成「Session 没有
    commit 这个方法」，一旦 `flush()` 内部路径被别的补丁牵动就会假绿，而 autobegin 发出的 COMMIT /
    ROLLBACK 在 SQL 层藏不住（同 parse / chunk 的取舍，量具 `sql_trace_support`）。
    """
    job = seed(session)
    with traced(session) as captured:
        run_index(session, job)
    assert transaction_verdicts(captured) == []
    # 量具本身要有电：同一批语句里确实有 UPDATE，否则上一条断的是「什么都没跑」
    assert updates(captured, "document_version")


def test_the_stale_branch_writes_the_status_back_in_one_statement(session: Session) -> None:
    """壳不替服务兜形状：回滚支落库后 `status` 与 `is_active` 同时成立，不留分裂行。

    召回与引用只认 `is_active`，`status` 不参与判定，所以分裂不打报错——只能在这里断。
    """
    job = seed(session, status=VersionStatus.STALE)
    run_index(session, job)
    after = version_view(session, int(job.version_id))
    assert after["status"] == VersionStatus.READY.value
    assert after["is_active"] is True
