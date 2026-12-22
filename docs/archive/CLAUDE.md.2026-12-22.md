
# CLAUDE.md

企业知识库 RAG 服务（Python 3.13 / FastAPI / MySQL 唯一真相源 + Milvus 派生索引 + 阿里云百炼）。

**本文件只管三件事**：跨模块硬规矩（唯一真值在这里）、「改什么先读哪份」的索引、常用命令。
模块口径、实测事实、踩坑记录在 `.claude/rules/*.md`（按 `paths:` 命中文件时自动加载）；
操作步骤在 `.claude/skills/*/SKILL.md`（按需调用）；**逐格进度、基线数、带日期的读数在
`docs/progress.md`（索引）与 `docs/progress/*.md`（一轮一份）——本文件不再存放它们**。
文档快照：拆分前全文 `docs/archive/CLAUDE.md.2026-12-12.md`，本次重构前 `docs/archive/CLAUDE.md.2026-12-18.md`。

**为什么基线数与逐格读数不进本文件**：它们没有闸读，因此会在无人改动本文件时静默变旧
（2026-12-18 实测：本文件曾自称「当前基线 5926 / 98%」而同日台账已是 5958 / 97%）。
活文档只写**约束**与**指向证据的指针**，证据本体住台账。

## 改什么先读哪份

| 动到这里 | 读 | 主题 |
|---|---|---|
| `src/kb/services/parsing/` | `rules/parsing.md` | 四格式适配器的静默坑、IR 契约、告警口径 |
| `src/kb/services/chunking/` | `rules/chunking.md` | 切分/渲染/合并规则、金标准指纹、token 估算的边界 |
| `src/kb/services/indexing/`、`llm/embeddings.py` | `rules/indexing.md` | 写路径 reconcile、向量半边的顺序与结算 |
| `src/kb/services/acl/`、`vectorstore/filters.py` | `rules/acl.md` | 主体集物化、六条定案、派发与滞留 |
| `src/kb/services/retrieval/`、`generation/` | `rules/generation.md` | 流式预算、引用角标、失败分派表 |
| `src/kb/services/agent/`、`src/kb/services/mcp/`、`llm/toolcall.py`、`llm/tool_attempt.py` | `rules/agent.md` | 图装配、五道闸、审计、MCP 桥与 stdio 传输层、工具那一跳的失败控制信封 |
| `src/kb/evaluation/`、`core/observability.py` | `rules/evaluation.md` | 事件账、金标闸、对账三态、测试门控表 |
| `src/kb/vectorstore/`、`services/storage/` | `rules/vectorstore.md` | 服务端 vs Lite 的行为差、RustFS 口径 |
| `src/kb/services/ingest/` | `rules/ingest.md` | 状态迁移表按写者点名、四跳的键形状、受理的补偿次序、作业进度的唯一窄读 |
| `src/kb/workers/`、`processes/worker.py` | `rules/workers.md` | 领取/心跳/常驻循环、幂等键作用域 |
| `src/kb/api/`、`src/kb/services/audit/`、`main.py`、`core/errors.py` | `rules/http-entry.md` | 信封与错误码、身份接缝、readiness、进程入口、审计账的 HTTP 读端 |
| `services/auth/`、`services/roster/`、`core/credentials.py`、`core/rate_limit.py`、`api/{auth,roster}.py` | `rules/auth-roster.md` | 登录与会话、口令判据、入站限流那一跳、名册写端与冷启动 |
| `src/kb/llm/`、`core/config.py`、`tools/probe_*` | `rules/model-access.md` | 模型通路、失败分类、上游实测现状 |
| `migrations/`、`src/kb/db/models/` | `rules/migrations.md` | 两条 DDL 流离线比对怎么证 |
| `frontend/**`、`src/kb/api/static.py`、`tests/test_frontend_*.py` | `rules/web.md` | 界面为什么只认判据不认绿灯、契约里最易写歪的九格、composable 的 ref 在模板里不脱壳、控件值域边界 |
| `docker*`、`Makefile`、`pyproject.toml` | `rules/environment.md` | 本机环境约束与编排 |

skill 按名点名（**不写枚数**——工作树与 HEAD 会分叉，那是一笔会自己变旧的债）：
`kb-verification`（怎么验、结论分几层）、`kb-round-closure`（一轮交付的文档闭环顺序）、
`kb-migration-change`（迁移流程与真库复核清单）、`kb-upstream-probe`（带凭据探针的处方）、
`kb-local-stack`（本机起栈、隔离与 teardown）、`kb-documentation`（项目文档生成与梳理）、
`kb-er-diagram`（从 DDL / ORM 生成 ER 图）、`kb-claude-md-organizer`（本文件与 rules 的整理处方）。
现量两条：`ls .claude/skills` 与 `git ls-tree --name-only HEAD .claude/skills/`。

## 常用命令

```bash
make sync        # uv 安装全部依赖（含 dev）
make up          # 起依赖（官方镜像名；本机 Docker Hub 不可达，用下面那条）
make up-local    # 本机起依赖：叠 mirror override + 绕 credsStore，见 rules/environment.md
make up-local SVC="mysql redis"  # 只起部分服务（端口/名字被别的 worktree 占时）
make down-local  # 停本机依赖（与 up-local 同一套 config/socket）
make ps-local    # 看本机依赖容器与健康检查状态
make up-local-stack KB_STACK_PREFIX=xxx KB_MYSQL_PORT=… # 一次性隔离栈：真 MySQL+RustFS+Milvus 两个 project
make down-local-stack KB_STACK_PREFIX=xxx  # 拆它（含 <前缀>_* 卷），主栈容器与卷不碰
make lint        # ruff check
make fmt         # ruff format + --fix
make type        # mypy
make test        # pytest -q
make test-cov    # 覆盖率报告（只 --cov=src/kb，别按模块名传）
make eval        # 单跑 P5 金标闸
make run         # uvicorn 热重载
make worker      # 常驻 worker；一次性批次用 make worker ARGS="--max-rounds 1"
make bootstrap   # 冷启动引导 CLI（规矩 19 的注册期闸的唯一兑现方）
make revision m=xxx  # 依据模型变更生成 Alembic 迁移
make migrate     # 迁移到 head
make env-example # 由 Settings 反向生成 .env.example
make frontend-install  # 装前端依赖（package-lock.json）
make frontend-build    # vue-tsc 类型门 + vite build，产物只落 frontend/dist（不入库）
make web-dev           # Vite 开发服务器经 proxy 打后端；不构成同源验收，见 rules/web.md
```

单个测试：`uv run pytest tests/test_health.py::test_liveness_is_green_without_dependencies -q`

## 跨模块硬规矩

**数据与分层**

1. MySQL 是唯一真相源，Milvus 是可随时重建的派生索引：任何内容变更先在 MySQL 落库再同步到索引，
   重建成本可接受，因此不做「先写向量库」的优化。

2. 权限判定只住在 `src/kb/services/acl`，检索/问答/后台一律调它，不得各自拼过滤条件；
   无「管理员调试绕过」路径进生产。权限来源是**自建组织树**（本项目自己维护的用户与部门）+
   导入时打的标签——2026-12-15 用户裁定企业微信/钉钉/飞书三家 IM 全部移出范围（登录、通讯录同步、
   变更回调、机器人入口整族作废，不是延后也不是换一家）。**换来源不换结论**：外部文档导入仍不在
   范围内，但理由改成「外部平台的 ACL 没有通路映射进自建名册」。三条今天仍承重的现量：
   **主体展开读 `department` / `department_closure` / `department_membership` 三张表**（写者是
   `services/roster/` 四份模块，其中 `department_membership` 走 Core 侧 `insert()`，按 ORM 构造点
   grep 看不见它）；**标签那一半 `label` / `label_assignment` 至今零写者**——「导入时打的标签」
   从来没有过写端，不是「IM 撤了才悬空」；**运行期认人有三档**（`IDENTITY_SOURCE`）：
   `disabled`（默认关）、开发期接缝 `trusted_headers`（永久的网关契约，不是临时件）、
   自建会话 `session`（`POST /v1/auth/login` + `user_session` + `kb_session` cookie；库里只存
   令牌摘要，`(tenant_id, user_id)` 来自签出去又读回来的那一行，客户端能影响的只是一枚 256 位
   随机值的像）。冷启动形状：`make bootstrap` 是一个**显式动作**，不在启动期自动发生、不给
   环境变量后门，它同时写下 `tenant` 那唯一一行（判据 `grep -rn "bootstrap" src/kb/core/config.py` → 0）。
   现量、判据与沿革的 canonical：`rules/acl.md`「ACL 判定只有一处（口径与范围）」「名册写端不派发」
   两节；登录与会话口径在 `rules/auth-roster.md`「自建登录与服务端会话」一节。

3. 链路：导入 → parsing（结构化 IR）→ chunking → indexing；查询 → retrieval（dense+BM25→RRF→rerank）
   → generation（引用 + 拒答）。分块只看 IR，不碰原始文件。

4. `chunking` / `parsing` / `evaluation` 是纯函数层：签名里不得出现 `Session` 与 ORM 模型
   （`evaluation` 有 AST 门禁，另两处靠 review）；`services/**` 允许。

5. 数据库通路只有一条且是同步的（`core/db_sync.py`）。翻案要「装 aiosqlite」**且**「服务层签名改
   异步」两处一起动。Session 绝不挂 `app.state`；提交点由**三张 AST 配额表按数量钉**。`tests/test_app.py`
   那张恰好四处，其中**请求路径**上仍是两处（普通请求的 `get_session`；问答流式端点 `api/chat.py`
   的答案线程——带 yield 的依赖在响应体开始消费**之前**就退出，流里那份 Session 只能自持自提），
   另两格走**没有请求、走不到 `get_session`** 的一次性通路：入口侧 `processes/bootstrap.py`、
   工具侧 `tools/probe_retrieval_baseline.py`；worker 侧全部在 `workers/` 里
   （`tests/test_workers_claim.py`）；入口的事务形状按文件点名（`tests/test_process_worker.py::_ENTRY_TX_QUOTA`）。
   那两格各是一次**显式裁决**：一次性 CLI 没有请求，而引导写下的四行必须是一个原子单位（半途而废的
   比拒绝启动更难查）；探针造的评测世界必须落库，否则 `--keep-scratch` 留下的 SQLite 空着而同目录的 Lite
   文件有行，两半互相指对方漏了。**登记不等于放宽**——两格各给 1 不给 2，且工具那一格不继承给整族探针
   （`probe_first_token` 那两枚仍由自己的 AST 闸钉成零提交）。改任一张配额表就是重新裁决事务边界。
   三张表的当前配额字面值与理由在 `rules/http-entry.md`。

