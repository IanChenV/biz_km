"""流式拉取与语义判时：把「上游迟迟不返回」变成三个可枚举的失败，而不是无限等待。

为什么需要本模块：`TimeoutPolicy` 的四段预算（连接 / 首字 / 块间隔 / 整段）在传输层
**结构上表达不了**。`request_timeout` 传一个 float 会把 httpx2 的四段都设成同一个值，而它的
`read` 是**字节之间**的超时——收到任何字节（含 SSE 的 keepalive 注释）就重置计时；
`httpx2.Timeout` 又**没有总墙钟字段**。所以「首字 15 秒没来」与「整段 45 秒没写完」这两件事
只能由我们自己按 chunk 序列判。

两条会写错的分工：

1. **`connect_seconds` 不在本层判。** 它属于传输层：连接阶段还没有 chunk 序列可看，
   本层的三个判据都以「流已打开」为起点。把它塞进来只会让「首字超时」在连接慢时误报，
   而真正该改的是 `llm/chat.py` 传给客户端的超时。
2. **判据与执行分开。** `judge_deadline` 与 `wait_budget` 是纯函数（吃时点与预算，吐异常或
   秒数），泵只负责「让一次阻塞的 `next()` 不再决定本层的返回时机」。因此四段语义可以被
   穷举测试而不起线程、不测墙钟，线程本身只测结构事实（daemon、每条出口关一次、可脱身）。

泵的三条口径（写错任何一条都会漏连接，而漏连接在单机看不出来）：

- **上游生成器归泵线程持有，也只归泵线程关。** 消费者从别的线程 `close()` 一个正在
  `next()` 里执行的生成器会得到 `RuntimeError: generator already executing`，于是不但没关掉，
  还把泵线程炸成一个我们收不到的异常。`finally` 里关是唯一可靠的位置。
- **`abandon()` 只发停止旗标，不等线程。** 消费者弃流时如果去 `join()`，就会卡在泵正卡着的
  同一次阻塞读上——那正是本模块要摆脱的东西。旗标让泵在**下一个检查点**收手；如果泵此刻
  正阻塞在 `next()`，只有客户端的传输超时能放行它，这就是 `llm/chat.py` 必须显式给
  `request_timeout` 的另一半理由。也别改成「按一段时长 join」：join 到点返回时泵**还活着**，
  于是既没等到它、又白等了一程——这条是被变异复验炸出来的（一个加了 `join` 的实现曾在
  「线程还活着」的断言上蒙混过关，只有 AST 那条用例拦得住它）。
- **队列有界，投递带 tick。** 无界队列会让弃流之后的泵把整段答案缓冲进内存；有界队列配
  「投不进去就看一眼停止旗标」，让弃流在有限步内真的停下来，同时不改变任何判定时机。

本模块**不做**任何「该不该重试」的判断，也不 import `llm/call.py`：它不知道调用链、不知道
当前是第几个模型、也不知道第几次尝试，而这些正是 `settle_stream_failure` 的必填参数。
把结算放进来就是让下层反向依赖执行器。交接之后的失败由 `llm/chat.py` 的**唯一一处** catch
调 `call.settle_stream_failure` 结算，这里只负责把失败**发出来**。

也不 import 任何供应商 SDK：块是什么形状由调用方决定，本层只认 `has_text` 这个注入的判据。
于是 `policy.py` 那句「本模块不 import 供应商 SDK」的分工在这里同样成立。
"""

from __future__ import annotations

import contextlib
import queue
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Protocol

from .policy import (
    FirstTokenTimeoutError,
    StreamEmptyError,
    StreamFailureError,
    StreamStalledError,
    TimeoutPolicy,
)

#: 泵往队列里放几条就背压。取 1：足够让泵在消费者读得慢时等着，又不在内存里攒下一段答案。
PUMP_QUEUE_SIZE = 1

#: 队列满之后泵重看停止旗标的间隔。它**不是**超时预算的一部分——`judge_deadline` 读的是注入
#: 时钟，与这个 tick 无关；它只决定「弃流之后泵最多多活多久」。
PUMP_PUT_TICK_SECONDS = 0.05

#: 泵线程的名字。进 thread dump 与告警，别留给 `Thread-7` 这种没法归因的东西。
PUMP_THREAD_NAME = "kb-llm-stream-pump"

