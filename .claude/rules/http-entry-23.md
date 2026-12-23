---
paths:
  - "tests/test_static.py"
  - "src/kb/api/identity.py"
  - "src/kb/api/qa_sessions.py"
  - "src/kb/services/qanswer/reads.py"
  - "tests/test_api_qa_sessions_mysql.py"
---
# http-entry · 第 23 片（自动分片，内容逐字搬自 `http-entry.md`）

> 母文件 `http-entry.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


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
- **读不到的四种事实并成同一句 404「会话不存在」，而「跨租户」那一支要按两种形状分开写**。四种是
  不存在 / 跨租户 / 别人的 / `owner_id` 已被级联抹平（`user` 行删掉后那枚 `SET NULL` 把会话变成无主）。
  本片 2026-12-23 前那句「其中一支经 HTTP 不可达」**是一句过宽的话**，现按两档收窄：
  **A1** = 本租户头 + 别租户 `x-user-id`（两个头不自洽）→ 接缝在 `api/identity.py` 就是 403，
  走不到谓词，那一支确实是给**直调服务方**的下游闸；
  **A2** = 一个**自洽**的别租户主体（自己的租户头 + 自己的 user id）拿本租户坐标来读 → 接缝放行，
  归属谓词把它翻成 404，因此这一支**可达**。**A2 有真读数，但读数不在本端点**——
  它在同族的消息级读端（`tests/test_api_qa_trace.py::test_another_tenants_owner_reading_my_coordinate_gets_the_same_404`，
  2026-12-23 格 27），**本读端（按会话取）未复跑 A2**，所以这里只许写「机制通到谓词」，
  不许写「本端点已现量」。展开在 `http-entry-32.md`「在线归因读端一族」。**已关闭的会话不在这一族**
  （下面第 6 条）。话术与写侧逐字同句同码是刻意的：同一枚坐标在两个端点上给不同的话，
  就又是一台存在性预言机。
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
