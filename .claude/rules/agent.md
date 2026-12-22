---
paths:
  - "src/kb/services/agent/**"
  - "src/kb/services/mcp/**"
  - "src/kb/llm/toolcall.py"
  - "tests/test_agent*.py"
  - "tests/test_mcp_stdio.py"
  - "src/kb/llm/tool_attempt.py"
  - "tests/test_llm_tool_attempt.py"
  - "tests/test_llm_toolcall*.py"
  - "tests/mcp_demo_child.py"
---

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
- **上游 `arguments` 有四种撒谎形状，只看得见一种**（`toolcall.py` 口径 2/3）：非法 JSON 与纯空白
  → langchain 放进 `invalid_tool_calls`，翻成 `rejected=True`（这一种看得见）；合法 JSON 但是标量
  （`7` / `"text"` / `true`）→ **AIMessage 构造期** pydantic `ValidationError`，发生在 `_generate`
  之内 ⇒ 环内 ⇒ classify 成 `UNKNOWN` 后走重试环；合法 JSON 但假值非标量（`[]` / `null` / `0` /
  `false`）→ **静默变成 `args={}`**，与「这工具本来就没了必填参数」同形。所以
  **`ToolCall` 刻意不存 `raw_arguments`**：被拒那条过完 langchain 后原文在**任何地方都不留存量**
  （实测 `additional_kwargs` 与 `model_dump()` 都只剩解析值），存一个「有时有值」的字段等于让读的人
  分不清「空串」是上游真给了空串还是我们压根没看见——只有一个 `rejected` 布尔。因此
  `tool_arguments_rejected` 这个码的边界只是第一种，**别把它当畸形 args 的全覆盖守卫**；而
  `rejected` 必须另存进状态的 `pending` 通道（`assistant_message` 把被拒那条的 `args` 落成 `{}`，
  从消息里读不回「这条是畸形 args」）。合并两份清单时的次序是**可执行的在前、被拒的在后**（口径 7）：
  这让「被拒的不抢执行配额」成为次序本身的性质，而不依赖节点记得判。
- **配额的计量口径是 `dispatched`，不是 `trace.ok`**：跑通与跑挂都算 dispatched（上游真被捶过一次，
  不计就给「反复撞同一个挂掉的网关」开了一个没有上限的循环），五道拒执闸里派发前到点的那一支与参数闸
  挡下的都不算（否则一次「模型连发 4 条而配额是 3」会让出口报「已用 4 / 上限 3」这种自相矛盾的账）。
  五道闸的次序是裁决不是巧合：**畸形 args → 未知工具 → 重复 → 额度 → 墙钟**（2026-12-19 P8 第二轮格 2
  追加第五道，此前是四道）；把额度提到最前，会让「配额满那一步恰好还有一条畸形参数」只报
  `steps_exhausted`，运维看不出真正卡住的是参数格式。反过来把重复放到额度之后，会让一条本不花上游钱的
  重复调用被报成超配额。
  **第五道是一次刻意的落点偏离**：它的判据不住 `reflow.py` 而住 `llm/tool_attempt.py:AttemptBudget.deadline_of`
  （`min(整轮硬截止, 本工具上限)`），本层只在**派发之前**到点时记一笔 `dispatched=False` / `elapsed_ms=0`
  的账——与前面四道同形；重试环里到点那一支真打过，因此 `dispatched=True`。在这里重写一遍 `min(...)`
  就有两处合流点，而两处漂移的方向是「工具级超时与整轮预算谁先咬人」变得不确定。折码三档不许互顶（规矩 10）：
  `tool_timed_out` → 调 `agent_tool_timeout_seconds`；`tool_unavailable` → 查网关（未注册工具 / 上游报错 /
  熔断未放行 / 重试额度烧尽四事同码，处置人是同一个）；`steps_exhausted` → 调 `agent_max_tool_calls`。
- **去重键与 token 估算都必须先把 `MappingProxyType` 摊平**（本机实测）：json 的 C 编码器不认
  `mappingproxy`（`TypeError: Object of type mappingproxy is not JSON serializable`），而
  `ToolCall.arguments` 的每一层都是它。所以 `call_key` 先 `dict(...)`、`json_shape` 带
  `default=_shape_of`；不写这一步，「JSON 规范化」只剩 docstring，而它的症状是**静默多烧钱**
  （键序或空白不同就漏去重）。`ensure_ascii=False` 同承重：否则一句中文问题被估成六倍长度，
  预算预检会在**该摘历史之前**就开始摘历史。
