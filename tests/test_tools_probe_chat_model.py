"""生成通路探针的判定表：网络被收敛成两个注入点，于是结论逻辑可以离线全跑。

`tools/probe_chat_model.py`（通路 + 报告 + CLI）与 `tools/probe_chat_read.py`（常量、数据类、
判定、解析）都不进 `make test`（无凭据、无网络），前者对仓库的唯一产出是
「可以抄进 `rules/model-access.md` 的那几行」。那句话最坏的错误不是报错，而是**看起来合理**：
一次首字超时被读成「这个模型名不在名单里」，就会有人去改 `LLM_MODEL`——而真正该动的是预算。
所以这里钉的全是判定表，尤其这三族：

1. **三态的分界**：我方预算判死、凭据坏了、限流，全都不许落进「被拒」（口径 3）。这条另有
   `Measurement.__post_init__` 的构造期闸门兜底——文案会漂，闸门不会。
2. **VERDICT 的措辞**：推导句不许写成实测句（口径 2），「没看到 keepalive」不许写成
   「上游不发 keepalive」（单点观测）。
3. **只打机器码**：上游错误码进报告、自由文本 message 不进（口径 5），整份报告不带 key。

`FakeSampler` 是判定表的载体：表里没写的 `(model, thinking)` **KeyError**，不兜成「大概可用」——
兜住的话，矩阵少敲一格而 VERDICT 照抄，正是这一层要抓的形状。
"""

from __future__ import annotations

import json
from collections.abc import Callable

import httpx
import openai
import pytest

import kb.tools.probe_chat_model as probe_module
import kb.tools.probe_chat_read as probe_read
from kb.core.config import Settings
from kb.llm.call import ModelCallError
from kb.llm.policy import (
    FailureKind,
    FirstTokenTimeoutError,
    StreamEmptyError,
    StreamStalledError,
    TimeoutPolicy,
)
from kb.tools.probe_chat_model import (
    DEFAULT_MODELS,
    MEASURE_POLICY,
    Arrival,
    Budget,
    Measurement,
    Outcome,
    RawRun,
    RunFailure,
    build_context,
    classify_failure,
    derive_stats,
    measure,
    parse_sse_frames,
    raw_control,
    render_report,
    run_matrix,
    sse_payload,
)

#: 凭据哨兵值：断「报告不带 key」用的就是这一串，改它会让那条断言变成装饰。
_FAKE_KEY = "sk-probe-secret-must-not-leak"

#: 生产预算的替身值。刻意与 `Settings` 默认一致（15/45），因为被测的是「比生产预算」这个动作，
#: 拿一个夸张的数会让超预算那几条用例永远走不到。
_PRODUCTION_FIRST_TOKEN = 15.0


def _settings() -> Settings:
    return build_context(dashscope_api_key=_FAKE_KEY)


def _policy(**overrides: float) -> TimeoutPolicy:
    values: dict[str, float] = {
        "connect_seconds": 5.0,
        "first_token_seconds": _PRODUCTION_FIRST_TOKEN,
        "inter_chunk_seconds": 10.0,
        "total_budget_seconds": 45.0,
        **overrides,
    }
    return TimeoutPolicy(**values)


def _arrival(at: float, text: str = "", *, usage: bool = False) -> Arrival:
    return Arrival(at_seconds=at, text=text, has_usage=usage)


def _ok_row(label: str = "target thinking=off", **values: object) -> Measurement:
    """一条「跑通」的读数。默认值是判定表要的 shape，不是随手填的装饰。"""
    base: dict[str, object] = {
        "outcome": Outcome.OK,
        "note": "跑通",
        "first_byte_seconds": 0.2,
        "first_text_seconds": 1.0,
        "thinking_seconds": 0.8,
        "frames": 4,
        "text_frames": 3,
        "label": label,
    }
    base.update(values)
    label_value = base.pop("label")
    return Measurement(str(label_value), **base)  # type: ignore[arg-type]


def _row(label: str, outcome: Outcome, note: str, **values: object) -> Measurement:
    return Measurement(label, outcome, note, **values)  # type: ignore[arg-type]


class FakeSampler:
    """按 `(model, thinking)` 查表的假取样器，并记下走过的那几格。"""

    def __init__(
        self, table: dict[tuple[str, bool], tuple[tuple[Arrival, ...], RunFailure | None]]
    ):
        self._table = table
        self.calls: list[tuple[str, bool]] = []

    def __call__(self, model: str, thinking: bool) -> tuple[tuple[Arrival, ...], RunFailure | None]:
        self.calls.append((model, thinking))
        return self._table[(model, thinking)]


def _table_for(
    models: tuple[str, ...], result: tuple[tuple[Arrival, ...], RunFailure | None]
) -> dict[tuple[str, bool], tuple[tuple[Arrival, ...], RunFailure | None]]:
    return {(model, flag): result for model in models for flag in (False, True)}


# ---------------------------------------------------------------- 三态的分界（口径 3）


def test_a_stream_with_text_is_judged_usable() -> None:
    rows = [_arrival(0.2), _arrival(0.9, "检索"), _arrival(1.4, "增强")]

    point = measure("m thinking=off", rows, None)

    assert point.outcome is Outcome.OK
    assert point.text_frames == 2
    assert point.first_text_seconds == pytest.approx(0.9)


def test_our_own_first_token_deadline_is_never_read_as_a_rejection() -> None:
    """**这一条是整个探针最容易被写坏的地方**。首字超时说的是「这个名字在这条预算下不可用」，
    读成「被拒」就会有人去换 `LLM_MODEL`，而该动的是 `llm_first_token_timeout_seconds`。"""
    failure = RunFailure(
        "FirstTokenTimeoutError", FailureKind.FIRST_TOKEN_TIMEOUT, from_deadline=True
    )

    point = measure("m thinking=on", [_arrival(0.1)], failure)

    assert point.outcome is Outcome.INCONCLUSIVE
    assert point.from_deadline is True
    assert "我方预算超时" in point.note


