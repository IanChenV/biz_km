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

消融那一段（`retrieve_staged` + `RetrievalStage`）是给评测的入口，**生产不传它**：
「同一份查询、四段链路各量一次」只能在链路内部实现——在链路外面另写一份等于量了第二套检索，
而两套的差会先被读成「融合的收益」。它也不改变生产口径：`retrieve` 就是
`stage=RERANKED` 的那一次调用，末列与线上走的是同一个函数体。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from kb.vectorstore.filters import ChunkVisibility

from .config import RetrievalConfig
from .errors import IndexShapeError, RetrievalUnavailableError
from .fuse import fuse
from .query import DegradedReason
from .rerank import Reranker, RerankOutcome, rerank_visible
from .search import RecallOutcome, dense_candidates, sparse_candidates
from .trace import RetrievalTrace, build_trace

if TYPE_CHECKING:
    from .query import RetrievalQuery, RetrievedChunk

#: 维度校验的报错文案要点名两个可改的对象（查询向量 / 配置的期望维度），
#: 只说「维度不符」的报错无法运维——没人能判断是自己配错了还是 Embedding 服务换了模型。
_DIMENSION_HINT = "查询向量与索引语义空间维度不符"


class RetrievalStage(StrEnum):
    """消融列的名字：链路在**哪一步停下**。

    值串就是评测报告表头那一列，改它等于重排一张已贴进台账的表。生产调用方不传这个参数——
    `retrieve` 恒等于 `RERANKED`，所以本枚举在链路上唯一的读者是
    `tools/probe_retrieval_baseline.py`（`docs/progress/p8-round3.md` 格 2）。

    刻意**不是**给 `RankSource` 加成员：那是前端契约镜像钉着的两值枚举
    （`tests/test_frontend_contract.py`），而 `RankSource` 回答的是「这一行的次序谁定的」，
    本枚举回答的是「这一次检索跑到哪一步为止」——两个问题不同，合进一格就让
    「单路列里 source 仍是 FUSED」这件事无处可说。
    """

    DENSE = "dense"
    SPARSE = "sparse"
    FUSED = "fused"
    RERANKED = "reranked"


