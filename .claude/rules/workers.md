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
  不会用新读到的列值覆盖内存对象（上游 `sqlalchemy/orm/loading.py:1135-1142` 只在 refresh 路径上强制），而常驻
  worker 的 Session 里几乎一定留着那一行——领取就是它自己写的。`claim_next_jobs` / `renew` /
  `settle._lock_job` / `reclaim_stale` 四处一律 `FOR UPDATE` + `populate_existing`：**锁挡的是
  「别人同时改」，挡不住「别人已经改完」**。少那一处的实测形状是易主后 `renew` 仍返回 True、
  僵尸 worker 能把别人正在跑的行判成自己的终态。
  **`settle.discard_pending` 的候选窄读是这个形状里的例外，别照抄上面那句**（2026-12-14 步 AC 加）：
  它 `FOR UPDATE` 而**不带 `populate_existing`**——`select(IngestJob.id)` 只取主键，不碰 identity
  map，所以那半句「内存值不被覆盖」在这里无从发生；补上它只是给一个不存在的对象加提示。
  它是 `settle.py` 里第五处 `FOR UPDATE`，也是唯一「锁读主键 → UPDATE → 回读判数」而不是
  「锁读实体 → 判持有者」的那一处。**它的锁今天只有源码级证据、没有行为级证据**：2026-12-15
  变异复验量到摘掉 `with_for_update()` 后真库那一格仍绿，因为紧跟的 UPDATE 自己在同一批行上
  取 X 锁——**同一笔未提交事务里「读时锁」与「写时锁」从库外不可区分**。要分出两者得让第二个
  写者插进「候选读与 UPDATE 之间」，本轮裁决不做。所以钉它的是 AST 闸
  `test_the_candidate_read_is_locked_in_the_source`，别把那条真库用例读成它的证据。
- **并发的 worker「空手一轮」是合法结果，库里此刻仍有 pending 也不例外**（2026-12-14 步 T，
  `tests/test_worker_processes_mysql.py` + 四支一次性探针，`docs/progress/p6-round4.md` 读数之一）。
  机制不在谓词上：优化器一旦选**聚簇索引全扫**，队头那条 `FOR UPDATE` 就把**扫过的每一行**（外加
  supremum）都锁住——`performance_schema.data_locks` 直接数到 `RECORD/X@PRIMARY ×11`（10 行 + 1），
  于是并发的 `SKIP LOCKED` 返回 0 行。**首次归因给了 `kind IN (...)` 让计划降级，那是错的**：
  不带 `kinds` 的对照同样复现，且悬崖随「被锁行占表的比例」非单调移动（pool=8 A 锁 4 → 0 手，
  A 锁 6 → 20/20 手）。代价只有一个白睡的 `WORKER_IDLE_POLL_SECONDS` 加一次 `--max-rounds` 预算，
  **不丢作业、不重复领取**（2026-12-18 就地补正：这句只对**作业侧**成立；空手那一支挂着事务去睡
  会把受理端点的 INSERT 挡到锁超时，修法见本节下面那条「空手一轮在决定睡不睡之前先交出事务」）。
  **读它的人别顺手改 `claim_next_jobs`**（加索引提示或改谓词会牵动
  「该重试的不重试」那一族分区，治不治是独立一轮的裁决）。
  三条含义：写并发用例**不许断 `claimed == 进程数 × 轮数`**（首版就是这么错的）；要断只断闭合等式
  `未领行数 == 池子余量 + 空手轮数`（把日志侧与库侧扣在一起，任一侧说谎就不成立）；几十行的队列
  正好落在「全扫比走索引便宜」那个成本区间，所以常驻 worker 一天中大部分时间在悬崖附近，
  **不要按「有 pending 就该领到」写运维告警**。
