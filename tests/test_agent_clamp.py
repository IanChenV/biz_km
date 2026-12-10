"""给模型的文本只有一个限量闸，而「截了」这件事必须自己说出来。

这一层挡的静默形状是**截断无声**：`agent_tool_result_max_chars` 把一段报销台账切掉尾巴，
模型看到的是「差旅 1288.55 元（限额 1000.00 元，超」——它不会报错，会照这段残缺文本继续
推理，而我们这边连一个码都不发，看板上那次截断不存在。

所以两件事各一条用例：截了要发 `tool_output_truncated`（码由工具侧挂，见
`test_agent_expense.py`），以及**没截就一个字都不许动**（追加尾巴话术到一条不需要截断的
文本，等于每次问答都告诉模型「你看到的是残缺版」）。
"""

from __future__ import annotations

import pytest

from kb.services.agent.tools.clamp import (
    CLAMP_NOTE,
    MIN_MODEL_TEXT_CHARS,
    clamp_model_text,
    require_model_text_budget,
)


def test_a_text_that_fits_is_returned_unchanged() -> None:
    """没截断就原样交出：尾巴话术只在真截断时才追加。

    正对照在下面三条——它们证明「恒追加」这个变异会红。
    """
    text = "报销台账三条。"
    assert clamp_model_text(text, 100) == (text, False)
    assert CLAMP_NOTE not in text


def test_truncating_keeps_the_head_and_says_so() -> None:
    """截断只砍尾巴，并在**限量之内**补一句「已截断」。

    砍头是错的：工具产出的文本按「结论在前、明细在后」排（`expense.render_model_text`），
    砍头等于专门保留明细、专门丢掉结论。补的那句话术必须计入长度，否则「限量」就不是限量——
    模型看到的字节数反而超过配置值。
    """
    text = "".join(
        f"第{n}项；" for n in range(60)
    )  # 274 字，且不重复——重复串会让「尾部仍在」看不出来

    kept, truncated = clamp_model_text(text, 120)

    assert truncated is True
    assert len(kept) == 120
    # 103 是字面量而不是算出来的：限量 120、话术 17，正文额度就是 103。
    # 断 `len(kept) == 120` 挡不住「追加话术而不扣正文额度」那个变异——那样总长会变成 137，
    # 而 137 恰好也是这条断言能抓住的；但把正文额度写成字面量，改话术的人会立刻看到两个数要一起动。
    assert kept == f"{text[:103]}{CLAMP_NOTE}"
    assert text[103:] not in kept


def test_the_boundary_is_inclusive_not_one_char_early() -> None:
    """恰好等于限量不算截断（`<=` 而不是 `<`）——差一个字符就发一次假降级。

    假降级的代价不只是多一个码：`is_degraded` 是 `qa_message` 落库的那一列，看板上的
    「降级率」会随一次配置微调整体抬升，而没人能从曲线看出发生了什么。
    """
    text = "字" * 160
    assert clamp_model_text(text, 160) == (text, False)

    kept, truncated = clamp_model_text("字" * 161, 160)
    assert truncated is True
    assert len(kept) == 160


def test_a_budget_too_small_to_carry_the_note_is_refused() -> None:
    """限量小到连话术都装不下时在**构造期**拒，而不是运行期截出一个只有话术的字符串。

    后者的形状是「工具每次都返回同一句话，看起来像上游空了」——排查方向被指到网关，
    而真正的成因是一行配置。`require_model_text_budget` 是给工具构造函数用的同一个判据，
    两处共用（判据只有一份，`clamp_model_text` 内部也调它）。
    """
    with pytest.raises(ValueError, match="agent_tool_result_max_chars"):
        require_model_text_budget(1)
    with pytest.raises(ValueError, match="agent_tool_result_max_chars"):
        clamp_model_text("甲" * 100, 1)

    assert require_model_text_budget(MIN_MODEL_TEXT_CHARS) == MIN_MODEL_TEXT_CHARS
    # 下限必须真能装下话术，否则上面那条拒的是「太小的数」而不是「装不下的数」
    assert len(CLAMP_NOTE) < MIN_MODEL_TEXT_CHARS


def test_the_budget_is_a_positive_integer_not_a_truthy_value() -> None:
    """`bool` 不是 `int` 的同族（`tool.py` 口径 2 同一处坑），空串/None 一律拒。

    放过一个 `max_chars=True` 的下场是「限量 1 个字符」——每次工具调用都返回同一句话术，
    而代码里那行配置看起来是「开/关」而不是一个数。
    """
    for bad in (True, None, "100", 0, -1, 3.5):
        with pytest.raises(ValueError, match="agent_tool_result_max_chars"):
            require_model_text_budget(bad)  # type: ignore[arg-type]
