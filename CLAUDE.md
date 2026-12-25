# CLAUDE.md

企业知识库 RAG 服务（Python 3.13 / FastAPI / MySQL 唯一真相源 + Milvus 派生索引 + 阿里云百炼）。

**本文件只管三件事**：跨模块硬规矩（唯一真值在这里）、「改什么先读哪份」的索引、常用命令。
模块口径、实测事实、踩坑记录在 `.claude/rules/*.md`（按 `paths:` 命中文件时自动加载）；
操作步骤在 `.claude/skills/*/SKILL.md`（按需调用）；**逐格进度、基线数、带日期的读数在
`docs/progress.md`（索引）与 `docs/progress/*.md`（一轮一份）——本文件不再存放它们**。
文档快照（按日期点，不写份数）：`docs/archive/CLAUDE.md.2026-12-12.md`（模块拆分前全文）、
`.2026-12-18.md`（那次重构前）、`.2026-12-22.md`（把 `## 现状` 的逐格叙事与硬规矩的同族证据
搬出本文件前）。现量名单：`ls docs/archive/`。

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
| `docker*`、`Makefile`、`pyproject.toml`、`Dockerfile`、`.dockerignore`、`tests/test_packaging.py` | `rules/environment.md`（交付面在 `environment-07.md` 片） | 本机环境约束与编排、镜像与公开件的两档 |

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
make build-image   # 后端镜像（多阶段、非 root；本机默认叠 mirror 基座，部署侧盖 BASE_IMAGE）
make smoke-image   # 镜像冒烟：起容器→/healthz→healthy→运行期复核→拆；一次性人工通，不在 make test 里
make test-image    # 容器内跑一遍 make test：建 --target testbed（dev 依赖不进交付层）+ 工作树快照进容器（排除 ./src，故跑的是镜像自带 src）
make run-image-ready RUN_IMAGE_ENV_FILE=… # 交付镜像接进依赖栈等 /readyz 绿；凭据只走 --env-file，不走 -e
make worker      # 常驻 worker；一次性批次用 make worker ARGS="--max-rounds 1"
make bootstrap   # 冷启动引导 CLI（规矩 19 的注册期闸的唯一兑现方）
make probe-agent-real  # 真上游档的 agent 任务面基线；需先 export DASHSCOPE_API_KEY（key 不进 Makefile）
                     # 另一档：PROBE_USE_DOTENV=1 make probe-agent-real —— 由外壳在 spawn 前 source 仓根 .env，也不回显值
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
    NOT NULL 的 ENUM 列有隐式默认（成员表第一个），于是「写方没填」与「写方填了首档」在库里同形。
    **同族两条，方向相反**：ENUM 列在 `information_schema.columns` 上**带**列级排序规则（非 NULL），
    别按「ENUM 走数值序」判它；且**分组也吃大小写折叠**（此前只记在等值过滤器上）。折叠打在**列**的
    排序规则上——与连接那枚恰好同名，所以「连接是 utf8mb4」不构成豁免；两种写法的自由串在 `group by`
    后**并成一档而计数仍闭合**，按规矩 10 这两件事不许互相顶替（并档不是少数了几条）。
    三条的机制、现量出处与逐格读数在 `rules/http-entry.md`「运维快照读端一族」（后两条）与
    「问答历史读端一族」（`column_default` 那条）。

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
    **同族第三种载体**：清对象存储时**「无异常」不等于「删掉了」**——非递归 `list_objects` 交回的是
    **前缀条目**而不是对象键，对它调 `remove_object` 静默通过，于是「删了一个」与「什么都没删」在
    返回值上逐字同形（回读才分得开，**而回读也得用递归口径**）。机制与现量在 `rules/vectorstore.md`
    对象存储一节。这一族的三种载体：rowcount、跨管子的串比较、无异常。

13. 索引侧读要显式 `Strong`：撤销可见性窗口在真服务端约 0.2s，**Lite 上复现不出来**，所以
    「本机全绿」不等于撤销语义正确。

14. 幂等键一律 `(tenant_id, dedupe_key)` 作用域，谓词里必须带 tenant；键只能由整数 id / 枚举 value
    拼（`utf8mb4_0900_ai_ci` 折叠大小写与重音）。

