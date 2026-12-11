"""检索质量的纯函数内核：五个判据 + 从分数到名次的折算 + 两份排序的差。

**为什么元素类型是不透明的可哈希键**：本模块有三类读者——④ 的扫参、⑤ 的金标、将来 P6
的看板回归。让它们各自 import 检索层的结果类型，就会把 `RetrievedChunk` 的两个可选身份列
（`document_id / version_id` 是 `int | None`）拖进判据里，于是「说不清是谁的一条命中」在
评测侧有了第二种处理方式：**当成没命中**。少一条候选与召回没命中在数字上是同一件事，而
只有前者是真故障。所以粒度由调用方定：可以传 `chunk_id`（块级），也可以传
`(document_id, version_id)` 对（版本级），两者都是可哈希的。

**为什么期望集为空要抛而不是返回 1.0**：`recall = |命中| / |期望|`，空分母要么炸、要么被
顺手写成 1.0——而 1.0 是「我没期望任何东西，所以永远全召回」，正是评测最想要的假绿形状
（用例清单 7 / 12 的两道闸：`dataset` 在构造期挡，这里在计算期再挡一遍，因为这两个入口
今天不是同一个调用方）。**五个判据无一例外**都走 `_window`，包括 `precision_at_k`——它的
分母是返回条数、看起来与期望集无关，但「空期望下的 precision」同样是一个恒真的数。

**为什么并列名次只出现在 `ranking_from_scores`**：`rank_movement` 收到的是**已排好的序列**，
序列本身不存在并列；并列产生于「从分数折算成名次」那一步。所以破并列的规则写在那一个函数
上，取向与 `retrieval/fuse.py` 的「并列按 chunk_id 升序」一致——**两处各写一套的话**，同一个
候选集在融合层与评测层会得出两个名次，而差异只体现在金标数字上，是最难归因的那一类。

**为什么 nDCG 的理想侧只看已经返回的槽位**（这是一次**选择**，不是唯一解）：sklearn 一系
的口径是 `IDCG` 按 `min(|相关|, k)` 折算，与「实际返回了几条」无关。在本仓的小语料上那会让
nDCG 恒被「库里本来就没那么多块」压着，读起来像排序坏了。这里选「按返回槽位折 IDCG」，
于是本指标只回答一句话：**交回来的这批里，相关的排前面了没有**。短返回的代价由
`recall_at_k` 承担（它不分母看返回数）。两种口径不可混用——把 ⑤ 的金标数字与任何外部
实现的数对比之前，先确认它是哪一种。

**`precision_at_k` 的分母是「看过的条数」而不是 `k`**：同上，一次只返回 3 条的检索，其精度
不该因为候选池小而被记成 3/10。空返回是 0.0 而不是 0/0——「什么都没交」在精度上没有
资格得满分。
"""

from __future__ import annotations

import math
from collections.abc import Collection, Hashable, Sequence
from dataclasses import dataclass

__all__ = [
    "RankMovement",
    "RankShift",
    "hit_at_k",
    "ndcg_at_k",
    "precision_at_k",
    "rank_movement",
    "ranking_from_scores",
    "recall_at_k",
    "reciprocal_rank",
]

# 名次元素在每个签名上以 PEP 695 的类型参数 `Key` 表达，**绑 `Hashable` 而不是 `int`**。
# 理由见模块 docstring：版本级判据的元素是元组。写成模块级 `TypeVar` 会被 ruff 的 UP047
# 判成旧语法（本仓 target 是 py313），而类型参数绑在函数上恰好也说清了「每调用一次定一次元素
# 类型」——两份排序的元素类型不同在这里应当是 `rank_movement` 的一次调用，不是一个全局约束。


def _require_k(k: int) -> int:
    """`k` 必须是正整数。

    `bool` 单独挡（它是 `int` 子类）：`recall_at_k(..., k=True)` 会被静默读成「只看第一名」，
    而写它的人想说的几乎肯定是「忘了传」。与 `acl/principals.py` 挡 `bool` 同一条理由。
    """
    if isinstance(k, bool) or not isinstance(k, int):
        raise ValueError(f"k 必须是正整数，收到 {type(k).__name__}")
    if k <= 0:
        raise ValueError(f"k 必须是正整数，收到 {k}")
    return k


def _require_relevant[Key: Hashable](relevant: Collection[Key]) -> frozenset[Key]:
    """期望集折成 `frozenset` 并挡空。

    折算是必需的而不是省事：传 `list` 时同一个期望项写两遍会让分母变 2、分子最多变 1，
    recall 因此**永远达不到 100%**，而它看起来是「语料里那一格没召回」。
    """
    wanted = frozenset(relevant)
    if not wanted:
        raise ValueError("期望集为空：recall 的分母就是它，空期望会让任何结果都得满分")
    return wanted


