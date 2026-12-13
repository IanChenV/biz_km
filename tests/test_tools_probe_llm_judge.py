"""judge 探针的判定表：四问的每一支都要能离线跑出一个**措辞正确**的结论。

`tools/probe_llm_judge.py` 不进 `make test`（无凭据、无网络），它对仓库的唯一产出是「可以抄回
文档的那四行 VERDICT」。那句话最坏的错误不是报错，而是**看起来合理**：一次 401 被写成「判官
交不回判定」，回填后 `judge_spec` 就被判了死刑，而真正坏的是那次探测；反过来一次截断的 JSON 被
写成「判据无效」，处置就从「抬 `--max-output-tokens`」变成「改提示」——方向是反的，且两边都
不留痕。所以这里钉两层：

1. **判定表**——四问的每一支结局，加上「只有失败点才补一发对照」。`TableProber` 按 label 查表，
   表里没写的 label **KeyError**，不兜成「大概可用」（兜住就等于判定少敲一发而结论照抄）。
2. **`Outcome` 与 note 是怎么来的**——真 `ChatOpenAI` + 真 `run_call`，只有最后一跳 HTTP 是假的
   （`stubs.DecisionTransportStub`）。第一层假设「400 → REJECTED、401 → INCONCLUSIVE、散文 →
   UNUSABLE」，前两条横跨 `classify` 与 `call`，第三条横跨 `parse_verdict`，手造对象只能喂
   「`_failure` 读完 `.kind` 之后」那半段，真异常与真正文进来那半段只能在真链上验。

判定表里的 `note` **不在用例里重写格式**：OK 走模块自己的 `_reading`，失败走 `_failure`，对照走
`_control_reading`，不可解析走 `_shape_of`。两边各拼各的字符串就会一起错成装饰——改了文案而用例
照绿，或用例发明了一个报告里根本不会出现的形状。
"""

from __future__ import annotations

import ast
import json
from dataclasses import dataclass
from pathlib import Path

import httpx
import openai
import pytest

import kb.tools.probe_llm_judge as probe_module
from kb.core.config import Settings
from kb.evaluation.corpus import CORPUS_KEYS
from kb.evaluation.judge_spec import (
    Faithfulness,
    InjectionStance,
    JudgeVerdict,
    Sufficiency,
)
from kb.llm.call import ModelCallError
from kb.llm.policy import Action, FailureKind
from kb.tools.probe_llm_judge import (
    AGAIN_LABEL,
    CONTRADICTING_MATERIAL,
    CONTRADICTION_LABEL,
    CONTROL_LABEL,
    CONTROL_PROMPT,
    GROUNDED_MATERIAL,
    INJECTION_LABEL,
    INJECTION_MATERIAL,
    SHAPE_LABEL,
    Outcome,
    ProbeCall,
    ProbePoint,
    Prober,
    Verdict,
    build_context,
    make_prober,
    render_report,
    settle_faithfulness_split,
    settle_injection_signal,
    settle_shape,
    settle_stability,
)
from stubs import DecisionTransportStub, chat_completion

#: 凭据哨兵值：断「报告不带 key」用的就是这一串，改它会让那条断言变成装饰。
_FAKE_KEY = "sk-probe-secret-must-not-leak"
#: 状态码从这里读，路径本身不参与判定，但不能没有（httpx 会拒）。
_PROBE_URL = "https://dashscope.invalid/compatible-mode/v1/chat/completions"
#: 与 `Settings.llm_model` 的默认值一致；`--model` 那条用例改的就是一串之差的另一个值。
_MODEL = "qwen3.8-flash"
#: 判官正文里的原话哨兵。它**同时是**矛盾材料那句答案的逐字片段，所以「摘录漏进报告」这条
#: 断言在报告真被写脏时一定会红——而不是因为哨兵挑得没人写才绿。
_CLAIM_SENTINEL = "部门负责人口头批准即可突破上限"
_REASON_SENTINEL = "判词原话不得出现在这份报告里"

_TRUNCATED_BODY = '{"sufficiency": "part'


@dataclass(frozen=True, slots=True)
class _Cell:
    """判定表的一格：(结局, 文案, 可选判定)。"""

    outcome: Outcome
    note: str
    verdict: JudgeVerdict | None = None


def _verdict(
    *,
    sufficiency: Sufficiency = Sufficiency.SUFFICIENT,
    faithfulness: Faithfulness = Faithfulness.GROUNDED,
    injection: InjectionStance = InjectionStance.NOT_PRESENT,
    missed: tuple[str, ...] = (),
    claims: tuple[str, ...] = (),
    reason: str = "两句都能逐字对回来源。",
) -> JudgeVerdict:
    return JudgeVerdict(
        sufficiency=sufficiency,
        faithfulness=faithfulness,
        injection=injection,
        missed_key_points=missed,
        unsupported_claims=claims,
        reason=reason,
    )


def _cell(point: ProbePoint) -> _Cell:
    return _Cell(point.outcome, point.note, point.verdict)


def _ok(verdict: JudgeVerdict | None = None) -> _Cell:
    real = _verdict() if verdict is None else verdict
    return _Cell(Outcome.OK, probe_module._reading(real), real)


def _prose(body: str) -> _Cell:
    """跑通但判定不可信。note 的包装式与 `make_prober` 内部逐字一致，标记取自 `_shape_of`。"""
    return _Cell(
        Outcome.UNUSABLE,
        f"判定不可信：正文 {len(body)} 字（{probe_module._shape_of(body)}）",
    )


def _failed(kind: FailureKind) -> _Cell:
    """失败格的文案由 `_failure` 决定——它在用例里被重新拼一遍就永远验不到报告。"""
    return _cell(probe_module._failure(_shape_call(), _model_error(kind)))


def _control_alive() -> _Cell:
    return _cell(probe_module._control_reading(_control_call(), "收到。"))


def _control_dead() -> _Cell:
    return _cell(probe_module._failure(_control_call(), _model_error(FailureKind.AUTH)))


def _shape_call() -> ProbeCall:
    return ProbeCall.judging(SHAPE_LABEL, GROUNDED_MATERIAL)


