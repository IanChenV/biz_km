# P6 第二轮 · 导入链路（上传 → 解析 → 分块 → 索引）

> 逐步读数（步 E~L）在同目录 `p6-round2-readings.md`；上一轮 `p6-round1.md`，下一轮 `p6-round3.md`。

## 步表与轮次结论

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
| L | 导入链本机端到端真跑。**范围比原定义宽**：原话只写「真 MySQL 8.4 + 真 RustFS」，用户裁决把**真 Milvus v2.6.8 standalone** 与**真百炼 embedding** 一起拉进来（EMBED 那一跳不 stub），链路终点停在 `load_citations`（不烧重排与生成模型）。交付 = 门控用例 `tests/test_mainline_stack_server.py` + 一次性真进程跑（不进用例）+ `p6-round2-readings.md` 里的「步 L 的读数」；并发族（B 族）整体排除 | 已交付（真依赖读数） |
| M | 导入链路口径回填：新建 `.claude/rules/ingest.md` + CLAUDE.md 索引行 + README 那段 | 已交付（随步 H 那一批一起落，没单独提交） |
| M′ | 步 D 欠的那笔：`api/deps.py` 两道上限闸的口径（413 的判据与文案为何只有一处）回填 CLAUDE.md 或 `http-entry.md`——当时它只活在 `deps.py` 的模块 docstring 与本台账里 | **已销（2026-12-14 挂在第三轮步 S 清）**，回填落在 `.claude/rules/http-entry.md`；只到替身级（`tests/test_api_deps.py` 十九个函数 / 参数化后 26 条，无真栈门控用例） |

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
而实施顺序仍是「先排点、后一格一格加注册」（见 `p6-round2-readings.md`「步 K 的读数」），因为中间态只在**提交边界**上不许留，
在开发过程里它是让红指向具体那一格的唯一办法。新形状取代旧风险：五格齐了以后，
**常驻 worker 一启动就会吃历史 pending**，这在注册表两格时不会发生。

步 E 之后还插了一个**不属于上表任何一步**的收口提交（失败消息的分层，见 `p6-round2-readings.md` 的同名小节）——它是步 E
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
- **`rules/environment.md` 修的是它自己上一条口径**：原先写「`--cov` 按模块名会**炸**」，实测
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

## 本轮仍未验证的（不要读成已验）

- **RustFS 真存储：put/get 已有真桶读数，delete 与失败码没有**（步 L 收窄）。raw 与 IR 两类对象
  的写与读在真 RustFS 上跑通了（`test_mainline_stack_server.py` 整链：真上传 → 真取原件 →
  真写 IR → CHUNK 再真读回来）。仍零读数的是 `test_storage_rustfs.py` 自己那一族——**真幂等删除**、
  以及缺桶 / 无权限 / 非法键下服务端回什么 code（该文件默认 skip，本轮未改形，收编它不在 A 族）。
- **失败消息的分层只到替身级**（`p6-round2-readings.md`「失败消息的分层收口」那三处改动同一栏）：(a) 那些 message 的新文案是在桩件抛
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
  见 `p6-round2-readings.md`「步 L 的读数」开头的范围裁决。
- **上传体的有界读取**（步 D 已交付，验的是替身级）：三道锚——Content-Length 谎报、过线即断、
  回绕——都在记账桩件上真跑并断到字节数，**但没有一条走真 starlette 的 multipart 解析**。
  仍要盯的只剩一件（(a) 已在步 L 量掉：真 multipart 请求体 1456 − 正文 1183 = **273 字节**，
  恒 < 1MiB 余量那条成立，见 `p6-round2-readings.md` 的 L1 读数第 5 条；(b) 那条已由 `test_the_endpoint_wires_both_gates_on_one_cap`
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
  只剩通讯录回调属 P7；canonical 在 `.claude/rules/ingest.md`，读数见 `p6-round3.md`「步 Q 的读数」。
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
  这句话改写了：**真库有读数**（见 `p6-round2-readings.md` 的 L1 读数第 3 条），SQLite 那些用例退成形状证。**迁移侧两条欠账也已由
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
---

P6 第二轮（2026-12-12 起）拆成 A~M′ 十四格推进，明细见本文件上面那张步表；A~M 已交付，
M′ 挂在第三轮步 S，**2026-12-14 已销**：回填落在 `.claude/rules/http-entry.md`（413 的判据与文案
只有一处产地、`deps.py` 余下四条「写错不报错」的口径、1MiB 那个字面量为什么钉住），
**只到替身级**——`tests/test_api_deps.py` 十九个函数（参数化后 26 条）没有真栈门控用例，两道闸在真 MySQL + 真 RustFS 上
没被打过一次。至此十四格无待办，仍未收口的都写在上面那张「已认的代价」清单里。
本轮之后，`CLAUDE.md` 已从 116K 的单文件重构成「硬规矩 + 索引」，模块口径落在
`.claude/rules/*.md`、操作步骤落在 `.claude/skills/*/SKILL.md`（快照：
`docs/archive/CLAUDE.md.2026-12-12.md`）。因此本节里凡写「CLAUDE.md 某节」的地方，
现在对应的是同名主题的 rules 文件；凡写「见上面某节」的相对指代已就地改成文件路径。
