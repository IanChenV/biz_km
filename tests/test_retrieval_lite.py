"""真连 Milvus Lite 跑检索链路：这里证的是「返回形状」，不是「服务端语义」。

Lite 3.2.2 能证的（本机可复现）：
`search` 的返回嵌套结构、主键挂在 `chunk_id` 顶层且**没有 `id` 别名**、BM25 的分值取负
且已按 best-first 排列、ARRAY 主体谓词与租户子句在真后端上的过滤结果、
`consistency_level="Strong"` 被接受且不影响查询、中文经 jieba 一路召回到身份列回读。

Lite **证不了**的（不要从这里外推，也别在 CI 里补）：
撤销 `is_active` 后的**可见性窗口**——实测三档一致性都是「写完立刻读到新值」，
服务端 2.6 上那个约 0.2s 的 Bounded 旧快照窗口在本机复现不出来；
BM25 的**排序质量**——Lite 的 IDF 只在单个 segment 内统计，与服务端全局 IDF 不同。
这两条只能在 `docker/milvus.yml` 上复核。本文件里那条 `is_active` 用例只证明
「表达式排除非 active 行」，不证明撤销时效；引用层（citations）无论如何都以 MySQL 为准。

缺 `milvus_lite` 或缺 `jieba` 时整组跳过：建集合本身就会报错，跑不出任何结论。
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING

import pytest

from kb.core.config import Settings
from kb.services.retrieval import config as rc
from kb.services.retrieval import pipeline as pl
from kb.services.retrieval import search as sd
from kb.services.retrieval.query import DegradedReason, RetrievalQuery
from kb.services.retrieval.rerank import RerankHit
from kb.vectorstore import client as vc
from kb.vectorstore import schema as vs
from kb.vectorstore.filters import ChunkVisibility, visibility_expression

if TYPE_CHECKING:
    from pymilvus import MilvusClient

pytest.importorskip("milvus_lite")
pytest.importorskip("jieba", reason="中文 BM25 需要 jieba，缺包时建集合直接报错")

COLLECTION = "kb_chunks"
DIM = 8
MODEL = "m1"


def _vector(chunk_id: int) -> list[float]:
    """按 chunk_id 换一个方向的稠密向量。

    不能用「同一向量乘系数」：COSINE 与长度无关，那样所有行距离都是 1.0，
    排序断言等于没断（本机第一轮就是这么踩到的，实测全部 0.99999994）。
    """
    focus = chunk_id % DIM
    return [1.0 if index == focus else 0.01 for index in range(DIM)]


def _row(
    chunk_id: int,
    *,
    tenant_id: int = 7,
    document_id: int = 11,
    principals: tuple[str, ...] = ("department:3",),
    text: str = "差旅报销需提供发票原件",
    is_active: bool = True,
    embedding_model: str = MODEL,
) -> dict[str, object]:
    return {
        "chunk_id": chunk_id,
        "tenant_id": tenant_id,
        "kb_id": 1,
        "document_id": document_id,
        "version_id": 21,
        "ordinal": chunk_id,
        "text": text,
        "dense": _vector(chunk_id),
        "principals": list(principals),
        "is_active": is_active,
        "embedding_model": embedding_model,
        # 摘要取「chunk_id 的十六进制反复铺满 64 位」：断言里能一眼看出对应哪一行
        "text_sha256": (format(chunk_id, "x") * 64)[:64],
        "acl_version": 1,
    }


@pytest.fixture(scope="module")
def index(tmp_path_factory: pytest.TempPathFactory) -> MilvusClient:
    root = tmp_path_factory.mktemp("retrieval_lite")
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None,
        milvus_uri="",
        milvus_lite_path=str(root / "data" / "lite.db"),
    )
    client = vc.open_client(settings)
    vc.ensure_collection(client, collection=COLLECTION, dim=DIM)
    # 检索前必须显式 load：released 状态下 search 直接报错（实测 match="call load"）。
    # 只在建立连接时 load 一次，不在检索路径上 load——每次 RPC 前问一遍没有意义。
    vc.ensure_loaded(client, collection=COLLECTION)
    return client


@pytest.fixture(autouse=True)
def empty(index: MilvusClient) -> None:
    index.delete(collection_name=COLLECTION, filter="chunk_id >= 0")


def _seed(index: MilvusClient, *rows: dict[str, object]) -> None:
    """走真实写入校验（缺列、向量维度、主体形状都在 `prepared_row` 里拦）。"""
    vc.upsert_chunks(index, collection=COLLECTION, rows=rows, dim=DIM)


def _visibility() -> ChunkVisibility:
    """与 `_query` 同一份可见性约束，给直接调 `search.*` 的用例用。

    带上 `embedding_model`：不带的话稠密路会把「别的语义空间」的行也召回，
    那与 `_retrieve` 走的那条链就不是同一个口径了。
    """
    return ChunkVisibility.build(
        tenant_id=7, principal_refs=("department:3", "everyone:*"), embedding_model=MODEL
    )


def _config(**kwargs: object) -> rc.RetrievalConfig:
    payload: dict[str, object] = {
        "collection": COLLECTION,
        "embedding_model": MODEL,
        "expected_vector_dim": DIM,
    }
    payload.update(kwargs)
    return rc.RetrievalConfig(**payload)  # type: ignore[arg-type]


def _query(
    vector: Sequence[float] = (),
    *,
    text: str = "差旅报销",
    principal_refs: Iterable[str] = ("department:3", "everyone:*"),
) -> RetrievalQuery:
    return RetrievalQuery(
        text=text,
        vector=tuple(float(item) for item in vector),
        tenant_id=7,
        principal_refs=tuple(principal_refs),
    )


def _retrieve(
    index: MilvusClient,
    vector: Sequence[float] = (),
    *,
    text: str = "差旅报销",
    config: rc.RetrievalConfig | None = None,
    reranker: object = None,
    **query_kwargs: object,
):
    query = _query(vector, text=text, **query_kwargs)  # type: ignore[arg-type]
    return pl.retrieve(index, query, config=config or _config(), reranker=reranker)  # type: ignore[arg-type]


class _ReversingReranker:
    """把候选次序整个倒过来，好让「重排确实生效」在断言里显形。"""

    def __init__(self) -> None:
        self.top_n: int | None = None

    def rerank(self, *, query: str, documents: tuple[str, ...], top_n: int):
        del query
        self.top_n = top_n
        return tuple(
            RerankHit(index=position, score=position / 10.0)
            for position in reversed(range(len(documents)))
        )


def test_the_hit_shape_on_a_real_backend_matches_the_stub_assumptions(
    index: MilvusClient,
) -> None:
    """主键在顶层、叫 `chunk_id`、没有 `id` 别名，且只请求别的列时也照样带回主键。"""
    _seed(index, _row(1))

    hits = index.search(
        COLLECTION,
        data=[_vector(1)],
        anns_field=vs.DENSE_FIELD,
        limit=3,
        output_fields=[vs.TEXT_FIELD],
    )

    hit = hits[0][0]
    assert set(hit) == {vs.CHUNK_PK_FIELD, "distance", "entity"}
    assert hit["chunk_id"] == 1
    assert list(hit["entity"]) == [vs.TEXT_FIELD], "主键不在 entity 里，只在顶层"


def test_the_dense_path_ranks_by_similarity_on_a_real_backend(index: MilvusClient) -> None:
    """稠密一路按 COSINE 排序，第一名是向量最接近的那行（这里它是最后插入的）。

    **直接调 `search.dense_candidates` 而不是整条 `retrieve`**：三行正文完全相同，BM25 给它们
    同一档分数，融合后的第一名由稀疏路的 tie-break 决定（实测是 chunk 1），拿融合结果断言
    稠密排序等于什么都没断。本文件的初版就是这么错的。
    """
    _seed(index, _row(1), _row(2, document_id=12), _row(3, document_id=13))

    outcome = sd.dense_candidates(
        index,
        collection=COLLECTION,
        vector=_vector(3),
        visibility=_visibility(),
        limit=3,
        ef_search=8,
    )

    assert outcome.raw_hits == 3
    assert outcome.dropped == 0
    assert outcome.candidates[0].chunk_id == 3
    assert outcome.candidates[0].dense_rank == 1
    assert outcome.candidates[0].distance == pytest.approx(1.0, abs=1e-4)
    # 其余两行与查询向量的相似度只有百分之一量级：名次跟着相似度走，不跟着插入序走
    assert all(chunk.distance < 0.2 for chunk in outcome.candidates[1:])


def test_the_bm25_path_recalls_chinese_and_keeps_provider_order(index: MilvusClient) -> None:
    """查询值传**原始文本**，分词交给集合侧的 jieba 分析器；本层不自己切词。

    实测 Lite 的 BM25 分值取负且已按 best-first 返回，所以「第一条就是最相关的」
    只在不再按 distance 重排时成立——本层正是这么做的。
    """
    _seed(
        index,
        _row(1, text="差旅报销需要提供发票原件与行程单"),
        _row(2, document_id=12, text="服务器采购流程需要总经理审批"),
    )

    result = _retrieve(index)

    assert [chunk.chunk_id for chunk in result.chunks] == [1]
    assert result.chunks[0].sparse_rank == 1
    assert result.chunks[0].text.startswith("差旅报销")
    # 没有向量只走稀疏路是**降级**，不是正常口径；下游据此知道答案少了语义召回
    assert DegradedReason.DENSE_UNAVAILABLE in result.degraded


def test_a_chunk_hit_by_both_paths_beats_the_dense_first_hit(index: MilvusClient) -> None:
    """RRF 的核心效果在真后端上：两路都在场的那条，胜过只被稠密排第一的那条。"""
    _seed(
        index,
        _row(1, text="完全无关的段落"),
        _row(2, document_id=12, text="差旅报销需要提供发票原件"),
    )

    # 向量指向 chunk 1（稠密第一），正文只匹配 chunk 2
    result = _retrieve(index, _vector(1))

    by_id = {chunk.chunk_id: chunk for chunk in result.chunks}
    assert [chunk.chunk_id for chunk in result.chunks] == [2, 1]
    assert (by_id[2].dense_rank, by_id[2].sparse_rank) == (2, 1)
    assert (by_id[1].dense_rank, by_id[1].sparse_rank) == (1, None)
    assert by_id[2].rrf_score > by_id[1].rrf_score


def test_the_acl_expression_excludes_other_principals(index: MilvusClient) -> None:
    """行里的正文即使更匹配查询词，也不能出现在别人的结果里。"""
    _seed(
        index,
        _row(1, text="差旅报销的一般说明"),
        _row(2, document_id=12, principals=("department:99",), text="差旅报销的机密细则"),
    )

    result = _retrieve(index)

    assert [chunk.chunk_id for chunk in result.chunks] == [1]
    assert all("机密" not in chunk.text for chunk in result.chunks)


def test_a_public_document_is_visible_inside_its_own_tenant_only(index: MilvusClient) -> None:
    """两个租户都有 `everyone:*` 的行；少了租户子句，7 就会召回到 8 的公开文档。"""
    _seed(
        index,
        _row(1, tenant_id=7, principals=("everyone:*",)),
        _row(2, tenant_id=8, document_id=12, principals=("everyone:*",)),
    )

    result = _retrieve(index)

    assert [chunk.chunk_id for chunk in result.chunks] == [1]


def test_an_inactive_row_is_not_returned(index: MilvusClient) -> None:
    """**边界**：这条只证明表达式排除了 `is_active=False` 的行。

    撤销后「默认一致性读到旧快照」那个窗口在 Lite 上复现不出来（实测三档都是立刻
    读到新值），所以它不能作为撤销时效的证据；那一档要在 `docker/milvus.yml` 上验。
    """
    _seed(index, _row(1), _row(2, document_id=12))
    _seed(index, _row(2, document_id=12, is_active=False))

    result = _retrieve(index, _vector(2))

    assert [chunk.chunk_id for chunk in result.chunks] == [1]


def test_strong_consistency_is_accepted_by_a_real_backend(index: MilvusClient) -> None:
    """拼错的取值被 pymilvus 在客户端层就拒（`InvalidConsistencyLevel`），
    所以「传了 Strong」这一条在本机是可证的；**它是否真消除了旧快照窗口只能上服务端验**。
    """
    from pymilvus.exceptions import MilvusException

    _seed(index, _row(1))
    expression = visibility_expression(
        ChunkVisibility.build(tenant_id=7, principal_refs=("department:3",))
    )

    hits = index.search(
        COLLECTION,
        data=[_vector(1)],
        anns_field=vs.DENSE_FIELD,
        limit=3,
        filter=expression,
        consistency_level=rc.CONSISTENCY_LEVEL,
        output_fields=[vs.TEXT_FIELD],
    )
    assert hits[0][0]["chunk_id"] == 1

    with pytest.raises(MilvusException, match="consistency"):
        index.search(
            COLLECTION,
            data=[_vector(1)],
            anns_field=vs.DENSE_FIELD,
            limit=3,
            consistency_level="NotALevel",
        )


def test_the_identity_columns_a_citation_needs_round_trip(index: MilvusClient) -> None:
    """引用回查靠 chunk_id / document_id / version_id / ordinal / text_sha256，
    少要一列就得为每条引用多发一次 RPC。
    """
    _seed(index, _row(4, document_id=41))

    result = _retrieve(index, _vector(4))

    chunk = result.chunks[0]
    assert (chunk.chunk_id, chunk.document_id, chunk.version_id, chunk.ordinal) == (4, 41, 21, 4)
    assert chunk.text_sha256 == "4" * 64
    assert chunk.principals == ("department:3",)


def test_the_final_count_is_capped_after_reranking(index: MilvusClient) -> None:
    _seed(index, _row(1), _row(2, document_id=12), _row(3, document_id=13))
    config = _config(rerank_top_n=1, candidate_width=3, hnsw_ef_search=8)

    result = _retrieve(index, _vector(1), config=config, reranker=_ReversingReranker())

    assert len(result.chunks) == 1


def test_the_reranker_actually_reorders_real_hits(index: MilvusClient) -> None:
    _seed(index, _row(1), _row(2, document_id=12), _row(3, document_id=13))
    config = _config(rerank_top_n=3, candidate_width=3, hnsw_ef_search=8)

    forward = [chunk.chunk_id for chunk in _retrieve(index, _vector(1), config=config).chunks]
    reranker = _ReversingReranker()
    reranked = _retrieve(index, _vector(1), config=config, reranker=reranker)

    assert len(forward) == 3
    assert [chunk.chunk_id for chunk in reranked.chunks] == list(reversed(forward))
    assert reranked.chunks[0].final_score > reranked.chunks[1].final_score
    assert reranker.top_n == 3, "模型侧上限是候选宽度，最终条数由本层裁"


def test_a_query_nothing_matches_returns_empty_rather_than_raising(index: MilvusClient) -> None:
    """查不到是**正常答案**（生成层据此拒答），不是故障；故障要走 502。

    只在稀疏路上断这条：稠密路按向量取近邻，与正文无关，只要集合非空就一定返回行——
    拿带向量的查询断「空结果」测的其实是别的东西。
    """
    _seed(index, _row(1, text="差旅报销需提供发票原件"))

    result = _retrieve(index, text="火星地质报告")

    assert result.chunks == ()
    assert (result.dense_hits, result.sparse_hits, result.fused_candidates) == (0, 0, 0)


def test_the_vector_space_is_narrowed_by_the_model_name(index: MilvusClient) -> None:
    """换 embedding 模型等于换语义空间，旧向量不报错、只给出无意义的排序。"""
    _seed(
        index,
        _row(1, embedding_model="other"),
        _row(2, document_id=12, embedding_model=MODEL),
    )

    result = _retrieve(index, _vector(1))

    assert [chunk.chunk_id for chunk in result.chunks] == [2]


def test_hybrid_search_silently_ignores_a_top_level_filter_on_lite(index: MilvusClient) -> None:
    """**这条记录的是本层为什么走两次 `search` 而不是 `hybrid_search`。**

    `MilvusClient.hybrid_search` 没有 `filter` 形参，顶层 filter 被 `**kwargs` 吞掉：
    实测它返回了不属于查询主体的行。把 ACL 表达式放在那里就是「越权召回且不报错」。
    子请求里的 `expr` 是生效的，所以修法是每个子请求各带一份——本层直接走 `search`。
    """
    from pymilvus import AnnSearchRequest, RRFRanker

    _seed(
        index,
        _row(1),
        _row(2, document_id=12, principals=("department:99",)),
    )
    expression = visibility_expression(
        ChunkVisibility.build(tenant_id=7, principal_refs=("department:3",))
    )

    scoped = index.hybrid_search(
        COLLECTION,
        reqs=[
            AnnSearchRequest(
                data=[_vector(1)],
                anns_field=vs.DENSE_FIELD,
                param={"metric_type": "COSINE"},
                limit=3,
                expr=expression,
            )
        ],
        ranker=RRFRanker(rc.RRF_K),
        limit=3,
    )
    unscoped = index.hybrid_search(
        COLLECTION,
        reqs=[
            AnnSearchRequest(
                data=[_vector(1)],
                anns_field=vs.DENSE_FIELD,
                param={"metric_type": "COSINE"},
                limit=3,
            )
        ],
        ranker=RRFRanker(rc.RRF_K),
        limit=3,
        filter=expression,
    )

    assert {hit["chunk_id"] for hit in scoped[0]} == {1}
    assert {hit["chunk_id"] for hit in unscoped[0]} == {1, 2}, "顶层 filter 未参与过滤"
