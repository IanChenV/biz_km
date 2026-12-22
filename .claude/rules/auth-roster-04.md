---
paths:
  - "tests/test_app.py"
  - "src/kb/api/auth.py"
  - "tests/test_api_docs.py"
  - "tests/test_auth_mysql.py"
  - "src/kb/core/rate_limit.py"
  - "src/kb/tools/env_example.py"
  - "src/kb/services/roster/users.py"
---
# auth-roster · 第 04 片（自动分片，内容逐字搬自 `auth-roster.md`）

> 母文件 `auth-roster.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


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
- **仍未收口 / 未验（范围，不是遗漏）**：**限流已于 2026-12-22 落地到替身级**
  （下一节「限流落在登录面」）。这句原话从今天起为假：它写的是「限流没有，这笔债写在
  `CLAUDE.md` 的『仍在后面』」。**留下的是它没挡住的那一段**：全局 CPU 上界仍只在部署层，0.074s/次是**本机**数
  （生产机从未量过，「十几个 QPS 吃满一核」是从它算的而不是读的），真栈与多副本那一档零读数——
  `test_a_second_process_starts_with_an_empty_window` 只到「同进程内两棵 app」，
  它既不是真重启也不是副本；**登录端点不校 CSRF**（它没有可信上下文可破坏，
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
### 限流落在登录面（2026-12-22 P8 第三轮 任务 5：`core/rate_limit.py` + `api/auth.py` 那一跳 + `main.py` 的把手）

零迁移、零新依赖、三个新 `Settings` 字段（`LOGIN_RATE_WINDOW_SECONDS` / `LOGIN_RATE_MAX_ATTEMPTS` /
`LOGIN_RATE_MAX_PRINCIPALS`）、**零新提交点**（`api/auth.py` 与 `core/rate_limit.py` 都不在
`tests/test_app.py::_COMMIT_QUOTA` 表里，故配额恒 0；**别补表项**——补表项 = 批准）。
本节是限流口径的 canonical，`docs/api.md` 只放对外那一面（429 那一行与「失败一发不落库」那段），
`core/rate_limit.py` 的模块头放窗与淘汰的实现取舍，三处不互相抄。
