"""自建任务领取层：`ingest_job` 表就是队列本身。

这一层的定位与 `services/indexing` 是同一类——**签名里允许出现 `Session` 与模型类**，
因为「领取」这件事的本质是一次带锁的状态迁移，只有承认行存在的地方能做。但它与
`services/*` 的分工不同：服务层回答「这份内容怎么变成那几行」，这里回答「这一行现在归谁跑、
跑坏了怎么办、跑的人死了怎么办」。所以入口全是动词（`enqueue` / `claim_next_jobs` / `renew` /
`succeed` / `fail` / `reclaim_stale` / `run_once`），而不是名词化的领域对象。

为什么是自建而不用 arq / dramatiq / Celery / Redis 队列：**没有新增依赖，也没有新增一个
需要备份与监控的真相源**。`ingest_job` 已经有 `status / attempts / max_attempts / run_after /
locked_by / locked_at / started_at / finished_at / last_error / dedupe_key` 与
`ix_ingest_job_status_run_after` 这条索引，`CLAIM_TIMEOUT_SECONDS = 900` 也定义在模型里——
队列需要的列早就建好了，再引入一个中间件只会多出「Redis 里的任务与 MySQL 里的 job 行谁说了算」
这个问题，而我们已经有一条答案：**MySQL 是唯一真相源**。同理不引入 APScheduler / Celery beat：
「多久敲一次队列」是进程管理的一部分，而 supervisor / systemd / k8s 已经在管「这个进程死了怎么
再起来」，再装一个调度器就有了第二个调度口径——谁重启谁、重启几次、退避多久各说各话。
`loop.py:run_worker` 交付的是那个 `while True` 的**可测内核**：时钟与 sleeper 可注入，一轮一个
时刻，退出只给一份 `LoopSummary`。它不注册信号、不 `sys.exit`、不打日志，所以部署侧仍然是唯一
决定退出码与日志去向的地方（见 `loop.py` docstring 第 6 条）。

三个决定要留在这里，别当成疏漏「顺手改掉」：

1. **同步 `Session`，不是 `AsyncSession`。** 理由与 `services/indexing/__init__.py` 同一条：
   `aiosqlite` 未安装（`uv.lock` 零命中），异步 DB 代码在现有 `db_session` fixture 上一行都
   跑不了；入库天然是独立 worker 进程，异步对它没有收益；`Settings.mysql_sync_dsn` 已存在
   （`migrations/env.py` 里 `set_main_option` 那一处在用）。P6 第一轮起 Web 侧**也是**这一条通路
   （`core/db_sync.py`，异步那套已删）——所以这一条不再是「两套并存、互不牵动」，而是全仓
   唯一一条同步 Session 装配。
   **翻案条件**：装上 `aiosqlite` 且服务层签名改异步——**两处一起动**才翻，见
   `core/db_sync.py` docstring 第 1 条。
2. **不 import `Settings`。** 租期取 `db/models/job.py` 的 `CLAIM_TIMEOUT_SECONDS`，退避是
   `backoff.py` 的三个模块常量，`worker_id` 与 `now` 由调用方显式传入——与「`config_digest`
   由调用方显式传入、写路径不 `from_settings`」是同一条边界。把它接上 Settings 会让这一层
   在 import 期就需要一份可用配置，而 worker 进程的配置恰恰是最容易缺的那一份。
   `tests/test_workers_claim.py::test_the_worker_layer_never_imports_settings` 钉着这条。
3. **`runner.run_once` 管一条 job 的原子单位，共两处提交：领取之后、每条 job 结算之后。**
   其余入口（`enqueue` / `claim_next_jobs` / `renew` / `succeed` / `fail` / `abandon` /
   `discard_pending` / `reclaim_stale`）一律只 `flush`——它们要能被调用方拼进自己的 unit of work，
   `enqueue` 尤其必须（它通常与「落 version 行」「记审计」同事务）。上面那份清单 2026-12-14 步 AC
   补齐过：`abandon` 在步 F 落地时漏改这里，这句话于是数出六个入口而本层有七个。**同步债的形状
   不是写错，是写少**——少列一个入口不会让任何闸变红，只会让下一个人以为新通道该自带提交。
   为什么不是「整步一个事务」：那会让租约与 `attempts` 在 handler 跑完前
   对谁都不可见，于是崩溃型 handler 无限重跑、挂死的行连回收都够不到。
   分工由 `test_only_the_step_driver_opens_a_transaction` 按**数量**钉住，配额表现在有三个键：

   - `runner.py` (2, 1)——那两处提交，加 handler 失败分支唯一一次回滚（前提是领取已提交）。
   - `heartbeat.py` (1, 0)——见下面那段「刻意开的口子」。
   - `loop.py` (1, 1)——**两处都在一条 job 的原子单位之外**：提交归给回收那一步
     （`reclaim_stale` 是全局维护动作，原语只 flush，不提交就等于「回收要等下一条任务的结算
     才生效」，而队里可能根本没有下一条）；回滚归给**三支共用**的 `_end_round_transaction`——
     两支轮级失败加一支空手。失败那两支：一次失败的 flush 会把 Session 标成待回滚，不回滚则
     下一轮每条语句都抛 `PendingRollbackError`，「一次抖动」就此变成「这台 worker 从此废掉」。
     空手那一支没有写入可丢，要丢的是领取那句 `FOR UPDATE` 开出来的事务：不交出去就会被带进
     轮询睡眠，而 InnoDB 在扫到 0 行时照样锁住 supremum 伪记录，那把锁正挡着 `ingest_job` 的
     INSERT（SQLite 无间隙锁，这一族只在真库上可见，见 `tests/test_worker_idle_lock_mysql.py`）。
     **领取与结算的提交不许上移到 loop.py**：拆开的代价不是性能，是「租约已写但 job 未结算」
     这种半截状态会从异常路径变成每轮的常态。

   **`heartbeat.py` 是刻意开的另一个口子**：心跳在自己的连接上提交一次，
   不提交它就没有任何效果（见 `claim.renew` 与 `heartbeat.py` 的开头）。例外之所以不破坏上面
   那套说法，是因为它**从不碰调用方的 Session**——那两处提交的原子单位、回滚语义、unit of work
   的边界一条都没动。同一个理由决定了心跳**默认关**：它每条 job 多占一条连接，只在 handler
   可能长过租期时才值得打开，而「长过租期」这件事只有 handler 自己的 deadline 说得清。

另外四条口径值得在改代码前读一遍。前两条是**同一条边界的两侧**——交给调用方的是快照，不是行
本身；后两条属于「不写守卫就会悄悄错」的形状——SQL 三值逻辑与时钟方向：

- **`payload` 的两个方向各拷一次，形状不同**（`payload.py`）：入队时深拷贝进列（调用方之后再
  改它那个 dict，含内层 list / dict，都改不到这一行）；领取时逐层冻结进快照（handler 往里塞
  中间结果必须是 `TypeError`）。两侧都刻意不用浅拷贝：JSON 列**没有变更跟踪**，改动既不落库
  也不报错，两侧就此悄悄分叉。代价是快照里的 list 是 tuple，往返用例把这一点写成字面断言。

- **两个出口都只给快照，不给 `IngestJob` 实体**（`ClaimedJob` / `JobSettlement`）。返回实体等于
  把状态机的写权限一起交出去：调用方 `settled.status = ...` 就是一次待 flush 的 UPDATE，而
  「谁能改状态」正是 `claim.py` 与 `settle.py` 分工的全部内容。另一半是生命周期：`run_once`
  每条 job 结算后提交一次，提交会 expire 实例，调用方之后读返回实体要么触发意外 reload，
  要么在连接已关时 `DetachedInstanceError`——而结算结果恰恰是跑完一批后最想拿来对账的东西。
  代价要认：快照不带列值，**要断言「库里写住了」必须重新读库**（用例里的 `_reload`），
  不能拿 `settled.run_after` 这种「我们刚赋过的值」当落库证明。

- **时间一律用调用方传入的 naive UTC，不用 `func.now()`。** `now()` 取会话时区（实测设成
  `+08:00` 立刻偏 8 小时），而租约判定拿这一列跟应用侧时间比——混用会让租期凭空差 8 小时。
  入口用 `require_naive_utc` 直接拒掉 tz-aware 的入参，宁可炸也不要悄悄错。
  同一件事的另一半是**方向**：`ingest_job.locked_at` 只许变新（`claim.renew` 里的
  `_require_clock_moves_forward`，相等放过）。因为写它的是**两个时钟**——注入的 `now` 与心跳的
  `clock`——而回拨在数据库那一层毫无异常（只是一句写入更小值的 UPDATE），它只是喂给
  `reclaim_stale` 一条「早就过期」的 running 行，于是正在跑的任务被抢走、`attempts` 白烧一轮。
  心跳把 `ValueError` 族分诊成**永久**失败并停线程（`heartbeat._beat`），其余异常当抖动继续敲。

- **`run_after IS NULL` 可领，`locked_at IS NULL` 的 running 行可回收。** 两处都是 SQL 三值
  逻辑：漏掉 `OR ... IS NULL` 分支会让新入队的任务永远领不到、或让一条脏行永远卡在 running，
  两种都零报错、零超时。见 `claim._due_clause` 与 `settle._stale_predicate`。

**并发正确性不在 SQLite 用例的能力范围内。** SQLite 会静默丢掉 `FOR UPDATE SKIP LOCKED`
（不报错，编译结果里没有那一段），所以 `tests/test_workers_claim.py` 证的是状态机、谓词、
退避、回收、幂等与持有者校验；「两个 worker 不重领同一行」只能由
`tests/test_workers_claim_mysql.py`（受环境变量门控、默认 skip）在真 MySQL 8.4 上证。
拿「同一 SQLite 文件上开两个 Session 交错 claim」当并发证明是假绿——那测到的是文件锁。
`loop.py` 同属这个能力边界之外的一半：它在 SQLite + 注入时钟上证的是**顺序语义**（回收节奏、
各类计数、回滚、退出原因），「两个常驻 worker 并跑时会不会互相抢行、抢输的一方是否只是易主」
仍要靠上面那个 MySQL 模块。
该模块 2026-12-08 在容器化 MySQL 8.4.13 上跑过 12 条全绿（两条独立连接、A 领而不提交、
B 1.9ms 拿到**零重叠**的另一批；去掉 `SKIP LOCKED` 则 B 等满超时被拒成 1205）。**但它不在
`make test` 的默认路径里，也不在 CI 里**——改领取谓词后仍要手工带 `RUN_INTEGRATION=1` 重跑，
否则「并发已验」只是上一次的事实。

后来为心跳补的三条（同文件第 3 节）**还没带凭据跑过**，所以「心跳在真库上与 handler 的写互
不相干」目前是**推断**而不是实测：它沿用同一套 `NullPool` 双连接夹具，但前 12 条的那次绿灯
不包含它们。在这三条真跑绿之前，`heartbeat.py` 的口径只能声明到「SQLite 上证了独立连接 +
自己提交即对第三方可见」这一层，并行续租那一半要等下一次带 `RUN_INTEGRATION=1` 的复核。
"""

