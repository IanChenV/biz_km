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
  - "src/kb/services/knowledge_bases/**"
  - "src/kb/services/ops/**"
  - "tests/test_knowledge_bases*.py"
  - "tests/test_validation.py"
  - "tests/test_app.py"
  - "tests/test_core_db_sync.py"
  - "tests/test_core_error_permanence.py"
---
# REST 入口、身份接缝与进程入口


> **本文件已于 2026-12-22 做分片**：正文逐字搬进同目录 `http-entry-NN.md`，
> 分片理由与验证见 `docs/progress/context-optimization-2026-12-22.md`。**没有一句规矩被删除**，
> 只做「哪一片在什么路径命中时才进上下文」的切分。别处按小节名引用本模块时，按下表回到对应片。
> 重跑分片用 `.claude/tools/context_rules_split.py`，校验用 `.claude/tools/context_rules_check.py`。

## 分片索引

> 每行是「片名（字节，命中路径）→ 该片内的小节名」。小节名**逐字留在本文件**，
> 所以按小节名引用本模块的指针仍指得到这里；正文在箭头指到的那片，没有一句被删。
> 路径只列前 3 枚（那是该片最贴的几枚），全量以片内 `paths:` 为准。

- `http-entry-01.md`（5880 字节，命中 `tests/test_app.py`, `src/kb/core/errors.py`, `tests/test_api_docs.py`，另 6 枚见片内）
  → REST 入口、身份接缝与进程入口 / HTTP 层约定 / 每个对外端点都要写进 `docs/api.md`，且新增端点必须同时改那份文档 / 成功状态码要拍真响应 / 两张错误码表不得共用一个码 / 请求形状表的键集与运行时路由树同集
- `http-entry-02.md`（6347 字节，命中 `src/kb/api/whoami.py`, `src/kb/api/health.py`, `src/kb/core/db_sync.py`，另 6 枚见片内）
  → 两类判据不能互相顶替 / fixture 必须是文件库 SQLite / 负断言要有同用例内的正对照，且别用排除串 / 进程入口与身份接缝的跨层规矩（P6 第一轮：`core/db_sync.py` + `api/{identity,whoami}.py` + `processes/worker.py` + `main.py` + `api/health.py`）
- `http-entry-03.md`（3909 字节，命中 `src/kb/api/chat.py`, `src/kb/core/db_sync.py`, `tests/test_core_db_sync.py`，另 1 枚见片内）
  → 数据库通路只有一条，且它是同步的 / Session 绝不挂 `app.state` / `identity_source` 不是功能开关，是信任边界
- `http-entry-04.md`（6190 字节，命中 `tests/test_app.py`, `src/kb/api/identity.py`, `tests/test_api_identity.py`）
  → 。
  登记那一天这份 Settings 只有两档——`disabled`（默认， / 身份接缝的唯一性靠类型兑现 / 身份头出现多次一律 422，不当「取第一条」处理
- `http-entry-05.md`（5304 字节，命中 `tests/test_app.py`, `src/kb/processes/__init__.py`, `tests/test_process_worker.py`，另 2 枚见片内）
  → 401 与 403 不合并 / `ValueError` 不是 API 面 / 入口不住 `workers/`，也不住 `tools/` / worker 退出码三态 0/1/2，且 1 与 2 不合并
- `http-entry-06.md`（6140 字节，命中 `src/kb/processes/worker.py`, `tests/test_process_worker.py`, `src/kb/services/storage/s3.py`）
  → 注册表现在五格，而入口是 Settings 的唯一翻译点 / 退 2 兜不住「数据库连不上」，这条是真跑炸出来的（2026-12-11） / readiness 的 critical 集是两个，且 `absent ≠ degraded` / `/readyz` 不走 `get_session`
- `http-entry-07.md`（2900 字节，命中 `tests/test_api_docs.py`, `tests/test_api_identity.py`, `src/kb/services/roster/users.py`）
  → `whoami` 不回主体串
