---
paths:
  - "src/kb/api/**"
  - "src/kb/main.py"
  - "src/kb/core/errors.py"
  - "src/kb/core/db_sync.py"
  - "src/kb/core/logging.py"
  - "src/kb/processes/**"
  - "docs/api.md"
  - "tests/test_api*.py"
  - "tests/test_health.py"
  - "src/kb/core/credentials.py"
  - "src/kb/services/auth/**"
  - "src/kb/services/roster/**"
  - "src/kb/services/knowledge_bases/**"
  - "tests/test_auth*.py"
  - "tests/test_roster*.py"
  - "tests/test_bootstrap*.py"
  - "tests/test_knowledge_bases*.py"
  - "tests/test_core_credentials.py"
  - "tests/roster_support.py"
  - "tests/roster_flow_*.py"
  - "tests/test_validation.py"
  - "tests/test_app.py"
  - "tests/test_core_db_sync.py"
  - "tests/test_core_error_permanence.py"
  - "tests/test_process_bootstrap.py"
---

# REST 入口、身份接缝与进程入口

> 跨模块硬规矩与「改什么先读哪份」的索引表在全局 `CLAUDE.md`，本文件只放该模块的口径与实测出处。原始全文快照：`docs/archive/CLAUDE.md.2026-12-12.md`。

### HTTP 层约定

所有响应走统一信封 `{success, data, error{code,message}, meta?}`，构造入口是
`core/errors.py: error_envelope()`。异常到响应的映射由 `register_error_handlers` 完成：
`AppError` 子类携带 code/http_status；校验失败只回传字段路径与原因，**不回显提交值**；
未知异常统一 `internal_error`，不泄漏内部结构。就绪探针 `/readyz` 真实探测依赖，**今天是两项且
都是 critical（MySQL 与 Milvus）**，任一项失败即 `degraded` 并同时返回 **HTTP 503**——编排器只看
状态码，200 + degraded 的 body 等于让故障实例继续接流量；`/healthz` 不探测依赖，永远 200。
索引那一项是三值 `ok / absent / error: 类型名`，其中 `absent`（集合未建）**算可用**，
判据与「为什么不早退」见下一节。

**`message` 里不许出现我方内部标识，坐标与指纹只进 `detail`**（2026-12-12 收口，起于
`services/storage` 那一族）。这是上面那句分工的可执行形态，不是新偏好：`error_envelope` 把
`exc.message` 原样写进响应体，于是把桶名与对象键（`raw/{tenant}/{document}/source`）拼进 message
等于把内部目录结构发给调用方——那一侧可能是另一个租户，也可能只是一个只该拿到 404 的请求；两条
64 位摘要并列在 message 里更糟，那是「库里记的」与「实算的」并列的**内容确认 oracle**（比键值得挪）。
`s3.object_coords` 是这一族的唯一产点，字段名跟**列名**走（`bucket` / `object_key`）而不跟局部变量
`key` 走——拿日志排障的人查的是库里那一列，两套词会让 grep 落空。
**「挪进 detail」的另一半必须同时做，否则只是换了种静默**：HTTP 侧的唯一出口是 handler 里那句
`logger.warning("app_error", ..., detail=...)`（`errors.py`），worker 侧是唯一入口
`workers/runner.py:_failure_text`（把 detail 折进 `ingest_job.last_error`，不折那列就退化成
「对象存储失败」六个字）。两侧同断，才不是「用运维可见性换客户端干净」（规矩 10）。用例：
`tests/test_storage_error_text.py`（message 不含 + detail 必含，含两条正对照）、
`tests/test_workers_failure_text.py`（持久化那一半）、`tests/test_app.py` 的两条（handler 那一半，
按 monkeypatch 的 recorder 断，**不用 caplog**——`core/logging.py` 配的是
`structlog.PrintLoggerFactory`，caplog 在这仓里恒空，那比没有断言更糟）。同一个文件里的
`LOG_JSON_RENDERER` 是全仓**唯一**的渲染器实例，`core/observability.py` 的事件链共用它而不是自己
再 `JSONRenderer(ensure_ascii=False)`：中文正文打成原样还是 `\uXXXX`，决定同一条 grep 在两条链上
能不能命中，分两处写早晚分叉，而分叉的表现是「采集侧查不到」，没人会怀疑到渲染参数。
射程边界：形状闸抛的 `ValueError`（`ir_store._check_object_key` 那几条）**不在**这里——规矩 21 让
它生产侧 500 且不回显原文，而那几个文案里只有长度数字、没有真实键。
**反方向的边界同样会被写坏**（2026-12-14 步 S 真栈首跑炸出来，红在一条用例而不是实现）：那条断言把
「不回显」理解成「`AppError.message` 里我方自拟的文案也不许出现在响应体里」。实际分工是
`AppError.message` **就是**面向用户的话术、按设计原样外发，被扣下的只有非 `AppError` 的原文与
`detail`（`failure_reads` 只认 `AppError`，`error_envelope` 的 body 只有 `{code, message}`）。
于是「断 message 不回显」的正确实现必红、把话术也掐掉的实现必绿——那是这一族少见的**反向假绿**。
要断不回显就注入 marker 断 `detail`，并配 message 等值作正对照（第三例，前两例是
`tests/test_app.py` 与 storage 那一族；本例在 `tests/test_api_acl_server.py` 第 3 条）。

**每个对外端点都要写进 `docs/api.md`，且新增端点必须同时改那份文档**（用户 2026-12-11 定的口径）。
这条不靠人记：`tests/test_api_docs.py` **十四条**断言把文档与代码对拍，漏写端点、多余小节、字段表漂移、
错误码抄错 HTTP、信封示例不是代码产出的形状，都会红。步 E（第一个带请求体的写端点）又抬出两条
**此前根本不存在的盲区**，各配一条断言：

- **成功状态码要拍真响应**。此前只拍 `data` 的字段集——把端点的 200 改成 201、文档不动，
  字段表那条照样绿；而按 200 判成功的客户端会把每一次上传读成失败。判据取**文档里那一行**
  （`- 成功状态码：` + 恰好一个反引号包住的三位数）而不是测试常量，含糊写法（「200 或 201」）
  当场红。
- **两张错误码表不得共用一个码**。可达表与「今天不可达」表一旦重叠，那句「不可达」就变成假话，
  而这恰好是错误码表唯一在提供的事实。
- **请求形状表的键集与运行时路由树同集**（`_CALLS`）。GET-only 年代「真打一发」是无脑循环，
  写端点进来后它变成一件要记形状的事（multipart、真存在的 `kb_id`、注入的存储替身）。键集对拍
  把「新增端点忘了补 `_CALLS`」从**静默跳过**变成**红**——变异复验 M7 把那条键改名，红在字段表上。

按「写错会静默出错」排序的三条既有跨层口径：

- **两类判据不能互相顶替**。路由 / 依赖 / 响应字段取**运行时对象**（`app.routes` 递归叶子、
  `route.dependant` 依赖树、真打一发请求读回的键集）；错误码反过来**必须走 AST** 扫 `src/kb`。
  反过来做就查不出东西：2026-12-13 在同一份门禁文件上量到两个答案——AST 侧 **37** 个码，只跑
  `test_api_docs.py` 时 `AppError.__subclasses__()` 可见 **29** 个（盲区 8 个，`chunk_*` 四条 /
  `tool_*` 两条 / `vector_write_state` / `generation_unavailable`），带上 `walk_packages` 全量导入的
  `test_core_error_permanence.py` 再跑就是 **37** 个、盲区 0。同一个门禁、两个答案，
  集合大小**随本轮选了哪些测试文件变化**——用运行时枚举写「覆盖全部错误码」是一条恒绿的断言。
  步 I 的 `active_version_conflict` 恰好落在可见侧（`kb.main` → `api/documents` →
  `services/ingest` → `errors.py`），所以它漏不掉是运气；步 H 的 `chunk_nothing_to_index` 在盲区侧。
- **fixture 必须是文件库 SQLite**。`def`（非 async）端点跑在 starlette 线程池，而 `sqlite://`
  内存库**每条连接是一个独立空库**，线程池里那次读看不到建表连接的内容——症状是「端点 500」而不是
  「fixture 选错了」。
- **负断言要有同用例内的正对照，且别用排除串**。`whoami` 那条「只回计数」原先写成
  `.replace("**只回计数，不回主体串**", "")`——靠排除串维持的断言**两侧都是错的**：它会把一份正确的
  文档判红，又挡不住真漏了主体集。现在判的是**字段集合**（`refs` / `*_ids` / `*_refs` / `*_names`）
  并同时跑在文档表与真响应两侧，配 `ref_count` 等三个计数在场作正对照。

**改 `/readyz` 的响应会连带红这条门禁**（设计意图，且**这条绑定本轮才真的存在**）：
`docs/api.md` 的 `## 端点` 小节集合按运行时路由树双向对拍，`checks` 那张取值表则由
`test_the_documented_readiness_checks_are_the_real_ones` 拿真响应的键集对拍。此前那份文档末尾
写着「第 4 条把取值表与实际键集绑在一起」，而 `_documented_data_fields` 只取 `data` 顶层字段
（`{status, checks}`）——加一项依赖、文档不加一行**两道门禁都不红**，那句承诺是假的。
⑤ 加 `milvus` 时顺手把它做实。`README.md` 的「安全」与「测试与门禁」两节各有一份面向人的
同款说明，三处口径应当一致。

### 进程入口与身份接缝的跨层规矩（P6 第一轮：`core/db_sync.py` + `api/{identity,whoami}.py` + `processes/worker.py` + `main.py` + `api/health.py`）

零迁移、零新依赖、一个新 Settings 字段（`identity_source`）。补的是 P1→P5 攒下的那条主债：
**链路在库里能跑，但没有任何进程真的跑过它**——`run_worker` / `sink_for` / 心跳工厂 /
`dispatch_acl_change` 此前全零生产调用方，21 张表只有 4 张有 ORM writer（`chunk` / `document_acl` /
`ingest_job` / `audit_log`）。P6 第二轮受理层落地后这个数是 **6**（新增 `document` +
`document_version`，同写在 `services/ingest/intake.py` 的那个 unit of work 里；`services/parsing/docx.py`
里那个 `Document(` 是 python-docx 的类，不是 ORM 构造点，按类名清点时会被算进去）。其余各表仍只由
迁移建形。本轮仍**不做**业务端点：
检索、问答、授权写端、导入链路、四个未领 kind 的 handler 都还在后面（**这句到 2026-12-13 步 K 为止
已部分失效**，**同日步 O 再失效一次**，**同日步 P 与步 Q 各再失效一次**：`POST /v1/documents` 与
五个 kind 的注册都已落，`POST /v1/search`、SSE `POST /v1/chat/stream` 与三枚 `.../acl` 授权端点
也已挂上；**2026-12-14 步 W 再失效一次**——`GET /v1/jobs/{job_id}` 挂上，那枚回执坐标从此有读者；
**同日步 AA / AB 再失效一次**——`GET /v1/documents/{document_id}` 与 `GET /v1/documents`，
「上传之后没有任何端点读得回它」那一半补完；**同日步 AC 再失效一次**——
`DELETE /v1/documents/{document_id}`，它是 `document.deleted_at` 的第一个写者（此前该列零写者、
四处读，「软删」只存在于读侧）；**2026-12-17 P8 第一轮步 A 再失效一次**——知识库读写四枚挂上，
那句「知识库读写」从此不是欠账；**同日步 A-4 再失效一次**（`GET /v1/whoami` 从六键长成八键，
不是新端点而是既有端点扩格）；**2026-12-18 的历史读端两枚再失效一次**——
`GET /v1/qa-sessions` 与 `GET /v1/qa-sessions/{session_id}/messages`，它们是 `qa_session` /
`qa_message` 两表的**第一批读者**（写者是步 P 的 `POST /v1/chat/stream`；那张表从落形到这天为止
只有写没有读）。
所以那句「剩下的业务端点」今天剩下的是**文档重解析**那一族，加知识库软删与 `slug` 改道
（`docs/api.md` 文末「本轮未交付」点名），加 `REINDEX_ALL` 那一员——它连 handler 都没有，而它恰是重解析的载体，
**所以那枚端点今天落不成**：受理侧没有「重新解析一个已存在的版本」这件事的形状（`rules/ingest.md`）。
**文档读端与软删的口径 canonical 已随 2026-12-15 步 AF 落在本文件末节「文档读端一族与软删」**
（在那之前的两处是 `docs/api.md` 三枚小节的对外字段表与 `services/documents/{reads,removal}.py`
的模块 docstring——那两处仍是完整的逐列取舍与服务层推理，那一节只收跨层的那一面，不抄字段表）。
下面按「写错会静默出错」排序，完整推理在各模块 docstring 里，这里只留跨层的那一面。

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
- **`identity_source` 的第三档 `session`：已定案（2026-12-15 步 A'-3c）→ 已落地（2026-12-16 步 B'）**。
  登记那一天这份 Settings 只有两档——`disabled`（默认，**不看头**）与 `trusted_headers`（开发期接缝，
  也是永久的网关部署契约，**不是**「等真登录来了就删的临时件」）。第三档按上面那句「换的是凭据来源、
  接缝不动」加：凭据换成服务端会话（HttpOnly Cookie），**不用 JWT**——这个产品刚在「撤销立刻可见」上
  花过本钱（步 R 量过真 standalone 的撤后窗口、步 AC 给墓碑立了唯一写者），而 JWT 撤不回；
  `ActorContext` 装配、`_unknown_user` 那条不可枚举防线、`_CALLS` 那批端点门禁与 `whoami` 的键集闸
  **全部原样复用**，一字未动（兑现读数见下面「自建登录与服务端会话」那一节）。
  当年钉的三条落地时都成立，逐条补它的现量：
  ①**默认值没动**——`disabled` 仍是默认，加档不等于放开，红在请求上而不是红在配置上。
  A'-3c 那句「按档位各写一句的告警必须与 `README` 起栈一节同批改」兑现成
  `warn_identity_source`（**函数名从 `warn_trusted_identity` 改过**：旧名说的是「我们信了客户端自报」，
  `session` 档信的是我们自己签出去又读回来的行，两档警告内容不同，留旧名等于让读日志的人以为同一件事。
  `trusted_headers` 那一句**逐字保留**，所以它的既有变异复验不必重做）；
  ②**登录期与运行期故意不对称**——`resolve_actor` 在 `session` 档同样不判任何身份事实，
  一张现役票 + 一个已离职的人走的是那句 **403 不是 401**，判据仍只有 `principals_for_user` 一处；
  ③**零新提交点**——登录走既有 `get_session`、服务层只 flush，
  `tests/test_app.py::_COMMIT_QUOTA` 未改也未红（说的是**该步那一张表**；表里今天的键数在
  下面「问答流式端点」一节那条规矩 5 里）。
  仓内零限流这条没变：scrypt 本机单次 0.074s（同时是 DoS 放大系数），本轮裁决仍是
  **不落限流**、改为写死「界面与进程不得直接暴露公网」并把这笔债点名留在 `CLAUDE.md`。
- **身份接缝的唯一性靠类型兑现**（定案 3）：端点拿到的只有 `ActorDep`（一个 `ActorContext`），
  拿不到裸身份头。想绕过必须显式去读 `request.headers`，那一行在 review 里看得见。三条会写歪的：
  **形状闸排在查询之前**（`principals_for_user` 对非正 id 报 403，放它过闸就把客户端写法问题
  说成权限问题，而且已经烧了一次 `SELECT user`——用例因此断的是**调用次数为 0**，不只断状态码）；
  **绝不重复查询层已做过的裁决**（在这里补一句 `session.get(User, …)` 就把「不存在 / 跨租户 /
  软删 同句文案」那道不可枚举防线拆掉）；**判据与 ACL 侧刻意各写一份**（`principal_ref` 吃的是
  **我们库里存下的数值 id**（它拼的是 `<类型>:<十进制正整数>`，`everyone` 走占位符 `*`；
  2026-12-15 之前这里写的是「库里存下的 `external_id`」，而那张 `external_identity` 表已被
  `0006_im_layer_removed` 整表 DROP，措辞当场作废、**但两侧不对称的理由不变**），
  坏了报 409 修数据；身份头吃的是网络上来的字节串，坏了要在烧查询
  之前 422。真去 import 它，它抛裸 `ValueError`，而 `errors.py` 没有 `ValueError` 映射 ⇒
  一个 `x-user-id: abc` 会变成 500「服务内部错误」）。归一化只收 HTTP 已折掉的 OWS 与全 ASCII
  十进制；**不用 `str.isdigit()`**（全角数字返回 True 且 `int()` 照样认，于是全角的「1」与 ASCII
  的「1」成为同一个人的两种写法）。
- **身份头出现多次一律 422，不当「取第一条」处理**（`api/identity.py:_identity_value` 用
  `getlist` 量长度，2026-12-12 补）。`Headers.get` 取**第一个**匹配（fastapi 0.165.2 + starlette
  1.10.0 实测），所以网关若是**追加**而不是覆盖，客户端抢先塞一条 `x-user-id` 就挑走了身份。
  `warn_identity_source` 的 `trusted_headers` 那一句把「网关负责覆盖」当成部署前提，而接缝自己不验证
  它（步 B' 起这一族按档位各写一句，函数换了名字）——`whoami` 时代
  这只是看错计数，`POST /v1/documents` 起它写进 `document.created_by` 与 `owner_dept_id`，
  **归属伪造事后不可追**。判据按**次数**不按「第一条能否解析」：两条就拒，哪怕第二条是垃圾
  （实测旧写法下 `x-user-id: 3` + `x-user-id: zz` 仍拿到 200，第二条连合法性都不查）。文案里
  不回显值也不报次数——`error.message` 原样出到客户端，两者都是「我们读到了哪一条」的旁证。
- **401 与 403 不合并**（定案 5，新增 `UnauthorizedError`）。同理「缺头」与「开关关着」虽同为
  401，**话术要分开**：一个指向部署，一个指向客户端。反向的那一条同样要紧——「跨租户」与
  「不存在」**必须**同句，区别只在我们看得见，而看得见的人就能枚举。
- **`ValueError` 不是 API 面**（定案 6）。越过 pydantic 入口逃出来的 `ValueError` 是我方 bug
  （`require_naive_utc`、`ActorContext` 的等值与宽度、`principal_ref` 拒 slug），生产侧必须是
  500 + 异常日志：要改的是我们，不是客户端。翻成 422 会把运维支到「让调用方改参数」的死路上。
  `local` 那条例外**只是给直连进程调试的人少绕一步**，不是对外契约，也不随 `staging` 开放
  （`tests/test_app.py` 三个 env 拉在一起对拍，并断两个非 local 的响应里看不见异常原文）。
  同族收口还有两处：响应信封只有一个构造点（按 AST 数 `JSONResponse(...)` 调用点，全仓唯一，
  本文件此前那段手拼的 `JSONResponse` 恰好长得对——「恰好对」正是漂移的开始），
  以及 `x-request-id` **先验形再当关联键**（不合格的丢弃并自生成，不拒请求也**不截断**：
  截断在响应上看不出问题，坏在关联键上——两个带同一长前缀的请求会在 `audit_log.request_id`
  上并成一行。M8 用「同一超长输入发两次必须拿到两个不同 id」挡它）。
