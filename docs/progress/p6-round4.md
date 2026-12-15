# P6 第四轮 · 并发族真依赖读数 + 作业进度读端（步 T~Y 已交付，整轮收口）

> 上一轮：`p6-round3.md`（步 N~S 六格）；再往前 `p6-round2.md` + `p6-round2-readings.md`。
> 本轮计划全文：`~/.claude/plans/indexed-booping-sunrise.md`（四件范围问题已由用户裁定）。
> 状态词与台账写法：见 `docs/progress.md`。

目标一句话：把前三轮**整族排除**的并发族换成有读数的东西，并落一枚 `GET /v1/jobs/{job_id}`
让 `data.job_id` 第一次有读端。本轮**只拿并发读数、不改并发判据**。

## 步表

| 步 | 交付物 | 状态 |
|---|---|---|
| T | 两个真子进程常驻 worker 并跑（领取不相交 / SIGTERM / 崩在半路的租约 / 死库退 0）+ 进程内双持有者心跳 | **已交付且已真跑**（2026-12-14，两文件各 4 passed；读数在下三节） |
| U | 逐跳谓词竞态：PARSE 的 (a)(b)(c) + CHUNK 的 (b)(c)（`tests/test_ingest_hop_race_mysql.py`） | **已交付且已真跑**（2026-12-14，MySQL 8 格 9.9s + RustFS 14 格 2.1s；读数在下五节） |
| V | 写端竞态族：同键 grant 的 next-key 主张、`next_ordinal` 父行锁、并发上传同摘要去重竞态、1213 环形等待 | **已交付且已真跑**（2026-12-14，三文件 4+6+3 passed + 第 9 格 1 passed；读数在下五节） |
| W | `GET /v1/jobs/{job_id}` + `services/ingest/progress.py`（作业进度窄读） | **已交付且已真跑**（2026-12-14，替身级 27 passed + 真 MySQL 6 passed / 1.61s；**炸出一条在册主张被否证**——见读数之一） |
| X | TTFB 真量具（`kb/tools/probe_first_token.py` + 判定层 `_read` 一份）+ `api/chat.py:256` 补覆盖 | **已交付且已真跑**（2026-12-14，离线 78 + chat 新增 2 passed；真上游三通拿到退 0/1/2 各一发；**首字节与 meta 帧逐字相同**；`--reuse-session` **否证了首字节的 INSERT 归因**；`chat.py` 一字未改） |
| Y | 文档闭环（`docs/api.md` 并发族改口 + rules 四处 + `CLAUDE.md` + README 五处）+ 规矩 11 同步债逐处清 + teardown 三张表 | **已交付**（2026-12-14，零新真跑；债的清单与「剥掉 15 处未兑现出处标签」在闭环清单第 3 条，`kb_p6r4` **没删**——判定与理由在 teardown 一节） |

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

## 步 U 的前置与量具（首跑 306 秒，最后 9.9 秒——三笔都修在量具上）

- 真 MySQL **8.4.13** 隔离库 `kb_p6r4`（主栈 `kb-mysql` 容器仍在，凭据按步 T 那条取法：
  `docker inspect` 的 `Config.Env`，**不读 `.env`**，只印长度）。租户哨件 `990_102`，
  autouse `clean` 按它外键次序清场，别家库与租户一字不碰。
- 连接一律 `poolclass=NullPool`（「一个 Session 一条物理连接」是事实而不是假设），
  交错靠**真线程**——顺序执行里不存在「阻塞中」这个状态，所以第 1、2、3、5 格必须跨线程。
- **首跑三笔量具错，各自的红话都指向别处**（记下来是因为下一份并发文件一定会重踩）：
  1. `set session innodb_lock_wait_timeout = 2` 挂在 Session 上——`NullPool` 下 `commit()` **真的关掉
     连接**，那句设置活不过第一次提交（本该两秒返回的 1205 等了二十几秒）。改成挂引擎的 `connect`
     事件（`_pin_lock_wait`），覆盖此后每一条物理连接。顺带一条：`set session …` 不是表读，
     **它不建立读视图**（读视图在本事务第一次一致读时才建）——第 6 格靠这个分别，所以监听里
     不能「连上就先 SELECT 一下」。
  2. 用例末尾的 `.close()` 在中途失败时执行不到，未关的 Session 是一条活连接挂着未提交事务，
     下一格的清场 `DELETE` 等满锁超时 ⇒ **7 格跑成 306 秒**。登记在案（`_OPEN`）+ teardown 统一收尾。
  3. `storage.on_ir_stored = event.set`——那根缝递的是对象键而 `Event.set` 不收参数，
     `put_object` 里抛 `TypeError`，主线程只等到 `wait()` 超时；红话是「交错没摆出来」，真因在量具上。
     包一层 `_flag_stored(event)`。同类一条：`_ThreadRun(...).finish()` 忘了 `start()` 会让 `join()`
     抛 `RuntimeError`，**读数字段整段丢失**——补了 `start_and_wait()`。
- 分档按前提 1 收：PARSE (c) 的「重放覆盖同一 IR 对象」要对象存储，**没塞进 `*_mysql.py`**，
  另有一格落在 `tests/test_storage_rustfs.py`（该文件从 13 条到 **14 passed / 2.13s**）。
- **一次反证**（验收项 6 的形状）：把 `MYSQL_PORT` 指到不存在的 13399 ⇒ 该文件 **8 errors**（不是 skip），
  红话是 `(2003, "Can't connect to MySQL server … [Errno 61] Connection refused")`，来自 `engine` 夹具。
  两文件合跑 **22 passed / 11.31s**（8 + 14）。
- **`src/kb/` 一字未动**：本步只加用例、加文档。三张提交点配额表
  （`test_app.py:396-407` / `test_workers_claim.py:2057-2064` / `test_process_worker.py:1427-1451`）
  与 `test_job_chain_closed.py` 的根集因此不必改——新增的是**只读交错**的测试，不是一个新写者。
  默认门禁从 5192 passed / 10 skipped 变 **5193 passed / 11 skipped**：+1 是状态机那格新用例，
  +1 是本文件的模块级 skip（规矩 24：skipped 涨了要看明细，别把它读成「少跑了一条」）。
- 一条**不主张**的观察：探针里见过一次 `pymysql.err.InternalError: Packet sequence number wrong`
  （从 1205 之后的 `rollback()` 抛出）。八格真跑没再出现，**不作为读数**，也不去 catch 它。

## 步 U 的读数之一：不取 `FOR UPDATE` 不等于非阻塞

第 1 格（A 按住版本行不提交，B 跑 PARSE）实测 `waited_seconds=2.03`、
`raised=OperationalError`（1205）。第 5 格同形：A 写完块没提交，B 写同一批 ordinal 是
**等锁等到超时（1205）而不是撞唯一索引（1062）**，`waited_seconds=2.02`，等待期间库里 `rows_after=2`
——那两行是 A 的，B 一行都没落。**「这一跳刻意不取锁，所以它不会被并发卡住」是错话**：
`hop_parse` / `hop_chunk` 的 docstring 只说了不取 `FOR UPDATE`，没说不阻塞，而生产默认是 **50 秒**。

## 步 U 的读数之二：状态谓词挡住的是倒退，不是等待

第 2 格（A 在 B 等锁期间把档位推到 `indexing` 并提交）：B 的 UPDATE 拿到行锁后**重新求值** WHERE，
`status IN (入口集)` 匹配 0 行，回滚后 IR 那三列一个字节都不是 B 写的（`recorded=None`）——
那句谓词是真闸门。**但回读报了错名字**：`reason=ir_not_ours`，而库里 `in_db=indexing` 说明
真实原因是「档位被推走了」。这是规矩 10「码之间不许互相顶替」的**实测例外**，
顶替发生在**读视图层**（B 的普通 SELECT 仍看见旧快照），不在 handler 的分支层——
分支顺序没错，喂给它的数据是旧的。后果要认账：写侧安全，错的只有分诊方向；
要拿新档位只能 `FOR UPDATE` + `populate_existing`（规矩 15），而本跳刻意不取锁。
**本轮不改判据**，口径回填在 `rules/indexing.md`。

## 步 U 的读数之三：租约易主后，赢家的字节与恰好一条下游

第 3 格（注入时钟推过 `CLAIM_TIMEOUT_SECONDS` 造易主）：输家 `loser=LeaseLostError`；
桶里同一对象被写两次（`ir_writes=2`，赢家**覆盖**）；下游只剩一条 CHUNK，键 `chunk:36:a2`
（**attempt=2**——轮次段取自 job 行，不是写死第一轮，`rules/ingest.md` 那条第一次有真库读数）。
换字节用的是**等长替换**，所以「列里的摘要等于桶里那份字节」这一断言没有长度闸门可藏。

