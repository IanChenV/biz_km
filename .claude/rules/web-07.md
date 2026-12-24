---
paths:
  - "src/kb/api/chat.py"
  - "src/kb/api/stream.py"
  - "src/kb/db/models/qa.py"
  - "frontend/scripts/selfcheck-stream-stub.ts"
---
# web · 第 07 片（自动分片，内容逐字搬自 `web.md`）

> 母文件 `web.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **流式替身演什么**（`dev/streamFixtures.ts`）：两档都逐块发 `delta`、`meta.chain` 跟着请求换、
  正文每档带「替身」字样（挡的是**抄读数**不是 bug）、一个汉字被切在 chunk 边界上
  （`frameParser.ts` 立项的那条理由）、首字之前的两支（越界档位 422 + `problems[].field`、
  会话读不到 404）走**统一信封**而不是断流、停止那一支走 `AbortError` **拒绝**而不是自然收尾、
  未登记的路径当场抛。它交回来的仍是一枚真 `Response`，所以界面那四支判定跑的是**同一批代码**。
- **它不演什么**（`declareDevGap` 出声，是射程不是缺陷清单）：`error` 帧（两支触发都在真链路深处，
  编不出来 ⇒ 离线世界每一轮都是成功轮）、`ping`（`stream.py` 里 `ping_frame()` 有名字**零发射点**，
  演它就是演一条后端没有的通路）、引用与账目（本机没有可指的真块，`citations` 恒空、账目三格恒
  **null 而不是 0**，所以「展开引用」与降级标记在离线世界到不了）。**别把 `null` 画成 0**——
  那是规矩 10 在界面侧的同一格。
- **两档在替身层不分岔是刻意的**：2026-12-21 起帧形两档一致（`api/stream.py:meta_frame` 头注），
  2026-12-20 那批真栈读数写的「agent 档恒零 `delta`」按今天的服务端**是假话**。照旧读数写替身，
  离线世界就会演出一条真后端不走的路。分岔今天只落在 `meta.chain` 与正文两格上。
- **执行级读数住在一份手工件里，不在任何闸里**：`frontend/scripts/selfcheck-stream-stub.ts`
  跑的是生产 `streamChat` 本体（esbuild 打包后 node 直驱），证「替身字节能被 `frameParser.ts` 读回」。
  它**既不在 `make test`、不在 CI，也不在 `tsconfig.app.json` 的 include 里**（`vue-tsc` 不检查它）——
  理由与代价是：CI 的 backend job 不装前端依赖，而这一族既有纪律是「node 不在场就是红不是跳」，
  把它塞进默认门禁等于给全库加一个**静默跳过**的分支。所以它的读数只在有人跑过那一刻成立，
  形状同 `src/kb/tools/probe_*`（带前置、要人跑、退 0/1）。
- **手工件第 8 节起演「认不出的值」与「缺终帧」两族**（2026-12-22 格 19，26 项全绿）：
  第 9 格那条「认不出的枚举值原样显示」此前在流式这一族**一个载体都没有**——译名表声明成
  `Readonly<Record<string, string>>`，少一档 / 多一档 / 键名打错，`vue-tsc` 与 `vite build` 双双绿。
  现量到的形状是 `chain: 'hybrid'` 原样穿过 `frameParser` 而 `chatModeLabel('hybrid') === 'hybrid'`、
  `chatModeLabel('') === '（空值）'`，同时 `CHAT_MODES` 仍只两档——**认得出 ≠ 选得出**，
  并成一格就是给界面开一条「能显示而后端不发」的通路。
- **「缺终帧」那一支走的是硬失败，不是软提醒，而这条分派只有一枚载体**（2026-12-22 格 19）：
  `sse/frameParser.ts:finish(false)` 在 `terminalCount === 0` 时 `throw SseStreamViolation`，
  `sse/chatStream.ts` 把它收成 `onTransportError(code='stream_protocol_error')`，
  而 `AnswerDoneBlock.vue` 的 alert 与正文是**并列分支**（正文不被撤掉）。
  所以「不完整」与「没有」各有一支话术，`anomalies` 在这一支**恒空**——这是**分工**不是漏洞：
  两道变异各抓一半（改判成软提醒红 2 发、整段摘除只红 1 发），
  故不许把「有闸守着」写成一句（规矩 10）。
  **同一格留下一条硬判据**：写「这条通路静默失败」之前必须先跑一遍它——格 19 正是按「界面会演成
  答完了」立项并写了一处**结构上不可达**的修复（`finish` 先抛，抛了就到不了那段 `if`），
  由手工件那发 FAIL 抓出来并当场撤销。这是「拿证据缺口填一个肯定句」那一族在本册的第三次
  （前两次：把已量到写成主张、把「没有用例覆盖」写成「契约允许的形状」，后者在
  下面「问答面那两格事实」一节）。
## 问答面那两格事实，与 2026-12-22 起在场的帧载荷键集闸

**两格互不顶替**：请求体的 `mode` 是「要哪条链」，`meta.chain` 是「走了哪条链」，
`AnswerDoneBlock.vue` 的元信息格只许读后者。**把回显客户端选择画进元信息格，`vue-tsc`、
前端对拍闸全族（枚数现量 `ls tests/test_frontend_*.py | wc -l`，本句不复举——抬一枚就要改散在多片那批句子的债见 `web-10.md` 末条）、
`make test`、判据 1 与 2 全绿**——它与 `ChatPage.vue` 那句曾为假的「本界面没有历史读端」
同族：文案与「读哪一格」不在任何闸的射程内，只能靠人看。本批能钉的只有两件事——
词汇表只有一份（选项由 `CHAT_MODES.map()` 派生）与键集相等（`FRAME_TRUTH`）。
- **限定必须跟着写，否则这句话本身是假话**（2026-12-22 现量 `api/chat.py`）：两格今天**恒等且
  分岔结构上不可达**——分派与签发读的是同一个值，而「说 `agent` 而装配件缺席」是裸 `RuntimeError`
  （→ 500）而不是回落。所以那条分工目前是**权威来源**的区别，不是两条已观测到的不同读数。
  **读到「没有用例覆盖」不许写成「契约允许的形状」**：「没有用例」不等于「没有通路」，
  这一发是本批自己写下又当场否证的（过程在 `docs/progress/p8-round3.md` 格 13 §3 第一条）。
- **`chain` 不落库**（`db/models/qa.py` 与 `services/qanswer/` 对 `chain` 零命中）⇒ 历史面读不到
  「这一条是谁答的」，刷新即失去读数。别在界面写「历史里也能看出链路」。