- **入口不住 `workers/`，也不住 `tools/`**（定案 7）。新目录 `src/kb/processes/` 与 `tools/` 的
  分工是**生命周期**：一次性运维命令 vs 被 supervisor/k8s 管的常驻进程。落 `workers/` 会撞那两道
  扁平 glob 门禁（Settings 禁 import + 事务配额表），而入口的第一职责恰是「把 Settings 翻成标量」——
  `build_embed_handler` 收三个标量而不是配置对象，正是为了让那道门禁成立。`tests/test_process_worker.py`
  因此有两条自己站的新门禁：`test_the_worker_gates_do_not_reach_the_entry_layer`（三个事实一起断，
  缺一个就退化成装饰：`workers/` 按那套判据干净、`processes/` 按同一套**不干净**且本入口正是
  offender、旧配额表的键全在 `workers/` 里）与那条按 AST 断入口事务边界的闸
  （2026-12-17 步 D' 起名为 `test_the_entry_layer_opens_at_most_one_transaction_and_never_rolls_back`，
  判据从「一律 `(0, 0)`」换成按文件点名的 `_ENTRY_TX_QUOTA`，`worker.py` 那一格仍是 `(0, 0)`
  而 `bootstrap.py` 登记 `(1, 0)`；缺表项按 `(0, 0)`，所以新增第三个入口默认红。
  **原句「入口不 commit 也不 rollback，提交点仍归 `runner.py` 那两处」对 `worker.py` 一字未改地为真，
  对整个目录不再为真**——那条 `(1, 0)` 是显式裁决，不是配额表漏了它，
  口径与「为什么不落 `tools/`」写在 `src/kb/processes/__init__.py` 模块头）。
- **worker 退出码三态 0/1/2，且 1 与 2 不合并**（定案 8，沿用 `tools/reconcile_index.py` 那族）。
  **1 的含义必须只有一个**：让编排器重启它（连续故障到上限）。与 2（装配失败：配置无效 /
  索引客户端开不出来 / handlers 装不出来 / `--worker-id` 打错）合成一个非零码，就分不清
  「该查配置」还是「该查运行时」，而这两种排查的人不一样。停止通道照 `loop.py` 的处方：`threading.Event` +
  信号处理里 set + `sleeper=Event.wait` 包装——缺这层包装，shutdown 的延迟下界是轮询间隔，
  而 SIGTERM 会被当成一次基础设施故障计进预算。**心跳默认关**：`EMBED` 的单批超时在 `run_call`
  层而**整作业没有总预算**，此时开心跳就是把「卡死一行 900 秒被回收」换成「永远卡在那儿且看起来
  活着」；开与关都必须注入**工厂**而不是 Session。**未领 kind 必须逐个点名**（启动一次、退出一次，
  一块 `## UNCLAIMED JOB KINDS` 输出 + 按**数量**断言在场的那几员）：`claim_next_jobs` 的 `kinds` 取
  注册表键集，未注册的 kind 的 job 不会被领走也不报错——这正是「导入莫名卡住」的形状。
  **2026-12-13 步 K 起名单收到一员**（此前四员 PARSE / CHUNK / INDEX / REINDEX_ALL）：只剩
  `REINDEX_ALL`，它连 handler 本体都没有，所以这一条从「导入链卡在这里」变成「全库回填没有入口」。
  数量断言是**字面量**，改注册表不改它就红——而反过来的红形状（少注册一格）另有
  `tests/test_job_chain_closed.py` 那条「注册 ⇒ 有生产者 / 被排 ⇒ 有 handler」的双向守卫，两者不重叠：
  前者数的是「还剩几个没人领」，后者数的是「某个 kind 有 handler 却永远排不出来」。
- **注册表现在五格，而入口是 Settings 的唯一翻译点**（2026-12-13 步 K）。三条只在入口成立的口径，
  完整推理在 `processes/worker.py:build_handlers` 的 docstring 里：**`bucket` 取
  `Connections.store_bucket` 而不是 `settings.s3_bucket`**（桶名口径的唯一来源是
  `ObjectStoreConfig.from_settings`，两处各读一次会漂，漂了的表现是 PARSE 去一个不存在的桶里取原件、
  报「对象不存在」，看图的人以为文件被删了）；**`store` / `bucket` 只给真读对象存储的两跳**，
  INDEX 一格连 `client` 都不收（「接线员觉得对称」的典型产物是多给两个没人读的参数，而签名从此骗人）；
  **`embedding_model` / `embedding_dim` 取 `embedding_spec_from_settings(...)` 而不是再读一次
  `settings.embedding_model`**（`EmbeddingSpec.__post_init__` 是「声明维度与实际向量长度」这条判据的
  唯一探测器）。三条各有用例（`tests/test_process_worker.py`）：
  `test_the_bucket_handed_to_parse_is_the_connection_bucket_not_the_setting`（按「注入桶名 ≠
  `settings.s3_bucket`」构造差异，断传进 builder 的是前者）、
  `test_only_the_hops_that_read_objects_receive_the_store`、
  `test_the_vector_coordinates_come_from_the_spec_not_a_second_read`。
- **退 2 兜不住「数据库连不上」，这条是真跑炸出来的（2026-12-11）**：`build_sync_engine` →
  `create_engine` 是**惰性**的（不发 SQL），而 `open_connections` 只在 `open_client` 那一步真建连接，
  所以 MySQL 不可达时装配**成功**、失败发生在循环里。形状分两种：`--max-rounds 1` → 退 **0**
  加 `failures=1`（`stop_reason=ROUNDS_EXHAUSTED`，`exit_code_for` 只看 stop_reason，看不见失败数）；
  常驻跑 → 连续故障到上限 → 退 **1**。前者是读退出码的人会踩空的那一个：**它把一次库故障说成善终**。
  本轮**不加 preflight**（一次失败连接分不清「口令错（1045）」与「依赖还没起来（2003）」，
  preflight 只是退得更快；区分那两件事的凭证在 `last_failure` 的错误号里，不是退出码能代答的），
  改的是把「2 = 连不上」这句话限定准确（`main()` docstring 与本节）。所以口径是：
  **0 只说「跑过循环且没被故障预算判死」，要说库通不通得读 `failures` / `last_failure`。**
- **readiness 的 critical 集是两个，且 `absent ≠ degraded`**（定案 9，本轮**两处改对外语义**之一）。
  MySQL 与 Milvus 都是 critical：任一失败 → 503 + `degraded`。索引项三值
  `ok / absent / error: 类型名`，其中 **`absent`（集合还没建）记为可用**——全新部署在第一次导入前
  本来就没有集合，判成 degraded 会让编排器**永远不放行一个完全正常的实例**，而那个形状（服务健康、
  集合未建、一直 503）比集合名配错更难排查。`absent` 同时**原样出现在响应体里**（不折进 `ok`），
  否则「集合名配错」这套永不索引的部署会恒绿（R5）。判据是**连通性**（一次 `has_collection`）：
  schema 漂移（`schema_drift_issues`）**不进** readiness——那是「要重灌」的运维决定，不是流量开关。
  三条结构口径同样是承重的：**两个检查都跑完才裁决**（只报第一个坏掉的依赖会让一次 MySQL 故障
  把索引也坏了这件事藏起来；变异锚点要选「在 mysql 的 except 分支里直接 return」那种真早退形状——
  把 `checks[INDEX_CHECK]` 改成 `.get(..., "ok")` 是**等价变异**，键恒在场、默认值永不生效，
  本轮第一次就是这么撞空的）；**失败值只有一个写法**（`_failure()` → `error: 类型名`，冒号后有
  空格沿用既有 mysql 行；pymysql 与 milvus 的原文里都躺着 `'kbadmin'@'10.0.0.3' (using password:
  YES)`，集合名也只进日志不进响应体）；**探针在请求期求值、`None` 读作「用真默认实现」**
  （若 `None` 读成「不探」，忘记接线的部署会把「索引连不上」一路报成 ready——留静默绿灯比多一项
  critical 危险得多；装配期求值则会让 `create_app()` 就 `open_client`，Lite 分支 mkdir 并打开
  `.db` 句柄，把每个建应用的用例耦到索引层，而 Lite 的单写者约束让用例互咬）。
- **`/readyz` 不走 `get_session`**，且是 `def` 不是 `async def`。前者因为那个依赖正常返回前会
  `commit()`，而「探测失败」在本端点里是被 catch 住的**正常返回**路径，于是对着已坏的连接再
  commit 一次，第二次异常没人接，**503 变成 500**——503 是「我知道哪个依赖坏了」，500 是
  「探针自己挂了」，运维处置完全不同，且响应体会从 `checks` 变成通用信封，恰好丢掉这份报告唯一
  有价值的部分。RustFS **有**客户端（`services/storage/s3.py`），且步 E 起 `POST /v1/documents`
  每请求开一个——它比第一轮更贴近链路，却**仍然不进** readiness，而理由**换了**（别再把两轮说成
  同一条）：第一轮那句是「检索链路不需要 IR 回读」，今天这句是「`/readyz` 回答的是这个实例现在
  能不能服务**查询**，而对象存储只在**写路径**上」。把它算进 critical，一次 RustFS 抖动会让一批
  查询完全正常的实例拿到 503 被摘出流量池，恰好制造它本想防的那种不可用；上传侧的失败另有归宿
  （502 `upstream_error` + 整条回滚）。**读路径哪天用上 IR 回读，这条要重判。**
  Redis 仍无客户端，接入队列/缓存那天**必须在这里补探测**，否则 Redis 挂掉实例仍显示 ready。
- **`whoami` 不回主体串**（定案里唯一的新端点，也是接缝的第一个真消费者，销 R2 的一半）。
  主体集那一半只有计数：`dept_count / label_count / ref_count` 而不是 `refs` / `dept_ids`；
  吐拼好的串或部门名等于交付一个「拿一次请求枚举某人部门与标签集合」的接口——那与本轮刻意挡住的
  可枚举性同形。计数够回答「他为什么看不到这篇」的**前半句**，后半句要的是后台的授权链路。
  它同时也是唯一能在真 MySQL 上把「头 → 主体集」整条链跑一遍而**不留脏数据**的形状。
  **2026-12-17 步 A-4 把这一条的措辞从「只回计数」收窄**：那是当时端点确实的全部形状（六键），
  而它今天八键，多出的是调用者自己那两格展示事实 `role` / `display_name`。
  上面那句论证**一字未改**，变的是它的射程——两格不是集合也不是坐标，不来自主体展开，
  所以不重开差分枚举；把它写成「只回计数」反而会让下一位以为加字段=破坏防线。
  连带两件会静默：①本端点**从此读 MySQL**（`services/roster/users.py:read_actor_facts`，
  无锁回显读，取向与 `guards._require_role` 的判定读相反，三条差别写在 `users.py` 口径九——
  **别「顺手统一」成锁定读**，那是把全站最热的只读端点排在管理员 PUT 的行锁后面）；
  ②这一族有**三道闸、两种答案**，别当成一道（2026-12-17 步 A-4 当场量到，各用一发变异复验）：
  `tests/test_api_identity.py::_WHOAMI_KEYS` 是键集字面量、加字段必红；
  `tests/test_api_docs.py::test_the_documented_response_fields_are_the_real_ones` 是**双向**字段表对拍，
  代码多回一格而 `docs/api.md` 没写**也红**（当场拿一枚 `zzz_extra` 量到，所以本步同步文档不是自觉，
  是被闸推着走的）；只有 `test_whoami_records_only_the_counts` 那族按字段名的**负断言**抓不到它们
  （`role` 与 `display_name` 都不落在 `refs` / `*_ids` / `*_refs` / `*_names` 上——注意是 `_names`
  而非 `_name`，复数后缀是那条量具的形状，别把它当成宽匹配）。
  **连带一条名字债**：那枚闸叫 `..._records_only_the_counts`，从 A-4 起只描述闸不描述端点，
  没改名是因为 `docs/progress/p7-round2.md` 按这个名字引了一条 dated 读数——按函数名引证据的
  代价第一次落在**改名**这一侧，判据与措辞写在那发用例的 docstring 里。
- **本轮仍零生产消费者的（不是遗漏，是范围）**：`dispatch_acl_change`（授权 REST 属 P6 后续轮、通讯录回调属 P7。
  **2026-12-13 步 I 更新**：第一个生产调用点在 `workers/hop_index.py`，那一跳当时没注册也没有生产者；
  **同日步 K 更新**：两个调用点（另一个是 `services/ingest/intake.py`）且五个 kind 全部注册，
  本项**从这份清单里划掉**——授权写端与通讯录回调仍缺，那是「改权限」那一侧，口径见
  `.claude/rules/ingest.md` 与 `.claude/rules/acl.md`；
  **同日步 Q 更新**：「改权限」那一侧也落了，派发点到**四处三文件**（新增
  `services/acl/grants.py` 的 `add_grant` / `revoke_grant`，`tests/test_job_chain_closed.py`
  那张清单同步改口，它是按 AST 数调用点的，不改会红），只剩 P7 通讯录回调。
  **2026-12-15 步 A'-3c 作废这一句**：三家 IM 整族移出范围后那一路换了名字，兑现方是本轮步 C' 的
  `services/roster/` 写端；派发点仍是**四处三文件**，而九档触发点里只有四档有生产发射方，
  分档读数与判据的 canonical 在 `.claude/rules/acl.md`，这里不重复。
  **2026-12-16 步 C' 落地，而它一个作业都不派**——上面那半句「兑现方是步 C' 的名册写端」被步 C'
  自己否证：组织变更走查询期现算，四档**依然零发射方**（那是判定不是漏接，三枚 AST 闸钉住）。
  本条的沿革链因此到步 C' 为止是三次改口，**别停在 A'-3c 那句就读成「步 C' 会派发」**）、
  outbox 三 topic（仍零生产者）、`qa_message` / `qa_session` / `feedback` 落库（`degraded_codes`
  的**列**已由迁移 `0004` 就位，缺的就是这张表的 ORM 写者。**步 P 更新**：`qa_session` / `qa_message`
  的写者已就位，`feedback` 仍零写者）、SSE 外吐
  （加 `on_delta=` 即可，返回类型不用改。**步 P 已落**，见下面问答流式端点一节）、metrics 端点、
  认证 / 限流 / CORS 中间件。`services/agent/ledger.py` 那句「commit 时点由 `core/db.py` 的 `session_scope`
  说话」本轮已改指 `core/db_sync.get_session` 与 `workers/loop.run_once`。
  **2026-12-16 步 B' 从这份清单里划掉两项，并否证原句里的一处因果。**
  划掉的是 `RequestMeta`（原话「`ip` / `user_agent` 两列已在 `audit_log` 上、零迁移，缺的是
  『写审计的那一轮』」——那一轮就是步 B'：`api/auth.py` 是 `audit_columns()` 今天的**唯一**生产
  调用方，现量 `grep -rn audit_columns src/` 只有定义与那一处）与「认证」（第三档 `session` 已落地，
  见下面「自建登录与服务端会话」那一节）。**清单里没划掉的是限流与 CORS**——限流本轮明令不落，
  CORS 至今零客户端会需要（还没有浏览器面）。
  被否证的是那句的**因果**那一半：原文写「`ledger.py` 的 commit 时点**因此**仍是契约而非既成事实」，
  而那句的成因从来是「生产里还没有任何端点走 `record_tool_traces`」（那张图没有路由，
  步 A'-3d 量到过同一条），与 `RequestMeta` 有没有消费者无关——**两件不相干的事被一个「因此」
  焊在了一起**，于是其中一件兑现时会把另一件一起读成兑现。步 B' 之后 `audit_log` 有了写者而
  `record_tool_traces` 仍没有调用端点，所以「契约而非既成事实」对 `ledger.py` **依旧成立**，
  只是它从此只由自己那条理由撑着。
  **2026-12-19 P8 第一轮格 3 把最后那半句的前置否证了**（追加，不覆掉上面的沿革）：
  `api/chat.py` 的 `mode="agent"` 那一档调 `services/agent/assembly.build_agent_nodes`，
  于是 `nodes.py` 在批边界走的 `record_tool_traces` **第一次有了 HTTP 侧调用端点**。
  「那张图没有路由」这句从这天起为假（现量判据换一条：
  `grep -rn "services\.agent" src/kb/api/` 命中 `chat.py`，格 3 之前命中 0），
  而「`audit_log` 的写者分两族」这件事的形状也变了——`api/auth.py` 仍是唯一写 `ip` / `user_agent`
  那一族的调用方（`audit_columns()` 的调用式命中没扩），多出来的一族只带 `request_id`。
  「契约而非既成事实」因此**不再成立**：commit 时点现在由 `get_session` 与 `chat.py` 答案线程那两处
  实际决定，取舍写在 `chat.py` 模块 docstring 第五节第二条（随答案同批，回滚带走轨迹），
  钉它的是 `tests/test_api_agent.py` 里那发「答案行 INSERT 失败」的用例。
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

### 第一个带请求体的写端点（P6 第二轮步 E：`api/{documents,deps,storage}.py`）

零新迁移、零新装包（只把原本经 `mcp` 传进来的 `python-multipart` 提为直接依赖）、一个新注入缝
（`create_app(object_storage=...)`）。补的是「链路有第一个可测入口」。下面按「写错会静默出错」
排序，完整推理在各模块 docstring 里，这里只留跨层的那一面。

- **配置在本应用里只有一个读法：`request.app.state.settings`。HTTP 侧现在零个 `get_settings()`
  调用点**（2026-12-12 把最后一个——`/healthz` 的 `env`——摘掉，它此前会读进程级缓存那份，于是
  注入 `app_env=production` 的应用回答 `local`）。`get_settings()` 只许留在两个进程级去处：
  `main.create_app` 的默认值与 `processes/worker.py` 的入口。理由不是风格：`create_app(settings=...)`
  是**测试与多实例**唯一的注入缝，任何一处走缓存，那类注入就被静默顶掉，而绿着的用例只是在
  断言另一份配置。新增端点一律走 `request.app.state.settings`（用例见 `tests/test_app.py` 的
  `test_healthz_reports_the_settings_this_app_was_built_with`，它按「注入值 ≠ 缓存值」构造）。
- **上传上限只有一个来源**。`documents.py:_upload_cap` 读一次 `request.app.state.settings`，
  往下递给两道闸与 `accept_upload`。写成两个来源（端点自己读一次、intake 再读一次）会漂移成
  「上传上限」与「解析上限」两种说法——而它们是**两个配置项**。变异 M9 换成
  `get_settings()` 就红在预检用例上（同上面那条，`api/health.py:readiness` 一直是正确读法）。
- **三道闸职责不重叠，缺任何一层留下的都是一个静默的放大面**。声明头那道挡「过一个界还继续做功」，
  可绕（把头改小即可）；有界读那道挡内存，是权威；multipart 形状闸
  （`max_files=1` / `max_fields=2` / `max_part_size=4KiB`）管的是**个数与形状**——大小闸管不到
  「一千个小文件各建一个临时文件」，反之亦然。`max_files=1` 的理由不是省内存而是静默：两个 `file`
  部件时 starlette 给两条同名项、FastAPI 取最后一条**不报错**，于是「客户端以为传了两份」而库里
  只有一篇，回执还是 200。
