---
paths:
  - "src/kb/api/chat.py"
  - "src/kb/core/db_sync.py"
  - "tests/test_core_db_sync.py"
  - "tests/test_workers_claim.py"
---
# http-entry · 第 03 片（自动分片，内容逐字搬自 `http-entry.md`）

> 母文件 `http-entry.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **数据库通路只有一条，且它是同步的**（`core/db_sync.py`，本轮**删掉**了 `core/db.py` 的异步
  四件套）。删的依据不是偏好而是消费者清点：异步侧真实消费者只有三处（lifespan 的 dispose、
  `/readyz` 的一句 `SELECT 1`、测试里的 monkeypatch），而 `get_sessionmaker()` / `session_scope()`
  **零消费者**——「HTTP 层管事务」这件事从来没真的发生过。留下的后果是 A 端点走有回滚的那条、
  B 端点走没有的那条，**两边都能跑绿**。`tests/test_core_db_sync.py` 有一条按 AST/grep 的零消费者
  断言（`mysql_async_dsn`）挡「留着大概有人用」的假象。**翻案条件是两处一起动**：装 `aiosqlite`
  **且**服务层签名改异步；只动一处会得到「异步引擎 + 同步服务层」这种两边都不成立的形状。
- **Session 绝不挂 `app.state`**（定案 2）。engine 与工厂是进程级的、线程安全；`Session` 既非
  线程安全也非可重入，而 `def` 端点跑在 starlette 线程池里。把 Session 挂上去是本轮最容易写出
  且最难查的形状：**单用例全绿，并发时两个请求交错写同一个 unit of work**。`get_session`
  覆盖普通请求（正常 commit / 异常 rollback / `finally` 必 close），服务层继续只 flush——
  本轮只给提交点**归属**，没挪边界，动服务层红的是 `tests/test_workers_claim.py` 的事务配额表。
  **2026-12-13 步 P 起 HTTP 侧是两处而不是唯一一处**：另一处是 `api/chat.py` 的答案线程，
  理由、三条线程口径与 AST 配额表见本节末尾的「问答流式端点」。**新端点不要照抄那一处**——
  它是流式响应逼出来的例外，不是「我也想在响应体之后写库」的入口。
  两条要记住的偏差：**`except BaseException` 而不是 `Exception`**（客户端断开走 anyio 取消，
  只捕 `Exception` 会让连接带着未回滚的事务还池，下一个请求就在上面读它）；
  **`close` 放 `finally` 不放 `else`**（本仓 SQLAlchemy 2.1.10 的 `Session` 没有 close 类事件也
  没有 `__del__`，实测，漏一次不会「自己还回去」）。
  **诚实记录一条等价变异**：M4（删掉 `except` 分支里的 `rollback`）**不会让任何用例变红**——
  紧跟着的 `close()` 对未提交事务隐式回滚，两种写法结果等价。那句仍留着（不把「异常路径不落库」
  寄托在 `close` 的内部行为上），但**别以为用例在守它**。用例真守的是反方向（异常路径不得
  commit），以及一旦有人复用 Session 时隐式回滚兜不住的那个形状。
- **`identity_source` 不是功能开关，是信任边界**（定案 4）。默认 `disabled` 且**不看头**：
  「优先用别的来源、没有再退回头」那种写法会让一个未配真登录的部署悄悄接受自报身份。
  它的静默形状是 R1 里最坏的一种——越权由 `principals_for_user` **正确地**展开出来，响应完全正常，
  配错的一侧没有任何报错。所以防线只有三件：默认关、开的时候装配期打一条 warning
  （**装配期不是请求期**：每请求一条会让它一分钟出现几百次，然后就等于没有）、
  以及清单 7 那条「跨租户 user_id 与查无此人文案逐字相同」。P7 换真登录时换的是**凭据来源**，
  本接缝不动。CIDR 白名单本轮不做（真网关还没定），文档要求部署在不可直接公网访问的位置。
