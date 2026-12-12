---
paths:
  - "src/kb/workers/**"
  - "src/kb/processes/worker.py"
  - "src/kb/db/models/job.py"
  - "tests/test_workers*.py"
  - "tests/test_process_worker.py"
---

# 队列、领取循环与常驻 worker

> 跨模块硬规矩与「改什么先读哪份」的索引表在全局 `CLAUDE.md`，本文件只放该模块的口径与实测出处。原始全文快照：`docs/archive/CLAUDE.md.2026-12-12.md`。

### 队列的幂等键作用域在租户内（`workers/queue.py` + `db/models/job.py`）

`ingest_job` 与 `outbox_event` 的 `dedupe_key` 都是 **(tenant_id, dedupe_key) 唯一**（迁移
`0003_tenant_scoped_dedupe_key`，此前 0001 是**全库唯一**，是个跨租户越权缺陷而非风格问题）。
键由调用方拼，而调用方手里只有本租户的 id，所以两个租户出现同一个形状（`parse-1`）是必然。
**两半必须一起改，只改一侧各有一种坏法**：索引是全局的而谓词不带 tenant → B 租户入队
**取回 A 的那一行**（B 永远没人跑，A 的行被 B 侧 worker 按 A 的 payload 执行，顺带把别的租户
「有没有排过这个键」做成可探测的）；谓词带了 tenant 而索引是全局的 → B 的 INSERT 撞成
`IntegrityError`（500）。因此这是**一条跨层规矩**：凡按 `dedupe_key` 查既有行的地方，
tenant 必须进谓词，与 `_require_target` 的「租户条件写在谓词里而不是取回来再比」同一族。

三处探测器分工，别把它们合成一条：`tests/test_db_ops.py` 的两条按列直接撞（同租户仍撞 /
跨租户两行 / 声明层核对约束**集合**——只测行为挡不住「全局与复合两条同时留着」），
`tests/test_workers_claim.py::test_the_same_dedupe_key_in_two_tenants_is_two_jobs` 走 `enqueue`
证查询侧，`tests/test_migrations.py` 证模型与迁移两侧描述同一套索引。
`NULL` 不参与去重（MySQL 唯一索引容纳多个 NULL）这条**没变**；`utf8mb4_0900_ai_ci` 折叠
大小写也没变（同租户内 `parse-1` 与 `PARSE-1` 是同一个键，实测 `'a'='A'` 为真），所以键只能
由整数 id / 枚举 value 拼，不要拿原始文件名当键。
**真 MySQL 8.4 的执行已于 2026-12-11 复验（前半销账）**：一次性隔离栈（`kbp6-*`）的**空库**上
0001→0002→0003 全部真执行，`alembic check` → `No new upgrade operations detected.`，且
`information_schema` 里两条复合唯一索引逐字就位（`ingest_job.uq_ingest_job_tenant_dedupe_key`
与 `outbox_event.uq_outbox_event_tenant_dedupe_key`，列序都是 `(tenant_id, dedupe_key)`）——
所以 `DROP INDEX` + `ADD CONSTRAINT UNIQUE` 能跑通这件事已不是推理。**仍未证的是后半**：
「有数据的表上重建唯一索引」是否 INPLACE（本轮是空库，锁行为压根没被触发），
见该 revision 的 docstring。

### 领取循环的跨层规矩（`workers/`）

- **要读「库里现在是什么」就必须 `populate_existing=True`。** SQLAlchemy 在 identity map 命中时
  不会用新读到的列值覆盖内存对象（`loading.py:1135-1142` 只在 refresh 路径上强制），而常驻
  worker 的 Session 里几乎一定留着那一行——领取就是它自己写的。`claim_next_jobs` / `renew` /
  `settle._lock_job` / `reclaim_stale` 四处一律 `FOR UPDATE` + `populate_existing`：**锁挡的是
  「别人同时改」，挡不住「别人已经改完」**。少那一处的实测形状是易主后 `renew` 仍返回 True、
  僵尸 worker 能把别人正在跑的行判成自己的终态。
