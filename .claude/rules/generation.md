---
paths:
  - "src/kb/services/generation/**"
  - "src/kb/services/retrieval/**"
  - "src/kb/services/qanswer/**"
  - "src/kb/api/chat.py"
  - "src/kb/api/stream.py"
  - "src/kb/domain/model_profile.py"
  - "tests/test_retrieval_*.py"
  - "tests/test_generation_*.py"
  - "tests/test_qanswer_*.py"
  - "src/kb/services/documents/**"
---
# 检索与生成半边的跨层规矩


> **本文件已于 2026-12-22 做分片**：正文逐字搬进同目录 `generation-NN.md`，
> 分片理由与验证见 `docs/progress/context-optimization-2026-12-22.md`。**没有一句规矩被删除**，
> 只做「哪一片在什么路径命中时才进上下文」的切分。别处按小节名引用本模块时，按下表回到对应片。
> 重跑分片用 `.claude/tools/context_rules_split.py`，校验用 `.claude/tools/context_rules_check.py`。

## 分片索引

> 每行是「片名（字节，命中路径）→ 该片内的小节名」。小节名**逐字留在本文件**，
> 所以按小节名引用本模块的指针仍指得到这里；正文在箭头指到的那片，没有一句被删。
> 路径只列前 3 枚（那是该片最贴的几枚），全量以片内 `paths:` 为准。

- `generation-01.md`（5557 字节，命中 `src/kb/llm/chat.py`, `src/kb/llm/rerank.py`, `src/kb/llm/streaming.py`，另 3 枚见片内）
  → 检索与生成半边的跨层规矩 / 生成半边的跨层规矩（P4 第二轮：`llm/{streaming,chat,rerank}.py` + `services/generation/`） / 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/generation.md`「P / 四段流式预算传输层结构上表达不了，只能我们自己判 / `stream_chat` 的 `finally` 只发停止旗标、不 join 泵线程 / ，绕过 openai
  自己的 `DEFAULT_TIMEOUT(600s / connect=5s)` 落到 / `call(model)` 必须把「开流 + 首拉」都包在重试保护区内 / 成功用的模型与尝试次数只能从 `on_report` 的最后一条 success 账里取 / `judge_deadline` 不收 `seen_content` / SDK 自己那层重试必须关成 0，且两处一起关
- `generation-02.md`（5257 字节，命中 `src/kb/llm/rerank.py`, `tests/test_qanswer_records.py`, `tests/test_api_chat_server.py`，另 2 枚见片内）
  → 两个 base 不是一回事，必须显式分键 / rerank 的裸 `ValueError`（空 query / 空 documents）不折进失败族 / `RerankHit` 的所有权在 `llm/rerank.py` / 它
  （`test_llm_call.py` 钉着）。缩的是 / 引用编号稠密 1..k 由装配循环保证，越界角标只发降级码、不静默 / `profile` 必须显式传到检索入口 / 失败分派表只有一处 / P4 认下的两条有损项，2026-12-13 步 P 各落了一半
- `generation-03.md`（6206 字节，命中 `src/kb/llm/chat.py`, `src/kb/api/chat.py`, `src/kb/llm/rerank.py`，另 6 枚见片内）
  → `on_delta` 的四条不变式在 2026-12-13 步 P 变成有牙的 / 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/generation.md`「2 / 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/generation.md`「S / 仍未实测 / 会话序号在真 InnoDB 上的读数（P6 第四轮 步 V：`tests/test_qanswer_records_mysql.py`） / 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/generation.md`「步
- `generation-04.md`（6085 字节，命中 `src/kb/api/chat.py`, `tests/test_api_chat.py`, `src/kb/services/qanswer/records.py`，另 1 枚见片内）
  → 序列化不等于回读拿到新值 / 那笔账挂在隔离级别上而不是锁上 / 会话历史回灌与两枚历史降级码（P8 第一轮，2026-12-18） / 接线那一格只有 HTTP 档能证 / 两枚降级码不合并 / 剥旧答案的角标必须排在截尾之前 / `reserve` 为什么算在 `history_room` 里 / 等式预算杀不掉变异，只有顺序能 / `recent_turns` 的 R2 变异今天是等价的，别把「绿」读成「有锚」
- `generation-05.md`（4303 字节，命中 `src/kb/api/stream.py`, `src/kb/core/errors.py`, `tests/test_api_chat.py`，另 2 枚见片内）
  → `before_ordinal` 的 off-by-one 只有一发用例看得见，而那发守的是别的形状 / 孤儿那一支的第 5 点必须用「连续两个答案」造现场 / 这一族的真上游量具只证「差额」不证「额度」 / 脏 `role` 那一发 409 是全仓第一个「只能落进 `error` 帧」的 409 / 同一发脏值在这条通路上没有 `detail` 的读者
- `generation-06.md`（手写片，2026-12-23，命中 `src/kb/services/retrieval/trace.py`, `src/kb/services/retrieval/pipeline.py`, `src/kb/services/generation/outcome.py`，另 4 枚见片内）
  → 四档名次快照随答案交出（2026-12-23 P8 第三轮 格 27：`retrieval/trace.py` + 三处 `RetrievalResult` 构造点）

- 别处按名指过来、而不在任何片首行的块内引导句：「2026-12-11 token-plan 真读数（`enable_thinking` 与 `stream_options`）」→ `generation-03.md`、「P4 第二轮的交接口沿革」→ `generation-01.md`、「P5 接线时的实测补充（`_last_success_model` 等价变异）」→ `generation-01.md`、「SSE keepalive 的两通实测（2026-12-13）」→ `generation-03.md`、「「我们 → 客户端」→ `generation-03.md`、「步 V 的逐格读数与被否证的注释」→ `generation-03.md`、「生成半边的跨层规矩（P4 第二轮）」（族内未寻得）。
