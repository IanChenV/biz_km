"""检索链路的编排：双路召回 → ACL 二次过滤 → RRF → 重排 → 截断。

链路里唯一的外部依赖是 Milvus 客户端与一个可选的重排器（协议注入），
所以整个函数在没有模型凭据、没有数据库的环境里就能跑与断言。

一条会被人改错的口径：**两路都挂才报错，只挂一路就降级**。
双路全挂时返回空集，等于让生成层以为「库里没有答案」而拒答——那是基础设施故障
伪装成内容缺失，比 502 难查得多。单路挂掉时 BM25（或稠密）本身就是可用结果，
前提是 `degraded` 里有码，不能被下游当成正常答案。

search 面的替身取自 `stubs.SearchStub`（与 `test_retrieval_ask.py` 同一份）：本文件与那条
文件对「一次 `search` 长什么样」的契约必须同源，各写一份的话 `search.py` 改了入参形状
只会有一侧红，另一侧从此什么都不证明。
"""

from __future__ import annotations

import pytest

from kb.core.errors import PermissionDeniedError
from kb.services.retrieval import config as rc
from kb.services.retrieval import pipeline as pl
from kb.services.retrieval.errors import IndexShapeError, RetrievalUnavailableError
from kb.services.retrieval.query import DegradedReason, RankSource, RetrievalQuery, RetrievedChunk
from kb.services.retrieval.rerank import RerankHit
from kb.vectorstore import schema as vs
from stubs import SearchStub, search_hit

TEXT = "差旅报销需提供发票原件"


def _query(**kwargs: object) -> RetrievalQuery:
    payload: dict[str, object] = {
        "text": "差旅报销",
        "vector": (0.1, 0.2, 0.3),
        "tenant_id": 7,
        "principal_refs": ("department:3", "everyone:*"),
    }
    payload.update(kwargs)
    return RetrievalQuery(**payload)  # type: ignore[arg-type]


class _StubReranker:
    def __init__(self) -> None:
        self.documents: tuple[str, ...] = ()
        self.top_n: int | None = None

    def rerank(self, *, query: str, documents: tuple[str, ...], top_n: int):
        del query  # 桩件不看查询词，但协议里有它，删掉就会改掉调用面的形状
        self.documents = documents
        self.top_n = top_n
        return tuple(
            RerankHit(index=index, score=1.0 - index / 100) for index in range(len(documents))
        )


def test_both_paths_run_and_the_dense_one_goes_first() -> None:
    client = SearchStub(dense=[search_hit(1)], sparse=[search_hit(2)])

    pl.retrieve(client, _query(), config=rc.RetrievalConfig())  # type: ignore[arg-type]

    assert client.calls == [vs.DENSE_FIELD, vs.SPARSE_FIELD]


def test_the_fused_candidates_are_what_the_reranker_sees() -> None:
    """重排看到的是融合后的**全部**候选，不是截到 top_n 的那几条。"""
    client = SearchStub(dense=[search_hit(1), search_hit(2)], sparse=[search_hit(3)])
    reranker = _StubReranker()

    pl.retrieve(client, _query(), config=rc.RetrievalConfig(rerank_top_n=1), reranker=reranker)  # type: ignore[arg-type]

    assert set(reranker.documents) == {"正文1", "正文2", "正文3"}
    assert reranker.top_n == 3, "模型侧的返回上限是候选宽度，最终条数由本层裁"


def test_the_final_count_is_capped_by_top_n() -> None:
    client = SearchStub(dense=[search_hit(index) for index in range(1, 7)])
    cfg = rc.RetrievalConfig(candidate_width=6, rerank_top_n=2)

    result = pl.retrieve(client, _query(), config=cfg)  # type: ignore[arg-type]

    assert len(result.chunks) == 2


def test_each_path_is_asked_for_the_candidate_width() -> None:
    client = SearchStub()

    pl.retrieve(client, _query(), config=rc.RetrievalConfig(candidate_width=12, hnsw_ef_search=12))  # type: ignore[arg-type]

    assert [call["limit"] for call in client.kwargs] == [12, 12]


