r"""MCP 接进**问答链路**：一次真问答里连了几次 MCP，没连上时账与码落在哪一栏。

**证明范围**（规矩 24）：SQLite 文件库 + `SearchStub` + `StubEmbedder` + `AgenticChatStub`
（决策与生成两半都是替身）+ **真 stdio 子进程**（`tests/mcp_demo_child.py`）。所以这一族证的是
**接线**：`app.state` 上那两枚把手真被 `_run_agent` 读到、`with mcp_turn(...)` 的作用域真罩住了
图执行、每轮那笔账真写进 `SOURCE_TURN` 那一栏而不是探针栏。它**不**证：真百炼自己会不会挑中一枚
远端工具（属 `*_server.py` 那一档，在册未跑）、真第三方 server 的鉴权与热更新（零实现）、
跨副本的账（本属进程内，`rules/http-entry.md` 那句「跨副本不可聚合」同族）。

档位与 `tests/test_mcp_stdio.py` / `tests/test_mcp_wiring.py` 一致：**默认门禁 + 真子进程**，
不要容器、不要凭据、不要 `RUN_INTEGRATION`。三层各测各的一跳，不互相顶替——
传输契约在 stdio、四档 verdict 与寿命在 wiring、**跳数与码的流向**在这一层。

八发各自挡一种坏法（逐条对应 `resume/project-roadmap.md` 任务 6 的验收句）：

1. 接上了却没账（工具调用被拒成「未知工具」而响应帧一字不变）。
2. 有账但写错栏（问答顶掉管理员手测那一格，规矩 10 不许互顶）。
3. 一次问答付了两次发现（「连了几次 MCP」重新变得不可数）。
4. 一台没接上就整轮失败，或整轮成功却**没有**降级码。
5. 把配置事实折进 `tool_unavailable` ⇒ 拒答话术指向错误的处置人。
6. 默认档（`AGENT_MCP_SERVERS=""`）被接线顺手变成一次真连接。
7. `max_chars` 取自配置而不是字面量。
8. 「哪行 allowlist 没生效」在真链路上第一次有读者。

**预期红位置**（规矩 24 要求写成可对照的一句话）。2026-12-22 首通红 **7 failed / 1 passed**，
七处红同一成因——`api/chat.py:_run_agent` 还没有 `with mcp_turn(...)`。逐发红在哪一格：

- 第 1/3/7 发红在**工具行的 `detail["ok"]`**：分别是 `[True, False] != [True, True]`、
  `[True, False, False] != [True, True, True]`、远端那一行 `False is not True`。
  第 1/3 发那句 `codes` 断言排在它之后，因此今天还没走到。
- 第 2/8 发红在 **`mcp_ledger.attempt(server, source="turn")` 返回 `None`**，
  红话逐字是「demo 这一轮问答没在 turn 栏留下账」。
- 第 4/5 发红在 **`done["degraded_codes"]` 里没有 `mcp_server_unavailable`**：第 4 发拿到
  `["tool_unavailable"]`（未注册工具那一族顶了上来），第 5 发拿到 `[]`（零证据那一支连一枚码
  都没有）。**第 5 发的 `refusal_reason == "no_relevant_sources"` 在 RED 档就已成立**，
  它不是本发的红点——本发钉的是「接线后不许把它改口成 `tool_queries_unresolved`」。

第 6 发**今天就是绿的**（默认档本来就全拒），翻绿那一通它必须仍然绿——它是本文件的负对照。

**但「没有一条红是断言写歪」这句被翻绿那一通否证了一处**（规矩 24 那条同族教训的第二次落地）：
第 1 发在 GREEN 档仍红一次，红的不是接线而是**本发自己对脱敏判据的描述**——它断
「`接线` 不含空白所以原样进账」，而 `_is_safely_recordable` 的判据是 ASCII 白名单 fullmatch。
那通红与「坏行为未修」那一档在摘要里逐字同形（同一条 `AssertionError`、同一发用例名），
只有翻绿之后才分得开。修正后的口径与两枚对照写在第 1 发的 docstring 里。

另有一条与本格立项时的预期**不同**的实测形状（写在这里以免下一位按错误预期读红话）：
未注册工具那一条审计行的 `target_id` **不是** `<unknown>`——`reflow.trace_name` 只把**不合
`NAME_PATTERN`** 的名字折成 `<unknown>`，而 `demo_echo_text` 是合法形状。所以接线前后的判别依据
是 `ok` 与 `codes` 两格，不是工具名那一格。
"""

