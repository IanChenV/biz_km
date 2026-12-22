---
paths:
  - "src/kb/api/chat.py"
  - "src/kb/db/models/enums.py"
  - "tests/test_frontend_values_contract.py"
---
# web · 第 08 片（自动分片，内容逐字搬自 `web.md`）

> 母文件 `web.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **帧里的枚举值标 `string` 而不收窄**（判例 `DoneFrame.role`、`MetaFrame.chain`）：在这里收窄等于
  假设后端永不下发名单外档位，而那个假设破了的症状是 **TS 编译期炸**而不是界面上说错话。
  认出是哪一档住 `shared/labels.ts` 的宽进兜底；同一族的入参标 `string` 而非可空——
  `meta_frame` 的 `chain: str` 是必填参数，留可空就是留一条「服务端没写也说得出」的通路。
- **档位是逐请求的，所以 `useChatRun` 的 `mode()` 是取值函数而不是快照**：composable 在页面装配时
  就建好，而档位用户随时会切；发 `ask()` 每问现取。传快照的症状是「切了档而下一问还是旧链」。

帧载荷键集闸（`tests/test_frontend_values_contract.py` 的 `FRAME_TRUTH` 一族）有四条口径：

1. **契约块有形状互斥的两种，别指望一条正则通吃**：数组族是**值域**（`= [`），标量族是**后端入参
   缺省值**（`= '`）。**互斥就意味着「同名既在数组族又在标量族」这条判定没有执行者**——
   留着它是给自己看的一行死代码，按「零执行者的判定要删而不是留解释」处理
   （判例 `docs/progress/p8-round3.md` 格 10 那一课，本批是第二次兑现）。
2. **量词少写一个，整族会静默读空集**：`_IFACE_MEMBER` 首版把可选问号写成必有
   （`(?P<optional>\?)` 而非 `(?P<optional>\?)?`）。症状不是报错而是三支同红、红话是
   「界面独有 []」——**空集读起来像「前端把成员删光了」，不像「闸瞎了」**。守卫是一发独立用例，
   判「每一枚点名项都读到 ≥1 个成员」+「解析出的 interface 数等于两张名单之和」。
3. **一发里的第一条 assert 会遮蔽其后所有判定**：非空判定原本并在译名表那一发里，而该发第一条
   在 RED 期**必然先红**——于是「判据刚写完、还没人验过」这个最需要它的时刻恰好是瞎的。
   处置是**拆成独立一发**，不是调顺序（换个先发红就重现）。
4. **盲区要明写而不是留给读者**：键名之外的**类型与可空性本族不钉**——`AnswerOutcome.requested_model`
   与 `model` 在默认值上是空串 / `None`，而 `frameParser.ts` 把两格声明成非空 `string`，
   生产路径今天会不会交出 `null` 没量过；`FrameSink` 全是方法，成员解析结构上读不到，
   于是登记在 `FRAME_INTERFACES_NOT_PINNED`（**「不钉」而不是漏了**）。
5. **`CHAT_MODES` 与 `SSE_FRAME_NAMES` 是「非枚举的真值源」**（`api/chat.py:ChatMode` 是一枚
   `Literal`，按 `get_args()` 现量而不抄字面串）：它们**不进** `_truth_classes()`——那张表只服务
   「`db/models/enums.py` 每族要么镜像要么声明不消费」。`api/enums.ts` 头注原写「后端枚举 value 的
   手抄镜像」在同一文件里已数错两次，2026-12-22 改口为「后端下发取值的手抄镜像」。
