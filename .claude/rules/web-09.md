---
paths:
  - "frontend/src/dev/*.ts"
  - "frontend/src/api/mcp.ts"
  - "frontend/src/features/mcp/**"
  - "tests/test_frontend_stub_contract.py"
---
# web · 第 09 片（G 格新增的手工作品，不在 2026-12-22 那次自动分片里）

> **这一片是手写的**：母文件 `web.md` 已瘦到分片索引桩且低于 `context_rules_split.py` 的 `MIN_SPLIT`，
> 重跑它对本册是 no-op，所以新口径只能直接落一片并手改母桩索引行。编号 09 是接续号（08 为止是自动片）。
> 替身层的一般口径（装载条件、两道缝、五道对拍闸、CSRF 那笔绕开）在第 06 片，本片只收
> 2026-12-22 格 23（第 9 面）量出来的**三件新事实**。逐格读数在 `docs/progress/p8-round3.md` 格 23。

## 替身层的三件新事实（2026-12-22 P8 第三轮 格 23 的 F：`dev/mcpWorld.ts` + `dev/mcpResponses.ts` + `dev/envelopes.ts`）

- **应答表可以拆，但拆的那一刀会切断闸的射程——所以先修闸再拆文件**。
  `tests/test_frontend_stub_contract.py` 的
  `test_the_answer_table_emits_nothing_but_registered_projections` 原先按**文件名**点 `dev/fixtures.ts`；
  那份越过 800 行上限（本仓文件上限，非配置）而拆出 `mcpResponses.ts` / `envelopes.ts` 之后，
  拆出去的每一份从此**无闸**——而「无闸」与「扫过且干净」在文本层逐字同形，读者只会看到一发 pass。
  现况改成按 `dev/*.ts` 的 **glob 派生**，红话带 `文件名：问题` 前缀，另加 `_ANSWER_TABLE_FLOOR`
  下限名单（手法抄 `tests/test_frontend_dev_seam.py` 的 `_CLOCK_FLOOR`：**glob 落空会静默读到更少的文件，
  只有下限不满足才响**）。两枚对照都跑过：往拆出去的那份塞一枚未登记投影 → 两发红且带文件名；
  把目录常量指歪 → 下限守卫响。**连带纪律**：谁把这道扫描改回单文件名，就是在给拆出去的每一份模块脱闸。
  同族的 `tests/test_frontend_stub_values.py` **仍点单文件**（它的判据主语是 `grantWriteBody` 一族），
  将来给它补 MCP 值域时要同批改读文件方式，否则又是一次拆出去即脱闸——这一条是**在册未做**，不是已完成。
- **五道对拍闸「读不出嵌套层级」那句共同天花板，今天有了有名有姓的实例**。
  `docs/api.md` 的 MCP 小节里那张八字段的 `turn` / `probe` 表，在 `_STUB_TABLES` 的三种表种上
  **一种都不命中**（表头首格是 `字段` 而非 `元素字段`、锚点不带 `data` / `meta` 前缀、
  含「元素」那句已分给元素表）。硬登记要给它造第四种表种，而 `_is_the_table_for` 是三选一——
  加一支等于放宽**全部**构造器的判据。处置是把嵌套投影写成**不导出**的 `mcpTurn`
  （`_FUNCTION_HEAD` 只匹配 `^export function`，所以它结构性落在闸外），八键穷尽性交给
  `vue-tsc` 的返回类型标注。**代价必须点名**：`make frontend-build` 既不在 `make test` 也不在 CI，
  所以「少写一格会红」这句话的完整形式是「**有人跑过前端构建**才红」。
  别拿「`test_frontend_stub_contract` 48 passed」当那八格被对拍了的证据——它一发都没数过 `mcpTurn`。
- **替身演不到的档位要逐样点名并给理由，不要留白也不要硬演**。
  第 9 面（MCP 管理页）在 DEV 拿不到的三档：**404** 页面上没有入口（探针按钮只长在列表行上），
  要拿到只能手发一发 `POST /v1/mcp/servers/<没声明的名字>/probe`——给页面造一个「测一台不存在的」
  输入框等于把 DEV 演成真服务端没有的功能面；**403** 演不出，因为 `DEV_WHOAMI.role` 恒 `super_admin`，
  而**同一枚 whoami 喂三面**，改它会连带藏掉管理面与审计面（不是「换个角色」这么便宜）；
  **空声明**（`servers: []`）没有切换入口——那是部署事实，种子里就有三台。三档只能等真栈。
  推进方式按**台点名**（`DEV_MCP_PROBE_OUTCOME` 只列两台，另一台走 409）而不是造随机推进器：
  同一次演示两次跑出不同结论正是替身最不该有的性质。代价也点名——新增一台就得同时新增一条
  结果表条目，否则它演的是「探针必回 409」，而那不是意图。
- **拆文件的连带形状不是自由的**：`dev/mcpWorld.ts` 要复用 `dev/world.ts` 的三枚时间常数，
  于是它**反向 import** 那一份；所以可变的那份世界持有者不能并进 `world` 的 `world`（互引成环）。
  另有一条同批：界面消费的是**两枚端点共用一个渲染器**这件事，所以 `api/mcp.ts` 里
  `McpServerRow` **只声明一份**——抄两份的那一刻起「探针回执与列表不一致」在类型层就看不见了
  （与规矩 10「码之间不许互相顶替」同族，这一族的载体是类型而不是码）。