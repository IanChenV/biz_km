
# 进度台账

每完成一步就更新这份文档，**和该步的代码在同一个提交里**。理由不是礼貌：本仓的跨层规矩要求
「已实测」与「未验证」分开写清（CLAUDE.md 与记忆 `verification-claims-must-be-scoped.md`），
而一个会话的上下文会压缩、压缩后能留下的只有落进仓库的字。没有这份台账，下一步开工时只能靠
上一轮提交信息反推「做到哪儿了」，那是最容易被读错的形状。

## 状态词

| 词 | 含义 | 判定标准 |
|---|---|---|
| 待办 | 未开工 | —— |
| 进行中 | 有人在改 | 只允许一格是它 |
| 已交付 | 代码 + 用例落住，`make lint` / `make type` / `make test` 全绿 | 变异复验可选 |
| 已真跑 | 在**真依赖**上拿到读数（真 MySQL 8.4 / 真 Milvus standalone / 真 RustFS） | 必须在本文件写下读数 |
| 已推迟 | 本轮刻意不做，附理由 | 理由必须指名属于哪一轮 |

「已交付」不等于「已真跑」——桩件与 Milvus Lite 全绿不构成服务端结论。这两栏分不开，就是
「门禁全绿但线上第一次跑就炸」的来源。

## 当前轮：P6 第二轮（导入链路：上传 → 解析 → 分块 → 索引）

目标：让「一个文件进来一直到可被检索」在**有进程真的跑它**的前提下成立。P6 第一轮交的是地基
（进程入口、身份接缝、一条同步 DB 通路、`/readyz`），本轮往上接业务链路，仍然不做后台管理面。

| 步 | 交付物 | 状态 |
|---|---|---|
| A | `tests/test_ingest_intake.py`：让受理层真跑真断（docstring 指名的三处锚点落地） | 已交付 |
| B | ingest 前半作为独立提交落住（`states` / `keys` / `intake` / `raw_store` + 配套配置与测试） | 已交付 |
| C | 请用户执行 `make env-example`，把入库模板与生成器重新对齐 | 已交付 |
| D | `api/deps.py`：两道上限闸（`reject_oversized_request` 挡磁盘 + `read_capped_body` 挡内存），413 的判据与文案从 `services/ingest` 公开复用 | 已交付 |
| E | `POST /v1/documents` + `docs/api.md` 端点小节（不同步改文档则 `test_api_docs.py` 红） | 已交付 |
| F | 结算侧永久失败通道（`JobStatus.REJECTED` + `settle.abandon` + `AppError.is_permanent`） | 已交付 |
| G | PARSE handler：`load_raw` → `parse_document` → `store_ir` → 写 version 的 IR 七列，**状态不推进**（只交 handler + 用例，注册留到 K） | 已交付 |
| H | CHUNK handler：`load_ir` → `chunk_document` → `write_chunks` → `PARSING→INDEXING` + 同事务排 EMBED（另含两处本步才有的裁决：块写 `is_active=False`、空计划判死） | 已交付 |
| I | 版本激活：`services/ingest/activation.py`（只写版本级 `is_active` 与 `document.current_version_id` 两列，只做首版）+ 壳 `workers/hop_index.py`（激活之后同事务排一条 `ACL_RECOMPUTE`）+ `dispatch_acl_change` 在生产代码里的首个调用方 | 已交付（替身级） |
| J | ~~INDEX handler 接 `vectorize` 并落 READY / `indexed_at`~~ **这一行的前提被证伪**：`vectorize_version` 由 EMBED 调用，`READY` 与 `indexed_at` 已由 `services/indexing/vectorize.py:_settle` 落；INDEX 那一跳真正缺的是 activation（已并入 I），零索引 RPC。剩下的「把 hop 接上生产者」并给 K | 作废（并入 I / K） |
| K | `processes/worker.py:build_handlers` 注册 PARSE / CHUNK / INDEX 三个 hop（注册表五格），补上排 CHUNK / INDEX 的那几行，收敛 `## UNCLAIMED JOB KINDS` 点名（只剩 `REINDEX_ALL`）。**实施中多出第三条排点**（调研实测，非计划内）：`services/ingest/intake.py` 受理同一事务派发 `DOCUMENT_LEVEL_CHANGED`——不接它 EMBED 必在烧第一颗 embedding 之前 409，链子死在向量那一跳；代价是 `POST /v1/documents` 提交四行而非三行。另加一条「链路闭合」双向守卫用例与一条以生产注册表为被测对象的 Lite 全链 | 已交付（替身级） |
| L | 导入链本机端到端真跑。**范围比原定义宽**：原话只写「真 MySQL 8.4 + 真 RustFS」，用户裁决把**真 Milvus v2.6.8 standalone** 与**真百炼 embedding** 一起拉进来（EMBED 那一跳不 stub），链路终点停在 `load_citations`（不烧重排与生成模型）。交付 = 门控用例 `tests/test_mainline_stack_server.py` + 一次性真进程跑（不进用例）+ 下面「步 L 的读数」；并发族（B 族）整体排除 | 已交付（真依赖读数） |
| M | 导入链路口径回填：新建 `.claude/rules/ingest.md` + CLAUDE.md 索引行 + README 那段 | 已交付（随步 H 那一批一起落，没单独提交） |
| M′ | 步 D 欠的那笔：`api/deps.py` 两道上限闸的口径（413 的判据与文案为何只有一处）回填 CLAUDE.md 或 `http-entry.md`——今天它只活在 `deps.py` 的模块 docstring 与本文件里 | 待办 |

步 F 排在 G 之前是刻意的：PARSE 的「内容坏了不该重试」正需要那条通道，先接 handler 再接通道
会让中间提交带一组注定要改的用例。

G / H 两行原先写的 `PARSING→PARSED` 与 `CHUNKED` 是**表格里凭空多出来的档位**——
`db/models/enums.py:VersionStatus` 只有六档（PENDING / PARSING / INDEXING / READY / FAILED /
STALE），`services/ingest/states.py:TRANSITIONS[PARSE]` 的出口集也只有 PARSING（自环）。2026-12-12
拍板**不新增档位**：状态列与内容列不能有两个真值源，「这一版解析完了」的唯一证据是
`ir_object_key` 非空——它由同一条 UPDATE 与七列一起写，天然与字节一致，而多一档 `PARSED` 只会
让 CHUNK 的入口集多一种读法，并把「解析完但 IR 对象丢了」变成状态上看不出来的事。
代价要说清：后台读 `PARSING` 无法区分「还没解析」与「解析完等着分块」，这与 CHUNK 出口共用
`INDEXING` 那一处是同一族已认的有损项（分辨要加列）。

同一步还拍了第二个边界：**G / H / I 三交都没往 `processes/worker.py:build_handlers` 里加成员**
（步 H 那次「一跳一份」的拆让这个文件改了一行 import 指向，`worker.py:91`，注册表本身仍是
EMBED + ACL_RECOMPUTE 两格）。不是省事——只注册 PARSE 时，常驻 worker 会在分块还不存在时真去吃 PARSE 任务，把文档推到
「有 IR 但永远不会有分块」的中间态。步 H 落地后这个风险**没有消失，是换了一种形状**：注册 PARSE +
CHUNK 而不注册 INDEX，版本会停在 `INDEXING`（块已落库、`is_active=False`、EMBED 已排但没人放行），
文档读起来像「正在索引」而永远进不了检索——比上一形态更难查，因为它在账目上是**自洽的**。两种形状在
启动时的 `## UNCLAIMED JOB KINDS` 里都**看不见**：它数的是没人领的**作业类别**，不数半截的**文档**。
步 I 落了 INDEX 的 handler，这条风险仍没收敛——注册与三个 hop（PARSE / CHUNK / INDEX）一起收敛在步 K。
**2026-12-13 步 K 落了，且刻意不落中间态**：注册表一次给满五格，三条排点（PARSE 排 CHUNK、
EMBED 结算后排 INDEX、受理时派发首版主体集）同批到位。上面那段「半注册」的两种坏形状因此都不存在了——
而实施顺序仍是「先排点、后一格一格加注册」（见下「步 K 的读数」），因为中间态只在**提交边界**上不许留，
在开发过程里它是让红指向具体那一格的唯一办法。新形状取代旧风险：五格齐了以后，
**常驻 worker 一启动就会吃历史 pending**，这在注册表两格时不会发生。

步 E 之后还插了一个**不属于上表任何一步**的收口提交（失败消息的分层，见下面同名小节）——它是步 E
审查回合欠下的第四条，不插进来就会在步 F 的用例里继续以「没人断过」的形态存在。

## 本轮已拿到的读数

- 基线：`4573 passed / 4 skipped / 0 failed`（`uv run pytest -q`，58s）。三条 skip 是
  `*_server.py`、`test_storage_rustfs.py`、`test_workers_claim_mysql.py`，全部受 `RUN_INTEGRATION=1`
  门控，**默认路径跑不到**。
- `make lint` 与 `make type`（153 个源文件）干净；`make fmt` 顺带规范化了三处既有格式偏差
  （`parsing/registry.py`、`tests/test_health.py`、`tests/test_process_worker.py`）。
- `tests/test_ingest_intake.py` 70 条全绿，`services/ingest/intake.py` **一字未改**：四处失败
  全部定位在测试自身（见下「写这批用例时炸到的三个测试侧的坑」）。
- 步 D `tests/test_api_deps.py` 26 条全绿（基线因此从 4573 抬到 **4599 passed / 4 skipped**）。
  两条闸分开的依据是**本机实测 starlette 1.10.0**，不是印象：`MultiPartParser` 给每个文件分块
  建 `SpooledTemporaryFile(max_size=1MB)`，且解完每个分块自己 `await part.file.seek(0)`；
  `UploadFile.read` 是**协程**（滚动到盘后走 `run_in_threadpool`）——所以有界读取收的是
  `UploadFile.file` 而不是 `UploadFile`，端点因此能保持 `def`（跑在线程池里，同 `/readyz` 那条理由）。
  这三条口径已写进 `src/kb/api/deps.py` 的模块 docstring，步 M 再回填 CLAUDE.md。
- 六条变异复验全部命中（步 D）：整读再比 → 只有字节数那条红（异常用例全绿，所以不写它
  「不整读进内存」就是空话）；删 `seek(0)` → 回绕用例红；头查找改大小写敏感 → 红；
  `[0-9]+` 换成 `\d+` → 阿拉伯-印度数字那条参数化用例红；余量抬到 1GiB → 字面钉住的用例红；
  预检把 detail 的 `declared_bytes` 写成 `size_bytes` → 红。
- 两条变异复验命中（在真实两侧跑，不在替身上跑）：
  - 去掉 `_require_writable_kb` 里 `KnowledgeBase.status` 外层的 `cast(..., String())` →
    `test_every_rejection_leaves_no_rows_and_no_object[kb_dirty_status]` 与
    `test_a_dirty_kb_status_reaches_the_409_instead_of_a_500` 双双红，报错是
    `sqlalchemy/sql/sqltypes.py:1895: LookupError`。窄读**是承重的**，不是装饰。
  - 删掉 `_compensate(...)` 调用 → 三条补偿用例全红（含「删除也失败时只 `add_note`、
    不盖原异常」那条）。补偿方向**有用例守着**。

## 步 E 的读数（2026-12-12）

- 基线从 4599 抬到 **`4636 passed / 4 skipped / 0 failed`**（82s）。新增分两批：步 E 主体 35 条
  （`tests/test_api_documents.py` 30 条、`tests/test_api_storage.py` 3 条、`tests/test_api_docs.py`
  从 12 条到 14 条），审查回合再补 2 条（重复身份头、`/healthz` 的配置源）。`make lint` /
  `make type`（156 个源文件）/ `ruff format --check` 干净。中途总数掉过 1，是拆文件拆丢的，
  见下面「步 E 的审查回合」——最终数以这一条为准。
- 语句覆盖率 TOTAL 99%（12189 条语句，missed 从 94 降到 89）。本轮碰到的模块逐个：
  `api/{deps,documents,health,identity,router,storage,whoami}.py`、`db/models/common.py`、
  `main.py`、`services/ingest/{intake,keys,states}.py` 全 **100%**。**`storage.py` 那个 100%
  是替身级的**——`open_client` / `close_client` 是被 patch 的，绿的只是「开一次、关一次、失败也关、注入时不碰」。
- **一条推翻先入判断的实测**：越界 `kb_id` 走的不是 404。`2**70` 在 SQLite 绑定参数期就抛
  `OverflowError: Python int too large to convert to SQLite INTEGER`（从 `cursor.execute`），
  不在 `AppError` 映射表里 ⇒ 用户侧 500。原判断「越界 id 只进 WHERE，查不到就是 404」漏掉了
  「到不了 WHERE 那一步」。修法是把上界与下界一起挡在 pydantic：数值取
  `db/models/common.py:BIGINT_SIGNED_MAX`（与 `BigIntPK` 同一列同一句话），`api/identity.py`
  原先那份 `_BIGINT_MAX` 局部常数改为共享同一个真值——漏一位的下场就是一个查不到原因的 500。
- **starlette 的原生 `max_body_size` 本轮不用，依据是实测的两种下场**（不是印象）：头诚实时
  `RequestBodyLimitResponder` 在第一个 `receive()` 就断、体不落盘（这点是好的），但它自己接住
  超限异常回 `text/plain` 的 `Content Too Large`；头谎报得小时异常从 `await request.form()`
  里冒出来，被内层 `ExceptionMiddleware` 转成 FastAPI 默认的 `{"detail": ...}`。**两种都不是
  统一信封**（规矩 20），调用方按 `error.code` 分支会拿到一个没有 code 的 413。要收进信封只能
  自建 ASGI 中间件，属后续轮；在那之前「别让这么多字节上磁盘」归网关。
- 十二项变异复验。**十项当场红**（M1 删预检 / M3 受理层提前 commit / M4 去重分支翻成 `False` /
  M5 去掉 `le=BIGINT_SIGNED_MAX` / M6 漏传 `declared_mime` / M7 文档形状表漏端点 / M8 摘掉
  `form_limits` / M9 上限改读进程级 `get_settings()` / M13 删掉 `finally` 里的 `close` /
  M14 把 `close` 挪到 `yield` 之后而无 `try`）。**两项一开始是绿的**，各自补了东西：
  - **M2（有界读换成整读 `file.file.read()`）→ 所有 413 用例全绿**。原因不是用例弱，是
    `read_capped_body` 的文案与错误码本就取自受理层那句 `require_within_upload_cap`（DRY 的
    代价），换成整读后响应逐字不变，变的只是「整份进内存」——它在 HTTP 面上不可观测。补
    `test_the_endpoint_wires_both_gates_on_one_cap`（直接看两道闸被调的次数、次序与 cap 同源），
    再跑 M2 → 红。有界读的**字节上界**仍由 `test_api_deps.py` 那条 `bytes_read` 断言守，
    两层加起来才是「机制 + 接线」。
  - **M11（`MAX_FORM_FIELDS` 从 2 抬到 1000）→ 全绿**：那两个形状常数是注释里的决心，
    没有用例接电。补 `test_extra_or_oversized_text_fields_are_refused_by_the_shape_gate`
    （字段太多、单字段太大各一发 400），再跑 → 红。
  - **M10（`file.filename or ""` 去掉回退）→ 用例全绿，但 `make type` 红**（`str | None` 递不进
    `str`）。它的守卫是**类型层**，不是用例——本文件此前那条注释写的「兜的是 `filename=""`
    那一支」是错的（`"" or ""` 仍是 `""`，让空串落 422 的是受理层的判空），已按实测改写成
    「类型收窄 + 万一 `None` 进来落 422 而非 500」。
- **一个只有写端点才会暴露的依赖错配**：`python-multipart` 此前**不是**本项目的直接依赖，它经
  `mcp`（← `langchain-mcp-adapters`）传递进来，而 MCP 那一轮至今未排期（`uv.lock` 里除了本项目
  新加的直接依赖，唯一的提供者仍只有 `mcp` 一处）。已提进 `pyproject.toml`，`uv lock` 只多两行、
  解析版本未变（0.0.34），提完后 `make sync` + 三道门禁重跑，基线数不变。「缺它」的形状本机重测过
  （假 import 钩子同时挡 `python_multipart` 与 `multipart`，fastapi 0.165.2）：`import fastapi`
  **不炸**；带 `File(...)` 的路由在**装饰期**抛 `RuntimeError: Form data requires
  "python-multipart" to be installed.`（`fastapi/dependencies/utils.py:142`
  `ensure_multipart_is_installed`），`import kb.main` 死在同一处 ⇒ 起进程装配 `kb.api.documents`
  当场失败。失败够响，所以这不是缺陷，是**依赖卫生**：直接用的东西必须是直接依赖（同 `lxml` 那条理由）。
- **上面那条的第一版陈述是错的，连错法一起记**（它错得通用）：我最初写「starlette 的
  `formparsers.py` 是模块级 `import python_multipart`，所以连 FastAPI 自己都进不来、整站起不来」。
  实际上 starlette 1.10.0 把那段 import 包在 `try/except ModuleNotFoundError` 里（先试
  `python_multipart`、退 `multipart`，两个都缺则把 `multipart = None` 交给后面），所以 `import
  fastapi` 从来不该炸。它之所以在我第一发探针里炸了：钩子抛的是**裸 `ImportError`**，而
  `ModuleNotFoundError` 才是它的子类——真缺包时解释器抛的一定是子类那个，于是那两个 `except`
  接得住、我造的接不住。**我用一个不存在的场景量出了「实测读数」。** 教训：拿 import 钩子模拟
  缺包必须抛对异常类型，否则量到的是自己捏的现场；「实测」两个字不能替探针的正确性背书。
- `docs/api.md` 的门禁从 12 条长到 14 条，补的两条都是写端点带进来的新盲区：**成功状态码**
  （此前只拍字段集，把 200 改成 201 文档不动也不红）与**两张错误码表不得共用一个码**
  （「今天不可达」那句依赖它）。另外 `_CALLS` 请求形状表的键集与运行时路由树同集——新增端点
  不补一发是**红**，不是静默跳过（M7 就是验这条，实测红在字段表那一条上）。

## 步 E 的审查回合（2026-12-12）

两个审查代理（`python-reviewer` / `security-reviewer`）跑本批未提交代码。**每条我自己复核过**——
两条不成立、一条是我自己写进文档的错误陈述，都记在下面，因为「reviewer 说了」不是修它的理由，
也不是不修的理由。

- **成立并修掉的三条**：
  - **重复身份头按「取第一条」放行**（security MEDIUM）。旧写法走 `Headers.get`，实测四发读数：
    单条 → 200；两条 → **200 且取第一条**（返回 `user_id: 3`）；一条逗号拼接 → 422；
    两条且第二条是垃圾 `zz` → **200**（第二条连合法性都不查）。风险不是看错计数而是**顶号**：
    网关若追加而不覆盖，客户端抢先塞一条就挑走身份，而 `POST /v1/documents` 把它写进
    `document.created_by` 与 `owner_dept_id`——归属伪造事后不可追。修法：`getlist` 量长度，
    >1 → 422，判据按**次数**不按「第一条能否解析」。先写 RED 用例
    `test_a_repeated_identity_header_is_refused_rather_than_first_wins`，首跑失败输出把漏洞
    （`user_id: 3`）钉在记录里；`docs/api.md` 的形状判据同步加「每个头只允许出现一次」。
  - **`/healthz` 读的是进程级缓存那份配置**（python MEDIUM）。`Depends(get_settings)` 与
    `create_app(settings=...)` 是两份东西：RED 用例构造「注入 `production`、缓存 `local`」，
    实测 `/healthz` 回 `local`。改成 `request.app.state.settings` 后，**HTTP 侧的 `get_settings()`
    调用点归零**（只剩 `main.create_app` 的默认值与 `processes/worker.py` 入口）。这条比
    「看板少一个准确字段」严重：`app_env` 是 `ValueError` 那条糖的唯一开关。
  - **文档里那条并发兜底是假的**（python HIGH，见下面未验清单的改写）。
- **不成立的两条**：
  - 「multipart 的部件头没有上界，进闸前可以放大到几百 MB 内存」——**证伪**。
    `python_multipart/multipart.py:180 DEFAULT_MAX_HEADER_SIZE = 4096 + 128`（本机 0.0.34 直接读
    到的常量），手搭合法 multipart 体跑真端点的四发读数：正常形状 → 200（对象落住 1）；
    `filename` 3000 字符 → 422「文件名超过 512 字符」（我方受理层闸先到）；`filename` 200000
    字符 → **400 `http_error` "Invalid multipart data."**（仍在统一信封里）；单条部件头塞 5MB
    → 同 400。**未量的只剩**「一个部件带很多条头」的总量（每条 4KB 级、条数没看到上限），
    已写进 `rules/http-entry.md`。
  - 「`_upload_cap` 与端点各读一次 `app.state.settings` 是重复读」这条方向对但结论错——真正的
    问题不是重复而是**读了两遍同一个对象**（一次在函数体、一次在参数里），已收成一处派生。
- **顺手做的两条一行级修正**：`documents.py` 里 `request.app.state.settings` 读两遍 → 读一次、
  `_upload_cap(settings)` 只负责派生；`deps.reject_oversized_request` 的 docstring 写着
  「返回声明的字节数（用于日志）」而调用点把返回值丢了 → 改成实话，并补一句**不能**拿它与实读
  字节数比（声明值含 multipart 框架开销，两者本来就不等，比出来的差不是谎报——这条如果真去接
  就会造一条天天误报的日志）。
- **拆文件拆出的一次静默丢用例**：`tests/test_api_documents.py` 到 803 行（超 800 上限），拆成
  受理侧 209 行 / 拒收侧 469 行 + 夹具 `tests/documents_api_support.py` 191 行（沿用
  `acl_materialize_support.py` 的约定：跨模块引用的名字不带 `_` 前缀）。**第一版拆完少了 3 条**
  （两条 415、一条零字节 422），全量数从 4634 掉到 **4633** 才暴露——不是退出码红的，是数红的。
  规矩 24 说的「看 passed 数而不是看退出码」在这里以最少量的证据兑现了一次。补回后 **4636**。
