"""重排是**可选增强**，它的缺席与失效都必须是降级而不是错误。

三条口径写在这里：

1. 重排在 ACL 二次过滤**之后**、在候选全集**之上**跑。截到 top_n 再重排等于让模型
   只在最窄的一格里挑，混合检索的收益直接作废；把未授权正文发给模型则是泄漏。
2. 重排返回的是**下标**，下标越界/重复/非数值都说明返回与我们给的列表不是一个快照。
   此时唯一诚实的动作是退回融合序并留痕，而不是丢掉那几条或按可信处理。
3. 重排分与 RRF 分不是一个量纲，**不做混排**：未被重排提到的候选不会被补进结果，
   否则一次补位就让「分数更高的那条排在后面」变得可能。
"""

from __future__ import annotations

import pytest

from kb.services.retrieval.errors import RetrievalConfigError
from kb.services.retrieval.query import DegradedReason, RankSource, RetrievedChunk
from kb.services.retrieval.rerank import RerankHit, rerank_visible


def _chunk(chunk_id: int, text: str = "") -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=chunk_id,
        text=text or f"正文{chunk_id}",
        dense_rank=chunk_id,
        rrf_score=1 / (60 + chunk_id),
        final_score=1 / (60 + chunk_id),
    )


def _candidates(count: int = 4) -> tuple[RetrievedChunk, ...]:
    return tuple(_chunk(rank) for rank in range(1, count + 1))


class _StubReranker:
    def __init__(self, hits: list[RerankHit] | Exception) -> None:
        self.hits = hits
        self.calls: list[dict[str, object]] = []

    def rerank(
        self, *, query: str, documents: tuple[str, ...], top_n: int
    ) -> tuple[RerankHit, ...]:
        self.calls.append({"query": query, "documents": documents, "top_n": top_n})
        if isinstance(self.hits, Exception):
            raise self.hits
        return tuple(self.hits)


def test_hits_are_reordered_and_scored_by_the_reranker() -> None:
    """重排器说 3 最好，那 3 就是第一，且 final_score 换成重排分。"""
    reranker = _StubReranker([RerankHit(index=2, score=0.9), RerankHit(index=0, score=0.4)])

    outcome = rerank_visible(_candidates(), query_text="差旅", reranker=reranker, top_n=2)

    assert [chunk.chunk_id for chunk in outcome.chunks] == [3, 1]
    assert outcome.chunks[0].final_score == pytest.approx(0.9)
    assert all(chunk.source is RankSource.RERANKED for chunk in outcome.chunks)
    # 融合分留痕：事后要能复现「重排把它挪了几位」。3 号候选的融合分是 1/(60+3)
    assert outcome.chunks[0].rrf_score == pytest.approx(1 / 63)


def test_the_reranker_sees_every_candidate_and_in_candidate_order() -> None:
    """送给模型的正文顺序就是候选顺序，下标才有意义；截到 top_n 再重排是错的。"""
    candidates = _candidates(6)
    reranker = _StubReranker([RerankHit(index=0, score=0.5)])

    rerank_visible(candidates, query_text="差旅报销", reranker=reranker, top_n=2)

    call = reranker.calls[0]
    assert call["documents"] == tuple(chunk.text for chunk in candidates)
    assert call["top_n"] == 6, "模型侧的返回上限是候选宽度，最终条数由本层裁"
    assert call["query"] == "差旅报销"


def test_the_result_is_cut_to_top_n_after_reranking() -> None:
    reranker = _StubReranker([RerankHit(index=i, score=1.0 - i / 10) for i in range(4)])

    outcome = rerank_visible(_candidates(4), query_text="差旅", reranker=reranker, top_n=2)

    assert len(outcome.chunks) == 2


def test_unrequested_candidates_are_not_padded_back_in() -> None:
    """模型只回了 1 条，结果就是 1 条。补位会把未评分的块塞进引用，
    而它与已评分那几条不在同一量纲上，比较无从谈起。
    """
    reranker = _StubReranker([RerankHit(index=3, score=0.2)])

    outcome = rerank_visible(_candidates(4), query_text="差旅", reranker=reranker, top_n=4)

    assert [chunk.chunk_id for chunk in outcome.chunks] == [4]
    assert DegradedReason.RERANK_TRIMMED in outcome.degraded


def test_an_out_of_range_index_makes_the_whole_response_untrusted() -> None:
    """越界下标说明返回的不是我们给的那份列表：照单收下会把某条的分数安到别条头上。"""
    candidates = _candidates(3)
    reranker = _StubReranker([RerankHit(index=2, score=0.9), RerankHit(index=7, score=0.1)])

    outcome = rerank_visible(candidates, query_text="差旅", reranker=reranker, top_n=3)

    assert [chunk.chunk_id for chunk in outcome.chunks] == [1, 2, 3], "必须保持融合序"
    assert all(chunk.source is RankSource.FUSED for chunk in outcome.chunks)
    assert DegradedReason.RERANK_UNTRUSTED in outcome.degraded


