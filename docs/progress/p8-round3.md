# P8 第三轮 · 2026-12-20 版路线图的阶段 1（同日开册；**格 1 交付候选窗覆盖率的判定分支，它把上一组「四指标全 1.0」当场判成无结论；格 2（2026-12-21）交消融四列与三枚旗标，代价是量到那条反饱和锚在没有新语料时就已经绿了**）

> **指针（dated 2026-12-20）**
>
> - 上一轮台账：`docs/progress/p8-round2.md`（2026-12-19 开册，主语是**旧版**路线图的阶段 2；
>   格 1~7 已交付，册内仍有未勾项，未到整轮收口的状态词）
> - 本轮主语：`resume/project-roadmap.md`（**2026-12-20 版**）第四节「任务 1：把检索评测从
>   『回归哨兵』升级成『分辨力表』」。**两个「阶段 1」不是同一个东西**：`docs/progress/p8-round1.md`
>   标题里那个是旧版编号，指 agent 接 HTTP / 真嵌入基线 / 真环境档那三格；本册说的是新版路线图的
>   第一阶段（「让证据具备分辨力、让旗舰能力可达」）。引用时按册名点，别按「阶段 1」这个词点。
> - 上一组被本格否证的读数：`docs/progress/p8-round1.md` 的「真嵌入基线探针与第一组数字」一节
>   （格 5）——那一节自己已经写下「这组数是回归哨兵，不是分辨力证据」并登记了「候选宽度收到远小于
>   库容是独立一格」。本格就是那一格的第一半。
> - 状态词表与「一轮一份」的口径：`docs/progress.md` 的「状态词」小节
>
> **开册时不排后续格的顺序**：任务 1 的后半（扩语料、消融四列、第三身份档）与任务 2/3 的前置
> 今天没有裁定，理由同上一册那条。

## 这份册是什么、不是什么

**是登记 + 读数，不是计划。** 每格带登记方、可复现判据、被现量否证的句子、未验项四件套；
不写百分比、不写预计行数。本格另带一条别的册没有的东西：**它交付的第一件事是让上一组数变红**，
所以「RED 有没有牙齿」本身就是这一格的验收项（路线图第 1 步原话）。

## 格 1 · 候选窗覆盖率：字段、判定分支、报告头（2026-12-20，任务 1 的实现步骤第 1 步）

**登记方**：`resume/project-roadmap.md` 四·任务 1「收窄候选窗」那一小节的第 ① 步——
「先只加覆盖率字段与 `INCONCLUSIVE` 那一支，跑一次现有三通：预期当场从 OK 翻成 INCONCLUSIVE。
这一步是整个任务的 RED，它证明新判据有牙齿」。

### 0. 设计：为什么闸在 25% 而不是在目标带宽 10%

路线图要跑的窗口是库容的 5%~10%，而 `INCONCLUSIVE_COVERAGE_MAX` 定在 **25%**。两个数刻意分开：

- 合成一个数，这条闸就变成**计划的重述**——它只能回答「跑没跑在计划上」，回答不了它唯一该回答的
  问题：「这组数还构不构成证据」。「窗口占 18% 的库」是**能用的读数**，只是没跑在最紧的那一档上，
  报告为此会写明上限而不判死。
- 25% 的含义是「四分之一的库每次都能被拿到」。到那一步，「期望证据进不了候选集」这件事的
  发生率已经薄到分不出链子好坏——而这正是 recall 与 hit 唯一的分辨来源。
- 判据用**严格大于**而不是大于等于：边界上要能钉住一个用例
  （`test_coverage_exactly_at_the_limit_is_still_evidence`），两边都含住会让阈值日后挪一格就双红。

分母选 `indexed_rows` 而不是 `chunks`：候选是从**索引**里捞的，两侧不等时（那另有判定分支）
拿块数算覆盖率会把「索引缺行」洗成「窗口够窄」。**上限封在 1.0**：窗比库宽的时候每次都是整库在手，
166% 那种数没有可读的含义，而它要翻的那一档与 100% 是同一档。

### 1. 交付清单（文件级）

- `src/kb/tools/retrieval_baseline_read.py`：模块 docstring 第五条口径之后新增**第六条**
  （「窗口盖住库时这张表不再是证据」，并把原来的「五条」改口为「六条」）；新常量
  `INCONCLUSIVE_COVERAGE_MAX = 0.25`；`WorldFacts` 新增**必填**字段 `candidate_width`
  与 `coverage_ratio` 属性，构造期按 `minimum=1` 校；`judge` 在世界自洽那一支之后新增覆盖率分支；
  `report_lines` 报告头新增一行 `- 分辨力：候选窗 W / 索引 N 行 = 覆盖 P%（判据上限 25%）`；
  `__all__` 多一枚常量。
- `src/kb/tools/probe_retrieval_baseline.py`：`read_case` 与 `run_probe` 各加一个可选的
  `config: RetrievalConfig | None` 覆盖参数（留空即全局口径）；`_facts` 多一个**必填**关键字
  `candidate_width`，值从**这一轮真的传下去的那份 config** 里取，不在 `_facts` 内重算
  `from_settings`；模块 docstring 第 1 条补一段「唯一被允许动的常数是候选窗」及其两条连带约束。
- `tests/test_tools_probe_retrieval_baseline.py`：93 发 → **105 发**。新增覆盖率算式两发、构造期
  校验一发、判定分支五发（含正对照与反方向锚）、报告头发子、`read_case` 透传一发、
  「收窄只动宽度」一发，以及**同一棵树换回宽窗即翻 INCONCLUSIVE** 的第二发 e2e。
  助手 `_facts()` 的世界从「4 块 / 4 行」改成「40 块 / 40 行 / 窗 4」，`_facts` 因此多一个键。

**零 `Settings` 字段、零 `.env` 改动、零迁移、零新依赖**——与路线图那句「不加新依赖」一致，
也避开 `tests/test_env_example.py` 那格模板对拍（规矩 22：模板对我禁写）。

### 2. 判据与现量（每条都跑过）

```bash
uv run pytest tests/test_tools_probe_retrieval_baseline.py -q          # 105 passed
uv run ruff check src/kb/tools/ tests/test_tools_probe_retrieval_baseline.py
uv run ruff format --check <同上三份>
uv run mypy src/kb/tools/retrieval_baseline_read.py src/kb/tools/probe_retrieval_baseline.py
grep -rn "WorldFacts(" src/ tests/                                     # 恰好两处，都已带 candidate_width
```

牙齿的正对照跑在离线侧（不需要凭据，因此它进得了默认门禁，这是本格比真跑更承重的一格）：
`test_run_probe_end_to_end_against_a_stubbed_transport` 传 `_narrow_config(settings)` ⇒ OK；
`test_the_default_window_flips_that_same_world_to_inconclusive` 同一份 Lite 文件、同一套替身、
同一个语料指纹，只把 `config` 留空 ⇒ `INCONCLUSIVE` 且理由里有「候选窗」那一支。
两发之间唯一的差就是窗口，所以翻档不能被归因成「世界没种成」或「链子换了」。

`50 / 56` 这一格是按 2026-12-19 三通真跑的形状**原样**钉的
（`test_a_window_covering_the_library_is_not_discriminating_evidence`）：覆盖率 ≈ 89.3%，
理由句里同时出现宽度、行数、百分比三个数——
规矩 10 那句「要说该动哪个旋钮」在这里的落点。

