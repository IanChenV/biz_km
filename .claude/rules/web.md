---
paths:
  - "frontend/src/**"
  - "frontend/index.html"
  - "frontend/vite.config.ts"
  - "frontend/tsconfig*.json"
  - "frontend/package.json"
  - "frontend/components.d.ts"
  - "src/kb/api/static.py"
  - "tests/test_static.py"
  - "tests/test_frontend_*.py"
---
# 界面侧：写错会静默出错的那一族


> **本文件已于 2026-12-22 做分片**：正文逐字搬进同目录 `web-NN.md`，
> 分片理由与验证见 `docs/progress/context-optimization-2026-12-22.md`。**没有一句规矩被删除**，
> 只做「哪一片在什么路径命中时才进上下文」的切分。别处按小节名引用本模块时，按下表回到对应片。
> 重跑分片用 `.claude/tools/context_rules_split.py`，校验用 `.claude/tools/context_rules_check.py`。

## 分片索引

> 每行是「片名（字节，命中路径）→ 该片内的小节名」。小节名**逐字留在本文件**，
> 所以按小节名引用本模块的指针仍指得到这里；正文在箭头指到的那片，没有一句被删。
> 路径只列前 3 枚（那是该片最贴的几枚），全量以片内 `paths:` 为准。

- `web-01.md`（5792 字节，命中 `frontend/src/**/*.vue`, `frontend/components.d.ts`）
  → 界面侧：写错会静默出错的那一族 / 为什么界面比后端更需要判据而不是绿灯 / `vue-tsc` 按项目文件类型检查，不看导入图 / `components.d.ts` 是自动引入的产物且自带 `@ts-nocheck`
- `web-02.md`（12084 字节，命中 `src/kb/core/errors.py`, `src/kb/db/models/enums.py`, `frontend/src/api/envelope.ts`，另 6 枚见片内）
  → 契约里挑出来的、界面最容易写歪的九格 / `problems[].field` 是 loc 串而不是字段名（2026-12-24 P8 第三轮 格 49）
- `web-03.md`（5221 字节，命中 `tests/test_frontend_form_gate.py`）
  → 模板吃到的可能是 ref 对象，而不是布尔值 / `v-if="kb.hasMore"` 永远成立，那句话从此常驻，与数据无关； / 结构性不可能命中 / 两边同一个规矩 / 必须剥注释 / 源码里根本不存在的名字 / 不是文件行号 / 必须剥注释 / 别用 `perl -0pi` / 控件层的边界（枚数不进小节名，加一条不必改标题） / antd 控件的值域不含 null，而本仓「没填」的内部表示恒为 null / `ButtonProps` 声明里没有 `style` 格
- `web-04.md`（6945 字节，命中 `src/kb/db/models/audit.py`, `src/kb/services/agent/context.py`, `tests/test_frontend_form_gate.py`，另 1 枚见片内）
  → 「可选 prop」不等于「可以省略」 / 上限一类数字要按「谁抄」分三档，别混成一条禁令
- `web-05.md`（9451 字节，命中 `src/kb/services/acl/index_state.py`）
  → 真浏览器脚本会先撞上的三枚 DOM 事实 / 一枚 int64 在界面上显示成 double（2026-12-22 格 18） / 界面上那一格**不能**拿去与 `chunk.acl_version` 或对账读数做等值比较（`2^53` 之上已被抹平
- `web-06.md`（6772 字节，命中 `tests/test_static.py`, `tests/test_frontend_dev_seam.py`, `tests/test_frontend_contract.py`，另 5 枚见片内）
  → 账面坐标 / ：本通没取到服务端那一发的原值（要重起服务或读审计账），故只登记「显示值落在 `2^53`
  之上，因此不精确」， / 静态挂载与部署形状的两个假象 / dev proxy 下的「同源」是假的 / 每个 asset 一条 `request` 结构化日志是已登记的观测噪音 / 替身层（`frontend/src/dev/`） / 动态 import / 已登记的路径 / CSRF 令牌走 `localStorage` 是「绕开」不是「修好」 / 调用点字面量 / TS 结构上看不见 / 同一族「读源码文本」的闸会把注释里的名字数成使用点 / 替身层演的是哪几种档位（流式那一发 2026-12-22 起有了替身） / 两枚缝而不是一枚
- `web-07.md`（6184 字节，命中 `src/kb/api/chat.py`, `src/kb/api/stream.py`, `src/kb/db/models/qa.py`，另 1 枚见片内）
  → 流式替身演什么 / 它不演什么 / 两档在替身层不分岔是刻意的 / 执行级读数住在一份手工件里，不在任何闸里 / 手工件第 8 节起演「认不出的值」与「缺终帧」两族 / 「缺终帧」那一支走的是硬失败，不是软提醒，而这条分派只有一枚载体 / 问答面那两格事实，与 2026-12-22 起在场的帧载荷键集闸 / 限定必须跟着写，否则这句话本身是假话 / `chain` 不落库
- `web-08.md`（3354 字节，命中 `src/kb/api/chat.py`, `src/kb/db/models/enums.py`, `tests/test_frontend_values_contract.py`）
  → 帧里的枚举值标 `string` 而不收窄 / 档位是逐请求的，所以 `useChatRun` 的 `mode()` 是取值函数而不是快照
- `web-09.md`（7839 字节，命中 `frontend/src/dev/*.ts`, `frontend/src/api/mcp.ts`, `frontend/src/features/mcp/**`，另 1 枚见片内）
  → 替身层的三件新事实（2026-12-22 P8 第三轮 格 23 的 F：`dev/mcpWorld.ts` + `dev/mcpResponses.ts` + `dev/envelopes.ts`）
- `web-10.md`（手写片，命中 `frontend/src/features/qa/RetrievalTraceBlock.vue`, `frontend/src/api/qaTrace.ts`, `tests/test_frontend_trace_contract.py`，另 3 枚见片内）
  → 在线归因折叠区一族（2026-12-23 P8 第三轮 格 27 的 F：`RetrievalTraceBlock.vue` + `api/qaTrace.ts` + 第九道对拍闸）
  → **闸数从 2026-12-24 起任何片都不再点名**：计数句散在多份片里，抬一枚就要逐处改（2026-12-23
  现量过那一次），所以处置是删数留判据 `ls tests/test_frontend_*.py | wc -l`，正文在 `web-10.md` 末条

- 别处按名指过来、而不在任何片首行的块内引导句：「2026-12-18 四面未登记进 `router.ts`、两道门双双绿而产物缺席的实测」→ `web-01.md`、「2026-12-18 真 Chrome + 真栈 A/B 的 `:model` 实测读数」→ `web-04.md`、「2026-12-19 现量一发（`DocListPage` 的 `kb.hasMore` 未脱壳）」→ `web-03.md`、「2026-12-20 格 5-B 回填时的移前形态」（族内未寻得）、「第 9 格 2026-12-18 的库侧读数（退 1265、空串折叠、隐式默认）」→ `web-02.md`。
