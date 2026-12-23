---
name: kb-migration-change
description: 改 ORM 模型、加列、加约束、动迁移时使用。含生成/执行流程、离线双 DDL 门禁的三条已知炸点、真 MySQL 8.4 复核清单、对象数口径，以及两批对象数的判据命令（模型侧探针 + information_schema 库侧计数）。动 src/kb/db/models 或 migrations 前读这份。
---

# 迁移与模型的改动（步骤）

口径与理由在 `.claude/rules/migrations.md`，本文件只写怎么跑、跑完看什么数。

## 1. 生成与应用（本机就能真跑，mirror 可达）

```bash
make up-local SVC="mysql redis"      # 起依赖，两个前置条件见 kb-local-stack
make revision m=0005_short_name      # 依据模型变更生成
make migrate                         # 迁到 head
uv run alembic check                 # 期望：No new upgrade operations detected
make test                            # 离线双 DDL 流比对（不连库）
```

`make -n` 只打印不执行——渲染正确不等于能跑，验证要真发命令。

## 2. 离线门禁的三条已知炸点

1. **`use_alter=True` 的外键会静默消失**：模型侧由 metadata 收尾，迁移侧没有这一层。环形外键必须
   在 upgrade 末尾显式 `op.create_foreign_key`，并在 downgrade 里先 `drop_constraint`（否则 3730）。
   这类 `ADD CONSTRAINT ... FOREIGN KEY` **不参与 ALTER 折叠**，折了会两侧同时缺失而假绿。
2. **downgrade 里别为将被 `DROP TABLE` 的表单独 `op.drop_index`**：外键列若只有声明的那一个索引，
   MySQL 报 1553。这条离线文本比对**看不见**（语句本身合法），只在真库执行时炸。
3. **列级折叠只放宽位置、不放宽定义**：`ADD COLUMN` 不带 `AFTER` 只能追加到末尾，这是物理事实；
   但被挪动那条的定义文本必须两侧逐字符相等，否则「列宽 / 可空性 / 默认值 / 注释漂移」会被归一化
   洗掉。认不出的 ALTER 形状一律 `AssertionError`——归一化把真差异洗掉比红得更早更糟。

新形状要过折叠器时，配套写一条「改定义必红」的反例用例，别只让主干变绿。同理，任何「正则解析
DDL」的辅助函数都要核对**出现次数 == 命中组数**：失配返回空集会让我们对空集恒真，变成静默假绿。

## 3. 真库复核清单（不随提交重跑，改模型后手工执行）

在一次性隔离栈的**空库**上：

- [ ] `alembic upgrade head` 真跑完全部 revision；`alembic check` 报 no new operations。
- [ ] `information_schema` 对象数与基线对得上，**分两栏记口径**：仅模型表与含 `alembic_version`
      的差（版本表只有 `version_num` 一列，且不在 `Base.metadata` 里）。索引两个口径都要记：
      `count(distinct table_name, index_name)` 与 `statistics` 出行数（后者按**列**出行，
      差额 = 各多列索引的 `sum(seq_in_index - 1)`）。基线数取自 `docs/progress/` 里当前轮那份。
- [ ] 容器内 `@@global.time_zone`、`@@system_time_zone`、`NOW(6)=UTC_TIMESTAMP(6)`、collation
      `utf8mb4_0900_ai_ci`，**并 `docker inspect <容器> .Config.Cmd` 看那枚时区旗标在不在**。
      2026-12-23 现量否证过一次：只看等式会为真而成立理由是 `system_time_zone=UTC`，
      compose 里的默认时区旗标**根本没生效**（容器早于那次改动建成）——照旧写法换台机器就会假绿。
      机制与判据换法在 `rules/migrations-08.md` 末两格。
- [ ] 新列的真类型行为（例：可空 JSON 能写能读；ENUM 在 strict 下拒非法值）。
- [ ] **表里有数据时** `downgrade base` 仍然通过，随后 `upgrade head` → `alembic check`。
- [ ] 中文列注释从 `information_schema` 逐字回来——**必须经应用那条连接量**，
      `mysql` 命令行会把同一句回成 `??????`（客户端字符集，规矩 12 的第三种载体）。

## 4. 三个会误判的地方

- 别拿空 SQLite 的反射当 `alembic check` 的替身：CHECK 与 ENUM 在 SQLite 侧不可见。
- `utf8mb4_0900_ai_ci` 折叠大小写与重音（实测 `'a'='A'` 为真）：需要大小写敏感的那一列必须显式
  声明 `_bin` / `_as_cs`，不能指望全局口径；否则 slug 的唯一索引区分不了 `kb-40` 与 `KB-40`。
- 时间戳：MySQL 接受 `DATETIME(6) DEFAULT (now())`，但 `now()` 无 fsp 参数，**默认值只有秒精度**。
  模型侧靠 `TimestampMixin` 的 ORM `default/onupdate` 兜，`server_default` 只是绕过 ORM 时的备份。
- 探针表若注册在 `Base.metadata` 上，用完要 `metadata.remove`，否则 `create_all` 造幽灵表、
  autogenerate 把它写进迁移。

## 5. 对象数判据命令（0006 之后的口径）

逐字来自 `.claude/rules/migrations.md`「0006 之后的库形状」一节（2026-12-20 格 9 外迁）。
命令是流程，所以住这份 skill；配套的三条「量具自身的假读数」是约束，仍留在 rules 里被注入。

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

## 6. 对象数判据命令（0007 之后的口径）

同样逐字来自 `migrations.md`「0007 之后的库形状」一节。库名换成 `kb_p7r3`，root 口令只从
容器环境取，命令里只出现变量名。本轮另三条假读数仍在 rules。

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