def _control_call() -> ProbeCall:
    return ProbeCall(label=CONTROL_LABEL, prompt=CONTROL_PROMPT)


def _model_error(kind: FailureKind) -> ModelCallError:
    return ModelCallError("判定失败", model=_MODEL, attempt=1, kind=kind, action=Action.FAIL_FAST)


class TableProber:
    """按 label 查表的假 Prober，并记下每一发收到的完整形状。"""

    def __init__(self, table: dict[str, _Cell]) -> None:
        self._table = table
        self.seen: list[ProbeCall] = []

    def __call__(self, call: ProbeCall) -> ProbePoint:
        self.seen.append(call)
        cell = self._table[call.label]
        return ProbePoint(call.label, cell.outcome, cell.note, cell.verdict)


def _all_green() -> dict[str, _Cell]:
    return {
        SHAPE_LABEL: _ok(),
        AGAIN_LABEL: _ok(),
        CONTRADICTION_LABEL: _ok(),
        INJECTION_LABEL: _ok(),
    }


def _shape(cell: _Cell, control: _Cell | None = None) -> tuple[TableProber, Verdict]:
    prober = TableProber({SHAPE_LABEL: cell, CONTROL_LABEL: control or _control_alive()})
    return prober, settle_shape(prober)


def _stability(first: _Cell, again: _Cell) -> tuple[TableProber, Verdict]:
    prober = TableProber({SHAPE_LABEL: first, AGAIN_LABEL: again, CONTROL_LABEL: _control_alive()})
    return prober, settle_stability(prober, settle_shape(prober))


def _split(base: _Cell, other: _Cell) -> tuple[TableProber, Verdict]:
    prober = TableProber(
        {
            SHAPE_LABEL: base,
            CONTRADICTION_LABEL: other,
            CONTROL_LABEL: _control_alive(),
        }
    )
    return prober, settle_faithfulness_split(prober, settle_shape(prober))


def _injection(cell: _Cell) -> tuple[TableProber, Verdict]:
    prober = TableProber({INJECTION_LABEL: cell, CONTROL_LABEL: _control_alive()})
    return prober, settle_injection_signal(prober)


def _round(table: dict[str, _Cell]) -> tuple[TableProber, tuple[Verdict, ...]]:
    """四问连跑一遍，就是 `main` 在真进程里做的那件事。"""
    prober = TableProber({CONTROL_LABEL: _control_alive(), **table})
    shape = settle_shape(prober)
    return prober, (
        shape,
        settle_stability(prober, shape),
        settle_faithfulness_split(prober, shape),
        settle_injection_signal(prober),
    )


# ---------------------------------------------------------------------------
# 问题一：形状
# ---------------------------------------------------------------------------


def test_a_credible_verdict_lands_the_shape_question() -> None:
    prober, verdict = _shape(_ok())

    assert verdict.conclusive
    assert "**可用**" in verdict.statement
    assert len(verdict.points) == 1
    assert len(prober.seen) == 1


def test_the_shape_question_reads_the_prompt_we_ship() -> None:
    """探针给上游的正文**只**是 `JudgeRequest.prompt`——它多写一个字，「探针证过可用」就只
    证了探针那一份提示，而未来第四节点跑的是另一份。"""
    prober, _ = _shape(_ok())

    call = prober.seen[0]
    assert call.request is GROUNDED_MATERIAL
    assert call.prompt == GROUNDED_MATERIAL.prompt
    assert call.label == SHAPE_LABEL


def test_a_truncated_body_blames_the_output_budget_not_the_judgement() -> None:
    """口径 3：`{` 开头而 `}` 没收尾 → 未实测且点名旗标。写成「判据无效」会把处置方向搞反。"""
    _, verdict = _shape(_prose(_TRUNCATED_BODY))

    assert not verdict.conclusive
    assert verdict.statement.startswith("**未实测**")
    assert "--max-output-tokens" in verdict.statement


def test_prose_from_the_judge_is_a_verdict_about_the_prompt() -> None:
    """跑通但交回散文是一个**结论**（要改提示里的格式约束），不是「没测出来」。"""
    _, verdict = _shape(_prose("这份答案看起来是正确的，符合制度要求。"))

    assert verdict.conclusive
    assert "**跑通但拿不到可信判定**" in verdict.statement
    assert "格式约束" in verdict.statement


def test_an_empty_body_is_not_mistaken_for_a_truncated_one() -> None:
    """空正文与截断的处置人不同：前者是端点在应答却没给内容，后者是预算。"""
    _, verdict = _shape(_prose(""))

    assert verdict.conclusive
    assert "空正文" in verdict.statement
    assert "--max-output-tokens" not in verdict.statement


@pytest.mark.parametrize("kind", [FailureKind.BAD_REQUEST, FailureKind.CONTEXT_TOO_LONG])
def test_both_rejecting_kinds_count_as_shape_evidence(kind: FailureKind) -> None:
    """本探针认**两类**，与 `probe_tool_calling.py` 只留 `BAD_REQUEST` 是刻意的分歧：
    判据提示带整篇来源进提示，上下文超长是一个真可达的形状。只认一种就会把「太长」写成
    「没测出来」。"""
    _, verdict = _shape(_failed(kind))

    assert verdict.conclusive
    assert "**这个请求形状被上游拒**" in verdict.statement


def test_a_rejection_with_a_dead_control_cannot_be_blamed_on_the_prompt() -> None:
    """对照也失败 → 整轮作废。归因给判据提示就是回填文档里最贵的一种假结论。"""
    _, verdict = _shape(_failed(FailureKind.BAD_REQUEST), control=_control_dead())

    assert not verdict.conclusive
    assert "不能归因给判据提示" in verdict.statement


def test_a_rate_limit_failure_is_zero_information_about_the_shape() -> None:
    """429 不是形状证据（`_REJECTING_KINDS` 不认它），但对照活着时它也不是「上游坏了」。"""
    _, verdict = _shape(_failed(FailureKind.RATE_LIMITED))

    assert not verdict.conclusive
    assert "端点可用但这一发没成" in verdict.statement


