"""上游异常 -> `FailureKind` 的唯一分类处，以及它与熔断失败族的对接。

`policy.decide` 吃的是 `FailureKind`，不是异常；这一层补上中间那段空缺。
放这里而不是放进 `policy.py`：`policy.py` 是纯决策（不 import 任何供应商 SDK），
本模块必须 import `openai` 与 `httpx`——把两者合表会让「决策逻辑能不能离线测」这件事变脏。

三条会写错的口径：

1. **只看异常类型与 HTTP 状态码，绝不看 message 文案。** 供应商改一句话、或我们的
   正文里恰好出现 "timeout" / "rate limit"，都不该改变「该不该重试」这个决定。
   代价是 `CONTEXT_TOO_LONG` 与 `CONTENT_FILTERED` 里前者**无法从异常推出**
   （百炼的超长报错是 400 + 文案，判文案就违反第 1 条）：调用方若是按 token 数自己
   知道超限的（生成层拼 prompt 时算过），要显式把 `CONTEXT_TOO_LONG` 交给 `decide`，
   而不是指望这里认出来。同理 `FIRST_TOKEN_TIMEOUT` / `STREAM_STALLED` 是流式过程的
   状态，不是异常，由调用点在流循环里直接给 `decide`。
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
"""

from __future__ import annotations

from collections.abc import Iterator

import httpx
import openai

from .breaker import (
    FAILURE_GROUP_RATE_LIMIT,
    FAILURE_GROUP_SERVER,
    FAILURE_GROUP_TRANSPORT,
)
from .policy import FailureKind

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