**上游与失败**

6. 失败控制只有一个入口：`llm/{classify,policy,call,breaker,wiring}.py`（向量在
   `llm/embeddings.py`，工具决策环在 `llm/toolcall.py`，工具那一跳的**超时 / 重试 / 熔断信封**在
   `llm/tool_attempt.py`——它是 `run_call` 的第三个消费者而不是第二个入口：决策仍只走 `policy.decide`，
   携带 kind 的自有信号统一认 `policy.KindedFailureError` 基类）。调用点不得自拼 try/except + sleep，
   也不得自己判 `except TimeoutError`，不得引入第二条 vendor 客户端。

7. 四条已定：已向用户吐过 token 就不重试；降级不静默（响应要能看出实际模型与 degraded）；
   没退路时给来源不给编造的答案；embedding 不参与降级链。

8. 不新增 `FailureKind`——它连带改 `is_retryable` 分区表与 `classify._BREAKER_GROUPS`，
   判错代价分别是「该重试的不重试」与「熔断永远空桶」。

9. 量上游的带凭据工具住 `src/kb/tools/probe_*.py`，形状是处方：走生产链、单一注入缝、三态判定、
   失败后补对照、退 0/1/2、不进 `make test`。见 `kb-upstream-probe`。

**静默出错这一族**

10. 留痕不许静默，且**码之间不许互相顶替**：降级码、截断码、丢弃原因、对账漂移类型各有归属，
    合并计数就失去了「该动哪个旋钮」的线索。缺证据要写成未验项。

11. 枚举列的脏值在两种方言上是**两种坏法**，两侧都不许整实体读：SQLite 在行加载期抛裸
    `LookupError`（而 `core/errors.py` 只映射 `AppError` ⇒ 用户侧 500），真 MySQL 则由
    `mysql.ENUM` 把成员外的值**静默折成空串**——它不等于任何一档，于是走进「谁都不匹配」那条
    分支且零报错。要么逐列取数、要么 `cast(..., String())`、要么别读（deferred 后 setattr 会搬
    炸点）；窄读之后**必须自己判**（把 `Enum(...)` 的 `ValueError` 翻成 409），否则 MySQL 侧只是
    把 500 换成了沉默。上游实现坐标与真库读数在 `rules/migrations.md` 与 `tests/test_roster_mysql.py`。
    同族另量一条：**`information_schema` 的 `column_default IS NULL` 不等于「这列没有默认值」**——
    NOT NULL 的 ENUM 列即使 DDL 无 DEFAULT 也有隐式默认（成员表第一个），严格模式不拦省略，于是
    「写方没填」与「写方填了首档」在库里同形（现量 `tests/test_api_qa_sessions_mysql.py`）。
    **同族两条，方向相反**（2026-12-21 现量 `tests/test_api_ops_metrics_mysql.py`）：
    **ENUM 列在 `information_schema.columns` 上是有串排序规则的**（`utf8mb4_0900_ai_ci`，非 NULL），
    别按「ENUM 走数值序」的直觉判它；同一批另量到**分组也吃大小写折叠**（此前只记在等值过滤器上）。
    后者的机制是折叠打在**列**的排序规则上——与连接那枚恰好同名，所以「连接是 utf8mb4」不构成豁免。
    于是两种写法的自由串在 `group by` 后**并成一档而计数仍闭合**：拆分丢失而总数不丢，
    按规矩 10 这两件事不许互相顶替（并档不是少数了几条）。

12. 批量写与结算**不信 rowcount**，回读再判定。理由不是「MySQL 报改变数、SQLite 报匹配数」——
    那句在本仓通路上不成立：SQLAlchemy 的 MySQL dialect 在连接期把 `CLIENT.FOUND_ROWS` 硬 OR 进
    `client_flag`（`connect_args` 摘不掉），所以经它报的是**匹配数**，与 SQLite 同侧。真正的坑是
    **同一台库、两根客户端管子两个数**：裸 `pymysql` 与 `mysql` 命令行报改变数，代码里的数是匹配数，
    「写回同一个值」那一格上两边会互相指对方错。逐条读数在 `tests/test_roster_mysql.py`。
    **那两根管子分出的不只 rowcount**（2026-12-20 第二次现量，落在字符串比较上）：`mysql` 命令行
    回 `@@collation_connection = latin1_swedish_ci`（**PAD SPACE**）而应用那条连接是
    `utf8mb4_0900_ai_ci`（**NO PAD**），于是同一条 `'a' = 'a '` 在两根管子上一个真一个假。
    所以这条规矩的射程是**「同一句 SQL 在两根管子上可以有两个答案」**，凡拿 CLI 读数当结论都要先问
    它跑在哪套排序规则上。逐格读数在 `tests/test_api_audit_mysql.py`。
    分页读满 `DEFAULT_QUERY_PAGE_LIMIT` 即抛——静默截断会被编排当成「索引里没有的行」而删掉活数据。
    **同族第三种载体**（2026-12-22 现量，`docs/progress/p8-round3.md` 格 16 §5）：清对象存储时
    **「无异常」不等于「删掉了」**——非递归 `list_objects(prefix=…)` 交回的是**前缀条目**而不是对象键，
    对那串前缀调 `remove_object` 静默通过，于是「删了一个」与「什么都没删」在返回值上逐字同形
    （回读才分得开，而回读也得用递归口径）。这一族的三种载体：rowcount、跨管子的串比较、无异常。

13. 索引侧读要显式 `Strong`：撤销可见性窗口在真服务端约 0.2s，**Lite 上复现不出来**，所以
    「本机全绿」不等于撤销语义正确。

14. 幂等键一律 `(tenant_id, dedupe_key)` 作用域，谓词里必须带 tenant；键只能由整数 id / 枚举 value
    拼（`utf8mb4_0900_ai_ci` 折叠大小写与重音）。

15. 要读「库里现在是什么」就必须 `FOR UPDATE` + `populate_existing`：identity map 命中时不覆盖
    内存值，**锁挡得住「别人同时改」，挡不住「别人已经改完」**。**同族一条库侧事实**（2026-12-19 现量，
    两档对照在 `tests/test_knowledge_bases_mysql.py::test_the_collision_recheck_runs_against_a_stale_snapshot`）：
    REPEATABLE READ 的一致读视图冻在第一句**触表**一致读上，`select 1` 这一类不碰任何表的读
    **建不出视图**；而唯一键冲突的检查读的是**最新**索引记录、不看快照。合起来的后果是
    「INSERT 撞 1062 → 用普通读复核」这套补偿形状，在视图早于对手建立时**必然**复核到空——
    那一句「挡不住别人已经改完」在写侧补偿路径上的代价是 500 而不是可分支的 409/200
    （`services/knowledge_bases/writes.py` 口径四；改不改属独立一格）。
    **同族又一条，且它直接给本条的修法加了一枚写法前提**（2026-12-21 现量，
    `tests/test_api_ops_metrics_mysql.py::test_the_snapshot_is_one_read_view_anchored_by_the_role_gate`）：
    **锁定读不许经派生表**——`select … from (子查询) for update` 会按**本事务**的一致读视图物化那个
    派生表、锁住的是那枚临时表而不是基表行，于是**静默拿到旧账**（平铺那一支照读到最新）。
    「要读库里现在是什么就 `FOR UPDATE`」这句因此只对平铺形状成立。它与优化器计划绑定，
    换库版本要重读而不是改断言。

16. 主体串只走 `acl/principals.py:principal_ref`，`acl_version` 与 `principals` 必须同批写入索引。

17. 正文渲染只允许走 `parsing.node_lines`；改切分/渲染/合并前先跑金标准指纹，它炸一次要**人审
    方向**后重抄字面值，不要顺手改成实际值。

18. token 是估算不是计费口径，只当弱信号；真正的硬保障是两个字节红线（MySQL 列宽 65535 / 索引
    舒适区 12288），**它们不是一回事，不能互相顶替**。

19. 身份绝不来自模型也不来自客户端自报：注册期与运行期两道闸，判据是结构（`agent/gate.py` 一处）；
    `ActorContext` 由装配点显式传入。HTTP 的身份头只在 `identity_source` 开启时接受，且只有
    `api/identity.py` 一个接缝。注册期那道闸的**唯一**兑现方是 `processes/bootstrap.py` +
    `services/roster/seed.py`（后者是本包唯一不走角色闸的写通路）；口令长度只住
    `core/credentials.password_length_issue`、用户名形状只住 `services/roster/users.checked_username`，
    CLI 复用而不重写。**运行期这一族的连带**：登录一落地，`session` / `cookie` / `token` /
    `password` / `credential` / `emp` 这些名字就有了真实攻击面（「模型填一张会话 id 冒充别人」
    与「填一个 `user_id`」是同件事的两种写法），所以 `gate.py` 的词根表含这六枚——
    **这是行为改动而不是名单扩充**，误伤已现量并钉成断言（`temp_id` / `page_token` / `token_type`
    一类现在被拒），收窄要连用例一起改。词根表与误伤读数见 `rules/agent.md`。

**对外面**

20. 所有响应走统一信封（`core/errors.py:error_envelope()`，构造点全仓唯一）；每个对外端点都要写进
    `docs/api.md` 且与代码同步（`tests/test_api_docs.py` 按运行时路由树 + AST 错误码对拍）。

21. `ValueError` 不是 API 面：越过 pydantic 逃出来的 `ValueError` 是我方 bug，生产侧 500 + 日志。

22. `.env` 不入库，`.env.example` 只由 `make env-example` 生成，禁手工维护（模板对我禁写）。

23. 跨字段矛盾在 Settings 构造期拒，别让它活到 worker 里才失败——worker 的失败没有「这是运维配错」
    的形状。