def test_an_absent_reranker_degrades_to_the_fused_order_and_says_so() -> None:
    client = SearchStub(dense=[search_hit(2), search_hit(1)], sparse=[search_hit(2)])

    result = pl.retrieve(client, _query(), config=rc.RetrievalConfig())  # type: ignore[arg-type]

    assert result.degraded == (DegradedReason.RERANK_UNAVAILABLE,)
    assert [chunk.chunk_id for chunk in result.chunks] == [2, 1]
    assert all(chunk.source is RankSource.FUSED for chunk in result.chunks)


def test_a_vectorless_query_runs_bm25_only_and_marks_the_degradation() -> None:
    """Embedding 服务挂掉时关键词检索仍有价值，但答案的召回口径变了，必须可辨。"""
    client = SearchStub(sparse=[search_hit(4)])

    reranker = _StubReranker()
    result = pl.retrieve(client, _query(vector=()), config=rc.RetrievalConfig(), reranker=reranker)  # type: ignore[arg-type]

    assert client.calls == [vs.SPARSE_FIELD]
    assert result.degraded == (DegradedReason.DENSE_UNAVAILABLE,)
    assert [chunk.chunk_id for chunk in result.chunks] == [4]


def test_a_dense_failure_falls_back_to_the_sparse_path() -> None:
    client = SearchStub(dense=RetrievalUnavailableError("索引未就绪"), sparse=[search_hit(5)])

    result = pl.retrieve(client, _query(), config=rc.RetrievalConfig())  # type: ignore[arg-type]

    assert DegradedReason.DENSE_UNAVAILABLE in result.degraded
    assert [chunk.chunk_id for chunk in result.chunks] == [5]
    assert result.dense_hits == 0


def test_a_total_index_failure_propagates_instead_of_looking_like_no_answers() -> None:
    """双路全挂返回空集会被上游读成「知识库没有这篇内容」并触发拒答。"""
    client = SearchStub(
        dense=RetrievalUnavailableError("稠密挂了"), sparse=RetrievalUnavailableError("稀疏挂了")
    )

    with pytest.raises(RetrievalUnavailableError):
        pl.retrieve(client, _query(), config=rc.RetrievalConfig())  # type: ignore[arg-type]


def test_rows_the_expression_missed_are_dropped_before_the_reranker() -> None:
    """越权的正文绝不能进模型：第二道过滤排在融合与重排**之前**。"""
    client = SearchStub(
        dense=[search_hit(1), search_hit(2, principals=("department:99",))],
        sparse=[search_hit(3, principals=("department:99",))],
    )
    reranker = _StubReranker()

    result = pl.retrieve(client, _query(), config=rc.RetrievalConfig(), reranker=reranker)  # type: ignore[arg-type]

    assert "正文2" not in reranker.documents
    assert "正文3" not in reranker.documents
    assert result.acl_dropped == 2
    assert DegradedReason.ACL_DROPPED in result.degraded
    assert [chunk.chunk_id for chunk in result.chunks] == [1]


def test_the_acl_counters_add_up_across_both_paths() -> None:
    client = SearchStub(
        dense=[search_hit(1, principals=("department:99",))],
        sparse=[search_hit(2, principals=("department:99",))],
    )

    result = pl.retrieve(client, _query(), config=rc.RetrievalConfig())  # type: ignore[arg-type]

    assert result.acl_dropped == 2
    assert result.chunks == ()


def test_the_counts_report_the_raw_recall_before_filtering() -> None:
    """`dense_hits` / `sparse_hits` 是索引**返回**的行数，用于事后判断召回质量。"""
    client = SearchStub(
        dense=[search_hit(1), search_hit(2)], sparse=[search_hit(2), search_hit(3), search_hit(4)]
    )

    result = pl.retrieve(client, _query(), config=rc.RetrievalConfig())  # type: ignore[arg-type]

    assert (result.dense_hits, result.sparse_hits) == (2, 3)
    assert result.fused_candidates == 4


def test_the_vector_dimension_is_checked_before_the_rpc() -> None:
    """维度不符 = 用错了 embedding 模型，向量不会报错、只会静默给出无意义的排序。"""
    client = SearchStub()
    cfg = rc.RetrievalConfig(expected_vector_dim=8)

    with pytest.raises(IndexShapeError, match="维度"):
        pl.retrieve(client, _query(vector=(0.1, 0.2, 0.3)), config=cfg)  # type: ignore[arg-type]

    assert client.calls == []