15. 要读「库里现在是什么」就必须 `FOR UPDATE` + `populate_existing`：identity map 命中时不覆盖
    内存值，**锁挡得住「别人同时改」，挡不住「别人已经改完」**。**两条同族库侧事实给本条加了前提**：
    ① 一致读视图冻在第一句**触表**一致读上（`select 1` 建不出视图），而唯一键冲突的检查读的是**最新**
    索引记录不看快照——于是「INSERT 撞 1062 → 用普通读复核」这套补偿形状在视图早于对手建立时
    **必然**复核到空，本句在写侧补偿路径上的代价因此是 500 而不是可分支的 409/200；
    ② **锁定读不许经派生表**——`select … from (子查询) for update` 会按本事务的一致读视图物化那个
    派生表、锁住的是临时表而不是基表行，于是**静默拿到旧账**（平铺那一支照读到最新）。
    **故本句只对平铺形状成立**，且它与优化器计划绑定，换库版本要重读而不是改断言。
    两条的机制、两档对照与逐格读数在 `rules/http-entry.md`「运维快照读端一族」。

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
    **两个数只能现量、不进结论**：**warnings 数要带四件事**——命令、是否带 `--cov`、跑的范围
    （单文件还是全库）、**缓存态**（一条命令的输出可以取决于它对哪些输入**已经算过**，而不只取决于
    仓库内容：2026-12-24 现量 `make lint` 在冷缓存那一通多打一行「无效 noqa」告警，紧接着热缓存
    同命令零告警，而 `uv.lock` 与本机的 ruff 版本逐字相同——机制与判据在
    `docs/progress/p8-round3.md` 格 37 §8，同族的镜像 403 在 §8 ②③）。同一份代码不带 `--cov` 与带 `--cov`
    量出的数不同，差额是 coverage 改变
    对象回收时机多出的 `ResourceWarning`；换范围再换一个数。跨命令比它就是比一套没定义的口径，
    任何「warnings 从 N 涨到 M」在本仓都不构成回归证据。**秒数永远不是常数**——同一棵交付树多通
    `make test-cov` 计数与覆盖率逐字相同而秒数差几十秒，把「秒数变了」读成回归是成本最低的一种错。
    逐通读数写在 `docs/progress/` 对应轮次台账里，不进本文件。
    **同族一条（2026-12-21 由立项文书学到）**：**带日期的读数必须带上它跑在哪棵树上**——SHA，
    或明写「含未提交改动」。只写「现量 → 3 failed」的读数，在下一片改动之后就**同时**失去真伪与
    可复现性：今天的复跑绿分不清「当初是假话」与「当初为真而树已变」，于是既改不掉也复核不了。
    实例与分解在 `docs/progress/p8-round2.md` 格 8 §4 第一条。
    **同族一条（2026-12-23 由求职工作集改口学到）**：**命令在场不等于读数在场**——同一条 grep
    可复跑而**答案已经换了**（那批文件里「现量 0」那句话至今能跑，跑回来是多处命中）。所以带命令的
    旧读数同样要带树锚；而**不进 git 的目录锚不住 SHA**（`resume/` 整目录被 `.gitignore` 排除），
    那里只能把这类句子改成**不随树变的结构句**——点名符号与通路，而不是报枚数。
    实例与逐条判据在 `docs/progress/p8-round3.md` 格 28 §9。
    **同族一条（2026-12-22 由真栈翻向学到）**：**RED 档不检验判据自身的自洽性**。一通「本该红」的
    运行里，红在待修的坏行为上与红在写歪的断言上，在摘要里逐字同形（同一条 `AssertionError`、
    同一发用例名）——只有翻向之后那一通才把两者分开，而那时读者已经按「坏行为已修」把整篇台账写完了。
    所以钉 RED 时要把每条锚的**预期红位置**写成可对照的一句话（哪个断言、哪一格、为什么是它），
    而不是只看「这一发会不会红」。实例在 `docs/progress/p8-round3.md` 格 16 §2：那格漏的是判据，
    而它违反的口径在同一份文件的 docstring、`.claude/rules/generation.md` 与实现里三处一致。
    **同族一条（2026-12-24 由自己一句改口学到）**：**「未收口 / 仍欠 / 要等 X」这类在册句子也要
    现量再写，不能按会话记忆写**——这类句子没有时态闸，写的时候前提很可能已经变了。实例：格 34 §7 ⑤
    那句「`main` 上那一通绿——那要等合并」落笔时合并早已发生，且 `main` 上真库档已有两通绿读数；
    同批还现量出「往已合并 PR 的分支再推提交 = 结构性零 run」这条边界。机制与读数在
    `docs/progress/p8-round3.md` 格 34 §8。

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

