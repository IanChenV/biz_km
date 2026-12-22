---
paths:
  - "src/kb/workers/hop_chunk.py"
  - "src/kb/workers/hop_index.py"
  - "src/kb/services/acl/grants.py"
  - "tests/test_job_chain_closed.py"
  - "src/kb/services/ingest/intake.py"
  - "src/kb/services/documents/removal.py"
  - "src/kb/services/indexing/vectorize.py"
---
# ingest · 第 06 片（自动分片，内容逐字搬自 `ingest.md`）

> 母文件 `ingest.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/ingest.md`「真 MySQL 一档的改口沿革与逐模块覆盖现状」一节（2026-12-20 外迁）。
- 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/ingest.md`「步 K 以生产注册表为被测对象的用例与六轮实测序列」一节（2026-12-20 外迁）。
### 仍未落的（是范围不是遗漏）
- **激活已落（2026-12-13 步 I），但只做首版，索引侧没有降档能力。** 见上「激活只写两列」第 2 条：
  `ActiveVersionConflictError` 那条判死支今天在生产里走不到（`intake` 恒写 `version_no=FIRST_VERSION_NO`），
  它是「多版本替换尚未实现」的哨兵而不是路径。要放开它的前提是 `vectorstore/` 先有把版本级
  `is_active` 写回 False 的通路——**MySQL 降档投影不到 Milvus**，先放开这里只会造双真相。同理，
  版本级 `is_active` 从 True 降回 False 后索引侧看不看得见，本步不提供也没验。
- **`dispatch_acl_change` 有四个生产调用点（三个文件），五个 kind 全部注册。**
  清点归 `tests/test_job_chain_closed.py`（按 AST 数 `(文件, 函数)`，加一格它就红），本处只列身份：
  `workers/hop_index.py`（`VERSION_ACTIVATED`，步 I）、`services/ingest/intake.py`
  （`DOCUMENT_LEVEL_CHANGED`，步 K）、`services/acl/grants.py` 的 `add_grant` / `revoke_grant`
  （`GRANT_ADDED` / `GRANT_REVOKED`，2026-12-13 步 Q，口径 canonical 在 `rules/acl.md`）。
  受理那一格是**先决条件**而不是补充：`vectorize.py` 在烧第一颗 embedding 之前就要读 `document_acl`，
  而物化的唯一调用点在 INDEX 那一跳、INDEX 又要 EMBED 结算后才排——只有 INDEX 侧派发的形状是
  「CHUNK 成 → EMBED 409 退避 → 烧满 `max_attempts` 落 `failed` → INDEX 永远排不出来」。代价是
  `POST /v1/documents` 提交**四行**（document + version + 两条 job），对外契约的改法见 `docs/api.md`。
  剩下的派发入口只有一个未接：通讯录回调（P7）。授权写端那一对已于步 Q 落地，它当初要防的形状——
  「管理员撤了权，文档照旧可见」且不报错——正是它必须与 grant 写入**同一事务**派发的理由，
  判据与 `begin_nested` 的回滚实测在 `rules/acl.md`。
- **本包不管 `Chunk.is_active`（块级）**，别把它与上面那条版本级 `is_active` 混成一件事：块级由
  `write_chunks` 按 target 写（步 H 起恒传 `False`，`workers/hop_chunk.py` 口径 2），放行发生在
  EMBED 的 MySQL 侧结算（`services/indexing/vectorize.py` 口径 6）。两个 `is_active` 同名、不同表、
  不同写者，**顺序上版本级一定晚于块级**——把它当成一列来推理会得出「块跟着版本走」的错结论。
- **排点已补齐，代价是「首版主体集只能排一次」。** 受理侧那条 ACL 的 batch 是 `intake:{version_id}`，
  而 `enqueue` 对既有键**回读旧行直接返回**（不重置状态）——那一行一旦终态，同 batch 再派一次
  `DOCUMENT_LEVEL_CHANGED` 什么都不会发生。永久失败判死后运维重排 PARSE（`attempt + 1` 键）会重新
  排出 CHUNK / EMBED / INDEX，**但不会重排这条主体集**：那个重排端点今天不存在（见
  `rules/workers.md` 的「结算有四条通道」末段），真要接的时候这一条必须一起想清楚，否则表现是
  「重排之后 EMBED 又 409 一轮」且不指向受理侧那一行。用 version id 而不是 uuid 做 batch 正是为了让
  **去重命中支不重排**——同 sha 重传不建新 version，两个下游（PARSE 与 ACL）必须一起静默。
- **软删一次可以造出五枚死行，而上面那条「键永久」的代价因此有了第二个生产者**
  （2026-12-14 步 AC，`services/documents/removal.py` → `settle.discard_pending`）。
  此前 `rejected` 只有 worker 侧一个来源（runner 判永久失败）；现在 HTTP 删除也写它，
  于是**「删除 → 重传同一文件」这条路必然撞键**：去重谓词只看「同摘要 + 未软删」，
  而墓碑让那一行**不再命中去重**（`rules/ingest.md` 上面那条 `(tenant_id, kb_id, file_sha256)` +
  未软删），所以重传会新建 document 与新 version——**但旧文档那五条 dedupe 键仍是死的且永久占位**
  （`uq_ingest_job_tenant_dedupe_key` 不带删除语义）。今天的形状是安全的：新文档的新 version id
  必然不同，键派生自 `(kind, document_id[, version_id])` 因此不撞。
  **会撞的那一天是「恢复」**：回收站若把同一篇文档翻回未删并重排 PARSE，
  `enqueue` 会回读到那枚 `rejected` 旧行**直接返回、不重置状态**——
  「恢复了但什么都没跑」且零报错，正是上面「首版主体集只能排一次」的同一个机制换生产者。
  所以恢复那一轮必须先给 `attempt + 1` 那族键一个出口，别指望 `discard_pending` 反向可逆
  （它只 `PENDING → REJECTED`，**没有**任何回退通路，这是设计：终态不可回退）。
- **注册之后，常驻 worker 一启动就会吃历史 pending。** `claim_next_jobs` 的 `kinds` 取注册表键集，
  此前 PARSE / CHUNK / INDEX 的 pending 行只是在库里烂掉，现在它们是可领的了——`eval_seed` 灌的行、
  隔离栈残留的行，`make worker` 第一轮就会开始真跑。**上线前必须先清点 `ingest_job`**（这条写在
  `docs/progress/p6-round2-readings.md` 的「步 K 的读数」里，属上线动作而不是本步实现）。
- 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/ingest.md`「整链已在真依赖上跑通（步 L 的 L1，领取序与档位序真库读数）」一节（2026-12-20 外迁）。
