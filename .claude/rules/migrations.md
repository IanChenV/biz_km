---
paths:
  - "migrations/**"
  - "src/kb/db/models/**"
  - "src/kb/db/base.py"
  - "tests/test_migrations.py"
  - "tests/test_db_common.py"
  - "tests/test_migrations_*.py"
  - "tests/migrations_enum_support.py"
  - "tests/test_db_*.py"
---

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
其余仍是 P1 已验的事实：全库 collation `utf8mb4_0900_ai_ci`、
中文列注释往返正常（本轮重确认 `chunk.chunking_config_sha256` 的注释从 `information_schema` 逐字回来）、
ENUM 拒非法值（strict）、环形外键 `ON DELETE SET NULL` 与 `label_assignment` 的 CHECK 在真实 INSERT 上验证过。

本轮新增的真库断言（SQLite 证不了的三条，全部通过）：

- `ALTER TABLE chunk ADD COLUMN node_indices JSON NULL` 在 8.4 上直接执行通过，写回 `[0]` 读回
  `json_type` 为 `ARRAY`——「可空 JSON 是唯一能在两套 DDL 流都成立的形状」这条由真库确认，不只是没炸。
- `write_chunks` 整条路径打到真 InnoDB：三块两遍写入的父链、`uq_chunk_version_ordinal` 下「先 flush
  删除再插入」的收缩（reused `(0,)` / inserted `(1,)` / deleted 2 / 保留行主键不变）、`chunk_count` 回填，
  以及第二遍把已失效的 `parent_id` 清成 NULL，与 SQLite 上的断言一致。
- `chunk` 表**有数据**（2 行）时 `downgrade base` 仍然通过且只剩 `alembic_version`，随后
  `upgrade head` → `alembic check` 报 `No new upgrade operations detected`。

这批**不随提交重跑**（CI 无 MySQL），改模型后需手工再跑一次。
P7 第二轮**破了两次例**，且两次都不是把口径改了：步 A'-2 把「升到 head → `downgrade base` →
升回 head → `alembic check`」搬进 `tests/test_migrations_mysql.py`（真 MySQL 8.4、scratch 库、
受 `RUN_INTEGRATION` 门控、默认 skip），步 A'-3a 再对**同一个库**重算对象数（见「0006 之后的库形状」）。
`make test` 全绿**不包含**这两次——它默认 skip，判它跑没跑要看 passed 数与 `-rs` 的 skip 原因，
不看退出码（`CLAUDE.md` 规矩 24）。

2026-12-13 步 L 的 L3 又跑了一遍（`make up-local-stack` 的一次性隔离库 `kb_mig_probe`，8.4.13，
一次性 pymysql 脚本 + `uv run alembic`，脚本不入库）。这一轮的对象数与两个 revision 的自陈未跑项：

- `alembic upgrade head` 真跑完 0001→0005，`alembic check` 报 no new operations，`alembic current`
  是 `0005_job_rejected_status (head)`。**列数两栏都对上**：`Base.metadata` 累加 261，真库「仅模型表」
  261，含 `alembic_version` 则 262——比 P3-2 那轮的 260/261 各多一列，就是 `0004` 的 `degraded_codes`。
- 索引这一栏这轮**算平到逐条可归因**，也顺手补上一条以前没写下来的东西：库里（不含版本表）是
  `112 distinct / 147 statistics`，而 `Base.metadata` 只声明 101 个键（21 主键 + 60 `Index` +
  20 `UniqueConstraint`）。**缺的 11 条是 InnoDB 为外键列自动建的单列索引**（本轮点名：
  `fk_acl_grant_created_by_user`、`fk_chunk_parent_id_chunk`、`fk_department_parent_id_department`、
  `fk_document_created_by_user`、`fk_document_current_version`、`fk_document_version_created_by_user`、
  `fk_feedback_triaged_by_user`、`fk_knowledge_base_created_by_user`、`fk_knowledge_base_profile_id_model_profile`、
  `fk_label_assignment_user_id_user`、`fk_user_primary_dept_id_department`——32 个外键里没有现成索引兜着的那 11 个；
  那 32 枚当时是「11 条自动 + 21 条被现成索引兜住」）。**`0006` 之后外键降到 31 枚，这 11 条逐字不变**——
  `external_identity` 的外键本来就有模型声明的索引兜着，从未进过这份名单，所以「删了一张表」没有动到这条清单）。
  所以「库比模型多索引」**不是漂移**，对账时必须先把这 11 条加回去；两个口径的差额仍是
  `147 - 112 = 35`（= `sum(seq_in_index - 1)`，与 2026-12-11 那个 `148 - 113` 同一批，差的 1 是版本表主键）。