from __future__ import annotations

import json
import sys
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from kb.api.chat import CHAT_MODE_AGENT
from kb.db.models.audit import AuditLog
from kb.services.agent.tools.clamp import MIN_MODEL_TEXT_CHARS
from kb.services.generation.outcome import GenerationCode
from kb.services.mcp import (
    SOURCE_PROBE,
    SOURCE_TURN,
    VERDICT_CONNECTED,
    VERDICT_UNREACHABLE,
)
from stubs import assistant_with_calls, assistant_with_text
from test_api_agent import _AGENT_SEARCH_QUERY, _audit_rows, agent_world
from test_api_chat import ANSWER, World, frame_of, frames_of, names

DEMO_CHILD = Path(__file__).parent / "mcp_demo_child.py"

#: 夹具声明的工具全集枚数（同 `tests/test_mcp_wiring.py` 那一份）。**不在这里重抄名单**：
#: 那份住在 `test_mcp_stdio.py`，跨文件取私有常量会让两份门禁文件互相牵着跑。只钉枚数，
#: 于是「夹具加了一枚工具」在本档也是一次当场红，而不是一个悄悄长大的期望值。
DISCOVERED_ROWS = 13

UNAVAILABLE = GenerationCode.MCP_SERVER_UNAVAILABLE.value
TOOL_UNAVAILABLE = GenerationCode.TOOL_UNAVAILABLE.value
TRUNCATED = GenerationCode.TOOL_OUTPUT_TRUNCATED.value

MCP_QUERY = "接线"

#: 交给远端工具的参数：**ASCII 短串**，于是它过得了 `outcome._is_safely_recordable`
#: 的白名单（`[A-Za-z0-9_-]{1,32}`）而逐字留在 `audit_log.detail` 上。选它而不是中文串的理由
#: 写在第 1 发的 docstring——「原样进账」与「被遮」是两个事实，必须各由一枚对照钉住。
MCP_ARGUMENT = "wiring-check-01"

#: 第 7 发要的那段远端正文：够长（远超 `MIN_MODEL_TEXT_CHARS` 与 `tool_result_max_chars`），
#: 于是「裁短」必然发生。**它在审计行上是被遮的**（中文过不了 ASCII 白名单，见上面那枚常量），
#: 而第 7 发断的是**工具输出**的长度与码，不是 `detail["arguments"]`——别把这两格混为一谈，
#: 更不要为了「让参数逐字可见」把这里换成 ASCII 串（那会把第 7 发要证的「超长被裁」换成另一件事）。
LONG_QUERY = MCP_QUERY * 120


def _demo_entry(server: str = "demo") -> dict[str, Any]:
    """一行拉起夹具进程的配置。

    **刻意不写 `env`**：`StdioServer.env=None` 时那一整枚键在连接里**省略**
    （`stdio.py:StdioServer.connection`），适配包继承本进程环境的一个子集。把 `os.environ`
    序列化进这行 JSON 会把本机凭据写进测试产物与 `app.state`，而这里要证的只是「配了哪台」，
    不是「带什么环境」。`command` 用绝对路径，因此不依赖 `PATH`。
    """
    return {"server": server, "command": sys.executable, "args": [str(DEMO_CHILD)]}


def _ghost_entry(server: str = "ghost") -> dict[str, Any]:
    """可执行文件不存在的一台：握手**当场**失败，不是等满 20s（同 `test_mcp_wiring.py`）。"""
    return {"server": server, "command": str(DEMO_CHILD.parent / "no-such-mcp-server")}


@contextmanager
def mcp_world(
    tmp_path: Path,
    decisions: Sequence[Any],
    *,
    servers: Sequence[Mapping[str, Any]],
    allowed: str,
    **settings_kwargs: Any,
) -> Iterator[World]:
    """把 server 声明与 allowlist **经配置**接进来，而不是经注入件。

    这两格没有注入位，也不该有：`app.state.mcp_servers` 的唯一构造点是 `main.create_app` 里
    那次 `parse_agent_mcp_servers(settings.agent_mcp_servers)`（与 `breaker` 同一族口径——
    把手不是注入位，`tests/test_api_wiring.py` 钉的参数名集合一字不改）。走 `settings_kwargs`
    因此不是偷懒，而是**唯一**不绕开生产解析通路（形状闸、重名闸、坏配置让进程起不来）的写法。
    """
    with agent_world(
        tmp_path,
        decisions,
        settings_kwargs={
            "agent_mcp_servers": json.dumps(list(servers)),
            "agent_mcp_allowed_tools": allowed,
            **settings_kwargs,
        },
    ) as world:
        yield world


