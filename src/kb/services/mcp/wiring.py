"""接线层：把「配置里那几台 MCP」变成**一轮问答手里的一批工具**。

`services/agent/mcp.py`（桥）与 `services/mcp/stdio.py`（传输）各自成熟已久，但两侧之间
从来没有那一跳：装配点手里既没有活会话，也没有一台接没接上的账。本模块只补那一跳，
并且刻意只补一跳——它不做发现策略（`stdio.py`）、不做放行判据（桥）、不存结论（`ledger.py`）。
本层有**两个入口而不是一个**：`mcp_turn` 罩住一轮问答（写 `turn` 栏），`probe_mcp_server`
只测一台（写 `probe` 栏）。它们是同一跳的两种**寿命与两种去处**，不是两套判据——
开会话、发现、过桥、算那一行全部走同一个 `_hop`，所以「手点一发测出来的结论」与
「问答里接出来的结论」在算法上不可能分叉。分栏的理由与并栏的代价写在 `ledger.py` 模块头
第 2 条，两入口各自不同的那三点写在 `probe_mcp_server` 的文档串里。

**为什么 `with` 必须罩住整轮而不是只罩住装配**：桥交回的 `McpTool.call` 是
`stdio.py:_bound_call` 那个闭包，绑的就是这条会话。块一退会话即关，此后每次调用都抛
`McpSessionClosedError`（`stage == "closed"`），而它在图上长得和「远端坏了」一模一样。
所以寿命归调用方，本层只负责交出**在这一块里活着**的东西。

**为什么装配点不 import 本模块**（`services/agent/assembly.py` 里没有 `services.mcp`）：
包级方向是 `services.mcp → services.agent`（`stdio.py` import `agent/mcp.py` 的
`DiscoveredMcpTool`），反手 import 就造出一个包级环。因此本层交回的是一个**结果对象**，
拆成两半递进 `build_agent_nodes` 的那一步住在 `api/chat.py`——与「Settings 翻标量住入口」
是同一条 doctrine，不是临时绕路。

失败分派是三档而不是两档，且**任何一档都不让整轮失败**（规矩 10 + 规矩 21）：

- `unreachable`：开会话或 `discover()` 抛 `McpTransportError` 一族。处置人是「查那个 server
  起不起来」，`stage` 留在账上分得开「握手没回」与「`tools/list` 没回」。
- `gate_rejected`：放行的工具过不了注册期闸（桥的硬规矩第 4 条，`ValueError`）。处置人是
  「从 allowlist 里摘掉那一行」——与上一档完全不同轴，所以**并成一档就失去「该动哪个旋钮」**。
- `connected`：接上了。此时 `unused` 那几行是**配置事实而不是故障**（allowlist 写了但远端
  没有那枚工具），本轮因此不发降级码：那一码说的是「这台没接上」，而这里每台都接上了。

第四档 `never_probed` 不在本层——它是读端在账里没有那一台时补的口径（`ledger.py` 模块头）。

**降级码每轮一枚而不是每台一枚**：一次全挂的部署交出 N 枚同名码，会把「改一行配置」这一件事
说成 N 件。分诊信息在账上（按 `server` 一行一台），不在码上。

**时钟由本层读**：`ledger.py` 的口径是「字段全部由写入方算好递进来，本模块不读钟」。所以
`at` 取 `db/models/common.py:utc_now()`（naive UTC，与库里其余列同口径），`elapsed_ms` 取
`monotonic()`——墙钟会被 NTP 往回拨，一次负的耗时比一次不精确的耗时更难查。

**两台以上串行接入，不做并发**：并发开会话要往这一层再塞一个执行器，而一次装配的耗时由
最慢的那台决定、不是由台数相加决定这件事在这里没有读数支撑。串行也让「一次发现 = 一次往返
= 一笔可数的账」在跳数上保持可数（桥的硬规矩第 4 条同款理由）。

**超时不开放为参数**：用的是 `stdio.py` 的 20.0 / 60.0 两枚默认值。理由是归因次序——
`agent_tool_timeout_seconds`（30.0）必须**先于** `call_timeout` 咬人，才会发得出
`tool_timed_out` 这个归因码；在这里再开一个口子就等于允许运维把那个次序写反，
而那件事故在账上读起来像「MCP 慢」。次序由 `tests/test_mcp_stdio.py` 的
`test_the_two_default_timeouts_keep_the_attribution_order` 钉住。
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from contextlib import AbstractContextManager, ExitStack, contextmanager
from dataclasses import dataclass
from time import monotonic
from typing import Any

from kb.core.logging import get_logger
from kb.db.models.common import utc_now
from kb.services.agent.mcp import (
    McpTool,
    allowlist_row_matches,
    allowlist_rows,
    bridge_mcp_tools,
)
from kb.services.generation.outcome import GenerationCode

from .ledger import (
    SOURCE_PROBE,
    SOURCE_TURN,
    VERDICT_CONNECTED,
    VERDICT_GATE_REJECTED,
    VERDICT_UNREACHABLE,
    McpAttempt,
    McpLedger,
    McpSource,
    McpVerdict,
)
from .stdio import McpStdioSession, McpTransportError, StdioServer, _brief, mcp_stdio_session

logger = get_logger(__name__)

__all__ = ["McpTurnResult", "mcp_turn", "probe_mcp_server"]

#: 本轮任一台没接上时交回的那一枚码。**每台一枚**的写法会把一次配置错误说成 N 件事。
_UNAVAILABLE = (GenerationCode.MCP_SERVER_UNAVAILABLE.value,)

_SessionFactory = Callable[[StdioServer], AbstractContextManager[McpStdioSession]]


@dataclass(frozen=True, slots=True)
class McpTurnResult:
    """一轮接线交回的两样：可用的远端工具，以及本轮该带的降级码。

    刻意**不是**裸 tuple：调用方要同时拿走两半，而 `turn.tools, turn.codes = ...` 那种拆法
    让「只取工具、忘了取码」在语法上完全成立——那正是本层最坏的静默（接了却没留痕）。
    """

    tools: tuple[McpTool, ...] = ()
    degraded_codes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class _Hop:
    """一台的结论。`failed` 是「要不要给本轮那枚码」的唯一判据。

    `row` 必填而不是可选：它是**刚记下那一行**的回传，三档失败与成功各有一行，所以
    「构造出一个 `_Hop` 而没有行」在类型上就不成立。探针要它（`probe_mcp_server` 把那一行
    交回端点渲染），`mcp_turn` 不读——从进程级的账里再读一次会把**别人同时测的那一发**
    交回去，与规矩 15 那句「锁挡得住别人同时改，挡不住别人已经改完」同族，
    只是这里的对手是另一发探针而不是另一个事务。
    """

    row: McpAttempt
    tools: tuple[McpTool, ...] = ()
    failed: bool = False


def _row(
    server: str,
    verdict: McpVerdict,
    started: float,
    *,
    discovered: int = 0,
    bridged: int = 0,
    denied: int = 0,
    unused: tuple[str, ...] = (),
    stage: str = "",
) -> McpAttempt:
    """把一条账算成形：时钟在这里读，`ledger.py` 因此始终不读钟。"""
    return McpAttempt(
        server=server,
        verdict=verdict,
        at=utc_now(),
        elapsed_ms=int((monotonic() - started) * 1000),
        discovered=discovered,
        bridged=bridged,
        denied_count=denied,
        unused=unused,
        stage=stage,
    )


def _hop(
    server: StdioServer,
    *,
    allowed: Sequence[str],
    max_chars: int,
    ledger: McpLedger,
    stack: ExitStack,
    session_factory: _SessionFactory,
    source: McpSource,
) -> _Hop:
    """开一台、发现一次、过桥一次，**当场记账**；任何失败只让这一台交回空。

    会话进 `stack` 而不是本地 `with`：一台的失败不得提前关掉前面几台已经开好的会话。

    `source` 是**必填**形参而不给默认值：它是「这一格是谁写的」的坐标，而默认值会让
    探针那一跳在漏传时静默写进问答栏——那正是 `ledger.py` 模块头第 2 条要挡的形状，
    且它没有任何报错形状（两栏都是合法的行）。
    """
    name = server.server
    started = monotonic()
    discovered: Sequence[Any] = ()
    # **按台收窄**：`allowed` 是全局配置值，而桥的 `unused` 是「交进来的那串行里没匹配的」。
    # 不过这一道，两台部署上每一行都会被别台认领走，管理端第五问（哪行 allowlist 没生效）
    # 就整列指错人。不属于本台的行**不会消失**——它由读端按静态事实算（`reads.py`）。
    rows = tuple(row for row in allowlist_rows(allowed) if allowlist_row_matches(row, name))
    try:
        live = stack.enter_context(session_factory(server))
        discovered = live.discover()
        bridged = bridge_mcp_tools(discovered, allowed=rows, max_chars=max_chars)
    except McpTransportError as exc:
        detail: dict[str, Any] = exc.detail or {}
        logger.warning(
            "mcp_server_unreachable",
            server=name,
            stage=str(detail.get("stage", "")),
            brief=_brief(exc),
        )
        row = _row(
            name,
            VERDICT_UNREACHABLE,
            started,
            discovered=len(discovered),
            stage=str(detail.get("stage", "")),
        )
        ledger.record(row, source=source)
        return _Hop(row, failed=True)
    except ValueError as exc:
        # 桥的报错点名是哪个工具、哪道闸（它自己已按 `echo()` 脱敏），留在日志里就够分诊；
        # 它**不进响应体**——那是远端写的串，而对外面只交我们自己的码集。
        logger.warning("mcp_tools_gate_rejected", server=name, issue=_brief(exc))
        # `stage` 留空：它记的是**传输那一跳**的名字，而这一档根本没走到传输失败。
        # 并档的代价写在模块头——那一档的处置人是「查 server」，这里是「摘 allowlist 那行」。
        row = _row(name, VERDICT_GATE_REJECTED, started, discovered=len(discovered))
        ledger.record(row, source=source)
        return _Hop(row, failed=True)

    if bridged.denied or bridged.unused:
        # 留痕不静默：默认全拒挡掉的东西**有几十万条是应该挡掉的**，但没人能在事后
        # 从一张「连上了」的表里还原出「远端还报了哪几枚」。
        logger.info(
            "mcp_tools_denied",
            server=name,
            discovered=len(discovered),
            bridged=len(bridged.tools),
            denied=bridged.denied_for_log(),
            unused=", ".join(bridged.unused),
        )
    row = _row(
        name,
        VERDICT_CONNECTED,
        started,
        discovered=len(discovered),
        bridged=len(bridged.tools),
        denied=len(bridged.denied),
        unused=bridged.unused,
    )
    ledger.record(row, source=source)
    return _Hop(row, tools=bridged.tools)


@contextmanager
def mcp_turn(
    servers: Sequence[StdioServer],
    *,
    allowed: Sequence[str],
    max_chars: int,
    ledger: McpLedger,
    session_factory: _SessionFactory = mcp_stdio_session,
) -> Iterator[McpTurnResult]:
    """`with mcp_turn(app.state.mcp_servers, ...) as turn:` ——一轮的 MCP 寿命。

    交回的 `turn.tools` 只能在本块内调用（模块头第一条）。`allowed` 是
    `llm/wiring.py:agent_mcp_allowed_tools_from_settings` 的翻译值——本层拿不到 `Settings`
    （定案 8），也不在这里拆逗号，否则「什么算一行 allowlist」就有两处判据。

    `session_factory` 是**注入缝而不是配置项**：它存在的理由是「零声明 ⇒ 零子进程」这件事
    需要一个能计数的位置，而本仓不引 `psutil`。生产调用点永远走默认值。
    """
    specs = tuple(servers)
    if not specs:
        # 默认档（`AGENT_MCP_SERVERS=""`）根本不进那一跳：不 import 适配包的会话、不摸文件系统、
        # 不写账。让一次默认部署「很快但发生了」，症状是每次问答都留一行空账。
        yield McpTurnResult()
        return
    hops: list[_Hop] = []
    with ExitStack() as stack:
        for spec in specs:
            hops.append(
                _hop(
                    spec,
                    allowed=allowed,
                    max_chars=max_chars,
                    ledger=ledger,
                    stack=stack,
                    session_factory=session_factory,
                    source=SOURCE_TURN,
                )
            )
        yield McpTurnResult(
            tools=tuple(tool for hop in hops for tool in hop.tools),
            degraded_codes=_UNAVAILABLE if any(hop.failed for hop in hops) else (),
        )


def probe_mcp_server(
    server: StdioServer,
    *,
    allowed: Sequence[str],
    max_chars: int,
    ledger: McpLedger,
    session_factory: _SessionFactory = mcp_stdio_session,
) -> McpAttempt:
    """管理员手点一发：**只测这一台**，交回刚记下那一行（不进任何一轮问答）。

    与 `mcp_turn` 的三处不同，每一处都顶着一件具体的事：

    - **记在 `SOURCE_PROBE` 那一栏**：一发手测不许把「一次真问答里连了几次」顶掉
      （`ledger.py` 模块头第 2 条，规矩 10）。
    - **同一台不许并发两发**：`ledger.probe_slot` 那把按台的锁。它抛的 409 与 404
      **原样穿透**，本函数不转译也不吞——「正在被测」与「压根连不上」在界面上是两句话，
      吞掉就等于让前一句长成后一句。
    - **不发降级码**：`MCP_SERVER_UNAVAILABLE` 说的是「这次回答少了一批工具」，
      而这里没有任何回答在发生。失败那一档只体现在交回的 `verdict` / `stage` 上，
      所以 HTTP 结局是 200 + 那一行，不是 502（响应体已经把坏说清楚了，不构成静默）。

    锁在 `ExitStack` **之外**、套着它：先拿锁再开会话，会话就在锁内关完，
    于是第二发不可能在第一发的子进程还在收尾时挤进来——那一次重叠会把「连得上」
    读成「连不上」，而那是**由观测本身制造**的假阴性（`ledger.py` 模块头第 4 条）。
    """
    with ledger.probe_slot(server.server), ExitStack() as stack:
        return _hop(
            server,
            allowed=allowed,
            max_chars=max_chars,
            ledger=ledger,
            stack=stack,
            session_factory=session_factory,
            source=SOURCE_PROBE,
        ).row
