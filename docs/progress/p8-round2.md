# P8 第二轮 · 阶段 2（2026-12-19 由 P8 第一轮 #23 的格 7 之后开册；**同日格 1 交付工具尝试段的失败控制，本册从此有读数**）

> **指针（dated 2026-12-19）**
>
> - 上一轮台账：`docs/progress/p8-round1.md`（2026-12-17 开册，2026-12-19 交完 #23 的格 0~7，
>   路线图**阶段 1** 的三格齐；界面本体与 A~F 六组仍有未勾项，那一册还没到「整轮收口」的状态词）
> - 本轮主语：`resume/project-roadmap.md` 的**阶段 2**——格 1 是其中「每工具超时 + 重试 + 熔断」那一格
> - 状态词表与「一轮一份」的口径：`docs/progress.md` 的「状态词」小节
>
> **开册时不排后续格的顺序**：阶段 2 余下几格的前置（哪些旋钮进 `Settings`、限流与口令复杂度是否
> 同一轮）今天没有裁定。在它们之前写「先做 X 再做 Y」是凭想象而不是计划（同上一轮开册那条口径）。

## 这份册是什么、不是什么

**是登记 + 读数，不是计划。** 每格带登记方、可复现判据、被现量否证的句子、未验项四件套；
不写百分比、不写预计行数、不写端点总数。格与路线图小格的对应关系写在各自标题里，
因为「本轮第几格」与「路线图第几小格」不是一回事（上一轮 #23 的八格才抵阶段 1 的三格）。

## 格 1 · 每工具超时 + 重试 + 熔断（2026-12-19，阶段 2 第 4 项，详版「任务 3（简版）」）

### 0. 设计：为什么是这七个零件，而不是一个 `try/except + sleep`

**要解决的问题（现状，非设想）**。`POST /v1/chat/stream` 的 agent 档里，工具那一跳今天只有
`services/agent/reflow.py:_executed` 的两条 `except`——它把 `ToolArgumentError` / `ToolExecutionError`
折成话术，**一次都不重试、没有工具级超时、也不进任何熔断桶**。熔断桶的键是
`(模型名, 失败族)`，而工具的名字压根没出现在任何一次 `run_call` 里。后果是一条反复挂起的检索网关
会被模型点多少次就打多少次，唯一的止损是 `agent_total_budget_seconds=180`，而它只在**节点之间**生效。

**落点裁决（这里偏离了路线图那句「`llm/toolcall.py` 与 `services/agent/nodes.py` 的工具执行段」）**。
两个被点名的位置都不能收这个信封：

- 放进 `llm/toolcall.py`——它讲的是**供应商响应的语义**（模块 docstring 那七条全是「上游回的那段
  JSON 长什么样」的实测），并且明写「不重试、不判超时、不执行工具」。那句话就是「这个文件的边界
  在哪」的判据，合并它就把一条已存在的闸拆掉了。
- 放进 `services/agent/`——撞规矩 6（调用点不得自拼 try/except + sleep，不得引入第二个失败控制入口）。

于是新建 `src/kb/llm/tool_attempt.py`，并把**偏离的理由写进被点名的那个文件**（`toolcall.py` 的
模块 docstring 末尾新增一段），而不是只写在这份台账里——下一个动 `toolcall.py` 的人要先看见它。
路线图后半句没有偏离：执行段仍在 `services/agent/`，那一层只**捕与折码**。

**七个零件，每个都对应一个「看起来更简单的写法」**（canonical 在 `tool_attempt.py` 的模块 docstring，
这里只留推理链）：

1. **重试零新代码**：把一次工具调用当成一条**单成员链**喂给既有 `run_call`
   （`chain=CallChain((target,))` ⇒ `has_fallback` 恒假）。于是「该不该再试一次」仍然只有
   `policy.decide` 一个答案，`Retry-After`、全抖动退避、`estimated_backoff_total_ms` 全部照旧生效。
   自写 `for attempt in range(n)` 会让退避曲线出现第二个解释者。
2. **超时是协作式的**（本格最大的有损项，读结论先看这条）：判据只在**尝试边界**上——进 `run_call`
   之前一次、每次 attempt 之前一次。所以「工具真的挂在那儿不返回」时 `timeout_seconds` **不会**打断它，
   那一发的墙钟上界是工具自己那次 RPC 的传输超时。真抢占要另起线程并把 `ActorContext.session`
   改成工厂，而那会同时废掉定案 5（串行执行 ⇒ 审计 `step` 序 == 副作用序）。本格兑的是另一半：
   **不让一次工具把整轮预算烧穿**。
