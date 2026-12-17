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
分开的；另一条按 AST 断入口目录的事务边界，**2026-12-17 步 D' 换过名与判据**：旧名
`test_the_entry_layer_opens_no_transaction`（一律 `(0, 0)`）改成
`test_the_entry_layer_opens_at_most_one_transaction_and_never_rolls_back`，判据从「恒为 0」
换成按文件点名的 `_ENTRY_TX_QUOTA`（现量 `{worker.py: (0, 0), bootstrap.py: (1, 0)}`；判据两条
`grep -c "session.commit()" src/kb/processes/bootstrap.py` → 1、
`grep -c "session.rollback()" src/kb/processes/bootstrap.py` → 0）。
**缺表项仍按 `(0, 0)`，所以新增第三个入口默认红**——「登记过」而不是「碰巧没红」是那条闸的形状。
`worker.py` 那一格仍是 `(0, 0)`：那句「入口只 close，提交点归 `workers/`」对 `worker.py` 一字未改地
为真，不再对整个目录为真。rollback 一侧两处都仍是零，且闸是按 commit / rollback **两个数分别**钉的。

为什么不落 `tools/`（那是本目录第二个成员，也是第一个**要写库**的成员）：`tools/` 那一族今天的
口径是**只读**——`reconcile_index.py` 的口径一就是「两条读路都是 SELECT」，
`probe_first_token.py` 甚至把「零提交」写成模块头条。兜着这句话的不是 grep 而是
`tests/test_app.py::_COMMIT_QUOTA` 那张按 AST 扫全 `src/` 的配额表：`tools/` 里没有一个键
（缺表项按 0），所以任何一处写 `session.commit()` 当场红
（判据 `grep -c "^    \"tools/" tests/test_app.py` → 0）。**别用文本 grep 量这件事**：
`grep -rn "\\.commit()" src/kb/tools/` 现量 **3** 而三处全是散文（含「也没有 `session.commit()`」
与「一个 `.commit()` 都没有」这两句自己要排除的话），同规矩 25 那条判据自污染那族。
把唯一一处写侧提交放进一个按口径不写库的
目录，下场是给那条口径开一个目录内例外——与 P6 第一轮定案 7 拒绝「给入口在 `workers/` 里开例外」
是同一件事的两种写法。装配形状也是同侧的：本目录两枚都走
`get_settings → build_sync_engine → build_session_factory`（判据
`grep -rln build_sync_engine src/kb/` 命中的写侧成员只有 `processes/` 这两枚 + `core/db_sync.py`）。

今天的成员是两枚：`worker.py`（`run_worker` 的第一个生产调用方，常驻）与
`bootstrap.py`（2026-12-17 步 D' 落，冷启动引导，一次性）。后者与 `tools/` 的差在**权级与形状**
而不在跑多久：它写 MySQL 真相源里的第一批身份行、三枚退出码给运维读、口令不进 argv。
Web 侧的入口仍不在这里——`uvicorn kb.main:app` 直接吃 `main.py:app`，
FastAPI 自己就是那个 `while True`。
"""
