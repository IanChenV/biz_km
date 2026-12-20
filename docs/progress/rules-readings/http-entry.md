# rules/http-entry.md 的带日期读数与沿革抄录（2026-12-20 外迁）

> 正文逐字来自 `rules/http-entry.md`，不做改写；约束本体仍住在 rules 里，本文件只是证据本体。
> 移出的只有「带日期的读数 / 沿革抄录」；原文件里每条指针行指回这里的小节名。

### HTTP 层约定 · 反向边界那一发：把「断 message 不回显」写反成反向假绿（2026-12-14 步 S）

来源：`.claude/rules/http-entry.md`「HTTP 层约定」一节，整块逐字搬入，不改一字。

**反方向的边界同样会被写坏**（2026-12-14 步 S 真栈首跑炸出来，红在一条用例而不是实现）：那条断言把
「不回显」理解成「`AppError.message` 里我方自拟的文案也不许出现在响应体里」。实际分工是
`AppError.message` **就是**面向用户的话术、按设计原样外发，被扣下的只有非 `AppError` 的原文与
`detail`（`failure_reads` 只认 `AppError`，`error_envelope` 的 body 只有 `{code, message}`）。
于是「断 message 不回显」的正确实现必红、把话术也掐掉的实现必绿——那是这一族少见的**反向假绿**。

### HTTP 层约定 · AST 侧与运行时侧各自落在哪几枚码上的两步读数（步 I / 步 H）

来源：`.claude/rules/http-entry.md`「HTTP 层约定」一节，整块逐字搬入，不改一字。

  步 I 的 `active_version_conflict` 恰好落在可见侧（`kb.main` → `api/documents` →
  `services/ingest` → `errors.py`），所以它漏不掉是运气；步 H 的 `chunk_nothing_to_index` 在盲区侧。


### 进程入口与身份接缝的跨层规矩 · dispatch_acl_change 派发点的头三次改口（步 I / 步 K / 步 Q）

来源：`.claude/rules/http-entry.md`「进程入口与身份接缝的跨层规矩」一节，整块逐字搬入，不改一字。

  **2026-12-13 步 I 更新**：第一个生产调用点在 `workers/hop_index.py`，那一跳当时没注册也没有生产者；
  **同日步 K 更新**：两个调用点（另一个是 `services/ingest/intake.py`）且五个 kind 全部注册，
  本项**从这份清单里划掉**——授权写端与通讯录回调仍缺，那是「改权限」那一侧，口径见
  `.claude/rules/ingest.md` 与 `.claude/rules/acl.md`；
  **同日步 Q 更新**：「改权限」那一侧也落了，派发点到**四处三文件**（新增
  `services/acl/grants.py` 的 `add_grant` / `revoke_grant`，`tests/test_job_chain_closed.py`
  那张清单同步改口，它是按 AST 数调用点的，不改会红），只剩 P7 通讯录回调。
### 进程入口与身份接缝的跨层规矩 · 本机真跑清单的逐条读数（2026-12-11 首跑与 2026-12-13 在真 standalone 上重量）

来源：`.claude/rules/http-entry.md`「进程入口与身份接缝的跨层规矩」一节，整块逐字搬入，不改一字。

