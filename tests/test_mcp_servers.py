"""`AGENT_MCP_SERVERS` 这一行配置 → `StdioServer` 序列的那一跳。

这一层是本包唯一「把运维写的一串字节翻成进程级事实」的地方，因此它的口径全是围绕
**翻错了要说得出哪一项哪个键**写的，而不是围绕功能：

- 空串是合法值且翻成空序列（默认一个都不接，`agent/mcp.py` 口径 1 的配置面镜像）。
- 形状错误一律抛裸 `ValueError` 且点名**第几项**与**哪个键**。「静默跳过一项」是这一族最坏的
  形状——它的症状是「配了两台而界面只有一台」，与「第二台连不上」同形（规矩 10）。
- **未知键也拒**：`workdir` 写成本来存在的键名之外的拼法时，静默忽略等于让 `cwd` 那一格
  永远读不到，而库里没有任何地方说这件事。
- **`env` 的值在任何报错文案里都不许出现**（键名可以——键名正是管理端要交出的那一格）。
  这一条由反向断言钉着，而不是靠 review：`env` 必然含凭据，而报错文案会进日志与响应。
- 重复的 `server` 名拒：它是台账的键、也是工具全名的前缀，两台同名会让「哪一台贡献了这枚
  工具」在账上合并成一行。
"""

from __future__ import annotations

import inspect
import json
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine

from kb.core.config import Settings
from kb.core.db_sync import build_session_factory
from kb.main import create_app
from kb.services.mcp import StdioServer
from kb.services.mcp.ledger import McpLedger
from kb.services.mcp.servers import (
    declared_server_names,
    parse_agent_mcp_servers,
    server_named,
)

#: 只用来做「值不许出现在文案里」的反向哨兵：它长得像一把凭据，任何一条报错带上它就红。
SECRET_SENTINEL = "sk-SENTINEL-should-never-appear"


def _raw(**fields: Any) -> str:
    """把若干台声明渲染成配置串（默认是一台最小声明）。"""
    server: dict[str, Any] = {"server": "crm", "command": "python"}
    server.update(fields)
    return json.dumps([server])


def test_blank_value_declares_no_server() -> None:
    assert parse_agent_mcp_servers("") == ()
    assert parse_agent_mcp_servers("   ") == ()


def test_a_minimal_declaration_becomes_one_stdio_server() -> None:
    servers = parse_agent_mcp_servers(_raw())

    assert servers == (StdioServer(server="crm", command="python"),)
    assert declared_server_names(servers) == ("crm",)


def test_the_whole_row_round_trips_into_the_spec() -> None:
    servers = parse_agent_mcp_servers(
        json.dumps(
            [
                {
                    "server": "crm",
                    "command": "python",
                    "args": ["-m", "crm_mcp", "--verbose"],
                    "env": {"CRM_BASE_URL": "https://crm.internal"},
                    "cwd": "/srv/crm",
                }
            ]
        )
    )

    spec = servers[0]
    assert spec.command == "python"
    assert spec.args == ("-m", "crm_mcp", "--verbose")
    assert dict(spec.env or {}) == {"CRM_BASE_URL": "https://crm.internal"}
    assert str(spec.cwd) == "/srv/crm"


def test_an_empty_array_declares_no_server() -> None:
    """`[]` 与空串同义：显式写「零台」是一种配置意图，不是漏配。"""
    assert parse_agent_mcp_servers("[]") == ()


def test_declaration_order_is_kept() -> None:
    raw = json.dumps(
        [
            {"server": "beta", "command": "b"},
            {"server": "alpha", "command": "a"},
        ]
    )

    assert declared_server_names(parse_agent_mcp_servers(raw)) == ("beta", "alpha")


def test_lookup_finds_the_declared_row_and_reports_the_missing_one() -> None:
    servers = parse_agent_mcp_servers(_raw())

    assert server_named(servers, "crm") is servers[0]
    assert server_named(servers, "crm ") is None
    assert server_named(servers, "") is None


