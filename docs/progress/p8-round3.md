# P8 第三轮 · 2026-12-20 版路线图的阶段 1（同日开册；**格 1 交付候选窗覆盖率的判定分支，它把上一组「四指标全 1.0」当场判成无结论**）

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
- **`distractor_ids` 与逐用例硬负例计数未加**（格 3）。所以「recall 掉了」与「干扰项变多了」
  今天在这张表里**仍然是同一种形状**——这正是规矩 10 禁止合并的那一格，未收口。
- **扩语料未做**（格 3）。库容仍是 56 行，因此 25% 那道闸在本格的真实形状上是「拦住了 89%」，
  而不是「在一座有几百块的库上量出带宽内的差异」。
- **第三身份档未做**（格 5）：`_identity_tiers()` 仍只认两档，`seed_world` 仍不读
  `PolicyDoc.owner_departments`。
- **本格未跑本轮自己的 `PINNED_FINGERPRINT` 相关改动**（语料一字未动，两族指纹不变）。
- 文档闭环未做：`README.md` 那张表要加一行「已被分辨力档取代」（**不删原行**）、
  `docs/progress.md` 索引要挂本册、`CLAUDE.md` 现状段要换当前轮，都在本轮的收尾格里。
  `.claude/rules/evaluation.md` 那条「读基线数之前先看窗口与库容量之比」**本格已就地改口**
  ——它从「读的人记得看一眼」升成了判定分支加报告头字段，那一处是活文档，不等收尾格。