- `http-entry-08.md`（6247 字节，命中 `src/kb/api/auth.py`, `src/kb/api/chat.py`, `src/kb/api/deps.py`，另 4 枚见片内）
  → 本轮仍零生产消费者的（不是遗漏，是范围） / 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/http-entry.md`「本 / 第一个带请求体的写端点（P6 第二轮步 E：`api/{documents,deps,storage}.py`）
- `http-entry-09.md`（6366 字节，命中 `tests/test_app.py`, `src/kb/api/deps.py`, `src/kb/api/health.py`，另 3 枚见片内）
  → 测试与多实例 / 上传上限只有一个来源 / 三道闸职责不重叠，缺任何一层留下的都是一个静默的放大面 / 两道大小闸都不挡「体被写到磁盘」 / 413 的判据与文案只有一处，两道闸共用 / `api/deps.py` 余下四条口径的坏法全是「不报错」 / `MULTIPART_FRAMING_ALLOWANCE_BYTES = 1MiB` 按字面值钉住 / 注入缝在请求期，不在装配期
- `http-entry-10.md`（5909 字节，命中 `src/kb/api/chat.py`, `src/kb/api/identity.py`, `src/kb/api/documents.py`，另 2 枚见片内）
  → `BIGINT_SIGNED_MAX` 是单一真值 / 成功码恒 200，新建与去重命中同形 / 端点只做翻译 / `kb_id` 不给默认值 / multipart 解析器现在是直接依赖
- `http-entry-11.md`（5792 字节，命中 `src/kb/api/wiring.py`, `src/kb/api/search.py`, `tests/test_health.py`，另 3 枚见片内）
  → multipart 的部件头有上界，且不在我方 / 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/http-entry.md`「步 / 仍然未验的（别读成服务端已验） / ：并发上传同一份文件时 / 第一个查询侧端点（P6 第三轮 步 O：`api/{search,wiring}.py` + `llm/wiring.py`） / 六个缝都读作「没注入 = 用真默认实现」，且装配期一个都不开 / 没有第四个 `chat` / `resolve_profile` 排在任何 RPC 之前 / 四条对外口径
- `http-entry-12.md`（4510 字节，命中 `src/kb/api/chat.py`, `src/kb/api/stream.py`, `src/kb/api/storage.py`，另 2 枚见片内）
  → `strict=True` 与可空写法都是承重的 / 缺凭据不翻译成业务码 / 带 teardown 的模块级夹具必须是生成器 / `POST /v1/search` 的可达码集里，「空结果」不是其中一个 / 这条不是主张撤销可见性等价 / 问答流式端点（P6 第三轮 步 P：`api/{chat,stream}.py` + `services/qanswer/`）
- `http-entry-13.md`（3482 字节，命中 `tests/test_app.py`, `src/kb/workers/**`, `src/kb/api/chat.py`，另 5 枚见片内）
  → HTTP 侧的提交点今天是两处，且只有两处 / 三条线程口径是承重的
- `http-entry-14.md`（4932 字节，命中 `src/kb/api/chat.py`, `src/kb/api/stream.py`, `src/kb/core/errors.py`，另 2 枚见片内）
  → 首字之前的失败不进帧 / 帧的拼装点全仓唯一
- `http-entry-15.md`（5902 字节，命中 `tests/test_app.py`, `src/kb/api/acl.py`, `src/kb/api/chat.py`，另 6 枚见片内）
  → 门禁对 SSE 的四条实测形状 / SQLAlchemy 2.1 删了 `is_false()` / `question=" "`（纯空白）过得了 `min_length=1` / 观测四格第一次有生产绑定 / 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/http-entry.md`「步 / 本轮不主张的（范围，不是遗漏） / 授权写端（P6 第三轮 步 Q：`api/acl.py`） / 成功体是裸 dict `{success, data}`，不经 `error_envelope` / GET 也在角色闸后面
- `http-entry-16.md`（6138 字节，命中 `src/kb/api/acl.py`, `src/kb/api/fields.py`, `src/kb/processes/bootstrap.py`，另 4 枚见片内）
  → 路径参数不带 `strict=True`，但双界照给 / `everyone` 走 pydantic 放行、走服务层 422 / 四种 `result` 全 200，`absent` 不是 404 / 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/http-entry.md`「步
- `http-entry-17.md`（4759 字节，命中 `tests/test_app.py`, `src/kb/api/jobs.py`, `src/kb/workers/claim.py`，另 3 枚见片内）
  → 作业进度读端（P6 第四轮 步 W：`api/jobs.py` + `services/ingest/progress.py`） / 这枚端点是 `ingest_job` 的第一个 HTTP 读者，也是第一个「从 HTTP 读作业」的通路。 / 授权只到租户边界，不加角色闸，与三枚授权端点刻意相反。 / 四种读不到的下场逐字同句 `作业不存在` / 静默返回空串 / 本端点不给 `get_session` 添第三处提交点
- `http-entry-18.md`（5916 字节，命中 `tests/test_api_docs.py`）
  → 加一枚端点的连带必改今天走的是七件 / 沿革那笔加法不成立（2026-12-17 步 F' 裁，清单保持七件）
