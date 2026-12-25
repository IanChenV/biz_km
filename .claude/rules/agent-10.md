---
paths:
  - "src/kb/evaluation/agent_tasks.py"
  - "src/kb/evaluation/agent_metrics.py"
  - "src/kb/tools/agent_stub_world.py"
  - "src/kb/tools/launch_env.py"
  - "src/kb/tools/probe_agent_tasks.py"
  - "src/kb/tools/agent_run_shapes.py"
  - "src/kb/tools/agent_run_report.py"
  - "src/kb/tools/agent_run_integrity.py"
  - "scripts/probe_agent_real.sh"
  - "tests/test_tools_probe_agent_tasks.py"
  - "tests/test_agent_task_suite.py"
  - "tests/test_agent_tool_http.py"
  - "tests/test_agent_compare_arms.py"
  - "tests/test_agent_run_integrity.py"
  - "tests/test_agent_content_axis.py"
  - "src/kb/evaluation/miss_cause.py"
  - "tests/test_agent_miss_cause.py"
---
# agent · 第 10 片（2026-12-23 P8 第三轮 格 28 新增，不是从母文件搬移）

> 母文件 `agent.md` 只留分片索引。本片覆盖的是**任务面量具**那四枚新文件
> （`evaluation/agent_tasks.py`、`evaluation/agent_metrics.py`、`tools/agent_stub_world.py`、
> `tools/probe_agent_tasks.py`）——此前它们不在任何片的 `paths:` 上，也就是**零自动注入**。
> 格 29 起它还覆盖 `tests/test_agent_tool_http.py`（一枚工具接真 HTTP 通路那一档）；
> 格 34 起再覆盖 `tools/agent_run_integrity.py` 与 `tests/test_agent_run_integrity.py`
> （从探针里搬出来的那一族：对照打印 + 量具完整性）；**格 36 起再覆盖 `tools/agent_run_shapes.py`
> 与 `tools/agent_run_report.py`**（同一件搬第二、三刀的分层结果：形状叶子 + 打印层）。
> 于是「量具」这一族在 `src/kb/tools/` 里是**四枚**：世界 / 形状 / 打印 / 判定，加一枚入口探针。
> **格 49 起再覆盖 `src/kb/evaluation/miss_cause.py` 与 `tests/test_agent_miss_cause.py`**
> （漏调成因那一族：一枚只读结构量 + 它自己的 42 发载体）。
> **格 47 起再覆盖 `tests/test_agent_content_axis.py`**——那是本文件「一份测试文件覆盖三枚源件是
> 刻意取舍」那条的**例外**而不是延续：内容轴要建世界，而既有两份载体的文件头都明写自己不建世界
> （`test_agent_task_suite.py`「只断形状，不断读数」）或另有主语（`test_agent_compare_arms.py` 钉臂），
> 且两份都已在 800 行红线附近。**判据是「主题不同 + 体积已线」两条一起成立**，只中一条就该续写旧件。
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

- **臂与档是两根正交的轴，不许折出第三臂**（2026-12-23 格 30）：`arm` ∈ {`agent`, `fixed`}
  说「这一格走的是哪条链」，`tier` ∈ {`answer-key`, `keyword`, `eager`, `upstream`} 说
  「第一拍工具谁定、客户端是桩还是真的」。**真上游不是第三臂而是臂内的一档**——它是同一条图
  换客户端；做成第三臂会让「完成率」在同一列上有两种定义。`tier` 那一维**只住探针**，
  报表层没有任何一枚**档名常量**（判据 `grep -c "UPSTREAM_TIER" src/kb/evaluation/agent_metrics.py` → 0；
  而 `grep -n "tier"` 那 3 处命中**全在注释**，内容就是「那一维叫 `tier`，住探针」这句话本身——
  拿短语 grep 当结构判据会抓到自己的说明文字，同族于本文件「`src` 不依赖 `tests` 只许按 AST 引」那条）。
  连带：**一叠记录混臂当场抛**而不是折中——折出来的那张表有两个分母而只有一个 `task_count`，
  完成率与工具准确率会各自悄悄除以不同条链的题数，且两列都长得像真读数
  （`test_mixed_arms_are_refused_in_one_report`）。臂名集合是闭集，第三枚在**构造期**拒
  （`test_a_third_arm_name_is_refused_at_construction`）：写错一臂会被折进另一臂的表里而分母来自两条链。
- **对照臂必须有第二枚判定，且缺维度交 NA 而不是 0 或 1.0**（2026-12-23 格 30，
  承本文件「四档失败不许折成一个 `fail`」那条）：固定管线没有工具面，`called` 恒空集，
  复用 `task_verdict` 会让**每一题**落 `missing_tool`、完成率恒 0——那是把「这条链压根没有那一维」
  说成「图漏调了工具」，一次顶码。故 `agent_tasks.fixed_verdict` 值域收窄成三档
  （`PASS / WRONG_OUTCOME / UNJUDGABLE`），`unjudgable` 两臂共用同一个 `unproducible_outcomes()`。
  口径一起收窄的还有报表：工具、跳数、触预算那十二列在固定臂是 `None`，
  **`verdict_counts` 的键集也按臂收窄**——留 0 会让 `missing_tool_tasks = None` 与
  `verdict_counts[MISSING_TOOL] = 0` 在同一行里对同一件事说两个答案。反向也挡：
  固定臂的记录上出现工具判定**当场抛而不是计数**（`test_a_tool_verdict_on_the_fixed_arm_is_caught_not_counted`），
  因为出现它就是「臂名与判定来自两条链」的证据。
  **一条必须一起记住的射程边界**：`TaskRecord.steps` / `tool_calls_used` / `called` 在固定臂是
  **占位不是读数**，单条记录看不出区别——只有 `suite_metrics` 按臂 NA 掉才是对的口径，
  **别把一条固定臂的 `TaskRecord` 单独抄进台账当「固定管线的跳数」**。
