---
paths:
  - "src/kb/llm/**"
  - "src/kb/tools/probe_*.py"
  - "src/kb/domain/model_profile.py"
  - "src/kb/core/config.py"
  - "tests/test_llm_*.py"
  - "tests/test_config.py"
  - "tests/test_model_profile.py"
  - "tests/test_tools_probe_chat_model.py"
  - "tests/test_tools_probe_embeddings.py"
  - "tests/test_tools_probe_first_token.py"
  - "tests/test_tools_probe_tool_calling.py"
---

# 模型接入（百炼端点、凭据现状、向量与重排通路）

> 跨模块硬规矩与「改什么先读哪份」的索引表在全局 `CLAUDE.md`，本文件只放该模块的口径与实测出处。原始全文快照：`docs/archive/CLAUDE.md.2026-12-12.md`。

### 模型接入

统一走阿里云百炼。LLM 用 `langchain-openai` 的 ChatOpenAI 打 compatible-mode；
Rerank 走 `dashscope` 2.x 原生 SDK 的 `Client.rerank.create`（**2026-12-09 改判**：不再用
`langchain_community.DashScopeRerank`——它包的是 1.x shim，失败只炸成裸 `AttributeError` /
`TypeError`，接不上 `classify.py` 的按类分派表，且会**无条件**把 model 覆盖成 `gte-rerank`，
该包已 sunset）。凭据只从环境变量读取，
`Settings.require_dashscope_key()` 在调用点显式失败。

**Embedding 通路已改判并落地（2026-12-07 拍板，P3-2 第二轮实施）**：入库走
`langchain_openai.OpenAIEmbeddings` 打 compatible-mode，不再用 `langchain-community` 的
DashScope 原生 Embedding 类——与 ChatOpenAI 同源（一个 base_url / 一把 key / 一套 HTTP 语义），
失败控制天然复用 `llm/policy` + `llm/breaker`，且支持 `dimensions`。三个构造期口径是硬要求
（`llm/embeddings.py`：`chunk_size=spec.batch_size`、`max_retries=0`、
`check_embedding_ctx_length=False`），少任一条就变成「我们以为切了一批、实际发了五次」或
「执行器与 SDK 自带重试叠成 3x3 捶上游」。

**两个前提在 2026-12-11 之前一直未实测**：compatible-mode `/embeddings` 的 batch 上限，以及它是否真
接受 `dimensions`。**这两条现已量出（见上面那段的 VERDICT），下面余下的 token-plan 读数保留为历史
与判别方法，别再当现状引用。** 卡它们的原因当天换过两次：先是「本机 key 为空」，后是
**「key 有，但它只在 token-plan 网关有效，而在那台拿不到任何向量与重排名」**——`probe_embeddings`
真跑出来是 `batch=1` 就 `404 Model not exist`，探针**没有**把这条写成「上限是 0」，因为对照的
最小请求同样失败 ⇒ 落进「没测出来」那一态（三态判定在这里正好挡住了一次误读，见下）。
**`退 1` 与 `退 2` 不是一回事，读这份结论时要按探针自己的口径**：退 2 才是「没凭据 / 旗标敲错」，
退 1 是「跑通了但某个问题没量出来」——本轮两个模型名（`qwen3.7-text-embedding` 与
`qwen3.7-text-embedding-flash`）各跑一次，**两次都是退 1**，也就是请求真发出去了、上游真答了
（404 也是一个答复），只是答的不是「批量上限」这个问题。
2026-12-11 把三台主机 × 四条路由 × 五个名字一次性对齐过，判别链是齐的（**401 = 还没走到路由；
404 Model not exist = 路由在、名字不在那台的名单；400 url error = 名字在名单但路由不对**）。
**部署侧硬约束（承重）**：`DASHSCOPE_API_KEY` 与两个 base_url **必须成对来自同一个环境**，混用不
存在任何一个可用组合；要接向量与重排得换一套该环境有效的凭据 + 端点，那是账号侧的事，不是改配置项
的一行值。
- 这些逐发读数与沿革（含「token-plan 是专属环境、不提供 Embedding 与 Rerank 两族」那三条平台侧口径）
  在 `docs/progress/rules-readings/model-access.md`「token-plan 专属环境的平台侧成因口径」一节（2026-12-20 外迁）。

**同一日稍晚换成按量计费的普通百炼 key，上面那两个前提已销账，且部署已整体脱离 token-plan**
（下面那段 token-plan 读数保留为历史，别再当现状引用）。当前的配置现状实测过——`.env` 里
`DASHSCOPE_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1`、
`DASHSCOPE_RERANK_BASE_URL=https://dashscope.aliyuncs.com/api/v1`，**两条都不再指向
`token-plan.maas.qianwenaiapi.com`**；`qianwenai.com` 那两台（`maas.` 与 `cn-beijing.maas.`）
对这把 key 也不再用，所以那张主机 × 路由矩阵今天没有生产意义，只留下判别方法。

- `probe_embeddings` 在 `qwen3.7-text-embedding` 上**退 0**，VERDICT 两行：**批量上限——20 可用、21
  被拒**（400 `bad_request`，二分定位到 20/21 之间）；**`dimensions` 接受度——7 个维度全部被接受**
  （256 / 512 / 768 / 1024 / 1536 / 2048 / 2560，逐维真取回对应长度的向量）。这与文档给的「批次
  大小 20」**逐字对上**，那条从「文档口径」升为「实测口径」。因此 `EMBEDDING_BATCH_SIZE` 的默认 10
  不再是「不知道上界在哪的保守占位」，而是**已知上界的一半**；抬到 20 是一次显式改动（改默认值 ⇒
  `.env.example` 要重跑），本轮没有做。探针那句「只覆盖本机这一次观测」仍然成立——它是单次网关
  读数，不是容量结论。
