---
paths:
  - "tests/roster_support.py"
  - "tests/test_roster_flow.py"
  - "src/kb/db/models/common.py"
  - "tests/test_roster_support.py"
  - "tests/mainline_stack_support.py"
---
# evaluation · 第 04 片（自动分片，内容逐字搬自 `evaluation.md`）

> 母文件 `evaluation.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **夹具搬进共用件之后，测试文件必须 import 整条依赖链而不是只 import 自己用到的名字**
  （2026-12-17 步 E' 立；M9 / M10 两发变异各拿到一种坏法）：autouse 夹具与「夹具的夹具」
  （形参链）在 pytest 里按**模块命名空间**解析，跨文件搬走后漏 import 那一枚，症状分两支——
  漏 autouse 那枚是**静默污染**（不红，只是每个用例都跑在没有那层清理的状态下，
  红的话要在别的用例身上才找得到）；漏被当形参依赖的那枚是 **`fixture 'settings' not found`
  的 error 而不是 failure**，且错误行指向**共用件**而不是漏 import 的那份文件。
  所以这一族的锚不能建在「跑起来不报错」上：`tests/test_roster_flow.py` 里那发
  `test_the_imported_fixtures_are_live_in_this_module` 按 AST 钉「文件里出现的夹具名
  全部在本文件的 import 表里」，判据 `grep -c 'from roster_flow_world import' tests/test_roster_flow.py`
  现量 **1**（一处聚合 import，不是逐枚散写）。**别把这一发读成「多余的自我检查」**——
  它是本仓唯一一条挡「夹具链悄悄断」的用例，删它等于把 M9 那一支退回成静默。
- **共用件只清库不清桶，而「删了」在这一族里能假成功**（2026-12-22 现量，`docs/progress/p8-round3.md`
  格 16 §5）：`tests/mainline_stack_support.py:wipe` 清的是 **MySQL**（按带 `tenant_id` 的表逐租户删，
  最后单删 `tenant`），它**既不 drop 集合也不碰对象存储**——集合由各文件夹具的 `finally` 负责，
  桶则**谁都不负责**，所以任何真栈通（成功或半途失败）都会留孤儿 IR 对象（现量一枚
  `ir/26/45/45/ir.json`，MySQL 侧的行已随租户删掉）。补它要把 `ObjectStoreConfig` 那一对客户端
  进 `wipe`，属独立一格，本格只登记。
  **同一次清理里量到的更要紧**：第一次「删除」报成功而前缀仍在——非递归
  `list_objects(prefix=…)` 交回的是**前缀条目**而不是对象，对那串前缀调 `remove_object` 静默通过
  （`rules/vectorstore.md` 那句「remove 不存在的 key 不报错，因此删除成功证明不了对象曾经存在」
  第一次以「我以为删掉了」的形态出现）。改成 `recursive=True` 取真键、删、**再回读为空**才算清完。
  这是规矩 12「批量写与结算不信 rowcount，回读再判定」在同族的**第三种载体**
  （前两种是 rowcount 与跨管子的串比较；这一种是「无异常」本身被当成了成功）。
- **级联掩盖：清理件漏一张表，在真库上只有一半会红；两档不能互为见证**
  - 这组的逐格读数在 `docs/progress/rules-readings/evaluation.md`「S4 / S5 两发变异的相反读数」一节（2026-12-20 外迁）。
  于是那条断言在真库档的射程是「漏加 `tenant_id` 谓词**且那张表没有被级联父行**」，
  **不是**「凡漏表皆红」；写「清理件覆盖八张」之前要先问的是这张表挂在谁的级联边下面。
- **级联图本身必须现量，不能按表名猜**（2026-12-17 步 F' 收尾复核，把上面那条从「有一枚兜底」改成
  「有枚名单」）：`src/kb/db/models/` 现量 `ondelete=` **29 处**，分解 CASCADE **16** / SET NULL **12** /
  RESTRICT **1**（判据四条，总数那条独立给、别只靠三枚分解相加——相加是推理，现量是读数：
  `grep -rn 'ondelete=' src/kb/db/models/ | wc -l` 与同形分别换
  `"CASCADE"` / `"SET NULL"` / `"RESTRICT"`）。
  **`tenant` 那条隔离键根本不建外键**（`src/kb/db/models/common.py` 模块头第 3 条明写），
  判据 `grep -rn 'ForeignKey("tenant.id"' src/kb/db/models/` 现量 **0** ⇒ 删租户行既不级联任何表、
  也不会被任何子表挡；`sp.wipe` 里那句「`tenant` 必须最后单独删」守的是 **`uq_tenant_slug` 重跑撞号**
  （读数在 `tests/mainline_stack_support.py` 的 `wipe` docstring），**不是外键**。
  方向要说清：级联边住在**子表那一侧的列**上，所以「父行被删 ⇒ 本行被带走」。
  - 这组的逐格读数在 `docs/progress/rules-readings/evaluation.md`「串链那八张的级联归属」一节（2026-12-20 外迁）。
  **只有 `user_session` 绿与 `knowledge_base` 红是量过的**，其余三张是读 CASCADE 声明推的——
  缺证据就写成未验项（规矩 10），别拿它们当「已经证明漏了也不红」。
  （八张的逐张归属在 `docs/progress/rules-readings/evaluation.md`「串链那八张的级联归属」一节）
- **两档的 FK 语义不是同一套，别把「替身级也拦住了」写进结论**（同上一条同批量到）：
  `tests/roster_support.py` 那族替身级引擎**没开** `foreign_keys` pragma，钉住这件事的用例是
  `tests/test_roster_support.py::test_roster_support_engines_do_not_enforce_sqlite_foreign_keys`
  （现量 `PRAGMA foreign_keys` 回 **0**），而对照格
  `test_the_conftest_db_session_engine_does_enforce_sqlite_foreign_keys` 证明那是**夹具的选择**
  而不是 SQLite 的默认。**后果分两侧**：替身级造不出「非唯一键违例」的现场（C' 复核甲-1 的成立前提就是它），
  真库造得出也不靠应用层判据——同一句「漏删一行」在两档是两个命题。
  任何「外键语义正确」的结论**必须点名档位**，`make test` 全绿对这一族一个字都不证。
- **反证必须停容器，不能置空变量**（2026-12-15 步 AD 第二次成立，同 2026-12-14 步 S）：
  `module_gate` 判的是**配了没有**，置空 `MILVUS_URI` 只会安静 skip，那不是一个反证。
  - 这组的逐格读数在 `docs/progress/rules-readings/evaluation.md`「停容器与起回容器的复跑」一节（2026-12-20 外迁）。