- **回收后的退避挂在「回收时刻」而非领取时刻**（2026-12-14 同批读数）：`reclaim_stale` 写
  `run_after = next_run_after(回收时刻, attempts)`，实测一条死行读回来是 `locked_at + 906s`
  （900 租期 + 5 退避）。所以**一条 job 的总不可用时长≈一整个租期再加退避**，不是「回收即领得到」——
  按后者写用例会假红（这一步就是这么撞上的）。同批还钉住**回收不吃 `attempts` 预算**
  （死行 `attempts` 仍是 1，涨数的是**领取**），这是 `settle.py` 那句话的第一次真库两侧对照。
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
  会让长任务密集的队列把 worker 判死重启）——但两类失败**都必须先回滚**（`_end_round_transaction`
  是整层唯一的 `session.rollback()` 调用点，2026-12-18 由 `_discard` 改名——原名只讲「丢掉半途的写入」，
  讲不出第三支意图）：`run_once` 让 `AppError` 原样穿出，handler 半途的写入还挂在事务里，
  不回滚就会在下一轮的 claim 里被 flush 出去，**我们替别人正在跑的那一行改写了持有者**；
  不滚则一次失败的 flush 把 Session 标成待回滚，下一轮每条语句抛 `PendingRollbackError`，
  「一次抖动」变成「这台 worker 从此废掉」。故障预算数的是**连续**失败，一次跑成的轮次清零它。
  `handlers={}` 在构造期就拒：那不是「什么都不干」而是**永远空转且看起来健康**
  （`run_once` 的 `kinds` 取键集，队列全在 pending 里烂掉而进程安静）。
  它在 SQLite + 注入时钟上证的是**顺序语义**（节奏、各类计数、回滚、退出原因）；
  「两个常驻 worker 并跑会不会互相抢行、抢输的一方是不是只算易主」不在 `make test` 证明范围内。
  后半句（**抢输那一方记的是 `aborted` 还是 `reclaimed`**）今天仍只有替身级——真进程那一批里
  易主没发生（`aborted=0 / reclaimed=0`，因为领取不相交）；`exit_code_for` **按设计不读
  `aborted`**（`worker.py`），所以这一格只能从 `worker_stopped` 那行 JSON 的计数读，别拿退码
  当证据。前半句已于 2026-12-14（步 T）跨到真进程，量具分工见下文「心跳的可证边界」那一节末尾。
  循环与心跳是互相成就的两侧：只有常驻循环才让「一条 job 的心跳」有意义，而上面那条
  「挂了不再由租约兜底」的取舍也只有在常驻进程里才成立。
- **空手一轮在决定睡不睡之前先交出事务**（`loop.py` 的 `_end_round_transaction` 第三个调用方，
  2026-12-18 由上传失败的现场逼出来）。上面「候选读的那把锁」那条把机制记全了（空扫照样锁到
  supremum），**但把代价记小了**：那句「代价只有一个白睡的 `WORKER_IDLE_POLL_SECONDS`」只对
  **作业侧**成立，对**写侧**不成立——睡满一个间隔期间，受理端点的 `INSERT INTO ingest_job`
  要付插入意向锁与那把锁的冲突，等满 `innodb_lock_wait_timeout` 后以 1205 冒 500。现场读数：
  15 发上传里 3 回 500、5 发 `request_failed` 全带 1205，**间歇而非必现**（只有恰好撞进空转
  睡眠的那一发才挡）。SQLite 没有间隙锁，所以这一族在替身级整族不可见。
  三支共用**同一个**回滚调用点而配额 `(1, 1)` 不涨——数的是调用点个数不是分支个数，
  抬到 2 等于允许「顺手提交前先回滚」（锚：`test_only_the_step_driver_opens_a_transaction`，
  X3/X4 两发变异各拿到一种红）。锚另两条：替身级
  `test_an_idle_round_hands_the_transaction_back_before_sleeping`（sleeper 里读
  `session.in_transaction()`，钉「睡的那一刻手上没有事务」）、真库
  `tests/test_worker_idle_lock_mysql.py` 三发（机制 / 产品 / 连带——第三发
  `test_the_reclaim_commit_survives_the_idle_rollbacks` 证明空手的 rollback 不许吃掉
  `reclaim_stale` 已提交的 `running → pending`）。
  **顺序也是被测对象**：把交出事务挪到 `sleeper(poll)` 之后不崩、不抛、只是挡满一个间隔，
  替身级那一发照样红（读的是布尔），真库那一发才区分「挡多久」——两档不互为见证。
  仍未验：busy 那一支（有活时不睡）会不会饿死 INSERT 没有读数；生产 50 秒超时下的用户等待时长
  本机未量（量具把探针连接的超时钉成 2 秒）；锁的**模式**没有直读到（本账号读
  `performance_schema.data_locks` 拿 1142），所以只主张「挡住 / 没挡住」。

### 结算有四条通道，`rejected` 与 `failed` 不许互相顶替（`workers/settle.py`）

`succeed` / `fail` / `abandon` 共用同一对闸（`_lock_job` 的 `FOR UPDATE` + `populate_existing`
与 `_require_holder`）与同一个出口快照（`JobSettlement`）——**不开第二条租约判定路径**，多一处
自己判持有者就多一处判错的自由。三者的差别只有落点与两个「不写」：

- `fail` 看 `attempts >= max_attempts`：未到就退回 pending（清持有者、写 `next_run_after`），
  到了落 `failed`（写 `finished_at`，**保留** `run_after` 那个历史值）。
