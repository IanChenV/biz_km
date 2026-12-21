# P8 第二轮 · 阶段 2（2026-12-19 由 P8 第一轮 #23 的格 7 之后开册；**同日格 1 交付工具尝试段的失败控制、格 2 把它接进链路，路线图阶段 2 那句验收第一次落到替身级**）

> **指针（dated 2026-12-19）**
>
> - 上一轮台账：`docs/progress/p8-round1.md`（2026-12-17 开册，2026-12-19 交完 #23 的格 0~7，
>   路线图**阶段 1** 的三格齐；界面本体与 A~F 六组仍有未勾项，那一册还没到「整轮收口」的状态词）
> - 本轮主语：`resume/project-roadmap.md` 的**阶段 2**——格 1 与格 2 合起来是其中「每工具超时 + 重试 +
>   熔断」那一格（格 1 交信封，格 2 接线；路线图那一行的状态词在两格之后仍是**替身级**，见格 2 §5）；
>   格 3 是「MCP 最小真通路」那一格（只到进程级，见格 3 §5）；格 4 两节是「`audit_log` 读端 +
>   工具轨迹可见性」的**前两格**（闸与读端，**2026-12-20 回填**，见格 4 抬头）；
>   格 5-A 交该项的 HTTP 读端面（两枚只读端点 + 75 格替身级用例 + 文档与 rules 同步，2026-12-20），
>   格 5-B 交审计账的界面两面（八面里的第八面，同日）；格 6 交该项读端的**真 MySQL 一档**
>   （17 发 + `reads.py` 三处 docstring 回填，**零行为改动**，同日）——
>   **该项整项仍未收口**：真浏览器与真进程栈两档仍欠，且问答面至今没有通向轨迹页的入口
>   （格 6 不是 roadmap 6a，MCP 管理端是另一格）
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
  **这三处在格 2 全部兑现**，判据 `grep -n "tool_attempt" CLAUDE.md .claude/rules/model-access.md`
  → 规矩 6 那一行与索引表那一行各一枚、`model-access.md` 两枚。

---

## 格 2 · 把信封接进链路（2026-12-19，阶段 2 第 4 项的接线格；**路线图那句验收在这一格落到替身级**）

登记方：用户 2026-12-19 的指令「每工具超时 + 重试 + 熔断（复用既有 `llm/{classify,policy,breaker}` 单点，
不新建第二套机制）」，格 1 之后同一轮被中断，本格是续做。**改的是消费方不是信封**——
`llm/tool_attempt.py` 本格零改动（`git status` 里它不出现），接线落在五个位置。

### 0. 设计：三处「写歪不响」的形状，与两处刻意的落点偏离

**（1）第五道闸的判据不住 `reflow.py`**（第一处偏离，与格 1 那条「不在路线图点名的两个文件」同族）。
`reflow.run_one` 至此有五道拒执闸，次序仍是裁决不是巧合：**畸形 args → 未知工具 → 重复 → 额度 → 墙钟**。
第五道只在**派发之前**到点时记一笔 `dispatched=False` / `elapsed_ms=0`（与前四道同形），
而 `min(整轮硬截止, 起点 + 工具超时)` 这个合流点唯一住在 `llm/tool_attempt.py:AttemptBudget.deadline_of`。
在本层再写一遍 `min` 就有两处真值，而两处漂移的方向恰好是「工具级超时与整轮预算谁先咬人」变得不确定——
那正是本格要交付的那句话。**代价是一个名字的歧义**：额度闸不再是整条链的最后一道，
所以 `test_the_quota_gate_is_the_last_one` 改名成带 `at_the_call_site` 的限定式（见 §4）。

**（2）两条超时分支同码同话术，但 `dispatched` 相反**。派发前到点＝一次都没打出去（不计配额、不进熔断桶）；
重试环里到点＝真捶过上游（计配额）。模型收到的那句话逐字相同，因为对它而言两种都是「这次查询没结果」；
分岔只留在账上，因为运维要分的正是「我们白等了一次」与「我们压根没等」。

**（3）三枚码不许互顶（规矩 10）**。`tool_timed_out` → 调 `AGENT_TOOL_TIMEOUT_SECONDS`；
`tool_unavailable` → 查网关（未注册名 / 上游报错 / 熔断未放行 / 重试额度烧尽，四事同码，处置人是同一个）；
`steps_exhausted` → 调配额或步数。`tool_unavailable` 此前已经吞掉了「没及时返回」这一支，
本格做的是把它**分出来**——分错的代价不是报错而是看板说假话：「网关慢」与「轮次多」压成同一条曲线。

**（4）两枚重试旋钮来自两个不同的调用式**（不是疏忽，且按 AST 钉）。
读侧 `read_retry_policy_from_settings`（`_READ_MAX_ATTEMPTS = 1`）管图自己发出去的模型调用与
`kb_search` 内部那次检索 RPC；写侧 `retry_policy_from_settings`（`LLM_MAX_ATTEMPTS` 默认 3）管
「整个工具再跑一遍」那一层外环。合成一枚会让工具那一跳**一次都不重试**；
嵌套由此是「外环 3 × 内环 1」而不是 3×3——内环是读侧，本就 1 次。

**（5）同一件事在两层各挡一次，且是 `>=` 不是 `>`**（第二处偏离：路线图只点了 `core/config.py` 那一层）。
`core/config.py:_validate_agent_budget` 与 `AgentNodes.__post_init__` 各一条。两层都要，因为
`services/agent/**` 禁 import `kb.core.config`（层界闸），Settings 那道挡不住不走 HTTP 的装配点。
取 `>=` 的理由是 `deadline_of` 取 `min`：两者相等时恒落整轮那一支，于是这道新闸**一次都不触发**，
而 `.env` 读起来像它在保护请求——比「配大了」更难查，因为没有任何报错，只在真挂起时表现为
「等了 180 秒才降级」，与没配这道闸逐字相同（规矩 23 最怕的那一格）。

**（6）`attempt_budget()` 每次现造、不存字段**。`AgentNodes` 是 frozen + slots，`cached_property` 用不了，
而 `__post_init__` 里塞非字段属性要 `object.__setattr__` 绕开 frozen——等于在本层开一条「构造后可变」的口子。
现造的代价是一次 dataclass 构造，换来的是「工具用注入钟而退避睡真觉」那种半替身组合**结构上不可能**。

**（7）新枚降级码强制界面表态，而这条纪律只有用例在守**。
`tests/test_frontend_contract.py` 与 `tests/test_frontend_values_contract.py` 按**集合相等**对拍
`GenerationCode` 与前端的 `DEGRADED_CODES` / `DEGRADED_CODE_LABELS`，加一枚码必然两发红——这是设计，
它要求界面为「工具超时」与「工具不可用」分别表态，否则用户看到同一个标签而两个旋钮。
但**全仓没有任何文档命名过这个池子**（判据
`grep -rn "DEGRADED_CODE_LABELS" .claude/rules/ CLAUDE.md docs/api.md README.md` → 0）：
「加码必须改前端」这件事今天只住在那两发用例里。本格把它记下来，是为了下一位不必靠红灯才知道。

### 1. 交付清单

- **`src/kb/services/agent/reflow.py`**（现量 381 行）：`run_one` 的 `clock` 参折成
  `budget: AttemptBudget` + `hard_deadline`；新增 `PHRASE_TIMED_OUT`（进 `__all__`）；
  `_executed` 用 `run_tool_attempt` 包 `resolved.call`，并加一条 `ToolTimeoutError` 分支——
  它的两条既有 except（`ToolArgumentError` / `ToolExecutionError`）**一字未改**，这是格 1
  那条「拆壳交回原异常」的兑现处；`ModelCallError` 那支按 `exc.kind is None` 判「熔断未放行」，
  放行与否决定 `dispatched` 与 `elapsed_ms`。模块 docstring「四道闸」改「五道」并写下落点偏离。
- **`src/kb/services/agent/nodes.py`**（现量 717 行）：字段表新增 `tool_retry` / `tool_timeout_seconds`
  （`__post_init__` 各一条拒，含上面那个 `>=`）；新增 `attempt_budget()`；`tools()` 在循环**外**
  算一次 `budget` 与 `hard_deadline = state.deadline`；`_TOOL_CODES` 收下 `TOOL_TIMED_OUT`——
  理由是那句拒执话术说的就是「内部系统查询没有及时返回」，与超时逐字同义，
  把它排除在外会把一个挂掉的网关路由成 `no_relevant_sources`。
- **`src/kb/services/agent/assembly.py`**（现量 195 行）：`build_agent_nodes` 收两枚**关键字必填、无默认**
  的新参（给了默认就是在这里抄第二份出厂值，Settings 改默认后静默不跟）；规则 3 那句
  「本模块不构造 breaker」扩了射程——同一枚 `breaker` 现在也转给工具信封，所以**工具级熔断在生产里
  同样是惰性的**，接线交的是「桶键已备好」而不是「已生效」。
- **`src/kb/api/chat.py`**（现量 609 行）：`_AgentTurn` 收 `tool_timeout_seconds`；`_run_agent` 同时传
  `retry=read_retry_policy_from_settings(...)` 与 `tool_retry=retry_policy_from_settings(...)`，
  docstring 写明**为什么必须是两个调用式**（第 4 条口径的落点）。
- **`src/kb/core/config.py`**（现量 363 行）：新增 `agent_tool_timeout_seconds: float = 30.0`（`gt=0`）
  + `_validate_agent_budget` 的第二条跨字段闸。**30.0 是策略取值不是实测值**——本机没有一次真网关挂起的
  读数支持它，这一点写在字段注释里。
- **`src/kb/services/generation/outcome.py`**（现量 352 行）：`GenerationCode.TOOL_TIMED_OUT`，
  声明序紧跟 `tool_unavailable`（前端两枚名单按同一次序抄）。
- **`src/kb/services/agent/__init__.py`、`graph.py`**：措辞「四道闸」→ 摘掉枚数或改「五道」。
- **前端两枚**：`frontend/src/api/enums.ts` 的 `DEGRADED_CODES` 按声明序插入；
  `frontend/src/shared/labels.ts` 新增 `tool_timed_out: '工具查询超时'`，并带一句不与上一档合并的理由。
- **测试**：`def test_` 新增 **12** 处、摘掉 **2** 处（都是改名），净 **10 发新用例**；
  执行格 **+21**（10 与 21 是两个口径——parametrize 源表一行一格，不是互相对不上的数）。
  逐文件分解与两通对账在 §3；分布 `test_agent_nodes.py` +4 / `test_agent_reflow.py` +5（另 1 改名）/
  `test_api_agent.py` +1 / `test_agent_assembly.py` 改名 1 / `test_config.py`、`test_generation_outcome.py`
  只动表与字面量（`test_config.py` 无新 `def` 却贡献 +7 格，正是那两个口径分家的地方）。
  判据 `git diff HEAD -- tests/ | grep -c "^+def test_"`（现量 12）。
- 零迁移、零新依赖、**一枚新 `Settings` 字段**（⇒ 需要用户跑 `make env-example`，见 §5 第一格）。
- **文档四处**：`CLAUDE.md`（索引行「四道闸」→「五道闸」、现状段增本格、`仍在后面` 那枚 bullet 从
  「模块已交、接线未落」换成「模块与接线都落了，真上游那一档仍零覆盖」）、`.claude/rules/agent.md`
  （新增一节：五道次序、第五道的落点偏离、三码不互顶、**两档事实**那条）、`docs/api.md`
  （新码入列 + `steps_exhausted` 那句限定「墙钟不含工具级超时」+ **摘掉「十档」这个计数债**，
  改写成不写枚数的一族）、`resume/project-roadmap.md`（「四道闸」→「一整套拒执闸（闸数随轮次长，故不写枚数）」）。
- **文档处实际不止四处**：复扫「四道闸」又抓到两枚**同词族不同所指**与一处真过期，逐条判后处置不同
  （判据 `grep -rn "四道闸" CLAUDE.md .claude/rules docs README.md resume src/kb tests`）：
  `.claude/rules/agent.md` 那句「本轮不主张服务端结论：图的装配、消息转换、**四道闸**、审计…」
  **是本层口径**，改口成「那一族拒执闸（闸数随轮次长，格 2 起是五道，故不写枚数）」；
  `resume/project-diagnosis.md` 的 Tool Calling 那一格整句是「**工具侧无超时、无重试、无熔断**，
  唯一时间约束是节点间墙钟，真网关挂起吃满 `agent_total_budget_seconds=180`」——**这句话被本轮直接否证**，
  换成「现在有信封，但只到替身级 + 协作式 + 熔断惰性」三件一起说（弱点那一栏不能只写好消息）。
  **不动的两处**：`resume/technical-highlights.md` 与 `resume/project-analysis.md` 里的「四道闸」
  分别指**身份四道闸**（`gate.py` 那一族）与**前端四道读源码文本的对账闸**，与本层拒执闸无关，
  按词族扫会一起抓进来——**同族扫法在本仓第二次拿到「命中数不等于射程」的读数**
  （第一次是 A'-3f 的「P7 回调」词族）。`docs/progress.md` 历史轮索引那行「Agentic 一轮 · 四道闸」
  与已收口台账、`docs/archive/` 的快照同理不动：那是在描述某一轮当时的形状，追加式纪律。

### 2. 判据与现量（每条都跑过，跑在终树上）

- 三门：`make lint` → **All checks passed**；`make type` → **Success: no issues found in 207 source files**；
  `uv run ruff format --check`（本格点名的 13 份 src+tests）→ **13 files already formatted**。
  **范围要说清**：全仓那一通不是绿的（现量 **18 份**非分型，其中 **16 份本格一字未动**），
  而 `make fmt` 不在任何门禁里——所以「格式全绿」只对点名的那 13 份成立（格 1 那句同理，见 §4）。
- 八文件簇（含两枚界面契约）：`uv run pytest -q --no-cov tests/test_frontend_contract.py
  tests/test_frontend_values_contract.py tests/test_agent_reflow.py tests/test_agent_nodes.py
  tests/test_agent_assembly.py tests/test_api_agent.py tests/test_config.py
  tests/test_generation_outcome.py` → **308 passed**。
- 消费点唯一：`grep -rn "run_tool_attempt(" src/` → **1**（`services/agent/reflow.py` 的 `_executed`）；
  按裸名扫是 **5**（含定义、`__all__` 与两处散文）。**判据按调用式扫**——同 `password_length_issue` 那一课。
- 新码的落点十份：`grep -rln "TOOL_TIMED_OUT\|tool_timed_out" src tests docs/api.md frontend/src .claude/rules`
  → **10**（src 三、tests 三、`docs/api.md`、前端两、`rules/agent.md`）。
- 六发承重锚的逐格数字：
  - `test_the_wall_clock_refuses_before_the_tool_is_touched`：`codes == (TOOL_TIMED_OUT,)`、
    `dispatched is False`、`trace.elapsed_ms == 0`、**`tool.calls == []`**（工具一次都没进）。
  - `test_the_tool_deadline_bites_while_the_round_budget_still_has_room`：同码但 `dispatched is True`、
    `len(tool.calls) == 1`、`elapsed_ms == 30_000` 且 `< 180_000`——**路线图那句话在本层的形状**：
    整轮还剩 180s 而工具级 30s 先到。
  - `test_the_node_burns_the_tool_line_while_the_round_budget_still_has_room`：从 `nodes.tools(state)` 进，
    除上面那三位再加 `tool_calls_used == 1`、审计一行、`seconds[0] < 180.0`、
    `TOOL_UNAVAILABLE` **不在**码集里。它同时钉住 `hard_deadline` 取的是 `state.deadline`
    （写成 `self.budget_seconds` 在 `started_at` 非零时分叉，而非常驻 worker 的常态正是非零）。
  - `test_an_open_breaker_is_not_counted_as_a_call_we_made`：`TOOL_UNAVAILABLE` + `dispatched is False` +
    `elapsed_ms == 0` + `tool.calls == []`，并且**顺带读出桶真的开着**
    （`breaker.state(tool_target("kb_search"), ...) is BreakerState.OPEN`）——
    这是「桶键取自注册名」那条口径第一次在接线层被跑到，替身注入的 breaker。
  - `test_both_timeout_branches_hand_the_model_one_phrase`：两支话术逐字相等而
    `dispatched` 是 `(False, True)`——第 2 条口径的唯一锚。
  - `test_the_three_refusal_codes_point_at_three_different_knobs`：三枚码作为集合出现，两两不互顶。
- 变异复验**本格全部重跑过**（不是继承格 1 那批）：把 `attempt_budget()` 的
  `retry=self.tool_retry` 换成 `retry=self.retry`（甲）、把 `timeout_seconds=self.tool_timeout_seconds`
  换成 `self.budget_seconds`（乙），两枚各量三通——
  `tests/test_api_agent.py + tests/test_agent_reflow.py + tests/test_agent_assembly.py` 合跑
  **71 passed 零红**（盲区：18 + 45 + 8，正是「接线链中间那一环无人守」的现量），
  换成 `tests/test_agent_nodes.py + api_agent + reflow` 三通都是 **2 failed / 127 passed**（66 + 18 + 45），
  红的是本格新加那两发；乙那一发的红话逐字是 `assert 600.0 == 12.5`（值锚直接指名字段）。
  还原后同一组四通 **137 passed**（66 + 45 + 18 + 8，与 `--collect-only` 的逐档格数逐位对上）。
- 界面侧另有一通（**本册第一次跑**）：`make frontend-build` → vue-tsc 类型门 + `vite build` 绿，
  3274 modules transformed，`dist` JS 1,065.73 kB（gzip 342.63 kB）、CSS 11.97 kB（gzip 2.48 kB）。
  它证的是**类型与打包**，不含一次真浏览器动作（§5）。

### 3. 基线读数（补上格 1 §3 欠的那一通）

`uv run pytest --cov=src/kb --cov-report=term-missing -q`，**独占工作树**（跑前 lint/type 已绿，
跑中零 `src` 与 `tests` 改动；写台账只动 markdown，按规矩 24 不影响 `--cov=src/kb` 的行表）：

- **1 failed, 6513 passed, 30 skipped, 141 warnings in 200.20s**；`TOTAL 16926 stmts / 385 miss / 98%`。
- **唯一那一发红不是行为回归**：`tests/test_env_example.py::test_the_committed_template_matches_the_generator`
  ——成因恰是本格新增的那枚 `Settings` 字段，而模板对我禁写。单独量那一档：
  `uv run pytest tests/test_env_example.py -q --no-cov` → **1 failed / 42 passed**。
  先例在 `docs/progress.md` 的 P7 第二轮那一行（同一发、同一句「等的是用户跑 `make env-example`，
  不是待修代码」），所以本格按同形状提交并把它挂在 §5 第一格。
  **上面那三个数到此成为带日期的历史读数。** 用户 2026-12-19 跑 `make env-example` 后重跑同一通
  （`src/` 与 `tests/` 一字未动，独占工作树；这一通跨过午夜，秒数按规矩 24 不进结论）：
  **6514 passed, 0 failed, 30 skipped, 141 warnings in 176.98s**；`TOTAL 16926 stmts / 385 miss / 98%`。
  账恰好对得上：**passed +1、failed −1，其余四格（skipped / warnings / stmts / miss）逐字不动**——
  换一份 `.env.example` 只让那一发模板对拍翻绿，动不了 `--cov=src/kb` 的行表（比的是模板文本与生成器
  输出）。逐文件那一栏因此与上面完全同值，不再重抄。P7 第二轮索引格记的是同一形状
  （「用户跑完 `make env-example` 后同树复跑，`src/` 与 `tests/` 一字未动，等待到此结束」）。
  **本格交付基线以此为准**：6514 / 0 / 30 / 98%。
- 逐文件（本格改到的那几份，全在 `--cov=src/kb` 的表里）：`llm/tool_attempt.py` **100%**（52 语句零缺）、
  `services/agent/reflow.py` **100%**（91/0）、`services/agent/nodes.py` **100%**（192/0）、
  `services/agent/assembly.py` **100%**（21/0）、`services/agent/graph.py` **100%**（76/0）、
  `core/config.py` **100%**（136/0）、`services/generation/outcome.py` **100%**（77/0）；
  `api/chat.py` **98%**（143 语句缺 3）——那三格是 SSE 中继循环上的两条既有防御分支，
  **不落在本格任何一处 diff 上**（逐 hunk 比对过），行号按规矩 25 不写进活文档。
- **与格 1 那通对账**：格 1 是不带 `--cov` 的 **6493 passed**，本格模板前那一通 = 6513 passed +
  1 failed = 执行格 **6514**，差额 **+21**。
  **本格第一稿在此写的是「+21 = 新增 20 格 + 那一发红的」，两处都歪，按现量改口**：新格是 **21**
  不是 20；那一发红**不是新增格**，而是既有的 `test_env_example` 模板对拍从 passed 翻成 failed——
  它吃掉的是「执行格与通过格的差额」而非「执行格的增量」，所以 passed 只涨 20、执行格涨 21。
  21 格按逐文件 collect 对账（判据：`git show HEAD~1:<file>` 逐个落到 `tests/` 下的临时同名文件、
  两通各数 `--collect-only` 的 `::` 行，量完删干净并回查 `git status --porcelain`）：
  `test_agent_nodes.py` 58→66（**+8**，两发 parametrize 各 4 与 2 加两发单格）、
  `test_agent_reflow.py` 40→45（**+5**）、`test_api_agent.py` 17→18（**+1**）、
  `test_config.py` 80→87（**+7** 而不是第一稿写的 6：`_CONSTRAINED_PAIRS` +2、
  「应当合法」那张表 +1、`_AGENT_EDGES` +2、`_AGENT_VIOLATIONS` +2——四张表逐张数过才敢改这个数）；
  `test_agent_assembly.py` 8→8、`test_agent_graph.py` 31→31、`test_generation_outcome.py` 15→15、
  `test_mainline_lite.py` 8→8 各 **+0**（assembly 那一发是改名，`test_api_agent_mysql.py` 在两通里
  都被门控整档跳过、collect 到 0）。合计 **+21**，与差额逐格吻合。
  **第一稿为什么会写成 20**：手里只有「执行格 +21」与「新 `def` 10 发」两个数，而
  「20 = 21 − 1」读起来比「21 格 + 既有那发翻了色」更像一套账——于是把一件没发生的事（新增了一发红格）
  写成了对账项。它与 §4 其余各条同族但成因不同：**那些多是预判错，这一条是没查就顺手把一个减法
  当成解释**。承重的判据是逐文件 collect 表，不是「哪句读起来更成账」。
- 逐档格数另量（`--collect-only` 数 `::` 行，六档）：
  nodes 66 / reflow 45 / assembly 8 / api_agent 18 / config 87 / outcome 15 = **239**。
- **模板前那一棵树量了两通全库带 cov**：两通的 passed / failed / skipped / warnings / 覆盖率
  **逐字相同**（6513 / 1 / 30 / 141 / 98%），秒数 **207.48s 与 200.20s**。这是规矩 24 那句
  「秒数永远不是常数」的又一次现量，不是回归信号也不是改进。
  **今天其实共三通**（另加模板后那一通 6514 / 0 / 176.98s），而**「同一棵树」只对前两通成立**——
  模板后那一棵树换了 `.env.example` 一行，把这三个数的并列关系写成「今天所有通」就是假话，故此处点名到档。
- **warnings 141 只属于「带 `--cov` + 跑全库」这一口径**；格 1 那通不带 cov 是 86。
  跨命令比它就是比一套没定义的口径，两个数都不进结论。
- skip 的读法仍按规矩 24：30 是 `-rs` 摘要点名数，不是 `collected − passed` 推出来的。

### 4. 本格写下又被现量否证的句子

- **「两枚变异会把那次调用折成 `tool_unavailable`」是错的预判。** 现量红法是 `httpx.ConnectTimeout`
  **穿出** `_executed`：`_propagate` 在有 `__cause__` 时裸重抛 cause，而 `_executed` 那四枚 except
  不含 httpx 系，红落在 `_FakeTool.run` 那个 `raise` 上、连第一条断言都到不了。
  生产侧到不了这个形状（三枚工具都过 `services/agent/tools/upstream.py:call_upstream`，
  非本族异常一律翻成 502 一族的 `ToolExecutionError`，那一支才折成 `tool_unavailable`）。
  **「会折码」与「会穿出」对同一枚变异同时成立，只是档位不同**——写成任一句都是另一种静默，
  所以两句一起进 `rules/agent.md`。
- **「三档合跑 71 passed」与「三档合跑 127 passed」看起来矛盾，实际是两个集合。** 我一开始把它读成
  同一通的两个数并怀疑其中一个是假的；现量拆开：71 = api_agent 18 + reflow 45 + assembly 8（**盲区那一通**），
  127 = nodes 66 + api_agent 18 + reflow 45（**有锚那一通**，另加 assembly 是 2 failed / 135 passed）。
  **合跑不点名文件集合就是在比两套没定义的口径**——这条与 warnings 那课同形，本格的每条数都点名集合。