3. **生效 deadline = `min(整轮 deadline, 起点 + 工具超时)`**，且只有 `AttemptBudget.deadline_of`
   一处合流。写两遍 `min` 就会漂移；而取 `min` 而非「工具超时优先」是因为 `agent_tool_timeout_seconds`
   是一个上界旋钮，它不该有能力把整轮预算放宽。
4. **不新增 `FailureKind`（规矩 8）**：`policy.ToolTimeoutError` 携带既有的 `FIRST_TOKEN_TIMEOUT`。
   为此把原先的 `StreamFailureError` 抽出一个基类 `KindedFailureError`，`classify` 改成**认基类**——
   工具那一支显然不是流式过程，若只认流式子类，出路只剩「调用点自己判超时」（第二个分类点）或
   「新造 kind」（撞规矩 8）。复用带来的三件连带（不可重试 / 进 transport 桶 / 语义同源）逐个有断言。
5. **桶键 `tool:<注册名>`，前缀字面量全模块只出现一次**（`tool_target`）。名字必须来自注册表而不是
   模型回传的那串：让模型控制熔断桶的键，等于给它一条「每次换个名字就能把一个挂掉的工具打到永远」
   的通路，且那串长度不受 `audit_log.target_id` 的 64 约束。
6. **「一次都没打出去」不进工具桶，attempt ≥ 2 的止损进桶**——两种不对称各有用例。入口那一支在
   `run_call` **之前**抛；若它也记桶，累积 `failure_threshold`（默认 5）次就会把一个**健康的**工具
   停派 30 秒，而日志里一次真故障都没有。反之「反复打不完预算的工具正该被停派」是这个方向上更好的默认。
   两笔账在 `model_call` 事件里仍分得开（kind 不同）。
7. **拆壳交回原异常**：`ModelCallError` 是**模型调用**的外壳，工具调用点认不出它底下是什么。
   所以 `__cause__` 原样冒泡——`reflow._executed` 的两条既有分支因此一字不改地继续成立；
   只有 `__cause__ is None` 那一种外壳漏到调用点，那是**熔断未放行**（`run_call` 里唯一不带成因的
   终态，这条结构事实是本格异常契约成立的全部依据）。拆成独立函数 `_propagate` 是为了**不写 `from`**：
   B904 会要求 `raise ... from err`，而这里任何 `from` 都是破坏性的（`classify` 只追 `__cause__`）。

**账走 `on_report`，不新增第七类事件**：一次工具尝试的每一拍打出一条 `CallReport`，它的 `model`
就是 `tool:<注册名>`，看板按前缀分开模型账与工具账。加一类 `tool_attempt` 事件是给同一个问题第二个
真值源——轨迹答「这条调用花了多久、成没成」，账答「它打了几次、每次谁判的」。

**重试次数复用 `LLM_MAX_ATTEMPTS`，不新增 `AGENT_TOOL_MAX_ATTEMPTS`**：次数只是上界，deadline 才是
执法者；把次数做成旋钮会让人以为调它就能控制延迟。

**待接线的形状（下一格，本格零生产调用点）**：`reflow.py` 把独立 `clock` 折成
`budget: AttemptBudget` + `hard_deadline`，在四道闸之后加第 5 道「墙钟」闸（`dispatched=False`、
elapsed 0），用 `run_tool_attempt` 包 `resolved.call`；`nodes.py` 收 `tool_retry` /
`tool_timeout_seconds`；`generation/outcome.py` 新增 `TOOL_TIMED_OUT` 归因码；
`core/config.py` 新增 `agent_tool_timeout_seconds`（默认 30.0，`gt=0`，且构造期拒
`>= agent_total_budget_seconds`——规矩 23）；`api/chat.py` 做装配。**路线图那句验收
（「真网关挂起时，工具级超时先于 `agent_total_budget_seconds=180` 触发」）落在这一格，不在本格。**

### 1. 交付清单

- **`src/kb/llm/tool_attempt.py`**（新增；现量 210 行、公开面四枚
  `TOOL_TARGET_PREFIX` / `AttemptBudget` / `run_tool_attempt` / `tool_target`；顶层 def/class 现量 **5**
  （另两枚是 `_propagate` 与 `_timeout`）；判据
  `wc -l < src/kb/llm/tool_attempt.py` 与 `grep -c '^def \|^class ' src/kb/llm/tool_attempt.py`）。
  零新依赖、零迁移、零新 `Settings` 字段（因此**本格不需要 `make env-example`**）。
- **`src/kb/llm/policy.py`**：`StreamFailureError` 的「携带 kind」抽成基类 `KindedFailureError`
  （基类仍**不给 `kind` 默认值**，漏写就是 `AttributeError`），新增 `ToolTimeoutError`；
  模块头那句「三个信号」改成「带 kind 的失败信号家族：流式三个 + 工具尝试一个」。
