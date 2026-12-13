"""问答落库层：把一次问答的两行写进 `qa_session` / `qa_message`。

`generation` 交付的是**值对象**（`AnswerOutcome` 与它到列的 1:1 映射），这一层交付的是**写者**。
分两个包而不是塞进 `generation/`，是因为 `generation` 的边界条款明写「落库不在这里」——
会话归属、`role` / `ordinal` / `session_id`、事务边界都属 P6，把它塞回去等于把那条边界删掉。

三条边界：

- **只 flush，不 commit。** 提交点在 `api/chat.py` 的 answer 线程里（规矩 5 的 HTTP 侧两处之一，
  由 `tests/test_app.py` 的 AST 配额表钉住）。本层出现 `session.commit()` 就是第三个提交点。
- **不 import `generation` 之外的生成件。** `record_answer` 吃的是 `AnswerOutcome`，
  读它的 `column_values()`；本层不知道链上有几个模型、也不知道降级是怎么判出来的。
- **不判定权限。** 会话归属是 `tenant_id + owner_id` 的行级谓词，不是 ACL——
  「这个人能不能读这篇文档」只住在 `services/acl`（规矩 2），本层既不查也不猜。
"""

from .records import (
    QaSinks,
    build_sink_callbacks,
    load_qa_session,
    next_ordinal,
    open_qa_session,
    record_answer,
    record_question,
)

__all__ = [
    "QaSinks",
    "build_sink_callbacks",
    "load_qa_session",
    "next_ordinal",
    "open_qa_session",
    "record_answer",
    "record_question",
]