- **「`ruff format --check` 全绿」在本册两格里都只指各自点名的文件集**，而这句话读起来像全仓事实。
  本格补了范围那半句并量了全仓：18 份非分型、16 份本格未动。**据此没有顺手跑 `make fmt`**——
  它会把 16 份无关文件卷进同一提交，并按规矩 24 让整张 coverage 行表错位、凭空造出一笔回归。
- **`tool_attempt.py` 的行数**：格 1 记「现量 210 行」，本格 `git show HEAD:src/kb/llm/tool_attempt.py | wc -l`
  → **211**，而该文件在本格 `git status` 里根本不出现（= HEAD 就是 211）。所以那不是本格改坏的，
  是**格 1 自己 commit 时就差一位**。按「自指计数不追平」的口径**不改格 1 那句话**，
  只在这里记今天的数与判据；要改的人改的是判据不是数。
- **本格自己写下的对账算式错了**：§3「与格 1 那通对账」第一稿是「+21 = 新增 20 格 + 那一发红的」，
  现量按逐文件 collect 是**新增 21 格**，而那一发红**是既有格翻了色、不是新增格**。
  两句都在册于 §3 并带判据，这里只点名它进本节的理由：**它是本册唯一一处「数是自己凑出来的」而非「数没量」**——
  差一格、且顶替的方向是让一件没发生的事（多出一发新红）读起来像账。
- **额度闸的名字当场假了**：`test_the_quota_gate_is_the_last_one` 在加完第五道之后不再成立——
  它在**调用点**仍是最后一道，但整条链上后面还有一道。处置是**改名加限定**而不是删掉那发
  （它守的是「额度闸不许挪到第一位」，那个理由一字未变）。
- **`docs/api.md` 那句「十档」是枚数债，本格摘掉**：它随每一次加码静默变旧，而那一族没有任何闸读枚数
  （契约闸读的是**集合相等**）。改成不写枚数的一族 + 逐码理由，同规矩 25 对 `CLAUDE.md` 的那条纪律。
- **一条容易被读成判据的选择，先写清楚**：前端两枚名单里新码插在 `tool_unavailable` 之后，
  按的是后端**声明序**——但闸只判集合相等，插哪都不红。这是可读性决定，不是锚，别在下轮把它补成断言。

### 5. 未验 / 在册（别读成已验）

- **模板那一发用户动作已于当日兑现**（2026-12-19 用户跑 `make env-example`，`.env*` 对我禁写）：
  `git diff` 只有 `+AGENT_TOOL_TIMEOUT_SECONDS=30.0` 一行，`uv run pytest tests/test_env_example.py -q --no-cov`
  → **43 passed**；同树重跑全库带 cov → **6514 passed / 0 failed / 30 skipped / 141 warnings / 98%**
  （读数在 §3 末，那才是本格交付基线）。**门禁这一档到此没有已知红。**
- **真上游一档零覆盖**：`tests/test_agent_flow_server.py` 那六发在四样齐备的隔离栈上跑过，
  但**不含挂起的工具**——所以「工具级超时先于 `agent_total_budget_seconds` 咬人」在真百炼 + 真网关上
  从未真触发过一次。本格的验收只到替身级（路线图阶段 2 那一行的状态词因此仍是「替身级」不是「真跑」）。
- **协作式超时抢不动真挂起的线程**（格 1 那条原样留着，**接线没有改变它**）：判据只落在尝试边界上，
  一次真挂住的 RPC 仍由它自己的传输超时兜。别把本格读成「工具挂起已治好」。
- **工具级熔断在生产里是惰性的**：全仓唯一真 breaker 构造点在 `processes/worker.py`（常驻），
  问答通路每请求新建一张图且不传 breaker。本格交的是超时与重试 + 已备好的桶键。
- **`FIRST_TOKEN_TIMEOUT` 一 kind 两义**（模型首字没来 / 工具墙钟到点），分开只靠 `model` 列的
  `tool:` 前缀；前缀若在某处漏了，归因会串到模型头上。未量交错那一格（阈值 5 时一次抖动会不会误开闸）
  继承格 1 的在册状态，本格未动。
- **界面只到替身级**：契约两发红、`make frontend-build` 绿，两者都不含一次真浏览器动作；
  而 `make frontend-build` 仍不在 `make test` 里、也没有 CI。
- **`resume/project-diagnosis.md` 另有两格今假、本格不修**（登记不顺手改）：Agent 架构那一格的
  「零生产接线」与「**没有任何真环境档碰过这张图**」自 P8 第一轮格 6-A / 6-B 起就是假话（图已进 HTTP，
  且四样齐隔离栈上六发真跑过），测试那一格的「6315 发」是 2026-12-18 的数。**不改的理由不是漏**：
  那张表的每一行还挂着一个分数，换事实不换分数是半改，而重打分是整个 `resume/` 的一份活，不属本格射程。
- **限流与口令复杂度仍零机制**、**名册缺改写与删除通路**、**`feedback` 表零写者**——不在本格射程，
  逐条在册于 `CLAUDE.md`。

## 格 3 · MCP 最小真通路：一条真 stdio 会话与它的第一组真往返读数（2026-12-20，阶段 2 第 5 项；**路线图那句「连一个真 stdio server，把转换层跑在真往返上」在这一格第一次有读数**）

### 0. 设计：这一格补的是证据不是能力，以及五处「更简单的写法」各坏在哪

**登记方**：`resume/project-roadmap.md` 阶段 2 第 5 项原文「MCP 最小真通路：连一个真 stdio server，
把转换层跑在真往返上」（排序表那一行给的收益是「让『MCP』从半件变成一件」）。用户 2026-12-19 点名。

**它补的不是新能力，是否证一句话**：`services/agent/mcp.py` 与新建的 `services/mcp/stdio.py` 两份模块头
一直写着「未连任何真 server」——2026-12-10 那四条硬规矩的**全部形状证据出自一份内存假 session**。
于是「转换层的契约对不对得上真包」在本仓是零读数，而 `resume/` 四格据此把 MCP 判成半件。

**为什么单独成 `services/mcp/` 一包**（三条理由的原文住 `src/kb/services/mcp/__init__.py` 的模块头）：
① 分工——`agent/mcp.py` 管「远端说的是什么」（全名 allowlist、`{server}_{}` 前缀、注册期闸、去毒限量），
本包管「怎么真的连上」（子进程、`initialize` 握手、`tools/list`、协程调用的同步封套、生命周期与超时）；
② 层界闸 `tests/test_agent_layering.py` 的放行名单**刻意不含** `langchain_mcp_adapters`（④ 的裁定），
并拿它当「不在名单里的第三方」的探针——把真包 import 塞进 agent 层要么改那份名单、要么让 agent 层
同时持有「契约」与「传输」两件事，而前者被特意拆开的理由是「桥吃的是已归一化的发现清单」；
③ 不住 `llm/`：MCP server 不是模型通路，它的失败已由 `llm/tool_attempt.py` 在工具那一跳统一记账，
本层再造一套重试/熔断就是规矩 6 要挡的第二入口。**本层只交两样东西**：一条活会话，
以及「到点没回」这一事实。

**五处「更简单的写法」各坏在哪**（每条要么有真读数、要么有一次变异，量具点名在 §1 与 §2）：

1. **同步封套不能写成 `asyncio.run`，也不能借调用方的循环。** 转换出的对象是只有协程实现的
   `StructuredTool`（真读数：`.invoke()` → `NotImplementedError: StructuredTool does not support
   sync invocation.`），而它的会话**绑死在建它的那个循环上**。每次 `asyncio.run` 等于每发重起一个
   子进程加一次握手，且调用方已在循环里时当场炸；借调用方的循环也不行——agent 的节点是同步链路，
   `api/chat.py` 跑在流式线程里。落地形状是**一条自有事件循环的守护线程**停在
   `async with create_session(...)` 内部等放行事件，调用经 `run_coroutine_threadsafe` 投进去。
   会话因此在一次生命周期内**复用**：真读数两发之后远端自己回 `call #2`。
2. **两个放行信号不可合一。** `_handed`＝「握手**有结论**了」（成功或失败都置位，放行 `__enter__`），
   `_finished`＝「常驻任务**真退出了**」（`finally` 置位，`close()` 等它才意味着子进程拆完）。
   合成一个是**必然超时**，本模块第一稿正是那个形状，症状是 `__enter__` 报「未在 20s 内完成握手」
   而远端 0.3s 就答完了。变异 D 拿到 **1 error / 21.53s**——红法本身就是那句话的证据（§2 末表）。
3. **异常不许长成 `BaseExceptionGroup`。** `create_session` 内部是 anyio task group，异常若**穿出**
   那层 `async with` 会被包成组（真读数：裸 `await` 那一发拿到
   `ExceptionGroup: unhandled errors in a TaskGroup (1 sub-exception)`，底下才是
   `_MCPToolExecutionError`）。后果落在 `services/agent/tools/upstream.py:call_upstream` 记的
   `cause`：运维看到「有一组错」而不是「哪个错」，而这一族的处置人是「去查那个 server」。
   处置是每一跳都在 `async with` **之内**跑完，再加 `_unwrap_group` **只拆单支**——多支保留，
   因为「两组错」与「一个错」不是一个事实（规矩 10）。
4. **到点没回要说得出代价。** `future.result(timeout)` 到点抛的是**等待方**的超时，投进去的协程
   **不会被取消**（与格 1 那条「协作式超时抢不动真挂起的线程」同族，区别只是这一跳挂的是
   **别人的 stdio 管道**）。超时后请求与响应的配对已不可信（远端仍可能把上一发回给下一发，
   而那种答案在账上是**成功**），所以本会话被标成**滞留**、后续调用直接 `McpStaleSessionError`，
   而不是继续等一次大概率的错配。
5. **`call_timeout` 的默认值必须大于格 2 那枚 `agent_tool_timeout_seconds`（30.0）。**
   一次工具烧穿预算时要先咬人的是 `llm/tool_attempt.py` 那一跳——**只有它发得出 `tool_timed_out`
   这个归因码**；本层是兜底（远端真挂住时不让会话线程永远占着），到点折进 `tool_unavailable`，
   处置人从「调预算」变成「查那个 server」。把默认值调到 30 以下就会偷走归因码，
   所以它有一条**值锚**（两枚 `DEFAULT_*` 常量 + 一条与 Settings 默认值的不等式）而不只写这句话。

**内容块 → `str` 的规则也住在这一层，且必须住在这一层**：`agent/mcp.py` 只声明「非 `str` 的返回当场
报错」，而「远端回了一张图」这句话的成因（块类型）是传输层的职责。规则是——**只收 `type == "text"`
的块并用换行拼接；出现任何非文本块整条拒**。不「跳过非文本、只留文本」：那会把「工具给了图」洗成
「工具给了半句话」，而模型的预算按半句话算。同族另一格：**多块是拼接不是取首块**——只取首块的写法
在测试里读起来完全正常（两块都在库里躺着，只是模型看到一块），且它与「远端只回了一块」在账上同形。

**三档措辞先钉住**，免得这份档被读成它没有证明的东西（原文在 `tests/test_mcp_stdio.py` 模块头）：
① 它是**默认门禁档**，不要 `RUN_INTEGRATION`、不要容器、不要凭据——判据是「起的是本机子进程」而不是
「起的是外部服务」，把它门控起来等于让这条通路重新变成没人跑的绿；代价是 `make test` 多约 22s（现量）。
② 它**只到进程级**：对手件是我们自己写的 server，所以这里证的是「传输层与转换层的契约对得上」，
**不是**「某个真实第三方 MCP server 能接」。③ 断言**只钉结构**（抛不抛、哪个码、`detail` 的键与值），
**不钉秒数**——超时用例把上限调到亚秒级再断「到点没回」这件事**成立**，而不是断它花了多久。
**还有一条档位划分的限制**：本档不跑图、不跑 HTTP，所以「agent 的一次问答里连了几次 MCP」
这条口径仍只有代码形状、没有读数——它属于 MCP 的 HTTP 接线那一格（§5）。

### 1. 交付清单

- **新建 `src/kb/services/mcp/__init__.py`（现量 43 行）**：包层口径（三条分工理由）+ 九个对外名字
  的再导出。**真包 import 只住在这一族的函数体与 `TYPE_CHECKING` 里**，不在 `__init__`。
- **新建 `src/kb/services/mcp/stdio.py`（现量 562 行）**：`StdioServer`（构造期挡三件事——`args`
  给裸串会被逐字符拆成参数序列、`command` 去空后非空、`server` 按标识符形状挡，因为它会拼进
  **模型看见的全名前缀**，是配置事实不是展示名）；`McpStdioSession`（**构造无副作用、`__enter__`
  才起进程**）；`mcp_stdio_session` 上下文管理器；两枚默认超时常量（20.0 / 60.0）；`_brief`
  （折行 + 截 160 字符——远端自己写的那句话不该撑爆日志，也不该带出正文或凭据）；`_unwrap_group`；
  `_blocks_to_text`。
- **异常族一枚基类三枚子类**：`McpTransportError(ToolExecutionError)` ← `McpStaleSessionError` /
  `McpSessionClosedError` / `McpUnsupportedContentError`。基类挂在 `ToolExecutionError` 下是为了走
  既有分派（桥上折 `tool_unavailable`），三枚子类的分界是**处置人不同**：滞留与传输找那个 server，
  「会话已关闭」与「没发现就调」找我方那一行 `with` 的作用域。**这条分界有一处工具层的连带**：
  子类会顶掉 `pytest.raises(McpTransportError)` 的区分力，所以本档的断言一律先看 `detail["stage"]`
  （`initialize` / `tools/list` / `tools/call` / `closed` / `not_discovered`）。
- **新建 `tests/mcp_demo_child.py`（现量 154 行）**：真 `FastMCP` stdio 进程，**13 枚工具各自为一格
  形状而存在**——`echo_text`（正文回显，证头部行在前远端在后）、`ping`（零参数）、`boom`（远端 raise）、
  `picture`（返回 image 块）、`two_lines`（两块文本）、`blank`（跑通但什么都没回）、
  `takes_runtime`（远端有个占注入槽的参数名）、`list_arg`（数组参数）、`whoAreYou`（驼峰**工具名**）、
  `profile`（驼峰**参数名** `userId`）、`count`（远端自己数被调次数）、`self_pid`（证进程分离，
  并写 pidfile）、`slow`（挂过超时）。两枚环境变量开关：`MCP_DEMO_STDERR_NOISE`、`MCP_DEMO_PIDFILE`。
- **新建 `tests/test_mcp_stdio.py`（现量 634 行）**：34 个 `def` / **38 格** collect（一枚 parametrize
  五值），六段：通路本身 / 交给桥的那一半 / 注册期三闸在真 schema 上 / 默认全拒与 unused /
  超时与配置形状 / 只有直接调用才走到的零件（本档唯一的非往返格）。夹具 `session` **先 `discover()`
  再交出去**不是保险丝，是本层口径：句柄只从一次真 `tools/list` 长出来。
- **`pyproject.toml` + `uv.lock`**：`mcp>=1.30,<2.0` 进**主依赖**。此前它只是
  `langchain-mcp-adapters`（自身要 `>=1.24,<2.0`）的传递依赖。列它不为锁版本，是为了让
  「这批读数读的是 SDK 的哪一族行为」有出处：**1.30.0**（FastMCP 的 `outputSchema` 校验、
  `tools/list` 的 schema 形状、适配包交回的内容块键集都属换大版本就会变的形状）。
  下界取**实测版本**而不是 adapters 的下界——没量过的版本不该被我们的声明说成「支持」。
  **位置选主依赖而不是 dev 组，与本轮计划里那句「按事实应进 dev 组」相反**：现量事实是 `src/` 只在
  `TYPE_CHECKING` 里 import `mcp`（判据 `grep -rn "^from mcp\|^import mcp" src/ --include="*.py"`
  → 只有 stdio 那份的两枚类型期 import），运行期真 import 只在夹具；但 `langchain-mcp-adapters`
  已在主依赖且它的转换函数在本层**运行期**调用，把同一条通路的两个包分进两组会造出
  「一半在生产一半在 dev」的新常态。**这是一次显式选择**，改回 dev 的人要先回答那一句。
- **零迁移、零新 `Settings` 字段、零新对外端点**：两枚超时住**模块常量**（同
  `rules/evaluation.md` 定案 9 的理由——进 Settings 就等于让这条通路读「跑它的那台机器」的值），
  所以本格**不触发** `make env-example` 与 `tests/test_api_docs.py` 两处连带。
- **`src/` 侧零生产调用方**：判据 `grep -rn "services\.mcp" src/ --include="*.py"` → **0 命中**，
  全仓唯一读者是 `tests/test_mcp_stdio.py`。本格交的是**通路 + 读数**，「谁在装配时连、连几次、
  怎么配」是下一格（HTTP 接线），管理端落点是任务 #11。
- **文档七处**：本台账格 3、`docs/progress.md` 索引行、`CLAUDE.md`（索引表那行加 `src/kb/services/mcp/`、
  现状段增本格、`仍在后面` 增一枚 MCP 的射程 bullet）、`.claude/rules/agent.md`（`paths:` 扩到
  `src/kb/services/mcp/**`；「未连真 server」改口；「吞参数」按真读数收窄；新增 stdio 层的口径一节）、
  `.claude/rules/evaluation.md`（夹具程序不得占用 `*_server.py` 那条命名判据）、
  `src/kb/services/agent/mcp.py` 模块头那句过期记录、`tests/test_agent_layering.py` 那句
  「真包 import 因此住在 P6 的装配点」（HEAD 现量：`git grep langchain_mcp_adapters HEAD -- src`
  → **0 命中**，所以那句此前是**在册而未落**，今天才第一次成立且落点不是 P6 那个文件）。

### 2. 判据与现量（每条都跑过，跑在终树上）

- 三门：`uv run ruff check src/kb/services/mcp tests/test_mcp_stdio.py tests/mcp_demo_child.py`
  → **All checks passed**；`uv run mypy` → **Success: no issues found in 210 source files**；
  `uv run ruff format --check`（点名本格那 4 份）→ **4 files already formatted**。
  **mypy 那个数有一条不能凑的账**：格 2 那通是 207，本通 210，而 `find src -name "*.py" | wc -l`
  现量 **209**、`git ls-tree -r --name-only HEAD src | grep -c "\.py$"` 现量 **207**（本格新增 2 份）。
  **209 与 210 那位差没查成因**，按规矩 24 记成口径注记：别把「207 → 210」读成「本格加了 3 份文件」。
- 本档单跑：`uv run pytest tests/test_mcp_stdio.py -q --no-cov` → **38 passed in 22.16s**。
  这个秒数按规矩 24 **不进结论**，但它同时是「本档给 `make test` 加了大约 22s」的现量——
  一条真往返档的真实代价，写在这是为了下轮不必重新量。
- **13 枚工具的全集写成 `DEMO_TOOLS` 一个集合**而不是散在各处：新增一枚就必须在这里改一次，
  于是「夹具漂了而断言还说没漂」那一族会变成当场红（判据 `test_the_handshake_runs_against_a_real_child_process`
  的集合相等断言）。
- 真读数逐格（每条点名它**否证哪一种写法**，完整断言在函数名下）：
  - **握手 0.294s**（本机，13 枚工具 + `initialize` 一对往返）。`DEFAULT_OPEN_TIMEOUT_SECONDS = 20.0`
    **不是这个数的量级外推**：大头是**对方进程的冷启动**，换 Python 发行版、换打包产物、首次 import
    走磁盘都会推到秒级；取 20s 是给「别人机器上慢」留量，不是给「远端可以慢慢起」开口。
  - `test_the_session_is_reused_across_calls` → `call #1` / `call #2`（远端自己数的）。
    这条否证的是「同步封套其实每次 `asyncio.run`」那种写法。
  - `test_the_handshake_runs_against_a_real_child_process` → `self_pid` ≠ `os.getpid()` **且等于
    夹具自己写的 pidfile**。本仓第一条「工具真的跑在另一个进程里」的证据（假 session 时代它不可证伪）。
  - `test_closing_the_session_reaps_the_child_process` → `close()` 后 `os.kill(pid, 0)` 抛
    `ProcessLookupError`（3s 轮询）。本档唯一一条**不许静默**的读数：留一个活子进程不会让任何断言变红，
    只会在长跑进程里堆管道与僵尸。实现侧对「关不干净」是落 warning 而**不抛**（teardown 抛会把一次
    已经算完的结论变成失败），所以这条读的是**结果**不是日志。
  - `test_the_raw_return_is_a_list_of_plain_dict_blocks` → `await .ainvoke({...})` 交回的是
    **已拆包**的 `list[dict]`，每块含 `type`/`text` 且**另有一枚我方不转发的键**（`id`）；
    `response_format` 确实是 `content_and_artifact`。这条是**删掉一个拆包件的依据**（§4 第一格）。
    键集只断「含 type/text 且另有未转发键」，**不钉死上游那三枚**——那是版本行为不是契约。
  - `test_the_forwarded_schema_is_the_remote_one` → `parameters["query"]` 里躺着 FastMCP 自造的
    `title: "Query"`。**反向断言（`title` 在场）比正向更有牙**：它一旦消失说明有人在传输层提前删键，
    而桥的 `ToolSpec` 键白名单从此不再被真往返测到（两处各改一半 = 「远端多一个键，两侧都以为对方挡了」）。
  - `_convert` 的两个参数**都是显式写出的，但理由不同**：`handle_tool_errors=False` 反默认
    （真读数：留 `True` 时一次 `isError=True` 会变成一段写着错误话术的**正常文本**，`ok=True`、
    零降级码、熔断不记）；`tool_name_prefix=False` 与默认同值，钉它是因为那个默认值属于上游——
    真读数两枚：传 `False` 时 `.name` 逐字等于远端名（驼峰 `whoAreYou` 也原样），传 `True` 时同一枚
    工具长成 `demo_whoAreYou`，**而那恰好是桥的全名形状**，于是「绕过桥却长着桥的名字」成了一个
    上游改一次默认值就能造出来的现场（全名 allowlist、保留名闸、去毒限量一概没跑）。
  - `test_the_injected_runtime_slot_really_swallows_the_argument` → 显式把 `runtime` 一起交下去，
    远端报回 `runtime Field required`：**名字被吞是真的，但不是静默**（`call_tool(runtime=<InjectedToolArg>,
    **arguments)` 把这个名字占成了自己的注入槽）。所以桥那句「吞参数」在真 server 上要按两档说——
    它响回来，只是响成一句「模型少填了必填项」，把排查指向模型而不是我们这行转换。
  - 注册期三闸在真 schema 上各咬一次，且**故意分三枚工具**：`demo_takes_runtime`（保留名）、
    `demo_whoAreYou`（驼峰工具名过不了 `NAME_PATTERN`）、`demo_profile`（驼峰**参数名** `userId`
    撞身份闸的词根 + 后缀）。合在一枚工具上红的时候看不出是哪道闸咬的——这是本档的一条**夹具设计判据**。
  - `test_the_default_gate_denies_everything_the_allowlist_does_not_name` → 空 allowlist ⇒ `tools == ()`
    且 `denied` 恰是 13 枚全名；`test_an_allowlist_entry_written_as_a_bare_name_is_reported_as_unused`
    → 写裸名 `echo_text` 接不上，且 `unused == ("echo_text",)`——`unused` 是整条配置链上唯一会说出
    「你写的那行没生效」的地方，漏了它一次漏配在界面上读起来像「这个工具就是不好用」。
  - `test_an_empty_return_is_reported_as_unavailable` → 跑通了但什么都没回 ⇒ `ok is False` +
    `codes == (tool_unavailable,)`，不是一条满血的空答案。
  - `test_a_non_text_block_is_refused_without_leaking_its_payload` → `detail["block"] == "image"`，
    且**两条 `not in` 断言钉住 base64 不在报错与 `detail` 的 repr 里**——适配包把图块转成
    `{"type": "image", "base64": ..., "mime_type": ...}`，那串会随 `AppError.detail` 进日志。
  - `test_a_missing_executable_is_a_transport_error_not_a_wait` → 配错路径**当场**失败（断 `< 5.0s`）
    且 `detail["cause"] == "FileNotFoundError"`。分不开这两件事的写法，症状是「配错一个路径之后每个
    请求都先站 20 秒」，而运维读到的是「MCP 慢」，处置人从「改配置」变成「查网络」。
  - `test_a_tool_that_overstays_marks_the_session_stalled` → 第一发是超时（`stage == "tools/call"`、
    `timeout_seconds ≈ 0.3`），第二发**直接** `McpStaleSessionError` 且 `stalled_tool == "slow"`。
    `stage` 先判是因为 `McpSessionClosedError` 也是 `McpTransportError` 的子类——只断
    `timeout_seconds` 会让「没发现就调」顶替成一次看似成立的超时（**这是本档写「码之间不许互顶」的
    第一次自咬**，判据同规矩 10）。
  - `test_the_two_default_timeouts_keep_the_attribution_order` → 两枚默认值 + Settings 那枚的**次序**：
    把 `DEFAULT_CALL_TIMEOUT_SECONDS` 从 60 改成 10 的写法在这一发当场红。
  - `test_an_unchecked_timeout_is_refused_before_the_process_starts` 五值（`0 / -1 / "20" / None / True`）
    → 放行 `0` 或负数的形状是「每一次调用都立刻超时」，读起来像远端在挂；放行字符串的形状是
    `future.result(timeout="20")` 抛裸 `TypeError`，且发生在一场**已经开好的会话中间**。
