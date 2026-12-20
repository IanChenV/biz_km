# rules/ingest.md 的带日期读数与沿革抄录（2026-12-20 外迁）

正文逐字来自 rules/ingest.md，不做改写；约束本体仍住在 rules 里，本文件只是证据本体。

### 迁移表按写者点名，改表必红一次（`services/ingest/states.py`） · CHUNK 结算同提交的步 U 配套读数

来源：`rules/ingest.md`「迁移表按写者点名，改表必红一次（`services/ingest/states.py`）」一节里「自环只覆盖同跳重放」那条弹的末尾两行；留下的约束句是同条弹里「409 `StateConflictError` 而不是静默重切」的判定与钉它的测试函数名。

  同一形状在真库上有配套读数：CHUNK 的结算把「块翻回不可见」与「EMBED 排出去」放进**同一个提交**
  （提交前另一条连接两件都看不见，提交后同时看见），见 `rules/indexing.md` 的步 U 那节。

### 迁移表按写者点名，改表必红一次（`services/ingest/states.py`） · 步 H 落地时迁移表一字未动（2026-12-12）

来源：`rules/ingest.md`「迁移表按写者点名，改表必红一次（`services/ingest/states.py`）」一节的一条弹；留下的约束句是同节首条的「加一跳要同时改 `StatusWriter`、`TRANSITIONS` 和 `tests/test_ingest_states.py` 里那份字面边集」，以及下节里第一次生产调用方的键形状。

- **步 H 落地时迁移表一字未动**（2026-12-12，`TRANSITIONS[CHUNK]` 三边：
  `(parsing,indexing) / (indexing,indexing) / (failed,indexing)`，入口集实测 = 那三档，出处
  `tests/test_workers_chunk.py` 的参数化那族）。所以「加一跳要同时改三处」那条流程今天没被走到；
  真正第一次被生产调用方走到的键构造是 `hop_dedupe_key(EMBED, version_id, job.attempts)`（见下节）。

### 四跳的键只在一处拼（`services/ingest/keys.py`） · attempt 第一次有生产调用方与变异复验（2026-12-12）

来源：`rules/ingest.md`「四跳的键只在一处拼（`services/ingest/keys.py`）」一节里「`attempt` 只能取自 job 行」那条弹的末尾三行；留下的约束句是同条弹前半的「只能取自 job 行」与「受理侧没有既有行，故恒为 `FIRST_ATTEMPT`」。

  **这条在 2026-12-12 第一次有生产调用方**：`workers/hop_chunk.py:_queue_embed` 传的是
  `job.attempts`（领取之后的计数），排的是下一跳 EMBED 的键。变异复验把 `job.attempts` 写成 `1`
  一次红两条用例（`tests/test_workers_chunk.py` 的重放那一族）——所以这不是纸面口径了，它有形状可红。

### 受理的补偿方向不对称（`services/ingest/intake.py`） · 去重窗口关闭前后的两代对照读数（步 V、步 AE）

来源：`rules/ingest.md`「受理的补偿方向不对称（`services/ingest/intake.py`）」一节里「受理侧的去重窗口」那条弹的抬头段（其下五条子弹全部留在原位）；留下的约束句是同条弹其下的「两条都必须是锁定读，且调用点是事务首句」等五条子弹，以及下节「去重关掉窗口之后，失败那一发还没有可分支的话术」那条。

- **受理侧的去重窗口 2026-12-15 步 AE 关掉了，代价是后到的那一发以 500 收场**。此前它是
  **一条 join 普通读**，第四轮步 V 第一次拿到真库读数：两发同并发射时各自看不见对面未提交的
  `document` 行、各建一篇，`a=0.253s / b=0.140s`、两篇文档同一枚摘要、两条 PARSE 键加两条主体集键，
  **全程零报错**（`document.file_sha256` 上只有普通索引，而 `uq_ingest_job_tenant_dedupe_key` 因键里带
  version id 而**结构上不可能**撞上）。那份读数留在 `docs/progress/p6-round4.md` 的「步 V 的读数之四」，
  它是当时的真值；**同摘要并发在两代之间换了结局**（AE 后 HTTP 面复跑：两发 2.06~2.17s、一篇、
  两条键、B 回 500 `internal_error`）。下面按「写反了不报错」排序，完整推理在
  `services/ingest/intake.py:_has_duplicate` 的 docstring 里。

### 激活只写两列，且只做首版（`services/ingest/activation.py`，2026-12-13 步 I） · 全局锁序未成文的另一半有了读数（2026-12-14）

来源：`rules/ingest.md`「激活只写两列，且只做首版（`services/ingest/activation.py`，2026-12-13 步 I）」一节里「`replayed`」那条弹之后的一条弹；留下的约束句是前一条弹末尾的「全局锁序是 `document → document_version`」与「反过来排会与并发跑动的 ACL 作业形成环形等待」（其归因修正住在紧随的下条弹，未外迁）。

- **那句「全局锁序」只有两元，未成文的另一半 2026-12-14 有了读数。** 外键全集（七条）与
  **`document ↔ document_version` 互为父子**、以及「一条未提交的子行 INSERT 会在父行上取隐式锁，
  于是没写 `document` 任何一列的 PARSE 事务照样挡住 `UPDATE document`」——逐条实测在
  `rules/indexing.md` 的「逐跳谓词竞态的真库读数」那节，本处不重抄。对激活这一跳的直接含义：
  它那句「反过来排会成环形等待」不只是**推理**了——互为父子意味着反向顺序在库里是**可达**的。