- 列注释这轮是**全量逐字对拍**而不是抽样：模型声明过注释 26 列，库里带非 ASCII 注释 26 列，
  逐字不等 **0**（样例 `department.external_dept_id` 回读原样）。
  **那 26 与那个样例都随 `0006` 失效**——`department.external_dept_id` 已被 DROP，
  2026-12-15 重算是 **23 / 23**（三条注释随列或表一起走了，见「0006 之后的库形状」）。
- `sql_mode` 第一次留了值：`ONLY_FULL_GROUP_BY,STRICT_TRANS_TABLES,NO_ZERO_IN_DATE,NO_ZERO_DATE,`
  `ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION`——下面那几个「会炸而不是会截断」的结论全依赖
  `STRICT_TRANS_TABLES`，换部署侧口径时它们一起失效。`NOW(6)=UTC_TIMESTAMP(6)` 为 1。
- **0004 两侧都量**：省略 `degraded_codes` 的裸 INSERT 退 `1364 Field 'degraded_codes' doesn't have a
  default value`，补上 `["probe"]` 就写入并原样读回；`information_schema` 里它是 `json` / NOT NULL /
  `column_default` 为 NULL。附带一条判据：1364 按**表内列序**报第一个缺默认值的 NOT NULL 列（同时省掉
  `content` 与 `degraded_codes` 时报的是 `content`），所以别拿错误里的列名反推「只缺了这一列」。
- **0005 的便宜程度比首稿写的大**：末尾追加在 8.4.13 上连 `ALGORITHM=INSTANT` 都接受，
  `ALGORITHM=INPLACE, LOCK=NONE` 也通过，两者 `innodb_tables.table_id` 都不变；插到中间则 `INPLACE`
  被拒（1846 `Cannot change column type INPLACE`），只有 `COPY` 能过而 table_id 换了（1140 → 1141）。
  规矩不变（仍只许末尾追加、书写序仍是物理契约），改的是「首稿说 INSTANT 不行」——那句是 8.0 的印象，
  本轮推翻并已回填进 revision。另外 `insert … values ('parse','not_a_status',…)` 与降级撞的那条
  **是同一个 1265、同一句文案**，错误码分不开这两件事。
- **降级形状**：库里有 `rejected` 行时 `downgrade 0004` 退 `1265 Data truncated for column 'status'`，
  失败后 `alembic current` 仍停在 0005、那行原样还在（DDL 非事务但版本戳是 DML，随事务回滚——
  「半途降级」在这条上不成立）；把行改回 `failed` 后 `downgrade base` 在**有数据**的库上通过
  （`qa_message` 1 行 + `ingest_job` 1 行，只剩 `alembic_version`，0004 担心的 1553 没触发），
  再 `upgrade head` → `check` 复绿。
- 一条**量具自身的坑**（本轮踩过）：判「ALTER 有没有重建表」不能用
  `information_schema.tables.CREATE_TIME`——它是**秒粒度**，几条探针跑在同一秒里时恒得「未变」，
  会把对照组一起洗掉。要判就用 `innodb_tables.table_id`（换表必换 id），且 `kb` 账号读它被拒 1142，
  得走 root。`make -n` 那次教训的同族：量具不对，结论就只是看起来对。

`utf8mb4_0900_ai_ci` 的代价要记着：实测 `'Ä'='A'` 与 `'a'='A'` 都为真，所以 slug 的唯一索引
区分不了大小写与重音（`kb-40` 与 `KB-40` 撞 `uq_knowledge_base_tenant_slug`）。需要大小写
敏感的那一列必须显式声明 `_bin` / `_as_cs` 排序规则，不能指望全局口径。

探针表（`tests/test_db_common.py` 的 `_probe_widget`）注册在 `Base.metadata` 上，用完要
`metadata.remove`，否则 `create_all` 造幽灵表、autogenerate 把它写进迁移。

