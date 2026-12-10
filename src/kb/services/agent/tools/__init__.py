"""Agent 的工具：知识库检索、报销、订单，以及一条 MCP 桥。

本包刻意**不 re-export 任何东西**（`__all__` 都不给）。装配点必须写全模块路径：
`from kb.services.agent.tools.mock import MockExpenseGateway`。理由见定案 10——`mock.py`
是**演示数据**，而它住在 src 路径上是为了让生产装配点够得到；一旦 `__init__` 把它与真网关
并排列在同一份导出清单里，「谁接了假数据」就从一次可 grep 的 import 变成一行谁也不会再看的
re-export，R11（演示数据被当真答案）的唯一技术防线就没了。

两个子件不是工具，是所有工具共用的口径：

- `period.py`：`YYYY-MM` / `current` 的唯一解析点（定案 12）。哨件在这里被时钟翻译成
  **具体**月份，之后进审计的是那个具体月份。
- `clamp.py`：`agent_tool_result_max_chars` 的唯一执行点。所有给模型的文本都从这里过，
  截断必须发 `tool_output_truncated`——静默截断的形状是「模型照残缺文本继续推理」。

注意 `agent_facts_max_chars` **不在这里**（定案 14）：那是我们自己的结论被截断，另一个闸、
另一个码（`facts_truncated`），位置在 `agent/nodes.py` 聚合 facts 处。两个闸混一个码，
运维看到「截断降级」就不知道该动哪个旋钮。
"""