- **`or 0` 会把「没记到」洗成「很省」，而「缺 usage」本身还要再分两族**（2026-12-23 格 30 现量，
  承本文件「成本那一列缺数不许按 0 补」那条并把它扩到整维）：`AnswerOutcome.tokens_*` 用 `None`
  表「没记到」（口径在 `services/generation/outcome.py`），而量具曾写 `answer.tokens_input or 0`
  ——于是 `tasks_without_usage` **恒 0**，探针那条 usage 自检**结构上永不响**：不是没踩到，
  是它没有能响的形状。修完之后仍不能只有一格「缺 usage」：
  **话术拒答**（图在生成之前就走 `SPOKEN_REFUSALS`，零模型调用，缺 usage 是**正确读数**）与
  **未记**（开过流却没落账 = 量具/记账坏）是两件事，折成一格是**双向**的坏——替身档里每道拒答题
  都把量具判红（红过三次就没人看这条红话），而真上游的记账断裂又被洗进「和拒答题同族」不再报。
  两族按**结局**分而不按「有没有 token」分（后者正是待判的那一格），且两族之和 == 缺 usage 总数。
  锚：`test_the_two_families_of_missing_usage_do_not_replace_each_other`、
  `test_a_spoken_refusal_without_usage_is_a_reading_not_a_gauge_fault`。
- **退 2 有四枚成因而不是两枚**（2026-12-23 格 30 立第三枚、格 31 立第四枚）：原先只有**旗标**与
  **配置**两类，格 30 加上「**上游档缺凭据**」，格 31 加上「**上游那一跳整体失败**」。
  四枚都必须退 2 而不是退 1，且**绝不静默退回桩跑一档**——
  退桩交回的是一张长得像真读数的假表（`test_the_probe_does_not_downgrade_a_broken_upstream_to_a_stub_run`
  断的是 stdout 里连 `answer-key` 都不出现）。造客户端失败也走同一档：`main` 里那枚
  `except Exception` 把构造期错误翻成退 2，因为「key 有但对端配错」与「没 key」在用户那边
  是同一句「这一通没量到东西」，翻成退 1 会让他去读一张不存在的表。
  **第四枚的 catch 面刻意窄到只认 `ModelCallError`**（`collect` / `collect_fixed` 各包一层，
  `_refuse_an_unmeasurable_run` 交回 stderr 四行 + 退 2，不印表不打 traceback）：那是
  「整条链没跑成」的唯一**自有**信号，而它的缺席就是「失败来自量具自己」——那种时候 traceback
  是唯一能用的证据，翻成退 2 会把我方 bug 说成账号问题（规矩 10 的「不许顶码」反过来也适用于
  「不许把我的 bug 顶成上游的失败」）。锚 `test_an_upstream_failure_exits_two_instead_of_printing_half_a_table`。
  **2026-12-24 格 41 给「旗标」那一枚加了第二个成员，而不是立第五枚**：`--repeat>1` 在 `upstream` 档
  从**硬拦**改成「**显式授权 + 事前申报成本**」（旗标 `--allow-upstream-repeat`），未带它时仍退 2、
  且**一分钱不花**（假 `open_world` 一被调用就抛，所以「没建世界」是可断的而不是推的）。
  并进来而不另立一枚的判据是**成因的主语**：旗标与配置说的是「调用式本身不对」，改法是改命令；
  缺凭据与上游失败说的是「命令对而世界没配合」，改法是改环境或等账号。未授权重复跑属前者，
  另立一枚就把「该改命令行」与「该改账号」折成一档——「退 2 有四枚成因」这个数从此不再指四类主语。
  **申报的是估算不是账单**（规矩 18）：量级走具名常数 `UPSTREAM_*_EST_TOKENS`，且话术必须真的引用它们
  （`test_the_estimate_is_carried_on_named_constants_not_inline_literals` 末尾两行引**符号**而不是字面量；
  缺那两行时把旧数内联回 f-string 而留着常数定义，本族其余各发只看字样，逐字照绿）。
  **连带一枚 parser 侧的**：`build_parser()` 从格 41 起 `allow_abbrev=False`——外壳
  `scripts/probe_agent_real.sh` 那两枚 `case` 按**字面量**认合法出口，而 argparse 默认收无歧义前缀缩写，
  于是 `--jso` 是一枚合法旗标：探针真出一张烧钱的 JSON 表，外壳仍按表格判据复核不到 `VERDICT`，
  把它念成「量具或环境的问题」。等式「外壳扫的串 = parser 接受的旗标」由
  `test_the_parser_refuses_abbreviated_flags_so_the_shell_scan_covers_the_grammar` 钉；
  选「钉死语法」而不是「追随语法」——追随要把全部前缀列进 `case`，随每枚新长选项腐烂。
- **真上游档的 key 只从**启动**环境来——「这条链结构上读不到 `.env`」是假话（格 30 原句，
  2026-12-23 格 31 现量否证）**：`_env_file=None` 只关 pydantic-settings 自己解析 dotenv 那一步，
  关不掉 `pymilvus` 在 import 期已经把整份 `.env` 灌进 `os.environ`。所以「`.env` 里有 key
  所以直接跑就行」在格 30 之前**确实成立**（那道凭据门在有 `.env` 的机器上从来没响过），
  今天由 `kb/tools/launch_env.py`（启动环境快照 + 构造 Settings 那一刻摘键）修成不成立。
  机制、跨探针射程与三条边界在 `rules/model-access-02.md` 末条，这里只留量具侧的口径：
  **摘键这件事本身不许静默**——`render_env_note` 把「本次摘掉了哪几枚」印在表头（只印名字不印值），
  否则「我在自己机器上跑出 0.8」与「别人复现出来 0.8」之间没有任何线索说它们是同一次实验；
  **门响的时候要说破注入**——stderr 那一句在 `DASHSCOPE_API_KEY` 属于被注入那一族时会追加一段，
  不说破，下一位会以为门坏了然后去把门拆掉（`kb/tools/probe_agent_tasks.py` 的凭据分支）。
  key 仍必须显式进启动环境（`DASHSCOPE_API_KEY=… uv run python -m kb.tools.probe_agent_tasks --tiers upstream --compare-fixed`）。
  **2026-12-24 格 38 在「显式」上加了第三种写法**：`scripts/probe_agent_real.sh` 认
  `PROBE_USE_DOTENV=1`——带旗标时它在 spawn **之前** source 仓内 `.env`，于是那枚键属于启动环境。
  **松的是人跑入口，不是那道门**：探针本体一个字没改，`launch_env_only()` 与摘键留痕照旧，
  不带旗标时脚本行为与改口前逐字相同。代价两条，都要随这条口径一起给：
  ① 那条路径的取值口径是 **shell 的**而不是 python-dotenv 的（未加引号含空格的值会被截断或整行丢），
  机制与现量在台账格 38；② 原纪律句「本文件不读也不写 `.env`」从此只描述**默认档**。
  真客户端的构造式**抄自** `api/wiring.py` 的 `make_chat` / `make_decision_client`
  （同一枚 `require_dashscope_key()`、同一份 `timeout_policy_from_settings`、决策侧恒
  `enable_thinking=False`），**不在量具里重写第二套**——否则「上游档」量的是探针自己造的客户端
  而不是生产那一个。连带：桩档**拒收**递进来的客户端、上游档**不带注入故障**
  （`test_a_policy_tier_refuses_a_handed_client` / `test_the_upstream_arm_carries_no_injected_fault`），
  否则「注入的失败」会冒充「上游的失败」（CLAUDE.md 规矩 10 在量具上的同族）。