- **四发变异**（每枚各跑一次；锚点计数先判 `== 1`，跑完还原并核对与备份逐字相同）：

  | 变异 | 改动 | 量具（单发） | 红法 |
  |---|---|---|---|
  | A | `handle_tool_errors=False` → `True` | `test_a_server_side_exception_raises_instead_of_becoming_content` | 1 failed |
  | B | 非文本块改成「跳过而不是整条拒」（插一枚 `continue`） | `test_a_non_text_block_is_refused_without_leaking_its_payload` | 1 failed |
  | C | 超时后不标滞留（删 `self._stalled = tool or stage`） | `test_a_tool_that_overstays_marks_the_session_stalled` | 1 failed |
  | D | 两个放行信号合一（`_handed.set()` 挪到 `await _wake.wait()` **之后**） | `test_the_handshake_runs_against_a_real_child_process` | **1 error / 21.53s** |

  **D 的红法比 A/B/C 更值钱**：它不是断言不过，是**夹具就进不去**（`__enter__` 等满握手上限）——
  「两信号合一 ⇒ 必然超时」这句话由此不是推论而是读数。
  **锚点唯一性现量一次**：`handle_tool_errors=False` 在 `stdio.py` 出现**两次**（docstring 与代码各一），
  第一版脚本按裸名替换被 `count == 1` 的自检当场拦住；换成带换行与缩进的锚点才成立。
  与格 2 那条同族：**变异锚点要带上下文，否则它量的是文档里那句话而不是代码**。
- **覆盖缺口两格是刻意不补**：`stdio.py` 那 2 格是 `close()` 末尾的两条 warning 分支
  （`mcp_session_task_stuck`、`mcp_session_thread_alive`——常驻任务取消后仍不退、join 后线程仍活）。
  要命中它们得伪造本层自己的同步原语（自己造的 `Event`/`Thread` 假装不退），那是在测提线木偶
  而不是测通路。按规矩 10/24 写成**未验项**（§5），不写成「已覆盖 99% 所以关干净了」。

### 3. 基线读数

两通各跑一次、**独占工作树**（跑前 lint/type 已绿，两通之间零 `src` 与 `tests` 改动；
台账与 rules 的回填在两通**都跑完之后**才开始）：

- **不带 `--cov`**：`uv run pytest -q` → **6552 passed, 30 skipped, 86 warnings in 167.74s**。
- **带 `--cov`**：`uv run pytest -q --cov=src/kb --cov-report=term` →
  **6552 passed, 30 skipped, 141 warnings in 202.29s**；`TOTAL 17133 stmts / 387 miss / 98%`。
- 逐文件（本格改到的那三份，全在表里）：`services/mcp/stdio.py` **205 语句 / 2 缺 / 99%**
  （缺的就是 §2 末那两条 warning 分支）、`services/mcp/__init__.py` **2 / 0 / 100%**、
  `services/agent/mcp.py` **111 / 0 / 100%**（桥那份此前也是 100%，本档没有把它降下来）。
- **与格 2 交付基线对账（两个口径都精确对上，这是本格最干净的一笔账）**：
  passed **6514 → 6552 = +38**，恰等于本档 collect 格数（判据
  `uv run pytest tests/test_mcp_stdio.py --collect-only -q --no-cov` → `38 tests collected`）；
  stmts **16926 → 17133 = +207**，恰等于新建那两份模块的语句数之和（205 + 2）；
  miss **385 → 387 = +2**，恰等于 `stdio.py` 那两条未补的 warning 分支。
  **没有任何既有用例翻色**——本格是纯新增档，与格 2 那通「passed 只涨 20 而执行格涨 21
  （一发既有模板对拍翻了色）」是两种账，别把两个差额读成一回事。
- **一条必须点名的测量事故**（规矩 24 的「改动落在测量中途会伪造出一笔回归」在本格真发生一次）：
  本档**中途**曾量到 `TOTAL 17133 / 403 miss`，而终树是 **387**。差额 16 格**不是回归**，是那次测量
  落在「最后 8 发零件用例尚未写下」的树上——那 8 发直接调用 `_blocks_to_text` / `_unwrap_group` /
  `connection()` / 两次 `close()`，把一批既有防御分支第一次跑到了。**403 因此是一个中间读数，
  不是交付读数**，本格交付数以 **387** 为准；写在这里是因为「覆盖率凭空少了 16 格」是这一族
  最容易被当成真回归去追的形状。
- warnings **86 与 141 是两个口径**（不带 cov vs 带 cov，同一棵树），与格 2 那两通同形，跨命令比它
  就是比一套没定义的口径，两个数都不进结论。
- skipped 仍是 **30**：本档**不进** `*_server.py` 门控（§0 末），所以它出现在 passed 里而不是
  skipped 里——这是本仓第一条**跑在默认门禁里的真往返 MCP 档**。读法照规矩 24：30 是 `-rs` 摘要点名数。

### 4. 本格写下又被现量否证的句子

- **「`invoke_raw` 要拆 `content_and_artifact` 的二元组」是我先写下、再被读数删掉的。**
  本模块第一稿有一个 `_content_of` 拆包件，它的 docstring 声称「不拆就是每一次成功调用都被报成
  本通路不认的内容块」——**那句是假的**：现量 `response_format` 确实是 `content_and_artifact`，
  但 `await .ainvoke()` 交回的是**已经拆过**的内容块列表（langchain 的 `BaseTool.ainvoke` 对这一格式
  取 `response[0]`），artifact 在进本层之前就脱手了。那个件**永远不命中**，故删，并把依据留在
  `invoke_raw` 的 docstring 里。**连带一条有损**：「本通路只走文本」目前是**上游做的**，
  不是我们写的分支——因此它也没有闸。哪天换成 `.coroutine` 直调，artifact 会第一次出现在眼前，
  那时「要不要交给模型」是一格要显式裁决的事，不是顺手加的透传。
- **「两个放行信号可以合成一个 `threading.Event`」是本模块第一稿的形状**，被一次真握手否证
  （远端 0.3s 答完而 `__enter__` 报 20s 没握手）。它后来既是注释也是变异 D 的靶子。
- **我在同一轮里第二次写下假读数**：`_await` 的 docstring 第一稿写着「M5 变异证明 awaitable 会红」
  ——**那发变异从未跑过**。自查后删掉，改为读 **CPython 3.13.3 源码**得到的机制事实
  （`asyncio.tasks.run_coroutine_threadsafe` 第一句就是 `if not coroutines.iscoroutine(coro):
  raise TypeError`），并明写「违约形状未实测」。这条与本册格 2 那条「数是自己凑出来的」同族但更坏：
  格 2 是算式凑的，本格是**把一次没做的测量写成做过的**。**它的成因是同一条**——手上只有一个
  「应该会长什么样」的直觉，没有读数就下笔。
- **「`tests/mcp_demo_server.py` 是个无害的文件名」被门控闸当场否证**：
  `test_every_server_module_routes_through_the_shared_gate` 按 `*_server.py` glob 点名在册欠账并要求
  每个命中者调 `module_gate`，而那一个是**被子进程执行的夹具程序**、根本不该进 pytest 收集。
  处置是**改名 `mcp_demo_child.py`**，不动门控也不放宽 glob——放宽等于给「新写一份真服务端用例却忘了
  门控」开一个合法的逃生口。判据与口径进 `rules/evaluation.md`。
- **改名后我漏了一处引用**：`pyproject.toml` 里那条依赖注释仍写着旧文件名（判据
  `grep -rn "mcp_demo" --include="*.py" --include="*.toml" .` → 三处命中、一处指旧名）。
  同族教训在格 2 已经写过一次（「按词族扫会抓到自己的否认句」），这次是反向的：
  **改名要连注释一起扫**，而注释里的文件名没有任何闸读。
- **「夹具里一枚驼峰工具就够钉两闸」是错的夹具设计**：第一稿把驼峰名与身份形参数合在同一枚工具上，
  红的时候分不清是 `NAME_PATTERN` 咬的还是身份闸咬的。拆成 `whoAreYou` 与 `profile` 两枚后各咬各的。
  另有一条同类：`profile` 刻意把参数写成 Python 形参 `userId` 而不是 `Field(alias=...)`——
  后者会让**远端自己** `TypeError`，那是一条与身份闸无关的错，会把红话指到夹具身上。
- **「`StdioServer.env` 会继承父进程环境」不成立**：适配包交下去的是**整份** `env`，
  只塞 `MCP_DEMO_*` 会让子进程连 `PATH` 都没有——那是一条与本层无关的失败，却会长成「server 起不来」。
  夹具的 `_spec` 因此显式 `{**os.environ, **extra_env}` 并在 docstring 里写明这是口径不是方便。
- **`mcp` 该进 dev 组那句计划被本次交付否证**（选择与理由在 §1 第三格）：写下来是因为当时只看了
  「src 只在 `TYPE_CHECKING` 读它」，没看「同一条通路的另一个包已在主依赖」。**登记它是为了说明
  主/dev 的分界在本仓不是「运行期 import 有没有」一条判据**，别下轮拿那条直觉再判一次。

### 5. 未验 / 在册（别读成已验）

- **只到进程级**：对手件是**我们自己写的** server。真实第三方 MCP server 那一格仍欠（含它的
  鉴权、`streamable_http` 传输、`tools/list_changed` 热更新、发现与健康检查——四样今天**零实现**）。
  所以 `resume/` 那句「半件」仍然成立，改的只是「未连任何真 server」这一条事实。
- **MCP 没接进任何链路**：`src/` 零生产调用方（§1 判据）。**「agent 的一次问答里连了几次 MCP」
  这条口径今天只有代码形状、没有读数**——它属于 HTTP 接线那一格，不在本格射程。
- **新包不在 agent 层的 import 禁线射程内**：`test_agent_layering.py` 那条「不得 import 供应商 SDK」
  的 AST 闸按 `_agent_modules()`（只 glob `services/agent/**`）**不覆盖** `services/mcp/`；
  覆盖到 `services/**` 的是「不得构造 langchain 消息」那一发。**所以「别在 MCP 层造第二套上游客户端」
  今天只有模块头口径 + review，没有结构闸**。补它属独立一格（要同时决定新包的层界名单口径）。
- **两格覆盖缺口在册**（§2 末）：`close()` 的两条 warning 分支未跑过 ⇒
  **「会话关干净」在本档是结果级证据（子进程真没了），而「关不干净会不会响」是未验项**。
- **超时仍是协作式的**（格 1 那条原样继承）：判据只落在尝试边界上，一次真挂住的 stdio 管道
  仍由 SDK 与对端决定。**别把本格读成「MCP 挂起已治好」**。
- **两枚默认超时是策略取值不是实测值**：60.0 与 20.0 都没有一次真 server 挂起或真慢启动的读数支持
  （只有本机 0.294s 这一次握手，它只支撑「20s 不是给慢起的远端开的口」那一半理由）。
- **stdout 被噪声打断那一格不在射程**：它的坏法由 SDK 的读取任务决定而不是由本层决定，
  登记在 `rules/agent.md` 的未验项里（本档只量了 stderr 不是协议通道）。
- **`.args` 那条 KeyError 至今只有假 session 量过**：官方 FastMCP 给零参数工具的是
  `properties: {}`，`.args` 是 `{}` 而不是 KeyError，所以桥里那句「缺 `properties` 直接 KeyError」
  说的是「远端真漏了那个键」的形状。**本层不消费 `.args`**（自取 `inputSchema`），
  那一格在本档**没被覆盖**——`rules/agent.md` 那句不改口，改成点名这一格没覆盖它。
- **管理端落点未做**（用户 2026-12-19 明确要求登记为任务）：MCP 的验证目前只在 pytest 与探针级，
  web 上看不见「配了哪个 server、连没连上、发现了几枚、哪枚被拒/哪行 allowlist 没生效」。
  在册于任务 #11。
- **`resume/` 四格的 MCP 事实随本格过期**（`project-analysis.md`、`project-diagnosis.md`、
  `jd-match.md`、`resume-project.md` 各有一处「未连真 server」/「全仓零 import」）：本格把**事实**
  换成带日期的真读数并保留「半件」判定与分数，理由同格 2 那一条——**换事实不换分数是半改**，
  但这一处的旧事实**直接否证于本格的读数**，留着会让人在面试里说出一句今天已经假的话。
- **顺带量到两处别格的过期句，本格不改、只登记**（改它们要抄的是 P8 第一轮格 6 的读数，
  那属那一格的文档闭环；在本格顺手改掉会让「谁验的哪一格」重新变成猜的）。判据两条：
  `grep -rn "AgentNodes 生产装配函数尚不存在\|只在三份测试里构造过" resume/*.md` 与
  `grep -rn "HTTP 问答调.\{0,4\}固定管线" resume/*.md`。落点：`project-analysis.md` 一处、
  `jd-match.md` 两处、`interview-questions.md` 一处、`resume-project.md` 一处（备查表那一行整段）。
  现量反证三件（2026-12-20，`grep -rn` 按调用式）：`build_runner` 在 `src/` 有**一枚**消费点
  （`api/chat.py`）；`AgentNodes(` 在 `src/` 有**一枚**构造点（`services/agent/assembly.py`，
  即生产装配函数已经存在）；`api/chat.py` 有 `ChatMode = Literal["fixed", "agent"]` 的分派常量对
  与 `mode="agent"` 分支。**这四句今天读起来像「agent 链没接进产品面」，而那句话在格 6 交付当天就假了。**
  **但不是那一段里每句都假**，别一格改成全假：`interview-questions.md` 同处的
  「这个裁决我今天还没做，`Settings` 里连模式开关都不存在」**仍然成立**——`mode` 是**逐请求体字段**
  （`api/chat.py` 模块头明写「放在请求体而不是 Settings」的理由），所以「由客户端指定档位」不等于
  「系统自己会路由」。改那一格时要留这一半，否则新写的句子在下一轮又假一次。
  另有一条连带：`resume-project.md` 口述版收尾那句「Agent 那条链路目前只到替身级」同样过期，
  但它的前半（有没有装配进 HTTP）与后半（真上游四样齐那一档跑没跑满）是两件事——
  前者已由格 6 换掉，后者只在 `p8-round1.md` 的格 6-B 有六发读数，**所以换句子的人要判的是
  「替身级」这个词在这一行还指不指得对**，不是照抄一句「已接进链路」。
- **规矩 25 的三形状复扫在本格改动文件上的读数（2026-12-20，18 份文件逐个跑）**：形状一
  （`.py:NN`）**1 处**、形状二（`.md:NN`）**0 处**、形状三（裸 `:NNN`）**15 处**。
  **三处都不是本格新写的行号指针**：形状一那一处是 `tests/test_agent_layering.py` 里指向
  `.venv` 内已钉版本 LangGraph 源码的坐标（判据
  `git log --oneline -1 -S"_branch.py:70" -- tests/test_agent_layering.py` → 一枚 Agentic 轮的旧提交），
  属规矩 25 明写的**豁免第三族**（那是「我们读到的上游事实」，换成小节名反而丢掉可核对性）；
  形状三 15 处**逐条看过全是端口**——README 14 处 `localhost:8000` / `0.0.0.0:8000` / `127.0.0.1:8000`，
  `docs/progress.md` 1 处 `localhost:8010`（且那一处是在**复述** `docs/api.md` 里那 14 处端口这件事，
  本身是那条过期记录的证据而非新债）。**所以本格收口时行号债清零**，
  而**全仓的清零数按这三族的过滤器口径成立，不按裸计数成立**——把端口与上游坐标混进「仓内行号债」，
  那个归零就是假的。

## 格 4 · 阶段 2 第 6 项的前两格（2026-12-20 交付，**2026-12-20 由格 5 开工时回填**）

> **这两节是回填件，不是当日记录。** 交付当天的读数只落进了两枚提交信息
> （`e77a524` 第六枚角色闸、`21f3569` 审计读端），本文件因此一度只写到格 3——
> 与 `docs/progress.md` 索引里那句「一轮一份」脱节。回填时逐条重跑判据，
> 标「2026-12-20 复跑」的即复跑结果，其余按提交信息原样抄录并点名出处。
> **抄录而非重测的部分如实标注**：四发变异的读数、`/tmp` 冒烟的逐格序列都**没有重跑**——
> 前者要改源码才能重放（改完得回滚，风险大于收益），后者压根不进仓（见格 4-B §5 那条债务）。

## 格 4-A · 第六枚角色闸 `require_audit_reader`（2026-12-20，阶段 2 第 6 项的第 1 格）

### 0. 设计：第一枚不为管理面的闸，也是第一枚与 `_ADMIN_ROLES` 互不包含的放行集

`_AUDIT_READER_ROLES = {auditor, super_admin}` 相对 `_ADMIN_ROLES` 多一档**改不动任何东西**的
`auditor`、少一档**能改知识库**的 `kb_admin`，交集恰为 `super_admin`。判定本体仍走既有
`_require_role`，**不新增 `detail.reason` 词汇**——失败词表守恒由测试的 AST 锚钉住（见 §2 末）。
同批把 `_require_role` / `_refused` 的注释从「五枚」改口成「六枚」，并给 `_ADMIN_ROLES` 那段
「共用要显式」补上另一半：**不共用同样是显式的**。口径 canonical 在 `.claude/rules/acl.md`。

### 1. 交付清单

两文件：`src/kb/services/acl/guards.py`（`_AUDIT_READER_ROLES` / `_NOT_AUDIT_READER_MESSAGE` /
`require_audit_reader` / `__all__` 补一枚）与 `tests/test_acl_role_gates.py`
（`GATES` 与 `GATE_MESSAGES` 各补一行；`insufficient_role` 的取样从写死 `auditor` 改成按闸 keyed 的
`INSUFFICIENT_ROLE_SAMPLE`——`audit_reader` 换 `kb_admin` 取样；另加三发锚）。
**零迁移、零新配置、零新依赖**，因此不欠 `make env-example` 一通。

### 2. 判据与现量（每条都跑过，跑在终树上）

- `uv run pytest tests/test_acl_role_gates.py -q` → **63 passed**（改动前该档 45 上下）；
  **2026-12-20 复跑**（在合并进 `main` 之后、格 5 开工之前）同命令仍是 **63 passed**。
- 三发新锚的形状：放行集**字面值**锚（含与 `_ADMIN_ROLES` 交集那一格）、按 `list(UserRole)` 的
  **全档开合**锚、取样表自身不退化的**结构**锚。另有一发
  `test_the_refusal_vocabulary_has_one_construction_site_and_three_words` 用 AST 数
  「detail 构造点 == 1 处、reason == 3 词」。
- 四发变异各量过牙齿，且**两个方向各归一枚锚**——这不是巧合而是分工：
  ① 从 `_AUDIT_READER_ROLES` 摘掉 `auditor` → **只有字面值锚红**（1 failed / 62 passed）；
  ② 把 `require_audit_reader` 的 `allowed=` 指向 `_ADMIN_ROLES`（常量没动、接线错了）→
  **4 failed**：开合锚在 `auditor` 与 `kb_admin` 两档各红一次、取样表那一发红、退化检查那一发红。
  也就是「挂错放行集」这一族有独立锚，**不靠字面值兜**；
  ③ 在 `require_audit_reader` 之前插一处自造 detail 的拒绝 → 构造点锚红在
  `['_rogue_refusal', '_refused']`；
  ④ 把 `unknown_user` 换成第四种词 → **9 failed**（含那发 AST 锚与「三种失败同句」那一族）。

### 3. 基线读数

全库 `make test` → **6567 passed / 30 skipped / 99 warnings in 175.70s**（不带 `--cov`）。
对照格 3 收口那通同命令 6552 / 30 / 86：**+15 发全部来自本格新增**；warnings 那 +13
按规矩 24 **不构成回归证据**（跨命令比的是两套没定义的口径）。**本格未跑带 coverage 的基线通**——
那一通的落点在格 2 §3，与本格无关，别把两通并成一通引用。

### 4. 本格写下又被现量否证的句子

- **「摘掉 `auditor` 会让两锚各红」是错的**：开合锚断的是「闸的下场 == 这一档在不在放行集里」，
  它读的就是那枚常量，常量变了它跟着变，所以只红字面值那一发。初稿按现量改口。
- **两条**文本**判据各自被自己否证**：数 reason 词、数 detail 构造点的那两条 grep，
  把**注释正文里写出来的被数形状**一起抓了进来（报 2 与 2，真值 3 与 1）。处置是**撤掉那两条判据**、
  把计数移进 AST 用例，`guards.py` 只留测试函数名指针（规矩 25 同族：复扫判据不得抓到它自己要排除的东西）。

### 5. 未验 / 在册（别读成已验）

- 新闸交付当天**零生产调用方**（按调用式扫 `grep -rn "require_audit_reader(" src/` 只回定义本身）；
  「闸排在任何审计读之前」这句话到格 4-B 才有落点，现量见下。
- 真 MySQL 上 `user.role` 脏值折空串那一支**仍未量**（与既有五枚同一限定，规矩 11 的方言差）。

## 格 4-B · 审计表的第一批读端 `src/kb/services/audit/`（2026-12-20，阶段 2 第 6 项的第 2 格）

### 0. 设计：补的是出口，不是能力

`audit_log` 自迁移 `0001_initial` 起就有、写者两族（`record_auth_event` 与 `ToolTrace.as_detail()`），
而当时 `src/` 里**一条读回来的语句都没有**——「有审计」与「审计可查」差的就是本包。
两支读端：`list_audit_log`（租户内降序分页）与 `read_request_trail`（一次请求的升序轨迹）。
`require_audit_reader` 调在**服务层第一句**而不是端点（`.claude/rules/acl.md`「角色闸住服务层」）。
包口径三条（只读零提交 / 不开第二个写者 / 闸在服务层）与今天没交付的四格
（按时间范围查、导出、保留期清理、跨面跳转）在 `src/kb/services/audit/__init__.py` 模块头。

排序键从计划初稿的 `(created_at DESC, id DESC)` **收回成 `id`**（`created_at` 只到秒，
复合排序配裸 id 游标会漏行，反例实测在 §4）。连带一条对索引的诚实说法：正因为按 `id` 倒序，
这一读与 `ix_audit_log_tenant_created_at` 的关系**比初稿说的更弱**——索引建它的唯一理由
（某租户某段时间）今天没被本格兑现，真被读到的是主键倒扫带租户过滤。
游标键复用既有 `next_before_id` / `next_after_id`，**不新增第 6 枚 `meta` 键**，
`frontend/src/api/envelope.ts` 一字不改。零迁移、零新依赖、零新 `Settings` 字段。

### 1. 交付清单

`src/kb/services/audit/reads.py`（三个 frozen dataclass：`AuditRow` 十列 / `AuditPage` / `AuditTrailPage`；
两支读端；六枚私有判据 `_detail_mapping` / `_to_audit_row` / `_page_size_or_raise` / `_plausible_id` /
`_clamp_cursor` / `_filter_text`；显式窄列 `_AUDIT_COLUMNS`，不整实体读）
与 `src/kb/services/audit/__init__.py`。**422 行全在 `src/`，tests 侧一字未加**（后果见 §5）。

### 2. 判据与现量

- `make lint` / `make type`（211 文件）/ `ruff format --check` 全绿。
- 相邻四套闸合跑 **111 passed**：`tests/test_acl_role_gates.py` + `tests/test_app.py` +
  `tests/test_agent_layering.py` + `tests/test_api_docs.py`。新包零提交被 `tests/test_app.py`
  那张按 `rglob` + `.get(relative, 0)` 的配额表**自动覆盖**——这是本格唯一一处「既有闸自动挡新代码」
  的形状，也是**别给新文件补表项**这条规矩的兑现处。
- 一次性冒烟（`/tmp`，**不进仓**）跑通两支读端：降序首页 `[4,3]` + `has_more=True` + `next_before_id=3`，
  第二页 `[2,1]` 收尾；`action` / `actor_id` 过滤各命中；`member` 与跨租户操作者都在读账之前被拒
  （`detail.gate == "audit_reader"`，后者是 `unknown_user` 而不是 404）；`page_size=0` 与空白
  `request_id` 走裸 `ValueError`。
