# rules/agent.md 的带日期读数与沿革抄录（2026-12-20 外迁）

正文逐字来自 rules/agent.md，不做改写；约束本体仍住在 rules 里，本文件只是证据本体。

### 工具那一跳的超时 / 重试 / 熔断在 `llm/tool_attempt.py`，不在 `services/agent/` · 那枚错接 retry 的变异：两档红法同时成立

来源：`rules/agent.md`「工具那一跳的超时 / 重试 / 熔断在 `llm/tool_attempt.py`，不在 `services/agent/`」一节。

  把 `attempt_budget()` 的 `retry=self.tool_retry` 错写成 `retry=self.retry`（决策环那一位），替身级
  红法**不是**「折成 `tool_unavailable`」而是 `httpx.ConnectTimeout` **穿出** `_executed`——
  `llm/tool_attempt.py:_propagate` 在有 `__cause__` 时裸重抛 cause，而 `_executed` 那四枚 except 不含
  httpx 系。生产侧到不了这个形状，
  因为三枚工具都过 `services/agent/tools/upstream.py:call_upstream`（其余一律翻成 502 一族的
  `ToolExecutionError`）。所以「会折成 tool_unavailable」与「会穿出」两句**对同一枚变异同时成立，
  只是档位不同**——把它写成任一句都是另一种静默。

### MCP 桥的四条硬规矩 · 2026-12-20 的真往返把吞参数的后果收窄一档

来源：`rules/agent.md`「MCP 桥的四条硬规矩」一节。

  **2026-12-20 的真往返把「吞」的后果收窄了一档**：它**不是静默成功**——显式把 `runtime` 一起交下去，
  远端自己的校验响回 `runtime Field required`（锚 `test_the_injected_runtime_slot_really_swallows_the_argument`）。
  桥单独拒的理由因此**不是**「挡一次悄悄丢参数」，而是「挡一条**错话指错人**的路径」：那句响回来的
  「模型少填了必填项」会把排查指向模型与 prompt，而真成因在我们这行转换。同一个名字在身份闸那一族是
  **有意留下的洞**（上面「身份绝不来自模型」那条的 ②：`runtime` 不走 `gate.py`，由 `_RESERVED_ARGUMENTS`
  自己拒——把它报成身份字段也是把修法指错地方）。

### Evaluator 判不了「答不答得上」 · 判据在 2026-12-11 的那一次真读数

来源：`rules/agent.md`「Evaluator 判不了「答不答得上」」一节。

  （`tools/probe_llm_judge.py` 在 `qwen3.7-plus` 上退 0：形状可解析、同料两发判定一致、
  只换矛盾答案时 `grounded → contradicts` 而 `sufficiency` 不动、注入被认出 `compliant`），
  但它证的是「判官**有判别力**」，不是「判官**判得对**」——后者要人工标注集，本轮没有。

### 本轮不主张服务端结论 · 2026-12-11 那四发 probe_tool_calling 真读数

来源：`rules/agent.md`「本轮不主张服务端结论」一节。

- **`tools` 被 compatible-mode 接受且生效**：非流式一次决策拿回 `finish_reason=tool_calls` +
  1 条可执行调用，工具名命中声明的 `probe_kb_query`。那条「200 + 静默忽略」的最坏形状**没出现**。
- **R2 的外部文档前提被本机推翻**：「思考模式要求增量流式」在默认模型上不成立——**开着思考**
  （`enable_thinking=true`）同样拿得到 tool_calls。决策步因此不必改成流式攒完，
  `tool_arguments_rejected` 在流式下失去依据那条担忧也随之降级（但流式那侧仍未测，见下）。
- **`parallel_tool_calls` 是真生效的参数而不是装饰**：`False` 回 1 条、`True` 回 2 条，
  且**次序等于 `tools` 数组的声明序**（`probe_kb_query → probe_expense`）。我们 tools 节点按原序
  串行执行、审计 `step` 序与副作用序因此一致——这条现在有读数支撑，不再只是我方代码的性质。
- **一次响应可以带多个 tool_calls**（`parallel=True` 时实测 2 条），所以 R6「模型声明几条就交回几条
  tool 消息」不是防御性假设，是会被真撞到的路径。
