"""倒数排名融合（RRF）：纯函数，只看两路的到达序号。

**为什么用序号而不是 distance**：实测 Lite 的 BM25 分值取负返回（-0.4921 排在 -0.4312
之前，且已经 best-first 排列），而稠密路是 COSINE 相似度（1.0 在前）。两路的「越大越好」
方向相反，任何按 distance 的统一重排都会把稀疏路整个倒过来。序号对两路都单调，所以只认序号
——这也是本层不按 distance 排序这条口径的落点。

**为什么在客户端算而不是交给 `hybrid_search(ranker=RRFRanker(k))`**：一是
`hybrid_search` 的顶层 `filter` 在 Lite 上被 `**kwargs` 静默吞掉（实测返回了不属于查询主体的
行），把 ACL 表达式放那里就是「越权召回且不报错」；二是同分次序索引侧未文档化，而本层的
确定性是有用例钉的（金标准指纹那一族）。因此链路走两次 `search` + 这里的纯函数融合。

不变式：
- 分数只由 `(chunk_id, dense_rank, sparse_rank, k)` 决定，与 dict 插入序无关；
- 并列按 `chunk_id` **升序**破（跨进程可复现的唯一保障）；
- 同一 chunk_id 在两路正文不同时取 **dense 侧**（先问的那一路），规则写死而非「谁先到算谁」；
- 入参元组不被修改，产出新对象（`dataclasses.replace`）。
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from .config import RRF_K
from .errors import RetrievalConfigError
from .query import RankSource

if TYPE_CHECKING:
    from collections.abc import Sequence

    from .query import RetrievedChunk


def _contribution(rank: int | None, k: int) -> float:
    """一路的贡献。rank 从 1 起，所以第一名是 `1/(k+1)` 而不是 `1/k`。"""
    if rank is None:
        return 0.0
    return 1.0 / (k + rank)


def fuse(
    dense: Sequence[RetrievedChunk],
    sparse: Sequence[RetrievedChunk],
    *,
    rrf_k: int = RRF_K,
) -> tuple[RetrievedChunk, ...]:
    """把两路候选融成一个确定次序的元组。

    两路都为空时返回空元组——那是「没查到」，是正常答案（生成层据此拒答），
    不是故障，所以这里不抛。索引侧真的调用失败要在 `search` 层抛 502。
    """
    if rrf_k <= 0:
        raise RetrievalConfigError(f"rrf_k 必须为正整数，收到 {rrf_k}")

    # dense 先遍历：同一 chunk_id 的正文/身份列取 dense 侧，规则与「先问哪一路」一致。
    # 但两路的 rank 必须都留下——只 setdefault 会让「两路都命中」退化成「只有稠密命中」，
    # 融合分少算一项，而那条恰恰是混合检索最该顶到前面的候选。
    merged: dict[int, RetrievedChunk] = {}
    for chunk in (*dense, *sparse):
        known = merged.get(chunk.chunk_id)
        if known is None:
            merged[chunk.chunk_id] = chunk
            continue
        merged[chunk.chunk_id] = replace(
            known,
            dense_rank=known.dense_rank if known.dense_rank is not None else chunk.dense_rank,
            sparse_rank=known.sparse_rank if known.sparse_rank is not None else chunk.sparse_rank,
        )

    scored: list[RetrievedChunk] = []
    for chunk in merged.values():
        dense_term = _contribution(chunk.dense_rank, rrf_k)
        sparse_term = _contribution(chunk.sparse_rank, rrf_k)
        # 相加顺序固定为「稠密项在前」：浮点加法满足交换律但同序更直白，
        # 也让「交换两路入参」的用例只能靠分数与 chunk_id 决定次序
        score = dense_term + sparse_term
        scored.append(
            replace(
                chunk,
                rrf_score=score,
                final_score=score,
                source=RankSource.FUSED,
            )
        )

    return tuple(sorted(scored, key=lambda item: (-item.rrf_score, item.chunk_id)))


__all__ = ["fuse"]