24. 验证结论要分层写：`make test` 全绿只到**替身级**；skip 是静默的，看 passed 数而不是看退出码
    （模块级 skip 不进 collected，所以 `collected − passed` 推不出 skip 枚数）。
    **基线数那一通要独占工作树**——改动落在测量中途，coverage 会把整张行表错位并伪造出一笔回归
    （2026-12-15 实测两通报 70% 与 98%，代码一字未动）。见 `kb-verification`。
    **两个数只能现量、不进结论**：**warnings 数要带三件事**——命令、是否带 `--cov`、跑的范围
    （单文件还是全库）。同一份代码不带 `--cov` 与带 `--cov` 量出的数不同，差额是 coverage 改变
    对象回收时机多出的 `ResourceWarning`；换范围再换一个数。跨命令比它就是比一套没定义的口径，
    任何「warnings 从 N 涨到 M」在本仓都不构成回归证据。**秒数永远不是常数**——同一棵交付树多通
    `make test-cov` 计数与覆盖率逐字相同而秒数差几十秒，把「秒数变了」读成回归是成本最低的一种错。
    逐通读数写在 `docs/progress/` 对应轮次台账里，不进本文件。
    **同族一条（2026-12-21 由立项文书学到）**：**带日期的读数必须带上它跑在哪棵树上**——SHA，
    或明写「含未提交改动」。只写「现量 → 3 failed」的读数，在下一片改动之后就**同时**失去真伪与
    可复现性：今天的复跑绿分不清「当初是假话」与「当初为真而树已变」，于是既改不掉也复核不了。
    实例与分解在 `docs/progress/p8-round2.md` 格 8 §4 第一条。
    **同族一条（2026-12-22 由真栈翻向学到）**：**RED 档不检验判据自身的自洽性**。一通「本该红」的
    运行里，红在待修的坏行为上与红在写歪的断言上，在摘要里逐字同形（同一条 `AssertionError`、
    同一发用例名）——只有翻向之后那一通才把两者分开，而那时读者已经按「坏行为已修」把整篇台账写完了。
    所以钉 RED 时要把每条锚的**预期红位置**写成可对照的一句话（哪个断言、哪一格、为什么是它），
    而不是只看「这一发会不会红」。实例在 `docs/progress/p8-round3.md` 格 16 §2：那格漏的是判据，
    而它违反的口径在同一份文件的 docstring、`.claude/rules/generation.md` 与实现里三处一致。

25. **行号引用不进活文档**：`.claude/rules/**`、`CLAUDE.md`、`README.md`、`docs/api.md`、当前轮台账、
    `src/` 的 docstring 里，指针只允许**路径 / 小节名 / 测试函数名**三种。已收口的历史台账
    （`docs/progress/p6-round1~5*.md`）与 `docs/archive/` 的冻结快照例外——那是带日期锚点的证据本体，
    改它等于用今天的行号重写昨天的读数。**复扫判据必须同时跑三种形状**：`.py:NN`、`.md:NN`、
    裸 `:NNN`（第三种还会把服务端口误抓进来——**故本条不复举那个字面量**，复举会让判据抓到
    它自己要排除的东西）。只跑 `.py:NN` 那一族的 grep 会漏掉同一份文件里的另两种形状。**另有两族不在射程内**：指向 `.venv` 里已钉版本的上游包源码的坐标（那是「我们读到
    的事实」不是「要回去改的地方」，换成小节名反而丢掉可核对性）；以及「关于行号的行号」
    （被引证的坏例子本身，留着对但每次复扫长出固定假阳性，按族登记不清零）。
    **写计数债必须同时写判据命令**：同一天、同一个仓，两种过滤管道能量出两组数——不带命令的计数
    读起来像事实，但下一位只能重新发明一套过滤法并得到第三个数。**两条连带形状**：复扫用的散文
    自己不许举一个被排除的形状（为说明「裸冒号命中全是端口」而写出 `host:port`，会让那条 grep
    抓到它自己要排除的东西）；数一份清单用带 `exit` 的旗标式，不用 awk 区间式（区间式在起点句
    于文件里出现两次时**静默重启**并把不相关的尾部算进来）。
    最近一次收口复扫的读数与分解在 `docs/progress/p7-round2.md`「步 F' 的读数」。

## 现状
**当前轮：P8 第三轮（进行中，2026-12-20 开册）**，格 1~7 的主语是 **2026-12-20 版**路线图
`resume/project-roadmap.md` 四·**任务 1**「把检索评测从『回归哨兵』升级成『分辨力表』」，
**格 8 起主语换成任务 3，格 9 换成任务 2（开册即 RED），格 10 换成任务 4，格 11~20 回到任务 2，
格 21 换成任务 5**
（格 13 是格 12 的审查处置，不是新的一格任务；**格 16~20 是任务 2 的真栈半边与收口**，
格 20 为该任务末格）
（2026-12-21 用户裁定先收任务 3 再开任务 2，故本册格号是登记序
而非任何一本任务的步骤序）。（它标题里的「阶段 1」与 `docs/progress/p8-round1.md` 标题里那个
**不是同一个东西**，引用按「册名 + 格号」点。）
格 1~7 交完任务 1 的实现步骤 1~7 与整轮收口：覆盖率字段与 `INCONCLUSIVE` 那一支（**它把 2026-12-19 那组
「四指标全 1.0」当场判成无结论**——那是窗口盖过 56 行库容的算术，不是链路强）；消融四列与三枚旗标
（`services/retrieval/pipeline.py:retrieve_staged` 让消融档与生产**共用同一个函数体**，
`ask.py:build_text_query` 因此从私有升为公开）；语料 10 篇 / 56 块 → **51 篇 / 849 块** +
16 道 staff 题逐题 `distractors`；第一组有分辨力的真读数（窗 50 / 覆盖 5.9%，恒等档与真重排档各一通，
`--reranker bailian` 那通 recall 0.8698 → 0.9323）；**身份档从两档补到三档**（新增 `partial` =
部分有权，`PARTIAL_IDENTITY = "clerk"` 只在探针侧，隐身住**世界**的 `SeededWorld.pair_groups`
而不是标注的第二份真值源）。设计推理、判据读数与逐格被现量否证的句子在 `docs/progress/p8-round3.md`。
**任务 1 的验收句今天兑现**（带日期、四列不全为 1.0、报告头写覆盖率、且覆盖三档而不是原要求的两档），
**格 7（2026-12-21）交整轮收口**：真重排那一通补到三档（staff recall 0.9323 不变、`partial` 有证据 12 格、
隐身合计 12 而 `漏回` 与 `收权丢` 全 0，`## 消融四列` 与 staff 段与补档前**逐字相同**——对拍用的是
同一把 awk，不是「看着一样」）；覆盖率基线三通跑在隔离工作树上（**首通带 4 发 RED，那个 97% 不是
基线**；交付树上的数是 `6769 passed / 31 skipped / 167 warnings / TOTAL 17555 · 399 · 98%`）；
新落一枚读 markdown 的结构闸 `tests/test_progress_index.py`（4 发，把「开册即在索引落一行」从人记得
改变成会红）。**同一格还交出一条真实的可复现性缺陷**：替身档那四发此前依赖 `uv run` 把根目录 `.env`
注进子进程才绿——`Settings(_env_file=None)` 挡得住 dotenv，**挡不住 `uv run` 的环境注入**；修法是
在替身世界写死一枚假凭据（`OFFLINE_STUB_KEY`），判据三通与两次误读（`cwd` 漂移、空转的 `env -u`）
逐条在 `docs/progress/p8-round3.md` 格 7 §3。**任务 1 的档位从此只欠一格**：真 Milvus standalone
从未覆盖分辨力表（前置是另一族四样齐，且它要验的恰是服务端过滤表达式）。
口径在 `.claude/rules/evaluation.md`「三档身份是从蓝图表派生的」「第三档（`partial`）」
与「替身档世界不读宿主凭据」三条。

**格 8（2026-12-21，任务 3）交 CI 与「他人可复现的绿」，连带四发提交**：ops 那一格整格
**第一次进 git**（`feat:`）→ 兑掉它对自己许的两张测试空头（`test:`，含当场真跑的真 MySQL 档）
→ 它自己的文档闭环（`docs:`）→ `.github/workflows/ci.yml`（`ci:`）。
**CI 不新增任何门禁**，只把 `make lint` / `make type` / `make test` / `make frontend-build`
四道既有门禁搬上 runner；真库那一族（21 枚 `tests/test_*_mysql.py`，判据
`ls tests/test_*_mysql.py | wc -l`）按裁定走**定时 + 手动**而不在 PR 上阻断。
**本格唯一的新东西是那枚常驻 `gate-teeth`**：注入三处各属一闸的漂移，逐处断「退出码
**恰为 1** 且 `FAILED` 行点名那枚用例」——不是「非零」，因为收集错误也非零而那条路径上
压根没跑到断言。它本机预演就抓到两处「计划里的假绿形状」：**锚点命中三次**（`docs/api.md`
里那枚小节标题另有两处是散文里的小节名指针，故锚点必须带换行——门禁只把**行首** `### ` 当标题）
与 **`drift && assert_red` 的短路**（注入失败时那一处既没注入也没跑而计数仍为 0，
即「牙齿没咬到」与「咬住了」同形）；另有两枚反向对照证明牙齿档自己有牙齿
（只改中文译名不改键名 → 那闸照绿，`probe` 必须返回非 0）。
**一条方向与猜测相反的壳侧事实进了本格**：`$code，`（变量紧跟全角逗号）炸的是 **UTF-8 locale**
而**不是** C/POSIX（bash 3.2.57 现量），于是牙齿档自己红在日志文案上、`set -u` 终止脚本、
`git checkout --` 漏跑、树留在脏状态——**下一通的「通过」于是建立在一个不相干的原因上**。
判据形状从此带上「每通前后各打一次 `git status --short`」。
**同日这格自己那条「不 push」的未验项被处置掉**（`main` 上已有 push，于是有了首通 runner
读数：run 在 `f219a73` 上 completed/success，`frontend` / `backend` / `gate-teeth` 三枚 green、
`integration-mysql` 按设计 skipped；判据 `gh run list --workflow ci --limit 10` → 恰一行）。
**它兑现的正是路线图那句「CI 上有一个可分享的绿链接」**，而它 green 的是 `main` 那棵树——
本分支改动不在上面。**那句「14 份」是当天的数，今天已旧**：现量
`git diff --name-only origin/main...HEAD -- src/ tests/ | wc -l` → **30**（两半 13 / 17），
按规矩 24 它得带日期读——2026-12-21 为 14，2026-12-22 格 20 复量为 30。其余未验项逐条在册（**不写枚数**——本格刚把一枚划掉，
写枚数就要为一次处置改一次；且没有任何闸读它）于 `docs/progress/p8-round3.md` 格 8 §4：
美西镜像可达性、CI 空库首通 ≠ 本机有历史状态的 `kb_p7r3`（它今天**根本没跑**，是 skipped）、
runner 的 bash 版本（首通只取结论层，未取日志）、本机无 `actionlint`、workflow 零闸读。

