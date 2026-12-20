"""一条真 stdio MCP 会话：子进程、`initialize` 握手、`tools/list`、协程调用的同步封套。

本模块是 `services/agent/mcp.py` 模块 docstring 点名却刻意不做的那三件**装配点职责**的唯一住所
（那里 2026-12-10 的记录写的是「内存假 session 驱动，未连任何真 server」；2026-12-20 起这三件
在真 server 上各有一条读数，落在 `tests/test_mcp_stdio.py`）。四条只有真连一次才说得清的口径：

1. **同步封套住在「一条自有事件循环的守护线程」里，不是 `asyncio.run`。** 转换出的对象是只有协程
   实现的 `StructuredTool`（真读数：`.invoke()` → `NotImplementedError: StructuredTool does not
   support sync invocation.`），而它的会话**绑死在建它的那个循环上**。所以既不能每次 `asyncio.run`
   （那等于每次重起子进程 + 重握手，且调用方已在循环里时会当场炸），也不能借调用方的循环
   （agent 的节点是同步链路，`api/chat.py` 跑在流式线程里）。这里的形状是：常驻任务停在
   `async with create_session(...)` 内部等一个放行事件，调用经 `run_coroutine_threadsafe` 投进去。
   会话因此在一次生命周期内**复用**——真读数：让远端自己数被调次数，两发之后回 `call #2`。
2. **异常不许长成 `BaseExceptionGroup`。** `create_session` 内部是 anyio task group，异常若**穿出**
   那层 `async with` 会被包成组（真读数：裸 `await` 那一发拿到的是
   `ExceptionGroup: unhandled errors in a TaskGroup (1 sub-exception)`，底下才是
   `_MCPToolExecutionError`）。封套里每一跳都在 `async with` **之内**跑完，拿到的是原异常；否则
   `services/agent/tools/upstream.py:call_upstream` 记的 `cause` 会变成 `ExceptionGroup`——
   运维看到的是「有一组错」而不是「哪个错」，而这一族的处置人是「去查那个 server」。
3. **到点没回要说得出代价。** `future.result(timeout)` 到点抛的是**等待方**的超时，投进去的协程
   **不会被取消**（与 2026-12-19 格 1 那条「协作式超时抢不动真挂起的线程」同族，区别只是这一跳
   挂的是别人的 stdio 管道）。所以超时后本会话被标成**滞留**：请求与响应的配对已不可信（远端
   仍可能把上一发回给下一发），后续调用直接 `McpStaleSessionError`，而不是继续等一次大概率的错配。
4. **`call_timeout` 默认值刻意**大于**格 2 那枚 `agent_tool_timeout_seconds`（30.0）**：一次工具
   烧穿预算时要先咬人的是 `llm/tool_attempt.py` 那一跳——只有它发得出 `tool_timed_out` 这个归因码。
   这里的超时是**兜底**（远端真挂住时不让会话线程永远占着），到点后折进 `tool_unavailable`，
   处置人是「查那个 server」而不是「调预算」。把默认值调到 30 以下就会偷走归因码，
   所以它有一条值锚而不只写这句话（`tests/test_mcp_stdio.py`，两枚 `DEFAULT_*` 常量一起钉）。

内容块 → `str` 的规则也在这一层，且**必须**在这一层：`mcp.py` 只声明「非 `str` 的返回当场报错」，
而「远端回了一张图」这句话的成因（块类型）是本层的职责。规则是——**只收 `type == "text"` 的块
并用换行拼接；出现任何非文本块就整条拒**（不「跳过非文本、只留文本」：那会把「工具给了图」洗成
「工具给了半句话」，而模型的预算按半句话算）。

`structuredContent`（适配包 artifact 那一半）**到不了这一层**：2026-12-20 现量，`response_format`
确实是 `content_and_artifact`，而 `await .ainvoke(...)` 交回的是**已拆包**的内容块列表（langchain 的
`BaseTool.ainvoke` 取 `response[0]`），artifact 在进本层之前就被丢掉。所以「本通路只走文本」这一处
有损目前是**上游做的**，不是我们写的分支——记在这里是因为它因此也没有闸：换成 `.coroutine` 直调那一
天，artifact 会第一次出现在眼前，而「要不要把它交给模型」届时是一格要显式裁决的，不是顺手加的透传。

`mcp.py` 那条「适配对象的 `.args` 对没有 `properties` 的 schema 直接 `KeyError`」在这里
**不被消费**：本层从 `tool.inputSchema` 自取 `properties` / `required`。真读数补一句——
官方 FastMCP 的零参数工具带 `properties: {}`，`.args` 是 `{}` 而不是 KeyError，
所以那条 KeyError 说的是「远端真漏了那个键」的形状，至今只有假 session 量过
（`rules/agent.md` 那句不改口，改成点名这一格没覆盖它）。
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import threading
from collections.abc import Callable, Coroutine, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from kb.core.logging import get_logger
from kb.services.agent.gate import check_identifier
from kb.services.agent.mcp import DiscoveredMcpTool
from kb.services.agent.tool import ToolExecutionError

if TYPE_CHECKING:
    from langchain_mcp_adapters.sessions import StdioConnection
    from mcp import ClientSession
    from mcp.types import Tool as RemoteTool

logger = get_logger(__name__)

__all__ = [
    "DEFAULT_CALL_TIMEOUT_SECONDS",
    "DEFAULT_OPEN_TIMEOUT_SECONDS",
    "McpSessionClosedError",
    "McpStaleSessionError",
    "McpStdioSession",
    "McpTransportError",
    "McpUnsupportedContentError",
    "StdioServer",
    "mcp_stdio_session",
]

#: 握手（起子进程 + 一对 `initialize` 往返）的上限。本机实测 **0.294s**（`mcp` 1.30.0 自带的
#: FastMCP，含解释器启动与 import），但这个数的大头是**对方进程的冷启动**：换 Python 发行版、
#: 换成打包产物、首次 import 走磁盘，都会把它推到秒级。取 20s 是给「别人机器上慢」留量，
#: 不是给「远端可以慢慢起」开口——起不来的 server 该以失败收场，不该让人等一分钟。
DEFAULT_OPEN_TIMEOUT_SECONDS = 20.0

#: 单发工具调用的上限。**见模块 docstring 第 4 条：它必须大于 `agent_tool_timeout_seconds`。**
#: 60.0 = 那枚默认值的两倍，留的是「信封先咬、这里兜底」的间距。这是策略取值，
#: 本机没有一次真 server 挂起的读数支持它（登记为未验项，见台账）。
DEFAULT_CALL_TIMEOUT_SECONDS = 60.0

#: 会话关闭每一步的等待上限。teardown 不该把一次问答或一次测试跑钉死，但到了点要**说出口**。
_CLOSE_GRACE_SECONDS = 5.0

#: 报错摘要里最多留多少字符（与 `gate.echo` 的限量同一条理由：远端写的串不该撑爆日志）。
_BRIEF_LIMIT = 160


class McpTransportError(ToolExecutionError):
    """连不上、握手没回、到点没回、远端执行报错。都是「外部依赖没配合」，HTTP 502 那一族。

    继承 `ToolExecutionError` 是刻意的：`call_upstream` 对本族**透传**（不再包一层），于是这句
    更准的成因（哪一跳、等了多久、远端自己说的那句摘要）留在 `detail` 里，而不是被译成一句
    与成因无关的「外部工具调用失败」。
    """


class McpStaleSessionError(McpTransportError):
    """本会话已有一次调用到点没回：请求与响应的配对不可信，后续调用不再派发。

    与「这一发没回」分两档是因为处置不同：单发失败可以再问一遍，滞留会话的第二发**本身**就是新的
    错配风险。分开之后 `detail["stalled_tool"]` 说得出是哪一发把会话拖成这样的。
    """


class McpSessionClosedError(McpTransportError):
    """没有活会话却被拿着调（已关闭，或从没发现过就调）。

    单独立一档：这是**接线 bug**，生命周期不归远端管；本族其余各档说的是远端。混在一起，运维会去查
    那个 server 而该改的是我们的一行 `with`。
    """


class McpUnsupportedContentError(McpTransportError):
    """远端回了本通路表达不了的块（image / file / audio / 未知类型 / 缺 `type` 键）。

    单独一档的理由是运维动作不同：这种远端**接不了**（换工具，或让远端只回文本），
    而 `McpTransportError` 说的是「这一次没通」。
    """


def _brief(value: object) -> str:
    """异常原文的**限量**摘要：折行、截断，不留正文。

    上游写的串会跟着日志出去（`AppError.detail` 仅进日志），而 MCP 的报错里可能带着它自己配置中的
    地址、令牌，或一整段远端正文。所以只留形状，且明写它是摘要（键名 `brief` 而不是 `error`）。
    """
    return " ".join(str(value).split())[:_BRIEF_LIMIT]


def _checked_timeout(name: str, value: object) -> float:
    """两枚超时的形状闸：正数、不是 bool、不是字符串。

    与 `mcp.py:_require_argument_budget` 同族——坏配置不该长得像上游坏了：传成字符串时不挡就等到
    `future.result(timeout="20")` 抛裸 `TypeError`，而那发生在一场已经开好的会话中间；`0` 或负数
    会让每一次调用「立刻超时」，读起来像远端在挂。`bool` 单挡：`isinstance(True, int)` 为真。
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        msg = f"MCP 会话的 {name} 须是正数秒，收到 {type(value).__name__}"
        raise ValueError(msg)
    return float(value)


