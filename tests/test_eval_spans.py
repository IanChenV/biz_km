"""跨块断裂的**结构**判定（清单 8）。

这一把尺子的全部价值在于「不看模型怎么说」，所以用例也只看结构坐标：
每条正例旁边配一条同用例内的负对照，否则断的可能是「实现压根没判」而不是「判对了」。
"""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from kb.evaluation.spans import (
    Gap,
    KeyPointPlacement,
    PlacementState,
    SpanRow,
    evidence_gaps,
    place_key_points,
    span_verdict,
)


def _row(chunk_id: int, ordinal: int, text: str, parent_id: int | None = None) -> SpanRow:
    return SpanRow(chunk_id=chunk_id, parent_id=parent_id, ordinal=ordinal, text=text)


def _ids(gap: Gap) -> tuple[tuple[int, int, tuple[int, ...]], ...]:
    """把洞折成可读三元组，让断言不被十来个字段名淹没。"""
    return ((gap.after_ordinal, gap.before_ordinal, gap.missing),)


def test_a_row_is_immutable_and_keeps_the_four_columns() -> None:
    row = _row(7, 0, "甲")
    assert (row.chunk_id, row.parent_id, row.ordinal, row.text) == (7, None, 0, "甲")
    with pytest.raises(FrozenInstanceError):
        row.text = "乙"  # type: ignore[misc]


def test_ordinal_zero_is_legal_but_a_negative_one_is_not() -> None:
    """分块层的 `ordinal` 从 0 起稠密，所以 0 是正常值——把它当哨件拒掉就会漏判首块。"""
    assert _row(1, 0, "首块").ordinal == 0
    with pytest.raises(ValueError, match="ordinal"):
        _row(1, -1, "甲")


@pytest.mark.parametrize("bad", [True, False, 1.0, "1", None])
def test_a_boolean_chunk_id_is_rejected_before_it_becomes_one(bad: object) -> None:
    """`bool` 是 `int` 子类：不挡则 `chunk_id=True` 静默变成「1 号块」，与真 1 号块同形。"""
    with pytest.raises(ValueError, match="chunk_id"):
        SpanRow(chunk_id=bad, parent_id=None, ordinal=0, text="甲")


def test_a_blank_text_proves_a_missed_column_not_a_missing_fact() -> None:
    """空正文的块在分块层不存在。放行它会让「要点找不到」被读成语料问题。"""
    with pytest.raises(ValueError, match="正文为空"):
        _row(9, 0, "   ")


def test_a_hole_in_the_library_inside_one_parent_is_a_breakage() -> None:
    """证据引用了 ordinal 0 与 2，而库里压根没有 1 号块——这才是结构洞。"""
    rows = [_row(1, 0, "甲"), _row(3, 2, "丙")]
    gaps = evidence_gaps(rows, {1, 3})
    assert len(gaps) == 1
    assert _ids(gaps[0]) == ((0, 2, (1,)),)
    assert gaps[0].absent_from_rows == (1,)
    assert gaps[0].is_structural is True


def test_the_same_ordinal_under_two_parents_is_never_a_gap() -> None:
    """清单 8 的后半句：跨 parent 同序**不得**误报。

    两个不同父块各有一个 ordinal=3，它们不是彼此的邻居。不分组就会把这两行当成
    「连号的两块」参与洞判定与拼接，凭空造出一处断裂。
    """
    rows = [
        _row(10, 3, "甲父第三块", parent_id=1),
        _row(11, 5, "甲父第五块", parent_id=1),
        _row(20, 3, "乙父第三块", parent_id=2),
    ]
    assert evidence_gaps(rows, {10, 20}) == ()

    same_parent = evidence_gaps(rows, {10, 11})
    assert len(same_parent) == 1
    assert same_parent[0].parent_id == 1


def test_parents_are_compared_separately_even_when_the_orders_interleave() -> None:
    rows = [
        _row(10, 0, "甲0", parent_id=1),
        _row(11, 2, "甲2", parent_id=1),
        _row(20, 1, "乙1", parent_id=2),
    ]
    gaps = evidence_gaps(rows, {10, 11, 20})
    assert len(gaps) == 1
    assert gaps[0].parent_id == 1
    assert _ids(gaps[0]) == ((0, 2, (1,)),)


def test_contiguous_evidence_inside_one_parent_is_not_a_gap() -> None:
    """连号的证据没有洞——这是最常见的形状，也是 `<= 1` 那一挡唯一存在理由。

    少了那一挡，`range(left + 1, right)` 会产出一条 `missing=()` 的假洞，而 `Gap` 不校验
    `missing` 非空，于是「证据本来就连号」被读成断裂，`has_breakage` 恒真。
    """
    rows = [_row(1, 0, "甲"), _row(2, 1, "乙")]
    assert evidence_gaps(rows, {1, 2}) == ()

    verdict = span_verdict(rows, {1, 2}, ["甲"])
    assert verdict.gaps == ()
    assert verdict.overlap_would_help == 0
    assert verdict.has_breakage is False


