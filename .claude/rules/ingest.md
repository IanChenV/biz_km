---
paths:
  - "src/kb/services/ingest/**"
  - "tests/test_ingest_*.py"
  - "tests/documents_api_support.py"
---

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
  同一形状在真库上有配套读数：CHUNK 的结算把「块翻回不可见」与「EMBED 排出去」放进**同一个提交**
  （提交前另一条连接两件都看不见，提交后同时看见），见 `rules/indexing.md` 的步 U 那节。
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
  前面任何一步失败都不留半个 version，也不必补偿。
  **2026-12-15 步 AE 把这串的「读」与「判」拆开了**：判重那两条锁定读上提成事务的**第一句读**
  （排在知识库那道闸之前，因为一致读视图在事务第一句**普通读**时建立，写反了不报错。
  **2026-12-19 收窄：那一句「普通读」必须是触表的读**——`select 1` 这一类不碰任何表的一致读
  **建不出读视图**（现量 `tests/test_knowledge_bases_mysql.py::test_the_collision_recheck_runs_against_a_stale_snapshot`
  的「暖法对照」那一档：视图没冻住时撞键复核看得见对手行）。本层的排序理由**不受影响**，
  因为它首句之后紧接着的就是读 `knowledge_base` / `document` 的普通读，两句话在这一点上同形），而它的
  **短路仍留在闸门串末尾**——「已存在」这句话必须晚于「这个库还收不收」，否则软删库重传会回一个
  指向用户已看不见的库的 404/命中，做成时间预言机。**对外可见的闸门次序因此一字未变**，改的只有
  内部时点（见上面「受理侧的去重窗口」那一节，以及 `_has_duplicate` 的 docstring）。上限只有一个标量 `max_bytes` = `upload_max_bytes`，它与 `parse_max_bytes` 的成对
  关系由 `core/config.py:_validate_upload_budget` 在构造期挡（D3），所以过了受理必过解析侧字节闸；
  本层不收 `ParseLimits`，用不上的字段收进来等于骗读代码的人。
- `INTAKE_STATUS` 恒为 `PARSING` 而不是 `PENDING`（受理已经排了 PARSE，中间没有别的生产者），并在
  **导入期**就 `authorize` 一次——改表会让本模块起不来，而不是等到第一次上传才发现。
- **`IntakeResult` 的库内四列只在新建支非空**（2026-12-13 步 R 中性化）。`status` 因此是本层写下的
  常量 `parsing`，不是读数；`mime_type` 取本次探测值（两支都非空，旧行那列可空这件事不再进契约）。
  放宽成 `int | None` 的同时构造期**双向收紧**：`deduped=True`  ⇒ `job_id` 与那四列全 `None`，
  `deduped=False` ⇒ 四列与 `job_id` 全非空。端点是 `asdict()` 直出、中间没有第二道渲染层，
  「忘了置 None」在类型上合法，只有这里拦得住——「deduped 但带 job_id」与「deduped 但带 id」
  是同一族错，前者在响应上长成「给你新建了任务」，后者长成「那一篇是几号」。
- **去重那一问只答布尔**（`intake.py:_has_duplicate`，2026-12-13 之前叫 `_find_duplicate`）。判据没变：
  `(tenant_id, kb_id, file_sha256)` + 未软删 + 「它**有**版本行」（没有版本行 = 内容链上从没跑过
  作业，不该当命中），且**不看 status**。2026-12-15 步 AE 之后「有版本行」是**第二条单表锁定读**
  （EXISTS 语义、`limit(1)`、不回任何列），不再是一条 join——**判据一字未动，改的是语句形状**。
  谁要是为了「让调用方看见那一版卡在哪」回去 SELECT `DocumentVersion.status`，就同时退回两笔账：
  把库内存在性做成可探测的预言机，以及把规矩 11 那族枚举脏值重新接进受理路径——**它在两种方言上是
  两种坏法**（SQLite 行加载期抛裸 `LookupError` ⇒ 用户侧 500，真 MySQL 静默折成空串 ⇒ 零报错且不
  等于任何一档），后者更坏。排序也一并去掉了——一列都不回，判存在就够。
