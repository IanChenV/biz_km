---
paths:
  - "src/kb/core/errors.py"
  - "src/kb/vectorstore/schema.py"
---
# indexing · 第 02 片（自动分片，内容逐字搬自 `indexing.md`）

> 母文件 `indexing.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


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
