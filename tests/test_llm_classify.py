"""异常 -> FailureKind 的唯一分类处，以及它与熔断失败族的对接。

本轮是 `llm/` 第一次有生产消费者，所以两个方向都要钉：
上游异常必须被分对（分错就该重试的变成 fail-fast，该 fail-fast 的反复捶上游），
以及分完的类族必须真的能被 `breaker` 收下（对不上就是「熔断器永远空桶」的静默失效）。

末尾两节是重排客户端接进来之后补的。dashscope 原生层比 openai 多一层的形状是本轮的靶子：
业务失败走 `error_from_business_code`，它把 `status_code` **硬塞成 200**，所以「先按类、
再按状态」不是风格而是唯一能认出限流与凭据故障的顺序。自有信号排在最前，因为
langchain 会把我们从 `next()` 里抛出的东西再包一层。

**认的是基类不是子类**（P8 第二轮）：携带 kind 的那一族有两个生产者——流式（`streaming.py`）
与工具尝试段（`tool_attempt.py`）。这里的分支若写成 `StreamFailureError`，工具那一支会被洗成
`UNKNOWN`：既不进熔断桶又立刻判死，而红话一句都没有（`is_breaker_relevant(UNKNOWN)` 为假）。
"""

from __future__ import annotations

import types

import httpx
import openai
import pytest
from dashscope import errors as dashscope_errors

from kb.llm.breaker import FAILURE_GROUP_SERVER, FAILURE_GROUPS, CircuitBreaker
from kb.llm.classify import classify_exception, failure_group, is_breaker_relevant, retry_after_ms
from kb.llm.policy import (
    FailureKind,
    FirstTokenTimeoutError,
    RetryPolicy,
    StreamEmptyError,
    StreamStalledError,
    ToolTimeoutError,
    backoff_delay_ms,
)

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


def test_the_vendor_wrapper_needs_no_httpx_branch() -> None:
    # openai/_base_client.py:1223 是 `raise APIConnectionError(request=request) from err`。
    # 供应商的传输故障靠 SDK 那一层翻成 openai 类型进来，不靠下面的 httpx 分支——
    # 那条分支只服务我们自己直连 httpx 的路径（SDK 建在 httpx2 上，类族完全不同）
    wrapper = openai.APIConnectionError(request=httpx.Request("POST", _EMBEDDING_URL))
    wrapper.__cause__ = httpx.ConnectError("all attempts failed")

    assert classify_exception(wrapper) is FailureKind.NETWORK
    # 包装层没有 response，被包装的那层也没有：连接类失败拿不到服务端提示，不是漏读
    assert retry_after_ms(wrapper) is None


def test_a_foreign_error_that_merely_looks_like_a_status_error_is_unknown() -> None:
    # 判定按 isinstance，不按「有没有 .response.status_code」鸭子类型。这里刻意不 import
    # httpx2（openai 的传递依赖，会随对方漂移）：一个形状相同的外来类就足够钉住这条边界
    class ForeignStatusError(Exception):
        response = types.SimpleNamespace(status_code=429)

    assert classify_exception(ForeignStatusError()) is FailureKind.UNKNOWN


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


# --- Retry-After 提示：backoff_delay_ms 那个参数至今没有生产者 ------------------


def _status_error_with_headers(status_code: int, headers: dict[str, str]) -> openai.APIStatusError:
    response = httpx.Response(
        status_code,
        request=httpx.Request("POST", _EMBEDDING_URL),
        headers=headers,
        json={"error": {"message": "slow down"}},
    )
    return openai.APIStatusError("slow down", response=response, body=None)


def test_retry_after_seconds_become_milliseconds() -> None:
    # policy.backoff_delay_ms 早就吃 retry_after_ms，但全仓没有任何一处产出它——
    # 服务端明确要求等多久而我们按自己的退避提前重试，等于在限流上捶上游
    error = _status_error_with_headers(429, {"retry-after": "3"})

    assert retry_after_ms(error) == 3000


def test_the_header_name_is_case_insensitive() -> None:
    error = _status_error_with_headers(429, {"Retry-After": "7"})

    assert retry_after_ms(error) == 7000


