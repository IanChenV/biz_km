# rules/model-access.md 的带日期读数与沿革抄录（2026-12-20 外迁）

正文逐字来自 `.claude/rules/model-access.md`，不做改写；约束本体仍住在 rules 里，本文件只是证据本体。
「原小节 · 题名」与 rules 里那行指针一一对应；按规矩 25，这里不写行号。各段措辞按抄录当日原样保留，
里面的「今天」「上面那段」指的是 rules 原文当时的位置，不是本文件的方位。

### 模型接入 · token-plan 专属环境的平台侧成因口径

来源：`.claude/rules/model-access.md`「模型接入」一节，2026-12-20 逐字外迁。

**同一日由用户补齐的成因（平台侧口径，不是我们的实测）**：token-plan 是**专属环境**，它的
API key 与模型列表与其他环境**均不互通**，并且**它不提供 Embedding（向量）与 Rerank 模型**，
只有文本生成族。这把尺子一次量平了三件事——别的主机回 401 是环境隔离的必然（不是 key 失效、
也不是区域没开）；token-plan 回 404 不是「名字打错」而是**那台本就不含这两族**；以及
**部署时 `DASHSCOPE_API_KEY` 与两个 base_url 必须成对来自同一个环境**——混用（token-plan 的 key
指普通百炼的 base_url，或反过来）不会有一个能用的组合。要接向量与重排，得**换一套非 token-plan
环境的凭据 + 端点**，那是账号侧的事，不是改配置项的一行值。

### 模型接入 · 生成链被账号模式卡住的那组状态码

来源：`.claude/rules/model-access.md`「模型接入」一节，2026-12-20 逐字外迁。

- **生成链今天被账号模式卡住，不是被路由卡住**：同一个 key 打 `qwen3.7-plus` 回 **403**
  `AllocationQuota: Free quota exhausted. To continue accessing the model on a paid basis, please
  add funds or disable the "use free tier only" mode`，而 `qwen-plus` 与 `qwen3.7-max` 是 **200**，
  `qwen-turbo` 回 **429** `limit_requests`。也就是 403 说的是**这一个模型的免费额度**加上「仅免费
  额度」模式，不是 key 失效、也不是端点坏了——换名即通就是证据。副作用要说清：**P6 的真跑清单里
  凡打 `llm_model` 的步骤（问答、生成、judge 探针）那时都会撞这一条**，要么充值/关掉「仅免费额度」，
  要么把 `LLM_MODEL` 换成一个有额度的名字。**2026-12-13 走的是后一条**：`probe_chat_model` 退 0 之后
  默认值已换成 `qwen3.8-flash`（逐格读数与「不主张什么」在下面步 N 那一节），`.env` 若仍写着旧名
  则那条卡点照旧成立——真栈用例因此**不继承** `.env` 的模型名，见 `docs/progress/p6-round3.md` 的「步 P 的读数」。顺带一条与 `enable_thinking` 同族的读数：
  `qwen3.7-max` 在**没传** `enable_thinking` 时照样回了 `reasoning_content`，也就是公网百炼那台
  与 token-plan 一样**默认开思考**——`wiring.decision_chat_spec_from_profile` 恒置 `False` 那条
  在两台网关上都是承重的。

### 模型接入 · token-plan 那把 key 的逐条读数

来源：`.claude/rules/model-access.md`「模型接入」一节，2026-12-20 逐字外迁。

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

### 模型接入 · 文档口径升成实测口径的那一步

来源：`.claude/rules/model-access.md`「模型接入」一节，2026-12-20 逐字外迁。

**下面这一段写于 2026-12-10 那把 key 还打不到向量路由的时候，它的第一句已被本文件上面那条
退 0 读数否证，留着只为说明「文档口径升成实测口径」这一步是怎么走的**：当时说「`EMBEDDING_BATCH_SIZE`
的默认 10 是保守占位，不被任何观测支持」（官方文档对 batch 上限自相矛盾，10 与 20 两处都出现过；
从 embedding 指南的模型表读到的是**批次大小 20 / 每批最大 128,000 token**，那是文档读数不是实测）。
今天的口径是上面那条：**上界是量出来的**（20 可用、21 被拒），所以默认 10 读作「已知上界的一半」
而不是「不知上界在哪」。两句之间的差别正是规矩 10 要挡的形状——同一个数值配两种证据强度，
结论该动的方向不同。抬到 20 仍是一次显式改动（改 `Settings` 默认值 ⇒ `.env.example` 要由用户重跑），
且那次读数只覆盖本机一次观测，不是容量结论。

