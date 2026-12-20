# rules/indexing.md 的带日期读数与沿革抄录（2026-12-20 外迁）

> 正文逐字来自 `.claude/rules/indexing.md`，不做改写；约束本体仍住在 rules 里，本文件只是证据本体。
> 配对的「不丢约束」机械判据：`python3 docs/progress/tools/rules-slim/noloss_check.py indexing.md` → **丢失 0 行**（它把本文件与 rules 现版的非空行取并集去对基线）。
> 外迁只动带日期的读数、被现量否证的原话抄录与量具事故；reconcile 次序、谓词竞态五笔读数、分页读满即抛、现行判据命令一律留在 rules 里。

### 入库写路径（`services/indexing`，P3-2 第一轮） · 旧口径的否证原话与十一模块现量（Session 签名口径）

来源：`.claude/rules/indexing.md`「入库写路径」一节段首（紧接其后的「准确形状是」那一现行口径段与 CLAUDE.md 规矩 4 的纯函数层规矩都仍留在 rules，本块移出的只有被否证的旧说法、扫描计数与「全仓没有 AST 门禁」那句现量），2026-12-20 逐字外迁。

这一层是 ORM 之前最后一站。**「只有 `indexing` 的签名里能出现 `Session` 与模型类」是旧口径，
已不成立**：实测 `acl/{index_state,materialize}`、`agent/context`、`generation/answer`、
`indexing/{chunks,inventory,vectorize}`、`retrieval/{citations,citations_rows,principals}`、
`ingest/intake` 共十一个服务模块都收 `session: Session`，且全仓**没有**任何 AST 门禁执行那句话。

### 逐跳谓词竞态的真库读数（P6 第四轮 步 U：`tests/test_ingest_hop_race_mysql.py`） · 量具的三笔口径与首跑读数

来源：`.claude/rules/indexing.md`「逐跳谓词竞态的真库读数」一节末尾的「量具本身有三笔口径」段（本节那五笔竞态读数本体全部留在 rules，移出的是 2026-12-14 首跑的三笔量具事故），2026-12-20 逐字外迁。同族口径的兑现处仍在
`docs/progress/p6-round4.md`「步 U 的前置与量具」一节与 `tests/test_ingest_hop_race_mysql.py`、`tests/mysql_race_support.py` 的夹具 docstring 里。

量具本身有三笔口径（写下一条真连接并发的用例都会再踩）：`NullPool` 下 `commit()` **真的关掉连接**，
所以 `set session innodb_lock_wait_timeout` 挂在 Session 上活不过第一次提交（首跑实测：本该两秒返回的
1205 等了二十几秒）——要钉它得挂引擎的 `connect` 事件；用例里的 `.close()` 写在函数体末尾，
中途失败就执行不到，未关的 Session 是一条活连接挂着未提交事务，下一格的清场 DELETE 会等满锁超时
（首跑 7 格跑成 306 秒）——登记在案、teardown 统一收尾；`storage.on_ir_stored` 递的是对象键，
直接接 `threading.Event.set` 会在 `put_object` 里抛 `TypeError`，红话指向「交错没摆出来」而真因在量具上。

### 逐跳谓词竞态的真库读数（P6 第四轮 步 U：`tests/test_ingest_hop_race_mysql.py`） · 2026-12-14 步 V 的 1213 读数与对本节的影响

来源：`.claude/rules/indexing.md`「逐跳谓词竞态的真库读数」一节的 1213 段（该段自陈「归因与逐条读数在 `rules/ingest.md` 的『激活只写两列』末尾」，canonical 至今在 `.claude/rules/ingest.md` 与 `docs/progress/p6-round4.md`「步 V 的前置与量具」一节，本块随该指针一并外迁），2026-12-20 逐字外迁。

**1213 环形等待在 2026-12-14 步 V 量到了**（`tests/test_ingest_hop_race_mysql.py` 第 9 格）：反序者不是
ACL 作业而是 **PARSE 自身**，且判据要按错误号（1213 与 1205 同为 `OperationalError`）——
归因与逐条读数在 `rules/ingest.md` 的「激活只写两列」末尾，本处只留对本节的影响：**上一段那批「全是单向
等待」的格子不是没成环，而是成环要第三支写者**（两个生产函数各按自己的次序跑），别把「本轮没量到」
读成「这条路径不存在」。
