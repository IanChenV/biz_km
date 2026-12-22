---
paths:
  - "tests/eval_seed.py"
  - "src/kb/llm/rerank.py"
  - "src/kb/api/wiring.py"
  - "src/kb/workers/handlers.py"
  - "src/kb/workers/hop_embed.py"
  - "src/kb/workers/hop_index.py"
  - "src/kb/services/ingest/intake.py"
  - "src/kb/services/retrieval/ask.py"
  - "src/kb/services/acl/principals.py"
  - "src/kb/services/acl/materialize.py"
  - "src/kb/services/acl/index_state.py"
  - "src/kb/services/indexing/vectorize.py"
---
# indexing · 第 03 片（自动分片，内容逐字搬自 `indexing.md`）

> 母文件 `indexing.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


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
