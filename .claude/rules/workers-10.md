---
paths:
  - "src/kb/workers/checks.py"
  - "src/kb/db/models/enums.py"
  - "tests/test_workers_index.py"
  - "src/kb/workers/hop_index.py"
  - "src/kb/services/ingest/intake.py"
  - "src/kb/services/ingest/activation.py"
---
# workers · 第 10 片（自动分片，内容逐字搬自 `workers.md`）

> 母文件 `workers.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


### INDEX 只翻两列，派发排在激活之后（`workers/hop_index.py:build_index_handler`）

导入链最后一跳的**壳**。业务判据（守卫次序、只做首版、两条写的形状、回读否决）全在
`services/ingest/activation.py`，口径回填在 `.claude/rules/ingest.md` 的「激活只写两列」一节——
本节只留壳这一层独有的三件事，写错它们不会红在服务层用例里：

1. **先写完激活列，再排下游。** `activate_version` 与 `dispatch_acl_change` 那两行的先后是本壳唯一的
   顺序内容：激活被拒（兄弟占位、档位不对、坐标缺）时一条 job 都不许排。反过来排的代价不在提交后的
   终态里（`runner.run_once` 抛出时回滚整个 unit of work，两种排法落库相同），**只在抛出那一刻看得见**
   ——与 CHUNK 那发全绿存活的变异同一族，所以它由两支否决用例各断一次 `queued(...)== []`
   （`tests/test_workers_index.py`，2026-12-13）。同一事务内的先后不需要并发就能观察。
2. **派发留在 workers 侧，不塞进 `activation.py`。** 换来 `services/ingest/activation.py` 只借
   `workers/checks.py` 的形状守卫（与 `keys.py` / `intake.py` 同例，不新增跨层耦合），且提交权仍只在
   `runner.run_once`（本文件的 AST 配额对新文件是默认的 `(0, 0)`，**别往配额表加键**，加提交就红）。
3. **参数表里没有 `client` / `bucket` / 向量侧依赖。** 这不是「还没接」而是设计声明，由
   `tests/test_workers_index.py::test_the_handler_takes_no_object_store_or_vector_client` 钉住形状。
   规矩 13（索引侧读要显式 `Strong`）在这一跳根本不适用——它不读索引。

`dispatch_acl_change` 在这里有了生产代码里的调用点（2026-12-13；该模块此前自陈「零生产调用方」，
后改为「有调用点但未注册」，同日步 K 起注册表已含 INDEX 一格，故改为「两个调用点且都真能被领到」——
另一个是 `services/ingest/intake.py`；**同日步 Q 起是三个文件四处**，清点在 `rules/ingest.md`，
本处只记这一跳的沿革）。批次的幂等段用本跳自己的键 `hop_dedupe_key(INDEX, version_id,
job.attempts)`——轮次段取领取后的计数而不是 `FIRST_ATTEMPT`，与 CHUNK 那条同一条理由，且这一族的
红形状在本跳第一次是「激活重跑了、索引主体集没重刷」而零报错（`tests/test_workers_index.py` 的
M3 一发即红）。留痕三族（空主体 / 重放 / 回滚）关键词互斥、不 early-return，与 PARSE 第 6 条同形状。

**替身级边界（2026-12-13）**：18 发单点变异末次全杀、存活「无」，但两发的**首跑读数**要记住，
因为它们各暴露一种「本机全绿而代码是错的」：
- **M15 首跑 68 条全绿存活**（替换式是给指针那条 UPDATE 的 SET 里加 `status=_GOAL`）。根因是
  **跨枚举串档**：`_GOAL` 是 `VersionStatus.READY`（value `"ready"`），而 `Document.status` 的枚举是
  `DocumentStatus`（`draft / active / archived`，`db/models/enums.py`）——SQLite 的 VARCHAR
  存储照收不误，写进去不报错，读出来才炸。补的是
  `test_the_pointer_update_touches_no_other_document_column`（按 SET 列集判「这一句只碰指针」），
  用例数因此 68 → 69。要记住的口径是：**规矩 11 的「窄读 + `cast`」只护读侧，写侧的枚举越界在替身
  上没有形状**，只能靠「断这条 UPDATE 碰了哪几列」守着。真 MySQL 8.4 上同一发是 1265 数据截断，没量过。
- **M11 首跑是「假杀」**：脚本打出 `KILLED` 而那条用例压根没跑——**变异造成语法/导入炸不算杀**。
  这是变异流程的陷阱而不是本跳的约束，逐字（含那条判据的写坏形状与「分两类」的待办）在
  `.claude/skills/kb-verification`「变异复验（主张「用例守住了 X」之前）」一节的追加条里
  （2026-12-20 格 9 外迁）。
- 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/workers.md`「Lite 端到端那一发的读数（test_activating_a_version_is_what_makes_the_index_citable）」一节（2026-12-20 外迁）。

没有走 `_ask` / ChatStub：`rerank_top_n` 截断叠加 Lite 同分让「哪个版本活下来」不确定，所以复用同一次
召回的 `hits` 直接调 `load_citations`，两次输入完全相同、只有 MySQL 变。