## 步 U 的读数之四：外键的隐式父锁——那句锁序只有半截成文

第 4 格是本轮计划前提 6 那笔「未成文半截」的第一次读数，也是全清单最意外的一格：
**没提交的 PARSE 事务挡住的不是版本行，还有它一列都没写过的 `document` 主行**
（`waited_seconds=2.05`；A 回滚后同一语句 `after_rollback=0.025` 通过——归因清楚，挡它的就是那个事务）。
机制不在 `hop_parse` 里，在外键：一条**未提交的子行 INSERT** 会在被引用的父行上取锁，
而 PARSE 结算排的是 CHUNK 那条 `ingest_job`（`fk_ingest_job_version_id_document_version`）。
2026-12-14 从 `information_schema.key_column_usage` 数出的全集是七条，其中
**`fk_document_current_version` 与 `fk_document_version_document_id_document` 让
`document` 与 `document_version` 互为父子**——`activation.py:27-29` 那句「全局锁序
`document → document_version`」只是两元，`chunk` / `acl_grant` 从没出现在任何锁序叙述里。

**后果不是死锁而是分叉**：`store_raw` 在那条 `UPDATE document` **之前**，回滚够不到桶
⇒ 桶里是 RAW_B 而 `file_sha256` 仍是 RAW_A 的摘要，此后 `load_raw` **恒 409**
（实测断的是报错文案点名**摘要**而不含「长度」——等长样本让摘要闸门单独说话）。
今天产不出这个形状（`intake` 恒 `version_no=FIRST_VERSION_NO`，没有第二版的写路径），
属「同一文档重传成新版本」那一天。**锁模式（S / IX）没有直读**——
`performance_schema.data_locks` 对 `kb` 账号是 1045，只主张「效应 + 归因」这两件。
**1213 环形等待一次都没量到**（八格全是单向等待），指名步 V。

## 步 U 的读数之五：CHUNK 的交错撞法分三层，重放是全复用

第 6 格（B 的读视图在 A 提交前建立）：B 按「库里一块都没有」算 reconcile，等 A 释放后**插入**才撞
`code=1062 / index=uq_chunk_version_ordinal`，`rows=2`。这是前提 6 里最硬那一格的**第一次读数**，
按裁决**只测不修**。第 7 格给出处境的下一拍：1062 之后开新事务重放同一份计划，
`reused=2 / inserted=0`，主键一字不动（reconcile 在新读视图下认得出那些行——
`chunk.id` 是 Milvus 主键，复用不是优化而是必需）。第 8 格证 CHUNK 结算的原子性：
「块翻回不可见」与「EMBED 排出去」在**同一个提交**里，提交前另一条连接两件都看不见、
提交后同时看见（`window_opens=chunk committed`，`window_closes=EMBED settle（本档未量）`）。

RustFS 那一格（PARSE (c) 的存储侧半截）：同键写第二坨等长而不同摘要的 IR，实测**键不变、
列举只剩一个对象、`version_id is None`**，带旧坐标的 `load_ir` 报 `IrIntegrityError`
（409 `ir_integrity_error`）且文案点名摘要——「先校验后交付」在真服务端成立，不是桩件的性质。

## 顺带补的一格状态机用例（替身级）

`tests/test_ingest_states.py::test_a_settled_version_cannot_be_carry_back_into_chunking`
（该文件 47 → **48 passed**）：`entry_states(CHUNK) == {parsing, indexing, failed}` 与
`exit_states(EMBED) == {ready}` **不相交**，所以已放行档位推不回 CHUNKING（409 而不是静默重切）。
字面边集一字未动——这是判定不是遗漏，理由写在 `rules/ingest.md` 的新那一格。

## 步 U 未验 / 不主张

- **只拿并发读数，不改并发判据**：`ir_not_ours` 顶替 `status_advanced`、交错撞 `uq_chunk_version_ordinal`
  两笔都不修。前者要 `FOR UPDATE` + `populate_existing` 才治得了，而那等于推翻「本跳不取锁」的取舍；
  后者要成文的锁序，而锁序的另一半今天才有第一条读数。
- **1213 环形等待没量到**（八格全是单向等待）；`document ↔ document_version` 互为父子的成环路径
  要另一族用例，**指名步 V**。
- 外键锁的**模式**未直读（1045），只主张效应与归因。
- 「CHUNK 翻不可见 → EMBED 结算翻回可见」那个窗口的**长度**在本档只证到提交边界，
  真 EMBED 结算那一半属 `*_server.py`（规矩 13 的撤销可见性另说，本文件不主张与 Lite 等价）。
- 八格只到 MySQL **8.4.13** 一个版本；不主张 8.0 同样（50 秒默认值与锁等待的边界会挪）。
- 探针不入库（`/tmp/p6r4_probe_*.py` 用完 `rm -P`）；可复现性靠八格断言，不靠探针。

## 步 V 的前置与量具

四份量具，只有一份付对象存储：

- `tests/mysql_race_support.py`（新）——三件同名量具收进一处：`mysql8_engine`（`NullPool` +
  connect 事件钉 `innodb_lock_wait_timeout`）、`SessionBook`（台账式收尾，刻意不写成 context
  manager）、`ThreadCall`（异常**不重抛**——对面那条线程的失败形状本身就是读数）。
  **`tests/test_ingest_hop_race_mysql.py` 不折进来**：它那九格已跑绿并落账，折一次要重跑九格
  换一点整洁，而本轮预算是给未量的读数。
- `tests/test_api_acl_race_mysql.py`（4 passed / 5.1s，私有租户 `990_105`）。
- `tests/test_qanswer_records_mysql.py`（6 passed / 4.0s，`990_103` + 第二租户 `990_104`）。
- `tests/test_api_documents_race_rustfs.py`（3 passed / 5.6s，`990_107`）——真 MySQL + 真 RustFS。
- `tests/test_ingest_hop_race_mysql.py` 扩到九格（+1 是下面的 1213）。

**一处档位偏离（要报出来的改道）**：计划把「并发上传同摘要」排在 `*_server.py` 那档（四样前置）。
2026-12-14 清点后凑不齐——主栈没有 Milvus 容器（`kbrj-*` 属另一个 worktree，不可借），而
`DASHSCOPE_API_KEY` 只在 `.env` 里（`.env*` 对本代理禁读；按裁决「取不到就回来找用户，不猜、
不用空值硬跑」）。改道的依据不是「少两样依赖更省事」而是**四样前置里没有一样在靶子上**：
`POST /v1/documents` 不碰 Milvus（`api/documents.py` 没有向量侧依赖），也不碰百炼（embedding 属
EMBED 那一跳）。塞进 `*_server.py` 的代价是**恒 skip**——一条永远不跑的用例比没写更坏（规矩 24）。
所以该文件自成第三档：模块级 skip 只挂 `RUN_INTEGRATION` 与两项凭据（先例 `test_storage_rustfs.py`；
`tests/test_server_gate.py:323-331` 只要求 `_mysql.py` / `_server.py` 各有文件，不禁第三个后缀）。

**注入缝里放的是「包住真 Minio 的记号代理」**（`_ParkingStore`），字节真打到 RustFS——顶掉客户端就
退化成替身级，而这一格存在的理由恰是「替身级证不了并发」。能这么包的前提在 `api/storage.py`：
注入的客户端**不调** `close_client`。代价写清楚：这一格因此**不复证**「请求期真开真关」（那半件
由步 L 的 HTTP 夹具证过，它刻意不注入这一缝）。

**首跑炸出一处量具 bug（1 failed / 2 passed，修在夹具不在判据）**：记号代理原写成「谁第一个
`put_object` 谁停」，于是顺序对照那一格把自己那发停死、等满 20 秒放行超时。改成 `arm()` 按格点名
（一次一发，用完自动解除）。口径值得留：**交错点必须按格点名，不能按调用序**——否则「对照组」
这个概念在带记号的夹具里根本不存在。顺带一条：`p6-round4.md` 文件头那句状态行在步 U 的提交里
漏改（仍写「步 T 已交付」），本批一起补上。

## 步 V 的读数之一：授权写端的串行靠父行锁，而 next-key 那句单独也成立

