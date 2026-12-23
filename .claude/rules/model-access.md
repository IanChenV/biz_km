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


> **本文件已于 2026-12-22 做分片**：正文逐字搬进同目录 `model-access-NN.md`，
> 分片理由与验证见 `docs/progress/context-optimization-2026-12-22.md`。**没有一句规矩被删除**，
> 只做「哪一片在什么路径命中时才进上下文」的切分。别处按小节名引用本模块时，按下表回到对应片。
> 重跑分片用 `.claude/tools/context_rules_split.py`，校验用 `.claude/tools/context_rules_check.py`。

## 分片索引

> 每行是「片名（字节，命中路径）→ 该片内的小节名」。小节名**逐字留在本文件**，
> 所以按小节名引用本模块的指针仍指得到这里；正文在箭头指到的那片，没有一句被删。
> 路径只列前 3 枚（那是该片最贴的几枚），全量以片内 `paths:` 为准。

- `model-access-01.md`（4984 字节，命中 `src/kb/llm/embeddings.py`）
  → 模型接入（百炼端点、凭据现状、向量与重排通路） / 模型接入 / 同一日稍晚换成按量计费的普通百炼 key，上面那两个前提已销账，且部署已整体脱离 token-plan / ，VERDICT 两行：
- `model-access-02.md`（7472 字节，命中 `src/kb/llm/**`, `src/kb/tools/probe_*.py`, `src/kb/tools/launch_env.py`，另 9 枚见片内；**2026-12-23 格 31 追加末条，非搬移**）
  → 同一句被拒 / 两条路由都通 / 生成链曾被账号模式卡住，不是被路由卡住 / 这些逐发读数与沿革在 `docs/progress/rules-readings/model-access.md`「生成 / 今天没有生产意义 / 这些逐发读数与沿革在 `docs/progress/rules-readings/model-access.md`「to / `Settings(_env_file=None)` 不等于「这条链读不到 `.env`」
- `model-access-03.md`（4969 字节，命中 `src/kb/llm/wiring.py`, `tests/test_llm_wiring.py`, `src/kb/llm/embeddings.py`，另 3 枚见片内）
  → 两条未经实测但可直接抄的口径
- `model-access-04.md`（5643 字节，命中 `src/kb/api/stream.py`, `src/kb/domain/model_profile.py`, `src/kb/tools/probe_chat_read.py`，另 3 枚见片内）
  → 生成侧的量具：`probe_chat_model`（2026-12-13 步 N 落，**六格读数已取**） / 格 1 通路 / 格 2 延迟（结论与计划原文相反，要按这一条读） / 格 3 raw 对照 / 格 4 usage-only / 格 5 keepalive
- `model-access-05.md`（5430 字节，命中 `src/kb/core/config.py`, `src/kb/llm/tool_attempt.py`, `tests/test_agent_flow_server.py`）
  → 格 6 对照名 / 403 不是「名字不可用」 / 我方预算判死绝不落进 REJECTED / 宽预算测量 ≠ 生产预算判定 / 两通道的答案不能互相顶替 / 不换环境
- `model-access-06.md`（5959 字节，命中 `src/kb/llm/call.py`, `src/kb/api/wiring.py`, `src/kb/api/search.py`，另 6 枚见片内）
  → 失败那三列都沿 `__cause__` 取，且三列不合并 / `status` 有两个来源 / 裸通道只报线上真回来的状态，且「没读到帧」不当读数 / `main` 的退 2 有三种，不是两种 / 读侧两个消费点已落地（P6 第三轮 步 O，2026-12-13 真栈读数） / 重排的 base_url 只许走 `rerank_base_url_from_settings` / 读侧单次尝试 / 这些逐发读数与沿革在 `docs/progress/rules-readings/model-access.md`「步 / 问答首字的量具：`probe_first_token`（2026-12-14 步 X 落，三态退码各一发真读数）
- `model-access-07.md`（5470 字节，命中 `src/kb/api/chat.py`, `src/kb/api/stream.py`, `src/kb/services/agent/ledger.py`）
  → 它与 meta 帧逐字相同 / 退 0 那一通 / `meta→正文` 是检索 + 生成首字的合计 / 首字节不能按 INSERT 次数归因 / 不是容量结论也不是 P50 / 不是只写过没跑过 / 拒答仍拿到 430 字节 / 它多出来的两维：档位与工具跳数（2026-12-22 P8 第三轮 格 14） / 只有一处 / 每次读新开短
  会话
- `model-access-08.md`（5364 字节，命中 `src/kb/llm/call.py`, `src/kb/llm/policy.py`, `src/kb/llm/wiring.py`，另 7 枚见片内）
  → 两条渲染规则方向相反，别顺手统一 / 一次 argparse 现量（Python 3.13.3），它否证了格 14 上一通写下的主张 / 串链真栈上的档位读数（2026-12-15 步 AD，`tests/test_documents_flow_server.py`） / 档位是刻意钉死的 / 软删后那一发的「没烧模型」由 `model is None` 作证 / `latency_ms` 与端点耗时是读数不是契约 / 模型失败控制只有一个入口 / 已经向用户吐过 token 就不重试 / 降级不静默 / 没退路时给来源，不给编造的答案 / embedding 不参与降级链
- `model-access-09.md`（5171 字节，命中 `src/kb/llm/call.py`, `src/kb/llm/wiring.py`, `src/kb/processes/worker.py`，另 2 枚见片内）
  → ：本仓装的 `openai` 建在 `httpx2`
  上，它的 `HTTPError` 与 `httpx` 的同名类 / 「携带 `FailureKind` 的自有信号」认的是基类而不是流式那一族 / 熔断器的生命期与三个方法（2026-12-21 P8 第三轮 格 10 起） / 任何常驻进程才是它有意义的生命期 / 每副本各一份，跨进程没有熔断视图

- 别处按名指过来、而不在任何片首行的块内引导句：「token-plan 专属环境的平台侧成因口径」→ `model-access-01.md`、「token-plan 那把 key 的逐条读数」→ `model-access-02.md`、「文档口径升成实测口径的那一步」→ `model-access-03.md`、「步 AD 串链真栈档位读数」→ `model-access-08.md`、「步 AD 软删那一发的字段读数」→ `model-access-08.md`、「步 N 六格读数表」→ `model-access-04.md`、「步 N 格 1 通路的逐发读数」→ `model-access-04.md`、「步 N 格 3 raw 对照的逐帧读数」→ `model-access-04.md`、「步 N 格 6 对照名的逐发读数」→ `model-access-05.md`、「步 N 量具的覆盖率明细」→ `model-access-04.md`、「步 O 的一次性隔离栈读数」→ `model-access-06.md`、「步 X 退 0 那一通的逐发读数」→ `model-access-07.md`、「生成链被账号模式卡住的那组状态码」→ `model-access-02.md`。
