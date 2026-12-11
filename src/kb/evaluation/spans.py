"""跨块断裂的**结构**判定：只看 `parent_id` / `ordinal` / 正文，不看模型怎么说。

为什么要结构判定（定案 13）：断裂的判据若写成「答案文本读起来不完整」，一次模型嘴上圆过去
就能把「库里真的断着」记成 PASS。这里两条判据都只吃块的结构坐标与字面正文：

1. **证据洞**：金标准期望证据集里，同一个 `parent_id` 下的 `ordinal` 不连号。洞再分两种，
   分开报而不合并——`absent_from_rows` 非空才是**结构洞**（库里就没有那一格），
   否则只是**标注稀疏**（那一格存在，只是不算证据），后者不该被读成断裂。
2. **要点被切开**：某条答案要点没有任何一块自己装得下，而它的前半是某块的结尾、后半是
   **紧邻下一序号**同 `parent_id` 块的开头。这才是 overlap 可能修得好的那一类。

`overlap_would_help` **只数第 2 类**：overlap 是在相邻块之间重叠若干 token，它修不了
「中间那一格根本不存在」。把两类合成一个计数，就是替「该不该加 overlap」预设了结论。

第三态 `UNLOCATED`（要点在库里连一半都找不到）**两边都不算**：它指向要点或语料写错了，
是装配侧的 bug，不是链路断裂。折进任何一侧都会让「语料写错」与「检索断了」在指标上同形。

本模块不 import ORM：吃的是 `SpanRow`（四列的只读投影），谁来读库是调用方的事。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from itertools import pairwise
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Sequence

__all__ = [
    "Gap",
    "KeyPointPlacement",
    "PlacementState",
    "SpanRow",
    "SpanVerdict",
    "evidence_gaps",
    "place_key_points",
    "span_verdict",
]


class PlacementState(StrEnum):
    """一条答案要点在块序列里的落点。三态，缺一态就会把 bug 读成结论。"""

    #: 有至少一块自己就装得下整条要点。
    WHOLE = "whole"
    #: 要点被切在两块之间，且**两块都不含完整句**。overlap 可能修得好这一类。
    SPLIT = "split"
    #: 全库找不到这条要点的任何一半。指向要点或语料写错，不是断裂。
    UNLOCATED = "unlocated"


def _require_positive_int(value: object, name: str) -> int:
    """正整数闸。`bool` 单独挡：它是 `int` 子类，`parent_id=True` 会静默变成 1。"""
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} 必须是正整数，收到 {value!r}")
    return value


@dataclass(frozen=True)
class SpanRow:
    """一条块的结构坐标 + 正文。四列正好是 `chunk` 表里断裂判定要用的那几列。"""

    chunk_id: int
    parent_id: int | None
    ordinal: int
    text: str

    def __post_init__(self) -> None:
        _require_positive_int(self.chunk_id, "chunk_id")
        if self.parent_id is not None:
            _require_positive_int(self.parent_id, "parent_id")
        # ordinal 从 0 起稠密（分块层的口径），所以这里允许 0 但不允许负数
        if isinstance(self.ordinal, bool) or not isinstance(self.ordinal, int) or self.ordinal < 0:
            raise ValueError(f"ordinal 必须是非负整数，收到 {self.ordinal!r}")
        if not isinstance(self.text, str) or not self.text.strip():
            # 空正文的块在分块层就不该存在：走到这里说明读库读漏了列，
            # 而它的症状是「要点找不到」——会被误读成语料问题
            raise ValueError(f"chunk_id={self.chunk_id} 的正文为空")


@dataclass(frozen=True)
class Gap:
    """证据集里的一处不连号。`missing` 是缺的序号，`absent_from_rows` 是其中库里也没有的。"""

    parent_id: int | None
    after_ordinal: int
    before_ordinal: int
    missing: tuple[int, ...]
    absent_from_rows: tuple[int, ...]

    @property
    def is_structural(self) -> bool:
        """库里真的少了那一格才算结构洞；只是没标进证据集不算。"""
        return bool(self.absent_from_rows)


@dataclass(frozen=True)
class KeyPointPlacement:
    """一条要点的落点。`chunk_ids` 的含义随 `state` 变：WHOLE 是全部装得下它的块，
    SPLIT 是 `(左, 右)`，UNLOCATED 恒空。"""

    key_point: str
    state: PlacementState
    chunk_ids: tuple[int, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.key_point, str) or not self.key_point.strip():
            raise ValueError("key_point 不能为空")
        if not isinstance(self.state, PlacementState):
            raise ValueError(f"state 必须是 PlacementState，收到 {self.state!r}")
        if self.state is PlacementState.WHOLE and not self.chunk_ids:
            raise ValueError(f"{self.key_point!r}：WHOLE 必须给出装得下它的块")
        if self.state is PlacementState.SPLIT and (
            len(self.chunk_ids) != 2 or self.chunk_ids[0] == self.chunk_ids[1]
        ):
            raise ValueError(f"{self.key_point!r}：SPLIT 必须是两个不同的块")
        if self.state is PlacementState.UNLOCATED and self.chunk_ids:
            raise ValueError(f"{self.key_point!r}：UNLOCATED 不该带块 id")


def _groups(rows: Sequence[SpanRow]) -> tuple[tuple[SpanRow, ...], ...]:
    """按 `parent_id` 分组，组内按 `ordinal` 升序。

    跨组永不比较：`ordinal` 只在组内有「相邻」的含义，而「跨 parent 同序」正是清单 8 要挡的
    误报形状（两个不同父块各有一个 ordinal=3，它们不是彼此的邻居）。
    分组用 dict 保序（Python 3.7+ 的插入序是语言保证），但**产出按 parent_id 排序**：
    `None` 排在最前，其余按数值——让同一份输入在任何进程里得到同一个表序。
    """
    grouped: dict[int | None, list[SpanRow]] = {}
    for row in rows:
        grouped.setdefault(row.parent_id, []).append(row)
    ordered = sorted(grouped, key=lambda key: (-1, 0) if key is None else (0, key))
    return tuple(tuple(sorted(grouped[key], key=lambda row: row.ordinal)) for key in ordered)


def _require_known_ids(rows: Sequence[SpanRow], wanted: Iterable[int], name: str) -> None:
    known = {row.chunk_id for row in rows}
    unknown = sorted(set(wanted) - known)
    if unknown:
        # 指向装配侧：证据集引用了不存在的块，通常是 resolver 或清库残留
        raise ValueError(f"{name} 引用了不存在的 chunk_id：{unknown}")


def evidence_gaps(rows: Sequence[SpanRow], evidence: Collection[int]) -> tuple[Gap, ...]:
    """证据集里的不连号，按组、按序号升序产出。

    `evidence` 重复项折成集合（同一块被引两次不产生两个洞），但**空证据集抛**：
    空集下「没有洞」是个恒真结论，而它是本轮最想要的假绿。
    """
    if not evidence:
        raise ValueError("证据集为空：没有证据就谈不上断裂")
    _require_known_ids(rows, evidence, "证据集")
    wanted = set(evidence)
    gaps: list[Gap] = []
    for group in _groups(rows):
        picked = [row for row in group if row.chunk_id in wanted]
        present = {row.ordinal for row in group}
        for left, right in pairwise(picked):
            if right.ordinal - left.ordinal <= 1:
                continue
            missing = tuple(range(left.ordinal + 1, right.ordinal))
            gaps.append(
                Gap(
                    parent_id=left.parent_id,
                    after_ordinal=left.ordinal,
                    before_ordinal=right.ordinal,
                    missing=missing,
                    absent_from_rows=tuple(o for o in missing if o not in present),
                )
            )
    return tuple(gaps)


def _split_cut(left_text: str, right_text: str, needle: str) -> int | None:
    """needle 能否被切成「左块的结尾 + 右块的开头」。返回切点，切不开返回 None。

    从最小切点起扫，所以同一对块上只会有一个答案（确定性，不依赖扫描方向的运气）。
    两端都要真贴边：`endswith` / `startswith` 而不是 `in`——用 `in` 会把「要点的前半出现在
    左块中间某处」也算成断裂，而那种形状其实是 WHOLE 的退化，overlap 修不修都一样。
    """
    for cut in range(1, len(needle)):
        if left_text.endswith(needle[:cut]) and right_text.startswith(needle[cut:]):
            return cut
    return None


def place_key_points(
    rows: Sequence[SpanRow], key_points: Collection[str]
) -> tuple[KeyPointPlacement, ...]:
    """逐条判要点的落点。次序 = 入参去重后的首见序（⑤ 的金标表按它对齐）。

    空要点集抛，理由与 `evidence_gaps` 同一条：空集下「全部 WHOLE」是恒真的。
    """
    if not key_points:
        raise ValueError("答案要点为空：没有要点就谈不上落点")
    unique: list[str] = []
    for point in key_points:
        if not isinstance(point, str) or not point.strip():
            raise ValueError(f"答案要点必须是非空串，收到 {point!r}")
        if point not in unique:
            unique.append(point)

    groups = _groups(rows)
    placements: list[KeyPointPlacement] = []
    for point in unique:
        whole = tuple(row.chunk_id for row in rows if point in row.text)
        if whole:
            placements.append(KeyPointPlacement(point, PlacementState.WHOLE, whole))
            continue
        split = _first_split(groups, point)
        if split is not None:
            placements.append(KeyPointPlacement(point, PlacementState.SPLIT, split))
        else:
            placements.append(KeyPointPlacement(point, PlacementState.UNLOCATED))
    return tuple(placements)


def _first_split(groups: Sequence[Sequence[SpanRow]], point: str) -> tuple[int, int] | None:
    """在同组、序号紧邻的两块之间找第一个能把要点接起来的地方。"""
    for group in groups:
        for left, right in pairwise(group):
            if right.ordinal != left.ordinal + 1:
                continue
            if _split_cut(left.text, right.text, point) is not None:
                return (left.chunk_id, right.chunk_id)
    return None


@dataclass(frozen=True)
class SpanVerdict:
    """一次断裂判定的全部读数。计数分三格，混成一格就分不清该修哪一侧。"""

    rows_examined: int
    gaps: tuple[Gap, ...]
    placements: tuple[KeyPointPlacement, ...]

    @property
    def structural_gaps(self) -> tuple[Gap, ...]:
        return tuple(gap for gap in self.gaps if gap.is_structural)

    @property
    def sparse_gaps(self) -> tuple[Gap, ...]:
        """缺的那一格库里其实有：标注稀疏，不是断裂。留出来是为了让人看见它被排除了。"""
        return tuple(gap for gap in self.gaps if not gap.is_structural)

    @property
    def overlap_would_help(self) -> int:
        """**只数 SPLIT**。overlap 修不了结构洞，把它算进来就是替结论预设方向。"""
        return sum(1 for item in self.placements if item.state is PlacementState.SPLIT)

    @property
    def unlocated(self) -> tuple[KeyPointPlacement, ...]:
        return tuple(item for item in self.placements if item.state is PlacementState.UNLOCATED)

    @property
    def has_breakage(self) -> bool:
        """结构洞或要点被切开才算断裂。UNLOCATED 不算——那是语料/要点写错了。"""
        return bool(self.structural_gaps) or self.overlap_would_help > 0


def span_verdict(
    rows: Sequence[SpanRow], evidence: Collection[int], key_points: Collection[str]
) -> SpanVerdict:
    """一次判定的入口：三个读数一起出，避免调用方只取其中一个就把另两个丢了。"""
    if not rows:
        raise ValueError("没有任何块：读库读空了，不能报「无断裂」")
    ids = [row.chunk_id for row in rows]
    if len(set(ids)) != len(ids):
        duplicated = sorted({i for i in ids if ids.count(i) > 1})
        raise ValueError(f"chunk_id 出现两次：{duplicated}")
    return SpanVerdict(
        rows_examined=len(rows),
        gaps=evidence_gaps(rows, evidence),
        placements=place_key_points(rows, key_points),
    )