- **受理侧的去重窗口 2026-12-15 步 AE 关掉了，代价是后到的那一发以 500 收场**。此前它是
  **一条 join 普通读**，第四轮步 V 第一次拿到真库读数：两发同并发射时各自看不见对面未提交的
  `document` 行、各建一篇，`a=0.253s / b=0.140s`、两篇文档同一枚摘要、两条 PARSE 键加两条主体集键，
  **全程零报错**（`document.file_sha256` 上只有普通索引，而 `uq_ingest_job_tenant_dedupe_key` 因键里带
  version id 而**结构上不可能**撞上）。那份读数留在 `docs/progress/p6-round4.md` 的「步 V 的读数之四」，
  它是当时的真值；**同摘要并发在两代之间换了结局**（AE 后 HTTP 面复跑：两发 2.06~2.17s、一篇、
  两条键、B 回 500 `internal_error`）。下面按「写反了不报错」排序，完整推理在
  `services/ingest/intake.py:_has_duplicate` 的 docstring 里。

  - **两条都必须是锁定读，且调用点是事务首句。** 第四轮步 V 第 2 格量过：`FOR UPDATE` 序列化写者，
    **但不保证随后的普通 SELECT 拿到新值**——一致读视图若在拿锁之前建立，那句普通读回旧快照。
    所以「第一条等对面提交、第二条走普通 SELECT」是「看着修好了其实没修」的形状，而对面刚插进去的
    那一版恰好是第二问要判的东西。**短路的位置没跟着上提**：`_has_duplicate` 排在
    `_require_writable_kb` 之前，但 `if duplicate:` 仍在全部闸门之后，于是「软删库重传同一份文件」
    照旧 404、库不可写照旧 409——**对外可见的闸门次序一字未变**，变的只是读视图建立的时点。
    次序由 `tests/test_ingest_intake.py` 的 AST 用例钉，不靠注释。
  - **不写 `of=Document`。** 2026-12-14 编译复现：MySQL 方言把带 `of=` 与不带的 join 锁定读渲染成
    **逐字相同**的 `… FOR UPDATE`——`of` 段被静默丢弃。写了它，version 行照锁而 docstring 声称只锁
    document。拆成两条单表语句不只是风格：它是「锁集只有本表」在 SQL 面上唯一成立的形式，顺带把
    锁序落进成文的全局序（`document → document_version`，见 `services/ingest/activation.py`），
    而一条 join 锁定读的锁序由优化器决定，不在我们手里。
  - **排除是 gap 级的，牵连面比「同摘要才相撞」大。** 判重走 `ix_document_file_sha256`，EXPLAIN 给
    `type=ref` + `key_len=259` ⇒ **单列索引**，`tenant_id` / `kb_id` 不参与定位；持锁形状是
    `TABLE/IX` + 一条 `RECORD/X,GAP`，`lock_data` 只有摘要值与主键 id，**不含租户与库**。
    所以挡人的不是「同摘要」而是「落在同一段 gap 里」——近空索引上没有界行，gap 伸到 supremum，
    对面挡在 `INSERT INTO document`（参数里 `file_sha256=None`，因为生产那两步写是先插空摘要再
    UPDATE）；钉了界行之后落点换到那条 UPDATE。**同 gap 的无关摘要也会被挡**（C8 真库读数），
    这条代价把「`file_sha256` 上唯一索引」从「更精确」升成**下一轮该做**。
  - **已知暴露面：锁等待不是 API 面。** 抛的是裸 `OperationalError(1205)`，`core/errors.py` 只映射
    `AppError` ⇒ 用户侧 500（规矩 21）。本轮**不加新错误码**（用户裁决），处置登记为「将来翻成
    503/409，属并发预算那一轮」。今天量到它需要把 `innodb_lock_wait_timeout` 压到 2s——生产默认 50s
    长于任何网关超时，客户端先拿 504。**还有一件没做也没验**：`_has_duplicate` 的锁窗口含一次
    `store_raw` 的对象 PUT（键要 `document_id`，只能排在建行之后），与 `workers/hop_parse.py` 那处
    「不取 `FOR UPDATE`」是同一条取舍，这里有意接受。
  - **kb 行锚点那条退路判为不需要**（前提 4b 结案）：裁决点是「空结果集上的锁定读能否取到 gap 锁」，
    真库量到 **1205**（C5：空集锁定读挡住对面同摘要的 INSERT）。仓内此前只在唯一索引上量过这件事
    （`_find_grant` 那一次），非唯一索引上是第一次。**不预先写 `_lock_kb_anchor`**——写了它也没有
    用例能证它必要。
  - 两档真库量具：`tests/test_ingest_dedupe_mysql.py`（八格，逐格锁形状与错误号）与
    `tests/test_api_documents_race_rustfs.py`（三格，HTTP 面看见的是 500 而不是第二篇）。
    **它们不互相顶替**：前者拿 root 读 `performance_schema.data_locks` 但只作归因出处、不进仓库当
    量具（`kb` 用户没有 PROCESS 权限，1227），后者拿不到 errno。两格都**只写判据与量到的读数**——
    C3/C6 量到 1213，但那**不等于「死锁已排除」**（第四轮同一条口径）。
