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


> **本文件已于 2026-12-22 做分片**：正文逐字搬进同目录 `migrations-NN.md`，
> 分片理由与验证见 `docs/progress/context-optimization-2026-12-22.md`。**没有一句规矩被删除**，
> 只做「哪一片在什么路径命中时才进上下文」的切分。别处按小节名引用本模块时，按下表回到对应片。
> 重跑分片用 `.claude/tools/context_rules_split.py`，校验用 `.claude/tools/context_rules_check.py`。

## 分片索引

> 每行是「片名（字节，命中路径）→ 该片内的小节名」。小节名**逐字留在本文件**，
> 所以按小节名引用本模块的指针仍指得到这里；正文在箭头指到的那片，没有一句被删。
> 路径只列前 3 枚（那是该片最贴的几枚），全量以片内 `paths:` 为准。

- `migrations-01.md`（3397 字节，命中 `tests/conftest.py`, `tests/test_migrations.py`, `src/kb/db/models/content.py`，另 1 枚见片内）
  → 迁移与模型的一致性怎么证 / 迁移与模型的一致性怎么证 / DDL 元素 / 约束会静默消失 / 不要为将被 DROP TABLE 的表单独 `op.drop_index` / 别拿空 SQLite 的反射当日常 `alembic check` 的替身：CHECK 与 ENUM 在 SQLite / 模型侧那次 `create_all` 会就地污染进程内的 `Base.metadata`，且永不还原
- `migrations-02.md`（5514 字节，命中 `tests/test_migrations.py`, `migrations/versions/*.py`）
  → 折叠器的裁剪口径两侧不对称，只准作用在迁移侧 / 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/migrations.md`「P
- `migrations-03.md`（5468 字节，命中 `tests/test_migrations_mysql.py`）
  → 不随提交重跑 / 列数两栏都对上 / 算平到逐条可归因 / 全量逐字对拍 / `sql_mode` 第一次留了值：`ONLY_FULL_GROUP_BY,STRICT_TRANS_TABLES,NO / 0004 两侧都量 / 0005 的便宜程度比首稿写的大 / 降级形状
- `migrations-04.md`（6237 字节，命中 `tests/test_db_common.py`）
  → 量具自身的坑 / 0006 之后的库形状（2026-12-15 步 A'-2 落地、A'-3a 重算） / 「0006 之前」那一列只有模型侧是本次复测的 / 没有 `table_name` 列 / 量具自身的假读数 / 两个口径相减 / 配中文注释恒不匹配 / 这批数仍不随提交重跑 / 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/migrations.md`「0
- `migrations-05.md`（5458 字节，命中 `tests/test_auth_mysql.py`, `tests/test_mainline_stack_server.py`）
  → 本册带日期的对象数一律按日期锚点认，不当今天的数读；逐格表在 `docs/progress/rules-readings / 0007 之后的库形状（2026-12-16 步 B' 落地并现量） / 每项差额都可点数 / 表 +1 = `user_session`；列 +11 = 该表十列（库里回读的声明序与类型逐枚是 / 98 = 21 主键 + 60 `Index` + 17 `UniqueConstraint` / 109 = 98 + 11 / 11 条自动 + 21 条被现成索引兜住 / 两口径差额 29 → **31**：`140 - 109 = 31 = sum(seq_in_index - 1)`，多 / 最宽档改口 / ，两侧同数（模型声明 24 / 库里 `column_comment<>''` 24），而这 / ，而 `count(distinct table_name, index_name)` 是 / 静默截断
- `migrations-06.md`（5227 字节，命中 `tests/test_migrations.py`, `tests/test_migrations_mysql.py`, `tests/migrations_enum_support.py`）
  → 这批数仍不随提交重跑 / ENUM 的取值序不在等价比对的射程内（2026-12-15 步 A'-1b 立） / 元组不是集合 / `tests/test_migrations.py` 三条：`test_the_0001_enum_declaratio / 互为前缀 / 同批摘掉 `ingest_job.status` 那条单族守卫（既被上面三条覆盖，又把合法摘值一起拦掉）。 / 刻意报错而不是跳过 / 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/migrations.md`「2
- `migrations-07.md`（6164 字节，命中 `src/kb/db/base.py`, `tests/test_migrations.py`, `src/kb/db/models/content.py`，另 5 枚见片内）
  → 约束名只由 `db/base.py` 的 `NAMING_CONVENTION` 推（2026-12-12 归口） / P6 第三轮（步 N~S）零迁移，且零是判定不是遗漏 / 三张表的形在 0001 就全就位 / 写侧显式带 list / 零迁移是可核对的，不是自陈 / 8.4.13 / P6 第四轮 步 U 零迁移，但量到了一张「外键拓扑」的账 / `document` 与 `document_version` 互为父子 / `chunk` 与 `acl_grant` 从没出现在任何锁序叙述里
- `migrations-08.md`（手写片，2026-12-23 起、2026-12-24 续 0010 一节（格 48 立、格 49 补真库三格），12278 字节 / 127 行；命中 `migrations/versions/0008_qa_retrieval_trace.py`, `migrations/versions/0009_qa_message_request_id.py`, `migrations/versions/0010_ingest_job_request_id.py`，另 5 枚见片内）
  → 0008 / 0009 之后的库形状（2026-12-23 P8 第三轮 格 27：一张只追加的榜表 + 一列关联串） / 穷举式的库形状期望集会被自己的迁移改旧，而唯一读它的那道 job 默认不跑（2026-12-23 格 32 追加） / 0010 之后的一次加列：改口而前提未变（2026-12-24 P8 第三轮 格 48）

- 别处按名指过来、而不在任何片首行的块内引导句：「0006 之后库形状的读数出处与对象数表」→ `migrations-04.md`、「0006 之后现量侧每一项差额的点数归因」→ `migrations-04.md`、「0006 那批对象数失效条件的兑现与日期锚点」→ `migrations-04.md`、「0007 读数的出处、纯 DDL 条件与完整降级-升级复现」→ `migrations-05.md`、「2026-12-15 枚举新闸的变异复验读数」→ `migrations-06.md`、「P3-2 第一轮与 2026-12-11 的真库对象数逐格读数」→ `migrations-02.md`、「P3-2 那轮 SQLite 证不了的三条真库断言」→ `migrations-03.md`。
