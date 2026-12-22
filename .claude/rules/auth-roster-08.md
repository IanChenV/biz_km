---
paths:
  - "tests/test_app.py"
  - "src/kb/api/acl.py"
  - "src/kb/api/auth.py"
  - "src/kb/api/roster.py"
  - "tests/test_api_docs.py"
  - "tests/test_api_roster.py"
  - "src/kb/processes/bootstrap.py"
  - "src/kb/services/roster/users.py"
  - "src/kb/services/roster/memberships.py"
---
# auth-roster · 第 08 片（自动分片，内容逐字搬自 `auth-roster.md`）

> 母文件 `auth-roster.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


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
