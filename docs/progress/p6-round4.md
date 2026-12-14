# P6 第四轮 · 并发族真依赖读数 + 作业进度读端（步 T 已交付，U~Y 待办）

> 上一轮：`p6-round3.md`（步 N~S 六格）；再往前 `p6-round2.md` + `p6-round2-readings.md`。
> 本轮计划全文：`~/.claude/plans/indexed-booping-sunrise.md`（四件范围问题已由用户裁定）。
> 状态词与台账写法：见 `docs/progress.md`。

目标一句话：把前三轮**整族排除**的并发族换成有读数的东西，并落一枚 `GET /v1/jobs/{job_id}`
让 `data.job_id` 第一次有读端。本轮**只拿并发读数、不改并发判据**。

## 步表

| 步 | 交付物 | 状态 |
|---|---|---|
| T | 两个真子进程常驻 worker 并跑（领取不相交 / SIGTERM / 崩在半路的租约 / 死库退 0）+ 进程内双持有者心跳 | **已交付且已真跑**（2026-12-14，两文件各 4 passed；读数在下三节） |
| U | 逐跳谓词竞态：PARSE 的 (a)(b)(c) + CHUNK 的 (b)(c)（`tests/test_ingest_hop_race_mysql.py`） | 待办 |
| V | 写端竞态族：同键 grant 的 next-key 主张、`next_ordinal` 父行锁、并发上传同摘要去重竞态 | 待办 |
| W | `GET /v1/jobs/{job_id}` + `services/ingest/progress.py` | 待办 |
| X | TTFB 真量具（`kb/tools/probe_first_token.py`）+ `api/chat.py:256` 补覆盖 | 待办 |
| Y | 文档闭环 + teardown 复核 | 待办 |

---

## 步 T 的前置与量具

- **真库**：主栈 `kb-mysql` 容器里一枚 scratch 库 `kb_p6r4`（`alembic upgrade head` 落过）。
  不碰主栈的 `kb` 库，也不新建容器——本轮只需 MySQL，`make up-local-stack` 那一套四样前置是步 V/W 的事。
- **凭据取法**：`docker inspect kb-mysql --format '{{range .Config.Env}}…{{end}}' | sed -n 's/^KEY=//p'`
  在 shell 内联展开，**不读 `.env`、不回显值本身**（本轮唯一印出的是 `pw_len=24`）。
  子进程环境由 `env=os.environ` 原样透传——测试自己的 `Settings()` 与子进程解析的是同一份环境，
  不在测试里抄第二份地址（`core/config.py` 的 `env_file=".env"` 让进程环境变量优先）。
- **只有 MySQL 必须真**：`MILVUS_URI=""` ⇒ 嵌入式 Lite，且**每进程私有 `MILVUS_LITE_PATH`**
  （三个进程共用一个文件测的是它的文件锁，不是队列）；S3 / DashScope 给长度合规的假值——
  `open_connections` 的存储客户端装配期不发请求，`require_dashscope_key()` 只在空白时抛，
  而灌的 kind（ACL_RECOMPUTE）不走上游模型通路。
- **门禁基线**：`ruff check` / `ruff format --check`（373 files already formatted）/
  `mypy src`（no issues in 174 source files）/ `make test` =
  **5192 passed / 10 skipped in 66.23s**。
  **passed 数一字未动**（两个新文件默认走模块级 skip）；skipped 由 8 → **10**，
  这是新增 `*_mysql.py` 的**有意静默**，不是回归——规矩 24：看 passed 与 `-rs` 明细，别看退出码。
  `-rs` 里新增的两行点名它们自己：`test_worker_lease_mysql.py:68` / `test_worker_processes_mysql.py:86`。

## 步 T 的读数之一：一次归因被实测否证，机制在锁范围上

写这段的理由：首版把「并跑时第二班空手」归给了 `claim_next_jobs` 的 `kind IN (...)` 谓词让计划
降级。**那个归因是错的**，而它当时听起来很合理（EXPLAIN 真的变了）。四支一次性探针
（`/tmp/p6r4_probe{10,11,12,13}.py`，已 `rm -P`）把链条走完：