def test_the_constructor_refuses_to_park_a_deadline_in_the_rejected_column() -> None:
    """构造期闸门：不只是报告文案。有人改判定分支时会当场炸，而不是安静地写出一份错报告。"""
    with pytest.raises(ValueError, match="deadline 判死"):
        _row("m", Outcome.REJECTED, "note", from_deadline=True, first_text_seconds=1.0)


def test_a_bad_request_is_evidence_that_the_name_is_rejected() -> None:
    """404 `Model not exist` 折进 `BAD_REQUEST`（`classify._kind_from_status` 的 ≥400 分支），
    那是名单证据，必须落进「被拒」——否则换名的决定永远做不出来。"""
    failure = RunFailure(
        "NotFoundError", FailureKind.BAD_REQUEST, status=404, error_code="Model not exist"
    )

    point = measure("m thinking=off", [_arrival(0.1)], failure)

    assert point.outcome is Outcome.REJECTED
    assert "status=404" in point.note
    assert "code=Model not exist" in point.note


def test_a_403_quota_error_is_not_evidence_about_the_model_name() -> None:
    """今天这把 key 的真实形状（`rules/model-access.md` 2026-12-11：`qwen3.7-plus` 回 403
    `AllocationQuota`）。403 在 `classify` 里落 `AUTH`，说的是**额度与账号模式**，不是这个名字
    不行——混起来会让人去充值列表里找一个并不存在的模型名。"""
    failure = RunFailure("PermissionDeniedError", FailureKind.AUTH, status=403)

    assert measure("m thinking=off", [], failure).outcome is Outcome.INCONCLUSIVE


@pytest.mark.parametrize(
    "kind",
    [FailureKind.RATE_LIMITED, FailureKind.AUTH, FailureKind.UPSTREAM_ERROR, None],
)
def test_a_failure_outside_the_rejecting_kinds_is_neither_answer(kind: FailureKind | None) -> None:
    failure = RunFailure("Whatever", kind)

    assert measure("m thinking=off", [_arrival(0.1)], failure).outcome is Outcome.INCONCLUSIVE


def test_an_empty_stream_is_an_absence_of_evidence_not_a_rejection() -> None:
    point = measure("m thinking=off", [], None)

    assert point.outcome is Outcome.INCONCLUSIVE
    assert point.first_byte_seconds is None


def test_a_stream_that_never_carries_text_does_not_claim_the_model_works() -> None:
    """全是 usage-only 与静默块的流，`chunk_text` 全判空。说「跑通」是假读数——
    问答端点在这种情况下一个字都发不出去。"""
    rows = [_arrival(0.3, usage=True), _arrival(0.6)]

    point = measure("m thinking=on", rows, None)

    assert point.outcome is Outcome.INCONCLUSIVE
    assert point.usage_only_frames == 1
    assert point.silent_frames == 1
    assert "没有一个带正文" in point.note


def test_judging_a_point_usable_without_a_first_text_reading_is_refused() -> None:
    with pytest.raises(ValueError, match="第一个正文字"):
        _row("m", Outcome.OK, "note", first_text_seconds=None)


def test_first_text_cannot_precede_the_first_byte() -> None:
    """两列是分开量的（口径 2 的整个理由就在这）。反了说明有人在拿 raw 的数填 SDK 的列。"""
    with pytest.raises(ValueError, match="不可能早于"):
        _row("m", Outcome.OK, "note", first_byte_seconds=1.0, first_text_seconds=0.4)


# ---------------------------------------------------------------- 六格派生读数


def test_thinking_seconds_is_the_gap_between_first_byte_and_first_text() -> None:
    """这一格量的是「通道内看得见的那段静默」。合成形状里有静默块，所以减法给出 2.05s；
    真跑时 langchain 在思考期**不下发块**（`chat.py` 口径 7），于是它恒 0——思考期的实际长度
    要靠同名两档的首字对照读（`thinking_statement` 那个分支）。本例证的是减法本身，不是读数形状。"""
    stats = derive_stats([_arrival(0.1), _arrival(0.4), _arrival(2.15, "答")])

    assert stats.first_byte_seconds == pytest.approx(0.1)
    assert stats.first_text_seconds == pytest.approx(2.15)
    assert stats.thinking_seconds == pytest.approx(2.05)


def test_usage_only_and_silent_chunks_are_counted_apart() -> None:
    """合成一格的代价是「帧层要不要过滤 usage 末块」失去依据（计划前提 3）。"""
    stats = derive_stats(
        [_arrival(0.1, "a"), _arrival(0.2, usage=True), _arrival(0.3), _arrival(0.4)]
    )

    assert stats.frames == 4
    assert stats.text_frames == 1
    assert stats.usage_only_frames == 1
    assert stats.silent_frames == 2


def test_no_chunks_no_readings() -> None:
    stats = derive_stats([])

    assert stats.frames == 0
    assert stats.first_byte_seconds is None
    assert stats.max_gap_seconds is None


def test_the_max_gap_is_the_widest_distance_between_two_chunks() -> None:
    stats = derive_stats([_arrival(0.0, "a"), _arrival(0.5, "b"), _arrival(2.5, "c")])

    assert stats.max_gap_seconds == pytest.approx(2.0)


def test_a_lone_chunk_has_no_gap_to_report() -> None:
    """单块给 `None` 而不是 0——0 会被读成「没有卡顿」，那是个结论不是缺数据。"""
    assert derive_stats([_arrival(0.3, "a")]).max_gap_seconds is None


def test_arrival_times_cannot_run_backwards() -> None:
    with pytest.raises(ValueError, match="不能为负"):
        Arrival(at_seconds=-0.1, text="", has_usage=False)


# ---------------------------------------------------------------- VERDICT 的措辞


def test_availability_keeps_unproven_apart_from_rejected() -> None:
    rows = [
        _ok_row("a thinking=off"),
        _row("b thinking=off", Outcome.REJECTED, "400 bad_request"),
        _row("c thinking=off", Outcome.INCONCLUSIVE, "429 限流"),
    ]

    text = probe_module.availability_statement(rows)

    assert "跑通" in text
    assert "**被拒**" in text
    assert "不等于该名字不可用" in text


