---
paths:
  - "src/kb/api/deps.py"
  - "src/kb/core/errors.py"
  - "tests/test_db_content.py"
  - "tests/test_ingest_intake.py"
  - "src/kb/workers/hop_parse.py"
  - "tests/test_ingest_activation.py"
  - "tests/test_ingest_dedupe_mysql.py"
  - "src/kb/services/ingest/activation.py"
  - "tests/test_api_documents_race_rustfs.py"
---
# ingest · 第 03 片（自动分片，内容逐字搬自 `ingest.md`）

> 母文件 `ingest.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/ingest.md`「去重窗口关闭前后的两代对照读数（步 V、步 AE）」一节（2026-12-20 外迁）。

  - **两条都必须是锁定读，且调用点是事务首句。** 第四轮步 V 第 2 格量过：`FOR UPDATE` 序列化写者，
    **但不保证随后的普通 SELECT 拿到新值**——一致读视图若在拿锁之前建立，那句普通读回旧快照。
    所以「第一条等对面提交、第二条走普通 SELECT」是「看着修好了其实没修」的形状，而对面刚插进去的
    那一版恰好是第二问要判的东西。**短路的位置没跟着上提**：`_has_duplicate` 排在
    `_require_writable_kb` 之前，但 `if duplicate:` 仍在全部闸门之后，于是「软删库重传同一份文件」
    照旧 404、库不可写照旧 409——**对外可见的闸门次序一字未变**，变的只是读视图建立的时点。
    次序由 `tests/test_ingest_intake.py` 的 AST 用例钉，不靠注释。
  - **不写 `of=Document`。** 2026-12-14 编译复现：MySQL 方言把带 `of=` 与不带的 join 锁定读渲染成
    **逐字相同**的 `… FOR UPDATE`——`of` 段被静默丢弃。写了它，version 行照锁而 docstring 声称只锁
    document。拆成两条单表语句不只是风格：它是「锁集只有本表」在 SQL 面上唯一成立的形式，顺带把
    锁序落进成文的全局序（`document → document_version`，见 `services/ingest/activation.py`），
    而一条 join 锁定读的锁序由优化器决定，不在我们手里。
  - **排除是 gap 级的，牵连面比「同摘要才相撞」大。** 判重走 `ix_document_file_sha256`，EXPLAIN 给
    `type=ref` + `key_len=259` ⇒ **单列索引**，`tenant_id` / `kb_id` 不参与定位；持锁形状是
    `TABLE/IX` + 一条 `RECORD/X,GAP`，`lock_data` 只有摘要值与主键 id，**不含租户与库**。
    所以挡人的不是「同摘要」而是「落在同一段 gap 里」——近空索引上没有界行，gap 伸到 supremum，
    对面挡在 `INSERT INTO document`（参数里 `file_sha256=None`，因为生产那两步写是先插空摘要再
    UPDATE）；钉了界行之后落点换到那条 UPDATE。**同 gap 的无关摘要也会被挡**（C8 真库读数），
    这条代价把「`file_sha256` 上唯一索引」从「更精确」升成**下一轮该做**。
  - **已知暴露面：锁等待不是 API 面。** 抛的是裸 `OperationalError(1205)`，`core/errors.py` 只映射
    `AppError` ⇒ 用户侧 500（规矩 21）。本轮**不加新错误码**（用户裁决），处置登记为「将来翻成
    503/409，属并发预算那一轮」。今天量到它需要把 `innodb_lock_wait_timeout` 压到 2s——生产默认 50s
    长于任何网关超时，客户端先拿 504。**还有一件没做也没验**：`_has_duplicate` 的锁窗口含一次
    `store_raw` 的对象 PUT（键要 `document_id`，只能排在建行之后），与 `workers/hop_parse.py` 那处
    「不取 `FOR UPDATE`」是同一条取舍，这里有意接受。
  - **kb 行锚点那条退路判为不需要**（前提 4b 结案）：裁决点是「空结果集上的锁定读能否取到 gap 锁」，
    真库量到 **1205**（C5：空集锁定读挡住对面同摘要的 INSERT）。仓内此前只在唯一索引上量过这件事
    （`_find_grant` 那一次），非唯一索引上是第一次。**不预先写 `_lock_kb_anchor`**——写了它也没有
    用例能证它必要。
  - 两档真库量具：`tests/test_ingest_dedupe_mysql.py`（八格，逐格锁形状与错误号）与
    `tests/test_api_documents_race_rustfs.py`（三格，HTTP 面看见的是 500 而不是第二篇）。
    **它们不互相顶替**：前者拿 root 读 `performance_schema.data_locks` 但只作归因出处、不进仓库当
    量具（`kb` 用户没有 PROCESS 权限，1227），后者拿不到 errno。两格都**只写判据与量到的读数**——
    C3/C6 量到 1213，但那**不等于「死锁已排除」**（第四轮同一条口径）。
- `require_within_upload_cap` 从本包**公开**，是为了 `api/deps.py` 的有界读取复用同一处判据与同一句话
  ——413 的文案写两处会漂成「上传上限」与「解析上限」两种说法，而它们是两个不同的配置项。
### 激活只写两列，且只做首版（`services/ingest/activation.py`，2026-12-13 步 I）

导入链的最后一跳（`JobKind.INDEX`）的服务半边。它是 `DocumentVersion.is_active` 与
`Document.current_version_id` 的**唯一写者**——这两列此前在全仓零写者，只有
`tests/test_db_content.py` 手改，所以一篇文档在库里「算好了」而对外「不存在」。五条会被别的模块
踩到的口径：
- **同名不同义的两列，本跳都不写：`document.status` 与 `document.last_indexed_at` 仍是零写者。**
  「哪一版对外生效」与「这篇文档整体走到哪一档」是两件事。指针那条 UPDATE 的 SET 列集由
  `tests/test_ingest_activation.py::test_the_pointer_update_touches_no_other_document_column` 钉住
  （2026-12-13，变异 M15「顺手多写 `status=READY`」首跑**存活**就是靠这条补死的）：
  `DocumentStatus` 没有 `ready` 成员，SQLite 上多写这一列是**静默落一个枚举外的值**，真 MySQL 才炸成
  数据截断——本机不红的那种坏法。