- **替身档的同题对照只证表形状，不证差额**（2026-12-23 格 30）：固定臂**不吃 `tier`**
  （那条链第一拍不由决策客户端定工具），所以三档对照的判定分布**逐字同数**
  （实测 `{'pass': 13, 'unjudgable': 4, 'wrong_outcome': 3}` × 3 档，见台账格 30 §6）。
  于是替身档那张对照表能证的是「臂的口径、值域、NA 都成立」，**不能**证「agent 比固定管线好/差多少」
  ——真差额要 `upstream` 档。把替身档那三行的差额抄成结论，等于拿一根没刻度的尺子报长度。
- **量具的离线用例里必须有一发真子进程**（2026-12-23 格 31 现量，M3 那一族的第二例）：
  `tests/test_agent_compare_arms.py` 头 18 发全部直接调 `run_task` / `collect`，**绕开
  `main → collect` 那一段接线**，于是 `--tiers upstream` 在真 CLI 上第一题就
  `UpstreamClientsMissingError`（`main` 只把 clients 交给 `collect_fixed`）而 18 发**逐字没红**。
  同一形状还吃下第二格：`monkeypatch.delenv` 那发退 2 的用例**测不到 import 期注入**，
  因为它跑在别的用例已 import 过 pymilvus 的进程里。这一族唯一有牙的写法是
  `subprocess` 起真 CLI（本机代价 +3.4s，见 `test_the_cli_refuses_the_upstream_tier_without_an_exported_key`）
  ——**「门禁绿」与「命令能跑」之间没有蕴含关系，只有用例的调用形状决定它覆盖哪一段。**
- **在错的缝上造桩，会让断言跟着搬家**（2026-12-23 格 31，本格的第二处自伤）：钉「上游失败要退 2」
  的第一版从替身客户端里抛 `ModelCallError(kind=AUTH)`，而它**不是** `policy.KindedFailureError`
  的后代——`classify._classify_one` 认不出它，落 `UNKNOWN`，`run_call` 于是**再包一层**抛出第二枚
  `ModelCallError(kind=UNKNOWN, action=refuse_with_sources)`，第一枚只活在 `__cause__` 里。
  结果断言 `stderr 含 auth` 失败，而它「本该绿的那个形状」说的是另一件事：**桩的落点决定了
  被检验的是谁的分类**。改法是抛真 401（`openai.AuthenticationError` + `httpx.Response(401)`），
  让它走 `classify` + `policy` 那条生产分派——与 dry run 撞上的同一条。连带一条口径：
  `ModelCallError` 在**我们的缝**上带 kind，在**再上一层的缝**上不带，凡按 kind 分支的读者
  （前端、告警、探针）都要先问自己读的是哪一枚。
- **交回给人跑的东西要连「粘贴形状」一起验**（2026-12-23 格 31 §10 现量）：那枚 `--tiers upstream` 的命令在第一次被真人执行时就**没走到量具**——`-m` 与模块名
  之间被折行，zsh 报 `Argument expected for the -m option` 再把模块名当独立命令。所以处方
  **必须是一行**（反斜杠续行同样不算，粘贴时那枚续行符会吃掉前面的空白），且要预填好取值
  而不含占位符。连带两格要写进「看什么」：① **stderr 首行可能是第三方的**——本机 `.env` 第 4 行
  解析不了时 python-dotenv 那句会排在我方人话前面，抄回台账漏掉它，下一位会把它读成我方输出；
  ② 明文 key 经终端进入会话转录与 shell history 之后，**处置是 revoke 而不是编辑转录**
  ——擦掉值既不等于凭据失效也不等于不可恢复（与「现役凭据形状的文件曾在公开仓」同族，
  那一格是文件面，这一格是转录面）。
- **量具的默认档必须自己声明「我没打网络」**（2026-12-23 格 31 §12 现量）：交回真上游的处方
  第二次被真人执行时又折了行，`--tiers` 整段掉出去，探针按**默认全桩档**跑完并打出
  「四条自检全过：这张表配叫基线」——表是绿的、树锚是真的，与一张真上游表**只差段里那一枚档名**，
  而读表的人先看表头与 VERDICT。默认全桩档这个设计是对的（离线复现零门槛就是它的用途），
  坏在**它不声明自己没打网络**；修法是表头一行 `render_tiers()` + `--json` 一个同义键。
  推广到任何量具：**「没测那一维」与「测了且值为零」在报表上不许同形**（规矩 10 的第四种载体，
  前三种是 rowcount、跨管子的串比较、对象存储的「无异常」）。
- **钉 RED 时要问「这条断言在正确实现上会不会红」**（同批第二次撞上门禁测不到，全局规矩 24
  那条的第二个活例）：`render_tiers` 的第一发锚写成「全串里不许出现 `upstream`」，而那句声明
  **本身就要提 `upstream`**——它在正确实现上必红。当时没暴露，因为函数还不存在，
  `AttributeError` 抢在断言前面失败：**「断言写歪」被「实现缺席」盖住，两者在同一通 RED 里逐字
  同形**。只比声明句的前半段（`split("（")[0]`）才分得开。故 RED 之后、写实现之前，
  把每条锚的预期红位置落成一句话，翻向时才分得开是哪种红。