@pytest.mark.parametrize(
    ("raw", "needle"),
    [
        # 不是 JSON：`json.JSONDecodeError` 本身就是 `ValueError`，但它的文案是「Expecting value:
        # line 1 column 1」——说的是解析器，没说是哪一行配置。翻成我方那句话才指得动旋钮。
        ("crm_search", "AGENT_MCP_SERVERS"),
        ("{}", "数组"),
        ('{"server": "crm", "command": "python"}', "数组"),
        ('["crm"]', "对象"),
        ("[null]", "对象"),
        ('[{"server": 7, "command": "python"}]', "第 1 项"),
        ('[{"command": "python"}]', "server"),
        ('[{"server": "crm"}]', "command"),
        ('[{"server": "crm", "command": "   "}]', "command"),
        # 这一格的判据住 `StdioServer`（它转述 `gate.check_identifier`），本层只补「第几项」——
        # 断「不合规」在场就是在断「我们没有另写一份判据，也没有把它吞成一句泛化文案」。
        ('[{"server": "CRM!", "command": "python"}]', "不合规"),
        ('[{"server": "crm", "command": "python", "args": "-m x"}]', "args"),
        ('[{"server": "crm", "command": "python", "args": [7]}]', "args"),
        ('[{"server": "crm", "command": "python", "env": "A=1"}]', "env"),
        ('[{"server": "crm", "command": "python", "env": {"A": 1}}]', "env"),
        ('[{"server": "crm", "command": "python", "cwd": "  "}]', "cwd"),
        ('[{"server": "crm", "command": "python", "workdir": "/srv"}]', "workdir"),
    ],
)
def test_a_malformed_row_is_rejected_loudly(raw: str, needle: str) -> None:
    with pytest.raises(ValueError) as caught:
        parse_agent_mcp_servers(raw)

    if needle:
        assert needle in str(caught.value)


def test_the_item_index_points_at_the_offending_row() -> None:
    raw = json.dumps(
        [
            {"server": "alpha", "command": "a"},
            {"server": "beta", "command": "b", "nope": 1},
        ]
    )

    with pytest.raises(ValueError, match="第 2 项"):
        parse_agent_mcp_servers(raw)


def test_duplicate_server_names_are_rejected() -> None:
    raw = json.dumps(
        [
            {"server": "crm", "command": "a"},
            {"server": "crm", "command": "b"},
        ]
    )

    with pytest.raises(ValueError, match="重复"):
        parse_agent_mcp_servers(raw)


def test_no_error_message_carries_an_env_value() -> None:
    """报错文案只说键名：`env` 的值是凭据，而文案会进日志与响应。"""
    # 每一发都必须**真的坏**（否则「没抛异常」会被读成「文案干净」），而坏的那一格都不在哨兵上。
    candidates = [
        json.dumps(
            [
                {
                    "server": "crm",
                    "command": "python",
                    "env": {"API_TOKEN": SECRET_SENTINEL},
                    "cwd": 5,
                }
            ]
        ),
        json.dumps(
            [
                {
                    "server": "crm",
                    "command": SECRET_SENTINEL,
                    "args": 5,
                    "env": {"A": SECRET_SENTINEL},
                }
            ]
        ),
        json.dumps(
            [
                {
                    "server": "crm",
                    "command": "python",
                    "args": SECRET_SENTINEL,
                    "env": {"B": SECRET_SENTINEL},
                }
            ]
        ),
        json.dumps(
            [
                {
                    "server": "crm",
                    "command": "python",
                    "env": {"API_TOKEN": SECRET_SENTINEL, "OTHER": 7},
                }
            ]
        ),
    ]

    for raw in candidates:
        with pytest.raises(ValueError) as caught:
            parse_agent_mcp_servers(raw)
        assert SECRET_SENTINEL not in str(caught.value)


def _app(**overrides: Any) -> Any:
    settings = Settings(_env_file=None, **overrides)
    engine = create_engine("sqlite://")
    return create_app(settings, session_factory=build_session_factory(engine))


