---
paths:
  - "src/kb/api/chat.py"
  - "tests/test_api_agent.py"
  - "tests/test_api_agent_mcp.py"
  - "src/kb/services/audit/reads.py"
  - "src/kb/services/agent/ledger.py"
---
# agent · 第 05 片（自动分片，内容逐字搬自 `agent.md`）

> 母文件 `agent.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **`audit_log` 的第一个生产者，两个字面值是对外形状**（`agent/ledger.py`）：`action="agent_tool_call"`
  与 `target_type="tool"` 走的是 `ix_audit_log_action` / `ix_audit_log_target`，是合规查询的维度而不是
  自由文本——**改名等于清空看板的这个查询维度**。`detail` 只有步序、`call_id`、ok、耗时、脱敏参数摘要、码：
  `summarize_arguments` 在**轨迹构造那一刻**就把串遮成 `<masked:N chars>`（轨迹构造点就是 sanitise 点）。
  **判据是「留不留」而不是「脏不脏」**：`outcome._is_safely_recordable` 要的是
  `[A-Za-z0-9_-]{1,32}` 的 **fullmatch**——只有短 ASCII 标识符形（`2026-12`、`ORD-7`）原样进账，
  其余（含空白、**含任何非 ASCII 字母**、超 32 字符）一律遮。这里原先写的是「含空白的串」，
  那句在本轮被现量否证（2026-12-22 任务 6 接线：中文 `接线` 一个空白都没有，仍落成
  `<masked:2 chars>`），而它同时被抄在 `services/agent/ledger.py` 与 `services/audit/reads.py`
  两份 docstring 上——**三处同批改**，因为「判据描述与实际判据相反方向漏」的形状是：
  有人拿这句话当判据写断言（`tests/test_api_agent_mcp.py` 第 1 发首跑正是如此），红在断言而不是红在行为。
  里面没有报销金额、没有知识库正文、没有用户问题。**`created_at` 排不出轨迹序**——`now()` 不带 fsp
  参数 ⇒ 默认值只有秒精度（`.claude/rules/environment.md` 早先已实测），一次问答串行跑三个工具落在同一秒是常态，唯一的定序依据是
  `detail["step"]`。`actor_id` 是 `FK user.id ON DELETE SET NULL`，只能传真实用户 id 或 None（塞工号或
  字符串在开了 FK PRAGMA 的会话里当场 `IntegrityError`）。只 flush 不 commit；图跑完后调用方回滚，
  审计行一起回滚——这是接受的取舍（孤儿行会让合规查询说假话，比查不到更糟）。
  **2026-12-19 起「调用方」有了 HTTP 侧那一个**：`api/chat.py` 的 `mode="agent"` 那一档把图接进
  问答端点，于是本模块从此有生产调用方，而「随答案同批」这个取舍第一次落到真实事务上——
  审计行随那次 `session.commit()` 提交，随 `_run_turn` 的 `except BaseException: session.rollback()`
  一起消失（**一次落库失败的问答不留任何工具轨迹**）。决定写在 `chat.py` 模块 docstring 第五节第二条，
  钉它的是 `tests/test_api_agent.py` 里那发「答案行 INSERT 失败」的用例（它断
  `audit_log` 归零，不是断「有回滚调用」）。在此之前本模块零生产调用方，那句「接线那个人要自己决定」
  是无主的；现在它有名字了，而 `request_id` 从
  `ActorContext` 带下来，按 `audit_log.request_id` 的列宽在构造期挡（R16：不挡则 SQLite 全绿、真库
  INSERT 撞 1406，而报错发生在审计行上而不是问答上）。
  **2026-12-20 P8 第二轮格 5-A 起这一族第一次有读端**：`GET /v1/audit/requests/{request_id}` 把
  `detail` 的六键**原样交出**（`step` / `call_id` / `ok` / `elapsed_ms` / `arguments` / `codes`），
  读端不重做遮罩也不收敛成摘要——遮罩做在构造那一刻，读端重算等于承认有两个 sanitise 点。
  两条连带要说白：① 本文件那句「改名等于清空看板的查询维度」从此**有了对象**（`action` 与
  `target_type` 是 `GET /v1/audit` 仅有的两枚自由串过滤器的取值，仍无注册表）；
  ② `docs/api.md` 问答流式那一节那句「图跑挂那一格仍只能从日志找回」**没有因为读端而改变**——
  读端读不到的是同一批行，别把「有 API 可查」读成「失败问答的轨迹可追」。
  读端口径的 canonical 在 `rules/http-entry.md`「审计账的 HTTP 读端」与 `rules/acl.md`「第六枚角色闸」。
- **两闸两码，别互相顶替**（定案 14 / R15）：`tool_output_truncated` 说的是「**模型**没看全」
  （`agent_tool_result_max_chars`，执行点 `tools/clamp.py`），`facts_truncated` 说的是「**我们**把结论丢了」
  （`agent_facts_max_chars`，执行点 `nodes.py` 聚合 facts 处），`facts_dropped` 说的是「prompt 预算挤掉」
  （执行点 `generation/prompt.build_prompt`）。三者运维该动的旋钮不同，混一个码就是「看板有降级但没人
  知道该修哪」。facts 的排序前提是**判定行恒先、明细行垫后**（从尾部截才伤得最轻）；不变式一句话：
  **超标结论要么完整在场，要么带着码消失，不许静默消失**。`clamp.py` 另有一条：
  `CLAMP_NOTE` 本身计入限量、`MIN_MODEL_TEXT_CHARS` 在构造期就拒（否则一个极小的配置会让模型收到
  一句提示语而没有正文）。
- **`period` 的 `current` 是哨件，时钟必填且无默认值**（定案 12 / R13）：形状闸住在
  `tools/period.py:parse_period`，**不是** `ToolSpec.select`——后者的白名单只有 `type` 与 `enum`，
  没有 `pattern`，所以 `YYYY-MM` 的正则挡在 schema 里也不会生效。给 `clock=utc_now` 这样的默认值就是
  留了「忘注入也能跑」的形状，测试会在每月 1 号漂成空结果（那个形状与「检索坏了」不可区分）；一次调用
  只读一次钟（两次可能跨月，把同一次查询劈成两个月份）。解析后的**具体**年月才进审计——哨件进审计
  等于没记。自然语言「本月」不做同义词归一：只认 `current` 一个写法，其余回灌话术里教格式。
