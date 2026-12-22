---
paths:
  - "tests/test_migrations.py"
  - "tests/test_migrations_mysql.py"
  - "tests/migrations_enum_support.py"
---
# migrations · 第 06 片（自动分片，内容逐字搬自 `migrations.md`）

> 母文件 `migrations.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- alembic 那一列叫 `version_num`：`select version from alembic_version` 得到的是 `ERROR 1054 Unknown column`，
  不是答案（`select * from` 反而直接回 `0007_auth_session`）。

**这批数仍不随提交重跑**，本轮累计**四次**破例（步 A'-2 的真库六发、步 A'-3a 的重算、
步 B' 的真库八发与本节这批对象数），且四次都不是把口径改了。失效条件与上一节同一句，
而 0008+ 会把它推得更远：步 C' 若动 `department*` / `user` 的键或列，distinct 与注释列那两格就要一起重算。

**那句条件句的判据已在 2026-12-16 步 C' 当场跑过，答案是「没触发」**：名册那一格是
**零迁移**（判据两条：`ls migrations/versions/*.py | tail -1` → `0007_auth_session.py`；
`git status --short migrations/` → **空**，即那一步连未跟踪文件都没留下）。
所以上面那批 0007 对象数**原样有效**，
而 `tests/test_migrations_mysql.py` 那六发同日在 `kb_p7r3` 上复跑仍是 **6 passed / 3.38s**
（秒数现量别引用）——这一句不是为了留数，是为了把「零迁移」
从「我记得没写迁移」换成有一次真库读数的东西。下一格（步 D' 的 CLI 冷启动）同样按此判：
它建的是**行**不是**形**，若哪天真加了列，本节就要整节重算而不是补一句。
### ENUM 的取值序不在等价比对的射程内（2026-12-15 步 A'-1b 立）

MySQL 的 ENUM 落库存的是**序号**，所以「既有取值的序号不许变」是物理契约，而双流等价比对**看不见**它：
被归一化掉的正是取值顺序。第一次量到这个盲区是 2026-12-15（P7 第一轮 读数 A-1，实数冻结在
`docs/archive/p7-round1.md.2026-12-15.md`），同日步 A'-1b 复验——两侧同改，`test_migration_ddl_is_equivalent_to_model_ddl`
仍是绿的。修法在比对本身，不给每一族各补一条守卫（一族一条会让「新加的那一列没人管」成为默认状态）：
- 解析件 `tests/migrations_enum_support.py`：读声明序（`enum_declarations`）、读改写史
  （`enum_histories`）、算第一个序号变动的下标（`ordinal_shift`）、冻结 0001 那 21 枚
  （`SCHEMA_0001_ENUMS`）。顺序即语义，所以它是**元组不是集合**。
- `tests/test_migrations.py` 三条：`test_the_0001_enum_declarations_are_the_frozen_baseline`
  （0001 单独离线渲染、双向对拍——锚不许多也不许少，改初始迁移因此有可核对的代价而不只是「不建议」）、
  `test_no_enum_column_moves_a_live_value`（从 0001 沿流内次序走完每列，且终态必须等于模型今天的声明）、
  `test_the_prefix_chain_reads_position_not_membership`（量具自测：认位置不认成员集合）。
- 判据是**互为前缀**，不是「只能变长」：末尾追加与末尾摘值都不动存活取值的序号，其余形状红。
  之所以不钉「只能追加」——P7 第二轮 步 A'-2 要做的正是合法的末尾摘值（`DocumentSource.ROBOT`），
  「只能变长」会在下一格把自己拦下来。**位置才是判据**：`SessionChannel = (web, robot, api)` 摘中间
  的 `robot` 把 `api` 从 2 挪成 1，而同族 `DocumentSource = (upload, manual, robot)` 摘末尾什么都不动。
- 同批摘掉 `ingest_job.status` 那条单族守卫（既被上面三条覆盖，又把合法摘值一起拦掉）。
  「只追加一枚 `rejected`」这件事现在由三处交集钉住：0005 里两组逐字冻结的字面量、双流等价比对、
  这条前缀链——不再有具名的单族闸，别去找它。
- 两处**刻意报错而不是跳过**，与折叠器同一 doctrine（归一化把真差异洗掉，比红得更早更糟）：
  `ALTER ... CHANGE`（同时改列名与取值序，这一份只判后者，接住它得先决定改名那一半归谁）、
  把 ENUM 列 `MODIFY` 成非 ENUM（取值序不再是契约）。

**它管不到的三件**（写下来，别读成「枚举史已全部钉住」）：

1. 库里已有被摘那一档的行 ⇒ 降级撞 1265，离线看不见。仍由
   `test_reverting_the_status_enum_lands_back_on_the_0001_definition` 的形状断言与真库复核管。
2. `server_default` 的**字面序**不判——两侧同改同样被洗掉，与 ENUM 同族但没进这一格射程。
   `SET` 类型列目前不存在（判据：`grep -rn "SET(" migrations/versions/` 零命中），所以那一族是空的。
3. 链上「无 0001 基线的列，第一步必须是声明」那一支**今天是死路径**：全部表都在 0001 建，
   后续 revision 只 ADD 非枚举列，所以那条断言一次都没被真走过，也就没有用例钉它。
- 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/migrations.md`「2026-12-15 枚举新闸的变异复验读数」一节（2026-12-20 外迁）。