def test_the_embedding_space_is_pinned_when_configured() -> None:
    """全系统只有一套向量口径；不带这一条，旧模型的向量会混进结果且排序看起来正常。"""
    client = SearchStub()

    pl.retrieve(client, _query(), config=rc.RetrievalConfig(embedding_model="qwen-emb"))  # type: ignore[arg-type]

    assert 'embedding_model == "qwen-emb"' in str(client.kwargs[0]["filter"])


def test_an_unpinned_model_name_leaves_the_clause_out() -> None:
    client = SearchStub()

    pl.retrieve(client, _query(), config=rc.RetrievalConfig(embedding_model=""))  # type: ignore[arg-type]

    assert "embedding_model" not in str(client.kwargs[0]["filter"])


def test_the_kb_scope_and_exclusions_reach_both_paths() -> None:
    client = SearchStub()

    pl.retrieve(
        client,
        _query(kb_ids=(4, 5), exclude_document_ids=(9,)),
        config=rc.RetrievalConfig(),  # type: ignore[arg-type]
    )

    expressions = [str(call["filter"]) for call in client.kwargs]
    assert expressions[0] == expressions[1]
    assert "kb_id in [4, 5]" in expressions[0]
    assert "document_id not in [9]" in expressions[0]


def test_the_result_is_deterministic_across_two_identical_calls() -> None:
    client = SearchStub(dense=[search_hit(3), search_hit(1)], sparse=[search_hit(1), search_hit(3)])

    first = pl.retrieve(client, _query(), config=rc.RetrievalConfig())  # type: ignore[arg-type]
    second = pl.retrieve(client, _query(), config=rc.RetrievalConfig())  # type: ignore[arg-type]

    assert [chunk.chunk_id for chunk in first.chunks] == [chunk.chunk_id for chunk in second.chunks]


def test_the_per_path_ranks_are_kept_on_the_answer_for_evaluation() -> None:
    """P5 的评测要问「重排把哪条从第几挪到第几」，rank 只在这一层拿得到。"""
    client = SearchStub(dense=[search_hit(1), search_hit(2)], sparse=[search_hit(2), search_hit(1)])

    result = pl.retrieve(client, _query(), config=rc.RetrievalConfig())  # type: ignore[arg-type]

    by_id = {chunk.chunk_id: chunk for chunk in result.chunks}
    assert (by_id[1].dense_rank, by_id[1].sparse_rank) == (1, 2)
    assert (by_id[2].dense_rank, by_id[2].sparse_rank) == (2, 1)


def test_an_empty_index_answer_is_an_empty_result_not_an_error() -> None:
    client = SearchStub()

    result = pl.retrieve(client, _query(), config=rc.RetrievalConfig())  # type: ignore[arg-type]

    assert result.chunks == ()
    assert result.degraded == ()
    assert (result.dense_hits, result.sparse_hits, result.fused_candidates) == (0, 0, 0)


def test_a_dirty_principal_ref_is_refused_before_any_rpc() -> None:
    """`visibility_expression` 对脏串抛 ValueError（拼表达式的安全边界）。

    裸 ValueError 会变成 500 internal_error，看不出「是入参不合法」，
    所以值对象先按 `acl.parse_principal_ref` 的口径拒掉。
    """
    client = SearchStub(dense=[search_hit(1)])

    with pytest.raises(PermissionDeniedError, match="主体"):
        pl.retrieve(
            client, _query(principal_refs=("department:3 or 1=1",)), config=rc.RetrievalConfig()
        )  # type: ignore[arg-type]

    assert client.calls == []


def test_retrieve_does_not_mutate_the_query_or_repeat_itself() -> None:
    """同一份入参跑两次必须给出同一答案，且查询对象一个字段都不动。"""
    query = _query()
    before = (query.text, query.vector, query.principal_refs, query.kb_ids)
    client = SearchStub(dense=[search_hit(2), search_hit(1)], sparse=[search_hit(1)])

    first = pl.retrieve(client, query, config=rc.RetrievalConfig())  # type: ignore[arg-type]
    second = pl.retrieve(client, query, config=rc.RetrievalConfig())  # type: ignore[arg-type]

    assert (query.text, query.vector, query.principal_refs, query.kb_ids) == before
    assert [chunk.chunk_id for chunk in first.chunks] == [chunk.chunk_id for chunk in second.chunks]


