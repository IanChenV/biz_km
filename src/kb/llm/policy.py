"""模型调用的失败分类与重试/降级决策。

这里是全系统唯一的「上游失败 → 该怎么做」判定处，理由与 ACL 单点一致：
多处各自拼 retry 会漂移出不同的超时与降级语义，最后没人说得清某次拒答是
因为模型挂了还是因为检索没命中。

本模块**不 import 任何供应商 SDK**：这里的类型只吃 `FailureKind`，把异常翻译成 kind 是
`classify.py` 的活。带 kind 的失败信号（`KindedFailureError` 家族：流式那三个 + 工具尝试那一个）
因此也住在这里，而不是住在计时那层——`classify` 要认它们，而计时层在 `classify` 的上游调用方那一侧。

不在此文件做的事：真正发起网络请求、熔断状态存储（见 breaker.py）。
"""

from __future__ import annotations

import random
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import ClassVar, Protocol

from ..domain.model_profile import ModelProfile

# 重试上限刻意压低：问答链路整轮预算有限，重试不是把延迟无限放大的借口
DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_BACKOFF_BASE_MS = 200
DEFAULT_BACKOFF_CAP_MS = 4000


class FailureKind(StrEnum):
    """上游失败的语义分类。原始异常只用于日志，决策看这个。"""

    CONNECT_TIMEOUT = "connect_timeout"
    FIRST_TOKEN_TIMEOUT = "first_token_timeout"
    STREAM_STALLED = "stream_stalled"
    RATE_LIMITED = "rate_limited"
    UPSTREAM_ERROR = "upstream_error"
    NETWORK = "network"
    BAD_REQUEST = "bad_request"
    AUTH = "auth"
    CONTENT_FILTERED = "content_filtered"
    CONTEXT_TOO_LONG = "context_too_long"
    UNKNOWN = "unknown"


class Action(StrEnum):
    """决策结果。RETRY 与 FALLBACK 都可能再走一次预算检查。"""

    RETRY_SAME_MODEL = "retry_same_model"
    FALLBACK_MODEL = "fallback_model"
    SHRINK_CONTEXT = "shrink_context"
    REFUSE_WITH_SOURCES = "refuse_with_sources"
    FAIL_FAST = "fail_fast"


class KindedFailureError(Exception):
    """「带的不是哪种异常，而是决策要的那个 `FailureKind`」这一族的共同基类。

    存在理由是一条硬约束：**规矩 8 不许新增 `FailureKind`**（它连带改 `is_retryable` 的分区表
    与 `classify._BREAKER_GROUPS`，判错代价分别是「该重试的不重试」与「熔断永远空桶」，都比多
    一个枚举成员难查得多）。于是「我方时钟到点」这类**不是供应商异常**的失败只能靠携带既有成员
    进分类表。携带者不止流式一族——工具尝试段（`llm/tool_attempt.py`）也要一条，而它显然不是
    「流式过程」，所以把「携带」这件事本身抽成基类，`classify` 只认基类一个名字。

    与直接 `raise SomeAppError()` 的区别是承重的：`classify` 追 `__cause__` 找的是**成因类型**，
    而我方超时的成因就是「我们的钟到点」，它在异常层级上没有任何可认的类型。不携带 kind 就只能
    落 `UNKNOWN`——既不进熔断桶又立刻判死，故障会指向错误的方向。

    基类**故意不实例化即用**：`kind` 无默认值，漏写就是 `AttributeError`，而不是静默落成 UNKNOWN。
    """

    #: 子类必须覆盖（见上）
    kind: ClassVar[FailureKind]


class StreamFailureError(KindedFailureError):
    """流式过程的失败信号：它带的不是「哪种异常」，而是决策要的那个 `FailureKind`。

    为什么住在这里而不是 `streaming.py`：`classify.py` 必须 import 它才能把信号折进 kind，
    而本模块不许 import 任何供应商 SDK（模块 docstring 的分工）。反过来让 `streaming.py`
    定义它，就变成 policy import 计时层——依赖方向倒了，且决策表多一条出网的边。

    三个信号**复用既有枚举成员，不新增 kind**（基类那条硬约束的第一次兑现）。
    """


class FirstTokenTimeoutError(StreamFailureError):
    """连接通了，但迟迟没吐第一个字。未交接时也不重试同模型：换降级模型更划算。"""

    kind = FailureKind.FIRST_TOKEN_TIMEOUT


class StreamStalledError(StreamFailureError):
    """已经吐过字，块间隔超过窗口。只可能在交接后撞上，因此恒不可重试。"""

    kind = FailureKind.STREAM_STALLED


class StreamEmptyError(StreamFailureError):
    """上游答了一段空流。语义上就是「模型服务故障」，所以复用 `UPSTREAM_ERROR`。"""

    kind = FailureKind.UPSTREAM_ERROR


class ToolTimeoutError(KindedFailureError):
    """工具尝试段的墙钟到点：它不是供应商异常，因此只能携带 kind 进分类表。

    复用 `FIRST_TOKEN_TIMEOUT` 而不是新增成员（规矩 8），复用后三件事**顺带来自既有表**，
    这正是选它而不是选 `UNKNOWN` 或 `NETWORK` 的理由：

    1. `is_retryable` 不含 `FIRST_TOKEN_TIMEOUT` ⇒ 到点后不再重跑一遍工具，只走「无退路 ⇒
       拒绝并给来源」那条分支。工具重试的上界另有其物（`RetryPolicy.max_attempts` 只在
       **可重试**的 kind 上生效），所以「超时即止损」是白拿的，不需要新写一个分支。
    2. `classify._BREAKER_GROUPS` 把它折进 transport 桶 ⇒ 一条反复挂起的工具通路会把
       `tool:<名字>` 那个桶填起来，后续请求直接不被派发。换成 `UNKNOWN` 就永远进不了桶
       （`_BREAKER_GROUPS.get` 拿不到组名），那正是「熔断永远空桶」那一格。
    3. 语义上「等了太久没结果」与「连接通了但迟迟没第一个字」是同一件事，只是主体从模型
       换成了工具；把它们分成两个 kind 会让决策表多出一次没有区别的分支。

    抛出点只有 `llm/tool_attempt.py`：那里的 deadline 由**调用方注入的时钟**判定，所以这一发
    在测试里是手拨的而不是靠 sleep 撞时序。
    """

    kind = FailureKind.FIRST_TOKEN_TIMEOUT


