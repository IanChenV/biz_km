"""MCP stdio 通路的第一组**真往返**读数（真子进程、真 `initialize`、真 JSON-RPC）。

这份档补的是 `services/agent/mcp.py` 与 `services/mcp/stdio.py` 两份模块头一直写着的那句
「未连任何真 server」：此前全部形状证据出自 2026-12-10 一份内存假 session。对手件是
`tests/mcp_demo_child.py`——一个真 `FastMCP` 进程，不是替身。
文件名**不叫 `*_server.py`**：那个后缀是本仓服务端用例的门控 glob
（`test_server_gate.py` 按它点名在册欠账并要求 `module_gate`），而这一个是被
子进程执行的夹具程序，不进 pytest 收集。

三档措辞先钉住，免得这份档被读成它没有证明的东西：

- **它是默认门禁档**，不要 `RUN_INTEGRATION`、不要容器、不要凭据。判据是「起的是本机子进程」
  而不是「起的是外部服务」；把它门控起来等于让这条通路重新变成没人跑的绿。
- **它只到进程级**：对手件是我们自己写的 server，所以这里证的是「传输层与转换层的契约对得上」，
  不是「某个真实第三方 MCP server 能接」。真第三方那一格仍欠（`rules/agent.md` 的「仍未实测」）。
- **断言只钉结构**（抛不抛、哪个码、`detail` 的键与值），不钉秒数。握手在本机约 0.3s，
  那个数由机器决定；这里的超时用例把上限调到亚秒级再断「到点没回」这件事**成立**，
  而不是断它花了多久。

一条与档位划分有关的限制要写在这里：本档**不**跑图、不跑 HTTP，所以「agent 的一次问答里
连了几次 MCP」这条口径仍只有代码形状、没有读数——它属于 MCP 的 HTTP 接线那一格。
"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from kb.core.config import Settings
from kb.services.agent.context import ActorContext
from kb.services.agent.mcp import (
    REMOTE_HEADER,
    bridge_mcp_tools,
)
from kb.services.agent.tool import ToolExecutionError
from kb.services.generation.outcome import GenerationCode
from kb.services.mcp import (
    DEFAULT_CALL_TIMEOUT_SECONDS,
    DEFAULT_OPEN_TIMEOUT_SECONDS,
    McpSessionClosedError,
    McpStaleSessionError,
    McpStdioSession,
    McpTransportError,
    McpUnsupportedContentError,
    StdioServer,
    mcp_stdio_session,
)
from kb.services.mcp.stdio import _blocks_to_text, _unwrap_group
from kb.services.retrieval.principals import PrincipalView

DEMO_SERVER = Path(__file__).parent / "mcp_demo_child.py"

#: 夹具声明的工具全集。写成一个集合而不是散在各处：**新增一枚工具就必须在这里改一次**，
#: 于是「夹具漂了而断言还说没漂」这一族会变成一次当场红。
DEMO_TOOLS = {
    "echo_text",
    "ping",
    "boom",
    "picture",
    "two_lines",
    "blank",
    "takes_runtime",
    "list_arg",
    "whoAreYou",
    "profile",
    "count",
    "self_pid",
    "slow",
}

#: 桥的额度，比 `MIN_MODEL_TEXT_CHARS` 宽；只有本轮不测的截断档才用小的值
MAX_CHARS = 1_000


def _spec(**extra_env: str) -> StdioServer:
    """拉起夹具进程的一行配置。

    `env` 显式带上 `os.environ`：`StdioServer.env` 交下去的是**整份**环境（适配包不再继承），
    只传 `MCP_DEMO_*` 会让子进程连 `PATH` 都没有——那是一条与本层无关的失败。
    """
    return StdioServer(
        server="demo",
        command=sys.executable,
        args=(str(DEMO_SERVER),),
        env={**os.environ, **extra_env},
    )


@pytest.fixture()
def pidfile(tmp_path: Path) -> str:
    return str(tmp_path / "demo.pid")


@pytest.fixture()
def session(pidfile: str) -> Iterator[McpStdioSession]:
    """一条**已发现**的会话。

    先 `discover()` 不是保险丝，是本层的口径：句柄只从一次真 `tools/list` 长出来（见
    `test_calling_before_discovery_is_refused_loudly`）。夹具替所有用例走这一跳，于是「调用」那一族
    测的都是它们名字里写的那件事，而不是「忘了发现」。
    """
    with mcp_stdio_session(_spec(MCP_DEMO_PIDFILE=pidfile)) as live:
        live.discover()
        yield live


def _actor(user: int = 7) -> ActorContext:
    return ActorContext(
        tenant_id=1,
        actor_user_id=user,
        principal_view=PrincipalView(
            user_id=user, refs=(f"user:{user}",), dept_ids=(), label_ids=()
        ),
        request_id="req-1",
        session=object(),
    )


def _bridge(session: McpStdioSession, *allowed: str) -> Any:
    return bridge_mcp_tools(session.discover(), allowed=list(allowed), max_chars=MAX_CHARS)


# ---------------------------------------------------------------- 通路本身


def test_the_handshake_runs_against_a_real_child_process(
    session: McpStdioSession, pidfile: str
) -> None:
    """一次真握手 + 真子进程：发现清单与 pid 两样都只能从外部进程拿到。

    `self_pid` 与 `os.getpid()` 不等这一发，是本仓第一条「工具真的跑在另一个进程里」的证据
    （假 session 时代它无法被证伪）。pidfile 那一行是夹具自己写的，因此两侧指的是同一个 pid。
    """
    assert {item.tool for item in session.discover()} == DEMO_TOOLS
    reported = session.call("self_pid", {})
    assert reported != str(os.getpid())
    assert Path(pidfile).read_text(encoding="utf-8") == reported


def test_calling_before_discovery_is_refused_loudly(pidfile: str) -> None:
    """没发现就调 ⇒ 当场说「没被发现过」，而不是顺手补一次 `tools/list`。

    这一格看着像吹毛求疵，守的是 `discover()` 那句「一次发现 = 一次往返 = 一笔可数的账」：让
    `call` 自己补一次发现，「一次问答连了几次 MCP」就重新变得不可数，而界面上那笔账只会静默变大。
    报的档是 `McpSessionClosedError`（我方接线 bug）而不是传输错误（远端没配合）——两档的处置人不同。
    """
    with (
        mcp_stdio_session(_spec(MCP_DEMO_PIDFILE=pidfile)) as raw,
        pytest.raises(McpSessionClosedError) as raised,
    ):
        raw.call("ping", {})
    assert (raised.value.detail or {})["stage"] == "not_discovered"


def test_the_session_is_reused_across_calls(session: McpStdioSession) -> None:
    """两发调用落在同一个会话上（远端自己数出来的）。

    这条否证的是「同步封套其实每次 `asyncio.run`」那种写法——它的读数会是 `call #1` 两次，
    而代价是每发重起一个子进程加一次握手，在 `make test` 里只是慢，在链路里则是把
    「一次问答连了几次 MCP」变成不可数。
    """
    assert session.call("count", {}) == "call #1"
    assert session.call("count", {}) == "call #2"


def test_the_raw_return_is_a_list_of_plain_dict_blocks(session: McpStdioSession) -> None:
    """`invoke_raw` 的形状读数：**已拆包**的内容块列表，每块是普通 dict 且**多一枚 `id`**。

    这一发是本层删掉一个拆包件的依据（`McpStdioSession.invoke_raw` 的 docstring 记着它原先声称的
    症状）：`response_format` 是 `content_and_artifact`，但 `await .ainvoke()` 交回的是
    `response[0]`。钉「dict 而不是 pydantic 对象」是因为 `_blocks_to_text` 靠 `block.get("type")`
    取——TypedDict 在运行时就是 dict；哪天适配包改成模型对象，这一发先红，而那时该改的是取键方式，
    不是那条只收文本的规则。
    键集**只断「含 type/text 且另有我方不转发的键」**，不钉死上游那三个：那是版本行为，不是契约。
    """
    blocks = session.invoke_raw("ping", {})
    assert isinstance(blocks, list)
    assert len(blocks) == 1
    block = blocks[0]
    assert isinstance(block, dict)
    assert block["type"] == "text"
    assert block["text"] == "pong"
    assert set(block) - {"type", "text"}


def test_stderr_noise_does_not_break_the_handshake(pidfile: str) -> None:
    """stderr 不是协议通道：远端启动时打一行日志，握手与调用照旧。

    反向的那一格（往 stdout 打一行会打断 JSON-RPC）**不在本档射程**——它的坏法由 SDK 的读取任务
    决定而不是由本层决定，登记在 `rules/agent.md` 的未验项里。
    """
    with mcp_stdio_session(_spec(MCP_DEMO_PIDFILE=pidfile, MCP_DEMO_STDERR_NOISE="1")) as noisy:
        noisy.discover()
        assert noisy.call("ping", {}) == "pong"


def test_a_missing_executable_is_a_transport_error_not_a_wait() -> None:
    """可执行文件不存在 ⇒ 当场失败，不是等满握手上限。

    分不开这两件事的写法，症状是「配错一个路径之后每个请求都要先站 20 秒」，而运维读到的是
    「MCP 慢」，处置人从「改配置」变成「查网络」。`detail["cause"]` 是这一发的全部信息量。
    """
    spec = StdioServer(server="demo", command=str(Path(DEMO_SERVER.parent) / "no-such-mcp-server"))
    started = time.monotonic()
    with pytest.raises(McpTransportError) as raised, mcp_stdio_session(spec, open_timeout=5.0):
        pass
    assert time.monotonic() - started < 5.0
    detail = raised.value.detail or {}
    assert detail["stage"] == "initialize"
    assert detail["server"] == "demo"
    assert detail["cause"] == "FileNotFoundError"


def test_calling_after_close_says_the_session_is_dead(pidfile: str) -> None:
    """会话关掉之后还被拿着调：说的是**我们的生命周期**，不是远端。

    这一档单独成型（`McpSessionClosedError`）的理由在类 docstring 里：混进传输错误族，运维会去查
    那个 server，而该改的是我方一行 `with` 的作用域。
    """
    holder = mcp_stdio_session(_spec(MCP_DEMO_PIDFILE=pidfile))
    with holder as session:
        session.discover()
        assert session.call("ping", {}) == "pong"
    with pytest.raises(McpSessionClosedError) as raised:
        session.call("ping", {})
    assert (raised.value.detail or {})["stage"] == "closed"


def test_closing_the_session_reaps_the_child_process(pidfile: str) -> None:
    """`close()` 之后子进程真的不在了。

    这是本档唯一一条**不许静默**的读数：留一个活着的子进程在测试里不会让任何断言变红，
    只会在长跑的进程里堆管道与僵尸。实现侧对「关不干净」的处理是落 warning 而不是抛
    （见 `McpStdioSession.close` 的 docstring），所以这条断言读的是**结果**而不是日志。
    给 3 秒轮询：回收走的是 anyio 的进程终止 + 等待，落点在这台机器上是亚秒级。
    """
    with mcp_stdio_session(_spec(MCP_DEMO_PIDFILE=pidfile)) as session:
        session.discover()
        pid = int(session.call("self_pid", {}))
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.05)
    pytest.fail(f"会话关闭 3 秒后子进程 {pid} 仍在")


# ---------------------------------------------------------------- 交给桥的那一半


def test_a_text_round_trip_comes_back_behind_the_provenance_header(
    session: McpStdioSession,
) -> None:
    """定案 9 的「不可角标化」第一次落在真往返上：头部行在前，远端正文在后。"""
    tool = next(
        item
        for item in _bridge(session, "demo_echo_text").tools
        if item.spec.name == "demo_echo_text"
    )
    result = tool.run({"query": "你好"}, _actor())
    assert result.ok is True
    assert result.codes == ()
    assert result.model_text.startswith(REMOTE_HEADER)
    assert "远端收到：你好" in result.model_text


def test_a_server_side_exception_raises_instead_of_becoming_content(
    session: McpStdioSession,
) -> None:
    """`handle_tool_errors=False` 的那一格，在真往返上证。

    远端 raise 被 SDK 折成 `isError=True`，适配包交回 `_MCPToolExecutionError`。这里要同时看到
    两件事：**抛出**（于是节点记 `tool_unavailable` 而不是「成功」）以及
    **远端自己那句话留在 `brief` 里**（于是排查时看得见成因）。把 `handle_tool_errors`
    留成默认 `True` 的变异，红的正是这一发——它会拿到一段写着错误话术的正常文本，
    `ok=True`、零降级码、熔断不记。
    """
    tool = next(
        item for item in _bridge(session, "demo_boom").tools if item.spec.name == "demo_boom"
    )
    with pytest.raises(McpTransportError) as raised:
        tool.run({}, _actor())
    detail = raised.value.detail or {}
    assert detail["stage"] == "tools/call"
    assert detail["tool"] == "boom"
    assert "远端自己炸了" in detail["brief"]


def test_a_non_text_block_is_refused_without_leaking_its_payload(
    session: McpStdioSession,
) -> None:
    """远端回图 ⇒ 整条拒，且**只报块类型**。

    适配包把图块转成 `{"type": "image", "base64": ..., "mime_type": ...}`（真读数来自
    `langchain_mcp_adapters/tools.py:_convert_mcp_content_to_lc_block`），那串 base64 会随
    `AppError.detail` 进日志。所以这一发的断言有半边是「base64 不在报错里」——
    漏掉它，一次带图的返回就在日志里躺着一张图。
    """
    with pytest.raises(McpUnsupportedContentError) as raised:
        session.call("picture", {})
    detail = raised.value.detail or {}
    assert detail["block"] == "image"
    assert "aGVsbG8=" not in str(raised.value)
    assert "aGVsbG8=" not in repr(detail)


def test_two_text_blocks_are_joined_not_truncated(session: McpStdioSession) -> None:
    """多块是换行拼接。

    只取首块的写法在这一发上读起来完全正常（两块都在库里躺着，只是模型只看到一块），
    而它与「远端只回了一块」在账上同形——规矩 10 说的那种静默。
    """
    assert session.call("two_lines", {}) == "第一行\n第二行"


def test_a_zero_argument_tool_round_trips(session: McpStdioSession) -> None:
    """零参数工具：`properties` 是空映射（不是缺键），且真能调通。

    `services/agent/mcp.py` 记的那条「`.args` 对缺 `properties` 的 schema 直接 KeyError」在这里
    **不被消费**——本层从 `inputSchema` 自取。官方 FastMCP 给零参数工具的是 `properties: {}`，
    所以那条 KeyError 说的是「远端真漏了那个键」的形状，至今只有假 session 量过。
    """
    discovered = {item.tool: item for item in session.discover()}
    assert dict(discovered["ping"].parameters) == {}
    assert discovered["ping"].required == ()
    assert session.call("ping", {}) == "pong"


def test_an_empty_return_is_reported_as_unavailable(session: McpStdioSession) -> None:
    """跑通了但什么都没回 ⇒ `ok=False` + `tool_unavailable`，不是一条满血的空答案。"""
    tool = next(
        item for item in _bridge(session, "demo_blank").tools if item.spec.name == "demo_blank"
    )
    result = tool.run({}, _actor())
    assert result.ok is False
    assert result.codes == (GenerationCode.TOOL_UNAVAILABLE.value,)


def test_the_forwarded_schema_is_the_remote_one(session: McpStdioSession) -> None:
    """发现清单交下去的是**远端原样**的 schema，含 FastMCP 自造的 `title`。

    这一发钉的是「本层不做净化」：净化住在桥的 `ToolSpec` 键白名单，两处各改一半就会出现
    「远端多一个键，两侧都以为对方挡了」。反向断言（`title` 在场）比正向更有牙——它一旦消失，
    说明有人在传输层提前删键，而那条白名单从此不再被真往返测到。
    """
    discovered = {item.tool: item for item in session.discover()}
    query = dict(discovered["echo_text"].parameters)["query"]
    assert query["type"] == "string"
    assert query["title"] == "Query"


# ---------------------------------------------------------------- 注册期三闸在真 schema 上


def test_the_reserved_runtime_name_is_refused_at_registration(session: McpStdioSession) -> None:
    """远端有个叫 `runtime` 的参数 ⇒ 拒整枚工具，而不是接了之后静默吞掉。

    真 server 上的成因与假 session 上说的是同一件（适配包的注入参数槽占了这个名字），
    但**症状不同**：真往返里被吞那一发会以 pydantic 校验失败响回来而不是无声，所以这条闸
    现在挡的是「响回来的那条报错把人指向模型」而不是「压根没人发现」。`rules/agent.md`
    那句「吞参数」的口径按此收窄。
    """
    with pytest.raises(ValueError, match="runtime"):
        _bridge(session, "demo_takes_runtime")


def test_the_injected_runtime_slot_really_swallows_the_argument(
    session: McpStdioSession,
) -> None:
    """`runtime` 这一格在真往返上到底是**怎么坏**的（桥那条拒执的成因证据）。

    显式把 `runtime` 一起交给适配包，远端报回 `runtime Field required`——它压根没收到那一格，
    因为 `call_tool(runtime=<InjectedToolArg>, **arguments)` 把这个名字占成了自己的注入槽。
    于是桥那句「吞参数」在真 server 上要按两档说：名字被吞是真的，但**不是静默**——它响回来，
    只是响成一句「模型少填了必填项」，把排查指向模型而不是我们这行转换。
    """
    with pytest.raises(McpTransportError) as raised:
        session.call("takes_runtime", {"query": "q", "runtime": "r"})
    detail = raised.value.detail or {}
    assert detail["stage"] == "tools/call"
    assert detail["tool"] == "takes_runtime"
    assert "runtime Field required" in detail["brief"]


def test_a_camel_case_remote_tool_name_is_refused_at_registration(
    session: McpStdioSession,
) -> None:
    """驼峰**工具名**：全名 `demo_whoAreYou` 过不了 `NAME_PATTERN`，整枚被拒（fail-closed 的代价）。

    故意与 `profile` 分两发：把「工具名不合法」与「参数撞身份闸」合在一枚工具上，红的時候
    看不出是哪道闸咬的。
    """
    with pytest.raises(ValueError, match="whoAreYou"):
        _bridge(session, "demo_whoAreYou")


def test_an_identity_shaped_argument_is_refused_at_registration(
    session: McpStdioSession,
) -> None:
    """驼峰**参数名** `userId`：身份闸在真 schema 上咬住（词根 `user` + 后缀 `id`）。

    这条是 `gate.py` 那句「外部 server 的驼峰参数名会让整个工具被拒」的第一次真往返兑现——
    此前只有归一化的单元测试。夹具刻意把参数写成 Python 形参 `userId` 而不是 `Field(alias=...)`：
    后者会让远端自己 `TypeError`，那是一条与身份闸无关的错。
    """
    with pytest.raises(ValueError, match="userId"):
        _bridge(session, "demo_profile")


# ---------------------------------------------------------------- 默认全拒与 unused


def test_the_default_gate_denies_everything_the_allowlist_does_not_name(
    session: McpStdioSession,
) -> None:
    """空 allowlist = 一个都不接（而不是「空表示全放行」）。"""
    view = _bridge(session)
    assert view.tools == ()
    assert set(view.denied) == {f"demo_{name}" for name in DEMO_TOOLS}
    assert view.unused == ()


def test_an_allowlist_entry_written_as_a_bare_name_is_reported_as_unused(
    session: McpStdioSession,
) -> None:
    """写裸名 `echo_text` 而不是全名 `demo_echo_text`：接不上，且**必须看得见**。

    `unused` 这一格是整条配置链上唯一会说出「你写的那行没生效」的地方。漏了它，一次漏配在界面上
    读起来像「这个工具就是不好用」。
    """
    view = _bridge(session, "echo_text")
    assert view.tools == ()
    assert view.unused == ("echo_text",)


# ---------------------------------------------------------------- 超时与配置形状


def test_a_tool_that_overstays_marks_the_session_stalled(pidfile: str) -> None:
    """到点没回 ⇒ 第一发是超时，**第二发直接是滞留**而不再等一遍。

    第二发必须立刻失败：协作式超时抢不动已经投进会话线程的那一发（与格 1 那条同族），
    继续派发就是让请求与响应错配——远端仍可能把上一发回给下一发，而那种答案在账上是成功的。
    """
    with mcp_stdio_session(_spec(MCP_DEMO_PIDFILE=pidfile), call_timeout=0.3) as session:
        session.discover()
        with pytest.raises(McpTransportError) as first:
            session.call("slow", {"seconds": 2})
        first_detail = first.value.detail or {}
        # stage 先判：`McpSessionClosedError` 也是 `McpTransportError` 的子类，
        # 只断 `timeout_seconds` 会让「没发现就调」顶替成一次看似成立的超时。
        assert first_detail["stage"] == "tools/call"
        assert first_detail["timeout_seconds"] == pytest.approx(0.3)
        with pytest.raises(McpStaleSessionError) as second:
            session.call("ping", {})
        assert (second.value.detail or {})["stalled_tool"] == "slow"


def test_the_two_default_timeouts_keep_the_attribution_order() -> None:
    """两枚默认值是**次序**而不是手感：工具级超时必须晚于 `agent_tool_timeout_seconds`。

    早于它就先咬人，于是 `llm/tool_attempt.py` 发不出 `tool_timed_out`、只剩
    `tool_unavailable`——归因码被偷走（规矩 10），运维看到「工具不可用」去查网关，
    而该动的是预算。把默认值从 60 改成 10 的写法在这里当场红。
    """
    fields = Settings.model_fields
    tool_timeout = float(fields["agent_tool_timeout_seconds"].default)
    assert DEFAULT_OPEN_TIMEOUT_SECONDS == 20.0
    assert DEFAULT_CALL_TIMEOUT_SECONDS == 60.0
    assert tool_timeout < DEFAULT_CALL_TIMEOUT_SECONDS


@pytest.mark.parametrize("bad", [0, -1, "20", None, True])
def test_an_unchecked_timeout_is_refused_before_the_process_starts(bad: object) -> None:
    """坏超时在构造期拒：`True` 与字符串都能过 `float()` 类比的直觉，但不能过这里。

    放行 `0` 或负数的形状是「每一次调用都立刻超时」，读起来像远端在挂；放行字符串的形状是
    `future.result(timeout="20")` 抛裸 `TypeError`，且发生在一场已经开好的会话中间。
    """
    with pytest.raises(ValueError, match="正数秒"):
        McpStdioSession(_spec(), open_timeout=bad)  # type: ignore[arg-type]


def test_a_bare_string_args_is_refused_at_construction() -> None:
    """`args="一条串"` 会被逐字符拆成参数序列：子进程以「参数不对」失败，报错指向远端。

    与 `mcp.py:_as_name_tuple` 同一处坑（`StdioServer` 构造期挡）。
    """
    with pytest.raises(ValueError, match="参数序列"):
        StdioServer(server="demo", command=sys.executable, args=str(DEMO_SERVER))
    with pytest.raises(ValueError, match="没有可执行文件"):
        StdioServer(server="demo", command="   ")


def test_an_illegal_server_name_is_refused_at_construction() -> None:
    """`server` 会拼进模型看见的全名前缀，因此它是配置事实，按标识符形状挡在构造期。"""
    with pytest.raises(ValueError):
        StdioServer(server="CRM 系统", command=sys.executable)


# ------------------------------------------- 只有直接调用才走到的零件（本档唯一的非往返格）


def test_a_bare_string_return_passes_through_but_bytes_do_not() -> None:
    """`_blocks_to_text` 的两格**没有真往返读者**，却各写着一个决定，所以在这里各钉一发。

    真往返交回的是内容块列表（`test_the_raw_return_is_a_list_of_plain_dict_blocks` 钉着），
    因此「上游直接回一个 str」今天不发生。留着那一支不是保险丝：`response_format` 由适配包
    自己定、不由我们定，届时「照收」与「拒」是两个结论，照收的理由是它仍是文本而不是把图洗成
    半句话。`bytes` 走反侧——它不是文本，放行就会被当一段正文写进答案。
    """
    assert _blocks_to_text("就是一段文本", tool="demo_x") == "就是一段文本"
    with pytest.raises(McpUnsupportedContentError) as refused:
        _blocks_to_text(b"bytes", tool="demo_x")
    assert refused.value.detail["shape"] == "bytes"


def test_a_block_that_is_not_an_object_is_refused_with_its_position() -> None:
    """块不是对象 ⇒ 整条拒，且 `index` 要说得出是第几枚。

    折成「返回里有坏东西」会让人重跑整条工具链；这里的处置是让远端别回那一枚，所以位置是
    这句话唯一的信息量（与规矩 10 同族：顶替成因就等于换了一个处置人）。
    """
    with pytest.raises(McpUnsupportedContentError) as refused:
        _blocks_to_text([{"type": "text", "text": "第一行"}, 7], tool="demo_x")
    detail = refused.value.detail
    assert detail["index"] == 1
    assert detail["shape"] == "int"


def test_a_text_block_without_text_is_refused_not_rendered_as_empty() -> None:
    """`type == "text"` 却没有 `text` ⇒ 拒，不 join 成空正文。

    不挡就会交回一段空串，而桥把空正文报成「工具没返回内容」——那是**另一码**（有真往返读数），
    于是「远端 schema 违约」这一成因在账上彻底消失。
    """
    with pytest.raises(McpUnsupportedContentError) as refused:
        _blocks_to_text([{"type": "text"}], tool="demo_x")
    assert refused.value.detail["shape"] == "NoneType"


def test_a_single_branch_group_unwraps_while_a_multi_branch_group_stays() -> None:
    """拆壳只拆「裹了一支」的组，且**拆到底**；两支以上原样交回。

    多支不拆是刻意的：拿第一支冒充全部，`detail["cause"]` 就从「有一组错」变成「有一个错」，
    而那一组里其余几支恰恰是排查要看的（模块 docstring 第 2 条的后半）。嵌套那一发是 anyio
    task group 的真实形状——它会把子任务的错再裹一层。
    """
    inner = ValueError("底下那一条")
    assert _unwrap_group(ExceptionGroup("只裹了一支", [inner])) is inner
    assert _unwrap_group(ExceptionGroup("外", [ExceptionGroup("内", [inner])])) is inner
    two = ExceptionGroup("两支", [inner, KeyError("另一支")])
    assert _unwrap_group(two) is two


def test_the_optional_connection_keys_are_omitted_not_nulled() -> None:
    """`env` / `cwd` 没给就**不出现在**连接里；给了才带上，且键名钉死。

    这是 `connection()` 那条「省略而不是传 None」的唯一锚——它写在 docstring 里，而 TypedDict
    的 `NotRequired` 没有任何运行期检查（返回类型是 `dict[str, Any]`，理由见那个 docstring）。
    """
    plain = StdioServer(server="demo", command="true").connection()
    assert "env" not in plain
    assert "cwd" not in plain
    given = StdioServer(
        server="demo", command="true", env={"A": "1"}, cwd=Path("/tmp")
    ).connection()
    assert given["env"] == {"A": "1"}
    assert given["cwd"] == Path("/tmp")


def test_a_child_that_never_answers_times_out_at_the_handshake() -> None:
    """进程真活着却不回 `initialize` ⇒ 报握手那一档，且到点就散不留会话。

    对手件是一句真 `sleep` 的解释器，不是替身：这**正是**运维会撞上的形状（打包产物 import 慢、
    server 自己等一个端口）。断言只钉 `stage`——本档不钉秒数（模块 docstring 第三条），
    超时成立这件事由「它返回了」证明，而不是由一个时长证明。
    """
    spec = StdioServer(
        server="demo",
        command=sys.executable,
        args=("-c", "import time; time.sleep(30)"),
    )
    with (
        pytest.raises(McpTransportError) as refused,
        mcp_stdio_session(spec, open_timeout=0.5) as quiet,
    ):
        quiet.discover()
    assert refused.value.detail["stage"] == "initialize"


def test_closing_twice_keeps_the_lifecycle_verdict(pidfile: str) -> None:
    """`close()` 幂等，且第二遍之后「会话已死」这句话照说。

    两种写法都会走到第二次：`with` 退出前自己 close 过一次，以及发现失败后 `__enter__` 内部
    已经 close 过。坏法不是崩，而是第二遍去 await 一个已关的循环——teardown 期多一条与结论
    无关的 warning。
    """
    with mcp_stdio_session(_spec(MCP_DEMO_PIDFILE=pidfile)) as live:
        live.discover()
        live.close()
        live.close()
        with pytest.raises(McpSessionClosedError):
            live.call("ping", {})


def test_an_already_classified_tool_error_is_not_rewrapped(
    session: McpStdioSession,
) -> None:
    """本族异常穿出 `_await` 时原样交回，不再包一层「传输失败」。

    **这一发的形状是合成的**（真往返今天交的是适配包系的错误，不是本仓的 `ToolExecutionError`），
    所以它钉的是「那条 except 在位」这件事：内容块规则一旦挪进 `_await` 的协程里，它抛的码
    就会被改写成 `stage: tools/call` 的传输失败，而「本通路接不了这种内容」与「这一发没通」
    是两种处置（规矩 10）。顶替在这里是可读的：断言同时判类型与「不是传输那一档」。
    """

    class ClassifiedTool:
        async def ainvoke(self, _payload: dict[str, Any]) -> Any:
            raise ToolExecutionError("已经分过类", detail={"marker": "keep"})

    session._converted["demo_classified"] = ClassifiedTool()
    with pytest.raises(ToolExecutionError) as raised:
        session.call("demo_classified", {})
    assert not isinstance(raised.value, McpTransportError)
    assert raised.value.detail["marker"] == "keep"