**格 9（2026-12-21，任务 2 开册）交的是 RED 而不是实现**（本提交**零 `src/`**，唯一改动文件
`tests/test_agent_flow_server.py`）：把任务 2 立项那三格坏行为（agent 档不流式、不读历史、
界面够不到）钉成会红的断言，并在**真栈**上量出那组带 SHA 的读数。代价是量到**那一档还有第五种
前置**——「这条库上没有第二个常驻 worker」：`drain` 领到空队只说明**本 worker** 领不到，
于是「链跑完了」与「链是我跑的」是两个事实，从此分头钉（`_EXPECTED_HOPS`）。
`server_gate` 判不到第五样（它明写「判配了没有，不判连得上没有」，更没有「有没有对手」这一维），
所以第五样今天只有一枚注释加一条断言、没有闸。另两条当场读数：对照表必须排在断言**之前**才拿得到
取证（第二通两发正红在 assert 上，`sp.report` 一次都没打出来）；两档的分岔证据从**帧形**换成
`chain` 与工具账——原锚那条「agent 恒零 delta」在接线前就有一半是假的。逐条在
`docs/progress/p8-round3.md` 格 9 §3。

**格 10（2026-12-21，任务 4）把进程级熔断器接进 HTTP 装配点**：`create_app` 从此装配一枚
`CircuitBreaker`（与 `LLMClient` 同生命周期、**不挂 Session**、**不给注入位**），`api/chat.py`
经 `_AgentTurn` 递给 `build_agent_nodes`，`api/ops.py` 第⑤区改读 `request.app.state.breaker`
——**`create_app` 参数名集合一字未改**（原先那句「接它会撞参数名集合」的裁决因此换了绕法而不是被
推翻）。路线图那句验收兑现到**替身级**：`tests/test_api_agent_breaker.py` 三发，判据是**网关计数**
而不是响应帧或耗时（「第二发不发 RPC」与「整轮被短路」在帧上同形，只有两个计数分头涨分得开），
加一发按桶生效、一发钉阈值来自 `Settings`。六通变异复验按格 8 那四条纪律跑（每通前后各打
`git status --short`、锚点字面值抄进台账）。**本格真正的产出是四条接上之后才量得到的事实**：
① `docs/api.md` 与 `api/ops.py` 那句「五区之间不是同一瞬间（作业正在被领走）」的理由**已被上一册
格 8 的真库读数否证**而从未回写——`reads.py` 口径六改了、对外那两份没改（`test_api_docs.py`
不拍散文），本格一并改口；② **`allow()` 在生产里零调用点**（判据 `grep -rn "\.allow(" src/` → 0），
于是第⑤区那列 `probes_in_flight` **恒 0 且没有生产者**，半开并发不受 `half_open_max_probes`
约束、失败窗口永不翻倍——这不是本格引入的缺陷，是本格把它的影响面**从一次性批量扩大到在线请求**；
③ `llm/call.py` 口径 2 末尾那句「接了并发调用方时要重新权衡这一条」的触发条件**今天到点**
（HTTP 进程就是并发调用方），本格登记而未裁决——改走 `allow()` 会把「已消耗而永不结算」的配额
泄漏引进在线通路，且冷却一到会有一批请求同时捶同一个坏网关而不封顶；
④ **改口那句「`false` 从此只留给直调不传」在写下的同一刻没有任何执行者**：接线把 HTTP 档从
那一支的唯一读者改成恒传非 `None`，于是 `services/ops/reads.py` 里那一行**失去读者而六道闸全绿**
——`make test` / `lint` / `type` / 变异复验都看不见「某个分支从此没人走」，只有闭环最后那通
独占树上的 `--cov` 基线看得见（本批改动面五份 100%，唯一落进 missing 名单的就是那一行）。已补第 47 发
`test_a_direct_caller_that_hands_over_no_breaker_gets_the_negative_fact` 把它关回去。
口径在 `.claude/rules/model-access.md`「熔断器的生命期与三个方法」与
`.claude/rules/http-entry.md` 第⑤区那三条；未验项逐条在册于 `docs/progress/p8-round3.md` 格 10 §4。

**格 11~15（2026-12-21~22，任务 2）交的是「契约 + 替身 + 前端接线」这一半，一条真栈读数都没有**：
格 11 把三条钉住坏行为的锚翻向（`meta` 帧因此从四键长成五键，代价是量到**`meta` 的键集全仓没有任何闸在守**）；
格 12 把档位切到界面上（元信息格读**服务端回的 `chain`** 而不是客户端选的 `mode`），代价是量到
「一枚正则少一个量词，整族静默读出空集」；格 13 是它的审查处置，根因是一条读法错误——
**读到的是「没有用例覆盖」而写下的是「契约允许的形状」**；格 14 给首字探针开 `--mode` 与工具跳数
（§9 的分档量具，交的是尺子而不是读数）；**格 15（2026-12-22）让替身层真的演流式**——
`sse/chatStream.ts` 多出一枚**流式缝**（`setDevStreamFetch`，调用点是**一次 `??` 而不是分支**），
新份 `dev/streamFixtures.ts` 交回的是一枚真 `Response`，于是界面那四支判定（首字前的 `!response.ok`、
`body === null`、逐 chunk 读、`abort`）在离线世界与真网络上跑**同一批代码**，线格式逐字镜像
`api/stream.py:encode_sse`；`error` 帧与 `ping` 仍**不演**，由 `declareDevGap` 出声（**射程而不是缺陷清单**）。
**执行级那一半不在任何门禁里**：`frontend/scripts/selfcheck-stream-stub.ts` 是一份手工跑的 node 复核件
（esbuild 打包后直驱生产 `streamChat`；20 项全绿，八枚变异里**两枚首跑没有牙齿**），
既不在 `make test` 也不在 CI，且不在 `tsconfig.app.json` 的 include 里——所以「替身字节能被读回」
今天是**跑过的人才知道**的事实，不是绿灯事实；为什么不塞进默认门禁写在格 15 与那份文件的头注
（CI 的 backend job 不装前端依赖，而这一族既有纪律是「node 不在场就是红不是跳」）。
口径回填在 `.claude/rules/web.md`「替身层演的是哪几种档位」一节。
**§8「agent 档逐块到达」从此在替身层有载体，而它的验收句要的是真栈**；§9 仍是「有尺子、没人跑」，
前置是 Docker 放行与真栈授权（8010 演示栈自 2026-12-21 起由用户保留，本批未动任何容器）。
逐格读数与被现量否证的句子在 `docs/progress/p8-round3.md` 格 11~15。

**格 16（2026-12-22，任务 2 的真栈半边）把 格 9 那组 RED 锚复跑成 `7 passed in 27.11s`**
（隔离栈 `kbp8w*`：真 MySQL 8.4 + 真 RustFS + 真 Milvus standalone + 真百炼；树锚 `3934c8b`
含未提交改动，四通逐条在册）——**零 `src/` 改动，改的只有判据**。代价是量到**第 7 格漏了自家
第 5 格的口径**：`names.count("delta") >= 1` 被无条件套到三发上，而其中一发是拒答（口径在三处一致，
见规矩 24 那条同族）。修法是按 `refusal_reason` **分派**而不是点名 `cold`——点名会让它哪天不拒答了
就静默放行。同通另三条：① **两档的分岔第一次有真栈读数**（续发 1 跳 / 5 引用 / 含锚点词，冷发 0 跳 /
0 引用 / 落 `no_relevant_sources`），**但它仍不进断言**（差额同时可由「模型多调了几次 `kb_search`」
解释，替身级那边模型是脚本、已有锚）；② **格 15 那句「§9 仍是『有尺子、没人跑』」今天改口**——
不再是「没人跑」，而是**前置断了**：同日下午 embedding 那一族名字被账号侧挡（`qwen3.7-text-embedding`
与 `-flash` 同一句 400 账单状态词，而 `text-embedding-v3` 通、生成通路退 0 ⇒ 判成**这一族名字的
计费/开通状态**，不是 key 失效也不是路由坏），格 17（§9 分档 TTFB）与格 18（真浏览器）因此卡在
**用户动作**上，登记为未验而不是已缓解；③ **共用件 `sp.wipe` 只清库不清桶，而「删了」能假成功**
（非递归列举回的是前缀条目，对前缀调 `remove_object` 静默通过）——进规矩 12 的第三种载体。
`_EXPECTED_HOPS`（格 9 立的第五样前置）的牙齿**仍未量到**：两通都 error 在 setup，没跑到那条锚。

**格 17~19（2026-12-22，任务 2 收口的前三格）交的是读数而不是实现**（三格合计零 `src/` 改动，
唯一代码改动是 `frontend/scripts/selfcheck-stream-stub.ts` 的第 8 节）：
**格 17** 第一次跑 `probe_first_token --mode fixed --mode agent`（探针自起服务 `--port 0`，
UTC 03:59:01–03:59:36，退 0）——§9 从此有带日期对照：**首字 TTFB 中位 fixed 1.610s / agent 2.417s
（差 +0.807s）而生成段持平（0.290s / 0.305s）**，慢的那一截整段落在首字之前且对得上多出的那一跳工具
（0 跳 vs 1 跳，逐发恒定）；所以 §9 那句「不劣于」只能按**分解**说，不能按墙钟说，也不能反过来判
「劣于」——单问 n=6 分得开延迟而分不开质量。代价是上一条那句时态错误被现量否证（见「仍在后面」）。
**格 18** 把 §8 拍到真浏览器上（Playwright 全局件 + 当前树自起同源服务 8020 + 演示世界容器，
UTC 04:02:05–04:05:46，六发零 console error）：**「agent 档逐块到达」第一次有执行级读数**
（正文长度增长取值数 agent 35/6、fixed 46/8），两档分岔在**时刻与元信息格**而不是帧形；
代价是量到**元信息格画着一枚已丢精度的整数**——`acl_version` 是非负 int64 而 `frameParser.ts`
声明 `number`、`AnswerDoneBlock.vue` 直接画，屏幕值 `1011776668731441800` 比
`Number.MAX_SAFE_INTEGER` 大两个数量级（机制已复现，服务端原值未取，故只登记「不精确」不写「差几」）；
另两条是量具自己先写歪的（等 `.answer__meta` 当退出、全局 `querySelector` 取到上一发回合），
凑成 `rules/web.md` 该族的**第四、五枚**——**注意编号口径**：那节小节名的「三枚」只数 DOM 本身，
这两枚是**量具的坏法**不是 DOM 事实，不并入同一序列（初稿写成「第五、六枚」是把它当成了续号）。
**格 19** 给「认不出的 `chain` 原样显示」补上第一枚
执行级载体（手工件第 8 节六发，26 项全绿 + 两道变异各抓到 2 发 / 1 发），代价是**本格自己写下的
立项主张是假话**：「缺终帧会被界面演成答完了」——`frameParser.ts:finish` 早已抛
`SseStreamViolation` 而 `streamChat` 把它收成 `stream_protocol_error`（正文与 alert 并列不互撤），
于是据此写好的 `chatStream.ts` 修复**结构上不可达**并当场撤销；这是本册「拿证据缺口填一个肯定句」
那一族的第三次（前两次：把已量到写成主张、把「没有用例覆盖」写成「契约允许的形状」），
处方从此带一条硬判据：**写「静默」之前必须先跑一遍那条通路，读源码不算**。
口径在 `.claude/rules/web.md`「替身层演的是哪几种档位」与 `.claude/rules/model-access.md`
「同一族名字会在账号侧被单独关掉」两条；逐格读数与未验项在 `docs/progress/p8-round3.md` 格 17~19。

