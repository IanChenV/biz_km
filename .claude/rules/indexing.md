---
paths:
  - "src/kb/services/indexing/**"
  - "src/kb/llm/embeddings.py"
  - "src/kb/vectorstore/client.py"
  - "tests/test_indexing*.py"
  - "tests/test_llm_embeddings.py"
  - "src/kb/workers/hop_embed.py"
  - "src/kb/services/acl/index_state.py"
  - "tests/test_services_indexing_acl_sync.py"
---

# 入库写路径与向量半边

> 跨模块硬规矩与「改什么先读哪份」的索引表在全局 `CLAUDE.md`，本文件只放该模块的口径与实测出处。原始全文快照：`docs/archive/CLAUDE.md.2026-12-12.md`。

### 入库写路径（`services/indexing`，P3-2 第一轮）

这一层是 ORM 之前最后一站。**「只有 `indexing` 的签名里能出现 `Session` 与模型类」是旧口径，
已不成立**：实测 `acl/{index_state,materialize}`、`agent/context`、`generation/answer`、
`indexing/{chunks,inventory,vectorize}`、`retrieval/{citations,citations_rows,principals}`、
`ingest/intake` 共十一个服务模块都收 `session: Session`，且全仓**没有**任何 AST 门禁执行那句话。
准确形状是：`Session` 与 ORM 模型允许出现在**服务层**（`services/**`），而 `chunking` /
`parsing` / `evaluation` 三个纯函数层不得出现（分块层刻意不允许，理由见 `.claude/rules/chunking.md`）。两条已定的边界：

- **同步 `Session`，不是 `AsyncSession`**。理由不是省事：`aiosqlite` 未安装（`uv.lock` 零命中），
  异步 DB 代码在现有 `db_session` fixture 上一行都跑不了，与本轮「每行新代码真跑真断」直接冲突；
  入库天然是独立 worker 进程，`Settings.mysql_sync_dsn` 已存在（`migrations/env.py` 在用），
  `pymilvus.MilvusClient` 本身也是同步客户端。**HTTP 侧也走同一条同步通路**——`core/db.py` 的
  异步四件套已在 P6 第一轮删除（`core/db_sync.py`），全仓只剩一条 Session 装配；`aiomysql`
  从直接依赖退场是本轮里程碑 E。翻案条件写在 `indexing/__init__.py` 与 `core/db_sync.py` 的
  docstring 里（装 aiosqlite **且**服务层签名改异步，两处一起动），别把它当疏漏「顺手修成 async」。
- **`config_digest` 由调用方显式传入**，写路径不 `ChunkConfig.from_settings`：后者会把
  `Settings` 拽进服务层，正是分块层那条边界的反面。构造期用 `_SHA256_HEX_RE` 钉 64 位小写十六进制
  （写坏它等于把重切闸换成噪声：大写或短串永远不等于任何 `digest()` 的输出，那批行会被反复判成
  「需重切」，而没人能看出是谁写坏的）。

写入语义是**前缀复用的 reconcile，不是整批替换**。决定性理由不是性能，是主键：
`vectorstore/schema.py` 的 Milvus 主键就是 `chunk.id`（`auto_id=False`），而
`ingest_job.attempts/max_attempts` 意味着重跑是常态路径——整批替换会让内容一字未变的分块换掉
主键，派生索引里那批向量立刻变成对不上号的孤儿。`reused_ordinals` 与 `inserted_ordinals` 分开返回
也是同一条：前者是 P3-2b 的「这几行不必重新 embed」，后者是「这几行要算向量」，混成一个数就都没了。
`text_sha256` 在这里第一次被当**行身份**消费，但命中只说明向量对得上正文，**不说明元数据没变**
（改一次 `path_separator` 只重写 `section_path` 一列，而它恰恰不入 digest），所以命中行仍要就地
UPDATE 非文本列——只回写 `ordinal` / `text` 之外的列（`_IDENTITY_COLUMNS`），否则一次「元数据刷新」
在 binlog 里变成整行改写，重切排查时看不出谁真的变了。父链分两侧看：分块引擎 v1 **恒置
`parent_ordinal=None`**（P3-1 那句「本轮恒为 None」说的是引擎，不是列的能力），而写路径按**有父链**
实现、由用例真跑两遍协议，别因为引擎暂时不产出父子就把第二遍当死代码删掉。

