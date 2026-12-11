"""指标内核的手算小盘（清单 7）。

每个数都是**先按定义手算、再断言**，不用实现反推期望值——R7 挡的正是「指标本身算错，
却成了所有后续对比的基线」。样本刻意小到能一眼看穿：三条候选、一两个期望项。

方向性断言成对写（只测「命中会变红」测不出比较符写反；只测「空返回是 0.0」测不出把
0.0 写成 1.0 也一样绿）。折扣常量在本文件重算一遍：`log2` 的三个值人手可核，
若实现把 `position + 1` 写成 `position`，第一名就会除零，这条比任何断言都先红。
"""

from __future__ import annotations

import math

import pytest

from kb.evaluation.metrics import (
    RankMovement,
    RankShift,
    hit_at_k,
    ndcg_at_k,
    precision_at_k,
    rank_movement,
    ranking_from_scores,
    recall_at_k,
    reciprocal_rank,
)

#: 手算用的折扣，与实现的 `_discount` 同式但独立写出。
D1 = 1.0 / math.log2(2)
D2 = 1.0 / math.log2(3)
D3 = 1.0 / math.log2(4)


# --- recall_at_k ---------------------------------------------------------------


def test_recall_counts_expected_items_not_returned_rows() -> None:
    # 手算：期望 {甲, 乙}，返回 (甲, 丙, 丁)，前 3 名命中 1 条 ⇒ 1/2 = 0.5
    assert recall_at_k(("甲", "丙", "丁"), {"甲", "乙"}, 3) == pytest.approx(0.5)


def test_recall_denominator_is_the_expected_set_not_the_return_size() -> None:
    # 返回只有 1 条且它正是期望项：按返回数折算得 1/1 = 1.0（虚高），按期望数才是 0.5。
    # 这就是变异 M1 的形状——把分母换成返回集，本条立刻红。
    assert recall_at_k(("甲",), {"甲", "乙"}, 2) == pytest.approx(0.5)


def test_recall_is_one_when_every_expected_item_appears_within_k() -> None:
    assert recall_at_k(("丙", "甲", "乙", "丁"), {"甲", "乙", "丙"}, 3) == pytest.approx(1.0)


def test_recall_ignores_expected_items_beyond_the_window() -> None:
    # 乙在第 4 名、k=3 ⇒ 1/2。「排进结果集但排在 k 之后」不算召回，这是 at_k 的全部意义
    assert recall_at_k(("甲", "丙", "丁", "乙"), {"甲", "乙"}, 3) == pytest.approx(0.5)


def test_recall_folds_a_duplicated_expected_list_before_dividing() -> None:
    # 传 list 且同一项写两遍：不折 frozenset 会让分母变 2、分子最多 1，永远到不了 100%，
    # 而它看起来是「语料里那一格没召回」
    assert recall_at_k(["甲", "乙"], ["甲", "甲"], 5) == pytest.approx(1.0)


def test_recall_does_not_double_count_a_row_the_index_returned_twice() -> None:
    # 重复的返回项只算一次命中：按原样数会让 (甲,甲) 对 {甲,乙} 得 2/2 = 1.0
    assert recall_at_k(("甲", "甲", "丙"), {"甲", "乙"}, 3) == pytest.approx(0.5)


def test_recall_zero_when_nothing_expected_appears() -> None:
    assert recall_at_k(("甲", "乙"), {"丙"}, 2) == pytest.approx(0.0)


def test_empty_expected_set_raises_instead_of_a_perfect_score() -> None:
    # 清单 7 的反向例：空期望下「返回什么都是满分」是本轮最想要的假绿
    with pytest.raises(ValueError, match="期望集为空"):
        recall_at_k(("甲",), set(), 3)


def test_recall_accepts_version_coordinates_as_elements() -> None:
    # 元素是 (document_id, version_id) 对：版本级判据与块级共用同一批函数的那条实证
    ranked = ((7, 102), (9, 200), (7, 101))
    assert recall_at_k(ranked, {(7, 101), (7, 102)}, 3) == pytest.approx(1.0)


# --- precision_at_k ------------------------------------------------------------


