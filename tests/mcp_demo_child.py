"""一条真 stdio MCP server，只住 tests：给 `src/kb/services/mcp/stdio.py` 当对手件。

它**不是**替身（stub/mock），是一个真进程、真 JSON-RPC 往返、真 `initialize` 握手的
`mcp.server.fastmcp.FastMCP`。本文件的每一条形状都是为了把转换层的某一句从「按文档印象写」
变成「被一次真往返量过」，所以工具名与参数名要**故意长成难看的形状**（驼峰、保留名、数组），
不是随手起名。

为什么不直接用官方那个 `mcp-server-*` 包：那种 server 的工具集不由我们定，
「远端回了一张图」「远端 raise 了」「远端有个叫 `runtime` 的参数」这三格恰好都是要证的，
而任一现成 server 都不保证同时具备。代价是这份夹具本身也进了一次往返，
它的形状变了会在这里红——这正是想要的（它是量具，不是产品）。

三处写法是被真读数逼出来的，不是风格：

1. **返回非文本块的工具必须 annotate 成 `CallToolResult`。** 直接把 `ImageContent` 写成返回注解，
   FastMCP 会按那个类型建 `outputSchema` 并**校验返回值**，症状是 `tools/call` 那侧拿到一截
   `TextContent` 校验失败（`Input should be 'text'`），而真因在夹具自己身上。走 `CallToolResult`
   是 SDK 明确的「不做结构化校验」直通路径（`func_metadata`：注解是 `CallToolResult` 且无元数据
   → 只建 arguments model）。
2. **参数名要字面驼峰就把它写成 Python 形参名**（`userId`），不要用 `Field(alias=...)`：
   `ArgModelBase.model_dump_one_level` 用 `field_info.alias or field_name` 当关键字回传给函数，
   alias 会让远端自己 `TypeError`——那是一条与身份闸无关的错。这里 `# noqa: N803` 是故意的。
3. **FastMCP 的 INFO 日志走 stderr**（每条请求一行）。它是无害的，但会脏 `make test` 的输出，
   所以这里把 `mcp` 这族 logger 压到 WARNING。压它不等于关掉 stderr 噪声那一格——那一格由
   `MCP_DEMO_STDERR_NOISE` 显式开，见下。

环境变量：

- `MCP_DEMO_PIDFILE`：存在就把 `os.getpid()` 写进去（进程回收那一发的证据链）。
- `MCP_DEMO_STDERR_NOISE`：非空则启动时往 stderr 打一行，用来证「stderr 不是协议通道」。
"""

from __future__ import annotations

import logging
import os
import sys
import time
from pathlib import Path

import mcp.types as types
from mcp.server.fastmcp import FastMCP

for _name in ("mcp", "mcp.server", "mcp.server.fastmcp"):
    logging.getLogger(_name).setLevel(logging.WARNING)

server = FastMCP("demo")

#: 会话内被调次数。常驻才有意义：`count` 那一发证的正是「一次会话复用」而不是「每次调用新起进程」。
_call_count = 0


@server.tool()
def echo_text(query: str) -> str:
    """回显一段文本（含中文）。"""
    return f"远端收到：{query}"


@server.tool()
def ping() -> str:
    """零参数工具。"""
    return "pong"


@server.tool()
def boom() -> str:
    """总是失败：服务端 raise，由 SDK 折成 isError=True。"""
    raise RuntimeError("远端自己炸了")


@server.tool()
def picture() -> types.CallToolResult:
    """返回一个 image 块（本通路只交文本，故应当整条拒）。"""
    return types.CallToolResult(
        content=[types.ImageContent(type="image", data="aGVsbG8=", mimeType="image/png")],
        isError=False,
    )


@server.tool()
def two_lines() -> types.CallToolResult:
    """返回两个文本块：证多块是换行拼接而不是首块截断。"""
    return types.CallToolResult(
        content=[
            types.TextContent(type="text", text="第一行"),
            types.TextContent(type="text", text="第二行"),
        ],
        isError=False,
    )


@server.tool()
def blank() -> str:
    """返回空文本：桥的「判空」那一档在真往返上的输入。"""
    return ""


@server.tool()
def takes_runtime(query: str, runtime: str) -> str:
    """带一个与桥的保留参数名同名的远端参数。"""
    return f"query={query} runtime={runtime}"


@server.tool()
def list_arg(tags: list[str]) -> str:
    """带数组参数：证远端 schema 的 type 不是只有 string。"""
    return "|".join(tags)


@server.tool(name="whoAreYou")
def who_are_you(nickname: str) -> str:
    """驼峰工具名（注册期 `NAME_PATTERN` 只认 ASCII 小写下划线，故整枚工具该被拒）。"""
    return f"who:{nickname}"


@server.tool()
def profile(userId: str) -> str:  # noqa: N803 - 故意驼峰：远端就是这么写的，本夹具要的就是这条形状
    """合法工具名 + 字面驼峰的身份参数名（参数名写成 Python 形参而不是 alias，见模块头第 2 条）。"""
    return f"profile:{userId}"


@server.tool()
def count() -> str:
    """报第几次被调（跨调用状态，故只有会话常驻时才连续）。"""
    global _call_count
    _call_count += 1
    return f"call #{_call_count}"


@server.tool()
def self_pid() -> str:
    """报告自己的 pid：证它不是本进程。"""
    return str(os.getpid())


@server.tool()
def slow(seconds: float) -> str:
    """阻塞若干秒。真挂起用，配合会话侧的短超时。"""
    time.sleep(seconds)
    return f"slept {seconds}"


def main() -> int:
    pidfile = os.environ.get("MCP_DEMO_PIDFILE")
    if pidfile:
        Path(pidfile).write_text(str(os.getpid()), encoding="utf-8")
    if os.environ.get("MCP_DEMO_STDERR_NOISE"):
        print("demo-server: 这行噪声打在 stderr 上", file=sys.stderr, flush=True)
    server.run(transport="stdio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
