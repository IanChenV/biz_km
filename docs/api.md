# API 文档

本文是对外 HTTP 接口的唯一契约来源。已交付 **P6 第一轮（进程入口与 REST 地基）**、
**P6 第二轮的第一步（导入链路的受理端点）**、**P6 第三轮的三件事（检索端点 + 问答流式端点 +
授权写端）**、**P6 第四轮的那一枚读端点（作业进度）** 与
**P6 第五轮已落的三枚（文档详情、文档列表、文档软删）**：三个只读探针 + 写端点
`POST /v1/documents` + 业务读端点 `POST /v1/search`
+ SSE 端点 `POST /v1/chat/stream`（它同时是 `qa_message` 的第一个写者）+ 三枚授权端点
`GET|POST /v1/documents/{document_id}/acl` 与 `DELETE /v1/documents/{document_id}/acl/{grant_id}`
（它们是 `acl_grant` 的第一个读者与第一个写者）+ 读端点 `GET /v1/jobs/{job_id}`
（它是 `ingest_job` 的第一个 HTTP 读者，也是回执坐标 `data.job_id` 的第一个去处）
+ 文档读端两枚 `GET /v1/documents/{document_id}`（回执坐标 `data.document_id` 的第一个读者，
十四键平铺）与 `GET /v1/documents`（全仓第一枚带查询参数的端点，也是第一个带 `meta` 的成功体）
+ 写端点 `DELETE /v1/documents/{document_id}`（`document.deleted_at` 那个软删列在全仓的**第一个写者**——
此前它只有读者）+ **P7 第二轮步 B' 的自建登录两枚** `POST /v1/auth/login` 与
`POST /v1/auth/logout`（迁移 `0007_auth_session` 后 `user_session` 的第一个写者，也是
`IDENTITY_SOURCE` 第三个取值 `session` 的唯一凭据来源）+ **P7 第二轮步 C' 的自建名册七枚**
`GET|POST /v1/departments`、`GET|POST /v1/users`、`PUT /v1/users/{user_id}`
与 `GET|PUT /v1/users/{user_id}/departments`——它们是 `department` / `department_closure` /
`department_membership` 三张**此前零写者**的表的第一批生产者，也是 `user` 行与 `user.password_hash`
的第一个写者（第三张表的写语句走 Core 侧 `insert()`，按 ORM 构造点扫不到，口径在 `rules/acl.md`）
+ **P8 第一轮步 A 的知识库读写四枚** `POST|GET /v1/knowledge-bases` 与
`GET|PUT /v1/knowledge-bases/{kb_id}`——它们是 `knowledge_base` 表的**第一个生产写者**
（判据 `git grep -n "KnowledgeBase(" HEAD -- src/kb` 在交付前只命中 `content.py` 的类声明一处），
也是 `KnowledgeBaseStatus.ARCHIVED` 的第一个写者，于是「上传时知识库已归档 ⇒ 409
`state_conflict`」那一支从 HTTP 面不可达变成可达（口径见下面 `### PUT /v1/knowledge-bases/{kb_id}`）
+ **2026-12-18 的历史读端两枚** `GET /v1/qa-sessions` 与
`GET /v1/qa-sessions/{session_id}/messages`——它们是 `qa_session` / `qa_message` 两表的**第一批读者**
（写者是步 P 的 `POST /v1/chat/stream`；那张表从落形到 2026-12-18 之前只有写没有读，
所以界面里的历史会话只能做成刷新即失忆）。第二枚交出的元素键集与流式 `done` 帧**逐字同集**，
于是「从帧里看到的」与「从库里读回的」是同一份契约而不是两份
+ **2026-12-20 P8 第二轮格 5 的审计读端两枚** `GET /v1/audit` 与
`GET /v1/audit/requests/{request_id}`——它们是 `audit_log` 那张表在全仓 HTTP 面的**第一枚读端**。
此前两族写者（2026-12-16 步 B' 的登录/登出、2026-12-19 P8 第一轮格 3 的 agent 工具轨迹）都在往那张表
写行而没有任何一条读回来的路，所以路线图阶段 2 那句「今天写了没人看得见」到这天才有落点。
此前的只读端点里只有 `GET /v1/documents/{document_id}/acl` 一枚设角色闸（它回的是**裁决结果**），
其余一律只到租户边界（问答历史那一族还再收窄到本人）；本组是第二枚，且**第一次不为管理面**——
要 `auditor` 或 `super_admin`，而放行集与另外五枚角色闸共用的 `_ADMIN_ROLES` **互不包含**。口径与理由在
下面 `### GET /v1/audit` 那一节与「错误码」表 `permission_denied` 行
+ **2026-12-20 P8 第二轮格 8 的运维快照一枚** `GET /v1/ops/metrics`——它把 `ingest_job` /
`knowledge_base` / `document` / `document_version` / `chunk` / `qa_message` / `audit_log` /
`user_session` 八张表的账聚成一次五区只读快照，是那些表在全仓 HTTP 面的**第一批聚合读者**
（此前 `src/` 里一条把它们 group by 的语句都没有，判据 `grep -rn "group_by" src/kb --include="*.py"`
交付前现量 0）。零迁移、零新依赖、零新配置、**零新提交点**、**零新错误码**（五枚可达码全部复用）。
它同时是第七枚角色闸与第二枚不为管理面的闸，口径在 `### GET /v1/ops/metrics` 那一节
+ **2026-12-22 P8 第三轮格 22 的 D 格：MCP 管理端两枚** `GET /v1/mcp/servers` 与
`POST /v1/mcp/servers/{server}/probe`——它们是 `AGENT_MCP_SERVERS` / `AGENT_MCP_ALLOWED_TOOLS`
两行配置在全仓 HTTP 面的**第一批读者**（此前只有装配点解析一次、问答那一跳消费一次，所以「配了而
没生效」这件事在对外面压根读不出来）。第二枚是 MCP 这一族**唯一有副作用的对外端点**（起子进程、
握手、`tools/list`）。第八枚角色闸，放行集只有 `super_admin`，且**成员与「设定角色」那枚今天相同
而常量独立**（`_MCP_ADMIN_ROLES` 与 `_SUPER_ONLY_ROLES`）；把它开给值班 SRE 就等于把「设定别人的
角色」开给同一批人，理由在 `services/acl/guards.py:_MCP_ADMIN_ROLES`。零迁移、零新依赖、
零新配置、零新提交点、**零新错误码**。口径在 `### GET /v1/mcp/servers` 与
`### POST /v1/mcp/servers/{server}/probe` 两节
+ **2026-12-23 P8 第三轮任务 3 的在线归因一枚** `GET /v1/qa/messages/{message_id}/trace`——它是
`qa_retrieval_trace`（迁移 0008）与 `qa_message.request_id`（迁移 0009）两格的**对外读端**。
此前四档名次（dense / sparse / fused / reranked）只在离线消融里存在，也就是「要重跑才知道」；
这一枚端点让它变成「看一眼就知道」，而它的第一格用途是把两种长得一样的失败分开：
「文档没被召回」与「文档召回了而没进上下文」。**只交 id 与名次，不交正文**（本表没有 ACL 谓词），
归属粒度从会话收窄到**单条消息**并第一次带上 owner 级谓词的 by-id 版本。
零新提交点（榜挂在答案落库那次既有 flush 上）、**零新错误码**（六枚可达码全部复用）、零新依赖、
零新配置；`x-request-id` 那一族从此在 `qa_message` 侧也有列可 JOIN（见「关联 id」一节）。
口径在 `### GET /v1/qa/messages/{message_id}/trace` 一节。

重解析（以及物理删除、回收站、知识库软删）仍未挂上，见文末「本轮未交付」。

**写端点交付的是「受理」，不是「导入完成」**：`POST /v1/documents` 返回 200 时，文件已落对象存储，
`document` + `document_version` + **两条** `ingest_job`（PARSE 与首版主体集的 ACL_RECOMPUTE）
共四行已提交，但解析与索引还没开始——那由 worker 领走。2026-12-13 起导入链的五个 kind
**全部注册进了** `processes/worker.py:build_handlers`，启动块只点名 `REINDEX_ALL` 一员，
所以「上传完就没人管」这件事已经不再是端点的已知行为。
但**「已注册」不等于「已可检索」**：受理只保证作业进了队列，走完链路的时长取决于有没有 worker 在跑；
拿 200 就以为「文档可被检索到」的调用方仍会等一个不确定的时刻。那个时刻**怎么读**从 2026-12-14 起
有了答案（`GET /v1/jobs/{job_id}`），但**「为什么失败」不在那份答案里**——那一格是范围不是遗漏，
判据写在端点小节的五条口径第一条（第五条说的是 0010 起「关联」那一格外发什么，与「失败原因」不冲突）。

每个端点一节，标题的字面格式是门禁的解析锚点（`### 方法 路径`），改格式会让
`tests/test_api_docs.py` 直接红而不是静默放过。

**示例里的 `localhost:8000` 与 `make run` 绑的那个端口一致，但没有任何门禁比对它**
（2026-12-17 步 F' 裁：这条债**继续挂账**，既不补闸也不当作已缓解）。两条判据：
`grep -c curl tests/test_api_docs.py` → **0**（那道闸比的是运行时路由树、依赖树、真响应键集、
状态码与 AST 错误码，它不解析代码块里的 URL）；
`grep -o 'localhost:[0-9]\{4\}' docs/api.md | sort -u` → **只有 8000 那一枚**。
**数端口的判据刻意用字符类而不是字面量**，因为它写进本文之后自己不该被抓到——
这是 `CLAUDE.md` 规矩 25 那条「散文不许复举被排除的形状」的正面对照：本步第一版复举了那个
旧错号，当场把「现量 0」变成「现量 1」，而那份文档讲的是同一个文件。
**「换掉假端口」与「钉住端口」是两件事**：本文原先通篇写着的那个旧错号（`make run` 从不绑它）
已在 2026-12-16 步 C' 换干净；把栈起在别的端口的人（`make up-local-stack` 那一族一次性隔离栈）
照抄本文仍不会有任何东西提醒他。补闸的形状属 P8 那一格——它自己要拿一个 base_url 发请求，
届时端口是测试的输入而不是散文里的字面量；在册项写在 `docs/progress/p8-round1.md`。

## 统一响应信封

所有端点（含错误）都是 JSON 对象，且只有三种已交付形状：

```json
{"success": true, "data": {"status": "ok", "env": "local"}}
```

```json
{"success": false, "data": null, "error": {"code": "unauthorized", "message": "……"}}
```

```json
{"success": false, "data": null, "error": {"code": "validation_failed", "message": "……"}, "meta": {"problems": [{"field": "query.limit", "reason": "..."}]}}
```

| 字段 | 类型 | 必需 | 说明 |
| --- | --- | --- | --- |
| `success` | bool | 是 | 与 HTTP 状态码同向：`false` 不会是 200 |
| `data` | object \| null | 是 | 成功载荷；失败时恒为 `null`，**不是**省略该键 |
| `error` | object | 失败时必需 | 成功响应里没有这个键 |
| `error.code` | string | 是 | 机器可读，调用方按它分支，见下表 |
| `error.message` | string | 是 | 面向人。会原样出到客户端，因此**不含**内部结构与提交值 |
| `meta` | object | 可选 | 只在有附加信息时出现（今天是参数校验的 `problems`） |

失败信封由 `src/kb/core/errors.py:error_envelope()` 唯一构造；全仓只允许那一处
`JSONResponse(...)`（按 AST 数，`tests/test_app.py`）。成功信封目前由各端点自己返回 dict——
这是已知状态，不是遗漏：把它收敛成同一个构造点是 OpenAPI 收敛那一轮一起做（见文末）。

`detail`（`AppError(detail=...)`）**只进日志，不进响应**。这条区别是「403 文案不可枚举」
能成立的前提。

## 错误码

**下面各端点能产出的** `error.code`（端点清单是本文的「## 端点」那一节，那边由门禁按运行时路由树
双向对拍，是真列表而不是计数）。调用方可以按这张表分支——表以外的码今天不会
出现在响应里（但见下一节：那些类已经存在，服务层抛出去时 `register_error_handlers` 会原样翻译，
所以「按未知错误处理」的兜底分支仍然必须留着）。

下面 `retrieval_unavailable` / `index_shape_error` / `retrieval_config_error` 三行由检索一跳产出
（2026-12-13 步 O 从下一节搬上来），其余各行的**产点逐行写在「触发条件」那一列里**（三个只读探针、
`POST /v1/documents`、`POST /v1/chat/stream` 之外，授权写端那一族与作业进度读端各自也贡献了行）。
**2026-12-16 步 B' 补进四行 401**（`invalid_credentials` / `account_stopped` /
`session_expired` / `csrf_check_failed`）——那四枚是**本轮新建的类**，此前从未在下一节出现过，
所以这里是**只补不删**，不是搬行。搬行的口径（删一行 + 补一行）仍适用于「码早就声明过、
这轮才有端点走到它」那种情形（`conflict`、`retrieval_unavailable` 一族），两种情形别混读。
`unauthorized` 那一行同时被**按档位收窄**：`session` 档不产它，那一档的 401 换成了
`session_expired`——不收窄的话这一行就成了「今天仍然唯一的那枚 401」的假话。
**三行是例外，各自要说一句**：
`embedding_response_invalid` 也在 步 O 就该搬（检索一跳刻意不降级形状错的 embedding 响应，
2026-12-13 步 P 补上这一步的漏）；`model_call_failed` 与 `generation_unavailable` 今天不在信封里，
只在 `POST /v1/chat/stream` 的 `error` **帧**中。搬的理由不是「多了一个可达端点」那么轻——
第二张表唯一在提供的事实是「调用方今天不必为它写分支」，而问答一旦上流，
「上游彻底失败」就成了每个接入方必须分得出「答案被降级 / 答案没跑成」的那一格。
分界判据（两行落住没有）写在 `### POST /v1/chat/stream` 的「失败分界」里。

`conflict` 一行由授权写端那一族产出（2026-12-13 步 Q 从下一节搬上来）：`GET /v1/documents/{document_id}/acl`
读到一行 `principal_type` 落在枚举成员外时抛它。**2026-12-14 步 W 起又多一处**：
`GET /v1/jobs/{job_id}` 读到 `ingest_job.kind` 或 `status` 落在成员外时抛同一个码。搬的理由与
`state_conflict` 那行**逐字同一族**——「库里某列落在枚举成员外」是一件事的多个列，处置都是修数据
（规矩 10：不合并计数，但同因同码）；而它此前躺在第二张表里，那句「今天没有可达路径」
在步 Q 起就是假话。两处的 `message` 都**点名是哪一列**（`principal_type` / `kind` / `status`）——
同码而读者不同（一个是管理员修账面，一个是运维修作业），不写列名就让人从两列里猜。它**不带**
`is_permanent`（`core/errors.py` 的反向哨兵钉着），所以 worker 侧
撞到它仍是退避重跑而不是判死——这一族 409 的处置是「等下一轮 materialize 修数据」，见
`.claude/rules/workers.md` 的「结算有四条通道」。

**2026-12-16 步 C' 起 `conflict` 有了第二族，且它不是「枚举脏值」的延伸**：名册写端抛的四枚
`reason`（`closure_self_row_missing` / `username_reserved_by_deleted_user` / `self_change_refused` /
`membership_edges_not_applied`；判据 `grep -rn '"reason": "' src/kb/services/roster/*.py`
步 C' 交付态现量四行）
里没有一个与枚举列有关，它们说的是**库里现在躺着一个什么形状**：部门行缺闭包自反行、
用户名被一个墓碑占着、这一发会让唯一的 super_admin 把自己锁死、或那批归属边里有条没落库。
（**第四枚是同日交付前复核补的，原句写的是三枚**——它不在初版设计里，因为初版让「回读到边没了」
只记 warning 然后回 200。）
**2026-12-17 步 D' 添第五枚 `last_super_admin_refused`（同一发 `PUT /v1/users/{user_id}` 的 409）**，
它与 `self_change_refused` **必须分码**：一个是「你不能动自己」，一个是「动了就没人能动别人」，
界面按 reason 分别显示（规矩 10）。同一条判据现在量到 **7 行而对外只有 5 枚**——差额是
`services/roster/seed.py` 那两枚（`tenant_not_active` / `username_holds_another_role`），
它们只活在那一次性 CLI 的 stderr 里、**从不进信封**（`docs/api.md` 因此不为它们开字段表；
判据 `grep -rn "error_envelope" src/kb/processes/bootstrap.py` 现量 0）。
于是这条 grep 从 D' 起**不再等价于「对外 reason 清单」**，按它数对外枚数会多数两枚。分界仍是 `grants.py` 那句
「409 留给库里现在是什么，422 留给这次填错了」——同一个 `primary_dept_id` 格子，
指向不存在的部门是 **422**（客户端改一个 id 就能过），指向一个缺自反行的部门是 **409**
（改 id 治不了，得有人补数据）。对外那五枚的 `reason` 各归各的，不合并计数（规矩 10），
`detail` 只进日志。**「三枚」是步 C' 交付态的读数**——第四枚是同日的交付前复核、第五枚是步 D'，
本句在 D' 那一批改口时漏了这半句，2026-12-17 步 F' 补上。**对外枚数的判据因此是上一条那条 grep
加一枚 `--exclude=seed.py`**：`grep -rn '"reason": "' src/kb/services/roster/*.py --exclude=seed.py`
现量 **5**，与上面点名的五枚同集——它只读 `src/`，所以写在本文里也不会把自己数进去（上面那条量到 7
的判据不排除 seed，两枚 CLI 专用因此进账；两条是同一把尺子的两个射程，不是两个结论）。
**这份名单没有闸**：`tests/test_api_docs.py` 按错误码与响应字段 keyed，`reason` 字面量一枚都不比对
（判据 `grep -c reason tests/test_api_docs.py` 现量 1，且那一处是 `_CALLS` 的请求体）。
裁决是**不在本轮补**而不是漏了——补一道按 `"reason": "` 对拍的闸会把上面刚被否证的那个等价关系
（「源码里的 reason 字面量 == 对外清单」）重新钉回机器里，而绕过它需要一份「CLI 专用」白名单，
那份白名单今天只有 stderr 一个消费者。等 P8 界面那格（它才是「按 reason 分别显示」的真实消费者）
再判闸的形状，在册项写在 `docs/progress/p8-round1.md`。这一族的另一处形状是**它同时给成功也发 409 的对立面**：
同父同名、同名重建都不报错而回 200 + `already`，因为那是幂等而不是冲突——
判据与两条理由写在 `### POST /v1/departments` 与 `### POST /v1/users`。

**2026-12-17 P8 第一轮步 A 起 `conflict` 有第三族，来源仍不是枚举脏值**：知识库写端的两枚
`reason`（`slug_taken` / `kb_write_not_applied`；判据
`grep -rn '"reason": "' src/kb/services/knowledge_bases/*.py` 现量 **2**，两枚都在 `writes.py`）。
第一枚说的是「`(tenant_id, slug)` 这条唯一键被一个**异名**的库占着」——同名那一发不报错而回
200 + `already`，所以它是上面那句「给成功也发 409 的对立面」的第三个例子，且它与前两族都不同：
那一键**不看 `deleted_at`**，所以墓碑也占着键（`### POST /v1/knowledge-bases` 的失败表）。
第二枚是规矩 12 的形状（写入后回读为空 ⇒ 不让端点回 200 说「已建好」）：**真数据仍走不到，
而形状从 HTTP 面走得到**——2026-12-18 起由
`tests/test_api_knowledge_bases.py::test_a_vanished_create_is_reported_not_applied` 把
`writes.read_kb_row` 替身成永空、再发一发 `POST /v1/knowledge-bases` 兑现出 409，
所以本族不再是「只有源码能看见的分支」。先例是步 AC 在
`### DELETE /v1/documents/{document_id}` 失败表里给「落墓碑后回读不到值」那一支的写法
（收录一个今天走不到的分支，为的是「到场即数据坏」那条判据），
而不是步 C' 的 `membership_edges_not_applied`（那一支本来就可达）。
两枚不合并（规矩 10），逐条见 `### POST /v1/knowledge-bases` 与
`### PUT /v1/knowledge-bases/{kb_id}` 的失败表。上面那句「这份名单没有闸」对本族同样成立。

| code | HTTP | 抛出方 | 触发条件 |
| --- | --- | --- | --- |
| `unauthorized` | 401 | `UnauthorizedError` | 按 `IDENTITY_SOURCE` 的档位分：**`disabled`（默认）一律它**，不看头也不看 cookie；**`trusted_headers`** 时缺 `x-tenant-id` / `x-user-id` 之一。`session` 档**不产它**（那一档的 401 是 `session_expired`）。与 `permission_denied` 的分工仍是 P6 第一轮定案：401 说「去取身份」，403 说「身份清楚了但无权」 |
| `invalid_credentials` | 401 | `InvalidCredentialsError` | 仅 `POST /v1/auth/login`。**六支逐字同句**：租户查无 / 租户状态认不出 / 租户停用 / 用户查无 / 无凭据（`password_hash` 为空）/ 口令不对。分开报就成了一台「哪些账号存在」的探针，所以 `message` 恒为「用户名或口令不正确」（不指认哪一半不对，也不含租户字样），六种 `reason` 只进日志。**每一支都恰好跑一次 scrypt**（含「用户查无」那支，拿 `DUMMY_PASSWORD_HASH` 兜），否则响应时间本身把「有没有这个人」回给了客户端 |
| `account_stopped` | 401 | `AccountStoppedError` | 仅 `POST /v1/auth/login`，且**排在口令校验之后**。全仓唯一一支**故意不同句**的 401：它说的是「你有账号但被停了」，而这句话在口令过之后才允许说。四档 `deleted_at` / `left_at` / `status=left` / `status=disabled` 加一档「`status` 的值不认识」（真 MySQL 上脏值被 `mysql.ENUM` 折成空串，正落这一支）逐字同句 |
| `session_expired` | 401 | `SessionExpiredError` | 仅 `IDENTITY_SOURCE=session`。**没带 `kb_session` cookie、票已过期、票已撤销三者逐字同句**——分开报等于交付一台「哪些会话曾经存在」的探针。`POST /v1/auth/logout` **不产它**（没有票在那里是幂等成功，不是错误） |
| `csrf_check_failed` | 401 | `CsrfCheckFailedError` | 仅 `POST /v1/auth/logout`，且只在**现役票**那一档：缺 `x-csrf-token` 与令牌不符**同句**，不回显拿到的值。与 `session_expired` 分开是刻意的——前者说「没有凭据」，这一枚说「凭据的一半不对」（401/403 不合并那条口径的同族） |
| `permission_denied` | 403 | `PermissionDeniedError` | **两句身份层 + 八句角色层，各族内部逐字同句**：`principals_for_user` 挡人有五档、话术两句——「查无此人 / 跨租户 / 已软删」恒为「用户不存在或不属于当前租户」（`_unknown_user`），「停权（`left_at` 非空、`status` 落在 `left` / `disabled`）/ 库里 `status` 的值读不懂」恒为「该用户已离职或停用，主体集合为空」（`_STOP_GRANTING_MESSAGE`）。**两句而不是三句**是刻意的：脏 `status` 与离职若各给一句，调用方就能用一次请求探测「这行的枚举值坏没坏」，那是把内部数据状态泄漏成差分响应；五档的区分只进 log-only 的 `detail`（`unrecognized_status` / `departed`）。（**2026-12-16 交付前复核改口**：本行与下面各端点的 403 行原先通篇写「四种下场逐字同句」，把停权那一档并进了「不存在」那句——`principals.py` 从一开始就是两句，而本文件没有任何对拍钉这件事。）角色闸住在 `services/acl/guards.py`，**现量八枚**（判据：`grep -c '^_NOT_.*_MESSAGE = ' src/kb/services/acl/guards.py`；四枚是 2026-12-17 步 A 之前的读数、五枚是 2026-12-20 之前的读数、六枚是同日线上的格 5 到格 8 之间。**本行开头那句原先写「四句角色层」，与同一行里已经写着的「现量五枚」自相矛盾**——是步 A 加「修改知识库」时只 bump 了括号里那个数、没 bump 开头那句，第六枚落地时才连同开头那句一起改口；第七枚于同日格 8 落地，本行随即再 bump 一次；第八枚于 2026-12-22 格 22 的 D 格落地，本行开头那句同批改口——**那一处偏离是这一族唯一有先例的坏法，所以每次 bump 都要同时读开头那句**），各带自己的话术——「该用户无权修改文档授权」（三枚授权端点）、「该用户无权删除文档」、「该用户无权修改名册」（名册七枚里的写端）、「该用户无权设定角色」（**放行集只有 `super_admin`**，且建号 / 改名册时只有 `role` 真的变了才走它）、「该用户无权修改知识库」（`POST /v1/knowledge-bases` 与 `PUT /v1/knowledge-bases/{kb_id}`，2026-12-17 步 A；放行集与「修改名册」同为 `kb_admin` / `super_admin`，而 `gate` 串是 `knowledge_base_admin`——**不是 `kb_admin`**，那是 `UserRole` 的取值，撞名会让日志里「谁拒的」与「他是什么」读成一件事）、**「该用户无权查看审计记录」**（审计读端两枚，2026-12-20 P8 第二轮格 5；放行集是 `auditor` / `super_admin`——这是全仓**第一枚不放行 `kb_admin`** 的角色闸，它与前五枚共用的 `_ADMIN_ROLES` **互不包含**，所以 `grep` 放行集常量会看到那一族闸分成两族（2026-12-22 起又有两枚独立常量落成，
`_OPS_READER_ROLES` 与 `_MCP_ADMIN_ROLES`，枚数一律按上面那条判据现量而不是抄这里的数）。这不是漏接而是裁定：「能改东西」与「能看每个人什么时候做过什么」是两件事，合并就等于让被审计的人掌握自己的审计清单。`auditor` 这一档自 `UserRole` 落形起在**判定**上从未被用过（现量：`grep -rn AUDITOR src/kb/` 交付前只命中 `enums.py` 一行声明），本枚是第一次）、**「该用户无权查看运维指标」**（运维快照读端一枚，同日 P8 第二轮格 8；放行集是 `auditor` / `super_admin`——与审计那一枚**成员相同而常量独立**（`_OPS_READER_ROLES` 与 `_AUDIT_READER_ROLES` 是两个 frozenset，共享的是判定 `_require_role` 而不是裁决本身）。这是**只读那一族第一次有两枚闸**，也因此第一次出现「两枚闸放行集恰好相等」：合并成一枚常量今天的读数一样，而「审计读者自动也是运维读者」这件事就再没人判过一次，日后分叉（给外部审计师开运维账与给他看内部工具参数是两件事）也没有闸会提醒。话术仍各写一句而不是共用「该用户无权查看」——把审计那句回给一个想刷运维页面的人，运维就去翻 `audit_log` 的授权而那里根本没错）、**「该用户无权管理 MCP 服务」**（MCP 管理端两枚，2026-12-22 P8 第三轮格 22 的 D 格；放行集**只有 `super_admin`**——它与「设定角色」那一枚**成员今天逐字相同而常量独立**（`_MCP_ADMIN_ROLES` 与 `_SUPER_ONLY_ROLES` 是两个 frozenset，共享的仍是判定 `_require_role`）。这是本族第一次给**带副作用的只读面**设闸：第二枚端点会按配置里的 `command` 起一条子进程，所以「能看 MCP 配置」与「能让这台机器起进程」必须是同一个人；而把 MCP 管理开放给值班 SRE 会连带把「设定别人的角色」开给同一批人——那是两件事，并成一枚常量时分叉不会有任何闸提醒）。分成八句而不是合并成一句「无权操作」是规矩 10：把「无权修改文档授权」回给一个想建部门的人，运维会去翻 `acl_grant` 并在那里找不到原因。身份层与角色层分开也是刻意的——角色闸只在身份层已放行**之后**才跑，拿到那句的人已经是本租户成员；各枚闸内部三种下场（查无此人 / 角色不够 / 库里 `role` 的值不认识）同句，`reason` 的区分只进 `detail` |
| `not_found` | 404 | `NotFoundError` | `POST /v1/documents` 的 `kb_id` 查无此库；`POST /v1/chat/stream` 传入的 `session_id` 不存在；三枚授权端点的 `document_id` 不存在 / 跨租户 / 已软删；`GET /v1/jobs/{job_id}` 的作业读不到；**名册吃 `user_id` 的三枚**（`PUT /v1/users/{user_id}` 与`GET|PUT /v1/users/{user_id}/departments`）读不到人 / 跨租户 / 已软删；**知识库吃 `kb_id` 的两枚**（`GET|PUT /v1/knowledge-bases/{kb_id}`，2026-12-17 步 A）读不到库 / 跨租户 / 已软删，恒为「知识库不存在」；**历史消息读端**（`GET /v1/qa-sessions/{session_id}/messages`，2026-12-18）服务层四种事实同句「会话不存在」；**在线归因读端**（`GET /v1/qa/messages/{message_id}/trace`，2026-12-23）四种事实同句「消息不存在」，且**跨租户那一支从本端点真打得到**（别租户自己的合法主体拿本租户的消息坐标 → 404，不是 403，判据见该节）——它否证的是本行下面那句「跨租户经 HTTP 不可达」的射程。**各自几种下场逐字同句**（会话那一格**枚数是四，成员不是原来写的那四个**——本行原先写「跨租户 / 别人的 / 已关闭 / 不存在」，其中一格被现量否证：读端**不筛** `is_closed`（`services/qanswer/reads.py` 口径二），已关闭的会话照样读得回，它不在 404 族，真正的第四种是「`owner_id` 已被级联抹平」。另一处要限定射程（**2026-12-23 收窄**：本行原先写作「跨租户那一支经 HTTP 不可达，从端点打得到的是三种」，那句把一支说成了整支）：「跨租户」只在**改头**那个形状上被身份接缝先挡成 403（头里的 `x-user-id` 不属于头里的 `x-tenant-id`）；而**另一租户自己的合法主体**自洽地进来时接缝放行——它判的只是头里那一对，与路径坐标无关——于是走到归属谓词回 404。这一支在归因读端上有现量读数（见该节），历史消息读端未复跑，只有机制。文档那一格是三种，作业那一格再加「所属文档已软删」与「坐标越界或非整数」共四种，名册那一格是三种且由同一个 `resolve_user` 产出，归因那一格是四种），否则 kb id、会话 id、文档 id、作业 id、user id 与 message id 都可枚举。名册那三枚**不给部门级 404**：不存在的 `department_id` 回的是 422 而不是 404（引用不可用属入参形状，不是路径坐标读不到），两族分界写在 `### POST /v1/departments`。**MCP 探针那一枚是本族唯一「只有一种成因」的 404**（2026-12-22 P8 第三轮格 22 的 D 格）：配置里没有那台，恒为「配置里没有这台 MCP 服务」而**不回显那串**——它与「服务名是否存在」是同一件事的两半，回显就等于把查存本身变成一台枚举器，而那正是这一族把角色闸排在查存之前的唯一理由 |
| `state_conflict` | 409 | `StateConflictError` | 知识库已归档；或库里 `status` 落在枚举成员外（后者把那个值写进 message）。**「知识库已归档」那一支自 2026-12-17 P8 步 A 起从 HTTP 面可达**——`PUT /v1/knowledge-bases/{kb_id}` 是 `KnowledgeBaseStatus.ARCHIVED` 的全仓第一个写者，此前那一档只有手工写库才造得出。**归档只挡新上传，不收回已入库文档的可见性** |
| `conflict` | 409 | `ConflictError` | 库里枚举列落在成员外，三处：`GET /v1/documents/{document_id}/acl` 的 `acl_grant.principal_type`、`GET /v1/jobs/{job_id}` 的 `ingest_job.kind` / `status`、`POST /v1/chat/stream` 的 `qa_message.role`（2026-12-18 会话历史回灌那一读）。第三处有两个别处没有的形状：它是**全仓第一个只能落进 `error` 帧的 409**（历史读刻意排在首帧之后，见下一节「失败分界」），以及它的 `message` 带的是那一行的 `ordinal` 而非 id——`qa_message` 在会话内的稳定坐标就是序号。**整列 409 而不是跳过那一条**：跳过会给管理员一份看起来完整的账面（作业那一格对应的是「回 200 却给一个没约定过的状态值」）。授权写侧方向刻意相反（`POST` / `DELETE` 不读那一列，脏行也撤得掉）。`message` 里带那行的 `grant_id` / `job_id` 与**列名**而**不带脏值**——与「坐标只进 `detail`」那条口径相反，是刻意的：管理员要靠这个 id 调 `DELETE` 才撤得掉脏行，而 GET 恰好是他唯一能拿到 id 的地方。**本行只写枚举那一族**：同一枚 `conflict` 另有两族与枚举无关的来源——名册写端（对外五枚 `reason`）与知识库写端（两枚 `reason`，2026-12-17 步 A 起），逐条见上面那段前言与各自小节的失败表 |
| `payload_too_large` | 413 | `ParseTooLargeError` | 上传过界。**两道闸同一个码、两种文案**，见下 |
| `unsupported_format` | 415 | `UnsupportedFormatError` | 扩展名 / magic / 声明的 mime 三条证据都给不出格式；或声明与内容打架 |
| `validation_failed` | 422 | `ValidationError` | 身份头形状错或重复出现；**会话 cookie 重复出现同族同码**（`kb_session` 出现两次，走的是 `api/identity.py` 的同一个读法）；pydantic 的 `RequestValidationError`；以及服务层自拼的那批形状闸（名册的登录名字符集、口令下界、引用坐标不可用…）。**同一枚 422 有两种形状，且这是判定不是疏漏**：pydantic 侧出 `message`=「请求参数校验失败」+ `meta.problems`（给字段路径与 `reason`，**不回显提交值**）；服务层侧出**具体那一句话**而**不带 `meta`**——`problems` 是 pydantic 的 loc/msg 清单，服务层没有那份结构，硬凑等于把一条策略拆成两处措辞。两侧都**绝不回显口令**；引用类坐标（部门 id / 用户 id）会出现在句子里，因为那正是调用方要改的东西。逐端点谁走哪一侧写在各自的小节 |
| `empty_parse_result` | 422 | `EmptyParseError` | 零字节文件：没有正文，与「太大」的处置相反，所以不是 413 |
| `rate_limited` | 429 | `RateLimitedError` | 仅 `POST /v1/auth/login`（2026-12-22 P8 第三轮 任务 5）。按 `(租户, 用户名)` 的**进程内滑动窗**：窗内攒满 `LOGIN_RATE_MAX_ATTEMPTS` 笔之后，下一发在任何口令校验之前被拒——**被拦的那一发一次 scrypt 都不跑**（钉的是调用次数而不是状态码，见 `tests/test_api_auth.py`）。`message` 恒为「登录尝试过于频繁，请稍后重试」而**不含秒数**；`data` 恒 `null`，响应头里**没有 `Retry-After`**（加它要动全仓唯一的信封构造点，代价写在 `api/auth.py` 模块头第六条），所以客户端只能按 `docs/api.md` 这里的窗长自己退避。**三条是范围不是遗漏**：额度按**写法**归一（大小写 / 首尾空白 / 重音并成一桶，与库上 `utf8mb4_0900_ai_ci` 对齐）而键仍含租户，所以一发被拦不影响别的租户；形状不对的请求（422）**不扣额度**；窗是**每进程各一份**——多副本就是 n 倍额度、重启清空全部窗，而按用户名轮换的喷洒会撞 `LOGIN_RATE_MAX_PRINCIPALS` 的淘汰（失败开，被挤掉的桶重新拿满）。那一族仍由部署面兜，见「身份来源」一节的部署前提 |
| `upstream_error` | 502 | `UpstreamError` | 对象存储写失败（含桶不存在）。整条请求回滚，三张表零行 |
| `retrieval_unavailable` | 502 | `RetrievalUnavailableError` | 索引侧失败（集合未 load、RPC 超时、服务端拒绝）。**不是「没查到」**：召回为空是 200 加空 `chunks` |
| `embedding_response_invalid` | 502 | `EmbeddingResponseError` | 上游回了**对不上形状**的 embedding 响应。检索一跳刻意不降级它（形状看不懂时降级只会把故障藏得更深，`ask.py` 口径 2），于是它穿过 `/v1/search` 的 200 分支直达信封。同族码在 `POST /v1/chat/stream` 走 `error` 帧 |
| `model_call_failed` | 502 | `ModelCallError` | 上游一跳彻底失败（重试预算走完，或分类判不可重试）。今天只在 `POST /v1/chat/stream` 的 `error` **帧**里出现，信封里没有它 |
| `generation_unavailable` | 502 | `GenerationUnavailableError` | 生成在吐出第一个字之前中断且一个字都没有（有半截正文时是 `stream_aborted` 拒答，不是 502）。同上，只在 `error` 帧 |
| `retrieval_config_error` | 500 | `RetrievalConfigError` | 检索参数互相矛盾（候选宽度窄于最终条数、`ef` 小于 `limit`、`rrf_k` 非正、档位与集合维度对不上等）。`detail` 带冲突双方取值，`message` 不带 |
| `index_shape_error` | 500 | `IndexShapeError` | 索引返回值形状漂移（主键不在顶层、不是「每条查询一组」的嵌套结构、空向量）。**不能靠重试解决**，也不降级 |
| `internal_error` | 500 | `Exception` | 未知异常。**无对应异常类**，`message` 恒为「服务内部错误」，原文只进日志 |
| `http_error` | 随原码 | `StarletteHTTPException` | 未注册路径（404）；multipart 形状超限（400，如两个 `file` 部件）。**无对应异常类**，由兜底分支产出 |

`401` 与 `403` 刻意不合并（P6 第一轮定案）：401 说「去取身份」，403 说「身份清楚了但无权」。
并成一个码，看板上的「网关没转发身份头」与「这人被停权」就并成一个格子，而前者要改部署、
后者要改授权。同理，403 的身份层**把五档压成两句而不是五句**：「不存在 / 跨租户 / 已软删」
共用一句（这三档之间不可分辨，`user_id` 的存在性因此探不出来），「停权 / 脏 `status`」共用另一句
（这两档之间同样不可分辨，但**与前一句分得开**——见上面 `permission_denied` 行）。
所以「靠措辞分辨身份层的每一档」不成立，而「一句身份话术只覆盖三档」也不成立。
404 那一行的同句是同一件事的另一半：
`kb_id` 也不该能被枚举出来。

**413 只有一个码，但有两种 `message`**，因为过界这件事有两个判据（`src/kb/api/deps.py`）：
「请求声明的大小……」来自 `Content-Length` 预检（我方一个字节都没读），「文件超过上传上限……」
来自有界读取（实读字节数）。合并成一句、或让第二道用第一道的措辞，运维就去动错的旋钮——
而客户端能看到的差别只有文案，码相同是刻意的（同一个用户可见条件不该因为「这次带了头」有两种响应体）。

`state_conflict` 说的是「这一档不接受这一步」——上传受理里知识库已归档、或版本行停在
上一跳没走完的档位。它是这一族 409 里**最靠外**的一个（另外几个是 `job_state` /
`chunk_write_state` / `vector_write_state` / 两个 `*_integrity_error`，见下一节），而 409 本身不携带
「该去修谁」的信息，所以只能靠码分开：`job_state` 的处置是等租约过期或重领（不用人碰），
`state_conflict` 的处置是改知识库档位或让管理员重跑那一版（必须人碰）。合成一格，
「卡住的文档」列表里两种处置就会混成一条运维读不出动作的记录——与下面那两个 integrity
码不合并是同一条理由。

## 已定义但尚未对外的错误码

这些 `code` 已经在 `src/kb` 里声明（`AppError` 子类），映射也已在位——只要异常逃出服务层
就会按表里的 HTTP 与 `code` 原样下发。它们今天**没有可达路径**：还没有端点走到会抛它们的那段
代码（问答端点 2026-12-13 步 P 已挂上，授权写端同日步 Q 也挂上并把 `conflict` 搬走了；
2026-12-22 P8 第三轮 任务 5 又搬走一枚 `rate_limited`——它从写下那天起就等的正是那一轮，
见下一张表。于是本表剩下的只有三类：**基类本身**那一枚 `app_error`（子类不够用时才直接抛，
今天没有这样的子类）、Agentic 那一族、以及 worker 侧那一族（2026-12-15 之前这里写的是
「机器人 / Agentic」——机器人入口已随三家 IM 整族作废，而这一族码今天的归属是
`services/agent`，与 IM 无关。原先这句写的是「只有两类」，那是在数**业务族**而把基类那行
当成了附注——它同样是一张表上的一行，读者按类别名找不到它，故此处把它点出来）；
解析 / 分块 / 激活三个 handler 已交付
**且已接进 worker 注册点**，但那是 worker 进程，不产出 HTTP 响应信封——那一族码的下场是
`ingest_job.last_error`）。
列在这里而不是删掉，是为了让「加一个错误类而漏写文档」当场红
（新增类必须补一张表之一，门禁按 AST 枚举全部声明，见文末）。

按模块聚组，`HTTP` 列写的是**生效值**——半数字类不写 `http_status`，值从基类继承
（`ModelCallError` 承 `UpstreamError` 的 502，`LeaseLostError` 承 `JobStateError` 的 409）。

| code | HTTP | 类 | 声明处 |
| --- | --- | --- | --- |
| `app_error` | 400 | `AppError` | `kb.core.errors` —— 基类本身，子类不够用时才直接抛 |
| `rerank_response_invalid` | 502 | `RerankResponseError` | `kb.llm.rerank` |
| `tool_response_invalid` | 502 | `ToolResponseError` | `kb.llm.toolcall` |
| `tool_failed` | 502 | `ToolExecutionError` | `kb.services.agent.tool` |
| `active_version_conflict` | 409 | `ActiveVersionConflictError` | `kb.services.ingest.errors` |
| `chunk_not_indexable` | 409 | `ChunkNotIndexableError` | `kb.services.indexing.errors` |
| `chunk_nothing_to_index` | 422 | `ChunkNothingToIndexError` | `kb.services.indexing.errors` |
| `chunk_unstorable` | 422 | `ChunkUnstorableError` | `kb.services.indexing.errors` |
| `chunk_write_state` | 409 | `ChunkWriteStateError` | `kb.services.indexing.errors` |
| `vector_write_state` | 409 | `VectorWriteStateError` | `kb.services.indexing.errors` |
| `decode_failed` | 422 | `DecodeFailedError` | `kb.services.parsing.errors` |
| `ir_unreadable` | 422 | `IrUnreadableError` | `kb.services.parsing.errors` |
| `parse_failed` | 422 | `ParseFailedError` | `kb.services.parsing.errors` |
| `retrieval_error` | 500 | `RetrievalError` | `kb.services.retrieval.errors` —— 检索层的**基类**，见下面那段 |
| `ir_integrity_error` | 409 | `IrIntegrityError` | `kb.services.storage.ir_store` |
| `raw_integrity_error` | 409 | `RawIntegrityError` | `kb.services.storage.raw_store` |
| `object_not_found` | 404 | `ObjectNotFoundError` | `kb.services.storage.s3` |
| `vectorstore_schema_drift` | 409 | `CollectionDriftError` | `kb.vectorstore.client` |
| `job_document_deleted` | 409 | `JobDocumentDeletedError` | `kb.workers.errors` |
| `job_lease_lost` | 409 | `LeaseLostError` | `kb.workers.errors` |
| `job_state` | 409 | `JobStateError` | `kb.workers.errors` |

`not_found` / `state_conflict` / `payload_too_large` / `unsupported_format` /
`empty_parse_result` / `upstream_error` 六个已随 `POST /v1/documents` 搬到上一张表，
`retrieval_unavailable` / `index_shape_error` / `retrieval_config_error` 三个已随
`POST /v1/search`（2026-12-13 步 O）搬上去。搬是**删一行再补一行**，不是两处各留一份：
门禁现在按两张表拼起来查「有没有漏」，也查「有没有重复出现」——
一个码同时在两张表里出现时，「这一张里的码今天不可达」这句话就撒了谎，而它正是这张表存在的理由。
**本表没有因步 B' 减行**：那四枚 401 是那次交付同时新建的类，从声明那天起就是可达的，
因此它们从没在本表待过（上面那句「只补不删」说的是同一件事）。新写一个错误类时这两种形状要分开——
「先声明、日后接通」才会在本表留一行，「与端点同批新建」不会。

`active_version_conflict` 与 `state_conflict` / `job_state` 同为 409 而**不合并**，且它是这一族 409
里唯一带**永久失败**标记的一条：那两条等的是「前驱跑完 / 租约过期」，退避重跑正是解法；这一条说的是
「同文档另有版本占着现役位」，重跑第几次读到的都是同一行，判死而不是白烧三倍预算（`core/errors.py`
基类 docstring 那句「409 一族都该判死」是错的，本码是它的反例而不是它的成员——判据挂在类上）。
它的出现即「多版本替换尚未实现」这个代码缺口的哨兵：今天生产产不出这一支（受理层恒写 `version_no=1`），
接上「重新导入产生 v2」那天它会先变红。只由 worker 抛出，所以在这张表而不是上一张——
它不出现在任何端点的响应信封里，`detail` 折进 `ingest_job.last_error`。

`job_document_deleted` 是同族 409 里第二条带**永久失败**标记的，且它是 worker 自己判的而不是
内容层带出来的：`DELETE /v1/documents/{document_id}`（见端点那一节）落一块 `document.deleted_at`
墓碑并冻住本篇仍 pending 的作业，而**正在 running** 的那一条只能由 handler 起跑前的入口判定接住
（`workers/handlers.py:require_document_alive`，PARSE / CHUNK / EMBED / INDEX 四跳共用）。
它与 `vector_write_state` 说的是同一件事（这篇已删）而**刻意不合并**：后者是「MySQL 现状与写侧
声明不符」那一族三件事共用的 409，**不带**永久标记，且 `tests/test_mainline_lite.py` 与
`tests/eval_seed.py` 直调 `vectorize_version` 时仍要靠它 fail-closed——两个码各挡一段（入口 →
`rejected`，窗口内后到 → 重试后由下一轮入口判死），合并就把直调方那条防线摘掉了。
ACL_RECOMPUTE 不在那一族里：它 running 时仍由 `materialize` 的谓词接住，落 `failed` 而非
`rejected`（结果 fail-closed，代价是多烧三轮），口径在 `services/documents/removal.py` 的模块
docstring。只由 worker 抛出，与上一码同样不进任何端点的响应信封。

`chunk_unstorable` 与 `chunk_nothing_to_index` 同为 422 且都出自分块计划，但**不共用一个码**：
前者说「切出来了但有一块装不进列容量」，处置是拆块或改切法；后者说「一块都没切出来」，处置是回头看
内容本身（整篇只有标题、只有无 caption 的图片占位）。并成一个码，看到它的人不知道该动配置还是该动文档。
`chunk_nothing_to_index` 还是这一族里少见的「**永久失败**」形状——计划由 IR + 配置确定性算出，重跑必然
撞同一个空结果，所以它第一轮就落 `rejected` 而不是退避重试（判据挂在类上，不挂在 422 上，
见 `tests/test_core_error_permanence.py`）。

两个 `*_integrity_error` 都是 409 且都是「MySQL 说对象在、存储说不是」，但**不合并成一个码**：
`ir_integrity_error` 指向的是「重解析这一版」（IR 是派生物），`raw_integrity_error` 指向的是
「请用户重传原件」（原件不可重建）。把两者合成一个码，运维要做的动作就得从错误之外推断。
同理，`object_not_found`（404，「这个 key 压根没有」）与它们也不是一回事——走到 integrity 那一步
说明库里已经记着位置，那是**两侧不一致**，409 才指向该修的那一侧。

`state_conflict` 说的是「这一档不接受这一步」——上传受理里知识库已归档、或版本行停在
上一跳没走完的档位。它是这一族 409 里**最靠外**的一个（另外几个是 `job_state` /
`chunk_write_state` / `vector_write_state` / 两个 `*_integrity_error`），而 409 本身不携带
「该去修谁」的信息，所以只能靠码分开：`job_state` 的处置是等租约过期或重领（不用人碰），
`state_conflict` 的处置是改知识库档位或让管理员重跑那一版（必须人碰）。合成一格，
「卡住的文档」列表里两种处置就会混成一条运维读不出动作的记录——与上面那两个 integrity
码不合并是同一条理由。

两个 `500`（`index_shape_error` / `retrieval_config_error`，与兜底的 `internal_error` 并列）
值得单独说一句：它们是**我方 bug** 的形状，不是「服务暂时不可用」。
把它们与 502 混成一档，看板会把「我们的装配写错了」记成「上游抖动」并自动重试。

`retrieval_error` 是这一族唯一**没跟着搬上去**的：它是检索层的基类，全仓零 `raise` 点
（只被 `except RetrievalError` 与 `__all__` 引用），于是它今天产不出响应，留在本表才是真话——
「搬三个 500」的顺手写法会把它一起搬，而第一张表唯一在提供的事实就是可达性。哪天有人真的直接抛基类，
它会先在这里变红（那条码的调用方分支写不出来），而不是先在文档里说谎。

## 关联 id：`x-request-id`

每个响应都带 `x-request-id`，且它与该请求每一条结构化日志的 `request_id` 字段是同一个串。

- **不带**该请求头时，进程自己生成一个 32 位小写十六进制串（`uuid4().hex`）并回显它。
- **带**该请求头时，只在它「非空、长度 ≤ 64、且只含 `[A-Za-z0-9._-]`」时原样沿用。
- 不合格的（超长、含空白或 CR/LF、含非 ASCII）**整体丢弃并换成进程自生成的那个**：请求照常
  200，不报错，也不做截断。理由有三条，都在 `src/kb/main.py` 的 `_resolve_request_id`：
  透传一个含换行的值会让**我方**响应序列化被 h11 拒（本机实测）；截断会让两个不同请求在
  `audit_log.request_id` 这个索引列上并成一行；而一个观测字段不该决定业务请求的成败。

因此**调用方不能假设自己发出去的 id 一定会被回显**——以响应头里的为准。

**2026-12-20 起这一列有读端了**：`GET /v1/audit/requests/{request_id}` 按它读回一次请求留下的
全部审计行（含 agent 的工具轨迹）。这让上面那句「不做截断」的代价从假设变成对外承诺——
截断在响应头上看不出任何问题，而两个带同一长前缀的请求会在轨迹页里**并成一次请求的账**，
读出「这一次问答调了六次工具」这种既不存在又好排查的假话。同理「整体丢弃换成自生成的」
也让调用方**不能**拿自己发出去的串去查轨迹页（那会读回空），只能拿响应头里的那一枚。

**2026-12-23 起这一族在问答侧落了列**：迁移 `0009_qa_message_request_id` 给 `qa_message` 追加
`request_id`（`varchar(64) NULL` + 索引 `ix_qa_message_request_id`），一次问答的**两行**
（用户那一问与模型那一答）由 `api/chat.py` 落库时各盖一次同一个串。它是**回显**而不是新信息——
这一枚 id 本来就在同一次问答的 `x-request-id` 响应头上交到过客户端。三处要按现量读：

- **列宽四枚同源而常量独立**：`audit_log.request_id`、`audit_log.target_id`、
  `qa_message.request_id`、`ingest_job.request_id`（0010 起）都按数值复制自
  `services/agent/context.py:REQUEST_ID_MAX_CHARS`
  （`db/models/**` 不 import `kb.services`，所以复制四次而不是引一次），漂移由
  `tests/test_agent_context.py::test_the_local_constant_matches_the_column_width` 反射钉住。
- **`qa_session` 今天仍无这一列**：所以「按请求 id 找一个会话」在库里仍 JOIN 不出来，
  能 JOIN 的是「按请求 id 找到那一次问答的两条消息」。这是射程不是漏撤，见下一条。
- **射程只到「同一次问答链」，不是全链路 trace 系统**。问答通路**零入队**（问答链不产
  `ingest_job`），所以「问答那一发带出的作业」在库里根本不存在——这一格是射程声明而不是待办。
  **而 0010 之前这里还写着第二句半假话**：那句「真要把作业串进来，缺的是 `ingest_job` 侧的一列
  而那一列今天没有任何生产者，`request_id` 也不跨进程传播」在 2026-12-24 被本轮改掉——
  作业侧现在有一列且有生产者，见下面那段。**它改掉的只是「跨进程」那一半**：worker 的四个调用点
  继承的是**上游那一行**的 id，不是新造一枚，所以一条导入链现在从 HTTP 那一发一路挂到
  `ACL_RECOMPUTE`；问答侧仍不产作业，那一句不变。

**2026-12-24 起这一族在作业侧落了列**：迁移 `0010_ingest_job_request_id` 给 `ingest_job` 追加
`request_id`（`varchar(64) NULL` + **单列**索引 `ix_ingest_job_request_id`，照 `audit_log` /
`qa_message` 两枚同族列的形状；**索引单列不等于谓词可以不带租户**——规矩 14 钉的是查询条件，
换一种索引形状换不回来）。**这是一次改口而不是补漏**：`0009_qa_message_request_id` 的模块口径 5
当年明确**否掉**过这一列，原文是「为一格空集加列，会让 `ingest_job` 永久背上一枚**零写者的列**与
一个『作业带请求 id』的**假承诺**」。它那两条前提今天都还在（问答链仍零入队），被现量否证的是
中间那步推断——**排队那一侧本来就有请求**：每一条 `ingest_job` 都是某个 HTTP 调用（上传、
加/撤授权）或某一条已带 id 的作业排出来的，而 `ActorContext.request_id` 在那些调用点的栈上
早就在场，只是没人往下传。所以「继承上游那一行的 id」既不需要造新值也不需要盖空串。
本轮落在链上的四格因此都是**透传**：

- 三个入口（`POST /v1/documents` 的受理、两枚授权端点）把 `ActorContext.request_id` 交给
  `enqueue` / `dispatch_acl_change`——这是 id 唯一的**来源**；
- `dispatch_acl_change` 与 `accept_upload` 是**透传位**而不是判定，`None` 就写 `NULL`；
- worker 四跳（PARSE→CHUNK→EMBED→INDEX）与 INDEX 再排的那条 `ACL_RECOMPUTE` 一律取
  `job.request_id`（`workers/claim.py` 的领取快照多读一列，成本为零）——**不跨进程**那句话改成了
  「跨跳」，进程之间传的仍是作业坐标而不是请求上下文；
- 读端 `GET /v1/jobs/{job_id}` 外发它（见该节第五条口径）。

**「漏传」与「留口子」在库里同形（都是 NULL），所以清点按 AST 扫全树**：十二处调用点
（九处排点 + 三处端点）逐字点名，删掉任意一行、或新长一处未登记的排点，
`tests/test_request_id_call_sites.py` 当场红；同文件另两条分别钉「关键字在场」与「传的不是字面量」
——恒传 `None` 的接线在库里与漏传逐字同形，按规矩 10 这两种成因不许互相顶替。

**这一列不改的东西**：`request_id` 不进任何判定（授权、状态机、幂等键都不看它），也不是
跨进程 trace——worker 侧的运行期留痕仍不落 `audit_log`（`AuditLog(...)` 的构造点只有
`services/auth/audit.py` 与 `services/agent/ledger.py` 两族），所以「这一跳为什么失败」今天仍只在
日志与 `last_error` 里。**它买到的是「找回这一条链在哪一发请求上」，不是「找回失败原因」**。

## 身份来源：`IDENTITY_SOURCE`

需要身份的端点，凭据来自下面三档之一，且默认整体关闭。**只有当前那一档的凭据形态会被读**——
不是「先试这个、没有再退到那个」，那会让一个未配真登录的部署悄悄接受自报身份：

| 取值 | 行为 |
| --- | --- |
| `disabled`（默认） | 一律 401，**既不看请求头也不看 cookie**。进程不接受任何自报身份 |
| `trusted_headers` | 只接受 `x-tenant-id` 与 `x-user-id` 两个请求头，**不看 cookie** |
| `session`（2026-12-16 步 B' 落地） | 只接受 `kb_session` 会话 cookie（由 `POST /v1/auth/login` 下发）；那两个身份头**不参与判定**——带上不作数，只留一条 `identity_header_ignored` warning，**不是 401**（下面那段形状判据因此只管 `trusted_headers` 档） |

```text
x-tenant-id: 1
x-user-id: 7
```

两个头的形状判据（都在任何数据库查询**之前**，所以形状错不会变成 403）：纯 ASCII 十进制、
正整数、长度 ≤ 64、不超过 BIGINT，且**每个头只允许出现一次**。不合法 ⇒ 422 `validation_failed`，
且**不回显提交值**。`007` 与带两端空白的写法会被归一后接受；全角数字、负号、`abc` 当场拒。

「出现一次」不是洁癖：重复头按 HTTP 的写法等价于一条逗号分隔的值，而取第一条还是最后一条
是解析器的版本行为。若我方默认取第一条，客户端就能在网关**追加**而不是覆盖时挑走身份，
于是 `document.created_by` / `owner_dept_id` 归属伪造。判据按**次数**，哪怕第二条是垃圾也拒。
**同一条判据也管 cookie**：`kb_session` 出现多次（多条 `Cookie` 头或同一条里两个同名项）⇒
422，与身份头共用 `src/kb/api/identity.py` 的同一个读法。仓内不允许「同一判据有两份实现」——
登录那一支认第一条、运行期接缝认第二条，是这一族最安静的坏法。

`session` 档的凭据形状只有三条：**没带票、票已过期、票已撤销三者逐字同句** 401
`session_expired`（分开报就成了一台「哪些会话曾经存在」的探针），而 `(tenant_id, user_id)`
**来自库里那一行而不是客户端**——这一档没有任何一处可以让调用方自报身份。
带身份头过来会被**忽略并打一条 warning**（不是 401：加档不等于把旧档的客户端踢掉，
而那一发确实没有可用凭据，401 已经由「没有票」给出了）。

**下面每个端点小节那一行「身份：需要（`x-tenant-id` + `x-user-id`）」写的是 `trusted_headers` 档的凭据形状**
（判据 `grep -c '^- 身份：需要' docs/api.md` 现量 18，`grep -c '^- 身份：不需要'` 现量 4）。
换到 `session` 档后，同一道闸读的是 `kb_session` cookie 而**不看那两个头**；`disabled` 档两个都不读、
一律 401。这 18 行在步 B' 没有逐处改口，理由与下面那两张 401 表相反：表按码说话、读者要在小节内自足，
而这一行讲的是「身份从哪来」——那是**档位属性**，真值住在上面那张三行表里。
两处不一致时以那张表为准，**改判据而不是改十八行**。同一条取舍也管 CSRF：
`x-csrf-token` 今天只在登出那一发被校验，本文不在每个写端点小节重抄「这道防线覆盖谁」。

**带身份的端点小节里，401 现在是成对的两行**：一行 `unauthorized`（`disabled` 与
`trusted_headers` 两档）、一行 `session_expired`（`session` 档），各十七行
（判据：`grep -c '^| \`401\` | \`unauthorized\` | \`IDENTITY_SOURCE=disabled' docs/api.md` 与
`grep -c '^| \`401\` | \`session_expired\` | \`IDENTITY_SOURCE=session\` 而未带' docs/api.md`，
现量都是 17）。`POST /v1/chat/stream` 不在其中——它的失败走 `error` **帧**而不进那张表，
是它自己那一节「失败分界」的口径。

那句「十七行 × 两份副本」是被走过的路，不是设计：本节在 2026-12-16 步 B' 写下的是
「逐处重抄同一句话是副本而不是事实，所以本文不重抄」，而**同一格在同一个文件里给每个带身份的小节
各加了一行 `session_expired`**（判据：
`git show f6a364c -- docs/api.md | grep -c '^+| \`401\` | \`session_expired\`'` 现量 10）——说明与被说明的形状在同一笔提交里就打脸了，
它连续对着一份当天已经不成立的形状说话，直到步 C' 写新小节时按样式照抄才被看见。
登记的教训是**「口径改完之后，描述旧口径的那段话本身也在射程内」**，与规矩 10「留痕不许静默」同族：
那一格改的是表格的列，本节改的是散文，两边各自都「对」，合起来才是错的。
成对写仍然有代价（改一句要动十七处），但它换来的是**逐节自足**：读一个端点就能判它在三种档下
各回什么，不必先跳到本节。真值来源仍是本节那三行的档位表，端点小节只写「这一档下回什么码」这一半。

读本文件任何一个端点的 401 行时，本节仍是它的前置——只照抄那张表会漏掉两件事：
`session` 档下 `unauthorized` 不会出现（那一档的 401 是 `session_expired`），
而 `session_expired` 的三种触发（没带票 / 票已过期 / 票已撤销）**逐字同句**，分开报就成了
一台「哪些会话曾经存在」的探针。

`trusted_headers` 的安全含义仍然是**把身份交给网络边界**：谁能往进程上打这两个头，谁就是那个人，
而越权部分会被 `principals_for_user` 正确地展开出来——也就是说配错的一侧**没有任何报错**。
因此这个开关只在「必然位于网关之后、且网关负责覆盖这两个头」的部署里打开；进程启动时
会为此打一条 warning，**它是永久的网关部署契约，不是「等真登录来了就删的临时件」**。

自建登录已于 2026-12-16 步 B' 落地（`### POST /v1/auth/login` / `### POST /v1/auth/logout`）。
兑现的是**凭据来源**，接缝与它下游的一切原样不动：`ActorContext` 的装配、
「不存在 / 跨租户 / 已软删 / 停权」四档逐字同句那道不可枚举防线、既有端点的门禁全部复用。
**加档不等于放开**——`IDENTITY_SOURCE` 的默认值仍是 `disabled`，不显式配置的部署今天
与落地前一天逐字相同（一律 401，红在请求上而不是红在配置上）。
**登录限流已于 2026-12-22 落地**（`src/kb/core/rate_limit.py` + `api/auth.py` 那一跳）：按
`(租户, 用户名)` 的**进程内滑动窗**，默认 60s / 10 次，超额度那一发直接 429 且**一次 scrypt 都不跑**。
原先这里写的是「限流**不在这一格**」，那句从今天起为假。
但**那句部署硬前置没有撤销，它换了分工**：登录端点约 13 QPS 就能吃满一核
（`src/kb/core/credentials.py` 模块头第 4 条），而窗兜不住三段——**每副本各一份**（n 个副本就是
n 倍额度）、**重启清空全部窗**、**按用户名轮换的喷洒根本不撞同一枚键**。所以
「**进程与界面都不得直接暴露公网**」从「唯一的兜法」降为**第二层兜法**，仍是一条硬前置。
这句话今天的载体是两处而不是一处：装配期那条 warning（文案已同步改口），以及上面那枚真实的窗。

## 端点

### GET /healthz

存活探针。不探测任何依赖，永远 200 —— 它的唯一含义是「进程活着」，可读性由 `/readyz` 负责。

- 身份：不需要
- 成功状态码：`200`

`data` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `status` | string | 恒为 `"ok"` |
| `env` | string | `APP_ENV` 的当前值（`local` / `staging` / `production`） |

```bash
curl -si localhost:8000/healthz
```

### GET /readyz

就绪探针。**degraded 时同时回 503**：编排器只看状态码，200 + `degraded` 的响应体等于让故障
实例继续接流量。

- 身份：不需要
- 成功状态码：`200`（全部关键依赖可用）
- 失败状态码：`503`（任一关键依赖不可用）

`data` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `status` | string | `"ready"` \| `"degraded"` |
| `checks` | object | 每个关键依赖一项，取值见下 |

`checks` 的取值：

| 键 | 可能的值 | 是否关键 |
| --- | --- | --- |
| `mysql` | `"ok"` \| `"error: 异常类型名"` | 是：非 `ok` 即 503 |
| `milvus` | `"ok"` \| `"absent"` \| `"error: 异常类型名"` | 是：仅 `error:` 即 503 |

`absent` 是「集合还没建」，**记为可用**。全新部署在第一次导入之前本来就没有集合，把它判成
degraded 会让编排器永远不放行一个完全正常的实例；而它仍然**原样出现在响应体里**（不折进
`ok`），所以「集合名配错」这套永远不索引新文档的部署在看板上是看得见的一格，不是绿灯。
索引探针只判**连通性**（一次 `has_collection`）：schema 漂移属「要重灌」的运维决定，
不是一个流量开关，因此不进 readiness。

两项**都跑完才裁决**，MySQL 失败不会让索引那一项缺席——运维要的是「今天哪几项不行」。

`error:` 后面**只有异常类型名**，没有原文——pymysql 与 milvus 的原文里都躺着
`'kbadmin'@'10.0.0.3' (using password: YES)`，而这份响应体是给编排器与看板读的。
真实报错细节进日志（`readiness_mysql_failed` / `readiness_index_failed`，后者额外带
`collection`，集合名**只进日志不进响应体**）。

Redis 与 RustFS 目前**不在** `checks` 里，理由不同，且 RustFS 那条的理由在导入端点交付后
**换了一次**（不是补了一句）：Redis 应用侧还没有客户端（`redis_url` 只是配置项，接入队列/缓存
的那天必须补探测）；RustFS 既有客户端也已经在生产链路上——`POST /v1/documents` 每请求开一个。
它仍然不进 readiness，因为 `/readyz` 回答的是「这个实例现在能不能服务查询」，而对象存储只在
**写路径**上：算进 critical，一次上传抖动会让一批查询完全正常的实例拿到 503 被摘出流量池，
恰好制造它本想防的那种不可用。上传侧的失败另有归宿——502 `upstream_error`，整条请求回滚。
**读路径哪天用上 IR 回读，这条要重判**，那是判据变了，不是「顺手加一项」。

```bash
curl -si localhost:8000/readyz
```

### GET /v1/audit

列**本租户**的审计账，按自增 `id` 倒排（最新在前）。2026-12-20 落地，是 `audit_log` 那张表在全仓
HTTP 面的**第一枚读端**：登录/登出那一族自 2026-12-16 步 B' 起就在写它，agent 的工具轨迹那一族自
2026-12-19 起也在写它（`POST /v1/chat/stream` 的 `mode="agent"`），而全仓没有一条读回来的路——
「谁在什么时候、从哪个地址登进来、这一轮问答调了几次工具、每次多久」只活在进程日志里。
路线图阶段 2 那句「今天写了没人看得见」到这一天才有了落点。

- 身份：需要（`x-tenant-id` + `x-user-id`）
- 成功状态码：`200`（空页仍是 200 + `entries: []`——「这个租户还没有账」不是「这一页读不到」）

```bash
curl -si 'localhost:8000/v1/audit?page_size=100' -H 'x-tenant-id: 1' -H 'x-user-id: 9'
```

**够格的角色只有两档：`auditor` / `super_admin`。** 这是全仓第一枚**不为管理面**的角色闸
（第二枚是同日格 8 的 `GET /v1/ops/metrics`，见下面那一节；两枚**成员相同而常量独立**），而它的
放行集与另外五枚共用的 `_ADMIN_ROLES`（`kb_admin` / `super_admin`）**互不包含**：`kb_admin` 能改授权、
能删文档、能建知识库，却读不到审计；`auditor` 读得到所有人的登录地址与工具参数，却什么都改不动。
这个不对称是裁定不是漏接——「能改东西」与「能看每个人在什么时候做过什么」是两件事，合并就等于让
被审计的人掌握自己的审计清单。闸住在 `services/audit/reads.py` 的第一句
（`services/acl/guards.py:require_audit_reader`，判据**排在任何读之前**，也早于「空页直接返回」），
话术是「该用户无权查看审计记录」，与身份层那两句分开（见错误码表 `permission_denied` 行）。
`tests/test_api_audit.py` 里承重的那一发不是「够格的人读得到」，而是**三档不够格的人打这两枚端点
全部 403，且审计表一次都没被读**。

```bash
curl -si 'localhost:8000/v1/audit?action=auth_login&actor_id=9' -H 'x-tenant-id: 1' -H 'x-user-id: 9'
```

查询参数（五个都可省，越界一律 422 不夹取）：

| 参数 | 类型 | 默认 | 边界与语义 |
| --- | --- | --- | --- |
| `page_size` | int | `100` | `1..500`（`api/audit.py` 的 `_PAGE_SIZE_DEFAULT` / `_PAGE_SIZE_MAX`，数值与问答历史相同但是**另一套私有常量**——跨族不共用先例见 `api/documents.py` 那套 20 / 100）。上界挡的是「一发请求把整张只追加表读进内存」：它会进 `limit()`，是唯一由调用方决定的成本项。下界承重同 `GET /v1/documents`：`page_size=0` 若放行，「多取一行」会给出**空数组配 `has_more=true`**，游标停住且零报错 |
| `before_id` | int \| 省略 | 省略（第一页） | `1..BIGINT` 的**排他**游标：只回 `id < before_id` 的行。方向与文档列表、问答会话列表同为 **DESC**，**与知识库、名册那族 `after_id`/ASC 逐字相反** |
| `action` | string \| 省略 | 省略（不按动作筛） | 长度 `1..64`（= `audit_log.action` 列宽，常量 `ACTION_MAX_LENGTH`）。**三种输入三种下场**：省略 ⇒ 不过滤；空串 ⇒ 422；**库里没有的动作名 ⇒ 200 空页**。空串这一档刻意与「没填」分开——让 `?action=` 静默折成不过滤，界面一条漏填的下拉框就会把「筛不到」显示成「这个人没做过任何动作」（规矩 10 的「码不许互相顶替」在查询串上的同族）。**未知值不判**：库里没有 `action` 的注册表（两族写者各写各的串），把「这枚名字不认识」翻成 422 要在 `src/` 造第二份动作清单，而那份清单第一次过时的症状是「筛得出旧名字筛不出新名字」 |
| `target_type` | string \| 省略 | 省略 | 同上，声明时用的也是同一枚列宽常量。今天见过的取值是 `session`（登录那一族）与 `tool`（轨迹那一族），**但取值表不是放行集**，新写者加一档不需要改这里 |
| `actor_id` | int \| 省略 | 省略 | `1..BIGINT`。**这一枚是过滤坐标而不是调用方自称**——它不重跑任何判定，只是「只看这个人留下的行」，因此「用 `?actor_id=` 读别人的行」正是本端点的用途（与 `GET /v1/qa-sessions` 的「只读自己」是相反的选择，两处是独立裁决）。越界在 HTTP 侧是 422，在服务层是空页且**不发那一读**，两侧各挡一次、不互相顶替（同 `api/fields.py:DocumentIdPath` 那一族）。`2**62` 是**合法**坐标：它照实进 SQL 并回空页——「查无其行」与「压根不是坐标」是两种事实，`2**63` 才是越界 |

**过滤器只有这三枚，且不开第四种。** `ip` / `user_agent` / `detail` 无索引，按它们筛会退化成全表扫，
而 `detail` 是 JSON 列——表达式在两个方言上不同形。**也不接受裸 `target_id`**：`target_type` 与
`target_id` 是一对，`session` 那一族装会话 id、`tool` 那一族装工具名，同名不同物，
先选类型再解释 id 才有意义。**没有 `since` / `until`**：时间范围不在本格射程，而 `created_at`
只到秒（见下面口径一）。`audit_log` 上那枚 `(tenant_id, created_at)` 索引今天**没被本端点兑现**——
索引到底用没用属未验项，别把「建了索引」读成「这一族查询很快」。

`data` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `entries` | array | 本页审计行元素，按 `id` **降序**。空页是 `[]`，不是缺键 |

每行固定十列，全部是 `audit_log` 表自己的列（**元素内部没有机器闸**——字段表对拍只比 `data`
顶层键集，与问答会话列表、消息列表同一处结构性盲区，逐列清单以本表为准）。
渲染点是 `api/audit.py:_audit_row`，**逐键显式写出**而不是 `dataclasses.asdict`：值对象没有构造期闸，
`asdict` 会把「服务层多取一列」静默变成「对外多承诺一列」。**行里没有 `tenant_id`**——
租户由身份层决定而不是由响应回显，既有端点没有一个回它。

| 元素字段 | 类型 | 说明 |
| --- | --- | --- |
| `audit_id` | int | 自增 id。同时是排序键与游标坐标（下面口径一） |
| `actor_id` | int \| null | 干这件事的人。`user` 行被删时该列被 `ondelete="SET NULL"` 抹平，于是「谁干的」查无此人——**那是一种事实而不是缺数据**，界面要说「此人已不在名册」而不是「记录缺失」 |
| `request_id` | string \| null | 关联到日志、以及关联到下一节那枚端点的那枚串。**为 `null` 的行没有对应的轨迹页**（SQL 里 `request_id = X` 永远匹配不到 NULL），界面不许给这一行渲染跳转。不经中间件的直调通路就是这么长的，所以它是常态而不是异常 |
| `action` | string | 动作名。两族写者各写各的串，今天在册的是 `auth_login` / `auth_logout`（`services/auth/audit.py`）与 `agent_tool_call`（`services/agent/ledger.py`）。**没有注册表也不建**，理由同上面 `action` 那一格 |
| `target_type` | string \| null | 客体类型，见上一格 |
| `target_id` | string \| null | 客体坐标，含义由 `target_type` 决定（**串不是整数**：`session` 那一族放的是会话 id 的十进制串，`tool` 那一族放的是工具名） |
| `detail` | object \| null | 那一格的账。工具轨迹固定六键，见下一节。**非对象的脏值交 `null` 而不是折成 `{}`**：`{}` 说「确实一项都没有」，`null` 说「这一格读不出」，两件事不许顶替（规矩 10）。**`null` 今天不是生产可达的形状**——列是 `nullable=False` 且两族写者都显式交一个真 dict，只有库里躺着脏值时才走到那一支。界面因此**不许把它渲染成「本次操作无详情」** |
| `ip` | string \| null | 来源地址。今天只有登录那一族写它（`api/auth.py` 是 `audit_columns()` 的唯一生产调用方），工具轨迹那一族交 `null` |
| `user_agent` | string \| null | 同上，两族的差别与 `ip` 一致 |
| `created_at` | string | naive UTC 的 ISO 串，**不带 `Z` 也不带 `+00:00`**（库里存的就是裸值）。界面侧只许走 `frontend/src/api/time.ts` 那一根管子，按本地时区裸解析会差整小时数。**它不是排序键**，见口径一 |

`meta` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `has_more` | bool | 由**多取一行**判出（`LIMIT page_size + 1`），不做第二遍聚合 |
| `next_before_id` | int \| null | 下一页游标 = 本页末项的 `audit_id`。**空页 ⇒ `null`；末页也给数**——照游标再发一发拿到的是空页而不是错误，所以 null 说的是「这一页一条都没有」而不是「后面没有更多」 |

四条只在读侧成立的口径：

- **排序键是 `audit_log.id`，不是 `created_at`。** 后者只有**秒精度**，同秒写入的多行必然并列，
  按它降序翻页会漏行。现量反例三行（`A(created_at=10, id=3)` / `B(11, 2)` / `C(11, 1)`）：
  按 `created_at` 降序给出 `B, C, A`，游标推到 `C` 的 id（1）之后，`A` 的 id 是 3 就**永远读不到**。
  这一族的排序键因此必须等于游标键必须等于全序键。代价说白：**这一列不能读成「按时间排」**——
  并发写下 id 序是「拿到自增值的次序」而不是提交次序，界面文案不许承诺时间序。
- **可见范围只到租户边界，不给 per-owner 缝。** 谓词是 `tenant_id` 一列，同租户内 `auditor`
  看得见包括 `super_admin` 在内所有人的登录时刻与地址。这与 `GET /v1/qa-sessions` 的「只读自己」
  是**相反**的选择：审计是租户的合规资产，问答正文是个人的。
- **读端不重做脱敏判定。** `detail` 原样交出，遮罩做在写入那一刻（`agent/outcome.py:summarize_arguments`：
  只有 `[A-Za-z0-9_-]{1,32}` 的串逐字留，其余折成 `<masked:N chars>`，容器与浮点折成 `<masked:opaque>`）。
  所以「读端会不会漏出正文」的答案取决于写端，**别在这一层再遮一遍**——两层遮罩必然分叉，
  而分叉的表现是「同一行在列表里被遮、在轨迹页里没被遮」。
- **审计表只追加，读端因此零写、也不取行锁**（规矩 15：没有并发对手要挡，`FOR UPDATE` 只会把
  一张只追加表变成热点）。`api/audit.py` 与 `services/audit/reads.py` 都**不在** `tests/test_app.py`
  的事务配额表里，而那张表按 `.get(relative, 0)` 取值，所以谁往这两份文件里加一处 `session.commit()`
  就当场红。**别给它们补表项**——补表项等于批准，读端不需要批准。

可能的失败：

| 状态码 | code | 触发条件 |
| --- | --- | --- |
| `401` | `unauthorized` | `IDENTITY_SOURCE=disabled`（默认），或 `trusted_headers` 档缺两个身份头之一 |
| `401` | `session_expired` | `IDENTITY_SOURCE=session` 而未带 / 已过期 / 已撤销 `kb_session` cookie（三者同句） |
| `403` | `permission_denied` | **两道，且话术不同**：身份层那两句（不存在 / 跨租户 / 已软删 同句；停权与脏 `status` 同句）；以及**审计角色闸**——`role` 既不是 `auditor` 也不是 `super_admin`，**或库里 `role` 的值读不懂**，三档恒为「该用户无权查看审计记录」。`reason` 的区分只进 `detail`（`unknown_user` / `insufficient_role` / `unrecognized_role`）与日志，不进响应体 |
| `422` | `validation_failed` | 五个查询参数任一越界或非整数（`page_size=0` / `page_size=501` / `before_id=0` / `actor_id=-1` / 非十进制串 / 超 BIGINT）；`action` 或 `target_type` 为空串或超 64 字符。带 `meta.problems`，不回显提交值 |
| `500` | `internal_error` | 未知异常 |

这一发**没有 404**（列表不吃坐标），也**没有 409**。服务层那一侧另有判据，且**三种越界走三条路**，
别把它们并成一句：`page_size < 1`、非整数的 `before_id` 抛裸 `ValueError`（⇒ 500 而不是 422——
那是给 CLI 与运维脚本的下游闸，按规矩 21 越过 pydantic 逃出来的 `ValueError` 是我方 bug）；
整数游标 `before_id` 越界是**夹取**到 `[0, BIGINT_SIGNED_MAX]`（`_clamp_cursor`，挡的是 SQLite
绑定参数期的 `OverflowError`——不夹就会「翻到头」长成 500）；等值过滤坐标 `actor_id` 越界**或非整数**
则是**空页且不触库**（`_plausible_id`——它挡的是「压根不是坐标」，夹取会把一个垃圾读成一个合法位置）。
后两条与 `GET /v1/documents` 那族逐字同形。HTTP 侧 pydantic 排在它们前面，所以那三支从本端点
今天都不可达，只有直调方才看得见。

### GET /v1/audit/requests/{request_id}

读**一次请求**留下的全部审计行，`id` **升序**（早 → 晚）。与上一节同批落地，
是路线图阶段 2 那句「工具轨迹可见性」今天的落点。

- 身份：需要（`x-tenant-id` + `x-user-id`）
- 成功状态码：`200`（这一次没有账仍是 200 + `entries: []`）

```bash
curl -si 'localhost:8000/v1/audit/requests/req-0f2c8a' -H 'x-tenant-id: 1' -H 'x-user-id: 9'
```

角色闸与上一节**同一枚**（`require_audit_reader` 调在服务层第一句，两族端点共用一份判定，
不是两份名单），所以「`kb_admin` 读不到列表也读不到轨迹」。

路径参数：

| 参数 | 类型 | 边界与语义 |
| --- | --- | --- |
| `request_id` | string | 长度 `1..64`，且**至少含一个非空白字符**（`api/audit.py` 的 `pattern`）。上界 import 自 `services/agent/context.py:REQUEST_ID_MAX_CHARS`，不另抄一个 64。**判空白用 `pattern` 而不是端点里先 strip**：`reads.py` 的纪律是「判空白用 strip、进谓词用原值」，端点只负责挡「压根没给坐标」而不负责归一化——于是**前导空白按原值匹配**，`/v1/audit/requests/%20req-0f2c8a` 回 200 空页而不是命中那一行。**它不是整数**：`request_id` 是关联键不是主键，可能是 `uuid4().hex`，也可能是网关带进来的串 |

查询参数（两个都可省，越界一律 422 不夹取）：

| 参数 | 类型 | 默认 | 边界与语义 |
| --- | --- | --- | --- |
| `page_size` | int | `100` | `1..500`，与上一节同一对私有常量 |
| `after_id` | int \| 省略 | 省略（第一页） | `1..BIGINT` 的**排他**游标：只回 `id > after_id` 的行。方向与上一节**刻意相反**（与 `GET /v1/qa-sessions/{session_id}/messages` 同一条理由）：看一次请求干了什么要按发生的次序读 |

`data` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `entries` | array | 本页审计行元素，按 `id` **升序**。空页是 `[]`，不是缺键 |

**元素十列与上一节逐字相同**（同一枚 `_audit_row`，同一份 `_NOT_*` 之外的可空性说法）。
这一节只补轨迹特有的那一格：`action=agent_tool_call` 的行的 `detail` 固定六键
（`agent/outcome.py:ToolTrace.as_detail()`），**原样交出，端点不收敛成摘要也不重做遮罩**——
遮罩已经做在构造那一刻。

| `detail` 键 | 类型 | 说明 |
| --- | --- | --- |
| `step` | int | 这一次请求内的第几步（从 1 起）。升序翻页时它是「第几跳」的人读标识 |
| `call_id` | string | 上游给这枚工具调用的 id，与模型那一轮的 `tool_calls` 对应。**它是上游坐标不是我方坐标**，不作外键用 |
| `ok` | bool | 这一跳成没成。`false` 时看 `codes` |
| `elapsed_ms` | int | 这一跳的墙钟毫秒数。**它是读数不是断言**——真上游的抖动不在本仓射程 |
| `arguments` | object | 已脱敏的入参摘要，值只有三档：逐字留下的短标量、`<masked:N chars>`、`<masked:opaque>`（口径三）。**不含正文、不含金额** |
| `codes` | array | 失败码列表，空数组表示这一跳没有降级也没有失败 |

**一次请求可能同时出现两族账**：登录那一族与工具轨迹那一族共用 `audit_log.request_id` 这一列。
它们在同页出现是**同一次请求的两面**，不是脏数据——这正是「一次问答里连了几次工具」今天
唯一有读数的地方。**那句「MCP 那一族仍零生产调用方」从 2026-12-22 P8 第三轮格 22 的 B 起作废**：
`api/chat.py` 的 agent 档每轮开一次 `with mcp_turn(...)`，接上的工具与本地工具走同一条轨迹记账，
所以 MCP 那一跳在**这里**留下的是「调了哪枚工具、成没成」。但它不回答「哪台连不上、哪行 allowlist
没生效」——那一族事实住在进程账里而不是 `audit_log`，对外只从 `### GET /v1/mcp/servers` 的两栏读数
出场（本表记的是**一次请求内**的跳，那份记的是**一台跨请求**的最近结论，两本账不互相顶替）。

`meta` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `has_more` | bool | 由**多取一行**判出（`LIMIT page_size + 1`） |
| `next_after_id` | int \| null | 下一页游标 = 本页末项的 `audit_id`。**空页 ⇒ `null`；末页也给数** |

三条只在读侧成立的口径：

- **空轨迹是 200 + 空数组，不是 404**（`services/audit/reads.py` 口径三）。三种成因里「这一次走的
  是固定管线、压根没产生工具账」与「审计行的 `request_id` 落成了 NULL（不经中间件的直调通路
  就是这么长的）」都是**真实存在过的请求**，报 404 等于让界面说一句假话；而客户端编的 id
  与这两种在库里不可区分——要区分就得另开一台存在性预言机。界面文案因此只能说
  「这一次没有可出示的审计行」，**不得暗示 id 无效**。
- **不筛 `action`，所以两族一起回**。要只看工具账就在列表那枚端点上 `?action=agent_tool_call`；
  在本枚上开一个 `?only_tools=` 会让「一次请求的两面」重新变成两个真值。
- **排序键 = 游标键 = `id`（升序），与上一节同一个理由**：`created_at` 只到秒，同秒的
  「登录 → 两次工具调用」会并列，按它升序翻页会把后两跳读成同一格。

可能的失败：

| 状态码 | code | 触发条件 |
| --- | --- | --- |
| `401` | `unauthorized` | `IDENTITY_SOURCE=disabled`（默认），或 `trusted_headers` 档缺两个身份头之一 |
| `401` | `session_expired` | `IDENTITY_SOURCE=session` 而未带 / 已过期 / 已撤销 `kb_session` cookie（三者同句） |
| `403` | `permission_denied` | 身份层两句 + 审计角色闸（三档同句「该用户无权查看审计记录」），与上一节逐字相同 |
| `422` | `validation_failed` | `request_id` 空串 / 全空白 / 超 64 字符；`page_size=0` 或 `>500`；`after_id=0` / 非十进制 / 超 BIGINT。带 `meta.problems`，不回显提交值 |
| `500` | `internal_error` | 未知异常 |

这一发**没有 404 也没有 409**：审计坐标不对外宣称存在性（上面口径一），`audit_log` 没有 ENUM 列
所以规矩 11 那一族在本面不可达。服务层的两枚 `ValueError`（`page_size < 1`、非整数的 `after_id`）
与「`request_id` 全空白」那一条同理都在下游闸上，从本端点不可达——空白那支由 `pattern` 提前挡成
422，正是为了不让它长成 500（规矩 21）。串坐标**不做长度早退**：`reads.py` 拿到什么就进谓词什么，
所以一个 64 字符的陌生串照实触表、回空页。

### POST /v1/auth/login

`(租户, 用户名, 口令)` → 一张**服务端会话**。库里只存 `sha256(raw)` 的十六进制（`user_session.token_digest`），
明文令牌只出现在这一发的 `Set-Cookie` 里一次。不用 JWT：JWT 撤不回，而本产品刚在「撤销立刻可见」上
花过本钱（步 R 量过真 standalone 的撤后窗口、步 AC 给墓碑立了唯一写者）。兑现证明是
「登出后同一张票立刻召不回」，由 `tests/test_api_auth.py` 钉住。

- 身份：不需要
- 成功状态码：`200`

JSON 请求体，三个字段都必填，且都不接受空串：

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `tenant` | 是 | 租户 slug，长度 ≤ 64（= 列宽）。两端空白先剥掉 |
| `username` | 是 | 用户名，长度 ≤ 64（= 列宽）。同上先剥两端空白 |
| `password` | 是 | 口令原文，长度 ≤ 512。**不落库、不进日志、不进响应**，只用于一次 scrypt 校验 |

`tenant` 与 `username` 的比较**不分大小写**（两侧 `LOWER()`，让 SQLite 与 MySQL 的
`utf8mb4_0900_ai_ci` 折叠行为同形）。上界超出不报错而是走到「匹配不到任何行」那一支，
所以它们改的是「多长的串会被送去散列」，不是判定——422 因此与账号存在与否无关，不携带那一条信息。

成功响应额外下发一枚 cookie：

```text
set-cookie: kb_session=<raw>; HttpOnly; Max-Age=28800; Path=/; SameSite=lax
```

`Secure` 由 `AUTH_COOKIE_SECURE` 决定（默认开，关掉只为本机 http）。`HttpOnly` 与 `SameSite=Lax`
没有开关；**不加 `__Host-` 前缀**是判定不是遗漏（本机 http 下浏览器会直接拒绝写入）。逐条属性与
`Max-Age` 与库里 `expires_at` 的关系写在 `src/kb/api/auth.py` 的模块头第二条。

`data` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `expires_at` | string | 会话到期的时刻。**naive UTC** 的 ISO 串，不带 `Z` 也不带 `+00:00`——与 `GET /v1/jobs/{job_id}` 那两个时间列同一口径，库里存的就是裸值 |
| `csrf_token` | string | 本次会话的同步令牌。**今天只有 `POST /v1/auth/logout` 校验它**（判据：`grep -rn "_require_csrf" src/` 三处命中 = def 一处、调用一处、docstring 自述一处），其余写端点带了也不看。界面仍应逐发带上：那是「防线扩到写端点那天不必改客户端」的预留，而不是当前需求 |

**只有这两格**：不回 `user_id` / `display_name` / `role`。界面上要身份去调 `GET /v1/whoami`——
多带一格就多一处「按响应字段名做差分」的面。

可能的失败：

| 状态码 | code | 触发条件 |
| --- | --- | --- |
| `401` | `invalid_credentials` | **六支同句**：租户不存在 / 租户状态认不出 / 租户已停用 / 此人不存在 / 有账号无凭据 / 口令不对。`message` 逐字相同（「用户名或口令不正确」），且**每支恰好跑一次 scrypt**——少跑任何一半，响应时间就做成了一台账号枚举器（74ms 的差比错误文案好测得多） |
| `401` | `account_stopped` | 口令**对**而这一行已停：`deleted_at` 非空 / `left_at` 非空 / `status` 为 `left` 或 `disabled` / `status` 落在枚举成员外。这是全仓唯一一支**故意不同句**的 401——修复动作在另一头（找管理员，而不是再试一次）。五种区分只进日志 |
| `422` | `validation_failed` | 任一格缺失、空串或超长（`meta.problems` 给字段路径，**不回显提交值**，口令尤其不回显） |
| `429` | `rate_limited` | 同一 `(租户, 用户名)` 在 `LOGIN_RATE_WINDOW_SECONDS`（默认 60s）内已消耗 `LOGIN_RATE_MAX_ATTEMPTS`（默认 10）笔。**它排在上面两支之前跑**：次序是 422 形状 → 429 限流 → 401 scrypt，所以被拦的一发**一次 scrypt 都不跑**、也不落任何库行（钉的是 `verify_password` 的调用次数）。422 那一发**不扣额度**——否则一发空 body 就能把真人按在门外一分钟。`message` 恒为「登录尝试过于频繁，请稍后重试」，**不带秒数、没有 `Retry-After` 头**。机制与三条范围（每进程各一份 / 重启清空 / 用户名轮换会撞淘汰上界）写在上面 `rate_limited` 那一行 |
| `500` | `internal_error` | 未知异常 |

`account_stopped` 排在口令校验**之后**，这个次序是承重的：把判据提到口令之前等于交付一份
不需要口令的名册。它不构成枚举器的原因就写在次序里。

**成功那一发落两行**（`user_session` + `audit_log`，同一事务、由 `get_session` 收尾提交）；
**失败一发不落库**，只进结构化日志 `auth_login_denied`（带 `reason`）。这条不对称的理由是
未认证请求的成本**没有硬上界**：2026-12-22 落地的滑动窗把「同一 `(租户, 用户名)` 在窗内反复试」
那一维收住了（超额度那几发连 scrypt 都不跑，更不落库），但它**不是这条不对称的理由**，
也不该被读成理由——窗是每进程各一份、按主体记账，**按用户名轮换的请求仍然一发都不拦**。
写库会把「拦不住的 CPU 放大面」换成「拦不住的磁盘放大面」，两半都在窗的射程之外。
被拦那一发另有日志 `auth_login_rate_limited`：它**只带租户 slug 与两个计数**，不带提交的用户名——
用户名正是攻击者控制的字符串，把它落进日志等于给他一个写我们日志的通道。

本端点**只拒登、不撤销他手上已有的票**——这是 2026-12-16 步 B' 对当天用户裁定的一处实现位置调整
（裁定是「拒登 + 撤销现役会话」，后半句挪到**写停权的那一刻**），两条理由（一条机制、一条语义）
逐字写在 `src/kb/services/auth/login.py` 模块头第四条。挪过去的那一半**已于同日步 C' 兑现**：
`### PUT /v1/users/{user_id}` 把 `status` 写成 `left` 或 `disabled` 的那一刻批量撤销该人全部现役会话，
回执 `data.sessions_still_active` 给结果读数。所以今天「停权者的现役票」有两层：
兜住它的是读侧（`services/acl` 的主体展开对停权那两档报 403，话术是「该用户已离职或停用，主体集合为空」
而非「用户不存在或不属于当前租户」——两句的归属见上面 `permission_denied` 行，
拿旧票也读不到东西），撤销那一半是**账面整洁 + 纵深**而不是承重墙；
但**在步 C' 之前就已经发出去、而此后没有人再 PUT 过的那张票**仍会活到自然过期——
`status` 直接写库（没有走名册端点）不会触发撤销。

```bash
# 成功那一发把票写进 jar，并打印 csrf 令牌
curl -si -X POST localhost:8000/v1/auth/login \
  -H 'content-type: application/json' \
  -d '{"tenant":"acme","username":"alice","password":"…"}'
```

### POST /v1/auth/logout

退掉手上这一张票。**未登录也要能幂等地退**，所以它不挂身份依赖，自读 cookie——
`## 身份来源` 那条接缝判的是「你是谁」，而登出发生在身份已经不再需要成立的时候。

- 身份：不需要
- 成功状态码：`200`（真撤掉、本来就没有、票已失效同为 200）

`data` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `revoked` | bool | `true` 只在「本次真改掉了一行」时为真。库里那行本来就已撤 / 已过期 / 查无此票 ⇒ `false`，且**仍是 200** |

三档语义：

| 手上有什么 | 结局 |
| --- | --- |
| 没有 `kb_session` cookie | 200 + `revoked: false`，不判 CSRF，也不清 cookie（没东西可清） |
| 有票但已过期 / 已撤销 / 库里查不到 | 200 + `revoked: false`，**不判 CSRF**（那一发没有任何可损害的状态），并下发 `Max-Age=0` 清掉那张垃圾票 |
| 有现役票 | 先比对 `x-csrf-token`：不对或缺失 ⇒ 401 `csrf_check_failed`；逐字相等 ⇒ 置 `revoked_at` + `revoke_reason="logout"`，200 + `revoked: true`，并清 cookie |

**CSRF 那一档排在撤销之前**，且这不是次序偏好：登出是改状态，而第三方站点被诱导发出的 POST
正是 CSRF 的经典危害。今天兜住这件事的有两处独立机制（异常路径的回滚 + 这个次序），
其中回滚那一处在「把 401 从 raise 改成 return」那天会消失——判据与变异读数写在
`src/kb/api/auth.py` 模块头第四条。

清 cookie 时属性要与签发那一发**逐字对齐**（同名、同 `Path=/`、同 `Secure` 取值、同 `SameSite`），
否则某些浏览器留着原票不删，症状是「登出了但下一发仍然 200」，而库里那行确实已撤。

可能的失败：

| 状态码 | code | 触发条件 |
| --- | --- | --- |
| `401` | `csrf_check_failed` | 票是现役的，而 `x-csrf-token` 缺失或与本次会话那枚不符。**两种下场同一句话**，且不回显提交的令牌值 |
| `422` | `validation_failed` | `kb_session` cookie 或 `x-csrf-token` 头出现多次——与身份头那条顶号判据同族（取第一条还是最后一条是解析器的版本行为） |
| `500` | `internal_error` | 未知异常 |

本端点**不产** `unauthorized` / `session_expired`：没有票不是错误，是幂等成功。

```bash
curl -si -X POST localhost:8000/v1/auth/logout \
  -b 'kb_session=<raw>' -H 'x-csrf-token: <token>'
```

### POST /v1/chat/stream

问答的流式出口：一个问题 → 一串 SSE 帧（正文逐块外吐），同时把**两行** `qa_message` 落进 MySQL
——它是这张表的第一个写者。链路的另一半早就在（`services/generation/answer.py`），缺的是装配点。
这一发也是 HTTP 侧的**第二个提交点**（`core/db_sync.py` 决定 4）：流式响应的生命周期比依赖长。

- 身份：需要（`x-tenant-id` + `x-user-id`）
- 成功状态码：`200`

JSON 请求体，四个入参，前三个的分界线与 `POST /v1/search` 逐字相同——`kb_ids` 说的是「在哪些库里找」，
「这个人能看什么」永远不由调用方携带：

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `question` | 是 | 1 到 512 个字符（`MAX_QUERY_CHARS`，与 `/v1/search` 同一个常量）。**只有空白的串能过闸**：`" "` 会白烧一次 embedding，属本轮未收口项 |
| `session_id` | 否 | 严格正整数，上界 `2**63-1`。缺省即开新会话（新 id 只在 `meta` 帧出现一次）；带值即续聊，归属不符是 `404`（信封，不是帧） |
| `kb_ids` | 否 | 严格正整数数组。缺省（或空数组）= 此人主体集可见的**全部**库 |
| `mode` | 否 | `"fixed"`（缺省）或 `"agent"`。**只在两条生成链路之间选一条，不改任何权限判定**：`fixed` 走 P4 固定管线（检索 → 重排 → 一次生成），`agent` 走 Agentic 图（模型决定调哪些工具、跑到配额用尽）。它**不是进程开关**——放在请求体而不是环境变量，是因为同一时刻、同一身份、同一问句的两发对比才是读数，而 `.env` 改一行会让整台机器的问答悄悄换一条链。两档的帧形状相同，靠 `meta.chain` 分，见下表 |

两个 id 入参的元素**严格**是整数：`[true]`、`["1"]`、`[1.5]` 一律 422，不是「折算成 1」。
与 `/v1/search` 共用同一份判据（`api/fields.py`）——宽松模式把 JSON 的 `true` 静默变成整数 `1`，
服务层那道专门挡布尔的闸拿到的是已经合法化的 int；`{"session_id": true}` 则会被读成
「续聊会话 1」而不是被拒。

`mode` 的值域由 `api/chat.py:ChatMode` 枚举，集合外的一切（`"hybrid"`、`"FIXED"`、显式 `null`）
一律 **422** 且**不退回缺省**：一个拼错的链路名如果被读成「没传」，客户端拿到的是固定管线的答案
而它以为在测另一条链——这正是本字段唯一在防的形状。可空写法（`ChatMode | None`）在这里是坏形状，
越界值会被读成「没传」（`api/search.py` 那条实测同族）。
`mode="agent"` 时装配点多现开一枚决策客户端，所以**没配百炼 key 的部署在 `fixed` 档照常问答**，
只有显式要 `agent` 才会因为缺凭据拿到 500。

**两档的帧形状自 2026-12-21 起逐字相同**（`meta → delta* → done`），区分「这一轮走的是哪条链」
只能读 `meta.chain`，不能靠帧序、也不能靠 delta 的有无——下面那张表说的就是这件事。

```bash
curl -sN -X POST localhost:8000/v1/chat/stream \
  -H 'x-tenant-id: 1' -H 'x-user-id: 7' -H 'content-type: application/json' \
  -d '{"question":"国内差旅报销标准","kb_ids":[1]}'
```

换一条链是同一枚端点、只多一个字段：

```bash
curl -sN -X POST localhost:8000/v1/chat/stream \
  -H 'x-tenant-id: 1' -H 'x-user-id: 7' -H 'content-type: application/json' \
  -d '{"question":"国内差旅报销标准","kb_ids":[1],"mode":"agent"}'
```

响应是 `text/event-stream`（规范定死 UTF-8，故不带 charset），另带两个头：
`Cache-Control: no-cache, no-transform`（问答按人授权，中间层缓存一次答案等于造一条绕过权限的
旁路，这一条比性能考虑优先）与 `X-Accel-Buffering: no`（缺了它的症状不是报错，而是「答案攒到
最后一次到齐」——流式白做，且在本机直连时完全看不出来）。curl 侧要 `-N`。

**帧名五只**。客户端必须预先登记它们：SSE 对未知事件名的一贯行为是**忽略而不是报错**，
所以这里改一个名字的后果是已接入的页面静默收不到东西。

| 帧 | 次数 | 说明 |
| --- | --- | --- |
| `meta` | 恰好一次，恒为首帧 | `{session_id, message_id, model, acl_version, chain}`。**它是断流之后唯一还能把已收到的 delta 归上账的东西**，所以早于任何正文。第五枚 `chain`（2026-12-21 起在场）说的是**本轮实际走的那条链**，取值与请求里的 `mode` 同源而**不由客户端自报**——它是这一发响应里唯一说得清「谁答的」的一格，因为两档的帧序从此逐字同形。**今天的读数是两者恒等**（2026-12-22 现量 `src/kb/api/chat.py`）：`chat_stream` 把同一个值既交给分派又交进这一格，而「说 `agent` 却没带装配件」那一支是裸 `RuntimeError`（→ 500）而不是回落固定管线，所以「要 `agent` 而拿到 `fixed`」当前**不可达**；这一格的价值因此是「由服务端签发」而非「能反驳客户端」 |
| `delta` | 两档都是 0 到 N | `{text}`，正文增量。只发非空正文——思考块与 usage-only 块不发（思考内容在 SDK 的 delta 转换里就没拿到，见 `rules/model-access.md` 的步 N）。**`agent` 档自 2026-12-21 起也发**：图里只有收尾那一跳（`complete()`）外吐，决策轮的自述文本与工具回灌**一律不外吐**，所以「收到的 delta 拼起来 = `done.content`」这一不变式两档同形（钉它的是 `tests/test_api_agent.py::test_the_agent_tier_streams_deltas_that_concatenate_to_the_answer_row`）。此前这里给 `agent` 档写的中间帧下界是零（并给了一个只有两帧的帧序），那句从今天起为假 |
| `done` | 恰好一次 | 终帧。成功与拒答**都**走它，字段见下表 |
| `error` | 恰好一次，且仅在流已开始之后 | `{code, message}`。与信封共用同一份失败词汇，见「失败分界」 |
| `ping` | 今天零发射 | keepalive 的名字已进契约而生产没有发射点（上游是否真发 SSE keepalive 那笔读数没拿到）。与「已定义但尚未对外的错误码」表是同一种处理：名字在场、不产出，是写清楚的范围不是遗漏 |

`meta.message_id` 指**问题行**的 id——终帧那一刻答案行才存在。`ordinal` 在终帧里是答案行的，
两者不是同一个数，别拿来互推。

`done` 帧字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `content` | string \| null | 落库那一行的正文。**只有拒答类有新含义**：正常答案的正文已经从 delta 走过一遍，这里再给一份全文是为了让「一个 delta 都没收到就被拒」那种形状也有可读输出 |
| `model` | string \| null | 实际跑通的模型。整条链没跑成时是 `null`，**不拿链首顶替**（那正是两列要分开的理由） |
| `requested_model` | string \| null | 链首，即「用户以为在用的模型」，与 `meta.model` 恒等 |
| `is_degraded` | bool | 口径变没变的唯一读法：`degraded_codes` 非空**或**有 `refusal_reason` |
| `refusal_reason` | string \| null | 六档，见下 |
| `degraded_codes` | array\<string\> | 降级证据，**空数组才是「完全按预期跑完」**。恒为数组，不会因「没有降级」变成 null |
| `citations` | array | 进了答案的来源坐标，十一个字段，见下 |
| `tokens_input` | int \| null | 上游 usage 记账。`null` 是「没记到」，**不是 0**——流断在半截时写 0 是把「没账」说成「没花钱」 |
| `tokens_output` | int \| null | 同上 |
| `latency_ms` | int \| null | 结算侧记的墙钟（毫秒） |
| `role` | string | 恒为 `"assistant"`，取自 `qa_message.role` |
| `ordinal` | int | 答案行在会话内的序号。**问题行占 `ordinal - 1`** |

`citations` 的每一项：`number`（角标，从 1 稠密）、`chunk_id`、`document_id`、`version_id`、
`ordinal`（版本内序号）、`title`、`kind`（**原始字符串**而非枚举名）、`heading`、`section_path`、
`page_start`、`page_end`。**没有正文**：引用是「跳到原文那一处」的坐标，不是第二份正文；
`text_sha256` 同理——它是引用回查的身份列，不是给调用方做缓存键的。

`refusal_reason` 六档，各有归属、不互相顶替（规矩 10）。前五档的 `content` 是我们写的**话术**，
可以直接整条展示：`no_relevant_sources`（检索没召回任何东西——**不是**「检索挂了」，后者是 502）、
`all_citations_dropped`（召回了但每一条都在引用回查那一道闸被摘掉，处置人是权限与索引，
不是知识库内容）、`context_overflow`（引用裁到零条仍装不下脚手架，收缩的是引用不是问题）、
`model_exhausted`（整条链没跑成且没有退路：交出来源让用户自己判断）、
`tool_queries_unresolved`（业务工具到配额用尽仍没答上来而知识库那半边是好的——**只有
`mode="agent"` 才产得出**：固定管线没有工具这一步。发射点在 `services/agent/nodes.py`，
2026-12-19 起它有了 HTTP 侧的调用端点，所以这一档不再是「属未来那一轮」。
2026-12-15 之前这里写的是「属机器人那一轮」——机器人入口整族作废，而这一档的归属本来就不是它）。

**第六档 `stream_aborted` 不在「话术」那一组**：它的 `content` 是**真半截正文**。前端要**同时**
渲染「已中断」标记与那半截文字——只渲染标记就是把一段可能正是答案的内容丢掉。

`degraded_codes` 在 `mode="fixed"` 下可能含十二档，且**值集与 `/v1/search` 的 `degraded` 有交集而不是子集**：
检索层那七档原值透传（两套名字描述同一件事时，看板上就会有两套口径的曲线），加生成层五档——
`model_fallback`（实际跑通的不是链首）、`context_shrunk`（至少一条来源被预算挤掉，与
`context_overflow` 的区别是「还有来源」）、`citation_marker_dangling`（正文里出现了来源数之外的
角标）、`history_dropped`（同会话的上文**一轮都没进提示**，上下文形状与「没带记忆」逐字相同）、
`history_truncated`（上文进了但被截半，模型看到的是被我们剪过的旧答案）。后两档**不合并**是因为
修复动作相反：前者该动读侧轮数或历史预算上限，后者该动截半额度——合成一档，「完全没关联」与
「关联只到上一轮前半段」在看板上就是同一条曲线。**这两档两链都产得出**（2026-12-21 任务 2 改口；
此前这里写的是「只有 `mode="fixed"` 产得出，在 agent 响应里见到就是 bug」——那句从接线落地那刻起
为假：`services/agent/nodes.py` 把同一份历史递给同一个 `complete()`，于是走的是同一份
`build_prompt` 与同两处留痕）。两档在 agent 那一侧的**锚不齐**：截半那一枚有
`tests/test_api_agent.py::test_a_squeezed_history_on_the_agent_lane_is_booked_not_lost_silently`，
丢弃那一枚在 HTTP 档**没有锚**——`chat_token_budget` 是档位派生属性而 `Settings` 里没有能压低它的
字段（判据 `grep -rn "context_tokens" src/kb/core/config.py` → 0），经 HTTP 逼不出那一支。
**「没有锚」不等于「产不出」**，也别反过来据此说它可达：它今天只是没被钉住。
**上面那句「十二档」说的是固定管线那一档。** `mode="agent"` 在此之外还能产下面这一族 Agentic 的证据
（不写枚数：那是一枚会随加码静默变旧的债，而这一族没有闸读它），因此这个字段是一个**并集**
而不是固定清单，客户端必须容忍没见过的取值：
`tool_unavailable`（工具没跑成：未注册的名字 / 上游网关报错 / 熔断未放行 / 重试额度烧尽——四事同码，
因为处置人是同一个；模型是好的，缺的是证据）、
`tool_timed_out`（单次工具尝试撞到自己的截止：派发前到点，或重试环里到点。**与 `steps_exhausted`
分码**——前者该动 `agent_tool_timeout_seconds`，后者该动配额或步数，合成一档就把「网关慢」与
「轮次多」压成同一条曲线，而它们的处置人不同）、
`tool_arguments_rejected`（模型给的参数没过闸，回灌固定话术而非上游原文）、
`tool_output_truncated`（工具**给模型的文本**被 `agent_tool_result_max_chars` 截过——模型没看全）、
`duplicate_tool_call`（同一轮里 `(tool, args)` 重复）、
`steps_exhausted`（走到**整轮**墙钟、配额或超步上限仍未凑够证据，用已收到的东西作答。
这里的「墙钟」是 `agent_total_budget_seconds` 那一档，**不含工具级超时**——那一格另发
`tool_timed_out`，两者不许互顶）、
`business_data_simulated`（业务数据来自 mock 网关——**误接演示数据的唯一运行时读数**，真网关不产它）、
`facts_truncated`（事实段在**工具侧**被 `agent_facts_max_chars` 截过）、
`facts_dropped`（事实段在 **prompt 预算**下被挤掉——与上一条是两个闸、两个旋钮，合成一档等于
告诉运维「有个地方被截了，你自己猜哪个」）、
`mcp_server_unavailable`（本轮配置里声明的某台 MCP server 没交回工具——连不上，或连上了而那一台
的转换没过注册期闸门。**不含**「连上了而 allowlist 一枚都没放行」：那是运维自己那行的效果，
不是一次降级，它的答案在 `unused` 那一格）。它与 `tool_unavailable` **不同轴因此不合并**：后者说「有一枚工具被
调了而没成」，能在工具账里翻到那一行；这一档说「那一跳根本没发生」——模型连「有这枚工具」都不知道，
于是 `agent_mcp_allowed_tools` 里以它开头的那几行**全部空转**，而库里一行工具账都不会有。
处置人也换一个：`tool_unavailable` 查网关，这一档查 `agent_mcp_servers` 与那台进程还活着吗。
**它是本轮唯一一枚「由装配产生、不由模型产生」的降级码**——固定管线没有 MCP 这一步，
所以在 `mode="fixed"` 的响应里出现它就是 bug。逐台的成因（连不上 / 被闸拒 / 从没测过）不在这个字段里，
在 `GET /v1/mcp/servers` 的 `verdict`——那才是「哪台、哪一行没生效」的答案本体（见该小节））、
`kb_no_hits`（`kb_search` 一次查询零命中——索引好好的，是内容对不上）、
`kb_citations_dropped`（召回了但引用回查把每一条都摘掉——索引与库不一致的形状）。
后两档与 `no_relevant_sources` / `all_citations_dropped` **同字不同列**：那两个是整条答案的裁决
（落 `refusal_reason`），这两个只是**一个工具的产出**，图还要继续跑、另外两个工具可能正好答得上来。

失败分界只有一条判据——**问答两行落住了没有**：

| 位置 | 形状 | 触发条件 |
| --- | --- | --- |
| 响应体之前 | HTTP 状态码 + 统一信封 | 身份（`401` / `403`）、体形状（`422`）、会话不存在或不属于此人（`404`）、生成客户端开不出来（缺凭据 → `500`）、两行之前的数据库错误 |
| 响应体之后 | `200` + `error` 帧 | 首帧之后失败：`model_call_failed`、`generation_unavailable`、`retrieval_unavailable`、`index_shape_error`、`retrieval_config_error`、`conflict`（2026-12-18 会话历史回灌那一读，全仓第一个只能落进帧的 409）、兜底的 `internal_error` |

`error` 帧里的 `code` / `message` 与信封**同一套词汇**（同一个投影函数
`core/errors.py:failure_reads`），客户端不必为两种出口各写一份码表。反过来，「首字之前的失败
不进帧」是承重的：那时还没有响应体，把一次 404 折进 `error` 帧等于交付一个状态码恒为 200 的
端点，而按状态码判失败的网关会把每一次会话越权记成成功。

那一发 `conflict` 落不进信封不是巧合而是次序的必然：**历史读刻意排在首帧之后**（多一条 `SELECT`
不该进首字节延迟，更要排在取号之后——见 `rules/generation.md`「会话历史回灌」那一节），而答案线程
投进队列的事件是先进先出，端点 `_await_head` 因此永远先看到 `RelayHead` 并放行响应体。于是脏
`role` 的那一行只能让流以 `error` 帧收场，HTTP 状态码恒为 200。**按状态码判失败的网关在这里
数不到它**，要盯这一族得读帧的 `code` 或 `qa_message` 的缺席。

五条必须知道的口径：

- **客户端走了，账还是要落**。生成器在断开时只封口（不再接收事件），**既不 join 也不取消**
  答案线程：线程照旧跑完并 commit 那两行。一次已经烧掉 embedding 与生成的问答，它的账目正是
  「为什么这次没答上来」的唯一证据（规矩 10）。代价要说清：断流后我们仍在上游把整段读完，
  那笔 token 已经花了。
- **delta 拼接串要么为空，要么是 `content` 的前缀**（`stream_aborted` 时相等，四条拒答出口恒为
  空）。`done` / `error` 之后队列封口，不会再出现第二串 delta。
- **`meta.acl_version` 是读方自己主体集的内容指纹**，说的是「这批 delta 是在哪一份权限快照下
  算出来的」，与索引行上那个「文档主体集的指纹」**不是同一件事**——拿它去比对
  `chunk.acl_version` 会得到一个永远不相等的结论。
- **同一会话里的连续追问共用 `session_id`，而 `next_ordinal` 靠父会话行上的 `FOR UPDATE`
  取号**。这意味着那把锁横跨整段生成：同一会话的并发提问会串行等待（不撞唯一约束，
  但会等）。多会话并发不受影响。
- **`mode="agent"` 时，`audit_log` 与问答两行同一次提交**。工具轨迹走 flush-only 的
  `services/agent/ledger.py:record_tool_traces`，于是它随答案那次 `session.commit()` 一起提交，
  也随同一事务的回滚一起消失——**一次落库失败的问答不留任何工具轨迹**。这是刻意的（孤儿轨迹会让
  「这一轮真执行过哪些工具」的合规查询说假话），代价也要说白：「图跑挂而工具真被执行过」那一格
  今天只能从日志找回，库里没有（回滚把两半一起带走，这是上面那句的同一条理由）。
  **有账的那一半从此有读端**：`x-request-id` 既是响应头也是 `audit_log.request_id`，而 2026-12-20 起
  那一列可以直接拿去发 `GET /v1/audit/requests/{request_id}`，读回这一轮的工具轨迹——
  此前这句话只能兑成「拿去 grep 日志」，而日志不在契约里。

```text
event: meta
data: {"session_id":12,"message_id":33,"model":"qwen3.8-flash","acl_version":8392241120,"chain":"fixed"}

event: delta
data: {"text":"国内出差需提前一周"}

event: delta
data: {"text":"申请，报销走 OA。"}

event: done
data: {"content":"国内出差需提前一周申请，报销走 OA。[1]","model":"qwen3.8-flash","requested_model":"qwen3.8-flash","is_degraded":false,"refusal_reason":null,"degraded_codes":[],"citations":[{"number":1,"chunk_id":7,"document_id":3,"version_id":4,"ordinal":0,"title":"差旅制度","kind":"text","heading":"申请","section_path":"差旅制度/申请","page_start":null,"page_end":null}],"tokens_input":1203,"tokens_output":41,"latency_ms":2210,"role":"assistant","ordinal":3}
```

### GET /v1/departments

按租户平铺列出**现役**部门（`deleted_at IS NULL`）。2026-12-16 步 C' 落地，是组织树的第一枚读端。
它交坐标与深度，不交祖先链的名字串——界面拿到 `parent_id` 自己就能拼树。

- 身份：需要（`x-tenant-id` + `x-user-id`）
- 成功状态码：`200`（空页仍是 200 + `departments: []`——「这一页没有」不是「这一棵读不到」）

```bash
curl -si 'localhost:8000/v1/departments?page_size=100' -H 'x-tenant-id: 1' -H 'x-user-id: 9'
```

查询参数（两个都可省，越界一律 422 不夹取）：

| 参数 | 类型 | 默认 | 边界与语义 |
| --- | --- | --- | --- |
| `page_size` | int | `100` | `1..500`（`api/roster.py` 的 `_PAGE_SIZE_DEFAULT` / `_PAGE_SIZE_MAX`，比文档列表那一对宽——部门树是整张账面，不是「最新几条」）。下界承重同 `GET /v1/documents`：`page_size=0` 若放行，「多取一行」会给出**空数组配 `has_more=true`**，游标停住且零报错 |
| `after_id` | int \| 省略 | 省略（第一页） | `1..BIGINT` 的**排他**游标：只回 `id > after_id` 的行。**方向与文档列表逐字相反**（那边 `id DESC` 配 `before_id`），理由见下面第二条口径 |

`data` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `departments` | array | 本页部门元素，按 `id` **升序**。空页是 `[]`，不是缺键 |

每行固定五列，全部是 `department` 表自己的列（**元素内部没有机器闸**——字段表对拍只比 `data`
顶层键集，与文档列表同一处结构性盲区，逐列清单以本表为准）：

| 元素字段 | 类型 | 说明 |
| --- | --- | --- |
| `department_id` | int | 部门行 id，也是游标坐标 |
| `parent_id` | int \| null | 父节点；顶级为 `null` |
| `name` | string | 部门名，存的是 strip 之后的串 |
| `level` | int | 深度，**顶级是 1 而不是 0**。它与闭包表的 `depth` 同生同灭但**不互相顶替**（规矩 10 的「各有归属」）：给人看的是这一列，算权限差值的是那一列 |
| `sort_order` | int | 同级排序位，默认 0；不参与任何谓词，也不参与游标 |

`meta` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `has_more` | bool | 由**多取一行**判出（`LIMIT page_size + 1`），不做第二遍聚合 |
| `next_after_id` | int \| null | 下一页游标。**空页 ⇒ `null`；末页也给数**——照游标再发一发拿到的是空页而不是错误 |

三条只在读侧成立的口径：

- **不设角色闸**，与文档详情 / 文档列表 / 作业进度同一裁决：读端可见性 = 租户边界。代价点名——
  **任何登录用户都能列出全组织的形状**。这是自建名册的产品意图（界面上的部门选择器本来就要读它），
  不是漏设闸；日后收紧时改的是 `services/roster/departments.py` 里那句裁决加本节，
  **不许在端点里静默加一行**。
- **ASC 而不是抄文档列表那族的 DESC**：名册是要整体浏览的账面。`id DESC` 在文档那一侧成立是因为
  「新上传的排前面」是产品语义，部门树没有这个语义——选 DESC 只会让「第 2 页」依赖第 1 页读完之后
  又建了几个部门。排序键与游标键仍是同一列（全序自洽，链才不重不漏）。
- **不交 `total`、不交 `path`**。前者要一条今天没人核对过的聚合语句且随并发写变动；后者要为每行
  再走一次闭包 join，而五列里没有一列需要它。

可能的失败：

| 状态码 | code | 触发条件 |
| --- | --- | --- |
| `401` | `unauthorized` | `IDENTITY_SOURCE=disabled`（默认），或 `trusted_headers` 档缺两个身份头之一 |
| `401` | `session_expired` | `IDENTITY_SOURCE=session` 而未带 / 已过期 / 已撤销 `kb_session` cookie（三者同句） |
| `403` | `permission_denied` | 身份层两句（不存在 / 跨租户 / 已软删 同句；停权与脏 `status` 同句），各族内部逐字相同，见错误码表 `permission_denied` 行 |
| `422` | `validation_failed` | 两个查询参数任一越界或非整数（`page_size=0` / `page_size=501` / `after_id=0` / 非十进制串 / 超 BIGINT）。带 `meta.problems`，不回显提交值 |
| `500` | `internal_error` | 未知异常 |

这一发**没有 404**（列表不吃坐标），也**没有 409**（`department` 没有枚举列，规矩 11 那一族不可达）。
服务层那一侧另有自己的判据，且形状不同：`page_size < 1` 与非整数的 `after_id` 抛裸 `ValueError`
（⇒ 500 而不是 422，那是给 CLI 与运维脚本的下游闸），越界的整数则是**夹取**——下溢照发
（`after_id <= 0` 匹配全部，等价于首页），上溢夹到 `id` 的取值上界，让下场是「翻到头」而不是
绑定参数期溢出。HTTP 侧 pydantic 排在它前面，所以这条分支从本端点今天不可达；钉住这点的是
`tests/test_api_roster.py::test_a_cursor_coordinate_out_of_range_is_422_not_500`。

### POST /v1/departments

建一个部门并**同批补齐它的闭包行**。2026-12-16 步 C' 落地，是 `department` 与
`department_closure` 两张表在全仓的**第一个写者**——此前两张表零 ORM 写者（步 B' 之前的口径）。
本句初稿写的是「`.claude/rules/acl.md` 那句『主体集今天没有生产者』说的就是它们」，
**而被引的那份文件里查无这句**（判据 `grep -rn "主体集今天没有生产者" .claude/rules/` 命中 0），
它按步 AD 那条「引用别处的句子要么逐字抄、要么写句面」换成句面写法。
`rules/acl.md` 那条读数本身已在 2026-12-16 步 C' 复跑并改口（组织那一半不再为 0，标签那一半仍是 0）。

- 身份：需要（`x-tenant-id` + `x-user-id`）
- 成功状态码：`200`。同父同名已存在也是 200，由 `result` 说话；**本模块不出现 201**——
  建号与重放共用一个码，「这次有没有落下新行」在 `data` 里而不在状态码里

```bash
curl -si -X POST localhost:8000/v1/departments \
  -H 'x-tenant-id: 1' -H 'x-user-id: 9' -H 'content-type: application/json' \
  -d '{"name":"研发","parent_id":null,"sort_order":0}'
```

请求体字段：

| 字段 | 类型 | 默认 | 语义 |
| --- | --- | --- | --- |
| `name` | string | 必填 | 1..128 字（`DEPARTMENT_NAME_MAX_LENGTH`，按码点计——MySQL 的 `VARCHAR(128)` 在 utf8mb4 下数的也是字符）。入库的是 **strip 之后**的串：两侧空白在界面上看不出来，却会让「研发部」与「研发部␣」成为两个部门，而下面那条重放判定挡不住它 |
| `parent_id` | int \| null | `null` | **`null` 有语义**：建顶级部门，不是「父 id 没填」。非 null 时必须是本租户的现役部门 |
| `sort_order` | int | `0` | 可写区间 `[-2147483648, 2147483647]`。列是 `Integer`，两侧**两种坏法**：真库越界报 1264，SQLite 静默存下并在某一天渲染成回绕后的数——所以判在服务层而不是只靠 pydantic。收窄到 32 位而非 64 位的理由：这一列不是 id、不参与任何谓词，收窄没有代价 |

`data` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `result` | string | `created`（真建了一行）/ `already`（同父同名已在，零写入） |
| `department_id` | int | 新建或已存在那一行的 id。**两支都回真坐标**——`already` 回的是库里那个 id，不是请求里能算出来的东西 |
| `parent_id` | int \| null | 回显父坐标 |
| `name` | string | 部门名。`already` 那一支回的是**库里那一行**的名字而非提交值：折叠比对之下 `R&D` 与 `r&d` 算同一次提交，而账面上只有一个真名，回显请求会让调用方以为自己那次生效了 |
| `level` | int | 深度，顶级为 1；`already` 那一支同样回库里的值 |
| `closure_rows` | int | **这一次写了几行闭包**：顶级 1 行（只有自反行 `(d,d,0)`）；挂进 `level=L` 的父下 ⇒ `L+1` 行。`already` 恒为 `0`——它是「没写」而不是「写失败」 |

四条口径：

- **守卫次序是硬的**：角色闸 → 形状 → 父节点 → 重放判定 → 才碰写。角色闸排第一不是为了省一次
  查询，是为了**不可枚举**：非管理员拿一个不存在的 `parent_id` 必须得到 403 而不是 404/422，
  否则「这个部门 id 存在吗」成了一条不需要权限的探针。
- **父坐标不可用是 422，不是 404**。分界与授权写端同形：路径里的坐标读不到 ⇒ 404，
  请求体里「这次填错的引用」⇒ 422。但同一格还有**第二种下场**：父部门行在场、
  `department_closure` 里却没有它的自反行 `(d,d,0)` ⇒ **409**（`closure_self_row_missing`）。
  分开是判据逼出来的——422 会让客户端重试同一发并永远撞同一处，而那一格需要的是有人去补数据。
  报的是最小的那个坏 id，不是整批。
- **并发同名挡不住，且这是带读数的在册未收口**：`department` 上既没有 name 索引也没有唯一键，
  这一发的重放判定走的是**普通读**（不取 `FOR UPDATE`——那一发按租户索引取行再逐行比，
  锁定读锁住的就是它扫到的每一行，单租户部署里等于整张部门表）。真库读数
  （`tests/test_roster_mysql.py` 的重名那一发）：两笔未提交的同名创建**并存且零报错**，
  第三笔提交才判成 `already`。
- **改名册零 ACL 作业派发**，与 `services/acl/grants.py` 同事务排 `ACL_RECOMPUTE` 逐字相反，
  且两边都对：授权改的是「哪篇文档对谁可见」，必须重算主体集；建一个空部门没有改变任何一篇文档
  的可见性。把人挂进部门那一发同样不派（见 `### PUT /v1/users/{user_id}/departments`）。
  **本句初稿在这里写反了**——它写的是「已索引文档的主体集不会因名册变化而变，那是剩下的另一半代价」，
  把「不派发」读成了「不上效」。实际机制是主体集在**查询期现算**，所以名册变更当场对上一次的检索生效；
  真正的在册代价是「今天没有主体缓存可失效 ⇒ 日后加那一格必须同批接 `cache_scope`」，
  写在 `.claude/rules/acl.md`「名册写端不派发」那一节，与文末「本轮未交付」那条同一份账。

可能的失败：

| 状态码 | code | 触发条件 |
| --- | --- | --- |
| `401` | `unauthorized` | `IDENTITY_SOURCE=disabled`（默认），或 `trusted_headers` 档缺两个身份头之一 |
| `401` | `session_expired` | `IDENTITY_SOURCE=session` 而未带 / 已过期 / 已撤销 `kb_session` cookie（三者同句） |
| `403` | `permission_denied` | 身份层两句（五档，见错误码表 `permission_denied` 行）；或角色闸的三种下场（操作者查无 / 角色不够 / 库里 `role` 的值不认识），**三者在闸内逐字同句**——放行集是 `kb_admin` / `super_admin` |
| `409` | `conflict` | 父部门在 `department_closure` 里缺自反行（`reason=closure_self_row_missing`）。`message` 点名是**哪个部门 id**——那是调用方要换掉的坐标，不是隐私；`reason` 与字段名进 `detail`，而 `detail` 只进日志（见「统一响应信封」末段） |
| `422` | `validation_failed` | **两侧都有**（形状差别见「错误码」那节的 `validation_failed` 行）。pydantic 侧带 `meta.problems`：`name` 非串 / 空 / 超 128 字；`parent_id` 非整数；`sort_order` 非整数。服务层侧不带 `meta`：`parent_id` ≤ 0 或超 BIGINT（`guards.positive_id`）；父部门在本租户不存在或已软删（那句点名**最小的坏 id**，因为它就是调用方要换掉的那个）；`sort_order` 越出 32 位区间。空白名（`"   "`）在 pydantic 是合法的（`min_length=1` 数的是字符数），由服务层的 strip 判出来 ⇒ 走的是后者那一形状 |
| `500` | `internal_error` | 未知异常 |

`tenant_id` 坏形状在这一支由角色闸翻成 422，在 `GET /v1/departments` 由 `require_positive_id`
翻成裸 `ValueError`。**这是既有分层的结果而不是本模块分叉**：写端要求「闸先于任何谓词说话」，
读端没有闸所以只钉装配坐标的形状。

### GET /v1/documents

读本租户的一页文档主档。2026-12-14 步 AB 落地，是仓内**第一枚带查询参数与分页判据的端点**
（此前 `src/kb/api/` 零 `Query(...)` 消费者），也是第一枚成功体带 `meta` 的端点。

- 身份：需要（`x-tenant-id` + `x-user-id`）
- 成功状态码：`200`（空页仍是 200 + `documents: []`——「这一页没有」不是「这篇读不到」，后者才归 404 那族）

```bash
curl -si 'localhost:8000/v1/documents?kb_id=1&page_size=20' \
  -H 'x-tenant-id: 1' -H 'x-user-id: 9'
```

查询参数（三个都可省，全部越界**报 422 不夹取**）：

| 参数 | 类型 | 默认 | 边界与语义 |
| --- | --- | --- | --- |
| `page_size` | int | `20` | `1..100`（`DOCUMENTS_PAGE_SIZE_DEFAULT` / `DOCUMENTS_PAGE_SIZE_MAX`）。下界承重：`page_size=0` 若放行，「多取一行」的预判会给出**空数组配 `has_more=true`**，游标停住且零报错。上界越界不夹取：夹成 100 会让客户端按 500 记账、按实际条数推进游标，步长成两套数 |
| `before_id` | int \| 省略 | 省略（第一页） | `1..BIGINT` 的**排他**游标：只回 `id < before_id` 的行。取整数值而非时间戳，因为排序键就是它（见下） |
| `kb_id` | int \| 省略 | 省略（全租户） | 收窄到单个知识库，谓词仍带租户。**跨租户与不存在同回空页**（不可枚举），不做 404 |

`data` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `documents` | array | 本页文档元素，按 `id` **降序**（自增 id 单调即时间序）。空页是 `[]`，不是缺键 |

每个元素固定五列（**元素内部的列没有任何机器闸**——字段表对拍只比 `data` 顶层键集，
这是列表端点与详情端点在门禁上的结构性差，逐列清单以本表为准）：

| 元素字段 | 类型 | 说明 |
| --- | --- | --- |
| `document_id` | int | 文档行 id，也是游标坐标 |
| `kb_id` | int | 所属知识库 |
| `title` | string | 展示标题 |
| `created_at` | string | 创建时刻，naive UTC 的 ISO 串（不带 `Z`，与详情同一判据） |
| `updated_at` | string | 主档最后写入时刻，同上 |

`meta` 字段（全仓第一枚非空 `meta` 的成功体；分页信号不许折进 `data`）：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `has_more` | bool | 由**多取一行**判出（`LIMIT page_size + 1`），不数第二遍库 |
| `next_before_id` | int \| null | 下一页的游标。**空页 ⇒ `null`；末页也给数**——客户端照游标再发一发拿到的是空页而不是错误 |

五条只在列表侧成立的口径（详情那一发逐字相反的地方会点名）：

- **可见性只到租户边界**，不加角色闸、不判 owner，与详情和 `GET /v1/jobs/{job_id}` 逐字一致。
  「读端不设、写端设」的不对称是判定（删除端点的 `require_document_admin` 属步 AC）。
- **排序与游标键同一列**（`id DESC` 配 `before_id`）。不排 `created_at`：并列要额外破，
  两个排序键的游标就得编码两个字段。页码式分页被否——新行随时插到头部，「第 N 页」在两次
  请求之间不稳定；游标只影响未读部分的内容，不影响已读过的边界。
- **不交 `total`**。它需要一个今天没人核对过的聚合语句，且随并发写变动；「计数与行集来自两个
  快照」这笔账索性不开。客户端要「还有没有」看 `has_more`，要进度自己数收过的页。
- **列表根本不 SELECT `source` / `status` / `acl_level` 三枚枚举列**——与详情的「窄读 + 自判、
  读不懂 409」**刻意相反**，且相反是判定：详情一行，409 可归因；列表一整页，一行脏值让整页 409
  不可接受，逐行丢掉又违反「留痕不许静默」。代价：脏枚举行仍会出现在列表里（列的是不过枚举的
  五列），同一篇的详情会 409。规矩 11 的三条出路在这里取的是「要么别读」。
- **不 join `knowledge_base`**：join 会把那张表的枚举列拉进结果，而列表不需要它的任何一列。
  代价是**软删知识库后它的文档仍出现在列表里**——这与 `/v1/search` 今天不按 kb 软删收窄是同一
  现状，判定非遗漏。**「知识库读写」那一轮已于 2026-12-17 开册并交付读写四枚**（见本文末尾
  `### GET /v1/knowledge-bases` 一族），但**软删仍然没有通路**——`knowledge_base.deleted_at`
  到今天仍零写者（判据 `grep -rn "deleted_at = " src/kb/services/knowledge_bases/` 现量 1 行而那一行
  是 `reads.py` 的注释自己），所以本条读数的形状一字未变，变的只是「它属于哪一轮」。

可能的失败：

| 状态码 | code | 触发条件 |
| --- | --- | --- |
| `401` | `unauthorized` | `IDENTITY_SOURCE=disabled`（默认），或 `trusted_headers` 档缺两个身份头之一 |
| `401` | `session_expired` | `IDENTITY_SOURCE=session` 而未带 / 已过期 / 已撤销 `kb_session` cookie（三者同句） |
| `403` | `permission_denied` | 身份层两句（不存在 / 跨租户 / 已软删 同句；停权与脏 `status` 同句），各族内部逐字相同，见错误码表 `permission_denied` 行 |
| `422` | `validation_failed` | 三个查询参数任一越界或非整数（`page_size=0` / `page_size=101` / `before_id=0` / 非十进制串 / 超 BIGINT）。带 `meta.problems`，不回显提交值 |
| `500` | `internal_error` | 未知异常 |

这一发**没有 404**：列表端点不吃坐标，「查无一行」是 200 + 空数组。也没有 409——它不读枚举列，
脏值挡不住它（见上面第四条口径）。

两个可空查询参数取 `Annotated[int | None, Query(...)]` 写法，与 `search.py` 的 `Body` 好形状
两族统一。**不写成**「另一种写法会让约束随联合失效」：那条读数（FastAPI 0.165，`top_k: 0` 不报
422 而是 200 且值为 `null`）只量在 `Body` 上，2026-12-14 首跑把它外推到 `Query` **被否证**——
`?before_id=0` 在两种写法下都回 422。约束在查询侧仍生效这件事由用例里的内联哨兵格钉住
（它断 422 + `greater_than`；若未来版本让 `Query` 也丢约束，那格会红）。
`page_size` 的默认值则是**语法约束**：`Query` 不接受 `Annotated` 内的默认值（装饰期
`AssertionError`，`Form`/`Body` 允许而这一族只许 `...` 或省略），默认值只能写在 Python 侧。

游标推进的完整配方：首省略 `before_id` 拿第一页 → 之后每发带上一次响应的
`meta.next_before_id` → 直到 `documents` 为空。`has_more=false` 时可以先停，但按游标多发一发
拿到空页同样是合法收尾（末页给游标正是为它）。

### POST /v1/documents

导入链路的**受理**入口：收一份文件，落 `document` + `document_version` + **两条** `ingest_job`
（共四行），把原件写进对象存储，返回受理账目。解析、切分、索引都在后面由 worker 领走，
不在这一发里。

- 身份：需要（`x-tenant-id` + `x-user-id`）
- 成功状态码：`200`（新建与去重命中同为 200，见下）

`multipart/form-data`，两个部件都必填：

| 部件 | 必填 | 说明 |
| --- | --- | --- |
| `file` | 是 | 恰好**一个**文件部件。两个同名部件会被 FastAPI 取最后一条且**不报错**，所以路由按形状挡成 400 |
| `kb_id` | 是 | 目标知识库 id，正整数且不超过 BIGINT。**不给默认值**：带默认值的 Form 字段遇到空串会读成「未提供」而静默用默认值，那是把一个客户端笔误变成一次错误写入 |

```bash
curl -si -X POST localhost:8000/v1/documents \
  -H 'x-tenant-id: 1' -H 'x-user-id: 7' \
  -F 'kb_id=1' -F 'file=@差旅制度.md;type=text/markdown'
```

`data` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `document_id` | int \| null | 新建的文档行 id。**去重命中时是 `null`**（见下） |
| `version_id` | int \| null | 版本行 id；命中时 `null` |
| `version_no` | int \| null | 版本号，受理写的第一版恒为 `1`（重解析走别的路径）；命中时 `null` |
| `status` | string \| null | 新建支恒 `"parsing"`——它是本层写下的**常量**，不是从库里读回来的状态；命中时 `null` |
| `file_sha256` | string | 本次字节算出的摘要，也是去重判据。两条路径都回 |
| `size_bytes` | int | 本次上传的字节数（两条路径同取本次数，不读库） |
| `mime_type` | string | 探测出的 MIME，**两条路径都取本次探测值因而恒非空** |
| `deduped` | bool | 是否命中去重（同库内 sha256 相等） |
| `job_id` | int \| null | 新排的 `PARSE` 作业 id；`deduped=true` 时恒为 `null`。受理同事务还排了一条 `ACL_RECOMPUTE`（首版主体集），**它不外露**——回执要给客户端等的是内容链，主体集那条没有独立的客户端语义 |

四个不显然的口径：

- **200 不区分新建与去重**。要分支的事实是「有没有新作业要等」，它住在 `deduped` 与 `job_id` 里。
  把布尔事实编码进 200/201，是让每个客户端都写一遍状态码分支还看不出为什么。
- **去重命中不回任何库内坐标**（2026-12-13 步 R）。九个键全部在场、值可以是 `null`——客户端按
  键名分支的形状不变，但命中回执只说「已受理过，作业复用中」，不说那一篇是几号、有几版、卡在哪。
  理由是这个端点的调用方只被验过「能往这个知识库写」：把既有行的 id / 版本号 / 状态回给他，
  重传就成了一台逐篇扫描库内存在性的预言机，而那些行的可见性归别人的 ACL 判。**判据一字未动**，
  改的只是可见性。代价：调用方看不出命中的那一版是 READY 还是 FAILED，进展要从后台读，不从回执读。
- **去重范围是 `(tenant_id, kb_id, file_sha256)`，且不看状态**。同一个库传第二遍不新建版本、
  不写对象、不排作业；**失败态的历史版本照样命中**——那条路的处置是「先看那一版为什么失败」，
  不是「再传一次」。换库传同一份字节不算重复。
- **`mime_type` 是探测值，不是声明值**。三条证据（扩展名、magic、客户端声明的 mime）里
  探测优先，声明只作第三条旁证且不入库。声明 `application/pdf` 而内容是 markdown ⇒ 415。

可能的失败：

| 状态码 | code | 触发条件 |
| --- | --- | --- |
| `400` | `http_error` | multipart 形状超限（两个 `file` 部件）。由 starlette 抛出，故不带 `meta.problems` |
| `401` | `unauthorized` | `IDENTITY_SOURCE=disabled`（默认），或 `trusted_headers` 档缺两个身份头之一 |
| `401` | `session_expired` | `IDENTITY_SOURCE=session` 而未带 / 已过期 / 已撤销 `kb_session` cookie（三者同句） |
| `403` | `permission_denied` | 身份展开失败（五档两句，见 `GET /v1/whoami`） |
| `404` | `not_found` | `kb_id` 查无此库，或那库属于别的租户（**两者同句**，不可枚举） |
| `409` | `state_conflict` | 知识库已归档；或库里 `status` 落在枚举成员外（message 带那个值）。**前者自 2026-12-17 P8 步 A 起可达**（`PUT /v1/knowledge-bases/{kb_id}` 写 `archived`），此前它只有手工写库才造得出、从本端点走不到；后者仍是「库里坏了」的形状，不是这条链的正常产物 |
| `413` | `payload_too_large` | 见「413 只有一个码」那节：声明值预检或有界读取，两种文案 |
| `415` | `unsupported_format` | 三条证据给不出格式；或声明的 mime 与内容打架 |
| `422` | `validation_failed` | `kb_id` 缺失/非十进制/非正/超 BIGINT；缺 `file` 部件；体不是 multipart。带 `meta.problems`，不回显提交值 |
| `422` | `empty_parse_result` | 零字节文件（「太大」与「没有正文」处置相反，所以不是 413） |
| `502` | `upstream_error` | 对象存储写失败（含桶不存在）。三张表零行，整条请求随 `get_session` 回滚 |

**上限是 `UPLOAD_MAX_BYTES`（默认 20MiB）**，两道闸的次序是「最便宜的在前」，所以 413 不需要
一次数据库往返。两道闸都**不挡「请求体被写到磁盘」**：starlette 在任何依赖运行之前就把 multipart
解完并落进临时文件（本机实测，`src/kb/api/deps.py` 有出处与它自带的 `max_body_size` 为什么没用）。
要在字节上盘之前挡住，界得划在网关（`client_max_body_size` 那一类）。

**受理层只 flush，这条链的提交点是 `get_session`**（规矩 5 的 HTTP 侧两处之一，另一处是问答
流式端点的答案线程）。因此 502 与 409 的下场是「库里没有半行」，
而不是「有一篇文档的对象没写进去」——后者是本链路点名不可恢复的形状。

### DELETE /v1/documents/{document_id}

给一篇文档落墓碑（写 `document.deleted_at`），并在**同一事务**里把它仍 pending 的导入作业定点判死。
2026-12-14 步 AC 落地。那一列此前在全仓**只有读者、没有写者**——详情、列表、授权、引用层四处在挡它，
却没有任何通路写得出它；本端点把「软删」补成一件写得出去的事，代价是下面那批口径必须逐条成立。

- 身份：需要（`x-tenant-id` + `x-user-id`），且要 `kb_admin` / `super_admin`
- 成功状态码：`200`（本次删成与早就删过同为 200）

```bash
curl -si -X DELETE localhost:8000/v1/documents/12 -H 'x-tenant-id: 1' -H 'x-user-id: 9'
```

`data` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `document_id` | int | 回显路径里那个坐标。本端点**不新增任何坐标**——命中哪一篇是调用方自己填的 |
| `deleted_at` | string | 墓碑时刻，**库里那一行的真值**：新删那支是本次注入的时刻，重放那支是第一次删除的时刻 |
| `already_applied` | bool | `false` = 本次落的墓碑；`true` = 早就删过，本次零写入 |
| `jobs_rejected` | int | 本次冻结了几条 pending 作业（终态 `rejected`）。**计数而不是 id 清单**：终态行不可回退，那份清单对外没有可跟进的动作 |

`deleted_at` 是 **naive UTC** 的 ISO 串，**不带 `Z` 也不带 `+00:00`**（库里存的就是裸值，
`db/models/common.py` 的 `UTCDateTime`；补时区等于凭空造一个库没有的事实）。与详情、作业进度两枚读端
逐字同判据。

七条只在写侧成立的口径：

- **角色闸排在最前，且与三枚授权端点共用同一份角色读。** 放行集相同、话术不同（「该用户无权删除文档」
  对「该用户无权修改文档授权」）——「够不够格删」与「够不够格改权限」是两件事，合成一句运维就分不清
  该找谁。非管理员拿一个不存在的坐标得到 **403 而不是 404**：不可枚举性靠的是**次序**（闸先跑，403
  不进文档读），不是靠把两种下场并成一句。
- **读端不设闸、写端设**，这条不对称是判定：读一篇文档的元数据什么也做不了，而删除会冻结导入链路、
  判死别人排出的作业、让这篇在引用层立刻引不出。日后若给读端补闸，要连带回答「上传者为什么读不到
  自己刚上传的那篇」并改本表的可达码，那是另一个裁决。
- **一次删除是两个主体的两次写，顺序是硬的：先落墓碑，再冻作业。** 反过来排在**提交后的终态上看不出
  区别**，只在抛出那一刻看得见——墓碑没落而作业已被判死，等于把一篇还活着的文档的链路掐了，而作业行
  进了终态不可回退（`uq_ingest_job_tenant_dedupe_key` 是永久的，重传同一文件会命中那条死行）。
- **冻结只覆盖 pending，且按 kind 白名单点名。** `discard_pending` 是第四枚终态通道，也是唯一一枚
  **调用方不是 worker** 的通道；它落 `rejected` 而**不用 `canceled`**（那一档全仓零写者、零读者、
  零成文语义）。白名单是 PARSE / CHUNK / EMBED / INDEX / ACL_RECOMPUTE 五员，**刻意不是 `JobKind`
  全集**：新增 kind 要过这条清单的 review，配一条守卫用例（全集减白名单恰为 `{REINDEX_ALL}`）。
  判据键是 `document_id` 而不是 `version_id`——`ACL_RECOMPUTE` 行的 `version_id` 恒 `NULL`，
  按版本过滤恰好漏掉软删最该清的那一族。
- **正在 running 那一跳不强写终态**（它的持有者还在写 MySQL，强写会丢掉那次真实结果）。running 的一半
  由 worker 侧接住：PARSE / CHUNK / EMBED / INDEX **四跳入口**各读一次 `document.deleted_at`，
  有墓碑就抛 `job_document_deleted`（409 且**带永久标记**），走 runner 既有永久通道，第一轮就落
  `rejected` 且一颗 embedding 都不烧。**第五格 ACL_RECOMPUTE 只有 pending 那一半**——它 running 时
  撞上墓碑，接住它的是 materialize 那句 `deleted_at IS NULL`（409，不带永久标记）⇒ 重放到上限落
  `failed` 而不是 `rejected`。结果仍是 fail-closed，代价多烧三轮；这是已认的代价，不是漏接。
- **幂等重放零冻结**：`already_applied=true` 那一支**根本不去扫作业**，所以 `jobs_rejected` 恒为 `0`。
  第二次删除不得把别人刚排出去的 pending 行判掉——那是「幂等」与「每次都扫一遍」的分界。
- **删除的生效射程只在引用层。** 软删后这篇立刻引不出、答不出（`retrieval/citations_rows.live_titles`
  带 `deleted_at IS NULL`，而 `/v1/search` 的命中一律过 `load_citations`），**但 Milvus 里的行仍在、
  `DocumentVersion.is_active` 也没翻**，`document_acl` 投影一行不动（它是派生值，手删等于把投影当
  真相源改）。`current_version_id` 与版本状态列**保留原值**——那是日后恢复的前提，所以下场是
  「对外不可见但状态字段没被洗掉」。索引清理、恢复、物理删除属回收站那一轮。

因为「命中已软删」回 200 而详情把同一事实回 404，本端点是全仓**第一处**「同一租户内可分辨某个 id
曾经存在」的通路。它是认下的代价而不是漏掉的检查，三道限定缺一不可：判据只在 `kb_admin` /
`super_admin` 后面（闸先跑，403 不进读）；回的是调用方自己填的 `document_id`，一个坐标都不新增；
「已软删文档的清单」本来就是回收站那一轮要给同一批角色的正式能力，这条缝比它窄。

可能的失败：

| 状态码 | code | 触发条件 |
| --- | --- | --- |
| `401` | `unauthorized` | `IDENTITY_SOURCE=disabled`（默认），或 `trusted_headers` 档缺两个身份头之一 |
| `401` | `session_expired` | `IDENTITY_SOURCE=session` 而未带 / 已过期 / 已撤销 `kb_session` cookie（三者同句） |
| `403` | `permission_denied` | 两族话术**不合并**：身份层两句（三档一句 `用户不存在或不属于当前租户`，停权与脏 `status` 另有一句），角色闸一句（`该用户无权删除文档`——查无此人 / 角色不够 / 库里 `user.role` 读不懂，三者在闸内同句） |
| `404` | `not_found` | 文档不存在 / 属别的租户（**两者同句**）。**已软删不在这一档**——它回 200 + `already_applied=true`，与详情把三者并成一句刻意相反 |
| `409` | `conflict` | 落墓碑的 UPDATE 之后回读不到值。结构上不可达（外键 RESTRICT + 本事务持文档行锁），到场即「这一篇没删成」——要的是证据，不让端点回 200 说「已删」 |
| `422` | `validation_failed` | `document_id` 非正 / 非十进制 / 超 BIGINT |
| `500` | `internal_error` | 未知异常 |

**零提交点**：本端点全程只 flush，提交点在 `core/db_sync.get_session`（`tests/test_app.py` 的
`_COMMIT_QUOTA` 按 AST 数数量，`api/documents.py` 的配额是 0）。墓碑与那批作业的 `finished_at`
是**同一时刻**——时钟由端点读一次注入，服务层不自己取（两处各取一次会让「删除那一刻」在账目上变成两个时刻）。

### GET /v1/documents/{document_id}

读回一篇文档的主档与现役版进展。`POST /v1/documents` 回执交出的 `data.document_id`，
此前在全仓**没有任何读者**——2026-12-14 步 AA 兑现的就是这个坐标的读端。

- 身份：需要（`x-tenant-id` + `x-user-id`）
- 成功状态码：`200`

```bash
curl -si localhost:8000/v1/documents/12 -H 'x-tenant-id: 1' -H 'x-user-id: 9'
```

`data` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `document_id` | int | 回显路径里那个坐标。轮询者本来就有它，带上只为让一条日志能脱离请求上下文被归因 |
| `kb_id` | int | 所属知识库 |
| `title` | string | 展示标题（上传时取自文件名，可改属后续轮） |
| `file_name` | string \| null | 原件文件名；手工创建的文档没有原件，为 `null` 的形状属后续轮 |
| `mime_type` | string \| null | 探测出的 MIME（声明值只作探测证据，不入库） |
| `size_bytes` | int \| null | 原件字节数 |
| `file_sha256` | string \| null | 原件摘要。已由上传回执对外，这里带上不新增暴露面 |
| `source` | string | `upload` / `manual`（后者今天零写者——手工创建文档的写端属后续轮）。曾有第三档 `robot`，2026-12-15 随三家 IM 与机器人入口整族作废，由 `0006_im_layer_removed` 同时从枚举与列定义里摘掉；它在声明序的**末尾**，所以摘它不动任何存活取值的序号，已落库的行仍读对（`SessionChannel.ROBOT` 在中间，答案相反，判据见 `db/models/enums.py`）|
| `acl_level` | string | `private` / `department` / `public`；今天恒 `department`——改档位的写端属后续轮 |
| `status` | string \| null | **现役版**的进展：`pending` / `parsing` / `indexing` / `ready` / `failed` / `stale`。词汇表与上传回执的 `status` **同一套**（`VersionStatus`，不是 `DocumentStatus`）；`pending` 是列默认值，受理通路直接写 `parsing` |
| `version_no` | int \| null | 现役版版本号 |
| `current_version_id` | int \| null | 现役版坐标 |
| `created_at` | string | 文档创建时刻 |
| `updated_at` | string | 文档主档最后写入时刻 |

两个时间列是 **naive UTC** 的 ISO 串，**不带 `Z` 也不带 `+00:00`**——与作业进度那一发逐字同判据，
出处写在它的表下面。

五条只在读侧成立的口径：

- **可见性只到租户边界，不加角色闸、不判 owner。** 与 `GET /v1/jobs/{job_id}` 一致：读完详情
  什么也做不了，而「自己刚上传的那篇长什么样」正是上传者最需要的读。删除端点（写侧）设角色闸——
  「读端不设、写端设」这条不对称是判定，不是没来得及统一。per-owner 收窄属后续轮。
- **进展三列同生同灭，判版看指针不看 `MAX(version_no)`。** `status` / `version_no` /
  `current_version_id` 取自 `current_version_id` 指针指向的那一版，而该指针的唯一写者是激活环节
  ——**激活之前恒为三个 `null`**，这不是缺数据而是「还没有任何一版对外生效」的形状。新版已落行
  但尚未激活时，这里读的仍是旧现役版；「走到哪一档」要逐作业看，走 `GET /v1/jobs/{job_id}`。
- **读不到一律 404 且三种下场逐字同句**「文档不存在」：不存在 / 属别的租户 / 已软删。分开报就把
  这一枚做成了一台文档 id 枚举机。身份层的 403 那句与它**不合并**。坐标越界或非整数经 HTTP
  走 `422`（路径形状的闸在 pydantic 那层先跑），服务层还有一道同形自查为绕开 pydantic 的直调方
  活着（404 且不触库）——两侧各挡一次、不互相顶替。
- **`Document.status` 与对象存储坐标都不在这份契约上。** 前者今天零写者，渲染出去等于对外承诺
  一个没人维护的值；`object_key` / `external_ref` / `last_indexed_at` / `deleted_at` 各有归属轮次
  （原件坐标自 2026-12-14 起不进任何响应体；导入批次与重建属后续轮；软删列在 404 判据之后恒
  `null`，没有信息量）。作业的进展与失败原因也不嵌进详情——`ingest_job` 从 HTTP 只有一枚读端。
- **这一发不给 `document` 那一行加行锁。** 与进度读端同一条理由，且在这里更常规：读端点的并发面
  比 worker 大，读一篇文档不该把它的激活、物化、重算排在一次慢轮询后面。

可能的失败：

| 状态码 | code | 触发条件 |
| --- | --- | --- |
| `401` | `unauthorized` | `IDENTITY_SOURCE=disabled`（默认），或 `trusted_headers` 档缺两个身份头之一 |
| `401` | `session_expired` | `IDENTITY_SOURCE=session` 而未带 / 已过期 / 已撤销 `kb_session` cookie（三者同句） |
| `403` | `permission_denied` | 身份层两句（不存在 / 跨租户 / 已软删 同句；停权与脏 `status` 同句），各族内部逐字相同，见错误码表 `permission_denied` 行 |
| `404` | `not_found` | 文档不存在 / 跨租户 / 已软删，**三者同句** |
| `409` | `conflict` | 两种：库里枚举列（`source` / `acl_level` / `document_version.status`）落在成员外，`message` 点名**哪一列**（跨表的列给表限定全名）且不带脏值；或 `current_version_id` 指向的版本行读不到（外键保证结构上不可达，到场即数据坏，不翻成 404） |
| `422` | `validation_failed` | `document_id` 非正 / 非十进制 / 超 BIGINT |
| `500` | `internal_error` | 未知异常 |

### GET /v1/documents/{document_id}/acl

这篇文档当前的**显式授权集**（`acl_grant` 的账面）。2026-12-13 步 Q 落地，是 `acl_grant` 这张表
的第一个读者，也是全仓唯一一处正面回答「谁能看这篇」的端点。

- 身份：需要（`x-tenant-id` + `x-user-id`）
- 成功状态码：`200`（零条授权也是 200 + 空数组）

路径参数 `document_id` 是正整数且不超过 BIGINT，越界一律 422（`src/kb/api/acl.py` 第四节写了
为什么路径上不能复用请求体那个整数形状）。

```bash
curl -si localhost:8000/v1/documents/7/acl -H 'x-tenant-id: 1' -H 'x-user-id: 9'
```

`data` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `grants` | array | 该文档的显式授权，按 `grant_id` **升序**；没有授权就是 `[]` |

每一个元素固定四格：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `grant_id` | int | 撤销要用它。列表**必须**给 id，否则「撤哪一条」只能靠记住上一次响应里的位置 |
| `principal_type` | string | `"user"` / `"department"` / `"label"`（`"everyone"` 存进过这张表，但写端点不允许新建） |
| `principal_ref` | string | 主体标识，**是库里的原样值**（形如 `"7"`）。类型前缀不在这格里——它是 `principal_type` 那一列，两列合起来才等于索引侧那个 `"user:7"` 串。**规范化十进制 id，不是姓名或 slug** |
| `reason` | string \| null | 授权理由。列可空是给历史与导入通路的口子，写端点要求非空 |

三条口径：

- **只有 `kb_admin` / `super_admin` 拿得到**，判据住在 `services/acl/guards.py:require_grant_admin`
  （不是端点里的一行装饰器）。`dept_admin` 的「只改本部门」本轮**不做**——放行它等于把部门管理员
  直接升成全局管理员，那是扩权，且放行时看不出。
- **不加 `FOR UPDATE`**。`get_session` 在响应之后才提交，读端点若持文档主行的排他锁，一次慢客户端
  GET 就能把整轮权限重算挡在门外。因此这个列表读到的可能是**几百毫秒前**的账面；要精确值请在撤销
  后重读，`document_acl`（生效集）由 `ACL_RECOMPUTE` 作业对齐，不是这一发同步的。
- **一行 `principal_type` 读不懂 ⇒ 整列 409 `conflict`，不是跳过那一条**。跳过会给管理员一份看起来
  完整的账面，他照着删完还以为收干净了，而脏行仍在表里继续参与物化。`message` 给出那行的
  `grant_id`，处置就是拿它调 `DELETE /v1/documents/{document_id}/acl/{grant_id}`——**闭环在 HTTP 面
  做得动**，靠的是下面那条相反的方向。写侧方向**刻意相反**：加/撤都不读那一列，所以脏行也撤得掉
  （否则一条脏授权永远撤不掉）。这是同一族判据在两个读者面前的两种说法，与 worker 侧那句
  「先修数据」不冲突：那里的读者没有 DELETE 可用。

可能的失败：

| 状态码 | code | 触发条件 |
| --- | --- | --- |
| `401` | `unauthorized` | `IDENTITY_SOURCE=disabled`（默认），或 `trusted_headers` 档缺两个身份头之一 |
| `401` | `session_expired` | `IDENTITY_SOURCE=session` 而未带 / 已过期 / 已撤销 `kb_session` cookie（三者同句） |
| `403` | `permission_denied` | 角色不够（或库里 `user.role` 的值读不懂）。闸内三种 reason 逐字同句「该用户无权修改文档授权」，角色分布因此不可枚举；**与身份层两句都不同**（那是「用户不存在或不属于当前租户」与「该用户已离职或停用，主体集合为空」），且身份层排在前面 |
| `404` | `not_found` | `document_id` 不存在 / 属别的租户 / 已软删，三者同句 |
| `409` | `conflict` | 库里某一行的 `principal_type` 落在枚举成员外。**整列 409，不是跳过那一条**；`message` 点名是哪一条的 `grant_id`（脏值只进 `detail`），拿到它就照那句调 `DELETE` 撤掉 |
| `422` | `validation_failed` | `document_id` 非正 / 非十进制 / 超 BIGINT |
| `500` | `internal_error` | 未知异常 |

### POST /v1/documents/{document_id}/acl

给一篇文档加一条显式授权，并在**同一事务**里排一次 `ACL_RECOMPUTE`。这是 `acl_grant` 的第一个
生产写者——在那之前 `GRANT_ADDED` 这一档在重算计划表里有位置、零生产者。

- 身份：需要（`x-tenant-id` + `x-user-id`）
- 成功状态码：`200`（四种 `result` 同为 200，见下）

JSON 请求体，三个字段都必填：

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `principal_type` | 是 | `"user"` / `"department"` / `"label"`。认不出的串 → 422；`"everyone"` 是**合法枚举值但本端点不写**（归可见性档位管）→ 422 |
| `principal_id` | 是 | 那个人 / 那个部门 / 那个标签的库内 id，**严格正整数**（`true` 与 `"7"` 一律 422，不折算） |
| `reason` | 是 | 1 到 255 个字符。上界与 `acl_grant.reason` 的列宽同一个常量，两道闸（pydantic 与服务层）共读它 |

**请求体里没有操作人字段**。`acl_grant.created_by` 取身份头解析出来的那个人——能被客户端指定的
归属字段等于伪造审计主体，且事后不可追。

```bash
curl -si -X POST localhost:8000/v1/documents/7/acl \
  -H 'x-tenant-id: 1' -H 'x-user-id: 9' -H 'content-type: application/json' \
  -d '{"principal_type":"user","principal_id":42,"reason":"项目协作，2026Q1"}'
```

`data` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `result` | string | `"created"` / `"already"`。说的是 **grant 行的前态** |
| `grant_id` | int \| null | 那一行的 id。`already` 时是**既有**那行的 id，不是新写的 |
| `job_id` | int \| null | 同事务排出的 `ACL_RECOMPUTE` 作业 id；`already` 恒为 `null` |

四条口径：

- **`result` 与 `job_id` 不是一回事，别拿后者推前者**。`dispatch_acl_change` 对「新插一条作业」与
  「幂等命中既有那条」不给区分（`src/kb/workers/dispatch.py` 自陈），所以 `created` + 一个早就存在的
  `job_id` 是正常形状。反过来 `already` 恒 `job_id=null`——零写入就不排作业。
- **重复授权不是错误**。同 `(document_id, principal_type, principal_ref)` 再发一次 → 200 +
  `already`，不新建行、不重排作业。幂等键的批次段用可复算的 `grant:{grant_id}` 而不是 uuid，
  理由与受理侧 `intake:{version_id}` 同一条（uuid 会让重放多排一个作业）。
- **200 只代表 grant 行落住了，不代表索引已经改**。生效集 `document_acl` 与向量库的主体列由
  worker 领走那条作业之后才对齐，窗口内旧可见性照旧。要等到哪一刻，本端点不提供——
  作业状态没有对外读端。
- **成功码恒 200，编码进 201 会让每个客户端多写一个分支**；要分支的事实（「这次真写了行没有」）
  住在 `result` 里，与 `POST /v1/documents` 的 `deduped` 同一族取舍。

可能的失败：

| 状态码 | code | 触发条件 |
| --- | --- | --- |
| `401` | `unauthorized` | `IDENTITY_SOURCE=disabled`（默认），或 `trusted_headers` 档缺两个身份头之一 |
| `401` | `session_expired` | `IDENTITY_SOURCE=session` 而未带 / 已过期 / 已撤销 `kb_session` cookie（三者同句） |
| `403` | `permission_denied` | 角色不是 `kb_admin` / `super_admin`，或库里 `user.role` 的值读不懂。两档同句，判据与「为什么不与身份层那两句合并」见「统一响应信封」的 `permission_denied` 行 |
| `404` | `not_found` | `document_id` 不存在 / 跨租户 / 已软删，三者同句 |
| `422` | `validation_failed` | 三个字段任一形状不合（含 `everyone`、`principal_id` 为布尔或字符串、`reason` 空/超 255、`document_id` 越界） |
| `422` | `validation_failed` | **主体行不存在**：`principal_id` 指的是本租户里没有的用户/部门/标签。与上一条同码同句族但**成因不同**——那是「这次填的坐标不对」，客户端改参数即可，所以不是 409 |
| `500` | `internal_error` | 未知异常 |

**不做 label 的「至少一人持有」检查**：标签是先建后打标的（打标是异步的），硬拒会挡掉正常顺序。
代价是一条暂时无人持有的授权会看起来成功而暂时无效，已记进 `.claude/rules/acl.md` 的未收口项。

### DELETE /v1/documents/{document_id}/acl/{grant_id}

撤一条显式授权，并在**同一事务**里排一次 `ACL_RECOMPUTE`。

- 身份：需要（`x-tenant-id` + `x-user-id`）
- 成功状态码：`200`（撤掉与本来就没有同为 200）

```bash
curl -si -X DELETE localhost:8000/v1/documents/7/acl/3 \
  -H 'x-tenant-id: 1' -H 'x-user-id: 9'
```

`data` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `result` | string | `"revoked"` / `"absent"` |
| `grant_id` | int \| null | 被撤掉那行的 id；`absent` 时为 `null` |
| `job_id` | int \| null | 同事务排出的 `ACL_RECOMPUTE` 作业 id；`absent` 恒为 `null` |

三条口径：

- **撤不存在的行是 200 + `absent`，不是 404**。幂等是这里的主要用途：一次网络重试、跑第二遍的收权
  脚本、一次重放的名册变更（2026-12-15 之前这里写的是「通讯录回调重放」，回调一族已作废，
  而幂等要挡的形状没变），都不该逼调用方专门接一个错误分支。404 只留给「这个坐标根本不属于你」，
  即 `document_id` 那一级。
- **`grant_id` 属于另一篇文档时同样回 `absent`**（删除谓词带 `document_id`），不回 404——否则
  「别人文档的 grant id」成为一个可探测的差值。
- **不提供「按主体撤」**。同一主体可经多条路径授权到同一篇文档上（导入打的标签、后台单开的一条），
  按主体撤要么撤错要么撤多条。管理员先 GET 看账面，再按 `grant_id` 撤。
- 撤完**生效集不会立刻变**（同上，等 worker 领作业）。`acl_grant` 是真相、`document_acl` 是投影，
  所以「撤销授权」在这套口径下**只有一个含义**：删 `acl_grant` 行。绕过本端点直写 `document_acl`
  的那一行，下一轮重算会收掉。

可能的失败：

| 状态码 | code | 触发条件 |
| --- | --- | --- |
| `401` | `unauthorized` | `IDENTITY_SOURCE=disabled`（默认），或 `trusted_headers` 档缺两个身份头之一 |
| `401` | `session_expired` | `IDENTITY_SOURCE=session` 而未带 / 已过期 / 已撤销 `kb_session` cookie（三者同句） |
| `403` | `permission_denied` | 角色不够，或库里 `user.role` 的值读不懂（同 `POST`，两档同句） |
| `404` | `not_found` | `document_id` 不存在 / 跨租户 / 已软删 |
| `422` | `validation_failed` | `document_id` 或 `grant_id` 非正 / 非十进制 / 超 BIGINT |
| `500` | `internal_error` | 未知异常 |

### GET /v1/jobs/{job_id}

读一条入库作业的进度。`POST /v1/documents` 回执里的 `data.job_id`、两枚授权端点排出的
`ACL_RECOMPUTE` 的 `job_id`，从这里读回来——2026-12-14 步 W 之前，那两个坐标在全仓**没有任何读者**。

- 身份：需要（`x-tenant-id` + `x-user-id`）
- 成功状态码：`200`

```bash
curl -si localhost:8000/v1/jobs/36 -H 'x-tenant-id: 1' -H 'x-user-id: 9'
```

`data` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `job_id` | int | 回显路径里那个坐标。轮询者本来就有它，带上只为让一条日志能脱离请求上下文被归因 |
| `kind` | string | 作业类型的**落库值**：`parse` / `chunk` / `embed` / `index` / `acl_recompute` / `reindex_all` |
| `status` | string | `pending` / `running` / `succeeded` / `failed` / `canceled` / `rejected`（`canceled` 今天零生产者） |
| `attempts` | int | 已被领取的次数；与下一列一起读才知道「烧到几次判死」 |
| `max_attempts` | int | 重试上限。耗尽落 `failed`，**不**落 `rejected`——后者是「重试不会改变结果」 |
| `run_after` | string \| null | 退避到几点之前不可领。`null` 是「立刻可跑」的形状，不是缺列 |
| `finished_at` | string \| null | 落终态的时刻；未终态恒为 `null` |
| `document_id` | int \| null | 作业所属文档。没有文档坐标的作业（`reindex_all`）为 `null` |
| `version_id` | int \| null | 作业所属的文档版本；同上 |
| `request_id` | string \| null | 排出这一条作业的请求 id（0010 起的列），与响应头 `x-request-id`、审计轨迹同源。**`null` 是合法值不是缺列**：0010 之前的历史行与没有请求上下文的通路都是空的 |

两个时间列是 **naive UTC** 的 ISO 串，**不带 `Z` 也不带 `+00:00`**——库里存的就是裸值
（`db/models/common.py` 的 `UTCDateTime`）。调用方按 UTC 解释即可；我方在这里补时区等于凭空造一个
库里没有的事实。

五条只在读侧成立的口径：

- **十个键里没有 `last_error`，「为什么失败」不在这份契约上。** 那一列的逐字形状是
  「异常类名: 消息 detail={…}」，里面**折进了对象存储坐标**（桶名与对象键）——那正是 2026-12-14
  从错误响应里摘掉的东西，没有理由从另一扇门放回来；且它**不含**可分支的 `AppError.code`，外发只给
  得出内部结构、给不出信息。它的读者是运维（日志与 `ingest_job` 表）。**0010 起处置分两段**：
  「找回这一条链在哪发请求上」不再需要 grep——那一格由下面第五条口径接走；而「找回原因」今天
  仍只能 grep 日志，因为 **worker 运行期的留痕不落 `audit_log`**（`AuditLog(...)` 的构造点只有
  `services/auth/audit.py` 与 `services/agent/ledger.py` 两族）。所以「作业为什么判死」在本端点上
  只能问到 `status="rejected"` 为止——**这是范围不是遗漏**，要让调用方按原因分支得先给留痕补一个码
  （规矩 10 那一族），另属一轮。
  同理不外发的还有 `payload`（`batch` / `expected_chunks` 这类内部键名）与 `dedupe_key`
  （幂等键，`parse:36:a1` 形状）——把后者吐出去等于把「键怎么拼」升级成对外契约。
- **不加角色闸，与三枚授权端点刻意相反。** 那三枚正面回答「谁能看这篇」，是裁决结果，必须管理员
  视图；这一枚回答「我排的那条作业走到哪儿了」，而**排队的人正是普通上传者**（`POST /v1/documents`
  不因你是管理员才受理）。给它加角色闸等于让最需要的读者拿不到最需要的那句话，端点用途当场作废。
  这里的边界是租户隔离 + 软删隐身；per-owner（只有上传者读得到自己那篇）**不在文档读端那一轮**——
  步 AA / 步 AB 落详情与列表时同一取舍已裁过（见上面两枚小节），收窄属后续轮。
- **读不到一律 404 且四种下场逐字同句**：作业不存在 / 属别的租户 / 所属文档已软删 / 坐标越界或非
  整数。分开报就把这一枚做成了一台 id 枚举机——它外发 `document_id`，而全仓此前没有任何通路能把
  一个整数翻成本租户的文档坐标。**所属文档已软删**这一支单独交代：外键是 `SET NULL`，删文档不删
  作业，所以那一行还在库里；回 200 等于让调用方继续等一个永不落地的终态——它仍走同一句 404，
  隐身而不是另起话术（判据 `services/ingest/progress.py` 模块口径四）。身份层那两句（403，
  见错误码表 `permission_denied` 行）与这句**不合并**：那是身份，这是坐标，运维据此分得清该查装配
  还是该查数据。
- **这一发不给 `ingest_job` 那一行加行锁。** `get_session` 在响应之后才提交，读端点若持住那一行，
  锁的持有期等于整个响应期；而结算侧对同一行走的是**阻塞**的 `FOR UPDATE`（领取侧才是
  `SKIP LOCKED`）。于是一次慢客户端的轮询就能挡住 worker 给这条作业落终态——进度读端把自己读成
  队列的瓶颈。它要的答案是「刚才那一阵它走到哪儿」，不是「与结算逐字节一致」。
- **`request_id` 外发，而它是这张表上唯一外发的关联键**（0010 起）。它与上面那三列的差别是**类别**
  上的：`payload` / `dedupe_key` 记「我方怎么拼的键」，`last_error` 记「我方内部长什么样」，而它记
  「哪一发请求」——**那枚串本来就在响应头 `x-request-id` 里回给过调用方**，外发它新增的不是信息而是
  一条**反向往**的通路（拿作业行里的 id 去查审计轨迹）。那条不受影响：`GET /v1/audit/requests/{request_id}`
  的角色闸调在服务层第一句，把 id 交给没有审计读权的人得到的仍是一句 403。同租户内「别人那发的 id」
  因此**可知而不可用**——不可推导、不可枚举，这正是它适合当关联键而 `dedupe_key` 不适合的原因。
  **`null` 照回 `null` 而不是空串**：并成一格就再也分不清历史行与 0010 之后漏接的那一发（规矩 10）。

可能的失败：

| 状态码 | code | 触发条件 |
| --- | --- | --- |
| `401` | `unauthorized` | `IDENTITY_SOURCE=disabled`（默认），或 `trusted_headers` 档缺两个身份头之一 |
| `401` | `session_expired` | `IDENTITY_SOURCE=session` 而未带 / 已过期 / 已撤销 `kb_session` cookie（三者同句） |
| `403` | `permission_denied` | 身份层两句（不存在 / 跨租户 / 已软删 同句；停权与脏 `status` 同句），各族内部逐字相同，见错误码表 `permission_denied` 行 |
| `404` | `not_found` | 作业不存在 / 跨租户 / 所属文档已软删 / 坐标越界或非整数，**四者同句** |
| `409` | `conflict` | 库里 `ingest_job.kind` 或 `status` 落在枚举成员外。`message` 点名是**哪一列**并带 `job_id`，不带脏值（脏值只进日志）——原样回显那个串更坏：调用方分支不进任何一支而端点仍回 200，假装契约没变 |
| `422` | `validation_failed` | `job_id` 非正 / 非十进制 / 超 BIGINT |
| `500` | `internal_error` | 未知异常 |

### GET /v1/knowledge-bases

按租户平铺列出**现役**知识库（`deleted_at IS NULL`），归档的也在其中。2026-12-17 步 A 落地，是
`knowledge_base` 在全仓 HTTP 面的**第一枚读端**——此前那张表在界面上无处可选，而「选库」是检索与
问答的前置（`POST /v1/search` 的 `kb_id` 收窄、`POST /v1/documents` 的 `kb_id` 都吃这个坐标）。

- 身份：需要（`x-tenant-id` + `x-user-id`）
- 成功状态码：`200`（空页仍是 200 + `knowledge_bases: []`——「这个租户还没建库」不是「这一页读不到」）

```bash
curl -si 'localhost:8000/v1/knowledge-bases?page_size=100' -H 'x-tenant-id: 1' -H 'x-user-id: 9'
```

查询参数（两个都可省，越界一律 422 不夹取）：

| 参数 | 类型 | 默认 | 边界与语义 |
| --- | --- | --- | --- |
| `page_size` | int | `100` | `1..500`（`api/knowledge_bases.py` 的 `_PAGE_SIZE_DEFAULT` / `_PAGE_SIZE_MAX`，与部门、用户列表同一对，比文档列表那一对 20/100 宽——一个租户的库是几枚到几十枚，界面上的选库下拉要一眼看全；文档是几万）。下界承重同 `GET /v1/documents`：`page_size=0` 若放行，「多取一行」会给出**空数组配 `has_more=true`**，游标停住且零报错 |
| `after_id` | int \| 省略 | 省略（第一页） | `1..BIGINT` 的**排他**游标：只回 `id > after_id` 的行。方向与 `GET /v1/departments` 同为升序，**与文档列表那族 `before_id`/DESC 逐字相反**——库没有「最新建的排前面」这条产品语义，选 DESC 只会让「第 2 页」依赖第 1 页读完之后又建了几个库 |

`data` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `knowledge_bases` | array | 本页知识库元素，按 `id` **升序**。空页是 `[]`，不是缺键 |

每行固定四列，全部是 `knowledge_base` 表自己的列（**元素内部没有机器闸**——字段表对拍只比 `data`
顶层键集，与部门列表同一处结构性盲区，逐列清单以本表为准）：

| 元素字段 | 类型 | 说明 |
| --- | --- | --- |
| `knowledge_base_id` | int | 库行 id，也是游标坐标，同时是 `POST /v1/documents` 的 `kb_id` |
| `name` | string | 库名，存的是 strip 之后的串。界面上显示的是它，**不是 `slug`** |
| `slug` | string | 租户内标识。**纯中文库名会长成 `kb-<12 位十六进制>`**（派生规则见 `### POST /v1/knowledge-bases`）——所以列表必须带 `name`，只回标识等于给用户看一串摘要 |
| `status` | string | `active` / `archived`。它在列表行里而不是只在详情里，是硬的：`PUT /v1/knowledge-bases/{kb_id}` 是唯一能把状态改回来的通路，而它按 id 找那一行——列表看不见归档库就等于界面上点不到它，归档成单向门、只能靠 SQL 打开 |

**行里没有 `description`**：那一列 1000 字，列表拿它是「一屏几十行乘以 1000 字」的载荷，而列表与
下拉都只显示名字。描述在详情里交——与「成员关系明细不随用户列表出」同一条分界。

`meta` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `has_more` | bool | 由**多取一行**判出（`LIMIT page_size + 1`），不做第二遍聚合 |
| `next_after_id` | int \| null | 下一页游标。**空页 ⇒ `null`；末页也给数**——照游标再发一发拿到的是空页而不是错误 |

三条只在读侧成立的口径：

- **不设角色闸**，与三枚名册读端、文档列表 / 详情、作业进度同一裁决：读端可见性 = 租户边界。
  代价点名——**任何登录用户都能列出本租户全部知识库的名字、标识与状态**。这是自建知识库的产品意图
  （看不见库就选不了库），不是漏设闸；日后收紧改的是 `services/knowledge_bases/reads.py` 口径一那句
  裁决加本节，**不许在端点里静默加一行**。它与写侧那句「闸排在任何库读之前」是同一件事的两面：
  不设闸的读端把列表交出去，设闸的写端因此必须把闸排在探测之前，否则「这个 id 在不在」成了第二份读端。
- **本包不写墓碑列**：`knowledge_base.deleted_at` 今天在全仓零写者（判据与它的自污染分解写在
  `services/knowledge_bases/reads.py` 口径二），所以谓词 `deleted_at IS NULL` 今天恒真。它与
  `department.deleted_at` 一样，是「读侧谓词先就位、写端还没有」的形状；全仓现役的软删写端只有
  `services/documents/removal.py` 一族。
- **`status` 走窄列 + `cast(..., String())`（规矩 11），且读到脏值时原样交出去**，不像
  `services/acl/guards.py` 的判定读那样 fail-closed 换 403。两种坏法不同因此不合并：判定读遇到脏值
  必须停下（不能凭一个读不懂的角色放行），回显读遇到脏值该让运维看见自己塞进去的是什么——而
  「把那一行改回 `active`」的通路恰恰是本节的详情加下一节的 `PUT`，加载不了实体就修不了数据。

可能的失败：

| 状态码 | code | 触发条件 |
| --- | --- | --- |
| `401` | `unauthorized` | `IDENTITY_SOURCE=disabled`（默认），或 `trusted_headers` 档缺两个身份头之一 |
| `401` | `session_expired` | `IDENTITY_SOURCE=session` 而未带 / 已过期 / 已撤销 `kb_session` cookie（三者同句） |
| `403` | `permission_denied` | 身份层两句（不存在 / 跨租户 / 已软删 同句；停权与脏 `status` 同句），各族内部逐字相同，见错误码表 `permission_denied` 行 |
| `422` | `validation_failed` | 两个查询参数任一越界或非整数（`page_size=0` / `page_size=501` / `after_id=0` / 非十进制串 / 超 BIGINT）。带 `meta.problems`，不回显提交值 |
| `500` | `internal_error` | 未知异常 |

这一发**没有 404**（列表不吃坐标），也**没有 409**：`GET /v1/jobs/{job_id}` 那一发遇到枚举脏值是
**整列 409**，本族刻意反过来（脏值原样交出）——判定读与回显读是两种坏法，不共用一个下场。
服务层那一侧另有自己的判据，且形状不同：`page_size < 1` 与非整数的 `after_id` 抛裸 `ValueError`
（⇒ 500 而不是 422，那是给 CLI 与运维脚本的下游闸），越界的整数则是**夹取**——下溢照发
（`after_id <= 0` 匹配全部，等价首页），上溢夹到 `id` 的取值上界，让下场是「翻到头」而不是绑定参数期
溢出。HTTP 侧 pydantic 排在它前面，所以这条分支从本端点今天不可达。

### POST /v1/knowledge-bases

建一个知识库。2026-12-17 步 A 落地，是 `knowledge_base` 表在全仓的**第一个生产写者**——此前那张表
的行只能来自测试夹具或手写的 SQL：`src/` 里唯一的构造点命中是模型自己的类声明（判据
`git grep -n "KnowledgeBase(" HEAD -- src/kb` → 1 行）。写侧七条口径的 canonical 在
`services/knowledge_bases/writes.py` 模块头，包头的两条读数口径（含 `tools/` 那一处误标的更正）在
`services/knowledge_bases/__init__.py`。

- 身份：需要（`x-tenant-id` + `x-user-id`），且要 `kb_admin` / `super_admin`
- 成功状态码：`200`。同标识同名重放也是 200，由 `result` 说话；**本模块不出现 201**——建档与重放
  共用一个码，「这次有没有落下新行」在 `data` 里而不在状态码里

```bash
curl -si -X POST localhost:8000/v1/knowledge-bases \
  -H 'x-tenant-id: 1' -H 'x-user-id: 9' -H 'content-type: application/json' \
  -d '{"name":"人力资源制度"}'
```

请求体字段：

| 字段 | 类型 | 默认 | 语义 |
| --- | --- | --- | --- |
| `name` | string | 必填 | 1..200 字（`KB_NAME_MAX_LENGTH`，按码点计——MySQL 的 `VARCHAR(200)` 在 utf8mb4 下数的也是字符）。入库的是 **strip 之后**的串：两侧空白在界面上看不出来，却会让「研发库」与「研发库␣」派生出同一个 `slug`，那时撞键判的是 `slug_taken`（name 不等）而不是重放，客户端会撞进一句它改不了的 409 |
| `slug` | string \| null | `null`（由 `name` 派生） | 显式填时必须**已经是规范形状**：小写 ASCII 字母数字加 `-`，`-` 只出现在字母数字之间、不重复、不在首尾，≤128 字，且至少含一个字母或数字。**不做悄悄改写**（`HR-2024` 不会被存成 `hr-2024`）：那一列上的唯一键在 `utf8mb4_0900_ai_ci` 下本来就把两种写法当同一个，「悄悄改写」与「撞号」之间没有第三条路，而报错话术里给允许的形状，让人一次改对 |
| `description` | string \| null | `null` | ≤1000 字。strip 后为空收成 `null`——`""` 与 `"   "` 都是「没有描述」，不留空串档（那一列不进任何谓词，所以不必学 `chunk.chunking_config_sha256` 那类反例） |

`data` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `result` | string | `created`（真建了一行）/ `already`（同标识同名已在，零写入） |
| `knowledge_base_id` | int | 新建或已存在那一行的 id。**两支都回真坐标**——`already` 回的是库里那个 id，不是请求里能算出来的东西；下一步就是拿它去 `POST /v1/documents` |
| `name` | string | 库名。`already` 那一支回的是**库里那一行**的名字而非提交值 |
| `slug` | string | 实际占用的标识。请求里没填时这里是派生结果（可能是 `kb-3f2a1c9d8e7f` 这样的摘要串）——这正是「回显请求」会撒的第一个谎 |
| `description` | string \| null | 描述，`null` 表示没有 |
| `status` | string | 新建支恒 `active`。**建档与归档是两个动作两套话术**：本端点不接受 `status`，「建一个已归档的库」没有场景，给它一个入口会让归档不再是显式一步（改档在 `PUT /v1/knowledge-bases/{kb_id}`） |

六格**全部是回读出来的库里现值**而不是请求回显：`already` 那一支里连 `slug` 都是库里躺着的那串
（请求里那串可能大小写不同而折叠成同一个键）。另有一处纯排版约束：`data` 字段： 那一行与表之间
只能留空行、不能插散文——对拍遇到非 `|` 行就停，中间写散文会让它把表读成空表而红。

四条口径：

- **守卫次序是硬的**：角色闸 → 形状（`name` / `description` / `slug`）→ 重放判定 → 才碰写。角色闸排
  第一不是为了省一次查询，是为了**不可枚举**：非管理员拿一个已被占用的 `slug` 必须得到 403 而不是 409，
  否则「这个标识被占了吗」成了一条不需要权限的探针。`slug` 显式与派生两档排在重放判定**之前**——
  派生要吃 strip 后的 `name`，顺序反过来就是拿一个还没判过形状的串去查库。
- **纯中文库名必然落到确定性摘要那一支**（NFKD 分解、去组合记号、小写、非 `[a-z0-9]` 全折成 `-`，
  整串因此为空）。所以那一支不是边角而是主路径之一，且它必须**确定性**：随机后缀会让「重发同一发
  POST」建出第二个库，重放判定从此结构性失效。按 `name` 取 sha256 前 12 位十六进制 ⇒ 同名重投回到
  同一个标识。真撞上那一下不是静默而是 409 `slug_taken`，所以它是**可发现**的坏而不是可积累的坏。
- **撞那条唯一键分两档，绝不合并（规矩 10）**：库里那行的 `name` 与这次 strip 后逐字相同 ⇒ 200 +
  `result="already"`（下一步是「接着往下走」）；`name` 不同 ⇒ 409 `conflict` + `reason=slug_taken`
  （下一步是「改请求重发」）。两档动作不同因此不并格。**`name` 的比较做在 Python 侧而不是 SQL 谓词里**：
  `slug` 两档都是 lowercase-ASCII，所以键上的折叠是 no-op；而 `name` 一定有中文与大小写差异，放进谓词
  就会「SQLite 判 already、真库判 slug_taken」。
- **INSERT 包 `begin_nested()`，撞键后复核再判**。差别来自「数据库挡不挡得住」而不来自风格：
  `knowledge_base` 上**真有** `uq_knowledge_base_tenant_slug`，而那次判定与 INSERT 之间一定有一道缝。
  复核读到的那行同名 ⇒ 并发跑赢，按 `already` 收；异名 ⇒ 409；**一条都没读到 ⇒ 原样上抛换 500**——
  那是没预料到的约束（外键、schema 漂了），粉成幂等成功是规矩 12 的反面。
  **2026-12-19 收窄这一句：「一条都没读到」不止长在「没预料到的约束」那一支上**。复核是**普通读**，
  而 REPEATABLE READ 的读视图冻在本事务第一句**触表**一致读上，唯一键冲突的检查却读最新索引记录、
  不看快照——所以对手那行已经提交时，本发照样撞 1062 而复核读到空，对外就是 **500**
  （现量两档对照在 `tests/test_knowledge_bases_mysql.py::test_the_collision_recheck_runs_against_a_stale_snapshot`，
  登记在当前轮台账「知识库建档那十发的真 MySQL 读数」一节；本步只登记结局，改不改属独立一格）。
  复核那一读**不看
  `deleted_at`**（唯一键本身不看它，闭眼就会「撞了键却说不出撞了谁」），与前面两读故意不同形。
  **回读判定包在同一枚 savepoint 之内**，不是排在它后面：pysqlite 在驱动尚未为写语句真 BEGIN 时
  把 `SAVEPOINT` 当作 `BEGIN`，于是正常退出时那句 `RELEASE` 就是提交，写在后面的 409 会指着一条
  已落库的行说「本次改动未生效」。提交点仍只有 `core/db_sync.py:get_session` 一处，
  机制的 canonical 在 `.claude/rules/acl.md`「文档授权的写侧」，逐档读数在当前轮台账
  「知识库替身级 HTTP 面与 savepoint 边界的读数」一节。

可能的失败：

| 状态码 | code | 触发条件 |
| --- | --- | --- |
| `401` | `unauthorized` | `IDENTITY_SOURCE=disabled`（默认），或 `trusted_headers` 档缺两个身份头之一 |
| `401` | `session_expired` | `IDENTITY_SOURCE=session` 而未带 / 已过期 / 已撤销 `kb_session` cookie（三者同句） |
| `403` | `permission_denied` | 身份层两句（五档，见错误码表 `permission_denied` 行）；或角色闸 `require_knowledge_base_admin` 的三种下场（操作者查无 / 角色不够 / 库里 `role` 的值不认识），**三者在闸内逐字同句**——放行集是 `kb_admin` / `super_admin`。`reason` 的区分只进 `detail` |
| `409` | `conflict` | `(tenant_id, slug)` 已被一个**异名**的库占着（`reason=slug_taken`）。`message` 给出被占用的那个标识本身而**不给占用者的 id**：出路只有一条（换标识），不需要知道那一行是谁——与 `closure_self_row_missing` 那类「坏处在库里、要点名到哪一行」的判定相反 |
| `409` | `conflict` | 另一种 `reason=kb_write_not_applied`：INSERT 之后回读为空。**真数据走不到**（到场即「这一发没落成」，数据坏或被绕过 ORM 物删），要的是证据而不是端点回 200 说「已建好」；形状经注入从 HTTP 面兑现，兑现方是 `tests/test_api_knowledge_bases.py::test_a_vanished_create_is_reported_not_applied`。与 `slug_taken` **不合并**（规矩 10：一个是「键是别人的」，一个是「我方写入没生效」，运维据此分该改请求还是该查 MySQL） |
| `422` | `validation_failed` | **两侧都有**（形状差别见「错误码」那节的 `validation_failed` 行）。pydantic 侧带 `meta.problems`：`name` 非串 / 缺 / 超 200 字；`slug` 非串 / 超 128 字；`description` 非串 / 超 1000 字。服务层侧不带 `meta`：`name` 全空白（`知识库名不能为空白`）；`slug` 空白 / 含大写 / 首尾或连续 `-` / 含非 `[a-z0-9-]` 字符 / 不含字母数字。空白名与空串 `slug` 走的都是后者那一形状——`min_length=1` 数的是字符数，`"   "` 在 pydantic 是合法的 |

`tenant_id` 坏形状在这一支由角色闸的 `positive_id` 翻成 422，在 `GET /v1/knowledge-bases` 由
`require_positive_id` 翻成裸 `ValueError`。**这是既有分层的结果而不是本模块分叉**，与
`### GET /v1/departments` 末段同判：写端要求「闸先于任何谓词说话」，读端没有闸所以只钉装配坐标的形状。

### GET /v1/knowledge-bases/{kb_id}

单库详情，七键。2026-12-17 步 A 落地。**「不存在」「跨租户」「已软删」三档逐字同句 404**
（可枚举性——知识库 id 是可以遍历的），与 `services/ingest/intake.py:_require_writable_kb` 同一句话。

- 身份：需要（`x-tenant-id` + `x-user-id`）
- 成功状态码：`200`

```bash
curl -si localhost:8000/v1/knowledge-bases/1 -H 'x-tenant-id: 1' -H 'x-user-id: 9'
```

`data` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `knowledge_base_id` | int | 库行 id |
| `name` | string | 库名 |
| `slug` | string | 租户内标识。**建后不可改**（`PUT` 的字段表里没有这一格，见下） |
| `description` | string \| null | 描述。列表不给的那一列在这里给 |
| `status` | string | `active` / `archived`。脏值（库里落在枚举成员外）**原样交出**，不换 409——同 `GET /v1/knowledge-bases` 第三条口径 |
| `profile_id` | string \| null | 档位坐标，今天**恒为 `null`** 且这是诚实的：本包不写那一列（`writes.py` 口径六）。它的含义是「回落默认档位」的现状，不是「坏了一格」 |
| `document_count` | int | 现算的聚合，不是列。三条限定读的是「这个数不是它看起来的意思」，见下 |

`document_count` 的三条限定，缺一条就会被读成它不说的意思：

- 只数 `deleted_at IS NULL` 的文档行，**不分文档状态**——它是「这个库里有几篇」，不是「有几篇能被
  搜到」。后者要 join `document_version.is_active`，是另一件事，也是另一个数。
- **不数版本**：一篇重传过的文档算一篇。
- 并发上传下它在两次详情之间会变，那是聚合的本质而不是 bug。正因如此它**只进详情不进列表**——
  列表里一个每行都要现算的计数会把一次浏览变成 N+1 条 `COUNT`。

两条口径：

- **归档的库能读到详情，且这一发必须存在**：界面上要点得到「改回来」，而 `PUT` 按 id 找那一行。
  这与 `POST /v1/documents` 那句「已归档 ⇒ 409 `state_conflict`」是**两个动作**——前者要调用方
  换库、后者要找管理员，所以读端比写端宽（404 与 409 也不互相顶替）。
- **不取 `FOR UPDATE`**：本包没有一处做「读前态 → 算差集 → 写」的算术（名册那两枚锁定读锚的正是
  差集与「还有没有别人」）。规矩 15 那句「锁挡得住别人同时改，挡不住别人已改完」在这一格说明的是
  它**不够**，不是它必要。

可能的失败：

| 状态码 | code | 触发条件 |
| --- | --- | --- |
| `401` | `unauthorized` | `IDENTITY_SOURCE=disabled`（默认），或 `trusted_headers` 档缺两个身份头之一 |
| `401` | `session_expired` | `IDENTITY_SOURCE=session` 而未带 / 已过期 / 已撤销 `kb_session` cookie（三者同句） |
| `403` | `permission_denied` | 身份层两句（不存在 / 跨租户 / 已软删 同句；停权与脏 `status` 同句），见错误码表 `permission_denied` 行。**不设角色闸**，所以这一发不会因「不是管理员」而 403 |
| `404` | `not_found` | 那一行读不到 / 属于别的租户 / 已软删，**三者逐字同句**（「知识库不存在」） |
| `422` | `validation_failed` | `kb_id` 非正 / 非十进制 / 超 BIGINT。带 `meta.problems` |
| `500` | `internal_error` | 未知异常 |

这一发**没有 409**：与 `GET /v1/jobs/{job_id}` 那行的「枚举脏值 ⇒ 整列 409」是刻意相反的两种坏法
（上一节第三条口径）。**归档不走 404 也不走 409**——归档是一个可读的账面状态，不是一个拒绝理由。

### PUT /v1/knowledge-bases/{kb_id}

全量替换一个库的 `name` / `description` / `status` 三格。**碰不到 `slug`，也碰不到归属**
（`owner_id` / `created_by` 不在字段表里）。2026-12-17 步 A 落地，且它是
`KnowledgeBaseStatus.ARCHIVED` 在全仓的**第一个写者**。

- 身份：需要（`x-tenant-id` + `x-user-id`），且要 `kb_admin` / `super_admin`
- 成功状态码：`200`。与账上一字不差也是 200，由 `result` 说话；**本模块不出现 201**

```bash
curl -si -X PUT localhost:8000/v1/knowledge-bases/1 \
  -H 'x-tenant-id: 1' -H 'x-user-id: 9' -H 'content-type: application/json' \
  -d '{"name":"人力资源制度 v2","description":null,"status":"archived"}'
```

请求体字段（**三格全部必填、没有默认值**）：

| 字段 | 类型 | 默认 | 语义 |
| --- | --- | --- | --- |
| `name` | string | 必填 | 判据与 `POST` 那一格逐字相同（1..200 字、strip 后入库） |
| `description` | string \| null | 必填（可传 `null`） | ≤1000 字，strip 后为空收成 `null` |
| `status` | string | 必填 | `active` / `archived` 两档之一。写成 `archived` 是**全仓第一个**把那一档落库的通路。**成员外的值在写入侧 422**（`"archived "` 与 `"ARCHIVED"` 两层都拒，只有 `detail` 形状不同）——写严读宽，方向不能颠倒 |

`data` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `result` | string | `updated`（三格里至少一格真变了）/ `unchanged`（与账上一字不差）。**两档都是 200**，且 `unchanged` 不是「什么都没发生」的失败信号——它就是幂等回执 |
| `knowledge_base_id` | int | 被改那一行的 id，等于路径里的那个（回读真行的 id 而不是把路径参数顶回来，与 POST 同一判据） |
| `name` | string | 库里现在的库名 |
| `slug` | string | 库里现在的标识。**这一格改不动但仍在回执里**：调用方刚发的是一发全量替换，回执不给标识就会让人以为标识被一起换了 |
| `description` | string \| null | 库里现在的描述，`null` 表示没有 |
| `status` | string | `active` / `archived`。**这一格是全仓第一个能把 `KnowledgeBaseStatus.ARCHIVED` 落库的通路**，也是唯一一个改完以后「别的行为跟着变」的格子（另两格只改回显） |

六格与 `POST /v1/knowledge-bases` **同集**，差别只在 `result` 的取值。这里仍整张重抄而不是一句
「同上」打发掉：字段表对拍是**按节**取表的，一节少一格就红，而「少一格」与「那一格从来没约定过」
在响应上同形。

四条口径：

- **三格必填是判据而不是严苛**：`description` 一旦可省略，服务层的默认值就会把「没填」读成「清空」，
  一发只想归档的请求会顺手抹掉 1000 字的描述，而 `updated` / `unchanged` **两档都是 200**——
  那是本模块唯一一处不报错的丢数据。允许 `null` 与要求出现是两件事：显式 `null` 是「我要清空」，
  省略是这次请求不合法（pydantic 直接 422「Field required」）。
- **归档只挡新上传，不收回已入库文档的可见性**。这句必须原样出现在界面的归档确认框里，否则用户读到
  的「归档」是「下线」。机制：`KnowledgeBase.status` 落进 SQL 的读者全仓只有
  `services/ingest/intake.py:_require_writable_kb` 一句 `select(cast(…))`，
  `services/acl/materialize.py` 与 `services/retrieval/**` 一律**不读**它。所以下场是归档一个库之后
  里面的文档仍然搜得到、仍然能问答，只是再也传不进新东西。**这是缺一格而不是裁决**——补它要先判
  「归档是否级联软删文档」，与部门删除那一格同族，属独立一格，登记在 `docs/progress/p8-round1.md`。
- **`unchanged` 判在 Python 侧的三格逐个比较上，不判在「UPDATE 影响了几行」上**（规矩 12：本仓通路上
  MySQL dialect 在连接期硬 OR 进 `CLIENT.FOUND_ROWS`，报的是匹配数，「写回同一个值」那一格上两种
  口径会互相指对方错）。两笔并发 PUT 的下场是后提交者覆盖，那恰是全量替换的语义，所以不取锁；
  前态读到的行被别人改掉时 `updated` / `unchanged` 可能说反，而两档都是 200 且都不改数据。
- **`slug` 不在射程内**。看着像漏了一个字段（`name` 能改为什么 `slug` 不能），实际是判据不同：它是
  `(tenant_id, slug)` 那条唯一键的持有者，改它要连带回答「归档与重命名之间撞了别人的键算谁」。
  端点因此**不接受**这个键——多收一格再丢弃是更坏的形状，它会让调用方以为改成了。

可能的失败：

| 状态码 | code | 触发条件 |
| --- | --- | --- |
| `401` | `unauthorized` | `IDENTITY_SOURCE=disabled`（默认），或 `trusted_headers` 档缺两个身份头之一 |
| `401` | `session_expired` | `IDENTITY_SOURCE=session` 而未带 / 已过期 / 已撤销 `kb_session` cookie（三者同句） |
| `403` | `permission_denied` | 身份层两句（五档，见错误码表 `permission_denied` 行）；或角色闸的三种下场，**三者在闸内逐字同句**——非管理员拿一个不存在的 `kb_id` 得到的是 403 而不是 404，否则「这个库 id 存在吗」成了一条不需要权限的探针 |
| `404` | `not_found` | 那一行读不到 / 跨租户 / 已软删，三者同句。**排在三格形状之后**：「坏 body + 不存在的 id」该报 422，而不是用一次 404 替库回答「有没有那一行」 |
| `409` | `conflict` | `reason=kb_write_not_applied`：UPDATE 之后回读为空。**真数据不可达**（到场即数据坏），形状经注入兑现（`tests/test_api_knowledge_bases.py::test_a_vanished_update_rolls_the_flushed_write_back`，它同时钉「那次 flush 不落库」），`detail.stage` 说明是哪一支写。**这一发没有 `slug_taken`**——`slug` 改不动，所以那条唯一键在这一发上不出场 |
| `422` | `validation_failed` | **两侧都有**。pydantic 侧带 `meta.problems`：三格任一缺失（`Field required`）、`name` 非串 / 超 200 字、`description` 非串 / 超 1000 字、`status` 非串或是对象。服务层侧不带 `meta`：`kb_id` ≤ 0 或超 BIGINT（`guards.positive_id`，路径里的坐标已由 pydantic 挡过一次，这一发是给直调方的下游闸）；`name` 全空白；`status` 落在枚举成员外（那句点名允许值与收到的值） |
| `500` | `internal_error` | 未知异常 |

**这一族四处端点都不做 ACL 作业派发**：建库与改档没有改变任何一篇文档的可见性（`materialize` 今天
也不读 `KnowledgeBase.status`，见上面「归档只挡新上传」那条），与名册写端那一族同判。
**归档是否该级联撤权因此与「归档是否该级联软删」是同一格**，两笔债一起登记在
`docs/progress/p8-round1.md`，不在本文预测。

### GET /v1/mcp/servers

MCP 管理端的列表，回答五问里的三问：**配了哪几台、各自最近一次测到什么、哪行 allowlist 没生效**。
2026-12-22 P8 第三轮 格 22 的 D 格落地，是 `AGENT_MCP_SERVERS` 与 `AGENT_MCP_ALLOWED_TOOLS`
两行配置在全仓 HTTP 面的**第一批读者**——此前那两串只有装配点读（`main.py` 解析一次）与问答那一跳
用（`api/chat.py` 的 `with mcp_turn(...)`），于是「配了而没生效」唯一的症状是模型少了一批工具，
没有人能在不读日志的情况下说出是哪一行写错了。零迁移、零新依赖、零新配置字段、**零新提交点**
（`api/mcp.py` 与 `services/mcp/reads.py` 都不在 `tests/test_app.py::_COMMIT_QUOTA` 表里，
因此配额恒 0——**别补表项**，读端不需要批准）、**零新错误码**（六枚可达码全部复用）。

- 身份：需要（`x-tenant-id` + `x-user-id`），且要 `super_admin`
- 成功状态码：`200`（没配任何 MCP 也是 200 且 `servers` 是 `[]`，见下面口径一）

```bash
curl -si localhost:8000/v1/mcp/servers -H 'x-tenant-id: 1' -H 'x-user-id: 9'
```

`data` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `generated_at` | string | 本次快照的时刻，naive UTC 的 ISO 串，**不带 `Z` 也不带 `+00:00`**（与库里其余时间列同口径）。界面拿它与下面两栏的 `at` 相减算「多久以前测的」，于是那个「多久」由服务端钟决定而不受客户端时钟影响。界面侧只许走 `frontend/src/api/time.ts` 那一根管子 |
| `servers` | array | 按**声明序**一台一个元素——不是按名字排序，也不按账的序：运维改的就是配置里那个 JSON 数组，两处必须同源。空声明是 `[]` 而不是缺键。元素键集见下表 |
| `unassigned_rows` | array | `AGENT_MCP_ALLOWED_TOOLS` 里**不属于任何一台声明**的那些行，已按 `services/agent/mcp.py:allowlist_rows` 归一。它们对桥完全不可见（接线层按台收窄），因此只能在这里出场。**它与有没有测过无关**：一台从没连上的部署，它那行写错的 allowlist 照样在场 |

**成功体没有 `meta`**：两列都有天然上界（配置是运维手写的短数组，账每台每栏只留最近一次），
本端点不分页，`meta` 键全集因此一字不改（见「统一响应信封」那一节）。

`servers[]` 的元素（八键，与下一节探针的回执**逐字同集**——两枚端点共用同一个渲染器）：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `server` | string | 配置里的服务名，同时是工具全名的前缀 |
| `command` | string | 可执行文件本身。**不拼成完整命令行**：把 `command` 与 `env` 拼成一行可复制的串，等于让键名格重新变成值格，绕掉下面那一格的全部断言。要那一行的人由界面自己按 `command` + `args` 拼 |
| `args` | array | 参数序列，**保持声明序**（换成字母序就是另一条命令） |
| `cwd` | string \| null | 工作目录。`null` 说的是「配置里没写、继承本进程」，空串不是它的替身（规矩 10） |
| `env_keys` | array | 这台注入了哪几枚环境变量，**只有键名，值一次都不出场**（口径三）。键名按字母序：那一格是一集不是一条命令。空数组覆盖「没写 `env` 段」与「写了空段」两种配置——`StdioServer.connection()` 对两者做的是同一件事，这里合并不是顶替 |
| `allowed_rows` | array | 全局 allowlist 里归属本台的那些行。归属判据只有 `services/agent/mcp.py:allowlist_row_matches` 一处（分隔符承重：`dem` 不认领 `demo_ping`） |
| `turn` | object | **最近一次真问答**里这台的结论（写者是 `api/chat.py` 那一跳）。键集见再下面那张表 |
| `probe` | object | **最近一次有人在管理端手点**的结论（写者是下一节那枚端点）。同集 |

`turn` 与 `probe` 的字段（两栏同集；**没测过的那一栏八个字段逐格是 `null` 而不是零值**）：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `verdict` | string | 四档之一：`connected` / `unreachable` / `gate_rejected` / `never_probed`。**后一档只在这一层出现**——账里只有前三档，第四档是「账里没有这一台」的渲染，不由写入方发射（否则就造得出「记了一次从未发生的事件」那种行） |
| `at` | string \| null | 那次结论的时刻，naive UTC 的 ISO 串，口径同 `generated_at` |
| `elapsed_ms` | int \| null | 那一跳的墙钟毫秒数。**是读数不是断言**——真上游的抖动不在本仓射程 |
| `discovered` | int \| null | 远端 `tools/list` 报回几枚工具。`0` 说的是「连上了而它一枚都没报」，与 `null`（没测过）是两件事 |
| `bridged` | int \| null | 过桥后可被调用的枚数，即 `discovered` 减去被 allowlist 挡掉的那几枚 |
| `denied_count` | int \| null | 远端报回而 allowlist **没放行**的枚数（计数不是名字——远端写的串不出响应体） |
| `unused` | array \| null | **三态**：`null`（那一档压根没比对过 allowlist）/ `[]`（比对过且一行都没落空）/ `["x"]`（那几行写了而远端没有）。只有 `connected` 真的算过它，`unreachable` 与 `gate_rejected` 账面上那个空数组是「没算」的默认值——照原样交出去就成了「你这行 allowlist 全都生效」那句假话 |
| `stage` | string \| null | 传输失败那一跳的名字（`initialize` / `tools/list` 两档从本端点可达）。它让「握手就没起来」与「握手起来了而 `tools/list` 没回」分得开——**两档处置人不同**。成功行照账交空串，读端不替它擦成 `null` |

四条只在列表这一枚成立的口径：

- **口径一：空声明是 200 + 空数组，不是 404。** 默认部署压根没配 MCP，那一档要说的是「没配」，
  而 404 说的是「这枚端点不存在」；两者互顶会让界面把一件配置事实报成一个路由事实。同一族里
  `unassigned_rows` **不与 `servers` 一起清空**——「全空」看着更整洁，但它抹掉了那一格存在的理由。
- **口径二：两栏不许合并成「最近状态」。** 一次管理员手点会把一次真问答的故障洗成绿色，
  而那是两句不同的话（规矩 10）。同理**本端点一次子进程都不起**：它是「刷新一下页面」的后端，
  任何副作用都会按刷新次数放大，花钱的那一跳由人点名（下一节）。
- **口径三：`env` 的值一次都不出场。** 键名是有用的（「少给了 `API_TOKEN`」是运维要看的一句话），
  值是凭据；而 `AGENT_MCP_SERVERS` 里写下的东西会被这份响应原样回显给界面，所以这一格是凭据外流
  唯一真正可达的路径。`command` / `args` / `cwd` 则照交——它们本身就是配置事实，且 stdio 走 argv
  数组不经 shell。
- **口径六：这是进程级事实，不是租户事实。** 那两行配置是进程 env，库里没有一行租户键，所以
  **另一租户的超管读到的是同一份声明**。本模块不假装按租户过滤（那需要一个不存在的列），也不为
  省事把不够格的档做成空表——空表会被界面说成「没有配任何 MCP」，那是比越权更糟的一句假话。
  它不是越权通路（闸只放行 `super_admin`），但它是**部署边界**的一部分，因此「机器不许直接暴露
  公网」那句在这里同样承重。口径四（两种次序）与口径五（归属判据闭合）在
  `.claude/rules/agent.md`「MCP 的 stdio 层」与服务层模块头，对外只体现为上表的两列措辞。

可能的失败：

| 状态码 | code | 触发条件 |
| --- | --- | --- |
| `401` | `unauthorized` | `IDENTITY_SOURCE=disabled`（默认），或 `trusted_headers` 档缺两个身份头之一 |
| `401` | `session_expired` | `IDENTITY_SOURCE=session` 而未带 / 已过期 / 已撤销 `kb_session` cookie（三者同句） |
| `403` | `permission_denied` | **两道，且话术不同**：身份层那两句；以及 MCP 角色闸——`role` 不是 `super_admin`，**或库里 `role` 的值读不懂**，两档恒为「该用户无权管理 MCP 服务」。`reason` 只进 `detail` 与日志 |
| `422` | `validation_failed` | 只有 pydantic 侧（带 `meta.problems`，不回显提交值）：身份头形状错或重复出现。**本端点没有任何入参** |
| `500` | `internal_error` | 未知异常；以及装配点把声明表与账分开装配时那句 `RuntimeError`（`_check_declaration_matches_ledger`）——客户端没有任何输入能走到它，按规矩 21 那是我方 bug 而不是可分支的条件 |

本端点**没有 404 也没有 409**：没有坐标可判存在性，也不写任何一张表。

今天没有的格子，逐格给归属（别读成已做）：**跨副本的 MCP 健康度**（账是进程内的，
`probe_mcp_server` 只测本进程那一台）；**历史曲线**（账每台每栏只留最近一次，「上周三也连不上」
在这里问不出来）；**写端**（改配置仍然是改 env 再重启——`AGENT_MCP_SERVERS` 在装配期解析且只解析
一次，坏配置的症状是进程起不来而不是一个 500，理由在 `services/mcp/servers.py` 模块头第 2 条）；
**工具级的调用统计**（那一族在审计账里，见 `### GET /v1/audit/requests/{request_id}`）。

### POST /v1/mcp/servers/{server}/probe

管理端的手点探针：**只测这一台**，交回整枚元素（不是只交那一行账）。它是 MCP 这一族
**唯一有副作用的对外端点**——会起一条子进程、走一次握手、发一次 `tools/list`，
最坏阻塞到 `services/mcp/stdio.py` 的 20s 默认值。所以它不在列表端点里顺手做，也不做缓存：
读端交出的是快照，不是结论。

- 身份：需要（`x-tenant-id` + `x-user-id`），且要 `super_admin`（与列表那一枚**同一道闸、同一句话术**）
- 成功状态码：`200`（**连不上也是 200**，见下面口径二）

```bash
curl -si -X POST localhost:8000/v1/mcp/servers/crm/probe -H 'x-tenant-id: 1' -H 'x-user-id: 9'
```

路径参数（本族唯一一枚）：

| 参数 | 类型 | 边界与语义 |
| --- | --- | --- |
| `server` | string | 配置里的服务名，**精确相等**匹配（`services/mcp/servers.py:server_named`：不 strip、不折叠大小写）。所以 `crm` 与 `crm ` 是两台，而这一格没有 pydantic 约束——它是查存的坐标而不是形状可判的输入。**读不到就是 404 且不回显那串**：它是客户端写进 URL 的任意串，而信封的 `message` 原样进响应体，回显等于交一次页面反射（与校验不回显提交值同取舍） |

`data` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `server` | string | 同上一节 `servers[]` 元素，八键**逐字同集**，那张表就是本节的字段表 |
| `command` | string | 同上 |
| `args` | array | 同上 |
| `cwd` | string \| null | 同上 |
| `env_keys` | array | 同上 |
| `allowed_rows` | array | 同上 |
| `turn` | object | 同上。**这一格会出现在探针的回执里是有用处的**：它让「探针只写 `probe` 栏」在同一次响应里可证——`turn` 仍在场且一字未动（用例 `tests/test_mcp_reads.py::test_a_successful_probe_writes_only_the_probe_column`） |
| `probe` | object | 同上，且**这一格刚被本次请求改过** |

三条只在探针这一枚成立的口径：

- **口径一：四跳的次序是承重件——闸 → 声明查存 → 锁 → 子进程。** 端点侧按调用式扫**零命中**角色闸，
  所以这一串次序只住在 `services/mcp/reads.py:probe_declared_server` 的第一句起。摘掉「先闸」那一格
  会造出一台**服务名枚举器**（404 与 403 两个码就能二分出配置里有哪些台），且 403 那一发已经真起了
  一条子进程——那是「无权访问」的一次副作用。承重的用例因此不是「够格的人测得动」，而是
  **不够格的人打这两枚端点都得 403、账一次都没被读、一条子进程都没起**（量具
  `before_cursor_execute` 加一枚**盘上标记文件**——caplog 在本仓恒空，mock 的零调用记录在漏接闸时同样为真）。
- **口径二：连不上是 200，不是 502。** 探针没有「回答」可以少一批工具，所以
  `MCP_SERVER_UNAVAILABLE` 那一族的降级码在这里不发（那枚码说的是「这次回答少了东西」，而这里没有
  任何回答在发生）；失败体现在 `verdict` / `stage` 两格上，响应体已经把坏说清楚了，不构成静默。
  **反过来 404 与 409 原样穿透**成信封：「配置里没有这台」与「这台正在被测」是两句不同的话，
  折成 200 + 一行读数就等于让界面去猜。
- **口径四（`ledger.py` 模块头第 4 条）：同一台并发两发退 409。** 锁按台而不是全局——一台挂住不该
  让另一台测不了；而同一台同时测两次会互相把对方读成「连不上」，那是**由观测本身制造**的假阴性。
  取锁是**非阻塞**的：探针已经会阻塞到 `open_timeout`，再让第二个人等一把锁只是把一次超时叠成两次，
  而那两个请求都不会因此拿到更新的读数。

可能的失败：

| 状态码 | code | 触发条件 |
| --- | --- | --- |
| `401` | `unauthorized` | `IDENTITY_SOURCE=disabled`（默认），或 `trusted_headers` 档缺两个身份头之一 |
| `401` | `session_expired` | `IDENTITY_SOURCE=session` 而未带 / 已过期 / 已撤销 `kb_session` cookie（三者同句） |
| `403` | `permission_denied` | 身份层那两句；或 MCP 角色闸（不是 `super_admin` / 库里 `role` 读不懂），**恒排在查存之前** |
| `404` | `not_found` | 配置里没有这台，恒为「配置里没有这台 MCP 服务」且**不含那串名字**。只此一种成因：本端点不读库，因此没有「跨租户」「已软删」那两档 |
| `409` | `conflict` | 同一台正被另一次探测占用，恒为「这台 MCP 服务正在被另一次探测占用」 |
| `422` | `validation_failed` | 只有 pydantic 侧（带 `meta.problems`）：身份头形状错或重复出现 |
| `500` | `internal_error` | 未知异常；以及与列表那一枚同一句 `RuntimeError`（声明表与账的键集不一致 = 装配点错了） |

本格**零新错误码**：七枚可达码全部复用既有类，两张错误码表因此没有新增行（只有
`permission_denied` 与 `not_found` 两行的**触发条件**随本格补了一句）。**子进程起不来不是 502**
（口径二），**allowlist 那行没生效也不是错误**（它是配置事实，在列表的 `unused` 与
`unassigned_rows` 里出场）。

### GET /v1/ops/metrics

一次**五区只读快照**：入库作业链的存量、MySQL 侧的内容账面、窗口内的问答流量、窗口内的活动、
本进程的熔断视图。2026-12-20 P8 第二轮格 8 落地，是那八张表在全仓 HTTP 面的**第一批聚合读者**——
`ingest_job` / `qa_message` / `audit_log` 自迁移 `0001_initial` 起就在写行，而 `src/` 里把它们
聚合起来的语句一条都没有（判据 `grep -rn "group_by" src/kb --include="*.py"` 交付前现量 0）。
「有账」与「看得见账」差的就是 `services/ops/reads.py` 这一层。它不是计数器、不是预聚合、
也不是进程内聚合器：`core/observability.py` 的 P5 定案 8「只 emit、不建聚合器」一字未动——
那句说的是别在进程里维护一份会漂的记忆，不是不许读账目行的聚合。

- 身份：需要（`x-tenant-id` + `x-user-id`）
- 成功状态码：`200`（空库也是 200 且五区键齐——本端点没有坐标，「库里一条都没有」是它能给出的
  最完整的一个答案，不是 404 也不是空体）

```bash
curl -si 'localhost:8000/v1/ops/metrics?window_hours=72' -H 'x-tenant-id: 1' -H 'x-user-id: 9'
```

**够格的角色只有两档：`auditor` / `super_admin`。** 这是第七枚角色闸，也是第二枚**不为管理面**的闸。
它与 `### GET /v1/audit` 那一枚**成员相同而常量独立**（`_OPS_READER_ROLES` 与 `_AUDIT_READER_ROLES`
是两枚 frozenset，共享的是判定 `guards._require_role`，不是裁决本身）：合并成一枚常量今天的读数一样，
而「审计读者自动也是运维读者」这件事就再没人判过一次——放行集日后必然分叉（给外包审计师开运维账
与给他看内部工具轨迹是两件事），那时共用的常量要拆，而拆开的那一刻不会有任何一道闸提醒。
话术是「该用户无权查看运维指标」，与身份层那两句分开（见错误码表 `permission_denied` 行）。
闸住在 `services/ops/reads.py` 的第一句（`services/acl/guards.py:require_ops_reader`），
判据**排在八张表的任何一次聚合读之前**；端点侧按调用式扫**零命中**角色闸。因此承重的用例
不是「够格的人读得到」，而是**不够格的人打这枚端点得 403 且八张表一次都没被读**
（量具 `before_cursor_execute`——caplog 在本仓恒空）。

查询参数（只有这一枚，可省）：

| 参数 | 类型 | 默认 | 边界与语义 |
| --- | --- | --- | --- |
| `window_hours` | int | `24` | `1..168`（`DEFAULT_OPS_WINDOW_HOURS` / `MAX_OPS_WINDOW_HOURS`，住在 `services/ops/reads.py`）。**越界是 422 而不是夹取**：本端点唯一的入参就是它，夹取会让「窗口」在客户端与响应里是两套数。**它只作用在第③④区**（见下面口径一）。上界 168 = 七天是「第③区那条无索引的 `qa_message.created_at` 扫得起」的经验边界，不是从上游量出来的数——真正的成本上界由 `MAX_OPS_LATENCY_ROWS` 兜。**这两枚常量都不进 `Settings`**：这是本出口的读法上界而不是部署差异，进配置就要动 `.env.example`（规矩 22 的禁写格），并给运维一枚能把读端自己打挂的旋钮 |

`data` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `generated_at` | string | 本次快照的**唯一**时刻，naive UTC 的 ISO 串，**不带 `Z` 也不带 `+00:00`**（库里存的就是裸值）。窗口边界、`deferred` 的「未到期」、`stale_running` 的租约界、`active_sessions` 的过期界**共用同一个它**——分两次读时钟就会出现「按 A 时刻算窗口、按 B 时刻算租约」那种自相矛盾的读数。界面侧只许走 `frontend/src/api/time.ts` 那一根管子 |
| `window_hours` | int | 回显真正生效的窗口。**只有第③④区按它折**，界面不许把它显示成全局标题 |
| `queue` | object | 第①区：入库作业链的存量（不折窗） |
| `content` | object | 第②区：MySQL 侧的内容账面（不折窗） |
| `answer` | object | 第③区：窗口内的问答流量 |
| `activity` | object | 第④区：窗口内的审计账与现役会话 |
| `upstream` | object | 第⑤区：本进程的熔断视图（与窗口无关） |

**成功体没有 `meta`**：本端点不分页，因此没有游标可交。`meta` 键全集仍是五枚（见「统一响应信封」
那一节），本端点一枚都不发，`frontend/src/api/envelope.ts` 因此一字不改——而这条「不改」由
`tests/test_frontend_stub_contract.py::test_the_meta_interface_matches_the_backend_meta_universe`
**反向**守着：谁在这里加一枚 `meta` 键而前端类型不补，那发当场红。

**各区内部键没有机器闸**——`tests/test_api_docs.py` 只比 `data` 顶层那七枚（与文档列表、
审计列表同一处结构性盲区），逐键清单以本节的五张表为准。渲染点是 `api/ops.py` 的五个分区函数，
**逐键显式写出**而不是 `dataclasses.asdict`：值对象没有构造期闸，`asdict` 会把「服务层多取一列」
静默变成「对外多承诺一列」，而且里面有 tuple。

计数格有两种来源、同一形状，先在这里说完，各区表里只标它是哪一类：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `entries` | array | 元素固定两键 `key` / `count`。**是数组不是对象**：`{键: 数}` 会把服务层钉好的次序交给客户端的哈希序，而那列次序有语义（见下两段），界面不许重排 |
| `unrecognized` | int \| null | **枚举行**（`ingest_job.kind`、`knowledge_base.status`、`document.status`、`document_version.status`）给整数：落在成员外（含真 MySQL 静默折成的空串）的行合计，**只计数不回显那枚脏串**——把库里一个手改的值原样交给界面，等于让它变成对外文案。**开放集行**（`audit_log.action`、`qa_message.refusal_reason`）给 `null`，意思是「这一集不适用」（自由串没有枚举基线），**不是**「一条脏值都没有」——两件事不许顶替（规矩 10） |

枚举行的 `entries` **按枚举声明序**，成员即使计数为 0 也在场——「这一档今天零条」与
「这一档不存在」是两件事，缺位会让界面渲染成空白而运维以为列被截断了。开放集行按
`(-count, key)` 排，把最常用的那一档放到第一行，那正是运维要看的次序。

**第①区 `queue`**（`ingest_job`，五次聚合读）：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `pending` | int | 排队中的条数 |
| `running` | int | 在跑的条数，**含** `locked_at` 为 NULL 的行与租约未过期的行 |
| `succeeded` | int | 已跑成 |
| `failed` | int | 已判死（退避走完） |
| `canceled` | int | 已取消。**这一档今天恒 0**——`canceled` 全仓零生产者（在册项，别读成「没有取消这回事」） |
| `rejected` | int | 已被拒（含 `DELETE /v1/documents/{document_id}` 那条定点判死的通路） |
| `unrecognized_status_rows` | int | 状态落在六档之外的条数。这六档是**逐格显式字段**而不是一个 tally，为的是「新加一档而这里没跟上」时那一档的行会落进这一格（可见）而不是从响应里消失（静默）；对拍锚 `tests/test_api_ops_metrics.py::test_the_status_buckets_cover_every_job_status` |
| `by_kind` | 枚举行 | 按 `JobKind` 数**未终态**（`pending` + `running`）的作业。折的是活档而不是全表：终态的 kind 分布属历史曲线，不在本出口 |
| `deferred` | int | `status=pending` 且 `run_after > generated_at` 的条数，即「排了队但还没到点」 |
| `oldest_pending_at` | string \| null | 最早那条 pending 的入队时刻。`null` 说的是「没有 pending 行」，**不是**「这一格没读过」。界面算积压时长用 `generated_at - oldest_pending_at`，两者同一个钟因此自洽 |
| `stale_running` | int | `running` 且 `locked_at` 老于一整个租约（`CLAIM_TIMEOUT_SECONDS`）的条数。**它与 `running` 是包含关系而不是互补**：别把两格相减当成「僵尸作业数」——真正该由 `workers/settle.reclaim_stale` 回收的那个数是它的谓词，而本层一条也不改 |
| `closed_in_window` | int | 窗口内**入队**、现在已终态的条数。折的是 `created_at` 而不是 `finished_at`：后者可空（退回 pending 那一支不写它），按它折窗会让一部分行整个消失。代价说白：一条「上周排上、今早跑完」的作业不进这一格，所以它是**吞吐的下界**而不是吞吐 |

**第②区 `content`**（`knowledge_base` / `document` / `document_version` / `chunk`，四次聚合读，
一条也不折窗）：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `knowledge_bases` | 枚举行 | 按 `KnowledgeBaseStatus` 数未软删的库 |
| `knowledge_base_soft_deleted` | int | 墓碑那一档。**它不在上面的 tally 里**：软删不是一个状态档位（`KnowledgeBaseStatus` 三档里没有它），混进去会让界面把「已删」显示成一种状态 |
| `documents` | 枚举行 | 按 `DocumentStatus` 数未软删的文档 |
| `document_soft_deleted` | int | 同上，墓碑独立成格 |
| `versions` | 枚举行 | 按 `VersionStatus` 数全部版本行 |
| `active_versions` | int | `document_version.is_active` 为真的行数，即「当前生效的那一版」有几版 |
| `chunk_rows` | int | `chunk` 总行数 |
| `chunk_visible_rows` | int | `chunk.is_active` 为真的行数，即「检索召得回」那一半。与 `chunk_rows` 的差额是 CHUNK 刚落库、还没被 EMBED 结算翻开的块，**不是丢了的块** |
| `chunk_tokens_estimate` | int | `sum(chunk.token_count)`。**估算不是计费口径**（规矩 18）：那一列由分块层的估算器写下，与上游 tokenizer 不同源。对外文案与界面**必须带「估算」字样**，不许拿它做容量结论或账单 |

墓碑与状态共用一次 `group by`（一个 `case` 表达式数出两件事），代价也要说白：
**在这一读法下墓碑行自己的状态列不可见**——「按状态数已删文档」是另一格，本出口没有它。

**第③区 `answer`**（`qa_message` 窗口内，两条聚合读 + 一条逐行有界读）：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `questions` | int | 窗口内 `role=user` 的行数 |
| `answers` | int | 窗口内 `role=assistant` 的行数 |
| `degraded_answers` | int | 其中 `is_degraded` 为真的条数 |
| `refused_answers` | int | 其中带 `refusal_reason` 的条数（= `refusal_reasons` 各档之和） |
| `refusal_reasons` | 开放集行 | 拒答原因分布。它**不是枚举列**：那一列写的是自由串，没有注册表可对照，故 `unrecognized` 恒 `null` |
| `latency_samples` | int | 参与分位数计算的行数。**它与 `answers - latency_missing` 恒等**——两条都给是因为它们各能独立崩：只给前者看不出「有多少行压根没写耗时」，只给后者看不出分位数是按几个样本算的 |
| `latency_missing` | int | 窗口内答案里 `latency_ms` 为 NULL 的条数（缺证据显式成格，不混进分位数） |
| `latency_p50_ms` | int \| null | **nearest-rank**：升序取第 `ceil(50·n/100)` 个，不做插值——插值会造出一个库里从来没有过的读数。秩用整数上取整算，走浮点除法在样本大到某个程度时会差一名，而差一名这件事没有任何闸读得到 |
| `latency_p95_ms` | int \| null | 同上，秩 95 |
| `latency_max_ms` | int \| null | 样本最大值。**无样本时三枚都是 `null` 而不是 0**——「没有样本」与「样本说 0 毫秒」是相反的两件事（规矩 10） |
| `tokens_input` | int | 窗口内答案行的 `sum(tokens_input)` |
| `tokens_output` | int | 同上，出参那一半 |
| `tokens_unaccounted` | int | 其中 `tokens_output` 为 NULL 的条数。读数不闭合时先看这一格，别看 `tokens_output` 本身——后者说的是「记下来多少」而不是「该记多少」 |
| `degraded_codes` | 开放集行 | 逐行在 **Python 侧**数出来的降级码分布。不 `group by` 是因为 `degraded_codes` 是 JSON 列，在两种方言上都不是可分组标量 |
| `degraded_codes_unreadable` | int | 读不懂的条目数：列值不是 list 算 1 条，list 里每个非串元素算 1 条。**这一格非零说明有写者绕过了 `services/qanswer/records.py` 的构造点**，那是数据坏了的信号而不是业务事实 |

分位数必须读回原值（MySQL 8.4 没有 `percentile_cont`），逐行读受 `MAX_OPS_LATENCY_ROWS`（现量 2000）
兜底，**读满即 422 而不是静默截断**（规矩 12）：截断会把「最新两千条的 p95」读成「全窗口的 p95」，
那是本出口最像真话的一种假话。处置是缩小 `window_hours`。

**第④区 `activity`**（`audit_log` + `user_session`，三次聚合读）：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `audit_rows` | int | 窗口内审计行数 = `audit_actions` 各档之和 |
| `audit_actions` | 开放集行 | 动作名分布。**它同时是全仓唯一一处能把「固定管线问答零行」这件事量出来的地方**——`audit_log` 只有两族写者（登录那一族与 agent 工具轨迹那一族），所以 `auth_login` 在场而问答没有对应行是常态：审计账不等于问答账 |
| `distinct_actors` | int | 窗口内账行里出现的不同 `actor_id` 数。`actor_id` 为 NULL 的行（操作人已被级联抹平）**不计入**这一格，但仍然计进 `audit_rows`——两格之差因此可以大于零 |
| `active_sessions` | int | 未撤销且未到期的 `user_session` 行数。**这是「发出去多少张还活着的票」不是「有几个人在线」**：同一个人多端登录就是多行，界面文案不许写「在线人数」 |

**第⑤区 `upstream`**（`llm/breaker.py:CircuitBreaker.snapshot()`）：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `instrumented` | bool | 本次调用有没有拿到一枚熔断器。**它是全区第一个键，也是唯一一枚否定事实**：为假时 `buckets` 恒空，而那句话说的是「这次调用压根没拿到熔断器」，**不是**「上游都没问题」。**2026-12-21 起经 HTTP 恒 `true`**——`api/ops.py` 传的是 `app.state.breaker`（构造点在 `main.create_app`，与 `LLMClient` 同生命周期而不挂 Session；`create_app` 的八个缝**没有**为它扩，缝的枚数仍由 `tests/test_api_wiring.py` 按参数名集合钉住）。`false` 那一支从此只留给**直调 `read_ops_snapshot` 而不传**的调用方，钉它的用例是
`tests/test_api_ops_metrics.py::test_a_direct_caller_that_hands_over_no_breaker_gets_the_negative_fact`。**两件事不许互相顶替**（规矩 10）：`true` 加空 `buckets` 说的是「装配了而一次都没失败过」，`false` 加空桶说的是「这里没有证据」。更要紧的一句：**这是每副本各一份的读数，不是集群健康度**——`CircuitBreaker` 是进程内的锁内字典，跨副本聚合零实现，界面不许把它渲染成「上游整体状态」 |
| `buckets` | array | 桶元素，按 `(model, group)` 定序。字段七枚：`model` / `group`（分桶坐标）、`state`（`closed` / `open` / `half_open`）、`consecutive_failures`、`total_calls`、`probes_in_flight`、`open_for_seconds`。**它不带 `opened_at`**——那是 `time.monotonic()` 的浮点，对墙钟与对另一个进程都没有意义，交出去就会有人拿它算「开了多久」而那个减法在跨重启后是负的；「开了多久」改由 `open_for_seconds`（冷却窗口本身，配置量）说，「现在还放行吗」由 `state` 说。**两列从今天起有了新形状**（2026-12-21）：`model` 列装的**不再只有模型名**——agent 档把同一枚熔断器转给了工具信封，工具那一跳的桶键是 `tool:` + **注册名**（前缀只在 `llm/tool_attempt.py:tool_target` 一处拼，调用点不许自己拼），所以这一列会混出 `tool:order_lookup` 一类值，**它不是模型标识**，界面不许拿它去查模型档位；`probes_in_flight` 在生产通路上**恒 0**——唯一写它的是 `allow()`，而 `src/` 里零调用点（判据 `grep -rn "\.allow(" src/` → 0），所以那一列今天**没有生产者**，读数 0 说的是「没计数」而不是「没人在探测」 |

`state` 走的是渲染视图而不是内部字段：冷却已到而没人来调用的桶，**内部仍写着 `open`**
（只有 `allow()` 会把它翻成 `half_open` 并写回）。运维读的是「现在会不会放行」，所以出示
`half_open` 才是真话。快照因此**一条副作用都不许有**——拿 `allow()` 逐桶探一遍是最省字的写法，
也是错的：一次页面刷新就会把若干枚桶的探测额度吃光，让第一个真实请求被拒，
而**读端把线上行为改了**这件事在任何日志里都看不见（那一格由
`tests/test_api_ops_metrics.py::test_refreshing_the_ops_page_leaves_the_half_open_probe_budget_untouched`
钉住；服务层那一侧 `test_the_fifth_zone_renders_an_injected_breaker_without_a_hidden_field`
是同族的第二处锚，它证的是「渲染而不写回」本身）。
**同一段话在 2026-12-21 之后要补一句，而它是坏消息**：生产通路的判据是
`llm/call.py:blocking_groups`（读 `state()`）而**不是** `allow()`，`src/` 里 `.allow(` 零调用点
（判据 `grep -rn "\.allow(" src/` → 0），所以「写回」这一支今天**零发生**——熔断仍会在冷却后放行
（渲染视图给的），但半开并发不受 `half_open_max_probes` 约束、失败后窗口也不翻倍
（`record_failure` 里那句 `if bucket.state is HALF_OPEN` 读的是存储态，而它在条路上永远是 `open`）。
**别把上面那句「只有 `allow()` 会写回」读成「半开那一档已生效」**：它说的是一件从没发生过的事。

五条只在读侧成立、且会被人读歪的口径：

- **口径一：`window_hours` 只折第③④区。** 第①②区是**状态存量**——把「积压多少」折进 24 小时，
  一条排了三天没人领的作业就会从视图里消失，而运维恰恰是要看它；第⑤区是进程内状态。
  界面因此不许把五区笼统说成「最近 N 小时」。
- **口径二：五区读的是同一批行，但不是同一瞬间。** 十五次聚合读共用一条 Session 事务，而 InnoDB
  的一致性读视图冻在第一句**触表**读上（规矩 15 的库侧事实），本通路那一句正是角色闸的窄读
  ——所以「`pending` 少了三条而 `succeeded` 没涨」**不是**「我们读到半程」的中间形状，那种形状
  在这条通路上结构上不存在（2026-12-21 真 MySQL 现量后改口，原先给的理由已被否证）。
  不闭合的是**视图与 `now` 之间**：`now` 取在锚定之后，而 `deferred` / `stale_running` /
  `active_sessions` 三格拿它比锚定之前读到的行，差额是一通响应的时长。响应因此仍只能读成
  **一组读数**，**不许**读成一次对账——它说的是锚定那一刻的库，不是读它的那一刻；做对账的是
  `evaluation/reconcile.py` 那一族（MySQL 与 Milvus 两侧并排读）。
- **口径三：不取行锁，且零提交。** 本层没有一处「读前态 → 算差集 → 写」的算术，取锁只会把
  `document` / `user` 主行的锁按住整个响应期；八张表都是**别的层在写**的表，运维读它们不需要阻止
  别人写。`api/ops.py` 与 `services/ops/reads.py` 都**不在** `tests/test_app.py` 的事务配额表里，
  而那张表按 `.get(relative, 0)` 取值，所以谁往这两份文件里加一处 `session.commit()` 就当场红。
  **别给它们补表项**——补表项等于批准，读端不需要批准。
- **口径四：`stale_running` 是读数不是动作。** 回收卡住的作业是 `workers/settle.reclaim_stale` 的活，
  本出口一条 UPDATE 都不发。把「查看」顺手做成「干预」的代价是运维刷一次页面就退避掉一批作业。
- **口径五：三枚字段带估算或上界语义，对外文案不许去掉那个词**——`chunk_tokens_estimate`
  （规矩 18）、`latency_p50_ms` / `latency_p95_ms`（nearest-rank 现算且样本有上界）、
  `closed_in_window`（吞吐的下界）。

可能的失败：

| 状态码 | code | 触发条件 |
| --- | --- | --- |
| `401` | `unauthorized` | `IDENTITY_SOURCE=disabled`（默认），或 `trusted_headers` 档缺两个身份头之一 |
| `401` | `session_expired` | `IDENTITY_SOURCE=session` 而未带 / 已过期 / 已撤销 `kb_session` cookie（三者同句） |
| `403` | `permission_denied` | **两道，且话术不同**：身份层那两句（不存在 / 跨租户 / 已软删 同句；停权与脏 `status` 同句）；以及**运维角色闸**——`role` 既不是 `auditor` 也不是 `super_admin`，**或库里 `role` 的值读不懂**，三档恒为「该用户无权查看运维指标」。`reason` 的区分只进 `detail`（`unknown_user` / `insufficient_role` / `unrecognized_role`）与日志，不进响应体 |
| `422` | `validation_failed` | **三种成因、两种形状**。pydantic 侧（带 `meta.problems`，不回显提交值）：`window_hours` 非整数 / `<1` / `>168`。服务层侧（**不带 `meta`**，是具体那一句话）：窗口内答案超过 `MAX_OPS_LATENCY_ROWS` 条，分位数拒绝按截断样本计算——**那一支从 HTTP 真的走得到**，且它是本端点唯一一枚「既不是客户端笔误、也不是我方 bug」的 422，处置是缩小窗口。服务层另有越界那一支（与 pydantic 同一对边界、两侧各挡一次、不互相顶替），从 HTTP 到不了 |
| `500` | `internal_error` | 未知异常；以及直调方给非整数 `window_hours`（bool / 串 / 浮点）时服务层抛的裸 `ValueError`——按规矩 21 那是我方装配错而不是客户端能分支的条件，所以**刻意不翻成 422**。HTTP 侧由 pydantic 先挡，这一支只给绕开它的调用方看 |

本端点**没有 404**（没有坐标可判存在性）也**没有 409**（不写任何一张表，因此不存在
「库里现在是什么形状」这一族冲突）。本格**零新错误码**：五枚全部复用，两张错误码表因此一字未动。

今天没有的格子，逐格给归属（别读成已做）：**Prometheus 文本出口**（统一信封是规矩 20，
而未认证的聚合数撞规矩 2——真要它得先裁「谁能在不登录的情况下读到队列长度」）；**告警**
（路线图本项明写「不做告警，先把数出来」）；**跨进程熔断视图**（`CircuitBreaker` 是进程内的）；
**按小时的时序曲线**（要 `date_format` 表达式，两方言不同形，且 `qa_message.created_at` 无索引）；
**块与向量的对账**（MySQL 里没有「这行有没有向量」的列，那是 reconcile 探针的活）；
**保留期与清理**；**看板导出**（无图表库，也不打算为一个页面引入一枚）。

### GET /v1/qa-sessions

列**我自己**的历史问答会话，创建序倒排。2026-12-18 落地，是 `qa_session` 表在全仓 HTTP 面的
**第一枚读端**——此前那张表从步 P 起就有写者（`POST /v1/chat/stream` 每一轮落两行），而全仓没有
一条读回来的路，于是「保存历史会话」在界面上只能做成刷新即失忆。

- 身份：需要（`x-tenant-id` + `x-user-id`）
- 成功状态码：`200`（空页仍是 200 + `sessions: []`——「这个人还没问过」不是「这一页读不到」）

```bash
curl -si 'localhost:8000/v1/qa-sessions?page_size=100' -H 'x-tenant-id: 1' -H 'x-user-id: 9'
```

查询参数（两个都可省，越界一律 422 不夹取）：

| 参数 | 类型 | 默认 | 边界与语义 |
| --- | --- | --- | --- |
| `page_size` | int | `100` | `1..500`（`api/qa_sessions.py` 的 `_PAGE_SIZE_DEFAULT` / `_PAGE_SIZE_MAX`，与知识库、名册同一对）。上界挡的是「一发请求把整场对话读进内存」——`page_size` 会进 `limit()`，无上界时它是唯一一个由调用方决定的成本项。下界承重同 `GET /v1/documents`：`page_size=0` 若放行，「多取一行」会给出**空数组配 `has_more=true`**，游标停住且零报错 |
| `before_id` | int \| 省略 | 省略（第一页） | `1..BIGINT` 的**排他**游标：只回 `id < before_id` 的行。方向与文档列表同为 **DESC**，**与知识库、名册那族 `after_id`/ASC 逐字相反** |

`data` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `sessions` | array | 本页会话元素，按 `id` **降序**（最新建的在前）。空页是 `[]`，不是缺键 |

每行固定八列，全部是 `qa_session` 表自己的列（**元素内部没有机器闸**——字段表对拍只比 `data`
顶层键集，与知识库列表、部门列表同一处结构性盲区，逐列清单以本表为准）：

| 元素字段 | 类型 | 说明 |
| --- | --- | --- |
| `session_id` | int | 会话行 id，也是游标坐标，同时是下一节消息读端的 `session_id` |
| `title` | string \| null | 会话标题，取自**当轮第一条命中引用的 `document.title`**，不是用户问的那句话；没有命中就是 null，界面要能渲染空标题 |
| `channel` | string | `web` / `api` / `robot`。今天恒 `"web"`（`SessionChannel.ROBOT` 随三家 IM 入口作废、零生产者），**仍然交出去**：它是账面事实，界面按值分派而不是按「反正恒真」硬编码 |
| `profile_id` | string \| null | 这一场用的模型档位标识，可空 |
| `kb_ids` | array \| null | 这一场限定检索的知识库 id 集。JSON 列里装的不是 list 时交 **`null` 而不是 `[]`**（`[]` 说「确实一个都没有」，`null` 说「这一格记录读不出」，两件事不许顶替） |
| `is_closed` | bool | 会话是否已关闭。今天恒 `false`（唯一写点是 `open_qa_session` 那句 `is_closed=False`），且**读端不筛它**——写端筛（`load_qa_session` 带 `is_closed.is_(False)`），读端跟着筛就把「关闭」做成了删除 |
| `created_at` | string | naive UTC 的 ISO 串，**不带 `Z` 也不带 `+00:00`**（库里存的就是裸值）。它**不是**排序键——`ORDER BY` 走的是 `qa_session.id` 降序，两者只是同向相关（自增 id 与写入时刻一起走），本表原先写「所以它是本节的排序键」被 `reads.py` 那句 `order_by(QaSession.id.desc())` 否证，已改口 |
| `last_message_at` | string \| null | 最后一次落消息的时刻，可空（会话从没有过消息时不刷）。**它不是排序键**，见下面口径三 |

**行里没有 `message_count`**：计数是聚合，逐行现算会把一次浏览变成 N 条 `COUNT`，而本模块
**不另开详情端点**（列表 + 消息分页已经够界面用）。界面上「这一场有多少条」因此不显示，不是漏做。

`meta` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `has_more` | bool | 由**多取一行**判出（`LIMIT page_size + 1`），不做第二遍聚合 |
| `next_before_id` | int \| null | 下一页游标 = 本页末项的 `session_id`。**空页 ⇒ `null`；末页也给数**——照游标再发一发拿到的是空页而不是错误 |

三条只在读侧成立的口径：

- **可见范围只到「本人 + 本租户」，且不给管理员开缝。** 谓词是 `tenant_id + owner_id` 两列，
  `owner_id` **只来自身份接缝**，查询串里不开这一格——开了就等于交付一个「按人读别人问答正文」的
  端点。这与知识库、文档、名册三族读端「只到租户边界」是**相反**的选择，不是「照抄形状」而是两处
  独立裁决：问答正文是个人的，库与文档是租户的资产。代价点名——将来任何「管理员看全部问答」的需求
  都要新授权 + 新审计列，**不能靠收窄本模块的谓词实现**（改的是 `services/qanswer/reads.py` 口径一
  那句裁决加本节，不许在端点里静默加一行）。`super_admin` 与 `member` 在本端点上拿到逐字相同的响应。
- **`owner_id` 可空那一半是「只读自己」的下半场**：用户行被删时该列被 `ondelete="SET NULL"` 抹平，
  于是那些会话从此**任何人都读不到**。那是裁决，不是漏设的缝。
- **排序键是 `qa_session.id` 的降序，不是 `last_message_at`。** 活跃序要「时间 + id」的复合游标
  才能打破并列，而本仓今天没有任何时间游标先例，naive UTC 串在两个方言上的截断与并列未验。
  后果如实写在这里：**一个很久以前开、今天还在用的会话会排在列表后面**，翻过第一页才看得见。
  `records.py:touch_qa_session` 那句「历史会话列表的排序键」因此已收窄（列在刷新，本轮的列表不读它）。
- **`channel` 走窄列 + `cast(..., String())`（规矩 11），读到脏值时原样交出去**，不换 409。
  与 `records.py:recent_turns` 的判定读**刻意相反**：那一枚要把「这一句是谁说的」喂给模型，
  认不出来就必须停；本枚是回显读，一行脏值让整页 409 的下场是「一整页历史因为一行读不懂而全部看不见」，
  比把脏值交出去更坏。分派交给界面按「∉ 放行集」处理。

可能的失败：

| 状态码 | code | 触发条件 |
| --- | --- | --- |
| `401` | `unauthorized` | `IDENTITY_SOURCE=disabled`（默认），或 `trusted_headers` 档缺两个身份头之一 |
| `401` | `session_expired` | `IDENTITY_SOURCE=session` 而未带 / 已过期 / 已撤销 `kb_session` cookie（三者同句） |
| `403` | `permission_denied` | 身份层两句（不存在 / 跨租户 / 已软删 同句；停权与脏 `status` 同句），各族内部逐字相同，见错误码表 `permission_denied` 行 |
| `422` | `validation_failed` | 两个查询参数任一越界或非整数（`page_size=0` / `page_size=501` / `before_id=0` / 非十进制串 / 超 BIGINT）。带 `meta.problems`，不回显提交值 |
| `500` | `internal_error` | 未知异常 |

这一发**没有 404**（列表不吃坐标），也**没有 409**：脏 `channel` 原样交出（口径三），与
`GET /v1/jobs/{job_id}` 那一发的整列 409 刻意相反。服务层那一侧另有自己的判据且形状不同：
`page_size < 1` 与非整数的 `before_id` 抛裸 `ValueError`（⇒ 500 而不是 422，那是给 CLI 与运维脚本的
下游闸），越界的整数则是**夹取**——下溢照发（`id < 0` 匹配空集，如实回空页比改回首页诚实），
上溢夹到 `BIGINT_SIGNED_MAX`，让下场是「翻到头」而不是绑定参数期 `OverflowError`。
HTTP 侧 pydantic 排在它前面，所以这条分支从本端点今天不可达。

### GET /v1/qa-sessions/{session_id}/messages

读某一会话的一页消息，会话内序号 `ordinal` **升序**（旧 → 新）。与上一节同批落地，
是 `qa_message` 表的第一枚读端。

- 身份：需要（`x-tenant-id` + `x-user-id`）
- 成功状态码：`200`（这一场一条消息都没有仍是 200 + `messages: []`）

```bash
curl -si 'localhost:8000/v1/qa-sessions/7/messages?page_size=100' -H 'x-tenant-id: 1' -H 'x-user-id: 9'
```

路径参数：

| 参数 | 类型 | 边界与语义 |
| --- | --- | --- |
| `session_id` | int | `1..BIGINT`。**不带 `strict=True`**（路径值永远是字符串，带 strict 会让 `/7` 恒 422），与 `api/fields.py` 那族同一条理由。越界是 422 不是 500 |

查询参数（两个都可省，越界一律 422 不夹取）：

| 参数 | 类型 | 默认 | 边界与语义 |
| --- | --- | --- | --- |
| `page_size` | int | `100` | `1..500`，与上一节同一对常量 |
| `after_ordinal` | int \| 省略 | 省略（第一页） | **`0..BIGINT` 的排他游标**：只回 `ordinal > after_ordinal` 的行。下界是 `ge=0` 而**不是** `gt=0`——`ordinal` 从 0 起，「从序号 0 之后续翻」是一个合法游标位；照抄 `before_id` 那族的 `gt=0` 会把这一下标 422 掉，于是**第二页永远读不出来**（客户端只能反复拿第一页），而它看起来完全像一个正常的边界校验 |

`data` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `messages` | array | 本页消息元素，按 `ordinal` **升序**。空页是 `[]`，不是缺键 |

每行固定十四列，全部是 `qa_message` 表自己的列（**元素内部没有机器闸**，同上一节）：

| 元素字段 | 类型 | 说明 |
| --- | --- | --- |
| `message_id` | int | 消息行 id。**它不是游标**——游标键是 `ordinal`（被 `uq_qa_message_session_ordinal` 保证会话内唯一，排序键 = 游标键 = 全序，且它是 `meta` / `done` 帧已经在对外承诺的那个坐标；用主键会让「第几轮」出现两套数） |
| `ordinal` | int | 会话内序号，从 **0** 起。用户行与答案行各占一格，所以一轮问答是两条消息 |
| `role` | string | `user` / `assistant` / `system` / `tool` / `refusal` 五档之一。**脏值原样交出**，不抛 409（与上一节 `channel` 同一条口径）；界面按「∉ 放行集」分派，别写「`=== null` 才隐藏」——真 MySQL 把 ENUM 脏值静默折成空串，它既不是合法值也不是 `null` |
| `content` | string | 正文。用户行是问句，答案行是**含引用角标 `[1]`** 的那段 Markdown |
| `model` | string \| null | 实际作答的模型名。用户行为 `null`（取列默认） |
| `requested_model` | string \| null | 请求时点名的模型名。降级发生时与 `model` **不同**，两格并排是「降级不静默」的兑现 |
| `is_degraded` | bool | 这一条是否走了降级链 |
| `refusal_reason` | string \| null | 拒答原因，六档之一（含 `stream_aborted`）。非空时 `content` 可能是半截真正文，界面要**同时**渲染「已中断」标记与那半截正文 |
| `degraded_codes` | array \| null | 降级码集合。JSON 列里装的不是 list 时交 `null` 而不是 `[]`（两件事不许顶替） |
| `citations` | array \| null | 引用清单，元素十一键（与 SSE `done` 帧同集）。同上，读不出是 `null` |
| `tokens_input` | int \| null | 输入 token 数。**`null` 要显示成「未记账」而不是 0**——上游不回 usage 时那一格就是 `null` |
| `tokens_output` | int \| null | 输出 token 数，同上 |
| `latency_ms` | int \| null | 这一条的墙钟毫秒数 |
| `created_at` | string | naive UTC 的 ISO 串，不带 `Z` |

**这十四格与 SSE `done` 帧的十二键同集，另加两枚坐标（`message_id` / `created_at`）。** 这不是巧合
而是裁决：同一轮问答在「流里看到的」与「从库里读回来的」必须是同一套键，否则界面要为历史另写一套
渲染分支，而两套分支在下一次加列时静默分叉。对拍住在
`tests/test_api_qa_sessions.py::test_a_read_back_message_carries_exactly_the_done_frame_keys`。
**用户行也带全十四格**，答案独有的那几格取列默认（`null` / `false` / `[]`），界面因此只有一种
渲染输入而不必先判 `role` 再挑字段表。

`meta` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `has_more` | bool | 由**多取一行**判出（`LIMIT page_size + 1`） |
| `next_after_ordinal` | int \| null | 下一页游标 = 本页末项的 `ordinal`。**空页 ⇒ `null`；末页也给数** |

两条只在读侧成立的口径：

- **第一页是这场对话的开头，不是最近几条。** 升序 = 阅读次序，而「跳到最新」要一枚反向游标
  （`before_ordinal` / DESC），本轮**未做**（在册，`docs/progress/p8-round1.md`）。
  界面若照搬「拉第一页就是最新」，长对话会显示成开头几句——那是契约读错，不是后端 bug。
- **归属判定排在任何消息读之前**（`_require_own_session` 早于游标判形），因此这枚端点做不成
  「用坏游标探测会话归属」的预言机：无论游标合不合法，不属于你的坐标一律停在 404 上。

可能的失败：

| 状态码 | code | 触发条件 |
| --- | --- | --- |
| `401` | `unauthorized` | `IDENTITY_SOURCE=disabled`（默认），或 `trusted_headers` 档缺两个身份头之一 |
| `401` | `session_expired` | `IDENTITY_SOURCE=session` 而未带 / 已过期 / 已撤销 `kb_session` cookie（三者同句） |
| `403` | `permission_denied` | 身份层两句（`x-user-id` 不存在 / 跨租户），与上一节同族 |
| `404` | `not_found` | **服务层四种事实同句「会话不存在」**：坐标不存在 / 跨租户 / 是别人的 / `owner_id` 已被级联抹平（`qa_session.owner_id` 是 `ondelete="SET NULL"`，那一格与「会话不存在」在对外是同一句话，见 `services/qanswer/reads.py:_require_own_session`）。与 `records.py:load_qa_session` 逐字同句同码——同一枚坐标在写侧与读侧必须长成同一个形状，否则「这个 id 存在但不属于你」在两个端点上给出不同的话，就又是一台存在性预言机。**已关闭的会话不走这一支**（读端不筛 `is_closed`，`reads.py` 口径二）。四种里**「跨租户」那一支要按形状分两半**（2026-12-23 收窄，原先本行写作「经 HTTP 不可达」，那句过宽）：**改头**那一支（本租户的人把 `x-tenant-id` 指向别处，或头里的 `x-user-id` 不属于头里的租户）在身份接缝就 403，到不了归属谓词；而**别租户自己的合法主体**拿着本租户的会话坐标过来时接缝放行（它只判头里那一对，与路径坐标无关），走到谓词回 404。后者在同一条链的归因读端上已现量（下一节），本端点未复跑。**两种下场都不泄存在性**——403 说的是身份没建立，404 说的是这条坐标不归你，且都不点名会话存不存在 |
| `422` | `validation_failed` | `session_id` 非正 / 非十进制 / 超 BIGINT；`page_size=0` 或 `>500`；`after_ordinal=-1` / 非十进制 / 超 BIGINT。带 `meta.problems`，不回显提交值 |
| `500` | `internal_error` | 未知异常 |

这一发**没有 409**：`role` 脏值原样交出（口径与上一节 `channel` 同一条），与
`GET /v1/jobs/{job_id}` 那一发的整列 409 刻意相反，也与 `records.py:recent_turns` 的判定读相反
（那一枚是 409，理由是脏 `role` 会被回灌进模型的上下文）。服务层夹取的是**比较值**而不是谓词上界
（`ordinal` 是 `Integer`，`> 2**63` 在 SQLite 撞绑定期 `OverflowError` ⇒ 500，在真 MySQL 的 `INT` 列上
匹配空集，两种下场都不是「翻到头」）；`page_size < 1` 与非整数的 `after_ordinal` 抛裸 `ValueError`
⇒ 500，同上一节，HTTP 侧不可达。

### GET /v1/qa/messages/{message_id}/trace

读回某一条消息的**四档名次榜**，是 `qa_retrieval_trace`（迁移 `0008_qa_retrieval_trace`）在全仓
HTTP 面的第一枚读端，也是「一次问答的在线归因」对外的那一半。它补的是这一格缺口：此前只有
离线消融（要重跑才知道），没有在线归因（看一眼就知道）——「答案错而文档其实已经召回」与
「文档根本没召回」在今天长得一模一样。

- 身份：需要（`x-tenant-id` + `x-user-id`）
- 成功状态码：`200`（这一条压根没有榜仍是 200 + `stages: []`）

```bash
curl -si 'localhost:8000/v1/qa/messages/42/trace' -H 'x-tenant-id: 1' -H 'x-user-id: 9'
```

路径参数：

| 参数 | 类型 | 边界与语义 |
| --- | --- | --- |
| `message_id` | int | `1..BIGINT`。**不带 `strict=True`**（路径值永远是字符串，带 strict 会让 `/7` 恒 422），与 `api/fields.py` 那族同一条理由。`0` / 负数 / 非十进制 / 超 BIGINT 一律 422 而不是业务未命中——最后那一格是硬的：超界整数绑进谓词在 SQLite 上撞驱动层 `OverflowError`（⇒ 500），在真 MySQL 的 `BIGINT` 列上匹配空集，两种下场都不是「没有这一条」。服务层另有一道把**合法 BIGINT 内但不可能是主键**的值翻成与跨 owner **同一句** 404 |

**没有查询参数，也没有分页。** 一屏最多 40 行 = 四档 × 榜宽 10（`services/retrieval/trace.py:TRACE_WIDTH`），
上界由**写侧**的榜宽定死而不是由调用方挑，所以 `page_size` / 游标在这里没有对应物；读端拿到超过
上界的行会抛 `AssertionError`（那是「库里有人绕过了写侧」的读数，静默截断会被读成「榜本来就短」——
`CLAUDE.md` 规矩 12 那一族）。要收窄这张榜，加的是「只看某一档」的过滤器，不是游标。
**`TRACE_WIDTH` 与 `CANDIDATE_WIDTH` 是两件事**：后者是「送进重排多少候选」的检索旋钮，
前者是「每档留几名」的留痕宽度，两枚常数不共用。

`data` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `message_id` | int | 回显路径里那一枚坐标。不是新信息，但它是客户端把回执配回请求的唯一句柄，且与 `done` 帧的 `message_id` 同值 |
| `request_id` | string \| null | 那一行 `qa_message.request_id`（自 `0009_qa_message_request_id` 起在场）。榜只认 `message_id`、日志只认 `request_id`，缺这一格两侧就没有对方的坐标。**`null` 原样交**：它说的是「这一行落地时还没有那一列」（迁移前的历史行），翻成空串就是无中生有；界面按「null 画成未记账」而不是 0/空串 |
| `stages` | array | 四档榜，按**到达序** `dense → sparse → fused → reranked`（不是 `stage` 的字母序，也不是分数序）。库里缺哪档就没有哪一档——补一个空档等于宣称「这一档跑过而里面一个都没有」 |

每档固定三格（**元素内部没有机器闸**，同上一节）：

| 元素字段 | 类型 | 说明 |
| --- | --- | --- |
| `stage` | string | `dense` / `sparse` / `fused` / `reranked` 四档之一。这一列是 `VARCHAR` 不是 ENUM（0008 的口径三），所以库里不会有被折叠的空串；若有人经库外写入塞进第五个名字，读端**原样交出**并排在已知档之后——这是回显读，判派归界面 |
| `truncated` | bool | 这一档是否被榜宽截掉过。`false` 说的是「榜上就是全部」，`true` 说的是「第 10 名之外还有东西」。归因话术的分界全在这一格：榜被截过时**不许**说「这块没被召回」，只能说「不在前 10」——两句话指向不同的旋钮 |
| `entries` | array | 这一档的名次元素，按 `ordinal` 升序。空档不产出（该档根本没行） |

每个名次元素固定三格：

| 元素字段 | 类型 | 说明 |
| --- | --- | --- |
| `ordinal` | int | **本档内**名次，从 **0** 起。它是当时的到达序，读端不再排一次——在这里重排会把「榜被截过」与「榜本来短」洗成同一格。档与档之间不可比：`dense` 的第 3 名与 `reranked` 的第 3 名没有换算关系 |
| `chunk_id` | bigint | 块的 id。**只有 id 与名次，没有标题也没有正文**：正文走 `services/retrieval/citations.py:load_citations` 那条已在权限闸后的回查通路。把正文复制进这张表等于开第二个泄露面——本表只有 owner 谓词、**没有 ACL 谓词** |
| `kept` | bool | 这一块最终进了提示词。取自答案的引用清单而不是检索层（检索层不知道自己后来被摘掉谁：权限、索引漂移、预算都会整段撤块），所以「召回了而没进上下文」在这一列上是读得出来的——那正是本端点存在的理由之一。不变式：**凡 `kept=true` 的块必在 `reranked` 档里**，钉它的用例是 `tests/test_qa_trace_persistence.py::test_a_kept_row_is_always_inside_the_reranked_board` |

三段只在读侧成立的口径：

- **归属判定排在任何榜读之前**，且**不判 `role`**。四种读不到的事实（坐标不存在 / 是别人的 /
  **另一租户的合法主体拿着本租户的坐标** / `owner_id` 已被级联抹平）一律同一句 404
  `消息不存在`，同一码同一 `detail`。问题行与答案行在这一枚端点上同形——若问题行 404 而答案行
  200，这两者本身就是「这是问题还是答案」的读数，而那不该由一枚按 id 直取的门读出来。
  与 `qa_sessions` 那句「会话不存在」**同族不同句**：客户端传的确实是不同的东西，并成一句反而
  读不出「哪个 id 填错了」。
- **跨租户这一支经 HTTP 打得到**（本格现量否证）：用另一租户自己的合法主体（`x-tenant-id` 与
  `x-user-id` 自洽，所以过得了身份接缝）拿本租户的消息坐标过来，谓词回 404。这一发否证的是
  上一节（`### GET /v1/qa-sessions/{session_id}/messages`）与 `api/qa_sessions.py` 口径三原先那句
  「跨租户那一支经 HTTP 不可达」——它只在「改头」这个形状上成立，那个形状仍回 403
  （本文件错误码表 `not_found` 行与上一节已同步收窄）。**两句话不许合并**：403 说的是身份
  没建立，404 说的是这条榜不归你。
- **「没有榜」与「榜是空的」同形，且该同形**（200 + `stages: []`）：agent 那条链压根不产榜、
  拒答交空榜、榜被整张表清空（它是派生数据，这正是它**能**为派生数据的理由——清空之后问答链
  一字不变，判据
  `tests/test_qa_trace_persistence.py::test_a_clearing_of_the_trace_table_leaves_the_next_turn_untouched`
  与同文件那句「摘掉榜写者之后答案链的断言逐条照旧」）。
  分得开的那一格在 `qa_message.refusal_reason` 上，那是上一节已经交出的列。

可能的失败：

| 状态码 | code | 触发条件 |
| --- | --- | --- |
| `401` | `unauthorized` | `IDENTITY_SOURCE=disabled`（默认），或 `trusted_headers` 档缺两个身份头之一 |
| `401` | `session_expired` | `IDENTITY_SOURCE=session` 而未带 / 已过期 / 已撤销 `kb_session` cookie（三者同句） |
| `403` | `permission_denied` | 身份层两句（`x-user-id` 不存在 / 跨租户改头），与上一节同族 |
| `404` | `not_found` | **服务层四种事实同句「消息不存在」**：坐标不存在 / 跨租户 / 是别人的 / `owner_id` 已被级联抹平（`qa_session.owner_id` 是 `ondelete="SET NULL"`）。另有一支同句同码：**合法 BIGINT 内但不可能是主键**的越界整数在谓词之前就被判掉（`services/qanswer/traces.py:read_retrieval_trace`）。与 `reads.py:_require_own_session` 同一族——同一枚归属判据在写侧与读侧长成同一个形状，否则「这个 id 存在但不属于你」在两个端点上给出不同的话，就又是一台存在性预言机 |
| `422` | `validation_failed` | `message_id` 非正 / 非十进制 / 超 BIGINT。带 `meta.problems`，不回显提交值 |
| `500` | `internal_error` | 未知异常。另有两格**刻意不是** 4xx：非整数的 `message_id` 抛裸 `ValueError`（越过 pydantic 逃出来就是我方 bug，规矩 21）；榜行数越上界抛 `AssertionError`（库外写入，见上） |

这一发**没有 409 也没有分页**：本模块只读，且读的是一张**没有枚举列**的表（`stage` 是
`VARCHAR`），所以 `CLAUDE.md` 规矩 11 那两种坏法在这里都不可达——归属那次窄读只取
`id` 与 `request_id` 两枚标量列，`qa_message.role` 根本不过行（不读就同时避开两种坏法）。
零新提交点：读端全程不碰事务，`tests/test_app.py::_COMMIT_QUOTA` 里**没有**这一枚路径，
且那是想要的行为——补表项等于批准，只读端点不需要批准。

状态：**替身级已绿**（`tests/test_api_qa_trace.py` 与 `tests/test_qa_trace_persistence.py`）；
**真 MySQL 8.4 一档 2026-12-23 起有读数**——`tests/test_qa_trace_mysql.py` 十四发（库形状、两跳级联、
折叠四格、写者与提交、域与精度），默认受 `RUN_INTEGRATION` 门控而 skip。**但那十四发不经 HTTP**
（服务层与 ORM 直调），所以「榜经 HTTP 在真库上读得回来」这句话**今天仍无读数**，
真进程栈（`*_server.py` 那一族）也仍零——上面那格「规矩 11 的两种坏法在这里不可达」
在真库上量的是 `varchar(16)` 的落库与 1406，不是 HTTP 读端。
画面侧的读数见 `docs/demo/16-qa-trace.png` 与 `docs/progress/p8-round3.md` 格 27
（DOM / 库回读 / 引用清单三向逐字对上，同一次问答的两行盖同一枚 `request_id`）。

### POST /v1/search

混合检索的 HTTP 入口：一句话 → 若干条**可引用**的命中（dense + BM25 → RRF 融合 → 重排 →
MySQL 回查引用）。链路本身早就在 `services/retrieval`，缺的是装配点——`retrieve_by_text` 此前
只有一个消费者（Agentic 那条工具路径 `services/agent/tools/kb_search.py`；
2026-12-15 之前这里点名「机器人」，那是既有误标——它讲的是工具决策环，与 IM 机器人入口无关）。

- 身份：需要（`x-tenant-id` + `x-user-id`）
- 成功状态码：`200`

JSON 请求体。**没有任何主体、部门、标签字段**——`kb_ids` 说的是「在哪些库里找」，
「这个人能看什么」永远不由调用方携带：

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `query` | 是 | 1 到 512 个字符。上界与 Agentic 那条工具路径共用同一个常量（`MAX_QUERY_CHARS`），两处各写一份迟早分叉 |
| `kb_ids` | 否 | 正整数数组。缺省（或空数组）= 此人主体集可见的**全部**库 |
| `top_k` | 否 | 1 到 50（`CANDIDATE_WIDTH`）。缺省取档位的 `rerank_top_n`（全局默认 5） |
| `exclude_document_ids` | 否 | 正整数数组，把结果里属于这些文档的命中排掉 |

两个 id 数组的元素**严格**是整数：`kb_ids: [true]`、`["1"]`、`[1.5]` 一律 422，不是「折算成 1」。
这一层不是风格——`list[int]` 的宽松模式会把 JSON 的 `true` 静默变成整数 `1`，于是服务层那道
专门挡布尔的闸门拿到的是一个已经合法化的 int，「一个布尔顶替一个库 id」就没有拦截点。
上界 `2**63-1` 同 `POST /v1/documents` 的 `kb_id`。

```bash
curl -si -X POST localhost:8000/v1/search \
  -H 'x-tenant-id: 1' -H 'x-user-id: 7' -H 'content-type: application/json' \
  -d '{"query":"国内差旅报销标准","kb_ids":[1],"top_k":3}'
```

`data` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `chunks` | array | 命中列表，按最终次序，条数 `<= top_k`（可以更少，被摘掉的不补） |
| `dense_hits` | int | 稠密路召回条数（重排**之前**） |
| `sparse_hits` | int | BM25 路召回条数（重排**之前**） |
| `fused_candidates` | int | RRF 融合后送进重排的候选数 |
| `acl_dropped` | int | 索引表达式放行、结果侧主体判据拦下的条数（索引与服务端行为不一致的证据） |
| `degraded` | array<string> | 答案口径变了的证据，**空数组才是「链路完全按预期跑完」** |
| `dropped` | object | 引用层的丢弃分布 `{原因: 条数}`，**只有条数、没有 id** |

四个计数是召回账，`chunks` 是成品：`len(chunks)` 通常小于它们，差值依次来自
「重排截断 → `top_k` 截断 → 引用层摘除」，最后那一段由 `dropped` 单独说话。

`degraded` 有七档，各有归属、不互相顶替（规矩 10）：`dense_unavailable`（没向量或稠密路失败，
只有 BM25）、`sparse_unavailable`（BM25 路失败，只有向量近邻）、`acl_dropped`（见上一行的计数）、
`rerank_unavailable`（档位没配重排模型，次序来自融合）、`rerank_failed`（重排调用失败，退回融合序）、
`rerank_trimmed`（重排返回条数少于问它的候选数）、`rerank_untrusted`（重排的下标或分值不可信，整份作废）。
**前三档里 `dense_unavailable` 是「上游 embedding 打不通」的那一个**——它不是拒答，
响应照常 200，只是排序质量变了，所以看板要读这一列而不是只读状态码。

`dropped` 的八个键与 `degraded` 同理各有处置：`missing`（真源里没有那行）、
`tenant_mismatch`、`chunk_inactive`、`version_inactive`、`document_deleted`、
`acl_revoked`（撤销还没同步到索引）、`text_drift`（有人改了正文没重嵌）、
`row_unreadable`（写路径放进过枚举外的 `kind`）。没被摘过就是 `{}`。

`chunks` 的每一个元素固定十个字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `chunk_id` | int | 分块行 id，也是索引主键 |
| `document_id` | int | 所属文档 |
| `version_id` | int | 命中的那个版本（不是 `document.current_version_id` 的别名，是实际索引的那一版） |
| `ordinal` | int | 版本内序号，从 0 稠密 |
| `kind` | string | 分块类型，**原始字符串**而非枚举名 |
| `title` | string | 文档标题，来自 MySQL |
| `score` | number | **必须与 `source` 一起读**：`reranked` 时是模型相关性分，`fused` 时是 RRF 融合分——两个量纲，别跨响应比大小 |
| `source` | string | `"reranked"` 或 `"fused"`，即 `score` 的解释列 |
| `snippet` | string | 正文前 240 个字符 |
| `snippet_truncated` | bool | 是否被截断。缺了它，用户会把半截正文读成全文 |

四条不显然的口径：

- **正文与标题来自 MySQL，不来自索引**。只读索引会给出一篇**已删除文档**的正文（集合里没有标题列，
  而权限表达式不含软删谓词）。命中一律过 `load_citations`，与问答用的是**同一份判据**，
  于是「`/search` 召得回而 `/chat` 引不了」这种分叉在结构上不存在。
- **`top_k` 是端点侧截断**，不写进检索配置。档位的 `rerank_top_n` 在调用方配置**之后**套用，
  塞进去会被静默顶掉：客户端说 3 条、档位说 5 条，响应给 5 条且全程零报错。
- **丢弃只报分布、不报 id**。被摘掉这件事本身就泄露了那行的存在，所以 `dropped` 里没有任何
  `chunk_id` / `document_id`；逐条坐标进 `citation_drop` 事件（日志侧），不进响应。
- **`visibility` 与 `principals` 不外发**。后者是「谁能看这篇」的答案，检索端点没有资格回答它。
  与 `GET /v1/whoami` 不回主体串是同一条判据，这里更硬。

可能的失败：

| 状态码 | code | 触发条件 |
| --- | --- | --- |
| `401` | `unauthorized` | `IDENTITY_SOURCE=disabled`（默认），或 `trusted_headers` 档缺两个身份头之一 |
| `401` | `session_expired` | `IDENTITY_SOURCE=session` 而未带 / 已过期 / 已撤销 `kb_session` cookie（三者同句） |
| `403` | `permission_denied` | 身份展开失败（五档两句）；或主体集为空/不合法（检索自己挡的） |
| `422` | `validation_failed` | `query` 缺失或超 512 字符；`top_k` 越界；id 数组元素非严格正整数；体不是合法 JSON |
| `500` | `retrieval_config_error` | 档位与集合维度对不上、候选宽度窄于最终条数等配置矛盾。**烧 embedding 之前**就能判出来 |
| `500` | `index_shape_error` | 索引返回值形状漂移。不重试、不降级 |
| `502` | `retrieval_unavailable` | 索引侧失败（dense 与 BM25 两路都没回来）。**与「召回为空」刻意不同**：空结果是 200 |
| `500` | `internal_error` | 未知异常 |

`retrieval_unavailable` 与 200 + 空 `chunks` 的这条分界是承重的：把「索引挂了」返回成空集，
生成层会读成「知识库里没有这个内容」并触发拒答——基础设施故障被伪装成内容缺失，
而拒答话术让用户去改提问。同理，Embedding 上游打不通**不是** 502：那一路退 BM25 并记
`degraded: ["dense_unavailable"]`，用户仍拿到一份可用的结果。

### GET /v1/users

按租户列出现役账号（`deleted_at IS NULL`），`id` 升序 + 整数游标。2026-12-16 步 C' 落地，
是 `user.password_hash` 之外那几列的第一个 HTTP 读者。

- 身份：需要（`x-tenant-id` + `x-user-id`）
- 成功状态码：`200`（空页仍是 200 + `users: []`）

```bash
curl -si 'localhost:8000/v1/users?page_size=100' -H 'x-tenant-id: 1' -H 'x-user-id: 9'
```

查询参数与 `GET /v1/departments` **逐字同形**（同两个参数、同默认值、同上下界、同 ASC +
`after_id` 的方向），差别只在游标键是 `user.id`。

`data` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `users` | array | 本页用户元素，按 `id` **升序**。空页是 `[]`，不是缺键 |

每行固定六列。**`user` 表上另有四列画像与 PII 一律不外发**：`phone_digest`、`phone_last4`、
`email_digest`、`avatar_url`——它们在 `src/` 里**既无写者也无读者**（判据：
`grep -rn "phone_last4\|avatar_url\|phone_digest\|email_digest" src/kb --include="*.py"` 只命中
`core/crypto.py` 的一个同名纯函数与三处 docstring 提及，没有一条 SQL 摸过这些列）。
名册写端也**不收**它们，所以「建一个人」今天建立的是标识与档位，不是画像。

| 元素字段 | 类型 | 说明 |
| --- | --- | --- |
| `user_id` | int | 用户行 id，也是游标坐标，同时是 `PUT /v1/users/{user_id}` 的坐标 |
| `username` | string | 登录标识（入库时已 strip + lower，见下面写端那一节） |
| `display_name` | string \| null | 展示名 |
| `role` | string | `member` / `dept_admin` / `kb_admin` / `auditor` / `super_admin` |
| `status` | string | `active` / `disabled` / `left` |
| `primary_dept_id` | int \| null | 主部门坐标。**它不参与权限判定**——读侧是无条件并入的（见 `### PUT /v1/users/{user_id}/departments` 第二条口径） |

`meta` 字段同 `GET /v1/departments`（`has_more` / `next_after_id`，同一条空页与末页规则）。

三条只在读侧成立的口径：

- **不设角色闸**，且这一枚比部门树更需要把代价说白：它交出的不是「组织长什么样」而是
  「公司里有谁、叫什么、什么角色」——**PII 与角色分布两份情报**。今天的口径把它算作登录用户可见
  （界面上的选人框本来就要列人），代价点名写在 `.claude/rules/acl.md`。收紧时改的是
  `services/roster/users.py` 里那句裁决加本节。
- **`role` / `status` 两列走 `cast(..., String())` 窄读，脏值原样回显**。这一条与
  `GET /v1/documents/{document_id}/acl` 的「整列 409」**刻意相反**，且相反是判定：脏授权的处理是
  「撤掉那条」，而 `DELETE` 不读 `principal_type`，所以 409 只是拦住一次读；脏账号的处理是
  「PUT 覆盖掉它」，而 PUT 的坐标**只能从这份列表拿**——列表在这里炸掉，管理员就再也够不着那一行。
  报错挡住修数据的路，是这一族最贵的静默。
- **不给 `total`、不 join 部门**。列表交坐标，归属那一格在
  `GET /v1/users/{user_id}/departments`（`user_id` 一个人一发，N+1 的形状在这里是**特性**：
  要归属的人永远是已经点进去的那一个）。

可能的失败：

| 状态码 | code | 触发条件 |
| --- | --- | --- |
| `401` | `unauthorized` | `IDENTITY_SOURCE=disabled`（默认），或 `trusted_headers` 档缺两个身份头之一 |
| `401` | `session_expired` | `IDENTITY_SOURCE=session` 而未带 / 已过期 / 已撤销 `kb_session` cookie（三者同句） |
| `403` | `permission_denied` | 身份层两句（不存在 / 跨租户 / 已软删 同句；停权与脏 `status` 同句），各族内部逐字相同，见错误码表 `permission_denied` 行 |
| `422` | `validation_failed` | `page_size` / `after_id` 任一越界或非整数，形状判据同 `GET /v1/departments` |
| `500` | `internal_error` | 未知异常 |

没有 404（不吃坐标），也没有 409——两枚枚举列是**窄读 + 原样回显**，脏值挡不住这一发。

### POST /v1/users

建一个**带口令**的账号。2026-12-16 步 C' 落地，是 `user.password_hash` 那列在全仓的第一个写者
（此前它只有读者：`services/auth/login.py` 拿它验口令，而没有人能填它）。

- 身份：需要（`x-tenant-id` + `x-user-id`）
- 成功状态码：`200`（`created` 与 `already` 都是 200，同 `POST /v1/departments` 那条理由）

```bash
curl -si -X POST localhost:8000/v1/users \
  -H 'x-tenant-id: 1' -H 'x-user-id: 9' -H 'content-type: application/json' \
  -d '{"username":"chen","password":"qian-ji-1234-above","display_name":"陈","role":"member","primary_dept_id":3}'
```

请求体字段：

| 字段 | 类型 | 默认 | 语义 |
| --- | --- | --- | --- |
| `username` | string | 必填 | 1..64 字符。服务层再做 strip → **lower** → 字符集 → 列宽，**入库的是处理后的串**：判据顺序是先 strip 再比长度（否则 64 字符加一个尾随空格会被判成「超长」，而真实原因是那个看不见的空格）。字符集见 `_USERNAME_PATTERN`：**首字符只允许 `[a-z0-9]`**，其后允许 `[a-z0-9._@-]`。首字符排除 `._@-` 是判定——那四个起手会让一个登录长跑成相对路径或一个 flag，而这两类东西在日志与 shell 里有自己的含义 |
| `password` | string | 必填 | pydantic 只管 1..512（`PASSWORD_MAX_CHARS`）；**下界 12 住在服务层**（`PASSWORD_MIN_CHARS`）。不在 `Body` 上再写一遍 `min_length=`：那会把一条口令策略变成两份真值来源，而改口令策略的人只会去看一处。口令**不落库、不进日志、不进响应**，落库的是 `hashlib.scrypt` 的自描述串 |
| `display_name` | string \| null | `null` | ≤128 字（`DISPLAY_NAME_MAX_LENGTH`） |
| `role` | string | `member` | 五档之一。**非法值在 HTTP 侧由 pydantic 拒**（422 + `meta.problems=[{"field": "body.role", …}]`，`reason` 列出允许值而**不回显提交值**）；服务层那句「`role` 只能是 … 之一」是给 CLI 与运维脚本的下游闸，从本端点今天不可达 |
| `primary_dept_id` | int \| null | `null` | 建号时就收，让「建一个人」在名册里是一发而不是三发。它**不建成员关系行**——主部门是「这个人主要算哪一份」，归属是「他还在哪些部门」，两件事各有写入口 |

八键。`PUT /v1/users/{user_id}` 回的是**逐字同一张表**，门禁按「锚点后紧挨的那张表的第一列」
对拍实际响应键集，所以那张表在下面一节又写了一遍——**重复是被门禁逼出来的，不是抄漏**。

`data` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `result` | string | `created` / `already` |
| `user_id` | int | 新建或已存在那一行的 id |
| `username` | string | 库里那一行的登录标识 |
| `display_name` | string \| null | 同上 |
| `role` | string | 同上 |
| `status` | string | 同上。新建恒为 `active`（本端点不收 `status`，停权属 PUT） |
| `primary_dept_id` | int \| null | 同上 |
| `sessions_still_active` | int \| null | **本端点恒为 `null`**：新账号没有票可言，撞唯一键那一支也没有。三档语义见 PUT 那一节 |

四条口径：

- **`already` 那一支不比口令**。比了它就是一枚「用户名 + 口令对不对」的探针，绕开
  `services/auth/login.py` 的全部设计（三支同句、每支恰好一次 scrypt、停权排在口令之后）。
  这一支照样付 **0 次** scrypt 也是安全的：它不出「对不对」，只出「这个用户名在不在」，
  而这句对已经过完角色闸的人本来就可答（`GET /v1/users`）。
- **两枚角色闸，按 `role` 取值说话**：`require_roster_admin`（放行 `kb_admin` / `super_admin`）
  先跑；当 `role` 不是默认的 `member` 时再过 `require_role_admin`，那一枚**只认 `super_admin`**。
  「建号建到非默认角色也算设定角色」是同一条闸的两次兑现，不是两条规则。
- **重放判定与那条唯一键逐字同宽**：`_find_username` **不过滤** `deleted_at`，因为
  `uq_user_tenant_username` 是 `(tenant_id, username)` 且不含软删列——一个墓碑仍然占着这个名字。
  加了过滤就是「预检说没有、插入撞 1062」那一族（步 AE 的去重窗口是同一条教训：判据与索引不一致时，
  **红的方式取决于引擎而不是取决于语义**）。命中墓碑时报的是 409
  （`username_reserved_by_deleted_user`）而不是 `already`，也不是 422：`already` 会让调用方以为
  拿到了一个人，而紧接着的 `resolve_user` 会对同一个 id 报 404——同一个名字在一发请求里既「已存在」
  又「不存在」是账面自相矛盾；422 则把责任推给客户端，而他没有填错任何东西。
- **这一发每次付一次 scrypt**（本机读数约 74ms，生产机未量）。它与 `POST /v1/auth/login` 是同一枚
  成本，但**2026-12-22 落地的滑动窗不覆盖它**——窗只装在登录那一发（键是「登录主体」这个语义，
  建号的主体是操作人而不是登录者，共用一枚窗会把管理员的正常批量建号算进登录额度）。
  所以这条通路的 CPU 放大面今天**只有 `require_roster_admin` 排在最前**（不够格的人与「这个名字
  已在账上」那一支都烧 0 次 scrypt）加部署层，
  那条硬前置在这里同样成立且没有换词：**进程与界面都不得直接暴露公网**（见「身份来源」那一节）。

可能的失败：

| 状态码 | code | 触发条件 |
| --- | --- | --- |
| `401` | `unauthorized` | `IDENTITY_SOURCE=disabled`（默认），或 `trusted_headers` 档缺两个身份头之一 |
| `401` | `session_expired` | `IDENTITY_SOURCE=session` 而未带 / 已过期 / 已撤销 `kb_session` cookie（三者同句） |
| `403` | `permission_denied` | 身份层两句（五档）；或角色闸的三种下场（操作者查无 / 角色不够 / 库里 `role` 的值不认识）——**两族各自同句而不互相合并**，与三枚授权端点同形。`role` 非 `member` 时是第二枚闸（只认 `super_admin`）拒的，话术相同 |
| `409` | `conflict` | 两种：`username_reserved_by_deleted_user`（这个名字属于一个已软删的账号）；`closure_self_row_missing`（`primary_dept_id` 指向的部门缺闭包自反行） |
| `422` | `validation_failed` | **两侧都有**（形状差别见「错误码」那节）。pydantic 侧带 `meta.problems`，且**绝不回显口令**：`username` 非串 / 空 / 超 64；`password` 空或超 512；`display_name` 非串或超 128；`role` 不在五档内；`primary_dept_id` 非整数。服务层侧不带 `meta`：strip 后为空（`"   "` 在 pydantic 是合法的，`min_length=1` 数的是字符数）；字符集外或首字符不是字母数字；`password` 短于 12（**这一支排在任何一次 scrypt 之前**——不是省 CPU，是不让一个注定被拒的请求付 74ms）；`primary_dept_id ≤ 0` 或超 BIGINT；`primary_dept_id` 指向本租户外 / 已软删的部门（那句点名最小的坏 id） |
| `500` | `internal_error` | 未知异常 |

**第一个账号建不出来**：本端点自己就要 `kb_admin`，而 `user` 表在全仓零写者的那段时间里，
`super_admin` 只能由 `src/kb/processes/bootstrap.py`（同轮步 D' 的 CLI）落。所以「一个空库能不能
靠 HTTP 面自举」的答案是否——这也是 `README.md`「端到端冒烟」那一节照抄仍不通的同一个原因。

### PUT /v1/users/{user_id}

全量替换一个人的档位四格（`display_name` / `role` / `status` / `primary_dept_id`）。
2026-12-16 步 C' 落地，是**写停权那一刻撤销全部现役会话**这件事在全仓的第一个兑现点
（此前它挂在「等 P7 通讯录那轮」，而那轮已于 2026-12-15 换成自建名册这一轮）。

- 身份：需要（`x-tenant-id` + `x-user-id`）
- 成功状态码：`200`（`unchanged` 也是 200——「一字未改」不是错误）

```bash
curl -si -X PUT localhost:8000/v1/users/12 \
  -H 'x-tenant-id: 1' -H 'x-user-id: 9' -H 'content-type: application/json' \
  -d '{"display_name":"陈","role":"member","status":"left","primary_dept_id":3}'
```

请求体字段：**四格全部必填**。省略任何一格都是 422，这是判定而不是不便——
一发只带 `{"display_name": "张三"}` 的请求会把那个人**静默降成 `member` 并静默激活**。
`null` 是合法值，缺键不是（钉住这一条的是
`tests/test_api_roster.py::test_the_put_body_needs_every_one_of_its_four_fields`）：

| 字段 | 类型 | 语义 |
| --- | --- | --- |
| `display_name` | string \| null | ≤128 字；`null` 清空 |
| `role` | string | 五档之一；**变了才算改角色**（见下面第三条口径） |
| `status` | string | `active` / `disabled` / `left` |
| `primary_dept_id` | int \| null | `null` 清空主部门 |

八个键与 `POST /v1/users` 同名同序，差别只在 `result` 取 `updated` / `unchanged`，
以及 `sessions_still_active` 真的会给出数（三档语义见下面第二条口径）。
回显的是**回读**出来的库内值，不是提交值。

`data` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `result` | string | `updated`（写掉了至少一格）/ `unchanged`（四格加推导出的 `left_at` 一字未改）——**两者都是 200** |
| `user_id` | int | 回显坐标 |
| `username` | string | **原样回显，因为这一发碰不到它** |
| `display_name` | string \| null | 写完的现值 |
| `role` | string | 写完的现值 |
| `status` | string | 写完的现值 |
| `primary_dept_id` | int \| null | 写完的现值 |
| `sessions_still_active` | int \| null | 与 POST 那一发不同，这里**会有数**：`null` 表示这一发没做撤销，见下面第二条口径 |

八条口径（第八条是 2026-12-17 步 D' 添的；它排在末尾**不是**因为它最不重要，
而是这份清单里有别处按序号互指，插在中间会把那些指针全部弄歪）：

- **碰不到 `username`，也碰不到 `password_hash`**。改名会让历史审计指向错的人；口令的建立与修改
  是独立一格（`POST /v1/users` 建的时候写一次，此后没有任何通路再写它——想改只能直接写库）。
  所以响应字段表里也不出现这两列。
- **`sessions_still_active` 的三档**：`null` = 这一发**没做撤销**（写完仍是 `active`）；
  `0` = 撤销跑过且清干净；**非 0** = 撤销那一刻之后又有现役会话在场。最后一档是**结果读数而不是
  「竞态已排除」**——它说的是「窗口里又有人登进来了」，要判的是「那发登录该不该被拒」，
  而不是「撤销是不是漏了」。`unchanged` 那一支也可能回 `0`，读起来像「什么都没做但撤了票」，
  这是刻意的（下面第四条）。
- **不许改自己的 `role`，也不许把自己切到停权档** ⇒ 409（`self_change_refused`）。判据不是
  「防误操作」这种软理由，而是一条会锁死通路的硬事实：`require_role_admin` 的放行集只有
  `super_admin`，所以唯一的 super_admin 一旦降级或停用，**整个租户再没有人能满足那道闸**，
  而恢复它需要直接写 MySQL；停用还叠加第二层——他自己立刻登不进来（`services/auth/login.py`
  停权那一支），连「让他自己改回来」都没有。两个条件不对称是有意的：`role` 只看**变了没有**
  （super_admin 把自己写成 super_admin 是无操作，不该因为「这一格里有 role」就挡住），
  `status` 只看**写完是不是停权档**（撤销自己不把管理员锁死：票已无效，而闸读的是 `user.role`
  那一列，不看票）。
- **撤销排在写之后，且不看 `changed`**。一个人已经是 `left` 时再 PUT 一次 `left` 会走到撤销那一支，
  于是 `result=unchanged` 而 `sessions_still_active=0`——这是判定：判据是「写完他在不在停权档」，
  不是「这一发改没改字节」。「改状态才撤销」会漏掉那类账面未动而票还活着的形状。
- **`left_at` 由 `status` 推导，客户端不能直接写它**：那一列单独可写就会造出
  「`status=active` + `left_at` 非空」这一行——读侧按四条痕迹停权，于是那个人**永远登不进来而界面
  显示在职**。让它只能被推导，这一格在 API 面上就不存在。三档推导是：`left` ⇒ 库里为空时写现在，
  非空则**保留原时刻**（离职日期是事实，重放一次不该把它推到今天）；`disabled` ⇒ **不碰**它
  （停用是可逆档，而 `left_at` 的语义是离开组织的时刻）；`active` ⇒ **清成 `null`**
  （写回在职就是把「离职时刻」这个事实撤掉，留着它读侧仍按四档停权，就成了
  「界面在职、四档已停」那种最坏的形状）。`left_at` 的变化本身也算进 `changed`，
  所以「status 一字未改而 left_at 从空变成有值」那一发回的是 `updated`。
- **撤销写入的 `revoke_reason` 由 `status` 推导，客户端不能指定**：`left` ⇒ `departed`、
  `disabled` ⇒ `disabled`（第三个取值 `logout` 只有登出端点写）。这一格是那一列的**唯一选档地点**，
  写歪一档的症状是合规回看时「因离职被撤」与「被停用」长成同一种——规矩 10 说的「码之间不许互相
  顶替」。`user_session.revoke_reason` 今天**没有 HTTP 读端**（不做「一人多端会话列表」），
  所以它只对直接查库的运维可读。
- **回读而不是回显**（规矩 12 的「不信 rowcount」在这一层的形状是「连改了几格都不从内存推」）。
  `resolve_user` 取的是 `FOR UPDATE`：锁挡得住「别人同时改」，挡不住「别人已经改完」，
  所以末尾仍要回读。**真库那侧的锁与串行化本步未量**（替身级上 `FOR UPDATE` 是 no-op）。
  步 D' 又添了第二处锁定读（见下面第八条），那一处的真库锁形状同样**未量**，登记在
  `docs/progress/p7-round2.md` 的「留给后面」。
- **本租户最后一个**能登进来的 **super_admin 不可被停权** ⇒ 409（`last_super_admin_refused`）。
  它是上一条 `self_change_refused` **覆盖不到**的那一半：那道闸只看「操作人 == 目标」，
  所以另一个 `kb_admin` 发一发 `role` 原样写回 `super_admin`、只把 `status` 落成 `disabled`
  的 PUT，**连角色闸都不会碰**（服务层只在 `role` 真变时才补 `require_role_admin`）。
  下场与自锁死同形：零枚能满足 `require_role_admin` 的账号，恢复要直接写 MySQL。
  四条与读者相关的形状：
  - **判的是「现役」而不是「在册」**：`role=super_admin` **且** `status=active` **且** 未软删。
    已 `disabled` 的那一枚不算「别人」——纯按 `role` 数会留下「超管 X 现役 + 超管 Y 已停用」
    这种把 X 也停掉就归零的形状。库里 `status` 落在枚举成员外时**不算现役**（fail-closed 同侧，
    与上面那条「脏值不等于任何合法值」一致）。
  - **只在停权档数人**：`status=active` 那一发不多读一次，也不因此多取一把锁。
    判据是语句计数差额而不是绝对值（`tests/test_roster_users.py::test_the_super_count_read_only_runs_on_a_stopping_put`）。
  - **两枚 reason 不互相顶用**（规矩 10），且自改闸**先判**：一发既是自改又是最后一个超管的
    PUT 回 `self_change_refused`，因为「你不能动自己」是更前置的事实；界面按 reason 分别显示。
  - 判据不读 `count(*)` 而读** id 集合**且要求它**恰好等于目标自己**——「数不出别人」那种
    排除式写法在枚数上等价、在脏值行上分岔。对外只有 `user_id` 与 `wanted_status` 进 `detail`
    （只进日志），`message` 那句是人话而不是坐标。

可能的失败：

| 状态码 | code | 触发条件 |
| --- | --- | --- |
| `401` | `unauthorized` | `IDENTITY_SOURCE=disabled`（默认），或 `trusted_headers` 档缺两个身份头之一 |
| `401` | `session_expired` | `IDENTITY_SOURCE=session` 而未带 / 已过期 / 已撤销 `kb_session` cookie（三者同句） |
| `403` | `permission_denied` | 身份层两句（五档）；或角色闸的三种下场。**改角色时是 `require_role_admin`（只认 `super_admin`）拒的**，话术与前者逐字相同 |
| `404` | `not_found` | `user_id` 不存在 / 属别的租户 / 已软删，**三者同句**。软删按「不存在」处理是判定（本步没有写 `deleted_at` 的通路，而对着一个墓碑做 PUT 会写出一个「账面存在、四处读不到」的人） |
| `409` | `conflict` | 三种：`self_change_refused`（改自己的 `role`，或把自己切到停权档）；`last_super_admin_refused`（目标是本租户最后一个现役 `super_admin`，步 D' 起）；`closure_self_row_missing`（`primary_dept_id` 那一行缺闭包自反行）。前两枚的判据不对称（一枚看操作人、一枚数库里的现役行），而**同一发撞两枚时报前者**，见上面第八条口径 |
| `422` | `validation_failed` | **两侧都有**（形状差别见「错误码」那节）。pydantic 侧带 `meta.problems`：四格任一**缺键**（PUT 没有默认值，见上面入参段）；`role` / `status` 不在成员内；`display_name` 非串或超 128；`user_id` 读不出整数；`primary_dept_id` 非整数。服务层侧不带 `meta`：`user_id ≤ 0` 或超 BIGINT（`UserIdPath` 的 `gt=0/le=BIGINT` 其实已在 pydantic 挡掉，服务层那一支是给 CLI 的下游闸）；`primary_dept_id ≤ 0` 或超 BIGINT；`primary_dept_id` 指向本租户外或已软删的部门（**引用不可用是 422，路径坐标读不到才是 404**） |
| `500` | `internal_error` | 未知异常 |

库里 `role` 或 `status` 落在枚举成员外时，`resolve_user` 回的是**那个脏串本身**（窄读 + 原样回显，
同 `GET /v1/users`）。它因此不会被这一发当成「没改」：脏值与任何合法值都**不等**，
所以必须走角色闸——**fail-closed 而不是顺手认不出就算通过**，后者等于让一行脏数据把设角色的闸绕开。

### GET /v1/users/{user_id}/departments

读一个人归属于哪些部门，外加他的主部门。2026-12-16 步 C' 落地，是
`department_membership` 的第一枚读者（那张表此前只有 `build_closure` 一类的测试写法碰过）。

- 身份：需要（`x-tenant-id` + `x-user-id`）
- 成功状态码：`200`（没有任何归属也是 200 + `departments: []`）

```bash
curl -si localhost:8000/v1/users/12/departments -H 'x-tenant-id: 1' -H 'x-user-id: 9'
```

三键，且**没有 `meta`**——这一发不分页，上界由写端那侧的 100 保证。

`data` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `user_id` | int | 回显坐标 |
| `primary_dept_id` | int \| null | 来自 `user.primary_dept_id`，**不来自边表** |
| `departments` | array | 归属元素，按 `department_id` **升序** |

每个元素四键：

| 元素字段 | 类型 | 说明 |
| --- | --- | --- |
| `department_id` | int | 部门坐标 |
| `name` | string | 部门名 |
| `level` | int | 深度，顶级为 1 |
| `is_primary` | bool | **渲染期从 `user.primary_dept_id` 现推**（`entry.department_id == primary_dept_id`），与 `department_membership.is_primary` 那一列**无关**——那一列今天没有任何写者，它的形状与去处写在 `.claude/rules/acl.md`。在这里把它算出来而不是存过去，是为了让「主部门」在全仓**只有一个真值来源** |

三条口径：

- **不设角色闸**，与两枚列表读端同一裁决，但这一枚交出的不是「有谁」而是
  「这个人属于哪些部门」——**一张个人画像**。今天接受它的理由是界面上的「编辑归属」弹窗本来就要
  先读后写（没有读端就无法提交一份合法的替换集合）；把读关掉会让 PUT 变成只有管理员能安全调用的
  端点，而那与角色闸已经给它的定位重复。收紧时改 `services/roster/memberships.py` 那句加本节。
- **这一发取的是 `resolve_user` 的 `FOR UPDATE`，不是普通读**。判定而不是顺手：锁住锚点行以后，
  返回的「集合」与「主部门」来自同一瞬时，而这正是 PUT 要比对的两样东西——读端给出两份不同瞬时的
  快照，等于把一处不对称做成一次竞态而不是一个事实。代价点名：一枚 GET 会挡住在飞的那次 PUT
  （同一个人），名册是低 QPS 面所以接受。**另一半代价替身级看不见**：`FOR UPDATE` 在 SQLite 上是
  no-op，所以这层串行化只有真库读数能证（规矩 13），**本步未量**。
- **不判部门活**。边指向软删部门今天是不可达形状（本步没有删除部门或人的通路），
  真做删除时这一行要一并判「墓碑边是过滤掉还是标出来」——登记在同轮台账。

可能的失败：

| 状态码 | code | 触发条件 |
| --- | --- | --- |
| `401` | `unauthorized` | `IDENTITY_SOURCE=disabled`（默认），或 `trusted_headers` 档缺两个身份头之一 |
| `401` | `session_expired` | `IDENTITY_SOURCE=session` 而未带 / 已过期 / 已撤销 `kb_session` cookie（三者同句） |
| `403` | `permission_denied` | 身份层两句（五档，见错误码表 `permission_denied` 行） |
| `404` | `not_found` | `user_id` 不存在 / 跨租户 / 已软删，三者同句（与 `PUT /v1/users/{user_id}` 同一个 `resolve_user`，同一句话） |
| `422` | `validation_failed` | `user_id` 非正整数或超 BIGINT |
| `500` | `internal_error` | 未知异常 |

### PUT /v1/users/{user_id}/departments

整批替换一个人的部门归属。2026-12-16 步 C' 落地，是 `department_membership` 的**第一个写者**。

- 身份：需要（`x-tenant-id` + `x-user-id`）
- 成功状态码：`200`（集合本就等于提交值时回 `unchanged`，仍是 200）

```bash
curl -si -X PUT localhost:8000/v1/users/12/departments \
  -H 'x-tenant-id: 1' -H 'x-user-id: 9' -H 'content-type: application/json' \
  -d '[3, 7]'
```

**请求体是一个裸 JSON 数组，不是对象**（`{"department_ids": [3, 7]}` 会 422——那一格在
`tests/test_api_roster.py::test_the_membership_body_is_a_bare_list_not_an_object`）。
数组元素是 `api/fields.py:RequestId`（`strict=True` + `gt=0` + `le=BIGINT`），所以 JSON 布尔
`true` 与字符串 `"3"` 都在 pydantic 就被拒（`strict=True` 挡的是这一族最安静的形状：
Python 里 `True == 1`，非严格模式会把「把这个人挂进部门 1」写成 `true`）。
顶层 `max_length=MEMBERSHIP_MAX`（=100）：超限整批拒，不夹取。**这枚常量 2026-12-16 交付前复核
搬进了 `services/roster/memberships.py`**（原为 `api/roster.py` 的模块私有 `_MEMBERSHIP_MAX`）——
步 D' 的 CLI 绕过 pydantic 直接调服务层，判据只住在 HTTP 半边就等于没有；服务层自己也在
`replace_user_departments` 开头再判一次，两次判的是**提交进来的原始条数**而不是去重后的集合大小
（`[1,1,…]` 一百次去重成一条，而付成本的是语句条数）。`tests/test_api_roster.py` 用 `is` 钉两侧同源。

六个键；下面那张表之后再说「三个集合全部来自写后的回读」这件事。

`data` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `result` | string | `replaced` / `unchanged` |
| `user_id` | int | 回显坐标 |
| `department_ids` | array | 替换**之后**库里真有的那一组，升序 |
| `added` | array | 本次新增的坐标，升序 |
| `removed` | array | 本次删掉的坐标，升序 |
| `primary_dept_id` | int \| null | 主部门原样回显——**这一发不碰它** |

`department_ids` / `added` / `removed` 三个集合全部来自**写之后的回读**，不是提交值的集合运算
（规矩 12「不信 rowcount」在这一层的形状）。所以 `unchanged` 那一支回的是同一组数而 `added` /
`removed` 为 `[]`。

四条口径：

- **守卫次序：角色闸 → 条数上界 → 部门集合判活 → 人坐标 → 才碰写。** 先判部门集合再解析人是刻意的：
  那一步只摸 `department` 表，不透露「这个 `user_id` 在不在」，所以非管理员拿一个不存在的用户
  加一个不存在的部门，得到的仍是 403 而不是 404。上界排在角色闸**之后**、判活**之前**：
  非管理员必须先拿到 403（否则这一发变成一台「猜对角色就免检」的机器），
  而上界不需要读库，把它放在判活后面就是「先付十次点查再告对方提交太长」。
- **空数组 = 清空全部边**，是合法提交而不是 422。整批替换没有「部分成功」这一档：删与插在
  同一次 flush 里，提交点归 HTTP 层的 `get_session`。
- **清空归属 ≠ 收权。** 读侧（`services/acl/principals.py`）把 `user.primary_dept_id`
  **无条件并入**主体集，不看边表。所以把一个人的边清空而留着主部门那一格，他仍然按主部门拿到
  那一批文档的可见性。这一处不对称在界面上必须说出来，否则「移出所有部门」在管理员眼里就是
  「他再也看不到东西」——而那是错的。
- **改名册零 ACL 作业派发**，与 `services/acl/grants.py` 同事务排 `ACL_RECOMPUTE` 逐字相反。
  理由与建部门那一发同一条，也共用那里那条**改口**：不派发不等于不上效——
  主体集查询期现算，边的集合一变，下一次检索就是新形状。在册的那一半是「没有缓存可失效」，
  账写在 `.claude/rules/acl.md`「名册写端不派发」那一节，本步只兑现写端。

可能的失败：

| 状态码 | code | 触发条件 |
| --- | --- | --- |
| `401` | `unauthorized` | `IDENTITY_SOURCE=disabled`（默认），或 `trusted_headers` 档缺两个身份头之一 |
| `401` | `session_expired` | `IDENTITY_SOURCE=session` 而未带 / 已过期 / 已撤销 `kb_session` cookie（三者同句） |
| `403` | `permission_denied` | 身份层两句（五档）；或 `require_roster_admin` 的三种下场，各自同句而两族不合并 |
| `404` | `not_found` | `user_id` 不存在 / 跨租户 / 已软删，三者同句 |
| `409` | `conflict` | ①提交集合里某个部门在 `department_closure` 中缺自反行（`closure_self_row_missing`）——坐标是对的，库里那一行是坏的；②**回读发现边没有整批落库**（`membership_edges_not_applied`，`detail.department_ids` 给出缺的那几个）。第二支是 2026-12-16 交付前复核新加的：原先这种情形只记一条 warning 并回 200 `replaced`，而规矩 12 说的是「回读再判定」——读了不判等于没读，症状是端点说改成了、库里没有那条边。两支不合并是规矩 10：`reason` 分开，运维才知道该去修闭包行还是该去查这次 flush 为什么没落 |
| `422` | `validation_failed` | 体不是数组；元素非严格正整数（布尔 / 字符串 / 0 / 负数 / 超 BIGINT）；数组超过 100 项；集合里任一部门在本租户不存在或已软删（**报的是最小的那个坏 id**，一次提交挂十个部门、其中两个坏，调用方要的是「改哪一个」） |
| `500` | `internal_error` | 未知异常 |

### GET /v1/whoami

返回**当前身份的主体集规模**，用于回答「他为什么看不到这篇」的前半句，以及把
「头 → 主体集」整条链在真实库上验一遍。它是只读诊断端点，不是业务接口。
**2026-12-17 步 A-4 起它另回调用者自己的两格展示事实**（`role` / `display_name`），
并且从此多读一次 MySQL——**不取行锁**（取向与判定读、写前快照读三处相反，理由在
`services/roster/users.py` 的 `read_actor_facts`）。

- 身份：需要（`x-tenant-id` + `x-user-id`）
- 成功状态码：`200`

`data` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `tenant_id` | int | 请求头声明、且库确认此人属于该租户的租户 id |
| `user_id` | int | 此人 id（由库裁决，不是头里的串） |
| `request_id` | string | 与响应头 `x-request-id` 逐字相同 |
| `dept_count` | int | 此人所在部门数（含闭包展开） |
| `label_count` | int | 此人持有的标签数 |
| `ref_count` | int | 生效主体标识总数 |
| `role` | string \| null | 此人自己那一行的角色**原值**（成员集合见 `db/models/enums.py` 的 `UserRole`：`member` / `dept_admin` / `kb_admin` / `auditor` / `super_admin`）。**2026-12-17 步 A-4 加**，给管理端入口做条件渲染；库里查不到那一行时为 `null`。枚举外的脏值**原样交出**（不报错、也不折成 `null`——真 MySQL 上会读成空串） |
| `display_name` | string \| null | 此人自己的显示名；库里那列为空或查不到行时为 `null` |

**主体集只回计数，不回拼好的串**：`ref_count` 不是 `refs`。把拼好的 `user:7` / `dept:900` 放进响应，
等于交付一个「拿一次请求枚举某人部门与标签集合」的差分接口。上面那两格**不在**这条射程里——
它们不是集合、不是坐标、也不来自主体展开，是「我是谁」这一格自己的属性；
判据与「为什么这不重开可枚举性」三条写在 `src/kb/api/whoami.py` 模块头。
**界面按 `role` 隐藏入口不是安全**：真闸在服务端角色闸，这一格只为省掉「点了才发现被拒」。

可能的失败：

| 状态码 | code | 触发条件 |
| --- | --- | --- |
| `401` | `unauthorized` | `IDENTITY_SOURCE=disabled`（默认），或 `trusted_headers` 档两个头里缺任一 |
| `401` | `session_expired` | `IDENTITY_SOURCE=session` 而未带 / 已过期 / 已撤销 `kb_session` cookie（三者同句） |
| `422` | `validation_failed` | 头值不是纯 ASCII 十进制正整数、超 64 位、超 BIGINT |
| `403` | `permission_denied` | 此人不存在 / 属于另一租户 / 已软删 → 句一；已离职或停用 / 库里 `status` 的值认不出 → 句二 |

401 的两种下场话术**不同**（「请求未携带身份标识」指向客户端，「身份来源未启用」指向部署），
而 403 的身份层只有**两句**：同一句内部逐字相同（那几档因此不可分辨），句与句之间分得开
（理由与两句的原文在错误码表 `permission_denied` 行）。
**2026-12-16 交付前复核改口**：本行原先写「四种下场话术逐字相同」，且上面那格漏了「已离职或停用」——
`whoami` 是这一族最常被拿去冒烟的端点，那张表因此少报了一整档。这条不对称仍是刻意的。

```bash
# 默认配置下这一发必定 401
curl -si -H 'x-tenant-id: 1' -H 'x-user-id: 7' localhost:8000/v1/whoami

# 开开关之后（只在网关之后这样做）
IDENTITY_SOURCE=trusted_headers curl -si \
  -H 'x-tenant-id: 1' -H 'x-user-id: 7' localhost:8000/v1/whoami
```

## 自动生成的文档

`/docs`（Swagger UI）、`/redoc`、`/openapi.json` 是 FastAPI 自带的三个页面，
**它们的 schema 不是本文的来源**：本轮没有为端点声明 `response_model` 与
`responses={...}`，因此 OpenAPI 里的响应形状是宽的 `object`，也不体现 401/403 的分界。
收敛 OpenAPI（让 `/openapi.json` 与本文同源）与鉴权、CORS 一起属后续轮。
限流**换了说法**：今天有一枚进程内滑动窗，但它是**端点内的一跳而不是中间件**（理由写在
`src/kb/main.py` 挂载 `app.state.login_rate_limits` 那处注释：限流的条件是「这一枚端点付 0.074s CPU」，
按路径前缀判条件就把业务事实搬进了传输层），且**只覆盖 `POST /v1/auth/login`**——全站性的限流仍属后续轮。
在那之前，**以本文为准**。

## 同源静态面

前端产物由**同一个进程**托管（不是反向代理），实现住 `src/kb/api/static.py`，
口径与三条判据在 `.claude/rules/http-entry.md`「静态挂载与 SPA fallback」一节，
锚是 `tests/test_static.py`。本节只写对外可见的那几件。

**它不是端点**：路由树里不出现任何一条新路由，所以下面没有 `###` 小节，
门禁的端点对拍因此一个字都不改。挂载点是根（`/`），且**排在所有 API 路由之后**
——Starlette 按注册序匹配，这是「静态面不抢 `/v1/...`」的唯一原因。

**默认不挂**（opt-in）。旋钮是环境变量 `KB_WEB_DIST`，只在装配点（`kb.main` 的模块级 `app`）读一次，
刻意**不做成 `Settings` 字段**：

- 未设 / 设为空白 → 后端-only 部署，路由树与今天逐字相同；
- 设了而目录不在场 → **装配期抛 `RuntimeError`**（显式声明的旋钮静默失效，比不开这一项危险）；
- 设了且目录在场 → 挂上，`GET /` 回 `index.html`。

**404 三分**（这一族最容易写歪，写歪的下场各不相同）：

| 落空的形状 | 下场 | 为什么不能一律回 shell |
|---|---|---|
| 首段属于**已注册的路由树**（`v1`、`healthz`、`readyz`、`docs`、`redoc`、`openapi.json`） | 原样重抛 → app 级 handler → **统一信封** `http_error` | 把 HTML 当 404 交出去，等于让一次 API 未命中伪装成一个页面；调用方按 `error.code` 分支会拿到一段 `<html>` |
| `assets/` 下的文件，或末段带 `.`（`.js` / `.css` / `.png` / `favicon.ico`） | 404，体不是 shell | 浏览器会按 JS/CSS 解析一段 HTML，报错停在「MIME 类型不匹配」，真正的成因（文件没了 / 发版换了哈希）被盖住 |
| 其余（真前端深链，如 `/login`、`/documents/42`） | 200 回 shell | 这是 history 模式刷新的正确形状，且与「该路由是否已注册」无关 |

保留首段是**从路由树现算**的，不手抄第二份清单：新加一枚根级端点，它的命名空间自动被保留，
「忘了进清单」这件事在结构上不存在。

**缓存头**：`assets/` 前缀（Vite 的内容哈希名）回 `public, max-age=31536000, immutable`；
`index.html` 与所有 fallback 回 `no-cache`。后者被启发式缓存的下场是「发版了但用户还是旧页面」，
这是这一族最经典的静默事故，所以首轮就钉。

**仍然走同一份中间件与错误处理**：静态响应也带 `x-request-id`，深链上发 `POST` 回 405
（`Mount` 吃全部方法，而静态目录只认 GET/HEAD——登记为已知形状，不特修）。

```bash
# 关掉（默认）：路由树与静态面无关
uv run uvicorn kb.main:app --port 8000

# 打开：dist 直挂，浏览器访问 http://127.0.0.1:8000/
KB_WEB_DIST=frontend/dist IDENTITY_SOURCE=session AUTH_COOKIE_SECURE=false \
  uv run uvicorn kb.main:app --port 8000
```

## 本轮未交付

以下不是「忘了写」，是还没做，接口形状待定（因此本文不预测）：

- 文档管理的其余端点（**重解析**）。**读端两枚已交付**
  （2026-12-14 步 AA 的 `GET /v1/documents/{document_id}` 与步 AB 的 `GET /v1/documents`，
  各自带真 MySQL 档 6 格与 5 格）；**软删也已交付**（同日步 AC 的
  `DELETE /v1/documents/{document_id}`，替身级 104 发 + 真 MySQL 8.4 上 6 格）——
  它不是「加一条 UPDATE」：连带第四枚结算通道 `settle.discard_pending`（本篇仍 pending 的作业
  按 kind 白名单终态化）与 worker 四跳的入口墓碑判定。**没做的是物理删除与回收站**：
  墓碑只让文档对外不可见，`current_version_id` 与 `DocumentVersion.is_active` 保留原值
  （那是恢复的前提），而**索引侧一行都没动**——Milvus 里的行仍在，「删了就检索不到」的射程
  只在引用层（`citations_rows.live_titles` 带 `deleted_at IS NULL`）。恢复与物删要一起设计：
  `Document.kb_id` 的外键是 RESTRICT、`document_version` 是 CASCADE，两者的列级后果不是一回事。
  **重解析**需要一个「把已激活版本降回未激活」的索引侧通路（见下面「多版本替换」那条），属更后面，
  且它的载体 `REINDEX_ALL` 今天既无 handler 也无生产者
- `knowledge_bases` 的读写端点。**本条在 2026-12-17 P8 第一轮步 A 之前是全文未交付清单的一行**，
  那半句现在摘掉——四枚（`POST|GET /v1/knowledge-bases` 与 `GET|PUT /v1/knowledge-bases/{kb_id}`）
  已交付并各自带小节。仍在本条里的是三样：**知识库软删**（`knowledge_base.deleted_at` 今天仍零写者，
  于是上面 `### GET /v1/documents` 那条「软删知识库后它的文档仍在列表里」的现状不变）、
  **`slug` 改道**（PUT 不接受那一格，判据与两条理由在 `### PUT /v1/knowledge-bases/{kb_id}`）、
  **模型档位绑定**（`knowledge_base.profile_id` 恒 `null` 且本包不写那一列——它指的是
  `model_profile` 那一档 LLM/向量配置，空值回落到 `Settings` 推导的默认档位，
  所以「给这个库换一套模型档位」今天没有通路）
- **导入链的并发族：2026-12-14 第四轮已拿到读数，未量的逐条点名在下面**（此前它是「按裁决整族排除」，
  那句话已作废）。四格量具都在真 MySQL 8.4 上跑过，默认 skip、受门控：
  `tests/test_worker_processes_mysql.py`（三个真子进程并跑：领取集合两两不相交、SIGTERM 打断、
  崩在半路的租约被下一进程 `reclaimed` 而不是 `failed`）、`tests/test_worker_lease_mysql.py`
  （双持有者心跳互不踩，进程内两条真连接）、`tests/test_ingest_hop_race_mysql.py`
  （PARSE / CHUNK 的谓词竞态与交错写块）、`tests/test_api_documents_race_rustfs.py`
  （并发上传同摘要 → 当时是**两篇文档、两条 PARSE 键、全程零报错**，去重窗口第一次有形状）。
  **那句形状到 2026-12-15 步 AE 已改**：判重换成两条单表锁定读并提到事务首句后，同摘要真并发变成
  **一篇**，后到的那发拿 1213 或 1205（夹具把 `innodb_lock_wait_timeout` 压到 2s；生产默认 50s）。
  逐条读数与「哪句话被实测否证了」在 `docs/progress/p6-round4.md`，两代数字并列在 `p6-round5.md`。
  **仍未量的三件**：真进程里心跳线程把 `locked_at` 推前（`main(argv)` 没有间隔/时钟缝，
  要证得先给运维面加旋钮，属独立裁决）；PARSE / CHUNK **handler 体内**的并发（子进程那格证的是
  领取层，体内的读写交错是双连接那格的形状证明）；INDEX 那一支的 `rejected`（见上面错误码表说明）。
  第四轮那句「只拿读数、不改判据」在**第五轮步 AE** 部分作废：**读法改了，判据没改**。
  四条判据（同租户同库同摘要 + 未软删 + join 版本行）一字未动，换的是它的执行形状；
  那三条结构性出路（唯一索引 / 锚点行 `FOR UPDATE` / 对象存储侧幂等）会动规矩 14 的键作用域，
  **仍未采纳**——步 AE 量到「空结果集的锁定读挡得住对面的 INSERT」，于是连锚点行的退路都不必启用。
  代价两条写在 `rules/ingest.md`：后到的那发越过 pydantic 是裸 `OperationalError` ⇒ 生产侧 500
  `internal_error`（与「服务端真坏了」同形，本轮裁决不加新码、只登记暴露面）；
  排除是 **gap 级不是摘要级**（判重走单列索引，`tenant_id` / `kb_id` 不参与定位），
  生产 50s 上限下那就是长等待后 500
- **多版本替换（同一文档换现役版）**：激活那一跳只做首个版本生效，撞上兄弟占位就判死
  （`active_version_conflict`，见上文错误码表）。今天没有可达路径——受理层恒写 `version_no=1`，
  重传同一文件走去重分支。放开它的前提是索引侧先有把版本级 `is_active` 降回 False 的通路
- **`dept_admin` 的部门范围授权**。三枚授权端点的角色闸只放 `kb_admin` / `super_admin`
  （`services/acl/guards.py`），放行 `dept_admin` 需要一条「这篇文档归哪个部门」的范围判定，
  而闸手里只有「调用者是谁」——放行它等于把部门管理员升成全局管理员，那是扩权且放行时看不出。
  **已交付的是**：`acl_grant` 的读写端（2026-12-13 步 Q），`GRANT_ADDED` / `GRANT_REVOKED`
  第一次有生产者，`dispatch_acl_change` 的调用点因此是**四处三文件**（另两格是
  `workers/hop_index.py` 的版本激活与 `services/ingest/intake.py` 的受理）
- **作业的读端只到进度，不到原因**：`GET /v1/jobs/{job_id}`（2026-12-14 步 W）能回答
  「走到哪一档、烧了几次」，回答不了「为什么判死」（`last_error` 不进契约），端点本身也只做读。
  「没有出口」那句**到同日步 AC 起要分两半读**：`rejected` 从此有了 HTTP 侧的生产者——
  `DELETE /v1/documents/{document_id}` 按 kind 白名单把本篇仍 pending 的作业定点判死
  （第四枚结算通道 `settle.discard_pending`， caller 在 HTTP 侧、不带 `worker_id`），
  所以「判死」不再只能由 worker 失败路径产生；而**重排与取消仍然没有**，判死之后的重排入口
  属文档管理那一族（见上面第一条的「重解析」）
- **自建登录已交付**（2026-12-16 P7 第二轮步 B'：`hashlib.scrypt` 散列 + **服务端会话** +
  一枚 `0007_auth_session` 迁移，`identity_source` 加第三档 `session` 而**接缝不动**）。
  2026-12-15 之前这一行写的是「企微登录（P7）与机器人入口（P8）」——三家 IM 整族作废，
  P8 的验收面换成自建 Web 界面，机器人入口不再在任何一轮里。**上面「身份来源」那一节那句
  「把身份交给网络边界」的下场因此是「配错时」才有，不是「今天没有真登录」**：
  `trusted_headers` 仍然是那一档，而它是永久的网关部署契约、没被这一枚端点替掉。
  **这一格没做的**（逐项，别读成已缓解）：
  **限流这一格 2026-12-22 已落**（`src/kb/core/rate_limit.py`，对外语义见上面「身份来源」与
  `### POST /v1/auth/login` 两处）：按 `(租户, 用户名)` 的进程内滑动窗，默认 60s / 10 次。
  它没有把那句部署硬前置换掉——窗兜不住每副本各一份、重启清空、按用户名轮换的喷洒三段，
  所以「进程与界面都不得直接暴露公网」仍是硬前置，只是从唯一兜法降为第二层兜法；
  这句话的载体也从一处（装配期那条 warning）变成两处。`POST /v1/users` 那一发**不在窗内**；
  **改口令**没有通路——
  `POST /v1/users` 建号时写一次 `user.password_hash`（同日步 C' 是该列的第一个写者），此后
  没有任何端点再写它，忘了口令只能由运维直接写库；**建第一个账号**也没有通路——
  那枚端点自己要求 `kb_admin`，而 `super_admin` 只能由**还没交付的步 D' CLI** 落，
  所以 `README.md`「端到端冒烟」那一节照抄仍不通（库里没有 `tenant` / `user` / `knowledge_base` 三行）；
  **写停权那一刻撤销全部现役会话已于同日步 C' 兑现**（`### PUT /v1/users/{user_id}`，
  挪位置的两条理由写在上面登录那一节）；会话刷新、一人多端会话列表、
  `__Host-` cookie 前缀、`Secure` 与 `session` 档的跨字段约束都**判定为不做**，理由各自写在
  `src/kb/services/auth/` 与 `src/kb/core/config.py` 的注释里。
  **真依赖读数也没有**：步 B' 的验收只到替身级，`session` 档在真 MySQL + 真 HTTP 上的整条串链
  （建租户 → CLI 建管理员 → 登录 → 授权 → 召回 → **登出后立刻召不回**）属本轮收口那一格
- **自建组织名册已交付**（2026-12-16 P7 第二轮步 C'：`services/roster/` 三包 + 上面那七枚端点，
  是 `department` / `department_closure` / `department_membership` 三张**此前零写者**的表的第一批生产者）。
  **这一格没做的**（逐项，别读成已缓解）：
  **改名册不派发任何 ACL 作业**——判据必须按**调用式**扫：
  `grep -rn "dispatch_acl_change(" src/kb/services/roster/` 现量 **0**。
  **2026-12-16 交付前复核改掉的是判据而不是结论**：本句原先给的命令是不带括号的裸名扫，
  而它在 `services/roster/` 里命中两处——两处都在 `departments.py` 与 `memberships.py` 的
  docstring 里讲「为什么不派」，于是那条命令**量出的永远不是它声称在量的东西**（结论一直是对的，
  判据是坏的）。这是规矩 25 那族「计数句的判据必须与结论同形」在本轮的第三发，
  也是 A'-3f 那条「按名字扫扫不到只提旧对象的句子」的反向形状：**散文会给自己造出假阳性**。
  这一条**本句初稿还写反过一件事**：它当时写成
  「挂进某部门不会让已索引文档的主体集变化，要等下一次重算才追上」，而那是把「不派发」读成「不上效」。
  实际机制是**主体集在查询期现算**（`retrieval/principals.py:principals_for_user` 每次现算闭包），
  名册改的正是它的输入，所以挂进去与移出来**都当场对上一次的检索生效**，
  没有「追了一半」的窗口。真正的在册代价是另一件：**今天没有主体缓存可失效**
  （`CacheScope` 四档全仓零消费者），日后加那一格时必须同批回来接 `cache_scope`——
  口径的 canonical 在 `.claude/rules/acl.md`「名册写端不派发」那一节；
  **没有删除通路**——`department.deleted_at` 与 `user.deleted_at` 到本步结束时仍**零生产写者**
  （上面七枚端点只读这两列），所以「移出名册」今天只能写成 `status=left`，
  而 `username_reserved_by_deleted_user` 那一支 409 从 HTTP 面**不可达**（只有历史行或手工写库
  能造出墓碑），这是可达性说明不是缺陷；
  **部门树只交平铺列表**——没有祖先路径、没有子树、没有 `total`，`parent_id` 是唯一的形状信息，
  界面要画树得自己按 `parent_id` 拼（分页 + 树两件事同时做好属下一格）；
  **归属的入参是裸 id 数组**，`department_membership.is_primary` 那一列仍无写者（主部门只住在
  `user.primary_dept_id`，全仓单点），列与口径的去处登记在 `.claude/rules/acl.md`；
  **`pepper` 从哪取本步不判**——计划把「判 `phone_digest` / `email_digest` 的 pepper 来源」排进 C'，
  而名册的写端**不收这两列**（见上面 `GET /v1/users` 那条），所以那条裁决的兑现方换成
  「真要写 PII 的那一格」（P8 界面或独立的画像端点），今天 `core/crypto.py` 在 `src/` 里仍零 import；
  **真库档只到语句形状**——`tests/test_roster_mysql.py` 证的是唯一键、锁与枚举窄读落在真 MySQL 上，
  而名册 × 授权的竞态、`FOR UPDATE` 在真库上对「同一个人」的串行化、整条 CLI → 登录 → 名册 →
  授权 → 召回的串链全部属本轮收口那一格
- **反馈端点**。**审计查询与 metrics 两格已从本行摘掉**（2026-12-20 P8 第二轮格 5 交付两枚只读
  端点，见上面 `### GET /v1/audit` 与 `### GET /v1/audit/requests/{request_id}`；同日格 8 交付
  运维快照 `### GET /v1/ops/metrics`）。**本条原先那句「metrics 端点缺的是采集层本身」被格 8
  当场否证**：八张表自迁移 `0001_initial` 起就在写行，缺的是**读者**而不是采集——
  `core/observability.py` 那句「只发事件、不在进程内建聚合器」一字未动，运维出口读的是账目行上的
  聚合而不是进程内的记忆。别把这两句当成互相否证，也别把 metrics 那一格读成 Prometheus 已交付：
  **文本暴露格式没有**（统一信封是规矩 20，而未认证的聚合数撞规矩 2，真要它得先裁
  「谁能在不登录的情况下读到队列长度」）、**告警没有**（本项明写「不做告警，先把数出来」）、
  **按小时的时序曲线没有**、**跨进程熔断视图没有**。第⑤区那句「生产 HTTP 通路上恒
  `instrumented: false`」**由 2026-12-21 P8 第三轮 格 10 作废**：`main.create_app` 装配了本进程那一张
  熔断器并经 `app.state.breaker` 交出，所以经 HTTP 是**本副本**的真读数。
  **但「跨进程熔断视图没有」这一格原封不动**——从「压根没装」变成「每个副本各装一份而互不相知」，
  聚合仍然零实现，别把前者作废读成后者交付。
  `feedback` 表至今零写者，`REINDEX_ALL` 那一员仍既无 handler 也无生产者。
  **审计这一格也没做完**：交的是**读端**，不是「管理端看得见的审计看板」。这里原先那句
  「问答面的消息行不带 `request_id`」从 2026-12-23 起**不再成立**，已按现量改口：迁移 0009 给
  `qa_message` 落了那一列，一次问答的两行都盖它，而
  `GET /v1/qa/messages/{message_id}/trace` 把它回显出来——**库里现在**能按请求 id 找到那一次问答的
  消息行。仍没做完的是**界面上点不进去**：问答历史那一发的元素仍是与 `done` 帧同集的那十四格
  （读端不 SELECT 第十五列），轨迹页也不反向链到问答坐标，所以「那一次问答连了几次工具」在界面上
  只能从审计账列表进轨迹页。**「列有值」与「面能跳」是两件事，不许互相顶替**（规矩 10）。
  **档位在 2026-12-20 之后要按两半读**（本句原先笼统写「真 MySQL 档与真浏览器档都还没跑」，
  前半句已被同日格 6 否证）：真 MySQL 那一档**已跑**（`tests/test_api_audit_mysql.py` 十七发，
  服务层与 ORM 直调、不经 HTTP，故它不改变「界面只到替身级」那句话）；真浏览器那一档只有
  `docs/demo/` 里两张演示截图（`10-audit.png` / `11-audit-trail.png`）——**零断言、单视口、无门禁**，
  是资产不是验收。仍欠的是**真进程栈**那一档

## 门禁

`tests/test_api_docs.py` 核对本文，十四条断言。判据分两类，各自避开一种具体的假绿：
**路由、依赖、响应字段取自运行时对象**（`app.routes` 的递归叶子、`route.dependant` 的依赖树、
端点真返回的键集），**错误码反过来走 AST** 而不是 `AppError.__subclasses__()`。按类对象枚举只对
已 import 的类可见，而盲区大小**随测试选择变化**——2026-12-13 在同一份门禁文件上量到两个答案：
AST 侧 37 个码，只跑 `tests/test_api_docs.py` 时可见 29 个（盲区 8 个：`chunk_*` 四条、`tool_*`
两条、`vector_write_state`、`generation_unavailable`），带上 `tests/test_core_error_permanence.py`
（它按 `pkgutil.walk_packages` 全量导入）后可见 37 个、盲区 0。步 I 新增的
`active_version_conflict` 恰好落在第一种挂载的可见侧（`kb.main` 一路 import 到
`services/ingest/errors.py`），而步 H 的 `chunk_nothing_to_index` 落在盲区侧——**该被抓住的那类
正好在盲区里**，所以这句话只能按 AST 数，按 import 图数出来的「覆盖全部」是一条恒绿断言。

端点与形状：

1. 每个端点都有 `### 方法 路径` 一节，且本文没有多余小节（删了端点却留着文档，
   比漏写更坏——调用方会照着打然后拿到 404）。
2. 小节顺序 = 路径字典序（纯排版，但让「漏写」在 diff 里只出现一处）。
3. 顶层非 `APIRoute` 的路由逐字等于 FastAPI 自带那四条——挡「用裸 starlette `Route`
   登记业务端点」逃出上一条（第 1 条按类型过滤）。
4. 每节记录的 `data` 字段名与该端点**实际返回的键集**相等（对「## 端点」那一节里的每一枚
   各发一发真请求取键；问答那一发的「键集」是流里 `event: done` 帧的 `data` 键，
   仍来自真响应，不是在测试里抄清单），
   且那张「请求形状表」（`_CALLS`）的键集与运行时路由树**同集**——少了后一句，
   加端点却不补 `_CALLS` 会让第 4、5 两条安静地跳过它，门禁比的是缺一个端点的集合。
   取键集的那句锚点走**逐字比对**（去空白后整行等于「`data` 字段：」），带括号补语的红话是
   「该节没有 \`data\` 字段： 清单」——它说缺清单，不说「你的锚点写错了」，得回去读门禁；
   表里第一列必须包反引号，否则当场「字段名没有按门禁用反引号包起来」。
   于是同一张八键表在 `PUT /v1/users/{user_id}` 被**完整重写了一遍**——那是门禁逼出来的重复，
   不是抄漏，改成「与 POST 逐字同一张表」会让第 4 条直接取不到表。
   `_CALLS` 的体因此允许裸数组（`PUT /v1/users/{user_id}/departments` 的契约就是数组）：
   把它包成 `{"department_ids": [...]}` 会让门禁拿到 422，而那正是第 5 条该抓的形状。
5. 每节的 `- 成功状态码：`NNN`` 就是那一发真请求拿到的码。字段表比的是「有哪些键」，
   比不到码；而给写端点加 `status_code=201`（FastAPI 教程的默认写法）在字段表上完全看不出来。
6. 三种信封形状各在「统一响应信封」一节展示过一次，且不多不少——`allowed` 取自
   `error_envelope()` 本身，不在测试里抄第二份键清单。
7. `/readyz` 的 `checks` 取值表与实际响应的键集对拍（第 4 条只取 `data` 顶层字段，
   挡不住「加一项依赖、文档不加一行」）。

身份：

8. 每节的 `- 身份：需要/不需要` 与端点**真实的依赖图**一致（判据是递归找到
   `kb.api.identity.get_actor`，不是靠人记得写）。这是本文最要紧的一栏。
9. `/v1/whoami` 记的三种失败逐条真打一遍；403 的「不存在」与「跨租户」必须**逐字同句**，
   有人在接缝里加一句更具体的提示，这条红而行为用例照旧绿。
10. `whoami` 的字段集（文档表与真响应两侧）里不得出现主体集合本身——判据是**字段名结构**
    （`refs` / `*_ids` / `*_refs` / `*_names`），不是 grep 正文：解释「为什么不吐主体串」
    的句子必须提到 `refs`，按子串判会把正确的文档判红。

错误码：

11. 每个 AST 声明出来的 `code` 都出现在上面两张表之一，且表里不得列代码产不出的码。
12. 一个码不得同时在两张表里出现——第 11 条按拼接后的全文查覆盖，看不见重复，
    而重复会让「尚未对外」那张表的开头那句假掉。
13. 表里的 HTTP 数与类名与代码声明一致（`HTTP` 是沿继承链补齐后的**生效值**）——
    只核「码在不在表里」挡不住「抄一行现成的改改名字，HTTP 列留着上一行的数」。

数值：

14. 文档里两处「长度 ≤ 64」各自核对来源常量（`REQUEST_ID_MAX_CHARS` 与 `ID_MAX_CHARS`）——
    今天数值相同，改一个不动另一个完全可能。

加端点、改响应字段、改状态码、加错误码，都会在这里被逼着补文档。**改 `/readyz` 的 `checks`
也会**：第 7 条把那张取值表与实际响应的键集绑在一起（第 4 条只到 `data` 顶层，挡不住加一项依赖）。
