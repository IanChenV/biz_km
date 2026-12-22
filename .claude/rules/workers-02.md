---
paths:
  - "src/kb/workers/heartbeat.py"
  - "tests/test_workers_claim.py"
  - "tests/test_worker_processes_mysql.py"
---
# workers · 第 02 片（自动分片，内容逐字搬自 `workers.md`）

> 母文件 `workers.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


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
