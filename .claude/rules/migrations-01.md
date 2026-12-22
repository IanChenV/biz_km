---
paths:
  - "tests/conftest.py"
  - "tests/test_migrations.py"
  - "src/kb/db/models/content.py"
  - "migrations/versions/0001_initial.py"
---
# migrations · 第 01 片（自动分片，内容逐字搬自 `migrations.md`）

> 母文件 `migrations.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


# 迁移与模型的一致性怎么证

> 跨模块硬规矩与「改什么先读哪份」的索引表在全局 `CLAUDE.md`，本文件只放该模块的口径与实测出处。原始全文快照：`docs/archive/CLAUDE.md.2026-12-12.md`。
### 迁移与模型的一致性怎么证

门禁不连库：`tests/test_migrations.py` 用**两条 DDL 流离线比对**——模型侧在
`create_mock_engine("mysql+mysqldb://", …)` 上 `create_all`，迁移侧跑
`alembic upgrade head --sql`，归一化后逐语句必须等价。六个坑：
- mock engine 的 executor 收到的是 **DDL 元素**，`str(element)` 会退回默认方言
  （ENUM 变 VARCHAR、丢 AUTO_INCREMENT），必须显式按 MySQL 方言 compile。
- `op.create_table` 里 `use_alter=True` 的外键被 SQLAlchemy 后置给 metadata 收尾，
  迁移没有 metadata 这一层，**约束会静默消失**。环形外键必须在 upgrade 末尾显式
  `create_foreign_key`，在 downgrade 里先 `drop_constraint`（否则 InnoDB 报 3730）。
- downgrade 里**不要为将被 DROP TABLE 的表单独 `op.drop_index`**：外键列若只有模型声明的
  那一个索引，MySQL 报 1553 拒绝删除。这条离线文本比对看不见（语句本身合法），只在真库
  执行时炸——2026-12-07 在 MySQL 8.4 上实测到，已补一条结构规则拦住同类写法。
- 别拿空 SQLite 的反射当日常 `alembic check` 的替身：CHECK 与 ENUM 在 SQLite 侧不可见。
- **模型侧那次 `create_all` 会就地污染进程内的 `Base.metadata`，且永不还原**（2026-12-15 步 A'-2 量到）。
  `use_alter=True` 的约束在 MySQL 方言下要「内联 CREATE 时跳过、随后 ALTER 补上」，SQLAlchemy 的实现是
  把那个**共享** `ForeignKeyConstraint` 对象的 `_create_rule` 就地设成
  `_CreateDropBase._create_rule_disable`；`Base.metadata` 是全局的，所以此后**任何**一次
  `create_all`（含 `tests/conftest.py` 那枚内存 SQLite 夹具）都不再渲染这条外键。
  症状不在迁移侧而在别的用例上：`test_db_content.py::test_current_version_pointer_is_nulled_when_version_deleted`
  与 `test_migrations.py` 配对跑就红，各自单跑全绿，`make test` 因**文件名字序**看不见它。
  判据不是「次序敏感」四个字，而是两次读 `sqlite_master.sql` 的逐字对照：干净进程里
  `fk_document_current_version` 内联在 CREATE TABLE 里，跑过 mock 之后它没了。
  全仓走 `use_alter` 的**只有这一枚外键**（`db/models/content.py` 声明、
  `migrations/versions/0001_initial.py` 同形重述；判据 `grep -rn "use_alter=True" src/ migrations/`
  两处即这一对），所以受害者只有这一发用例，
  但**同一夹具的其余用例从此失去这条外键的兜底**。**在册未修**，修法两种（还原 `_create_rule`，
  或把模型侧 DDL 生成搬进一份 `MetaData` 副本），无论哪种都要配一条「渲染过迁移侧之后再建一次
  SQLite」的用例，否则它是靠字序活着的。
