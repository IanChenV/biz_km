r"""MCP 管理端的 HTTP 面：一枚列表、一枚手测，两枚都只交配置事实与账上的读数。

业务判断全在 `services/mcp/reads.py`（缺席怎么成格、allowlist 怎么归属、`env` 交什么），
这里只做三件事：把 `app.state` 上那三枚把手递进去、把值对象翻成键映射、把路径参数挡在形状里。
抄的是 `api/ops.py` 的**形状**（同为只读出口、同为裸 dict 成功体、同样不在端点侧写角色闸），
不是它的判据——本面多一枚**有副作用**的端点，那条差异全写在下面第一条。

五条只在端点成立的口径。

**一、探针那一枚的次序风险比列表那一枚高，而端点侧唯一该做的事是「什么都不先做」。**
角色闸住在服务层第一句（`.claude/rules/acl.md`「角色闸住服务层，不住端点」），本模块因此按
调用式扫应**零命中**角色闸。但这里比运维那一格多一层：路径参数 `{server}` 是客户端写的串，
如果端点为了「先回 404 再回 403」而先查一次存在性，就等于给不够格的人一台**服务名枚举器**
（404 与 403 两个码就能二分出配置里有哪些台）。所以本模块连那种「顺手的前置校验」都不写，
把查存的次序整个交给 `reads.probe_declared_server`——它排的是**闸 → 查存 → 锁 → 子进程**。
承重的用例不是「够格的人读得到」，而是**不够格的人打这两枚端点都得 403，且账一次都没被读、
一条子进程都没起**（量具 `before_cursor_execute`；caplog 在本仓恒空）。

**二、连不上是 200，不是 502。**
`services/mcp/wiring.py` 的裁定：探针没有「回答」可以少一批工具，所以 `MCP_SERVER_UNAVAILABLE`
那一族的降级码在这里不发；失败体现在 `verdict` / `stage` 两格上，响应体已经把坏说清楚了，
不构成静默（规矩 10）。反过来，**404 与 409 原样穿透**成信封：「配置里没有这台」与
「这台正在被测」是两句不同的话，把它们折成 200 + 一行读数就等于让界面去猜。

**三、`env` 的值一次都不出场，`command` 拼成完整命令行也不出场。**
`servers.py` 口径 4 的对外兑现点是 `reads.py`，而端点是它下面那一层：这里最容易犯的错是
「运维想看能直接复制的那一行」，于是把 `command` 与 `env` 拼成 `KEY=val cmd a b`——那一句
把键名格重新变成值格，绕过了读端所有的字段级断言。要那一行的人由界面自己按 `command` +
`args` 拼（那两格本来就是照交的配置事实）。

**四、成功体没有 `meta`：两枚端点都不分页。**
`AGENT_MCP_SERVERS` 是运维手写的短数组，`McpLedger` 每台每栏只留最近一次，两列都有天然上界。
`meta` 键全集因此一字不改（`tests/test_frontend_stub_contract.py` 那条 AST 反向闸）。

**五、键名与 `docs/api.md` 对拍只到 `data` 顶层，所以逐键显式渲染。**
`tests/test_api_docs.py` 那张字段表比的是 `data` 的**顶层键集**（三枚），`servers[]` 元素内部与
`turn` / `probe` 两格内部**没有机器闸**——因此不用 `dataclasses.asdict` 直出（里面有 tuple 与
`None`，且 `asdict` 会把「服务层多取一格」静默变成「对外多承诺一格」，与 `api/audit.py` 同一条
理由）。内部键的取舍以 `docs/api.md` 那两张表为准。

时间字段是 naive UTC 的 ISO 串，不带 `Z` 也不带 `+00:00`（与库里其余列同口径）——界面侧只许走
`frontend/src/api/time.ts` 那一根管子。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from ..core.db_sync import SessionDep
from ..llm.wiring import agent_mcp_allowed_tools_from_settings
from ..services.mcp import (
    McpServerRead,
    McpSourceRead,
    McpStatusRead,
    probe_declared_server,
    read_mcp_status,
)
from .identity import ActorDep

router = APIRouter(tags=["mcp"])


@router.get("/v1/mcp/servers")
def read_mcp_servers(request: Request, actor: ActorDep, session: SessionDep) -> dict[str, Any]:
    """MCP 管理端的列表：配了哪几台、各自最近一次测到什么、哪行 allowlist 没生效。

    空声明也是 200 且 `servers` 是空数组——默认部署压根没配 MCP，那一档要说的是「没配」，
    而 404 说的是「这枚端点不存在」，两者互顶会让界面把一件配置事实报成一个路由事实。

    **两栏读数（`turn` / `probe`）分得很开是有原因的**：前者是「最近一次真问答里这台连上了吗」，
    后者是「有人在管理端手点了一发」。合并成一栏「最近状态」，一次手测就会把一次问答的故障
    洗成绿色（`services/mcp/ledger.py` 模块头第 2 条）。

    **这是进程级事实而不是租户事实**：`AGENT_MCP_SERVERS` 是进程 env，库里没有一行租户键，
    所以另一租户的超管读到的是同一份声明（口径六在 `services/mcp/reads.py`）。它不是越权通路——
    闸只放行 `{super_admin}`——但它是**部署边界**的一部分，因此那句「机器不许直接暴露公网」
    在这里同样承重。
    """
    status = _read_status(request, actor, session)
    return {"success": True, "data": _status_body(status)}


@router.post("/v1/mcp/servers/{server}/probe")
def probe_mcp_server(
    request: Request,
    actor: ActorDep,
    session: SessionDep,
    server: str,
) -> dict[str, Any]:
    """手点一发探针：只测这一台，交回**整枚元素**（不是只交那一行账）。

    副作用只有这一处，且它是**显式动作**：本端点会起一条子进程、走一次握手与一次
    `tools/list`，最坏阻塞到 `stdio.py` 的 20s 默认值。因此它不在列表端点里顺手做
    （一次页面刷新会变成 N 条子进程），也不做缓存（读端交出的是快照，不是结论）。

    返回体与列表里那一条同形，好让两枚端点共用同一个渲染器——「探针之后界面少了一格」
    这种坏法结构上不存在。写进账的是 `probe` 那一栏，`turn` 一字不动（用例
    `tests/test_mcp_reads.py::test_a_successful_probe_writes_only_the_probe_column`）。

    三种结局分得很开：**够格且查得着** ⇒ 200 + 那一行（连不上也在这一档，口径二）；
    **配置里没有这台** ⇒ 404 且不回显那串名字；**同一台正被另一发占着** ⇒ 409。
    """
    row = probe_declared_server(
        session,
        tenant_id=actor.tenant_id,
        operator_id=actor.actor_user_id,
        servers=request.app.state.mcp_servers,
        allowed=agent_mcp_allowed_tools_from_settings(request.app.state.settings),
        max_chars=request.app.state.settings.agent_tool_result_max_chars,
        ledger=request.app.state.mcp_ledger,
        server=server,
    )
    return {"success": True, "data": _server_body(row)}


def _read_status(request: Request, actor: ActorDep, session: SessionDep) -> McpStatusRead:
    """两枚端点共用的那一次读端调用：把手上的三枚东西原样递进服务层。

    `Settings` 翻成标量发生在这里而不是服务层（定案 8 那条「配置只能由装配点翻译成标量
    交进来」，`services/mcp/**` 因此禁 import `kb.core.config`，由
    `tests/test_agent_layering.py` 第 5 节钉）。两枚端点各自翻一次而不是拼一份共享字典，
    是为了让「探针多带一个参数」这件事在 diff 上看得见。
    """
    return read_mcp_status(
        session,
        tenant_id=actor.tenant_id,
        operator_id=actor.actor_user_id,
        servers=request.app.state.mcp_servers,
        allowed=agent_mcp_allowed_tools_from_settings(request.app.state.settings),
        ledger=request.app.state.mcp_ledger,
    )


def _status_body(status: McpStatusRead) -> dict[str, Any]:
    """`McpStatusRead` → 对外三键。次序即 `docs/api.md` 那张表的次序。"""
    return {
        "generated_at": status.generated_at.isoformat(),
        "servers": [_server_body(item) for item in status.servers],
        "unassigned_rows": list(status.unassigned_rows),
    }


def _server_body(server: McpServerRead) -> dict[str, Any]:
    """一台声明 → 对外八键。两枚端点共用，所以键集不可能分叉。

    `args` / `env_keys` / `allowed_rows` 交**数组**而不是逗号串：那一格是一集，不是一个串，
    拼成串就把「`-x` 与 `beta` 是两个参数」这条命令行结构压平（`api/ops.py:_tally` 同族理由——
    数组才保得住服务层钉好的次序）。`cwd` 交 `null` 而不是空串：后者说的是「就是当前目录」，
    而配置里那一格没写时含义是「继承本进程」，两件事（规矩 10）。
    """
    return {
        "server": server.server,
        "command": server.command,
        "args": list(server.args),
        "cwd": server.cwd,
        "env_keys": list(server.env_keys),
        "allowed_rows": list(server.allowed_rows),
        "turn": _source_body(server.turn),
        "probe": _source_body(server.probe),
    }


def _source_body(source: McpSourceRead) -> dict[str, Any]:
    """一栏读数 → 对外八键。`None` 原样交出去，不折成 0 / 空串 / 空数组。

    这一格是全模块最短也最容易写坏的一段：`or 0` 一下就能过类型检查，而那正是把「没测过」
    说成「测过而一条都没发现」（`services/mcp/reads.py` 口径二）。缺席与零值两档在这里
    逐字同形，只在场一次。
    """
    return {
        "verdict": source.verdict,
        "at": None if source.at is None else source.at.isoformat(),
        "elapsed_ms": source.elapsed_ms,
        "discovered": source.discovered,
        "bridged": source.bridged,
        "denied_count": source.denied_count,
        "unused": None if source.unused is None else list(source.unused),
        "stage": source.stage,
    }


__all__ = ["probe_mcp_server", "read_mcp_servers", "router"]
