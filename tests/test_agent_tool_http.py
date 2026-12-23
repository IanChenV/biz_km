"""一枚工具接**真 HTTP 通路**：`ExpenseTool` + 一台本机 socket，否证「Mock 之外跑不通」。

为什么要有这一档（`resume/project-roadmap.md` 任务 4 §9 第二条）：格 28 那张 20 题基线全部跑在
`tools/mock.py` 的两个内存网关上，于是「三枚工具真的接得上外部系统吗」在替身级证据里**根本没有
被问过**——所有失败注入都是 `FaultGateway` 自己抛的 Python 异常，一次真 socket 都没握过。
「取数那一跳由 `call_upstream` 包住，真报销系统抛出的异常不属于我们的异常族」这句话写在
`tools/expense.py` 的模块 docstring 里，而它此前只有**构造出来的**异常作证。

**本文件不改任何生产签名**，这正是它要说的那件事：`ExpenseGateway` 是 `runtime_checkable` 的
结构性协议（docstring 原话「真网关不必 import 本模块就能接……它也成一份写给接入方的说明」），
`ExpenseTool.__init__` 收 `gateway`。所以「接一个真上游」的既有形状就是**再写一个类**，
不需要在 `assembly.py` 上开第二处真值（那格的裁决见 `services/agent/assembly.py` 的
「为什么缝开在这里而不是让探针装配完再换 registry」）。

射程边界，三条都要跟着说，否则这一档会被读成它没证的东西：
1. **不经 `build_agent_nodes`**：节点装配体由本文件自己拼（与 `tests/test_agent_nodes.py` 同一
   形状），因此 `Settings` → 那一份构造参数表的接线**不在这里验**，它仍由
   `tests/test_api_agent.py` 的 AST 锚钉着。
2. **不经 `api/chat.py`**：没有 HTTP 入口、没有真身份、没有真会话，故它不是任何
   `*_server.py` 档的读数。
3. **不是那 20 题的基线**：真上游需要 `DASHSCOPE_API_KEY`，而这里的服务端是本机起的假报销系统——
   量的是**我方那一跳**（socket → 网关 → `call_upstream` → 信封 → 节点折码），不是外部系统。

这一档跑在默认门禁里（`make test` 就跑到，不要 `RUN_INTEGRATION`、不要容器、不要凭据），
先例是 `tests/test_mcp_stdio.py`：判据是「起的是本机进程而不是外部服务」
（见 `.claude/rules/agent-07.md`「这一档跑在默认门禁里」）。**同样因此不得叫 `*_server.py`**——
那个后缀是 `tests/server_gate.py` 的门控在册欠账判据。只打 `127.0.0.1`，端口由内核挑（bind 0）。
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote
from urllib.request import ProxyHandler, build_opener

import pytest

from kb.llm.call import CallChain
from kb.llm.policy import RetryPolicy, TimeoutPolicy
from kb.llm.toolcall import ToolCall
from kb.services.agent.context import ActorContext
from kb.services.agent.nodes import AgentNodes
from kb.services.agent.state import AgentState
from kb.services.agent.tool import ToolExecutionError, ToolRegistry
from kb.services.agent.tools.expense import (
    MARK_NO_LEDGER,
    ExpenseGateway,
    ExpenseLimits,
    ExpenseLine,
    ExpenseSnapshot,
    ExpenseTool,
)
from kb.services.agent.tools.period import Period
from kb.services.generation.outcome import GenerationCode
from kb.services.retrieval.principals import PrincipalView
from stubs import ChatStub, DecisionStub

#: 只在**这台假报销系统**里出现的类别名。Mock 的演示数据里没有它，于是「答案里出现了实测差旅」
#: 就是「数据真从 socket 来」的读数，而不是一句看起来像的断言。
_SENTINEL_CATEGORY = "实测差旅"
_SENTINEL_LIMIT_CENTS = 300_000
_SENTINEL_AMOUNT_CENTS = 420_000
#: 慢但成功的那一档：够长，让 `elapsed_ms` 不可能是 0；够短，不会拖慢门禁。
_SLOW_SECONDS = 0.35
#: 服务端固定的月份（与工具的注入钟同一个数）：`current` 必须在**工具内**被翻译成它再上路。
_RESOLVED_PERIOD = "2026-12"


def _ledger_body(period: str) -> dict[str, Any]:
    """假报销系统的载荷：一笔超标的台账 + 它的限额，同一批返回（定案「同批」由协议保证）。"""
    return {
        "period": period,
        "simulated": False,
        "lines": [{"category": _SENTINEL_CATEGORY, "amount_cents": _SENTINEL_AMOUNT_CENTS}],
        "limits": {_SENTINEL_CATEGORY: _SENTINEL_LIMIT_CENTS},
    }


class _LedgerHandler(BaseHTTPRequestHandler):
    """四条路由：`/ledger`（正常）、`/ledger/slow`（慢但 200）、`/ledger/error`（500）、
    `/ledger/empty`（真回了空台账）。

    最后一条是**陪衬**但不可省：「台账为空 ≠ 合规」与「网关挂了」必须长得不一样，
    而只有把两种形状**都真跑一遍**才分得开——只跑死掉那一档，等于用一次失败证明失败不是空。
    """

    server: _LedgerServer

    def do_GET(self) -> None:  # 命名由 http.server 定，不是我方口径
        route, _, query = self.path.partition("?")
        self.server.hits.append((route, parse_qs(query)))
        if route == "/ledger/error":
            # 不用 `send_error`：它把 reason 短语按 latin-1 编码，中文那句会在 handler 里抛
            # `UnicodeEncodeError`，客户端拿到的就成了「连接被中断」而不是「上游回了 500」——
            # 那会把本文件要量的两档失败折成一档（规矩 10：该分开的两个成因不许互相顶替）。
            self.send_response(500, "ledger unavailable")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if route == "/ledger/slow":
            time.sleep(_SLOW_SECONDS)
        body = (
            {"period": self._period(query), "simulated": False, "lines": [], "limits": {}}
            if route == "/ledger/empty"
            else _ledger_body(self._period(query))
        )
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _period(self, query: str) -> str:
        """回显**请求里带来的**月份：让用例能断「上路的是解析后的具体月份而不是哨件」。"""
        return parse_qs(query).get("period", [""])[0]

    def log_message(self, *args: Any) -> None:
        """测试里不要 http.server 的访问日志——它会盖掉 pytest 的输出且不含任何被测事实。"""


class _LedgerServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self) -> None:
        self.hits: list[tuple[str, dict[str, list[str]]]] = []
        super().__init__(("127.0.0.1", 0), _LedgerHandler)


@dataclass
class _Ledger:
    """一台活着的服务端：URL 与它收到过的请求。"""

    base_url: str
    hits: list[tuple[str, dict[str, list[str]]]] = field(default_factory=list)


@dataclass
class _Sink:
    """只接 `add_all` / `flush` 的假 Session（同 `tests/test_agent_nodes.py` 那一枚的口径）。"""

    rows: list[Any] = field(default_factory=list)
    flushes: int = 0

    def add_all(self, rows: Any) -> None:
        self.rows.extend(rows)

    def flush(self) -> None:
        self.flushes += 1


class HttpExpenseGateway:
    """报销系统那一半的**真 HTTP 实现**：只实现协议声明的那一个方法。

    刻意不 import `tools/mock.py`，也不接 `fault`——本文件的存在就是要回答「Mock 之外跑得通吗」。
    失败一律**让它抛**（`HTTPError` / `URLError` / 解码期的 `ValueError`）：翻译是
    `tools/upstream.py:call_upstream` 的活，网关自吞异常就等于把「上游挂了」洗成「上游说没有」。

    **`ProxyHandler({})` 是这一档能叫「真 socket」的前提**（本机现量）：macOS 的系统代理在场时
    `urlopen` 默认走 `getproxies()`，于是连 `127.0.0.1` 的一个**没人听的端口**都拿得到
    「503 Service Unavailable」——那是代理的回话，不是我方那根 socket 的回话。绕开它之后，
    同一发才是 `URLError(ConnectionRefusedError)`，也就是「连接被拒」那一档真正在生产里的形状。
    """

    def __init__(self, base_url: str, *, route: str = "/ledger", timeout: float = 5.0) -> None:
        self._url = f"{base_url}{route}"
        self._timeout = timeout
        self._opener = build_opener(ProxyHandler({}))

    def fetch(self, period: Period, actor: ActorContext) -> ExpenseSnapshot:
        del actor  # 身份只用来由调用方落审计，这一跳的取数与主体无关（真系统会带 token，另说）
        url = f"{self._url}?period={quote(period.as_string())}"
        # 只打本机 127.0.0.1，且不经任何代理（见类 docstring）
        with self._opener.open(url, timeout=self._timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
        return _decode(period, payload)


def _decode(period: Period, payload: Any) -> ExpenseSnapshot:
    """边界上验形状：回显的月份不对、`simulated` 不是布尔、金额不是整数，一律当场拒。

    这三条不是防御性装饰：`simulated` 放过非布尔会让真网关永远带着 `business_data_simulated`
    （定案 11 的原话），而月份不校验则「工具把 `current` 直接发给了上游」这件事在响应上看不见。
    """
    if not isinstance(payload, dict):
        raise ValueError(f"报销系统回的不是对象：{type(payload).__name__}")
    echoed = payload.get("period")
    if echoed != period.as_string():
        raise ValueError(f"报销系统把月份读成了 {echoed!r}，我们要的是 {period.as_string()!r}")
    simulated = payload.get("simulated")
    if not isinstance(simulated, bool):
        raise ValueError(f"simulated 必须是布尔，实得 {type(simulated).__name__}")
    lines = payload.get("lines") or ()
    limits = payload.get("limits") or {}
    return ExpenseSnapshot(
        lines=tuple(ExpenseLine(row["category"], row["amount_cents"]) for row in lines),
        limits=ExpenseLimits(limits_cents=dict(limits)),
        simulated=simulated,
    )


@pytest.fixture()
def ledger() -> Iterator[_Ledger]:
    """一台只活在本发用例里的假报销系统（内核挑端口，只绑 127.0.0.1）。"""
    with _serving() as serving:
        yield serving


def _tool(gateway: HttpExpenseGateway) -> ExpenseTool:
    """注入钟固定到 `_RESOLVED_PERIOD` 这一格里，于是「本月」在每次跑动里都是同一个具体月份。"""
    return ExpenseTool(
        gateway=gateway,
        max_chars=4_000,
        clock=lambda: datetime(2026, 12, 15, 12, 0, tzinfo=UTC),
    )


def _actor(session: Any) -> ActorContext:
    return ActorContext(
        tenant_id=1,
        actor_user_id=7,
        principal_view=PrincipalView(user_id=7, refs=("user:7",), dept_ids=(), label_ids=()),
        request_id="req-http-tool",
        session=session,
    )


def _nodes(tool: ExpenseTool, **overrides: Any) -> AgentNodes:
    """最小装配体：预算给足，只让「真 socket」这一件事是变量。

    形状抄 `tests/test_agent_nodes.py::_nodes`，除一处：那里的钟恒 0（让每条用例只动自己那一个闸），
    这里给**真钟**——本文件要量的正是「耗时是从 socket 上量出来的」那一格。
    """
    values: dict[str, Any] = {
        "registry": ToolRegistry([tool]),
        "actor": _actor(_Sink()),
        "decision_client": DecisionStub([]),
        "decision_chain": CallChain(("decision",)),
        "generation_chain": CallChain(("answer",)),
        "chat": ChatStub({}),
        "retry": RetryPolicy(max_attempts=1, backoff_base_ms=1, backoff_cap_ms=1),
        "tool_retry": RetryPolicy(max_attempts=1, backoff_base_ms=1, backoff_cap_ms=1),
        "timeout": TimeoutPolicy(1.0, 1.0, 1.0, 10.0),
        "token_budget": 100_000,
        "max_tool_calls": 3,
        "max_steps": 14,
        "facts_max_chars": 4_000,
        "budget_seconds": 600.0,
        "tool_timeout_seconds": 30.0,
        # 这里给**真钟**而不是恒 0：本文件要量的正是「耗时是从 socket 上量出来的」那一格
        "clock": time.monotonic,
        "sleeper": lambda _seconds: None,
        "rng": lambda: 0.0,
    }
    values.update(overrides)
    return AgentNodes(**values)


def _state(**overrides: Any) -> AgentState:
    """`started_at` 必须是**这把单调钟的现在**，不能像 `tests/test_agent_nodes.py` 那样取 0.0。

    那边的节点 `clock` 恒 0（让每条用例只动自己那一个闸），两边凑得上；这里一旦换成真钟，
    `deadline = 0.0 + 600.0` 就成了「开机第十分钟」——任何跑了几分钟的机器上它都在过去，
    于是第五道墙钟闸先咬人，`tool_timed_out` 出现在一条本该证明「跑通了」的用例里。
    这正是混用两把钟的形状，现量于本文件第一次跑动。
    """
    values: dict[str, Any] = {
        "question": "我这个月报销超标了吗",
        "started_at": time.monotonic(),
        "budget_seconds": 600.0,
    }
    values.update(overrides)
    return AgentState(**values)


# ------------------------------------------------------- 1. 跑通：数据真从 socket 来


def test_the_production_tool_reads_a_real_socket(ledger: _Ledger) -> None:
    """`ExpenseTool.run` 一字未改，换掉网关就吃到了一次真 HTTP 的台账。

    断的是**内容**而不是「没抛异常」：类别名是这台假系统独有的，金额是它写的，
    而超标结论是我方纯函数拿这两个数算出来的——三段在同一条 model_text 里同时在场，
    才说明数据过了 socket 又没被中途换成演示数据。
    """
    result = _tool(HttpExpenseGateway(ledger.base_url)).run(
        {"period": _RESOLVED_PERIOD}, _actor(_Sink())
    )

    assert _SENTINEL_CATEGORY in result.model_text
    assert "4200" in result.model_text  # format_cents(420000)：金额是从 wire 上来的
    assert len(ledger.hits) == 1
    assert result.facts  # 结构化事实非空，否则 ⑤ 的 facts 闸拿到的是一份空账


def test_a_real_gateway_drops_the_simulated_code(ledger: _Ledger) -> None:
    """定案 11 的第一次真跑：真网关回 `simulated=False`，降级码**自然消失**，没人需要改注释。

    这条是「演示数据住 src 且自带运行时读数」那格的闭环面：码由数据源自声明，所以它出现的
    唯一条件是源说它是假的。顺带钉住协议的结构性——`isinstance` 不 import `mock.py` 也成立，
    否则「真网关不必 import 本模块就能接」只是一句 docstring。
    """
    gateway = HttpExpenseGateway(ledger.base_url)

    result = _tool(gateway).run({"period": _RESOLVED_PERIOD}, _actor(_Sink()))

    # 协议的结构性：`runtime_checkable` 的 `isinstance` 成立，且这一枚类**没 import 过 mock**
    # （`tools/expense.py` 那句「真网关不必 import 本模块就能接」此前只是 docstring）
    assert isinstance(gateway, ExpenseGateway)

    assert GenerationCode.BUSINESS_DATA_SIMULATED.value not in result.codes
    assert result.codes == ()  # 没截断、没降级：一条干净的工具结果长这样


def test_the_wire_carries_the_resolved_month_not_the_sentinel(ledger: _Ledger) -> None:
    """`current` 在工具内被注入钟翻译成 `2026-12` 才上路，网关第二次看到的也是具体月份。

    定案 12 说过「网关不该再看墙上时钟」，而这条只能从**服务端的收到值**上验——
    替身网关里两侧读的是同一个 Python 对象，永远分不出「翻译发生在哪一层」。
    """
    _tool(HttpExpenseGateway(ledger.base_url)).run({"period": "current"}, _actor(_Sink()))

    route, query = ledger.hits[0]
    assert route == "/ledger"
    assert query == {"period": [_RESOLVED_PERIOD]}


def test_the_node_backfills_a_real_ledger_row(ledger: _Ledger) -> None:
    """整条派发链：节点 → `run_one` → 信封 → `ResolvedTool.call` → 真 socket → 回灌 + 审计。

    这一发把「工具能跑」升成「图里那一格能跑」：五个产出各断一次（回灌的 tool 消息、
    facts、轨迹 ok、额度 +1、审计落一行），漏任何一个都是静默的——尤其是回灌：
    少一条就是下一发请求 400（R6）。
    """
    sink = _Sink()
    nodes = _nodes(_tool(HttpExpenseGateway(ledger.base_url)), actor=_actor(sink))
    call = ToolCall(call_id="c1", name="expense_report", arguments={"period": _RESOLVED_PERIOD})

    increment = nodes.tools(_state(pending=(call,)))

    assert [message.tool_call_id for message in increment["messages"]] == ["c1"]
    assert _SENTINEL_CATEGORY in increment["messages"][0].content
    assert increment["trace"][0].ok is True
    assert increment["tool_calls_used"] == 1
    assert increment["codes"] == ()
    assert any(_SENTINEL_CATEGORY in line for line in increment["facts"])
    assert len(sink.rows) == 1  # 一次问答一行工具轨迹（`audit_log` 的第一个生产者）
    assert sink.flushes == 1


# ------------------------------------------------ 2. 跑挂：失败落在哪一档、变成什么码


def test_an_upstream_500_becomes_a_tool_failure_not_a_500(ledger: _Ledger) -> None:
    """真 HTTP 500 → `ToolExecutionError`（502 一族）→ 节点折 `tool_unavailable`，**且仍回灌**。

    这是 `call_upstream` 那句「真报销系统抛出的异常不属于我们的异常族」第一次由真异常作证。
    两个方向都要钉：裸穿出去会由 `core/errors.py`（只映射 `AppError`）变成用户侧 500；
    而回灌少了那一条，下一发请求直接 400，看起来像模型抽风。
    `detail` 里只允许出现异常类名——上游原文（含 URL 与端口）不进响应面。
    """
    gateway = HttpExpenseGateway(ledger.base_url, route="/ledger/error")

    with pytest.raises(ToolExecutionError) as caught:
        _tool(gateway).run({"period": _RESOLVED_PERIOD}, _actor(_Sink()))

    # detail 只有异常类名，没有 `str(exc)`（上游原文不进响应面，`upstream.py` 口径 3）
    assert caught.value.detail == {"tool": "expense_report", "cause": "HTTPError"}
    assert isinstance(caught.value.__cause__, HTTPError)

    nodes = _nodes(_tool(gateway))
    call = ToolCall(call_id="c1", name="expense_report", arguments={"period": _RESOLVED_PERIOD})
    increment = nodes.tools(_state(pending=(call,)))

    assert GenerationCode.TOOL_UNAVAILABLE.value in increment["codes"]
    assert increment["trace"][0].ok is False
    assert increment["tool_calls_used"] == 1  # 上游真被捶过，额度照计
    assert [message.tool_call_id for message in increment["messages"]] == ["c1"]


def test_a_dead_port_is_a_failure_not_an_empty_ledger() -> None:
    """连接被拒（端口没人听）与「上游真回了空台账」在账上必须分得开。

    两条断言是一对：前一条量「网关挂了」→ `tool_unavailable` 且**没有**「无台账」那一行；
    后一条量「真的没报销」→ 有「无台账」那一行且**没有** `tool_unavailable`。
    只跑前一条的话，「遍历空集合然后宣布都没问题」那一格照样没被挡——两种坏法各自都能过。
    """
    with _dead_url() as dead_url:
        refused = HttpExpenseGateway(dead_url)
        with pytest.raises(ToolExecutionError) as caught:
            _tool(refused).run({"period": _RESOLVED_PERIOD}, _actor(_Sink()))
        assert isinstance(caught.value.__cause__, URLError)
        assert caught.value.detail["cause"] == "URLError"

    with _serving() as alive:
        empty = _tool(HttpExpenseGateway(alive.base_url, route="/ledger/empty")).run(
            {"period": _RESOLVED_PERIOD}, _actor(_Sink())
        )

    assert GenerationCode.TOOL_UNAVAILABLE.value not in empty.codes
    assert any(MARK_NO_LEDGER in line for line in empty.facts)
    assert empty.codes == ()  # 空台账本身不是降级：它是一次成功的、内容为空的查询


# ------------------------------------------- 3. 时钟：第五道闸与「慢但成功」不被写成超时


def test_the_wall_clock_gate_touches_the_socket_zero_times(ledger: _Ledger) -> None:
    """整轮 deadline 已过：`tool_timed_out`、不计额度，而**服务端一次都没被打**。

    最后那一句是这一发存在的全部理由。`test_agent_reflow.py` 那族用替身钟证第五道闸的语义，
    而替身钟下「有没有真发出去」只能断我方自己的旗标（`entered`）；只有真 socket 能把
    「我们没捶一个已经超载的上游」证到对端。

    `started_at` 取「十秒前」配 1 秒预算，于是 deadline 落在**九秒前**——不靠 sleep、不靠机器
    快慢，任何跑动里它都早已过点。
    """
    nodes = _nodes(_tool(HttpExpenseGateway(ledger.base_url)))
    call = ToolCall(call_id="c1", name="expense_report", arguments={"period": _RESOLVED_PERIOD})
    stale = _state(pending=(call,), started_at=time.monotonic() - 10.0, budget_seconds=1.0)

    increment = nodes.tools(stale)

    assert GenerationCode.TOOL_TIMED_OUT.value in increment["codes"]
    assert increment["tool_calls_used"] == 0
    assert ledger.hits == []


def test_a_slow_but_successful_hop_keeps_real_elapsed_ms(ledger: _Ledger) -> None:
    """慢（0.35s）但成功的调用：归因是**成功**，且轨迹上的耗时是真量出来的非零数。

    两半都承重：前半挡「到点就判死」被写成「只要慢就折超时码」——单次慢请求在 30s 上界内
    不该有任何降级码；后半挡 `elapsed_ms` 恒 0（恒 0 的耗时读数会让看板上「工具变快了」
    与「我们根本没测」长得一模一样）。
    """
    nodes = _nodes(
        _tool(HttpExpenseGateway(ledger.base_url, route="/ledger/slow")),
        tool_timeout_seconds=30.0,
    )
    call = ToolCall(call_id="c1", name="expense_report", arguments={"period": _RESOLVED_PERIOD})

    increment = nodes.tools(_state(pending=(call,), started_at=time.monotonic()))
    trace = increment["trace"][0]

    assert trace.ok is True
    assert trace.elapsed_ms >= int(_SLOW_SECONDS * 1000 * 0.5)
    assert GenerationCode.TOOL_TIMED_OUT.value not in increment["codes"]
    assert GenerationCode.TOOL_UNAVAILABLE.value not in increment["codes"]


# ----------------------------------------------------------- 本机服务的两个入口


@contextmanager
def _serving() -> Iterator[_Ledger]:
    """不用 fixture 的那一档：用例要在**同一发里**开两台（一台死、一台活）以便对照。"""
    server = _LedgerServer()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield _Ledger(base_url=f"http://127.0.0.1:{server.server_address[1]}", hits=server.hits)
    finally:
        server.shutdown()
        thread.join(timeout=5.0)
        server.server_close()


@contextmanager
def _dead_url() -> Iterator[str]:
    """一个**刚关掉的**端口：bind 0 让内核挑，随即关闭，于是下一台客户端只会撞上连接被拒。"""
    server = _LedgerServer()
    port = server.server_address[1]
    server.server_close()
    yield f"http://127.0.0.1:{port}"
