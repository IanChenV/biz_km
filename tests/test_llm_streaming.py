"""流式判时：判据（纯函数）与泵（线程）分开测，线程只测结构事实。

三段，各测各的：

1. `judge_deadline` / `wait_budget` 按注入时钟穷举——零线程、零墙钟、可枚举。
2. `open_stream` / `drain` 走脚本化的假泵，把「上游在什么时候说什么」变成确定的剧本。
3. `ThreadPump` 只断 daemon、每条出口关一次、弃流不 join、弃流与慢读者两种情况下都不越界
   消费上游（背压）。

**没有一条用例断墙钟时长**（`assert elapsed < 1` 这类）：那在慢机器上偶发红，而它想表达的
事——「一次阻塞的 `next()` 不再决定本层的返回时机」——由结构事实加代码本身钉住。
假泵的唤醒次数是**封顶**的：判据与等待一旦失配，循环会原地空转，那在 pytest 里表现为挂死
而不是红；封顶把它变成一条带话的红（见 `BlockedPump`）。
"""

from __future__ import annotations

import ast
import queue
import threading
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

import pytest

from kb.llm import streaming
from kb.llm.classify import classify_exception
from kb.llm.policy import (
    FailureKind,
    FirstTokenTimeoutError,
    StreamEmptyError,
    StreamStalledError,
    TimeoutPolicy,
)
from kb.llm.streaming import (
    PUMP_PUT_TICK_SECONDS,
    PUMP_QUEUE_SIZE,
    PUMP_THREAD_NAME,
    ChunkEvent,
    DoneEvent,
    FaultEvent,
    StreamDeadline,
    StreamHandoff,
    ThreadPump,
    drain,
    judge_deadline,
    open_stream,
    wait_budget,
)

#: 首字 15 / 块间隔 10 / 整段 45：三段互不相同，才分得出「哪一段先到期」。
POLICY = TimeoutPolicy(
    connect_seconds=3.0,
    first_token_seconds=15.0,
    inter_chunk_seconds=10.0,
    total_budget_seconds=45.0,
)

#: 真线程用例里 join / wait 的上限。取宽：它只在「泵已经坏了」的时候被等满。
JOIN_SECONDS = 5.0

#: 假泵最多被唤醒几次。超过就是判据与等待失配（见 `BlockedPump`）。
MAX_WAKES = 8


@dataclass(frozen=True)
class _Chunk:
    """上游一块的最小形状。`usage` 只用来证明「非内容块」也能被带回去。"""

    content: str = ""
    usage: dict[str, int] | None = None


def _has_text(chunk: object) -> bool:
    """「首字」的判据由调用方给：本层不知道块长什么样，所以这条判据在测试里也只有一份。"""
    return bool(getattr(chunk, "content", ""))


class ScriptPump:
    """按剧本喂事件的假泵。剧本空了就等价于「上游还没说话」（`queue.Empty`）。"""

    def __init__(self, script: Sequence[ChunkEvent | DoneEvent | FaultEvent]) -> None:
        self._script = list(script)
        self.timeouts: list[float] = []
        self.abandoned = False

    def wait(self, timeout: float) -> ChunkEvent | DoneEvent | FaultEvent:
        self.timeouts.append(timeout)
        if not self._script:
            raise queue.Empty
        return self._script.pop(0)

    def abandon(self) -> None:
        self.abandoned = True


class SteppingClock:
    """只在被显式推进时走的假时钟。"""

    def __init__(self, at: float = 0.0) -> None:
        self.now = at

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class BlockedPump:
    """永远拿不出事件的泵，并把每次 `wait` 折成「时钟正好走了 timeout 那么多」。

    这正是真线程里那一次阻塞读的形状，于是「等待会不会自己走到判死」变成一条可数的循环。
    唤醒次数封顶：判据若用严格大于而等待恰好停在阈值上，循环就是 0 秒空转——那在 pytest 里
    是挂死而不是红，封顶让它变成一条说清失配位置的断言。
    """

    def __init__(self, clock: SteppingClock) -> None:
        self._clock = clock
        self.timeouts: list[float] = []

    def wait(self, timeout: float) -> ChunkEvent | DoneEvent | FaultEvent:
        self.timeouts.append(timeout)
        if len(self.timeouts) > MAX_WAKES:
            raise AssertionError(f"泵在空转：等待没有推进到判定点，timeouts={self.timeouts}")
        self._clock.advance(timeout)
        raise queue.Empty

    def abandon(self) -> None: ...