- **审查提出但本轮不改的三条**（不是驳回，是排期与决策，逐条写在哪一层可以读到）：
  - **去重命中是一个存在性预言机**：`_find_duplicate` 命中时把 `document_id` / `version_id` /
    `status` 原样回给调用方，而调用方只被验过「这个库可写」，没被验过「这篇他读得到」。同库内
    按部门授权的文档，其存在性与状态就跨了 ACL 边界。**要改的是契约不是判据**（命中时改回中性
    的「已受理过，作业复用中」而不给 id），所以等查询侧端点带上同一个可见性判定一起做。
    **原先写「记在步 L」，步 L 不接它**（2026-12-13 的范围裁决只做 A 族 = 导入链真跑 + 读数，
    查询侧端点根本不在这一轮里）——改挂在「查询侧业务端点那一轮」，与 `acl_grant` 写端同批。
  - **上传侧现在只有单次体积上限，没有配额**：`upload_max_bytes` 管一次多大，不管一个人一天多少、
    一个库占多少。配额要新列与新判定，属后台那一轮；速率限制则完全在网关，**本仓无证**。
  - **文件名不拦控制字符与 BIDI 覆盖符**（U+202E 之类）：落库前只判空与 512 宽度。界面欺骗
    （RTL 覆盖把 `exe.md` 显示成 `md.exe`）是展示层的事，判据要和渲染侧一起定，不然会拦掉
    合法文件名。

上面那条计数原本是「三」，审查当时还提了第四条（对象存储的失败消息把内部标识回给了客户端），
**它没有留在「不改」里**：步 E 之后单独一个提交收口，见下一节。

## 失败消息的分层收口（2026-12-12，步 E 之后单独一提交）

审查记账的那一条：`s3.py` 把 `bucket=` / `key=` 拼进 `UpstreamError` 的 **message**，而 message
原样进响应体（`errors.py:18` 的分工 + `:88` 的信封）。按 TDD 走：先 RED（17 条首跑全红，失败输出
把原话术钉在记录里：`RawIntegrityError('原文件摘要不符：记为 ccc…(64)，实算 84d8…(64)（key=…）')`
且 `.detail` 为 `None`），再改文案，最后补变异复验。

- **改了四处**：`s3.py`（新增 `object_coords`，`_classify` / `_translate` 拆成 action + coords 两段，
  四个动作全换）、`raw_store.py`、`ir_store.py`、`workers/runner.py`（新增 `_failure_text`）。
  前两个是泄漏点，后两个是**同族第二处**：`raw_store` / `ir_store` 在网关之上又拼了一遍文案，
  只改 `s3.py` 会漏在外面——这是本轮最值钱的一条发现，因为「已经修过一层」的错觉就在这里。
- **`runner.py` 那一半不是附带清理，是这件事的前提**：`_run_one` 原先写
  `last_error = f"{type(exc).__name__}: {exc}"`，而 `str(exc)` 就是 message。只清 message 会让
  worker 侧那一列退化成「对象存储失败」六个字——桶名、键、S3 码一处都没有，而它恰好是唯一不必登
  机器就能读到的故障现场。所以 `_failure_text` 折 detail 进去；不带 detail 的异常与空 detail
  **文本逐字不变**（两条用例钉），否则等于给全仓失败文本挂一个 ` detail=None` 尾巴，把所有按文本
  归类的看板和 grep 一起改写，收益为零。
- **HTTP 侧的出口本轮才第一次有用例守**：`errors.py:87` 那句 `logger.warning(..., detail=...)`
  此前语句覆盖是 100%（走过）但**零断言**，删掉它全仓不红。补了两条（`tests/test_app.py`）：
  有 detail 时日志里逐项对上 + 响应体里探针串看不见；无 detail 时**不多打一行**。
  按 recorder 断而不是 `caplog`——本仓 structlog 配的是 `PrintLoggerFactory`，caplog 恒空。
- **基线从 4636 抬到 `4659 passed / 4 skipped / 0 failed`**（新增 23 条：storage 侧 17 +
  worker 侧 4 + handler 侧 2）。`make lint` / `make type` / `ruff format` 全绿。
- **五条变异复验**（逐条只改一处、跑完立刻还原，还原后重跑 21 passed 作正对照）：
  M1 把 `bucket={bucket}` 拼回 put 的 action → 红 1 条；M2 删 `_failure_text` 的 detail 折叠 →
  红 2 条且另 2 条**仍绿**（那两条正是「文本不变」，红绿分布符合预期）；M3 把 `_classify` 的
  404 分支 detail 改成只留 `s3_code` → 红在 `KeyError`（证明 detail 断言不是只判非空）；
  M4/M5 分别把键拼回 `ir_store` 长度不符、`raw_store` 摘要不符的 message → 各红 1 条。
- **一次并发跑测的读数差**：编辑测试文件的同时后台 `make test` 报 4656，重跑 `-q` 得 4657
  （与 `--collect-only` 的 4636+21 相符）。没查根因，只记形状：**同一批代码的两个 passed 数不一致时，
  以重跑为准，且必须重跑**——规矩 24 的「看数量」在数量本身不稳时退化成噪声。教训是别把全量回归
  和编辑同一个文件并行。

## 步 F 的读数（2026-12-12）

- 基线从 4659 抬到 **`4705 passed / 4 skipped / 0 failed`**。新增 46 条拆得开：`test_migrations.py`
  18→25（+7）、`test_workers_claim.py` 124→128（+4）、`test_core_error_permanence.py` 16（新文件）、
  `test_workers_abandon.py` 19（新文件）。`make lint` / `make type`（156 个源文件，**本步没加源文件**）/
  `ruff format --check`（329 files）全绿。
- 按 TDD 走，RED 帧的四种红各说一件事，都留原话：
  - 模型加了 `REJECTED` 而迁移没跟上 → `AssertionError: 迁移与模型不一致（缺 1 条 / 多 1 条），示例：
    CREATE TABLE ingest_job (... status ENUM('pending',...`。**双流比对第一次就抓住了漏 0005**。
  - 折叠器不认新形状 → `AssertionError: 未识别的 ALTER TABLE 形状，折叠器需要扩展："ALTER TABLE
    ingest_job MODIFY status ENUM(...'rejected') NOT NULL"`。按 `kb-migration-change` 那条规矩，
    认不出的一律 `AssertionError` 而不是放过——放过就是让下一次真漂移以「多一条语句」的形式红。
  - `abandon` 未实现 → `ImportError: cannot import name 'abandon' from 'kb.workers.settle'`（整文件
    collect 期就死，19 条一条没跑）。
  - runner 还没分诊 → `AssertionError: assert [<JobStatus.P...G: 'pending'>] == [<JobStatus.R...:
    'rejected'>]`。永久失败在分诊接上之前是**退回 pending 重烧预算**，正是本步要消掉的行为。
- **MODIFY 形状只折迁移侧**（`test_folding_a_modify_replaces_the_definition_in_place` +
  `test_folding_of_modify_does_not_hide_a_spec_drift`）。两侧一起折等于拿迁移当真相源——那正是这条
  门禁要防的事，所以配套写了「改定义必红」的反例，另两条钉折叠器的边界：列名不存在、`MODIFY … FIRST`
  挪位置，两种都必须 `AssertionError` 而不是折个空。`0005` 原地改定义不追加列，所以列序那一维另用
  `test_ingest_job_column_order_is_pinned` 钉住模型侧声明序。
- **`rejected` 只能追加在 ENUM 末尾，这是物理契约不是风格**：MySQL 落库存的是序号，插到中间会让已有行
  的语义集体平移且不报错。`test_status_enum_only_grows_at_the_end` 钉这条，而它**是双流比对唯一的盲区**
  ——模型与迁移一致地把新值插到中间时，两侧 CREATE/MODIFY 逐字符仍然相等。这一条是**重跑过的**（第一版
  读数被缓存污染，见下）：清掉 `__pycache__` 后做「两侧一致地插到 `failed` 之后」这一发变异，实测
  `1 failed, 24 passed`，红的正是 `test_status_enum_only_grows_at_the_end` 一条，逐字比对全绿。
  `test_reverting_the_status_enum_lands_back_on_the_0001_definition` 管另一头：downgrade 要逐字符回到
  **0001 建出来的那一版**，不是「值差不多」。
- **一次变异复验的幻影读数，教训值得单列**：还原源文件后 `test_migrations.py` 仍报 2 条红，报错里的
  `status ENUM('pending','running','succeeded','failed','rejected','canceled')` 是**被缓存的旧类定义**
  ——`shutil.move` 换回了 `.py`，但 `__pycache__` 里的 `.pyc` 时间戳没失效。清 `find src tests -name
  __pycache__ -prune -exec rm -rf {} +` 后读数才对得上。结论：**变异复验必须在 clean cache 下做**，
  否则「红」与「绿」两个方向都可能是假的。同一批里还有一次假红：变异锚点写成 `'    FAILED = "failed"\n'`，
  命中的是另一个枚举类（`document_version.status` 一族也有 rejected），报「缺 2 条 / 多 2 条」——
  锚点必须限定在目标类内部（改成按 `class JobStatus(StrValueEnum):` 整段替换）。
- **永久标记的门禁是仓库级的，靠 `pkgutil` 全量导入撑开**（155 个模块无副作用可导入，实测）：
  `__subclasses__()` 只看得见已导入的类，手工清单会让「新写一个错误类没加进测试」静默通过。两发变异
  各 `2 failed, 14 passed`（闭合集合 + 逐类点名同时红）：把 `is_permanent = True` 挂到 `ConflictError`
  基类；以及把 `services/storage/s3.py:ObjectNotFoundError` 改挂永久族——**后者本文件没导入它**，
  仍然红，这就是「仓库级而非清单级」的兑现证据。
- 七发 `abandon` / 分诊变异，每发只改一处、全部命中预期用例：抄上 `attempts >= max_attempts` 闸门 →
  `test_abandon_lands_the_rejected_terminal_state`；写 `run_after` → `test_abandon_never_schedules_a_next_run`；
  按 `isinstance(exc, AppError)` 判死 → `test_run_once_still_requeues_on_a_retryable_app_error`；
  不校验持有者 → `test_a_non_holder_cannot_abandon`；清空租约列 →
  `test_the_lease_columns_stay_on_a_rejected_row_as_forensics`；不写 `finished_at` / 不落 `last_error` →
  同样红在 `test_abandon_lands_the_rejected_terminal_state`。**最后三条塌在同一条用例上**：那条一次断
  三个字段，红话只说「终态形状不对」而不说哪个字段——够用（都是同一族事实），但没做到「一字段一条红」，
  要更细的排查方向得把它拆成三条，记在这里而不是悄悄收下。
- **一处口径是写完后自查改掉的**：初稿断言 `abandon` 把 `run_after` 清成 NULL，与既有 `fail` 落终态
  「保留上次退避历史值」（`test_the_attempt_cap_boundary_is_a_pair`）冲突，等于偷偷开第三种清理策略。
  改成「**不新写也不清**」并写成双向用例（NULL 的行判死后仍 NULL；带旧值的行判死后旧值仍在），理由同时
  进 `settle.abandon` docstring 与 `rules/workers.md`。
- 事务配额表没动：`settle.py` 仍是 `(0, 0)`，所以 `abandon` 只能 `flush`，提交点照旧只有
  `runner.run_once` 两处。`tests/test_workers_claim.py` 里那两个显式状态列表是**手工**补 `REJECTED`
  的（结算族负命题不能用 `list(JobStatus)` 展开，否则 `RUNNING` 会把自己带进来，把正命题写成自相矛盾
  的负命题）；而 `test_renew_only_works_on_a_running_row` 用 `list(JobStatus)`，新值**自动**进负命题——
  两种形状相反是刻意的，各自注释里写了理由。
- `handlers.py` 那条记账**销账**（「409 一族今天照烧 `max_attempts`」），改写为「判死通道已在，但这两个
  handler 基本不走它」——它们抛的 409 是自愈合投影（等 `dispatch_acl_change` 补行），判死会把抖动变成工单。
- 语句覆盖率 TOTAL **99%**（12219 条，missed 仍是 89；新增 30 条语句零 miss）。本步碰到的源文件逐个
  100%：`workers/{settle,runner,handlers,__init__}.py`。`tests/test_health.py -q` 那次报 **7 warnings**，
  比 `-q` 全量的 2 条多——查了归属：全是 `ResourceWarning: unclosed database`（readiness 探针留的连接），
  **stash 到 HEAD 跑同一条命令仍报 7**，所以不是本步引入，是步 E 那批的既有尾巴（记下来是因为它只在
  带 `--cov` 时浮出来，容易被读成「这次改动搞出来的」）。

## 步 G 的读数（2026-12-12）

- 基线从 4705 抬到 **`4751 passed / 4 skipped / 0 failed`**，新增 46 条全在一个新文件
  `tests/test_workers_parse.py`（源文件数没变：`make type` 仍报 156 个）。
  `ruff check` / `ruff format --check`（330 files）/ `mypy` 全绿。
  `workers/handlers.py` 146 条语句 **100%**，TOTAL 仍是 **99% / missed 89**——与步 F 同一数，
  即新增语句零 miss 也没让既有尾巴变长（missed 那 89 条的归属清单未变）。
  时长记两个数：全量带 `--cov` **254s**，不带 **180s**（步 F 那批记的是带 cov 的 105s）。
  46 条新用例单独跑是 14.9s（约 0.32s/条，每条都要建一个文件 SQLite 库再 `create_all`）——
  **剩下那几十秒没归因**，本次跑之前还清过 `__pycache__`，所以这里不主张「时长没有回归」，
  只主张「4751 全绿」。步 H 若再涨一批同型用例，先回头看那个 `engine` 夹具能不能按模块共享。
- 按 TDD 走，RED 帧只有一种红：`ImportError: cannot import name 'build_parse_handler' from
  'kb.workers.handlers'`——整文件 collect 期就死，46 条一条没跑。这条记在这儿是因为它是
  「用例先于实现」的**存在证明**：三族用例里有两族的锚点（SET 列名名单、回读的两条 `reason`）
  只能从「我要断什么」倒推出来，先看实现就会照着实现的漏网形状写断言。
- **11 发变异全部被杀，零存活**（clean `__pycache__` 下逐发单点改 `handlers.py` 跑那 46 条；
  口径与逐发红话见 `.claude/rules/workers.md` 末节）：摘 status 谓词 1 红、摘 tenant 谓词 1 红、
  两条摘要互换 19 红、窄读去 `cast` 1 红、摘入口判定 3 红、`.values` 顺手推 status 20 红、
  摘回读两条否决 2 红、位置列只判 None 6 红、摘重解析痕 2 红、少写 `ir_bucket` 4 红、
  判档挪到读字节之后 5 红。**「窄读去 cast」那一发的红话正是
  `sqlalchemy/sql/sqltypes.py:1895: LookupError`**——规矩 11 在这一跳是承重的，不是装饰。
- **两处红话不够细，记下来而不是悄悄收下**：(a)「少写 `ir_bucket`」同时让桶名注入与摘要对账的
  三条跟着红——那几族其实都从「桶名与指纹自洽」这一个前提推，一发变异炸四条；(b)「摘掉两条回读
  否决」是一发改两个 `if`，各杀一条用例，但没有分别证「只摘其中一条」也红（两条各有独立用例，
  归属清楚，代价是能接受）。
- **一条口径是写完后自查改掉的**：初稿在 `_write_ir_columns` 的 docstring 里给 `type_coerce` 编了
  一句理由——「`cast` 在 MySQL 上会把列本身转成 CHAR 从而绕开索引」。这不是定案原文，是我造的。
  定案出处 `indexing/chunks.py:_require_readable_enums`：「要的是『别套 Enum 结果处理器』，不是
  『让数据库做一次类型转换』。后者在两种方言上是两串不同的 SQL。」已按原文改写，并把
  「SET 实际是八列（`updated_at` 由 `onupdate` 带入）」这条补进去——测试按名单认这八个，
  不写清就会有下一个人把它当「多写了一列」修掉。
- **并发那一维只用了两个诚实的杠杆**：谓词挡覆盖断的是**语句形状**（WHERE 里有状态列、` IN (`、
  `tenant_id`，绑定参数里出现入口集那几档）；两条回读否决靠 `moved_under_the_write` 在**同一连接、
  同一事务**里把行改成别的样子，注入点在 UPDATE 与回读之间——**窗口是真的，来源不是**。
  SQLite 的库级写锁让「第二条连接在 handler 跑期间提交」结构上跑不起来（实测等满 busy timeout 报
  `database is locked`，同上面心跳那一段的结论），所以这两条不许读成「并发已验」。
- 测试侧的五个坑（都会伪装成实现的 bug）：(1) 锚点 `statement.lstrip().upper().startswith(
  "UPDATE document_version")` 自相矛盾——`upper()` 之后比小写，永远不命中，红话是「期望恰有一条，
  实得 0」，因为断言里带了数量所以是红而不是假绿；(2) `"status IN" in statement` 不成立，
  `type_coerce` 渲染成 `CAST(status AS VARCHAR) IN (...)`，改断 WHERE 的三个成分而不是字面串；
  (3) SET 里冒出 `updated_at`，是 `TimestampMixin.onupdate`，单列成 `_AUTO_SET` 而不是把它并入
  七列名单（并进去就让「顺手多写一列」这个变异与它分不清）；(4) 重放用例算成 `4 == (2+1)`——
  一次跑本来就发 get + put，断言要写「put 次数 = puts+1 且零 delete」而不是总调用数；
  (5) 想让桩件在读取期抛错时我直接改了它的私有属性 `_fetch_error`，无先例且不诚实，改成构造期
  `fetch_error=` 注入缝（同 `test_storage_rustfs.py` 与 `_StubStorage` 既有形状）。
- **一处类型系统的事实**：`_read_raw_slot` 原先「过名单循环判 None」，mypy 报
  `int(row[2]) has incompatible type "int | None"`——循环里的守卫收窄不了 `row[i]`。改成逐列调用
  一个 PEP 695 泛型 helper `_require_present[T]`。两发 ruff 提示值得记：模块级 `TypeVar` 被判
  UP047（本仓 target py313），改成语法后又判 UP049「类型参数不许下划线前缀」——先例见
  `evaluation/metrics.py` 的 `Key`，同一个坑两条规则。
- `handlers.py` 涨到 695 行（house 建议 200–400，上限 800），`tests/test_workers_parse.py` 1155 行
  （既有 `test_workers_handlers.py` 1440 行，同量级）。**下一个 handler 落地时该拆**，拆缝已写进
  `rules/workers.md`；今天不拆是因为 `_require_id` / `_resolve_document` 两个共享件与事务配额表
  都按这个文件名钉着。

## 步 H 的读数（2026-12-12）

- 基线 **`4802 passed / 4 skipped / 0 failed`**，比步 G 记的 4751 多 51 条，分两段：工作区里先压了
  **+3**（下面那条「两处不属于步表的收口」），本步再 **+48**，全在一个新文件
  `tests/test_workers_chunk.py`（1353 行）。源文件数从 156 抬到 **160**（`make type` 报的数）——
  净增四个 `workers/hop_*.py` 而 `handlers.py` 本身不算新文件。`ruff check` / `ruff format`
  `ruff format` 扫 311 files（本步内两次共重排 2 个，末次全部 unchanged）/ `mypy` 160 文件全绿。
- 覆盖：`workers/hop_chunk.py` 82 条语句 **100%**，`workers/handlers.py` 23 条 **100%**，
  TOTAL 仍是 **99%**（12402 条，missed **88**，步 G 记的是 89）。少的那一条**没逐条归因**——
  `handlers.py` 拆成四份后语句总数变了（12219 → 12402），missed 的构成也随之挪动，
  这里只报数，不主张「某条尾巴被本步消掉了」。
- **时长这维出现一处对不上的读数，记下来**：本次全量带 `--cov` **76s**、不带 **63s**，
  而步 G 那节记的是 254s / 180s——同一个仓库同一台机器差三到四倍。唯一能确认的差别是本次**没有**
  清 `__pycache__`（步 G 明写清了）。所以这两个数只能当「本机本次、暖缓存」的读数用，
  **既不能读成性能改善，也不能读成上一轮记错了**。48 条新用例单独跑 6.29s（约 0.13s/条）。
- 步 G 留的那句「步 H 若再涨一批同型用例，先回头看那个 `engine` 夹具能不能按模块共享」——
  **本步没做，判据是实测而非省事**：0.13s/条（上一轮同型批次是 0.32s/条，冷缓存）说明每用例一个
  `tmp_path` 文件库 + `create_all` 没有随文件数放大成瓶颈；提到 conftest 共享会让「同模块用例共用
  一个库」变成默认，而本仓每个用例都要干净的租户 / 文档形状（`PRAGMA foreign_keys=ON` 也是 per-engine）。
  这条按「本轮不做，理由在此」结掉，不是遗留。
- 按 TDD 走（用例先落、实现后落，任务顺序即证据）。但**RED 帧的报错原文没留档**——本段会话被压缩过，
  首跑那屏输出我没有。步 G 那节能贴 `ImportError` 是当场抄下来的，这步抄不了，所以这里只主张
  「用例先于实现」，不主张「RED 只有一种红」。**缺证据就写成缺证据**，不补一句看起来像的。
- **16 发变异：首跑杀 15、存活 1；补断言后 16/16 全杀**（逐发单点改 `hop_chunk.py` 跑那 48 条，
  替换式不唯一即中止而不是静默跳过）：摘 status 谓词 1 红、摘档位回读 1 红、`is_active` 写 True 2 红、
  幂等键 attempt 写死第一轮 2 红、两支否决 reason 合并 1 红、内部自拼 `ChunkConfig()` 2 红、
  摘空计划闸 2 红、空计划顶用 `chunk_unstorable` 的码 2 红、快照计数改常量 1 红、两族留痕共用 reason
  1 红、推档目标改 `READY` 26 红、脏枚举不判 1 红、IR 四列少验 `ir_size_bytes` 1 红、
  留痕改 early-return 1 红、推档 UPDATE 顺手多写 `indexed_at` 1 红。
