---
paths:
  - "src/kb/llm/wiring.py"
  - "tests/test_llm_wiring.py"
  - "src/kb/llm/embeddings.py"
  - "src/kb/domain/model_profile.py"
  - "src/kb/tools/probe_embeddings.py"
  - "tests/test_tools_probe_embeddings.py"
---
# model-access · 第 03 片（自动分片，内容逐字搬自 `model-access.md`）

> 母文件 `model-access.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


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
