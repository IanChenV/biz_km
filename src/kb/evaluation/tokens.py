"""估算 token 与上游真实 usage 的误差分布：纯计算，不连上游、不读配置。

`chunking/tokens.py` 的 `ESTIMATOR_V1` 是纯整数规则，CLAUDE.md 记的「中文真实约 0.6-0.9
token/字、本估算高估 1.2-1.6 倍」是**推算**而不是量出来的。本模块是量它的算式：给它
`(正文, 上游报的 usage)` 样本对，它给回比值分布与方向。

三个刻意的设计：

- **`estimated` 不是字段而是从正文现算**（`estimate_token_count`）。字段化就开出一个
  「把 `chunk.token_count` 抄进来当估算值」的口子，而那一列可能是**旧估算器版本**写的——
  量出来的倍数会被归给一套我们压根没跑过的规则，方向还可能反过来。要查「库里那列还准不准」
  是另一件事（对账 `ESTIMATOR_VERSION`），不该混进这把尺。
- **上游没给 usage 的样本进不了报告**（R9）。`collect` 把它们折进第二个返回值并写明第几条与
  原因；报告里因此不可能出现「按 0 算出的无穷大比值」或「按缺省 1 算出的完美一致」。
- **分位数取实际存在的样本值，不插值**。插值会造出一个任何一次真实调用都没产生过的数，
  而这份报告要说的是「样本里最坏的那一档是多少」。

方向（高估 / 低估）**由样本算出，不写死**：写死成「高估」就是把 CLAUDE.md 那句未证的推算
变成用例里的常量断言，此后无论量出什么都绿。这里唯一写死的是**符号约定**——
`ratio > 1` 是「我们估得比上游多」，即高估；把它比反就把高估报成低估（清单 10）。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from kb.services.chunking.tokens import estimate_token_count

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

__all__ = [
    "DIRECTION_TOLERANCE",
    "TOP_QUANTILE",
    "Direction",
    "TokenCalibration",
    "TokenSample",
    "calibrate",
    "collect",
]

#: 判「偏高 / 偏低 / 持平」的容差。取 5% 是因为它远小于本轮要量的区间（1.2-1.6 倍），
#: 又大于任何一次调用的抖动——用它而不是 0，是为了让「基本一致」成为一个能报出来的结论。
DIRECTION_TOLERANCE = 0.05

#: 分位点的档位。取 0.90 而不是 0.95：本轮的样本量预期是个位数到几十，
#: 0.95 在小样本上就是最大值本身，报两个数没有信息增量。
TOP_QUANTILE = 0.90


class Direction(StrEnum):
    """误差方向。`ratio = 估算 / 真实`，所以 `> 1` 是**高估**。"""

    OVERESTIMATE = "overestimate"
    UNDERESTIMATE = "underestimate"
    #: 两侧都越过了容差：这时候报单一方向会把混合内容说成一边倒。
    MIXED = "mixed"
    #: 全部落在容差内。本轮不预期出现这一格。
    MATCHED = "matched"


@dataclass(frozen=True)
class TokenSample:
    """一次真实调用的样本：正文在上手，上游报的 token 数是唯一的实测锚。"""

    text: str
    actual: int

    def __post_init__(self) -> None:
        if not isinstance(self.text, str) or not self.text.strip():
            raise ValueError("正文为空：没有正文就没有可比的估算值")
        # `bool` 是 `int` 子类：`actual=True` 会被当成「上游报了 1 个 token」
        if isinstance(self.actual, bool) or not isinstance(self.actual, int) or self.actual <= 0:
            raise ValueError(f"上游 usage 必须是正整数，收到 {self.actual!r}")

    @property
    def estimated(self) -> int:
        """现算的估算值。与 `chunk.token_count` 无关（见模块 docstring 第一条）。"""
        return estimate_token_count(self.text)

    @property
    def ratio(self) -> float:
        return self.estimated / self.actual


def collect(
    rows: Iterable[tuple[str, object]],
) -> tuple[tuple[TokenSample, ...], tuple[str, ...]]:
    """把 `(正文, 上游 usage)` 原始行分成「可用样本」与「不可用原因」。

    上游返回缺字段 / 非整数 / 0 / 负数一律进第二栏——**不猜、不补默认值**（R9）。
    原因串带**行号**：探针报告「有 3 条没用量到」而说不出是哪三条，等于没报告。
    """
    usable: list[TokenSample] = []
    unusable: list[str] = []
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, tuple) or len(row) != 2:
            unusable.append(f"第 {index} 条：不是 (正文, usage) 二元组（收到 {row!r}）")
            continue
        text, actual = row
        if not isinstance(text, str) or not text.strip():
            unusable.append(f"第 {index} 条：正文为空或非串")
            continue
        if actual is None:
            unusable.append(f"第 {index} 条：上游未返回 usage")
            continue
        if isinstance(actual, bool) or not isinstance(actual, int) or actual <= 0:
            unusable.append(f"第 {index} 条：usage 不是正整数（收到 {actual!r}）")
            continue
        usable.append(TokenSample(text, actual))
    return tuple(usable), tuple(unusable)


def _nearest_rank(ratios: Sequence[float], quantile: float) -> float:
    """升序比值里第 `quantile` 档的**实际样本值**（不插值）。"""
    if not ratios:
        raise ValueError("没有样本")
    position = math.ceil(quantile * len(ratios))
    # ceil 在 quantile=0 时给 0，而 -1 会静默取到最大值——那是个方向完全反了的读数
    index = max(position, 1) - 1
    return ratios[index]


@dataclass(frozen=True)
class TokenCalibration:
    """一次标定的读数。`samples` 与 `direction` 必须一起读：3 个样本的 1.4 倍不是结论。"""

    samples: int
    #: 升序的真实样本比值，人手可核。留原值而不只留统计量：⑥ 的报告要点名「哪几条最偏」。
    ratios: tuple[float, ...]
    mean_ratio: float
    median_ratio: float
    top_ratio: float
    overestimated: int
    underestimated: int
    within_tolerance: int
    direction: Direction

    def __post_init__(self) -> None:
        if self.samples <= 0:
            raise ValueError("样本数为 0")
        if self.samples != len(self.ratios):
            raise ValueError(f"样本数与比值条数不符：{self.samples} vs {len(self.ratios)}")
        if self.overestimated + self.underestimated + self.within_tolerance != self.samples:
            raise ValueError("三个方向计数没凑满样本数：有一格被漏掉了")
        if list(self.ratios) != sorted(self.ratios):
            raise ValueError("比值没有升序排列")

    @property
    def spread(self) -> tuple[float, float]:
        """最小到最大。小样本上这就是「量具目前有多粗」的唯一读数。"""
        return (self.ratios[0], self.ratios[-1])


def calibrate(samples: Sequence[TokenSample]) -> TokenCalibration:
    """算误差分布。**空样本抛**，不返回一个「均值 1.0 / 方向一致」的空报告。

    空集下的恒真读数是本轮最想要的假绿形状：探针一条 usage 都没拿到，报告却说「估算与
    上游一致」，比报错糟得多。
    """
    usable = tuple(samples)
    if not usable:
        raise ValueError("没有任何可用样本：不能报「一致」，只能报「没测出来」")
    ratios = tuple(sorted(sample.ratio for sample in usable))
    over = sum(1 for r in ratios if r > 1.0 + DIRECTION_TOLERANCE)
    under = sum(1 for r in ratios if r < 1.0 - DIRECTION_TOLERANCE)
    return TokenCalibration(
        samples=len(usable),
        ratios=ratios,
        mean_ratio=sum(ratios) / len(ratios),
        median_ratio=_nearest_rank(ratios, 0.5),
        top_ratio=_nearest_rank(ratios, TOP_QUANTILE),
        overestimated=over,
        underestimated=under,
        within_tolerance=len(ratios) - over - under,
        direction=_direction_of(over, under),
    )


def _direction_of(overestimated: int, underestimated: int) -> Direction:
    """方向由两侧计数决定，**不由任何一个字面量决定**（见模块 docstring 第三条）。"""
    if overestimated and underestimated:
        return Direction.MIXED
    if overestimated:
        return Direction.OVERESTIMATE
    if underestimated:
        return Direction.UNDERESTIMATE
    return Direction.MATCHED