- **身份绝不来自模型**（定案 7）：两道闸位置不同——注册期 `ToolRegistry` 拒任何撞嫌疑的参数名，
  运行期每个工具的参数解析器对未知键拒（**不静默忽略**：忽略就是把模型的错误参数变成一次「成功」的
  工具调用）。判据是**结构**而非字面量清单（`gate.py`）：NFKC + casefold + 只留 ASCII 字母数字归一后，
  比「词根 × 后缀」（`user/actor/employee/tenant/principal/role/kb/document/…` 乘上
  `s/id/ids/no/key/name/ref/type/flag/list` 的复数与派生形）、整名短形（`uid/openid/unionid/isadmin/…`）
  与子串标记（`admin/impersonat/behalf/asuser/actas`）三档。**复数与派生形必须在后缀表里**：
  `operator_ids` 是真实世界最常见写法，逐个字面量的名单永远慢复数一步且不报错。
  两条刻意的例外要记住：`order` / `file` **不是**身份词根（`order_id` 是被查的对象，定案 13 破口 B
  要的正是「模型可以填 order_id，归属由网关挡」——把它当身份拒掉，订单工具就没法按 id 查单）；
  `uid` 只按整名命中（进词根走 `endswith` 会把 `guid` / `fluid` 一起拒掉）。归一化**只用于比对**，
  不改写存下来的名字，而它折不回同形字（西里尔 U+0435 不是兼容字符，NFKC 原样留着）——所以更硬的一条是
  `NAME_PATTERN` 要求 ASCII 小写下划线，非 ASCII 名字注册期就拒，代价是外部 server 的驼峰参数名会让
  整个工具被拒（有意 fail-closed）。
  **2026-12-16 步 B' 给这份名单补了六枚词根**：`session` / `cookie` / `token` / `password` /
  `credential` / `emp`——自建登录落地后「模型填一个会话 id」与「模型填一个 user_id」才是同件事的两种写法
  （此前只有后者有形状）。三件事一起记：①**误伤是现量过的**（`temp` / `temp_id` 走 `emp`，
  `page_token` / `max_tokens` / `token_type` 走 `token`；三枚生产工具的参数名 `query` / `period` /
  `order_id` 加前加后都是 False，而唯一的外部通路 MCP 桥默认全拒 ⇒ 仓内没有现役工具被这六枚拒掉）；
  ②**两个残留洞是判定不是漏改**：`password_hash` / `cookie_value` 仍 False（`endswith` 只看词尾，
  补 `hash` / `value` 进后缀表会连着拒掉 `content_hash` 一类），`runtime` 由 `mcp.py` 的
  `_RESERVED_ARGUMENTS` 自己拒（成因是吞参数不是冒名，报成身份字段会把修法指错地方）；
  ③收窄「别写成排除串」——在 `is_identity_name` 之外给某个词根加例外就是第二份判据。
  `kb_search` 的 schema 只有一个 `query`，多给一个 `kb_ids` 等于把租户与授权边界交给模型填。
  `ActorContext` 由装配点显式传入，构造期要求 `actor_user_id == principal_view.user_id`、
  `actor_user_id` 是正整数（不接受 `None`——「查所有人的报销」不该是一个能构造出来的形状）。
  身份名的归一化判据只住 `gate.py` 一处——一条变异把它写成「过滤 `canonical(k) != "user_id"` 的键」
  照样全绿，因为 `canonical` 折掉下划线（`user_id` → `userid`）使判据永不命中：**锚点唯一是必要条件
  不是充分条件**，锚串的语义也得真的改变行为。
- **数值判定住工具内的纯函数，金额是整数分**（定案 9）：`evaluate_overruns(facts, limits)` 先按类别求和
  再比较、比较符是 `>`（`used == limit` 不报超）、**「有台账无标准」必成一条「无法判定」的 fact**
  （从输出里消失会被读成「查过了，没超标」，是本函数最坏的静默形状），空台账不等于合规。
  限额与台账**同批返回**（`ExpenseSnapshot`），KB 政策文本只回答「标准为什么是这样」，不参与判定——
  否则定案 9 禁掉的形状会从「让模型从自然语言里抠数字」这个入口回来。渲染成「元」只走 `//` 与 `%`，
  `/100` 出 float 被污染的恰是「超标 1 分」这类边界结论的呈现。
