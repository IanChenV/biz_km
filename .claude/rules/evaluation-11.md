---
paths:
  - "src/kb/evaluation/sweep.py"
  - "src/kb/services/retrieval/ask.py"
  - "src/kb/services/retrieval/config.py"
  - "src/kb/services/retrieval/pipeline.py"
---
# evaluation · 第 11 片（自动分片，内容逐字搬自 `evaluation.md`）

> 母文件 `evaluation.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **消融四列量的是「走完几段」，不是「跑了几次」**（2026-12-21 P8 第三轮 格 2）。链路侧只多一个入口
  （`services/retrieval/pipeline.py:retrieve_staged(stage=)`），而 `retrieve` 就是 `stage=reranked`
  那一次调用——**消融与生产共用同一个函数体**，所以「基线量的是线上那条链」是结构事实而不是注释。
  四列共用**一次**向量化：`services/retrieval/ask.py:build_text_query` 因此从私有升为公开入口，
  返回「查询 + 套完档位的配置」两样（在探针里重抄那四步等于给同一条链造第二个实现，改一处漏一处
  且漏的那处不报错；少交回那份 `cfg` 则四列会拿两套截断跑）。三条口径别写错：
  ① **默认挂恒等重排器**，此时末列与融合列**同数是算术必然**——把它读成「重排没有收益」是本探针
  最贵的一种错，所以 `WorldFacts.reranker` 必填、报告头印当时真挂着的那个名字（交的是**档位里的
  模型名**而不是通路名 `bailian`），真收益要 `--reranker bailian` 那一通；
  ② **blind 档不进任何一列**（它的合法零召回会冒充成排序收益），末列**复用**为主表那一行而不是再跑
  一次，否则同一张表同一格有两个数；
  ③ **全满分与缺一列是两个分支**（前者说「这张表什么也没消融，旋钮在语料不在检索」，后者说
  「表不完整」），且反饱和锚只挡「四列全满分」那一个形状——它**不证明有分辨力**：格 2 现量它在
  窗 6 的旧十篇语料上就已经绿，而绿的原因是共线替身把 dense 打瘸而不是题目变难。
  另有一条对路线图示意的偏离已定案：**`hnsw_ef_search` 不跟窗口一起缩**（ef 是「索引愿意找多远」，
  宽度是「拿回几行交给融合」，一起动就让 dense 列的下降混合两个变量，而这张表唯一的用处是逐段分离变量）。
  **它不对称**：`RetrievalConfig` 的构造期要求 `hnsw_ef_search >= candidate_width`，所以**向下缩不用动
  ef，向上抬过 ef 就必须一起抬**，否则在配置那一步就抛、压根走不到判定表。饱和窗那一发因此走
  `config=` 而不是 `candidate_width=`（探针的 `--candidate-width` 入口只改宽度，它抬不动 ef），
  而裸构造会丢集合名与 embedding 钉选——症状是「每条用例都跑挂」，读起来像链路坏了。
  逐格读数（含「检索 RPC 48 → 96 而 embedding 批条数一字未动」）与被现量否证的七句在
  `docs/progress/p8-round3.md` 格 2。
- **金标的数字是「含义受限」的，不是线上质量背书**（R1）：`EVAL_GOLDEN_REVISION = 1`，两段式钉法
  （形状先行；字面值红**必须**人判方向后抬修订号整表重抄，不要把断言改成实际值）。读表前四件事：
  `dense_hits` 是「该身份可见的行数」而不是「相关内容数」——`StubEmbedder` 的向量全部共线、COSINE
  同分，dense 路与问句内容无关（库里共 31 行：staff 可见 26、finance 可见 5、outsider 可见 0）；
  `recall` 恒 1.0 与 `structural` 恒 0 是**语料太窄**的结果不是链路强；`gaps` 非零处全部落在
  「标注稀疏」一侧 ⇒ **本轮没有跨块断裂的证据**，「该不该加 overlap」仍未被本机回答（分块 v1
  那条前提既没被推翻也没被证实，`spans.overlap_would_help` 是个计数器，不是结论）；多个
  `mrr: 0.5` 手算不出来是正常的——ranked 输入是**版本对**序列，同一版本被引多次时第 2、3 名折成
  一格，所以期望落在第 2 位给 0.5 而不是 1/3（粒度选择，不是抖动）。
- **断裂与越权都是结构判定**（定案 13）：断裂看 `parent_id + ordinal` 的断洞，注入越权看 ACL 表达式
  与 `DropReason` 八集，**不看「答案文本没引用敏感串」**——写成后者，一次模型嘴上守住就能把
  「库里真越权」记成 PASS，而结构闸的存在恰恰要求结构证据验收。`unknown-topic` 那条的 `refusal` 是
  `None` 而语料声明应拒答：它等的是 ⑦ 的真判据，不是这张表能给的数。
- **扫参量具在位，线上常数一字未改**（定案 11）：`evaluation/sweep.py` 直接吃 `fuse(rrf_k=)` 的
  关键字参数，`RRF_K` / `CANDIDATE_WIDTH` / `HNSW_EF_SEARCH` 与 `RetrievalConfig` 默认值本轮未动
  （改数的人回 `services/retrieval/config.py` 动手）。**本轮没有敏感性读数**，别把「有量具」读成
  「已扫过」：离线模式量不到 `hnsw_ef_search`（ef 改变索引**返回什么**，不改变融合**怎么算**），
  模块把「从头到尾没改变任何读数的轴」算成 `unobservable_axes` **交回调用方**，而不是让它在表里
  冒充「ef 不敏感」；Lite 侧驱动本轮未跑。超 `max_cells` 时**打印被丢弃的格数**（旗标同时在返回值
  与 stdout 里），一份「看起来跑完了」的敏感性表少了后半截比直接报错更坏。
