"""探针的判定表：网络被收敛成一个注入点，于是三张结论表可以离线全跑。

`tools/probe_tool_calling.py` 不进 `make test`（无凭据、无网络），它对仓库的唯一产出是「可以
抄回计划的那三行 VERDICT」。那句话最坏的错误不是报错，而是**看起来合理**：一次 401 被读成
「compatible-mode 不收 tools」，回填后 R2 那一格就成了一个没人能复现的结论；反过来一次
`200 + 零调用` 被读成「跑通了」，决策步照此实现，而它永远不产调用——两个假结论都会进文档。

所以这里钉两层：

1. **判定表**——四态与三问的每一支，加上每个失败点后面必补的那一发对照。`TableProber` 按
   `case.label` 查表，表里没写的 label **KeyError**，不兜成「大概可用」（兜住就等于判定少敲
   一发而结论照抄）。
2. **`Outcome` 是怎么来的**——真 `ChatOpenAI` + 真 `decide_turn`，只有最后一跳 HTTP 是假的
   （`stubs.DecisionTransportStub`）。第一层假设「400 → REJECTED、401 → INCONCLUSIVE」，
   而那条映射（异常 → `FailureKind` → 算不算 tools 段的证据）横跨 `classify` 与 `call`，
   手造 `ModelCallError` 只能喂判定表里「`_failure` 读完 `.kind` 之后」那半段；真异常进来
   的那半段只能在真链上验，否则被验的那一层就被换成了用例自己。

判定表里的 `note` **不在用例里重写一遍格式**，一律走模块自己的 `_reading` / `_failure` 取真
输出：`settle_*` 靠「自称 tool_calls」「命中声明」这些子串判档，两边各拼各的字符串就会一起
错成装饰（改了文案而用例照绿，或用例发明了一个报告里不会出现的形状）。
"""

from __future__ import annotations

import httpx
import openai
import pytest

import kb.tools.probe_tool_calling as probe_module
from kb.core.config import Settings
from kb.llm.call import ModelCallError
from kb.llm.policy import Action, FailureKind
from kb.llm.toolcall import AssistantTurn, ToolCall
from kb.tools.probe_tool_calling import (
    ACCEPTANCE_CASE,
    PARALLEL_OFF_CASE,
    PARALLEL_ON_CASE,
    THINKING_CASE,
    Outcome,
    ProbeCase,
    ProbePoint,
    Prober,
    Verdict,
    build_context,
    make_prober,
    render_report,
    run_case,
    settle_acceptance,
    settle_multiplicity,
    settle_thinking,
)
from stubs import DecisionTransportStub, chat_completion, wire_tool_call

#: 凭据哨兵值：断「报告不带 key」用的就是这一串，改它会让那条断言变成装饰。
_FAKE_KEY = "sk-probe-secret-must-not-leak"
#: 状态码从这里读，路径本身不参与判定，但不能没有（httpx 会拒）。
_PROBE_URL = "https://dashscope.invalid/compatible-mode/v1/chat/completions"
#: 与 `Settings.llm_model` 的默认值一致；`--model` 那条用例改的就是一串之差的另一个值。
_MODEL = "qwen3.8-flash"

_Entry = tuple[Outcome, str]
"""判定表的一项：一个探测点的 (结局, 文案)。"""


def _turn(
    *names: str, finish: str = "tool_calls", text: str = "", rejected: tuple[str, ...] = ()
) -> AssistantTurn:
    """一份「上游已经回完了」的决策产出。

    `rejected` 造的是 langchain 看得见、但 args 解析失败的那一档（`ToolCall.rejected=True`），
    它仍然算「产出了调用」，所以判 OK——探针问的是「tools 段有没有被当声明」，不是「参数对不对」。
    """
    calls = tuple(
        ToolCall(
            call_id=f"c{index}",
            name=name,
            arguments={} if name in rejected else {"query": "住宿标准"},
            rejected=name in rejected,
        )
        for index, name in enumerate(names, start=1)
    )
    return AssistantTurn(
        text=text, calls=calls, model=_MODEL, attempt=1, finish_reason=finish, usage=None
    )


def _point(case: ProbeCase, *names: str, **kwargs: object) -> ProbePoint:
    """把一份产出过成模块自己的 `_reading`，拿到报告里会出现的那条文案。"""
    return probe_module._reading(case, _turn(*names, **kwargs))  # type: ignore[arg-type]


