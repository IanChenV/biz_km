---
paths:
  - "src/kb/llm/call.py"
  - "src/kb/llm/wiring.py"
  - "src/kb/api/search.py"
  - "src/kb/api/wiring.py"
  - "src/kb/llm/classify.py"
  - "tests/test_api_search_server.py"
  - "src/kb/tools/probe_first_token.py"
  - "tests/test_tools_probe_first_token.py"
  - "src/kb/tools/probe_first_token_read.py"
---
# model-access · 第 06 片（自动分片，内容逐字搬自 `model-access.md`）

> 母文件 `model-access.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **失败那三列都沿 `__cause__` 取，且三列不合并**。`run_call` 在链耗尽时
  `raise ModelCallError(...) from exc`（`llm/call.py`），所以 pre-handoff 的流信号到探针手上时
  **外壳是 `ModelCallError`**；只在最外层判 `isinstance` 的话旗标恒 False、`status` 与错误码读不到，
  而「首字超时」恰恰是本探针要量那一问。三列各说一件事：`type_name` 是我们抛出的那一个、
  `signal_name` 是它包着的流信号、`from_deadline` 才是「我们的钟到点没有」。而
  **`StreamEmptyError` 不在 `_DEADLINE_SIGNALS` 里**——它是流信号但不是我们的超时（上游一个字没发就
  关流），算进判死会让人去抬预算，而预算对一个空流什么都改不了。交接后那一族走 `chat.py` 的
  裸重抛（没被包），两种形状必须得同一个旗标。
- **`status` 有两个来源**：openai 系挂在 `.status_code`，`httpx.HTTPStatusError` 只挂在
  `.response.status_code`（`llm/classify.py` 两类都认）。只读前者会让第二种状态码在报告里变成
  `status=None`，判别链在那一发上整个没读数。
- **裸通道只报线上真回来的状态，且「没读到帧」不当读数**。`httpx.Client` 默认不跟重定向，把 3xx 硬写成
  200 会让一次 base_url 配错读成「这个模型不回话」；中途断流时 `except httpx.HTTPError` 那一支仍先解析
  **已到达的行**再标 `failure`，丢掉它们等于把「证据被丢弃」读成「证据为零」，而那两句话相反。
  keepalive 的结论只从 `RawRun.frames_are_evidence`（2xx 且未断）那些行下，其余报告写「帧数不构成证据」。
  `error_code` 两通道都有渲染点（`_failure_note` 与 `keepalive_statement`）——采集了不打印是死字段。
- **`main` 的退 2 有三种，不是两种**：旗标敲错、`Settings` 构造期无效（`config.py` 那道跨字段闸，
  拿 `LLM_FIRST_TOKEN_TIMEOUT_SECONDS=60` 撞默认 `total_budget=45` 就能当场复现）、没凭据。
  裸 traceback 既不给人退 2 也不说该动哪个变量——跨字段矛盾在构造期就该拦（硬规矩 23）。

另有一条与 `probe_embeddings` 同源的教训在这里同样成立：**对照模型跑通不能替目标模型背书**。
`switch_statement` 只认目标名前缀下 `thinking=off` 那一格、只取 `Budget.MEASURE` 的行，写法上就
拒绝了越权背书。它也不许拿紧预算那一发顶位——那一行说的是「预算太紧」不是「off 档跑不跑得通」；
而那一格没跑通时报「**未测出**」不是「不要切」：「没量到」与「量到不行」是两个答案（硬规矩 10
那句「码之间不许互相顶替」在这里的落点）。
### 读侧两个消费点已落地（P6 第三轮 步 O，2026-12-13 真栈读数）

`llm/wiring.py` 里那几个「造值对象」的函数此前只在写路径与评测路径被调过，步 O 起多了两个生产
消费点，且都是**错了不报错**的那一族，所以把读数记在这里：
- **重排的 base_url 只许走 `rerank_base_url_from_settings`**（原生 `/api/v1`），不是
  `settings.dashscope_base_url`（OpenAI 兼容端点）。消费点 `api/wiring.py:make_reranker`。
  拿错 base **不抛异常**：请求照发、回 404、折成一次 `rerank_failed` 降级，答案照出只是排序变差
  （口径住在 `llm/wiring.py`，这里只记它第一次被真消费）。
  判据因此不是「`/v1/search` 返回 200」而是**每条命中的 `source == "reranked"` 且 `degraded == []`**。
- **读侧单次尝试**（`read_retry_policy_from_settings`）的两个消费点：`api/search.py` 传给
  `retrieve_by_text(retry=...)`（查询 embedding 那一跳）与 `make_reranker`。取舍与「为什么不做成
  环境变量」见 `.claude/rules/indexing.md` 的读侧一节，本文件不重抄。

**2026-12-13 的一次性隔离栈**（`tests/test_api_search_server.py`；真 MySQL 8.4 + 真 RustFS 1.0.7 + 真
Milvus v2.6.8 standalone + 真百炼 embedding 与 qwen3-rerank；凭据只在临时 env 文件里、输出按口令脱敏）
跑通并取了数。留在本处的三条现行结论：那九发端到端区间是**读路径的墙钟基线**，不替代 `ask.py` 那句
「最坏 ~180s」（那是上游全坏、重试预算耗尽的上界，本轮没量过那种形状）；档位真落在条数上，`top_k`
**顶不穿** `model_profile.rerank_top_n`（只做端点侧截断，理由见 `api/search.py` 模块 docstring 第一条）；
「506ms 的大头是每请求新建 Lite 客户端」那句从此**只适用于 Lite**，真服务端的首访量级是几十毫秒。
- 这些逐发读数与沿革在 `docs/progress/rules-readings/model-access.md`「步 O 的一次性隔离栈读数」一节（2026-12-20 外迁）。
### 问答首字的量具：`probe_first_token`（2026-12-14 步 X 落，三态退码各一发真读数）

`src/kb/tools/probe_first_token.py`（起 uvicorn、打 `curl -N`、灌种子、排空 worker——触网层 + CLI）
与 `src/kb/tools/probe_first_token_read.py`（常量、数据类、判定、报告渲染——**纯函数，不 import 通路层**）
+ 离线用例（`tests/test_tools_probe_first_token.py`：落分时 78 条，2026-12-22 加档位与跳数那两维后现量 111 条）。拆两份的方向与上面的
`probe_chat_model` / `probe_chat_read` 一致：依赖单向、入口再导出全部公开名、判定层可以离线钉。
**触网那四段（`spawn_server` / `run_streamed` / `upload_seed` / `run_worker_drain`）没有离线覆盖**，
这是范围不是遗漏——它不进 `make test`（硬规矩 24 那条「skip 是静默的」在这里的反面：一个会联网的
工具混进默认门禁，红话就分不清是我们的逻辑坏了还是上游坏了）。

它量两个时刻，而**这两个时刻不是一回事**：
