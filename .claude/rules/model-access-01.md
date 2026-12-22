---
paths:
  - "src/kb/llm/embeddings.py"
---
# model-access · 第 01 片（自动分片，内容逐字搬自 `model-access.md`）

> 母文件 `model-access.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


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