1. **探针 10**（EXPLAIN 对拍）：不带 `kinds` → `range` on `ix_ingest_job_status_run_after` +
   `Using index condition; Using where`；带 `kinds` → `ALL` / `key=NULL` / `Using where; Using filesort`。
   计划确实不同。**同一支探针里 `Handler_read%` 那一维没读到**——那些计数器是**会话级**的，
   新开一条连接去读必然是空 dict；这条探针的形状本身错了，不是「读出了 0」。
2. **探针 11**（把池子扫到 2000 行）：pool=12 / 24 / 120 且 A 锁占住半数以上 ⇒ B 空手 20/20；
   pool=600（计划翻回 range）与 **pool=2000（计划仍是 `ALL` + filesort）** ⇒ 都是 0/20。
   ⇒ **悬崖跟「被锁行占表的比例」走，不跟计划单独走**。
3. **探针 12**（推到小队列那一端，pool 2~10）：`kinds=False` **同样复现**（pool=6 A锁=4 → 20/20；
   pool=10 A锁≥5 → 20/20），且随比例**非单调**（pool=8 A锁=4 → 0，A锁=6 → 20/20）。
   ⇒ 归因给 `kind IN` 就此否证。
4. **探针 13**（`performance_schema.data_locks` 直接数锁）：pool=10 时
   - A 领 3 ⇒ `RECORD/X@ix_ingest_job_run_after ×3` + `RECORD/X,REC_NOT_GAP@PRIMARY ×3` + `TABLE/IX` ⇒ B 空手 0/10；
   - A 领 5 ⇒ `RECORD/X@PRIMARY ×11`（+1 `X,GAP`）⇒ B 空手 **10/10**；
   - A 领 6 ⇒ 同样 ×11 ⇒ 10/10；`kinds=False` 的 A 领 5 ⇒ 同样 ×11 ⇒ 10/10。

**机制定案**：优化器一旦选聚簇索引全扫，队头那条 `FOR UPDATE` 就把**扫过的每一行**（外加
supremum）都锁住，于是并发的 `SKIP LOCKED` 合法地返回 0 行——**而库里确实还有未领取的 pending 行**。
几十行的池子正好落在「全扫比走索引便宜」那个成本区间里，常驻 worker 一天中大部分时间就在这附近。

**这不是正确性缺陷**：没有重复领取、没有丢作业；代价是那一轮白睡一次
`WORKER_IDLE_POLL_SECONDS` 并烧掉一次 `--max-rounds` 预算。**要不要治它是独立一轮的裁决**
（改谓词或加索引提示会牵动「该重试的不重试」那一族分区），本轮只拿读数。
`tests/test_worker_processes_mysql.py` 的 `_POOL` 注释把这个结论写在了改代码的人一定会看见的位置，
并且那句断言刻意**不猜该不该空手**——只钉一条闭合等式（见下）。

顺带两条量具事实（下次别再撞）：`kb` 账号对 `performance_schema.data_locks` 是 1045/1142，
要 root；`docker exec kb-mysql mysql -uroot`（socket）也 1045（`root'@'localhost'`），**TCP 那条路才通**。
`data_locks` 的列是 `engine_transaction_id / lock_type / lock_mode / index_name / lock_data /
object_schema / object_name`——**没有 `lock_table` / `lock_index`**。

## 步 T 的读数之二：真子进程四格（`tests/test_worker_processes_mysql.py`，4 passed / 16.0s）

1. **三进程共队**（`python -m kb.processes.worker --worker-id proc-N --max-rounds 6 --heartbeat`，
   池 24 = 3×6 + 6 余量）：claimed **5 / 6 / 5 = 16**，空手轮 2，逐进程 `succeeded == claimed`，
   `failed / aborted / reclaimed` 全 0，`stop_reason=rounds_exhausted`，退码全 0。
   库侧三条闭合：`sum(attempts) == 16 == 被领过的行数`、每行 `attempts == 1`
   （`max_attempts=1` 下没被重复领）、`locked_by` 的取值集恰好是那三个 worker_id，
   且**未领行数 8 == 余量 6 + 空手 2**（这条闭合等式把日志侧与库侧扣在一起，任一侧说谎就不成立）。
   ⇒ `test_workers_claim_mysql.py:28-31` 自陈那句「这里的并发是两条真连接，**不是**两个常驻
   worker 进程并跑」第一次跨过去。
   另一件事顺成了：**`workers/hop_acl.py` 第一次在真子进程里跑成 `succeeded`**
   （此前只有替身级 + 步 L 那条整链）。