全库那一通（**命令 `make test`，即 `uv run pytest -q`，不带 `--cov`，范围是全库**）：

```
6670 passed, 31 skipped, 111 warnings in 193.29s (0:03:13)      # 退 0
```

- 31 条 skip 全是 `RUN_INTEGRATION=1` 那一族与 `tests/server_gate.py` 的点名，**不是本格引入的**。
  按规矩 24：`collected − passed` 推不出 skip 枚数（模块级 skip 不进 collected），所以这里只报
  上面那行字面值，不做减法。
- 同一次改动**先后两通**计数逐字相同（6670 / 31 / 111）而秒数是 194.58 与 193.29。
  这两通之间代码一字未动，故它兑现的是本仓那句「秒数永远不是常数」，
  而不是「本机比昨天慢」。
- 111 这个数字**只在这一条命令 + 不带 `--cov` + 全库这一组条件下成立**，换任一条件就换一个数
  （`--cov` 会多出一批 `ResourceWarning`）。别把它与别的轮的 warnings 数比。
- 本格落地前 `tests/test_api_docs.py` 曾在本工作树里红过三发（用户在进行中的运维面改动），
  落地那一通它 14 passed——**那三发不是本格修的，也不是本格造成的**。

### 3. 本格写下又被现量否证的句子

1. **「`WorldFacts.candidate_width` 给个默认值 `CANDIDATE_WIDTH`，既有的 93 发就一字不动」**。
   这句在落笔时是「向后兼容」，现量之后它是**判据的空转**：有默认值就意味着「忘了传」也能算出一个
   好看的覆盖率，而报告头那行字与那几十次 RPC 再没有关系。改成必填，代价是助手与两处构造点各加一行
   ——那两行正是这道闸需要的接线证据。`rejections` 那一枚仍带默认，因为它有「通常为空」这个真语义，
   而宽度没有。
2. **「收窄窗口就是 `RetrievalConfig(candidate_width=6)`」**。这是路线图那段示意留给的最大一个坑，
   现量方式很直白：真跑出来 **24 条用例全部跑挂**（`跑挂的用例：qa-01…等 24 条`），理由句读起来
   像链路坏了。原因是裸构造同时把 `collection` 换成默认的 `kb_chunks`、`embedding_model` 换成空串
   （= **不钉语义空间**）、`expected_vector_dim` 换成 0（= **不校验维度**），三样都是 `from_settings`
   才给的。修法只有 `dataclasses.replace(RetrievalConfig.from_settings(settings), …)`，
   并为此单发一条断言（`test_narrowing_the_window_keeps_the_rest_of_the_config`）。
   **症状与「检索链坏了」同形而成因是配置装配**——这一条的价值大于本格那五行判定代码。
3. **「助手世界保持 4 块 / 4 行，窗口给 1 就算窄窗」**。现量：1/4 = 25% **正好压在闸的边界上**，
   于是九十来条与窗口毫无关系的断言全部挂在阈值的一次挪动上。改成 40 行 / 窗 4（覆盖 10%），
   刻意离边界两个档次；连带 `test_index_row_count_must_equal_the_chunk_count` 的构造从
   `indexed_rows=3` 换成 39——3 行对窗 4 会 cap 成 100%，那一发的 `reasons[0]` 会被覆盖率那一支抢走，
   而它要孤立的只有计数。**改数不改断言**，别把「断言跟着实现走」当成处理办法。
4. **路线图那段数据结构示意写的是 `index_rows`，本仓已有字段名是 `indexed_rows`**。不是否证，
   是命名对齐；记下来是因为「示意不是既有代码」这条在格 2 的消融那一段还会再撞上（那里撞的是
   `AblationReading` 与既有 `CaseReading` 的关系）。

### 4. 未验 / 在册（别读成已验）

- **真上游那一通没跑**。路线图第 1 步要的是「跑一次现有三通，预期当场翻 INCONCLUSIVE」——那是
  真百炼 embedding + 真语料那一档，需要用户把凭据放进进程环境。本格只有**离线等价物**（同一棵树、
  同一套替身、只换 `config` 的两发 e2e），因此这句话今天到**替身级**，不到「真跑已复核」。
  真跑那一通归格 4（要连着烧几十次 embedding 调用，与消融四列同批跑才划算）。
- **消融四列与 `--candidate-width` / `--ablate` 旗标未做**（格 2）。今天 `read_case` 与 `run_probe`
  能吃 config，但 CLI 还敲不出那个数；`AblationReading` 值对象零实现。
  （**已于 2026-12-21 的格 2 交掉**：三枚旗标、值对象、四列判定分支、Lite 档反饱和锚齐备。）
- **`distractor_ids` 与逐用例硬负例计数未加**（格 3）。所以「recall 掉了」与「干扰项变多了」
  今天在这张表里**仍然是同一种形状**——这正是规矩 10 禁止合并的那一格，未收口。
  （格 2 交的是**读数侧那一半**：`CaseReading.distractors` / `.distractor_hits` /
  `AblationReading.hard_negative_hits` 与渲染，探针的调用点仍不传值 ⇒ 该列现量恒为 `-`。
  **语料侧标注与「同一版本对不能既是期望又是干扰项」那条闸的真数据仍未收口**，还是格 3。）
- **扩语料未做**（格 3）。库容仍是 56 行，因此 25% 那道闸在本格的真实形状上是「拦住了 89%」，
  而不是「在一座有几百块的库上量出带宽内的差异」。
- **第三身份档未做**（格 5）：`_identity_tiers()` 仍只认两档，`seed_world` 仍不读
  `PolicyDoc.owner_departments`。
- **本格未跑本轮自己的 `PINNED_FINGERPRINT` 相关改动**（语料一字未动，两族指纹不变）。
- 文档闭环未做：`README.md` 那张表要加一行「已被分辨力档取代」（**不删原行**）、
  `docs/progress.md` 索引要挂本册、`CLAUDE.md` 现状段要换当前轮，都在本轮的收尾格里。
  `.claude/rules/evaluation.md` 那条「读基线数之前先看窗口与库容量之比」**本格已就地改口**
  ——它从「读的人记得看一眼」升成了判定分支加报告头字段，那一处是活文档，不等收尾格。

## 格 2 · 消融四列与三枚旗标：`retrieve_staged` / `--candidate-width` / `--ablate` / `--reranker`（2026-12-21，任务 1 的实现步骤第 4、5 步）

**登记方**：路线图四·任务 1 步骤 4（「加 `--candidate-width`，把窗口收到库容 5%~10%，重跑取第一组
**有分辨力**的数」）与步骤 5（「加 `--ablate` 四列；同时决定 rerank 列用真模型还是标恒等」）。
格 1 §4 那两条在册各收一半：旗标、四列、判定分支**齐**，真跑那一通**仍欠**（格 4）。
路线图谱选了「标恒等」那一支，`--reranker bailian` 是留给下一通的入口而不是已交付的读数。

### 0. 设计：这一格每个选择都是在「两种都不报错的写法」里选会报错的那种

