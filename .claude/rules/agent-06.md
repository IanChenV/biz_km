---
paths:
  - "tests/test_mcp_stdio.py"
---
# agent · 第 06 片（自动分片，内容逐字搬自 `agent.md`）

> 母文件 `agent.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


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
