---
paths:
  - "src/kb/llm/chat.py"
  - "src/kb/llm/rerank.py"
  - "src/kb/llm/streaming.py"
  - "src/kb/llm/embeddings.py"
  - "tests/test_llm_streaming.py"
  - "src/kb/workers/heartbeat.py"
---
# generation · 第 01 片（自动分片，内容逐字搬自 `generation.md`）

> 母文件 `generation.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


# 检索与生成半边的跨层规矩

> 跨模块硬规矩与「改什么先读哪份」的索引表在全局 `CLAUDE.md`，本文件只放该模块的口径与实测出处。原始全文快照：`docs/archive/CLAUDE.md.2026-12-12.md`。
### 生成半边的跨层规矩（P4 第二轮：`llm/{streaming,chat,rerank}.py` + `services/generation/`）
- 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/generation.md`「P4 第二轮的交接口沿革」一节（2026-12-20 外迁）。
- **四段流式预算传输层结构上表达不了，只能我们自己判**（`llm/streaming.py` 的全部立意）：
  `request_timeout` 传 float 会展开成 httpx2 四段同值，而 `read` 是**字节间**超时
  （收到任何字节就重置，含 SSE keepalive），`httpx2.Timeout` **没有总墙钟字段**；
  `stream_chunk_timeout`（默认 120s）**仅异步**，
  同步 `.stream()` 不受它保护。⇒ 首字 / 块间隔 / 整段三个语义超时由 `judge_deadline`（纯函数 +
  注入时钟）判，泵（daemon 线程 + 有界队列）只负责让一次阻塞的 `next()` 不再决定本层何时返回。
  要认的成本是**每条在途答案多一条线程**（形状同 `workers/heartbeat.py`）。
- **`stream_chat` 的 `finally` 只发停止旗标、不 join 泵线程**，而 `close()` 发生在泵里——所以
  **关流计数在替身级是竞态**：生成层与主链层的用例只断「开流几次」（`len(chat.calls)`），
  「每条开出的流恰好关一次」住在 `tests/test_llm_streaming.py`，那里泵是直接被测的。
  把这条搬上层的做法是给 `abandon()` 加 join，那会把一次关流阻塞算进用户时延。
- **`ChatOpenAI(request_timeout=None)` 是默认值，且 langchain 显式传 `timeout=None`**，绕过 openai
  自己的 `DEFAULT_TIMEOUT(600s / connect=5s)` 落到**完全无超时**。同理 `stream_usage` 在自定义
  base_url 下**不会自动开**（不给就没有 `tokens_output`，那一列只会恒为 `None`），
  `enable_thinking` **不是** ChatOpenAI 参数（要走 `extra_body`，实测平铺进顶层 JSON body），
  `max_tokens` 在线上 body 改名成 `max_completion_tokens`。这一组断言分**三层**：传进构造函数的
  参数、真构造出的 `ChatOpenAI` 实例上留下的值、最后一跳 body 里的键名——只断 kwargs 会放过
  「langchain 改名或吞字段」（`enable_thinking` 写进 `model_kwargs` 就是这一类：静默不进 body），
  只断实例又看不出我们到底传了什么。
- **`call(model)` 必须把「开流 + 首拉」都包在重试保护区内**才返回：`BaseChatModel.stream` 是
  生成器函数，实测调用它**不发任何请求**（`create` 在第一次 `next()` 里才跑），所以状态码错误是
  在**首拉**时抛的、不是在 `.stream()` 那一行（按 openai SDK 的旧印象推断会得到相反的结论，
  别照它改）。首拉留在保护区外，一次 429 与首字超时就会一起逃出 `run_call`，
  `stream_started` 的语义同时变假。交接后重试**整表关掉**（`is_retryable(stream_started=True)` 直接 `False`，不是按 kind 的
  黑名单——原先那张黑名单实测漏了 `CONNECT_TIMEOUT`，而交接后的读超时从 `next()` 里抛出来时分类
  恰恰就是它，放它过表的表现是「用户看到半截答案后来又收到一整段」）。
- **成功用的模型与尝试次数只能从 `on_report` 的最后一条 success 账里取**（`run_call` 不回传）。
  按链首猜 ⇒ `QaMessage.model` 与 `requested_model` 恒等，「降级到了 B」在库里说成 A 且零报错。
  - 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/generation.md`「P5 接线时的实测补充（`_last_success_model` 等价变异）」一节（2026-12-20 外迁）。
- **`judge_deadline` 不收 `seen_content`**：「有没有吐过字」已由 `first_chunk_at is None` 表达，
  再传一个布尔就是两个真值来源，迟早互相矛盾。整段预算超限按有无首字折进 `FIRST_TOKEN_TIMEOUT` /
  `STREAM_STALLED`，**不新增 kind**——新增要连带改 `is_retryable` 的分区表与 `classify._BREAKER_GROUPS`，
  那两处判错的代价分别是「该重试的不重试」与「熔断永远空桶」。
- **SDK 自己那层重试必须关成 0，且两处一起关**（`llm/rerank.py`）。实测 dashscope 2.x 的 retry 环在
  `SyncTransport.request` 里，把 `self._client.send()` 包在 `for attempt in range(max_retries + 1)` 内，
  **注入 `http_client` 也绕不开它**，且 500 属可重试状态码——不关就是 `run_call(3) × SDK(3) = 9` 发
  捶上游，而熔断只看得见最后一跳。客户端级与 per-call 级谁覆盖谁在 SDK 里没有公开契约，实测两者
  **各自独立生效**：2026-12-09 的变异复验显示只删任一处**仍不发第二发**，
  `test_the_sdk_does_not_retry_underneath_us` 只在两处同时被删时才红。
  所以「删掉一处照样绿」是守卫而不是冗余，别顺手清理掉。
  `llm/embeddings.py` 的 `max_retries=0` 是同一条 doctrine。