- **演示数据住 src 且自带运行时读数**（定案 10 / 11，用户 2026-12-10 拍板「差旅系统到时候 mock 数据即可」）：
  `src/kb/services/agent/tools/mock.py` 是 P6 装配点要 import 的真模块，因此**不从
  `agent/tools/__init__.py` re-export**——装配点写全模块路径，让「谁接了假数据」在 grep 里一眼可数，
  这是 R11 唯一的技术防线。`simulated=True` 写死在类里，恒追加 `business_data_simulated` 进
  `degraded_codes`：换真网关是**换掉整个类**，不是把那一行的 `True` 改成 `False`（后者造出一个
  「真数据 + 假标记」与「假数据 + 没标记」都能存在的开关，而且没有任何用例能发现漂移）。
  **不加 `agent_business_data_source` 这类 Settings 开关**：真报销系统不存在，合法取值只有一个，
  而把「生产在用假数据」从一次 review 可见的显式 import 稀释成一行 `.env` 值只会让防线更薄。
  身份靠数据集挡住而非注释（定案 13 的两道破口）：`(1,7)` 与 `(1,8)` 的类别集不相交（挡住「收到 actor
  却按 period 全量返回」），`(1,7)` 与 `(2,7)` 同 `user_id` 跨租户且结论相反（`tenant_id` 被无视在这里
  零报错），他人的 `order_id` 返回**未命中**而不是报错（报错就是「这个号存在，只是不是你的」的探测
  oracle，模型一轮能枚举一批——这条写在 `OrderGateway` 的协议 docstring 里，是契约条款不是 mock 的好心）。
- **`audit_log` 的第一个生产者，两个字面值是对外形状**（`agent/ledger.py`）：`action="agent_tool_call"`
  与 `target_type="tool"` 走的是 `ix_audit_log_action` / `ix_audit_log_target`，是合规查询的维度而不是
  自由文本——**改名等于清空看板的这个查询维度**。`detail` 只有步序、`call_id`、ok、耗时、脱敏参数摘要、码：
  `summarize_arguments` 在**轨迹构造那一刻**就把串遮成 `<masked:N chars>`（轨迹构造点就是 sanitise 点）。
  **判据是「留不留」而不是「脏不脏」**：`outcome._is_safely_recordable` 要的是
  `[A-Za-z0-9_-]{1,32}` 的 **fullmatch**——只有短 ASCII 标识符形（`2026-12`、`ORD-7`）原样进账，
  其余（含空白、**含任何非 ASCII 字母**、超 32 字符）一律遮。这里原先写的是「含空白的串」，
  那句在本轮被现量否证（2026-12-22 任务 6 接线：中文 `接线` 一个空白都没有，仍落成
  `<masked:2 chars>`），而它同时被抄在 `services/agent/ledger.py` 与 `services/audit/reads.py`
  两份 docstring 上——**三处同批改**，因为「判据描述与实际判据相反方向漏」的形状是：
  有人拿这句话当判据写断言（`tests/test_api_agent_mcp.py` 第 1 发首跑正是如此），红在断言而不是红在行为。
  里面没有报销金额、没有知识库正文、没有用户问题。**`created_at` 排不出轨迹序**——`now()` 不带 fsp
  参数 ⇒ 默认值只有秒精度（`.claude/rules/environment.md` 早先已实测），一次问答串行跑三个工具落在同一秒是常态，唯一的定序依据是
  `detail["step"]`。`actor_id` 是 `FK user.id ON DELETE SET NULL`，只能传真实用户 id 或 None（塞工号或
  字符串在开了 FK PRAGMA 的会话里当场 `IntegrityError`）。只 flush 不 commit；图跑完后调用方回滚，
  审计行一起回滚——这是接受的取舍（孤儿行会让合规查询说假话，比查不到更糟）。
  **2026-12-19 起「调用方」有了 HTTP 侧那一个**：`api/chat.py` 的 `mode="agent"` 那一档把图接进
  问答端点，于是本模块从此有生产调用方，而「随答案同批」这个取舍第一次落到真实事务上——
  审计行随那次 `session.commit()` 提交，随 `_run_turn` 的 `except BaseException: session.rollback()`
  一起消失（**一次落库失败的问答不留任何工具轨迹**）。决定写在 `chat.py` 模块 docstring 第五节第二条，
  钉它的是 `tests/test_api_agent.py` 里那发「答案行 INSERT 失败」的用例（它断
  `audit_log` 归零，不是断「有回滚调用」）。在此之前本模块零生产调用方，那句「接线那个人要自己决定」
  是无主的；现在它有名字了，而 `request_id` 从
  `ActorContext` 带下来，按 `audit_log.request_id` 的列宽在构造期挡（R16：不挡则 SQLite 全绿、真库
  INSERT 撞 1406，而报错发生在审计行上而不是问答上）。
  **2026-12-20 P8 第二轮格 5-A 起这一族第一次有读端**：`GET /v1/audit/requests/{request_id}` 把
  `detail` 的六键**原样交出**（`step` / `call_id` / `ok` / `elapsed_ms` / `arguments` / `codes`），
  读端不重做遮罩也不收敛成摘要——遮罩做在构造那一刻，读端重算等于承认有两个 sanitise 点。
  两条连带要说白：① 本文件那句「改名等于清空看板的查询维度」从此**有了对象**（`action` 与
  `target_type` 是 `GET /v1/audit` 仅有的两枚自由串过滤器的取值，仍无注册表）；
  ② `docs/api.md` 问答流式那一节那句「图跑挂那一格仍只能从日志找回」**没有因为读端而改变**——
  读端读不到的是同一批行，别把「有 API 可查」读成「失败问答的轨迹可追」。
  读端口径的 canonical 在 `rules/http-entry.md`「审计账的 HTTP 读端」与 `rules/acl.md`「第六枚角色闸」。
