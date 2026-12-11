"""token 误差这把尺子（清单 10 + 清单 19 的纯函数半边）。

`ESTIMATOR_V1`「高估中文 1.2-1.6 倍」在 CLAUDE.md 里是**推算**。本模块是量它的算式，
因此用例钉的是「算式没算反」而不是「结果必须是 1.4」：方向由样本计数得出，
写死方向就是把那句未证的推算搬进断言，此后量出什么都绿。
"""

from __future__ import annotations

import dataclasses

import pytest

from kb.evaluation.tokens import (
    DIRECTION_TOLERANCE,
    TOP_QUANTILE,
    Direction,
    TokenCalibration,
    TokenSample,
    _nearest_rank,
    calibrate,
    collect,
)
from kb.services.chunking.tokens import estimate_token_count


def _sample(text: str, actual: int) -> TokenSample:
    return TokenSample(text=text, actual=actual)


def test_the_ratio_is_estimated_over_actual_not_the_other_way_round() -> None:
    """量纲钉死：`ratio = 估算 / 真实`。取反就把高估报成低估（清单 10 的后半句）。

    六个中文字估 6、上游报 4，只有 1.5 这一个数是对的；0.666… 是反向的读数。
    """
    sample = _sample("差旅报销标准", 4)
    assert sample.estimated == 6
    assert sample.ratio == pytest.approx(1.5)
    assert sample.ratio > 1.0


def test_the_estimated_side_is_recomputed_from_the_text_not_supplied_by_the_caller() -> None:
    """`estimated` 是 property，不是字段。

    字段化就开出一个「把 `chunk.token_count` 抄进来」的口子，而那一列可能是**旧估算器版本**
    写的——量出来的倍数会被归给一套我们压根没跑过的规则。
    """
    names = {field.name for field in dataclasses.fields(TokenSample)}
    assert names == {"text", "actual"}
    with pytest.raises(TypeError):
        TokenSample(text="甲", actual=4, estimated=99)  # type: ignore[call-arg]
    assert _sample("hello world", 4).estimated == estimate_token_count("hello world")


def test_a_non_positive_actual_is_rejected_before_it_divides() -> None:
    with pytest.raises(ValueError, match="正整数"):
        _sample("甲", 0)
    with pytest.raises(ValueError, match="正整数"):
        _sample("甲", -4)
    with pytest.raises(ValueError, match="正整数"):
        _sample("甲", 4.0)
    with pytest.raises(ValueError, match="正整数"):
        _sample("甲", True)


def test_a_sample_without_text_cannot_produce_a_ratio() -> None:
    with pytest.raises(ValueError, match="正文为空"):
        _sample("   ", 4)


def test_collect_keeps_only_rows_the_upstream_actually_answered() -> None:
    usable, unusable = collect([("差旅报销标准", 4), ("hello world", 4)])
    assert [sample.actual for sample in usable] == [4, 4]
    assert unusable == ()


def test_a_row_missing_usage_is_reported_and_never_defaults_to_one() -> None:
    """清单 19 的纯函数半边：上游没给 usage 的样本**进不了**误差报告。

    按缺省 1 算会得出一个「估算值 / 1」的巨大比值，读起来像估算器坏得离谱；
    按 0 算直接除零。两条都不对，正解是把它剔出去并说清是第几条。
    """
    usable, unusable = collect([("差旅报销标准", None)])
    assert usable == ()
    assert len(unusable) == 1
    assert "上游未返回 usage" in unusable[0]


def test_collect_reasons_carry_one_based_row_numbers() -> None:
    """报告「有 3 条没用量到」而说不出是哪三条，等于没报告。"""
    _, unusable = collect(
        [
            ("甲", 4),
            ("   ", 4),
            ("乙", "4"),
            ("丙", 0),
            ("丁", True),
            ("戊",),
            ["己", 4],
        ]
    )
    assert [line.split("：", 1)[0] for line in unusable] == [
        "第 2 条",
        "第 3 条",
        "第 4 条",
        "第 5 条",
        "第 6 条",
        "第 7 条",
    ]
    assert "二元组" in unusable[4]
    assert len(unusable) == 6


def test_calibrating_no_samples_refuses_to_report_agreement() -> None:
    """空集下的「均值 1.0 / 方向一致」是本轮最想要的假绿形状。"""
    with pytest.raises(ValueError, match="没测出来"):
        calibrate(())


def test_a_pure_overestimate_set_reports_overestimate_and_zero_under() -> None:
    """方向是**算出来的**：把 `>` 写成 `<` 这一条就会红（M 变异锚）。"""
    samples = [_sample("差旅报销标准", 4), _sample("一二三", 2)]
    read = calibrate(samples)
    assert [round(ratio, 4) for ratio in read.ratios] == [1.5, 1.5]
    assert read.overestimated == 2
    assert read.underestimated == 0
    assert read.within_tolerance == 0
    assert read.direction is Direction.OVERESTIMATE


def test_a_pure_underestimate_set_reports_the_opposite_direction() -> None:
    samples = [_sample("abcdef", 4), _sample("hello world", 6)]
    read = calibrate(samples)
    assert read.overestimated == 0
    assert read.underestimated == 2
    assert read.direction is Direction.UNDERESTIMATE