def _first_seen[Key: Hashable](ranked: Sequence[Key]) -> tuple[Key, ...]:
    """按首见保序去重。

    必须去重：`vectorstore` 侧的 `insert` 对重复主键**不去重**（CLAUDE.md 记的 Milvus 陷阱，
    所以写入用 `upsert`），一次形状不对的索引读取能回同一条两次。不去重的话，一条重复命中
    会挤掉一个真名额（压低 recall），并把 nDCG 的同一份增益算两遍（抬高它）——**两个方向
    同时错**，而这在数字上看不出是被谁污染的。
    """
    seen: set[Key] = set()
    distinct: list[Key] = []
    for item in ranked:
        if item in seen:
            continue
        seen.add(item)
        distinct.append(item)
    return tuple(distinct)


def _window[Key: Hashable](
    ranked: Sequence[Key],
    relevant: Collection[Key],
    k: int,
) -> tuple[tuple[Key, ...], frozenset[Key]]:
    """三个判据共用的前置：校验 `k` 与非空期望，取前 k 个**去重后**的名次。"""
    return _first_seen(ranked[: _require_k(k)]), _require_relevant(relevant)


def _hits[Key: Hashable](top: Sequence[Key], wanted: frozenset[Key]) -> int:
    return sum(1 for item in top if item in wanted)


def _discount(position: int) -> float:
    """第 `position`（1 基）名的折扣。第一名增益不衰减。"""
    return 1.0 / math.log2(position + 1)


def recall_at_k[Key: Hashable](ranked: Sequence[Key], relevant: Collection[Key], k: int) -> float:
    """前 k 个名次覆盖了多少比例的期望项（0..1）。

    分子按**去重后的命中数**算，所以一个版本召回十条块与召回一条块在这里同分——这正是
    版本级判据想要的读法：「该找到的那篇找到了没有」。要区分二者看 `precision_at_k`。
    """
    top, wanted = _window(ranked, relevant, k)
    return _hits(top, wanted) / len(wanted)


def precision_at_k[Key: Hashable](
    ranked: Sequence[Key], relevant: Collection[Key], k: int
) -> float:
    """看过的这些里有多少是期望项。空返回是 0.0（见模块 docstring 末段）。"""
    top, wanted = _window(ranked, relevant, k)
    if not top:
        return 0.0
    return _hits(top, wanted) / len(top)


def hit_at_k[Key: Hashable](ranked: Sequence[Key], relevant: Collection[Key], k: int) -> bool:
    """前 k 里有没有任何一条期望项。小语料上最常读的一格：命中与未命中，没有中间态。"""
    top, wanted = _window(ranked, relevant, k)
    return any(item in wanted for item in top)


def reciprocal_rank[Key: Hashable](
    ranked: Sequence[Key], relevant: Collection[Key], k: int
) -> float:
    """第一条期望项的名次倒数；前 k 里没有则 0.0。

    **只看第一条**是有意的：本仓一次问答只装配前几条来源，第二条以后对答案质量的贡献
    由 ⑦ 的 judge 判，不由名次判。MRR 的均值留给调用方（这里是逐题的数，金标钉的就是
    逐题的数——折成均值会看不出是哪一题坏了）。
    """
    top, wanted = _window(ranked, relevant, k)
    for position, item in enumerate(top, start=1):
        if item in wanted:
            return 1.0 / position
    return 0.0


def ndcg_at_k[Key: Hashable](ranked: Sequence[Key], relevant: Collection[Key], k: int) -> float:
    """二值增益的归一化折损累积增益。

    增益只取 0/1（期望集没有分级），所以 DCG 是「命中的那几个位置的折扣之和」；理想侧
    假定这些命中**紧贴在最前面**，槽位数取 `min(返回条数, 期望条数)`——口径的选择与后果
    写在模块 docstring。取值范围因此是 (0, 1]，且**满分要求相关的排在最前**，不只是排进 k。
    """
    top, wanted = _window(ranked, relevant, k)
    slots = min(len(top), len(wanted))
    if slots <= 0:
        # 什么都没返回：没有次序可评。返回 0.0 而不是 1.0——空/空的除法在这里必须选边，
        # 而「一条都没交」得满分是唯一比报错更坏的选法。
        return 0.0
    dcg = sum(_discount(pos) for pos, item in enumerate(top, start=1) if item in wanted)
    idcg = sum(_discount(pos) for pos in range(1, slots + 1))
    return dcg / idcg