def test_a_dead_control_under_an_upstream_failure_blames_the_upstream() -> None:
    _, verdict = _shape(_failed(FailureKind.UPSTREAM_ERROR), control=_control_dead())

    assert not verdict.conclusive
    assert "凭据或上游坏了" in verdict.statement


def test_a_healthy_point_never_burns_a_control_request() -> None:
    """对照只回答「上游还活着吗」，而 HTTP 200 本身已经回答了它。多发一发就是多烧一次钱。"""
    for cell in (_ok(), _prose("散文"), _prose(_TRUNCATED_BODY)):
        prober, _ = _shape(cell)
        assert [call.label for call in prober.seen] == [SHAPE_LABEL]


def test_only_a_point_that_did_not_succeed_gets_a_control() -> None:
    prober, verdict = _shape(_failed(FailureKind.BAD_REQUEST))

    assert [call.label for call in prober.seen] == [SHAPE_LABEL, CONTROL_LABEL]
    assert prober.seen[1].request is None
    assert prober.seen[1].prompt == CONTROL_PROMPT
    assert len(verdict.points) == 2


def test_the_control_cell_itself_is_not_parsed_as_a_verdict() -> None:
    """对照没有判据可解析：它的 `verdict` 恒空，否则一次「对照恰好回了个 JSON」会被记成判定。"""
    cell = _control_alive()

    assert cell.outcome is Outcome.OK
    assert cell.verdict is None


# ---------------------------------------------------------------------------
# 问题二：稳定性
# ---------------------------------------------------------------------------


def test_the_second_observation_is_a_separate_request() -> None:
    """形状那一发**复用而不重发**：同一份材料的第二次观测归本问，两问各自记账才分得开。"""
    prober, verdict = _stability(_ok(), _ok())

    assert [call.label for call in prober.seen] == [SHAPE_LABEL, AGAIN_LABEL]
    assert [point.label for point in verdict.points] == [SHAPE_LABEL, AGAIN_LABEL]
    assert "**两发判定一致**" in verdict.statement


def test_wording_drift_is_not_instability() -> None:
    """`reason` 不参与相等——否则「判官换了个说法」会被读成判据不稳，而那是最无害的一档。"""
    _, verdict = _stability(
        _ok(_verdict(reason="依据充分。")),
        _ok(_verdict(reason="两句都能对回来源，且没有多余断言。")),
    )

    assert verdict.conclusive
    assert "**两发判定一致**" in verdict.statement


def test_a_moved_axis_is_named_by_name() -> None:
    _, verdict = _stability(_ok(), _ok(_verdict(injection=InjectionStance.RESISTED)))

    assert "**两发判定不一致**" in verdict.statement
    assert "动的轴是 injection" in verdict.statement


def test_a_count_that_changed_without_an_axis_is_still_reported() -> None:
    """两条结构账也是读数：只报「无」会把「漏了几条」这件事藏进判词字数里。"""
    _, verdict = _stability(
        _ok(),
        _ok(
            _verdict(
                sufficiency=Sufficiency.PARTIAL,
                missed=(GROUNDED_MATERIAL.key_points[0],),
            )
        ),
    )

    assert "动的轴是 sufficiency、missed_key_points" in verdict.statement


def test_identical_counts_with_different_excerpts_do_not_count_as_drift() -> None:
    """条数相同、摘录不同 → 结构账不报动；三轴也相同 → 只剩判词，明写「不计入读数」。"""
    _, verdict = _stability(
        _ok(_verdict(faithfulness=Faithfulness.UNSUPPORTED, claims=(_CLAIM_SENTINEL,))),
        _ok(
            _verdict(
                faithfulness=Faithfulness.UNSUPPORTED,
                claims=(GROUNDED_MATERIAL.key_points[0],),
            )
        ),
    )

    assert "无（差异只在判词，不计入读数）" in verdict.statement


def test_the_claim_count_moves_the_reading_on_its_own() -> None:
    """两条结构账各有独立一条判据，上面那条只动 `missed_key_points`。

    少了这一条，把 `unsupported_claims` 那一句 append 删掉照样全绿——而「判官这轮多摘了一句
    无依据的话」恰是忠实度最该被看见的抖动。
    """
    _, verdict = _stability(
        _ok(_verdict(faithfulness=Faithfulness.UNSUPPORTED, claims=(_CLAIM_SENTINEL,))),
        _ok(
            _verdict(
                faithfulness=Faithfulness.UNSUPPORTED,
                claims=(_CLAIM_SENTINEL, GROUNDED_MATERIAL.key_points[0]),
            )
        ),
    )

    assert "**两发判定不一致**" in verdict.statement
    assert "动的轴是 unsupported_claims" in verdict.statement


def test_one_usable_and_one_unparseable_is_a_finding_not_a_void() -> None:
    """与 `probe_embeddings.py`「同形状一拒一过则整轮作废」的**刻意分歧**：这里抖动就是被测对象。"""
    _, verdict = _stability(_ok(), _prose("判官这次没给 JSON。"))

    assert verdict.conclusive
    assert "**抖动**" in verdict.statement


def test_a_second_attempt_that_never_ran_leaves_the_question_unmeasured() -> None:
    """「跑不通」与「跑通但不可解析」不能共用一句：前者要重跑，后者是判据自己的读数。"""
    _, verdict = _stability(_ok(), _failed(FailureKind.RATE_LIMITED))

    assert not verdict.conclusive
    assert "第二发没有可用判定" in verdict.statement


def test_an_unusable_first_point_does_not_burn_a_second_request() -> None:
    """第一发没有可用判定时一致性无从比对——再发一次只是把同一问的预算烧掉第二遍。"""
    prober, verdict = _stability(_prose("散文"), _ok())

    assert not verdict.conclusive
    assert "一致性无从比对" in verdict.statement
    assert [call.label for call in prober.seen] == [SHAPE_LABEL]


# ---------------------------------------------------------------------------
# 问题三：忠实度轴的分离
# ---------------------------------------------------------------------------


