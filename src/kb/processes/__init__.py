"""进程入口层：把已经建好的库接成能跑的进程。

这一层与相邻两层的分工是**生命周期**，不是功能：

- `tools/` —— 一次性运维命令。人敲、跑完退出、退出码是给 shell 读的答案
  （`reconcile_index` / 三个带凭据探针都是这个形状）。
- `processes/` —— 常驻进程。被 supervisor / systemd / k8s 管，退出码是给**编排器**读的
  重启信号，日志是它唯一的可观测面。
- `workers/` —— 领取层的可测内核。时钟与 sleeper 可注入，一轮一个时刻，退出只给一份
  `LoopSummary`；它**不注册信号、不 `sys.exit`、不打日志**（`loop.py` docstring 第 6 条）。

为什么入口不能住在 `workers/` 里（P6 第一轮定案 7）：那目录上有两道按**扁平 glob** 扫的
AST 门禁——`test_the_worker_layer_never_imports_settings` 与事务配额表 `_TRANSACTION_QUOTA`
（未登记的新文件默认 `(0, 0)`）。它们挡的是「worker 层在 import 期就需要一份可用配置」这件事：
一个缺 `.env` 的进程应当还能 import `claim` 与 `settle` 去跑测试，而不是在 import 那一刻炸。
而入口脚本的**第一职责恰恰是**「把 `Settings` 翻成标量」——`build_embed_handler` 收
`collection` / `embedding_model` / `embedding_dim` 三个标量而不是一个 Settings，就是为了
让那道门禁成立。把入口塞进 `workers/` 只有两种收场：给门禁开一个目录内例外（边界就此变成
装饰），或者让入口也拒绝 Settings（那它就不是入口了）。两种都比多一个目录贵。

`processes/` 因此是全仓**允许**（也是唯一实际）import `Settings` 做进程装配的地方。
它受两条自己的门禁管（`tests/test_process_worker.py`）：
`test_the_worker_gates_do_not_reach_the_entry_layer` 显式核对「`workers/` 那两道旧门禁的目录清单里
没有 `processes/`」是**事实而不是巧合**——一个不在清单里的目录看起来像被漏掉了，而它确实是刻意
分开的；`test_the_entry_layer_opens_no_transaction` 按 AST 断入口目录的 commit / rollback 恒为 0，
提交点仍只归 `workers/loop.py` 那两处。

今天的成员只有一个：`worker.py`（`run_worker` 的第一个生产调用方）。Web 侧的入口不在这里
——`uvicorn kb.main:app` 直接吃 `main.py:app`，FastAPI 自己就是那个 `while True`。
"""