- **组合处方要按「组合」验，不是按每枚旗标各验一发**（2026-12-23 格 31 §13 现量，人跑前一分钟抓到）：
  `--tiers answer-key,upstream` 是格 30 起写进台账与 `kb-upstream-probe` 的那张「唯一配当基线」的
  处方，而它**一次都没跑通过**——`collect` 把 `clients` 无差别递给每一档的 `_task_runner`，桩档
  收到真客户端就当场抛（那是格 30 自己立的口径），于是第一道 answer-key 题就 traceback。
  26 发离线用例逐字没红：它们全是**单档**跑，而 `--tiers upstream` 走的是「该拿到客户端」那一支。
  最扎人的是意图与注释都对：`collect` 的 docstring 写着「只在 `upstream` 那一档递」，
  同批的 `collect_fixed` 也确实逐档分流了——**只有 agent 臂那一处代码与它自己的注释相反**，
  所以任何「读注释复核」的自检都会放行。推论两条：① 同族逻辑在两处成立不等于第三处也对，
  分流这类「逐档点名」的写法要**逐个函数**核；② 交给人跑的东西，处方里每一个旗标组合
  至少真跑一发（离线假客户端即可，不必烧钱）——本仓的最低成本那一发就是
  `test_a_mixed_tier_list_hands_clients_only_to_the_upstream_tier`。
  连带一条与本文件「钉 RED 时要问『这条断言在正确实现上会不会红』」反向的活例：这一发的红
  **落在 `_task_runner` 的 raise 上而不是任何断言上**，位置正是预期的，所以它证明的是
  「预期红位置写清楚之后，翻向时才分得开是哪种红」这句真的能用。
- **外壳那句「顺手复核」必须先问自己结论的前提在不在场**（同批，本文件自己写歪的一格）：
  `scripts/probe_agent_real.sh` 初稿是「输出里没有 `按题计费` → 档位段掉了」，于是上面那格
  RuntimeError 被念成「你把命令粘折行了」——**把我方的 bug 说成用户的操作问题**，
  而这两种失败的可修人和处置完全不同（规矩 10 不许顶码，这一族的载体是**话术**而不是码）。
  修法是分三支：退 2 归因给探针、**表没印出来**（`VERDICT` 缺席）归因给量具、
  表印了而档位段没那三个字才归因给粘贴。推广：凡是「跑完之后 grep 一句」的壳，
  要先确认那一支结论**只在它假设的那格失败上成立**。
- **shell 与 python 靠一枚中文锚串耦合，零闸读**（同批登记的射程，不是债）：
  `按题计费` 同时是 `render_tiers()` 的输出与脚本 grep 的字面量，改措辞会让**真**上游跑被误报成
  掉档。坏方向要说清：是**假警报**（人会重跑、多烧一遍配额）而不是假绿，故可接受但必须留痕。
  真上游档的语义仍由 `test_render_tiers_marks_whether_the_real_tier_was_measured` 钉，
  两侧合起来才构成锚串的完整正对照（单跑脚本只能验桩档侧的「不命中」）。
  **2026-12-24 格 41 就地改口：「零闸读」今天只剩「表格档的措辞」那一半**
  （头句字面不动是为了不断指针：本文件下面「对照臂那句自我声明」与「搬移被外部 grep 的字符串」
  两条按旧句逐字引它）。
  同日新增 `tests/test_shell_exit_codes.py`（十六发，零网络零凭据：走外壳自带的 `UV=${UV:-uv}`
  注入缝，递假 uv）把外壳的**退码分派**从口径变成有载体的闸，逐支各钉：表没印出来 = 2、
  档位段掉了 = 1、探针自己退 2 的归因不变、`tee` 写不进去归环境、help 出口不留落盘件。
  所以「改外壳那一支的码没有任何东西会红」不再成立。**仍成立的那一半要说精确**：改
  `render_tiers` 的中文措辞而外壳仍按旧字面量 grep，本件**逐字不红**——假正文里那四个字是抄件，
  与打印件没有 import 关系，故那一格仍是留痕而不是闸。**新增的另一半有闸**：`--json` 出口的在册键集
  由 `test_the_json_exit_carries_the_registered_keys_and_no_verdict_line` 现量钉住（六枚无条件键），
  探针 JSON 换形而外壳仍按旧键复核会当场红。**为什么键名有闸而措辞没有**：键名是机器读的
  （下一通拿来 diff，分叉会伪装成「读数变了」），中文锚串是人读的（只造成假警报）——
  代价不同，别读成「一条已修一条没修」。
  **同批一枚会重犯的 shell 侧事实**：`PIPESTATUS` 会被**前一句赋值自己重置成单元素**，所以
  `CODE=${PIPESTATUS[0]}` 与 `TEE_CODE=${PIPESTATUS[1]}` 分两句写，第二句就是 `unbound variable`——
  配 `set -u` 直接终止脚本，而**终止点落在末行 `exit` 之前**，交回的是 shell 的 1 而不是本文件任何一档
  （本批现量：那样写之后那一通 **11 发红**）。与 `rules/evaluation-03.md` 那条「`$var` 紧跟全角标点
  被并进变量名」同族——两种坏法都把终止点挪到脚本自己的退码之前，所以 shell 件的锚必须包含
  「它交回的是哪一档」而不只是「它说了什么」。
- **两臂对照里的「过」取 `PASS` 而不是「不扣分」集合，且那张表必须自己说破值域不对称**（2026-12-23 格 31 §14）：
  `PASSING_VERDICTS = {PASS, UNJUDGABLE}` 的定义是「不扣分」，`UNJUDGABLE` 说的是**我方没有那条载体**；
  拿它算「两臂都过」会把四道追问题读成「两条链都答对了」——规矩 10 在这一格的载体既不是码也不是秒，
  **是分格名**。故 `agent_run_integrity.arm_split` 逐题分格按 `TaskVerdict.PASS` 判，且五格必须**齐**——
  尤其 `unpaired`：「另一臂压根没跑出这题」并进 `neither` 等于把量具的断裂记进链的分数。
  **两处口径在 2026-12-23 格 34 改了口**（原句「故 `probe.arm_split`……`collect` 今天仍会单题异常
  中断整跑」）：名字搬了件（见本末条「从越线件里搬东西出来时」），而 `collect` 从本格起
  **单题隔离而不是中断整跑**——于是 `unpaired` 从「崩了才出现」变成了**常态形状**，
  它同时也接进退码（`integrity_problems` 第 ② 问），不再只印一行红话。
  **连带最要紧的那条**：`fixed_verdict` 的 `pass` 不判答案内容也不判工具（值域 3 档而 agent 臂 5 档），
  于是「完成率 7 → 13」这类差额**不构成任何一侧更强的证据**——2026-12-23 那通真上游读数里
  「只固定过」的 6 题在 agent 侧全是 `missing_tool`，全部落在这一格上。
  所以那张表自己必须印出第 ④ 句（值域不对称 + 要答「该走哪条」还缺内容判据）：
  **表会被抄走而注脚不会跟着走**。锚 `test_the_compare_block_prints_the_split_and_declares_the_value_domain`
  （这段自我声明在上闸之前是**零用例锚**，与「shell 与 python 靠一枚中文锚串耦合，零闸读」同族）。
  **那句「还缺内容判据」在 2026-12-24 格 47 就地改口**（见本文件末条「内容轴是第二根轴而不是
  第六枚判定」）：判据有了载体，而第 ④ 句改说的是「替身档那一列恒 miss，所以内容差额仍欠一次带
  凭据的上游跑」——同批把锚加了反向一半（`assert "零载体" not in block`），否则改口的正文
  会被旧句子原地推翻而门禁一字不红。**这类在册句子改口时要连「旧句在场」也钉成断言**：
  只断新句在，改回旧话仍绿。

