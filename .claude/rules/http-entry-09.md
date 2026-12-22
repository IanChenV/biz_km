---
paths:
  - "tests/test_app.py"
  - "src/kb/api/deps.py"
  - "src/kb/api/health.py"
  - "src/kb/api/storage.py"
  - "src/kb/processes/worker.py"
  - "src/kb/services/ingest/intake.py"
---
# http-entry · 第 09 片（自动分片，内容逐字搬自 `http-entry.md`）

> 母文件 `http-entry.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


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