- `abandon` **不看计数**：落 `rejected` + `finished_at` + `last_error`，不写也不清 `run_after`。
  终态上给一个「下次可跑时间」是假承诺，而旧值作为留痕保留——与 `fail` 落终态那一支同一条取舍，
  不是第三种清理策略。`attempts` 保持真值（判死不篡改「这条被跑过几次」）。
  **`last_error` 的逐字形状是「异常类名: 消息 detail={…}」**（`runner._failure_text`），
  里面**没有 `AppError.code`**（2026-12-13 从真 MySQL 读回的两行就是证据：
  `ParseFailedError: DOCX 打开失败 detail={'type': 'BadZipFile', …}`）。后果要说白：
  **运维按 `parse_failed` / `chunk_nothing_to_index` grep 这一列是搜不到的**，能搜的是类名。
  与上一条「`last_error` 会截文案而码是稳定的」合起来读——码稳定，但它今天不落在这列里。
  这不是判据写错，是一条已知缺口：补它要动 `_failure_text`，属留痕口径变更（规矩 10 的族），
  不在步 L 的 A 族范围里。
- **`discard_pending` 是第四枚，但它不是 worker 通道**（2026-12-14 步 AC 落，服务
  `DELETE /v1/documents/{document_id}`）。三条差别只在落点与两个「不写」，**它连共用的那对闸都不走**：
  无 `job_id`、无持有者判定（没有 `_require_holder` 这一环）、**调用方不是 runner 而是 HTTP**。
  它按 `(tenant_id, document_id, kind ∈ 白名单, status = PENDING)` 批量判死，落 `rejected` +
  `finished_at` + `last_error`，`attempts` 不动（没跑过就是 0），只 flush 不提交。
  四件写错不红的，逐条有用例（`tests/test_workers_discard.py` 29 发）：
  **候选键必须是 `document_id` 而不是 `version_id`**——`ACL_RECOMPUTE` 由 `dispatch_acl_change`
  排点时把 `version_id` 恒置 NULL（权限变更挂在文档上，不在某一个版本上），按版本键扫会
  **静默漏掉它**（谓词不匹配 ⇒ 零行命中，回执仍然回「冻结了 N 条」，N 少一个）；
  于是键的选择与白名单互为前提，两处各有守卫，**别顺手把它们收成「按版本清」**；
  **回读判数而不是信 rowcount**（规矩 12，与上面 `abandon` 同一族——幂等重放两侧都是 0；
  注意那句「MySQL 报改变数、SQLite 报匹配数」的归因已于 2026-12-16 步 C' 撤掉，
  经本仓通路两侧都报匹配数，现由规矩 12 自己带着）；**`last_error` 前缀是 `document_deleted:`，
  刻意不带 worker 那侧的形状**——同一列上两支必须分得开（规矩 10），worker 侧是
  `JobDocumentDeletedError: … detail={…}`，运维据此知道该查排点还是查持有者；
  **候选窄读带 `FOR UPDATE`**，但它的杀者不是行为用例：2026-12-15 变异复验量到摘掉它
  **真库那格照样绿**（紧跟的 UPDATE 自己在同一批行上取 X 锁，事务内不可区分），
  所以这一句只能由 AST 闸 `test_the_candidate_read_is_locked_in_the_source` 钉。
  **别拿「真库第 4 格绿」读成「那句锁有行为证据」**——它与 `removal.py` 的锁序归因同批收窄。
  **两遍谓词的分工有量了**（2026-12-15 步 AD，`docs/progress/p6-round5.md` 的变异表）：
  摘**候选 SELECT 侧**的 `status == PENDING` ⇒ `test_workers_discard.py` **7 failed**（五种终态
  参数化那一发在内）；摘**UPDATE 侧**同一条件 ⇒ **只 1 failed**，且那是 SQL 形状断言不是行为用例。
  所以 docstring 那句「第二遍是安全网」是**真的弱**——它今天只由形状作证，「候选读与 UPDATE 之间
  被别处领走」这一支在两档都没量到（同上一段 AC-M1 那族）。别把两遍读成互为备份的等价闸门。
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

- 真子进程（`tests/test_worker_processes_mysql.py`，scratch 库 `kb_p6r4`，4 passed）走生产入口
  `python -m kb.processes.worker`，量的是**只有进程边界才有的那三样**：信号只在主线程装
  （`processes/worker.py`，所以同进程并跑拿不到 SIGTERM 那个形状）、`main(argv)` 的装配根、
  退码。三进程共队 24 条 claimed 16 / 空手 2 / 未领 8，闭合在「未领 == 余量 + 空手」那条等式上，
  且 `sum(attempts) == 领取数 == 被领过的行数` ⇒ **没有一条 job 被领过两次**，这是替身级与双连接
  都给不出的那句话的第一次读数。
