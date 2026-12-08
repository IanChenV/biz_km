"""token 估算器 `ESTIMATOR_V1`：本机没有 Qwen 词表时的唯一预算口径。

它不是计费口径，也不参与行身份（`text_sha256` 只看文本），只决定「这块该在哪里切」。
之所以不留 0、也不在这里调远程接口：留 0 会让下游要么当真实值用、要么各自再估一套；
远程 count 是逐条 HTTP 调用，一篇满上限的文档能打出上万个请求。
`dashscope` 的 `tokenization.count` 本机实测就是后者。
"""

from __future__ import annotations

import pytest

from kb.services.chunking.tokens import ESTIMATOR_VERSION, estimate_token_count


def test_empty_and_blank_text_cost_nothing() -> None:
    assert estimate_token_count("") == 0
    assert estimate_token_count("   \n\t ") == 0


def test_cjk_characters_cost_one_token_each() -> None:
    """真实 BPE 对中文约 0.6-0.9 token/字，取 1.0 是刻意偏保守：块只会切小不会撑爆。"""
    assert estimate_token_count("差旅报销制度") == 6
    assert estimate_token_count("员工出差需提前申请") == 9


def test_cjk_punctuation_costs_a_token_fullwidth_space_does_not() -> None:
    """句号、顿号在真实词表里各占一个 token，不该被当成「标点免费」。"""
    assert estimate_token_count("报销。") == 3
    assert estimate_token_count("甲、乙；丙") == 5
    assert estimate_token_count("甲　乙") == 2  # U+3000 全角空格是空白


def test_ascii_runs_cost_one_token_per_four_characters() -> None:
    assert estimate_token_count("a") == 1
    assert estimate_token_count("abcd") == 1
    assert estimate_token_count("abcde") == 2
    assert estimate_token_count("abcdefgh") == 2
    assert estimate_token_count("2026") == 1
    # 逐字符计费会把一整段英文放大四倍，块会碎得没有语义
    assert estimate_token_count("a" * 400) == 100


def test_punctuation_breaks_an_ascii_run_and_costs_itself() -> None:
    """`get_user_name` 在 BPE 里确实是多段，不该按「一个长词」算成 1。"""
    assert estimate_token_count("get_user_name") == 5
    assert estimate_token_count("travel-expense") == 5
    assert estimate_token_count("name: dept") == 3


def test_other_symbols_cost_one_token_each() -> None:
    assert estimate_token_count("😀") == 1
    assert estimate_token_count("a😀b") == 3


def test_mixed_text_combines_all_three_coefficients() -> None:
    """中英混排是本项目的主形态，三段系数必须同时生效。"""
    # 员工出差需提前(7) + 3(1) + 天(1) + travel(2) -(1)expense(2) + 申请(2) 。(1) = 17
    assert estimate_token_count("员工出差需提前 3 天 travel-expense 申请。") == 17


def test_line_breaks_do_not_add_tokens() -> None:
    """换行是排版，不是内容：同一段文字加不加换行必须同值。"""
    flat = estimate_token_count("第一段内容较长需要切分第二段内容也较长")
    wrapped = estimate_token_count("第一段内容较长需要切分\n\n第二段内容也较长\n")

    assert wrapped == flat


def test_the_estimator_is_a_pure_function_of_its_input() -> None:
    text = "差旅报销需发票。amount 1200 CNY"

    assert estimate_token_count(text) == estimate_token_count(text)
    assert isinstance(estimate_token_count(text), int)


@pytest.mark.parametrize(
    ("head", "tail"),
    [
        ("差旅", "报销"),
        ("abc", "def"),
        ("abc", "差旅"),
        ("差旅", "abc"),
        ("", "x"),
    ],
)
def test_the_estimator_is_monotonic_under_appending(head: str, tail: str) -> None:
    """贪心装箱的终止性依赖单调：加字只会让估算不变或变大，绝不会变小。"""
    assert estimate_token_count(head + tail) >= estimate_token_count(head)


def test_a_non_string_input_is_a_type_error() -> None:
    """收 int 会算出「0 token 的正文」并让整篇文档挤成一块。"""
    with pytest.raises(TypeError, match="字符串"):
        estimate_token_count(None)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="字符串"):
        estimate_token_count(42)  # type: ignore[arg-type]


def test_the_pure_cjk_estimate_equals_the_character_count() -> None:
    """系数钉在 1.0：有人改成 0.5 时这条先炸，而不是让全库块大小静默翻倍。"""
    text = "本公司员工出差需提前在系统内提交申请并附行程单据"

    assert estimate_token_count(text) == len(text)


def test_the_estimator_version_is_recorded() -> None:
    """估算口径要有版本号：将来接真分词器时，历史 `token_count` 才分得清是哪套算的。"""
    assert ESTIMATOR_VERSION == 1
