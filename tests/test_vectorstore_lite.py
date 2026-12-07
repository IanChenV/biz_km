"""真连 Milvus Lite 跑一遍集合行为。

这里断言的是「本机可证」的部分：建表、中文 BM25 召回、ARRAY 权限谓词、租户隔离、
按 filter 删除、只更新 principals 的 partial_update。分析器用的就是 schema.py 里那份
`{"tokenizer": {"type": "jieba"}}`，不做替换——替成 standard 只会测出一条永远召不回
中文的假绿。jieba 已进 dev 依赖，缺包的机器整组跳过而不是给出假结论。
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import TYPE_CHECKING

import pytest

from kb.vectorstore import schema as vs
from kb.vectorstore.filters import ChunkVisibility, enforce_visibility, visibility_expression

if TYPE_CHECKING:
    from pymilvus import MilvusClient

pytest.importorskip("milvus_lite")
# 没有 jieba 时 Lite 建集合会直接报错，跳过比让十条测试一起红更有信息量
pytest.importorskip("jieba", reason="Milvus Lite 的中文分词器需要 jieba")


@pytest.fixture(scope="module")
def collection(tmp_path_factory: pytest.TempPathFactory) -> Iterator[MilvusClient]:
    """一个模块共用一份 Lite 库：建集合是秒级操作，逐例重建会把十个测试拖成半分钟。

    清空动作由 empty_collection 负责。
    """
    from pymilvus import MilvusClient

    client = MilvusClient(uri=str(tmp_path_factory.mktemp("milvus_lite") / "lite.db"))
    index_params = client.prepare_index_params()
    for plan in vs.INDEX_PLANS:
        kwargs: dict[str, object] = dict(plan.params)
        if plan.metric_type:
            kwargs["metric_type"] = plan.metric_type
        index_params.add_index(field_name=plan.field_name, index_type=plan.index_type, **kwargs)
    client.create_collection(
        collection_name="kb_chunks", schema=vs.build_schema(dim=8), index_params=index_params
    )
    try:
        yield client
    finally:
        client.close()


@pytest.fixture(autouse=True)
def empty_collection(collection: MilvusClient) -> None:
    collection.delete(collection_name="kb_chunks", filter="chunk_id >= 0")


def _row(
    chunk_id: int,
    *,
    tenant_id: int = 7,
    document_id: int = 11,
    principals: tuple[str, ...] = ("department:3",),
    text: str = "差旅报销需提供发票原件",
) -> dict[str, object]:
    return {
        "chunk_id": chunk_id,
        "tenant_id": tenant_id,
        "kb_id": 1,
        "document_id": document_id,
        "version_id": 21,
        "ordinal": chunk_id,
        "text": text,
        "dense": [0.1 * chunk_id] * 8,
        "principals": list(principals),
        "is_active": True,
        "embedding_model": "m1",
        "text_sha256": "0" * 64,
        "acl_version": 1,
    }


def test_collection_description_matches_declared_fields(collection: MilvusClient) -> None:
    described = collection.describe_collection("kb_chunks")
    declared = set(vs.declared_field_names())

    assert {field["name"] for field in described["fields"]} == declared
    assert vs.drift_issues(described, dim=8) == ()


def test_upsert_is_idempotent_on_chunk_id(collection: MilvusClient) -> None:
    """同一 chunk_id 重写不产生第二行——insert 不去重，这里必须用 upsert。"""
    collection.upsert("kb_chunks", [_row(1)])
    collection.upsert("kb_chunks", [_row(1, text="改过的正文")])

    rows = collection.query("kb_chunks", filter="chunk_id == 1", output_fields=["text"])
    assert len(rows) == 1
    assert rows[0]["text"] == "改过的正文"


def test_acl_expression_hides_documents_the_user_cannot_see(collection: MilvusClient) -> None:
    rows = [
        _row(1, principals=("department:3",)),
        _row(2, document_id=12, principals=("department:99",)),
    ]
    collection.upsert("kb_chunks", rows)
    expr = visibility_expression(
        ChunkVisibility.build(tenant_id=7, principal_refs=("department:3",))
    )

    visible = collection.query("kb_chunks", filter=expr, output_fields=["chunk_id"])

    assert [row["chunk_id"] for row in visible] == [1]


def test_public_document_stays_inside_its_own_tenant(collection: MilvusClient) -> None:
    """两个租户都有 everyone:* 的行；少了租户子句，A 会命中 B 的公开文档。"""
    collection.upsert(
        "kb_chunks",
        [
            _row(1, tenant_id=7, principals=("everyone:*",)),
            _row(2, tenant_id=8, principals=("everyone:*",)),
        ],
    )
    expr = visibility_expression(ChunkVisibility.build(tenant_id=7, principal_refs=("everyone:*",)))

    assert [row["chunk_id"] for row in collection.query("kb_chunks", filter=expr)] == [1]


def test_inactive_chunks_are_filtered_out(collection: MilvusClient) -> None:
    row = _row(1)
    row["is_active"] = False
    collection.upsert("kb_chunks", [row])
    expr = visibility_expression(
        ChunkVisibility.build(tenant_id=7, principal_refs=("department:3",))
    )

    assert collection.query("kb_chunks", filter=expr) == []


def test_stale_embedding_model_is_not_matched(collection: MilvusClient) -> None:
    collection.upsert("kb_chunks", [_row(1)])
    expr = visibility_expression(
        ChunkVisibility.build(
            tenant_id=7, principal_refs=("department:3",), embedding_model="other"
        )
    )

    assert collection.query("kb_chunks", filter=expr) == []


def test_delete_by_document_expression_removes_only_that_document(collection: MilvusClient) -> None:
    """删文档 / 收权都要按 document_id 批删，不能靠逐条主键。"""
    collection.upsert("kb_chunks", [_row(1), _row(2, document_id=12)])

    collection.delete("kb_chunks", filter="document_id == 11")

    assert [row["chunk_id"] for row in collection.query("kb_chunks", filter="chunk_id > 0")] == [2]


def test_partial_update_rewrites_principals_only(collection: MilvusClient) -> None:
    """权限重算只改 principals，不该把正文与向量一起重写一遍。

    auto_id=True 时 partial_update 会被拒，这条同时是「主键必须自带」的证据。
    """
    collection.upsert("kb_chunks", [_row(1, principals=("department:3",))])

    collection.upsert(
        "kb_chunks", [{"chunk_id": 1, "principals": ["label:5"]}], partial_update=True
    )

    rows = collection.query(
        "kb_chunks", filter="chunk_id == 1", output_fields=["principals", "text"]
    )
    assert rows[0]["principals"] == ["label:5"]
    assert rows[0]["text"] == "差旅报销需提供发票原件"


def test_hits_carry_principals_for_the_secondary_filter(collection: MilvusClient) -> None:
    """检索必须把 principals 带回来，否则结果侧二次判定没有依据。"""
    rows = [
        _row(1, principals=("department:3",)),
        _row(2, document_id=12, principals=("department:99",)),
    ]
    collection.upsert("kb_chunks", rows)
    visibility = ChunkVisibility.build(tenant_id=7, principal_refs=("department:3",))

    hits = collection.search(
        "kb_chunks",
        data=[[0.1] * 8],
        anns_field=vs.DENSE_FIELD,
        limit=5,
        filter=visibility_expression(visibility),
        output_fields=[vs.PRINCIPALS_FIELD],
    )
    rows = [dict(hit["entity"], chunk_id=hit["chunk_id"]) for hit in hits[0]]

    assert [row["chunk_id"] for row in enforce_visibility(rows, visibility)] == [1]


def test_hybrid_search_with_acl_expression_runs(collection: MilvusClient) -> None:
    """dense + BM25 双路 + RRF 是本项目的检索形状，建表口径必须支撑它。"""
    from pymilvus import AnnSearchRequest, RRFRanker

    collection.upsert(
        "kb_chunks", [_row(1), _row(2, document_id=12, principals=("department:99",))]
    )
    expr = visibility_expression(
        ChunkVisibility.build(tenant_id=7, principal_refs=("department:3",))
    )
    requests = [
        AnnSearchRequest(data=[[0.1] * 8], anns_field=vs.DENSE_FIELD, param={}, limit=5, expr=expr),
        AnnSearchRequest(
            data=["差旅报销"], anns_field=vs.SPARSE_FIELD, param={}, limit=5, expr=expr
        ),
    ]

    results = collection.hybrid_search(
        "kb_chunks",
        reqs=requests,
        ranker=RRFRanker(60),
        limit=5,
        output_fields=[vs.PRINCIPALS_FIELD],
    )

    assert [hit["chunk_id"] for hit in results[0]] == [1]


def _sparse_hits(
    client: MilvusClient, query: str, *, expr: str | None = None
) -> list[dict[str, object]]:
    """走 BM25 一路。查询值是原始文本，分词由集合侧的分析器负责。"""
    hits = client.search(
        "kb_chunks",
        data=[query],
        anns_field=vs.SPARSE_FIELD,
        search_params={"metric_type": "BM25"},
        limit=5,
        filter=expr or "",
        output_fields=[vs.TEXT_FIELD, vs.PRINCIPALS_FIELD],
    )
    return list(hits[0])


def test_chinese_bm25_recalls_the_matching_chunk(collection: MilvusClient) -> None:
    """jieba 生效的直接证据。

    换成 standard 分词时中文按字切，同样的查询返回空列表——即「索引建好了但永远
    召不回」，这条测试就是为了让那种静默失效变红。
    """
    collection.upsert(
        "kb_chunks",
        [
            _row(1, text="差旅报销需要提供发票原件与行程单"),
            _row(2, document_id=12, text="服务器采购流程需要总经理审批"),
        ],
    )

    assert [hit["chunk_id"] for hit in _sparse_hits(collection, "差旅报销")] == [1]
    assert [hit["chunk_id"] for hit in _sparse_hits(collection, "总经理审批")] == [2]


def test_bm25_scores_arrive_best_first_and_negative(collection: MilvusClient) -> None:
    """Lite 把 BM25 分值取负返回，最好的一条排在最前。

    检索层如果按 distance 降序再排一次（COSINE 的直觉），稀疏结果会被整个倒过来。
    只认返回顺序，或者按 metric 归一化，不能笼统 sort(reverse=True)。
    """
    collection.upsert(
        "kb_chunks",
        [
            _row(1, text="差旅报销需要提供发票原件与行程单"),
            _row(2, document_id=12, text="服务器采购流程需要总经理审批"),
            _row(3, document_id=13, text="发票遗失需由部门负责人书面确认后方可补报销"),
        ],
    )

    hits = _sparse_hits(collection, "发票")
    scores = [hit["distance"] for hit in hits]

    assert [hit["chunk_id"] for hit in hits] == [1, 3]
    assert all(score <= 0 for score in scores), f"预期 BM25 分值取负，收到 {scores}"
    assert scores == sorted(scores)


def test_acl_expression_applies_to_the_sparse_path(collection: MilvusClient) -> None:
    """越权面不只在稠密路：BM25 能命中的行同样必须过 ACL。

    3 号分块正文里也有「发票」，但主体是 department:9，对 department:3 的查询不可见。
    """
    collection.upsert(
        "kb_chunks",
        [
            _row(1, principals=("department:3",), text="差旅报销需要提供发票原件与行程单"),
            _row(
                3,
                document_id=13,
                principals=("department:9",),
                text="发票遗失需由部门负责人书面确认",
            ),
        ],
    )
    expr = visibility_expression(
        ChunkVisibility.build(tenant_id=7, principal_refs=("department:3",))
    )

    assert [hit["chunk_id"] for hit in _sparse_hits(collection, "发票", expr=expr)] == [1]