from __future__ import annotations

from ..db.models.job import CLAIM_TIMEOUT_SECONDS
from .backoff import (
    BACKOFF_BASE_SECONDS,
    BACKOFF_CAP_SECONDS,
    BACKOFF_FACTOR,
    next_run_after,
)
from .checks import BATCH_LIMIT_MAX, ERROR_TEXT_MAX_LENGTH, WORKER_ID_MAX_LENGTH
from .claim import CLAIM_BATCH_LIMIT, ClaimedJob, claim_next_jobs, renew
from .errors import JobStateError, LeaseLostError
from .heartbeat import (
    HEARTBEAT_FAILURE_HISTORY_LIMIT,
    HEARTBEAT_JOIN_TIMEOUT_SECONDS,
    LEASE_HEARTBEAT_INTERVAL_SECONDS,
    HeartbeatReport,
    Lease,
    LeaseHeartbeat,
    NullHeartbeat,
    SessionFactory,
    open_lease,
)
from .loop import (
    WORKER_FAILURE_BACKOFF_SECONDS,
    WORKER_IDLE_POLL_SECONDS,
    WORKER_MAX_CONSECUTIVE_FAILURES,
    WORKER_RECLAIM_EVERY_SECONDS,
    LoopStop,
    LoopSummary,
    run_worker,
)
from .queue import DEDUPE_KEY_MAX_LENGTH, enqueue
from .runner import JobHandler, JobRunResult, run_once, unhandled_kinds
from .settle import (
    JobSettlement,
    ReclaimResult,
    abandon,
    discard_pending,
    fail,
    reclaim_stale,
    succeed,
)