def _ok(case: ProbeCase, *names: str, **kwargs: object) -> _Entry:
    point = _point(case, *names or ("probe_kb_query",), **kwargs)
    return (point.outcome, point.note)


def _silent(case: ProbeCase, *, promised: bool) -> _Entry:
    """两种「零调用」必须分开造：一种要改设计，一种只要换问法。"""
    point = _point(
        case,
        finish="tool_calls" if promised else "stop",
        text="" if promised else "标准是每晚上限 500 元。",
    )
    return (point.outcome, point.note)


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


def _wrapped(inner: BaseException, layers: int) -> BaseException:
    """把 `inner` 往上包 `layers` 层 `raise ... from ...`，返回因果链的最外层。

    用真 `raise from` 而不是直接赋 `__cause__`：SDK 把传输故障包成 `APIConnectionError` 走的就是
    前者（`classify` 第 5 条追的也是它），手工赋值出来的链没有 traceback，是一个真链里不出现的形状。
    """
    current = inner
    for _ in range(layers):
        try:
            raise RuntimeError("外层包装") from current
        except RuntimeError as exc:
            current = exc
    return current


def _model_error(kind: FailureKind) -> ModelCallError:
    """`run_call` 走完链后抛的那一个。

    判定表只喂 `_failure`，而它只读 `.kind`，所以这里不挂 `__cause__`。「真状态码 → `kind` →
    算不算 tools 证据」那条链不靠手造异常测——它在第二层用真 `decide_turn` 跑，那里
    `__cause__` 是 SDK 抛出来的原物。
    """
    return ModelCallError("决策失败", model=_MODEL, attempt=1, kind=kind, action=Action.FAIL_FAST)


def _failed(case: ProbeCase, kind: FailureKind) -> _Entry:
    point = probe_module._failure(case, _model_error(kind))  # 文案由被验的函数决定，不在用例里编
    return (point.outcome, point.note)


def _control(case: ProbeCase) -> ProbeCase:
    return case.without_tools()


def _control_alive(case: ProbeCase) -> _Entry:
    """对照活着：没声明 tools，所以「直接作答」正是预期读数。"""
    return _silent(_control(case), promised=False)


def _control_dead(case: ProbeCase) -> _Entry:
    return _failed(_control(case), FailureKind.AUTH)


class TableProber:
    """按 `case.label` 查表的假 Prober，并记下每一发收到的完整形状。"""

    def __init__(self, table: dict[str, _Entry]) -> None:
        self._table = table
        self.seen: list[ProbeCase] = []

    def __call__(self, case: ProbeCase) -> ProbePoint:
        self.seen.append(case)
        outcome, note = self._table[case.label]
        return ProbePoint(case.label, outcome, note)


def _acceptance(head: _Entry, control: _Entry | None = None) -> Verdict:
    table = {ACCEPTANCE_CASE.label: head}
    if control is not None:
        table[_control(ACCEPTANCE_CASE).label] = control
    return settle_acceptance(TableProber(table), ACCEPTANCE_CASE)


def _thinking(head: _Entry, baseline: _Entry, control: _Entry | None = None) -> Verdict:
    """第二问的判据要成对读，所以关思考那一路是真跑出来的 `Verdict`，不是手填的枚举。"""
    acceptance = _acceptance(baseline)
    table = {THINKING_CASE.label: head, ACCEPTANCE_CASE.label: baseline}
    if control is not None:
        table[_control(THINKING_CASE).label] = control
    return settle_thinking(TableProber(table), acceptance, THINKING_CASE)


def _multiplicity(
    off: _Entry, on: _Entry, off_control: _Entry | None = None, on_control: _Entry | None = None
) -> Verdict:
    table = {PARALLEL_OFF_CASE.label: off, PARALLEL_ON_CASE.label: on}
    if off_control is not None:
        table[_control(PARALLEL_OFF_CASE).label] = off_control
    if on_control is not None:
        table[_control(PARALLEL_ON_CASE).label] = on_control
    return settle_multiplicity(TableProber(table), PARALLEL_OFF_CASE, PARALLEL_ON_CASE)


# ---------------------------------------------------------------------------
# 对照那一发：什么时候补，补的时候只动什么
# ---------------------------------------------------------------------------


