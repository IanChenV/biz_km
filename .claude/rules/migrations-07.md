---
paths:
  - "src/kb/db/base.py"
  - "tests/test_migrations.py"
  - "src/kb/db/models/content.py"
  - "src/kb/db/models/__init__.py"
  - "src/kb/services/acl/grants.py"
  - "src/kb/services/qanswer/records.py"
  - "tests/test_ingest_hop_race_mysql.py"
  - "migrations/versions/0001_initial.py"
---
# migrations · 第 07 片（自动分片，内容逐字搬自 `migrations.md`）

> 母文件 `migrations.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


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