- **口径五的界线两侧各量一次**：`2**63` / `0` / `-1` / `True` / `"7"` 不触审计表；
  `2**62` / `2**63-1` 触表回空页；`None` 是「不过滤」哨兵而非坏值。
  越界整数在 SQLite 绑定参数期抛 `OverflowError: Python int too large to convert to SQLite INTEGER`
  这一句今天有了本机读数（此前是从 `.claude/rules/http-entry.md` 步 E 继承的）。
- **2026-12-20 回填时复跑三条判据**：按调用式扫 `grep -rnE "require_audit_reader\(" src/ --include="*.py"`
  → **3**（1 处 def + 2 处调用，调用点在 `reads.py` 两支读端各一枚）；同一条判据的**裸名扫法**
  `grep -rn "require_audit_reader" src/` → **9**（另 6 处是定义、`__all__` 与三处散文，
  `guards.py` 与 `__init__.py` 的解释句自己就在名单里）；
  `grep -rn "services\.audit" src/ --include="*.py" | wc -l` → **0**。
  **2026-12-20 另加一条**：`grep -rn "list_audit_log\|read_request_trail" tests/` → **0**。

### 3. 基线读数

**本格没有独立的全库基线通**（当天那通 6567 / 30 / 99 属于格 4-A 收口，见格 4-A §3）。
本格交的是 422 行 `src/` 且**零新用例**，所以 collected 数不动——这一点在 2026-12-20 那通
（全库 6567 passed / 30 skipped / 99 warnings in 193.17s，不带 `--cov`，跑在合并后的 `main`）里成立：
两格合起来对全库计数的净增量仍只有格 4-A 那 15 发。**别把「6567 里含本格」读成「本格有读数」**：
本格那 422 行在仓内没有一行用例踩着它跑。

### 4. 本格写下又被现量否证的句子

- **口径二那条反例不再只是「可构造」，而是实测；但实测把序改了**：三行手工 id
  （`created_at` 11 / 11 / 10）在 `(created_at DESC, id DESC)` 下实测是 **`[2,1,3]`**，
  id 游标两页可达 `{1,2}`、漏掉 `{3}`。**本条初稿写的序是 `B, A, C`——结论对、序是我编的**，
  句子已按实测改掉并在 docstring 里留案。
- **「第一次按 `(tenant_id, created_at)` 列序读」不成立**（排序键换成 `id` 后），
  且索引那一半的措辞也要跟着改口（见 §0）。
- **`detail` 为 `null` 从「正常形状」降级成「脏值形状」**：列声明 `JSON, nullable=False, default=dict`，
  且两族写者都显式传真 dict。冒烟里那个 `{}` 是**我自己省略 `detail=` 才落进去的**。
  界面与 `docs/api.md` 因此不许把 `null` 渲染成「本次操作无详情」。
- **「除本包外零调用方」这条判据初稿写坏了**：`grep -rn "services\.audit" src/ --include="*.py"`
  现量 **0** 不是「除本包外 0」，而是**连本包自己都不命中**（包内走 `from .reads import` 与
  `kb.db.models.audit`，绝对名 `kb.services.audit` 全仓零在场）。一条对自己被测对象瞎的判据读 0，
  与「确实没人用」同形。换成按调用式扫才有内容——这是 `password_length_issue` / `run_tool_attempt`
  那一课的**第三次犯**。

### 5. 未验 / 在册（别读成已验）

- **本格最大的债：422 行读端在仓内零用例**（判据见 §2 末那条 `tests/` 现量 0）。
  所有逐格读数来自**一次性的 `/tmp` 冒烟，别人跑不出来**。这条债由格 5（HTTP 读端）第一笔偿还：
  `tests/test_api_audit.py` 会是这两支读端的第一批仓内用例，且是**经 HTTP 打**而不是直调服务层。
- **索引到底被不被用**（`ix_audit_log_tenant_created_at`）零读数——属真库 `EXPLAIN` 那一格。
- `utf8mb4_0900_ai_ci` 对 `request_id` 等值过滤的**大小写折叠**未量：`main.py` 的 `_REQUEST_ID_SHAPE`
  允许大写且不抹平，所以两笔请求的账在详情页并成一条是**可达形状**。
- 真 HTTP 档、四样前置齐备的真上游档、界面档各零覆盖（当天 `src/` 侧也零生产调用方）。
- 空详情页三种成因里「客户端编的 id」与「这次请求真没产生账」**不可区分**（需另一次存在性判定，
  属另一格）；端点统一回 200 空列表，界面文案不得暗示 id 无效。
- 「id 序 = 拿到自增值的次序而非提交次序」是**推理不是读数**（并发族整族在册排除）。

## 格 5 · 阶段 2 第 6 项的交付面（用户 2026-12-20 裁定：**HTTP 读端 + 界面，分两格提交**）

> 裁定原文给的是**射程**而不是顺序：这一项剩下的两格各交各的、各提交一次。
> 格 5-A = 后端 HTTP 面（本节，2026-12-20 交付），格 5-B = 界面（未开工）。
> 两格**不许与 roadmap 6a 混同**——6a 是「管理端要能看见 MCP」（2026-12-19 用户点名追加的独立一格），
> 它的对象是 `services/mcp/` 的配置与连接态，不是审计账。

## 格 5-A · 审计读端的 HTTP 面（2026-12-20，阶段 2 第 6 项的第 3 格）

### 0. 设计：抄的是形状不是判据，以及一处「与前一条规矩相反」的判定

两枚只读端点：`GET /v1/audit`（租户内列账，降序）与 `GET /v1/audit/requests/{request_id}`
（一次请求的轨迹，升序）。业务判断一件不放本层——`api/audit.py` 只做三件事：把 URL 与查询串翻成
参数、把值对象渲染成信封、把形状挡在 pydantic 里。抄的是 `api/qa_sessions.py` 的**形状**
（同为「一枚 DESC 列表 + 一枚 ASC 明细」、同为显式逐键渲染而不是 `dataclasses.asdict`），
**不是它的判据**。

本格唯一一处**与既有口径相反**的判定，也正是它值得单独一节的原因：
`rules/http-entry.md`「文档读端一族」那条「读端与写端的角色闸刻意不对称」立的规矩是
**读端不设角色闸、只到租户边界**（理由：排队的人正是普通上传者）。审计这一族是那条规矩的
**第一个反例，且反得对**——它读的是**别人的**操作历史，租户边界挡不住
「同租户里一个 `member` 看老板做了什么」。所以那条规矩从今天起要读成
「**读自己那一份的**端点不设闸」。写反的方向同样危险：拿这一格去否证问答历史，
会把那道刻意不设的闸补回去，而它的红法是把 `super_admin` 变成能跨人读数的人。

三件「只在端点才知道」的事，各自的坏法：

1. **页大小的默认值与上界住本层**（`reads.py` 只判正整数，替 HTTP 决定「不填给多少」是越层）。
   数值与 `qa_sessions.py` 同取 100 / 500，但**是另一套私有常量**——合并成公共常量后，
   下一次「审计页想放宽到 2000」就会顺手改掉问答历史的成本项。
2. **空串过滤器一律 422，而不是「等价于没填」**。让 `?action=` 静默折成不过滤，
   界面上一条漏填的下拉框就会把「筛不到」显示成「这个人没做过任何动作」（规矩 10 在查询串上的同族）。
   **但未知值仍不判**：库里没有动作注册表（两族写者各写各的串），补一份清单就是造第二个真值源，
   而它第一次过时的症状是「筛得出旧名字筛不出新名字」。
3. **`request_id` 路径坐标的「全是空白」用 `pattern=r"\S"` 在装配期挡成 422**，不是先 strip 再判——
   `reads.py` 对空白抛裸 `ValueError`，按规矩 21 那是 500；而 strip 会**改写真正进谓词的值**，
   把「挡没给坐标」做成「归一化坐标」，那是两个真值来源。

零迁移、零新依赖、零新 `Settings` 字段、**零新错误码**、`frontend/src/api/envelope.ts` 一字不改。

### 1. 交付清单

**新增两件**：`src/kb/api/audit.py`（**197 行**：两枚端点 + `_audit_row` 显式十键 +
`_PAGE_SIZE_DEFAULT` / `_PAGE_SIZE_MAX` / `_RequestIdPath` / `_ActionFilter` / `_TargetTypeFilter`）
与 `tests/test_api_audit.py`（**1258 行，40 发函数经参数化展开成 75 格**）。

**改动四处**：

- `src/kb/api/router.py`：`include_router(audit_router)` 排在**所有**写者之后（今天只是后置的一层出口，
  但它同时是「挂载序是承重的」那句话的下一次兑现位），尾注点名剩余挂载位是 admin 一族的其余几枚。
- `tests/test_api_docs.py`：`_CALLS` 两发（按纯路径字典序插在 `POST /v1/auth/login` 之前）+
  夹具第二枚身份 `watcher`（`UserRole.AUDITOR`）+ `_AUDIT_REQUEST_ID` 常量
  （两族写者共吃一枚，与 `_ABSENT_GRANT_ID` 同先例：它不是夹具派生值）+ 六行 import。
- `docs/api.md`：两枚 `###` 小节 + **五处改口**（文首「已交付」、错误码 `permission_denied` 那行
  从「四句角色层」到「六句」、`## 关联 id` 新增一段、`POST /v1/chat/stream` 那条 bullet、
  文末「本轮未交付」把「审计查询」那一格摘掉）。
- `.claude/rules/evaluation.md`：「`audit_log` 无读端仍属 P6 观测面」那一格改判据指针。

**同批补 rules 三节**（本格与格 4 两格一起收口，为什么是「补欠账」见 §4 末条）：
`rules/http-entry.md` 新增「审计账的 HTTP 读端」、`rules/acl.md` 新增「第六枚角色闸与审计账的读端」、
`rules/agent.md` 在工具轨迹那条 bullet 末尾补「第一次有读端」两小块。

### 2. 判据与现量（每条都跑过，跑在终树上）

- `uv run pytest tests/test_api_audit.py -q` → **75 passed**（40 发函数 / 75 格）。
- 四文件合跑（`tests/test_api_audit.py` + `tests/test_api_docs.py` + `tests/test_app.py` +
  `tests/test_frontend_stub_contract.py`）→ **156 passed, 2 warnings in 14.31s**。
  warnings 那两枚按规矩 24 **只写读数不作结论**（要带着命令、是否 `--cov`、范围三件事才读得懂）。
- `uv run pytest tests/test_api_docs.py -q` → **14 passed**（十四条对拍闸一字未改，只是新小节合规）。
- `make lint` / `uv run mypy src/kb/api/audit.py` / `ruff format --check` 全绿。
- **闸不在本层**（判据按调用式扫）：`grep -rnE "require_audit_reader\(" src/kb/api/` → **0**；
  裸名扫同一目录 → **1**，那一枚正是 `api/audit.py` 里解释「端点侧不写角色闸」的那段散文。
  **这条判据必须带 `\(`**：用裸名扫会读到 1 而以为端点已经接上了闸。
- **新文件不在事务配额表里**：`grep -rn "api/audit.py" tests/test_app.py` → **0**，
  配额按 `.get(relative, 0)` 取值因此恒 0。**没给表项也不该给**（补表项 = 批准）。
- **`meta` 键没扩**：本格只发 `has_more` + `next_before_id` / `next_after_id`；
  `git diff --stat HEAD -- frontend/src/api/envelope.ts` → **空**（不是改了又改回，是压根没碰）。
- **格 4-B 那笔债的回收读数（换了判据才读得出来，见 §4 第二条）**：
  `uv run pytest tests/test_api_audit.py -q --cov=kb.services.audit --cov-report=term-missing`
  → `src/kb/services/audit/reads.py` **84 条语句 / 缺 6 / 93%**，`__init__.py` 100%。
  缺的六支逐条都是**服务层留给直调方的那几条**（`_page_size_or_raise` 的抛错支、
  `_plausible_id` 的非整数支、`_clamp_cursor` 的抛错支、`_filter_text` 的抛错支、
  `actor_id` 越界那个不触库的空页早退、空白 `request_id` 的裸 `ValueError`）——
  **经 HTTP 结构上到不了**，因为 pydantic 在前面把同一种坏值挡成了 422。
  所以「93% 不是 100%」说的不是漏测，是「两侧各挡一次」这条设计的直接后果。
  **同一条命令换成按模块名传（`--cov=kb.services.audit.reads`）会 75 errors**：
  本仓把 `ResourceWarning` 提成 error，而 coverage 改变对象回收时机多出的正是那一族——
  这是 `make test-cov` 那句「只 `--cov=src/kb`，别按模块名传」**再一次**兑现，不是本文件的 bug。

**十一发变异复验**（全部在终树上重跑；一次性替换件在 `/tmp`，**不进仓**——
复现要临时改 `src/` 再回滚，故只登记锚点与读数）：

| # | 改坏的那一格 | 单档读数 | 红在哪族 |
|---|---|---|---|
| M1 | 摘掉服务层两处 `require_audit_reader` 调用 | **10 failed** | 三档角色 × 两枚端点 + 租户边界 + 脏 role |
| M2 | 列表排序键 `id.desc()` → `created_at.desc()` | **2 failed** | id 序锚 + 游标链不重不漏 |
| M3 | 末页游标折成 `None`（`has_more` 假时不给数） | **2 failed** | 游标链 + 「空页才无游标」 |
| M4 | 摘 `before_id` 的 `le=BIGINT_SIGNED_MAX` | **1 failed** | 越界那一档从 422 变触表 |
| M4b | 摘 `actor_id` 的同一枚上界 | **2 failed** | 越界 + 「不触库」那格 |
| M5 | 读不懂的 `detail` 折成 `{}` | **3 failed** | 三档脏 JSON 各一次 |
| M6 | 列表端点里加一处 `session.commit()` | **1 failed**（单档）/ **2 failed**（带上 `tests/test_app.py`） | 本档 AST 锚 + 配额表锚 |
| M7 | 摘 `pattern=r"\S"` | **2 failed** | 空白坐标由 422 退成 500 |
| M8 | 空轨迹判 404 | **2 failed** | 「空是 200 + `[]`」那族两发 |
| M9 | 列表改成升序 | **3 failed** | 方向 + 游标语义 + `meta` 键 |
| M10 | 轨迹的 `request_id` 进谓词前先 `.strip()` | **1 failed** | 前导空白按原值匹配那一发 |

M4 与 M4b 是同一枚约束在两枚参数上的两次删除，读数 1 与 2 不同——`actor_id` 那一格多红的是
「越界不触库」，因为 `before_id` 越界走**夹取**（照发谓词、必然触表）而 `actor_id` 越界走
**空页早退**（不触表）。**这一发同时否证了初稿那句「越界整数一律空页」**（见 §4 第一条）。

### 3. 基线读数

跑在**同一棵交付树**上、`git status --short` 前后是同一份十一行清单（两通之间零改动，
这才算规矩 24 那句「基线数那一通要独占工作树」）：

| 命令 | 范围 | passed | failed | skipped | warnings | 秒数 | coverage |
|---|---|---:|---:|---:|---:|---:|---|
| `make test`（**不带** `--cov`） | 全库 | 6642 | 0 | 30 | 99 | 202.15s | — |
| `make test-cov`（带 `--cov=src/kb`） | 全库 | 6642 | 0 | 30 | 166 | 223.44s | TOTAL 17251 / 393 / **98%** |

带 `--cov` 那一通**跑了两回**（第一回只留了覆盖率表，第二回只留了尾行），**TOTAL 逐字相同**——
同一棵树两通计数与行表完全一致，只有秒数不可比（一通未记）。

三条对账各自闭合：

- **passed**：格 4-A §3 那通 6567 + 本格 75 = 6642，**没有任何既有格翻色**。顺带量到一件
  对拍那一族的形状：`tests/test_api_docs.py` 收两枚新端点后仍**14 发**——新端点进的是
  **闸内断言**而不是新用例，所以「那一族的格数与端点枚数脱钩」今天有了实例（逐文件 collect
  现量：本档 75 + 对拍 14 + 角色闸 63 = 152）。
- **warnings** 99 → 166 的差额属**带不带 `--cov`**，不是回归（规矩 24 那句话的现行实例；
  故两通都点名命令与范围）。
- **miss**：格 3 那通 387 + 6 = 393，那 6 格逐格点名就是 §2 列的 `reads.py` 只在直调时才走到的
  分支——**本格没有新增任何未覆盖语句**。

逐文件（同一份 `.coverage`，`uv run coverage report --include=…`）：

| 文件 | stmts | miss | 覆盖 |
|---|---:|---:|---:|
| `src/kb/api/audit.py` | 26 | 0 | **100%** |
| `src/kb/api/router.py` | 27 | 0 | 100% |
| `src/kb/services/acl/guards.py` | 51 | 0 | 100% |
| `src/kb/services/audit/__init__.py` | 2 | 0 | 100% |
| `src/kb/services/audit/reads.py` | 84 | 6 | **93%** ← 本格唯一不满格 |

**`api/audit.py` 那个 100% 是覆盖不是断言强度**：那 26 格里没有一格是「只有别的路径才进得去」的
（它全部经 HTTP 到），所以 100% 在这里只意味着「端点的每一条语句都被一次真请求走过」。

**stmts 差额 +118**（相对格 3 那通 17133）里可点名的是 114 格 = 本格 28（`audit.py` 26 +
`router.py` 2）+ 格 4 的 86（`reads.py` 84 + `audit/__init__.py` 2），**残 4 格推算落在
`guards.py` 的第六枚闸**（AST 语句数差读 5，与 coverage 的「语句首行」口径差 1）——
按口径注记登记，不硬凑成闭合（同 `rules/agent.md` 那条 mypy 210 与 `find src` 209 的先例）。

### 4. 本格写下又被现量否证的句子

- **判据自污染第四次：变异夹具命中自己的 docstring**。M4 首版把锚写成
  `s.replace("Query(gt=0, le=BIGINT_SIGNED_MAX)", "Query(gt=0)", 1)`，而 `api/audit.py`
  **模块 docstring 第四条里原样引用了这枚字面量**——替换命中的是文档那一句，源码一字未动，
  于是量出「**98 passed**」这一**假等价**的变异结论（98 = 本档 75 + 相邻 23，全绿恰好说明
  压根没改到东西）。把锚换成 `before_id: Annotated[...]` 才红出那 1 发。
  与本仓 `core/credentials.py`、以及规矩 25 那条「复扫判据不得抓到它自己要排除的形状」同一课，
  但**第一次是栽在变异件上而不是 grep 上**：docstring 里引那枚字面量是为了讲清「为什么这么写」，
  而它恰好就是被删的东西。
- **`grep -rn "list_audit_log\|read_request_trail" tests/` 到本节收口时仍读 0，而债已经还了一半**。
  格 4-B §5 那句「这条债由格 5 第一笔偿还，`tests/test_api_audit.py` 会是第一批仓内用例，
  且是**经 HTTP 打**而不是直调服务层」兑现了——但它给的判据量不到兑现：那条 grep 测的是
  「有没有人按名字调它」，而「经 HTTP 打」这句恰恰要求名字**不出现**。
  一条对自己被测形状瞎的判据读 0，与「确实没人用它」同形——这是格 4-B §4 那发
  （`services\.audit` 连本包自己都不命中）的**同族第二次**。换成覆盖率才读得出来（§2）。
  **写成一句规矩**：判据要按**兑现方式**选，不能沿用**欠款原因**那条。
- **三条初稿断言在落盘前被源码现量否证**（都已改掉，留案）：
  ①「越界的整数一律空页（`_plausible_id`，不夹取）」——实际 `before_id` 走 `_clamp_cursor`
  **夹取后照发谓词**，只有等值过滤坐标 `actor_id` 走 `_plausible_id` 交空页，
  且 `_plausible_id` 对非整数也交空页而非抛错。三种越界三条路，并成一句就是三处假话。
  ② 文首那句「此前的只读端点一律不设闸」——现量 `GET /v1/documents/{document_id}/acl` 设
  `require_grant_admin`，名册读端反而不设。按现量改成「此前只有那一枚设角色闸，本组是第二枚，
  且**第一次不为管理面**」。
  ③「本面比文档读端多一条 500 通路」——写进 rules 前重看签名才发现那条裸 `ValueError`
  经 HTTP **到不了**（pydantic 先挡），它只活给直调服务层的人。
- **「`auditor` 从没为它写过用例」是假的**：按名字数它今天命中 `tests/` 下 13 份文件
  （含本格新增的三处），名册那一族单是 `grep -rn auditor tests/test_roster_users.py` 就有 9 行，
  其中一发真把某人改成 `auditor`。缺的从来不是「能不能把一个人设成 auditor」，
  而是「这一档意味着什么」。顺手量出一条更好玩的：`tests/test_api_acl.py` 那句
  「`auditor` 的既有语义是读审计」在本格之前**没有兑现方**——它是注释里的契约，
  判定上从未生效。本枚闸上线**没有新增角色**，只是让一个早已存在的取值开始有语义。
- **格 4-A §0 那句「口径 canonical 在 `.claude/rules/acl.md`」在写下当天为假**：
  `e77a524` 只改了 `guards.py` 与测试（`--stat` 现量两文件），`rules/acl.md` 里既没有第六枚闸那一节、
  「文档授权的写侧」也还停在五枚。回填台账（`0e885d6`）时把那句话照抄了下来，
  于是台账指向了一份不存在的 canonical。**本节收口时补齐那一节并在节抬头明写「这是回填件的一半」**。
  同族形状值得登记一句：**活文档之间的互相指向，比活文档指向代码更容易烂——代码会红，文档不会。**

### 5. 未验 / 在册（别读成已验）

- **只到替身级**：75 格全跑在文件库 SQLite + `TestClient(raise_server_exceptions=False)`。
  真 MySQL 一档未跑，且**那一档真正能新证的只剩一格**——本表没有 ENUM 列、没有软删列，
  规矩 11 那一族在这里没有载体；能补的是 `utf8mb4_0900_ai_ci` 对 `request_id` 等值过滤的
  **大小写折叠**（`main.py` 的 `_REQUEST_ID_SHAPE` 允许大写且不抹平，所以两笔请求的账在详情页
  并成一条是**可达形状**，今天既没测也没挡）。
- **服务层那六支仍零仓内用例**（清单在 §2 覆盖率那一格）。它们只能由「直调
  `list_audit_log` / `read_request_trail`」那一族用例钉，而那一族今天的载体仍是格 4-B 那次
  **别人跑不出来的 `/tmp` 冒烟**。**别把 93% 读成「还差 7%」——差的是一整层。**
- **界面档零覆盖**（格 5-B，未开工）。已为它埋好的事实：`meta` 键没扩所以 `envelope.ts` 不动；
  `created_at` **不是时间序**所以文案不许写「按时间倒序」；空轨迹是 200 + `[]`
  所以文案不得暗示 id 无效；`request_id` 为 `null` 的那些行**没有轨迹页**，不许渲染跳转。
  **最硬的一件**：前端现有 `adminOnly` 集合是 `{kb_admin, super_admin}`，与审计放行集
  `{auditor, super_admin}` **两个方向都错**（`kb_admin` 会看见入口却拿 403，
  `auditor` 会被藏起入口却其实能读）——所以 `shared/guards.ts` 要**新写一枚**而不是复用。
- **交的是读端不是看板**：聚合 / 导出 / 保留期清理 / 按时间范围查四件零实现
  （`services/audit/__init__.py` 模块头条目）。路线图那句「今天写了没人看得见」从此**半兑现**。
- **`ix_audit_log_tenant_created_at` 到底被不被用**：零读数（排序键是 `id`，
  这一读与那枚索引的关系比格 4-B 初稿说的更弱），属真库 `EXPLAIN` 那一格。
- **限流**：本格是**第一个「同租户内跨人」的读端**，一次 `page_size=500` 的翻墙成本比问答历史
  那一族高（十列含 JSON）。本轮零机制、零裁定，属 `CLAUDE.md` 那条「限流零机制」的在册项，
  **别因为交付了读端就读成已缓解**。
- **`make frontend-build` 与真浏览器仍未跑**：本格只动 `src/` 与 `tests/`，前端零改动
  （界面在格 5-B）。全库基线两通已跑，读数在 §3——**但那两通对前端零证据力**（`make test`
  没有一行读到 `.vue`），别拿 6642 当界面档的绿灯。

## 格 5-B · 审计与工具轨迹的界面面（2026-12-20，阶段 2 第 6 项的第 4 格；**路线图那句「今天写了没人看得见」从今天起有界面**）

> 本格是用户 2026-12-20 那句裁定「HTTP 读端 + 界面，分两格提交」的第二格。
> 路线图阶段 2 第 6 项从今天起**代码两半齐**（HTTP 读端 + 界面），而**验收那句仍只到替身级**——
> 真浏览器与真栈那一档未跑（§5 第 1 条）。**6a（管理端要能看见 MCP）不在这一项里**，别混同。

### 0. 设计：交的是「看得见」，以及四处「更省事的写法」各坏在哪

