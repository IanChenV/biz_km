---
paths:
  - "src/kb/main.py"
  - "tests/test_app.py"
  - "src/kb/api/auth.py"
  - "tests/test_api_auth.py"
  - "tests/test_api_wiring.py"
  - "src/kb/core/rate_limit.py"
  - "tests/test_core_rate_limit.py"
---
# auth-roster · 第 05 片（自动分片，内容逐字搬自 `auth-roster.md`）

> 母文件 `auth-roster.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **位置是承重的：次序 422 形状 → 429 限流 → 401 scrypt。** 载体是 `api/auth.py` 的
  `_refuse_if_rate_limited`，它排在 `authenticate` **之前**。两个方向各有一种坏法，而**都只报状态码看不出来**：
  挪到 `authenticate` 之后，本端点仍然被 scrypt 打满，限流只是多回一个码（那一发 401 与那一发 429 在
  响应上同形，差别在 CPU）；挪到装饰器之前（= pydantic 之前），一发空 body 就扣掉一个真人一分钟额度。
  钉法是**数 `verify_password` 的调用次数**而不是断状态码，与本节「每一次拒登恰好跑一次 scrypt」那条
  同一条量具纪律：锚 `tests/test_api_auth.py::test_the_login_endpoint_cuts_at_the_cap_and_the_cut_pays_no_scrypt`
  （被拦那一发 `verify_password` 调用数为 0）与
  `test_a_shape_rejection_consumes_no_budget_and_pays_no_scrypt`（422 那一发既不扣额度也不付 scrypt）。
  变异复验（2026-12-22）：把这一跳整行删掉并挪到 `set_cookie` 之前，红**七发**而退码 1。
- **机制不住 `llm/`，且这一点由 AST 锚钉，不靠人记。** `core/rate_limit.py` 的 import 面**一个含
  `llm` 的模块都没有**（锚 `tests/test_api_auth.py::test_the_limiter_lives_outside_the_upstream_failure_control_module`，
  同用例配一枚正对照：`threading` 必须在场，否则「名单为空」与「扫不到任何 import」同形）。
  理由是一组**同值不同向**的名字：`FailureKind.RATE_LIMITED` 判的是**上游限我们的流**（进重试与熔断分区），
  而 `RateLimitedError`（429 / `rate_limited`）是**我们限别人**——两个 `rate_limited` 串值逐字相同、
  方向相反。把限流机制塞进 `llm/` 就等于让这两枚同名字符在同一个模块里说话，而**顶码**是规矩 10 的第一句。
- **键的归一化住在调用方，机制层的键是字节精确的。** 分工由两枚锚分头钉：
  `tests/test_core_rate_limit.py::test_the_key_is_byte_exact_so_normalization_is_the_callers_job`
  （`alice` 与 `ALICE` 在机制层是两个桶）与
  `tests/test_api_auth.py::test_the_principal_key_folds_case_whitespace_and_accents_into_one_bucket`
  （三种写法并成一桶）。`_principal_key` 折三步——`strip()`（本节那条真库读数：
  `utf8mb4_0900_ai_ci` 是 **NO PAD**，登录查的是 strip 之后那串）、NFD + 去 combining、`casefold()`。
  **变异复验否证了我自己写下的「三步各有一发」**：摘 `strip()` 与摘「重音 + 大小写」两刀红的都是**同一发**
  用例（一发钉三步），而「只摘重音、保留大小写」那一格**至今没单独量过**（2026-12-22）。
  **过并的方向是刻意选的**：SQLite 的 `LOWER()` 不折重音，所以替身引擎上 `ÁLICE` 与 `alice` 是两个
  真账号而共用一桶——代价是「同名不同重音的两个人互相顶额度」；反方向（键比库更细）则让写法变化
  直接绕过限流。**两种坏法里选伤合法用户的那个**。分隔符是 `\x1f`（单元分隔符）而不是 `:`，
  因为 slug 与用户名都可能出现后者，而机制层只看不透明串、不猜字母表。
- **它是进程把手，不是注入缝**（与 `app.state.breaker` 同形，`main.py` 的装配点旁写着理由）：
  构造是纯函数（一枚策略 + 一张空表 + 一把锁），装配期挂得起；而给它开 `create_app` 注入位等于让测试
  能换掉「本进程这一张」——那正是被验对象本身，且 `tests/test_api_wiring.py` 钉着参数名集合。
  锚 `tests/test_api_auth.py::test_the_limiter_is_mounted_as_process_state_from_settings`
  （把装配改成 `SlidingWindowLimiter()` 写死默认档，红**九发**）。
  **为什么不是中间件**：限流的条件是「这一枚端点每发付 0.074s CPU」这条业务事实，中间件按路径前缀
  判条件就把它搬进传输层；那一跳与它要挡的 scrypt 相邻，位置本身就是口径。指针：
  `src/kb/main.py` 挂载 `app.state.login_rate_limits` 那处注释。
- **留痕不许静默，也不许回显提交值。** 被拦那一发写 `auth_login_rate_limited`，只带**租户 slug**、
  `retry_after_seconds` 与 `attempts_in_window` 两枚计数，**从不带提交进来的用户名**——那串值正是
  限流要防的被猜对象，写进日志等于把「哪个用户名被捶」交给任何读日志的人（与
  `rules/http-entry.md` 那句「`message` 里不许出现我方内部标识」同一族，而这里连日志都不给）。
  锚 `test_the_cut_attempt_is_logged_without_the_submitted_username`（按 monkeypatch 的 recorder 断，
  **不用 caplog**——本仓 `structlog.PrintLoggerFactory` 让 caplog 恒空）；摘掉那枚日志红**一发**。
- **`retry_after_seconds` 不进响应体，也没有 `Retry-After` 头。** 这是裁决不是漏接：加那枚头要碰
  `error_envelope` 那个**全仓唯一**的信封构造点（`tests/test_app.py` 按 AST 数 `JSONResponse(...)`），
  而 429 那一枚不值得为一句「请稍后重试」去动全仓最窄的那个缝。代价点名：客户端只能从 `message`
  知道「稍后」而不知道几秒，运维要窗长去读 `docs/api.md` 那一行散文。锚是同用例里那句
  `"retry_after_seconds" not in str(body)`。