- `http-entry-19.md`（6152 字节，命中 `src/kb/core/credentials.py`, `tests/test_api_agent_mysql.py`, `src/kb/services/roster/__init__.py`，另 1 枚见片内）
  → 那四处没有闸的改动，分两种处置，分界不是「会不会红」而是「是否此刻就在误导读者」 / 引用别处的句子要嘛逐字抄、要嘛写句面，不写行号 / 新增错误码时 `tests/test_core_error_permanence.py` 那个闭合集合要同步 / 读端与写端的角色闸刻意不对称，这是判定不是遗漏 / 随句给的那条理由里有一格是假的
- `http-entry-20.md`（5959 字节，命中 `src/kb/api/fields.py`, `src/kb/core/errors.py`, `tests/test_api_docs.py`，另 6 枚见片内）
  → 仍未收口（范围，不是遗漏） / 文档读端一族与软删（P6 第五轮 步 AA / AB / AC：`api/{documents,fields}.py` + `services/documents/{reads,removal}.py`） / 列表是全仓第一枚带查询参数的端点，分页的六条口径是它立下来的，别在下一枚上重写一遍
- `http-entry-21.md`（6340 字节，命中 `src/kb/api/**`, `src/kb/api/acl.py`, `src/kb/api/auth.py`，另 6 枚见片内）
  → 第六件是本轮唯一一条「变异复验否证了计划预期」的样本，判据要连着它的否证一起读 / 详情窄读自判，列表根本不读枚举列——一条刻意不对称，别「顺手统一」 / `require_document_admin` 与 `require_grant_admin` 共用同一枚内部角色读 / 软删与不存在：详情合并，删除分叉，这个反差是设计。 / 一次删除是两个主体两次写，次序是硬的：先落墓碑，再冻作业。 / `job_document_deleted` 必须与可重试的 `JobStateError` 分码，两枚都是 409 / 仍未收口（范围，不是遗漏） / 身份与名册那两节的位置（2026-12-20 整节切出）
- `http-entry-22.md`（6173 字节，命中 `tests/test_app.py`, `tests/conftest.py`, `tests/test_static.py`，另 4 枚见片内）
  → 静态挂载与 SPA fallback（P8 第一轮：`api/static.py` + `main.py` 的第八格） / `create_app(web_dist=…)` 是八个缝里唯一「`None` ≠ 用真默认实现」的那一个 / 挂载时机是承重的，且今天没有任何机制能事后修正 / 保留首段必须从路由树「递归」现算——这一格本轮真炸过一次 / 两个从 starlette 交下来的形状是现量，不是防御性写法 / 404 三分的承重点是「不手拼响应」
- `http-entry-23.md`（6494 字节，命中 `tests/test_static.py`, `src/kb/api/identity.py`, `src/kb/api/qa_sessions.py`，另 2 枚见片内）
  → 缓存头这对是运营坑不是优化 / 两个形状登记为已知、不特修 / 路径穿越的判据是响应体不含哨兵串，不是状态码 / 未验 / 在册（别读成已验） / 问答历史读端一族（P8 第一轮 2026-12-18：`api/qa_sessions.py` + `services/qanswer/reads.py`） / 归属谓词只有一份，且 `owner_id` 不开查询串 / 读不到的四种事实并成同一句 404「会话不存在」，但其中一支经 HTTP 不可达 / 判定读与回显读是两种读，本族是后者，因此零 409 / 服务层那四枚 `ValueError` 走不到 HTTP
- `http-entry-24.md`（5926 字节，命中 `tests/test_app.py`, `src/kb/api/audit.py`, `tests/test_api_docs.py`，另 5 枚见片内）
  → 两枚游标不共用封装，且停不停只判 `has_more` / 排序键是 `qa_session.id` DESC，不是 `last_message_at` / 今天恒定的两格照样交，因为它们是账面事实而不是派生判断 / 加一枚端点的连带必改那七件，本格的落点里有两件是「没有目标」 / 零新提交点，且新文件不在配额表里正是想要的行为 / 状态：替身级 + 真 MySQL 两档已跑 / 真库那一档新增一条跨模块的库侧事实 / 审计账的 HTTP 读端（2026-12-20 P8 第二轮 格 5-A：`api/audit.py`）
- `http-entry-25.md`（5734 字节，命中 `tests/test_api_audit.py`, `frontend/src/api/envelope.ts`, `tests/test_api_qa_sessions.py`，另 1 枚见片内）
  → 它是第一枚设角色闸的「非管理面」读端，也因此否证了本节此前那条口径 / 角色闸不在本层 / 规矩 11 那一族在本面不可达 / `meta` 键全集没变 / `created_at` 不是时间序 / 三种越界走三条路，合并任一条都会把客户端笔误说成业务事实 / 串坐标不 strip、不做长度早退 / 空轨迹是 200 + `[]`，本面没有 404 也没有 409