**「按 ordinal 降序 delete 能保住父链」这条已被本机实测推翻（2026-12-08）**：同一 mapper 的多条
`session.delete` 会被 unit of work 合成一次 executemany，发射顺序由 SQLAlchemy 决定而不是我请求的顺序
（实测两条 `DELETE FROM chunk WHERE chunk.id = ?` 的 params 是 `[(3,), (4,)]`，即插入序，与写的
`reversed()` 相反）。真正的保障是 `parent_ordinal < ordinal` 加上「保留段是前缀」：删除段内部的
瞬时 `SET NULL` 只落在紧接着同批删掉的行上，保留行一条都碰不到
（`test_deleting_the_tail_never_touches_a_kept_row_parent` 断的是这个结果，放宽那条不变式它就会红）。
但**先 flush 删除再插入**仍是必须的：`uq_chunk_version_ordinal` 立即生效，而新行的 ordinal 与被删段重叠，
不能指望 unit of work 自己把 DELETE 排到 INSERT 前面。

事务边界属于调用方（只 flush 不 commit，worker 要把写块与记 job 进度放进同一个 unit of work）；
`DocumentVersion.status` / `indexed_at` **不碰**——本轮写完只是「块落住了」，就绪要等 embedding
与 upsert 之后判定。不可入库的块整版拒收（`ChunkUnstorableError`，422），不摘块：`ChunkPlan`
要求 ordinal 从 0 稠密，摘一块就破坏稠密性且节点覆盖不再完整。版本行不存在/跨租户/库里 ordinal
不稠密都报 `ChunkWriteStateError`（409，与 `storage.load_ir` 的「两侧不一致指向该修的那一侧」同族）。

**枚举列的读路径是一条跨层规矩（2026-12-08 在 indexing 与 retrieval 各撞一次）**：`enum_column`
读路径把 `Enum` 结果处理器挂在**行加载期**，取值落在枚举外的下场**分方言**（canonical 是
CLAUDE.md 规矩 11，2026-12-14 步 W 真库读数把它从一句话拆成两支；此前这里写的「就抛裸
`LookupError`」只对 SQLite 成立）：SQLite 抛裸 `LookupError`（`sqlalchemy/sql/sqltypes.py:1895`）
而 `core/errors.py` 只映射 `AppError`——用户侧是 500「未知异常」，worker 侧是一条没有「这是数据坏了」
形状的失败，**它挡不住任何 fail-closed 分支，因为它比那些分支更早发生**；真 MySQL 由
`mysql.ENUM` 把成员外的值**静默折成空串**（`sqlalchemy/dialects/mysql/enumerated.py:96-104` 明写放过空串），
零报错、拿到一个不等于任何档位的 `""`——**比 500 更坏**，因为 fail-closed 分支不是「更早发生」，
而是**根本不发生**（走进「谁都不匹配」那条 else 或直接什么都判不到）。脏值进库有两条真路径，都不必假设：SQLite 侧 `Enum` 默认不生成 CHECK
（实测建表 DDL 里没有）；MySQL 侧列定义虽是 ENUM 且 strict 拒非法值，但**枚举成员被删或改名**后
旧行立刻落在代码枚举外——回滚一次部署即可复现。三种出路按需要多少列来选：
**逐列取数**（`select(Model.a, Model.b)` 不碰枚举列）、`type_coerce(col, String())` /
`cast(col, String())` 拿原始串再自己判读（`citations_rows.py` 与 `_require_readable_enums` 都是这条），
或**别读**（deferred 列，但注意随后 `setattr` 会触发一次延迟加载，把炸点搬到 flush）。
`indexing/chunks.py` 的 `_require_readable_enums` 是「必须整实体加载」时的标准做法：加载**之前**
按 mapper 元数据推导出所有 `Enum` 列（实测当前只有 `kind`），一条 `NOT IN` 谓词把脏行报成 409 并
指出 ordinal。三条要记住的口径：谓词里的合法取值取 `col.type.enums`（就是 `values_callable` 落出来
的那串），别再抄一份 `ChunkKind` 成员表；`NULL NOT IN (...)` 是 UNKNOWN，可空枚举列的 NULL 不会被
误捞，而 `None` 过结果处理器本来也不报错；报错 `message` 不回显库里的原始串、原始串只进 `detail`
（`detail` 仅进日志，见 `errors.py`）。

### 向量半边的跨层规矩（P3-2 第二轮：`llm/` + `services/acl/index_state.py` + `services/indexing/vectorize.py` + `workers/hop_embed.py`）