时间戳精度是另一个「建出来看着对、其实不对」的点：MySQL 接受 `DATETIME(6) DEFAULT (now())`，
但 `now()` 无 fsp 参数，**默认值只有秒精度**（实测 `MICROSECOND(created_at)=0`），同一秒批量
写入的分块会失去排序依据。所以 `TimestampMixin` 同时挂 ORM 侧 `default=utc_now` /
`onupdate=utc_now`，`server_default` 只是绕过 ORM 写入时的兜底。另外 `now()` 取的是**会话
时区**：实测把会话设成 `+08:00` 后 `now()` 立刻偏移 8 小时，而 `UTC_TIMESTAMP(6)` 仍是 UTC
且带微秒。容器默认 `time_zone=SYSTEM` **不等于 UTC**：本机 compose 此前靠「Docker Desktop 的
容器默认是 UTC」兜着，2026-12-08 实测把 `TZ=Asia/Shanghai` 传进去后
`@@system_time_zone=CST`、`NOW(6)` 与 `UTC_TIMESTAMP(6)` 差 8 小时，也就是这个兜底会写错时间。
所以 `docker-compose.yml` 的 mysql `command` 现在显式带 `--default-time-zone=+00:00`：
同一台非 UTC 时区的容器里实测 `@@global.time_zone='+00:00'` 且 `NOW(6)=UTC_TIMESTAMP(6)` 成立。
部署侧照抄这条，别指望宿主时区。

### 0006 之后的库形状（2026-12-15 步 A'-2 落地、A'-3a 重算）

`0006_im_layer_removed` 是**模型与迁移同批**的撤销（整表 `external_identity` + 八列 +
三枚 `(tenant_id, X)` 复合唯一 + 两枚枚举类 + 六项 `Settings`），于是上面那两段被钉死的算术
**当场全部过期，且没有一条门禁为它们变红**——「这批量自己不红任何东西」在这一步兑现了字面意思：
`make test` 从 0006 落地那一秒起就是绿的，而 `rules` 里的数已经错了。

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

**「0006 之前」那一列只有模型侧是本次复测的**：声明键 101（21 主键 + 60 个 Index 对象 +
20 个 UniqueConstraint）、261 列、32 外键——是把 `fb56248^` 的 `src/` 解出来跑**同一个探针脚本**量到的；
而 `112 distinct / 147 statistics` 是**步 L 那次库侧读数**（那座 `kb_mig_probe` 已不在容器里，
`kb` 停在 `0001`、`kb_p6r4` / `kb_p6r5` 已删），本步**没有**也**无法**复测——引用它时按继承读数对待。

**现量侧的每一项差额都可归因**（继承来的那两数以继承对待，见上）：

- 唯一那枚 CHECK 是 `ck_label_assignment_exactly_one_target`（`(user_id is null) <> (department_id is null)`），
  0006 没动它。归因只能靠约束名：`information_schema.check_constraints` 在 8.4 上**没有 `table_name` 列**
  （`desc` 出来的四列是 `CONSTRAINT_CATALOG / CONSTRAINT_SCHEMA / CONSTRAINT_NAME / CHECK_CLAUSE`），
  写 `select table_name …` 会得到 `ERROR 1054`。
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

判据命令（这一批数**必须**带着命令读，`CLAUDE.md` 规矩 25 那条）：

```bash
# 模型侧（表 / 列 / Index / UniqueConstraint / 主键 / 外键 / 注释列）
uv run python -c '
import sqlalchemy as sa, kb.db.models as m
from kb.db.base import Base
t=list(Base.metadata.tables.values()); u=lambda x,c: len([k for k in x.constraints if isinstance(k,c)])
print(len(t), sum(len(x.columns) for x in t), sum(len(x.indexes) for x in t),
      sum(u(x,sa.UniqueConstraint) for x in t), sum(1 for x in t if x.primary_key is not None),
      sum(u(x,sa.ForeignKeyConstraint) for x in t),
      sum(1 for x in t for c in x.columns if c.comment))'

# 库侧（把 kb_p7r2 换成目标库）
docker exec kb-mysql sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -N -e "
select (select count(*) from information_schema.tables where table_schema=\"<DB>\"),
       (select count(*) from information_schema.columns where table_schema=\"<DB>\"),
       (select count(distinct table_name,index_name) from information_schema.statistics where table_schema=\"<DB>\"),
       (select count(*) from information_schema.statistics where table_schema=\"<DB>\"),
       (select count(*) from information_schema.referential_constraints where constraint_schema=\"<DB>\"),
       (select count(*) from information_schema.check_constraints where constraint_schema=\"<DB>\"),
       (select count(*) from information_schema.columns where table_schema=\"<DB>\" and column_comment<>\"\");"'
```