- **两闸两码，别互相顶替**（定案 14 / R15）：`tool_output_truncated` 说的是「**模型**没看全」
  （`agent_tool_result_max_chars`，执行点 `tools/clamp.py`），`facts_truncated` 说的是「**我们**把结论丢了」
  （`agent_facts_max_chars`，执行点 `nodes.py` 聚合 facts 处），`facts_dropped` 说的是「prompt 预算挤掉」
  （执行点 `generation/prompt.build_prompt`）。三者运维该动的旋钮不同，混一个码就是「看板有降级但没人
  知道该修哪」。facts 的排序前提是**判定行恒先、明细行垫后**（从尾部截才伤得最轻）；不变式一句话：
  **超标结论要么完整在场，要么带着码消失，不许静默消失**。`clamp.py` 另有一条：
  `CLAMP_NOTE` 本身计入限量、`MIN_MODEL_TEXT_CHARS` 在构造期就拒（否则一个极小的配置会让模型收到
  一句提示语而没有正文）。
- **`period` 的 `current` 是哨件，时钟必填且无默认值**（定案 12 / R13）：形状闸住在
  `tools/period.py:parse_period`，**不是** `ToolSpec.select`——后者的白名单只有 `type` 与 `enum`，
  没有 `pattern`，所以 `YYYY-MM` 的正则挡在 schema 里也不会生效。给 `clock=utc_now` 这样的默认值就是
  留了「忘注入也能跑」的形状，测试会在每月 1 号漂成空结果（那个形状与「检索坏了」不可区分）；一次调用
  只读一次钟（两次可能跨月，把同一次查询劈成两个月份）。解析后的**具体**年月才进审计——哨件进审计
  等于没记。自然语言「本月」不做同义词归一：只认 `current` 一个写法，其余回灌话术里教格式。
- **`complete()` 是失败分派表的唯一入口，且新增了一个 `prefilled_codes`**（定案 2）：把
  `answer.py` 后半段整搬过去（`answer()` 签名与五条分派口径一字未改），`answer()` 与 agent 都调它。
  `prefilled_codes` 是为了「业务工具挂了但答案照出」这条新链路——降级证据若进不了 `degraded_codes`，
  用户看到的就是条满血的假答案。**没有新增 `FailureKind`**（理由见跨模块硬规矩，`CLAUDE.md`），
  agent 特有的闸门（未知工具 / 参数被拒 /
  配额耗尽 / 工具异常回灌）住在 `agent/`，与 `policy.decide` 无交集。
- **最终装配不带工具历史，facts 段不带角标**（定案 1 + 定案 9）：`complete` 仍走
  `build_prompt(question, 累计来源, facts=...)`。「编号与提示里的 `[n]` 来自同一次装配」「收缩后稠密
  1..k 由 `build_prompt` 独产」「预算在触网前算清」这三条不变式，只要让模型在 tool 消息里看到**无编号**
  正文就全破；而给业务事实编角标就是让角标指向一段库里不存在的文本。决策阶段的 tool 消息回灌的是
  精简文本（截断 + 一句「完整正文将在作答时提供」）。
  **`_INSTRUCTION` 必须与 facts 段同步改**：写死「不得使用来源之外的知识」而不给 facts 开口，
  模型会答「标准我不知道，报销记录我也看不到」。
