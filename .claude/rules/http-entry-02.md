---
paths:
  - "src/kb/api/whoami.py"
  - "src/kb/api/health.py"
  - "src/kb/core/db_sync.py"
  - "src/kb/api/identity.py"
  - "src/kb/processes/worker.py"
  - "src/kb/services/parsing/docx.py"
  - "src/kb/services/ingest/intake.py"
  - "src/kb/services/documents/reads.py"
  - "src/kb/services/documents/removal.py"
---
# http-entry · 第 02 片（自动分片，内容逐字搬自 `http-entry.md`）

> 母文件 `http-entry.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **两类判据不能互相顶替**。路由 / 依赖 / 响应字段取**运行时对象**（`app.routes` 递归叶子、
  `route.dependant` 依赖树、真打一发请求读回的键集）；错误码反过来**必须走 AST** 扫 `src/kb`。
  反过来做就查不出东西：2026-12-13 在同一份门禁文件上量到两个答案——AST 侧 **37** 个码，只跑
  `test_api_docs.py` 时 `AppError.__subclasses__()` 可见 **29** 个（盲区 8 个，`chunk_*` 四条 /
  `tool_*` 两条 / `vector_write_state` / `generation_unavailable`），带上 `walk_packages` 全量导入的
  `test_core_error_permanence.py` 再跑就是 **37** 个、盲区 0。同一个门禁、两个答案，
  集合大小**随本轮选了哪些测试文件变化**——用运行时枚举写「覆盖全部错误码」是一条恒绿的断言。
  - 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/http-entry.md`「AST 侧与运行时侧各自落在哪几枚码上的两步读数（步 I / 步 H）」一节（2026-12-20 外迁）。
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