- 心跳那一格**改档到进程内**（`tests/test_worker_lease_mysql.py`，4 passed），理由是硬的：
  间隔 = `CLAIM_TIMEOUT_SECONDS // 3` = **300 秒墙上时钟**，而 `main(argv)` 只透传 `--heartbeat`
  开关、**没有任何间隔/时钟缝**（`worker.py`）⇒ 子进程里要看见第二拍就得真睡五分钟。
  **本轮不为读数加运维旋钮**（给测试开生产旗标是拿产品面换读数）。所以
  「**真进程里**心跳线程把 `locked_at` 推前」这一格**仍未证**，指名属第五轮，
  前提是先给 `main(argv)` 一个间隔缝——那是产品旋钮，得单独裁。
  进程内那一份证到的是：双持有者各 5 拍、`failures=0`、`lost=false`，且**续租的 UPDATE 只打在
  `job_id` 那一行**（handler 正在写的另一行逐字停在领取那一刻）；同一行上非持有者那一拍
  `renewals=0 / lost=true / failures=[]` 且四列不动。两把时钟混写同一列的用法在这里有反例：
  注入时钟 claim + 墙上时钟 renew 会让每一拍都 `ValueError`，于是「两个心跳互不踩」退化成
  「一拍都没打成」而 `lost is False` **照样绿**——所以同一 job 的 claim / reclaim / renew
  必须共用一把时钟，只有第四格故意混（见下）。

两个**接受的取舍**（2026-12-14 各自拿到真库读数，口径按读数收窄）：

1. 开心跳后「handler 挂死但进程还活着」不再由租约兜底（心跳一直续，上界挪到 handler 自己的
   deadline——没有超时就没有心跳的意义）。同一条取舍反过来在第四格看得见：`run_once(now=未来)`
   时 `locked_at` 停在超前那一刻，**回收器按 `locked_at < cutoff` 永远追不上它**。
2. 两个时钟写同一列 `locked_at`（runner 注入的 `now` 与心跳的 `utc_now`）。**原话「续租会把
   `locked_at` 往回推，租约反而提前到期」已于 2026-12-08 之后被守卫改掉，本文件的这句是过时的**：
   `claim.renew` 现在有 `_require_clock_moves_forward`（定义在 `workers/claim.py`，只有 `renew` 调它——同文件那句「领取那一步不判——它建立的正是基准」就是理由），往回拨**抛
   `ValueError` 而不是写进去**。实测形状（`test_worker_lease_mysql.py` 第四格）：账目是
   `renewals=0`、`failures` **恰好 1 条**（一拍之后不再敲库）、`lost=false`（不冒充易主）、
   `stopped=true`、结算仍 `succeeded`。所以残留的隐患不是「租约被提前到期」而是
   **「租约永不到期 + 不再续租」**——`heartbeat.py` 的三态分诊把 `ValueError` 族判成永久，
   于是那一拍之后没人再推 `locked_at`。改这条要动的是分诊表，别顺手把守卫摘掉。

### 入口墓碑判定：Lite 结构上杀不掉它，别把「串链没红」读成用例没牙（2026-12-15 步 AD）

四跳入口共用的 `require_document_alive`（`workers/handlers.py`）被 2026-12-15 的变异复验摘掉后，
**`tests/test_documents_flow.py`（Lite 串链档）3 passed 全存活**，`test_workers_parse.py` 55 条也全绿，
杀它的只有 `tests/test_workers_tombstone.py` 两发（AST 形状闸 + 行为各一发）。原因不是漏判而是
**Lite 的墓碑落点在入口判定之后**：Lite 档把删除钉在 IR 落桶那一刻，等到 handler 起跑时文档已死，
摘不摘那句判定，结果都是同一支 `rejected`。同理，串链两档各有一件**只有它证得了**的事——

- Lite 档（`tests/test_documents_flow.py`，判据的建档处）证 `discard_pending` 内部谓词与排点：
  AD-M3（断排下游）3 failed、AD-M5（换错白名单）2 failed 都在它身上红。
- 真栈档（`tests/test_documents_flow_server.py`）证「running 行不被 HTTP 侧改写」：
  Lite 上 `FOR UPDATE` 是 no-op，那一格分不出「谓词挡住了」与「压根没判」。
- **两档的冻结时点 (b) 故意不同形**（真栈把墓碑改挂在 runner 委托 handler 之前，绕开步 V 那族
  外键父锁的等待窗口），所以 `jobs_rejected` 是 2 还是 1 是**档位属性不是回归**。
  照抄另一档的序或计数，就是把量具的差别读成产品的差别。

### PARSE 只写内容列，不推状态（`workers/hop_parse.py:build_parse_handler`）

导入链路上第一个会读对象存储、也把结果写回 MySQL 的 handler。六条口径，前四条是「接错了也不会红」
的形状，后两条是这层与结算/心跳分工的落点：

1. **不新增 `PARSED` 档位，也不推状态。** `VersionStatus` 只有六档，`TRANSITIONS[PARSE]` 的出口集
   只有 PARSING（自环）——「这一版解析完了」的唯一证据是 `ir_object_key` 非空。状态列与内容列不许
   有两个真值源：多一档会让 CHUNK 的入口集多一种读法，并把「解析完但 IR 对象丢了」变成状态上看不
   出来的事。已认的有损代价：后台读 `PARSING` 分不出「还没解析」与「解析完等着分块」，与 CHUNK 出口
   共用 `INDEXING` 是同一族（分辨要加列）——**两侧现在都落了**，CHUNK 那一侧的账见下一节第 2 条。
   写这条 handler 时最容易顺手做的事（"解析完了就推一档"）
   正是被裁决掉的那个，`SET` 子句里出现 `status` 由用例直接判红。
