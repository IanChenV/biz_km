"""两个真实 handler 的接缝断言：坐标取自领取快照、事实取自库、提交归 `run_once`。

编排本身（步骤顺序、中断路径、RPC 形状）在 `test_indexing_vectorize.py` 与
`test_services_indexing_acl_sync.py`，服务端语义在 `test_indexing_vectorize_lite.py`。
本文件只管那道**接缝**，分节与下面的分组一一对应，
每组各对应一个「接错了也不会红」的形状：

1. **事务归属**：READY 的写入必须与 job 的结算落在**同一次提交**里，而领取自己
   是一次更早的提交。按 engine 事件的 commit / rollback 把语句流切成段来断，不靠时序也不靠
   mock 计数——「handler 顺手 commit 一次」在功能测试里看不出来（业务照样落住），却把
   `run_once` 的原子单位拆掉了：同批别的 job 尚未结算的写入会被它一起带走。
2. **坐标从哪来**：`version_id` 缺失或不是正整数、`document_id` 缺失、`document_id` 是**过期的**、
   版本属于**另一个租户**、`document_acl` 还没物化。前一种由 handler 自己判，中间两种必须让它
   走到 `vectorize_version` 的对账才炸——而后两种炸法只有「透传快照」才存在：总是现读
   document_id 会让 `_read_version_state` 那句归属比对退化成永真式。未物化那条排在
   `ensure_collection` 之前：物化只在 ACL_RECOMPUTE 里跑，所以「先 embed 后配权限」的顺序下
   生产最常见的就是这条 409，它不该留下半版索引现场。
3. **payload 只是对账材料**：`expected_chunks` 与库里现数不符**不改变判定**，
   只经 `on_drift` 留一条痕；痕里不回显原始值（那是 JSON 列，可以装任意长文本，而
   `on_drift` 的去向通常是日志）。不接观察者就等于不记，也不炸。
4. **重放**：同一版本跑第二遍不重算向量——`attempts` 意味着重跑是常态路径，而判据在索引那边。
5. **排最后一跳**：EMBED 结算成功后同事务排出一条 INDEX（版本激活）。键的轮次段取领取后的
   `attempts`，payload 刻意**不带**快照键——这一步排错顺序或写死第一轮都是零报错的静默错。
6. **ACL_RECOMPUTE 那一半**：同一条 job 里先物化 `document_acl` 再把主体集投影进索引。种子
   **不手写授权行**（与 1~4 节的 `plant_vectorizable` 相反）——那张表的第一个生产者就是被测对象，
   替它写好等于把那一跳糊上。另外三件：MySQL 写与结算同一次提交、索引 RPC 抛错时物化行一起作废、
   两族留痕都不改变结果。

`_TRANSACTION_QUOTA`（`test_workers_claim.py`）与「worker 层不 import Settings」两条门禁按
`workers/*.py` glob 自动覆盖 `handlers.py` 与四个 `hop_*.py`，所以这里不需要第三份结构断言。

真库那几条（handler 正在写时另一连接能续租、bulk UPDATE 与 `FOR UPDATE` 的并发交叠、两个常驻
worker 并跑 EMBED）SQLite 给不出，仍在 `test_workers_claim_mysql.py` 那一档，默认路径跑不到。
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import String, cast, create_engine, event, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

import factories as f
from acl_materialize_support import acl_rows
from kb.core.errors import ConflictError
from kb.db.base import Base
from kb.db.models import Chunk, Document, DocumentAcl, DocumentVersion, IngestJob
from kb.db.models.enums import AclLevel, AclSource, JobKind, JobStatus, PrincipalType
from kb.llm.call import ModelCallError
from kb.llm.embeddings import BatchReport
from kb.llm.policy import RetryPolicy
from kb.services.acl import AclTrigger, acl_version_of
from kb.services.indexing import AclSyncOutcome, AclSyncResult
from kb.services.indexing.errors import VectorWriteStateError
from kb.workers import ClaimedJob, JobHandler, JobRunResult, JobStateError, enqueue, run_once
from kb.workers.dispatch import TRIGGER_PAYLOAD_KEY
from kb.workers.handlers import EXPECTED_CHUNKS_KEY
from kb.workers.hop_acl import build_acl_recompute_handler
from kb.workers.hop_embed import build_embed_handler
from stubs import (
    BATCH,
    DIM,
    MODEL,
    IndexStub,
    StubEmbedder,
    embedding_spec,
    plant_vectorizable,
)

#: 领取时刻：与 `test_workers_claim.py` 同一基准，naive UTC
T0 = datetime(2026, 5, 1, 21, 0, 0)
#: handler 的业务时钟。**故意不等于** `utc_now()`：断 `indexed_at` 时若读回的是墙上时钟，
#: 那条断言就是在断「默认参数没被替换」，而不是断「clock 真的透到了结算」
CLOCK = datetime(2026, 12, 9, 6, 7, 8)
WORKER = "worker-a"
COLLECTION = "kb_chunks_handlers"
#: 三条正文配 `BATCH=2` 切得出两批（2 + 1），中断与批次账目两条用例都靠这个划分
TEXTS = ("aa", "bbbb", "cccccc")

#: 语句流里的段尾标记。写成哨件字符串而不是元组，是为了让「一段」在断言里就是一条 list
_COMMIT = "\x00commit"
_ROLLBACK = "\x00rollback"

#: 「不传」与「传 None」在签名上必须分得开——后者正是要测的形状（快照没记那个坐标）
_KEEP: Any = object()


# ---------------------------------------------------------------------------
# fixture 与探针
# ---------------------------------------------------------------------------


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    """文件库：与 `test_workers_heartbeat.py` 同一形状，理由也同一份。

    不用 `db_session`——那个内存库是 SingletonThreadPool，同线程两个 Session 共用一条连接，
    「提交后别的连接看得见」这一维就无从断起（第 2 条用例要的就是它）。
    """
    import kb.db.models  # noqa: F401  # 登记全部模型，否则表不存在

    bound = create_engine(f"sqlite:///{tmp_path / 'handlers.db'}")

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


@contextmanager
def _traced(bound: Engine) -> Iterator[list[str]]:
    """把 engine 上的语句流录成一个列表：SQL 文本 + `commit` / `rollback` 两种段尾。

    这是本轮唯一能把「READY 与结算同事务」变成断言的办法。替代方案是「跑完后从第二条连接抢
    租约、让 `succeed` 抛 `LeaseLostError`、断 READY 一起丢」——SQLite 的库级写锁让那条结构上
    跑不起来（CLAUDE.md 记的实测：等满 busy timeout 报 `database is locked`），而时序型的并发
    断言在 CI 上是 flaky 的。语句流是确定的：它断的是**顺序与归属**，不是竞态。

    监听器排在 `create_all` 与排队之后挂、退出时摘掉：不留全局 hook，也不让建表语句混进段里。
    """
    trace: list[str] = []

    def _statement(
        _conn: Any,
        _cursor: Any,
        statement: str,
        _params: Any,
        _context: Any,
        _executemany: Any,
    ) -> None:
        trace.append(statement)

    def _committed(_conn: Any) -> None:
        trace.append(_COMMIT)

    def _rolled_back(_conn: Any) -> None:
        trace.append(_ROLLBACK)

    hooks: tuple[tuple[str, Callable[..., None]], ...] = (
        ("before_cursor_execute", _statement),
        ("commit", _committed),
        ("rollback", _rolled_back),
    )
    for name, hook in hooks:
        event.listen(bound, name, hook)
    try:
        yield trace
    finally:
        for name, hook in hooks:
            event.remove(bound, name, hook)


def _segments(trace: list[str]) -> list[list[str]]:
    """按段尾切段。末段没有段尾就是「有写入没提交」，而下面的断言会因为拿不到 COMMIT 而红。"""
    segments: list[list[str]] = []
    current: list[str] = []
    for item in trace:
        if item in (_COMMIT, _ROLLBACK):
            segments.append([*current, item])
            current = []
        else:
            current.append(item)
    if current:
        segments.append(current)
    return segments


def _index_of(segment: list[str], prefix: str) -> int:
    for position, statement in enumerate(segment):
        if statement.startswith(prefix):
            return position
    raise AssertionError(f"这一段里没有 {prefix!r} 开头的语句：{segment}")


def _seed(
    engine: Engine,
    *,
    texts: tuple[str, ...] = TEXTS,
    grants: tuple[tuple[PrincipalType, str], ...] = ((PrincipalType.USER, "7"),),
    slug: str = "acme",
) -> SimpleNamespace:
    """种一个可向量化的现状并**提交**，只往外传 id。

    传 id 而不是实体：`plant_vectorizable` 返回的对象属于已关闭的 Session，带着它跨用例就是
    带着一堆 detached 实例（读任何一列都会触发一次没人预期的 reload）。
    """
    with Session(engine) as session:
        world = plant_vectorizable(session, texts=texts, grants=grants, slug=slug)
        session.commit()
        return SimpleNamespace(
            tenant_id=int(world.tenant.id),
            kb_id=int(world.kb.id),
            document_id=int(world.document.id),
            version_id=int(world.version.id),
            chunk_ids=tuple(int(chunk.id) for chunk in world.chunks),
        )


def _enqueue(
    engine: Engine,
    ids: SimpleNamespace,
    *,
    kind: JobKind = JobKind.EMBED,
    payload: dict[str, Any] | None = None,
    document_id: Any = _KEEP,
    version_id: Any = _KEEP,
    dedupe_key: Any = _KEEP,
    max_attempts: int = 1,
    request_id: str | None = None,
) -> int:
    """排一条并**提交**——`run_once` 要领的是一行已提交的 pending。默认 EMBED。

    `request_id` 默认 None 而不是给一个种子值：本文件的多数用例不关心它，而「继承」那一格要的是
    **显式给一枚**再断下游读得到同一枚——默认塞一个常数会让那条断言在实现漏传时也绿（None == None）。

    `document_id=None` / `version_id=None` 是「快照没记这个坐标」的形状，走的是 `enqueue`
    合法的入参（那两列可空）。坐标不对得上的那种脏行造不出来，见 `_raw_job`。
    """
    with Session(engine) as session:
        job = enqueue(
            session,
            tenant_id=ids.tenant_id,
            kind=kind,
            dedupe_key=(f"{kind.value}-{ids.version_id}" if dedupe_key is _KEEP else dedupe_key),
            payload=payload,
            document_id=ids.document_id if document_id is _KEEP else document_id,
            version_id=ids.version_id if version_id is _KEEP else version_id,
            max_attempts=max_attempts,
            request_id=request_id,
        )
        session.commit()
        return int(job.id)


def _raw_job(
    engine: Engine,
    *,
    tenant_id: int,
    document_id: int | None,
    version_id: int,
    kind: JobKind = JobKind.EMBED,
    max_attempts: int = 1,
) -> int:
    """绕过 `enqueue` 直接写一行：坏坐标的形状只有这么造得出来。

    `_require_target` 会拦「document 与 version 不对得上」以及跨租户，而**库里已经躺着这么一行**
    正是 handler 要防的形态（有人直接改表，或入队之后别的作业动了行）。用直写而不是「先 enqueue
    再 UPDATE」：后者同样绕过校验，却多一次提交而不多一份信息。

    `kind` 是给 ACL_RECOMPUTE 那一节留的：「一个指向不存在版本的权限作业」只能这么造，因为
    `dispatch_acl_change` 恒写 `version_id=None`，而那恰好是「handler 到底看没看这格」最强的探针。
    """
    with Session(engine) as session:
        job = IngestJob(
            tenant_id=tenant_id,
            kind=kind.value,
            status=JobStatus.PENDING.value,
            document_id=document_id,
            version_id=version_id,
            max_attempts=max_attempts,
        )
        session.add(job)
        session.commit()
        return int(job.id)


def _claim(**overrides: Any) -> ClaimedJob:
    """手造一份领取快照：坏坐标的**内存形状**只有这么造得出来。

    走库里那一行进不来——`version_id` 是 BigInteger，`True` 落库再回读就是 1，形状在到达
    handler 之前已被列洗掉。而 `bool` 是 `int` 的子类，不收掉就安静指向版本 1，那是别的文档的行。
    """
    values: dict[str, Any] = {
        "job_id": 1,
        "tenant_id": 1,
        "kind": JobKind.EMBED,
        "document_id": 1,
        "version_id": 1,
        "payload": {},
        "attempts": 1,
        "max_attempts": 1,
        "dedupe_key": "embed-1",
        # 手造快照不带请求上下文：这一列在这里恒 None，「继承」那一格走 `_enqueue(request_id=…)`
        # 那一族真库行进，不靠内存快照（内存造的那一枚读不到 claim 的映射，证的是另一件事）
        "request_id": None,
        "started_at": T0,
        "worker_id": WORKER,
        "claimed_at": T0,
    }
    values.update(overrides)
    return ClaimedJob(**values)  # type: ignore[arg-type]


def _add_document(engine: Engine, ids: SimpleNamespace) -> int:
    """同租户同库下的另一份文档。

    直接构造模型而不用 `f.make_document`：那些工厂收的是实体，而这里手里只有 id。
    """
    with Session(engine) as session:
        document = Document(tenant_id=ids.tenant_id, kb_id=ids.kb_id, title="另一份文档")
        session.add(document)
        session.commit()
        return int(document.id)


def _handler(
    index: IndexStub,
    embedder: StubEmbedder,
    *,
    drift: list[Any] | None = None,
    reports: list[BatchReport] | None = None,
) -> JobHandler:
    """装一个 EMBED handler。标量在这里手填——把 `Settings` 翻成标量是 P6 注册点的事。"""
    return build_embed_handler(
        client=index,
        embedder=embedder,
        retry=RetryPolicy(max_attempts=1),
        collection=COLLECTION,
        embedding_model=MODEL,
        embedding_dim=DIM,
        clock=lambda: CLOCK,
        sleeper=lambda _seconds: None,
        on_report=None if reports is None else reports.append,
        on_drift=None if drift is None else drift.append,
    )


def _drive(
    engine: Engine,
    handler: JobHandler,
    *,
    kind: JobKind = JobKind.EMBED,
    now: datetime = T0,
) -> tuple[JobRunResult, ...]:
    """推进一步。`handlers` 只装一种 kind——另一类任务领不到，正是「谁接哪类活」的形状。

    `now` 默认就是领取基准时刻；只有「失败退避之后跑第二轮」那种用例需要往后推，因为
    `fail` 写了 `run_after`，仍按 `T0` 领取会一条都领不到，于是重跑那一步 silently 变成空操作。
    """
    with Session(engine) as session:
        return run_once(session, worker_id=WORKER, now=now, handlers={kind: handler})


def _version_state(session: Session, version_id: int) -> tuple[str | None, Any]:
    """逐列 + CAST 读。整实体读 `DocumentVersion` 会踩 `status` 那一列的行加载期 `LookupError`。"""
    row = session.execute(
        select(cast(DocumentVersion.status, String()), DocumentVersion.indexed_at).where(
            DocumentVersion.id == version_id
        )
    ).first()
    return (None, None) if row is None else (row[0], row[1])


def _active_flags(session: Session, ids: SimpleNamespace) -> list[bool]:
    return [
        bool(flag)
        for (flag,) in session.execute(
            select(Chunk.is_active)
            .where(Chunk.tenant_id == ids.tenant_id, Chunk.version_id == ids.version_id)
            .order_by(Chunk.ordinal)
        )
    ]


def _job_row(session: Session, job_id: int) -> tuple[str, int, str | None, Any]:
    row = session.execute(
        select(
            cast(IngestJob.status, String()),
            IngestJob.attempts,
            IngestJob.last_error,
            IngestJob.run_after,
        ).where(IngestJob.id == job_id)
    ).one()
    return str(row[0]), int(row[1]), row[2], row[3]


# ---------------------------------------------------------------------------
# 1. 事务归属
# ---------------------------------------------------------------------------


def test_the_ready_write_and_the_settlement_share_one_commit(engine: Engine) -> None:
    """一次跑成的语句流恰好两段提交：领取一段，业务写 + 结算一段。

    断的三件事每件都会因为「顺手加一处 commit」而红：

    - 只有**两段**且段尾都是 commit（handler 自己提交就变三段）；
    - 领取那一段**不碰** `document_version`（业务写还没开始就被提交，等于把半成品公开）；
    - `UPDATE chunk` → `UPDATE document_version` → `UPDATE ingest_job` 的先后：结算读的是
      handler 的结果，反过来就是给一个还没发生的结果记账。
    """
    _enqueue(engine, _seed(engine))

    with _traced(engine) as trace:
        results = _drive(engine, _handler(IndexStub(), StubEmbedder(spec=embedding_spec(), log=[])))

    assert [result.succeeded for result in results] == [True]
    segments = _segments(trace)
    assert [segment[-1] for segment in segments] == [_COMMIT, _COMMIT], segments
    claim, settle = segments
    # 「领取确实提交过一行」也得断：两段都是空的会让上面三条断言变成装饰
    assert _index_of(claim, "UPDATE ingest_job") < claim.index(_COMMIT)
    assert not any(statement.startswith("UPDATE document_version") for statement in claim)
    assert _index_of(settle, "UPDATE chunk") < _index_of(settle, "UPDATE document_version")
    assert _index_of(settle, "UPDATE document_version") < _index_of(settle, "UPDATE ingest_job")


def test_a_committed_run_is_visible_from_another_connection(engine: Engine) -> None:
    """提交之后第二条连接读到 ready + succeeded，且 `indexed_at` 是注入的那个时钟。

    `CLOCK != utc_now()`，所以这一条同时钉住「handler 传的 clock 真透到了结算」。写墙上时钟
    也能让全部断言变绿而运维看不出区别——只有下一次重放的 `indexed_at` 对不上时才现形。
    """
    ids = _seed(engine)
    job_id = _enqueue(engine, ids)
    index = IndexStub()

    _drive(engine, _handler(index, StubEmbedder(spec=embedding_spec(), log=[])))

    with Session(engine) as session:
        assert _version_state(session, ids.version_id) == ("ready", CLOCK)
        assert _active_flags(session, ids) == [True, True, True]
        assert _job_row(session, job_id)[:2] == ("succeeded", 1)
    assert index.visible_ids() == sorted(ids.chunk_ids)


def test_a_failed_run_leaves_the_claim_and_the_settlement_intact(engine: Engine) -> None:
    """第 2 批炸掉：语句流是「提交 → 回滚 → 提交」，回滚夹在两次提交中间。

    三段各管一件事：领取那一段自己落住（否则 handler 一崩，running 与 `attempts` 跟着回滚，
    `max_attempts` 就形同虚设）；中间那一段是 handler 的读取，以 rollback 收尾；最后一段里
    `fail` 的 `UPDATE ingest_job` 排在 rollback **之后**、commit 之前——少了那次回滚，结算会撞
    `PendingRollbackError` 并把原始异常一起丢掉。

    「回滚掀掉的是业务写入」这一维 SQLite 给不出：`_settle` 是编排的最后一步，在它之前失败就
    还没有业务写入（本用例正是这种），在它之后失败只剩 `succeed` 抛 `LeaseLostError` 那条真库
    路径。所以这里断的是**段数与段尾**，业务写入没落住由下面的库状态断言兜。
    """
    ids = _seed(engine)
    job_id = _enqueue(engine, ids, max_attempts=2)
    log: list[str] = []

    with _traced(engine) as trace:
        results = _drive(
            engine,
            _handler(
                IndexStub(log=log),
                StubEmbedder(spec=embedding_spec(), log=log, fail_on_call=1),
            ),
        )

    assert [result.succeeded for result in results] == [False]
    assert isinstance(results[0].error, ModelCallError)
    claim, handler, settle = _segments(trace)
    assert [segment[-1] for segment in (claim, handler, settle)] == [
        _COMMIT,
        _ROLLBACK,
        _COMMIT,
    ]
    assert any(statement.startswith("SELECT") for statement in handler)
    assert _index_of(settle, "UPDATE ingest_job") < len(settle) - 1
    assert not any(statement.startswith("UPDATE document_version") for statement in trace)

    with Session(engine) as session:
        status, attempts, last_error, run_after = _job_row(session, job_id)
        assert (status, attempts) == ("pending", 1)
        assert run_after is not None and run_after > T0
        assert "ModelCallError" in str(last_error)


def test_a_failed_run_leaves_no_visible_index_rows(engine: Engine) -> None:
    """同一现场的另一侧：索引里有第 1 批的两行而**一条都召不回**，MySQL 一条没动。

    这是决策 6（分批入索引、最后一次性翻列）买到的东西。若翻列排在批次写入之间，这里就留下
    一个「半版可检索」的现场——它看起来完全正常，只有引用到缺的那一块时才暴露。
    """
    ids = _seed(engine)
    _enqueue(engine, ids)
    log: list[str] = []
    index = IndexStub(log=log)
    embedder = StubEmbedder(spec=embedding_spec(), log=log, fail_on_call=1)

    results = _drive(engine, _handler(index, embedder))

    assert results[0].settled_as is JobStatus.FAILED
    assert sorted(index.rows) == sorted(ids.chunk_ids[:2])
    assert index.visible_ids() == []
    with Session(engine) as session:
        assert _version_state(session, ids.version_id) == ("pending", None)
        assert _active_flags(session, ids) == [False, False, False]


# ---------------------------------------------------------------------------
# 2. 坐标从哪来
# ---------------------------------------------------------------------------


def test_a_claim_without_a_version_coordinate_never_reaches_the_index(
    engine: Engine,
) -> None:
    """`ingest_job.version_id` 是可空列，所以「EMBED 没带版本」是能躺在库里的。

    报 409（`JobStateError`）而不是 `ValueError`：那是数据形状问题，worker 侧要看得见
    「这一行不合格」。更要紧的是它**在任何 RPC 之前**——半版写进索引而 MySQL 一条没动，
    下一次跑会把那半版当成完整的一版来对账。
    """
    ids = _seed(engine)
    job_id = _enqueue(engine, ids, version_id=None)
    index = IndexStub()

    results = _drive(engine, _handler(index, StubEmbedder(spec=embedding_spec(), log=[])))

    assert isinstance(results[0].error, JobStateError)
    assert results[0].settled_as is JobStatus.FAILED
    assert index.calls == []
    with Session(engine) as session:
        assert "JobStateError" in str(_job_row(session, job_id)[2])
        assert _version_state(session, ids.version_id) == ("pending", None)


@pytest.mark.parametrize("bad", [True, 0, -1])
def test_a_coordinate_that_is_not_a_positive_id_is_refused_before_any_query(
    engine: Engine, bad: Any
) -> None:
    """守卫判的是**内存里的形状**，比 `None` 更窄的那几种也要报 409。

    三种都必须在发第一条 SELECT 之前炸：否则「找不到版本」会以 `VectorWriteStateError` 的形态
    出现，把「这一行不合格」说成「库里的数据对不上」，排查方向整个反过来。

    `True` 那一条**变异验过**（2026-12-09）：摘掉 `isinstance(value, bool)` 半边它就红——但红在
    `VectorWriteTarget` 的 `_require_positive_id` 抛裸 `ValueError`，不是本层报的 409。差的那一层
    正是本条要断的东西：`core/errors.py` 只映射 `AppError`，裸 ValueError 到 worker 侧是一条指不回
    哪一列的内部异常。因此同时钉异常**类型**与 `detail["field"]`——只钉「有没有炸」会因下游守卫
    而变成永真式。
    """
    index = IndexStub()
    handler = _handler(index, StubEmbedder(spec=embedding_spec(), log=[]))

    with (
        _traced(engine) as trace,
        Session(engine) as session,
        pytest.raises(JobStateError) as caught,
    ):
        handler(session, _claim(version_id=bad))

    assert trace == []
    assert index.calls == []
    assert caught.value.detail["field"] == "version_id"


def test_a_claim_without_a_document_coordinate_derives_it_from_the_version(
    engine: Engine,
) -> None:
    """没记 document_id 就现读——读回来的那个要真的进索引行。

    断 `kb_id` 与 `document_id` 两列：前者只能从 `document` 读（`chunk` 表没这列），写错不报错，
    只会永远召不回；后者证明现读那一条不是摆设。
    """
    ids = _seed(engine)
    _enqueue(engine, ids, document_id=None)
    index = IndexStub()

    results = _drive(engine, _handler(index, StubEmbedder(spec=embedding_spec(), log=[])))

    assert [result.succeeded for result in results] == [True]
    rows = index.full_rows()
    assert len(rows) == len(TEXTS)
    assert {row["document_id"] for row in rows} == {ids.document_id}
    assert {row["kb_id"] for row in rows} == {ids.kb_id}
    with Session(engine) as session:
        assert _version_state(session, ids.version_id) == ("ready", CLOCK)


def test_a_version_from_another_tenant_is_not_derived_into_a_write(engine: Engine) -> None:
    """现读那条的谓词带了 tenant_id：别租户的版本在**本租户**下就是不存在。

    `document.id` / `version.id` 是全局自增的，不带租户条件等于把别人的正文算进本租户的索引行。
    与 `_require_target`、`read_acl_index_state` 同一族规矩。另一个版本必须照样 pending
    ——「挡住了」不能靠顺手改了它来凑。
    """
    mine = _seed(engine)
    theirs = _seed(engine, slug="other")
    _raw_job(engine, tenant_id=mine.tenant_id, document_id=None, version_id=theirs.version_id)
    index = IndexStub()

    results = _drive(engine, _handler(index, StubEmbedder(spec=embedding_spec(), log=[])))

    assert isinstance(results[0].error, JobStateError)
    assert index.calls == []
    with Session(engine) as session:
        assert _version_state(session, mine.version_id) == ("pending", None)
        assert _version_state(session, theirs.version_id) == ("pending", None)


def test_a_stale_document_coordinate_is_caught_instead_of_repaired(engine: Engine) -> None:
    """快照里的 document_id 与版本的真实归属不符：**报 409，不许悄悄按库修好**。

    这一条是「为什么不总是现读」的全部理由。总是现读能让这条 job 跑成，而库里那一行（有人绕过
    `enqueue` 直写）从此没人知道——它挡住的是静默，不是错误。索引一条没被碰过：对账排在
    第一次 RPC 之前。
    """
    ids = _seed(engine)
    other_document = _add_document(engine, ids)
    _raw_job(engine, tenant_id=ids.tenant_id, document_id=other_document, version_id=ids.version_id)
    index = IndexStub()

    results = _drive(engine, _handler(index, StubEmbedder(spec=embedding_spec(), log=[])))

    assert isinstance(results[0].error, VectorWriteStateError)
    assert index.calls == []
    with Session(engine) as session:
        assert _version_state(session, ids.version_id) == ("pending", None)


def test_an_unmaterialized_document_is_refused_before_the_collection_is_built(
    engine: Engine,
) -> None:
    """没有 `document_acl` 行 → 409，且**不建集合**。

    排在 `ensure_collection` 之前是有意的：一个没配权限的文档不该先在向量库里留下一个空集合。

    `document_acl` 的生产者本轮已交付（`materialize_document_acl`，见第 6 节），但它只在
    ACL_RECOMPUTE 里跑。所以「先导入排队 EMBED、授权还没重算」这个顺序在生产里照样是常态，
    这条 409 仍然要说成「权限链没接上」而不是「embedding 坏了」。

    （步 K 之后这条不再是常态：受理侧与 PARSE 同事务派发了一条 `DOCUMENT_LEVEL_CHANGED`，
    领取序让 ACL 排在 EMBED 之前。这一条因此从「生产最常见」改成「授权还没跑到的那种坏形状」，
    口径见 `docs/progress/p6-round2-readings.md` 的「步 K 的读数」。）
    """
    ids = _seed(engine, grants=())
    _enqueue(engine, ids)
    index = IndexStub()

    results = _drive(engine, _handler(index, StubEmbedder(spec=embedding_spec(), log=[])))

    assert isinstance(results[0].error, ConflictError)
    assert "没有物化主体" in str(results[0].error)
    assert index.calls == []
    with Session(engine) as session:
        assert _version_state(session, ids.version_id) == ("pending", None)
        assert _active_flags(session, ids) == [False, False, False]


# ---------------------------------------------------------------------------
# 3. payload 只是对账材料
# ---------------------------------------------------------------------------


def test_a_stale_snapshot_count_does_not_change_the_verdict(engine: Engine) -> None:
    """`expected_chunks=99` 而库里三条：照跑照成功，只多一条痕。

    拿快照当闸门会让每一次合法重切都白烧 `max_attempts`——那正是要防的。反过来一声不响地按
    库现状跑完也不对：两侧对不上是运维唯一能看见「排队与执行之间动过」的机会。
    """
    ids = _seed(engine)
    _enqueue(engine, ids, payload={EXPECTED_CHUNKS_KEY: 99})
    drift: list[Any] = []

    results = _drive(
        engine, _handler(IndexStub(), StubEmbedder(spec=embedding_spec(), log=[]), drift=drift)
    )

    assert [result.succeeded for result in results] == [True]
    assert len(drift) == 1
    note = drift[0]
    assert note["expected_chunks"] == 99
    assert note["actual_chunks"] == len(TEXTS)
    assert note["version_id"] == ids.version_id


@pytest.mark.parametrize(
    ("value", "type_name"),
    [("十二" * 40, "str"), (True, "bool"), (2.5, "float")],
    ids=["str", "bool", "float"],
)
def test_a_non_numeric_snapshot_notes_the_type_not_the_value(
    engine: Engine, value: Any, type_name: str
) -> None:
    """非整数的 `expected_chunks`：痕里只有类型名，**没有原值**。

    payload 是 JSON 列，那一路可以装任意长文本，而 `on_drift` 的去向通常是日志。定位一行不需要
    看见脏串。`bool` 也在这一族里：`True == 1` 会让「三条 vs 一条」的比对悄悄通过。
    """
    ids = _seed(engine)
    _enqueue(engine, ids, payload={EXPECTED_CHUNKS_KEY: value})
    drift: list[Any] = []

    results = _drive(
        engine, _handler(IndexStub(), StubEmbedder(spec=embedding_spec(), log=[]), drift=drift)
    )

    assert [result.succeeded for result in results] == [True]
    assert len(drift) == 1
    note = drift[0]
    assert note["expected_type"] == type_name
    assert set(note) == {"job_id", "version_id", "reason", "expected_type"}
    assert repr(value) not in repr(note)


def test_a_matching_snapshot_leaves_no_note(engine: Engine) -> None:
    """对得上就一声不响：留痕的判据是「不符」，不是「对过账」。

    每条成功任务都记一笔，日志里的漂移信号就被稀释成 0——那是留痕最没用的形态。
    """
    ids = _seed(engine)
    _enqueue(engine, ids, payload={EXPECTED_CHUNKS_KEY: len(TEXTS)})
    drift: list[Any] = []

    results = _drive(
        engine, _handler(IndexStub(), StubEmbedder(spec=embedding_spec(), log=[]), drift=drift)
    )

    assert [result.succeeded for result in results] == [True]
    assert drift == []


def test_a_snapshot_that_omits_the_key_leaves_no_note(engine: Engine) -> None:
    """payload 里**没有** `expected_chunks`：不比对、不留痕、不报错。

    这是今天生产里的默认形状——全仓还没有任何入队点写这个键（生产者属 P6）。把「缺键」也算成
    漂移会让每条任务都记一笔，真正要看的「两侧对不上」就被稀释掉；把它算成错误更糟：那等于
    要求入队方先上线一个还不存在的字段。
    """
    ids = _seed(engine)
    _enqueue(engine, ids)
    drift: list[Any] = []

    results = _drive(
        engine, _handler(IndexStub(), StubEmbedder(spec=embedding_spec(), log=[]), drift=drift)
    )

    assert [result.succeeded for result in results] == [True]
    assert drift == []


def test_the_handler_works_without_any_observer_attached(engine: Engine) -> None:
    """不接 `on_drift` / `on_report` 也跑得完，且快照不符**不影响判定**。

    观察者可插拔，不是流程的一部分。单独写一条是因为「handler 里顺手 print」是这一层最容易
    长出来的东西：`loop.py` 的取舍是不 import logging、去向交给进程，这里同一个口径。
    """
    ids = _seed(engine)
    _enqueue(engine, ids, payload={EXPECTED_CHUNKS_KEY: 7})

    results = _drive(engine, _handler(IndexStub(), StubEmbedder(spec=embedding_spec(), log=[])))

    assert [result.succeeded for result in results] == [True]
    with Session(engine) as session:
        assert _version_state(session, ids.version_id) == ("ready", CLOCK)


def test_the_batch_ledger_reaches_the_observer(engine: Engine) -> None:
    """两批的账目是 `(0, 2)` 与 `(1, 1)`：批号与批大小都按实际切分出来。

    `batch_size` 必须是**这一批**的条数而不是规格值——尾批不满批是常态，报成 2 会让「这一轮
    烧了多少条」永远少算一条，而那是烧钱的账。
    """
    ids = _seed(engine)
    _enqueue(engine, ids)
    reports: list[BatchReport] = []

    _drive(
        engine,
        _handler(IndexStub(), StubEmbedder(spec=embedding_spec(), log=[]), reports=reports),
    )

    assert [(report.batch_index, report.batch_size) for report in reports] == [
        (0, BATCH),
        (1, 1),
    ]


# ---------------------------------------------------------------------------
# 4. 重放
# ---------------------------------------------------------------------------


def test_a_second_job_for_the_same_version_computes_no_vectors(engine: Engine) -> None:
    """同一个版本跑第二遍：一个新向量都不算，READY 照样落住。

    `attempts` / `max_attempts` 意味着重跑是常态路径，而 handler 与编排之间**没有**任何缓存或
    旁路——这条靠索引现状与 MySQL 现状现算。也是「payload 里没塞业务事实」的反证：第二遍不带
    任何上一轮的上下文，判定仍然一样。

    第二条任务**不带 `dedupe_key`**：同键会被幂等成同一行（那已是 succeeded），于是这条用例
    实际在断「什么都没跑」。
    """
    ids = _seed(engine)
    _enqueue(engine, ids)
    index = IndexStub()
    _drive(engine, _handler(index, StubEmbedder(spec=embedding_spec(), log=[])))

    second = _enqueue(engine, ids, dedupe_key=None)
    embedder = StubEmbedder(spec=embedding_spec(), log=[])

    results = _drive(engine, _handler(index, embedder))

    assert [result.succeeded for result in results] == [True]
    assert embedder.calls == []
    with Session(engine) as session:
        assert _job_row(session, second)[:2] == ("succeeded", 1)
        assert _version_state(session, ids.version_id) == ("ready", CLOCK)
        assert _active_flags(session, ids) == [True, True, True]
    assert index.visible_ids() == sorted(ids.chunk_ids)


# ---------------------------------------------------------------------------
# 5. EMBED 排最后一跳（版本激活）
# ---------------------------------------------------------------------------


def queued_index_jobs(session: Session, tenant_id: int) -> list[dict[str, Any]]:
    """本租户下 INDEX 那几条 job 的账目列。逐列取数（规矩 11），同一族理由。

    `kind` 走**列值**而不是「取回整行再比枚举」：`ingest_job.kind` 是 `enum_column`，
    整实体读会让库里一个陌生档位在行加载期抛裸 `LookupError`。
    """
    rows = session.execute(
        select(
            IngestJob.id,
            IngestJob.document_id,
            IngestJob.version_id,
            IngestJob.dedupe_key,
            IngestJob.payload,
            cast(IngestJob.status, String()),
            IngestJob.request_id,
        ).where(IngestJob.tenant_id == tenant_id, IngestJob.kind == JobKind.INDEX.value)
    ).all()
    names = ("id", "document_id", "version_id", "dedupe_key", "payload", "status", "request_id")
    return [dict(zip(names, row, strict=True)) for row in rows]


def test_a_settled_run_queues_the_activation_hop(engine: Engine) -> None:
    """向量算完、READY 落住的同一刻，排出一条 pending 的 INDEX。

    这一跳是链上「MySQL 侧写完了但没人让这一版生效」的那个缺口，而**没有任何观察者**
    （`on_drift` / `on_report` 都没接）也必须排——把排点挂在观察者分支里是这一族最省字的
    写法，也是错得最静的一种：注册点不注入 sink 的部署会整条链停在 EMBED 之后。
    """
    ids = _seed(engine)
    _enqueue(engine, ids)

    results = _drive(engine, _handler(IndexStub(), StubEmbedder(spec=embedding_spec(), log=[])))

    assert [result.succeeded for result in results] == [True]
    with Session(engine) as session:
        jobs = queued_index_jobs(session, ids.tenant_id)
    assert len(jobs) == 1
    activation = jobs[0]
    assert activation["status"] == "pending"
    # 两个坐标都要在：`activation.py` 要配对校验（version 属于 document），少一个就是一句
    # 「形状不对」的 409，而它报出来时已经烧完了一整版 embedding
    assert (activation["document_id"], activation["version_id"]) == (
        ids.document_id,
        ids.version_id,
    )
    assert activation["dedupe_key"] == f"index:{ids.version_id}:a1"


def test_the_queued_activation_job_inherits_the_request(engine: Engine) -> None:
    """EMBED 行带的那枚 id 原样落到 INDEX 行（0010 的贯通，链上第三跳）。

    走**真库行**而不是 `_claim()` 的内存快照：继承要证的正是「领取快照里读得到库里那一列」，
    内存快照造出来的值只证 `enqueue` 传参，证不到 `_snapshot`。两者各在一格，别混。
    """
    ids = _seed(engine)
    _enqueue(engine, ids, request_id="req-embed-seed")

    _drive(engine, _handler(IndexStub(), StubEmbedder(spec=embedding_spec(), log=[])))

    with Session(engine) as session:
        jobs = queued_index_jobs(session, ids.tenant_id)
    assert [job["request_id"] for job in jobs] == ["req-embed-seed"]


def test_the_queued_activation_job_carries_no_snapshot(engine: Engine) -> None:
    """INDEX 的 payload 是**空的**：这一跳的对账材料由 `activation.py` 现读库，不吃排队快照。

    顺手带一个 `expected_chunks` 不会报错，只会造出一个**没有消费者的字段**——`handlers.py`
    口径 1 说快照是「排队那一刻的意图」，而本跳唯一的判定是「这一版该不该对外生效」，
    它与块数无关。键名在这里也无处可借：`EXPECTED_CHUNKS_KEY` 归 EMBED 侧消费。
    """
    ids = _seed(engine)
    _enqueue(engine, ids, payload={EXPECTED_CHUNKS_KEY: len(TEXTS)})

    _drive(engine, _handler(IndexStub(), StubEmbedder(spec=embedding_spec(), log=[])))

    with Session(engine) as session:
        jobs = queued_index_jobs(session, ids.tenant_id)
    assert len(jobs) == 1
    assert jobs[0]["payload"] in ({}, None)


def test_the_activation_hop_is_queued_after_the_version_settles(engine: Engine) -> None:
    """语句序：`UPDATE document_version` 在前，`INSERT INTO ingest_job` 在后。

    继承步 H 那 16 发变异里唯一全绿存活的一发（「推档与排下一跳换序」）的教训：
    `runner.run_once` 抛出时回滚整个 unit of work，**两种排法的提交后终态相同**，所以只有
    「否决支抛出那一刻一条 job 都没排」与「同一事务内的先后」这两句话能守住它。
    同一事务内的先后不需要并发就能观察。
    """
    ids = _seed(engine)
    _enqueue(engine, ids)

    with _traced(engine) as trace:
        _drive(engine, _handler(IndexStub(), StubEmbedder(spec=embedding_spec(), log=[])))

    segments = _segments(trace)
    assert [segment[-1] for segment in segments] == [_COMMIT, _COMMIT], segments
    settle = segments[1]
    assert _index_of(settle, "UPDATE document_version") < _index_of(
        settle, "INSERT INTO ingest_job"
    )


def test_a_refused_vector_write_queues_no_index_job(engine: Engine) -> None:
    """第 2 批 embedding 炸掉：一条 INDEX 都不排。

    这一句**不能**只由「回滚会把排出去的 job 一起掀掉」兜着——那正是步 H 量出的形状：终态相同、
    过程不同，回滚替你说对了结论却没替你保证顺序。排点排在 `vectorize_version` 之后，
    否决支（`VectorWriteStateError` / 上游炸）根本不走到它。
    """
    ids = _seed(engine)
    _enqueue(engine, ids, max_attempts=2)
    log: list[str] = []

    results = _drive(
        engine,
        _handler(IndexStub(log=log), StubEmbedder(spec=embedding_spec(), log=log, fail_on_call=1)),
    )

    assert [result.succeeded for result in results] == [False]
    with Session(engine) as session:
        assert queued_index_jobs(session, ids.tenant_id) == []


def test_the_activation_key_follows_the_attempt_count(engine: Engine) -> None:
    """第二轮跑成的 EMBED 排出 `index:{v}:a2`，而不是撞回第一轮那条键。

    写死 `FIRST_ATTEMPT` 的表现是「向量重算了、激活没重跑」且**零报错**：第一轮那条 INDEX 已到
    终态，`enqueue` 按 `(tenant_id, dedupe_key)` 回读旧行直接返回。`keys.py` 的轮次段口径
    在 CHUNK 之后第二次有生产调用方。

    时钟要往后推：`fail` 写了 `run_after`，仍以 `T0` 领取的话第二轮**领不到**，
    那时 `attempts` 还是 1，这条用例就退化成上一条的副本。
    """
    ids = _seed(engine)
    job_id = _enqueue(engine, ids, max_attempts=3)
    handler = _handler(IndexStub(), StubEmbedder(spec=embedding_spec(), log=[]))

    first_log: list[str] = []
    _drive(
        engine,
        _handler(
            IndexStub(log=first_log),
            StubEmbedder(spec=embedding_spec(), log=first_log, fail_on_call=1),
        ),
    )
    _drive(engine, handler, now=T0 + timedelta(days=1))

    with Session(engine) as session:
        assert _job_row(session, job_id)[:2] == ("succeeded", 2)
        jobs = queued_index_jobs(session, ids.tenant_id)
    assert [job["dedupe_key"] for job in jobs] == [f"index:{ids.version_id}:a2"]


# ---------------------------------------------------------------------------
# 6. ACL_RECOMPUTE：物化 → 投影
# ---------------------------------------------------------------------------

#: 种进索引的「撤销前」主体集与它的指纹。**用 `acl_version_of` 现算，不写死一个数**：那批行的
#: `(principals, acl_version)` 必须自洽，否则「按版本判要不要重写」与「按主体集判」两种实现都
#: 能过关，而只有前者是本轮的口径（`acl_sync` 口径 2）。
PRIOR = ("user:9",)
PRIOR_VERSION = acl_version_of(PRIOR)


def _seed_acl(
    engine: Engine,
    *,
    level: AclLevel = AclLevel.DEPARTMENT,
    with_author: bool = True,
    with_dept: bool = True,
    slug: str = "acme",
) -> SimpleNamespace:
    """种一个「已 embed 过、权限待对齐」的现状，且**不手写 `document_acl`**。

    与 `_seed` 的区别正是本节要证的第一件事：那几行授权是 handler 自己物化出来的，不是测试替它
    写好的。`plant_vectorizable` 手写主体集是读侧用例的取巧（本轮之前全仓没有生产者），留到这里
    等于把被测的那一跳糊上——「物化跑没跑」与「物化跑对了没有」都再也看不出来。

    分块照旧 `is_active=False`、版本照旧 `pending`：本轮不碰放行，断「没碰」得有前提。
    """
    with Session(engine) as session:
        tenant = f.make_tenant(session, slug)
        kb = f.make_kb(session, tenant)
        author = f.make_user(session, tenant, "author") if with_author else None
        dept = f.make_department(session, tenant, "平台部") if with_dept else None
        document = f.make_document(
            session,
            tenant,
            kb,
            acl_level=level.value,
            created_by=None if author is None else author.id,
            owner_dept_id=None if dept is None else dept.id,
        )
        version = f.make_version(session, tenant, document, chunk_count=len(TEXTS))
        chunks = [
            f.make_chunk(session, tenant, version, ordinal=index, text=text, is_active=False)
            for index, text in enumerate(TEXTS)
        ]
        session.commit()
        return SimpleNamespace(
            tenant_id=int(tenant.id),
            kb_id=int(kb.id),
            document_id=int(document.id),
            version_id=int(version.id),
            chunk_ids=tuple(int(chunk.id) for chunk in chunks),
            author_id=None if author is None else int(author.id),
            dept_id=None if dept is None else int(dept.id),
        )


def _withdraw_document_facts(engine: Engine, document_id: int) -> None:
    """抹掉文档的作者与归属部门——一次真实的「收窄到零」，而不是手写一张空的授权表。

    走 UPDATE 而不是重种一篇文档：要的是「同一篇文档、同一批分块、索引里已经有行」这个现场，
    换一篇就把 `document_acl` 的第一轮产出抹平了，而那一轮正是本节其余用例的对照物。
    直写 `Document` 一列（不经 ORM 实体）也不会惊动 `acl_level` 那个 `enum_column`。
    """
    with Session(engine) as session:
        session.execute(
            update(Document)
            .where(Document.id == document_id)
            .values(created_by=None, owner_dept_id=None)
        )
        session.commit()


def _target(ids: SimpleNamespace) -> tuple[str, ...]:
    """`_seed_acl` 那个现状应有的主体集，按 `effective_document_principals` 的三条规则手推。

    手推而不是调被测函数：调它就等于让断言去比「函数 == 函数」，档位规则改坏了两侧一起改，
    这条用例永远绿。字面形状（`department:{id}` / `user:{id}`）就是 `principal_ref` 的输出。
    """
    refs: set[str] = set()
    if ids.dept_id is not None:
        refs.add(f"{PrincipalType.DEPARTMENT.value}:{ids.dept_id}")
    if ids.author_id is not None:
        refs.add(f"{PrincipalType.USER.value}:{ids.author_id}")
    return tuple(sorted(refs))


def _index_row(
    chunk_id: int,
    ids: SimpleNamespace,
    *,
    principals: tuple[str, ...] = PRIOR,
    acl_version: int = PRIOR_VERSION,
    active: bool = True,
) -> dict[str, Any]:
    """一行**完整**的索引行（与 `test_services_indexing_acl_sync.py` 同一份形状与同一份理由）。

    带满字段不是装饰：本节要断「没碰」的那几列（`is_active` / `text` / `dense` /
    `embedding_model` / `version_id`）必须先在场，才断得出它没被改。窄到只剩权限两列的用例会把
    「顺手整行覆盖」洗成看不见——那正是把这次写做成 partial 的意义所在。
    """
    return {
        "chunk_id": chunk_id,
        "tenant_id": ids.tenant_id,
        "kb_id": ids.kb_id,
        "document_id": ids.document_id,
        "version_id": ids.version_id,
        "ordinal": 0,
        "text": f"正文 {chunk_id}",
        "dense": [0.0] * DIM,
        "principals": list(principals),
        "is_active": active,
        "embedding_model": MODEL,
        "text_sha256": f"{chunk_id:064x}",
        "acl_version": acl_version,
    }


def _stub_with(*rows: dict[str, Any]) -> IndexStub:
    """建好集合的替身：本节的现场是「EMBED 早把集合建了，本轮只改权限」。

    必须走 `mark_collection_exists`——直接塞 `rows` 改不到 `_exists`，于是每条用例都以
    INDEX_ABSENT 收场，而那种红看起来像「编排没读到行」，不像「替身少了一步」。
    """
    stub = IndexStub()
    stub.mark_collection_exists()
    for row in rows:
        stub.rows[int(row["chunk_id"])] = dict(row)
    return stub


def _enqueue_acl(
    engine: Engine,
    ids: SimpleNamespace,
    *,
    payload: Any = _KEEP,
    **overrides: Any,
) -> int:
    """按 `dispatch_acl_change` 的形状排一条权限作业：坐标只有 document，`version_id` 恒为 None。

    不走真派发而手填 `enqueue`，是为了让本节与 1~4 节共用同一套种子与断言入口。派发本身
    （该不该排、键怎么拼、坏形状）由 `test_workers_acl_dispatch.py` 钉。
    """
    return _enqueue(
        engine,
        ids,
        kind=JobKind.ACL_RECOMPUTE,
        version_id=None,
        payload=(
            {TRIGGER_PAYLOAD_KEY: AclTrigger.GRANT_REVOKED.value} if payload is _KEEP else payload
        ),
        **overrides,
    )


def _acl_handler(
    index: IndexStub,
    *,
    drift: list[Any] | None = None,
    reports: list[AclSyncResult] | None = None,
) -> JobHandler:
    """装一个 ACL_RECOMPUTE handler。同样不碰 Settings：标量在这里手填。"""
    return build_acl_recompute_handler(
        client=index,
        collection=COLLECTION,
        clock=lambda: CLOCK,
        on_report=None if reports is None else reports.append,
        on_drift=None if drift is None else drift.append,
    )


def _acl_timestamps(session: Session, document_id: int) -> list[tuple[Any, Any]]:
    """`document_acl` 每行的 `(created_at, updated_at)`，按 id 升序。"""
    return [
        (row[0], row[1])
        for row in session.execute(
            select(DocumentAcl.created_at, DocumentAcl.updated_at)
            .where(DocumentAcl.document_id == document_id)
            .order_by(DocumentAcl.id)
        ).all()
    ]


def _calls(index: IndexStub) -> list[str]:
    """发出去的 RPC 名字序列。「读了什么、写了几批、有没有整行覆盖」一眼看全。"""
    return [label for label, _kwargs in index.calls]


def test_the_run_projects_the_materialized_set_into_every_index_row(engine: Engine) -> None:
    """一趟跑完：`document_acl` 是物化写出来的，索引三行都被推到目标主体集与目标版本。

    三行刻意摆成三种形状，各自挡一种接错的方式：

    - 第 0 行 `is_active=True`、第 1 行 `is_active=False`——**历史行也要刷**（裁决 3）。只刷
      当前版的实现照样能过第 0 行，而第 1 行是「切版后旧主体集被放行」那个洞的探测器。
    - 第 2 行的 `principals` **已经是目标值**，但 `acl_version` 停在 `PRIOR_VERSION`。这种行在
      库里是自相矛盾的（内容与指纹对不上），而按指纹判就必须重写它。只按主体集判「要不要刷」的
      实现会跳过它，于是那一行的指纹永久停在旧值，下一次同步继续读成「已是最新」。
    """
    ids = _seed_acl(engine)
    target = _target(ids)
    first, second, third = ids.chunk_ids
    index = _stub_with(
        _index_row(first, ids, active=True),
        _index_row(second, ids, active=False),
        _index_row(third, ids, principals=target),
    )
    _enqueue_acl(engine, ids)

    results = _drive(engine, _acl_handler(index), kind=JobKind.ACL_RECOMPUTE)

    assert [result.succeeded for result in results] == [True]
    assert _calls(index) == ["query", "upsert_partial"]
    with Session(engine) as session:
        assert acl_rows(session, ids.document_id) == [
            (PrincipalType.DEPARTMENT.value, str(ids.dept_id), AclSource.LEVEL.value),
            (PrincipalType.USER.value, str(ids.author_id), AclSource.LEVEL.value),
        ]
    for chunk_id in ids.chunk_ids:
        row = index.rows[chunk_id]
        assert row["principals"] == list(target)
        assert row["acl_version"] == acl_version_of(target)
    # 口径 5：只同步权限，可见性一律原样留着
    assert [
        index.rows[ids.chunk_ids[0]]["is_active"],
        index.rows[ids.chunk_ids[1]]["is_active"],
    ] == [
        True,
        False,
    ]


def test_the_injected_clock_reaches_the_materialized_rows(engine: Engine) -> None:
    """同一轮写出的所有行共享注入的那个时间戳。

    `CLOCK` 故意不等于 `utc_now()`，所以这条断的是「clock 真的透到了物化」，而不是「默认参数
    没被替换」。运维按「哪一轮重算的」筛 `document_acl` 靠的就是这一个值——逐行取墙上时钟会给出
    互不相同的微秒，等于没有轮次。
    """
    ids = _seed_acl(engine)
    _enqueue_acl(engine, ids)

    _drive(engine, _acl_handler(_stub_with()), kind=JobKind.ACL_RECOMPUTE)

    with Session(engine) as session:
        stamps = _acl_timestamps(session, ids.document_id)
    assert stamps == [(CLOCK, CLOCK), (CLOCK, CLOCK)]


def test_the_acl_run_never_touches_the_ready_columns(engine: Engine) -> None:
    """权限作业一条 `UPDATE chunk` / `UPDATE document_version` 都不发。

    这条 job 的语义是「让权限等于库现状」，而**不是**「把这一版放出去」。按语句流断而不是只看
    结果状态：状态断言（`status` 仍是 pending、`is_active` 仍是 False）在「先放行再失败回滚」的
    实现下同样成立，只有语句流能说明它压根没打算碰那两张表。
    """
    ids = _seed_acl(engine)
    _enqueue_acl(engine, ids)

    with _traced(engine) as trace:
        _drive(engine, _acl_handler(_stub_with()), kind=JobKind.ACL_RECOMPUTE)

    assert [s for s in trace if s.startswith("UPDATE chunk")] == []
    assert [s for s in trace if s.startswith("UPDATE document_version")] == []
    with Session(engine) as session:
        assert _version_state(session, ids.version_id) == ("pending", None)
        assert _active_flags(session, ids) == [False, False, False]


def test_the_materialized_rows_and_the_settlement_share_one_commit(engine: Engine) -> None:
    """物化 `document_acl` 与 `succeed` 落在同一次提交里，领取仍是更早的那一次。

    与第 1 节那条同一件事的 ACL 半边。断法也一样：按段切语句流。分开的后果不是「慢一点」——
    自己提交会把同批别的 job 尚未结算的写入一起带走，而 `run_once` 的原子单位是「一条 job」。
    """
    ids = _seed_acl(engine)
    _enqueue_acl(engine, ids)

    with _traced(engine) as trace:
        _drive(engine, _acl_handler(_stub_with()), kind=JobKind.ACL_RECOMPUTE)

    segments = _segments(trace)
    assert [seg[-1] for seg in segments] == [_COMMIT, _COMMIT]
    claim, settle = segments
    assert [s for s in claim if "document_acl" in s] == []
    assert _index_of(settle, "INSERT INTO document_acl") < _index_of(settle, "UPDATE ingest_job")


@pytest.mark.parametrize("bad", [True, 0, -1])
def test_a_bad_document_coordinate_is_refused_before_any_query(engine: Engine, bad: Any) -> None:
    """坏 `document_id` → 409，且一条 SELECT 都没发。

    与第 2 节 EMBED 那条成对。ACL 侧的坐标只有 `document_id` 一个，所以它是**唯一**的入口守卫：
    少了它，`True` 会一路走进 `materialize_document_acl` 的正整数守卫，报成裸 `ValidationError`
    ——worker 侧就是一条指不回哪一列的内部异常。
    """
    index = IndexStub()
    handler = _acl_handler(index)

    with (
        _traced(engine) as trace,
        Session(engine) as session,
        pytest.raises(JobStateError) as caught,
    ):
        handler(session, _claim(kind=JobKind.ACL_RECOMPUTE, document_id=bad, version_id=None))

    assert trace == []
    assert index.calls == []
    assert caught.value.detail["field"] == "document_id"


def test_a_version_coordinate_is_never_consulted(engine: Engine) -> None:
    """作业行里躺着一格**本文档之外**的 `version_id`：照跑照成功，刷的仍是本文档的行。

    `dispatch_acl_change` 恒写 `version_id=None`，而这一列是可空的，所以「库里有一行带了别的值」
    只可能是有人直接改表（或入队之后别的作业动过行）。handler 必须**压根不看**它：ACL 的作用域是
    文档，索引重写覆盖该文档全部版本的行。看了就有两种坏法——按它过滤会把「刷全版本」降级成
    「刷那一版」（撤销滞留），按它校验则让一行脏坐标把整篇文档的重算挡死（fail-closed 过头）。

    故意不用一个不存在的版本：`ingest_job.version_id` 带外键，SQLite 侧 `PRAGMA foreign_keys=ON`
    会在插入时就炸成 `IntegrityError`，测不到 handler。这里给的是**真存在但既不属于本文档、
    也不属于本租户**的那一格——两种误用都会让它读回一份空索引集或报一次归属不符。
    """
    ids = _seed_acl(engine)
    theirs = _seed_acl(engine, slug="other")
    _raw_job(
        engine,
        tenant_id=ids.tenant_id,
        document_id=ids.document_id,
        version_id=theirs.version_id,
        kind=JobKind.ACL_RECOMPUTE,
    )
    index = _stub_with(*[_index_row(chunk_id, ids) for chunk_id in ids.chunk_ids])

    results = _drive(engine, _acl_handler(index), kind=JobKind.ACL_RECOMPUTE)

    assert [result.succeeded for result in results] == [True]
    assert index.rows[ids.chunk_ids[0]]["acl_version"] == acl_version_of(_target(ids))


class _IndexThatBreaksOnWrite(IndexStub):
    """读照常、第一条写就炸：现场是「MySQL 已物化，索引侧写不进去」。

    炸在 `upsert` 而不是 `query`，才能同时证两件事：索引 RPC 抛错时 MySQL 一条不留，以及
    **MySQL 写确实排在索引写之前**（后者的可观测形式只有「回滚掉的 INSERT 出现过」）。
    """

    def upsert(self, **kwargs: Any) -> dict[str, Any]:
        # 先取一眼 `data` 再炸：键名若漂移，这里 KeyError 指向替身接口，而不是把「我们没发出
        # 合法的写」伪装成「上游拒写」，让下面那条断言变成假绿。
        rows = kwargs["data"]
        raise RuntimeError(f"索引说写不进去（{len(rows)} 行未落）")


def test_an_index_failure_leaves_no_materialized_rows(engine: Engine) -> None:
    """索引 RPC 抛错：异常穿出、作业判 failed、物化的行一起回滚、索引一字未改。

    这是「MySQL 写在前、索引写在后」那条硬顺序的**唯一**可观测后果，也是最要紧的一条：Milvus
    没有事务，所以只有把不可回滚的那一步排最后，失败现场才是「什么都没发生，重放即可」。反过来排
    会留下「MySQL 回到旧集合、索引已写新集合」——那是一次扩权，方向比漏刷更坏。
    """
    ids = _seed_acl(engine)
    job_id = _enqueue_acl(engine, ids)
    rows = [_index_row(chunk_id, ids) for chunk_id in ids.chunk_ids]
    index = _IndexThatBreaksOnWrite()
    index.mark_collection_exists()
    for row in rows:
        index.rows[int(row["chunk_id"])] = dict(row)

    with _traced(engine) as trace:
        results = _drive(engine, _acl_handler(index), kind=JobKind.ACL_RECOMPUTE)

    assert isinstance(results[0].error, RuntimeError)
    assert results[0].settled_as is JobStatus.FAILED
    assert any(s.startswith("INSERT INTO document_acl") for s in trace)
    assert _calls(index) == ["query"]
    with Session(engine) as session:
        assert acl_rows(session, ids.document_id) == []
        assert "RuntimeError" in str(_job_row(session, job_id)[2])
    for row in rows:
        assert index.rows[int(row["chunk_id"])]["acl_version"] == PRIOR_VERSION


def test_an_emptied_document_drops_the_index_rows_and_still_succeeds(engine: Engine) -> None:
    """先物化一遍，再把文档事实抽干：清 `document_acl`、摘掉索引行、作业**成功**、零痕。

    空主体集是 fail-closed 收窄的合法结果，不是错误（裁决 5）。判成失败的代价是它烧光
    `max_attempts` 后在日志里留一条「权限重算炸了」，而现场其实是「这篇文档现在谁都不该看见」。
    走 `delete_by_document` 而不是「写一个空数组」也有理由：空数组与「授权还没同步过来」在检索
    结果上不可区分，而摘行不会。

    写成**两遍**而不是直接种一篇「本来就没主体」的文档，是为了让最后那句 `drift == []` 真说话：
    留痕条件读的是 `rows_written + rows_deleted`，一步到位的空文档两个数都是 0，于是「把 EMPTIED
    算进 `_INDEX_UNTOUCHED`」那种改法根本不会被触发（变异验过：直接种空文档时它存活）。先写过再
    抽干，`rows_deleted` 才非零。顺带这一遍也证了第一次物化真产出了主体集——不必再单开一条。
    """
    ids = _seed_acl(engine)
    index = _stub_with(*[_index_row(chunk_id, ids) for chunk_id in ids.chunk_ids])
    _enqueue_acl(engine, ids)
    _drive(engine, _acl_handler(index), kind=JobKind.ACL_RECOMPUTE)
    assert _calls(index) == ["query", "upsert_partial"]

    _withdraw_document_facts(engine, ids.document_id)
    second = _enqueue_acl(engine, ids, dedupe_key=None)
    drift: list[Any] = []

    results = _drive(engine, _acl_handler(index, drift=drift), kind=JobKind.ACL_RECOMPUTE)

    assert [result.succeeded for result in results] == [True]
    # 摘除那一支不读索引：`emptied` 排在读之前，一次 delete 就是全部动作
    assert _calls(index) == ["query", "upsert_partial", "delete"]
    assert index.rows == {}
    with Session(engine) as session:
        assert acl_rows(session, ids.document_id) == []
        assert _job_row(session, second)[:2] == ("succeeded", 1)
    # 摘除是一次**合法**的收窄，不是「索引一行没碰」：那一支真发了 delete，只是回包形状让
    # `deleted_index_rows` 恒为 0。把 EMPTIED 放进 `_INDEX_UNTOUCHED`，每次收权到零都会
    # 多出一条噪声痕。
    assert drift == []


@pytest.mark.parametrize(
    "payload", [{}, {TRIGGER_PAYLOAD_KEY: None}], ids=["no_key", "explicit_none"]
)
def test_a_missing_trigger_notes_without_changing_the_verdict(
    engine: Engine, payload: dict[str, Any]
) -> None:
    """payload 里读不到 `trigger`：照跑照成功，只多一条痕。

    handler 不按 trigger 分支，所以「谁排的这条」不影响它做什么——这是一次自愈合投影。留痕的价值
    在反方向：生产里所有 ACL 作业都经 `dispatch_acl_change` 排，那条路必带这个键，于是缺键只可能
    是有人直接写表。断「结果没变」与「痕发了」两件事，少断前一件就会把留痕写成闸门。

    两个参数是同一种处置：键不存在与「键在而值是 None」都报「缺 trigger」。第二格值得单摆——
    `{"trigger": null}` 在 JSON 列里完全写得进去，而按「取不到就是缺」判比按 `'in' payload` 判
    少一种需要分辨的形状。索引带上三行，否则第二族痕会一起发出来，`len(drift) == 1` 就不再
    单独指向 trigger 这一族。
    """
    ids = _seed_acl(engine)
    index = _stub_with(*[_index_row(chunk_id, ids) for chunk_id in ids.chunk_ids])
    _enqueue_acl(engine, ids, payload=payload)
    drift: list[Any] = []

    results = _drive(engine, _acl_handler(index, drift=drift), kind=JobKind.ACL_RECOMPUTE)

    assert [result.succeeded for result in results] == [True]
    assert len(drift) == 1
    assert drift[0]["document_id"] == ids.document_id
    assert "缺 trigger" in str(drift[0]["reason"])


@pytest.mark.parametrize(
    ("raw", "expected_type"),
    [
        ("user_pinged_the_bot", "str"),
        (999_999, "int"),
        (True, "bool"),
        ({"a": "x"}, "mappingproxy"),
    ],
    ids=["unknown_str", "int", "bool", "nested_mapping"],
)
def test_an_unrecognised_trigger_notes_the_type_not_the_value(
    engine: Engine, raw: Any, expected_type: str
) -> None:
    """不认识的 `trigger`：只给类型名，不回显原始值，且**不改变结果**。

    `payload` 是 JSON 列，可以装任意长的文本，而 `on_drift` 的去向通常是日志。与 EMBED 侧
    `expected_chunks` 那条同一口径。`True` 单独摆一档：它是 `int` 的子类，一个按「是不是字符串」
    判的写法会把它报成 `int`，而它落进键里是 `...:True`。最后一档挡的是「把值 `str()` 一次
    塞进痕里」那种写法——那等于把无界文本送回日志。

    那一档报的是 `mappingproxy` 而不是 `dict`（同一位置塞一个 `list` 会报成 `tuple`），这是
    **领取快照的形状不是 bug**：handler 读的是 `ClaimedJob.payload`，那份快照由 `freeze_payload`
    （`workers/payload.py`）逐层冻成只读视图——Mapping → `MappingProxyType`，序列 → `tuple`。
    （反证过两条：`copy_payload` 写入方向保留普通 dict/list，纯 JSON 往返也保留，所以代理与
    tuple 只能来自读取那一步，不是列类型也不是 JSON 规范化。）痕说的是「这一列里躺着个什么形状的
    东西」，按 handler 实际收到的运行时类型报，比映射回 JSON 的名字准——后者要多一层与判定无关
    的翻译，而且报出来的那个名字现场根本看不到。
    """
    ids = _seed_acl(engine)
    index = _stub_with(*[_index_row(chunk_id, ids) for chunk_id in ids.chunk_ids])
    _enqueue_acl(engine, ids, payload={TRIGGER_PAYLOAD_KEY: raw})
    drift: list[Any] = []

    results = _drive(engine, _acl_handler(index, drift=drift), kind=JobKind.ACL_RECOMPUTE)

    assert [result.succeeded for result in results] == [True]
    assert len(drift) == 1
    assert drift[0]["trigger_type"] == expected_type
    assert repr(raw) not in str(drift[0])


def test_a_recognised_trigger_leaves_no_note(engine: Engine) -> None:
    """派发写的那个键值：零痕。

    与前两条成对。少了这条，「留痕恒发」的实现也能全绿——而一条永远在响的痕等于没有痕。
    """
    ids = _seed_acl(engine)
    index = _stub_with(*[_index_row(chunk_id, ids) for chunk_id in ids.chunk_ids])
    _enqueue_acl(engine, ids)
    drift: list[Any] = []

    results = _drive(engine, _acl_handler(index, drift=drift), kind=JobKind.ACL_RECOMPUTE)

    assert [result.succeeded for result in results] == [True]
    assert drift == []


@pytest.mark.parametrize(
    ("index", "expected_outcome"),
    [
        (IndexStub(), AclSyncOutcome.INDEX_ABSENT.value),
        (_stub_with(), AclSyncOutcome.NOTHING_INDEXED.value),
    ],
    ids=["index_absent", "nothing_indexed"],
)
def test_a_real_change_with_an_untouched_index_is_noted(
    engine: Engine, index: IndexStub, expected_outcome: str
) -> None:
    """MySQL 有账目而索引一行没碰：发一条带 outcome 的痕。

    这是本仓**最接近**「索引主体集 != MySQL」对账探针的东西（那条探针本身没有）。要读准它的边界：
    多数命中是合法时序——文档还没 embed 过，或索引被重灌后没回填，而下一次 EMBED 会按当时现读的
    主体集写入，于是自愈。两个参数化的现场都是这一族：一个集合都还没建，一个建了但这篇文档零行。
    """
    ids = _seed_acl(engine)
    _enqueue_acl(engine, ids)
    drift: list[Any] = []

    results = _drive(engine, _acl_handler(index, drift=drift), kind=JobKind.ACL_RECOMPUTE)

    assert [result.succeeded for result in results] == [True]
    assert len(drift) == 1
    assert drift[0]["outcome"] == expected_outcome
    assert drift[0]["rows_written"] == 2
    assert drift[0]["rows_deleted"] == 0


def test_an_already_current_index_is_not_reported_as_untouched(engine: Engine) -> None:
    """MySQL 这次写了行、索引却早已是目标版本：**不发**「索引一行没碰」。

    把 `ALREADY_CURRENT` 放进 `_INDEX_UNTOUCHED` 是「看起来更保守」的改法，实际会把那条痕唯一的
    用途（有人绕过物化直写 `document_acl`）淹在噪声里。而且这个现场不是构造出来的：上一轮索引 RPC
    中途失败时，MySQL 回滚了、已发出的那几批 partial update 留在索引里（见上面失败那条），下一次
    重跑就正好是「物化写了 2 行 + 索引已是目标」。这时报「一行没碰」是**谎**。

    `_calls == ["query"]` 一起断：读一次、零写，正是 `acl_sync` 口径 2 的形状。
    """
    ids = _seed_acl(engine)
    target = _target(ids)
    index = _stub_with(
        *[
            _index_row(chunk_id, ids, principals=target, acl_version=acl_version_of(target))
            for chunk_id in ids.chunk_ids
        ]
    )
    _enqueue_acl(engine, ids)
    drift: list[Any] = []

    results = _drive(engine, _acl_handler(index, drift=drift), kind=JobKind.ACL_RECOMPUTE)

    assert [result.succeeded for result in results] == [True]
    assert drift == []
    assert _calls(index) == ["query"]


def test_both_families_of_note_can_fire_in_one_run(engine: Engine) -> None:
    """一个坏 trigger + 一个没碰过的索引：**两条痕都发**。

    这条专门钉 `_report_acl_drift` 的**不 early-return**（与 EMBED 侧 `_report_drift` 相反）。
    上面每一条留痕用例都只让一族成立，所以「trigger 那族发完就 return」那种写法在它们里全绿——
    而那正是两处都坏的一次现场：既是有人绕过派发直写表，又没有任何索引行被更新，两件事合起来
    才指向「这条作业白跑」。断的是**两条各说一族**，不是「有痕」。
    """
    ids = _seed_acl(engine)
    index = IndexStub()
    _enqueue_acl(engine, ids, payload={TRIGGER_PAYLOAD_KEY: "user_pinged_the_bot"})
    drift: list[Any] = []

    results = _drive(engine, _acl_handler(index, drift=drift), kind=JobKind.ACL_RECOMPUTE)

    assert [result.succeeded for result in results] == [True]
    assert len(drift) == 2
    assert "trigger" in str(drift[0]["reason"])
    assert "索引" in str(drift[1]["reason"])
    assert drift[0]["trigger_type"] == "str"
    assert drift[1]["outcome"] == AclSyncOutcome.INDEX_ABSENT.value
    assert all(entry["document_id"] == ids.document_id for entry in drift)


def test_a_replay_with_nothing_to_change_leaves_no_note(engine: Engine) -> None:
    """同一篇文档跑第二遍、索引里又没有它的行：物化零账目，于是**不发**那条痕。

    钉的是留痕条件里的 `moved` 那一半。少了它，每次通讯录同步都会为「还没 embed 过的文档」发
    一条「索引一行没碰」，而那条痕的真正用途——有人绕过物化直写 `document_acl`——会被噪声埋掉。
    """
    ids = _seed_acl(engine)
    index = _stub_with()
    _enqueue_acl(engine, ids)
    _drive(engine, _acl_handler(index), kind=JobKind.ACL_RECOMPUTE)

    second = _enqueue_acl(engine, ids, dedupe_key=None)
    drift: list[Any] = []
    results = _drive(engine, _acl_handler(index, drift=drift), kind=JobKind.ACL_RECOMPUTE)

    assert [result.succeeded for result in results] == [True]
    assert drift == []
    with Session(engine) as session:
        assert _job_row(session, second)[:2] == ("succeeded", 1)


def test_the_sync_ledger_reaches_the_observer(engine: Engine) -> None:
    """账目原样到观察者手里，且满足 `index_rows_read == skipped_current + len(rewritten)`。

    `on_report` 是可插拔的观测口，不参与判定。那条不变式要在这儿再断一次：它已在
    `test_services_indexing_acl_sync.py` 里按分支钉过，但 handler 这一层若换了 `Materialization`
    的取法（比如自己重算一遍主体集），账目与索引就会各说各话，而两边都不会报错。
    """
    ids = _seed_acl(engine)
    target = _target(ids)
    first, second, third = ids.chunk_ids
    index = _stub_with(
        _index_row(first, ids),
        _index_row(second, ids, active=False),
        _index_row(third, ids, principals=target, acl_version=acl_version_of(target)),
    )
    _enqueue_acl(engine, ids)
    reports: list[AclSyncResult] = []

    _drive(engine, _acl_handler(index, reports=reports), kind=JobKind.ACL_RECOMPUTE)

    assert len(reports) == 1
    ledger = reports[0]
    assert ledger.document_id == ids.document_id
    assert ledger.outcome is AclSyncOutcome.REWRITTEN
    assert ledger.rewritten_chunk_ids == tuple(sorted((first, second)))
    assert ledger.skipped_current == 1
    assert ledger.index_rows_read == 3
    assert ledger.batch_count == 1
    assert ledger.index_rows_read == ledger.skipped_current + len(ledger.rewritten_chunk_ids)