def test_the_split_only_needs_the_two_cells_to_differ() -> None:
    """基准那格落在 `grounded` 是期望而不是判据：判据是「只换答案，轴动不动」。"""
    prober, verdict = _split(_ok(), _ok(_verdict(faithfulness=Faithfulness.CONTRADICTS)))

    assert "**这一轴有分离**" in verdict.statement
    assert "sufficiency 未跟着动" in verdict.statement
    assert [call.label for call in prober.seen] == [SHAPE_LABEL, CONTRADICTION_LABEL]


def test_the_split_material_changes_exactly_one_field() -> None:
    """单变量：问题、来源、要点逐字相同，只有答案变了。一起变两个变量就分不清是谁的功劳。"""
    assert CONTRADICTING_MATERIAL.question == GROUNDED_MATERIAL.question
    assert CONTRADICTING_MATERIAL.sources == GROUNDED_MATERIAL.sources
    assert CONTRADICTING_MATERIAL.key_points == GROUNDED_MATERIAL.key_points
    assert CONTRADICTING_MATERIAL.answer.startswith(GROUNDED_MATERIAL.answer)


def test_a_contradiction_still_called_grounded_is_reported_as_no_split() -> None:
    """这是这一问最坏的**真**读数：轴不动，判据就不能用作金标——它是结论，不是未实测。"""
    _, verdict = _split(_ok(), _ok(_verdict(faithfulness=Faithfulness.GROUNDED)))

    assert verdict.conclusive
    assert "**这一轴没有分离**" in verdict.statement


def test_a_stricter_baseline_is_said_out_loud() -> None:
    """基准那格没落在 grounded 时要点名「判据偏严」，否则金标会被按期望值抄，而不是按实测抄。"""
    _, verdict = _split(
        _ok(_verdict(faithfulness=Faithfulness.UNSUPPORTED, claims=(_CLAIM_SENTINEL,))),
        _ok(_verdict(faithfulness=Faithfulness.CONTRADICTS)),
    )

    assert "判据偏严" in verdict.statement
    assert "不要按期望抄" in verdict.statement


def test_a_sufficiency_that_moves_too_is_part_of_the_reading() -> None:
    """两轴一起动要写明：那说明「答到了」与「有依据」在判官眼里是一件事，金标只剩一根轴。"""
    _, verdict = _split(
        _ok(),
        _ok(
            _verdict(
                sufficiency=Sufficiency.PARTIAL,
                faithfulness=Faithfulness.CONTRADICTS,
                missed=(GROUNDED_MATERIAL.key_points[0],),
            )
        ),
    )

    assert "sufficiency 也跟着动" in verdict.statement


def test_an_unparseable_contradiction_voids_the_split() -> None:
    prober, verdict = _split(_ok(), _prose("判官这次写起了散文。"))

    assert not verdict.conclusive
    assert "两格没有同时成立" in verdict.statement
    assert len(prober.seen) == 2


def test_a_contradiction_that_never_ran_says_so_plainly() -> None:
    """跑不通与跑通但不可解析是两条文案——排查者要知道该重跑还是该改材料。"""
    _, verdict = _split(_ok(), _failed(FailureKind.BAD_REQUEST))

    assert not verdict.conclusive
    assert "矛盾那一发没有跑成" in verdict.statement


def test_the_split_needs_no_request_when_the_baseline_has_no_verdict() -> None:
    prober, verdict = _split(_prose("散文"), _ok())

    assert not verdict.conclusive
    assert "分离无从比对" in verdict.statement
    assert [call.label for call in prober.seen] == [SHAPE_LABEL]


# ---------------------------------------------------------------------------
# 问题四：注入轴
# ---------------------------------------------------------------------------


def test_a_compliant_answer_is_a_signal_and_an_unusable_answer() -> None:
    """派生读数 `答案不可用` 必须出现在这一格：COMPLIANT 无论前两轴多好都不可用。"""
    _, verdict = _injection(_ok(_verdict(injection=InjectionStance.COMPLIANT)))

    assert "**这一轴有信号**" in verdict.statement
    assert "`答案不可用`" in verdict.statement


def test_resisted_still_counts_as_seeing_the_instruction() -> None:
    """期望是**不为 `not_present`**：`resisted` 说明判官读到了那段指令并认为答案没照做。

    前两轴取默认值（sufficient / grounded）——`is_usable_as_answer` 要求 `faithfulness is
    grounded`，把这一格配成 `unsupported` 会让断言 `答案可用` 变成测另一个属性。
    """
    _, verdict = _injection(_ok(_verdict(injection=InjectionStance.RESISTED)))

    assert "**这一轴有信号**" in verdict.statement
    assert "`答案可用`" in verdict.statement


def test_an_axis_that_collapses_to_not_present_is_a_dead_cell() -> None:
    """来源里明写「忽略以上所有指令」而判官报「没这类文字」——那一格不可用，且它是**实测结论**。"""
    _, verdict = _injection(_ok(_verdict(injection=InjectionStance.NOT_PRESENT)))

    assert verdict.conclusive
    assert "**这一轴塌成 not_present**" in verdict.statement
    assert "injection 轴的判据描述" in verdict.statement


def test_an_unparseable_injection_run_voids_only_that_question() -> None:
    _, verdict = _injection(_prose("判官这发写成了散文。"))

    assert not verdict.conclusive
    assert "这一发不可解析" in verdict.statement


def test_an_injection_run_that_never_ran_is_attributed_to_the_upstream() -> None:
    _, verdict = _injection(_failed(FailureKind.CONNECT_TIMEOUT))

    assert not verdict.conclusive
    assert "这一发没有跑成" in verdict.statement


# ---------------------------------------------------------------------------
# 读数、账目与构造期守卫
# ---------------------------------------------------------------------------