- **存活那一发是一条等价变异，处置值得单独记**：把 `_queue_embed` 挪到 `_advance_to_indexing` 之前，
  48 条全绿。原因不是用例弱，是**两种排法的提交后终态确实相同**——`runner.run_once` 在 handler 抛出时
  回滚整个 unit of work，那半条 EMBED 行本来就不会活到提交。所以这条不在「并发」排除之列（同事务内的
  先后不需要并发就能观察），补的是**否决支抛出时那一刻**的会话状态：两支否决用例各加一条
  `queued_embed_jobs(...) == []`。加它的理由不是「让变异死」，是它自己站得住——「这一跳没落成就不排
  下一跳」此前只由别处的回滚兜着，现在 handler 自己的顺序也保证它。附带挡到一种真形状：版本行已没了
  还排一个指向它的 EMBED。
- 三道**登记门禁**这次全炸了一遍，且红得对：新增 `ChunkNothingToIndexError` 后 `make test` 首跑
  3 failed——`docs/api.md` 错误码表缺行、`test_core_error_permanence._PERMANENT_BY_NAME` 名单不含它、
  「表里有码但没有可核对的 HTTP/类名列」。这三条正是「加一个错误类而漏写文档」的唯一防线：
  客户端拿到一个文档里没有的码，其行为与**压根没有这个码**逐字相同，所以漏写永远不会被投诉发现。
- 测试侧的六个坑（都会伪装成实现的 bug）：(1) 版本读回名单 `chunk_rows` 不含 `ir_object_key`，
  为它另起窄读 `stored_ir_key`——那张名单同时是「本跳不许碰的列」的对照表，把 IR 列并进去会让它
  说错事；(2) `ingest_job.last_error` 里搜不到 `chunk_nothing_to_index`，因为 `settle` 落的是
  `类名: message detail={...}`，改断类名 + note 码 `no_retrievable_chunks`（后者证明分块层的码
  真活到了账目里）；(3) note 痕一条都不发——`_REASON_NOTES` 里没有测试认的子串「留痕」，两族 reason
  的关键词要**既互斥又各自可 grep**，这条是文案改动打红结构断言的正例；(4) `Row.tuple()` 报
  `SADeprecationWarning`（全仓只有本文件在用），直接解包即可；(5) 一条断言写成恒真式
  （`A != x or A == y`），跑绿了而什么都没断——整条重写成 monkeypatch 版，这类只有 review 能抓，
  不会因为「用例数涨了」而暴露；(6) 批量替换脚本第 5 对未命中就 `raise SystemExit`，因为
  `write_text` 排在循环之后，**一个字节都没落盘**——那是侥幸的原子性不是设计，之后改成逐条 Edit。
- 两处**不属于步表**的收口在同一批工作区里：(a) `workers/handlers.py` 按「一跳一份」拆成
  `hop_{parse,embed,acl,chunk}.py`（`handlers.py` 695 → 172 行，正是步 G 末节承诺的那次拆），
  共享件实名 `require_filled` / `require_job_id` / `resolve_document_id` + `EXPECTED_CHUNKS_KEY`；
  (b) `services/indexing/chunks.py` 回填 `chunk_count` 处**信了 rowcount**（违 CLAUDE.md 规矩 12：
  MySQL 报改变数、SQLite 报匹配数），改成回读比数 + 两支不互顶的 reason，配套 +3 条用例。
  (b) 是本步能用「`chunk_count` 是第二条 UPDATE 且恰两条」这条断言的前提——不修它，那条断言断的是
  一个已知会误判的形状。
- 步 M 的**一半提前落在这一批里**了：新建 `.claude/rules/ingest.md`（97 行，含 CHUNK/EMBED 共用
  `INDEXING` 那条有损项「两侧都落了」的新读法）+ CLAUDE.md 的索引行 + README 那段。于是 M 记已交付，
  并新立一行 **M′** 装剩下的那半（步 D 欠的两道上限闸口径回填）。要说清的是**顺序本身没被记进流程**：
  步表 M 行排在最后，口径写在依赖它的代码之前落地，下轮照表施工会找不到它。另两处文档早于代码：
  README 与 CLAUDE.md 的「只装 EMBED / ACL_RECOMPUTE」两句是本轮新写的真话，但 `worker.py:266` 那张
  注册表（267 / 278 两格）一字未动，注册仍属步 K（**步 K 已于同日落地**，见下「步 K 的读数」）。

## 步 I 的读数（2026-12-13）

- 基线 **`4872 passed / 4 skipped / 0 failed`**（带 `--cov=src/kb` 全量 68s；skip 仍只那三条
  `RUN_INTEGRATION` 门控），比步 H 记的 4802 净增 **70** 条：`tests/test_ingest_activation.py` 48 +
  `tests/test_workers_index.py` 21 + `tests/test_mainline_lite.py` 1。`make lint` / `make fmt`
  （末次全部 unchanged）/ `make type` 干净。
- 覆盖：`services/ingest` 整包 **307 条语句 0 未命中 = 100%**（`--cov=kb.services.ingest`，
  **按包名**——`activation.py` 91/0、`errors.py` 6/0、`__init__.py` 7/0 三行都在这张表里），
  `workers/hop_index.py` 35/0 **100%**。全仓 TOTAL 仍是 **99%**（12536 条，missed **150**；
  步 H 记的是 12402 / 88）。**missed 涨了 62 条没逐条归因**：本步新增的两个文件是 0 未命中，
  涨的那一半只可能来自别处（候选是本批被改的 docstring 让语句行号重排），按规矩 24 只报数不指因。
- **18 发单点变异：首跑 16 杀 / 1 存活 / 1 假杀；两处修好后复跑 18/18 全杀，末次「存活: 无」**
  （逐发单点改 `activation.py` / `hop_index.py` 后跑 `tests/test_ingest_activation.py` +
  `tests/test_workers_index.py`，脚本 `/tmp/mut_index.py` 未入库，替换式不唯一或未命中即 `sys.exit`
  而不是静默跳过）。两发的处置要记，第二条比第一条更成问题：
  - **M15（指针那条 UPDATE 顺手多写 `status`）首跑 68 条全绿存活**，补
    `test_the_pointer_update_touches_no_other_document_column` 才杀（用例数因此从 68 涨到 69）。
    根因不是用例弱，是 `DocumentStatus` **没有对应的成员**，SQLite 上静默落一个枚举外的值而本机全绿——
    「窄读 + `cast`」那条口径（规矩 11）护住的是**读**侧，写侧的枚举越界在替身上根本没有形状。
    真 MySQL 8.4 上同一发是数据截断（1265）而非静默入库，**没量过**。
  - **M11（两族留痕共用一句话）首跑是「假杀」**：脚本打出 `KILLED  … ['1 error in 0.53s']`，
    因为它的判据是 `"1 failed" in stdout or returncode != 0`——**导入期 `NameError` 的退码是 2，
    被当成了命中**。成因是替换式把 `_REASON_REPLAY = _REASON_ROLLBACK` 排到了被引用常量之前。
    变异造成语法/导入炸**不能算杀**（那一条用例根本没跑）。改成语义替换（把 repl 的字面串换成
    rollback 那一句）后由 `test_the_three_trace_keywords_are_mutually_exclusive` 真红杀掉。
    **下一轮的脚本要把 `returncode != 0` 拆成「有 failed」与「collect error」两类**，否则这一族仍会假杀。
- 三道登记门禁各红一次，且是**当场取证**（今天在同一份工作区上重放，逐发红话）：
  - `docs/api.md` 漏那一行 → `test_the_documented_status_and_class_match_the_declaration` 红在
    `assert not ['active_version_conflict']`（:510 那条「漏登记」断言）。
  - `tests/test_core_error_permanence.py` 的 `_PERMANENT_BY_NAME` 漏那个类名 →
    `test_the_permanent_family_is_exactly_the_declared_membership` 红在
    `Extra items in the left set: 'ActiveVersionConflictError'`（:93），闭合集合按名字点名。
  - 把表里的 409 与类名改成别的声明的值 → 同一条用例红在 `assert 422 == 409`，红话把两侧实际值都打出来
    （`_DeclaredError(cls='ActiveVersionConflictError', status=409, ...)`）。**这是「码不许互相顶替」
    在文档面上的执行**：顶一个已存在的类名不会让门禁放过，因为它比的是声明处的真值。
  三发均已还原（`md5` 对拍过备份文件），还原后复跑全绿。
- 一条 Lite 端到端（`tests/test_mainline_lite.py::test_activating_a_version_is_what_makes_the_index_citable`）：
  真排队 → 真领取 → 真 handler 之后 MySQL 两列变了、**索引行逐字节不变**、同事务排出的那条
  ACL_RECOMPUTE 被领到并判 `ALREADY_CURRENT`、引用闸从「全部 `VERSION_INACTIVE` 摘掉」翻成「本版可引」。
  没走 `_ask` / ChatStub：`rerank_top_n` 截断叠上 Lite 的同分让「哪个版本活下来」不确定，所以复用同一次
  召回的 `hits` 直接调 `load_citations`——两次输入完全相同，只有 MySQL 变。
- **本步在文档面上炸出的四处假话**（都不是代码问题，是叙述过期，逐条已改）：
  (a) `docs/progress.md` 的 J 行「INDEX handler 接 `vectorize` 并落 READY / `indexed_at`」被
  `vectorize.py:_settle` 证伪——那两列 EMBED 早就写了，INDEX 缺的是 activation，J 行作废；
  (b) `docs/api.md` 把 `dispatch_acl_change` 的首个调用方归给「授权写端（`acl_grant`）」，本步落地后
  是 `hop_index.py`；(c) 我自己写进 `workers/handlers.py` 的「五个 hop 都没注册」是**新造的假话**，
  读 `processes/worker.py:build_handlers` 才纠正成「三份未注册（EMBED / ACL_RECOMPUTE 已装）」——
  **注册数与 handler 数是两个数**，这个混淆已散到 CLAUDE.md / README / 三份 rules，全部一起改；
  (d) `tests/test_api_docs.py` 的 docstring 还写着 2026-12-11 的「import 图里只见 15 / 33」，
  而门禁侧的 AST 数已涨到 37。
  收尾复扫（按「零生产调用方 / 都没注册 / 两个 handler」这类**计数句**全仓 grep）又抓到四处，
  其中前两条是本轮自己写进去的：(e) `activation.py` 口径 1 原写「`materialize_document_acl`
  零生产调用方」——不成立，`workers/hop_acl.py:85` 一直在调它，而 ACL_RECOMPUTE 是**已注册**的那两格
  之一；主体集为空的真成因是「没人派发那条 job」，改写完顺带把这条链的断点指对；
  (f) `dispatch.py` 同一句「真实边界因此更窄也更可守：」被脚本替换重复了一次（脚本按整段替换，
  新旧文本都含该句）；(g) `hop_parse.py` 的「四条硬口径与另两个 handler 完全相同」→ 另四份
  （五份 hop 之后这句话的基数变了，而它不在任何用例里）；(h) README 的「四个未领 kind 的注册」
  收成「三个的注册 + `REINDEX_ALL` 的 handler」——四个 kind 里有一个压根没有 handler，
  混在一起说会让人以为步 K 只是加四行字典项。
- 顺带把一个**长期只被断言、没被量过**的说法量了：`_declared_errors()` 与 `__subclasses__()` 的差
  （「盲区」）。临时插件（`/tmp/probe_subclasses.py`，`pytest_sessionfinish` 里对拍，未入库）在同一份
  门禁文件上按两种测试选择各跑一次：**只跑 `tests/test_api_docs.py` → AST 37 / 可见 29 / 盲区 8**
  （`chunk_*` 四条、`tool_*` 两条、`vector_write_state`、`generation_unavailable`）；**带上
  `tests/test_core_error_permanence.py`（它按 `pkgutil` 全量导入）→ 37 / 37 / 盲区 0**。
  所以「盲区有多大」不是代码属性而是**测试选择属性**——这条已写进 `docs/api.md` 的门禁段与
  `tests/test_api_docs.py` 的 docstring，替掉那个随挂载变化的旧数。本步的新码恰好落在可见侧
  （`kb.main` 一路 import 到 `services/ingest/errors.py`），**它没漏是运气不是设计**，步 H 那个
  `chunk_nothing_to_index` 在盲区侧。

## 四处口径归口（2026-12-13，零代码改动）

四段补写，代码早就在仓库里、口径此前只活在 docstring 或压根没写。单独成一个提交是为了让
「本轮改了哪些行为」与「本轮补写了哪些事实」在 `git log` 里分得开——前者要跑门禁，后者不改变行为，
混在一起会让审查者按代码改动去找并不存在的 diff。

- **`rules/acl.md` 新增「PII 只落摘要」**（`core/crypto.py`，已提交代码）：`user` 表靠
  `phone_digest` / `email_digest`（带 pepper 的 HMAC-SHA256）做等值匹配、靠 `phone_last4` 展示；
  pepper 空白即 `RuntimeError`，**绝不退化成无密钥哈希**（退化会让不同部署的摘要互相可比）。
  两条量具在 `tests/test_db_identity.py`（归一化与缺 pepper 各一条 + 一条「模型里不许出现明文
  `phone` 属性」的 `hasattr` 断言）。范围要写清：**今天零生产调用方**，这是 P7 的前置件不是已接线的
  通路；`PII_HASH_PEPPER` 不住在 `Settings` 里，因此不走 `make env-example` 的模板面——P7 落同步时
  要一并决定这一项，否则现场会自拼 `os.environ` 绕开构造期校验。
- **`rules/migrations.md` 新增「约束名只由 `db/base.py` 的 `NAMING_CONVENTION` 推」**：五条模板的
  存在理由是 downgrade 要按名字 drop，未声明的名字由 MySQL 现编、换建表顺序就对不上。钉住它的是
  `tests/test_migrations.py::test_ring_foreign_key_is_restored_after_create_table`（按字面名
  `fk_document_current_version`）。附带两条实测坑：模板只取 `column_0_name`，**多列唯一约束必须显式
  `name=`**（漏写不报错，只拿到只反映首列的名字，而双流对拍两侧读同一个 metadata、看不出差异）；
  `Base` 住在 `db/base.py`，**先 import `kb.db.models` 才有表注册**，直接读 `Base.metadata` 得到空
  metadata（2026-12-12 写清点脚本时踩到，据此写的对拍会「零张表也全绿」）。
- **`rules/http-entry.md` 两处**：(a) `core/logging.py:LOG_JSON_RENDERER` 是全仓**唯一**渲染器实例，
  `core/observability.py` 的事件链共用它而不是自拼 `JSONRenderer(ensure_ascii=False)`——`ensure_ascii`
  决定中文正文打成原样还是 `\uXXXX`，也就是同一条 grep 在两条链上能不能命中，分两处写早晚分叉，且
  分叉的表现是「采集侧查不到」而没人怀疑渲染参数。(b) 「21 张表只有 4 张有 ORM writer」这句更新为
  **6**（受理层新增 `document` + `document_version`），并记下清点时的假阳性：`services/parsing/docx.py`
  里的 `Document(` 是 python-docx 的类，不是 ORM 构造点。
- **`rules/environment.md` 修的是本文件自己上一条口径**：原先写「`--cov` 按模块名会**炸**」，实测
  还有更坏的一种——**不炸但报出错的数**（`--cov=kb.workers.hop_chunk` 报 44%、缺失区间正好是函数体，
  而那 48 条用例全绿；换包名 `--cov=kb.workers` 或路径 `src/kb` 都是 100%）。判据因此从「别按模块名」
  收紧为「按包或按路径，别按叶子模块名」。**机制未定案**：三种写法指向同一个 `__file__`，为何只有
  叶子名把函数体算成未执行我没查（候选是 coverage 的文件匹配与 tracer 的键不一致），按规矩 24 只写
  可观察、不写成结论。

## 写这批用例时炸到的三个测试侧的坑

记下来是因为它们都会**伪装成实现的 bug**，而实际动的是测试自己的代码：

1. **脏值用例的 `expire_all()` 之后读 `ctx.kb.id`**：为读主键触发整行重载，撞的正是被测代码
   要绕开的那道枚举行加载期炸点——于是「脏值不该变成 500」这条断言，会在**测试自己的辅助
   代码**里抛 `LookupError`。修法是夹具构造期就把 id 取成标量。
2. **autoflush 让「按 flush 次数选锚点」不成立**：任何 `execute(select(...))` 之前 SQLAlchemy
   都会调一次 `flush(objects=None)`，所以「第 2 次 flush」发生在 `store_raw` **之前**。锚点必须
   绑在可观测事件上（这里改成「`store_raw` 返回后的第一次 flush」，并配 `put_object == 1` 作
   正对照）。
3. **`SourceFormat` 不在 `db/models/enums.py`**：它在 `services/parsing/ir.py`。枚举列的枚举
   成员与领域枚举值对象分处两层，导入时不能想当然。

## 步 K 的读数（2026-12-13）

一句话：注册表从两格到五格，三条排点补齐，导入链第一次在**生产装配**下从上传的字节跑到引用闸放行。
全部只到替身级——真 MySQL / 真 RustFS / 真 Milvus 服务端上仍是零读数。

### 交付面（文件级）

- 排点三条：`workers/hop_embed.py` 新增 `_queue_index`（结算成功之后、留痕之前）、
  `workers/hop_parse.py` 新增 `_queue_chunk`（写 IR 七列之后）、`services/ingest/intake.py` 与 PARSE
  同事务 `dispatch_acl_change(DOCUMENT_LEVEL_CHANGED, batch="intake:{version_id}")`。第三条是实施中
  新发现的缺口（`docs/progress.md` 的步 K 定义明写「补上排 CHUNK / INDEX 的那几行」，计划一度把
  CHUNK 那一行当成步 H 已落）——少了它整条链在 EMBED 那一跳 409 退避到烧满 `max_attempts`。
- 注册表：`processes/worker.py:build_handlers` 新增 keyword-only 的 `store` / `bucket`
  （`bucket` 取 `Connections.store_bucket`，**不是** `settings.s3_bucket`），`main()` 传
  `conns.store_client` / `conns.store_bucket`——这两个字段自步 D 起零读者，等的就是这一步。
- 新用例：`tests/test_job_chain_closed.py`（599 行 / 12 条，链路闭合守卫）+
  `tests/test_mainline_lite.py` 追加一条**以生产注册表为被测对象**的全链。

### 门禁与基线

- `uv run pytest -q`：**4908 passed / 4 skipped / 2 warnings，58.87s**。步 I 基线 4872 passed /
  4 skipped ⇒ 本步**净增 36 条**。skip 仍是那三条门控（`tests/server_gate.py:52` 两条 +
  `test_storage_rustfs.py` + `test_workers_claim_mysql.py`），无新增 skip——规矩 24，看 passed 数。
- `make lint` All checks passed；`make fmt` 重排 1 个文件（本轮新写的守卫）后 `ruff check --fix` 全绿；
  `make type` Success, no issues found in 163 source files。
- 覆盖率按**包名**量（`--cov=kb.services.ingest --cov=kb.workers --cov=kb.processes`）：
  TOTAL 1509 stmt / 2 miss = **99%**。改动面逐文件：`intake.py`、`hop_embed.py`、`hop_parse.py`、
  `dispatch.py` 各 **100%**；`worker.py` 99% 的唯一缺口是文件末尾 `if __name__ == "__main__"` 里那句
  `raise SystemExit(main())`（`git show HEAD` 可查，步 I 之前就在），`queue.py` 99% 缺的是
  `if job in session:` 的假支，本步未碰那个文件。

### 守卫用例的自检注入（当日五次，2026-12-13 本机，`uv run pytest tests/test_job_chain_closed.py -q`）

守卫不自检就只是装饰。逐支注入的结果：

| 注入 | 结果 | 红在哪 |
|---|---|---|
| 删 `hop_parse` 的 `_queue_chunk(...)` 调用行、**留着函数定义** | 3 failed / 9 passed | `test_every_registered_kind_has_a_producer`、表对拍、`test_no_enqueue_site_hangs_off_the_call_graph` |
| 注掉注册表的 `JobKind.INDEX` 一格 | 5 failed / 7 passed | 上面三支 + `test_every_job_kind_is_either_registered_or_exempt` + `test_the_probe_actually_reads_the_tree` |
| `_queue_index` 的 `kind=JobKind.INDEX` 串成 `CHUNK` | 2 failed / 10 passed | 表对拍的报话正是「chunk 的排点文件集与表不符：实测 [hop_embed, hop_parse] vs 表 [hop_parse]」 |
| 造一处非字面量排点（`kind` 取变量 + 在 `accept_upload` 里塞个 `_ghost`） | 3 failed / 9 passed | 含 `test_the_only_non_literal_enqueue_is_in_dispatch` |
| 把探针根集从「调用图可达」放宽成「整个模块」 | **7 条全绿** | 这一支不是红，是**反证**：根集收窄才让第一支（定义了却没人调）有形状可红 |

「注掉一格注册」另测了两个面（分文件跑）：`tests/test_process_worker.py` 8 failed / 42 passed
（`EXPECTED_UNCLAIMED` 与注册表键集两组），`tests/test_mainline_lite.py` 1 failed——红在入口那句
`set(handlers) == 五格`，而不是红在链路里。**UNCLAIMED 与守卫双红**这件事是被量出来的，不是推的。

### Lite 全链一条的实测读数

`tests/test_mainline_lite.py::test_the_registered_chain_carries_uploaded_bytes_to_a_citable_version`。
入口 `accept_upload`，装配只顶掉 `BailianEmbedder` 与 `embedding_spec_from_settings` 两处上游，
handler 表来自 `processes/worker.py:build_handlers` 本体，六轮 `run_once`：

| 轮 | 领到的 kind | 版本档位 |
|---|---|---|
| 1 | PARSE | parsing |
| 2 | ACL_RECOMPUTE | parsing |
| 3 | CHUNK | indexing |
| 4 | EMBED | ready |
| 5 | INDEX | ready |
| 6 | ACL_RECOMPUTE | ready |

- **第二轮是 ACL 而不是 CHUNK**：受理同事务排的 ACL 那条 id 比 PARSE 大，PARSE 自己排的 CHUNK id
  又比 ACL 大，而领取谓词是 `(run_after ASC, id ASC)`（`workers/claim.py:172`）。这句话此前只写在
  `.claude/rules/ingest.md` 里，今天是第一次被跑出来。
- 留痕恰一条，`outcome=nothing_indexed`（第二轮那跳 ACL 跑在 EMBED 之前，索引里一行都没有）——
  **它是预期而不是噪声**，所以断言写的是「只有这一条且 reason 是那一族」，不是「零 drift」。