**格 20（2026-12-22，任务 2 收口格）零 `src/`，交的是基线读数与一条流程事实**：
`make test-cov` 跑在**独占 worktree**（`5d773ac` 快照，无 `.env` / 无 `.venv` / 无前端依赖）上
→ **`6919 passed / 32 skipped / 191 warnings / TOTAL 17960 stmts · 402 miss · 98%`，退 0**，
`322.55s`（**秒数不是常数**，规矩 24）。与格 10 那通同口径（带 `--cov`、全库）可对账：
passed +83（**读数差不是归因**）、skipped 与 warnings 逐字不变、miss +2。它**关掉了格 10 留的那笔账**
（`services/ops/reads.py` 从 1 miss 回到 188/0，那句「miss 回落仍属预测」今天不再是预测），
并照出**一条新债**：`llm/toolcall.py` 里 `history_messages` 的两枚空白轮守卫**零用例执行者**
（判据 `grep -rn "history_messages" tests/` → 0）——它是格 10「有读者的行失去读者」的反向版本，
**登记不补**，因为补它要先裁「历史里的空白轮该拒答还是该丢弃」。**同族另一件要分开的**：
`api/chat.py` 首帧循环里那三行是**注释自证无生产者的防守支（射程）**，与上面那条**债**不许并成一格。
**本格最硬的一条在方法侧**：格 10 那通只抄了 `TOTAL 17794 · 400` 两列数，于是本通的 `+2 miss`
**在两通之间不可从相减得出**——基线通要么把逐文件 miss 名单一起抄进台账，要么明写「下一通只能比
TOTAL」，已回填 `kb-round-closure` 的收尾顺序第 1 步。**而本格当场复刻了自己批评的那件事**
（逐文件表初稿只落在 `/tmp`，仓里一个字没有），且**赔了一次真实事故**：
`cd` 进 worktree 之后 **Bash 的工作目录跨调用延续**，此后所有相对路径写入落在那棵树上，
`git worktree remove --force` 连格 20 台账、`CLAUDE.md` 段落、索引行、roadmap 行一起删了——
**而当时写在 §0 的「跑前跑后 `git status --short` 都为空」里的「跑后」从未执行**（跑前为空成立，
那 4 份是我自己的误写，故基线未被污染，因为误写发生在 pytest 结束之后）。处方：**独占 worktree
里只跑测量、写入一律绝对路径；「跑前跑后各打一次 status」要落成同一通内的两条命令，不能靠记忆**。
逐条在册于 `docs/progress/p8-round3.md` 格 20 §5。**任务 2 二十格到此收口**（格 20 §7 是按路线图
标号的逐条对账）：§11 那句「什么请求该走 agent、判据是什么」**今天仍零实现**——那是一格产品判断，
不是漏接的线。**而 §7 的对账新量出一条前二十格谁都没登记的欠账**：agent 链有预算摘除
（`services/agent/nodes.py:decide` 超预算时调 `shrink_history`），但它交回的降级码是
`tool_output_truncated` 而**不是** `history_dropped`（判据 `grep -rn "HISTORY_DROPPED" src/kb` →
三处：枚举定义、`services/generation/complete.py` 那唯一发射点、`prompt.py` 一句注释；
agent 通路零发射），于是「摘了一轮决策历史」
与「某次工具载荷被裁短」在 `degraded_codes` 上同形，而两者指向**不同旋钮**——这正是任务 2 §3
第 2 步那句「不能顶码」要挡的形状（规矩 10）。**且它已被一枚绿灯钉成规格**
（`tests/test_agent_history.py::test_shrinking_says_truncated_only_when_it_actually_removed`）。
登记不修：修它要动对外码集 + `docs/api.md` 降级码表 + 那枚反向断言，属独立一格的裁决。

**格 21（2026-12-22，任务 5）把「限流零机制」改写成「有机制而射程有限」**：新落
`src/kb/core/rate_limit.py`（进程内滑动窗：`RateLimitPolicy` / `RateLimitVerdict` 两枚冻结值对象 +
注入时钟 + 有界桶表），`main.py` 把它装配成 `app.state.login_rate_limits`——**又一枚进程把手而不是
注入缝**（`tests/test_api_wiring.py` 钉住 `create_app` 的参数名集合，此格一字未改），且**不是中间件**
（限流的条件是「这一枚端点付 0.074s CPU」，按路径前缀判条件等于把业务事实搬进传输层）。
`api/auth.py` 在 scrypt **之前**调它，次序 422 → 429 → 401 由**数 `verify_password` 的调用次数**钉住
而不是数状态码（429 与 401 都零 scrypt，只有计数器分得开「没付哈希」与「哈希白付了」）。
零迁移、零新依赖、三枚新 `Settings` 字段（默认 60s / 10 发 / 2048 键）；`RateLimitedError`（429
`rate_limited`）从「已定义而 `src/` 零 raise 站点」变成有发射点。**名字撞车是一格真风险**：
`FailureKind.RATE_LIMITED` 判的是**别人**限我们、`RateLimitedError` 是我方限别人，两者 value 同为
`rate_limited` 而方向相反，故落一枚 AST 锚钉「`core/rate_limit.py` 不 import 任何路径含 `llm` 的模块」
（`tests/test_api_auth.py::test_the_limiter_lives_outside_the_upstream_failure_control_module`）。
**三条逃逸段登记为射程而不是缺陷**：桶数到上界就**淘汰最久没出现的键**（失败开），所以刻意轮换用户名
的攻击者能绕开按 principal 的限流；状态每副本各一份；重启清空。那句「界面与进程不得直接暴露公网」
**没有撤销而是换了分工**——从唯一兜法降为第二层兜法（`api/identity.py:warn_identity_source` 与
`docs/api.md`「身份来源」同步改口，路线图那条验收因此兑现到替身级）。键的归一化住在**调用方**
`api/auth.py:_principal_key` 而不在机制里（机制按字节精确分桶；真库侧 `utf8mb4_0900_ai_ci` 折叠大小写
与重音而**NO PAD 不折叠尾随空格**，所以 `strip()` 是承重的）。**本格最硬的一条在观察面**：
`attempts()` 与 `tracked_principals()` 在 `src/` **零调用点**（判据
`grep -rnE "\.(attempts|tracked_principals)\(" src/` → 0），于是「谁被拦了几发」今天只活在日志里，
`GET /v1/ops/metrics` 没有一格读它——它与格 10 那列 `probes_in_flight` 是**方向相反的一对**
（那枚有字段无写者，这枚有面无人读），登记不补。覆盖率基线跑在**独占工作树**（`eb47173`，无 `.env` /
无 `.venv` / 无前端依赖）→ **`1 failed / 6944 passed / 32 skipped / 189 warnings / TOTAL 18049 ·
403 miss · 98%`，`332.23s`**（那一发 failed 是 `test_env_example.py` 的模板对拍，属规矩 22 的
**用户动作**而非待修代码——**该等待已于同日 2026-12-22 结束**，模板现含 `LOGIN_RATE_*` 三行，
那一档单独跑 `43 passed`，全库重跑读数在格 21 §7）；本格照格 20 的处方抄了逐文件 miss 名单，与格 20 的 `TOTAL 17960 · 402`
可对账为 `+89 语句 / +1 miss`，而本通新模块那一格恰是 1 miss——**这只是同数不是归因**（上一通没抄
逐文件名单，减不出落点）。那 1 miss 落在 `_write` 的清空支，**它经公开面不可达**（两个调用点都在
`max_attempts >= 1` 之后），是「无生产者的防守支」而不是漏测，docstring 已当场写明。
口径 canonical 在 `.claude/rules/auth-roster.md`「限流落在登录面」一节；12 通变异复验（逐通红发数、
M7 因「一次改两件事」不可归因而拆成 M7b/M7c）与被现量否证的两句自陈（「三步各有一发」、「少了 t=11
两实现同形」）在 `docs/progress/p8-round3.md` 格 21。