class PunctualPump:
    """每 `period` 秒给一块——块间隔永远不超，用来验整段预算是不是最后一道闸。

    只推进 `min(timeout, period)`：那正是「上游每 5 秒说一句」的意思，若按 `timeout` 整段推进
    就会一步跳到总预算上，用例变成同义反复。
    """

    def __init__(self, clock: SteppingClock, period: float = 5.0) -> None:
        self._clock = clock
        self._period = period
        self.timeouts: list[float] = []

    def wait(self, timeout: float) -> ChunkEvent | DoneEvent | FaultEvent:
        self.timeouts.append(timeout)
        self._clock.advance(min(timeout, self._period))
        return ChunkEvent(_Chunk("又一句"))

    def abandon(self) -> None: ...


# --- StreamDeadline：把「吐过字没有」收敛成一个真值来源 -----------------------------


def test_a_deadline_must_record_the_first_and_last_chunk_together() -> None:
    """「有没有吐过字」只由 `first_chunk_at is None` 表达。

    放过半套时点，`judge_deadline` 就会在同一段挂起上时而走首字分支、时而走块间隔分支，
    表现是同一个故障报出两种 kind，排障时指向两个不同的旋钮。
    """
    with pytest.raises(ValueError, match="同时有或同时没有"):
        StreamDeadline(opened_at=0.0, last_chunk_at=1.0)


def test_a_deadline_may_not_move_the_last_chunk_before_the_first() -> None:
    with pytest.raises(ValueError, match="不能早于"):
        StreamDeadline(opened_at=0.0, first_chunk_at=2.0, last_chunk_at=1.0)


def test_recording_a_chunk_returns_a_new_deadline_and_pins_the_first_one() -> None:
    """不可变，且首块时刻只记一次。

    覆盖掉 `first_chunk_at` 就等于每来一块都重置首字计时，那条预算永远不会到期。
    """
    opened = StreamDeadline(opened_at=0.0)
    first = opened.with_chunk(1.0)
    second = first.with_chunk(9.0)

    assert opened.last_chunk_at is None
    assert first.first_chunk_at == 1.0
    assert second.first_chunk_at == 1.0
    assert second.last_chunk_at == 9.0


# --- judge_deadline：四段预算穷举 --------------------------------------------------


def test_judge_reports_nothing_while_every_budget_still_holds() -> None:
    assert judge_deadline(StreamDeadline(opened_at=0.0), 14.9, POLICY) is None
    assert judge_deadline(StreamDeadline(0.0, 1.0, 5.0), 14.9, POLICY) is None


def test_the_fault_lands_exactly_on_the_boundary() -> None:
    """比较符是 `>=`：`wait_budget` 给出的正是「到判定点还有多久」，等完那一刻必须判死。

    改成严格大于，「恰好等到阈值」就成了判不出故障也没有剩余可等的死角。
    """
    assert judge_deadline(StreamDeadline(opened_at=0.0), 14.9, POLICY) is None
    on_boundary = judge_deadline(StreamDeadline(opened_at=0.0), 15.0, POLICY)
    assert isinstance(on_boundary, FirstTokenTimeoutError)


def test_the_two_timeout_branches_are_not_interchangeable() -> None:
    """变异复验：把「没吐过字」与「吐过字」两条分支对调，这两句必须同时炸。"""
    fresh = StreamDeadline(opened_at=0.0)
    started = StreamDeadline(opened_at=0.0, first_chunk_at=1.0, last_chunk_at=5.0)

    assert isinstance(judge_deadline(fresh, 20.0, POLICY), FirstTokenTimeoutError)
    assert isinstance(judge_deadline(started, 20.0, POLICY), StreamStalledError)


def test_the_total_budget_stops_a_stream_that_never_misses_a_chunk() -> None:
    """整段预算是最后一道闸：每块都准时到，也必须被掐掉。

    这一支**没有别的分支能兜住它**——首字早来了、块间隔永远没超。删掉它或挪到最后判，
    表现是一条永不结束的答案：用户侧是转圈，费用侧是 token 一直烧，两边都不报错。
    """
    fault = judge_deadline(StreamDeadline(0.0, 1.0, 44.0), 45.0, POLICY)
    assert isinstance(fault, StreamStalledError)
    assert "整段" in str(fault)


