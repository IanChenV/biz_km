---
paths:
  - "src/kb/core/errors.py"
  - "src/kb/db/models/enums.py"
  - "frontend/src/api/envelope.ts"
  - "src/kb/services/acl/grants.py"
  - "src/kb/services/acl/guards.py"
  - "src/kb/services/qanswer/reads.py"
  - "tests/test_frontend_stub_values.py"
---
# web · 第 02 片（自动分片，内容逐字搬自 `web.md`）

> 母文件 `web.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


## 契约里挑出来的、界面最容易写歪的九格

每一格都对应一条后端事实，指针给到 `docs/api.md` 小节名或测试函数名。

1. **时间只走一根管子**。后端回的是 naive UTC ISO（无 `Z`），而 `new Date("2026-12-18T03:04:05")`
   按**本地时间**解析，antd 内部的 dayjs 默认同样。`api/time.ts` 是全仓唯一时间通路，
   `api/client.ts` 不做隐式转换。漏掉的症状是差 8 小时且没有任何闸会响。
2. **三族游标方向不可统一封装**。知识库 / 名册是 `after_id` ASC，文档是 `before_id` DESC 且数据键叫
   `documents` 而不是 `items`，问答会话是 `before_id` DESC 而它的数据键叫 `sessions`，
   问答消息是 **`after_ordinal` ASC 且序标键不是 id**。`useKbList` 与 `useDocList` 刻意不共用实现，
   历史那一族另写两份——顺手合并会把方向搞丢。**另外两格会静默**：
   `after_ordinal` 的下界是 `ge=0`（`ordinal` 从 0 起），照抄 `before_id` 那族的 `gt=0` 会把第二页
   永远 422 掉，而它看起来完全像一个正常的边界校验。
   **停不停只判 `has_more`，绝不判游标是否为 null**：后端契约是「空页 ⇒ 游标 null，非空页 ⇒ 本页末项，
   **末页也给数**」（`services/qanswer/reads.py` 的 `QaMessagePage` / `QaSessionPage`，与文档列表逐字相同）。
   所以「`next_* === null`」说的是「这一页一条都没有」，**不是**「后面没有更多」——拿它当停止条件，
   恰好整页的末页会多发一发空请求才收住（不崩，但白跑一趟，而症状是一个看不出来的性能形状）。
   另一头同理：`data.messages` 为空数组 + `has_more: false` 是「这场对话没有消息」，
   与 404「这场对话读不到」是两件事，界面要分开渲染。
3. **信封 `meta` 只有五枚键**（`has_more` / `next_after_id` / `next_before_id` /
   `next_after_ordinal` / `problems`），全仓**零 `total`、零 `page_size` 发射点**。
   所以界面不许显示「共 N 条」，也不许回显「每页 N 条」，也不许显示「共 N 场会话」（会话列表同样不交
   总数，且行里没有 `message_count`——那一格是聚合，后端刻意不算）。
   - **`problems[].reason` 是 pydantic 的整句 `msg`，不是短码**（`src/kb/core/errors.py` 的
     `_validation_error` 取的就是 `err["msg"]`，例如「Input should be greater than 0」）。
     所以页面只许把它**原样画出来**，**不许按它分支**——那是会随 pydantic 版本改写的英文句子。
     可分支的那一格是 `error.code`。（2026-12-20 现量；`frontend/src/api/envelope.ts` 的注释
     此前写的是「英文短码」，是假的，已就地改注释（`Problem` 的**接口体一字未动**）；
     改因抄在 `docs/progress/p8-round2.md` 格 5-B 第 4 节。）
   - 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/web.md`「第 3 格「只有四枚」被第五枚 `meta` 键顶掉的沿革」一节（2026-12-20 外迁）。
4. **成功恒 200，没有 201**。上传看去重要看 `deduped`，不看状态码；去重命中时四个坐标加 `job_id`
   **全 null 但键永远在场**——分支判**值**不判**键**，且命中支不许跳详情（会跳向 `/documents/null`）。
5. **`GET /v1/documents` 的行里没有 `status`**。列表页因此没有状态可渲染，
   **不许逐行拉详情补状态**（列表侧没有 N+1 闸，一次建库能打出几百发详情请求）。状态只出现在详情与轮询。
