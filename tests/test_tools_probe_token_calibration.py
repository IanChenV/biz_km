"""标定探针的结算层：「上游没回 usage」的样本**进不了**误差报告。

`tools/probe_token_calibration.py` 不进 `make test`（无凭据、无网络）。算式本身住在
`evaluation/tokens.py`（纯函数，已有逐格用例），所以本文件的正确性问题只有一个方向：**不可用的
读数有没有被当成可用**。那件事最坏的形状不是报错，而是一个看起来完全正常的结论：

- 缺 usage 时补 0 ⇒ 比值是 `估算 / 0`，报告要么炸要么印出一个无穷大；
- 缺 usage 时补 1 ⇒ 「估算与上游一致」，而那条 `chunking/tokens.py` 里未证的「高估 1.2-1.6 倍」
  就被这份报告**确认**了；
- `calibrate` 在空集上抛 ⇒ 若不接住，探针退栈；若接住后写成「一致」，就是计划 R4 点名的假绿。

因此这里钉三层：`run_probe` 的**编排**（对照一发在前、prompt 逐字等于正文、复测锚在同一串）；
四问的**每一支结算**（含「账不符」那个真能出现的不一致）；最后一跳是假的**真链**（真
`run_call` + 真 `BailianChatClient` + 真 `chunk_usage`），因为「wire 名 `prompt_tokens` 落成
`input_tokens`」与「回包没有 usage 落成 `NO_USAGE` 而不是 `OK`」这两条只能在真构造上验。

判定表里的 note 由被验模块自己产出：失败走 `_failure`，OK 与 NO_USAGE 的串在本文件顶部各写一次，
并由 `test_the_notes_the_report_prints_are_the_module_s_own` 与真链逐字对齐——两边各拼各的就会
一起错成装饰（改了文案而用例照绿，或用例发明了报告里不会出现的形状）。
"""

from __future__ import annotations

import ast
from pathlib import Path

import httpx
import openai
import pytest

import kb.tools.probe_token_calibration as probe_module
from kb.core.config import Settings
from kb.llm.call import ModelCallError
from kb.llm.policy import Action, FailureKind
from kb.services.chunking.tokens import ESTIMATOR_VERSION
from kb.tools.probe_token_calibration import (
    ASCII_SAMPLES,
    CONTROL_LABEL,
    CONTROL_PROMPT,
    FLOOR_ESTIMATED,
    FLOOR_LABEL,
    FLOOR_TEXT,
    MIXED_SAMPLES,
    SAMPLES,
    Group,
    Outcome,
    ProbeCall,
    ProbePoint,
    Prober,
    Reading,
    Run,
    Verdict,
    build_context,
    main,
    make_prober,
    render_report,
    run_probe,
    settle_floor,
    settle_ratio,
    settle_stability,
    settle_usage,
)
from stubs import DecisionTransportStub, chat_completion, chat_usage

#: 凭据哨兵值：断「报告不带 key」用的就是这一串，改它会让那条断言变成装饰。
_FAKE_KEY = "sk-probe-secret-must-not-leak"
#: 状态码从这里读，路径本身不参与判定，但不能没有（httpx 会拒）。
_PROBE_URL = "https://dashscope.invalid/compatible-mode/v1/chat/completions"
#: 与 `Settings.llm_model` 的默认值一致；`--model` 那条用例改的就是一串之差的另一个值。
_MODEL = "qwen3.8-flash"
#: `make_prober` 内部的两条 note（没有出口，故在本文件写一次），由真链用例逐字核对。
_OK_NOTE = "上游报 {actual} token"
_NO_USAGE_NOTE = "回包里没有可用的 input_tokens（无 usage 块，或值不是非负整数）"


def _ok_point(label: str, actual: int) -> ProbePoint:
    return ProbePoint(label, Outcome.OK, _OK_NOTE.format(actual=actual), actual)


def _no_usage_point(label: str) -> ProbePoint:
    return ProbePoint(label, Outcome.NO_USAGE, _NO_USAGE_NOTE)


def _failure_point(label: str, kind: FailureKind) -> ProbePoint:
    """失败点的文案由 `_failure` 决定——它在用例里被重新拼一遍就永远验不到报告。"""
    return probe_module._failure(ProbeCall(label=label, prompt=""), _model_error(kind))


def _rejected(label: str) -> ProbePoint:
    return _failure_point(label, FailureKind.BAD_REQUEST)


def _inconclusive(label: str) -> ProbePoint:
    return _failure_point(label, FailureKind.RATE_LIMITED)


def _model_error(kind: FailureKind) -> ModelCallError:
    return ModelCallError("探测失败", model=_MODEL, attempt=1, kind=kind, action=Action.FAIL_FAST)


def _reading(spec_index: int, point: ProbePoint) -> Reading:
    """按 `SAMPLES` 下标取规格，按给定的点结账——两者必须同 label，否则报告在骗人。"""
    spec = SAMPLES[spec_index]
    assert point.label == spec.label
    return Reading(spec, point)


#: `_run` 的「这一格没给」哨件。**不能拿 `None` 当缺省**：`Run.control` 的 `None` 正是有一格
#: 要造的形状（对照缺席，归因必须退回「没有可依据的对照读数」而不是猜「凭据坏了」），
#: 用 `None` 兜默认就把那一格永久盖掉了——而 `run_probe` 恒先发对照，构造不出它。
_UNSET = object()