def test_availability_without_any_point_says_so() -> None:
    assert "未实测" in probe_module.availability_statement([])


def test_a_slow_first_text_is_reported_as_a_derivation() -> None:
    """口径 2：没跑 `--production-budget` 时这一句是**比出来的**，不许写成实测。"""
    text = probe_module.budget_statement([_ok_row(first_text_seconds=22.5)], _policy())

    assert "推导" in text
    assert f"first_token={_PRODUCTION_FIRST_TOKEN}s" in text
    assert "--production-budget" in text


def test_a_point_killed_by_the_production_budget_is_reported_as_a_direct_reading() -> None:
    rows = [
        _row(
            "target 生产预算 thinking=off",
            Outcome.INCONCLUSIVE,
            "超时",
            from_deadline=True,
            signal_name="FirstTokenTimeoutError",
            budget=Budget.PRODUCTION,
        )
    ]

    text = probe_module.budget_statement(rows, _policy())

    assert "直接读数" in text
    assert "不是慢" in text
    assert "FirstTokenTimeoutError" in text


def test_a_point_killed_under_the_wide_budget_is_never_called_a_production_reading() -> None:
    """口径 2 的落点。矩阵那发跑的是 `MEASURE_POLICY`（块间隔 60s），它死在这里说的是
    「这条流会卡到 60s」，**不是**「生产 15s 会判死」。把两者混成一句，就凭空造出一条
    从没发生过的生产读数，而它会被抄进 `rules/model-access.md`。"""
    rows = [
        _row(
            "target thinking=on",
            Outcome.INCONCLUSIVE,
            "块间隔超时",
            from_deadline=True,
            signal_name="StreamStalledError",
            budget=Budget.MEASURE,
        )
    ]

    text = probe_module.budget_statement(rows, _policy())

    assert "直接读数" not in text
    assert "生产预算下被判死" not in text
    assert "宽预算" in text
    assert "StreamStalledError" in text


def test_the_budget_question_stays_open_when_no_first_text_was_seen() -> None:
    rows = [_row("m thinking=off", Outcome.INCONCLUSIVE, "流为空")]

    assert "未实测" in probe_module.budget_statement(rows, _policy())


def test_a_fast_stream_clears_the_production_budget() -> None:
    text = probe_module.budget_statement([_ok_row()], _policy())

    assert f"都在生产 {_PRODUCTION_FIRST_TOKEN}s 预算内" in text


def test_thinking_statement_names_the_slowest_point() -> None:
    rows = [
        _ok_row("a thinking=on", thinking_seconds=0.4),
        _ok_row("b thinking=on", thinking_seconds=9.7),
    ]

    text = probe_module.thinking_statement(rows)

    assert "9.7s" in text
    assert "`b thinking=on`" in text


def test_a_zero_in_channel_gap_is_not_reported_as_zero_thinking() -> None:
    """2026-12-13 的读数形状：SDK 通道在思考期零个块下发，于是「首块」与「首个正文字」重合、
    `thinking_seconds` 恒 0.0。印成「最长思考期 0.0s」是把「本通道看不见」说成「模型没思考」，
    而同一发的 raw 通道里有 44 个 `reasoning_content` 帧——两种读法的决策相反。"""
    rows = [
        _ok_row("qwen3.8-flash thinking=off", first_text_seconds=0.803, thinking_seconds=0.0),
        _ok_row("qwen3.8-flash thinking=on", first_text_seconds=2.159, thinking_seconds=0.0),
    ]

    text = probe_module.thinking_statement(rows)

    assert "最长思考期" not in text
    assert "不等于模型没思考" in text
    assert "0.803s → 2.159s" in text
    assert "+1.356s 计入 first_token" in text


def test_thinking_contrast_is_refused_when_the_two_settings_were_not_both_run() -> None:
    """只跑一档就没有对照，那句要说「不可读」而不是拿单个首字数去当思考期。"""
    text = probe_module.thinking_statement(
        [_ok_row("m thinking=on", first_text_seconds=2.159, thinking_seconds=0.0)]
    )

    assert "不可读" in text


def test_thinking_is_unmeasured_when_no_point_reached_text() -> None:
    rows = [_row("m thinking=on", Outcome.INCONCLUSIVE, "全静默", thinking_seconds=None)]

    assert "未实测" in probe_module.thinking_statement(rows)


def test_a_usage_only_tail_is_reported_as_a_filter_requirement() -> None:
    assert "帧层要过滤" in probe_module.usage_statement([_ok_row(usage_only_frames=2)])


def test_a_missing_usage_block_is_attributed_to_stream_usage_not_to_the_model() -> None:
    """`chat.py` 口径 5：自定义 base_url 下 `stream_usage` 不会自动开。
    没量到 usage 块说的是这个开关没兑现，不是模型不回话。"""
    assert "stream_usage=True" in probe_module.usage_statement([_ok_row()])


def test_usage_statement_needs_a_usable_point_before_it_can_say_nothing() -> None:
    rows = [_row("m thinking=off", Outcome.INCONCLUSIVE, "429")]

    assert "未实测" in probe_module.usage_statement(rows)


def test_keepalive_is_only_answered_by_the_raw_round_trip() -> None:
    """langchain 不给我们注释行（见 `_widest_gap` 的 docstring），所以这一格必须由裸 HTTP 说话。"""
    text = probe_module.keepalive_statement([RawRun(label="raw m", status=200, comment_lines=3)])

    assert "上游真发 SSE keepalive" in text
    assert "注释行 3" in text


def test_zero_comment_lines_is_a_single_observation_not_an_upstream_promise() -> None:
    text = probe_module.keepalive_statement([RawRun(label="raw m", status=200)])

    assert "没看到" in text
    assert "单点观测" in text


def test_keepalive_is_unmeasured_without_the_raw_shot() -> None:
    assert "未实测" in probe_module.keepalive_statement([])


# ---------------------------------------------------------------- 换模型那一句