6. **授权回执四档全 200**，`absent` 不是 404 也不是失败，且**它的 `grant_id` 为 null**（没有行可给；
   回显请求里的 id 会让人以为库里有一条）。`revoked` 与 `created` 都在值域里，
   所以只有分支判据挡得住把它们写串——`tests/test_frontend_stub_values.py` 就是为这一族立的。
   真值源是 `src/kb/services/acl/grants.py`（服务层枚举，不在 `db/models/enums.py`）。
7. **GET 遇到读不懂的 `principal_type` 是整列 409，写侧方向刻意相反**（加/撤都不读那一列）。
   后果是一个界面形状：整页读不出来时**没有行可以点撤销**，而处置恰恰是撤销那一条，
   所以 409 那一支必须留「按编号撤销」的窄入口。口径在 `rules/acl.md`「文档授权的写侧」一节。
8. **`principal_ref` 是裸数字串**（`"7"`，不是 `"user:7"`），展示串只在 `api/acl.ts:grantDisplayRef`
   拼一处。**「既有行不做姓名富化」这句 2026-12-19 由用户裁定推翻**（屏上一串 `user:3` 不是人话），
   原句的理由仍然成立：名册下拉只有第一页，「换不出名字」不许画成空白——所以形状改成**两行**，
   上面是人话名，下面是 `user:3` 原样留作账面坐标（富化只增加信息，从不替换掉账面串）。
   唯一产地 `features/documents/aclSubject.ts`，它吃 `useAclSubjects()` 的**逐族失败位**——
   `loaded` 对「读失败」与「读到空表」同形，拿它判降级档会把一次运维故障说成「这个人不存在」。
   五档不合并（同规矩 10）：认得出 / 名册没读出来 / 名册还在读 / 不在第一页 / 名册里没有这个人，
   另加 `label`（**没有名册读端**，直说没有通路）与认不出的 `principal_type`（原样交出处置串，
   折进「用户」就是把一次脏值说成一档正常主体，见第 9 格）。
   同一族的**库编号→库名**住在 `features/kb/kbName.ts`，两份刻意不共用：那里的边界是一枚读端的
   名单，这里是两族读端各有成败，硬合成一个可选字段笛卡尔积，少一格是静默的。
9. **角色分派一律判「∉ 放行集」，绝不写「`=== null` 才隐藏」**。规矩 11 那一档：`role` 脏值既不是
   合法档也不是 null。这一条在 `shared/guards.ts` 与 `AppShell.vue` 两处都要成立。同类：认不出的枚举值
   **原样显示**，不许折进最近的一档（折档就是把一次真写入说成没写）。
   - **同一条纪律 2026-12-20 在审计面长出第二层：入口的可见性不是一枚布尔，因为后端有两个
     互不包含的放行集。** 真值源 `src/kb/services/acl/guards.py` 的 `_ADMIN_ROLES`
     （`kb_admin` + `super_admin`）与 `_AUDIT_READER_ROLES`（`auditor` + `super_admin`），
     交集恰为 `super_admin`（判据 `grep -rn "^_ADMIN_ROLES\|^_AUDIT_READER_ROLES" src/kb/services/acl/guards.py`）。
     所以一枚 `adminOnly` 在**两个方向上都错**：`true` 把该看得见账的 `auditor` 挡在门外，
     `false` 让点得进去必吃 403 的 `kb_admin` 看见入口。**形状因此是档位**：
     `AppShell.vue` 的 `type NavGate = 'open' | 'manage' | 'audit'` 配
     `GATE_TESTS: Readonly<Record<NavGate, (role) => boolean>>`——新增一档忘了给判定是
     `vue-tsc` 当场红。**不许退成布尔，也不许拼两枚布尔**：两枚布尔能表达「同时要管理面与审计面」
     这一格服务端不存在的组合，且没人会红。同理 `shared/guards.ts` 里**不许出现取并集的封装**
     （`canManageOrReadAudit` 一类）：并集一存在，本条纪律就在共享层被绕过去，而共享层正是
     每个页面都会 import 的地方。
   - 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/web.md`「第 9 格 2026-12-18 的库侧读数（退 1265、空串折叠、隐式默认）」一节（2026-12-20 外迁）。
