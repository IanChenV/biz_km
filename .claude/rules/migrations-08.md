---
paths:
  - "migrations/versions/0008_qa_retrieval_trace.py"
  - "migrations/versions/0009_qa_message_request_id.py"
  - "migrations/versions/0010_ingest_job_request_id.py"
  - "src/kb/db/models/qa.py"
  - "tests/test_qa_trace_mysql.py"
  - "tests/test_migrations_mysql.py"
  - "tests/test_bootstrap_mysql.py"
  - "tests/test_api_qa_sessions_mysql.py"
---
# migrations · 第 08 片（手写片，与 `http-entry-32` / `web-10` / `generation-06` 同批）

> 手写片：母文件是索引桩，重跑 `context_rules_split.py` 对本册是 no-op。
> 逐格读数在 `docs/progress/p8-round3.md` 的格 27 §9；真库那 14 发在 `tests/test_qa_trace_mysql.py`。
> 0007 之前的库形状与对象数口径在 `migrations-05.md` / `migrations-04.md`。

## 0008 / 0009 之后的库形状（2026-12-23 P8 第三轮 格 27：一张只追加的榜表 + 一列关联串）

- **加一发表要改三处 head 字面量，而第三处不在「两处副本」那句话的射程里。**
  `tests/test_migrations_mysql.py`、`tests/test_mainline_stack_server.py`、
  `tests/test_bootstrap_mysql.py` 的 `_HEAD_REVISION` 各有一份。只改前两处会让第三处在
  下一次真库通里红成「迁移名对不上」，而那件事离本次改动已经隔了一格。

- **唯一键首列取 `message_id` 而不是 `tenant_id`，是一条算术而不是排版**（同 0007 口径 3 那一族）：
  让同一条键同时承担 `message_id` 的外键索引，于是本表**零枚** `fk_` 前缀自动索引。
  兑现证据的判据必须**带转义且配正对照**：`information_schema.statistics` 上
  `like 'fk\_%'` 全库枚数应与 0007 那批同数（现量 11），且要点名一枚在场的（`feedback` 那枚）——
  少了正对照，「本表零枚」分不清是口径兑现还是探针写错（**空集读起来像好消息**，本仓反复登记那一族）。

- **`ADD COLUMN` 只能追加到末尾**（物理事实，不是风格）：`request_id` 在库里是末列，
  而在模型声明序里排第 15。**断列位要按库里那一列的 ordinal 写，别按声明序写**
  （`test_the_added_column_lands_last_not_where_the_model_declares_it` 钉的就是这个差）。

- **新表照 `AuditLog` 不用 `TimestampMixin`，因为它零 UPDATE。** 连带一条真库事实：
  `created_at` 的 `server_default` 只到**秒**（`now()` 无 fsp 参数）而列本身留得住六位微秒——
  别拿 `server_default` 当精度承诺（`test_the_created_at_server_default_only_gives_seconds`）。
  `chunk_id` 刻意**不建外键**：挂上就等于让一次分块重建静默抹掉历史归因。

- **`stage` 是 `varchar(16)` 而不是 ENUM，这一句是条件句不是许可句。**
  正因为没有 ENUM 列，整实体读今天不炸；哪天有人改成 ENUM，规矩 11 那两种坏法立刻同时在场
  （SQLite 裸 `LookupError` 长成 500 / 真 MySQL 静默折空串走进「谁都不匹配」）。
  认不出的档名落得下（长度内），17 字符撞 1406——**严格模式要写成断言而不是环境说明**
  （`@@session.sql_mode` 含 `STRICT_TRANS_TABLES` 在场），否则 1406 那一格静默退化成截断。

- **折叠一族的四格要各配正对照**，且**两根管子的读数不可互顶**（规矩 12 射程）：
  唯一键折大小写与重音（换 ordinal 才落得下）、NO PAD **不**折尾部空格（`char_length` 仍 9）、
  `group by` 并档而行数不少（并档不是少数了几条）、两个只差大小写的关联串被同一条 `WHERE` 一起找回。
  中文列注释的往返**只能经 ORM 那条连接量**——`mysql` 命令行回 `??????`，那是**客户端字符集**
  这一枚第三种载体，拿 CLI 读数当结论会写出「注释没建出来」这句假话。

