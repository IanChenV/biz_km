---
paths:
  - "src/kb/services/ingest/**"
  - "tests/test_ingest_*.py"
  - "tests/documents_api_support.py"
---
# 导入链的状态机、幂等键与受理层


> **本文件已于 2026-12-22 做分片**：正文逐字搬进同目录 `ingest-NN.md`，
> 分片理由与验证见 `docs/progress/context-optimization-2026-12-22.md`。**没有一句规矩被删除**，
> 只做「哪一片在什么路径命中时才进上下文」的切分。别处按小节名引用本模块时，按下表回到对应片。
> 重跑分片用 `.claude/tools/context_rules_split.py`，校验用 `.claude/tools/context_rules_check.py`。

## 分片索引

> 每行是「片名（字节，命中路径）→ 该片内的小节名」。小节名**逐字留在本文件**，
> 所以按小节名引用本模块的指针仍指得到这里；正文在箭头指到的那片，没有一句被删。
> 路径只列前 3 枚（那是该片最贴的几枚），全量以片内 `paths:` 为准。

- `ingest-01.md`（6395 字节，命中 `src/kb/workers/runner.py`, `src/kb/workers/hop_chunk.py`, `tests/test_ingest_states.py`，另 4 枚见片内）
  → 导入链的状态机、幂等键与受理层 / 迁移表按写者点名，改表必红一次（`services/ingest/states.py`） / 不是 job / 的形状（409 `StateConflictError`），`authorize` 挡 / 每一跳的入口集含它自己的出口值（自环）是表的内容，不是注释 / 自环只覆盖「同跳重放」，不覆盖「把已放行的档位推回去」（2026-12-14 补的用例） / 已认的有损项（P6 第二轮的范围，不是遗漏） / 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/ingest.md`「步 H 落 / `INDEX` 是唯一能写 `STALE → READY` 的写者（回滚到旧版本只有这条边能走）；刻意没有 `(STAL / 本模块不兜脏枚举值 / 四跳的键只在一处拼（`services/ingest/keys.py`） / 形状是 `{kind}:{version_id}:a{attempt}`。`ACL_RECOMPUTE` 的键由 `se / 只能取自 job 行
- `ingest-02.md`（5267 字节，命中 `src/kb/core/config.py`, `src/kb/services/ingest/intake.py`, `tests/test_knowledge_bases_mysql.py`）
  → 且零报错 / 这里不再验字符集与列宽——`enqueue` 那一层已挡空白与超长，同一个形状判据在两处各写一份迟早漂成两套。 / 受理的补偿方向不对称（`services/ingest/intake.py`） / 写入次序是硬的：`document` 先 flush 拿到 id → `store_raw` → `document_v / 行侧补偿不归本层 / 才动手写 / `INTAKE_STATUS` 恒为 `PARSING` 而不是 `PENDING`（受理已经排了 PARSE，中间没有 / `IntakeResult` 的库内四列只在新建支非空 / 去重那一问只答布尔
- `ingest-03.md`（6006 字节，命中 `src/kb/api/deps.py`, `src/kb/core/errors.py`, `tests/test_db_content.py`，另 6 枚见片内）
  → 两条都必须是锁定读，且调用点是事务首句。 / `require_within_upload_cap` 从本包**公开**，是为了 `api/deps.py` 的有界读 / 激活只写两列，且只做首版（`services/ingest/activation.py`，2026-12-13 步 I） / 就是靠这条补死的）：
  `DocumentStatus` 没有 `ready` 成员，SQLite 上多写这一列是
- `ingest-04.md`（4469 字节，命中 `src/kb/core/errors.py`, `tests/test_workers_index.py`, `src/kb/workers/hop_index.py`，另 2 枚见片内）
  → 只做首个版本生效，且今天生产产不出反例。 / `document_version.status` 从此有两个写者，靠迁移表按写者点名兜住。 / 零索引 RPC，因此规矩 13（索引侧读要显式 `Strong`）在这一跳根本不适用。 / `replayed` 需要两个事实同时成立，且取自写前读。 / 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/ingest.md`「全局锁序未 / 反向顺序在库里是可达的，别按「先取 A 后取 B」推断安全；逐格交错读数在 `docs/progress/rules-r
- `ingest-05.md`（9183 字节，命中 `tests/test_api_jobs.py`, `tests/test_ingest_keys.py`, `src/kb/workers/__init__.py`，另 9 枚见片内）
  → 那半句归因错了，2026-12-14 步 V 把 1213 量到时顺手改掉 / 作业进度只有一处窄读（`services/ingest/progress.py`，2026-12-14 步 W） / 不扩 `ClaimedJob`，另开 `JobProgress`。 / `last_error` 不外发，且这不是截断能补救的。 / 两个 id 的坏法不对称，别顺手统一。 / 判脏枚举的那一支在严格模式的真库上不可达，仍要留。 / `request_id` 外发，而它是这张表上唯一外发的关联键（2026-12-24 0010 加的第五格）。 / 证明范围（2026-12-12，步 I 于 2026-12-13 追加，步 W 于 2026-12-14 追加）
- `ingest-06.md`（6362 字节，命中 `src/kb/workers/hop_chunk.py`, `src/kb/workers/hop_index.py`, `src/kb/services/acl/grants.py`，另 4 枚见片内）
  → 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/ingest.md`「真 MyS / 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/ingest.md`「步 K 以 / 仍未落的（是范围不是遗漏） / 激活已落（2026-12-13 步 I），但只做首版，索引侧没有降档能力。 / `dispatch_acl_change` 有四个生产调用点（三个文件），五个 kind 全部注册。 / 本包不管 `Chunk.is_active`（块级） / 排点已补齐，代价是「首版主体集只能排一次」。 / 软删一次可以造出五枚死行，而上面那条「键永久」的代价因此有了第二个生产者 / 注册之后，常驻 worker 一启动就会吃历史 pending。 / 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/ingest.md`「整链已在真
- `ingest-07.md`（5460 字节，命中 `src/kb/core/errors.py`）
  → 受理侧那条 ACL 在真链上必然空转一次，且它以 WARNING 落账。 / `_canonical_mime` 的三条证据探测在真字节上的下场（2026-12-13 真库读数） / 越界 `kb_id` 在真 MySQL 上既不 1264 也不静默截断。 / 作业的读端只到进度，不到原因，出口只到关联键（2026-12-14 步 W 的边界 + 2026-12-24 0010 的更正）。 / 去重关掉窗口之后，失败那一发还没有可分支的话术（2026-12-15 步 AE 留下的）。

- 别处按名指过来、而不在任何片首行的块内引导句：「CHUNK 结算同提交的步 U 配套读数」→ `ingest-01.md`、「attempt 第一次有生产调用方与变异复验（2026-12-12）」→ `ingest-01.md`、「全局锁序未成文的另一半有了读数（2026-12-14）」→ `ingest-04.md`、「去重窗口关闭前后的两代对照读数（步 V、步 AE）」→ `ingest-03.md`、「受理侧的去重窗口」→ `ingest-02.md`、「整链已在真依赖上跑通（步 L 的 L1，领取序与档位序真库读数）」→ `ingest-06.md`、「步 H 落地时迁移表一字未动（2026-12-12）」→ `ingest-01.md`、「步 K 以生产注册表为被测对象的用例与六轮实测序列」→ `ingest-06.md`、「真 MySQL 一档的改口沿革与逐模块覆盖现状」→ `ingest-06.md`、「真栈读到的两行（acl_sync 空转与 job_drift 的落账细节）」→ `ingest-07.md`。
