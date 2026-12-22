---
paths:
  - "tests/test_auth_mysql.py"
  - "tests/test_mainline_stack_server.py"
---
# migrations · 第 05 片（自动分片，内容逐字搬自 `migrations.md`）

> 母文件 `migrations.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- 本册带日期的对象数一律按日期锚点认，不当今天的数读；逐格表在 `docs/progress/rules-readings/migrations.md`「0006 之后库形状的读数出处与对象数表」一节。
### 0007 之后的库形状（2026-12-16 步 B' 落地并现量）

`0007_auth_session` 是本轮第一枚**加**对象的迁移（`0006` 是减），所以上一节那张表不是「少了一列」而是
**整张口径过期**，且和上次一样**没有一条门禁为它变红**：0007 落地那一秒起 `make test` 就是绿的，
`rules/*.md` 里没有任何闸读这批数。全仓唯一读它的是
`tests/test_mainline_stack_server.py::test_the_database_under_test_is_the_migrated_one` 那四枚冻结字面量，
而那个文件**默认 skip**（受四样真依赖门控）——于是「字面量已改口」不等于「真库复核过」，本次两样都做了。
- 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/migrations.md`「0007 读数的出处、纯 DDL 条件与完整降级-升级复现」一节（2026-12-20 外迁）。

| 对象 | 仅模型表 | 含 `alembic_version` | 0006 之后（仅模型表） |
|---|---|---|---|
| 表 | 21 | 22 | 20 |
| 列 | 255 | 256 | 244 |
| distinct 索引 | 109 | 110 | 105 |
| `statistics` 出行 | 140 | 141 | 134 |
| 外键约束 | 32 | 32 | 31 |
| CHECK 约束 | 1 | 1 | 1 |

**每项差额都可点数**：
- 表 +1 = `user_session`；列 +11 = 该表十列（库里回读的声明序与类型逐枚是
  `id bigint` / `user_id bigint` / `token_digest varchar(64)` / `csrf_token varchar(64)` /
  `expires_at datetime(6)` / `revoked_at datetime(6)` / `revoke_reason varchar(32)` /
  `created_at datetime(6)` / `updated_at datetime(6)` / `tenant_id bigint`）+ `user.password_hash`
  （`varchar(255)`、可空、零注释、零索引）。
- 声明键 94 → **98 = 21 主键 + 60 `Index` + 17 `UniqueConstraint`**（0006 之后是 94 = 20 + 58 + 16），
  增量是那四枚：主键、`ix_user_session_tenant_id`、`ix_user_session_user_id_tenant_id`、
  `uq_user_session_token_digest`。**第一枚 `Index` 不是显式声明的**——它来自 `TenantMixin` 的
  `index=True`（且那一列按 mixin 口径不建外键），把它读成「InnoDB 自动建的」会把 mixin 的声明算到 InnoDB 头上。
- distinct 105 → **109 = 98 + 11**，那 11 枚自动索引的**点名清单与步 L / 0006 逐字相同**
  （`select … where index_name like 'fk_%'` 仍返回 11 行）。库里**没有** `fk_user_session_user_id_user`
  这枚索引：新外键被以 `user_id` 打头的那枚复合索引兜住了，这正是
  `tests/test_auth_mysql.py::test_the_session_table_lands_with_the_documented_keys` 那条读数。
  **反过来也成立**：复合索引写成 `tenant_id` 打头功能一样，代价是库里多出一枚自动索引、
  distinct 的增量从 +4 变 +5，而「外键 = 自动 + 被兜住」这条归因链会多一枚没人说得清来源的东西。
- 外键 31 → 32 = **11 条自动 + 21 条被现成索引兜住**（0006 之后是 11 + 20）。
- 两口径差额 29 → **31**：`140 - 109 = 31 = sum(seq_in_index - 1)`，多列索引 26 → 27。
- **最宽档改口**：上一节那句「最宽是三枚并列的三列索引」连对象一起过期，0007 之后是**四枚并列**：
  `user_session.ix_user_session_user_id_tenant_id`、`document_acl.uq_document_acl_document_principal`、
  `acl_grant.uq_acl_grant_document_principal`、`document_acl.ix_document_acl_tenant_principal`。
  三列仍是最大值——四列那档自 `external_identity.uq_external_identity_scope` 随 0006 走掉后再无成员。
- 注释列 23 → **24**，两侧同数（模型声明 24 / 库里 `column_comment<>''` 24），而这 **+1 不来自任何显式
  `comment=`**：`user_session` 十列里只有 `tenant_id` 带注释，来源是 `TenantMixin` 按表复制。
  上一节那条「数注释列时 mixin 会按表复制一遍」在这一步成了**唯一的**增量来源。

判据命令（沿用上一节的口径，把库名换成 `kb_p7r3`；root 口令只从容器环境取，命令里只出现变量名）：

命令本体逐字在 `.claude/skills/kb-migration-change`「对象数判据命令（0007 之后的口径）」一节
（2026-12-20 格 9 外迁）。模型侧那一发与上一节是同一个探针脚本，两节共用。

本轮新增三条**量具自身的假读数**（与上一节那三条同族，写下来免得下一位重踩）：
- `count(distinct index_name)` 在本库量到 **89**，而 `count(distinct table_name, index_name)` 是 **110**：
  按名去重把 21 枚同名 `PRIMARY` 压成 1 枚（InnoDB 的索引名按表唯一，不按库唯一）。上一节那批算术的口径
  是**按 (表, 索引名) 去重**，拿 89 去对 105 会读成「索引少了 16 枚」。
- 生成「逐表 `count(*)`」那串 SQL 时 `group_concat` 的默认上限 1024 会**静默截断**（语句返回码 0、
  结果串看着像完整 SQL），要先 `set session group_concat_max_len`；本次截断点正落在半截表名上，
  拿去跑才会变成语法错或 1146，而**不跑就看不出来**。
