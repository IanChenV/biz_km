---
name: kb-migration-change
description: 改 ORM 模型、加列、加约束、动迁移时使用。含生成/执行流程、离线双 DDL 门禁的三条已知炸点、真 MySQL 8.4 复核清单与对象数口径。动 src/kb/db/models 或 migrations 前读这份。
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
      差额 = 各多列索引的 `sum(seq_in_index - 1)`）。基线数取自 `docs/progress.md` 最新一轮。
- [ ] 容器内 `@@global.time_zone='+00:00'`、`NOW(6)=UTC_TIMESTAMP(6)`、collation
      `utf8mb4_0900_ai_ci`——compose 的 `--default-time-zone` 真生效。
- [ ] 新列的真类型行为（例：可空 JSON 能写能读；ENUM 在 strict 下拒非法值）。
- [ ] **表里有数据时** `downgrade base` 仍然通过，随后 `upgrade head` → `alembic check`。
- [ ] 中文列注释从 `information_schema` 逐字回来。

## 4. 三个会误判的地方

- 别拿空 SQLite 的反射当 `alembic check` 的替身：CHECK 与 ENUM 在 SQLite 侧不可见。
- `utf8mb4_0900_ai_ci` 折叠大小写与重音（实测 `'a'='A'` 为真）：需要大小写敏感的那一列必须显式
  声明 `_bin` / `_as_cs`，不能指望全局口径；否则 slug 的唯一索引区分不了 `kb-40` 与 `KB-40`。
- 时间戳：MySQL 接受 `DATETIME(6) DEFAULT (now())`，但 `now()` 无 fsp 参数，**默认值只有秒精度**。
  模型侧靠 `TimestampMixin` 的 ORM `default/onupdate` 兜，`server_default` 只是绕过 ORM 时的备份。
- 探针表若注册在 `Base.metadata` 上，用完要 `metadata.remove`，否则 `create_all` 造幽灵表、
  autogenerate 把它写进迁移。