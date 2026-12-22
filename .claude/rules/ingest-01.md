---
paths:
  - "src/kb/workers/runner.py"
  - "src/kb/workers/hop_chunk.py"
  - "tests/test_ingest_states.py"
  - "tests/test_api_jobs_mysql.py"
  - "src/kb/services/ingest/keys.py"
  - "src/kb/services/ingest/states.py"
  - "src/kb/services/acl/recompute.py"
---
# ingest · 第 01 片（自动分片，内容逐字搬自 `ingest.md`）

> 母文件 `ingest.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


# 导入链的状态机、幂等键与受理层

> 跨模块硬规矩与「改什么先读哪份」的索引表在全局 `CLAUDE.md`，本文件只放该模块的口径与实测出处。原始全文快照：`docs/archive/CLAUDE.md.2026-12-12.md`。

本包五个**职责**模块（`states` / `keys` / `intake` / `activation` / `progress`；包里另有
`errors.py` 一处错误声明，它不算职责模块，所以 `ls` 会数出六个文件而下面说五个）的完整推理各在模块 docstring 里，这里只记
「改别的模块时会踩到」的那一面。`(tenant_id, dedupe_key)` 的作用域、`enqueue` 的回读判定与 128 列宽都在
`rules/workers.md`，本文件只补「谁拼这个键、拼成什么形状」。
### 迁移表按写者点名，改表必红一次（`services/ingest/states.py`）
- 六个写者里 `INTAKE` 与 `SETTLE` **不是 job**，恰是最容易被漏的两个：前者在 HTTP 请求内同步落行，
  后者的失败状态必须写在 `workers/runner.py` 的结算侧——handler 里写的会跟着那次 `rollback()` 一起丢。
  加一跳要同时改 `StatusWriter`、`TRANSITIONS` 和 `tests/test_ingest_states.py` 里那份字面边集。
- `require_entry` 挡**数据**的形状（409 `StateConflictError`），`authorize` 挡**代码**的形状
  （`ValueError` → 500）。两者不许合成一条：「等租约过期」与「改 handler」是两个不同的修复动作，
  合并后后台「卡住的文档」列表里两种形状会混成一条。
- **每一跳的入口集含它自己的出口值（自环）是表的内容，不是注释**：租约超时后 worker 重领同一条 job，
  而上一跳很可能已经把状态推到出口，入口只认前驱档会让重放永久 409 直到烧尽 `max_attempts`。
  自环不等于跳过这一跳——这一跳的内容本来就必须幂等。
- **自环只覆盖「同跳重放」，不覆盖「把已放行的档位推回去」（2026-12-14 补的用例）**
  ：`CHUNK` 的入口集是 `{parsing, indexing, failed}`，而 `exit_states(EMBED) == {ready}` 与它**不相交**，
  所以 EMBED 结算完之后重放 CHUNK 是 409 `StateConflictError` 而不是静默重切。钉它的是
  `tests/test_ingest_states.py::test_a_settled_version_cannot_be_carry_back_into_chunking`
  （48 条里新增那一格，字面边集没动——**这是判定不是遗漏**：真要允许就地重切得先给 `SETTLE` 一条
  退回 `INDEXING` 的边，而那等于让「已对外可见的版本」在重放中途变回不可见，撞规矩 13 那一族）。
  - 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/ingest.md`「CHUNK 结算同提交的步 U 配套读数」一节（2026-12-20 外迁）。
- **已认的有损项（P6 第二轮的范围，不是遗漏）**：枚举没有 `CHUNKING` 档，`CHUNK` 与 `EMBED` 共用
  `INDEXING` 出口，后台读到 `INDEXING` 分不清「块写完了等向量」与「向量算到一半」。分辨要加列，
  本轮迁移预算已用尽；写 CHUNK/EMBED 两侧的账目时都要带上这一条限定，别当成可推的中间态。
  **两侧现在都落了**（2026-12-12 步 H，`workers/hop_chunk.py`），于是这句话从预告变成事实：
  CHUNK 推完档之后的 `INDEXING` 行，与一次被中断的 EMBED 留下的 `INDEXING` 行，在状态列上**不可分辨**；
  能分辨的是内容列（`chunk_count > 0` 且 `chunk.embedding_model` 等于注入名 vs `indexed_at` 为空）。
  别把 `INDEXING` 读成「可以推下一跳了」——它在这一档上有两个含义完全相反的读法。
- 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/ingest.md`「步 H 落地时迁移表一字未动（2026-12-12）」一节（2026-12-20 外迁）。
- `INDEX` 是唯一能写 `STALE → READY` 的写者（回滚到旧版本只有这条边能走）；刻意没有 `(STALE, STALE)`，
  留这条边等于让「降错了对象」在表里合法。`SETTLE` 写不到 `READY`/`STALE`：内容已算好的版本失败在
  激活那一跳，写成 FAILED 会把好版本显示成坏的。
- **本模块不兜脏枚举值**。`current` 是调用方从库里读来的，规矩 11 那条「枚举列脏值」的后果在这里同样
  落在调用侧——读侧要么窄读 + `cast(..., String())` 自己判，要么把整实体读的下场交出去。
  **而那个下场是分方言的（2026-12-14 步 W 真库读数）**：SQLite 在行加载期抛裸 `LookupError` ⇒ 用户侧
  500，真 MySQL 由 `mysql.ENUM` 把成员外的值**静默折成空串** ⇒ 零报错且它不等于任何一档。所以「接受炸
  成 500」这句只对替身成立，生产上接受的是**沉默**——那更坏：本模块的入口集会把它当成一个不认识的
  档位走「表外迁移」那一支，或者根本什么都分支不到。把脏数据折进本模块会让它与「表外迁移」共用一个
  形状，而前者要修数据、后者要修代码。逐条读数与机制在 `tests/test_api_jobs_mysql.py`、
  `rules/http-entry.md` 的步 W 一节，canonical 是 CLAUDE.md 规矩 11。
### 四跳的键只在一处拼（`services/ingest/keys.py`）
- 形状是 `{kind}:{version_id}:a{attempt}`。`ACL_RECOMPUTE` 的键由 `services/acl/recompute.py` 按批拼
  （含 batch 段），`REINDEX_ALL` 压根没有 version 坐标——两者都不该走到这个函数，所以 `HOP_KINDS`
  是白名单而不是「随便传个 `JobKind`」。
- `attempt` **只能取自 job 行**（`IngestJob.attempts`）：handler 自报的值在租约易主后就是错的，而错的
  attempt 会造出两个键指向同一轮，幂等就此失效。受理侧没有既有行，故恒为 `FIRST_ATTEMPT`。
  - 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/ingest.md`「attempt 第一次有生产调用方与变异复验（2026-12-12）」一节（2026-12-20 外迁）。
