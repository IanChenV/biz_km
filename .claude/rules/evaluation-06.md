---
paths:
  - "src/kb/processes/worker.py"
  - "src/kb/workers/handlers.py"
  - "src/kb/evaluation/corpus.py"
  - "src/kb/evaluation/reconcile.py"
  - "src/kb/services/indexing/inventory.py"
---
# evaluation · 第 06 片（自动分片，内容逐字搬自 `evaluation.md`）

> 母文件 `evaluation.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **接线的新参一律默认 `None`**：`ask.py` 的 `on_report` 签名不动，`complete()` / `answer()` 新增
  `on_call=None`（同族还有 `on_answer` / `on_drop` / `on_embed` / `on_trace`）；「默认形状守恒」有一条
  用例断既有全部用例的 stdout **无新增 JSON**（R6）——否则测试期噪声被冻结成特性。分布的落法分两类，
  别互相顶替：`citation_drop` 是**逐条成行**（`DropReason` 八类，折起来就分不清「丢了 1 条」与「丢了
  400 条」，而 `pipeline.py` 原先正是把它折成一个 `acl_dropped` 整数），`answer` 事件的 `degraded_codes`
  却是**一个逗号串加一个 `degraded_count`**——降级码不是一份分布，是一条答案的属性集合，逐码成行会把
  一条答案变成 N 行「答案账」，而真塞一个 list 进 `emit` 是整条答案账被拒发。四条口径只有接线那一刻
  才看得见：**丢弃账排在「全丢了」判断之前**发（否则最该留痕的那一条恰好一行不发）；**两条早期拒答也
  进答案账**（`answer.py` 的 `local_settle`）——否则「拒答」在账上是缺席，而缺席与「压根没答」同形；
  **工具自己那几次检索丢掉的引用在固定管线的账上不存在**，只能由 `kb_search` 的 `on_drop` 发；
  `on_trace` 发在 `finish_outcome` 两个分支**之前**，所以「一条问答几行工具账」只有一个答案。注入位
  **只接受 `sink_for` 的产物**：sink 真抛时会被 `complete()` 下面那个 `except Exception` 收成 `aborted`，
  表现是「流中断 + 已攒下的半截正文」而不是「日志坏了」——那是**假**的流中断。`workers/handlers.py`
  本笔只改了 docstring 里那一条口径（两个 `on_report` 的实参由 P6 注册点用 `sink_for` 造），所以那一面
  当时**零生产调用方**（2026-12-11 的 P6 第一轮把 `processes/worker.py` 落下来后已不成立：那里
  `sink_for(EMBED_BATCH)` 与 `sink_for(ACL_SYNC)` 各一次，是两个缝的第一也是唯一生产调用方）。
- **评测内核只向下依赖，读库的那一步不在 `evaluation/`**：`kb.evaluation` 全树不 import
  `kb.core.config`（阈值/网格走常量）、非 `tools/` 树不得 import `kb.tools`、不 import `kb.api`；
  门禁 AST **数节点**不按子串（这几份 docstring 成段写着被禁名字）。**「`Session` 与模型类只允许
  出现在 `services/indexing`」是旧口径且已不成立**（见 `.claude/rules/indexing.md`：十余个服务模块都收
  `session: Session`，且全仓没有执行那句话的门禁）——承重的那一条是**本条有门禁、那条没有**：
  `evaluation/` 全树不得出现 `Session` 与 ORM 模型（`test_eval_layering.py` 按 AST 执行），
  所以对账的真相源侧清单住
  `services/indexing/inventory.py`，`evaluation/reconcile.py` 只收值对象。**别把它与 `vectorize.py`
  的读者合并**：那边是写入协议的一部分（按 version 取数、要 `text` / `text_sha256` 判「向量可复用」、
  要求版本行存在），这边是只读的对账投影（按 document 覆盖**全部版本**、只要坐标与可见性），
  两者对 `is_active` 与版本范围的要求恰好相反。
- **语料住 `src/kb/evaluation/corpus.py`，基线数字住 tests**：⑥ 的对账 CLI 与 ⑦ 的探针都要消费语料，
  而 src 不得 import tests（与 `agent/tools/mock.py` 从替身升格是同一条判据）；限额一类事实**从
  `MOCK_LIMITS_CENTS` 渲染**，不许有第二份真值源，否则「解释的标准」与「判定用的标准」会分叉。
  反过来，人来抄的数不进 src，否则会被读成生产默认。
