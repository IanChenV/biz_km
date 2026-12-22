---
paths:
  - "src/kb/core/config.py"
  - "src/kb/llm/tool_attempt.py"
  - "tests/test_agent_flow_server.py"
---
# model-access · 第 05 片（自动分片，内容逐字搬自 `model-access.md`）

> 母文件 `model-access.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **格 6 对照名**：`qwen-plus` / `qwen3.7-max` 都是 200 ⇒ 403 是**单个名的免费额度 + 「仅免费额度」
  模式**，不是 key 失效也不是路由坏——这一格把「403 不是名单证据」那条口径变成带样本的读数。
  这些逐发读数与沿革在 `docs/progress/rules-readings/model-access.md`「步 N 格 6 对照名的逐发读数」一节（2026-12-20 外迁）。

**据它做的改动（2026-12-13）**：`core/config.py` 的 `llm_model` 默认值由 `qwen3.7-plus` 换成
**`qwen3.8-flash`**（退 0 + VERDICT「可以切」满足用户裁决的两个条件），并已重跑 `make env-example`。
**主张**：默认档位在今天的生产凭据上跑得通、首字在预算内。**不主张**：答案质量（探针只证「上游答了
那个问题」）、容量（单点观测）、思考内容对用户可见（格 3：拿不到）。

**上面那句里只剩一条还在「不主张」之列，另有一条已被读数替掉**（2026-12-19 P8 第一轮格 6-B）：
`qwen3.8-flash` 的 tools 支持度在 2026-12-13 那天确实完全未测（那一跳此前只在 `qwen3.7-plus`
上验过，见上面 `decision-model` 那段），而它现在**跑通过完整工具决策环**——`tests/test_agent_flow_server.py`
六发里 agent 档落下真工具账（一发 `kb_search` 1 行且 `ok=true`、另一发 3 行全部 `ok=false`、
局外人那发三发 `kb_search` 全部空召回），且模型自报的工具名全落在生产注册表内
（`test_the_tool_names_and_arguments_a_real_model_chose_are_legal`）。
这一格仍然**不能**被读成什么：不能读成「每一发都会发工具」——那一档对工具账不做断言，只报读数
（该模块 docstring 那句「不主张的东西，逐条是范围而不是遗漏」管的就是它）；也不能读成答案对不对，
它证的是「这一跳在真网关上有形状合法的往返」。**尤其不要把它读成工具级超时已验**：真网关上
从未挂起过一次工具调用，`llm/tool_attempt.py` 那一档仍零覆盖（在册见 `CLAUDE.md`「仍在后面」
第一条与 `rules/agent.md`）。「只在 `qwen3.7-plus` 上验过」那句仍成立，只是不再是唯一样本。

判读时容易写错、且已经钉进代码形状的九条口径（后四条 2026-12-13 由一次 review 补上，每条都对应一个
「报告看起来合理但结论是错的」实例）：
- **403 不是「名字不可用」**。`classify._kind_from_status` 把 404 落 `BAD_REQUEST`（算名单证据）、
  把 **403 落 `AUTH`**（不算），而 `_REJECTING_KINDS` 只收 `BAD_REQUEST` / `CONTEXT_TOO_LONG` ⇒
  2026-12-11 那把 key 上 `qwen3.7-plus` 的 403 `AllocationQuota` 形状会落 INCONCLUSIVE。
  别据此去「充值列表里找一个并不存在的模型名」，403 说的是这一个模型的免费额度。
  **这条口径 2026-12-13 被真样本兑现了一次**：`qwen3.7-plus` 在步 N 的两通里都是
  `[inconclusive] kind=auth status=403` 而**不是** `REJECTED`，同 key 的 `qwen-plus` 是 200——
  也就是分类表把「名字不在名单」与「这个账号当前用不了这个名字」分开判，这件事第一次有对照读数。
- **我方预算判死绝不落进 REJECTED**。`FirstTokenTimeout` / `StreamStalled` 说的是我们的超时，
  不是上游对请求形状说了不行；这条做成了 `Measurement.__post_init__` 的**构造期不变式**
  （`from_deadline=True` 且判 `REJECTED` 即抛）而不只是文案，加一列时它会先炸而不是先骗人。
- **宽预算测量 ≠ 生产预算判定**。矩阵跑的是 `MEASURE_POLICY = 10/120/60/300`，生产是
  `timeout_policy_from_settings` 的 5/15/10/45；不带 `--production-budget` 时「生产会不会判死」
  那一句是**从比出来的数推导的**，报告会写明「推导」二字，别把它读成直接读数。分界靠
  `Measurement.budget` 这一列（`Budget.MEASURE` / `Budget.PRODUCTION`），**不靠 label 里有没有
  「生产」两个字**——措辞会被改写，字段不会。真要动预算，
  抬 `first_token` 必须连带抬 `llm_total_budget_seconds=45`（`config.py` 有跨字段构造期闸），
  一次问答的墙钟上界整体重定，不能只动一个数。
- **两通道的答案不能互相顶替**。`chat.py` 口径 7 说 `reasoning_content` 在 langchain 的 delta
  转换里就被丢掉，所以「SDK 侧没看到思考」**证明不了**「上游没发思考」——后者只有 `--with-raw`
  那发裸 HTTP 能答（`RawRun.reasoning_frames`）。同理 keepalive 的直接读数只在
  `RawRun.comment_lines`（langchain 不给注释行），而间隔判据 `_widest_gap` 两通道共用一条且
  对**全部到达的行**求（含 SSE 的空白分帧行）——把空白行剔掉会把上游的保活节奏量成卡顿，
  2026-12-13 正是这条把一个用例炸红的。
- **不换环境**。探针刻意复用 `Settings.dashscope_base_url` 且**没有 `--base-url` 旗标**：目标名要量的
  是「当前生产那一台能不能跑」，不是「哪一台能跑」。外部 demo 常指向
  `cn-beijing.maas.qianwenaiapi.com`（token-plan 专属环境），而上面已证 key 与 base_url 必须成对来自
  同一环境**且那台不提供 Embedding 与 Rerank** ⇒ 换环境是双凭据拆分，属 `Settings` 的独立一轮。