def test_a_healthy_point_never_burns_a_control_request() -> None:
    """`OK` 与 `SILENT` 的 HTTP 都成功了，补对照只会多敲一发而结论一个字都不变。"""
    prober = TableProber({ACCEPTANCE_CASE.label: _ok(ACCEPTANCE_CASE)})

    points = run_case(prober, ACCEPTANCE_CASE)

    assert [point.outcome for point in points] == [Outcome.OK]
    assert len(prober.seen) == 1


def test_a_silent_point_never_burns_a_control_request() -> None:
    prober = TableProber({ACCEPTANCE_CASE.label: _silent(ACCEPTANCE_CASE, promised=True)})

    points = run_case(prober, ACCEPTANCE_CASE)

    assert [point.outcome for point in points] == [Outcome.SILENT]
    assert len(prober.seen) == 1


@pytest.mark.parametrize(
    "kind", [FailureKind.BAD_REQUEST, FailureKind.RATE_LIMITED], ids=["rejected", "inconclusive"]
)
def test_a_point_that_did_not_succeed_gets_a_control(kind: FailureKind) -> None:
    """被拒与没跑成都要补对照：不补的话「上游整体坏了」与「tools 段被拒」两种形状合流。"""
    prober = TableProber(
        {
            ACCEPTANCE_CASE.label: _failed(ACCEPTANCE_CASE, kind),
            _control(ACCEPTANCE_CASE).label: _control_alive(ACCEPTANCE_CASE),
        }
    )

    points = run_case(prober, ACCEPTANCE_CASE)

    assert len(points) == 2
    assert points[1].alive


def test_the_control_drops_only_the_tools_block() -> None:
    """对照必须是「同一发请求减去 tools」。多改一个轴，活着的对照就说不清是谁的功劳。"""
    prober = TableProber(
        {
            THINKING_CASE.label: _failed(THINKING_CASE, FailureKind.BAD_REQUEST),
            _control(THINKING_CASE).label: _control_alive(THINKING_CASE),
        }
    )

    run_case(prober, THINKING_CASE)

    head, control = prober.seen
    assert control.tools == ()
    assert control.question == head.question
    assert control.enable_thinking is head.enable_thinking
    assert control.parallel_tool_calls is head.parallel_tool_calls
    assert "对照" in control.label


# ---------------------------------------------------------------------------
# 问题一：tools 段到底被不被认
# ---------------------------------------------------------------------------


def test_an_effective_tools_block_reads_as_accepted() -> None:
    verdict = _acceptance(_ok(ACCEPTANCE_CASE, "probe_kb_query"))

    assert verdict.conclusive
    assert "接受且生效" in verdict.statement


def test_promise_without_calls_is_its_own_verdict() -> None:
    """`finish_reason=tool_calls` 而零调用：HTTP 全程成功，而通路是死的。"""
    verdict = _acceptance(_silent(ACCEPTANCE_CASE, promised=True))

    assert verdict.conclusive
    assert "接受但不遵守" in verdict.statement


def test_answering_without_calling_is_not_either_of_those() -> None:
    """「直接作答」分不清 tools 被忽略还是模型选择不调用——只能算未实测，不能算结论。"""
    verdict = _acceptance(_silent(ACCEPTANCE_CASE, promised=False))

    assert not verdict.conclusive
    assert verdict.statement.startswith("**未实测**")
    assert "换" in verdict.statement


def test_a_rejection_with_a_living_control_is_attributed_to_the_tools_block() -> None:
    verdict = _acceptance(
        _failed(ACCEPTANCE_CASE, FailureKind.BAD_REQUEST), _control_alive(ACCEPTANCE_CASE)
    )

    assert verdict.conclusive
    assert "不接受或不可用" in verdict.statement


def test_a_rejection_whose_control_also_fails_voids_the_round() -> None:
    """对照也失败 = 凭据或上游坏了。写成「tools 被拒」就是一条没人能复现的假结论。"""
    verdict = _acceptance(
        _failed(ACCEPTANCE_CASE, FailureKind.BAD_REQUEST), _control_dead(ACCEPTANCE_CASE)
    )

    assert not verdict.conclusive
    assert "不能归因" in verdict.statement


