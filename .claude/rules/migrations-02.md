---
paths:
  - "tests/test_migrations.py"
  - "migrations/versions/*.py"
---
# migrations · 第 02 片（自动分片，内容逐字搬自 `migrations.md`）

> 母文件 `migrations.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **折叠器的裁剪口径两侧不对称，只准作用在迁移侧**（同上那一步修掉的第二处盲区）。
  「模型把新列渲染进 CREATE TABLE、迁移侧是独立 ALTER」要折，而旧实现让两侧共用一个裁剪集，
  于是被 `DROP COLUMN` 摘掉的列**在模型侧也一起被裁掉**——「迁移 DROP 了某列而模型仍声明那一列」
  因此是绿的，正是「删 schema 不删代码」那一侧的假绿。0001→0005 从不 DROP 列，
  所以它空转到 `0006` 才现形。钉它的是
  `tests/test_migrations.py::test_folding_does_not_hide_a_dropped_column_the_model_still_declares`
  与 `test_a_dropped_table_the_model_still_declares_is_not_hidden`（后者是 `DROP TABLE` 那一形，
  `hides()` 只挂在迁移侧的语句流上）。同族守卫两条 `AssertionError`：撤掉的表必须**先在本流里建出来**、
  且不能紧接着又建回来（那是重建，走 `create_table` 那一族）。

这套比对**只问「两侧是否等价」，从不问「两侧是否一起动了历史」**——把同一枚枚举值同时挪进模型与迁移，
两侧仍逐字符相等而库里既有行被静默重解释。那一族由另一类闸管，见下面
「ENUM 的取值序不在等价比对的射程内」那一节，别把「双流绿」读成「枚举史没被改写」。

第二个 revision（`0002_chunk_plan_columns`）落地时把门禁从「假设全仓只有一个 revision」升级成
**遍历 `migrations/versions/*.py`**，并新增**列级 ALTER 折叠**：模型侧把新列渲染进
`CREATE TABLE chunk`，迁移侧是独立的 `ALTER TABLE chunk ADD COLUMN`，不折就必然红。折叠的口径是
**只放宽列位置，不放宽列定义**——MySQL 的 `ADD COLUMN` 不带 `AFTER` 只能追加到列表末尾，位置差异是
物理事实不是漂移；但被挪动那条的**定义文本必须两边逐字符相等**，否则「列宽/可空性/默认值/注释漂移」
会被归一化洗掉。因此配套三条：`test_folding_does_not_hide_a_column_spec_drift`（改定义必红）、
`test_chunk_column_order_is_pinned`（模型侧声明序写成 21 个列名字面量钉住，只有被 ALTER 动过的表
需要，其余表的列序仍由逐字符相等约束）、认不出的 ALTER 形状一律 `AssertionError`（与
`_normalize_options` 同一 doctrine：归一化把真差异洗掉，比红得更早更糟）。外键那类
`ALTER TABLE ... ADD CONSTRAINT ... FOREIGN KEY` **不折**——两侧各有一条独立语句
（模型侧靠 `use_alter=True`，迁移侧靠显式 `op.create_foreign_key`），折了会让两侧同时缺失，变成假绿。
另有一条反假绿守卫：
`_ops()` 核对「`op.<verb>(` 出现次数 == 正则命中组数」，因为失配返回空集会让「空集 == 空集」恒真
（实测把引号判定写成只认单引号 + 去掉次数核对，门禁就变成 2 passed 的静默假绿）。迁移文件本身
引号风格不一致（0001 是 alembic 模板的单引号，0002 经 ruff format 是双引号），判定式两者都要认。

第三个 revision（`0003_tenant_scoped_dedupe_key`）让折叠器多认两种形状，**折法与列刻意不对称**：
模型把复合唯一渲染成 `CREATE TABLE` 的内联列表项，迁移侧是 `DROP INDEX` + `ADD CONSTRAINT ...
UNIQUE (...)` 两条独立 ALTER，不折必然红。`ADD CONSTRAINT ... UNIQUE` 的折叠是**剥掉
`ALTER TABLE t ADD ` 前缀后逐字符搬进列表**，且**只作用在迁移侧**——定义文本没被改写，所以
「模型说 (tenant_id, dedupe_key) 而迁移加的是 (dedupe_key)」仍然红；模型侧不折，否则「模型漏了
某条约束」会让两侧同时消失而假绿。`DROP INDEX` 摘掉那条内联项（MySQL 上 UNIQUE 约束就是
UNIQUE 索引，`sqlalchemy/dialects/mysql/base.py:2318`，不存在「约束没了索引还留着」），
并带一条**这条折叠独有的守卫**：撤的名字必须是该表 CREATE TABLE 里真内联过的、或本流先前
加过的，否则 `AssertionError`——列的 DROP 有「模型侧也不该再有那一列」兜着，约束的 DROP 没有，
静默吃掉一条不认识的 `DROP INDEX ix_note` 正是假绿的入口。三种变异在真实两侧验过会红
（2026-12-08，82 条语句基线）：迁移里把列清单写窄 → 2 条不等；漏 ADD → 1 条；漏 DROP → 1 条
（最后一种**数量不变**，只看「语句条数对不上」查不出来）。同一轮把对称性检查从表级/列级扩到
**约束级**（`create_unique_constraint` ↔ `downgrade` 的 `drop_constraint`，两个方向都查，按
`type_='unique'` 过滤以免把 0001 的环形外键算进来）。
- 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/migrations.md`「P3-2 第一轮与 2026-12-11 的真库对象数逐格读数」一节（2026-12-20 外迁）。

其余仍是 P1 已验的事实：全库 collation `utf8mb4_0900_ai_ci`、
中文列注释往返正常（本轮重确认 `chunk.chunking_config_sha256` 的注释从 `information_schema` 逐字回来）、
ENUM 拒非法值（strict）、环形外键 `ON DELETE SET NULL` 与 `label_assignment` 的 CHECK 在真实 INSERT 上验证过。
