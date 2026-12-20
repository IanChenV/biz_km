# rules/evaluation.md 的带日期读数与沿革抄录（2026-12-20 外迁）

正文逐字来自 rules/evaluation.md，不做改写；约束本体仍住在 rules 里，本文件只是证据本体。

### 级联掩盖：清理件漏一张表，在真库上只有一半会红；两档不能互为见证 · S4 / S5 两发变异的相反读数

来源：`.claude/rules/evaluation.md`「级联掩盖」那条之下的逐字抄录（2026-12-17 步 E' 首次拿到相反读数对）。

  （2026-12-17 步 E' 首次拿到相反读数对，S4 / S5 两发变异改的是**同一份夹具的同一段循环**：
  S4 跳过 `user_session` ⇒ **绿**（真 InnoDB 的 `ondelete="CASCADE"` 随 `user` 那一条把它带走，
  残留回读自然为 0，`tests/test_roster_flow_server.py` 的
  `test_the_shared_wipe_reaches_every_roster_table_the_chain_writes` 抓不到）；
  S5 跳过 `knowledge_base` ⇒ **红**，红话 `wipe 漏了这些表：{'knowledge_base': 1}`
  （`assert {0, 1} == {0}`）——没有任何父行会顺手删掉它。**同一发用例、同一种坏法、两个相反读数。**

### 级联图本身必须现量，不能按表名猜 · 串链那八张的级联归属

来源：`.claude/rules/evaluation.md`「级联图本身必须现量」那条之下的逐字抄录（2026-12-17 步 F' 收尾复核现量）。

  串链那八张里**会被吞**的：`user_session`（`.user_id` CASCADE，实测绿）、
  `department_membership`（`.user_id` 与 `.department_id` 两条都是 CASCADE）、
  `department_closure`（两条指 `department` 的都是 CASCADE）、`department` 的**子孙行**
  （`.parent_id` 自引用 CASCADE）、`acl_grant`（`.document_id` CASCADE，而文档行也在清理射程里）；
  **结构上吞不掉**的：`tenant`、`user`（它的 `.primary_dept_id` 是 SET NULL，删部门只把该列抹平）、
  `knowledge_base`（只有 `document.kb_id` 那条 RESTRICT 指着它，方向相反；最后一张实测红）。

### 反证必须停容器，不能置空变量 · 停容器与起回容器的复跑

来源：`.claude/rules/evaluation.md`「反证必须停容器」那条之下的逐字抄录（2026-12-15 步 AD 第二次成立，同 2026-12-14 步 S）。

  `docker stop kbstep5-rustfs` 后复跑 ⇒ **3 errors 而非 skip**，红话
  `UpstreamError: 对象存储不可达（建桶失败）` 底下是 `Connection refused`；`docker start` 回 healthy
  后 3 passed——**反证是可逆的一次操作，不必整栈重起**。

### 本轮已实测的服务端读数 · 首读必空与 partial_update 翻列

来源：`.claude/rules/evaluation.md`「本轮已实测的服务端读数」一节内的第 2、3 格（2026-12-11，`kb-p5-standalone-1`）。

  - **「首读必空」没写成断言**：落点随时序漂移（一轮三行全漏、另一轮两行漏一行）。本仓生产读第一发
    即全量：窄读每一处等待都是**第一发就位**（lag=0）。同一台机器同一份集合上的对照形状更硬——
    刻意保留默认档的 `_await_row_count`（`count(*)`，不传档位）在四次「删到 0」的等待里
    **每次都要重读一发**才追上（约 50ms 一档）。两种档位差在同一个进程里被同时观测到，
    这才是那条修复的证据，不是「注释说它更严格」。
  - `activate_chunks` 的 `partial_update` 翻列在**服务端**真生效，且放行后 Strong 首读即命中。

### 本轮已实测的服务端读数 · 对账端到端、CLI 三态逐条与真库侧

来源：`.claude/rules/evaluation.md`「本轮已实测的服务端读数」一节内的第 5、6、7 格（2026-12-11 真 MySQL 8.4 + milvus v2.6.8）。

  - **对账端到端真跑通**：注入一次永久失败漂移（改 `document_acl`、作业烧尽 `max_attempts`、留旧
    索引行）→ 内核报 `DRIFT` → 补派发重刷后归零；空主体集那一支读出 `INCONCLUSIVE` 且行真的离开索引。
  - **CLI 三态逐条真跑**（生产写路径造的全绿世界，不是手写数据）：`--tenant-id 0` → **2** + 一行旗标话；
    `MYSQL_PORT=not-a-port` → **2** + `配置无效：ValidationError … mysql_port`；`MYSQL_PORT=1` → **2** +
    `连接不可用：OperationalError`（零凭据）；空租户 → **1** + 「本租户没有文档行，因此没有可核对的
    对象（**这不等于索引是干净的**）」；真世界 → **0** + `document 1 [ok] 真相源 8 行 / 索引 8 行`、
    `document 2 [ok] 2 / 2`、交叉计数 `10 == 10`；手工摘掉 `chunk_id=1` → **1** + `missing_row chunk 1
    （version=1 ordinal=0）`、交叉计数 `9 == 9`。
  - 真库侧：空库 `kb_p5_srv` 上 0001→0002→0003 全部真执行，`alembic check` →
    `No new upgrade operations detected`（既有 `kb` 库本轮未动）。

### 两个探针已拿到真读数 · ESTIMATOR_V1 比值与模板地板

来源：`.claude/rules/evaluation.md`「两个探针已拿到真读数」一节内的比值格（2026-12-11，`probe_token_calibration`）。

  `ESTIMATOR_V1` 的比值是 **中文高估（5 条均值 1.31）、ASCII 与混排低估（2 条 0.81 / 1 条 0.73，
  极差 0.47-1.46）**，也就是「方向是刻意的、块只会切小不会撑爆」那句**只对中文成立**，见 `.claude/rules/chunking.md`
  那条已就地更正；一发模板地板实测 13 token（我们估 1），按口径 5 **不扣减**、只作为分母下界记账；

### probe_embeddings 已退 0 销账 · 批量上限与 dimensions 白名单

来源：`.claude/rules/evaluation.md` 该条整段（2026-12-11 换成按量计费的普通百炼 key 之后）；口径本体在 `.claude/rules/model-access.md`。

- **`probe_embeddings` 已退 0 销账（2026-12-11 换成按量计费的普通百炼 key 之后）**：**批量上限 =
  20 可用 / 21 被拒**（400 `bad_request`，二分定位），**`dimensions` 的七个白名单维度
  256/512/768/1024/1536/2048/2560 全部接受**（逐维真取回对应长度的向量）。这与文档给的「批次大小
  20」逐字对上，于是 `EMBEDDING_BATCH_SIZE=10` 的含义从「不知上界在哪的保守占位」变成「已知上界的
  一半」。换 key 之前那把 token-plan 凭据上的读数**保留为历史，不是现状**：
  逐条矩阵（三台主机 × 四条路由 × 五个名字）、平台侧口径与「实测 / 被告知」的证据分层，
  canonical 在 `.claude/rules/model-access.md`，此处不重述；本条剩下的价值只是说明
  **probe_embeddings 为什么曾退 1 而不是退 2**——请求真发出去了、上游真答了（404 也是答复），
  只是答的不是「批量上限」这个问题。