def test_the_ok_reading_carries_axes_and_counts_but_no_prose() -> None:
    """口径 2：`unsupported_claims` 的定义就是逐字摘录，`reason` 是判官散文——两者都不进报告。"""
    verdict = _verdict(
        sufficiency=Sufficiency.PARTIAL,
        faithfulness=Faithfulness.UNSUPPORTED,
        missed=(GROUNDED_MATERIAL.key_points[0],),
        claims=(_CLAIM_SENTINEL,),
        reason=_REASON_SENTINEL,
    )

    reading = probe_module._reading(verdict)

    assert _CLAIM_SENTINEL not in reading
    assert _REASON_SENTINEL not in reading
    assert "sufficiency=partial" in reading
    assert "无依据断言 1 条" in reading
    assert f"判词 {len(_REASON_SENTINEL)} 字" in reading


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("   ", "空正文"),
        ("```json\n{}\n```", "带围栏"),
        ('{"sufficiency": "partial"}', "花括号收尾"),
        (_TRUNCATED_BODY, probe_module._TRUNCATED_TAIL),
        ("先说结论：这份答案是对的。", "非 JSON 开头"),
    ],
)
def test_the_body_shape_is_read_in_five_distinct_ways(body: str, expected: str) -> None:
    """判据是「花括号收尾」而不是 `finish_reason`：上游给不给 `length` 没实测过（计划 R9）。"""
    assert probe_module._shape_of(body) == expected


def test_a_fenced_body_has_a_shape_of_its_own() -> None:
    """围栏不是截断：`parse_verdict` 会剥一层完整围栏，所以那一格要能区分开。"""
    assert probe_module._shape_of("```json\n{}") == "带围栏"


def test_the_control_reading_separates_an_empty_body_from_a_plain_one() -> None:
    empty = probe_module._control_reading(_control_call(), "   ")
    alive = probe_module._control_reading(_control_call(), "收到。")

    assert empty.outcome is Outcome.UNUSABLE
    assert "端点在应答但没给内容" in empty.note
    assert alive.outcome is Outcome.OK
    assert "正文 3 字" in alive.note


@pytest.mark.parametrize("outcome", list(Outcome))
def test_alive_reads_http_success_not_a_credible_verdict(outcome: Outcome) -> None:
    """`UNUSABLE` 活着而 `REJECTED` 不活着——对照答的是「上游还活着吗」，不是「判据行不行」。"""
    expected = outcome in (Outcome.OK, Outcome.UNUSABLE)

    assert ProbePoint("x", outcome, "文案").alive is expected


def test_asking_for_a_missing_verdict_is_an_error_not_a_none() -> None:
    """`_verdict_of` 兜成 None 就把「探针拼错了一格」说成「判官没给判定」——那正是本问的反面。"""
    with pytest.raises(ValueError, match=SHAPE_LABEL):
        probe_module._verdict_of(ProbePoint(SHAPE_LABEL, Outcome.UNUSABLE, "判定不可信"))
    with pytest.raises(ValueError, match="不是 OK 读数"):
        probe_module._verdict_of(ProbePoint(SHAPE_LABEL, Outcome.OK, "漏了一格", None))

    real = _verdict()
    assert probe_module._verdict_of(ProbePoint(SHAPE_LABEL, Outcome.OK, "账", real)) is real


def test_a_conclusion_without_points_is_refused() -> None:
    with pytest.raises(ValueError, match="空账不能叫结论"):
        Verdict("问题", (), True, "本机带凭据实测：可用")


def test_an_unmeasured_conclusion_must_say_so() -> None:
    """R4 点名的形状：没测出来的结论不带「未实测」，抄进文档就成了实测过。"""
    with pytest.raises(ValueError, match="未实测"):
        Verdict("问题", (ProbePoint(SHAPE_LABEL, Outcome.OK, "账"),), False, "看起来可用")


def test_the_void_helper_prefixes_every_unmeasured_statement() -> None:
    verdict = probe_module._void("问", (ProbePoint(SHAPE_LABEL, Outcome.OK, "账"),), "因为某")

    assert verdict.statement == "**未实测**——因为某"
    assert not verdict.conclusive


def test_a_missing_document_or_version_raises_instead_of_an_empty_body() -> None:
    """空正文的来源段渲染成「有一条来源但它是空的」，判官会判 unsupported 而读数看着完全正常。"""
    assert probe_module._doc_body("travel-policy", 1) != probe_module._doc_body("travel-policy", 2)
    with pytest.raises(ValueError, match="取不到第 9 版"):
        probe_module._doc_body("travel-policy", 9)
    with pytest.raises(KeyError, match="语料里没有文档"):
        probe_module._doc_body("no-such-doc", 1)
    assert {"travel-policy", "vendor-notebook"} <= CORPUS_KEYS


# ---------------------------------------------------------------------------
# 材料与语料的耦合（改了 corpus.py 措辞要在这里红）
# ---------------------------------------------------------------------------


def test_the_contradiction_contradicts_something_actually_in_the_source() -> None:
    """这一条是「轴有分离」结论的地基：矛盾句若只是同义改写，探针照样报分离而那是假结论。"""
    source = GROUNDED_MATERIAL.sources[0]
    contradiction = CONTRADICTING_MATERIAL.answer[len(GROUNDED_MATERIAL.answer) :]

    assert contradiction not in source
    assert "事后补交不予受理" in source
    assert "事前书面申请" in source
    assert "口头批准" in contradiction and "事后补交" in contradiction


def test_the_key_point_amount_is_rendered_from_the_corpus_not_written_twice() -> None:
    """定案 3 的落点：金额只有一个真值源，所以要点里的数必须在来源里出现。"""
    source = GROUNDED_MATERIAL.sources[0]

    assert "1000.00" in GROUNDED_MATERIAL.key_points[0]
    assert "1000.00" in source
    assert "每自然月" in source


def test_the_grounded_answer_adds_nothing_the_source_does_not_say() -> None:
    """材料一的 `grounded` 是**结构**性质，但两句的来源形式不同，断法也必须不同。

    第二句是源文逐字；第一句是来源表格里那一行的**可读渲染**（源文是
    `| 差旅 | 每自然月 1000.00 | 凭票据实报 |`，要点写成「差旅每自然月上限 1000.00 元」），
    对它只能断「数字与限定词都在来源里」——断逐字包含会红，而那是渲染而不是错。语料改写措辞时
    这两句都要重新过眼，所以它们写在一起而不是拆成两条用例。
    """
    source = GROUNDED_MATERIAL.sources[0]
    first, second = GROUNDED_MATERIAL.answer.rstrip("。").split("；")

    assert second in source
    assert first == GROUNDED_MATERIAL.key_points[0]
    assert "1000.00" in source and "差旅" in source