- **交回给人跑的东西，「粘贴形状」只是一半，另一半是「它落在哪、按什么名字找得到」**（2026-12-23
  格 31 §15，同一条口径的第四次现量，而三种坏法各不相同）：① 一条 76 字符的线被终端折成三段，
  **尾段被当成命令执行**（`permission denied: /tmp/agent_real_run2.txt`），而那次 `tee` 已经建出一个
  347 字节的 `.txt`——**它长得像一份读数，里面装的是脚本那句报错**；② 换成 `read -rs K&&…` 在无
  TTY 的通道上交回**全空**（stdout、stderr、落盘件皆无），因为 `read` 返回非零让 `&&` 后半支
  **压根没执行**，于是「什么都没跑」与「跑成功了」在可见性上逐字同形（这一族里最坏的一种，
  前三次至少留下一张错表或一句报错）；③ 我预告「去 `/tmp/agent-tasks-upstream-*.txt` 取最新那份」，
  而本机 `TMPDIR` 指向 `/var/folders/…/T/`，那条 glob 零命中（判据 `echo $TMPDIR`）——按我给的
  名字去找会误判成「没跑」。合起来：**给人跑的处方要同时给「多长」「怎么取值」「落到哪个路径」，
  并且复算前先证那份件是文本**——同一批现量到 `grep -c` 在被并发 `tee` 打断的 UTF-8 上**静默交回空
  且退 1**，而 `grep -ac` 回数 `1`（「没有命中」与「它不肯读这个文件」同形，是规矩 12 那一族
  「无异常不等于有结果」的第四种载体；前三：rowcount、跨管子的串比较、非递归 `list_objects`）。
  配套动作：别拿固定名的 `| tee` 盖掉外壳自带的 `OUT`（它默认带树锚与秒级时间戳，就是为了
  让两通不互相覆盖），以及**同一份落盘件不许被两通并发写**。

- **「这一跑成不成立」与「这张表配不配叫基线」是两族判定，共退码而不共话**（2026-12-23 格 34）：
  `baseline_verdict` 那四问红了改任务集与标注，而 `agent_run_integrity.integrity_problems` 那三问
  （有题未跑成、两臂题数不等、`--repeat` 两通判定不同）红了改网络与量具。并成一族的代价是规矩 10
  那一族的又一枚载体，且这次的载体不是码也不是秒而是**红话的主语**——写成「判据未成立」，
  下一位就会去调判据。两族各自进 `problems` 清单、共退 1，措辞与归属分离
  （锚 `test_the_two_families_stay_apart`，它断的是四问的输出里**没有**「未跑成」那句话）。
- **单题失败的新档叫 `unmeasured` 而不许叫 `unjudgable`**（同批）：格 31 §8 ③ 在册给的候选是
  「该题落 `unjudgable` 并继续」，本格**否掉它**——`unjudgable` 的含义是「我方没有那条载体」
  （四条追问题落在那儿），把「上游没答」折进去会让「缺出口」与「缺读数」共用一格。故它既不是
  第六枚 `TaskVerdict` 也不是 `UNJUDGABLE`：不进 `verdict_counts`、不进 `failures()`、不进分母，
  只以表上一行申报 + JSON 一个键存在。**而分母必须跟着改成跑成的题数**——仍按 `len(tasks)` 就是
  把「没量到」记进「没通过」，于是洞越深完成率越低（与本仓「交 `None` 而不是 0」那一族同源）。
  锚 `test_a_single_upstream_failure_holes_only_that_question`、
  `test_the_denominator_follows_the_questions_that_ran`、`test_render_holes_names_the_key_and_kind_and_refuses_to_call_it_a_failure`。
- **单题隔离的 catch 面仍只是那一枚自有信号，且两臂对称**（同批，承本文件「退 2 有四枚成因」那条）：
  分派表只有一个判据——`ModelCallError` = 「上游那一跳没跑成」记洞并继续；其余异常（`TypeError` 一类）
  = 量具自己坏了，**不在循环里 catch**，照旧逃到 traceback。少了这一分，「图坏了」与「上游坏了」
  就混进同一档，而我方 bug 从此在表上长成「上游有点不稳」。反向那半同批落地：
  **只修 agent 臂会把一次中断放大成整列 `unpaired`**（另一臂全跑出，缺的那几题看着像两臂不可比，
  其实是一臂断了），所以洞与 `unpaired` 分别申报、`collect_fixed` 同形改。锚
  `test_a_gauge_bug_is_not_swallowed_as_a_hole`、`test_the_fixed_arm_isolates_the_same_way`、
  `test_a_tier_where_nothing_ran_still_refuses_the_whole_run`（全灭仍退 2 不印表，保住既有那条锚）。
- **凡「某旗标验 X」的在册句子，要能指出哪一发用例在 X 不成立时红**（2026-12-23 格 34 现量，
  本文件自己那条「可复现性那一问」欠了三轮）：`--repeat` 的 docstring 自称「可复现性那一问的兑现方」，
  而四问**无一读它**，且两处静默折法都偏向好看那一侧——`suite_metrics` 的通过集合按 key 去重
  取**任一通通过**、`arm_split` 按题号折成一枚判定取**后一通**。所以那句在册的话不仅没有牙，
  它还**主动把不一致洗成一致**。修法是把折法说破并点名：`repeat_conflicts` 交回「题号 + 那几档判定」。
  推广到任何旗标：先问「它假设的那格坏了会红在哪一发」，答不出就是那句话还没兑现。