同一轮踩到三条**量具自身的假读数**，写下来免得下一位重踩（与上面 `CREATE_TIME` 那条同族）：

- 算 `sum(seq_in_index - 1)` 不能写成 `count(*) - count(distinct table_name, index_name, column_name)`——
  那条恒为 0（statistics 本来就按 `(table, index, column)` 唯一）。正确形状是**两个口径相减**
  （`135 - 106`）或对分组结果求 `sum(c - 1)`。
- MySQL 的正则里 `[[:print:][:space:]]` 这种 POSIX 字符类**配中文注释恒不匹配**，于是
  「非 ASCII 注释列」量出 0。可用的是 `column_comment regexp '[^ -~]'`（23）与
  `column_comment<>''`（23）互为对照。
- 另一条与库无关但同族：`information_schema.tables.table_rows` 对 InnoDB 是**估算值**，
  判「库里有没有行」要逐表 `count(*)`——今天这 20 张表的零行结论是逐张数出来的，不是看 `table_rows`。

**这批数仍不随提交重跑**（破例两次不等于口径改了）。它的失效条件是明确的：任何一枚 `0007+`
动到表/列/索引，或 `TenantMixin` / `OwnedMixin` 这类 mixin 改注释，上面那张表连同注释列那组数就要重算。

**那句失效条件已于 2026-12-16 兑现**：`0007_auth_session` 加了一张表一列两索引一枚唯一，
本节全部对象数因此过期，重算在下一节「0007 之后的库形状」。上面这张表与它的归因链**原样保留**——
那是 2026-12-15 那次对拍的证据本体，改它等于用今天的库形状重写昨天的读数（`CLAUDE.md` 规矩 25 的分界）。
同理，本节里「今天这 20 张表」「最宽是三枚并列的三列索引」两句**只在 0006 之后为真**，读的时候按日期锚点认。

### 0007 之后的库形状（2026-12-16 步 B' 落地并现量）

`0007_auth_session` 是本轮第一枚**加**对象的迁移（`0006` 是减），所以上一节那张表不是「少了一列」而是
**整张口径过期**，且和上次一样**没有一条门禁为它变红**：0007 落地那一秒起 `make test` 就是绿的，
`rules/*.md` 里没有任何闸读这批数。全仓唯一读它的是
`tests/test_mainline_stack_server.py::test_the_database_under_test_is_the_migrated_one` 那四枚冻结字面量，
而那个文件**默认 skip**（受四样真依赖门控）——于是「字面量已改口」不等于「真库复核过」，本次两样都做了。

读数出处：scratch 库 `kb_p7r3`（真 MySQL 8.4，**从零 `alembic upgrade head`**——本仓第一次由测试驱动
这件事，跑法与「指到主栈 `kb` 就 skip」那道护栏见 `tests/test_auth_mysql.py` 模块头），
head = `0007_auth_session`。**21 张模型表逐张 `count(*)` 全为 0**、全库只有 `alembic_version` 有 1 行，
所以这与上一节同一条件：纯 DDL 形状的读数，不含任何行。两栏口径沿用上一节的分法。

**这批数在一次完整的 `downgrade base` → `upgrade head` 之后逐字复现**（22 / 256 / 110 / 141 / 32 / 24 /
`0007_auth_session`，跑的是 `tests/test_migrations_mysql.py::test_downgrade_to_base_empties_the_database`
那一发，前后各量一次）。所以它们不是「增量升上来才长这样」的形状——链中间那步留下的差异在这一族上不存在，
这与步 L 那次「只有升、没有降」的读数是个区别。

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

