---
paths:
  - "src/kb/llm/**"
  - "src/kb/tools/probe_*.py"
  - "src/kb/domain/model_profile.py"
  - "src/kb/core/config.py"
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
**同一日由用户补齐的成因（平台侧口径，不是我们的实测）**：token-plan 是**专属环境**，它的
API key 与模型列表与其他环境**均不互通**，并且**它不提供 Embedding（向量）与 Rerank 模型**，
只有文本生成族。这把尺子一次量平了三件事——别的主机回 401 是环境隔离的必然（不是 key 失效、
也不是区域没开）；token-plan 回 404 不是「名字打错」而是**那台本就不含这两族**；以及
**部署时 `DASHSCOPE_API_KEY` 与两个 base_url 必须成对来自同一个环境**——混用（token-plan 的 key
指普通百炼的 base_url，或反过来）不会有一个能用的组合。要接向量与重排，得**换一套非 token-plan
环境的凭据 + 端点**，那是账号侧的事，不是改配置项的一行值。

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
- 重排**两条路由都通**：`/compatible-api/v1/reranks`（OpenAI 兼容形状，回 `results[{index,
  relevance_score}]`，不带文档正文）与 `/api/v1/services/rerank/text-rerank/text-rerank`（原生形状，
  回 `output.results[{document.text, index, relevance_score}]`）**同一批文档给出逐位相同的分值**
  （0.86552… / 0.55958… / 0.03455…）。我们生产走的是原生 SDK `Client.rerank.create`，即后一条。
  「仍未实测」清单里那条「这把 key 到不了 rerank 通路」已不成立；**仍成立**的是 `documents` 的
  条数与长度上限未量、`instruct` 参数我们没在用。
- **生成链今天被账号模式卡住，不是被路由卡住**：同一个 key 打 `qwen3.7-plus` 回 **403**
  `AllocationQuota: Free quota exhausted. To continue accessing the model on a paid basis, please
  add funds or disable the "use free tier only" mode`，而 `qwen-plus` 与 `qwen3.7-max` 是 **200**，
  `qwen-turbo` 回 **429** `limit_requests`。也就是 403 说的是**这一个模型的免费额度**加上「仅免费
  额度」模式，不是 key 失效、也不是端点坏了——换名即通就是证据。副作用要说清：**P6 的真跑清单里
  凡打 `llm_model` 的步骤（问答、生成、judge 探针）现在都会撞这一条**，要么充值/关掉「仅免费额度」，
  要么把 `LLM_MODEL` 换成一个有额度的名字。顺带一条与 `enable_thinking` 同族的读数：
  `qwen3.7-max` 在**没传** `enable_thinking` 时照样回了 `reasoning_content`，也就是公网百炼那台
  与 token-plan 一样**默认开思考**——`wiring.decision_chat_spec_from_profile` 恒置 `False` 那条
  在两台网关上都是承重的。

下面是 token-plan 那把 key 期间的逐条读数（判别链本身仍然可用，配置现状已不是这样）：

- `.env` 里 `DASHSCOPE_BASE_URL` 指的是公网 `dashscope.aliyuncs.com/compatible-mode/v1`，而那把
  key 在那台**连 chat 都是 401** ⇒ 当时配置的那一对组合压根跑不了生成，探针拿到读数全靠把
  `DASHSCOPE_BASE_URL` 注入成 token-plan。换成按量计费的普通 key 后这条卡点消失，**但 P6 真跑清单
  现在卡在另一处**——`qwen3.7-plus` 的 403（见上面那段）。
- 文档给的向量/重排主机是 `https://maas.qianwenaiapi.com`（原生 `/api/v1`、OpenAI 兼容
  `/compatible-mode/v1/embeddings`、兼容重排 `/compatible-api/v1/reranks`），另一份模型页写
  `cn-beijing.maas...`。**两台对这把 key 一律 401**（含 chat 对照），也就是它不是「区域没开」，
  是这把 key 不归属那两台。
- token-plan（这把 key 唯一有效的那台）：`/models` 回 25 条，**零** embedding / rerank 名（清单是
  chat + audio ASR/TTS + 图像 + 视频 + `decision-model` / `decision-model-preview` / `auto`）；
  三条向量路由 × `qwen3.7-text-embedding` / `qwen3.7-text-embedding-flash` / `qwen3-vl-embedding` /
  `text-embedding-v4` / `text-embedding-v3`，加五条重排名（含公网标准名 `gte-rerank` /
  `gte-rerank-v2` / `qwen3-rerank`）**全部 404 Model not exist**，而 `/compatible-api/v1/reranks`
  在那台是**无 code 的裸 404**（路由压根不存在）。⇒ 读数与平台侧口径同向，两件事分开说：
  **`/models` 列举不能当「不含向量」的证明**——那 25 条零向量名与「那 15 个名字全 404」只是
  **同向证据，不是独立证明**。**实测到的是**「这把 key 在这台拿不到那 15 个名字」；**平台侧声明的是**「token-plan 根本不含
  Embedding 与 Rerank 两族」。后者把上一版那句「不能主张网关不含向量」替掉了，但仍要说清它是
  **被告知而非被测出**——我们没有拿第二把 token-plan 的 key 做对照，也没量过「不互通」的确切
  边界（哪些模型在另一侧、路由形状是否一致，全未验）。
  结向量这张账要一把在 `maas.qianwenaiapi.com` 上有效的普通 API key，**换 `DASHSCOPE_BASE_URL`
  一个值不够**——key 与环境是绑在一起的。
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

`EMBEDDING_BATCH_SIZE` 的默认 **10 是保守占位，不被任何观测支持**（官方文档对 batch 上限自相矛盾，
10 与 20 两处都出现过；2026-12-11 从 embedding 指南的模型表读到的是**批次大小 20 / 每批最大
128,000 token**，`qwen3.7-text-embedding` 那一行——这是文档读数不是实测，因为**这把 key 打不到向量
路由**（见上面「两个前提」），要抬到 20 得先有一把能跑 `probe_embeddings` 的 key 复验一次，
否则就是把一个保守占位换成一个同样没被观测支持的数）。它的 `le=256` 上界同样不是上游的数，而是「一批失败只重一批」不退化成
「重跑整版」的容量口径。`embedding_timeout_seconds` 与 `embedding_max_attempts` 各管一件事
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

### 模型失败控制只有一个入口

分类在 `llm/classify.py`，决策在 `llm/policy.py`，执行器在 `llm/call.py`，熔断状态在
`llm/breaker.py`，配置翻译在 `llm/wiring.py`，向量通路在 `llm/embeddings.py`，
**非流式的工具决策环**在 `llm/toolcall.py`（`run_call` 的第二个消费者，见 `.claude/rules/agent.md`）。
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