2. **顺序是硬的：判档 → 取坐标 → 读字节。** 反过来排的代价不是风格而是钱与延迟：每次误排先烧一趟
   50 MiB 下载。`tests/test_workers_parse.py::test_a_version_beyond_this_hop_is_refused_without_reading_bytes`
   断的是 `storage.names() == []`（一次存储调用都不发）。
3. **两处窄读 + `cast(..., String())`**（version 与 document），绝不加载实体。`document_version.status` /
   `document.status` 都是 `enum_column`，整实体读让枚举外的脏值在**行加载期**就出事（规矩 11，
   2026-12-14 起那一支分方言：SQLite 抛裸 `LookupError` 而 `core/errors.py` 只映射 `AppError` ⇒ 500，
   真 MySQL 静默折成空串 ⇒ 零报错且它不等于任何一档）。脏值走 409 且 `reason="unrecognized_status"`，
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

### CHUNK 推一档、排下一跳，并把块写成不可见（`workers/hop_chunk.py:build_chunk_handler`）

导入链路上第一个**排下一跳**的 handler，也是第一个「既读对象存储又写业务表」的（PARSE 写的是
version 的列，CHUNK 写的是 `chunk` 表的行）。链路上半截「谁写哪一列」的形状在这里第一次变成可执行的
东西，所以它的口径比 PARSE 更像契约——下面每条都对应 `tests/test_workers_chunk.py` 的一族用例。

1. **出口只有一档，就只写那一档，且先 `authorize` 再写。** `TRANSITIONS[CHUNK]` 的入口集是三档
   （`parsing / indexing / failed`，实测值取自 `entry_states(StatusWriter.CHUNK)`），出口集只有
   INDEXING，所以状态那条 UPDATE 的 SET 除 ORM 自动的 `updated_at` 只能有 `status`。写之前先
   `authorize(StatusWriter.CHUNK, before, INDEXING)`：判据住在 `services/ingest/states.py`，handler
   不复制一张迁移表，而**表改了 handler 没跟上时要炸成显式 bug**，不是静默写错档（变异「推档目标改
   `READY`」一次红 26 条，正是这条断言在起作用）。`require_entry` 与 `authorize` 不许合：前者挡
   **数据**的形状（409，可重放），后者挡**代码**的形状（`ValueError` → 500，是我方 bug）。
2. **`is_active=False` 是裁决，不是遗漏，而它的代价要有配对。** 块落住不等于可检索——可见性由 EMBED
   的 MySQL 侧结算整版翻（`services/indexing/vectorize.py` 口径 6），写块时就放行会让半版正文进检索。
   `Chunk.is_active` 的**列默认值是 True**，所以「忘了传」在这一列上没有形状，必须显式给。代价：一次
   CHUNK 重放会把已放行的行收回不可见（`chunks.py:_refresh_kept` 让行的可见性跟 target 走）；自愈靠
   同一次运行重排的 EMBED。**「收回」与「一定重排」必须钉在同一条用例里**（
   `test_a_replay_after_settlement_requeues_the_next_hop`），分开各自都成立、合起来才是不变式。
   这条与 `PARSING` 那处是同一族已认的有损项：`VersionStatus` 没有 `CHUNKING` 档，CHUNK 与 EMBED 共用
   `INDEXING`，后台读到这一档分不清「块写完了等向量」与「向量算到一半」——**两侧现在都落了**，
   账目在 `.claude/rules/ingest.md` 与 `services/ingest/states.py:TRANSITIONS`。
3. **桶名取自 version 行，与 PARSE 相反是有道理的。** `document` 侧没有 bucket 列（只有 `object_key`），
   PARSE 只能信注入；IR 的四个坐标（`ir_bucket / ir_object_key / ir_sha256 / ir_size_bytes`）都在
   `document_version` 上，缺任何一个报 409 而不是让桶侧报「对象不存在」——后者看的人以为 IR 被删了，
   实际是坐标从来没落住（空串与纯空白算缺，同一族理由见 PARSE 第 3 条）。`ir_size_bytes` 不能省：
   `load_ir` 的顺序是「先比长度、再比摘要」，没长度就读回一截被截断的 JSON，那一截**可能**刚好解得出
   一个缺节点的计划（`from_json_bytes` 只验结构）。**不重抄 `IrLocation.__post_init__` 的摘要格式校验**
   ——同一形状的判据写两处迟早只改一处（`services/ingest/keys.py` 的口径），代价是那条抛裸
   `ValueError`（→ 500 形状），已记在下面未收口。