def test_a_credential_failure_is_not_evidence_about_the_tools_block() -> None:
    """401 在判定之前就被摘掉：它连对照都不需要读。"""
    prober = TableProber(
        {
            ACCEPTANCE_CASE.label: _failed(ACCEPTANCE_CASE, FailureKind.AUTH),
            _control(ACCEPTANCE_CASE).label: _control_alive(ACCEPTANCE_CASE),
        }
    )

    verdict = settle_acceptance(prober, ACCEPTANCE_CASE)

    assert not verdict.conclusive
    assert "它说的不是 tools 段" in verdict.statement


def test_a_call_to_an_undeclared_tool_is_read_as_a_rejection() -> None:
    """名字不在声明集里 ⇒ 要么上游没把 tools 当声明，要么模型凭空编。两种都不能算生效。"""
    entry = _point(ACCEPTANCE_CASE, "made_up_tool")
    verdict = _acceptance((entry.outcome, entry.note), _control_alive(ACCEPTANCE_CASE))

    assert entry.outcome is Outcome.REJECTED
    assert verdict.conclusive and "不接受或不可用" in verdict.statement


# ---------------------------------------------------------------------------
# 问题二（R2）：思考模式与非流式 tools 能不能共存
# ---------------------------------------------------------------------------


def test_thinking_still_producing_calls_keeps_the_non_streaming_design() -> None:
    verdict = _thinking(
        _ok(THINKING_CASE, "probe_kb_query"), _ok(ACCEPTANCE_CASE, "probe_kb_query")
    )

    assert verdict.conclusive
    assert "不成立" in verdict.statement
    assert "不必改成流式" in verdict.statement


def test_thinking_rejected_with_a_living_control_points_at_the_thinking_flag() -> None:
    verdict = _thinking(
        _failed(THINKING_CASE, FailureKind.BAD_REQUEST),
        _ok(ACCEPTANCE_CASE, "probe_kb_query"),
        _control_alive(THINKING_CASE),
    )

    assert verdict.conclusive
    assert "决策步必须关思考" in verdict.statement


def test_thinking_rejecting_even_the_minimal_request_is_a_different_conclusion() -> None:
    """对照也挂时断的是「思考模式本身跑不成」，与「思考 + tools 被拒」必须分档写。"""
    verdict = _thinking(
        _failed(THINKING_CASE, FailureKind.BAD_REQUEST),
        _ok(ACCEPTANCE_CASE, "probe_kb_query"),
        _control_dead(THINKING_CASE),
    )

    assert verdict.conclusive
    assert "不带 tools" in verdict.statement
    assert "enable_thinking=False" in verdict.statement


def test_thinking_that_goes_silent_while_the_baseline_works_says_so() -> None:
    verdict = _thinking(
        _silent(THINKING_CASE, promised=True), _ok(ACCEPTANCE_CASE, "probe_kb_query")
    )

    assert verdict.conclusive
    assert "开思考拿不到调用而关思考可以" in verdict.statement


def test_thinking_cannot_be_judged_when_the_baseline_has_no_reading() -> None:
    """关思考那一路本身没跑通，两档差异就归不到思考模式上。"""
    verdict = _thinking(
        _silent(THINKING_CASE, promised=True), _silent(ACCEPTANCE_CASE, promised=False)
    )

    assert not verdict.conclusive
    assert "无法归因给思考模式" in verdict.statement


def test_a_thinking_request_that_never_ran_is_not_a_verdict() -> None:
    verdict = _thinking(
        _failed(THINKING_CASE, FailureKind.UPSTREAM_ERROR),
        _ok(ACCEPTANCE_CASE, "probe_kb_query"),
        _control_alive(THINKING_CASE),
    )

    assert not verdict.conclusive
    assert "没跑成" in verdict.statement


# ---------------------------------------------------------------------------
# 问题三 + 四：parallel_tool_calls 与一次响应的条数、次序
# ---------------------------------------------------------------------------


def test_two_calls_under_parallel_false_mean_the_parameter_is_ignored() -> None:
    verdict = _multiplicity(
        _ok(PARALLEL_OFF_CASE, "probe_kb_query", "probe_expense"),
        _ok(PARALLEL_ON_CASE, "probe_kb_query", "probe_expense"),
    )

    assert verdict.conclusive
    assert "参数不遵守" in verdict.statement


