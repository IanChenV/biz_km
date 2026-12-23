"""一次问答的在线归因：四档名次快照（值对象层）与五档归因判定。

**证明范围**：这一档是纯函数——`SearchStub` + 注入的重排替身，没有库、没有凭据、没有 `.env`。
落库与 HTTP 面在 `tests/test_api_qa_trace.py`，真 MySQL 那一档在 `tests/test_qa_trace_mysql.py`。
替身级全绿对那两档一个字都不证（规矩 13 / 24）。

**为什么本文件的第一批锚钉在 `retrieve` 的产出上而不是直接构造 `RetrievalTrace`**：
归因这件事坏起来从来不是「值对象算错」，而是「快照收错了档」——把 fused 榜喂成 dense 的位置、
或者在生产 `retrieve` 外面另包一层。走真链路收 `result.trace`，那些写法当场红；
只测纯构造的话，链路里忘了传就什么都没证（同 `rules/generation.md`「接线那一格只有 HTTP 档能证」
那一族的教训，只是这一格的接线在检索层内部，因此检索层能证）。

六族断言各自的存在理由：

1. **快照次序 == 该档到达序**（不重排、不去重、不补位）。trace 的价值全在「事后能知道
   RRF 之前 dense 第 7 名是谁」，而重排一次的榜就答不出这句话。
2. **并列按 `chunk_id` 升序破，与 `fuse.py` 同口径**。这里刻意**不复述破法**而是构造一个
   两路互为镜像的输入让 `fuse` 自己破——抄一遍破法等于给同一个规则两个真值来源。
3. **`TRACE_WIDTH` 与 `CANDIDATE_WIDTH` 是两件事**（路线图示意的第七节）。断「两个数不相等」
   很便宜，断「改其中一个不动另一个」才是这发的内容，所以它断的是**出处**而不是数值。
4. **截断要出声**：榜被截过 ⇒ `truncated` 为真。不标就是「不在榜上」被读成「没被召回」，
   而那正是本格要避免的唯一一种新错法。
5. **归因五档互不顶替**（规矩 10）。其中 `dropped_by_fusion` **刻意不设**：`fuse` 不丢候选
   （两路并集全进），开一档没有生产者的判定就是给下一位「顺手补个写者」的邀请。
   它的失效条件写在 `attribute_chunk` 的 docstring 里。
6. **「没跑」与「跑了是 0」不进 trace**：那两档的真值住在 `qa_message.degraded_codes`
   （`dense_unavailable` / `sparse_unavailable`），在 trace 里再造一枚 `ran` 旗标就是
   两个真值来源——而它恰恰会在两者不一致时静默给出一个归因。

`TRACE_WIDTH` 的字面值在本文件里重写一遍而不 import——import 它等于让「常量写错」与
「用例跟着一起错」互相印证。代价由 `test_the_frozen_literals_still_match_the_source` 偿还。
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from kb.services.retrieval import config as rc
from kb.services.retrieval import pipeline as pl
from kb.services.retrieval.query import RetrievalQuery
from kb.services.retrieval.rerank import RerankHit
from kb.services.retrieval.trace import (
    TRACE_WIDTH,
    Attribution,
    RetrievalTrace,
    TraceStage,
    attribute_chunk,
)
from stubs import SearchStub, search_hit

#: 按字面值重写，理由见模块 docstring 末段。
#: 召回宽**刻意不在此重抄**：那一句要断的是「两枚旋钮现在也不相等」，
#: 抄一份字面值就变成了拿测试自己的两个常数比大小。
_WIDTH = 10

TRACE_MODULE = Path(__file__).resolve().parents[1] / "src/kb/services/retrieval/trace.py"


def _query(**kwargs: object) -> RetrievalQuery:
    payload: dict[str, object] = {
        "text": "差旅报销",
        "vector": (0.1, 0.2, 0.3),
        "tenant_id": 7,
        "principal_refs": ("department:3", "everyone:*"),
    }
    payload.update(kwargs)
    return RetrievalQuery(**payload)  # type: ignore[arg-type]


class _Reverser:
    """把候选集**倒序**的重排替身。

    刻意不是恒等也不是随机：倒序能在「dense 头部」与「交付尾部」之间制造一个稳定现场——
    第 1 名被排到第 N 名，于是「召回命中而没进上下文」不需要任何巧合就能复现。
    """

    def rerank(self, *, query: str, documents: tuple[str, ...], top_n: int):
        # 不收 `top_n` 是刻意的：截断归 `rerank_visible` 管，替身自己再截一次就给
        # 「谁截的」留下两个答案，而 trace 的 reranked 档要证的正是交付榜的长度来源
        del query, top_n
        size = len(documents)
        return tuple(
            RerankHit(index=size - 1 - position, score=1.0 - position / 100)
            for position in range(size)
        )


# ---------------------------------------------------------------------- 快照收法


def test_the_recorded_order_is_the_arrival_order_of_that_stage() -> None:
    """四档快照的位次**就是**该档自己的到达序，一处都不重排。"""
    client = SearchStub(
        dense=[search_hit(index) for index in (7, 3, 11)],
        sparse=[search_hit(index) for index in (3, 7, 21)],
    )

    result = pl.retrieve(client, _query(), reranker=_Reverser())  # type: ignore[arg-type]
    trace = result.trace

    assert trace is not None
    assert trace.ids(TraceStage.DENSE) == (7, 3, 11)
    assert trace.ids(TraceStage.SPARSE) == (3, 7, 21)
    # 两路都命中 7 与 3：7 是 (1,2)、3 是 (2,1)，RRF 同分，破法在下一条用例里钉
    assert trace.ids(TraceStage.RERANKED) == (21, 11, 7, 3)


def test_a_tie_in_the_fused_stage_breaks_the_way_the_fuser_breaks_it() -> None:
    """并列的破法**不在 trace 层重写一遍**：这里构造一个同分现场，断它跟着 `fuse` 走。

    把 `-score, chunk_id` 抄进 `trace.py` 是本格最贵的一种错法——`fuse` 改了破键而这里没改，
    归因表就会与真实名次差一位，且两边都不报错。
    """
    client = SearchStub(
        dense=[search_hit(5), search_hit(9)],
        sparse=[search_hit(9), search_hit(5)],
    )

    trace = pl.retrieve(client, _query()).trace  # type: ignore[arg-type]

    assert trace is not None
    assert trace.ids(TraceStage.FUSED) == (5, 9), "RRF 同分时必须按 chunk_id 升序，与 fuse 同口径"


def test_ordinals_are_one_based_positions_within_their_own_stage() -> None:
    client = SearchStub(dense=[search_hit(4), search_hit(8)], sparse=[])

    trace = pl.retrieve(client, _query(), reranker=_Reverser()).trace  # type: ignore[arg-type]

    assert trace is not None
    assert trace.ordinal_of(TraceStage.DENSE, 4) == 1
    assert trace.ordinal_of(TraceStage.DENSE, 8) == 2
    assert trace.ordinal_of(TraceStage.DENSE, 99) is None
    # 同一枚 id 在两档里可以有不同位次：ordinal 只在本档内有意义
    assert trace.ordinal_of(TraceStage.SPARSE, 4) is None


def test_a_stage_wider_than_the_recorded_width_is_marked_truncated_not_silently_cut() -> None:
    """被截断必须出声：否则「不在榜上」会被读成「没被召回」，而那是一格假归因。"""
    client = SearchStub(dense=[search_hit(index) for index in range(1, _WIDTH + 4)], sparse=[])

    trace = pl.retrieve(client, _query(), reranker=_Reverser()).trace  # type: ignore[arg-type]

    assert trace is not None
    recorded = trace.ids(TraceStage.DENSE)
    assert len(recorded) == _WIDTH
    assert trace.stage(TraceStage.DENSE).truncated is True
    # 截的是尾巴不是头部：第 1 名永远在场，否则归因表整个失去意义
    assert recorded[0] == 1


def test_a_stage_that_filled_exactly_the_width_is_not_reported_as_truncated() -> None:
    """「恰好装满」与「被截过」是两个事实，只有第 11 条存在时才许说截断。"""
    client = SearchStub(dense=[search_hit(index) for index in range(1, _WIDTH + 1)], sparse=[])

    trace = pl.retrieve(client, _query(), reranker=_Reverser()).trace  # type: ignore[arg-type]

    assert trace is not None
    assert len(trace.ids(TraceStage.DENSE)) == _WIDTH
    assert trace.stage(TraceStage.DENSE).truncated is False


def test_the_recorded_width_is_not_the_recall_width() -> None:
    """两枚宽度各管一件事，**不许互相顶替**（路线图示意第七节点名的那条）。

    断的不是「两个数不相等」（那由字面值保证）而是**出处**：`trace.py` 里不得出现
    `candidate_width` / `CANDIDATE_WIDTH` 的任何引用，否则一次召回调宽就静默改掉了留痕宽度，
    而「查问题的成本」与「召回质量」是两颗相反的旋钮。
    """
    assert TRACE_WIDTH != rc.CANDIDATE_WIDTH
    # 扫的是**代码里的名字**而不是源文本：本模块 docstring 第 3 条正面写着
    # `CANDIDATE_WIDTH` 那个词（它就是那条规矩的说明），按子串扫会让解释自己变红——
    # 同族教训在 CLAUDE.md 规矩 25 末段（「为说明一个被排除的形状而写出它，判据就抓到它自己」）。
    names = {
        node.id if isinstance(node, ast.Name) else node.attr
        for node in ast.walk(ast.parse(TRACE_MODULE.read_text(encoding="utf-8")))
        if isinstance(node, ast.Name | ast.Attribute)
    }
    assert "candidate_width" not in names
    assert "CANDIDATE_WIDTH" not in names
    # 变异正对照：一次抓不到任何名字的 AST 遍历会让上面两句**永远绿**，
    # 所以先证明这套管道在本文件上确实取到了东西（`TRACE_WIDTH` 既被定义也被读）。
    assert "TRACE_WIDTH" in names


def test_the_frozen_literals_still_match_the_source() -> None:
    """本文件重抄的字面值必须仍等于源里的定义（模块 docstring 末段那条代价的偿还）。"""
    tree = ast.parse(TRACE_MODULE.read_text(encoding="utf-8"))
    values: dict[str, int] = {}
    for node in tree.body:
        # 两种赋值形状都要接：源里写的是无注解的 `TRACE_WIDTH = 10`（纯常量不必注解），
        # 只找 AnnAssign 会让这个 dict 空着，于是这发在「有人加了注解」和「源被删了」
        # 两个方向上给出同一个 KeyError——而它是一发对拍，红因要点名。
        if not isinstance(node, ast.Assign | ast.AnnAssign):
            continue
        targets = [node.target] if isinstance(node, ast.AnnAssign) else node.targets
        for target in targets:
            if (
                isinstance(target, ast.Name)
                and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, int)
            ):
                values[target.id] = node.value.value
    assert "TRACE_WIDTH" in values, "源里找不到 TRACE_WIDTH 的整数字面量赋值，这发的锚已失效"
    assert values["TRACE_WIDTH"] == _WIDTH


# ---------------------------------------------------------------------- 五档判定


def _trace_of(
    *,
    dense: tuple[int, ...] = (),
    sparse: tuple[int, ...] = (),
    fused: tuple[int, ...] = (),
    reranked: tuple[int, ...] = (),
    dense_truncated: bool = False,
) -> RetrievalTrace:
    """直接构造一份榜，用于「真链路造不出」的交错现场。

    只有五档判定的组合需要用得着它；四档快照的收法一律走上半段的真链路用例。
    """
    return RetrievalTrace.build(
        {
            TraceStage.DENSE: (dense, dense_truncated),
            TraceStage.SPARSE: (sparse, False),
            TraceStage.FUSED: (fused, False),
            TraceStage.RERANKED: (reranked, False),
        }
    )


def test_a_chunk_that_reached_the_prompt_is_attributed_in_context() -> None:
    trace = _trace_of(dense=(4,), fused=(4,), reranked=(4,))

    assert attribute_chunk(trace, chunk_id=4, kept_ids=(4,)) is Attribution.IN_CONTEXT


def test_a_recalled_chunk_that_the_reranker_pushed_out_is_not_a_recall_failure() -> None:
    """**这一发是路线图示意第八节点名的正题**：文档已召回而答案错 ⇒ 该动重排不是该动语料。

    断的是「归到 rerank 而不是归到召回」，因此同一发里必须同时有「在 dense 榜上」与
    「不在 reranked 榜上」两格证据——少任何一格，这个结论都立不住。
    """
    trace = _trace_of(dense=(9, 4), fused=(9, 4), reranked=(9,))

    verdict = attribute_chunk(trace, chunk_id=4, kept_ids=(9,))
    assert verdict is Attribution.PUSHED_OUT_BY_RERANK
    # 且不许退化成「没召回」：两档的读数在这一发上是相反的
    assert trace.ids(TraceStage.DENSE) == (9, 4)
    assert 4 not in trace.ids(TraceStage.RERANKED)


def test_a_chunk_in_the_top_n_but_dropped_by_the_citation_gate_is_its_own_bucket() -> None:
    """进了重排前 5 而没进提示词，是引用回查那八道撤销闸的产物，不是排序的产物。

    与上一档合并的话，处置人就从「权限/索引」被指回「语料与旋钮」——两件事的修法相反。
    """
    trace = _trace_of(dense=(4,), fused=(4,), reranked=(4,))

    assert attribute_chunk(trace, chunk_id=4, kept_ids=()) is Attribution.DROPPED_BY_CITATION_GATE


def test_absence_from_a_complete_recall_board_is_a_true_miss() -> None:
    trace = _trace_of(dense=(1, 2), sparse=(3,), fused=(1, 2, 3), reranked=(1,))

    assert attribute_chunk(trace, chunk_id=77, kept_ids=(1,)) is Attribution.NOT_RECALLED


def test_absence_from_a_truncated_board_is_not_a_miss_but_an_unverified_cell() -> None:
    """榜被截过而它不在其上 ⇒ **不许**读成「没召回」。这一档是 trace 自己带来的新分辨率限制。

    `TRACE_WIDTH < CANDIDATE_WIDTH` 是判定而不是省事，因此必须有一格明确说「我看不出」；
    把它折进 `not_recalled` 就是拿一个假归因换一个好看的表。
    """
    trace = _trace_of(dense=(1, 2), dense_truncated=True, fused=(1, 2), reranked=(1,))

    assert attribute_chunk(trace, chunk_id=77, kept_ids=(1,)) is Attribution.OUTSIDE_RECORDED_WIDTH


def test_a_kept_chunk_needs_no_board_entry_to_be_in_context() -> None:
    """`kept` 来自引用回查而不是检索层，因此它是**第一判据**：排在读榜之前。

    反过来说就是「榜上没这行 ⇒ 没进上下文」，而 `kept` 与榜是分两条通路落库的，
    任何一处截断都会让一个真进了 prompt 的块被归成没进。
    """
    trace = _trace_of()

    assert attribute_chunk(trace, chunk_id=4, kept_ids=(4,)) is Attribution.IN_CONTEXT


def test_the_verdict_set_is_closed_and_has_no_fusion_bucket() -> None:
    """五档收口，且**刻意没有** `dropped_by_fusion`（模块 docstring 第 5 条）。

    `fuse` 取两路并集不丢候选，所以那一档零生产者。用例会随成员数红，逼改的人重新裁决，
    而不是让「加一档」变成一次无感扩充。
    """
    assert {member.value for member in Attribution} == {
        "in_context",
        "dropped_by_citation_gate",
        "pushed_out_by_rerank",
        "not_recalled",
        "outside_recorded_width",
    }
    assert {member.value for member in TraceStage} == {"dense", "sparse", "fused", "reranked"}


@pytest.mark.parametrize("stage", list(TraceStage))
def test_every_stage_asks_for_its_own_board_and_absent_ones_answer_none(stage: TraceStage) -> None:
    trace = _trace_of(dense=(1,))

    if stage is TraceStage.DENSE:
        assert trace.ids(stage) == (1,)
    else:
        assert trace.stage(stage) is None
        assert trace.ids(stage) == ()
        assert trace.ordinal_of(stage, 1) is None