def _unwrap_group(exc: BaseException) -> BaseException:
    """把「只裹了一支」的 `ExceptionGroup` 拆开；多支保留原样。

    anyio task group 退出时把子任务的异常包成组（模块 docstring 第 2 条）。单支拆出来才有意义：
    `detail["cause"]` 要指向真正那一条。**多支不拆**——别拿第一支冒充全部，那种现场的正确处置是
    让人看见组，而不是被我们折成一个类型名。
    """
    while isinstance(exc, BaseExceptionGroup) and len(exc.exceptions) == 1:
        exc = exc.exceptions[0]
    return exc


@dataclass(frozen=True, slots=True)
class StdioServer:
    """怎么把一个外部 server 拉起来（一行配置的形状，不是连接对象）。

    `server` 归我们：它拼进全名前缀（`mcp_tool_name`），因此是配置事实，按 `gate.check_identifier`
    挡。`command` / `args` 也归我们（运维填的），但**不经 shell**：`stdio_client` 走 argv 数组，
    所以一句带 `; rm -rf` 的字符串在这里没有可注入的位置——它只会成为一个找不到的可执行文件名。
    """

    server: str
    command: str
    args: tuple[str, ...] = ()
    env: Mapping[str, str] | None = None
    cwd: Path | None = None

    def __post_init__(self) -> None:
        check_identifier("MCP 服务名", self.server)
        if not self.command.strip():
            msg = f"MCP 服务 {self.server} 没有可执行文件：command 是空的"
            raise ValueError(msg)
        if isinstance(self.args, (str, bytes)):
            # 与 `mcp.py:_as_name_tuple` 同一处坑：一个串会被当成参数序列逐字符拆开，症状是子进程
            # 立刻以「参数不对」失败，而报错指向远端而不是这一行配置。
            msg = f"MCP 服务 {self.server} 的 args 须是参数序列，收到 {type(self.args).__name__}"
            raise ValueError(msg)
        object.__setattr__(self, "args", tuple(str(item) for item in self.args))

    def connection(self) -> dict[str, Any]:
        """适配包的 `StdioConnection`（TypedDict 在构造期就是一个普通 dict）。

        返回类型写 `dict[str, Any]` 而不是 `StdioConnection`：后者是 TypedDict，标注它会让
        `env` / `cwd` 那两枚 `NotRequired` 键的**条件添加**在 mypy 里变成「键可能不存在」的噪音，
        而这里真正要钉的不是键集而是**别传 None**（见下）。

        `env` / `cwd` **省略而不是传 None**：适配包把「没给」与「给了 None」都当成「继承本进程
        环境的一个子集」（`StdioConnection.env` 的 docstring 明写，并指向 SDK 实现），但显式写
        `None` 会让读配置的人以为存在「清空环境」这一档——不存在。
        """
        connection: dict[str, Any] = {
            "transport": "stdio",
            "command": self.command,
            "args": list(self.args),
        }
        if self.env is not None:
            connection["env"] = dict(self.env)
        if self.cwd is not None:
            connection["cwd"] = self.cwd
        return connection