def test_a_total_budget_overrun_before_any_text_names_the_right_knob() -> None:
    """整段超了而一个字都没吐：kind 折进首字超时，但文案必须点名整段预算。

    两者 kind 相同，所以文案是唯一可见差异——它决定运维去改 `llm_total_budget_seconds`
    还是 `llm_first_token_timeout_seconds`。报错了旋钮就白改一轮。
    """
    overrun = judge_deadline(StreamDeadline(opened_at=0.0), 60.0, POLICY)
    assert isinstance(overrun, FirstTokenTimeoutError)
    assert overrun.kind is FailureKind.FIRST_TOKEN_TIMEOUT
    assert "整段" in str(overrun)

    slow_first = judge_deadline(StreamDeadline(opened_at=0.0), 16.0, POLICY)
    assert slow_first is not None
    assert "整段" not in str(slow_first)


def test_the_faults_this_module_raises_reach_the_single_classifier() -> None:
    """本模块是 `StreamFailureError` 那三支的唯一生产者：发出去的异常必须被唯一分类点认得。

    分类表漏掉一个子类的表现是 `UNKNOWN`——既不进熔断桶也不重试，日志里看不出是漏配。
    「携带 kind」那一族另有第三个生产者（`tool_attempt.py` 的 `ToolTimeoutError`），它**不在**
    这里：它不是流式过程，靠的是同一个基类入口（见 `test_llm_classify.py` 那一节的标题）。
    """
    assert classify_exception(FirstTokenTimeoutError("x")) is FailureKind.FIRST_TOKEN_TIMEOUT
    assert classify_exception(StreamStalledError("x")) is FailureKind.STREAM_STALLED
    assert classify_exception(StreamEmptyError("x")) is FailureKind.UPSTREAM_ERROR


# --- wait_budget：等待不越过判定 ---------------------------------------------------


def test_the_wait_stops_at_the_sooner_of_the_two_applicable_budgets() -> None:
    assert wait_budget(StreamDeadline(opened_at=0.0), 0.0, POLICY) == 15.0
    assert wait_budget(StreamDeadline(0.0, 1.0, 5.0), 6.0, POLICY) == 9.0


def test_the_total_budget_truncates_a_long_chunk_gap() -> None:
    """块间隔还剩 9 秒而整段只剩 4 秒：等 9 秒就是把答案拖过预算之后才发现。"""
    assert wait_budget(StreamDeadline(0.0, 1.0, 40.0), 41.0, POLICY) == 4.0


def test_an_already_expired_deadline_never_hands_the_queue_a_negative_timeout() -> None:
    """负数在 `Queue.get` 那边等价于「立即 Empty」，那是纯空转，所以兜到 0。"""
    assert wait_budget(StreamDeadline(opened_at=0.0), 100.0, POLICY) == 0.0


def test_the_pump_is_never_asked_to_block_longer_than_the_budget_allows() -> None:
    """每一拍问泵要的等待时长都写在账上，且恰好等于「到下一个判定点」。

    等太长的那一版在脚本泵下全绿（事件都会到），只在「事件不来」的真上游上才现形：
    答案早该被判死，本层还在阻塞。等太短的那一版表现为这里出现一串 0。
    """
    pump = ScriptPump([ChunkEvent(_Chunk("开")), ChunkEvent(_Chunk("答")), DoneEvent()])
    handoff = open_stream(pump=pump, policy=POLICY, has_text=_has_text, clock=lambda: 0.0)
    assert [chunk.content for chunk in drain(handoff, policy=POLICY, clock=lambda: 0.0)] == ["答"]

    assert pump.timeouts == [15.0, 10.0, 10.0]


# --- open_stream / drain：交接语义 -------------------------------------------------


def test_a_chunk_without_text_is_not_the_first_token() -> None:
    """langchain 末尾补的空 chunk 与 usage chunk 都不能当首字，否则首字超时形同虚设。

    正对照在同一条用例里：第二块**有**内容所以被认成首字——否则「跳过了空块」与
    「什么都没收到」长得一样。被跳过的块留在 `skipped` 里，因为计费数只能从那儿取。
    """
    usage_only = ChunkEvent(_Chunk("", usage={"prompt_tokens": 7}))
    pump = ScriptPump([usage_only, ChunkEvent(_Chunk("答案"))])
    handoff = open_stream(pump=pump, policy=POLICY, has_text=_has_text, clock=lambda: 0.0)

    assert handoff.first_chunk == _Chunk("答案")
    assert handoff.skipped == (_Chunk("", usage={"prompt_tokens": 7}),)