- **`src/kb/llm/classify.py`**：`_classify_one` 的分支从 `StreamFailureError` 换成基类（**唯一一处
  行为改动**），口径 1 追加「认的是基类不是子类」那段理由。
- **`src/kb/llm/toolcall.py`、`src/kb/llm/wiring.py`**：各一段 docstring。后者那句
  「真要做入口级 deadline 得先给 `run_call` 加总预算」被本格**部分否证**——工具那一跳已有另一种
  入口级 deadline（不给 `run_call` 加字段，而是在 attempt 之前用注入时钟判），所以那句话从此
  **只对读侧成立**。
- **`tests/test_llm_tool_attempt.py`**（新增；现量 528 行、17 发函数 / **23 格**（两发 parametrize）；
  判据 `uv run pytest tests/test_llm_tool_attempt.py -q --no-cov --collect-only`）。
  全部走注入时钟（定案 12），零 sleep 撞时序。
- 三个既有测试文件各补锚：`test_llm_policy.py` 一发（新信号不是流式信号 + 分区表复用后果真读）、
  `test_llm_classify.py` 的携带者 parametrize 加第四格并新增一发（它落 transport 桶而不是
  「动不了的那堆」）、`test_llm_streaming.py` 那句「`StreamFailureError` 的第一个真生产者」改成
  「那三支的唯一生产者」并点名工具那一支不在这里。

### 2. 判据与现量（每条都跑过，跑在终树上）

- 四文件簇：`uv run pytest tests/test_llm_tool_attempt.py tests/test_llm_policy.py
  tests/test_llm_classify.py tests/test_llm_streaming.py -q` → **193 passed**（23 / 49 / 91 / 30，
  逐文件 `--collect-only` 现量）。
- 门禁（不带 cov）：`uv run pytest -q` → **6493 passed, 30 skipped, 86 warnings in 148.52s**。
  skip 的读法按规矩 24（`collected − passed` 推不出 skip 枚数；这里是 `-rs` 摘要点名）；
  **warnings 数不进结论**——它随「带不带 `--cov`」「跑单文件还是全库」换口径。
- 承重六格的读数（不是「跑绿了」而是每个数各说一件事）：
  - `test_a_transient_fault_is_retried_under_the_same_target`：3 次派发、2 次退避、
    账上 kind/action 依次 `(NETWORK, RETRY_SAME_MODEL)` ×2 后 `(None, None)`，且三行 `model` 全是
    `tool:kb_search`——重试环一行没新写。
  - `test_the_retry_stops_at_the_tool_deadline_not_at_the_attempt_cap`：`max_attempts=5` 而
    **calls == 2**、kinds 末位 `FIRST_TOKEN_TIMEOUT`、`clock.now < hard_deadline`。
    「停了」是 deadline 停的，不是次数用尽——后者恰好是这格要否证的解释，所以故意把上界调到跑不满。
  - `test_the_round_budget_wins_when_it_is_tighter_than_the_tool_timeout`：工具超时 30s、整轮只剩 5s、
    每跳 10s ⇒ **calls == 1**。这一格与上一格合起来才叫 `min`。
  - `test_an_expired_budget_touches_neither_the_tool_nor_the_breaker`：calls 0、
    `breaker.failures == []`、`reports == []`（口径 6 的入口那一支）。
  - `test_a_timeout_between_attempts_does_reach_the_transport_bucket`：
    `failures == [("tool:kb_search", "transport")] * 2`（口径 6 的另一支，两格**必须相反**）。
  - `test_a_blocked_tool_surfaces_the_shell_without_any_dispatch` 与
    `test_a_block_after_a_real_failure_hands_back_the_tool_error`：前者 `__cause__ is None`、
    `kind is None`、`detail["blocking_groups"] == ["transport"]`；后者阈值改 1，先失败再开闸 ⇒
    交回的是 `ToolExecutionError` 而不是外壳。两格划出「唯一会漏到调用点的那一种外壳」。
- 三条纪律判据（按 AST，不按子串——本文件的 docstring 里就写着 `tool:`）：
  `test_the_prefix_literal_is_written_once`（整串相等的常量恰好 1 处）、
  `test_a_kind_carrying_class_that_forgets_its_kind_is_an_error_not_a_silent_unknown`
  （真造一个漏写 `kind` 的子类当场 `AttributeError`，并断基类那行**只有注解没有赋值**——
  判据读的是 `policy.py` 的源，因为基类不住在本模块）、
  `test_the_module_keeps_time_behind_the_injected_clock`（`time.*` 的**调用**集合为空，
  `sleep` 只作为默认值出现；`datetime` 不在 import 表）。
