---
paths:
  - "src/kb/llm/call.py"
  - "src/kb/llm/policy.py"
  - "src/kb/llm/wiring.py"
  - "src/kb/llm/breaker.py"
  - "src/kb/core/config.py"
  - "src/kb/llm/classify.py"
  - "src/kb/llm/toolcall.py"
  - "src/kb/llm/embeddings.py"
  - "src/kb/llm/tool_attempt.py"
  - "tests/test_documents_flow_server.py"
---
# model-access · 第 08 片（自动分片，内容逐字搬自 `model-access.md`）

> 母文件 `model-access.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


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
