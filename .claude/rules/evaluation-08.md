---
paths:
  - "tests/test_tools_probe_retrieval_baseline.py"
  - "tests/test_tools_probe_retrieval_ablation.py"
  - "src/kb/tools/probe_retrieval_baseline.py"
  - "src/kb/tools/retrieval_baseline_read.py"
---
# evaluation · 第 08 片（自动分片，内容逐字搬自 `evaluation.md`）

> 母文件 `evaluation.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **真嵌入基线与替身级金标是两条链、两套数，不许互抄**（2026-12-19 格 5 立探针）：
  **默认档下**它与金标闸的差只有两处——embedder 换成生产那条真通路、语料换成上一条那批
  （现量 51 篇 / 849 块，两族混件见上）。数据库仍是 SQLite、索引仍是 Milvus Lite、四个检索常数仍留
  模块默认、`profile` 仍传 `None`。一次只换一个变量不是洁癖：多换一样，「基线低」就有第二种解释，
  而这一格最不该产出的正是那种句子。**今天有五处可以动，每一处都必须在报告头自报**（候选窗
  `--candidate-width`、消融 `--ablate`、重排器 `--reranker`、embedding 模型 `--embedding-model`、
  语料 `docs=`）——重排器默认是恒等替身，
  而 `--reranker bailian` 挂真 `qwen3.7-text-rerank`，**两档的末列不是同一个数**，拿恒等档的
  `reranked` 列去说「重排收益」就是规矩 10 禁的那一格顶替。真 Milvus standalone 那一档**不在这里**
  （前置是另一族，见上面的对照表），且两侧**不能互读**——`vectorstore.md` 已记 Lite 的 BM25 IDF
  只在 segment 内统计，同一份语料在服务端可以给出不同的分。
- **`--embedding-model` 只许有一枚注入缝，且它是「隔离靠什么」这一问题上的反面教材**
  （2026-12-23 `docs/progress/p8-round3.md` 格 26）：值只准进 `src/kb/tools/probe_retrieval_baseline.py`
  的 `build_context` 那一份 `overrides`（写侧 `EmbeddingSpec.model`、读侧
  `RetrievalConfig.embedding_model`、报告头三处各自从同一份 Settings 派生），
  **不许在任何地方 `settings.<字段> = ...`**——`tests/test_tools_probe_retrieval_ablation.py` 里那发
  结构闸按 AST 数这类赋值（按 AST 而非文本搜：docstring 里就在讲这件事，文本搜会把解释数成违规）。
  Lite 那一路会**再构造一次** Settings，所以断言是「每一次 build 都带着它」；漏带 overrides 的下一次
  构造静默换回生产模型，而那一份才是真正拿去写向量的。
  **为什么必须换集合而不是只换名字**：跨模型混灌就是拿两个向量空间做点积，读出来的 recall 看着完全
  正常。但**原处方的前提被现量否证过一次**——曾以为「维度不同会在 `ensure_collection` 撞车」，
  而 `qwen3.7-text-embedding` / `-flash` / `text-embedding-v3` / `v4` **全部交回 1024 维**，
  schema 上毫无阻力。于是隔离只剩三处且**两种机制不互为见证**：服务端靠集合名 + 「非空即退 2」那道闸，
  Lite 靠一次性临时文件；本机那些通全在 Lite 上跑，所以**前两道闸至今没有读数**。
- **消融表带名次位移那一节之后，「恒等档末列与融合列同数」与「位移全零」是两件事**：
  前者是算术必然（同一个函数体的两次调用），后者只在恒等档才是必然，故
  `src/kb/tools/retrieval_baseline_read.py` 的 `judge` 把「恒等替身却在 `fused→reranked` 上量到位移」
  判成装配缺陷，而**不给「位移全零」加闸**（在真档它是合法结论）。
  位移表的三条腿是**定死的名单**（`dense→fused` / `sparse→fused` / `fused→reranked`），
  不含 `dense→sparse`（那是并列的两条召回路，比位移会把「sparse 独有」全算成从第 0 名升上来）
  也不含 `dense→reranked`（复合，且中间换过候选集）。口径与逐格读数在格 26。
- **第一组有分辨力的读数是 2026-12-21 那两通**（窗 50 / 索引 849 行 = 覆盖 5.9%，判据上限 25%，
  两通都 VERDICT OK 且逐用例零 `DegradedReason`）：消融四列的 recall 是
  dense 0.8854 / sparse 0.8854 / +RRF 0.8698 / +真重排 0.9323，硬负例命中 23 / 26 / 28 / 24，
  blind 档 16 发仍恒 0 行。**上一组「四指标全 1.0」（2026-12-19，10 篇 / 56 块 / 覆盖 89%）
  已被这组否证**——它不是链路强，是窗口盖过全库；引用旧数必须连「已被覆盖窗否证」一起引。
  两条**不许从这组数里读出来**的句子：「融合比单路差」（只扫了一个窗口点，且它掉的是 recall
  而 mrr/ndcg 都在升）与「重排抬了 mrr」（真档 mrr 反而 0.9688→0.9531，差全部来自一格首名后移）。
  逐格归因在 `docs/progress/p8-round3.md` 格 4。
- **同一天补第三档后多出的那通，读数是**：staff recall 0.8698 / hit 1 / mrr 0.9688 / ndcg 0.8708；
  partial 有证据 12 格、recall 0.9583 / ndcg 0.9611；blind 仍 16 发全档零召回；
  隐身 12 格、`漏回` 与 `收权丢` 在三档上全 0；消融四列与上一通**逐字相同**。**「加档不是换尺子」
  这件事的证据形状是 diff 而不是主张**：把两通报告的 `## 逐用例（staff 档）` 与 `## 消融四列`
  两节各自 `awk` 出来 `diff` → 空。补档动了 `seed_world` 的部门与成员关系，那会扰动向量检索的候选集，
  所以「前两档没变」不是显然的，不这样对一次就没有读数。