- **同一族名字会在账号侧被单独关掉，而「换名即通」就是判据（2026-12-22 现量，`docs/progress/p8-round3.md`
  格 16 §4）**：三通隔离栈的 EMBED 跳在 03:28Z 还全绿，03:31Z 起同一把 key、同一个 base_url、同一条
  生产链（`BailianEmbedder` + `embed_batch`）当场 400 `bad_request`，原文是
  `Access denied, please make sure your account is in good standing … overdue-payment`。
  对照三发把成因判开：`qwen3.7-text-embedding` 与 `qwen3.7-text-embedding-flash` **同一句被拒**，
  而 `text-embedding-v3` **通**（1024 维）、生成通路 `probe_chat_model` 退 0（首块 0.817s）。
  所以那是**这一族 embedding 名字的账单/开通状态**——不是 key 失效、不是整账号封死、不是路由坏了。
  **与上面 2026-12-13 那条「生成链曾被账号模式卡住」同形而不同族**：那条是 403 `AllocationQuota`
  （免费额度），这条是 400 + 账单状态词；处置人都是账号侧，但两句话不许互相顶替（规矩 10）。
  一条会坑人的取舍：**「换个名字能取回向量」不等于那条测量可换名继续跑**——既有索引那半边是
  旧模型写的，换名查询就是拿两个向量空间做点积，读出来的 recall 是噪声而不是分数；且换名要连
  `EmbeddingSpec` 与集合一起重建（它是「声明维度 vs 实际长度」这条判据的唯一探测器），
  那是语料重灌而不是一个参数。
  **这条今天多了一维「复跑对照」，而它否证的是本条自己的时态**（2026-12-22 现量，
  `docs/progress/p8-round3.md` 格 17 §3）：同日 03:57Z 起**零用户动作**，检索那一跳（既有的
  147 行向量 + 一次查询 embedding）走通了。所以那发 400 是一次**瞬态**，而上一通把它写成了一件
  **状态**——后果不是措辞不准，而是它成了一条**永久前置**：照那句写，§9 与 §8 两格根本不该被开出来。
  处置是给判因加一维：**账单/开通类的拒答必须带复查时刻**，否则「这一族被关掉」在下一通里就会被读成
  「这一族一直关着」。`kb-upstream-probe` 第 4 条只要求**同一轮内**补对照（证「当时被拒」），
  跨小时那一问（证「现在仍被拒」）此前**没有任何判据**，从今天起补上。
  **未被否证的那半句照旧成立**：成因是账号侧而不是代码侧，也不是 key 失效（那三发对照没变）；
  且**不许反向概括**成「账单类 400 都是瞬态」——2026-12-13 那发 403 `AllocationQuota`
  **没有自愈读数**，两族不互顶（规矩 10）。
- 重排**两条路由都通**：`/compatible-api/v1/reranks`（OpenAI 兼容形状，回 `results[{index,
  relevance_score}]`，不带文档正文）与 `/api/v1/services/rerank/text-rerank/text-rerank`（原生形状，
  回 `output.results[{document.text, index, relevance_score}]`）**同一批文档给出逐位相同的分值**
  （0.86552… / 0.55958… / 0.03455…）。我们生产走的是原生 SDK `Client.rerank.create`，即后一条。
  「仍未实测」清单里那条「这把 key 到不了 rerank 通路」已不成立；**仍成立**的是 `documents` 的
  条数与长度上限未量、`instruct` 参数我们没在用。
- **生成链曾被账号模式卡住，不是被路由卡住**：403 `AllocationQuota: Free quota exhausted` 说的是**那
  一个模型的免费额度**加上「仅免费额度」模式，不是 key 失效也不是端点坏——换名即通就是证据。默认档
  已于 2026-12-13 换成 `qwen3.8-flash`，而 `.env` 若仍写着旧名那条卡点照旧成立 ⇒ **真栈用例不继承
  `.env` 的模型名**，见 `docs/progress/p6-round3.md` 的「步 P 的读数」。同族一条承重读数：公网百炼与
  token-plan **都默认开思考**（没传 `enable_thinking` 也回 `reasoning_content`），故
  `wiring.decision_chat_spec_from_profile` 恒置 `False` 那一条在两台网关上都承重。
- 这些逐发读数与沿革在 `docs/progress/rules-readings/model-access.md`「生成链被账号模式卡住的那组状态码」一节（2026-12-20 外迁）。

- 现行结论：那张「三台主机 × 四条路由 × 五个名字」的矩阵**今天没有生产意义**，只留下判别方法
  （401 / 404 / 400 那句仍在上面）；`/models` 列举**不能**当「这台不含向量」的证明——同向证据不是独立
  证明，「被告知」不等于「被测出」。
- 这些逐发读数与沿革在 `docs/progress/rules-readings/model-access.md`「token-plan 那把 key 的逐条读数」一节（2026-12-20 外迁）。
- 顺带从文档拿到**两条未经实测但可直接抄的口径**（抄的时候要说清是文档口径、不是实测读数）：
  `qwen3.7-text-embedding` 的批次大小是 **20**、每批最大 128,000 token、维度
  2560/2048/1536/**1024（默认）**/768/512/256 —— 与 `EMBEDDING_BATCH_SIZE=10` 的「保守占位」不冲突
  且给出了上界，而 `le=256` 那个闸门比文档给的 20 宽 12 倍；`qwen3-vl-embedding` 默认 **2560** 维、
  单条 32,000 token，且它走的是 `MultiModalEmbedding`（`input=[{"text": ...}]`）而**不是**
  `/compatible-mode/v1/embeddings` —— 换 VL 向量等于换掉 `llm/embeddings.py` 整条客户端通路，
  不是改一个模型名。
本轮交付的是**量它们的工具**而不是结论：`src/kb/tools/probe_embeddings.py`，不进 `make test`
（无网络、无凭据），要人带**对的** key 手工跑一次——

```bash
DASHSCOPE_API_KEY=... uv run python -m kb.tools.probe_embeddings
```

它打的是生产那条链（`BailianEmbedder` + `embed_batch` + `run_call`，与 worker 里一模一样），不是
裸 HTTP：用裸 HTTP 量出的上限回到我们自己的切批口径下可能不成立。判定刻意是三态的
（可用 / 被拒 / 没测出来）——只有 `BAD_REQUEST` / `CONTEXT_TOO_LONG` 算「上游对这个请求形状说了
不行」，一次 401 或 429 落在第 64 批上说的是凭据或上游坏了，不是「上限是 32」；第一个失败点之后
立刻补一发 `batch=1` 当对照，对照也失败、或同一形状自己一拒一过（那是抖动），整轮结论作废而不是
被写成上限。退出码 0 = 两个问题都有结论，1 = 至少一个未测出，2 = 没凭据或旗标敲错。
`--batch-sizes` / `--dims` / `--model` / `--dim` 覆盖默认序列（粗扫
`1,2,4,8,16,24,32,48,64,96,128`，维度只试 `Settings` 白名单里的值）。网络只收敛在一个 `Prober`
注入点上，所以判定逻辑本身有 40 条离线用例（`tests/test_tools_probe_embeddings.py`）。量出来后把
`VERDICT` 那两行抄回这里并同步 README 的技术栈行；不要把「文档说支持」当「实测过」。

