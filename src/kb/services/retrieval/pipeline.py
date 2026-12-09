"""检索链路的编排：双路召回 → ACL 二次过滤 → RRF → 重排 → 截断。

**本轮边界**：只做 retrieval。这里没有 LLM 调用、没有 prompt 拼装、没有引用正文的装配
（那是 `services/generation` 与 `citations` 的事）。`retrieve` 的产出是「带来源标记的候选」，
下游拿到的每一条都能回答三件事：为什么在它前面（`dense_rank` / `sparse_rank` / `rrf_score`）、
次序是谁定的（`source`）、答案口径有没有变（`degraded`）。

一条会被人改错的口径：**两路都挂才报错，只挂一路就降级**。双路全挂时返回空集等于让生成层
以为「知识库没有答案」而拒答——那是基础设施故障伪装成内容缺失，比 502 难查得多。单路挂掉时
BM25（或稠密）本身就是可用结果，前提是 `degraded` 里有码。

顺序也是口径，不是风格：
- ACL 第二道在 `search` 内部完成，**早于**融合与重排——越权正文不能进模型；
- 融合在候选全集上做，重排看到融合全集，`top_n` 截断**最后**发生；
  先截再排等于让模型只在最窄的一格里挑，混合检索的收益作废；
- 先稠密后稀疏：两次 RPC 不是同一快照，同一 chunk_id 的正文取**先问的那一路**（见 `fuse`）。

确定性：同一份入参跑两次给出同一次序。链路里没有 set 参与影响输出的遍历，
并列一律由 `chunk_id` 升序破（`fuse`），`dict` 只按插入序读。

依赖只有 Milvus 客户端与一个可选的重排器（协议注入），所以本函数在没有模型凭据、
没有数据库、没有 `.env` 的环境里就能跑与断言。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from kb.vectorstore.filters import ChunkVisibility

from .config import RetrievalConfig
from .errors import IndexShapeError, RetrievalUnavailableError
from .fuse import fuse
from .query import DegradedReason
from .rerank import Reranker, RerankOutcome, rerank_visible
from .search import RecallOutcome, dense_candidates, sparse_candidates

if TYPE_CHECKING:
    from .query import RetrievalQuery, RetrievedChunk

#: 维度校验的报错文案要点名两个可改的对象（查询向量 / 配置的期望维度），
#: 只说「维度不符」的报错无法运维——没人能判断是自己配错了还是 Embedding 服务换了模型。
_DIMENSION_HINT = "查询向量与索引语义空间维度不符"


@dataclass(frozen=True)
class RetrievalResult:
    """一次检索的完整留痕。计数分栏，合并成一个数就分不清故障与取舍。"""

    #: 本次检索实际生效的可见性约束。**下游回查引用必须复用这一份，不许自己再拼**：
    #: 索引侧 search 与 `load_citations` 的谓词吃的是同一个 `ChunkVisibility`，两处各造一份
    #: 「主体集 + embedding 模型」时，分叉的方向是「引用查不到」或「查到了不该看的」，
    #: 两边都不报错。交出它不是新增计算——那一份 `_visibility_of` 早就算好了。
    #:
    #: 必填而不是 `| None`：`retrieve` 永远产得出它，可选只会让每个消费点补一句
    #: 「None 怎么办」，而那种分支除了把漏传变成静默放行没有别的用处。
    visibility: ChunkVisibility
    chunks: tuple[RetrievedChunk, ...] = ()
    #: 索引**返回**的行数（ACL 之前），用于事后判断召回质量
    dense_hits: int = 0
    sparse_hits: int = 0
    #: 融合后的候选条数，也就是重排看到的输入规模
    fused_candidates: int = 0
    #: 表达式放行、结果侧被拦下的行数。非零即「索引侧表达式与服务端行为不一致」，要告警
    acl_dropped: int = 0
    degraded: tuple[DegradedReason, ...] = ()


def _visibility_of(query: RetrievalQuery, config: RetrievalConfig) -> ChunkVisibility:
    """可见性约束的唯一出口在这里，不在调用点。

    `embedding_model` 为空串表示**不钉**语义空间（迁移期/双写期的显式选择）；
    非空时必须钉住——不带这一条，旧模型的向量会混进结果且排序看起来完全正常。
    """
    return query.to_visibility(embedding_model=config.embedding_model or None)


def _check_vector_dim(query: RetrievalQuery, config: RetrievalConfig) -> None:
    """用错 embedding 模型的向量不报错，只会静默给出无意义的排序，所以必须在 RPC 之前拦。"""
    if not query.vector or config.expected_vector_dim <= 0:
        return
    if len(query.vector) != config.expected_vector_dim:
        raise IndexShapeError(
            _DIMENSION_HINT,
            detail={
                "vector_dim": len(query.vector),
                "expected_vector_dim": config.expected_vector_dim,
            },
        )


@dataclass(frozen=True)
class _PathRecall:
    """一路召回的完整账目。`ran` / `failed` 分开是「双路全挂才报错」这条规则的唯依据。"""

    candidates: tuple[RetrievedChunk, ...] = ()
    raw_hits: int = 0
    dropped: int = 0
    #: 本路是否被尝试过：稀疏-only 查询下稠密路没跑，不能算「挂了」
    ran: bool = False
    failed: bool = False

    @property
    def usable(self) -> bool:
        return self.ran and not self.failed


def _run(
    outcome: RecallOutcome,
) -> _PathRecall:
    return _PathRecall(
        candidates=outcome.candidates,
        raw_hits=outcome.raw_hits,
        dropped=outcome.dropped,
        ran=True,
        failed=False,
    )


def _recall_dense(
    client: object, query: RetrievalQuery, visibility: ChunkVisibility, config: RetrievalConfig
) -> _PathRecall:
    """只捕 `RetrievalUnavailableError`：那是「索引挂了」的形状。

    `IndexShapeError` 照常冒——返回形状看不懂时降级到另一路只会把故障藏得更深，
    而且另一路的返回走的是同一套解析代码，迟早也会炸。
    """
    if query.is_sparse_only:
        # 没有向量不是故障，是上游 Embedding 不可用；不发 RPC，由 degraded 说出口径变了
        return _PathRecall()
    try:
        outcome = dense_candidates(
            client,
            collection=config.collection,
            vector=query.vector,
            visibility=visibility,
            limit=config.candidate_width,
            ef_search=config.hnsw_ef_search,
        )
    except RetrievalUnavailableError:
        return _PathRecall(ran=True, failed=True)
    return _run(outcome)


def _recall_sparse(
    client: object, query: RetrievalQuery, visibility: ChunkVisibility, config: RetrievalConfig
) -> _PathRecall:
    try:
        outcome = sparse_candidates(
            client,
            collection=config.collection,
            text=query.text,
            visibility=visibility,
            limit=config.candidate_width,
        )
    except RetrievalUnavailableError:
        return _PathRecall(ran=True, failed=True)
    return _run(outcome)


def _recall_codes(
    dense: _PathRecall, sparse: _PathRecall, acl_dropped: int
) -> list[DegradedReason]:
    """降级码的**顺序固定**：召回路 → ACL，重排码之后追加。

    固定顺序不是洁癖：`degraded` 会进响应元数据，两次同因故障必须给出同一个元组。
    """
    codes: list[DegradedReason] = []
    # 只写 `not usable` 不写 `failed or not usable`：`usable` 已是 `ran and not failed`，
    # 前半句被后半句整个覆盖，留着会让后人以为「挂了」与「没跑」处置不同（它们相同）
    if not dense.usable:
        # 「没向量」与「稠密路挂了」对答案口径的影响相同：只有关键词一路在出力
        codes.append(DegradedReason.DENSE_UNAVAILABLE)
    if sparse.failed:
        codes.append(DegradedReason.SPARSE_UNAVAILABLE)
    if acl_dropped:
        codes.append(DegradedReason.ACL_DROPPED)
    return codes


def retrieve(
    client: object,
    query: RetrievalQuery,
    *,
    config: RetrievalConfig | None = None,
    reranker: Reranker | None = None,
) -> RetrievalResult:
    """跑完整条检索链路。不修改 `query`，不读 `Settings`，不发第二次冗余 RPC。"""
    cfg = config or RetrievalConfig()
    # 维度校验先于任何 RPC：一条注定无意义的排序不该先花掉两次往返
    _check_vector_dim(query, cfg)
    visibility = _visibility_of(query, cfg)

    dense = _recall_dense(client, query, visibility, cfg)
    sparse = _recall_sparse(client, query, visibility, cfg)
    acl_dropped = dense.dropped + sparse.dropped

    attempted = [path for path in (dense, sparse) if path.ran]
    if attempted and all(path.failed for path in attempted):
        # 双路全挂：报错，不返回空集。空集会被上游读成「库里没有这篇内容」并触发拒答。
        raise RetrievalUnavailableError(
            f"检索各路均不可用：{cfg.collection}",
            detail={"collection": cfg.collection, "attempted_paths": len(attempted)},
        )

    fused = fuse(dense.candidates, sparse.candidates, rrf_k=cfg.rrf_k)
    ranked: RerankOutcome = rerank_visible(
        fused, query_text=query.text, reranker=reranker, top_n=cfg.rerank_top_n
    )

    return RetrievalResult(
        visibility=visibility,
        chunks=ranked.chunks,
        dense_hits=dense.raw_hits,
        sparse_hits=sparse.raw_hits,
        fused_candidates=len(fused),
        acl_dropped=acl_dropped,
        degraded=(*_recall_codes(dense, sparse, acl_dropped), *ranked.degraded),
    )


__all__ = ["RetrievalResult", "retrieve"]
