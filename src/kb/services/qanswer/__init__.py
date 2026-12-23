"""问答落库层：把一次问答的两行写进 `qa_session` / `qa_message`，并把它们读回来。

`generation` 交付的是**值对象**（`AnswerOutcome` 与它到列的 1:1 映射），这一层交付的是**写者**。
分两个包而不是塞进 `generation/`，是因为 `generation` 的边界条款明写「落库不在这里」——
会话归属、`role` / `ordinal` / `session_id`、事务边界都属 P6，把它塞回去等于把那条边界删掉。

2026-12-18 起本包多了第二半：`reads.py` 是这两张表的第一批**读者**（历史会话列表 + 会话内消息
分页）。写侧与读侧同包而不是拆成 `qanswer/` + `qa_history/`，判据是**归属谓词只有一份**——
`tenant_id + owner_id` 这对条件在 `records.py:load_qa_session` 与 `reads.py:_require_own_session`
里必须逐字相等，拆开两个包它就会分叉，而分叉的形状是「写端拦得住、读端漏出去」。
两侧对同一列的判定**相反**（`recent_turns` 遇脏 `role` 抛 409，`reads.py` 原样交出）——
理由与两条硬分界都写在 `reads.py` 模块头口径三。

2026-12-23 起本包有第三份模块 `traces.py`：`qa_retrieval_trace`（四档名次快照）的写者与读者。
它带来上面那句「归属谓词只有一份」的**一处收窄**，必须写清：前两份是**会话级**
（`tenant_id + owner_id` 打在 `qa_session` 上），第三份是**消息级**——同一对条件，但经由
`qa_message JOIN qa_session` 落到一条答案上。合并做不到（一枚按 `message_id` 直取的端点手里
没有 `session_id`），所以今天的真话是「**同一对条件、三种形状，且都从身份层取**」，
而不是「只有一份谓词」。风险与那句原话同族：日后有人改 `owner_id` 的判据而只改两处，
第三处会静默放行——钉它的是 `tests/test_api_qa_trace.py` 里跨 owner 那一发。

三条边界：

- **只 flush，不 commit。** 提交点在 `api/chat.py` 的 answer 线程里（规矩 5 的 HTTP 侧两处之一，
  由 `tests/test_app.py` 的 AST 配额表钉住）。本层出现 `session.commit()` 就是第三个提交点。
- **只 import `generation` 的值对象，不 import 它的机器。** 两个入口各吃一个纯数据类型：
  `record_answer` 吃 `AnswerOutcome`（读它的 `column_values()`），`recent_turns` 交 `PriorTurn`
  （两段的问答正文）。本层不知道链上有几个模型、也不知道降级是怎么判出来的——**这条在加
  `recent_turns` 时被重新裁决过**：原先写的是「不 import `generation` 之外的生成件」，而历史
  回灌确实需要生成层定义的轮次类型。不在这里另立一个同形 dataclass 是承重选择：两份「一问一答」
  的字段表会在下一次加列时静默分叉，而分叉的方向由调用点决定，没有任何一处会红。
- **不判定权限。** 会话归属是 `tenant_id + owner_id` 的行级谓词，不是 ACL——
  「这个人能不能读这篇文档」只住在 `services/acl`（规矩 2），本层既不查也不猜。
"""

from .reads import (
    QaMessagePage,
    QaMessageRow,
    QaSessionEntry,
    QaSessionPage,
    list_qa_sessions,
    read_qa_messages,
)
from .records import (
    QaSinks,
    build_sink_callbacks,
    load_qa_session,
    next_ordinal,
    open_qa_session,
    recent_turns,
    record_answer,
    record_question,
)
from .traces import (
    TraceEntry,
    TraceReading,
    TraceStageView,
    read_retrieval_trace,
    record_retrieval_trace,
)

__all__ = [
    "QaMessagePage",
    "QaMessageRow",
    "QaSessionEntry",
    "QaSessionPage",
    "QaSinks",
    "TraceEntry",
    "TraceReading",
    "TraceStageView",
    "build_sink_callbacks",
    "list_qa_sessions",
    "load_qa_session",
    "next_ordinal",
    "open_qa_session",
    "read_qa_messages",
    "read_retrieval_trace",
    "recent_turns",
    "record_answer",
    "record_question",
    "record_retrieval_trace",
]
