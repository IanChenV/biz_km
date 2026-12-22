---
paths:
  - "src/kb/core/config.py"
  - "src/kb/services/ingest/intake.py"
  - "tests/test_knowledge_bases_mysql.py"
---
# ingest · 第 02 片（自动分片，内容逐字搬自 `ingest.md`）

> 母文件 `ingest.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- `a{attempt}` 段的存在理由是「终态行只改状态不删行、唯一索引永久有效」：不带轮次的键会让「永久失败后
  运维重排」被幂等吃掉，表现是「点了重导但什么都没发生」，**且零报错**。
- 这里不再验字符集与列宽——`enqueue` 那一层已挡空白与超长，同一个形状判据在两处各写一份迟早漂成两套。
### 受理的补偿方向不对称（`services/ingest/intake.py`）
- 写入次序是硬的：`document` 先 flush 拿到 id → `store_raw` → `document_version` → `enqueue(PARSE)`。
  孤儿对象只有成本（去重键算的是 `document.file_sha256`，「有对象没行」压根不参与匹配），
  「有行没对象」不可恢复，所以对象必须写在版本行之前。
- **行侧补偿不归本层**：`store_raw` 之后任何一步失败，`document` 行还挂在调用方未提交的事务里，由
  `core/db_sync.get_session` 的 rollback 一并抹掉。因此**吞掉异常继续提交的调用点必须先自己摘掉那一行**
  ——今天没有这种调用点，加的时候这里要一起改。
- 闸门次序按「最便宜的排最前且在落任何东西之前」：标量形状 → 字节上限 → 空正文 → 文件名宽度 →
  知识库（404 / 库不可写那条 409）→ 上传人与部门（403）→ 格式探测（415）→ 摘要与去重，**才动手写**。
  前面任何一步失败都不留半个 version，也不必补偿。
  **2026-12-15 步 AE 把这串的「读」与「判」拆开了**：判重那两条锁定读上提成事务的**第一句读**
  （排在知识库那道闸之前，因为一致读视图在事务第一句**普通读**时建立，写反了不报错。
  **2026-12-19 收窄：那一句「普通读」必须是触表的读**——`select 1` 这一类不碰任何表的一致读
  **建不出读视图**（现量 `tests/test_knowledge_bases_mysql.py::test_the_collision_recheck_runs_against_a_stale_snapshot`
  的「暖法对照」那一档：视图没冻住时撞键复核看得见对手行）。本层的排序理由**不受影响**，
  因为它首句之后紧接着的就是读 `knowledge_base` / `document` 的普通读，两句话在这一点上同形），而它的
  **短路仍留在闸门串末尾**——「已存在」这句话必须晚于「这个库还收不收」，否则软删库重传会回一个
  指向用户已看不见的库的 404/命中，做成时间预言机。**对外可见的闸门次序因此一字未变**，改的只有
  内部时点（见上面「受理侧的去重窗口」那一节，以及 `_has_duplicate` 的 docstring）。上限只有一个标量 `max_bytes` = `upload_max_bytes`，它与 `parse_max_bytes` 的成对
  关系由 `core/config.py:_validate_upload_budget` 在构造期挡（D3），所以过了受理必过解析侧字节闸；
  本层不收 `ParseLimits`，用不上的字段收进来等于骗读代码的人。
- `INTAKE_STATUS` 恒为 `PARSING` 而不是 `PENDING`（受理已经排了 PARSE，中间没有别的生产者），并在
  **导入期**就 `authorize` 一次——改表会让本模块起不来，而不是等到第一次上传才发现。
- **`IntakeResult` 的库内四列只在新建支非空**（2026-12-13 步 R 中性化）。`status` 因此是本层写下的
  常量 `parsing`，不是读数；`mime_type` 取本次探测值（两支都非空，旧行那列可空这件事不再进契约）。
  放宽成 `int | None` 的同时构造期**双向收紧**：`deduped=True`  ⇒ `job_id` 与那四列全 `None`，
  `deduped=False` ⇒ 四列与 `job_id` 全非空。端点是 `asdict()` 直出、中间没有第二道渲染层，
  「忘了置 None」在类型上合法，只有这里拦得住——「deduped 但带 job_id」与「deduped 但带 id」
  是同一族错，前者在响应上长成「给你新建了任务」，后者长成「那一篇是几号」。
- **去重那一问只答布尔**（`intake.py:_has_duplicate`，2026-12-13 之前叫 `_find_duplicate`）。判据没变：
  `(tenant_id, kb_id, file_sha256)` + 未软删 + 「它**有**版本行」（没有版本行 = 内容链上从没跑过
  作业，不该当命中），且**不看 status**。2026-12-15 步 AE 之后「有版本行」是**第二条单表锁定读**
  （EXISTS 语义、`limit(1)`、不回任何列），不再是一条 join——**判据一字未动，改的是语句形状**。
  谁要是为了「让调用方看见那一版卡在哪」回去 SELECT `DocumentVersion.status`，就同时退回两笔账：
  把库内存在性做成可探测的预言机，以及把规矩 11 那族枚举脏值重新接进受理路径——**它在两种方言上是
  两种坏法**（SQLite 行加载期抛裸 `LookupError` ⇒ 用户侧 500，真 MySQL 静默折成空串 ⇒ 零报错且不
  等于任何一档），后者更坏。排序也一并去掉了——一列都不回，判存在就够。