def test_the_result_hands_back_the_visibility_the_pipeline_computed() -> None:
    """`visibility` 必须是 `_visibility_of` 的那一份，不是返回处又拼的一次。

    比对基准取 `query.to_visibility(embedding_model=config.embedding_model or None)`——
    与内部同一个调用形状。写错「钉哪个模型」时两边就分叉，而下游 `load_citations`
    拿着交出的那份查引用：分叉的方向是引用整批查不到，且全程零报错。
    """
    client = SearchStub(dense=[search_hit(1)], sparse=[search_hit(2)])
    query = _query()
    cfg = rc.RetrievalConfig(embedding_model="qwen-emb")

    result = pl.retrieve(client, query, config=cfg)  # type: ignore[arg-type]

    expected = query.to_visibility(embedding_model=cfg.embedding_model or None)
    handed = result.visibility
    assert handed == expected
    # 逐字段与**字面量**比：上面那条全字段相等已经蕴含「与 query 的字段相等」，
    # 拿 handed 的一个字段去比 expected 的同一个字段不可能失败（恒真断言）
    assert (handed.tenant_id, handed.embedding_model) == (7, "qwen-emb")
    assert handed.principal_refs == ("department:3", "everyone:*")


def test_the_handed_back_visibility_is_the_predicate_that_ran() -> None:
    """交出的约束与真发出去的表达式必须自洽——否则「引用回查用的谓词」没人验过。"""
    client = SearchStub(dense=[search_hit(1)], sparse=[search_hit(2)])

    result = pl.retrieve(
        client, _query(kb_ids=(4,)), config=rc.RetrievalConfig(embedding_model="qwen-emb")
    )  # type: ignore[arg-type]

    expressions = [str(call["filter"]) for call in client.kwargs]
    assert expressions[0] == expressions[1]
    for ref in result.visibility.principal_refs:
        assert ref in expressions[0]
    assert "kb_id in [4]" in expressions[0]


def test_a_sparse_only_fallback_does_not_loosen_the_handed_visibility() -> None:
    """降级改的是「哪一路出力」，不是「谁能看见」。"""
    client = SearchStub(sparse=[search_hit(4)])

    result = pl.retrieve(
        client, _query(vector=()), config=rc.RetrievalConfig(embedding_model="qwen-emb")
    )  # type: ignore[arg-type]

    assert result.visibility.embedding_model == "qwen-emb"
    assert DegradedReason.DENSE_UNAVAILABLE in result.degraded


# ---------------------------------------------------------------------------
# 消融列（P8 第三轮 格 2）
#
# 消融表的立意是「同一份查询、四段链路各量一次」。所以这一族钉的**不是**「retrieve 还能不能跑」，
# 而是三件更容易写歪的事：只跑该跑的那一路、没跑的那一路不许顶替成空读数、四列的**截断**一致
# （不截的那一列赢在条数上，量的就不是排序而是宽度）。


def _staged(**overrides: object) -> rc.RetrievalConfig:
    payload: dict[str, object] = {
        "candidate_width": 6,
        "rerank_top_n": 3,
        "hnsw_ef_search": 8,
    }
    payload.update(overrides)
    return rc.RetrievalConfig(**payload)  # type: ignore[arg-type]


def test_the_stage_names_are_the_ablation_column_labels() -> None:
    """值串就是报告表头那一列。与读侧的字符串表对拍，**不 import 读侧**（分层方向是读侧在下）。"""
    assert [stage.value for stage in pl.STAGES] == ["dense", "sparse", "fused", "reranked"]
    assert pl.RetrievalStage.RERANKED.value == "reranked"


def test_the_stage_order_is_chain_order_so_deltas_read_as_gains() -> None:
    """表倒着排会把「融合带来多少」读成「融合掉了多少」，次序必须是链路次序。"""
    assert pl.STAGES == (
        pl.RetrievalStage.DENSE,
        pl.RetrievalStage.SPARSE,
        pl.RetrievalStage.FUSED,
        pl.RetrievalStage.RERANKED,
    )


def test_the_dense_column_sends_only_the_dense_rpc() -> None:
    client = SearchStub(dense=[search_hit(1)], sparse=[search_hit(2)])

    result = pl.retrieve_staged(client, _query(), stage=pl.RetrievalStage.DENSE, config=_staged())  # type: ignore[arg-type]

    assert client.calls == [vs.DENSE_FIELD]
    assert [chunk.chunk_id for chunk in result.chunks] == [1]
    assert result.stage is pl.RetrievalStage.DENSE


