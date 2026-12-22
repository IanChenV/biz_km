---
paths:
  - "src/kb/llm/rerank.py"
  - "tests/test_qanswer_records.py"
  - "tests/test_api_chat_server.py"
  - "src/kb/services/retrieval/ask.py"
  - "src/kb/services/qanswer/records.py"
---
# generation · 第 02 片（自动分片，内容逐字搬自 `generation.md`）

> 母文件 `generation.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **两个 base 不是一回事，必须显式分键**：`Settings.dashscope_base_url` 是
  `.../compatible-mode/v1`，rerank 要的是原生 `.../api/v1`；Settings 无 env_prefix，它读的正是 SDK
  自己也会读的 `DASHSCOPE_BASE_URL`——部署侧一导出该变量，compatible-mode 的地址就会顶到 rerank
  通路上，而**下场不是报错**：404 被认成一次 `RERANK_FAILED` 降级，答案照出、只是排序退回融合序，
  没人会去查配置。因此新键 `dashscope_rerank_base_url` 独立一条，且
  `wiring.rerank_base_url_from_settings` 判的是「值里带 compatible-mode 路径段」而不是「与
  `dashscope_base_url` 相等」（后者会误伤两个地址指到同一网关的部署）。**不在 Settings 构造期挡**：
  顶错是一个取值问题而非跨字段矛盾，为一个没人会故意提交的值让进程起不来比排序退化更糟。
- **rerank 的裸 `ValueError`（空 query / 空 documents）不折进失败族**：那是调用方的形状 bug，不是
  上游故障，触网前就挡掉。放它进 `run_call` 会把一次编程错误记进模型健康度样本，还会喂熔断。
- **`RerankHit` 的所有权在 `llm/rerank.py`**：`llm/` 从不 import `services/`（实测只有
  `..core.errors` 与 `..domain.model_profile` 两条边），而 `services/retrieval/ask.py` 已经 import
  `llm.*`——类型定义若留在上层就是反向依赖。所以下层定义、上层 re-export（名字与 `__all__` 不变）。
  「响应可不可信」的判定（下标合法 / 不重复 / 分值有限）**留在 retrieval 侧**：那是我们的信任边界，
  不是供应商语义。
- **`SHRINK_CONTEXT` 的唯一执行点在 `generation/prompt.build_prompt`，且排在触网前**：`classify.py`
  写明「无法从异常推出上下文超长」，而 `run_call` 拿到 `SHRINK_CONTEXT` 时**不执行**它
  （`test_llm_call.py` 钉着）。缩的是**引用集**不是问题本身；二次仍装不下就 `context_overflow` 拒答，
  不交一个零来源的提示给刚说过「只能依据来源作答」的指令。
- **引用编号稠密 1..k 由装配循环保证，越界角标只发降级码、不静默**：`AnswerOutcome` 构造期就拒断档
  （「留原号、跳过被裁那条」在结构上完全自洽，只有这个闸门看得见它）。`dangling_markers` 只在
  **跑完**的答案上判——中断那条的最后一个标记可能是被截断的半个数字，报成「引用了不存在的来源」
  会把人指向模型幻觉，而实际原因是连接断了。
- **`profile` 必须显式传到检索入口**：`ask.py` 写明生产读路径漏传**不报错**，表现是某个库把
  `rerank_top_n` 调成 3 而线上仍交 5 条。`answer(...)` 因此把它做成必填参数，不给「忘记传」这个
  形状存在的机会；`ModelProfile.cache_key` 本轮补进 `max_output_tokens`（此前同模型同温不同输出上限
  的档位会共享客户端、拿错上限）。
- **失败分派表只有一处**（`answer.py` 的 docstring 五条）：检索挂了 502 **上抛**，不折成拒答——把
  基础设施故障伪装成内容缺失正是 `pipeline.py` 花力气避免的形状；`FAIL_FAST`（认证 / 参数 / 内容审查）
  原样上抛，只有 `REFUSE_WITH_SOURCES` 变 `model_exhausted` 并交出来源；交接后的失败看**有没有正文**：
  有则 `stream_aborted` 交半截真答案（那半截往往正是答案），一个字都没有是 502 而不是话术。
- **P4 认下的两条有损项，2026-12-13 步 P 各落了一半**（原先都写作「缺的是 P6 的出口」）：
  - `degraded_codes` 的**列**由迁移 `0004_qa_degraded_codes` 就位（`JSON NOT NULL`，默认空 list），
    **写者**现在是 `services/qanswer/records.py:record_answer`——`qa_session` / `qa_message`
    不再是零 ORM 构造点。判据**只在真库上分得开**：SQLite 兜得住「写侧漏带显式 list」，而 MySQL 的
    JSON 列不接受字面量 DEFAULT（裸 INSERT 撞 1364，读数见 `rules/migrations.md` 步 L），
    漏带就是 1364 或 `NULL`。2026-12-13 在真 MySQL 8.4 上回读到 `[]` 而非 `NULL`
    （`tests/test_api_chat_server.py`，8 passed），`citations` 同理。
  - `load_citations` 的 `DropReason` 分布**到日志了**：`build_sink_callbacks` 把 `CITATION_DROP`
    逐条发进事件账（`on_drop` 不折集合，定案 8；事件名与四格绑定钉在
    `tests/test_qanswer_records.py`）。**仍不到 `AnswerOutcome`**——终帧里没有那一格，
    「召回了但引用全被摘掉」在响应侧今天仍只有 `all_citations_dropped` 一句；而真栈那一发**零丢弃**，
    所以 `citation_drop` 事件本身**没有真依赖读数**，别把「发射点已接」读成「服务端已验」。