`llm/` 在这一轮第一次有消费者，但**只有两个文件**（`services/indexing/vectorize.py` 与
`workers/hop_embed.py`，后者原名 `workers/handlers.py`，P6 第二轮步 H 一并拆成「一跳一份」）；
`api/` 在那两轮仍没有。**这句到 2026-12-13 步 O 起过期**：`api/wiring.py` 现在直接 import
`llm/{chat,embeddings,rerank,wiring}` 四个模块，是 HTTP 侧唯一的 `llm/` 消费点（判据是「装配期一个
客户端都不开」，见 `rules/http-entry.md` 的步 O 一节），读侧的 `RetryPolicy` 也在那里翻（下面读侧
一节）。P4 两轮之后 `llm/` 又多了三个消费者——
`services/retrieval/ask.py`（查询向量）、`llm/rerank.py`（重排通路，见 `.claude/rules/generation.md`）、
`services/generation/`（流式生成，同一节）。下面按「写错会静默出错」排序，每条的完整推理在对应模块的 docstring 里，这里只留跨层的那一面。

- **判「向量可复用」只能读索引，不能读 `chunk.embedding_model`**。`indexing/chunks.py` 的
  `_refresh_kept` 对复用行也重写那一列，它记的是「这行该用哪个模型」，不是「索引里那批向量是谁
  算的」——换模型时 MySQL 一侧先说假话，而 `write_chunks` 的 `_divergence_point` 只比
  `text_sha256`，换模型照样报 reused。谓词因此是索引行的 `(embedding_model, text_sha256)`。
- **`acl_version` 是物化主体集的指纹，不是时间序版本**：`acl_version_of` 取
  `sha256("\n".join(f"{len(ref)}:{ref}"))`（**逐条长度前缀**，否则 `{"ab"}` 与 `{"a","b\nc"}`
  同指纹）的前 15 个十六进制位（60 位，稳落 int64，不会因为符号位变负数）。
  用 `count + max(updated_at)` 会让「同一份集合被重算一遍」记成版本变了（时间戳必然更新），
  触发无谓的索引重写——而 `acl_version` 的用途恰恰是等值比较。principals 的拼串**只走**
  `services/acl/principals.py:principal_ref`：在索引层自己写 `f"{t}:{r}"` 会与查询侧
  `retrieval/citations_rows.py:materialized_principals` 分叉成两套拼法，两套都不报错，表现是
  「所有人都查不到」。RBAC 两轴统一落地时改 `index_state.py` 这一处（角色进主体集后，
  「物化集指纹还算不算版本」要重判）。
- **`document_acl` 的生产者是 P3-3 第一轮的 `services/acl/materialize.py`**（此前全仓零写入点，
  所以「EMBED 读不到主体就 409」是那条缺口的症状；缺的是**入口**——`dispatch_acl_change` 在
  2026-12-13 步 I 之前零生产调用方；同日步 K 起有**两个**且都真能被领到——`workers/hop_index.py`
  （`VERSION_ACTIVATED`）与 `services/ingest/intake.py`（`DOCUMENT_LEVEL_CHANGED`，受理同一事务）。
  后一个是本层能跑通的**先决条件**：不接它，一篇新文档的 EMBED 必在这里 409（物化点在 INDEX 那一跳，
  而 INDEX 要 EMBED 结算后才排）。P6 授权 REST 与 P7 通讯录回调仍必须调它，
  见 `.claude/rules/acl.md` 与 `.claude/rules/ingest.md`）。
  仍然成立的两句：「没物化过」与
  「权限被清空」在 `read_acl_index_state` 里同形、都报 409；空主体集**不写空数组**——空数组让整版块
  对所有人静默失踪，它的正确处置是 `delete_by_document` 摘行。
