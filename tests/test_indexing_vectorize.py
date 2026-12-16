"""`vectorize_version` 的编排断言：顺序、中断路径、以及「哪些事实不许自己拼」。

替身索引**带状态**（不像 `test_vectorstore_client.py` 的 `_StubClient` 只记录形状）：
本轮要证的是「翻列前看不见、翻列后看得见」这类**顺序**事实，而顺序只有在「写了能读回」
的替身上才看得见。它仍然不是 Milvus——服务端语义在 `test_indexing_vectorize_lite.py`，
桩件证的只是编排没有把顺序写反。

`IndexStub` / `StubEmbedder` / `plant_vectorizable` 住在 `tests/stubs.py`，与本仓第一个真实
handler 的用例（`tests/test_workers_handlers.py`）共用一份。那不是「顺手抽公共代码」：
handler 那条要证的是「它装出来的 target 真能驱动这套 RPC」，复制替身就等于让 handler 用
自己那份契约验自己。

十条重点，每条对应一个会静默出错的形状：

1. **守卫先于任何 RPC**：参数与现状不合格时索引一条没被碰过。半版写进索引、MySQL 一条
   没动的现场，比直接失败难收拾得多（下一次跑会把那半版当成完整的一版）。
2. **`embedder.spec` 与 target 必须对账**：写进索引的 `embedding_model` 与算出 `dense`
   的模型不是同一个，不报错，只会让召回静默变差。
3. **复用判定只读索引**（`IndexedRow`），不读 `chunk.embedding_model`——`write_chunks`
   对复用行也重写那一列，它说的是「该用哪个模型」不是「向量是谁算的」。
4. **正文按字节预检**，且在 embed 之前：一块 17KB 的正文烧完整版 embedding 才被
   `prepared_row` 拒掉，是最贵的一种失败。
5. **算一批写一批**（`is_active=False`），整版齐了才 `activate_chunks`。
6. **先删 stale 再翻可见性**：反过来的话一次失败的删除留下一批可见的孤儿行。
7. **中断路径**：第 2 批炸掉时索引里没有任何可见的本版行，MySQL 的 `is_active` /
   `status` / `indexed_at` 一条没变。
8. **只 flush 不 commit**，结算与上层的 job 进度在同一个 unit of work 里。
9. **不写索引里没有的列**：`section_path` / `heading` / `page_start` / `page_end` 是
   MySQL 的引用列，索引 schema 没这几列，`prepared_row` 会当未声明字段直接拒。
10. **放行前重读主体集**（`vectorize` 口径 9）：烧向量那几秒里 ACL_RECOMPUTE 可以整篇跑完，
    收尾若还按作业开始时那份集合覆盖，索引会回到旧集且**指纹自洽**，撤销就此滞留。落点第十节。
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import String, Update, cast, delete, event, select
from sqlalchemy.dialects import mysql

import factories as f
from kb.core.errors import ConflictError
from kb.db.models import Chunk, DocumentAcl, DocumentVersion
from kb.db.models.enums import AclSource, PrincipalType
from kb.llm.call import ModelCallError
from kb.llm.policy import RetryPolicy
from kb.services.acl.index_state import acl_version_of, read_acl_index_state
from kb.services.indexing.acl_sync import _ACL_REWRITE_MAX_ROWS
from kb.services.indexing.errors import ChunkNotIndexableError, VectorWriteStateError
from kb.services.indexing.target import EMBEDDING_MODEL_MAX_LENGTH, VectorWriteTarget
from kb.services.indexing.vectorize import ChunkSource, plan_vector_sync, vectorize_version
from kb.vectorstore import client as vc
from kb.vectorstore import schema as vs
from stubs import (
    DIM,
    MODEL,
    IndexStub,
    StubEmbedder,
    dim_of_schema,
    embedding_spec,
    plant_vectorizable,
)

COLLECTION = "kb_chunks_probe"
#: 结算时刻注入固定值：断 `indexed_at` 要能逐字比，而「重放」那几条靠的就是同一个时钟源
_NOW = datetime(2026, 12, 9, 3, 4, 5)


def _target_for(world: SimpleNamespace, **overrides: Any) -> VectorWriteTarget:
    values: dict[str, Any] = {
        "tenant_id": world.tenant.id,
        "document_id": world.document.id,
        "version_id": world.version.id,
        "collection": COLLECTION,
        "embedding_model": MODEL,
        "embedding_dim": DIM,
    }
    values.update(overrides)
    return VectorWriteTarget(**values)  # type: ignore[arg-type]


def _target(**overrides: Any) -> VectorWriteTarget:
    """与 `_target_for` 同一批坐标，但脱离库：构造期校验不该需要数据库。"""
    values: dict[str, Any] = {
        "tenant_id": 1,
        "document_id": 1,
        "version_id": 1,
        "collection": COLLECTION,
        "embedding_model": MODEL,
        "embedding_dim": DIM,
    }
    values.update(overrides)
    return VectorWriteTarget(**values)  # type: ignore[arg-type]


def _call(
    session: Any,
    index: IndexStub,
    embedder: StubEmbedder,
    target: VectorWriteTarget,
    *,
    now: datetime = _NOW,
    on_report: Callable[[Any], None] | None = None,
) -> Any:
    return vectorize_version(
        session,
        index,  # type: ignore[arg-type]
        target=target,
        embedder=embedder,
        now=now,
        retry=RetryPolicy(max_attempts=1),
        sleeper=lambda _: None,
        on_report=on_report,
    )


def _run(
    session: Any,
    *,
    world: SimpleNamespace | None = None,
    index: IndexStub | None = None,
    embedder: StubEmbedder | None = None,
    log: list[str] | None = None,
    target: VectorWriteTarget | None = None,
    now: datetime = _NOW,
    on_report: Callable[[Any], None] | None = None,
) -> SimpleNamespace:
    """跑一遍完整编排，把四个当事人一起交回给断言。"""
    resolved_world = world if world is not None else plant_vectorizable(session)
    resolved_log: list[str] = log if log is not None else []
    resolved_index = index if index is not None else IndexStub(log=resolved_log)
    resolved_embedder = (
        embedder if embedder is not None else StubEmbedder(spec=embedding_spec(), log=resolved_log)
    )
    result = _call(
        session,
        resolved_index,
        resolved_embedder,
        target if target is not None else _target_for(resolved_world),
        now=now,
        on_report=on_report,
    )
    return SimpleNamespace(
        world=resolved_world,
        index=resolved_index,
        embedder=resolved_embedder,
        log=resolved_log,
        result=result,
    )


def _expect_state_error(
    session: Any,
    world: SimpleNamespace,
) -> VectorWriteStateError:
    """现状不合格：报 409，且索引与 embedding 一条都没碰。"""
    log: list[str] = []
    index = IndexStub(log=log)
    embedder = StubEmbedder(spec=embedding_spec(), log=log)

    with pytest.raises(VectorWriteStateError) as caught:
        _call(session, index, embedder, _target_for(world))

    assert index.calls == []
    assert embedder.calls == []
    return caught.value


def _status_and_indexed_at(session: Any, version_id: int) -> tuple[str | None, datetime | None]:
    """逐列读回结算结果：`status` 是 Enum 列，整实体加载会在行加载期抛裸 LookupError。"""
    row = session.execute(
        select(cast(DocumentVersion.status, String()), DocumentVersion.indexed_at).where(
            DocumentVersion.id == version_id
        )
    ).first()
    return None if row is None else (row[0], row[1])


def _active_flags(session: Any, version_id: int) -> list[tuple[int, bool]]:
    return list(
        session.execute(
            select(Chunk.ordinal, Chunk.is_active)
            .where(Chunk.version_id == version_id)
            .order_by(Chunk.ordinal.asc())
        )
    )


def _acl_version(session: Any, world: SimpleNamespace) -> int:
    """现算当前物化集的版本：编排与用例读同一份 `document_acl`，不写第二个口径。"""
    return read_acl_index_state(
        session, tenant_id=world.tenant.id, document_id=world.document.id
    ).acl_version


def _index_row_of(
    world: SimpleNamespace,
    chunk: Any,
    *,
    acl_version: int,
    principals: list[str] | None = None,
    model: str = MODEL,
    is_active: bool = True,
) -> dict[str, Any]:
    """替身在编排读它之前该长成的样子（与 `full_rows()` 写出的形状一致）。"""
    return {
        "chunk_id": chunk.id,
        "tenant_id": chunk.tenant_id,
        "kb_id": world.kb.id,
        "document_id": chunk.document_id,
        "version_id": chunk.version_id,
        "ordinal": chunk.ordinal,
        "text": chunk.text,
        "dense": [0.0] * DIM,
        "principals": ["user:7"] if principals is None else principals,
        "is_active": is_active,
        "embedding_model": model,
        "text_sha256": chunk.text_sha256,
        "acl_version": acl_version,
    }


def _foreign_row(
    world: SimpleNamespace, chunk_id: int, *, version_id: int | None = None
) -> dict[str, Any]:
    """索引里多出来的一行：`delete_chunk_ids` 眼里的 stale。"""
    return {
        "chunk_id": chunk_id,
        "tenant_id": world.tenant.id,
        "kb_id": world.kb.id,
        "document_id": world.document.id,
        "version_id": world.version.id if version_id is None else version_id,
        "ordinal": 99,
        "text": "上一轮留下的行",
        "dense": [0.0] * DIM,
        "principals": ["user:7"],
        "is_active": True,
        "embedding_model": MODEL,
        "text_sha256": "c" * 64,
        "acl_version": 0,
    }


# ---------------------------------------------------------------------------
# 一、target 自己的形状
# ---------------------------------------------------------------------------


def test_the_target_rejects_a_non_positive_coordinate() -> None:
    with pytest.raises(ValueError, match="document_id"):
        _target(document_id=0)


def test_the_target_refuses_a_blank_collection_name() -> None:
    with pytest.raises(ValueError, match="collection"):
        _target(collection="   ")


def test_the_target_refuses_a_collection_name_that_is_not_a_string() -> None:
    """`None` 走不到「strip 后为空」那一条：它会先在 `.strip()` 上变成 AttributeError。

    那是一句指向测试代码的堆栈，不是「哪个字段配错了」——而调用点大概率是把 Settings
    里某个空字段直接塞了进来，报错必须点名 collection。
    """
    with pytest.raises(ValueError, match="collection"):
        _target(collection=None)


def test_the_target_refuses_a_dimension_that_cannot_build_a_collection() -> None:
    with pytest.raises(ValueError, match="embedding_dim"):
        _target(embedding_dim=0)


def test_the_target_refuses_a_bool_disguised_as_a_dimension() -> None:
    """`bool` 是 `int` 的子类，`embedding_dim=True` 过不了 `<= 0` 这一关。

    不单独挡就会建出一个 1 维集合：建得成、写得进、检索不报错，只是毫无区分度——
    这类「形状合法但语义为空」的输入只能在这里拒。
    """
    with pytest.raises(ValueError, match="embedding_dim"):
        _target(embedding_dim=True)


def test_the_target_refuses_an_embedding_model_longer_than_the_column() -> None:
    """超列宽不报错，只是此后等值比较永远对不上——换模型的痕迹就这么没了。"""
    with pytest.raises(ValueError, match=f"列宽 {EMBEDDING_MODEL_MAX_LENGTH}"):
        _target(embedding_model="m" * (EMBEDDING_MODEL_MAX_LENGTH + 1))


def test_the_two_declared_model_name_widths_are_the_same_number() -> None:
    """`target.py` 与 `vectorstore/schema.py` 各声明一次宽度，这里钉住它们不许分叉。

    分叉的形态不是报错而是**晚爆**：这里按宽的那个放行，`prepared_row` 在第 3 批按窄的
    那个拒——半版已经烧完了 embedding，而 MySQL 一条没动。两侧数字今天都是 128，
    这句话的证据只有这一条用例。
    """
    assert EMBEDDING_MODEL_MAX_LENGTH == vs.MODEL_NAME_MAX_LENGTH


def test_the_target_strips_the_model_name_like_the_chunk_target_does() -> None:
    """`" text-embedding-v3 "` 与 `"text-embedding-v3"` 是两个语义空间的名字。"""
    assert _target(embedding_model=f" {MODEL} ").embedding_model == MODEL


# ---------------------------------------------------------------------------
# 二、与 embedder 对账，先于任何 IO
# ---------------------------------------------------------------------------


def test_an_embedder_that_disagrees_on_the_model_never_touches_the_index(
    db_session: Any,
) -> None:
    world = plant_vectorizable(db_session)
    log: list[str] = []
    index = IndexStub(log=log)
    embedder = StubEmbedder(spec=embedding_spec(), log=log)

    with pytest.raises(Exception, match="模型") as caught:
        _call(db_session, index, embedder, _target_for(world, embedding_model="another-v1"))

    assert type(caught.value).__name__ == "ValidationError"
    assert index.calls == []
    assert embedder.calls == []


def test_an_embedder_that_disagrees_on_the_dimension_never_touches_the_index(
    db_session: Any,
) -> None:
    """维度不符不是「少一维」：索引会拒写，而拒写发生在第 3 批而不是开工前。"""
    world = plant_vectorizable(db_session)
    log: list[str] = []
    index = IndexStub(log=log)
    embedder = StubEmbedder(spec=embedding_spec(), log=log)

    with pytest.raises(Exception, match="维度"):
        _call(db_session, index, embedder, _target_for(world, embedding_dim=DIM + 1))

    assert index.calls == []
    assert embedder.calls == []


def test_an_aware_clock_is_refused_before_touching_anything(db_session: Any) -> None:
    world = plant_vectorizable(db_session)
    log: list[str] = []
    index = IndexStub(log=log)
    embedder = StubEmbedder(spec=embedding_spec(), log=log)

    with pytest.raises(ValueError, match="naive UTC"):
        _call(db_session, index, embedder, _target_for(world), now=_NOW.replace(tzinfo=UTC))

    assert index.calls == []


# ---------------------------------------------------------------------------
# 三、MySQL 现状不合格：报 409 且不碰索引
# ---------------------------------------------------------------------------


def test_a_version_the_tenant_does_not_have_is_refused_without_touching_the_index(
    db_session: Any,
) -> None:
    world = plant_vectorizable(db_session)
    world.version.tenant_id = f.make_tenant(db_session, slug="other").id
    db_session.flush()

    assert "版本" in _expect_state_error(db_session, world).message


def test_a_version_under_another_document_is_refused(db_session: Any) -> None:
    """坐标是调用方声明的，声明错了不许照声明写：那会把块挂进别人的文档。"""
    world = plant_vectorizable(db_session)
    sibling = f.make_document(db_session, world.tenant, world.kb, title="另一篇")
    world.version.document_id = sibling.id
    db_session.flush()

    assert "文档" in _expect_state_error(db_session, world).message


def test_a_soft_deleted_document_is_not_indexed(db_session: Any) -> None:
    world = plant_vectorizable(db_session)
    world.document.deleted_at = _NOW - timedelta(minutes=1)
    db_session.flush()

    assert "删除" in _expect_state_error(db_session, world).message


def test_a_version_with_no_chunk_rows_is_refused(db_session: Any) -> None:
    world = plant_vectorizable(db_session)
    db_session.execute(delete(Chunk).where(Chunk.version_id == world.version.id))
    world.version.chunk_count = 0
    db_session.flush()

    assert "分块" in _expect_state_error(db_session, world).message


def test_a_chunk_count_disagreeing_with_the_rows_is_refused(db_session: Any) -> None:
    """放行半版比不放行糟得多：`version.chunk_count` 是引用与就绪判定的共同依据。"""
    world = plant_vectorizable(db_session)
    world.version.chunk_count = len(world.chunks) + 1
    db_session.flush()

    error = _expect_state_error(db_session, world)

    assert "chunk_count" in error.message
    assert error.detail["chunk_count"] == 3
    assert error.detail["rows"] == 2


def test_non_dense_ordinals_are_refused(db_session: Any) -> None:
    world = plant_vectorizable(db_session)
    world.chunks[1].ordinal = 7
    db_session.flush()

    assert "ordinal" in _expect_state_error(db_session, world).message


def test_an_unmaterialized_acl_is_refused_without_touching_the_index(db_session: Any) -> None:
    """缺口要报得出来：全仓今天没有生产者写 `document_acl`，这是 EMBED 最先撞上的 409。"""
    world = plant_vectorizable(db_session)
    db_session.execute(delete(DocumentAcl).where(DocumentAcl.document_id == world.document.id))
    db_session.flush()
    log: list[str] = []
    index = IndexStub(log=log)
    embedder = StubEmbedder(spec=embedding_spec(), log=log)

    with pytest.raises(Exception, match="物化"):
        _call(db_session, index, embedder, _target_for(world))

    assert index.calls == []
    assert embedder.calls == []


# ---------------------------------------------------------------------------
# 四、正文超索引列宽：在烧 embedding 之前整版拒收
# ---------------------------------------------------------------------------


def test_a_block_over_the_index_text_cap_is_refused_before_any_embedding(
    db_session: Any,
) -> None:
    world = plant_vectorizable(db_session, texts=("短句。", "x" * (vs.TEXT_MAX_LENGTH + 1)))
    log: list[str] = []
    index = IndexStub(log=log)
    embedder = StubEmbedder(spec=embedding_spec(), log=log)

    with pytest.raises(ChunkNotIndexableError) as caught:
        _call(db_session, index, embedder, _target_for(world))

    assert embedder.calls == []
    assert index.calls == []
    assert caught.value.detail["ordinal"] == 1
    assert str(vs.TEXT_MAX_LENGTH) in caught.value.message


def test_the_text_cap_is_measured_in_bytes_not_characters(db_session: Any) -> None:
    """字符数远小于上限也可能是超宽：一个汉字 3 字节，判错了要等写索引才炸。"""
    world = plant_vectorizable(db_session, texts=("字" * 5462,))
    log: list[str] = []
    index = IndexStub(log=log)
    embedder = StubEmbedder(spec=embedding_spec(), log=log)

    with pytest.raises(ChunkNotIndexableError):
        _call(db_session, index, embedder, _target_for(world))

    assert len(world.chunks[0].text) < vs.TEXT_MAX_LENGTH
    assert embedder.calls == []


def test_a_block_exactly_at_the_cap_still_goes_through(db_session: Any) -> None:
    """边界取「等于」放行：判成 `>=` 会让一份刚好顶格的文档永远入不了索引。"""
    world = plant_vectorizable(db_session, texts=("y" * vs.TEXT_MAX_LENGTH,))
    index = IndexStub(log=[])

    _call(db_session, index, StubEmbedder(spec=embedding_spec(), log=[]), _target_for(world))

    assert index.rows[world.chunks[0].id]["is_active"] is True


# ---------------------------------------------------------------------------
# 五、plan_vector_sync 是纯函数
# ---------------------------------------------------------------------------


def _source(ordinal: int, *, digest: str) -> ChunkSource:
    return ChunkSource(
        chunk_id=ordinal + 100,
        ordinal=ordinal,
        text=f"正文{ordinal}",
        text_sha256=digest,
    )


def _indexed(
    chunk_id: int,
    *,
    digest: str = "a" * 64,
    model: str = MODEL,
    acl_version: int = 5,
    is_active: bool = True,
) -> vc.IndexedRow:
    return vc.IndexedRow(
        chunk_id=chunk_id,
        text_sha256=digest,
        embedding_model=model,
        is_active=is_active,
        acl_version=acl_version,
    )


def test_the_plan_is_a_pure_function_of_what_it_is_given() -> None:
    sources = (_source(0, digest="a" * 64), _source(1, digest="b" * 64))
    indexed = (_indexed(100, digest="a" * 64),)

    first = plan_vector_sync(sources, indexed, embedding_model=MODEL, acl_version=5)
    second = plan_vector_sync(sources, indexed, embedding_model=MODEL, acl_version=5)

    assert first == second
    assert first.reused_ordinals == (0,)
    assert first.to_embed_ordinals == (1,)


def test_the_plan_re_embeds_a_row_indexed_by_another_model() -> None:
    """重点 3：换模型时只有索引那一侧的 `embedding_model` 说真话。"""
    sources = (_source(0, digest="a" * 64),)
    indexed = (_indexed(100, digest="a" * 64, model="older-v2"),)

    plan = plan_vector_sync(sources, indexed, embedding_model=MODEL, acl_version=5)

    assert plan.to_embed_ordinals == (0,)
    assert plan.reused_ordinals == ()


def test_the_plan_re_embeds_a_row_whose_text_changed() -> None:
    sources = (_source(0, digest="b" * 64),)
    indexed = (_indexed(100, digest="a" * 64),)

    plan = plan_vector_sync(sources, indexed, embedding_model=MODEL, acl_version=5)

    assert plan.to_embed_ordinals == (0,)


def test_the_plan_does_not_re_embed_a_row_that_was_never_activated() -> None:
    """上一轮放行到一半崩了：摘要与模型都对，只有 `is_active` 停在 False。

    可见性是翻列结算的事，重嵌救不了它——判反了就等于每次中断都重烧整版向量。
    """
    sources = (_source(0, digest="a" * 64),)
    indexed = (_indexed(100, digest="a" * 64, is_active=False),)

    plan = plan_vector_sync(sources, indexed, embedding_model=MODEL, acl_version=5)

    assert plan.to_embed_ordinals == ()
    assert plan.reused_ordinals == (0,)


def test_the_plan_lists_index_rows_mysql_no_longer_has_as_stale() -> None:
    """101 是「正文变了」而不是「MySQL 不再持有」——两种处置不同，不许混成一个集合。"""
    sources = (_source(0, digest="a" * 64), _source(1, digest="b" * 64))
    indexed = (_indexed(100, digest="a" * 64), _indexed(101, digest="a" * 64), _indexed(99))

    plan = plan_vector_sync(sources, indexed, embedding_model=MODEL, acl_version=5)

    assert plan.stale_chunk_ids == (99,)
    assert plan.to_embed_ordinals == (1,)
    assert plan.reused_ordinals == (0,)


def test_the_plan_marks_only_reused_rows_with_a_stale_acl_version() -> None:
    """to_embed 那几行整行重写，主体集本来就带上了；只有复用行需要单独翻。"""
    sources = (_source(0, digest="a" * 64), _source(1, digest="b" * 64))
    indexed = (
        _indexed(100, digest="a" * 64, acl_version=4),
        _indexed(101, digest="a" * 64, acl_version=4),
    )

    plan = plan_vector_sync(sources, indexed, embedding_model=MODEL, acl_version=5)

    assert plan.acl_refresh_ordinals == (0,)


def test_the_plan_leaves_acl_untouched_when_the_version_matches() -> None:
    sources = (_source(0, digest="a" * 64),)
    indexed = (_indexed(100, digest="a" * 64),)

    plan = plan_vector_sync(sources, indexed, embedding_model=MODEL, acl_version=5)

    assert plan.acl_refresh_ordinals == ()


# ---------------------------------------------------------------------------
# 六、写索引的顺序
# ---------------------------------------------------------------------------


def test_the_collection_is_ensured_at_the_target_dimension(db_session: Any) -> None:
    run = _run(db_session)

    created = [kwargs for label, kwargs in run.index.calls if label == "create_collection"]

    assert len(created) == 1
    assert dim_of_schema(created[0]["schema"]) == DIM


def test_every_written_row_carries_exactly_the_declared_columns(db_session: Any) -> None:
    """重点 9：`section_path` / `heading` / 页码 / `kind` / `sparse` 都不是索引列。

    照 MySQL 的列清单写字面量会被 `prepared_row` 判成未声明字段，钉的是索引 schema。
    后半条断言让「MySQL 有而索引没有」这几列真的在清单里——否则前一条会因两侧同时
    缺失而假绿。
    """
    run = _run(db_session)
    declared = set(vs.required_write_fields())

    assert run.index.full_rows()
    for row in run.index.full_rows():
        assert set(row) == declared
    columns = {column.name for column in Chunk.__table__.columns}
    assert {"section_path", "heading", "page_start", "page_end"} <= columns - declared


def test_the_written_row_takes_its_identity_from_mysql_not_from_the_declaration(
    db_session: Any,
) -> None:
    """`kb_id` 是库内事实：chunk 表没有这一列，只能从 document 行读。"""
    run = _run(db_session)
    row = {item["chunk_id"]: item for item in run.index.full_rows()}[run.world.chunks[0].id]

    assert row["kb_id"] == run.world.kb.id
    assert row["tenant_id"] == run.world.tenant.id
    assert row["version_id"] == run.world.version.id
    assert row["document_id"] == run.world.document.id
    assert row["ordinal"] == 0
    assert row["embedding_model"] == MODEL
    assert row["text_sha256"] == run.world.chunks[0].text_sha256
    assert row["is_active"] is False
    assert row["principals"] == ["user:7"]


def test_each_batch_is_indexed_before_the_next_one_is_embedded(db_session: Any) -> None:
    """重点 5：交错，不是「先算完整版再写」。

    只数调用次数证不了这件事——同样两个 embed 两个 upsert，「先算完再写」也照样通过。
    """
    world = plant_vectorizable(db_session, texts=("aa", "bbbb", "cccccc", "dddddddd"))
    run = _run(db_session, world=world)

    steps = [token for token in run.log if token.startswith(("embed:", "upsert_full"))]

    assert steps == ["embed:2", "upsert_full", "embed:2", "upsert_full"]


def test_each_vector_belongs_to_the_row_it_was_computed_from(db_session: Any) -> None:
    """错位比失败更坏：A 块的向量进了 B 块，检索照样出结果且看着合理。"""
    world = plant_vectorizable(db_session, texts=("aa", "bbbb", "cccccc"))
    run = _run(db_session, world=world)

    assert run.index.full_rows()
    for row in run.index.full_rows():
        assert row["dense"][0] == len(row["text"])


def test_the_reused_rows_are_not_embedded_again(db_session: Any) -> None:
    world = plant_vectorizable(db_session, texts=("aa", "bbbb"))
    log: list[str] = []
    index = IndexStub(log=log)
    index.rows[world.chunks[0].id] = _index_row_of(
        world, world.chunks[0], acl_version=_acl_version(db_session, world)
    )

    run = _run(db_session, world=world, index=index, log=log)

    assert [text for call in run.embedder.calls for text in call] == ["bbbb"]
    assert run.result.reused_ordinals == (0,)
    assert run.result.embedded_ordinals == (1,)


def test_stale_index_rows_are_deleted_before_the_version_is_activated(db_session: Any) -> None:
    """重点 6：翻列是**最后**一次索引写。反序会让一次失败的删除留下可见的孤儿行。"""
    world = plant_vectorizable(db_session)
    log: list[str] = []
    index = IndexStub(log=log)
    index.rows[999_999] = _foreign_row(world, 999_999)

    run = _run(db_session, world=world, index=index, log=log)

    assert run.log[-3:] == ["delete", "query", "upsert_partial"]
    assert 999_999 not in index.rows
    assert run.result.deleted_chunk_ids == (999_999,)


def test_index_rows_of_another_version_are_left_alone(db_session: Any) -> None:
    """旧版本行是回滚依据。混进 stale 就是丢数据，不是清理。"""
    world = plant_vectorizable(db_session)
    log: list[str] = []
    index = IndexStub(log=log)
    index.rows[777_777] = _foreign_row(world, 777_777, version_id=world.version.id + 1)

    run = _run(db_session, world=world, index=index, log=log)

    assert index.rows[777_777]["is_active"] is True
    assert run.result.deleted_chunk_ids == ()


def test_a_reused_row_behind_on_acl_version_gets_both_columns_rewritten(db_session: Any) -> None:
    """只翻 principals 不翻 acl_version，下一轮又读成「权限还是旧的」，白重写一整轮。"""
    world = plant_vectorizable(db_session, texts=("aa",))
    chunk = world.chunks[0]
    log: list[str] = []
    index = IndexStub(log=log)
    index.rows[chunk.id] = _index_row_of(world, chunk, acl_version=0, principals=["department:9"])

    run = _run(db_session, world=world, index=index, log=log)

    rewritten = [row for row in run.index.partial_upserts() if vs.PRINCIPALS_FIELD in row]
    assert len(rewritten) == 1
    assert set(rewritten[0]) == {vs.CHUNK_PK_FIELD, vs.PRINCIPALS_FIELD, "acl_version"}
    assert rewritten[0]["acl_version"] == run.result.acl_version
    assert index.rows[chunk.id]["acl_version"] == run.result.acl_version
    assert index.rows[chunk.id]["principals"] == ["user:7"]
    assert index.rows[chunk.id]["dense"] == [0.0] * DIM
    assert run.result.acl_refreshed_ordinals == (0,)


def test_a_reused_row_with_current_acl_version_is_not_rewritten(db_session: Any) -> None:
    """内容指纹在这里兑现它的用途：主体集没变就一次重写都不发。"""
    world = plant_vectorizable(db_session, texts=("aa",))
    chunk = world.chunks[0]
    log: list[str] = []
    index = IndexStub(log=log)
    index.rows[chunk.id] = _index_row_of(world, chunk, acl_version=_acl_version(db_session, world))

    run = _run(db_session, world=world, index=index, log=log)

    assert [row for row in run.index.partial_upserts() if vs.PRINCIPALS_FIELD in row] == []
    assert run.result.acl_refreshed_ordinals == ()
    assert run.embedder.calls == []


def test_the_visibility_flip_is_the_last_index_write_and_covers_the_whole_version(
    db_session: Any,
) -> None:
    world = plant_vectorizable(db_session, texts=("aa", "bbbb", "cccccc"))
    run = _run(db_session, world=world)

    label, kwargs = run.index.calls[-1]

    assert label == "upsert_partial"
    assert kwargs["partial_update"] is True
    assert {row["chunk_id"] for row in kwargs["data"]} == {chunk.id for chunk in world.chunks}
    assert all(vs.DENSE_FIELD not in row for row in kwargs["data"])
    assert run.index.visible_ids() == sorted(chunk.id for chunk in world.chunks)


# ---------------------------------------------------------------------------
# 七、中断路径
# ---------------------------------------------------------------------------


def test_a_failure_in_the_second_batch_leaves_nothing_visible(db_session: Any) -> None:
    """重点 7：第 2 批炸掉时，索引里没有可见的本版行，MySQL 三条结算列一条没变。

    不 rollback 就能断——本层只 flush，未提交的内容在同一 Session 里可见而不会进库；
    真去 rollback 会连测试自己种的数据一起抹掉，那三条断言会退化成「什么都没发生」。
    """
    world = plant_vectorizable(db_session, texts=("aa", "bbbb", "cccccc", "dddddddd"))
    log: list[str] = []
    index = IndexStub(log=log)
    embedder = StubEmbedder(spec=embedding_spec(), log=log, fail_on_call=1)

    with pytest.raises(ModelCallError):
        _call(db_session, index, embedder, _target_for(world))

    assert index.visible_ids() == []
    assert "upsert_partial" not in log
    assert _active_flags(db_session, world.version.id) == [
        (0, False),
        (1, False),
        (2, False),
        (3, False),
    ]
    assert _status_and_indexed_at(db_session, world.version.id) == ("pending", None)


def test_the_first_batch_of_a_failed_run_is_already_in_the_index_but_invisible(
    db_session: Any,
) -> None:
    """半版留痕是有意的：重跑时那两行判成 reused，不必再烧一次钱。"""
    world = plant_vectorizable(db_session, texts=("aa", "bbbb", "cccccc", "dddddddd"))
    index = IndexStub(log=[])

    with pytest.raises(ModelCallError):
        _call(
            db_session,
            index,
            StubEmbedder(spec=embedding_spec(), log=[], fail_on_call=1),
            _target_for(world),
        )

    assert sorted(index.rows) == [chunk.id for chunk in world.chunks[:2]]
    assert all(row["is_active"] is False for row in index.rows.values())


def test_the_rerun_of_a_failed_batch_reuses_what_the_index_already_has(
    db_session: Any,
) -> None:
    world = plant_vectorizable(db_session, texts=("aa", "bbbb", "cccccc", "dddddddd"))
    index = IndexStub(log=[])
    with pytest.raises(ModelCallError):
        _call(
            db_session,
            index,
            StubEmbedder(spec=embedding_spec(), log=[], fail_on_call=1),
            _target_for(world),
        )

    rerun = _run(
        db_session,
        world=world,
        index=index,
        embedder=StubEmbedder(spec=embedding_spec(), log=[]),
    )

    assert rerun.result.embedded_ordinals == (2, 3)
    assert rerun.result.reused_ordinals == (0, 1)
    assert rerun.index.visible_ids() == sorted(chunk.id for chunk in world.chunks)


# ---------------------------------------------------------------------------
# 八、MySQL 侧结算
# ---------------------------------------------------------------------------


def test_the_version_is_marked_ready_with_the_injected_clock(db_session: Any) -> None:
    run = _run(db_session)

    assert _status_and_indexed_at(db_session, run.world.version.id) == ("ready", _NOW)


def test_the_chunk_rows_are_flipped_active(db_session: Any) -> None:
    run = _run(db_session)

    assert _active_flags(db_session, run.world.version.id) == [(0, True), (1, True)]


def test_the_settlement_leaves_version_activation_alone(db_session: Any) -> None:
    """「向量算完了」不是「这一版对外生效」——版本切换是发布语义。"""
    world = plant_vectorizable(db_session)
    world.version.is_active = False
    db_session.flush()

    _run(db_session, world=world)

    assert db_session.get(DocumentVersion, world.version.id).is_active is False


def test_the_settlement_does_not_rewrite_the_model_column_of_chunks(db_session: Any) -> None:
    """`chunk.embedding_model` 说的是「该用哪个模型」，顺手改写它等于抹掉换模型的痕迹。

    先把它种成一个别的值再跑：若留着工厂默认值（与 target 同名），这条断言没有前提。
    """
    world = plant_vectorizable(db_session)
    world.chunks[0].embedding_model = "older-v1"
    db_session.flush()

    _run(db_session, world=world)

    assert db_session.get(Chunk, world.chunks[0].id).embedding_model == "older-v1"


def test_a_settlement_that_changed_no_rows_still_counts_as_ready(
    db_session: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """判定只能来自回读，不能来自 rowcount。

    本 docstring 原先写的归因是「pymysql 的 rowcount 是**改变行数**，SQLite 的是**匹配行数**，
    照 rowcount 裁决的实现在本机全绿、上线第一次重放就报结算没落上」——**2026-12-16 步 C'
    改口**：裸 `pymysql` 报改变数是对的，但生产通路经 SQLAlchemy，而它的 MySQL dialect
    连接期硬 OR 进 `CLIENT.FOUND_ROWS`，两侧报的都是匹配数，所以那一次重放在本仓通路上
    报 1 而不是 0。用例本身不受影响、也不改判据：它把 rowcount 一律压成 0，
    证的是**代码压根不读那个数**——无论它报的是哪一种口径，判定都得来自回读。
    这里压的是两条 bulk UPDATE。
    """
    world = plant_vectorizable(db_session)
    real_execute = db_session.execute
    forced: list[str] = []

    def _zero_rowcount(statement: Any, *args: Any, **kwargs: Any) -> Any:
        result = real_execute(statement, *args, **kwargs)
        table = statement.table.name if isinstance(statement, Update) else None
        if table in {"chunk", "document_version"} and getattr(result, "rowcount", 0):
            forced.append(str(table))
            result.rowcount = 0
        return result

    monkeypatch.setattr(db_session, "execute", _zero_rowcount)

    run = _run(db_session, world=world)

    assert run.result.activated == 2
    assert _status_and_indexed_at(db_session, world.version.id) == ("ready", _NOW)
    assert set(forced) == {"chunk", "document_version"}


def test_a_settlement_that_landed_on_nothing_at_all_is_refused(
    db_session: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """回读不是装饰：version 行读不回来时不许把「READY」当成已成立。"""
    world = plant_vectorizable(db_session)
    real_execute = db_session.execute

    def _swallow_version_statements(statement: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(statement, Update) and statement.table.name == "document_version":
            return real_execute(select(DocumentVersion.id).where(DocumentVersion.id == -1))
        return real_execute(statement, *args, **kwargs)

    monkeypatch.setattr(db_session, "execute", _swallow_version_statements)

    with pytest.raises(VectorWriteStateError, match="就绪"):
        _call(
            db_session,
            IndexStub(log=[]),
            StubEmbedder(spec=embedding_spec(), log=[]),
            _target_for(world),
        )


def test_a_settlement_that_flipped_no_chunk_rows_is_refused(
    db_session: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """chunk.is_active 一条没翻：MySQL 说没就绪，即便 version 行本身能读回。

    与上面「就绪」那条分开：那证的是 version 读不回，本条证的是翻列谓词落空。
    两条走的是结算里两个独立分支，合成一条就有一侧永远红不了。
    """
    world = plant_vectorizable(db_session)
    real_execute = db_session.execute

    def _swallow_chunk_updates(statement: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(statement, Update) and statement.table.name == "chunk":
            return real_execute(select(Chunk.id).where(Chunk.id == -1))
        return real_execute(statement, *args, **kwargs)

    monkeypatch.setattr(db_session, "execute", _swallow_chunk_updates)

    with pytest.raises(VectorWriteStateError, match="可见性"):
        _call(
            db_session,
            IndexStub(log=[]),
            StubEmbedder(spec=embedding_spec(), log=[]),
            _target_for(world),
        )


def test_a_replay_of_a_finished_run_embeds_nothing(db_session: Any) -> None:
    """整版重放：全部 reused，仍然把可见性与 READY 结算一遍（幂等）。

    `now` 必须自己往前给——重放的依据是「索引里的现状」，与上一轮的时刻无关，而结算写的
    是本轮注入的时钟。别去读 `version.indexed_at` 推算：`synchronize_session=False` 的
    bulk UPDATE 不回填 ORM 对象，那个属性在测试里永远是 None。
    """
    world = plant_vectorizable(db_session)
    first = _run(db_session, world=world)
    assert first.result.embedded_ordinals == (0, 1)

    later = _NOW + timedelta(minutes=1)
    second = _run(
        db_session,
        world=world,
        index=first.index,
        embedder=StubEmbedder(spec=embedding_spec(), log=[]),
        now=later,
    )

    assert second.embedder.calls == []
    assert second.result.embedded_ordinals == ()
    assert second.result.reused_ordinals == (0, 1)
    assert second.index.visible_ids() == sorted(chunk.id for chunk in world.chunks)
    assert _status_and_indexed_at(db_session, world.version.id) == ("ready", later)


def test_the_orchestrator_flushes_but_never_commits(
    db_session: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _no_commit() -> None:
        raise AssertionError("本层不许提交，事务边界属于调用方")

    monkeypatch.setattr(db_session, "commit", _no_commit)

    _run(db_session)


# ---------------------------------------------------------------------------
# 九、返回值就是账目
# ---------------------------------------------------------------------------


def test_the_result_counts_match_the_index_after_the_run(db_session: Any) -> None:
    world = plant_vectorizable(db_session, texts=("aa", "bbbb", "cccccc"))
    log: list[str] = []
    index = IndexStub(log=log)
    index.rows[555] = _foreign_row(world, 555)

    result = _run(db_session, world=world, index=index, log=log).result

    assert result.version_id == world.version.id
    assert result.embedded_ordinals == (0, 1, 2)
    assert result.reused_ordinals == ()
    assert result.acl_refreshed_ordinals == ()
    assert result.deleted_chunk_ids == (555,)
    assert result.upserted == 3
    assert result.activated == 3
    assert result.chunk_count == 3
    assert _active_flags(db_session, world.version.id) == [(0, True), (1, True), (2, True)]


def test_the_result_counts_the_rows_the_version_has_not_the_rows_it_touched(
    db_session: Any,
) -> None:
    """混合轮：一块复用、一块新算，`chunk_count` 仍是 2。

    这个字段唯一的去处是 `workers/hop_embed.py` 拿它对账「排队那一刻快照里有几块」——
    重切之后两者不等是**常态**，所以要一个「库里现在有几块」的真数，而不是「本轮动过几块」。
    它今天恰好等于 `len(embedded) + len(reused)`，但那是 `plan_vector_sync` 的划分推出来的
    巧合；等式写在这里是留痕，写进实现就会让下游继续各自反推。
    """
    world = plant_vectorizable(db_session, texts=("aa", "bbbb"))
    kept = world.chunks[0]
    index = IndexStub()
    index.rows[kept.id] = _index_row_of(world, kept, acl_version=_acl_version(db_session, world))

    run = _run(db_session, world=world, index=index)

    assert run.result.chunk_count == 2
    assert run.result.embedded_ordinals == (1,)
    assert run.result.reused_ordinals == (0,)
    assert run.result.upserted == 1
    assert run.result.chunk_count == len(run.result.embedded_ordinals) + len(
        run.result.reused_ordinals
    )


# ---------------------------------------------------------------------------
# 十、放行前重读主体集（vectorize 口径 9）
# ---------------------------------------------------------------------------


def _mid_run(action: Callable[[], None]) -> Callable[[Any], None]:
    """把「烧向量的那几秒里有人改完了授权」塞进编排。

    注入点选 `on_report`：它在**第一批 embedding 算成之后**回调，正落在「首读主体集」与
    「放行前的重读」之间，也就是这条口径要说的那段时间。只触发一次是有意的——批大小是 2，
    两批的现场里回调两次会让「改成 B」变成「加两次东西」，断言的对象就含混了。

    走真 Session 而不是 monkeypatch `read_acl_index_state`：重读**本身**是 `index_state` 的契约，
    这里要证的是编排有没有去读、读到之后怎么办。把被测的读换掉，两条都证不了。
    """
    fired: list[bool] = []

    def _hook(_report: Any) -> None:
        if not fired:
            fired.append(True)
            action()

    return _hook


def _grant_mid_run(session: Any, world: SimpleNamespace, ref: str) -> None:
    """追加一条主体，等价于一次跑完的 ACL_RECOMPUTE（加授权方向）。"""
    session.add(
        DocumentAcl(
            tenant_id=world.tenant.id,
            document_id=world.document.id,
            principal_type=PrincipalType.DEPARTMENT.value,
            principal_ref=ref,
            source=AclSource.LEVEL.value,
        )
    )
    session.flush()


def _revoke_mid_run(session: Any, world: SimpleNamespace) -> None:
    """清空该文档的物化集，等价于「部门撤销 + 作者也没了」那一档（清空方向）。"""
    session.execute(
        delete(DocumentAcl).where(
            DocumentAcl.tenant_id == world.tenant.id,
            DocumentAcl.document_id == world.document.id,
        )
    )
    session.flush()


def _index_writes(index: IndexStub) -> list[str]:
    """索引侧每次**写**按发生顺序压成标签：`full` / `principals` / `visible` / `delete`。

    后两类在替身上是同一个 `upsert_partial`，只能按提交的行分——而「主体集校正排在放行之前」
    这条顺序要的正是这个区分。第六节那条 `log[-3:] == [...]` 能分辨，是因为那一支只有一类
    partial；本轮两支并发交叠后，光看标签就看不出谁先谁后。
    """
    order: list[str] = []
    for label, kwargs in index.calls:
        if label == "upsert_full":
            order.append("full")
        elif label == "delete":
            order.append("delete")
        elif label == "upsert_partial":
            rows = kwargs["data"]
            order.append("principals" if rows and vs.PRINCIPALS_FIELD in rows[0] else "visible")
    return order


def test_the_reread_is_the_only_locked_read_of_the_acl_table(db_session: Any) -> None:
    """重读带的那把锁真进了 SQL。

    SQLite 在编译期把 `FOR UPDATE` 整段丢掉（`test_workers_claim.py` 钉的就是这件事），所以
    不能靠 `before_cursor_execute` 看语句流——只能把**编排实际发出去的那条语句**抓住，再按
    MySQL 方言编译一次。自己在本用例里重拼一句 select 也会过，那是测方言不是测编排：
    `for_update=True` 被删掉时它照绿，而生产里这条守卫会变成一个永不触发的死分支。
    """
    world = plant_vectorizable(db_session)
    captured: list[str] = []

    def _capture(state: Any) -> None:
        statement = state.statement
        if statement is None:
            return
        rendered = str(statement.compile(dialect=mysql.dialect()))
        if "document_acl" in rendered:
            captured.append(rendered)

    event.listen(db_session, "do_orm_execute", _capture)
    try:
        _run(db_session, world=world)
    finally:
        event.remove(db_session, "do_orm_execute", _capture)

    assert len(captured) == 2, "首读 + 放行前的重读，不该有第三次读这张表"
    first, reread = captured
    assert "FOR UPDATE" not in first, "作业开始那次读不该加锁：它是常规读"
    assert "FOR UPDATE" in reread, "少了那把锁，MySQL 的快照隔离会让重读回到作业开始时那份集合"
    assert "ORDER BY document_acl.id" in reread, "加锁顺序不固定，两个并发作业会在 InnoDB 上死锁"


def test_a_set_that_changed_mid_run_lands_instead_of_the_one_the_job_started_with(
    db_session: Any,
) -> None:
    """不重读的形状：整行 upsert 用旧集覆盖新集，且**指纹自洽**，于是再没人会重写这一行。

    撤销就此滞留——比漏刷更糟的是它看起来已经同步过了。
    """
    world = plant_vectorizable(db_session, texts=("aa", "bbbb"))
    run = _run(
        db_session, world=world, on_report=_mid_run(lambda: _grant_mid_run(db_session, world, "9"))
    )
    landed = _acl_version(db_session, world)

    assert run.result.acl_reread_changed is True
    assert run.result.acl_version == landed
    assert landed != acl_version_of(("user:7",)), "指纹没变就说明注入点选错了，这条会假绿"
    for chunk in world.chunks:
        row = run.index.rows[chunk.id]
        assert sorted(row[vs.PRINCIPALS_FIELD]) == ["department:9", "user:7"]
        assert row["acl_version"] == landed
    # 校正发生在翻可见性之前（口径 7 的最后一次索引写不能被挤到中间）
    assert _index_writes(run.index) == ["full", "principals", "visible"]
    assert run.index.visible_ids() == sorted(chunk.id for chunk in world.chunks)


def test_the_correction_covers_rows_the_plan_never_marked_for_a_refresh(
    db_session: Any,
) -> None:
    """变化那一支是**整版**重写，不是补 `plan.acl_refresh_ordinals`。

    现场刻意构造成「复用行的 `acl_version` 已经等于作业开始时读到的那个值」：`plan_vector_sync`
    因此一行都不标。只刷那批的实现会漏掉**全部**行——旧行停在 A、新算的那块也带着 A 进索引，
    而 MySQL 说的是 B。这正是「按旧版本算出来的子集」不能拿来当新版本的作用域的原因。
    """
    world = plant_vectorizable(db_session, texts=("aa", "bbbb"))
    kept = world.chunks[0]
    log: list[str] = []
    index = IndexStub(log=log)
    index.rows[kept.id] = _index_row_of(world, kept, acl_version=_acl_version(db_session, world))

    run = _run(
        db_session,
        world=world,
        index=index,
        log=log,
        on_report=_mid_run(lambda: _grant_mid_run(db_session, world, "9")),
    )
    landed = _acl_version(db_session, world)

    assert run.result.reused_ordinals == (0,)
    assert run.result.acl_refreshed_ordinals == (), "plan 一行都没标——被校正的不能来自它"
    assert run.result.acl_reread_changed is True
    rewritten = {
        int(str(row[vs.CHUNK_PK_FIELD]))
        for row in run.index.partial_upserts()
        if vs.PRINCIPALS_FIELD in row
    }
    assert rewritten == {chunk.id for chunk in world.chunks}
    assert index.rows[kept.id]["acl_version"] == landed
    assert index.rows[kept.id]["dense"] == [0.0] * DIM, "校正是 partial，不能把复用行的向量抹掉"


def test_an_unchanged_set_sends_no_correction_rewrite(db_session: Any) -> None:
    """没变就一次多余 RPC 都不发：重读是**校正**，不是每轮都重写整版。

    「无条件整版重写」也能让上面两条过，所以这条反向断言在位——它挡的是把口径 9 写成
    「放行前刷一遍」的实现，那一版每次 EMBED 都多烧一次全文档 partial upsert。
    """
    world = plant_vectorizable(db_session, texts=("aa", "bbbb"))
    run = _run(db_session, world=world)

    assert run.result.acl_reread_changed is False
    assert run.result.acl_version == _acl_version(db_session, world)
    assert _index_writes(run.index) == ["full", "visible"]


def test_a_big_reused_version_is_refreshed_in_batches(db_session: Any) -> None:
    """`_refresh_acl` 走的是共享切批，不是一次 RPC 发完整版。

    行数刻意取 `_ACL_REWRITE_MAX_ROWS + 1`：一批装不下，于是「分了几批」第一次成为可断言的事实。
    前面那些版本只有两三块，手工发一次的写法在它们上面永远不炸；而它的真代价要等一版被切成
    上万块才出场，那时会以「索引拒绝重写主体」出场，看不出是批太大。**这条不证服务端上限**——
    那个数本机没测过，这里钉的只是本层自己那份口径同源。
    """
    rows = _ACL_REWRITE_MAX_ROWS + 1
    world = plant_vectorizable(db_session, texts=tuple("aa" for _ in range(rows)))
    index = IndexStub()
    for chunk in world.chunks:
        index.rows[chunk.id] = _index_row_of(world, chunk, acl_version=0)

    run = _run(db_session, world=world, index=index)

    assert run.embedder.calls == [], "全部复用：这一轮不该再烧一分钱 embedding"
    assert run.result.acl_reread_changed is False
    split = [
        len(kwargs["data"])
        for label, kwargs in run.index.calls
        if label == "upsert_partial" and vs.PRINCIPALS_FIELD in kwargs["data"][0]
    ]
    assert split == [_ACL_REWRITE_MAX_ROWS, 1]
    assert _index_writes(run.index)[:2] == ["principals", "principals"]


def test_a_set_emptied_mid_run_refuses_before_anything_becomes_visible(
    db_session: Any,
) -> None:
    """重读发现集合已被清空 → 409 排在放行之前，整版不生效（fail-closed 自然成立）。

    留下的现场要写清：索引里有一批 `is_active=False` 的行，召不回，而 emptied 分支按**文档**
    摘行，下一次 ACL_RECOMPUTE 会把它们清掉。所以「409 不产生任何索引副作用」这句只对
    **首读那一族**成立，对这一支不成立——自愈但不等于无副作用。
    """
    world = plant_vectorizable(db_session, texts=("aa", "bbbb"))
    log: list[str] = []
    index = IndexStub(log=log)

    with pytest.raises(ConflictError, match="没有物化主体"):
        _call(
            db_session,
            index,
            StubEmbedder(spec=embedding_spec(), log=log),
            _target_for(world),
            on_report=_mid_run(lambda: _revoke_mid_run(db_session, world)),
        )

    assert _index_writes(index) == ["full"], "翻可见性一次都没发出去"
    assert index.visible_ids() == []
    assert all(row["is_active"] is False for row in index.rows.values())
    assert _active_flags(db_session, world.version.id) == [(0, False), (1, False)]
    assert _status_and_indexed_at(db_session, world.version.id)[1] is None