def test_the_sparse_column_sends_only_the_sparse_rpc_and_never_touches_the_reranker() -> None:
    client = SearchStub(dense=[search_hit(1)], sparse=[search_hit(2)])
    reranker = _StubReranker()

    result = pl.retrieve_staged(
        client,
        _query(),
        stage=pl.RetrievalStage.SPARSE,
        config=_staged(),
        reranker=reranker,
    )  # type: ignore[arg-type]

    assert client.calls == [vs.SPARSE_FIELD]
    assert reranker.documents == ()
    assert [chunk.chunk_id for chunk in result.chunks] == [2]


def test_the_fused_column_fuses_but_never_asks_the_reranker() -> None:
    """这一列量的是 RRF。让恒等重排过一遍再交出去，那一列就与 reranked 逐字相同而没人会察觉。"""
    client = SearchStub(dense=[search_hit(1), search_hit(2)], sparse=[search_hit(3)])
    reranker = _StubReranker()

    result = pl.retrieve_staged(
        client,
        _query(),
        stage=pl.RetrievalStage.FUSED,
        config=_staged(rerank_top_n=2),
        reranker=reranker,
    )  # type: ignore[arg-type]

    assert client.calls == [vs.DENSE_FIELD, vs.SPARSE_FIELD]
    assert reranker.documents == ()
    assert result.fused_candidates == 3
    assert len(result.chunks) == 2
    assert all(chunk.source is RankSource.FUSED for chunk in result.chunks)


def test_every_column_is_cut_to_the_same_final_count() -> None:
    """不截的那一列交付更多行，于是「这一列更好」可能只是「这一列更长」。"""
    client = SearchStub(dense=[search_hit(index) for index in range(1, 7)])

    for stage in pl.STAGES:
        result = pl.retrieve_staged(client, _query(), stage=stage, config=_staged())  # type: ignore[arg-type]
        assert len(result.chunks) <= 3, f"{stage} 列没截到 rerank_top_n"


def test_an_untouched_path_reports_zero_because_it_was_not_run() -> None:
    """单路列里另一路是 0，而 0 的含义是「没跑」不是「跑了没召回」——区分它看 `stage`。"""
    client = SearchStub(dense=[search_hit(1)], sparse=[search_hit(2), search_hit(3)])

    dense = pl.retrieve_staged(client, _query(), stage=pl.RetrievalStage.DENSE, config=_staged())  # type: ignore[arg-type]
    sparse = pl.retrieve_staged(client, _query(), stage=pl.RetrievalStage.SPARSE, config=_staged())  # type: ignore[arg-type]

    assert (dense.dense_hits, dense.sparse_hits, dense.fused_candidates) == (1, 0, 0)
    assert (sparse.dense_hits, sparse.sparse_hits, sparse.fused_candidates) == (0, 2, 0)
    # `RankSource` 不扩成员（前端契约钉着），所以单路列的 source 只说「没被重排」。
    # 认列**只认 stage**——这条断言钉的就是「别拿 source 去推列」这件事。
    assert all(chunk.source is RankSource.FUSED for chunk in dense.chunks)


def test_a_single_path_column_refuses_to_report_an_absent_path_as_an_empty_one() -> None:
    """该路挂了还交空集，就是把「索引坏了」写成「这条问句召回为 0」（pipeline 立意同一条）。"""
    client = SearchStub(dense=RetrievalUnavailableError("稠密挂了"))

    with pytest.raises(RetrievalUnavailableError, match="dense"):
        pl.retrieve_staged(client, _query(), stage=pl.RetrievalStage.DENSE, config=_staged())  # type: ignore[arg-type]


def test_a_vectorless_query_cannot_fill_the_dense_column() -> None:
    """没向量时稠密路**没跑**（`ran=False`），它不是「跑成零行」。列必须拒收这种错位。"""
    client = SearchStub(sparse=[search_hit(4)])

    with pytest.raises(RetrievalUnavailableError, match="dense"):
        pl.retrieve_staged(
            client, _query(vector=()), stage=pl.RetrievalStage.DENSE, config=_staged()
        )  # type: ignore[arg-type]

    assert client.calls == []