- **顺序是硬的**：守卫（含全部校验，排在 `ensure_collection` 之前）→ 读 MySQL 现状（逐列 +
  `cast(..., String())`，避开 `enum_column` 行加载期那一支——SQLite 抛裸 `LookupError`、
  MySQL 静默给空串，见上面那条跨层规矩）→ 读 ACL →
  `read_indexed_rows` → 分批 `embed_batch` → 分批 upsert（`is_active=False`）→ 删 stale →
  **放行前重读主体集（口径 9，见 `.claude/rules/acl.md`）** → 重写落后的 principals → `activate_chunks` →
  同一个 MySQL unit of work 里翻 `chunk.is_active` 并置 READY/`indexed_at`（只 flush，提交仍在
  `run_once`）。可见性放行必须是最后一次索引写，反序会让一次失败的删除留下一批可见的孤儿行。
  **守卫阶段的 409 不产生任何索引副作用**这句话只适用于前半段：口径 9 的重读排在 upsert 之后，
  它报的 409 会留下一批 `is_active=False` 的行——不放行就召不回，方向安全，下一次 ACL_RECOMPUTE
  的 emptied 分支按文档摘掉它们。`DocumentVersion.is_active` 不碰——「向量算完了」与
  「这一版对外生效」是两件事。**「结算成功后排 INDEX 那一跳」也不在本层**（2026-12-13 步 K 定案，
  排点在 `workers/hop_embed.py:_queue_index`）：`vectorize_version` 有三个调用方（EMBED handler、
  主链用例、`tests/eval_seed.py`），排点进 `_settle` 会让评测种子一次灌进几百条 pending INDEX，
  并把作业链口径塞进一个全绿的索引写入层——本包至今零 `workers/*` import。
- **结算不信任 rowcount**：本格原先那句「MySQL(pymysql) 的 UPDATE rowcount 是**改变**行数、
  SQLite 的是**匹配**行数，上线第一次『值本来就都对』的重放（改变 0 行）就报结算没落上」
  **半对半错，2026-12-16 步 C' 改口**：括号里那个 `pymysql` 报改变数是对的，
  但**生产通路不经过裸 `pymysql`**——SQLAlchemy 的 MySQL dialect 在连接期硬 OR 进
  `CLIENT.FOUND_ROWS`（`sqlalchemy/dialects/mysql/base.py` 的「rowcount Support」一节自陈
  「standardizes … number of rows matched」「This setting is currently hardcoded」，
  `connect_args` 摘不掉），两侧报的都是**匹配数**，所以那一次重放在本仓通路上报 1 而不是 0。
  **处置不变、理由换成三条**：`rowcount` 答的是「匹配了几行」而不是「本轮做了多少事」；
  它是逐语句的，bulk UPDATE 之后还要自己拼归属；而同一台库上裸 `pymysql` 与 mysql 命令行
  报的是**改变**数——照它记账的实现在排障现场复现不出那个数。
  所以 `synchronize_session=False` 的 bulk UPDATE 之后必须回读一次再判定。`plan_vector_sync` 是
  纯函数且**不看 `is_active`**（可见性归翻列结算，拿它当重嵌依据等于每次中断都重烧整版）。
- **`read_indexed_rows` 的 `DEFAULT_QUERY_PAGE_LIMIT = 16_384` 是数据丢失哨件**：返回条数等于上限
  就抛 409，因为静默截断会让编排把「没读到的行」当成「索引里没有的行」，于是边重嵌边把还活着的行
  判成 stale 删掉。`activate_chunks` / `delete_chunk_ids` 用同一个常量挡单次入参规模。服务端 `query`
  的分端口径**未实测**，这个数只是防御性的。
- **409 一族走哪条结算通道不由本模块决定**：「永久失败立即判死」的通道已在 P6 第二轮步 F 落地
  （`settle.abandon` → `JobStatus.REJECTED`，判据挂在 `AppError.is_permanent` 而不是 `http_status`），
  本模块只管抛对错误类，逐类该判死还是退避重跑由结算侧统一裁决。通道本身、永久集合的哨兵
  （「`ConflictError` 等不许挂标记」）与本模块那几条 409 的归类，见 `.claude/rules/workers.md`
  的「结算有四条通道」一节，本文件不重抄。
- `workers/hop_embed.py` 落在事务配额表的默认 `(0, 0)` 上（不 commit / 不 rollback），也落在
  `workers/*.py` 的 Settings 禁 import glob 里——所以 `build_embed_handler` 收标量参数
  （`collection` / `embedding_model` / `embedding_dim` / `retry`），把 Settings 翻成标量是注册点
  （P6 入口脚本）的事。handler 只读 job 的三个坐标（tenant / document / version），**业务事实取自库
  不取自 payload**（排队之后分块可能被重切、授权可能被改）；`payload` 里的 `expected_chunks` 只用于
  对账留痕，走注入的 `on_drift`，不参与判定，也不在本模块 import logging。

### 读侧的预算与档位（P6 第三轮 步 O：`llm/wiring.py:read_retry_policy_from_settings` + `api/wiring.py`）

写侧那套值对象不能直接搬到读路径，两条都是「漏了不报错、只是变慢或变多」的形状：