- **从越线件里搬东西出来时，旧名要么钉「不在场」要么明写是转发**（同批的形状教训）：
  `arm_split` / `render_compare` / `ARM_SPLIT_KEYS` 逐字搬进 `src/kb/tools/agent_run_integrity.py`
  后，探针仍自用 import 了 `render_compare`——**但它已从探针的 `__all__` 摘掉**，否则两处入口
  会被读成两处真值。这一格唯一的闸是 `assert not hasattr(probe, "arm_split")`
  （`test_arm_split_and_compare_survive_the_move`）。连带两条搬移的价：① 新件对 `probe` 只能
  `TYPE_CHECKING` import（探针运行期 import 新件，运行期再引就成环），代价是 `_arm_name` 只能用
  `getattr` 而不是 `isinstance`；② **搬出 127 行不等于越线件收口**——同一批新账又把它抬回去，
  现量以 `wc -l src/kb/tools/probe_agent_tasks.py` 为准，别拿「搬过一次」当「已达标」。
  **两处都在 2026-12-24 格 36 销账**：① 三枚结果值对象下沉成形状叶子之后环不再成立，`_arm_name`
  已回到 `isinstance`；② 探针现量在 800 行以内（同一判据复跑，别抄本格写下的数）。
  **但这条「越线」在本仓是新增件的自我约束，不是门禁**：判据两条——
  `wc -l $(find src -name '*.py') | awk '$1>800 && $2!="total"' | wc -l` 现量 6 份
  （含本族自己的 `agent_stub_world.py`），`grep -rln "单文件最大" tests/ src/ | wc -l` 现量 5 份
  而**五份全是 docstring 里的自陈**，没有一发用例断它。写这句是为了别让下一位以为「800 行」
  有一条闸会响：它靠人读，而人读不到时它就不存在。
- **搬移的代价只有在「落在依赖方向上」时才可销，而销它靠下沉而不是靠长期 `getattr` 顶着**
  （2026-12-24 格 36）：格 34 那笔代价看起来像实现细节，实际是**形状住错了家**——形状住在入口件里，
  判定件要引入口件，方向就成了环。修法是把形状搬成叶子（`agent_run_shapes.py`），环一消，
  `isinstance` 自然回来。**登记代价时要写清「为什么当时只能这样」**，否则下一位读到的是一处
  审美妥协，不会去解环。一条反向的理由：`getattr` 版在「有人给 `FixedResult` 补一枚假的 `tier`」
  时**静默拿错臂名**，而那正是格 30 立过的口径（臂名与判定来自两条链要当场抛，不许折）。
  连带一笔台账写法：**一次搬移同时收掉两债（越线 + 代价）时要分开记**——两债的兑现判据不同
  （一条 `wc -l`、一条 `isinstance` 复原），并写成「重构完成」下一位只会去查行数。
- **有两个互不相干读者的共用句要住叶子，别住其中一位读者家里**（同批，`observed_label` 的落点）：
  结局那一格的文本同时被 `render_rows`（印在表上）与 `check_judge_self_validation`（写进红话）消费。
  住打印件 ⇒ 判定件反引打印件（一次方向倒置）；抄两份 ⇒ 在「`None` 说的是**中断**而不是
  「没有结局」这一格上分叉，而那正是红话主语的归属。**判据是「有两个读者」这个事实，
  不是「它只有四行」**——按行数决定住哪会让第二次出现同样形状的函数各住各家。
- **结构闸一族：正向判据必须配反向对照，且射程要按「族」划而不是按「同目录」**（同批三发新锚）：
  探针搬成四件之后加了三发——`test_the_moved_gauge_names_are_not_redefined_in_the_probe`
  （按 **AST 定义点**扫，不按 `hasattr`，因为探针运行期 import 了多数搬走的名，`hasattr` 恒真）、
  `test_each_moved_name_is_actually_defined_in_its_declared_home`（反向对照：名单里每枚确在新家，
  否则正向判据会在改名或再搬走时**静默变绿**，与「量具侧只此一份桩」同一写法）、
  `test_the_gauge_modules_import_in_one_direction`（四件之间只许单向）。
  **这一族当场量到自己的射程写宽了**：方向判据第一版按「同目录全部」扫引用，形状叶子立刻被它
  自己为了 `TIER_CHOICES` 引的世界件判红——收窄到「四枚量具件之间」，而「世界件为何可引」的理由
  住在被引那件的 docstring 里。它是规矩 24 那条「RED 档不检验判据自身的自洽性」的同族：
  那一通的**红位置**在射程而不是在待防的方向倒置上，只看「会红」就会把两件事当成一件。
- **登记表制闸的专属坏法是「登记表自己退化」，反向对照挡不住它，要另配一发**
  （2026-12-24 P8 第三轮 格 37 立 `tests/test_rules_shard_coverage.py` 时学到）：一旦主题表按
  「人工点名的路径前缀 + 锚串」筛，那么**锚被改词、路径被改名之后，全部方向判据同时恒真**
  （没有声明就没有空挂，没有锚就没有漏挂）——闸从「守住一件事」静默变成「不再指着任何东西」，
  而 `make test` 一个字都不红。故这类闸必须有一发「登记表今天仍绑定」的用例
  （`test_the_topic_registry_still_binds_to_something`：每枚主题都要仍存在至少一枚既声明又带锚的件）。
  这一发与本条头一句的「反向对照」**不是同一件事**：反向对照证的是「坏输入会红」，这一发证的是
  「判据还有对象」；前者在场而后者缺席时，一次重命名就能把闸掏空。同一批另有两处实测口径：
  **阈值要量**——把裸 `runner` 收进 CI 锚表后，闸红在八份无关片上（命中物全是 `runner.run_once`
  这类我方对象），于是漏挂阈值取 2 而非 1，且「顺带提及」与「承载口径」的差别本身要写成判据
  （正反对照里保留「只一枚锚不红」那一格，见 `test_the_three_judgements_have_teeth`）；
  **计数判据一律 `| wc -l`**——`| head -N` 显示 N 行不等于命中 N 处（本格就这么把 9 读成 6）。
- **一份测试文件覆盖三枚源件是刻意取舍，必须写明它覆盖的是「搬家的结构」而不是「三件的行为」**
  （同批）：三枚新家（形状 / 打印 / 判定）的用例仍按历史住在 `tests/test_tools_probe_agent_tasks.py`
  与 `tests/test_agent_run_integrity.py` 里，新加的结构闸只管方向与定义点。不写这句，下一位会
  以为「新件该有自己的测试文件」而再开一份，那份与前两份**重叠且没有对账**（本仓「两族用例互顶」
  那一族的又一枚载体）。要收窄就先收窄**判据**而不是先搬文件。