- **两道大小闸都不挡「体被写到磁盘」**，这是本机实测不是推断（starlette 1.10.0）：
  `get_request_handler` 先 `await request.form(**limits)` 再解依赖，`MultiPartParser` 给每个文件
  分块建 `SpooledTemporaryFile(max_size=1MB)`——端点第一行跑起来时整份上传已在临时文件里。
  starlette 确实有能在字节上盘前断的原生 `max_body_size`，**本轮刻意不用**，实测两种下场都不是统一
  信封：`text/plain` 的 `Content Too Large`（responder 自答）与 FastAPI 默认的 `{"detail": ...}`
  （头谎报得小时，异常从 form 解析里冒出来被内层 `ExceptionMiddleware` 接走）——调用方按
  `error.code` 分支会拿到一个没有 code 的 413（规矩 20）。收进信封要自建 ASGI 中间件，属后续轮；
  在那之前**磁盘上界归网关**（`client_max_body_size` 那一类），而「配没配」是部署事实、本仓无证。
  别把「内存有界」说成「字节有界」。
- **413 的判据与文案只有一处，两道闸共用**（2026-12-14 步 S 清掉第二轮的 M′——此前这几句只活在
  `api/deps.py` 的模块 docstring 与台账里，本文件只有上面那条）。产地是
  `services/ingest/intake.py:require_within_upload_cap`；「它为什么为这件事公开」与「写两处会漂成
  两种说法」canonical 在 `rules/ingest.md` 末尾那条，这里只补 HTTP 侧那半句：预检与有界读**共用它**，
  于是同一个用户可见条件只有一个码（`payload_too_large`）与同一句话，两条用例各钉一侧
  （`test_the_verdict_and_the_message_come_from_the_same_gate`、
  `test_both_gates_share_one_code_so_clients_see_one_condition`）。
- **`api/deps.py` 余下四条口径的坏法全是「不报错」**，推理与量级算在那份 docstring 里，这里只留名字、
  用例与跨层那一句：非正的 `max_bytes` 两道闸**同形**抛裸 `ValueError` → 500——只让一道炸的话，
  坏配置暴不暴露就取决于「这次请求带没带 `Content-Length`」（`test_both_gates_refuse_to_judge_a_nonsense_cap`）；
  **声明值不参与任何预算**，不预分配、不当预期长度，否则一次谎报就让我方按 10GB 备缓冲，内存峰值
  只由上限决定，「过线即断」那一块的过冲上界由 `test_the_cap_stops_reading_at_the_line` 钉；
  **读不懂的头当没有**，不新增 400，数字判定用 `[0-9]+` 而**不是** `\d+`（与上面身份头那条同一课）；
  有界读**先 `seek(0)`**，漏掉的下场不是 413 而是空体 → 422「没有可检索内容」，排查的人会去查那个
  文件而不是查我方（`test_it_rewinds_before_reading`）。
- **`MULTIPART_FRAMING_ALLOWANCE_BYTES = 1MiB` 按字面值钉住**
  （`test_the_framing_allowance_is_pinned_and_small`；为什么是这个量级、不给余量会误伤谁写在
  `deps.py` 那条常量注释里，别在这里重述）。跨层只有一件：**调大它是让预检整条形同虚设的最短路径**，
  所以钉字面值而不是只钉行为。**`reject_oversized_request` 的返回值今天没人接**（成功路径留痕属
  入口观测那一轮）——那是留给调用方的选择，别读成「已经有人记了」。
- **注入缝在请求期，不在装配期**（`api/storage.py`）。`ObjectStoreConfig.from_settings` 在凭据
  为空时**构造期**就抛裸 `ValueError`（access ≥3、secret ≥8 字节），所以 `create_app()` 期间碰它
  就等于「装配一个应用要先配好对象存储」——`make test` 全体变红且红得莫名其妙。三条与
  `index_probe` 一字不差的规矩：`None` 读作「用真默认实现」不是「关掉这一项」、不挂 `app.state`
  常驻、`close` 走 `finally`。**「失败请求也关」是这个依赖存在理由的一半**，而它在 404 那条路上
  才有用例守着（变异「把 `close` 挪到 `yield` 之后、去掉 `try`」只有那条红）。
- **`BIGINT_SIGNED_MAX` 是单一真值**（`db/models/common.py`），`api/identity.py` 与
  `api/documents.py` 两个消费者共享，别在各自模块再抄一遍字面值。理由是本机实测反直觉的一条：
  越界的 `kb_id` **不是 404**——`2**70` 在 SQLite 绑定参数期就抛 `OverflowError: Python int too
  large to convert to SQLite INTEGER`（从 `cursor.execute`），不在 `AppError` 映射表里 ⇒ 用户侧
  500（规矩 21 的反面：这不是客户端能造成的形状，是我方让一个客户端笔误走到了驱动层）。
  于是 Form 字段的上下界都要挡：下界 `gt=0` 挡 `require_positive_id` 的裸 `ValueError`，
  上界 `le=BIGINT_SIGNED_MAX` 挡这个 `OverflowError`。
  **真 MySQL 那一半已于 2026-12-14 步 W 量掉**（`tests/test_api_jobs_mysql.py::test_an_out_of_range_coordinate_matches_nothing`）：
  `id = 2**70` 既不报错也不截断，谓词**恒不成立** ⇒ `count(*) = 0`，于是窄读走「查无此行」那一支。
  两方言对外都是 404，但**理由不同**：SQLite 必须靠 `_is_plausible_id` 那道闸短路才到得了 404，
  MySQL 不短路也是 404——所以那句「上界是为了挡 `OverflowError`」只对替身成立，别把它写成
  「上界是防截断」；上界与短路两侧各挡一次，不互相顶替。
- **成功码恒 200，新建与去重命中同形**。调用方要分支的是「有没有新作业要等」，那个事实住在
  `data.deduped` 与 `data.job_id` 里；把布尔事实编码进 200/201 是让每个客户端写一遍状态码分支
  还看不出为什么。响应体九个字段就是 `IntakeResult` 的字段顺序（`dataclasses.asdict`），所以
  「加了个字段」在 `docs/api.md` 与两个门禁用例里同时可见。
  **`asdict` 直出=端点没有第二道渲染层**，这是步 R（2026-12-13）中性化后新长出来的一条依赖：命中支
  把库内四列置 `None` 只由 `IntakeResult.__post_init__` 守着，端点不再判形状，所以「改响应字段」这类
  改动要么落在服务层的构造期、要么根本没人守——别把它当成普通的模板渲染点顺手加判断。
  同一条原因也让**九键形状不许改成「命中时少几列」**：`test_api_docs.py` 比的是键集，删字段在文档、
  门禁、客户端三处都静默。**200 只代表受理**，而这句话的含义在 2026-12-12 步 G 之后**换过**：
  四个 hop 如今都已注册、整链也在真依赖上跑通过（步 K / 步 L），所以它说的不是「还没人跑这一跳」，
  而是「跑是异步的」——回执落下时版本仍是 `parsing`，检索侧要等 INDEX 结算才召得到那一版；坏文件
  会在某一跳落 `rejected`（`rules/ingest.md`：受理层的闸门挡不住「内容坏而声明自洽」的文件），
  于是 200 从来不等于「这篇最终会进索引」。**这句末尾原本还写着「读 `job_id` 进展的端点今天仍
  不存在」，那句到 2026-12-14 步 W 就不再成立**：同文件下面的「作业进度读端」一节明写
  `GET /v1/jobs/{job_id}` 已挂上、回执坐标从此有读者——**同一份文件内自相否证**，与步 Y 收窄的
  `workers.md` 那处同族，按「改文档不改代码」摘掉旧断言。
- **端点只做翻译**：读形状、量字节、把配置翻成标量、把 `IntakeResult` 渲染成信封、把表单字段挡在
  pydantic 里。业务判断一件不放这里（`accept_upload` 收的全是标量）。本端点的提交点仍是
  `get_session` 那一处——**2026-12-13 步 P 起 HTTP 侧一共两处**（另一处是 `api/chat.py` 的答案线程，
  见下面问答流式端点一节），但**这一处没有多出来**，别把那句「两处」读成「端点里也可以自己 commit」。
  变异 M3（受理层提前 `commit()`）红在「存储失败整条回滚」那条上，那是本轮
  唯一守着这条边界的用例。
- **`kb_id` 不给默认值**：实测带默认值的 Form 字段遇到空串读成「未提供」而静默用默认值
  （`kb_id=""` → 200 且落进默认那个库）。把一个客户端笔误变成一次错误写入的形状，本轮已排掉。
- **multipart 解析器现在是直接依赖**（`pyproject.toml` 的 `python-multipart`）。它此前只经
  `mcp` ← `langchain-mcp-adapters` 传递进来（`uv.lock` 里除本项目这条外没有第二个提供者），而
  MCP 未排期——一个用不到的包在给上传端点供地基。缺它的形状本机实测过（假 import 钩子挡两个名字）：
  `import fastapi` 不炸（starlette 把那段 import 包在 `try/except ModuleNotFoundError` 里，两级
  fallback 后置 `None`），带 `File(...)` 的路由在**装饰期**抛 `RuntimeError`
  （`fastapi/dependencies/utils.py:142:ensure_multipart_is_installed`），`import kb.main` 死在同一处
  ⇒ 起进程当场装配失败。所以这里不是「静默 500」而是「起不来」，提正它属**依赖卫生**（同 `lxml`：
  直接用的必须直接列，别跟着别人的版本漂）。哪天动 `Form` / `File` / `UploadFile` 之外的传输层依赖，
  记得这条理由只绑在 multipart 上，不要外推。**用 import 钩子量「缺包」时抛的必须是
  `ModuleNotFoundError`**：抛裸 `ImportError` 会让 starlette 那两个 `except` 接不住，于是量出一个
  不存在的场景（本条第一版就是这么错的，读数见 `docs/progress/p6-round2-readings.md`）。
- **multipart 的部件头有上界，且不在我方**：`python_multipart.multipart.DEFAULT_MAX_HEADER_SIZE`
  = 4096+128（本机 0.0.34 直接读到），实测一个部件塞 5MB 头 → **400 `http_error`
  "Invalid multipart data."**（统一信封，`error.code` 在）。所以「解析器把无边界的头喂给我方」
  不成立；未量的只剩「一个部件带很多条头」的**总量**（每个 4KB 级、条数无上限）。别把这条读成
  「部件头是零成本」——它只是有界。
- **步 E 欠的两条已在真栈上销账（2026-12-13 步 L）**：(a) 真 MySQL 上的越界 `kb_id` 既不是
  1406 也不是 1264，而是 `NotFoundError`（先撞「查不到那行」），`document` 一行没多——所以端点
  那道 `le=` 保留的理由是「`ValueError` 不是 API 面」，不是「MySQL 会截断」；(b) `api/storage.py`
  的请求期开与关第一次跑在真客户端上（`test_mainline_stack_server.py` 的 HTTP 夹具**刻意不注入**
  `object_storage`）：真 POST 200 之后同一进程里的后续作业仍打得通桶，说明 `finally` 里那句
  `close_client` 关的是请求自己那个客户端，没碰 worker 从装配根拿的那一份。**这条不是给
  `api/storage.py` 补覆盖率**——它默认路径上仍是替身级，只有那条受门控的用例才有真读数。
- **仍然未验的（别读成服务端已验）**：客户端在响应开始前断开（anyio 取消）时依赖 teardown
  是否仍关连接——`TestClient` 造不出来；网关有没有配自己的字节界。逐条与读数见
  `docs/progress/p6-round2-readings.md` 的「步 E 的读数」与「步 L 的读数」。
- **第三件已有读数，且它换了结局（2026-12-14 步 V 首量 / 2026-12-15 步 AE 改掉，
  `tests/test_api_documents_race_rustfs.py`）**：并发上传同一份文件时**没有唯一约束出场**——
  `document.file_sha256` 上只有普通索引（`ix_document_file_sha256`），且 AE 之后仍**直接读
  `information_schema.statistics` 的 `non_unique` 证它非唯一**（不引建形语句，审的是这座库此刻的形状）。
  步 V 当时量到的是竞态两发各拿不同 `version.id`、于是 PARSE 幂等键也不同、`uq_ingest_job_tenant_dedupe_key`
  一次都没被撞：两篇文档（12101 / 12102）同一枚摘要、四条作业键、B 的往返 0.140s
  （远小于 2s 锁超时上界 ⇒ 两发之间没有任何锁参与）、**零 500 零报错**。**那句「200 与库里多了一篇在
  并发下同义」到步 AE 为止不再成立**：`_has_duplicate` 换成两条单表锁定读后，后到的那一发排到锁超时、
  拿 500 `internal_error`，库里停在 1 篇、PARSE 键 1 条。代价是并发命中的调用方拿到的是**通用 500 而不是
  可分支的话术**——本轮裁决不加新错误码，只登记暴露面（判据与「翻成 503/409」那条出路都记在
  `rules/ingest.md`「受理侧的去重窗口」那节，此处不重述）。同批否证一条误读：挡住之后去重**没废**
  ——A 提交后第三发顺序重传照样 200 命中、库里停在 1 篇，所以这条路上结构性没有 1062，兜底的也不是
  唯一键，是**窗口里那把锁**。

### 第一个查询侧端点（P6 第三轮 步 O：`api/{search,wiring}.py` + `llm/wiring.py`）

零迁移、零新依赖、三个新注入位（`create_app(index_client=…, embedder=…, reranker=…)`）、
一个真读上游的业务端点 `POST /v1/search`。它把 `services/retrieval` 从「只有一个 agent 工具消费者」
接进 API 面。按「写错会静默出错」排序：

- **六个缝都读作「没注入 = 用真默认实现」，且装配期一个都不开**。后三个的开点在 `api/wiring.py`：
  `BailianEmbedder` / `BailianReranker` 在空 key 上是**构造期**抛 `RuntimeError`、`open_client`
  会真建 grpc 连接，任何一处挪到 `create_app` 就让「装配一个应用」变成一件必须先配好百炼才能做的事
  （`make test` 全红且红得莫名其妙）。钉这条的用例是
  `tests/test_api_search.py::test_assembling_the_app_opens_none_of_the_three_seams`（三缝一起）与
  `test_a_failed_search_still_closes_the_index_client`；**`tests/test_health.py` 那条只钉
  `index_probe` 一格，本轮刻意不回填**——同一个形状在两处断就是两个真值源，改缝时必然只改一处。
- **没有第四个 `chat`**。`BailianChatClient` 的消费点是问答端点（步 P），在这里开一个没人读的
  注入位就是让 `main` 的签名先于链路对外承诺一个还不存在的能力（`create_app` docstring 明写）。
  `index_client` 的标注是 `object` 而不是 `MilvusClient`：`retrieve_by_text` 收的就是 `object`
  （真服务端与 Lite 是两种结构兼容的客户端），收窄会逼出一条 cast。
- **`resolve_profile` 排在任何 RPC 之前**（端点第一行）：档位决定重排模型与最终条数，而
  `retrieval_config_error`（500）这类「装配就错了」的判定必须早于烧掉一次 embedding。
  判据与「为什么住 `api/` 不住 `services/`」见 `.claude/rules/indexing.md` 的读侧一节。
- **四条对外口径**（完整推理在 `api/search.py` 的模块 docstring，这里只留名字）：
  `top_k` 是端点侧截断，**绝不塞进 `RetrievalConfig.rerank_top_n`**（`ask.py` 先套 config 后
  `applied_profile`，塞进去会被档位的同一个字段静默顶掉：客户端说 3 条、响应给 5 条、零报错）；
  命中的 `title` 与 `snippet` 来自 **MySQL**（`load_citations`，与问答层同一份八闸判据，于是
  「`/search` 召得回而 `/chat` 引不了」在结构上不存在）；**丢弃只报分布不报 id**（`dropped`
  是 `{原因: 条数}`——被摘掉这件事本身泄露那行的存在）；`visibility` 与 `principals` 不外发。
  `SNIPPET_MAX_CHARS = 240` 必须与 `snippet_truncated` 同时出现（规矩 10：截断不许静默）。
- **`strict=True` 与可空写法都是承重的**，不是风格：pydantic v2 宽松模式把 `[true]` 静默变成
  `[1]`，于是 `ask.py:_positive_ids` 那道专门挡 bool 的闸**在 HTTP 边上来不及拦**（拿到时已是 1）。
  可空必须写 `Annotated[int | None, Body(...)]`，写成 `Annotated[int, Body(...)] | None` 是坏形状
  （FastAPI 0.165 实测：`top_k: 0` 不报 422 而是 200 且值为 `None`——**约束随联合类型一起失效**，
  越界请求被读成「没传」，正是这一族最怕的下场）。列表**元素**标 `Field`、顶层标 `Body` 同理：
  顶层标 `Field` 会被推断成 query 参数，同一个字段在两个位置都能传而 OpenAPI 只描述一处。
- **缺凭据不翻译成业务码**：`require_dashscope_key()` 抛裸 `RuntimeError` → 500 `internal_error`
  （原文只进日志）。与 `api/storage.py` 的 `ObjectStoreConfig` 空凭据抛 `ValueError` 同形：
  「部署没配好」不是客户端能分支的条件，给它专属码会让看板把它归进业务失败率（规矩 21）。
- **带 teardown 的模块级夹具必须是生成器**（`tests/test_api_search_server.py::world`，
  2026-12-13 首跑炸出来的）：写成 `return World(...)` + `try/finally`，`finally` 在 `return`
  求值时就跑完，等于夹具建立当刻就把自己的租户删了。症状**不是**「夹具报错」而是每条用例 403
  「用户不存在或不属于当前租户」——那句话与身份层的文案逐字相同，于是 report 是绿的、看起来像
  权限层坏了。首次 6 failed / 1 passed 就是这么红的。
- **`POST /v1/search` 的可达码集里，「空结果」不是其中一个**（2026-12-14 步 S 补这段，逐行的 HTTP
  与文案以 `docs/api.md` 为准，这里只留会被改错的判定点）。召回为空是 **200 + `chunks: []`**，
  `retrieval_unavailable`（502）只在 dense 与 BM25 **两路都没回来**时产——把空折进 502 就让
  「这个库里没内容」与「索引挂了」共用一个信号，而前者的处置人是后台导入、后者是运维。
  `retrieval_config_error`（500，档位与集合维度对不上）判点**在烧 embedding 之前**，所以它必然早于
  任何上游往返（上面 `resolve_profile` 那条）；`index_shape_error`（500）是索引返回值的形状漂移，
  两支都**不重试不降级**——降级会把「我们的解析假设错了」洗成「上游慢」。401 / 403 / 422 沿用身份层
  与 pydantic 层，本端点不自建权限码。三枚 5xx 是从「已定义但尚未对外」表**搬**进可达表的
  （删一行补一行），两表不得共用一个码由 `tests/test_api_docs.py` 那条对拍兜着。

**步 O 的真栈读数**（`tests/test_api_search_server.py`，7 passed，判据与逐条数见
`.claude/rules/model-access.md` 与 `docs/progress/p6-round3.md`）：`/readyz` 第一次在真 standalone 上拿到
`milvus: ok`；作者的五条命中 `source == "reranked"` 且 `degraded == []`；局外人两条召回路径
**各回 0 行且 `acl_dropped == 0`**——非零的那一半含义是「索引侧表达式与服务端行为不一致」，
所以 0 才是「服务端表达式自己挡住了」的直接读数，而不是「结果侧又拦了一遍」。
**这条不是主张撤销可见性等价**（规矩 13），也不是主张并发：本轮未主张的是两个请求的**命中序逐位
相同**（只 report，不 assert）、`snippet` 截断本身（`chunk_max_tokens=48` 下够不到 240 字符，
用例断的是「未截」而不是「截断可用」）、答案质量、`dept_admin`。错误码两表的搬行见 `docs/api.md`。