第 1 格（同键两发 `add_grant`）：B 等了 0.61s（断言下界是 A 的持锁 0.6s）、落 `already`、
`job_id is None`、库里恰好一行（grant id 6）、幂等键恰好一条
`acl_recompute:grant_added:12079:grant:6`。⇒ 生产通路上真正串行的是 `_lock_document` 那把
**文档父行锁**，那条 `(document_id, principal_type, principal_ref)` 唯一索引今天仍是兜底而不是
常态路径。同一格还第一次用真库读数把「锁定读不受该事务一致性读视图约束」钉住：B 的视图建立在
A 提交**之前**（B 的第一句是角色闸那句 `SELECT user`），而它的 `_find_grant` 仍回读到 A 那一行——
与下面读数之二第 2 格是同一件事的两面（那一格证快照读**会**读旧值）。

第 2 格把 `grants.py:455-478` 那句 next-key 主张**单独**量出来（按住一行**不存在**的键、不经
`_lock_document`，另一条连接插同键）：等满 2.02s 拿 `OperationalError 1205`，且放锁后那一行没进去。
⇒ 那句「让『查了再插』是原子的」为真，**两层保护各自成立**（父行锁 + next-key），而不是只有第一层。
若量反了，要改的是 docstring（「靠唯一索引兜」）而不是代码——本轮只测不修。

第 3 格（撤→加同键）：两个 grant id、三条键有序
（`…grant_added:{doc}:grant:{old}` / `…grant_revoked:{doc}:grant:{old}` /
`…grant_added:{doc}:grant:{new}`）⇒「同一文档先撤后加不能折叠成一条」第一次有真库读数（替身级是靠
数条数证的，而 SQLite 上没有行锁，两支其实从未真的并过）。
第 4 格（两发撤同一条）：第二支落 `ABSENT`——**断的是分类不是作业条数**：两支若都「撤成功」，两条键
相同会被 `(tenant_id, dedupe_key)` 幂等吞回一条，账面看着对而实际是**用幂等键遮掉了锁的失效**。

## 步 V 的读数之二：`FOR UPDATE` 序列化写者，但不保证回读拿到新值

第 1 格（正向）：A 按住父会话行，B 等过 A 的提交才拿到序号，账面 `[0, 1]` 不撞死。耗时是承重的——
没有它，「B 立刻拿到 1」与「B 等过锁才拿到 1」不可区分，而前者意味着锁根本没生效。
第 2 格是本轮最值钱的一条**新事实**：B 先做一次普通 SELECT（一致读视图在这一句建立），A 再跑完并提交，
B 随后调 `next_ordinal`——加锁读必然成功，但紧接着那句 `MAX(ordinal)` 读的是旧快照，于是又算出 0，
插入撞 `uq_qa_message_session_ordinal`（1062 而不是留下两行同序号）。
⇒ `records.py` 口径 3 那句「锁是这条的正确性来源」有一句**未写出的前提**：本事务在拿锁之前不得已
建立一致读视图。今天的安全来自 `api/chat.py:_settle_turn` 把 `next_ordinal` 放在该事务**第一条语句**——
是**语句次序**而不是设计。谁为「让调用方先读点别的」把一句 SELECT 挪到它前面，这一格就是他的闸。
第 3 格是对照而非重复：READ COMMITTED 下同样交错**不复现**（`MAX` 看得见刚提交的行）⇒ 那笔账挂在
REPEATABLE READ 上，不在锁上。**不主张生产该换隔离级别**（那是影响整个服务的独立裁决）。
附带一条实测：`str(engine.url)` 把口令渲染成 `***`，照它建第二条引擎报的是 1045 而不是「级别没生效」——
要 `render_as_string(hide_password=False)`。
第 4 格：`MAX + 1` 而非 `count(*)`——删掉中间那一行后序号**不回退**（账面 `[0, 2, 3]`）。
第 5 格给「已认的成本」划上界：锁粒度是**行**，A 按住一个会话时同租户另一个会话在上界 0.4s 内落定，
不等也不报错。否则那句成本就从「单人连续对话」扩大成「全站问答排队」。
第 6 格是一条**否证**：`records.py:135-136` 写着「谓词带 `tenant_id`：锁一个别人的会话行，本身就是
那条越权路径」。真库上的读数是反的——越权那一发**等满 2.03s 拿 1205**（主键等值定位先取到那一行的
记录锁，`tenant_id` 不匹配是服务端在锁**之后**才过滤的），放锁后重跑才看得见谓词真正在做的事：**回 0**
（只挡读数）。于是那句结论比原先更硬：归属判定在 `next_ordinal` 里连**防御性**作用都不剩。
今天不可达（`api/chat.py:200` 的 `load_qa_session` 在起答案线程之前就把越权判掉），按裁决只记账
不改代码；它是一条**未爆的代价**——将来有别的路径（后台重放、P8 机器人入口）把会话 id 直接喂进结算，
「一个外人 id 就能让真主那一发卡住」就从纸面担忧变成可用形状。

## 步 V 的读数之三：1213 量到了，而反序的写者是 PARSE 自己

`activation.py:22-27` 那句「反过来排会与并发跑动的 **ACL 作业**形成环形等待」把风险认在了 ACL 上，
读码 + 真库读数显示**反序者是 PARSE 这一跳本身**：`hop_parse` 的实际次序是
`_write_ir_columns`（UPDATE `document_version`，拿版本行 X 锁）→ `_queue_chunk` / `enqueue`
（INSERT `ingest_job`，经 `fk_ingest_job_document_id_document` 对父 `document` 行取隐式锁）。
正序者是 `activation._read_pointer → _read_version_slot`。两个写者都是生产函数，交错由事件钉住。

实测：`victim='activation'`、`parse_seconds=0.368 / activation_seconds=0.350`——两者都远小于 2s 的
锁超时上界，说明是**死锁检测生效**而不是两支各等满 1205（判据按**错误号** 1213，不按异常类型：
1213 与 1205 同为 `OperationalError`，只看类型会把相反的兩個结论混成一件事）。牺牲者那一支
**整事务**回滚：版本列与它排出的下游作业一起消失。断言写成「恰好一发拿 1213、另一发落定」，
不钉死哪一侧——InnoDB 按 undo 量挑牺牲者，钉固定一侧的用例下次内核换策略就红在量具上。

这一格是**复刻不是 handler 本体**：真跑 `activate_version` 要先造齐「整版已放行」的列，真跑两个
handler 则要撞上「同一文档同时有 PARSE 重放与 INDEX 结算」这个今天没有生产入口的时序（激活只做首版）。
所以它证的是**锁序的形状**，不主张「线上已经死过」。归因修正回填 `rules/ingest.md` 与 `rules/workers.md`。

## 步 V 的读数之四：并发同摘要上传 → 两篇文档、两条 PARSE 键、全程零报错

在册那条推理链（`_has_duplicate` 不带 `FOR UPDATE` → 各建 document/version → 两个 version id →
两个不同 PARSE 键 → 唯一索引永不相撞）第一次有真库读数，**每一环都成立**：

- A 停在 `put_object` 里时 B 跑完：`a=0.253s / b=0.140s`。两发的回执都是 `deduped=False`、
  坐标非空且互不相同（document 12101 / 12102，同一枚摘要 `0ac8ce71…`）。
- 库里**两篇文档**、四条作业键：`parse:69:a1`、`parse:70:a1` 与两条
  `acl_recompute:document_level_changed:{doc}:intake:{version}` ⇒ `uq_ingest_job_tenant_dedupe_key`
  在这一族里**一次都没出场**，「会不会撞 500」那个担忧到此结案：**不撞**。
- B 的 0.140s 远小于 2s 的锁超时上界 ⇒ **两发之间没有任何锁参与**（这个数字只 report 不 assert：
  它不是判据，判据是「B 返回时 A 仍停在 PUT 里」那条 `parked`）。
- 顺序对照（同摘要第二发）：`deduped=True`、四列库内坐标全 `null`、`job_id is None`、库里 1 篇，
  往返 0.021s ⇒ 第 1 组失效的是**窗口**（未提交那行读不见），不是判据本身。
- 竞态之后的第三发：`deduped=True`、行数**停在 2**、键数仍是 4，往返 0.018s ⇒ 窗口是**一次性的**；
  去重既不会把已造成的重复折叠掉，也不会为它补一行。

所以准确说法是「**去重只在两发重叠的那段时间里失效**」，而不是「去重不工作」。代价是双份内容 +
双份解析成本且**零报错**——这正是它难查的原因。三条出路（唯一索引 / 锚点行 `FOR UPDATE` /
对象存储侧幂等）是独立一轮的裁决，它动规矩 14 的键作用域；`_has_duplicate` 走的是
`ix_document_file_sha256`——普通索引、非唯一，所以这一族连「撞死在唯一键上」的兜底都没有。

## 步 V 未验 / 不主张