def test_a_sparse_annotation_is_not_reported_as_a_hole_in_the_library() -> None:
    """两类洞分开报：库里**有**那一格只是没标进证据集，那是标注稀疏，不是断裂。"""
    rows = [_row(1, 0, "甲"), _row(2, 1, "乙"), _row(3, 2, "丙")]
    gaps = evidence_gaps(rows, {1, 3})
    assert gaps[0].absent_from_rows == ()
    assert gaps[0].is_structural is False

    verdict = span_verdict(rows, {1, 3}, ["甲"])
    assert len(verdict.sparse_gaps) == 1
    assert verdict.structural_gaps == ()
    assert verdict.has_breakage is False


def test_a_row_absent_from_the_library_makes_the_hole_structural() -> None:
    rows = [_row(1, 0, "甲"), _row(3, 2, "丙")]
    verdict = span_verdict(rows, {1, 3}, ["甲"])
    assert [gap.missing for gap in verdict.structural_gaps] == [(1,)]
    assert verdict.has_breakage is True


def test_an_empty_evidence_set_raises_instead_of_claiming_no_breakage() -> None:
    """恒真正例是本轮最想要的假绿：空集下「没有洞」不需要任何链路正确。"""
    rows = [_row(1, 0, "甲")]
    with pytest.raises(ValueError, match="证据集为空"):
        evidence_gaps(rows, set())
    with pytest.raises(ValueError, match="证据集为空"):
        span_verdict(rows, set(), ["甲"])


def test_evidence_naming_an_unknown_chunk_id_points_at_the_assembly_side() -> None:
    rows = [_row(1, 0, "甲")]
    with pytest.raises(ValueError, match="不存在的 chunk_id"):
        evidence_gaps(rows, {1, 99})


def test_a_key_point_whole_inside_one_block_is_not_a_split() -> None:
    rows = [_row(1, 0, "一等舱上限两万元"), _row(2, 1, "无关正文")]
    placements = place_key_points(rows, ["一等舱上限两万元"])
    assert placements[0].state is PlacementState.WHOLE
    assert placements[0].chunk_ids == (1,)


def test_a_key_point_cut_across_adjacent_blocks_counts_as_breakage() -> None:
    rows = [_row(1, 0, "差旅报销的封顶金额是"), _row(2, 1, "两万元人民币")]
    verdict = span_verdict(rows, {1}, ["差旅报销的封顶金额是两万元人民币"])
    (placement,) = verdict.placements
    assert placement.state is PlacementState.SPLIT
    assert placement.chunk_ids == (1, 2)
    assert verdict.overlap_would_help == 1
    assert verdict.has_breakage is True


def test_whole_beats_split_when_a_block_already_holds_the_point() -> None:
    """同时满足两种形状时取 WHOLE：一条已被单独块装下的要点不算断裂，overlap 也不该为它买单。"""
    rows = [
        _row(1, 0, "封顶两万元"),
        _row(2, 1, "前言封顶"),
        _row(3, 2, "两万元"),
    ]
    verdict = span_verdict(rows, {1}, ["封顶两万元"])
    assert verdict.placements[0].state is PlacementState.WHOLE
    assert verdict.overlap_would_help == 0


def test_a_key_point_split_across_a_missing_neighbour_is_not_an_overlap_case() -> None:
    """序号不紧邻的两块之间接不起来：那不是「切在块边界」，overlap 修不了它。

    把它算进 `overlap_would_help` 就是替「该加 overlap」预设结论。
    """
    rows = [_row(1, 0, "差旅报销的封顶金额是"), _row(3, 2, "两万元人民币")]
    verdict = span_verdict(rows, {1, 3}, ["差旅报销的封顶金额是两万元人民币"])
    assert verdict.placements[0].state is PlacementState.UNLOCATED
    assert verdict.overlap_would_help == 0


def test_the_cut_has_to_touch_both_edges() -> None:
    """`endswith` / `startswith` 而不是 `in`：要点前半出现在左块中间时是 WHOLE 的退化形状。

    这里两块都不含完整句、但也没有任何「贴着边界」的切法，所以判 UNLOCATED。
    """
    rows = [_row(1, 0, "前言 差旅报销的封顶金额是 结语"), _row(2, 1, "另一段正文")]
    placements = place_key_points(rows, ["差旅报销的封顶金额是两万元人民币"])
    assert placements[0].state is PlacementState.UNLOCATED
    assert placements[0].chunk_ids == ()


