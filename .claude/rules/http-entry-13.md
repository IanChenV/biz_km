---
paths:
  - "tests/test_app.py"
  - "src/kb/workers/**"
  - "src/kb/api/chat.py"
  - "src/kb/core/db_sync.py"
  - "src/kb/processes/bootstrap.py"
  - "src/kb/services/qanswer/__init__.py"
  - "tests/test_tools_probe_first_token.py"
  - "src/kb/tools/probe_retrieval_baseline.py"
---
# http-entry · 第 13 片（自动分片，内容逐字搬自 `http-entry.md`）

> 母文件 `http-entry.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **HTTP 侧的提交点今天是两处，且只有两处**（用户 2026-12-13 裁决，规矩 5 与 `core/db_sync.py` 决定 4
  同步改口）。第二处不是放宽而是被语义逼出来的：前提 1（带 yield 的依赖在响应体开始消费**之前**就退出，
  Starlette 0.106+）意味着沿用 `get_session` 那份 Session 会让答案线程读写一个已 close 的 unit of work。
  钉它的是 `tests/test_app.py::_COMMIT_QUOTA`（步 P 那格的字面量是 `{core/db_sync.py: 1, api/chat.py: 1}` +
  `_WORKER_COMMIT_TOTAL = 4`；**2026-12-17 步 D' 表里多了第三键
  `processes/bootstrap.py: 1`——它不在 HTTP 侧**，那句「HTTP 侧两处」因此仍然为真，
  变的是「这张表只装 HTTP 侧」这个隐含读法，也正因为如此那条闸改了名。
  **第四键在 2026-12-19 格 5 进来**：`tools/probe_retrieval_baseline.py: 1`，它既不在 HTTP 侧也不在
  入口层，而是一次性评测世界的落库点——登记的理由（不提交就会让 `--keep-scratch` 留下的 SQLite 空着
  而同一目录的 Lite 有行）写在 `_COMMIT_QUOTA` 那条注释里，本文件不重述。**它不继承给整族探针**：
  `probe_first_token` 那一族仍由自己的 AST 闸钉着零提交
  （`tests/test_tools_probe_first_token.py::test_neither_probe_file_writes_a_single_commit`）。
  两次加键闸都跟着改过名（旧名里的 `http`、再旧名里的 `three` 各成过一句假话）。
  `bootstrap.py` 与那份探针都不在 `src/kb/workers/**` 下，所以 `_WORKER_COMMIT_TOTAL` 不含它们），
  **按 AST 数 `.commit()` 调用而不数文本**——本仓 docstring 里成段在讲
  提交点（`services/qanswer/__init__.py` 有原文带 `session.commit()` 的句子），按子串计数会把解释
  本身数成违规。改文件不改表即红；往 `api/chat.py` 里再加一处 commit（例如「落完问题先提交一次」）
  同样红，配额给的是**数量**而不只位置。
- **三条线程口径是承重的**，写歪的形状各不相同：`actor.session` **绝不递给线程**（那是已 commit + close
  的请求 Session，表现是「Session 在另一个线程里被复用」，SQLAlchemy 的 Session 既非线程安全也非可重入）；
  提交点**排在终帧之前**（先落账再交帧，反过来客户端会拿 `session_id` 去查一条还没提交的会话）；
  `except BaseException` 而不是 `Exception`（与 `get_session` 同一读法，anyio 取消与 `MemoryError`
  不在 `Exception` 里，而线程内没有任何人接得住）。**断流后仍照常落账**：生成器的 `finally` 只
  `relay.stop()` set 旗标，不等也不取消线程——这推翻的是本轮早先草稿的「宁缺半账」，指针给规矩 10。
  代价要说明白：断流后我们仍在上游读完整段，那笔 token 已经花了（`is_retryable(stream_started=True)`
  只锁死重试，没有「客户端走了就掐上游」这回事）。
