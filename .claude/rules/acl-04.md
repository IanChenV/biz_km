---
paths:
  - "src/kb/api/roster.py"
  - "src/kb/workers/hop_index.py"
  - "src/kb/services/acl/grants.py"
  - "tests/test_job_chain_closed.py"
  - "src/kb/services/acl/recompute.py"
  - "src/kb/services/ingest/intake.py"
  - "src/kb/services/roster/departments.py"
---
# acl · 第 04 片（自动分片，内容逐字搬自 `acl.md`）

> 母文件 `acl.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **派发只在 `dispatch_acl_change` 判一次「要不要排队」**：不该排队的触发点返回 `None` 而不是抛错，
  且四个组织事件（`DEPARTMENT_MOVED` / `USER_MEMBERSHIP_CHANGED` / `LABEL_MEMBERSHIP_CHANGED` /
  `USER_LEFT`）**刻意不排**——落一行 job 反而是错的，排队会把收权推迟到「有 worker 领到它」那一刻，
  而那个窗口里文档照旧可见；那四档今天的**实效**与三条现量写在下一条。`batch` 必填：
  `ingest_job` 的终态行只改状态不删行，`(tenant_id, dedupe_key)` 唯一约束是**永久**的，
  键里若只有 (触发点, 文档)，「一周后同一文档又收一次权」会被判成重复事件丢掉。
  `document_id` 走**列**而不是塞进 payload（它是 `queue._require_target` 的校验对象，藏在 payload 里
  就没人校验它属不属于本租户），`version_id` 恒 `None`（ACL 作用域是文档；带 version 会把 EMBED 的
  「一版一条」坐标语义混进来，而「只刷这一版」恰是滞留的形状）。`AclTrigger` 是 `StrEnum`，实例与
  裸串哈希相同，所以 `PLAN_TABLE[raw_str]` 照样命中、一路走到 `dedupe_key` 取 `.value` 才炸裸
  `AttributeError`——**必须在派发点做枚举转换**。`needs_index_rewrite` 比的是 `touches_stores`
  （rewrite **或** sync），不是 `rewrite_document_acl`：`VERSION_ACTIVATED` 为真但不重算主体集，
  想区分这两件事要读 `RecomputePlan.rewrite_document_acl`。
- **四个组织事件：定案不改，但 2026-12-15 改口时它自己那半句是假的**（步 A'-3b 现量）。
  「刻意不排」这条**不因三家 IM 作废而翻**——排 job 把收权推迟的论证与来源无关。要一并写下的是三条：
  - 那四档的**生产者原本长在已作废的通讯录回调里**。步 C' 的名册写端落地后它们**依然零发射方**——
    这不是漏接而是判定（canonical 在下一节「名册写端一个 ACL 作业都不派」）：
    `services/acl/recompute.py` 的 `PLAN_TABLE` 读得到它们，而 `dispatch_acl_change`
    从未以这四档被调过，2026-12-16 复跑判据仍是那个答案。
    沿革留着读：2026-12-15 那通现量写的是「第一个兑现方是本轮步 C' 的 `services/roster/` 写端」，
    **这句被步 C' 自己否证**——名册确实第一次有人写这四张表，但它一个作业都不派。
    所以对外文档今天仍不许写「部门移动会自动让谁看不见」，且理由从「没人写」换成了「写了也不排」。
    **2026-12-16 交付前复核把理由链推进到第三代**：部门那一族今天**连改写通路都没有**——
    `services/roster/departments.py` 只有 `create_department` / `list_departments` 两支业务函数，
    `api/roster.py` 七枚端点里没有 `PUT /v1/departments/{department_id}`（判据
    `grep -c '@router\.' src/kb/api/roster.py` → 7），所以改名 / 挪父 / 调排序一律无处触发，
    那四档里的部门侧事件在可预见的部署里**不是「排不排」而是「造不出来」**。
    **这一格不改判定只改射程**：「刻意不排」仍然成立，而且比原先更强——原先要防的是
    「日后加了 PUT 就顺手排 job」，今天先得回答「要不要有那枚 PUT」（属步 D' 之后的名册补全，在册）。
  - **现量的分档（步 A'-3b，2026-12-16 步 C' 复跑未变）**：九档触发点里只有**四档**有生产发射方——
    `DOCUMENT_LEVEL_CHANGED`（`services/ingest/intake.py`）、`VERSION_ACTIVATED`
    （`workers/hop_index.py`）、`GRANT_ADDED` / `GRANT_REVOKED`（`services/acl/grants.py`，
    四处调用点三份文件，与 `tests/test_job_chain_closed.py` 的根集同源）。
    零发射的是**五档**：上面那四档组织事件，**加上 `DOCUMENT_OWNER_DEPT_CHANGED`**。
    最后一档值得单独点名：它属**会重写 `document_acl` 并同步索引**那一族，
    所以「改一篇文档归属哪个部门」今天既无端点也无通路——`document.owner_dept_id`
    的唯一写者是受理期那次快照（`intake._resolve_owner_dept`），写完不再动。
    步 C' 落的是**人的**主部门（`user.primary_dept_id`）与归属边（`department_membership`），
    不是**文档的**归属部门——两件事名字像、列不同，别拿前者当这一档的来源。
    日后开这枚写端时派发点必须同批接上，否则就是一次**静默的扩权/收权不生效**。
  - 「正确处置是查询期展开自然收窄 **+ 缓存失效**」这半句里**只有前半今天成立**：
    查询侧 `retrieval/principals.py` 每次检索现算（闭包 / 归属 / 用户状态逐条现读，
    离职与停用 fail-closed 停权），所以收权本来就是即时的。而 `CacheScope` 那四档
    （`DEPARTMENT_SUBTREE` / `SINGLE_USER` / `LABEL_HOLDERS` / `TENANT_ALL`）**全仓零消费者**——
    只有 `recompute.py` 自己把它们写进计划表，没有任何一处读它；
    `TOPIC_PRINCIPALS_STALE` 同属「outbox 三个 topic 继续零生产者」那一族。
    于是那四档 plan 的**实效**只剩 `job_kind=None`（不排）+ `rewrite/sync=False`（不动索引）。
    缓存那一半是给「日后真加主体缓存」预留的形状，而**加缓存那一格必须同批把 `cache_scope` 接上**——
    否则「部门移动后旧主体集被复用」会第一次变成真问题，而那正是这半句此刻替产品许下的诺。
