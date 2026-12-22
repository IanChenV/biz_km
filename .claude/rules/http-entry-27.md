---
paths:
  - "src/kb/services/ops/reads.py"
  - "tests/test_api_ops_metrics.py"
  - "tests/test_api_ops_metrics*.py"
  - "tests/test_knowledge_bases_mysql.py"
  - "tests/test_api_ops_metrics_mysql.py"
  - "src/kb/services/knowledge_bases/writes.py"
---
# http-entry · 第 27 片（自动分片，内容逐字搬自 `http-entry.md`）

> 母文件 `http-entry.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **闸在服务层第一句，端点侧零命中**（与审计那一格同一条纪律，按调用式扫：
  `grep -rn "require_ops_reader(" src/kb/api/` → 0）。承重用例因此不是「够格的人读得到」而是
  **不够格的人打端点得 403 且那八张表一次都没被读**
  （`tests/test_api_ops_metrics.py::test_an_insufficient_role_never_reads_the_eight_ops_tables`），
  并且**同用例内配一枚正对照**（`auditor` 必须真触发读取）——否则那组负断言会在「闸整个没接」
  的世界里照样绿。量具是 `before_cursor_execute`，**不是 caplog**（本仓恒空）。
- **「文档/docstring 按名字指一个测试文件」这种指针，全仓没有任何闸读**。本格开工时
  `services/ops/reads.py` 有两处 docstring 与 `docs/api.md` 有一行按名字点了**当时不存在**的
  `tests/test_api_ops_metrics*.py`（`docs/api.md` 那一行还按**测试函数名**引它），
  而三处都绿着过了一天。判据：`grep -rEn "rglob|glob\(" tests/*.py` 的命中全落在 src 根与服务包根上，
  **没有一枚闸枚举 `tests/` 下的文件名**。所以这种指针的强制力是零，唯一的核法是交付前自己 grep 一遍。
  与 `CLAUDE.md` 在册那条「新包不在 agent 层 import 禁线的射程内」同族：**范围缺口本身就是静默**——
  `src/kb/services/ops/**` 此前也不在任何一份 rules 的 `paths:` 里（2026-12-21 已补进本文件）。
- **一次快照是同一个读视图，锚点是角色闸那条窄读**。InnoDB 的一致性读视图冻在第一句**触表**读上，
  而本通路的第一句正是 `guards._require_role` 那条不带 `FOR UPDATE` 的窄读，所以五区**读的是同一批行**；
  「可能不闭合」那句被现量否证，真正不闭合的是**视图与 `now` 之间**（`now` 取在锚定之后）。
  改这一格之前先读
  `tests/test_api_ops_metrics_mysql.py::test_the_snapshot_is_one_read_view_anchored_by_the_role_gate`
  ——**同一发还量到规矩 15 的一条写法前提：锁定读不许经派生表**（`select … from (子查询) for update`
  会按本事务的一致读视图物化派生表、锁住那枚临时表，拿回**旧账**且零报错；平铺那一支读到最新）。
  那一发与优化器计划绑定，换库版本要重读而不是改断言。**且它给「要读库里现在是什么就 `FOR UPDATE`」
  这句加了射程限定：该句只对平铺形状成立**（此三句 2026-12-22 自 `CLAUDE.md` 规矩 15 的同族附录搬入，
  与上一条同源同发）。
- **一致读视图冻在第一句触表读上，而 `select 1` 建不出视图**（2026-12-19 现量，两档对照在
  `tests/test_knowledge_bases_mysql.py::test_the_collision_recheck_runs_against_a_stale_snapshot`；
  本条 2026-12-22 自 `CLAUDE.md` 规矩 15 的同族附录搬入）：REPEATABLE READ 的一致读视图冻在第一句
  **触表**一致读上，`select 1` 这一类不碰任何表的读**建不出视图**；而唯一键冲突的检查读的是**最新**
  索引记录、不看快照。合起来的后果是「INSERT 撞 1062 → 用普通读复核」这套补偿形状，在视图早于对手
  建立时**必然**复核到空——于是「挡不住别人已经改完」在写侧补偿路径上的代价是 500 而不是可分支的
  409/200（`services/knowledge_bases/writes.py` 口径四；改不改属独立一格）。
- **ENUM 列在 `information_schema.columns` 上带串排序规则，且分组也吃大小写折叠**（2026-12-21 现量
  `tests/test_api_ops_metrics_mysql.py`；本条 2026-12-22 自 `CLAUDE.md` 规矩 11 的同族附录搬入，
  **搬前 rules 树对这三句零命中**，即它此前只活在 `CLAUDE.md` 里）：两条方向相反——
  ① `information_schema.columns.collation_name` 对 ENUM 列**非 NULL**（`utf8mb4_0900_ai_ci`），
  别按「ENUM 走数值序」的直觉判它；② **分组也吃大小写折叠**（此前只记在等值过滤器上）。
  后者的机制是折叠打在**列**的排序规则上——与连接那枚恰好同名，所以「连接是 utf8mb4」不构成豁免。
  于是两种写法的自由串在 `group by` 后**并成一档而计数仍闭合**：拆分丢失而总数不丢，
  按 `CLAUDE.md` 规矩 10 这两件事不许互相顶替（并档不是少数了几条）。
- **会话时区偏移在本面不止是「显示不准」**：一条把 `time_zone` 拨到 `+08:00` 的连接写下 `now(6)` 进
  `run_after`，读端会把它数成 `deferred`、界面积压算出**负数**，而那条真卡住的 `running` 行因
  `locked_at` 在未来**永不进** `stale_running`——而 **worker 回收滞留作业的谓词同形**，
  所以那行**也不会被重领**。这是「一行作业永久卡住」，不是「运维页面数字难看」。
  读数在 `tests/test_api_ops_metrics_mysql.py`（偏钟那发与它的 UTC 对照那发，**缺一发就归不了因**）。