#: `_next_event` 的哨兵：上游自己结束了（不是我们判死的）。用对象身份比较，
#: 不能用 None——None 是一个合法的块值（供应商回 null 正是需要被原样交给调用方的形状）。
_END = object()


@dataclass(frozen=True, slots=True)
class ChunkEvent:
    """泵取到了一块。"""

    value: object


@dataclass(frozen=True, slots=True)
class DoneEvent:
    """上游正常结束。与 `FaultEvent` 分开：前者是答案写完了，后者是中途坏了。"""


@dataclass(frozen=True, slots=True)
class FaultEvent:
    """上游在迭代途中抛了异常。原样带回来，不在泵里分类——分类是 `classify.py` 的活。"""

    error: Exception


class EventPump(Protocol):
    """「等一个泵事件」与「别再拉了」这两件事的最小接口。

    写成协议而不是具体类，是为了让判时路径可以在**不起线程**的情况下被穷举：测试直接喂一个
    脚本化的假泵，`wait` 按剧本返回事件或抛 `queue.Empty`。真实实现是 `ThreadPump`。
    """

    def wait(self, timeout: float) -> ChunkEvent | DoneEvent | FaultEvent: ...

    def abandon(self) -> None: ...


@dataclass(frozen=True, slots=True)
class StreamDeadline:
    """一条流到此为止的三个时点。不可变：每来一块就 `with_chunk` 出一个新的。

    为什么不是三个裸参数：那样每个调用点都要自己记住「first_chunk_at 与 last_chunk_at
    同生同灭」这条不变式，而漏一次就会让 `judge_deadline` 在「已吐过字」与「没吐过字」两条
    分支之间跳来跳去——表现是同一段挂起有时报首字超时、有时报块间隔超时。构造期把它挡死。
    """

    opened_at: float
    first_chunk_at: float | None = None
    last_chunk_at: float | None = None

    def __post_init__(self) -> None:
        first, last = self.first_chunk_at, self.last_chunk_at
        if (first is None) != (last is None):
            raise ValueError("first_chunk_at 与 last_chunk_at 必须同时有或同时没有")
        if first is not None and last is not None and last < first:
            raise ValueError("last_chunk_at 不能早于 first_chunk_at")

    def with_chunk(self, at: float) -> StreamDeadline:
        """记下一块的时刻。首块定 `first_chunk_at`，之后只挪 `last_chunk_at`。"""
        return StreamDeadline(
            opened_at=self.opened_at,
            first_chunk_at=self.first_chunk_at if self.first_chunk_at is not None else at,
            last_chunk_at=at,
        )


def judge_deadline(
    deadline: StreamDeadline, now: float, policy: TimeoutPolicy
) -> StreamFailureError | None:
    """唯一判据：这个时刻，这条流超了哪一段预算。没超返回 None。

    **整段预算排在最前判**，并按「有没有吐过字」折进那两个既有 kind：整段超了而一个字都没
    吐，是首字太慢；吐过才超，是卡住了。刻意**不新增** `TOTAL_BUDGET_EXCEEDED` 这类 kind
    （`policy.py` 的 StreamFailureError docstring 已立此规）——新增要连带改 `is_retryable`
    的分区表与 `classify._BREAKER_GROUPS`，那两处判错的代价分别是「该重试的不重试」与
    「熔断永远空桶」。

    返回的是**异常实例而不是 kind**：kind → 异常类的映射表如果放在这里，就会与
    `StreamFailureError` 子类的 `kind` 属性形成两处真值，而漏配新子类不会报错、只会静默把
    一次流故障降级成 `UNKNOWN`（既不进熔断桶也不重试）。

    比较符是 `>=` 而不是 `>`，这一条与 `wait_budget` 是**互相咬合**的，改一边就得改另一边：
    那个函数给出的正是「距离下一个判定还有多久」，于是等待结束的时刻恰好落在阈值上。若这里
    用严格大于，那一点就成了「判不出故障、却也再没有可等的剩余」——`wait_budget` 返回 0，
    `_next_event` 原地空转。真墙上钟下它只是几个白烧的循环（时钟总会走），而注入时钟下就是
    死循环。到点即止本来就是这段预算该有的读法。
    """
    if deadline.last_chunk_at is None:
        if now - deadline.opened_at >= policy.total_budget_seconds:
            return FirstTokenTimeoutError("整段生成预算用尽，而首字始终没来")
        if now - deadline.opened_at >= policy.first_token_seconds:
            return FirstTokenTimeoutError(f"首字超过 {policy.first_token_seconds} 秒没到")
        return None
    if now - deadline.opened_at >= policy.total_budget_seconds:
        return StreamStalledError("整段生成预算用尽")
    if now - deadline.last_chunk_at >= policy.inter_chunk_seconds:
        return StreamStalledError(f"块间隔超过 {policy.inter_chunk_seconds} 秒")
    return None