def test_a_stream_that_ends_without_any_text_is_reported_empty() -> None:
    """上游一条内容都没发就关流是服务故障，不是「答案很短」。

    kind 复用 `UPSTREAM_ERROR`，于是它未交接、仍可重试；若被存成一条正常答案，
    用户看到的是一个空白气泡而监控上是一次成功。
    """
    pump = ScriptPump([ChunkEvent(_Chunk("")), DoneEvent()])
    with pytest.raises(StreamEmptyError) as info:
        open_stream(pump=pump, policy=POLICY, has_text=_has_text, clock=lambda: 0.0)

    assert info.value.kind is FailureKind.UPSTREAM_ERROR


def test_a_stream_that_ends_without_any_chunk_at_all_is_also_empty() -> None:
    pump = ScriptPump([DoneEvent()])
    with pytest.raises(StreamEmptyError):
        open_stream(pump=pump, policy=POLICY, has_text=_has_text, clock=lambda: 0.0)


def test_the_first_token_window_is_counted_from_when_the_stream_opened() -> None:
    """泵什么都拿不出来时，等待必须自己走到判死，而且一步不多一步不少。

    这条同时钉住两件事：判据与等待的边界咬合（`>=` 对「恰好等到阈值」），以及循环不空转。
    """
    clock = SteppingClock(0.0)
    pump = BlockedPump(clock)

    with pytest.raises(FirstTokenTimeoutError):
        open_stream(pump=pump, policy=POLICY, has_text=_has_text, clock=clock)

    assert pump.timeouts == [POLICY.first_token_seconds]
    assert clock.now == POLICY.first_token_seconds


def test_the_total_budget_is_the_last_gate_even_when_chunks_keep_arriving() -> None:
    """每 5 秒准时来一块的流，块间隔永远不超，也必须在整段预算上用尽时被判死。"""
    clock = SteppingClock(0.0)
    pump = PunctualPump(clock)
    handoff = StreamHandoff(
        first_chunk=_Chunk("开"),
        skipped=(),
        deadline=StreamDeadline(0.0, 0.5, 0.5),
        pump=pump,
    )

    with pytest.raises(StreamStalledError):
        list(drain(handoff, policy=POLICY, clock=clock))

    assert clock.now == POLICY.total_budget_seconds


def test_an_upstream_failure_is_passed_through_untouched() -> None:
    """泵带回的异常原样上抛：分类是 `classify.py` 的活，本层折一次就多一张会漂移的分派表。"""
    boom = RuntimeError("上游断了")
    pump = ScriptPump([ChunkEvent(_Chunk("开")), FaultEvent(boom)])
    handoff = open_stream(pump=pump, policy=POLICY, has_text=_has_text, clock=lambda: 0.0)

    with pytest.raises(RuntimeError) as info:
        list(drain(handoff, policy=POLICY, clock=lambda: 0.0))

    assert info.value is boom


def test_a_gap_past_the_inter_chunk_window_raises_a_stream_fault() -> None:
    """已交接之后的卡顿走 `StreamStalledError`：它恒不可重试（`policy.is_retryable`），
    而这条用例只证「本层把它发出来」，不证「谁来收尾」——收尾是 `llm/chat.py` 的活。"""
    clock = SteppingClock(0.0)
    pump = BlockedPump(clock)
    handoff = StreamHandoff(
        first_chunk=_Chunk("开"),
        skipped=(),
        deadline=StreamDeadline(0.0, 0.0, 0.0),
        pump=pump,
    )

    with pytest.raises(StreamStalledError):
        list(drain(handoff, policy=POLICY, clock=clock))

    assert clock.now == POLICY.inter_chunk_seconds


# --- ThreadPump：只测结构事实 -----------------------------------------------------


def test_the_pump_runs_on_a_named_daemon_thread() -> None:
    """daemon=False 的话，一个卡死的上游会让进程退不出去（SIGTERM 之后仍然活着）。

    名字进 thread dump：`Thread-7` 没法归因到「哪一跳模型调用」。
    """
    pump = ThreadPump(iter([_Chunk("甲")]))
    try:
        assert pump.thread.daemon is True
        assert pump.thread.name == PUMP_THREAD_NAME
        assert pump.wait(JOIN_SECONDS) == ChunkEvent(_Chunk("甲"))
    finally:
        pump.abandon()
        pump.thread.join(JOIN_SECONDS)