- **`kb-migration-change` §3 那条 `@@global.time_zone='+00:00'` 的判据已换**（2026-12-23 现量否证）：
  在册容器回 `SYSTEM`，因为容器早于 compose 那枚旗标建成（`docker inspect <容器> .Config.Cmd` 里没有它）。
  等式 `now(6)=utc_timestamp(6)` 仍为真，但成立理由是 `@@system_time_zone=UTC`。
  **清单要改读 `system_time_zone` 并顺手核容器 Cmd**，否则下一次换机器会假绿。

- **`downgrade` 在有数据的库上才炸**：空库通过不构成证据（本表口径 7 那一格只在有数据时现身）。
  `alembic check` 需要一个停在 head 的活库——指着一个停在旧 revision 的库跑它会**静默 skip**。
- **穷举式的库形状期望集会被自己的迁移改旧，而唯一读它的那道 job 默认不跑**（2026-12-23
  格 32 现量）：`tests/test_api_qa_sessions_mysql.py` 那句 `assert set(messages) == {…}`
  在 0009 之前是对的；0009 给 `qa_message` 添了 `ix_qa_message_request_id`，此后它一直旧着——
  离线 `make test` 里整档 skip，而 CI 的 `integration` job 从建起到那一通之前**对每个 PR 都是
  SKIPPED**，于是它过期了整四格才被第一次读到（第一次读就是红）。两句要跟着走：
  ① 加迁移时把受影响那张表的穷举集按名重数一遍，判据是拿 ORM 元数据与测试里的字面集对拍：
  `uv run python -c "import kb.db.models,sys;from kb.db.base import Base;t=sys.argv[1];print(sorted({i.name for i in Base.metadata.tables[t].indexes}))" qa_message`；
  ② **「门禁绿」不等于「那一档跑过」**——skip 的 job 在状态表上长得和 pass 一样安静，要认的是
  `SKIPPED` 那个词而不是那个圆点（与全局规矩 24 同族，而这里多一枚载体：job 级 skip 连
  `collected − passed` 都推不出来，因为它压根不在 `collected` 里）。

## 0010 之后的一次加列：改口而前提未变（2026-12-24 P8 第三轮 格 40）

- **改口要逐字引被改的那句，而不是写「此前判断为不做」。** `0009_qa_message_request_id` 的口径 5
  当年**否掉**过 `ingest_job` 这一列，理由是「零写者的列 + 一个『作业带请求 id』的假承诺」；
  而它引的那条现量（`grep -rn "request_id" src/kb/workers src/kb/processes` → 0）与「问答链零入队」
  这两格前提在 0010 落地当天**仍逐字成立**。所以翻掉的不是前提而是「写者是不是空集」那一步推断——
  intake 那一支本来就排在一次 HTTP 请求内，`ActorContext.request_id` 在栈上已经在场，只是没人往下传。
  **为什么值得为此多写七行引文**：只写「本文件补上作业半边」的改口，下一位读到 0009 那句否证时
  分不清「当年是假话」与「当年为真而今天换了射程」，于是要么把列改回去、要么把口径 5 当错删掉。
- **加列（不加表）改的字面量是另一族**：`_COLUMNS_AT_HEAD` 两处同源（`tests/test_migrations_mysql.py`
  与 `tests/test_mainline_stack_server.py`）从 23 / 266 变 23 / 267，head 三处仍要同批改——
  本文件上面那句「加一发表要改三处 head 字面量」对纯加列的迁移同样成立，只是列数那一格换载体。
  索引数两处都没冻结字面量，所以 0010 那枚 `ix_ingest_job_request_id` **不产生新的常量债**，
  但它落进「穷举集会被自己的迁移改旧」那一族：受影响表是 `ingest_job`，重数它的索引集用
  本文件上面那条判据命令，把 `qa_message` 换成 `ingest_job`。
- **本文件对 0010 只到替身级**：离线双流比对（`tests/test_migrations.py`）与 SQLite 全绿，
  而 `kb-migration-change` §3 那份真库清单**未跑**——三格新账（`ADD COLUMN` 带 `index=True` 的组合、
  新列上 strict 的 1406、有数据时 `downgrade`）逐条挂在 格 40 的未验里。别拿「make test 绿」
  读成「这一列在 MySQL 8.4 上验过」（本节第一条 0009 时代就写过同样的警告）。