- **真重排那一通在 2026-12-21 也补到三档，读数是**：staff 16/16 recall **0.9323** / hit 1 /
  mrr 0.9531 / ndcg 0.9151；`partial` 16 题里 **12 题有可见期望**、四指标全 1、隐身合计 12 格
  （qa-04=3、qa-06=2、qa-07=3、qa-08=1、qa-12=2、qa-13=1）且 `漏回` 与 `收权丢` 全 0，
  其中 qa-06 / 07 / 12 / 13 对 `clerk` **全隐**（有证据数从 16 掉到 12 就是这么来的）；
  blind 仍 16 发零召回、四指标 `-`。**`partial` 从恒等档的 0.9583 抬到 1.0 这一格要说清它是哪种比法**：
  两通的**分母同为「12 题有可见期望」**，所以它是同一把尺子上的真差异（可以读作重排收益）；
  而 `partial` 与 `staff` 两行之间**永远不可比大小**（分母换了，那只对恒等档成立的那句在此重复一次，
  因为它最容易被读反）。**别把三个数并成一句**：`partial` 的 mrr/hit 恒 1 是分母效应的老账，
  与这次 recall 的 0.0417 差额不是同一件事。
  staff 未召回三格两档相同（`invoice-red-flush@14`、`fixed-asset-procurement@26`、`trade-secret@50`）
  ⇒ **补档没有扰动 staff，这是 diff 量出来的而不是主张**：两通用**同一条** awk 各抽 `## 逐用例（staff 档）`
  与 `## 消融四列` 再 `diff` → 均退 0。**awk 的结束条件必须同时列 `partial` 与 `blind` 两个小节名**——
  少列一个会抽出 37 行去和 19 行比，量出一笔假差异（本格第一次就中在这）。
- **替身档世界不读宿主凭据**（2026-12-21 现量，是一条真缺陷而不是一条风格）：
  `tests/test_tools_probe_retrieval_baseline.py` 那族 Lite 装配用例此前在**根目录带 `.env` 的机器上绿、
  在克隆仓 / 隔离工作树上红**（`RuntimeError: DASHSCOPE_API_KEY is not configured`），根因是
  **`uv run` 会把项目根目录的 `.env` 注进子进程环境**——`build_context` 走
  `Settings(_env_file=None, …)` 只关掉了 pydantic 的 dotenv 源，**关不掉进程环境那一半**。
  所以「凭据只从进程环境读」这条口径在 CLI 路与测试路是两种强度：前者吃 `.env` 通常正是要的，
  后者绝不该依赖它。修法是在替身世界写死一枚假值（`OFFLINE_STUB_KEY`）——那四发注入的是
  `EmbeddingsClientStub`，一次外发都不会发生，而 `build_embedder` 只看 key 非空。
  **两条取证纪律由本格的两次误读钉下**：① 以「两棵树」为轴的断言**先在同一通命令里打 `pwd`**——
  Bash 的工作目录跨调用持久，那次「主树旧版也红」实际落在工作树，带显式 `cd` 重跑后方向反过来；
  ② **`env -u VAR` 在 shell 本来就没有该变量时是空转**，先打 `${VAR:+有}` 再拿它当对照。