```bash
# 库侧：表 / 列 / distinct(表,索引) / statistics / 外键 / CHECK / 注释列（仅模型表那一栏）
docker exec kb-mysql sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -N -e "
select (select count(*) from information_schema.tables where table_schema=\"kb_p7r3\" and table_name<>\"alembic_version\"),
       (select count(*) from information_schema.columns where table_schema=\"kb_p7r3\" and table_name<>\"alembic_version\"),
       (select count(distinct table_name,index_name) from information_schema.statistics where table_schema=\"kb_p7r3\" and table_name<>\"alembic_version\"),
       (select count(*) from information_schema.statistics where table_schema=\"kb_p7r3\" and table_name<>\"alembic_version\"),
       (select count(*) from information_schema.referential_constraints where constraint_schema=\"kb_p7r3\"),
       (select count(*) from information_schema.check_constraints where constraint_schema=\"kb_p7r3\"),
       (select count(*) from information_schema.columns where table_schema=\"kb_p7r3\" and table_name<>\"alembic_version\" and column_comment<>\"\");"'

# 库侧：多列索引数、最宽档、自动建的那些索引（三条独立读数）
docker exec kb-mysql sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -N -e "
select sum(c-1) from (select count(*) c from information_schema.statistics where table_schema=\"kb_p7r3\" and table_name<>\"alembic_version\" group by table_name,index_name) x;
select count(*) from (select count(*) c from information_schema.statistics where table_schema=\"kb_p7r3\" and table_name<>\"alembic_version\" group by table_name,index_name having c>1) y;
select table_name,index_name from information_schema.statistics where table_schema=\"kb_p7r3\" and index_name like \"fk_%\" group by table_name,index_name order by table_name;"'

# 模型侧：与上一节同一个探针脚本，输出七项（表 / 列 / Index / UniqueConstraint / 主键 / 外键 / 注释列）
uv run python -c '
import sqlalchemy as sa, kb.db.models as m
from kb.db.base import Base
t=list(Base.metadata.tables.values()); u=lambda x,c: len([k for k in x.constraints if isinstance(k,c)])
print(len(t), sum(len(x.columns) for x in t), sum(len(x.indexes) for x in t),
      sum(u(x,sa.UniqueConstraint) for x in t), sum(1 for x in t if x.primary_key is not None),
      sum(u(x,sa.ForeignKeyConstraint) for x in t),
      sum(1 for x in t for c in x.columns if c.comment))'
```

本轮新增三条**量具自身的假读数**（与上一节那三条同族，写下来免得下一位重踩）：

- `count(distinct index_name)` 在本库量到 **89**，而 `count(distinct table_name, index_name)` 是 **110**：
  按名去重把 21 枚同名 `PRIMARY` 压成 1 枚（InnoDB 的索引名按表唯一，不按库唯一）。上一节那批算术的口径
  是**按 (表, 索引名) 去重**，拿 89 去对 105 会读成「索引少了 16 枚」。
- 生成「逐表 `count(*)`」那串 SQL 时 `group_concat` 的默认上限 1024 会**静默截断**（语句返回码 0、
  结果串看着像完整 SQL），要先 `set session group_concat_max_len`；本次截断点正落在半截表名上，
  拿去跑才会变成语法错或 1146，而**不跑就看不出来**。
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

变异复验（2026-12-15 本机，临时 revision 两半同改后跑 `tests/test_migrations.py`）：
中间插值那一半**红在新闸**（红话逐字 `('qa_session', 'channel') 的第 1 号取值从 'robot' 变成 'bot'`），
等价比对与 0001 锚两条**仍绿**（盲区复现）；同批那发合法的末尾摘值**未被点名**（新闸不过紧）。
还原后该文件 27 passed。

### 约束名只由 `db/base.py` 的 `NAMING_CONVENTION` 推（2026-12-12 归口）

五条模板（`ix_%(column_0_label)s`、`uq_%(table_name)s_%(column_0_name)s`、
`ck_%(table_name)s_%(constraint_name)s`、`fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s`、
`pk_%(table_name)s`）存在不是为整齐，是因为 **downgrade 要按名字 drop**：没声明过的约束名由 MySQL
现编（`chunk_ibfk_3` 一类），换一次建表顺序就对不上，回滚语句要么指向不存在的名字、要么漏 drop
（就是上面 1553 / 3730 那一族）。所以迁移里点约束只准用模板推出的名字，
`tests/test_migrations.py::test_ring_foreign_key_is_restored_after_create_table` 按字面名
`fk_document_current_version` 钉住这一条。

模板只取 `column_0_name`，**多列唯一约束因此必须显式 `name=`**——`uq_knowledge_base_tenant_slug`
就是这么命名的（`db/models/content.py`）。漏写 `name=` 不会报错，只会拿到
`uq_knowledge_base_tenant_id` 这个只反映首列的名字，两张列集不同的同首列约束会撞名，
而离线双流对拍两侧都读不到这个差异（名字来自同一个 metadata）。

`Base` 住在 `db/base.py`，`db/models/__init__.py` 只 re-export 实体，所以
**先 import `kb.db.models` 才有表注册**：直接 `from kb.db.base import Base` 读 `Base.metadata`
得到的是空 metadata（2026-12-12 写清点脚本时踩到），据此写的对拍会「零张表也全绿」。

### P6 第三轮（步 N~S）零迁移，且零是判定不是遗漏

