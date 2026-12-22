"""MCP 管理端读端的服务层读数：五问在一台从没测过的部署上各自有没有答案。

对应 `docs/progress/p8-round3.md` 格 22 的 D 格：`配了哪个 server / 连没连上 / 发现几枚 /
哪枚被拒 / 哪行 allowlist 没生效`。这一档**不经 HTTP**——它证的是「账与配置的静态事实拼成
一份可读账面」，身份那半只到「闸排在第一跳之前」；端点侧（信封、键集、403/404/409 的对外形状、
跨租户那份声明）在 `tests/test_api_mcp.py`。

档位与 `tests/test_mcp_wiring.py` 一致：默认门禁、SQLite 文件库、零容器零凭据。子进程只在
**两发**里真起（一台真好、一台压根不存在），其余各档由 `ledger.record` 直接递进行——
读端的职责是渲染账里有什么，而不是产账，所以「四种 verdict 都渲染得开」不需要四条真往返。

六族断言，每一族挡的都是那个「更简单因而更可能顺手写成」的另一种形状：

1. **缺席显式成格**：没测过的那一台交 `None` 而不是 `0` / 空串 / 空 tuple。挡的是
   「`or 0` 一下就好」——那一改把「从没测过」与「测过而一条工具都没发现」压成同一格（规矩 10），
   而界面正是拿这两句话决定要不要去查那台 server。
2. **两栏不互顶**：探针写 `probe` 栏而 `turn` 栏一字不动，反之亦然。挡的是「读端图省事只渲染
   一栏」——那一改没有报错形状，两栏都是合法的行。
3. **`env` 的值一次都不出场**（哨兵串对整份渲染结果做子串断言），键名出场。这是
   `services/mcp/servers.py` 口径 4 在对外那一面的兑现点，也是台账 格 22 §4 点名的第一枚
   D 格变异靶（把 `env_keys` 改成回显值）。
4. **allowlist 的归属用分隔符判而不是用前缀判**：一台叫 `dem` 的部署不许把 `demo_ping` 认领走。
   判据住 `services/agent/mcp.py:allowlist_row_matches`，本文件钉的是**读端真的用它**——
   读端若自己 `row.startswith(server)`，那条判据就成了一句装饰（第二枚靶）。
5. **归属是闭合的**：各台的 `allowed_rows` 与 `unassigned_rows` 之并集，逐字等于
   `allowlist_rows(allowed)`。挡的是「不属于任何一台」在实现里被当成噪声丢掉——那是本文件
   坏法（`wiring._hop` 的注释把这一格点名交给本模块）。
6. **探针包装的次序**：闸 → 声明查存 → 锁 → 子进程。四处各一发，断的都是**没走到下一跳**
   （计数工厂 + 账里没行），不是断返回码——漏接闸那一种坏法在返回码上读起来完全正常。

预期红位置（规矩 24）：本文件首跑应当**整文件红在收集期**，红话是
`ImportError: cannot import name 'reads' from 'kb.services.mcp'` 一类——即
`src/kb/services/mcp/reads.py` 还不存在，不是任何一条断言失败。翻绿那一通里，若某发红在
`_spec` / `_ledger` 这类夹具行而不是断言行，那是夹具错了而不是行为坏了。
"""

from __future__ import annotations

import os
import sys
from collections.abc import Sequence
from dataclasses import fields
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

import roster_support as rs
from kb.core.errors import ConflictError, NotFoundError, PermissionDeniedError
from kb.db.models.common import utc_now
from kb.services.agent.mcp import allowlist_rows
from kb.services.mcp import (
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
    StdioServer,
    declared_server_names,
)
from kb.services.mcp.reads import probe_declared_server, read_mcp_status

DEMO_SERVER = Path(__file__).parent / "mcp_demo_child.py"

#: `env` 的值。**它一旦出现在渲染结果里就是一次凭据外流**，所以断言按子串扫整份渲染，
#: 而不按字段名扫——按名字扫挡不住「新加一格时顺手把整份 env 交出去」。
SENTINEL_VALUE = "sk-live-4f7c1d8e2b6a"
SENTINEL_KEY = "MCP_DEMO_TOKEN"

