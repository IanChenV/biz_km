---
paths:
  - "src/kb/services/ingest/**"
  - "tests/test_ingest_*.py"
  - "tests/documents_api_support.py"
---

# 导入链的状态机、幂等键与受理层

> 跨模块硬规矩与「改什么先读哪份」的索引表在全局 `CLAUDE.md`，本文件只放该模块的口径与实测出处。原始全文快照：`docs/archive/CLAUDE.md.2026-12-12.md`。

本包三个模块（`states` / `keys` / `intake`）的完整推理各在模块 docstring 里，这里只记「改别的
模块时会踩到」的那一面。`(tenant_id, dedupe_key)` 的作用域、`enqueue` 的回读判定与 128 列宽都在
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
- **已认的有损项（P6 第二轮的范围，不是遗漏）**：枚举没有 `CHUNKING` 档，`CHUNK` 与 `EMBED` 共用
  `INDEXING` 出口，后台读到 `INDEXING` 分不清「块写完了等向量」与「向量算到一半」。分辨要加列，
  本轮迁移预算已用尽；写 CHUNK/EMBED 两侧的账目时都要带上这一条限定，别当成可推的中间态。
  **两侧现在都落了**（2026-12-12 步 H，`workers/hop_chunk.py`），于是这句话从预告变成事实：
  CHUNK 推完档之后的 `INDEXING` 行，与一次被中断的 EMBED 留下的 `INDEXING` 行，在状态列上**不可分辨**；
  能分辨的是内容列（`chunk_count > 0` 且 `chunk.embedding_model` 等于注入名 vs `indexed_at` 为空）。
  别把 `INDEXING` 读成「可以推下一跳了」——它在这一档上有两个含义完全相反的读法。
- **步 H 落地时迁移表一字未动**（2026-12-12，`TRANSITIONS[CHUNK]` 三边：
  `(parsing,indexing) / (indexing,indexing) / (failed,indexing)`，入口集实测 = 那三档，出处
  `tests/test_workers_chunk.py` 的参数化那族）。所以「加一跳要同时改三处」那条流程今天没被走到；
  真正第一次被生产调用方走到的键构造是 `hop_dedupe_key(EMBED, version_id, job.attempts)`（见下节）。
- `INDEX` 是唯一能写 `STALE → READY` 的写者（回滚到旧版本只有这条边能走）；刻意没有 `(STALE, STALE)`，
  留这条边等于让「降错了对象」在表里合法。`SETTLE` 写不到 `READY`/`STALE`：内容已算好的版本失败在
  激活那一跳，写成 FAILED 会把好版本显示成坏的。
- **本模块不兜脏枚举值**。`current` 是调用方从库里读来的，规矩 11 的行加载期 `LookupError` 在这里同样
  成立——读侧要么窄读 + `cast(..., String())` 自己判，要么接受炸成 500。把脏数据折进本模块会让它与
  「表外迁移」共用一个形状，而前者要修数据、后者要修代码。

### 四跳的键只在一处拼（`services/ingest/keys.py`）

- 形状是 `{kind}:{version_id}:a{attempt}`。`ACL_RECOMPUTE` 的键由 `services/acl/recompute.py` 按批拼
  （含 batch 段），`REINDEX_ALL` 压根没有 version 坐标——两者都不该走到这个函数，所以 `HOP_KINDS`
  是白名单而不是「随便传个 `JobKind`」。
- `attempt` **只能取自 job 行**（`IngestJob.attempts`）：handler 自报的值在租约易主后就是错的，而错的
  attempt 会造出两个键指向同一轮，幂等就此失效。受理侧没有既有行，故恒为 `FIRST_ATTEMPT`。
  **这条在 2026-12-12 第一次有生产调用方**：`workers/hop_chunk.py:_queue_embed` 传的是
  `job.attempts`（领取之后的计数），排的是下一跳 EMBED 的键。变异复验把 `job.attempts` 写成 `1`
  一次红两条用例（`tests/test_workers_chunk.py` 的重放那一族）——所以这不是纸面口径了，它有形状可红。
- `a{attempt}` 段的存在理由是「终态行只改状态不删行、唯一索引永久有效」：不带轮次的键会让「永久失败后
  运维重排」被幂等吃掉，表现是「点了重导但什么都没发生」，**且零报错**。