**上下文（常驻面）**

26. **常驻面只放约束，正文与读数按需读**：本文件每会话在场，`.claude/rules/**` 命中即**整份**注入
    （2026-12-22 起按 paths 粒度分片，母文件只留分片索引，片内正文逐字搬移不删不改），所以
    「还没做」的正文住 `docs/handoff/`（一枚一节，本文件只留索引行），带日期的读数住对应轮次台账——
    四条硬边界与文件形状在 `docs/handoff/README.md`。**扫仓必须带排除**：本仓 `.claude/worktrees/`
    下有三枚陈旧副本树（各 624M），一次单符号裸扫量到 **620** 行命中而排除后是 **356**，
    差额 264 行全是副本——拿它当结论会把已删的旧实现读成在册事实（`grep --exclude-dir=` 一族，
    `rg -g '!...'` 一族，两者不等价要按工具写）。**读数与子代理不回灌上下文**：子代理只回结论 +
    三种指针（按规矩 25），超过 ~200 行的读数先落盘再引。**钩子不是闸**：机器级八枚全 warn-only，
    且「有钩子」不等于「有信号」——2026-12-22 现量一枚对必错文件返回 0 字节静默绿的件，
    改法与四档牙齿读数在 `docs/progress/context-optimization-2026-12-22.md`「§8 L4：纪律件与钩子」，
    本轮前后的体积对照与未验清单在 `docs/CONTEXT_OPTIMIZATION_REPORT.md`。

## 现状
**当前轮：P8 第三轮（进行中，2026-12-20 开册）**，台账在 `docs/progress/p8-round3.md`。
本段只写**怎么读那一册**，不写它写了什么——逐格交付清单、基线数、判据读数、以及每一格自带的
「被现量否证的句子」都在台账里。抄进本文件就会静默变旧——理由见序言那条实测反例，此处不复述
（复述本身就是一份会分叉的债：同一句话在两个地方，改一处忘一处）。

格号与任务的对应只有一条规矩要记：**本册格号是登记序，不是任何一本任务的步骤序**——2026-12-21
用户裁定先收任务 3 再开任务 2，于是格号与任务号交错。要按任务读，开台账按格标题里点名的任务走。
四条易读错的形状：**格 13 是格 12 的审查处置，不是一格新任务**；**格 25 起那几格的任务号来自另一本册子**——`resume/project-roadmap.md` 的任务 1（止血与交付面，格 25）、任务 2（评测折叠补齐 + 一次 embedding 模型 A/B，格 26）、任务 3（一次问答的在线归因，格 27）、任务 4（agent 任务面与四指标基线，格 28 起），与本册格 1~7 那个任务 1（分辨力表）、格 16~20 那个任务 2 **同名不同事**。**格号不写死到末格**：那句「格 25 与 格 26」在格 27 落册当天就旧了，现量按 `grep -c "^## 格 " docs/progress/p8-round3.md` 取，所以标题一律点册子；格 16~20 是任务 2 的真栈半边与
收口（格 20 为该任务末格，二十格已收口）；**任务 6 占三格而不是一格**——格 22 是它的 A/C/B/E/D
（后端），格 23 是它的 F（第 9 面），格 24 是它的 H（第 9 面的真浏览器读数与演示资产），
所以要按任务读任务 6 得连着这三格看。另注意本册标题里的「阶段 1」与
`docs/progress/p8-round1.md` 标题里那个**不是同一个东西**，引用一律按**册名 + 格号**点。

各任务交付到哪一层，一句话记法（**展开的验收对账在台账，别把下面的词当读数用**）：任务 1 的
分辨力表已整轮收口且验收兑现到替身级；任务 2 交完契约 + 替身 + 前端接线，其真栈半边自格 16 起有
读数；任务 3 交 CI 与他人可复现的绿；任务 4 把进程级熔断器接进 HTTP 装配点；任务 5 给登录面落了
进程内滑动窗；任务 6 交完 MCP 的声明 / 进程账 / 装配 / 结构闸 / 两枚只读端点 / 第 9 面 /
第 9 面的四张真浏览器读数，**替身级 + 真 stdio 子进程 + 真浏览器「人看一眼」三档都有，
而 `*_server.py` 那一档仍零**（见「仍在后面」）。
**所有未收口项统一在下一节「仍在后面」，不在本段**——本段只负责把你送到对的台账。