#: 桥的额度，与 `test_mcp_wiring.py` 同档（比 `MIN_MODEL_TEXT_CHARS` 宽，本格不测截断）。
MAX_CHARS = 1_000

#: 夹具那台真 server 的 (发现, 桥接, 拒绝) 三格。名单住在 `tests/mcp_demo_child.py`，
#: 这里只钉一次读数，抄第二份名单就是一份会落后的债。
DEMO_ROWS: tuple[int, int, int] = (13, 1, 12)

#: 一次测量的八格字段名。**这是本文件唯一一处按名字钉死字段集**，理由是界面的渲染器按格取值：
#: 缺席档与在场档若字段名不同，症状是「这一台永远显示未测量」而不是一句报错。
SOURCE_FIELDS = frozenset(
    {
        "verdict",
        "at",
        "elapsed_ms",
        "discovered",
        "bridged",
        "denied_count",
        "unused",
        "stage",
    }
)


def _spec(name: str = "demo", **extra: str) -> StdioServer:
    """一行拉起夹具进程的配置；`env` 带上整份 `os.environ`（理由同 `test_mcp_wiring.py`）。"""
    return StdioServer(
        server=name,
        command=sys.executable,
        args=("-u", str(DEMO_SERVER), "--tag", "one"),
        env={**os.environ, SENTINEL_KEY: SENTINEL_VALUE, **extra},
        cwd=DEMO_SERVER.parent,
    )


def _stub(name: str = "demo") -> StdioServer:
    """一台**永远不会被连**的配置：只用来渲染静态格（command / args / env 键名 / cwd）。

    读端从不执行配置，所以「配了什么」这一问在零子进程上也能答——这就是那件事的执行者。
    """
    return StdioServer(
        server=name,
        command="printenv",
        args=("-x", "beta", "-y", "alpha"),
        env={SENTINEL_KEY: SENTINEL_VALUE, "LANG": "C", "AFTER": "z"},
        cwd=Path("/srv/mcp"),
    )


def _ghost(name: str = "ghost") -> StdioServer:
    """可执行文件不存在的一台：握手**当场**失败，不是等满 20s（同 `test_mcp_wiring.py`）。"""
    return StdioServer(server=name, command=str(DEMO_SERVER.parent / "no-such-mcp-server"))


def _ledger(*specs: StdioServer) -> McpLedger:
    """账的键集与声明同源（同 `main.create_app` 的装配式）。"""
    return McpLedger(declared_server_names(specs))


def _record(
    ledger: McpLedger,
    server: str,
    verdict: McpVerdict,
    *,
    source: McpSource = SOURCE_TURN,
    unused: tuple[str, ...] = (),
    stage: str = "",
    discovered: int = 0,
    bridged: int = 0,
    denied: int = 0,
) -> McpAttempt:
    """往账里递一行既成事实。读端不许自己造行，所以四档 verdict 由这里供。"""
    row = McpAttempt(
        server=server,
        verdict=verdict,
        at=utc_now(),
        elapsed_ms=11,
        discovered=discovered,
        bridged=bridged,
        denied_count=denied,
        unused=unused,
        stage=stage,
    )
    ledger.record(row, source=source)
    return row


def _rendered(value: Any) -> str:
    """把值对象整份摊成一句话，供子串断言用。

    不用 `repr` 一把梭：`repr` 会给嵌套 tuple 里的串加引号、把 `None` 与空串摊成两种可读形状，
    于是「键名在场」与「值在场」在同一条子串断言里会互相干扰。这里按字段名 + 字段值逐格摊开，
    所以**读端新多交一格也一定落进这句话里**。
    """
    if hasattr(value, "__dataclass_fields__"):
        return " ".join(
            f"{field.name}={_rendered(getattr(value, field.name))}" for field in fields(value)
        )
    if isinstance(value, (tuple, list)):
        return " ".join(_rendered(item) for item in value)
    return str(value)


