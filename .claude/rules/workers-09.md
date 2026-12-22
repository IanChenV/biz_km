---
paths:
  - "tests/eval_seed.py"
  - "src/kb/workers/hop_embed.py"
  - "tests/test_mainline_lite.py"
  - "tests/test_workers_handlers.py"
  - "tests/test_ingest_hop_race_mysql.py"
  - "src/kb/services/ingest/activation.py"
  - "src/kb/services/indexing/vectorize.py"
---
# workers · 第 09 片（自动分片，内容逐字搬自 `workers.md`）

> 母文件 `workers.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/workers.md`「CHUNK 的 16 发变异逐发数（2026-12-12 本机，暖 `__pycache__`）」一节（2026-12-20 外迁）。

脚本的替换式**不唯一或未命中即中止**，不静默跳过（一次跨行断词没命中就是靠这条发现的）。

**那三件 CHUNK 的真库事 2026-12-14 步 U 已量**（`tests/test_ingest_hop_race_mysql.py`），逐条读数与
归因在 `rules/indexing.md` 的「逐跳谓词竞态的真库读数」，本处只留对本跳最要紧的三句：状态谓词挡的是
**倒退**而不是**等待**（写者照样在别人未提交的 X 锁上等满锁超时，「这一跳没取锁所以不会被并发卡」是
错话）；交错撞法**最先撞到的不是唯一索引而是 1205**，只有读视图先在 A 提交前建立才轮到 1062；
块翻转与下游 EMBED 排出在**同一个提交**里（提交前另一条连接两件都看不见）——那句「窗口有多长」在
本档只能证到形状，真 EMBED 结算那一半属 `*_server.py`。**仍未收口**的是下面那条 `rejected`。
`rejected` 这一档现在是三个 handler 能产出的（PARSE / CHUNK / INDEX，2026-12-13 起）。
**「一次都没在真库上落过」这句到 2026-12-13 步 L 就不再成立，收窄成只剩一支**：
PARSE 与 CHUNK 两支的 `rejected` 各在真 MySQL 8.4 + 真 RustFS 上落过（步 L 的 L1/L2，
`CLAUDE.md` 现状段那句「已作废」记的就是这件事）；**仍未落的是 INDEX 那一支**
（`active_version_conflict`，要造「同文档已有另一现役版」的形状，四道闸的入口条件在替身级证过）。
逐条见
`docs/progress/p6-round2.md` 的「CHUNK 的替身级边界」与 `docs/progress/p6-round2-readings.md` 的「步 I 的读数」。
### EMBED 结算后同事务排最后一跳（`workers/hop_embed.py:_queue_index`，2026-12-13 步 K）

EMBED 此前只是 `vectorize_version` 的一层壳（结算 + 快照对账留痕），步 K 起它多了一件「排下游」。
形状照 `hop_chunk._queue_embed`，三条是这一族独有的：

1. **排点与两个观察者无关。** `on_drift` / `on_report` 都没接也必须排得出。把排点挂进观察者分支是
   这一族最省字也错得最静的写法——注册点不注入 sink 的部署会让整条链安静停在 EMBED 之后，
   MySQL 里那一版永远 `indexing`、永远召不回，而 `make test` 全绿（用例都带着 sink）。
   由 `tests/test_workers_handlers.py::test_a_settled_run_queues_the_activation_hop` 钉（它不接任何观察者）。
2. **payload 是空的。** `EXPECTED_CHUNKS_KEY` 那份快照只给 EMBED 自己对账用，激活那一跳的账由
   `services/ingest/activation.py` 现读库，不看块数。带一个没人读的字段会一直假装它是判定的一部分
   （`handlers.py` 口径 4）。钉在 `test_the_queued_activation_job_carries_no_snapshot`。
3. **排点不塞进 `services/indexing/vectorize.py:_settle`。** 这是用户裁决，理由是消费者清点：
   `vectorize_version` 今天有三个调用方（`hop_embed.py`、`tests/test_mainline_lite.py`、
   `tests/eval_seed.py`），排点进 `_settle` 会让评测种子一次灌进几百条 pending INDEX，并把作业链的
   口径塞进一个全绿的索引写入层——`services/indexing/**` 至今零 `workers/*` import，不该在这一步破例。
   次序仍然照 CHUNK 第 7 条：排在 `vectorize_version` 返回**之后**、`_report_drift` **之前**，
   否决支抛出时一条 job 都不许排（`test_a_refused_vector_write_queues_no_index_job`）。
   键的轮次段取 `job.attempts`（领取后的 EMBED 计数），与 CHUNK 那条一字不差的理由。
