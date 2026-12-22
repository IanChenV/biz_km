"""MCP 接线层的第一组**真往返**读数（真子进程驱动的 `mcp_turn`）。

档位与 `tests/test_mcp_stdio.py` 一致：**默认门禁 + 真子进程**，不要容器、不要凭据、
不要 `RUN_INTEGRATION`。它跑的是**传输与桥接的那一跳**，不跑图、不跑 HTTP——
「一次问答里连了几次 MCP」属于 `tests/test_api_agent_mcp.py`，那一档才有跳数。

三件先说清的口径：

- **对手件是本仓自写的 server**（`tests/mcp_demo_child.py`），所以这里证的是「接线层的四档
  verdict 在一台真好、一台真坏、一台真被闸挡的混合现场上确实分得开」，不是「某个真实第三方
  server 能接」。
- **断言只钉结构**（哪个 verdict、哪档 stage、四个数、码的种类），不钉秒数。握手在本机约
  0.3s，那个数由机器决定（规矩 24）。
- **`gate_rejected` 不是伪造出来的**：夹具里那枚驼峰工具名 `whoAreYou` 拼成全名后过不了
  `NAME_PATTERN`，于是「放行的工具过不了注册期闸」这条桥的硬规矩第 4 条在本档有一发真读数，
  而不是拿一个假异常顶替。

预期红位置（规矩 24：RED 档不检验判据自身的自洽性，所以要写成可对照的一句话）：
**本文件十发全红在收集期的同一处 `ImportError`——
`cannot import name 'wiring' from 'kb.services.mcp'`（先撞包级 re-export，
再撞 `cannot import name 'mcp_turn' from 'kb.services.mcp.wiring'`），
即那个模块还不存在；不是任何一条断言失败。**翻绿那一通里，红应当逐发迁移到
「`chat.py` 还没接」那一条上（在 `tests/test_api_agent_mcp.py`），而不是留在这里。
"""

from __future__ import annotations

import os
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from kb.db.models.common import utc_now
from kb.services.agent.context import ActorContext
from kb.services.agent.mcp import REMOTE_HEADER
from kb.services.agent.tool import ToolExecutionError
from kb.services.generation.outcome import GenerationCode
from kb.services.mcp import (
    SOURCE_TURN,
    VERDICT_CONNECTED,
    VERDICT_GATE_REJECTED,
    VERDICT_UNREACHABLE,
    McpLedger,
    StdioServer,
    declared_server_names,
    wiring,
)
from kb.services.mcp.wiring import mcp_turn
from kb.services.retrieval.principals import PrincipalView

DEMO_SERVER = Path(__file__).parent / "mcp_demo_child.py"

#: 夹具声明的工具全集枚数。它**不在**这里重抄名单（那份住在 `test_mcp_stdio.py`，
#: 而 `tests/` 不是包，跨文件取私有常量会让两个门禁文件互相牵着跑）——只钉枚数，
#: 于是「夹具加了一枚工具」在本档也是一次当场红，而不是一个悄悄长大的期望值。
DISCOVERED_ROWS = 13

#: 桥的额度，与 `test_mcp_stdio.py` 同档：比 `MIN_MODEL_TEXT_CHARS` 宽，
#: 这样本格测的只有接线，不是截断。
MAX_CHARS = 1_000

UNAVAILABLE = GenerationCode.MCP_SERVER_UNAVAILABLE.value


def _spec(name: str = "demo", **extra_env: str) -> StdioServer:
    """一行拉起夹具进程的配置。

    `env` 显式带上 `os.environ`：`StdioServer.env` 交下去的是**整份**环境（适配包不继承），
    只传 `MCP_DEMO_*` 会让子进程连 `PATH` 都没有——那是一条与本层无关的失败。
    """
    return StdioServer(
        server=name,
        command=sys.executable,
        args=(str(DEMO_SERVER),),
        env={**os.environ, **extra_env},
    )


def _ghost(name: str = "ghost") -> StdioServer:
    """可执行文件不存在的一台：握手**当场**失败，不是等满 20s。

    这个形状是本档 `unreachable` 的唯一来源，因此它必须真的起不来（而不是被 mock 成起不来）——
    「远端根本没连上」与「连上了但工具报错」在 verdict 上是两档，混掉的代价见模块头。
    """
    return StdioServer(server=name, command=str(DEMO_SERVER.parent / "no-such-mcp-server"))


def _ledger(*specs: StdioServer) -> McpLedger:
    """账的键集与声明同源（同 `main.create_app` 的装配式）。"""
    return McpLedger(declared_server_names(specs))


def _row(ledger: McpLedger, server: str) -> Any:
    row = ledger.attempt(server, source=SOURCE_TURN)
    assert row is not None, f"{server} 这一轮没留下账"
    return row


def _actor(user: int = 7) -> ActorContext:
    return ActorContext(
        tenant_id=1,
        actor_user_id=user,
        principal_view=PrincipalView(
            user_id=user, refs=(f"user:{user}",), dept_ids=(), label_ids=()
        ),
        request_id="req-wiring",
        session=object(),
    )


