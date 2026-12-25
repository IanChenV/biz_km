---
paths:
  - "src/kb/services/agent/**"
  - "src/kb/services/mcp/**"
  - "src/kb/llm/toolcall.py"
  - "tests/test_agent*.py"
  - "tests/test_mcp_stdio.py"
  - "src/kb/llm/tool_attempt.py"
  - "tests/test_llm_tool_attempt.py"
  - "tests/test_llm_toolcall*.py"
  - "tests/mcp_demo_child.py"
---
# Agentic 层的跨层规矩


> **本文件已于 2026-12-22 做分片**：正文逐字搬进同目录 `agent-NN.md`，
> 分片理由与验证见 `docs/progress/context-optimization-2026-12-22.md`。**没有一句规矩被删除**，
> 只做「哪一片在什么路径命中时才进上下文」的切分。别处按小节名引用本模块时，按下表回到对应片。
> 重跑分片用 `.claude/tools/context_rules_split.py`，校验用 `.claude/tools/context_rules_check.py`。

## 分片索引

> 每行是「片名（字节，命中路径）→ 该片内的小节名」。小节名**逐字留在本文件**，
> 所以按小节名引用本模块的指针仍指得到这里；正文在箭头指到的那片，没有一句被删。
> 路径只列前 3 枚（那是该片最贴的几枚），全量以片内 `paths:` 为准。

- `agent-01.md`（6261 字节，命中 `src/kb/llm/chat.py`, `src/kb/core/errors.py`, `src/kb/llm/toolcall.py`）
  → Agentic 层的跨层规矩 / Agentic 层的跨层规矩（Agentic 第一轮：`services/agent/**` + `llm/toolcall.py`） / 失败控制的入口没有变，图不持有模型 / `add_messages` 是按 id 合并，不是追加 / 未声明的 state 键被静默丢弃 / `recursion_limit` 只认 config 顶层，单位是超步，默认值是哨件 / 条件边与节点的类型注解会被运行时 `get_type_hints` 求值 / 不用 `ToolNode`
- `agent-02.md`（6135 字节，命中 `src/kb/api/chat.py`, `src/kb/llm/breaker.py`, `src/kb/core/config.py`，另 5 枚见片内）
  → （2026-12-19 开，
  P8 第二轮格 1）：执行段只 / 工具级熔断不再「仅 worker 路径」（2026-12-21 P8 第三轮 格 10） / 模型声明几条就交回几条 tool 消息，一条不能少
- `agent-03.md`（4000 字节，命中 `src/kb/llm/tool_attempt.py`）
  → 上游 `arguments` 有四种撒谎形状，只看得见一种 / 配额的计量口径是 `dispatched`，不是 `trace.ok` / 去重键与 token 估算都必须先把 `MappingProxyType` 摊平
- `agent-04.md`（5887 字节，命中 `src/kb/services/agent/tools/mock.py`）
  → 身份绝不来自模型 / 数值判定住工具内的纯函数，金额是整数分 / 演示数据住 src 且自带运行时读数
- `agent-05.md`（6050 字节，命中 `src/kb/api/chat.py`, `tests/test_api_agent.py`, `tests/test_api_agent_mcp.py`，另 2 枚见片内）
  → `audit_log` 的第一个生产者，两个字面值是对外形状 / 两闸两码，别互相顶替 / `period` 的 `current` 是哨件，时钟必填且无默认值
- `agent-06.md`（4657 字节，命中 `tests/test_mcp_stdio.py`）
  → `complete()` 是失败分派表的唯一入口，且新增了一个 `prefilled_codes` / 最终装配不带工具历史，facts 段不带角标 / 多次 `kb_search` 的 citations 按首见去重拼接后，「进来的次序就是相关性次序」不再成立 / MCP 桥的四条硬规矩
- `agent-07.md`（9673 字节，命中 `src/kb/services/mcp/**`, `src/kb/services/agent/**`, `tests/server_gate.py`，另 5 枚见片内）
  → MCP 的 stdio 层
- `agent-08.md`（2281 字节，命中 `src/kb/llm/toolcall.py`, `tests/test_mainline_lite.py`, `src/kb/evaluation/judge_spec.py`，另 1 枚见片内）
  → Evaluator 判不了「答不答得上」
- `agent-09.md`（4803 字节，命中 `tests/server_gate.py`, `tests/test_mcp_stdio.py`, `tests/test_api_agent_mysql.py`，另 1 枚见片内）
  → 新暴露出来、此前没写过的形状