- **一条 job 的原子单位只在 `runner.run_once` 里提交，共两处：领取之后、每条 job 结算之后。**
  其余入口只 `flush`，好让调用方把它们拼进自己的 unit of work（`enqueue` 尤其必须）。由
  `test_only_the_step_driver_opens_a_transaction` 按**数量**钉，配额写成
  `tests/test_workers_claim.py::_TRANSACTION_QUOTA`（runner `(2,1)`、heartbeat `(1,0)`、
  loop `(1,1)`，其余文件 `(0,0)`，且核对表里没有幽灵文件名）——只钉位置挡不住「顺手再加一处
  提交」。**计数走 AST 而不是子串**：这一层的 docstring 成段在讲「唯一的 `session.rollback()`
  调用点」这种话，按文本数会把解释本身数成违规（上一版就是这么红的）。
  领取为什么要单独提交：不提交则 running 与 `attempts` 在 handler 跑完前对谁都不可见，于是
  崩溃型 handler 无限重跑（连接一断服务端回滚，`attempts` 归零，`max_attempts` 形同虚设），
  挂死的行连 `reclaim_stale` 都够不到（它只扫 running）。handler 抛异常时**先 rollback 再
  `fail`**：失败的 flush 把 Session 置成必须回滚态，不回滚直接结算抛 `PendingRollbackError`，
  原始异常一起丢（2026-12-08 实测）。原子单位因此是「一条 job」，不是「一次调用」。
- **心跳是第一个例外，也是刻意开的那个口子**（`workers/heartbeat.py`）：它提交在**另一条连接**
  上，因此上面那句「一条 job 的原子单位」的边界一条都没被触及。直接拿 worker
  手里的 Session 调 `renew` 是**无效形状**：改动停在未提交的事务里，对别的连接与回收器都
  不可见（`test_renewing_on_the_handlers_own_session_stays_invisible` 钉的就是它，别「修好」）。
  有用的心跳必须同时满足**另开连接 + 自己提交 + 与 handler 并行**，所以它是
  `run_once(..., heartbeat_session_factory=...)` 显式打开的**可选**能力（默认关：每拍多占一条
  连接，只有 handler 可能长过租期时才值得）。四条会写错的口径：**每拍一个新 Session**（复用同一条
  会累积未提交状态，一次失败后整条连接作废）；**第一拍立即打**（否则一条早已易主的任务要等满
  间隔才发现）；**丢行即停、失败不停**（续租 `False` 意味着已不是持有者，继续敲库只是噪声，
  而一次瞬时异常不该放弃租约——累计进 `failures` 上限截断）；间隔由 `CLAIM_TIMEOUT_SECONDS // 3`
  算出（不再写第二个 900/300 字面量，且容得下连续丢掉两拍）。
  顺序是硬的：`with` 的退出必须在 `succeed` / `fail` **之前**——结算走阻塞的 `FOR UPDATE` 而
  `renew` 走 `SKIP LOCKED`，两者并发时最后那拍会拿到一个**假**的 `False`（行还是我的，只是正在
  被我自己结算），所以由 AST 用例钉结构而不是靠时序（时序断言在 SQLite 上本就是 flaky 的）。

- **常驻循环的出口只有一个返回值**（`workers/loop.py:run_worker` → `LoopSummary`）。它是
  `while True` 的可测内核，不是入口脚本：不 `import signal/os/sys/logging`、不 `raise SystemExit`、
  不调 `print`，退出码与日志去向归部署侧。六条口径里最容易写反的四条：**一轮只读一次时钟**
  （分两次读，同一轮里就会「按 A 时刻判某行租约已过期，却按 B 时刻给它盖新的 `locked_at`」，
  租期被自己刚写的值抹平且零报错；构造期不探测时钟就是为了让调用次数可数）；
  **回收按节奏不按轮**（启动第一轮必扫——重启最常见的场景就是「上次崩了」；之后每
  `WORKER_RECLAIM_EVERY_SECONDS` 扫一次，比例由用例钉 `* 5 <= CLAIM_TIMEOUT_SECONDS`，
  不留第二个 900 字面量；每轮都扫等于把一条带 filesort 的全表维护动作塞进每条任务的延迟路径）；
  **空转才睡轮询、有活立刻进下一轮**（写成每轮都睡，一次导入 5000 条要 5000 x 间隔才排空，
  吞吐被一个与负载无关的常数钉死；睡之前还要确认「还有下一轮」，因为被 stop 打断是常驻进程
  最常见的退出方式，每次白等一个间隔就是 shutdown 的延迟上界）；
  **`AppError` 不算基础设施故障**（`LeaseLostError` 穿过 `run_once` 是常规竞争结果，计入故障预算
  会让长任务密集的队列把 worker 判死重启）——但两类失败**都必须先回滚**（`_discard` 是整层唯一的
  `session.rollback()` 调用点）：`run_once` 让 `AppError` 原样穿出，handler 半途的写入还挂在事务里，
  不回滚就会在下一轮的 claim 里被 flush 出去，**我们替别人正在跑的那一行改写了持有者**；
  不滚则一次失败的 flush 把 Session 标成待回滚，下一轮每条语句抛 `PendingRollbackError`，
  「一次抖动」变成「这台 worker 从此废掉」。故障预算数的是**连续**失败，一次跑成的轮次清零它。
  `handlers={}` 在构造期就拒：那不是「什么都不干」而是**永远空转且看起来健康**
  （`run_once` 的 `kinds` 取键集，队列全在 pending 里烂掉而进程安静）。
  它在 SQLite + 注入时钟上证的是**顺序语义**（节奏、各类计数、回滚、退出原因）；
  「两个常驻 worker 并跑会不会互相抢行、抢输的一方是不是只算易主」不在 `make test` 证明范围内，
  与并发领取同属 `tests/test_workers_claim_mysql.py`（受环境变量门控，见下一段）。
  循环与心跳是互相成就的两侧：只有常驻循环才让「一条 job 的心跳」有意义，而上面那条
  「挂了不再由租约兜底」的取舍也只有在常驻进程里才成立。

