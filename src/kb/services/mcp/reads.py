r"""MCP 管理端的读端：把「配置里声明了什么」与「账里最近一次测到什么」拼成一份账面。

对应 P8 第三轮 格 22 的 D 格。它回答的是五问，且**只有这五问**：

| 问 | 落在哪一格 | 证据来自 |
|---|---|---|
| 配了哪个 server | `McpServerRead` 前五格（`server`…`env_keys`） | 配置（`servers.py` 的声明） |
| 连没连上 | `turn.verdict` / `probe.verdict` | 账（`ledger.py`） |
| 发现几枚 | `*.discovered` | 账 |
| 哪枚被拒 | `*.bridged` / `*.denied_count` | 账 |
| 哪行 allowlist 没生效 | `*.unused` + `allowed_rows` + `unassigned_rows` | 配置与账**各一半** |

最后一问是这一格存在的理由，也是它最容易被写歪的地方：`wiring._hop` 只把**属于本台**的
allowlist 行交给桥，因此桥报回的 `unused` 天然是收窄后的集合；不属于任何一台的那些行
（`crm` 那行写在 allowlist 里而声明表里没有 `crm`）**在账上压根不存在**——它只能由本模块按
静态事实算出来。所以 `unassigned_rows` 不是「账里的另一种行」，而是「配置与 allowlist 两个集合
之差」，这也意味着它**与有没有测过无关**：一台从没连过的部署，它那行写错的 allowlist 照样在场。

六条只在读侧成立的口径。

**一、角色闸在本层第一句，排在任何账读之前。**
`require_mcp_admin` 只放行 `{super_admin}`，与 `require_ops_reader` / `require_role_admin` 是
**独立常量而非同一份名单**（共享判定，不共享裁决）。放端点侧的失效形状与运维那一格逐字相同：
新增第二枚 MCP 端点时忘写那一行，忘写报 200 而不是 403，零痕迹。因此承重的用例不是「够格的人
读得到」，而是**不够格的人打这枚端点得 403 且账一次都没被读**（`tests/test_api_mcp.py`，
量具 `before_cursor_execute`）。探针那一枚还要多一层：闸必须排在**建会话之前**，否则 403 那一发
已经真起了一条子进程——那是「无权访问」的一次副作用。

**二、缺席显式成格，且不许与 0 / 空串 / 空 tuple 互顶（规矩 10）。**
`never_probed` 由本模块补（账里没有那一台），它的八个字段逐格是 `None` 而不是零值。理由不是
排版：`discovered=0` 说的是「连上了而远端一枚工具都没报」，`None` 说的是「这一台我们压根
没测过」——把前者当后者写会让运维去查一台好机器，把后者当前者写会让一整台没配的部署隐身。
同一族里还有一格更细：`unused` **只在 `connected` 那一档是证据**。`unreachable` 与
`gate_rejected` 那两档的账面上 `unused` 是默认空 tuple（没算出来），照原样交出去就成了
「你这行 allowlist 全都生效了」那句假话——所以本模块按 verdict 收窄它，而不是信任账里的默认值。
反方向同样守住：在场那一档的 `stage` 照账交（空串就交空串），读端不替它擦成 `None`。

**三、`env` 只交键名，值一次都不出场。**
`servers.py` 口径 4 在对外这一面的兑现点。键名是**有用的**（「少给了 `API_TOKEN`」是运维要看的
一句话），值是凭据；而 `AGENT_MCP_SERVERS` 里写下的东西会被这份响应原样回显给界面，所以这一格
是凭据外流唯一真正 reachable 的路径。`command` / `args` / `cwd` 则照交——它们本身就是给运维看的，
且 stdio 走 argv 数组不经 shell（`stdio.py:StdioServer` 的 docstring）。

**四、`args` 保声明序而 `env_keys` 排序。**
一行配置里两格刻意用两种次序：`args` 是**命令行**，换成字母序就是另一条命令；`env` 的键是一
**集合**，按声明序交会把「同一份配置两次读取的次序可以不同」这件事落到响应上（与
`ledger.snapshot` 按服务名排序同一族理由）。`servers` 那一列同理用**声明序**而不是账的排序——
界面拿它回答「配了哪台」，而运维改的就是那一行 JSON 数组，两处必须同源。

**五、allowlist 的归属只走 `allowlist_row_matches`，且必须闭合。**
判据住 `services/agent/mcp.py`（分隔符承重：`dem` 不许认领 `demo_ping`），本模块**复用它**而不是
再写一次 `startswith`——读端自己拼一份，桥与账面就会在边界情况上分家（那正是规矩 10 的「两种
口径顶替同一个事实」）。闭合由用例钉：各台的 `allowed_rows` 与 `unassigned_rows` 之并集
逐字等于 `allowlist_rows(allowed)`，且两集不相交。
一行都不许静默消失，也不许一行同时挂在两处。

**六、这是进程级事实，不是租户事实。**
`AGENT_MCP_SERVERS` 是进程 env，库里没有一行租户键，所以**另一租户的超管读到的是同一份声明**。
本模块不假装按租户过滤（那需要一个不存在的列），也不为省事把 403 之外的档做成空表——空表会被
界面说成「没有配任何 MCP」，那是比越权更糟的一句假话。这一格写在明处，由
`tests/test_api_mcp.py` 钉成断言，处置是**部署边界**（够格的人由闸定，机器由谁登进去定）。

零提交：`require_mcp_admin` 只做窄读，账是进程内存，配置来自 `app.state`。本模块不新增提交点，
也不碰任何业务表——所以 `tests/test_app.py::_COMMIT_QUOTA` 不给它表项（按 `.get(rel, 0)` 取默认，
补表项等于给它发额度）。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from kb.core.errors import NotFoundError
from kb.db.models.common import utc_now
from kb.services.acl.guards import require_mcp_admin
from kb.services.agent.mcp import allowlist_row_matches, allowlist_rows

from .ledger import (
    NO_SUCH_SERVER_MESSAGE,
    SOURCE_PROBE,
    SOURCE_TURN,
    VERDICT_CONNECTED,
    VERDICT_NEVER_PROBED,
    McpAttempt,
    McpLedger,
    McpVerdict,
)
from .servers import server_named
from .stdio import StdioServer, mcp_stdio_session
from .wiring import _SessionFactory, probe_mcp_server

if TYPE_CHECKING:
    from sqlalchemy.orm import Session


@dataclass(frozen=True, slots=True)
class McpSourceRead:
    """某一栏（一次问答 / 一次手测）的最近一次结论。缺席就是 `None`，不是零值（口径二）。"""

    #: 对外四档之一。账里只有三档，`never_probed` 是本模块补的第四档（模块头那句）。
    verdict: McpVerdict
    at: datetime | None
    elapsed_ms: int | None
    discovered: int | None
    bridged: int | None
    denied_count: int | None
    #: 三态：`None`（那一档没算过它）、`()`（算过且一行都没落空）、`(x,)`（那几行落空）。
    unused: tuple[str, ...] | None
    #: 传输失败那一跳的名字。**在场行照账交**（成功就是空串），只有缺席行才是 `None`。
    stage: str | None


@dataclass(frozen=True, slots=True)
class McpServerRead:
    """一台声明 + 它的两栏读数 + 它认领的 allowlist 行。"""

    server: str
    command: str
    args: tuple[str, ...]
    #: 交字符串而不是 `Path`：界面要显示它，而 `str(None)` 与 `None` 在 JSON 上是两件事。
    cwd: str | None
    #: **只有键名**（口径三）。空 tuple 覆盖两种配置形状（没写 env 段 / 写了空段），
    #: 因为 `StdioServer.connection()` 对两者做的是同一件事——省略。此处合并不是顶替。
    env_keys: tuple[str, ...]
    #: 全局 allowlist 里属于本台的那些行，已按 `allowlist_rows` 归一（口径五）。
    allowed_rows: tuple[str, ...]
    turn: McpSourceRead
    probe: McpSourceRead


@dataclass(frozen=True, slots=True)
class McpStatusRead:
    """一次快照。三格，不分页——`AGENT_MCP_SERVERS` 是运维手写的短数组。"""

    #: naive UTC，与库里其余时间列同口径。界面拿它与各栏的 `at` 相减算「多久以前测的」，
    #: 于是那个「多久」由服务端钟决定，不受客户端时钟影响。
    generated_at: datetime
    servers: tuple[McpServerRead, ...]
    #: allowlist 里不属于任何一台声明的行。它们对桥完全不可见，因此只可能在这里出场。
    unassigned_rows: tuple[str, ...]


def read_mcp_status(
    session: Session,
    *,
    tenant_id: int,
    operator_id: int,
    servers: Sequence[StdioServer],
    allowed: Sequence[str],
    ledger: McpLedger,
) -> McpStatusRead:
    """管理端列表那一枚的读端。只读、零提交、**一次子进程都不起**。

    它是「刷新一下页面」的后端，所以任何副作用都会按刷新次数放大。探针那一跳
    （`probe_declared_server`）才是花钱的那一枚，且它由人点名。

    `servers` / `allowed` / `ledger` 由装配点显式传入而不从 `app.state` 摸——本层不知道有应用
    （`tests/test_agent_layering.py` 第 5 节那条向上禁线），且这让用例能拿任意一份声明测边界。
    """
    require_mcp_admin(session, tenant_id=tenant_id, user_id=operator_id)
    _check_declaration_matches_ledger(servers, ledger)

    rows = allowlist_rows(allowed)
    turns = {row.server: row for row in ledger.snapshot(source=SOURCE_TURN)}
    probes = {row.server: row for row in ledger.snapshot(source=SOURCE_PROBE)}

    claimed: set[str] = set()
    rendered: list[McpServerRead] = []
    for spec in servers:
        rendered.append(_render(spec, rows, turns, probes, claimed))

    return McpStatusRead(
        generated_at=utc_now(),
        servers=tuple(rendered),
        unassigned_rows=tuple(row for row in rows if row not in claimed),
    )


def probe_declared_server(
    session: Session,
    *,
    tenant_id: int,
    operator_id: int,
    servers: Sequence[StdioServer],
    allowed: Sequence[str],
    max_chars: int,
    ledger: McpLedger,
    server: str,
    session_factory: _SessionFactory = mcp_stdio_session,
) -> McpServerRead:
    """手点一发探针，并把**整枚元素**交回（不是只交那一行账）。

    交整枚元素有两处必要：

    1. 两枚端点因此共用同一个渲染器——「探针之后界面少了一格」这种坏法结构上不存在。
    2. 它让「探针只写 `probe` 栏」这一条在同一次响应里可证：`turn` 栏仍在场且没动
       （用例 `test_a_successful_probe_writes_only_the_probe_column` 正是拿这一格断的）。

    四跳的次序是承重的：**闸 → 声明查存 → 锁 → 子进程**。前两跳各自挡住一种副作用
    （403 那次不起进程、404 那次连锁都不占），第三跳之后的一切由 `probe_mcp_server` 决定，
    本函数不重复它的失败分派也不转译它的 409/404——「正在被测」与「压根连不上」是两句话。
    """
    require_mcp_admin(session, tenant_id=tenant_id, user_id=operator_id)
    _check_declaration_matches_ledger(servers, ledger)

    spec = server_named(servers, server)
    if spec is None:
        raise NotFoundError(NO_SUCH_SERVER_MESSAGE)

    probe_mcp_server(
        spec,
        allowed=allowed,
        max_chars=max_chars,
        ledger=ledger,
        session_factory=session_factory,
    )

    rows = allowlist_rows(allowed)
    turns = {row.server: row for row in ledger.snapshot(source=SOURCE_TURN)}
    probes = {row.server: row for row in ledger.snapshot(source=SOURCE_PROBE)}
    return _render(spec, rows, turns, probes, set())


def _render(
    spec: StdioServer,
    rows: tuple[str, ...],
    turns: dict[str, McpAttempt],
    probes: dict[str, McpAttempt],
    claimed: set[str],
) -> McpServerRead:
    """一台声明拼上它的两栏读数。`claimed` 是**唯一被就地修改的入参**——见下。

    传一个可变集合进来与「偏好不可变」相反，是刻意的一处偏离：归属关系是「逐台累加」算出来的，
    换成返回值要多带一份 tuple 穿过每一台，换成两次推导（每台自己算一遍再求并）则是把同一个
    谓词写两遍。这里取累加，但把它关在一个函数里，且 `unassigned` 由累加完的集合求差得出
    （用例钉「各台与 unassigned 的并集 == 全集」且不相交），所以「漏累加一台」会红而不是会静默。
    """
    name = spec.server
    mine = tuple(row for row in rows if allowlist_row_matches(row, name))
    claimed.update(mine)
    env = spec.env
    return McpServerRead(
        server=name,
        command=spec.command,
        args=tuple(spec.args),
        cwd=None if spec.cwd is None else str(spec.cwd),
        env_keys=() if env is None else tuple(sorted(env)),
        allowed_rows=mine,
        turn=_source(turns.get(name)),
        probe=_source(probes.get(name)),
    )


def _source(row: McpAttempt | None) -> McpSourceRead:
    """账里的一行 → 对外的一栏。没有那一行就是第四档（口径二）。"""
    if row is None:
        return McpSourceRead(
            verdict=VERDICT_NEVER_PROBED,
            at=None,
            elapsed_ms=None,
            discovered=None,
            bridged=None,
            denied_count=None,
            unused=None,
            stage=None,
        )
    return McpSourceRead(
        verdict=row.verdict,
        at=row.at,
        elapsed_ms=row.elapsed_ms,
        discovered=row.discovered,
        bridged=row.bridged,
        denied_count=row.denied_count,
        # 只有 `connected` 真的比对过 allowlist；另两档账里那个空 tuple 是「没算」的默认值。
        unused=row.unused if row.verdict == VERDICT_CONNECTED else None,
        stage=row.stage,
    )


def _check_declaration_matches_ledger(
    servers: Sequence[StdioServer],
    ledger: McpLedger,
) -> None:
    """声明表与账的键集不一致就是**装配点错了**，当场抛而不是少渲染几行。

    两处分叉都可能发生：账少一台（读端会把它渲染成「从没测过」，那是假话——它可能测过而
    我们看不见），账多一台（那一行永远渲染不到，正是要挡的静默）。第二支由 `McpLedger.record`
    的守卫挡在外面，所以这里的检查主要是第一支。

    抛 `RuntimeError` 而不是 `AppError`：客户端没有任何输入能走到这一格（两枚参数都来自
    `app.state`，同一次装配的产物），所以它按规矩 21 是 500 + 日志，而不是一个对用户可分支的码。
    """
    declared = set(ledger.declared)
    listed = {spec.server for spec in servers}
    if declared != listed:
        msg = f"MCP 账的键集与声明表不一致：账 {sorted(declared)}，声明 {sorted(listed)}"
        raise RuntimeError(msg)


__all__ = [
    "McpServerRead",
    "McpSourceRead",
    "McpStatusRead",
    "probe_declared_server",
    "read_mcp_status",
]
