---
paths:
  - "tests/test_db_ops.py"
  - "src/kb/workers/queue.py"
  - "src/kb/db/models/job.py"
  - "tests/test_migrations.py"
  - "tests/test_workers_claim.py"
---
# workers · 第 01 片（自动分片，内容逐字搬自 `workers.md`）

> 母文件 `workers.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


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
- **`ClaimedJob` 从 2026-12-24 起带 `request_id`，这是 `workers/__init__.py` 那条「只给快照」裁决上
  的一枚显式例外**（0010 加的列）。判据不是「多了一列」而是**多的是什么**：那条裁决挡的是
  `status` / `finished_at` / `last_error` 三列进领取快照（领取侧的 UPDATE 逐字靠「不写回的列就不读」，
  把终态列塞进快照等于让 worker 去判它不该判的事），而 `request_id` 是**只读关联键**——四跳不据它
  判定、不写回它、它不出现在任何谓词里。成本是领取那条 `SELECT` 多带一列（`claim.py` 的窄读形状）。
  再加列要重新裁决，别把这枚例外当成「快照可以自由加格」的门。
- **`enqueue` 的 `request_id` 只挡形状不挡来源**：非 `str` / 空白 / 超 64 直接拒（与 `queue.py` 里
  既有的键形状守卫同族），而「这一枚串是谁的」由调用点负责——`api/*` 交 `ActorContext.request_id`，
  worker 四跳交 `job.request_id`。**命中既有行的三条返回路径不改写那一列**：幂等命中时返回的是
  别人排的那一行，覆盖它的 `request_id` 就是把「谁排的」改成「谁最后问的」（规矩 10 的成因不许顶替）。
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
