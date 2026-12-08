"""RRF 融合的纯函数性质。

融合分一律取「列表内的到达序号」而不是 distance：实测 Lite 的 BM25 分值**取负**返回
（-0.4921 排在 -0.4312 之前），而稠密路是 COSINE（1.0 在前），两路方向相反，
按 distance 统一降序会把稀疏路整个倒过来。序号对两路都成立，所以只认序号。

并列必须可复现：pymilvus 的 `RRFRanker` 在本机实测会给出同分（1/61+1/62 与 1/62+1/61
完全相等）而不说明同分次序，所以本层按 chunk_id 升序钉住，`test_chunking_engine.py`
的金标准指纹同属这套确定性口径。
"""

from __future__ import annotations

import pytest

from kb.services.retrieval import config as rc
from kb.services.retrieval import fuse as fu
from kb.services.retrieval.errors import RetrievalConfigError
from kb.services.retrieval.query import RetrievedChunk


def _chunk(chunk_id: int, *, text: str = "", **kwargs: object) -> RetrievedChunk:
    return RetrievedChunk(chunk_id=chunk_id, text=text or f"正文{chunk_id}", **kwargs)  # type: ignore[arg-type]


def _dense(*ids: int) -> tuple[RetrievedChunk, ...]:
    return tuple(_chunk(chunk_id, dense_rank=rank) for rank, chunk_id in enumerate(ids, start=1))


def _sparse(*ids: int) -> tuple[RetrievedChunk, ...]:
    return tuple(_chunk(chunk_id, sparse_rank=rank) for rank, chunk_id in enumerate(ids, start=1))


def test_the_formula_is_the_reciprocal_rank_value_with_the_default_k() -> None:
    """rank 从 1 起、分母是 k + rank：单路第一名在 k=60 下是 1/61。"""
    fused = fu.fuse(_dense(1), ())

    assert fused[0].rrf_score == pytest.approx(1 / 61)
    assert fused[0].dense_rank == 1
    assert fused[0].sparse_rank is None


def test_rrf_k_is_honoured() -> None:
    fused = fu.fuse(_dense(1), (), rrf_k=10)

    assert fused[0].rrf_score == pytest.approx(1 / 11)


def test_a_chunk_recalled_by_both_lists_beats_either_alone() -> None:
    """这是混合检索存在的理由：两路都命中的那条应当顶到最前。"""
    fused = fu.fuse(_dense(1, 2), _sparse(2, 3))
    by_id = {chunk.chunk_id: chunk for chunk in fused}

    assert fused[0].chunk_id == 2
    assert by_id[2].rrf_score == pytest.approx(1 / 62 + 1 / 61)
    assert by_id[1].rrf_score == pytest.approx(1 / 61)


def test_ties_break_on_chunk_id_ascending_not_on_arrival_order() -> None:
    """同分（一路第一 vs 另一路第一）必须有确定次序：chunk_id 升序。"""
    fused = fu.fuse(_dense(9), _sparse(3))

    assert [chunk.chunk_id for chunk in fused] == [3, 9]
    assert fused[0].rrf_score == fused[1].rrf_score


def test_the_output_is_independent_of_which_list_is_enumerated_first() -> None:
    """确定性口径的正面证据：交换两路入参（正文相同，只有 rank 归属不同）后，
    输出的**次序**只由分数与 chunk_id 决定，不随内部 dict 的插入序漂移。
    """
    forward = fu.fuse(_dense(1, 4), _sparse(4, 1))
    both = fu.fuse(_dense(4, 1), _sparse(1, 4))

    assert [chunk.chunk_id for chunk in forward] == [1, 4]
    assert [chunk.chunk_id for chunk in both] == [1, 4], "同分并列应取 chunk_id 升序"


def test_the_dense_payload_wins_when_both_lists_disagree() -> None:
    """两次 RPC 不是一个快照：同一 chunk_id 在两路可能带着不同正文。
    取**先问的那一路（dense）**是写死的规则，不是「谁先到算谁」的竞态。
    """
    dense = (_chunk(1, text="稠密侧正文", dense_rank=1, text_sha256="a" * 64),)
    sparse = (_chunk(1, text="稀疏侧正文", sparse_rank=1, text_sha256="b" * 64),)

    fused = fu.fuse(dense, sparse)

    assert len(fused) == 1
    assert fused[0].text == "稠密侧正文"
    assert fused[0].text_sha256 == "a" * 64
    assert (fused[0].dense_rank, fused[0].sparse_rank) == (1, 1)


def test_the_sparse_only_candidate_keeps_its_own_payload() -> None:
    fused = fu.fuse(_dense(1), (_chunk(2, text="只有 BM25 召回", sparse_rank=1),))
    by_id = {chunk.chunk_id: chunk for chunk in fused}

    assert by_id[2].text == "只有 BM25 召回"
    assert by_id[2].dense_rank is None


def test_the_final_score_starts_equal_to_the_rrf_score() -> None:
    """重排缺席时 final_score 就是融合分：下游只需读一个数就能复现排序。"""
    fused = fu.fuse(_dense(1), _sparse(1))

    assert fused[0].final_score == fused[0].rrf_score


def test_both_lists_empty_yields_an_empty_tuple() -> None:
    assert fu.fuse((), ()) == ()


def test_a_non_positive_k_is_rejected() -> None:
    """k=0 时第一名得 1.0，那已经不是 RRF 而是另一种加权，必须拒而不是照算。"""
    with pytest.raises(RetrievalConfigError, match="rrf_k"):
        fu.fuse(_dense(1), (), rrf_k=0)


def test_the_default_k_is_the_module_constant() -> None:
    assert fu.fuse(_dense(1), ())[0].rrf_score == pytest.approx(1 / (rc.RRF_K + 1))


def test_the_pure_function_agrees_with_the_index_side_ranker() -> None:
    """与 `hybrid_search(RRFRanker(60))` 的分数同式（Lite 实测 0.03252247348…）。

    这里断言的是「本地融合与索引侧融合是同一个算法」，容差是因为返回分是 float32；
    同分次序索引侧未文档化，所以只比分数、不比次序。
    """
    expected = 1 / 61 + 1 / 62

    assert fu.fuse(_dense(3, 1, 2), _sparse(1, 3))[0].rrf_score == pytest.approx(expected, abs=1e-9)