- 静态门：`make lint`、`make type`（`Success: no issues found in 207 source files`）、
  `uv run ruff format --check` 全绿。

### 3. 基线读数（**本格未跑带 coverage 的基线通**）

上面那通是 `pytest -q`，**不带 `--cov`**，因此它不是「基线数那一通」。规矩 24 要求那一通独占工作树，
而本格之后还有接线格要落 `src/`，两格合并再跑一次才是该抄进台账的那组数。**此处不填数**——
填了就是把一个没跑的读数写成跑过（规矩 10）。

### 4. 本格写下又被现量否证的句子

- **「calls == 3」是错的，实际 2。** 第一版那条验收用例断「第三次 attempt 会跑起来再被截住」，
  实测 `calls == 2`：deadline 判在 `_attempt` **进门之前**，第三次压根没派发。于是模块 docstring
  「上界五次，实际两次就被截住」与用例文案一起改，断言也改——**这一格若真跑成三次，说明判定点
  写在了动作之后**，那正是要挡的形状。
- **「`StreamFailureError` 的第一个真生产者在这里」这句在 `test_llm_streaming.py` 里活了一天多。**
  基类抽出来后，`streaming.py` 是那三支的唯一生产者，工具那一支走 `tool_attempt.py`。
  那句话不改就会让人去 `streaming.py` 找工具超时的抛出点。
- **只加了 import 没加用例，被 `ruff` 的 F401 抓出来。** 我当时写下「`test_llm_policy.py` 补了一发」
  而文件里只有两行 import——一条静态门把我自己的假话现了形。补完之后重跑才有那 49 格。
- **基类锚点第一版读错文件**（读 `tool_attempt.py` 而不是 `policy.py`），且没有行为证据。
  改成「真造子类 + 读定义处的源」两半一起断，才有上面那一发。
- **`time_attrs == {"sleep"}` 判据本身是坏的**：`time.sleep` 在 `AttemptBudget` 里是字段默认值，
  不是调用。按调用与按引用拆成两个集合之后，那条断言才开始测它想测的东西。
- **计划那句落点被否证**（路线图写 `llm/toolcall.py`），处置见上面「落点裁决」；
  这与「按实际改断言」不同——改的是**落点**并留下偏离记录，不是把红灯改成绿灯。

### 5. 未验 / 在册（别读成已验）

- **零生产调用点**：`run_tool_attempt` 今天没有任何 `src/` 消费者（判据
  `grep -rn "run_tool_attempt" src/` → 只有 `tool_attempt.py` 自己与 `__all__`）。
  所以「工具级超时先于 `agent_total_budget_seconds=180` 触发」这句**只是模块级替身读数**，
  路线图验收那一发要在 `services/agent/` 接线的下一格才成立。
- **协作式超时抢不了线程**（口径 2）。**别把本格读成「工具挂起已被治好」**：一次真挂住的 RPC
  仍然要等它自己的传输超时，本格只保证它不会连带把整轮预算烧穿、且重试不再叠在挂起之上。
- **`ToolTimeoutError` 借的是模型那一族的 kind**：`FIRST_TOKEN_TIMEOUT` 从此在 `model_call` 账上
  同时表示「模型首字没来」与「工具墙钟到点」，分开靠 `model` 列的 `tool:` 前缀。若前缀在某处漏了，
  归因会串到模型头上（这也是 `test_the_bucket_and_the_ledger_both_use_the_prefixed_name`
  同时断桶与账、并反证裸名不出现的原因）。
- **未量交错**：`_note_failure` 在「一次真 NETWORK 失败 + 一次止损」上给出两笔同桶账，
  阈值 5 时会不会被一次抖动误开闸，**没量**（`tests/test_llm_breaker.py` 那族用例用的是模型目标名）。
- **真上游一档零覆盖**：真百炼网关挂起时工具级超时是否真先触发，属下一格之后的
  `*_server.py` 档（前置是四样齐的隔离栈，见 `rules/evaluation.md` 的对照表），本格不主张。
- **`TOOL_TIMED_OUT` 归因码尚未在场**，`docs/api.md` 与 `tests/test_generation_outcome.py`
  的字面量清单因此本格一字未动。
- **文档闭环欠账**（下一格或轮末一起补，按 `kb-round-closure` 的顺序）：`CLAUDE.md` 规矩 6 的文件清单
  要补 `llm/tool_attempt.py`；`.claude/rules/model-access.md` 那句「模型失败控制只有一个入口」的
  文件清单同样必须补它（不补就等于宣告新文件是第二个入口）；`.claude/rules/agent.md` 补执行段口径。