def test_a_single_path_column_still_reports_the_acl_cut() -> None:
    client = SearchStub(dense=[search_hit(1), search_hit(2, principals=("department:99",))])

    result = pl.retrieve_staged(client, _query(), stage=pl.RetrievalStage.DENSE, config=_staged())  # type: ignore[arg-type]

    assert result.acl_dropped == 1
    assert result.degraded == (DegradedReason.ACL_DROPPED,)


def test_a_single_path_column_carries_no_rerank_or_fusion_code() -> None:
    """刻意不传重排器时也不许发 `RERANK_UNAVAILABLE`：那是「这一步没在列里」不是「这一步坏了」，
    而判定表把任何降级码都读成「这一格换了尺子」。"""
    client = SearchStub(dense=[search_hit(1)], sparse=[search_hit(2)])

    for stage in (pl.RetrievalStage.DENSE, pl.RetrievalStage.SPARSE, pl.RetrievalStage.FUSED):
        result = pl.retrieve_staged(client, _query(), stage=stage, config=_staged())  # type: ignore[arg-type]
        assert DegradedReason.RERANK_UNAVAILABLE not in result.degraded, stage


def test_retrieve_is_the_reranked_column_and_nothing_else() -> None:
    """生产入口与消融表的最后一列必须是同一个函数——另写一份就是把口径分叉成两处。"""
    plain = SearchStub(dense=[search_hit(2), search_hit(1)], sparse=[search_hit(3)])
    staged = SearchStub(dense=[search_hit(2), search_hit(1)], sparse=[search_hit(3)])
    reranker = _StubReranker()

    first = pl.retrieve(plain, _query(), config=_staged(), reranker=reranker)  # type: ignore[arg-type]
    second = pl.retrieve_staged(
        staged,
        _query(),
        stage=pl.RetrievalStage.RERANKED,
        config=_staged(),
        reranker=_StubReranker(),
    )  # type: ignore[arg-type]

    assert first.chunks == second.chunks
    assert first.degraded == second.degraded
    assert (first.dense_hits, first.sparse_hits, first.fused_candidates) == (
        second.dense_hits,
        second.sparse_hits,
        second.fused_candidates,
    )
    assert first.stage is pl.RetrievalStage.RERANKED
    assert second.stage is pl.RetrievalStage.RERANKED


def test_the_reranked_column_is_the_only_one_the_reranker_may_rewrite() -> None:
    client = SearchStub(dense=[search_hit(1), search_hit(2)], sparse=[search_hit(3)])

    fused = pl.retrieve_staged(
        client,
        _query(),
        stage=pl.RetrievalStage.FUSED,
        config=_staged(),
        reranker=_StubReranker(),
    )  # type: ignore[arg-type]
    ranked = pl.retrieve_staged(
        client,
        _query(),
        stage=pl.RetrievalStage.RERANKED,
        config=_staged(),
        reranker=_StubReranker(),
    )  # type: ignore[arg-type]

    assert all(chunk.source is RankSource.FUSED for chunk in fused.chunks)
    assert all(chunk.source is RankSource.RERANKED for chunk in ranked.chunks)


def test_the_vector_dimension_check_runs_on_every_column() -> None:
    """消融不是放松校验的理由：维度错了的四列一起变成无意义的排序。"""
    client = SearchStub(dense=[search_hit(1)])
    cfg = rc.RetrievalConfig(expected_vector_dim=8)

    for stage in pl.STAGES:
        with pytest.raises(IndexShapeError, match="维度"):
            pl.retrieve_staged(client, _query(vector=(0.1, 0.2)), stage=stage, config=cfg)  # type: ignore[arg-type]

    assert client.calls == []


def test_the_hit_row_carries_the_identity_the_citation_gate_needs() -> None:
    """引用回查要用 chunk_id / document_id / version_id / text_sha256，缺一就得再问一次索引。"""
    client = SearchStub(dense=[search_hit(6)])

    result = pl.retrieve(client, _query(), config=rc.RetrievalConfig())  # type: ignore[arg-type]

    chunk: RetrievedChunk = result.chunks[0]
    assert (chunk.chunk_id, chunk.document_id, chunk.version_id, chunk.ordinal) == (6, 11, 21, 6)
    assert chunk.text_sha256 == "6" * 64