- **`按题计费` 那枚跨件锚串：搬移被外部 grep 的字符串时要先数谁在引它**（2026-12-24 格 36
  的在册改口）：格 31 登记「shell 与 python 靠一枚中文锚串耦合，零闸读」时，python 侧住在探针里；
  本格把 `render_tiers` 搬进 `agent_run_report.py`，锚串的**语义**与钉它的用例（
  `test_render_tiers_marks_whether_the_real_tier_was_measured`）都没变，**只有「它住在哪份文件」
  这一格旧了**——所以那条在册句子要改口径而不是撤销。判据按**文件名**而不是行数：
  `grep -rln --exclude-dir=.venv --exclude-dir=.git "按题计费" .` → 2026-12-24 现量 5 份件，
  而其中**真构成耦合的只有两枚**（打印件 `agent_run_report.py` 输出它、外壳
  `scripts/probe_agent_real.sh` grep 它），另三份是台账引文、本片引文与用例。**句数不是行数**：
  同一份件里出现三次（定义、docstring 里那句警告、用例断言）只算一份——**这条判据我自己第一版
  就写成了「命中三处」而没现量**，复跑量到的是 15 行 / 5 份件，正是规矩 25「写计数债必须同时写
  判据命令」要挡的那格。命中数**少于两枚**（打印件或外壳缺席）才说明有一侧改了措辞而另一侧仍按
  旧字面量 grep，坏方向仍是**假警报**：人会重跑、多烧一遍配额，而不是假绿。
- **门禁全绿不等于真 CLI 能跑：问「这发用例起没起进程、走到哪一行退的」**（2026-12-24 格 36 §9）：
  搬移打印层那天三份量具件 76 发全绿、全库 `make test` 7341 发全绿，而「搬家后 `python -m
  kb.tools.probe_agent_tasks` 还认不认得自己的入口」是**零覆盖**——门禁里唯一的真子进程用例
  （`tests/test_agent_compare_arms.py::test_the_cli_refuses_the_upstream_tier_without_an_exported_key`）
  在**印表之前**就退 2，另两发覆盖打印形状的（`test_a_mixed_tier_list_hands_clients_only_to_the_upstream_tier`
  与 `test_the_compare_block_prints_the_split_and_declares_the_value_domain`）分别是 in-process
  `probe.main` + `capsys` 与直接调函数拿返回值。`__all__` 少一名、四件之间搬出循环 import、
  跨件锚串改口不同步，三族都会让 CLI 直接 `ImportError` 而 pytest 一字不动。
  所以「量具入口件搬家」这类改动的验收里要有一发**人工真子进程全桩跑**（`--compare-fixed`，
  期望退 0 且五段输出齐），并在台账注明它是资产不是门禁——它不进 `make test` 也不进 CI。
- **汇总同数而逐题换人这一族跨档也成立：跨档只比逐题分格，不比标量**（2026-12-24 格 36 §9 现量）：
  全桩那通的固定臂交回 13/20 过，格 31 §14 那通**真上游**的固定臂也交回 13/20——同一个数、
  两个集合（桩档那 13 全在 `both` 格里即 `只固定过 0`，真上游那 13 是 `两臂都过 7 + 只固定过 6`）。
  拿「固定臂完成率」这一个标量跨档比，会把「桩把 agent 臂喂得太好」读成「两条链打平」。
  这句此前只在**同档两次跑**之间说过（格 31 那条方差），本通把它扩到**档与档之间**；
  判据是 `arm_split` 交回的五格计数而不是任何一列汇总。

- **内容轴是第二根轴而不是第六枚判定**（2026-12-24 格 47，§9 第三条的前置落地）：答案正文那一维
  落成 `ContentAxis`（`hit / miss / na` 三档）+ `TaskRecord.content` + `TaskReport.content_counts`，
  **不给 `task_verdict` / `fixed_verdict` 加参数**——判据层与折表层的「不许顶替」各钉一发
  （签名一发 + `suite_metrics` 里不得拿 content 加权完成率那一发），只钉签名挡不住有人在折表时
  写 `passed if record.content is HIT`，那样完成率就悄悄换了定义。三格形状都要记住：
  ① **`content` 默认 `na` 而非 `miss`**——`miss` 是一个断言，从没写过这一列的旧账没资格说；
  默认成 `miss` 会让加列这件事把全部历史假账集体刷红，而「量具没接线」与「链答得差」同形。
  ② **`content_counts` 刻意无默认值**（漏交 = TypeError），与 `verdict_counts` 同律：三档全零
  在算式上不可能（和数必须 == 条数），给默认就是给一条能静默交空表的路。
  ③ **它不进任何分母**：完成率、工具准确率、`arm_split` 五格一律不认识它，表上另立一列 +
  指标段另印一行「正交列」。**为什么不叫「指标 5」**：那四枚都有「该动哪个旋钮」的主语，
  而这一列的主语是答案生成 + 检索窗，混进编号表会让人去抬错误的旋钮。
- **挑锚点的三条硬约束，与「够不着」不许靠删锚解决**（同批）：`CONTENT_ANCHORS` 是
  `题 key → 锚点组`的侧表（**组内「或」、组间「与」**——写成平铺的或会让「只说限额不说已用」绿，
  而那正是 `travel-sum-not-per-line` 要挡的一格），三条约束：① 锚不许在题干里在场（复述问题就刷绿）；
  ② 锚必须在系统看得见的知识段在场；③ 数字锚按数字边界匹配（seeded 金额互为后缀
  `1200.00 ⊃ 200.00`、`880.00 ⊃ 80.00`，裸 `in` 会让一个金额顶替另一个）。
  **②被自己的实现现量否证一次**：`travel-conflict-both-bases` 的国内那半（文档 02 标题）在替身档
  压根不进检索窗（那一格交回 12 / 11 / 14 / 28 四份），于是「留空那几题」挡不住「表里那一枚也够不着」。
  处置是**申报而不是删锚**（`ANCHORS_UNREACHABLE_IN_STUB`）：删掉它该题就只剩「说出国际那份」一组，
  「只引境外细则」会被算 hit，而那正是任务书 §3 第 2 项点名的饱和形状。**为什么不加第四档
  `unreachable`**：那一档说的是**量具的射程**而不是答案的性质，放进答案的取值里就是拿一列装两件事
  （规矩 10）。申报件的闸必须双向——多一处够不着要红（新债立案），申报那枚变得可及也要红（旧话过期），
  且**拼错的锚名要单独挡**（`test_the_declared_gap_names_anchors_that_exist`）：上一发只比题 key，
  锚名写错会留下一张按假名单去找的债，而人找不到就以为修好了。
  **连带一条读数纪律**：替身档三档桩在内容轴上**逐字同数且恒 miss**（正文是同一枚常数
  `ANSWER_LINE`，压根不复述任何值）——这既说明这一列**不吃 `tier`**，也说明它今天
  **量不到桩的差异**。「miss」因此有两种成因（链没点出 / 知识压根没进窗口），
  而 §9 第三条要升结论必须先看带凭据的上游跑，不能拿替身档那 9 枚 miss 写成结论。
  **格 49 就地收窄那句的射程**：「两种成因」只说**内容轴**那一列；**漏调那一侧**今天已从
  「三档未分离」推进成五档在册（见下两条），所以 §9 第三条欠的**不再是归因，而是那一跑本身**
  ——`MODEL_TIER_RESIDUAL` 要升结论只剩换 `llm_model` 复跑这一枚旋钮。

