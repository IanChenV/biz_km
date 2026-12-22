---
paths:
  - "src/kb/api/deps.py"
  - "src/kb/api/chat.py"
  - "src/kb/api/auth.py"
  - "src/kb/api/storage.py"
  - "src/kb/api/documents.py"
  - "tests/test_api_agent.py"
  - "src/kb/services/agent/ledger.py"
---
# http-entry · 第 08 片（自动分片，内容逐字搬自 `http-entry.md`）

> 母文件 `http-entry.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **本轮仍零生产消费者的（不是遗漏，是范围）**：`dispatch_acl_change`（授权 REST 属 P6 后续轮、通讯录回调属 P7。
  - 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/http-entry.md`「dispatch_acl_change 派发点的头三次改口（步 I / 步 K / 步 Q）」一节（2026-12-20 外迁）。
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
  见 `rules/auth-roster.md`「自建登录与服务端会话」那一节）。**清单里没划掉的是限流与 CORS**——限流本轮明令不落，
  CORS 至今零客户端会需要（还没有浏览器面）。
  **2026-12-22 P8 第三轮 任务 5 划掉限流那一项，而划掉的方式要写清楚，否则上面那行「中间件」会被读成兑现方**：
  落地的不是中间件而是**登录端点内的一跳**（`api/auth.py` 里与它要挡的那次 scrypt 相邻，
  状态是 `app.state.login_rate_limits` 那枚进程把手）。为什么不做成中间件、以及它没挡住哪一段，
  canonical 在 `rules/auth-roster.md`「限流落在登录面」。**清单里现在只剩 CORS 一项没划**
  （判据：本节那段列「本轮仍零生产消费者的」的清单里，「认证 / 限流 / CORS 中间件」这一行是唯一
  同时提到三样的地方，`grep -rn "CORS 中间件" .claude/rules/` 现量命中在本文。**这条 grep 现在命中两行
  而其中一行是本判据句自己**（本仓「判据自污染」那一族）——所以下面这句只主张「命中在本文」，
  不主张枚数；真要数清单长度请数上面那段 bullet 的行首，别数这条 pattern）。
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
- 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/http-entry.md`「本机真跑清单的逐条读数（2026-12-11 首跑与 2026-12-13 在真 standalone 上重量）」一节（2026-12-20 外迁）。
### 第一个带请求体的写端点（P6 第二轮步 E：`api/{documents,deps,storage}.py`）

零新迁移、零新装包（只把原本经 `mcp` 传进来的 `python-multipart` 提为直接依赖）、一个新注入缝
（`create_app(object_storage=...)`）。补的是「链路有第一个可测入口」。下面按「写错会静默出错」
排序，完整推理在各模块 docstring 里，这里只留跨层的那一面。
