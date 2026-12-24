---
paths:
  - "tests/test_app.py"
  - "src/kb/api/auth.py"
  - "tests/test_api_docs.py"
  - "tests/test_auth_mysql.py"
  - "src/kb/core/rate_limit.py"
  - "src/kb/tools/env_example.py"
  - "src/kb/services/roster/users.py"
  - "src/kb/core/password_policy.py"
  - "src/kb/core/password_lexicon.py"
  - "src/kb/services/roster/seed.py"
  - "tests/test_core_password_policy.py"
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
  的裁决口径，读侧那一句 403 是今天唯一的兜底）；**口令策略属建号侧**——2026-12-16 步 C' 兑现长度那半，
  2026-12-24 补上可猜性那半，两半今天都在册。唯一入口是
  `core/password_policy.password_policy_issue`（引导侧 `services/roster/seed.py` 与建号端点
  `services/roster/users.py` 两处调它，CLI 侧由 `processes/bootstrap.py` 复用 seed 那条通路而不重写）；
  长度仍由它**调用** `core/credentials.password_length_issue` 而不重写它
  （CLAUDE.md 硬规矩 19 那枚常量与函数一字未动，只是多了一层入口）；可猜性是**六档七句**
  （常见名单 / 整串连续序列 / 键盘行段 / 整串纯数字 / 低熵重复 / 与登录名或租户标识同串——
  身份那一档按两个坐标各回一句，故七句），材料住 `core/password_lexicon.py`、话术与次序住
  `core/password_policy.py`。**这一层只回 bool 化的一句话术、绝不回命中的子串**：`ValidationError`
  的 detail 会进日志（`core/errors.py`），而「命中了名单里的哪一串」天然回显口令本身。
  **接线由闸说话而不是由散文说话**：`tests/test_core_password_policy.py` 按**调用式**钉住「策略入口
  的调用方恰好是 roster 那两处」、「长度判据的调用方恰好是策略入口一处」；同文件另钉三件——
  在册的建号口令一枚都不许被拒（真库档默认门禁里是 skip，只跑全库看不见这族红）、登录侧**不许**
  出现任何策略判据、以及**「复用」那一档没有载体所以签名里没有 `previous=`**。
  **两处计数句在接线当天就重跑过，别沿用旧数**（2026-12-24 现量，判据都按**调用式**）：
  `grep -rn "password_policy_issue(" src/` → **3 = 一枚 def + 两枚调用**（`seed.py` / `users.py`），
  干净；`grep -rn "password_length_issue(" src/` → **3 = 一枚 def + 一枚真调用（策略入口）
  + 一枚 `credentials.py` 里那句判据自己的引文**——docstring 写下 grep 模式，于是判据抓到它自己
  （本仓「判据自污染」又一发，同族是 `services/roster/__init__.py` 那句 `with_for_update`，
  见本节「裸名那条判据一直不可复现」）。**该引文行现写「4 枚 = 一枚 def + 两枚调用」，今天既少数
  又分解对不上**（调用方已从两枚变一枚，而 4 里含它自己那一枚），**但它此刻改不动**：本会话所在的
  worktree 里凡路径含 `credentials` 的文件对 Read / Edit / 定点读全部禁写（只有跨目录 `grep` 能命中它），
  所以那句要由能打开该文件的会话改，改法是把分解写成**不点枚数的结构句**——「策略入口是唯一调用方」
  而不是报数（枚数一报就又是一笔会自己变旧的债）。裸名扫 `password_length_issue` 是 14 枚
  （含 `__all__`、注解位与多处散文），**别拿它当分母**。
  **两处刻意不落**别读成没做完：字符类配额（中文口令与密码管理器给的单一类长串是确定误伤，
  且它挡不住 `password2026` 这类三类齐全的弱串）、名单换成真泄露语料（那是一份需外部下载、需人维护、
  需定谁审的数据文件，属另一格决策）——两样都登记在 `docs/handoff/2026-12-22-在册未收口项.md`
  「口令复杂度/字典/复用检查零机制」一节（该节标题仍在册而正文已改口）。
  **一条射程不对称**：`users.py` 手上只有 `tenant_id`，所以「口令等于租户 slug」那一档在建号端点
  判不到，引导侧六档判满；补齐它要为策略加一次库读，等于把判据接进数据库，属另一格。
  一人多端会话列表、refresh token、`whoami` 扩键、整链真依赖串链全部不在本格（串链属本轮收口）。
  真库那八发的逐条读数在 `tests/test_auth_mysql.py` 与台账 `docs/progress/p7-round2.md` 的步 B' 那一格。
### 限流落在登录面（2026-12-22 P8 第三轮 任务 5：`core/rate_limit.py` + `api/auth.py` 那一跳 + `main.py` 的把手）

零迁移、零新依赖、三个新 `Settings` 字段（`LOGIN_RATE_WINDOW_SECONDS` / `LOGIN_RATE_MAX_ATTEMPTS` /
`LOGIN_RATE_MAX_PRINCIPALS`）、**零新提交点**（`api/auth.py` 与 `core/rate_limit.py` 都不在
`tests/test_app.py::_COMMIT_QUOTA` 表里，故配额恒 0；**别补表项**——补表项 = 批准）。
本节是限流口径的 canonical，`docs/api.md` 只放对外那一面（429 那一行与「失败一发不落库」那段），
`core/rate_limit.py` 的模块头放窗与淘汰的实现取舍，三处不互相抄。