def test_precision_denominator_is_the_number_of_rows_examined() -> None:
    # 手算：(甲, 乙, 丙) 里甲、丙是期望项 ⇒ 2/3
    assert precision_at_k(("甲", "乙", "丙"), {"甲", "丙"}, 3) == pytest.approx(2 / 3)


def test_precision_does_not_penalise_a_short_return() -> None:
    # 只返回 1 条且它命中：按 k=5 折算会是 1/5（把候选池小当成精度差），按返回数是 1.0
    assert precision_at_k(("甲",), {"甲", "乙"}, 5) == pytest.approx(1.0)


def test_precision_zero_on_an_empty_return_rather_than_one() -> None:
    # 「什么都没交」在精度上没有资格得满分；这里选 0.0 而不是抛，因为空返回是合法结果
    assert precision_at_k((), {"甲"}, 3) == 0.0


def test_precision_also_refuses_an_empty_expected_set() -> None:
    # 模块 docstring 那句「五个判据无一例外」的锚：它的分母看着与期望无关，
    # 但空期望下的 precision 同样是个恒真的数
    with pytest.raises(ValueError, match="期望集为空"):
        precision_at_k(("甲", "乙"), set(), 2)


# --- hit_at_k ------------------------------------------------------------------


def test_hit_is_true_when_any_expected_item_is_inside_the_window() -> None:
    assert hit_at_k(("甲", "乙"), {"乙"}, 2) is True


def test_hit_is_false_when_the_window_misses_every_expected_item() -> None:
    assert hit_at_k(("甲", "乙"), {"乙"}, 1) is False


def test_hit_requires_a_non_empty_expected_set() -> None:
    with pytest.raises(ValueError, match="期望集为空"):
        hit_at_k(("甲",), frozenset(), 1)


# --- reciprocal_rank -----------------------------------------------------------


def test_reciprocal_rank_only_looks_at_the_first_expected_hit() -> None:
    # 手算：甲在第 2 名 ⇒ 1/2。乙在第 4 名不参与——本仓一次问答只装配前几条来源
    assert reciprocal_rank(("丙", "甲", "丁", "乙"), {"甲", "乙"}, 4) == pytest.approx(0.5)


def test_reciprocal_rank_first_place_scores_one() -> None:
    assert reciprocal_rank(("甲", "乙"), {"甲"}, 2) == pytest.approx(1.0)


def test_reciprocal_rank_zero_when_no_hit_inside_the_window() -> None:
    assert reciprocal_rank(("甲", "乙"), {"乙"}, 1) == 0.0


def test_reciprocal_rank_requires_a_non_empty_expected_set() -> None:
    with pytest.raises(ValueError, match="期望集为空"):
        reciprocal_rank(("甲",), set(), 1)


# --- ndcg_at_k -----------------------------------------------------------------


def test_ndcg_is_one_when_every_returned_row_is_relevant() -> None:
    # 手算：两条都相关 ⇒ DCG = 1 + D2，槽位 2，IDCG 同值 ⇒ 1.0
    assert ndcg_at_k(("甲", "乙"), {"甲", "乙"}, 2) == pytest.approx(1.0)


def test_ndcg_rewards_a_relevant_row_in_first_place_over_third() -> None:
    # 相关集相同、次序不同，分就该不同：这是 nDCG 相对 recall 的唯一增量
    # 甲乙在前：DCG = 1 + D2 = IDCG ⇒ 1.0
    front = ndcg_at_k(("甲", "乙", "丙"), {"甲", "乙"}, 3)
    # 丙插在中间：DCG = 1 + D3，IDCG 仍按两槽 = 1 + D2
    interleaved = ndcg_at_k(("甲", "丙", "乙"), {"甲", "乙"}, 3)
    assert front == pytest.approx(1.0)
    assert interleaved == pytest.approx((1 + D3) / (1 + D2))
    assert interleaved < front


def test_ndcg_single_hit_at_third_place_is_half() -> None:
    # 手算：槽位 min(3, 1) = 1 ⇒ IDCG = 1；命中在第 3 名 ⇒ DCG = D3 = 0.5
    assert ndcg_at_k(("甲", "乙", "丙"), {"丙"}, 3) == pytest.approx(0.5)


