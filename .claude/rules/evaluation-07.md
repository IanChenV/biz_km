---
paths:
  - "src/kb/evaluation/**"
  - "src/kb/core/observability.py"
  - "src/kb/services/indexing/inventory.py"
  - "tests/server_gate.py"
  - "tests/test_eval*.py"
  - "src/kb/tools/reconcile_index.py"
  - "src/kb/services/audit/**"
  - "tests/test_core_observability.py"
  - "tests/test_observability_wiring.py"
  - "tests/test_tools_probe_llm_judge.py"
  - "tests/test_tools_probe_token_calibration.py"
  - "tests/test_tools_reconcile_index.py"
  - "tests/test_server_gate.py"
  - "tests/test_documents_flow*.py"
  - "tests/mainline_stack_support.py"
  - "tests/eval_seed.py"
  - "src/kb/tools/retrieval_baseline_read.py"
  - "tests/test_tools_probe_retrieval_baseline.py"
  - "tests/documents_flow_*.py"
  - ".github/workflows/**"
---
# evaluation · 第 07 片（自动分片，内容逐字搬自 `evaluation.md`）

> 母文件 `evaluation.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **今天有两族语料，共用一个解析器**（2026-12-19 格 4）：`corpus.py` 是**自写演示集**（四篇正文
  在 .py 里），`policy_corpus.py` + `policies/*.md` 是**政策集**（正文是文件、表在 .py 里）。
  **政策集内部又是两族**（2026-12-21 第三轮 格 3）：编号 01~10 是**抄录集**（外部执笔），
  11~51 是**自写扩充**（41 份为分辨力那一轮写的）。所以「抄录集十份」从此是**子族口径**而不是
  目录口径——`policies/` 现量 51 份文件（判据 `ls src/kb/evaluation/policies/*.md | wc -l`），
  两族块数差一个量级（抄录 56 块 / 自写 793 块），按目录平均会把「语料变宽了」读成「链子变好了」。
  三条口径由此定：**(1) 正文不能在 tests 也不能在被 ignore 的目录里**——`.gitignore` 的 `data/`
  匹配任意层级，`docs/data/` 从来不在仓内，所以那批正文的**唯一仓内落点是 `policies/`**；目录若改名
  成 `data`，症状是「我机器上有、别人机器上没有」，判据
  `git check-ignore -v src/kb/evaluation/policies/` 退 1（tests 里那条
  `test_the_corpus_directory_is_not_gitignored` 只挡目录名形式的规则，不是完整 gitignore 语义）。
  **(2) 两套语料各自的「文档全集」必须由调用方点名**：`dataset_from_blueprints` 收
  `doc_versions`（键 → 版本数）而**不**去读模块级 `CORPUS`——两族键集不相交，读全局会让第一条
  策略用例报「语料里没有这篇文档」而那句是假的。写漏是 TypeError，不是静默。
  **(3) `declared_unreferenced` 是口子不是关掉「resolver 多余键」那条**：抄录集里 07
  （入职与试用期）有正文、会进索引，而 32 格标注（16 staff + 16 blind）**两列都不引用它**——
  既不在 `expects` 也不在 `distractors`，它是 `DECLARED_NOISE_DOCS` 登记在册的那一枚。
  硬跑第四条会让装配压根构不出来，
  于是有人会把 resolver 缩到没它的那几十篇——那恰好把最容易误召回的一篇从环境里摘掉。所以两侧都挡：
  声明了却其实被引用 ⇒ 抛（`test_declaring_a_referenced_key_is_rejected`），
  没声明又没引用 ⇒ 抛（`test_an_undeclared_surplus_key_still_bites`），
  而「没人考」那句话由 `unasked_doc_keys()` 派生、tests 钉字面值，补题即红。
- **抄录集不是「真实语料」，它自称虚构**：`docs/data/README.md` 明写「公司名称、制度编号、标准
  和流程均为虚构，仅用于测试」。所以 R2 那条自证边界只解掉一半——正文与判据不再同出一手（改语料
  不会顺着改判据），但**挑哪十份、每题期望哪几篇仍是人手填的**。⑤ 在这套语料上的分数读作
  「换一批不是我写的文档，链路形状还成不成立」，不读作线上质量。反过来有一条**真的降了**：
  路线图那句「真语料 → 真嵌入基线」里的「真」从今天起只能读作「外部执笔」，谁要把它读成
  「真实企业文档」需要另找证据。
- **同一句「外部执笔」在 2026-12-21 之后要按子族打折**（第三轮 格 3）：那批自写正文进了同一张
  标注表，于是 `distractors` 列**100% 是我自己标的**，而 `gold` 列里也掺了自写文档。这条不是
  「语料变多了」的附带说明，它是一次**证据降级（R3）**：抄录集那十篇的外部性仍在，但整张表现在是
  混合件，读它任一列都要先问「这一格的期望来自哪一种执笔」。判据口径跟着定三条：
  ① **改用例而不改语料**——硬负例不成立时改的是那一格标注，「改语料等于让被审的对象改写审计报告」；
  ② **`distractors` 不是负断言**：它不触发 `positive_control` 闸，被它命中仍算「被引用」，
  否则有人会缩 resolver 把硬负例摘掉；空期望的拒答档不得带干扰项，`_blind` 派生时清空该列；
  ③ 标注判据是**支持正确答案的进 `gold`，只是「长得像」的进 `distractors`**（同句式不同数值 /
  同数值不同适用面 / 同主题不同时钟）。加这一列有意抬 `dataset_sha256`，所以它不是「顺手多标一点」。
- **`hard_negative_hits` 的证据强度低于 `recall`**，别把两列并成一句「表有分辨力了」：
  前者只说「这一次干扰项确实排进了期望之前」，它依赖的是**我自己标的**噪声集（上一条 ①），
  而 recall 依赖的 `gold` 至少有一半外部执笔。规矩 10 在这里的落点是：这两列各自独立渲染、
  不许出现一个「综合分辨力」均值把它们折成一格。
- **两族指纹是两个不同的数，都要写进台账**：`EvalDataset.dataset_sha256` 只覆盖**被用例引用到**
  的字段，改一份没人引用的正文它不动；`policy_corpus.corpus_fingerprint` 覆盖全部 51 份的
  `text_sha256`。两个数一起看才分得开「标注改了」与「语料改了」——而 ⑤ 的清库与重灌决策读的
  是后者。字面值钉在 `test_the_fingerprint_literal_is_pinned`（抬它前先人判方向，同 `EVAL_GOLDEN_REVISION`
  的两段式），且它**按 key 排序不按 ordinal**：改文件名不该让指纹漂移。
  **扩容是否「纯追加」不靠主张，靠可重算**：`test_the_original_ten_still_hash_to_the_inherited_literal`
  把抄录那十篇单独过一遍同一个函数并钉住 `PINNED_ORIGINAL_TEN_FINGERPRINT`——它仍等于扩容前那个数，
  就证了那十篇一字未动；不钉它，「我只是加了 41 份」与「我顺手改了旧正文」在指纹表上同形。
