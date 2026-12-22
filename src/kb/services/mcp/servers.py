"""`AGENT_MCP_SERVERS` 那一行配置 → `StdioServer` 序列的唯一一跳。

这一层是「运维写的一串字节」变成「进程级事实」的地方，因此它的四条口径全部围绕
**翻错了要说得出哪一项哪个键**，而不是围绕功能：

1. **空串是合法值**，翻成空序列。默认一个都不接是 `services/agent/mcp.py` 口径 1 的配置面镜像，
   所以「没配」与「配坏了」必须是两个不同的结果——后者抛，前者静默返回 `()`。
2. **形状错误一律抛裸 `ValueError` 且点名第几项**。「跳过坏的那一项」是这一族最坏的形状：
   它的症状是「配了两台而管理端只有一台」，与「第二台连不上」在响应上同形（规矩 10）。
   裸 `ValueError` 不是 API 面（规矩 21）——本模块只在**装配期**被调用，坏配置的症状是
   进程起不来并打印这一句话，而不是一个 500。
3. **未知键也拒**。`cwd` 写成 `workdir` 时静默忽略，等于让工作目录那一格永远读不到而配置行
   看起来已经生效——同上面第 2 条一个方向。
4. **`env` 的值在任何文案里都不出现**，键名可以。`env` 必然含凭据，而报错文案会进日志；
   管理端交出的也正是键名（那是「这台注入了哪几枚环境变量」的答案本体）。键名不是秘密，
   值才是，所以这两半在实现里分开写而不能共用一个渲染函数。

`server` 的形状与 `command` 非空**不在这里重做判据**——`StdioServer.__post_init__` 是唯一住所
（它同时挡 `args` 给裸串那一格）。本层只在它抛出的消息前面补上「第几项」，让一条报错指得回
配置里的哪一行。**重做一遍判据就有两处会漂移**，而漂移的方向是「配置说合规、构造说不合规」。
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .stdio import StdioServer

#: 一行声明里允许出现的键全集（未知键拒，见模块头第 3 条）。
ROW_KEYS: frozenset[str] = frozenset({"server", "command", "args", "env", "cwd"})

#: 管理端与探针共用的字段名，写在一处免得读端抄第二份。
SETTINGS_FIELD = "AGENT_MCP_SERVERS"


def _row_prefix(index: int) -> str:
    return f"{SETTINGS_FIELD} 第 {index} 项"


def _type_of(value: Any) -> str:
    return type(value).__name__


def _require_str(index: int, key: str, value: Any) -> str:
    if not isinstance(value, str):
        msg = f"{_row_prefix(index)} 的 {key} 须是字符串，收到 {_type_of(value)}"
        raise ValueError(msg)
    return value


def _args_of(index: int, raw: Any) -> tuple[str, ...]:
    """`args` → 参数序列。

    逐项要求 `str` 而不是交给 `StdioServer` 去 `str(...)`：后者会把 `7` 悄悄变成 `"7"`，
    而「一个整数参数」在 JSON 里出现的唯一原因是有人把数字写进了数组——那是一次该说的漏配。
    裸串那一格也在本层挡，理由不是「判据住这里」而是**迭代本身会把串拆成字符**（正是
    `StdioServer.__post_init__` 那条注释点的坑），所以「先挡再迭代」是这一层的固有动作，
    不是第二份判据——`server` 与 `command` 两格就完全没有本地判据，整条交给构造期。
    """
    if raw is None:
        return ()
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
        msg = f"{_row_prefix(index)} 的 args 须是参数序列，收到 {_type_of(raw)}"
        raise ValueError(msg)
    return tuple(
        _require_str(index, f"args 的第 {n} 个参数", item) for n, item in enumerate(raw, 1)
    )


def _env_of(index: int, raw: Any) -> dict[str, str] | None:
    """`env` → 新副本；**只按键名报错，值一个字符都不落地**。"""
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        msg = f"{_row_prefix(index)} 的 env 须是键值对象，收到 {_type_of(raw)}"
        raise ValueError(msg)
    pairs: dict[str, str] = {}
    for key, value in raw.items():
        if not isinstance(key, str):
            msg = f"{_row_prefix(index)} 的 env 含非字符串的变量名（{_type_of(key)}）"
            raise ValueError(msg)
        if not isinstance(value, str):
            # 这里不回显 value：它就是那类不该进日志的东西。
            msg = f"{_row_prefix(index)} 的 env.{key} 须是字符串，收到 {_type_of(value)}"
            raise ValueError(msg)
        pairs[key] = value
    return pairs


def _cwd_of(index: int, raw: Any) -> Path | None:
    if raw is None:
        return None
    text = _require_str(index, "cwd", raw)
    if not text.strip():
        msg = f"{_row_prefix(index)} 的 cwd 是空的：要么给目录，要么整行不写"
        raise ValueError(msg)
    return Path(text)


def _server_of(index: int, item: Any) -> StdioServer:
    if not isinstance(item, Mapping):
        msg = f"{_row_prefix(index)} 须是一个对象，收到 {_type_of(item)}"
        raise ValueError(msg)
    unknown = sorted(key for key in item if key not in ROW_KEYS)
    if unknown:
        allowed = "、".join(sorted(ROW_KEYS))
        msg = f"{_row_prefix(index)} 含未知的键 {unknown[0]}：这一行只认 {allowed}"
        raise ValueError(msg)
    if "server" not in item:
        msg = f"{_row_prefix(index)} 缺 server：它是工具全名的前缀，不能省"
        raise ValueError(msg)
    if "command" not in item:
        msg = f"{_row_prefix(index)} 缺 command：没有可执行文件就起不了子进程"
        raise ValueError(msg)

    server = _require_str(index, "server", item["server"])
    command = _require_str(index, "command", item["command"])
    try:
        return StdioServer(
            server=server,
            command=command,
            args=_args_of(index, item.get("args")),
            env=_env_of(index, item.get("env")),
            cwd=_cwd_of(index, item.get("cwd")),
        )
    except ValueError as exc:
        # 判据住在 StdioServer 与 gate 里，这里只把「哪一项」补上——消息本体不重写。
        msg = f"{_row_prefix(index)} 建不出来：{exc}"
        raise ValueError(msg) from exc


def parse_agent_mcp_servers(raw: str) -> tuple[StdioServer, ...]:
    """把配置串翻成声明序列；口径见模块头四条。"""
    if not raw.strip():
        return ()
    try:
        loaded = json.loads(raw)
    except ValueError as exc:
        msg = (
            f"{SETTINGS_FIELD} 不是合法的 JSON：须是一个数组"
            f'（形如 [{{"server": "crm", "command": "python"}}]）'
        )
        raise ValueError(msg) from exc
    if not isinstance(loaded, list):
        msg = f"{SETTINGS_FIELD} 须是一个数组，收到 {_type_of(loaded)}"
        raise ValueError(msg)

    servers = tuple(_server_of(index, item) for index, item in enumerate(loaded, 1))
    seen: set[str] = set()
    for spec in servers:
        # 同名两台会把台账与工具全名压成一行，于是「哪台贡献了这枚工具」在账上不可问。
        if spec.server in seen:
            msg = f"{SETTINGS_FIELD} 里 server 名 {spec.server!r} 重复：每一台要一个唯一的名字"
            raise ValueError(msg)
        seen.add(spec.server)
    return servers


def declared_server_names(servers: Sequence[StdioServer]) -> tuple[str, ...]:
    """声明里的服务名，按声明次序。"""
    return tuple(spec.server for spec in servers)


def server_named(servers: Sequence[StdioServer], name: str) -> StdioServer | None:
    """按名字取一台声明；**精确相等**，不 strip 不折叠大小写。

    它是探针端点唯一的「这台存不存在」判据。做宽松匹配就等于把 `crm` 与 `crm ` 当成同一台，
    而路径参数是客户端给的——按规矩 14 那族，折叠只该发生在我们自己拼的幂等键上。
    """
    for spec in servers:
        if spec.server == name:
            return spec
    return None