def test_ndcg_zero_when_nothing_was_returned() -> None:
    # slots <= 0 这一支必须选边，而「一条都没交」得满分是唯一比报错更坏的选法
    assert ndcg_at_k((), {"甲"}, 3) == 0.0


def test_ndcg_requires_a_non_empty_expected_set() -> None:
    with pytest.raises(ValueError, match="期望集为空"):
        ndcg_at_k(("甲",), set(), 3)


def test_discount_of_first_place_is_exactly_one() -> None:
    # 独立核一遍折扣常量：写成 `log2(position)` 会让第一名除零
    assert pytest.approx(1.0) == D1
    assert pytest.approx(0.5) == D3


# --- 入参闸门 -------------------------------------------------------------------


@pytest.mark.parametrize("bad_k", [0, -1])
def test_non_positive_k_raises(bad_k: int) -> None:
    with pytest.raises(ValueError, match="k 必须是正整数"):
        recall_at_k(("甲",), {"甲"}, bad_k)


def test_boolean_k_raises_rather_than_meaning_top_one() -> None:
    # bool 是 int 子类：k=True 会被静默读成「只看第一名」，而写它的人想说的几乎肯定是忘了传
    with pytest.raises(ValueError, match="k 必须是正整数"):
        recall_at_k(("甲",), {"甲"}, True)


def test_non_integer_k_raises_rather_than_being_read_as_zero() -> None:
    with pytest.raises(ValueError, match="k 必须是正整数"):
        recall_at_k(("甲",), {"甲"}, "3")  # type: ignore[arg-type]


# --- ranking_from_scores -------------------------------------------------------


def test_scores_become_a_ranking_by_descending_score() -> None:
    assert ranking_from_scores([(1, 0.2), (2, 0.9), (3, 0.5)]) == (2, 3, 1)


def test_ties_are_broken_by_ascending_chunk_id() -> None:
    # 取向与 `retrieval/fuse.py` 一致；两处各写一套的话，同一候选集在融合层与评测层
    # 会得出两个名次，而差异只体现在金标数字上
    assert ranking_from_scores([(5, 1.0), (3, 1.0), (4, 2.0)]) == (4, 3, 5)


def test_an_empty_score_table_is_an_empty_ranking_not_an_error() -> None:
    # 「上游一条都没回」是合法结果，判它的是 precision / recall，不是折算名次这一步
    assert ranking_from_scores([]) == ()


def test_integer_scores_are_accepted() -> None:
    assert ranking_from_scores([(1, 3), (2, 5)]) == (2, 1)


def test_a_repeated_chunk_id_raises_before_sorting() -> None:
    # 「索引给了同一行两个分数」的形状；折进首见会让两份排序里出现一个不存在的名次
    with pytest.raises(ValueError, match="出现两次"):
        ranking_from_scores([(1, 0.5), (1, 0.9)])


def test_a_boolean_chunk_id_raises() -> None:
    with pytest.raises(ValueError, match="chunk_id 必须是整数"):
        ranking_from_scores([(True, 0.5)])


def test_a_non_integer_chunk_id_raises() -> None:
    with pytest.raises(ValueError, match="chunk_id 必须是整数"):
        ranking_from_scores([("7", 0.5)])


def test_a_boolean_score_raises() -> None:
    with pytest.raises(ValueError, match="score 必须是数字"):
        ranking_from_scores([(1, True)])


def test_a_non_numeric_score_raises() -> None:
    with pytest.raises(ValueError, match="score 必须是数字"):
        ranking_from_scores([(1, "high")])


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_a_non_finite_score_raises_because_the_order_would_be_unreproducible(bad: float) -> None:
    # NaN 参与比较时所有比较都是假，排序结果取决于实现的比较顺序 ⇒ 金标会随进程漂移
    with pytest.raises(ValueError, match="不是有限数"):
        ranking_from_scores([(1, 0.5), (2, bad)])


# --- rank_movement -------------------------------------------------------------


