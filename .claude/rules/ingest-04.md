---
paths:
  - "src/kb/core/errors.py"
  - "tests/test_workers_index.py"
  - "src/kb/workers/hop_index.py"
  - "src/kb/vectorstore/client.py"
  - "tests/test_core_error_permanence.py"
---
# ingest · 第 04 片（自动分片，内容逐字搬自 `ingest.md`）

> 母文件 `ingest.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **只做首个版本生效，且今天生产产不出反例。** 同文档另有 active 版本 →
  `ActiveVersionConflictError`（码 `active_version_conflict`，409 **且**带 `is_permanent`）。判永久
  的理由挂在类上而非状态码（`core/errors.py` 基类那句「409 一族都该判死」是错的，本码是它的**反例**
  而不是成员）：现役位被兄弟占住不会因退避而消失，重跑第几次读到的都是同一行。它与
  `StateConflictError`（同为 409 而**可重试** = 等租约）分列两侧，是
  `tests/test_core_error_permanence.py` 那条「同码两侧仍需各一」的活样本。之所以只做首版：索引侧
  `is_active` 只有「置真」一条路（`vectorstore/client.py:activate_chunks`），MySQL 的降档**投影不到
  Milvus**，就地换版会得到「MySQL 说新版生效、召回的是旧版」。所以接「重新导入产生 v2」那天要**先补
  索引侧的降档**，而不是先放开这里——这条登记在下面「仍未落的」。
- **`document_version.status` 从此有两个写者，靠迁移表按写者点名兜住。** EMBED 的 `_settle` 写
  `INDEXING→READY`，本跳写 `STALE→READY`（`INDEX` 仍是唯一能走那条边的写者）。两条边互不相交，读表
  就知道是谁写的（口径 6「状态列只有一个写者时它才是可解释的」在这里的第一次例外）。配套的两条硬形状：
  入口是 READY 时**只**写 `is_active`（自环不重述 status），入口是 STALE 时**一条** UPDATE 同时写
  `status` 与 `is_active`——分两条就不是原子的，而 `retrieval/citations.py` 明写 `status` 不参与判定，
  「档位 STALE 而已放行」那种分裂行**不打报错**，只在后台显示成「这一版没生效」。两支各有用例
  （`test_the_activation_writes_status_and_the_flag_in_exactly_one_statement` 等，2026-12-13）。
- **零索引 RPC，因此规矩 13（索引侧读要显式 `Strong`）在这一跳根本不适用。** 主体集与索引行的同步是
  ACL_RECOMPUTE 那一跳的事，由 `workers/hop_index.py` 在同一次事务里派发。这不是「还没接」而是设计
  声明，形状由 `tests/test_workers_index.py::test_the_handler_takes_no_object_store_or_vector_client`
  钉住（参数表里没有 `client` / `bucket`）。「激活」这个名字很容易让人以为它顺手要翻索引。
- **`replayed` 需要两个事实同时成立，且取自写前读。** `slot.is_active and pointer_before == version`
  ——只看 `is_active` 会把「上一轮只写了一半」说成重放，那一轮的指针就永远没人补了。判据一律是回读
  而不是 rowcount（规矩 12）。此处原先写的是「`values(is_active=True)` 对一行本就 active 的记录，
  MySQL 报改变 0 行、SQLite 报匹配 1，所以照计数判重放在两种方言上是两个答案」——
  **那个方言归因 2026-12-16 步 C' 撤掉**：经本仓通路（SQLAlchemy 的 MySQL dialect 连接期硬 OR 进
  `CLIENT.FOUND_ROWS`）两侧报的都是匹配数，那一次重放在本仓通路上同报 1，
  **裸 `pymysql` 才报 0**，所以差别在管子而不在方言（机制与完整理由的 canonical 在
  `rules/indexing.md`「结算不信任 rowcount」那一格）。**判据不变**：`replayed` 取自写前读，
  因为计数无论报哪个数都不回答「这一轮有没有真做事」。全局锁序是
  `document → document_version`，与 `materialize_document_acl` 内部同序（两处都对该 document 行取
  `FOR UPDATE`，同事务重入安全）；反过来排会与并发跑动的 ACL 作业形成环形等待。
- 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/ingest.md`「全局锁序未成文的另一半有了读数（2026-12-14）」一节（2026-12-20 外迁）。
- 反向顺序在库里是可达的，别按「先取 A 后取 B」推断安全；逐格交错读数在 `docs/progress/rules-readings/ingest.md`「全局锁序未成文的另一半有了读数（2026-12-14）」一节。