@dataclass(frozen=True)
class TimeoutPolicy:
    """分段超时。整段生成不设上限，改用「块间隔超时」，否则长答案会被误杀。"""

    connect_seconds: float
    first_token_seconds: float
    inter_chunk_seconds: float
    total_budget_seconds: float

    def __post_init__(self) -> None:
        for name in (
            "connect_seconds",
            "first_token_seconds",
            "inter_chunk_seconds",
            "total_budget_seconds",
        ):
            value = getattr(self, name)
            if value <= 0:
                raise ValueError(f"{name} 必须为正数，当前为 {value}")
        if self.total_budget_seconds <= self.first_token_seconds:
            raise ValueError("total_budget_seconds 必须大于 first_token_seconds")


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = DEFAULT_MAX_ATTEMPTS
    backoff_base_ms: int = DEFAULT_BACKOFF_BASE_MS
    backoff_cap_ms: int = DEFAULT_BACKOFF_CAP_MS

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts 至少为 1")
        if self.backoff_base_ms < 1 or self.backoff_cap_ms < self.backoff_base_ms:
            raise ValueError("退避区间非法")


def is_retryable(kind: FailureKind, *, stream_started: bool = False) -> bool:
    """已经向调用方吐过 token 就不再重试：重复输出比少一段更糟。

    交接后**整表关掉**，不是再列一张按 kind 的黑名单。判据是「有没有吐出过内容」，与异常
    像不像传输故障无关——原先那张黑名单实测漏了 `CONNECT_TIMEOUT`，而交接后的读超时从
    `next()` 里抛出来时分类恰恰就是它，放它过表的表现是「用户看到半截答案后来又收到一整段」。
    """
    if stream_started:
        return False
    return kind in {
        FailureKind.CONNECT_TIMEOUT,
        FailureKind.RATE_LIMITED,
        FailureKind.UPSTREAM_ERROR,
        FailureKind.NETWORK,
    }


def backoff_delay_ms(
    attempt: int,
    policy: RetryPolicy,
    *,
    retry_after_ms: int | None = None,
    rng: Callable[[], float] = random.random,
) -> int:
    """优先尊重服务端限流提示；否则指数退避加抖动，避免同刻齐发放大故障。"""
    if retry_after_ms is not None and retry_after_ms >= 0:
        return min(retry_after_ms, policy.backoff_cap_ms)
    if attempt < 1:
        raise ValueError("attempt 从 1 开始")
    raw = policy.backoff_base_ms * (2 ** (attempt - 1))
    capped = min(raw, policy.backoff_cap_ms)
    # 全抖动：实际等待取 [capped/2, capped]
    return int(capped / 2 + rng() * (capped / 2))


class FallbackCapable(Protocol):
    """`decide` 真正需要的全部信息：这条链上还有没有退路。

    原先形参写死 `ModelProfile`，而那是**问答**档位（必填 `profile_id` / `display_name` /
    `rerank_model`），Embedding 链路没有这些也不该造一个假的出来。抽成一个只读属性的协议后，
    `ModelProfile` 与 `llm/call.py:CallChain` 都满足它，决策表仍然只有一份。
    """

    @property
    def has_fallback(self) -> bool: ...


def decide(
    kind: FailureKind,
    chain: FallbackCapable,
    policy: RetryPolicy,
    *,
    attempt: int,
    stream_started: bool = False,
) -> Action:
    """单点决策：给定失败类型与已重试次数，决定下一步。

    `chain` 原先叫 `profile` 且类型写死 `ModelProfile`；改名是因为它现在只需要「还有没有
    退路」这一点信息，喂进来的既可以是问答档位也可以是 Embedding 的调用链。
    """
    if kind is FailureKind.CONTEXT_TOO_LONG:
        return Action.SHRINK_CONTEXT
    if kind in {FailureKind.BAD_REQUEST, FailureKind.AUTH, FailureKind.CONTENT_FILTERED}:
        # 重试同一个错误只是烧钱；这类问题必须暴露而不是被兜住
        return Action.FAIL_FAST
    if is_retryable(kind, stream_started=stream_started) and attempt < policy.max_attempts:
        return Action.RETRY_SAME_MODEL
    if chain.has_fallback:
        return Action.FALLBACK_MODEL
    # 没有退路时：宁可给出来源让用户自己判断，也不要编一个答案
    return Action.REFUSE_WITH_SOURCES


def model_chain(profile: ModelProfile) -> tuple[str, ...]:
    """主模型 → 降级模型，去重且保持顺序。"""
    chain = [profile.llm_model]
    if profile.fallback_llm_model:
        chain.append(profile.fallback_llm_model)
    return tuple(dict.fromkeys(chain))


def estimated_backoff_total_ms(policy: RetryPolicy) -> int:
    """最坏情况下重试累计等待，用于校验整轮预算是否够用。"""
    total = 0
    for attempt in range(1, policy.max_attempts):
        total += min(policy.backoff_base_ms * (2 ** (attempt - 1)), policy.backoff_cap_ms)
    return total
