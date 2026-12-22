---
paths:
  - "src/kb/services/mcp/**"
  - "src/kb/services/agent/**"
  - "tests/server_gate.py"
  - "tests/mcp_demo_child.py"
  - "tests/test_mcp_stdio.py"
  - "src/kb/llm/tool_attempt.py"
  - "tests/test_agent_layering.py"
  - "src/kb/services/agent/tools/upstream.py"
---
# agent · 第 07 片（自动分片，内容逐字搬自 `agent.md`）

> 母文件 `agent.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **MCP 的 stdio 层**（`src/kb/services/mcp/`，2026-12-20 P8 第二轮格 3；量具全部在
  `tests/test_mcp_stdio.py` + `tests/mcp_demo_child.py`）。这一层的口径有七条是**只有真连才说得清**的，
  所以它们不能靠上面那条桥的 docstring 传递：
  - **分工是「契约 / 传输」两半**：`agent/mcp.py` 管远端说的是**什么**（全名 allowlist、前缀、注册期闸、
    去毒限量），`services/mcp/` 管**怎么真的连上**（子进程、握手、发现、同步封套、生命周期与超时）。
    真包（`mcp` / `langchain_mcp_adapters`）的 import **只住这一层**——上面那条桥吃的是已归一化的
    发现清单，把真包塞进它会改 `tests/test_agent_layering.py` 的放行名单，而那份名单**刻意不含**
    `langchain_mcp_adapters`（它同时是「不在名单里的第三方」的探针）。**本层不住 `llm/`**：
    MCP server 不是模型通路，它的失败已由 `llm/tool_attempt.py` 在工具那一跳统一记账，本层再造一套
    重试/熔断就是规矩 6 要挡的第二入口。**本层只交两样**：一条活会话，以及「到点没回」这一事实。
  - **一条射程事实（2026-12-22 任务 6 的 E 起换口径）**：那条「`services/agent/**` 不得 import
    供应商 SDK」的 AST 闸按 `_agent_modules()` 只 glob `services/agent/**`，**至今不覆盖
    `services/mcp/`**——这一点没变，变的是「MCP 层没有结构闸」那半句。它现在由
    `tests/test_agent_layering.py` **第 5 节**用一份**独立名单**覆盖（「别在 MCP 层造第二套上游
    客户端」由此从「模块头口径 + review」升为有闸）。三条口径要跟着改：
    ① **两份名单不许合并**——`langchain_mcp_adapters` / `mcp` 在这一层是存在的理由，而在 agent 侧
    恰好是「不在名单里的第三方」探针的**靶子**，共用一份则两处都判不对；
    ② 这条闸是**三发而不是一发**，且分工现量过（同一份注入，三种坏法各有归属）：禁名单那一发只认
    六枚 SDK/配置名，「第三方集合恰好三枚」那一发（`test_the_mcp_layer_has_exactly_three_third_party_dependencies`）
    能抓到**名单外**的新依赖（注入 `anyio` 时前者绿后者红），探针那一发管「名单被人写窄」；
    **只写第一条的话第二、三种漂移是静默的**。
    **枚数从两枚变三枚发生在 2026-12-22 的 D 格，且它不是放宽**：多出来的是 `sqlalchemy`——
    `services/mcp/reads.py` 的角色闸要一条 `Session`，而 `_imported_modules` 不分型别与标注
    （刻意：那一跳真的读库）。代价如实记：这条闸从此**不等于**「本层不碰数据库」，那句话本来也不成立；
    它的靶子始终是**第二套上游客户端**，而「不新增提交点」由 `tests/test_app.py::_COMMIT_QUOTA`
    的默认零配额钉在另一根轴上。**agent 层那一发仍是两枚**（`{sqlalchemy, langgraph}`），别把两个数当同一个。
    ③ MCP 层扫相对 import 时**必须换折锚点**（两个包名段数相同，只有**单点**那一支会折错，而它正是
    包内 import 那一支）——撤掉锚点参数的读数不是「漏判」而是**方向闸说谎**：纯包内 import 会被报成
    `services.mcp → services.agent` 的依赖边，而禁线那一发照样全绿（`docs/progress/p8-round3.md`
    格 22 §4 的 M8）。所以「agent 层的 import 禁线」这个说法从此要**按族点名**。
    覆盖到 `services/**` 的一直只有「不得构造 langchain 消息」那一发（第 2 节，root 就是 `services/`）。
  - **两个放行信号不可合一**：`_handed`＝「握手**有结论**了」（成功或失败都置位，放行 `__enter__`），
    `_finished`＝「常驻任务**真退出了**」（`close()` 等它才意味着子进程拆完）。合成一个是**必然超时**
    ——本模块第一稿正是那形状，症状是 `__enter__` 报「未在 20s 内完成握手」而远端 0.3s 就答完；
    2026-12-20 的变异复验把 `_handed.set()` 挪到等待之后，红法**不是断言不过而是夹具进不去**
    （1 error / 21.53s）。**另有一处同族但更轻的**：`close()` 的两条 warning 分支（任务取消后仍不退、
    join 后线程仍活）**至今未跑过**——要命中得伪造本层自己的 `Event`/`Thread`，那是在测提线木偶。
    所以「会话关干净」是**结果级**证据（`test_closing_the_session_reaps_the_child_process` 读
    `os.kill(pid, 0)` 抛 `ProcessLookupError`），而「关不干净会不会响」是未验项。
  - **超时之后这条会话就作废**：`future.result(timeout)` 到点抛的是**等待方**的超时，投进去的协程
    不会被取消（与 `llm/tool_attempt.py` 那条「协作式超时抢不动真挂起的线程」同族，这一跳挂的是
    **别人的 stdio 管道**）。超时后请求与响应的配对不可信（远端仍可能把上一发回给下一发，而那种答案
    在账上是**成功**），于是会话标成**滞留**、后续调用直接 `McpStaleSessionError`
    （锚 `test_a_tool_that_overstays_marks_the_session_stalled`）。**别把这一格读成「MCP 挂起已治好」。**
  - **`call_timeout` 的默认值必须大于 `agent_tool_timeout_seconds`（30.0）**：一次工具烧穿预算时
    要先咬人的是 `llm/tool_attempt.py` 那一跳——**只有它发得出 `tool_timed_out` 这个归因码**；
    本层的 60.0 是兜底，到点折进 `tool_unavailable`，处置人从「调预算」变成「查那个 server」。
    次序由 `test_the_two_default_timeouts_keep_the_attribution_order` 钉住（改小当场红），
    两枚默认值本身是**策略取值不是实测值**。**配置形状也在构造期挡**：`args` 给裸串会被逐字符拆成
    参数序列、`server` 会拼进**模型看见的全名前缀**所以按标识符形状挡（它是配置事实不是展示名）。
  - **异常族是一枚基类三枚子类，而子类会顶掉 `pytest.raises` 的区分力**：
    `McpTransportError(ToolExecutionError)` ← `McpStaleSessionError` / `McpSessionClosedError` /
    `McpUnsupportedContentError`。挂 `ToolExecutionError` 是为了走既有分派（桥上折 `tool_unavailable`），
    分三枚的理由是**处置人不同**（滞留与传输找那个 server，「会话已关闭」与「没发现就调」找我方那一行
    `with` 的作用域）。**只断基类会让「没发现就调」顶替成一次看似成立的超时**，所以本层的断言一律先看
    `detail["stage"]`（`initialize` / `tools/list` / `tools/call` / `closed` / `not_discovered`）。
  - **内容块 → `str` 的规则住在这一层，且必须住这一层**（上面那条桥只声明「非 `str` 当场报错」，
    而「远端回了一张图」这句话的成因是块类型）。规则：**只收 `type == "text"` 并用换行拼接；
    出现任何非文本块整条拒**。不「跳过非文本只留文本」——那会把「工具给了图」洗成「工具给了半句话」，
    而模型的预算按半句话算；同族另一格是**多块拼接而不是取首块**（只取首块在测试里读起来完全正常）。
    一条**已认的有损**：现量 `converted.ainvoke()` 交回的是**已拆包**的内容块列表（artifact 在进本层
    之前就脱手），所以「本通路只走文本」目前是**上游做的**、没有闸；改成 `.coroutine` 直调时
    「要不要交给模型」要显式裁决。
  - **失败短串只到形状为止**：`_brief` 折行并截 160 字符，远端自己写的那句话既不该撑爆日志也不该
    带出正文或凭据（与 `rules/evaluation.md` 探针那条「不拼 `str(exc)`」同族）。同族另一格：
    `create_session` 内部是 anyio task group，异常若**穿出**那层 `async with` 会被包成
    `BaseExceptionGroup`（真读数：`ExceptionGroup: unhandled errors in a TaskGroup (1 sub-exception)`），
    于是 `tools/upstream.py:call_upstream` 记的 `cause` 会变成「有一组错」而不是「哪个错」——
    `_unwrap_group` **只拆单支**，多支保留（两组错与一个错不是一个事实，规矩 10）。
  - 现行判定：三枚工具的执行都过 `services/agent/tools/upstream.py:call_upstream`，其余失败一律翻成 502 一族的 `ToolExecutionError`——工具那一跳往上只有这一个收口点。
  - **这一档跑在默认门禁里**（`make test` 就跑到，不要 `RUN_INTEGRATION`、不要容器、不要凭据），
    判据是「起的是本机子进程」而不是「起的是外部服务」；代价是 `make test` 多约 22s（2026-12-20 现量）。
    **它因此不得叫 `*_server.py`**：`tests/server_gate.py` 那个后缀 glob 是门控在册欠账的判据，
    而 `tests/mcp_demo_child.py` 是**被子进程执行的夹具程序**、压根不该进 pytest 收集
    （`test_every_server_module_routes_through_the_shared_gate` 当场炸过一次，处置是改名而不是放宽 glob）。
