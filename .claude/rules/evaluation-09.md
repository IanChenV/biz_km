---
paths:
  - "src/kb/services/retrieval/search.py"
---
# evaluation · 第 09 片（自动分片，内容逐字搬自 `evaluation.md`）

> 母文件 `evaluation.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **探针的注入缝是 `transport=` 与 `client=`，不是 patch 网络层**：拆成
  `probe_retrieval_baseline.py`（通路 + CLI）与 `retrieval_baseline_read.py`（常量、数据类、判定、
  渲染，**不 import 通路层**）两份，方向与 `probe_chat_model` / `probe_first_token` 同族。
  理由是**指标在读数层算**：入口只交版本对序列，于是「nDCG 分母写错了」这一族可以在离线逐格钉，
  而一个只有触网才走到的判定表等于把结论建在没测过的水泥上。反向拆（把报告层拆出去）会形成循环
  import——报告要用读数层的类型。
- **三档身份是从蓝图表派生的，不是写死的名单**（同上一条同批量到）：`_identity_tiers()` 在任一侧
  冒出未登记的 `asks_as` 时**当场抛**，`tier_for()` 对未登记身份抛而不回落，`_IDENTITY_BY_CASE`
  从三张表拼且条数对一次拍（重名 case_id 会静默丢一条）。写死一张 `case_id → tier` 表的症状是
  「补题之后那张表继续说这条用例没跑」。**`TIERS` 是权限序不是字母序**（`staff / partial / blind`），
  报告那张表的上下关系靠它读，按字母排会把「部分有权」摆到两端之外。
- **第三档（`partial` = 部分有权）于 2026-12-21 交掉，它的形状有四条不能走偏**（口径在
  `probe_retrieval_baseline.py` 模块 docstring 第 4 条，逐格读数在 `docs/progress/p8-round3.md` 格 5）：
  ① **它不进语料侧 `asks_as`**——`CORPUS_IDENTITIES` 是与 P5 金标共享的闭集，第三档问的是**同一批题**
  只换一个权限更窄的人，所以 `PARTIAL_IDENTITY = "clerk"` 只住探针（判据
  `grep -c clerk src/kb/evaluation/policy_corpus.py` → 0）；塞进语料侧的症状是「金标校验当场红」，
  而那一红会被读成语料坏了。② **隐身是世界的属性不是标注的一维**：切分读 `SeededWorld.pair_groups`
  （版本对 → 主体组），标注里再写一份可见范围就有第二个真值源，它的漂移恰恰长成「报告说隐了身、
  实际隐的是别的组」。③ **主体组是三枚而不是十三枚部门**（`DEPT_GROUPS` 优先序 legal > finance > core，
  命中即归口，取更窄一侧；空归口与未列名都抛，不兜底），组名住语料层而部门名住探针——反过来，
  改一份正文的归口就会要求同时改探针。④ **收权靠成员关系条数而不是层级**：`acl/principals.py` 的
  `_department_ids` **只向上取祖先**，所以「父部门看得到子部门的文档」在这套展开里不成立；形状是
  有权 asker 兼挂三组、第三档只挂 `core`、无权 asker 独处在零文档归口的部门。
- **原先那句「卡点是语料没有可见范围那一维」是错的诊断，且它挡的其实种世界那一侧**：
  `PolicyDoc.owner_departments` 与 41 份自写正文早就写了不同适用范围，真卡点是 `seed_world` 给每篇
  同一个 `owner_dept_id` 与同一个 `AclLevel.DEPARTMENT`——任何两个部门的成员可见集完全相同，
  正文写得再细也不落到索引上。所以路线图那句「需要语料带可见范围维」在格 3 之后就不再是前置，
  **补档的工作量在种世界那侧**（这条在 2026-12-20 曾被写成改口，当时结论对、病因错）。
- **`partial` 不进消融四列，且它与 blind 不进的理由是两支不同的话**：blind 是「召回合法为 0，
  会冒充成排序收益」，partial 是「分母换了（只看可见期望），并进去等于换一条题」。合成一句，
  日后一定有人挑那句看起来「能并」的拿去做事。连带两条读数纪律：**`partial` 的 mrr = 1 是分母效应
  不是收益**（隐身格摘掉后首命中总落在第 1 名，它与 `staff` 行不可直接比大小），以及
  **`收权丢` 恒 0 说的是「服务端过滤表达式与我方第二道复判没有分歧」**——那一列来自
  `services/retrieval/search.py:RecallOutcome.dropped`（docstring 明写它是「表达式与服务端行为不一致」
  的告警线索），它**不是**「收权没发生」也不是「什么都没隐」；第三档「收住没有」的证据是
  `漏回 = 0` 与 blind 的 `召回 0 行`，三列各说一件事，不许并成一格（规矩 10）。
- **世界是一次性的，且「集合非空」是退 2 而不是警告**：SQLite 与 Lite 文件都落在
  `tempfile.mkdtemp(prefix="kb-retrieval-baseline-")` 里，因此探针永远碰不到 `./data/milvus_kb.db`
  （那是主索引，把真向量灌进线上集合是不可逆的动作）。`MILVUS_URI` 非空时必须显式 `--collection`
  且那个集合必须为空，判据是 `collection_is_occupied`——**恒真谓词 `chunk_id >= 0` 而不是租户谓词**
  （要挡的正是别的租户/别的轮次留下的行，按租户数会把它们读成空集），并显式 `Strong`。
  不空就退 2 的理由是静默：往别人用过的集合里灌同一批 `chunk_id`，检索会召回到上一轮残留的行，
  **读数看着完全正常**，而没人会再去看集合名。
  一次性世界还有**清理那一侧**：`_drop_scratch` 带 `ignore_errors=True`（Lite 在 `close()` 之后
  可能还有一次后台落盘，删到一半撞 `Directory not empty` 时，让「清理」去掀掉已经算好的结论是更坏的
  形状——报告只住 stdout），但**删完仍在的目录必须在 stderr 点名**：三通真跑里有两通留下了
  `<目录>/milvus.db/collections/<集合>` 的空壳，成因未定（一个只建集合再立刻删的最小复现本机
  清得干干净净）。所以「跑完就没了」在本格是**意图**而不是事实，锚是
  `test_dropping_a_scratch_dir_that_refuses_to_go_is_said_out_loud` 与它的静默对照格。