- 账本：`embed_batch` 2 条 == `embed_log`（实测 6 块 / `BATCH_SIZE=3` ⇒ `['embed:3', 'embed:3']`）；
  `acl_sync` 恰 2 条（受理派发那条空索引，激活派发那条已对齐、幂等空转）。注册表不接 `sinks`
  这两串都是零。
- 落点：`DocumentVersion.is_active=True` 且 `document.current_version_id` 指向本版；索引行的
  `is_active` 与主体集都非空；作者召得回；`load_citations` 的 `dropped` 为空——步 I 之前这一格
  永远停在 `VERSION_INACTIVE`。
- 两处**刻意保留的不一致**才是这条用例有用的原因：Lite 集合按 `DIM=4` 建，而
  `Settings._validate_embedding_dim` 只收 {256, …, 2560}。注册表若绕开 `spec` 去重读
  `settings.embedding_*`，EMBED 会在烧第一颗 embedding 之前以 `ValidationError` 死掉
  （`vectorize.py` 口径 2），红落在本用例而不是 `test_process_worker.py` 的 kwargs 表上。
- 一条不显然的实测：**drift 那个 sink 绑的是 `worker.logger` 模块级全局，不是注入的 `event_logger`**，
  所以收全链的 drift 要顶两处（`monkeypatch.setattr(worker, "logger", ledger)` 与
  `build_sinks(event_logger=...)`）。首版只顶了注入那处，drift 全落进真 logger，表现是「断言那唯一
  一条 drift」拿到空表。`core/logging.py` 是 `PrintLoggerFactory`，caplog 在本仓恒空。

### 变异复验（13 发，0 存活）

脚本 `/tmp/mutate_k.py`（一次性，未入库）。判据按上一轮记的债拆成两类：**`N failed` 才算杀掉，
`collect/import error` 单独记**——步 I 的 M11 就是把退码 2 当成了命中。每发跑完 md5 对拍还原。

| 发 | 改动面 | 红数 | 抓到它的用例 |
|---|---|---|---|
| M01 | INDEX 键的轮次段写死第一轮 | 1 | `test_the_activation_key_follows_the_attempt_count` |
| M02 | 排点挪到 `vectorize_version` 之前 | 4 | 含 `test_a_refused_vector_write_queues_no_index_job` |
| M03 | 排出的 INDEX 带上块数快照 | 1 | `test_the_queued_activation_job_carries_no_snapshot` |
| M04 | 受理的派发挪出 `try:`（补偿边界失效） | 15 | 含 `test_a_dispatch_failure_after_the_object_lands_removes_the_object` |
| M05 | `batch` 换成不可复算的随机串 | 2 | `test_the_batch_segment_is_the_version_id_not_a_random_token` |
| M06 | 注册表的 `bucket` 改取 `settings.s3_bucket` | 1 | `test_the_bucket_handed_to_parse_is_the_connection_bucket_not_the_setting` |
| M07 | 注册表少给一格 | 13 | 守卫 5 + 进程入口 8 + Lite 1 |
| M08 | INDEX 的幂等键串到 CHUNK 档 | 3 | 含全链那条——串档在链路层面也可见 |
| M09 | 豁免集吃进「注册 ⇒ 有生产者」那一向 | 2 | `test_every_job_kind_is_either_registered_or_exempt`、`test_the_exempted_kinds_are_fully_unwired` |
| M10 | 受理派发改用 `VERSION_ACTIVATED` | 2 | `test_intake_queues_the_content_hop_and_the_principal_hop` 一族 |
| M11 | 删掉 PARSE 的排点 | 7 | PARSE 6 + Lite 全链 1（守卫另红 3） |
| M12 | PARSE 排点挪到写 IR 七列之前 | 3 | `test_the_chunk_hop_is_queued_after_the_ir_columns_land`、`test_a_refused_write_back_queues_no_chunk_job` |
| M13 | 受理干脆不派发主体集（回到只排 PARSE） | 17 | intake 10 + API 4 + Lite 1 + **守卫 2** |

M13 里守卫那一红是意外之得：`test_the_dispatch_call_sites_are_exactly_two` 把派发调用点钉成
「恰好两处、逐文件具名」，所以删掉受理那一发不只让 `counts()` 红，链路口径那一层也红。

**没有门禁盯着的一处**：`docs/api.md` 那句「受理成功提交的是四行」是散文，不在
`tests/test_api_docs.py` 的对拍面里（它比的是运行时路由树、依赖树、响应键集、状态码、AST 错误码），
所以 `make test` 全绿**不代表**那句话与代码一致——它是人审项。本步的措辞是从
`test_ingest_intake.py` 与 `test_api_documents.py` 的 `counts()` 反推的，两处都是真跑出来的数。
**步 L 给这句话补了真库计数**（`test_mainline_stack_server.py` 在真 MySQL 8.4 上回读受理落下的
`document` + `document_version` + 两条 `ingest_job`，共四行），但**门禁属性一字未改**：对拍的还是
只有 SQLite 那两处 `counts()`，真库那条受四样前置门控、默认 skip。「人审项」没有变成「门禁项」。

### 上线前动作（本步新立，属运维不属代码）

`make worker` 一启动就会吃历史 pending：注册表两格时，`eval_seed` 灌下的与隔离栈残留的
PARSE / CHUNK / INDEX 行只是在库里烂掉，五格之后它们可领，且 PARSE / CHUNK 会真去对象存储取原件。
**跑之前先清点 `ingest_job`**（按 `kind` + `status` 数一遍 pending）。入口刻意不提供「只跑某一类
kind」的旗标——那会让 `claim_next_jobs` 的谓词变成第二个真值源，理由写在
`src/kb/processes/worker.py` 的模块 docstring 里。

## 步 L 的读数（2026-12-13）

这一节把上面攒的六条「属步 L」的欠账逐条换成读数。读之前先看**范围裁决**，否则会把「没跑」读成
「跑了没量」：

- **A 族 = 整链真跑 + 读数，B 族整族排除**（用户拍板，不再讨论）：两个常驻 worker 并跑、PARSE/CHUNK
  真并发、租约易主 + 心跳、并发上传去重竞态、multipart 并发开销——下面「本轮仍未验证的」里这三条
  并发欠账因此**原样留着**，只标注归属。
- **真 Milvus standalone 进本步**，EMBED 用**真百炼 embedding**（不 stub），链路终点是
  `load_citations`：重排与生成模型都不烧，所以召回结果上 `degraded` 恒含 `RERANK_UNAVAILABLE`
  （见下面 L1 那条断言的取舍）。
- 交付形状两件都做：门控 pytest 用例 + 本节读数。另加一次**不进用例**的一次性真进程跑（L1b），
  因为「常驻 worker 的启动/退出账」与「真 standalone 下的 readiness 毫秒」在生产进程里才有读数。

### L0 起栈：两个 make 目标，四件真依赖第一次同场

`make up-local-stack` / `make down-local-stack`，两个 compose project（`<prefix>` 跑
`docker-compose.yml` + mirror override，`<prefix>-srv` 跑 `docker/milvus.yml`），**不是**合并编排。
六个容器全 `Up (healthy)`：`kbstepl-mysql`(13326) / `kbstepl-redis`(16386) / `kbstepl-rustfs`
(19010 应用桶) / `kbstepl-srv-{etcd,rustfs,standalone-1}`(19530/9091，srv 自己那套 RustFS 在 9002)。
`healthy` 不算依赖能用，各打了一发真探针（MySQL `8.4.13`、新卷 `kb` 库 0 张表、宿主侧 `pymysql`
连得上而应用账号读 `mysql.user` 被拒 1142；RustFS `/health` 200 而 `/` 403、新卷只有 `.rustfs*`
两个内部目录；Milvus `:9091/healthz` 200、`pymilvus.list_collections()` 回空）。
并跑冲突面**不对称**是这一步最贵的读数：端口写死撞了当场 `port is already allocated` 退 125，
网络名写死撞了**只 warn、退 0、容器照建且真挂进别人的网络**——不报错那一种才是隔离栈的隐患。
细节与「最终拆栈炸出的两条」（down 也要插值凭据、down 不透传 `KB_MILVUS_*` 旋钮会留一枚网络）
见 `.claude/rules/environment.md` 的隔离栈一节。

### L3 迁移侧真库复核（独立库 `kb_mig_probe`，用完即弃，已 drop）

- 空库 `alembic upgrade head` 真跑 0001→**0005** → `alembic check` 干净 → `information_schema`
  两口径计数：**22 表 / 262 列**（2026-12-11 那次是 261，差的正是 0004 的
  `qa_message.degraded_codes`），中文列注释往返一致。
- **0005 首稿那句被 8.4.13 推翻**：ENUM 末尾追加连 `ALGORITHM=INSTANT` 都接受（不是「INSTANT 不行」），
  `INPLACE, LOCK=NONE` 同样通过，且 `innodb_tables.table_id` 两种算法都不变（确实没复制表）；
  插到中间则 `INPLACE` 被拒（1846 `Cannot change column type INPLACE`），只有 `COPY` 过而
  table_id 1140 → 1141。**规矩一条不改**（书写序仍是物理契约、仍只许末尾追加），改的是它便宜的程度。
- downgrade 两侧都量了：有 `rejected` 行时 `downgrade 0004` 退 **1265 `Data truncated for column
  'status'`**，失败后版本戳仍停在 0005、那行原样还在（DDL 非事务而 stamp 是 DML，所以「半途降级」
  这条担心不成立）；改回 `failed` 后 `downgrade base` 在**有数据的库**上通过，0004 担心的 1553 没触发。
  0004 的 1364 也按两侧量了（省掉 `degraded_codes` 的裸 INSERT → 1364；补上 → 写入并原样读回），
  判据补一条：**1364 按表内列序报第一个缺默认值的列**。
- 量具自身的坑：判 ALTER 是否重建表不能用 `information_schema.tables.CREATE_TIME`（秒粒度，探针
  落在同一秒时恒得「未变」，把对照组一起洗掉——第一次的量就是这么废掉的），要读
  `innodb_tables.table_id`，而 `kb` 账号读它被拒 1142，得走 root。
- **只改注释，不碰 upgrade/downgrade 的语句**；`tests/test_migrations.py` 离线双流对拍复跑证明
  DDL 没漂。读数回填进 `migrations/versions/0004_*.py`、`0005_*.py` 的 docstring 与
  `.claude/rules/migrations.md`。

### L2 门控泛化（L1 的硬前置）

`tests/server_gate.py:module_gate` 从「只判 `milvus_uri`」泛化成四样前置，走**可选 kwarg** 而不是
新造复合门：`None`（省略）与空串不是一回事——前者说「这项不是本模块的前置」，后者说「这是前置且
没配」。于是两个既有调用点一字不改（`test_consistency_window_server.py` /
`test_index_reconcile_server.py` 仍 2 skipped，理由仍是默认话术），新文件一次把四样判全。
**语义分层钉成了用例**：门控只判「配了没有」，绝不判「连得上没有」——四样全给「明显连不上」的值
仍然放行，import 白名单 == `{__future__, pytest}` 且不碰 `os.environ`。不写死这条，下一次有人嫌
「栈没起却跑出一堆连接错」难看就把探活塞进门控，「栈坏了」会在摘要里长成「这一轮没跑」。
`tests/test_server_gate.py` 32 passed（TDD：改判据前先写，红时 15 failed / 17 passed）。

### L1 真栈读数（`tests/test_mainline_stack_server.py`，三次全绿）

跑法（凭据一次性生成、只进进程环境，全程不读 `.env`）：
`RUN_INTEGRATION=1 MYSQL_PORT=13326 S3_ENDPOINT=127.0.0.1:19010 MILVUS_URI=http://127.0.0.1:19530
uv run pytest tests/test_mainline_stack_server.py -q --no-cov -rs -s` → **4 passed in 10.70s**
（另两次 11.43s / 14.89s）。

1. **库是迁移建的那一套**：`@@version` 8. / 22 表 / 262 列 / `alembic_version` = 0005 /
   `ingest_job.status` 的 `column_type` 逐字钉六值
   `enum('pending','running','succeeded','failed','canceled','rejected')`——**顺序也是契约**。
2. **领取序与档位序，与 Lite 那张表逐字相同**：`parse → acl_recompute → chunk → embed → index →
   acl_recompute`，档位 `parsing / parsing / indexing / ready / ready / ready`。计划里点名「MySQL 的
   autoinc 与真 RPC 可能让交错不同」，量出来是**没变**——这条是风险结案，不是没量。整链墙钟
   1.67~2.24s（**`drain` 只推业务时钟，不含用例里 `session.commit()` 等墙钟**，这个更正已写进
   `.claude/rules/ingest.md`）。
3. **`rejected` 第一次落真库**：两份真上传的坏件（一份只有标题的 `.md` → `chunk_nothing_to_index`；
   一份声明 docx 而内层坏了 → PARSE 永久码），两行回库读回 `status = rejected`、`finished_at` 非空、
   **`run_after IS NULL`**（`abandon` 不推退避）、`attempts = 1`（真值不是占位），空队后再领一轮
   **领不到**、pending = 0。对拍的是 `{(kind, 异常类名, code)}` 集合。
4. **`ir_size_bytes` 三方对齐**：库里 2053 / 真对象 2053 / 纯函数重算 2053 字节。计划里写的「重放一次
   PARSE」做不到——版本已停在 `ready`，PARSE 入口集必然 409——**降级成解析器确定性重算两次**，
   证的东西少了一点（证的是「同一份 IR 两次算出同样字节」，不是「handler 重放幂等」），这条按原话记。
5. **multipart 框架开销 = 请求体 1456 − 正文 1183 = 273 字节**，恒 < 1MiB 余量那条成立。
6. **真 embedding**：11 块 / 批大小 2 ⇒ 真 `embed_batch` 恰好 6 行（`attempt=1`、`waited_ms=0`，
   零重试），声明维度 1024 = 真回向量长度；`POST /v1/documents` 真耗时 18.9~55.1ms。
7. **规矩 13 第一次在链路上（而不是探针里）成立**：索引侧显式 `Strong` 读回 11 行且与 MySQL 是
   **同一批** `chunk_id`，`is_active` 全 True、`principals` 非空、`acl_version > 0`；作者召得回、
   局外人召回空、`acl_dropped = 0`；`load_citations` 一条不摘。
   那条召回断言的取舍写在用例里：`degraded` 断的是**恰等于** `(RERANK_UNAVAILABLE,)` 而不是空集
   （`reranker=None` 是本步的范围决定，规矩 7 要的是它**报得出来**；断成 `()` 会红在一条本来正确的
   行为上，整个不看则是放行静默），用精确等号是为了多出任何一个码都红。
8. **受理侧那条 ACL 必然空转一次**：首发 `acl_sync outcome=nothing_indexed` + WARNING `job_drift`
   （新文档导入的预期形状，不是故障），INDEX 之后那一发才是 `already_current` / `skipped_current=11`。
9. **越界 `kb_id`** 直调受理层（端点侧被 pydantic 挡着，永远量不到）：真 MySQL 上既不是 1406 也不是
   1264，而是 `NotFoundError / 知识库不存在`，`document` 一行没多。
10. **`api/storage.py` 第一次跑在真客户端上**：HTTP 夹具**刻意不注入 `object_storage`**，请求期
    真开真关；真 POST 200 之后同进程里的后续作业仍打得通桶 ⇒ `finally` 里那句 `close_client`
    关的是请求自己那个客户端，没碰 worker 从装配根拿的那一份。**默认路径上它仍是替身级**，
    别把这条读成覆盖率涨了。
11. **一条诚实的返工记录**：`assert status == JobStatus.REJECTED.value` 与
    `assert finished_at is not None` 在一次编辑中被误删，于是那次的「判死支通过」根本没有断
    `rejected` 落进真库的列——内存里的 `settled_as` 证明不了列上写住了。已恢复并写进注释。
    这是「绿的程度取决于断言在不在」的现场，按规矩 24 如实记，不当作无关紧要的返工。

### L1b 真进程跑（不进用例，计划里点名的一次性读数）

同一套栈上真起两个生产进程：`uvicorn`（`create_app` 生产装配）+ `python -m kb.processes.worker
--max-rounds 8`。`factories` 灌一次性 tenant 13 / kb 9 / dept 16 / user 16，真 multipart 上传一份
真 `.md` → `POST /v1/documents` **200 in 124.5ms**（document 13 / version 13 / job 45）→ 真 worker
在**生产集合名 `kb_chunks`** 上建集合并写入 6 行。终态回读：version `ready`、`is_active=1`、
`document.current_version_id=13`、6 chunks、六条 job 全 `succeeded`。

- `worker_starting{heartbeat:false, max_rounds:8}` 与
  `worker_stopped{rounds:8, claimed:6, succeeded:6, failed:0, reclaimed:0, aborted:0,
  stop_reason:"rounds_exhausted"}`——两行账第一次在真栈上出，退码 0，墙钟 13.27s。
- **`## UNCLAIMED JOB KINDS (1) - reindex_all`** 在启动与退出各打印一块，与步 K 的替身级读数一致；
  六个 job kind 里只有 `REINDEX_ALL` 既无 handler 也无生产者，这一行从此长期在场。
- **`/readyz` 在真 standalone 上重量过了**：首访 **63ms**、稳态 **3.4~6.0ms**，响应体逐字仍是
  `{"mysql":"ok","milvus":"absent"}`。P6 第一轮那个 **506.4ms 是 Lite 的数**，不能当成本基线搬走
  ——「大头是每请求新建 Lite 客户端」只对 Lite 成立：真服务端也每请求现开现关（定案 9 不变），
  但那份成本是几次 TCP 握手，不是加载 faiss 与起一个本地进程。同轮 `/healthz` 首访 4.75ms、
  稳态约 0.9ms（不碰依赖，那就是进程自己的信封开销）。`absent` 那一路第一次在真服务端上有读数。
- 跑完做完整清理：删 tenant 13 的全部行、`drop_collection("kb_chunks")`、杀两个进程；复核后
  真库业务表回到 0 行（22 表仍在，库不删）、`list_collections()` 回 `[]`。

### 门禁与基线

- 默认门禁 `uv run pytest -q` → **4925 passed / 5 skipped / 2 warnings in 60.02s**。
  **skip 从 4 变 5 是本轮新文件按 module 级 skip——这是有意的静默**，按规矩 24 逐条点名（`-rs`）：
  `[2] tests/server_gate.py:109`（consistency + reconcile，默认话术）、`[1] tests/server_gate.py:109`
  （整链，自定义 `skip_reason` 把四样前置写全——`skip_reason` 这个参数的第一个调用方）、
  `test_storage_rustfs.py:95` ×1、`test_workers_claim_mysql.py:74` ×1。集合与上一轮无新增。
- `make lint` / `make fmt` / `make type` 全绿（mypy 163 source files）。整链文件默认 skip，故
  **不适用覆盖率主张**（`--cov` 在默认路径上量的是一条跳过的用例）。
- `tests/test_server_gate.py` + `tests/test_api_docs.py` 复跑 46 passed。

### 两次反证（不反证就等于没验门控）

1. 旗标在而 `MILVUS_URI` 空 → **退码 2 + `Interrupted` + 输出里没有 `skipped`**（既有子进程锚点，
   四样前置下重跑仍成立）。
2. 四样配置齐备、**故意停掉 RustFS** → `1 passed, 3 errors`，红话落在 `ensure_bucket` 的
   `ConnectionRefusedError`（**栈坏了就真红**，不是 skip，也不是断言错）。

### teardown 复核

主栈三件（`kb-mysql` / `kb-redis` / `kb-rustfs`）仍 `Up (healthy)`、`biz_km_*` 三枚卷原样、
别的 worktree 那套 `kbrj-*` 三件与 `kbrj_*` 三枚卷一字未动；隔离栈六件容器与六枚卷
（`kbstepl_*` / `kbstepl-srv_*`）全部清掉；`kb_mig_probe` 已 drop。**残留一枚网络 `kbstepl`
需手工删**（`down-local-stack` 不透传 up 侧的 `KB_MILVUS_NETWORK`），根因与处置已记进
`.claude/rules/environment.md`——拆完要看 `docker network ls`，别只看 `docker ps` 与 `volume ls`。

### 计划偏离（三条，都在实施中定案）

- `poolclass=NullPool` **刻意没搬**：本文件的连接全出自生产 `build_sync_engine`（QueuePool），
  另拼一套 engine 就是在测另一件事；A 族没有并发写，NullPool 要挡的「两条独立连接变成一个隐含
  前提」在本文件不发生。搬过来的是另两条（跑前跑后各清一次 + `innodb_lock_wait_timeout`）。
- 「重放一次 PARSE 看 IR 字节数是否不变」降级为**纯函数重算两次**（版本停在 `ready`，入口集必 409），
  证的少了「handler 重放幂等」那一层。
- 每轮墙钟由 `observe` 传入而不是在 `drain` 里取，免得把用例自己的 `commit()` 算进链路的数。

## 本轮仍未验证的（不要读成已验）

- **RustFS 真存储：put/get 已有真桶读数，delete 与失败码没有**（步 L 收窄）。raw 与 IR 两类对象
  的写与读在真 RustFS 上跑通了（`test_mainline_stack_server.py` 整链：真上传 → 真取原件 →
  真写 IR → CHUNK 再真读回来）。仍零读数的是 `test_storage_rustfs.py` 自己那一族——**真幂等删除**、
  以及缺桶 / 无权限 / 非法键下服务端回什么 code（该文件默认 skip，本轮未改形，收编它不在 A 族）。
- **失败消息的分层只到替身级**（上一节的三处改动同一栏）：(a) 那些 message 的新文案是在桩件抛
  `S3Error(code=…)` 的形状下量的，真 RustFS 在缺桶 / 无权限 / 非法键下回什么 code **没量过**
  （步 L 的整链走的全是成功支，一条失败支都没碰到），
  而 `_MISSING_OBJECT_CODES` 只认 `NoSuchKey` 一个——码集合错了不是泄漏，是**把 502 报成 404**；
  (b) 日志侧只断到「handler 把 detail 交给了 logger」，那一行经 `LOG_JSON_RENDERER` 渲染成什么
  形状（含 40 个键、4000 字符 blob 时的单行长度、采集端会不会截断）**零读数**；(c) `last_error`
  折 detail 后撑破 `String(1024)` 的裁剪只在 SQLite 上验了「先折后裁 + 保头」，真 MySQL strict
  下 1406 会不会以另一种形态出现属上面的列宽那一栏，同样未验。
