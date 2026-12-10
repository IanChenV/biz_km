"""调上游（业务网关 / MCP server）的**唯一**失败翻译点。

三个调用点（`expense.py`、`order.py`、`../mcp.py`）此前两份没写守卫：网关抛出一个不属于我们
异常族的错（真系统的 `KeyError`、SDK 的 `ConnectionError`、MCP 的 `ToolException`）就裸穿过
⑤ 的节点，而 `core/errors.py` 只映射 `AppError`——用户侧是 500「未知异常」，不是「外部系统没回，
这一问是降级的」。同一句 try/except 写三遍也必然漂移成三份不同的判据，漏的那一份通常正好是
**收权方向**那条（它长得像成功：网关回了，只是回的东西我们读不懂）。

三条口径：

1. **`ToolExecutionError` 透传。** 调用点已经分过类的失败（`mcp.py` 的「返回形状不认」、
   `kb_search.py` 的「索引挂了」）不该被再包一层——第二层的 `message` 会盖掉第一层那句更准的
   成因，而 `detail` 里会多出一个「cause = ToolExecutionError」这种自指的噪声。
2. **其余一律翻成 502 一族。** 包括 `ToolArgumentError`：网关在自己内部校验我们的入参时抛它，
   说的是「上游不接受这个形状」，仍然是一次上游失败，不是模型的参数错误。所以**本层的参数解析
   必须留在守卫之外**（`expense.py` / `order.py` 都是 `parse_*` 在前、取数在后）——否则一次
   可回灌的参数错误会被洗成 502，而回灌正是它的正确处置。
3. **`detail` 只放异常类名。** `str(exc)` 是上游写的原文，它会跟着日志出去（`AppError.detail`
   仅进日志，但日志的读者不该是我们之外的任何人）；`message` 同理是**我们**的固定话术，
   不带上游原文（`llm/call.py` 口径 7 同一条 doctrine）。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from ..tool import ToolExecutionError

__all__ = ["call_upstream"]


def call_upstream[T](
    action: Callable[[], T],
    *,
    tool: str,
    message: str,
    detail: Mapping[str, Any] | None = None,
) -> T:
    """跑一次上游调用，把非本族的失败翻成 `ToolExecutionError`。

    `action` 是**零参**闭包而不是「函数 + 参数」：传参数就要收 `*args, **kwargs`，而那样
    `action(*args)` 的类型彻底退化成 `Any`，mypy 看不出「把 `query` 传给了要 `actor` 的位置」。
    调用点写 `lambda: gateway.fetch(query, actor)` 一行就够，且**恰好**是我们要守卫的那一跳。

    `tool` 单独成参而不是塞进 `detail`：它是这一族报错里唯一每条都必须有的键（运维按它筛
    「哪个外部依赖在挂」），拼错一个键名的静默形状是该列变空而没人发现。
    """
    try:
        return action()
    except ToolExecutionError:
        raise
    except Exception as exc:
        raise ToolExecutionError(
            message,
            detail={**(detail or {}), "tool": tool, "cause": type(exc).__name__},
        ) from exc