class _RefusingFactory:
    """一台**不该被构造**的会话工厂：被调即红（同 `test_mcp_wiring.py` 那一枚）。"""

    def __init__(self) -> None:
        self.seen: list[str] = []

    def __call__(self, spec: StdioServer) -> Any:
        self.seen.append(spec.server)
        msg = f"这一跳不该为 {spec.server} 建会话"
        raise AssertionError(msg)


def _status(
    world: rs.World,
    specs: Sequence[StdioServer],
    allowed: Sequence[str],
    ledger: McpLedger,
) -> Any:
    with world.session() as session:
        return read_mcp_status(
            session,
            tenant_id=world.tenant_id,
            operator_id=world.super_id,
            servers=specs,
            allowed=allowed,
            ledger=ledger,
        )


def _probe(
    world: rs.World,
    specs: Sequence[StdioServer],
    allowed: Sequence[str],
    ledger: McpLedger,
    server: str,
    *,
    operator_id: int | None = None,
    factory: Any = None,
) -> Any:
    kwargs: dict[str, Any] = {} if factory is None else {"session_factory": factory}
    with world.session() as session:
        return probe_declared_server(
            session,
            tenant_id=world.tenant_id,
            operator_id=operator_id or world.super_id,
            servers=specs,
            allowed=allowed,
            max_chars=MAX_CHARS,
            ledger=ledger,
            server=server,
            **kwargs,
        )


# ------------------------------------------------------------------ 静态那一问


def test_the_declaration_is_readable_before_anyone_probes(world: rs.World) -> None:
    """第一问不依赖任何一次连接：配了哪台、命令行是什么。

    断的是**账里仍然没有行**而不是「没起子进程」：后者要靠 monkeypatch 才量得到，而
    `probe_declared_server` 的 `session_factory` 是默认参数（`def` 执行时就绑定了函数对象），
    patch 模块属性只会落空——落空的 patch 读起来像一条覆盖，那比没有覆盖更坏。
    """
    specs = (_stub("crm"), _stub("wiki"))
    ledger = _ledger(*specs)
    status = _status(world, specs, (), ledger)

    assert [row.server for row in status.servers] == ["crm", "wiki"]
    assert status.servers[0].command == "printenv"
    assert status.servers[0].cwd == "/srv/mcp"
    assert status.servers[1].command == "printenv"
    assert status.unassigned_rows == ()
    # 只读这一跳既不产账也不改账：页面刷新不许变成 N 条子进程
    assert ledger.snapshot(source=SOURCE_TURN) == ()
    assert ledger.snapshot(source=SOURCE_PROBE) == ()


def test_a_never_probed_column_carries_null_and_not_zero(world: rs.World) -> None:
    """「没测过」的七格逐格是 `None`，而「测过而数为零」那一档逐格是整数。

    正对照在同一发里：同一台另录一行 `connected` 且 `discovered=0`。少了它，
    「缺席全渲染成 0」与「缺席全渲染成 `None`」在这一发上都是绿的。
    """
    spec = _stub()
    quiet = _ledger(spec)
    empty = _status(world, (spec,), (), quiet).servers[0].turn
    assert empty.verdict == VERDICT_NEVER_PROBED
    assert empty.at is None
    assert empty.elapsed_ms is None
    assert empty.discovered is None
    assert empty.bridged is None
    assert empty.denied_count is None
    assert empty.unused is None
    assert empty.stage is None

    loud = _ledger(spec)
    _record(loud, "demo", VERDICT_CONNECTED, discovered=0)
    probed = _status(world, (spec,), (), loud).servers[0].turn
    assert probed.verdict == VERDICT_CONNECTED
    assert probed.at is not None
    assert (probed.discovered, probed.bridged, probed.denied_count) == (0, 0, 0)


