---
paths:
  - "src/kb/workers/__init__.py"
  - "tests/test_ingest_hop_race_mysql.py"
---
# indexing · 第 05 片（自动分片，内容逐字搬自 `indexing.md`）

> 母文件 `indexing.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


### 逐跳谓词竞态的真库读数（P6 第四轮 步 U：`tests/test_ingest_hop_race_mysql.py`）

`workers/__init__.py` 文件头那句「SQLite 静默丢掉 `FOR UPDATE SKIP LOCKED`」意味着**并发在替身级结构上
不可能发生**——`test_workers_chunk.py` 因此整族排除并发那一维，改用 `moved_under_the_write`
在 UPDATE 与回读之间注入窗口（「窗口是真的，来源不是」）。2026-12-14 第一次把来源换成真 InnoDB
（两条真连接、真行锁、真读版本）。五笔要记住的：
- **不取 `FOR UPDATE` 不等于非阻塞。** `hop_parse` / `hop_chunk` 都不取锁（设计取舍，不是漏），
  但写者的 UPDATE / INSERT 照样在别人未提交的 X 锁上**等满** `innodb_lock_wait_timeout`：
  实测 2.03s / 2.02s 后 `OperationalError (1205, "Lock wait timeout exceeded")`（生产默认 50 秒，
  测试压到 2 秒防挂死）。所以「这一跳没取锁所以不会被并发卡」是错话，**等待是默认行为**。
- **状态谓词挡的是倒退，不是等待**——两件事，别合成一句「有谓词就安全」。行锁到手后 MySQL 会
  **重新求值** WHERE，故并发推进后 B 的 `status IN (入口集)` 匹配 0 行（`rowcount` 在此不可信，
  回读才判定，规矩 12），库里一个字节都不是输家写的。
- **`_write_ir_columns` 的两支在真库上分辨力少一半（顶替发生在读视图层，不在分支层）。** 并发推进
  若在 B 的读视图建立**之后**才提交，B 的普通 SELECT 仍看见旧档位，于是报 `ir_not_ours`
  （「该去查谁绕过状态机」）而正确说法是 `status_advanced`（「档位被推走了，等一等」）。
  这是规矩 10「码之间不许互相顶替」的一个**实测例外**：分支顺序没错，喂给它的数据是旧的。
  写侧安全，错的只有分诊方向；要拿新档位只能 `FOR UPDATE` + `populate_existing`（规矩 15），
  而本跳刻意不取锁。**不改判据**，本轮只记账。
- **外键的隐式父锁：没写过的列也会被挡。** 一条**未提交**的子行 INSERT 会在被引用的父行上取锁，
  于是开着不提交的 PARSE 事务（它只写 `document_version` 七列 + 一条 `ingest_job`）挡住了
  `UPDATE document SET file_sha256 …`——实测等 2.05s 后 1205，回滚同一语句 0.025s 通过。
  2026-12-14 从 `information_schema.key_column_usage` 数出的全集是七条，其中
  **`fk_document_current_version` 与 `fk_document_version_document_id` 让 `document` 与
  `document_version` 互为父子**：`activation.py` 那句「全局锁序 `document → document_version`」
  只是两元，`chunk` / `acl_grant` 从没出现在任何锁序叙述里（计划里说的「未成文半截」）。
  **后果不是死锁而是分叉**：`store_raw` 在那条 UPDATE 之前，回滚够不到桶 ⇒ 桶里是新字节而
  `file_sha256` 是旧摘要，此后 `load_raw` **恒 409**（实测：长度过、摘要不过）。今天产不出这形状
  （`intake` 恒 `version_no=FIRST_VERSION_NO`，没有第二版的写路径），属「同一文档重传成新版本」那一天。
- **`write_chunks` 的交错撞法分三层，最先撞到的不是唯一索引。** 两条连接写同一批 ordinal：
  先等锁（1205）而不是 1062；若 B 的读视图在 A 提交前建立，B 按「库里一块都没有」算 reconcile，
  等 A 释放后**插入**才撞 `uq_chunk_version_ordinal`（1062）——这是全清单最硬那一格的第一次读数，
  **只测不修**。输家重放同一份计划则是全复用（实测 `reused=2 / inserted=0`，主键一字不动），
  因为 reconcile 在新读视图下认得出那些行。三条都到替身级之外了，但**不主张**在生产 50 秒
  锁超时下也不会撞——那只是把等待拉长。
- 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/indexing.md`「量具的三笔口径与首跑读数」一节（2026-12-20 外迁）。
- 写任何「真连接并发」用例都要先处置量具本身：Session 工厂由调用方注入，钉并发要挂引擎的 connect 事件；三笔量具事故抄录在 `docs/progress/rules-readings/indexing.md` 对应一节。
- 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/indexing.md`「2026-12-14 步 V 的 1213 读数与对本节的影响」一节（2026-12-20 外迁）。
- 别把「本轮没量到」读成「这条路径不存在」；1213 环形等待的逐条读数与被撤掉的归因在 `docs/progress/rules-readings/indexing.md`「2026-12-14 步 V 的 1213 读数与对本节的影响」一节。

**这一族仍未量的**（范围，不是遗漏）：
「CHUNK 把块翻回不可见 → EMBED 结算翻回可见」那个窗口的**长度**在本档只能证「提交前另一条连接
一件都看不见、提交后同时看见」，真 EMBED 结算那一半属 `*_server.py`；两个常驻 worker 进程下的
PARSE / CHUNK 体内并发未证（步 T 的子进程跑的是别的 kind，见 `rules/workers.md`）。