def test_one_call_off_and_two_on_means_the_parameter_holds() -> None:
    verdict = _multiplicity(
        _ok(PARALLEL_OFF_CASE, "probe_kb_query"),
        _ok(PARALLEL_ON_CASE, "probe_kb_query", "probe_expense"),
    )

    assert verdict.conclusive
    assert "参数生效" in verdict.statement
    assert "声明序一致" in verdict.statement


def test_a_reversed_order_is_reported_instead_of_assumed() -> None:
    """次序是 ⑤ 拼审计与去重键要用的读数，上游不按声明序回就得说出来。"""
    verdict = _multiplicity(
        _ok(PARALLEL_OFF_CASE, "probe_kb_query"),
        _ok(PARALLEL_ON_CASE, "probe_expense", "probe_kb_query"),
    )

    assert "次序**不**按声明序" in verdict.statement


def test_two_identical_readings_measure_nothing() -> None:
    verdict = _multiplicity(
        _ok(PARALLEL_OFF_CASE, "probe_kb_query"),
        _ok(PARALLEL_ON_CASE, "probe_kb_query"),
    )

    assert not verdict.conclusive
    assert "差异量不出来" in verdict.statement


def test_a_dead_control_in_either_group_voids_the_comparison() -> None:
    """两档共用同一个上游：任何一档的对照死了，「参数差异」就无从算起。"""
    verdict = _multiplicity(
        _failed(PARALLEL_OFF_CASE, FailureKind.BAD_REQUEST),
        _ok(PARALLEL_ON_CASE, "probe_kb_query", "probe_expense"),
        _control_dead(PARALLEL_OFF_CASE),
    )

    assert not verdict.conclusive
    assert "量不出参数差异" in verdict.statement


def test_a_group_without_a_reading_voids_the_comparison() -> None:
    """SILENT 算「上游说了话」（`ProbePoint.alive`），限流不算——两档必须分别挡。

    拿 SILENT 当「没有读数」会让一次「上游 200 但只回一条」被写成量不出参数差异，而它恰恰
    是这一问想要的答案。所以这里用没跑成的那一档，SILENT 那一档在上面的用里判。
    """
    verdict = _multiplicity(
        _failed(PARALLEL_OFF_CASE, FailureKind.RATE_LIMITED),
        _ok(PARALLEL_ON_CASE, "probe_kb_query", "probe_expense"),
        _control_alive(PARALLEL_OFF_CASE),
    )

    assert not verdict.conclusive
    assert "没有可用读数" in verdict.statement


# ---------------------------------------------------------------------------
# 护栏：认不出形状要报错，不兜成相反的结论
# ---------------------------------------------------------------------------


def test_a_note_the_module_never_writes_raises_instead_of_reading_zero() -> None:
    """兜成 0 会把一次文案改动变成「上游一条都没给」——正好是相反的结论。"""
    with pytest.raises(ValueError, match="不是本模块拼出的形状"):
        probe_module._call_count(ProbePoint("x", Outcome.OK, "上游说了一些别的话"))

    with pytest.raises(ValueError, match="不是整数"):
        probe_module._call_count(ProbePoint("x", Outcome.OK, "调用 若干 条（可执行 1，被拒 0）"))


def test_the_order_verdict_says_when_there_is_nothing_to_compare() -> None:
    note = _point(PARALLEL_ON_CASE, "probe_kb_query").note
    assert "条数不足" in probe_module._order_note(
        ProbePoint("x", Outcome.OK, note), PARALLEL_ON_CASE
    )

    no_names = _point(PARALLEL_ON_CASE, "made_up").note
    assert "无从判定" in probe_module._order_note(
        ProbePoint("x", Outcome.OK, no_names), PARALLEL_ON_CASE
    )


def test_an_empty_ledger_is_not_a_verdict() -> None:
    with pytest.raises(ValueError, match="空账不能叫结论"):
        Verdict("问题", (), True, "本机带凭据实测： Something")


def test_an_unmeasured_statement_has_to_say_so() -> None:
    point = ProbePoint("x", Outcome.INCONCLUSIVE, "note")
    with pytest.raises(ValueError, match="未实测"):
        Verdict("问题", (point,), False, "本机带凭据实测：看着像结论")


# ---------------------------------------------------------------------------
# 真构造 + 假传输：Outcome 的四态是从哪儿来的
# ---------------------------------------------------------------------------