__all__ = [
    "BACKOFF_BASE_SECONDS",
    "BACKOFF_CAP_SECONDS",
    "BACKOFF_FACTOR",
    "BATCH_LIMIT_MAX",
    "CLAIM_BATCH_LIMIT",
    "CLAIM_TIMEOUT_SECONDS",
    "DEDUPE_KEY_MAX_LENGTH",
    "ERROR_TEXT_MAX_LENGTH",
    "HEARTBEAT_FAILURE_HISTORY_LIMIT",
    "HEARTBEAT_JOIN_TIMEOUT_SECONDS",
    "LEASE_HEARTBEAT_INTERVAL_SECONDS",
    "WORKER_FAILURE_BACKOFF_SECONDS",
    "WORKER_IDLE_POLL_SECONDS",
    "WORKER_ID_MAX_LENGTH",
    "WORKER_MAX_CONSECUTIVE_FAILURES",
    "WORKER_RECLAIM_EVERY_SECONDS",
    "ClaimedJob",
    "HeartbeatReport",
    "JobHandler",
    "JobRunResult",
    "JobSettlement",
    "JobStateError",
    "Lease",
    "LeaseHeartbeat",
    "LeaseLostError",
    "LoopStop",
    "LoopSummary",
    "NullHeartbeat",
    "ReclaimResult",
    "SessionFactory",
    "abandon",
    "claim_next_jobs",
    "discard_pending",
    "enqueue",
    "fail",
    "next_run_after",
    "open_lease",
    "reclaim_stale",
    "renew",
    "run_once",
    "run_worker",
    "succeed",
    "unhandled_kinds",
]