- **读侧必须用 `read_retry_policy_from_settings`，不复用 `embedding_retry_policy_from_settings`**。
  后者是 `max_attempts=3`，读侧现值钉 **1**（模块级 `_READ_MAX_ATTEMPTS`，**刻意不新增 Settings 键**：
  这个数的正确取值不按部署而按「有没有人在等」，做成可覆盖等于给一个能把 `/search` 从
  60s 拉到 180s 的旋钮，而没有任何文档说得清「什么时候调到 3 是对的」）。等待上界的算术是
  `spec.timeout_seconds × max_attempts + 退避`，按写侧现值约 180 秒才落到 BM25 兜底——那句命令
  住在 `services/retrieval/ask.py` 的模块 docstring。**`max_attempts=1` 时退避曲线走不到**，
  仍然把 `llm_retry_base_ms/cap_ms` 传进来是为了「有人抬次数时曲线跟着现有那套」，不在读侧另发明一条。
  入口级 deadline 今天做不了：`TimeoutPolicy.total_budget_seconds` 全仓零消费者。
- **重排也走这一条**（`api/wiring.py:make_reranker`）。`rerank_retry_policy_from_settings` 的默认
  2 跳对写侧仍是对的——读路径上重排是可选修饰，失败退回融合序，多烧一跳是把答案推后 8 秒。
- **`profile` 只能由 `api/wiring.py:resolve_profile` 显式传给 `retrieve_by_text(profile=...)`**。
  漏传不报错，表现是「某个库把最终条数调成 3，线上仍交 5 条」，且全程没有一处会说这件事
  （`ask.py` 那句「P5 评测与压测按全局默认跑是特权」是反向的许可，端点照抄就是 bug）。
  三件已定的口径带 `resolve_profile` 的 docstring：带 `tenant_id` 谓词（读的是配置，索引表达式
  挡不住）、多库取**最宽**而非平均或「先写先用」（后者随 `kb_ids` 顺序变，违反检索层确定性）、
  档位行缺失回落默认而不是抛（SQLite 默认不强制外键）。**只选 `profile_id` 一列**是规矩 11：
  `knowledge_base` 有 `status` 枚举列，整实体加载会在行加载期先撞上规矩 11 那一支
  （SQLite 裸 `LookupError` ⇒ 500，MySQL 静默空串 ⇒ 判不到档位且零报错）。
  `ModelProfileRecord.is_enabled` **今天不判**——它全仓零写入点，所以「停用的档位仍生效」在生产上
  不可达；接档位写端那天必须回来判，并一起决定「停用是回落默认还是 409」。
- **`resolve_profile` 住 `api/` 不住 `services/`**：`ask.py` 刻意不收 `Session`（那层的 `profile`
  是调用方已解析好的值对象），把解析塞进去等于给检索入口开一条通往 ORM 的路。

### 逐跳谓词竞态的真库读数（P6 第四轮 步 U：`tests/test_ingest_hop_race_mysql.py`）

`workers/__init__.py` 文件头那句「SQLite 静默丢掉 `FOR UPDATE SKIP LOCKED`」意味着**并发在替身级结构上
不可能发生**——`test_workers_chunk.py` 因此整族排除并发那一维，改用 `moved_under_the_write`
在 UPDATE 与回读之间注入窗口（「窗口是真的，来源不是」）。2026-12-14 第一次把来源换成真 InnoDB
（两条真连接、真行锁、真读版本）。五笔要记住的：

- **不取 `FOR UPDATE` 不等于非阻塞。** `hop_parse` / `hop_chunk` 都不取锁（设计取舍，不是漏），
  但写者的 UPDATE / INSERT 照样在别人未提交的 X 锁上**等满** `innodb_lock_wait_timeout`：
  实测 2.03s / 2.02s 后 `OperationalError (1205, "Lock wait timeout exceeded")`（生产默认 50 秒，
  测试压到 2 秒防挂死）。所以「这一跳没取锁所以不会被并发卡」是错话，**等待是默认行为**。
- **状态谓词挡的是倒退，不是等待**——两件事，别合成一句「有谓词就安全」。行锁到手后 MySQL 会
  **重新求值** WHERE，故并发推进后 B 的 `status IN (入口集)` 匹配 0 行（`rowcount` 在此不可信，
  回读才判定，规矩 12），库里一个字节都不是输家写的。
