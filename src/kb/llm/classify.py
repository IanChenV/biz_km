"""上游异常 -> `FailureKind` 的唯一分类处，以及它与熔断失败族的对接。

`policy.decide` 吃的是 `FailureKind`，不是异常；这一层补上中间那段空缺。
放这里而不是放进 `policy.py`：`policy.py` 是纯决策（不 import 任何供应商 SDK），
本模块必须 import `openai`、`dashscope` 的原生异常层与 `httpx`——把两者合表会让
「决策逻辑能不能离线测」这件事变脏。**分类仍然只有这一处**：`llm/rerank.py` 自己折一遍
kind 就是第二个分类点，而 429 与 401 的可重试性判错一次，表现是「凭据坏了还捶三次」或
「限流直接判死」。

六条会写错的口径：

1. **只看异常类型与 HTTP 状态码，绝不看 message 文案。** 供应商改一句话、或我们的
   正文里恰好出现 "timeout" / "rate limit"，都不该改变「该不该重试」这个决定。
   代价是 `CONTEXT_TOO_LONG` 与 `CONTENT_FILTERED` 里前者**无法从异常推出**
   （百炼的超长报错是 400 + 文案，判文案就违反第 1 条）：调用方若是按 token 数自己
   知道超限的（生成层拼 prompt 时算过），要显式把 `CONTEXT_TOO_LONG` 交给 `decide`，
   而不是指望这里认出来。`FIRST_TOKEN_TIMEOUT` / `STREAM_STALLED` 同理是**流式过程的状态**
   而不是异常，所以它们由 `policy.KindedFailureError` 家族带进来（`streaming.py` 抛出、这里读
   `.kind`），不是让调用点在流循环里自己判「这次算不算超时」——那是第二个分类点。
   这里**认的是基类而不是那三个流式子类**：工具尝试段（`tool_attempt.py`）也抛一条「我方时钟到点」
   的信号，它显然不是流式过程，若 `classify` 只认 `StreamFailureError`，调用点就只能自己判超时或
   新造一个 kind——前者是第二个分类点，后者撞规矩 8。基类让「携带 kind」这件事只有一个入口。
2. **追 `__cause__`，不追 `__context__`。** langchain 会把 provider 异常重新 raise 成
   自己的类型（`raise SomeError(...) from openai_error`）；不追链的话一次真故障会被
   洗成 `UNKNOWN`——既不进熔断桶（熔断器永远是空桶），又不重试（一次抖动直接判死任务）。
   `__context__` 是「处理 A 时又抛了 B」，两者可能毫无因果，追它会把无关故障算进来。
   深度有上限且带访问集，因为异常链可以成环（成环时返回 `UNKNOWN`，不是挂死）。
3. **五类失败压根不进熔断。** `BAD_REQUEST` / `AUTH` / `CONTENT_FILTERED` /
   `CONTEXT_TOO_LONG` / `UNKNOWN` 是配错、脏数据或我们自己的判断失误，记进模型故障桶
   会让一次运维改错 base_url 就把整条链开闸。`failure_group` 对这些**抛错**而不是返回
   某个族——返回就等于允许调用方无脑 `record_failure(model, failure_group(kind))`，
   那道闸门必须由 `is_breaker_relevant` 显式过。
4. **`retry_after_ms` 是 `policy.backoff_delay_ms` 那个入参的唯一生产者。** 在它之前
   「优先尊重服务端限流提示」这句话在仓里从没生效过：参数留着，没人喂。
5. **下面那几个 `httpx.*` 分支只覆盖我们自己直连 httpx 的路径，覆盖不到供应商。**
   本仓装的 `openai` 建在 `httpx2` 上（`_base_client.py:37` 是 `import httpx2`），而
   `httpx2.Response` / `httpx2.HTTPError` 与 `httpx` 的同名类**没有继承关系**（实测 MRO 到
   object 就停）。所以供应商链路上的传输故障不是靠这里的 httpx 分支认出来的，而是靠 SDK
   自己那一层 `raise APIConnectionError(request=request) from err`
   （`_base_client.py:1223`）——它同时说明两件事：包装层带 `__cause__`（所以第 2 条有效），
   而它**不带 response**（所以 `retry_after_ms` 对连接类失败恒为 None，不是漏读）。
   不要为了「多认一类」去 import `httpx2`：那是 openai 的传递依赖，随对方漂移，
   而且 `pyproject.toml` 对 lxml 那条注释已经写过为什么不这么干。
6. **dashscope 的原生层比 openai 多一层，而它的头映射不是 `httpx.Headers`。** 业务失败经
   `error_from_business_code` 造出来时 `status_code` 被硬塞成 200（详见
   `_DASHSCOPE_CLASS_KINDS` 上方那段），所以「先按类、再按状态」不是风格而是唯一能认出限流
   与凭据故障的顺序。它也不挂 `.response`（`DashScopeError.__init__` 自己存一份 `headers`，
   实测恒为映射），而标注只是 `Mapping[str, str]`——**普通 dict 的 `Retry-After` 对
   `get("retry-after")` 是静默 miss**，表现成「服务端明确要等 2 秒，我们提前捶上游」且零报错，
   所以取头名走 `_header_value`。SSE 错误帧那条路不带 headers
   （`transport/sse.py` 的 `stream_error(body, headers=None)`），于是那里读不到提示是**事实**
   而不是漏读。
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping

import httpx
import openai
from dashscope import errors as dashscope_errors

from .breaker import (
    FAILURE_GROUP_RATE_LIMIT,
    FAILURE_GROUP_SERVER,
    FAILURE_GROUP_TRANSPORT,
)
from .policy import FailureKind, KindedFailureError

#: 追 `__cause__` 的最大层数（含异常本身）。包装层一般只有一两层，
#: 给到 4 已经够 langchain + openai + 我们自己三层叠加；再深就是成环防护的领域了。
MAX_CAUSE_DEPTH = 4

#: 唯一一份「类 -> 熔断族」的映射。不在表里 == 不进熔断，两种判断共用同一份事实。
_BREAKER_GROUPS: dict[FailureKind, str] = {
    FailureKind.RATE_LIMITED: FAILURE_GROUP_RATE_LIMIT,
    FailureKind.UPSTREAM_ERROR: FAILURE_GROUP_SERVER,
    FailureKind.CONNECT_TIMEOUT: FAILURE_GROUP_TRANSPORT,
    FailureKind.FIRST_TOKEN_TIMEOUT: FAILURE_GROUP_TRANSPORT,
    FailureKind.STREAM_STALLED: FAILURE_GROUP_TRANSPORT,
    FailureKind.NETWORK: FAILURE_GROUP_TRANSPORT,
}


#: dashscope 业务层能造出的**全部**类 → kind。清单与 `dashscope/errors.py` 自己的
#: `_CODE_MAP.values()` 相等（实测 13 个 wire code 折成 9 个类），由
#: `test_llm_classify.py::test_every_business_class_the_sdk_can_build_is_decided` 逐个真造实例钉住。
#:
#: **子类必须排在父类前面**：实测 `ContentFilterError ⊂ BadRequestError`，反写则「内容被审核
#: 拦下」永远报成「一条 400」。两者的处置人不同——一个要告诉用户为什么没答案，一个要我们去
#: 改调用形状。
#:
#: 这张表不是冗余：`error_from_business_code` 把 `status_code` **硬塞成 200**
#: （`errors.py:523-537`），所以真限流（`Throttling.*`）与真凭据故障（`InvalidApiKey`、
#: `Arrearage`）在状态码上完全看不出来，只按状态判会把它们洗成 `UNKNOWN`——既不进熔断桶，
#: 又直接被 `decide` 判死。
_DASHSCOPE_CLASS_KINDS: tuple[tuple[type[dashscope_errors.DashScopeError], FailureKind], ...] = (
    (dashscope_errors.ContentFilterError, FailureKind.CONTENT_FILTERED),
    (dashscope_errors.RateLimitError, FailureKind.RATE_LIMITED),
    (dashscope_errors.AuthenticationError, FailureKind.AUTH),
    (dashscope_errors.PermissionDeniedError, FailureKind.AUTH),
    (dashscope_errors.NotFoundError, FailureKind.BAD_REQUEST),
    (dashscope_errors.BadRequestError, FailureKind.BAD_REQUEST),
    (dashscope_errors.GatewayTimeoutError, FailureKind.UPSTREAM_ERROR),
    (dashscope_errors.ServiceUnavailableError, FailureKind.UPSTREAM_ERROR),
    (dashscope_errors.InternalServerError, FailureKind.UPSTREAM_ERROR),
)


def is_breaker_relevant(kind: FailureKind) -> bool:
    """这类失败该不该记进熔断器。调用方据此决定是否跳过 `record_failure`。"""
    return kind in _BREAKER_GROUPS


def failure_group(kind: FailureKind) -> str:
    """`kind` 对应的熔断失败族。

    返回值直接喂给 `CircuitBreaker.record_*`，所以它必须落在 `breaker.FAILURE_GROUPS` 里
    （由用例逐条真调一次 breaker 钉住，不比字符串集合）。
    """
    group = _BREAKER_GROUPS.get(kind)
    if group is None:
        raise ValueError(f"{kind} 不进熔断，没有对应的失败族")
    return group


def classify_exception(exc: BaseException) -> FailureKind:
    """把一个异常（含其显式因果链）归成 `FailureKind`。永不抛错，判不出就是 `UNKNOWN`。"""
    for candidate in _cause_chain(exc):
        kind = _classify_one(candidate)
        if kind is not None:
            return kind
    return FailureKind.UNKNOWN


def _cause_chain(exc: BaseException) -> Iterator[BaseException]:
    seen: set[int] = set()
    current: BaseException | None = exc
    for _ in range(MAX_CAUSE_DEPTH):
        if current is None or id(current) in seen:
            return
        seen.add(id(current))
        yield current
        current = current.__cause__


def _classify_one(exc: BaseException) -> FailureKind | None:
    """单个异常的直接判定；认不出返回 None，交给链上一层或落 `UNKNOWN`。"""
    # 自有信号排最前：langchain 会把我们从 `next()` 里抛出的信号重新 raise 成它自己的类型，
    # 而信号与两族供应商异常都没有继承关系。真正把这件事做成的是 `_cause_chain` **从外层开始
    # 判**（信号在内层时不该盖住外层的 HTTP 事实），这里的顺序只是让「先认自己人」在源码里
    # 看得出来，不是判据成立的依据。按基类认（见口径 1），流式那三支与工具尝试那一支共用这一个入口
    if isinstance(exc, KindedFailureError):
        return exc.kind
    # dashscope 原生层（重排走这条路）。顺序与 openai 那三支同形：APITimeoutError 是
    # APIConnectionError 的子类，反过来写就永远报 NETWORK，「等到超时」与「连不上」分不开
    if isinstance(exc, dashscope_errors.APITimeoutError):
        return FailureKind.CONNECT_TIMEOUT
    if isinstance(exc, dashscope_errors.APIConnectionError):
        return FailureKind.NETWORK
    for cls, kind in _DASHSCOPE_CLASS_KINDS:
        if isinstance(exc, cls):
            return kind
    if isinstance(exc, dashscope_errors.APIStatusError):
        # 裸构造的 `status_code` 是 None（`errors.py:91` 实测），而 `None >= 500` 会 TypeError。
        # 本函数的宿主承诺「永不抛错」，所以这里返回 None 交给链上一层——抛错的分类器会把一次
        # 上游失败洗成 500「未知异常」，比判错种类更难归因
        if exc.status_code is None:
            return None
        return _kind_from_status(exc.status_code)
    # 顺序是硬的：APITimeoutError 是 APIConnectionError 的子类，反过来写就永远是 NETWORK
    if isinstance(exc, openai.APITimeoutError):
        return FailureKind.CONNECT_TIMEOUT
    if isinstance(exc, openai.ContentFilterFinishReasonError):
        return FailureKind.CONTENT_FILTERED
    if isinstance(exc, openai.APIStatusError):
        return _kind_from_status(exc.status_code)
    if isinstance(exc, openai.APIConnectionError):
        return FailureKind.NETWORK
    if isinstance(exc, httpx.TimeoutException):
        # ConnectTimeout 同时是 TimeoutException 与 ConnectError 的子类：
        # 先认超时，因为「等到超时」比「连不上」更接近调用方要做的事（换个模型再等一次）
        return FailureKind.CONNECT_TIMEOUT
    if isinstance(exc, httpx.HTTPStatusError):
        return _kind_from_status(exc.response.status_code)
    if isinstance(exc, httpx.HTTPError):
        return FailureKind.NETWORK
    return None


def retry_after_ms(exc: BaseException) -> int | None:
    """读出服务端在响应头里给的等待时长（毫秒）；读不出返回 None。

    `policy.backoff_delay_ms` 一直留着 `retry_after_ms` 这个入参，但全仓没有一个生产者——
    等于「优先尊重服务端限流提示」这句话从没生效过。这里补上那个缺口。

    三条口径：
    1. **只认纯 ASCII 十进制秒数。** RFC 9110 另允许 HTTP-date，算它要引时钟与时区，
       猜错比退回我们自己的（已带上界、已加抖动的）退避更坏，所以直接不猜。
    2. **`isdigit()` 单独不够**：它放过全角数字与上标，而 `int("²")` 直接抛
       `ValueError`。一个「读提示」的辅助函数不许成为新的失败源，故再加 `isascii()`。
    3. **`"0"` 是有效指示**（服务端说「现在就可以试」），不能按假值丢掉。
       截断到 `backoff_cap_ms` 由 `backoff_delay_ms` 负责，这里不重复那道闸门。
    """
    for candidate in _cause_chain(exc):
        headers = _headers_of(candidate)
        if headers is None:
            continue
        raw = _header_value(headers, "retry-after")
        if raw is None:
            continue
        stripped = raw.strip()
        if not (stripped.isascii() and stripped.isdigit()):
            continue
        return int(stripped) * 1000
    return None


def _header_value(headers: Mapping[str, str], name: str) -> str | None:
    """大小写无关地取一个响应头。

    `httpx.Headers` 自己就大小写无关，走快路径直接命中；但 `DashScopeError.headers` 的标注
    只是 `Mapping[str, str]`，实测**原样存下传进来的对象**——普通 dict 保留 `Retry-After`
    的写法，`get("retry-after")` 就静默 miss。一个「读提示」的辅助函数不许成为新的失败源，
    也不许把服务端明确的等待时长读成没有。
    """
    direct = headers.get(name)
    if direct is not None:
        return direct
    for key, value in headers.items():
        if key.lower() == name:
            return value
    return None


def _headers_of(exc: BaseException) -> Mapping[str, str] | None:
    """带响应的异常暴露出的响应头。链式遍历与 `classify_exception` 共用 `_cause_chain`。

    向外只交 `headers`，不交 `response`，这不是风格问题：本仓装的 `openai` 是**建在 `httpx2`
    上的**（`uv.lock` 里 `httpx2 2.18.0`；`APIStatusError.__init__` 注的是
    `response: httpx2.Response`），而 `httpx2.Response` 与本模块 import 的 `httpx.Response`
    **没有继承关系**（实测 MRO 只有 `object`）。把返回值标成 `httpx.Response` 就是写下一条
    运行时不成立的断言；只取 `Mapping[str, str]` 这一层接口，两套 httpx 才都能走。
    """
    if isinstance(exc, (openai.APIStatusError, httpx.HTTPStatusError)):
        return exc.response.headers
    if isinstance(exc, dashscope_errors.DashScopeError):
        # 原生层不挂 `.response`（实测它的 MRO 到 `DashScopeException` 就停），但自己存了
        # 一份 `headers`，且 `headers or {}` 恒给出一个映射，所以这里不需要 None 分支
        return exc.headers
    return None


def _kind_from_status(status_code: int) -> FailureKind:
    """状态码分派。429 与 401/403 要从 4xx 兜底里抢出来——它们各自有不同的下一步。"""
    if status_code == 429:
        return FailureKind.RATE_LIMITED
    if status_code in (401, 403):
        # 凭据或授权范围不对：重试同一个 key 一百次也不会变好
        return FailureKind.AUTH
    if status_code >= 500:
        return FailureKind.UPSTREAM_ERROR
    if status_code >= 400:
        return FailureKind.BAD_REQUEST
    return FailureKind.UNKNOWN