@pytest.mark.parametrize("exit_path", ["finished", "faulted", "abandoned"])
def test_every_exit_path_closes_the_upstream_exactly_once(exit_path: str) -> None:
    """漏掉一条出口的 close，连接就要漂到 GC 才还池——单机看不出来，线上是连接耗尽。

    断的是「恰好一次」而不是「至少一次」：重复关一个生成器是无害 no-op，而重复关一个真
    HTTP response 会不会二次归还同一个连接取决于客户端实现，不该赌。
    """
    closes: list[int] = []

    def source() -> Iterator[object]:
        try:
            if exit_path == "faulted":
                raise RuntimeError("上游断了")
            if exit_path == "abandoned":
                while True:
                    yield _Chunk("乙")
            yield _Chunk("甲")
        finally:
            closes.append(1)

    pump = ThreadPump(source())
    if exit_path == "abandoned":
        assert isinstance(pump.wait(JOIN_SECONDS), ChunkEvent)
        pump.abandon()
    elif exit_path == "faulted":
        assert isinstance(pump.wait(JOIN_SECONDS), FaultEvent)
    else:
        for _ in range(4):
            if isinstance(pump.wait(JOIN_SECONDS), DoneEvent):
                break
    pump.thread.join(JOIN_SECONDS)

    assert not pump.thread.is_alive()
    assert closes == [1]


def test_abandoning_a_parked_pump_leaves_the_thread_alive_and_the_source_open() -> None:
    """弃流不许杀线程、也不许从消费者这边关上游。

    两条都在此断：线程此刻仍活着（泵还卡在 `gate.wait()` 里，旗标只让它**下一次**收手）；
    以及 `closes == [1]` ——那一次 close 仍归泵线程、仍发生在它脱身之后。
    「从消费者这边把生成器关掉」是这里的第三种错法，会把它炸成泵收不到的异常。
    """
    closes: list[int] = []
    entered, gate = threading.Event(), threading.Event()

    def source() -> Iterator[object]:
        try:
            entered.set()
            gate.wait()
            yield _Chunk("迟来的一块")
        finally:
            closes.append(1)

    pump = ThreadPump(source())
    try:
        assert entered.wait(JOIN_SECONDS), "泵线程没有开始拉取上游"
        pump.abandon()
        assert pump.thread.is_alive(), "abandon 之后线程已不在，说明它等了泵（那就是 join）"
    finally:
        gate.set()
        pump.thread.join(JOIN_SECONDS)

    assert closes == [1]


def test_the_pump_stops_reading_once_the_consumer_walks_away() -> None:
    """队列有界 + 投递看停止旗标：弃流之后不许把整段答案继续读进内存。

    无界队列下这条会红成「拉了几百块」。断言写成上界而不是精确值：泵可能恰好多拉一块
    （那一次 `next()` 已经发出去了），那是合法竞争，不是泄漏。
    """
    pulled: list[int] = []

    def source() -> Iterator[object]:
        for index in range(500):
            pulled.append(index)
            yield _Chunk(str(index))

    pump = ThreadPump(source())
    assert isinstance(pump.wait(JOIN_SECONDS), ChunkEvent)
    pump.abandon()
    pump.thread.join(JOIN_SECONDS)

    assert not pump.thread.is_alive()
    assert len(pulled) < 10, f"弃流之后仍在消费上游，已拉取 {len(pulled)} 块"


def test_a_slow_consumer_applies_backpressure_instead_of_buffering_the_answer() -> None:
    """消费者不读时泵停在投递上：既不丢块，也不把整段答案先攒进内存。

    这一段是 `_offer` 里 `except queue.Full` 那条支路的唯一正面证据。上一条用例断的是
    「弃流之后不再拉」，本条断的是「没弃流、只是读得慢」。形状分两步：先在**消费者一次都没读**
    的时候等泵跑到「拉了两块、第二块投不进去」，再多停一会儿——仍停在两块；然后六块**按序全到**。
    无界队列下第一步就会炸（泵一路读到源耗尽），顺序断言挡住「背压时丢块」。

    稳态观察必须排在任何 `wait` **之前**：读走一块就腾出一个格子，泵前进一格是**正确行为**，
    把它当成越界会写出一条注定红的假断言（本用例的第一版就是这么错的）。

    只有「等泵跑到稳态」那一步读了墙钟，而且是**有界等待 + 不满足就带话红**，不是时长断言：
    它等的是一个必要条件（队列满 ⇒ 泵必然停在投递），不是某个耗时上限。
    """
    pulled: list[int] = []

    def source() -> Iterator[object]:
        for index in range(6):
            pulled.append(index)
            yield _Chunk(str(index))

    pump = ThreadPump(source())
    try:
        parked = PUMP_QUEUE_SIZE + 1
        deadline = time.monotonic() + JOIN_SECONDS
        while len(pulled) < parked and time.monotonic() < deadline:
            time.sleep(PUMP_PUT_TICK_SECONDS / 5)
        assert len(pulled) == parked, f"泵没有停在投递上，已拉取 {len(pulled)} 块"
        time.sleep(2 * PUMP_PUT_TICK_SECONDS)
        assert len(pulled) == parked, "泵越过有界队列的上限继续读上游"

        seen = [pump.wait(JOIN_SECONDS) for _ in range(6)]
        assert [event.value.content for event in seen] == [str(index) for index in range(6)]
        assert isinstance(pump.wait(JOIN_SECONDS), DoneEvent)
    finally:
        pump.abandon()
        pump.thread.join(JOIN_SECONDS)