2026-12-10 那句「默认 10 是保守占位、不被任何观测支持」的原话与它被上面退 0 读数否证的经过（规矩
10 那一族）在 `docs/progress/rules-readings/model-access.md`「文档口径升成实测口径的那一步」一节（2026-12-20 外迁）。

而 `le=256` 那个闸门**至今仍然不是上游给的数**，它是「一批失败只重一批」不退化成「重跑整版」
的容量口径；别把它读成「上游支持 256 条一批」。`embedding_timeout_seconds` 与 `embedding_max_attempts` 各管一件事
（一跳的墙钟 / 跳数），退避曲线刻意复用 `llm_retry_*`——本仓只有一条上游捶打的节奏，两套退避
迟早漂移；`tests/test_llm_wiring.py::test_embedding_retry_policy_splits_attempts_and_shares_backoff`
红的时候就是在提醒这件事要拆了。

**可切换范围是刻意的边界**：`ModelProfile`（`domain/model_profile.py`）只包含生成模型与
Rerank 模型，**不含 Embedding**。Embedding 换模型等于换语义空间，老向量立刻失效且不会报错，
因此全系统只有一套向量口径。将来真要多种向量，做法是「一 embedding profile 一个 collection」
的并行索引，不是把 embedding_model 塞进 profile。

档位绑定在**知识库**上，由管理员配置（P1 建 `model_profile` 表 + `knowledge_base.profile_id`）；
用户不可自选。没绑定时用 `llm/wiring.py: default_profile_from_settings()`。

**今天的降级链长度是 1，所以「降级不静默」那条在真上游上零覆盖**（2026-12-11 对拍
`Settings()` 与 `Settings(_env_file=None)` 照出来的，两条路径都是空串）：`llm_fallback_model` 未配
⇒ `run_call` 的链只有主模型一个成员。这不是缺陷而是配置现状，但它的后果要说准——
**今天线上不存在「降级到 B 而账上写 A」这一类事故的可能**，一旦运维填上 fallback 就突然有了，
而那正是「`degraded` 标记必须可验」从推理变成可观测的时刻。所以 P6 出口做看板时，
`is_degraded` 一栏**在没有 fallback 的环境里恒为 0 是预期的**，不要据此判定「降级逻辑没接线」；
真要验，得手工填一个 fallback 模型再打。顺带一条同名发现：token-plan 的 `/models` 名单里有一个
`decision-model` / `decision-model-preview`（与 `auto` 并列），看形状就是给工具决策那一跳用的专用
档位——我们没有在用（`wiring.decision_chat_spec_from_profile` 从 profile 派生，走的还是
`llm_model`）。要不要接它属 P6 之后的模型档位那一轮，前提同样是**先验一次它在真上游上的行为**
（它与 `qwen3.7-plus` 的 tools 支持度是否一致，完全未测）。

### 生成侧的量具：`probe_chat_model`（2026-12-13 步 N 落，**六格读数已取**）

`src/kb/tools/probe_chat_model.py`（通路 + 报告 + CLI）与 `src/kb/tools/probe_chat_read.py`
（常量、数据类、判定、解析，**不 import 通路层**，依赖单向）+ 95 条离线用例
（`tests/test_tools_probe_chat_model.py`）。现行的是这两条：真触网那一格（`make_sampler` 的取样闭包走真
`BailianChatClient`）在 `client=` 缝之外没有别的替身法；而 `raw_control` **整段有离线覆盖**——
`transport=httpx.MockTransport(...)` 是它唯一的注入缝，别去 patch 网络层凑数。逐文件覆盖率与「未盖住的
是哪几格」是带日期读数，这些逐发读数与沿革在
`docs/progress/rules-readings/model-access.md`「步 N 量具的覆盖率明细」一节（2026-12-20 外迁）。
拆分的方向选在**读数层出去**而不是报告层出去：报告要用 `Measurement` / `RawRun` / `MEASURE_POLICY`，
反向拆会形成循环 import。入口名 `kb.tools.probe_chat_model` 靠再导出保持不变，公开面一个字没改
（用例仍从入口模块 import，只有一处例外：patch `Settings` 必须打在 `probe_chat_read` 上——
名字在**定义它的模块**里查，打入口会静默失效）。
它回答三问、落成六格读数：目标名（默认 `qwen3.8-flash`，带 `qwen-plus` / `qwen3.7-max` 两个已知 200 的对照）
在当前公网百炼 `DASHSCOPE_BASE_URL` 上跑不跑得通；**被 langchain 丢掉的思考期吃掉多少秒**
（决定 `llm_first_token_timeout_seconds=15.0` 动不动）；`stream_usage=True` 的 usage-only 块、
静默块与上游 keepalive 各是什么形状。走生产链（真 `BailianChatClient.stream` + 真 `stream_chat`，
单一注入缝 `client=`），不新建 vendor 客户端；退 0/1/2 同 `probe_embeddings` 的口径
（0 = 有结论，1 = 至少一问未测出，2 = 没凭据或旗标敲错，**顺序是旗标 → 配置 → 凭据**，已实测退 2 那一发）。

**六格读数（2026-12-13，两通真跑，均退 0）**：量具是 `kb.tools.probe_chat_model --thinking both
--with-raw`，宽预算 120/300 那一发；凭据走生产那一对，由人放进进程环境——**代理不读 `.env`，输出
只印 host 与 key 长度**，问句固定且不含业务数据。表体（五个名字 × 两档的首块 / 首个正文字 / 块数 /
最大间隔 / raw 帧数）在 `docs/progress/rules-readings/model-access.md`「步 N 六格读数表」一节（2026-12-20 外迁）。

逐格结论与**它不能顶替什么**：

- **格 1 通路**：`qwen3.8-flash` 在生产凭据 + 公网 compatible-mode 上 `stream=True` **两档都跑通**，
  而档位的死活替身级永远看不出来（`ChatStub` 不吃真上游）。
  这些逐发读数与沿革在 `docs/progress/rules-readings/model-access.md`「步 N 格 1 通路的逐发读数」一节（2026-12-20 外迁）。
