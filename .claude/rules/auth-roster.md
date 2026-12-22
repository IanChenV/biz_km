---
paths:
  - "src/kb/core/credentials.py"
  - "src/kb/services/auth/**"
  - "src/kb/services/roster/**"
  - "src/kb/api/auth.py"
  - "src/kb/api/roster.py"
  - "src/kb/processes/bootstrap.py"
  - "src/kb/db/models/auth.py"
  - "tests/test_auth*.py"
  - "tests/test_roster*.py"
  - "tests/test_bootstrap*.py"
  - "tests/test_core_credentials.py"
  - "tests/roster_support.py"
  - "tests/roster_flow_*.py"
  - "tests/test_process_bootstrap.py"
---

# 身份与名册：登录、会话、名册写端

> 跨模块硬规矩与「改什么先读哪份」的索引表在全局 `CLAUDE.md`，本文件只放该模块的口径与实测出处。
> 本文件 2026-12-20 由 `rules/http-entry.md` 整节切出（切的是「自建登录与服务端会话」与「名册写端
> 一族」两节，正文逐字保留）；信封、错误码表、进程入口、静态挂载与其余读端一族仍在
> `rules/http-entry.md`，两层的分界写在下面第一节的开头那句。`rules/acl.md` 管的是「他能看什么」，
> 与本文件的「进来的这个人是谁」不是同一层。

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
  - 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/auth-roster.md`「「B' 当天那两句是史实，读成今天是假话」的沿革注」一节（2026-12-20 外迁）。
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
  - 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/auth-roster.md`「2026-12-16 在 kb_p7r3 的现量（1062 那格）与判 `LOWER()` 的依据」一节（2026-12-20 外迁）。
  同一族的第二条真库读数：`_read_user("alice   ")` 回 None（`utf8mb4_0900_ai_ci` 是 **NO PAD** 族，
  尾部空格参与比较）⇒ 登录侧那句 `strip()` 是**承重**的，不是整洁。
  （第一条读数在 `docs/progress/rules-readings/auth-roster.md`「2026-12-16 在 kb_p7r3 的现量（1062 那格）与判 `LOWER()` 的依据」一节）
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
  - 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/auth-roster.md`「登出 CSRF 次序的变异复验 T1（2026-12-16）」一节（2026-12-20 外迁）。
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
  - 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/auth-roster.md`「步 B' 的端点那七件落点与七件清单的沿革算账」一节（2026-12-20 外迁）。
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
- **配成 0 或负数在构造期就拒，不读成「关掉限流」。** 三档各有静默坏法：窗为 0 ⇒ 每笔立刻过期
  （永不拦人）；额度为 0 ⇒ 所有人都被拦（登录端点下线）；桶上界为 0 ⇒ 写完就淘汰（永不拦人）。
  首尾两种在响应上都是「一切正常」，所以**两侧都要**：`Settings` 的 `gt=0` / `le=…` 管 env 来的值，
  `RateLimitPolicy.__post_init__` 管直构造（测试与将来的调用方）。锚
  `tests/test_core_rate_limit.py::test_policy_refuses_numbers_that_would_disable_it_silently`（四发参数化）。
  `rate_limit_policy_from_settings` **不做清洗也不兜默认**：把脏值折成「安全默认」正是上面那三档的同一种静默。
- **滑动窗与「每 N 秒对齐清零」在这一族里分得开，而只有一发钉得住它。** 时间轴写在
  `test_the_window_is_sliding_not_a_fixed_bucket` 的 docstring 里（窗 10s、上限 2，t=9/t=10 各消耗，
  t=11 必须拒）。变异复验那一通否证了「只有这一发分得开」：只换 `recorded` 的谓词时红**两发**
  （另一发是 `test_a_denied_attempt_neither_extends_the_lockout_nor_the_count`，它断窗内计数，
  清零同样打乱它）；**而第一版变异把 `cutoff` 一起改进了 `_reclaim`，红十发且归因不干净**——
  红因从「固定窗」变成「过期口径也换了」。处方同格 20 那条：变异只许改**一个**事实，
  否则红数说明不了牙齿在哪。