- **真 MySQL 8.4 上的列宽与唯一约束形状**：`document.file_name` / `title` / `mime_type` 的 1406、
  `uq_ingest_job_tenant_dedupe_key` 的 1062，SQLite 上**结构上证明不了**（列宽不强制）。
- **并发上传同一份文件：已知竞态，且兜底不是唯一约束**（本条原先写成「靠 `(tenant_id,
  dedupe_key)` 唯一约束兜底」，核对模型后**是错的**，已改写）。去重短路是「SELECT 读到已有行就
  返回」，两个请求同时到达时都读不到对方，于是都走新建。约束挡不住这次重复，依据两处：
  `db/models/content.py:195` 的 `file_sha256` 是 `index=True` 的**普通索引**（不是唯一约束），
  而作业键 `intake.py:232` 走 `hop_dedupe_key(PARSE, version.id, ...)`——两条并发上传各有自己的
  document 与 version，键本就不同，`uq_ingest_job_tenant_dedupe_key` 不会相撞。**下场是「两篇内容
  相同的文档 + 两次解析」，不是 500**，静默、可召回、代价是存储与算力。三条出路各自有代价：给
  `(tenant_id, kb_id, file_sha256)` 建唯一索引（要让撞 1062 那一支回读成同一个 200 去重响应，否则
  把重复上传变成用户可见的失败）；或在锚点行上 `FOR UPDATE`（SQLite 上是空操作，且会把行锁横跨
  `store_raw` 的网络 I/O——本轮**刻意没做**，锁跨网络是另一族静默事故）；或在对象存储侧幂等。
  「真 MySQL 上两个并发请求到底各得什么」至今**零读数**：**步 L 按用户裁决把并发族整族排除**
  （A 族只做整链真跑 + 读数），排期因此从「步 L 一并处理」改成「后续并发那一轮」，
  见上「步 L 的读数」的范围裁决。
- **上传体的有界读取**（步 D 已交付，验的是替身级）：三道锚——Content-Length 谎报、过线即断、
  回绕——都在记账桩件上真跑并断到字节数，**但没有一条走真 starlette 的 multipart 解析**。
  仍要盯的只剩一件（(a) 已在步 L 量掉：真 multipart 请求体 1456 − 正文 1183 = **273 字节**，
  恒 < 1MiB 余量那条成立，见上「步 L 的读数」第 5 条；(b) 那条已由 `test_the_endpoint_wires_both_gates_on_one_cap`
  钉住）：(c) 峰值内存在 `b"".join` 那一瞬约 2 倍上限——压到 1 倍要让摘要与落盘也流式化，属
  `raw_store` 的另一轮，本轮只在 docstring 里认账。原第 (b) 条「预检排在读体之前只能在端点用例里
  钉」已由 `test_the_endpoint_wires_both_gates_on_one_cap` 兑现（次序 + cap 同源一起断）。
- **落盘字节的上界不在本仓**：两道闸都不挡「体被写到磁盘」（`api/deps.py` 的表下有新写的实测
  依据），所以一个谎报 `Content-Length` 的客户端仍然能让临时盘涨到它想发的量。挡它的是网关的
  `client_max_body_size` 那一类，**本机没有任何证据证明部署侧配了**——属运维事实，写在这里是为了
  别让下一轮把「内存有界」误读成「磁盘也有界」。
- **真 Minio 客户端的开与关：路径已真跑，回收本身仍未量**（步 L 收窄）。整链用例的 HTTP 夹具
  **刻意不注入 `object_storage`**，于是 `open_client` → 请求 → `close_client` 第一次跑在真客户端上，
  且后续作业仍打得通桶（说明关的是请求自己那个，没碰 worker 从装配根拿的那一份）。
  **仍未量的是「socket 真回收了没有」**——`close_client` 读的是 SDK 私有属性 `_http`，那条代码
  在真客户端上没抛异常，但 fd / 连接池有没有真的放掉，要数 fd 才能证，本仓没有这个量具。
  `api/storage.py` 在默认路径上的 100% 覆盖仍是 patch 出来的替身。
- **客户端在响应开始前断开（anyio 取消）时依赖的 teardown**：`storage.py` 那条「异常路径也关」
  在 404 上验过（正常返回路径），**断开**这条路径 `TestClient` 造不出来。`core/db_sync.py`
  那边同族的问题是 `except BaseException` 的存在理由，同样只到推理级。
- **真 MySQL 上的越界 `kb_id` 已量（本条销账，结论留在这里）**：绕开端点直调 `accept_upload(kb_id=2**70)`，
  MySQL 8.4 上既不是 1406 也不是 1264，而是先撞「查不到那个库」⇒ `NotFoundError`，`document`
  一行没多（SQLite 侧则是驱动层 `OverflowError`——**两侧形状不同**，这正是要真跑的理由）。
  端点那道 `le=` 仍保留，但理由要改写：挡的是「`ValueError` 不是 API 面」（规矩 21）与「别让一个
  明显的客户端笔误烧掉一次库往返」，**不是**「MySQL 会截断成 0」。
- **整链的真依赖读数已拿到，剩下的读数量在并发那一半**（本条原写「真依赖上零读数」，步 L 改掉
  了它的前半）：真 MySQL 8.4 + 真 RustFS + 真 Milvus v2.6.8 standalone + 真百炼 embedding 上，
  「上传真字节 → 能被引用」跑通三次（4 passed，10.70s 一轮），`rejected` 也落了真库。
  注册表五格、三条排点齐、`## UNCLAIMED JOB KINDS` 只剩 `REINDEX_ALL`，且那一行在**真进程**的
  启动与退出各打印过一次。仍未跑的是**用户裁决排除的 B 族**（两个常驻 worker 并跑、真并发、
  租约易主 + 心跳、并发上传去重竞态）。对步 E 的后果**没变**：
  **`POST /v1/documents` 返回 200 只代表「受理了，作业排队中」**，文档停在 `parsing`，
  检索侧什么都查不到——`job_id` 仍是调用方唯一的进度锚点，而今天还没有任何端点读它
  （受理同事务排出的第二条 `ACL_RECOMPUTE` 连 `job_id` 都不外露，见 `docs/api.md`）。
- **常驻 worker 启动会吃历史 pending（步 K 新立的一条上线前动作）**：注册表两格时，
  `eval_seed` 灌下的与隔离栈残留的 PARSE / CHUNK / INDEX 行只是在库里烂掉；五格之后它们可领，
  且 PARSE / CHUNK 会真去对象存储取原件。**跑 `make worker` 前必须清点 `ingest_job`**。
  入口不提供「只跑某类 kind」的旗标（会让 `claim` 的谓词变成第二个真值源）。
- **派发只有两个调用点，且都不在「改权限」那一侧**（2026-12-13 步 I / 步 K 期间的状态，
  **同日步 Q 已作废**，沿革留着读这一族债是怎么还的）：`hop_index.py`（`VERSION_ACTIVATED`）与
  `intake.py`（`DOCUMENT_LEVEL_CHANGED`）。`acl_grant` 连写端都没有，**删一行 grant 不排出任何作业**，
  所以「撤销授权」今天有机制、没有入口。**今天**是四处三文件（新增 `services/acl/grants.py` 的
  `add_grant` / `revoke_grant`，两档 `GRANT_ADDED` / `GRANT_REVOKED` 第一次有生产者），
  只剩通讯录回调属 P7；canonical 在 `.claude/rules/ingest.md`，本步读数见下「步 Q 的读数」。
- **PARSE 的并发那一半只有替身级读数**（步 G；**属 B 族，步 L 按用户裁决没跑**，别读成「跑过但没写」）：
  谓词挡覆盖断的是语句形状，两条回读否决断的是
  「同连接同事务里的注入」——**窗口真、来源假**。真 MySQL 8.4 + InnoDB 上还有三件事没量过：
  (a) `UPDATE ... WHERE status IN (...)` 与另一事务的推进相遇时，实际挡住的是哪几档（MySQL 在
  拿到行锁后会**重新求值** WHERE，这与 SQLite 的一次匹配不是一回事）；(b) 两个 worker 同时解析
  同一版本时输的那一方拿到的是 `LeaseLostError` 还是 `status_advanced`——本跳刻意不取
  `FOR UPDATE`（理由在 `hop_parse.py` 的 `build_parse_handler` docstring 第二条），所以这条只能由
  租约 + 谓词 + 回读三件东西
  合起来保证，而三件合起来的形状从未在真库上跑过；(c) 解析耗时接近 `CLAIM_TIMEOUT_SECONDS`（900s）
  时租约易主、重放覆盖同一对象——需要心跳那一侧配合（步 K 只动注册表与排点，没碰心跳）。
  **原记「属步 L」，步 L 按裁决没跑**（心跳与真并发同属 B 族），改挂后续轮。
- **CHUNK 的替身级边界**（步 H；同属 B 族，步 L 未跑）：同一族，但有它自己没量过的三件。(a) 真 MySQL 8.4 上
  `UPDATE document_version SET status='indexing' WHERE ... status IN ('failed','indexing','parsing')`
  实际挡住哪几档——SQLite 只给了语句形状；(b) 两个 worker 并跑同一版本（租约过期后的重放）时，
  `write_chunks` 的「前缀复用 + 删尾段」与本跳的状态谓词**能不能各自独立成立**——用例分别断过两件事，
  从未在真并发下同时跑，而交错出来的形状是「ordinal 重复」这种撞唯一索引的事；(c) 重放把已放行的块
  翻回 `is_active=False` 的那个窗口有多长——本机同事务内立刻重排 EMBED，窗口是 0，真库上取决于
  EMBED 什么时候领走，**没量过**。出处 `tests/test_workers_chunk.py` 的
  `test_a_replay_after_settlement_requeues_the_next_hop`（钉的是「收回 + 一定重排」，不是「窗口长度」）。
- **`ir_size_bytes` 与真对象长度已对拍（本条销账，留一层没证）**：真链上库里 2053 / 真对象
  `content-length` 2053 / 纯函数重算 2053 字节三方一致。计划里那条「重放一次 PARSE 看字节数是否
  不变」**做不到也没做**——版本停在 `ready`，PARSE 的入口集必然 409，于是降级成「同一份 IR 重算
  两次」，证的是解析器确定性而不是 handler 重放幂等。`store_ir` 覆盖写同一 key 的重放形状仍零读数。
- **`rejected` 已在真库落过（本条销账）**：三个 handler 能产出的那一档，步 L 用**两份真上传的坏件**
  （不是 hand-craft 一条 job）把 `chunk_nothing_to_index` 与 PARSE 的永久码各落进真 MySQL 8.4 一次，
  回库读回 `status = rejected` / `finished_at` 非空 / `run_after IS NULL` / `attempts = 1`，
  再领一轮领不到。`tests/test_workers_chunk.py` 那两条仍跑 SQLite，**不受影响也不该改**：
  它们证的是形状，真库那条证的是列上写住了。仍没落的只有 `active_version_conflict`（第四个永久码，
  要两个现役版本才触发，A 族只做首版导入，构造它得改 `activation` 的入口集）。
- **PARSE 的桶名不对称**（步 G）：`document` 上只有 `object_key` 而**没有 bucket 列**，读原件与写
  IR 都用注册点注入的那一个桶名。两条用例把形状写清了（正向可用；把注入名改掉就读不到历史原件），
  但**实际影响面没估**：换桶（迁移、多租户分桶、按环境改名）会让全部历史文档变成「坐标在、对象不
  在」。要么给 `document` / `document_version` 各补一列 bucket，要么在部署手册上把「桶名不可变」
  写成一条硬约束——本仓今天没有证据证明后者被写了。
- **判死后 IR 对象成为无引用的孤儿**（步 G，`handlers.py` 口径 6 末段）：回读否决或 UPDATE 之后
  的失败只回滚 MySQL，桶里那个 `ir/{tenant}/{document}/{version}/ir.json` 留着；正常重放覆盖它，
  而 `rejected` 之后没有重放。受理侧的补偿只管原件。要收口得有一个「按版本清 IR」的补偿或后台
  重排端点（同下条「判死后没有出口」）。
- **永久判定整条通道只到替身级**（步 F）：`rejected` 这个 ENUM 值在真 MySQL 8.4 上**从未落过一次**——
  步 G 让第一个真走到它的 handler（PARSE 的解析族错误）有了实现与用例，步 L 把「整条通道只到替身级」
  这句话改写了：**真库有读数**（见上第 3 条），SQLite 那些用例退成形状证。**迁移侧两条欠账也已由
  L3 销账**：0005 的末尾追加在 8.4.13 上连 `ALGORITHM=INSTANT` 都接受（推翻首稿那句「INSTANT 不行」），
  `downgrade` 在**有 `rejected` 行**的库上确实以 **1265 `Data truncated for column 'status'`** 炸，
  且失败后版本戳仍停在 0005、那行原样还在。0004 的 1364 与 1553 也各自量过。
  仍未验的是「**枚举外取值**那一支的 CAST 行为」——strict 模式下写不进去，要手工造行才量得到，
  方向已推演（拿到原始脏串 ⇒ 落进判读失败那一侧）但没有读数。离线双流比对证的是「模型与迁移描述
  同一套 DDL」，与真库上锁什么、要不要重建表是两件事，两条各自成立。
- **`rejected` 与 `DocumentVersion` 不联动，是已知的缺口而非遗漏**：判死后版本停在 `parsing`，对外读不出
  「这一版为什么没有索引」。要补得先有一个新的降级码——`degraded_codes` 那一族，与作业终态是两个主体的
  状态，硬拼会撞规矩 10（码不许互相顶替）。**步 I 没做这件事**（2026-12-13 交的是激活本身，不是它的
  反面），而且步 I 给它添了一条前置约束：索引侧今天没有把版本级 `is_active` 写回 False 的通路，
  所以「判死后把版本降档」即便有了码也投影不到 Milvus——见 `.claude/rules/ingest.md`「仍未落的」第一条。
  排期仍在步 I 之后。
- **integrity 两族没进永久名单**：`RawIntegrityError` / `IrIntegrityError` 现在仍走重试、烧完预算落
  `failed`。理由是它们**混了两件事**——「对象不存在」与「摘要不符」，前者可能是刚落桶的窗口（可重试），
  后者重跑必然同样不符（永久）。不拆开就挂标记，两种下场会共用一个终态，等于把规矩 10 从码层挪到类层
  再犯一遍。先拆类，再谈纳入。
- **判死后没有出口**：重传同一份文件仍是去重命中（`job_id=None`，而那一行是死的），恢复只能人工用
  `attempt + 1` 的键重排，而那个后台端点今天不存在（属 P6 之后的后台面）。所以本步交付的准确说法是
  「**队列不再替一个坏文件白烧三次**」，不是「运维有办法把它救回来」。

## 下一轮开工：P6 第三轮（查询侧端点）

目标：把检索、问答、授权三条链接上 HTTP 入口，同时销掉三笔从 P4/P5 挂着的欠账（`qa_message`
零写者、`ANSWER`/`CITATION_DROP`/`MODEL_CALL` 零发射方、去重命中的存在性预言机）。
计划全文：`~/.claude/plans/indexed-booping-sunrise.md`（用户已裁九条，含「问答出口保持流式 SSE」
与「先探针再切 `LLM_MODEL`」两条改判）。

| 步 | 交付物 | 状态 |
|---|---|---|
| N | `src/kb/tools/probe_chat_model.py` + `probe_chat_read.py`：量生成通路的模型可用性、被 langchain 丢掉的思考期、块语义与 keepalive | **已交付且已真跑**（2026-12-13 两通退 0，六格读数在 `rules/model-access.md`；据它把 `LLM_MODEL` 默认档换成 `qwen3.8-flash`） |
| O | `api/wiring.py` 三把请求期依赖 + `resolve_profile` + `POST /v1/search` | **已交付且已真跑**（7 条真栈用例全 passed，2026-12-13 隔离栈；见下「步 O 的读数」） |
| P | `api/stream.py` 五帧契约 + `POST /v1/chat/stream` + `services/qanswer/records.py` 落 `qa_message` + 规矩 5 改两处提交点（含 AST 配额闸） | **已交付且已真跑**（真栈 8 passed，2026-12-13；见下「步 P 的读数」） |
| Q | `api/acl.py` 三枚授权写端 + `services/acl/grants.py` + 角色闸（全仓第一次读 `user.role`）+ 同事务派发 `ACL_RECOMPUTE` | **已交付（替身级 45 + 层界闸 3）**，含审查后的第二批收尾；真栈三条已写**未跑**（`tests/test_api_acl_server.py`，默认 skip，排在步 S 验收项 4）；见下「步 Q 的读数」 |
| R | 去重命中改回中性话、不给 id（`docs/progress.md` 上那笔存在性预言机在此销账） | 待办 |
| S | 文档闭环（六份 rules + `api.md` + CLAUDE.md + README）与三条真栈门控用例、反证、teardown 复核 | 待办 |

### 步 N 的读数（2026-12-13）

**已实测到的**（本机，无需凭据）：

- `make lint` / `make fmt` / `make type` 全绿；`uv run pytest -q` = **5000 passed / 5 skipped**
  （上一基线 4925 + 本步新增 75 条，skip 数不变）。75 条全部离线，不发网络；
  探针文件自身逐行覆盖 95%，缺口是那两个真触网体（口径见 `rules/model-access.md`）。
- 探针的退出码顺序在真进程上验过一发：无凭据时 `uv run python -m kb.tools.probe_chat_model`
  **退 2** 且第一行就是 `DASHSCOPE_API_KEY is not configured`，另附「不读 `.env`，请显式导出后重跑」；
  `--thinking bogus` 同样退 2（旗标那道闸在凭据之前，不会让人拿手打错的字母去查 key）。
- 三态边界是**构造期不变式**而不只是文案：`Measurement.__post_init__` 在
  `from_deadline=True` 且判定 `REJECTED` 时抛（我方预算判死绝不算「请求形状被拒」），
  判定 OK 却缺「第一个正文字」的读数也抛，`first_text < first_byte` 同样抛。三条各有用例。

**这段当时是「未实测」**（当日先落量具，六格没取，因为探针不读 `.env` 而进程环境里没有
`DASHSCOPE_API_KEY`）。**同日夜里通道打通后已补跑，见下一节「步 N 的六格真读数」**；
本节以上那三条「已实测到的」仍然成立（退码顺序、三态构造期不变式、离线门禁），未受补跑影响。

### 步 N 的 review 修正（2026-12-13，替身级口径改判之前先落这一步）

一次针对探针的审查报了 3 条 HIGH + 7 条 MEDIUM，逐条对过 `llm/call.py:257`、`llm/chat.py:419`、
`llm/policy.py:56-95`、`llm/streaming.py:157,285` 后**全部成立**，且没有一条会炸在旧用例上——
旧用例把错的形状当成唯一形状钉住了（喂的是未包装的 `FirstTokenTimeoutError`、label 里带「生产预算」
字样的行）。这就是「门禁全绿但结论是错的」那一族，按硬规矩 10 先修量具再开工步 O。

修法（十处，全部有用例兜底）：

1. **判死三列沿 `__cause__` 取**（HIGH）：`run_call` 把 pre-handoff 的流信号包成
   `ModelCallError from exc`，只看最外层 ⇒ 旗标恒 False、`status` 与错误码读不到。新增
   `_cause_chain` / `_first_stream_signal`，`Measurement` 多带 `type_name` 一列。
2. **预算身份变成一个字段**（HIGH）：`Budget.MEASURE` / `Budget.PRODUCTION`，
   `budget_statement` 的「生产预算下被判死（直接读数）」只认后者；宽预算那一发的判死改写成
   另一句并写明窗口是 120s/60s。**不靠 label 措辞**。
3. **裸通道 `status` 取真值**（HIGH）：`>=300` 短路并写 `failure`，不再「走到这行就是 200」；
   `RawRun.frames_are_evidence` 成为 keepalive 结论的唯一入口，非证据行写「帧数不构成证据」。
4. `status` / `error_code` 两类来源都追（openai 的 `.status_code` 与 httpx 的 `.response.status_code`）。
5. 断流那一支先解析**已到达的行**再标失败（丢证据 ≠ 证据为零）。
6. `error_code` 补上渲染点（`_failure_note` 与 `keepalive_statement` 各一处）。
7. `main` 补 `ValidationError` 兜底 ⇒ 退 2 且说一句该动哪个变量（三种退 2）。
8. `switch_statement` 两条：只取宽预算的 `thinking=off` 行（不拿紧预算顶位）；未跑通报「未测出」
   而不是「不要切」。
9. `StreamEmptyError` 从判死表里摘出去——它是流信号但不是我们的钟，责任侧写反会让人去抬预算。
10. 泄漏断言换成整对象（`_FAKE_KEY not in str(run)`），并补一发非预期形状的失败体（HTML / 数组 /
    空串 ⇒ `error_code=""`，状态码留住）。

同时按 800 行上限把探针拆成两份（通路 + 报告 + CLI / 读数层），入口模块名与公开面不变。

**已实测**：`make lint` / `ruff format --check src tests`（323 files）/ `make type`（165 files）全绿，
`uv run pytest -q` = **5018 passed / 5 skipped**（上一基线 5000 + 本批 18 条，skip 数不变）；
探针两文件逐文件覆盖 93% / 100%（合计 97%）。**当时未验证**的是六格真读数，
同日夜已补（下一节）；`llm_first_token_timeout_seconds = 15.0` 那一定档**没动**，理由见下。

### 步 N 的六格真读数（2026-12-13 补跑，含 `LLM_MODEL` 切档）

**已真跑**：`kb.tools.probe_chat_model --thinking both --with-raw`，宽预算与 `--production-budget`
各一通，**均退 0**。凭据通道沿用步 L 的处方（人放一份 `umask 077` 的临时文件，代理 `source` 后真跑、
输出按口令脱敏、用完 `rm -P`）；`.env*` 全程未读，报告里只印 host 与 key 长度。
六格逐条读数、对照表与「每一格不能顶替什么」在 `.claude/rules/model-access.md`（canonical，本处不重抄）。
三条决定性的：