### 生成侧的量具：`probe_chat_model` · 步 N 量具的覆盖率明细

来源：`.claude/rules/model-access.md`「生成侧的量具：`probe_chat_model`」一节，2026-12-20 逐字外迁。

（`tests/test_tools_probe_chat_model.py`，两文件合计覆盖 97%：读数层 100%，通路层 93%，未盖住的
十五格是 `make_sampler` 的取样闭包（真 `BailianChatClient`，`client=` 缝之外没有别的替身法）、
`_to_arrival` 的返回、`_config_error_line` 的空 `errors()` 兜底、`__main__` 守卫。`raw_control`
**整段有离线覆盖**——`transport=httpx.MockTransport(...)` 是它唯一的注入缝，别去 patch 网络层凑数）。

### 生成侧的量具：`probe_chat_model` · 步 N 六格读数表

来源：`.claude/rules/model-access.md`「生成侧的量具：`probe_chat_model`」一节，2026-12-20 逐字外迁。

**六格读数（2026-12-13，两通真跑，均退 0；量具 `kb.tools.probe_chat_model --thinking both --with-raw`，
宽预算 120/300 那一发）**。凭据走的是生产那一对（`.env` 解析出的 base_url + key，由人放进程环境，
代理不读 `.env`，输出只印 host 与 key 长度），问句固定且不含业务数据：

| 名 / 思考 | 首块 | 首个正文字 | 块数（正文 / usage-only / 静默） | 最大间隔 | raw data 帧（reasoning / content）/ 注释行 |
|---|---|---|---|---|---|
| `qwen3.8-flash` off | 0.803s | 0.803s | 53（49 / 1 / 3） | 0.084s | 35（0 / 32）/ **0** |
| `qwen3.8-flash` on | 2.159s | 2.159s | 73（27 / 1 / 45） | 0.121s | 72（**44** / 25）/ **0** |
| `qwen-plus` off | 0.537s | 0.537s | 44（40 / 1 / 3） | 0.162s | 未取 |
| `qwen-plus` on | **15.78s** | **15.78s** | 229（25 / 1 / 203） | 0.202s | 未取 |
| `qwen3.7-plus` 两档 | — | — | `ModelCallError kind=auth status=403` | — | — |

### 生成侧的量具：`probe_chat_model` · 步 N 格 1 通路的逐发读数

来源：`.claude/rules/model-access.md`「生成侧的量具：`probe_chat_model`」一节，2026-12-20 逐字外迁。

- **格 1 通路**：`qwen3.8-flash` 在生产凭据 + 公网 compatible-mode 上 `stream=True` **跑通**，
  两档都通。`qwen3.7-plus`（改之前的 `Settings.llm_model` 默认值）**两档都 403 `kind=auth`**，
  宽预算与 `--production-budget` 各跑一次都是 403 ⇒ 生产默认档位在 2026-12-13 这天**一上线就必死**，
  而替身级永远看不出来（`ChatStub` 不吃真上游）。这是「换名」这一格的真样本，不是推理。

### 生成侧的量具：`probe_chat_model` · 步 N 格 3 raw 对照的逐帧读数

来源：`.claude/rules/model-access.md`「生成侧的量具：`probe_chat_model`」一节，2026-12-20 逐字外迁。

- **格 3 raw 对照**：flash-on 的裸 HTTP 里有 **44 个 `reasoning_content` 帧**、25 个 content 帧，
  而同一发 SDK 通道的首块在 2.159s ⇒ **`chat.py` 口径 7（langchain 的 delta 转换丢掉思考）第一次
  拿到直接对拍证据**，此前它只是推理。另有一条不要写错的：静默块数（flash-on 45、`qwen-plus`-on 203）
  与 reasoning 帧数（44）**不是同一批东西**——由 `arrivals[0]` 即首字可推，全部静默块都落在首字**之后**，
  所以「静默块 = 思考块」这个等式**不成立**，本表不主张它是什么。

### 生成侧的量具：`probe_chat_model` · 步 N 格 6 对照名的逐发读数

来源：`.claude/rules/model-access.md`「生成侧的量具：`probe_chat_model`」一节，2026-12-20 逐字外迁。

- **格 6 对照名**：`qwen-plus` / `qwen3.7-max`（后者第一通 0.824s）都是 200 ⇒ 403 是**单个名的免费
  额度 + 「仅免费额度」模式**，不是 key 失效也不是路由坏。这一格把 2026-12-11 那条「403 不是名单证据」
  从口径变成了带样本的读数。

### 读侧两个消费点已落地 · 步 O 的一次性隔离栈读数

