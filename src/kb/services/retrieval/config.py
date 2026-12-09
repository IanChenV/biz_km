"""检索算法的口径：具名常量 + frozen 配置对象。

这一层不新增 Settings 字段（会牵动 `.env.example` 与门禁），所以召回宽度这类参数住在这里。
这不代表它们可以随便改：**下面每个数都是排序口径的一部分**，改数就等于改答案次序。

为什么这些数不该进 `.env`：`candidate_width` / `rrf_k` / `hnsw_ef_search` 改变的是
「同一篇文档为什么排第一」，部署环境换一套值就会让离线评测与线上结果对不上，
而配置项的可覆盖性看起来无害。真要按知识库调，走 `domain/model_profile.py` 那条
「档位」路径，别让它变成环境变量。

`from_settings` 是鸭子类型（与 `chunking.from_settings` 同口径）：本模块在运行时
不 import `kb.core.config`，`Settings` 只出现在 `TYPE_CHECKING` 分支。因此没有 `.env`、
没有凭据的环境里也能构造出检索配置并跑单测。
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from kb.domain.model_profile import DEFAULT_RERANK_TOP_N

from .errors import RetrievalConfigError, config_conflict

if TYPE_CHECKING:
    from kb.core.config import Settings
    from kb.domain.model_profile import ModelProfile

#: RRF 的平滑常数，分母是 `k + rank`。取 60 有两个可查的理由：pymilvus 的
#: `RRFRanker()` 默认值就是 60，仓库既有的混合检索用例（`tests/test_vectorstore_lite.py`）
#: 也显式传 60。k 越大排名靠后的行影响越大（分布更平），换值等于换排序口径，
#: 必须与 P5 的评测一起重做，不是「调参」。
RRF_K = 60

#: 每一路各召回多少条。RRF 的收益来自两路**并集**，取 10 会让第二路的独有召回
#: 基本进不了候选；取 200 则每次 RPC 负载与重排输入 token 都翻几倍，而最终只留
#: `rerank_top_n` 条。50 让最终条数有约 10 倍材料可选，是代价与召回的折中。
CANDIDATE_WIDTH = 50

#: HNSW 的候选扫描宽度。必须 `>= candidate_width`：ef 比 limit 小时索引会提前收手，
#: 表现是「召回静默变少」而不是报错。64 是 Milvus 侧的常用默认，略大于候选宽度。
HNSW_EF_SEARCH = 64

#: 一致性档位。**必须是 Strong**：把某行的 `is_active` 改成 False 后，用客户端默认一致性
#: 紧接着检索会读回**整行旧快照**（实测服务端 Bounded 下连读 21 次旧值、窗口约 0.2s）。
#: 第二道 `is_visible()` 挡不住它——它读的就是那一行自带的 principals。
#: 注意 `pymilvus` 只在客户端校验取值（`client/types.py: get_consistency_level`），
#: 「传了 Strong」在本机可证，「窗口被消除」只能在 `docker/milvus.yml` 上证。
CONSISTENCY_LEVEL = "Strong"

#: 与 `Settings.milvus_collection` 的默认值一致；不读 Settings，是为了让本模块
#: 在没有配置文件的环境里也能给出完整默认（`from_settings` 负责覆盖它）。
DEFAULT_COLLECTION = "kb_chunks"


@dataclass(frozen=True)
class RetrievalConfig:
    """一次检索的全部算法口径。字段都是排序的输入，改任何一个都可能改答案次序。"""

    collection: str = DEFAULT_COLLECTION
    #: 非空时在表达式里钉住向量语义空间；空串表示不钉（迁移期或双写期临时用）。
    embedding_model: str = ""
    #: 0 表示不校验维度（本层没有读 Settings 的义务）。非 0 时维度不符在**发 RPC 之前**拒：
    #: 用错 embedding 模型的向量不会报错，只会静默给出无意义的排序。
    expected_vector_dim: int = 0
    rrf_k: int = RRF_K
    candidate_width: int = CANDIDATE_WIDTH
    # 最终交给生成层的条数取自档位模块的同一个常量：两处各写一个 5，改档位不会跟着走
    rerank_top_n: int = DEFAULT_RERANK_TOP_N
    hnsw_ef_search: int = HNSW_EF_SEARCH

    def __post_init__(self) -> None:
        if not self.collection.strip():
            raise RetrievalConfigError(f"collection 不能为空：{self.collection!r}")
        if self.rrf_k <= 0:
            # k=0 时第一名得 1.0，那已经不是 RRF 而是另一种加权，必须拒而不是照算
            raise RetrievalConfigError(f"rrf_k 必须为正整数，收到 {self.rrf_k}")
        if self.expected_vector_dim < 0:
            raise RetrievalConfigError(f"expected_vector_dim 不能为负：{self.expected_vector_dim}")
        for name in ("candidate_width", "rerank_top_n", "hnsw_ef_search"):
            value = getattr(self, name)
            if value <= 0:
                raise RetrievalConfigError(f"{name} 必须为正整数，收到 {value}")
        if self.candidate_width < self.rerank_top_n:
            raise config_conflict(
                "候选宽度比最终条数还窄，top_n 永远拿满不了",
                {"candidate_width": self.candidate_width, "rerank_top_n": self.rerank_top_n},
            )
        if self.hnsw_ef_search < self.candidate_width:
            raise config_conflict(
                "HNSW 扫描宽度小于召回条数，索引会提前收手",
                {"candidate_width": self.candidate_width, "hnsw_ef_search": self.hnsw_ef_search},
            )

    @classmethod
    def from_settings(cls, settings: Settings) -> RetrievalConfig:
        """只映射**已有**的三个字段；召回宽度与 k 不来自 env（见模块 docstring）。"""
        return cls(
            collection=settings.milvus_collection,
            embedding_model=settings.embedding_model,
            expected_vector_dim=settings.embedding_dim,
        )

    def applied_profile(self, profile: ModelProfile) -> RetrievalConfig:
        """把档位里**属于排序口径**的那一项盖进来，返回新对象（本对象不动）。

        模块 docstring 说「真要按知识库调，走档位路径」，这个函数就是那条路唯一的地面。
        今天只有 `rerank_top_n`：`rrf_k` / `candidate_width` / `hnsw_ef_search` 是算法常数，
        进档位就等于让每个知识库有一套自己的融合数学，而 P5 的离线评测按一套常数跑。

        走 `dataclasses.replace` 而不是 `object.__setattr__` 或手工构造：那会重跑
        `__post_init__`，于是「档位把最终条数调到比候选宽度还大」在**这里**就炸，
        而不是等到 RPC 回来才发现 top_n 永远拿不满。
        """
        return replace(self, rerank_top_n=profile.rerank_top_n)


__all__ = [
    "CANDIDATE_WIDTH",
    "CONSISTENCY_LEVEL",
    "DEFAULT_COLLECTION",
    "DEFAULT_RERANK_TOP_N",
    "HNSW_EF_SEARCH",
    "RRF_K",
    "RetrievalConfig",
]