def test_zero_is_a_hint_not_a_missing_value() -> None:
    # 「现在就重试」是服务端的有效指示；`if not raw` 会把它当成缺失误掉
    error = _status_error_with_headers(429, {"retry-after": "0"})

    assert retry_after_ms(error) == 0


def test_an_http_date_is_not_guessed_at() -> None:
    # RFC 允许日期形式。算它要引时钟与时区，猜错比退回我们自己的退避更坏
    error = _status_error_with_headers(429, {"retry-after": "Fri, 31 Dec 2026 23:59:59 GMT"})

    assert retry_after_ms(error) is None


@pytest.mark.parametrize("raw", ["1.5", "-3", "", "   ", "1e3", "3_000", "+3", "0x10", "abc"])
def test_anything_that_is_not_a_plain_integer_is_ignored(raw: str) -> None:
    # `int("3_000")` 静默收下 3000（PEP 515 的下划线字面量），`int("+3")` 收下 3——
    # 都不在 RFC 的 delay-seconds 文法里。isdigit 是唯一既严格又不会抛的判据
    error = _status_error_with_headers(429, {"retry-after": raw})

    assert retry_after_ms(error) is None


@pytest.mark.parametrize("raw", [b"\xb2", b"\xb9", b"\xff\x12"])
def test_a_non_ascii_header_cannot_crash_the_hint_reader(raw: bytes) -> None:
    # httpx 用 ASCII 编码 str 头值（_models.py:82），但**字节**头值直接过，
    # 读取时按 latin-1 解码——所以服务端真发一个 0xB2 我们就拿到 "²"：
    # 它过得了 str.isdigit()，而 int("²") 抛 ValueError。isascii() 那一半不是装饰。
    response = httpx.Response(
        429, request=httpx.Request("POST", _EMBEDDING_URL), headers=[(b"retry-after", raw)]
    )

    assert (
        retry_after_ms(httpx.HTTPStatusError("x", request=response.request, response=response))
        is None
    )


def test_a_response_without_the_header_yields_nothing() -> None:
    assert retry_after_ms(_status_error(openai.RateLimitError, 429)) is None


def test_non_status_errors_have_no_hint() -> None:
    assert retry_after_ms(openai.APITimeoutError(httpx.Request("POST", _EMBEDDING_URL))) is None


def test_retry_after_survives_a_wrapper_layer() -> None:
    error = _with_cause(
        RuntimeError("embedding failed"), _status_error_with_headers(429, {"retry-after": "2"})
    )

    assert retry_after_ms(error) == 2000


def test_httpx_status_error_carries_the_hint_too() -> None:
    response = httpx.Response(
        429,
        request=httpx.Request("POST", _EMBEDDING_URL),
        headers={"retry-after": "5"},
    )

    assert (
        retry_after_ms(httpx.HTTPStatusError("x", request=response.request, response=response))
        == 5000
    )


def test_the_hint_never_outlives_the_backoff_cap() -> None:
    # 这里是提取，截断在 policy 里；两条一起构成「服务端提示优先但有上界」
    error = _status_error_with_headers(429, {"retry-after": "99999"})
    policy = RetryPolicy(backoff_cap_ms=1500)

    assert (
        backoff_delay_ms(1, policy, retry_after_ms=retry_after_ms(error), rng=lambda: 0.5) == 1500
    )


# --- dashscope 原生层：业务失败住在 HTTP 200 里 --------------------------------