- **链路侧只多一个入口，且它就是生产那一跳**：`retrieve_staged(client, query, stage=…)` 与
  `retrieve` 共用同一批私有件（`_visibility_of` / `_recall_dense` / `_recall_sparse` / `fuse` /
  `rerank_visible`），而 `retrieve` 本身被改成 `stage=RERANKED` 的薄壳。所以「消融量的是线上那条链」
  不需要用例维持——**它在结构上成立**。反面的写法（在链路外面另写一份分档版）量到的永远是那一份新的，
  两半之差会先被读成「融合的收益」。
- **`RetrievalStage` 是新枚举，不给 `RankSource` 加成员**。两枚枚举回答两个问题：`RankSource` 问
  「这一行的次序谁定的」（它是前端契约镜像钉着的两值枚举，加成员当场红），本枚举问「这一次检索跑到
  哪一步为止」。合成一格就没法说「单路列里 `source` 仍是 `FUSED`」那句真话。
- **四列共用同一次 embedding，靠的是把装配公开出来**：`services/retrieval/ask.py` 里
  `build_text_query`（套档位 → 对账 → 构造查询 → embed，返回**查询 + 套完档位的配置**两样）从
  `retrieve_by_text` 里分出来，后者成为它的用户。两种备选都被否掉：给 `retrieve_by_text` 加一枚
  「只装配不检索」的旗标会把两个返回形状塞进一个函数，调用方仍要判 `if`；在探针里重抄那四步等于
  给同一条链造第二个实现，**改一处漏一处且漏的那处不报错**。交回 `cfg` 而不是让调用方自己再
  `from_settings` 一次：`profile` 是在函数里套上去的，少这一个返回值四列就会拿两套截断跑。
- **恒等重排是默认档，而报告头必须说出当时挂着的是谁**：`WorldFacts.reranker` 做成**必填**。
  恒等映射不改变次序，于是末列与融合列同数是**算术必然**；把它读成「重排没有收益」是本探针最贵的
  一种错，而唯一挡得住它的就是那一行字与真正跑的那次重排是同一个东西（不是标签，不是注释）。
  真重排要显式 `--reranker bailian`；`build_reranker` 交出（重排器, 报告里印的名字）两样而不是只交
  重排器——名字由装配点说出，调用方自己再读一遍 `settings.rerank_model` 就有两个真值来源，
  分叉的方向是「报告说跑了真重排，实际挂的是替身」。
- **消融表只吃 staff 档，且末列**复用**为主表那一行**。blind 档的召回合法为 0（那正是它存在的理由），
  并进四列就会出现「dense 比 reranked 差」这种由权限而非排序造成的差，那张表就废了；`ablation_reading`
  与 `_read_all` 两侧同一口径。末列不重跑：跑两次就有两个数，而报告只有一张主表，读者无法知道它来自哪一次。
- **`hnsw_ef_search` 不跟窗口一起缩**（对路线图那段示意按「示意」处理，格 1 已定过一次这条纪律）。
  ef 是 HNSW 图自己的扫描深度（「索引愿意找多远」），`candidate_width` 是「拿回来几行交给融合」。
  把 ef 钉到窗上会让收窄窗口同时收窄搜索半径，于是 dense 列的下降**混合两个变量**——而这张表唯一的
  用处就是逐段分离变量。它也不改变离线替身能看到的形状（`sweep.py` 早已定案 ef 是不可观测轴），
  真要量 ef 得另开一格扫它，而不是顺手跟着另一个旋钮动。
- **两族失败分两档记**：`build_text_query` 那一步挂 ⇒ **四列各记同一条 error**（交三列会被 `judge`
  折成「消融表与名单不符」，把人指向语料而不是装配）；某一段 `retrieve_staged` 自己挂 ⇒ 只记那一列，
  其余三列仍是数据。前者是「这一格压根量不了」，后者才是「这一段链路量不了」。
- **名单漂移在 import 期对拍，次序也拍**。读数层刻意只放字符串 `STAGE_*`（它不许连着向量层），
  代价是两处名单可能分叉；探针在 import 期比 `STAGES` ↔ `ABLATION_STAGES`，不等抛
  `ProbePrerequisiteError`（退 2 那一族，不是退 1）。次序反了会把「加这一段值不值」读成相反的那句话。

### 1. 交付清单（文件级）

- `src/kb/services/retrieval/pipeline.py`：新枚举 `RetrievalStage`（四值）+ 常量 `STAGES`（次序即链路序）；
  `RetrievalResult` 新增**带默认值**的 `stage` 字段（生产调用点一个字不改，默认即完整链路）；
  新入口 `retrieve_staged`；私有件 `_single_column`（该路没跑成 ⇒ **抛**而不是交空集——空集会被
  评测折成「这一列召回 0」，而真实原因是「这一列量不了」）；`_recall_codes` 的返回型从 `list` 改成
  `tuple`（两个消费点一个是原样透传、一个是拼接；交可变列表进去会让同一份留痕在两列上一个是 list
  一个是 tuple，而 frozen dataclass 的 `__eq__` 判它们**不相等**——这一条现量过）；`retrieve` 改为薄壳。
  模块 docstring 补一段消融那一段的立意（「生产不传它」+「末列与线上同一个函数体」）。
- `src/kb/services/retrieval/ask.py`：`build_text_query` 升为公开入口并多返回一份 `cfg`，
  `retrieve_by_text` 变成「装配 + `retrieve`」两步；docstring 新增一段说清**为什么公开它**与
  **为什么不给生产入口加旗标**。生产语义一字未改，判据是 `tests/test_retrieval_ask.py`
  **一份未动**（534 行 / 25 发）而它原样绿。
- `src/kb/tools/retrieval_baseline_read.py`：模块口径从六条改口为**七条**（新增「消融表量的是
  走完几段，不是跑了几次」）；`STAGE_*` 四枚 + `ABLATION_STAGES` + `RERANKER_IDENTITY`；
  值对象 `AblationReading`（构造期挡未知列名 / 挡计数越界 / 挡缺指标列；`is_perfect` 在**无计分行时为
  False**，空表不构成饱和证据）；`ablation_reading` 从 `summarise_tier` 折而不自己算第二遍；
  `CaseReading` 新增 `distractors` 字段与 `distractor_hits` 属性，构造期挡「同一版本对既是期望又是
  干扰项」；`WorldFacts.reranker` **必填**；`judge` 新增消融三支（缺一列 / 多出列 / 四列全满分）；
  `report_lines` 新增 `## 消融四列` 一节与两条说明句（恒等免责、未标注免责）；`__all__` 多七枚。
- `src/kb/tools/probe_retrieval_baseline.py`：新旗标 `--candidate-width` / `--ablate` / `--reranker`
  （**刻意不用 `choices=`**：那会让一次敲错变成 argparse 自己的 `SystemExit`，绕开「前置不齐」那句
  把人指到该改哪个旗标的话术）；`probe_config`（只换宽度，从 `from_settings` 派生再 `replace`）；
  `build_reranker` 两档 + `_IdentityReranker`；`read_case_stages`（一次 embed、四次 staged）；
  `_read_all` 从 `run_probe` 拆出（后者已在管事务与生命周期）；`read_case` 的 `reranker` 改成**必填**；
  `_common` 多收 distractors；import 期名单对拍；模块口径从五条改口为**六条**。
