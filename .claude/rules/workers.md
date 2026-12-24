---
paths:
  - "src/kb/workers/**"
  - "src/kb/processes/worker.py"
  - "src/kb/db/models/job.py"
  - "tests/test_workers*.py"
  - "tests/test_process_worker.py"
  - "tests/test_worker_*.py"
  - "tests/mysql_race_support.py"
  - "tests/test_job_chain_closed.py"
  - "tests/sql_trace_support.py"
---
# 队列、领取循环与常驻 worker


> **本文件已于 2026-12-22 做分片**：正文逐字搬进同目录 `workers-NN.md`，
> 分片理由与验证见 `docs/progress/context-optimization-2026-12-22.md`。**没有一句规矩被删除**，
> 只做「哪一片在什么路径命中时才进上下文」的切分。别处按小节名引用本模块时，按下表回到对应片。
> 重跑分片用 `.claude/tools/context_rules_split.py`，校验用 `.claude/tools/context_rules_check.py`。

## 分片索引

> 每行是「片名（字节，命中路径）→ 该片内的小节名」。小节名**逐字留在本文件**，
> 所以按小节名引用本模块的指针仍指得到这里；正文在箭头指到的那片，没有一句被删。
> 路径只列前 3 枚（那是该片最贴的几枚），全量以片内 `paths:` 为准。

- `workers-01.md`（6115 字节，命中 `tests/test_db_ops.py`, `src/kb/workers/queue.py`, `src/kb/db/models/job.py`，另 2 枚见片内）
  → 队列、领取循环与常驻 worker / 队列的幂等键作用域在租户内（`workers/queue.py` + `db/models/job.py`） / 领取循环的跨层规矩（`workers/`） / 要读「库里现在是什么」就必须 `populate_existing=True`。
- `workers-02.md`（5719 字节，命中 `src/kb/workers/heartbeat.py`, `tests/test_workers_claim.py`, `tests/test_worker_processes_mysql.py`）
  → 并发的 worker「空手一轮」是合法结果，库里此刻仍有 pending 也不例外 / 回收后的退避挂在「回收时刻」而非领取时刻 / 一条 job 的原子单位只在 `runner.run_once` 里提交，共两处：领取之后、每条 job 结算之后。 / 心跳是第一个例外，也是刻意开的那个口子
- `workers-03.md`（6180 字节，命中 `src/kb/workers/loop.py`, `src/kb/workers/settle.py`, `tests/test_worker_idle_lock_mysql.py`）
  → 常驻循环的出口只有一个返回值 / 空手一轮在决定睡不睡之前先交出事务 / 结算有四条通道，`rejected` 与 `failed` 不许互相顶替（`workers/settle.py`）
- `workers-04.md`（4220 字节，命中 `tests/test_workers_discard.py`）
  → `fail` 看 `attempts >= max_attempts`：未到就退回 pending（清持有者、写 `ne / 不看计数 / `discard_pending` 是第四枚，但它不是 worker 通道
- `workers-05.md`（6899 字节，命中 `src/kb/core/errors.py`, `src/kb/workers/errors.py`, `tests/test_workers_claim_mysql.py`，另 3 枚见片内）
  → 判据住在错误类上，不在 `http_status` 上
- `workers-06.md`（5388 字节，命中 `src/kb/workers/claim.py`, `src/kb/workers/handlers.py`, `src/kb/processes/worker.py`，另 5 枚见片内）
  → 只有进程边界才有的那三样 / 改档到进程内 / 入口墓碑判定：Lite 结构上杀不掉它，别把「串链没红」读成用例没牙（2026-12-15 步 AD） / Lite 档（`tests/test_documents_flow.py`，判据的建档处）证 `discard_pend / 真栈档（`tests/test_documents_flow_server.py`）证「running 行不被 HTTP / 两档的冻结时点 (b) 故意不同形
- `workers-07.md`（6176 字节，命中 `src/kb/core/errors.py`, `tests/test_workers_parse.py`, `src/kb/workers/hop_parse.py`）
  → PARSE 只写内容列，不推状态（`workers/hop_parse.py:build_parse_handler`） / 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/workers.md`「PARS
- `workers-08.md`（8200 字节，命中 `tests/test_workers_chunk.py`, `src/kb/workers/hop_chunk.py`, `tests/test_indexing_chunks.py`，另 3 枚见片内）
  → CHUNK 推一档、排下一跳，并把块写成不可见（`workers/hop_chunk.py:build_chunk_handler`）
- `workers-09.md`（4235 字节，命中 `tests/eval_seed.py`, `src/kb/workers/hop_embed.py`, `tests/test_mainline_lite.py`，另 4 枚见片内）
  → 不唯一或未命中即中止 / EMBED 结算后同事务排最后一跳（`workers/hop_embed.py:_queue_index`，2026-12-13 步 K）
- `workers-10.md`（4927 字节，命中 `src/kb/workers/checks.py`, `src/kb/db/models/enums.py`, `tests/test_workers_index.py`，另 3 枚见片内）
  → INDEX 只翻两列，派发排在激活之后（`workers/hop_index.py:build_index_handler`） / M15 首跑 68 条全绿存活 / M11 首跑是「假杀」 / 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/workers.md`「Lite
- `workers-11.md`（3988 字节，命中 `src/kb/workers/*.py`）
  → 一跳一份的拆法（2026-12-12 步 H 落地） / 两种事实第一次分得开 / `ACL_RECOMPUTE` 那一跳刻意不接 / 窄读 `(Document.id, Document.deleted_at)` + `.first()` / 这一道入口判定不取 `FOR UPDATE`，是决定不是遗漏

- 别处按名指过来、而不在任何片首行的块内引导句：「CHUNK 的 16 发变异逐发数（2026-12-12 本机，暖 `__pycache__`）」→ `workers-09.md`、「Lite 端到端那一发的读数（test_activating_a_version_is_what_makes_the_index_citable）」→ `workers-10.md`、「PARSE 的 11 发变异逐发红话（2026-12-12 本机，clean `__pycache__`）」→ `workers-07.md`、「两遍谓词的分工有量了」→ `workers-04.md`、「两遍谓词的分工有量了（2026-12-15 步 AD 的变异表）」→ `workers-04.md`、「结算有三条通道」（族内未寻得）。
