"""常数扫参：网格、截断、以及「这条轴到底量没量到」（定案 11）。

这批用例里有两类断言容易被当成冗余，它们都是刻意的：

- **钉线上常数的字面值**（60 / 50 / 64 / 5）。扫参的立意是「结论交人裁决」，
  一旦有人在抄表的同时顺手把 `RRF_K` 改了，本文件必然红——那得是一次显式动作。
- **断默认那一格与直接调 `fuse` 同读数**。`provide` 是唯一注入缝，它接错线（比如自己
  重排了一遍候选）时指标照样是个「看着合理」的数，只有对齐生产调用才看得出来。
"""

from __future__ import annotations

from collections.abc import Collection, Hashable

import pytest

from kb.evaluation.metrics import reciprocal_rank
from kb.evaluation.sweep import (
    AXIS_ORDER,
    MAX_GRID_CELLS,
    SweepCell,
    SweepGrid,
    SweepResult,
    SweepRow,
    evaluate_cell,
    offline_provider,
    sweep,
    unobservable_axes,
)
from kb.services.retrieval.config import (
    CANDIDATE_WIDTH,
    DEFAULT_RERANK_TOP_N,
    HNSW_EF_SEARCH,
    RRF_K,
)
from kb.services.retrieval.errors import RetrievalConfigError
from kb.services.retrieval.fuse import fuse
from kb.services.retrieval.query import RetrievedChunk


def _chunk(
    chunk_id: int, dense_rank: int | None = None, sparse_rank: int | None = None
) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=chunk_id,
        text=f"块{chunk_id}",
        dense_rank=dense_rank,
        sparse_rank=sparse_rank,
        principals=("user:1",),
    )


#: 10 号块「稠密第一 + 稀疏第八」，30 号块「两路都第四」。这两种形状在 rrf_k 上交叉：
#: k<=10 时 10 号在前，k>=30 时 30 号在前——扫参表因此必须能显出差异，而不是全表同分。
_DENSE = [_chunk(10, 1), _chunk(20, 2), _chunk(50, 3), _chunk(30, 4), _chunk(40, 5)]
_SPARSE = [
    _chunk(60, None, 1),
    _chunk(70, None, 2),
    _chunk(80, None, 3),
    _chunk(30, None, 4),
    _chunk(90, None, 5),
    _chunk(100, None, 6),
    _chunk(110, None, 7),
    _chunk(10, None, 8),
]
_EXPECTED = frozenset({10})
_ONLINE_CELL = {
    "rrf_k": RRF_K,
    "candidate_width": CANDIDATE_WIDTH,
    "hnsw_ef_search": HNSW_EF_SEARCH,
    "top_k": DEFAULT_RERANK_TOP_N,
}


def _quiet(*args: object) -> None:
    """显式静音的丢弃播报。默认值必响是另一条用例断的事，不是这里的。"""


def _cell(**overrides: int) -> SweepCell:
    return SweepCell(**{**_ONLINE_CELL, **overrides})


_PROVIDE = offline_provider(_DENSE, _SPARSE)


def _run(
    grid: SweepGrid,
    expected: Collection[Hashable] = _EXPECTED,
    **kwargs: object,
) -> SweepResult:
    return sweep(grid, _PROVIDE, expected, **kwargs)  # type: ignore[arg-type]


def test_the_online_constants_are_still_the_ones_we_ship() -> None:
    """扫参不改线上默认（定案 11）。改这四个数是一次独立决策，不该从这张表里溜进来。"""
    assert RRF_K == 60
    assert CANDIDATE_WIDTH == 50
    assert HNSW_EF_SEARCH == 64
    assert DEFAULT_RERANK_TOP_N == 5


def test_the_default_grid_is_exactly_the_online_cell() -> None:
    grid = SweepGrid()
    assert grid.cell_count == 1
    assert grid.all_cells() == (_cell(),)


def test_the_default_cell_reads_the_same_as_a_direct_fuse_call() -> None:
    """默认那一格必须等于「直接调 `fuse(dense, sparse)` 再取前 top_k」，不经过任何重排。"""
    (row,) = _run(SweepGrid()).rows
    online = tuple(chunk.chunk_id for chunk in fuse(_DENSE, _SPARSE))
    assert row.reciprocal_rank == reciprocal_rank(online, _EXPECTED, DEFAULT_RERANK_TOP_N)
    assert row.returned == DEFAULT_RERANK_TOP_N


def test_rrf_k_moves_a_candidate_across_the_top_slot() -> None:
    """这张表能显出差异——否则下面那条「ef 量不到」的断言毫无分量。"""
    rows = {row.cell.rrf_k: row for row in _run(SweepGrid(rrf_k=(10, 30))).rows}
    assert rows[10].reciprocal_rank == pytest.approx(1.0)
    assert rows[30].reciprocal_rank == pytest.approx(0.5)
    assert "rrf_k" not in unobservable_axes(tuple(rows.values()))