4. **两条 UPDATE 各占一列，断言按「谁写这列」筛语句而不是按下标。** `chunk_count` 归
   `write_chunks` 回填（谓词只有 id + tenant，**不带 status 谓词**），`status` 归本跳（带入口集）。
   两条的先后是实现自由度，所以按 SET 列名解析语句；本步数的是「恰两条、`chunk_count` 是其中第二条」。
   回填那一条此前**信 rowcount**（违 CLAUDE.md 规矩 12），2026-12-12 改成回读比数 + 两支不互顶的
   reason（`version_missing` / `count_not_written`）——不修它，上面那句断言断的是一个已知会误判的形状。
5. **空计划判死，且闸住在 hop 而不是 `write_chunks`。** `ChunkNothingToIndexError`
   （`chunk_nothing_to_index`，422，**带** `is_permanent`）是永久族新增的第三个入库层成员，与
   `ChunkUnstorableError` 是**同族不同门**：那一条说「切出来了但装不进列」（处置：拆块或改配置），
   这一条说「根本没有东西可切」（处置：回头看内容本身，整篇只有标题 / 只有无 caption 的图片占位）。
   合成一个码，运维看到它时不知道手该往哪边动（规矩 10）。判永久失败的理由与 `ChunkUnstorableError`
   同一条：计划由 IR + 配置确定性算出，重跑必然撞同一个空结果。闸不放进 `write_chunks` 是因为那层
   今天**合法接受**空计划并落 0 行（`tests/test_indexing_chunks.py` 有一族钉着，`eval_seed` 依赖它），
   而「不许把 0 块的版本送去 EMBED」是作业链的口径。detail 里带分块层的 note 码而不是人读的话——
   `last_error` 会截文案（`ERROR_TEXT_MAX_LENGTH`），码是稳定的。
6. **排下一跳的幂等键轮次段取 `job.attempts`，不是 `FIRST_ATTEMPT`。** 写死第一轮会让「第 2 轮重切排出的
   EMBED」撞上第一轮那条**已经终态**的行，`enqueue` 回读旧行直接返回——表现是「重切跑了、向量没重算」
   且**零报错**。`services/ingest/keys.py` 那条口径（键只能由整数 id / 枚举 value 拼，
   `(tenant_id, dedupe_key)` 作用域）在这一跳第一次有生产调用方。快照计数取 `result.chunk_ids`
   （`write_chunks` 刚回读比过数）而不是 `len(plan.drafts)`；键名 `EXPECTED_CHUNKS_KEY` 从
   `handlers.py` 导入而不重抄字面串——生产者与消费者（`hop_embed._report_drift`）必须指向同一个键，
   抄两份会在改名时**静默断链**，而断链的表现是 EMBED 再也不报快照漂移，没有任何地方说它已经不看这个数。
7. **顺序是硬的：判档 → 取坐标 → 读桶 → 切分 → 落库 → 推档 → 排下一跳。** 反过来排的代价是本步
   实测出来的形状：把 `_queue_embed` 挪到推档之前，16 发变异里只有它**全绿存活**——因为两种排法的
   提交后终态相同（`runner.run_once` 抛出时回滚整个 unit of work）。补的断言是两支否决用例各一条
   `queued_embed_jobs(...) == []`，理由不是「让变异死」而是这句话本来就该由 handler 自己保证
   （「这一跳没落成就不排下一跳」此前只由别处的回滚兜着）。**同一事务内的先后不需要并发就能观察**，
   它不在下面那条「并发只能断语句形状」的排除之列。

留痕两族（重切账目 / 分块层 note）不互相顶替、也不 early-return，与 PARSE 第 6 条同一形状：
`reused / inserted / deleted` 三个数分开给（合成一个 EMBED 侧的账就对不上），note 逐条发因为
`ChunkNote.ordinal` 要指到具体哪一块超了索引舒适区。**首切不发重切痕**（既无复用也无删除），否则每篇
新文档自带一条噪声。两族 reason 的关键词刻意互斥（「重切」/「留痕」），测试按子串认族——共用关键词
就让「两族并成一族」这个变异没有形状可红（一发即红，2026-12-12）。

**并发那一维与 PARSE 同一取舍**：谓词挡覆盖断的是语句形状（WHERE 带 tenant + ` IN (` 且入口集取值
出现在绑定参数里），两条否决靠 `moved_under_the_write` 在同连接同事务注入——**窗口真、来源假**，
SQLite 的库级写锁让第二种来源结构上跑不起来（同上面心跳那一段的实测结论）。