def test_the_declaration_is_mounted_as_process_state(
    tmp_path: Path,
) -> None:
    """把手挂在 `app.state` 上、值来自 `Settings`、且**不给注入位**。

    与 `app.state.login_rate_limits` 同形（锚
    `tests/test_api_auth.py::test_the_limiter_is_mounted_as_process_state_from_settings`）。
    这里多一条：解析**发生在装配期且只做一次**，所以「配置读回来了」与「读端和问答通路看到的是
    同一份」是同一发的两半——各解析一遍就会漂移成「界面有一台、工具注册表里没有」。

    预期红位置：把手没挂 → 红在 `isinstance` 那行（AttributeError）；解析挪到请求期 → 红在
    `== parse_agent_mcp_servers(...)`；给 `create_app` 加了参数位 → 红在最后一行。
    """
    raw = json.dumps([{"server": "crm", "command": "python", "args": ["-m", "crm_mcp"]}])
    app = _app(agent_mcp_servers=raw)
    try:
        mounted = app.state.mcp_servers
        assert isinstance(mounted, tuple)
        assert mounted == parse_agent_mcp_servers(raw)
        assert declared_server_names(mounted) == ("crm",)
        assert "mcp_servers" not in inspect.signature(create_app).parameters
    finally:
        engine = app.state.db_engine
        if engine is not None:
            engine.dispose()


def test_an_unset_declaration_mounts_an_empty_tuple() -> None:
    """默认「一台都不接」在把手上就是空序列，不是 None——读端因此不需要判两种缺席。"""
    app = _app()
    try:
        assert Settings(_env_file=None).agent_mcp_servers == ""
        assert app.state.mcp_servers == ()
        # 账本同批：空声明时它仍在把手上且键集为空，读端不必判「没挂」与「没配」两种缺席
        assert isinstance(app.state.mcp_ledger, McpLedger)
        assert app.state.mcp_ledger.declared == ()
    finally:
        engine = app.state.db_engine
        if engine is not None:
            engine.dispose()


def test_the_ledger_is_mounted_from_the_same_parse_as_the_declaration() -> None:
    """账本的键集来自**同一份**解析结果，且它也不是注入位。

    两半各挡一种漂移：
    - 键集等值 ⇒ 挡「各解析一遍」。那是这一格存在的理由反过来骗人的形状——管理端列出这台，
      而它永远读不出结果（或反之），两者在界面上都读起来像「连不上」。
    - `not in parameters` ⇒ 挡「后来有人改成注入位」。那一步是静默的：用例能换掉账本，
      于是「本进程这一张」不再被任何用例证明（与 `login_rate_limits` 同一课，锚
      `tests/test_api_auth.py::test_the_limiter_is_mounted_as_process_state_from_settings`）。

    预期红位置：键集来自别处 → 红在 `declared ==`；账本没挂 → 红在 `isinstance`；
    加了参数位 → 红在最后一行。
    """
    raw = json.dumps(
        [
            {"server": "beta", "command": "b"},
            {"server": "alpha", "command": "a"},
        ]
    )
    app = _app(agent_mcp_servers=raw)
    try:
        ledger = app.state.mcp_ledger
        assert isinstance(ledger, McpLedger)
        assert ledger.declared == declared_server_names(app.state.mcp_servers)
        assert ledger.declared == ("beta", "alpha")
        assert "mcp_ledger" not in inspect.signature(create_app).parameters
    finally:
        engine = app.state.db_engine
        if engine is not None:
            engine.dispose()


def test_a_malformed_declaration_stops_the_process_from_starting() -> None:
    """坏配置 ⇒ 进程起不来，而不是活到某一次问答里才失败（硬规矩 23）。

    这一发的价值在于它是**唯一**把「装配期解析」与「请求期解析」分开的断言：两者在
    「配置正确」时行为逐字相同，只在配置坏掉时一个退 1、一个变成一个 500。
    """
    with pytest.raises(ValueError, match="第 1 项"):
        _app(agent_mcp_servers='[{"server": "CRM!", "command": "python"}]')


def test_the_row_key_names_are_still_reportable() -> None:
    """键名不是秘密：管理端要交出的正是「这台注入了哪几枚环境变量」。"""
    raw = json.dumps(
        [
            {
                "server": "crm",
                "command": "python",
                "env": {"API_TOKEN": "x", "CRM_BASE_URL": "y"},
            }
        ]
    )

    assert list(dict(parse_agent_mcp_servers(raw)[0].env or {})) == [
        "API_TOKEN",
        "CRM_BASE_URL",
    ]
