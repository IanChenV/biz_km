"""一次检索的四档名次快照与它的归因判定。**纯值对象层，不碰 Session**。

立意补的是「有离线消融能力（要重跑才知道），无在线归因能力（看一眼就知道）」那一格：
`evaluation/` 那套四指标要重跑整条链才出得来，而线上一次答错时人想知道的只是一件——
**它掉在哪一档**。所以本模块交的是名次（谁在第几位），不是分数，也不是正文。

四条会静默出错的口径：

1. **只落 id 与名次，不落正文也不落分数。** 正文已有 `citations.py:load_citations` 的回查通路，
   复制进 trace 等于开第二个泄漏面，并把 `MySQL` 65535 列宽红线变成日常风险。分数同理：
   RRF 分与重排分不是一个量纲（`rerank.py` 口径 3），并排存进一列迟早被人加起来。
2. **位次就是该档自己的到达序，本层一律不重排。** 快照的正确性完全建立在「它记的是当时
   那个榜」之上——在这里再排一次，`fuse` 或 `rerank_visible` 改了破键时 trace 会跟着改而
   没人察觉，归因表就与真实名次差一位且两边都不报错。并列的破法因此**只引用不复制**：
   用例构造一个同分现场去对拍 `fuse`，见 `tests/test_qa_trace.py`。
3. **`TRACE_WIDTH` 与 `CANDIDATE_WIDTH` 是两个旋钮，刻意不共用常数。** 前者是「查一次问题的
   留痕成本」，后者是「召回愿意找多远」；共用之后一次召回调宽就静默改了落库行数，而这两个
   量的修法相反。代价如实写在这里：**榜宽小于召回宽 ⇒ 「不在榜上」不等于「没被召回」**，
   于是判定表必须有 `outside_recorded_width` 这一档「我看不出」，不能折进 `not_recalled`。
4. **只记跑过且有名次的档。** 「这一档没跑」与「跑了是 0」在本层同形（都是没有行），
   而这两件事的真值已经住在 `qa_message.degraded_codes` 里（`dense_unavailable` /
   `sparse_unavailable`——`_recall_codes` 对「没跑」与「挂了」发同一枚码）。在本层再造一枚
   `ran` 旗标就是给同一个事实开第二个真值来源，而两处不一致时它会**静默赢过**降级码。

`entries()` 是落库侧唯一的读端，交扁平四元组；`kept` 不在这里判——它来自引用回查
（`AnswerOutcome.citations` 就是真进 prompt 的那一集），由 `services/qanswer/traces.py` 在写
的那一刻合上，检索层不可能知道「引用回查后来摘掉了谁」。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .query import RetrievedChunk

#: 每一档留痕多少名。**与 `config.CANDIDATE_WIDTH`（召回宽）无关，口径见模块 docstring 第 3 条。**
#:
#: 取 10 的理由是「比交付宽（`rerank_top_n` 默认 5）大一档，又不至于把一次问答的落库行数
#: 推到与语料规模同阶」：四档各留 10 行，一次问答最多落 40 行。它不是容量结论，也没人算过容量。
#: 失效条件：哪天 `rerank_top_n` 抬到 10 以上，重排列就会被截，判定表里
#: `pushed_out_by_rerank` 那一支的前提（「reranked 榜完整」）随之失效——
#: `StageRanking.truncated` 会如实标出来，而 `attribute_chunk` 会退到
#: `outside_recorded_width` 而不是给出一个假归因。
TRACE_WIDTH = 10


class TraceStage(StrEnum):
    """trace 里那一档的名字。**值串就是落库列的字面值**，改它等于改写历史行。

    与 `pipeline.RetrievalStage` 同名单立一枚是刻意的：后者回答「这一次检索跑到哪一步为止」
    （消融入口的入参），本枚回答「这一行名次属于哪个榜」。前者是入参、后者是产出，
    合成一枚之后「stage=DENSE 的那一列里 dense 榜完整而 fused 榜缺席」就没处可说了。
    """

    DENSE = "dense"
    SPARSE = "sparse"
    FUSED = "fused"
    RERANKED = "reranked"


#: 落库列的合法取值。**`stage` 不是 ENUM 列而是 `String(16)`**——迁移 0007 定案 2 那条
#: 「新枚举一律 VARCHAR + 模型侧冻结取值常量」（ENUM 只能末尾追加，且脏值在两种方言上是
#: 两种坏法）。本枚就是那个「模型侧的冻结取值」，`db/models/qa.py` 与读端自判都读它。
TRACE_STAGE_VALUES: tuple[str, ...] = tuple(member.value for member in TraceStage)


class Attribution(StrEnum):
    """一枚块掉在哪一档的**五档判定**。合并任意两档就失去了「该动哪个旋钮」（规矩 10）。

    刻意**没有** `dropped_by_fusion`：`fuse()` 取两路并集且从不丢候选，所以那一档零生产者。
    开一档没有生产者的判定等于邀请下一位「顺手补个写者」，而补出来的那一格分不清
    「融合真的掉了它」与「榜被截了」。失效条件点名：哪天 `fuse` 加了宽度上限，
    这档就有了生产者，届时**连同 `tests/test_qa_trace.py` 的成员集合断言一起**加。
    """

    #: 真进了提示词（判据是引用回查的结果，不是名次）
    IN_CONTEXT = "in_context"
    #: 挤进了重排前 N，却被引用回查那八道撤销闸摘掉——处置人是权限/索引，不是语料
    DROPPED_BY_CITATION_GATE = "dropped_by_citation_gate"
    #: 召回命中而没进交付榜：该动的是重排与融合，不是知识库内容
    PUSHED_OUT_BY_RERANK = "pushed_out_by_rerank"
    #: 两路召回榜都完整而它不在其上——这才是一句可以说出口的「没召回」
    NOT_RECALLED = "not_recalled"
    #: 榜被 `TRACE_WIDTH` 截过，因而**看不出**它有没有被召回。留这一格是诚实，不是留余地
    OUTSIDE_RECORDED_WIDTH = "outside_recorded_width"


@dataclass(frozen=True)
class StageRanking:
    """一个榜：`chunk_ids` 的下标 +1 就是该档名次。"""

    stage: TraceStage
    chunk_ids: tuple[int, ...]
    #: 交回来的榜比这一档实际有名次的行数**短**（被 `TRACE_WIDTH` 截过尾）
    truncated: bool = False

    def __post_init__(self) -> None:
        # 只判不改：frozen 值对象里做 `object.__setattr__` 归一，等于把「构造期校验」
        # 悄悄扩成「构造期重写输入」，而调用方传进来的那个元组本来就该已经是榜。
        if len(set(self.chunk_ids)) != len(self.chunk_ids):
            # 同一档里重复一枚 id：那说明快照收了两遍，名次就不可信了
            raise ValueError(f"trace 榜内出现重复 chunk_id：{self.stage.value}")

    @property
    def width(self) -> int:
        return len(self.chunk_ids)


@dataclass(frozen=True)
class RetrievalTrace:
    """一次检索的四档榜。缺档 = 那一档没有可出示的名次（理由见模块 docstring 第 4 条）。"""

    stages: tuple[StageRanking, ...] = ()
    #: 快照是在哪一版榜宽下收的。**随对象交出**而不是让读者去读模块常量：
    #: 落库行没有这一列，而「今天的常数」解释不了三个月前那份榜为什么只有 8 行。
    width: int = TRACE_WIDTH

    def __post_init__(self) -> None:
        named = [ranking.stage for ranking in self.stages]
        if len(set(named)) != len(named):
            raise ValueError(f"trace 里同一档出现多次：{named}")
        if self.width <= 0:
            raise ValueError(f"榜宽必须为正整数，收到 {self.width}")
        for ranking in self.stages:
            if ranking.width > self.width and not ranking.truncated:
                # 比榜宽还长却没标截断：那就是「收快照的人自己截错了」
                raise ValueError(f"档 {ranking.stage.value} 超出榜宽却未标截断")

    @classmethod
    def build(
        cls, boards: Mapping[TraceStage, tuple[Sequence[int], bool]], *, width: int = TRACE_WIDTH
    ) -> RetrievalTrace:
        """从「档 → (名次串, 截过尾)」直接造一份榜（用例与读端重建用）。

        空榜不建档：它落不出行，读端重建时也不该凭空多出一档。
        """
        return cls(
            stages=tuple(
                StageRanking(stage=stage, chunk_ids=tuple(ids), truncated=truncated)
                for stage, (ids, truncated) in boards.items()
                if ids
            ),
            width=width,
        )

    def stage(self, name: TraceStage) -> StageRanking | None:
        return next((item for item in self.stages if item.stage is name), None)

    def ids(self, name: TraceStage) -> tuple[int, ...]:
        ranking = self.stage(name)
        return () if ranking is None else ranking.chunk_ids

    def ordinal_of(self, name: TraceStage, chunk_id: int) -> int | None:
        """该块在这一档的第几名（从 1 起）；不在榜上或未收这一档都是 `None`。

        两件事在返回值上同形是有意的：落库行只区分「有名次」与「没有行」，
        而「有没有收这一档」在行上根本不存在（模块 docstring 第 4 条）。
        """
        ids = self.ids(name)
        try:
            return ids.index(chunk_id) + 1
        except ValueError:
            return None

    def entries(self) -> tuple[tuple[str, int, int, bool], ...]:
        """落库侧的唯一读端：`(stage 值, ordinal, chunk_id, truncated)`，按档序再按名次。

        交元组不交生成器：调用方要按它算行数、要落 ORM、还要在断言里数一遍，
        一个只能走一遍的迭代器会让「数过两次就少一次」这种错法结构上成立。
        """
        ordered = sorted(self.stages, key=lambda item: list(TraceStage).index(item.stage))
        return tuple(
            (ranking.stage.value, ordinal, chunk_id, ranking.truncated)
            for ranking in ordered
            for ordinal, chunk_id in enumerate(ranking.chunk_ids, start=1)
        )


def _board(
    chunks: Sequence[RetrievedChunk] | None, *, width: int
) -> tuple[tuple[int, ...], bool] | None:
    """把一档候选裁成榜。`None` = 这一档没跑；空序列同样落不到档上（模块口径 4）。"""
    if chunks is None:
        return None
    ids = tuple(chunk.chunk_id for chunk in chunks)
    if not ids:
        return None
    return (ids[:width], len(ids) > width)


def build_trace(
    *,
    dense: Sequence[RetrievedChunk] | None = None,
    sparse: Sequence[RetrievedChunk] | None = None,
    fused: Sequence[RetrievedChunk] | None = None,
    reranked: Sequence[RetrievedChunk] | None = None,
    width: int = TRACE_WIDTH,
) -> RetrievalTrace:
    """检索层交给下游的那份榜。位置参数一律不接——四档的次序在落库与在调用点上必须是两件事。

    每一档吃的都是**该步自己产出的那个序列**（`pipeline.py` 里的 `dense.candidates` /
    `sparse.candidates` / `fused` / `ranked.chunks`），不是从别档推出来的：从 fused 推 dense
    等于把「dense 第 7 名」换成「融合后第 7 名」，而这正是本模块存在的理由要回答的那一格。
    """
    boards: dict[TraceStage, tuple[tuple[int, ...], bool]] = {}
    for stage, candidates in (
        (TraceStage.DENSE, _board(dense, width=width)),
        (TraceStage.SPARSE, _board(sparse, width=width)),
        (TraceStage.FUSED, _board(fused, width=width)),
        (TraceStage.RERANKED, _board(reranked, width=width)),
    ):
        if candidates is not None:
            boards[stage] = candidates
    return RetrievalTrace.build(boards, width=width)


def attribute_chunk(
    trace: RetrievalTrace, *, chunk_id: int, kept_ids: Iterable[int]
) -> Attribution:
    """一枚块掉在哪一档。**判据是榜的完整度，不是榜的长度。**

    五档的次序是承重的，两处反过来都会给出一个自洽而错误的结论：

    - `kept` 排在读榜**之前**：`kept` 与榜是分两条通路落库的（前者来自引用回查，后者来自
      检索层），任何一侧截断都会让一个真进了 prompt 的块在榜上没有行——按榜判就把它归成
      「没召回」，而处置人本来是该看引用回查的人。
    - 「在交付榜上」排在「在召回榜上」之前：一块同时满足两者时，它掉的那一跳是重排之后的
      引用回查，不是召回。反过来排会把「重排排上了又被摘掉」归成召回失败，指错旋钮。

    两路召回榜都不完整时**不猜**：落 `outside_recorded_width`。这是榜宽换行数换来的代价，
    把它折进 `not_recalled` 就是拿一张好看的表换一个假归因（规矩 10 在同一方向上的另一格）。
    """
    if chunk_id in set(kept_ids):
        return Attribution.IN_CONTEXT

    delivered = trace.stage(TraceStage.RERANKED)
    if delivered is not None and chunk_id in delivered.chunk_ids:
        return Attribution.DROPPED_BY_CITATION_GATE

    recall = [trace.stage(stage) for stage in (TraceStage.DENSE, TraceStage.SPARSE)]
    present = any(board is not None and chunk_id in board.chunk_ids for board in recall)
    if present and (delivered is None or not delivered.truncated):
        return Attribution.PUSHED_OUT_BY_RERANK

    incomplete = any(
        board is not None and board.truncated
        for board in recall + ([delivered] if delivered is not None else [])
    )
    if incomplete:
        return Attribution.OUTSIDE_RECORDED_WIDTH
    return Attribution.NOT_RECALLED


__all__ = [
    "TRACE_STAGE_VALUES",
    "TRACE_WIDTH",
    "Attribution",
    "RetrievalTrace",
    "StageRanking",
    "TraceStage",
    "attribute_chunk",
    "build_trace",
]