def test_the_probe_column_does_not_masquerade_as_a_turn_column(world: rs.World) -> None:
    """手点一发探针不许把「一次真问答里连了几次」那一格顶掉（`ledger.py` 模块头第 2 条）。"""
    spec = _stub()
    ledger = _ledger(spec)
    _record(ledger, "demo", VERDICT_UNREACHABLE, source=SOURCE_TURN, stage="initialize")

    row = _status(world, (spec,), (), ledger).servers[0]
    assert row.turn.verdict == VERDICT_UNREACHABLE
    assert row.turn.stage == "initialize"
    assert row.probe.verdict == VERDICT_NEVER_PROBED

    _record(ledger, "demo", VERDICT_CONNECTED, source=SOURCE_PROBE)
    again = _status(world, (spec,), (), ledger).servers[0]
    assert again.turn.verdict == VERDICT_UNREACHABLE
    assert again.probe.verdict == VERDICT_CONNECTED


def test_unused_rows_are_null_when_the_connection_never_happened(world: rs.World) -> None:
    """`unused` 有三态：`None`（没有证据）、`()`（一行都没落空）、`(x,)`（那几行落空）。

    账里的 `unused` 默认是空 tuple，而 `unreachable` / `gate_rejected` 那两档**压根没走到**
    「拿远端清单比对 allowlist」——把它们的空 tuple 原样交出去，界面就会说「你这行 allowlist
    全都生效了」，而那次连接连工具清单都没拿到（规矩 10）。
    """
    spec = _stub()
    ledger = _ledger(spec)
    _record(ledger, "demo", VERDICT_UNREACHABLE, unused=(), stage="tools/list")
    _record(
        ledger,
        "demo",
        VERDICT_CONNECTED,
        source=SOURCE_PROBE,
        unused=("demo_absent_tool",),
    )

    row = _status(world, (spec,), ("demo_absent_tool",), ledger).servers[0]
    assert row.turn.unused is None
    assert row.turn.stage == "tools/list"
    assert row.probe.unused == ("demo_absent_tool",)

    # 正对照：连上而一行没落空 ⇒ 空 tuple，与上面两格都不同形
    clean = _ledger(spec)
    _record(clean, "demo", VERDICT_CONNECTED, unused=())
    assert _status(world, (spec,), (), clean).servers[0].turn.unused == ()

    # `gate_rejected` 同档：桥在比对中途抛 `ValueError`，账里那行的 `unused` 是**没算出来的
    # 默认空 tuple**而不是「算出来是空」——原样交出去就成了「allowlist 全都生效」那句假话。
    # 同一发顺带钉另一头：`stage` 在场就照账交，读端不许把它擦成 `None`（擦一格比多一格静默）。
    rejected = _ledger(spec)
    _record(rejected, "demo", VERDICT_GATE_REJECTED, unused=("demo_ping",), stage="bridge")
    gate = _status(world, (spec,), ("demo_ping",), rejected).servers[0].turn
    assert gate.verdict == VERDICT_GATE_REJECTED
    assert gate.unused is None
    assert gate.stage == "bridge"


def test_the_absent_verdict_and_the_present_one_share_one_field_set(world: rs.World) -> None:
    """四档 verdict 的字段名逐字相同——界面不许靠分支才知道去哪一格取值。

    这一发断值对象的**字段集**而不是响应的键集（后者在 `tests/test_api_mcp.py`）：
    两件事各自会坏，规矩 10 不许并成一句。
    """
    spec = _stub()
    seen: set[frozenset[str]] = set()
    for verdict in (VERDICT_CONNECTED, VERDICT_UNREACHABLE, VERDICT_GATE_REJECTED):
        ledger = _ledger(spec)
        _record(ledger, "demo", verdict)
        row = _status(world, (spec,), (), ledger).servers[0]
        seen.add(frozenset(f.name for f in fields(row.turn)))
        seen.add(frozenset(f.name for f in fields(row.probe)))

    assert seen == {SOURCE_FIELDS}, seen


def test_env_values_never_leave_the_read_end(world: rs.World) -> None:
    """哨兵值不出现在**整份**渲染结果里，而键名出现在它该在的那一格。

    台账 格 22 §4 的第一枚 D 格变异靶：把 `env_keys` 改成回显值。两半一起写——
    只断「不含值」会让「整格交空集合」也读成绿。
    """
    spec = _stub()
    status = _status(world, (spec,), (), _ledger(spec))

    assert SENTINEL_VALUE not in _rendered(status)
    assert SENTINEL_KEY in status.servers[0].env_keys
    assert "LANG" in status.servers[0].env_keys


