"""检索层：召回 → 融合 → 重排 → ACL → 引用元数据的读取入口。

链路是 `dense + BM25 → RRF → rerank`，三段都有独立的纯函数入口（`search` / `fuse` / `rerank`），
编排只串顺序，算法口径不写在这里（见各模块 docstring）。

**本轮边界**：这个包只做检索。它**不**调用生成模型、不拼 prompt、不产出答案文本——
那些属 `services/generation`。本层交给下游的是「带来源标记的候选 + 引用回查所需的身份列」，
`RetrievalResult.degraded` 是答案口径变化的唯一出口：降级不静默，否则用户拿到弱答案会当成正常答案。

三条硬约束，加代码前先对齐：

1. **权限判定只有一处**。可见性条件由 `kb.vectorstore.filters.visibility_expression` 生成，
   本层的函数签名里没有 `filter` / `expr` 入口，也没有第二处拼装表达式的代码。
   改漏一处就是越权可见，所以这条是结构性的：宁可多写一层包装，也不复制过滤条件。
2. **包级导出两组出口契约，其余按需 import。** 分界不是「哪个模块好看」，而是「漏了它下游
   会不会自己重写一遍」：
   - 引用装配（`load_citations` 一族）——漏了它下游就会自己去拼 chunk 行，
     那道「判据是 MySQL」的闸长出第二份实现；
   - 文本检索入口（`retrieve_by_text` + `RetrievalResult`）——漏了它下游就得自己
     「算查询向量 + 决定 embed 失败要不要降级」，而 `DENSE_UNAVAILABLE` 这条降级口径
     只能有一处（`ask.py` 口径 2）。`RetrievalResult` 跟着走是因为 `visibility` 那一格
     必须跟着结果一起交出去，否则引用回查会自己再拼一份可见性约束。

   `search` / `fuse` / `rerank` / `pipeline` 是「检索层内部怎么算」，调用方要选哪一段
   就 import 哪一段，不进包级。

   代价要认，而且这轮变大了：这两组把 `kb.db.models`（SQLAlchemy 与全部模型类）与
   `kb.llm`（langchain_openai）都带进了 `import kb.services.retrieval`。被钉住的仍然是
   「不牵连 `kb.core.config`」
   （`test_the_package_does_not_pull_the_config_implementation_into_runtime`），不是「零 ORM
   或零模型 SDK」——引用回查本质上读库，文本检索入口本质上算向量，硬维持轻导入只会把
   `import sqlalchemy` / `import langchain_openai` 藏进每个调用方，那才是真丢掉的依赖边。
3. **`Strong` 一致性 + 结果侧二次判定是两道，不是一道**。第一道让服务端只返回授权的行，
   第二道只在我们能证实（行里带 principals）时才放行。撤销的可见性窗口靠第一道消，
   靠 `is_visible()` 消不掉——它读的就是那一行自带的 principals。

算法段按需导入（`from kb.services.retrieval import pipeline`），出口契约走包级名字：
`kb.services.retrieval` 里多一行 import 就多一条隐藏依赖边，所以只导上面那两组。
"""

from kb.services.retrieval.ask import retrieve_by_text
from kb.services.retrieval.citations import (
    Citation,
    CitationOutcome,
    Dropped,
    DropReason,
    load_citations,
    text_digest,
)
from kb.services.retrieval.pipeline import RetrievalResult

__all__ = [
    "Citation",
    "CitationOutcome",
    "DropReason",
    "Dropped",
    "RetrievalResult",
    "load_citations",
    "retrieve_by_text",
    "text_digest",
]