- **本机真跑清单已执行（2026-12-11，本轮第一验收项）**，全程只碰自己起的一次性隔离栈
  （`KB_STACK_PREFIX=kbp6` + `COMPOSE_PROJECT_NAME=kbp6` + 临时端口 13316/16386 + 一次性生成的
  凭据只存在于一个 umask 077 的临时 env 文件里；输出全程按口令 sed 脱敏）。用完
  `down-local` + 显式 `docker volume rm kbp6_*`，复核 `kb-mysql` / `kb-redis` / `kb-rustfs` /
  `kbrj_*` 六个容器仍 `Up 6 hours` 未被触碰。逐条读数：

  - **`alembic upgrade head` 在空库上真跑完 0001→0002→0003**，`alembic check` →
    `No new upgrade operations detected.`；`information_schema` 出行
    **22 张表 / 261 列**（仅模型表 21 / 260，`alembic_version` 只有 `version_num` 一列）、
    **32 外键 / 1 CHECK**、`count(distinct table_name, index_name)` **113** 而
    `statistics` 出行 **148**（差额 35 = 全库 30 个多列索引的 `sum(seq_in_index - 1)`，
    与 `.claude/rules/migrations.md` 那栏同一次读数）；容器内
    `@@global.time_zone='+00:00'`、`@@session.time_zone='+00:00'`、`now(6)=utc_timestamp(6)` 为 1、
    collation `utf8mb4_0900_ai_ci`——即 compose 那条 `--default-time-zone=+00:00` 真生效。
    0003 的两条复合唯一索引逐字就位，见 `.claude/rules/workers.md`。
  - **`/readyz` → 200 + `{"mysql":"ok","milvus":"absent"}`**，首次 **506.4ms**。定案 9 的
    「`absent ≠ degraded`」第一次在真进程上成立；那 506ms 的大头**不是**网络也不是 MySQL，是
    每请求新建 Lite 客户端（日志里紧跟着 `Loading faiss` 与
    `MilvusLite server started for …/kbp6_milvus.db on port 57911`）——这是事实 10 那条
    「不缓存客户端就不做真探测」的代价被量出来的形状。
    **2026-12-13 在真 standalone 上重量过**（一次性隔离栈 + 真进程 uvicorn）：首访 **63ms**、
    稳态 **3.4~6.0ms**，响应体逐字仍是 `{"mysql":"ok","milvus":"absent"}`。所以「506ms」那个数
    **是 Lite 的数**，不能当 `/readyz` 的成本基线搬给别人——那句「大头是每请求新建 Lite 客户端」
    只对 Lite 成立：真服务端也每请求现开现关（定案 9 不变），但那份成本是几次 TCP 握手而不是
    加载 faiss 与起一个本地进程。同轮 `/healthz` 首访 4.75ms、稳态 0.9ms（不碰依赖，那就是
    进程自己的信封开销）。
  - **`GET /v1/whoami` 七条逐字 body**，索引侧仍是 Lite（`lite:true`），所以这一栏证的是
    「头 → 主体集 → 计数」整条链对真 MySQL 成立，不是「服务端权限正确」（那归 `test_mainline_lite.py`
    与 `*_server.py`）：默认 `disabled` 档带完整头 → **401**「身份来源未启用（IDENTITY_SOURCE=disabled），
    进程不接受任何身份头」（话术指向部署）；`IDENTITY_SOURCE=trusted_headers` 时装配期打**一条**
    warning（不是每请求一条）；缺头 → **401**「请求未携带身份标识，请通过网关访问」（话术指向客户端，
    与上一条不同句就是定案 5 的兑现）；`x-tenant-id: 1 / x-user-id: 1` → **200** 且恰好六个键
    `tenant_id / user_id / request_id / dept_count:1 / label_count:1 / ref_count:4`，租户 2 的那个人
    拿到 `dept_count:0 / label_count:0 / ref_count:2`——两个 `ref_count` 与 `_compose_refs` 的算术
    逐字对上（恒含 `_PUBLIC_REF`，故 `1 + user + depts + labels`），这是「接缝 → 主体展开」第一次
    在真库上拿到可对账的数，而不只是端点形状；另一租户的 user_id 与不存在的 user_id 两个 **403 body
    逐字相同**（`用户不存在或不属于当前租户`）——本轮最重要那条安全断言第一次在真 HTTP 响应上而不是
    `TestClient` 上成立；全角数字 → **422**「不是纯 ASCII 十进制整数」、`0` → **422**「必须是正整数」，
    两种话术都在查询之前落（清单 6 的形状）。
  - **`python -m kb.processes.worker --max-rounds 1` 退 0**，且启动与退出**各**打印一块
    `## UNCLAIMED JOB KINDS (4)`（清单 13 的数量断言在真 stdout 上重确认）；日志里
    `heartbeat` 为 `false`，两条 JSON 账 `worker_starting` / `worker_stopped` 落地——这销掉的是
    P5 记的「发射器无入口」那条债在真进程侧的一半。
  - **`MYSQL_PORT=1` 退的是 0 而不是 2**，带 `failures:1` 与
    `last_failure: OperationalError (2003 … Connection refused)`。这条是本轮真跑**唯一炸出来的
    新事实**，处置与理由写在上面「退 2 兜不住『数据库连不上』」那条。
  - **lifespan 干净退出**（`app_stopped` 一行 + uvicorn `Application shutdown complete`），
    R3 那条「删异步 engine 时漏改 `await dispose_engine()`」的风险在真进程上被排掉——
    `TestClient` 一直过不去的恰恰是这一步。

### 第一个带请求体的写端点 · 步 E 欠的两条已在真栈上销账（2026-12-13 步 L）

来源：`.claude/rules/http-entry.md`「第一个带请求体的写端点」一节，整块逐字搬入，不改一字。