def test_env_keys_are_sorted_while_args_keep_their_order(world: rs.World) -> None:
    """同一行配置里两格刻意用两种次序，且两种都有理由。

    `args` 是**命令行**：`-x beta -y alpha` 换成字母序就是另一条命令（语义会变）。
    `env` 的键是一**集合**：按声明序交会让「同一份配置两次读取的次序可以不同」这件事
    落到响应上（与 `ledger.snapshot` 排序同族理由）。
    """
    row = _status(world, (_stub(),), (), _ledger(_stub())).servers[0]

    assert row.args == ("-x", "beta", "-y", "alpha")
    assert row.env_keys == ("AFTER", "LANG", "MCP_DEMO_TOKEN")


def test_a_row_is_claimed_only_by_a_server_whose_full_name_prefix_it_has(
    world: rs.World,
) -> None:
    """`dem` 那台不许把 `demo_ping` 认领走——第二枚 D 格变异靶的读端半边。

    分隔符那一格的代价落在归属上：少了它，「这行没生效」会挂在另一台的账上，
    而那句话的处置人是改配置的人。
    """
    specs = (_stub("dem"), _stub("demo"))
    status = _status(world, specs, ("demo_ping",), _ledger(*specs))
    by_name = {row.server: row for row in status.servers}

    assert by_name["dem"].allowed_rows == ()
    assert by_name["demo"].allowed_rows == ("demo_ping",)
    assert status.unassigned_rows == ()


def test_a_ledger_that_disagrees_with_the_declaration_is_a_hard_failure(
    world: rs.World,
) -> None:
    """声明表与账的键集分叉 ⇒ 当场抛，而不是少渲染一行或多渲染一行「从没测过」。

    两半各有坏法，所以各取一格：账里多一台（那一行**永远读不到**，规矩 10 反对的静默）与
    账里少一台（读端会把它写成「没测过」，而它可能测过只是我们看不见）。第二支在
    `McpLedger.record` 的守卫下进不来，本发因此是它唯一的读者。
    """
    declared = (_stub("demo"),)
    wider = McpLedger(("demo", "crm"))

    with pytest.raises(RuntimeError), world.session() as session:
        read_mcp_status(
            session,
            tenant_id=world.tenant_id,
            operator_id=world.super_id,
            servers=declared,
            allowed=(),
            ledger=wider,
        )

    assert wider.snapshot(source=SOURCE_TURN) == ()


def test_a_row_no_server_claims_is_reported_exactly_once(world: rs.World) -> None:
    """allowlist 里不属于任何一台的行：交出一次、不丢、也不重复挂到某台名下。

    两枚来源各取一格：`demo`（裸 server 名，整行相等也不算）与 `wiki_page`（声明里没有这台）。
    并断一次闭合——各台与 unassigned 的并集逐字等于 `allowlist_rows(allowed)`，那才是「没丢」的证明。
    """
    specs = (_stub("dem"), _stub("demo"))
    allowed = ("demo", "wiki_page", "demo_ping", " demo_ping ")
    status = _status(world, specs, allowed, _ledger(*specs))
    by_name = {row.server: row for row in status.servers}

    assert by_name["demo"].allowed_rows == ("demo_ping",)
    assert by_name["dem"].allowed_rows == ()
    assert status.unassigned_rows == ("demo", "wiki_page")

    assigned = {row for item in status.servers for row in item.allowed_rows}
    unassigned = set(status.unassigned_rows)
    assert tuple(sorted(assigned | unassigned)) == allowlist_rows(allowed)
    assert not (assigned & unassigned)  # 一行不许同时挂在两处（并档与重计都算丢）