- **格 2 延迟（结论与计划原文相反，要按这一条读）**：四个 OK 格里 **`首块` 与 `首个正文字` 逐字相同**
  （0.803/0.803、2.159/2.159、0.537/0.537、15.78/15.78）。原因是构造的：`derive_stats` 取
  `arrivals[0]` 当 `first_byte`，而 SDK 迭代器在思考期**一个块都不给** ⇒ 那个减法（`first_text −
  first_byte`，报告里印成「思考 0.0s」）**恒等于 0**，它量的不是「模型不思考」，而是「SDK 通道
  把思考期整段塞进了首字时钟」。计划写的「两组延迟的差值就是被 langchain 丢掉的思考期」在
  SDK 通道上**不成立**；思考期的长度只能读 (a) 同名 off/on 的首字对照，或 (b) raw 通道的
  reasoning 帧。**连带推论（这一格最有用的部分）**：思考期整段计入 `first_token_timeout_seconds`
  ——flash 是 +1.36s（0.803→2.159，无碍），`qwen-plus` 是 **+15.2s（0.537→15.78，已超生产 15.0s）**，
  所以「开思考的模型在生产链上会被判死」是**直接读数**，不是从宽预算推导出来的（报告那句
  「推导」指的是**预算档**是宽的，不是指首字那个数本身要推）。`15.0` **本轮没动**：
  生产默认 `enable_thinking=False`（`domain/model_profile.py` 的字段默认与
  `build_default_profile` 的入参默认都是 `False`，未绑档位的知识库走 `llm/wiring.py:
  default_profile_from_settings` 拿到的就是它），off 档两个名都在 1s 内；
  要抬它得连带抬 `llm_total_budget_seconds=45`（跨字段构造期闸）。
- **格 3 raw 对照**：裸 HTTP 里的 `reasoning_content` 帧第一次给 `chat.py` 口径 7（langchain 的 delta
  转换丢掉思考）拿到直接对拍证据，此前它只是推理。另有一条不要写错：**「静默块 = 思考块」这个等式
  不成立**——全部静默块都落在首字**之后**（由 `arrivals[0]` 即首字可推），这份读数不主张它是什么。
  这些逐发读数与沿革在 `docs/progress/rules-readings/model-access.md`「步 N 格 3 raw 对照的逐帧读数」一节（2026-12-20 外迁）。
- **格 4 usage-only**：四个 OK 格里恒 **1** ⇒ 帧层必须过滤，且过滤点只有一个
  （`services/generation/complete.py` 的 `if text:` 之内）。
- **格 5 keepalive**：两发 raw 的**注释行都是 0** ⇒ 这一发没看到上游发 keepalive，但单点观测
  不足以判「不会发」（两发的首字前静默形状差一个量级，没有对照样本）。所以 `api/stream.py:ping_frame`
  **仍无发射点**，条件从「没量到」改成「量到了再说」。
- **格 6 对照名**：`qwen-plus` / `qwen3.7-max` 都是 200 ⇒ 403 是**单个名的免费额度 + 「仅免费额度」
  模式**，不是 key 失效也不是路由坏——这一格把「403 不是名单证据」那条口径变成带样本的读数。
  这些逐发读数与沿革在 `docs/progress/rules-readings/model-access.md`「步 N 格 6 对照名的逐发读数」一节（2026-12-20 外迁）。

**据它做的改动（2026-12-13）**：`core/config.py` 的 `llm_model` 默认值由 `qwen3.7-plus` 换成
**`qwen3.8-flash`**（退 0 + VERDICT「可以切」满足用户裁决的两个条件），并已重跑 `make env-example`。
**主张**：默认档位在今天的生产凭据上跑得通、首字在预算内。**不主张**：答案质量（探针只证「上游答了
那个问题」）、容量（单点观测）、思考内容对用户可见（格 3：拿不到）。

**上面那句里只剩一条还在「不主张」之列，另有一条已被读数替掉**（2026-12-19 P8 第一轮格 6-B）：
`qwen3.8-flash` 的 tools 支持度在 2026-12-13 那天确实完全未测（那一跳此前只在 `qwen3.7-plus`
上验过，见上面 `decision-model` 那段），而它现在**跑通过完整工具决策环**——`tests/test_agent_flow_server.py`
六发里 agent 档落下真工具账（一发 `kb_search` 1 行且 `ok=true`、另一发 3 行全部 `ok=false`、
局外人那发三发 `kb_search` 全部空召回），且模型自报的工具名全落在生产注册表内
（`test_the_tool_names_and_arguments_a_real_model_chose_are_legal`）。
这一格仍然**不能**被读成什么：不能读成「每一发都会发工具」——那一档对工具账不做断言，只报读数
（该模块 docstring 那句「不主张的东西，逐条是范围而不是遗漏」管的就是它）；也不能读成答案对不对，
它证的是「这一跳在真网关上有形状合法的往返」。**尤其不要把它读成工具级超时已验**：真网关上
从未挂起过一次工具调用，`llm/tool_attempt.py` 那一档仍零覆盖（在册见 `CLAUDE.md`「仍在后面」
第一条与 `rules/agent.md`）。「只在 `qwen3.7-plus` 上验过」那句仍成立，只是不再是唯一样本。

判读时容易写错、且已经钉进代码形状的九条口径（后四条 2026-12-13 由一次 review 补上，每条都对应一个
「报告看起来合理但结论是错的」实例）：

- **403 不是「名字不可用」**。`classify._kind_from_status` 把 404 落 `BAD_REQUEST`（算名单证据）、
  把 **403 落 `AUTH`**（不算），而 `_REJECTING_KINDS` 只收 `BAD_REQUEST` / `CONTEXT_TOO_LONG` ⇒
  2026-12-11 那把 key 上 `qwen3.7-plus` 的 403 `AllocationQuota` 形状会落 INCONCLUSIVE。
  别据此去「充值列表里找一个并不存在的模型名」，403 说的是这一个模型的免费额度。
  **这条口径 2026-12-13 被真样本兑现了一次**：`qwen3.7-plus` 在步 N 的两通里都是
  `[inconclusive] kind=auth status=403` 而**不是** `REJECTED`，同 key 的 `qwen-plus` 是 200——
  也就是分类表把「名字不在名单」与「这个账号当前用不了这个名字」分开判，这件事第一次有对照读数。