- `tests/test_retrieval_pipeline.py`：**24 发 → 38 发**。逐列钉「只发该发的那次 RPC」（dense 列只发
  稠密、sparse 列不碰重排器、fused 列不问重排器）、四列同一截断、未跑那一路记 0 而不是记空、
  无向量填不满 dense 列、单列仍报 ACL 丢弃但不带重排/融合降级码、`retrieve` 恒等于 `RERANKED`
  那一列、维度校验排在每一列之前。
- `tests/test_tools_probe_retrieval_ablation.py`：**新建 43 发**，覆盖读数层（名单与序、构造期三支、
  `is_perfect` 两向、列的折法与主表同一算式、blind 不进列、硬负例 `None` vs 0、标注矛盾当场拒、
  判定三支含正对照、渲染含恒等免责句与真重排档的反向措辞）、装配层（三档重排器、`--reranker bailian`
  的参数表与 `api/wiring.make_reranker` 对拍——含 `base_url` 那条承重负锚）、`probe_config` 的
  「只动宽度」、四列共用一次 `build_text_query`、装配失败落四列、单列失败不落其余三列、末列即主表行、
  blind 不进任何列，以及 CLI 三枚旗标经 `main` 的接线（含默认档守恒）。
- `tests/test_tools_probe_retrieval_baseline.py`：**105 发 → 106 发**，新增
  `test_ablation_splits_that_world_into_four_discriminating_columns`（Lite 真往返那一档的反饱和锚）。

**零 `Settings` 字段、零 `.env` 改动、零迁移、零新依赖**——三枚新旋钮全是 CLI 旗标而不是配置项，
因此既不需要重跑 `make env-example`（规矩 22），也不让「窗口收多窄」这件事经 `.env` 读到跑它的那台
机器（承 P5 定案 9 那条理由：进 Settings 就等于让基线在他机不可复现）。

### 2. 判据与现量（每条都跑过）

```bash
uv run pytest tests/test_tools_probe_retrieval_ablation.py -q      # 43 passed
uv run pytest tests/test_retrieval_pipeline.py -q                  # 38 passed
uv run pytest tests/test_tools_probe_retrieval_baseline.py -q      # 106 passed
uv run pytest tests/test_retrieval_ask.py -q                       # 25 passed，文件一字未改
uv run ruff check src tests && uv run mypy src                     # 均绿
grep -rn "retrieve_staged(" src/                                   # 恰好三处：定义 / retrieve 薄壳 / 探针
grep -rn "build_text_query(" src/                                  # 一处定义 + 两处调用，无第二份装配
```

**Lite 档 A/B 两通**（同一棵树、同一份窄窗 6、同一套 `EmbeddingsClientStub`，只换 `ablate`。
量具在 `/tmp` 不入库，做法是包住 Lite 客户端的 `search` 计数并读 `stub.inputs`）：

| 档 | 报告头 | VERDICT | embedding 批条数 | `client.search` 次数 |
|---|---|---|---|---|
| `ablate=False` | 窗 6 / 索引 56 行 = 覆盖 10.7% | OK | 80 | 48 |
| `ablate=True` | 同上 + 「重排器：`identity`」 | OK | 80 | **96** |

消融表本体（2026-12-21，**替身级**，那十篇未扩）：

```
列          用例   计分   跑挂   recall      hit      mrr     ndcg    硬负例
dense      12   12   0    0.375   0.4167   0.2569   0.2765      -
sparse     12   12   0        1        1        1   0.9933      -
fused      12   12   0   0.9583        1   0.6389    0.717      -
reranked   12   12   0   0.9583        1   0.6389    0.717      -
```

四条读数与**它们各自不能顶替什么**：

1. **embedding 批条数 80 = 56 块正文 + 24 条问句**，两通逐字相同 ⇒「四列共用一次向量化」是量出来的
   而不是注释；问句仍是 24（12 staff + 12 blind）而不是 12×4+12。
2. **检索 RPC 从 48 翻到 96**：`retrieve_staged` 的 fused / reranked 两列各自重跑一遍双路召回
   （staff 每格 6 次而非 2 次）。这一格是**成本不是缺陷**——共用召回前缀会把「哪一段动了」与
   「前缀有没有被复用」混起来，而这里烧的只是 Lite 上的往返。真服务端那一档倍数同形、**未量**。
3. **`reranked` 与 `fused` 四指标逐位相同**：报告头印着 `identity`，表下那句话印着「同数是算术必然」，
   所以这一格**不含**重排收益。真收益要 `--reranker bailian` 那一通（未跑，见 §4）。
4. **`sparse` 列 1.0 而 `dense` 列 0.375 是两把尺子的形状，不是链路强弱**：`StubEmbedder` 的向量
   共线（COSINE 同分，dense 交回哪几行由索引次序决定），而 BM25 在十篇字面重合高的正文上确实召回得动。
   于是「融合把 recall 从 0.375 抬到 0.9583」这一句**方向可读、百分点不可读**——它读的是
   「一条瘸腿路被另一条救回来」，不是「RRF 值 0.58」。

全库那一通（**命令 `make test`，不带 `--cov`，范围全库**；工作树同时带着用户在进行中的运维面改动）：

```
6728 passed, 31 skipped, 111 warnings in 231.86s (0:03:51)      # 退 0
```

- 对格 1 那通的 6670，差额 **+58** 且**逐文件分解刚好对上**：新建 43 + pipeline 14 + baseline 1。
  这句话只在这组条件下成立（同命令、同范围、不带 `--cov`），别当基线常式（规矩 24）。
- 31 条 skip 与 111 warnings 与格 1 逐字相同，**不是本格引入的**，也不与别的轮次的 warnings 数比。
- 秒数从 193.29 走到 231.86：本格确实新增了 Lite 往返，但「秒数不是常数」那一族也在同一通里，
  **未拆开归因**。

### 3. 本格写下又被现量否证的句子

1. **「反饱和锚要等新语料才可能绿」**——路线图步骤 5 与格 1 的在册都把这条锚挂在「扩语料之后」。
   现量：**在原来那十篇 / 56 行库上、窗 6，锚当场就绿了**（十六格里已有多格不是满分）。
   于是这句话要反过来读：它绿的原因在替身档上是 dense 那一路被共线替身打瘸，**不是题目变难**。
   本格因此把这条锚的定位写死：**它挡的只有「四列全满分」那一个形状**（那是饱和的充分证据），
   它不证明「有分辨力」——后一句今天仍只有格 3 的硬负例能给，`--ablate` 换不来。
2. **「`--ablate` 就是跑四次完整入口」**——落笔后才发现形状不对：那会发四次查询 embedding，列间差里
   混着向量差。改成一次 `build_text_query` + 四次 `retrieve_staged`（`read_case_stages`）。
   代价是 `ask.py` 必须公开装配那一半，也就是本清单里最大的一处生产文件改动——**它不是顺手重构**。
3. **「消融四列会把检索 RPC 乘以四」**。现量是 ×2（48 → 96）：单路那一列各只发一次，fused 与 reranked
   各重发双路，blind 档压根不进表。原先那句是按列数推的，不是按调用点数的。