def wait_budget(deadline: StreamDeadline, now: float, policy: TimeoutPolicy) -> float:
    """距离**下一个会改变判定**的时刻还有多久；这是泵被允许阻塞的上限。

    取各段剩余的最小值而不是随便给一个轮询间隔：等太久会漏掉整段预算（它的 deadline 比首字
    晚，但可能在块间隔之前到期），等太短就是把一次阻塞读拆成一串空转。

    这个值恒为正——`judge_deadline` 用 `>=`，所以某段剩余一旦 ≤ 0，上一圈就已经判死，走不到
    这里。末尾那道 `max` 只是给直接调用者兜底：负数在 `Queue.get` 那里等价于「立即 Empty」，
    那正是空转的形状。与 `judge_deadline` 的 `>=` 是一对，别只改一边。
    """
    remaining = [policy.total_budget_seconds - (now - deadline.opened_at)]
    remaining.append(
        policy.inter_chunk_seconds - (now - deadline.last_chunk_at)
        if deadline.last_chunk_at is not None
        else policy.first_token_seconds - (now - deadline.opened_at)
    )
    return max(min(remaining), 0.0)


class ThreadPump:
    """一条 daemon 线程 + 一个有界队列：把可能无限期阻塞的 `next()` 搬到后台。

    从构造那一刻起本对象**接管** `source`：消费者不得再直接迭代它，也不得去关它。
    daemon=True 是刻意的——一个卡死的上游不该让进程退不出去，而这条线程除了一个 HTTP 连接
    之外不持有任何需要有序释放的东西（连接的归还由 `finally` 负责，见模块 docstring）。
    """

    def __init__(self, source: Iterator[object]) -> None:
        self._source = source
        self._events: queue.Queue[ChunkEvent | DoneEvent | FaultEvent] = queue.Queue(
            maxsize=PUMP_QUEUE_SIZE
        )
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name=PUMP_THREAD_NAME, daemon=True)
        self._thread.start()

    def wait(self, timeout: float) -> ChunkEvent | DoneEvent | FaultEvent:
        return self._events.get(timeout=timeout)

    def abandon(self) -> None:
        """告诉泵「不用再拉了」。不 join，理由见模块 docstring 第二条。"""
        self._stop.set()

    @property
    def thread(self) -> threading.Thread:
        """给用例断 daemon 与有界 join 用；生产代码不该等它。"""
        return self._thread

    def _run(self) -> None:
        try:
            for item in self._source:
                if not self._offer(ChunkEvent(item)):
                    return
            self._offer(DoneEvent())
        except Exception as exc:
            self._offer(FaultEvent(exc))
        finally:
            # 只有这一处关流。绑在变量上再抛异常时 Python 不会立刻关，连接要漂到 GC 才还池
            self._close_source()

    def _offer(self, event: ChunkEvent | DoneEvent | FaultEvent) -> bool:
        """投递一个事件；消费者已弃流则返回 False，让调用方在下一个检查点收手。"""
        while not self._stop.is_set():
            try:
                self._events.put(event, timeout=PUMP_PUT_TICK_SECONDS)
                return True
            except queue.Full:
                continue
        return False

    def _close_source(self) -> None:
        close = getattr(self._source, "close", None)
        if close is None:
            return
        # 收尾期的关闭失败没有可执行的动作：主流程要么已经拿到答案、要么已经在报流故障，
        # 再抛一个 close 错误只会把真正的故障盖掉。只捕 Exception，理由同 `call.py` 第 6 条
        with contextlib.suppress(Exception):
            close()