def _blocks_to_text(produced: object, *, tool: str) -> str:
    """内容块列表 → 文本；规则见模块 docstring 末段。"""
    if isinstance(produced, str):
        return produced
    if isinstance(produced, (str, bytes)) or not isinstance(produced, Sequence):
        msg = f"MCP 工具 {tool} 的返回不是内容块序列"
        raise McpUnsupportedContentError(
            msg, detail={"tool": tool, "shape": type(produced).__name__}
        )
    parts: list[str] = []
    for index, block in enumerate(produced):
        if not isinstance(block, Mapping):
            msg = f"MCP 工具 {tool} 的第 {index + 1} 个内容块不是对象"
            raise McpUnsupportedContentError(
                msg, detail={"tool": tool, "index": index, "shape": type(block).__name__}
            )
        kind = block.get("type")
        shown = kind if isinstance(kind, str) else "<无 type 键>"
        if shown != "text":
            # 整条拒而不是跳过非文本块：见 docstring。detail 里**不带 base64**——那串会原样进日志。
            msg = f"MCP 工具 {tool} 返回了本通路不认的内容块：{shown}"
            raise McpUnsupportedContentError(
                msg,
                detail={"tool": tool, "index": index, "block": shown},
            )
        text = block.get("text")
        if not isinstance(text, str):
            msg = f"MCP 工具 {tool} 的文本块没有文本"
            raise McpUnsupportedContentError(
                msg, detail={"tool": tool, "index": index, "shape": type(text).__name__}
            )
        parts.append(text)
    return "\n".join(parts)