def test_movement_separates_a_drop_out_from_a_position_change() -> None:
    # before (a,b,c) / after (c,a,d)：b 是**消失**不是一次位移，d 是新增
    moved = rank_movement(("a", "b", "c"), ("c", "a", "d"))
    assert moved.shifts == (
        RankShift(key="a", before=1, after=2),
        RankShift(key="c", before=3, after=1),
    )
    assert moved.only_in_before == ("b",)
    assert moved.only_in_after == ("d",)


def test_shifts_are_ordered_by_the_before_side_rank() -> None:
    # 次序是硬编码的确定性要求：set 的迭代序进元组次序，同一个语料在两台机器上
    # 能产出两个都对但不同的字面值，而金标钉的是整个序列
    moved = rank_movement(("m", "z", "a"), ("a", "m", "z"))
    assert [shift.key for shift in moved.shifts] == ["m", "z", "a"]


def test_only_in_columns_follow_their_own_side_order_not_alphabetical() -> None:
    # 断的是「按各自侧名次升序」这条：有人顺手改成 sorted() 就会得到 (a, b)
    moved = rank_movement(("b", "a"), ("z",))
    assert moved.only_in_before == ("b", "a")


def test_promoted_and_demoted_counts_read_the_sign_correctly() -> None:
    moved = rank_movement(("a", "b", "c"), ("c", "a", "b"))
    # a: 1→2 下移；b: 2→3 下移；c: 3→1 上移
    assert moved.promoted == 1
    assert moved.demoted == 2
    assert moved.unmoved == 0


def test_unmoved_rows_are_counted_separately() -> None:
    moved = rank_movement(("a", "b"), ("a", "b"))
    assert moved.unmoved == 2
    assert moved.promoted == 0
    assert moved.demoted == 0
    assert moved.mean_abs_delta == 0.0


def test_mean_abs_delta_averages_over_shared_rows_only() -> None:
    # 手算：a 位移 1、c 位移 2 ⇒ (1 + 2) / 2 = 1.5；b 与 d 各在一侧，不进均值
    moved = rank_movement(("a", "b", "c"), ("c", "a", "d"))
    assert moved.mean_abs_delta == pytest.approx(1.5)


def test_mean_abs_delta_is_zero_when_there_is_nothing_to_compare() -> None:
    # 0.0 在这里是「无从比较」而不是「完全一致」，所以它必须与空 shifts 一起读
    moved = rank_movement(("a", "b"), ("x", "y"))
    assert moved.shifts == ()
    assert moved.mean_abs_delta == 0.0


def test_a_positive_delta_means_the_row_moved_up() -> None:
    # 方向写进属性而不是让每个读的人自己推：读反之后「顶上来了」与「压下去了」
    # 是两个都能自圆其说的结论，而金标里只有一个数
    assert RankShift(key="a", before=3, after=1).delta == 2
    assert RankShift(key="a", before=1, after=3).delta == -2


def test_two_identical_rankings_have_no_movement_at_all() -> None:
    moved = rank_movement(("a", "b", "c"), ("a", "b", "c"))
    assert moved.only_in_before == ()
    assert moved.only_in_after == ()
    assert all(shift.delta == 0 for shift in moved.shifts)


def test_movement_works_on_version_coordinates() -> None:
    before = ((7, 101), (7, 102), (9, 200))
    after = ((9, 200), (7, 101), (7, 102))
    moved = rank_movement(before, after)
    assert moved.only_in_before == ()
    assert moved.only_in_after == ()
    assert moved.shifts[0] == RankShift(key=(7, 101), before=1, after=2)


def test_a_duplicated_row_on_the_before_side_raises() -> None:
    # 重复元素让「名次无从定义」：折成首见会凭空少一条候选，读起来像一次消失
    with pytest.raises(ValueError, match="before 侧"):
        rank_movement(("a", "a", "b"), ("b", "a"))


def test_a_duplicated_row_on_the_after_side_raises() -> None:
    with pytest.raises(ValueError, match="after 侧"):
        rank_movement(("a", "b"), ("b", "b"))


def test_movement_of_two_empty_rankings_is_empty_rather_than_an_error() -> None:
    moved = rank_movement((), ())
    assert moved == RankMovement(shifts=(), only_in_before=(), only_in_after=())