16 发变异（2026-12-12 本机，暖 `__pycache__`，逐发单点改 `hop_chunk.py` 后跑
`tests/test_workers_chunk.py` 48 条）：**首跑杀 15、存活 1，补断言后 16/16 全杀**。逐发数：
摘 status 谓词 1、摘档位回读 1、`is_active` 写 True 2、attempt 写死第一轮 2、两支否决 reason 合并 1、
内部自拼 `ChunkConfig()` 2、摘空计划闸 2、空计划顶用 `chunk_unstorable` 的码 2、快照计数改常量 1、
两族痕共用 reason 1、推档目标改 `READY` 26、脏枚举不判 1、IR 四列少验 `ir_size_bytes` 1、
留痕改 early-return 1、推档 UPDATE 顺手多写 `indexed_at` 1、排下一跳挪到推档之前 0（见上第 7 条）。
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

### INDEX 只翻两列，派发排在激活之后（`workers/hop_index.py:build_index_handler`）

导入链最后一跳的**壳**。业务判据（守卫次序、只做首版、两条写的形状、回读否决）全在
`services/ingest/activation.py`，口径回填在 `.claude/rules/ingest.md` 的「激活只写两列」一节——
本节只留壳这一层独有的三件事，写错它们不会红在服务层用例里：

1. **先写完激活列，再排下游。** `activate_version` 与 `dispatch_acl_change` 那两行的先后是本壳唯一的
   顺序内容：激活被拒（兄弟占位、档位不对、坐标缺）时一条 job 都不许排。反过来排的代价不在提交后的
   终态里（`runner.run_once` 抛出时回滚整个 unit of work，两种排法落库相同），**只在抛出那一刻看得见**
   ——与 CHUNK 那发全绿存活的变异同一族，所以它由两支否决用例各断一次 `queued(...)== []`
   （`tests/test_workers_index.py`，2026-12-13）。同一事务内的先后不需要并发就能观察。
2. **派发留在 workers 侧，不塞进 `activation.py`。** 换来 `services/ingest/activation.py` 只借
   `workers/checks.py` 的形状守卫（与 `keys.py` / `intake.py` 同例，不新增跨层耦合），且提交权仍只在
   `runner.run_once`（本文件的 AST 配额对新文件是默认的 `(0, 0)`，**别往配额表加键**，加提交就红）。
3. **参数表里没有 `client` / `bucket` / 向量侧依赖。** 这不是「还没接」而是设计声明，由
   `tests/test_workers_index.py::test_the_handler_takes_no_object_store_or_vector_client` 钉住形状。
   规矩 13（索引侧读要显式 `Strong`）在这一跳根本不适用——它不读索引。

`dispatch_acl_change` 在这里有了生产代码里的调用点（2026-12-13；该模块此前自陈「零生产调用方」，
后改为「有调用点但未注册」，同日步 K 起注册表已含 INDEX 一格，故改为「两个调用点且都真能被领到」——
另一个是 `services/ingest/intake.py`；**同日步 Q 起是三个文件四处**，清点在 `rules/ingest.md`，
本处只记这一跳的沿革）。批次的幂等段用本跳自己的键 `hop_dedupe_key(INDEX, version_id,
job.attempts)`——轮次段取领取后的计数而不是 `FIRST_ATTEMPT`，与 CHUNK 那条同一条理由，且这一族的
红形状在本跳第一次是「激活重跑了、索引主体集没重刷」而零报错（`tests/test_workers_index.py` 的
M3 一发即红）。留痕三族（空主体 / 重放 / 回滚）关键词互斥、不 early-return，与 PARSE 第 6 条同形状。

**替身级边界（2026-12-13）**：18 发单点变异末次全杀、存活「无」，但两发的**首跑读数**要记住，
因为它们各暴露一种「本机全绿而代码是错的」：
- **M15 首跑 68 条全绿存活**（替换式是给指针那条 UPDATE 的 SET 里加 `status=_GOAL`）。根因是
  **跨枚举串档**：`_GOAL` 是 `VersionStatus.READY`（value `"ready"`），而 `Document.status` 的枚举是
  `DocumentStatus`（`draft / active / archived`，`db/models/enums.py`）——SQLite 的 VARCHAR
  存储照收不误，写进去不报错，读出来才炸。补的是
  `test_the_pointer_update_touches_no_other_document_column`（按 SET 列集判「这一句只碰指针」），
  用例数因此 68 → 69。要记住的口径是：**规矩 11 的「窄读 + `cast`」只护读侧，写侧的枚举越界在替身
  上没有形状**，只能靠「断这条 UPDATE 碰了哪几列」守着。真 MySQL 8.4 上同一发是 1265 数据截断，没量过。
- **M11 首跑是「假杀」**：脚本打出 `KILLED` 而实际红话是 `1 error in 0.53s`——替换式把
  `_REASON_REPLAY = _REASON_ROLLBACK` 排到被引用常量之前，导入期 `NameError`，判据
  `"1 failed" in stdout or returncode != 0` 把退码 2 当成了命中。**变异造成语法/导入炸不算杀**
  （那条用例压根没跑），改成语义替换后由 `test_the_three_trace_keywords_are_mutually_exclusive`
  真红杀掉。下一轮的脚本要把「有 failed」与「collect error」分成两类——**一个只报「杀了几个」的
  脚本，会把「没跑到」报成「跑死了」**。逐条见 `docs/progress/p6-round2-readings.md` 的「步 I 的读数」。