def _ask_remote(tool: str, arguments: Mapping[str, Any]) -> tuple[Any, ...]:
    """一拍要两枚工具（知识库 + 远端），第二拍由 `DecisionStub` 越界取末项收尾。

    写成函数而不是模块常量：`add_messages` 按 id 合并，两发请求复用同一条消息对象会互相吃掉
    （`test_api_agent.py` 模块头同一条）。带上 `kb_search` 是为了让**有证据**那一支成立——
    否则每次都在测拒答分支，而本文件要读的是正常答案的 `degraded_codes`。
    """
    return (
        assistant_with_calls(
            [
                ("kb_search", {"query": _AGENT_SEARCH_QUERY}, "call-kb"),
                (tool, dict(arguments), "call-remote"),
            ]
        ),
    )


def _ask_two_remote() -> tuple[Any, ...]:
    """同一拍要两枚**远端**工具：这是「一轮一次发现」唯一的可数形状。"""
    return (
        assistant_with_calls(
            [
                ("kb_search", {"query": _AGENT_SEARCH_QUERY}, "call-kb"),
                ("demo_count", {}, "call-count"),
                ("demo_echo_text", {"query": MCP_QUERY}, "call-echo"),
            ]
        ),
    )


def _tool_rows(world: World, response: Any) -> list[AuditLog]:
    """本轮落下的工具账（按 `id` 序，即派发序）。

    借用 `test_api_agent._audit_rows` 而不是在这里重写：`created_at` 只有秒精度，
    一次问答串行跑三枚工具落在同一秒是常态，**唯一的定序依据是那一列 `id`**——重写一份
    按 `created_at` 排的版本，会让本文件的顺序断言红在量具上而不是红在接线上。
    """
    with world.factory() as session:
        return _audit_rows(session, response.headers["x-request-id"])


def _ledger(world: World) -> Any:
    return world.app.state.mcp_ledger


def _turn_row(world: World, server: str) -> Any:
    """问答那一栏的账。缺席就是红——**红话要说清是缺席而不是别的**。"""
    row = _ledger(world).attempt(server, source=SOURCE_TURN)
    assert row is not None, f"{server} 这一轮问答没在 turn 栏留下账"
    return row


# --------------------------------------------------------------------------------------
# 接上了：工具真的打得通，且账、码、帧三处说的是同一件事
# --------------------------------------------------------------------------------------


def test_a_declared_server_reaches_the_answer_and_books_a_tool_row(tmp_path: Path) -> None:
    """声明 + 放行的一枚远端工具**进了注册表、真跑通、账上带它的名字**。

    这一发是路线图那句「一次真问答里连了几次 MCP」的兑现方。三格各挡一种坏法：
    `target_id` 挡「压根没接」（未注册 → 第 2 道闸拒执）；`ok` 与 `codes` 挡「接了但会话已关」
    （出块即死那一档，`McpSessionClosedError` 会折成 `tool_unavailable`，与「没接上」同码同形）；
    `arguments` 挡「脱敏把远端参数一起遮了」。

    **`arguments` 那一格在本发首跑时改过一次口径**（规矩 24 那条「RED 档不检验判据自身的自洽性」）：
    立项时写的是「`接线` 不含空白所以原样留在账上」，实测它是 `<masked:2 chars>`——因为
    `outcome._is_safely_recordable` 的判据是**ASCII 标识符白名单 fullmatch**
    （`[A-Za-z0-9_-]{1,32}`），不是「含不含空白」。方向因此是反的：**中文串即便一个空白都没有也被遮**，
    而 `rules/agent.md` 那句「把含空白的串遮成 `<masked:N chars>`」是对判据的误述（已就地改口）。
    所以这一格改用两枚对照而不是单枚断言：远端参数取一枚 ASCII 短串（原样进出，证「接上了且
    真的把参数发给了远端」），同一轮里 `kb_search` 的中文问句必须被遮（证脱敏仍然在岗，
    不是「MCP 那一路另开了一条不脱敏的出口」）。**只留正对照那一半，就会放过「本层根本不脱敏」。**
    """
    with mcp_world(
        tmp_path,
        _ask_remote("demo_echo_text", {"query": MCP_ARGUMENT}),
        servers=(_demo_entry(),),
        allowed="demo_echo_text",
    ) as world:
        world.arm(0, 1)
        response = world.post(mode=CHAT_MODE_AGENT)
        done = frame_of(frames_of(response), "done")
        rows = _tool_rows(world, response)

        assert [row.target_id for row in rows] == ["kb_search", "demo_echo_text"]
        assert [row.detail["ok"] for row in rows] == [True, True]
        assert [row.detail["codes"] for row in rows] == [[], []]
        assert rows[0].detail["arguments"] == {
            "query": f"<masked:{len(_AGENT_SEARCH_QUERY)} chars>"
        }
        assert rows[1].detail["arguments"] == {"query": MCP_ARGUMENT}
        assert done["content"] == ANSWER
        assert done["degraded_codes"] == []