- `require_within_upload_cap` 从本包**公开**，是为了 `api/deps.py` 的有界读取复用同一处判据与同一句话
  ——413 的文案写两处会漂成「上传上限」与「解析上限」两种说法，而它们是两个不同的配置项。

### 激活只写两列，且只做首版（`services/ingest/activation.py`，2026-12-13 步 I）

导入链的最后一跳（`JobKind.INDEX`）的服务半边。它是 `DocumentVersion.is_active` 与
`Document.current_version_id` 的**唯一写者**——这两列此前在全仓零写者，只有
`tests/test_db_content.py` 手改，所以一篇文档在库里「算好了」而对外「不存在」。五条会被别的模块
踩到的口径：

- **同名不同义的两列，本跳都不写：`document.status` 与 `document.last_indexed_at` 仍是零写者。**
  「哪一版对外生效」与「这篇文档整体走到哪一档」是两件事。指针那条 UPDATE 的 SET 列集由
  `tests/test_ingest_activation.py::test_the_pointer_update_touches_no_other_document_column` 钉住
  （2026-12-13，变异 M15「顺手多写 `status=READY`」首跑**存活**就是靠这条补死的）：
  `DocumentStatus` 没有 `ready` 成员，SQLite 上多写这一列是**静默落一个枚举外的值**，真 MySQL 才炸成
  数据截断——本机不红的那种坏法。
- **只做首个版本生效，且今天生产产不出反例。** 同文档另有 active 版本 →
  `ActiveVersionConflictError`（码 `active_version_conflict`，409 **且**带 `is_permanent`）。判永久
  的理由挂在类上而非状态码（`core/errors.py` 基类那句「409 一族都该判死」是错的，本码是它的**反例**
  而不是成员）：现役位被兄弟占住不会因退避而消失，重跑第几次读到的都是同一行。它与
  `StateConflictError`（同为 409 而**可重试** = 等租约）分列两侧，是
  `tests/test_core_error_permanence.py` 那条「同码两侧仍需各一」的活样本。之所以只做首版：索引侧
  `is_active` 只有「置真」一条路（`vectorstore/client.py:activate_chunks`），MySQL 的降档**投影不到
  Milvus**，就地换版会得到「MySQL 说新版生效、召回的是旧版」。所以接「重新导入产生 v2」那天要**先补
  索引侧的降档**，而不是先放开这里——这条登记在下面「仍未落的」。
- **`document_version.status` 从此有两个写者，靠迁移表按写者点名兜住。** EMBED 的 `_settle` 写
  `INDEXING→READY`，本跳写 `STALE→READY`（`INDEX` 仍是唯一能走那条边的写者）。两条边互不相交，读表
  就知道是谁写的（口径 6「状态列只有一个写者时它才是可解释的」在这里的第一次例外）。配套的两条硬形状：
  入口是 READY 时**只**写 `is_active`（自环不重述 status），入口是 STALE 时**一条** UPDATE 同时写
  `status` 与 `is_active`——分两条就不是原子的，而 `retrieval/citations.py` 明写 `status` 不参与判定，
  「档位 STALE 而已放行」那种分裂行**不打报错**，只在后台显示成「这一版没生效」。两支各有用例
  （`test_the_activation_writes_status_and_the_flag_in_exactly_one_statement` 等，2026-12-13）。
- **零索引 RPC，因此规矩 13（索引侧读要显式 `Strong`）在这一跳根本不适用。** 主体集与索引行的同步是
  ACL_RECOMPUTE 那一跳的事，由 `workers/hop_index.py` 在同一次事务里派发。这不是「还没接」而是设计
  声明，形状由 `tests/test_workers_index.py::test_the_handler_takes_no_object_store_or_vector_client`
  钉住（参数表里没有 `client` / `bucket`）。「激活」这个名字很容易让人以为它顺手要翻索引。
