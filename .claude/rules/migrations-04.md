---
paths:
  - "tests/test_db_common.py"
---
# migrations · 第 04 片（自动分片，内容逐字搬自 `migrations.md`）

> 母文件 `migrations.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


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
- 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/migrations.md`「0006 之后库形状的读数出处与对象数表」一节（2026-12-20 外迁）。

**「0006 之前」那一列只有模型侧是本次复测的**：声明键 101（21 主键 + 60 个 Index 对象 +
20 个 UniqueConstraint）、261 列、32 外键——是把 `fb56248^` 的 `src/` 解出来跑**同一个探针脚本**量到的；
而 `112 distinct / 147 statistics` 是**步 L 那次库侧读数**（那座 `kb_mig_probe` 已不在容器里，
`kb` 停在 `0001`、`kb_p6r4` / `kb_p6r5` 已删），本步**没有**也**无法**复测——引用它时按继承读数对待。
（「0006 之前」那一列的逐格表在 `docs/progress/rules-readings/migrations.md`「0006 之后库形状的读数出处与对象数表」一节）

**现量侧的每一项差额都可归因**（继承来的那两数以继承对待，见上）：
- 唯一那枚 CHECK 是 `ck_label_assignment_exactly_one_target`（`(user_id is null) <> (department_id is null)`），
  0006 没动它。归因只能靠约束名：`information_schema.check_constraints` 在 8.4 上**没有 `table_name` 列**
  （`desc` 出来的四列是 `CONSTRAINT_CATALOG / CONSTRAINT_SCHEMA / CONSTRAINT_NAME / CHECK_CLAUSE`），
  写 `select table_name …` 会得到 `ERROR 1054`。
- 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/migrations.md`「0006 之后现量侧每一项差额的点数归因」一节（2026-12-20 外迁）。

判据命令（这一批数**必须**带着命令读，`CLAUDE.md` 规矩 25 那条）：

命令本体逐字在 `.claude/skills/kb-migration-change`「对象数判据命令（0006 之后的口径）」一节
（2026-12-20 格 9 外迁：命令是流程，所以下面那三条「量具自身的假读数」是约束，两者不同住）。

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
（那张表连同注释列那组数在 `docs/progress/rules-readings/migrations.md`「0006 之后库形状的读数出处与对象数表」一节）
- 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/migrations.md`「0006 那批对象数失效条件的兑现与日期锚点」一节（2026-12-20 外迁）。
