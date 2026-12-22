---
paths:
  - "src/kb/api/chat.py"
  - "src/kb/llm/breaker.py"
  - "src/kb/core/config.py"
  - "tests/test_agent_nodes.py"
  - "src/kb/processes/worker.py"
  - "tests/test_agent_reflow.py"
  - "src/kb/llm/tool_attempt.py"
  - "tests/test_api_agent_breaker.py"
---
# agent · 第 02 片（自动分片，内容逐字搬自 `agent.md`）

> 母文件 `agent.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **工具那一跳的超时 / 重试 / 熔断在 `llm/tool_attempt.py`，不在 `services/agent/`**（2026-12-19 开，
  P8 第二轮格 1）：执行段只**捕与折码**（`reflow._executed`），把「值不值得再打一遍、到点没有、
  桶开没开」交给那个信封——规矩 6。三条只有这一层说得清的形状：**(a)** 超时是**协作式**的，判据只落在
  尝试边界（进 `run_call` 前一次、每次 attempt 前一次），所以「工具真挂住不返回」那一半仍由它自己的
  传输超时兜，本信封兑的是「一次工具烧不穿整轮预算」，**别读成「工具挂起已治好」**；**(b)** 熔断桶键是
  `tool:<注册名>`，名字取自注册表而**不是模型回传的那串**——否则模型换个名字就能把一个挂掉的工具
  打到永远，且那串长度不受 `audit_log.target_id` 的 64 约束；**(c)** 异常契约是「拆掉 `ModelCallError`
  的壳、把 `__cause__` 原样交回」，所以 `_executed` 那两条既有 except 一字不改地继续成立，而唯一会漏到
  调用点的外壳是**熔断未放行**（`__cause__ is None`、`kind is None`、`detail["blocking_groups"]` 有值）。
  **接线已于 2026-12-19 P8 第二轮格 2 落地**（第 5 道「墙钟」拒执闸 + `GenerationCode.TOOL_TIMED_OUT`
  归因码 + `AgentNodes.attempt_budget` + `core/config.py:agent_tool_timeout_seconds` + `api/chat.py`
  装配）。那条「零消费者」的判据**换形状**：按调用式扫 `grep -rn "run_tool_attempt(" src/` 现量
  **1**（唯一消费点是 `reflow.py` 的 `_executed`），裸名扫是 5（含定义、`__all__` 与两处散文——同
  `password_length_issue` 那一课，计数句的判据必须与结论同形）。**验收只到替身级**，锚分两档不重叠：
  信封与折码在 `tests/test_agent_reflow.py` 的 `test_the_tool_deadline_bites_while_the_round_budget_still_has_room`
  与 `test_the_wall_clock_refuses_before_the_tool_is_touched`；节点这一侧（同时钉 `hard_deadline` 取
  `state.deadline`、额度、trace、码）在 `tests/test_agent_nodes.py` 的
  `test_the_node_burns_the_tool_line_while_the_round_budget_still_has_room`，连同它上面那发
  `test_the_attempt_budget_is_built_from_the_tool_hop_fields_only` 一起是「接线链最后一环」的唯一锚。
  真百炼 + 真网关上「工具级超时先于
  `agent_total_budget_seconds` 咬人」从未真触发过一次——它要的前置是 `*_server.py` 那一族（四样齐），
  而那一族的现有六发不含挂起的工具。**同批量到的一条两档事实**（变异复验的副产品，别写成一句）：
  - 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/agent.md`「那枚错接 retry 的变异：两档红法同时成立」一节（2026-12-20 外迁）。
- **工具级熔断不再「仅 worker 路径」（2026-12-21 P8 第三轮 格 10）**：`CircuitBreaker` 此前唯一的
  构造点在 `processes/worker.py`，于是 HTTP 进程里那枚信封永远面对一张空表——「实现了工具级熔断」
  这句话在在线通路上是空的。现在 `create_app` 也装配一枚进程级的（与 `LLMClient` 同生命周期，
  **不挂 Session**，**不给注入位**），`api/chat.py` 把它经 `_AgentTurn` 转给 `build_agent_nodes`，
  同一枚再经 `AgentNodes` 转给 `AttemptBudget.breaker`。**两句限定要一起说**：固定管线
  （`mode="fixed"`）至今不接它（那条通路没有工具那一跳，模型那一跳要不要接是另一次裁决）；
  而**真上游从未把它打跳过一次闸**——验收只到替身级（`tests/test_api_agent_breaker.py` 三发，
  判据是**网关计数**而不是响应帧或耗时）。两条只有这一层说得清的连带事实：
  ① **同一枚 breaker 同时点亮工具与模型/决策那一跳**，所以「按桶隔离」的证据必须在计数上分头涨
  （去掉桶键里的工具名会让「一个网关抖一下、另两个业务系统一起停摆」全绿）；
  ② **被拦那一发在 `audit_log` 上与「派发后失败」同码同形**（`ToolTrace.as_detail()` 六键里没有
  `dispatched`），所以界面上分不出「网关回了错」与「我方压根没发」——本家用例用计数在测试里分开，
  生产里分开它属独立一格（在册）。另有一条不在本层而在 `llm/breaker.py` 的事实影响这一格的读法：
  生产通路只调 `state()` 不调 `allow()`，故**半开探测额度与失败窗口翻倍两格不生效**——
  口径与判据在 `rules/http-entry.md` 第⑤区那两条。
- **模型声明几条就交回几条 tool 消息，一条不能少**（R6）：少一条就是一条孤儿 `tool_calls`，下一发请求
  上游 400，被 classify 成 `BAD_REQUEST → FAIL_FAST`，读起来像「模型抽风」而不是「我们没回灌」。
  而 **`id` 不会被 SDK 补也不会合并**（实测，与「缺 id 自动补」的印象相反）：缺 `id`/`args`/`name`
  任一个都是 `TypeError`（发生在 `_generate` 内 ⇒ 环内 ⇒ 我们看不见），给了 `id=None` 或 `""` 则
  **原样带上 wire**，同一轮两个同名 id 也原样保留——回灌后上游分不清谁是谁。所以空 id / 重复 id /
  没有工具名都在**环外**由 `turn_of` 判成「响应不可信」（`ToolResponseError`，502，不重试——重试只会
  再拿一次同样回灌不了的响应，折进 `model_call_failed` 就看不出「上游在产畸形调用」）；
  `ToolCall` / `AssistantTurn` 构造期那两道 `ValueError` 挡的是**我们自造**的形状，不是上游那条。