### 问答流式端点（P6 第三轮 步 P：`api/{chat,stream}.py` + `services/qanswer/`）

零迁移、零新依赖、一个新注入位（`create_app(chat=…)`，第七格；步 O 那句「没有第四个 `chat`」到此失效，
理由原本是「在这里开一个没人读的注入位等于让签名先于链路承诺能力」——今天它有了读者）。
补的是三条从 P4/P5 挂着的债：`answer()` 的第一个生产调用方、
`qa_session` / `qa_message` 的第一个 ORM 写者、`ANSWER` / `CITATION_DROP` / `MODEL_CALL` 的第一次真发射。
四件「只在端点才知道」的事（session 归属、首字前的失败形状、落账时点、断流之后落不落）的完整推理在
`api/chat.py` 的模块 docstring 与 `api/stream.py` 的五帧分工里，这里只留跨层的那一面。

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
- **首字之前的失败不进帧**。端点返回 `StreamingResponse` 之前先同步 peek 队首（`_await_head`），
  是失败就原样 raise ⇒ 走 `register_error_handlers` 的统一信封 + 正确状态码，那时还没有响应体，
  规矩 20 不破。这是全仓**唯一**一处「响应开始前还可以改状态码」的窗口，别把它读成 SSE 的通用写法。
  分界线明确：问答两行还没落住（会话不存在、越权、缺凭据、索引开不出来）⇒ 信封（401 / 403 / 404 /
  422 / 500）；已落住 ⇒ `error` 帧，而帧里的码今天是**七枚**——`model_call_failed`、`generation_unavailable`、
  `retrieval_unavailable`、`index_shape_error`、`retrieval_config_error`、`conflict` 加兜底的 `internal_error`。
  后四枚与 `/v1/search` **同名同义**（两套出口描述同一批故障，别给问答另造一份码表）。
  两边共用 `core/errors.py:failure_reads`，所以不会出现「信封说 A、帧里说 B」。`docs/api.md` 的总表
  （错误码那一节）**七枚全在**，其中只有 `model_call_failed` 与 `generation_unavailable` 逐行标了
  「今天只在 `error` 帧里，信封里没有它」（步 P 补的那道漏，2026-12-13）；另四枚是 `/v1/search`
  本来就产出的，两处共用同一批名字。**别为问答另起一张码表**：一处的码表分两张，客户端就会有一份过期的副本。
  - **`conflict` 是第七枚，也是这一族里唯一一枚「两个出口都产」的码**（2026-12-18 会话历史回灌那一读
    带进来；原句「只有六枚」从此为假，那句是在只有六枚的那段时间里写的，不是写错）。它另两处产点在
    `GET /v1/documents/{document_id}/acl` 与 `GET /v1/jobs/{job_id}`，走的都是信封。**后果不是难看而是
    判定失效**：客户端不能凭「见到 `conflict`」推断出口，也不能用「409 ⇒ 一定是信封」做分支——
    问答这一发 HTTP 状态码恒 200。方向反过来同样要紧：`qa_message.role` 那一发**永远拿不到 409 状态码**，
    所以按状态码判失败的网关与看板**数不到它**（要盯这一族得读帧的 `code`，或看 `qa_message` 的缺席）。
    它为什么必然落在帧里（历史读排在 `next_ordinal` 与首帧之后、队列先进先出）与那一读的排序前提，
    canonical 在 `rules/generation.md`「会话历史回灌」那一节；本文件只留对外语义。
  - **同一发脏值在这条通路上没有 `detail` 的读者**：`error` 帧只带 `(code, message)`
    （`api/stream.py:error_frame`），答案线程那条日志刻意「只记类型名」（`chat_turn_failed`，
    理由写在 `api/chat.py` 的注释里——异常文本可能带 SQL 与用户正文）。所以那一句按同族口径写是
    「列名 + 会话内序号进 message，脏值两处都不带」，**不是**「挪进 detail」——在本位点后者等于换一种
    静默（`detail` 无人读），而 http-entry 早先那条「挪进 detail 的另一半必须同时做」在这里兑现不了。
    锚两枚：`tests/test_qanswer_records.py::test_a_dirty_role_on_a_history_row_is_refused_rather_than_guessed`
    （服务层，正对照断列名与序号在场、负断言断脏值缺席）与
    `tests/test_api_chat.py::test_a_dirty_role_ends_the_stream_with_a_conflict_frame_and_a_200`
    （HTTP 档，断帧序 `["meta","error"]` 无 `done`、状态码恒 200、脏值不出帧、账不变）。
    各配一发变异复验：沉默放行那一改两发同红，把脏值回显加回去也是两发同红。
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
- **帧的拼装点全仓唯一**（`api/stream.py:encode_sse`）。终帧键集是 `outcome.column_values()` **现拼**
  而不是抄清单，加一列 `qa_message` 时文档对拍会红；`role` / `ordinal` 两列取自 `qa_message` 而非
  `AnswerOutcome`（共用 `MessageRole.ASSISTANT.value`，不写第二份字面量）。`ping` 帧**有名字无发射点**
  （步 N 两通探针的 raw 注释行均为 0，见 `model-access.md`），单点观测不足以判「上游不会发」。
