---
paths:
  - "tests/test_app.py"
  - "src/kb/processes/__init__.py"
  - "tests/test_process_worker.py"
  - "tests/test_job_chain_closed.py"
  - "src/kb/tools/reconcile_index.py"
---
# http-entry · 第 05 片（自动分片，内容逐字搬自 `http-entry.md`）

> 母文件 `http-entry.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **401 与 403 不合并**（定案 5，新增 `UnauthorizedError`）。同理「缺头」与「开关关着」虽同为
  401，**话术要分开**：一个指向部署，一个指向客户端。反向的那一条同样要紧——「跨租户」与
  「不存在」**必须**同句，区别只在我们看得见，而看得见的人就能枚举。
- **`ValueError` 不是 API 面**（定案 6）。越过 pydantic 入口逃出来的 `ValueError` 是我方 bug
  （`require_naive_utc`、`ActorContext` 的等值与宽度、`principal_ref` 拒 slug），生产侧必须是
  500 + 异常日志：要改的是我们，不是客户端。翻成 422 会把运维支到「让调用方改参数」的死路上。
  `local` 那条例外**只是给直连进程调试的人少绕一步**，不是对外契约，也不随 `staging` 开放
  （`tests/test_app.py` 三个 env 拉在一起对拍，并断两个非 local 的响应里看不见异常原文）。
  同族收口还有两处：响应信封只有一个构造点（按 AST 数 `JSONResponse(...)` 调用点，全仓唯一，
  本文件此前那段手拼的 `JSONResponse` 恰好长得对——「恰好对」正是漂移的开始），
  以及 `x-request-id` **先验形再当关联键**（不合格的丢弃并自生成，不拒请求也**不截断**：
  截断在响应上看不出问题，坏在关联键上——两个带同一长前缀的请求会在 `audit_log.request_id`
  上并成一行。M8 用「同一超长输入发两次必须拿到两个不同 id」挡它）。
- **入口不住 `workers/`，也不住 `tools/`**（定案 7）。新目录 `src/kb/processes/` 与 `tools/` 的
  分工是**生命周期**：一次性运维命令 vs 被 supervisor/k8s 管的常驻进程。落 `workers/` 会撞那两道
  扁平 glob 门禁（Settings 禁 import + 事务配额表），而入口的第一职责恰是「把 Settings 翻成标量」——
  `build_embed_handler` 收三个标量而不是配置对象，正是为了让那道门禁成立。`tests/test_process_worker.py`
  因此有两条自己站的新门禁：`test_the_worker_gates_do_not_reach_the_entry_layer`（三个事实一起断，
  缺一个就退化成装饰：`workers/` 按那套判据干净、`processes/` 按同一套**不干净**且本入口正是
  offender、旧配额表的键全在 `workers/` 里）与那条按 AST 断入口事务边界的闸
  （2026-12-17 步 D' 起名为 `test_the_entry_layer_opens_at_most_one_transaction_and_never_rolls_back`，
  判据从「一律 `(0, 0)`」换成按文件点名的 `_ENTRY_TX_QUOTA`，`worker.py` 那一格仍是 `(0, 0)`
  而 `bootstrap.py` 登记 `(1, 0)`；缺表项按 `(0, 0)`，所以新增第三个入口默认红。
  **原句「入口不 commit 也不 rollback，提交点仍归 `runner.py` 那两处」对 `worker.py` 一字未改地为真，
  对整个目录不再为真**——那条 `(1, 0)` 是显式裁决，不是配额表漏了它，
  口径与「为什么不落 `tools/`」写在 `src/kb/processes/__init__.py` 模块头）。
- **worker 退出码三态 0/1/2，且 1 与 2 不合并**（定案 8，沿用 `tools/reconcile_index.py` 那族）。
  **1 的含义必须只有一个**：让编排器重启它（连续故障到上限）。与 2（装配失败：配置无效 /
  索引客户端开不出来 / handlers 装不出来 / `--worker-id` 打错）合成一个非零码，就分不清
  「该查配置」还是「该查运行时」，而这两种排查的人不一样。停止通道照 `loop.py` 的处方：`threading.Event` +
  信号处理里 set + `sleeper=Event.wait` 包装——缺这层包装，shutdown 的延迟下界是轮询间隔，
  而 SIGTERM 会被当成一次基础设施故障计进预算。**心跳默认关**：`EMBED` 的单批超时在 `run_call`
  层而**整作业没有总预算**，此时开心跳就是把「卡死一行 900 秒被回收」换成「永远卡在那儿且看起来
  活着」；开与关都必须注入**工厂**而不是 Session。**未领 kind 必须逐个点名**（启动一次、退出一次，
  一块 `## UNCLAIMED JOB KINDS` 输出 + 按**数量**断言在场的那几员）：`claim_next_jobs` 的 `kinds` 取
  注册表键集，未注册的 kind 的 job 不会被领走也不报错——这正是「导入莫名卡住」的形状。
  **2026-12-13 步 K 起名单收到一员**（此前四员 PARSE / CHUNK / INDEX / REINDEX_ALL）：只剩
  `REINDEX_ALL`，它连 handler 本体都没有，所以这一条从「导入链卡在这里」变成「全库回填没有入口」。
  数量断言是**字面量**，改注册表不改它就红——而反过来的红形状（少注册一格）另有
  `tests/test_job_chain_closed.py` 那条「注册 ⇒ 有生产者 / 被排 ⇒ 有 handler」的双向守卫，两者不重叠：
  前者数的是「还剩几个没人领」，后者数的是「某个 kind 有 handler 却永远排不出来」。
