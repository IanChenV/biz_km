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
这个问题，而我们已经有一条答案：**MySQL 是唯一真相源**。同理不引入 APScheduler：常驻循环
属于部署轮（supervisor / systemd / k8s Job 的 `while True`），本轮只交付
「一次调用推进一步」的可测语义（见 `runner.py`）。

三个决定要留在这里，别当成疏漏「顺手改掉」：

1. **同步 `Session`，不是 `AsyncSession`。** 理由与 `services/indexing/__init__.py` 同一条：
   `aiosqlite` 未安装（`uv.lock` 零命中），异步 DB 代码在现有 `db_session` fixture 上一行都
   跑不了；入库天然是独立 worker 进程，异步对它没有收益；`Settings.mysql_sync_dsn` 已存在
   （`migrations/env.py:24` 在用）。Web 侧继续用 `core/db.py` 的异步引擎，互不牵动。
   **翻案条件**：装上 `aiosqlite` 且 worker 改异步时才重评这一条。
2. **不 import `Settings`。** 租期取 `db/models/job.py` 的 `CLAIM_TIMEOUT_SECONDS`，退避是
   `backoff.py` 的三个模块常量，`worker_id` 与 `now` 由调用方显式传入——与「`config_digest`
   由调用方显式传入、写路径不 `from_settings`」是同一条边界。把它接上 Settings 会让这一层
   在 import 期就需要一份可用配置，而 worker 进程的配置恰恰是最容易缺的那一份。
   `tests/test_workers_claim.py::test_the_worker_layer_never_imports_settings` 钉着这条。
3. **提交点只在 `runner.run_once`，共两处：领取之后、每条 job 结算之后。** 其余入口
   （`enqueue` / `claim_next_jobs` / `renew` / `succeed` / `fail` / `reclaim_stale`）一律只
   `flush`——它们要能被调用方拼进自己的 unit of work，`enqueue` 尤其必须（它通常与「落 version
   行」「记审计」同事务）。分工由 `test_only_the_step_driver_opens_a_transaction` 按**数量**钉住。
   为什么不是「整步一个事务」：那会让租约与 `attempts` 在 handler 跑完前对谁都不可见，于是
   崩溃型 handler 无限重跑、挂死的行连回收都够不到。`reclaim_stale` 不在提交范围内（它是全局
   维护动作，与「推进一步」的账目不同），部署循环要自己提交它。

   **`heartbeat.py` 是这一条唯一的例外，也是刻意开的那个口子**：心跳在自己的连接上提交一次，
   不提交它就没有任何效果（见 `claim.renew` 与 `heartbeat.py` 的开头）。例外之所以不破坏上面
   那套说法，是因为它**从不碰调用方的 Session**——那两处提交的原子单位、回滚语义、unit of work
   的边界一条都没动。同一个理由决定了心跳**默认关**：它每条 job 多占一条连接，只在 handler
   可能长过租期时才值得打开，而「长过租期」这件事只有 handler 自己的 deadline 说得清。

另外两条口径值得在改代码前读一遍，因为它们都属于「错了也不报错」的形状：

- **时间一律用调用方传入的 naive UTC，不用 `func.now()`。** `now()` 取会话时区（实测设成
  `+08:00` 立刻偏 8 小时），而租约判定拿这一列跟应用侧时间比——混用会让租期凭空差 8 小时。
  入口用 `require_naive_utc` 直接拒掉 tz-aware 的入参，宁可炸也不要悄悄错。
- **`run_after IS NULL` 可领，`locked_at IS NULL` 的 running 行可回收。** 两处都是 SQL 三值
  逻辑：漏掉 `OR ... IS NULL` 分支会让新入队的任务永远领不到、或让一条脏行永远卡在 running，
  两种都零报错、零超时。见 `claim._due_clause` 与 `settle._stale_predicate`。

**并发正确性不在 SQLite 用例的能力范围内。** SQLite 会静默丢掉 `FOR UPDATE SKIP LOCKED`
（不报错，编译结果里没有那一段），所以 `tests/test_workers_claim.py` 证的是状态机、谓词、
退避、回收、幂等与持有者校验；「两个 worker 不重领同一行」只能由
`tests/test_workers_claim_mysql.py`（受环境变量门控、默认 skip）在真 MySQL 8.4 上证。
拿「同一 SQLite 文件上开两个 Session 交错 claim」当并发证明是假绿——那测到的是文件锁。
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
from .checks import ERROR_TEXT_MAX_LENGTH, WORKER_ID_MAX_LENGTH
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
from .queue import DEDUPE_KEY_MAX_LENGTH, enqueue
from .runner import JobHandler, JobRunResult, run_once, unhandled_kinds
from .settle import ReclaimResult, fail, reclaim_stale, succeed

__all__ = [
    "BACKOFF_BASE_SECONDS",
    "BACKOFF_CAP_SECONDS",
    "BACKOFF_FACTOR",
    "CLAIM_BATCH_LIMIT",
    "CLAIM_TIMEOUT_SECONDS",
    "DEDUPE_KEY_MAX_LENGTH",
    "ERROR_TEXT_MAX_LENGTH",
    "HEARTBEAT_FAILURE_HISTORY_LIMIT",
    "HEARTBEAT_JOIN_TIMEOUT_SECONDS",
    "LEASE_HEARTBEAT_INTERVAL_SECONDS",
    "WORKER_ID_MAX_LENGTH",
    "ClaimedJob",
    "HeartbeatReport",
    "JobHandler",
    "JobRunResult",
    "JobStateError",
    "Lease",
    "LeaseHeartbeat",
    "LeaseLostError",
    "NullHeartbeat",
    "ReclaimResult",
    "SessionFactory",
    "claim_next_jobs",
    "enqueue",
    "fail",
    "next_run_after",
    "open_lease",
    "reclaim_stale",
    "renew",
    "run_once",
    "succeed",
    "unhandled_kinds",
]