- **判据一字未动**：`intake.py` 全文件仍零 `FOR UPDATE`。量到的是现状，不是被认可的现状。
  **旁注（2026-12-15 步 AF 加，不改本句）**：这句是第四轮的真值，此后未同步——第五轮步 AE
  把判重的**读法**换成了两条单表锁定读并提到事务首句，`intake.py` 现量两处 `with_for_update()`
  （四条判据仍一字未动，上面那句「三条出路是独立一轮」兑现的是**第四种形状**，三条出路一枚没动）。
  读数与代价（含「排除是 gap 级」「锁等待 → 500」）在 `docs/progress/p6-round5.md` 的「步 AE 的读数」，
  canonical 在 `rules/ingest.md` 的「受理侧的去重窗口」。**别按本句去读今天的 `intake.py`。**
- 竞态窗口由注入缝钉住，**不是**两个真 HTTP 进程对撞；两发共用一具应用与一条引擎（`NullPool` ⇒
  一 Session 一物理连接，这一点是前提而不是假设）。
- 该档**不付 Milvus 也不付百炼**，因此不主张「上传竞态在带索引侧的完整栈上也这样」——那一半没有
  Milvus 参与的结构理由（`api/documents.py` 无向量侧依赖），但理由在本文件是推理不是读数。
- 1213 那一格不复现「桶新字节 + 库旧坐标」那半件（它不走 handler，`ir_objects_in_bucket=0` 就是
  这条的证据）；外推属步 U 第 5 格，不属本格。
- 不主张 MySQL 8.4 之外的版本；不主张生产该换 READ COMMITTED；`next_ordinal` 那句否证**今天不可达**，
  记的是未爆的代价。
- `absent` / `active_version_conflict` 落真库、脏 `principal_ref` 的历史行清点、空白 `query` 的公共
  校验——按用户裁决不进本轮（属第五轮），不是遗漏。

**门禁基线**：`ruff check` 全过、`ruff format` 348 files left unchanged、`mypy src` 174 files 无问题、
`make test` **5193 passed / 14 skipped in 80.19s**。**passed 数与步 U 之后一字未动**（5193）——
本步新增的 14 格（4 + 6 + 3 + 第 9 格那 1 格）全在默认 skip 的模块里；skipped 由 11 → **14**，
三个新文件各贡献一条模块级 skip，这是**有意的静默**（规矩 24）。
`src/kb/` 本步**一个字节未动**，所以三张 AST 提交点配额表（HTTP 两处 / worker 四处）不必改也未被碰——
「一字不动」在这里是结构事实，不是「改了又改回来」。

## 步 W 的前置与量具

- **端点 `GET /v1/jobs/{job_id}` + 服务层窄读 `services/ingest/progress.py`**（新文件），挂载点在
  `api/router.py` 的 `acl_router` 之后。它是本轮**唯一动 `src/kb/` 的一步**，所以也是唯一要过
  「三张 AST 配额表一字不动」这项复验的一步。
- **真库那一发不打 HTTP**（量具取舍，写在 `tests/test_api_jobs_mysql.py` 的模块 docstring）：枚举列的
  读写发生在 SQLAlchemy 结果处理器里，与信封隔着三层；信封那侧已被替身级 27 条覆盖，真库多出来的只有
  **方言**。把 `TestClient` 接到真 MySQL 需要 `create_app` 的第二套注入（本轮没有这个缝），换来的只是
  同一个断言换个入口再跑一遍。所以本文件只取「只有真库给得出」的四件，一件不与替身级重复。
- **前置仍然只有 MySQL**（`*_mysql.py` 档，模块级 skip 允许）：主栈 `kb-mysql` 里那枚 scratch 库
  `kb_p6r4`，租户固定 `990_107`，清场只按本文件租户删。凭据取法与步 T 逐字相同
  （`docker inspect` 读容器 config，**不读 `.env`、不回显值**，本步印出的是
  `user_len=2 pw_len=24 db_len=2`）。

## 步 W 的读数之一：规矩 11 那句在真 MySQL 上不成立——症状是静默，不是 500

CLAUDE.md 规矩 11 与 `.claude/rules/*` 反复写的那句「**枚举列的读路径在行加载期抛裸 `LookupError`，
而 `core/errors.py` 只映射 `AppError` ⇒ 用户侧 500**」此前只有 SQLite 读数。2026-12-14 第一次在真库上
量，**结论是那句只对替身成立**：

- **机制**：MySQL 方言把通用 `sqltypes.Enum` 适配成 `mysql.ENUM`（`dialects/mysql/base.py:1239`
  的 `col_type_map`），而 `mysql.ENUM._object_value_for_elem`（`dialects/mysql/enumerated.py:96-104`）
  对空串**直接放行**——上游注释写明这是 MySQL 自己的截断行为。
- **两方言的两个答案**：SQLite 侧脏值原样留着（那列本来就是 `VARCHAR`）→ 处理器查不到 → 裸
  `LookupError` → 500；MySQL 侧脏值被折成 `""` → 处理器**故意放过** → 一个合法-looking 的 `str`，
  谁都不报错。
- **真库逐字读数**（`tests/test_api_jobs_mysql.py`）：整实体读回来 `entity read: '' str`；
  `"" not in {m.value for m in JobStatus}` 成立，即它**不等于任何一档**；
  `dialect_impl(Enum) is 通用 Enum` → **False**（适配确实发生了）。同一条用例配「合法值仍返回枚举成员」
  作正对照（`entity.status is JobStatus.PENDING`），证明处理器没被整体关掉——所以那是空串这个值的
  特例，不是「MySQL 压根不校验」。
- **所以坏形状是沉默而不是噪声**：这一行读得出来、却不等于任何一档，下游任何 `if status is X` 都静默
  落空。窄读那一条**同一行**给出可归因的 409（`ConflictError`，`detail` 逐字
  `{"job_id": …, "column": "status", "value": ""}`）。**修法因此更有必要，症状描述要收窄。**
- **裁决：改文档，不改代码。** 按「量到主张不成立 → 改文档」那条走，把规矩 11 的症状限定到 SQLite，
  同时补上 MySQL 那一支。已回填四处：`CLAUDE.md` 规矩 11（唯一真值）、
  `services/ingest/progress.py` 模块口径三、`tests/test_api_jobs_mysql.py` 的两格、
  `rules/http-entry.md` 的步 W 一节。**同步债登记在下面「步 W 未验 / 不主张」第 5 条**——
  全仓批量改措辞不在本轮做，那会把一步的读数摊成一次无人复核的大改。
- **顺带量掉的两条挂着的主张**：
  1. `CAST(enum_col AS CHAR)` 回的是 **value 串**（`embed` / `pending`）而不是 ENUM 磁盘上的序号。
     这是「窄读 + 自己 `JobKind(...)`」整套读法在 MySQL 侧的**地基**——若它回 `1`，每一发进度读都会
     409。SQLite 上那句 CAST 是恒等变换，所以此前从没量过。
  2. `2**70` 作 BIGINT 比较：真 MySQL 谓词**恒不成立**（`count(*) = 0`），不是在绑定期报错。
     两方言对外都是 404 而**理由不同**（SQLite 抛绑定期 `OverflowError`，必须靠 `_is_plausible_id`
     短路才到得了 404）——这句话只有两边都跑过才写得出来。`rules/http-entry.md` 步 E 那句
     「真 MySQL 上到底是哪种下场未验」因此改成实测。
- **另一件必须写白的可达性**：本库默认 `sql_mode` 含 `STRICT_TRANS_TABLES`，成员外的枚举值
  **写不进来**（真库报 **1265**，`Data truncated for column 'status'`）。所以「窄读 → 409」那一支在
  「严格模式的真库 + 我方写路径」上是**不可达**的；它防的是非严格模式的部署，以及迁移删成员后留下的
  历史行（后者是主路径）。不写这一句，读者会以为那个 409 是白写的防御。

## 步 W 的读数之二：端点落地的形状（替身级 27 格 + 真库 6 格）

- **替身级**（`tests/test_api_jobs.py`，**27 passed**）：九键逐一在场且三类列（`payload` /
  `dedupe_key` / `last_error`）不外发、跨租 / 不存在 / 软删 / 越界坐标**同一句 404**、
  脏枚举 409 且 message 点名列名、401/403 两支、`job_id=True` 那条 `bool` 单挡、
  路径参数带 `le=BIGINT_SIGNED_MAX` 而**不带 `strict=True`**。
  **「不取 `FOR UPDATE`」由 AST 用例钉**（照 `list_grants` 的先例）——那句是形状断言，
  在 SQLite 上跑不出阻塞，所以它归替身级而不是真库档。
- **真库**（`tests/test_api_jobs_mysql.py`，**6 passed / 1.61s**）：上面读数之一那四件 +
  软删隐身（**另一条连接**看得见我方 UPDATE，`NullPool` 保证这一点是前提而不是假设）。