def test_a_point_whose_halves_only_appear_mid_block_is_not_a_split() -> None:
    """两半各自出现在块的**中间**：贴边判据不收，改成 `in` 就收。

    那种形状里没有任何一块把要点送到边界，overlap 也接不上。算进 `overlap_would_help`
    就是替一个修不了的形状买单，而它同时会把「该补语料」误报成「该改切分」。
    """
    rows = [_row(1, 0, "前言 封顶 结语"), _row(2, 1, "前言 两万元 结语")]
    placements = place_key_points(rows, ["封顶两万元"])
    assert placements[0].state is PlacementState.UNLOCATED
    assert placements[0].chunk_ids == ()


def test_an_unlocated_key_point_is_neither_side_of_the_debate() -> None:
    """要点在库里连一半都没有：指向语料/要点写错，不是链路断裂。"""
    rows = [_row(1, 0, "完全不同的正文")]
    verdict = span_verdict(rows, {1}, ["这条要点库里没有"])
    assert [item.key_point for item in verdict.unlocated] == ["这条要点库里没有"]
    assert verdict.has_breakage is False
    assert verdict.overlap_would_help == 0


def test_an_empty_key_point_set_raises_for_the_same_reason() -> None:
    rows = [_row(1, 0, "甲")]
    with pytest.raises(ValueError, match="答案要点为空"):
        place_key_points(rows, [])


def test_a_blank_key_point_names_the_value_that_came_in() -> None:
    rows = [_row(1, 0, "甲")]
    with pytest.raises(ValueError, match="非空串"):
        place_key_points(rows, ["  "])


def test_duplicate_key_points_are_folded_once_and_first_seen_order_wins() -> None:
    """⑤ 的金标表按这个次序对齐，所以「重复折一次」与「首见序」都是合同。"""
    rows = [_row(1, 0, "甲乙丙")]
    placements = place_key_points(rows, ["乙", "甲", "乙"])
    assert [item.key_point for item in placements] == ["乙", "甲"]


def test_the_three_states_carry_the_chunk_ids_their_names_claim() -> None:
    with pytest.raises(ValueError, match="key_point 不能为空"):
        KeyPointPlacement("   ", PlacementState.UNLOCATED)
    with pytest.raises(ValueError, match="WHOLE"):
        KeyPointPlacement("甲", PlacementState.WHOLE)
    with pytest.raises(ValueError, match="SPLIT"):
        KeyPointPlacement("甲", PlacementState.SPLIT, (7,))
    with pytest.raises(ValueError, match="SPLIT"):
        KeyPointPlacement("甲", PlacementState.SPLIT, (7, 7))
    with pytest.raises(ValueError, match="UNLOCATED"):
        KeyPointPlacement("甲", PlacementState.UNLOCATED, (7,))
    with pytest.raises(ValueError, match="PlacementState"):
        KeyPointPlacement("甲", "whole")  # type: ignore[arg-type]


def test_reading_no_rows_at_all_cannot_report_no_breakage() -> None:
    with pytest.raises(ValueError, match="没有任何块"):
        span_verdict([], {1}, ["甲"])


def test_a_duplicated_chunk_id_is_an_assembly_bug_not_a_finding() -> None:
    """`vectorstore` 侧的 `insert` 对重复主键不去重，所以这个形状会真实出现。

    不挡的话同一条证据在洞表里数两遍，而 `overlap_would_help` 也跟着翻倍。
    """
    rows = [_row(1, 0, "甲"), _row(1, 0, "甲")]
    with pytest.raises(ValueError, match="出现两次"):
        span_verdict(rows, {1}, ["甲"])


def _rows_for_ordering() -> list[SpanRow]:
    return [
        _row(31, 2, "丙2", parent_id=3),
        _row(30, 0, "丙0", parent_id=3),
        _row(21, 3, "乙3", parent_id=2),
        _row(20, 0, "乙0", parent_id=2),
        _row(11, 2, "顶2"),
        _row(10, 0, "顶0"),
    ]


def test_the_same_input_produces_the_same_table_order_across_groups() -> None:
    """表序进金标，所以跨组次序不能依赖入参序：`None` 组最前，其余按 parent_id 升序。"""
    rows = _rows_for_ordering()
    evidence = {10, 11, 20, 21, 30, 31}
    first = span_verdict(rows, evidence, ["顶0"])
    second = span_verdict(list(reversed(rows)), evidence, ["顶0"])

    assert len(first.gaps) == 3
    assert [gap.parent_id for gap in first.gaps] == [None, 2, 3]
    assert [gap.after_ordinal for gap in first.gaps] == [0, 0, 0]
    assert second.gaps == first.gaps
    assert first.rows_examined == 6