def test_abandon_sets_a_flag_and_waits_for_nothing() -> None:
    """`abandon` 里不许出现 `join`：那会把消费者拖进泵正卡着的同一次阻塞读。

    按 AST 断而不是按时长断。变异复验实测过墙钟那条路走不通：加了 `join` 的版本在
    `is_alive()` 上照样绿（泵一直卡在源头，join 只是等满超时），唯一分得出两者的信号是耗时，
    而耗时断言在慢机器上偶发红。本仓同形状的先例是 `test_workers_claim.py` 用 AST 数事务配额。
    """
    tree = ast.parse(Path(streaming.__file__ or "").read_text(encoding="utf-8"))
    abandon = next(
        method
        for cls in ast.walk(tree)
        if isinstance(cls, ast.ClassDef) and cls.name == "ThreadPump"
        for method in cls.body
        if isinstance(method, ast.FunctionDef) and method.name == "abandon"
    )
    calls = [
        method.func.attr
        for method in ast.walk(abandon)
        if isinstance(method, ast.Call) and isinstance(method.func, ast.Attribute)
    ]
    reads = {attr.attr for attr in ast.walk(abandon) if isinstance(attr, ast.Attribute)}
    assert "join" not in calls, f"abandon 等了线程：{calls}"
    assert "_stop" in reads, "abandon 没碰停止旗标，那它是什么都没做的空函数"


def test_a_whole_answer_flows_through_the_real_pump() -> None:
    """真线程 + 真墙上钟跑完一整段答案：假泵证语义，这一条证两者接得上。

    预算给得很宽，所以它证的是接线不是判时（判时由前面注入时钟的用例穷举）。
    假泵全绿而真泵跑不通的形状是存在的：`wait` 的返回类型与脚本泵不一致、close 时机不对，
    都只在这里露出来。
    """
    policy = TimeoutPolicy(
        connect_seconds=3.0,
        first_token_seconds=30.0,
        inter_chunk_seconds=30.0,
        total_budget_seconds=60.0,
    )
    pump = ThreadPump(iter([_Chunk("答"), _Chunk("案")]))
    try:
        handoff = open_stream(pump=pump, policy=policy, has_text=_has_text)
        chunks = [handoff.first_chunk, *drain(handoff, policy=policy)]
    finally:
        pump.abandon()
        pump.thread.join(JOIN_SECONDS)

    assert "".join(chunk.content for chunk in chunks) == "答案"
    assert not pump.thread.is_alive()


# --- 层边界 -----------------------------------------------------------------------


def test_streaming_neither_settles_nor_knows_the_vendor() -> None:
    """判时层不 import 执行器，也不 import 供应商 SDK。

    反向依赖 `call.py` 就是把「该不该重试」搬进判时层——它没有 chain / model / attempt，
    只能瞎猜；import 供应商则让 `policy.py` 那条「决策层不碰 SDK」的分工在这里破功。
    按 AST 数，不按子串：本文件的 docstring 里就写着这两个名字。
    """
    source = Path(streaming.__file__ or "").read_text(encoding="utf-8")
    modules: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            modules.add(node.module or "")

    # 正对照：扫描真的看见了 import（一条看不见任何东西的守卫会永远绿）
    assert {"policy", "threading", "queue"} <= modules
    assert "call" not in modules and "kb.llm.call" not in modules
    vendors = {"langchain", "langchain_openai", "openai", "httpx", "httpx2", "dashscope"}
    assert not {name.split(".")[0] for name in modules} & vendors