4. **`RerankHit` 没有 `.document`**。首版断言写的是「恒等替身把正文原样退回」，`AttributeError`；
   它的字段是 `(index, score)`，次序靠下标。改锚为「恒等档保持候选次序」，并顺带钉住**替身不做
   `top_n` 截断**（截断只发生在链路末端那一格）——否则末列与融合列的同数会有第二种成因。
5. **「报告头印 `bailian`」**——`build_reranker` 交出的名字是 `spec.model`，默认档位下现量为
   `qwen3.7-text-rerank`。通路名与模型名不是一回事，这一格印错就是让读者以为跑了别的档位。
6. **「一份只含 blind 用例的数据集就能证『blind 不进任何一列』」**——造不出来：标注契约上有三支闸
   （负断言必须带 `positive_control`、空期望必须带 `expected_refusal`、`positive_control` 必须指向
   **同一数据集内**的用例），单用例的 blind 集在构造期就炸。那一发因此改成**正向**断言（staff 在列里、
   blind 只在主表），而不是弱一格的「表里没有 blind 行」；`pytest.fail` 那一版写法一并撤掉。
   同批把「期望/干扰同对 → 抛」钉成一支正向锚。
7. **路线图示意的列名与字段型**：`stage` 那里写 `"rrf" / "rerank"`，本仓落 `fused / reranked`
   （与 `RetrievalStage` 的 value 同串，因为报告列名与链路枚举必须能互读）；
   `hard_negative_hits: int` 落 `int | None`——`None` 说的是「这套用例一条都没标注」，
   填 0 会把它说成「标了且都没挤进来」，而这两句话要动的旋钮相反（规矩 10 的落点）。

### 4. 未验 / 在册（别读成已验）

- **真上游那一通仍未跑**（格 4）。本格所有数都只到**替身级 + Lite**：`EmbeddingsClientStub` 的向量、
  Lite 的 BM25（IDF 只在 segment 内统计，服务端不是）、恒等重排器。**没有一条本格读数可以进
  `README.md` 那张表**。路线图验收句要的「四列不全为 1.0 且报告头写着 coverage_ratio」今天在场，
  但它是替身档那一格；验收要的是真嵌入那一档。
- **`--reranker bailian` 那一档从未真挂过真重排器**。它有离线锚（参数表逐键对拍 + `base_url` 那条
  承重负锚 + 装不出来退 2 + 敲错名退 2），但**零次真往返**：要一对真凭据，且要恒等档与 bailian 档
  **各跑一遍**才谈得上「重排收益」。路线图那两选项里本格交的是「标恒等」，另一支没做。
- **`distractors` 的调用点恒空**：读数侧的字段、计数、渲染、标注矛盾闸都在，而 `_read_all` 不传值
  ⇒「硬负例」列现量恒为 `-`。**别把这一列的 `-` 读成「没有硬负例挤进前列」**；语料侧标注是格 3。
- **三枚旗标的组合只在窗 6 那一档上验过**。更窄的窗（覆盖 <5%）、`config` 与 `candidate_width`
  互斥那一支、窗小于截断那一支各有离线锚，但没有真跑读数。
- **ef 轴依旧不可观测**：本格只是决定「不跟着窗缩」，`sweep.py` 那条定案原样在册。
- **三份文件越过长线**（本仓「典型 200~400、单文件最大 800 行」）：
  `src/kb/tools/probe_retrieval_baseline.py` 1318（HEAD 时 984，本格 +334）、
  `src/kb/tools/retrieval_baseline_read.py` 838（HEAD 时 633，本格 +205）、
  `tests/test_tools_probe_retrieval_ablation.py` 897（新建）。判据
  `wc -l src/kb/tools/probe_retrieval_baseline.py src/kb/tools/retrieval_baseline_read.py tests/test_tools_probe_retrieval_ablation.py`。
  HEAD 时 `src/` 越线的是三枚（`vectorstore/client.py` 1048 / 本探针 984 / `services/roster/users.py` 959），
  本格把枚数推到**四枚**。**没拆的理由登记在这里而不是悄悄留着**：消融的读数与主表的判定共用
  `summarise_tier` 与 `judge`，按现在的依赖方向拆出第三份会形成 import 环（`judge` 要吃
  `AblationReading`，而折那一列要吃 `summarise_tier`）。真能下刀的缝在**更下面**——把指标与
  `summarise_tier` 抽成一份 `retrieval_metrics`，两份读数层都向下依赖它；那是一格独立的重排，
  与格 3 的扩容不同批，**别在扩语料时顺手做**。
- **文档闭环未做**：`README.md` 那张表加一行、`docs/progress.md` 挂本册、`CLAUDE.md` 换当前轮，
  都在本轮的收尾格里。`.claude/rules/evaluation.md` 已就地补上消融四列的口径（活文档不等收尾格）。

---

## 格 3 · 扩语料到 51 篇 + `distractors` 标注十六格（2026-12-21，任务 1 的实现步骤第 2、3 步）

**登记方**：`resume/project-roadmap.md` 四·任务 1 的步骤 ②「扩语料到 40~60 篇，按三层造硬负例」
与步骤 ③「在标注里加 `distractors`，报告里加逐用例硬负例计数」。格 2 交的是**量具**（那一列怎么算、
怎么渲染），本格交的是**那一列的真值来源**——没有标注，硬负例列永远 `-`（格 2 §4 那条在册就此销账）。

### 0. 设计：这一格的代价主要不在代码量，在**它让本册前面几格的话换意思**

1. **41 篇新正文是我们自己写的，这不是补语料而是还原状**。本机 `docs/data/` 只有十份，
   路线图要的 40~60 篇只能造。于是 R2 那条自证边界（「判据与正文不同出一手」）**只剩最初十份撑着**：
   41 篇的**取材、措辞、每篇该在哪一格当噪声**全是我们定的，写正文时已经知道要出什么题。
   本格不主张这条没受损——主张的是它被登记成降级（见 §4 第一条），
   且 `rules/evaluation.md` 那句「抄录集不是真实语料」从此要按两半读。
2. **标注表从此是混合件，且新那一列 100% 自标**。qa-01…qa-16 的**问句与金标要点**抄自
   `docs/data/QA.md`，qa-13…qa-16 连同**全部 `distractors` 列**是本轮自标——那张表压根没有干扰项这一列。
   所以「hard_negative_hits 这一列」的证据强度**低于**「recall 那一列」：前者的标注与正文同源。
   这句话必须写在读数之前，否则四列里那一格会被读成与其余三格同一强度。
3. **处置原则是改用例，不是改语料**。新语料当场否证了抄录表的一行（qa-11 的「现行制度未规定」，
   见 §1）。改 `policies/*.md` 也能让它重新成立，但那是**让被审的对象改写审计报告**——
   与 R2 立项的理由正面冲突。所以这条原则写进 `policy_corpus.py` 模块头，且**逐格处置只认这一侧**。
4. **`distractors` 不是负断言**（`EvalCase` 的三支闸原样绕开 `positive_control` 那条）。
   它说的是「召回了也别当证据」，与「召不回」是两种断言；把它算进负断言会让每条正档都被要求写正对照，
   那条闸（R2 的结构化处置）就失去指向。同一条理由决定了**只作干扰项的文档算「被引用」**——
   否则有人会缩 resolver，而缩 resolver 恰好把硬负例从环境里摘掉。