**上一册 P8 第二轮（进行中，册内仍有未勾项，2026-12-19 开册）**，主语是**旧版**路线图**阶段 2**；
格 1 交工具尝试段的失败控制
（新模块 `llm/tool_attempt.py` + `policy.KindedFailureError` 基类 + `ToolTimeoutError` 借既有 kind），
格 2 把它接进链路（`reflow.py` 的第五道「墙钟」闸 + `GenerationCode.TOOL_TIMED_OUT` 折码 +
`nodes.py:AgentNodes.attempt_budget` + `core/config.py` 的 `agent_tool_timeout_seconds` +
`api/chat.py` 的装配）。设计推理、判据读数与被现量否证的句子在 `docs/progress/p8-round2.md`。
**路线图那句验收（工具级超时先于 `agent_total_budget_seconds` 触发）今天到替身级**——两发新锚在
`tests/test_agent_nodes.py`，四样前置齐备的真上游那一档仍零覆盖，见下「仍在后面」。
**格 2 新增了一枚 `Settings` 字段**，`tests/test_env_example.py` 的模板对拍当场红过一发（规矩 22：模板对我
禁写，等的是用户跑 `make env-example`，不是待修代码）；**该等待已于 2026-12-19 结束**，模板现含
`AGENT_TOOL_TIMEOUT_SECONDS=30.0` 一行，那一档单独跑 43 passed。
**格 3（2026-12-20）交阶段 2 第 5 项「MCP 最小真通路」**：新建 `src/kb/services/mcp/`（stdio 传输层——
真 stdio 会话、握手、发现、同步封套、协作式超时与滞留；`mcp` 与 `langchain-mcp-adapters` 第一次被
`src/` 真 import，此前全仓零命中）+ 真 `FastMCP` 子进程对手件 `tests/mcp_demo_child.py` +
**38 格跑在默认门禁里**的 `tests/test_mcp_stdio.py`，`mcp` 由传递依赖升为直接主依赖。
**它只到进程级且 `src/` 侧零生产调用方**——路线图那句从此有读数，而「半件」的判定不变（四样仍零实现：
鉴权、`tools/list_changed`、`streamable_http`、任何非本仓自写的 server），逐条在册于下。
**格 4（2026-12-20，回填件）与格 5（同日，A/B 两格）交阶段 2 第 6 项「`audit_log` 读端 + 工具轨迹可见性」**：
`services/audit/reads.py` 两枚只读 + `api/audit.py` 两枚端点（**「读端不设角色闸」那条规矩的
第一个反例**，且放行进的是新立的 `_AUDIT_READER_ROLES` 而不是管理面集合）+ `features/audit/`
七枚视图与编排（**入口的可见性从此是一枚档位而不是一枚布尔**——后端有两个互不包含的放行集）。
**代码两半齐，而界面验收仍只到替身级**：对拍闸那一族全是「读源码文本」型、不执行替身，
真浏览器与真栈那一档未跑（**后端那一半另有读数**，见下一段的格 6）；
**问答面至今没有通向轨迹页的入口**（消息行不带 `request_id`），
所以「工具轨迹可见性」只兑现了从审计账进那一半。设计推理与被现量否证的八句在 `docs/progress/p8-round2.md`。
**格 6（同日）把该读端在真 MySQL 上跑通**（`tests/test_api_audit_mysql.py`，**零 `src/` 行为改动**，
只有 `reads.py` 三处 docstring 回填）：交出的第一条是**那笔大小写折叠的欠账已量到且比立项那句更宽**
（折叠也打在 `action` 过滤器上，两笔只差大小写的请求确实并成一条轨迹，而读侧刻意不挡），
另三条是立项没料到的方向——`utf8mb4_0900_ai_ci` 是 **NO PAD**（尾随空格不折叠，故口径五在真库上
成立的理由换了）、角色闸读的 `user.role` 是**真 ENUM**（本表无 ENUM ≠ 本档无可证）、
两条 `EXPLAIN` **否证了口径二原先预测的主键倒扫**。设计推理与被现量否证的九句在 `docs/progress/p8-round2.md` 格 6。
**格 7（同日）交 README 的演示资产**（`docs/demo/` 十一张真截图 + 一段 25.44s 录屏 + 一条真 curl 答案流，
`README.md` 的 `## 演示` 排在 `## 目录` **之前**——用户裁定；录屏另有一发 B 站内嵌链接，
**仓内 mp4 是正本、站外那份不受任何闸保护**）：拍的是真浏览器 + 真服务端 + 真 MySQL 8.4 +
真 Milvus standalone + 真百炼（8010 / 租户 `p8web` / 知识库 14），**零 `src/` 与 `tests/` 改动**，
唯一一处代码改动是 `ChatPage.vue` 的两枚假话句（「本界面没有历史读端」——就在侧栏有「历史会话」那一面的同时，
它自 2026-12-18 起为假，而四道前端闸全绿）。另交三条读数：`audit_log` **只有两族写者**（固定管线问答零行，
故审计账不等于问答账）、agent 档那一发**零 `delta` 帧**（整段答案只在 `done`），
以及两条写给下一次 e2e 的 DOM 事实（antd 两字中文按钮标签**插空格**、`.answer__markdown` **只在落定后挂载**
故等它 = 拍不到中间态）。设计推理与被现量否证的句子逐条在 `docs/progress/p8-round2.md` 格 7 §4
（其中一枚是**图注按代码写、不按像素写**：五格与实拍不符，含授权那一格拍的是**空账面**；
另两枚收在「只能靠访问外部页面拿的读数在本仓不可复现」与「嵌什么要先问在哪个平台上被读」）。
**格 8（2026-12-21，回填件）交阶段 3 第 9 项的读端那一半**（`GET /v1/ops/metrics`：把八张账目表聚合成
五区只读快照；第七枚角色闸 `require_ops_reader` 与 `_OPS_READER_ROLES`——**第一次有两枚集合成员相同
而常量分开**；`llm/breaker.py` 的 `snapshot()` 走 `_view` 不走 `allow()`，故一次页面刷新不烧半开探测额度）：
**代码 2026-12-20 就写完了，却从未进过 git**（`src/kb/api/ops.py` 与 `src/kb/services/ops/` 是 untracked，
而 `docs/api.md` 的端点小节与两枚机器闸同步早已写下），且它对自己许了**两张空头支票**——
两处 docstring 与 `docs/api.md` 一行按名字指的测试文件当时**根本不存在**（全仓没有一枚闸枚举 `tests/`
下的文件名，判据 `grep -rEn "rglob|glob\(" tests/*.py`）。本格交测试半边
（`tests/test_api_ops_metrics.py` 45 发、`tests/test_llm_breaker.py` 11 → 16 发、
`tests/test_api_ops_metrics_mysql.py` 真 MySQL 8.4 八发跑在主栈 scratch 库 `kb_p7r3`，
**不建库不删库**、主库 `kb` 复核仍停 `0001_initial`）与文档闭环，并交出四条**只在真库上量得到**的读数：
一次快照其实**是同一个读视图**（锚在角色闸那条窄读，故 `reads.py` 口径六「五区之间可能不闭合」被否证）、
**锁定读不许经派生表**（经它拿回旧账且零报错——进规矩 15 的写法前提）、
ENUM 列的 `information_schema.columns.collation_name` **非 NULL**
（`utf8mb4_0900_ai_ci`——别按「ENUM 走数值序」判它，与规矩 11 那条 `column_default` 同族而方向相反）、
以及**分组也吃大小写折叠**（放宽格 6 那句「折叠只打在等值过滤器上」）。两格合起来说的是同一件事：
**折叠打在列的排序规则上**，与连接那枚恰好同名，所以「连接是 utf8mb4」不构成豁免；
后果是「两种写法各占一行」的界面预期在真库上不成立。
第⑤区**当时**经 HTTP 恒 `instrumented is False`（当时的裁决不是漏接：接它会撞
`tests/test_api_wiring.py` 钉住的参数名集合）——**这一句 2026-12-21 起要按下一段改口**：
绕法换成了读 `app.state.breaker` 而不是加参数位，故经 HTTP 恒 `true`。
**前端至今没有运维页**，八面那句不覆盖它。
设计推理与被现量否证的句子逐条在 `docs/progress/p8-round2.md` 格 8（**第一句是路线图自己**：
「ops 那格当前把工作树弄红了」——按当下的树不成立（复跑同一文件 14 passed），**而它缺的不是真假而是
锚点**：那通读数没记自己跑在哪棵树上，故今天既不可复现也无从判断它当时红在哪三发。
口径进了规矩 24 最后一段，本格不复述）。
**再上一册 P8 第一轮（进行中，册内仍有未勾项）**，2026-12-17 由 P7 第二轮步 F' 开册，同日步 A 交付知识库读写通路的
后端那一半、步 A-4 交付 `GET /v1/whoami` 的两格展示事实，2026-12-18 交付问答历史的读端与界面
（`GET /v1/qa-sessions` 两枚 + `features/qa/` 四枚视图与编排），同日把这两枚读端在真 MySQL 上跑通，
2026-12-19 把知识库建档那一族十发也在真 MySQL 上跑通（零 `src/` 改动，交出一条进规矩 15 的库侧事实）；**同日交付路线图阶段 1 的三格**：agent 图接进 HTTP 问答（生产装配点在 `services/agent/` 一侧，CLI 与 HTTP 两个入口共用）、真嵌入 + 真语料的第一组检索数字（探针 `tools/probe_retrieval_baseline.py`，报告只落 stdout）、agent 链的真环境档两族（`tests/test_api_agent_mysql.py` 换真库、`tests/test_agent_flow_server.py` 四样齐真栈六发并与固定管线对跑），收尾是同一天的文档闭环与全库基线两通。**那两组带日期的数字抄在 `README.md`「阶段 1 的两组带日期真读数」一节，本体住台账**。
**逐格交付清单、基线数、判据读数、
本步自己写下又被现量否证的假话，第一轮在 `docs/progress/p8-round1.md`、第二轮在
`docs/progress/p8-round2.md`**；已完成轮次索引在
`docs/progress.md`（P1→P5、P6 五轮、P7 第二轮 A'-1…F' 十四格 + 文档闭环）。
**别在本文件找基线数**：它没有闸读，会静默变旧，现量请按 `kb-verification`。

已定的框架裁定：P8 的 web 用 **Vue + Ant Design Vue**，部署是**同源 + 同进程挂 `StaticFiles`**
（不是反代，且挂载是 `KB_WEB_DIST` 的 opt-in，默认后端-only），工具链标准 Vite + npm。
登录页已裁为**独立整屏 `/login`**（无注册入口）。八面（登录 / 外壳 / 问答 / **问答历史** / 知识库 /
文档 / 授权 / **审计账**）已交付到**替身级**——真浏览器那一档 2026-12-20 起有**「人看一眼」的读数**
（`docs/demo/` 十一张 + 一段录屏，跑在 8010 真栈上；**零断言、单视口、无门禁**，故它是资产不是验收），
真进程栈（`*_server.py` 那一族）仍欠，见下。
（**问答历史读端、知识库建档、审计账读端三族今天都有真 MySQL 读数**：三通都是服务层与 ORM 直调，
不经 HTTP，所以它不改变「界面只到替身级」这句话，也不构成任何 `*_server.py` 档的读数。）
「六面」那个词从 2026-12-18 起不再覆盖全表（多出来的一面有独立路由与独立端点，不是问答面的一格）：
前六面的集合定义在 `docs/progress/p8-round1.md`「界面本体」一节（那里明写「六面齐」今天是**射程定义**
而不是完成度），第七面在「问答历史的两枚读端与两枚视图」一节，**第八面（审计账两面：列表与
一次请求的轨迹）在 `docs/progress/p8-round2.md` 格 5-B**。上面那枚面数**没有任何闸读**——
它同批要人跑的那几处在 `rules/web.md` 判据 4。