Lite 端到端只加了一条（`tests/test_mainline_lite.py::test_activating_a_version_is_what_makes_the_index_citable`）：
真排队 → 真领取 → 真 handler 之后，MySQL 两列变了、**索引行逐字节不变**、同事务排出的一条
ACL_RECOMPUTE 被领到并判 `ALREADY_CURRENT`、引用闸从「全部 `VERSION_INACTIVE` 摘掉」翻成「本版可引」。
没有走 `_ask` / ChatStub：`rerank_top_n` 截断叠加 Lite 同分让「哪个版本活下来」不确定，所以复用同一次
召回的 `hits` 直接调 `load_citations`，两次输入完全相同、只有 MySQL 变。

### 一跳一份的拆法（2026-12-12 步 H 落地）

`handlers.py` 在步 G 末涨到 695 行（house 建议 200–400，上限 800），CHUNK 再进来就非拆不可。**按跳切**
（`build_*` 每跳一份）而不是按「入口 / 私有件」切——一跳的窄读、写入、留痕在同一个文件里从上往下读得完。
现状：`handlers.py` 只放**两跳以上共用**的东西（六条口径 + `require_filled` /
`require_job_id` / `resolve_document_id` 三个坐标守卫 + `EXPECTED_CHUNKS_KEY`），
`hop_parse.py` 356 / `hop_chunk.py` 372 / `hop_embed.py` 167 / `hop_acl.py` 177 /
`hop_index.py` 137（步 I 起）。行数只作量级参考：`handlers.py` 每轮被口径回填，别照抄这里的数。
两条让拆变安全的既有门禁：事务配额表按 `workers/*.py` **非递归 glob** 用 AST 数调用，新文件自动落进
默认 `(0, 0)`（不必加键，加提交就红）；Settings 禁 import 那道同样按 glob。共享件此前叫
`_require_id` / `_resolve_document`，拆的时候一并去掉下划线（跨模块用就不是私有件了）。

**「按跳切」让四跳的入口判定无处安放，这件事到 2026-12-14 步 AC 才被迫回答，答案是 C1。**
`handlers.py` 从此有第四个共用件 `require_document_alive`（PARSE / CHUNK / EMBED / INDEX 四跳
**函数体第一句**都调它，住在 `handlers.py` 而非任一份 `hop_*.py`）：判定跨四跳，落任一跳等于
给另外三跳留一条「已删文档照样跑完」的通路——那是**写错不报错**，不是风格问题。
三份文件从此互相 import，`handlers.py` 因此**不能再被任何 `hop_*.py` import**（循环 import），
本文件上面那句「只放两跳以上共用的东西」从此是**硬约束而不是整理建议**。
其余四件同样只在共用件这一层成立，各自写错的形状不同：

- 两个 `hop_*.py` 此前各自内联的那段「行读不到 ⇒ `JobStateError`」从此收敛到一个名字，
  **两种事实第一次分得开**：读不到 document 行（可能正在提交，可重试）与读到墓碑（永不再跑，
  判死）。并成一支就是「该重试的不重试 / 不该重试的烧满 `max_attempts`」那一族老错的新实例。
  所以它抛的 `JobDocumentDeletedError` **必须与 `JobStateError` 分码**（规矩 10），且分码的依据
  写在错误类上而不是状态码上——两枚都是 409。
- **`ACL_RECOMPUTE` 那一跳刻意不接**（与 `rules/acl.md` 那条「永久通道这一支不走」同一裁决）：
  它读到的墓碑已经被 `materialize._read_document_facts` 的 `deleted_at IS NULL` 折进
  「不存在 / 跨租户 / 已软删」那同一句 409，再判一次等于给同一件事第二个真值来源。
  代价说白：已删文档的 ACL 作业会烧到 `max_attempts` 落 `failed` 而不是第一轮 `rejected`，
  **结果 fail-closed、留痕分叉**（`rejected` = 无人跑、`failed` = 跑过且每次 409）。
- 墓碑的读法走**窄读 `(Document.id, Document.deleted_at)` + `.first()`**，不碰那三枚枚举列
  （规矩 11 的两种坏法因此不在射程内）；行不在**仍走既有 `JobStateError`**，不改既有 hop 用例的口径。
- **这一道入口判定不取 `FOR UPDATE`，是决定不是遗漏**：判据是「这篇还在不在」，锁它等于让
  每跳去与 HTTP 删除抢同一把 `document` 行锁，而一次导入排四跳——**把读路径挂在写锁上**。
  后果要写明白：入口放行后并发来的删除由**下一跳的入口判定**接住，本跳半途的写入仍在，
  所以它是「尽量早停」而不是「原子上线」；真要做到原子得让 handler 在持锁下重读，属另一族。