5. **支持正确答案的文档进 `gold`，只是「长得像」的进 `distractors`**（判据写在 `_staff` 的 docstring）。
   这一条是本轮唯一能防止标注自证崩塌的东西，两种歪法都不报错：把「其实也对」的标成噪声
   ⇒ `hard_negative_hits` 罚一个正确答案、`recall` 与它互抢同一批命中；把噪声抬进 `gold`
   ⇒ `recall` 分母里出现本不必召回的文档，「窗口收窄」那一列的下降会被读成检索坏了而不是标注变了。
   按这条判据，36 §6 / 31 §11 / 35 §7 / 50 三处从噪声升为期望证据，而 28 移动办公设备**没有**升
   ——它讲的是携入设备的网络准入，不是数据外发的禁止项。
6. **两种扩容动机必须分开，否则就是装饰性扩容**。路线图要的是**难例**（同主题不同阈值 /
   例外覆盖一般 / 跨部门近似条款），顺带才得到**更宽的库**（覆盖率从 89% 掉到 5.9%）。
   于是本格钉两枚闸：`referenced_doc_keys` 的**闭集**（每篇要么被考、要么被显式登记为纯噪声，
   只豁免字面值登记的那一枚）与**逐用例硬负例枚数表**（防「删空」也防「无脑摊平」）。
   没这两枚，「41 篇 / 50 枚标注」读起来像工作量而不像分辨力。

### 1. 交付清单（文件级）

| 件 | 内容 |
|---|---|
| `src/kb/evaluation/policies/*.md` | 新增 **41 份**自写正文（编号 11…51，合计 365,067 字节 / 793 块）；`07` 的正文一字未动，只改它的**角色**（从「什么都没标」变成登记在册的唯一一篇） |
| `src/kb/evaluation/policy_corpus.py` | `POLICY_MANIFEST` 10 → 51；`PolicyCase.distractors` 与 `_staff` 的第 5 枚位置参；16 格逐格标注（50 枚干扰项）；qa-11 整条反转、qa-13…16 新增；`referenced_doc_keys` / `unasked_doc_keys` 两枚派生读数；模块头两段降级来历 |
| `src/kb/evaluation/dataset.py` | `EvalCase.distractors` 列 + 三种静默错配各一支构造期闸（expected∩dist / forbidden∩dist / 空期望+dist）；哨件编码加 `dist` 段（**有意抬 `dataset_sha256`**） |
| `src/kb/evaluation/corpus.py` | `CaseBlueprint.distractors`（本地键，与坐标层同一组交集闸）；`dataset_from_blueprints` 把「只作干扰项」算进被引用集；`declared_unreferenced` 不得盖过实际引用 |
| `src/kb/tools/probe_retrieval_baseline.py` | `_read_all` 把 `EvalCase.distractors` 传进 `CaseReading`（**格 2 §4 那句「调用点恒空」的销账点**）；口径 1 与口径 4 的来历重写（见 §3 第 3 条） |
| `tests/test_eval_distractors.py` | 新建 **20 发**：坐标层 / 蓝图层各一组形状闸 + 哨件方向两发（加标注必抬、重排不抬）+ 「只作干扰项不算多余键」+ blind 派生清空 + 两张表不许合成一张 |
| `tests/test_eval_policy_corpus.py` | 28 → **32 发**：新增逐用例硬负例预算、未点名集闭包、未考集规模、旧十篇反查；改名三发（见 §2） |
| `tests/test_tools_probe_retrieval_ablation.py` | 43 → **44 发**：硬负例集来自用例而非调用方 + 计数穿透到 `summarise_tier` |
| `tests/test_tools_probe_retrieval_baseline.py` | 枚数不变（106），翻档锚**换方向**（§3 第 1 条）+ 消融 docstring 换现量 |

**刻意没做的三件**：不补跨文档难题（多文档格 2 → 7 全是新语料的**结构后果**，不是改难旧题——
`test_the_multi_document_cases_are_pinned` 那句「没有一格是我们主动改难的」就是这条的闸）；
不动分块参数（抬 `max_tokens` 能让块数从 849 掉下来，但那是用改配置掩盖改数据，且会炸金标准指纹）；
不顺手拆 `retrieval_baseline_read`（格 2 §4 已登记那格属独立重排）。

### 2. 判据与现量（每条都跑过）

```bash
uv run pytest tests/test_eval_distractors.py -q          # 20 passed
uv run pytest tests/test_eval_policy_corpus.py -q        # 32 passed
uv run pytest tests/test_tools_probe_retrieval_ablation.py -q   # 44 passed
uv run pytest tests/test_tools_probe_retrieval_baseline.py -q   # 106 passed（三发 Lite e2e 合跑 72.75s）
uv run ruff check src tests && uv run mypy src           # 均绿
ls src/kb/evaluation/policies/*.md | wc -l               # 51
grep -rn "搬家" src/kb/evaluation/policies/              # 退 1（零命中）——qa-16 那条拒答的结构证据
```

**语料现量**（`tests/` 的夹具测的是形状，字节与块数走的是 parse+chunk 那一套真适配器，非 stub 非估算）：
51 篇 / 落库 **849** 块 / 索引回读 849 行 / **383,778** 字节。
抄录 10 篇：字节 1,529~2,326、块数 4~7、合计 56 块 / 18,711 字节；
自写 41 篇：字节 8,166~9,006、块数 17~24、合计 793 块 / 365,067 字节。
**两族分开报**：合并成一个区间会把「最窄的那篇」读成我们造的东西（现量最窄是抄录件 `onboarding`
1,529 字节，最宽是自写件 `production-data-access` 9,006），而两族之间差着**四倍量级**——
抄录件是摘要式条目表，自写件按十一小节全格式铺。这条形状差本身就是 §0 第 1 条那个降级的**度量**：
本轮覆盖率的下降几乎全部由自写件造成，而自写件的用词分布是我们选的。

**指纹两枚都是「按 key 排序」的派生数，且方向可重算**：
`corpus_sha` 从 HEAD 的 `94927eb667c6…` 抬到 `3337904fe9d4…`，而**把当前清单的前十篇单独喂给
`corpus_fingerprint` 仍逐字回 `94927eb667c6…`**——这一发是「41 篇是纯追加、旧十篇正文一字未动」的
方向证据（不是断言，是当场重算）。`dataset_sha` 从 `7637f10a509f` 抬到 `a4f1e387a8ac`，
抬的成因里有有意的那一格（哨件加 `dist` 段）。

**标注现量**：staff 16 格 / blind 16 格 / 蓝图 32；`distractors` 逐用例枚数
`[2,3,2,3,3,8,3,4,4,2,1,3,4,3,3,2]`，合计 **50**；多文档格 7（qa-03/04/06/07/08/12/16）。
被引用 50 篇 / 未考 32 篇 = **31 篇只在噪声列** + **1 篇两列都不出现**（`onboarding`，
即 `DECLARED_NOISE_DOCS` 登记的那一枚）。**32 是刻意留下的**：它限定了本轮读数的射程——
那 32 篇没有一道题在考「能不能把它们召回」，所以 recall 的下降读作「旧题在更宽的库上变宽」，
不读作「新语料上的检索质量已验」。补题即红，红话说的是「这篇从噪声升级成考题」。