- **步 E 欠的两条已在真栈上销账（2026-12-13 步 L）**：(a) 真 MySQL 上的越界 `kb_id` 既不是
  1406 也不是 1264，而是 `NotFoundError`（先撞「查不到那行」），`document` 一行没多——所以端点
  那道 `le=` 保留的理由是「`ValueError` 不是 API 面」，不是「MySQL 会截断」；(b) `api/storage.py`
  的请求期开与关第一次跑在真客户端上（`test_mainline_stack_server.py` 的 HTTP 夹具**刻意不注入**
  `object_storage`）：真 POST 200 之后同一进程里的后续作业仍打得通桶，说明 `finally` 里那句
  `close_client` 关的是请求自己那个客户端，没碰 worker 从装配根拿的那一份。**这条不是给
  `api/storage.py` 补覆盖率**——它默认路径上仍是替身级，只有那条受门控的用例才有真读数。

### 第一个查询侧端点 · 步 O 的真栈读数（tests/test_api_search_server.py）

来源：`.claude/rules/http-entry.md`「第一个查询侧端点」一节，整块逐字搬入，不改一字。

**步 O 的真栈读数**（`tests/test_api_search_server.py`，7 passed，判据与逐条数见
`.claude/rules/model-access.md` 与 `docs/progress/p6-round3.md`）：`/readyz` 第一次在真 standalone 上拿到
`milvus: ok`；作者的五条命中 `source == "reranked"` 且 `degraded == []`；局外人两条召回路径
**各回 0 行且 `acl_dropped == 0`**——非零的那一半含义是「索引侧表达式与服务端行为不一致」，
所以 0 才是「服务端表达式自己挡住了」的直接读数，而不是「结果侧又拦了一遍」。

### 问答流式端点 · peek 那一支收口的逐格读数与两发变异复验（2026-12-14 步 X）

来源：`.claude/rules/http-entry.md`「问答流式端点」一节，整块逐字搬入，不改一字。

  **peek 那一支现在由用例保证**（2026-12-14 步 X 收口，此前它只到「现象级」）：
  `tests/test_api_chat.py::test_a_thread_failure_before_the_head_is_an_envelope_with_its_own_code`
  让答案线程在首帧之前就投 `RelayFailure`（注入闸断在第一行 INSERT 上，抛 `NotFoundError`），
  断的是**信封且状态码跟着异常本体**（404 不是 500）。配一条
  `test_the_head_peek_passes_a_head_through_and_refuses_any_other_first_event` 作正对照
  （`RelayHead` 原样通过 + 别的首事件走 `RuntimeError`）。两格各变异复验：把 `chat.py` 的
  `raise event.error` 换成裸 `RuntimeError` ⇒ 2 failed，红话
  `{"error":{"code":"internal_error",…}}` / `assert 500 == 404`——**「原样上抛，不翻译」是有牙齿的**，
  折叠一次就把 404 说成 500。`chat.py` 本体一字未改（补的是覆盖，不是判据），
  缺失行从 6 降到 3，仍缺的 `283` / `294-295` 在 `_frames`（`take()` 回 None 的空转支、
  第二次 `RelayHead` 那支），**与 `_await_head` 无关**——别把「peek 那支没覆盖」这句话留在后面。

### 问答流式端点 · 步 P 的真栈读数（一次性隔离栈 kbstepp，2026-12-13）

来源：`.claude/rules/http-entry.md`「问答流式端点」一节，整块逐字搬入，不改一字。

- **步 P 的真栈读数**（2026-12-13，一次性隔离栈 `kbstepp`：真 MySQL 8.4 + 真 RustFS + 真 Milvus v2.6.8
  standalone + 真百炼，`tests/test_api_chat_server.py` **8 passed / 16.73s**）。只有真依赖给得出的六件：
  `degraded_codes` 与 `citations` 在真 JSON 列上是 `[]` 而不是 `NULL`（SQLite 兜得住漏带 list 的写侧，
  所以那类 bug 在替身级结构上不可能被发现）；元组进不了 pymysql 的 JSON 编码器这件事由真通路量掉；
  一发答案 4 个 delta 共 22 字符、正文样本 `'单笔超过两千元的报销需要总经理审批 [1]。'`、整段墙钟
  1633ms；账上 `citations` 5 项、`tokens_input/output` 335/12（⇒ `stream_usage=True` 在公网百炼真回
  usage）、`latency_ms` 1504；续聊四行序号 0..3 且 `last_message_at` 前移（`next_ordinal` 的
  `FOR UPDATE` + `MAX(ordinal)+1` 第一次落在真 InnoDB 上）；局外人拿作者的 `session_id` 与拿不存在的
  id 两个 404 **逐字同句** `会话不存在`，且局外人的账仍是 (1, 2)。标题 `差旅报销制度` 证明 `title`
  取自 MySQL 的 `Document.title` 而不是对象键。

### 授权写端 · 步 Q 的真栈用例已跑绿、首跑炸出三处与反证（2026-12-14 步 S）

