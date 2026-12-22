---
paths:
  - "src/kb/workers/claim.py"
  - "src/kb/workers/handlers.py"
  - "src/kb/processes/worker.py"
  - "tests/test_documents_flow.py"
  - "tests/test_workers_tombstone.py"
  - "tests/test_worker_lease_mysql.py"
  - "tests/test_documents_flow_server.py"
  - "tests/test_worker_processes_mysql.py"
---
# workers · 第 06 片（自动分片，内容逐字搬自 `workers.md`）

> 母文件 `workers.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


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
