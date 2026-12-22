---
paths:
  - "src/kb/core/errors.py"
  - "src/kb/workers/errors.py"
  - "tests/test_workers_claim_mysql.py"
  - "src/kb/services/indexing/errors.py"
  - "tests/test_mainline_stack_server.py"
  - "tests/test_core_error_permanence.py"
---
# workers · 第 05 片（自动分片，内容逐字搬自 `workers.md`）

> 母文件 `workers.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- 四条都不碰 `DocumentVersion.status`：作业与版本是两个主体的状态，联动要一个新的降级码
  （见下「未收口」）。

**判据住在错误类上，不在 `http_status` 上**（`core/errors.py:PermanentFailureError` ⇒
`AppError.is_permanent`，`runner._is_permanent` 只读它）。写 `exc.http_status == 409` 是最省事
也最错的捷径：409 里大多数是两侧读到不一致（`LeaseLostError` / `JobStateError` /
`VectorWriteStateError`），退避重跑正是解法；而 413/415/422 里藏着永久项。反向哨兵由
`tests/test_core_error_permanence.py` 钉——它按 `pkgutil` 全量导入后核对**闭合集合**（2026-12-13 起
恰好 10 条：`parsing` 六条 + `ChunkUnstorableError` / `ChunkNothingToIndexError` /
`ChunkNotIndexableError` + `ActiveVersionConflictError`。**2026-12-14 步 AC 起是 11 条**，新增
`JobDocumentDeletedError`（`workers/errors.py`）——成立条件是「文档已软删不会因为退避而消失」，
**与 `ActiveVersionConflictError` 同族而不同因**：那一枚是「兄弟版本占了现役位」（代码缺口），
这一枚是「调用方先把文档删了」（用户动作），所以 handler 侧必须与 `JobStateError`
（「行读不到，可能正在提交」，可重试）**分码**：并成一支等于把「别重试」与「该重试」顶掉，
正是本段开头那条不重不漏判据的反面。名单里的**数量只写在这里**，别处指向本句），并逐类点名
`ConflictError` 等**不许**永久（基类挂上标记会让所有 409 一起判死）。新增永久成员必须同时改
那份名单，等于逼作者在门禁上留一句「为什么重跑不会改变结果」。名单里的**数量只写在这里**：
那份测试的 docstring 此前写成「恰好这 8 条」而名单已 9 条，注释先于名单漂移正是
「钉集合而不是钉数量」的现场（2026-12-13 一并修掉）。

默认值必须是「再试一次」：裸 `Exception` / `ValueError`（我方 bug，规矩 21）/ `SQLAlchemyError`
（可能瞬时）都不是 `AppError`，一律走 `fail`。判反的代价是一条数据永久出不来。
五个 hop 文件抛的 409 **绝大多数刻意不接**这条通道：「文档 N 没有物化主体」等的是
`dispatch_acl_change` 补行，是自愈合投影，判死等于把它变成工单；CHUNK 的
`ChunkWriteStateError` / `VectorWriteStateError` 同为 409 而处置是「退避后重跑」，
`StateConflictError`（入口判定与两条回读否决）同理。走这条通道的目前是 PARSE 从上游带出来的
解析族错误（见下「PARSE 只写内容列」第 5 条）、CHUNK 的**一条**「切不出任何块」
（见下「CHUNK 推一档并排下一跳」第 5 条），加上 2026-12-13 步 I 的 INDEX 一条
`ActiveVersionConflictError`——**它是这一族 409 里唯一带永久标记的成员**。成立条件是
「现役位被兄弟版本占住不会因为退避而消失」（代码缺口而非时序窗口），所以它反过来要求
`core/errors.py` 那句「409 一族都该判死」不许有人照着写进代码。
存储侧的摘要不符**不带**永久标记，判反的代价是「桶抖一下就永久判死一篇文档」。
同一层的错误按成因分两半、不按状态码划，
是 `services/indexing/errors.py` 文件头那句话的现场。

**未收口（2026-12-12 写下来，别当成已验）**：`rejected` 与 `DocumentVersion` 的联动没做——判死后
版本停在 `parsing`，要落一列降级码才能对外说清「这一版为什么没有索引」；`RawIntegrityError` /
`IrIntegrityError` 未纳入永久族，得先拆「对象不存在」与「摘要不符」两类（不拆就会互相顶替，
规矩 10）；判死后重传同一文件仍是去重命中（`job_id=None` 且那一行是死的），出口是后台用
`attempt + 1` 键重排，而那个端点今天不存在。

**真库读数已落（2026-12-13 步 L 的 L1，`tests/test_mainline_stack_server.py`）**：替身级那句作废。
`rejected` 在真 MySQL 8.4 上落住两次（PARSE 与 CHUNK 各一条，`attempts = 1` 且
`run_after IS NULL`），并且**空队之后再领一轮仍领不到**——「不再被领走」第一次不是靠 SQLite 的
谓词形状推出来的。仍未证的仍是上面那三件（版本联动、`Raw*` 未纳入永久族、重排端点），
加上「`rejected` 与 `failed` 在真库上并发结算」这一族（B 族第四轮开工：步 T 量领取与租约两条通道、
步 U 量逐跳谓词、步 V 量写端竞态族，**这三支的读数都不含「同一行 job 上 `rejected` 与 `failed` 并发
落账」**——那是结算侧而不是写者侧的交错，指名下一轮）。步 V 补上的一条与本节直接相关：
**PARSE 自己是那对反序写者**（UPDATE 版本行 → INSERT `ingest_job` 经外键取父锁，先子后父），
真库上量到 1213 且牺牲者是激活那一支——归因与判据见 `rules/ingest.md`，别再把环形等待的风险只记在
ACL 作业头上。

**心跳的可证边界（2026-12-08 本机探针实测，不是推断）**：文件库 SQLite（`sqlite:///…`）是
QueuePool，同线程两个 `Session(engine)` 拿到**不同物理连接**，跨线程 `renew` + `commit` 后主
Session（expire 后）与第三条连接都读得到新 `locked_at`——所以「独立连接 + 提交即可见」在 SQLite
上就证得了。反过来内存库（`db_session` 的 `sqlite://`）是 SingletonThreadPool：同线程共用一条
连接（心跳那次 commit 会顺手提交调用方的工作），另一条线程拿到的是**空库**
（`no such table: ingest_job`），因此 Session 工厂**必须由调用方注入**，不能从
`session.get_bind()` 自己造。「handler 正在写时心跳照常续租」SQLite **结构上**给不出：库级写锁下
实测等满 busy timeout（5.22 秒）后报 `database is locked`，只有 InnoDB 的行锁 + MVCC 才成立——
那三条在 `tests/test_workers_claim_mysql.py` 第 3 节，**2026-12-11 已带凭据真跑**（隔离栈上的
MySQL 8.4，`RUN_INTEGRATION=1` 全文件 **15 passed**），所以那一条的边界是
「证的是**两条真连接**（`poolclass=NullPool`）而不是两个常驻进程」。

**这条边界已于 2026-12-14（步 T）跨过，分两个量具、各证一半，不许互相顶替**
（`docs/progress/p6-round4.md` 的步 T 三节）：