- **漏调的成因分档住在只读结构量里，五档中只有四档是结论，而「输入全是计数」不是洁癖**
  （2026-12-24 P8 第三轮 格 49，把格 38 §7 那句在册欠账「漏调 11~12 的成因未归因……它需要一枚
  新的留痕」推进掉）：立项条件是**双面**的——既要 roadmap 那三档当场可分，又**不许为此新增任何一处
  印正文的通路**（`kb-upstream-probe` 第 4 条只打类型、`FailureKind`、状态码与计数，理由是正文里
  可能有账号信息）。这两面同时成立只有一条路：**让正文结构上到不了报表**，而不是「记得别印」。
  故 `DeclarationFacts` 只有三枚 int、`classify_miss` 只有两枚 int，反向闸是
  `test_declaration_facts_carries_no_text_from_the_payload`（钉的是值对象里**没有 str 字段**，
  不是钉「打印件没印」——后者挡不住有人下一步把描述加进字段里）。四条口径：
  ① **`declared` 数条目枚数而不是合格条目枚数**：分母必须是「模型看见了几个格子」，否则一枚名字为
  空的声明会同时从分子与分母被抹掉，于是「3 枚里有 1 枚空」与「只有 2 枚」在表上逐字同形
  （规矩 12 那一族，载体从 rowcount 换成计数）；M3 那枚变异（改数合格条目）**实测红两发**而不是
  预告的一发。
  ② **优先级即语句序**：我方两档（未声明 / 描述空洞）→ 量具侧（无锚不可判）→ 题集 → 模型残差。
  理由与「一次装配失效会让后面每一档的读数都失去含义，而它不会让表上任何一格变红」是同句话，
  改序就是改判据（M1 把题集提到我方之前，红 `test_our_side_tiers_win_over_the_question_tier` +
  `test_nothing_declared_beats_every_later_tier`）。
  ③ **第五档说的是载体缺口而不是结论**：20 题里 11 题压根没有锚点侧表（格 47 的 `na` 半），
  于是「题集本身」那一档对它们**结构性不可判**；把它写成 `MODEL_TIER_RESIDUAL` 就是把「我方没有
  那条通路」念成「是模型那一档」——与格 28 那次把 `ask_missing_param` 的零生产者读成
  `wrong_outcome` 同一种顶码。**为什么不并进残差**：并进去以后那张表再没有一处说「量具有洞」，
  而洞与结论在报表上必须不同形（规矩 10 在本族的第五种载体）。
  ④ **`MODEL_TIER_RESIDUAL` 的 `residual` 是刻意的**：它是排除法剩下的，不是被哪一发实验**证出来**
  的。升它只有一枚旋钮——同一棵树换 `llm_model` 复跑（`core/config.py`），而那一跑需要凭据，
  所以本格读数里那 4 题只能读作「我方三项都不在场」，读不出「模型不行」。
  **`TOOL_DESCRIPTION_HOLLOW` 只覆盖「提示与工具描述」那一档的结构半**（名字或描述空白）；
  描述合格却与题面不匹配的另一半今天**零载体**，两半不许互顶。

- **同一列上「未量」与「判不了」不许同形，而两枚闸互补这件事是变异测出来的**（同批）：
  `TaskRecord.miss_cause` 是三值的——`None` 说**调用方没递结构量**、`ANCHORLESS_UNSEPARABLE` 说
  **递了而我方没有判「题集」那一档的载体**、其余三档才是结论。三格两两不许互顶，落点在两处：
  打印层五档**全列出含 0** 并让「未量」自成一列（`test_unmeasured_and_anchorless_do_not_share_a_cell_in_the_block`），
  固定臂交回「这一臂**没有工具面**」那句话而不是一张全零表（`test_the_fixed_arm_block_refuses_to_borrow_the_agents_cause_column`）。
  **两枚闸不是冗余**：值对象自洽闸（`TaskRecord.__post_init__` 里「非 `MISSING_TOOL` 不许挂成因」）
  与调用点条件（`build_record` 里按 verdict 分流）各挡一族输入，而**只有变异说得出这一点**——
  M5 撤值对象闸红 `test_a_cause_on_a_record_that_did_not_miss_is_refused`；
  M6 撤调用点条件红 **`agent_metrics.py` 抛的 `ValueError` 而不是任何断言**。红位不同 = 覆盖面不同，
  拿「反正都会红」当理由删一枚，就会有一族输入两边都不管。
  **接线要钉调用式而不是钉数值**（承本文件「`or 0` 会把没记到洗成很省」那条）：M4 把 `run_task` 里的
  `declaration_facts(nodes.registry.payloads())` 换成硬构造 `DeclarationFacts(3, 3, 3)`，
  **既有 34 发按数值筛的用例逐字绿**，只有 `test_run_task_measures_the_declaration_from_the_assembled_registry`
  那一发红——它断的是「`declaration_facts` 有没有被调 + 拿什么 payloads 调」与「`build_record` 收到
  什么 kwargs」，不是「数等于 3」。硬构造能让任何按数值筛的用例绿，而那张表从此说的是
  「我假设声明是合格的」——**不是没踩到，是它没有能响的形状**。
  替身档那通真读数的落点（判据 `uv run python -m kb.tools.probe_agent_tasks --compare-fixed`）：
  `[agent/keyword]` 五档 `tools_not_declared=0 tool_description_hollow=0 anchorless_unseparable=1
  question_leaks_answer=0 model_tier_residual=4`，**`未量=0` 才是接线覆盖每一格的证据**；
  它哪天变成非零说的不是「链变差」而是**有一处调用点绕过了接线**。
  反向要一起记住：`tools_not_declared=0` 与 `tool_description_hollow=0` 在替身档是**必然**
  （注册表由我们自己装配、三枚工具名与描述都齐），它们只证接线在跑，**不证上游侧没有装配失效**——
  拿这两个零写成「我方声明没问题」是一次顶格。