def test_an_offline_run_cannot_observe_hnsw_ef_search() -> None:
    """ef 改变的是索引**返回什么**，不是融合怎么算。

    喂一串注入好的候选去扫 ef 必然得到一列同分——把它记成「不敏感」就是本轮最怕的
    那次替换，所以它进 `unobservable_axes`，措辞是「这次没量到」。
    """
    result = _run(SweepGrid(hnsw_ef_search=(64, 128)))
    assert len(result.rows) == 2
    assert result.unobservable_axes == ("hnsw_ef_search",)


def test_an_axis_that_was_never_varied_is_not_reported_as_insensitive() -> None:
    """只跑过一格 = 没量过。把「没扫」写进 `unobservable_axes` 会把缺口伪装成一个结论。"""
    assert _run(SweepGrid()).unobservable_axes == ()


def test_candidate_width_and_top_k_are_both_observable_here() -> None:
    """反向对照：离线驱动喂得进另外两轴，所以 `hnsw_ef_search` 那条不是「全都量不到」。"""
    grid = SweepGrid(candidate_width=(3, 8), top_k=(2, 5), hnsw_ef_search=(64, 128))
    result = _run(grid)
    assert result.unobservable_axes == ("hnsw_ef_search",)
    assert {row.cell.candidate_width: row.dense_seen for row in result.rows} == {3: 3, 8: 5}
    assert {row.cell.top_k: row.returned for row in result.rows} == {2: 2, 5: 5}


def test_the_offline_provider_slices_a_prefix_and_never_resorts() -> None:
    """入参是索引给回来的原序；重排一次就等于用我们的排序假设替换上游的排序事实。"""
    dense, sparse = offline_provider(_DENSE, _SPARSE)(_cell(candidate_width=2))
    assert [chunk.chunk_id for chunk in dense] == [10, 20]
    assert [chunk.chunk_id for chunk in sparse] == [60, 70]


def test_cells_are_expanded_with_rrf_k_outermost() -> None:
    grid = SweepGrid(rrf_k=(1, 2), candidate_width=(3, 4))
    assert [(cell.rrf_k, cell.candidate_width) for cell in grid.all_cells()] == [
        (1, 3),
        (1, 4),
        (2, 3),
        (2, 4),
    ]
    assert AXIS_ORDER[0] == "rrf_k"


def test_truncation_reports_the_number_of_dropped_cells_instead_of_hiding_them() -> None:
    """一份「看起来跑完了」的敏感性表少了后半截而没人知道，比直接报错更坏。"""
    dropped: list[tuple[int, int]] = []
    grid = SweepGrid(rrf_k=tuple(range(1, 11)), max_cells=4)
    result = _run(grid, on_drop=lambda count, limit: dropped.append((count, limit)))

    assert grid.cell_count == 10
    assert result.grid_cells == 10
    assert result.dropped_cells == 6
    assert len(result.rows) == 4
    assert result.grid_cells == len(result.rows) + result.dropped_cells
    # 截掉的是尾部，所以留下的必然是 rrf_k 最小的那几格
    assert [row.cell.rrf_k for row in result.rows] == [1, 2, 3, 4]
    assert dropped == [(6, 4)]


