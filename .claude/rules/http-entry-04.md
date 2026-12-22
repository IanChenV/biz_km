---
paths:
  - "tests/test_app.py"
  - "src/kb/api/identity.py"
  - "tests/test_api_identity.py"
---
# http-entry · 第 04 片（自动分片，内容逐字搬自 `http-entry.md`）

> 母文件 `http-entry.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **`identity_source` 的第三档 `session`：已定案（2026-12-15 步 A'-3c）→ 已落地（2026-12-16 步 B'）**。
  登记那一天这份 Settings 只有两档——`disabled`（默认，**不看头**）与 `trusted_headers`（开发期接缝，
  也是永久的网关部署契约，**不是**「等真登录来了就删的临时件」）。第三档按上面那句「换的是凭据来源、
  接缝不动」加：凭据换成服务端会话（HttpOnly Cookie），**不用 JWT**——这个产品刚在「撤销立刻可见」上
  花过本钱（步 R 量过真 standalone 的撤后窗口、步 AC 给墓碑立了唯一写者），而 JWT 撤不回；
  `ActorContext` 装配、`_unknown_user` 那条不可枚举防线、`_CALLS` 那批端点门禁与 `whoami` 的键集闸
  **全部原样复用**，一字未动（兑现读数见 `rules/auth-roster.md`「自建登录与服务端会话」那一节）。
  当年钉的三条落地时都成立，逐条补它的现量：
  ①**默认值没动**——`disabled` 仍是默认，加档不等于放开，红在请求上而不是红在配置上。
  A'-3c 那句「按档位各写一句的告警必须与 `README` 起栈一节同批改」兑现成
  `warn_identity_source`（**函数名从 `warn_trusted_identity` 改过**：旧名说的是「我们信了客户端自报」，
  `session` 档信的是我们自己签出去又读回来的行，两档警告内容不同，留旧名等于让读日志的人以为同一件事。
  `trusted_headers` 那一句**逐字保留**，所以它的既有变异复验不必重做）；
  ②**登录期与运行期故意不对称**——`resolve_actor` 在 `session` 档同样不判任何身份事实，
  一张现役票 + 一个已离职的人走的是那句 **403 不是 401**，判据仍只有 `principals_for_user` 一处；
  ③**零新提交点**——登录走既有 `get_session`、服务层只 flush，
  `tests/test_app.py::_COMMIT_QUOTA` 未改也未红（说的是**该步那一张表**；表里今天的键数在
  下面「问答流式端点」一节那条规矩 5 里）。
  步 B' 那句「仓内零限流」在它自己那一步为真，而**它 2026-12-22 起为假**（追加，不覆掉那条沿革）：
  任务 5 把按 `(租户, 用户名)` 的滑动窗接进了登录面，口径 canonical 在
  `rules/auth-roster.md`「限流落在登录面」一节，这里只留跨层那两面。
  **那句部署硬要求没被撤销，它换了分工**——从「唯一的兜法」降为**第二层兜法**：窗是每副本各一份、
  重启清空、且键随用户名变（轮换用户名撞上桶表上界后淘汰是失败开），所以**全局 CPU 上界仍归网关**。
  **不要把它读成「DoS 已缓解」**：0.074s/次 仍是本机数（生产机从未量），那半笔债原样留在 `CLAUDE.md`。
  改口的载体是两处而不是一处：`api/identity.py:warn_identity_source` 的 `session` 那一句（它的
  kwargs 键集由 `tests/test_api_identity.py` 钉住，故改文案不改形状）与 `docs/api.md` 的「身份来源」
  一节；本文件上面那条「文档要求部署在不可直接公网访问的位置」说的是同一件事的**部署面**，不必改口。
- **身份接缝的唯一性靠类型兑现**（定案 3）：端点拿到的只有 `ActorDep`（一个 `ActorContext`），
  拿不到裸身份头。想绕过必须显式去读 `request.headers`，那一行在 review 里看得见。三条会写歪的：
  **形状闸排在查询之前**（`principals_for_user` 对非正 id 报 403，放它过闸就把客户端写法问题
  说成权限问题，而且已经烧了一次 `SELECT user`——用例因此断的是**调用次数为 0**，不只断状态码）；
  **绝不重复查询层已做过的裁决**（在这里补一句 `session.get(User, …)` 就把「不存在 / 跨租户 /
  软删 同句文案」那道不可枚举防线拆掉）；**判据与 ACL 侧刻意各写一份**（`principal_ref` 吃的是
  **我们库里存下的数值 id**（它拼的是 `<类型>:<十进制正整数>`，`everyone` 走占位符 `*`；
  2026-12-15 之前这里写的是「库里存下的 `external_id`」，而那张 `external_identity` 表已被
  `0006_im_layer_removed` 整表 DROP，措辞当场作废、**但两侧不对称的理由不变**），
  坏了报 409 修数据；身份头吃的是网络上来的字节串，坏了要在烧查询
  之前 422。真去 import 它，它抛裸 `ValueError`，而 `errors.py` 没有 `ValueError` 映射 ⇒
  一个 `x-user-id: abc` 会变成 500「服务内部错误」）。归一化只收 HTTP 已折掉的 OWS 与全 ASCII
  十进制；**不用 `str.isdigit()`**（全角数字返回 True 且 `int()` 照样认，于是全角的「1」与 ASCII
  的「1」成为同一个人的两种写法）。
- **身份头出现多次一律 422，不当「取第一条」处理**（`api/identity.py:_identity_value` 用
  `getlist` 量长度，2026-12-12 补）。`Headers.get` 取**第一个**匹配（fastapi 0.165.2 + starlette
  1.10.0 实测），所以网关若是**追加**而不是覆盖，客户端抢先塞一条 `x-user-id` 就挑走了身份。
  `warn_identity_source` 的 `trusted_headers` 那一句把「网关负责覆盖」当成部署前提，而接缝自己不验证
  它（步 B' 起这一族按档位各写一句，函数换了名字）——`whoami` 时代
  这只是看错计数，`POST /v1/documents` 起它写进 `document.created_by` 与 `owner_dept_id`，
  **归属伪造事后不可追**。判据按**次数**不按「第一条能否解析」：两条就拒，哪怕第二条是垃圾
  （实测旧写法下 `x-user-id: 3` + `x-user-id: zz` 仍拿到 200，第二条连合法性都不查）。文案里
  不回显值也不报次数——`error.message` 原样出到客户端，两者都是「我们读到了哪一条」的旁证。