def _settings() -> Settings:
    return build_context(dashscope_api_key=_FAKE_KEY)


def _prober_with(stub: DecisionTransportStub) -> Prober:
    """真 `BailianChatClient` + 真 `decide_turn`，只有最后一跳 HTTP 是假的。"""
    return make_prober(_settings(), client=stub)


def test_a_real_construction_reports_the_shape_it_got_back() -> None:
    body = chat_completion(
        content=None,
        calls=[wire_tool_call("probe_kb_query", '{"query": "住宿标准"}', "c1")],
        finish="tool_calls",
    )
    stub = DecisionTransportStub([body])

    point = _prober_with(stub)(ACCEPTANCE_CASE)

    assert point.outcome is Outcome.OK
    assert "命中声明 probe_kb_query" in point.note
    assert len(stub.payloads) == 1
    payload = stub.payloads[0]
    # 探的是生产通路而不是裸 HTTP：schema 必须逐字节是我们那份（`convert_to_openai_tool` 原样透传）
    assert payload["tools"][0] is ACCEPTANCE_CASE.tools[0]
    assert payload["parallel_tool_calls"] is False
    assert payload["stream"] is False
    assert payload["model"] == _MODEL


def test_the_control_request_drops_the_tools_key_entirely() -> None:
    """对照不发 `tools: []` 那个没量过的形状——它是「跳过 bind_tools」的可观测结果。"""
    stub = DecisionTransportStub([chat_completion(content="标准是每晚 500 元。", finish="stop")])

    _prober_with(stub)(ACCEPTANCE_CASE.without_tools())

    assert "tools" not in stub.payloads[0]
    assert "parallel_tool_calls" not in stub.payloads[0]


def test_the_thinking_flag_reaches_the_body_under_the_key_the_vendor_reads() -> None:
    """R2 断的就是「我们真发了 enable_thinking」，不是「我们想发」。"""
    stub = DecisionTransportStub([chat_completion(content="甲", finish="stop")])

    _prober_with(stub)(THINKING_CASE)

    assert stub.payloads[0]["extra_body"] == {"enable_thinking": True}


def test_a_call_with_an_empty_id_is_read_as_unusable_not_successful() -> None:
    """空 id 原样上 wire（实测不会被补），回灌时无法对应 → 这一发对接口形状仍是结论。"""
    body = chat_completion(
        content=None, calls=[wire_tool_call("probe_kb_query", "{}", "")], finish="tool_calls"
    )
    stub = DecisionTransportStub([body])

    point = _prober_with(stub)(ACCEPTANCE_CASE)

    assert point.outcome is Outcome.REJECTED
    assert "跑通但回灌不了" in point.note


def test_a_promise_without_calls_survives_the_real_chain() -> None:
    """`finish=tool_calls` + 零调用：静默失效那一档在真装配上也分得出来。"""
    stub = DecisionTransportStub([chat_completion(content=None, finish="tool_calls")])

    point = _prober_with(stub)(ACCEPTANCE_CASE)

    assert point.outcome is Outcome.SILENT
    assert "自称 tool_calls" in point.note


def test_a_ghost_tool_name_survives_the_real_chain() -> None:
    body = chat_completion(
        content=None, calls=[wire_tool_call("made_up_tool", "{}", "c1")], finish="tool_calls"
    )
    stub = DecisionTransportStub([body])

    point = _prober_with(stub)(ACCEPTANCE_CASE)

    assert point.outcome is Outcome.REJECTED
    assert "调了未声明的" in point.note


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
    """真异常 → `FailureKind` → 算不算 tools 段的证据，整条链在假传输上真跑。

    四个都是「第一次失败」，只有 400 能当证据。把 401 也算进去，一轮敲错凭据的探测就会产出
    一条**看起来正常**的接口结论——那是这份报告唯一的致命失败模式。
    """
    stub = DecisionTransportStub([_status_error(cls, status)])

    point = _prober_with(stub)(ACCEPTANCE_CASE)

    assert point.outcome is expected
    assert f"status={status}" in point.note