- `http-entry-26.md`（9737 字节 / 94 行，命中 `tests/test_app.py`, `src/kb/api/ops.py`, `src/kb/api/audit.py`，另 3 枚见片内；**2026-12-24 格 40 §9 在「不许拿墙上时钟当夹具」那条之后追加同族第二例，非搬移**）
  → 加一枚端点的连带必改七件，本格落点 / 零新提交点，且新文件不在配额表里正是想要的行为 / 状态：替身级 + 真 MySQL 两档已跑 / 运维快照读端一族（2026-12-21 P8 第二轮 格 8：`api/ops.py` + `services/ops/reads.py`） / 第七枚角色闸，也是第一次「成员相同而常量分开」
- `http-entry-27.md`（5459 字节，命中 `src/kb/services/ops/reads.py`, `tests/test_api_ops_metrics.py`, `tests/test_api_ops_metrics*.py`，另 3 枚见片内）
  → 闸在服务层第一句，端点侧零命中 / 「文档/docstring 按名字指一个测试文件」这种指针，全仓没有任何闸读 / 一次快照是同一个读视图，锚点是角色闸那条窄读 / 一致读视图冻在第一句触表读上，而 `select 1` 建不出视图 / ENUM 列在 `information_schema.columns` 上带串排序规则，且分组也吃大小写折叠 / 会话时区偏移在本面不止是「显示不准」
- `http-entry-28.md`（3480 字节，命中 `src/kb/api/ops.py`, `src/kb/llm/call.py`, `tests/test_api_wiring.py`，另 2 枚见片内）
  → 第⑤区（上游熔断）经 HTTP 恒 `instrumented is True`，而它不是「一切正常」 / 第⑤区读到的两个字段有一格没有生产者 / 加一枚端点的连带必改七件，本格落点
- `http-entry-29.md`（3840 字节，命中 `src/kb/api/acl.py`, `tests/test_api_docs.py`）
  → 散文不写端点总数（P6 第五轮 步 Z）
- `http-entry-30.md`（5554 字节，命中 `src/kb/api/mcp.py`, `src/kb/services/mcp/ledger.py`, `tests/test_api_mcp.py`）
  → MCP 管理端一族：端点侧（2026-12-22 P8 第三轮 格 22 的 D：`api/mcp.py` + 第八枚角色闸）
- `http-entry-31.md`（3509 字节，命中 `src/kb/services/mcp/reads.py`, `src/kb/api/mcp.py`, `tests/test_mcp_reads.py`，另 1 枚见片内）
  → MCP 管理端一族：读端口径（2026-12-22 P8 第三轮 格 22 的 D + 格 23 的 F：`services/mcp/reads.py` + 第 9 面）
- `http-entry-32.md`（5345 字节，命中 `src/kb/api/qa_trace.py`, `src/kb/services/qanswer/traces.py`, `src/kb/db/models/qa.py`，另 4 枚见片内）
  → 在线归因读端一族（2026-12-23 P8 第三轮 格 27：`api/qa_trace.py` + `services/qanswer/traces.py` + 迁移 0008/0009）

- 别处按名指过来、而不在任何片首行的块内引导句：「AST 侧与运行时侧各自落在哪几枚码上的两步读数（步 I / 步 H）」→ `http-entry-02.md`、「dispatch_acl_change 派发点的头三次改口（步 I / 步 K / 步 Q）」→ `http-entry-08.md`、「peek 那一支收口的逐格读数与两发变异复验（2026-12-14 步 X）」→ `http-entry-14.md`、「名册写端一族」→ `http-entry-21.md`、「本机真跑清单的逐条读数（2026-12-11 首跑与 2026-12-13 在真 standalone 上重量）」→ `http-entry-08.md`、「步 E 欠的两条已在真栈上销账（2026-12-13 步 L）」→ `http-entry-11.md`、「步 O 的真栈读数（tests/test_api_search_server.py）」→ `http-entry-12.md`、「步 P 的真栈读数（一次性隔离栈 kbstepp，2026-12-13）」→ `http-entry-15.md`、「步 Q 的真栈用例已跑绿、首跑炸出三处与反证（2026-12-14 步 S）」→ `http-entry-16.md`、「登记旗标式第一版的两处自抓（2026-12-17 步 F'）」→ `http-entry-18.md`、「真库档 6 格已跑绿与 MYSQL_PORT=1 反证（2026-12-14）」→ `http-entry-19.md`、「自建登录与服务端会话」→ `http-entry-04.md`、「静态挂载与 SPA fallback（P8 第一轮）」（族内未寻得）。