- **`replayed` 需要两个事实同时成立，且取自写前读。** `slot.is_active and pointer_before == version`
  ——只看 `is_active` 会把「上一轮只写了一半」说成重放，那一轮的指针就永远没人补了。判据一律是回读
  而不是 rowcount（规矩 12）。此处原先写的是「`values(is_active=True)` 对一行本就 active 的记录，
  MySQL 报改变 0 行、SQLite 报匹配 1，所以照计数判重放在两种方言上是两个答案」——
  **那个方言归因 2026-12-16 步 C' 撤掉**：经本仓通路（SQLAlchemy 的 MySQL dialect 连接期硬 OR 进
  `CLIENT.FOUND_ROWS`）两侧报的都是匹配数，那一次重放在本仓通路上同报 1，
  **裸 `pymysql` 才报 0**，所以差别在管子而不在方言（机制与完整理由的 canonical 在
  `rules/indexing.md`「结算不信任 rowcount」那一格）。**判据不变**：`replayed` 取自写前读，
  因为计数无论报哪个数都不回答「这一轮有没有真做事」。全局锁序是
  `document → document_version`，与 `materialize_document_acl` 内部同序（两处都对该 document 行取
  `FOR UPDATE`，同事务重入安全）；反过来排会与并发跑动的 ACL 作业形成环形等待。
- **那句「全局锁序」只有两元，未成文的另一半 2026-12-14 有了读数。** 外键全集（七条）与
  **`document ↔ document_version` 互为父子**、以及「一条未提交的子行 INSERT 会在父行上取隐式锁，
  于是没写 `document` 任何一列的 PARSE 事务照样挡住 `UPDATE document`」——逐条实测在
  `rules/indexing.md` 的「逐跳谓词竞态的真库读数」那节，本处不重抄。对激活这一跳的直接含义：
  它那句「反过来排会成环形等待」不只是**推理**了——互为父子意味着反向顺序在库里是**可达**的。
- **那半句归因错了，2026-12-14 步 V 把 1213 量到时顺手改掉**：`activation.py` 写的是「反过来排
  会与并发跑动的 **ACL 作业**形成环形等待」，而真库上第一次量到的那对反序写者是 **PARSE 自己**——
  `hop_parse` 的实际次序是「UPDATE `document_version`（拿版本行锁）→ INSERT `ingest_job`
  （经 `fk_ingest_job_document_id_document` 对父 `document` 取隐式锁）」，即**先子后父**；正序者是
  `activation._read_pointer → _read_version_slot`。两者都是生产函数，不需要人为造第二支。读数
  （`tests/test_ingest_hop_race_mysql.py` 第 9 格）：`victim='activation'`、
  `parse_seconds=0.368 / activation_seconds=0.350`——两支都**远小于** 2s 的锁超时上界，所以是
  **死锁检测生效**而非各等满 1205；牺牲者那一支**整事务**回滚（版本列与它排出的下游作业一起消失）。
  两条口径：判据按**错误号 1213** 而不是异常类型（1213 与 1205 同为 `OperationalError`，只看类型会把
  相反结论混成一件事），且断「恰好一发拿 1213」不钉死哪一侧（InnoDB 按 undo 量挑牺牲者，钉固定一侧
  会在内核换策略时红在量具上）。这一格是**复刻不是 handler 本体**（桶里零 IR 对象即证据），
  所以它证的是锁序形状，**不主张线上已经死过**；`hop_parse` 侧那条实际锁序另已回填 `rules/workers.md`。

壳侧（`workers/hop_index.py`）另有两条：先写完激活列**再** `dispatch_acl_change`（激活被拒时一条 job
都不许排；同一事务内的先后不需要并发就能观察），以及派发的 `batch` 复用本跳幂等键
`hop_dedupe_key(INDEX, version_id, job.attempts)`——这是 `hop_dedupe_key` 的**第二个**生产调用方
（第一个是 `hop_chunk._queue_embed`），轮次段同样不许写死第一轮。完整推理在两份 docstring 里。

### 作业进度只有一处窄读（`services/ingest/progress.py`，2026-12-14 步 W）

它是「从 HTTP 读 `ingest_job`」的**唯一**通路，也是 `GET /v1/jobs/{job_id}` 的唯一被调方。四条口径
逐字在模块 docstring 里，端点侧（身份、路径参数上界、`_progress_reads` 的九键）在
`rules/http-entry.md` 的步 W 一节，这里只记服务层侧容易写错的四件：

