"""生成层：把检索结果变成一个可落库的答案账目。

公开面只有 `answer` 与它产出的三个类型。`prompt` 与 `outcome` 的其余符号是内部件——
装配规则（哪条来源进提示、编号怎么排、拒答话术长什么样）一旦外泄给调用方，就会出现
「端点自己拼了一份提示、编号与 `citations` 对不上」这种两边都自洽的形状。

这一层的三条边界：

- **权限判定不在这里。** 可见性约束只有 `RetrievalResult.visibility` 一份，从检索结果直接
  交给 `load_citations`；本层不得自己拼 `ChunkVisibility`，也不得再过一次
  `filters.is_visible`（`ask.py` 口径 3 的下游延伸——两处各造时「主体集一样但 embedding
  模型不一样」不会报错，只会让引用整批查不到）。
- **失败控制不在这里。** 重试、退避、熔断、换模型全在 `llm/`（`call.run_call` 是唯一执行器）。
  本层只**读**结算的结果（最后一条成功账的模型名、`ModelCallError.action`），
  绝不自己 try/except + sleep。
- **落库不在这里。** 本轮（P4）只交付值对象与它到 `qa_message` 列的 1:1 映射；
  会话归属、`role` / `ordinal` / `session_id`、事务提交都属 P6。

`llm/` 从不 import `services/`，反过来本层可以，所以下面这三条出边是刻意的：
`retrieval.ask`（检索入口）、`retrieval.citations`（引用闸）、`llm.chat`（流式接缝）。
"""

from .answer import GenerationUnavailableError, answer
from .outcome import AnswerCitation, AnswerOutcome, GenerationCode, RefusalReason

__all__ = [
    "AnswerCitation",
    "AnswerOutcome",
    "GenerationCode",
    "GenerationUnavailableError",
    "RefusalReason",
    "answer",
]