def _run(
    readings: tuple[Reading, ...],
    *,
    control: ProbePoint | object | None = _UNSET,
    floor: ProbePoint | object = _UNSET,
    retest: ProbePoint | None = None,
) -> Run:
    """只装两发样本的一轮。control / floor 给默认值是为了让「这一问与它们无关」这件事在用例里
    看不出来——无关也得有值，否则必填位会把每条用例拖成六行。"""
    return Run(
        control=_ok_point(CONTROL_LABEL, 7) if control is _UNSET else control,
        samples=readings,
        floor=_ok_point(FLOOR_LABEL, 23) if floor is _UNSET else floor,
        retest=retest,
    )


def _readings(*pairs: tuple[int, ProbePoint]) -> tuple[Reading, ...]:
    return tuple(_reading(index, point) for index, point in pairs)


class TableProber:
    """按 label 查表的假 Prober，并记下每一发收到的完整形状。"""

    def __init__(self, table: dict[str, ProbePoint]) -> None:
        self._table = table
        self.seen: list[ProbeCall] = []

    def __call__(self, call: ProbeCall) -> ProbePoint:
        self.seen.append(call)
        return self._table[call.label]


def _retest_label(label: str) -> str:
    """复测那一发的 label。分隔串在本文件写第二次，是为了让「模块改了拼接方式」直接红
    （`run_probe` 会按新串查表 → KeyError），而不是让复测那一发被兜成默认值。"""
    return f"{label} · 复测"


