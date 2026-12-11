"""评测内核：语料、数据集形状、检索指标，外加三把链路尺子。只向下依赖。

**为什么住在顶层而不是 `services/evaluation/`**：`services/` 那一层的特征是「允许出现
`Session` 与模型类」（入库层是唯一在签名里带 ORM 的服务层，见 CLAUDE.md）。本包刻意不是那个
形状——它今天连一个库都不碰，只有 ④ 的 `spans.py` 会读块行的字段。放 `services/` 下会让
「评测层能不能碰 ORM」这件事变成一个口头约定。

**根目录只转发 ③ 的三个模块，④ 的尺子按模块路径取**（`from kb.evaluation.spans import
span_verdict`，不是 `from kb.evaluation import span_verdict`）。这不是漏了：包根转发的是一份
「任何消费者都要用的共享词汇」（语料形状、数据集类型、指标函数），而 `spans` / `tokens` /
`sweep` 是三件各自独立的量具——⑤ 的金标用前两把，⑦ 的探针用第二把，未必三件一起上。全仓
`llm/`、`services/retrieval/`、`services/agent/` 三个包一个名字都不转发，靠的正是
「入口写全模块路径 ⇒ 谁用了一目了然」；本包已有 ③ 那份转发，不再往上叠第二批。

**层界由 `tests/test_eval_layering.py` 的 AST 门禁钉，三条**：本树不得 import
`kb.core.config`（阈值与网格进模块常量，见计划定案 9——走 Settings 会让金标经 `.env` 读到
「跑它的那台机器」的值，基线在他机不可复现且零报错）；不得 import `kb.api`（评测是读路径的
消费者，不是它的调用方）；`tools/` 之外的树不得 import `kb.tools` 与任何评测库
（ragas / deepeval / litellm），因为 `tools/` 是本轮唯一允许带凭据、允许读 Settings 的地方。

**「不 import Settings」这句要说准边界**（与 CLAUDE.md 里分块层那条同一处理方式）：门禁判的是
**直接 import**，传递依赖看不见。本包的 `dataset.py` 直接 import
`kb.services.retrieval.query`，而那个包的 `__init__` 会连带加载 `retrieval.ask` 与 `llm/*`——
所以「图里没有 sqlalchemy / langchain」是**不成立**的，成立的只有「本树没有一处 `Settings`
构造点，也没有任何阈值从这里读」。别照「纯函数层」这句口号推断本包可独立打包。

`metrics.py` 是唯一可以真的做到 stdlib-only 的一份（它只 import `math` / `dataclasses` /
`typing` / `collections.abc`），因为它吃的是不透明可哈希键，不认识任何本仓类型。改它之前先读
那里的模块 docstring——**粒度由调用方定**这条一旦被破，指标就会把「少一条候选」当成「没命中」。
"""

from .corpus import (
    CASE_BLUEPRINTS,
    CORPUS,
    CORPUS_IDENTITIES,
    CORPUS_KEYS,
    DEFAULT_K,
    CaseBlueprint,
    CorpusDoc,
    blueprint_by_id,
    build_dataset,
)
from .dataset import EVAL_CODE_VALUES, EvalCase, EvalDataset
from .metrics import (
    RankMovement,
    RankShift,
    hit_at_k,
    ndcg_at_k,
    precision_at_k,
    rank_movement,
    ranking_from_scores,
    recall_at_k,
    reciprocal_rank,
)

__all__ = [
    "CASE_BLUEPRINTS",
    "CORPUS",
    "CORPUS_IDENTITIES",
    "CORPUS_KEYS",
    "DEFAULT_K",
    "EVAL_CODE_VALUES",
    "CaseBlueprint",
    "CorpusDoc",
    "EvalCase",
    "EvalDataset",
    "RankMovement",
    "RankShift",
    "blueprint_by_id",
    "build_dataset",
    "hit_at_k",
    "ndcg_at_k",
    "precision_at_k",
    "rank_movement",
    "ranking_from_scores",
    "recall_at_k",
    "reciprocal_rank",
]