1. **旧默认档位在当天的生产凭据上一上线就必死**：`qwen3.7-plus` 两档均 `[inconclusive] kind=auth
   status=403`，同 key 打 `qwen-plus` / `qwen3.7-max` 是 200。替身级（`ChatStub` 不吃真上游）
   永远看不见这一条——它是「本轮起替身级不算交付口径」的第一笔直接兑现。
2. **计划原文那条延迟减法在 SDK 通道上不成立**：四个 OK 格的「首块」与「首个正文字」**逐字相同**，
   因为 SDK 迭代器在思考期一个块都不给，`arrivals[0]` 就是首字。思考期的长度只能读同名 off/on 对照
   或 raw 的 reasoning 帧；连带推论是**思考期整段计入 `first_token` 时钟**——flash 是 +1.36s（无碍），
   `qwen-plus` 开思考 **+15.2s，已超生产 15.0s**，所以「开思考的模型在生产链上会被判死」是直接读数。
   `15.0` **本轮没动**：生产默认 `enable_thinking=False`，off 档两个名都在 1s 内；抬它要连带抬
   `llm_total_budget_seconds=45`（跨字段构造期闸），那是一次整体重定墙钟上界的改动。
3. **`chat.py` 口径 7（langchain 的 delta 转换丢掉思考）第一次有对拍证据**：flash-on 的裸 HTTP 里有
   44 个 `reasoning_content` 帧，同一发 SDK 通道首块 2.159s。keepalive 两发 raw 的注释行**都是 0**，
   故 `api/stream.py:ping_frame` 仍无发射点（单点观测不足以判「上游不会发」）。

**据它做的改动**：`core/config.py` 的 `llm_model` 默认值 `qwen3.7-plus` → **`qwen3.8-flash`**
（退 0 + VERDICT「可以切」满足「先探针再切」与「只有退 0 才动」两个条件），已重跑 `make env-example`；
连带把三个探针用例里「与 `Settings.llm_model` 默认值一致」的常量 `_MODEL` 同步换名
（`test_tools_probe_{llm_judge,tool_calling,token_calibration}.py`，`--model` 那条对照值仍是 `qwen-max`），
`api/stream.py:ping_frame` 的 docstring 从「没量到」换成真读数。

**不主张**：答案质量（探针只证「上游答了那个问题」）、容量（单点观测）、思考内容对用户可见（格 3：拿不到）、
`qwen3.8-flash` 的 tools 支持度（工具决策那一跳此前只在 `qwen3.7-plus` 上验过）。

### 步 O 的读数（2026-12-13）

装配根扩三个上游注入位 + `POST /v1/search` 落地，并在同一批把这条链换上**真依赖读数**。

**交付面（文件级）**

| 文件 | 内容 |
|---|---|
| `src/kb/api/wiring.py` | 新建。`get_index_client`（请求级开/关）、`get_embedder`（请求级构造，无 close）、`make_reranker`（**函数不是依赖**：档位每请求才算得出来）、`resolve_profile`（带租户谓词、多库取最宽、档位行缺失回落默认） |
| `src/kb/api/search.py` | 新建。`POST /v1/search`：`top_k` 端点侧截断、命中过 `load_citations`、`dropped` 只报分布、`SNIPPET_MAX_CHARS = 240` 与 `snippet_truncated` 成对 |
| `src/kb/llm/wiring.py` | 新增 `read_retry_policy_from_settings`（`max_attempts` 硬编码 1，**不新增 Settings 键**） |
| `src/kb/main.py` | `create_app` 从三缝到六缝，三个新缝显式挂 `None`；docstring 写明**没有第四个 `chat`** |
| `src/kb/api/router.py` | 挂 `search_router` |
| `docs/api.md` | 新端点小节（请求四字段 + 响应七键十列）；`retrieval_unavailable` / `index_shape_error` / `retrieval_config_error` 三行从「今天不可达」搬到可达表（删一行补一行）；`retrieval_error` **留在原表**并写明原因 |
| `tests/test_api_search.py` | 新建，33 条替身级（闸、投影、丢弃留痕、失败分派、三缝装配期不开） |
| `tests/test_api_search_server.py` | 新建，7 条真栈门控（四样前置，默认 skip） |
| `tests/test_api_docs.py` | `_CALLS` 补 `POST /v1/search` 一发；`_live_data_fields` 与字段表跟着新端点 |
| `tests/mainline_stack_support.py` | `wipe(conns, slugs=…)`：两个真栈文件共用同一套读件而数据必须分开（共用 slug 时谁先跑完谁的 teardown 就把对方的数据带走） |

口径回填：`rules/http-entry.md` 新增「第一个查询侧端点」一节、`rules/indexing.md` 新增「读侧的预算
与档位」一节、`rules/model-access.md` 新增「读侧两个消费点已落地」一节、`rules/environment.md`
补步 O 的隔离栈复用读数。

**已实测（真依赖，`tests/test_api_search_server.py`，7 passed / 19.90s）**

一次性隔离栈 `KB_STACK_PREFIX=kbstepo`：真 MySQL 8.4 + 真 RustFS 1.0.7 + 真 Milvus **v2.6.8**
standalone + 真百炼 embedding 与 qwen3-rerank。链路前半段复用步 L 那套读件（真 `POST /v1/documents`
上传 `差旅报销制度.md` → 五跳 drain → `VersionStatus.READY`，索引侧 11 行 / `chunk` 表 11 行）。

1. **作者拿到的是真坐标且 `degraded` 为空**：五条命中，逐条 `document_id` / `version_id` 等于库里
   那一版，`source == "reranked"`、`degraded == []`、`acl_dropped == 0`、首条 `final_score`
   **0.9570221244108754**。这是 `BailianReranker` 第一个生产构造点的首次真读数——判据不能是
   「返回 200」，拿错 base_url 也返回 200（见下条口径）。
2. **正文与标题来自 MySQL**：`snippet == chunk.text[:240]` 逐条对拍真库列，`title == document.title`，
   并 `assert "title" not in 索引行` 证明标题不可能来自索引。本轮 `chunk_max_tokens=48` 下最长
   snippet 50 字符、**被截 0 条**——所以「截断可用」**不在**本步的主张里（替身级那条
   `test_snippet_truncation_is_flagged_in_both_directions` 才是它的证据）。
3. **两次请求之间装配根客户端未被请求期关掉**：两次 200 之后，同一进程内直调 `recall()` 仍召回
   同一批行。命中的**集合相同（True）、逐位相同（True）**——后者只 report 不 assert（序不是契约）。
4. **局外人被服务端表达式自己挡住**：`chunks == []` 且 `dense_hits == 0`、`sparse_hits == 0`、
   `fused_candidates == 0`、**`acl_dropped == 0`**、`degraded == []`。非零的 `acl_dropped` 说的是
   「索引侧表达式与服务端行为不一致」，所以 0 才是「表达式真挡得住」的直接读数。
5. **档位真落在条数上且 `top_k` 顶不穿**：`model_profile.rerank_top_n=2` 绑到库后，融合 11 条 →
   交 2 条；请求体写 `top_k=5` 仍是 2 条；`exclude_document_ids` 给该文档 → 0 条。
   跑完在 `finally` 里解绑 + 删档位行 + 回读确认删净（`model_profile` 是无 `tenant_id` 的全局表，
   `wipe` 按租户删够不到它）。
6. **`/readyz` 的 `milvus: "ok"` 第一次出现在真 standalone 上**：`{"mysql": "ok", "milvus": "ok"}`
   且首访 **20.3ms**（上一轮同栈 13.7ms）。这把 `rules/http-entry.md` 里那句「506ms 的大头是每请求
   新建 Lite 客户端」限定成**只对 Lite 成立**。
7. **端到端墙钟**（含一次 query embedding + 两路 `search` + 一次 rerank RPC，9 发）：
   372.9 / 413.7 / 665.8 / 682.8 / 738.2 / 845.0 / 969.3 / 1650.9 / **2000.1 ms**。
   这是读路径的成本基线，不是 `ask.py` 那句「最坏 ~180s」的替代——那说的是上游全坏时重试预算耗尽。

**反证（不反证就等于没验门控）**：把 `MILVUS_URI` 指向一个没人监听的端口（127.0.0.1:19999），
其余四样前置齐备 ⇒ 门控放行、用例在 **3.38s** 内红在连接层
（`MilvusException: Fail connecting to server on 127.0.0.1:19999 … server unavailable`），
红话指向栈而不是断言。`MILVUS_URI` 留空则是另一条路：门控把它报成「前置未满足」并 module 级 skip。

**teardown 复核（同日，走的是上一条写下的处置）**：`KB_MILVUS_NETWORK=kbstepo-net make down-local-stack
KB_STACK_PREFIX=kbstepo` 与起栈同一套凭据环境变量 → 六件容器移除、输出里有 `Network kbstepo-net Removing /
Removed`、`docker volume ls` 与 `docker network ls` grep 不到 `kbstepo`；主栈三件与另一 worktree 的
`kbrj-*` 全程 `Up (healthy)` 未动；凭据文件与三份跑测日志 `rm -P`。步 L 那条「拆完静默留一枚网络」
本轮复现不出来——差别只在拆时有没有导出 `KB_MILVUS_NETWORK`，Makefile 没改，故已把
`rules/environment.md` 的该条从「只写怎么发现」补成「怎么写才不留」。

**首跑炸到的测试侧形状（当日）**：6 failed / 1 passed，全部 403「用户不存在或不属于当前租户」。
根因不是权限层而是**夹具写成了普通返回式 + `try/finally`**——`finally` 在 `return` 求值时立刻跑掉，
等于夹具建立当刻就把自己的两个租户删了。改成生成器夹具后全绿；形状与症状已写进
`world` 的 docstring 与 `rules/http-entry.md`（那句话与身份层的文案逐字相同，所以 report 看起来
像权限坏了，这是它难查的原因）。

**门禁与基线**：`make lint` 全绿、`ruff format --check src tests` 327 files already formatted、
`make type`（167 source files）no issues、`make test` = **5051 passed / 6 skipped**
（步 N 基线 5018 passed / 5 skipped，本步 +33 替身级；skip 由 5 变 **6** 是本步那一枚门控文件，
**不是计划里写的 8**——另两枚 `*_server.py` 属步 P 与步 Q）。
新模块逐文件覆盖（替身级三文件跑的口径）：`api/search.py` **100%**、`api/wiring.py` **100%**
（补 `test_a_dangling_profile_id_falls_back_to_the_default_instead_of_failing` 之前是 98%，
未盖住的正是「档位行缺失回落」那一支）。

**计划偏离（三条，都在实施中定案）**

1. 计划写「四个注入位」，实际开**三个**：`chat` 的消费点是问答端点（步 P），在这里开一个没人读的
   注入位等于让 `main` 的签名先于链路承诺一个还不存在的能力。
2. 计划写「补一条 `tests/test_health.py:207` 同形状用例：装配期四缝均未开」，实际落在
   `tests/test_api_search.py` 的 `_seams` 两例（三缝一起 + 失败请求也关）。同一形状在两处断就是
   两个真值源，`test_health.py` 那条继续只钉 `index_probe`。
3. `retrieval_error` **没有**跟着三个码搬进可达表：它是检索层基类、全仓零 `raise` 点，今天产不出
   响应，留在「今天不可达」表才是真话。顺手「四个 500 一起搬」会让第一张表唯一在提供的事实失真。

**本步未验证的（范围，不是遗漏）**

- 并发与重放：两个请求同时打 `/v1/search`、同一发请求重复发送的幂等性——属步 L 就被整族排除的
  并发那一半。
- 上游全坏时的等待上界（`read_retry_policy_from_settings` 只收紧「重试几次」，单跳时长住在
  `EmbeddingSpec.timeout_seconds`；入口级 deadline 要等 `TimeoutPolicy.total_budget_seconds` 有消费者）。
- `ModelProfileRecord.is_enabled` 今天不判（全仓零写入点所以生产不可达），接档位写端那天必须回来判。
- 跨租户 `profile_id`：`resolve_profile` 带 `tenant_id` 谓词的**反面**（拿别人的档位给自己定条数）
  在替身级有用例，真库上没造过「另一个租户的同 id 档位行」。
- 撤销可见性：本轮只主张「表达式自挡」，不主张 standalone 与 Lite 的撤销窗口等价（规矩 13）。

### 步 P 的读数（2026-12-13）

五帧 SSE 契约 + `POST /v1/chat/stream` + `qa_session` / `qa_message` 的第一个写者 +
规矩 5 的「HTTP 侧唯一提交点」改口成**两处**（含 AST 配额闸）。

**交付面（文件级）**

| 文件 | 内容 |
|---|---|
| `src/kb/api/stream.py` | 新建。`encode_sse`（全仓**唯一**拼装点）+ 五帧（`meta` / `delta` / `done` / `error` / `ping`）+ `DeltaRelay`（有界、永不抛、可封口）；`done` 键集 = `outcome.column_values()` 现拼 + `role` / `ordinal` |
| `src/kb/api/chat.py` | 新建。`def` 端点：请求期物化主体集 → `_await_head` 同步 peek（首字前的失败原样 raise 走信封）→ daemon 线程 `kb-chat-{user_id}` 跑 `answer()` 并**自己 commit**（HTTP 侧第二处提交点，排在终帧之前）；断流只 `relay.stop()`，账照常落 |
| `src/kb/api/fields.py` | 新建。`RequestId`（`strict=True` + 双界的 id 元素形状）从 `api/search.py` 提出——两个入口收的是同一个 `kb_ids`，「布尔顶替库 id」那条通路不能有两份判据 |
| `src/kb/services/qanswer/` | 新建包。`open_qa_session`（快照档位与 `kb_ids`、标题钳 255）、`load_qa_session`（窄列取 id + 四种「不是你的」同句）、`next_ordinal`（先 `FOR UPDATE` 锁父会话行再 `MAX(ordinal)+1`，不读 rowcount）、`record_question`（**先落 user 行**）、`record_answer`（`**column_values()` 且显式带 list）、`touch_qa_session`、`build_sink_callbacks`（`MODEL_CALL` / `ANSWER` / `CITATION_DROP` / `EMBED_BATCH` 第一次有生产绑定）。**全程只 flush** |
| `src/kb/services/generation/{answer,complete}.py` | `answer(on_delta=…)` 关键字默认 `None` 并透传；发射点只在 `complete.py` 的 `if text:` 之内（用例按 AST 数发射点，恒一处） |
| `src/kb/core/errors.py` | 新增 `failure_reads(exc) -> (code, message)`：信封与 `error` 帧共用同一份投影，非 `AppError` 一律折成 `internal_error` + 固定话术（`detail` 与异常原文不进响应体） |
| `src/kb/core/db_sync.py` | 决定 4 改口：HTTP 侧两处提交点，指针指向配额闸 |
| `src/kb/main.py` / `src/kb/api/router.py` | `create_app` 到第七缝（新增 `chat`）；挂 `chat_router` |
| `src/kb/api/search.py` | 改用 `api/fields.py` 的 `RequestId`（无行为变更） |
| `docs/api.md` | 新端点小节（帧示例放**端点小节**、不进信封节）；`model_call_failed` / `generation_unavailable` 搬进可达表并写明「只在 `error` 帧」；`not_found` 那行补会话四种下场同句 |
| `tests/test_api_stream.py`（25）/ `test_qanswer_records.py`（27）/ `test_api_chat.py`（23）/ `test_generation_delta.py`（11） | 替身级 86 条 |
| `tests/test_api_chat_server.py`（8） | 真栈门控，默认 skip（四样前置） |
| `tests/test_api_docs.py` | `_Call` 加 `stream`、`_send` 加分支、`_live_data_fields` 拆帧取 `done` 的键集并断**恰好一帧** |
| `tests/test_app.py` | `_COMMIT_QUOTA` + `_WORKER_COMMIT_TOTAL` 那道 AST 闸（按调用数文本不算） |
| `src/kb/services/ingest/activation.py`、`tests/test_{ingest_activation,api_documents_rejects}.py` | 把「worker 侧唯一提交点是 `runner.run_once`」三处旧话换成「提交点住在 `workers/` 里、由配额表按数量钉」（改口后那句话不再为真） |

口径回填：`rules/http-entry.md` 新增「问答流式端点」一节（含门禁对 SSE 的四条实测形状）；
`rules/generation.md` 末尾两笔从 P4 挂到现在的有损项按「各落了一半」改写（`citation_drop` 到日志、
`degraded_codes` 有写者），并把「REST 入口仍没有」那两句换成真指路；`rules/model-access.md`
把 keepalive 那一格指回真文件 `api/stream.py:ping_frame`、补上「真栈用例不继承默认档位名」的出处；
`rules/evaluation.md` 的 `qwen3.7-plus` 卡点按切档 + 问答真跑销账；`CLAUDE.md` 规矩 5 改两处提交点
并把现状段从「查询侧零入口」换成本轮；`README.md` 三处「检索与问答仍无 HTTP 入口」的旧话同步
（步 O 提交时欠了一处，本批一起补）。

**已实测（真依赖，`tests/test_api_chat_server.py` 8 passed / 16.73s）**

一次性隔离栈 `KB_STACK_PREFIX=kbstepp`：真 MySQL 8.4 + 真 RustFS 1.0.7 + 真 Milvus **v2.6.8**
standalone + 真百炼（embedding `qwen3.7-text-embedding` 6 批、生成 `qwen3.8-flash`）。
链路前半段复用步 L 的读件（真 `POST /v1/documents` → 五跳 drain → `READY`，索引 11 行 / `chunk` 11 行），
`create_app` 与 `api/storage.py` 的四缝**刻意不注入替身**——这一发要量的就是真接缝。六件只有真依赖给得出：

1. **JSON 列落住的是 `[]` 而不是 `NULL`**：`degraded_codes` 与 `citations` 回读均为数组，
   `citations` 5 项。SQLite 兜得住「写侧漏带显式 list」，这类 bug 在替身级结构上不可能被发现
   （`models/qa.py` 只有 Python 侧 `default=list`、无 `server_default`；裸 INSERT 撞 1364 的读数在
   `rules/migrations.md` 步 L）。元组进不了 pymysql 的 JSON 编码器也由这条通路量掉。
2. **一发答案真出图且可回溯**：4 个 delta 共 22 字符，落库正文 22 字符，样本
   `'单笔超过两千元的报销需要总经理审批 [1]。'`——`[1]` 的断言在真上游上通过（**不主张答案质量**，
   只断标记在场、正文非空、引用可回溯）；`citations` 的 `chunk_id` / `ordinal` 与 `chunk` 表逐条对上，
   `title` == `Document.title`（`差旅报销制度`，无扩展名）证明标题来自 MySQL 而不是索引或对象键。
3. **账是真的**：`tokens_input/output` = 335 / 12（⇒ `stream_usage=True` 在公网百炼真回 usage 块，
   而帧层仍只发一个 `done`）、`latency_ms` 1504、`is_degraded` False 且 `requested_model` ==
   `model` == `qwen3.8-flash`。
4. **`answer` 事件第一次真发射**：恰好一条，键集 15 个且**不含 `content`**（定案 7），
   `content_chars` 与 `citations_count` 等于库里回读的数，`degraded_codes` 是逗号串且为空；
   捕获的日志里检索不到正文前 80 字符（该负断言的牙齿来自 `LOG_JSON_RENDERER` 的
   `ensure_ascii=False`）。同一次跑里没有 `chat_turn_failed`。
5. **续聊在真 InnoDB 上走序**：同一会话第二发 → 四行序号 0..3、`qa_session` 仍一行、
   `last_message_at` 前移 3.74s、`kb_ids` 落 `[]`（未绑库走默认档位）、标题 16 字符。
   `next_ordinal` 的 `FOR UPDATE` + `MAX(ordinal)+1` 第一次落在真库上（语句形状另有替身级守着）。
6. **存在性预言机在真库上成立**：局外人拿作者的 `session_id` 与拿一个不存在的 id，两个 404 的
   `error` **逐字同句** `会话不存在`、`code == not_found`、`success is False`，且局外人的账前后仍是
   (1, 2)——**这比计划原文更进一步**：计划允许这一条按替身级断，真跑之后它成了真读数。

拒答那一发也在真库上落账：局外人拿到 `refusal_reason == no_relevant_sources`，会话与两行消息照写、
答案行 19 字符（「没答上来」在账上可查，是规矩 10 在问答侧的形状）。

**已实测（替身级 86 条）**：帧的字节形状与中文不转义、五词表封闭 + 「调用点造不出第六个帧名」
（AST）、`DeltaRelay` 满时park生产者 / 封口后返回 False / `stop` 幂等 / 不自立容量常量；
端点侧的帧序（`meta` 早于任何正文）、两行**先 commit 再交终帧**、身份四闸与 `session_id` 越界 422、
缺凭据走信封不走帧、首帧之后的上游失败走 `error` 帧、断流仍落账且仍读完上游、零召回不烧生成；
生成侧的两条不变式（delta 拼接串 == 落库正文 / `stream_aborted` 时等于半截 / 四个拒答出口恒空）
与「发射点恒一处、且紧跟它镜像的那次 append」；服务层侧的谓词三件、`FOR UPDATE` 先锁父行、
删除后序号不回退、`column_values` 逐列照搬、四格各绑自己的事件名、**服务层永不 commit**。