- **不扩 `ClaimedJob`，另开 `JobProgress`。** `workers/__init__.py` 那句裁决（「两个出口都只给快照，
  不给 `IngestJob` 实体」）不是嫌麻烦，是把实体外流挡在 worker 边界上；从 HTTP 侧反向挤同一个 DTO 等于
  把 `status` / `finished_at` / `last_error` 三列塞进领取快照，而领取侧要的恰恰是**不含**这三列的形状
  （`claim.py` 的 UPDATE 逐字靠「不写回的列就不读」）。两个快照分开，各自随各自的调用方演化。
  `JobProgress` 只装标量与枚举：带实体的返回值在会话关闭后被读属性就是 `DetachedInstanceError`，
  与 `IntakeResult` / `ActivationResult` 同一条理由。
- **`last_error` 不外发，且这不是截断能补救的。** 它的逐字形状是「异常类名: 消息 detail={…}」
  （`workers/runner._failure_text`），里面**折进了对象存储坐标**——桶名与对象键经
  `s3.object_coords` 进 detail，那正是 2026-12-14 `a9523b5` 从错误响应里摘掉的东西。从另一扇门放回去
  等于把那个提交作废。而且这一列**没有 `AppError.code`**，外发它给不出可分支的信息，只给得出内部结构。
  「读不到失败原因」是范围不是遗漏：处置是拿 `job_id` 去 grep `request_id`，要让调用方按原因分支得先给
  `_failure_text` 补码——那是规矩 10 那一族的留痕口径变更。
- **两个 id 的坏法不对称，别顺手统一。** `tenant_id` 坏 → 裸 `ValueError`（我方装配错了，规矩 21 ⇒ 500）；
  `job_id` 坏 → 就地 404 且**不触库**。不触库那一步是必需的：越界整数在 SQLite 绑定参数期抛
  `OverflowError`，从 `cursor.execute` 出来而不在 `AppError` 映射表里 ⇒ 用户侧 500（2026-12-13 实测）。
  真让越界值触库，谓词只是恒不成立，于是把「装配错了」读成「查无此作业」。**`bool` 必须单挡**——它是
  `int` 的子类，`job_id=True` 会让谓词变成 `id == 1`，把「输入是垃圾」读成「租户的第一条作业」。
- **判脏枚举的那一支在严格模式的真库上不可达，仍要留。** 本库默认 `sql_mode` 含 `STRICT_TRANS_TABLES`，
  成员外的枚举值**写不进来**（1265，2026-12-14 真库读数，`tests/test_api_jobs_mysql.py`），而
  `intake` / `settle` 写的都是合法成员。它防的是两类现实：非严格模式的部署，以及**迁移删掉成员后留下的
  历史行**——后者才是主路径，所以它不是白写的防御，但也不是「今天就能走到」的分支，别按可达性删它。
  规矩 11 那句症状描述的方言限定了（SQLite 抛裸 `LookupError`、MySQL 静默折成空串）见上「迁移表」一节
  与 CLAUDE.md 规矩 11，canonical 在那儿。

### 证明范围（2026-12-12，步 I 于 2026-12-13 追加，步 W 于 2026-12-14 追加）

五个模块的用例在 `tests/test_ingest_{states,keys,intake,activation}.py` 与
`tests/test_api_jobs.py`（`progress.py` 没有同名的 `test_ingest_progress.py`——它唯一的一个消费者就是
那枚端点，用例按被测面归到 API 那侧，与被 `acl/grants.py` 的做法一致），壳在
`tests/test_workers_index.py`，端点面在 `tests/test_api_documents*.py`
（信封与对拍规矩见 `rules/http-entry.md`）。激活另有一条 Lite 端到端
（`tests/test_mainline_lite.py::test_activating_a_version_is_what_makes_the_index_citable`，
2026-12-13：真排队 → 真领取 → 真 handler，断「索引字节一行没动」与「引用闸随之打开」）。
**「真 MySQL 上还没跑过」这句在 2026-12-13 步 L 之后就不成立了**（当时这里没同步，2026-12-14 步 W
一并改口）：`(tenant_id, dedupe_key)` 唯一索引、ENUM 列、幂等重放在真库 8.4 上都有过读数，
分别落在 `tests/test_mainline_stack_server.py`、`tests/test_api_jobs_mysql.py`、
`tests/test_ingest_hop_race_mysql.py`。**其余仍是替身级**——SQLite 文件库 + 内存对象存储，
本包那四个写侧模块没有一条直接打真库的用例（它们经步 L / 步 U 的整链与逐跳竞态用例间接过了一遍）。
**2026-12-15 步 AE 给 `intake` 这一个补上了直接真库档**：`tests/test_ingest_dedupe_mysql.py`
（八格，主栈容器里的 scratch 库）打的是 `document` / `document_version` 两张表的锁形状与错误号，
HTTP 面另有 `tests/test_api_documents_race_rustfs.py` 三格复跑。`states` / `keys` / `activation`
三个模块**仍没有**自己的真库档——上面那句「其余仍是替身级」对它们照旧成立。