- **`_write_ir_columns` 的两支在真库上分辨力少一半（顶替发生在读视图层，不在分支层）。** 并发推进
  若在 B 的读视图建立**之后**才提交，B 的普通 SELECT 仍看见旧档位，于是报 `ir_not_ours`
  （「该去查谁绕过状态机」）而正确说法是 `status_advanced`（「档位被推走了，等一等」）。
  这是规矩 10「码之间不许互相顶替」的一个**实测例外**：分支顺序没错，喂给它的数据是旧的。
  写侧安全，错的只有分诊方向；要拿新档位只能 `FOR UPDATE` + `populate_existing`（规矩 15），
  而本跳刻意不取锁。**不改判据**，本轮只记账。
- **外键的隐式父锁：没写过的列也会被挡。** 一条**未提交**的子行 INSERT 会在被引用的父行上取锁，
  于是开着不提交的 PARSE 事务（它只写 `document_version` 七列 + 一条 `ingest_job`）挡住了
  `UPDATE document SET file_sha256 …`——实测等 2.05s 后 1205，回滚同一语句 0.025s 通过。
  2026-12-14 从 `information_schema.key_column_usage` 数出的全集是七条，其中
  **`fk_document_current_version` 与 `fk_document_version_document_id` 让 `document` 与
  `document_version` 互为父子**：`activation.py` 那句「全局锁序 `document → document_version`」
  只是两元，`chunk` / `acl_grant` 从没出现在任何锁序叙述里（计划里说的「未成文半截」）。
  **后果不是死锁而是分叉**：`store_raw` 在那条 UPDATE 之前，回滚够不到桶 ⇒ 桶里是新字节而
  `file_sha256` 是旧摘要，此后 `load_raw` **恒 409**（实测：长度过、摘要不过）。今天产不出这形状
  （`intake` 恒 `version_no=FIRST_VERSION_NO`，没有第二版的写路径），属「同一文档重传成新版本」那一天。
- **`write_chunks` 的交错撞法分三层，最先撞到的不是唯一索引。** 两条连接写同一批 ordinal：
  先等锁（1205）而不是 1062；若 B 的读视图在 A 提交前建立，B 按「库里一块都没有」算 reconcile，
  等 A 释放后**插入**才撞 `uq_chunk_version_ordinal`（1062）——这是全清单最硬那一格的第一次读数，
  **只测不修**。输家重放同一份计划则是全复用（实测 `reused=2 / inserted=0`，主键一字不动），
  因为 reconcile 在新读视图下认得出那些行。三条都到替身级之外了，但**不主张**在生产 50 秒
  锁超时下也不会撞——那只是把等待拉长。

量具本身有三笔口径（写下一条真连接并发的用例都会再踩）：`NullPool` 下 `commit()` **真的关掉连接**，
所以 `set session innodb_lock_wait_timeout` 挂在 Session 上活不过第一次提交（首跑实测：本该两秒返回的
1205 等了二十几秒）——要钉它得挂引擎的 `connect` 事件；用例里的 `.close()` 写在函数体末尾，
中途失败就执行不到，未关的 Session 是一条活连接挂着未提交事务，下一格的清场 DELETE 会等满锁超时
（首跑 7 格跑成 306 秒）——登记在案、teardown 统一收尾；`storage.on_ir_stored` 递的是对象键，
直接接 `threading.Event.set` 会在 `put_object` 里抛 `TypeError`，红话指向「交错没摆出来」而真因在量具上。

**1213 环形等待在 2026-12-14 步 V 量到了**（`tests/test_ingest_hop_race_mysql.py` 第 9 格）：反序者不是
ACL 作业而是 **PARSE 自身**，且判据要按错误号（1213 与 1205 同为 `OperationalError`）——
归因与逐条读数在 `rules/ingest.md` 的「激活只写两列」末尾，本处只留对本节的影响：**上一段那批「全是单向
等待」的格子不是没成环，而是成环要第三支写者**（两个生产函数各按自己的次序跑），别把「本轮没量到」
读成「这条路径不存在」。

**这一族仍未量的**（范围，不是遗漏）：
「CHUNK 把块翻回不可见 → EMBED 结算翻回可见」那个窗口的**长度**在本档只能证「提交前另一条连接
一件都看不见、提交后同时看见」，真 EMBED 结算那一半属 `*_server.py`；两个常驻 worker 进程下的
PARSE / CHUNK 体内并发未证（步 T 的子进程跑的是别的 kind，见 `rules/workers.md`）。
