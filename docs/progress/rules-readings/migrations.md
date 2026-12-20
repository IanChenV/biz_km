# rules/migrations.md 的带日期读数与沿革抄录（2026-12-20 外迁）

> 正文逐字来自 `.claude/rules/migrations.md`，不做改写；约束本体仍住在 rules 里，本文件只是证据本体。
> 配对的「不丢约束」机械判据：`python3 docs/progress/tools/rules-slim/noloss_check.py migrations.md` → **丢失 0 行**（它把本文件与 rules 现版的非空行取并集去对 HEAD 基线）。
> 外迁只动带日期的读数、对象数逐格算术与被现量否证的原话；判据命令、方言差异、量具假读数、命名与折叠口径一律留在 rules 里。

### 迁移与模型的一致性怎么证 · P3-2 第一轮与 2026-12-11 的真库对象数逐格读数

来源：`.claude/rules/migrations.md`「迁移与模型的一致性怎么证」一节，2026-12-20 逐字外迁。

真库复核（mirror 起 MySQL 8.4，实测 8.4.13）在 P3-2 第一轮又跑了一遍，对象数**分两栏写清口径**：
**仅模型表 21 张 / 260 列 / 32 外键 / 1 CHECK**，**含 `alembic_version` 则 22 张 / 261 列**——版本表只有
`version_num` 一列（`Impl.version_table_impl`，`.venv/.../alembic/ddl/impl.py:166-179` 只声明了它一个
`Column`，且不在 `Base.metadata` 里），离线侧 `Base.metadata` 累加出来的 260 与真库的「仅模型表」260
**逐字对上**，此前那个「259 vs 258」的差一列就是这两栏被混用造成的，不是模型与迁移漂移。索引那一栏
这次同时留了两个口径：`count(distinct table_name, index_name)` 是 **113**，`information_schema.statistics`
的出行数是 **148**（后者按索引的**列**出行，多列索引会重复计数）。P1 那轮留下的「91 索引」既不是这两个
数之一，也没有留档 SQL，只当历史文本看，不要拿来跟模型侧比对（模型侧是 60 个 `Index` 对象 +
20 个 `UniqueConstraint` + 21 个主键）。**146 → 148 的 +2 是 `0003` 那两条复合唯一索引各多出的一列行**
（`uq_ingest_job_tenant_dedupe_key` / `uq_outbox_event_tenant_dedupe_key` 都是 `(tenant_id, dedupe_key)`），
所以 146 是 `0003` 之前的读数，别拿它跟今天的模型侧比。2026-12-11 在空库真执行 0001→0002→0003 之后
复核，并顺手把这两个口径的差额**算平**：`148 - 113 = 35` 恰等于当时全库 30 个多列索引的
`sum(seq_in_index - 1)`（当时最宽的是 `external_identity.uq_external_identity_scope` 四列）。
**这组数与那句「最宽四列」到 `0006_im_layer_removed` 一起过期**——那张表是整张 DROP 的，
对象连同索引一起没了，不是数值漂移。0006 之后的现量、对账链与判据命令在
「0006 之后的库形状」那一节；这里留着 2026-12-11 的读数是为了让那一次的对拍仍可复查。

### 迁移与模型的一致性怎么证 · P3-2 那轮 SQLite 证不了的三条真库断言

来源：`.claude/rules/migrations.md`「迁移与模型的一致性怎么证」一节，2026-12-20 逐字外迁。

本轮新增的真库断言（SQLite 证不了的三条，全部通过）：

- `ALTER TABLE chunk ADD COLUMN node_indices JSON NULL` 在 8.4 上直接执行通过，写回 `[0]` 读回
  `json_type` 为 `ARRAY`——「可空 JSON 是唯一能在两套 DDL 流都成立的形状」这条由真库确认，不只是没炸。
- `write_chunks` 整条路径打到真 InnoDB：三块两遍写入的父链、`uq_chunk_version_ordinal` 下「先 flush
  删除再插入」的收缩（reused `(0,)` / inserted `(1,)` / deleted 2 / 保留行主键不变）、`chunk_count` 回填，
  以及第二遍把已失效的 `parent_id` 清成 NULL，与 SQLite 上的断言一致。
- `chunk` 表**有数据**（2 行）时 `downgrade base` 仍然通过且只剩 `alembic_version`，随后
  `upgrade head` → `alembic check` 报 `No new upgrade operations detected`。

### 0006 之后的库形状（2026-12-15 步 A'-2 落地、A'-3a 重算） · 0006 之后库形状的读数出处与对象数表

来源：`.claude/rules/migrations.md`「0006 之后的库形状（2026-12-15 步 A'-2 落地、A'-3a 重算）」一节，2026-12-20 逐字外迁。

读数来自 scratch 库 `kb_p7r2`（真 MySQL 8.4，head = `0006_im_layer_removed`；
二十张模型表 `count(*)` **逐张为 0**，全库只有 `alembic_version` 有 1 行——
所以这是**纯 DDL 形状**的读数，不含任何行）。两栏口径沿用前面那节的分法：

| 对象 | 仅模型表 | 含 `alembic_version` | 0006 之前（仅模型表） |
|---|---|---|---|
| 表 | 20 | 21 | 21 |
| 列 | 244 | 245 | 261 |
| distinct 索引 | 105 | 106 | 112 |
| `statistics` 出行 | 134 | 135 | 147 |
| 外键约束 | 31 | 31 | 32 |
| CHECK 约束 | 1 | 1 | 1 |

### 0006 之后的库形状（2026-12-15 步 A'-2 落地、A'-3a 重算） · 0006 之后现量侧每一项差额的点数归因

