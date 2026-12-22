---
paths:
  - "src/kb/llm/chat.py"
  - "src/kb/core/errors.py"
  - "src/kb/llm/toolcall.py"
---
# agent · 第 01 片（自动分片，内容逐字搬自 `agent.md`）

> 母文件 `agent.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


# Agentic 层的跨层规矩

> 跨模块硬规矩与「改什么先读哪份」的索引表在全局 `CLAUDE.md`，本文件只放该模块的口径与实测出处。原始全文快照：`docs/archive/CLAUDE.md.2026-12-12.md`。
### Agentic 层的跨层规矩（Agentic 第一轮：`services/agent/**` + `llm/toolcall.py`）

零迁移（工具轨迹写既有的 `audit_log`），一个新依赖族（`langgraph` 1.3.0 +
`langchain-mcp-adapters` 0.3.2）。这一轮把 P4 的固定管线换成 `decide → tools → evaluate → complete`
四节点图，让一句里有两个事实来源的问题（「差旅标准是什么 + 我这个月有没有超标」）一次答完：
标准走知识库，实际报销走业务网关。下面按「写错会静默出错」排序，完整推理在各模块 docstring 里，
这里只留跨层的那一面。
- **失败控制的入口没有变，图不持有模型**（定案 4）：`ChatOpenAI` 的构造点仍只有 `llm/chat.py` 一处，
  `decide` 节点调 `llm/toolcall.py:decide_turn`（内部就是 `run_call` + 链 + 退避 + 熔断）。
  **不做 `BaseChatModel` 子类**——`bind_tools` 在基类上默认抛 `NotImplementedError`，而 LangGraph 对
  节点的唯一判据是「返回的 `AIMessage` 上有没有 `.tool_calls`」。消掉的风险是「框架绕过我们的重试环
  自己打 SDK」；余下的形状是「有人在节点里顺手 `ChatOpenAI(...)`」，它在运行时完全正常，只是重试、
  降级、熔断与账目一起静默失效——**只有 import 图看得出来**，所以有一条 AST 门禁按 glob 断
  `services/agent/**` 不得 import `langchain_openai` / `openai` / `dashscope`，
  **也不得 import `langchain_core.messages`**：消息词汇有两套（我们的 frozen 值对象 vs langchain 的），
  翻译点唯一住在 `toolcall.py`（定案 3）。第二套词汇直接出现在节点里，将来换框架要改一片节点。
- **`add_messages` 是按 id 合并，不是追加**（R7，本轮最容易写出「看起来正确、实际什么也没删」的一条）：
  摘掉最旧的一轮工具往返**只能发 `RemoveMessage`**；返回一个更短的消息列表是无效动作——历史照涨，
  而代码在 review 里挑不出毛病。`state.remove_oldest_round` 因此返回 tuple（调用点显式 `list(...)`），
  一次只摘一轮，摘无可摘返回空并让 `SHRINK_CONTEXT` 走到 `ModelCallError`（宁可失败也不要静默撑爆）。
  配的用例断的是**结果**：摘完状态里的消息 id 集真的变小、替身收到的历史真的变短。
- **未声明的 state 键被静默丢弃**（实测）：增量里键名拼错零报错，`AgentState` 那 14 个通道是唯一清单。
  形状也不统一——节点收到的是 schema **实例**，而 `.invoke()` 与 `stream_mode="values"` 的事件是
  **dict**；入口给实例才拿得到完整通道集，`as_state` 遇到第三种形状直接 `ValueError`（不能当空状态，
  那会让一次装配错误退化成「问句丢了」）。出口的 dict 只含**被写过**的通道，而「缺席」不等于「空值」：
  `state_from_updates` 按字段表逐个回填默认值，因为 `question` 那类 str 字段若 `.get()` 成 `None`，
  会被 `str(None)` 静默接住渲染成 `"None"` 进提示（炸不响的那一类）。另一处「两个形状」说的是
  **一条 tool_call**：状态里的是 dict（langchain 规范化产物），我们自己的 `AssistantTurn.calls` 是
  `ToolCall` 实例，取法只有 `call_parts` 一份——只认 dict 的版本遇到对象静默返回 `None`，那条工具消息
  就摘不掉，历史里留下一条与「没摘」完全同形的孤儿回灌（R7）。
- **`recursion_limit` 只认 config 顶层，单位是超步，默认值是哨件**：写进 `configurable` 里
  **静默不生效**；一个超步 = 一次节点执行（边不计数）；实测默认 10007 且节点内
  `config["recursion_limit"]` 直接 KeyError，所以**不能在节点里读它兜底，只能自己数步**。
  `GraphRecursionError` 的 MRO 是 `RecursionError → RuntimeError`，**不是 `AppError`**，而
  `core/errors.py` 只映射 `AppError`——不在图的边界接就是 500「未知异常」。因此软预算在
  `evaluate` 里路由（`agent_max_tool_calls` + 墙钟），`recursion_limit` 只兜底，换算写成具名常量
  （`STEPS_PER_ROUND=3 / SPARE_ROUNDS=1 / FINISHING_STEPS=2 / RECURSION_SLACK=4`，
  `recursion_limit_of(soft_max_steps(3)) = 18`）并有一条用例**把软闸调到失效**专门跑兜底分支——
  否则那一支是一辈子只出错时才执行一次的死代码，出事时第一次执行就是第一次出错（R10）。
- **条件边与节点的类型注解会被运行时 `get_type_hints` 求值**：本文件顶部那句
  `from __future__ import annotations` 之下，注册进图的函数其注解类型必须**运行时可见**
  （把 langgraph 类型塞进 `TYPE_CHECKING` 会在 `compile()` 当场炸，而不是在我方代码里炸）。
  条件边返回未知路由值是 langgraph 自己的 `KeyError`，不带我们的码。
- **不用 `ToolNode`**（定案 5）：它的 `handle_tool_errors` 默认 `True`，会捕获**所有**异常把错误原文写进
  `ToolMessage.content`、图照常不崩——熔断不记、降级码不发、告警为零，而模型拿到一段错误文本继续瞎试。
  四件事它插不了手：参数闸要跑在执行**前**；失败回灌必须是固定话术 + 码而不是异常原文（R8，与
  `call.py` 口径 7 同 doctrine）；审计行要落 `audit_log`；配额耗尽时**拒执行但仍回灌**。另一个不一致：
  `ToolNode` 对多个 tool_calls 是 `asyncio.gather` 并行且没有串行开关，而我们的 tools 节点按原序串行，
  所以审计 `step` 序与副作用序天然一致，一条用例就能钉「乱序返回的两个 call 仍按原序落两行」。
