"""第一个真实 handler 的接缝断言：坐标取自领取快照、事实取自库、提交归 `run_once`。

编排本身（步骤顺序、中断路径、RPC 形状）在 `test_indexing_vectorize.py`，服务端语义在
`test_indexing_vectorize_lite.py`。本文件只管那道**接缝**，分节与下面的分组一一对应，
每组各对应一个「接错了也不会红」的形状：

1. **事务归属**：READY 的写入必须与 job 的结算落在**同一次提交**里，而领取自己
   是一次更早的提交。按 engine 事件的 commit / rollback 把语句流切成段来断，不靠时序也不靠
   mock 计数——「handler 顺手 commit 一次」在功能测试里看不出来（业务照样落住），却把
   `run_once` 的原子单位拆掉了：同批别的 job 尚未结算的写入会被它一起带走。
2. **坐标从哪来**：`version_id` 缺失或不是正整数、`document_id` 缺失、`document_id` 是**过期的**、
   版本属于**另一个租户**、`document_acl` 还没物化。前一种由 handler 自己判，中间两种必须让它
   走到 `vectorize_version` 的对账才炸——而后两种炸法只有「透传快照」才存在：总是现读
   document_id 会让 `_read_version_state` 那句归属比对退化成永真式。未物化那条排在
   `ensure_collection` 之前：今天全仓没有任何代码写 `document_acl`，所以生产里跑 EMBED
   最常见的就是这条 409，它不该留下半版索引现场。
3. **payload 只是对账材料**：`expected_chunks` 与库里现数不符**不改变判定**，
   只经 `on_drift` 留一条痕；痕里不回显原始值（那是 JSON 列，可以装任意长文本，而
   `on_drift` 的去向通常是日志）。不接观察者就等于不记，也不炸。
4. **重放**：同一版本跑第二遍不重算向量——`attempts` 意味着重跑是常态路径，而判据在索引那边。

`_TRANSACTION_QUOTA`（`test_workers_claim.py`）与「worker 层不 import Settings」两条门禁按
`workers/*.py` glob 自动覆盖 `handlers.py`，所以这里不需要第三份结构断言。

真库那几条（handler 正在写时另一连接能续租、bulk UPDATE 与 `FOR UPDATE` 的并发交叠、两个常驻
worker 并跑 EMBED）SQLite 给不出，仍在 `test_workers_claim_mysql.py` 那一档，默认路径跑不到。
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import String, cast, create_engine, event, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from kb.core.errors import ConflictError
from kb.db.base import Base
from kb.db.models import Chunk, Document, DocumentVersion, IngestJob
from kb.db.models.enums import JobKind, JobStatus, PrincipalType
from kb.llm.call import ModelCallError
from kb.llm.embeddings import BatchReport
from kb.llm.policy import RetryPolicy
from kb.services.indexing.errors import VectorWriteStateError
from kb.workers import ClaimedJob, JobHandler, JobRunResult, JobStateError, enqueue, run_once
from kb.workers.handlers import EXPECTED_CHUNKS_KEY, build_embed_handler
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
    payload: dict[str, Any] | None = None,
    document_id: Any = _KEEP,
    version_id: Any = _KEEP,
    dedupe_key: Any = _KEEP,
    max_attempts: int = 1,
) -> int:
    """排一条 EMBED 并**提交**——`run_once` 要领的是一行已提交的 pending。

    `document_id=None` / `version_id=None` 是「快照没记这个坐标」的形状，走的是 `enqueue`
    合法的入参（那两列可空）。坐标不对得上的那种脏行造不出来，见 `_raw_job`。
    """
    with Session(engine) as session:
        job = enqueue(
            session,
            tenant_id=ids.tenant_id,
            kind=JobKind.EMBED,
            dedupe_key=f"embed-{ids.version_id}" if dedupe_key is _KEEP else dedupe_key,
            payload=payload,
            document_id=ids.document_id if document_id is _KEEP else document_id,
            version_id=ids.version_id if version_id is _KEEP else version_id,
            max_attempts=max_attempts,
        )
        session.commit()
        return int(job.id)


def _raw_job(
    engine: Engine,
    *,
    tenant_id: int,
    document_id: int | None,
    version_id: int,
    max_attempts: int = 1,
) -> int:
    """绕过 `enqueue` 直接写一行：坏坐标的形状只有这么造得出来。

    `_require_target` 会拦「document 与 version 不对得上」以及跨租户，而**库里已经躺着这么一行**
    正是 handler 要防的形态（有人直接改表，或入队之后别的作业动了行）。用直写而不是「先 enqueue
    再 UPDATE」：后者同样绕过校验，却多一次提交而不多一份信息。
    """
    with Session(engine) as session:
        job = IngestJob(
            tenant_id=tenant_id,
            kind=JobKind.EMBED.value,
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


def _drive(engine: Engine, handler: JobHandler) -> tuple[JobRunResult, ...]:
    with Session(engine) as session:
        return run_once(session, worker_id=WORKER, now=T0, handlers={JobKind.EMBED: handler})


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

    这是生产里 EMBED 今天最常见的失败（全仓还没有任何代码写 `document_acl`，物化属 ACL 那一轮）。
    排在 `ensure_collection` 之前是有意的：一个没配权限的文档不该先在向量库里留下一个空集合。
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