两面新页：**审计账列表**（`GET /v1/audit`）与**一次请求的轨迹**（`GET /v1/audit/requests/{request_id}`）。
「工具轨迹可见性」**不是第三面**——它是轨迹页里那一节的另一种投影（同一批行的第二次渲染），
所以它**没有自己的 `loading` / `error`**：多一套状态就会与上面那张表不同步，
而不同步的症状是「表里两行工具账、下面三小节」。

四处刻意不省事，各自的坏法：

1. **入口的可见性从布尔换成档位**（`gate: 'open' | 'manage' | 'audit'`）。格 5-A §5 预埋的那句
   「`adminOnly` 两个方向都错」在本格现量成立：`true` 把 `auditor` 挡在门外（它本该看得见），
   `false` 让 `kb_admin` 点进去吃一发 403。**没有改成两枚布尔**——两枚布尔能拼出「同时要求管理面
   与审计面」这一格**服务端不存在**的组合且没人会红；声明成 `Record<NavGate, …>` 之后，
   新增一档忘了给判定是 `vue-tsc` 当场红。同理 `shared/guards.ts` 里**不许出现取并集的封装**：
   并集一存在，`rules/web.md` 第 9 格那条纪律就在共享层被绕过去。
2. **「操作者」列吃第二次请求**（`GET /v1/users`），且那枚 composable **留成对象不解开**——
   `error` / `loading` / `loaded` 三格在这一页已被账那一读占了名，同名解开会把两次独立请求的失败
   混成一次（与 `QaHistoryPage.vue` 的 `kb` 同一裁定；代价点名是复扫字符类要多一枚，见 §2）。
   这一格能成立**全靠名册读端不设角色闸**：`auditor` 读得到账也读得到那些人的名字，
   否则本列今天就退化成一面「用户 7」的编号墙。
3. **工具账那四档判定只住 `features/audit/toolTrace.ts` 一处**，页面与编排都调它
   （`claimsToolTrace` / `readToolTrace`），于是「表里那几行是工具账」「下面那几节」
   「编排里的 `toolSteps`」三处同源。初稿在轨迹页里自己比了一次动作名，收口被自己的 docstring
   抓住——§4 末条。
4. **替身把 422 演全**（页大小、串长度、空白坐标、非正整数游标），而本文件上面几支既有 handler
   是**夹取**。理由与 `api/documents.py` 那句同向：**替身比后端宽松，是比没有替身更坏的事**——
   夹取的替身会让页面写出一段真服务端拒绝的代码而 DEV 全绿。

零 `src/` 改动、零新依赖、零新 `Settings` 字段、零新错误码、`meta` 键没扩（所以
`frontend/src/api/envelope.ts` 的**接口体**一字未改，只改了一句说错的注释，见 §4 第 6 条）。

### 1. 交付清单

**新增八枚**（`frontend/src/`）：

| 文件 | 行数 | 装的是什么 |
|---|---:|---|
| `api/audit.ts` | 124 | 两枚只读端点 + `AuditRow` 十键（`target_id` 是串不是整数） |
| `features/audit/useAuditLog.ts` | 133 | DESC 游标，且**筛选与游标同批**（`applied` 由编排记住） |
| `features/audit/useAuditTrail.ts` | 137 | ASC 游标 + `missingCoordinate`（不发请求也不造码） |
| `features/audit/useActorRoster.ts` | 95 | 名单那一读（本仓第二枚嵌套 composable 的来源） |
| `features/audit/actorName.ts` | 81 | 编号→人话名的判定，硬删那一档单列（`ACTOR_GONE_TEXT`） |
| `features/audit/toolTrace.ts` | 154 | `detail` 的四档窄读 + 入参/码的渲染，动作名常量唯一产地 |
| `features/audit/AuditListPage.vue` | 424 | 列表页，头注七件必须写在页面上而不只在注释里的事 |
| `features/audit/AuditTrailPage.vue` | 502 | 轨迹页，头注六件 |

**改动十枚**：`router.ts`（两枚路由，登记在兜底之前）｜`layout/AppShell.vue`（`adminOnly` → `gate` 三档 + 审计入口）｜`shared/guards.ts`（`AUDIT_READER_ROLES` + `canReadAudit`，**不复用** `canManage`）｜`shared/fieldValue.ts`（第三枚换算 `blankToNull`，管的不是控件值域而是 URL）｜`api/envelope.ts`（**只改一句注释**）｜`layout/PageHeader.vue`（那句「六个页面」已失效）｜`dev/world.ts`（`WorldAuditEntry` + 种子账）｜`dev/projections.ts`（`auditRow` / `auditListBody`）｜`dev/fixtures.ts`（`respondAudit` 两支 + 四枚 dev-only 上界）｜`components.d.ts`（自动引入的产物，非手写）。

**两枚闸同批改**：`tests/test_frontend_stub_contract.py`（`_STUB_TABLES` 加两枚构造器，`ascPageMeta` / `descPageMeta` 各补一枚端点键位）与 `tests/test_frontend_values_contract.py`（`SET_TRUTH` 加 `shared/guards.ts:AUDIT_READER_ROLES`、`DISPATCH_TRUTH` 加 `features/audit/toolTrace.ts`，后者真值取自 `ToolTrace.as_detail()`）。轨迹那一节**不造第二张元素表**——`docs/api.md` 在那里写的是「与上一节逐字相同」的散文，补一张表就是第二份真值源。

### 2. 判据与现量（每条都跑过，跑在终树上）

- 七文件合跑（四道对拍闸 + `test_frontend_dev_seam` + `test_frontend_form_gate` + `test_frontend_markdown_gate`）→ **154 passed**。
- **闸的牙齿（正对照，不靠记忆）**：把两枚闸的 **HEAD 版**抄进工作树跑 → **6 failed**，六发全是「双向登记」那一族——`test_the_registration_table_covers_every_literal_set`、`test_the_dispatch_registration_covers_every_dispatch_site`、`test_the_probe_reads_what_it_claims_to_read`、`test_the_mutations_are_not_no_ops`、`test_every_projection_builder_is_registered`、`test_the_answer_table_emits_nothing_but_registered_projections`。旧闸读新树红，说明「写了新面而不登记」今天是**响**的而不是静默的。
- `make frontend-build` → 绿（`vue-tsc --noEmit` + `vite build`）。
- 判据 1（产物 `sources` 双向差集）→ 磁盘 69 / 产物 63；只在磁盘的仍是**在册那几枚**（`api/search.ts`、`dev/` 四枚、`env.d.ts`），只在产物**空**——审计八枚全部进图。
- 判据 2（组件登记双向差）→ **25 / 25**，两向皆空（枚数只作当次现量，不作常数）。
- ref 未脱壳复扫 → 命中 **0**；正对照：摘掉 `AuditListPage.vue` 模板里一处 `.value` → 当场报 `actors.loading`。判据本身的两处坑见 §4 最后一条。
- `make lint` / `make type` → 绿（mypy 212 文件）。
- 全库 `make test` 读数在 §3。

### 3. 基线读数

**本格只跑一通全库**（`make test`，不带 `--cov`，全库范围），它是**改后回归通**而不是新基线：

```
$ uv run pytest -q            # = make test；不带 --cov；范围 = 全库
6645 passed, 30 skipped, 99 warnings in 217.12s (0:03:37)
```

对账三件：

- **passed**：格 5-A 那通 6642 + 3 = 6645，**无任何既有格翻色**。三发增量逐文件归因（拿两枚闸的 HEAD 版在同一棵树上对跑）：`tests/test_frontend_values_contract.py` 40 → 41（`SET_TRUTH` 新键进参数化）、`tests/test_frontend_stub_contract.py` 44 → 46（`_STUB_TABLES` 两枚新构造器）。
- **warnings** 99 → 99：同命令、同范围、同样不带 `--cov`，三件事齐备才比得动（规矩 24）。
- **秒数** 相对格 5-A 那通 202.15s 不可比，**不作结论**。
- **coverage 本格不报**：要报就得按规矩 24 独占工作树重跑两通，属整轮收口那一格；本格零 `src/` 改动，Python 侧行表没有新单元。

### 4. 本格写下又被现量否证的句子

- **「`adminOnly` 只是方向反了」是格 5-A 留下的假设，本格把它否证**：真形状是**一枚布尔表达不了两个互不包含的集合**（`src/kb/services/acl/guards.py` 的 `_ADMIN_ROLES` 与 `_AUDIT_READER_ROLES`，交集恰为 `super_admin`）。所以改的是**形状**（换档位）而不是取值。
- **「工具账的 `detail` 有七键」会数出七**——`dataclasses.fields(ToolTrace)` 是七枚，而 `as_detail()` 只交六枚（`tool` 落在 `target_id` 列）。闸的登记因此**从 `as_detail()` 现量取值**，不抄字段表。**注意这一族的坏法不是红**：往登记表里多塞一枚后端不发的键，`test_every_dispatched_literal_is_a_value_the_backend_can_send` 仍绿（它判子集），于是那格成为「永远走不到的分支的合法护照」。
- **字面量闸连红三发**：① `case` 分派未登记（正当）；② `code` 分派未登记——**载体是一句 `typeof` 类型窄化**，不是分派；③ 我为了**解释第 ②发**写下的注释里原样复举了那个形状，于是**闸抓到了它自己的说明**。第 ③发与本仓规矩 25「复扫判据不得抓到它自己要排除的形状」、格 5-A §4 那条「变异夹具命中自己 docstring」同族，但**第一次发生在前端字面量闸上**。修法按同一判据走：改**调用点**写法，不改正则（改正则会把真分派一起放掉），也不往登记表里塞类型名当错误码（那是给判据开第一处例外）。
- **两发红在 `make frontend-build`，而 `make test` 那 6645 通对它们零证据力**：① TS2345——`noUncheckedIndexedAccess` 不看正则捕获组必然在场，`trail[1]` 是 `string | undefined`，写成 `?? ''` 而非非空断言（空串正好走「压根没给坐标」那一发 422）；② TS2322——antd `Typography` 的 `type` 值域里没有 `'default'`，normal 那一档是**不传**。两发都由 `vue-tsc` 那一半抓的，`vite build` 一律绿。
- **「越界一律 422 而不是夹取」这句在写进替身前被后端源码收窄**：只有**页大小与串长度**在 HTTP 侧 422；`before_id` 在服务层走 `_clamp_cursor` 夹取、`actor_id` 走 `_plausible_id` 交空页（HTTP 侧因为 `Query(gt=0, le=…)` 先挡才也是 422）。替身演的是 **HTTP 那一层**，别把这句读成「服务层也 422」——那是格 5-A §4 第一条已经否证过的同一件事。
- **`api/envelope.ts` 那句「`reason` 是英文短码」是假的**：真后端 422 的 `problems[].reason` 取的是 pydantic 的 `err["msg"]`（`src/kb/core/errors.py` 的 `_validation_error`），是整句英文（如「Input should be greater than 0」）。三处页面把它摊进字段（判据 `grep -rln "problems" frontend/src/features` → `KbForm.vue` / `LoginPage.vue` / `UploadDialog.vue`），所以症状是难看不是坏；而**替身自造短码**在 `dev/fixtures.ts` 既有 handler 里早已如此，本格没有分叉它，只在 `respondAudit` 头注点名。**已就地改注释**（`Problem` 接口体一字未动），并把「不许按 `reason` 分支」写进 `rules/web.md` 第 3 格。
  这一处同时**推翻格 5-A 提交信息里那句「`meta` 键未扩（`envelope.ts` 一字不改）」**：那半句按**键集**说是对的，但「一字不改」把「没有新键」与「这一族的注释已被验过」混成了一个——假话正好躺在那六个字覆盖不到的地方。从本格起，那句话要读成「**键集**未扩」。
  顺带量到一条**既有**的替身/后端不同形：`dev/fixtures.ts` 里四处既有 handler 把 `page_size` 夹取（判据 `grep -n "Math.max(1, Math.min" frontend/src/dev/fixtures.ts` → 4），而真后端**八处** `page_size` 声明**全部**是 `Query(ge=1, le=…)`（判据 `grep -rn "page_size: Annotated" src/kb/api/*.py` → 8：audit 两枚、qa_sessions 两枚、roster 两枚、documents 一枚、knowledge_bases 一枚；documents.py 另有一处 `page_size` 命中是 docstring 不是声明）。今天界面实际发出的四个值（50 / 20 / 200 / 100）都在界内所以**无现实危害**，那四处夹取藏的是下一次——**而没有任何一道闸能读到它**（四道闸不执行替身）。
  本条初稿写的是「六枚端点」，按族数错了枚数；上表是复跑判据后的现量。**这条本身就成了本节标题该举的例子**。
- **`AuditTrailPage.vue` 里那枚 `toolRow` 重拼了一次判定**（`row.action === AUDIT_TOOL_ACTION`），而它自己的 docstring 写着「判定与 `toolSteps` 同源（都走 `claimsToolTrace`）」——**注释为假而代码在场，两道门都不红**。收口时改成调 `claimsToolTrace`，`AUDIT_TOOL_ACTION` 因此退出页面 import。同族教训：**页面里第二次比同一枚字面量，就是把跨语言抄写从一处扩成两处**，而那枚常量的全部意义是「只有一处」。
- **复扫判据自己有两处会写歪**（已连同修法进 `rules/web.md`）：lookahead 前**不加 `\b`** 时回溯会把捕获组截短，报出 `actors.loadin` 这种**源码里根本不存在的名字**——看着像命中却指不回原文；且报出的序号是「模板段去注释后的行序」而**不是文件行号**，按它回原文会指错地方。另有一发假阴性差点被读成「判据没牙齿」：`perl -0pi`（整份文件当一条记录且不带 `/g`）只替换了**第一处**，而它落在 `<script>` 里，模板扫当然零命中。

### 5. 未验 / 在册（别读成已验）

- **只到替身级**：真浏览器零读数。更硬的一层是**四道闸全是「读源码文本」型**，它们不执行替身也不起页面，所以 `respondAudit` 那**一百四十行**分支（DESC/ASC、四种 422、`decodeURIComponent`、长度上界）与两枚页面、三枚编排**没有任何执行级覆盖**。§2 那条「旧闸读新树必红」是本格能给到的最强牙齿。
- **替身演不到的形状**（逐样点名，别读成「都演了」）：403（`DEV_WHOAMI.role` 恒 `super_admin`）、`detail: null`、四键以下的畸形 `detail`（`malformed` 那一档在 DEV 走不到）、`<masked:opaque>` 那一档、页大小与串长越界的 422（分支在，种子数据不触发）、名单没读出来那一档（名单恒读得到）。前几支的文案页面里都写了，**只有人眼看真后端时才可能被读到**。
- **抄的第二份上界，四枚加一枚，全无对拍闸**：`dev/fixtures.ts` 的 100 / 500 / 64 / 64（其中两枚 64 **同数不同源**——过滤器那枚 import 自 `db/models/audit.py` 的列宽，路径坐标那枚 import 自 `services/agent/context.py` 的关联串上界，列宽一改就分家），加上 `api/audit.ts` 的默认请求量 `AUDIT_PAGE_SIZE`（与 `api/qaSessions.ts` 的 `QA_PAGE_SIZE` 同族第二枚；判据 `grep -rn "^const QA_PAGE_SIZE\|^const AUDIT_PAGE_SIZE" frontend/src/api/` → 2 枚，皆 100）。判据形状若要补：AST 读 `src/kb/api/audit.py` 的模块级整型常量与 `Annotated` 里的 `ge` / `le` / `min_length` / `max_length`。**今天没补**，属「漂了没人知道」那族。
- **问答面没有通向轨迹页的入口**：`QaMessageRow` 不带 `request_id`，而「那一次问答连了几次工具」恰恰是最想点进去看的地方。本格零改动问答面，所以「工具轨迹可见性」只兑现了**从审计账进**那一半；另一半要么给消息行补一枚 `request_id`（写侧改动，属服务层那一格），要么与 6a（管理端看见 MCP）同批做。
- **`gate` 档位 ↔ `router.ts` 登记 ↔ 台账三处之间没有闸**：`rules/web.md` 判据 4 从本格起把台账指针改成「按 `docs/progress.md` 索引现量」，代价是那句话**不再能 grep**，同批全靠人跑。
- **沿用格 5-A §5，不在本节重复登记**的四格：真 MySQL 上 `utf8mb4_0900_ai_ci` 对 `request_id` 等值过滤的大小写折叠、服务层那六支零仓内用例、`ix_audit_log_tenant_created_at` 的 `EXPLAIN`、限流零机制。

### 6. rules 回填（`.claude/rules/web.md`，2026-12-20）

只写「在界面这一侧写错会静默出错」的口径 + 日期与量具，读数仍住本节。四处保留句被改写，
一处新增：

| 小节 | 改成了什么 | 为什么必须改 |
|---|---|---|
| 第一节判据 2 | 「最近一通」的读数从 2026-12-19 那通换成 2026-12-20 这通（**25 / 25**） | 那句话的句式就是「最近一通量到 X」，不换就是过期支票 |
| 第一节判据 4 | 同批从**三处**变**四处**（多了 `gate` 档位），且台账指针**不再点名轮次文件**，改成按 `docs/progress.md` 索引现量 | 点名具体台账会让判据指向过期那一本；代价点名写进 rules——那句话从此**不可 grep** |
| 第 3 格 | 新增一格：`problems[].reason` 是 pydantic 的**整句 `msg`**，页面只许原样画、不许分支 | 原话「是英文短码」是假的，且假话正躺在类型定义旁边 |
| 第 9 格 | 新增一层：后端有**两个互不包含的放行集**，故入口是档位不是布尔，且禁拼布尔、禁并集封装 | 第 9 格原句只管「`role` 脏值」，管不到「一枚布尔表达不了两个集合」这一族 |
| ref 脱壳那一节 | 「`kb` 是唯一嵌套来源」换成**两名**，并把判据命令整段写进 rules | 原句预告了「新增第二枚时要加进字符类」却没给命令——第二枚真来了，靠记忆加就漏 |
| 控件层的边界 | 「上限数字不许抄第二份」拆成**三档**（生产页面不许抄 / 替身必须抄且今天无闸 / `api/` 默认请求量可整枚省掉） | 原句一刀切，而替身**恰恰必须**抄——不抄就演不出 422，那才是更坏的形状 |

**机械判据（本仓自建的「删掉要看得见」闸）**：`python3 docs/progress/tools/rules-slim/noloss_check.py web.md`
→ 只改 rules 时报 **丢失 12 行**，把四段移前形态逐字补进
`docs/progress/rules-readings/web.md`「2026-12-20 格 5-B 回填时的移前形态」一节后报 **丢失 0 行**。
同一次输出还报了 `原 178 / 现 229 / 移出段 55` 三格——**它们是那次运行的输出，不是常数**：
「原」钉在基线提交，「现」与「移出」随 rules 现版长行而变（本节写完后复跑已读成
`原 178 / 现 230 / 移出段 57`，因为上一段那次就地修注释又添了一行）。
判据就是上面那条命令，别按本节行数推。这条闸的口径本身是格 8 立的：
**对保留句的任何合法编辑都会读成丢失**，处置是存档原话而不是改小写意。

## 格 6 · 审计读端的真 MySQL 一档（2026-12-20，阶段 2 第 6 项交完读端与界面之后的第三格；**格 5-A §5 挂的那笔折叠欠账从今天起有读数，而且比立项那句更宽**）

> 用户 2026-12-20 点的题只有七个字：「审计读端的真 MySQL」。本格**零 `src/` 行为改动**——
> 一份新文件 `tests/test_api_audit_mysql.py`（17 发，默认门禁里**模块级 skip、不收集**）
> 加 `src/kb/services/audit/reads.py` 三处 docstring 回填（口径二、口径五、`read_request_trail`；
> 见 §6）。**`api/audit.py` 一字未动**。
>
> **分层要说白**：这一档是**服务层直调 + 真库**（`list_audit_log` / `read_request_trail` 直接拿
> `Session` 调），不经 `TestClient`、不经 uvicorn、不起浏览器。所以它与
> `tests/test_api_qa_sessions_mysql.py`（16 发）、`tests/test_knowledge_bases_mysql.py`（10 发）
> 同档，而**不是** `*_server.py` 档：它既不构成 HTTP 面的真进程读数，也不改变
> 「界面只到替身级」那句话。跑在主栈 scratch 库 `kb_p7r3`（`alembic_version` = head
> `0007_auth_session`、服务端 8.4.13）——**不需要 `make bootstrap`，也不新建库**。

### 0. 立项时的三条靶子，各自的结局

`rules/http-entry.md` 那句欠账把这一档能新证的事**只列了一件**（`request_id` 等值过滤的大小写折叠）。
三条靶子跑完的结局：

| 靶子（立项原话） | 结局 |
|---|---|
| 「`utf8mb4_0900_ai_ci` 对 `request_id` 等值过滤的**大小写折叠**……既没测也没挡」 | **成立，且比原句更宽**：折叠不止在 `request_id`，也在 `action` 过滤器上（R2 两发）；「没挡」也被现量确认——两笔只差大小写的请求在详情页并成一条轨迹，无任何一层拦。**但同族反着来的一条原句没料到**：`0900_ai_ci` 是 **NO PAD**，尾随空格**不**折叠 |
| 「索引到底被不被用属未验项，量法是第 7 格那档真库 `EXPLAIN`」（`reads.py` 口径二） | **量掉了，且口径二那句预测被否证**：不是主键倒扫，是 `ix_audit_log_tenant_created_at` + `Using filesort`（R7）。顺带否证**本格自己初稿写下的**一句归因（§4 第 3 条） |
| 「本面没有 ENUM 列、没有软删列，那一档能新证的主要是……」 | **这句把这一档说窄了**：`audit_log` 确实两样都没有，但**角色闸读的是 `user.role`（真 ENUM）**、actor 走的是 `user` 的 `SET NULL` 边——同一档在**别的表**上量出 ENUM 三档与级联抹平（R5 三发）。规矩 11 那一族在本面「不可达」是对的，「这一档因此没多少可证」是错的 |

### 1. 交付清单：17 发分七组，每发旁边写着「替身级为什么给不出」

| 组 | 发数 | 新证的事（只列 SQLite 结构性给不出的） |
|---|---:|---|
| **R1 库形状** | 4 | 索引集**逐名**（PRIMARY + 六枚二级，两条复合的**列序**钉死）；六枚串列逐列 `utf8mb4_0900_ai_ci`；`created_at` 是 `datetime(6)` 而 `default` 落进 DDL 是 `now()`；**只有 `actor_id` 建外键且 `ON DELETE SET NULL`，`tenant_id` 根本不建**；`detail` 是 NOT NULL 的 json 而 **DDL 里无默认**（省列 1364、非 JSON 文本 3140） |
| **R2 等值语义** | 2 | 只差大小写的两枚 `request_id` 并成**一条**轨迹（现量 2 行），同一谓词套 `cast(... as binary)` 就分得开（现量 1 行）；`?action=AUTH_LOGIN` 命中库里写着的 `auth_login`；**但 `"auth_login "` 不命中 `"auth_login"`**（NO PAD） |
| **R3 时间** | 2 | 两族写者都不传 `created_at` ⇒ 列留得住 6 位小数而**每一行都是整秒**，同一秒内靠 `id` 才分得开（口径二的真库根据）；`now()` 取的是**会话时区**——把一条连接拨到 `+08:00` 再插一行，与默认连接那行**差整 8 小时**，两行混排进同一张列表 |
| **R4 JSON** | 2 | MySQL **重写 JSON 成员次序**（按键长再按字节）⇒ `detail` 交出的是「原样」不是「原序」；JSON `null` / 标量 / 数组**进得去** NOT NULL 列（挡的是 SQL NULL），读端交 `null` 而不抛 |
| **R5 上界·级联·脏枚举** | 3 | `2**63` 匹配空集而**不塌成同一个浮点**（`select 9223372036854775807 = 9223372036854775808` → 0），越界**写**是 1264 且**不抬 `auto_increment`**；删掉操作人 ⇒ `actor_id` 被抹平而**账还在**；`user.role` 三档（见 §2） |
| **R6 锁** | 1 | 另一根连接持 `for update` 行锁时只读投影**照样返回**；同一把锁下补一发对照 `for update` 等满 **1205**——**对照才让「没阻塞」成为读数而不是运气**（口径六那句「规矩 15 在这里说的是它不够」第一次有反例） |
| **R7 EXPLAIN** | 3 | 列表那一读的计划；轨迹那一读的计划；末发是 NULL 坐标的两半合读（列表交出它、轨迹永不可达） |

**共用量具走同一条管子**：全部读数以**应用自己那条 `utf8mb4` 连接**为准，不经 `mysql` 命令行——
理由见 §4 第 6 条。破坏范围只有本文件自己的两枚租户（990_118 / 990_119），
**不发任何改 `auto_increment` 的写、不建库也不删库**（R5 的理由）。

### 2. 判据与现量（每条都跑过，跑在终树上）