### 结算有三条通道，`rejected` 与 `failed` 不许互相顶替（`workers/settle.py`）

`succeed` / `fail` / `abandon` 共用同一对闸（`_lock_job` 的 `FOR UPDATE` + `populate_existing`
与 `_require_holder`）与同一个出口快照（`JobSettlement`）——**不开第二条租约判定路径**，多一处
自己判持有者就多一处判错的自由。三者的差别只有落点与两个「不写」：

- `fail` 看 `attempts >= max_attempts`：未到就退回 pending（清持有者、写 `next_run_after`），
  到了落 `failed`（写 `finished_at`，**保留** `run_after` 那个历史值）。
- `abandon` **不看计数**：落 `rejected` + `finished_at` + `last_error`，不写也不清 `run_after`。
  终态上给一个「下次可跑时间」是假承诺，而旧值作为留痕保留——与 `fail` 落终态那一支同一条取舍，
  不是第三种清理策略。`attempts` 保持真值（判死不篡改「这条被跑过几次」）。
- 三条都不碰 `DocumentVersion.status`：作业与版本是两个主体的状态，联动要一个新的降级码
  （见下「未收口」）。

**判据住在错误类上，不在 `http_status` 上**（`core/errors.py:PermanentFailureError` ⇒
`AppError.is_permanent`，`runner._is_permanent` 只读它）。写 `exc.http_status == 409` 是最省事
也最错的捷径：409 里大多数是两侧读到不一致（`LeaseLostError` / `JobStateError` /
`VectorWriteStateError`），退避重跑正是解法；而 413/415/422 里藏着永久项。反向哨兵由
`tests/test_core_error_permanence.py` 钉——它按 `pkgutil` 全量导入后核对**闭合集合**（当前恰好
8 条：`parsing` 六条 + `ChunkUnstorableError` / `ChunkNotIndexableError`），并逐类点名
`ConflictError` 等**不许**永久（基类挂上标记会让所有 409 一起判死）。新增永久成员必须同时改
那份名单，等于逼作者在门禁上留一句「为什么重跑不会改变结果」。

默认值必须是「再试一次」：裸 `Exception` / `ValueError`（我方 bug，规矩 21）/ `SQLAlchemyError`
（可能瞬时）都不是 `AppError`，一律走 `fail`。判反的代价是一条数据永久出不来。
`workers/handlers.py` 那三个 handler 抛的 409 因此**刻意不接**这条通道：「文档 N 没有物化主体」
等的是 `dispatch_acl_change` 补行，是自愈合投影，判死等于把它变成工单。走这条通道的只有 PARSE
从上游带出来的解析族错误（见下「PARSE 只写内容列」第 5 条），而且只有解析那一半——存储侧的摘要
不符不带永久标记，判反的代价是「桶抖一下就永久判死一篇文档」。

**未收口（2026-12-12 写下来，别当成已验）**：`rejected` 与 `DocumentVersion` 的联动没做——判死后
版本停在 `parsing`，要落一列降级码才能对外说清「这一版为什么没有索引」；`RawIntegrityError` /
`IrIntegrityError` 未纳入永久族，得先拆「对象不存在」与「摘要不符」两类（不拆就会互相顶替，
规矩 10）；判死后重传同一文件仍是去重命中（`job_id=None` 且那一行是死的），出口是后台用
`attempt + 1` 键重排，而那个端点今天不存在。**整条通道只有替身级读数**（SQLite 文件库），
`rejected` 这个 ENUM 值在真 MySQL 8.4 上从未落过一次。