def test_a_mixed_set_refuses_to_name_one_direction() -> None:
    """两侧都越过容差时报单一方向，就是把混合内容说成一边倒。"""
    samples = [
        _sample("abcdef", 4),  # 0.5
        _sample("hello world", 4),  # 1.0
        _sample("差旅报销标准", 4),  # 1.5
        _sample("一二三", 2),  # 1.5
    ]
    read = calibrate(samples)
    assert read.direction is Direction.MIXED
    assert (read.overestimated, read.underestimated, read.within_tolerance) == (2, 1, 1)


def test_a_ratio_inside_tolerance_counts_as_matched_and_not_as_a_direction() -> None:
    samples = [_sample("一二三", 3)]
    read = calibrate(samples)
    assert read.ratios == (1.0,)
    assert read.direction is Direction.MATCHED
    assert read.within_tolerance == 1
    assert (read.overestimated, read.underestimated) == (0, 0)


def test_the_tolerance_boundary_is_exclusive_on_both_sides() -> None:
    """恰好落在 `1 ± DIRECTION_TOLERANCE` 上算「持平」，不算越界。

    写成闭区间会让边界值进方向计数，而方向是这份报告唯一的结论栏。
    两条都先断言比值**正好**落在边界上——不先钉住这个前提，用例会在浮点没对齐时
    因为「其实越界了」而红，把故障指向比较符。
    """
    upper = TokenSample(text="甲" * 42, actual=40)
    assert upper.ratio == 1.0 + DIRECTION_TOLERANCE
    assert calibrate([upper]).direction is Direction.MATCHED

    lower = TokenSample(text="甲" * 38, actual=40)
    assert lower.ratio == 1.0 - DIRECTION_TOLERANCE
    assert calibrate([lower]).direction is Direction.MATCHED

    just_over = TokenSample(text="甲" * 43, actual=40)
    assert calibrate([just_over]).direction is Direction.OVERESTIMATE


def test_the_quantile_and_median_pick_real_sample_values_without_interpolating() -> None:
    """插值会造出一个任何一次真实调用都没产生过的数。"""
    samples = [
        _sample("abcdef", 4),  # 0.5
        _sample("hello world", 4),  # 1.0
        _sample("差旅报销标准", 4),  # 1.5
        _sample("一二三", 1),  # 3.0
    ]
    read = calibrate(samples)
    assert read.ratios == pytest.approx((0.5, 1.0, 1.5, 3.0))
    assert read.mean_ratio == pytest.approx(1.5)
    assert read.median_ratio == pytest.approx(1.0)
    assert read.top_ratio == pytest.approx(3.0)
    assert read.spread == (pytest.approx(0.5), pytest.approx(3.0))


def test_a_single_sample_reports_itself_for_every_quantile() -> None:
    """n=1 时中位数与分位数都必须是那个值。

    `_nearest_rank` 里不夹 `max(position, 1)` 的话，`quantile=0` 会算出 index=-1 而
    **静默拿到最大值**——那是个方向完全反了的读数，且在 n=1 上看不出来，所以两个
    分位点都要钉。
    """
    read = calibrate([_sample("差旅报销标准", 4)])
    assert read.samples == 1
    assert read.median_ratio == read.top_ratio == read.ratios[0] == pytest.approx(1.5)


def test_the_top_quantile_is_the_configured_one_and_not_a_hardcoded_ninety_five() -> None:
    samples = [_sample("一二三", 3), _sample("差旅报销标准", 4)]
    read = calibrate(samples)
    assert TOP_QUANTILE == 0.90
    assert read.top_ratio == pytest.approx(1.5)


def test_ratios_are_sorted_before_any_quantile_is_taken() -> None:
    """不排序时 n=2 的中位数会拿到 3.0（第一个入参）而不是 0.5——这才是这条在断的东西。"""
    samples = [
        _sample("一二三", 1),  # 3.0，故意放最前
        _sample("abcdef", 4),  # 0.5
    ]
    read = calibrate(samples)
    assert read.ratios == pytest.approx((0.5, 3.0))
    assert read.median_ratio == pytest.approx(0.5)
    assert read.top_ratio == pytest.approx(3.0)
    assert read.spread == (pytest.approx(0.5), pytest.approx(3.0))


def test_the_nearest_rank_helper_never_wraps_to_the_maximum() -> None:
    """`_nearest_rank` 的 clamp 只在 quantile=0 时生效，`calibrate` 走不到那一支。

    既然留着这个分支就钉一次：`ratios[-1]` 是**最大值**，方向完全反了，而它在小样本上
    看起来仍是「一个合理的分位数」。
    """
    ratios = (0.5, 1.0, 3.0)
    assert _nearest_rank(ratios, 0.0) == 0.5
    assert _nearest_rank(ratios, 1.0) == 3.0
    with pytest.raises(ValueError, match="没有样本"):
        _nearest_rank((), 0.5)


def test_the_calibration_refuses_a_hand_assembled_inconsistency() -> None:
    with pytest.raises(ValueError, match="样本数为 0"):
        TokenCalibration(0, (), 1.0, 1.0, 1.0, 0, 0, 0, Direction.MATCHED)
    with pytest.raises(ValueError, match="比值条数不符"):
        TokenCalibration(2, (1.0,), 1.0, 1.0, 1.0, 1, 0, 1, Direction.MATCHED)
    with pytest.raises(ValueError, match="凑满样本数"):
        TokenCalibration(2, (1.0, 1.0), 1.0, 1.0, 1.0, 1, 0, 0, Direction.OVERESTIMATE)
    with pytest.raises(ValueError, match="升序"):
        TokenCalibration(2, (1.5, 1.0), 1.25, 1.0, 1.5, 1, 0, 1, Direction.OVERESTIMATE)
