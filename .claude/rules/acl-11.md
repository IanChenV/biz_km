---
paths:
  - "tests/test_api_acl_server.py"
  - "src/kb/services/auth/login.py"
---
# acl · 第 11 片（自动分片，内容逐字搬自 `acl.md`）

> 母文件 `acl.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **未收口 / 仍未落的**：`dept_admin` 的部门范围判定。**这句的理由 2026-12-15 换了**——
  原文写的是「需要『文档归哪个部门』这条新数据」，而那条数据**已经在了**
  （`document.owner_dept_id`，受理期快照，唯一写者 `intake._resolve_owner_dept`）。
  缺的不再是列而是它的**可信度**：~~`department` 与 `user` 零生产写者~~（**2026-12-16 步 C' 作废这半句**，
  见下面「名册写端不派发」那一节；**结论不变，理由换了一格**：从「没有写端」变成
  「有写端但冷启动死锁，所以账面仍是空的」）⇒ 真实部署下这一步
  根本走不到（身份层先 403），只有测试夹具灌进行的那些年库才拿得到非 NULL 的归属部门。
  所以 `dept_admin` 的范围判定要等步 C' 之后才谈得上（**同一格作废**：步 C' 已落地而它没减这笔债——
  名册给出的是**人**的归属部门，不是**文档**的，且 `require_grant_admin` 的签名仍没有 `document_id`），
  且届时还得先定「文档归属部门改了怎么办」
  （见上面 `DOCUMENT_OWNER_DEPT_CHANGED` 那条零发射的读数）。闸自身的入参形状也还不兼容
  （`guards.require_grant_admin` 的签名只吃 `session` / `tenant_id` / `user_id`，
  没有 `document_id`，要判「这篇归哪个部门」得先扩签名），仍属独立一轮；
  **并发族里前两项已有读数（2026-12-14 步 V，见上一条）**：
  「两个管理员同键竞态」与「`_lock_document` 在真库上的实际串行性」不再是整族未量，只剩
  **HTTP 事务与 ACL 作业抢同一把 document 锁时 `run_once` 的等待窗口**未量（步 S 那次排除仍成立，
  `tests/test_api_acl_server.py` 的模块 docstring 逐条点名）；脏 `principal_ref` 的历史行清点入口
  按用户裁决属第五轮，不是遗漏；
  `label` 主体这条通路（`principal_ref` 认得 `label:{id}`，授权端点也**放行** `PrincipalType.LABEL`，
  但那条主体要有 `label_assignment` 持有者才有意义，而 `Label` / `LabelAssignment` 全仓零 ORM 写者——
  见本节开头那条 2026-12-15 读数，**以及它下面 2026-12-16 步 C' 的复跑**——
  那句「两半都没有生产者」今天只剩标签那一半。它原先挂在「属 P7 通讯录」，2026-12-15 之后
  兑现方换成自建名册那一族（步 C' 起），而标签写端**不在步 C' 拟做的那几枚端点里**
  （**这个数当时写的是「四枚」，落地是七枚**，两枚数都不含标签通路），
  所以它仍是一笔在册的「通路齐全、无人使用」）；
  ~~「文档软删后清理 pending ACL_RECOMPUTE」~~ 的**前半已落**（2026-12-14 步 AC 的
  `discard_pending`，见上面「本轮仍没有的」那节），只剩 running 那一支仍走 materialize 的 409 重放
  落 `failed`——**同一裁决，不是漏接**。
  步 Q 审查后**新增四条**，都钉现状而非主张：
  **离职/停用主体照样能被授权**——`_writable_subject` 只看「存在且属本租户」，不看 `left_at` 与
  `disabled`，而查询侧 `retrieval/principals.py:_load_user` 对同一个人是 fail-closed 403。
  这个相反**是刻意的**（写侧再判一遍就是与 `_load_user` 同源的第二份裁决，正是本节开头点名的漂移
  形状），但「人已离职、grant 仍有效且没人收」今天确实成立，用例
  `test_a_departed_user_can_still_be_granted_today` 只钉住这个现状。
  **这笔债 2026-12-15 起从「以后的事」变成本轮必须判**：它原先挂在「等 P7 通讯录那轮」，
  而 P7 现在就是自建轮，没有下一轮替它收尾。判之前有三条现量得先摆平：
  ①「离职」这个状态**今天连落库的通路都没有**——`user` 表零 `User(...)` 构造点（`src/` 现量），
  `left_at` 只有列声明与读端，`UserStatus.LEFT` / `DISABLED` 只在
  `retrieval/principals.py` 的 `_STOP_GRANTING_STATUSES` 里作为**读**出现，写端是步 C' 的事；
  ②所以那条 grant 今天的实际危害不是越权（查询侧对同一人已 fail-closed 403），
  而是账面残留 + 索引里多一条永不被出示的 `user:{id}` 主体；
  ③要裁的命题是「离职是否**级联撤** `acl_grant`」以及由谁触发——候选只有步 C' 的
  `disable_user` / 离职写端，或一支一次性清点脚本。裁决没下之前，别在对外文档写「离职即失权」，
  也别顺手在 `add_grant` 里补一遍判据（那是第二份真值来源）。
  **2026-12-16 步 B' 把这笔债拆成两半，只判掉前半**（追加而不覆掉上面那段——那是当时的现量）：
  ①「失权」这一维**第一次有了写端之外的兑现方**：`services/auth/login.py` 把读侧那同一批停权判据
  **前移到登录期**（四条账面痕迹 `deleted_at` / `left_at` / `status=left` / `status=disabled`
  再加一档「`status` 的值认不出」，优先级 `deleted_at > left_at > status`），所以「离职即失权」
  从在册禁令改口为**限「再进来」这一维已兑现**——对外文档可以说了，但必须带这个限定：
  它说的是「拿不到新票」，不是「已有的 grant 行被收走」。
  一张现役票 + 一个已离职的人**仍然走 403 不走 401**（接缝不判停权，定案 3），
  这条不对称是刻意的，`_unknown_user` 那句同形话没动。
  ②**后半仍未裁，且现在有了明确的落点**：级联撤 `acl_grant` 与否属步 C' 的 `disable_user` 写端——
  那一刻是一发会正常提交的 200，因此它同时是**撤销现役会话**的第一个真调用方
  （口径与「为什么不在登录路径上撤销」见 `rules/auth-roster.md`「自建登录与服务端会话」那一节）。
  ③那两句禁令**继续成立**：B' 没有在 `add_grant` 里补第二份判据，也没有让登录层读 `user.role`——
  判据仍只住 `services/acl`，本层判的是「能不能进来」不是「能看什么」。
  **2026-12-16 步 C' 兑现了 ② 的后半句，但那一句里两个名字都不对**：撤销现役会话的第一个真调用方
  确实落地了（`PUT /v1/users/{user_id}` 写完落在停权档 ⇒ 同事务撤该人全部现役票，
  `revoke_reason` 按档位映射），可它叫 `update_user` 而不是 `disable_user`；而 ② 前半那句
  「级联撤 `acl_grant` 属步 C' 的写端」**没有兑现也兑现不了**——名册侧被一枚 AST 闸封死。
  口径、判据与剩下的候选落点在下一节「名册写端不派发」的未收口清单，**上面那段按当时的写法保留**。
  - 这段沿革与逐格读数在 `docs/progress/rules-readings/acl.md`「2026-12-14 步 S 脏 principal_ref 不对称用例的替身级读数」一节（2026-12-20 外迁）。
  **修复前写下的带前缀行没有批量清理入口**：旧写法 `user:9` 与新写法 `9` 在
  `uq_acl_grant_document_principal` 下互不认（同一条授权会并成两行），单条仍有出口
  （GET 原样回显 `grant_id` + DELETE 的谓词不看 `principal_type`，正上方那条），但「全库数一下
  还剩几条脏行」今天没人做，属**未上线**故无历史包袱——真环境若已跑过写端，这条要先清点；
  **`revoke_grant` 是物理删除且零留痕**——撤了谁、撤的是哪条，只在 `ingest_job` 的 payload 里
  间接可见，`audit_log` 至今零**授权类**写者，归属「写审计」那一轮（不是本轮遗漏）；
  **「零写者」那句从今天起要加限定**：本表已有两族写者（登录那一族 `record_auth_event` 与
  工具轨迹那一族 `record_tool_traces`），但**这两族都不是授权动作**，所以本条的判定不变——
  别把它抄成「`audit_log` 零写者」，那是 2026-12-16 之前的现量。
  **真栈三条已于 2026-12-14 步 S 跑绿**（`user` 与 `department` 两支各一遍 + 派发失败回滚那条），
  `absent`（撤一条不存在的）在真 InnoDB 上仍没落过，
  撤销生效的时间上界与 `document_acl` 的投影行数刻意不主张（见 `rules/http-entry.md` 步 Q 一节）。