**心跳的可证边界（2026-12-08 本机探针实测，不是推断）**：文件库 SQLite（`sqlite:///…`）是
QueuePool，同线程两个 `Session(engine)` 拿到**不同物理连接**，跨线程 `renew` + `commit` 后主
Session（expire 后）与第三条连接都读得到新 `locked_at`——所以「独立连接 + 提交即可见」在 SQLite
上就证得了。反过来内存库（`db_session` 的 `sqlite://`）是 SingletonThreadPool：同线程共用一条
连接（心跳那次 commit 会顺手提交调用方的工作），另一条线程拿到的是**空库**
（`no such table: ingest_job`），因此 Session 工厂**必须由调用方注入**，不能从
`session.get_bind()` 自己造。「handler 正在写时心跳照常续租」SQLite **结构上**给不出：库级写锁下
实测等满 busy timeout（5.22 秒）后报 `database is locked`，只有 InnoDB 的行锁 + MVCC 才成立——
那三条在 `tests/test_workers_claim_mysql.py` 第 3 节，**2026-12-11 已带凭据真跑**（隔离栈上的
MySQL 8.4，`RUN_INTEGRATION=1` 全文件 **15 passed**），所以口径从「待复验」换成
「真库上并行续租成立，但它证的是**两条真连接**（`poolclass=NullPool`）而不是两个常驻进程」——
两个 `python -m kb.processes.worker` 并跑时交叠的不止领取（还有信号处理、心跳线程、`run_once`
的两处提交），那件事本文件不主张，今天仍是「SQLite 替身级证了语义，真多进程未证」。

两个**接受的取舍**：开心跳后「handler 挂死但进程还活着」不再由租约兜底（心跳一直续，上界挪到
handler 自己的 deadline——没有超时就没有心跳的意义）；两个时钟写同一列 `locked_at`（runner 注入的
`now` 与心跳的 `utc_now`），于是 `renew` 的**时钟方向**从纸面隐患变成活隐患：注入时间超前于墙上
时钟时，续租会把 `locked_at` **往回**推，租约反而提前到期。后者尚未加守卫。

### PARSE 只写内容列，不推状态（`workers/handlers.py:build_parse_handler`）

导入链路上第一个会读对象存储、也把结果写回 MySQL 的 handler。六条口径，前四条是「接错了也不会红」
的形状，后两条是这层与结算/心跳分工的落点：

1. **不新增 `PARSED` 档位，也不推状态。** `VersionStatus` 只有六档，`TRANSITIONS[PARSE]` 的出口集
   只有 PARSING（自环）——「这一版解析完了」的唯一证据是 `ir_object_key` 非空。状态列与内容列不许
   有两个真值源：多一档会让 CHUNK 的入口集多一种读法，并把「解析完但 IR 对象丢了」变成状态上看不
   出来的事。已认的有损代价：后台读 `PARSING` 分不出「还没解析」与「解析完等着分块」，与 CHUNK 出口
   共用 `INDEXING` 是同一族（分辨要加列）。写这条 handler 时最容易顺手做的事（"解析完了就推一档"）
   正是被裁决掉的那个，`SET` 子句里出现 `status` 由用例直接判红。
2. **顺序是硬的：判档 → 取坐标 → 读字节。** 反过来排的代价不是风格而是钱与延迟：每次误排先烧一趟
   50 MiB 下载。`tests/test_workers_parse.py::test_a_version_beyond_this_hop_is_refused_without_reading_bytes`
   断的是 `storage.names() == []`（一次存储调用都不发）。
3. **两处窄读 + `cast(..., String())`**（version 与 document），绝不加载实体。`document_version.status` /
   `document.status` 都是 `enum_column`，整实体读让枚举外的脏值在**行加载期**抛裸 `LookupError`
   （规矩 11），而 `core/errors.py` 只映射 `AppError`。脏值走 409 且 `reason="unrecognized_status"`，
   不许落到 `VersionStatus(...)` 的 `ValueError`（那是我方 bug 的形状）也不许落到 `require_entry`
   （那条会把脏值当成一个档来报「不能在此开始」）。document 只取位置四列 + `mime_type`；位置列**空串
   与纯空白算缺**（只判 `is None` 挡不住 `object_key=""`，走到桶侧报「对象不存在」，指不回坐标从没落住）。