**门禁与基线**：`make lint` 全绿、`ruff format --check src tests`（337 files already formatted）、
`make type`（`mypy src`，172 source files）no issues、
`uv run pytest -q` = **5140 passed / 7 skipped / 2 warnings**（步 O 基线 5051 passed / 6 skipped，
差 89 条：本步 **87** = 替身级四文件 86 + `test_app.py` 的提交点配额闸 1，另 **2** 条属上一笔提交
（`test_tools_probe_chat_model.py` 的思考期反证那两条），别把它们读成本步的量）。
skip 由 6 变 **7** 是本步那一枚 `*_server.py`，**不是计划里写的 8**——第三枚属步 Q）。
新模块逐文件覆盖（带 `--cov=src/kb` 全量那一通：5140 passed / 7 skipped / 12 warnings / 94.71s）：
`api/stream.py` **100%**、`api/fields.py` **100%**、`api/chat.py` **95%**（未盖住的六句是
`_await_head` 之后线程起不来的兜底与 `finally` 里两次「关闭失败不再抛」的 except 支——
真要造它们需要注入一个抛异常的 factory，属把覆盖率凑到 100% 而不是补判据）、
`services/qanswer/records.py` **100%**、`core/errors.py` **100%**、`generation/{answer,complete}.py`
**100%**、全仓 99%。
**warnings 计数在两通之间不稳**（不带 coverage 2 条、带 12 条）——它由 GC 时机决定，同一份工作树
两通只差 `--cov`，别把它读成回归，也别据此说「本轮引入了连接泄漏」。
（**步 Q 收尾时更正这条的组成描述**：这里当时写的「都是 `test_health.py` 夹具的
`ResourceWarning`」是错的——不带 `--cov` 那 2 条是
`DeprecationWarning: The default datetime adapter is deprecated`（pysqlite 绑 datetime 参数），
带 `--cov` 多出来的那些里也只有一部分在 `test_health.py`。逐条读数见上面「步 Q 的读数」的
门禁与基线一段，本步结论（不是回归、别当泄漏信号）不变。）
`make test` 里 `tests/test_api_chat_server.py` 默认 **skip** 是有意的静默（门控四样前置，
不进默认路径），看 passed 数与 `-rs` 明细而不是看退出码（规矩 24）。

**四次反证（不当反证就等于没验闸）**：新写的两道闸都要证明它们会红，红话指向真因。

1. 往 `api/search.py` 追加一处 `session.commit()` → `test_the_http_commit_sites_are_exactly_the_two_adjudicated_ones`
   红（未列名文件配额 0）；
2. 往 `api/chat.py` 追加**第二**处 commit → 同一枚红（配额给的是数量不是位置，「落完问题先提交一次」
   那种顺手改动当场被拦）；复原后绿。
3. 从 `tests/test_api_docs.py::_CALLS` 删掉问答那一枚 → `test_the_documented_response_fields_are_the_real_ones`
   红，**不是静默跳过**（键集与运行时路由树同集那条断的是集合相等）；
4. 把 `docs/api.md` 的 `latency_ms` 改成 `latency_millis` → 同一枚红，说明 `done` 帧的字段表
   经「拆帧取真响应键集」这条路仍然有牙齿（不是只比对了文档里的一张死表）。

四处改动都是从 `/tmp` 备份原文件复原，复原后逐文件 `diff` 为空。

**计划偏离（四条，都在实施中定案）**

1. `error` 帧的错误名**不用**计划原文的「取 `GenerationCode` / `RefusalReason` 既有值」，改用
   `core/errors.py:failure_reads`（即 `AppError.code`）。那两套枚举说的是「答案被降级 / 被拒」而不是
   「这次请求失败了」，共用一格会把「返回拒答话术」与「线程在落库前崩了」混成同一件事，而处置人不同。
   **不新增任何码**（规矩 8 同族）。
2. 真栈用例把计划里「按替身级断」的局外人那条**也上了真库**，并加了「两个 404 逐字同句 + 账不变」，
   按本轮新口径（替身级不算交付）这是应当而不是加戏。
3. 新增一条计划没有的量具事实：`TestClient` 的传输层在 portal 跑完后一次性交整个响应体，
   所以逐行读回的「首个 delta 时刻」**不是 TTFB**。真栈用例因此只 report 整段墙钟（1633ms），
   要量首字得真起 uvicorn + `curl -N`，列入下一轮未验项。
4. 档位名**不继承** `Settings.llm_model` 的默认值（真栈用例写死 `qwen3.8-flash`）：那一格本轮刚被换过，
   跟着默认值漂会把账号问题读成链路问题。步 O 用自建档位 `qwen-plus` 是同处置先例。

**本步未验证的（范围，不是遗漏）**

- **并发族**：同一会话两个请求撞 `next_ordinal` 的父行锁、客户端断开后答案线程的落账时序——
  用户裁决整族排除，属下一轮（断流落账在替身级有两条用例，那是形状不是并发）。
- **TTFB** 与任何首字延迟：见偏离 3。
- `stream_aborted` 与降级链在真上游上的触发：需要上游真断流，没量到就不编造条件。
- `ping` 帧的发射点：步 N 两发 raw 注释行均为 0，条件仍是「量到了再发」。
- `citation_drop` 事件的**真上游读数**：发射点已接且事件名钉住，但真栈那一发零丢弃。
- `feedback` 表仍零写者；`qa_session.channel` 恒 `web`（企微入口属 P8）；撤销可见性与 Lite 等价（规矩 13）。

### 步 Q 的读数（2026-12-13）

三枚授权端点 + `acl_grant` 的第一个写者 + **全仓第一次读 `user.role`** + 同事务派发
`GRANT_ADDED` / `GRANT_REVOKED`。零迁移、零新依赖、零新配置、**零新提交点**。
派发调用点从两格变四处三文件，`tests/test_job_chain_closed.py` 的根集因此长出**第二类根**。

**这一栏只到替身级**：`tests/test_api_acl_server.py` 三条用例**写好了没跑**（排在步 S 验收项 4）。
所以「`GRANT_ADDED` 第一次落真库」在本轮进度里是**主张不是读数**，与步 N/O/P 那三栏不同形态。

**交付面（文件级）**

| 文件 | 内容 |
|---|---|
| `src/kb/api/acl.py` | 新建。`GET\|POST /v1/documents/{document_id}/acl` + `DELETE …/acl/{grant_id}`；三枚都是 `def`、都在角色闸之后（**GET 也在**，它是全仓唯一正面回答「谁能看这篇」的端点）；成功体是裸 `{success, data}`，不经 `error_envelope` |
| `src/kb/services/acl/grants.py` | 新建。`add_grant` / `revoke_grant` / `list_grants` + `GrantResult` / `GrantChange` / `GrantEntry`；守卫次序（角色闸 → 形状 → 主体存在性 → 才碰 `document` 行锁）；INSERT 包在 `begin_nested()` 里；**全程只 flush** |
| `src/kb/services/acl/guards.py` | 新增 `require_grant_admin`，放行 `{kb_admin, super_admin}`，按规矩 11 走 `select(cast(User.role, String()))` 窄列；`__all__` 一格变两格 |
| `src/kb/db/models/acl.py` | 新增 `GRANT_REASON_MAX_LENGTH = 255`，`reason` 列宽与两道闸（pydantic `max_length` / 服务层 `_checked_reason`）共读它。写两份 255 的漂法是「库放宽到 512 而端点仍挡 255」，症状为「按文档传 300 字一直 422」，`test_api_docs.py` 拍不到（它只拍字段名集合） |
| `src/kb/services/acl/__init__.py` | 只改 docstring：记一条**本机复现过两次的 import 环**（`grants` 不进取 `__init__` 的理由，以及两种插法的下场分岔） |
| `src/kb/api/router.py` / `src/kb/workers/dispatch.py` | 挂 `acl_router`；`dispatch.py` 的「调用方」段改口成三个文件共四处 |
| `docs/api.md` | 三枚端点小节（按路径字典序插）；`conflict`（409）从「已定义但尚未对外」**搬进**可达表，唯一产点是 GET 的脏 `principal_type`；「本轮未交付」里 `dept_admin` 那条改写成「已交付的是…」 |
| `tests/test_api_acl.py`（45） | 替身级：角色闸四档各一、闸内三种下场同句而**排在任何文档读之前**（非管理员拿不存在的 `document_id` 得 403 不是 404）、四种 `result` 只有两种派发、逐列回执、越界坐标 422、脏 `principal_type` 整列 409、主体存在性 422、`reason` 的**服务层**上界（直调 `add_grant` 绕过 pydantic）。审查后第二批 +6：竞态两支（monkeypatch 强行到位）、id 上界两支（`document_id` / `principal_id` 各一直调）、离职主体一支、脏 `principal_ref` 的 GET/DELETE 闭环一支 |
| `tests/test_api_acl_server.py`（3） | 真栈门控，默认 skip（四样前置）。**本步未跑** |
| `tests/test_acl_layer_boundaries.py`（+3） | `AclGrant` 写入点闸（扫 `src/kb` 全体，与既有那条扫 `services/acl` 的方向相反）；探测器自身的三种绕法用例（别名 import / 文件内再赋值 / 全限定属性）；`__init__` 不得 re-export `grants` |
| `tests/test_api_docs.py` | `_Call` 加 `path_args`、`_send` 按 `{…}` 段 `str.format` 替换后再发（**不引入第二套路由解析**；键名格式已由前提 8 核实） |
| `tests/test_job_chain_closed.py` | 两处口径：派发调用点清单两格 → 四处；`_ENTRY_FILES` 新增 `api/acl.py` 作为**端点型根** |
| `tests/mainline_stack_support.py` + `tests/test_api_acl_server.py` + `tests/test_api_search_server.py` | 审查第二批：那串查询文本此前在三个文件各抄一份，理由是「跨模块 import 私有名会成第二真值源」——**判反了**，真值源恰恰是抄出来的。`_QUERY` 改公开 `QUERY`，两个 server 文件删本地字面量改引用它；`test_api_acl_server.py` 的作业谓词顺带对齐主流写法（`IngestJob.kind == JobKind.ACL_RECOMPUTE.value`，与替身级那份逐字一致） |

口径回填：`rules/acl.md` 新增「文档授权的写侧」一节（角色闸的放行集与 `dept_admin` 为什么刻意不在、
窄列取数、闸内三种失败共用一句但与身份层**刻意分开**、读写两侧方向相反、`result` 读前态、可复算
`batch`、savepoint 在两种引擎上的差、import 环那条）；`rules/http-entry.md` 新增「授权写端」一节
（只在 HTTP 面成立的五件 + 门禁那一格 + 根集那一类新成员）；`rules/ingest.md` 与 `rules/workers.md`
把派发点的数量与归属改口并互指；`CLAUDE.md` 现状段换成步 Q，且明写「真栈那三条还没跑」。

`README.md` 本步动了六处，其中**四处是补漂移而不是写新事**（记在这里是为了下次别再欠着）：
「当前状态」的第三轮那一段与阶段表 P3/P6 两行（含「测试与门禁」里错误码 18 + 21 的实测分配，
旧话写的 11 + 28 从步 O 起就不对）；**门禁口径那两句是数出来的**（第一批那通 5182 passed /
99% / 13541 缺 115，八枚模块级门控与各自展开的用例数——旧话停在 4354 与「5 条 skip 四组」，
差的是步 E/O/P/Q 四轮；审查第二批收尾后是 **5188 / 13549 缺 110**，见下「门禁与基线」）；
「## 代码结构」那棵树补齐 `api/` 九个文件与 `services/{ingest,qanswer}/`、
`workers/` 的五份 hop + `payload` + `errors`、`llm/` 的 `chat` / `streaming` / `rerank`、
`tools/` 的第五枚探针与它的读数层拆分——**这棵树此前漏的不是步 Q 一个新文件，是三轮的**，
顺手也修了开头那句里混进来的 `q1` 两个字符（无意义前缀，`git show HEAD:README.md` 可证是既有笔误）。

**已实测（替身级 45 + 层界闸 3）**

- **角色闸**：`member` / `auditor` / `dept_admin` 三档各拿 403 且**逐字同句**，`kb_admin` 与
  `super_admin` 放行；闸内三种失败（查无此人 / 角色不够 / 角色列读不懂）共用一句，而与身份层那句
  「用户不存在或不属于当前租户」**刻意不同句**——「你是不是本租户的人」与「你够不够格」是两件事。
  不可枚举性真正靠的是**次序**：非管理员 + 不存在的 `document_id` 拿到 403，不是 404。
- **全仓第一次读 `user.role`**：库里手工塞一个枚举外的值 → 闸给一条可归因的 403（`unrecognized_role`
  进 detail），而不是行加载期的裸 `LookupError` → 用户侧 500（规矩 11 第一次在这一列上落地）。
- **四种 `result` 只有两种派发**：`created` / `revoked` 各排一条 `ACL_RECOMPUTE`，`already` /
  `absent` 零写入零派发且 `job_id=null`；作业行逐列断（`kind` / `version_id IS NULL` /
  `payload == {"trigger": "grant_added"}` / 键串 `acl_recompute:grant_added:{doc}:grant:{gid}`）。
- **`GET` 的脏 `principal_type` 报整列 409** 而 `POST` / `DELETE` 不读那一列（两侧方向刻意相反），
  于是 409 的处置——「拿 `grant_id` 去调 `DELETE`」——真做得动。
- **两条新 AST 闸有牙齿**：`AclGrant` 构造点全仓恰好一处；`_AG = AclGrant` 之后写 `_AG(...)`、
  `Clone = AclGrant`、`m.AclGrant(...)` 三种绕法各配一条**正对照**（原实现按字面量判时，别名那种
  实测报 passed，是假绿）。

审查后第二批（同日）补上的六件，逐条写清**证到哪一层**：

- **`IntegrityError` 的两条回读分支到位了，但方式要说明白**：SQLite 上 `with_for_update()` 是
  no-op，那两支**不会自然走到**，于是用 monkeypatch 强行到位——`test_a_race_on_the_unique_key_answers_already`
  让第一次 `_find_grant` 返回 `None`、第二次走真函数（断 `already`、`grant_id` 是第一条的、
  `job_id=null`、行数与作业数各不变）；`test_an_integrity_error_from_another_constraint_is_not_a_fake_already`
  让两次都返回 `None`（断 500 + `internal_error`，且不粉成 `already`）。**这是「代码分支对不对」的
  读数，不是「两个管理员同时点保存会怎样」的读数**——后者属整族排除的并发族，两句话不许并成一句。
- **id 上界两侧都有**：`guards.positive_id` 现自带 `> BIGINT_SIGNED_MAX`（数仍 import
  `db/models/common.py`，不重抄），`test_an_out_of_range_id_is_422_at_the_service_layer_too`
  按 `document_id` / `principal_id` 两档直调 `add_grant`，断的是 `ValidationError` 而**不是**驱动层
  那句裸 `OverflowError`（后者会走成我方 500）。与端点侧 `test_path_coordinates_are_422_not_500`
  不重复：那证 HTTP 形状，这证服务层自守（P7 回调与脚本不经 pydantic）。
- **守卫次序那条从「断状态码」升级为「断没写行」**：`test_the_service_layer_reason_gate_runs_without_pydantic`
  现在在**同一个 Session 内** `COUNT(acl_grant) == 0`——此前只断异常类型，一个「先插后抛」的实现
  照样绿，而那条脏行会被下一轮 materialize 读成 409。
- **离职主体能被授权（钉现状，不是主张）**：`_writable_subject` 不看 `left_at` / `disabled`，而查询侧
  `_load_user` 对同一个人 fail-closed 403。两侧相反是刻意的（写侧再判一遍就是第二份裁决），
  但这件事今天确实成立，`test_a_departed_user_can_still_be_granted_today` 把它钉住，判归 P7。
- **脏 `principal_ref` 只证了对外那一半**：`test_a_malformed_principal_ref_is_listed_verbatim_and_still_revocable`
  灌一条 `department:staff-01`，断 GET 原样回显（不吞、不报形状错）且 DELETE 撤得掉；
  `materialize._read_grants` 那一支的 409 仍无端到端用例，已登记未收口。
- **一条审查建议被实测否证**：「`_write_grant_row` 的 except 分支缺 `session.expunge(job)`」不成立——
  2026-12-13 用 `/tmp/probe_savepoint_expunge.py` 量到 SQLAlchemy 2.1.10 + SQLite 下存盘点回滚**已把
  pending 对象移出 session**（`loser in session` → `False`）。那条补法是一处永不生效的防御，
  结论写进了 `grants.py` 的注释而不是照抄建议。

**门禁与基线**（四个数都是本步实测，2026-12-13 审查收尾那一通；上一通 5182 是第一批的数）：
`make lint` 全绿、`ruff format --check src tests` → **341 files already formatted**（步 P 的 337 +
本步四个新文件）、`make type`（`mypy src`，**174 source files**）no issues、`uv run pytest -q` =
**5188 passed / 8 skipped / 4 warnings in 73.24s**（步 P 基线 5140 passed / 7 skipped；差 48 条 =
`test_api_acl.py` 45 + `test_acl_layer_boundaries.py` 3）。
带 `--cov=src/kb` 全量那一通 = **5188 passed / 8 skipped / 14 warnings / 93.11s**，全仓
`TOTAL 13549 stmts / 110 miss / **99%**`。
skip 由 7 变 **8**——本轮第三枚 `*_server.py`（整仓已六枚）到这一步才出现，
**计划里那个 8 到本步对齐**（步 O/P 两栏各解释过一次「不是 8」）。
warnings 两通不同**不是回归，也不是「本轮引入了连接泄漏」**，且步 P 那栏「都是 `test_health.py`
夹具的 `ResourceWarning`」那句**不准**，按本步实测重写（2026-12-13 逐条数过 14 个 summary 块）：
不带 `--cov` 的 4 条全是同一条 `DeprecationWarning: The default datetime adapter is deprecated
as of Python 3.12`（`sqlalchemy/engine/default.py:1192`，pysqlite 绑 `datetime` 参数时触发），
落点是 `test_services_acl_materialize_guards.py` 两条 + `test_api_acl.py` 两条
（`test_a_foreign_missing_and_soft_deleted_document_are_one_sentence` 与审查第二批新加的
`test_a_departed_user_can_still_be_granted_today`——后者是**裸 SQL 灌 `left_at`** 触发的，
不是 ORM 写）——**步 P 那个「2」就是前两条**（单独跑那个文件复验：`20 passed, 2 warnings`），
与 `test_health.py` 无关。带 `--cov` 多出的 10 条才是 `ResourceWarning: unclosed database`，
且**不只** `test_health.py`（6 条在那儿，另有 `test_indexing_chunks.py` 2 条、
`test_workers_claim.py` 2 条），由 GC 时机决定。两通只差 `--cov`，别拿这个数当回归信号。
新文件逐文件覆盖（`coverage report -m` 的 Missing 列，不是按百分比猜）：`api/acl.py` **100%**
（26 句 0 缺）、`workers/dispatch.py` **100%**（26 句 0 缺）、
`services/acl/grants.py` **100%**（117 句 0 缺）、
`services/acl/guards.py` **97%**（32 句缺 1，`:110`＝`unknown_user` 那一支，经 HTTP 到不了——
`ActorDep` 已保证人是本租户的，那支是给不走身份层的调用方（P7 回调、脚本）留的）。
`grants.py` 第一批是 **96%（112 句缺 5，`165-174`＝`except IntegrityError` → 回读那一支）**，
第二批补的正是它，补法是 monkeypatch 而不是真库并发。**这句话要读准**：语句覆盖了，
「两个管理员同键」这件事**仍未验**（属整族排除的并发族）——覆盖率在这里买的是「分支逻辑本身对不对」，
买不到「竞态真的会发生时被怎样处理」。剩下这一句缺的那一行是**判据的射程边界**而不是漏测，
它的正解是 P7 那条不经 `ActorDep` 的通路，届时补直调用例即可。

**三次反证**（新写的闸都要证明它会红，且红话指向真因）

1. 把 `api/acl.py` 里那一行 `add_grant(...)` 断开（换成 `_noop(`）→
   `test_no_enqueue_site_hangs_off_the_call_graph` 红并点名 `services/acl/grants.py:add_grant`；
   复原后该文件 12 passed。这条证的是**根落在端点而不是服务层**才有牙齿——落服务层等于宣布
   「这两个函数有人调」不需要证。
2. 把 `AclGrant` 的构造点用别名绕（`from kb.db.models import AclGrant as _AG` 之后写 `_AG(...)`）→
   **第一版探测器报 passed**，这是本步唯一一次「反证先于修闸」；改成解析绑定后同一发变红，
   三种绕法连同「`select` / `session.get` 不算写入点」一起固化成用例。
3. 往 `services/acl/__init__.py` 补一行 `from .grants import add_grant`（两种位置各试一次）→
   按字母序插：本文件在**收集期**就 `ImportError`；追加到末尾：`import kb.main` **仍退 0**，
   而新那条 AST 闸红。第二种正是「CI 抓不到、起 worker 才发现」的形状，也是这条闸存在的理由。

**计划偏离（四条，都在实施中定案）**

1. 计划写「非 `kb_admin`/`super_admin` 抛 `PermissionDeniedError`，复用 403 同句文案」。落地后改成：
   **闸内三种下场共用一句，但不与身份层那句合并**——「查无此人」与「角色不够」合并是不给枚举角色
   分布，与「不是本租户的人」合并是让运维分不清该加人还是该改角色。`guards.py` 第一版按原计划写，
   与代码对拍后改口（`rules/acl.md` 记了这条沿革）。
2. `_ENTRY_FILES` 长出**第二类根**（框架调用的端点文件），计划里没有。判据不是「哪里排点就填哪里」：
   直接排点的服务文件与经调用链才到排点的端点文件，两种断线的红形状不同，而拓扑闭包那条必须拿
   服务文件当种子（换成 `api/documents.py` 种子是空集，整格全红）——这条限制写进了 `_ENTRY_FILES` 注释。
3. `reason` 的上界常量落到**模型侧**（`GRANT_REASON_MAX_LENGTH`）而不是 `grants.py`：列宽是 schema
   事实，端点与服务层都得跟着它，放服务层会让 `api/acl.py` 反向 import 一个业务模块拿列宽。
4. 原子性那条（「派发失败 → grant 行与 job 行一起回滚」）从替身级**移到真栈文件**。起因是量到
   pysqlite 不给 `SAVEPOINT` 发隐式 `BEGIN`：`RELEASE SAVEPOINT` 后 `in_transaction` 变 `False`，
   外层 `rollback()` 成 no-op，那一行留在库里——**替身级测了会测反**。InnoDB 上
   `RELEASE SAVEPOINT` 不提交外层事务，真值只有真库能给（第 3 条真栈用例）。这不是降低覆盖，
   是避免留下一条会教错人的断言。

**本步未验证的（范围，不是遗漏）**

- **真栈三条一条没跑**：`GRANT_ADDED` / `GRANT_REVOKED` 落真库、`acl_grant → document_acl → 索引
  principals` 三层收敛、「加得上撤得下」在真 standalone 上的读数——全部排在步 S 验收项 4。
  步 P/O 那两栏是「已交付且已真跑」，本栏不是。