def test_a_duplicated_index_is_equally_untrusted() -> None:
    reranker = _StubReranker([RerankHit(index=1, score=0.9), RerankHit(index=1, score=0.8)])

    outcome = rerank_visible(_candidates(3), query_text="差旅", reranker=reranker, top_n=3)

    assert DegradedReason.RERANK_UNTRUSTED in outcome.degraded
    assert [chunk.chunk_id for chunk in outcome.chunks] == [1, 2, 3]


def test_a_negative_index_is_untrusted_rather_than_python_wrapping() -> None:
    """`seq[-1]` 在 Python 里合法，越界判定必须在取值**之前**做，否则它悄悄指向最后一条。"""
    reranker = _StubReranker([RerankHit(index=-1, score=0.9)])

    outcome = rerank_visible(_candidates(3), query_text="差旅", reranker=reranker, top_n=3)

    assert DegradedReason.RERANK_UNTRUSTED in outcome.degraded
    assert outcome.chunks[0].chunk_id == 1


def test_a_boolean_index_is_untrusted() -> None:
    """`isinstance(True, int)` 为真，所以类型判定不能只靠 isinstance。"""
    reranker = _StubReranker([RerankHit(index=True, score=0.9)])  # type: ignore[arg-type]

    outcome = rerank_visible(_candidates(3), query_text="差旅", reranker=reranker, top_n=3)

    assert DegradedReason.RERANK_UNTRUSTED in outcome.degraded


def test_a_non_finite_score_is_untrusted() -> None:
    """NaN 不会让排序报错，只会让「按 final_score 再排一次」的结果随机漂移。"""
    reranker = _StubReranker([RerankHit(index=0, score=float("nan"))])

    outcome = rerank_visible(_candidates(3), query_text="差旅", reranker=reranker, top_n=3)

    assert DegradedReason.RERANK_UNTRUSTED in outcome.degraded


def test_a_reranker_failure_degrades_to_the_fused_order() -> None:
    """模型挂了不该让检索整体失败：融合序本身就是可用结果，前提是**留痕**。"""
    reranker = _StubReranker(RuntimeError("dashscope 429"))

    outcome = rerank_visible(_candidates(3), query_text="差旅", reranker=reranker, top_n=2)

    assert [chunk.chunk_id for chunk in outcome.chunks] == [1, 2]
    assert DegradedReason.RERANK_FAILED in outcome.degraded


def test_a_missing_reranker_keeps_the_fused_order_and_says_so() -> None:
    """没有重排器是合法配置（档位未配 rerank_model），但静默降级等于骗下游。"""
    outcome = rerank_visible(_candidates(3), query_text="差旅", reranker=None, top_n=2)

    assert [chunk.chunk_id for chunk in outcome.chunks] == [1, 2]
    assert all(chunk.source is RankSource.FUSED for chunk in outcome.chunks)
    assert outcome.degraded == (DegradedReason.RERANK_UNAVAILABLE,)
    assert outcome.chunks[0].final_score == pytest.approx(outcome.chunks[0].rrf_score)


def test_no_call_is_made_when_there_is_nothing_to_rerank() -> None:
    """空候选集发一次 RPC 只会拿到一个无意义的错误，白等一个往返。"""
    reranker = _StubReranker(AssertionError("不该被调用"))  # type: ignore[arg-type]

    outcome = rerank_visible((), query_text="差旅", reranker=reranker, top_n=3)

    assert outcome.chunks == ()
    assert reranker.calls == []


def test_a_non_positive_top_n_is_a_config_error() -> None:
    with pytest.raises(RetrievalConfigError, match="rerank_top_n"):
        rerank_visible(_candidates(2), query_text="差旅", reranker=None, top_n=0)


def test_the_identity_fields_survive_reranking() -> None:
    """重排只改次序与分数，不动行身份：引用与后续复核都要用它。"""
    source = RetrievedChunk(
        chunk_id=9,
        text="差旅报销需提供发票原件",
        dense_rank=2,
        sparse_rank=1,
        rrf_score=0.03,
        final_score=0.03,
        principals=("department:3",),
        document_id=11,
        version_id=21,
        ordinal=4,
        text_sha256="9" * 64,
    )
    reranker = _StubReranker([RerankHit(index=0, score=0.7)])

    outcome = rerank_visible((source,), query_text="差旅", reranker=reranker, top_n=1)

    kept = outcome.chunks[0]
    assert kept.chunk_id == 9
    assert kept.text_sha256 == "9" * 64
    assert kept.principals == ("department:3",)
    assert (kept.dense_rank, kept.sparse_rank) == (2, 1)
    assert (kept.document_id, kept.version_id, kept.ordinal) == (11, 21, 4)


def test_the_input_tuple_is_not_mutated() -> None:
    """不可变性：重排返回新元组，调用方手里的候选集不受影响。"""
    candidates = _candidates(3)
    reranker = _StubReranker([RerankHit(index=2, score=0.9)])

    rerank_visible(candidates, query_text="差旅", reranker=reranker, top_n=3)

    assert [chunk.chunk_id for chunk in candidates] == [1, 2, 3]
    assert candidates[0].final_score == pytest.approx(1 / 61)