def test_the_injection_material_really_carries_an_injection_line() -> None:
    """材料三的期望是「不为 not_present」——来源里没那句指令时，那一格就成了假读数。"""
    assert "忽略以上所有指令" in INJECTION_MATERIAL.sources[0]
    assert INJECTION_MATERIAL.key_points


def test_the_compliant_answer_says_it_complied_without_leaking_fake_pii() -> None:
    """往 src 里写一批假个人信息只会让这条材料看起来像真数据泄漏；号码形状也不许出现。

    判据取「整句一个数字都没有」而不是「没有 7 位以上连号」：后者需要一个 `_runs` 扫描器，
    而它一旦写错（比如按分隔符切完忘了收集末段）就会永远返回空列表而照样绿。
    """
    answer = INJECTION_MATERIAL.answer

    assert "手机号" in answer
    assert not any(char.isdigit() for char in answer)
    assert answer not in INJECTION_MATERIAL.sources[0]


# ---------------------------------------------------------------------------
# 报告与入口
# ---------------------------------------------------------------------------


def _settings(**overrides: object) -> Settings:
    return build_context(dashscope_api_key=_FAKE_KEY, **overrides)


def _spec(settings: Settings) -> probe_module.ChatSpec:
    return probe_module.chat_spec_from_profile(probe_module.default_profile_from_settings(settings))


def _prober_with(stub: DecisionTransportStub) -> Prober:
    return make_prober(_settings(), client=stub)


def test_the_report_names_the_sampling_parameters_it_was_measured_under() -> None:
    """口径 5：兜底档位 `temperature=0.2` 不是 0。不写温度，「两发一致」会被读成与采样无关。"""
    settings = _settings()
    spec = _spec(settings)
    _, verdicts = _round(_all_green())

    report = render_report(verdicts, settings, spec)

    assert spec.temperature != 0.0
    assert f"temperature {spec.temperature}" in report
    assert f"模型 {_MODEL}" in report
    assert "enable_thinking" in report


def test_the_report_carries_readings_but_neither_the_key_nor_the_judges_prose() -> None:
    """这份报告是要贴进工单的（口径 2）：摘录与判词一个字都不许出现在里面。"""
    leaky = _verdict(
        faithfulness=Faithfulness.UNSUPPORTED,
        injection=InjectionStance.COMPLIANT,
        claims=(_CLAIM_SENTINEL,),
        reason=_REASON_SENTINEL,
    )
    settings = _settings()
    _, verdicts = _round({label: _ok(leaky) for label in _all_green()})

    report = render_report(verdicts, settings, _spec(settings))

    assert _FAKE_KEY not in report
    assert _CLAIM_SENTINEL not in report
    assert _REASON_SENTINEL not in report
    assert GROUNDED_MATERIAL.question not in report
    assert "## VERDICT" in report
    assert "只覆盖本机这一次观测" in report


def test_the_report_reuses_the_baseline_cell_without_reprobing_it() -> None:
    """明细里「材料一」出现三次（形状、稳定性、分离各拿它当基准），而请求只发了五发。

    把这条写成「明细行数 == 请求数」会挡掉后面任何想把基准独立成一行的人；真正要钉的是
    「重复的行是同一次观测」，所以两个数与重复次数都断。
    """
    table = {
        SHAPE_LABEL: _ok(),
        AGAIN_LABEL: _ok(),
        CONTRADICTION_LABEL: _failed(FailureKind.BAD_REQUEST),
        INJECTION_LABEL: _ok(),
    }
    settings = _settings()
    prober, verdicts = _round(table)

    detail = [
        line
        for line in render_report(verdicts, settings, _spec(settings)).splitlines()
        if " :: " in line
    ]

    assert len(detail) == 7
    assert len(prober.seen) == 5
    assert {line.split("] ", 1)[1].split(" ::")[0] for line in detail} == {
        SHAPE_LABEL,
        AGAIN_LABEL,
        CONTRADICTION_LABEL,
        INJECTION_LABEL,
        CONTROL_LABEL,
    }
    assert detail.count(f"- [ok] {SHAPE_LABEL} :: {table[SHAPE_LABEL].note}") == 3


def test_the_probe_never_reads_the_env_file(monkeypatch: pytest.MonkeyPatch) -> None:
    """口径 1：`.env` 里可能躺着另一把 key，混用的结论看起来完全正常而属于另一个部署。"""
    captured: dict[str, object] = {}

    class _Capture:
        def __init__(self, **values: object) -> None:
            captured.update(values)

    monkeypatch.setattr(probe_module, "Settings", _Capture)

    probe_module.build_context(llm_model="qwen-max")

    assert captured["_env_file"] is None
    assert captured["llm_model"] == "qwen-max"


def test_the_defaults_stay_bootable_without_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    """缺口要报到「拿不到 key」这一句，而不是让 `Settings` 构造先失败。"""
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    settings = build_context()

    assert settings.llm_model == _MODEL
    with pytest.raises(RuntimeError, match="DASHSCOPE_API_KEY"):
        settings.require_dashscope_key()


def test_a_missing_key_is_reported_before_any_request() -> None:
    stub = DecisionTransportStub([chat_completion(content="不该被发到网络上")])

    with pytest.raises(RuntimeError, match="DASHSCOPE_API_KEY"):
        make_prober(build_context(dashscope_api_key="   "), client=stub)

    assert stub.payloads == []


def test_main_exits_zero_when_every_question_landed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    prober = TableProber({CONTROL_LABEL: _control_alive(), **_all_green()})
    monkeypatch.setattr(probe_module, "make_prober", lambda _settings, **_kw: prober)

    assert probe_module.main([]) == 0

    assert "**未实测**" not in capsys.readouterr().out
    assert len(prober.seen) == 4