### 证明范围（2026-12-12，步 I 于 2026-12-13 追加，步 W 于 2026-12-14 追加） · 真 MySQL 一档的改口沿革与逐模块覆盖现状

来源：`rules/ingest.md`「证明范围（2026-12-12，步 I 于 2026-12-13 追加，步 W 于 2026-12-14 追加）」一节抬头段之后的三段叙述；留下的约束句是该节首段（五模块用例归属、`progress.py` 的用例按被测面归到 API 侧、激活那条 Lite 端到端）。

**「真 MySQL 上还没跑过」这句在 2026-12-13 步 L 之后就不成立了**（当时这里没同步，2026-12-14 步 W
一并改口）：`(tenant_id, dedupe_key)` 唯一索引、ENUM 列、幂等重放在真库 8.4 上都有过读数，
分别落在 `tests/test_mainline_stack_server.py`、`tests/test_api_jobs_mysql.py`、
`tests/test_ingest_hop_race_mysql.py`。**其余仍是替身级**——SQLite 文件库 + 内存对象存储，
本包那四个写侧模块没有一条直接打真库的用例（它们经步 L / 步 U 的整链与逐跳竞态用例间接过了一遍）。
**2026-12-15 步 AE 给 `intake` 这一个补上了直接真库档**：`tests/test_ingest_dedupe_mysql.py`
（八格，主栈容器里的 scratch 库）打的是 `document` / `document_version` 两张表的锁形状与错误号，
HTTP 面另有 `tests/test_api_documents_race_rustfs.py` 三格复跑。`states` / `keys` / `activation`
三个模块**仍没有**自己的真库档——上面那句「其余仍是替身级」对它们照旧成立。

### 证明范围（2026-12-12，步 I 于 2026-12-13 追加，步 W 于 2026-12-14 追加） · 步 K 以生产注册表为被测对象的用例与六轮实测序列

来源：`rules/ingest.md`「证明范围（2026-12-12，步 I 于 2026-12-13 追加，步 W 于 2026-12-14 追加）」一节末段；留下的约束句是该节首段与上一块指向的真覆盖档说明。

2026-12-13 步 K 另加了一条**以生产注册表为被测对象**的用例
（`tests/test_mainline_lite.py::test_the_registered_chain_carries_uploaded_bytes_to_a_citable_version`）：
入口是 `accept_upload`，装配只顶掉 `BailianEmbedder` 与 `embedding_spec_from_settings` 两处上游，
handler 表来自 `processes/worker.py:build_handlers` 本体。六轮逐轮断 `(领到的 kind, 版本档位)`，
实测序列是 **PARSE / ACL_RECOMPUTE / CHUNK / EMBED / INDEX / ACL_RECOMPUTE**，档位停在
`parsing / parsing / indexing / ready / ready / ready`。前面每条 hop 用例都是「测试自己排一条 job、
自己递一张一格 handlers」，证的是接缝；这条证的才是**那张表翻得对**。

### 仍未落的（是范围不是遗漏） · 整链已在真依赖上跑通（步 L 的 L1，领取序与档位序真库读数）

来源：`rules/ingest.md`「仍未落的（是范围不是遗漏）」一节的一条弹；留下的约束句是「激活只写两列」一节第 1 条（`document.status` 与 `last_indexed_at` 零写者）与同节其余在册项。

- **整链已在真依赖上跑通（2026-12-13 步 L 的 L1）。** `tests/test_mainline_stack_server.py`
  四条用例走真 MySQL 8.4 + 真 RustFS + 真 Milvus v2.6.8 standalone + 真百炼 embedding，
  一处上游都不顶（与 Lite 那条同名形状的唯一差别）。领取序
  `parse → acl_recompute → chunk → embed → index → acl_recompute` 与档位序
  `parsing / parsing / indexing / ready / ready / ready` 在真库上**与 Lite 那张表逐字相同**——
  这条不是「反正一样」的确认，而是本步的一条风险结案：此前担心 MySQL 自增次序与真 RPC 交错会
  改排序，量出来没改，所以 Lite 表继续当形状口径用。整链墙钟 1.67~2.24s（11 块 / 6 次 embedding
  RPC；墙钟是真墙钟，`drain` 只在每轮之间把**业务时钟**前推 60s，否则重试那一发领不到）。
  `document.status` 与 `last_indexed_at`
  依旧是零写者（见上「激活只写两列」第 1 条，别在那里重复记）。

### 仍未落的（是范围不是遗漏） · 真栈读到的两行（acl_sync 空转与 job_drift 的落账细节）

来源：`rules/ingest.md`「仍未落的（是范围不是遗漏）」一节里「受理侧那条 ACL 在真链上必然空转一次」那条弹的中段；留下的约束句是同条弹的抬头「必然空转一次，且它以 WARNING 落账」与「新文档导入的一发 `job_drift` 是预期形状」那两句口径。

  `acl_sync outcome=nothing_indexed`（`index_rows_read=0`）紧跟
  `job_drift` WARNING「MySQL 主体集有改动而索引侧一行都没碰」。这是步 K 那条排点的**直接后果**
  （首版主体集排在 CHUNK/EMBED 之前），不是故障——INDEX 之后那一发才是真活
  （`outcome=already_current`、`skipped_current=11`，因为 EMBED 已把 `acl_version` 写进索引）。
