---
paths:
  - "src/kb/llm/chat.py"
  - "src/kb/api/chat.py"
  - "src/kb/llm/rerank.py"
  - "src/kb/api/stream.py"
  - "tests/test_agent_flow_server.py"
  - "src/kb/tools/probe_chat_model.py"
  - "src/kb/tools/probe_embeddings.py"
  - "tests/test_qanswer_records_mysql.py"
  - "src/kb/services/generation/complete.py"
---
# generation · 第 03 片（自动分片，内容逐字搬自 `generation.md`）

> 母文件 `generation.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **`on_delta` 的四条不变式在 2026-12-13 步 P 变成有牙的**（此前它只是 `outcome.py` 里备案过的
  「将来加参数」）。推理在 `services/generation/complete.py` 与 `api/stream.py`，
  这里只留跨层的那一面，且**每条都点名钉它的用例**——因为这一族写歪的形状全都不报错：

  - **发射点全仓一处**，紧跟 `pieces.append(text)`。从 `stream_chat` 那一层发要重抄一遍 `chunk_text`
    的判据，于是「什么算正文」有两个真值来源，而 usage-only 块与思考块恰好落在那条判据的边界上
    （`llm/chat.py` 口径 3、5）。钉的是 AST 而不是行为：
    `test_the_generation_module_has_exactly_one_delta_emission_point`、
    `test_the_emission_sits_behind_the_append_it_mirrors`、
    `test_nothing_above_the_emission_point_renders_a_delta_of_its_own`。
  - **恒等关系而不只是前缀**：正常答案的 delta 拼接串**等于**落库正文
    （`test_deltas_concatenate_to_exactly_the_stored_answer`），`stream_aborted` 时等于那半截真正文
    （`test_an_abort_midway_leaves_the_deltas_equal_to_the_half_answer`），四类话术拒答**恒空**
    （`test_a_budget_refusal_emits_nothing_before_the_final_frame` /
    `test_a_chain_that_never_produces_a_token_refuses_without_a_delta`）。⇒ 「一个 delta 都没收到而
    终帧带着话术」是合法形状，前端必须能只靠 `done` 渲染。`on_delta` **不参与聚合**：落库与终帧只用
    `on_answer` 交出的 `AnswerOutcome`，让 delta 通道也能结算就开出一个「客户端看到的」与「库里存的」
    分叉的窗口。
    **这条口径在 2026-12-22 差点被真栈的一枚锚自己推翻**（`tests/test_agent_flow_server.py` 第 7 格，
    读数在 `docs/progress/p8-round3.md` 格 16 §2）：把「agent 档恒零 delta」翻向好行为时，
    `names.count("delta") >= 1` 被无条件套到三发上，而其中一发是拒答——当场红在冷发，
    红话读起来像「接线又坏了」。**翻「某档现在会发 delta」这类锚时，判据要按拒答与否分派而不是
    按发数点名**：点名某一发会让它哪天不拒答了就静默放行，而套到全部又会把本条口径读成坏行为。
  - **回调永不抛**，注入位只接受 `api/stream.py:DeltaRelay.offer` 或等价产物。理由是 P5 那条 sink 教训的
    翻版：`_generate` 外面那个 `except Exception` 会把回调自己的异常收成假的 `stream_aborted`——
    队列满 / 客户端已走时若 `offer` 抛，表现是「流中断 + 半截正文」，真实原因却是我们自己弃流。
    relay 的另一半是**可封口**：`done` / `error` 之后 `stop()`，已排队的仍交出去而后续投递返回
    `False`（`test_a_stopped_channel_keeps_already_queued_events_and_reports_false`、
    `test_stop_is_idempotent`），所以任何失败路径都不会发第二串 delta。
  - **帧名五只、拼装点唯一**（`encode_sse`），且「不许有第六个名字」也是按 AST 数的
    （`test_the_frame_vocabulary_is_exactly_the_five_agreed_names`、
    `test_no_call_site_can_invent_a_sixth_frame_name`）。`ping` 有名字无发射点，条件是「没量到就不发」
    而不是「量到了不发」（见下面 keepalive 那一节）。

**本轮不主张服务端结论**：网络断言全部在注入的 httpx 替身 / 假 `ChatClient` 上真跑，但 SDK 参数
装配走的是真 `ChatOpenAI` 与真 `dashscope.Client` 构造。
- 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/generation.md`「2026-12-11 token-plan 真读数（`enable_thinking` 与 `stream_options`）」一节（2026-12-20 外迁）。
- 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/generation.md`「SSE keepalive 的两通实测（2026-12-13）」一节（2026-12-20 外迁）。
- 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/generation.md`「「我们 → 客户端」段的首字节实测（2026-12-14 步 X）」一节（2026-12-20 外迁）。

以下**仍未实测**：rerank 服务端 `documents` 的条数与长度上限（**通路本身已通**——2026-12-11 换按量计费的普通 key 后
两条重排路由都拿到了逐位相同的分值，见 `.claude/rules/model-access.md`；token-plan 那把 key 上「五个 rerank 名全回
`404 Model not exist`」是**换 key 之前**的读数，只留判别方法。未量的是**上限**这一件事本身）。
顺带一条**未经实测的形状提示**：重排接口自己带一个
`instruct` 参数（问答检索 vs 语义等价，FAQ 场景文档显式给了不同指令），而 `llm/rerank.py` 现在
不传它，取的是上游默认策略——真要调排序质量，这是我们没在用的一个旋钮，且它与 `documents`
上限同属「拿真上游量一轮再回来定口径」的清单）、
真流断开时 `OpenAITimeoutError` 落进分类表的哪一支。按 `tools/probe_embeddings.py` 的形状留了
手工探针的位置。**这两项已在 P6 落地**：探针是 `src/kb/tools/probe_chat_model.py`（六格读数在
`.claude/rules/model-access.md`，2026-12-13），REST 入口是 `api/chat.py` 的 `POST /v1/chat/stream`
（口径见 `.claude/rules/http-entry.md` 的「问答流式端点」）。仍没量的是上面点名的那三件。
### 会话序号在真 InnoDB 上的读数（P6 第四轮 步 V：`tests/test_qanswer_records_mysql.py`）
- 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/generation.md`「步 V 的逐格读数与被否证的注释」一节（2026-12-20 外迁）。