- **我方预算判死绝不落进 REJECTED**。`FirstTokenTimeout` / `StreamStalled` 说的是我们的超时，
  不是上游对请求形状说了不行；这条做成了 `Measurement.__post_init__` 的**构造期不变式**
  （`from_deadline=True` 且判 `REJECTED` 即抛）而不只是文案，加一列时它会先炸而不是先骗人。
- **宽预算测量 ≠ 生产预算判定**。矩阵跑的是 `MEASURE_POLICY = 10/120/60/300`，生产是
  `timeout_policy_from_settings` 的 5/15/10/45；不带 `--production-budget` 时「生产会不会判死」
  那一句是**从比出来的数推导的**，报告会写明「推导」二字，别把它读成直接读数。分界靠
  `Measurement.budget` 这一列（`Budget.MEASURE` / `Budget.PRODUCTION`），**不靠 label 里有没有
  「生产」两个字**——措辞会被改写，字段不会。真要动预算，
  抬 `first_token` 必须连带抬 `llm_total_budget_seconds=45`（`config.py` 有跨字段构造期闸），
  一次问答的墙钟上界整体重定，不能只动一个数。
- **两通道的答案不能互相顶替**。`chat.py` 口径 7 说 `reasoning_content` 在 langchain 的 delta
  转换里就被丢掉，所以「SDK 侧没看到思考」**证明不了**「上游没发思考」——后者只有 `--with-raw`
  那发裸 HTTP 能答（`RawRun.reasoning_frames`）。同理 keepalive 的直接读数只在
  `RawRun.comment_lines`（langchain 不给注释行），而间隔判据 `_widest_gap` 两通道共用一条且
  对**全部到达的行**求（含 SSE 的空白分帧行）——把空白行剔掉会把上游的保活节奏量成卡顿，
  2026-12-13 正是这条把一个用例炸红的。

- **不换环境**。探针刻意复用 `Settings.dashscope_base_url` 且**没有 `--base-url` 旗标**：目标名要量的
  是「当前生产那一台能不能跑」，不是「哪一台能跑」。外部 demo 常指向
  `cn-beijing.maas.qianwenaiapi.com`（token-plan 专属环境），而上面已证 key 与 base_url 必须成对来自
  同一环境**且那台不提供 Embedding 与 Rerank** ⇒ 换环境是双凭据拆分，属 `Settings` 的独立一轮。
- **失败那三列都沿 `__cause__` 取，且三列不合并**。`run_call` 在链耗尽时
  `raise ModelCallError(...) from exc`（`llm/call.py`），所以 pre-handoff 的流信号到探针手上时
  **外壳是 `ModelCallError`**；只在最外层判 `isinstance` 的话旗标恒 False、`status` 与错误码读不到，
  而「首字超时」恰恰是本探针要量那一问。三列各说一件事：`type_name` 是我们抛出的那一个、
  `signal_name` 是它包着的流信号、`from_deadline` 才是「我们的钟到点没有」。而
  **`StreamEmptyError` 不在 `_DEADLINE_SIGNALS` 里**——它是流信号但不是我们的超时（上游一个字没发就
  关流），算进判死会让人去抬预算，而预算对一个空流什么都改不了。交接后那一族走 `chat.py` 的
  裸重抛（没被包），两种形状必须得同一个旗标。
- **`status` 有两个来源**：openai 系挂在 `.status_code`，`httpx.HTTPStatusError` 只挂在
  `.response.status_code`（`llm/classify.py` 两类都认）。只读前者会让第二种状态码在报告里变成
  `status=None`，判别链在那一发上整个没读数。
- **裸通道只报线上真回来的状态，且「没读到帧」不当读数**。`httpx.Client` 默认不跟重定向，把 3xx 硬写成
  200 会让一次 base_url 配错读成「这个模型不回话」；中途断流时 `except httpx.HTTPError` 那一支仍先解析
  **已到达的行**再标 `failure`，丢掉它们等于把「证据被丢弃」读成「证据为零」，而那两句话相反。
  keepalive 的结论只从 `RawRun.frames_are_evidence`（2xx 且未断）那些行下，其余报告写「帧数不构成证据」。
  `error_code` 两通道都有渲染点（`_failure_note` 与 `keepalive_statement`）——采集了不打印是死字段。
- **`main` 的退 2 有三种，不是两种**：旗标敲错、`Settings` 构造期无效（`config.py` 那道跨字段闸，
  拿 `LLM_FIRST_TOKEN_TIMEOUT_SECONDS=60` 撞默认 `total_budget=45` 就能当场复现）、没凭据。
  裸 traceback 既不给人退 2 也不说该动哪个变量——跨字段矛盾在构造期就该拦（硬规矩 23）。

另有一条与 `probe_embeddings` 同源的教训在这里同样成立：**对照模型跑通不能替目标模型背书**。
`switch_statement` 只认目标名前缀下 `thinking=off` 那一格、只取 `Budget.MEASURE` 的行，写法上就
拒绝了越权背书。它也不许拿紧预算那一发顶位——那一行说的是「预算太紧」不是「off 档跑不跑得通」；
而那一格没跑通时报「**未测出**」不是「不要切」：「没量到」与「量到不行」是两个答案（硬规矩 10
那句「码之间不许互相顶替」在这里的落点）。

### 读侧两个消费点已落地（P6 第三轮 步 O，2026-12-13 真栈读数）

`llm/wiring.py` 里那几个「造值对象」的函数此前只在写路径与评测路径被调过，步 O 起多了两个生产
消费点，且都是**错了不报错**的那一族，所以把读数记在这里：

- **重排的 base_url 只许走 `rerank_base_url_from_settings`**（原生 `/api/v1`），不是
  `settings.dashscope_base_url`（OpenAI 兼容端点）。消费点 `api/wiring.py:make_reranker`。
  拿错 base **不抛异常**：请求照发、回 404、折成一次 `rerank_failed` 降级，答案照出只是排序变差
  （口径住在 `llm/wiring.py`，这里只记它第一次被真消费）。
  判据因此不是「`/v1/search` 返回 200」而是**每条命中的 `source == "reranked"` 且 `degraded == []`**。
- **读侧单次尝试**（`read_retry_policy_from_settings`）的两个消费点：`api/search.py` 传给
  `retrieve_by_text(retry=...)`（查询 embedding 那一跳）与 `make_reranker`。取舍与「为什么不做成
  环境变量」见 `.claude/rules/indexing.md` 的读侧一节，本文件不重抄。