2. **SIGTERM 打断常驻进程**（不带 `--max-rounds`，等它把 4 颗种子跑空后 `terminate()`）：
   退码 **0**、`stop_reason="stopped"`、`rounds=5`、`claimed=4`、`succeeded=4 / failed=0`、
   `aborted=0 / reclaimed=0`、`last_failure=""`。
   ⇒ `exit_code_for` 只读 `stop_reason` 这件事（docstring `worker.py:482` 那句「`aborted` 同理
   不读：`LeaseLostError` 是常规竞争结果」）第一次有真进程读数。**反过来说退码在易主那一格
   没有分辨力**——所以本文件解析 `worker_stopped` 那行 JSON 的计数，而不是只看退码。
3. **进程死在 handler 里**（形状是确定式的，不靠采样撞运气：测试自己先占住 `document` 主行的
   `FOR UPDATE`，`hop_acl` 会在领取**之后**、写库之前阻塞，然后 SIGKILL）：
   退码 **-9** 且日志里**没有** `worker_stopped` 行（被 -9 的进程没机会打——这本身是读数）；
   库里那行留着 `running / attempts=1 / locked_by="proc-dead"`。
   推时钟到 `locked_at + 899s` ⇒ `reclaim_stale.total == 0`（**过期判定真的看 `locked_at`**）；
   推到 `+901s` ⇒ `requeued=[那一行]`、`exhausted=[]`、**`attempts` 仍是 1**（回收不吃预算，
   走 `fail` 才吃）、`locked_by=None`；下一班在 `run_after + 1s` 领得到。
   `run_after` 读回来是 **`locked_at + 906s`** ⇒ **退避挂在「回收时刻」上（+5s），不是挂在领取上**。
   运维含义要说白：一条死行的总不可用时长≈一整个租期（900s）再加 5 秒退避，
   而不是「回收即领得到」——按后者写用例会假红，这一步就是这么撞上的。
4. **死库**（`MYSQL_PORT=13999` + `--max-rounds 1`）：**退码 0**、`stop_reason=rounds_exhausted`、
   `rounds=1`、`claimed=0`、`failures=1`、`last_failure` 以 `OperationalError` 打头（只取类型名，
   pymysql 原文含主机与账号，不回显）。
   ⇒ `main` docstring 那句「MySQL 是惰性的——库不可达时装配成功，失败发生在循环里」第一次有
   真进程读数，而它是运维最容易读反的一条：**`make worker` 退 0 不代表库是通的**。
   （连续故障烧掉 `WORKER_MAX_CONSECUTIVE_FAILURES = 5` 才是非零那条路，所以这一格必须只跑 1 轮——
   它证的正是「退 0 与库坏了同时成立」那个窗口。）

## 步 T 的读数之三：双持有者心跳（`tests/test_worker_lease_mysql.py`，4 passed / 3.0s）

**为什么这一格改档到进程内**：心跳间隔 = `CLAIM_TIMEOUT_SECONDS // 3` = **300 秒墙上时钟**，
而 `main(argv)` 只透传 `--heartbeat` 开关、没有任何间隔/时钟缝 ⇒ 在子进程里看见第二拍就得真睡
五分钟。**本轮不为读数加运维旋钮**（给测试开生产旗标是拿产品面换读数）。同进程两线程各跑一个
`LeaseHeartbeat`，间隔 0.2 秒、时钟在手上；真子进程那一份仍证信号、装配根与退码。两边各证一半，
**不互相顶替**。