def test_switch_is_refused_when_the_target_never_answered() -> None:
    rows = [_row("target thinking=off", Outcome.REJECTED, "400 bad_request")]

    assert "不要切" in probe_module.switch_statement(rows, target="target", policy=_policy())


def test_a_control_group_that_answered_does_not_vouch_for_the_target() -> None:
    """目标名是前缀匹配的起点。对照组跑通、目标名只有 thinking=on 的读数，
    那不能写成「可以切」——生产默认档不开思考。"""
    rows = [_ok_row("other thinking=off"), _ok_row("target thinking=on")]

    text = probe_module.switch_statement(rows, target="target", policy=_policy())

    assert "未实测" in text
    assert "thinking=off" in text


def test_switching_also_requires_raising_the_budget_together() -> None:
    """`core/config.py` 的跨字段构造期闸：抬 first_token 必须连带抬 total_budget。
    VERDICT 里少半句，就有人只改一个值然后在启动期撞一条看不懂的报错。"""
    rows = [_ok_row("target thinking=off", first_text_seconds=40.0)]

    text = probe_module.switch_statement(rows, target="target", policy=_policy())

    assert "必须同时抬预算" in text
    assert "total_budget" in text


def test_a_usable_and_fast_target_is_cleared_but_scoped_to_one_observation() -> None:
    text = probe_module.switch_statement(
        [_ok_row("target thinking=off")], target="target", policy=_policy()
    )

    assert text.startswith("可以切")
    assert "非容量结论" in text


# ---------------------------------------------------------------- 裸 SSE 解析


def test_reasoning_and_content_frames_are_counted_apart() -> None:
    lines = [
        (0.0, ": keepalive"),
        (0.1, _data({"choices": [{"delta": {"reasoning_content": "先想"}}]})),
        (0.4, _data({"choices": [{"delta": {"content": "答案是"}}]})),
        (0.5, "data: [DONE]"),
    ]

    parsed = parse_sse_frames(lines, "raw m")

    assert parsed.data_frames == 2
    assert parsed.reasoning_frames == 1
    assert parsed.content_frames == 1
    assert parsed.comment_lines == 1


def test_malformed_and_non_data_lines_are_not_counted_as_frames() -> None:
    lines = [(0.0, "event: message"), (0.1, "data: {not json"), (0.2, ""), (0.3, "   ")]

    parsed = parse_sse_frames(lines)

    assert parsed.data_frames == 0
    assert parsed.comment_lines == 0
    # 计帧剔掉了它们，间隔没有：空白行到达同样是字节到了，剔掉就把保活节奏量成卡顿。
    assert parsed.max_gap_seconds == pytest.approx(0.1)


def test_the_gap_is_measured_over_every_line_including_comments() -> None:
    """keepalive 的意义就是「有东西顶住间隔窗口」，所以注释行也参与间隔。"""
    parsed = parse_sse_frames([(0.0, "data: {}"), (1.5, ": ping"), (1.6, "data: {}")])

    assert parsed.max_gap_seconds == pytest.approx(1.5)


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("data: [DONE]", None),
        ("data:   ", None),
        (": ping", None),
        ('data: ["array"]', None),
        ('data: {"model": "x"}', {"model": "x"}),
    ],
)
def test_payload_parsing_only_admits_object_frames(line: str, expected: object) -> None:
    assert sse_payload(line) == expected


# ---------------------------------------------------------------- 失败账的脱敏（口径 5）


def _status_error(cls: type[Exception], status: int, body: object) -> Exception:
    request = httpx.Request("POST", "https://dashscope.invalid/compatible-mode/v1/chat/completions")
    response = httpx.Response(status, request=request, content=b"{}")
    return cls("upstream said no", response=response, body=body)  # type: ignore[call-arg]


def test_the_error_code_is_kept_and_the_free_text_message_is_not() -> None:
    """报告要贴进工单和文档。错误码是机器词（判别链的唯一读数），message 是上游自由文本。"""
    leaked = "internal detail " + _FAKE_KEY
    exc = _status_error(
        openai.BadRequestError, 400, {"error": {"code": "Model not exist", "message": leaked}}
    )

    note = measure("m thinking=off", [_arrival(0.1)], classify_failure(exc)).note

    assert "code=Model not exist" in note
    assert _FAKE_KEY not in note
    assert leaked not in note


def test_an_absurdly_long_error_code_is_truncated() -> None:
    exc = _status_error(openai.BadRequestError, 400, {"error": {"code": "x" * 500}})

    assert len(classify_failure(exc).error_code) == 64


def test_a_stream_deadline_marks_the_point_as_ours_not_theirs() -> None:
    assert classify_failure(FirstTokenTimeoutError("slow")).from_deadline is True
    assert classify_failure(StreamStalledError("stalled")).from_deadline is True
    assert classify_failure(RuntimeError("boom")).from_deadline is False


def test_the_status_is_found_through_our_own_wraps() -> None:
    """`classify.py` 那句「追 `__cause__` 是唯一通路」在这里同样成立：SDK 的 `APIStatusError`
    藏在两层包装底下，不追就把一次 404 洗成「没有状态码」。"""
    inner = _status_error(openai.NotFoundError, 404, {"error": {"code": "Model not exist"}})
    middle = RuntimeError("wrapped")
    outer = ValueError("outer")
    middle.__cause__ = inner
    outer.__cause__ = middle

    assert classify_failure(outer).status == 404


def test_the_cause_walk_stops_at_the_same_depth_as_the_classifier() -> None:
    """层数上限复用 `classify.MAX_CAUSE_DEPTH`，不另给一个数——两处不同就能造出
    「分类器认得、探针说没状态码」的分歧。"""
    exc = _status_error(openai.NotFoundError, 404, {"error": {"code": "Model not exist"}})
    for _ in range(probe_module.MAX_CAUSE_DEPTH):
        wrapper = RuntimeError("wrap")
        wrapper.__cause__ = exc
        exc = wrapper

    assert classify_failure(exc).status is None


def test_a_body_without_an_error_block_leaves_the_code_empty() -> None:
    exc = _status_error(openai.BadRequestError, 400, "not-a-dict")

    assert classify_failure(exc).error_code == ""