def test_servers_render_in_declared_order_not_probe_order(world: rs.World) -> None:
    """行序 = 配置里的声明序，不是「先测了哪台」。

    账侧排序是 `ledger.snapshot` 的事（那里按服务名排），本格的差别在于**读端按声明表逐行渲染**：
    界面拿这一列回答「配了哪台」，而运维改的是那一行 JSON 数组——两处次序必须同源才对得上。
    """
    specs = (_stub("zeta"), _stub("alpha"))
    ledger = _ledger(*specs)
    _record(ledger, "alpha", VERDICT_CONNECTED, source=SOURCE_PROBE)

    status = _status(world, specs, (), ledger)
    assert [row.server for row in status.servers] == ["zeta", "alpha"]
    assert status.servers[1].probe.verdict == VERDICT_CONNECTED


def test_generated_at_is_naive_utc_like_every_other_backend_clock(world: rs.World) -> None:
    """快照时刻是 naive UTC——与库里其余列同口径，界面只许走 `frontend/src/api/time.ts`。

    它存在的理由是「多久以前测的」要按**服务端那个钟**算：账里的 `at` 与它同一次读取产生，
    两两相减不需要客户端时钟参与。
    """
    now = utc_now()
    status = _status(world, (_stub(),), (), _ledger(_stub()))

    assert status.generated_at.tzinfo is None
    assert now - timedelta(seconds=30) <= status.generated_at <= utc_now()


def test_a_rendered_snapshot_does_not_move_when_the_ledger_does(world: rs.World) -> None:
    """读端交出的是**快照**：之后的记账不许改写已经交出去那一份。

    挡的是「读端把账里的行原样塞进结果」——`ledger.py` 模块头第 1 条（结算与读取共用一把锁）
    换来的性质就是这一条，而它的坏症状（半新半旧的一行）在界面上完全自洽。
    """
    spec = _stub()
    ledger = _ledger(spec)
    before = _status(world, (spec,), (), ledger).servers[0]
    _record(ledger, "demo", VERDICT_CONNECTED, source=SOURCE_PROBE, discovered=DEMO_ROWS[0])
    after = _status(world, (spec,), (), ledger).servers[0]

    assert before.probe.verdict == VERDICT_NEVER_PROBED
    assert after.probe.verdict == VERDICT_CONNECTED


# ------------------------------------------------------------ 探针包装那一跳


def test_an_undeclared_server_is_not_found_before_any_session_is_built(
    world: rs.World,
) -> None:
    """路径参数是客户端写的：查无此台 ⇒ 404，且**一台会话都没建**、账里没行。

    顺带钉那句文案不回显那串名字——`ledger.probe_slot` 的取舍（任意串进 message 等于一次
    页面反射）。本发要的是**读端那条路径也守同一句**，所以直接断 message 而不只看 code。
    """
    spec = _stub()
    ledger = _ledger(spec)
    factory = _RefusingFactory()

    with pytest.raises(NotFoundError) as caught:
        _probe(world, (spec,), (), ledger, "crm ", factory=factory)

    assert factory.seen == []
    assert ledger.attempt("demo", source=SOURCE_PROBE) is None
    assert "crm" not in caught.value.message


def test_the_gate_runs_before_the_subprocess(world: rs.World) -> None:
    """不够格的人：403，且会话没建、账没被写过——`guards.require_mcp_admin` 点名的那条判据。

    断的是**没走到下一跳**而不是断状态码：漏接闸那种坏法在状态码上读起来完全正常（200），
    而它已经起了一条子进程并写了一行账。
    """
    spec = _spec()
    ledger = _ledger(spec)
    factory = _RefusingFactory()

    with pytest.raises(PermissionDeniedError):
        _probe(
            world,
            (spec,),
            (),
            ledger,
            "demo",
            operator_id=world.member_id,
            factory=factory,
        )

    assert factory.seen == []
    assert ledger.attempt("demo", source=SOURCE_PROBE) is None