1. **两个持有者并跑**（每人 2 条 job：一条给心跳、一条给 handler 的未提交写入）：
   两侧 `renewals=5`（**多拍**，母本 `test_workers_claim_mysql.py:521-567` 只等得到立即那一拍）、
   `failures=0`、`lost=false`、`stopped=true`；心跳那条的 `locked_at` 被推前约 1 秒，
   而 handler 正在写的另一条**逐字停在领取那一刻** ⇒ 续租的 UPDATE 严格只打在 `job_id` 那一行；
   四条行的 `attempts` 都还是 1（没有回收把活着的持有者踢出去）。
   **SQLite 上第一句就给不出**：库级写锁下「handler 正在写 + 心跳照常续租」表现为等满 busy timeout
   报 `database is locked`（2026-12-08 实测 5.22 秒）。
2. **完整易主**（同一把注入时钟串起 claim / reclaim / renew）：`attempts` 1 → **2**（吃预算的是
   **领取**，回收不 +1，`settle.py:287-289` 那句话第一次有真库两侧对照）；退避 5 秒；
   旧持有者那一拍 `tick()` 返回 **False**，账上 `lost=true`、`renewals=1`（历史没被抹平）、
   **`failures=0`**。最后那个 0 是**顺序读数**：它是被「持有者 / 状态谓词」挡下的，
   **不是**被时钟方向守卫抛出来的——若是后者，账上会多一条 `ValueError`，
   那是「形状错」的分诊，与「易主」完全不是一回事。
3. **同一行两个续租者、刻意不回收**（生产里最坏的形状：进程以为自己还持有，于是一直敲库）：
   冒名者 `renewals=0 / lost=true / failures=[]`，且**四列逐字不动**（那一拍连一次 UPDATE 都没落下）；
   真持有者下一拍照常 True 并把 `locked_at` 推到共享时钟那一刻 ⇒ 挡住冒名者的那条判据
   **没有**把真持有者一起挡掉。
4. **混两把时钟的正身**（`rules/workers.md` 那条活隐患第一次有真库读数）：
   `run_once(now=T0+365d)` 而心跳用墙上时钟 ⇒ `renewals=0`、`failures` **恰好 1 条**、
   `lost=false`、`stopped=true`、`settled_as="succeeded"`，行最终 `succeeded` 而
   `locked_at` 停在**超前 365 天**那一刻。原文：
   `ValueError: 续租时刻 … 早于任务 … 现有的 locked_at …：租约只许变新`。
   分诊方向对：形状错被 `heartbeat.py` 判成**永久**于是停线程（继续敲只是把续租做成压测），
   而它**不冒充易主**（`lost=false`，结算照常）。后果认账：**回收器按 `locked_at < cutoff`
   永远追不上这一行**——所以「没有超时就没有心跳」是前置条件，别给不带 deadline 的 handler 开心跳。

## 步 T 未验 / 不主张

- **不证「真进程里心跳线程把 `locked_at` 推前」**：同进程两线程证的是「一切跨进程都成立、
  但不依赖进程边界」的那部分。那一格要先给 `main(argv)` 一个间隔/时钟缝（产品旋钮，单独裁），
  **指名属第五轮**，不是本轮遗漏。
- 不证 PARSE / CHUNK / EMBED handler 体内的并发（步 U 的活）。
- 空手轮次的机制量到了锁范围那一层，**没有量「怎么治」**：不加索引提示、不改谓词、不动
  `RUN_ONCE_BATCH`。上面那段结论的读者不要顺手改 `claim_next_jobs`。
- 三格只到 MySQL 8.4 这一个版本。不主张 8.0 / 其他版本同样——「全扫 vs 走索引」那个成本区间会挪，
  悬崖位置是成本模型决定的，不是常量。
- 探针不入库（一次性 `/tmp` 脚本，用完 `rm -P`）。**可复现性靠的是本文件那两条断言**
  （归属史三条 + 那条闭合等式），不是靠探针；探针的作用是回答「断言为什么不写成 `claimed == N*R`」。
- ACL_RECOMPUTE 的 handler 在子进程里跑通了，但**没量它的业务结果**（`document_acl` 的行数、
  `acl_version` 的推进）——那一格归步 V（同键 grant 的 next-key 主张）。

## 运维账（不是本轮交付，但本轮读到）

- 主栈 `kb` 库**落后 head 四枚迁移**（本轮用的 `kb_p6r4` 是新升到 head 的）。
  要不要在主栈跑 `make migrate` 归用户决定——它会改 `kb` 库的表结构，不在本轮授权范围内。
