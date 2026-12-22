"""真 MCP 客户端通路：把一个外部 server 的工具清单交到 agent 层的桥手里。

这一层与 `services/agent/mcp.py` 的分工是一条**层界裁定**，不是目录习惯：

- **`services/agent/mcp.py` 管「远端说的是什么」**：全名 allowlist、`{server}_{}` 前缀、
  注册期闸门、远端正文的去毒与限量。它是纯函数层，不 import 任何 MCP 生态的包。
- **本包管「怎么真的连上」**：子进程、`initialize` 握手、`tools/list`、协程化调用的同步封套、
  会话生命周期与超时。真包 `langchain_mcp_adapters` 的 import **只住在这里**。
- 本包另外四格是接线的产物而非传输：**`servers.py`** 把 `AGENT_MCP_SERVERS` 那一行配置翻成
  `StdioServer` 声明（唯一住所，调用点唯一在 `main.create_app`），**`ledger.py`** 是「那台接没接上」
  这类结论的进程内存放点（每台每来源只留最近一次），**`wiring.py`** 是把两者与上面那条会话接成
  「一轮问答手里的一批工具」的那一跳（`mcp_turn`，寿命罩住整轮图执行），**`reads.py`** 是管理端
  的只读投影（把声明表与账拼成一份账面，并补上第四档 `never_probed`；它不起子进程，也不写账）。
  四者都不碰模型通路——下面那句「不住 `llm/`」的理由对它们同样成立。

为什么不是 `services/agent/` 里多一个文件：`tests/test_agent_layering.py` 的放行名单刻意不含
`langchain_mcp_adapters`（④ 的裁定，那条用例拿它当「不在名单里的第三方」的探针）。把真包 import
塞进 agent 层要么改掉那份名单、要么让 agent 层同时持有「契约」与「传输」两件事——而前者被特意
拆开的理由是「桥吃的是已归一化的发现清单」，拆掉的代价是那条边界用例从此失去探针。

为什么不住 `llm/`：`llm/` 是**模型**接入层（`classify → policy → run_call` 那一族的落点），
而 MCP server 不是模型通路——它的失败已经由 `llm/tool_attempt.py` 在工具那一跳统一记账，
本层再造一套重试/熔断就是规矩 6 要挡的第二入口。本层只交两样东西：一条活会话，
以及「到点没回」这一事实。
"""

from .ledger import (
    SOURCE_PROBE,
    SOURCE_TURN,
    VERDICT_CONNECTED,
    VERDICT_GATE_REJECTED,
    VERDICT_NEVER_PROBED,
    VERDICT_UNREACHABLE,
    McpAttempt,
    McpLedger,
    McpSource,
    McpVerdict,
)
from .reads import (
    McpServerRead,
    McpSourceRead,
    McpStatusRead,
    probe_declared_server,
    read_mcp_status,
)
from .servers import (
    declared_server_names,
    parse_agent_mcp_servers,
    server_named,
)
from .stdio import (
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
from .wiring import McpTurnResult, mcp_turn, probe_mcp_server

__all__ = [
    "DEFAULT_CALL_TIMEOUT_SECONDS",
    "DEFAULT_OPEN_TIMEOUT_SECONDS",
    "SOURCE_PROBE",
    "SOURCE_TURN",
    "VERDICT_CONNECTED",
    "VERDICT_GATE_REJECTED",
    "VERDICT_NEVER_PROBED",
    "VERDICT_UNREACHABLE",
    "McpAttempt",
    "McpLedger",
    "McpServerRead",
    "McpSessionClosedError",
    "McpSource",
    "McpSourceRead",
    "McpStaleSessionError",
    "McpStatusRead",
    "McpStdioSession",
    "McpTransportError",
    "McpTurnResult",
    "McpUnsupportedContentError",
    "McpVerdict",
    "StdioServer",
    "declared_server_names",
    "mcp_stdio_session",
    "mcp_turn",
    "parse_agent_mcp_servers",
    "probe_declared_server",
    "probe_mcp_server",
    "read_mcp_status",
    "server_named",
]
