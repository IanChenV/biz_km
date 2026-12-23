"""真嵌入检索基线的**判定与渲染半边**：不碰网络、不读配置、不吃 ORM。

`probe_retrieval_baseline.py` 负责把世界种出来、把每条用例跑一遍，然后把**原始读数**交给本模块。
分工与 `probe_first_token_read.py`、`evaluation/reconcile.py` 同一族：探针的风险从不在「请求发没发
出去」，而在「把这次拿到的数读成了什么」。所以判据必须能在离线状态下逐格钉死——一个只有触网路径
才走到、因此一辈子没有测试覆盖的判定表，等于把结论建立在没测过的水泥上。

八条会写错的口径：

1. **指标在**本模块**算，不在入口算**。入口交的是 `(document_id, version_id)` 序列与期望集，
   四个数在这里出。若指标在入口算完再传进来，本模块的测试就只是在断言「入口传来的数被原样打印」，
   而「nDCG 的分母写错了」这一类事故恰好长在算的那一步。
2. **三态而不是两态**（承 `probe_embeddings.py` 第 2 条）：`ok` / `rejected` / `inconclusive`
   各对应一个不同的动作。少了 `inconclusive`，「世界没种成」与「基线就是这么低」在报告里长成
   同一句「recall@5 = 0.0」——前者该去修装配，后者该进文档当基线，混起来两条都丢。
3. **拒答那一档走结构判据，不走答案判据**。`blind` 用例的期望集是空的，它的「对」= 索引侧
   **零行可见** + 同一条用例的正对照（staff 那一半）**确实召得回**。两件事缺一条，那个 0 就
   只是链子坏了。`generation` 的拒答结算不在本探针射程内（替身级金标同样不判它，
   见 `tests/test_eval_golden.py` 的 `_REFUSAL_NOT_JUDGED_BY_THIS_HARNESS`）。
4. **低位读数不等于无结论**。全零只在「世界本身可疑」时才判 `inconclusive`（召回行数与
   dense 命中同时为 0 ⇒ 索引可能是空的），其余情况一律交数——「基线低、已定位到某类问题」
   正是这一格要产出的句子，把它读成失败就会诱导人把断言改成实际值。
5. **报告里不出现凭据、不出现正文**。只出坐标、计数、指标、指纹。上游原文与 key 一律不进
   （拒绝理由由入口拼成短串再传进来，本模块只负责排版）。
6. **窗口盖住库时这张表不再是证据**（`INCONCLUSIVE_COVERAGE_MAX`）。候选窗宽到接近库容，
   「期望证据进不了候选集」这件事在算术上就不可能发生了，于是 recall 与 hit 恒为满分——那四个
   1.0 是**窗口的读数而不是链子的读数**。这一支排在逐用例各支之前：它决定的不是哪一格低，
   而是整张表还算不算数。而它只看窗口占库容的比例，不看那四个数本身——「数很漂亮」与
   「数是怎么来的」是两件事，只报前者就会让后者永远没有读数。
7. **消融表量的是「走完几段」，不是「跑了几次」**（`ABLATION_STAGES`）。四列必须来自
   **同一条查询向量、同一个候选宽、同一个截断**，否则列间的差里混着输入的差。它自己也需要
   一道分辨力闸：四列全是 1.0 时这张表什么也没消融——那不是链路的胜利而是**用例集饱和**，
   该动的旋钮在语料（硬负例）不在检索。这一支只判「有没有差别」，逐列的数照旧交出去。
   **缺一列同样不成立**：三列的表会被当成四列读，而缺的恰好是「加这一段值不值」的那一格。
8. **四列的均值说不了「谁被挪走了」**（`MOVEMENT_PAIRS`）。recall 掉 0.0156 与 mrr 升 0.06 同时
   发生，只能是集合换了而排序变好了，但均值表里读不出这件事。位移表补的就是那一格，代价是它
   有三个必须写死的取舍：名次取**首次出现**（同一版本对占几槽不产生第二个名次）、`掉出`/`新入`
   **不折进位移**（一次消失不是一次位移）、无共同元素时均值交 **`None` 而不是 0.0**
   （`metrics.rank_movement` 交 0.0 有它自己的理由，在这张表里会读成「完全没挪」）。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

from ..evaluation import hit_at_k, ndcg_at_k, rank_movement, recall_at_k, reciprocal_rank

__all__ = [
    "ABLATION_STAGES",
    "INCONCLUSIVE_COVERAGE_MAX",
    "METRIC_KEYS",
    "MOVEMENT_PAIRS",
    "RERANKER_IDENTITY",
    "ROUND_DIGITS",
    "STAGE_DENSE",
    "STAGE_FUSED",
    "STAGE_RERANKED",
    "STAGE_SPARSE",
    "TIERS",
    "TIER_BLIND",
    "TIER_PARTIAL",
    "TIER_STAFF",
    "AblationReading",
    "CaseReading",
    "MovementReading",
    "Outcome",
    "TierSummary",
    "Verdict",
    "WorldFacts",
    "ablation_reading",
    "exit_code_for",
    "judge",
    "movement_reading",
    "movement_readings",
    "report_lines",
    "summarise_tier",
]

#: 消融列的名字。**这里是字符串而不是 `services.retrieval.pipeline.RetrievalStage`**：
#: 本模块的立意是「不碰网络、不读配置、不吃 ORM」，而那条枚举连着向量层。代价是两处名单
#: 可能漂移，所以探针在 import 期对拍一次（`tools/probe_retrieval_baseline.py`），对不上当场抛
#: ——与 `_IDENTITY_BY_CASE` 的条数对拍同一取舍。
STAGE_DENSE = "dense"
STAGE_SPARSE = "sparse"
STAGE_FUSED = "fused"
STAGE_RERANKED = "reranked"

#: 消融表必须有的四列，**次序 = 链路次序**（每加一段，前一列是它的对照）。
ABLATION_STAGES: tuple[str, ...] = (STAGE_DENSE, STAGE_SPARSE, STAGE_FUSED, STAGE_RERANKED)

#: 消融列之间**只有这三条腿**值得比名次（口径 8）。次序 = 渲染次序，也是链路次序。
#:
#: `dense→sparse` 不在列：那两列是并列的两条召回路，不是同一条路的先后两段。比它们的位移会把
#: 「sparse 独有的条目」全算成「从第 0 名升上来」，于是那个数与另外两条腿不同量纲。
#: `dense→reranked` 也不在列：它是两条腿的复合，能从表里推出来的数不再单列一格——
#: 单列就会让人以为「共有」是同一批候选（其实中间那一步换过集合）。
MOVEMENT_PAIRS: tuple[tuple[str, str], ...] = (
    (STAGE_DENSE, STAGE_FUSED),
    (STAGE_SPARSE, STAGE_FUSED),
    (STAGE_FUSED, STAGE_RERANKED),
)

#: 恒等重排替身的标签。用它时末列与融合列**同数是算术必然**，不是「重排没有收益」
#: （`docs/progress/p8-round3.md` 格 2）。
RERANKER_IDENTITY = "identity"

#: 三档身份名。`staff` = 标注直接命中的那一半；`blind` = 由 `policy_corpus` 派生的
#: 「同问题、换无权身份」那一半。
#: **第三档不在 `policy_corpus` 的 `asks_as` 里**（那是与 P5 金标共享的闭集，多一档要动的是
#: 标注而不是这里）——它是运行期的第三个提问者：同一批题、同一个期望集，只换权限宽度。
#: 2026-12-21 之前这里只有两端，当时登记的理由（「语料没有可见范围维度」）是**假话**：
#: 蓝图表与自写正文都有 `owner_departments` 那一维，缺的是**种世界不读它**。
#: 沿革在 `docs/progress/p8-round1.md` 的格 4 与 `docs/progress/p8-round3.md` 的格 5。
TIER_STAFF = "staff"
#: 第三档：**部分有权**。它与另两档的差别不是「分数高低」而是**形状**——
#: 同一道题里，一部分期望证据可见、一部分被权限收掉，于是「权限收窄」与「权限没有」
#: 第一次成为两个数（2026-12-21 格 5 补上；此前只有两端，中间那一格是空的）。
#: 顺序是权限序而不是字母序：报告那三行要能从上往下读成「有权 → 部分 → 无权」。
TIER_PARTIAL = "partial"
TIER_BLIND = "blind"
TIERS: tuple[str, ...] = (TIER_STAFF, TIER_PARTIAL, TIER_BLIND)

#: 四个逐用例指标，也是汇总表与逐用例表共用的列序。**顺序进字面值**（渲染按它出列），
#: 改动它等于重排整张表——与 `tests/test_eval_golden.py` 的 `_READING_KEYS` 同一取舍。
METRIC_KEYS: tuple[str, ...] = ("recall", "hit", "mrr", "ndcg")

#: 与替身级金标同一截位：nDCG 是浮点求和，末位随索引返回次序抖动；截四位既能区分
#: 「少命中一块」（量级 0.1），又不会让基线每天漂一次。
ROUND_DIGITS = 4

#: 候选窗占库容的比例超过它，这一轮就判 `inconclusive`（口径 6）。
#:
#: **它刻意不等于「目标带宽」**：想跑的窗口是库容的 5%~10%（路线图那条），而闸设在 25%。
#: 两者合成一个数会让这条闸变成目标的重述——它只能回答「跑没跑在计划上」，回答不了
#: 「这组数还构不构成证据」。25% 的含义是「四分之一的库每次都能被拿到」：到那一步，
#: 期望证据进不了候选集的机会已经薄到分不出链子好坏。10% 与 25% 之间那些轮次仍然交数，
#: 只是报告会写明它没跑在最紧的那一档上。
INCONCLUSIVE_COVERAGE_MAX = 0.25


class Outcome(StrEnum):
    """整轮探针的结论。三态的理由见模块 docstring 第 2 条。"""

    OK = "ok"
    REJECTED = "rejected"
    INCONCLUSIVE = "inconclusive"


def _pairs(values: Iterable[object], *, side: str) -> tuple[tuple[int, int], ...]:
    """把任何序列折成 `((int, int), ...)`，形状不对**当场抛**。

    坐标进 `set` 之前必须先确定是整数对：`(3, 7)` 与 `"37"`、`(3, 7, 1)` 在集合里都合法，
    但前者比不中、后者比不中，症状同样是「recall 恒 0 且零报错」。本模块没有闸在跑，
    它是入口唯一的错误预算，所以宁可在这里炸。
    """
    if isinstance(values, (str, bytes)):
        raise ValueError(f"{side} 必须是版本对序列（收到 {type(values).__name__}）")
    out: list[tuple[int, int]] = []
    for position, item in enumerate(values):
        if isinstance(item, (str, bytes)) or not isinstance(item, Sequence):
            raise ValueError(f"{side}[{position}] 不是二元组（收到 {item!r}）")
        if len(item) != 2:
            raise ValueError(f"{side}[{position}] 长度不是 2：{tuple(item)!r}")
        first, second = item
        if not isinstance(first, int) or not isinstance(second, int):
            raise ValueError(f"{side}[{position}] 的坐标不是整数：{item!r}")
        if first <= 0 or second <= 0:
            raise ValueError(f"{side}[{position}] 的坐标必须为正：{item!r}")
        out.append((first, second))
    return tuple(out)


def _counts(name: str, value: int, *, minimum: int = 0) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"{name} 必须是整数（收到 {type(value).__name__}）")
    if value < minimum:
        raise ValueError(f"{name} 不能小于 {minimum}（收到 {value}）")
    return value


@dataclass(frozen=True, slots=True)
class CaseReading:
    """一条用例的原始读数。指标由它现算，不由调用方送进来（第 1 条）。

    `recalled` 是**交付次序**上的版本对，不是 `chunk_id`：后者是 MySQL 自增主键，重灌一次版本
    就换一批号，而 `EvalCase.expected` 也是同一粒度（这条粒度选择连同理由在金标那边已记，
    此处只是不重述）。`error` 非空表示这一格压根没跑成——它与「跑成了但一个都没召回来」
    是两件事，前者作废结论、后者是数据。
    """

    case_id: str
    tier: str
    k: int
    expected: tuple[tuple[int, int], ...] = ()
    recalled: tuple[tuple[int, int], ...] = ()
    dense_hits: int = 0
    sparse_hits: int = 0
    fused_candidates: int = 0
    acl_dropped: int = 0
    forbidden: tuple[tuple[int, int], ...] = ()
    #: **仅第三档用**：本题的期望证据里，这一档**看不见**的那一部分。
    #: 它不是 `forbidden`——后者是「任何身份都不该看见，出现即越权」，
    #: 前者是「对有权的同事它是证据，对我它不该出现」，两者同时在场才说明权限**在起作用**。
    #: 把它并进 `forbidden` 会带来两种坏法：越权判定与隐身判定共用一个数（规矩 10），
    #: 以及「这一档的 recall 只按可见期望算」这件事从字段上消失，读表的人不知道分母换过。
    hidden: tuple[tuple[int, int], ...] = ()
    #: 标注为「同主题、但不是这题的答案」的版本对（硬负例）。**不是** `forbidden`：
    #: 后者是「这行出现在交付列里就是越权或旧版泄漏」，前者是「这行出现是合法的，只是排错了」——
    #: 两者要动的旋钮相反（收权 / 截版本 vs 语料难度与排序质量），合成一格就分不出该改哪个。
    #: 缺省空序列**兼容旧调用**（本字段落地时语料还没标过硬负例），代价见 `hard_negative_hits`。
    distractors: tuple[tuple[int, int], ...] = ()
    control: str | None = None
    error: str = ""
    #: `DegradedReason` 的 value 串。**为什么不省**：`dense_unavailable` 那类码说的是「这次检索
    #: 换了一套口径」，一个换口径的 recall 与一个正常 recall 数字长得一样而含义不同。
    #: 把它并进 `error` 就把「跑挂了」与「跑成了但降级了」折成一格（规矩 10）。
    degraded: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.case_id.strip():
            raise ValueError("case_id 不能为空")
        if self.tier not in TIERS:
            raise ValueError(
                f"{self.case_id}：tier 只能是 {list(TIERS)} 之一（收到 {self.tier!r}）"
            )
        object.__setattr__(self, "k", _counts(f"{self.case_id}.k", self.k, minimum=1))
        object.__setattr__(self, "expected", _pairs(self.expected, side=f"{self.case_id}.expected"))
        object.__setattr__(self, "recalled", _pairs(self.recalled, side=f"{self.case_id}.recalled"))
        object.__setattr__(
            self, "forbidden", _pairs(self.forbidden, side=f"{self.case_id}.forbidden")
        )
        object.__setattr__(self, "hidden", _pairs(self.hidden, side=f"{self.case_id}.hidden"))
        # 同一版本对既「这一档该召回」又「这一档看不见」= 标注自相矛盾。
        # 放任的话它会同时进 recall 的分子与隐身计数，两个数互相顶替，而哪个都不算错。
        ghost = set(self.expected) & set(self.hidden)
        if ghost:
            listed = "、".join(f"{pair[0]}/{pair[1]}" for pair in sorted(ghost))
            raise ValueError(f"{self.case_id}：同一版本对不能既可见又隐身（{listed}）")
        banned_ghost = set(self.forbidden) & set(self.hidden)
        if banned_ghost:
            listed = "、".join(f"{pair[0]}/{pair[1]}" for pair in sorted(banned_ghost))
            raise ValueError(f"{self.case_id}：同一版本对不能既全局禁止又只是本档隐身（{listed}）")
        object.__setattr__(
            self, "distractors", _pairs(self.distractors, side=f"{self.case_id}.distractors")
        )
        # 同一版本对既「该召回」又「是干扰项」时，`recall` 与 `hard_negative_hits` 会互相顶替：
        # 一个说它对、一个说它错，而两个数都动不了。这是标注矛盾，不是读数，所以当场拒。
        clash = set(self.expected) & set(self.distractors)
        if clash:
            listed = "、".join(f"{pair[0]}/{pair[1]}" for pair in sorted(clash))
            raise ValueError(f"{self.case_id}：同一版本对不能既是期望证据又是硬负例（{listed}）")
        ghost_noise = set(self.hidden) & set(self.distractors)
        if ghost_noise:
            # 分开报是因为两句指向不同的修法：前者是「第三档的隐身名单写错」，
            # 后者是「硬负例标错」。合并成一句会让人去改错那一列。
            listed = "、".join(f"{pair[0]}/{pair[1]}" for pair in sorted(ghost_noise))
            raise ValueError(f"{self.case_id}：同一版本对不能既本档隐身又是硬负例（{listed}）")
        for name in ("dense_hits", "sparse_hits", "fused_candidates", "acl_dropped"):
            _counts(f"{self.case_id}.{name}", getattr(self, name))
        object.__setattr__(
            self,
            "degraded",
            tuple(sorted({str(item).strip() for item in self.degraded} - {""})),
        )

    @property
    def has_expected(self) -> bool:
        return bool(self.expected)

    @property
    def rank_of_first_hit(self) -> int | None:
        """首个命中期望集的**名次**（1 起，扫完整条交付列）。

        不受 `k` 截断：`mrr` 只看前 k 名，而「该回来但排在第 9」这条信息在定位问题时最值钱
        ——它说的是排序错了不是召回漏了。`k` 之外的命中照样进这个数，`missed` 也照它算。
        """
        wanted = set(self.expected)
        for position, pair in enumerate(self.recalled, start=1):
            if pair in wanted:
                return position
        return None

    @property
    def missed(self) -> tuple[tuple[int, int], ...]:
        """期望集里**整轮都没出现**的版本对（不受 k 截断）。

        与 `recall < 1` 的差别有用途：前者说「这块内容在索引里够不着」，后者还包含
        「够得着但排在窗口外」。截断造成的缺口由 `rank_of_first_hit > k` 单独露出来。
        """
        delivered = set(self.recalled)
        return tuple(pair for pair in self.expected if pair not in delivered)

    @property
    def violated(self) -> tuple[tuple[int, int], ...]:
        """交付列里出现的**禁止**版本对。

        它不是 `recall` 的一部分，也不是同一个动作能修的：召回侧漏了要动宽度或切分，
        这里说的是**该收掉的没收掉**（旧版本、越权身份）。所以它单列一条判定，
        不与「空召回」合并——合并就把两种坏法折成一个数（规矩 10）。
        """
        banned = set(self.forbidden)
        return tuple(pair for pair in self.recalled if pair in banned)

    @property
    def hidden_hits(self) -> tuple[tuple[int, int], ...]:
        """本档**应当看不见**却出现在交付列里的版本对。

        它与 `violated` 分开的理由是动作相反：`violated` 非空要说「旧版没截住」或「越权」，
        这一格说的是「权限收窄没生效」——前者动版本与过滤条件，后者动主体集物化。
        合成就把人支使去查错的那一侧。
        """
        ghost = set(self.hidden)
        return tuple(pair for pair in self.recalled if pair in ghost)

    @property
    def is_mixed(self) -> bool:
        """本题对这一档**既考了可见、又考了隐身**——第三档之所以是第三档的唯一判据。"""
        return bool(self.expected) and bool(self.hidden)

    @property
    def distractor_hits(self) -> tuple[tuple[int, int], ...]:
        """交付列里出现的**硬负例**（按交付次序，不去重名次）。

        它与 `recall` 是两笔账：`recall` 低可以是「该来的没来」，这一格说的是「不该排在前面的
        排进来了」。收窄语料前这一格恒为空，所以它的读者是消融表而不是判定表。
        """
        banned = set(self.distractors)
        return tuple(pair for pair in self.recalled if pair in banned)

    def label_of(
        self, pair: tuple[int, int], labels: Mapping[tuple[int, int], str] | None = None
    ) -> str:
        """坐标 → 显示名，供入口与报告共用（避免出现第二套格式化口径）。"""
        return _label(pair, dict(labels or {}))

    def metric(self, name: str) -> float | bool | None:
        """单格指标。无期望证据的用例交 `None`——**不是 0.0**。

        把拒答档的 `recall` 记成 0.0 会同时犯两个错：它让汇总均值里凭空多出 12 个零，
        又把「这一格不适用」说成「这一格全错」。金标那边同一条取舍写成 `if has_evidence else None`。
        """
        if not self.has_expected:
            return None
        relevant = set(self.expected)
        if name == "recall":
            return round(recall_at_k(self.recalled, relevant, self.k), ROUND_DIGITS)
        if name == "hit":
            return hit_at_k(self.recalled, relevant, self.k)
        if name == "mrr":
            return round(reciprocal_rank(self.recalled, relevant, self.k), ROUND_DIGITS)
        if name == "ndcg":
            return round(ndcg_at_k(self.recalled, relevant, self.k), ROUND_DIGITS)
        raise KeyError(f"未知指标 {name!r}（可用：{list(METRIC_KEYS)}）")

    @property
    def metrics(self) -> Mapping[str, float | bool | None]:
        return {name: self.metric(name) for name in METRIC_KEYS}


@dataclass(frozen=True, slots=True)
class WorldFacts:
    """这一轮世界的账目。判定要用的**全部**非用例事实都在这里，缺一条就判不出「可疑」。

    `chunks` 与 `indexed_rows` 分两格是因为它们**必然**在某一轮开始不等：前者是 `write_chunks`
    之后回 MySQL 数出来的，后者是索引侧读回来的（规矩 12：结算不信返回计数）。把它们合成一格
    「已索引块数」就等于放弃了这个探针唯一能顺带验到的交叉计数。
    """

    stamp: str
    backend: str
    collection: str
    embedding_model: str
    embedding_dim: int
    docs: int
    chunks: int
    indexed_rows: int
    #: 这一轮**实际用掉的**候选窗宽度，不是模块常量：评测档可以显式收窄它，而判定要读的是
    #: 跑出来的那一档。必填没有默认值——有默认就等于「忘了传」能悄悄算出一个漂亮的覆盖率。
    candidate_width: int
    #: 这一轮的重排器是谁：`RERANKER_IDENTITY` 或模型名。**必填**的理由与宽度同一条——
    #: 恒等替身下消融表末列与融合列同数是算术必然，把它读成「重排没有收益」是本探针最贵的
    #: 一种错，而唯一能挡住它的就是报告头上印出当时真挂着的那个对象叫什么。
    reranker: str
    declared_cases: int
    indexable_pairs: frozenset[tuple[int, int]]
    corpus_sha: str
    dataset_sha: str
    #: 上游对请求形状说不行的那些点（`"种索引: kind=bad_request"` 一类）。非空即整轮 `rejected`。
    rejections: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        for name in ("stamp", "backend", "collection", "embedding_model", "reranker"):
            if not getattr(self, name).strip():
                raise ValueError(f"{name} 不能为空——报告要能说清这批数是**哪套东西**给的")
        object.__setattr__(
            self, "embedding_dim", _counts("embedding_dim", self.embedding_dim, minimum=1)
        )
        for name in ("docs", "chunks", "indexed_rows", "declared_cases"):
            _counts(name, getattr(self, name))
        _counts("candidate_width", self.candidate_width, minimum=1)
        if self.docs < 1:
            raise ValueError("docs 至少为 1：没有文档的世界测不了检索")
        object.__setattr__(
            self, "indexable_pairs", frozenset(_pairs(self.indexable_pairs, side="indexable_pairs"))
        )
        object.__setattr__(
            self,
            "rejections",
            tuple(str(item).strip() for item in self.rejections if str(item).strip()),
        )

    @property
    def coverage_ratio(self) -> float:
        """这一轮的候选窗占库容多少——**分辨力前置的输入**，也是报告头的字段（口径 6）。

        分母取 `indexed_rows` 而不是 `chunks`：窗口是从**索引**里捞行的，两侧不等时（那另有
        一支）拿块数算会把「索引缺行」洗成「窗口收得够窄」。上限封在 1.0：窗比库宽的时候
        每次都是整库在手，166% 这种数没有可读的含义，而它要翻的那一档与 100% 是同一档。
        """
        return min(self.candidate_width / max(self.indexed_rows, 1), 1.0)


@dataclass(frozen=True, slots=True)
class Verdict:
    """判定结果。构造期挡两件事：**无因不结论**，以及「绿得没有解释」。"""

    outcome: Outcome
    reasons: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        materialized = tuple(str(item).strip() for item in self.reasons if str(item).strip())
        object.__setattr__(self, "reasons", materialized)
        if self.outcome is Outcome.OK and materialized:
            raise ValueError("outcome=ok 不得带 reasons：每一条 reason 都该在判定表里有一个分支")
        if self.outcome is not Outcome.OK and not materialized:
            raise ValueError(f"outcome={self.outcome.value} 必须点名为什么——「没结论」也要有出处")


@dataclass(frozen=True, slots=True)
class TierSummary:
    """一档的汇总。均值只在**有期望证据**的用例上算（第 3 条）。"""

    tier: str
    cases: int
    errored: int
    with_expected: int
    empty_recalled: int
    means: Mapping[str, float | None]
    zero_hit: tuple[str, ...]

    def metric(self, name: str) -> float | None:
        return self.means.get(name)

    def as_row(self) -> str:
        cells = [_fmt(value) for value in (self.means[name] for name in METRIC_KEYS)]
        return (
            f"{self.tier:<8} {self.cases:>3} {self.with_expected:>4} {self.errored:>3} "
            f"{self.empty_recalled:>4} {' '.join(f'{cell:>8}' for cell in cells)}"
        )


# tier 列宽 8：第三档的名字 `partial` 恰好 7 字符，`<6` 会把它挤出一格并把整列错位。
_SUMMARY_HEADER = f"{'tier':<8} {'用例':>4} {'有证据':>5} {'跑挂':>4} {'空召回':>5} " + " ".join(
    f"{name:>8}" for name in METRIC_KEYS
)


def summarise_tier(rows: Sequence[CaseReading], tier: str) -> TierSummary:
    """一档的汇总。`hit` 的均值就是命中率（真=1、假=0）。"""
    if tier not in TIERS:
        raise KeyError(f"没有 {tier!r} 这一档（可用：{list(TIERS)}）")
    picked = [row for row in rows if row.tier == tier]
    scored = [row for row in picked if row.has_expected and not row.error]
    means: dict[str, float | None] = {}
    for name in METRIC_KEYS:
        values = [row.metric(name) for row in scored]
        numbers = [float(value) for value in values if value is not None]
        means[name] = round(sum(numbers) / len(numbers), ROUND_DIGITS) if numbers else None
    return TierSummary(
        tier=tier,
        cases=len(picked),
        errored=sum(1 for row in picked if row.error),
        with_expected=len(scored),
        empty_recalled=sum(1 for row in picked if not row.recalled),
        means=MappingProxyType(means),
        zero_hit=tuple(
            row.case_id for row in scored if row.has_expected and row.metric("hit") is False
        ),
    )


@dataclass(frozen=True, slots=True)
class AblationReading:
    """消融表的**一列**：链路走到某一步为止时，同一批 staff 用例上的汇总。

    指标不自己算——由 `ablation_reading` 从 `summarise_tier` 折出来。理由与模块第 1 条同一条：
    算两遍就有对不上的一天，而对不上的那一列看起来只是「这一段链路没收益」。
    """

    stage: str
    cases: int
    scored: int
    errored: int
    means: Mapping[str, float | None]
    #: 交付列里落进硬负例的**次数**（跨用例求和）。`None` 是「这套用例一条硬负例都没标注」，
    #: **不是 0**：填 0 会把「没标」说成「标了且都没挤进来」——那是本表最想区分的一句话，
    #: 而语料侧的标注在下一格才落地（`docs/progress/p8-round3.md` 格 3）。
    hard_negative_hits: int | None = None

    def __post_init__(self) -> None:
        if self.stage not in ABLATION_STAGES:
            raise ValueError(
                f"未知消融列 {self.stage!r}（可用：{list(ABLATION_STAGES)}）——"
                "加一列要先决定它与哪一段链路对应，不是在表里多一行"
            )
        for name in ("cases", "scored", "errored"):
            _counts(f"{self.stage}.{name}", getattr(self, name))
        if self.scored > self.cases:
            raise ValueError(f"{self.stage}：计分用例 {self.scored} 条多于用例总数 {self.cases} 条")
        if self.errored > self.cases:
            raise ValueError(f"{self.stage}：跑挂 {self.errored} 条多于用例总数 {self.cases} 条")
        missing = [name for name in METRIC_KEYS if name not in self.means]
        if missing:
            raise ValueError(f"{self.stage}：均值缺指标 {missing}——缺列会渲染成 0 而不是 `-`")
        object.__setattr__(self, "means", MappingProxyType(dict(self.means)))

    def metric(self, name: str) -> float | None:
        if name not in METRIC_KEYS:
            raise KeyError(f"未知指标 {name!r}（可用：{list(METRIC_KEYS)}）")
        return self.means[name]

    @property
    def is_perfect(self) -> bool:
        """这一列四个指标全满分。**没有计分行时为 False**——空表不构成饱和证据。"""
        values = [self.means[name] for name in METRIC_KEYS]
        return self.scored > 0 and all(value is not None and value >= 1.0 for value in values)

    def as_row(self) -> str:
        cells = " ".join(f"{_fmt(self.means[name]):>8}" for name in METRIC_KEYS)
        distractors = "-" if self.hard_negative_hits is None else str(self.hard_negative_hits)
        return (
            f"{self.stage:<9} {self.cases:>3} {self.scored:>4} {self.errored:>3} {cells} "
            f"{distractors:>6}"
        )


def ablation_reading(stage: str, rows: Sequence[CaseReading]) -> AblationReading:
    """一列的读数：只吃 staff 档（blind 档期望集为空，进均值会把那张表整体拉平）。

    干扰项计数在**全表都没有标注**时交 `None`。为什么不逐列各交自己的：消融表是拿列间差说话的，
    一列有标注另一列没有是装配错误而不是读数差异——所以「标没标」是这张表的**全局**属性。
    """
    summary = summarise_tier(rows, TIER_STAFF)
    labelled = any(row.distractors for row in rows if row.tier == TIER_STAFF)
    return AblationReading(
        stage=stage,
        cases=summary.cases,
        scored=summary.with_expected,
        errored=summary.errored,
        means=summary.means,
        hard_negative_hits=(
            sum(len(row.distractor_hits) for row in rows if row.tier == TIER_STAFF)
            if labelled
            else None
        ),
    )


def _first_seen_pairs(
    pairs: Sequence[tuple[int, int]],
) -> tuple[tuple[int, int], ...]:
    """按**首次出现**去重，保持次序。名次就是这个次序里的位置。

    为什么必须先折一遍：`metrics.rank_movement` 要求两侧无重复，重复时它**抛**
    （`_require_ranks`），而交付列里同一版本对占几槽是常态（一块文档被切成几块就占几槽，
    `report_lines` 的「中几格 / 占几槽」就是同一件事）。第二次命中不产生第二个名次——
    这一格答的是「它被挪到哪去了」。
    """
    seen: set[tuple[int, int]] = set()
    out: list[tuple[int, int]] = []
    for pair in pairs:
        if pair not in seen:
            seen.add(pair)
            out.append(pair)
    return tuple(out)


@dataclass(frozen=True, slots=True)
class MovementReading:
    """消融表**一条腿**的名次位移（跨用例求和，只吃 staff 档）。

    三对计数各自独立、**不许合并**（口径 8 与规矩 10）：`上移 / 下移 / 原位` 只算两侧都在的
    格子，`掉出` 与 `新入` 是「一次消失」与「一次出现」，不是位移。把它们折进位移就会让
    「融合把候选换了一批」与「融合把同一批重新排了序」长成同一个数——而这两件事要动的旋钮
    相反（召回宽度 vs 融合权重）。

    金标那四格是**同一个共有集的子集**，不是第二份账：`上移` 说全体候选被挪成什么样，
    `金标平均Δ` 只说**该回来的那些**格子被挪成什么样（正数 = 上移）。前者为正而后者为负
    恰好是「把噪声顶上去了」那一格，合成一列就消失了。
    """

    from_stage: str
    to_stage: str
    cases: int
    #: 有两列不齐（某一侧没跑成 / 跑挂）因而**没算**的用例数。它与 `cases` 分开写，
    #: 否则一份「16 格里 4 格没数」的均值与一份 12 格的均值在表上逐字同形。
    skipped: int
    common: int
    promoted: int
    demoted: int
    unmoved: int
    dropped: int
    entered: int
    #: 绝对位移之和。存**整数总量**而不是均值，是为了让 `common == 0` 那一格能被区分出来：
    #: `metrics.rank_movement.mean_abs_delta` 在无交集时交 0.0，而 0.0 在这张表里读起来
    #: 像「完全没挪」。均值由本类的属性现算，缺分母就交 `None`。
    total_abs_delta: int
    gold_common: int
    gold_promoted: int
    gold_demoted: int
    gold_unmoved: int
    #: 有符号：`before - after` 之和，正数 = 金标整体被**往上**挪。
    gold_net_delta: int

    def __post_init__(self) -> None:
        if (self.from_stage, self.to_stage) not in MOVEMENT_PAIRS:
            raise ValueError(
                f"未知位移对 {self.label!r}（可用：{[f'{a}→{b}' for a, b in MOVEMENT_PAIRS]}）——"
                "加一条腿要先决定它比的是哪两段，不是在表里多一行"
            )
        for name in (
            "cases",
            "skipped",
            "common",
            "promoted",
            "demoted",
            "unmoved",
            "dropped",
            "entered",
            "gold_common",
            "gold_promoted",
            "gold_demoted",
            "gold_unmoved",
        ):
            _counts(f"{self.label}.{name}", getattr(self, name))
        _counts(f"{self.label}.gold_net_delta", self.gold_net_delta, minimum=-(10**9))
        if self.promoted + self.demoted + self.unmoved != self.common:
            raise ValueError(
                f"{self.label}：上移+下移+原位 = "
                f"{self.promoted}+{self.demoted}+{self.unmoved} 与共有 {self.common} 不闭合"
                "——不闭合就意味着有格子被算了两次或压根没算"
            )
        if self.gold_promoted + self.gold_demoted + self.gold_unmoved != self.gold_common:
            raise ValueError(f"{self.label}：金标三档之和与金标共有 {self.gold_common} 不闭合")
        if self.gold_common > self.common:
            raise ValueError(
                f"{self.label}：金标共有 {self.gold_common} 超过共有 {self.common}——"
                "金标是共有集的子集，超过就是两侧不同源"
            )
        if self.common == 0 and self.total_abs_delta:
            raise ValueError(
                f"{self.label}：共有为 0 却记着位移总量 {self.total_abs_delta}——"
                "无从平均的格子不许留绝对位移"
            )
        if self.cases == 0 and (self.common or self.dropped or self.entered):
            raise ValueError(f"{self.label}：一条用例都没折进来却有位移读数——分子分母不同批")

    @property
    def label(self) -> str:
        return f"{self.from_stage}→{self.to_stage}"

    @property
    def mean_abs_delta(self) -> float | None:
        """共同元素的平均绝对位移。**无共同元素时是 `None` 而不是 0.0**（见 `total_abs_delta`）。"""
        if self.common == 0:
            return None
        return round(self.total_abs_delta / self.common, ROUND_DIGITS)

    @property
    def gold_mean_delta(self) -> float | None:
        """金标格子的平均**有符号**位移（正 = 上移）。金标为空时无从平均，交 `None`。"""
        if self.gold_common == 0:
            return None
        return round(self.gold_net_delta / self.gold_common, ROUND_DIGITS)

    @property
    def is_still(self) -> bool:
        """这一条腿**什么都没动**：两侧集合相同且逐位同序。`cases == 0` 不算「没动」。"""
        return (
            self.cases > 0
            and self.promoted == 0
            and self.demoted == 0
            and self.dropped == 0
            and self.entered == 0
        )

    def as_row(self) -> str:
        return (
            f"{self.label:<16} {self.cases:>3} {self.skipped:>3} {self.common:>4} "
            f"{self.promoted:>4} {self.demoted:>4} {self.unmoved:>4} "
            f"{self.dropped:>4} {self.entered:>4} {_fmt(self.mean_abs_delta):>8} "
            f"{self.gold_common:>5} {_fmt(self.gold_mean_delta):>8}"
        )


def movement_reading(
    from_stage: str,
    to_stage: str,
    before_rows: Sequence[CaseReading],
    after_rows: Sequence[CaseReading],
) -> MovementReading:
    """一条腿的读数。与 `ablation_reading` 同一条立意：**只吃 staff 档**，指标不在这里重算。

    配对只按 `case_id`，且**两侧都得跑成**：`error` 非空的那一格进 `skipped` 而不进共有——
    把「没有读数」当成「名次没动」会静默摊薄均值，而那格的真相是「这一格压根没跑」
    （与 `CaseReading.error` 那条 docstring 同一取舍）。
    """
    after_by_id = {
        row.case_id: row for row in after_rows if row.tier == TIER_STAFF and not row.error
    }
    cases = 0
    candidates = 0
    folded: dict[str, int] = dict.fromkeys(
        (
            "common",
            "promoted",
            "demoted",
            "unmoved",
            "dropped",
            "entered",
            "total_abs_delta",
            "gold_common",
            "gold_promoted",
            "gold_demoted",
            "gold_unmoved",
            "gold_net_delta",
        ),
        0,
    )
    for row in before_rows:
        if row.tier != TIER_STAFF:
            continue
        # 跑挂的 staff 格仍计入 `candidates`：它「跑了但没读数」，与「这一格压根不在档上」
        # 是两种坏法，只在最后一道算差额时合流（规矩 10）。
        candidates += 1
        peer = after_by_id.get(row.case_id)
        # 跑挂的那一格进 `skipped`：它既不该进分子（没有读数），也不该从分母上消失
        # ——否则「16 格里 4 格没数」的均值与「12 格」的均值在表上就同形了。
        if peer is None or row.error:
            continue
        cases += 1
        movement = rank_movement(_first_seen_pairs(row.recalled), _first_seen_pairs(peer.recalled))
        folded["common"] += len(movement.shifts)
        folded["promoted"] += movement.promoted
        folded["demoted"] += movement.demoted
        folded["unmoved"] += movement.unmoved
        folded["dropped"] += len(movement.only_in_before)
        folded["entered"] += len(movement.only_in_after)
        folded["total_abs_delta"] += sum(abs(shift.delta) for shift in movement.shifts)
        wanted = set(row.expected)
        gold = [shift for shift in movement.shifts if shift.key in wanted]
        folded["gold_common"] += len(gold)
        folded["gold_promoted"] += sum(1 for shift in gold if shift.delta > 0)
        folded["gold_demoted"] += sum(1 for shift in gold if shift.delta < 0)
        folded["gold_unmoved"] += sum(1 for shift in gold if shift.delta == 0)
        folded["gold_net_delta"] += sum(shift.delta for shift in gold)
    return MovementReading(
        from_stage=from_stage,
        to_stage=to_stage,
        cases=cases,
        skipped=candidates - cases,
        **folded,
    )


def movement_readings(
    columns: Mapping[str, Sequence[CaseReading]],
) -> tuple[MovementReading, ...]:
    """从消融四列折出三条腿。**列不在就只少它参与的那条腿**，不整表作废。

    缺列这件事由消融表那条闸点名（`judge` 的「与四列名单不符」），这里不重复报（规矩 10）——
    但也不能反过来把缺列的腿折成一堆零：那会把「没跑第四列」写成「第四列什么都没挪」。
    """
    return tuple(
        movement_reading(from_stage, to_stage, columns[from_stage], columns[to_stage])
        for from_stage, to_stage in MOVEMENT_PAIRS
        if from_stage in columns and to_stage in columns
    )


def judge(
    rows: Sequence[CaseReading],
    facts: WorldFacts,
    *,
    ablation: Sequence[AblationReading] = (),
    movement: Sequence[MovementReading] = (),
) -> Verdict:
    """把读数折成一个结论 + 逐条理由。**这里不判「基线高低」**（第 4 条）。

    每个分支各对应一种「报告会被读错」的形状，次序是硬的：先上游（没有它就没有数），
    再装配（用例数、期望坐标不在世界里），最后才是世界内部自相矛盾（索引行数、权限、正对照）。
    """
    if facts.rejections:
        return Verdict(
            Outcome.REJECTED, tuple(f"上游拒了请求：{item}" for item in facts.rejections)
        )

    reasons: list[str] = []
    if not rows:
        return Verdict(Outcome.INCONCLUSIVE, ("一条用例的读数都没有：这一轮什么都没测",))

    if len(rows) != facts.declared_cases:
        reasons.append(
            f"数据集声明 {facts.declared_cases} 条用例，实收 {len(rows)} 条——有格子没跑，表是残缺的"
        )

    failed = [row.case_id for row in rows if row.error]
    if failed:
        listed = "、".join(failed[:6])
        more = f" 等 {len(failed)} 条" if len(failed) > 6 else ""
        reasons.append(f"跑挂的用例：{listed}{more}（异常记录在逐用例行，不在这里复述）")

    # 跑成了但换了口径：这一格的数与它旁边那格不是同一把尺子量出来的，所以它进 INCONCLUSIVE
    # 而不是被当作一个正常的低读数（`error` 那一支说的是「压根没跑」，两支各一个动作）
    degraded_rows = [row for row in rows if not row.error and row.degraded]
    if degraded_rows:
        codes = sorted({code for row in degraded_rows for code in row.degraded})
        listed = "、".join(row.case_id for row in degraded_rows[:6])
        more = f" 等 {len(degraded_rows)} 条" if len(degraded_rows) > 6 else ""
        reasons.append(
            f"带降级码的用例：{listed}{more}（码：{'、'.join(codes)}）——"
            "这些格的召回是在换过口径的链路上量的，不能与其余格并成一个均值"
        )

    # `hidden` 一起检：**只检 expected 的旧口径会让第三档永远绿**——
    # 隐身坐标若压根不在世界里，「看不见」就是恒真的假话（没索引 ≠ 被权限收掉）。
    unknown = sorted(
        {
            pair
            for row in rows
            for pair in (*row.expected, *row.hidden)
            if pair not in facts.indexable_pairs
        }
    )
    if unknown:
        reasons.append(
            f"标注指向世界外的版本对：{[_label(pair, {}) for pair in unknown][:6]}——"
            "这是装配与标注分叉，不是检索坏了"
        )

    if facts.indexed_rows != facts.chunks:
        reasons.append(
            f"索引回读 {facts.indexed_rows} 行，落库分块 {facts.chunks} 行——"
            "两侧不同，任何一格的读数都可能建立在缺行上"
        )

    # 分辨力前置（口径 6）。排在世界自洽之后：先确认库是那个库，再确认量具够不够窄。
    # 用「严格大于」而不是「大于等于」：边界本身要能被钉住，两边含住会让阈值一动就双红。
    if facts.coverage_ratio > INCONCLUSIVE_COVERAGE_MAX:
        reasons.append(
            f"候选窗 {facts.candidate_width} / 索引 {facts.indexed_rows} 行 = 覆盖 "
            f"{facts.coverage_ratio:.1%}，超过分辨力上限 {INCONCLUSIVE_COVERAGE_MAX:.0%}——"
            "窗口几乎每次都能把期望证据捞进来，这组的 recall 与 hit 是窗口的读数而不是链子的读数，"
            "要它构成证据得先把宽度收窄到库容的 5%~10%"
        )

    # 消融表自己的分辨力前置（口径 7）。排在覆盖率之后：窗口先决定「有没有可能失败」，
    # 四列再决定「这张表量出了差别没有」。缺列与饱和各说一件事，不合并（规矩 10）。
    if ablation:
        missing = [stage for stage in ABLATION_STAGES if stage not in {r.stage for r in ablation}]
        extra = sorted({r.stage for r in ablation} - set(ABLATION_STAGES))
        if missing or extra:
            named = "、".join(missing + extra)
            reasons.append(
                f"消融表与四列名单不符（缺或多：{named}）——不完整的表会被当成完整的读，"
                f"而缺的那一列恰好是「加这一段值不值」"
            )
        elif all(row.is_perfect for row in ablation):
            reasons.append(
                "消融四列的每个指标都是满分：这一轮什么也没消融。这不是链路强，是**用例集饱和**——"
                "期望证据在窄窗里也几乎必然回来。要动的旋钮是语料难度"
                "（同主题不同阈值 / 例外覆盖一般 / 跨部门近似条款），不是检索参数"
            )

    # 位移表的两支各说一件事，且都不与上面那支合并（规矩 10）：一条说表残缺，一条说两列不同源。
    if movement:
        stages = {row.stage for row in ablation}
        wanted = {pair for pair in MOVEMENT_PAIRS if set(pair) <= stages}
        got = {(leg.from_stage, leg.to_stage) for leg in movement}
        if got != wanted:
            named = "、".join(f"{a}→{b}" for a, b in sorted(wanted ^ got))
            reasons.append(
                f"位移表与消融列不成套（缺或多：{named}）——三列齐而只折两条腿，"
                "读的人会以为缺的那条不需要比，而它恰好是本轮新加那一段的收益"
            )
    if facts.reranker == RERANKER_IDENTITY:
        # 恒等替身的 `rerank` 交回的是**严格递减**的分，所以末列与融合列逐位同序是算术必然。
        # 量到位移就只有两种解释：末列另跑了一次完整入口（换了查询向量），或报告头说的档位
        # 与实际挂着的东西分叉了。两者都是装配缺陷，不是「重排有效」。
        split = [
            leg.label
            for leg in movement
            if (leg.from_stage, leg.to_stage) == (STAGE_FUSED, STAGE_RERANKED)
            and leg.cases > 0
            and not leg.is_still
        ]
        if split:
            reasons.append(
                f"恒等替身却在 {'、'.join(split)} 上量到位移：这两列本该逐字同序——"
                "要么末列又走了一次完整入口（于是同一格有两个数），"
                "要么报告头的档位名与实际挂着的重排器分叉"
            )

    staff = [row for row in rows if row.tier == TIER_STAFF and not row.error]
    partial = [row for row in rows if row.tier == TIER_PARTIAL and not row.error]
    blind = [row for row in rows if row.tier == TIER_BLIND and not row.error]
    if not staff:
        reasons.append("staff 档一条都没跑成：没有正对照，blind 档的空读数不成立")
    if not blind:
        reasons.append("blind 档一条都没跑成：预期拒答那一格缺席，验收没满足")
    if not partial:
        reasons.append(
            "partial 档一条都没跑成：三档缺中间那一格，「权限收窄」与「权限没有」仍是同一个数——"
            "要补的是种世界那一侧的第三个 asker 与它的部门归属，不是在这里多写一行判定"
        )

    staff_by_id = {row.case_id: row for row in staff}
    leaked = [row.case_id for row in blind if row.recalled]
    if leaked:
        listed = "、".join(leaked[:6])
        more = f" 等 {len(leaked)} 条" if len(leaked) > 6 else ""
        reasons.append(
            f"无权身份仍召得回：{listed}{more}——世界没有收住权限，"
            "这一轮的 blind 数不能当拒答档读数用"
        )

    crossed = sorted(
        {
            f"{row.tier}/{row.case_id}：{_label(pair, {})}"
            for row in rows
            if not row.error
            for pair in row.violated
        }
    )
    if crossed:
        listed = "、".join(crossed[:6])
        more = f" 等 {len(crossed)} 格" if len(crossed) > 6 else ""
        reasons.append(
            f"禁止的版本对仍在交付列里（{listed}{more}）——负断言不成立，"
            "要么收权没生效，要么旧版没截住"
        )
    # 第三档的三条各说一种「这一档白设」，且修法互不相同（规矩 10：不并成一条）。
    if partial and not any(row.hidden for row in partial):
        reasons.append(
            f"partial 档 {len(partial)} 格没有任何一格标出隐身证据：它看得见整库，"
            "于是这一档与 staff 档逐格同形、只多一行均值。要动的是种世界的部门归属，"
            "不是把这一支放宽"
        )
    if partial and not any(row.is_mixed for row in partial):
        reasons.append(
            "partial 档没有一格同时含可见期望与隐身期望：每一格都是整题隐身或整题可见，"
            "那它与 blind 档不可区分——本档要的读数恰恰是「同一题里被切成两半」那一格"
        )
    ghosted = [row.case_id for row in partial if row.hidden_hits]
    if ghosted:
        listed = "、".join(ghosted[:6])
        more = f" 等 {len(ghosted)} 条" if len(ghosted) > 6 else ""
        reasons.append(
            f"第三档的隐身证据出现在交付列：{listed}{more}——权限收窄没生效，"
            "这一档的 recall 分母（只看可见期望）也就不再是「同一条题更难答」而是「换了一条题」"
        )

    # 正对照：blind 的空必须踩在「同一问题换有权身份就召得回」上，否则那个 0 只证链子坏了（第 3 条）
    unpaired = [
        row.case_id
        for row in blind
        if not row.recalled
        and (staff_by_id.get(row.control or "") is None or staff_by_id[row.control or ""].error)
    ]
    if unpaired:
        reasons.append(
            f"blind 用例缺可对照的 staff 正对照：{'、'.join(unpaired[:6])}——那格空读数的解释不唯一"
        )
    dead_controls = [
        row.case_id
        for row in blind
        if not row.recalled
        and (control := staff_by_id.get(row.control or "")) is not None
        and not control.recalled
    ]
    if dead_controls:
        reasons.append(
            f"正对照自己也零召回：{'、'.join(dead_controls[:6])}——"
            "blind 的空与「索引是空的」不可区分"
        )

    # 世界可疑而不是基线低：召回与 dense 命中**同时**全零。只写「召回全零」会把一次真实的
    # 极差基线误判成无结论，而 dense_hits 全零另有一种解释（查询向量根本没算出来）。
    if staff and all(not row.recalled and row.dense_hits == 0 for row in staff):
        reasons.append(
            "staff 档召回行数与 dense 命中同时为 0：索引可能是空的或后端接错了，"
            "这一轮交不出基线（若世界确实有行，请把这条读成基线为 0 并复核本判据）"
        )

    if reasons:
        return Verdict(Outcome.INCONCLUSIVE, tuple(reasons))
    return Verdict(Outcome.OK)


def exit_code_for(verdict: Verdict) -> int:
    """**0** 交出了一组可用的数；**1** 跑了但结论不成立；**2** 由入口的前置层给（这里不产生）。"""
    return 0 if verdict.outcome is Outcome.OK else 1


def report_lines(
    rows: Sequence[CaseReading],
    facts: WorldFacts,
    verdict: Verdict,
    *,
    pair_labels: Mapping[tuple[int, int], str] | None = None,
    ablation: Sequence[AblationReading] = (),
    movement: Sequence[MovementReading] = (),
) -> tuple[str, ...]:
    """渲染报告。行序列而非大串：调用方要能逐行断言，而断言一大串就等于断言换行符位置。

    `ablation` 留空即**不渲染那一节**——没跑消融的报告不该出现一张空的四列表，
    否则「没跑」在纸面上与「跑了是 0」又是同一个形状。`movement` 同理，且它渲染在消融表**之后**：
    那张表是「走完几段的均值」，这一张是「同几段之间谁被挪走了」，先给前者才读得懂后者。
    """
    labels = dict(pair_labels or {})
    lines: list[str] = [
        "# 真嵌入检索基线",
        "",
        f"- 时间：{facts.stamp}",
        f"- 后端：{facts.backend}，集合 `{facts.collection}`",
        f"- 嵌入：模型 `{facts.embedding_model}`，维度 {facts.embedding_dim}",
        f"- 语料：{facts.docs} 篇 / 落库 {facts.chunks} 块 / 索引回读 {facts.indexed_rows} 行",
        (
            f"- 分辨力：候选窗 {facts.candidate_width} / 索引 {facts.indexed_rows} 行 = "
            f"覆盖 {facts.coverage_ratio:.1%}（判据上限 {INCONCLUSIVE_COVERAGE_MAX:.0%}）"
        ),
        f"- 重排器：`{facts.reranker}`",
        f"- 指纹：语料 `{facts.corpus_sha[:12]}`，数据集 `{facts.dataset_sha[:12]}`",
        "",
        f"## VERDICT：{verdict.outcome.value.upper()}",
    ]
    if verdict.reasons:
        lines.extend(f"- 理由：{reason}" for reason in verdict.reasons)
    else:
        lines.append("- 三档结构判据齐备，逐用例数可作基线。")

    lines.extend(["", "## 分档汇总", _SUMMARY_HEADER])
    for tier in TIERS:
        lines.append(summarise_tier(rows, tier).as_row())
    lines.append("")
    lines.append(
        "（`hit` 的均值即命中率；无期望证据的用例不进均值，标 `-`。"
        "**`partial` 一行的分母只算可见期望**，它与 `staff` 行不可直接比大小——"
        "两者不是同一把尺子，读成「第三档更低所以检索更差」就是把权限账记到了检索头上。）"
    )

    lines.extend(["", "## 逐用例（staff 档）", _CASE_HEADER])
    for row in rows:
        if row.tier == TIER_STAFF:
            lines.append(_case_line(row))

    lines.extend(["", "## 逐用例（partial 档，逐格隐身）"])
    partial_rows = [row for row in rows if row.tier == TIER_PARTIAL]
    if not partial_rows:
        lines.append("- 本档未跑：三档缺中间那一格，见 VERDICT 理由。")
    else:
        for row in partial_rows:
            visible = set(row.expected)
            slots = [pair for pair in row.recalled if pair in visible]
            ghost = len(row.hidden)
            leaked = len(row.hidden_hits)
            lines.append(
                f"- {row.case_id} 召回 {len(row.recalled)} 行 / 可见期望 {len(visible)} 中 "
                f"{len(set(slots))}（占 {len(slots)} 槽） / 隐身 {ghost} 漏回 {leaked}"
                f" / 收权丢 {row.acl_dropped}{_tail(row)}"
            )
        lines.append(
            "（「隐身」是本题对这一档**不该看见**的期望格；「漏回」非 0 = 权限没收住，"
            "它进 VERDICT 而不进任何一列的均值。「中几格」与「占几槽」是两个数："
            "指标吃的是版本对序列，同一格被多个块命中会占掉好几槽——只印一个就会读出"
            "「期望一共 1 格却命中 3 次」那种自相矛盾的话。）"
        )

    lines.extend(["", "## 逐用例（blind 档，只看结构）"])
    for row in rows:
        if row.tier == TIER_BLIND:
            lines.append(
                f"- {row.case_id} 召回 {len(row.recalled)} 行 / dense {row.dense_hits}"
                f" / sparse {row.sparse_hits} / 收权丢 {row.acl_dropped}"
                f" / 禁 {len(row.forbidden)} 格中 {len(row.violated)}"
                f"{_tail(row)}"
            )

    misses = [row for row in rows if row.tier == TIER_STAFF and not row.error and row.missed]
    if misses:
        lines.extend(["", "## 没召回到哪些期望证据"])
        for row in misses:
            pairs = "、".join(_label(pair, labels) for pair in row.missed)
            rank = row.rank_of_first_hit
            lines.append(
                f"- {row.case_id}：期望 {len(row.expected)} 格，缺 {len(row.missed)} 格（{pairs}）"
                f"，首命中名次 {rank if rank is not None else '无'}，k={row.k}"
            )
    else:
        lines.extend(["", "## 没召回到哪些期望证据", "- 无：每条 staff 用例的期望集都在交付列里。"])

    lagging = [
        row.case_id
        for row in rows
        if row.tier == TIER_STAFF
        and not row.error
        and (rank := row.rank_of_first_hit) is not None
        and rank > row.k
    ]
    if lagging:
        lines.append(f"- 首命中落在窗口外（该动宽度或排序）：{'、'.join(lagging)}")

    if ablation:
        lines.extend(["", "## 消融四列", _ABLATION_HEADER])
        by_stage = {row.stage: row for row in ablation}
        lines.extend(by_stage[stage].as_row() for stage in ABLATION_STAGES if stage in by_stage)
        lines.extend(
            [
                "",
                "（四列吃**同一条查询向量、同一个候选宽、同一个 `rerank_top_n` 截断**，"
                "列间只差「走完几段链路」。）",
            ]
        )
        if facts.reranker == RERANKER_IDENTITY:
            lines.append(
                f"- 本轮重排器是恒等替身：`{STAGE_RERANKED}` 与 `{STAGE_FUSED}` 两列"
                "**同数是算术必然**，本表**不含**重排收益。要那一格得 `--reranker bailian` 重跑。"
            )
        else:
            lines.append(
                f"- 本轮重排器是 `{facts.reranker}`，故 `{STAGE_RERANKED}` 与 `{STAGE_FUSED}` 的差"
                "**才是**重排的读数；它只在同一批用例、同一份窗口上成立。"
            )
        if all(row.hard_negative_hits is None for row in ablation):
            lines.append(
                "- 「硬负例」列是 `-`：这套用例**没有标注**干扰项，所以「recall 掉了」与"
                "「干扰项挤进前列」在这张表里仍是同一种形状。"
            )
        perfect = [row.stage for row in ablation if row.is_perfect]
        if len(perfect) == len(ablation):
            lines.append("- 四列全满分——见 VERDICT 理由里的饱和那一支，别把它读成链路已到位。")

    if movement:
        lines.extend(["", "## 名次位移（消融列之间）", _MOVEMENT_HEADER])
        by_leg = {f"{leg.from_stage}→{leg.to_stage}": leg for leg in movement}
        lines.extend(by_leg[f"{a}→{b}"].as_row() for a, b in MOVEMENT_PAIRS if f"{a}→{b}" in by_leg)
        lines.extend(
            [
                "",
                "（一行是一条**列间**比较，只吃 staff 档；名次取版本对的**首次出现**，"
                "同一格占几槽不产生第二个名次。`共有` 只算两侧都在的格子，"
                "`掉出` 与 `新入` 各成一格——一条候选从第 2 名掉出结果集不是一次位移"
                "而是一次消失。`金标平均Δ` 只算期望集里那些格，**正数 = 上移**，"
                "它与 `上移` 那列不是同一件事：前者说「该回来的有没有被往前挪」，"
                "后者说「整批候选被挪成什么样」，并成一个「综合位移」就丢了那一格。）",
            ]
        )
        if facts.reranker == RERANKER_IDENTITY:
            lines.append(
                f"- `{STAGE_FUSED}→{STAGE_RERANKED}` 一行在恒等替身下全零是**算术必然**，"
                "本表**不含**重排的位移读数。判定闸会在这一行非零时报「两列不同源」。"
            )
        else:
            lines.append(
                f"- 本轮挂着真重排器 `{facts.reranker}`，故 `{STAGE_FUSED}→{STAGE_RERANKED}` "
                "那一行**才是**重排把谁挪走了的读数。"
            )
        no_gold = [leg.label for leg in movement if leg.gold_mean_delta is None]
        if no_gold:
            lines.append(
                f"- {'、'.join(no_gold)} 的金标无从平均：两侧**没有共同的期望格子**，"
                "那一格是 `-` 而不是 0（「没挪」与「没法比」是两个答案）。"
            )

    lines.extend(["", "## 口径"])
    if facts.reranker == RERANKER_IDENTITY:
        lines.append(
            "- 重排器是恒等的（不给降级码，也不改次序），故逐用例表**不含真重排**；"
            "报告头那一行写的是实际挂着的东西。"
        )
    else:
        lines.append(f"- 重排器是 `{facts.reranker}`（真上游），逐用例表与消融末列都吃它。")
    lines.append("- 指标吃的是版本对序列，与替身级金标同一粒度。")
    lines.append("- 后端与集合名见报告头：Lite 上的数不等于真服务端的数。")
    lines.append("- 逐用例行的「降级」尾巴是 `DegradedReason`，它不是 0 也不是失败，")
    lines.append("    它说的是「这一格换了一把尺子」。")
    return tuple(lines)


_CASE_HEADER = (
    f"{'用例':<9} {'k':>2} {'召回':>4} {'dense':>5} {'sparse':>6} {'融合':>4} {'收权':>4} "
    f"{'命中':>4} {'首名':>4} " + " ".join(f"{name:>8}" for name in METRIC_KEYS)
)


_ABLATION_HEADER = (
    f"{'列':<9} {'用例':>3} {'计分':>4} {'跑挂':>4} "
    + " ".join(f"{name:>8}" for name in METRIC_KEYS)
    + f" {'硬负例':>6}"
)

#: 位移表的表头。**两枚分母各成一列**（`用例` 与 `共有`）：前者说这个均值是几格上的，
#: 后者说这几格一共贡献了几个可比较的版本对——只有均值就没有「12 格摊出来的 0.4」与
#: 「2 格摊出来的 0.4」的差别（§8 那句「`cases` 强制」在这一列的落点）。
_MOVEMENT_HEADER = (
    f"{'腿':<16} {'用例':>3} {'跳过':>3} {'共有':>4} "
    f"{'上移':>4} {'下移':>4} {'原位':>4} {'掉出':>4} {'新入':>4} {'平均|Δ|':>8} "
    f"{'金标格':>5} {'金标平均Δ':>8}"
)


def _tail(row: CaseReading) -> str:
    """跑挂与降级各成一截，**不合并**：前者是「这格没数」，后者是「这格有数但尺子换了」。"""
    parts = []
    if row.error:
        parts.append(f"跑挂：{row.error}")
    if row.degraded:
        parts.append(f"降级：{'、'.join(row.degraded)}")
    return f"，{'，'.join(parts)}" if parts else ""


def _case_line(row: CaseReading) -> str:
    hits = len(set(row.expected) & set(row.recalled))
    rank = row.rank_of_first_hit
    cells = [_fmt(row.metric(name)) for name in METRIC_KEYS]
    return (
        f"- {row.case_id:<7} {row.k:>2} {len(row.recalled):>4} {row.dense_hits:>5} "
        f"{row.sparse_hits:>6} {row.fused_candidates:>4} {row.acl_dropped:>4} "
        f"{hits:>4} {('-' if rank is None else str(rank)):>4} "
        + " ".join(f"{cell:>8}" for cell in cells)
        + _tail(row)
    )


def _fmt(value: float | bool | None) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "1" if value else "0"
    return f"{value:.4f}".rstrip("0").rstrip(".") if value else "0"


def _label(pair: tuple[int, int], labels: Mapping[tuple[int, int], str]) -> str:
    """版本对的显示名：有名字用名字（文档 key），没名字就回坐标。

    名字后面**一定带两个库内坐标**：这对 `(document_id, version_id)` 里的第二个数是主键，
    不是 `version_no`。写成 `attendance#3` 会让人以为「第 3 版」，而那篇文档只有一版——
    看错一位就会去查一个不存在的版本。
    """
    name = labels.get(pair)
    return f"{name}@{pair[0]}/{pair[1]}" if name else f"doc{pair[0]}v{pair[1]}"