本轮交付的五个东西——`POST /v1/search`、SSE `POST /v1/chat/stream`、`qa_session` / `qa_message`
落库、三枚 `.../acl` 授权写端、去重契约改写——**一件都不需要动 DDL**，head 仍是
`0005_job_rejected_status`。理由要写下来，因为「这张表没写过行」很容易被读成「这张表还没建」：

- **三张表的形在 0001 就全就位**（`migrations/versions/0001_initial.py` 里 `qa_session` /
  `qa_message` / `acl_grant` 三条 `create_table`，含 `uq_qa_session_tenant_external_key` 与
  `ix_qa_session_owner_last_message`），唯一后来补的列是 `qa_message.degraded_codes`，那是迁移
  **0004**（P6 第二轮，`a11f75d`），不在本轮。**本轮缺的是写者不是列**——`services/qanswer/records.py`
  与 `services/acl/grants.py` 补的是 ORM 构造点，`db/models/` 一字未改。
- 因此那笔真库债也一起留在这里：0004 那句「`JSON NOT NULL` 无 `server_default`，裸 INSERT 撞 1364」
  的读数属于第二轮（见上面步 L 那段），本轮只是让**写侧显式带 list**，没有新增列，也就没有新的
  双流对拍面。判据在 `rules/generation.md` 的步 P 一节。
- **零迁移是可核对的，不是自陈**：`tests/test_migrations.py` 的两条 DDL 流离线比对仍绿，而它比对的是
  模型 metadata 与迁移脚本——模型侧若被顺手加过一列而对拍没变，红在「模型有而迁移没有」那一侧。
  新加端点、新加服务层写者**不在这道闸的射程内**（它不看 API 面），所以别把「`make test` 绿」读成
  「本轮没有 schema 漂移」——它只证「模型与迁移仍描述同一套库」。
- 哪天要动 DDL，先按上面「约束名只由 `NAMING_CONVENTION` 推」那一节走流程（`kb-migration-change`），
  并带上两条已有读数：0001→0005 在真 MySQL **8.4.13** 上整链真跑过（步 L 的 L3，隔离库
  `kb_mig_probe`），0004 的 1364 与 0005 的「末尾追加连 `ALGORITHM=INSTANT` 都接受」都是那一次量的
  ——**「首稿说 INSTANT 不行」是 8.0 的印象，已被推翻**，别再抄进新迁移的 docstring。

### P6 第四轮 步 U 零迁移，但量到了一张「外键拓扑」的账

本轮六步（含新端点 `GET /v1/jobs/{job_id}`）**零 DDL**，head 仍是 `0005_job_rejected_status`；
零的理由与第三轮那条同形（缺的是写者与读端，不是列）。真正落进这一节的是**另一类事实**：
2026-12-14 从真库 `information_schema.key_column_usage` 数出的外键全集是**七条**，其中

- **`document` 与 `document_version` 互为父子**（`fk_document_version_document_id_document` +
  `fk_document_current_version`）。这不是命名问题：环的存在意味着「反向加锁在库里是可达的」，
  而 `activation.py` 那句成文锁序只写了两元；
- 另五条挂在 `acl_grant` / `document_acl` / `chunk` / `ingest_job`（两枚）上。
  **`chunk` 与 `acl_grant` 从没出现在任何锁序叙述里**，这一格的读数（未提交子行 INSERT 会锁住父行）
  canonical 写在 `rules/indexing.md` 的「逐跳谓词竞态的真库读数」，本处只留指针。

对**写迁移**的直接含义有两条：

1. **加表或改列时，`document ↔ document_version` 那一环不能拆一半。** 只 drop 其中一条外键会让
   另一条的降级语句指向已不存在的父键（`1553 / 3730` 那一族的变体），而离线双流对拍**读不出运行期的
   锁行为差异**——它比的是 DDL 文本，不是 InnoDB 的加锁次序。
2. **新外键会自动带上这条隐式父锁，且它不报错、只是等待。** 生产 `innodb_lock_wait_timeout = 50`
   （本轮实测值），所以「多一条 FK」在纸面上是一次约束、在并发上是一次**跨表阻塞面**。
   `tests/test_ingest_hop_race_mysql.py` 把该值压到 2 秒：那是防挂死，不是防错。
   按 `NAMING_CONVENTION` 的 `fk_` 模板点名字，别让它落 `*_ibfk_N`（同上「约束名只由模板推」那一节）。
