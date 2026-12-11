"""唯一的模型调用执行器：重试、退避、降级、熔断在这里接成一条循环。

`policy.py` 只做判断，`breaker.py` 只存状态，`classify.py` 只分类——三者拼起来的**循环**
过去没有地方放，于是每个调用点都会自己写一份 try/except + sleep。那份副本的代价是
问答与向量两条链路对同一种 429 做出不同反应，而没人能说清这次降级是谁决定的。
所以本模块是 `llm/` 的第一个真实消费者，也必须是唯一一个执行器：
**生成层（P4）接进来时给它加参数，不要另写一份。**

八条会写错的口径：

1. **决策只走 `policy.decide`。** 本模块不再出现第二个「该不该重试」的判断分支——
   包括看起来无害的「这个异常我认得，再试一次」。
2. **闸门读 `state()`，不调 `allow()`。** `allow()` 在冷却结束时**消耗一个半开探测配额**
   （`breaker.py:111-115`），而「三个族逐个问一遍、只要有一个不放行就换模型」这个用法
   会留下**已消耗但永不结算**的配额：本层是该配额唯一的消耗方，跳过模型后没有任何
   `record_*` 会去还它，攒够 `half_open_max_probes` 次后那个桶对本进程**永久拒绝**，
   只有重启能救。`state()` 是只读的，且 worker 串行调用——一次调用就是一次真探测，
   配额在这里没有保护价值。代价也写清：存储态因此停在 OPEN，`record_failure` 看不到
   HALF_OPEN，**熔断窗口不会翻倍**（`breaker.py:151-154`），坏模型每 `open_seconds`
   被试一次而不是越试越久。接了并发调用方时要重新权衡这一条。
3. **一次成功结算全部三个族，一次失败只记它自己那一族。** 族隔离是 `breaker.py` 的立论
   （限流与故障共享计数会在限流时错误判死模型），但「调用通了」对三个假设都是反证；
   只结算一族就是第 2 条那个泄漏的另一种版本。
4. **重试预算按模型算，不按链算。** 两个模型各三次 = 最多 6 次上游调用，
   日志与费用预算都按这个数算；把它当成「整条链三次」会让最坏情况差一倍。
5. **`FALLBACK_MODEL` 在无下一个模型时必须终止。** 单模型链时 `decide` 给的是
   `REFUSE_WITH_SOURCES`；但多模型链走到最后一个模型时 `chain.has_fallback` 仍为真，
   `decide` 照样说 FALLBACK——把它实现成「回到链首」就是无限循环。
6. **只捕 `Exception`。** `KeyboardInterrupt` / `SystemExit` 是「进程要退出」，
   包成 502 会让 worker 关不掉（与 `workers/runner.py` 第 2 条同一口径）。
7. **`message` 里没有上游原文。** 它会进 HTTP 响应体，也会进 `ingest_job.last_error`；
   供应商的报错文本可能带请求 id、我们提交的片段，甚至别人租户的内容。
   分类、模型名、尝试次数进 `detail`（仅日志，见 `core/errors.py:75-77`）。
8. **交接之后只有一个结算点：`settle_stream_failure`。** 「已经吐过 token 就别重试」这句话
   必须由本模块兑现——`run_call` 收 `stream_started` 并透传给 `decide`，而流已经交出去之后的
   失败调 `settle_stream_failure`。生成层自己写一遍 try/except + 「算不算重试」，就是本模块
   存在理由的反面。**不做「中途换模型续写」**：拼接两个模型对同一个问题的输出，正是
   「重复输出比缺一截更糟」（`policy.is_retryable` 的立论）要避免的东西。

首字那一次拉取发生在 `call(model)` 里面（`llm/streaming.py` 负责），所以「重试保护区」的
边界由**返回时机**兑现，不需要外层判断：`run_call` 返回时流已交出一半，此后它不回头。
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from ..core.errors import UpstreamError
from .breaker import (
    FAILURE_GROUP_RATE_LIMIT,
    FAILURE_GROUP_SERVER,
    FAILURE_GROUP_TRANSPORT,
    BreakerState,
    CircuitBreaker,
)
from .classify import (
    classify_exception,
    failure_group,
    is_breaker_relevant,
    retry_after_ms,
)
from .policy import Action, FailureKind, RetryPolicy, backoff_delay_ms, decide

#: 熔断三族的**有序**视图。`breaker.FAILURE_GROUPS` 是 frozenset，遍历序在进程间不保证，
#: 而闸门要按固定顺序报出「哪个族挡住的」；两份事实的绑定由用例按集合与长度双向核对。
BREAKER_GROUPS: tuple[str, ...] = (
    FAILURE_GROUP_RATE_LIMIT,
    FAILURE_GROUP_SERVER,
    FAILURE_GROUP_TRANSPORT,
)


@dataclass(frozen=True, slots=True)
class CallChain:
    """有序去重的模型链：第一个是主模型，其余是降级退路。

    重复项在构造期就拒，不是洁癖：`next_after` 按**第一次出现的位置**步进，
    重复的模型会让链在它身上打转，而表现出来像「降级无效」。
    """

    models: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.models:
            raise ValueError("调用链至少要有一个模型")
        if any(not name.strip() for name in self.models):
            raise ValueError("调用链里有空模型名")
        if len(set(self.models)) != len(self.models):
            raise ValueError("调用链里有重复模型，降级会自环")

    @property
    def has_fallback(self) -> bool:
        """满足 `policy.FallbackCapable`，因此可以直接交给 `decide`。"""
        return len(self.models) > 1

    def next_after(self, current: str) -> str | None:
        """链上下一个模型；已是末位则 None。当前模型不在链上则抛错。"""
        try:
            index = self.models.index(current)
        except ValueError:
            raise ValueError(f"{current} 不在调用链里") from None
        if index + 1 >= len(self.models):
            return None
        return self.models[index + 1]


@dataclass(frozen=True, slots=True)
class CallReport:
    """一次尝试的账目。成功也发一条（`action is None`），否则调用方看不出「跑了几次」。

    `kind is None and action is None` 才是成功；`kind is None` 而 `action` 非空是
    「被熔断挡住，一次都没打出去」。两者混成一个布尔值就没法区分「跑通了」与
    「没跑成但换了模型」。
    `waited_ms` 是**即将**等待的时长，报告在睡之前发出——半途被杀时日志里仍留有那个决定。
    """

    model: str
    attempt: int
    kind: FailureKind | None
    action: Action | None
    waited_ms: int

    @property
    def is_success(self) -> bool:
        return self.kind is None and self.action is None

    def as_event(self) -> Mapping[str, object]:
        """`model_call` 事件的投影（`core/observability.py`）。

        **不含 `is_success`**：它由 `kind is None and action is None` 算出，写进事件就是
        两个真值来源——投影将来加一列而忘改 property 时，行里会同时有一个真一个假。
        `kind` / `action` 取 `.value` 而非常量对象：`column_values()` 落库用的就是
        `refusal_reason.value` 那一套串，日志与库必须是同一串，否则按码查日志查不到库里的值。
        两列都为 `None` 就是成功，与 `is_success` 逐字同义。
        """
        return {
            "model": self.model,
            "attempt": self.attempt,
            "kind": self.kind.value if self.kind is not None else None,
            "action": self.action.value if self.action is not None else None,
            "waited_ms": self.waited_ms,
        }


class ModelCallError(UpstreamError):
    """整条链都没跑成。HTTP 502，code 单独一个，便于前端与告警分支。

    继承 `UpstreamError` 而不是 `AppError`：这就是外部依赖失败，`core/errors.py` 的
    分派与告警规则已经按这一类写好了。`kind` 为 None 表示**一次上游调用都没发出去**
    （被熔断挡住），原因在 `detail["blocking_groups"]`。
    """

    code = "model_call_failed"

    def __init__(
        self,
        message: str,
        *,
        model: str,
        attempt: int,
        kind: FailureKind | None,
        action: Action | None,
        detail: dict[str, object] | None = None,
    ) -> None:
        merged: dict[str, object] = {
            "model": model,
            "attempt": attempt,
            "kind": kind,
            "action": action,
        }
        merged.update(detail or {})
        super().__init__(message, detail=merged)
        self.model = model
        self.attempt = attempt
        self.kind = kind
        self.action = action


def blocking_groups(breaker: CircuitBreaker | None, model: str) -> tuple[str, ...]:
    """该模型当前被哪些失败族挡住。空元组 = 可以调用；没挂熔断器也是空。

    只读，不改熔断器状态——见模块 docstring 第 2 条，这是本层唯一正确的查询方式。
    """
    if breaker is None:
        return ()
    return tuple(
        group for group in BREAKER_GROUPS if breaker.state(model, group) is BreakerState.OPEN
    )


def run_call[T](
    call: Callable[[str], T],
    *,
    chain: CallChain,
    retry: RetryPolicy,
    stream_started: bool = False,
    breaker: CircuitBreaker | None = None,
    sleeper: Callable[[float], None] = time.sleep,
    rng: Callable[[], float] = random.random,
    on_report: Callable[[CallReport], None] | None = None,
) -> T:
    """沿链调用 `call(model)`，直到成功或链与预算一起用尽。

    `call` 收当前模型名（它自己按模型构造请求），返回什么原样返回什么。
    `sleeper` / `rng` / `breaker` 全部可注入——测试不真睡，与 `workers/loop.py`
    的注入时钟同一 doctrine。

    `stream_started` 是**交接旗标**：默认 `False` 就是本层原来的一次性语义（现存调用点
    一字不改地绿，本身就是这条改动自己的回归证据）；`True` 表示已经向调用方吐出过内容，
    此后「同一模型再来一遍」永远不是正确答案——链上每个模型仍可试一次，但一次都不睡
    （睡了也只是让用户盯着半截答案等）。交接**之后**才撞上的失败不从这儿走，见
    `settle_stream_failure`。
    """
    model: str | None = chain.models[0]
    # 终态账目：链走完时，最后一个模型上的那次尝试就是失败原因
    last_model = chain.models[0]
    last_attempt = 0
    last_kind: FailureKind | None = None
    last_action: Action | None = None
    last_blocked: tuple[str, ...] = ()
    last_exc: BaseException | None = None

    while model is not None:
        current = model
        last_model = current
        attempt = 1
        while True:
            blocked = blocking_groups(breaker, current)
            if blocked:
                last_attempt, last_kind = attempt, None
                last_action, last_blocked = Action.FALLBACK_MODEL, blocked
                _emit(on_report, CallReport(current, attempt, None, Action.FALLBACK_MODEL, 0))
                break
            try:
                result = call(current)
            except Exception as exc:
                last_exc = exc
                kind = classify_exception(exc)
                _note_failure(breaker, current, kind)
                action = decide(kind, chain, retry, attempt=attempt, stream_started=stream_started)
                waited = 0
                if action is Action.RETRY_SAME_MODEL:
                    # 服务端的 Retry-After 优先，但仍被 backoff_cap_ms 截断（policy 里那一道）
                    hint = retry_after_ms(exc)
                    waited = backoff_delay_ms(attempt, retry, retry_after_ms=hint, rng=rng)
                last_attempt, last_kind, last_action, last_blocked = attempt, kind, action, ()
                _emit(on_report, CallReport(current, attempt, kind, action, waited))
                if action is Action.RETRY_SAME_MODEL:
                    sleeper(waited / 1000)
                    attempt += 1
                    continue
                if action is Action.FALLBACK_MODEL:
                    break
                raise ModelCallError(
                    f"模型 {current} 调用失败（{kind}）",
                    model=current,
                    attempt=attempt,
                    kind=kind,
                    action=action,
                ) from exc
            else:
                _note_success(breaker, current)
                _emit(on_report, CallReport(current, attempt, None, None, 0))
                return result
        model = chain.next_after(current)

    if last_kind is None and last_blocked:
        message = f"模型 {last_model} 熔断未放行"
    else:
        message = f"模型调用未成功，已试遍 {len(chain.models)} 个模型"
    raise ModelCallError(
        message,
        model=last_model,
        attempt=last_attempt,
        kind=last_kind,
        action=last_action,
        detail={"blocking_groups": list(last_blocked)},
    ) from last_exc


def settle_stream_failure(
    chain: CallChain,
    retry: RetryPolicy,
    *,
    breaker: CircuitBreaker | None = None,
    model: str,
    attempt: int,
    kind: FailureKind,
    on_report: Callable[[CallReport], None] | None = None,
) -> Action:
    """交接之后失败的唯一结算点：记熔断、决策、发一条账，然后把动作交出去。

    为什么不复用 `run_call` 的循环：循环里的动作是**要执行的**（换模型、再试一次、睡一小段），
    而流已经交给调用方，没有下一环可执行。把这段散回生成层，就是让调用点自己判「已经吐过
    token 就别重试」——正是本模块要避免的那件副本。

    三条口径：

    1. **返回的动作不被执行**，它只进日志与事件，由调用方决定怎么收尾。`stream_started=True`
       让 `decide` 永远产不出 `RETRY_SAME_MODEL`（那条由用例按全部 kind 钉住），因为「拼接两个
       模型的同题输出」正是「重复输出比缺一截更糟」要避免的东西。
    2. 熔断只记它自己那一族，五类终态失败一个桶都不进（`classify.py` 第 3 条）。
    3. 不睡、不再调用任何模型：`waited_ms` 恒为 0。那是「本层没有等待预算」的证据，也是账目里
       唯一还能区分「交接前失败」与「交接后失败」的字段。
    """
    if model not in chain.models:
        # 校验排在记账之前：名字不在链上等于把失败记到一个从不被调用的桶里，真正坏掉的那个
        # 模型永远不开闸，而日志看起来完全正常。参数写错也不该留下半条账
        raise ValueError(f"{model} 不在调用链里")
    _note_failure(breaker, model, kind)
    action = decide(kind, chain, retry, attempt=attempt, stream_started=True)
    _emit(on_report, CallReport(model, attempt, kind, action, 0))
    return action


def _note_failure(breaker: CircuitBreaker | None, model: str, kind: FailureKind) -> None:
    """失败只进它自己那一族；五类终态失败一个桶都不进（`classify.py` 第 3 条）。"""
    if breaker is None or not is_breaker_relevant(kind):
        return
    breaker.record_failure(model, failure_group(kind))


def _note_success(breaker: CircuitBreaker | None, model: str) -> None:
    if breaker is None:
        return
    for group in BREAKER_GROUPS:
        breaker.record_success(model, group)


def _emit(on_report: Callable[[CallReport], None] | None, report: CallReport) -> None:
    if on_report is not None:
        on_report(report)