- **门禁对 SSE 的四条实测形状**（写错就是静默跳过，不是红）：
  1. `TestClient` 没有 `stream=` 关键字，且它的传输层在 portal 跑完后**一次性交整个响应体**——
     逐行 `iter_lines()` 读到的「第一个 delta 在第几秒」**不是 TTFB**。这条限制本身没变，变的是
     「有没有别的量具」：2026-12-14 步 X 落了 `src/kb/tools/probe_first_token.py`（真起 uvicorn +
     `curl -N`，三态退码各拿到真读数），首字节 / meta 帧 / 首个带正文 delta 三个时刻**已有数字**，
     读数与「首字节不能按 INSERT 次数归因」那条否证在 `rules/model-access.md`。
     `test_api_chat_server.py` 仍只 report 整段墙钟——**门禁不测时延**（会漂），量时延的是探针。
  2. 生产形状（未捕获异常 → 500 信封而不是 traceback）只在 `TestClient(app, raise_server_exceptions=False)`
     上量得到，默认值 `True` 会把异常抛回测试里（沿用 `tests/test_app.py` 的取舍）。
  3. `_live_data_fields` 的流式分支按 `\n\n` 拆帧、只取 `event: done` 的 `data` 键集，并断**恰好一帧**
     ——不数帧数的话，后一帧会静默覆盖前一帧，字段表对拍就变成了比最后一份副本。
  4. 文档里的 SSE 帧示例**只能放端点小节**：`_prose(..., "## 统一响应信封")` 只扫那一节的 ```json 块，
     放进信封节会让「三种形状都展示全了」那条断言拿帧当信封。
- **SQLAlchemy 2.1 删了 `is_false()`**（本机实测：`ColumnOperators` 上已无此名），过滤关闭的会话要写
  `QaSession.is_closed.is_(False)`。同族的还有「`Session` 无 close 类事件也无 `__del__`」那条既有事实。
- **`question=" "`（纯空白）过得了 `min_length=1`**，于是白烧一次召回加一次生成。**收进未收口项**，
  与 `/v1/search` 的 `query` 同形同因（`api/chat.py` 明写本轮未挡）。真要收，判据应落在
  `MAX_QUERY_CHARS` 那一侧的公共校验，而不是在两个端点各 `.strip()` 一遍（两个真值来源）。
- **观测四格第一次有生产绑定**（`services/qanswer/records.py:build_sink_callbacks`：
  `MODEL_CALL` / `ANSWER` / `CITATION_DROP` / `EMBED_BATCH`）。这销掉的是 `rules/generation.md` 末尾
  「`DropReason` 分布既不到响应也不到日志」那笔——它现在到日志。负断言「正文不落日志」的牙齿来自
  `core/logging.py:LOG_JSON_RENDERER = JSONRenderer(ensure_ascii=False)`（中文原样落盘）：换成默认
  渲染器时 `\uXXXX` 让同一条子串判定恒不命中，那条断言就退化成装饰。`answer` 事件的键集在真上游上是
  15 个且**不含 `content`**（2026-12-13 `tests/test_api_chat_server.py`）。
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
- **本轮不主张的（范围，不是遗漏）**：并发族——同一会话两个请求撞父行锁、断流后线程仍落账（用户裁决
  整族排除，属下一轮）；答案质量（只断 `[1]` 在场、正文非空、引用可回溯，不断那句话对不对）；
  `stream_aborted` 与降级链的真触发（需上游断流，没量到就不编造条件）；`feedback` 表仍零写者；
  撤销可见性与 Lite 等价（规矩 13）；TTFB（见上面量具限制第 1 条；**2026-12-14 步 X 已由
  `kb.tools.probe_first_token` 量到，步 P 那一通仍只有整段墙钟**）。

### 授权写端（P6 第三轮 步 Q：`api/acl.py`）

零迁移、零新依赖、零新配置、**零新提交点**（那一步交付时 `tests/test_app.py::_COMMIT_QUOTA` 仍是
`{core/db_sync.py: 1, api/chat.py: 1}` 两格，之后两次加键都不在这一族通路上——步 P 开的那条例外
**没有**第三处；`api/acl.py` 与
`services/acl/grants.py` 全程只 flush，`begin_nested()` 是 savepoint 不是提交）。
三枚端点把 `acl_grant` 从「有表有形零写者」接到 HTTP 面：
`GET|POST /v1/documents/{document_id}/acl`、`DELETE /v1/documents/{document_id}/acl/{grant_id}`。
服务层口径（角色闸放行集、`result` 的含义、脏 `principal_type` 的两侧方向、可复算 `batch`、
savepoint 在两种引擎上的差）canonical 在 `.claude/rules/acl.md` 的「文档授权的写侧」，
本节只留只在 HTTP 面成立的五件。

- **成功体是裸 dict `{success, data}`，不经 `error_envelope`**——与 `documents.py` / `search.py`
  同一形状，规矩 20 那句「构造点全仓唯一」指的是**失败体**。这条不是复述而是防一个具体改法：
  有人为了「统一」会把成功路径也塞进 envelope 构造函数，那会让 `data` 外面多一层且
  `tests/test_app.py` 那条按 AST 数 `JSONResponse(...)` 的闸看不见（它数的是响应构造，不是 dict 返回）。
- **GET 也在角色闸后面**，且这是全仓唯一一处正面回答「谁能看这篇文档」。`whoami` 不回主体串、
  `/v1/search` 不外发 `principals`（上面步 O 那条口径），如果这枚列表端点谁都能调，那两处的克制
  **一起作废**——拿到 `grants` 数组就等于拿到主体串清单。所以 `data.grants` 是管理员视图，
  不是成员自查视图。
- **路径参数不带 `strict=True`，但双界照给**（`DocumentIdPath` / `GrantIdPath`）。
  2026-12-13 本机实测（fastapi 0.165.2）：把 `api/fields.py:RequestId`（带 `strict=True`，
  那是给 JSON / 表单里的整数用的）放到路径参数上，端点**恒不可用**——路径值永远是字符串，
  pydantic 直接 422「Input should be a valid integer（input_type 'str'，input `'7'`）」，
  红话看着像客户端写错了。另写一个不带 strict 的注解，**同一对边界、同一个理由、不同的标记**：
  下界 `gt=0` 挡服务层的 422，上界 `le=BIGINT_SIGNED_MAX` 挡「`2**70` 在 SQLite 绑定参数期抛
  `OverflowError` → 用户侧 500」那条既有实测。真 MySQL 上越界是哪种下场仍未验（同上面步 E 那条）。
  **2026-12-13 步 Q 收尾时 `guards.positive_id` 也补了同一条上界**，于是这件事两侧都有——与下面那条
  「`everyone` 只在服务层判」不矛盾，别看成一处漏改：上界是**形状**（哪一层先看到越界值就该由谁挡，
  绕开端点的调用方根本没有 pydantic 那道），`everyone` 是**业务语义**（判据只许有一份）。
  两侧各钉一条用例：`test_path_coordinates_are_422_not_500` 打端点（`2**70` 那一档），
  `test_an_out_of_range_id_is_422_at_the_service_layer_too` 直调 `add_grant`。
- **`everyone` 走 pydantic 放行、走服务层 422**，别把它挡在请求形状里。它是合法枚举值，
  FastAPI 按取值校验会放过；把「`everyone` 不该走 grant」再写进 pydantic 就有**两份判据**，
  而**不走 pydantic 的那条通路始终存在**（2026-12-15 之前这里点名「P7 通讯录回调」，
  回调一族已随三家 IM 作废；今天的候选是尚未落地的步 C' 名册写端、步 D' 的
  `processes/bootstrap.py`，以及绕过 `ActorDep` 直调服务层的运维脚本——仓内**没有** `scripts/`
  目录，`ls -d scripts` 退 1，所以最后那一支今天只是口头在册。
  **2026-12-16 步 C' 落地后从候选里划掉名册那一枚**：名册七枚端点自己带全套 `Body` / `Query` 标注，
  它是「过 pydantic 的一方」而不是绕过它的一方，剩下的候选是步 D' 的 CLI 与运维脚本）。同理 `principal_id` 的 `strict=True` 是承重的
  （JSON 里的 `true` 宽松模式静默变 `1`），**与上一条的枚举刻意相反**——一个是形状，一个是语义。
- **四种 `result` 全 200，`absent` 不是 404**。幂等是这里的主要用途：一次网络重试、一个跑第二遍的
  收权脚本、~~一次重放的名册变更~~（2026-12-15 之前这里写的是「一次回调重放」，回调一族已作废，
  而幂等要挡的形状没变。**但换进去的那半句是错的，2026-12-16 步 C' 落地后当场否证**：
  名册变更根本不产 grant——`services/roster/users.py` 被一枚 AST 闸禁止 import
  `add_grant` / `revoke_grant`（判据与三枚禁用集的差别见 `.claude/rules/acl.md`「名册写端不派发」）。
  第三个例子换回它本来该说的形状：**同一发授权请求被重放**，那是本端点幂等真正服务的对象），
  都不该逼调用方接一个错误分支。404 只留给「这个坐标根本不属于你」，
  即 `document_id` 那一级；`grant_id` 属于另一篇文档也按 `absent` 处理（谓词带 `document_id`），
  否则端点就成了跨文档的 id 探测口。`conflict`（409）从「已定义但尚未对外」那表**搬进**可达表，
  唯一产点是 GET 的脏 `principal_type`。

**门禁扩了一格，扩的是「带路径参数的端点怎么真打一发」**：`_Call` 加
`path_args: Callable[[_Live], Mapping[str, object]] | None`，`_send` 按 `{...}` 段
`str.format` 替换后再发——**不引入第二套路由解析**（键名格式已由前提 8 核实：`_route_key` 就是
`f"{method} {route.path}"`，路径参数逐字带花括号进键名，文档小节标题同步）。
`path_args` 是**可调用**而不是常量：`document_id` 得从 `_Live` 里拿（同一份活数据供 GET→POST→DELETE
闭环），而门禁只允许一处真值来源。三条 `_CALLS` 的键集对拍仍与运行时路由树同集——漏补是红不是静默跳过。

**另一处门禁改动不在本文件射程内但必须在这里点名，因为它改了根集的形状**：
`tests/test_job_chain_closed.py` 的 `_ENTRY_FILES` 从此有两类根——直接排点的服务文件
（`services/ingest/intake.py`，拓扑闭包那条要拿它当种子）与**框架调用的端点文件**
（`api/acl.py`，它自己不排 job，排点在它调的 `services/acl/grants.py` 里）。落在端点而不是服务层
是有意的：落服务层等于宣布「这两个函数有人调」不需要证。已按变异复验（2026-12-13）：把
`create_document_grant` 里那一行 `add_grant(...)` 断开，`test_no_enqueue_site_hangs_off_the_call_graph`
红并点名 `services/acl/grants.py:add_grant`，复原后 12 passed。派发调用点那张清单也从两格改成
四格三文件——它是按 AST 数 `(文件, 函数)` 的，不改会红。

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
不主张：`document_acl` 投影的行数（只断那一支主体在不在）、撤销后索引残留的**上界**
（只断「下一次读读不到」，不主张第几毫秒）、`absent` 档（真 InnoDB 上仍未落）、
`dept_admin`、标签主体通路、并发族整族。

### 作业进度读端（P6 第四轮 步 W：`api/jobs.py` + `services/ingest/progress.py`）

零迁移、零新依赖、零新配置、**零新提交点**。销的是 `docs/api.md` 挂着的那笔在册欠账——「`data.job_id`
返回的是一个坐标，而没有任何端点读它」。四条只在 HTTP 面成立的口径，服务层那四条（不取行锁、
三类列不外发、脏枚举、软删隐身）canonical 在 `services/ingest/progress.py` 的模块 docstring。

- **这枚端点是 `ingest_job` 的第一个 HTTP 读者，也是第一个「从 HTTP 读作业」的通路。** 它**不扩
  `ClaimedJob`**（`workers/claim.py` 那个 DTO 没有 `status` / `finished_at` / `last_error`），也不从
  worker 出口取实体——`workers/__init__.py` 那条「两个出口只给快照」的裁决因此不必重开。新写的
  `read_job_progress` 住在 `services/ingest/`（本包第五个模块），理由同前四个：它是链路语义而不是
  HTTP 拼装。
- **授权只到租户边界，不加角色闸，与三枚授权端点刻意相反。** 那三枚正面回答「谁能看这篇」——是
  **裁决结果**，所以必须管理员视图；这一枚回答「我排的那条作业走到哪儿了」，而**排队的人正是普通
  上传者**（`POST /v1/documents` 不因你是管理员才受理）。给它加 `require_grant_admin` 等于让最需要的
  读者拿不到最需要的那句话。风险不在「谁读得到进度」，在**它外发 `document_id`**：这是全仓第一处
  「同租户内把作业坐标翻成文档坐标」的通路，所以边界必须是租户 + 可见性，而不是「调用方自己填一个
  id」。per-owner（只有上传者读得到自己那篇）**不属文档读端那一轮**——步 AA / 步 AB 落详情与列表时
  同一取舍已经裁过（两枚读端同样只到租户边界），收窄属后续轮。
- **四种读不到的下场逐字同句 `作业不存在`**（404）：不存在 / 跨租户 / 所属文档已软删 / 坐标越界或
  非整数。分开报就做成了一台 id 枚举机。**软删那一支要有独立用例**：外键是 `SET NULL`，删文档不删
  作业，那一行仍在库里且窄读读得到——没有第二道谓词它就是 200，而调用方会一直等一个永不落地的终态。
  身份层那句 403「用户不存在或不属于当前租户」与这句**不合并**：那是身份、这是坐标，运维据此分得清
  该查装配还是该查数据。
- **规矩 11 那句「枚举列在行加载期抛裸 `LookupError`」在真 MySQL 上不成立——它是 SQLite 的形状**
  （2026-12-14 步 W 第一次在真库上跑，`tests/test_api_jobs_mysql.py`）。MySQL 方言把 `sqltypes.Enum`
  适配成 `mysql.ENUM`（`sqlalchemy/dialects/mysql/base.py:1239` 的 `col_type_map`），而后者对成员外的值
  **静默返回空串**（`sqlalchemy/dialects/mysql/enumerated.py:96-104`，上游注释：MySQL 自己不做校验、直接截成
  空串）。所以同一行脏数据在两种引擎上是两种坏法：SQLite 抛裸异常 ⇒ 用户侧 500，MySQL 给一个
  合法-looking 的 `""` ⇒ **零报错**，且它不等于任何一档。这把规矩 11 的**修法**变强（窄读之后必须自己
  判，否则 MySQL 侧只是把 500 换成沉默）而把它的**症状描述**收窄到替身。同一批读数里
  `CAST(col AS CHAR)` 回的是 **value 串**（`embed`）而不是序号——那正是窄读能自判的地基。
- **本端点不给 `get_session` 添第三处提交点**，且这一点由机器钉：`tests/test_app.py::_COMMIT_QUOTA`
  按 AST 数 `.commit()`，新文件配额是 0。变异复验（2026-12-14）：往 `api/jobs.py` 塞一处
  `session.commit()` ⇒ 红话逐字是「api/jobs.py 提交了 1 次，配额是 0」，不是静默通过。
- **加一枚端点的连带必改今天走的是七件**（其中四处没有闸，全靠人核，这就是它们该写在这里的理由）。
  这条清单本身**每加一枚端点就要长一件**，而没有任何一道门禁发现清单变短或变长——它下面那张
  「会红的三件」是**当时枚举出来的**，不是穷举，这是本节最大的结构风险。
  步 W 记的是五件，步 AA / AB 各加两件（读端不设闸、越界 id 两方言），步 AC 加三件
  （`_FROZEN_KINDS` 守卫、永久名单第三处、本文件那句「没做的事」）
  **（那句加法在 2026-12-17 步 F' 被裁掉：它数的不是同一样东西，见本节末「沿革那笔加法不成立」；
  保留那批名字是为了留住 W / AA / AB / AC 当时各自记下的东西）**。现在逐件列：
  1. `docs/api.md` 新小节（按路径字典序插入）+ `- 成功状态码：` 那一行；
  2. `docs/api.md` 文首那句改口（「已交付」清单加上那一枚；它若伴随一句「今天也没有做 X」，那句要删）；
  3. **`docs/api.md` 文末「本轮未交付」那一条改口**——这一件此前没在清单上。它不会红：
     没有任何门禁比对「本轮没做的事」；而它是那份文档里**最容易在交付当天就变成假话**的一句，
     因为读者正是拿它决定「这个能力要找谁」。步 AC 当场改的是文首那句「知识库管理、
     文档删除与重解析仍未挂上」与文末首条里的「（重解析、删除）」——删除落地前两句都是假话；
  4. `tests/test_api_docs.py` 的 `_CALLS` 补一发请求形状（漏了是**红**）；
  5. `live` 夹具多 seed 一行数据（`_Live.job_id` 用 `JobKind.ACL_RECOMPUTE` 而不是 `PARSE`——
     PARSE 的键形状要一个真版本行，而本夹具不建版本；这一格只为字段表供形状，不测排队语义）；
  6. 删掉那条在册欠账（`docs/api.md` 里「data.job_id 没有读者」那一族句式）；
  7. **错误码表的两张不得互相顶替**——新码从「今天不可达」表**搬进**可达表是**删一行 + 补一行**，
     只补不删等于同一枚码在一份文档里两种可达性（对拍那条只比集合差，比不出「同一码两处都在」的
     语义矛盾，所以它没有闸）。
  **计数句不再是其中一件**：散文里不写端点总数，见本节末那一节。
  会红的三件：键集同集、小节集合对拍、成功码那一行——**只有这三件会红，其余四处漏了是静默的**。
- **沿革那笔加法不成立（2026-12-17 步 F' 裁，清单保持七件）**。那句「五件 + 各两件 + 加三件 = 十二」
  与七件的清单不是同一张表上的两代，而是**三种性质的条目被压进一条加法**：
  「永久名单第三处」属下面那条**独立轴**（「加一枚错误码的连带」，步 B' 自己立的分界，
  它不该出现在端点清单里，也不该被那句加法算进去）；「本文件那句『没做的事』」就是清单第三件
  的另一种说法，**是同义重复而不是新增一件**；剩下三件（读端不设闸、越界 id 两方言、
  `_FROZEN_KINDS` 守卫）是**那一轮的判定**——它们不随下一枚端点重复发生，补进清单等于让下一位
  交付端点的人去找三件并不存在的工作。所以差的五件不是「漏列」，是「不该列」，
  这一发因此同时是该清单那句「没有任何一道门禁发现它变短或变长」的实证**与反例**：
  没有闸让它变长是真的，而人给的加法把它变长是假的。
  **数这张清单的判据从此用旗标式，不用区间式**（规矩 25 那条：区间式在起点句于文件里出现两次时
  **静默重启**——它今日确实出现两次，第二次住在「加一枚错误码的连带」那一节里复述这张清单的枚数）。
  **两条锚按行首锚认句子，不认字面子串**，因此判据命令自己写在这份文件里也不武装旗标：
  `grep -c '^- \*\*加一枚端点的连带' .claude/rules/http-entry.md` 与同形的
  `grep -c '^  \*\*计数句不再是其中一件' .claude/rules/http-entry.md` → **1 / 1**。
  数枚数那一发：
  `awk '/^- \*\*加一枚端点的连带/{f=1;next} /^  \*\*计数句不再是其中一件/{f=0} f && /^  [0-9]+\./{c++} END{print c+0}' .claude/rules/http-entry.md`
  → **7**。区间式那版今日**同为 7**，所以这是一条「判据坏而此刻读数和结论都对」的登记——
  它与 `CLAUDE.md` 规矩 25 那格写下的那一发同族（两种写法今日同为 7 属巧合），
  巧合不是可复现性。
  **登记旗标式第一版的两处自抓**（2026-12-17 本步，写完第一版复跑才量到）：第一版把两条锚写成了
  **裸字面子串**，于是那条 awk 命令行自己同时是起点与终点——`{f=1;next}` 让同行后半的退场规则
  **被跳过**，旗标从此武装到文件末尾，把七件数成 **13**；同一条改口途中那句「它出现两次」把起点句
  复述进散文，出现数因此涨到 **3** 而文档自己说 2。这是本仓「判据抓到它自己要排除的东西」的又一发，
  多出的变体是**同一行同时承担起点与终点**——它不是「区间式重启」那一族，那一族的坏法是起点重复，
  这一族的坏法是**退场规则永远读不到**。处方因此是行首锚（而不是「记得别把两句写一行」）。
- **那四处没有闸的改动，分两种处置，分界不是「会不会红」而是「是否此刻就在误导读者」**
  （2026-12-14 步 AC 立；上一段交付两枚读端之后，`docs/api.md` 仍然写着「文档读端仍未挂上」，
  当时的清单只按「会红 / 不会红」分界，所以没有一处迫使当天改口）：
  **假话句当场改**——无日期、读者按当下读（「还没有入口」「剩下的是 X 那一族」），
  与代码同一次提交，不等整轮闭环；**旧读数留到闭环再改**——自带轮次/日期锚点、读起来是历史
  （`README.md`「门禁口径是 5192 条…」明写「第三轮步 S」），必须**整族一起换**且数从现跑取，
  禁止心算与逐处补（三个数一起换：passed 数、skip 枚数与分解、覆盖率）。
  **判据落在句子上而不是文件上**：同一个 bullet 里两种可以并存——步 AC 改文末首条那个
  「（重解析、删除）」时，同条后半那句「2026-12-14 步 AA…各自带真 MySQL 档 6 格与 5 格」
  自带日期锚点，是旧读数不是假话，留到整轮闭环一起换。
- **引用别处的句子要嘛逐字抄、要嘛写句面，不写行号**（2026-12-15 步 AD 立）。本条上一版举的例子
  是**未兑现出处**，已剥：原文写「步 AC 改 `docs/api.md:1150` 那句『没有入口』」与「文末那句
  『上传 → 作业 → worker → 激活只在替身级跑通』」，两句在 `docs/api.md` 里从未存在——AC 前那份
  只有 1146 行（`:1150` 无处可指），且全文不含「没有入口」「替身级」「回收站」任一词
  （`git log --all -S` 在该文件上零命中）；「仍没有入口」那句住在 `README.md` 首段。
  与步 Y 剥掉的 15 处同族，**差别在它是「引用方写对了规矩、出处本身是编的」**——比缺出处更难查，
  因为读起来比真相更可信。行号在 md 上随每次编辑漂移（同一天 `README.md:143` 那句漂到 145）。
- **新增错误码时 `tests/test_core_error_permanence.py` 那个闭合集合要同步**（2026-12-14 步 AC
  撞到的，此前这条**根本不在任何清单上**）。它按 `pkgutil` 全量导入后数「带 `is_permanent` 的
  `AppError` 子类恰好是名单那几枚」，**漏改不是静默通过而是红**——红话是数量对不上，
  不会告诉你是「该加进名单」还是「不该是永久的」。所以新码的红是**有用的**，但要预先知道：
  只有当你判定「重跑不会改变结果」时才把它加名单，并在那儿留一句为什么（`rules/workers.md`
  那节的判据）。本步的新码 `job_document_deleted` 走的正是这条路：文档已软删不会因退避而消失。
- **读端与写端的角色闸刻意不对称，这是判定不是遗漏**（2026-12-14 步 AC 立成文字，此前只散在
  各端点 docstring 里）：**读端（详情 / 列表 / 作业进度）不设角色闸，只到租户边界 + 主体可见性**
  ——排队的人正是普通上传者，给读端加管理员闸等于让最需要那句话的人拿不到它；
  **写端与裁决结果端（三枚授权端点、`DELETE /v1/documents/{document_id}`）设角色闸**。
  两条各配一条「漏接闸」的用例（步 AC 的 C16：只接路由、服务层不判 ⇒ 403 变 200），
  因为这类不对称**将来一定有人来"修对称"**。同一条口径的另一面：非管理员拿不存在的坐标要得到
  **403 而不是 404**（闸先跑，不可枚举性靠**次序**，不靠把两种下场并成一句——详情那一格刻意相反）。
- **真库档 6 格已跑绿（2026-12-14）**：`tests/test_api_jobs_mysql.py`（`*_mysql.py` 档，主栈容器里的
  scratch 库 `kb_p6r4`，MySQL 8.4，**6 passed / 1.61s**）。反证同批跑：`MYSQL_PORT=1` ⇒ **6 errors**，红话是
  `OperationalError: (2003, Can't connect to MySQL server…)` 指向连接层，**不是 skip**（`*_mysql.py`
  那批只在 `RUN_INTEGRATION != 1` 或 `mysql_password` 空白时模块级跳过）。该档**不打 HTTP**：枚举
  列的读写在 SQLAlchemy 结果处理器里，与信封隔着三层，真库多出来的只有方言。
  **随句给的那条理由里有一格是假的**（2026-12-19 P8 第一轮格 6-A 现量否证）：原文说把 `TestClient`
  接到真 MySQL 还缺一格注入、那一格当时并不存在——它指的就是 `create_app` 的第二个形参
  `session_factory`。判据 `git log --oneline -S 'session_factory' -- src/kb/main.py` 现量最早一格落在
  2026-12-11 那个提交，**比那份文件早三天：缝一直在，是当时没去读签名**。`tests/test_api_agent_mysql.py`
  因此是**第一份**经 HTTP 打真库的 `*_mysql.py`。不换入口的结论不变，理由收窄成那条结构性的：
  断言住在结果处理器与方言上，换个入口不换取新事实。`tests/` 侧同款句子同批改。
  **复扫的两条纪律同批立**（P8 第一轮格 6-A 自己先踩了一脚才量清）：一是**改的时候不许把原句抄回来**，
  更正只写转述——抄回来就让复扫的 grep 抓到更正自己（规矩 25 那族「判据自污染」的又一发，
  同 `core/credentials.py` 与 `services/roster/__init__.py` 那两处：坏的是命令的射程，不是结论）；
  二是**复扫的 pattern 必须是被否证的那句原话，不是更正里对它的转述**——拿转述去搜会同时误报与漏报
  （更正进命中集，而原句字面量一次都没被搜过）；三是**判据命令本体也要拆形**——把被搜的那个字面量
  写成带一枚字符类的正则（改动一处即可，命令照样复现），否则「把命令写进活文档」与「不复举被排除的
  形状」直接相撞，写命令的那份文件自己就是第一条命中。按这三条跑，活文档 **0** 枚命中，
  余下各一枚落在 `docs/progress/p6-round4.md` 与 `p6-round5.md`——**那是带日期的冻结台账，
  按规矩 25 的例外不改**。逐字判据命令与读数在 `docs/progress/p8-round1.md` 格 6-A 第 2 槽。
- **仍未收口（范围，不是遗漏）**：`last_error` 不进契约 ⇒ 「作业为什么判死」在本端点上问到
  `status="rejected"` 为止，要放开得先给 `workers/runner._failure_text` 补一个码（规矩 10 那一族）；
  ~~只有读没有出口~~（**2026-12-14 步 AC 起要分两半读**：`rejected` 从此有了 HTTP 侧的生产者
  ——`DELETE /v1/documents/{document_id}`，见下一节；重排 / 取消确实仍然没有，且本端点照旧只读）；
  `canceled` 一档零生产者；per-owner 可见性；
  替身级 27 条不因真库那 6 格改口径——那些证的是语句形状，这些证的是方言。

### 文档读端一族与软删（P6 第五轮 步 AA / AB / AC：`api/{documents,fields}.py` + `services/documents/{reads,removal}.py`）

零迁移、零新依赖、零新配置、**零新提交点**（三枚全走 `get_session`；`_COMMIT_QUOTA` 与
`_TRANSACTION_QUOTA` 两张表**一字未动**——这是判定不是遗漏，`api/documents.py` 与
`api/fields.py` 都不在表里，`services/documents/**` 只 flush）。对外字段表在 `docs/api.md` 的三枚小节
（详情十四键、列表元素五列 + `meta` 两键，键集由 `tests/test_api_docs.py` 双向对拍），服务层的完整推理
在 `services/documents/{reads,removal}.py` 两份模块 docstring。本节只收「跨层、写错会静默出错」的那几件。

- **列表是全仓第一枚带查询参数的端点，分页的六条口径是它立下来的，别在下一枚上重写一遍**：
  1. **游标而不是页码**：`before_id` + `document.id`（BigIntPK 自增，单调即时间序）。页码在并发写下
     会重漏，且它需要一个全仓没人核对过的 `count(*)`。
  2. **不交 `total`**：同一条理由。`meta` 在这一族只有 `has_more` 与 `next_before_id` 两键——这是
     **全仓第一个带 `meta` 的成功体**，而信封那层的闸（`error_envelope()` 构造点全仓唯一）因此没有
     第二处真值：`meta` 是成功体的一部分，不进 `core/errors.py`。
     全仓 `meta` 的键全集到 2026-12-18 为止是五枚：`has_more` /
     `next_before_id`（本族与问答会话列表的降序方向）/
     `next_after_id`（知识库与名册那一族的升序方向）/
     `next_after_ordinal`（问答消息那一族——升序，但**序标键不是 id** 而是会话内 `ordinal`）/
     `problems`（422 那一族，逐条两键 `field` 与 `reason`）。
     **那句「键全集是四枚」被历史读端两枚当场否证**（2026-12-18）：它不是写错，而是在只有四枚的那段
     时间里为真——因此**这一句现在是「当场改口」的样本而不是旧读数**。它的连带是三层一致的：
     `frontend/src/api/envelope.ts` 的 `Meta` 与 `rules/web.md` 那句「`meta` 只有四枚键」同步改，
     而钉住它的只有 `test_the_meta_interface_matches_the_backend_meta_universe` 那一发（按 AST 现量
     后端发射点，不按常量），所以新加一枚游标键时**类型侧不补就红，补了不改文档不红**——
     那正是这句要写在这里的原因。**三枚游标键不许合并成一个通用封装**，方向与序标键名都不同。
     **本条曾写作「`meta` 只有 `page_size` 与 …」，那句从写下那天起就没被代码兑现过**：
     `page_size` 是**入参**（收它的列表端点在 `src/kb/api/` 下按 `page_size: Annotated` 现量，
     不写枚数——它是唯一一个随每枚新列表端点自增的计数），后端**从不回显**它，也从不调 `total`——判据
     `grep -rnE '"page_size":' src/` 与 `grep -rnE '"total"' src/` 现量各 0，
     `git log --oneline -S '"page_size":'` 全仓零命中（不是「删掉了」而是「没写过」）。
     那句假话顺着「活文档 → 替身应答 → TS 类型」长成了三层一致，只有对着运行时读才看得出来，
     故现已由 `tests/test_frontend_stub_contract.py` 的
     `test_the_backend_emits_neither_page_size_nor_total` 与
     `test_the_meta_interface_matches_the_backend_meta_universe` 钉成断言。
     **界面因此不许显示「共 N 条」，也不许回显「每页 N 条」。**
  3. **`has_more` 由多取一行判**（`limit(page_size + 1)`，截断交在 Python 侧），不数第二遍库。
     这与规矩 12「不信 rowcount」同族：第二遍读会与第一遍看到不同的库。
  4. **三向越界各走各的**：等值坐标（`kb_id`）越界 ⇒ 空页且**不触库**；游标上溢 ⇒ **夹取**到
     `BIGINT_SIGNED_MAX` 谓词照发；游标下溢 ⇒ 谓词照发、自然空页（「翻过头」如实回空，回首页才是
     撒谎）。合并成「一律夹取」会把等值坐标的垃圾读成一个合法坐标（夹到上界去匹配那一行）。
  5. **软删谓词是 `deleted_at.is_(None)`，不是 `is_(False)`**：MySQL 拿 `IS 0` 与可空时间戳比
     **恒不成立** ⇒ 「SQLite 全绿、真库永远空列表」的假绿族。这是规矩 13 的同族，正对照格两档都有
     （`tests/test_api_documents_list.py` 与 `..._mysql.py`）。
  6. **页大小上界由 pydantic 报 422，不夹取**：夹取会让 `has_more` 与 `next_before_id` 跟着实际条数走，
     客户端按上界记账、按上界的一半收到，**游标推进的步长就成了两套数**。
- **第六件是本轮唯一一条「变异复验否证了计划预期」的样本，判据要连着它的否证一起读**：摘掉
  HTTP 侧的 `ge=1` 在替身级**全绿（等价变异）**——服务层那道下界闸接住 `page_size < 1` 抛裸
  `ValueError`，而测试装配是 `app_env=local`，`main.py` 的 local-only handler 把它糖成同一个 422，
  于是**一个 422 分不出是哪枚闸产的**。`ge=1` 在生产档的作用是「钉成 pydantic 422（带 `meta.problems`）
  而不是 500」，替身级结构上区分不了（生产该支走 `Exception` 分支）。同批另一条否证：
  「坏可空形状丢约束」是 `api/search.py` 在 **`Body`** 上量到的读数，外推到 `Query` **不成立**——
  `Annotated[int, Query(...)] | None` 的约束照旧生效（`?before_id=0` 仍是 422）。写法不改，
  理由改成「一处真值 + 两族同形」。
- **详情窄读自判，列表根本不读枚举列——一条刻意不对称，别「顺手统一」**（规矩 11 的两条出路各取一条）：
  详情只有一行，读不懂 ⇒ 那一行 409 可归因；列表一整页，一行脏值让整页 409 是不可接受的形状，
  逐行丢掉又违反规矩 10（留痕不许静默）。**往任一方向统一都错**，所以两侧各自干净的解是
  「详情 `cast(..., String())` + 自己判」与「列表不 SELECT `source` / `acl_level` /
  `document_version.status`」。代价说白：脏行仍会出现在列表里——那是「列表只外发五列」换来的接受项，
  不是漏网。真库读数：一行脏 `status` 让详情 409 而列表照旧列出（`tests/test_api_documents_list_mysql.py`）。
- **`require_document_admin` 与 `require_grant_admin` 共用同一枚内部角色读**（`guards._require_role`，
  2026-12-14 步 AC 抽出）：判定只有一份，所以 README 那句「`api/acl.py` 是全仓唯一正面回答
  『谁能看这篇』的地方」指的是**判定**而不是闸本身，加第二枚闸不等于两个真值。抽出来的连带读数：
  `guards.py` 从 97% 到 **100%**——原先那句「`unknown_user` 支经 HTTP 到不了（`ActorDep` 已保证人是
  本租户的）」由步 AC 的软删用例走通：**软删用户在角色闸眼里就是「不存在」**（两格，
  `tests/test_acl_role_gates.py`，其中一格专断「漏掉租户条件的实现照样红」）。
- **软删与不存在：详情合并，删除分叉，这个反差是设计。** 详情把 不存在 / 跨租户 / 已软删
  并成同一句 404（`document_not_found`，与身份层那句 403 **不合并**——那是身份、这是坐标）；
  `DELETE` 对「已软删」回**幂等成功** + 库里那一行的**真 `deleted_at`**（不是本次时刻）。
  于是它是全仓**第一处**「同一租户内可分辨某个 id 曾经存在」的通路，三道限定缺一不可：闸先跑
  （非管理员拿不存在的坐标得 403，不可枚举性靠**次序**）；回的是调用方自己填的 `document_id`，
  一个坐标都不新增；「已软删文档的清单」本来就是回收站那一轮给同一批角色的正式能力。
- **一次删除是两个主体两次写，次序是硬的：先落墓碑，再冻作业。** 反过来排在**提交后的终态上看不出
  区别**，只在抛出那一刻看得见——墓碑没落而作业已被判死，等于把一篇还活着的文档的链路掐了，而作业行
  进终态不可回退（`uq_ingest_job_tenant_dedupe_key` 永久占位）。同一事务内的先后不需要并发就能观察，
  所以它由用例钉。`_FROZEN_KINDS` 是**白名单**且由 AST 用例守（加一枚 kind 会红），
  第四枚结算通道 `settle.discard_pending` 的口径在 `rules/workers.md`（那节从「三条通道」改口为四条：
  **无 `worker_id`、目标行是 pending、caller 在 HTTP 侧**，所以它不是 worker 通道）。
  重放支**根本不调** `discard_pending`：第二次删除不得把别人刚排出去的 pending 行判掉。
- **`job_document_deleted` 必须与可重试的 `JobStateError` 分码，两枚都是 409**：前者是「这篇文档已经
  没有下一跳」（永久），后者是「等租约」（可重试）；合并成一个码就把「该死的」与「该等的」压成一档。
  新码进**永久名单**是第三处同步（`tests/test_core_error_permanence.py` 会红，红话不告诉你是哪一种，
  见步 W 那一节）。
- **仍未收口（范围，不是遗漏）**：物理删除与回收站（`Document.kb_id` 是 RESTRICT、`document_version`
  是 CASCADE，两者的列级后果完全不同）；索引侧清理（`document_acl` 是投影不是真相，不手删它的行）；
  kb 软删的连带（**软删库的文档仍列在列表里**，与今天 `/v1/search` 不按 kb 软删收窄是同一个现状）；
  per-owner 可见性（与 `api/jobs.py` 同一取舍，收窄属后续轮且要三处一起）；重解析（`REINDEX_ALL`
  连 handler 都没有）；**以及一条不许写的话**——真库那两格只证「两端各自真的持锁」，
  **别读成「死锁已排除」**，激活 / 软删写端与 hop INSERT 的交错仍未量（第四轮同一条裁决）。

### 自建登录与服务端会话（P7 第二轮 步 B'：`core/credentials.py` + `services/auth/` + `api/auth.py` + `db/models/auth.py` + 迁移 `0007_auth_session`）

这一节管的是「**进来的这个人是谁**」，与 `rules/acl.md` 那六条定案（「他能看什么」）是两层。
分层判据是一句话：**登录只判「进不进得来」，从不判「够不够格」**——`user.role` 不在这一层读
（读它的唯一生产通路是 `services/acl/guards.py:require_grant_admin`），把角色读进登录就是
第二份真值来源。B' 兑现的是**凭据来源**：`api/identity.py` 接缝、`ActorContext` 装配、
`_unknown_user` 那句不可枚举防线、既有端点门禁全部原样复用，一行语义都没换。

- **登录期与运行期的判据故意不对称**，两半各自对应一种写歪：运行期**绝不**重复查询层裁决
  （定案 3——接缝不判存在性、不判离职、不判租户归属，那些住在 `services/acl`），
  登录期**必须**判口令与「这行还能不能用」。写歪的形状是把接缝扩成第二份 ACL：
  一张现役票 + 一个已离职的人，走的是 `principals_for_user` 那句 **403**，不是 401。
  403 说「身份清楚了但无权」，把这条压成 401 就是宣布「票本身无效」，而下一次登录照样成功。
- **六支凭据拒登逐字同句**（租户查无 / 租户状态认不出 / 租户停用 / 用户查无 / 有账号无凭据 /
  口令不对）。措辞里**不含租户字样**——把「租户」写进文案等于宣布「这一支是租户那一半错了」，
  而六支合并的全部意义就是让客户端分不出是哪一支。**别照任何一句话数枚数**，判据是量具：
  `grep -oE 'reason="[a-z_]+"' src/kb/services/auth/login.py | sort -u`
  （数的是 `_deny` / `_deny_refused` 的入参，`_stop_reason` 那五档走的是另一条 `return` 分支，
  不在这条 grep 里，也不该在）。
- **每一次拒登恰好跑一次 scrypt**，含「用户查无」那一支（拿 `DUMMY_PASSWORD_HASH` 兜）。
  钉法是数 `verify_password` 的调用次数而不是断状态码——**断状态码挡不住「少算一次」**，
  而少算一次的症状不是报错，是「不存在的账号快、存在的账号慢」，响应时间本身成了账号枚举器。
  `DUMMY_PASSWORD_HASH` 必须是**合法的现行串形**（写成垃圾串 ⇒ 那一支悄悄变快，
  而只有 `tests/test_core_credentials.py` 拦得住）。
  参数（`SCRYPT_N=2**15, R=8, P=1, DKLEN=32, SALT_BYTES=16, MAXMEM=128MiB`）**不许为迁就测试调小**：
  本机单次 0.074s，**生产机未量**；默认 `maxmem` 32MB 会被 OpenSSL 当场拒绝，这是参数表里
  唯一一个「不写就静默起不来」的项。串形自描述（`scrypt$n$r$p$salt$hash`），所以旧参数串
  仍可验——轮换的前提是这个，不是「以后加一列」。
- **停权那一支是全仓唯一一支故意不同句的 401**（`account_stopped`），且**排在口令校验之后**。
  它与上一条看着矛盾，是一件事的两半：只有已经证明自己知道口令的人才听得到「账号已停用」——
  他不属于枚举者，是本人或已沦陷的凭据，而后一种情况下运维要给出的恰好是「找管理员」而不是
  「再试一次」。判据是**五档**：`deleted_at` / `left_at` / `status=left` / `status=disabled`
  四条账面痕迹，加一档「`status` 的值认不出」的兜底（真 MySQL 上 `mysql.ENUM` 把成员外的值
  静默折成空串，空串正好落进这一支）。优先级是刻意的（`deleted_at > left_at > status`），
  成因不同：删除是墓碑、离职是时间戳、停用是档位，运维要看「这行被谁怎么停的」；
  对客户端五者共用一句话，所以这里不需要为不可枚举做任何折让。**两侧都是「四条痕迹 + 一档兜底」**——
  读侧 `services/retrieval/principals.py` 那句「四条痕迹」数的也是账面写法，别把「四」读成上限。
- **裁定是「拒登 + 撤销现役会话」，后半句的实现位置被挪了，这一句必须写明否则后来人会以为它在跑**：
  撤销落在**写停权的那一刻**（步 C' 的停用端点、步 D'），不在登录路径上。两条理由缺一条挪动都不成立：
  *机制*——`core/db_sync.py:get_session` 在异常路径回滚（有用例钉着：
  `tests/test_core_db_sync.py::test_a_failing_request_rolls_the_flushed_write_back`），
  所以登录期写在 `raise` 之前 flush 过的东西**随异常一起消失**；要让它持久只有开第三处提交点
  （翻案规矩 5，本步明令不做）或让端点对这一支不抛而 `return error_envelope`——后者今天
  **不红任何闸**（`test_the_error_tables_covers_every_declared_code` 按全局声明集合比，不按端点追
  可达性），而「不红任何闸」正是不能选它的理由：它把 401 劈成 raise 与 return 两种机制，
  其中一种没有东西钉着。*语义*——**登录期撤销在时间上就是错的**：已离职的人不会再来登录，
  「等他自己敲门」对绝大多数离职者一次都不触发。代价点名：库里会留着「停权者的一张现役票」到自然过期，
  今天兜住它的是读侧（四档停权逐次重判回 403），所以撤销是**账面整洁 + 纵深，不是承重墙**。
  由此 `services/auth/sessions.py` 这一格**不交付** `revoke_all_active_for_user`——
  一个只有「未来的调用方」的库函数正是本轮点名要销的那笔债。
  **2026-12-16 步 C' 兑现了上面两处「步 C' 的…」，但两处名字都不对**，追加而不覆掉：
  ①写停权的那一刻落地为 `PUT /v1/users/{user_id}` → `services/roster/users.py:update_user`，
  **没有叫「停用端点」也没有叫 `disable_user` 的东西**（判据
  `grep -rn "disable_user" src/` 现量 0），停权是那一发 PUT 的一档状态而不是独立端点；
  ②`revoke_all_active_for_user` **已交付**（`services/auth/sessions.py` 里真有那枚 def），
  唯一生产调用方就是上面那一支，按档位映射 `revoke_reason`。
  上面那两句在 B' 当天是史实，读成今天是假话——**「不交付」的理由（没有调用方）恰好是被 B'
  自己点名的那笔债被 C' 销掉的过程**，别把它读成 B' 判断错。
- **Cookie 五格属性里两格不可关**：`HttpOnly` 与 `SameSite=Lax`（关掉任何一格都让本节的 CSRF
  口径失去意义）；`Secure` 由 `auth_cookie_secure` **可关**，默认 True，唯一的合法关闭理由是
  本机 http 冒烟。`Path=/`、`Max-Age=ttl`。**没加 `__Host-` 前缀**——它在 http 下被浏览器直接丢掉，
  等于把默认的本机联调弄坏；登记为在册收紧项而不是遗漏。**清除时的属性必须与签发逐字对齐**
  （`Path` 与 `Domain` 不对齐时浏览器视作另一枚 cookie，症状是「退出了但下一发还是 200」，
  且不报错）。
- **`kb_session` 出现多次一律 422，且判据只有一份**：`api/identity.py:session_cookie_of`
  同时被登录/登出（撤哪一张）与接缝（认哪一张）调用。**不走 `request.cookies`**——它是个字典，
  同名静默留一格，且 starlette 只从**第一个** `Cookie:` 头构造它（多条头的后一半直接看不见）；
  两条都是客户端可控的排序，症状是「我们认了排在前面的那一张」，与 `_identity_value`
  数身份头次数挡的是同一件事。登录那一支认第一条、运行期认第二条，是这一族最安静的坏法——
  两半各自都有用例，全绿。切分只在一条前提下成立：签出的值是 `secrets.token_urlsafe` 的输出
  （不含 `;` `=` `"` 与空白），**换熵源或换编码要回来改这里**，那是一次会静默改变「哪张票算数」的改动。
- **库里只有摘要**：`token_digest` 存 SHA-256(raw) 十六进制，明文 43 字符只在签发那一发的
  `Set-Cookie` 里出现一次。取向与 `user.phone_digest` 一致——**库里没有「看到就能用」的东西**：
  备份、从库、运维的 `SELECT *`、以及 `audit_log` 里将来被顺手记进去的任何一个字段，
  都不该等于交出一把现役钥匙。代价点名且必须连读：因此**不能按人列出他的现役会话**（无原文可反推），
  而那才是「登出所有设备」的真正形状。本轮两个决定因此是同一个决定的两半——
  不交付「按人全撤」，也不交付「取全部现役会话」的读端（`token_digest` 那条**全表唯一**索引为点查而建，
  开列表通路等于让「谁在做撤销」多一个可读面）。与「不扩 `ClaimedJob`」同类取舍：**签名形状先于便利**。
- **`UserSession` 不带 `SoftDeleteMixin`**：撤销走 `revoked_at` + `revoke_reason`。
  墓碑那一族说的是「这行曾经存在、权限要能回溯」，一张用过的票说的是「它被作废了，且作废要留时间戳
  与原因」，合成一列的下场是「撤销原因」无处安放。`revoke_reason` 是**普通 `String(32)` + 模块常量**
  （`logout` / `departed` / `disabled`），**不新建 ENUM**——新枚举列会进 A'-1b 那三条有序链闸的射程
  且只能末尾追加，这一格不值得为三个字符串扩比对面。
- **用户名大小写折叠：那条唯一键在 MySQL 上不分大小写，两侧 `func.lower()` 是必需的。**
  2026-12-16 在 `kb_p7r3`（MySQL 8.4.13.1）现量：`alice` 之后建 `ALICE` ⇒ **1062**，
  撞 `uq_user_tenant_username`；`user.username` 的 collation 是 `utf8mb4_0900_ai_ci`。
  **这条读数是判掉 §「加不加 `LOWER()`」的依据**：SQLite 区分大小写，把两处 `func.lower()` 删掉
  替身级**照样全绿**——只有真库能告诉你是「两个人共用一个账号」还是「两个账号」。
  同一族的第二条真库读数：`_read_user("alice   ")` 回 None（`utf8mb4_0900_ai_ci` 是 **NO PAD** 族，
  尾部空格参与比较）⇒ 登录侧那句 `strip()` 是**承重**的，不是整洁。
  **已知且接受的代价**：谓词写成 `LOWER(username) = LOWER(%s)` 之后
  `uq_user_tenant_username` 的**第二段用不上**，索引退化成「按 `tenant_id` 前缀扫该租户的用户」。
  登录是低 QPS 端点，而同一发请求里那 0.074s 的 scrypt 比一次租户内索引扫描贵几个量级——
  换回索引的写法是让两引擎的等值语义不同形，那笔账更贵。
- **零新提交点、零新行锁，且这两条各自有机器钉**：`tests/test_app.py::_COMMIT_QUOTA`
  那两处配额**未改也未红**（新文件配额 0）；`_TRANSACTION_QUOTA`（`api/deps.py` 恰好一处
  `with_for_update`）也未扩——会话按唯一键点查 + 状态谓词，不需要行锁。
  撤销的布尔返回值**一个字都不读 `rowcount`**。真库现量「撤一张已撤过的票」那一发两侧都报 **0**——
  那条 UPDATE 的谓词带 `revoked_at IS NULL`，匹配的就是 0 行，**它落在两种口径相同的那一批上，
  证不了差别**（本仓初稿把那个 0 归因成「MySQL 报改变数、SQLite 报匹配数」，2026-12-16 步 C' 撤掉；
  真实的差别是「同一台库、两根客户端管子」，canonical 在 `CLAUDE.md` 规矩 12，读数在
  `tests/test_roster_mysql.py`）；`revoke_session` 仍由「写前点读 + 写后回读」得出，处置一字未动；
  第二次撤销回 False 且**不覆盖** `revoke_reason`，靠的是 UPDATE 谓词里那句 `revoked_at IS NULL`。
- **登出的 CSRF 次序是一处「两处独立机制」，不是一个顺序 bug**：票无效 ⇒ 200 `revoked=false`
  （幂等成功，不查 CSRF）；票有效而令牌缺失/不符 ⇒ 401 `csrf_check_failed`。**四枚新错误码
  全 401、`is_permanent` 一律 False**，`csrf_check_failed` 与 `session_expired` 分开是刻意的——
  前者说「凭据的一半不对」，修复动作是「重取令牌」；后者说「没有凭据」，修复动作是「重新登录」
  （`core/errors.py` 那条「401 里也要按修复动作分码」的口径，与 401/403 不合并同族）。
  **变异复验 T1（2026-12-16）**：单独把 `_require_csrf` 挪到 `revoke_session` 之后，
  `tests/test_api_auth.py` **全绿**——CSRF 那一支走 `raise`，回滚使那次撤销从未落库，
  症状被另一条机制盖住了。要让它现形必须**同时**把 `except` 里的 `rollback()` 改成 `commit()`
  （两点变异），红才落在 CSRF 那一族四档全部。**这条读数的用处不是「测试不够」，
  而是写下「这一族的正确性由两件事共同撑着，单点变异测不到它」**。
- **加一枚错误码的连带，与「加一枚端点的连带」是两条轴，别并进同一张清单。**
  本格新增四枚 `UnauthorizedError` 子类。
  **计划写在 §4 的那句「必红」是预判错**（与 A'-2 那个「预判会红而实际不红」的 whoami 闸同族）：
  `tests/test_core_error_permanence.py` 的闭合集合用例 `test_the_permanent_family_is_exactly_the_declared_membership`
  只比**永久族**（`_PERMANENT_BY_NAME` 十一枚）——它先 `pkgutil.walk_packages` 全量导入再收
  `AppError` 的递归子类，筛 `cls.is_permanent`。一枚**非永久**的新类从这条筛子外面走过去，
  门禁一个字都不说。`_MUST_STAY_RETRYABLE` 也不兜：它是**按名字点名**的反向清单，
  不是「其余全部必须是它的一员」的闭合判据。
  所以 B' 这四枚的验收**只能来自主动补的用例**：`_AUTH_FAMILY_NAMES` 四发参数化
  （401 + 非永久 + 挂在 `UnauthorizedError` 之下，三件一起钉，少钉任何一件都会静默漂）。
  永久名单**不加**——这四枚不产生作业，`workers/settle.py:abandon` 永远看不到它们；
  这一句写进了那条用例的注释，因为「为什么不进名单」比「为什么不红」更容易被后人重问。
  端点那七件的落点：docs 小节 + 成功码行 ✓、文首「已交付」改口 ✓、文末「本轮未交付」改口 ✓（那句
  原本写着「自建登录属 P7」，兑现方换成本轮）、`_CALLS` 补两发 ✓、夹具补 seed ✓、
  删掉那句 `RequestMeta` 零消费者的在册欠账 ✓（`api/auth.py` 是 `audit_columns()` 今天唯一生产调用方，
  判据 `grep -rn audit_columns src/`）、错误码表**这次是只补不删** ✓——四枚是本轮新建的类，
  此前不在「今天不可达」表里，与「码早就声明过、这轮才有端点走到它」那种搬行（`conflict` 一族）
  是两种情形，别混读成一个模板。
  **顺带量到那张清单自己的沿革算不通**（在册不修，修它要考古步 AA/AB 的每一件落在哪）：
  那句「步 W 记的是五件，步 AA / AB 各加两件，步 AC 加三件」按加法给 5+4+3=**12**，
  而它下面「现在逐件列」的清单是**七件**（判据
  `awk '/加一枚端点的连带必改今天走的是七件/,/计数句不再是其中一件/' .claude/rules/http-entry.md | grep -c '^  [0-9]\.'`）——
  差的五件（读端不设闸、越界 id 两方言、`_FROZEN_KINDS` 守卫、永久名单第三处、本文件那句「没做的事」）
  在沿革句的括号里点过名，却从未落到清单上。**这正好是该清单那句「没有任何一道门禁发现它变短或变长」的实证**。
  **后半句在 2026-12-17 步 F' 被裁为「不该列」而不是「漏列」**：那五件里三件是那一轮的判定、
  一件属另一条轴（加一枚错误码的连带）、一件是清单第三件的同义重复——补进去等于给下一位交付端点的人
  派三件并不存在的工作。裁决写在同文件「沿革那笔加法不成立」那一节，清单保持**七件**；
  那一节同时把上面这条区间式判据换成旗标式（**换法不改今日读数，仍 7**——坏法要等起点句长出第二处才显形）。
- **`_CALLS` 那两发的夹具接函数而不是字面 raw token**（`tests/test_api_docs.py`）：
  会话列落库的是摘要，字面 token 会让「文档对拍」变成对一个库里不存在的值的对拍，
  且哪天熵源换了它照样绿。夹具把 raw 经 `token_digest` 之后再进表，红才落在契约上。
- **配置面三项的形状各有理由，且**`auth_*` 那两枚**不触发**规矩 23 的构造期闸**：
  `identity_source` 加第三档 `session` 而**接缝不动**（换的是凭据来源）；
  `auth_session_ttl_seconds` 默认 8 小时、上界 30 天是**有意的天花板**——撤销只有三条通路
  （登出 / 将来写停权那一刻 / 自然过期），一条挂五年的票等于把「撤销立刻可见」那笔本钱
  靠 TTL 重新借出去；`auth_cookie_secure` 默认 True，逃生门留给显式声明而不是留给开发
  （跑在 http 上却忘了关这一位的症状是「登录 200 而浏览器从不回传 cookie」，落在运行期不在配置期）。
  两项都**没有**配套 `model_validator`：`ttl` 的界由 `Field` 表达，`session` 档不依赖任何
  「非它不可」的配置项——`auth_cookie_secure=False` + `identity_source=session` 是内网 http
  下一个**能跑**的部署，不是自相矛盾的进程，归部署口径不归构造期闸。
  **命名这一族要现量而不是听传闻**：`tools/env_example.py:SECRET_MARKERS` 是六个字面
  （`password` / `secret` / `token` / `api_key` / `access_key` / `aes_key`），按**子串**命中字段名，
  但清空还要过一道类型闸——只有注解类型**不可解析**或属 `str` / `SecretStr` 时才当凭据。
  那道类型闸本身就是那次事故的产物：`"token"` 命中过 `CHUNK_MAX_TOKENS`，渲染成空值后
  `int` 收空串报 `int_parsing`，`cp .env.example .env` 之后应用直接起不来。
  判据（现量 `Settings` 命中 marker 的字段名）：
  `uv run python -c "from kb.tools.env_example import SECRET_MARKERS as M; from kb.core.config import Settings; print([n for n in Settings.model_fields if any(m in n for m in M)])"`
  ⇒ 九项命中，`auth_session_ttl_seconds` 与 `auth_cookie_secure` **都不命中**（且即便命中，
  一个是 `int` 一个是 `bool`，类型闸也不会清它们）。
- **本步新引入一条量具限制**：`TestClient` 的 per-request `cookies=` 参数在 starlette 1.10.0 上是
  `DeprecationWarning`（`tests/test_api_docs.py` 两发出现）。它现在能用，但**别把它读成产品噪声**，
  也别顺手改成 client 实例级 cookies——那会让同一发请求里的第二发带上上一发的票，
  正好掩盖本节「登出后同一张票立刻召不回」那条验收。改法要连用例一起判。
- **仍未收口 / 未验（范围，不是遗漏）**：**限流**没有（约 0.074s/次 ⇒ 十几个 QPS 吃满一核，
  生产机数字未量，这笔债写在 `CLAUDE.md`「仍在后面」）；**登录端点不校 CSRF**（它没有可信上下文可破坏，
  但这意味着 CSRF 防线只覆盖登出那一族）；`__Host-` 前缀在册待收紧；
  **并发「登录 × 离职撤销」的交错只写判据、未量**——**别读成「竞态已排除」**（同第四/五轮对死锁那族
  的裁决口径，读侧那一句 403 是今天唯一的兜底）；口令策略（长度、复杂度）属建号侧，即步 C' 与 D'——**2026-12-16 步 C' 只兑现长度那半**：
  `core/credentials.password_length_issue` 是全仓唯一一处长度判据，生产调用方只有
  `services/roster/users.py`（判据按**调用式**扫：`grep -rn "password_length_issue(" src/`
  现量两枚命中 = 一枚 def + 一枚调用。裸名扫是七枚，其中三枚是散文引用——**计数句的判据必须与
  结论同形**，否则下一位复跑会拿到七并把这条读成假话），
  CLI 那一半属步 D'；**复杂度到今天仍未裁**，别把「长度已落」读成「策略已定」；
  一人多端会话列表、refresh token、`whoami` 扩键、整链真依赖串链全部不在本格（串链属本轮收口）。
  真库那八发的逐条读数在 `tests/test_auth_mysql.py` 与台账 `docs/progress/p7-round2.md` 的步 B' 那一格。

### 名册写端一族（P7 第二轮 步 C'：`api/roster.py` + `services/roster/`）

零迁移、零新配置、零新依赖。七枚端点：`POST|GET /v1/departments`、`GET|POST /v1/users`、
`PUT /v1/users/{user_id}`、`GET|PUT /v1/users/{user_id}/departments`。
**业务判据的 canonical 在 `services/roster/` 三份模块头，对外字段表在 `docs/api.md`，
本节只写跨层的那一面**（三处各管一层，别互相抄——步 AA/AB/AC 立的分界）。

- **成功码恒 200，本模块不出现 201**。现量：`grep -rn "status_code" src/kb/api/` 只有 `health.py` 一处。
  （2026-12-16 交付前复核：本模块 docstring 原先那句「只有 `health.py` 写过 `status_code`」
  让这条 grep **抓到它自己要排除的东西**——判据自污染，同规矩 25 那族。改成「写过响应状态码」。）
  理由不是「保持一致」而是幂等语义：`created` 与 `already`、`replaced` 与 `unchanged`
  对客户端的下一步动作是同一件事，分到 201/200 会让重放的客户端必须写两个分支。
- **`PUT /v1/users/{user_id}` 的 `role` 与 `status` 是必填体字段，没有默认值**——
  给它们任何默认，PUT 就在语法上仍是 PUT、在语义上退成 PATCH，而下场是一发只带
  `{"display_name": …}` 的请求把这个人**静默降成 member 并静默激活**。
  「不改」在这一形状里不存在；两枚可选格省略与显式 `null` 同义。
- **操作人只来自 `ActorDep`，请求体里不开 `operator_id` 这一格**。本包是 `user.role` 的第一个写者，
  而「谁设的角色」是角色闸将来唯一能追溯到的东西；更要紧的是**今天没有审计表承接它**
  （`audit_log.target_type` 冻结为 `"session"`，`user` 表没有 `created_by`，补它要一枚迁移）。
- **本族给全仓添了第一枚名册侧行锁，而它不在任何配额表的射程里**：
  `services/roster/users.py:resolve_user` 的那一读取 `with_for_update`，三个写入口共用它
  （步 C' 交付态：`grep -rn with_for_update src/kb/services/roster/` 现量一处，
  `services/roster/__init__.py` 模块头条点名它是本包唯一一处）。锁的理由在服务层：
  三个写入口全是「读前态 → 判差集 → 写」，没有锚点时两个管理员并发改同一个人会写出
  「后写的静默盖掉前写的角色格」。
  它与步 B' 那句「零新行锁」**不冲突**——那句说的是会话通路（`services/auth/`），
  但引用它的人要看清射程：**两张配额表钉的都是提交点与事务边界（`session.commit` / `session.begin`），
  不钉 `SELECT … FOR UPDATE`**。所以「加锁没红任何闸」是配额表的形状而不是「加锁被批过」。
  锁的必要性住在服务层（读现状与写差集必须同持一行，否则两个管理员的 PUT 会互相看不见对方刚写的边），
  HTTP 面唯一要知道的后果是：`get_session` 在响应**之后**才提交，那一把 `user` 行锁按住到 teardown 为止，
  所以同一人的并发写端点请求是串行的（低 QPS 面，接受；它同时挡住了「归属替换与改档位交叉写」）。
  - **追加（2026-12-17 步 D'）：那一处变成两处，判据同为
    `grep -rn with_for_update src/kb/services/roster/` → 现量 2。**
    第二处是 `services/roster/users.py:_live_super_admin_ids`——「最后一个现役超管不可被停权」
    那一档的计数读，口径与服务层判据的 canonical 在 `users.py` 模块头第八条。
    **它不是「读端加锁」**（那正是老那句谓词担心的方向），它是「写之前必须知道还有没有别人」，
    与上面规矩 15 那半句同源：不取锁的那一发读的是别人可能正在改的基数，两个管理员各停一枚
    超管时两边都看见「还有另一个」，双双放行，落库后零枚可用超管。
  - **那半句「两张配额表不钉 `SELECT … FOR UPDATE`」在两处上同样成立**：加第二处没红
    `_COMMIT_QUOTA` / `_ENTRY_TX_QUOTA` 任何一张。当场红的是 `tests/test_roster_users.py`
    那道**按计数**说话的老闸（`assert len(lock_sites) == 1`）。裁决是把闸从计数改成**点名**
    （`test_the_module_writes_no_commit_and_locks_only_the_two_named_reads`，成员恰好等于
    `{resolve_user, _live_super_admin_ids}`）——留计数式就等于下一格合法锁位要再改一次谓词，
    而「点名 + 默认红」正是两张提交点配额表一直在用的形状（`tests/test_app.py::_COMMIT_QUOTA`、
    `tests/test_process_worker.py::_ENTRY_TX_QUOTA`，缺表项按 0）。
  - **锁序钉成「范围 → 主键」**（计数读排在 `resolve_user` **之前**），代价是停权那一发多一条
    next-key 范围锁、**只在停权档数人**（`status=active` 那一发不数；判据是语句计数差额而不是
    绝对值，避免与撤销内部的读次数耦合）。两发并发 PUT 各停一枚不同超管时的形状（等待 / 死锁 /
    双通过）**未量**，真库那一发在 `tests/test_bootstrap_mysql.py`；写完判据不等于写完结论。
    SQLite 上 `FOR UPDATE` 在编译期被丢弃，所以「锁序」与「只数一次」两件事**只能按源码守**
    （同仓 AST 次序闸 `test_the_super_floor_speaks_after_the_self_gate_and_before_the_write`），
    把变异挪到 `resolve_user` 之后，替身级行为一字不差——那是本仓第三条「量具看不见但判据钉得住」的读数。
  - **追加（2026-12-17 步 A-4）：第三条角色读落地，而它刻意不取锁，上面那条判据因此换了形状**。
    `services/roster/users.py:read_actor_facts` 是全仓第一枚**回显读**（`GET /v1/whoami` 用它取
    `role` / `display_name` 两格），不锁的理由与三条代价在 `users.py` 口径九。
    **裸名那条判据一直不可复现**：`services/roster/__init__.py` 模块头条那句话里带这个词，
    而它从步 C' 起就在，于是它复现出来的数总比记下的数大一枚（C' 记 1 而量 2，D' 记 2 而量 3）——
    **坏的是命令，两处结论都对**，因为锁位真的只有点名的那两枚（本仓「判据自污染」第五发，
    同 `core/credentials.py` 那一族）。**换调用式**：
    `grep -rn "[.]with_for_update(" src/kb/services/roster/` → **2**，成员仍是点名的那两枚。
    `read_actor_facts` 不在里面**正是这一格的验收项**：把回显读改成锁定读，等于把全站最热的只读
    端点排在管理员 PUT 的行锁后面。锚是
    `tests/test_roster_users.py::test_the_module_writes_no_commit_and_locks_only_the_two_named_reads`
    ——它按**名字集合**说话，所以新增一处锁会红、新增一处无锁读不会；
    「不取锁」在替身级只能这样守（上一 bullet 已量到 SQLite 上 `FOR UPDATE` 编译期即被丢弃）。
- **三枚读端刻意不设角色闸**（两枚列表 + 一枚归属读），判据 = 租户边界。
  代价按分量排：`GET /v1/users` 交出的不是「组织长什么样」而是「公司里有谁、叫什么、担任什么角色」
  ——PII 与角色分布两份情报；`GET /v1/users/{user_id}/departments` 交出的是一张**个人画像**。
  这一句**必须写进 `docs/api.md` 而不是只留代码注释**：它是可以被收紧的一格，
  而现在被读成产品意图；日后收紧时改端点那一句 + 契约，别在端点里加一行静默的闸。
- **分页与文档列表是两套常量**：`page_size` 默认 100 / 上界 500（文档族另有 `DOCUMENTS_PAGE_SIZE_*`），
  量级不同（部门与人是几十到几千，文档是几万）。游标是 **id 升序的 `after_id`**，
  不是文档族的 `before_id` / DESC——名册要整树浏览，翻页方向跟着树的稳定序。
  上界挡的是「`page_size` 会进 `limit()`，无上界时它是唯一一个由调用方决定的成本项」。
  `Query` 里**不能**放默认值（FastAPI 0.165 装饰期抛 `AssertionError`），
  所以「形状与缺省分居两处」是语法不是选择。
- **`PUT .../departments` 的体是裸数组且有上界**（`MEMBERSHIP_MAX = 100`）：
  它是全仓第一枚「体不是对象」的端点，`tests/test_api_docs.py` 的 `_CALLS` 请求形状类型因此放宽
  （见 `docs/api.md` 门禁一节）。上界不是防客户端不守规矩，是因为归属边是**逐条 savepoint 插**的——
  列表长度直接等于语句条数。
  **定义处 2026-12-16 复核时从 `api/roster.py` 搬进 `services/roster/memberships.py`**（原为模块私有
  `_MEMBERSHIP_MAX`）：步 D' 的 CLI 绕过 pydantic 直接调服务层，判据留在 HTTP 半边上界就等于没有；
  `Body(max_length=…)` import 的是同一个对象，判据
  `tests/test_api_roster.py::test_the_frozen_literals_still_match_the_source` 按 `is` 钉（100 在
  小整数缓存外，`==` 顶不掉一次「两处各自写死 100」的漂移）。
  计数口径也一并改口：上界数的是**提交进来的原始条数**而不是去重后的集合大小——
  去重让 `[1,1,…]` 一百次变成一条，而付成本的是语句条数。
- **步 C' 交付态那四枚 reason 码是这一族的全部 409 语义**：`closure_self_row_missing` /
  `self_change_refused` / `username_reserved_by_deleted_user` / `membership_edges_not_applied`。
  第三枚从 HTTP 面**不可达**（本步没有删除通路 ⇒ `user.deleted_at` 仍零写者），
  它是为历史行与手工写库留的形状。判据
  `grep -rn '"reason": "' src/kb/services/roster/*.py` 步 C' 现量四行。
  **追加（2026-12-17 步 D'）：同一条判据现量 7 行而对外是 5 枚**，两处变动——
  新增 `last_super_admin_refused`（最后一个现役超管不可停权，`services/roster/users.py` 口径八），
  以及 `seed.py` 那两枚（`tenant_not_active` / `username_holds_another_role`）**从不进信封**
  （它们活在那枚一次性 CLI 的 stderr 里）。于是这条 grep 从 D' 起**不再等价于「对外 reason 清单」**，
  按它数对外枚数会多数两枚；要量对外那一族得再减 `seed.py`
  （判据 `grep -rn '"reason": "' src/kb/services/roster/*.py --exclude=seed.py` 现量 5）。
  **第四枚是交付前复核补的，不是原设计**：归属替换原先在「回读说边没了」时只记一条 warning
  并回 200——那是规矩 12 的反面（回读都读了却不判定），症状是「端点说 replaced 而库里那条边不存在」，
  且 receipt 的 `removed` 集合会被外租户脏行污染（`_rows` 原先不过滤 `Department.tenant_id`）。
  两支分开是有意的：回读回答「炸的是不是我们预期的那条约束」，集合差回答「最终形状对不对」，
  前者挡 `IntegrityError` 把外键/非空冒充成唯一键（`_edge_row_present` 认不出就原样上抛换 500），
  后者挡「约束没撞但边就是没了」。canonical 在 `services/roster/memberships.py` 口径六。
- **「零新提交点」在这里是被钉住的，不是自觉**：`tests/test_app.py::_COMMIT_QUOTA` 走的是
  「逐文件取配额、缺表项按 0」的算法（`_COMMIT_QUOTA.get(relative, 0)`），所以 `api/roster.py`
  **不必登记**就已经是配额 0 —— 写一句 `session.commit()` 当场红在
  `test_the_commit_sites_are_exactly_the_four_adjudicated_ones`（2026-12-17 步 D' 摘掉过名字里的
  `http`：表里第一次有了非 HTTP 侧那一格，那个限定词就成了新的一句话假话；2026-12-19 格 5 又改了
  数目那枚字——同理），红话点名文件与次数。
- **名册不在 `test_job_chain_closed.py` 的根集里**（`_ENTRY_FILES` 只有 `intake.py` 与 `api/acl.py`），
  所以「后来人给名册接上派发」不会红在可达性那几条，只会红在断言 6 那条
  「派发调用点恰好四处（三个文件）」的**计数**上。这条差别要记着：根集是可达性的入口，
  计数是接线性的闸，**少一枚根不等于少一道闸**，但红话会从「哪个文件多排了」退化成「数目不对」。
  真正逐模块钉死的是三枚 AST 闸，见 `.claude/rules/acl.md`「名册写端不派发」。
- **CSRF 不覆盖这一族**：`session` 档的 CSRF 判据只住在登出那一发（`api/auth.py`，
  判据 `grep -rln csrf src/kb/` 命中里 HTTP 面只有 `api/auth.py`）。于是名册的四枚写端点在
  浏览器侧靠的是 `HttpOnly` + `SameSite=Lax` 两格，**没有同步令牌这一道**。
  这不是 B' 的口径变了，是 B' 那句「CSRF 防线只覆盖登出那一族」在 C' 之后**覆盖面变宽了**：
  新增写端点每多一枚，那一族的暴露面就同步大一格。要收口得先裁「哪些端点算改状态」，属独立一格。
- **冷启动在这里是死锁的**：写名册要 `kb_admin` / `super_admin`，而库里第一行 `user`
  只能由名册端点写 ⇒ 全新部署建不出第一个管理员，README 那串冒烟 curl 全不通。
  兑现方是步 D' 的 `processes/bootstrap.py`；「名册已交付」对外不等于「能自助建号」。

### 静态挂载与 SPA fallback（P8 第一轮：`api/static.py` + `main.py` 的第八格）

零迁移、零新依赖、零新配置字段、**零新提交点**（`tests/test_app.py::_COMMIT_QUOTA` 一字未动，
`api/static.py` 不在表里因此配额就是 0）。补的是「同源单进程托管前端」这一格，
它是本轮唯一**没有任何既有闸看守**的通路——`tests/test_app.py` 与 `tests/test_api_docs.py`
那几族路由树形状断言本来是把「顶层非 `APIRoute` 的增量」当违规来挡的，而 `Mount` 恰好是
唯一合法的增量，且它**不是 `Route` 子类**，那些过滤器结构上看不见它。所以看守它的锚只有
`tests/test_static.py`，本节每条口径对应那一发锚。按「写错会静默出错」排序。

- **`create_app(web_dist=…)` 是八个缝里唯一「`None` ≠ 用真默认实现」的那一个**，它读作「关掉这一项」。
  这处偏离是地基而不是风格：静态面的「真默认实现」是磁盘上一份构建产物，不是一个可默认构造的客户端，
  而**「测试世界恒无静态面」必须不依赖测试进程的环境**。做成 `Settings` 字段就做不到——
  `tests/conftest.py` 的 `client` 夹具裸调 `create_app()` 并吃进程级 `get_settings()`（含 `.env`），
  于是谁本地 `npm run build` 过、`.env` 里留一行，全库测试看到的路由树就变了，
  而它的红法是一条用例突然变绿/变红且归因指向刚改的代码。环境变量路线下测试进程不 export 就恒干净。
  **代价要连读**：跑测试的那个进程若显式 export 了 `KB_WEB_DIST`，模块级 `app` 就会跟着挂——
  这是「显式声明就照办」的另一半，不是漏挡。附带躲开的三处连带：`make env-example`、
  `tests/test_env_example.py` 的凭据/字段对拍、compose 必填闸。
  判据（现量 `web_dist_from_env` 的调用式命中）：
  `grep -rn "web_dist_from_env(" src/` → **2** = 定义与 `main.py` 那一发调用
  （**按调用式扫**，裸名扫会把 `static.py` 的 `__all__` 字符串也算进去，同 `password_length_issue` 那一课）。
- **挂载时机是承重的，且今天没有任何机制能事后修正**：Starlette 按注册序匹配，
  把挂载排在 `app.include_router(api_router)` **之前**会让静态面抢下 `/v1/...`，
  症状不是报错而是「API 全部返回一屏 HTML」。锚是
  `tests/test_static.py::test_the_mount_is_the_last_top_level_route`（钉的是**序**，不只是数量）。
- **保留首段必须从路由树「递归」现算——这一格本轮真炸过一次**（P8 第一轮：实现按
  `app.routes` 直读写完后，行为面那几发锚**全绿**，因为坏的一面恰好没打在会被误判的路径上；
  补上「保留集覆盖 `/v1`」那一发才红出来）。现量事实是：
  **fastapi 0.165.2 的 `include_router` 不扁平化**——`app.routes` 顶层只有四枚 FastAPI 自带的
  `Route`（`openapi.json` / `docs` / `docs/oauth2-redirect` / `redoc`）加**一枚** `_IncludedRouter`，
  而后者是 `BaseRoute` 而非 `Route`、**没有 `path` 属性**，真路由挂在它的
  `original_router.routes` 里（还能再嵌套）。按顶层直读得到的保留集是
  `{docs, openapi.json, redoc}`，于是 `/v1/...` 与 `/healthz/...` 全都不在保留集里。
  同款递归在 `tests/test_api_docs.py` 的 `_leaf_api_routes` 早已存在——**它早就知道这件事，
  本模块是第一处按 `app.routes` 直读的地方**。两份不合并（src 不得 import tests，
  测试侧那份还要认 `APIRoute` 上与本模块无关的字段）。
  **由此得一条通用的判据纪律**：本仓凡是「按路由树数端点/数路径」的断言，直读顶层就是一发
  **空转**——两边都是空列表，永远绿。`tests/test_static.py::_leaf_paths` 与它那条
  `assert any(path.startswith("/v1/"))` 的正对照就是给这条纪律上牙的（那一发第一版正是恒绿的）。
- **两个从 starlette 交下来的形状是现量，不是防御性写法**：
  ①`BaseRoute.__init__` 对挂载路径做 `rstrip("/")`，所以 `app.mount("/", …)` 登记下来的
  `Mount.path` 是**空串**——按 `WEB_MOUNT_PATH` 的字面值断这一格会红在一件不存在的事上；
  ②`StaticFiles.get_path` 递给 `get_response` 的 path **不带前导斜杠**，且根路径是**一个点**
  （`normpath('')`），不是空串。判错②的症状恰好是「首页 404 而深链正常」，
  那是被人看到的第一格，所以 `_relative()` 的归一有独立一发锚。
  还有一条同族的旧账：`StaticFiles(html=True)` **不做深链 fallback**（它只把目录路径翻成
  `index.html`、落空再翻 `404.html`），所以 history 模式必须自写子类——别以为加一个参数就能免掉
  `SpaStaticFiles`。
- **404 三分的承重点是「不手拼响应」**：保留首段与带扩展名的资源都是**重抛**
  `StarletteHTTPException(404)`，落回 `core/errors.py` 的 handler 出统一信封。
  手拼一份 `JSONResponse(content={...})` 当下长得对，而「恰好对」正是漂移的开始
  （同 `main.py` 文件头第 2 条那段历史），且信封构造点全仓唯一是**按 AST 数**的——
  `tests/test_static.py::test_the_static_module_writes_no_envelope_and_opens_no_transaction`
  把这一格与「零提交点」一起钉住。断言的牙齿在 **content-type** 而不是状态码：
  404 两边一样，把 HTML 当 404 交出去也「看着对」。
  保留集不手抄这件事本身有锚（`test_a_newly_registered_root_route_is_reserved_without_editing_a_list`：
  先给应用加一枚根级端点再挂载）。
- **缓存头这对是运营坑不是优化**：`assets/` 前缀 → `public, max-age=31536000, immutable`
  （Vite 内容哈希名，改名即失效，所以可以钉一年）；`index.html` 与**所有 fallback** → `no-cache`。
  shell 被启发式缓存的下场是「发版了但用户还是旧页面」，且它不会报错。
  **shell 每请求现读字节**而不缓存在构造期：同一进程里重建产物后深链要立刻拿到新 shell，
  把字节钉进内存等于把同一个事故从缓存头那一族搬进这一格。
- **两个形状登记为已知、不特修**：深链上发非 GET 回 **405**（`Mount` 吃全部方法而静态目录只认
  GET/HEAD——同源部署里真出现它只可能是笔误，如实报「方法不对」比回一个 200 的壳可诊断）；
  dist 在场但缺 `index.html`（构建中断留下的半套）**照常装配**，坏形状暴露成一个红 404 而不是
  一句启动失败——装配期只查目录在场，查文件在场那一半挪到了请求期。
- **路径穿越的判据是响应体不含哨兵串，不是状态码**：403/404/200 里只有 200 才真的坏，
  而「200 + 壳」与「200 + 越界字节」在状态码上长得一样。夹具在 dist **外面**放一枚哨兵文件，
  并配一发「dist 内真文件拿得到」作正对照——否则负断言会红在「整面坏掉」而不是「越界」。
- **未验 / 在册（别读成已验）**：本节全部读数到**替身级 + 真进程 curl**
  （`tests/test_static.py` 经 `TestClient`；`uvicorn kb.main:app` + `KB_WEB_DIST=frontend/dist` 直连量过
  `/`、`/login` 深链、`assets/*` 的 `immutable`、`/v1/nope` 的信封、`/healthz`）。
  **真浏览器未跑**（SSE 流式与 cookie 语义要它）；**镜像内构建未跑**（`node:22-alpine` 那层的
  mirror 可达性本仓从未量过）；`KB_WEB_DIST` 因此**不进** `.env.example`——它是部署期旋钮，
  不是应用配置，做成 Settings 字段那条理由同上。

### 问答历史读端一族（P8 第一轮 2026-12-18：`api/qa_sessions.py` + `services/qanswer/reads.py`）

两枚只读端点：`GET /v1/qa-sessions`（按人列会话，降序）与
`GET /v1/qa-sessions/{session_id}/messages`（按会话读消息，会话内序号升序）。
`qa_session` / `qa_message` 两表此前在 HTTP 面上**没有任何读端**——`src/kb/api/` 里唯一的消费方是
`chat.py`，而它读会话是为了往里面追加消息（`load_qa_session` 是写路径的前置闸，不是对外投影）。
判据 `grep -rn "services\.qanswer" src/kb/api/` 现量两个文件（`chat.py` 与 `qa_sessions.py`），
所以「第一批读者」这句要限定成**第一批只读读者**才成立——不加限定就是把 `chat.py` 那发读算成没有。

- **归属谓词只有一份，且 `owner_id` 不开查询串**。2026-12-18 用户裁定「只读自己」（管理员也不给
  跨人读数），落实方式是 `tenant_id + owner_id` 这对条件在 `records.py:load_qa_session`（写侧）与
  `reads.py:_require_own_session`（读侧）**逐字相等**，两侧都只吃 `ActorDep` 进来的 `actor_user_id`。
  开一个 `?owner_id=` 就等于交付「按人读别人问答正文」的端点，而它将来一定被当成「管理员视图的开关」
  顺手用起来。这一族因此**连角色闸都不设**：谓词已经把可见集收到本人，`super_admin` 与 `member`
  拿到逐字相同的响应（配了一发对拍用例：同一坐标、两种角色、同一个 404）。
- **读不到的四种事实并成同一句 404「会话不存在」，但其中一支经 HTTP 不可达**。四种是
  不存在 / 跨租户 / 别人的 / `owner_id` 已被级联抹平（`user` 行删掉后那枚 `SET NULL` 把会话变成无主）。
  「跨租户」那一支从端点**打不到**——跨租户的 `x-user-id` 在 `api/identity.py` 就是 403，所以它是给
  直调服务方的下游闸。**已关闭的会话不在这一族**（下面第 6 条）。话术与写侧逐字同句同码是刻意的：
  同一枚坐标在两个端点上给不同的话，就又是一台存在性预言机。
- **判定读与回显读是两种读，本族是后者，因此零 409**。`records.py:recent_turns` 要把历史喂进
  提示词，遇到读不懂的 `role` 必须抛 409（宁可拒答也不把脏值当合法角色拼进上下文）；`reads.py` 把库里
  有什么原样交出，所以走**窄列 + `cast(..., String())`**（规矩 11 那一档：真 MySQL 把 ENUM 脏值静默
  折成空串——`tests/test_api_qa_sessions_mysql.py::test_a_dirty_role_becomes_an_empty_string_when_strict_mode_is_off`
  第一次在 `qa_message.role` 上量到 `("", 0)`；整实体读则在 SQLite 侧行加载期抛裸 `LookupError` 长成 500）。
  **两族不可互相顶替**：把回显读
  改成 409，等于让「历史上有一条脏行」变成整场对话永远读不出来，而处置本来是「照显示、另开一轮修」。
- **服务层那四枚 `ValueError` 走不到 HTTP**（`reads.py` 的 `page_size` 与两枚游标的自校验）。它们是给
  直调方的，端点侧 pydantic 先挡成 422。所以本族的 422 只来自 `Query` 约束；真有 `ValueError` 逃出
  就是规矩 21 的那一格（500 + 日志，不是信封）。
- **两枚游标不共用封装，且停不停只判 `has_more`**。会话是 `next_before_id`（DESC），消息是
  `next_after_ordinal`（ASC 但**序标键不是 id**，全序由 `uq_qa_message_session_ordinal` 保证）。
  契约与前一条「文档读端」那一节逐字相同：空页 ⇒ null，非空页 ⇒ 本页末项，**末页也给数**，
  所以 null 说的是「这一页一条都没有」而不是「后面没有更多」。`after_ordinal` 的下界是 `ge=0`
  而不是 `gt=0`（`ordinal` 从 0 起），照抄 `before_id` 那族会把第二页永远 422 掉且看着像正常边界校验。
  界面侧的后果在 `rules/web.md`「契约里挑出来的、界面最容易写歪的九格」里游标那一格。
- **排序键是 `qa_session.id` DESC，不是 `last_message_at`**。这一条否证了 `records.py:touch_qa_session`
  原句里那句「历史会话列表的排序键」（它从写下到 2026-12-18 没有读者，因此没有反例，本步是第一次有人
  拿它当排序键）——已就地收窄，列仍刷新，因为它是将来「活跃序」那一格的输入，停止刷新会让补做时的
  历史读数回不来。现存的后果如实写：一个很久以前开、今天还在用的会话会排在列表后面。
- **今天恒定的两格照样交，因为它们是账面事实而不是派生判断**。`is_closed` 恒 `false`（现量
  `grep -rn "is_closed" src/kb/`：唯一写点是 `records.py` 里 `open_qa_session` 的 `is_closed=False`，
  另有两处是读侧的列选择与写侧的 `is_(False)` 谓词，**零写者把它改成 true**）；`channel` 恒 `"web"`
  （`SessionChannel.ROBOT` 随三家 IM 入口作废，无生产者）。行里**没有 `message_count`**：那是聚合，
  逐行现算会把一次浏览变成 N 条 `COUNT`。所以界面不许显示「这一场有多少条」也不许显示「共 N 场会话」
  （两枚端点都不交 `total`）。
- **加一枚端点的连带必改那七件，本格的落点里有两件是「没有目标」**。已落四件：`docs/api.md` 两个
  `###` 小节、文首那句话改口、`tests/test_api_docs.py::_CALLS` 两发、`live` 夹具的 seed。
  **第 3 与第 6 件经现量没有对象**——`docs/api.md` 文末「本轮未交付」清单里从来没有「问答历史无读端」
  那一行（那句从未写过，因此不是「改口」而是无处落），别为了让清单好看而先写一行再划掉它。
  第 7 件（两张错误码表不互顶）本格**零新码**：复用 `not_found` / `validation_error`，其中
  `not_found` 那一行同步过，且同步时第一次改口只核了 HTTP 可达性、没读 `_require_own_session` 的
  docstring，第二次才定稿为「枚数是四、成员不是原来写的那四个」。
- **零新提交点，且新文件不在配额表里正是想要的行为**。`tests/test_app.py::_COMMIT_QUOTA` 按
  `.get(relative, 0)` 取值，`api/qa_sessions.py` 与 `services/qanswer/reads.py` 都不在表内因此配额恒 0；
  谁把 `.commit()` 加进这两份文件，那发闸当场红。**别给它们补表项**（补表项=批准，读端不需要批准）。
- **状态：替身级 + 真 MySQL 两档已跑**。`tests/test_api_qa_sessions.py` 现量 **50 passed**
  （36 发函数经参数化展开）；`tests/test_api_qa_sessions_mysql.py` 现量 **16 passed**（2026-12-18，
  主栈 `kb_p7r3`，`alembic_version` = head）。逐格读数与被它否证的两句原话在
  `docs/progress/p8-round1.md`「问答历史读端的真 MySQL 读数」一节。未收口且已在注释点名：
  活跃序 + 「时间 + id」复合游标、「跳到最新」的反向消息游标、`message_count` 聚合、`feedback` 零写者、
  JSON 列脏值不修不报警。**「同一组用户动作」那句已失效**——这一档不需要 `make bootstrap` 也不需要
  新建库，它跑在既有 scratch 库上；仍欠的是**真浏览器**与**真进程栈**那两档，不是这一档。
- **真库那一档新增一条跨模块的库侧事实**：`information_schema.columns.column_default` 回 NULL
  **不等于**「这列没有默认值」。NOT NULL 的 ENUM 列即使 DDL 里没有 DEFAULT 子句，也有**隐式默认 =
  成员表第一个**，且 `STRICT_TRANS_TABLES` 下省略它**不退 1364、零 warning**（`role` → `'user'`、
  `channel` → `'web'`，序号都是 1）。撞 1364 的是同表里非 ENUM 的那些列（`tenant_id` / `ordinal` /
  0004 那枚 `degraded_codes`）。后果按通路分：写方没填与写方填了首档在库里**同形**，
  所以「ORM 显式给值」是唯一的**意图**来源而不是防线——库不拦这一格。

### 散文不写端点总数（P6 第五轮 步 Z）

对外文档与注释里**不写「几枚端点」这类计数句**，改成指向 `docs/api.md` 的「## 端点」那一节——
那一节由 `tests/test_api_docs.py` 按运行时路由树**双向对拍**，是一张真列表而不是一个数，
指向它因此不会腐烂，而写死任何总数在加端点那天都会静默变假（规矩 20 的「文档与代码同步」）。
2026-12-14 步 Z 清掉的射程是**九处**：五处全库总数句（`docs/api.md` 错误码表前言与门禁第 4 条、
`tests/test_api_docs.py` 的夹具注释、`README.md` 的「当前状态」段与「测试与门禁」段），
加四处更隐蔽的同族——数**产码端点子集**的（「其余各行由另外五个端点产出」，那句在步 Q/W 之后
就已经变假）、数**带路径参数的枚数**并自带「第 N 轮起」锚点的、夹具注释里「对另外六个端点一个
字节都不变」这种「别的那批有几枚」的（改成点名一族，族名不随加端点变），
以及用例 docstring 里「本轮六个端点全是 200」——最后这条除枚数外
还有一处坏法：**「本轮」这个锚点会随轮次推移改指称**，所以它属于 `.claude/skills/kb-round-closure`
第 4 节那条「不要写没有轮次锚点的本轮」的同族。逐处的原文与改后措辞在
`docs/progress/p6-round5.md` 步 Z 那一节，这里只留族别。

**三类在场命中不算漏改，要留在原地**：

1. **台账里的历史叙述**（`docs/progress.md`、`docs/progress/*.md`、`CLAUDE.md` 现状段的
   「第十枚端点落地」一类）——它说的是「当时第几枚」，是时间锚点，去掉反而抹掉可追溯性。
   这类句子只许写当时为真的序数，不许写成对当下的断言。
2. **数固定一族而不是全库总数**（「`api/acl.py` 的三枚端点」「三枚端点把 `acl_grant` 接到 HTTP 面」）
   ——那一族的枚数由它所属的 route 文件钉住，加别的端点不会让它变假。新写一族时同一判据适用，
   但**新加一枚进那一族，这句话同样会静默变假**——它比全库总数窄，只在改那一族时要顺手核。
3. **数响应字段的句子**（如「九个键里没有 `last_error`」）——它数的是某个端点的契约字段，
   那个字段集有 `test_api_docs.py` 的键集对拍钉着，改了代码会红，不属这条口径射程。

复扫处方（**两条都要跑**，缺一条就有一个族躲过去）：

```bash
grep -rn "[一二三四五六七八九十][个枚]端点" docs README.md tests src .claude CLAUDE.md
grep -rn "端点.\{0,4\}[一二三四五六七八九十][个枚]" docs README.md tests src .claude CLAUDE.md
```

第一条只覆盖「数词在前」的连写，**词序反过来就躲**：2026-12-14 步 Z 实测，`README.md` 那句
「业务端点**十枚**」两条旧处方（`九[个枚]端点\|十[个枚]端点` 与不带前缀的同族）都抓不到，
是第二条补上的。两条的净命中集合相加才是全集，任何一条单独跑出来的「零命中」都不构成结论。

第二条带进两类噪声，逐条人判：`docs/archive/` 下的冻结快照（整目录排除，它按定义不再改）；
以及把「一个」当**量词**用的句子——「少写一个端点都会红」「门禁比的是缺一个端点的集合」
「本端点只吃一个文档」「加一枚端点的连带必改」——它们断的不是枚数，改成不计数反而把句子改坏。