def test_the_turn_books_its_own_ledger_column_not_the_probe_one(tmp_path: Path) -> None:
    """一轮问答写的是 `turn` 那一栏，**探针那一栏仍是空的**。

    两栏各挡一半：漏写 `turn` 栏，管理端那句「最近一次问答连上了没有」永远读不到东西；
    而写进 `probe` 栏会把管理员手测的那一发顶掉——问「配了哪台」与问「我刚点的那次探针成没成」
    是两个问题，指向不同动作（规矩 10）。四个数是这一发的正文：`discovered` 来自一次真
    `tools/list`，`bridged` 来自桥的放行判据，`denied_count` 是两者之差——**只断其中一枚
    就能在另外两枚写错时绿过去**。
    """
    with mcp_world(
        tmp_path,
        _ask_remote("demo_echo_text", {"query": MCP_QUERY}),
        servers=(_demo_entry(),),
        allowed="demo_echo_text",
    ) as world:
        world.arm(0, 1)
        world.post(mode=CHAT_MODE_AGENT)

        row = _turn_row(world, "demo")
        assert row.verdict == VERDICT_CONNECTED
        assert row.discovered == DISCOVERED_ROWS
        assert (row.bridged, row.denied_count) == (1, DISCOVERED_ROWS - 1)
        assert row.discovered == row.bridged + row.denied_count
        assert row.unused == ()
        assert row.stage == ""
        assert _ledger(world).attempt("demo", source=SOURCE_PROBE) is None
        assert _ledger(world).snapshot(source=SOURCE_PROBE) == ()


def test_one_turn_pays_one_discovery_for_two_tool_calls(tmp_path: Path) -> None:
    """**一次发现 = 一次往返 = 一笔可数的账**，在 HTTP 档上第一次成立。

    同一拍要两枚远端工具。若接线把会话做成「每次调用现开一条」（最像合法 Python 的写法），
    三行账照样全绿、响应帧一字不变，而 `discovered` 会翻倍——那一格是「一次问答连了几次 MCP」
    这个问题的**唯一**读数位置，所以钉它而不是钉耗时或进程数。

    `agent_max_tool_calls` 调到 6 而不是用默认的 3：三枚调用恰好贴着上界跑，将来加第四枚工具时
    这一发该红在「多了一次发现」上，而不是红在额度闸上。
    """
    with mcp_world(
        tmp_path,
        _ask_two_remote(),
        servers=(_demo_entry(),),
        allowed="demo_count,demo_echo_text",
        agent_max_tool_calls=6,
    ) as world:
        world.arm(0, 1)
        response = world.post(mode=CHAT_MODE_AGENT)
        rows = _tool_rows(world, response)

        assert [row.target_id for row in rows] == ["kb_search", "demo_count", "demo_echo_text"]
        assert [row.detail["ok"] for row in rows] == [True, True, True]

        row = _turn_row(world, "demo")
        assert row.discovered == DISCOVERED_ROWS
        assert row.bridged == 2


# --------------------------------------------------------------------------------------
# 没接上：一台坏掉不抬成整轮失败，也不静默成一次成功
# --------------------------------------------------------------------------------------