**覆盖率的三个数**（同一棵树、同一套替身、窗 6 的主跑档）：

| 窗 | 覆盖率 | VERDICT | 说明 |
|---|---|---|---|
| 6 | 0.7% | OK | 主跑档，消融表在下面 |
| 50（全局默认） | 5.9% | OK | **不再翻档**——这就是 §3 第 1 条 |
| 400（含 `hnsw_ef_search` 同抬） | 47.1% | INCONCLUSIVE | 翻档锚的新方向 |

**消融四列（2026-12-21，替身级，窗 6 / 849 行）**：

```
列          用例   计分   跑挂   recall      hit      mrr     ndcg    硬负例
dense      16   16   0   0.0938    0.125   0.0365   0.0478      3
sparse     16   16   0   0.8854   0.9375    0.875   0.8475     26
fused      16   16   0   0.8542   0.9375   0.7396   0.7221     13
reranked   16   16   0   0.8542   0.9375   0.7396   0.7221     13
```

staff 档汇总 recall 0.8542 / hit 0.9375 / mrr 0.7396 / ndcg 0.7221；未召回格四发
（qa-03 缺 1、qa-04 缺 4、qa-06 缺 1、qa-07 缺 1）。四条读数与**它们不能顶替什么**：

1. **硬负例列第一次有数**（3 / 26 / 13 / 13）。但要说清它现在量的是什么：`sparse` 列 26 说的是
   「BM25 把标注为噪声的文档捞进了前列」，而 BM25 在 849 块字面重合的库上**本来就会**捞到同主题文档
   ——这一格高不等于链子坏。它此刻的用处是**逐用例对账**（哪一题的哪几篇挤进了前列），不是横向比强弱。
2. **`dense` 列 0.0938 是共线替身的读数，不是新语料变难**。与格 2 的 0.375 同向、更低，
   成因是库容 15 倍而向量彼此不分（`StubEmbedder`），所以这一列**不能**与 README 那张表里的
   任何真嵌入数并列（两侧后端、向量、题目三样都不同）。
3. **qa-04 那一格 0/4 全缺**：它是本轮唯一「四个期望分散在四篇」的跨文档格，窗 6 下五名里
   只装得下一篇。这一格是分辨力的**正面证据**，也是格 4 真跑时最该盯的一行。
4. **`reranked` 与 `fused` 仍逐位相同**：报告头印 `identity`，恒等替身下这是算术必然（格 2 口径 1）。
   本格没有动重排器，所以**这张表不含任何重排收益**，真收益仍等 `--reranker bailian` 那一通。

**全库那一通**（命令 `make test`，不带 `--cov`，范围全库；工作树同时带着用户在进行中的运维面改动）：

```
6753 passed, 31 skipped, 111 warnings in 291.24s (0:04:51)      # 退 0
```

- 对格 2 那通的 6728，差额 **+25** 且逐文件分解对上：新建 distractors 20 + policy_corpus 4 + ablation 1
  + baseline 0。**只在这组条件下成立**（同命令、同范围、不带 `--cov`），不是基线常式（规矩 24）。
- 31 skip / 111 warnings 与格 1、格 2 逐字相同，本格零引入。
- 秒数 231.86 → 291.24：本格确实新增三发 Lite 往返（语料 15 倍），但**未拆开归因**——
  「秒数不是常数」那一族与真新增混在同一通里。
- coverage 那一通另跑（**命令 `make test-cov`，即带 `--cov=src/kb`，范围全库**）：
  `6753 passed, 31 skipped, 191 warnings in 361.99s (0:06:01)` 退 0，`TOTAL 17695 语句 / 406 缺 / 98%`。
  - **warnings 从 111 涨到 191 是 `--cov` 那一侧的形状，不是回归**（规矩 24 明写这两通不同口径）；
    passed / skipped 两枚与不带 cov 那一通逐字相同。
  - **这一通的树里挂着用户在进行中的运维面**（`src/kb/api/ops.py` 27 语句 100%、
    `src/kb/services/ops/reads.py` 188 语句 10 缺 95%、`__init__.py` 2 语句），它们算进那 98%。
    所以**这个数只在「本工作树此刻的形状」上可复现**，抄到干净 HEAD 上会差零点几——按规矩 24
    只报数不外推，别拿它当「本轮交付树的基线」。
  - 本格那份 `policy_corpus.py` 落在 **91%**（160 语句 / 缺 15），缺的全部是**加载期的结构拒绝分支**
    （元数据行形状、标签名单、文件名两位序号、正文上下限、H1 空、行数不足）——盖它们要往仓里塞畸形
    正文文件，而那批文件一旦入库就是第二份会烂掉的语料。**登记为射程限制而不是待修覆盖率**：
    这些分支的行为锚在 `tests/test_eval_policy_corpus.py` 的构造期对拍格里（键表与文件表逐项对上），
    不在加载器本体的分支覆盖上。

### 3. 本格写下又被现量否证的句子

1. **「同一棵树只把窗口换回默认那一档，就从 OK 翻 INCONCLUSIVE」**——这句写在格 1，
   并且**真的做成了一发 e2e**。本格把语料从 56 块扩到 849 块，它当场从 INCONCLUSIVE 变 OK：
   默认窗 50 的覆盖只剩 5.9%。那一句当时同时钉着两件事（窗口够宽、库只有 56 行），
   而**没人说过其中一件会在扩语料时先倒**。处置不是放宽判据，是把锚换成**显式饱和窗**
   （`_SATURATING_WIDTH = 400`，只承诺盖过库容 25%，不再承诺与任何全局常数有关）——
   于是它测的是判据而不是库容量。库若长过 1600 行这一发会**红**，不是静默放行。
2. **「路线图示意的 25 条用例上下」**——现量落 16 + 16。按 QA.md 逐格判「这道题换库以后还成立吗」
   比的是**语义对得上**而不是数量凑得上：硬铺到 25 格就得给 9 篇题造不存在的难点，
   而按 §0 第 5 条那种标法（拿长得像当 gold）会让 `hard_negative_hits` **主动骗人**。
   这条登记为**对路线图的偏离**，不是路线图错了。
3. **「两档身份的理由是十篇文档的适用范围全是全体员工」**（探针口径 4 原话）。
   51 篇之后这句作为**正文事实**已经不成立——自写件里有面向名册（40）、访客与面试者（44）、
   供应商（22/23）、对外发布（51）的篇目。但**结论一字未改**：卡点从来不在措辞，
   在 `seed_world` 给每篇文档同一个 `owner_dept_id` 与同一个 `AclLevel.DEPARTMENT`，
   于是任何两个部门的成员可见集完全相同。第三档要改的是种世界那一侧（格 5 的立项理由因此更硬了）。
4. **「qa-11 是一道抗编造题」**——抄录表那行金标在十篇世界是真话，在 51 篇世界是假话：
   36 §11 规定了带薪照护假（每次 ≤3 天、全年 ≤7 天）且 §15 宣布专项细则覆盖一般制度。
   处置是按 §0 第 3 条**改用例**：qa-11 反转成覆盖识别（期望 leave-allowance、把 attendance 标成噪声），
   抗编造那一维交给 qa-16（搬家假）——它比旧题更可证，因为 36 §4 有一张**穷举的**假期种类总览表，
   「不在表上」是结构事实而不是我们的检索直觉。旧版那句「若只返回考勤制度会触发答案级
   `SUPPORT_INCOMPLETE`」也被现量否证（返回考勤制度也能覆盖要点），**没保留**。