def test_a_bare_httpx_status_error_is_read_as_the_same_evidence() -> None:
    """状态码有两个来源：openai 的 `APIStatusError`，以及我们自己直连 httpx 的那条路。

    后者打不到供应商（本仓装的 `openai` 建在 `httpx2` 上，与 `httpx` 的同名类没有继承关系，
    见 `llm/classify.py` 第 5 条），所以这一支是「别只认一半」的对称写法，不是主路径。
    """
    error = httpx.HTTPStatusError(
        "plain transport",
        request=httpx.Request("POST", _PROBE_URL),
        response=httpx.Response(400),
    )
    stub = DecisionTransportStub([error])

    point = _prober_with(stub)(ACCEPTANCE_CASE)

    assert point.outcome is Outcome.REJECTED and "status=400" in point.note


def test_a_connection_level_failure_carries_no_status() -> None:
    """连不上时压根没有响应可报状态码——`note` 里就不该出现 `status=`。

    伪造一个 `status=None` 的串会让排查者以为「上游回了但拒了」，而实际是本地网络。
    """
    stub = DecisionTransportStub(
        [openai.APIConnectionError(request=httpx.Request("POST", _PROBE_URL))]
    )

    point = _prober_with(stub)(ACCEPTANCE_CASE)

    assert point.outcome is Outcome.INCONCLUSIVE
    assert "status=" not in point.note


def test_a_cause_chain_deeper_than_the_limit_yields_no_status() -> None:
    """状态码只在 `MAX_CAUSE_DEPTH` 层内可认；更深就当「没有状态码」。

    层数上限是为了防一条自引用的因果链把探针挂死（`classify` 同一条），而它同时也是一个**会漏认**
    的窗口，所以两侧都要有读数：窗口内那一发是正对照——只断「超出窗口回 None」的话，把循环写成
    `range(0)` 也照样绿，而那等于探针从此认不出任何被拒。
    `MAX_CAUSE_DEPTH` 与 `classify` 共用一个常量，两侧真分叉时这条会红，不是让结论静默少一层。
    """
    rejected = _status_error(openai.BadRequestError, 400)

    assert probe_module._status_of(_wrapped(rejected, probe_module.MAX_CAUSE_DEPTH - 1)) == 400
    assert probe_module._status_of(_wrapped(rejected, probe_module.MAX_CAUSE_DEPTH)) is None


def test_a_full_round_asks_upstream_exactly_once_per_hop() -> None:
    """一发被拒 + 一发对照 = 两发请求。多出来的发说明 SDK 或重试环在背后自己敲。"""
    stub = DecisionTransportStub(
        [
            _status_error(openai.BadRequestError, 400),
            chat_completion(content="标准是每晚 500 元。", finish="stop"),
        ]
    )

    points = run_case(_prober_with(stub), ACCEPTANCE_CASE)

    assert [point.outcome for point in points] == [Outcome.REJECTED, Outcome.SILENT]
    assert len(stub.payloads) == 2


# ---------------------------------------------------------------------------
# 报告与入口
# ---------------------------------------------------------------------------


def test_the_probe_never_reads_the_env_file(monkeypatch: pytest.MonkeyPatch) -> None:
    """第 1 条口径：结论要能说清「对应哪把 key」，而 `.env` 里可能躺着另一把。"""
    captured: dict[str, object] = {}

    class _Capture:
        def __init__(self, **values: object) -> None:
            captured.update(values)

    monkeypatch.setattr(probe_module, "Settings", _Capture)

    probe_module.build_context(llm_model="qwen-max")

    assert captured["_env_file"] is None
    assert captured["llm_model"] == "qwen-max"


def test_the_defaults_stay_bootable_without_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """没凭据也得能构造配置——否则「先跑一次看它怎么说」炸在 argparse 之前。

    缺口要报到「拿不到 key」这一句，而不是让 `Settings` 构造先失败：运维看到
    `DASHSCOPE_API_KEY` 才知道要导出什么，看到 pydantic 报错只会去翻 `.env`。
    """
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    settings = build_context()

    assert settings.llm_model == _MODEL
    with pytest.raises(RuntimeError, match="DASHSCOPE_API_KEY"):
        settings.require_dashscope_key()


def test_a_missing_key_is_reported_before_any_request() -> None:
    settings = build_context(dashscope_api_key="   ")

    with pytest.raises(RuntimeError, match="DASHSCOPE_API_KEY"):
        make_prober(settings)