4. **一条 UPDATE 写完七列，然后回读判定**（规矩 12）：`parser / parser_version / ir_bucket /
   ir_object_key / ir_sha256 / ir_size_bytes / content_sha256`。拆成两条就把「七列同批落住」变成两个
   原子单位，中间失败留下的「有 key 没摘要」那行会被 `load_ir` 报成「IR 数据坏了」，而真正的成因
   （写了一半）查不出来。谓词带 `tenant_id`（规矩 14）+ 状态入口集，状态那一半用 `type_coerce` 而不是
   `cast`——要的是「别套 Enum 结果处理器」，不是「让数据库做一次类型转换」，定案出处
   `indexing/chunks.py:_require_readable_enums`。回读的两条否决分列且**不合并**：`status_advanced`
   （开始时该写、落下时不该）与 `ir_not_ours`（指纹没被我们占住，含「UPDATE 零匹配」与「匹配上又被
   别处改写」两种成因）——顶替成一个码就看不出该查排队侧还是查并发推进的那一头。落到 SQL 的 SET 是
   **八列**：`TimestampMixin` 的 `onupdate` 顺带带 `updated_at`，测试把它单列出来（否则「顺手多写一列」
   这个变异与它分不清）。
5. **不取 `FOR UPDATE`，这是决定不是遗漏。** 规矩 15 的默认动作是锁，这一跳刻意不锁：解析横跨对象
   存储的一读一写（几百毫秒到秒级），持行锁会让同一版本的别的 job 全部排队等一次网络往返。正确性由
   三件东西顶：租约（非持有者结算时 `succeed` 抛 `LeaseLostError` ⇒ 整事务回滚）、UPDATE 的 status
   谓词、写完回读。永久失败判据只从上游错误带过来——`parsing` 六条（`is_permanent`）走 `abandon`
   落 `rejected`，而 `RawIntegrityError`（桶里那坨字节与库里摘要不符）**不带**标记：它分不清「对象
   被误删」与「桶抖了一下」，判反的代价是永久判死一篇本来能读的文档（该拆的那一类已记在下节未收口）。
6. **留痕走注入的 `on_drift`，两族不互相顶替、也不 early-return**：重解析痕带
   `vectors_reusable`（判据是 `content_sha256` 而不是 `ir_sha256`——只换解析器而正文没变时旧向量仍然
   对，口径出处 `storage/ir_store.py` 文件头），告警痕带 `warning_codes`（`code.value` 元组）。
   两族可以同时成立。回显的是解析器标识与一个布尔，不是两条 64 位十六进制指纹——`on_drift` 的去向
   通常是日志，那串对读日志的人没有信息量。本模块不 `import logging`。

**并发那一维在 SQLite 上只有两个可用的杠杆，都用了，都不能读成「并发已验」。** 「写时带 status
谓词挡覆盖」断的是**语句形状**（WHERE 里出现状态列 + ` IN (` + `tenant_id`，绑定参数里出现入口集
那几档）；两条回读否决用 `moved_under_the_write` 在 **同一连接、同一事务**里把行改成别的样子——
窗口位置是真的（UPDATE 与回读之间），来源不是。库级写锁让「第二条连接在 handler 跑期间提交」结构上
跑不起来（实测等满 busy timeout 报 `database is locked`，同上面心跳那一段）。真 MySQL 上「谓词实际
挡住哪几档」「别的事务能否落进这个窗口」都还没拿到读数。

11 发变异（2026-12-12 本机，clean `__pycache__` 下逐发单点改动后跑 `tests/test_workers_parse.py`
46 条）**全部被杀，零存活**：摘 status 谓词 → 1 红；摘 tenant 谓词 → 1 红；两条摘要互换 → 19 红；
窄读去 `cast` → 1 红（红话正是 `sqltypes.py` 那句裸 `LookupError`，M3 是这条口径最硬的存在证明）；
摘入口判定 → 3 红；`.values` 里顺手推 status → 20 红；摘回读两条否决 → 2 红（各一条，一一对应）；
位置列只判 None → 6 红（空白参数化那六条）；摘重解析痕 → 2 红；少写 `ir_bucket` → 4 红；判档挪到
读字节之后 → 5 红。**最后两发的红话值得留意**：`ir_bucket` 少写那列同时让桶名注入与摘要对账三条
跟着红——说明那几族用例其实是从「桶名与指纹自洽」这一个前提推的，拆不出更细的排查方向。

`handlers.py` 因此涨到 695 行（house 建议 200–400，上限 800）。**下一个 handler（步 H 的 CHUNK）
落地时该拆**：拆的缝已经清楚——`build_*` 三个入口一份、PARSE 的私有件一份、EMBED/ACL 的私有件一份。
今天不拆是因为共享件（`_require_id` / `_resolve_document`）与事务配额表都按这个文件名钉着，拆早了
两头都要返工。
