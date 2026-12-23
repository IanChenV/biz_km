---
paths:
  - "src/kb/evaluation/agent_tasks.py"
  - "src/kb/evaluation/agent_metrics.py"
  - "src/kb/tools/agent_stub_world.py"
  - "src/kb/tools/probe_agent_tasks.py"
  - "tests/test_tools_probe_agent_tasks.py"
  - "tests/test_agent_task_suite.py"
  - "tests/test_agent_tool_http.py"
---
# agent · 第 10 片（2026-12-23 P8 第三轮 格 28 新增，不是从母文件搬移）

> 母文件 `agent.md` 只留分片索引。本片覆盖的是**任务面量具**那四枚新文件
> （`evaluation/agent_tasks.py`、`evaluation/agent_metrics.py`、`tools/agent_stub_world.py`、
> `tools/probe_agent_tasks.py`）——此前它们不在任何片的 `paths:` 上，也就是**零自动注入**。
> 格 29 起它还覆盖 `tests/test_agent_tool_http.py`（一枚工具接真 HTTP 通路那一档）。
> 逐格读数与三发变异在 `docs/progress/p8-round3.md` 格 28 §3~§5 与格 29，这里只留跨层的口径。

- **判据的判据先于基线**（§8「任务集自校验」的落法不是「跑一遍看看」）：三档桩
  `answer-key` / `keyword` / `eager` **一起跑、一起印**，而不是挑一档跑。
  `answer-key` 交回期望集，所以它**应当**几乎全过——它没过就是判据或替身世界写歪，
  它的分**不是系统的分**；`keyword` 是真基线（题面正则，不看期望集，会漏会多）；
  `eager` 是**刻意造出来的失败档**（一轮要满三枚工具），它的存在是让「该不该调」这一列
  变得可证伪：它不烂，就说明那一列压根没在判东西。
  **推论（别把它读成「完成率高即好」）**：只跑 `answer-key` 交出的那张表四条自检**全绿**
  且完成率 1.0——那正是任务书 §3 要挡的饱和形状，所以 `TIER_ORDER` 是三枚而不是集合，
  且 `check_discrimination` 在只有一档时**不报红**这件事是被用例钉住的例外而非漏洞。
- **四档失败不许折成一个 `fail`，且第五值不许并进第四档**（规矩 10 在量具上的落点）：
  `task_verdict` 交五值 `pass / forbidden_tool / missing_tool / wrong_outcome / unjudgable`，
  优先级**按语句序**（越权压掉漏调）。`unjudgable` 说的是「我方没有那条通路」
  （`ask_missing_param` 那一档今天**零生产者**——图没有回人追问的出口，`compile(checkpointer=None)`
  是定案不是遗漏），把它并进 `wrong_outcome` 就是把「这一档压根不存在」说成「图走错了」，
  那是一次**顶码**。完成率因此**必须印两枚分母**（`通过 / 可判` 与 `通过 / 全题`），
  只印其一都是撒谎。
- **成本那一列缺数不许按 0 补，且替身档里「缺 usage」本身就是红话**：
  `suite_metrics` 把缺 usage 的格**排除在均值之外**并单列 `tasks_without_usage`；
  真上游档那一格可以是常态，替身档里它是**桩没接上**——而它与「这题很省」在表上同形。
  同族一枚：`tokens_input` 与 `tokens_output` 任一半缺就是 `tokens_total` 缺，
  半补 0 会把一次没记账的调用读成一次便宜的调用。
- **`steps_exhausted` 是一枚码两个生产者**（节点跑满 / 工具配额见底），
  所以指标 3 的三枚 `*_capped` 是**由计数器与当次配置重建**的，不是从码里解出来的。
  把它压成一个布尔就答不出「该抬哪个旋钮」；而 `tool_calls_capped` 今天说的是
  「触顶与否」不是「被拦了几次」——那一格答不出来，别在文档里假装它能答。
- **量具的桩坏了会长成一次上游失败**（本格最贵的一格，机制在
  `tools/agent_stub_world.py` 的 `_refuse_to_mistake_the_gauge_for_the_system` docstring）：
  frozen 值对象上 `self.x += 1` 抛的 `FrozenInstanceError` 在**泵线程**里被
  `EventPump._run` 的 `except Exception` 收成 `FaultEvent`，经 `classify` 折成 `UNKNOWN`，
  最后从生成层出来是「模型调用失败」加一枚 `model_exhausted` 拒答——
  而 `model_exhausted` **在 `SPOKEN_REFUSALS` 里**，于是它被认成一次合法 `REFUSAL`，
  一道本该 PASS 的题落进 `wrong_outcome`。所以替身档里**这三通必须当场抛而不是留进表**：
  模型一次没被调用 / 一次流都没开**且**交回的不是话术拒答 / 拒答原因是 `model_exhausted`。
  第二通的排除条件是承重的：**零证据时图在生成之前就走话术**
  （`nodes.finish_outcome` 的 `tool_queries_unresolved` 那一支），「没开流」在那一类题上是
  正确行为；而正因为 `model_exhausted` 同属那个集合，第三通才必须独立存在——
  少了它，这一族的坏法会被第二通放过。
- **`src` 不 import `tests` 的量具推论是「第二份桩」**：`src/kb/tools/agent_stub_world.py` 与
  `tests/stubs.py` 里的近似件今天**并存且零对账**，分叉方向是「离线用例全绿而探针红」。
  挡住「第三份」的是源码判据（`test_the_gauge_side_keeps_exactly_one_stub` 只扫
  `src/kb/tools/*.py` 除世界件之外的**类定义**）而不是行为判据——行为分叉时已经两份都演化了。
  **该判据必须配一发反向对照**（`test_the_stub_world_is_imported_by_the_probe_not_duplicated`
  钉那三枚类名确实在世界件里）：否则有人改个类名就让正向判据静默变绿。