def _half(spec_label: str) -> int:
    """上游报「估算值的一半」，于是比值约 2、方向高估。

    取一半而不是等值是刻意的——`ratio == 1.0` 时「比值算反了」看不出来（1 的倒数还是 1），
    而本探针最坏的方向错误正是把高估报成低估。地板正文只有一个汉字，估算 1，故取下界 1。
    """
    spec = next(item for item in SAMPLES if item.label == spec_label)
    return max(spec.estimated // 2, 1)


def _green_table() -> dict[str, ProbePoint]:
    """全绿的一轮：每发都回 usage，且回的是估算值的一半（口径见 `_half`）。"""
    table = {spec.label: _ok_point(spec.label, _half(spec.label)) for spec in SAMPLES}
    table[CONTROL_LABEL] = _ok_point(CONTROL_LABEL, 7)
    table[FLOOR_LABEL] = _ok_point(FLOOR_LABEL, 23)
    anchor = SAMPLES[0]
    table[_retest_label(anchor.label)] = _ok_point(_retest_label(anchor.label), _half(anchor.label))
    return table


def _round(overrides: dict[str, ProbePoint] | None = None) -> tuple[TableProber, Run]:
    table = {**_green_table(), **(overrides or {})}
    prober = TableProber(table)
    return prober, run_probe(prober)


def _verdicts(run: Run) -> tuple[Verdict, ...]:
    return (settle_usage(run), settle_ratio(run), settle_floor(run), settle_stability(run))


def _settings(**overrides: object) -> Settings:
    return build_context(dashscope_api_key=_FAKE_KEY, **overrides)


def _spec(settings: Settings) -> probe_module.ChatSpec:
    return probe_module.chat_spec_from_profile(probe_module.default_profile_from_settings(settings))


def _prober_with(stub: DecisionTransportStub) -> Prober:
    return make_prober(_settings(), client=stub)


# ---------------------------------------------------------------------------
# 编排：对照在前、prompt 就是正文、复测锚在同一串
# ---------------------------------------------------------------------------


def test_the_control_hop_precedes_every_sample() -> None:
    """口径 7：对照在**所有样本之前**发一发，而不是每次失败后补一发。

    与 `probe_embeddings.py` 的刻意分歧——那里批大小是自变量，「第 64 批失败时上游还活着吗」只能
    在失败那一刻问；这里所有样本共用一把 key 与一条地址，失败后各补一次会把 N 次失败变成 2N 次
    请求，而第二次起零增量信息。
    """
    prober, _ = _round({spec.label: _rejected(spec.label) for spec in SAMPLES})

    assert [call.label for call in prober.seen].count(CONTROL_LABEL) == 1
    assert prober.seen[0].label == CONTROL_LABEL
    assert prober.seen[0].prompt == CONTROL_PROMPT
    assert len(prober.seen) == 1 + len(SAMPLES) + 1  # 对照 + 样本 + 地板，且没有可用锚点故不复测


def test_the_round_order_is_control_samples_floor_then_retest() -> None:
    """顺序进报告，也进「这一轮到底敲了几发」的账。"""
    prober, run = _round()
    labels = [call.label for call in prober.seen]

    assert labels == [
        CONTROL_LABEL,
        *[spec.label for spec in SAMPLES],
        FLOOR_LABEL,
        _retest_label(SAMPLES[0].label),
    ]
    assert run.retest is not None
    assert [r.spec.label for r in run.samples] == [spec.label for spec in SAMPLES]


def test_every_prompt_is_the_sample_text_itself() -> None:
    """口径 2：一个字都不加。任何引导语都进 `input_tokens`，也就是进分母，把比值往「估算准」推。"""
    prober, _ = _round()
    prompts = {call.label: call.prompt for call in prober.seen}

    for spec in SAMPLES:
        assert prompts[spec.label] == spec.text
    assert prompts[FLOOR_LABEL] == FLOOR_TEXT
    assert prompts[CONTROL_LABEL] == CONTROL_PROMPT


def test_the_retest_asks_the_very_same_string_again() -> None:
    """复测必须发**同一串正文**：换了文本就量不出「上游按什么改分词」，只量出文本不同。"""
    prober, run = _round()
    anchor = run.samples[0]
    retest = [call for call in prober.seen if call.label == _retest_label(anchor.spec.label)]

    assert len(retest) == 1
    assert retest[0].prompt == anchor.spec.text


def test_a_run_without_any_usable_sample_is_not_retested() -> None:
    """锚点取「第一个拿到 usage 的样本」。一条都没有时复测那一发没有意义，也不该发。

    判定表里**留着**复测那一发的键（全绿表底）：若编排漏了那个判据而真发出去，查表会成功、
    不会 KeyError，只有下面第二条断言抓得到。
    """
    prober, run = _round({spec.label: _no_usage_point(spec.label) for spec in SAMPLES})
    labels = [call.label for call in prober.seen]

    assert run.retest is None
    assert _retest_label(SAMPLES[0].label) not in labels
    assert labels.count(FLOOR_LABEL) == 1


def test_an_unmapped_label_is_a_keyerror_not_a_default() -> None:
    """查不到就炸：兜成「大概可用」等于判定少敲一发而结论照抄，正是本探针要防的形状。"""
    prober = TableProber({CONTROL_LABEL: _ok_point(CONTROL_LABEL, 7)})

    with pytest.raises(KeyError):
        prober(ProbeCall(label="没有这一发", prompt="正文"))


# ---------------------------------------------------------------------------
# 问题一：这条通路到底回不回 usage
# ---------------------------------------------------------------------------


def test_no_usage_at_all_is_a_finding_not_a_failure() -> None:
    """「跑通了但一条 usage 都没拿到」是**可用结论**（答的是换通路），与「没凭据」是两条待办。

    两者混成一句，缺 key 就会被读成「上游不回 usage」——那是一条假的重构依据。
    """
    run = _run(_readings((5, _no_usage_point(SAMPLES[5].label))))
    verdict = settle_usage(run)

    assert verdict.conclusive
    assert "**不回**" in verdict.statement
    assert "这条路量不了" in verdict.statement


def test_full_usage_coverage_is_the_only_anchored_conclusion() -> None:
    run = _run(_readings((5, _ok_point(SAMPLES[5].label, 110))))

    assert settle_usage(run).conclusive
    assert "**回**" in settle_usage(run).statement
    assert "下面的倍数报告有锚点" in settle_usage(run).statement


def test_partial_usage_coverage_is_not_an_average() -> None:
    """一批请求里有的回有的不回 → 任何均值都建立在不稳定的锚点上，不能报。"""
    run = _run(
        _readings(
            (5, _ok_point(SAMPLES[5].label, 110)),
            (6, _no_usage_point(SAMPLES[6].label)),
        )
    )
    verdict = settle_usage(run)

    assert not verdict.statement.startswith("**回**")
    assert verdict.statement.startswith("**未实测**")
    assert "1 发回了 usage、1 发没回" in verdict.statement
    assert SAMPLES[6].label in verdict.statement


def test_a_dead_control_reattributes_every_failure() -> None:
    """一发样本都没跑通 + 对照也失败 → 说的是凭据或端点，与 token 计数无关。"""
    run = _run(
        _readings(
            (5, _inconclusive(SAMPLES[5].label)),
            (6, _inconclusive(SAMPLES[6].label)),
        ),
        control=_inconclusive(CONTROL_LABEL),
    )
    verdict = settle_usage(run)

    assert not verdict.conclusive
    assert "最小对照同样失败" in verdict.statement
    assert "说的是凭据或端点，不是 token 计数" in verdict.statement


def test_a_live_control_under_rejections_blames_the_shape_not_the_key() -> None:
    run = _run(
        _readings((5, _rejected(SAMPLES[5].label))),
        control=_ok_point(CONTROL_LABEL, 7),
    )

    assert "而最小对照活着" in settle_usage(run).statement
    assert "是这些请求的形状被拒，不是凭据坏了" in settle_usage(run).statement


def test_a_missing_control_leaves_the_round_unattributed() -> None:
    """`Run.control` 为 None 在真 `run_probe` 里不可能出现（对照恒先发），它是**用例造得出的
    那一格**：没有可依据的对照读数时，探针不能猜「大概是凭据坏了」。"""
    run = _run(_readings((5, _rejected(SAMPLES[5].label))), control=None)

    assert "且没有可依据的对照读数" in settle_usage(run).statement


# ---------------------------------------------------------------------------
# 问题二：倍数与方向（按组各报一份）
# ---------------------------------------------------------------------------


def test_a_sample_without_usage_is_never_a_denominator() -> None:
    """清单 19 的正身：NO_USAGE 那一发既不进样本数，也不进分组计数。"""
    run = _run(
        _readings(
            (5, _ok_point(SAMPLES[5].label, _half(SAMPLES[5].label))),
            (6, _no_usage_point(SAMPLES[6].label)),
        )
    )
    verdict = settle_ratio(run)

    assert verdict.conclusive
    assert "合并 1 条" in verdict.statement
    assert "ascii 1 条" in verdict.statement
    assert SAMPLES[6].label not in verdict.statement


def test_the_direction_comes_from_the_samples_not_from_a_literal() -> None:
    """把方向比反就是把高估报成低估（清单 10 的探针侧）。写死「高估」的用例挡不住它。"""
    low = _run(_readings((5, _ok_point(SAMPLES[5].label, SAMPLES[5].estimated * 3))))
    high = _run(_readings((5, _ok_point(SAMPLES[5].label, max(SAMPLES[5].estimated // 3, 1)))))

    assert "**underestimate**" in settle_ratio(low).statement
    assert "**overestimate**" in settle_ratio(high).statement


def test_the_ratio_report_is_labelled_a_lower_bound() -> None:
    """口径 5：`input_tokens` 含 chat 模板与协议开销而估算只数正文 ⇒ 分母被垫高 ⇒ 比值偏小。"""
    run = _run(_readings((5, _ok_point(SAMPLES[5].label, _half(SAMPLES[5].label)))))
    statement = settle_ratio(run).statement

    assert "这是**下界**" in statement
    assert "不足以支撑改系数" in statement
    assert f"ESTIMATOR_VERSION={ESTIMATOR_VERSION}" in statement


def test_a_group_with_no_data_is_said_out_loud() -> None:
    """只有 ASCII 组有数据时，中文组要印「无量」而不是从分组串里消失——消失就是「只量过 ASCII
    的数被当成通量结论」的字面形状。"""
    run = _run(_readings((5, _ok_point(SAMPLES[5].label, _half(SAMPLES[5].label)))))
    statement = settle_ratio(run).statement

    assert "chinese 无量" in statement
    assert "mixed 无量" in statement


def test_a_zero_usage_reading_leaves_the_kernel_and_us_disagree() -> None:
    """口径 4 的点名：`chunk_usage` 认 `input_tokens: 0`，`TokenSample` 不认。

    两栏不等是**真能发生**的不相等，而它说明「我们对可用的理解」与内核不一致。写成
    「可用 0 条」就过去了——那份报告要贴进工单，得说出我们自己也报了 OK。
    """
    run = _run(_readings((5, _ok_point(SAMPLES[5].label, 0))))
    verdict = settle_ratio(run)

    assert not verdict.conclusive
    assert "两栏不等说明判据分叉" in verdict.statement
    assert "usage 不是正整数" in verdict.statement
    assert f"而我们自己报 OK 的是：{SAMPLES[5].label}" in verdict.statement


def test_the_account_drift_shows_inside_a_conclusive_statement() -> None:
    """有可用样本时同一件事也得说出来，不能被均值盖过去（`_count_drift`）。"""
    run = _run(
        _readings(
            (5, _ok_point(SAMPLES[5].label, _half(SAMPLES[5].label))),
            (6, _ok_point(SAMPLES[6].label, 0)),
        )
    )
    verdict = settle_ratio(run)

    assert verdict.conclusive
    assert "账不符" in verdict.statement
    assert "我们报 OK 2 条 / 内核可用 1 条" in verdict.statement


def test_a_point_that_never_ran_is_not_attributed_to_a_missing_usage() -> None:
    """`collect` 只吃「上游说了话」的行：喂给它的读数集里没有没跑成的那发。

    这条要钉的是**行数与归因**，不是「一条原因都不写」——`NO_USAGE` 那发确实该写成
    「第 1 条：上游未返回 usage」，而被拒的那发压根不在行集里（写成「上游未返回 usage」
    就是把一次 400 说成通路坏了，运维会去查 embeddings 而不是查样本大小）。
    """
    run = _run(
        _readings(
            (5, _rejected(SAMPLES[5].label)),
            (6, _no_usage_point(SAMPLES[6].label)),
        )
    )
    statement = settle_ratio(run).statement

    assert not settle_ratio(run).conclusive
    assert statement.count("上游未返回 usage") == 1
    assert "第 1 条：上游未返回 usage" in statement
    assert "第 2 条" not in statement
    assert "没跑成：" + SAMPLES[5].label in statement


def test_every_estimator_branch_has_a_group() -> None:
    """分组依据是 `estimate_token_count` 的三条分支，不是内容主题。

    缺任何一组，报出来的均值就是「只量过中文」的数被当成通量结论；混排那一发必须真的同时含
    数字连续段、全角标点与空白（含制表符与换行），否则它只是第二发中文样本。
    """
    assert {spec.group for spec in SAMPLES} == set(Group)
    assert len(ASCII_SAMPLES) == 2 and len(MIXED_SAMPLES) == 1
    assert any(spec.group is Group.CHINESE for spec in SAMPLES)

    text = MIXED_SAMPLES[0].text
    assert "\t" in text and "\n" in text
    assert any(char.isdigit() for char in text)
    assert any("一" <= char <= "鿿" for char in text)


def test_the_chinese_group_is_rendered_from_the_corpus() -> None:
    """中文组取评测语料的**全部**正文版本（`corpus.py` 的若干份），不手写第四份文本；
    估算值是构造期算的，因此「样本被改成空串」这类漂移会在这里红，而不是让分母变成 0。"""
    chinese = [spec for spec in SAMPLES if spec.group is Group.CHINESE]

    assert len(chinese) >= 1
    assert all(" v" in spec.label for spec in chinese)
    assert len({spec.label for spec in SAMPLES}) == len(SAMPLES)
    assert all(spec.estimated > 0 for spec in SAMPLES)


# ---------------------------------------------------------------------------
# 问题三：地板（口径 6：进报告、不进统计）
# ---------------------------------------------------------------------------


def test_the_floor_point_is_outside_the_statistical_sample() -> None:
    """挡住地板的是「它不在 `SAMPLES` 里」这个事实，不是类型——`TokenSample` 拒空正文，
    拒不了「一个汉字」这种由开销主导的形状。"""
    assert FLOOR_LABEL not in {spec.label for spec in SAMPLES}
    assert FLOOR_TEXT not in {spec.text for spec in SAMPLES}
    assert FLOOR_ESTIMATED == 1


def test_the_floor_says_the_offset_is_not_subtracted() -> None:
    """扣减假设 token 数可加，而分词在边界上不满足加法——减出来的数是「一个我们没量过的数」。"""
    run = _run(_readings((5, _ok_point(SAMPLES[5].label, 110))))
    statement = settle_floor(run).statement

    assert run.floor.actual == 23
    assert "**不扣减**" in statement
    assert "这一发**不进**比值统计" in statement
    assert f"约 {run.floor.actual} 个 token 的固定开销" in statement


def test_the_floor_blames_the_readings_when_it_did_not_run() -> None:
    run = _run(
        _readings((5, _ok_point(SAMPLES[5].label, 110))),
        floor=_no_usage_point(FLOOR_LABEL),
    )
    verdict = settle_floor(run)

    assert not verdict.conclusive
    assert f"地板那一发是 {Outcome.NO_USAGE}" in verdict.statement
    assert f"对照 {Outcome.OK}" in verdict.statement


# ---------------------------------------------------------------------------
# 问题四：锚点稳定性
# ---------------------------------------------------------------------------


def test_a_matching_retest_is_reported_as_stable() -> None:
    anchor = SAMPLES[5]
    actual = _half(anchor.label)
    run = _run(
        _readings((5, _ok_point(anchor.label, actual))),
        retest=_ok_point(_retest_label(anchor.label), actual),
    )
    statement = settle_stability(run).statement

    assert "**一致**" in statement
    assert f"（{anchor.label}）" in statement
    assert "只验了这一串，不外推" in statement


def test_a_moving_anchor_voids_the_whole_tally() -> None:
    """字符串完全相同而计数不同 ⇒ 上游在按我们不知道的东西改分词，任何比值都只是抽样噪声。"""
    anchor = SAMPLES[5]
    run = _run(
        _readings((5, _ok_point(anchor.label, 110))),
        retest=_ok_point(_retest_label(anchor.label), 111),
    )
    verdict = settle_stability(run)

    assert not verdict.conclusive
    assert "锚点在抖" in verdict.statement
    assert "110 vs 111" in verdict.statement
    assert len(verdict.points) == 2


def test_a_retest_that_never_ran_is_not_reported_as_stable() -> None:
    """这一格要能造出来：`settle_*` 收到的 `Run` 由调用方拼装，「没发复测」与「发了但没成」
    是两条不同文案，合成一条就看不出是编排漏了还是上游漏了。"""
    run = _run(_readings((5, _ok_point(SAMPLES[5].label, 110))))

    assert "压根没发" in settle_stability(run).statement
    assert "不是量出来一致" in settle_stability(run).statement


def test_a_retest_without_usage_is_not_a_pair() -> None:
    anchor = SAMPLES[5]
    run = _run(
        _readings((5, _ok_point(anchor.label, 110))),
        retest=_no_usage_point(_retest_label(anchor.label)),
    )

    assert f"复测那一发是 {Outcome.NO_USAGE}" in settle_stability(run).statement


def test_stability_without_any_anchor_is_unmeasured() -> None:
    run = _run(_readings((5, _no_usage_point(SAMPLES[5].label))))

    assert "没有任何一发拿到 usage" in settle_stability(run).statement


# ---------------------------------------------------------------------------
# 值对象与构造期守卫
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("outcome", list(Outcome))
def test_alive_reads_http_success_not_a_usable_count(outcome: Outcome) -> None:
    """`NO_USAGE` 活着而 `REJECTED` 不活着：对照答的是「上游还活着吗」，不是「量到了吗」。"""
    expected = outcome in (Outcome.OK, Outcome.NO_USAGE)

    assert ProbePoint("x", outcome, "文案").alive is expected


def test_only_an_ok_point_carries_an_actual() -> None:
    """别的态**不兜 0**：兜 0 会得到一个「比值无穷大」的假读数，而内核会把它记成 usage 非法。"""
    for point in (
        _no_usage_point("y"),
        _rejected("y"),
        _inconclusive("y"),
    ):
        assert point.actual is None
    assert _ok_point("y", 11).actual == 11


def test_a_conclusion_without_points_is_refused() -> None:
    with pytest.raises(ValueError, match="空账不能叫结论"):
        Verdict("问题", (), True, "本机带凭据实测：高估 2.0 倍")


def test_an_unmeasured_conclusion_must_say_so() -> None:
    with pytest.raises(ValueError, match="未实测"):
        Verdict("问题", (_ok_point("y", 11),), False, "看起来是一致的")


def test_the_void_helper_prefixes_every_unmeasured_statement() -> None:
    verdict = probe_module._void("问", (_ok_point("y", 11),), "因为某")

    assert verdict.statement == "**未实测**——因为某"
    assert not verdict.conclusive


def test_a_sample_needs_a_positive_actual_before_the_kernel_accepts_it() -> None:
    """`SampleSpec.estimated` 与 `TokenSample.estimated` 同一个入口，但前者不拒缺 usage 的那一半
    正文——报告要在没有锚点时也说估算值。"""
    spec = ASCII_SAMPLES[0]
    with pytest.raises(ValueError, match="正整数"):
        probe_module.TokenSample(spec.text, 0)
    assert spec.estimated == probe_module.estimate_token_count(spec.text)


# ---------------------------------------------------------------------------
# 报告
# ---------------------------------------------------------------------------


def test_the_report_names_the_parameters_it_was_measured_under() -> None:
    """比值只在这套参数下成立：换档位（温度、输出上限、思考开关）就是换分词，读数不可移植。

    这里不重抄常量的值，只断「报告把这些字段印出来了」——钉字面值会让本用例在运维调档位时
    变红，而报告与档位的对应关系才是它要守的东西。
    """
    settings = _settings()
    spec = _spec(settings)
    _, run = _round()

    report = render_report(_verdicts(run), run, settings, spec)

    assert f"模型 {settings.llm_model}" in report
    assert f"temperature {spec.temperature}" in report
    assert f"max_output_tokens {spec.max_output_tokens}" in report
    assert "enable_thinking" in report
    assert f"ESTIMATOR_V{ESTIMATOR_VERSION}" in report
    assert "chat.chunk_usage().input_tokens" in report
    assert f"{len(SAMPLES)} 条 + 地板 1 条 + 对照 1 条" in report


def test_the_report_carries_no_sample_body_and_no_key() -> None:
    """这份报告要被贴进工单（与 `reconcile_index.py` 第 4 条同源）：正文与凭据一个字都不出。"""
    settings = _settings()
    _, run = _round()

    report = render_report(_verdicts(run), run, settings, _spec(settings))

    assert _FAKE_KEY not in report
    for spec in SAMPLES:
        assert spec.text not in report
    # 正对照：正文缺席只有在「标签确实印出来了」时才说明漏不出去，而不是报告压根没写明细
    assert SAMPLES[0].label in report
    assert "## VERDICT" in report
    assert "只覆盖本机这一次观测" in report


def test_the_floor_line_is_marked_as_excluded() -> None:
    """地板进明细但不进统计，报告上得**看得见**这件事；对照那一行同样要出现，否则「跑了几发」
    从报告里读不出来。"""
    _, run = _round()
    lines = render_report(_verdicts(run), run, _settings(), _spec(_settings())).splitlines()

    assert any(FLOOR_LABEL in line and "（不进统计）" in line for line in lines)
    assert any(CONTROL_LABEL in line for line in lines)
    assert len([line for line in lines if line.startswith("- [")]) == len(SAMPLES) + 3


def test_a_zero_actual_never_becomes_a_ratio_in_the_detail() -> None:
    """`actual` 为 0 时那一格只印 note：`and point.actual` 让 0 走假值分支，与内核的
    「usage 不是正整数」说同一句话（兜 0 相除要么炸要么印出无穷大，两者都像读数）。"""
    line = probe_module._sample_line(Reading(SAMPLES[5], _ok_point(SAMPLES[5].label, 0)))

    assert "比值" not in line
    assert line.startswith(f"- [{Outcome.OK}] {SAMPLES[5].label} [{Group.ASCII.value}] ::")
    assert line.endswith(_OK_NOTE.format(actual=0))


def test_the_detail_line_reads_the_ratio_the_kernel_would() -> None:
    spec = ASCII_SAMPLES[0]
    line = probe_module._sample_line(Reading(spec, _ok_point(spec.label, spec.estimated * 2)))

    assert f"估算 {spec.estimated} token" in line
    assert "比值 0.500" in line


def test_the_embeddings_disclosure_is_printed_even_when_everything_landed() -> None:
    """披露不是问题：它恒在，且**不参与退出码**——否则这个探针永远退 1，而 1 就失去了含义。"""
    settings = _settings()
    _, run = _round()
    report = render_report(_verdicts(run), run, settings, _spec(settings))

    assert "embeddings 通路的 usage：**未实测**" in report
    assert "仍未销账" in report
    assert all(verdict.conclusive for verdict in _verdicts(run))


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------


def test_the_probe_never_reads_the_env_file(monkeypatch: pytest.MonkeyPatch) -> None:
    """口径 1：`.env` 里躺着运行时那套地址与 key，混用的结论看起来完全正常而属于另一个部署。"""
    captured: dict[str, object] = {}

    class _Capture:
        def __init__(self, **values: object) -> None:
            captured.update(values)

    monkeypatch.setattr(probe_module, "Settings", _Capture)

    probe_module.build_context(llm_model="qwen-max")

    assert captured["_env_file"] is None
    assert captured["llm_model"] == "qwen-max"


def test_main_exits_zero_when_every_question_landed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    prober = TableProber(_green_table())
    monkeypatch.setattr(probe_module, "make_prober", lambda _settings, **_kw: prober)

    assert main([]) == 0

    out = capsys.readouterr().out
    assert "未实测" in out  # embeddings 那句披露，不参与退出码
    assert len(prober.seen) == len(SAMPLES) + 3


def test_main_exits_one_when_a_question_stays_unmeasured(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    table = _green_table() | {FLOOR_LABEL: _no_usage_point(FLOOR_LABEL)}
    monkeypatch.setattr(probe_module, "make_prober", lambda _settings, **_kw: TableProber(table))

    assert main([]) == 1

    assert "**未实测**——地板那一发" in capsys.readouterr().out


def test_main_exits_two_when_the_key_is_absent(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)

    assert main([]) == 2

    assert "探针不读 .env" in capsys.readouterr().err


def test_main_exits_two_when_the_configuration_is_contradictory(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """坏配置要退 2 而不是 1：退 1 等于把「先修配置」说成「上游没量到」。"""

    class _Contradictory:
        def __init__(self, **_values: object) -> None:
            raise ValueError("llm_total_budget_seconds 必须大于 llm_first_token_timeout_seconds")

    monkeypatch.setattr(probe_module, "Settings", _Contradictory)

    assert main([]) == 2

    err = capsys.readouterr().err
    assert "配置无效" in err and "llm_total_budget_seconds" in err


def test_model_flag_reaches_both_the_probe_and_the_report(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen: list[Settings] = []
    prober = TableProber(_green_table())

    def _make(settings: Settings, **_kw: object) -> Prober:
        seen.append(settings)
        return prober

    monkeypatch.setattr(probe_module, "make_prober", _make)

    assert main(["--model", "qwen-max"]) == 0

    assert seen[0].llm_model == "qwen-max"
    assert "模型 qwen-max" in capsys.readouterr().out


def test_a_missing_key_is_reported_before_any_request() -> None:
    stub = DecisionTransportStub([chat_completion(content="不该被发到网络上")])

    with pytest.raises(RuntimeError, match="DASHSCOPE_API_KEY"):
        make_prober(build_context(dashscope_api_key="   "), client=stub)

    assert stub.payloads == []


# ---------------------------------------------------------------------------
# 真链：`Outcome`、note 与 usage 归一化只能在这里验
# ---------------------------------------------------------------------------


def test_the_wire_usage_name_becomes_the_anchor_after_normalization() -> None:
    """口径 3 的地基：替身给的是原始 wire 名 `prompt_tokens`，探针读的是 langchain 归一化之后的
    `usage_metadata.input_tokens`。直接写 `input_tokens` 的话，「归一化有没有发生」永远不会被
    这份替身检验，而标定探针的全部锚点正押在这一跳上。"""
    stub = DecisionTransportStub([chat_completion(content="答。", usage=chat_usage(41, 3))])

    point = _prober_with(stub)(ProbeCall(label="x", prompt="一段中文正文"))

    assert point.outcome is Outcome.OK
    assert point.actual == 41
    assert point.note == _OK_NOTE.format(actual=41)


def test_a_reply_without_usage_metadata_is_no_usage_and_carries_no_actual() -> None:
    """R9 的正身：`stream_usage=True` 不进非流式 payload，所以这一格完全取决于上游。

    取不到就说没测出来（`NO_USAGE`），**不猜** `response_metadata["token_usage"]` 那套原始名。
    """
    stub = DecisionTransportStub([chat_completion(content="答。")])
    point = _prober_with(stub)(ProbeCall(label="x", prompt="一段中文正文"))

    assert point.outcome is Outcome.NO_USAGE
    assert point.actual is None
    assert point.note == _NO_USAGE_NOTE


def test_a_zero_input_token_reply_passes_the_transport_and_fails_the_kernel() -> None:
    """真链上的「账不符」：`chunk_usage` 认 0，`TokenSample` 不认——判定表假设的这条分叉得真存在。"""
    stub = DecisionTransportStub([chat_completion(content="答。", usage=chat_usage(0))])
    point = _prober_with(stub)(ProbeCall(label="x", prompt="一段中文正文"))
    samples, rejected = probe_module.collect(((point.label, point.actual),))

    assert point.outcome is Outcome.OK and point.actual == 0
    assert samples == ()
    assert rejected and "usage 不是正整数" in rejected[0]


def test_the_probe_adds_not_a_word_to_the_prompt() -> None:
    """口径 2 的实证：真 payload 里只有一条 user 消息，内容逐字等于正文。"""
    stub = DecisionTransportStub([chat_completion(content="答。", usage=chat_usage(41))])
    text = MIXED_SAMPLES[0].text

    _prober_with(stub)(ProbeCall(label=MIXED_SAMPLES[0].label, prompt=text))

    payload = stub.payloads[0]
    messages = payload["messages"]
    assert len(messages) == 1
    assert messages[0]["role"] == "user"
    assert messages[0]["content"] == text


def _status_error(cls: type[openai.APIStatusError], status_code: int) -> openai.APIStatusError:
    return cls(
        "upstream said something",
        response=httpx.Response(
            status_code,
            request=httpx.Request("POST", _PROBE_URL),
            json={"error": {"message": "server said"}},
        ),
        body=None,
    )


@pytest.mark.parametrize(
    ("cls", "status", "outcome", "kind"),
    [
        (openai.BadRequestError, 400, Outcome.REJECTED, FailureKind.BAD_REQUEST),
        (openai.RateLimitError, 429, Outcome.INCONCLUSIVE, FailureKind.RATE_LIMITED),
        (openai.InternalServerError, 500, Outcome.INCONCLUSIVE, FailureKind.UPSTREAM_ERROR),
        (openai.AuthenticationError, 401, Outcome.INCONCLUSIVE, FailureKind.AUTH),
    ],
)
def test_only_a_bad_request_blames_the_request_shape(
    cls: type[openai.APIStatusError], status: int, outcome: Outcome, kind: FailureKind
) -> None:
    """真异常 → `FailureKind` → 算不算形状证据，整条链在假传输上真跑。

    401 落进 `INCONCLUSIVE` 而不是 `REJECTED` 是这份报告唯一的致命失败的守门人：把「敲错一把
    key」说成「这条路量不了」，人就去做一次没必要的换通路重构。
    """
    point = _prober_with(DecisionTransportStub([_status_error(cls, status)]))(
        ProbeCall(label="x", prompt="正文")
    )

    assert point.outcome is outcome
    assert point.actual is None
    assert f"kind={kind.value}" in point.note


def test_an_unclassified_transport_failure_is_a_point_not_a_crash() -> None:
    """探针不认的失败也要落成格：`kind=unknown` 进 INCONCLUSIVE，报告里说得出「这一发没跑成」。"""
    stub = DecisionTransportStub([RuntimeError("替身里的形状 bug")])
    point = _prober_with(stub)(ProbeCall(label="x", prompt="正文"))

    assert point.outcome is Outcome.INCONCLUSIVE
    assert "kind=unknown" in point.note


def test_the_only_context_length_kind_still_blames_the_shape() -> None:
    """`CONTEXT_TOO_LONG` 在真链上没法从异常推出（`classify` 明写），但它**在判定表里**，
    且说的是「这一发太大，换更短的样本」而不是「通路坏了」——所以判据单独钉。"""
    point = _failure_point(SAMPLES[0].label, FailureKind.CONTEXT_TOO_LONG)

    assert point.outcome is Outcome.REJECTED
    assert f"kind={FailureKind.CONTEXT_TOO_LONG.value}" in point.note


def test_a_full_green_round_on_the_real_chain_is_three_hops_over_the_samples() -> None:
    """对照 + N 样本 + 地板 + 复测 = N+3 发。多出来的发说明 SDK 或重试环在背后自己敲
    （`_NO_RETRY` 与 `max_retries=0` 漏了），少一发说明复测被跳过。"""
    script = [chat_completion(content="答。", usage=chat_usage(30))] * (len(SAMPLES) + 3)
    stub = DecisionTransportStub(script)

    run = run_probe(_prober_with(stub))

    assert len(stub.payloads) == len(SAMPLES) + 3
    assert run.retest is not None
    assert all(r.point.outcome is Outcome.OK for r in run.samples)


# ---------------------------------------------------------------------------
# 层界（计划 R8）：失败控制只有一个入口
# ---------------------------------------------------------------------------


#: 直接构造供应商客户端的名字。探针出现任何一个，就意味着有一条不经
#: `classify` / `policy` / `breaker` 的上游通道——那是「探针绿 ≠ 生产通道绿」的字面形状。
_VENDOR_CONSTRUCTORS = frozenset(
    {"ChatOpenAI", "OpenAI", "AsyncOpenAI", "OpenAIEmbeddings", "DashScope", "Client"},
)

#: 直接 import 供应商 SDK 的顶层模块名。`openai` / `httpx` **不在**此列：本文件顶部引它们只为
#: 造真异常，与 `probe_embeddings.py`、`probe_llm_judge.py` 同一口径。
_BANNED_IMPORTS = frozenset({"langchain_openai", "langchain_community", "dashscope", "httpx2"})


def _probe_surface() -> tuple[set[str], set[str]]:
    """(import 的模块名, 被调用的函数名)。按 AST 数，不按子串——本模块的 docstring 里就成段
    写着 `ChatOpenAI` 与 `run_call` 这些名字。"""
    source = Path(probe_module.__file__ or "").read_text(encoding="utf-8")
    tree = ast.parse(source)
    modules = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    modules.update(node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom))
    calls: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name):
            calls.add(func.id)
        elif isinstance(func, ast.Attribute):
            calls.add(func.attr)
    return modules, calls


def test_the_probe_drives_the_existing_failure_control_entrypoint() -> None:
    """正对照：禁令若无命中就毫无价值，这里断它确实走了 `llm/chat` + `llm/call` 那条组装。"""
    modules, calls = _probe_surface()

    assert {"llm.chat", "llm.call", "llm.wiring"} <= modules
    assert {"BailianChatClient", "run_call", "chunk_usage"} <= calls


def test_the_probe_does_not_construct_its_vendor_client() -> None:
    modules, calls = _probe_surface()

    assert not {name.split(".")[0] for name in modules} & _BANNED_IMPORTS
    assert not calls & _VENDOR_CONSTRUCTORS