2026-12-13 步 K 另加了一条**以生产注册表为被测对象**的用例
（`tests/test_mainline_lite.py::test_the_registered_chain_carries_uploaded_bytes_to_a_citable_version`）：
入口是 `accept_upload`，装配只顶掉 `BailianEmbedder` 与 `embedding_spec_from_settings` 两处上游，
handler 表来自 `processes/worker.py:build_handlers` 本体。六轮逐轮断 `(领到的 kind, 版本档位)`，
实测序列是 **PARSE / ACL_RECOMPUTE / CHUNK / EMBED / INDEX / ACL_RECOMPUTE**，档位停在
`parsing / parsing / indexing / ready / ready / ready`。前面每条 hop 用例都是「测试自己排一条 job、
自己递一张一格 handlers」，证的是接缝；这条证的才是**那张表翻得对**。

### 仍未落的（是范围不是遗漏）

- **激活已落（2026-12-13 步 I），但只做首版，索引侧没有降档能力。** 见上「激活只写两列」第 2 条：
  `ActiveVersionConflictError` 那条判死支今天在生产里走不到（`intake` 恒写 `version_no=FIRST_VERSION_NO`），
  它是「多版本替换尚未实现」的哨兵而不是路径。要放开它的前提是 `vectorstore/` 先有把版本级
  `is_active` 写回 False 的通路——**MySQL 降档投影不到 Milvus**，先放开这里只会造双真相。同理，
  版本级 `is_active` 从 True 降回 False 后索引侧看不看得见，本步不提供也没验。
- **`dispatch_acl_change` 有四个生产调用点（三个文件），五个 kind 全部注册。**
  清点归 `tests/test_job_chain_closed.py`（按 AST 数 `(文件, 函数)`，加一格它就红），本处只列身份：
  `workers/hop_index.py`（`VERSION_ACTIVATED`，步 I）、`services/ingest/intake.py`
  （`DOCUMENT_LEVEL_CHANGED`，步 K）、`services/acl/grants.py` 的 `add_grant` / `revoke_grant`
  （`GRANT_ADDED` / `GRANT_REVOKED`，2026-12-13 步 Q，口径 canonical 在 `rules/acl.md`）。
  受理那一格是**先决条件**而不是补充：`vectorize.py` 在烧第一颗 embedding 之前就要读 `document_acl`，
  而物化的唯一调用点在 INDEX 那一跳、INDEX 又要 EMBED 结算后才排——只有 INDEX 侧派发的形状是
  「CHUNK 成 → EMBED 409 退避 → 烧满 `max_attempts` 落 `failed` → INDEX 永远排不出来」。代价是
  `POST /v1/documents` 提交**四行**（document + version + 两条 job），对外契约的改法见 `docs/api.md`。
  剩下的派发入口只有一个未接：通讯录回调（P7）。授权写端那一对已于步 Q 落地，它当初要防的形状——
  「管理员撤了权，文档照旧可见」且不报错——正是它必须与 grant 写入**同一事务**派发的理由，
  判据与 `begin_nested` 的回滚实测在 `rules/acl.md`。
- **本包不管 `Chunk.is_active`（块级）**，别把它与上面那条版本级 `is_active` 混成一件事：块级由
  `write_chunks` 按 target 写（步 H 起恒传 `False`，`workers/hop_chunk.py` 口径 2），放行发生在
  EMBED 的 MySQL 侧结算（`services/indexing/vectorize.py` 口径 6）。两个 `is_active` 同名、不同表、
  不同写者，**顺序上版本级一定晚于块级**——把它当成一列来推理会得出「块跟着版本走」的错结论。
