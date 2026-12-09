"""把 `vectorize_version` 整个打到真 Milvus Lite 上。

`test_indexing_vectorize.py` 的替身索引只是照我们约定的 filter 形状存取自己写的行，
它因此**证不了**两件本设计赖以成立的事：

1. **「放行前召不回」是不是真语义。** 整个决策 6（分批入索引、最后一次性翻列）的价值在于
   检索看不见半成品。若 Lite 的过滤谓词其实不看 `is_active`，替身照样全绿。
2. **等值比较的两侧是不是同一批值。** 复用判定靠 `embedding_model` / `text_sha256` /
   `acl_version` 三列 round-trip。替身里写进去就是读回来的那个，真库才会做类型转换
   （`acl_version` 是 60 位整数，被 Lite 变成 float 或截断都不会报错，只会让每一轮都
   误判成「权限变了」，从而永久重写主体集）。

所以这里的断言全部走**检索侧**（`search` 稠密路 + BM25 路 + ACL 谓词），
而不是「替身的 `rows` 字典里那几个字段」。服务端与 Lite 的差别（一致性窗口、IDF 口径）
仍按 CLAUDE.md 记的未测清单，本文件不主张服务端结论。
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import String, cast, delete, select

import factories as f
from kb.core.config import Settings
from kb.db.models import Chunk, DocumentAcl, DocumentVersion
from kb.db.models.acl import AclSource
from kb.db.models.enums import PrincipalType
from kb.llm.call import ModelCallError
from kb.llm.embeddings import EmbeddingSpec
from kb.llm.policy import RetryPolicy
from kb.services.indexing import VectorWriteTarget, vectorize_version
from kb.vectorstore import client as vc
from kb.vectorstore import schema as vs
from kb.vectorstore.filters import ChunkVisibility, visibility_expression

if TYPE_CHECKING:
    from pymilvus import MilvusClient

pytest.importorskip("milvus_lite")
# 缺 jieba 时建集合直接报错（不是静默退化成 standard 分词），跳过比让全部用例一起红有信息量
pytest.importorskip("jieba", reason="Milvus Lite 的中文分词器需要 jieba")

COLLECTION = "kb_chunks"
DIM = 8
MODEL = "text-embedding-v3"
BATCH = 2
#: 沿第 0 轴的查询向量：假 embedding 出的每条向量都是这个方向的倍数，
#: COSINE 下两条分块得分相同，所以断言一律按 id 集合而不是顺序
_QUERY_VECTOR = [1.0] + [0.0] * (DIM - 1)
_TRIP = "差旅报销需提供发票原件与行程单"
_PURCHASE = "服务器采购流程需要总经理审批"
_CLOCK = datetime(2026, 12, 9, 4, 5, 6, tzinfo=UTC).replace(tzinfo=None)


class _FakeEmbedder:
    """按 `len(text)` 出向量的假 embedder，可在第 n 次调用时炸。

    第 0 维取正文长度：两条分块长度不同，一旦编排把 A 的向量配到 B 的行上，
    BM25 路与稠密路的召回就会指向不同的那条——错配在这里可见，而不是静默。
    """

    def __init__(self, *, fail_on_call: int | None = None) -> None:
        self.spec = EmbeddingSpec(model=MODEL, dim=DIM, batch_size=BATCH, timeout_seconds=30.0)
        self.calls: list[tuple[str, ...]] = []
        self._fail_on_call = fail_on_call

    def embed(self, texts: Any) -> tuple[tuple[float, ...], ...]:
        position = len(self.calls)
        self.calls.append(tuple(texts))
        if self._fail_on_call is not None and position == self._fail_on_call:
            raise RuntimeError("上游 503")
        return tuple(tuple([float(len(text))] + [0.0] * (DIM - 1)) for text in texts)


@pytest.fixture(scope="module")
def collection(tmp_path_factory: pytest.TempPathFactory) -> Iterator[MilvusClient]:
    root = tmp_path_factory.mktemp("vectorize_lite")
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None,
        milvus_uri="",
        milvus_lite_path=str(root / "data" / "lite.db"),
    )
    client = vc.open_client(settings)
    assert vc.ensure_collection(client, collection=COLLECTION, dim=DIM) is True
    try:
        yield client
    finally:
        client.close()


@pytest.fixture(autouse=True)
def empty_collection(collection: MilvusClient) -> None:
    collection.delete(collection_name=COLLECTION, filter="chunk_id >= 0")


def _plant(session: Any) -> Any:
    """一个可向量化的现状：三条分块、一条 `user:7` 的授权。

    三块配 `batch_size=2` 才切得出「两批」，中断用例要靠它。
    """
    tenant = f.make_tenant(session)
    kb = f.make_kb(session, tenant)
    document = f.make_document(session, tenant, kb)
    version = f.make_version(session, tenant, document, chunk_count=3)
    chunks = [
        f.make_chunk(
            session,
            tenant,
            version,
            ordinal=index,
            text=text,
            is_active=False,
        )
        for index, text in enumerate((_TRIP, _PURCHASE, "报销单据在财务室领取"))
    ]
    session.add(
        DocumentAcl(
            tenant_id=tenant.id,
            document_id=document.id,
            principal_type=PrincipalType.USER.value,
            principal_ref="7",
            source=AclSource.LEVEL.value,
        )
    )
    session.flush()
    return SimpleNamespace(tenant=tenant, kb=kb, document=document, version=version, chunks=chunks)


def _run(session: Any, client: MilvusClient, world: Any, embedder: _FakeEmbedder) -> Any:
    return vectorize_version(
        session,
        client,  # type: ignore[arg-type]
        target=VectorWriteTarget(
            tenant_id=world.tenant.id,
            document_id=world.document.id,
            version_id=world.version.id,
            collection=COLLECTION,
            embedding_model=MODEL,
            embedding_dim=DIM,
        ),
        embedder=embedder,  # type: ignore[arg-type]
        now=_CLOCK,
        retry=RetryPolicy(max_attempts=1),
        sleeper=lambda _: None,
    )


def _visible_ids(client: MilvusClient, world: Any, *, principal: str = "user:7") -> list[int]:
    """检索侧的可见集合：谓词就是生产过滤那一份，不另写形状。"""
    expr = visibility_expression(
        ChunkVisibility.build(tenant_id=world.tenant.id, principal_refs=(principal,))
    )
    return sorted(row["chunk_id"] for row in client.query(COLLECTION, filter=expr))


def _dense_ids(client: MilvusClient, world: Any) -> list[int]:
    expr = visibility_expression(
        ChunkVisibility.build(tenant_id=world.tenant.id, principal_refs=("user:7",))
    )
    hits = client.search(
        COLLECTION,
        data=[_QUERY_VECTOR],
        anns_field=vs.DENSE_FIELD,
        limit=5,
        filter=expr,
        output_fields=[vs.PRINCIPALS_FIELD],
    )
    return sorted(hit["chunk_id"] for hit in hits[0])


def _bm25_ids(client: MilvusClient, world: Any, query: str) -> list[int]:
    expr = visibility_expression(
        ChunkVisibility.build(tenant_id=world.tenant.id, principal_refs=("user:7",))
    )
    hits = client.search(
        COLLECTION,
        data=[query],
        anns_field=vs.SPARSE_FIELD,
        search_params={"metric_type": "BM25"},
        limit=5,
        filter=expr,
        output_fields=[vs.TEXT_FIELD],
    )
    return sorted(hit["chunk_id"] for hit in hits[0])


def _status(session: Any, version_id: int) -> tuple[str | None, Any]:
    row = session.execute(
        select(cast(DocumentVersion.status, String()), DocumentVersion.indexed_at).where(
            DocumentVersion.id == version_id
        )
    ).first()
    return None if row is None else (row[0], row[1])


def test_a_finished_run_is_retrievable_on_both_paths(
    db_session: Any, collection: MilvusClient
) -> None:
    """放行后稠密与 BM25 两路都召回，且带的主体集就是 `document_acl` 里那一条。"""
    world = _plant(db_session)

    _run(db_session, collection, world, _FakeEmbedder())

    ids = sorted(chunk.id for chunk in world.chunks)
    assert _visible_ids(collection, world) == ids
    assert _dense_ids(collection, world) == ids
    # 查询词要挑**只**出现在那一条里的词：jieba 把「差旅报销」切成「差旅 / 报销」，
    # 而第三条正文「报销单据…」共享「报销」，按整串当查询词会得到两条命中
    assert _bm25_ids(collection, world, "发票") == [world.chunks[0].id]
    assert _bm25_ids(collection, world, "总经理") == [world.chunks[1].id]
    assert _status(db_session, world.version.id) == ("ready", _CLOCK)
    assert _flagged_count(db_session, world) == len(ids)


def _flagged_count(session: Any, world: Any) -> int:
    return len(
        session.execute(
            select(Chunk.id).where(Chunk.version_id == world.version.id, Chunk.is_active.is_(True))
        ).all()
    )


def test_a_replay_reuses_every_row_the_index_already_has(
    db_session: Any, collection: MilvusClient
) -> None:
    """第二轮一个新向量都不算——这条**只有在真库上成立才算数**。

    替身里 `text_sha256` 与 `acl_version` 原样进出，等值比较必然成立；Lite 若把 int64
    变成 float、或把摘要补齐/截断，第二轮就会整版重嵌。真金白银的差别在这儿。
    """
    world = _plant(db_session)
    _run(db_session, collection, world, _FakeEmbedder())
    embedder = _FakeEmbedder()

    result = _run(db_session, collection, world, embedder)

    assert embedder.calls == []
    assert result.reused_ordinals == (0, 1, 2)
    assert result.embedded_ordinals == ()
    assert result.acl_refreshed_ordinals == ()


def test_rows_left_by_an_interrupted_run_are_invisible_on_both_paths(
    db_session: Any, collection: MilvusClient
) -> None:
    """第 2 批炸掉：第 1 批**确实写进了真索引**，但检索看不见它，MySQL 一条没动。

    这就是决策 6 买到的东西——中断不留「半版可检索」的现场。若 Lite 不真按
    `is_active` 过滤，这条会立刻红，而替身永远不会。
    """
    world = _plant(db_session)
    embedder = _FakeEmbedder(fail_on_call=1)

    # 假 embedder 抛的是裸 RuntimeError，`embed_batch` 把它翻成 `ModelCallError`
    # （带 batch_index 的 detail）——上抛给 worker 的永远是后者，这里就得接后者
    with pytest.raises(ModelCallError, match="未跑成"):
        _run(db_session, collection, world, embedder)

    written = sorted(
        row["chunk_id"] for row in collection.query(COLLECTION, filter="version_id >= 0")
    )
    assert written == sorted(chunk.id for chunk in world.chunks[:2])
    assert _visible_ids(collection, world) == []
    assert _dense_ids(collection, world) == []
    assert _bm25_ids(collection, world, "发票") == []
    assert _flagged_count(db_session, world) == 0
    assert _status(db_session, world.version.id) == ("pending", None)


def test_a_revoked_principal_stops_recalling_after_the_next_run(
    db_session: Any, collection: MilvusClient
) -> None:
    """撤销走的是主体集重写这一支：不重嵌，但索引立刻跟着改，且 `acl_version` 跟着落。

    只有真库能证：`rewrite_chunk_principals` 的 partial_update 若在 Lite 上把正文或向量
    一起顶掉，`_bm25_ids` 那一行就会变空。
    """
    world = _plant(db_session)
    _run(db_session, collection, world, _FakeEmbedder())
    ids = sorted(chunk.id for chunk in world.chunks)
    db_session.execute(delete(DocumentAcl).where(DocumentAcl.document_id == world.document.id))
    db_session.add(
        DocumentAcl(
            tenant_id=world.tenant.id,
            document_id=world.document.id,
            principal_type=PrincipalType.DEPARTMENT.value,
            principal_ref="9",
            source=AclSource.LEVEL.value,
        )
    )
    db_session.flush()
    embedder = _FakeEmbedder()

    result = _run(db_session, collection, world, embedder)

    assert embedder.calls == []
    assert result.acl_refreshed_ordinals == (0, 1, 2)
    assert _visible_ids(collection, world) == []
    assert _visible_ids(collection, world, principal="department:9") == ids
    assert _bm25_ids(collection, world, "发票") == []
    stored = collection.query(
        COLLECTION,
        filter=f"chunk_id == {world.chunks[0].id}",
        output_fields=[vs.PRINCIPALS_FIELD, vs.TEXT_FIELD, "acl_version"],
    )
    assert stored[0][vs.PRINCIPALS_FIELD] == ["department:9"]
    assert stored[0][vs.TEXT_FIELD] == _TRIP
    assert stored[0]["acl_version"] == result.acl_version


def test_a_recut_version_loses_the_rows_mysql_no_longer_has(
    db_session: Any, collection: MilvusClient
) -> None:
    """重切少了一块：索引里那一行要被真删掉，别的版本不受影响。

    另一版本先写成 active，是「按 id 删不能顺手把回滚依据带走」这条纪律的真库证据。
    """
    world = _plant(db_session)
    _run(db_session, collection, world, _FakeEmbedder())
    vc.upsert_chunks(
        collection,  # type: ignore[arg-type]
        collection=COLLECTION,
        rows=[
            {
                "chunk_id": 900_001,
                "tenant_id": world.tenant.id,
                "kb_id": world.kb.id,
                "document_id": world.document.id,
                "version_id": world.version.id + 1,
                "ordinal": 0,
                "text": "上一版的行",
                "dense": [0.5] * DIM,
                "principals": ["user:7"],
                "is_active": True,
                "embedding_model": MODEL,
                "text_sha256": "1" * 64,
                "acl_version": 1,
            }
        ],
        dim=DIM,
    )
    dropped = world.chunks[2].id
    db_session.execute(delete(Chunk).where(Chunk.id == dropped))
    world.version.chunk_count = 2
    db_session.flush()

    result = _run(db_session, collection, world, _FakeEmbedder())

    assert result.deleted_chunk_ids == (dropped,)
    assert [
        row["chunk_id"] for row in collection.query(COLLECTION, filter="chunk_id >= 0")
    ] == sorted([chunk.id for chunk in world.chunks[:2]] + [900_001])
