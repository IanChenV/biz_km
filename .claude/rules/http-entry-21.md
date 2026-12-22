---
paths:
  - "src/kb/api/**"
  - "src/kb/api/acl.py"
  - "src/kb/api/jobs.py"
  - "src/kb/api/auth.py"
  - "src/kb/api/roster.py"
  - "src/kb/api/search.py"
  - "tests/test_acl_role_gates.py"
  - "tests/test_core_error_permanence.py"
  - "tests/test_api_documents_list_mysql.py"
---
# http-entry · 第 21 片（自动分片，内容逐字搬自 `http-entry.md`）

> 母文件 `http-entry.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **第六件是本轮唯一一条「变异复验否证了计划预期」的样本，判据要连着它的否证一起读**：摘掉
  HTTP 侧的 `ge=1` 在替身级**全绿（等价变异）**——服务层那道下界闸接住 `page_size < 1` 抛裸
  `ValueError`，而测试装配是 `app_env=local`，`main.py` 的 local-only handler 把它糖成同一个 422，
  于是**一个 422 分不出是哪枚闸产的**。`ge=1` 在生产档的作用是「钉成 pydantic 422（带 `meta.problems`）
  而不是 500」，替身级结构上区分不了（生产该支走 `Exception` 分支）。同批另一条否证：
  「坏可空形状丢约束」是 `api/search.py` 在 **`Body`** 上量到的读数，外推到 `Query` **不成立**——
  `Annotated[int, Query(...)] | None` 的约束照旧生效（`?before_id=0` 仍是 422）。写法不改，
  理由改成「一处真值 + 两族同形」。
- **详情窄读自判，列表根本不读枚举列——一条刻意不对称，别「顺手统一」**（规矩 11 的两条出路各取一条）：
  详情只有一行，读不懂 ⇒ 那一行 409 可归因；列表一整页，一行脏值让整页 409 是不可接受的形状，
  逐行丢掉又违反规矩 10（留痕不许静默）。**往任一方向统一都错**，所以两侧各自干净的解是
  「详情 `cast(..., String())` + 自己判」与「列表不 SELECT `source` / `acl_level` /
  `document_version.status`」。代价说白：脏行仍会出现在列表里——那是「列表只外发五列」换来的接受项，
  不是漏网。真库读数：一行脏 `status` 让详情 409 而列表照旧列出（`tests/test_api_documents_list_mysql.py`）。
- **`require_document_admin` 与 `require_grant_admin` 共用同一枚内部角色读**（`guards._require_role`，
  2026-12-14 步 AC 抽出）：判定只有一份，所以 README 那句「`api/acl.py` 是全仓唯一正面回答
  『谁能看这篇』的地方」指的是**判定**而不是闸本身，加第二枚闸不等于两个真值。抽出来的连带读数：
  `guards.py` 从 97% 到 **100%**——原先那句「`unknown_user` 支经 HTTP 到不了（`ActorDep` 已保证人是
  本租户的）」由步 AC 的软删用例走通：**软删用户在角色闸眼里就是「不存在」**（两格，
  `tests/test_acl_role_gates.py`，其中一格专断「漏掉租户条件的实现照样红」）。
- **软删与不存在：详情合并，删除分叉，这个反差是设计。** 详情把 不存在 / 跨租户 / 已软删
  并成同一句 404（`document_not_found`，与身份层那句 403 **不合并**——那是身份、这是坐标）；
  `DELETE` 对「已软删」回**幂等成功** + 库里那一行的**真 `deleted_at`**（不是本次时刻）。
  于是它是全仓**第一处**「同一租户内可分辨某个 id 曾经存在」的通路，三道限定缺一不可：闸先跑
  （非管理员拿不存在的坐标得 403，不可枚举性靠**次序**）；回的是调用方自己填的 `document_id`，
  一个坐标都不新增；「已软删文档的清单」本来就是回收站那一轮给同一批角色的正式能力。
- **一次删除是两个主体两次写，次序是硬的：先落墓碑，再冻作业。** 反过来排在**提交后的终态上看不出
  区别**，只在抛出那一刻看得见——墓碑没落而作业已被判死，等于把一篇还活着的文档的链路掐了，而作业行
  进终态不可回退（`uq_ingest_job_tenant_dedupe_key` 永久占位）。同一事务内的先后不需要并发就能观察，
  所以它由用例钉。`_FROZEN_KINDS` 是**白名单**且由 AST 用例守（加一枚 kind 会红），
  第四枚结算通道 `settle.discard_pending` 的口径在 `rules/workers.md`（那节从「三条通道」改口为四条：
  **无 `worker_id`、目标行是 pending、caller 在 HTTP 侧**，所以它不是 worker 通道）。
  重放支**根本不调** `discard_pending`：第二次删除不得把别人刚排出去的 pending 行判掉。
- **`job_document_deleted` 必须与可重试的 `JobStateError` 分码，两枚都是 409**：前者是「这篇文档已经
  没有下一跳」（永久），后者是「等租约」（可重试）；合并成一个码就把「该死的」与「该等的」压成一档。
  新码进**永久名单**是第三处同步（`tests/test_core_error_permanence.py` 会红，红话不告诉你是哪一种，
  见步 W 那一节）。
- **仍未收口（范围，不是遗漏）**：物理删除与回收站（`Document.kb_id` 是 RESTRICT、`document_version`
  是 CASCADE，两者的列级后果完全不同）；索引侧清理（`document_acl` 是投影不是真相，不手删它的行）；
  kb 软删的连带（**软删库的文档仍列在列表里**，与今天 `/v1/search` 不按 kb 软删收窄是同一个现状）；
  per-owner 可见性（与 `api/jobs.py` 同一取舍，收窄属后续轮且要三处一起）；重解析（`REINDEX_ALL`
  连 handler 都没有）；**以及一条不许写的话**——真库那两格只证「两端各自真的持锁」，
  **别读成「死锁已排除」**，激活 / 软删写端与 hop INSERT 的交错仍未量（第四轮同一条裁决）。
### 身份与名册那两节的位置（2026-12-20 整节切出）

「自建登录与服务端会话」与「名册写端一族」两节逐字搬到了 `rules/auth-roster.md`，本文件不再持有它们。
分界线仍是原来那句：**本文件管「请求怎么进来、错了怎么回」，`rules/auth-roster.md` 管「进来的这个人是谁」，
`rules/acl.md` 管「他能看什么」**。改到 `api/auth.py` / `api/roster.py` 时本文件与那份会同时加载
（`src/kb/api/**` 命中这里，身份那一半命中那边），这不是重复而是两层各有话要讲。
