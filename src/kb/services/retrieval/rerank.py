"""重排是**可选增强**：它的缺席、失败与返回不可信都必须是降级，不是错误。

四条口径（前三条对齐 `tests/test_retrieval_rerank.py`，第四条对齐 `tests/test_llm_rerank.py`）：

1. 重排在 ACL 二次过滤**之后**、在候选**全集**之上跑。截到 top_n 再重排等于让模型只在最窄
   的一格里挑，混合检索的收益直接作废；把未授权正文发给模型则是泄漏。
   因此本函数收到的 `candidates` 必须已经是过滤过的——那是 `pipeline` 的职责。
2. 模型返回的是**下标**。下标越界 / 重复 / 布尔 / 非数值、分值非有限，都说明它回的不是
   我们给的那份快照。唯一诚实的动作是整份作废、退回融合序并留痕（`RERANK_UNTRUSTED`），
   而不是丢掉那几条或按可信处理——照单收下会把某条的分安到别条头上。
3. 重排分与 RRF 分不是一个量纲，**不做混排**：未被重排提到的候选不补位。补一条就让
   「分数更高的排在后面」成为可能，而那正是引用要解释的东西。缺的就是缺的，
   条数变少由 `RERANK_TRIMMED` 说出去。
4. **零条判决走不到本层的 `RERANK_TRIMMED`。** 「200 但一条评分都没回」是上游故障，由
   `kb.llm.rerank.BailianReranker` 在重试环**外**抛 `RerankResponseError`，在这里折成
   `RERANK_FAILED` + 融合序。`RERANK_TRIMMED` 只描述「模型回了，但比 `top_n` 少」——
   两者混成一个码，处置人就会被指向知识库内容而不是上游健康度。

异常处理口径：这里 `except Exception` 是**有意的**——重排失败不该让整个检索失败，
融合序本身就是可用结果。但它不是静默吞掉：降级码必须进 `degraded`，`BaseException`
（KeyboardInterrupt 等）照常冒。调用点不得再把这段 try/except 抄一遍。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Protocol

from kb.llm.rerank import RerankHit

from .errors import RetrievalConfigError
from .query import DegradedReason, RankSource

if TYPE_CHECKING:
    from collections.abc import Sequence

    from .query import RetrievedChunk

# `RerankHit` 的**定义**在 `kb.llm.rerank`，这里 re-export。理由是层次而不是口味：
# `llm/` 从不 import `services/`，而「模型回了下标 + 分值」是供应商说的话。本层保留的是
# **信任判定**（`_response_is_trusted`）——那是「这批下标能不能信」，属排序口径。
# 两套同名类在 mypy 之外不会让任何测试变红（构造参数一模一样），所以同一性由
# `tests/test_llm_rerank.py::test_the_hit_type_is_shared_with_the_retrieval_layer` 钉住。


class Reranker(Protocol):
    """重排器的最小接口（鸭子类型，与 `chunking.from_settings` 同一口径）。

    `top_n` 传给模型的是**候选数**而不是最终条数：模型侧多排几条不要紧，
    本层再裁，反过来（先裁再排）就不可逆。

    生产实现是 `kb.llm.rerank.BailianReranker`；本协议**刻意只有一份**——
    在 `llm/` 里再写一个同形状的 Protocol 只为了让那边「看起来自洽」，
    两个名字迟早漂移（加一个参数只改一处，mypy 还是绿的）。
    """

    def rerank(
        self, *, query: str, documents: tuple[str, ...], top_n: int
    ) -> Sequence[RerankHit]: ...


@dataclass(frozen=True)
class RerankOutcome:
    chunks: tuple[RetrievedChunk, ...]
    degraded: tuple[DegradedReason, ...] = field(default=())


def _response_is_trusted(hits: Sequence[RerankHit], size: int) -> bool:
    """整份响应的可信判定：下标合法且不重复、分值有限。

    下标必须是真 int 且落在 `[0, size)`。`isinstance(True, int)` 为真，所以布尔要单独排除；
    越界判定必须在取值**之前**做，否则 `seq[-1]` 在 Python 里合法并悄悄指向最后一条。
    """
    seen: set[int] = set()
    for hit in hits:
        index = hit.index
        if isinstance(index, bool) or not isinstance(index, int):
            return False
        if not 0 <= index < size:
            return False
        if index in seen:
            return False  # 重复下标意味着返回的不是我们给的那份快照
        seen.add(index)
        if not math.isfinite(hit.score):
            return False  # NaN 不报错，只会让「再按 final_score 排一次」随机漂移
    return True


def _fallback(
    candidates: Sequence[RetrievedChunk], top_n: int, reason: DegradedReason
) -> RerankOutcome:
    """退回融合序：次序即入参次序（融合已是确定序），只做截断，不动分数与来源。"""
    kept = tuple(replace(chunk, source=RankSource.FUSED) for chunk in candidates[:top_n])
    return RerankOutcome(chunks=kept, degraded=(reason,))


def rerank_visible(
    candidates: Sequence[RetrievedChunk],
    *,
    query_text: str,
    reranker: Reranker | None,
    top_n: int,
) -> RerankOutcome:
    """在已授权的候选全集上跑重排，裁到 `top_n`，并把口径变化留痕。"""
    if top_n <= 0:
        raise RetrievalConfigError(f"rerank_top_n 必须为正整数，收到 {top_n}")
    if not candidates:
        # 空候选集发一次 RPC 只会拿到一个无意义的错误，白等一个往返
        return RerankOutcome(chunks=(), degraded=())
    if reranker is None:
        return _fallback(candidates, top_n, DegradedReason.RERANK_UNAVAILABLE)

    documents = tuple(chunk.text for chunk in candidates)
    try:
        hits = tuple(reranker.rerank(query=query_text, documents=documents, top_n=len(candidates)))
    except Exception:
        return _fallback(candidates, top_n, DegradedReason.RERANK_FAILED)

    if not _response_is_trusted(hits, len(candidates)):
        return _fallback(candidates, top_n, DegradedReason.RERANK_UNTRUSTED)

    # 同分按原候选位置破并列，跨进程稳定；正常情况下模型已是降序，这次排序是幂等的
    ordered = sorted(
        enumerate(hits),
        key=lambda pair: (-pair[1].score, pair[0]),
    )
    kept = tuple(
        replace(
            candidates[hit.index],
            final_score=hit.score,
            source=RankSource.RERANKED,
        )
        for _position, hit in ordered[:top_n]
    )
    degraded: list[DegradedReason] = []
    if len(kept) < min(top_n, len(candidates)):
        degraded.append(DegradedReason.RERANK_TRIMMED)
    return RerankOutcome(chunks=kept, degraded=tuple(degraded))


__all__ = ["RerankHit", "RerankOutcome", "Reranker", "rerank_visible"]