#: SDK 业务层能造出的**全部**类，清单取自它自己的映射表（`dashscope/errors.py:459`，
#: 实测 13 个 wire code 折成 9 个类）。把它写成字面量而不是从表里推：新增一个类而这里没跟上，
#: `test_every_business_class_the_sdk_can_build_is_decided` 就会红——漏一类的下场与
#: 「该重试的不重试 / 该判死的一直捶上游」是同一件事。
_DASHSCOPE_BUSINESS: tuple[tuple[type[dashscope_errors.DashScopeError], FailureKind], ...] = (
    (dashscope_errors.RateLimitError, FailureKind.RATE_LIMITED),
    (dashscope_errors.AuthenticationError, FailureKind.AUTH),
    (dashscope_errors.PermissionDeniedError, FailureKind.AUTH),
    (dashscope_errors.ContentFilterError, FailureKind.CONTENT_FILTERED),
    (dashscope_errors.BadRequestError, FailureKind.BAD_REQUEST),
    (dashscope_errors.NotFoundError, FailureKind.BAD_REQUEST),
    (dashscope_errors.InternalServerError, FailureKind.UPSTREAM_ERROR),
    (dashscope_errors.ServiceUnavailableError, FailureKind.UPSTREAM_ERROR),
    (dashscope_errors.GatewayTimeoutError, FailureKind.UPSTREAM_ERROR),
)


@pytest.mark.parametrize(
    ("cls", "expected"),
    _DASHSCOPE_BUSINESS,
    ids=[cls.__name__ for cls, _ in _DASHSCOPE_BUSINESS],
)
def test_a_business_failure_is_decided_by_class_not_by_the_status_it_was_handed(
    cls: type[dashscope_errors.DashScopeError], expected: FailureKind
) -> None:
    """`error_from_business_code` 把 `status_code` **硬塞成 200**（errors.py:523-537）。

    HTTP 层因此看不出任何异常：只按状态码判会得到 UNKNOWN，而 UNKNOWN 既不进熔断桶也不重试
    ——第 2 条警告的那个洗地动作，在这里不是假设而是默认行为。真限流（`Throttling.*`）与
    真凭据故障（`InvalidApiKey`）、欠费（`Arrearage`）全走这一层。
    """
    assert classify_exception(cls("上游说的", status_code=200)) is expected


@pytest.mark.parametrize(
    ("cls", "status_code", "expected"),
    [
        (dashscope_errors.RateLimitError, 429, FailureKind.RATE_LIMITED),
        (dashscope_errors.AuthenticationError, 401, FailureKind.AUTH),
        (dashscope_errors.PermissionDeniedError, 403, FailureKind.AUTH),
        (dashscope_errors.NotFoundError, 404, FailureKind.BAD_REQUEST),
        (dashscope_errors.InternalServerError, 500, FailureKind.UPSTREAM_ERROR),
        (dashscope_errors.ServiceUnavailableError, 503, FailureKind.UPSTREAM_ERROR),
        (dashscope_errors.GatewayTimeoutError, 504, FailureKind.UPSTREAM_ERROR),
    ],
    ids=["429", "401", "403", "404", "500", "503", "504"],
)
def test_the_named_class_and_the_http_status_agree_where_both_exist(
    cls: type[dashscope_errors.DashScopeError], status_code: int, expected: FailureKind
) -> None:
    """同一批类在真 HTTP 状态下必须落在同一个 kind 上。

    两层是同一件事的两个证据：分叉的含义是「换个入口进来，分类就变了」——而两个入口
    （`error_from_status` 与 `error_from_business_code`）在 SDK 里共享同一张 `_CODE_MAP`，
    本仓的 `rerank` 走原生网关、`chat` 走 compatible-mode，两条路上同一种故障该同一种处置。
    """
    assert classify_exception(cls("上游说的", status_code=status_code)) is expected


def test_the_content_filter_class_beats_the_bad_request_parent_it_inherits() -> None:
    # 实测 `ContentFilterError ⊂ BadRequestError`，判反就统统落成「一条 400」。
    # 两者的处置人不同：一个是审核把内容拦下（要告诉用户为什么没答案），
    # 一个是我们的请求形状错了（要去改调用方）
    filtered = dashscope_errors.ContentFilterError("内容审核未通过", status_code=400)
    malformed = dashscope_errors.BadRequestError("参数不合法", status_code=400)

    assert classify_exception(filtered) is FailureKind.CONTENT_FILTERED
    assert classify_exception(malformed) is FailureKind.BAD_REQUEST