# ---------------------------------------------------------------- 矩阵与真构造


def test_the_matrix_visits_every_model_in_every_thinking_mode() -> None:
    sampler = FakeSampler(_table_for(DEFAULT_MODELS, ((_arrival(0.1, "答"),), None)))

    rows = run_matrix(sampler, DEFAULT_MODELS, (False, True))

    assert len(rows) == len(DEFAULT_MODELS) * 2
    assert sampler.calls[0] == (DEFAULT_MODELS[0], False)


def test_one_broken_point_does_not_void_the_rest_of_the_matrix() -> None:
    """逐点独立。一发炸掉整轮，报告就变成「什么都没量到」而不是「这一格没量到」。"""
    bad = RunFailure("APIConnectionError", FailureKind.NETWORK)
    table: dict[tuple[str, bool], tuple[tuple[Arrival, ...], RunFailure | None]] = {
        ("a", False): ((_arrival(0.1, "答"),), None),
        ("a", True): ((), bad),
    }

    outcomes = [row.outcome for row in run_matrix(FakeSampler(table), ("a",), (False, True))]

    assert outcomes == [Outcome.OK, Outcome.INCONCLUSIVE]


def test_the_measurement_budget_is_deliberately_wider_than_production() -> None:
    """口径 2 的落点：拿生产预算去量思考期，思考一超 15s 就一个数字都拿不到。"""
    assert MEASURE_POLICY.first_token_seconds > _PRODUCTION_FIRST_TOKEN
    assert MEASURE_POLICY.total_budget_seconds > _policy().total_budget_seconds


def test_the_probe_never_reads_the_env_file(monkeypatch: pytest.MonkeyPatch) -> None:
    """第 1 条口径：结论必须能说清「对应哪把 key」，而 `.env` 里可能躺着另一把。"""
    captured: dict[str, object] = {}

    class _Capture:
        def __init__(self, **values: object) -> None:
            captured.update(values)

    # 打的是 `probe_chat_read` 不是入口模块：`Settings` 这个名字在**定义它的模块**里查，
    # 拆出读数层后 patch 入口模块会静默失效（用例照样绿，断的那件事已经没人保证了）
    monkeypatch.setattr(probe_read, "Settings", _Capture)

    build_context(llm_model="probe-only")

    assert captured["_env_file"] is None
    assert captured["llm_model"] == "probe-only"


def test_the_defaults_stay_bootable_without_credentials() -> None:
    """探针在没凭据时也必须能构造出配置——否则「先跑一次看它怎么说」会炸在 argparse 之前。"""
    settings = build_context()

    assert settings.llm_model
    assert settings.dashscope_base_url.startswith("http")


def test_a_missing_key_is_reported_before_any_request() -> None:
    with pytest.raises(RuntimeError, match="DASHSCOPE_API_KEY"):
        probe_module.make_sampler(build_context(dashscope_api_key="   "))


def test_raw_control_also_needs_the_key_before_opening_a_socket() -> None:
    with pytest.raises(RuntimeError, match="DASHSCOPE_API_KEY"):
        raw_control(build_context(dashscope_api_key=""), "m", thinking=False)


def test_the_chain_is_pinned_to_one_model_even_with_a_configured_fallback() -> None:
    """口径 4 的落点。运维填上 `llm_fallback_model` 后，「实际跑通的是哪个模型」就有了两个真值
    来源，而报告的换模型那一句是按「链只有目标名自己」写的——探针必须自己把它掐成空串。"""
    profile = probe_module._profile_of(
        build_context(dashscope_api_key=_FAKE_KEY, llm_fallback_model="qwen-turbo"),
        "target",
        True,
    )

    assert profile.llm_model == "target"
    assert profile.enable_thinking is True
    assert not profile.has_fallback


def test_the_stream_call_carries_no_retry_and_a_single_model_chain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """混进重试，延迟读数就成了「几次尝试的总和」，而报告不会说这件事。
    思考期那一格完全依赖「一次尝试」这个前提，所以两个形状都要钉住。"""
    seen: dict[str, object] = {}

    def _fake_stream(*_args: object, **kwargs: object) -> list[object]:
        seen.update(kwargs)
        return []

    monkeypatch.setattr(probe_module, "stream_chat", _fake_stream)

    list(probe_module._stream(object(), "target", (), _policy()))

    assert seen["retry"].max_attempts == 1
    assert not seen["chain"].has_fallback
    assert seen["chain"].models == ("target",)
    assert seen["policy"] == _policy()


# ---------------------------------------------------------------- 退码与旗标


def test_main_exits_two_when_the_key_is_absent(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)

    assert probe_module.main([]) == 2

    assert "探针不读 .env" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [["--thinking", "maybe"], ["--models", ", ,"]])