def ranking_from_scores(scores: Sequence[tuple[int, float]]) -> tuple[int, ...]:
    """`(chunk_id, score)` → 确定名次。分值降序，**并列按 chunk_id 升序**。

    三条判据都在**触网之前**挡，不放行到排序那一步：

    - 重复 `chunk_id` 直接抛。它是「索引给了同一行两个分数」的形状，按首见折进去会让
      两份排序里出现一个不存在的名次，而 `rank_movement` 随后把它读成一次位移。
    - 非有限分值抛。`NaN` 参与比较时**所有比较都是假**，排序结果取决于实现的比较顺序，
      于是金标数字会随进程漂移（`test_chunking_engine.py` 的跨进程哈希序那条同一族）。
    - `bool` 当 id 用抛。`chunk_id=True` 说的是「有人把标志位传进了 id 位」，与 `k=True`
      同一条理由。

    取 `(-score, chunk_id)` 而不是两次稳定排序：元组比较一次说清「分值优先、并列才看 id」，
    而两次 `sort` 的写法里「哪一次是主键」只活在注释上。
    """
    seen: set[int] = set()
    pairs: list[tuple[float, int]] = []
    for chunk_id, score in scores:
        if isinstance(chunk_id, bool) or not isinstance(chunk_id, int):
            raise ValueError(f"chunk_id 必须是整数，收到 {type(chunk_id).__name__}")
        if chunk_id in seen:
            raise ValueError(f"chunk_id {chunk_id} 在分数表里出现两次，无法折成名次")
        if isinstance(score, bool) or not isinstance(score, (int, float)):
            raise ValueError(f"score 必须是数字，收到 {type(score).__name__}")
        value = float(score)
        if not math.isfinite(value):
            raise ValueError(f"chunk_id {chunk_id} 的分值不是有限数，排序结果将不可复现")
        seen.add(chunk_id)
        pairs.append((value, chunk_id))
    pairs.sort(key=lambda item: (-item[0], item[1]))
    return tuple(chunk_id for _value, chunk_id in pairs)


def _require_ranks[Key: Hashable](ranked: Sequence[Key], side: str) -> tuple[Key, ...]:
    """`rank_movement` 的入参必须已是无并列的名次序列。"""
    distinct = _first_seen(ranked)
    if len(distinct) != len(ranked):
        raise ValueError(f"{side} 侧的排序里有重复元素，名次无从定义")
    return distinct


@dataclass(frozen=True, slots=True)
class RankShift[Key: Hashable]:
    """一个元素在两份排序之间的位置变化（名次 1 基）。"""

    key: Key
    before: int
    after: int

    @property
    def delta(self) -> int:
        """`before - after`，因此**正数 = 上移**。

        方向写在这里而不是让每个读的人自己推：把它读反，「rerank 明显把相关的顶上来了」
        与「rerank 把它们压下去了」是两个都能自圆其说的结论，而金标里只有一个数。
        """
        return self.before - self.after


@dataclass(frozen=True, slots=True)
class RankMovement[Key: Hashable]:
    """两份排序的差。`shifts` 只含两侧都出现的元素，缺席是另一种事实。

    `only_in_*` 两栏必须分开放：一条候选从第 2 名**掉出**结果集，不是一次位移，而是
    一次消失——把它折成 `after = 无穷大` 之类的哨兵值会让 `mean_abs_delta` 变成一个
    没有量纲的数。掉出与进入由这三条计数分别说话。
    """

    shifts: tuple[RankShift[Key], ...]
    only_in_before: tuple[Key, ...]
    only_in_after: tuple[Key, ...]

    @property
    def promoted(self) -> int:
        return sum(1 for shift in self.shifts if shift.delta > 0)

    @property
    def demoted(self) -> int:
        return sum(1 for shift in self.shifts if shift.delta < 0)

    @property
    def unmoved(self) -> int:
        return sum(1 for shift in self.shifts if shift.delta == 0)

    @property
    def mean_abs_delta(self) -> float:
        """共同元素的平均位移。**没有共同元素时是 0.0**。

        0.0 在这里是「无从比较」而不是「完全一致」，所以它与 `shifts == ()` 一起读才有
        意义——金标表把两者分开钉（⑤），否则一份两侧毫无交集的排序会被记成「名次没动」。
        """
        if not self.shifts:
            return 0.0
        return sum(abs(shift.delta) for shift in self.shifts) / len(self.shifts)


def rank_movement[Key: Hashable](
    before: Sequence[Key],
    after: Sequence[Key],
) -> RankMovement[Key]:
    """对比两份排序（例如融合序 vs 重排序、`rrf_k=40` vs `rrf_k=80`）。

    输出次序是**硬编码的确定性要求**：`shifts` 按 before 侧名次升序，两个 `only_in_*` 按各自
    侧的名次升序。不这样定的话，`set` 的迭代序会进入元组次序，而金标钉的是**整个序列**，
    于是同一个语料在两台机器上能产出两个都对但不同的字面值。

    两侧都必须无重复（`_require_ranks`），理由见那里。
    """
    left = _require_ranks(before, "before")
    right = _require_ranks(after, "after")
    right_ranks = {key: position for position, key in enumerate(right, start=1)}
    left_keys = frozenset(left)

    shifts = tuple(
        RankShift(key=key, before=position, after=right_ranks[key])
        for position, key in enumerate(left, start=1)
        if key in right_ranks
    )
    return RankMovement(
        shifts=shifts,
        only_in_before=tuple(key for key in left if key not in right_ranks),
        only_in_after=tuple(key for key in right if key not in left_keys),
    )
