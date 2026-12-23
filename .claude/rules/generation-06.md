---
paths:
  - "src/kb/services/retrieval/trace.py"
  - "src/kb/services/retrieval/pipeline.py"
  - "src/kb/services/generation/outcome.py"
  - "src/kb/services/generation/answer.py"
  - "src/kb/services/generation/complete.py"
  - "tests/test_qa_trace.py"
  - "tests/test_generation_answer.py"
---
# generation · 第 06 片（手写片，接续 `web-09` / `http-entry-32` 那一族的手写编号）

> 手写片：母文件已瘦成索引桩，重跑 `context_rules_split.py` 对本册是 no-op，
> 所以新口径只能直接落一片并手改母桩索引行。逐格读数与被否证的句子在
> `docs/progress/p8-round3.md` 的格 27；**读端口径与归属谓词在 `rules/http-entry-32.md`**，
> 界面那一块在 `rules/web-10.md`。本片只管「一份榜怎么从检索层活着走到答案账」。

## 四档名次快照随答案交出（2026-12-23 P8 第三轮 格 27：`retrieval/trace.py` + 三处 `RetrievalResult` 构造点）

- **榜是值对象，不是 ORM 行。** `RetrievalTrace` 是 frozen 的，随 `AnswerOutcome` 交出；
  落库形状（一行 = (message, stage, ordinal)）住在 `services/qanswer/traces.py`，不在这一层。
  检索层不认识 Session——这是硬规矩 4 那条纯函数层纪律的延续。

- **只落 id 与名次，不落正文也不落分数。** 分数不落库的理由不是「省列」：
  那是**当次模型**的相对量，落进历史行就变成后人对账时的伪精度（同规矩 18 那句「token 是估算不是计费」的
  同族）。正文不落是因为本表只有 owner 谓词、没有 ACL 谓词——复制正文等于开第二个泄露面。

- **`TRACE_WIDTH` 与 `CANDIDATE_WIDTH` 是两个旋钮，刻意不共用常数。**
  断「两个数不相等」**不够**——一次改数值就能同时改对。配套的是 AST 级出处闸
  （`test_the_recorded_width_is_not_the_recall_width`：源里不许出现对召回宽的任何引用，
  且正对照证明这套管道真的取到了东西）。**AST 只管代码不管散文**，所以散文里也不许把两者混着说。
  「恰好装满」不算截断（`test_a_stage_that_filled_exactly_the_width_is_not_reported_as_truncated`）——
  写成截断会把一次满召回报成部分召回，那是假归因。

- **五档判定，合并任意两档就失去「该动哪个旋钮」**（规矩 10）：`in_context` /
  `dropped_by_citation_gate` / `pushed_out_by_rerank` / `not_recalled` / `outside_recorded_width`
  （成员集合闭合由 `test_the_verdict_set_is_closed_and_has_no_fusion_bucket` 钉，改名单要连它一起改）。
  **刻意没有 `dropped_by_fusion`**：`fuse()` 取两路并集且从不丢候选，那一档零生产者——
  开一档没有生产者的判定等于邀请下一位「顺手补个写者」，而补出来的那一格分不清
  「融合真的掉了它」与「榜被截了」。失效条件已点名：哪天 `fuse` 加了宽度上限，
  这档就有了生产者，届时**连同成员集合闭合断言一起**加，不许只加一档。

- **「榜被截过」是一档判定而不是一个布尔**：`outside_recorded_width` 与 `not_recalled` 不许并——
  把「第 11 名之外还有东西」读成「没召回」，正是这套东西要消灭的那句假话
  （`test_a_truncated_recall_board_refuses_to_claim_not_recalled`）。

- **派生性靠结构保证，不靠人记得。** `AnswerOutcome.trace` 是
  `field(default=None, compare=False)`，且 `column_values()` 与 `as_event()` 两个出口都是**显式 dict**——
  新字段结构上漏不进列、漏不进事件。**三句要同时成立才构成派生数据**：
  不落列 / 不进事件 / 不参与相等。少任一句，「整表清空后问答链一字不变」那条断言就只是今天成立。
  写侧口径与提交点纪律在 `rules/http-entry-32.md`。

- **四个结算出口全覆盖，含装配前那两条早退。** 早退恰恰是归因表上最该有读数的一格——
  用户拿到拒答而库里连「检索到过什么」都没有，事后无从分辨「语料里没有」与「压根没去查」。
  传榜走 `settle()` 的显式形参而**不是调用方 `dataclasses.replace`**，
  兑现「`on_answer` 收到的与函数返回的是同一个对象」。

- **agent 链交回 `None` 是裁决，不是漏。** 一次问答可能跑多次 `kb_search`，每跳各产一份榜，
  而 `trace` 是一枚标量——挑第几份交出去都是**编一个归因**。该档的「哪一步掉的」住在工具账里
  （`rules/agent.md` 那一族），不在榜上。**别为了让 agent 链也有榜而把它改成列表**：
  那会把「一次问答一份榜」这张表的形状整个翻掉，要翻得连迁移、端点、界面三处一起翻。
