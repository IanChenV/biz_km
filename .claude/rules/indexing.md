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


> **本文件已于 2026-12-22 做分片**：正文逐字搬进同目录 `indexing-NN.md`，
> 分片理由与验证见 `docs/progress/context-optimization-2026-12-22.md`。**没有一句规矩被删除**，
> 只做「哪一片在什么路径命中时才进上下文」的切分。别处按小节名引用本模块时，按下表回到对应片。
> 重跑分片用 `.claude/tools/context_rules_split.py`，校验用 `.claude/tools/context_rules_check.py`。

## 分片索引

> 每行是「片名（字节，命中路径）→ 该片内的小节名」。小节名**逐字留在本文件**，
> 所以按小节名引用本模块的指针仍指得到这里；正文在箭头指到的那片，没有一句被删。
> 路径只列前 3 枚（那是该片最贴的几枚），全量以片内 `paths:` 为准。

- `indexing-01.md`（1631 字节，命中 `migrations/env.py`, `src/kb/services/mcp/**`, `src/kb/services/agent/**`，另 1 枚见片内）
  → 入库写路径与向量半边 / 入库写路径（`services/indexing`，P3-2 第一轮） / （`services/ / 同步 `Session`，不是 `AsyncSession`
- `indexing-02.md`（5743 字节，命中 `src/kb/core/errors.py`, `src/kb/vectorstore/schema.py`）
  → `config_digest` 由调用方显式传入
- `indexing-03.md`（5181 字节，命中 `tests/eval_seed.py`, `src/kb/llm/rerank.py`, `src/kb/api/wiring.py`，另 9 枚见片内）
  → 向量半边的跨层规矩（P3-2 第二轮：`llm/` + `services/acl/index_state.py` + `services/indexing/vectorize.py` + `workers/hop_embed.py`） / 判「向量可复用」只能读索引，不能读 `chunk.embedding_model` / `acl_version` 是物化主体集的指纹，不是时间序版本 / `document_acl` 的生产者是 P3-3 第一轮的 `services/acl/materialize.py` / 顺序是硬的
- `indexing-04.md`（5863 字节，命中 `src/kb/workers/*.py`, `src/kb/api/wiring.py`, `src/kb/llm/wiring.py`，另 2 枚见片内）
  → 结算不信任 rowcount / **`read_indexed_rows` 的 `DEFAULT_QUERY_PAGE_LIMIT = 16_384` / 409 一族走哪条结算通道不由本模块决定 / 业务事实取自库
  不取自 payload / 读侧的预算与档位（P6 第三轮 步 O：`llm/wiring.py:read_retry_policy_from_settings` + `api/wiring.py`） / 。
  后者是 `max_attempts=3`，读侧现值钉 / 重排也走这一条 / 只选 `profile_id` 一列 / `resolve_profile` 住 `api/` 不住 `services/`
- `indexing-05.md`（5118 字节，命中 `src/kb/workers/__init__.py`, `tests/test_ingest_hop_race_mysql.py`）
  → 逐跳谓词竞态的真库读数（P6 第四轮 步 U：`tests/test_ingest_hop_race_mysql.py`） / 不取 `FOR UPDATE` 不等于非阻塞。 / 状态谓词挡的是倒退，不是等待 / `_write_ir_columns` 的两支在真库上分辨力少一半（顶替发生在读视图层，不在分支层）。 / 外键的隐式父锁：没写过的列也会被挡。 / `write_chunks` 的交错撞法分三层，最先撞到的不是唯一索引。 / 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/indexing.md`「量具的 / 写任何「真连接并发」用例都要先处置量具本身：Session 工厂由调用方注入，钉并发要挂引擎的 connect 事件；三 / 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/indexing.md`「202 / 这一族仍未量的

- 别处按名指过来、而不在任何片首行的块内引导句：「2026-12-14 步 V 的 1213 读数与对本节的影响」→ `indexing-05.md`、「旧口径的否证原话与十一模块现量（Session 签名口径）」→ `indexing-01.md`、「量具的三笔口径与首跑读数」→ `indexing-05.md`。
