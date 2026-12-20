# rules/workers.md 的带日期读数与沿革抄录（2026-12-20 外迁）

正文逐字来自 rules/workers.md，不做改写；约束本体仍住在 rules 里，本文件只是证据本体。

### 结算有四条通道，`rejected` 与 `failed` 不许互相顶替 · 两遍谓词的分工有量了（2026-12-15 步 AD 的变异表）

来源：`rules/workers.md`「结算有四条通道，`rejected` 与 `failed` 不许互相顶替」一节里 `discard_pending` 那枚通道那条弹内的一段；留下的约束句是紧随其后的「所以 docstring 那句『第二遍是安全网』是**真的弱**——它今天只由形状作证」与「别把两遍读成互为备份的等价闸门」。

  **两遍谓词的分工有量了**（2026-12-15 步 AD，`docs/progress/p6-round5.md` 的变异表）：
  摘**候选 SELECT 侧**的 `status == PENDING` ⇒ `test_workers_discard.py` **7 failed**（五种终态
  参数化那一发在内）；摘**UPDATE 侧**同一条件 ⇒ **只 1 failed**，且那是 SQL 形状断言不是行为用例。

### PARSE 只写内容列，不推状态 · PARSE 的 11 发变异逐发红话（2026-12-12 本机，clean `__pycache__`）

来源：`rules/workers.md`「PARSE 只写内容列，不推状态」一节末段；留下的约束句是该节第 1–6 条口径与「并发那一维在 SQLite 上只有两个可用的杠杆，都用了，都不能读成『并发已验』」那一段。

11 发变异（2026-12-12 本机，clean `__pycache__` 下逐发单点改动后跑 `tests/test_workers_parse.py`
46 条）**全部被杀，零存活**：摘 status 谓词 → 1 红；摘 tenant 谓词 → 1 红；两条摘要互换 → 19 红；
窄读去 `cast` → 1 红（红话正是 `sqltypes.py` 那句裸 `LookupError`，M3 是这条口径最硬的存在证明）；
摘入口判定 → 3 红；`.values` 里顺手推 status → 20 红；摘回读两条否决 → 2 红（各一条，一一对应）；
位置列只判 None → 6 红（空白参数化那六条）；摘重解析痕 → 2 红；少写 `ir_bucket` → 4 红；判档挪到
读字节之后 → 5 红。**最后两发的红话值得留意**：`ir_bucket` 少写那列同时让桶名注入与摘要对账三条
跟着红——说明那几族用例其实是从「桶名与指纹自洽」这一个前提推的，拆不出更细的排查方向。

### CHUNK 推一档、排下一跳，并把块写成不可见 · CHUNK 的 16 发变异逐发数（2026-12-12 本机，暖 `__pycache__`）

来源：`rules/workers.md`「CHUNK 推一档、排下一跳，并把块写成不可见」一节的一段；留下的约束句是该节第 1–7 条口径、「留痕两族……不互相顶替」那一段，以及本段下面那句「脚本的替换式**不唯一或未命中即中止**，不静默跳过」。

> 本块的「见上第 7 条」指 `.claude/rules/workers.md` CHUNK 一节的第 7 条，不是本文件上文。

16 发变异（2026-12-12 本机，暖 `__pycache__`，逐发单点改 `hop_chunk.py` 后跑
`tests/test_workers_chunk.py` 48 条）：**首跑杀 15、存活 1，补断言后 16/16 全杀**。逐发数：
摘 status 谓词 1、摘档位回读 1、`is_active` 写 True 2、attempt 写死第一轮 2、两支否决 reason 合并 1、
内部自拼 `ChunkConfig()` 2、摘空计划闸 2、空计划顶用 `chunk_unstorable` 的码 2、快照计数改常量 1、
两族痕共用 reason 1、推档目标改 `READY` 26、脏枚举不判 1、IR 四列少验 `ir_size_bytes` 1、
留痕改 early-return 1、推档 UPDATE 顺手多写 `indexed_at` 1、排下一跳挪到推档之前 0（见上第 7 条）。

### INDEX 只翻两列，派发排在激活之后 · Lite 端到端那一发的读数（test_activating_a_version_is_what_makes_the_index_citable）

来源：`rules/workers.md`「INDEX 只翻两列，派发排在激活之后」一节末段的前半；留下的约束句是同段后半那句「没有走 `_ask` / ChatStub……两次输入完全相同、只有 MySQL 变」。

Lite 端到端只加了一条（`tests/test_mainline_lite.py::test_activating_a_version_is_what_makes_the_index_citable`）：
真排队 → 真领取 → 真 handler 之后，MySQL 两列变了、**索引行逐字节不变**、同事务排出的一条
ACL_RECOMPUTE 被领到并判 `ALREADY_CURRENT`、引用闸从「全部 `VERSION_INACTIVE` 摘掉」翻成「本版可引」。
