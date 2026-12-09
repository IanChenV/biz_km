"""异常 -> FailureKind 的唯一分类处，以及它与熔断失败族的对接。

本轮是 `llm/` 第一次有生产消费者，所以两个方向都要钉：
上游异常必须被分对（分错就该重试的变成 fail-fast，该 fail-fast 的反复捶上游），
以及分完的类族必须真的能被 `breaker` 收下（对不上就是「熔断器永远空桶」的静默失效）。
"""

from __future__ import annotations

import types

import httpx
import openai
import pytest

from kb.llm.breaker import FAILURE_GROUPS, CircuitBreaker
from kb.llm.classify import classify_exception, failure_group, is_breaker_relevant
from kb.llm.policy import FailureKind

_EMBEDDING_URL = "https://dashscope.invalid/compatible-mode/v1/embeddings"


def _response(status_code: int, body: object = None) -> httpx.Response:
    return httpx.Response(
        status_code,
        request=httpx.Request("POST", _EMBEDDING_URL),
        json={"error": {"message": "server said"}} if body is None else body,
    )


def _status_error(cls: type[openai.APIStatusError], status_code: int) -> openai.APIStatusError:
    return cls("upstream said something", response=_response(status_code), body=None)


def _rate_limited() -> openai.RateLimitError:
    return _status_error(openai.RateLimitError, 429)


def _with_cause(outer: BaseException, cause: BaseException | None) -> BaseException:
    outer.__cause__ = cause
    return outer


# --- 从异常类型判定，不看文案 -------------------------------------------------


def test_openai_timeout_is_connect_timeout_not_generic_network() -> None:
    # APITimeoutError 是 APIConnectionError 的子类：判反了 kinds 会退化，
    # 而两族都在 transport 里，只有 kind 断言抓得住
    kind = classify_exception(openai.APITimeoutError(httpx.Request("POST", _EMBEDDING_URL)))

    assert kind is FailureKind.CONNECT_TIMEOUT


def test_openai_connection_error_is_network() -> None:
    error = openai.APIConnectionError(request=httpx.Request("POST", _EMBEDDING_URL))

    assert classify_exception(error) is FailureKind.NETWORK


@pytest.mark.parametrize(
    ("status_code", "expected"),
    [
        (400, FailureKind.BAD_REQUEST),
        (401, FailureKind.AUTH),
        (403, FailureKind.AUTH),
        (404, FailureKind.BAD_REQUEST),
        (409, FailureKind.BAD_REQUEST),
        (422, FailureKind.BAD_REQUEST),
        (429, FailureKind.RATE_LIMITED),
        (500, FailureKind.UPSTREAM_ERROR),
        (502, FailureKind.UPSTREAM_ERROR),
        (503, FailureKind.UPSTREAM_ERROR),
        (599, FailureKind.UPSTREAM_ERROR),
    ],
)
def test_status_code_decides_the_kind(status_code: int, expected: FailureKind) -> None:
    assert classify_exception(_status_error(openai.APIStatusError, status_code)) is expected


def test_provider_subclasses_follow_their_status_code() -> None:
    # 子类名不逐个列举判定，靠 status_code 分支；这两条是那个决定的探测器
    assert (
        classify_exception(openai.InternalServerError("boom", response=_response(500), body=None))
        is FailureKind.UPSTREAM_ERROR
    )
    assert (
        classify_exception(
            openai.AuthenticationError("bad key", response=_response(401), body=None)
        )
        is FailureKind.AUTH
    )


def test_message_text_never_changes_the_decision() -> None:
    # 供应商改文案（或我们的日志里出现这些词）不该把一次 400 变成可重试
    error = _status_error(openai.BadRequestError, 400)
    error.message = "Request rate limited due to content filter, try again later"
    error.response = _response(400, {"error": {"message": "timeout, rate limited"}})

    assert classify_exception(error) is FailureKind.BAD_REQUEST


def test_content_filter_finish_reason_is_its_own_kind() -> None:
    assert classify_exception(openai.ContentFilterFinishReasonError()) is (
        FailureKind.CONTENT_FILTERED
    )


def test_unclassified_openai_error_is_unknown() -> None:
    # APIResponseValidationError 既不是 status 也不是 connection 分支
    assert classify_exception(openai.APIResponseValidationError(_response(200), None)) is (
        FailureKind.UNKNOWN
    )


def test_bare_exception_is_unknown() -> None:
    assert classify_exception(ValueError("bad dim")) is FailureKind.UNKNOWN


# --- httpx 直连（不带 openai 包装的那条路径） ----------------------------------


def test_httpx_timeout_is_connect_timeout() -> None:
    assert classify_exception(httpx.ReadTimeout("read timed out")) is FailureKind.CONNECT_TIMEOUT


def test_httpx_connect_error_is_network() -> None:
    assert classify_exception(httpx.ConnectError("no route")) is FailureKind.NETWORK