- `agent-10.md`（59373 字节 / 534 行，命中 `src/kb/evaluation/agent_tasks.py`, `src/kb/tools/agent_stub_world.py`, `src/kb/tools/launch_env.py`，另 14 枚见片内；**2026-12-23 格 28 新增、格 29 追加三条、格 30 追加六条、格 31 追加十条并改口三处、格 34 追加五条并改口一处（`arm_split` 搬件 + `collect` 不再中断整跑）、2026-12-24 格 36 追加七条并改口两处（探针搬成四件 + `_arm_name` 回到 `isinstance`；「汇总同数而逐题换人」的射程从同档扩到**跨档**）、2026-12-24 格 38 追加一条凭据入口改口并把 `scripts/probe_agent_real.sh` 补进片内 `paths:`（现量 14 枚）、**2026-12-24 格 41 追加两条并就地改口一处**（「退 2 有四枚成因」补上「旗标」的第二例并把 `allow_abbrev=False` 写进那条；「shell 与 python 靠一枚中文锚串耦合，零闸读」收窄到只剩「表格档措辞」那一半），**格 41 那两条仍非搬移**；
  **2026-12-24 格 47 追加两条并就地改口一处**（新增的是内容轴那两格口径；改口的是「两臂对照里的「过」取
  `PASS`…」末段那句「还缺内容判据（今天零载体）」——判据已有载体，第 ④ 句改说「替身档恒 miss，
  内容差额仍欠带凭据的上游跑」，同批给那句锚加了反向一半）；并把 `tests/test_agent_content_axis.py`
  补进片内 `paths:`；**2026-12-24 格 49 追加两条并就地收窄一条**（新增的是漏调成因那两格口径；收窄的是格 47 末条那句「`miss` 因此有两种成因」——它仍成立但**射程只到内容轴那一列**，漏调那一侧今天已有五档在册），并把 `src/kb/evaluation/miss_cause.py` 与 `tests/test_agent_miss_cause.py` 补进片内 `paths:`（现量 17 枚）。**「刻意的新家」那一句自格 49 起指两批**：内容轴与成因轴都是「主题不同 + 体积已线」两判据一起中，**判据本体见该片头「格 47 起再覆盖」那段的两条**）
  → 判据的判据先于基线 / 四档失败不许折成一个 `fail`，且第五值不许并进第四档 / 成本那一列缺数不许按 0 补，且替身档里「缺 usage」本身就是红话 / `steps_exhausted` 是一枚码两个生产者 / 量具的桩坏了会长成一次上游失败 / `src` 不 import `tests` 的量具推论是「第二份桩」 / 「`src` 不依赖 `tests`」这条判据只许按 AST 写法引用 / 探针档的老规矩在本格多一维 / `--json` 里的枚举一律脱成 `value` / 普查「某符号还有没有调用方」必须按符号锚定
 / 量具自己起的服务端不许用 `send_error` 发中文短语 / 换真钟必须同时换状态里的起点 / 本机 stdlib `urllib` 连 127.0.0.1 都交给 macOS 系统代理 / 臂与档是两根正交的轴，不许折出第三臂 / 对照臂必须有第二枚判定，且缺维度交 NA 而不是 0 或 1.0 / `or 0` 会把「没记到」洗成「很省」，而「缺 usage」本身还要再分两族 / 退 2 有四枚成因而不是两枚 / 真上游档的 key 只从**启动**环境来——「这条链结构上读不到 `.env`」是假话 / 替身档的同题对照只证表形状，不证差额 / 量具的离线用例里必须有一发真子进程 / 在错的缝上造桩，会让断言跟着搬家 / 交回给人跑的东西要连「粘贴形状」一起验 / 量具的默认档必须自己声明「我没打网络」 / 钉 RED 时要问「这条断言在正确实现上会不会红」 / 组合处方要按「组合」验，不是按每枚旗标各验一发 / 外壳那句「顺手复核」必须先问自己结论的前提在不在场 / shell 与 python 靠一枚中文锚串耦合，零闸读 / 两臂对照里的「过」取 `PASS` 而不是「不扣分」集合，且那张表必须自己说破值域不对称 / 交回给人跑的东西，「粘贴形状」只是一半，另一半是「它落在哪、按什么名字找得到」 / 「这一跑成不成立」与「这张表配不配叫基线」是两族判定，共退码而不共话 / 单题失败的新档叫 `unmeasured` 而不许叫 `unjudgable` / 单题隔离的 catch 面仍只是那一枚自有信号，且两臂对称 / 凡「某旗标验 X」的在册句子，要能指出哪一发用例在 X 不成立时红 / 从越线件里搬东西出来时，旧名要么钉「不在场」要么明写是转发 / 搬移的代价只有在「落在依赖方向上」时才可销 / 有两个互不相干读者的共用句要住叶子 / 结构闸一族：正向判据必须配反向对照，且射程要按「族」划 / 一份测试文件覆盖三枚源件是刻意取舍 / `按题计费` 那枚跨件锚串 / 门禁全绿不等于真 CLI 能跑：问这发起没起进程 / 汇总同数而逐题换人这一族跨档也成立 / 内容轴是第二根轴而不是第六枚判定 / 挑锚点的三条硬约束，与「够不着」不许靠删锚解决 / 漏调的成因分档住在只读结构量里，五档中只有四档是结论 / 同一列上「未量」与「判不了」不许同形

- 别处按名指过来、而不在任何片首行的块内引导句：「2026-12-11 那四发 probe_tool_calling 真读数」→ `agent-09.md`、「2026-12-20 的真往返把吞参数的后果收窄一档」→ `agent-06.md`、「判据在 2026-12-11 的那一次真读数」→ `agent-08.md`、「工具那一跳的超时 / 重试 / 熔断在 `llm/tool_attempt.py`，不在 `services/agent/`」→ `agent-02.md`、「本轮不主张服务端结论」→ `agent-08.md`、「生产装配函数」（族内未寻得）、「那枚错接 retry 的变异：两档红法同时成立」→ `agent-02.md`。