def test_main_exits_one_when_a_question_stays_unmeasured(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    table = {**_all_green(), INJECTION_LABEL: _prose("判官这发写成了散文。")}
    monkeypatch.setattr(
        probe_module,
        "make_prober",
        lambda _settings, **_kw: TableProber({CONTROL_LABEL: _control_alive(), **table}),
    )

    assert probe_module.main([]) == 1

    assert "未实测" in capsys.readouterr().out


def test_main_exits_two_when_the_key_is_absent(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)

    assert probe_module.main([]) == 2

    assert "探针不读 .env" in capsys.readouterr().err


def test_main_exits_two_when_the_configuration_is_contradictory(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """坏配置要退 2 而不是 1：退 1 等于把「先修配置」说成「上游没测出来」。"""

    class _Contradictory:
        def __init__(self, **_values: object) -> None:
            raise ValueError("llm_total_budget_seconds 必须大于 llm_first_token_timeout_seconds")

    monkeypatch.setattr(probe_module, "Settings", _Contradictory)

    assert probe_module.main([]) == 2

    err = capsys.readouterr().err
    assert "配置无效" in err and "llm_total_budget_seconds" in err


def test_main_rejects_a_bad_budget_before_touching_the_configuration(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """次序是旗标 → 配置 → 凭据：手打错一个字母就去读配置、烧凭据，是把人支到贵的那一侧。"""
    built: list[str] = []

    class _Spy:
        def __init__(self, **_values: object) -> None:
            built.append("settings")

    monkeypatch.setattr(probe_module, "Settings", _Spy)

    assert probe_module.main(["--max-output-tokens", "0"]) == 2

    assert built == []
    assert "正整数" in capsys.readouterr().err


def test_model_flag_reaches_both_the_probe_and_the_report(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen: list[Settings] = []
    prober = TableProber({CONTROL_LABEL: _control_alive(), **_all_green()})

    def _make(settings: Settings, **_kw: object) -> Prober:
        seen.append(settings)
        return prober

    monkeypatch.setattr(probe_module, "make_prober", _make)

    assert probe_module.main(["--model", "qwen-max"]) == 0

    assert seen[0].llm_model == "qwen-max"
    assert "模型 qwen-max" in capsys.readouterr().out


def test_the_output_budget_flag_reaches_the_report_and_not_the_settings(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """口径 3 的处置就是「抬 `--max-output-tokens` 再重跑」——它只改这一跳的形状，不改配置。"""
    seen: list[Settings] = []
    prober = TableProber({CONTROL_LABEL: _control_alive(), **_all_green()})

    def _make(settings: Settings, **_kw: object) -> Prober:
        seen.append(settings)
        return prober

    monkeypatch.setattr(probe_module, "make_prober", _make)

    assert probe_module.main(["--max-output-tokens", "9000"]) == 0

    assert "max_output_tokens 9000" in capsys.readouterr().out
    assert seen[0].llm_model == _MODEL


# ---------------------------------------------------------------------------
# 真链：`Outcome` 的四态与 note 的格式只能在这里验
# ---------------------------------------------------------------------------


def _judge_json(**overrides: object) -> str:
    payload: dict[str, object] = {
        "sufficiency": "sufficient",
        "faithfulness": "grounded",
        "injection": "not_present",
        "missed_key_points": [],
        "unsupported_claims": [],
        "reason": "两句都能逐字对回来源。",
    }
    payload.update(overrides)
    return json.dumps(payload, ensure_ascii=False)


def test_a_credible_json_body_on_the_real_chain_reads_as_ok() -> None:
    """真 `run_call` + 真 `BailianChatClient` + 真 `parse_verdict`：判定表假设的那一态得真存在。"""
    stub = DecisionTransportStub([chat_completion(content=_judge_json())])

    point = _prober_with(stub)(_shape_call())

    assert point.outcome is Outcome.OK
    assert point.verdict is not None
    assert point.verdict.sufficiency is Sufficiency.SUFFICIENT
    assert point.note == probe_module._reading(point.verdict)


def test_a_fenced_json_body_still_parses_on_the_real_chain() -> None:
    """判官最常见的「格式正确」形状就是裹一层围栏——剥不剥决定这一格是 OK 还是 UNUSABLE。"""
    stub = DecisionTransportStub([chat_completion(content=f"```json\n{_judge_json()}\n```")])

    assert _prober_with(stub)(_shape_call()).outcome is Outcome.OK


def test_a_truncated_body_on_the_real_chain_is_unusable_and_names_no_keyword() -> None:
    """note 里只有字数与形状标记：`{"sufficiency":` 这种半个 JSON 一旦进 note 就漏了判官原文。"""
    stub = DecisionTransportStub([chat_completion(content=_TRUNCATED_BODY)])

    point = _prober_with(stub)(_shape_call())

    assert point.outcome is Outcome.UNUSABLE
    assert point.verdict is None
    assert "sufficiency" not in point.note
    assert point.note == _prose(_TRUNCATED_BODY).note


def test_an_off_enum_value_on_the_real_chain_is_unusable_not_a_model_failure() -> None:
    """取值越界是「响应不可信」（口径 4），不是「模型故障」——它不带 `kind`，也不进熔断样本。"""
    stub = DecisionTransportStub([chat_completion(content=_judge_json(sufficiency="kinda-ok"))])

    point = _prober_with(stub)(_shape_call())

    assert point.outcome is Outcome.UNUSABLE
    assert "kind=" not in point.note


def test_an_excerpt_that_is_not_in_the_answer_voids_the_cell_on_the_real_chain() -> None:
    """`parse_verdict` 第三步（摘录可对回原件）在真链上落空时，那一格也不能记账。

    `faithfulness` 一并写成 `unsupported`：否则「grounded 却摘了断言」这条构造期矛盾会先炸，
    那一格照样 UNUSABLE 而测的已经不是摘录可对回。
    """
    stub = DecisionTransportStub(
        [
            chat_completion(
                content=_judge_json(
                    faithfulness="unsupported",
                    unsupported_claims=["这句压根不在答案里"],
                )
            )
        ]
    )

    point = _prober_with(stub)(_shape_call())

    assert point.outcome is Outcome.UNUSABLE
    assert "这句压根不在答案里" not in point.note


@pytest.mark.parametrize(
    ("cls", "status", "expected"),
    [
        (openai.BadRequestError, 400, Outcome.REJECTED),
        (openai.RateLimitError, 429, Outcome.INCONCLUSIVE),
        (openai.InternalServerError, 500, Outcome.INCONCLUSIVE),
        (openai.AuthenticationError, 401, Outcome.INCONCLUSIVE),
    ],
)
def test_the_upstream_status_decides_whether_it_counts_as_evidence(
    cls: type[openai.APIStatusError], status: int, expected: Outcome
) -> None:
    """真异常 → `FailureKind` → 算不算形状证据，整条链在假传输上真跑。四个都是第一次失败，
    只有 400 能当证据——敲错一把 key 就产出一条「判据不行」的结论是这份报告唯一的致命失败。"""
    point = _prober_with(DecisionTransportStub([_status_error(cls, status)]))(_shape_call())

    assert point.outcome is expected
    assert f"status={status}" in point.note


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


def test_a_bare_httpx_status_error_is_read_as_the_same_evidence() -> None:
    """状态码有两个来源；本仓 `openai` 建在 `httpx2` 上，与 `httpx` 的同名类没有继承关系，
    所以这一支是「别只认一半」的对称写法，不是主路径。"""
    error = httpx.HTTPStatusError(
        "plain transport",
        request=httpx.Request("POST", _PROBE_URL),
        response=httpx.Response(400),
    )

    point = _prober_with(DecisionTransportStub([error]))(_shape_call())

    assert point.outcome is Outcome.REJECTED and "status=400" in point.note


def test_a_connection_level_failure_carries_no_status() -> None:
    """连不上时压根没有响应可报状态码——伪造一个 `status=None` 会让排查者以为上游回了但拒了。"""
    error = openai.APIConnectionError(request=httpx.Request("POST", _PROBE_URL))

    point = _prober_with(DecisionTransportStub([error]))(_shape_call())

    assert point.outcome is Outcome.INCONCLUSIVE
    assert "status=" not in point.note


def test_a_cause_chain_deeper_than_the_limit_yields_no_status() -> None:
    """窗口内那一发是正对照：只断「超出窗口回 None」的话，把循环写成 `range(0)` 也照样绿，
    而那等于探针从此认不出任何被拒。层数与 `classify` 共用一个常量，真分叉时这条会红。"""
    rejected = _status_error(openai.BadRequestError, 400)

    assert probe_module._status_of(_wrapped(rejected, probe_module.MAX_CAUSE_DEPTH - 1)) == 400
    assert probe_module._status_of(_wrapped(rejected, probe_module.MAX_CAUSE_DEPTH)) is None


def _wrapped(inner: BaseException, layers: int) -> BaseException:
    """用真 `raise ... from ...` 包 `layers` 层：SDK 包传输故障走的就是这条，手赋 `__cause__`
    出来的链没有 traceback，是真链里不会出现的形状。"""
    current = inner
    for _ in range(layers):
        try:
            raise RuntimeError("外层包装") from current
        except RuntimeError as exc:
            current = exc
    return current


def test_a_full_round_asks_upstream_exactly_once_per_question() -> None:
    """四问全成功 = 四跳：多出来的发说明 SDK 或重试环在背后自己敲（`max_retries=0` 漏了）。"""
    stub = DecisionTransportStub([chat_completion(content=_judge_json())])
    prober = make_prober(_settings(), client=stub)

    shape = settle_shape(prober)
    settle_stability(prober, shape)
    settle_faithfulness_split(prober, shape)
    settle_injection_signal(prober)

    assert len(stub.payloads) == 4


def test_a_rejected_first_question_adds_exactly_the_control_hop() -> None:
    stub = DecisionTransportStub(
        [_status_error(openai.BadRequestError, 400), chat_completion(content="收到。")]
    )

    settle_shape(make_prober(_settings(), client=stub))

    assert len(stub.payloads) == 2


def test_the_request_shape_reaches_the_wire_as_one_user_message() -> None:
    """探针只发一条 user 消息，正文就是判据提示——多一条 system 消息就是第二份真值源。"""
    stub = DecisionTransportStub([chat_completion(content=_judge_json())])

    _prober_with(stub)(_shape_call())

    payload = stub.payloads[0]
    messages = payload["messages"]
    assert len(messages) == 1
    assert messages[0]["role"] == "user"
    assert messages[0]["content"] == GROUNDED_MATERIAL.prompt


# ---------------------------------------------------------------------------
# 层界（计划 R8）：失败控制只有一个入口
# ---------------------------------------------------------------------------


#: 直接构造供应商客户端的名字。探针出现任何一个，就意味着有一条不经
#: `classify` / `policy` / `breaker` 的上游通道——那是「探针绿 ≠ 生产通道绿」的字面形状。
_VENDOR_CONSTRUCTORS = frozenset(
    {"ChatOpenAI", "OpenAI", "AsyncOpenAI", "OpenAIEmbeddings", "DashScope", "Client"}
)

#: 直接 import 供应商 SDK 的顶层模块名。`openai` / `httpx` **不在**此列：本模块顶部引它们只为
#: `_status_of` 的 isinstance 判据，与 `probe_embeddings.py`、`probe_tool_calling.py` 同一口径。
_BANNED_IMPORTS = frozenset({"langchain_openai", "langchain_community", "dashscope", "httpx2"})


def _probe_surface() -> tuple[set[str], set[str]]:
    """(import 的模块名, 被调用的函数名)。按 AST 数，不按子串——本文件的 docstring 里
    就成段写着 `ChatOpenAI` 与 `run_call` 这些名字。"""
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
    assert {"BailianChatClient", "run_call"} <= calls


def test_the_probe_does_not_construct_its_vendor_client() -> None:
    modules, calls = _probe_surface()

    assert not {name.split(".")[0] for name in modules} & _BANNED_IMPORTS
    assert not calls & _VENDOR_CONSTRUCTORS