```
$ RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=3306 MYSQL_USER=kb \
    MYSQL_PASSWORD="$(docker exec kb-mysql printenv MYSQL_PASSWORD)" MYSQL_DATABASE=kb_p7r3 \
    uv run pytest tests/test_api_audit_mysql.py -q --no-cov
17 passed in 5.25s            # 终树复跑；更早两通 4.98s / 5.23s，秒数不作结论（规矩 24）

$ uv run pytest tests/test_api_audit_mysql.py -q --no-cov --collect-only
SKIPPED [1] tests/test_api_audit_mysql.py: 集成测试需显式开启……
no tests collected            # 默认门禁里这 17 发一条都不跑
```

- **`role` 三档**（R5c，五格按**次序**跑在一发里，`_require_role` 这枚判定读第一次落在真 ENUM 上）：
  ① `member` → 拒 `insufficient_role`（改档前的靶子）；② 写成 `'AUDITOR '` → **严格模式收下**，
  库里是**声明拼写** `auditor`（`char_length`=7、`cast(role as binary)='auditor'` 成立）→ 闸**放行**；
  ③ `' auditor'`（前导）→ **1265** 且**列不变**（正对照，挡「任何 update 都会改写」的误读）；
  ④ `'auditors'` → 严格 1265，摘到非严格才静默折成 `''` → 闸 `unrecognized_role`（**不是 500 也不是放行**）；
  ⑤ 旁租户那枚 auditor → `unknown_user`（谓词带 `tenant_id`，库里有人也读不到）。
  **②③ 合起来是本格最锋利的一格**：同一族空格在 **ENUM 成员解析**上吃尾随不吃前导，
  在 `utf8mb4_0900_ai_ci` 的**串等值比较**上（NO PAD）**两者都不吃**——同一台库两种列两套规矩，
  方向相反。后果如实写：裸 SQL 用大写或带尾随空格写角色，与规范写法在库里**同形**，
  「谁被提过档」在审计与名册两侧都读不出差别（本档零提档写端，故只量形状不量成因）。
- **两发计划读数**（8.4.13、400 + 200 行统计量）：列表 → `key=ix_audit_log_tenant_created_at`、
  `key_len=8`、`Extra` 含 `Using filesort`；动作过滤那一读 `ix_audit_log_action`
  **在 `possible_keys` 里而不被选**；轨迹 → `type=ref`、`key=ix_audit_log_request_id`、
  `key_len=259`（整根 `varchar(64)` = 64×4+2+2）、`Extra` 含 `Using where`（**租户是回表后再筛的**）。
- **两发变异复验（量具的牙齿，不是装饰）**：
  **M1** = 把轨迹读的 `tenant_id` 谓词摘掉 → R7b **红在 `Using where` 那一格，且红在行级断言之前**
  （`Extra` 直接变成 `None`）——也就是说「租户边界没有索引级强制力」这句在真库上是**量**出来的，
  不是推出来的。**M2** = 把列表排序键换成 `created_at.desc()` → **同时红两发**：R7a 的 filesort
  消失（`Extra` 变 `Backward index scan`）与 R3a 的「同一秒内 id 序即页序」。
- **`_explain_real` 不手抄 SQL**：用 `before_cursor_execute` 抓住读端**自己发出的**那条语句再
  `explain` 它（`Connection.exec_driver_sql("explain " + stmt, params)`，pymysql 的 pyformat + dict，
  **不得包 `text()`**）。手抄的句子量到的是抄的那句话——改 `reads.py` 不会让抄写版变红，
  而本档其余各发都是「改读端会红」的形状。钉「恰好一条语句」的断言顺带挡住第二类漂移：
  哪天读端多发一条碰 `audit_log` 的语句，这里当场红而不是被平均掉。
- **真数据侧现量一发（不属本档，是风险落地度）**：跑着真读数的 `kbp8w-mysql` 那个 `kb` 库此刻
  23 行账、`count(distinct request_id)` 同为 23（**说明没有一行 `request_id IS NULL`**），
  而「只差大小写就并键」的键组现量 **0** 枚。判据（只读）：
  `select count(*) from (select lower(request_id) k from kb.audit_log where request_id is not null
  group by lower(request_id) having count(distinct cast(request_id as binary)) > 1) t`。
  **这是「今天没撞上」，不是「不会撞上」**——`main.py` 的白名单允许大写且不抹平，读侧不挡。

### 3. 基线读数

**本格只跑一通全库**（`make test`，不带 `--cov`，全库范围），跑在**树定稿之后**——
本格改了 `src/kb/services/audit/reads.py` 的三处 docstring，按规矩 24 那一通不能落在测量中途：

```
$ uv run pytest -q            # = make test；不带 --cov；范围 = 全库
6645 passed, 31 skipped, 99 warnings in 197.75s (0:03:17)
```

对账四件：

- **passed 6645 与格 5-B 那通逐字相同**，即**本格对默认门禁一条用例都没有加也没有减**——
  新增的 17 发全部住在 `*_mysql.py` 的文件级 skip 后面。这正是这一档应有的形状：
  它把真库读数交给**愿意跑它的人**，而不是把 5 秒的往返塞进每个人的门禁。
- **skipped 30 → 31**，增量一枚可点名：`tests/test_api_audit_mysql.py` 的模块级 skip
  （话术逐字沿用同族那句「集成测试需显式开启：`RUN_INTEGRATION=1`（且 `MYSQL_*` 指得到一个真 MySQL）」）。
  **别拿 `collected − passed` 推 skip**（规矩 24）：模块级 skip 不进 collected，这一枚只在 `-ra` 的
  skip 明细里看得见。
- **warnings 99 → 99**：同命令、同范围、同样不带 `--cov`，三件事齐备才比得动。
- **秒数** 相对格 5-B 那通 217.12s 不可比，**不作结论**。本档自己也量到同一棵树两通
  **三个计数逐字相同而秒数 181.35 / 197.75**（两通之间只隔三行 docstring）——
  规矩 24 那句「把秒数变了读成回归是成本最低的一种错」在同一天第二次兑现。
- **coverage 本格不报**：要报就得按规矩 24 独占工作树重跑两通，属整轮收口那一格。
  本格 `src/` 侧**只有 docstring**，Python 行表里新增的可执行单元是**零**——
  这一点由 `ruff format --check` + `mypy src`（212 份源文件，Success）两侧合起来兜，
  而不是由覆盖率数字兜。

### 4. 本格写下又被现量否证的句子

- **「尾随空格会被排序规则吃掉」是推理不是读数**：初稿据此把 `reads.py` 口径五那句
  「尾随空格的下场是空页」读成「靠折叠兜住」。NO PAD 现量把它推翻——**结论仍成立，理由换成
  「库里可能有带空白的行而原值匹配不到」**。已就地回填 `reads.py`（§6 第 2 条）。
- **「本档要新证的主要是一件」被否证**（§0 表第三行）：`audit_log` 无 ENUM、无软删列只说明
  **本表**没有载体，而这一档的闸与外键都跑在**别的表**的这两种列上。写欠账时把「本面无载体」
  误写成「本档价值有限」，是一句会让下一格不去跑的话。
- **「`key_len=8` 说清 `created_at` 没参与」是**本格自己初稿**写下的归因，被 M2 当场否证**：
  把排序键换成 `created_at.desc()` 之后 `key_len` **逐字不变**（它只量**定位前缀**），
  变的是 `Extra`。所以那一发真正承重的是第四格断言（filesort），第三格只钉「定位前缀 = `tenant_id`
  一列」。已改测试的 docstring 与断言话术，并把「别拿 key_len 当证据」回填进 `reads.py` 口径二——
  **这一格是本册「为一个还没跑的量具编一句因果」的第二发**（第一发是格 4-B 那条漏行反例的序）。
- **R5c 的靶子最初是错的**：写的是「`role='auditor '` 折成空串」，现量它**根本不被拒**且落成
  成员 `auditor` 并**被闸放行**；真折成空串的是成员外串 `'auditors'`，且**需要摘掉严格模式**才写得出。
  靶子换成两枚（`'auditors'` 折空串、`' auditor'` 吃 1265 作正对照）。**若不现量就把初稿钉成断言，
  这一发会以「库不给那个下场」的形状常红，而下一位会去改断言。**
- **`Session.exec_driver_sql` 不存在**（SQLAlchemy 2.1.10 实测 `AttributeError`）：那枚方法在
  `Connection` 上。按 `Session` 的记忆写就当场炸，改成 `book.make().connection()` 后拿到计划。
  与本仓既有那条「`Session` 无 close 类事件也无 `__del__`」同族——**2.1 的 `Session` 面比 1.4 窄**。
- **规矩 12 那句「同一台库、两根客户端管子两个数」第二次现量，且这次在字符串比较上**：
  `mysql` 命令行回 `@@collation_connection = latin1_swedish_ci`（**PAD SPACE**），
  于是 `'a'='a '` → **1**；应用那条连接（`utf8mb4_0900_ai_ci`，NO PAD）→ **0**。
  同一条结论（R2b）用 CLI 量会得到**反向读数**，而 CLI 恰恰是人排查时先摸的那根管子和口令来源。
- **「一次探针把某台库的自增推到溢出」这句我没能核实是哪一台库**：因此 §5 只写「本档写作过程中的
  一次探针」而不点名。当日可复现的前置与判据是各库 `audit_log` 的 `auto_increment`
  （`docker exec kb-mysql sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -uroot -N -e
  "select table_schema, coalesce(auto_increment,0) from information_schema.tables
  where table_name="audit_log" order by table_schema"'`）→ 主栈 `kb` / `kb_p7r2` / `kb_p7r3` 皆 **1**、
  `kb_p7r4` **51**；一次性栈 `kbp8w-mysql` 的 `kb` **46**。**「没有一台现在被钉住」是今天的读数，
  不是「不会再发生」**：写成功一次 `BIGINT_SIGNED_MAX` 就把这张自增表推到溢出（此后不带 id 的写撞
  1467，只能改 `auto_increment` 恢复），所以本档**刻意只发失败那一枚**（1264，它不改计数器）。
- **「`information_schema` 的 `column_default IS NULL` 不等于没有默认值」这条规矩 11 同族事实，
  在本表方向相反**：NOT NULL 的 **ENUM** 列有隐式默认（成员表第一个）所以省列不报错，
  而 NOT NULL 的 **JSON** 列没有默认、省列撞 1364。**同一句判据在两种列上给两种下场**，
  所以那条规矩只能按列型说，不能按「`column_default` 是不是 NULL」说。
- **「五枚串列」是数错的，实际六枚**：模型里 `String(` 现量 6 处（`request_id` / `action` /
  `target_type` / `target_id` / `ip` / `user_agent`），而循环断言从一开始就是六枚全跑——
  写下的是「五」，跑的是「六」。判据 `grep -c "String(" src/kb/db/models/audit.py` → 6。
  本册 §1 的表因此按现量写。

### 5. 未验 / 在册（别读成已验）

- **计划读数与两件事绑定**：库版本（8.4.13）与统计量规模（400 + 200 行）。
  5 行时优化器**确实**改挑主键倒扫——那是本机现量而不是设想。换版本、换数据量，这两发**该红**，
  红话指向「重读口径二」而不是「改读端」。
- **这一档不证 HTTP 面**：信封、422、`pattern=r"\S"`、`ActorDep` 接缝全在
  `tests/test_api_audit.py`（替身级 75 发）里钉，本档一条都不重复。
  **真进程栈与真浏览器两档仍欠**（格 5-A / 格 5-B 那两笔未销）。
- **时区那一格只量了形状**：全仓零处设 `time_zone`（判据 `grep -rn "time_zone" src/` → **0**，不止连接层），
  本机不偏是容器 `system_time_zone=UTC` 的**运气**。生产机若偏，`created_at` 整段平移
  而界面按 naive UTC 渲染——**这一格没有任何闸**，属部署事实。
- **`user_agent` / `ip` 两列的真值通路未量**：本档造的行由服务层写，`ip` / `user_agent` 恒空
  （只有 `api/auth.py` 那一族填它们，而它需要真请求）。R1b 量到的是列形不是内容。
- **折叠并键在真数据上今天零枚**（§2 末条）——登记为**未挡且未撞**，不是已缓解。
  要挡只有两个候选位置：`main.py` 生成 `x-request-id` 时折小写，或在读侧对 `request_id` 做
  `binary` 比较——**两处都会改动既有契约**（前者改对外关联键的可见形状，后者改索引可用性），
  本格只把它的**可达性**钉成断言，取舍属下一格。
- **不发成功的那一枚越界写**（R5 的理由），因此「写成功 `BIGINT_SIGNED_MAX` → 后续 1467」这条链
  在本档**只有文档没有用例**：它是一次性事故，钉进常驻档会让每跑一次就要修一次计数器。

### 6. rules 与 docstring 回填（四处，2026-12-20）

| 位置 | 改成了什么 | 为什么必须改 |
|---|---|---|
| `.claude/rules/http-entry.md`「审计账的 HTTP 读端」状态行 | 那一整段（原本把这档记成未跑、只点名一件预期能新证的事）换成已交付读数 + 四件新证（折叠更宽 / NO PAD / `user.role` 三档 / 两条计划） | 那句是**假话句**（无日期锚点、读者按当下读），按本仓「假话句当场改」的口径同批改；**更正里只写转述、不抄回原句**，否则复扫那条 grep 会抓到更正自己 |
| `.claude/rules/evaluation.md` 末节那条在册项 | 把「两档均未跑」那半句拆成三半：**真 MySQL 已跑**（17 发并指向本格）、真浏览器与真进程栈仍欠；同批把上一格那句「交的是读端，不是管理端看得见的视图」随格 5-B 改口 | 同一族——它跟着格 5-A 的状态词写，而那一句在格 5-B 之后已经两半过期、只剩半句为真。**活文档里不留被否证的原句字面量**，复扫才不会被更正自己抓到 |
| `CLAUDE.md` 规矩 12 | 把「同一台库、两根客户端管子两个数」那条的射程从 **rowcount** 放宽到**「同一句 SQL 可以有两个答案」**，并附本格的 `'a'='a '` 两档读数 | 那一格现量的是**第二次**，而这次落在比较语义上：原句只讲 rowcount，下一位拿 CLI 复核一条字符串谓词时会以为「管子只影响行数」。放宽的同时把两枚测试文件都点名，避免两处读数各自漂 |
| `src/kb/services/audit/reads.py` 三处 docstring | 口径二：撤掉「未验项」并**收回主键倒扫那句预测**，附「别拿 `key_len` 当证据」；口径五：加 NO PAD 与折叠那条**方向相反**的库侧事实；`read_request_trail`：加计划读数与两枚锚 | 那三句都是「以推理冒充读数」的形态；读数到手后原句要么假要么误导。**指针一律走路径 / 小节名 / 测试函数名**（规矩 25） |

## 格 7 · README 的演示资产（2026-12-20，用户点的题：「补充 README 演示资产：一组真实截图 / 一段录屏 / 一条 curl 直达的答案流」+ 追加裁定「演示资产排在 readme 的第一项」）

> **这一格交的是资产不是判据**，而它仍然产出了本册目前唯一一处代码改动。
> 用户 2026-12-20 的三项选择（AskUserQuestion）：截图 + 短录屏**都入库**、沿用现成 P8 隔离栈世界、
> **八面各一张 + 录屏走问答主链**。追加那句「排在第一项」改变的是 README 结构，不是资产内容。
>
> **为什么这一格值得记**：它是本册第一次**让界面真的跑起来给人看**。四道前端对拍闸全是「读源码文本」型，
> 它们全绿的同时，屏幕上正挂着一句从 2026-12-18 起就是假的话（§4 第七发）。**「替身级」与「人看一眼」
> 之间隔的不是工程量，是一层没人跑过的东西。**

### 0. 世界与前置（这批资产唯一的出处，别按「开箱就有」读）

| 项 | 读数 |
|---|---|
| 服务 | 本机 `uvicorn kb.main:app --host 127.0.0.1 --port 8010`，env 走 `/tmp/kbp8w-run.sh` 那套配方 |
| 身份档 | `IDENTITY_SOURCE=session`（截图与录屏都走真登录，不是身份头） |
| 租户 / 用户 | `p8web` / `webadmin`，`whoami` 回 `tenant_id=14` `user_id=37` `role=super_admin` |
| 知识库 | id 14「测试企业」，星河十份制度文档、135 块 |
| MySQL | 容器 `kbp8w-mysql`（镜像 `mysql:8.4`，宿主端口 13348），库名 `kb` |
| Milvus | 容器 `kbp8w-srv-standalone-1`（v2.6.8，宿主 19540），集合 **`kb_p8w_chunks`** |
| 模型 | 生成 `qwen3.8-flash`，嵌入 `qwen3.7-text-embedding`（真百炼，同一把 key） |
| 前端 | `KB_WEB_DIST=frontend/dist` 同源挂载，`make frontend-build` 现产 |

**卡点不在服务，在集合名**：用户手上那两台（8000 / 8001）打 `/v1/search` 回
`retrieval_unavailable: kb_chunks`，第一反应是「索引坏了」——现量根因是 `MILVUS_COLLECTION`
默认 `kb_chunks` 而数据在 `kb_p8w_chunks`（135 行，与 MySQL 那 135 块对齐）。
所以**那台库没坏，是两台服务在找一个空集合**。本格因此**不动用户的服务、不改代码**，
另起 8010 带对集合名（见 §5 末条对「这台要不要留」的处置）。

### 1. 交付清单

**入库的资产**（`docs/demo/`，新目录，12 份文件约 1.6 MB；判据 `git check-ignore -v docs/demo/01-login.png docs/demo/walkthrough.mp4` → **exit 1**，未被忽略）：

- 11 枚 PNG：`01-login` / `02-shell` / `03-chat-streaming` / `04-chat-answer` / `05-chat-cites` /
  `06-qa-history` / `07-kb` / `08-documents` / `09-acl` / `10-audit` / `11-audit-trail`
- 1 枚 `walkthrough.mp4`：25.44s、1280×800、H.264 / yuv420p / 无音轨 / `+faststart`、359,688 字节
  （源片是 Playwright `recordVideo` 的 webm 2,041,827 字节，`ffmpeg -c:v libx264 -preset slow -crf 27` 转码）

**文档四处**：

- `README.md` 新增 `## 演示`，**排在 `## 目录` 之前**（用户裁定），内含三节（八个面的图 / 录屏 /
  curl 答案流）+ 一段「**这一节不证明什么**」（收口时六条，**追加站外副本那一发之后是七条**）；
  `## 目录` 因此落在演示之后，条目仍是 14 条**不含演示**——
  这是那句裁定的直接形状，别读成「目录漏了一条」
- **追加一发（同日，用户三次转向：给 B 站链接 →「用 video 标签嵌入啊」→ 给出 `[![封面](图)](链接)` 那个格式）**：
  录屏小节最终长成 `docs/demo/walkthrough.mp4` 定为**仓内正本** + **B 站封面图链接一发** + 同页文字链接一发。
  **中间那次 iframe 已撤**（§4 第 12 行）。用户给的原始 URL 含 `?vd_source=` 追踪参数，
  **入库时剥掉**——那枚是来源归因的会话标识，不是视频标识，留着等于把别人的访问上下文写进仓库。
  **封面图复用仓内 `04-chat-answer.png`，`docs/demo/` 仍是十一枚 PNG + 一枚 mp4，零新增二进制**——
  这句要写死，否则「README 用了封面」会被下一位读成「demo 目录里少了一份文件」。
  「不访问网页」这条指令同时决定：B 站页面上的任何元数据（标题 / 时长 / 发布日期）**一律不写进 README**，
  此前经 curl 拿到的那三枚读数按未复验处理（§4 第 11 行）。
  **规矩 25 三形状只跑新增行**（逐字：`git diff HEAD -- README.md | grep -E "^\+" | grep -oE '\.py:[0-9]+' | wc -l`，
  另两形把 `\.py:` 换成 `\.md:` / 换成裸 `:[0-9]+` 并接 `sort | uniq -c`）→ **0 / 0 / 0**：
  那一发加的 URL、BV 号、`[![…](…)](…)` 形状里没有一个数字紧跟冒号。
  **口径要点名**：这是**新增行**那一档，与上面 §2 那两通（全树 / 全 diff）**不是同一条管道**，
  三组数不可互相顶替，也别拿它们做差——那正是 §2 末条「停手不追」挡的那件事。
- `README.md`「现在能跑什么」两行改口：审计账那行「真 MySQL 未跑」→ **已真跑 17 发**（格 6 的账，
  本格只是发现它一直没被回填），八面那行「真浏览器未跑」→ 有「人看一眼」的读数且**明写它不是验收**
- `README.md`「文档地图」新增一行：演示资产的 canonical 是 `docs/demo/`，**门禁那一格写「无，且结构性不会有」**
- `CLAUDE.md` 现状段新增格 7 一段 + 「界面只到替身级」那条补一句同族现量代价；**该段那句「被现量否证的八句」已摘掉枚数**
  ——本格在收口自查里又添两发，枚数是计数债而这一处没有闸读它
- **收口自查的一改口**：`README.md`「八个面」表格里**五行图注重写**（03 / 04 / 07 / 08 / 09，逐条见 §4 第 9 行），
  表格行数不变（976 行一字未涨），**资产本体零改动**——坏的是散文不是像素，所以不必重拍

**代码一处（本格唯一的 `src/` 外代码改动，零逻辑）**：`frontend/src/features/chat/ChatPage.vue`
头注第 1 条与模板那枚 hint 各改一句（§4 第七发）。改完 `make frontend-build` 绿，
**11 张图与录屏全部按新产物重拍重录**——发出去的资产里不许留一句假话。

**不落库的量具**（按本仓口径，探针类一次性脚本走 `/tmp`）：
`/tmp/kbdemo/capture.js`（`shots` / `video` 两通）、`capture2.js`（第二通截图）、
`probe-dom.js`、`probe-answer.js`。**代价点名**：换机不可复现，本格 §0 那张表就是它唯一的记录。

### 2. 判据与现量（每条都跑过，跑在终树上）

- **三形状复扫本格新增行**（规矩 25）。判据逐字（三种形状**必须同时跑**）：
  `git diff HEAD -- README.md | grep -E "^\+" | grep -oE '\.py:[0-9]+' | wc -l`，
  另两形把 `\.py:` 换成 `\.md:` / 换成裸 `:[0-9]+` 并把 `wc -l` 换成 `sort | uniq -c`。
  跑在**定稿树**上：`.py:NN` → **0**；`.md:NN` → **0**；裸 `:[0-9]+` → **15 枚**，逐条读全是
  JSON 字段值（`:129` / `:1240` / `:2108`×2 / `:29` / `:39` / `:75` / `:20` / `:21` / `:9` / `:1` /
  `:1011776668731441736`）与 `:8010`×3（curl 端口），**没有一枚是坐标**。
  **同一管道跑全 diff 六份**（`README.md` / `CLAUDE.md` / `docs/**` / `.claude/**` / `frontend/**`）是
  **0 / 0 / 47**：多出的 32 枚逐条读是钟点串（`:03` / `:15` / `:18` / `:37` / `:57`，来自
  `04:37:15` 一类的渲染时刻）、`<masked:21 chars>`×4 与其余 JSON 字段值，同样零坐标。
  **两通都是改口数**，且各有成因，别合成一条：
  ① README 那一半第一稿记的 **13 是短的**（真 15）——列「逐条读全是」时按「像不像坐标」筛，
  而不是按管道输出逐条抄，于是 `"number":1` 与 `"ordinal":9` 被眼睛跳过了（见 §4 第 10 行）；
  ② 全 diff 那一半从 36 涨到 47，**涨的主要是本节自己**：把「逐条读全是 `:129` / `:1240` / …」
  这份名单写进台账，就等于让判据抓到它自己要排除的东西——规矩 25 那条「关于行号的行号」
  的自指族，**这一格是它第一次落在冒号复扫上**。
  **本行自己就是下一次上涨的原因**：把上面这份名单再抄一遍，同一管道就跑出第三组数（47 → 58，
  涨的全是 `` `:129` `` 这类被反引号包起来的名单项）。故这两通数**不是常数也不是回归指标**，
  要按 §2 开头那条逐字管道现取——**停手不追**，此处不再改口。
  **这一族比既往多出一个新形状**：JSON 帧里的字段值天然长成 `:NNN`，
  而演示节**必须**贴真帧——所以它是**结构性会稳定复现的假阳性**，不是本轮没清干净。
- **curl 答案流的帧形状**（`grep "^event:" | sort | uniq -c`，原始捕获 2,260 字节 / 42 行）：
  固定管线那一发 = **1 `meta` + 12 `delta` + 1 `done`**；agent 档那一发 = **1 `meta` + 1 `done`，
  `delta` 恒 0**。`meta` 先回（`session_id` / `message_id` / `model` / `acl_version` 四键），
  `done` 的 `is_degraded:false` + `degraded_codes:[]` + 5 条 citations。
