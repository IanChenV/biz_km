# P8 第二轮 · 阶段 2（2026-12-19 由 P8 第一轮 #23 的格 7 之后开册；**同日格 1 交付工具尝试段的失败控制、格 2 把它接进链路，路线图阶段 2 那句验收第一次落到替身级**）

> **指针（dated 2026-12-19）**
>
> - 上一轮台账：`docs/progress/p8-round1.md`（2026-12-17 开册，2026-12-19 交完 #23 的格 0~7，
>   路线图**阶段 1** 的三格齐；界面本体与 A~F 六组仍有未勾项，那一册还没到「整轮收口」的状态词）
> - 本轮主语：`resume/project-roadmap.md` 的**阶段 2**——格 1 与格 2 合起来是其中「每工具超时 + 重试 +
>   熔断」那一格（格 1 交信封，格 2 接线；路线图那一行的状态词在两格之后仍是**替身级**，见格 2 §5）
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
