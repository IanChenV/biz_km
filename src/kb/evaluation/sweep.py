"""RRF 常数扫参：直接吃 `fuse(rrf_k=)` 的关键字参数，**不改线上默认**。

三条必须先读的边界：

- **离线模式量不到 `hnsw_ef_search`**。ef 改变的是索引**返回什么**，不是融合**怎么算**；
  喂进一串注入好的候选序列去扫 ef，得到的必然是一列同分——那会被读成「ef 不敏感」，
  而事实是我们没测。因此本模块把「在这次跑里从头到尾没改变任何读数的轴」算成
  `unobservable_axes` **交回调用方**，而不是让它在表里冒充一个结论。要真量 ef，
  `provide` 换成会带 ef 一起发 RPC 的驱动（⑤/⑧ 的 Lite 侧）。
- **结论不自动抬常数**（定案 11）。`RRF_K` / `CANDIDATE_WIDTH` / `HNSW_EF_SEARCH` 与
  `RetrievalConfig` 的默认值在本轮一字未改；这张表交人裁决，改数的人回到 `config.py` 动手。
- **超 `max_cells` 打印被丢弃的格数**。一份「看起来跑完了」的敏感性表少了后半截而没人知道，
  比直接报错更坏。旗标在返回值里（`dropped_cells`），也在 stdout 里，两处都会红。

轴序是**写死的** `(rrf_k, candidate_width, hnsw_ef_search, top_k)`，最外层在前；
网格不排序、不去重（重复值在构造期就拒），所以表序可复现且截断切掉的是**最后**那几轴。
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import product
from typing import TYPE_CHECKING

from kb.evaluation.metrics import hit_at_k, ndcg_at_k, precision_at_k, recall_at_k, reciprocal_rank
from kb.services.retrieval.config import (
    CANDIDATE_WIDTH,
    DEFAULT_RERANK_TOP_N,
    HNSW_EF_SEARCH,
    RRF_K,
)
from kb.services.retrieval.errors import RetrievalConfigError
from kb.services.retrieval.fuse import fuse

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Hashable, Sequence

    from kb.services.retrieval.query import RetrievedChunk

__all__ = [
    "AXIS_ORDER",
    "MAX_GRID_CELLS",
    "SweepCell",
    "SweepGrid",
    "SweepResult",
    "SweepRow",
    "announce_dropped",
    "evaluate_cell",
    "offline_provider",
    "sweep",
    "unobservable_axes",
]

#: 单次扫参最多跑多少格。上限不是上游的数，而是「一张人还能看完的表」与「一次 Lite 全量重查
#: 的耗时」两者的折中；触到它就打印丢弃数，不静默。
MAX_GRID_CELLS = 256

#: 轴的固定次序，也是 `SweepGrid` 的字段次序。写成常量是为了截断语义可陈述：
#: 切掉的是**这个序列的尾部**，不是「随机几格」。
AXIS_ORDER: tuple[str, ...] = ("rrf_k", "candidate_width", "hnsw_ef_search", "top_k")


def _require_axis(values: object, name: str) -> tuple[int, ...]:
    """轴必须是非空、无重复、全正整数的序列。

    挡 `bool`（它是 `int` 子类，`top_k=(True,)` 会静默变成「只看第一名」）；挡重复
    （两个相同取值造出两格完全一样的读数，把表撑宽而不增加任何信息）；
    挡裸串（`"60"` 会被逐字符读成两轴）。
    """
    if isinstance(values, (str, bytes)) or not isinstance(values, (tuple, list)):
        raise ValueError(f"{name} 必须是整数序列，收到 {values!r}")
    folded: list[int] = []
    for value in values:
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ValueError(f"{name} 的每一格都必须是正整数，收到 {value!r}")
        if value in folded:
            raise ValueError(f"{name} 有重复取值 {value}：重复格只会把表撑宽")
        folded.append(value)
    if not folded:
        raise ValueError(f"{name} 不能为空")
    return tuple(folded)


@dataclass(frozen=True)
class SweepGrid:
    """四轴的取值集合。默认是「线上那一格 + 它的邻居」，不是全网格探索。"""

    rrf_k: tuple[int, ...] = (RRF_K,)
    candidate_width: tuple[int, ...] = (CANDIDATE_WIDTH,)
    hnsw_ef_search: tuple[int, ...] = (HNSW_EF_SEARCH,)
    top_k: tuple[int, ...] = (DEFAULT_RERANK_TOP_N,)
    max_cells: int = MAX_GRID_CELLS

    def __post_init__(self) -> None:
        for name in AXIS_ORDER:
            object.__setattr__(self, name, _require_axis(getattr(self, name), name))
        if isinstance(self.max_cells, bool) or not isinstance(self.max_cells, int):
            raise ValueError(f"max_cells 必须是整数，收到 {self.max_cells!r}")
        if self.max_cells <= 0:
            raise ValueError(f"max_cells 必须是正整数，收到 {self.max_cells}")

    def all_cells(self) -> tuple[SweepCell, ...]:
        """全网格，按 `AXIS_ORDER` 的轴序展开（`rrf_k` 最外层）。

        不排序、不去重：重复值在构造期已拒，所以这里的次序就是 `product` 的字典序，
        跨进程可复现，且截断切掉的一定是这个序列的**尾部**。
        """
        return tuple(
            SweepCell(rrf_k=a, candidate_width=b, hnsw_ef_search=c, top_k=d)
            for a, b, c, d in product(*(getattr(self, name) for name in AXIS_ORDER))
        )

    @property
    def cell_count(self) -> int:
        return len(self.all_cells())

    def cells(self) -> tuple[tuple[SweepCell, ...], int]:
        """（参与扫参的格, 被截掉的格数）。截掉的永远是尾部，所以表前段一定含最小的 `rrf_k`。"""
        made = self.all_cells()
        return made[: self.max_cells], max(len(made) - self.max_cells, 0)


@dataclass(frozen=True)
class SweepCell:
    """一格配置。`hnsw_ef_search` 在离线模式下只是标签（见模块 docstring 第一条）。"""

    rrf_k: int
    candidate_width: int
    hnsw_ef_search: int
    top_k: int

    def __post_init__(self) -> None:
        for name in AXIS_ORDER:
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                # 抛融合层自己的异常类型：`fuse` 对 `rrf_k <= 0` 报的就是它，
                # 评测侧提前挡与上游挡必须是同一个错，否则驱动换成真索引时形状会变
                raise RetrievalConfigError(f"{name} 必须是正整数，收到 {value!r}")


@dataclass(frozen=True)
class SweepRow:
    """一格的读数。三个计数与指标同格，防止把「这一格的候选池就这么大」读成「常数不敏感」。

    `dense_seen / sparse_seen` 是**真正进了融合**的条数（离线驱动下就是 `candidate_width`
    切完的前缀长度），不是索引回了多少条——两者要分开看是 ⑥ 的窄读截断纪律的同一件事。
    """

    cell: SweepCell
    dense_seen: int
    sparse_seen: int
    returned: int
    recall: float
    precision: float
    hit: bool
    reciprocal_rank: float
    ndcg: float

    def signature(self) -> tuple[object, ...]:
        """该格的全部可比较读数。判「这一轴到底改变过什么」用它，不用指标子集。"""
        return (
            self.dense_seen,
            self.sparse_seen,
            self.returned,
            self.recall,
            self.precision,
            self.hit,
            self.reciprocal_rank,
            self.ndcg,
        )


def _chunk_id(chunk: RetrievedChunk) -> int:
    return chunk.chunk_id


def offline_provider(
    dense: Sequence[RetrievedChunk], sparse: Sequence[RetrievedChunk]
) -> Callable[[SweepCell], tuple[Sequence[RetrievedChunk], Sequence[RetrievedChunk]]]:
    """离线驱动：按 `candidate_width` 对两路各切前缀。

    入参必须是**索引给回来的原序**（各路已按各自方向排好），本函数不重排——
    重排一次就等于用我们的排序假设替换了上游的排序事实。
    """

    def provide(cell: SweepCell) -> tuple[Sequence[RetrievedChunk], Sequence[RetrievedChunk]]:
        return dense[: cell.candidate_width], sparse[: cell.candidate_width]

    return provide


def evaluate_cell(
    cell: SweepCell,
    dense: Sequence[RetrievedChunk],
    sparse: Sequence[RetrievedChunk],
    expected: Collection[Hashable],
    *,
    key_of: Callable[[RetrievedChunk], Hashable] = _chunk_id,
) -> SweepRow:
    """一格算一遍：融合 → 取前 `top_k` → 五个指标。空期望抛（同 `metrics` 的口径）。"""
    if not expected:
        raise ValueError("期望集为空：空期望下 recall 恒 100%，这张表没有一格可信")
    fused = fuse(dense, sparse, rrf_k=cell.rrf_k)
    window = fused[: cell.top_k]
    keys = tuple(key_of(chunk) for chunk in window)
    return SweepRow(
        cell=cell,
        dense_seen=len(dense),
        sparse_seen=len(sparse),
        returned=len(window),
        recall=recall_at_k(keys, expected, cell.top_k),
        precision=precision_at_k(keys, expected, cell.top_k),
        hit=hit_at_k(keys, expected, cell.top_k),
        reciprocal_rank=reciprocal_rank(keys, expected, cell.top_k),
        ndcg=ndcg_at_k(keys, expected, cell.top_k),
    )


@dataclass(frozen=True)
class SweepResult:
    """一张敏感性表。`grid_cells == len(rows) + dropped_cells` 由构造期钉住。"""

    grid_cells: int
    rows: tuple[SweepRow, ...]
    dropped_cells: int
    #: 在这次跑里从头到尾没改变任何读数的轴。**不是**「该轴不重要」，是「这次没量到」。
    unobservable_axes: tuple[str, ...]

    def __post_init__(self) -> None:
        if self.grid_cells != len(self.rows) + self.dropped_cells:
            raise ValueError(
                f"网格格数与行数加丢弃数不符：{self.grid_cells} != "
                f"{len(self.rows)} + {self.dropped_cells}"
            )
        if self.dropped_cells and not self.rows:
            raise ValueError("丢弃了格却一行没跑：上限比一格都小，那是配置错")


def announce_dropped(dropped: int, limit: int) -> None:
    """默认的丢弃播报。走 `print` 而不是 logging：这是**报告输出**，不是运行日志。

    没有「关掉它」的开关——`on_drop` 是有默认值的必填位置语义，要静音得自己显式传一个
    空函数进去，那在 diff 里是一次可见的动作。⑥ 的 CLI 会把它换成写进 VERDICT 段落的 sink。
    """
    print(
        f"[evaluation.sweep] 网格超过上限 {limit}，丢弃了尾部 {dropped} 格——"
        "下面这张表不完整，要全量就抬 max_cells 或收窄轴值"
    )


def unobservable_axes(
    rows: Sequence[SweepRow], axes: Sequence[str] = AXIS_ORDER
) -> tuple[str, ...]:
    """挑出「换了取值、读数一点没变」的轴。

    只看**这次真跑过**的格：某轴在表里只有一个取值时它没被量过，**不记进这一栏**
    （记进去等于把「没扫」说成「不敏感」，正是本轮要避免的那次替换）。
    """
    blind: list[str] = []
    for index, axis in enumerate(axes):
        others = [i for i in range(len(axes)) if i != index]
        groups: dict[tuple[object, ...], list[tuple[object, tuple[object, ...]]]] = {}
        for row in rows:
            key = tuple(getattr(row.cell, axes[i]) for i in others)
            groups.setdefault(key, []).append((getattr(row.cell, axis), row.signature()))
        exercised = [pair for pair in groups.values() if len({value for value, _ in pair}) > 1]
        if exercised and all(len({signature for _, signature in pair}) == 1 for pair in exercised):
            blind.append(axis)
    return tuple(blind)


def sweep(
    grid: SweepGrid,
    provide: Callable[[SweepCell], tuple[Sequence[RetrievedChunk], Sequence[RetrievedChunk]]],
    expected: Collection[Hashable],
    *,
    key_of: Callable[[RetrievedChunk], Hashable] = _chunk_id,
    on_drop: Callable[[int, int], None] = announce_dropped,
    report_unobservable: bool = True,
) -> SweepResult:
    """跑一张表。`provide(cell)` 是唯一的注入缝：离线切窗或真发 RPC 的驱动都从这一进出。"""
    cells, dropped = grid.cells()
    readings: list[SweepRow] = []
    for cell in cells:
        dense, sparse = provide(cell)
        readings.append(evaluate_cell(cell, dense, sparse, expected, key_of=key_of))
    rows = tuple(readings)
    if dropped:
        on_drop(dropped, grid.max_cells)
    return SweepResult(
        grid_cells=grid.cell_count,
        rows=rows,
        dropped_cells=dropped,
        unobservable_axes=unobservable_axes(rows) if report_unobservable else (),
    )