- 这里不再验字符集与列宽——`enqueue` 那一层已挡空白与超长，同一个形状判据在两处各写一份迟早漂成两套。

### 受理的补偿方向不对称（`services/ingest/intake.py`）

- 写入次序是硬的：`document` 先 flush 拿到 id → `store_raw` → `document_version` → `enqueue(PARSE)`。
  孤儿对象只有成本（去重键算的是 `document.file_sha256`，「有对象没行」压根不参与匹配），
  「有行没对象」不可恢复，所以对象必须写在版本行之前。
- **行侧补偿不归本层**：`store_raw` 之后任何一步失败，`document` 行还挂在调用方未提交的事务里，由
  `core/db_sync.get_session` 的 rollback 一并抹掉。因此**吞掉异常继续提交的调用点必须先自己摘掉那一行**
  ——今天没有这种调用点，加的时候这里要一起改。
- 闸门次序按「最便宜的排最前且在落任何东西之前」：标量形状 → 字节上限 → 空正文 → 文件名宽度 →
  知识库（404 / 库不可写那条 409）→ 上传人与部门（403）→ 格式探测（415）→ 摘要与去重，**才动手写**。
  前面任何一步失败都不留半个 version，也不必补偿。上限只有一个标量 `max_bytes` = `upload_max_bytes`，它与 `parse_max_bytes` 的成对
  关系由 `core/config.py:_validate_upload_budget` 在构造期挡（D3），所以过了受理必过解析侧字节闸；
  本层不收 `ParseLimits`，用不上的字段收进来等于骗读代码的人。
- `INTAKE_STATUS` 恒为 `PARSING` 而不是 `PENDING`（受理已经排了 PARSE，中间没有别的生产者），并在
  **导入期**就 `authorize` 一次——改表会让本模块起不来，而不是等到第一次上传才发现。
- `IntakeResult.status` 是原始字符串不是 `VersionStatus`（把历史脏值变成 500「未知异常」比把脏值报出去
  难查）；`deduped=True` 时 `job_id` 恒为 `None` 由构造期挡住，因为「deduped 但带 job_id」在响应上长成
  「给你新建了任务」的样子。
- `require_within_upload_cap` 从本包**公开**，是为了 `api/deps.py` 的有界读取复用同一处判据与同一句话
  ——413 的文案写两处会漂成「上传上限」与「解析上限」两种说法，而它们是两个不同的配置项。

### 证明范围（2026-12-12）

三个模块的用例在 `tests/test_ingest_{states,keys,intake}.py`，端点面在 `tests/test_api_documents*.py`
（信封与对拍规矩见 `rules/http-entry.md`）。全部读数停在替身级：SQLite 文件库 + 内存对象存储，真
MySQL 8.4 上 `(tenant_id, dedupe_key)` 唯一索引与 ENUM 列行为还没有一次真跑，属步 L。

### 仍未落的（是范围不是遗漏）

- `activation.py`（`JobKind.INDEX` 那一跳，`DocumentVersion.is_active` 与 `document.current_version_id`
  的唯一写者，也是 `dispatch_acl_change` 的首个生产调用方）属步 I；四个 hop 的注册点属步 K。
  今天这个包**只有**三个模块，不要按「应该还有激活」去猜第四个文件存在。
- **本包不管 `Chunk.is_active`（块级）**，别把它与上面那条版本级 `is_active` 混成一件事：块级由
  `write_chunks` 按 target 写（步 H 起恒传 `False`，`workers/hop_chunk.py` 口径 2），放行发生在
  EMBED 的 MySQL 侧结算（`services/indexing/vectorize.py` 口径 6）。两个 `is_active` 同名、不同表、
  不同写者，**顺序上版本级一定晚于块级**——把它当成一列来推理会得出「块跟着版本走」的错结论。
- **今天没有任何生产者排 CHUNK**（步 H 交付的是 handler 本身）：`accept_upload` 只排 PARSE，
  `hop_parse.handle` 不排下一跳。所以 CHUNK 的 48 条用例跑的是「测试自己构造一条 CHUNK job」的形状，
  不是生产里会自发出现的形状。排它的那行代码属步 K 的注册点之前的某个 hop 接线，写在
  `docs/progress.md` 的「四个 hop 的 handler」那条未验项里。