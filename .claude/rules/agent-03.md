---
paths:
  - "src/kb/llm/tool_attempt.py"
---
# agent · 第 03 片（自动分片，内容逐字搬自 `agent.md`）

> 母文件 `agent.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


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