- **多次 `kb_search` 的 citations 按首见去重拼接后，「进来的次序就是相关性次序」不再成立**：
  第 2 次查询的头名排在第 1 次末名之后，而 `prompt.py` 的尾部收缩是按这个次序立论的。`Citation` 不带
  分数，本轮**不假装重排过**，只在 docstring 与本节承认这个语义。顺带两条 `tools/kb_search.py` 的口径：
  「没召回到」与「召回了但引用全被摘掉」是两支两码（`kb_no_hits` / `kb_citations_dropped`，同一族混码
  会让运维去查检索而不是查授权），只把「索引挂了」折成 `ToolExecutionError`，降级码原值透传且排在最前。
- **MCP 桥的四条硬规矩**（`agent/mcp.py`。两批读数：**2026-12-10** 那份用内存假 session 驱动真包，
  **2026-12-20** 起这四条 + 装配点那三件在一条真 stdio 会话上各有一条往返读数，落在
  `tests/test_mcp_stdio.py`（传输层在 `services/mcp/`，见下面「MCP 的 stdio 层」一节）。
  「未连任何真 server」那句自 2026-12-20 起不再成立，但**它只到进程级**——对手件是本仓自己写的
  server，所以证的是传输层与转换层的契约对得上，不是某个真实第三方 server 能接）：
  **默认全拒**、必须显式 allowlist（`agent_mcp_allowed_tools`，适配包**没有**官方过滤参数，白名单是唯一
  闸门）；`tool_name_prefix` 默认 `False`（且该参数被描述为将随 `langchain.mcp.MCPAdapter` 移除）⇒
  `{server}_` 由桥自己拼，否则两个 server 各有一个 `search` 时**静默只剩一个**，且前缀是模型唯一看得见
  的来源标记；转换期跑与注册表**同一套**闸门，不在桥里另写一遍判据；发现只能在装配期（`get_tools()` 是
  协程，节点里做发现会把事件循环带进同步链路，也让「一次问答连了几次 MCP」不可数）。装配点另有三件事
  是硬的：`handle_tool_errors=False`（默认 `True` 会把 `isError=True` 的失败渲染成一段**正常文本**，
  桥看成「成功且非空」）、同步化归装配点（转换出的工具只有协程实现，`.invoke()` 直接
  `NotImplementedError`）、`call` 必须返回 `str`（实测内容块列表里会有 `{'type':'image',...}`，
  非 `str` 当场报错而不是自己编一套拼块规则）。还有一条只有实测才能发现的吞参数形状：
  `call_tool(runtime=<InjectedToolArg>, **arguments)` 占了 `runtime` 这个槽，远端同名参数**不会发往服务器**。
  - 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/agent.md`「2026-12-20 的真往返把吞参数的后果收窄一档」一节（2026-12-20 外迁）。
  - 现行判定：远端同名参数被吞后不是静默成功——它长成可分支的拒用；收窄那一档的两次对照读数在 `docs/progress/rules-readings/agent.md`「2026-12-20 的真往返把吞参数的后果收窄一档」一节。
- **MCP 的 stdio 层**（`src/kb/services/mcp/`，2026-12-20 P8 第二轮格 3；量具全部在
  `tests/test_mcp_stdio.py` + `tests/mcp_demo_child.py`）。这一层的口径有七条是**只有真连才说得清**的，
  所以它们不能靠上面那条桥的 docstring 传递：
  - **分工是「契约 / 传输」两半**：`agent/mcp.py` 管远端说的是**什么**（全名 allowlist、前缀、注册期闸、
    去毒限量），`services/mcp/` 管**怎么真的连上**（子进程、握手、发现、同步封套、生命周期与超时）。
    真包（`mcp` / `langchain_mcp_adapters`）的 import **只住这一层**——上面那条桥吃的是已归一化的
    发现清单，把真包塞进它会改 `tests/test_agent_layering.py` 的放行名单，而那份名单**刻意不含**
    `langchain_mcp_adapters`（它同时是「不在名单里的第三方」的探针）。**本层不住 `llm/`**：
    MCP server 不是模型通路，它的失败已由 `llm/tool_attempt.py` 在工具那一跳统一记账，本层再造一套
    重试/熔断就是规矩 6 要挡的第二入口。**本层只交两样**：一条活会话，以及「到点没回」这一事实。
  - **一条射程事实（2026-12-22 任务 6 的 E 起换口径）**：那条「`services/agent/**` 不得 import
    供应商 SDK」的 AST 闸按 `_agent_modules()` 只 glob `services/agent/**`，**至今不覆盖
    `services/mcp/`**——这一点没变，变的是「MCP 层没有结构闸」那半句。它现在由
    `tests/test_agent_layering.py` **第 5 节**用一份**独立名单**覆盖（「别在 MCP 层造第二套上游
    客户端」由此从「模块头口径 + review」升为有闸）。三条口径要跟着改：
    ① **两份名单不许合并**——`langchain_mcp_adapters` / `mcp` 在这一层是存在的理由，而在 agent 侧
    恰好是「不在名单里的第三方」探针的**靶子**，共用一份则两处都判不对；
    ② 这条闸是**三发而不是一发**，且分工现量过（同一份注入，三种坏法各有归属）：禁名单那一发只认
    六枚 SDK/配置名，「第三方集合恰好两枚」那一发能抓到**名单外**的新依赖（注入 `anyio` 时前者绿
    后者红），探针那一发管「名单被人写窄」；**只写第一条的话第二、三种漂移是静默的**；
    ③ MCP 层扫相对 import 时**必须换折锚点**（两个包名段数相同，只有**单点**那一支会折错，而它正是
    包内 import 那一支）——撤掉锚点参数的读数不是「漏判」而是**方向闸说谎**：纯包内 import 会被报成
    `services.mcp → services.agent` 的依赖边，而禁线那一发照样全绿（`docs/progress/p8-round3.md`
    格 22 §4 的 M8）。所以「agent 层的 import 禁线」这个说法从此要**按族点名**。
    覆盖到 `services/**` 的一直只有「不得构造 langchain 消息」那一发（第 2 节，root 就是 `services/`）。
  - **两个放行信号不可合一**：`_handed`＝「握手**有结论**了」（成功或失败都置位，放行 `__enter__`），
    `_finished`＝「常驻任务**真退出了**」（`close()` 等它才意味着子进程拆完）。合成一个是**必然超时**
    ——本模块第一稿正是那形状，症状是 `__enter__` 报「未在 20s 内完成握手」而远端 0.3s 就答完；
    2026-12-20 的变异复验把 `_handed.set()` 挪到等待之后，红法**不是断言不过而是夹具进不去**
    （1 error / 21.53s）。**另有一处同族但更轻的**：`close()` 的两条 warning 分支（任务取消后仍不退、
    join 后线程仍活）**至今未跑过**——要命中得伪造本层自己的 `Event`/`Thread`，那是在测提线木偶。
    所以「会话关干净」是**结果级**证据（`test_closing_the_session_reaps_the_child_process` 读
    `os.kill(pid, 0)` 抛 `ProcessLookupError`），而「关不干净会不会响」是未验项。
  - **超时之后这条会话就作废**：`future.result(timeout)` 到点抛的是**等待方**的超时，投进去的协程
    不会被取消（与 `llm/tool_attempt.py` 那条「协作式超时抢不动真挂起的线程」同族，这一跳挂的是
    **别人的 stdio 管道**）。超时后请求与响应的配对不可信（远端仍可能把上一发回给下一发，而那种答案
    在账上是**成功**），于是会话标成**滞留**、后续调用直接 `McpStaleSessionError`
    （锚 `test_a_tool_that_overstays_marks_the_session_stalled`）。**别把这一格读成「MCP 挂起已治好」。**
  - **`call_timeout` 的默认值必须大于 `agent_tool_timeout_seconds`（30.0）**：一次工具烧穿预算时
    要先咬人的是 `llm/tool_attempt.py` 那一跳——**只有它发得出 `tool_timed_out` 这个归因码**；
    本层的 60.0 是兜底，到点折进 `tool_unavailable`，处置人从「调预算」变成「查那个 server」。
    次序由 `test_the_two_default_timeouts_keep_the_attribution_order` 钉住（改小当场红），
    两枚默认值本身是**策略取值不是实测值**。**配置形状也在构造期挡**：`args` 给裸串会被逐字符拆成
    参数序列、`server` 会拼进**模型看见的全名前缀**所以按标识符形状挡（它是配置事实不是展示名）。
  - **异常族是一枚基类三枚子类，而子类会顶掉 `pytest.raises` 的区分力**：
    `McpTransportError(ToolExecutionError)` ← `McpStaleSessionError` / `McpSessionClosedError` /
    `McpUnsupportedContentError`。挂 `ToolExecutionError` 是为了走既有分派（桥上折 `tool_unavailable`），
    分三枚的理由是**处置人不同**（滞留与传输找那个 server，「会话已关闭」与「没发现就调」找我方那一行
    `with` 的作用域）。**只断基类会让「没发现就调」顶替成一次看似成立的超时**，所以本层的断言一律先看
    `detail["stage"]`（`initialize` / `tools/list` / `tools/call` / `closed` / `not_discovered`）。
  - **内容块 → `str` 的规则住在这一层，且必须住这一层**（上面那条桥只声明「非 `str` 当场报错」，
    而「远端回了一张图」这句话的成因是块类型）。规则：**只收 `type == "text"` 并用换行拼接；
    出现任何非文本块整条拒**。不「跳过非文本只留文本」——那会把「工具给了图」洗成「工具给了半句话」，
    而模型的预算按半句话算；同族另一格是**多块拼接而不是取首块**（只取首块在测试里读起来完全正常）。
    一条**已认的有损**：现量 `converted.ainvoke()` 交回的是**已拆包**的内容块列表（artifact 在进本层
    之前就脱手），所以「本通路只走文本」目前是**上游做的**、没有闸；改成 `.coroutine` 直调时
    「要不要交给模型」要显式裁决。
  - **失败短串只到形状为止**：`_brief` 折行并截 160 字符，远端自己写的那句话既不该撑爆日志也不该
    带出正文或凭据（与 `rules/evaluation.md` 探针那条「不拼 `str(exc)`」同族）。同族另一格：
    `create_session` 内部是 anyio task group，异常若**穿出**那层 `async with` 会被包成
    `BaseExceptionGroup`（真读数：`ExceptionGroup: unhandled errors in a TaskGroup (1 sub-exception)`），
    于是 `tools/upstream.py:call_upstream` 记的 `cause` 会变成「有一组错」而不是「哪个错」——
    `_unwrap_group` **只拆单支**，多支保留（两组错与一个错不是一个事实，规矩 10）。
  - 现行判定：三枚工具的执行都过 `services/agent/tools/upstream.py:call_upstream`，其余失败一律翻成 502 一族的 `ToolExecutionError`——工具那一跳往上只有这一个收口点。
  - **这一档跑在默认门禁里**（`make test` 就跑到，不要 `RUN_INTEGRATION`、不要容器、不要凭据），
    判据是「起的是本机子进程」而不是「起的是外部服务」；代价是 `make test` 多约 22s（2026-12-20 现量）。
    **它因此不得叫 `*_server.py`**：`tests/server_gate.py` 那个后缀 glob 是门控在册欠账的判据，
    而 `tests/mcp_demo_child.py` 是**被子进程执行的夹具程序**、压根不该进 pytest 收集
    （`test_every_server_module_routes_through_the_shared_gate` 当场炸过一次，处置是改名而不是放宽 glob）。
- **Evaluator 判不了「答不答得上」**（R4，本轮接受的天花板）：`evaluate.py` 是纯函数 + 注入时钟，四条
  判据只覆盖「未消化的 tool_calls / 工具成没成 / 来源数 / 配额与墙钟」。因此「标准查到了但答非所问」
  会被判成充分。`steps_exhausted` 一码盖两因（配额用完与墙钟到点）也是有意的取舍——分开要新增码，
  而出口账目与 P6 看板今天都只关心「证据不全」。模型自评（LLM-as-judge）与充分性评测的**判据**
  已在 P5 第一轮落地为单一源（`evaluation/judge_spec.py`：充分性 / 引用忠实度 / 注入抵抗），
  接缝仍留在 `complete()` 上；**第四节点本轮刻意不实现**。判据在 2026-12-11 已有**一次真读数**
  - 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/agent.md`「判据在 2026-12-11 的那一次真读数」一节（2026-12-20 外迁）。
  所以这条天花板**原样留着**，不是已清；不接第四节点的理由从「零读数」换成了「有一次读数、
  不足以定阈值」。这是一个更强的位置，不是一个被削弱的立场。

**本轮不主张服务端结论**：图的装配、消息转换、那一族拒执闸（闸数随轮次长，2026-12-19 格 2 起是五道，
故此处不写枚数）、审计、去重、预算在 SQLite + Milvus Lite +
注入的假决策客户端 / 假网关上真跑（`make test-cov` 下 `services/agent/**` 与 `llm/toolcall.py` 逐文件
100%，主链路 `tests/test_mainline_lite.py` 的第五段两条用例跑完「两个事实来源一句话答完」与它的
负对照，九条变异复验逐条命中且红都落在这两条上）。以下四条已在 2026-12-11 拿到真读数
（`tools/probe_tool_calling.py` 退 0，端点 `token-plan.maas.qianwenaiapi.com/compatible-mode/v1`、
模型 `qwen3.7-plus`，走的就是生产那条链）：

- 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/agent.md`「2026-12-11 那四发 probe_tool_calling 真读数」一节（2026-12-20 外迁）。

一条**新暴露出来、此前没写过的形状**：带 tool_calls 的响应**可以同时有非空正文**（实测
`parallel=False` 那发 139 字、`parallel=True` 那发 60 字）。任何「有 tool_calls 就当没有正文」的
写法（例如为了决定要不要把中间文本透给用户而读 `content`）都是错的；本轮 nodes 没有这样写，
但 P6 做流式出口时会第一次被需要。

以下**仍未实测**：`tool_choice` 各取值的支持度、**流式**下非法 `arguments` 的可见性
（探针跑的是非流式，`invalid_tool_calls` 在流式增量里怎么拼仍未看）、真上游产畸形 `args` 的四种
撒谎形状在本模型上的实际分布（本次四发全部「被拒 0」，等于一次都没触发）、
`tool_calls` 的 `id` 是否**恒**唯一且非空（本次四发都拿到了可用的 id——探针走的是
`toolcall.py` 那条转换，空或重复会被 `turn_of` 当场判成「响应不可信」而报失败，四发全过说明
**这四发**没问题，但探针没有把这一条写成独立断言，不能当契约）。仍未跑的还有：LangGraph 在常驻进程里的
线程 / 事件循环交叠（同步 `.invoke()` 之外还有一层它自己的执行器）。**MCP 那一族要按两半说**（2026-12-20）：
`initialize` 握手、`tools/list`、`tools/call` 在 stdio 上**已有进程级读数**（`tests/test_mcp_stdio.py`，
下面「MCP 的 stdio 层」一节点名）；仍**零读数**的是鉴权、`tools/list_changed` 热更新、
`streamable_http` 传输，以及**任何非本仓自写的 server**。**已认的有损项**：订单字段形状没有
任何真实依据（是为验「多业务工具注册表」而造的第二个形状，不是对外契约）；限额是全公司一张表（真实
标准按职级 / 城市 / 舱位分档）；`ToolExecutionError.detail` 的上游原文在这一层没有日志出口，与 P4 记的
`DropReason` 分布不出门同属 P6 观测面（P4 那三条里的「`degraded_codes` 无列」已被迁移 `0004` 解掉，
见 `.claude/rules/generation.md` 那条）。

**2026-12-19 P8 第一轮给本层第一次拿到真环境读数**，两份新档各证一侧、互不顶替：
`tests/test_api_agent_mysql.py`（真 MySQL 8.4 + 替身向量与替身决策）证的是**落库那一侧**——
`audit_log` 的 JSON 列在真库上往返、`request_id` 与 `actor_id` 两条外键、跨连接的提交与回滚
（上面那格「仍未跑」里的真库审计写入就此有读数）；`tests/test_agent_flow_server.py`
（四样前置齐备的隔离栈，走 `tests/server_gate.py:module_gate`）证的是**只有整链给得出的那一族**：
两条链的分岔证据（**2026-12-21 起是 `meta.chain` 与工具账**——原列在这里的「帧形状分岔」随任务 2
接线作废，两档帧形从此相同）、引用只能来自 agent 自己发过的那次 `kb_search`、每枚引用追得到真库活行与
真 standalone 活行的交集、真模型自己挑的工具名与参数脱敏、局外人档零证据、同一会话先 fixed
后 agent 仍只有一个落库点。两档合起来**仍不主张**：`tool_choice`、流式下的畸形 `args`、
常驻进程里 LangGraph 的执行器交叠、也**不主张首字延迟**——
（MCP 那一族曾在这句里，2026-12-20 起它由**第三份档**单独证到进程级，见上面「MCP 的 stdio 层」；
这两档本身仍不跑 MCP。）
`TestClient` 取回的是整截响应体，所以那一档的墙钟只进 `sp.report` 读数、不进断言
（同上那条量具限制写在 `rules/evaluation.md` 的对照表下面）。**这句的理由自 2026-12-21 起换了一半**：
原先它还叠着一条「agent 那一档整档没有中间帧」，而任务 2 的接线让 agent 档也逐块外吐，
两档帧形从此逐字同形——承重的那条从「那一档没有中间帧」变成「TestClient 拿不到逐帧到达时刻」，
结论没变而支撑变了，**别把这句读成「delta 已可按时钟断」**。
**接线没有动定案 6**：`compile(checkpointer=None)` 一字未改，本轮没有 HITL 也没有断点续跑——
「让 HTTP 走到这张图」与「给这张图加状态持久化」是两笔裁决，混在一格里会把三天的活变成两周。