- **公开面四枚，其中两枚今天零生产消费者**（格 10 那笔 `allow()` 的账同形，2026-12-22 现量）：
  `consume` 的生产调用点恰好一处（判据 `grep -rn "\.consume(" src/` → `api/auth.py` 那一枚），
  而 `attempts()` 与 `tracked_principals()` 在 `src/` **零命中**（判据
  `grep -rnE "\.(attempts|tracked_principals)\(" src/` → 0，`tests/` 侧另有若干）。
  **别把这读成「有观测面」**：运维快照五区里没有它，`GET /v1/ops/metrics` 读不到「本进程拒了几发登录」，
  被拦次数今天**只在日志里**（上面那条 `auth_login_rate_limited`）。清单一发
  `test_the_verdict_is_a_value_object_and_the_store_is_not_exposed` 按名字集合钉住这四枚，
  所以日后想加 `reset()` 之类的旁路会先被问「这条通路生产里谁调」。
- **三条逃逸段是射程不是缺陷**，它们合起来说的是「本件没有全局 CPU 上界」：
  ① **键随用户名变**——攻击者轮换用户名，每枚新名字都是满额度，撞上桶表上界后**淘汰是失败开**的
  （被挤掉的人重新拿满，锚 `test_the_bucket_store_is_bounded_and_eviction_fails_open`），
  所以「用户名喷洒」这条路本件**挡不住**；上界挡的是「一枚键一份无界内存」这个第二 DoS，
  不是挡喷洒本身。② **每副本各一份**，n 个副本 = n× 额度。③ **重启清空窗**（进程内字典，无持久化）。
  锚 `test_a_second_process_starts_with_an_empty_window`。
  **本节那句部署硬要求因此换了分工而不是被撤销**：「界面与进程不得直接暴露公网」从「唯一的兜法」
  降为**第二层兜法**——挡喷洒、挡全局 CPU 上界仍然只有网关那一层（载体是
  `api/identity.py:warn_identity_source` 的 `session` 那一句与 `docs/api.md` 的「身份来源」一节，
  两处都写着「每副本各一份且重启清空」）。
- **状态：替身级。** 十二通变异复验各退 1 且点名预期用例（逐通红数在
  `docs/progress/p8-round3.md` 格 21）；**真栈、多副本、生产机 scrypt 耗时三样都没量**——
  那个 0.074s 是本机数，而「十几个 QPS 吃满一核」是从它算出来的，生产机数字未量。
  按规矩 24，本节任何一条都只到替身级；并发那一发的锚是
  `test_concurrent_attempts_cannot_overshoot_the_cap`（二十四根线程，放行总数**恰好**等于上限）。

### 名册写端一族（P7 第二轮 步 C'：`api/roster.py` + `services/roster/`）

零迁移、零新配置、零新依赖。七枚端点：`POST|GET /v1/departments`、`GET|POST /v1/users`、
`PUT /v1/users/{user_id}`、`GET|PUT /v1/users/{user_id}/departments`。
**业务判据的 canonical 在 `services/roster/` 三份模块头，对外字段表在 `docs/api.md`，
本节只写跨层的那一面**（三处各管一层，别互相抄——步 AA/AB/AC 立的分界）。

- **成功码恒 200，本模块不出现 201**。现量：`grep -rn "status_code" src/kb/api/` 只有 `health.py` 一处。
  - 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/auth-roster.md`「成功码 grep 的交付前复核（判据自污染，2026-12-16）」一节（2026-12-20 外迁）。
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
  - 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/auth-roster.md`「第四枚 reason 码是交付前复核补的，不是原设计」一节（2026-12-20 外迁）。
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

