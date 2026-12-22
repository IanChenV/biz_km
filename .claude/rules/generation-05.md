---
paths:
  - "src/kb/api/stream.py"
  - "src/kb/core/errors.py"
  - "tests/test_api_chat.py"
  - "tests/test_qanswer_records.py"
  - "tests/test_api_chat_server.py"
---
# generation · 第 05 片（自动分片，内容逐字搬自 `generation.md`）

> 母文件 `generation.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **`before_ordinal` 的 off-by-one 只有一发用例看得见，而那发守的是别的形状**（本节此前写「W2 存活」，
  2026-12-18 复跑否证，按现量改口）：把端点传的 `before_ordinal=ordinal` 改成 `ordinal + 1`
  （含进本轮那一问）会被
  `tests/test_api_chat.py::test_the_boundary_still_excludes_this_turn_when_the_row_window_is_full`
  抓到——**只有**在行窗口装满时它才露出来：`limit HISTORY_MAX_TURNS * 2` 是降序取行，多含一行就把最旧
  那一行挤出去，于是 `carried` 少一轮。常规长度的会话上本轮那一问「有问无答」，配对那一步本来就跳过它，
  两种写法逐字同值。所以口径 3 那句「严格早于，不靠孤儿跳过兜住」**有用例但用例很窄**，
  它挂在「窗口满」这一格上而不是挂在边界语义上。L1（落库之后才触发摘要）那一格会让它变成真 bug：
  模型会把自己刚说过的那一句当成上一轮历史，表现是越答越像复读——那时补一发直接断边界的用例。
- **孤儿那一支的第 5 点必须用「连续两个答案」造现场**：单发孤儿答案时两种写法等价（`pending`
  之后不再被任何人读），只有 R7 那一发（连续两个答案配成空问）才见红。别把用例简化成一发孤儿。
- **这一族的真上游量具只证「差额」不证「额度」**：`tests/test_api_chat_server.py` 的
  `test_the_same_question_costs_more_once_a_previous_turn_is_included` 断的是带回灌后
  `usage.input_tokens` 变大，`test_an_overlong_previous_turn_reports_a_code_and_still_answers`
  断的是截半码在场且**仍然答出来**。两个数都不是容量结论（本机 standalone 与本机模型通路），
  `_HISTORY_TOKEN_CAP = 1600` 也不是——它初值取 900，被 1728 格扫参否证后抬到现值，
  按规矩 24 那批读数只住当轮台账。
- **脏 `role` 那一发 409 是全仓第一个「只能落进 `error` 帧」的 409**，而且这是次序的**必然**而不是
  巧合：答案线程投事件的次序是 会话行 → 取号 → 问题行 → **首帧** → 历史 → 生成 → 答案行 → 提交 →
  终帧，队列 FIFO，端点 `_await_head` 永远先看到 `RelayHead` 并放行响应体——**历史读排在首帧之后**
  的理由是「多一条 `SELECT` 不该进首字节延迟」，于是那一句抛出来时状态码已经发不出去，恒为 200。
  两条对外后果：按状态码判失败的网关数不到这一族；`conflict` 成了全仓唯一「两个出口都产」的码
  （另两处走信封），客户端不能凭码推出口，也不能拿「409 ⇒ 一定是信封」做分支。
  锚：`tests/test_qanswer_records.py::test_a_dirty_role_on_a_history_row_is_refused_rather_than_guessed`
  （服务层，断列名与序号在场、脏值缺席）与
  `tests/test_api_chat.py::test_a_dirty_role_ends_the_stream_with_a_conflict_frame_and_a_200`
  （HTTP 档，断 `["meta","error"]` 无 `done`、状态码 200、账不变）。
  后一条的「账不变」是承重的：问题行随 rollback 一起消失，否则每次失败都在库里留一条有问无答的行，
  而孤儿恰好是历史读**跳过**的形状——脏值会被自己的失败冲刷掉，那一会话看起来就「自愈」了。
- **同一发脏值在这条通路上没有 `detail` 的读者**：`api/stream.py:error_frame` 只带 `(code, message)`，
  答案线程那条日志刻意「只记类型名」。信封侧 `core/errors.py:_app_error` 确实 log `detail`，
  所以同族那三处（`documents/reads.py` / `ingest/progress.py` / `acl/grants.py`）的处方是
  「列名进 message、脏值截断进 detail」——**照抄到这里是把事实丢掉**。本层口径：两者都不带，
  只带列名与会话内序号。对外语义写在 `rules/http-entry.md`，canonical 在本节。