- **「`src` 不依赖 `tests`」这条判据只许按 AST 写法引用**：同一件事三种管道量出
  5 / 2 / **0**——按行 grep 与行首式都会抓到 docstring 里那句「src 不得 import tests」本身
  （其中两处是那句话被换行切断的**续行**）。真依赖边是 0。**前两个数不是依赖边数**，
  把它们抄进结论就是拿过滤器口径当事实（规矩 25 那句「写计数债必须同时写判据命令」的活例）。
- **探针档的老规矩在本格多一维**（承 `rules/evaluation-12.md`「对账 CLI 只读，
  次序是旗标 → 配置 → 连接」那一条的退码口径）：退 0/1/2、
  VERDICT 进 stdout、不进 `make test` 也不进 CI；**退 1 与退 2 不是一回事**
  （1 = 跑通了但四问至少一问未成立 = 这张表不构成基线，2 = 旗标或配置无效）。
  **窄集（`--only`）退 1 而不是 0**：它压根没答四问，退 0 会被读成「自检全过」。
  读数必须带**树锚**且 `+dirty` 是必需后缀而不是提示（`tree_anchor`，git 不可用交 `unknown`
  而不是抛——读数比树锚重要）。
- **`--json` 里的枚举一律脱成 `value`**：那份 JSON 的用途是「下一通拿来 diff」，
  而以枚举为键的映射经 `json.dumps(default=str)` 会洗成 `"<TaskVerdict.PASS: 'pass'>"`——
  可读但不可比对，**改一个成员名会伪装成读数变了**。故 `records_as_rows` / `_json_row`
  不复用 `TaskReport.as_row()` 的 `verdict_counts` 那一格（`as_row` 的「键名 == 字段名」
  契约仍由 `agent_metrics` 自己的用例钉，两件事不互顶）。
- **普查「某符号还有没有调用方」必须按符号锚定，同义措辞族只能兜底**：本格先按四条短语
  （`零生产调用方|无生产调用方|没有生产调用方|无 src 调用者`）扫活文档，扫到的每一处都逐枚点名，
  结论成立——而**表达同一件事的另一种写法一条都不命中**（措辞是「走的是固定管线，不是 Agentic
  那张图」）。这是「结论对而射程漏」，比结论错更难发现，因为它自带一份「已逐枚清点」的清单。
  判据要落在调用式上（`grep -rn "build_agent_nodes(" src/` 一类，按**符号**数定义处与调用处），
  短语族只用来把命中翻成人话。推论：凡「X 还有没有人用 / X 是不是零调用」这类断言，
  先按符号数、再按措辞补，且**别把短语命中数写成射程**。

- **量具自己起的服务端不许用 `send_error` 发中文短语**：`http.server` 把 status line 按
  **latin-1** 编码，中文 reason 会在 handler 里抛 `UnicodeEncodeError`，客户端于是拿到
  「连接被中断」而不是「上游回了 500」。这是**量具把两档不同的失败折成一档**（与上面
  「量具的桩坏了会长成一次上游失败」同族，而这一支更难看见：桩没坏，坏的是它的编码），
  而「500 一族」与「连接中断」在我们这边折出的降级码不同（`tool_unavailable` 同码但
  `__cause__` 不同族），于是那条否证用例量的根本不是它以为在量的那一格。
  写 `send_response(500, "ascii phrase")` + `Content-Length: 0`。现量在
  `docs/progress/p8-round3.md` 格 29。
- **换真钟必须同时换状态里的起点**：`tests/test_agent_nodes.py` 那族是「`clock` 恒 0 +
  `started_at=0.0`」**成套**的；只把钟换成 `time.monotonic` 而起点仍写 0.0，
  `deadline = started_at + budget_seconds` 就落在单调钟的「开机第 N 秒」，于是任何已运行
  超过那枚预算秒数的机器上**第五道墙钟闸先咬人**——`tool_timed_out` 出现在一条本该证明
  「跑通了」的用例里，而它的回灌话术读起来像上游挂了。这不是断言写错，是**两把数系被拼在
  一处**，红的位置在装配体而不是被测件。判据：新建带真钟的装配体，先确认
  `AgentState.started_at` 与 `AgentNodes.clock` 同数系（本文件第一次跑动即踩中，见格 29）。
- **本机 stdlib `urllib` 连 127.0.0.1 都交给 macOS 系统代理**：`urllib.request.getproxies()`
  读的是 SystemConfiguration 而**不是环境变量**（本机现量：进程环境里零枚 `*_PROXY`，
  而 proxies 有 http/https/socks 三枚），于是「打一个没人听的端口」拿回来的是**代理说的
  503**，`URLError(ConnectionRefusedError)` 那一档在测试里压根量不到——用例仍绿，
  因为它断的是「有异常」而不是「哪种异常」。要真 socket 就得
  `build_opener(ProxyHandler({}))`。**连带一条更要紧的**：`httpx` 的 `trust_env=True`
  只读环境变量、不读系统配置，所以同一个「上游拒连」在本机经 `urllib` 与经 `httpx`
  会给出**两个答案**（规矩 12 那一族「同一台机器、两根管子、两个读数」的第三条载体，
  前两条是 rowcount 与跨管子的串比较）。凡用 stdlib 打本机端口的量具，先钉死代理口径。