前两册**不是当前轮**，但册内各有遗留未勾项：P8 第二轮 `docs/progress/p8-round2.md`
（进行中，遗留未勾项在册，主语是旧版路线图阶段 2）、P8 第一轮 `docs/progress/p8-round1.md`
（进行中，遗留未勾项在册；阶段 1 那两组带日期的真读数另抄在 `README.md`
「阶段 1 的两组带日期真读数」一节，本体住台账）。已完成轮次索引在 `docs/progress.md`。

**别在本文件找基线数**：它没有闸读，会静默变旧，现量请按 `kb-verification`。

已定的框架裁定：P8 的 web 用 **Vue + Ant Design Vue**，部署是**同源 + 同进程挂 `StaticFiles`**
（不是反代，且挂载是 `KB_WEB_DIST` 的 opt-in，默认后端-only），工具链标准 Vite + npm。
登录页已裁为**独立整屏 `/login`**（无注册入口）。十面（登录 / 外壳 / 问答 / **问答历史** / 知识库 /
文档 / 授权 / **审计账** / **MCP 服务** / **问答的归因榜**）已交付到**替身级**——真浏览器那一档
2026-12-20 起有**「人看一眼」的读数**，且**十面齐**（2026-12-22 补齐第九面、2026-12-23 补齐第十面）；
**张数不进本文件**，现量
`ls docs/demo/*.png | wc -l`，逐张在看什么在 `README.md`「面与截图清单」一节（**小节名刻意不含枚数**——含枚数的那份标题每补一张图就要改名并断 N 处指针，2026-12-23 量到自己就是那个代价）。
三批不同进程：前八面跑 8010，第九面跑当前树自起的 8020（8010 那个进程早于 MCP 路由），
第十面跑**另一根** 8020 进程且身份走 `trusted_headers` 而非 `session`——所以「登录之后才看得见榜」
这句在十面里只有 2026-12-22 那批算数。**影像另有两片**（枚数不进本文件，现量
`ls docs/demo/*.mp4 | wc -l`）：2026-12-20 那一片只走问答面，2026-12-25 那一片十面各走一遍且
仍跑 8010（当天按台账 格 50 那份配方重起的进程，前端产物同批重建——旧 `dist` 里没有第十面）；
两片都**只跑管理员一条身份**，故成员档的 403 与入口缺席仍只有 2026-12-22 那批 PNG 读数。
这批读数**零断言、定高视口、无门禁**，故它是资产不是验收；**真进程栈（`*_server.py` 那一族）仍欠**。
（**问答历史读端、知识库建档、审计账读端三族今天都有真 MySQL 读数**：三通都是服务层与 ORM 直调，
不经 HTTP，所以它不改变「界面只到替身级」这句话，也不构成任何 `*_server.py` 档的读数。）
「六面」那个词从 2026-12-18 起不再覆盖全表（多出来的一面有独立路由与独立端点，不是问答面的一格）：
前六面的集合定义在 `docs/progress/p8-round1.md`「界面本体」一节（那里明写「六面齐」今天是**射程定义**
而不是完成度），第七面在「问答历史的两枚读端与两枚视图」一节，**第八面（审计账两面：列表与
一次请求的轨迹）在 `docs/progress/p8-round2.md` 格 5-B**，**第九面（MCP 管理页）在
`docs/progress/p8-round3.md` 格 23**。上面那枚面数**没有任何闸读**——
它同批要人跑的那几处在 `rules/web.md` 判据 4。

仍在后面（在册未收口——这些是约束，不是历史）：

> **本段已于 2026-12-22 搬出**：全部正文逐字搬进 `docs/handoff/2026-12-22-在册未收口项.md`，
> 理由与验证见 `docs/progress/context-optimization-2026-12-22.md`。**没有一项被撤销或删掉**，
> 只是从常驻上下文挪到按需——名字逐枚留在下面，按名指过来的指针仍指得到这里。
> 交接件的规矩在 `docs/handoff/README.md`。