- **排点已补齐，代价是「首版主体集只能排一次」。** 受理侧那条 ACL 的 batch 是 `intake:{version_id}`，
  而 `enqueue` 对既有键**回读旧行直接返回**（不重置状态）——那一行一旦终态，同 batch 再派一次
  `DOCUMENT_LEVEL_CHANGED` 什么都不会发生。永久失败判死后运维重排 PARSE（`attempt + 1` 键）会重新
  排出 CHUNK / EMBED / INDEX，**但不会重排这条主体集**：那个重排端点今天不存在（见
  `rules/workers.md` 的「结算有四条通道」末段），真要接的时候这一条必须一起想清楚，否则表现是
  「重排之后 EMBED 又 409 一轮」且不指向受理侧那一行。用 version id 而不是 uuid 做 batch 正是为了让
  **去重命中支不重排**——同 sha 重传不建新 version，两个下游（PARSE 与 ACL）必须一起静默。
- **软删一次可以造出五枚死行，而上面那条「键永久」的代价因此有了第二个生产者**
  （2026-12-14 步 AC，`services/documents/removal.py` → `settle.discard_pending`）。
  此前 `rejected` 只有 worker 侧一个来源（runner 判永久失败）；现在 HTTP 删除也写它，
  于是**「删除 → 重传同一文件」这条路必然撞键**：去重谓词只看「同摘要 + 未软删」，
  而墓碑让那一行**不再命中去重**（`rules/ingest.md` 上面那条 `(tenant_id, kb_id, file_sha256)` +
  未软删），所以重传会新建 document 与新 version——**但旧文档那五条 dedupe 键仍是死的且永久占位**
  （`uq_ingest_job_tenant_dedupe_key` 不带删除语义）。今天的形状是安全的：新文档的新 version id
  必然不同，键派生自 `(kind, document_id[, version_id])` 因此不撞。
  **会撞的那一天是「恢复」**：回收站若把同一篇文档翻回未删并重排 PARSE，
  `enqueue` 会回读到那枚 `rejected` 旧行**直接返回、不重置状态**——
  「恢复了但什么都没跑」且零报错，正是上面「首版主体集只能排一次」的同一个机制换生产者。
  所以恢复那一轮必须先给 `attempt + 1` 那族键一个出口，别指望 `discard_pending` 反向可逆
  （它只 `PENDING → REJECTED`，**没有**任何回退通路，这是设计：终态不可回退）。
- **注册之后，常驻 worker 一启动就会吃历史 pending。** `claim_next_jobs` 的 `kinds` 取注册表键集，
  此前 PARSE / CHUNK / INDEX 的 pending 行只是在库里烂掉，现在它们是可领的了——`eval_seed` 灌的行、
  隔离栈残留的行，`make worker` 第一轮就会开始真跑。**上线前必须先清点 `ingest_job`**（这条写在
  `docs/progress/p6-round2-readings.md` 的「步 K 的读数」里，属上线动作而不是本步实现）。
- **整链已在真依赖上跑通（2026-12-13 步 L 的 L1）。** `tests/test_mainline_stack_server.py`
  四条用例走真 MySQL 8.4 + 真 RustFS + 真 Milvus v2.6.8 standalone + 真百炼 embedding，
  一处上游都不顶（与 Lite 那条同名形状的唯一差别）。领取序
  `parse → acl_recompute → chunk → embed → index → acl_recompute` 与档位序
  `parsing / parsing / indexing / ready / ready / ready` 在真库上**与 Lite 那张表逐字相同**——
  这条不是「反正一样」的确认，而是本步的一条风险结案：此前担心 MySQL 自增次序与真 RPC 交错会
  改排序，量出来没改，所以 Lite 表继续当形状口径用。整链墙钟 1.67~2.24s（11 块 / 6 次 embedding
  RPC；墙钟是真墙钟，`drain` 只在每轮之间把**业务时钟**前推 60s，否则重试那一发领不到）。
  `document.status` 与 `last_indexed_at`
  依旧是零写者（见上「激活只写两列」第 1 条，别在那里重复记）。