def test_an_unreachable_server_degrades_the_answer_without_breaking_it(tmp_path: Path) -> None:
    """一台连不上 ⇒ 答案照出 + 一枚降级码 + **那一台自己的账**。

    两个方向各有一半：把配置事实抬成 500 是让运维的一次笔误变成用户的一次故障；
    而整轮静默少一台是让管理端以为接上了。两栏分开是这一发的重点——
    `ghost` 那行说的是「这台没连上」，`demo` 那行说的是「那台连上了」，并成一档就只剩下废话。
    """
    with mcp_world(
        tmp_path,
        _ask_remote("demo_echo_text", {"query": MCP_QUERY}),
        servers=(_ghost_entry(), _demo_entry()),
        allowed="demo_echo_text",
    ) as world:
        world.arm(0, 1)
        response = world.post(mode=CHAT_MODE_AGENT)
        done = frame_of(frames_of(response), "done")

        assert done["content"] == ANSWER
        assert done["degraded_codes"] == [UNAVAILABLE]
        assert _turn_row(world, "demo").verdict == VERDICT_CONNECTED

        ghost = _turn_row(world, "ghost")
        assert ghost.verdict == VERDICT_UNREACHABLE
        assert ghost.stage == "initialize"
        assert (ghost.discovered, ghost.bridged, ghost.denied_count) == (0, 0, 0)
        assert ghost.unused == ()


def test_the_mcp_code_never_becomes_an_internal_system_failure(tmp_path: Path) -> None:
    """`mcp_server_unavailable` **不许**并进 `_TOOL_CODES`——这一发是那条口径的唯一锚。

    现场挑的是最窄的一格：唯一的 server 没连上、索引不 arm（零证据）、决策不再要任何工具。
    于是 `finish_outcome` 的归因分派只可能由那一枚码决定：并进去 ⇒ 拒答话术翻成
    「内部系统没回」（`tool_queries_unresolved`，处置人是查网关），而真因是配置里那台没接上
    （处置人是改 `AGENT_MCP_SERVERS`）。**两档指向不同的旋钮**，规矩 10 正是要挡这件事。

    它与第 4 发方向相反且不可互顶：第 4 发在有证据那一支读 `degraded_codes`，本发读的是
    `refusal_reason`——同一枚码在两个出口上分别是「一句附加说明」与「一句归因结论」。
    """
    with mcp_world(
        tmp_path,
        (assistant_with_text(""),),
        servers=(_ghost_entry(),),
        allowed="ghost_echo_text",
    ) as world:
        frames = frames_of(world.post(mode=CHAT_MODE_AGENT))
        done = frame_of(frames, "done")

        assert names(frames) == ["meta", "done"]
        assert done["refusal_reason"] == "no_relevant_sources"
        assert done["degraded_codes"] == [UNAVAILABLE]


# --------------------------------------------------------------------------------------
# 默认档与那行没生效的 allowlist
# --------------------------------------------------------------------------------------


def test_an_undeclared_deployment_leaves_no_ledger_row_and_no_code(tmp_path: Path) -> None:
    """`AGENT_MCP_SERVERS=""` 时**逐字仍是接线前那个形状**：未注册、零账、没有新码。

    本文件唯一一发**今天就是绿的**用例（负对照）。它钉的是接线最坏的那一种副作用——
    让一次默认部署凭空多出一轮连接、一笔空账、一枚用户看得见的降级码。三格分头断：
    注册表里没有那枚工具（`codes` 是 `tool_unavailable` 而**不是** `mcp_server_unavailable`）、
    账里那一栏为空、声明表为空。

    **射程要说窄**：路线图那句「默认档 ⇒ 零子进程」不在这一发上证。`mcp_turn` 的
    `session_factory` 默认值在 **def 期**绑定，HTTP 层换不掉它，所以在这里没有可计数的位置；
    「压根没构造会话」由 `tests/test_mcp_wiring.py::
    test_an_empty_declaration_never_constructs_a_session` 经那条注入缝证。本发只主张账、码、
    声明三格——这也是它翻绿后必须仍然绿的原因。
    """
    with agent_world(tmp_path, _ask_remote("demo_echo_text", {"query": MCP_QUERY})) as world:
        assert world.app.state.mcp_servers == ()
        assert _ledger(world).declared == ()

        world.arm(0, 1)
        response = world.post(mode=CHAT_MODE_AGENT)
        done = frame_of(frames_of(response), "done")
        rows = _tool_rows(world, response)

        assert [row.target_id for row in rows] == ["kb_search", "demo_echo_text"]
        assert [row.detail["ok"] for row in rows] == [True, False]
        assert [row.detail["codes"] for row in rows] == [[], [TOOL_UNAVAILABLE]]
        assert done["degraded_codes"] == [TOOL_UNAVAILABLE]
        assert _ledger(world).snapshot(source=SOURCE_TURN) == ()