def test_httpx_raised_for_status_is_classified_by_status_code() -> None:
    # 不先认这一条，一次 429 会落到通用 HTTPError 分支变成 NETWORK，
    # 于是限流被记进 transport 桶，与 breaker.py 的立论直接冲突
    response = _response(429)
    raised = httpx.HTTPStatusError("too many", request=response.request, response=response)

    assert classify_exception(raised) is FailureKind.RATE_LIMITED


def test_truncated_output_is_unknown_because_retrying_will_not_raise_the_cap() -> None:
    # 截断是调用方给的 max 太小，不是上游故障；判成可重试只会静默烧钱
    truncated = openai.LengthFinishReasonError(completion=types.SimpleNamespace(usage=None))

    assert classify_exception(truncated) is FailureKind.UNKNOWN


def test_redirect_status_codes_are_not_bluffing_us_about_a_kind() -> None:
    assert classify_exception(_status_error(openai.APIStatusError, 302)) is FailureKind.UNKNOWN


# --- 异常链：包装层不能把故障洗成 UNKNOWN -------------------------------------


def test_cause_chain_is_walked_when_the_outer_error_is_opaque() -> None:
    # langchain 会把 provider 异常重新 raise 成自己的类型；不追链的话
    # 一次真故障进不了熔断桶，熔断器永远是空桶
    error = _with_cause(RuntimeError("embedding failed"), _rate_limited())

    assert classify_exception(error) is FailureKind.RATE_LIMITED


def test_outer_classification_wins_over_the_cause() -> None:
    error = _with_cause(_status_error(openai.BadRequestError, 400), _rate_limited())

    assert classify_exception(error) is FailureKind.BAD_REQUEST


def test_implicit_context_is_not_walked() -> None:
    # __context__ 是「处理异常时又抛了」，不是「我由它而来」；追它会把无关故障算进来
    outer = RuntimeError("embedding failed")
    try:
        raise _rate_limited()
    except openai.RateLimitError as inner:
        outer.__context__ = inner

    assert outer.__cause__ is None
    assert classify_exception(outer) is FailureKind.UNKNOWN


def test_cause_walk_terminates_on_a_cycle() -> None:
    first, second = RuntimeError("a"), RuntimeError("b")
    first.__cause__ = second
    second.__cause__ = first

    assert classify_exception(first) is FailureKind.UNKNOWN


# --- 与熔断族的对接 -----------------------------------------------------------


def test_breaker_relevant_partition_is_literal() -> None:
    # 字面量集合而不是差集：新增 FailureKind 成员必须在这里做一次显式决定
    relevant = {
        FailureKind.CONNECT_TIMEOUT,
        FailureKind.FIRST_TOKEN_TIMEOUT,
        FailureKind.STREAM_STALLED,
        FailureKind.RATE_LIMITED,
        FailureKind.UPSTREAM_ERROR,
        FailureKind.NETWORK,
    }
    terminal = {
        FailureKind.BAD_REQUEST,
        FailureKind.AUTH,
        FailureKind.CONTENT_FILTERED,
        FailureKind.CONTEXT_TOO_LONG,
        FailureKind.UNKNOWN,
    }
    every = set(FailureKind)

    assert relevant | terminal == every
    assert not (relevant & terminal)
    assert {kind for kind in FailureKind if is_breaker_relevant(kind)} == relevant


def test_every_relevant_kind_names_one_of_the_three_groups() -> None:
    assert {failure_group(kind) for kind in FailureKind if is_breaker_relevant(kind)} == (
        FAILURE_GROUPS
    )


def test_rate_limit_does_not_share_a_bucket_with_server_errors() -> None:
    # breaker.py 的立论：限流与故障共享计数会在限流时错误判死模型
    assert failure_group(FailureKind.RATE_LIMITED) != failure_group(FailureKind.UPSTREAM_ERROR)


def test_transport_kinds_share_the_transport_bucket() -> None:
    assert {
        failure_group(kind)
        for kind in (
            FailureKind.CONNECT_TIMEOUT,
            FailureKind.FIRST_TOKEN_TIMEOUT,
            FailureKind.STREAM_STALLED,
            FailureKind.NETWORK,
        )
    } == {"transport"}


def test_the_breaker_actually_accepts_every_group_we_report() -> None:
    # 只比字符串集合挡不住 breaker 改名后我们这边还在返回旧名——直接真调一次
    breaker = CircuitBreaker()
    for kind in FailureKind:
        if not is_breaker_relevant(kind):
            continue
        group = failure_group(kind)
        breaker.record_failure("qwen3.7-plus", group)
        breaker.record_success("qwen3.7-plus", group)


@pytest.mark.parametrize(
    "kind",
    [
        FailureKind.BAD_REQUEST,
        FailureKind.AUTH,
        FailureKind.CONTENT_FILTERED,
        FailureKind.CONTEXT_TOO_LONG,
        FailureKind.UNKNOWN,
    ],
)
def test_terminal_kinds_refuse_to_name_a_group(kind: FailureKind) -> None:
    # 配错与脏数据不进熔断：一次运维失误不该把模型判死，所以这里必须是抛错而不是返回某个族
    with pytest.raises(ValueError, match="不进熔断"):
        failure_group(kind)
