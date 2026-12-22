---
paths:
  - "src/kb/workers/hop_index.py"
  - "src/kb/services/acl/grants.py"
  - "src/kb/services/roster/users.py"
  - "src/kb/services/ingest/intake.py"
  - "tests/test_roster_departments.py"
---
# acl · 第 06 片（自动分片，内容逐字搬自 `acl.md`）

> 母文件 `acl.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **派发点在步 C' 之后仍是四处三文件**，判据（按**调用式**扫而不是按名字扫：名册的两份模块头
  正文里点名了 `dispatch_acl_change` 解释「为什么不派」，按名字数会数出 2 处假命中）：
  ```bash
  grep -rnE 'dispatch_acl_change\($' src/                                        # 5 行 = 一枚 def + 四处调用
  grep -rnE 'dispatch_acl_change\($' src/ | grep -v 'def dispatch' | cut -d: -f1 | sort -u   # 3 份文件
  grep -rnE 'dispatch_acl_change\($' src/kb/services/roster/ src/kb/api/ | wc -l            # 0
  ```
  四处住在 `services/acl/grants.py`（`add_grant` / `revoke_grant` 各一发）、
  `services/ingest/intake.py`、`workers/hop_index.py`。
  **名册不派发不是注释许诺的，是三枚 AST 闸钉住的**：
  `tests/test_roster_departments.py` / `test_roster_memberships.py` / `test_roster_users.py`
  各有一份 `test_the_module_never_touches_the_job_layer`，
  按四个面扫（import 名 / 属性名 / 裸名 / `kb.workers.*` 模块前缀，只放行 `kb.workers.checks`），
  **且三枚的禁用集不一样**——departments 三枚符号、memberships 再加 `settle` 与 `ClaimedJob`、
  users 再加 `add_grant` 与 `revoke_grant`。users 多出来的那两枚，测试 docstring 给的在册理由是
  「本模块改的是 `user.role`，而 `add_grant` 的角色闸读的就是这一列，名册若反过来去写 `acl_grant`，
  两处判据会在同一发请求里互相踩」。**本条初稿把它写成「离职不级联撤授权的结构锁」——那是我给的理由，
  不是它写的理由**（`grep -n "级联" src/kb/services/roster/users.py` 零命中，那模块通篇不谈 `acl_grant`），
  按步 AD 那条「引用别处的句子要嘛逐字抄、要嘛写句面」改回句面。
  两件事**确实相关但不是同一件**，相关的那一件记在下面那条「级联撤授权在名册侧被结构封死」。
- **抄错方向的两种下场**：给名册补派发 ⇒ 每次组织变更排一批 job，而 handler 做的
  `materialize → sync` 算出的东西查询期已经算对了，**多烧一轮 worker 换来零语义变化**；
  反过来把 grants 那侧的派发摘掉 ⇒ 撤权只落 `acl_grant`，索引里的旧主体留到下次检索才发现不对，
  而 `acl_version` 不回退那一族守卫会当场红（定案 2 与规矩 16）。
- **两档停用与「同批撤票」是这一节唯一的 fail-closed 写侧动作**：`PUT /v1/users/{user_id}`
  写完落在 `left` / `disabled` 任一档 ⇒ 同事务把该人**全部现役会话**置 `revoked_at`，
  `revoke_reason` 按档位映射（`left → departed`、`disabled → disabled`；`logout` 只属登出端点）。
  **本条初稿写的是「三档」并把「软删」也算进去，2026-12-16 交付前复核否证**：判据
  `services/roster/users.py:_STOPPING_STATUSES` 只有 `LEFT` 与 `DISABLED` 两枚，而软删**今天根本没有写端**
  （`user.deleted_at` 零写者，射程见下面「未收口」第一条）——把一档不可达的状态写进 fail-closed 名单，
  下一位会去补一份没有对象的撤销通路。软删那半若日后落地，**必须同批回到这一句**：
  墓碑持有者留着现役票是这一族最后一个缺口。
  三条口径钉在这里：①**判据只看写完的状态，不看前态**，`unchanged` 也撤——库里可能留着
  步 B' 之前写下的「停权者的一张现役票」，重放 PUT 是无害的清理机会；②撤销**不信 rowcount**，
  写前点读 + 写后回读（规矩 12）；③**没有 HTTP 读端**能列出一个人的现役会话
  （`sessions_still_active` 是计数不是清单，`user_session.revoke_reason` 至今无读端），
  所以「撤没撤干净」今天只能靠用例与日志，不能靠界面。
  这与「名册不排 job」不矛盾：**票是认证层的、可撤的；主体集是查询期的、不需要刷的**。
- **`dept_admin` 那笔债不因名册落地而减少**：本节上面「未收口 / 仍未落的」那条换了前半
  （`department` 与 `user` 不再零写者），后半照旧——`guards.require_grant_admin` 的签名没有
  `document_id`，放行 `dept_admin` 仍等于当场把它升成全局管理员。名册给了部门行，
  没给「这篇文档归哪个部门」的可信判定，那是两件事。
