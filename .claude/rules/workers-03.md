---
paths:
  - "src/kb/workers/loop.py"
  - "src/kb/workers/settle.py"
  - "tests/test_worker_idle_lock_mysql.py"
---
# workers · 第 03 片（自动分片，内容逐字搬自 `workers.md`）

> 母文件 `workers.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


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