def test_a_bad_flag_fails_before_touching_credentials(
    argv: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """手打错一个字母就报「没配 key」，是把人支到错的那一侧。旗标先解，再看凭据。"""

    def _explode(_settings: Settings, **_kw: object) -> probe_module.Sampler:
        raise AssertionError("旗标无效时不该造出取样函数")

    monkeypatch.setattr(probe_module, "make_sampler", _explode)

    assert probe_module.main(argv) == 2

    assert "旗标无效" in capsys.readouterr().err


def test_main_reaches_zero_when_the_target_answered_with_text(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    good = ((_arrival(0.1, "检索增强"), _arrival(0.4, "生成"), _arrival(0.9, usage=True)), None)
    monkeypatch.setattr(
        probe_module, "make_sampler", lambda _s, **_k: FakeSampler(_table_for(DEFAULT_MODELS, good))
    )

    assert probe_module.main([]) == 0

    report = capsys.readouterr().out
    assert "## VERDICT" in report
    assert "换模型" in report
    assert _FAKE_KEY not in report


def test_main_exits_one_when_no_point_reached_text(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """退 1 是「跑完了但没量出来」，与退 2 的「没凭据」是两件事（同 `probe_embeddings` 口径）。"""
    bad = RunFailure("APIConnectionError", FailureKind.NETWORK)
    monkeypatch.setattr(
        probe_module,
        "make_sampler",
        lambda _s, **_k: FakeSampler(_table_for(DEFAULT_MODELS, ((_arrival(0.1),), bad))),
    )

    assert probe_module.main([]) == 1

    assert "未实测" in capsys.readouterr().out


def test_the_model_and_thinking_flags_reach_the_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    """旗标不是装饰：只看「程序跑完了」验不出这件事——被忽略时结论照样打印，只是量的是默认序列。"""
    sampler = FakeSampler({("only-one", False): ((_arrival(0.1, "答"),), None)})
    monkeypatch.setattr(probe_module, "make_sampler", lambda _s, **_k: sampler)

    assert probe_module.main(["--models", "only-one", "--thinking", "off"]) == 0

    assert sampler.calls == [("only-one", False)]


def test_thinking_on_selects_only_the_thinking_arm(monkeypatch: pytest.MonkeyPatch) -> None:
    """`--thinking on` 是量思考期的那一半。漏掉它，报告里的「思考吃掉多少秒」就没了读数。"""
    sampler = FakeSampler({("m", True): ((_arrival(0.1, "a"), _arrival(1.4, "答")), None)})
    monkeypatch.setattr(probe_module, "make_sampler", lambda _s, **_k: sampler)

    assert probe_module.main(["--models", "m", "--thinking", "on"]) == 0

    assert sampler.calls == [("m", True)]


def test_the_default_runs_both_arms_with_off_first(monkeypatch: pytest.MonkeyPatch) -> None:
    """两档都要跑，且不开思考的那发是基线——**同名两档的首字对照**才是思考期。
    只跑一档就没有基线（通道内那个差值恒 0，见 `test_thinking_seconds_is_the_gap…`）。"""
    sampler = FakeSampler(_table_for(("m",), ((_arrival(0.1, "答"),), None)))
    monkeypatch.setattr(probe_module, "make_sampler", lambda _s, **_k: sampler)

    assert probe_module.main(["--models", "m"]) == 0

    assert sampler.calls == [("m", False), ("m", True)]


def test_the_production_budget_flag_adds_a_second_shot_with_the_tight_policy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """这一发的全部意义是直接读「生产会不会判死」——宽预算那张矩阵给不出这个数。"""
    seen: list[TimeoutPolicy] = []
    good = ((_arrival(0.1, "答"),), None)

    def factory(_settings: Settings, **kwargs: object) -> probe_module.Sampler:
        passed = kwargs.get("policy")
        assert passed is None or isinstance(passed, TimeoutPolicy)
        # 矩阵那一发不显式传 `policy`，靠 `make_sampler` 的默认值 = `MEASURE_POLICY`；
        # 把它归一成同一个读法，断的才是「宽预算 / 紧预算各一发」而不是「传没传参数」。
        seen.append(passed if passed is not None else MEASURE_POLICY)
        return FakeSampler({("t", False): good})

    monkeypatch.setattr(probe_module, "make_sampler", factory)

    probe_module.main(["--models", "t", "--thinking", "off", "--production-budget"])

    assert seen[0] is MEASURE_POLICY
    assert seen[1].first_token_seconds < MEASURE_POLICY.first_token_seconds


def test_the_raw_flag_is_what_buys_the_keepalive_answer(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    good = ((_arrival(0.1, "答"),), None)
    monkeypatch.setattr(
        probe_module, "make_sampler", lambda _s, **_k: FakeSampler(_table_for(("t",), good))
    )
    monkeypatch.setattr(
        probe_module,
        "raw_control",
        lambda _s, _m, *, thinking: RawRun(
            label=f"raw thinking={'on' if thinking else 'off'}",
            status=200,
            comment_lines=2,
            reasoning_frames=1 if thinking else 0,
        ),
    )

    assert probe_module.main(["--models", "t", "--with-raw"]) == 0

    out = capsys.readouterr().out
    assert "上游真发 SSE keepalive" in out
    assert "reasoning 1" in out


def test_the_default_run_does_not_touch_the_raw_path(monkeypatch: pytest.MonkeyPatch) -> None:
    """不带 `--with-raw` 就不该开第二套客户端——那是「不引入第二条 vendor 客户端」那条规矩的边缘。"""

    def _never(*_args: object, **_kwargs: object) -> RawRun:
        raise AssertionError("不带 --with-raw 时不该开第二套客户端")

    good = ((_arrival(0.1, "答"),), None)
    monkeypatch.setattr(
        probe_module, "make_sampler", lambda _s, **_k: FakeSampler(_table_for(DEFAULT_MODELS, good))
    )
    monkeypatch.setattr(probe_module, "raw_control", _never)

    assert probe_module.main([]) == 0


def test_the_report_keeps_the_two_channels_apart() -> None:
    """生产链与裸 HTTP 分节署名。混在一节，就有人拿「SDK 侧没看到思考」证明「上游没发思考」
    ——那是 `chat.py` 口径 7 明确挡住的误读。"""
    good = ((_arrival(0.1, "答"), _arrival(0.5, "案")), None)
    rows = run_matrix(FakeSampler(_table_for(DEFAULT_MODELS, good)), DEFAULT_MODELS, (False, True))
    raws = [RawRun(label="raw qwen3.8-flash thinking=on", status=200, reasoning_frames=4)]

    report = render_report(rows, raws, build_context(), _policy(), DEFAULT_MODELS[0])

    assert "## 明细" in report
    assert "thinking=on" in report
    assert "raw qwen3.8-flash thinking=on" in report


# ---------------------------------------------------------------- 对照那一发的注入缝


def test_raw_control_transports_a_stub_and_reads_the_frames() -> None:
    """`transport=` 是这一段的唯一注入缝：不缝的话，报告里那几行 keepalive 永远没有离线覆盖。"""
    body = "\n".join(
        [
            ": ping",
            _data({"choices": [{"delta": {"reasoning_content": "想"}}]}),
            _data({"choices": [{"delta": {"content": "答"}}]}),
            "data: [DONE]",
        ]
    ).encode("utf-8")

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    run = raw_control(
        _settings(),
        "target",
        thinking=True,
        transport=httpx.MockTransport(handler),
        clock=_counting_clock(),
    )

    assert run.status == 200
    assert run.reasoning_frames == 1
    assert run.content_frames == 1
    assert run.comment_lines == 1


def test_raw_control_keeps_the_failure_status_and_drops_the_body() -> None:
    """403 的形状要留住（额度那问全靠它），正文一个字都不进报告。"""

    def handler(_request: httpx.Request) -> httpx.Response:
        payload = {"error": {"code": "AllocationQuota", "message": "add funds " + _FAKE_KEY}}
        return httpx.Response(403, content=json.dumps(payload).encode("utf-8"))

    run = raw_control(_settings(), "target", thinking=False, transport=httpx.MockTransport(handler))

    assert run.status == 403
    assert run.error_code == "AllocationQuota"
    # 整对象：`error_code` 是上游自由文本最可能寄居的那一格，逐字段断言会漏掉它
    assert _FAKE_KEY not in str(run)
    assert run.data_frames == 0


@pytest.mark.parametrize("body", [b"<html>502 from the proxy</html>", b'[{"code": "Odd"}]', b""])
def test_a_failure_body_that_is_not_the_expected_shape_yields_no_code(body: bytes) -> None:
    """错误码只从 `{"error": {"code": ...}}` 那一格取。中间层（网关、代理）回的是 HTML 或数组时，
    把整段回显折进 `error_code` 会让报告里出现一段没人能核对的自由文本，还可能带上游正文。"""

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, content=body)

    run = raw_control(_settings(), "target", thinking=False, transport=httpx.MockTransport(handler))

    assert run.status == 502
    assert run.error_code == ""
    assert run.failure == "HTTP 502"


def test_raw_control_reports_a_transport_break_as_a_failure_not_a_zero() -> None:
    """连接坏了与「上游回了 0 帧」是两件事：后者会被读成「这个模型不回话」。"""

    def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    run = raw_control(_settings(), "target", thinking=False, transport=httpx.MockTransport(handler))

    assert run.status is None
    assert "ConnectError" in run.failure


# -------------------------------- 真链路的包装与状态码（2026-12-13 review 补）


def _wrapped(inner: Exception, kind: FailureKind) -> ModelCallError:
    """按 `run_call` 的做法把流信号包一层（`llm/call.py:257` 那句 `raise ... from exc`）。

    `__cause__` 由 raise 现场连上，不手赋：手赋测的是「我给某个字段赋了值」，
    而生产链上是 raise 语句连的链。
    """
    try:
        try:
            raise inner
        except Exception as exc:
            raise ModelCallError(
                f"模型 target 调用失败（{kind.value}）",
                model="target",
                attempt=1,
                kind=kind,
                action=None,
            ) from exc
    except ModelCallError as wrapped:
        return wrapped


def test_a_deadline_wrapped_by_run_call_still_reads_as_ours() -> None:
    """生产链上 `open_stream` 的判死**不会原样到达**：它在 `run_call` 的保护区里，被包成
    `ModelCallError`。只在最外层 `isinstance` 的话旗标恒 False，而「首字超时」正是这个探针
    要量那一问——丢旗标的后果是把一次真实判死读成「所有点都在预算内」。"""
    failure = classify_failure(
        _wrapped(FirstTokenTimeoutError("首字超过 15.0 秒没到"), FailureKind.FIRST_TOKEN_TIMEOUT)
    )

    assert failure.from_deadline is True
    assert failure.signal_name == "FirstTokenTimeoutError"
    assert failure.type_name == "ModelCallError"
    assert failure.kind is FailureKind.FIRST_TOKEN_TIMEOUT


def test_the_point_keeps_both_the_outer_type_and_the_inner_signal() -> None:
    """两列都得落到 `Measurement` 上：只有外壳就看不出「炸在哪一层」，只有信号就看不出它是不是
    在重试保护区内被包住的。`budget` 那一列同批带上——没有它，这一行会被报告当成生产读数。"""
    failure = classify_failure(
        _wrapped(FirstTokenTimeoutError("首字超过 15.0 秒没到"), FailureKind.FIRST_TOKEN_TIMEOUT)
    )

    point = measure("m thinking=on", [_arrival(0.2)], failure, budget=Budget.PRODUCTION)

    assert (point.type_name, point.signal_name) == ("ModelCallError", "FirstTokenTimeoutError")
    assert point.budget is Budget.PRODUCTION


def test_symptoms_fall_back_to_the_outer_type_when_no_signal_is_recorded() -> None:
    """症状短语允许只带外壳名（比如 `httpx.ReadTimeout` 没被流信号包过）。写成恒取
    `signal_name` 会让那种行报出一个空症状，读的人会以为「没信号=没判死」。"""
    row = Measurement(
        "tight",
        Outcome.INCONCLUSIVE,
        "note",
        from_deadline=True,
        type_name="ReadTimeout",
        budget=Budget.PRODUCTION,
    )

    assert "`ReadTimeout`" in probe_module.budget_statement([row], _policy())


def test_a_stalled_stream_after_handoff_is_still_our_deadline() -> None:
    """交接后那一族走 `chat.py:419` 的裸重抛（没被包），两种形状都得同一个旗标——
    否则报告对同一件事给两种答案。"""
    failure = classify_failure(
        _wrapped(StreamStalledError("块间隔超过 60.0 秒"), FailureKind.STREAM_STALLED)
    )

    assert failure.from_deadline is True
    assert failure.signal_name == "StreamStalledError"


def test_an_empty_stream_is_upstreams_doing_not_our_clock() -> None:
    """`StreamEmptyError` 是流信号，但说的是「上游一个字没发就关流」，不是我们的钟到点。
    责任侧写反会让人去抬预算，而预算对一个空流什么都改不了。"""
    failure = classify_failure(
        _wrapped(
            StreamEmptyError("上游一条内容都没发就关流了"),
            FailureKind.UPSTREAM_ERROR,
        )
    )

    point = measure("m thinking=off", [_arrival(0.2)], failure)

    assert failure.from_deadline is False
    assert point.outcome is Outcome.INCONCLUSIVE
    assert "我方预算超时" not in point.note
    assert "StreamEmptyError" in point.note


def test_the_error_code_is_read_through_the_wrapper() -> None:
    """判别链（401/404/403/400）几乎全靠那个机器码，而 SDK 通道上它住在 `__cause__` 那一层。
    `status` 追链、错误码不追，等于只给半条判别链：404 `Model not exist` 与 400 `url error`
    就只剩状态码可分。"""
    inner = _status_error(openai.NotFoundError, 404, {"error": {"code": "Model not exist"}})

    failure = classify_failure(_wrapped(inner, FailureKind.BAD_REQUEST))

    assert failure.status == 404
    assert failure.error_code == "Model not exist"
    assert "code=Model not exist" in measure("m thinking=off", [_arrival(0.1)], failure).note


def test_an_httpx_status_error_keeps_its_code_on_the_response() -> None:
    """`httpx.HTTPStatusError` 没有 `.status_code`，那个数挂在 `.response` 上，而
    `llm/classify.py:242` 明确认这一类（探针的分类也不许另起判据）。只读前者的话，
    这条链上第二种状态码来源整个没读数，报告会说 `status=None`。"""
    request = httpx.Request("POST", "https://dashscope.invalid/chat/completions")
    error = httpx.HTTPStatusError(
        "Not Found", request=request, response=httpx.Response(404, request=request)
    )

    failure = classify_failure(error)

    assert failure.status == 404
    assert failure.kind is FailureKind.BAD_REQUEST


def test_switch_statement_refuses_to_turn_an_unmeasured_point_into_a_verdict() -> None:
    """一次 429、一次我方超时都不是「这个名字不行」。把未测出写成「不要切」，
    口径 3 的两列就在 VERDICT 里并回了同一列。"""
    rows = [_row("target thinking=off", Outcome.INCONCLUSIVE, "429 rate_limited")]

    text = probe_module.switch_statement(rows, target="target", policy=_policy())

    assert "不要切" not in text
    assert "未测出" in text


def test_switch_statement_does_not_borrow_the_tight_shot_for_the_off_arm() -> None:
    """`--thinking on` 加 `--production-budget` 时矩阵里没有 off 行，唯一带 `thinking=off`
    尾巴的是那条**紧预算**行。拿它当「off 档跑不跑得通」，就是把一次预算判死当成换名裁决。"""
    rows = [
        _ok_row("target thinking=on"),
        _row(
            "target 生产预算 thinking=off",
            Outcome.INCONCLUSIVE,
            "超时",
            from_deadline=True,
            signal_name="FirstTokenTimeoutError",
            budget=Budget.PRODUCTION,
        ),
    ]

    text = probe_module.switch_statement(rows, target="target", policy=_policy())

    assert "未实测" in text


def test_raw_control_keeps_a_redirect_as_a_status_instead_of_claiming_200() -> None:
    """`httpx.Client` 默认不跟重定向。硬写 200 会把「base_url 少写 /v1」读成
    「200 而这个模型不回话」——正是 `raw_control` docstring 说要防的那类误读，
    而且它把状态码证据本身伪造了。"""

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(301, headers={"location": "https://dashscope.invalid/v1"})

    run = raw_control(_settings(), "target", thinking=False, transport=httpx.MockTransport(handler))

    assert run.status == 301
    assert run.failure
    assert run.data_frames == 0


def test_raw_control_keeps_the_frames_that_arrived_before_the_break() -> None:
    """发了注释帧之后卡死：把已到达的行扔掉，报告就把「证据被丢弃」读成「证据为零」。"""

    class Breaking(httpx.SyncByteStream):
        def __iter__(self) -> object:
            yield b": ping\n\n"
            yield b'data: {"choices": [{"delta": {"content": "a"}}]}\n\n'
            raise httpx.ReadTimeout("stalled")

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=Breaking())

    run = raw_control(
        _settings(),
        "target",
        thinking=False,
        transport=httpx.MockTransport(handler),
        clock=_counting_clock(),
    )

    assert "ReadTimeout" in run.failure
    assert run.comment_lines == 1
    assert run.content_frames == 1


def test_keepalive_statement_does_not_read_a_failed_shot_as_zero_comments() -> None:
    """非 2xx 或断流的那一发没有读帧，它对「上游发不发 keepalive」不构成证据。
    拿它凑成「注释行 0 ⇒ 没看到」，与真相相反。"""
    text = probe_module.keepalive_statement([RawRun(label="raw", status=301, failure="HTTP 301")])

    assert "上游真发" not in text
    assert "不构成证据" in text


def test_keepalive_statement_prints_the_raw_error_code() -> None:
    """裸通道正是拿 `AllocationQuota` 这类码与 SDK 通道互相印证的地方：采集了不打印=死字段。"""
    row = RawRun(label="raw", status=403, error_code="AllocationQuota")

    assert "AllocationQuota" in probe_module.keepalive_statement([row])


def test_invalid_settings_are_a_plain_sentence_and_exit_two(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`config.py` 那道跨字段构造期闸（抬 first_token 必须连带抬 total_budget）是**运维配错**，
    形状得说得出来。裸 traceback 既不给退 2（与 `main` 的退码口径冲突），也不说该动哪个变量。"""
    monkeypatch.setenv("LLM_FIRST_TOKEN_TIMEOUT_SECONDS", "60")
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)

    assert probe_module.main([]) == 2

    assert "配置无效" in capsys.readouterr().err


def _counting_clock() -> Callable[[], float]:
    """一个每次前进 0.5s 的单调钟。真探针用 `time.monotonic`；换成它能钉住「间隔按到达顺序算」，
    而不是让那条断言靠真实墙钟的运气。"""
    state = {"tick": -1}

    def step() -> float:
        state["tick"] += 1
        return 0.5 * state["tick"]

    return step


def _data(payload: object) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}"