- **零新提交点**：端点走 `get_session`，所以 HTTP 侧配额表**不必改**。这一句要用变异证明它是闸在起作用
  而不是恰好没配闸：临时在 `api/jobs.py` 加一处 `commit()` → 红话逐字
  「**api/jobs.py 提交了 1 次，配额是 0**」；临时给 `workers/hop_parse.py` 加一处提交 →
  「**hop_parse.py 的事务调用是 (1, 0)，配额是 (0, 0)**」。两处各弄红一次并**复原**（新文件未被跟踪，
  `git checkout` 接不住，改用字符串撤销后 grep 验证无残留）。第三处变异是 `_CALLS` 删掉
  `GET /v1/jobs/{job_id}` 那一发 → 「**请求形状表与实际端点不同集：缺
  ['GET /v1/jobs/{job_id}']**」——**是红，不是静默跳过**（验收项 4）。
- **反证（验收项 6）**：把 `MYSQL_PORT` 指到不存在的端口 ⇒ **6 errors 而非 skip**，红话是
  `OperationalError: (2003, "Can't connect to MySQL server on '127.0.0.1' …")`，指向连接层而不是断言。
- **文档与配置的级联**：`docs/api.md` 新节（字段表九行 + 四条口径 + 失败码表 401/403/404/409/422/500）、
  文首「已交付」报进第四轮并删掉「今天也没有读作业进度的端点」、`conflict` 与 `not_found` 两行改口、
  那条在册欠账从「作业进度的读端」改写为「读端只到进度，不到原因，也没有出口」。
  **四处「九个」→ 十枚全无机器闸**（`docs/api.md:56`、`docs/api.md:866`、
  `tests/test_api_docs.py:152`、`README.md:562`），只能人核 + grep：
  `grep -rn "九个端点\|九枚端点" docs/ README.md tests/` → **空**；
  `grep -n "读作业进度" docs/api.md` → 只剩新写的那一节。
  `docs/api.md:477` 那句「九个**键**」是响应体键数，不动。
- **覆盖率**：`api/jobs.py` 与 `services/ingest/progress.py` 逐文件 **100%**（定向
  `pytest --cov=src/kb --cov-report=term-missing`，不按模块名传）。
- **门禁**：`ruff check` 全过、`ruff format` 352 files left unchanged、`mypy src`
  **176 source files** 无问题（174 → 176 是本步那两个新文件）、
  `make test` = **5220 passed / 15 skipped**（两通分别 75.74s / 92.71s，**墙钟随负载抖，计数才是口径**）。
  相对步 V 之后（5193 / 14）是
  **+27 passed / +1 skipped**——那 27 格正是替身级新文件（真库 6 格在默认 skip 里），多的那条 skip
  逐字点名是 `tests/test_api_jobs_mysql.py:59`，**有意的静默**（规矩 24）。

## 步 W 未验 / 不主张

- **端点本体没在真 MySQL 上打过一发 HTTP**。真库那 6 格走的是服务层直调（`read_job_progress`），
  信封、依赖注入、身份接缝与路由树只在替身级证过。「作业读端在真库可用」这句**只到服务层**。
- **`_is_plausible_id` 与 `le=` 那道上界不是防截断**（步 E 那句旧理由已按实测改掉）：真 MySQL 上越界值
  既不 1264 也不静默截断，它只是匹配不到。保留它的理由是「`ValueError` 不是 API 面」（规矩 21）
  加上 SQLite 侧的绑定期 `OverflowError`——**同一道闸，两个方言的理由不同**，别写成一条。
- **失败原因是范围不是遗漏**：`last_error` 不外发（它的逐字形状折进了对象存储坐标，正是 `a9523b5`
  从响应里摘掉的东西）。要让调用方按原因分支，得先给 `workers/runner._failure_text` 补一个
  `AppError.code`——那是规矩 10 的留痕口径变更，属独立一轮。
- **授权只到「同租户 + 文档未软删」，没有 per-user**。这是本仓第一处把作业坐标翻成文档坐标
  （`document_id` / `version_id` 外发）的通路；owner 粒度归文档读端那一轮，接它时必须一起想清楚，
  否则两处可见性口径分叉。**无角色闸是判定而不是遗漏**：作业行本身不含内容，读它不构成越权读取，
  而外发 `document_id` 的风险由租户 + 软删两道担着（`rules/http-entry.md` 步 W 一节第 2 条）。
- **已记录的同步债（步 Y 统一改口，不在本轮批量改）**：规矩 11 的旧症状描述还散在
  `src/` 约 20 份文件的 docstring、`.claude/rules/{acl:145, indexing:63/114/166, workers:250/286}`、
  以及历史台账 `p6-round2.md:79` / `p6-round2-readings.md:247` / `p6-round3.md:393`。
  **窄读纪律本身一字不变**，变的只有「不窄读会怎样」那句症状——历史台账是当日读数快照，不回改；
  `src/` 与 rules 那批要在步 Y 逐处核过再改，一次批量替换会把「哪处有实测」这个线索一起抹掉。
- **`CLAUDE.md:24` 的 `rules/ingest.md` 索引行已跟着改成四件**（补「作业进度的唯一窄读」），
  因为本包从四个模块变成五个。除此之外没做全仓措辞统一——理由见上一条。
- 不主张 MySQL 8.4 之外的版本；不主张「非严格模式部署上就是这个形状」（1265 那一格证的是**默认
  严格模式拒绝写入**，非严格模式的空串是**另一条**用例用 `set session sql_mode` 造出来的）。

## 步 X 的前置与量具

四样前置第一次同时在场（前三轮的 `*_server.py` 走的是整套 `make up-local-stack`，本轮只缺一员）：

| 依赖 | 来源 | 本轮读数 |
|---|---|---|
| MySQL 8.4 | 主栈容器 `kb-mysql`（复用，未新起） | scratch 库 `kb_p6r4`（步 W 升到 head 的那份） |
| RustFS | 主栈 `kb-rustfs` @ `127.0.0.1:9000` | 桶 `kb-stepx-ttfb` |
| Milvus v2.6.8 standalone | **只跑第二个 compose project**（`docker/milvus.yml`，自带 etcd + rustfs + standalone） | `http://127.0.0.1:19530`，集合 `xprobe_ttfb` |
| 百炼 | 探针自己经 `.env` 读到（口径 2），代理不读不回显 | 进程环境只 export MySQL / S3 / Milvus 三组 |

不起整套隔离栈是判定不是省事：本轮缺的只有索引那一员，MySQL 与对象存储主栈里就有真值。**代价写在
文末运维账**——拆栈要拆两个 project，且第二个的 `down` 必须带同一套插值变量。

**两条处方形状相反，别猜**：

- **桶要自己建**。`api/documents.py:30` 明写「不建桶（`s3.ensure_bucket` 仍零生产调用方），桶由部署侧
  预置」，所以 `--seed` 真上传之前必须先 `ensure_bucket`，否则第一发是 502 而不是 200。本轮由 `/tmp`
  里的一次性前置脚本建（探针自己不建，它只管问答那一发）。
- **集合不许手建**。`services/indexing/vectorize.py:235` 的 `ensure_collection` 由 EMBED 跳自建；
  手建等于绕开「声明维度与实际向量长度对不上」那条真会炸的路径，量到的就不是生产形状。

坐标也由脚本灌（`tenant 990115` / `user 59` / `kb 156 报销与出差`）——**探针刻意不建租户**，
`check_coordinates` 只读不写，三枚窄 SELECT 各取 `id`。另建一枚空库 `kb 157` 专为退 1 那一发。
语料是四节「差旅与报销制度」的 markdown，真跑切成 **3 块**（`version_id=95`、`is_active` 全 1、
ordinal 0..2、估算 token 244；`document.title` 落的是文件名 `kb_stepx_corpus` 而不是正文首标题，
那是受理层的标题口径，本轮未查）。

## 步 X 的读数之一：首字节与 meta 帧逐字相同——这把尺子的要害成立

退 0 那一通（`--seed` + `--repeat 3`，每发新会话）。readyz 2.77s（**不计入任何时刻**）；
灌种子 HTTP 200 → document 12131 / version 95 / `status=parsing`；排空
`rounds=60 claimed=6 succeeded=6 failed=0 reclaimed=0 aborted=0`——回库点名正是
parse / acl_recompute / chunk / embed / index / acl_recompute 六条（`id 12210..12215`），
**步 K 补的那三条排点第一次以真行形状对上**，且 `acl_recompute` 两条各 1 次尝试全成功。