**2026-12-13 的一次性隔离栈**（`tests/test_api_search_server.py`；真 MySQL 8.4 + 真 RustFS 1.0.7 + 真
Milvus v2.6.8 standalone + 真百炼 embedding 与 qwen3-rerank；凭据只在临时 env 文件里、输出按口令脱敏）
跑通并取了数。留在本处的三条现行结论：那九发端到端区间是**读路径的墙钟基线**，不替代 `ask.py` 那句
「最坏 ~180s」（那是上游全坏、重试预算耗尽的上界，本轮没量过那种形状）；档位真落在条数上，`top_k`
**顶不穿** `model_profile.rerank_top_n`（只做端点侧截断，理由见 `api/search.py` 模块 docstring 第一条）；
「506ms 的大头是每请求新建 Lite 客户端」那句从此**只适用于 Lite**，真服务端的首访量级是几十毫秒。
- 这些逐发读数与沿革在 `docs/progress/rules-readings/model-access.md`「步 O 的一次性隔离栈读数」一节（2026-12-20 外迁）。

### 问答首字的量具：`probe_first_token`（2026-12-14 步 X 落，三态退码各一发真读数）

`src/kb/tools/probe_first_token.py`（起 uvicorn、打 `curl -N`、灌种子、排空 worker——触网层 + CLI）
与 `src/kb/tools/probe_first_token_read.py`（常量、数据类、判定、报告渲染——**纯函数，不 import 通路层**）
+ 离线用例（`tests/test_tools_probe_first_token.py`：落分时 78 条，2026-12-22 加档位与跳数那两维后现量 111 条）。拆两份的方向与上面的
`probe_chat_model` / `probe_chat_read` 一致：依赖单向、入口再导出全部公开名、判定层可以离线钉。
**触网那四段（`spawn_server` / `run_streamed` / `upload_seed` / `run_worker_drain`）没有离线覆盖**，
这是范围不是遗漏——它不进 `make test`（硬规矩 24 那条「skip 是静默的」在这里的反面：一个会联网的
工具混进默认门禁，红话就分不清是我们的逻辑坏了还是上游坏了）。

它量两个时刻，而**这两个时刻不是一回事**：

- `first_byte_at`——响应头之后的第一段字节。真跑三通里**它与 meta 帧逐字相同**（下表六发全是），
  因为 `_run_turn` 的次序是「会话行 → 问题行 → `RelayHead` → `run_answer`」（`api/chat.py`）。
  报告并列两列就是为了证这件事：**它一旦不等，说明有别的帧抢在 meta 之前落地，那是 SSE 契约变更**，
  不是「这次数没读准」。
  （「下表」那张逐发表已外迁：`docs/progress/rules-readings/model-access.md`「步 X 退 0 那一通的
  逐发读数」一节，与下面那枚指针同节；不是 `probe_chat_model` 那节的「步 N 六格读数表」。）
- `first_content_delta_at`——首个**带正文**的 delta。这才是业务意义上的 TTFB。
  判据认 `delta` 帧里的非空文本，空串 delta 不算（这一点被一次变异复验钉着）。

**退 0 那一通**跑在真 MySQL 8.4 + 真 RustFS + 真 Milvus v2.6.8 standalone + 真百炼上（tenant 990115 /
kb 156「报销与出差」/ 语料切成 3 块，每发新会话；readyz **不计入任何时刻**），三通里首字节与 meta 帧
逐字相同。逐发表与同通 worker 排空的回库点名在 `docs/progress/rules-readings/model-access.md`「步 X 退 0 那一通的逐发读数」一节（2026-12-20 外迁）。

三条**不能往上报**的读法：

- **`meta→正文` 是检索 + 生成首字的合计**，本探针没有两者之间的缝。对照上面步 O 那九发
  `POST /v1/search` 端到端 0.372~2.000s，两个区间**重叠**——所以减法不是归因，
  这组数**不支持**「生成首字另外加了一秒」这种读法。
- **首字节不能按 INSERT 次数归因**（这是本轮的一条否证）。探针 docstring 原先写「首字节是两行
  INSERT + 线程调度 + 帧装配的成本」；跑 `--reuse-session`（续聊少写一行会话行）量到首字节
  0.138 / 0.060 / 0.076，与首问那两发的 0.053 / 0.056 **同量级、分不出高低**。措辞因此降成
  「**包含**那两行 INSERT 但不主导」，它更像「起线程 + 拿一次连接」的下界（几十毫秒级）。
  按「量到主张不成立就改文档不改代码」处置，判据一字未动。
- **不是容量结论也不是 P50**：三发同库同问句、本机回环、同一档位。run 1 的 0.287s 比后两发高一个
  量级，**未拆开归因**（首发预热是最省的猜想，只能写成观察）。

**退 1 与退 2 是真跑出来的，且 1 与 2 不合并**（`exit_code_for`：任一 `UNAVAILABLE` → 2；
否则有 OK → 0；否则 1）：

- 退 2 = 前置不齐。真样本是 `前置不齐：数据库读不通 -> OperationalError`。preflight 那一串次序
  （curl → `--repeat < 1` → 空 key → 坐标 → 库）因此**不是只写过没跑过**；但另外两支
  （`Settings` 构造期被拒、`DASHSCOPE_API_KEY` 空白）**没有单独跑到真读数**，
  别把「退 2 拿到了」读成「退 2 的三支都拿到了」。
- 退 1 = 跑通了但没量到。真样本打空库（有租户有主体零内容）：`run 1: refused | 首字节 0.145s |
  首字 —— | 末帧 0.725s | delta 帧 0 | 字节 430`。**拒答仍拿到 430 字节**——meta 与终帧在场，
  只是零内容 delta，所以不许写成「端点不发 delta」；未量到的那一列渲染成 `——` 而不是 0
  （`aggregate_of` 让空列整列消失，填 0 会把「没测到」说成「测到是 0」，硬规矩 10 的落点）。

`STREAM_ERROR` 与 `NOT_SSE` 两态**本轮没有真样本**（要上游流内失败、首字之前失败各造一发）。
另外两条与既有口径的接缝：`api/stream.py:ping_frame` 仍是**有名字无发射点**（本探针不产 `ping`，
它的判定只认 meta / delta / 终帧）；`llm_first_token_timeout_seconds=15.0` 那一格由
`probe_chat_model` 管，本探针不判超时（断流与拒答走 `ABORTED`，不落 `REJECTED`——**我方时钟到点
不是上游说了不行**，同上面那条构造期不变式）。