5. **「未点名文档数是 1」**——按实际表数出来是 **0**：注释块写「每篇至少被点名一次」，
   而 `onboarding` 当时两列都不出现。首版那条断言写成 `len(forgotten) <= 1`，
   它既放过装饰性扩容又与注释块互相打脸。改成**闭集**（等于字面值登记的那一枚，多一篇即红）。
6. **「`hnsw_ef_search` 不跟窗口动」这条格 2 定案能原样带进饱和档**——带不进：
   `ef >= candidate_width` 是 `RetrievalConfig` 的构造期约束，只把窗抬到 400 会在配置那一步就抛，
   压根走不到判定表。定案本身没错（**收窄**时不该动 ef），错在把它读成「ef 永远不动」。
7. **「`EvalDataset` 的哨件只是提醒，加一列不影响既有基线」**——加 `distractors` 段当场抬
   `dataset_sha`（`7637f10a509f` → `a4f1e387a8ac`）。这是有意的账而非疏漏，但**它抬的那一刻
   格 1/格 2 报头里那个数就不再指同一批东西**，引用旧数必须连哨件一起引。
8. **「哨件编码字段集合已经稳定」**——为写这段来历去核 `_case_text` 时发现它的字段表里
   **从来没有 `owner_scope`**（我先前按「五列编码」叙述过它）。登记不修：加字段会再抬一次哨件，
   与本轮读数同批做等于用今天的行号重写昨天的数（规矩 25 的同族）。**这条是未在册债**。

### 4. 未验 / 在册（别读成已验）

- **R3：41 篇自写正文把 R2 的自证边界还回去一半**。今天「判据与正文同源」的只有最初十篇之外那一部分，
  而它占库容 93%（793/849 块）。**没有一条本格的数可以读成「外部语料上的检索质量」**；
  能读的只有「链路形状在更难、更宽的自造库上还成立吗」。
- **`distractors` 列 100% 自标**，`docs/data/QA.md` 没有这一列。所以分辨力表里
  **`hard_negative_hits` 那一列的证据强度低于 `recall`**——把它读成与其余列同强度就是本格最贵的错。
- **两处冲突只登记未裁决**（改期望需要用户裁定，不是我们能定）：
  qa-03 的天数——36 §5 说育儿假每天 3 小时（连续不超过 3 个工作日），而旧表那行写 5 个工作日，
  本格**没把 36 塞进 qa-03 的期望**（它讲的是时长不是天数），冲突原样留在台账；
  qa-05 的额度——12 §14「超过 2000 元需财务负责人**单签**」与旧表「双人复核」对不上，
  按 §0 第 5 条它**不是**「其实也对」也不是「长得像」，而是第二处限额，**刻意留在噪声**而不是改期望。
  两格的判据小节名写进注释，裁决属独立一格。
- **真上游那一通仍未跑**（格 4）。本格所有数只到**替身级 + Lite**：`StubEmbedder` 的共线向量、
  Lite 的 BM25（IDF 只在 segment 内统计）、恒等重排器。
  路线图验收句要的「一组带日期、四列不全为 1.0、报告头写着 `coverage_ratio`」今天**形状齐了**，
  但它是替身档那一格。
- **第三档身份零实现**（格 5）。本格把它的立项理由从「语料没有范围维」改成「种世界不分部门」，
  这是**射程更准**而不是进度更近。
- **`onboarding` 至今两列都不出现**——它是登记在册的唯一一篇（`DECLARED_NOISE_DOCS`），
  「这篇没考」那句话由 `unasked_doc_keys()` 派生，补题即红。**没顺手给它出题**是取舍：
  它与十道旧题零交集，硬造一题会变成「为消除在册而写题」。
- **未考集 32 篇是刻意留下的读数射程限制**（见 §2），不是待补的清单。真要让新语料本身被考到，
  那是另开一格（按三层硬负例逐族补题），与格 4 的真跑不同批。
- **文件行长**：`policy_corpus.py` 897 行（HEAD 时 584，本格 +313）、
  `tests/test_tools_probe_retrieval_baseline.py` 1341、`src/kb/tools/probe_retrieval_baseline.py` 1323、
  `retrieval_baseline_read.py` 838（一字未动）、
  `tests/test_tools_probe_retrieval_ablation.py` 897 → 922。判据
  `wc -l src/kb/evaluation/policy_corpus.py src/kb/tools/probe_retrieval_baseline.py src/kb/tools/retrieval_baseline_read.py tests/test_tools_probe_retrieval_baseline.py tests/test_tools_probe_retrieval_ablation.py`。
  `policy_corpus.py` 从**没越线**推到越线，是本轮新增 41 条标注 + 16 格注释的直接后果。
  **没拆的理由**：清单表与标注表要逐行互读（拆成两份就把「这篇存在」与「这篇被点名」的对照
  变成跨文件对账，而那正是 §2 那条 `KeyError` 反证挡住的形状）。真能下刀的缝是把 16 格的
  `distractors` 抽成一张独立的键表——**但那张表一旦独立，`_staff` 那六条判据就离正文更远了**，
  所以这格与 §3 第 2 条的「不铺到 25 格」同批裁定，不单独做。
- **coverage 基线那一通未跑**（要在独占工作树里另跑，规矩 24）。本格报的是 `make test` 那一通。
- **文档闭环未做**：`README.md` 那张表加一行「已被覆盖窗否证」、`docs/progress.md` 挂本册、
  `CLAUDE.md` 换当前轮，都在格 6。`.claude/rules/evaluation.md` 已就地改完，逐处点名（活文档不等收尾格）：
  ①「今天有两族语料」那条把政策集拆成两族子口径（01~10 抄录 / 11~51 自写，附块数量级差与判据命令）；
  ②同一 bullet 的 (1) 从「那十份」改口为「那批正文」，(3) 把「十二条标注」改成 32 格并写清
  onboarding 是**两列都不出现**那一枚；③新增两条 bullet——R3 证据降级（`distractors` 100% 自标、
  改用例不改语料、`distractors` 不是负断言、支持 vs 长得像）与
  `hard_negative_hits` 的证据强度低于 `recall`（两列不许并成均值）；
  ④「两族指纹」那条把 `corpus_fingerprint` 的射程改成 51 份，并把「纯追加」从主张换成可重算锚
  （`test_the_original_ten_still_hash_to_the_inherited_literal`）；
  ⑤「真嵌入基线」那条的语料行数改现量；⑥覆盖率那节把翻档锚的方向重写（含「同时钉住判据与库容量的
  锚会在扩语料时静默倒掉」这一族），并把「窗 50 / 覆盖 89%」标成 2026-12-19 的带日期读数；
  ⑦消融那节的「ef 不跟窗口一起缩」补上它不对称的那一半（向上抬过 ef 必须一起抬，饱和窗走 `config=`）；
  ⑧「两档身份」那条把第三档的卡点从「语料没有可见范围那一维」改成「`seed_world` 不读
  `owner_departments`」——那一句原先是假话，蓝图表与自写正文都有那一维。