class _Sink:
    """替掉 `wiring.logger` 的收件处。

    **不用 caplog**：`core/logging.py` 配的是 `structlog.PrintLoggerFactory`，caplog 在本仓
    恒空——一个空断言比没有断言更糟（口径见 `rules/http-entry.md`）。
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def warning(self, event: str, **fields: Any) -> None:
        self.calls.append((event, fields))

    def info(self, event: str, **fields: Any) -> None:
        self.calls.append(("info:" + event, fields))

    def text(self) -> str:
        return " ".join(f"{event} {sorted(fields.items())}" for event, fields in self.calls)


class _RefusingFactory:
    """一台**不该被构造**的会话工厂：计数并被调用就红。

    它是「声明为空 ⇒ 零子进程」那条口径的注入缝。本仓不把 `psutil` 放进依赖，
    所以「压根没起进程」只能由「压根没构造会话」代替——这一窄一档的射程写在台账里。
    """

    def __init__(self) -> None:
        self.seen: list[str] = []

    def __call__(self, spec: StdioServer) -> Any:
        self.seen.append(spec.server)
        msg = f"零声明时不该为 {spec.server} 建会话"
        raise AssertionError(msg)


# ------------------------------------------------------------------ 成功那一档


def test_the_turn_yields_bridged_tools_and_a_connected_row() -> None:
    spec = _spec()
    ledger = _ledger(spec)
    with mcp_turn((spec,), allowed=["demo_echo_text"], max_chars=MAX_CHARS, ledger=ledger) as turn:
        assert [tool.spec.name for tool in turn.tools] == ["demo_echo_text"]
        assert turn.degraded_codes == ()

    row = _row(ledger, "demo")
    assert row.verdict == VERDICT_CONNECTED
    assert row.discovered == DISCOVERED_ROWS
    assert row.bridged == 1
    assert (row.discovered, row.bridged, row.denied_count) == (
        row.bridged + row.denied_count,
        row.bridged,
        DISCOVERED_ROWS - 1,
    )
    assert row.unused == ()
    assert row.stage == ""


def test_a_bridged_tool_round_trips_while_the_scope_is_open() -> None:
    """接上的工具在块内**真的打得通**：这是「交回的是活句柄」的唯一证据。

    只断 `turn.tools` 非空是不够的——一批已死的句柄在那个断言上同样成立，
    而它的症状是「接上了，每次调用都报会话已关闭」。
    """
    spec = _spec()
    with mcp_turn(
        (spec,), allowed=["demo_echo_text"], max_chars=MAX_CHARS, ledger=_ledger(spec)
    ) as turn:
        result = turn.tools[0].run({"query": "接线"}, _actor())
    assert result.ok is True
    assert result.model_text.startswith(REMOTE_HEADER)
    assert "远端收到：接线" in result.model_text


def test_a_bridged_tool_is_refused_once_the_scope_ends() -> None:
    """出块即死。这一发是「`with` 只罩到装配、没罩到 `run(`」那枚变异的**行为**锚。

    工具闭包绑的是那条会话，块一退会话就关；报错必须是**我方生命周期**那一档
    （`stage == "closed"`），不能被读成「远端坏了」。
    """
    spec = _spec()
    with mcp_turn(
        (spec,), allowed=["demo_echo_text"], max_chars=MAX_CHARS, ledger=_ledger(spec)
    ) as turn:
        tool = turn.tools[0]
    with pytest.raises(ToolExecutionError) as raised:
        tool.run({"query": "迟到的调用"}, _actor())
    assert (raised.value.detail or {})["stage"] == "closed"


# ------------------------------------------------------------------ 两档失败


def test_an_unreachable_server_costs_a_row_and_not_the_whole_turn() -> None:
    """一台连不上 ⇒ 该台 `unreachable` + 本轮带码，**其余照接、整轮不失败**。

    「整轮失败」是把配置事实抬成用户可见的 500；「静默少一台」是让运维以为接上了。
    两个方向各有一半在本发里。
    """
    good, bad = _spec(), _ghost()
    ledger = _ledger(good, bad)
    with mcp_turn(
        (good, bad), allowed=["demo_echo_text"], max_chars=MAX_CHARS, ledger=ledger
    ) as turn:
        assert [tool.spec.name for tool in turn.tools] == ["demo_echo_text"]
        assert turn.degraded_codes == (UNAVAILABLE,)

    assert _row(ledger, "demo").verdict == VERDICT_CONNECTED
    ghost = _row(ledger, "ghost")
    assert ghost.verdict == VERDICT_UNREACHABLE
    assert ghost.stage == "initialize"
    assert (ghost.discovered, ghost.bridged, ghost.denied_count) == (0, 0, 0)
    assert ghost.unused == ()


def test_a_qualified_tool_that_fails_the_gate_is_not_reported_as_unreachable() -> None:
    """放行的工具过不了注册期闸 ⇒ `gate_rejected`，而**不是**「连不上」。

    处置人不同（规矩 10）：那一档运维要改 `AGENT_MCP_ALLOWED_TOOLS` 摘掉那行，
    这一档要查那个 server 起不起来。并成一档就只剩下「查那个 server」这一句废话。
    """
    spec = _spec()
    ledger = _ledger(spec)
    with mcp_turn((spec,), allowed=["demo_whoAreYou"], max_chars=MAX_CHARS, ledger=ledger) as turn:
        assert turn.tools == ()
        assert turn.degraded_codes == (UNAVAILABLE,)

    row = _row(ledger, "demo")
    assert row.verdict == VERDICT_GATE_REJECTED
    assert row.discovered == DISCOVERED_ROWS
    assert row.bridged == 0


def test_the_two_failure_kinds_keep_two_rows_and_one_code() -> None:
    """同一轮里两档失败**并存**：账分两行，码只一枚。

    两件事方向相反，所以各占半句：并档会让「哪台为什么坏了」读不出来（`server` 是那一行
    的主键）；而按台数发码会让一次全挂的部署交出 N 枚同名码，把「一个旋钮」说成「N 件事」。
    """
    good, bad = _spec(), _ghost()
    ledger = _ledger(good, bad)
    allowed = ["ghost_echo_text", "demo_whoAreYou"]
    with mcp_turn((good, bad), allowed=allowed, max_chars=MAX_CHARS, ledger=ledger) as turn:
        assert turn.tools == ()
        assert turn.degraded_codes == (UNAVAILABLE,)

    assert _row(ledger, "ghost").verdict == VERDICT_UNREACHABLE
    assert _row(ledger, "demo").verdict == VERDICT_GATE_REJECTED


# ------------------------------------------------------------------ 那行没生效


def test_an_allowlist_row_that_matches_nothing_is_carried_on_the_row() -> None:
    """`unused` 是这张表存在的理由，而它**不是故障**。

    写裸名 `search`（不是全名 `demo_search`）匹配不到任何东西：图照常跑、模型永远看不见
    那个工具、配置里那一行却显得已生效。本轮的码集因此**不含**降级码——那一档说的是
    「这台没接上」，而这里每台都接上了。
    """
    spec = _spec()
    ledger = _ledger(spec)
    allowed = ["demo_echo_text", "demo_never_written", "typo_echo_text"]
    with mcp_turn((spec,), allowed=allowed, max_chars=MAX_CHARS, ledger=ledger) as turn:
        assert [tool.spec.name for tool in turn.tools] == ["demo_echo_text"]
        assert turn.degraded_codes == ()

    assert _row(ledger, "demo").unused == ("demo_never_written", "typo_echo_text")


def test_denied_tool_names_reach_the_log_and_never_the_caller(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """被拒的清单**只到日志**：它是远端写的名字，不该进响应体，也不该进交回的对象。

    留痕不静默（规矩 10）与不回显对外串（用户级隐私偏好）在这一发里是同一件事的两半，
    所以两半都断：日志里有 `demo_ping`，交回的东西里没有。
    """
    sink = _Sink()
    monkeypatch.setattr(wiring, "logger", sink)
    spec = _spec()
    with mcp_turn(
        (spec,), allowed=["demo_echo_text"], max_chars=MAX_CHARS, ledger=_ledger(spec)
    ) as turn:
        assert "demo_ping" not in repr(turn)

    logged = sink.text()
    assert "mcp_tools_denied" in logged
    assert "demo_ping" in logged


# ------------------------------------------------------------------ 零与时间


def test_an_empty_declaration_never_constructs_a_session() -> None:
    """`agent_mcp_servers=""` ⇒ 压根不进那一跳：零会话、零子进程、零账、零码。

    默认档必须**结构上**不发生，而不是「发生了但很快」——后者让一次默认部署
    每次都去 import 适配包并摸一遍文件系统。
    """
    factory = _RefusingFactory()
    ledger = McpLedger(declared_server_names(()))
    with mcp_turn(
        (),
        allowed=["demo_echo_text"],
        max_chars=MAX_CHARS,
        ledger=ledger,
        session_factory=factory,
    ) as turn:
        assert turn.tools == ()
        assert turn.degraded_codes == ()
    assert factory.seen == []
    assert ledger.snapshot(source=SOURCE_TURN) == ()


def test_the_row_is_stamped_by_the_wiring_layer_itself() -> None:
    """账那一行由**本层**读钟：`ledger.py` 模块头第五条口径是「本模块不读钟」。

    只断 `at` 落在调用窗口内，不断耗时秒数——本仓的秒数从来不是常数。
    """
    spec = _spec()
    ledger = _ledger(spec)
    before: datetime = utc_now()
    started = time.monotonic()
    with mcp_turn((spec,), allowed=["demo_ping"], max_chars=MAX_CHARS, ledger=ledger) as turn:
        assert [tool.spec.name for tool in turn.tools] == ["demo_ping"]
    row = _row(ledger, "demo")
    elapsed = int((time.monotonic() - started) * 1000)
    assert before <= row.at <= utc_now()
    # 一次真握手必然花到毫秒级：恒 0 说明本层把「没量」写成了「量到 0」。
    assert 0 < row.elapsed_ms <= elapsed + 10