### 它多出来的两维：档位与工具跳数（2026-12-22 P8 第三轮 格 14）

同一把尺子从今天起回答**四问**（第四问是「那一发到底发了几次工具」），三格口径容易写错：

- **档位**：`--mode` 可重复（`default=None`，理由见下面那条 argparse 现量），值域 import 自
  `api/chat.py` 的两枚常量而不是探针抄一份；「没传旗标」折成档位的**只有一处**（`tiers_of`），
  且兜底值由调用方递入——判定层自己写死 `"fixed"` 就成了端点枚举之外的第二份名单。
  **`chain_observed` 只从 `meta.chain` 读，缺席回空串，绝不拿请求值顶替**：顶了就把「服务端没说」
  读成「服务端说了」，而这两件事按规矩 10 不许互顶。顶替真正的落点在**回填处**（`to_sample`），
  不在 `chain_of` 里——变异复验首通只测后者，所以那一发自己也要走一遍 `to_sample`。
- **跳数**：`count_tool_hops` 从 `audit_log` 回数，谓词四件（tenant / request_id / action /
  target_type，后两枚常量 import 自 `services/agent/ledger.py`）。`HopReader` **每次读新开短
  会话**：拿一根从探针启动就开着的会话去数，读视图冻在第一句**触表**一致读上（规矩 15 那条），
  两档对照里后跑的那些发会全读到同一份旧账而报告印成 0 跳。
- **两条渲染规则方向相反，别顺手统一**：没读数的**时间列整列消失**（`aggregate_of`），
  而**跳数行恒在场且要说「未读到」**——两档对照里丢掉那一行会被读成「0 跳」，而「agent 到底发没
  发工具」正是这把尺子要答的那一格。**这条在格 14 之前是破的**：`comparison_lines` 的合计段写
  `float(sum(values))`，而 `sum(())` 是 `0.0`，于是整档没读到跳数时印「合计 fixed 0 跳」。
  中位数那一支有守卫、合计那一支没有——同一函数里同一件事两种写法。已改为空表回 `None`。
  **它的教训不是「要加守卫」而是「要按行下断言」**：报告里有两处印「未读到」，
  `"未读到" in text` 这种整篇断言在改措辞时照绿（三通变异首通全绿，逐条在格 14 §2）。
- **一次 argparse 现量（Python 3.13.3），它否证了格 14 上一通写下的主张**：原句是
  「`action="append"` 会把值写进 `default` 那个列表」。实测 `parsed.mode is default` 为 **True**
  （argparse 把 default 那个**对象本身**交回），而 argparse 自己**不**追加（`_copy_items` 会复制），
  所以坏法的准确形状是「**调用方就地 append** 才漏进同一个 parser 的下一次 parse」。
  `--mode` 因此写 `default=None`；同文件的 `--seed` 仍是 `default=[]`——它只被读、没人往它身上
  append，所以那格成立的是「不触发」而不是「已挡住」。**别把这条读成「全文件的 append 旗标都无此患」**。

**射程要说清**：本格交的是**量具**，只到替身级（`count_tool_hops` 跑在 SQLite 上，`--followup`
的会话 id 从 head 帧回读）。真栈从未跑过一次 `--mode agent`，所以任务 2 §9 那句「一次带日期的
agent vs 固定管线对照」今天从「没有尺子」变成「**有尺子、没人跑**」——这是两格进度，不许合并。
未验逐条在册于 `docs/progress/p8-round3.md` 格 14 §4。

### 串链真栈上的档位读数（2026-12-15 步 AD，`tests/test_documents_flow_server.py`）

`POST /v1/chat/stream` 在一次性隔离栈（真 MySQL + 真 RustFS + 真 Milvus standalone + 真百炼）上第一次
走完整条链，四样都是真上游。那一发的逐字段读数在 `docs/progress/rules-readings/model-access.md`「步 AD 串链真栈档位读数」一节（2026-12-20 外迁）。

- **档位是刻意钉死的**：用例里写 `_MODEL = "qwen3.8-flash"`，**不继承** `CHAIN.llm_model`。
  本仓这条口径的原始写法（「生产默认档 `qwen3.7-plus` 在当前凭据恒 403」）**是错的**，且错在
  写下它的那天就成立不了：`core/config.py` 的 `llm_model` 默认值在 2026-12-13 就已换成
  `qwen3.8-flash`（见上面「据它做的改动」那节）。钉死的真理由是 **`CHAIN.llm_model` 来自跑用例
  那台机器的 `.env`**——继承它等于把一条真栈用例的成败交给一份不入库的配置：`.env` 若还写着
  403 的旧名，用例常红，而红话指向网关而不是指向那行配置。403 那一格归 `probe_chat_model` 管。
  **同一句错话还留在 `tests/test_documents_flow_server.py` 的 `_MODEL` 注释里**（`src/` 与 `tests/`
  的注释不在本册射程，登记不修；改它要连那条注释的上下文一起，别只抹掉结论）。
- **软删后那一发的「没烧模型」由 `model is None` 作证**，不是由 stub 计数（规矩 10：两族留痕不互顶）；
  那一发的 `citation_drop` / `refusal_reason` / `citations_count` 字段值在
  `docs/progress/rules-readings/model-access.md`「步 AD 软删那一发的字段读数」一节（2026-12-20 外迁）。
- **`latency_ms` 与端点耗时是读数不是契约**（同 2026-12-14 步 X 那条取舍），别拿它设 SLO。

### 模型失败控制只有一个入口

分类在 `llm/classify.py`，决策在 `llm/policy.py`，执行器在 `llm/call.py`，熔断状态在
`llm/breaker.py`，配置翻译在 `llm/wiring.py`，向量通路在 `llm/embeddings.py`，
**非流式的工具决策环**在 `llm/toolcall.py`（`run_call` 的第二个消费者，见 `.claude/rules/agent.md`），
**工具那一跳的超时 / 重试 / 熔断信封**在 `llm/tool_attempt.py`（`run_call` 的第三个消费者，
P8 第二轮起；它**不是**第二个失败控制入口——决策仍只走 `policy.decide`，见该模块 docstring 七条口径）。
调用点不得自行拼 try/except + sleep 重试，也不得自己判 `except TimeoutError`。
四条已定的规则容易写错，改动前先读这几个文件：

