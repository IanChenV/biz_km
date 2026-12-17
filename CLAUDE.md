# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

企业知识库 RAG 服务（Python 3.13 / FastAPI / MySQL 唯一真相源 + Milvus 派生索引 + 阿里云百炼）。
**本文件只管两件事**：跨模块硬规矩（唯一真值在这里）+「改什么先读哪份」的索引。

模块口径、实测事实、踩坑记录已拆到 `.claude/rules/*.md`（按 `paths:` 命中文件时自动加载）；
操作步骤在 `.claude/skills/*/SKILL.md`（按需调用）；进度与测试基线数在 `docs/progress.md`（索引）与 `docs/progress/*.md`（一轮一份）；
对外契约在 `docs/api.md`。拆分前的 116K 全文快照：`docs/archive/CLAUDE.md.2026-12-12.md`。

## 改什么先读哪份

| 动到这里 | 读 | 主题 |
|---|---|---|
| `src/kb/services/parsing/` | `rules/parsing.md` | 四格式适配器的静默坑、IR 契约、告警口径 |
| `src/kb/services/chunking/` | `rules/chunking.md` | 切分/渲染/合并规则、金标准指纹、token 估算的边界 |
| `src/kb/services/indexing/`、`llm/embeddings.py` | `rules/indexing.md` | 写路径 reconcile、向量半边的顺序与结算 |
| `src/kb/services/acl/`、`vectorstore/filters.py` | `rules/acl.md` | 主体集物化、六条定案、派发与滞留 |
| `src/kb/services/retrieval/`、`generation/` | `rules/generation.md` | 流式预算、引用角标、失败分派表 |
| `src/kb/services/agent/`、`llm/toolcall.py` | `rules/agent.md` | 图装配、四道闸、审计、MCP 桥 |
| `src/kb/evaluation/`、`core/observability.py` | `rules/evaluation.md` | 事件账、金标闸、对账三态、测试门控表 |
| `src/kb/vectorstore/`、`services/storage/` | `rules/vectorstore.md` | 服务端 vs Lite 的行为差、RustFS 口径 |
| `src/kb/services/ingest/` | `rules/ingest.md` | 状态迁移表按写者点名、四跳的键形状、受理的补偿次序、作业进度的唯一窄读 |
| `src/kb/workers/`、`processes/worker.py` | `rules/workers.md` | 领取/心跳/常驻循环、幂等键作用域 |
| `src/kb/api/`、`main.py`、`core/errors.py` | `rules/http-entry.md` | 信封与错误码、身份接缝、readiness、进程入口 |
| `src/kb/llm/`、`core/config.py`、`tools/probe_*` | `rules/model-access.md` | 模型通路、失败分类、上游实测现状 |
| `migrations/`、`src/kb/db/models/` | `rules/migrations.md` | 两条 DDL 流离线比对怎么证 |
| `docker*`、`Makefile`、`pyproject.toml` | `rules/environment.md` | 本机环境约束与编排 |