- **agent 工具那一跳的超时 / 重试 / 熔断：模块与接线都落了，真上游那一档仍零覆盖** → 正文在 `docs/handoff/2026-12-22-在册未收口项.md`「agent 工具那一跳的超时 / 重试 / 熔断：模块与接线都落了，真上游那一档仍零覆盖」一节
- **CI：四道门禁都有 green 读数；真库档在 PR ref 与 main 上都翻过绿，而「同一个 sha 在两个 ref 上可以有两个结论」（2026-12-24 现量：main run `51499009108` 四 job 全绿含真库档，同一批内容在 PR ref 上 `integration` 是 skipped；同日 PR #8 的 `51503575423` ~~因**先打标签再开 PR** 而第一次在 PR 未合并前四门齐绿~~——**这两半同日由全仓普查否证**：序数是错的（attempt 1 内四门齐的首通另有更早一枚，#8 与 #12 都到 `run_attempt=2` 才齐），而「先打标签再开」至多是一次赛跑（同形样本十三枚里进场十、`skipped` 三；逐枚 run 号与那条说谎的过滤器在台账 格 44 §10）。仍成立的只有后半句：那通首回的 backend 红在镜像 403，重跑即翻绿，别拿这类红改代码。**PR 档真库首读靠的是标签在场之后再推一次**（PR #21 的 `synchronize` 通四门全绿，含 `integration` 174 passed；而 `gh pr create --label` 的打标落在 `opened` payload 之后，读数在台账 格 47 §8）。**`ci.yml` 的结构语义已上常载体闸** `tests/test_ci_workflow_shape.py`（台账 格 40），镜像可达性预检的判据也从 curl 退码换成 `http_code ∈ {200, 206}`，且 **206 那一支已有 runner 首读**（台账 格 41 §6）。仍欠两样：取数纪律仍**只是口径不是门禁**（本体在 `rules/evaluation-03.md`，无 tests 载体）、以及预检那一改的 **403 那一支在 runner 上仍零读数**（本机四档对照不构成对证）。判据本身另有两课：在册那条 grep（要求路径字面量与 `read_text` 落在同一对括号内）**已死**，新旧两棵树都退 1，所以「有没有闸」只能按行为判；而「有没有用例真去读那个文件」这把尺**被自己量到太宽**——`tests/test_shell_quote_shapes.py` 的 `FILE_GLOBS` 含 `.github/workflows/*.yml`，确实读了它，但读的是内联脚本的引号形状，不钉 job / `if:` / `needs`，**故按「钉的是什么」判，不按「读没读」判**。零 run 那一族的判据是 `ci.yml` 的**触发器名单**而不是「谁发起那笔写」（现量 `push: branches: [main]`、`pull_request:` 无 `branches:` 也无 `types:`；此前那句「合并服务写进去的那一笔不出 run，而真 push 会」由 格 46 §8 追加自收回）。名单之外有四枚会重长的边界：往已合并 PR 的分支再推提交 = 永久零 run、**PR 处于冲突态（`mergeable_state=dirty`）时真 push 也不出 run**（格 44 §11，单对样本）、补打 `run-integration-mysql` 标签不产生新 run（标签**早于 run 创建**只是必要条件，不是充分条件——即上面那处划除）、`concurrency` 的互相取消是条件句不是恒语句。**外加一条取数口径**：报「四门齐」必须同时报 run 号与**事件类型**——dispatch 通可以四门齐而它在 PR 的 checks 页里根本不出现（格 44 §12），这与「run 绿而 job 含 skipped」是同一枚坑的两面 → 正文在 `docs/handoff/2026-12-22-在册未收口项.md`「CI：定义在场，四道门禁都有 green 读数；真库档在 PR ref 与 main 上都翻过绿（2026-12-24 又合并一次，main 那通四 job 全绿）；「`ci.yml` 零本地闸读」自 2026-12-24 格 40 起收窄为「结构语义那一半」并补上闸，仍欠的只剩「取数纪律没有常载体闸读」」一节
- **真 MySQL 一档：按读端逐格已跑（问答历史 / 知识库 / 审计账 / 运维快照 / 在线归因），`*_server.py` 那档另说** → 正文在 `docs/handoff/2026-12-22-在册未收口项.md`「真 MySQL 一档：按读端逐格已跑（问答历史 / 知识库 / 审计账 / 运维快照 / 在线归因），`*_server.py` 那档另说」一节
- **「§8 与 §9 卡在账号侧」这句从 2026-12-22 格 17 起要改口** → 正文在 `docs/handoff/2026-12-22-在册未收口项.md`「「§8 与 §9 卡在账号侧」这句从 2026-12-22 格 17 起要改口」一节
- **界面只到替身级** → 正文在 `docs/handoff/2026-12-22-在册未收口项.md`「界面只到替身级」一节
- **审计与工具轨迹只兑现了一半** → 正文在 `docs/handoff/2026-12-22-在册未收口项.md`「审计与工具轨迹只兑现了一半」一节
- **运维出口只交了读端那一半** → 正文在 `docs/handoff/2026-12-22-在册未收口项.md`「运维出口只交了读端那一半」一节
- **熔断的半开那一档在生产通路上没有消费者** → 正文在 `docs/handoff/2026-12-22-在册未收口项.md`「熔断的半开那一档在生产通路上没有消费者」一节
- **限流：机制与接线都落了（2026-12-22 任务 5），而它没挡住的那一段仍归部署层** → 正文在 `docs/handoff/2026-12-22-在册未收口项.md`「限流：机制与接线都落了（2026-12-22 任务 5），而它没挡住的那一段仍归部署层」一节
- **口令复杂度/字典/复用检查零机制** → 正文在 `docs/handoff/2026-12-22-在册未收口项.md`「口令复杂度/字典/复用检查零机制」一节
- **名册缺改写与删除通路** → 正文在 `docs/handoff/2026-12-22-在册未收口项.md`「名册缺改写与删除通路」一节
- **P7 收口两档串链未跑** → 正文在 `docs/handoff/2026-12-22-在册未收口项.md`「P7 收口两档串链未跑」一节
- **`feedback` 表零写者** → 正文在 `docs/handoff/2026-12-22-在册未收口项.md`「`feedback` 表零写者」一节
- **MCP：接线与管理端已落到替身级 + 真浏览器级，真上游与 `*_server.py` 两档仍零** → 正文在 `docs/handoff/2026-12-22-在册未收口项.md`「MCP：接线与管理端已落到替身级，真上游那一档仍零覆盖」一节
- **一枚曾在公开仓历史里的明文口令已轮换（2026-12-24 格 45，走生产 `hash_password` + 三次跨进程取证），仍开的是 12-23 那枚 PAT 的 revoke 与 `gh auth logout`（属用户动作）** → 正文在 `docs/handoff/2026-12-22-在册未收口项.md`「一枚现役凭据形状的文件曾在公开仓」一节（**小节名不改**：它有四处活指针）
- **死锁整族只写判据未量交错** → 正文在 `docs/handoff/2026-12-22-在册未收口项.md`「死锁整族只写判据未量交错」一节
- **agent 链的降级码不许顶替** → 正文在 `docs/handoff/2026-12-22-在册未收口项.md`「agent 链的降级码不许顶替」一节
- **历史里的空白轮：该拒答还是该丢弃，是一格未裁的前置** → 正文在 `docs/handoff/2026-12-22-在册未收口项.md`「历史里的空白轮：该拒答还是该丢弃，是一格未裁的前置」一节
- **「什么请求该走 agent、判据是什么」至今零实现** → 正文在 `docs/handoff/2026-12-22-在册未收口项.md`「「什么请求该走 agent、判据是什么」至今零实现」一节
- **agent 任务面的四指标基线：三族结论都欠同一通带凭据的上游跑**（完成率差额 / 内容轴 / 漏调成因——2026-12-24 格 47 与 格 49 各交一枚载体，替身档不证差额且两档成因结构上零在场） → 正文在 `docs/handoff/2026-12-22-在册未收口项.md`「agent 任务面的四指标基线：三族结论都欠同一通带凭据的上游跑」一节
- **镜像曾只验到「后端-only、无依赖」那一档；依赖档 2026-12-24 已有一次 `/readyz` 绿读数，容器内跑套件那一档同日落地，欠的换成「带身份头的 whoami 那一发」与前端档，而容器那一档不含任何真服务端读数** → 正文在 `docs/handoff/2026-12-22-在册未收口项.md`「镜像只验到「后端-only、无依赖」那一档」一节（**小节名不改**：它有两处活指针）
- **容器在册** → 正文在 `docs/handoff/2026-12-22-在册未收口项.md`「容器在册」一节
- **一次问答的在线归因：三处射程边界**（`request_id` 不跨进程 / `*_server.py` 那档对第十面仍零 / 指标出口与作业 DLQ 两格仍零机制） → 正文在 `docs/handoff/2026-12-22-在册未收口项.md`「一次问答的在线归因：三处射程边界」一节