- **已经向用户吐过 token 就不重试**——重复输出比缺一截更糟，此时只能走降级或拒答。
- **降级不静默**：响应要能看出实际用了哪个模型、是否 degraded，否则用户拿到弱答案会当成正常答案。
- **没退路时给来源，不给编造的答案**（`Action.REFUSE_WITH_SOURCES`）。
- **embedding 不参与降级链**：`embed_batches` / `embed_batch` 不传链时就是 `spec.model` 单模型，
  传了别的当场 `ValueError`（`llm/embeddings.py:_chain_of`）。换向量模型等于换语义空间，旧向量不报错、
  只会静默失效——允许「日志说降级到了 B、实际请求的是 A」比失败更坏。
- **`classify.py` 里那几个 `httpx.*` 分支挡不到供应商的传输故障**：本仓装的 `openai` 建在 `httpx2`
  上，它的 `HTTPError` 与 `httpx` 的同名类**没有继承关系**（实测 MRO 到 `object` 就停）。链路上的
  连接类失败靠的是 SDK 自己那句 `raise APIConnectionError(request=request) from err`——因此「追
  `__cause__`」不是锦上添花而是唯一通路，不追就把一次真故障洗成 `UNKNOWN`（既不进熔断桶也不重试）。
  同一句也说明连接类失败的 `retry_after_ms` 恒为 `None`（那层包装不带 response），不是漏读。不要为了
  「多认一类」去 import `httpx2`：那是 openai 的传递依赖，随对方版本漂移。
- **「携带 `FailureKind` 的自有信号」认的是基类而不是流式那一族**（2026-12-19 P8 第二轮格 1）：
  `classify._classify_one` 按 `policy.KindedFailureError` 判，于是 `streaming.py` 那三支与
  `tool_attempt.py` 那一支共用一个入口。把分支改回只认 `StreamFailureError`，工具超时会洗成
  `UNKNOWN`——既不进熔断桶又立刻判死，正是「熔断永远空桶」那一格。反过来，新写一条携带 kind 的信号
  **不许新增 `FailureKind` 成员**（规矩 8），要复用既有成员并把连带代价写清：`ToolTimeoutError` 借的是
  `FIRST_TOKEN_TIMEOUT`，于是一枚 kind 从此在 `model_call` 账上同时表示「模型首字没来」与「工具墙钟
  到点」，分开只靠 `model` 列的 `tool:` 前缀——前缀漏一处，归因就串到模型头上。

### 熔断器的生命期与三个方法（2026-12-21 P8 第三轮 格 10 起）

构造点从**一枚变两枚**：`processes/worker.py`（批量那一路）与 `main.create_app`（HTTP 进程自己
那一份，由 `llm/wiring.py:breaker_policy_from_settings` 把 `BREAKER_*` 四枚翻译出来）。两句必须
一起说，少一句就把读数读反：

- **任何常驻进程才是它有意义的生命期**。每请求现造一枚 = 永远跳不了闸（比没有更糟——它读起来像
  有保护），所以 `services/agent/assembly.py` 刻意**不构造也不给默认值**，只收调用点递来的那一枚；
  `app.state.breaker` **不给注入位**（换掉它等于换掉被验对象）。
- **每副本各一份，跨进程没有熔断视图**。运维页第⑤区那句 `buckets` 是本进程的真读数，
  不是集群健康度（口径在 `rules/http-entry.md` 第⑤区那两条）。

读侧三个方法与那一笔失败记账的分工是承重的，混一次就把观测面变成写侧（`_lock` 是
`threading.Lock`，非重入，所以锁内不许回调外部代码）：

| 方法 | 写什么 | 谁调 |
|---|---|---|
| `state()` → `_view()` | **不写回**，只把冷却已过的 OPEN 渲染成 HALF_OPEN | `llm/call.py:blocking_groups`（生产判据） |
| `allow()` | 唯一写 `probes_in_flight`、唯一持久化 HALF_OPEN | **生产零调用点**（判据 `grep -rn "\.allow(" src/` → 0） |
| `snapshot()` | 不写，锁内逐桶渲染 tuple | 运维页第⑤区（观测面只能走它，走 `allow()` = 刷新一次烧掉一次半开额度） |
| `record_failure()` | 计失败；**窗口翻倍条件读的是存储态** `bucket.state is HALF_OPEN` | **只有 `llm/call.py:_note_failure` 一处**（判据 `grep -rn "record_failure(" src/` → 除 `workers/heartbeat.py` 的同名私有方法外仅此一处）。工具那一跳**不直接记账**：`tool_attempt.py` 只把 breaker 透传进 `run_call`，桶键因此是 `tool:<名>` 而写者仍是模型执行器 |

由此得到一条**行为事实而不是风格问题**：因为生产只走 `state()`，HALF_OPEN 从不落进存储，于是
`record_failure()` 那个翻倍条件永不成立（`open_for_seconds` 停在出厂 `open_seconds` 而不翻倍），
半开并发也不受 `half_open_max_probes` 约束；`probes_in_flight` 恒 0（没有生产者）。
**恢复仍成立**——冷却后 `blocking_groups` 翻空，熔断不会永远开着。第二行（`allow()` 零调用点）
是本格**扩大的影响面**而不是本格制造的缺陷：它在 worker 通路上一直如此，只是那条通路串行且一次性。

**一条条件句今天到点，登记而未裁决**：`llm/call.py` 口径 2 末尾原写「接了并发调用方时要重新权衡
这一条」。HTTP 进程就是那个并发调用方，而本格没有重新权衡（改走 `allow()` 会把那句承诺的
「已消耗而永不结算」的配额泄漏引进在线通路，是一次独立裁决）。到点的形状具体是：冷却一到，
`state()` 对**所有**并发请求渲染成放行，于是一批请求同时捶同一个坏网关，而不封顶在
`half_open_max_probes`。原判据只说「配额不起作用」，这句把它补成「并发下不封顶」——两者不是
同一件事，前者像配置没读，后者是在线流量的形状。判据 `grep -rn "接了并发调用方" src/` 现量 1
（就是那句承诺本身），故这条到点事实此前**无任何登记**，2026-12-21 起在册于
`docs/progress/p8-round3.md` 格 10。