def test_every_business_class_the_sdk_can_build_is_decided() -> None:
    """判据覆盖 SDK 能产出的每一个业务类，而不是覆盖我们自己抄的那张表。

    私有成员只当**清单**用，判定仍走公开入口：比对两张私有表的结构只能测出
    「我抄的与它抄的一致」，测不出 kinds 本身抄错。`_CODE_MAP` 加了新类而这里红，
    意思是「去决定这一类该不该重试、进不进熔断」，不是去把表补一行。
    """
    for name in sorted({cls.__name__ for cls in dashscope_errors._CODE_MAP.values()}):
        cls = getattr(dashscope_errors, name)

        assert classify_exception(cls("上游说的", status_code=200)) is not FailureKind.UNKNOWN, name


def test_a_status_error_without_a_status_is_unknown_not_a_crash() -> None:
    # `status_code` 标注是 `Optional[int]`，裸构造实测为 None（errors.py:91）。
    # `None >= 500` 会 TypeError，而本模块的承诺是「永不抛错」：抛错的分类器会把一次
    # 上游失败洗成 500「未知异常」，比判错种类更难归因
    assert classify_exception(dashscope_errors.APIStatusError("x")) is FailureKind.UNKNOWN
    # 正对照：带上状态码就判得出，所以红的时候是「守卫丢了」而不是「整条分支没接上」
    assert classify_exception(dashscope_errors.APIStatusError("x", status_code=500)) is (
        FailureKind.UPSTREAM_ERROR
    )


def test_the_dashscope_connection_family_follows_the_openai_shape() -> None:
    # 实测 `APITimeoutError ⊂ APIConnectionError ⊂ DashScopeError`，与 openai 那一族的
    # MRO 同形；判反则永远报 NETWORK，「等到超时」与「连不上」在处置上分不开
    assert issubclass(dashscope_errors.APITimeoutError, dashscope_errors.APIConnectionError)
    # 两族之间**没有**继承关系（实测 isinstance 为假），所以 openai 那几条分支认不出它——
    # 少这一支不是「少认一类」，是 dashscope 的传输故障整个洗成 UNKNOWN
    assert not isinstance(dashscope_errors.APIConnectionError(), openai.APIConnectionError)

    assert classify_exception(dashscope_errors.APITimeoutError()) is FailureKind.CONNECT_TIMEOUT
    assert classify_exception(dashscope_errors.APIConnectionError()) is FailureKind.NETWORK


def test_an_unmapped_business_code_is_not_guessed_at() -> None:
    """表外的 code 落成裸 `DashScopeError`（`_CODE_MAP.get(code, DashScopeError)`）。

    它不是 `APIStatusError`，也没有可依据的状态码——没有依据就不猜。
    猜成 UPSTREAM_ERROR 会让一个新出现的业务码进熔断桶，把模型判死。
    """
    stray = dashscope_errors.DashScopeError("x", code="Something.New", status_code=200)
    known = dashscope_errors.error_from_business_code(message="x", body={"code": "Throttling"})

    assert classify_exception(stray) is FailureKind.UNKNOWN
    assert classify_exception(known) is FailureKind.RATE_LIMITED  # 正对照：表内的判得出


def test_the_sdk_own_response_factory_lands_on_the_kind_and_the_hint() -> None:
    # 不自己 new 异常，而是喂 SDK 的工厂：那是上游真回 429 时走的那条路。
    # 自写夹具自证的风险（CLAUDE.md 解析层那一节同一条）在这里能避就避
    response = httpx.Response(
        429,
        request=httpx.Request("POST", _EMBEDDING_URL),
        headers={"Retry-After": "7"},
        json={"code": "Throttling.RateQuota", "message": "slow down"},
    )
    error = dashscope_errors.response_error(response)

    assert error is not None
    assert classify_exception(error) is FailureKind.RATE_LIMITED
    assert retry_after_ms(error) == 7000