七枚 skill：`kb-verification`（怎么验、结论分几层）、`kb-round-closure`（一轮交付的文档闭环顺序）、
`kb-migration-change`（迁移流程与真库复核清单）、`kb-upstream-probe`（带凭据探针的处方）、
`kb-local-stack`（本机起栈、隔离与 teardown）、`kb-documentation`（项目文档生成与梳理）、
`kb-er-diagram`（从 DDL / ORM 生成 ER 图）。
**这一句在本文件挂错过两次**：A'-3g 登记时为「五枚 vs 六枚目录」，2026-12-17 步 F' 复跑
`ls .claude/skills` 与 `git ls-tree --name-only HEAD .claude/skills/` → **同为 7**
（`kb-er-diagram` 已从工作树未提交状态进册），于是本句改列而不再只登记差异。
判据两条（计数债按规矩带命令）：`ls .claude/skills | wc -l` 与
`git ls-tree --name-only HEAD .claude/skills/ | wc -l`。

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
make revision m=xxx  # 依据模型变更生成 Alembic 迁移
make migrate     # 迁移到 head
make env-example # 由 Settings 反向生成 .env.example
```

单个测试：`uv run pytest tests/test_health.py::test_liveness_is_green_without_dependencies -q`

## 跨模块硬规矩

**数据与分层**

1. MySQL 是唯一真相源，Milvus 是可随时重建的派生索引：任何内容变更先在 MySQL 落库再同步到索引，
   重建成本可接受，因此不做「先写向量库」的优化。
2. 权限判定只住在 `src/kb/services/acl`，检索/问答/后台一律调它，不得各自拼过滤条件；
   无「管理员调试绕过」路径进生产。权限来源是**自建组织树**（本项目自己维护的用户与部门）+
   导入时打的标签——2026-12-15 用户裁定企业微信/钉钉/飞书三家 IM 全部移出范围（登录、通讯录同步、
   变更回调、机器人入口整族作废，不是延后也不是换一家），本条前半句因此换过来源；
   **换来源不换结论**：外部文档导入仍不在范围内，但理由改成「外部平台的 ACL 没有通路映射进自建名册」，
   不再是「三家都不提供企业内全量文档 ACL」。**代价是已知的**：`services/acl` 的主体展开今天读的是
   `department` / `department_closure` / `department_membership` 三张表
   （**「零 ORM 写者」这个定语到 2026-12-15 为止为真，2026-12-16 步 C' 起作废**——写者是
   `services/roster/` 三份模块（**2026-12-17 步 D' 起是四份**：多出 `seed.py`，
   它写 `tenant` / `department` / `department_closure` / `user` 四张，且是 **`tenant` 表全仓唯一的生产写者**
   ——那张表在此前**零写者**，判据 `grep -rn "Tenant(" src/kb/` 现量 2 处而其中一处是类声明；
   四份模块判据 `ls src/kb/services/roster/*.py` → 五枚，含 `__init__.py`），其中 `department_membership` 走 Core 侧 `insert()`，
   **按 ORM 构造点 grep 看不见它**，那是本仓第二条「量具按形状漏内容」的读数，
   canonical 在 `rules/acl.md`「名册写端不派发」一节；
   旧措辞那四张里的 `external_identity` 已被 `0006_im_layer_removed` 整表 DROP，2026-12-15 步 A'-3b
   当场否证那句「四张」），标签那一半 `label` / `label_assignment` **到今天仍零写者**
   （这一句不再靠「同样」——它原来的锚正是上面那张作废的定语），而步 C' 的端点里也没有标签通路——
   「导入时打的标签」不是「IM 撤了才悬空」，它从来没有过写端；
   运行期认人有**三档**（`IDENTITY_SOURCE`）：`disabled`（默认关）、开发期接缝 `trusted_headers`、
   以及 2026-12-16 步 B' 落的**自建会话** `session`（`POST /v1/auth/login` + `user_session` +
   `kb_session` cookie；库里只存令牌摘要，`(tenant_id, user_id)` 来自签出去又读回来的那一行）——
   那句「整个读侧权限建在『进来的 user id 已可信』这个尚未兑现的假设上」**因此拆成两半**：
   认人的通路已兑现（B'，且默认值没动，未配置的部署仍一律 401），
   **「可被认的人」这一半于 2026-12-16 步 C' 换了形状**：`user` 表不再零写者
   （`services/roster/users.py` 是它的第一个生产写者，建号即带口令），但**建号端点自己要求一个
   roster admin**，而步 C' 交付态那个 admin 没有任何来源——没有引导账号、没有环境变量后门、
   没有一次性 CLI（当时判据两条：`ls src/kb/processes/` 只有 `__init__.py` 与 `worker.py`；
   `grep -rn bootstrap src/` 六处命中全是注释与 docstring、零可执行语句，其中三处明写「步 D'」）。
   **2026-12-17 步 D' 兑现那第三样，于是两条判据当场过期，按追加式重抄**：
   `ls src/kb/processes/*.py` → **三枚**（多出 `bootstrap.py`；顺带说明旧那句为何不可复现——
   裸 `ls src/kb/processes/` 还带出 `__pycache__`，限定 `*.py` 才是可复现的形状）；
   `grep -rn bootstrap src/` → **22 处 / 12 文件**（判据两条
   `grep -rn bootstrap src/ | wc -l` 与 `grep -rln bootstrap src/ | wc -l`；其中 6 处在该文件自身，
   判据 `grep -c bootstrap src/kb/processes/bootstrap.py`），且它第一次不只是散文——命中的是那枚
   模块自己。**没有环境变量后门这一条仍未变**：`bootstrap` 不在 `Settings` 里、口令不进 argv
   （判据 `grep -rn "bootstrap" src/kb/core/config.py` 现量 0）。
   所以「冷启动是死锁的」到 D' 之后**只对没跑过引导的库成立**，而跑引导是一个显式动作
   （`make bootstrap`），不是启动期自动发生的——默认形状因此没变，变的是**钥匙存在了**。
   旧句子「在 D' 之前任何一次真登录仍落在同句 401」保留作 C' 读数；
   但理由从「没人能写这张表」换成了「写得动人的人进不来」——不是「登录能用」而是「登录与名册的
   形状和判据能用」。这一层步 C' 的形状是「**读端已就位、写端已就位但两者互为前置**」
   ——**D' 拆掉了这个环**：`services/roster/seed.py` 是本包唯一不走角色闸的写通路，
   代价与它自己的四条口径写在 seed 模块头（判据是**调用式**
   `grep -rn "require_roster_admin(" src/kb/services/roster/*.py` → seed 零命中、另三份共 4 处；
   **裸名判据会抓到 seed 模块头那句散文从而得 1**，同 C' 复核给 `dispatch_acl_change` 改口那一族）：
   `api/identity.py` 把查无此人 / 跨租户 / 已软删
   挡在任何文档读之前（403，与 `services/retrieval/principals.py` 的 `_unknown_user` 刻意逐字同句），
   所以库里没人在册时的下场是**进不来**，不是「进来但算出空集合」；步 C' 之后这句要加一维：
   库里有名册的前提是有人把第一行写进去，而那条通路自己要求一个已在册的高权限者，
   所以「进不来」在步 C' 交付态是真实部署的默认形状。**2026-12-17 步 D' 之后这句要加一个前缀
   「没跑过 `make bootstrap` 的」**：锁还在那里（引导不自动发生、不藏在启动期、也不给环境变量后门），
   但钥匙第一次存在，且它开的是**一把锁而不是一串**——同一发引导还顺带写下了 `tenant`
   那唯一一行（否则连登录都无处对租户）。已交付的是替身级 + 待量的真库那一格
   （「引导完能不能真登进来」属 `tests/test_bootstrap_mysql.py`，默认 skip，**未跑之前不许引用为已验**。
   **那句等待到同日结束**：六发在 `kb_p7r4` 上跑绿，其中「引导完真登进来」那一发的形状是
   CLI 落下的那枚 `super_admin` 走 `services/auth/login.py` 真登录拿票 → 过 `require_role_admin`
   → `create_user` 建出一枚 `kb_admin` 并回读；**对照格同批在**——绕开引导、直接写进库的那枚 `kb_admin`
   被同一支闸拒（`reason=insufficient_role`），所以钉住的是「有了 super」而不是「有了一行 user」。
   读数与判据在台账 B4 那一格）
   ACL 侧四条现量与判据的 canonical 在 `rules/acl.md`。
3. 链路：导入 → parsing（结构化 IR）→ chunking → indexing；查询 → retrieval（dense+BM25→RRF→rerank）
   → generation（引用 + 拒答）。分块只看 IR，不碰原始文件。
4. `chunking` / `parsing` / `evaluation` 是纯函数层：签名里不得出现 `Session` 与 ORM 模型
   （`evaluation` 有 AST 门禁，另两处靠 review）；`services/**` 允许。
5. 数据库通路只有一条且是同步的（`core/db_sync.py`）。翻案要「装 aiosqlite」**且**「服务层签名改
   异步」两处一起动。Session 绝不挂 `app.state`；提交点由**三张 AST 配额表按数量钉**（原为两张，
   2026-12-17 步 D' 添了入口层那第三张）：HTTP 侧
   恰好两处（普通请求的 `get_session`；问答流式端点 `api/chat.py` 的答案线程——带 yield 的依赖在
   响应体开始消费**之前**就退出，流里那份 Session 只能自持自提，理由与三条口径在
   `.claude/rules/http-entry.md`），worker 侧全部在 `workers/` 里（`tests/test_workers_claim.py`），
   入口侧按文件点名（`tests/test_process_worker.py::_ENTRY_TX_QUOTA`，现量
   `{worker.py: (0, 0), bootstrap.py: (1, 0)}`；判据两条
   `grep -c "session.commit()" src/kb/processes/bootstrap.py` → 1 与同形 rollback → 0）。
   **那唯一一处入口层提交是显式裁决而不是配额表漏网**：一次性 CLI 没有请求、走不到 `get_session`，
   而引导写下的四行必须是一个原子单位（半途而废的比拒绝启动更难查）。
   其余层只 flush；改任一张表就是重新裁决事务边界。

**上游与失败**

6. 失败控制只有一个入口：`llm/{classify,policy,call,breaker,wiring}.py`（向量在
   `llm/embeddings.py`，工具决策环在 `llm/toolcall.py`）。调用点不得自拼 try/except + sleep，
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
    `mysql.ENUM` 把成员外的值**静默折成空串**（2026-12-14 步 W 真库读数；上游
    `sqlalchemy/dialects/mysql/enumerated.py:96-104` 明写放过空串）——它不等于任何一档，于是走进
    「谁都不匹配」那条分支且零报错。要么逐列取数、要么 `cast(..., String())`、要么别读
    （deferred 后 setattr 会搬炸点）；窄读之后**必须自己判**（把 `Enum(...)` 的 `ValueError`
    翻成 409），否则 MySQL 侧只是把 500 换成了沉默。
12. 批量写与结算**不信 rowcount**，回读再判定。**理由不是「MySQL 报改变数、SQLite 报匹配数」**——
    那句在本仓通路上不成立：SQLAlchemy 的 MySQL dialect 在连接期把 `CLIENT.FOUND_ROWS` 硬 OR 进
    `client_flag`（`connect_args` 摘不掉），所以经它报的是**匹配数**，与 SQLite 同侧。真正的坑是
    **同一台库、两根客户端管子两个数**：裸 `pymysql` 与 `mysql` 命令行报改变数，代码里的数是匹配数，
    「写回同一个值」那一格上两边会互相指对方错（2026-12-16 步 C' 现量，读数在
    `tests/test_roster_mysql.py`）。**那句旧归因此前散在 23 个文件里（交付前复核重跑同一条判据是 **25 个**——`tests/` 那半从 7 涨到 9，
因为复核自己又在两份里写了否证句；判据不变而集合随改写增长，所以这个数必须带命令），步 C' 逐处改口**，
    射程与三代扫法在 `docs/progress/p7-round2.md` 步 C' 第 7 节；改口途中另发现两条谓词
    （撤一张已撤的票、软删已软删的文档）匹配的是 0 行，**落在两种口径同数的那一批上**，
    本来就一直证不了方言差。
    分页读满 `DEFAULT_QUERY_PAGE_LIMIT` 即抛——静默截断会被编排当成「索引里没有的行」而删掉活数据。
13. 索引侧读要显式 `Strong`：撤销可见性窗口在真服务端约 0.2s，**Lite 上复现不出来**，所以
    「本机全绿」不等于撤销语义正确。
14. 幂等键一律 `(tenant_id, dedupe_key)` 作用域，谓词里必须带 tenant；键只能由整数 id / 枚举 value
    拼（`utf8mb4_0900_ai_ci` 折叠大小写与重音）。
15. 要读「库里现在是什么」就必须 `FOR UPDATE` + `populate_existing`：identity map 命中时不覆盖
    内存值，**锁挡得住「别人同时改」，挡不住「别人已经改完」**。
16. 主体串只走 `acl/principals.py:principal_ref`，`acl_version` 与 `principals` 必须同批写入索引。
17. 正文渲染只允许走 `parsing.node_lines`；改切分/渲染/合并前先跑金标准指纹，它炸一次要**人审
    方向**后重抄字面值，不要顺手改成实际值。
18. token 是估算不是计费口径，只当弱信号；真正的硬保障是两个字节红线（MySQL 列宽 65535 / 索引
    舒适区 12288），**它们不是一回事，不能互相顶替**。
19. 身份绝不来自模型也不来自客户端自报：注册期与运行期两道闸，判据是结构（`agent/gate.py` 一处）；
    `ActorContext` 由装配点显式传入。HTTP 的身份头只在 `identity_source` 开启时接受，且只有
    `api/identity.py` 一个接缝。**2026-12-16 步 B' 让这半句第一次不只是口径**：`session` 档不读任何
    自报坐标，`(tenant_id, user_id)` 只来自我们签出去又读回来的那一行（客户端能影响的是一枚
    256 位随机值的像），而 `trusted_headers` 档按定义仍是自报——它留着是因为它是**永久的网关契约**，
    不是「等真登录来了就删的临时件」。**注册期那道闸仍未兑现，但理由到步 C' 换过一格**：
    早期那句「B' 不建号，`user` 表零生产写者」已被 C' 部分推翻（建号端点确实写这张表了），
    可它要求一个已在册的 roster admin，于是「第一个 admin 从哪来」仍然没有答案——
    唯一兑现方是步 D' 的 CLI。**2026-12-17 步 D' 交的就是那枚 CLI**
    （`processes/bootstrap.py` + `services/roster/seed.py`），于是这一格从「未兑现」换成
    「**兑现了，但只到替身级**」：注册期那道闸的判据今天真的跑在一条通路上
    （口令长度只住 `core/credentials.password_length_issue`、用户名形状只住
    `services/roster/users.checked_username`，CLI 复用而不重写），
    可「引导完能真登进来」那一发属 `tests/test_bootstrap_mysql.py`，**未跑之前不许引用为已验**，
    而那条通路今天只在开发机上量过一次。**运行期这一族的连带**：登录一落地，`session` / `cookie` / `token` /
    `password` / `credential` / `emp` 这些名字就有了真实攻击面（「模型填一张会话 id 冒充别人」
    与「填一个 `user_id`」是同件事的两种写法），所以 `gate.py` 的词根表补了这六枚——
    **这是行为改动而不是名单扩充**，误伤已现量并钉成断言（`temp_id` / `page_token` / `token_type`
    一类现在被拒，见 `rules/agent.md` 与 `tests/test_agent_gate.py`），收窄要连用例一起改。

**对外面**

20. 所有响应走统一信封（`core/errors.py:error_envelope()`，构造点全仓唯一）；每个对外端点都要写进
    `docs/api.md` 且与代码同步（`tests/test_api_docs.py` 按运行时路由树 + AST 错误码对拍）。
21. `ValueError` 不是 API 面：越过 pydantic 逃出来的 `ValueError` 是我方 bug，生产侧 500 + 日志。
22. `.env` 不入库，`.env.example` 只由 `make env-example` 生成，禁手工维护（模板对我禁写）。
23. 跨字段矛盾在 Settings 构造期拒，别让它活到 worker 里才失败——worker 的失败没有「这是运维配错」
    的形状。
24. 验证结论要分层写：`make test` 全绿只到替身级；skip 是静默的，看 passed 数而不是看退出码。
    **基线数那一通要独占工作树**——改动落在测量中途，coverage 会把整张行表错位并伪造出一笔回归
    （2026-12-15 步 AF 实测两通报 70% 与 98%，代码一字未动）。见 `kb-verification`。
    **两个数只能现量、不进结论**（2026-12-16 步 B' 各拿到一发读数，步 C' 把 warnings 那半收窄两次）：
    **warnings 数要带三件事**——命令、是否带 `--cov`、以及**跑的范围**（单文件还是全库）。
    同一份代码不带 `--cov` 与带 `--cov=src/kb` 量出 65 与 97，差额是 coverage 改变对象回收时机
    多出的 `ResourceWarning`（两文件对照实验 23 与 47 而 `passed` 逐字相同）；同命令换范围再换一个数
    （单文件三发相加 151、四发合跑 171、全库 192，且**同一棵树连跑四通是 192 / 192 / 203 / 203**）——
    跨命令比它就是比一套没定义的口径，任何「warnings 从 N 涨到 M」在本仓都不构成回归证据；
    **秒数永远不是常数**——同一棵交付树三通 `make test-cov` 计数与覆盖率逐字相同而
    117.03 / 191.54 / 138.39 秒，差 74 秒，把「秒数变了」读成回归是本轮最便宜的一种错。
    **模块级 skip 不进 collected**，所以 `collected − passed` 推不出 skip 枚数（B' 现量：
    collected 5582、passed+failed 5582、skip 22）。
25. **行号引用不进活文档**：`.claude/rules/**`、`CLAUDE.md`、`README.md`、`docs/api.md`、当前轮台账、
    `src/` 的 docstring 里，指针只允许**路径 / 小节名 / 测试函数名**三种（2026-12-15 步 AD 立规矩、
    步 AF 立分界）。已收口的历史台账（`docs/progress/p6-round1~4*.md`）与 `docs/archive/` 的冻结快照
    例外——那是带日期锚点的证据本体，改它等于用今天的行号重写昨天的读数。**复扫判据必须同时跑
    三种形状**：`.py:NN`、`.md:NN`、裸 `:NNN`（第三种还会把端口 `:9001` 误抓进来）。只跑 `.py:NN`
    那一族的那条 grep，当场被证明漏掉了同一份文件里的另两种形状。
    **另有第四族不在射程内**：指向第三方包源码的坐标（`sqlalchemy/dialects/mysql/enumerated.py:96-104`
    一类）。它引的是 `.venv` 里**已钉版本**的上游实现，是「我们读到的事实」而不是「要回去改的地方」，
    换成小节名反而丢掉可核对性——它随依赖升级会漂，所以按族登记、不做全仓清零。
    **现量（2026-12-16 步 B' 首量、同日步 C' 交付前复跑，判据
    `grep -rhoE '\.(py|md):[0-9]+' .claude/rules/*.md | wc -l` 与同一条对 `CLAUDE.md` 跑）：
    `rules/**` 11 处 + `CLAUDE.md` 4 处，两格 C' 复跑逐字未变**，本条自己那句举例不计。
    **C' 在 `rules/acl.md` 与 `rules/http-entry.md` 各添了两节（前者「名册写端不派发」与
    「两个方向：读端有闸、写端无闸」，后者「名册写端一族」与「名册写端那三处复核修正」）而数没涨**，
    机制与步 A'-3f 那条相同：新写的指针一律是路径 / 小节名 / 测试函数名三种形状，
    判据命令本身（`grep -c '@router\.' …`）里的 `@router\.` 不是坐标，
    而指向模块常量的那两处写的是**符号名**（`services/roster/memberships.py:MEMBERSHIP_MAX`）——
    冒号后跟标识符不是数字，因此同一条 grep 结构上抓不到它，这是「三种形状之外还有第四种合法写法」的一发。
    **这一格此前长期写着「9 处 + 2 处」——那是一个不带判据命令的数，所以它漂了两格没人发现**：
    回看上一格提交（`0ed855c`）现量同样是 11 + 4，说明它早在步 AF 之后就过期了，
    而 B' 整步（`git diff -U0 <上格>..` 的新增行）**没有添过一处**第四族坐标。
    **追加（2026-12-17 步 F' 收口复跑，同两条判据）：读数仍是 11 + 4，而本格第一次给出分解。**
    那 11 枚里 9 枚是第四族（`.venv` 包坐标）、2 枚是第五族「关于行号的行号」
    （都在 `rules/http-entry.md` 那条「引用别处的句子要嘛逐字抄、要嘛写句面」的 bullet 里，
    作为被引证的坏例子在册），**活指针 0 枚**；`CLAUDE.md` 那 4 枚全是第四族。
    登记这一发分解的理由是：一个只带判据命令、不带分解的合计，读起来仍像「11 枚待清的债」，
    而它今天是 0 枚待清 —— **计数债的第二种犯法不是缺命令，是有命令没分解**。
    同批复跑裸冒号那一族（判据 `grep -rnoE '[^0-9A-Za-z.]:[0-9]{2,}' <路径>` 分别对
    `.claude/rules/*.md`、`CLAUDE.md`、`docs/api.md` 跑）→ **5 / 2 / 7 处，逐条读完零枚行号**：
    rules 与 `CLAUDE.md` 的那些全是端口，`docs/api.md` 的那些全是示例 JSON 里的整数。
    **F' 在本族添了六节口径（`evaluation.md` 三条、`acl.md` 一条、`environment.md` 两条）而三个数一个都没涨**，
    机制与 C' 那格相同：新写的指针一律三种形状，而判据命令里那些字符类（右花括号、变量名、
    行首锚）不是坐标。
    **写计数债必须同时写判据命令**：同一天、同一个仓，「排除 vendor」与「不排除 vendor」两种管道
    量出 69/96 与 72/102 两组数（步 AF 收尾自查否证的是**它自己初稿写下的那个数**）——
    不带命令的计数读起来像事实，但下一位只能重新发明一套过滤法并得到第三个数。
    **两条新形状（步 B' 当场量到）**：其一，**复扫用的散文自己不许举一个被排除的形状**——
    为说明「裸冒号命中全是端口」而写出 `host:port`、为说明「vendor 坐标不在射程内」而复举那个坐标，
    都会让那条 grep 抓到它自己要排除的东西（台账 B' 那一格为此自造过两条假命中，
    改完必须复量：五处 → 六行七次 → 终版 4 行 4 次）。
    其二，**数一份清单用带 `exit` 的旗标式，不用 awk 区间式**：区间式在起点句于文件里出现两次时
    **静默重启**并把不相关的尾部算进来（`rules/http-entry.md` 那份「加一枚端点的连带」清单就是这样，
    两种写法今日同为 7 属巧合，判据 `grep -c '必改今天走的是七件' .claude/rules/http-entry.md` → **2**）。

## 现状

**P7 第二轮已于 2026-12-15 开册，并于 2026-12-17 整轮收口：步 A'-1 / A'-1b / A'-2 / A'-3a / A'-3b / A'-3c / A'-3d / A'-3e / A'-3f / A'-3g / B' / C' / D' / E' 十四格交付完，另加一步文档闭环 F'**（替身级 + 真库 + 真依赖读数。**那句「C' 已交付」在本文件里挂了整整一天没人回改**——D' 与 E' 各改完了自己的正文与基线数却没动这一行的轮次声明，四处同改口径（步 Y 立）本轮兑现的是「第四处也过期了两格」这一发反面读数。当前基线：**5926 passed / 0 failed / 25 skipped / 98%（15392 句缺 351）/ 99 warnings**，判据与逐条对账在 `docs/progress/p7-round2.md`「步 E' 的读数」第 3 节。
下面那格「按交付前复核那一通」的 5837 / 1 / 23 与 5838 / 0 / 23 按追加式保留作 12-16 与 12-17 早间的读数。
**步 C' 的交付基线属交付前复核那一通：`make test-cov` 5837 passed / 1 failed / 23 skipped / 98%**
（15140 句缺 331），`--collect-only` 是 5838（**今天最新的一通是 12-17 第七通 5838 / 0 / 23，
见下面那格——那两个数不是两次回归测量，是同一发模板对拍从红转绿**）；同棵树在它之前连跑四通
（127.92 / 152.52 / 138.13 / 151.81s，后两通跑在文档面改动中间，
第四通还在四处 `src/` docstring 改口与 `make lint` / `make type` 之后）**计数与覆盖率逐字相同**
（那一组是 5833 / 1 / 23 / 98%，15128 句缺 331），只有 warnings 不复现（见下面那条口径）。
**第五通与那四通的差额有可归因的 `src/` 改动**（步 C' 复核落的三处写侧行为修正 + 4 发新用例 ⇒
passed +4、语句 +12 而缺行一字未动），**别拿它去对四通读成回归**；
warnings 按三件事引用：`make test-cov` / 带 `--cov` / 全库 ⇒ **272 枚**，
同判据那句 `ResourceWarning: unclosed database` **208 枚**（四通那组是 257 / 257 / 268 / 268
与 192 / 192 / 203 / 203）——它继续随通次漂、不随改动漂。
**第五通跑在主工作树而非另开的独占树**，满足的是规矩 24 那条的机制（测量窗口内零编辑）而不是形式，
登记为口径偏离；下一轮若要把「独占」当硬门，判据应写成「窗口内 `git status --short` 不变」。
**交付树上又跑了一通（第六通，`make lint` 的行长整改之后）**：计数、覆盖率、warnings、collected
与第五通**逐字相同**，只有秒数 172.21 → 169.23——这是「docstring 换行不动基线」那条机制
第一发**直接**证据（此前只有「改了四处 docstring 而数没换」那种间接读数），
也顺手否证本格自己刚写下的行数：同一轮里 `wc -l` 因换行 +4，见台账第 7 节。
**2026-12-17 第七通：用户跑完 `make env-example` 后同树复跑 → 5838 passed / 0 failed / 23 skipped /
98%（15140 句缺 331）/ 272 warnings / 145.86s**，`--collect-only` 仍 5838——**passed +1 与 failed −1
是同一发模板对拍从红转绿**（判据 `git diff HEAD --stat -- src/ tests/` 为空），于是本段上面那句
「当前基线 5837 / 1 / 23」按追加式留作 12-16 的读数而不是改掉，而「等用户跑 `make env-example`」
那句等待到此结束。**（2026-12-17 步 D' 之后这句过期，见下一格；引用今天基线请用 5907 / 0 / 24。）**
**2026-12-17 第八通（步 D' 交付态）：`make test-cov` → 5907 passed / 0 failed / 24 skipped /
98%（15392 句缺 351）/ 321 warnings / 172.21s**，`--collect-only` 同 5907（判据
`uv run pytest --collect-only -q --no-cov | tail -1`）。
账全部对得上且**每一条都有独立量具**：passed **+69** 等于 collected 的 +69（台账「步 D' 的读数」第 3 节那张表：
30 + 25 在新文件、+7 / +7 加在存量两份上）；skip **+1** 是 `tests/test_bootstrap_mysql.py` 的模块级 skip
（又撞那条「模块级 skip 不进 collected」：collected − passed 推不出它，
5907 − 5907 = 0 而 skip 有 24 枚）；语句 **+252** 而缺行 **+20**，覆盖率仍 98%——
**「零新代码的文档步之后基线不变」那一族读数到这里反向成立**：D' 两份新 `src/` 文件 783 行、
三份新测试 1957 行（判据 `wc -l src/kb/processes/bootstrap.py src/kb/services/roster/seed.py tests/test_process_bootstrap.py tests/test_roster_seed.py tests/test_bootstrap_mysql.py`），
基线的百分比却没动，所以**别用 98% 这个字面值当「改动没写好」的判据**，
它按整数百分点取整，2.19% → 2.28% 的劣化读起来是「没变」。
**独占性按新判据量**（第六通那条把「独占」写成「窗口内 `git status --short` 不变」）：
本通前后各取一次快照再 `diff`，**输出为空**（28 行逐字相同）；
warnings 按三件事引用（`make test-cov` / 带 `--cov` / 全库）⇒ **321 枚**，
C' 那一组是 257 / 257 / 268 / 268——它继续随通次漂、这一格涨了 53 枚而 passed 与覆盖率不受影响。
**秒数 172.21 与第六通那个数逐字相同而两棵树不同**（第五、六通当时是同一棵树换行前后），
这是「秒数不是常数、也不是身份」的一发正面对照：**同一个秒数可以出现在两棵差异巨大的树上**，
正如不同的秒数可以出现在同一棵树上。
上一格 B' 那通是 5581 / 1 / 22（14647 句缺 326）：passed **+256**（按第五通基线；四通那组那格写的是 +252，
差额 4 是复核落的三处写侧行为修正补的用例。它等于本步替身级新用例枚数——
判据两条且**故意不同形**：
`uv run pytest tests/test_api_roster.py tests/test_roster_departments.py tests/test_roster_memberships.py tests/test_roster_users.py --collect-only -q --no-cov` → **256**，
同四份文件 `grep -c '^def test_'` 相加 → **187**，差额 69 全来自参数化
（glob 版 `tests/test_api_roster.py tests/test_roster_*.py` 现量**同为 256**，
尽管它多圈进 `test_roster_mysql.py`——那份的模块级 skip 让整文件**不进 collected**，
是规矩 24「模块级 skip 不进 collected」的一次正面读数，别拿 glob 与点名文件互为顶替），
所以「存量文件一条没多」是被减出来的。
**这两条判据于 2026-12-17 步 F' 复跑各换一个数**：collect 版 **270**、`grep -c '^def test_'` 版 **201**
（判据两条逐字同上，四份文件一字未动），差额 **+14 / +14** 全部可归因给步 D'——
D' 那格自己登记的「+7 / +7 加在存量两份上」就是这 14（`test_roster_users` 73→80、
`test_roster_departments` 36→43，判据 `git show b802ddb:<file> | grep -c '^def test_'` 对同一条在 HEAD）。
**保留 256 / 187 作 C' 交付态读数而不是改成 270 / 201**：那两枚数在那一格里的作用是「等于本步新用例枚数」，
换掉就抹掉那笔账；但本文件是活文档，读者会当今天的事实读，所以在此挂指针而不是留在原句里过期。
**这一发是「带判据命令的读数也会静默变旧」的第二发**（第一发是台账「步 C' 的读数」那条
`grep -rln roster_support tests/`「恰好四份」）——**判据可复现 ≠ 有人复跑**，
F' 的在册计数回扫因此是收口固定动作而不是可选。skip **+1**（`tests/test_roster_mysql.py` 的模块级 skip）、
句数 +493 而缺行 +5（四通时是 +481）。再上面那批 **5471 / 0 / 21** 是 A'-2 落代码之后、A'-3a ~ A'-3g 那五格纯文档面
一路**复现**的常驻读数，**到 B' 断掉**——B' 重新动了 `src/` 与 `tests/`，所以数必然变
（**别把它读成回归**）。三套数之间的账分别写在台账「步 B' 的读数」与「步 C' 的读数」第 3 节，
别拿 A' 的数当今天的基线引用。
A' 那几通里中途曾量 **5470 / 1 failed**，唯一那发红是
`test_env_example.py::test_the_committed_template_matches_the_generator`——等的是**用户跑
`make env-example`**（`.env.example` 只由它生成、对我禁写），**不是待修的代码**，模板重生成后转绿。
与上一格 A'-1b 那通（5472 passed / 20 skipped）的差额按 `+6 −2 −1 −4` 逐条对上——
`tests/test_migrations.py` 27→33（新闸与量具自测）、
`tests/test_db_identity.py` 12→10 与 `tests/test_db_ops.py` 20→19（撤掉的用例其对象已不存在）、
`tests/test_env_example.py` 摘掉四枚 `wecom_*` 凭据位；skip 的 +1 是新真库文件的模块级跳过。
**三格三个数、成因各不相同**：A'-1 是 5470 / 20（摘掉步 A 新增的三发），A'-1b 是 5472 / 20（摘 1 加 3），
本通是 5471 / 21。A'-1 那个 5470 与下面 P6 第五轮步 AE 的两个数逐字相同**不是回归**——
别读成「回到 AE 基线」，两次独立测量撞同一个数是巧合，
对账写在台账 A'-1 第 5 节与 A'-2 第 8 节；台账 `docs/progress/p7-round2.md`）。
**那四格文档面（A'-3a ~ A'-3d）未重跑全量 `make test`**：它们零 `src/` 零 `tests/`，且没有任何文档闸读
`rules/**` 的内容（判据写在台账 A'-3a 第 4 节），所以 5471 那个数仍是 A'-2 收尾那一通的读数，
**别挂到那四格名下**。**A'-3e 复跑了**（独占工作树：`make test-cov` 5471 passed / 0 failed /
21 skipped / 98%，14293 句缺 321；不带 `--cov` 的 `-rs` 跑了**两通**（文档中途 92.50s、交付前 89.01s），
两通计数与 warnings 逐字相同、skip 明细 20 行）——
本步同样零 `src/` 零 `tests/`，所以这个 5471 与 A'-2 那个数相同是**复现**而不是巧合，
跟上面那句「两次独立测量撞同一个数是巧合」是两回事；而**秒数是每次现量的**：同一棵树上的两通 `-rs`
就差 3.49s，所以别把任何秒数当常数引用，也别把「秒数变了」读成回归。
**A'-3f 复跑两通都是 5471 / 21**（独占工作树，93.66s 与 96.53s——中间那次是给 `gate.py` 注释补三行）——
本步动了 15 个 `src/` 文件但**只动 docstring 与注释**、零 `tests/`，所以它是第三次复现同一个数；
这个数因此成了本轮的常驻基线，而 A'-3e 的 92.50s / 89.01s 与本步的两通四个秒数互不相同，
再次说明秒数只能现量、别把「秒数变了」读成回归。
**A'-3g 那一通是 5471 / 0 failed / 21 skipped / 63 warnings / 87.17s**（独占工作树，零 `src/` 零 `tests/`）——
本轮第四次复现同一个数；但**这一格没有重跑 `make test-cov`**，覆盖率那两项仍属 A'-3f 那一通，
别把它读成今天新量的。
**步 B'（2026-12-16）重新动了 `src/` 与 `tests/`，那个常驻基线因此在这里断掉**——A'-3a ~ A'-3g 那几格
「复现同一个 5471」的性质到 B' 结束，B' 之后的数与它不同不是回归。
B' 那一通同棵树上连跑三通，**计数与覆盖率逐字相同而秒数 117.03 / 191.54 / 138.39**（差 74 秒）——
这是「秒数只能现量、别把秒数变了读成回归」目前最尖的一发；而 warnings 那两族数**不可跨命令比**
（不带 `--cov` 65 枚 / 带 `--cov` 97 枚，差额是 coverage 改变对象回收时机多出的 `ResourceWarning`，
两文件对照实验现量 23 与 47 而 `passed` 逐字相同）。
**步 C' 把这条口径做实了，而且做得比预想的更狠**：同命令复跑，不带 `--cov` 仍是 **65**
（与 B' 逐字相同），带 `--cov` 却是 **257**（B' 97）——差额 **192 枚全是同一句
`ResourceWarning: unclosed database in <sqlite3.Connection>`**，逐文件现量 79 / 38 / 34 / 0，
机制是 `tests/roster_support.py:make_factory` 造出文件库引擎而从不 `dispose`。
**单文件三发相加 151、四发合跑 171、全库 192 这三个互不相等的数**
一度被读成「它随 GC 时机走、不随测试逻辑走」的读数；**交付前又跑到四通，形状更尖**：
同一棵树、同一命令，warnings **257 / 257 / 268 / 268**、同句 `ResourceWarning`
**192 / 192 / 203 / 203**，而四通的 passed / failed / skipped / 覆盖率**逐字相同**——
**它不只「不相加」，它在同一棵树上分对复现、整体不复现**（全库那一通按文件分是 84 / 39 / 35，
别拿 84 去对单文件那通量出的 79 读成回归：同一次改动、两种范围、两个数）。
第四通之前动了四处 `src/` docstring 而数没换，所以那四个数是**随通次漂、不随改动漂**；
`--cov` 的语句集合按 AST 起始行记，docstring 内部加减行不改它，这也是「改了 `src/` 而基线不变」的机制。
所以从今往后引用 warnings 要带**三件事**：命令、是否 `--cov`、以及跑的范围（单文件还是全库），
它是量级而不是台账数，任何「从 N 涨到 M」的句子在本仓都不构成回归证据（在册待修，
判据与逐格读数在台账 C' 第 3 节）。
B' 落的是**凭据来源**而不是权限语义：一枚 `0007_auth_session`（模型与迁移同批）、
`core/credentials.py`（`hashlib.scrypt` 自描述串形）、`services/auth/{sessions,login,audit}.py`、
`api/auth.py` 两枚端点、`identity_source` 第三档 `session`，**接缝与下游一律没改**。
三条会在无人改动时静默失效的口径已进 `rules/http-entry.md` 的「自建登录与服务端会话」那一节：
库里只存摘要（⇒ 因此不能按人列现役会话，本轮也不交付「按人全撤」）、
`Cookie` 只允许一份判据（`session_cookie_of`，不走 `request.cookies`）、
六支拒登逐字同句且**每支恰好跑一次 scrypt**（判据是数 `verify_password` 的调用次数，断状态码挡不住少算一次）。
**两处计划被现量否证，都登记在台账 B' 那一格**：
计划 §4 说 `test_core_error_permanence.py` 「必红」——**不红**，那道闸只闭合**永久族**名单，
四枚非永久的 401 从筛子外面走过去，所以那四枚的验收全靠本步主动新写的 `_AUTH_FAMILY_NAMES` 一族；
计划说批量撤销落在登录拒绝路径上——**机制上不可能**（`get_session` 异常路径回滚，
`tests/test_core_db_sync.py::test_a_failing_request_rolls_the_flushed_write_back` 钉着），
裁决改成「撤销写在停权那一刻」（步 C' / D'），代价点名：停权者的现役票留到自然过期，兜它的是读侧 403。
一笔真库读数（scratch 库 `kb_p7r3`，MySQL 8.4.13.1，八发全绿 + 逐条变异复验）：
`utf8mb4_0900_ai_ci` 折叠大小写**是真的**（`alice` 之后建 `ALICE` ⇒ 1062），
所以登录两侧那句 `func.lower()` 是必需的而不是整洁——而 SQLite 上把它删掉替身级**照样全绿**；
同一族第二条：尾部空格参与比较（NO PAD）⇒ 那句 `strip()` 也承重。
**代价是索引**：`uq_user_tenant_username` 的第二段用不上，退化成按 `tenant_id` 前缀扫该租户的用户，
已知且接受（低 QPS 端点，同一发里那 0.074s 的 scrypt 贵几个量级）。
容器在册：主栈 `kb-mysql` 现有三枚业务库 `kb`（`0001_initial`，落后六枚）/ `kb_p7r2`（`0006_im_layer_removed`）/
`kb_p7r3`（`0007_auth_session` = head）——判据
`docker exec kb-mysql sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -N -e "SHOW DATABASES;"'`
与各库 `select version_num from <db>.alembic_version`。三枚都未删（删库要用户明说）。
**2026-12-17 步 D' 复跑同一条判据，第四枚 `kb_p7r4`（`0007_auth_session` = head）进册**——
它是 `tests/test_bootstrap_mysql.py` 六发的 scratch 库（夹具跑 `alembic upgrade head`，本文件
**不建库也不删库**）。那一族的 sub-head 反例格**不吃新库**：它读 `KB_BOOTSTRAP_SUBHEAD_DB`，
未配置或与主库同名即 skip，配置了也只在**已存在**的那台上跑（本轮传的是停在 0006 的 `kb_p7r2`）——
判据是它自己那句 `pytest.skip`，以及「CLI 不跑 alembic」因此只能靠这一发而非夹具证明；
**同样未删**，代价与 `kb_p7r2` / `kb_p7r3` 相同：下一轮要复现那批并发与引导读数，得先升库或改名。
**上面那句「三枚」按追加式保留作 12-16 的读数**，今天引用请用四枚。
这一轮不是「换个同步源」而是**权威源被腾空**：用户同日裁定「企业微信、钉钉、飞书都不要了」
「全走自建组织」「P8 的验收走自建 web 界面，不要机器人了」「也要考虑自建登录」——三家 IM 的登录、
通讯录同步、变更回调、机器人入口**整族作废**，不是延后、不是换一家。P7 第一轮（原「企微通讯录同步先行」）
因此**整轮作废并归档**为 `docs/archive/p7-round1.md.2026-12-15.md`：归档而不是删除，因为它那三条读数讲的是
`tests/test_migrations.py` 与 `rules/migrations.md`，**与通讯录无关**，是带日期的证据本体（规矩 25 的例外条款）。
**步 A'-1 只做撤销**：`JobKind.CONTACT_SYNC` 摘掉（末尾值，摘它不动其余成员序数，与下面「两枚 ROBOT
答案相反」那一族是两回事）、`0006_job_contact_sync_kind` **删档**而非补一枚撤销迁移（三条独立证明取交集：
主栈 `alembic_version` 停在 `0001`；`ingest_job.kind` 的 ENUM 定义里连 `contact_sync` 的字符都不存在且该表零行；
`8696ff2` 只在本地未推送——外加一条测试侧事实：建库走 `create_all`，**从不跑 alembic**）、
四处按 `set(JobKind)` 大小说话的既有闸回到原值；同时保住 `0005` 那笔与 IM 无关的 docstring 修正，
并当场**否证计划自己写下的两句**：那句「`0005` docstring 保持原样」被 `git show` 的 diff 推翻（它两次引用一枚
要删的 revision ⇒ 活悬空指针，处置是**读数保留、指针改道**，且不复述枚数），那句基线数**要现量**、
不能拿第五轮步 AE 的数顶。`0006` 这个号在本轮**换过一次内容**（新的 `0006` 是全清 IM 残留），
旧那枚从未落库所以复用干净，但按号段推断历史会读成「0006 加过一个 kind」，所以登记在册。
**双流比对那处盲区已由步 A'-1b 修掉**（2026-12-15，零 `src/` 改动）：第一轮读数 A-1 证明过
「把枚举值同时插进模型与迁移的 ENUM 中间」时 `test_migration_ddl_is_equivalent_to_model_ddl` 是**绿的**
——被归一化掉的正是取值顺序，而 MySQL 的 ENUM 落库存序号。修法在比对本身而非一族一条守卫：
`tests/migrations_enum_support.py` 按声明序读全族（起点是冻结的 `SCHEMA_0001_ENUMS` 二十一列，
后续 revision 新声明的列自动进射程），`tests/test_migrations.py` 新增三条闸——0001 锚的双向对拍、
沿链判**互为前缀**（末尾追加与末尾摘值放过，挪中间红）、以及判据本身认位置不认成员集合的量具自测。
同批摘掉 `ingest_job.status` 那条单族守卫（既被新链覆盖，又用「只能变长」把 A'-2 要做的合法末尾摘值
一起拦掉），四处指向它的注释改道。**判据已跑**：一次变异同时改两半（`SessionChannel` 中间插值 +
`DocumentSource` 摘末尾），红只落在新闸（`('qa_session', 'channel') 的第 1 号取值从 'robot' 变成 'bot'`），
等价比对那侧当场复现盲区、摘末尾那半未被点名——新闸不过紧。口径的 canonical 在
`rules/migrations.md`「ENUM 的取值序不在等价比对的射程内」那节；仍**不在射程**的是
`server_default` 的字面序、以及「库里已有被摘那一档的行 ⇒ 降级撞 1265」那离线看不见的一半。
**步 A'-2 清的是那次裁定留下的 schema 残留**（2026-12-15，一枚 `0006_im_layer_removed`，
**模型与迁移同批**——双流对拍让「删代码不删 schema」结构上不存在）：`external_identity` 整表、
八列（`tenant.wecom_corp_id` / `user.{wecom_userid,synced_at,source}` /
`department.{external_dept_id,is_partial}` / `qa_session.external_key` / `knowledge_base.is_default`）、
三枚 `(tenant_id, X)` 复合唯一、`Platform` 与 `IdentitySource` 两枚枚举类、`Settings` 六项 `wecom_*` 一并撤掉；
`DocumentSource.ROBOT` 摘末尾值，而 `SessionChannel.ROBOT` **留在原地不许摘**——同族两列答案相反，
判据是声明序里的位置而不是「还有没有人用」。**真库六发已跑绿并四发变异复验**
（`tests/test_migrations_mysql.py`，scratch 库 `kb_p7r2`，默认 skip）：主读数是否证 MySQL 那条沉默语义——
`DROP COLUMN` 把列从索引里摘掉而**不删索引**，漏写 `drop_constraint` 的下场是库里留下 `UNIQUE(tenant_id)`、
DDL 期一声不响、只在写第二行时撞 1062。同批**修掉第二处盲区**：折叠器旧版两侧共用一个裁剪集，
于是「迁移 DROP 某列而模型仍声明那一列」是**绿的**（0001→0005 从不 DROP 列，所以它空转到 0006 才现形），
修好红 / 旧版绿两半各拿到变异读数。**两件当场判掉**：计划预判「whoami 泄露闸会红」是**预判错**——
那道闸按响应字段名 keyed，撤列动不到它；**一处既有的量具污染定位到机制而未修**（模型侧那次 mock
`create_all` 就地改**共享**的 `ForeignKeyConstraint._create_rule` 且永不还原 ⇒ 此后任何一次 `create_all`
都不再渲染 `fk_document_current_version`，`make test` 靠**文件名字序**把它掩盖掉；
HEAD 上同样红，所以不是本轮回归；在册待修，canonical 在 `rules/migrations.md`）。
head 之后的库形状现量 **21 张表 / 245 列 / 31 个外键 / 索引出行 135 而 distinct 106**，
它**当场证否** `rules/migrations.md` 里五条在册算术（含那句「最宽的是 `external_identity.uq_external_identity_scope`
四列」——那张表已整张 DROP，最宽降到三枚并列的三列索引）。
**步 A'-3a 已把那批算术改口重算完**（`rules/migrations.md` 新增「0006 之后的库形状」一栏，
历史读数保留、旁边挂过期指针）：仅模型表 **20 张 / 244 列**，声明键 **94 = 20 主键 + 58 `Index` +
16 `UniqueConstraint`**，库里 distinct **105 = 94 + 11**——那 11 是 InnoDB 为外键自动建的单列索引，
**点名清单与步 L 逐字相同**（删掉那张表没动到它，因为它的外键本来就有现成索引兜着）；
两口径差额 35 → **29**，外键 31 = 11 自动 + 20 被兜住，注释列 26 → **23**（两侧同数）。
那批数**不随提交重跑**，本轮为它破了两次例（A'-2 的真库六发 + A'-3a 的重算），且 `make test` 全绿
**不包含**这两次——`rules/*.md` 里没有任何文档闸读它（判据写在台账 A'-3a 第 4 节）。
**步 A'-3b 改的是 `rules/acl.md` 那一层的口径**（2026-12-15，同样零 `src/` 零 `tests/`，316 → 418 行），
它不是换个名词，而是四条现量 + 四处否证：现量是**六条 ORM 构造点判据全 0**（`User(` 一类滤掉类声明 /
注释 / `Mapped[...]` / 外键行后在 `src/` 命中 0，`insert(` 兜查也 0——所以**组织与标签两半都没有生产者**）、
**九档触发点只有四档有生产发射方**（零发射那五档含 `DOCUMENT_OWNER_DEPT_CHANGED`，它属会重写
`document_acl` 并同步索引那一族，而 `document.owner_dept_id` 的唯一写者是受理期快照
`intake._resolve_owner_dept`——「改一篇文档归哪个部门」今天**既无端点也无通路**）、
**`CacheScope` 四档全仓零消费者**（于是那句「正确处置是查询期展开自然收窄 + 缓存失效」只有前半成立，
那四档 plan 的实效只剩 `job_kind=None` + `rewrite/sync=False`；日后真加主体缓存那一格**必须同批接上
`cache_scope`**）、**`phone_digest` / `email_digest` 连设计上的读者也没有**（没有任何查询按这两列过滤）；
否证的是「四张表零写者」（第四张已 DROP，见规矩 2）、`dept_admin` 那句「需要『文档归哪个部门』这条**新数据**」
（数据已在，缺的是可信度：真实部署走不到这一步，且 `guards.require_grant_admin` 的签名没有 `document_id`）、
以及 `core/crypto.py` 那句「pepper 只从环境变量读取」（`digest_pii` 的 pepper 是**显式入参**，
`src/` 里只命中一次且命中在 `RuntimeError` 的文本里，`Settings` 也没这一项）。
**离职那笔债因此从「以后的事」换成本轮必须判**：它原先挂在「等 P7 通讯录那轮」，而 P7 现在就是自建轮——
裁决未下前钉住两句禁令，别写「离职即失权」、别在 `add_grant` 里补第二份判据。
**那两句禁令到 2026-12-16 一人一半地退了**：「离职即失权」由步 B' 兑现（登录期把同一判定前移：
停权档一律同句 401 且同批撤销现役会话），并由步 C' 补上写的那一半（`update_user` 把状态落到停权档时
调 `revoke_all_active_for_user`）；「别在 `add_grant` 里补第二份判据」**仍是禁令**，判据只住在
`services/acl`。而**「离职是否级联撤 `acl_grant`」这笔债 C' 明确没裁**——users 侧那枚 AST 闸把
`add_grant` / `revoke_grant` 列进禁用集，等于把级联这条路在名册侧结构封死，裁决仍在册。
**同批复跑上面那六条构造点判据，读数变成 1 / 1 / 2 / 0 / 0 / 0，而两个「仍然为 0」答案相反**：
组织那一半的三个非零命中在 `services/roster/`（`User(` 一处、`Department(` 一处、`DepartmentClosure(` 两处）；
`DepartmentMembership(` 仍是 0，**但那张表今天有写者**——写它的是 Core 侧
`insert(DepartmentMembership).values(...)` 加一条 `delete(...)`，构造点判据按形状看不见它。
那是本仓第二条「量具按形状漏内容」（第一条是 A'-1b 的 ENUM 取值序），所以六行必须与兜查**一起读**。
兜查那条本身也是计数债：A'-3b 当时写「`insert(` 兜查也 0」**没带过滤器**，而不带过滤的那条按字面
从来不是 0（`workers/queue.py` 自 2026-12-09 就有一个局部助手 `_insert(`，光名字就撞子串）——
它的判定「那六张表当时没有 Core 侧写语句」在当天为真、到 C' 不再为真。
标签那一半（`Label(` / `LabelAssignment(`）两个 0 是真 0；**canonical 连同可复现的完整命令**在
`rules/acl.md`「ACL 判定只有一处」开头那条 2026-12-16 复跑读数里。
**步 A'-3c 改的是 `rules/http-entry.md` 的身份接缝口径**（2026-12-15，同样零 `src/` 零 `tests/`，900 → 927 行）：
`identity_source` 的第三档写成**「已定案、未落地」**而不是顺手落代码——落代码是步 B'，而 B' 撞的那堵墙
（HTTP 侧提交点被 AST 钉在恰好两处，登录要写会话行所以只能走既有 `get_session` + 服务层只 flush）
是**重新裁决规矩 5**而不是写代码的事。钉住三条会静默的口径：默认值不动（加档≠放开，红在请求上不在配置上）、
**登录期与运行期判据故意不对称**（运行期绝不重复查询层裁决、登录期必须判口令）、`trusted_headers` 是
**永久的网关部署契约**而不是「等真登录来了就删的临时件」。**现量：加第三档今天不红任何闸**——
18 个测试文件全是传值、无一按 `Literal` 成员集合说话，四条 `model_validator` 没有一条读它，
所以 B' 的验收只能靠自己新写的用例（与 A'-2 那道「预判会红而实际不红」的 whoami 闸同族）。
**同批否证本层一句**：`principal_ref` 吃的是「库里存下的 `external_id`」——那张表已被 `0006` 整表 DROP，
它吃的是**数值 id**；处置是换措辞不换论证，而同句还住在 `api/identity.py` 的 docstring 里，
于是把 A'-3f 的射程从 16 处 / 11 文件抬到 **17 处 / 12 文件**——**按旧名字扫残留，扫不到那些只提旧对象的句子**。
规矩 25 复扫因此认下**第五种形状**（「关于行号的行号」：坏行号的档案，留着对但每次复扫长出固定假阳性，
按族登记不清零），并**否证本层一条量具**：`awk length` 在本机按**字节**计，所以 A'-3b 那句
「166 / 177 / 168 字符」那个词是错的（判据成立、单位名坏）。旧名改口按**追加式**做：
`dispatch_acl_change` 那条串是派发点 1→2→4 处的 dated narrative，覆掉末句就抹掉了沿革。
**步 A'-3d 改的是对外契约那一面**（2026-12-15，零 `src/` 零 `tests/`，`docs/api.md` 1258 → 1267 行）：
八处命中里那四处把现役 `services/agent` 通路叫「机器人」的是**既有误标**（与本次裁定无关），
所以处理是改名而不是删句，且逐处先判「哪半为真」——`tool_queries_unresolved`「本端点今天产不出」这句仍为真
（发射点在 `agent/nodes.py`，而 `api/chat.py` 只 import 一个常量、不跑那张图），坏的只是归属那一半。
两处「说未来」的登录句里，原文那句「届时**替换** `IDENTITY_SOURCE=trusted_headers`」本身是错的：
新档是**加一档**、`trusted_headers` 留作永久网关契约。**两族判据都跑**：IM 词族有命中，
而**按对象名**（`external_key` / `platform` / `userid` 一类）扫这份文件零命中——因为响应字段表对拍按
运行时字段名钉着；`src/` 那层没有这种对拍，那正是 A'-3f 存在的原因。**同一族债在不同文件面分布不均，
覆盖来自「谁钉着它」而不是「谁写得仔细」**。`tests/test_api_docs.py` 14 passed 是预期不是验收。
另登记一条不排期的读数：`api/` 目录今天零 agent 路由 ⇒「图是活的、HTTP 面碰不到它」同时成立（裁定前就在）。
**步 A'-3e 改的是 README 那一面**（2026-12-15，零 `src/` 零 `tests/`，759 → 791 行、numstat +69 / −37）：
先兑现 A'-1 第 6 节登记的那笔**断行债**——阶段表 P6 那一格从 16 个物理行压回 1 行（4205 字符），
整表续行 **15 → 0**；同一族在 `docs/progress.md` 首表更重（**21 → 0**，158 → 137 行）。
判据是数物理行而不是「看渲染」：从表头扫到空行，统计不以 `|` 开头的行数（GFM 里续行会**终止整张表**，
后面的行渲染成正文，所以这族坏法不会报错、只会静默掉格式）。
**两族扫描在这里都是上升的**：IM 词族 7 → 9、按对象名族 1 → 4——新写的每条都自带日期锚与
`0006_im_layer_removed`，是沿革不是残留，**所以「命中数变少」不是这一格的验收项**。
真正抓到的是**与 IM 无关的七类现役假话**：迁移「有三个」（实为六枚）、模型「21 张表」三处
（现量 20，`__tablename__` 去重计数）、门禁基线数（14326 → 14293 句而**缺行数一字未动**，
别读成覆盖率变好）、skip 枚数（20 → 21 而 `-rs` 明细只有 20 行：server 那七发占 6 行）、
「最近一次真库复核 2026-12-11」（实为本轮步 A'-3a，旧读数按当时的库形状留着）、「四张永远为空的表」
（第四张已随 `0006` DROP；另一半「导入时打的标签」本步复跑六条 ORM 构造点判据**仍全 0**）、
以及那句「补它属 P7」的远期指认（第一轮已作废，兑现方换成**本轮** B' + C' + D'）。
起栈一节补的是三条会静默的口径：当时只有 `disabled` / `trusted_headers` 两档、`session` **已定案未落地**、
且**默认值不动**——B' 落地那天不显式配置的部署仍然一律 401，即「红在请求上而不是红在配置上」。
**（2026-12-16 步 B' 兑现第三档；后半句当场成立：默认值确实没动，`test_the_identity_seam_is_closed_by_default`
与 `test_an_unconfigured_deploy_is_closed_by_default` 两发守着，把默认翻成 `session` 的变异当场红。
这句按追加式改口，覆掉就抹掉「A'-3e 当时它确实是未落地」这个读数。）**
另修掉**六处坏指针**：四处 `rules/*.md` 少 `.claude/` 前缀（不可解析）、两处「见 CLAUDE.md 的…」
指向已拆走的旧家（「环境约束」现居 `.claude/rules/environment.md`，
「迁移与模型的一致性怎么证」现居 `.claude/rules/migrations.md`）。
**顺手登记一条量具限制**：按标题文本对拍小节名会**假阴**——`rules/ingest.md` 的
「受理侧的去重窗口」是加粗 bullet 而非标题，而全仓六份文档都往那儿指。
`.env.example` 那一对拍本步现量**不再红**（`tests/test_env_example.py` 47 → 43 发，差额是 A'-2 摘掉的
四枚 `wecom_*` 参数化），但**不主张是本轮修好的**：`.env*` 对代理禁读禁写，没有读数说明模板是谁重生成的。
**步 A'-3f 改的是 `src/` 的 docstring 与注释那一面**（2026-12-15，15 文件 `+80 / −33`，零行为改动零 `tests/`）：
在册射程是 A'-3b 登记、A'-3c 抬到「现役口气 17 处 / 12 文件」，**实改 23 处 / 15 文件**——
多出来的不是数错了，是人把每句读完以后量具看不见的那几处。
**这一格真正的产出是把「这条拆分没有干净正则」从断言变成三把量具各自的失效读数**：
在 HEAD 快照上，行级 grep 报「现役 28」、块级（`ast` docstring + `tokenize` 极大注释段）报「现役 9」、
三族带 9 行回溯那把报「现役 15」——**没有一把是对的**，第一把高估、第二把低估、第三把两头都错，
且含一处**方向性漏判**：`workers/handlers.py` 那条 bullet 上方四行的「2026-12-13 步 K」日期锚
把一句现役假话拉进了保留桶。块级那把少算的原因是沿革锚常写在同一 docstring 的另一段里，
于是整块被判沿革——**这三条正则与两族扫描的判据已逐字抄进台账 A'-3f 第 3 节**，
因为 `/tmp` 里的脚本不随提交活下来，而规矩 25 要求计数自带判据。
**处置有四种而不是计划里预登记的两种**：改名 + 日期注（断言的那条通路已死）、只改名不注
（论证与来源无关，且新主体尚未交付——加注等于宣布一件没发生的事）、既有误标只改名（`api/search.py`
把现役 agentic 通路叫「机器人」，与本次裁定无关）、保留原句（讲的是沿革本身）。
**词族看不见非 IM 的假话**：同一处 bullet 还带着「`dispatch_acl_change` 有两个生产调用点」
（步 Q 起实为**四处三文件**，本步顺手改口）与「`acl_grant` 连写端都没有」（步 Q 已落三枚授权端点）——
零 IM 词汇，三族全瞎。另量到 `回调` 裸词族 HEAD 命中 12 处里 9 处是噪声，
其中「交回调用方」（`evaluation/sweep.py`）是「回 / 调用方」的子串撞车，**本仓第一条中文子串级假阳性**。
两件事当场判掉：`core/crypto.py` 那句「pepper 只从环境变量读取」**否证**（`digest_pii` 吃的是显式位置参数、
`PII_HASH_PEPPER` 不在 `Settings` 里、那环境变量名在 `src/` 唯一命中是 `RuntimeError` 文本本身，
且**整个模块在 `src/` 里零 import**——「从哪取 pepper」因此写成尚未定案、属步 C' 一并判。
**那半句「属步 C' 一并判」被 2026-12-16 步 C' 自己否证**：C' 不判它，理由是名册不收 PII 列
（`phone_digest` / `phone_last4` / `email_digest` / `avatar_url` 四列在 `services/roster/` 里
零读零写），而 pepper 的来源只有「真要写那四列的人」才有资格定；
同批复跑上面那条 import 判据**仍为空**（`digest_pii` 的命中全在 `core/crypto.py` 自己那份文件里，
含它 docstring 的那句自述）。所以「尚未定案」这个判定不变，**变的是兑现方**：
它不再挂在任何已排期的格次上），
`api/identity.py` docstring 那句「库里存下的 `external_id`」兑现成**数值 id**
（`external_identity` 已被 `0006` 整表 DROP）。
**`agent/gate.py` 的现量在册不修**（加词根是行为改动，本步是文档面）：闸按结构挡得住 17 个命中名，
同一次量到未命中九档：`session_id` / `session` / `cookie` / `token` / `access_token` / `password`
这六格**指名属步 B'**（登录一落地这批名字就有真实攻击面，「模型填一个会话 id 冒充别人」与「填一个
`user_id`」是同件事的两种写法，今天只有后者有形状），别在这里偷偷扩容；`principal_view` /
`display_name` 是名册读端的形状；而 `emp_id` / `empId` **今天就能过闸**，
机制是表里有 `empl` 没 `emp` 而匹配走 stem+suffix 的 `endswith`（`empl_id` / `employee_id` / `staff_id`
反而命中），模拟加一枚 `emp` 的现实误伤只有 `temp_id` 一个——**这句初稿写的是「会卷入 `attempt` /
`ramp`」，被模拟当场否证**，所以结论是「三字母不算宽，B' 不必绕路」。
**同批登记一笔不排期的在册债**：`docs/progress.md`「历史轮索引」那张表另有 **56 行续行**
（P6 三轮 / 四轮 / 五轮三格硬换行写进去的，那张表渲染到 P6 三轮就断掉，其后全成正文；HEAD 上同数，
不是本轮弄坏的，A'-3e 压掉的是**首表**不是这张）——留给收口那一格的文档闭环。
**步 A'-3g 改的是 README 的职责那一面**（2026-12-16，零 `src/` 零 `tests/` 零 `docs/api.md`，
796 → 573 行 / 101,864 → 41,525 字节 / 最长一行 7,683 → **265** 字节 / >300 字节行 0 / 阶段表 12 行 0 续行）：
它不是「再压一遍字数」，而是把那 **55%** 字节的逐格台账交还给台账本体——**先否证计划自己那句「70%」**，
按节题切正文现量是 55%（含混合性质的「目标数据链路」也只 62%），又是一个**不带判据命令的数**。
落位判据是一份脚本，**口径逐字抄进台账 A'-3g 第 1 节**（`/tmp` 不随提交活下来）：主人语料
403 文件 / 5,777,833 字符，README 两节反引号片段 **234 候选 → 7 零命中 → 人判后 0 条需要落位**，
于是「删 README 会不会丢证据」从担心变成判据：**删的是复述，不是证据**；收尾复跑 19 / 3，
那三条分别是 **glob、否定主张、同族变体**（`*_lite.py` / `--cov-fail-under` / `@pytest.mark.integration`）——
**子串找主人的量具结构上看不见这三类**，所以零命中要逐条读、不能当待办数。
新引入三张 Mermaid（本仓此前**零** mermaid，没有渲染器可验，只人眼语法审 + 修掉紧贴式点线标签与
`loop` 撞关键字两处形状）与八发冒烟（逐条对 `docs/api.md` 字段表，且明写**不是照抄就能通**——
库里缺 `tenant` / `user` / `knowledge_base` 三行，正是 B' / C' / D'）。
**另抓到三处与 IM 无关的现役假话**：`tests/test_process_worker.py` 那句「36 条用例」实为 **48**
（`grep -c '^def test_'`；新 README 干脆不写这个数，因为没闸读它）、`docs/api.md` **14 处**
`localhost:8010` 而全仓 `8010` 零主人（`make run` 绑 8000）且 `tests/test_api_docs.py` 里
`grep -c curl` = **0** ⇒ 示例端口**结构性不在那道闸的射程内**，会一路假下去直到有人照抄
（在册、本步射程外不改）。**那一格端口债已于 2026-12-16 步 C' 顺带兑现**：
`grep -c 'localhost:8010' docs/api.md` 现量 **0**（判据另一条：
`git show HEAD:docs/api.md | grep -c 'localhost:8010'` → **16**，比当年登记那个 14 多两枚，
**差额没逐格查是谁加的**），`localhost:8000` 则有 **23** 枚，与 `make run` 绑的那个端口一致；
**而「示例端口不在闸的射程内」这半句一字未变**，只是假的那个数换成了对的数，
照抄仍不会被任何用例抓到。以及本文件那句「五个 skill」实为**六枚目录**（缺的正是 `kb-documentation`，
**在册不改**，与规矩 25 那批计数债同族）。**（那句登记到 2026-12-17 步 F' 兑现：**「五枚」改成了枚数本身**
——今天两条判据 `ls .claude/skills | wc -l` 与 `git ls-tree --name-only HEAD .claude/skills/ | wc -l`
**同为 7**，`kb-er-diagram` 从工作树未提交进了 HEAD；上面索引那节已改列七枚，此处保留作 12-16 的读数。）**
另补一句 README 原来没有的诚实话：
**「覆盖率下限 80% / 关键路径 90%」这条口径没有闸**——`make test-cov` 不带 `--cov-fail-under`，
`pyproject.toml` 里也没有，它是人审口径而不是一个开关。**README 一个闸都没有**
（**那句的判据于 2026-12-17 步 F' 复跑后不再成立，但结论成立**：
`grep -rn README tests/` 现量 **1 处命中**，而那一处是 `tests/test_config.py` 的 docstring
**指向** README 的一句散文，不是断言；「读 README 正文」仍是 0——判据
`grep -rn 'read_text' tests/ --include='*.py' | grep -c README` → **0**。
所以「没有闸」这一半没变，变的是「零命中」那个词形：**结论对而判据坏**，
与台账 A'-3e / A'-3g / B' 三格同一族——B' 已把它自己那一格改成「1 处命中」，
本文件与 A'-3e / A'-3g 两格当时未回扫，F' 在此对齐），所以这一格的全部结论只到人工对账这一层。
**步 B'（自建登录）已于 2026-12-16 交付**：`hashlib.scrypt` 零新依赖（本机单次 0.074s，
**生产机未量，且它同时是 DoS 放大系数**——本轮**没有落限流**，见下面「仍在后面」）、
服务端会话而**不用 JWT**（JWT 撤不回，而这个产品刚在「撤销立刻可见」上花过本钱；兑现证明是
「登出后同一张票立刻召不回」，由用例钉）、`identity_source` 加第三档 `session` 而**接缝不动**。
库里只存令牌摘要、`Cookie` 只允许一份判据、六支拒登逐字同句且每支恰好跑一次 scrypt——
口径的 canonical 在 `rules/http-entry.md` 的「自建登录与服务端会话」那一节，
真库八发在 `tests/test_auth_mysql.py`。
**步 C'（自建名册）已于 2026-12-16 交付**：`services/roster/{departments,users,memberships}.py`
加 `api/roster.py` 七枚端点，**零迁移、零新配置、零新依赖**（head 仍是 `0007_auth_session`）。
上面压在 C' 的那两件事**答案是一兑现一没兑现**：「写停权那一刻撤销现役会话」落地在
`PUT /v1/users/{user_id}` → `update_user`，状态落到停权档时同批调 `revoke_all_active_for_user`
（**既没有叫「停用端点」的也没有叫 `disable_user` 的东西**，判据 `grep -rn "disable_user" src/` 现量 0）；
而**级联撤 `acl_grant` 这一格 C' 明确没裁**——users 侧那枚 AST 闸把 `add_grant` / `revoke_grant`
列进禁用集，等于把「级联」这条路在名册侧结构封死，裁决仍在册。
canonical 在 `rules/acl.md`「名册写端不派发」与 `rules/http-entry.md`「名册写端一族」两节，
真库九发在 `tests/test_roster_mysql.py`。
**C' 交付前复核改了三处代码行为，不是文档面**（逐条带变异复验）：①归属替换原先在「回读说边没落库」时
只记 warning 然后回 200 `replaced`——那是规矩 12 的反面（回读都读了却不判），现改成 409
`membership_edges_not_applied`，`reason` 与 `closure_self_row_missing` 不合并（规矩 10）；
②`_apply_edges` 原先把**任何** `IntegrityError` 都当成「撞了唯一键、幂等跳过」并 `pass`——
而两种方言都把外键 / 非空违规折进同一个异常类，症状是「边一条没写而端点回 200」，
现按 `_edge_row_present` 回读判别，认不出预期约束就原样上抛换 500；
③归属读的 `_rows` 原先不过滤 `Department.tenant_id`，一条外租户脏边会进 `before` 集合，
于是回执声称「删掉了」一条本租户 DELETE 从未碰过的边（**收据造假而不是少删一行**）。
另把 `MEMBERSHIP_MAX` 从 `api/roster.py` 搬进服务层（D' 的 CLI 不走 pydantic），
并给 `revoke_all_active_for_user` 的两份手抄谓词收成一份。
**复核同时否证本层五句**（结论对而判据或措辞坏，逐条落在 canonical 处）：
名册侧「三枚 reason 码」实为四枚；`dispatch_acl_change` 那条「零命中」判据用的是裸名扫，
它在 `services/roster/` 里命中两处 docstring——判据换成调用式才对上结论；
`docs/api.md` 通篇那句「403 的身份层四种下场逐字同句」从始就是错的，`principals.py`
一直是**两句**（`_unknown_user` 三档 + `_STOP_GRANTING_MESSAGE` 两档），连带那张 whoami 失败表
漏报了「已离职或停用」一整档；`acl.md` 那句「三档停用（含软删）」与
`credentials.py` 那句「调用方两处（含尚不存在的 bootstrap）」各为期货与误并。
**两句到 2026-12-17 步 D' 各有下文**：期货那一半兑现了（第二处调用住在 `services/roster/seed.py`
而不是 CLI 里，判据是「同一条 grep 加 `--exclude=credentials.py` 现量 2」）；
而**那次复核自己留下的那句「现量两枚命中 = 一枚 def + 一枚调用」在同棵树上从来是 3**——
它写的判据逐字出现在同一份 docstring 里，于是抓到它自己要排除的东西
（本仓「判据自污染」第四发，前三发是 A'-1b 的 ENUM 取值序、C' 的 Core 侧 `insert()`、
C' 复核给 `dispatch_acl_change` 换调用式那一族）。改口后的四条分解写在 `credentials.py` 函数头。
**两格新债登记在册、不在 C' 修**：`kb_admin` 可以把唯一 `super_admin` 停用（角色闸只看操作者
不看目标档位，形状是「改完之后谁也升不回来」，恢复要手工写库）；部门树深度没有上界
（`create_department` 的 `level` 跟着父节点走，调用方可一路嵌套而只付常数成本）——两格都属 D'。
**2026-12-17 步 D' 把这两格与引导一起落了**：深度上界 `DEPARTMENT_MAX_DEPTH = 32`
（判据 `grep -rn DEPARTMENT_MAX_DEPTH src/kb/` 现量定义在 `services/roster/departments.py`
而 **`api/roster.py` 不 import 它**——深度是推出来的、请求里没有这一格，与 `MEMBERSHIP_MAX`
在 HTTP 面 `Body(max_length=…)` 那一支**不同形**，差别写在 `departments.py` 口径五）；
最后一个现役超管不可停权落在 `services/roster/users.py` 口径八 + 新 reason
`last_super_admin_refused`（判据 `grep -rn '"reason": "' src/kb/services/roster/*.py --exclude=seed.py`
→ 5，步 C' 交付态是 4）。**上面那句「恢复要手工写库」到 D' 之后仍为真**——
D' 给的是「不让它发生」而不是「事后一键修回来」，没有降档/复权 CLI 也没有改口令通路（属独立一格）。
**步 D'（冷启动引导 CLI）已于 2026-12-17 交付替身级**：`processes/bootstrap.py` +
`services/roster/seed.py`，零迁移、零新配置、零新依赖（head 仍是 `0007_auth_session`），
`make bootstrap` 一枚；它是规矩 19「注册期那道闸」的**唯一**兑现方。
**（那句「真库那一格未交付」写于跑真库之前，同日已否证）**：`tests/test_bootstrap_mysql.py`
**六发在 scratch 库 `kb_p7r4` 上跑绿**（判据 `RUN_INTEGRATION=1 … MYSQL_DATABASE=kb_p7r4
KB_BOOTSTRAP_SUBHEAD_DB=kb_p7r2`），逐发变异复验，读数 B1~B6 在台账「步 D' 的读数」第 5 节；
它默认仍 skip，所以**看 passed 数不看退出码**（规矩 24）。仍未交付的是收口两档串链。
**代价要先看清，且 B' + C' 削掉的是通路那一半**：`user` 表今天有写者（`services/roster/users.py`），
`department` / `department_closure` 同批，`department_membership` 走 Core 侧 `insert()`
（构造点判据看不见它——见上面 A'-3b 那格的复跑读数；`external_identity` 已被 `0006` 整表 DROP，
所以那句「四张表零写者」的旧措辞更早作废）；但**名册写端自己要求一个已在册的 roster admin**，
而第一个 admin 在步 C' 交付态没有任何来源——没有引导账号、没有环境变量后门、没有一次性 CLI。
所以冷启动是**死锁**而不是「还缺半格」：空库上每一次登录仍落在同句 401，症状与「开关没开」不同形
（401 的句子分得开），差的最后一格是步 D'，而「名册已交付」对外**不等于**「能自助建号」。
**步 D' 兑现的是那第三样（一次性 CLI），前两样仍然没有**：没有引导账号躺在库里、
没有环境变量后门（判据 `grep -rn "bootstrap" src/kb/core/config.py` 现量 0），
所以「能自助建号」这件事的形状是**先由人跑一次 `make bootstrap`**，此后 HTTP 面才转起来。
「死锁」这个词到这里的准确射程是「**空库且没跑引导**」——而不是「通路缺半」，
也不是「已解决」：引导不自动发生，跑它的人要能直连 MySQL，而那正是这一格存在的理由。
替身级已量，**真库那一格未跑**（`tests/test_bootstrap_mysql.py` 默认 skip）。
**（这句同上一条，写于跑真库之前；同日六发在 `kb_p7r4` 跑绿并逐发变异复验，默认 skip 没变——
「跑过」与「进 `make test`」是两件事，别拿后者否证前者。）**

阶段 P1→P5 已交付，**P6（后台与 REST API）第五轮已于 2026-12-15 整轮收口（步 Z~AE 六格 + 一步文档闭环 AF）**，
第四轮此前已于 2026-12-14 收口（步 T~Y 五格真跑 + 一步文档闭环）——**下面这段按轮次倒序写到步 Y，
第五轮的口径在它上面**（主轴 = 文档读端一族 + 去重竞态；**步 Z / AA / AB / AC / AD / AE 已交付**——Z 是一笔零行为改动的
文档面预备，**从此散文里不写端点总数**，口径与两条复扫处方在 `rules/http-entry.md` 末节；
AA 落 `GET /v1/documents/{document_id}`（详情十四键，替身级 30 发 + 真 MySQL 8.4 上 6 格），
AB 落 `GET /v1/documents`（**全仓第一枚带查询参数的端点、第一个带 `meta` 的成功体**，替身级 29 发 +
真库 5 格）；**AC 落 `DELETE /v1/documents/{document_id}`**，它是 `document.deleted_at` 的
**全仓唯一写者**（此前该列零写者、四处读——「软删」只存在于读侧），替身级 104 发 + 真库 6 格，
基线 5463 passed / 18 skipped。一次删除做两件事：落墓碑 + 把本篇仍 pending 的作业按 kind 白名单
定点判死（第四枚结算通道 `settle.discard_pending`，落 `rejected`，`ACL_RECOMPUTE` 靠
`document_id` 而不是 `version_id` 才被扫到）；正在跑的四跳由 handler 入口的墓碑判定接住
（新码 `job_document_deleted`，永久名单第十一员，**必须与可重试的 `JobStateError` 分码**——
两枚都是 409）。那一族的口径 canonical 在 `rules/http-entry.md` 末节「文档读端一族与软删」
（六条分页口径、那条刻意不对称、软删的两处反差），对外字段表在 `docs/api.md` 三枚小节，
服务层完整推理在 `services/documents/{reads,removal}.py` 两份 docstring——**三处各管一层，别互相抄**。**AC 另当场改掉两句假话**：
`removal.py` 那句「worker 领取后是 ingest_job → document」被源码否证（`activation.py` 全文零
`IngestJob`，`runner.run_once` 领取后先提交释放锁），真反序者是 hop 排下游的那条 INSERT 经外键取父锁；
以及**本轮只写判据、不量交错**——真库那两格只证两端各自真的持锁，**别读成「死锁已排除」**。
**AD 落端到端串链**（2026-12-15，零 `src/` 改动，基线 5466 passed / 19 skipped）：
`tests/test_documents_flow.py`（Lite，判据的建档处）+ `tests/test_documents_flow_server.py`
（真依赖四样齐：上传 → 六个 kind → 激活 → 引用 → 软删，**一发走完不拆多条**）。两档的冻结时点
**故意不同形**——真栈把墓碑改挂在 runner 委托 handler 之前，绕开步 V 那族外键父锁的等待窗口，
于是 `jobs_rejected` 是 1 还是 2 是**档位属性不是回归**；照抄另一档的序或计数，就是把量具的差别
读成产品的差别。同批剥掉 `rules/http-entry.md` 里**两处未兑现的出处引用**（它引 `docs/api.md`
的那两句在该文件历史里查无实据），并新立一条：**引用别处的句子要嘛逐字抄、要嘛写句面，不写行号**。
**AE 把受理侧的去重窗口关掉了**（2026-12-15，本轮唯一动 `src/` 写路径的一格，基线 5470 passed / 20 skipped）：
`_has_duplicate` 从一条 join 普通读换成**两条单表锁定读**，调用点上提成 `accept_upload` 的**第一句读**
（短路仍在闸门串末尾——判与读分开，四判据一字未动），替身级新增 4 发（该文件现 80）+ 真库八格（新建
`tests/test_ingest_dedupe_mysql.py`）+ HTTP 面三格复跑。三件事只有读数能说：**空结果集的锁定读确实挡得住
对面的 INSERT**（1205），所以「给 `kb` 行加锚点锁」那笔退路**不启用**；**同摘要真并发从「两篇两条键零报错」
变成一篇、后到的那发拿 1213 或 1205**；而排除是 **gap 级不是摘要级**——判重走单列索引
（EXPLAIN `key_len=259`，`tenant_id`/`kb_id` 不参与定位），C8 量到「同 gap 的无关摘要也被挡 2 秒」，
生产 `innodb_lock_wait_timeout=50` 下那就是长等待后 500。**失败那一发是裸 `OperationalError`**，
越过 pydantic  ⇒ 500 `internal_error`、与「服务端真坏了」同形；本轮裁决**不加新码、只登记暴露面**，
canonical 在 `rules/ingest.md`「受理侧的去重窗口」那节。第四轮那句「并发上传同摘要 → 两篇两条键」
**到这一步不再成立**，两代数字并列写在 `docs/progress/p6-round5.md` 与 `rules/http-entry.md`。
仍未量的三件：生产 50s 上限下的真实形状、慢对象存储 PUT 撑开的锁窗口长度、以及**死锁整族**
（只写判据不量交错，同第四轮裁决——**别读成「死锁已排除」**）。
**AF 是整轮文档闭环，零行为改动**（2026-12-15，基线 5470 passed / 20 skipped、`src/kb` 覆盖率 98%）：
除上面那三处 canonical 落位，另清了行号引用一族，而这族实际有**三种形状**：`.py:NN`（步 AE 那条 grep
唯一能抓的）、`.md:NN`（那条 grep 完全抓不到）、裸 `:NNN`（两种都抓不到）。老→新现量：
`rules/**` + `CLAUDE.md` 的**仓内坐标** 32→0（同一条 grep 的 43 处老命中里有 11 处是第三方包坐标，
它们不在射程内——AF 只把其中 7 处裸名换成带包名的全路径以消歧义，于是 vendor 命中从 4 涨到 12；
按过滤器口径写的「40→0」是把裸名 vendor 数进了仓内债，那句已作废）、
本轮台账 25→0 再剥 21 枚 `.md:NN` 与 14 枚裸号、本轮 `src/` footprint
4→0、README 5 处裸号清完。**新立一条分界**：活文档（rules / CLAUDE / README / api.md / 当前轮台账 /
`src/` docstring）不写行号，指针只允许路径、小节名、测试函数名；**已收口的历史台账保留原行号**——
那是带日期锚点的证据本体，改它等于用今天的行号重写昨天的读数。复扫当场**验伪 21 枚 md 指针，
2 枚真坏**（3 枚可疑，第三枚是 archive 的合法命中、假阳性）：`rules/workers.md` 那一枚指着空行，
而它写下的那一刻目标句就不在那个行号上（偏 31 行，不是漂移）——
所以「行号当场核过」这句话本身不成立，核的是句子在不在。另有 `reads.py` 那枚**活悬空指针**
（它引的 rules 小节当时还没写，是本轮闭环才落的）——它是第三种形状：**期货式引用**，
判据不在 grep 上，在「闭环节有没有回去兑现」。同一条处方还留两个方向的噪声：裸号判据会把
`:9001`（RustFS 控制台端口）当行号抓。**在册未清**：判据写成可复现的一行
（`grep -rnE '\.(py|md):[0-9]+' <路径> --include='*.py'`），跑出来 `src/kb` **72 处 / 35 个文件**
（其中 12 处是 vendor 坐标，含 `_base_client.py:1223` 一类裸名）、`tests/` **102 处 / 47 个文件**。
AF 前一版把这里写成「69 / 96，涉及 82 个文件」——那是换一种过滤法得到的另一个数，
**「一个债数」如果不带判据命令就没有可复现性**，这正是本步要立的第三条口径。
还立一条量具口径：**取基线数的那一通必须独占工作树**——本轮实测两通 `make test-cov` 差 12 行
（`removal.py` 70% vs 98%），代码一字未动，差别只在第一通跑的过程中改了被测文件的 docstring。
teardown 现量：`kbstep*` 前缀零残留，与第四轮那张表逐字复现（主栈三件 + `kbrj` 三件 +
`rustfs-meta` 无 project 标签）；**三枚 scratch 库 `kb` / `kb_p6r4` / `kb_p6r5` 仍住在主栈
`kb-mysql` 容器里未删**（拆栈授权只含核残留与临时产物 `rm -P`，删库要用户明说）。
两枚 scratch 库现量在 head（`0005`），主栈 `kb` 停在 `0001` ⇒ 落后 4 枚——下一轮要复现那批并发读数，
得先升库或改名。
**那两句到 2026-12-17 步 F' 只剩一半成立**：`kb_p6r4` 与 `kb_p6r5` **已被删掉**（删库是用户动作，
不在任何一步的副作用里，本仓任何一格都不主张是自己删的），主栈今天现量**四枚业务库**
`kb`（`0001_initial`）/ `kb_p7r2`（`0006_im_layer_removed`）/ `kb_p7r3` 与 `kb_p7r4`
（均 `0007_auth_session` = head）——判据两条：
`docker exec kb-mysql sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -N -e "SHOW DATABASES;"'`
与逐库 `select version_num from <db>.alembic_version`。连带后果点名：**P6 第四轮与第五轮那批并发
交错读数今天不可复现**（要复现得新建库，而新建库同样要用户明说），引用它们只能按继承读数对待；
`rules/migrations.md` 在步 E' 已经按这条现量改过口；本文件下面「一件等用户裁」那格同批改口，
两处一起动——只改一处会留下自我矛盾（分解是**两处旧断言 + 两处下文 + 本句自己**：判据
`grep -c 'kb_p6r5' CLAUDE.md` 现量 **5** 而真实格数是 4，差额正是写下这条判据的那一行——
**「计数句把自己数进去」在本文件的又一发**，同族读数见 A'-3b 那条 `insert(` 兜查与规矩 25 的「复扫散文
不许举被排除的形状」）。旧断言按追加式保留。
`docs/progress/p6-round5.md` 的 teardown 段仍写「三枚未删」，那是已收口台账的带日期读数，不改。
射程与踩坑在 `docs/progress.md` 那行索引与 `docs/progress/p6-round5.md`。导入链路的受理层、上传三道闸与第一个
业务写端点 `POST /v1/documents` 已落，第一个进程入口（`kb.processes.worker`）、身份接缝与 `/readyz`
已真跑过；**查询侧的 `POST /v1/search`（步 O）与 `POST /v1/chat/stream`（步 P）也已落并各自在
一次性隔离栈上真跑过**——问答那一发是五帧 SSE，也是 `qa_session` / `qa_message` 的第一个写者，
`MODEL_CALL` / `ANSWER` / `CITATION_DROP` 三个事件名第一次有生产发射方；结算侧的永久失败通道（`JobStatus.REJECTED` + `settle.abandon`，判据挂在
`AppError.is_permanent` 而不是 `http_status`）也已落。**步 L（2026-12-13）把这条链从替身级换成
真依赖读数**：`tests/test_mainline_stack_server.py`（受四样前置门控，默认 skip）在真 MySQL 8.4 +
真 RustFS + 真 Milvus v2.6.8 standalone + 真百炼 embedding 上跑通「上传真字节 → 能被引用」，
`rejected` 第一次落真库并被证明不再被领走；`rejected` 之前那句「还没在真库落过一次」已作废。
替身级那批用例**不因它改口径**：它证真库列上写住了，那些证的是语句形状。导入链路的三个
handler 也已落，`workers/` 现按「一跳一份」切：`build_parse_handler`（步 G）读原件 → 解析 → 写 IR →
一条 UPDATE 写 version 的七列，**一个状态字节都不写**（`VersionStatus` 没有 `PARSED` 档，「解析完了」的
唯一证据是 `ir_object_key` 非空）；`build_chunk_handler`（步 H）读 IR → 切分 → 写 `chunk` 表 →
推 `INDEXING` 一档 + 同事务排 EMBED，块写成 `is_active=False`（可见性归 EMBED 结算翻）、空计划**判死**
（第三个永久码 `chunk_nothing_to_index`）；`build_index_handler`（步 I）是最后一跳的壳，业务在
`services/ingest/activation.py`——它是 `DocumentVersion.is_active` 与 `document.current_version_id`
的**唯一写者**、只做首个版本（同文档另有现役版 → 第四个永久码 `active_version_conflict`，409 且
`is_permanent`），并在此排入 `dispatch_acl_change` 的第一个生产调用方。三跳的连接方式已有
**真依赖读数**（步 L 的整链），但逐跳的边界条件（并发、重放覆盖同一对象、租约易主）仍是替身级。
**步 K 已把导入链接进生产进程**（2026-12-13）：`processes/worker.py:build_handlers` 现装**五格**
（注册数 = handler 数），排点补齐三条——`hop_parse` 排 CHUNK、`hop_embed` 结算后排 INDEX、
`intake` 受理同一事务派发首版主体集（`DOCUMENT_LEVEL_CHANGED`；不接它 EMBED 必在烧第一颗 embedding
之前 409，链子死在向量那一跳，代价是 `POST /v1/documents` 提交**四行**而不是三行）。
于是六个 job kind 里只剩 `REINDEX_ALL` 既无 handler 也无生产者，而 `## UNCLAIMED JOB KINDS` 那块输出
从此是长期在场的一行。新事实：**`make worker` 一启动就会吃历史 pending**（此前三格在表外，
隔离栈与评测种子灌下的 PARSE / CHUNK / INDEX 行不被领走），上线前必须先清点 `ingest_job`。
**步 Q（2026-12-13）把最后一条业务写端接上**：`api/acl.py` 三枚授权端点 + `services/acl/grants.py`
让 `acl_grant` 第一次有写者，角色闸是全仓第一次读 `user.role`（窄列 + `cast(..., String())`），
`created` / `revoked` 两支在**同一事务**里派 `GRANT_ADDED` / `GRANT_REVOKED`——派发调用点因此从
两格变成**四处三文件**，`tests/test_job_chain_closed.py` 的根集也新增一类「端点型根」。
**步 Q 的真栈三条已于 2026-12-14 步 S 跑绿**（`tests/test_api_acl_server.py`，
`GRANT_ADDED` / `GRANT_REVOKED` 第一次落真库并被 worker 领走、撤后 `acl_version` 逐字回到加前那个数）。
**那一跑炸出一个真 bug**：`add_grant` 把索引侧的复合串 `user:9` 写进 `acl_grant.principal_ref`，
而那两列（`acl_grant` / `document_acl`）的口径是**原始标识** `9`——`user:9` 只活在 Milvus 的
principals 数组里。症状不是报错而是**授权加了永不上效**（materialize 撞脏值整列 409，端点仍回 200），
形状是「调对函数、存错列」。两侧形状、修法与那条往返用例见 `.claude/rules/acl.md`。
**步 R（2026-12-13）撤掉那笔存在性预言机**（账挂在 `docs/progress/p6-round2-readings.md`，读数在
`docs/progress/p6-round3.md`）：`POST /v1/documents` 命中去重时不再回库内坐标——`document_id` /
`version_id` / `version_no` / `status` 四列一律 `null`，九个键仍在场，代价是调用方看不出命中的那一版
卡在哪儿。**判据一字未动**（同租户同库同摘要 + 未软删 + join 版本行），改的只有可见性；同样只到
**替身级**，真 MySQL 上未跑。
**步 S（2026-12-14）两半都落**：前半是文档闭环——回填 `http-entry.md`（含第二轮 M′ 那笔 413 口径）、
`generation.md`（`on_delta` 四不变式逐条点名用例）、`indexing.md`（`api/` 从此有 `llm/` 消费者）、
`migrations.md`（本轮零迁移是判定不是遗漏），三条 AST 闸各故意弄红一次复验「它真的会红」并提交点配额表
不静默；后半是真栈那一跑（验收项 4 的三条全绿 + 项 5 的反证：停 RustFS 后红话是
`UpstreamError: 对象存储不可达（建桶失败）` 而不是 skip，恢复后复跑仍绿），**炸出上面那笔写侧 bug**
并修掉；`make test` = 5192 passed / 8 skipped（+1 是那次修复补的写读往返用例，`test_api_acl.py` 现 46 条）。
验收项 6 的 teardown 同批跑完：`kbstepp*` 的六件容器、两枚网络、六枚命名卷全清，主栈 `kb-*` 与另一
worktree 的 `kbrj-*` 一字未动。**步 S 到此整条交付。**
**取凭据不需要等人的临时文件**这件事本身是一条口径：compose 已把 `.env` 的值注入容器 config，
`docker inspect` 就是不读 `.env` 的取法；它的代价是**生命线在「容器还在」**——所以清 `.env` 占位要排在
拆栈之后，否则 `make down-local-stack` 会在插值期失败而红话指向卷（见 `docs/progress/p6-round3.md`
步 S 第 5~6 条与 `rules/environment.md`）。**P6 第四轮把那个整族排除收了大半**（2026-12-14 步 T~V，全在真 MySQL 8.4 上，`docs/progress/p6-round4.md`）：
第一次在同仓起第二个 worker **子进程**并跑（步 T：三进程领取不相交、SIGTERM 退 0、进程死在 handler 里
的租约回收）；逐跳谓词落真库（步 U：**不取 `FOR UPDATE` 不等于非阻塞**，状态谓词挡的是倒退不是等待，
外键的隐式父锁让「没写过的列也会被挡」，`document ↔ document_version` 互为父子）；写端竞态族（步 V：
同键 grant 的 next-key 主张**单独也成立**、`next_ordinal` 的「锁是正确性来源」有一句未写出的前提
（视图先建立照样撞 1062，今天安全靠的是**语句次序**）、**1213 量到了而反序者是 PARSE 自己**、
**并发上传同摘要 → 两篇文档两条 PARSE 键、零报错**，那条唯一索引结构性地不出场）。
**步 W 落了第十枚端点 `GET /v1/jobs/{job_id}`**（替身级 27 passed + 真 MySQL 6 passed / 1.61s）：
`data.job_id` 从此有读端，业务在 `services/ingest/progress.py`——本包第五个模块，也是「从 HTTP 读
`ingest_job`」的唯一通路（不扩 `ClaimedJob`、零新提交点、`last_error` 不外发）。
**那一跑炸出一条在册主张被否证**：规矩 11 那句「枚举脏值在行加载期抛裸 `LookupError` ⇒ 用户侧 500」
**只对 SQLite 成立**，真 MySQL 由 `mysql.ENUM` 把成员外的值**静默折成空串**（上游
`sqlalchemy/dialects/mysql/enumerated.py:96-104` 明写放过）——症状从噪声变成沉默，所以窄读更有必要。裁决是**改文档不改代码**，
那条批量同步债（`src/` 的 docstring 与 rules 各处旧措辞）**已于步 Y 逐处核过改完，不做批量替换**。
**步 X 把「首字那一刻」从量具限制变成有数字**（2026-12-14）：新探针 `kb.tools.probe_first_token`
（真起 uvicorn + `curl -N`，判定层与通路层拆两份、三态退码各拿到一发真读数）量到首字节
0.053~0.287s 且**与 SSE `meta` 帧逐字相同**、首个带正文 delta 1.298~1.866s；而 `--reuse-session`
那一发**否证了「首字节可按 INSERT 次数归因」**（0.138 / 0.060 / 0.076 与首问同量级），措辞降为
「包含但不主导」——同一个「改文档而不是改代码」的裁决。同批把 `api/chat.py` 那句「首字之前的失败
走信封」从「由代码顺序保证」升成「由用例保证」（各变异复验，红话 `assert 500 == 404`）。
逐格读数与那条否证在 `rules/model-access.md`，台账在 `docs/progress/p6-round4.md`。
**第四轮只拿读数、一字未改并发判据**（当时 `intake.py` 零 `FOR UPDATE`，去重竞态的三条出路——唯一索引 /
锚点行锁 / 对象存储侧幂等——都动规矩 14 的键作用域，属独立一轮）。**那句「属独立一轮」在第五轮步 AE
兑现了**，落的是第四条形状（判重本身升成两条单表锁定读并排在事务首句，三条出路一枚没动），
见上面 AE 那段；`intake.py` 现量两处 `with_for_update`。仍在后面的是
**真进程里心跳线程把 `locked_at` 推前**（`main(argv)` 没有间隔/时钟缝，要证得先给运维面加旋钮）、
PARSE / CHUNK **handler 体内**的并发、`rejected` 与 `failed` 在真库上**并发结算**、HTTP 事务与 ACL 作业抢同一把 document 锁的等待窗口、
`feedback` 表（仍零写者）、**P7 自建组织（第二轮已开册，登录那半 2026-12-16 步 B' 落地、
名册写端那半同日步 C' 落地；「第一个管理员从哪来」= 步 D' 的 CLI，**已于 2026-12-17 交付替身级**
（真库那一格与收口两档串链仍未跑，见上面 D' 那格与台账。**这句是同日早先的措辞，后半仍成立而前半已否证**：
    引导那六发已在 scratch 库跑绿，没收口的是**两档串链**那一格），
于是这一族剩下的**不再是「能不能进人」而是「进来之后能改多少」**：
口令重置与降档/复权通路（**D' 之后仍没有**，所以「最后一个超管」被误停的下场仍是手工写库恢复）、
以及名册的**改写与删除通路**（用户能建能改、部门**只能建**——`services/roster/departments.py`
今天只有 `create_department` / `list_departments` 两支业务函数，`api/roster.py` 七枚端点里没有
`PUT /v1/departments/{department_id}`，所以改名、挪父、调排序一律没有通路；两族都不能删）
、P8 自建 Web 界面**
（原写作「P7 企微登录与通讯录、P8 机器人入口」，2026-12-15 三家 IM 整族作废后这两项换了形态，不是换了优先级。
**本格那句「部门与用户今天都只能建与改」于 2026-12-16 交付前复核被自己的路由表否证**——
部门那一半连「改」都没有；那句写在 C' 计划口径里时按的是「与用户对称」的直觉，
而两侧真正对称的只有一格：**都没有单条读**（无 `GET /v1/departments/{id}` 也无 `GET /v1/users/{id}`），
写端一侧比另一侧少整整一枚 PUT，读端一侧比另一侧多一枚「按人读归属」。
**P8 那一格 2026-12-17 只裁到框架**：用户定「P8 的 web 用 Vue 框架」，而**同源**部署早就是裁决
（`README.md` 阶段表 P8 那格：仓内零 `CORSMiddleware`）；仍开着的是**同进程挂载还是独立进程 + 反代**
与**登录页形状**两格。仓内今天**零前端产物**（`package.json` / 锁文件 / `web` 目录都不在场，判据与
三笔连带债在 `docs/progress/p8-round1.md` 的「界面本体」一节）——**别把「已裁 Vue」读成「已开工」**。
**步 B' 新添三件在册债，都在「有形状、没兜底」这一族**：**限流**（登录端点每次付 0.074s scrypt，
本机十几个 QPS 就能吃满一核，生产机数字未量；本轮只写死「界面与进程不得直接暴露公网」这句话，
**没有落任何机制**，所以它是未验项而不是「已缓解」）、**`__Host-` cookie 前缀**（加了会当场弄坏
默认的本机 http 冒烟，登记为收紧项）、**口令策略**（**长度那一半已由步 C' 兑现**：判据住在 `core/credentials.password_length_issue`
且全仓只有那一处，建号侧调它。**2026-12-16 交付前复核把这句改准**：`api/roster.py` 的 `Body`
确实写了 `min_length=1`，但那不是口令策略而是「别交一个空串进服务层」的结构帽——
长度策略（下限 12）全仓仍只有那一处，判据是数调用式 `grep -rn "password_length_issue(" src/`。
**那句「= 一枚 def + 一枚调用」于 2026-12-17 步 F' 复跑后过期**：同一条命令现量 **4 处命中**，
分解是「一枚 def + 两枚调用 + 一枚 docstring 把判据逐字写出来而抓到它自己」——
第二枚调用是步 D' 的 `services/roster/seed.py`（C' 那句话在它自己交付态是对的）。
要量**调用**枚数得加 `--exclude=credentials.py` 现量 **2**；分解与那条「判据只许在那份 docstring 里
逐字出现一次」的口径的 canonical 住在 `src/kb/core/credentials.py` 的函数头，本文件不再复述。
原句「刻意不再写第二份 `min_length=`」按字面复跑会被自己的 grep 否证，属于拿结论的措辞描述了一个不成立的形状；
复杂度与口令库/复用检查仍零机制，**属界面那一格**（原写作「属 D' 与界面那格」——
D' 已于 2026-12-17 交付，它交的是引导 CLI 与深度上界 / 最后超管两格，**没有**接口令复杂度，
那半句因此是「已过期」而不是「已兑现」。**判据不扫「复杂度」这个词**——
`grep -rn "复杂度" src/` 现量 **3 处命中**，三处全是散文——`core/credentials.py` 两枚
（一枚引 `api/auth.py` 那句在册话、一枚就是「本步不落」的自述本身），
`services/parsing/pdf.py` 一枚（讲 PDF 结构，与口令无关），
所以扫词得到的是「提到了」而不是「做了」，且**其中一处恰好是否认句**。
按结构扫才说话：字符类谓词 `grep -rn "isupper\|islower" src/` 现量 **0**，
字典 / 常见口令表同样 0（判据 `grep -rn "common_password\|password_dict" src/ -i`）——
**这是本轮第一条「词族判据与结构判据答案相反」的读数**，与 A'-3f 那条「裸词族 `回调` 命中 12 处里 9 处是噪声」同族而方向相反：
那一条是词族过宽，这一条是词族**抓到自己的否认句**）。
登录侧那个 512 字符的帽挡的是请求体大小，**不是** scrypt 成本，别把两件事读成一件事）。
**一件等用户裁**：并发读数的证据本体
——scratch 库 `kb_p6r4`（第四轮）与 `kb_p6r5`（第五轮步 AE，2026-12-15 现量两枚都在主栈 `kb-mysql` 里）——
住在容器中，不随任何一轮拆栈消失，未删（拆栈授权只含核残留与
临时产物 `rm -P`）。留着它们的代价是**下一轮要复现那批并发读数，得先升库或改名**（第四轮跑在升到 head 的
`kb_p6r4` 上，而主栈 `kb` 库落后 head 四枚迁移；AE 那八格跑在新建的 `kb_p6r5` 上）。
**那件「等用户裁」已于 2026-12-17 步 F' 现量裁定完毕：两枚都不在场**（判据同上一格那两条命令；
主栈今天只有 `kb` / `kb_p7r2` / `kb_p7r3` / `kb_p7r4` 四枚业务库），所以这一格从「等裁」换成
**「已消失，读数不可复现」**——代价换了方向：不再是「占着容器」，而是「要复现那批交错读数得先**新建**库」，
而新建同样要用户明说。本文件上面 P6 第五轮步 AF 那一格同批改口，两处一起，别只读到一半。逐轮交付与「已交付 / 已真跑」的分栏见 `docs/progress.md` 与 `docs/progress/`；
各模块仍未证的边界写在对应 `rules/*.md` 的「未收口 / 仍未落的」条目里，**跟着它所属的小节走而不是
按位置找**——绝大多数因此不在文件末尾，**`rules/ingest.md` 是例外**（它的「### 仍未落的」就是最后一节，
2026-12-13 步 I 起如此；本轮照它所属小节续写，没做搬迁，因为搬动会打断那些指向小节名的指针）。