来源：`.claude/rules/http-entry.md`「授权写端」一节，整块逐字搬入，不改一字。

**步 Q 的真栈用例已跑绿（2026-12-14 步 S，验收项 4）**——`tests/test_api_acl_server.py` 三条
（`3 passed / 16.17s`，一次性隔离栈 `kbstepp`：真 MySQL 8.4 + 真 RustFS + 真 Milvus v2.6.8
standalone + 真百炼）。**替身级 46 条不因它改口径**——它证真库列上写住了，那些证的是语句形状。
`GRANT_ADDED` / `GRANT_REVOKED` 第一次落真库并被 worker 真领走，「加得上 / 撤得下」第一次不是 Lite
读数（规矩 13），`acl_grant → document_acl → 索引 principals` 三层同步收敛第一次跑在真 InnoDB +
真 standalone 上。逐条读数：链路就位时索引侧 11 行、基线 `acl_version 942318693544255518`、
索引侧主体集 `['department:15', 'user:15']`（**复合串只在索引那一侧**，库里两列是裸 id——
见 `rules/acl.md` 的「两张表存的是原始标识」）；加授权 → grant 14 / job 67、键
`acl_recompute:grant_added:8:grant:14`（可复算串那条第一次在真库上兑现），worker 领到且
`succeeded=True`，局外人召回 5 条、`acl_version` 变 `1020165157310430185`；
部门支加 15 撤 15 → **撤后指纹逐字回到加前那个数**（`acl_version` 是内容指纹而非单调计数，
这条以前只有推理，现在有真读数）；派发失败回滚 → grant 0→0 行、作业 +0、无 pending ACL 作业
（上面那条 savepoint 口径的真值；包装用**真 dispatch 跑完再抛**，所以「作业表零行」不是空话），
撤净后重发正对照 grant 17 / 作业 72。
**首跑炸出三处，只有一处是我方产品 bug**：`add_grant` 把复合串写进 `acl_grant`（真 bug，
症状是「授权加了永不上效」，已修并随本轮提交，口径在 `rules/acl.md`）；另两处是测试自身——
`tests/test_api_acl_server.py` 里那一格照写侧输出抄、`_projection_refs` 读的是裸 id 而用例拿复合串比，
外加上面刚补的那条 message/detail 反向边界。
**反证（验收项 5）**：停 `kbstepp-rustfs` 后复跑，红话是
`UpstreamError: 对象存储不可达（建桶失败）` 指向 `127.0.0.1:19030` 连接被拒——**是红不是 skip**
（`server_gate` 判「配了没有」而非「连得上没有」），恢复容器后复跑仍 3 passed。

### 作业进度读端 · 登记旗标式第一版的两处自抓（2026-12-17 步 F'）

来源：`.claude/rules/http-entry.md`「作业进度读端」一节，整块逐字搬入，不改一字。

  **登记旗标式第一版的两处自抓**（2026-12-17 本步，写完第一版复跑才量到）：第一版把两条锚写成了
  **裸字面子串**，于是那条 awk 命令行自己同时是起点与终点——`{f=1;next}` 让同行后半的退场规则
  **被跳过**，旗标从此武装到文件末尾，把七件数成 **13**；同一条改口途中那句「它出现两次」把起点句
  复述进散文，出现数因此涨到 **3** 而文档自己说 2。这是本仓「判据抓到它自己要排除的东西」的又一发，
  多出的变体是**同一行同时承担起点与终点**——它不是「区间式重启」那一族，那一族的坏法是起点重复，
  这一族的坏法是**退场规则永远读不到**。处方因此是行首锚（而不是「记得别把两句写一行」）。

### 作业进度读端 · 真库档 6 格已跑绿与 MYSQL_PORT=1 反证（2026-12-14）

来源：`.claude/rules/http-entry.md`「作业进度读端」一节，整块逐字搬入，不改一字。

- **真库档 6 格已跑绿（2026-12-14）**：`tests/test_api_jobs_mysql.py`（`*_mysql.py` 档，主栈容器里的
  scratch 库 `kb_p6r4`，MySQL 8.4，**6 passed / 1.61s**）。反证同批跑：`MYSQL_PORT=1` ⇒ **6 errors**，红话是
  `OperationalError: (2003, Can't connect to MySQL server…)` 指向连接层，**不是 skip**（`*_mysql.py`
  那批只在 `RUN_INTEGRATION != 1` 或 `mysql_password` 空白时模块级跳过）。该档**不打 HTTP**：枚举
  列的读写在 SQLAlchemy 结果处理器里，与信封隔着三层，真库多出来的只有方言。