- **`audit_log` 的写者名单**（判据 `grep -rn "record_auth_event(" src/kb --include='*.py'` →
  定义 1 + 调用 2（`api/auth.py` 登出、`services/auth/login.py` 登录）；
  `grep -rn "ledger" src/kb --include='*.py' | grep import` → 唯一消费方 `services/agent/nodes.py`）
  = **两族写者、三个调用点**。库侧对拍：`select action, count(*) from kb.audit_log group by action`
  → `auth_login` 36 / `agent_tool_call` 1，**固定管线问答零行**。
- **`GET /v1/whoami` 的 `data` 键集现量**（真票直打 8010）：
  `dept_count` / `display_name` / `label_count` / `ref_count` / `request_id` / `role` / `tenant_id` /
  `user_id` 八枚，**不含 `expires_at`**——这是顶栏那枚「会话到期：未知」的数据源事实，
  与 `AppShell.vue` 头注自陈的那条一致（不是 bug）。
- **录屏末帧抽帧复核**：`ffmpeg -sseof -2 -i <mp4> -frames:v 1` 出来的是
  `agent_tool_call` 的轨迹页（编号 53、`tool · kb_search`、第 1 步 · 这一跳成 · 982 ms ·
  `query=<masked:21 chars>`），**不是**上一通那个落在 `auth_login` 的结尾。
  转码后再抽一次，与原片逐格一致。
- **图注逐张读回**（本格收口时补跑的一发，判据是**人眼**：把 `docs/demo/*.png` 逐枚 Read，
  与 `README.md`「八个面」表格那一行的说明对注）——**11 枚里五枚不符**（03 / 04 / 07 / 08 / 09，
  逐条与成因在 §4 第 9 行）。**这一发没有闸，也不可能有**：它比的是像素与散文，
  而仓内四道前端闸连 `.vue` 都不执行。**可复用的不是「要检查图注」这句正确的废话**，
  而是它底下那条：**读过代码对「画面上是什么」零证明力**——空表、混排、视口线以下这三类
  只在**那一格世界**里存在，代码里根本没有对应的东西可读。
- **`make frontend-build`**：`vue-tsc` + `vite build` 绿，3286 modules，产物
  `index-reC6sYO_.js` 1,090.66 kB / gzip 349.27 kB（chunk 体积告警是既有的，不是本格引入）。
- **浏览器侧唯一一枚 console error** 是 favicon 404（在册的既有观测噪音），`requestfailed` 零枚。

### 3. 基线读数

```
$ uv run pytest -q            # = make test；不带 --cov；范围 = 全库
6645 passed, 31 skipped, 99 warnings in 198.83s (0:03:18)
```

- **passed 6645 / skipped 31 / warnings 99 与格 6 那通逐字相同**：本格**零 Python 用例增减**
  （改的是 `.vue` 与四份文档 + 12 枚二进制资产，Python 行表里新增可执行单元为零）。
- **秒数 198.83 vs 格 6 的 197.75 不作结论**（规矩 24 同族第三次）。
```
$ make test-cov               # 带 --cov=src/kb；范围 = 全库；跑在已提交的终树 3858fad 上
6645 passed, 31 skipped, 165 warnings in 238.44s (0:03:58)
TOTAL                          17251    393    98%
```

- **coverage 那一档本格原写「不报，属整轮收口」——2026-12-20 由用户手动跑掉，本格据此改口。**
  这一改口要连带点名三件事：
  1. **`TOTAL 17251 stmts / 393 miss` 与格 5-A 那一通逐字相同**，passed 6645 与格 5-B / 格 6 逐字相同，
     skipped 31 与格 6 逐字相同。三格合起来给 `src/kb` 的行表**新增零语句**——格 5-B 纯前端、
     格 6 那 17 住在 `tests/` 且全在 `RUN_INTEGRATION` 后面、格 7 零 Python。
     **所以「两通数一模一样」不是巧合而是必然**，它同时是一次**反向对账**：如果这三格里有任何
     一格真动了 `src/` 的可执行单元，这张表必然变；没变就是「没动」的证据，而不是「测不出来」。
  2. **warnings 165 与不带 `--cov` 那通的 99 不可比**（规矩 24 同族：`--cov` 改变对象回收时机，
     多出的是 `ResourceWarning`）。两通各自成立，**跨通比它就是比一套没定义的口径**。
  3. **这一通的前置比本册此前任何一通都干净**：跑在**已提交**的 `3858fad` 上、`git status` 空、
     跑期间没有任何写者动树（格 7 之后本册零改动）。**别把这句写成「本册第一次独占工作树」**——
     格 3 那一通就自陈「两通各跑一次且独占工作树」，而它仍量出 `403 miss` 那个中途读数
     （成因是「最后 8 发零件用例尚未写下」，即**树独占而内容未定稿**）。
     这一格真正新的不是「独占」，是**独占的是一棵已经 commit 的树**：两件事不是一件事。
     另点名一句口径：**这一通是用户手动跑的，不是本格跑的**——本格只读它的输出文件，
     所以命令、`--cov`、范围三件事按用户输入原样登记，无法复述当时的环境变量。
- **本格 `src/` 侧一字未动**，这一点比格 6 更强（那格还有三处 docstring）。
- **上面那通是 §4 第 9、10 两发改口之前跑的，改口后没重跑**——这是**明知故犯的一次不重跑**，
  理由要点名：那两发改的是 `README.md` 表格五行与两份台账，**Python 可执行单元与 `.vue` 一字未动**，
  而规矩 24 要求基线通独占工作树，在一棵仍在写的文档树上重跑只会得到同一张行表的第 N 个读数。
  仓内**唯一读 README 的那档**单独跑了：`uv run pytest tests/test_config.py -q` → **87 passed**（0.60s）。
  故本格交付树上「全库 6645」这句的证据树**比 diff 早两发**，引用它时要带这一句。

### 4. 本格写下又被现量否证的句子

| # | 当时写的 / 当时以为的 | 现量 | 代价 |
|---|---|---|---|
| 1 | 「8000 上 `/v1/search` 回 `retrieval_unavailable`，索引那一半坏了」 | 根因是**集合名**：服务用默认 `kb_chunks`，数据在 `kb_p8w_chunks`（135 行）。库没坏，是两台服务在找空集合 | 差点去「修」一条没坏的链路；改成另起 8010 带对集合名，**不动用户那两台** |
| 2 | 「`button:has-text("发送")` 超时 ⇒ 按钮没渲染或被禁用」 | DOM 实测 `<span>发 送</span>`——**antd-vue 在两字中文标签里插空格**（`登 录` / `刷 新` / `退 出` 同；四字串 `按条件读` / `展开引用` 不插） | 选择器改走类名 `.ant-btn-primary`；这条进了 `rules/web.md` 新节 |
| 3 | 「等 `.answer__markdown` 出现再拍，就是流式中间态」 | **03 与 04 两张图 MD5 相同**。原因在 `AnswerDoneBlock.vue`：`streaming === true` 时 `richHtml` 刻意是 `null`，富文本只在落定后挂载——**等它 = 结构性拍不到中间态** | 重拍一通；改成等 `.answer__text` + 按字数轮询 + 断言「展开引用」还没在场，交出 `{chars:57, already_landed:false}` |
| 4 | 「审计列表没有通向轨迹页的入口」 | 入口在（每行「看这一次」）。坏的是**我的判据**：列表行文本里**没有 32 位 `request_id`**，按行文本正则扫恒 null，而恒 null 的脚本**静默跳过那一格不报错** | 改深链到 agent 那一发的关联串；「扫不到就跳过」这种形状本身被登记为危险 |
| 5 | 「录屏结尾落在 `auth_login` 的轨迹页 ⇒ 动作名过滤没生效」 | 过滤那一步**当时根本没写进脚本**：上一发 python 补丁 heredoc 抛 `SyntaxError: keyword argument repeated: encoding`，**补丁没落盘，我按『已经改过』又跑了一通** | 白跑一通 24 秒录屏 + 一次转码。教训是**改量具的补丁要当场读回验证**，别拿「我刚刚改过」当证据 |
| 6 | 「顶栏『会话到期 2026-12-21 04:37:15』比现在晚 8 小时，是时区 bug」 | `whoami` 的 `data` 八枚键里**没有 `expires_at`**，那一格只活在登录那一发的响应里（`AppShell.vue` 头注自己写了）；而那个时刻是 naive UTC 被**正确**渲染成本地时刻 | 差点去「修」一根本来就对的管子；判据改成拿库里原始串对一次 |
| 7 | 「问答面那句『本界面没有历史读端』只是措辞旧了」 | **它是假话句**：`GET /v1/qa-sessions/{session_id}/messages` 自 2026-12-18 在场，而侧栏「历史会话」就在同一屏左边——**四道前端闸全绿**。头注那句「服务端没有读会话消息的端点」同批为假 | 本格唯一的代码改动；改完重拍全部资产。**并登记一句更硬的**：改口之后**仍然没有闸**钉它，文案一类不在任何闸射程内 |
| 8 | 「审计账看得到每一次问答」（我写进 README 初稿的原话） | 那一库里 `audit_log` 只有 `auth_login` 36 + `agent_tool_call` 1，**固定管线问答零行**——写者只有两族，问答不落审计账 | README 那句改成「审计账不等于问答账」并点名第 10 张图看不到第 4、5 张那一发；**要不要补是独立一格**（§5） |
| 9 | 「图注是抄代码写的，代码我读过，所以图注不会错」 | 逐张把 11 枚 PNG 读回对注，**五格与像素不符**：09 写「主体行 + 名册富化（`user:3` 账面串）」而实拍是**空账面**（「这篇没有显式授权」）；08 写「选中知识库后的文档行」而过滤器停在「全部知识库」、两库混排；04 写「元信息格」而那一格在 800px 视口外；03 只写「引用按钮还没在场」，漏掉画面上真正的那件事——流式中的正文是**未渲染的原始 markdown**（`###` 与半截表格行）；07 轻一档——它写「归档库也在列表里」，那句是**页头的判定**而这一屏两行都是「启用」，把判定抄成画面。**坏法分四级**：说库里没有的（09）、说与世界相反的（08）、说在这屏而其实在视口线以下的（04）、
把页头的判定抄成画面的（07），外加「不算错但白拍了一张」（03——它没写画面上唯一新的那件事） | 五处当场改口。**这一发的读数不是「我粗心了」**，而是一条可复用的判据：**代码读的是契约，像素读的是那一格世界**——空表、混排、折叠线以下，都是代码里根本不存在的东西，所以「读过代码」对图注零证明力。图注只能由**看图**写，不能由读组件写 |
| 10 | 「三形状复扫 README 是 13 枚，逐条都读过，全是字段值」 | 同一条管道在**同一棵树**上重跑回 **15**：漏掉的是 `"number":1` 与 `"ordinal":9`。管道没变、树没变，变的是我列名单时**按「像不像坐标」筛**而不是按 `uniq -c` 的输出逐条抄——**「逐条都读过」这句自陈恰恰是它没被逐条读过的证据** | 改口为 15 / 47，并把判据**逐字**写进 §2（第一稿只写 `grep -oE ...` 带省略号，那等于让下一位重新发明一套过滤法并得到第三个数）。顺带现量一族新自指：把那份冒号名单抄进台账，判据就抓到它自己要排除的东西——规矩 25 的「关于行号的行号」那族**第一次落在冒号复扫上** |
| 11 | 「B 站那发我 curl 过页面，标题 / 时长 / 发布日期都核实了，所以能写成事实」 | 那三枚读数的唯一出处是**用户下「不要去访问网页」之前**我经本机代理对该页打的两发只读 GET；指令一到，**这条取证路子当场关掉，读数不可复验**。所以 README 里那句「同一份素材」只能按**未复验**登记，B 站的元数据一字不入库 | 一处手法被禁：**结论的证据如果只能靠访问外部页面拿到，它在本仓就不可复现**——要么把证据抄进仓内（我们不这么对待第三方站），要么降级成未验项。本格取后者 |
| 12 | 「用户要 video 标签嵌入，而 B 站嵌不进 `<video>`，那就给他官方 `iframe` 播放器」 | 形状是**对的**（B 站地址是一页 HTML、`<video src>` 播不了），**落点是错的**：本 README 的主读者在 GitHub，而清洗器不吃 `iframe`——那一格在目标平台上**整块不渲染**，等于写了一发只有本地才看得见的东西。用户随即给的 `[![封面](图)](链接)` 才是要的形状：只用 `<a>` 与 `<img>`，不赌平台允许什么标签 | 撤 iframe、改成封面图套链接 + 同页文字链接。**这一发的教训不是「iframe 不行」**，是**「嵌什么」要先问「在哪个平台上被读」**——同一份素材在 GitHub / 自托管文档站 / 本地渲染器上有三种可见性，选标签前先点名读者站在哪 |

### 5. 未验 / 在册（别读成已验）

- **这批资产零门禁，且结构性不会有**：二进制资产没有断言可写，量具不落库。
  所以「README 里的图与代码同批」这句话**没有任何强制力**——界面改了而图没改，不会红。
  唯一缓解是 `README.md`「文档地图」那一行把它登记成**无闸的 canonical**。
- **三组编号不是同一次运行**，别读成一次：curl 那发是 `session_id 39 / message_id 129`，
  截图那通是「会话 50 · 问题行 151」，录屏那通是「会话 51 · 问题行 153」。
  每一组各自真实，`README.md` 的 provenance 段讲的是**同一座世界**而不是**同一发请求**。
- **真浏览器那一档只到「人看一眼」**：单视口（截图 1440×900 / 录屏 1280×800）、零断言、
  无响应式与无键盘路径。**它不构成任何 `*_server.py` 档的读数**，也不改变「界面验收只到替身级」那句。
- **固定管线问答不进审计账**——本格量到的是**现状**，不是「已缓解」。它决定
  「审计账能不能当问答账读」这一整件事，与 CLAUDE.md 在册那条「问答面没有通向轨迹页的入口」
  是同一族的两半（一半缺写、一半缺链）。补哪半、要不要补属独立一格，本格只登记不裁决。
- **agent 档零 `delta` 是现量到的行为，不是契约**：两发读数（一发固定、一发 agent）撑不起一句
  「agent 档不分帧」。收口它要么进 `docs/api.md` 的流式问答小节，要么写成用例钉住——**两条都没做**。
- **`ChatPage.vue` 的改口没有闸**：`tests/test_frontend_*` 四道闸拍键集与调用点字面量，**不拍文案**。
  下一次有人把那句改回去，不会红。
- **演示世界是 2026-12-18 灌好的那套**，不是每次重灌。库里 `qa_session` / `qa_message` 已因本格的
  重拍重录多出若干行（`audit_log` 的 `auth_login` 从 30 涨到 36）——**它是被这批资产写过的**，
  引用它此前的读数要按「本格动过它」对待。
- **入库前跑过一发脱敏复核**（判据：`ffmpeg -ss <t> -i docs/demo/walkthrough.mp4 -frames:v 1`
  按 1.5 / 2.5 / 3.5 / 4.5 秒抽帧，逐张 Read）——**录屏里登录那一段口令是掩码点**，
  明文的只有租户 `p8web` 与用户名 `webadmin`（两者本来就写在 README 的 provenance 段里，
  不是凭据），**零 cookie / 零 token / 零上游 key**；11 枚 PNG 里 `01-login` 是空表单，
  另十枚在登录之后。**代价点名一句**：掩码点的**长度**是可见的（约四十点），
  所以「录屏不泄露口令」这句只对**口令值**成立，不对**口令长度**成立——那枚演示口令是
  一次性栈的、随容器一起作废，故本格判定为可入库；**换成任何长期账号的录屏，这一格要重判**。
- **README 从此有两条不受任何闸保护的外发依赖**（B 站封面图那一发链接与文字链接，指向同一页）：
  那页被删、被转码、被地区限制、账号注销，`make test` 一字不红——**仓内没有任何东西**
  钉第三方站点的可用性，也不会去钉（钉它就等于把 CI 挂在别人身上）。缓解只有一条结构性事实：
  **`<video>` 的 src 是仓内路径**，正本随仓库走，站外那两发坏了演示仍然看得成。
- **那一节的三句平台判断是未验项**：「B 站地址是 HTML 而非媒体流」「其直链带时效」、「GitHub 的
  markdown 清洗器不吃 `iframe`」都是按已知平台行为写的推断，**本仓没跑过任何渲染对拍，而取证那条路
  已被用户关掉**（§4 第 11 行）。README 里已就地标成「可被推翻的判断、不是读数」。**代价点名**：
  三句全对时那段免责文字略显冗长；任一为假时它是错的免责声明——**两个方向都不会红**。
  补它只需一次人工开页（GitHub 上看一次演示节的渲染），不是一格代码。
- **封面图与视频那一发不是同一张画面**：封面是落定后的答案屏（`04-chat-answer.png`），
  而录屏结尾停在工具轨迹页——**用复用换零新增二进制的直接后果**。所以「看封面知道内容」这句
  在这里只成立一半，别拿它当缩略图准确性对待；且**它不长成一张封面**（无播放键、无标题字）。
- **收尾处置**：8010 那台 uvicorn（pid 40177）与 `kbp8w*` 容器**仍在跑**，
  `/tmp/kbp8w.env` 与 `/tmp/kbp8w-webpw.txt` 是 0600 的口令文件、**不入库不外传**。
  停不停属用户动作（同「删库是用户动作」那条口径），本格不代删；README 与 `rules/environment.md`
  都没有替读者假定它还活着。

### 6. rules 与文档回填（六处，2026-12-20；后两格是本节收口自查补的）

| 位置 | 改成了什么 | 为什么必须改 |
|---|---|---|
| `.claude/rules/web.md` 新增「真浏览器脚本会先撞上的三枚 DOM 事实」一节 | 两字中文按钮插空格 / `.answer__markdown` 只在落定后挂载 / 审计行文本里没有 `request_id`，另附一枚「会话到期：未知是正确行为」 | 三枚都是**四道读源码文本的闸永远读不到**的形状：它们不判红不判绿，只让脚本静默等不到或等错。不写下来，下一次写 e2e 的人会重新中一遍（本格自己中了三遍） |
| `CLAUDE.md` 现状段 | 新增格 7 一段（含「唯一一处代码改动是 `ChatPage.vue` 两枚假话句」这一句） | 现状段是本文件唯一的轮次指针；不点格 7，下一位读者会以为阶段 2 第 6 项在格 6 就收完了 |
| `CLAUDE.md`「界面只到替身级」那条 | 补一句**同族第一次现量到代价**：四道闸全绿的同时屏幕上挂着假话，且改口后仍无闸 | 那条原先只论证「闸是读文本型」，是推理；今天有了读数，推理要换成读数。**别把更正写成新断言而不给证据** |
| `README.md`「现在能跑什么」两行 +「文档地图」一行 | 审计账那行按格 6 改口成已真跑（**本格发现格 6 一直没回填到 README**）；八面那行按本格改口并明写「不是验收」；地图新增演示资产行、门禁格写「无，且结构性不会有」 | 规矩 4 在 `rules/web.md` 那一格明写「另两处同批是 `CLAUDE.md` 现状段与 `README.md` 的面表」——本格动了界面状态词，四处就得同批。**留一句假话比多写一句贵** |
| `.claude/rules/web.md` 同一节末尾**另起一枚**（不动「三枚 DOM 事实」那个标题，因为它**不是 DOM**） | 「图注按像素写不按组件写」：空账面 / 混排 / 视口线以下三种坏法，加口径「代码读的是契约，像素读的是那一格世界」 | 前三枚的读者是写脚本的人，这一枚的读者是**写完资产写文档的人**。同一族（闸读不到、只会静默留假话），同一节比新开一节便宜 |
| `CLAUDE.md` 格 7 那句**摘掉枚数**（原写「被现量否证的八句」） | 改成「句子逐条在格 7 §4」并点名最后一发是图注那族 | 本格自己后来又添了两发，枚数当场变旧而**没有任何闸读它**——这正是本文件「别在本文件找基线数」那条的现行实例。**计数债要么带判据要么别写** |

## 格 8 · 运维快照读端 `GET /v1/ops/metrics`（2026-12-21，**阶段 3 第 9 项**的读端那一半；**回填件**——代码 2026-12-20 写完却从未进过 git，也没兑掉它对自己许的两张支票）

> **本格不在本册主语上**：格 1~7 的主语是路线图**阶段 2**，而这一格是**阶段 3 第 9 项**
> （「`/metrics` 等价运维出口」）。它登记在本册而不另开册，只因实现落在 2026-12-20（与格 5~7 同日），
> 先例是格 4 自己就标着「2026-12-20 由格 5 开工时回填」。
>
> **它同时是任务 3 的前一半**（2026-12-20 版 `resume/project-roadmap.md` 四·任务 3「把工作树修回绿，
> 并把门禁变成他人可复现的绿」）。任务 3 的立项句是「ops 那格当前把工作树弄红了」——**这句是假的**
> （§4 第 1 条）。真正的洞有三件，路线图一件都没写到：这一格对测试许了两张**空头支票**、整格**从未
> 进过 git**、全仓**零 CI**。前两件在本格，第三件登记在 `docs/progress/p8-round3.md`
> （那一册的主语是任务 1，所以那一格按「插进来的任务 3 格」写）。

### 0. 设计：补的是出口不是能力，五处「更省事的写法」各坏在哪

**能力早就在，缺的是投影。** 八张表（`ingest_job` / `knowledge_base` / `document` /
`document_version` / `chunk` / `qa_message` / `audit_log` / `user_session`）里躺着的行就是运维要看的全部
事实，零迁移零新依赖零新配置零新表。`core/observability.py` 的 P5 定案 8（只 emit、不建聚合器）
**一字未动**：那句说的是「别在进程里维护一份会漂的记忆」，不是「不许读账目行的聚合」。

五处刻意不选更省事写法的地方，每处指名它挡的是哪一种：

| 裁决 | 挡掉的写法 | 那个写法的坏法 |
|---|---|---|
| **第⑤区经 HTTP 恒 `instrumented is False`**，缝留在 `read_ops_snapshot(breaker=…)` 的调用点而 `api/ops.py` 不传 | 「顺手接进 `create_app`」 | 撞 `tests/test_api_wiring.py` 钉住的参数名集合（会红，故不是静默）；但**真正的代价是语义**——给 HTTP 进程装一枚 `CircuitBreaker` 会把「本进程的熔断状态」变成每副本各一份的读数，那是一次独立的行为改动，不是一次接线。`api/chat.py` 今天不构造熔断器、`services/agent/assembly.py` 明写默认 `None` |
| **`breaker.snapshot()` 走 `_view` 而不走 `allow()`** | 「复用现成的 `allow()` 读状态」 | `allow()` 有副作用：一次运维页面刷新就烧掉一枚桶的半开探测额度。纯度由两发锚住（行为版 + 结构版），另有「快照列的是**有记忆的桶**而不是被查过的桶」一发 |
| **`_OPS_READER_ROLES` 与 `_AUDIT_READER_ROLES` 成员相同而常量独立** | 「既然一样就共用一个常量」 | 共享的是**判定**（`guards._require_role`），不共享**裁决**：哪天要放开 `dept_admin` 看运维而不看审计，共用常量就会两处一起放开且没人报错。这是全仓第七枚角色闸，也是**第一次有两枚集合成员相同而常量分开**（判据 `grep -c "^_NOT_.*_MESSAGE = " src/kb/services/acl/guards.py` → 7） |
| **存量不折窗、流量才折窗**（`window_hours` 只作用第③④区） | 「五区统一按窗口收，看着整齐」 | 把「积压多少」折进 24 小时，一条排了三天的作业就从视图里消失了，而运维恰恰是要看它。界面文案因此不得把五区笼统说成「最近 N 小时」 |
| **有界读读满即抛 422**（第③区分位数必须读回原值，`MAX_OPS_LATENCY_ROWS`） | 「`limit()` 截一刀就好」 | 规矩 12 那一族：静默截断会把「最新 N 条的 p95」读成「全窗口的 p95」——那是本出口最像真话的一种假话 |

**零新提交点，且新文件不在配额表里正是想要的形状**：`tests/test_app.py::_COMMIT_QUOTA` 按
`.get(relative, 0)` 取值，`api/ops.py` 与 `services/ops/reads.py` 都不在表内（判据
`grep -n "ops" tests/test_app.py` → 0 命中），所以谁往读端塞一处 `.commit()` 当场红。
**别给它们补表项**（补表项 = 批准，读端不需要批准）——与「审计账的 HTTP 读端」那一格同一条口径。

