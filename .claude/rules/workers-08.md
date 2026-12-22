---
paths:
  - "tests/test_workers_chunk.py"
  - "src/kb/workers/hop_chunk.py"
  - "tests/test_indexing_chunks.py"
  - "src/kb/services/ingest/keys.py"
  - "src/kb/services/ingest/states.py"
  - "src/kb/services/indexing/vectorize.py"
---
# workers · 第 08 片（自动分片，内容逐字搬自 `workers.md`）

> 母文件 `workers.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


### CHUNK 推一档、排下一跳，并把块写成不可见（`workers/hop_chunk.py:build_chunk_handler`）

导入链路上第一个**排下一跳**的 handler，也是第一个「既读对象存储又写业务表」的（PARSE 写的是
version 的列，CHUNK 写的是 `chunk` 表的行）。链路上半截「谁写哪一列」的形状在这里第一次变成可执行的
东西，所以它的口径比 PARSE 更像契约——下面每条都对应 `tests/test_workers_chunk.py` 的一族用例。

1. **出口只有一档，就只写那一档，且先 `authorize` 再写。** `TRANSITIONS[CHUNK]` 的入口集是三档
   （`parsing / indexing / failed`，实测值取自 `entry_states(StatusWriter.CHUNK)`），出口集只有
   INDEXING，所以状态那条 UPDATE 的 SET 除 ORM 自动的 `updated_at` 只能有 `status`。写之前先
   `authorize(StatusWriter.CHUNK, before, INDEXING)`：判据住在 `services/ingest/states.py`，handler
   不复制一张迁移表，而**表改了 handler 没跟上时要炸成显式 bug**，不是静默写错档（变异「推档目标改
   `READY`」一次红 26 条，正是这条断言在起作用）。`require_entry` 与 `authorize` 不许合：前者挡
   **数据**的形状（409，可重放），后者挡**代码**的形状（`ValueError` → 500，是我方 bug）。
2. **`is_active=False` 是裁决，不是遗漏，而它的代价要有配对。** 块落住不等于可检索——可见性由 EMBED
   的 MySQL 侧结算整版翻（`services/indexing/vectorize.py` 口径 6），写块时就放行会让半版正文进检索。
   `Chunk.is_active` 的**列默认值是 True**，所以「忘了传」在这一列上没有形状，必须显式给。代价：一次
   CHUNK 重放会把已放行的行收回不可见（`chunks.py:_refresh_kept` 让行的可见性跟 target 走）；自愈靠
   同一次运行重排的 EMBED。**「收回」与「一定重排」必须钉在同一条用例里**（
   `test_a_replay_after_settlement_requeues_the_next_hop`），分开各自都成立、合起来才是不变式。
   这条与 `PARSING` 那处是同一族已认的有损项：`VersionStatus` 没有 `CHUNKING` 档，CHUNK 与 EMBED 共用
   `INDEXING`，后台读到这一档分不清「块写完了等向量」与「向量算到一半」——**两侧现在都落了**，
   账目在 `.claude/rules/ingest.md` 与 `services/ingest/states.py:TRANSITIONS`。
3. **桶名取自 version 行，与 PARSE 相反是有道理的。** `document` 侧没有 bucket 列（只有 `object_key`），
   PARSE 只能信注入；IR 的四个坐标（`ir_bucket / ir_object_key / ir_sha256 / ir_size_bytes`）都在
   `document_version` 上，缺任何一个报 409 而不是让桶侧报「对象不存在」——后者看的人以为 IR 被删了，
   实际是坐标从来没落住（空串与纯空白算缺，同一族理由见 PARSE 第 3 条）。`ir_size_bytes` 不能省：
   `load_ir` 的顺序是「先比长度、再比摘要」，没长度就读回一截被截断的 JSON，那一截**可能**刚好解得出
   一个缺节点的计划（`from_json_bytes` 只验结构）。**不重抄 `IrLocation.__post_init__` 的摘要格式校验**
   ——同一形状的判据写两处迟早只改一处（`services/ingest/keys.py` 的口径），代价是那条抛裸
   `ValueError`（→ 500 形状），已记在下面未收口。
4. **两条 UPDATE 各占一列，断言按「谁写这列」筛语句而不是按下标。** `chunk_count` 归
   `write_chunks` 回填（谓词只有 id + tenant，**不带 status 谓词**），`status` 归本跳（带入口集）。
   两条的先后是实现自由度，所以按 SET 列名解析语句；本步数的是「恰两条、`chunk_count` 是其中第二条」。
   回填那一条此前**信 rowcount**（违 CLAUDE.md 规矩 12），2026-12-12 改成回读比数 + 两支不互顶的
   reason（`version_missing` / `count_not_written`）——不修它，上面那句断言断的是一个已知会误判的形状。
5. **空计划判死，且闸住在 hop 而不是 `write_chunks`。** `ChunkNothingToIndexError`
   （`chunk_nothing_to_index`，422，**带** `is_permanent`）是永久族新增的第三个入库层成员，与
   `ChunkUnstorableError` 是**同族不同门**：那一条说「切出来了但装不进列」（处置：拆块或改配置），
   这一条说「根本没有东西可切」（处置：回头看内容本身，整篇只有标题 / 只有无 caption 的图片占位）。
   合成一个码，运维看到它时不知道手该往哪边动（规矩 10）。判永久失败的理由与 `ChunkUnstorableError`
   同一条：计划由 IR + 配置确定性算出，重跑必然撞同一个空结果。闸不放进 `write_chunks` 是因为那层
   今天**合法接受**空计划并落 0 行（`tests/test_indexing_chunks.py` 有一族钉着，`eval_seed` 依赖它），
   而「不许把 0 块的版本送去 EMBED」是作业链的口径。detail 里带分块层的 note 码而不是人读的话——
   `last_error` 会截文案（`ERROR_TEXT_MAX_LENGTH`），码是稳定的。
6. **排下一跳的幂等键轮次段取 `job.attempts`，不是 `FIRST_ATTEMPT`。** 写死第一轮会让「第 2 轮重切排出的
   EMBED」撞上第一轮那条**已经终态**的行，`enqueue` 回读旧行直接返回——表现是「重切跑了、向量没重算」
   且**零报错**。`services/ingest/keys.py` 那条口径（键只能由整数 id / 枚举 value 拼，
   `(tenant_id, dedupe_key)` 作用域）在这一跳第一次有生产调用方。快照计数取 `result.chunk_ids`
   （`write_chunks` 刚回读比过数）而不是 `len(plan.drafts)`；键名 `EXPECTED_CHUNKS_KEY` 从
   `handlers.py` 导入而不重抄字面串——生产者与消费者（`hop_embed._report_drift`）必须指向同一个键，
   抄两份会在改名时**静默断链**，而断链的表现是 EMBED 再也不报快照漂移，没有任何地方说它已经不看这个数。
7. **顺序是硬的：判档 → 取坐标 → 读桶 → 切分 → 落库 → 推档 → 排下一跳。** 反过来排的代价是本步
   实测出来的形状：把 `_queue_embed` 挪到推档之前，16 发变异里只有它**全绿存活**——因为两种排法的
   提交后终态相同（`runner.run_once` 抛出时回滚整个 unit of work）。补的断言是两支否决用例各一条
   `queued_embed_jobs(...) == []`，理由不是「让变异死」而是这句话本来就该由 handler 自己保证
   （「这一跳没落成就不排下一跳」此前只由别处的回滚兜着）。**同一事务内的先后不需要并发就能观察**，
   它不在下面那条「并发只能断语句形状」的排除之列。

留痕两族（重切账目 / 分块层 note）不互相顶替、也不 early-return，与 PARSE 第 6 条同一形状：
`reused / inserted / deleted` 三个数分开给（合成一个 EMBED 侧的账就对不上），note 逐条发因为
`ChunkNote.ordinal` 要指到具体哪一块超了索引舒适区。**首切不发重切痕**（既无复用也无删除），否则每篇
新文档自带一条噪声。两族 reason 的关键词刻意互斥（「重切」/「留痕」），测试按子串认族——共用关键词
就让「两族并成一族」这个变异没有形状可红（一发即红，2026-12-12）。

**并发那一维与 PARSE 同一取舍**：谓词挡覆盖断的是语句形状（WHERE 带 tenant + ` IN (` 且入口集取值
出现在绑定参数里），两条否决靠 `moved_under_the_write` 在同连接同事务注入——**窗口真、来源假**，
SQLite 的库级写锁让第二种来源结构上跑不起来（同上面心跳那一段的实测结论）。