| 发 | 首字节 | meta 帧 | 首个带正文 delta | 末帧 | meta→正文 | delta 帧 | 正文字符 | 字节 |
|---|---|---|---|---|---|---|---|---|
| 1 | 0.287 | 0.287 | 1.866 | 2.906 | 1.579 | 37 | 141 | 2967 |
| 2 | 0.053 | 0.053 | 1.395 | 2.460 | 1.342 | 36 | 141 | 2935 |
| 3 | 0.056 | 0.056 | 1.298 | 2.224 | 1.242 | 33 | 138 | 2821 |
| 聚合 | 0.053 / 0.056 / 0.287 | 同左 | 1.298 / 1.395 / 1.866 | 2.224 / 2.460 / 2.906 | — | — | — | — |

（聚合三列依次是 min / median / max。）

- **三发的「首字节」与「meta 帧」逐字相同**。这不是巧合而是可核对性：`_run_turn` 的次序是
  「会话行 → 问题行 → `RelayHead` → `run_answer`」（`api/chat.py:352`），首字节就是 meta 帧的第一枚
  字节。报告里并列这两列**就是为了证这件事**——它一旦不等，说明有别的帧抢在 meta 之前落地，那是契约变更。
- 于是「首个带正文 delta」才是业务意义上的 TTFB；「首字节」量的是响应头之后的第一段字节，**不含上游**。
- run 1 的 0.287s 比后两发高一个量级，**未拆开归因**（首发的连接与线程池预热是最省的猜想）。
  只能写成观察，不能写成「首热 = 230ms」。
- `meta→正文` 1.24~1.58s 是「检索 + 生成首字」的**合计**，本探针拆不开两者。对照上一轮
  `/v1/search` 端到端 9 发的 0.372~2.000s（`rules/model-access.md`），两个区间**重叠**——
  所以这组数**不支持**「生成首字另外加了一秒」这种读法，减法不是归因。

## 步 X 的读数之二：少一行 INSERT，首字节没有可辨变化

`--reuse-session` 让第 2、3 发带上首帧的 `session_id`，服务端因此不写会话行、只写问题行
（readyz 2.71s，同库同语料）：

| 发 | 首字节 | 首个带正文 delta | 末帧 | meta→正文 | delta 帧 | 字符 | 字节 |
|---|---|---|---|---|---|---|---|
| 1（新会话） | 0.138 | 1.572 | 2.592 | 1.434 | 38 | 139 | 2987 |
| 2（续聊） | 0.060 | 1.259 | 2.240 | 1.199 | 35 | 141 | 2903 |
| 3（续聊） | 0.076 | 1.492 | 2.581 | 1.417 | 41 | 163 | 3204 |

续聊两发的首字节（0.060 / 0.076）与上一通首问的第 2、3 发（0.053 / 0.056）**同量级且分不出高低**。
所以探针 docstring 第 1 问那句「首字节是两行 INSERT + 线程调度 + 帧装配的成本」里，
**「两行 INSERT」不是可分辨的那一份**——少掉一行，首字节不动，它量到的更像「起线程 + 拿一次连接」
的下界（几十毫秒级）。按「量到主张不成立就改文档不改代码」处置：docstring 那句话已加上这条否证，
并把「成本」降格为「包含但不主导」。**逻辑一字未动**（这是读数层的措辞，不是判据）。

## 步 X 的读数之三：三态退码各一发真读数

验收项「报三态与退码」到位——**0 / 1 / 2 三个真退码都拿到了，且 1 与 2 不合并**：

- **退 2（前置不齐）**：把 `MYSQL_PASSWORD` 指成空口令撞主栈 ⇒
  `前置不齐：数据库读不通 -> OperationalError`。它同时反证 preflight 的另外三支（无 curl /
  `--repeat < 1` / `DASHSCOPE_API_KEY` 空白）都没拦下这一发，也就是**那一串次序是真跑出来的**，
  不是只写过没跑过。`Settings` 构造期被拒与空 key 两支是同一分支族，本轮**没有单独跑到**——
  别把「退 2 拿到了」读成「退 2 的三支都拿到了」。
- **退 0（VERDICT ok）**：上面读数之一那一通。
- **退 1（VERDICT refused）**：打空库 `kb 157`（有主体、有租户、零内容）——
  `run 1: refused | 首字节 0.145s | meta 0.145s | 首个正文 delta —— | 末帧 0.725s | delta 帧 0 |
  正文字符 0 | 字节 430`，注话逐字是「只有终帧没有正文 delta ⇒ 这一发是拒答，第二问未量到
  （该查索引里有没有可召回的内容，不该查帧装配）」。**这条兑现了口径 4**：拒答不是失败，
  也**不许**写成「端点不发 delta」——端点发了 meta 与终帧（430 字节在场），只是没有内容 delta。
  未量到的那一列在报告里是 `——` 而不是 0（`aggregate_of` 让空列整列消失）。

**量具的离线面**：`probe_first_token_read.py`（判定层，纯函数）+ `probe_first_token.py`（触网层 + CLI），
78 条离线用例（`tests/test_tools_probe_first_token.py`）。拆两份的方向与 `probe_chat_model` /
`probe_chat_read` 一致——依赖单向，判定层不 import 通路层，入口再导出公开名。
**触网那四段（`spawn_server` / `run_streamed` / `upload_seed` / `run_worker_drain`）没有离线覆盖**，
这是范围不是遗漏（口径 6：不进 `make test`）。

五格变异各故意弄红一次并**按校验和复原**（新文件未跟踪，`git checkout` 接不住——见运维账）：

| 变异 | 红在哪条 |
|---|---|
| 空串 delta 当「带正文」 | 2 failed（`test_an_empty_delta_is_not_the_first_content_delta` + `test_a_delta_without_a_text_key_reads_as_empty`） |
| 拒答并入断流（`REFUSED` → `ABORTED`） | 2 failed（判定那条 + 报告注话那条） |
| 聚合空列填 `(0,0,0)` | 1 failed（`test_a_column_without_any_reading_disappears_instead_of_being_zero`） |
| 退 2 并入退 1 | 1 failed（`test_the_exit_code_separates_did_not_measure_from_could_not_run[outcomes6-2]`） |
| 偶数中位数取上中位 | 1 failed（`test_the_median_averages_the_two_middle_values_of_an_even_run`） |

**五格各红在自己的用例上、互不重叠**——这是「报告看起来合理但数字是错的」那一族 bug 唯一的防线。

## 步 X 的前半：`chat.py:256` 从「由代码顺序保证」升成「由用例保证」

两条新用例（`tests/test_api_chat.py` 23 → **25 passed**）：

- `test_a_thread_failure_before_the_head_is_an_envelope_with_its_own_code`——让答案线程在**首帧之前**
  就投 `RelayFailure`（注入的闸断在第一行 INSERT 上，抛 `NotFoundError`），断响应是信封且
  **状态码与 code 跟着异常本体**（404 而不是 500）。
- `test_the_head_peek_passes_a_head_through_and_refuses_any_other_first_event`——正对照
  （`RelayHead` 原样通过）加「别的的首事件一律拒」，钉的是那条 `RuntimeError`（规矩 21：它不进
  `AppError` 映射表 ⇒ 生产侧 500 + 日志）。

两格变异复验（改完立刻 `git checkout --` 复原，`chat.py` 与 HEAD 逐字一致）：

- 把 `raise event.error` 换成裸 `RuntimeError` ⇒ **2 failed**，红话逐字
  `AssertionError: {"success":false,"data":null,"error":{"code":"internal_error","message":"服务内部错误"}}`
  / `assert 500 == 404`（`tests/test_api_chat.py:744`）。**这一格就是那条主张的牙齿**：
  「原样上抛，不翻译」如果被折叠，404 就说成了 500。
- 删掉「首帧之前投了别的东西」那一支 ⇒ **1 failed**，红话 `DID NOT RAISE RuntimeError`。

**`src/kb/api/chat.py` 一字未改**——这一步补的是覆盖，不是判据。`chat.py` 的缺失行从 6 降到 **3**
（`110 stmts / 3 miss / 97%`），仍缺的 `283` 与 `294-295` 在 `_frames` 里（`take()` 回 None 的
空转支、以及「第二次 `RelayHead`」那支），**与 `_await_head` 无关**——别把「peek 那支没覆盖」
这句残留到本轮之后。

## 步 X 的门禁与配额表

- `ruff check src tests` 全过；`ruff format --check` **355 files already formatted**（352 → 355 =
  探针两份 + 用例一份）；`mypy src` **no issues in 178 source files**（176 → 178 是本步那两个新文件）；
  `make test` = **5300 passed / 15 skipped**（步 W 之后 5220 / 15 ⇒ **+80 passed、skipped 一字未动**：
  78 格离线判定 + 2 格 chat 新用例，本步没有新增受门控的文件，所以那条「有意静默」这次不在场）。
  计数是口径、墙钟不是：同一份树两通 **77.52s / 154.16s**（后一通与拆栈并发跑）。