def test_the_default_sink_actually_prints_the_drop_count(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """默认值必响：静音是一次显式传空函数的动作，不是「忘了接」。"""
    grid = SweepGrid(rrf_k=tuple(range(1, 11)), max_cells=2)
    sweep(grid, offline_provider(_DENSE, _SPARSE), _EXPECTED)
    printed = capsys.readouterr().out
    assert "丢弃了尾部 8 格" in printed
    assert "不完整" in printed


def test_no_grid_is_truncated_below_the_shipped_cap_by_accident() -> None:
    assert MAX_GRID_CELLS == 256
    grid = SweepGrid(rrf_k=tuple(range(1, 300)))
    assert grid.cell_count == 299
    assert _run(grid, on_drop=_quiet).dropped_cells == 43


@pytest.mark.parametrize(
    "bad",
    [(), [], "60", b"60", 60, None, (0,), (-3,), (True,), (60, 60), (60.0,), (60, True)],
)
def test_a_malformed_axis_fails_at_construction(bad: object) -> None:
    with pytest.raises(ValueError):
        SweepGrid(rrf_k=bad)  # type: ignore[arg-type]


@pytest.mark.parametrize("bad", [0, -1, True, None, 2.5])
def test_a_malformed_cell_limit_fails_at_construction(bad: object) -> None:
    with pytest.raises(ValueError):
        SweepGrid(max_cells=bad)  # type: ignore[arg-type]


def test_a_zero_rrf_k_is_rejected_with_the_error_the_fusion_layer_raises() -> None:
    """`fuse` 对 `rrf_k <= 0` 报的就是 `RetrievalConfigError`。评测侧提前挡必须是同一种错，
    否则驱动从离线换成真索引时，同一个坏配置的异常形状会变。"""
    with pytest.raises(RetrievalConfigError, match="rrf_k"):
        _cell(rrf_k=0)


def test_an_empty_expected_set_cannot_produce_a_trustworthy_row() -> None:
    with pytest.raises(ValueError, match="期望集为空"):
        evaluate_cell(_cell(), _DENSE, _SPARSE, frozenset())
    with pytest.raises(ValueError, match="期望集为空"):
        sweep(SweepGrid(), offline_provider(_DENSE, _SPARSE), frozenset())


def test_the_key_granularity_is_the_callers_so_version_level_works_too() -> None:
    """metrics 的合同是「元素类型由调用方定」。块级与版本级都要能扫，
    不把评测绑死在 chunk_id 上（⑤ 的金标钉的是版本级）。"""

    def version_of(chunk: RetrievedChunk) -> str:
        return "doc-1" if chunk.chunk_id == 10 else "doc-2"

    row = evaluate_cell(_cell(), _DENSE, _SPARSE, frozenset({"doc-1"}), key_of=version_of)
    assert row.hit is True
    assert row.recall == pytest.approx(1.0)
    # 同一格换块级口径：10 号块仍在，所以 hit 也仍在
    assert evaluate_cell(_cell(), _DENSE, _SPARSE, frozenset({10})).hit is True


def test_the_result_refuses_a_grid_that_does_not_account_for_every_cell() -> None:
    """`grid_cells == rows + dropped` 是「这张表全了吗」唯一的自证，缺它就只剩口头承诺。"""
    with pytest.raises(ValueError, match="不符"):
        SweepResult(grid_cells=3, rows=(), dropped_cells=2, unobservable_axes=())
    with pytest.raises(ValueError, match="一行没跑"):
        SweepResult(grid_cells=3, rows=(), dropped_cells=3, unobservable_axes=())


def _reading(**overrides: object) -> SweepRow:
    base: dict[str, object] = {
        "cell": _cell(),
        "dense_seen": 5,
        "sparse_seen": 8,
        "returned": 5,
        "recall": 1.0,
        "precision": 0.2,
        "hit": True,
        "reciprocal_rank": 1.0,
        "ndcg": 1.0,
    }
    base.update(overrides)
    return SweepRow(**base)  # type: ignore[arg-type]


def test_the_signature_covers_every_reading_not_a_handpicked_subset() -> None:
    """判「这一轴改变过什么」用的是完整签名。漏掉一列（比如 `returned`）就等于把
    「这一轴只影响返回条数」读成「不敏感」。"""
    assert len(_reading().signature()) == 8
    assert _reading(returned=3).signature() != _reading().signature()
    assert _reading(hit=False).signature() != _reading().signature()
    # 配置本身不是读数：它变了而指标没变，正是「不敏感」的定义
    assert _reading(cell=_cell(top_k=9)).signature() == _reading().signature()


def _two_rows(axis: str, **distinguishing: object) -> tuple[SweepRow, ...]:
    """同一轴取两个值、其余轴固定的两行；`distinguishing` 只给第二行。"""
    first = _reading(cell=_cell(**{axis: 1}))
    second = _reading(cell=_cell(**{axis: 2}), **distinguishing)
    return (first, second)


@pytest.mark.parametrize("axis", AXIS_ORDER)
def test_a_single_varied_axis_reads_as_unobservable_no_matter_which_one_it_is(
    axis: str,
) -> None:
    """反向守卫：判定不是硬编码 `hnsw_ef_search`。任何轴在全等读数下都该被抓出来。"""
    rows = tuple(_reading(cell=_cell(**{axis: value})) for value in (1, 2))
    assert unobservable_axes(rows) == (axis,)


def test_an_axis_that_changes_one_reading_only_is_still_observable() -> None:
    """只要有一个读数动了就不算「量了没反应」，哪怕动的只是 `hit`。"""
    changed = _two_rows("rrf_k", hit=False)
    assert unobservable_axes(changed) == ()
    assert unobservable_axes(_two_rows("rrf_k")) == ("rrf_k",)


def test_grouping_is_by_the_other_axes_combination_not_a_global_compare() -> None:
    """两组各自同分、但两组之间不同分，这一轴仍是「量了没反应」。

    只按「全表唯读数」判的话，这种形状会被读成「敏感」，而它恰恰是最该报的那种不敏感：
    换这个常数，无论别的轴怎么配都不动。反过来它也是另一条的守卫——同一轴的两组之间
    动了，判据不能让那一处差异抹掉本组的同分。
    """
    rows = (
        _reading(cell=_cell(candidate_width=50, hnsw_ef_search=1), recall=0.5),
        _reading(cell=_cell(candidate_width=50, hnsw_ef_search=2), recall=0.5),
        _reading(cell=_cell(candidate_width=30, hnsw_ef_search=1)),
        _reading(cell=_cell(candidate_width=30, hnsw_ef_search=2)),
    )
    assert unobservable_axes(rows) == ("hnsw_ef_search",)


def test_a_single_row_table_reports_nothing_as_unobservable() -> None:
    """一格都构不成「换了取值」：空表与单格表都必须报「没量到」而不是「不敏感」。"""
    assert unobservable_axes(()) == ()
    assert unobservable_axes(_run(SweepGrid()).rows) == ()