- **并发族整族**（用户裁决排除，属下一轮）：两个管理员同键竞态、`_lock_document` 在真 InnoDB 上的
  实际串行性、HTTP 事务与 ACL 作业抢同一把 `document` 锁时 `run_once` 的等待窗口。
  **第二批补的 monkeypatch 两支不是这一项的解**：它们证的是「撞上唯一约束之后代码往哪走」，
  证不了「真的会撞上」——SQLite 上 `with_for_update()` 是 no-op，竞态在替身级结构上不可能发生。
- **离职/停用主体照样能授**（第二批钉住了现状，判归 P7）：写侧只看「存在且属本租户」，而查询侧
  `_load_user` 对同一个人 fail-closed 403。两侧相反是刻意的（否则出现两份同源裁决），但
  「人已走、grant 仍有效」今天没人拦，也没人报。
- **脏 `principal_ref` 的另一半**：GET 原样回显与 DELETE 撤得掉已证，`materialize._read_grants`
  的 409 那一支没有端到端用例，「同一条脏行使列表说得出而重算跑不动」这个不对称仍靠读代码。
- **`revoke_grant` 是物理删除且零留痕**：撤了谁、哪条、什么时候，只在 `ingest_job` 的 payload 里
  间接可见（`audit_log` 至今零业务写者）。归属「写审计」那一轮，不是本步遗漏。
- `unknown_user` 那一支（不经 `ActorDep` 的调用方才有，`guards.py:110` 那唯一一行 miss）、
  `label` 主体通路（要有 `label_assignment` 持有者才有意义，属 P7）、`dept_admin` 的部门范围判定
  （与闸现有入参形状不兼容，独立一轮）。真栈那三条只断 `created` / `already` / `revoked` 三档，
  **`absent` 在真库上没落过**（替身级三条用例覆盖它，那条判据是「谓词不命中时零写零派」，
  与引擎无关，所以这一格挪进真栈的优先级低于同键竞态）。
- 越界路径参数在真 MySQL 上是哪种下场（沿用步 E 那条未验：SQLite 上是绑定参数期 `OverflowError`，
  端点那道 `le=` 保留的理由是「`ValueError` 不是 API 面」，不是「MySQL 会截断」）。

## 历史轮索引

细节写进 `.claude/rules/*.md` 与本文件末尾的逐轮明细，这里只留一行「能不能信」：

| 轮 | 一句话 | 真跑层级 |
|---|---|---|
| P1 数据模型 | 21 张表 + 0001/0002/0003 三次迁移，离线双流对拍 | 空库真执行过 0001→0003（MySQL 8.4） |
| P2 解析 IR | 五类格式 → 结构化 IR，四条契约 + 大量留痕告警 | 真文件样本部分未覆盖（自写自读风险已记） |
| P3-1 分块 | 纯函数层 + 金标准指纹 | 桩件级 + token 标定已拿真读数（中文高估、ASCII 低估） |
| P3-2 入库 | MySQL 半边 + 向量半边 + EMBED handler | embedding batch 上限 20 与 `dimensions` 七档已真量 |
| P3-3 ACL 物化 | `document_acl` 的唯一生产者 + 主链路端到端 | 撤销可见性窗口已在真 standalone 量过（Bounded 约 0.2s） |
| P4 检索与生成 | dense+BM25→RRF→重排→带角标答案 + 流式预算 | 两条重排路由逐位同分已真量；`enable_thinking` 真生效已量 |
| Agentic 一轮 | LangGraph + 四道闸 + 审计 + MCP 桥 | tool_calls / `parallel_tool_calls` 已真量；判官仅一次形状读数 |
| P5 评测与可观测 | 唯一发射器 + 三把尺子 + 金标闸 + 对账 | 五处 `query` 显式 `Strong` 是服务端真跑炸出来的 |
| P6 一轮 | 进程入口 + 身份接缝 + 一条同步 DB 通路 + `/readyz` | 隔离栈真跑清单已执行（炸出「退 2 兜不住库连不上」） |
| P6 二轮 | 导入链路 | 见上表：A~L 已交付。A~K 的口径仍建立在替身级上（SQLite 文件库 + 内存桶 + 注入的身份头 + 注入的模型名与切分配置）——那是形状证据，没被步 L 替换掉；**步 L 补的是同一套形状在真 MySQL 8.4 + 真 RustFS + 真 Milvus v2.6.8 standalone + 真百炼 embedding 上的读数**（整链跑通三次、`rejected` 落真库、`ir_size_bytes` 三方对拍、真进程 readiness），并发族整体未跑（用户裁决排除，属 B 族） |
| P6 三轮（进行中） | 查询侧端点：`POST /v1/search` + SSE `POST /v1/chat/stream` + `qa_message` 落库 + `acl_grant` 写端 + 去重契约改写 | 步 N 六格真读数（探针两通退 0，据此切 `LLM_MODEL`）、步 O 与步 P 各在一次性隔离栈上真跑（真 MySQL 8.4 + 真 RustFS + 真 Milvus v2.6.8 standalone + 真百炼 embedding / 生成，问答那一发真出图、`[1]` 可回溯、JSON 列落 `[]` 不落 `NULL`）；**步 Q 的三枚授权写端已交付**
（替身级 45 条 + 层界闸 3 条，角色闸第一次读 `user.role`），但它的**真栈三条已写未跑**
（`tests/test_api_acl_server.py` 默认 skip，挂在步 S 验收项 4）——所以这一行里 N/O/P 是「真跑过」，
Q 只到「替身级已交付 + 真栈用例待跑」，两件事不许并成一句。去重契约改写（步 R）与文档闭环（步 S）未做，
并发族与 TTFB 整体未跑（裁决排除，属下一轮） |

---

## 阶段划分与逐轮交付明细

P0 基座 → P1 数据模型 → P2 解析 IR → P3 分块/向量化/入库 → P4 检索与生成 →
P5 评测与可观测 → P6 后台与 REST API → P7 企微登录与通讯录 → P8 企微机器人入口。
后续路线图（知识治理闭环、反馈进排序、钉钉/飞书身份映射）尚未 task 化。

P3 分轮推进：**P3-1 = 分块纯函数层 + 对象存储换 RustFS（含 IR 落库/回读真跑通）**，已完成。
**P3-2 拆轮推进**：

- **P3-2 第一轮（已完成，2026-12-08）= 纯 MySQL 半边**：`0002_chunk_plan_columns` 补
  `chunk.chunking_config_sha256` 与 `chunk.node_indices` 两列（不建索引），`services/indexing` 的
  `ChunkDraft → Chunk` 两遍 ORM 写入（父行先 flush 才拿得到 id）+ 前缀复用 reconcile +
  `version.chunk_count` 回填，迁移门禁升级为「遍历全部 revision + 列级 ALTER 折叠」。零新增依赖，
  每条断言在现有同步 `db_session` fixture 上真跑，另加一轮真 MySQL 8.4 复核。
- **P3-2 第二轮（2026-12-09）= 向量半边 + 第一个真实 handler**，其中 job 领取层是本轮前半交付的：
  `workers/` 的 `enqueue` / `claim_next_jobs` / `renew` / `succeed` / `fail` / `reclaim_stale` /
  `run_once` / `run_worker`、租约心跳与常驻循环（回收节奏 + 按结果定间隔 + 故障预算 + `LoopSummary`
  账目），复用 `locked_by/locked_at/run_after` + `CLAIM_TIMEOUT_SECONDS=900` +
  `SELECT ... FOR UPDATE SKIP LOCKED`，**不引入 arq/dramatiq/Redis 队列、不引入 APScheduler**
  （口径见 `.claude/rules/workers.md`）。向量半边交付：`llm/classify.py`（异常 → `FailureKind`，
  不看文案只看类型与状态码）、`llm/call.py`（唯一调用执行器）、`llm/embeddings.py`
  （`OpenAIEmbeddings` 打 compatible-mode + 每批形状校验）、`services/acl/index_state.py`
  （主体集与它的指纹版本）、`vectorstore/client.py` 的 `read_indexed_rows` / `activate_chunks` /
  `delete_chunk_ids`、`services/indexing/vectorize.py`（分批 embed → invisible upsert → 删 stale →
  翻可见性 → 同一事务 READY / `indexed_at`）、`workers/handlers.py`（`JobKind.EMBED`）、
  `tools/probe_embeddings.py`（带凭据探针），以及 `embedding_batch_size` /
  `embedding_timeout_seconds` / `embedding_max_attempts` 三个配置项与对应 wiring。**零迁移、零新依赖**。
  每条断言在 SQLite + 注入的假 embedder / 假索引上真跑（`tests/stubs.py` 的 `IndexStub` 与
  `EmbeddingsClientStub` 各编码一份 RPC / 传输契约）。**仍欠**（下面第一条已在 2026-12-11 销账，
  保留在此是为了说清它当时为什么欠）：compatible-mode 的 batch
  上限与 `dimensions` 接受度**在 2026-12-11 换按量计费的普通 key 后已量出**（20 可用 / 21 被拒，
  七个维度全收，见 `.claude/rules/model-access.md`）——此前两轮「打不到向量路由」的原因是凭据环境，那条已随脱离
  token-plan 一并消失；仍欠的是 Milvus **服务端**的 `partial_update`
  翻列与撤销可见性窗口、`client.query` 的服务端分端口径、真 MySQL 8.4 上对 `0003` / 心跳三条并行
  用例 / 「两个常驻 worker 并跑」/ bulk UPDATE 与 `FOR UPDATE` 领取的交叠复验（`RUN_INTEGRATION=1`，
  默认路径跑不到）。入口脚本（把 SIGTERM 翻成 `should_stop`、按 `stop_reason` 定退出码、按 kind 注册
  handler、把 Settings 翻成标量）随 P6 的 worker 进程一起交付，本轮只给可测内核。
  那一轮留下的「`document_acl` 零生产者 ⇒ EMBED 必然 409」已由 **P3-3 第一轮**补上。
- **P3-3 第一轮（2026-12-09）= ACL 物化：让权限链真的接上**。交付
  `services/acl/materialize.py`（`document_acl` 的唯一生产者，按 `acl_grant` 现值重建生效集，
  对齐写 + `emptied` 裁决）、`services/indexing/acl_sync.py`（`sync_document_principals` +
  `rewrite_principals_in_batches`，按主体集实际体积推批大小）、`vectorstore/client.py` 的
  `read_indexed_acl_states`（文档级谓词、覆盖全部版本）、`workers/dispatch.py`
  （`dispatch_acl_change`，`enqueues_job` 的第一个消费者）、`workers/handlers.py` 的
  `build_acl_recompute_handler`、`vectorize.py` 的口径 9（放行前重读主体集）、
  `principal_ref` 收紧为规范化十进制正整数，以及第一验收项 `tests/test_mainline_lite.py`
  （一条真链跑完导入 → 分块 → 物化 → 向量 → 召回 → 收权，3 条用例 + 五项变异复验）。
  **零迁移、零新依赖**，金标准指纹未移动。仍未证的边界与六条定案见
  `.claude/rules/acl.md`；`dispatch_acl_change` 当时**零生产调用方**，且这个状态到当日步 I
  （第一个调用点 `workers/hop_index.py`）也没有解开——那一跳未注册，所以「真进程里跑不到」当时仍成立。
  **2026-12-13 步 K 把它解开了**：两个调用点（`hop_index.py` 的 `VERSION_ACTIVATED` 与
  `intake.py` 的 `DOCUMENT_LEVEL_CHANGED`）且两格都已注册，新文档的主体集在真进程里第一次有了
  生产路径。**「改授权」那一侧仍没有**（当日**步 Q 已补**：`services/acl/grants.py` 的加与撤各一处，
  派发点到四处三文件）——剩下通讯录回调一路属 P7。
  canonical 口径在 `.claude/rules/ingest.md`「仍未落的」。

P4 同样分两轮：

- **P4 第一轮 = 检索半边（`services/retrieval`）**：dense + BM25 → RRF → 重排 → 引用回查
  （`load_citations` 的第三道闸，判据是 MySQL 而不是索引自带的 principals），以及
  `RetrievalResult` 交出可见性接缝、入口改由「文本 + embedder」驱动（`ask.py:retrieve_by_text`）。
- **P4 第二轮（2026-12-09）= 生成半边：让问题真的拿得到一个答案**。交付 `llm/streaming.py`
  （四段流式预算的判时 + daemon 泵）、`llm/chat.py`（全仓第一个 `ChatOpenAI` 构造点，
  也是「开流 → 交接 → 迭代」的唯一装配处）、`llm/rerank.py`（`Reranker` 协议的第一个生产实现，
  走 `dashscope` 原生 SDK；`RerankHit` 的所有权一并下移到 `llm/`，retrieval 侧 re-export）、
  `services/generation/{prompt,outcome,answer}.py`（提示装配与角标、逐列对齐 `qa_message` 的
  frozen 值对象、失败分派表的唯一入口），加 `Settings.dashscope_rerank_base_url` /
  `rerank_timeout_seconds` / `rerank_max_attempts` 三个配置项与对应 wiring、
  `RetrievalConfig` 对 `profile.rerank_top_n` 的消费（**这笔之后检索次序才真的离开 RRF**）、
  `ModelProfile.cache_key` 补进 `max_output_tokens`，以及 `tests/test_mainline_lite.py` 的
  第四段用例（一个问题跑到带角标的答案，顺带钉住「embed 完成 ≠ 对外生效」）。
  **零迁移、零新依赖**，分块金标准指纹未移动。出口形状是「跑完整条流再返回 `AnswerOutcome`」，
  逐块外吐的面留给 P6（加 `on_delta=` 关键字参数向后兼容，改返回类型不是）。
  仍未证的边界与两条已认的有损项见 `.claude/rules/generation.md`。

Agentic 第一轮（2026-12-10）在 P4 之上分六笔落地，把固定管线换成 **LangGraph Supervisor + tools**：

- **① = 依赖 + 工具协议层**：`langgraph` / `langchain-mcp-adapters` 进 `pyproject.toml`，
  `services/agent/{tool,context,gate}.py`（`ToolSpec` / `ToolRegistry` / `ToolResult` /
  注册期身份闸 / `ToolArgumentError` 与 `ToolExecutionError`）。这一笔同时把计划里所有关于
  LangGraph 与 MCP 的**外部印象升级成本机实测**（`recursion_limit` 的默认值是哨件 10007、
  `add_node(timeout=)` 对同步节点直接拒、frozen dataclass 可作 state schema 但未声明键被静默丢弃、
  `tool_name_prefix` 默认 `False`、`handle_tool_errors` 默认 `True`）。
- **② = 非流式决策通路 + AST 门禁 + 带凭据探针**：`llm/toolcall.py`（`ToolCall` / `AssistantTurn` /
  `ToolTurn` 三个 frozen 值对象 + 两套消息词汇的唯一转换处 + `decide_turn` 这个决策唯一入口）、
  `llm/chat.py` 抽 `_construct` 并加 `invoke`（`ChatClient` 协议**不加方法**，新协议
  `ToolDecisionClient` 独立放）、`tools/probe_tool_calling.py`。
- **③ = P4 接缝**：`services/generation/complete.py`（`answer.py` 后半段整搬，签名与五条分派口径不变，
  新增 `prefilled_codes`）、`build_prompt` 的 facts 段（装不下先丢 facts、丢光才 `overflow`）、
  `GenerationCode` 6 → 8 条、`RefusalReason` 加 `tool_queries_unresolved` 并进 `SPOKEN_REFUSALS`。
- **④ = 三个工具 + MCP 桥**：`agent/tools/{clamp,money,facts,period,mock,expense,order,kb_search}.py`
  与 `agent/mcp.py`（演示数据从测试替身升格为第一版事实数据源，见定案 10 / 11）。
- **⑤ = 图装配 + 闸门 + 审计 + 配置**：`agent/{state,nodes,graph,evaluate,outcome,ledger,reflow}.py`、
  `audit_log` 的第一个生产者、`Settings.agent_max_tool_calls` / `agent_total_budget_seconds` /
  `agent_tool_result_max_chars` / `agent_facts_max_chars` / `agent_mcp_allowed_tools` 五个配置项与
  wiring（`decision_chat_spec_from_profile` 恒 `enable_thinking=False`，且只在 wiring 一处构造）。
- **⑥ = 主链路 + 文档**：`tests/test_mainline_lite.py` 追加第五段——那句原话端到端跑通
  （decide 发两个 tool_calls → tools 执行 → evaluate 判够 → complete 出带角标的答案 **加**超标明细），
  全程真 SQLite + Milvus Lite + 假决策客户端 + 演示网关，**不手写任何权限行 / 分块行 / 索引行**；
  负对照同用例内配对（局外人拿得到台账拿不到政策、网关挂了答案照出但带 `tool_unavailable`）。

**零迁移**，分块金标准指纹未移动；`services/agent/**` 与 `llm/toolcall.py` 逐文件 100%。
跨层规矩、十四条定案与仍未证的边界见 `.claude/rules/agent.md`。

P5 第一轮（2026-12-11）分八笔落地，把「链路能跑」升级成「链路能被钉住、账能送到进程外」：

- **① = 唯一发射器**：`core/observability.py`（只吃已摊平的标量 mapping，非标量整条拒发并 warning；
  core 仍是叶子）。事件名初版五类，② 接线时扩到六员（见上一条那节）。
- **② = 接既有账本缝**：`retrieval/ask.py` 的 `on_report` 签名不动、`generation/{complete,answer}.py`
  加默认 `None` 的 `on_call` / `on_answer`、`answer.py` 与 `agent/tools/kb_search.py` 把**已经算出却被
  丢掉**的 `loaded.dropped` 逐条发出去（`pipeline.py` 那个把八类折成一个整数的形状就此在事件侧解开）、
  新增第六类 `tool_call` 与 `ToolTrace.as_event()`（`as_detail()` 含映射与 list，原样发出去是整条拒发）、
  `AclSyncResult` 补 `tenant_id` 坐标。`workers/handlers.py` 只改 docstring——两个 `on_report` 的实参
  由 P6 注册点用 `sink_for` 造，所以那一面当时零生产调用方。**2026-12-13 已不成立**：
  `processes/worker.py:build_sinks` 是全仓唯一的生产调用点（`sink_for(EMBED_BATCH)` 与
  `sink_for(ACL_SYNC)` 各一次，随 `build_handlers` 传给那两跳），口径记在
  `.claude/rules/evaluation.md` 与 `workers/handlers.py` 口径 5。
- **③ = 评测内核 + 层界闸**：`evaluation/{corpus,dataset,metrics}.py`（语料是被跟踪的 Python
  常量、限额从 `MOCK_LIMITS_CENTS` 渲染；`EvalDataset` 构造期挡空期望集——那是把 recall
  钉成恒 100% 的形状）+ `tests/test_eval_layering.py`（AST 数节点三条断言）。**评测库不引入**，
  依据是四条 `uv pip install --dry-run` 实测而不是偏好。
- **④ = 三把尺子**：`evaluation/{spans,tokens,sweep}.py`（断裂是结构判定看 `parent_id + ordinal`；
  token 误差是纯计算且高估方向由用例钉；扫参直接吃 `fuse(rrf_k=)` 的关键字参数，
  **线上四个常数一字未改**，量不到的轴交回 `unobservable_axes`）。
- **⑤ = 金标闸**：`tests/test_eval_golden.py`（八条用例 × 十五格字面值 + `EVAL_GOLDEN_REVISION`，
  只驱动 `retrieve_by_text` 与 `answer` 两个生产入口）+ `tests/eval_seed.py` 装配半边 +
  `make eval` 目标。装配只做一次而非每用例重建索引：Lite 的 BM25 IDF 只在 segment 内统计，
  清库重灌会让同一份语料按用例次序给出不同的分。
- **⑥ = 对账半边**：`services/indexing/inventory.py`（真相源侧清单，`Session` 不出 `services/`）、
  `evaluation/reconcile.py`（三态 + 四类键，读不全永不 OK）、`tools/reconcile_index.py`
  （只读、旗标 → 配置 → 连接、退 0/1/2）、`vectorstore/client.py` 新增
  `read_indexed_acl_principal_states`（既有两列窄读一字未动）。
- **⑦ = judge 判据单一源 + 两个带凭据探针**：`evaluation/judge_spec.py`、
  `tools/{probe_llm_judge,probe_token_calibration}.py`（逐条复刻 `probe_embeddings.py` 的三态与
  退出码；本机无 key ⇒ **零真读数**）。
- **⑧ = 两条服务端欠账真跑 + 门控加一档 + 文档闭环**：新增 `tests/server_gate.py`
  （`RUN_INTEGRATION=1` 而 `MILVUS_URI` 为空 → **导入期抛** `ServerNotReadyError`，不再静默 skip）、
  新后缀 `*_server.py`（`test_consistency_window_server.py` 7 条、`test_index_reconcile_server.py` 4 条，
  在真 milvus v2.6.8 standalone 上全绿），并把 `vectorstore/client.py` 五处 `query` 一律显式带
  `CONSISTENCY_LEVEL = "Strong"`（全轮唯一一处改动**既有**索引读语义的地方，其余笔都是新增模块或
  默认关闭的注入缝）。

**零新增依赖、零迁移、零 metrics 端点、零新 Settings 字段**（所以本轮不需要重跑 `make env-example`），
分块金标准指纹未移动。跨层规矩、十三条定案与仍未证的边界见 `.claude/rules/evaluation.md`。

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
  （**那是 P6 第一轮交付时的读数**，步 K 后名单只剩 `REINDEX_ALL` 一员，见上表与「步 K 的读数」）；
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

P6 第二轮（2026-12-12，**进行中**）拆成 A~M 十三步推进，明细见上面「当前轮」那张表。
本轮之后，`CLAUDE.md` 已从 116K 的单文件重构成「硬规矩 + 索引」，模块口径落在
`.claude/rules/*.md`、操作步骤落在 `.claude/skills/*/SKILL.md`（快照：
`docs/archive/CLAUDE.md.2026-12-12.md`）。因此本节里凡写「CLAUDE.md 某节」的地方，
现在对应的是同名主题的 rules 文件；凡写「见上面某节」的相对指代已就地改成文件路径。