#: 消融列的**固定次序**：每加一段链路，前一列是它的对照。反过来排会把
#: 「融合带来多少增益」读成「融合掉了多少」，而这两句话要动的旋钮相反。
STAGES: tuple[RetrievalStage, ...] = (
    RetrievalStage.DENSE,
    RetrievalStage.SPARSE,
    RetrievalStage.FUSED,
    RetrievalStage.RERANKED,
)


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
    #: 这一次跑到哪一步为止。**默认即完整链路**，所以生产调用点一个字都不用改。
    #: 它带默认值不是为了省事：消融表要靠它把「另一路的计数为 0」读成「那一路没跑」而不是
    #: 「那一路召回为 0」——没有这一格，单路列与「只有一路可用」的降级列在数据上无法区分。
    stage: RetrievalStage = RetrievalStage.RERANKED
    #: 四档名次快照（在线归因的输入）。**只在同一次调用内收齐，不多发一次 RPC**：
    #: FUSED / RERANKED 那两支里四个列表本来就在场（`dense.candidates` / `sparse.candidates`
    #: / `fused` / `ranked.chunks`），另跑一遍消融等于量了第二套检索——那是本模块立意第 4 段
    #: 花了一整节挡掉的事，而这次是它自己破自己的规矩。
    #:
    #: 可空而**不是**必填，与 `visibility` 相反：`visibility` 是下游必须复用的那一份约束，
    #: 缺了就是「各造一遍谓词」；而 trace 缺了只是「这一问没有归因读数」，答案链照常走
    #: （派生性，`docs/progress/p8-round3.md` 格 27 那条「整表清空后行为一字不变」的断言）。
    #: 默认 `None` 也让仓内既有的一些手工构造点（`tests/test_api_chat.py` 直造
    #: `RetrievalResult`）不必跟着改——它们造的本来就不是真榜，塞一份假榜进去更坏。
    trace: RetrievalTrace | None = None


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
) -> tuple[DegradedReason, ...]:
    """降级码的**顺序固定**：召回路 → ACL，重排码之后追加。

    固定顺序不是洁癖：`degraded` 会进响应元数据，两次同因故障必须给出同一个元组。
    返回型也是元组而不是列表：它有两个消费点，其中一个（融合列）把它**原样**交给
    `RetrievalResult.degraded`，另一条（重排列）才做拼接——交可变列表进去就是让「同一份留痕」
    在不同列上一个是 list 一个是 tuple，而两者的等值判定在 dataclass 上不相等。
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
    return tuple(codes)


def _single_column(
    stage: RetrievalStage,
    path: _PathRecall,
    cfg: RetrievalConfig,
    visibility: ChunkVisibility,
) -> RetrievalResult:
    """只跑一路的那两列。

    该路没跑成（挂了，或**没有向量所以压根没发 RPC**）时**报错**而不是交空集：空集会被
    评测折成「这条问句在这一列召回 0」，而真实原因是「这一列量不了」。这与本模块立意那条
    「基础设施故障不许伪装成内容缺失」是同一件事，只是这次的读者是报告而不是生成层。

    另一路的计数留 0——那不是「跑了是 0」，读者靠 `stage` 分辨（`source` 分不出来，
    它在单路列里仍是不带重排的那一档）。
    """
    if not path.usable:
        raise RetrievalUnavailableError(
            f"消融列 {stage.value} 的召回路没有读数：{cfg.collection}",
            detail={
                "collection": cfg.collection,
                "stage": stage.value,
                "path_ran": path.ran,
            },
        )
    dense = stage is RetrievalStage.DENSE
    return RetrievalResult(
        visibility=visibility,
        chunks=path.candidates[: cfg.rerank_top_n],
        dense_hits=path.raw_hits if dense else 0,
        sparse_hits=0 if dense else path.raw_hits,
        acl_dropped=path.dropped,
        # 只有收权那一码：这一列没走重排，给它一个重排降级码就是把「没做这一步」
        # 写成「这一步坏了」（规矩 10：码不许互相顶替）
        degraded=((DegradedReason.ACL_DROPPED,) if path.dropped else ()),
        stage=stage,
        # 单档消融列只收得出自己那一档。给它另三档的空榜等于把「这一步没跑」
        # 写成「这一步跑了而一个都没召回」——归因表上那是两个完全相反的结论
        trace=build_trace(
            dense=path.candidates if dense else None,
            sparse=None if dense else path.candidates,
        ),
    )


def retrieve_staged(
    client: object,
    query: RetrievalQuery,
    *,
    stage: RetrievalStage,
    config: RetrievalConfig | None = None,
    reranker: Reranker | None = None,
) -> RetrievalResult:
    """跑链路到 `stage` 为止。评测消融四列用；生产走 `retrieve`（= `RERANKED`）。

    与 `retrieve` 共用同一批私有件（`_visibility_of` / `_recall_*` / `fuse` / `rerank_visible`），
    所以「消融测的是生产那条链」不是一句注释而是结构事实。**不自建第二套检索**是这条入口
    存在的唯一理由：另写一套的话，量到的永远是那套新的。

    四列共享的东西刻意做到字面共享：同一份 `query`（同一个向量）、同一个 `config`
    （同一个候选宽）、同一个截断（`rerank_top_n`）。四列之间只差「走完几段」，
    否则比的就不是链路而是输入。
    """
    cfg = config or RetrievalConfig()
    # 维度校验先于任何 RPC：一条注定无意义的排序不该先花掉两次往返
    _check_vector_dim(query, cfg)
    visibility = _visibility_of(query, cfg)

    if stage in (RetrievalStage.DENSE, RetrievalStage.SPARSE):
        runner = _recall_dense if stage is RetrievalStage.DENSE else _recall_sparse
        return _single_column(stage, runner(client, query, visibility, cfg), cfg, visibility)

    dense = _recall_dense(client, query, visibility, cfg)
    sparse = _recall_sparse(client, query, visibility, cfg)
    attempted = [path for path in (dense, sparse) if path.ran]
    if attempted and all(path.failed for path in attempted):
        # 双路全挂：报错，不返回空集。空集会被上游读成「库里没有这篇内容」并触发拒答。
        raise RetrievalUnavailableError(
            f"检索各路均不可用：{cfg.collection}",
            detail={"collection": cfg.collection, "attempted_paths": len(attempted)},
        )

    fused = fuse(dense.candidates, sparse.candidates, rrf_k=cfg.rrf_k)
    acl_dropped = dense.dropped + sparse.dropped
    codes = _recall_codes(dense, sparse, acl_dropped)
    if stage is RetrievalStage.FUSED:
        # 不经过 `rerank_visible`：传 `reranker=None` 会发 `RERANK_UNAVAILABLE`，而判定表把任何
        # 降级码读成「这一格换了尺子」。融合列的截断就是**截断**，不是一次失败的重排。
        return RetrievalResult(
            visibility=visibility,
            chunks=tuple(fused[: cfg.rerank_top_n]),
            dense_hits=dense.raw_hits,
            sparse_hits=sparse.raw_hits,
            fused_candidates=len(fused),
            acl_dropped=acl_dropped,
            degraded=codes,
            stage=stage,
            # 融合列没有重排档：`rerank_visible` 压根没跑，补一个空榜就是替那一档编造读数
            trace=build_trace(
                dense=dense.candidates,
                sparse=sparse.candidates,
                fused=fused,
            ),
        )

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
        degraded=(*codes, *ranked.degraded),
        stage=stage,
        # 四档在这一个函数体里同时在场，所以完整链路的快照**零额外 RPC**。
        trace=build_trace(
            dense=dense.candidates,
            sparse=sparse.candidates,
            fused=fused,
            reranked=ranked.chunks,
        ),
    )


def retrieve(
    client: object,
    query: RetrievalQuery,
    *,
    config: RetrievalConfig | None = None,
    reranker: Reranker | None = None,
) -> RetrievalResult:
    """跑完整条检索链路。不修改 `query`，不读 `Settings`，不发第二次冗余 RPC。

    它就是消融表的最后一列（`RetrievalStage.RERANKED`）——生产入口与评测末列**同一个函数**，
    所以「基线量的是线上那条链」不需要额外用例去维持，它在结构上成立。
    """
    return retrieve_staged(
        client,
        query,
        stage=RetrievalStage.RERANKED,
        config=config,
        reranker=reranker,
    )


__all__ = ["STAGES", "RetrievalResult", "RetrievalStage", "retrieve", "retrieve_staged"]
