# P6 第一轮 · 地基（进程入口 + 身份接缝 + 一条同步 DB 通路）

> 逐轮明细的其余部分：`p0-p5.md`；后续两轮：`p6-round2.md` / `p6-round3.md`。

---

P6 第一轮（2026-12-11）分六笔落地，把「链路在库里能跑」升级成「有进程真的跑它」——**地基轮，
零业务端点**（除一个只读 `GET /v1/whoami`，它是身份接缝的第一个真消费者）：

- **① = 收敛为一条数据库通路**：新建 `core/db_sync.py`（`build_sync_engine` +
  `build_session_factory` + `get_session` 依赖生成器：正常返回前 commit、任何异常 rollback、
  `finally` 必 close），**删掉 `core/db.py` 的异步四件套**（`get_sessionmaker` /
  `session_scope` 今天零消费者，留着就是「大概有人用」的假象），lifespan 改关同步 engine，
  `/readyz` 端点改 `def`（starlette 线程池 ⇒ 同步 DB 调用不阻塞事件循环）。engine 与工厂挂
  `app.state`、Session **每请求一个**（绝不挂 `app.state` 共享）；服务层「只 flush 不 commit」
  的边界一字未动，本轮只给提交点归属。`tests/test_core_db_sync.py`（10 条）含一条按 AST 断
  src 树**零** `mysql_async_dsn` 消费者。
- **② = 请求身份的唯一接缝**：`api/identity.py`（全仓唯一「HTTP 请求 → `ActorContext`」）+
  `api/whoami.py` + 新 `UnauthorizedError`（401，与既有 403 分开）+ 新 Settings 字段
  `identity_source`（默认 `disabled`）+ `RequestMeta` 值对象（本轮**零消费者**，落库属后续轮）。
  形状闸排在 `principals_for_user` **之前**（用例断调用次数为 0），且判据刻意不 import
  `principal_ref`（那个抛裸 `ValueError` ⇒ 会变 500）；「跨租户的 user_id」与「查无此人」文案
  **逐字相同**（本轮最重要的安全断言）。`tests/test_api_identity.py`（18 条）。
- **③ = 错误出口只有一个信封**：`main.py` 的手工拼 dict 换 `error_envelope()`，并保留
  local-only（定案：`ValueError` **不是 API 面**，生产 500）；`x-request-id` 先验形
  （≤64 且只含 `[A-Za-z0-9._-]`）再当关联键，不合格**丢弃并自生成**而不是截断。
- **④ = worker 进程入口**：新建目录 `src/kb/processes/` + `processes/worker.py`，是
  `run_worker` / `sink_for` / 心跳工厂的第一也是唯一生产调用方（销 P5 记的「发射器无入口」债）。
  `build_handlers` 只把 wiring 产物翻成**标量**传进 `build_embed_handler`；退出码三态
  **0/1/2 且 1 与 2 不合并**；停止通道 = `threading.Event` + 信号里 set + `sleeper=Event.wait`
  包装；四个未领 kind（PARSE / CHUNK / INDEX / REINDEX_ALL）在启动与退出**各点名一次**
  （**那是 P6 第一轮交付时的读数**，步 K 后名单只剩 `REINDEX_ALL` 一员，见 `p6-round2.md` 的步表与 `p6-round2-readings.md`「步 K 的读数」）；
  心跳默认关。`Makefile` 加 `worker` 目标。`tests/test_process_worker.py`（37 条）含两道
  新目录自己的门禁。
- **⑤ = `/readyz` 探到索引**：第二项 critical（`has_collection` 一次足够，判连通性），
  状态三值 `ok / absent / error: 类型名`——`absent` 算可用但**原样出现在响应体**（R5），
  schema 漂移不进 readiness，两个探针都跑完才裁决。`tests/test_health.py` 扩到 12 个用例函数
  （参数化后 13 例），含「装配期不开索引客户端、请求期才开」那条拆出来的独立断言。
- **⑥ = 文档回填**：progress.md 的逐轮明细 + `.claude/rules/http-entry.md` + README +
  `docs/api.md`（对外契约唯一出处）。

**零迁移、零新依赖、一个新 Settings 字段**（`identity_source` ⇒ 需重跑 `make env-example`，
本轮攒下九行模板漂移，含前三轮的 8 条），分块金标准指纹未移动。`/readyz` 多一项 critical 依赖
与新增 401 错误码是本轮**唯一两处改动既有对外语义**，`/healthz` 一字未动。
新增 `docs/api.md` + 结构性门禁 `tests/test_api_docs.py`（**12 条断言**，按运行时路由树、
依赖树、真响应键集与 AST 错误码枚举对拍）。基线 `4354 passed / 4 skipped`，语句覆盖率 99%
（11770 条缺 88 行）；本轮新模块逐文件 100%，除 `processes/worker.py` 的 149/1——缺的那一行
与 `tools/` 六个脚本各缺的那行**是同一个 `raise SystemExit(main())`** 守卫。
计划八条变异里 **M4 是等价变异**（删 `get_session` 异常分支的 `rollback` 不让任何用例变红，
`close()` 隐式回滚兜住），已如实记为「用例不守它」而不是已验。
**本机真跑清单（本轮第一验收项）已执行**（2026-12-11，一次性隔离栈）：空库 0001→0002→0003 +
`alembic check`、`/readyz` 200 + `absent`、`/v1/whoami` 七条逐字 body（含两个 403 body 逐字相同
与真 MySQL 上的六个计数）、`--max-rounds 1` 的 worker 退 0 与两块未领 kind 点名、干净 lifespan。
真跑炸出的**一条新事实**是「退 2 兜不住 MySQL 不可达」，见 `.claude/rules/http-entry.md` 那条。跨层规矩、其余口径与仍零
生产消费者的清单见 `.claude/rules/http-entry.md`。