def test_the_bridged_tool_respects_the_configured_character_cap(tmp_path: Path) -> None:
    """`max_chars` 取的是 `settings.agent_tool_result_max_chars`，不是桥的出厂默认 1200。

    判据是**截断码落在那一行的账上**：把配置压到 `MIN_MODEL_TEXT_CHARS`（容得下话术的最窄一格，
    再窄桥就在构造期拒——那是 `gate_rejected` 而不是截断），远端回一段 240 字的正文，
    于是这一行必然带 `tool_output_truncated`。若接线把额度写成字面量 1200，本发当场红。

    `kb_search` 那一行**同样**会被裁（同一枚额度喂三处），所以本发只断远端那一行——
    断两行会把「检索正文也超长」这条与 MCP 无关的事实钉进本用例。
    """
    with mcp_world(
        tmp_path,
        _ask_remote("demo_echo_text", {"query": LONG_QUERY}),
        servers=(_demo_entry(),),
        allowed="demo_echo_text",
        agent_tool_result_max_chars=MIN_MODEL_TEXT_CHARS,
    ) as world:
        world.arm(0, 1)
        response = world.post(mode=CHAT_MODE_AGENT)
        done = frame_of(frames_of(response), "done")
        rows = _tool_rows(world, response)

        remote = rows[1]
        assert remote.target_id == "demo_echo_text"
        assert remote.detail["ok"] is True
        assert remote.detail["codes"] == [TRUNCATED]
        assert done["content"] == ANSWER
        assert done["degraded_codes"] == [TRUNCATED]


def test_an_allowlist_row_that_matches_nothing_is_booked_without_failing_the_turn(
    tmp_path: Path,
) -> None:
    """「哪行 allowlist 没生效」在真链路上有读数，且它不是故障。

    `typo_missing` 谁都不该挡：图照常跑、远端那枚工具照样接上、本轮**没有**降级码——
    那一码说的是「这台没接上」，而这里这台接上了。没有这一发，管理端第五问就只能靠
    `tests/test_mcp_wiring.py` 里那一发替身级读数撑着，而运维在产线上永远看不到它。

    `unused` 交的是**我们**写的名字（不是远端写的），因此它可以进账；被拒的那批只进日志，
    两件事各指向一个旋钮（改 allowlist 那一行 vs 换一台 server），合一个数就丢了线索。

    **2026-12-22 的 D 格把这一格的答案搬了家，本发随之改口（改断言不改实现）**：`_hop` 现在只把
    **属于本台**的 allowlist 行交给桥，而 `typo_missing` 不属于任何一台，于是它在桥眼里根本不存在，
    账上的 `turn.unused` 从 `("typo_missing",)` 变成 `()`。**不要把它读成「那一行不再被记账」**——
    它改由 `services/mcp/reads.py` 按静态事实算成 `unassigned_rows`（同一件事的两半：一台都没认领的
    行，桥报不出来而读端报得出，因为读端看得见整张声明表）。所以本发钉的从此是**「账上不虚报」**：
    桥没算过的东西不许出现在账上，否则管理端会对着一行写错的 allowlist 说「全都生效了」。
    用例名里的 is_booked 因此指的是读端那一栏，不是 `turn` 栏——**不改名**是因为
    `docs/progress/p8-round3.md` 的 M4 那行按这个名字引了一条 dated 读数（与 `rules/http-entry.md`
    那条 whoami 名字债同族）。
    `unassigned_rows` 的逐格断言在 `tests/test_mcp_reads.py`。
    """
    with mcp_world(
        tmp_path,
        _ask_remote("demo_echo_text", {"query": MCP_QUERY}),
        servers=(_demo_entry(),),
        allowed="demo_echo_text,typo_missing",
    ) as world:
        world.arm(0, 1)
        response = world.post(mode=CHAT_MODE_AGENT)
        done = frame_of(frames_of(response), "done")

        row = _turn_row(world, "demo")
        assert row.verdict == VERDICT_CONNECTED
        # 收窄到本台之后，桥收到的是 `demo_echo_text` 一行，`typo_missing` 压根没交出去。
        # 空 tuple 在这里是**证据**而不是缺席：`connected` 那一档的 `unused` 是算过的结果，
        # 而它算的是「本台认领的行里没生效的那些」——本台只认领了一枚且它接上了，所以为空。
        assert row.unused == ()
        assert row.bridged == 1
        assert done["content"] == ANSWER
        assert done["degraded_codes"] == []