def test_the_read_endpoint_is_gated_too(world: rs.World) -> None:
    """只读那一枚同样过闸：MCP 的声明是运维配置，不是给一般成员看的面板。

    与上一发分开写，是因为「读端点漏接闸」与「探针漏接闸」是两个独立的坏法——
    前者把配置面摊给全租户，后者才会起子进程。
    """
    spec = _stub()
    with pytest.raises(PermissionDeniedError), world.session() as session:
        read_mcp_status(
            session,
            tenant_id=world.tenant_id,
            operator_id=world.auditor_id,
            servers=(spec,),
            allowed=(),
            ledger=_ledger(spec),
        )


def test_a_second_probe_on_the_same_server_is_refused_without_touching_it(
    world: rs.World,
) -> None:
    """同一台并发两发 ⇒ 第二发 409，且它一次会话都没建；松开后锁还能再拿。

    这是台账点名的第三枚 D 格变异靶（探针锁换成无锁）的执行者：把 `probe_slot` 里
    `acquire(blocking=False)` 那两行摘掉，本发不会红在断言上而是会真起两条子进程去捶同一台——
    而那正是这把锁存在的理由（由观测本身制造的假阴性）。
    """
    spec = _stub()
    ledger = _ledger(spec)
    factory = _RefusingFactory()

    with ledger.probe_slot("demo"), pytest.raises(ConflictError):
        _probe(world, (spec,), (), ledger, "demo", factory=factory)

    assert factory.seen == []
    with ledger.probe_slot("demo"):  # 锁没被占死：上一发失败也要交还
        pass


def test_a_successful_probe_writes_only_the_probe_column(world: rs.World) -> None:
    """真子进程那一发：连上 ⇒ `probe` 栏有行而 `turn` 栏一字不动，桥接数与落空行一起交回。

    这一发是本文件两处真起进程之一，也是「读端交出的是真账而不是替身账」的执行者
    （规矩 24 的替身级 / 执行级分界）。它同时回答第三、四问：发现几枚、哪枚被拒。
    """
    spec = _spec()
    ledger = _ledger(spec)
    _record(ledger, "demo", VERDICT_UNREACHABLE, source=SOURCE_TURN, stage="initialize")

    row = _probe(world, (spec,), ("demo_echo_text", "demo_absent"), ledger, "demo")

    discovered, bridged, denied = DEMO_ROWS
    assert row.server == "demo"
    assert row.probe.verdict == VERDICT_CONNECTED
    assert row.probe.discovered == discovered
    assert row.probe.bridged == bridged
    assert row.probe.denied_count == denied
    assert row.probe.unused == ("demo_absent",)
    assert row.probe.stage == ""
    assert row.turn.verdict == VERDICT_UNREACHABLE
    assert row.allowed_rows == ("demo_absent", "demo_echo_text")
    assert SENTINEL_VALUE not in _rendered(row)
    assert ledger.attempt("demo", source=SOURCE_PROBE) is not None


def test_an_unreachable_probe_still_answers_and_leaves_a_row(world: rs.World) -> None:
    """连不上也是一次有结论的测量：`verdict=unreachable` + `stage` 在场，`unused` 缺席。

    它在 HTTP 上是 200 而不是 502（`wiring.probe_mcp_server` 文档串：响应体已经把坏说清楚了，
    不构成静默）。本发只钉服务层那半：账落了、格子填对了、另一栏没动。
    """
    spec = _ghost()
    ledger = _ledger(spec)

    row = _probe(world, (spec,), ("ghost_ping",), ledger, "ghost")

    assert row.server == "ghost"
    assert row.env_keys == ()  # 这行配置压根没写 env 段：交出空集合而不是 None（`None` 是账的口径）
    assert row.probe.verdict == VERDICT_UNREACHABLE
    assert row.probe.stage
    assert row.probe.discovered == 0
    assert row.probe.unused is None
    assert row.turn.verdict == VERDICT_NEVER_PROBED
    assert ledger.attempt("ghost", source=SOURCE_PROBE) is not None


@pytest.fixture
def world(tmp_path: Path) -> rs.World:
    """只开数据库的世界：本档不需要应用、索引、对象存储或模型凭据。"""
    return rs.make_world(tmp_path, name="mcp_reads")