def test_a_plain_dict_header_map_is_still_matched_regardless_of_case() -> None:
    """`DashScopeError.headers` 的类型标注只是 `Mapping[str, str]`，实测原样存下传进来的对象。

    真响应那条路给的是 `httpx.Headers`（大小写无关），但普通 dict 的 `Retry-After` 对
    `get("retry-after")` 是**静默 miss**：表现成「服务端明确要等 2 秒，我们提前捶上游」，
    且没有任何一处报错。
    """
    error = dashscope_errors.RateLimitError(
        "slow down", status_code=200, headers={"Retry-After": "2"}
    )

    assert retry_after_ms(error) == 2000
    # 反方向：认不出的头名不能被当成 0（`"0"` 另有其义，见上面那组电池）
    assert (
        retry_after_ms(
            dashscope_errors.RateLimitError("x", status_code=200, headers={"x-request-id": "r1"})
        )
        is None
    )


def test_an_in_stream_error_frame_has_the_kind_but_not_the_hint() -> None:
    """SSE 错误帧不带 headers（`transport/sse.py:66-88` 的 `headers` 默认 None）。

    所以那条路径读不到提示是**事实**而不是漏读，退回我们自己的退避；分类仍然要对——
    流内错误同样是 HTTP 200 上来的，状态层看不出任何异常。
    """
    frame = dashscope_errors.error_from_business_code(
        message="throttled", body={"code": "Throttling"}
    )

    assert classify_exception(frame) is FailureKind.RATE_LIMITED
    assert retry_after_ms(frame) is None


# --- 自有信号（按基类认）：先于供应商形状 ---------------------------------------


@pytest.mark.parametrize(
    ("signal", "expected"),
    [
        (FirstTokenTimeoutError("首字超时"), FailureKind.FIRST_TOKEN_TIMEOUT),
        (StreamStalledError("块间隔超时"), FailureKind.STREAM_STALLED),
        (StreamEmptyError("没有产出任何块"), FailureKind.UPSTREAM_ERROR),
        # 第四个不是流：工具尝试段的止损信号借用同一族基类，走的是同一个入口（见模块 docstring）
        (ToolTimeoutError("工具墙钟到点"), FailureKind.FIRST_TOKEN_TIMEOUT),
    ],
    ids=["first-token", "stalled", "empty", "tool-timeout"],
)
def test_our_own_signal_is_read_before_any_provider_shape(
    signal: BaseException, expected: FailureKind
) -> None:
    assert classify_exception(signal) is expected


def test_the_tool_timeout_lands_in_a_bucket_instead_of_the_untouchable_pile() -> None:
    """`UNKNOWN` 那一格是「熔断永远空桶」的字面形状，所以这条要单独断而不是靠上一条推。

    携带 `FIRST_TOKEN_TIMEOUT` 的全部意义就在这两行：可归类（进 transport 桶）且不可重试
    （到点后不再重跑一遍工具）。少前者，反复挂起的通路没人停派；少后者，一次止损又烧一遍预算。
    """
    kind = classify_exception(ToolTimeoutError("工具墙钟到点"))

    assert is_breaker_relevant(kind) is True
    assert failure_group(kind) == "transport"


def test_our_signal_wins_over_the_wrapper_but_not_over_the_fault_it_wraps() -> None:
    # langchain 会把我们从 next() 里抛出的信号重新 raise 成自己的类型：信号在外层时
    # 必须先命中，否则一次真挂死洗成 UNKNOWN。反方向同样成立——供应商异常里顺手挂着
    # 一个信号时，「这次 HTTP 失败因什么而起」才是问题要答的，判据仍是外层
    wrapped = RuntimeError("chain wrapped it")
    wrapped.__cause__ = StreamStalledError("块间隔超时")
    over_provider = _status_error(openai.RateLimitError, 429)
    over_provider.__cause__ = StreamEmptyError("顺手带上的")

    assert classify_exception(wrapped) is FailureKind.STREAM_STALLED
    assert classify_exception(over_provider) is FailureKind.RATE_LIMITED


def test_an_empty_stream_fault_counts_against_the_server_bucket() -> None:
    # 复用 UPSTREAM_ERROR 的连带结果必须写成字面断言：将来谁把它挪进 transport，
    # 「模型服务坏了」与「网络抖了」就在熔断里并成了同一个计数器，而两族的处置不同
    assert failure_group(classify_exception(StreamEmptyError("x"))) == FAILURE_GROUP_SERVER
    assert is_breaker_relevant(StreamEmptyError("x").kind) is True