@dataclass(frozen=True, slots=True)
class StreamHandoff:
    """首字已经到手、流已交出去的那一刻。

    `skipped` 装的是首字**之前**被跳过的非内容块（usage 块、合成末块都可能落在这儿）。
    留着而不是丢掉，是因为调用方要靠它们取 `tokens_input` / `tokens_output`——丢了就是
    「答案有、计费数没有」，而那两个字段没有别的来源。
    """

    first_chunk: object
    skipped: tuple[object, ...]
    deadline: StreamDeadline
    pump: EventPump


def open_stream(
    *,
    pump: EventPump,
    policy: TimeoutPolicy,
    has_text: Callable[[object], bool],
    clock: Callable[[], float] = time.monotonic,
) -> StreamHandoff:
    """等到第一个**有内容**的块，然后交出流。

    「首字」的判据是注入的 `has_text` 而不是「收到了第一个对象」：langchain 在流末尾会补一个
    合成的空 chunk 与一个 usage chunk，把其中任何一个当首字会让 `first_token_seconds` 形同
    虚设——上游一个字都没吐，本层却已经认为交接完成并开始计块间隔。

    必须在 `run_call` 的重试保护区**之内**调用（`llm/chat.py` 的 `call(model)` 里）：这里的
    任何失败都还没有向用户吐出内容，因此仍然可以换模型重来。越过这一步之后再失败，就只能
    流内收尾了。
    """
    deadline = StreamDeadline(opened_at=clock())
    skipped: list[object] = []
    while True:
        value, deadline = _next_event(pump, deadline, policy, clock)
        if value is _END:
            raise StreamEmptyError(
                "上游一条内容都没发就关流了" if not skipped else "上游只发了非内容块就关流了"
            )
        if has_text(value):
            return StreamHandoff(
                first_chunk=value, skipped=tuple(skipped), deadline=deadline, pump=pump
            )
        skipped.append(value)


def drain(
    handoff: StreamHandoff,
    *,
    policy: TimeoutPolicy,
    clock: Callable[[], float] = time.monotonic,
) -> Iterator[object]:
    """交出首字之后剩下的块。

    这里的失败**不可重试**（已经吐过内容了，见 `policy.is_retryable`）。本函数只把异常抛出去，
    不做收尾也不做结算：结算要用的 model / attempt 在 `llm/chat.py` 的循环里，那也正是
    `settle_stream_failure` 的唯一调用点。

    调用方必须在自己的 `finally` 里 `handoff.pump.abandon()`。生成器被提前丢掉时 Python 只保证
    `GeneratorExit` 会送到**下一次**恢复它的地方，而没人恢复就什么都不会发生。
    """
    deadline = handoff.deadline
    while True:
        value, deadline = _next_event(handoff.pump, deadline, policy, clock)
        if value is _END:
            return
        yield value


def _next_event(
    pump: EventPump,
    deadline: StreamDeadline,
    policy: TimeoutPolicy,
    clock: Callable[[], float],
) -> tuple[object, StreamDeadline]:
    """等一个上游事件，并把超时判定串在等待之前。

    判定排在 `wait` 之前、`wait` 的阻塞时长又由 `wait_budget` 算出，两者合起来保证「泵等到的
    那一刻仍然在预算内」：不可能出现「等了 30 秒才发现预算只有 15 秒」这种形状，因为那 30 秒
    在 `wait_budget` 里就被截成了 15 秒，剩下的 15 秒由下一圈的 `judge_deadline` 判死。
    """
    while True:
        now = clock()
        fault = judge_deadline(deadline, now, policy)
        if fault is not None:
            raise fault
        try:
            event = pump.wait(wait_budget(deadline, now, policy))
        except queue.Empty:
            continue
        if isinstance(event, DoneEvent):
            return _END, deadline
        if isinstance(event, FaultEvent):
            raise event.error
        return event.value, deadline.with_chunk(clock())


__all__ = [
    "ChunkEvent",
    "DoneEvent",
    "EventPump",
    "FaultEvent",
    "StreamDeadline",
    "StreamHandoff",
    "ThreadPump",
    "drain",
    "judge_deadline",
    "open_stream",
    "wait_budget",
]
