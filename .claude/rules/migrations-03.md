---
paths:
  - "tests/test_migrations_mysql.py"
---
# migrations · 第 03 片（自动分片，内容逐字搬自 `migrations.md`）

> 母文件 `migrations.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/migrations.md`「P3-2 那轮 SQLite 证不了的三条真库断言」一节（2026-12-20 外迁）。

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