**本格存在的另一半理由是那两张空头支票。** `src/kb/services/ops/reads.py` 有两处 docstring
（`_enumerated` 的逐格读数、`_summed` 的「两种非空形状来自两台引擎」）按文件名点了
`tests/test_api_ops_metrics_mysql.py`，而 `docs/api.md` 的 `unrecognized_status_rows` 那一行按
**测试函数名**引了 `test_the_status_buckets_cover_every_job_status`——写下那天起，**这三处指的都不存在**。
没有任何闸读得到这件事：全仓没有一枚闸枚举 `tests/` 下的文件名（判据
`grep -rEn "rglob|glob\(" tests/*.py`，命中全落在 src 根与服务包根上）。
**所以「文档指向测试」这种指针的强制力是零**，除非有人真的去跑一次 `grep`。这是本格交掉的东西，
也是 §6 把它写进 rules 的理由。

### 1. 交付清单：三提交，逐格点名

| 提交 | 内容 |
|---|---|
| `8c89a12` **feat** | `src/kb/api/ops.py`（238 行，五枚端点口径在模块头、逐键渲染而**不用** `dataclasses.asdict`）+ `src/kb/services/ops/{__init__.py,reads.py}`（读端 634 行）+ `guards.py` 第七枚闸 `require_ops_reader` 与 `_NOT_OPS_READER_MESSAGE` + `llm/breaker.py` 的 `snapshot()` / `BreakerBucket` 只读投影 + `router.py` 挂载 + `docs/api.md` 的 `### GET /v1/ops/metrics` 小节（含第⑤区那张表）+ 两枚机器闸同步（`tests/test_api_docs.py` 的 `_CALLS`、`tests/test_acl_role_gates.py` 的闸名单） |
| `1068fcc` **test** | `tests/test_api_ops_metrics.py`（45 发 / 36 函数，判据 `grep -c '^def test_'`）、`tests/test_api_ops_metrics_mysql.py`（8 发，默认 skip）、`tests/test_llm_breaker.py`（11 发 → 16 发） |
| 本格 **docs** | 逐处点名见下面 §6 那张表（`.claude/rules/http-entry.md` 新增一节并把 `src/kb/services/ops/**` 纳入 `paths:`、`reads.py` 口径六/七与 `_summed` / `_enumerated` 四处 docstring 回填（**零行为改动**）、`CLAUDE.md` 现状段 + 规矩 11 / 15 / 24 + 「仍在后面」两格、`README.md` 两行、`docs/progress.md` 索引行、`resume/project-roadmap.md` 两处、以及本册这一节自己） |

**替身档 36 发函数的承重格**（每行「它挡哪一种看起来更简单的写法」）：

| 发 | 挡的坏法 |
|---|---|
| `test_an_insufficient_role_never_reads_the_eight_ops_tables` | 「403 就是闸生效了」——它同用例内配一枚 `auditor` 作**正对照**，否则那组「八张表一次都没被读」的负断言会在闸整个没接的情况下照样绿（量具 `before_cursor_execute`；caplog 在本仓恒空） |
| `test_the_endpoint_writes_no_role_gate_and_no_query_of_its_own` | 「闸接在端点更直观」——按调用式扫端点侧**零命中**，判据与审计那一格同一 |
| `test_the_read_path_opens_no_commit_anywhere_it_touches` | 顺手 commit |
| `test_the_status_buckets_cover_every_job_status` | 新增一档 `JobStatus` 而读端漏数——**双向**求差（少列与多列都红），`docs/api.md` 按这个名字引它 |
| `test_the_service_turns_an_out_of_range_window_into_422` / `test_the_service_refuses_a_non_integer_window_with_a_bare_value_error` | 两支不同码互顶（规矩 10）：越界 → `ValidationError`（422），非 int → 裸 `ValueError`（→500，规矩 21） |
| `test_the_frozen_literals_still_match_the_source` | 403 话术在测试里逐字重抄而不 import——重抄是**约定**，那发对拍是它的闸 |
| `test_the_http_path_never_instruments_the_fifth_zone` | 把第⑤区那格「今天恒 False」写成实现漏接 |
| `test_a_tombstone_is_its_own_field_and_never_a_status_bucket` | 软删折进状态档（一列两义） |
| `test_the_open_tally_sorts_by_count_then_key` / `test_a_missing_reading_is_null_not_zero` | 开放集定序靠 dict 插入序；`null` 与 `0` 混同（「不适用」与「一条脏值都没有」是两件事） |

### 2. 判据与现量（每条都跑过）

```
$ uv run pytest tests/test_api_ops_metrics.py -q --no-cov
45 passed
$ uv run pytest tests/test_api_ops_metrics.py --collect-only -q | tail -1
45 tests collected          # 36 函数经三张参数化表展开成 45；我两次心算都算错（41、44）——现量才是量具

$ uv run pytest tests/test_llm_breaker.py -q --no-cov
16 passed                   # 此前 11 发对 snapshot() 零命中

$ RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=3306 MYSQL_USER=kb \
    MYSQL_PASSWORD="$(docker exec kb-mysql printenv MYSQL_PASSWORD)" MYSQL_DATABASE=kb_p7r3 \
    uv run pytest tests/test_api_ops_metrics_mysql.py -q --no-cov
8 passed                    # 连跑三通均 8 passed；秒数不作结论（规矩 24）

$ uv run pytest tests/test_api_ops_metrics_mysql.py -q --no-cov --collect-only
SKIPPED [1] ...: 集成测试需显式开启     # 默认门禁里这 8 发一条都不跑
$ … MYSQL_DATABASE=kb uv run pytest tests/test_api_ops_metrics_mysql.py -q --no-cov
8 skipped                 # 指主库当场 skip，且 skip 之前零 SQL
```

**两条 skip 通路各量到，且跑完复核主库 `kb` 仍停 `0001_initial`**（判据
`docker exec kb-mysql sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -uroot -N -e
"select version_num from kb.alembic_version"'`）；本档两枚租户（990_120 / 990_122）teardown 后在
`kb_p7r3` 里的行数是 **0 / 0**（按库点名的 `select count(*) … where tenant_id in (…)`）。
**不建库不删库、不发任何改 `auto_increment` 的写。**

**真库八组读数**（每发旁边写着「替身级为什么给不出」，逐格在
`tests/test_api_ops_metrics_mysql.py` 的模块 docstring）：

| 组 | 新证的事 |
|---|---|
| **S1 库形状与四条会话前提** | `ingest_job.status` **此刻**真是六成员 ENUM 且声明序与 `JobStatus` 逐字相同（DDL 与代码是两条独立来源，替身级只比得上代码那一半）；它的 `information_schema.columns.collation_name` **非 NULL**（§4 第 4 条）；四条后几发承重的前提做成断言而不是模块头说明（`@@collation_connection` / `@@sql_mode` 含两旗标 / `@@transaction_isolation` / `@@time_zone=SYSTEM`） |
| **S2 脏 status 折叠后的闭合性** | 非严格模式把 `'bogus'` 静默折成空串（严格模式同句撞 1265，两档都量）；快照数进 `unrecognized_status_rows` 且六档相加 + 未建模 = 裸 SQL **独立通路**数出的总行数。**最尖的一格是它只被数到一次**（§5 第 1 条） |
| **S3 / S4 偏钟与 UTC 钟对照** | 一条 `+08:00` 连接写下的 `now(6)` 进 `run_after` ⇒ `deferred=1`、`oldest_pending_at` 落在 `generated_at` **之后**约 8 小时（界面积压算出**负数**）、那条真卡住的 `running` 行因 `locked_at` 在未来而**永不进** `stale_running`；同形状改用 `utc_timestamp(6)` 三格全部正常。**没有 S4，S3 只能说明「我们的读法奇怪」而不能说明成因在写侧的钟** |
| **S5 `SUM()` 的四种形状** | `Decimal` / `Decimal('0')` / `int` / `None` 四态齐，快照字段 `type(...) is int`。SQLite 只给得出后两态，所以「`Decimal` 也折得动」在替身级是**恒真**的断言 |
| **S6 开放集分组吃排序规则** | 两行只差大小写的 `refusal_reason` 并成一档（现量 1 条 count=2）而 `refused_answers` 仍是 2（**计数闭合而拆分丢失**）；套 `cast(... as binary)` 就分得开。**这一发放宽了格 6 那句**（§4 第 6 条） |
| **S7 1055 真 armed 而读端躲过** | 同一 Session 里「select 带 cast / group by 不带」照撞 1055（旗标不是装饰），而 `_status_bucket` 的合并分组照跑并交出闭合账面。**顺带否证它原先那句因果**（§4 第 2 条） |
| **S8 一次快照就是同一个读视图** | 见 §4 第 3、5 条（两发首跑红都在这一组） |

**一切读数只走应用那条 `utf8mb4` 连接**（规矩 12）：`mysql` 命令行那根管子的
`@@collation_connection` 是 `latin1_swedish_ci`（**PAD SPACE**），S1 / S6 / S7 全建立在串比较上——
拿 CLI 读数当依据会当场造出假事实。

**三发变异复验（各跑各还，还原后 `diff` 核对为同一份）**：

| 变异 | 下场 |
|---|---|
| M1 摘掉 `read_ops_snapshot` 第一句的 `require_ops_reader` | 5 发红，含承重那发 `test_an_insufficient_role_never_reads_the_eight_ops_tables` |
| M2 从 `_QUEUE_TERMINAL_STATUSES` 删一枚 `rejected` | **恰好** `1 failed, 44 passed`，红在 `test_the_status_buckets_cover_every_job_status`，退 1——**这正是任务 3 后一半那枚 teeth job 要断的形状**（退出码恰为 1 且 `FAILED` 行点名那枚测试） |
| M3 把 S8 里的闸调用挪到别处提交之后 | 红在第一发断言，红话 `pending=0 failed=2`——证「视图锚在角色闸那条窄读」不是恒真 |

### 3. 基线读数

- 全库 `uv run pytest -q --no-cov`（跑在含 feat + test 两提交的树上，`8c89a12` 提交当时量）：
  **6832 passed / 32 skipped / 111 warnings / 342.49s / 退 0**。增量逐笔归因：对上一基线
  6782 / 31，+45 来自 `tests/test_api_ops_metrics.py`（现量收集同为 45）、+5 来自
  `tests/test_llm_breaker.py`（11 → 16）、+1 skip 来自新的 `*_mysql.py` 模块级跳过——
  **三笔相加恰为 +50 / +1，无未解释增量**。
- `uv run ruff check .` 全绿；`uv run mypy src` → 215 文件 no issues。
- 本格 docs 提交之前的 docstring 改动**只动注释**，ruff / mypy 复跑各绿一次。
- **收口后复跑**（`uv run pytest -q --no-cov`；起跑点是本节 §6 那张表定稿之前，**其后再写的只有本台账
  正文那几处补写**——而它没有任何闸读内容，故这一通就是交付树上的数）：
  **6832 passed / 32 skipped / 111 warnings / 411.04s / 退 0**。计数与 warnings 与 feat 那通
  **逐字相同**，只有秒数差 68.55s（按规矩 24 不作结论）。
  **这句话不许读成「文档不在任何闸的射程内」**——七份文件里 `docs/progress.md` **正是被读内容的那一份**：
  `tests/test_progress_index.py`（P8 第三轮 格 7 落的结构闸）`read_text` 它并按行比对索引与台账册名，
  它两通都绿说明我在表单元里追加那一段没破坏结构。**其余六份今天确实零闸读**：
  本台账正文只被按**文件名** glob（那枚闸取 `.stem`，不读内容），`CLAUDE.md` 在 `tests/` 里的命中
  全是 docstring 散文引用，而 README 那一族命中只出现在那枚闸自己引用的**判据字符串**里
  （判据两条：`grep -rn "read_text\|Path(" tests/test_progress_index.py` 与
  `grep -rn "README\.md" tests/ | grep -c "read_text"` → 0）。
- **覆盖率那一通**（`uv run pytest --cov=src/kb --cov-report=term-missing -q`，独占工作树，
  docstring 改动已落定之后才起）：**6832 passed / 32 skipped / 191 warnings / 537.68s / 退 0**，
  `TOTAL 17790 · 399 · 98%`。本格四枚文件的逐文件读数：
  `src/kb/api/ops.py` 27 语句 **100%**、`src/kb/services/ops/reads.py` 188 语句 **100%**、
  `src/kb/services/ops/__init__.py` 2 语句 **100%**、`src/kb/llm/breaker.py` 112 语句 98%
  （未覆盖那两行是既有桶的分支，不是本格的 `snapshot()`）。
- **191 与上面那通的 111 不可比**（规矩 24）：同一份代码带 `--cov` 与不带量出的 warnings 数不同，
  差额是 coverage 改变对象回收时机多出的 `ResourceWarning`；换范围再换一个数。秒数同理不作结论。
  与**同命令同范围**的上一基线（格 7 那通 167）相比它涨了 24，本格**没有逐发归因**（新那两份文件
  各带 engine 与 `TestClient` 的生命周期，是这类涨的最常见出处）——登记在此只为不让它看起来像没动过，
  它按规矩 24 不构成任何结论。
- `TOTAL` 语句数从上一基线 17555 涨到 **17790**（+235），而**未覆盖数一字未动**（399 → 399）。
  分解：本格三枚新文件自己占 **217**（就是上面那三行 coverage 读数相加），余下约 18 落在
  `guards.py` / `router.py` / `breaker.py` 的新增半边——**那一句是按文件归属说的，不是逐语句比对来的**
  （判据 `git diff --name-only HEAD~2 HEAD` 点名六枚 src 文件）。
  **对上一基线 6769（P8 第三轮 格 7 的交付树）到 6782 那 13 发本格没有归因**——它们落在我动手前
  就在工作树里的 `tests/test_acl_role_gates.py` / `tests/test_api_docs.py` 改动上，属 ops 未提交
  那半边的一部分，本格只按「+45 / +5 / +1 skip」逐笔归因**自己**引入的那 50 发。

### 4. 本格写下又被现量否证的句子

1. **路线图自己那句**：「ops 那格当前把工作树弄红了」。**按当下的树不成立**——2026-12-21 现量
   `uv run pytest tests/test_api_docs.py -q --no-cov` → **14 passed**，动手前全库
   `6782 passed / 31 skipped / 退 0`。**本格不把它写成「路线图说假话」**，因为那三发的成因路线图
   自己列出来了（`docs/api.md` 无 `/v1/ops` 条目、`guards.py` 七枚 `_NOT_*_MESSAGE` 而文档写「六枚」），
   而那两处恰是它写下那句**之后**、在同一片未提交改动里补掉的——所以那句很可能在当时为真。
   **它缺的是锚点**：读数没记自己跑在哪棵树上（无 SHA、没写「含未提交改动」），于是今天既无法复现
   也无从判断它当时红在哪三发。这是规矩 24 那句「两个数只能现量」在**立项文书**这一侧的实例，
   同族的是路线图表格里那句「在飞」——它一住就是四五天，而它描述的整格从未进过 git。
   它确实让 `CLAUDE.md` / `README.md` / 台账**三处都没登记**这枚端点（p8-round2 只到格 7），
   但那是**欠账**不是**红**。任务 3 的靶子因此从「修红」换成了三件路线图没料到的事
   （空头支票 / 整格未进 git / 零 CI）——**立项句的因果错位，而任务的必要性反而更强**：
   一次红会被 `make test` 抓到，而「绿只对这台机器成立」没有任何本机抓手能抓到。
2. **`_status_bucket` 那句因果**：原文说它躲过 1055 是因为「select 与 group by 复用同一个表达式对象，
   否则两次独立构造会报错」。S7 把同一个表达式**按相同文本写两遍**——**不报错**。报的是
   「两侧表达式不一致」，不是「两次独立构造」。复用对象挡的是**漂移**，不是必然报错。
3. **口径六那句「五区之间可能不闭合」**：不成立。本层第一句 `require_ops_reader` 里那条窄读
   （不带 `FOR UPDATE`）**就是**建立一致性视图的那一句，五区读的是同一批行。
   结论「响应只能读成一组读数、不许读成一次对账」**照旧成立**，但它的**机制**换了：
   不闭合的是**视图与 `now` 之间**（`now` 取在锚定之后，`deferred` / `stale_running` /
   `active_sessions` 拿它比锚定之前的行，差额是一通响应的时长），以及**视图与「现在的库」之间**。
   文档已改口（§6）。
4. **「ENUM 列不该有串排序规则」**——S1 首跑红过一发，断 `collation_name is None` 而实得
   `utf8mb4_0900_ai_ci`。ENUM 在 MySQL 里**就是**串类型。这一格反过来是 S6 那笔分组折叠的**机制所在**
   （折叠打在**列**的排序规则上，与连接那枚恰好同名）。与规矩 11 那句
   「`column_default IS NULL` 不等于没有默认值」同族而方向相反：**`information_schema` 的读数
   不按直觉说话，两族各在一侧**。
5. **「锁定读读到的是最新」**（规矩 15 那句修法的无条件读法）——S8 首跑第二发红：把锁定读的谓词
   包进**派生表**，回来的是**旧账** `pending,pending`。派生表按本事务的一致读视图物化，
   `for update` 锁的是那枚临时表而不是基表行，**且零报错**。平铺那一支读到最新，已另断言。
   所以规矩 15 从此带一条**写法前提**：锁定读不许经派生表。这一发与**优化器计划绑定**，
   换版本要重读而不是改断言。
6. **格 6 那句「折叠只打在等值过滤器上」**——S6 量到**分组也吃**。后果不止台账：
   「两种写法各占一行」这个界面预期在真库上不成立（§5 第 3 条处置）。
7. **我自己两次算错的收集数**（先 41 后 44，实为 45）。没有一句话说进任何文件，故无外部代价——
   但它正是规矩 24 那句「两个数只能现量」在**心算**这一侧的实例：参数化表让「函数数」与「用例数」
   是两个口径，而差额只能从 `--collect-only` 读。
8. **原计划那句「照抄审计范本的 `require_positive_id("tenant_id", …)`」**：没有照抄（口径二）。
   两处各调一次会造出**第二份真值来源**且坏法不同（`workers/checks.py` 那枚抛裸 `ValueError` → 500，
   闸内那枚 → 422）。这不是首跑否证而是**落地前**读签名读出来的——登记在此是因为它是
   「范本照抄」这一族最容易顺手做错的一格。

### 5. 未验 / 在册（别读成已验）

- **S2 量到的那条只登记不修**：同一行脏 status 进了 `unrecognized_status_rows`，却对 `by_kind`
  整个隐身（谓词只认 `pending` / `running`，脏值不是 live 档，于是 `by_kind.unrecognized` 回 0）。
  **「按 kind 看积压」这一格对它是瞎的，而响应里没有任何一句话说这件事**——规矩 10 在这里缺的是
  第三句（前两格各说一件事，没有一格说「这两格对同一行不一致」）。修它要动响应字段表，
  连带 `docs/api.md` 与键集闸，属**独立一格**，本格不裁决。
- **S6 的界面侧后果未处置**：`rules/web.md` 与前端那族「开放集两种写法各占一行」的预期，
  在真库上会被排序规则折叠并成一行。本格只在台账点名，没改界面也没改用例。
- **真库那一档只跑过一组前提**（8.4.13 / `utf8mb4_0900_ai_ci` / `REPEATABLE-READ` /
  `@@time_zone=SYSTEM`），四条已被 S1 钉成断言——**换库会红在前提上而不是红在一次偶然的旧账上**。
  派生表那一发另与优化器计划绑定。
- **第⑤区经 HTTP 恒 `instrumented is False`**：跨进程熔断视图零实现（熔断状态本属进程内，
  跨副本不可聚合）。这不是「接线漏了」而是裁决，但它意味着**运维页面上的第⑤区在生产 HTTP 通路上
  是一格空白**——界面不许把它渲染成「一切正常」。
- **按小时的时序曲线、块与向量的对账、保留期与清理、告警、Prometheus 文本出口**一律未做，
  逐格归属写在 `docs/api.md` 与本模块头（别读成已做）。
- **界面侧零格**：本格交的是后端读端 + 测试 + 文档，`frontend/` 里**没有**运维快照页。
  所以这枚端点今天只能 `curl`。八面那句不动（它不是一个面）。
- **不 push**：本分支 `feat/retrieval-discriminative-eval` 至今**没有 upstream**（判据
  `git branch -vv` 当前行不带 `[origin/…]`），推送由用户按「github 直连被挡要走系统代理」那条自己发。

### 6. rules 与文档回填（2026-12-21；下表逐处点名，**不写枚数**——本表自己就是名单，
收口自查时又补了两行，写死枚数就会在这一刻变旧）

| 位置 | 改成了什么 | 为什么必须改 |
|---|---|---|
| `.claude/rules/http-entry.md` **`paths:` 新增 `src/kb/services/ops/**`，并新增一节「运维快照读端一族」**（测试侧不必加——`tests/test_api*.py` 那一条早已覆盖本格的三份文件） | 只收跨层那几件（闸在服务层第一句且端点侧零命中、文档指向测试的指针**没有闸读**、同一读视图那条前提、偏钟的写侧连带），**不抄字段表** | 改 `services/ops/` 此前**不命中任何一份 rules**——`paths:` 里没有它，于是那七条口径只在文件自己的 docstring 里活着。与 CLAUDE.md 在册那条「新包不在 agent 层 import 禁线的射程内」同族：**范围缺口本身就是静默** |
| `src/kb/services/ops/reads.py` 口径六 / 口径七 / `_summed` / `_enumerated` | 口径六按 §4 第 3 条改口（机制换掉、结论留下）；口径七把「另有一发对照读数」这句**前向承诺**换成已兑现的读数（含 worker 重领那一格连带）；`_summed` 补四态现量；`_enumerated` 补 S2 那条只登记不修的形状 | 那两处 docstring 是本格两张空头支票的**本体**。支票兑了而话还写成将来时，下一位读者会以为还有一档没跑 |
| `CLAUDE.md` 现状段 | 新增格 8 一段（读端已交、四条只在真库上量得到的读数、第⑤区恒 False、界面零格），并把末句按 §4 第 1 条改口成「缺的是锚点不是真假」 | 现状段是本文件唯一的轮次指针；不点格 8，下一位读者会以为运维出口仍「在飞」 |
| `CLAUDE.md` **规矩 11** | 原句之后补「同族两条」：ENUM 列**有**列级排序规则（`collation_name` 非 NULL）＋**分组也吃**大小写折叠，并写明折叠打在列上而不是连接上 | 那两条都是**反直觉方向**的库侧事实，而本文件规矩 11 已有的那句只教了「`column_default IS NULL` 不等于没有默认值」——不补，下一位仍会按直觉判 ENUM |
| `CLAUDE.md` **规矩 15** | 追加一条**写法前提**：锁定读不许经派生表（经它拿回旧账且零报错），点名那一发测试函数 | 原句「要读库里现在是什么就必须 `FOR UPDATE` + `populate_existing`」今天是**必要而不充分**的——照它写仍会拿到旧账，且这次没有任何错误信号 |
| `CLAUDE.md` **规矩 24** | 末段补「带日期的读数必须带上它跑在哪棵树上（SHA 或明写含未提交改动）」 | §4 第 1 条那一课的真机制在这里：**没有树状态的读数，下一片改动之后同时失去真伪与可复现性**——今天的复跑绿分不清「当初是假话」与「当初为真而树已变」 |
| `CLAUDE.md`「仍在后面」 | 新增一枚运维出口的 bullet（未做的六件逐件点名 + 第⑤区是裁决不是欠账 + `by_kind` 那条只登记不修的瞎格）；另把「真 MySQL 一档」那行从**三格已跑**改成**四格**并补上本格那八发与它交出的两条 | 那一条的标题本身就是计数（「三格已跑」），不改就变成一句过期事实；而 `*_mysql.py` 那族的历史是**卡点没人跑**这条在册口径的证据链 |
| `README.md`「现在能跑什么」 | 新增一行：运维快照一枚只读端点，状态**已真跑**（替身级 45 发 + 真 MySQL 8.4 八发），验到哪一层写「后端读端，界面零格」 | 规矩 24 那一族：状态词动了就得同批改四处。**八面那句不动**——它不是一个面，加进去会让「面数」这个词从此覆盖不住八 |
| `README.md` 里程碑 P8 那行 | 「阶段 2 已交**四格**」改成「已交到格 8」并带判据（`grep -n "^## 格" docs/progress/p8-round2.md`），补格 6 / 7 / 8 各一句 | 那一格原句自己就是坏例子：写着「四格」而括号里点了五格，且停在 2026-12-20 之前——**枚数没有判据时它不是简写，是静默过期** |
| `docs/progress.md` 索引行 | p8-round2 那行末尾补格 8 一段，行数级别那格按判据重取（现量 `wc -l docs/progress/p8-round2.md`） | 索引是**唯一**会被读的入口；那一行此前停在格 7 |
| `resume/project-roadmap.md` | 状态表那行从「**在飞** / 未提交，且当前把工作树弄红了」改口成「后端读端已交」并写明该项的下半仍未做；任务 3 的「当前问题」段下补一段**执行时修正** | 它是**路线图自己**——不就地标注，下一位读到的仍是一句按当下的树不成立的立项句，而这份文件是排序的唯一入口 |
