---
paths:
  - "tests/test_api_acl.py"
  - "src/kb/workers/dispatch.py"
  - "src/kb/db/models/common.py"
  - "tests/test_api_acl_server.py"
  - "src/kb/services/acl/grants.py"
  - "tests/test_api_acl_race_mysql.py"
---
# acl · 第 09 片（自动分片，内容逐字搬自 `acl.md`）

> 母文件 `acl.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **两张表存的是原始标识，不是索引侧那个复合串**（2026-12-14 步 S 真栈炸出来的；canonical 在
  `services/acl/grants.py` 的模块口径五）：`acl_grant.principal_ref` 与 `document_acl.principal_ref`
  都存 `9`，`user:9` 只活在 Milvus 的 principals 数组里。同一次真栈读数把两侧并排量出来了：
  用例直接读 `acl_grant` / `document_acl` 那两列拿到裸 id（`str(outsider_id)`），
  而同一条链在索引侧的 principals 是 `['department:15', 'user:15']`。写侧因此仍以 `principal_ref` 为**唯一**校验与
  归一地点（规矩 16 不动），入库取 `parse_principal_ref` 拆回来那一段；直接 `str(principal_id)`
  会给「`007` → `7`」的归一开出第二个产地。
  **坏法是静默的**：`user:9` 写得进去、GET 回得出来、端点回 200，而 `materialize._read_grants`
  拿裸 id 去校验撞脏值整列报 409 ⇒ **授权加了却永不上效**，`document_acl` 一字未改。
  钉它的是往返用例 `test_a_grant_written_through_the_endpoint_survives_the_materialize_round_trip`
  （`tests/test_api_acl.py`，本文件此前从不调 `materialize`，正是这条缺位让 bug 活到真栈才炸）。
  负对照不可省：把那一行涂回 `user:9` 后 materialize 必报 409，否则「materialize 压根没被跑到」也绿。
  同一条教训的一般形状——**断言不能与被测实现在同一份形状认知下诞生**：替身级那五处期望当时是照写侧
  输出抄的，于是两边一起错而全绿，真栈首跑才把写侧读出来。
- **`result` 说的是 grant 行的**前态**，不是作业的新旧**。`dispatch_acl_change` 对「新排」与
  「命中既有」不给区分（`workers/dispatch.py` 自陈），所以 `created` 配一个早就存在的 `job_id`
  是正常形状；反过来 `already` / `absent` **零写入零派发**且 `job_id=null`。拿 `job_id` 去推
  `result` 会把重放读成新建。
- **`batch` 用可复算串 `grant:{grant_id}`，不用 uuid4**。uuid 让「重放同一发 POST」多排一条作业，
  而可复算键配上 `already` 不派发才是真幂等，且与 intake 侧 `intake:{version_id}` 同形
  （规矩 14：键只由整数 id 拼）。`version_id` 恒 `None`——ACL 作用域是文档，带上版本就是
  「只刷这一版」那个滞留形状。
- **INSERT 包在 `begin_nested()` 里，是为了撞唯一约束之后还能在同一事务里回读再判 `already`**。
  代价是一条只在真库上成立的口径：**InnoDB 上 `RELEASE SAVEPOINT` 不提交外层事务**，所以
  「派发失败 → grant 行与 job 行一起回滚」这件事只有真栈用例能证（`tests/test_api_acl_server.py`
  第 3 条）。**替身级测了会测反**：2026-12-13 用裸 `sqlite3` 隔离量到 pysqlite 只为
  INSERT/UPDATE/DELETE 发隐式 `BEGIN`、**不给 `SAVEPOINT` 发**，于是 `SAVEPOINT` + `INSERT` +
  `RELEASE SAVEPOINT` 之后 `connection.in_transaction` 变 `False`，外层 `rollback()` 成 no-op，
  那一行留在库里。`tests/test_api_acl.py` 因此只断响应形状，原子性那条移交真栈文件——
  这不是降低覆盖，是**避免一条会教错人的断言**。
  - 这段沿革与逐格读数在 `docs/progress/rules-readings/acl.md`「2026-12-14 步 S 真栈：RELEASE SAVEPOINT 后外层事务仍在的读数」一节（2026-12-20 外迁）。
- **预检带 `with_for_update()`，而 SQLite 上它是 no-op**。「两个管理员同时加同一条 grant」那一支
  （撞 `uq_acl_grant_document_principal` → 回读再判）在替身级**不会自然走到**——真并发只有真库才有。
  但**别据此说那两条分支没测**：2026-12-13 用 monkeypatch 把它们强行到位，各一条用例
  （`test_a_race_on_the_unique_key_answers_already`：第一次 `_find_grant` 瞎、第二次走真函数 →
  `already`、零新行、作业数不变；`test_an_integrity_error_from_another_constraint_is_not_a_fake_already`：
  两次都瞎 → 原样 `raise` 换 500，**不把别的约束粉成幂等成功**）。**那是「代码分支对不对」的读数，
  不是「两个人同时点保存会怎样」的读数**——后者仍属下面整族排除的并发族。第二种写法挡的变异是
  「把 `raise` 改成 `return GrantChange(ALREADY, …)`」：那种实现回 200 而库里什么都没写。
- **那两层保护 2026-12-14 步 V 各有了一条真库读数，两层都成立**（`tests/test_api_acl_race_mysql.py`，
  4 passed）：
  - 这段沿革与逐格读数在 `docs/progress/rules-readings/acl.md`「2026-12-14 步 V 两层保护的逐格真库读数」一节（2026-12-20 外迁）。
- **`guards.positive_id` 自带 `> BIGINT_SIGNED_MAX`，不依赖 pydantic 那一层**（2026-12-13 补，
  端点侧那三处 `le=` 同步保留）。HTTP 那道只挡这次请求，不走 pydantic 的直调方（2026-12-15 之前
  这里点名「P7 回调」，现已换成步 C' 名册写端与运维脚本）直调 `add_grant` 时没有它，
  而越界整数的真实下场是驱动层裸 `OverflowError` → 我方 500（形状在 `rules/http-entry.md` 步 E
  一节量过，不是推断）。那个数仍以 `db/models/common.py` 为唯一真值，`guards.py` import 它而非重抄。
  - 这段沿革与逐格读数在 `docs/progress/rules-readings/acl.md`「步 C’/D’ 把「直调方」候选逐枚划掉的沿革」一节（2026-12-20 外迁）。
  钉它的是 `test_an_out_of_range_id_is_422_at_the_service_layer_too`（两档 `document_id` /
  `principal_id` 各一发，绕开端点直调，断 `ValidationError` 而不是 `OverflowError`，并断零写入
  零派发）。同一条上界在 pydantic 侧**保留**，两侧不互相顶替：一边证「HTTP 形状」，一边证「服务层自守」。
