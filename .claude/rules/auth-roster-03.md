---
paths:
  - "tests/test_app.py"
  - "src/kb/api/deps.py"
  - "src/kb/core/errors.py"
  - "tests/test_api_docs.py"
  - "src/kb/workers/settle.py"
  - "tests/test_roster_mysql.py"
  - "tests/test_core_error_permanence.py"
---
# auth-roster · 第 03 片（自动分片，内容逐字搬自 `auth-roster.md`）

> 母文件 `auth-roster.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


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
