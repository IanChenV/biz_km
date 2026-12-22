---
paths:
  - "src/kb/core/db_sync.py"
  - "src/kb/api/identity.py"
  - "tests/test_core_db_sync.py"
  - "src/kb/services/roster/users.py"
  - "src/kb/services/auth/sessions.py"
---
# auth-roster · 第 02 片（自动分片，内容逐字搬自 `auth-roster.md`）

> 母文件 `auth-roster.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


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
