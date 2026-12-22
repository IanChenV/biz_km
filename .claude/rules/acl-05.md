---
paths:
  - "src/kb/api/roster.py"
  - "src/kb/workers/dispatch.py"
  - "tests/test_mainline_lite.py"
  - "src/kb/workers/hop_index.py"
  - "src/kb/services/acl/grants.py"
  - "src/kb/services/ingest/intake.py"
---
# acl · 第 05 片（自动分片，内容逐字搬自 `acl.md`）

> 母文件 `acl.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **handler 是一条自愈合投影，不看 trigger**：一律 `materialize → sync`。换来的成本是
  `VERSION_ACTIVATED` 那类「只该同步索引」的触发点多做一次幂等 materialize（写 0 行）；挡掉的是
  「payload 缺键 / 值不认识 / 有人绕过 dispatch 直接写表」三类无界形状，而按 trigger 分支的 handler
  每种都要单独想清楚走哪条分支，漏掉的那条通常是收权。**MySQL 写在前、索引写在后**：handler 抛异常时
  `run_once` 回滚整条 job，Milvus 不回滚——把不可回滚那一步排最后，剩下的窗口只有「索引已写、结算未
  提交」。反过来排会留下「MySQL 回滚到旧集合、索引已写新集合」，那是一次**扩权**，方向比漏刷更坏。
- **主链路端到端（本轮第一验收项）**：`tests/test_mainline_lite.py` 三条用例串 P1→P2→P3，全程不手写
  任何 `DocumentAcl` / `Chunk` / 索引行。只有整链能暴露的三件事：四跳摘要对齐
  （`content_sha256` / `ir_sha256` / `ChunkConfig.digest()` / `acl_version_of` 各自段内自洽过，
  跨段漂移只有跑下来才看得见）；查询侧与物化侧拼的是**同一批串**（定案 2 的唯一实证——分段用例两边
  同出一个函数，命中是必然）；收权是真收权（撤销后召不回，且空集那一支走的是 `delete_by_document`）。
  写这条用例时两条口径要记住：**Lite 的 COSINE 与向量长度无关**（假向量都沿同一根轴 ⇒ 距离同分），
  所以召回断言按 `(document_id, version_id)` **集合**而不是次序；每条负断言必须有同用例内的正对照
  （「局外人召不回」只有在「同事召得回」旁边成立时，断的才是收权而不是检索本身坏了）。五项变异复验
  全部命中：查询侧 dept 串偏移、`acl_sync` 等值比较写反、emptied 分支永假、文档级读收窄成只刷最新版、
  `activate_chunks` 不翻 `is_active`。
- **本轮仍没有的（不是遗漏，是范围）**：~~`dispatch_acl_change` 的**授权侧调用方**~~ ——
  **2026-12-13 步 Q 已销账**；本项余下那一路**换了两次名字**——2026-12-15 之前写的是「P7 通讯录回调」，
  2026-12-16 步 C' 之后它是**已落地但不派发**的自建名册写端（`services/roster/`）。
  **那句「组织与人员一变就要重算主体集」今天不成立**，成立的是它的替代形状：
  主体集在查询期现算，名册改的是它的**输入**，所以不排 job 也即时生效。
  判据、代价与「什么时候必须回来接上」写在下一节，别在这一条里重述。
  沿革留着读：步 I 第一个调用点在
  `workers/hop_index.py` 以 `AclTrigger.VERSION_ACTIVATED` 派发（当时未注册）；步 K 五个 kind 全部
  注册，且 `services/ingest/intake.py` 在受理同一事务里以 `DOCUMENT_LEVEL_CHANGED` 派发首版主体集；
  **步 Q** 补上的是最后一类——`services/acl/grants.py` 的 `add_grant` / `revoke_grant` 以
  `GRANT_ADDED` / `GRANT_REVOKED` 派发，于是「改授权没有生效路径」那句不再成立，
  新增口径见下一节。canonical 见 `.claude/rules/ingest.md`）、
  outbox 三 topic 的落行与投递器（继续零生产者）、全库回填入口（要带并发预算，
  独立一轮）。**「文档软删后清理 pending ACL_RECOMPUTE」已于 2026-12-14 步 AC 落前半**——
  新通道 `settle.discard_pending`（不是 `abandon`，判据不套「无持有者」那半条）按
  `(tenant_id, document_id, kind ∈ 白名单, PENDING)` 定点判死，白名单**含** `ACL_RECOMPUTE`；
  **而它能扫到那一员靠的是候选键取 `document_id` 而不是 `version_id`**——`dispatch_acl_change`
  排它时 `version_id` 恒 NULL（`workers/dispatch.py`，权限变更挂在文档上），
  按版本键扫会**静默漏掉**（零行命中而回执仍报「冻结了 N 条」）。
  **后半没做**：running 那一族撞上墓碑时，接住它的仍是 `materialize._read_document_facts`
  那句 `deleted_at IS NULL` → 409 **不带**永久标记 → 重放到 `max_attempts` 落 `failed`。
  结果 fail-closed（已删文档不会被刷进索引），代价是多烧三轮 + 终态与其余四跳分叉
  （`rejected` = 无人跑、`failed` = 跑过且每次 409）。不在本跳入口加判定的两条理由与「结算有
  **四条**通道」那条一起写在 `.claude/rules/workers.md`；翻后半要单独裁，
  它动的是本节定案那一族「不存在 / 跨租户 / 已软删同句」的不可枚举性——在入口再判一次
  等于给同一件事第二个真值来源。
### 名册写端不派发（P7 第二轮 步 C'：`services/roster/` + `api/roster.py`）

七枚端点：`POST|GET /v1/departments`、`GET|POST /v1/users`、`PUT /v1/users/{user_id}`、
`GET|PUT /v1/users/{user_id}/departments`。**零迁移**（head 仍是步 B' 的 `0007_auth_session`——
名册只写既有表，不碰 schema）、零新配置、零新依赖。
**本层与上一节方向相反：`services/acl/grants.py` 写完必须同事务派发，`services/roster/` 写完一个都不派**。
两边都对，抄错方向的两种下场都在下面，别顺手统一。
- **判定与理由**：主体集在查询期现算（`retrieval/principals.py:principals_for_user`），
  而名册改的是它的**输入**——`department_closure` / `department_membership` / `user.status`。
  所以「不排 `ACL_RECOMPUTE`」不等于「变更不上效」：下一次检索就读到新账，**收权本来就是即时的**。
  排 job 反而会把收权推迟到队列排空之后（那是本节上面「四个组织事件」那条定案，
  与 IM 作废无关，步 C' 没有翻它，只是从「没人生产能翻」变成「有人写而选择不翻」）。