- **三张 AST 配额表一字未动**：`git status --short` 里 `tests/test_app.py` /
  `tests/test_workers_claim.py` / `tests/test_process_worker.py` **都不出现**，`src/kb/` 只有两枚
  `??` 的新工具文件——本步业务侧零改动，HTTP 提交点仍是两处、worker 提交点仍在 `workers/` 里。
  配额表不红，因此这里不需要「各故意弄红一次复验」（那是步 W 加端点时的验收项 3）。

## 步 X 未验 / 不主张

- **这不是容量结论，也不是 P50**。三发同库同问句、本机回环、同一个上游档位；`--repeat` 抬到几十
  才谈得上分位数，本轮没做（口径 3）。
- **首字节的构成拆不开**：读数之二只证「少一行 INSERT 不改变它」，**没有**证「它主要是线程成本」——
  要给这一格上机器，得在 `api/chat.py` 里加计时点，那是改代码，本轮不做。
- **检索与生成之间的缝没有**：`meta→正文` 是合计。别拿它减去上一轮 `/v1/search` 的数当「生成首字」——
  两次跑的上游负载、语料、集合都不一样，区间还重叠。
- **退 2 只跑到三支里的一支**（库读不通）；`Settings` 构造期被拒与 `DASHSCOPE_API_KEY` 空白两支
  有离线用例、无真跑读数。
- **`STREAM_ERROR` 与 `NOT_SSE` 两态本轮没有真样本**（要上游流内失败 / 首字之前失败各造一发）。
  离线用例覆盖了判定，真依赖上没量到就不写。
- **退 1 那一发用的是空库**，不是「有内容但召不回」——后者要权限或质量条件，本轮没造。
- 不主张撤销可见性与 Lite 等价（规矩 13）；不主张答案质量（探针只报字符数与帧数，正文不回显，口径 5）；
  不主张 `ping` 帧会被上游触发（`model-access.md` 那条「有名字无发射点」未变）。

## 运维账与流程账（不是本轮交付，但本轮读到）

- 主栈 `kb` 库**落后 head 四枚迁移**（本轮用的 `kb_p6r4` 是新升到 head 的）。
  要不要在主栈跑 `make migrate` 归用户决定——它会改 `kb` 库的表结构，不在本轮授权范围内。
- **`docs/progress.md` 那两张表会漏改其中一张**（2026-12-14 步 W 读索引时发现，同批改掉）：
  步 V 的提交更新了「去哪一份里读」那行，却把「历史轮索引」里 P6 四轮的最后一句留在
  **「V~Y 待办」**，而同一提交自己写着步 V 已真跑。**没有机器闸**（`test_api_docs.py` 只管 `docs/api.md`）。
  形状与步 U 那次「文件头状态行漏改」同源：**索引里同一个事实写了两处，而改的时候按上次的记忆只动了一处**。
  往后的做法：改 `docs/progress.md` 时把两张表**当一处改**，或在台账里给「待办」那句留一个
  跨文件可 grep 的哨兵（**步 Y 判定：不加闸**，理由在「步 Y 未验 / 不主张」第 3 条）。
- **本轮欠的那笔「代价」已付：拆栈要拆两个 project**（2026-12-14 步 X 收工跑完，兑现上面
  「步 X 的前置与量具」那句承诺）。`docker compose ls -a` 里本轮起过的是
  `kbstepx-srv`（config `docker/milvus.yml`），主栈 `biz_km` 与别家 worktree 的 `kbrj` 一字未动。
  `down` 必须带**同一套插值变量**（`-p kbstepx-srv --env-file /tmp/kb_stepx_milvus.env`）——
  少了它插值出不来，红话指向卷而不是指向你没带 env。三件容器 + `kbstepx-net` 一并清掉。
  **`down` 不删命名卷**：`kbstepx-srv_{etcd_data,milvus_data,rustfs_data}` 三枚在 `down` 之后仍在
  `docker volume ls` 里，要 `docker volume rm` 指名（上面那笔「孤儿」教训原来不只网络一种形状）。
  **清 `/tmp/kb_stepx_*.env` 排在拆栈之后**（`rules/environment.md` 步 S (d) 那条：compose 已把
  `.env` 的值注入容器 config，插值期还要读它）。
- **未跟踪文件的变异复验接不住 `git checkout --`**（2026-12-14 步 X 踩到，流程债）：
  `probe_first_token_read.py` 当时是 `??`，`git checkout -- <file>` **静默无操作**——不报错、也不还原，
  症状是五格变异叠在同一份文件上跑（FAILED 列表出现「上一格的用例也红了」的串味）。
  改用「反向字符串替换」复原又撞上第二件事：**撤销锚点在变异之后不再唯一**（把 `REFUSED` 改成
  `ABORTED` 后，那句锚点有两处匹配），于是复原中断在中途，落出 `return Outcome.ABORTED` 这种
  既非基线也非变异的第三种形状。**往后的做法**：变异前 `cp` 一份基线到 `/tmp`，每格跑完 `cp` 回去并
  **比 sha256**（`git diff --quiet` 对未跟踪文件同样无效，不能当校验）。tracked 文件仍走
  `git checkout --` + `git diff --quiet` 复验（本轮 `chat.py` 那两格就是这么收的）。
- **`ingest_job` id 12196 那行 `status=''` 已归因**（不再是未知现象）：那是步 W 的用例用
  `set session sql_mode=''` 造出来的脏行（同库 `kb_p6r4`，见上面「步 W 未验」最后一条），
  不是 MySQL 8.4 自己把枚举列写成空串。步 X 清坐标时顺手回读撞到它，所以在这里点名挂着，
  免得下一轮把它当新现象再查一遍。**它仍在库里**——步 Y 复核时把这句「scratch 库随拆栈一起处理」
  **判作废**：那枚库在主栈 `kb-mysql` 里，而主栈不许碰，所以它不会随任何一轮的拆栈自己走；
  处置已升级成交给用户裁的运维项（见下面 teardown 一节）。
- **把 stderr 丢进 `/dev/null` 的查询不是「空结果」而是「没查」**（步 X 同一条流程债）：
  一次 `docker exec mysql mysql -e ...` 里 `chunk.document_version_id` 拼错列名，
  真话是 `Unknown column ...`，被 `2>/dev/null` 吞掉后读成「库里没有块」，进而差点把
  「语料切出 3 块」这条读数写成 0。此后跑真库对账一律**不吞 stderr**，且先 `describe` 再取列。
- **`CLAUDE.md:197` 那句「未收口条目不在文件末尾」对 `ingest.md` 不成立**（它的
  「### 仍未落的」就是最后一节，2026-12-13 步 I 起就这样）。本轮照它所属小节续写，没做搬迁；
  要么改 CLAUDE.md 那句措辞、要么把 ingest.md 那节挪进正文。**步 Y 选前者**：那句话的本意是
  「别按位置找」而不是「不许有最后一节」，而搬动会打断若干指向小节名的指针（判定全文在闭环清单第 4 条）。

---

## 步 Y 的闭环清单（文档口径收口，零代码改动）

顺序照 `kb-round-closure`：索引 → 本台账 → rules → `docs/api.md` → `CLAUDE.md` → README。
**改动全部落在文档与 docstring**；`src/` 那 18 个文件只有注释与 docstring 变化（下面第 3 条给机器证明）。

1. **`docs/api.md` 的并发族条目改口**（`:900-913`）。此前它写着「按裁决整族排除」，那句话本轮作废——
   改成「已拿到读数」并列四件量具（`test_worker_processes_mysql.py` / `test_worker_lease_mysql.py` /
   `test_ingest_hop_race_mysql.py` / `test_api_documents_race_rustfs.py`）+ **仍未量的三件逐条点名**
   （真进程里心跳线程推 `locked_at`、handler 体内的并发、INDEX 那一支 `rejected`）+ 三条出路属第五轮裁决。
   那句「不是没跑过，而是没跑这一族」因此**改了判**：它现在说的是没跑**某个交叠面**，不是整族。
