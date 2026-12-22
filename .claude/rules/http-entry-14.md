---
paths:
  - "src/kb/api/chat.py"
  - "src/kb/api/stream.py"
  - "src/kb/core/errors.py"
  - "tests/test_api_chat.py"
  - "tests/test_qanswer_records.py"
---
# http-entry · 第 14 片（自动分片，内容逐字搬自 `http-entry.md`）

> 母文件 `http-entry.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **首字之前的失败不进帧**。端点返回 `StreamingResponse` 之前先同步 peek 队首（`_await_head`），
  是失败就原样 raise ⇒ 走 `register_error_handlers` 的统一信封 + 正确状态码，那时还没有响应体，
  规矩 20 不破。这是全仓**唯一**一处「响应开始前还可以改状态码」的窗口，别把它读成 SSE 的通用写法。
  分界线明确：问答两行还没落住（会话不存在、越权、缺凭据、索引开不出来）⇒ 信封（401 / 403 / 404 /
  422 / 500）；已落住 ⇒ `error` 帧，而帧里的码今天是**七枚**——`model_call_failed`、`generation_unavailable`、
  `retrieval_unavailable`、`index_shape_error`、`retrieval_config_error`、`conflict` 加兜底的 `internal_error`。
  后四枚与 `/v1/search` **同名同义**（两套出口描述同一批故障，别给问答另造一份码表）。
  两边共用 `core/errors.py:failure_reads`，所以不会出现「信封说 A、帧里说 B」。`docs/api.md` 的总表
  （错误码那一节）**七枚全在**，其中只有 `model_call_failed` 与 `generation_unavailable` 逐行标了
  「今天只在 `error` 帧里，信封里没有它」（步 P 补的那道漏，2026-12-13）；另四枚是 `/v1/search`
  本来就产出的，两处共用同一批名字。**别为问答另起一张码表**：一处的码表分两张，客户端就会有一份过期的副本。
  - **`conflict` 是第七枚，也是这一族里唯一一枚「两个出口都产」的码**（2026-12-18 会话历史回灌那一读
    带进来；原句「只有六枚」从此为假，那句是在只有六枚的那段时间里写的，不是写错）。它另两处产点在
    `GET /v1/documents/{document_id}/acl` 与 `GET /v1/jobs/{job_id}`，走的都是信封。**后果不是难看而是
    判定失效**：客户端不能凭「见到 `conflict`」推断出口，也不能用「409 ⇒ 一定是信封」做分支——
    问答这一发 HTTP 状态码恒 200。方向反过来同样要紧：`qa_message.role` 那一发**永远拿不到 409 状态码**，
    所以按状态码判失败的网关与看板**数不到它**（要盯这一族得读帧的 `code`，或看 `qa_message` 的缺席）。
    它为什么必然落在帧里（历史读排在 `next_ordinal` 与首帧之后、队列先进先出）与那一读的排序前提，
    canonical 在 `rules/generation.md`「会话历史回灌」那一节；本文件只留对外语义。
  - **同一发脏值在这条通路上没有 `detail` 的读者**：`error` 帧只带 `(code, message)`
    （`api/stream.py:error_frame`），答案线程那条日志刻意「只记类型名」（`chat_turn_failed`，
    理由写在 `api/chat.py` 的注释里——异常文本可能带 SQL 与用户正文）。所以那一句按同族口径写是
    「列名 + 会话内序号进 message，脏值两处都不带」，**不是**「挪进 detail」——在本位点后者等于换一种
    静默（`detail` 无人读），而 http-entry 早先那条「挪进 detail 的另一半必须同时做」在这里兑现不了。
    锚两枚：`tests/test_qanswer_records.py::test_a_dirty_role_on_a_history_row_is_refused_rather_than_guessed`
    （服务层，正对照断列名与序号在场、负断言断脏值缺席）与
    `tests/test_api_chat.py::test_a_dirty_role_ends_the_stream_with_a_conflict_frame_and_a_200`
    （HTTP 档，断帧序 `["meta","error"]` 无 `done`、状态码恒 200、脏值不出帧、账不变）。
    各配一发变异复验：沉默放行那一改两发同红，把脏值回显加回去也是两发同红。
  - 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/http-entry.md`「peek 那一支收口的逐格读数与两发变异复验（2026-12-14 步 X）」一节（2026-12-20 外迁）；守它的是 `tests/test_api_chat.py::test_a_thread_failure_before_the_head_is_an_envelope_with_its_own_code` 与 `tests/test_api_chat.py::test_the_head_peek_passes_a_head_through_and_refuses_any_other_first_event`。
- **帧的拼装点全仓唯一**（`api/stream.py:encode_sse`）。终帧键集是 `outcome.column_values()` **现拼**
  而不是抄清单，加一列 `qa_message` 时文档对拍会红；`role` / `ordinal` 两列取自 `qa_message` 而非
  `AnswerOutcome`（共用 `MessageRole.ASSISTANT.value`，不写第二份字面量）。`ping` 帧**有名字无发射点**
  （步 N 两通探针的 raw 注释行均为 0，见 `model-access.md`），单点观测不足以判「上游不会发」。