def _table_for_every_case() -> TableProber:
    """三问都有结论时 `main` 的返回码才是 0，所以这张表要覆盖全部四个 label。"""
    return TableProber(
        {
            ACCEPTANCE_CASE.label: _ok(ACCEPTANCE_CASE, "probe_kb_query"),
            THINKING_CASE.label: _ok(THINKING_CASE, "probe_kb_query"),
            PARALLEL_OFF_CASE.label: _ok(PARALLEL_OFF_CASE, "probe_kb_query"),
            PARALLEL_ON_CASE.label: _ok(PARALLEL_ON_CASE, "probe_kb_query", "probe_expense"),
        }
    )


def test_the_report_carries_every_question_and_no_credential(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    prober = _table_for_every_case()
    monkeypatch.setattr(probe_module, "make_prober", lambda _settings: prober)

    assert probe_module.main([]) == 0

    out = capsys.readouterr().out
    assert "## VERDICT" in out
    for question in (
        "tools 是否被 compatible-mode 接受",
        "思考模式与非流式工具调用的关系",
        "parallel_tool_calls 是否真串行",
    ):
        assert question in out
    # 第 4 条口径：报告要能直接贴进文档，所以它不许带任何上游正文，也不许带 key
    assert _FAKE_KEY not in out
    assert "只覆盖本机这一次观测" in out


def test_the_report_never_carries_the_key() -> None:
    # 两发都失败：报告里既没有可用结论，也不该出现那把 key
    verdict = _acceptance(
        _failed(ACCEPTANCE_CASE, FailureKind.AUTH), _control_dead(ACCEPTANCE_CASE)
    )

    text = render_report((verdict,), _settings())

    assert _FAKE_KEY not in text
    assert "**未实测**" in text


def test_main_exits_one_when_a_question_stays_unmeasured(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    table = {
        ACCEPTANCE_CASE.label: _ok(ACCEPTANCE_CASE, "probe_kb_query"),
        THINKING_CASE.label: _silent(THINKING_CASE, promised=False),
        PARALLEL_OFF_CASE.label: _ok(PARALLEL_OFF_CASE, "probe_kb_query"),
        PARALLEL_ON_CASE.label: _ok(PARALLEL_ON_CASE, "probe_kb_query"),
    }
    monkeypatch.setattr(probe_module, "make_prober", lambda _settings: TableProber(table))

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
    """坏配置要在**造客户端之前**退，且退成 2 而不是 1。

    与「缺 key」同一族但出口不同：`Settings` 的跨字段矛盾（`llm_total_budget_seconds` 小于单跳
    预算那一类）会从 `build_context` 里炸出来。若让它裸穿，运维看到的是一条没有形状的栈；若被
    兜成「探测失败」，退出码 1 会把「先修配置」说成「上游没测出来」——后者正是这份报告最坏的误导。
    """

    class _Contradictory:
        def __init__(self, **_values: object) -> None:
            raise ValueError("llm_total_budget_seconds 必须大于 llm_first_token_timeout_seconds")

    monkeypatch.setattr(probe_module, "Settings", _Contradictory)

    assert probe_module.main([]) == 2

    err = capsys.readouterr().err
    assert "配置无效" in err and "llm_total_budget_seconds" in err


def test_model_flag_reaches_both_the_probe_and_the_report(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`--model` 是量「另一个模型行不行」的唯一入口：它必须翻成 `LLM_MODEL`，而不是只进标题。"""
    seen: list[Settings] = []
    prober = _table_for_every_case()

    def _make(settings: Settings) -> Prober:
        seen.append(settings)
        return prober

    monkeypatch.setattr(probe_module, "make_prober", _make)

    assert probe_module.main(["--model", "qwen-max"]) == 0

    assert seen[0].llm_model == "qwen-max"
    assert "模型 qwen-max" in capsys.readouterr().out


def test_question_flag_replaces_the_single_tool_cases(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """问法只覆盖前两问：并行那一问的问题点名了两个工具，换成别的就量不出条数。"""
    prober = _table_for_every_case()
    monkeypatch.setattr(probe_module, "make_prober", lambda _settings: prober)

    assert probe_module.main(["--question", "请用 probe_kb_query 查住宿标准。"]) == 0

    questions = [case.question for case in prober.seen]
    assert questions.count("请用 probe_kb_query 查住宿标准。") == 2
    assert any(item.startswith("请同时调用 probe_kb_query 与 probe_expense") for item in questions)