仍在后面（在册未收口——这些是约束，不是历史）：

- **agent 工具那一跳的超时 / 重试 / 熔断：模块与接线都落了，真上游那一档仍零覆盖**（`llm/tool_attempt.py`
  + P8 第二轮格 2 的四样接线）。消费点现量一枚（判据**按调用式**扫：`grep -rn "run_tool_attempt(" src/`
  → `services/agent/reflow.py` 那一处；按裸名扫另有定义、`__all__` 与两处文案，同 `password_length_issue`
  那一课），路线图那句验收今天有的是**替身级两发**（`tests/test_agent_nodes.py` 的值锚 + 行为锚，
  两枚变异各量过牙齿），真百炼 + 真网关上「工具级超时先于整轮预算咬人」从未真触发过一次——
  它要的前置是 `*_server.py` 那一族（**五样**，第五样自 2026-12-21 格 9 起在册：这条库上没有
  第二个常驻 worker；全库其余「四样齐」的措辞属任务 2 那一族的回写射程，已登记不擅改），
  而那一族的现有六发不含挂起的工具。**熔断那一路的限定同日换词**（格 10）：
  `CircuitBreaker` 此前唯一的构造点在 `processes/worker.py`，所以「实现了工具级熔断」必须带
  「仅 worker 路径」；现在 HTTP 进程也装配自己那一份，准确的说法是「**agent 档 HTTP 通路上已接，
  到替身级**」（`tests/test_api_agent_breaker.py` 三发，固定管线 `mode="fixed"` 仍不接它，
  而真上游从未把它打跳过一次闸）。
  **另有一条不是「未接线」
  而是「接线也治不好」的边界**：超时是协作式的，判据只落在尝试边界上，工具真挂住那一半仍由它自己的
  传输超时兜——别把这一格读成「工具挂起已治好」。口径在 `rules/agent.md`（「不用 `ToolNode`」那条之后）
  与 `rules/model-access.md`（「模型失败控制只有一个入口」一节）。

- **CI：定义在场，`main` 上已有首通 green，而本分支的改动从未上 runner**（2026-12-21 P8 第三轮
  格 8 落 `.github/workflows/ci.yml`；同日现量改口，原先本条写的是「runner 至今零读数」）。
  它跑的是四道既有门禁（lint / type / test / **frontend-build**）——**不是 README「测试与门禁」
  那五道**：`make fmt` 是就地改写文件的（其只读形态本机量出 17 份文件会被重排，整树格式化属
  独立裁决），`make test-cov` 的覆盖率从来没有判据。**别把「CI 绿」读成「五道绿」**。
  另有一枚常驻 `gate-teeth` 注入契约漂移断「某道闸必须红」（形状与四条纪律在 `rules/evaluation.md`
  「写 CI 侧的任何正对照都得照抄 teeth 档那四条纪律」那条）。路线图那句验收**「CI 上有一个可分享的
  绿链接」今天兑现了**（判据 `gh run list --workflow ci --limit 10` → 恰一行：run 在 `main` 的
  `f219a73` 上 completed/success，四枚 job 里 `gate-teeth` 亦 green、`integration-mysql` 按设计
  skipped）——**但它 green 的是那棵树，不是本分支**：workflow 的 `push` 只列 `main`
  （判据 `grep -rn "branches:" .github/workflows/ci.yml` → 唯一命中），本分支虽已 push 而未开 PR，
  所以格 9~20 的改动至今零 runner 读数（当时写的是「格 9 / 格 10」，本册此后又交了十格，
  按规矩 24 那句话要跟着射程走）。**且 workflow 文件本身不在任何闸的
  射程内**（判据 `grep -rn "\.github" tests/` → 0），所以「CI 与 Makefile 目标脱钩」只会红在
  runner 上而不会红在 `make test` 上。口径在 `rules/evaluation.md`（「CI 的射程与门控表是两把尺子」）
  与 `docs/progress/p8-round3.md` 格 8。

- **真 MySQL 一档：问答历史、知识库、审计账读端、运维快照读端四格已跑，`*_server.py` 那档另说**。
  **CI 那一档是第五种前置而不是这四通的重跑**：它跑在一次性容器里 `alembic upgrade head` 之后的
  **空库**上，而这四通跑在**有历史状态**的 scratch 库上——前置不同则读数不可互顶（规矩 24 同族）。
  四通都跑在主栈 scratch 库
  `kb_p7r3`（现量 `alembic_version` = head `0007_auth_session`、服务端 8.4.13）：
  `tests/test_api_qa_sessions_mysql.py` 十六发、`tests/test_knowledge_bases_mysql.py` 十发、
  `tests/test_api_audit_mysql.py` 十七发（2026-12-20）、
  `tests/test_api_ops_metrics_mysql.py` 八发（2026-12-21），
  逐格读数与被它们否证的句子分四节写在
  `docs/progress/p8-round1.md`（「问答历史读端的真 MySQL 读数」「知识库建档那十发的真 MySQL 读数」）
  与 `docs/progress/p8-round2.md` 格 6 与格 8。
  知识库那一通交出一条**新的库侧事实**（进规矩 15）：一致读视图冻在第一句**触表**一致读上，
  `select 1` 建不出视图——于是「撞键之后那次普通复核」在视图真冻住时必然看不见对手行。
  审计读端那一通交出**规矩 11 与 12 各一条**：同一台库上 **ENUM 成员解析吃尾随空格而
  `utf8mb4_0900_ai_ci` 的串等值不吃**（方向相反，故「脏值折成空串」那一族要按列型说而不能按
  排序规则说）；以及 CLI 与应用连接在同一串比较上反向（规矩 12 的射程因此从 rowcount 放宽到
  「同一句 SQL 两个答案」，两处都已就地改）。
  运维快照那一通交出**规矩 11 与 15 各一条**：ENUM 列**带**列级排序规则且**分组也吃**大小写折叠
  （已并进规矩 11 那一段）；以及**锁定读不许经派生表**——经它拿回旧账且零报错（并进规矩 15）。
  同通第一条读数否证了 `src/kb/services/ops/reads.py` 自己那句「五区之间可能不闭合」：
  一次快照**确实是同一个读视图**，锚在服务层第一句角色闸的那条窄读上。
  **四通的卡点从来不是「没有一台升到 head 的库」**（2026-12-17 那两句已被现量否证三次）：
  同一套前置（主栈 `kb-mysql` + 既有 scratch 库 + 一枚口令）就够了，不需要 `make bootstrap`
  也不需要起进程——真卡点一直是**那一通没人跑**。2026-12-19 之后这句话要按族说清：
  `*_server.py` 那一档在 **agent 链**上真跑过（四样齐隔离栈，六发全绿，见台账「agent 链的真环境档」一节），
  问答历史与知识库那两族的 `*_server.py` 仍没人跑（它的前置是另一族：真 Milvus standalone，整链另需 RustFS 与百炼 key，对照表在 `rules/evaluation.md`）。
  主库 `kb`（`kb-mysql`）仍停在 `0001_initial`——**新建库要用户明说**，动主库也要。
  升库形状复核判据（换库名即复用；`alembic_version` 只有 `version_num` 一列，别顺手 `select table_name`）：
  `docker exec kb-mysql sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -uroot -N -e
  "select version_num from kb_p7r3.alembic_version"'`（只回版本行，不打印口令）。
- **「§8 与 §9 卡在账号侧」这句从 2026-12-22 格 17 起要改口**：那是一句**时态错误**——
  格 16 现量到的 embedding 400 账单状态词（`qwen3.7-text-embedding` 与 `-flash` 同一句被拒而
  `text-embedding-v3` 通、生成通路退 0）**在同日零用户动作后自愈**，而上一通把它写成了一件**状态**。
  后果不是措辞不准而是它成了永久前置：照那句写，格 17/格 18 根本不该被开出来。
  成因判定（账号侧而非代码侧）未被否证，被否证的是「还关着」——所以
  `rules/model-access.md` 那条从今天起带**复跑对照**一维（原判据只证「当时被拒」，证不了「现在仍被拒」）。
  §9 的分档读数与 §8 的真浏览器**都已交**（格 17、格 18）。仍没读数的是 `_EXPECTED_HOPS` 的牙齿
  与「agent 档换来质量增益」那一格（两档引用同为 5 条，这组数分不开质量）。
  「换名不构成解法」的两条理由仍成立（既有索引那半边是旧模型写的；换名要连 `EmbeddingSpec`
  与集合一起重建，那是语料重灌而不是一个参数），读数在台账 格 16 §4 与 格 17 §3。
- **界面只到替身级**：`make test` 全绿对前端零证据力（没有一行读到 `.vue`），而 `make frontend-build`
  不在 `make test` 里。**「也没有 CI」那句从 2026-12-21 起要改口**：`.github/workflows/ci.yml`
  已在场（四枚 job，含一枚常驻注入漂移的 `gate-teeth`），且 `main` 上已有首通 green——
  **而「`frontend` 那一枚 green 覆盖的前端树与本交付树逐字相同」这句到 2026-12-22 不再成立**：
  那是 2026-12-21 的读数（当时判据 `git diff --name-only origin/main...HEAD` → 24 份里零份在
  `frontend/` 下），格 12/13/15/19 之后现量 `git diff --name-only origin/main...HEAD -- frontend/ | wc -l`
  → **11 份**，所以「`make frontend-build` 从未在他人机器上跑过」对**本分支的前端改动**重新为真。
  **而它对「界面只到替身级」这条结论一点没动**：runner 上跑的是 `vue-tsc` + `vite build`，
  不执行替身、不起页面，五道对拍闸仍是读源码文本型。首通 green 的另一半仍要限定：
  `src/` 与 `tests/` 有 **30 份**差异不在那棵树上（判据
  `git diff --name-only origin/main...HEAD -- src/ tests/ | wc -l`，两半 13 / 17；
  2026-12-21 那通记的是 14 份、两半各 7，已按规矩 24 改口为带日期的读数），
  所以**格 9~20 的 RED、接线与读数从未被 runner 验过**。
  **另有一层比「没跑」更硬**：没有任何闸读 workflow 文件本身（判据 `grep -rn "\.github" tests/` → 0），
  所以「CI 与 Makefile 目标脱钩」只会红在 runner 上而不会红在 `make test` 上。
  判据住在 `rules/web.md`（产物 `sources` 差集那一族），
  真栈那一档欠的是同一组用户动作（起 Docker、写 `.env`、授权升库、跑 `make bootstrap`）。
  **另有一层比「没跑真浏览器」更硬**：前端那五道对拍闸**全是「读源码文本」型**——不执行替身、
  执行级那一半自 2026-12-22 格 15 起**有载体而不在任何门禁里**（node 手工复核件，见现状段）；
  不起页面，所以 `dev/fixtures.ts` 各 handler 的分支与两面页的模板表达式**连替身级执行覆盖都没有**；
  这一族唯一的强制力是「写了新面而不登记 → 当场红」（2026-12-20 以「旧闸读新树」正对照量过）。
  **同族第一次现量到代价**：2026-12-20 拍演示资产时在人眼里暴露一句假话（`ChatPage.vue` 的
  「本界面没有历史读端」，而问答历史那一面 2026-12-18 就在侧栏），四道闸**全绿**且改口后**仍无闸**——
  文案一类不在任何闸的射程内，只能靠人看。