class McpStdioSession:
    """一条活的 stdio MCP 会话。**构造无副作用，`__enter__` 才起进程。**

    生命周期是显式的：`with mcp_stdio_session(...) as session:` 之内拿 `discover()`，交出去的工具
    也只在块内可调用。这不是洁癖，是「一次问答连了几次 MCP」可数的前提——把会话挂在模块级就是让
    子进程与 stdio 管道的寿命脱离任何一个请求，而远端崩过一次之后没有任何地方会知道。
    """

    def __init__(
        self,
        spec: StdioServer,
        *,
        open_timeout: float = DEFAULT_OPEN_TIMEOUT_SECONDS,
        call_timeout: float = DEFAULT_CALL_TIMEOUT_SECONDS,
    ) -> None:
        self.spec = spec
        self.open_timeout = _checked_timeout("握手上限", open_timeout)
        self.call_timeout = _checked_timeout("调用上限", call_timeout)
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(
            target=self._run_loop, name=f"kb-mcp-{spec.server}", daemon=True
        )
        # 放行常驻任务用的信号。`asyncio.Event` 在 3.10+ 构造期不绑循环（首次 `wait()` 才绑），
        # 所以可以在这里建、由循环线程 await；但**跨线程置位必须走 call_soon_threadsafe**——
        # `Event.set()` 直接改 `_waiters` 上那些 future，从别的线程调它不是线程安全的。
        self._wake = asyncio.Event()
        self._handed = threading.Event()
        self._finished = threading.Event()
        self._parked: asyncio.Task[None] | None = None
        self._session: ClientSession | None = None
        self._handshake_error: BaseException | None = None
        self._converted: dict[str, Any] = {}
        self._stalled: str | None = None
        self._closed = False

    # ------------------------------------------------------------------ 生命周期

    def __enter__(self) -> McpStdioSession:
        self._thread.start()
        asyncio.run_coroutine_threadsafe(self._park(), self._loop)
        if not self._handed.wait(self.open_timeout):
            # 握手没回：先 close（它会取消常驻任务并掀循环），再报**握手**这一档，
            # 不报成「工具没回」。
            self.close()
            msg = f"MCP 服务 {self.spec.server} 未在 {self.open_timeout}s 内完成握手"
            raise McpTransportError(msg, detail={"server": self.spec.server, "stage": "initialize"})
        error = self._handshake_error
        if error is not None:
            self.close()
            group = _unwrap_group(error)
            msg = f"MCP 服务 {self.spec.server} 的会话建立失败"
            raise McpTransportError(
                msg,
                detail={
                    "server": self.spec.server,
                    "stage": "initialize",
                    "cause": type(group).__name__,
                    "brief": _brief(group),
                },
            ) from group
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        """放行常驻任务 → 到点取消 → 停循环 → join；每一步**到了上限都要说出口**。

        不 join 就返回是本层最坏的静默：子进程还活着，而调用方以为会话没了。所以「关干净」这件事由
        `_thread.is_alive()` 现判，判不过就落一条 warning（**不抛**——teardown 抛异常会把一次已经
        算完的结论变成失败，而这条线索本身比那一次的成功更该留痕）。
        """
        if self._closed:
            return
        self._closed = True
        if not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._wake.set)
        parked = self._parked
        if parked is not None and not self._finished.wait(_CLOSE_GRACE_SECONDS):
            # 自己退不出去就取消。取消点落在 await 上，会话那层 async with 仍能拆掉子进程。
            self._loop.call_soon_threadsafe(parked.cancel)
            if not self._finished.wait(_CLOSE_GRACE_SECONDS):
                logger.warning(
                    "mcp_session_task_stuck",
                    server=self.spec.server,
                    grace_seconds=_CLOSE_GRACE_SECONDS,
                )
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(_CLOSE_GRACE_SECONDS)
        if self._thread.is_alive():
            logger.warning("mcp_session_thread_alive", server=self.spec.server)

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()
        self._loop.close()

    async def _park(self) -> None:
        """停在会话作用域里，直到 `close()` 放行。

        两个放行信号**不是同一个**，写成一个就是一次必然超时（本模块第一稿正是这个形状，症状是
        `__enter__` 报「未在 20s 内完成握手」而远端其实 0.3s 就答完了）：

        - `_handed` = **握手有结论了**（成功或失败都置位），放行 `__enter__`；成功路径在
          `initialize()` 返回那一刻就置位，因为紧接着就要 await 一个可能挂很久的放行事件。
        - `_finished` = **任务真的退出了**（`finally`），`close()` 等它才意味着子进程拆完了。

        异常一律**存起来**而不是让任务炸掉：任务里抛出而无人 await 会变成一条
        `Task exception was never retrieved` 警告，而真正该响的时刻是下一次调用（那时它必须说得出
        「会话早就死了」而不是「这一发没回」）。
        """
        from langchain_mcp_adapters.sessions import create_session

        self._parked = asyncio.current_task()
        try:
            # `cast` 只为满足存根：`connection()` 有意返回 `dict[str, Any]`（理由在它自己的
            # docstring 里——TypedDict 标注会让两枚 NotRequired 键的条件添加变成噪音），而
            # `create_session` 的入参声明是那四枚连接的并集。键集由 `connection()` 钉，不是这里。
            async with create_session(cast("StdioConnection", self.spec.connection())) as session:
                await session.initialize()
                self._session = session
                self._handed.set()
                await self._wake.wait()
        except BaseException as exc:
            self._handshake_error = exc
        finally:
            self._session = None
            self._handed.set()
            self._finished.set()

    # ------------------------------------------------------------------ 两跳读写

    def discover(self) -> tuple[DiscoveredMcpTool, ...]:
        """`tools/list` 一遍，每条都转成**未过滤**的发现清单。

        这里**不做 allowlist**：默认全拒是桥的判据（`mcp.py` 第 1 条），本层再筛一遍就会出现
        「两处过滤、两处漂移」。一次发现 = 一次往返 = 一笔可数的账。
        """
        listing = self._await(
            "tools/list", lambda session: session.list_tools(), budget=self.open_timeout
        )
        tools: list[DiscoveredMcpTool] = []
        for remote in listing.tools:
            self._converted[str(remote.name)] = self._convert(remote)
            tools.append(self._discovered(remote))
        return tuple(tools)

    def call(self, tool: str, arguments: Mapping[str, Any]) -> str:
        """调一条已发现的工具并交回文本（桥的 `DiscoveredMcpTool.call` 走的就是这里）。"""
        return _blocks_to_text(self.invoke_raw(tool, arguments), tool=tool)

    def invoke_raw(self, tool: str, arguments: Mapping[str, Any]) -> object:
        """一次真往返的**原始**返回（内容块列表，未经 `_blocks_to_text`）。

        只有一个读者：量具（`tests/test_mcp_stdio.py::test_the_raw_return_is_a_list_of_plain_dict_blocks`）。
        装配点用它就是绕开本层唯一那条「只交文本」的规则。这里**不拆包**——2026-12-20 现量：适配对象
        的 `response_format` 确实是 `content_and_artifact`，但 `await .ainvoke({...})` 交回的是
        已经拆过的内容块列表（langchain 的 `BaseTool.ainvoke` 对这一格式取 `response[0]`），
        artifact 在适配包内部就脱手了。本模块第一稿写过一个 `_content_of` 拆包件，被这条读数
        删掉：它永远不命中，而它的 docstring 声称「不拆就是每一次成功调用都被报成本通路
        不认的内容块」——那句是假的。**要动这一格先看那条读数**，别把它当成「上游会回二元组」
        的保险丝重新加回来；真要换契约，换的是 `.coroutine` 直调，那时拆包才成立。
        """
        converted = self._converted.get(tool)
        if converted is None:
            msg = f"MCP 工具 {tool} 没被发现过：本会话没有它的句柄"
            raise McpSessionClosedError(
                msg, detail={"server": self.spec.server, "tool": tool, "stage": "not_discovered"}
            )
        payload = dict(arguments)
        # `_session` 不读：句柄在 `discover()` 时已绑死那条会话，这里只等它活着（闸在 `_await`）。
        return self._await("tools/call", lambda _session: converted.ainvoke(payload), tool=tool)

    # ------------------------------------------------------------------ 内部件

    def _convert(self, remote: RemoteTool) -> Any:
        """把远端声明转成一个 `StructuredTool`（协程化，故不能直接交给桥——见 `call`）。

        两个参数都是**显式**写出的，但理由不同，别把它读成「两个都在反默认」：

        - `handle_tool_errors=False` 反默认（适配包签名里它是 `True`）。远端 raise 因此变成
          **抛出的异常**而不是一段写着错误话术的正常文本。漏掉它，一次 `isError=True` 在桥上就是
          `ok=True`、零降级码、熔断不记——失败被洗成内容，这是全本层最难发现的一种坏法。
        - `tool_name_prefix=False` 与默认同值，钉它是因为那个默认值属于上游：真读数两枚——
          传 `False` 时 `.name` 逐字等于远端名（驼峰的 `whoAreYou` 也原样），传 `True` 时同一枚工具
          直接长成 `demo_whoAreYou`。后者恰好是**桥的全名形状**，于是「绕过桥却长着桥的名字」
          成了一个上游改一次默认值就能造出来的现场：模型看到的名字带着 `demo_`，而全名
          allowlist、保留名闸、去毒限量一概没跑。`{server}_` 前缀只由桥拼，这一格写出来才守得住。
        """
        from langchain_mcp_adapters.tools import convert_mcp_tool_to_langchain_tool

        return convert_mcp_tool_to_langchain_tool(
            self._live(),
            remote,
            server_name=self.spec.server,
            tool_name_prefix=False,
            handle_tool_errors=False,
        )

    def _discovered(self, remote: RemoteTool) -> DiscoveredMcpTool:
        """装配点要的那份发现清单：`parameters` 从 `inputSchema` 自取，**不读 `.args`**。

        `.args` 把 `title` / `default` / 任意未知键**逐字转发**（真读数：
        `args["echo_text"] == {"query": {"title": "Query", "type": "string"}}`，那个 `title` 是
        FastMCP 自造的），而 `ToolSpec` 的键白名单正是挡它的地方——桥不放宽白名单，远端就多一个键
        可以替我们写提示词。这里自取 `properties` 是同一件事的另一个出口。
        """
        declared = remote.inputSchema
        schema: Mapping[str, Any] = declared if isinstance(declared, Mapping) else {}
        properties = schema.get("properties")
        required = schema.get("required")
        name = str(remote.name)
        return DiscoveredMcpTool(
            server=self.spec.server,
            tool=name,
            description=remote.description or "",
            call=self._bound_call(name),
            parameters=dict(properties) if isinstance(properties, Mapping) else {},
            # `required` **原样交下去**（包括远端把它写成裸串那种坏形状）：`mcp.py` 已有一道
            # 「须是名字序列」的闸，在这里替它折成空元组就是把「远端把 required 写错了」静默变成
            # 「这个工具没有必填项」——那会让模型少填一个参数，而报错来自远端。
            required=() if required is None else required,
        )

    def _bound_call(self, tool: str) -> Callable[[dict[str, Any]], str]:
        def call(arguments: dict[str, Any]) -> str:
            return self.call(tool, arguments)

        return call

    def _live(self) -> ClientSession:
        session = self._session
        if session is None:
            msg = f"MCP 服务 {self.spec.server} 没有活会话"
            raise McpSessionClosedError(msg, detail={"server": self.spec.server, "stage": "closed"})
        return session

    def _await[T](
        self,
        stage: str,
        build: Callable[[ClientSession], Coroutine[Any, Any, T]],
        *,
        tool: str | None = None,
        budget: float | None = None,
    ) -> T:
        """把一跳投进会话线程并等它——本层的唯一等待点。

        `build` 收 **Coroutine** 而不是 `Awaitable`：3.13.3 现量
        `asyncio.tasks.run_coroutine_threadsafe` 第一句就是
        `if not coroutines.iscoroutine(coro): raise TypeError`。声明成 `Awaitable` 等于把
        「调用点恰好都递了协程」当成契约，而违约的坏法比类型报错更坏——那枚 `TypeError` 抛在
        下面的 `try` **之外**，会裸着逃出 `_await`，绕开本层的分类（规矩 21：那是我方 bug，
        本来就不该长成一条工具失败）。两个调用点都是 `async def` 的直接调用，违约形状未实测。

        两道前置判定按「最该先说出口的错」排序：滞留 > 会话已死 > 派发。滞留排第一是因为它解释的是
        **后面这些**为什么不可信；漏掉它，后续每一发都会各自再等满一次超时。
        """
        if self._stalled is not None:
            msg = f"MCP 服务 {self.spec.server} 的会话已滞留（先卡在 {self._stalled}）"
            raise McpStaleSessionError(
                msg, detail={"server": self.spec.server, "stalled_tool": self._stalled}
            )
        session = self._live()
        limit = self.call_timeout if budget is None else budget
        future = asyncio.run_coroutine_threadsafe(build(session), self._loop)
        try:
            return future.result(limit)
        except concurrent.futures.TimeoutError as exc:  # 3.11+ 它就是内置 TimeoutError
            # 取消只摘掉等待方的 future，投进去的协程照跑（模块 docstring 第 3 条）。
            self._stalled = tool or stage
            future.cancel()
            msg = f"MCP 工具 {tool or stage} 未在 {limit}s 内返回"
            raise McpTransportError(
                msg,
                detail={
                    "server": self.spec.server,
                    "stage": stage,
                    "timeout_seconds": limit,
                    "tool": tool,
                },
            ) from exc
        except ToolExecutionError:
            # 本族（含 `_blocks_to_text` 那一格）已经分过类，再包一层就是替它换个更含糊的成因。
            raise
        except BaseException as exc:
            group = _unwrap_group(exc)
            msg = f"MCP 服务 {self.spec.server} 的 {stage} 失败"
            raise McpTransportError(
                msg,
                detail={
                    "server": self.spec.server,
                    "stage": stage,
                    "tool": tool,
                    "cause": type(group).__name__,
                    "brief": _brief(group),
                },
            ) from group


@contextmanager
def mcp_stdio_session(
    spec: StdioServer,
    *,
    open_timeout: float = DEFAULT_OPEN_TIMEOUT_SECONDS,
    call_timeout: float = DEFAULT_CALL_TIMEOUT_SECONDS,
) -> Iterator[McpStdioSession]:
    """`with mcp_stdio_session(StdioServer(...)) as session:` ——生命周期口径见类 docstring。"""
    session = McpStdioSession(spec, open_timeout=open_timeout, call_timeout=call_timeout)
    with session:
        yield session