来源：`.claude/rules/model-access.md`「读侧两个消费点已落地」一节，2026-12-20 逐字外迁。

**2026-12-13 的一次性隔离栈读数**（`tests/test_api_search_server.py`，7 passed；真 MySQL 8.4 +
真 RustFS 1.0.7 + 真 Milvus v2.6.8 standalone + 真百炼 embedding 与 qwen3-rerank；凭据只在临时
env 文件里、输出按口令脱敏）：

- 作者侧五条命中**逐条** `source == "reranked"`、`degraded == []`、首条 `final_score`
  0.9570221244108754（RRF 融合分不是这个量纲，见 `api/search.py:_hit`）。这是 `BailianReranker`
  第一个生产构造点的首次真读数。
- `POST /v1/search` 端到端 9 发：**372.9 / 413.7 / 665.8 / 682.8 / 738.2 / 845.0 / 969.3 /
  1650.9 / 2000.1 ms**。这个区间含一次 query embedding + 两路 `search` + 一次 rerank RPC，
  所以它是**读路径的墙钟基线**，不是 `ask.py` 那句「最坏 ~180s」的替代——后者是「上游全坏时重试
  预算耗尽」的上界，本轮没有量那种形状。
- 档位真落在条数上：`model_profile.rerank_top_n=2` 绑到知识库后，融合 11 条 → 交 2 条，
  且请求体里写 `top_k=5` **顶不穿**（`top_k` 只做端点侧截断，不塞进 `RetrievalConfig.rerank_top_n`，
  理由见 `api/search.py` 模块 docstring 第一条）。
- `/readyz` 首访 20.3ms 且 `checks = {"mysql": "ok", "milvus": "ok"}`（上一轮同栈 13.7ms）——
  「506ms 的大头是每请求新建 Lite 客户端」那句从此只适用于 Lite，真服务端的首访量级是几十毫秒。

### 问答首字的量具：`probe_first_token` · 步 X 退 0 那一通的逐发读数

来源：`.claude/rules/model-access.md`「问答首字的量具：`probe_first_token`」一节，2026-12-20 逐字外迁。

**退 0 那一通的逐发读数**（真 MySQL 8.4 + 真 RustFS + 真 Milvus v2.6.8 standalone + 真百炼，
tenant 990115 / kb 156「报销与出差」/ 语料切成 3 块，每发新会话；readyz 2.77s **不计入任何时刻**）：

| 发 | 首字节 | meta 帧 | 首个带正文 delta | 末帧 | meta→正文 | delta 帧 | 正文字符 | 字节 |
|---|---|---|---|---|---|---|---|---|
| 1 | 0.287 | 0.287 | 1.866 | 2.906 | 1.579 | 37 | 141 | 2967 |
| 2 | 0.053 | 0.053 | 1.395 | 2.460 | 1.342 | 36 | 141 | 2935 |
| 3 | 0.056 | 0.056 | 1.298 | 2.224 | 1.242 | 33 | 138 | 2821 |

同一通里 worker 排空是 `claimed=6 succeeded=6 failed=0 reclaimed=0 aborted=0`，回库点名
`ingest_job` id 12210..12215（parse / acl_recompute / chunk / embed / index / acl_recompute）——
步 K 补的三条排点第一次以真行形状对上。

### 串链真栈上的档位读数 · 步 AD 串链真栈档位读数

来源：`.claude/rules/model-access.md`「串链真栈上的档位读数」一节，2026-12-20 逐字外迁。

`POST /v1/chat/stream` 在一次性隔离栈（真 MySQL + 真 RustFS + 真 Milvus standalone + 真百炼）上
第一次走完整条链，四样都是真上游：`model == requested_model == "qwen3.8-flash"`、
`is_degraded false`、`citations_count 4`、`tokens 315/33`、`latency_ms 1701`；
embedding 实测通路仍是 `qwen3.7-text-embedding`（`batch_size 2`，没碰到在册上限 20）。

### 串链真栈上的档位读数 · 步 AD 软删那一发的字段读数

来源：`.claude/rules/model-access.md`「串链真栈上的档位读数」一节，2026-12-20 逐字外迁。

- **软删后那一发的「没烧模型」由 `model is None` 作证**，不是由 stub 计数：`citation_drop` ×4 全
  `reason == document_deleted`，终帧 `is_degraded true` + `refusal_reason all_citations_dropped` +
  `citations_count 0`。替身档数的是 `ChatStub` 被调几次，那证的是另一件事（规矩 10：两族留痕不互顶）。