2. **rules 回填四处 + 一处故意不改**：
   - `acl.md:143-148` 规矩 11 那句收窄成分方言，并写明**空串那一支在 `user.role` 上没单独量过**
     （它是 `ingest_job.status` 那格读数的同一机制，别当本列的实测引用）。
   - `indexing.md` 跨层规矩段拆两支（含「而是**根本不发生**」）、`cast(..., String())` 的理由改为
     两支并列、`knowledge_base.status` 那句同样两支。
   - `workers.md:249-252` 窄读理由改方言并列；`:375-377` 那句自相否证收窄为「PARSE / CHUNK 两支
     步 L 已落真库，**仍未落的是 INDEX 那一支 `active_version_conflict`**」——它此前与同文件
     「步 L 的 L1」那节互相否证，`CLAUDE.md` 现状段还专门写了「已作废」。
   - `environment.md` 新增一条拆栈读数（`compose ls -a` 才看得懂 project ↔ config 归属；`down`
     同样要带 `-p` + `--env-file`；**`down` 删容器与网络但不删命名卷**，所以「孤儿只剩网络」只适用于
     `down-local-stack` 那一型）。
   - **故意不改**：`workers.md:286`「窄读去 cast → 1 红（红话正是裸 `LookupError`）」。那是 SQLite
     上的一次真读数记录，不是普适主张；把它「修正」成两支会抹掉一条实测的出处。**读数照原样留着，
     主张才收窄**——这一处如果顺手批量替换就会改错。
3. **规矩 11 的批量同步债已清，且分两层复核**（28 处候选，逐处判定，无 sed / 无正则替换）：
   - 26 处改（`src/` 18 个文件的 docstring 与注释）、2 处判**不动**：`workers/runner.py:249` 那枚
     `LookupError` 是代码（「kind 没有 handler」的自抛，与枚举读路径无关）；
     `services/ingest/progress.py:31` 早已写明两支并带真库出处。
   - **我在复核里剥掉了 15 处未兑现的出处标签**：那批改写把「2026-12-14 真库读数」挂在了
     `chunk.kind` / `document_version.status` / `user.role` / `acl_grant.principal_type` 等列上，
     而**真库那格只量过 `ingest_job.status`**。按规矩 10（码之间不许互相顶替）与规矩 24，
     「同一机制」不能写成「本列实测」——一律改成 `规矩 11` 指针，出处只留在 `progress.py` 与
     `CLAUDE.md` canonical 两处。同批补了一处漏网：`citations_rows.py:167` 的 `live_titles`
     只说了 SQLite 那半，现改成两支（「SQLite 侧没有 500 的面，MySQL 侧也没有静默空串混进引用集的面」）。
   - **机器证明「只动了 docstring」**：把每个文件的模块/类/函数 docstring 常量置空后比对 AST 转写
     （`ast.parse` + `ast.dump`），18 个文件与 `HEAD` 逐字节相同 ⇒ 语句结构、字面量、签名一处未动。
     这条比人工扫 diff 强，且它挡的正是这一族最怕的「顺手改了行为」。
   - 四道门禁复跑（含上面那两处收口）：`ruff check` 全过、`ruff format --check` 355 files already
     formatted、`mypy src` 178 文件无问题、`pytest -q` **5300 passed / 15 skipped / 88.88s**
     ——与步 X 的 passed/skipped 计数一字不差（墙钟仍不是口径：同一棵树本轮读到 77.52 / 88.88 / 154.16s）。
4. **`CLAUDE.md` 三处**：现状段补步 X（探针、首字节与 meta 帧逐字相同、`--reuse-session` 那条否证、
   `chat.py:256` 升成用例保证）与「债已清」；仍在后面那串补上**真进程里心跳推 `locked_at`** 与
   handler 体内并发两件；`:204-206` 那句「未收口条目绝大多数不在文件末尾」补上判定——
   **`rules/ingest.md` 是例外**（它的「### 仍未落的」自 2026-12-13 步 I 起就是最后一节），
   本轮选择**改 CLAUDE.md 的措辞、不搬那一节**：搬动会打断若干指向小节名的指针，而那句话的本意
   是「别按位置找」，不是「不许有最后一节」。
5. **README 五处过期断言**：`:27`「今天还没有任何端点读 `ingest_job`」与 `:43` 自相矛盾 → 改为指针；
   `:52`「**仍未跑过的是并发那一半**」→ 改成第四轮已拿到读数 + 未量三件点名（这是本轮最后一次
   与代码冲突的 README 断言，`grep` 复扫为空）；`:132-139` `api/chat.py` 95%→**97%** 并写明
   256 / 259-260 已由步 X 钉住、剩 283 / 294-295 不是判据欠账；`:141-146` grants 那段由「仍未验」
   换成步 V 的两格真库读数；skip 段由「8 条 / 八枚 / 六个 server」重写为 **15 条 / 十五枚**
   （含 server 那五行里 `[2]` 是 P4/P5 共用一句理由）并保留「跑过一次 ≠ 已验完」。
6. **散文计数复扫**（无机器闸那四处）：`grep -rn "九个端点\|九枚端点" docs/ README.md tests/ .claude/ CLAUDE.md`
   → 只剩两处**描述这次改动本身**的句子（本台账步 W 那条验收记录、`rules/http-entry.md` 步 W
   的连带必改清单），断言式的「九个」已空；`grep -rn "读作业进度" docs/api.md` → 零命中（文首那句
   「今天也没有读作业进度的端点」随步 W 删除，新那节用的是端点名）。

## 步 Y 的 teardown 复核（三张表，2026-12-14 收工时重跑）

`docker ps -a` / `docker volume ls` / `docker network ls` 里**没有任何本轮前缀**
（`kbstep*`、`kbp6` 均零命中）。在场的是：

| 件 | 归属 | 判定 |
|---|---|---|
| `kb-mysql` / `kb-redis` / `kb-rustfs`（+ `biz_km_*` 三枚卷、`biz_km_default` 网络） | 主栈 project `biz_km` | **不许碰**，本轮全程复用未新建 |
| `kbrj-standalone-1` / `kbrj-rustfs-1` / `kbrj-etcd-1`（+ `kbrj_*` 三枚卷、`kbr` 网络） | 另一个 worktree 的 project `kbrj` | 同上，一字未动 |
| `rustfs-meta` | **不属于任何 compose project**：`docker inspect` 无 project 标签，创建于 **2026-12-08 08:00** | 早于本轮，不是残留。核过再判：本轮前缀全是 `kbstep*` |

`docker compose ls -a` 只有 `biz_km running(3)` 与 `kbrj running(3)` —— `kbstepx-srv` 已不在表内，
兑现步 X 那笔「拆栈要拆两个 project」的账。

**`kb_p6r4` 没有删**，这是一个判定而不是遗漏：它是本轮真库读数的**证据本体**（台账点名了
`12196`、`12210..12215` 等行号与 `status=''` 那枚脏行），而计划的授权措辞是「核残留 + 临时产物
`rm -P`」，不含删库。且它**不随本轮拆栈消失**——它在主栈 `kb-mysql` 容器里，而主栈不许碰，
所以步 W 那句「scratch 库随拆栈一起处理」当场作废：**它不会随任何一轮的拆栈自己走**。
⇒ 登记为**运维项交给用户裁**：留着（占主栈几十 MB，且是下一轮并发格的现成靶子）或定向
`DROP DATABASE kb_p6r4`。本轮两边都不做。

**临时产物**：`/tmp/probe_enum{,2,3,4}.py`（步 W 那格方言探针）、`/tmp/stepy_ast_check.py`、
`/tmp/stepy_strip_provenance.py`、`/tmp/stepy_files.txt` 全部 `rm -P`。
`/tmp` 里另有 Dec 13 那批（`kbstepp.env`、`kbA_*.py`、`cov_stepp.log` 等）属第三轮，
**本轮不清**——不是我建的就不顺手删，要清该由建它的那一轮或用户点名。

## 步 Y 未验 / 不主张

- 本轮**没有新跑任何真依赖用例**（步 Y 是文档闭环）。台账里所有「已真跑」仍指步 T~X 各自那几通。
- `kb_p6r4` 的处置未定 ⇒ 本轮的并发读数**不可复现第二次**（要复现得先升库或改名）；这条挂在
  下一轮开工第一步，而不是已交付项。
- `docs/progress.md` 两张表**仍无机器闸**：本轮的判定是**不加闸**（它是索引，事实住在本台账；
  为一个散文加 AST 闸等于给文档再开一份真值源），改成口径「改 `docs/progress.md` 时把两张表当一处改」，
  已写在上面「运维账与流程账」第 2 条。
- rules 的收窄只覆盖**本轮点名的位置**。`grep -rn "LookupError" src/` 现在每一处要么两支并列、
  要么是代码本身（`runner.py:249`），但**`docs/progress/p6-round2-readings.md` 等历史台账里的旧措辞
  没改**——历史记录按当日认知留档，改它会伪造「当日就知道」的假象。要读现在的主张看 `CLAUDE.md` 规矩 11。