- **审计与工具轨迹只兑现了一半**：问答面的消息行不带 `request_id`，所以「那一次问答连了几次工具」
  在界面上**点不进去**（只能从审计账列表进轨迹页）。补它要么给消息行补一列（写侧改动，属服务层那一格），
  要么与下面的 MCP 管理端同批。同格另登记：替身层抄的第二份上界**没有一枚对拍闸**
  （五道闸拍键集与字面量、不拍数字），判据在 `docs/progress/p8-round2.md` 格 5-B §5。
- **运维出口只交了读端那一半**（2026-12-21 格 8）：`GET /v1/ops/metrics` 五区在替身级与真 MySQL
  都有读数，而**未做的那几件不是「接线漏了」**——界面零格（没有 `/ops` 页面，也没有通向它的入口，
  今天只能 `curl`）、按小时的时序曲线、块与向量的对账、保留期与清理、告警、Prometheus 文本出口。
  **另有一格是裁决而不是欠账，且它 2026-12-21 改口过一次**：第⑤区经 HTTP 从「恒
  `instrumented is False`」变成**恒 `true`**（格 10 把 `api/ops.py` 接上 `app.state.breaker`，
  绕法是读把手而不是加参数位）；裁决的那半没变——熔断状态本属进程内、**跨副本不可聚合**，
  所以界面不许把它画成「一切正常」，也不许把本进程的空桶画成集群健康度。
  **还有一条只登记不修的瞎格**：`by_kind` 的谓词只认 `pending` / `running`，被静默折成空串的脏
  status 进了 `unrecognized_status_rows` 却对 `by_kind` 整个隐身——「按 kind 看积压」对它读不到，
  而响应里没有任何一句话说明这件事（规矩 10 缺的第三句）。修它要动响应字段表，属独立一格。
- **熔断的半开那一档在生产通路上没有消费者**（2026-12-21 格 10 现量，登记而未裁决）：
  `llm/breaker.py:allow()` 是唯一写 `probes_in_flight`、唯一持久化 OPEN→HALF_OPEN 的方法，
  而全仓 `src/` 零调用点（判据 `grep -rn "\.allow(" src/` → 0；生产判据是
  `llm/call.py:blocking_groups`，它读只读的 `state()`）。后果分两半，别并成一句：
  **恢复仍成立**（冷却后 `blocking_groups` 翻空，熔断不会永远开着），但半开并发不受
  `half_open_max_probes` 约束、失败窗口永不翻倍（`record_failure` 那句读的是**存储态**），
  且第⑤区那列 `probes_in_flight` **恒 0 而无生产者**。`llm/call.py` 口径 2 末尾那句
  「接了并发调用方时要重新权衡这一条」的触发条件**今天到点**（格 10 把 breaker 接进了并发的
  HTTP 进程），本格按 RED-first 的相反方向处理——**只登记不改**：改走 `allow()` 会把「探测已消耗
  而永不结算」的配额泄漏引进在线通路，不改则在线请求在冷却到点时是一批同时捶同一个坏网关。
  两条出路各有代价，属独立一格的裁决。口径在 `rules/model-access.md`
  「熔断器的生命期与三个方法」与 `rules/http-entry.md` 第⑤区那三条。
- **限流：机制与接线都落了（2026-12-22 任务 5），而它没挡住的那一段仍归部署层**。登录面按
  `(租户, 用户名)` 有进程内滑动窗（`LOGIN_RATE_*` 三项、默认 60s / 10 笔，超了 429 `rate_limited`
  且**不再付那次 scrypt**；口径 canonical 在 `rules/auth-roster.md`「限流落在登录面」）。
  **三条逃逸段不是接线能治的**：每副本各一份（n 副本 = n× 额度）、重启清空、键随用户名变
  （轮换用户名撞上桶表上界后**淘汰是失败开**的）——所以**全局 CPU 上界仍只有网关挡**，那句
  「界面与进程不得直接暴露公网」从唯一兜法降为**第二层兜法**而**没有撤销**。
  **两个数到今天仍未量**：0.074s/次 是本机数（生产机从未跑过一次 scrypt 计时），
  真栈与多副本那一档零读数——`test_a_second_process_starts_with_an_empty_window` 只到
  「同进程内两棵 app」，它不是重启读数也不是副本读数（变异复验逐通红数在
  `docs/progress/p8-round3.md` 格 21 §3 的表里：12 枚 + M7 的三通拆解，全退 1，只到替身级，规矩 24）。
  **另有一格观测缺口登记不修**：`attempts()` 与 `tracked_principals()` 在 `src/` 零调用点
  （判据 `grep -rnE "\.(attempts|tracked_principals)\(" src/` → 0），所以被拦次数今天**只在日志里**，
  `GET /v1/ops/metrics` 五区没有它——与第⑤区那列 `probes_in_flight` 的「恒 0 而无生产者」同族而方向相反
  （那枚是有字段无写者，这枚是有面无人读）。
- **口令复杂度/字典/复用检查零机制**：长度那一半有（`core/credentials.password_length_issue` 全仓
  唯一），复杂度没有。按词族扫会抓到自己的否认句，要按结构扫（判据见 `rules/auth-roster.md`）。
- **名册缺改写与删除通路**：用户能建能改，部门**只能建**（`services/roster/departments.py` 只有
  `create_department` / `list_departments`，没有 `PUT /v1/departments/{id}`）；两族都不能删。
  降档/复权也没有通路——最后一个现役超管被误停的下场仍是手工写库恢复（预防在 `users.py` 口径八）。
- **P7 收口两档串链未跑**（替身级与真栈串起来那一格）。
- **`feedback` 表零写者**；`REINDEX_ALL` 这个 kind 既无 handler 也无生产者。
- **MCP：通路已证到进程级，链路与管理端两格未做**（2026-12-20 P8 第二轮格 3）。已交的是
  `src/kb/services/mcp/stdio.py`（一条真 stdio 会话）与 `tests/test_mcp_stdio.py` 的 38 格真往返；
  **未交的是接线**——`grep -rn "services\.mcp" src/ --include="*.py"` 现量 **0**，所以「agent 的一次
  问答里连了几次 MCP」这条口径今天只有代码形状、没有读数，而装配期发现（`get_tools()` 是协程）
  仍无生产调用方。**另有三格独立在册**：① **管理端要能看见 MCP**（用户 2026-12-19 明确要求登记为任务：
  配了哪个 server、连没连上、发现几枚、哪枚被拒、哪行 allowlist 没生效——今天这些只活在 pytest 里）；
  ② **真实第三方 server 那一档零实现**（鉴权、`tools/list_changed` 热更新、`streamable_http` 传输，
  含 `resume/` 那个飞猪设想）；③ **新包不在 agent 层 import 禁线的射程内**（那条 AST 闸按
  `_agent_modules()` 只 glob `services/agent/**`），所以「别在 MCP 层造第二套上游客户端」
  今天没有结构闸。口径与读数在 `rules/agent.md`「MCP 的 stdio 层」与 `docs/progress/p8-round2.md` 格 3。
- **一枚现役凭据形状的文件曾在公开仓**：`docs/progress/测试用户.md`（`e71f0ff`，2026-12-19）自 P8 第一轮
  起在册三轮未处置，2026-12-21 裁定「轮换 + `git rm`，不重写历史」后由本分支从树里摘掉。**代价写在明处**：
  不重写历史 ⇒ 那串值在公开历史里**永久可读**，所以真正止血的只有**轮换**那一半，而它是用户动作。
  **推公开仓的改动前先按判据现量那枚账号还在不在役**——2026-12-22 那次推送前跑了首通读数：
  `kbp8w-mysql` 的 `kb.user` 恰 1 行仍 `super_admin` / `active`，且 `updated_at == created_at`、
  `password_hash` 自建行未变 ⇒ **轮换未做**（结构证据，不是试登录验过）；主栈 `kb-mysql` 该表 0 行。
  同通另否证了 格 7 那句按形状推的映射（文件三行是「租户 / 用户名 / 口令」，不是「用户名 / 口令 /
  长令牌」），并摘掉一处本册自己新增的泄漏（`格 18 §5` 把用户名写进了活文档）。判据与三条
  tracked 证据在 `docs/progress/p8-round3.md` 格 7 §2；同族第一次现量到「`git ls-files | grep` 对非 ASCII
  路径是假阴性」——`core.quotepath` 会把它转义掉，加 `-c core.quotepath=false`）。
- **死锁整族只写判据未量交错**——**别读成「死锁已排除」**。

容器在册：主栈 `kb-mysql` 现有四枚业务库 `kb`（停在 `0001_initial`）/ `kb_p7r2` /
`kb_p7r3` / `kb_p7r4`。**库与 head 的差距只写版本号、不写「落后 N 枚」**：head 现量
`0007_auth_session`（判据 `ls migrations/versions/*.py | wc -l` → 7），而「落后几枚」每加一枚迁移就
静默变旧一格且没有任何闸读它——2026-12-19 现量时本文件与 `rules/environment.md` 各写着一枚「四枚」。
P6 的两枚 scratch 库已删（删库是用户动作），所以 P6 第四、五轮那批并发
交错读数**今天不可复现**，引用它们只能按继承读数对待。判据与逐库 `alembic_version` 在
`rules/environment.md` 与对应轮次台账。