来源：`.claude/rules/migrations.md`「0006 之后的库形状（2026-12-15 步 A'-2 落地、A'-3a 重算）」一节，2026-12-20 逐字外迁。

- 列 −17 = 整表 9 列（声明序：`id / platform / corp_id / external_user_id / union_id / user_id`
  再加 mixin 的 `created_at / updated_at / tenant_id`）+ 0006 点名的 8 列。
- 声明键 −7 = 被 DROP 那张表的 4 枚（主键 + `ix_external_identity_tenant_id` +
  `ix_external_identity_user_id` + `uq_external_identity_scope`）+ 三条显式 `drop_constraint`
  的复合唯一（`uq_user_tenant_wecom_userid`、`uq_department_tenant_external`、
  `uq_qa_session_tenant_external_key`）。模型侧现量 **94 = 20 主键 + 58 `Index` + 16 `UniqueConstraint`**
  （0006 之前是 101 = 21 + 60 + 20，与步 L 那句逐字对上）。
- distinct −7 = 上面这 7 枚，一条不多一条不少：库里（不含版本表）**105 = 94 + 11**，
  那 11 还是 InnoDB 为外键列自动建的单列索引，**点名清单与步 L 那份逐字相同**
  （`external_identity` 的外键本来就有模型声明的索引兜着，从未进过那份名单，所以「删了一张表」
  没动到它）。外键 31 枚 = 11 条自动 + 20 条被现成索引兜住（0006 之前是 11 + 21）。
- 两口径差额从 35 降到 **29**：`135 - 106 = 29 = sum(seq_in_index - 1)`，
  多列索引 26 个。最大宽度那档因此变了——**「最宽的是 `external_identity.uq_external_identity_scope`
  四列」这句连对象一起没了**，0006 之后最宽是**三枚并列的三列索引**：
  `document_acl.uq_document_acl_document_principal`、`acl_grant.uq_acl_grant_document_principal`、
  `document_acl.ix_document_acl_tenant_principal`。
- 注释列 26 → **23**，两侧对上（模型声明 23 / 库里 `column_comment<>''` 23，且这 23 条
  **全部含非 ASCII**，两个口径同数）。走掉的那 3 条点名：`department.external_dept_id`、
  `department.is_partial`、`external_identity.tenant_id`（最后一条是 `TenantMixin` 带的，
  不是列自己声明的——数注释列时 mixin 会按表复制一遍，别只 grep 显式 `comment=`）。
  步 L 那句「样例 `department.external_dept_id` 回读原样」的样例列**已被 DROP**，那条判据今天不可用。

### 0006 之后的库形状（2026-12-15 步 A'-2 落地、A'-3a 重算） · 0006 那批对象数失效条件的兑现与日期锚点

来源：`.claude/rules/migrations.md`「0006 之后的库形状（2026-12-15 步 A'-2 落地、A'-3a 重算）」一节，2026-12-20 逐字外迁。

**那句失效条件已于 2026-12-16 兑现**：`0007_auth_session` 加了一张表一列两索引一枚唯一，
本节全部对象数因此过期，重算在下一节「0007 之后的库形状」。上面这张表与它的归因链**原样保留**——
那是 2026-12-15 那次对拍的证据本体，改它等于用今天的库形状重写昨天的读数（`CLAUDE.md` 规矩 25 的分界）。
同理，本节里「今天这 20 张表」「最宽是三枚并列的三列索引」两句**只在 0006 之后为真**，读的时候按日期锚点认。

### 0007 之后的库形状（2026-12-16 步 B' 落地并现量） · 0007 读数的出处、纯 DDL 条件与完整降级-升级复现

来源：`.claude/rules/migrations.md`「0007 之后的库形状（2026-12-16 步 B' 落地并现量）」一节，2026-12-20 逐字外迁。

读数出处：scratch 库 `kb_p7r3`（真 MySQL 8.4，**从零 `alembic upgrade head`**——本仓第一次由测试驱动
这件事，跑法与「指到主栈 `kb` 就 skip」那道护栏见 `tests/test_auth_mysql.py` 模块头），
head = `0007_auth_session`。**21 张模型表逐张 `count(*)` 全为 0**、全库只有 `alembic_version` 有 1 行，
所以这与上一节同一条件：纯 DDL 形状的读数，不含任何行。两栏口径沿用上一节的分法。

**这批数在一次完整的 `downgrade base` → `upgrade head` 之后逐字复现**（22 / 256 / 110 / 141 / 32 / 24 /
`0007_auth_session`，跑的是 `tests/test_migrations_mysql.py::test_downgrade_to_base_empties_the_database`
那一发，前后各量一次）。所以它们不是「增量升上来才长这样」的形状——链中间那步留下的差异在这一族上不存在，
这与步 L 那次「只有升、没有降」的读数是个区别。

### ENUM 的取值序不在等价比对的射程内（2026-12-15 步 A'-1b 立） · 2026-12-15 枚举新闸的变异复验读数

来源：`.claude/rules/migrations.md`「ENUM 的取值序不在等价比对的射程内（2026-12-15 步 A'-1b 立）」一节，2026-12-20 逐字外迁。

变异复验（2026-12-15 本机，临时 revision 两半同改后跑 `tests/test_migrations.py`）：
中间插值那一半**红在新闸**（红话逐字 `('qa_session', 'channel') 的第 1 号取值从 'robot' 变成 'bot'`），
等价比对与 0001 锚两条**仍绿**（盲区复现）；同批那发合法的末尾摘值**未被点名**（新闸不过紧）。
还原后该文件 27 passed。