- **受理侧那条 ACL 在真链上必然空转一次，且它以 WARNING 落账。** 2026-12-13 真栈读到的两行：
  `acl_sync outcome=nothing_indexed`（`index_rows_read=0`）紧跟
  `job_drift` WARNING「MySQL 主体集有改动而索引侧一行都没碰」。这是步 K 那条排点的**直接后果**
  （首版主体集排在 CHUNK/EMBED 之前），不是故障——INDEX 之后那一发才是真活
  （`outcome=already_current`、`skipped_current=11`，因为 EMBED 已把 `acl_version` 写进索引）。
  看板按「WARNING = 有事」统计的人会把它算成事故，所以口径写在这里：**新文档导入的一发
  `job_drift` 是预期形状**。它同时说明另一件事：这条通路此前只在替身级跑过，
  「首发空转」这个形状今天才有读数（`acl_sync` 那五个分支值的字面清单没变，不用改投影）。
- **`_canonical_mime` 的三条证据探测在真字节上的下场（2026-12-13 真库读数）**：
  文本字节冒充 `.docx`（声明 mime 与扩展名一致、magic bytes 缺席）**不在受理层被 415 挡**，
  它拿到 200 并穿到 PARSE，死在 `ParseFailedError`（内层 `BadZipFile`）⇒ 落 `rejected`。
  按 `parsing/registry.py` 的判定这是正确行为（三条证据不打架就放行，415 只挡真打架的），
  但要写明白：**受理层的闸门挡不住「内容坏而声明自洽」的文件**，那一族只能在 PARSE 判死，
  于是 `POST /v1/documents` 的 200 不等于「这篇最终会进索引」。整篇只有标题的 `.md` 同样 200，
  死在 CHUNK 的 `chunk_nothing_to_index`。
- **越界 `kb_id` 在真 MySQL 上既不 1264 也不静默截断。** 绕开 pydantic 直调
  `accept_upload(kb_id=2**70)` 读到的是 `NotFoundError`（「知识库不存在」）——先撞的是
  「查不到那行」而不是列宽溢出，`document` 一行没多。2026-12-12 在 SQLite 上量到的是绑定期
  `OverflowError`，两方言的**结论一致而形状不同**，所以端点侧那道
  `le=BIGINT_SIGNED_MAX` 保留的理由仍是「`ValueError` 不是 API 面」（规矩 21），
  而不是「MySQL 会截断」。本步只把「不许静默写成一行」钉成断言，异常类型只进读数不钉死
  （把某一种方言钉进判据 = 把上游行为写进产品契约）。
- **作业的读端只到进度，不到原因，也没有出口（2026-12-14 步 W 落地时的边界）。** 三件各有归属，别当成
  一处「顺手就能加」：
  1. **失败原因**——`last_error` 不外发（见上「窄读」第二条），要放它得先给 `_failure_text` 补一个
     `AppError.code`，那是规矩 10 的留痕口径变更，属独立一轮。
  2. **判死后的重排**——`rejected` 的作业在这里只能**读到**，读端不给任何重排动作；重排端点今天仍不
     存在（见上「排点已补齐」末段与 `rules/workers.md`），所以调用方看到 `rejected` 之后的下一步是
     重新上传，不是重试这一条。
  3. **owner 粒度**——授权只有「同租户 + 所属文档未软删」，没有 per-user。这是本仓**第一处**把作业坐标
     翻成文档坐标（`document_id` / `version_id` 外发）的通路，落地时留的问题是「下一轮文档读端要不要收到
     owner 上」——**那一步 2026-12-14 步 AA / AB 已经答了**：两枚读端同样只到租户边界 + 主体可见性，
     所以两处**没有分叉**。收窄成 per-user 仍属后续轮，且必须三处一起（作业进度 + 详情 + 列表）。
  列表 / 按文档查作业 / 取消作业全部不在册（`docs/api.md` 的「已定义但尚未对外」那一节记着同一件事）。
- **去重关掉窗口之后，失败那一发还没有可分支的话术（2026-12-15 步 AE 留下的）。** 上一条说「读不到失败
  原因」的处置是 grep 日志，而这一条更靠前：并发撞上判重锁的调用方拿到的是 500 `internal_error`，
  与「服务端真的坏了」同形。本轮裁决是**不加新码、只登记暴露面**（判据在上一节），所以这里记的是
  未做的两件事——(a) 把 1205 翻成 503/409（要动 `core/errors.py` 的映射表，且必须先定「等锁」是不是
  客户端能重试的条件）；(b) 给 `file_sha256` 上唯一索引并接住 1062，那同时把 AE 的 gap 级牵连面收窄成
  逐摘要。**两件都动规矩 14 的键作用域或错误码表，属下一轮**，别在只做 (a) 的时候顺手以为窗口收窄了。