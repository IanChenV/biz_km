"""索引 ≠ 真相源的对账内核：三态裁决 + 可枚举漂移清单。纯函数，不碰任何客户端。

**为什么需要它**（`services/indexing/acl_sync.py` 口径 6）：索引没有事务，作业永久失败时
那份残留**不会自愈**，而此前本仓没有任何「索引主体集 ≠ MySQL」的量具——于是那句「重试兜住了」
永远只是一句推理。这个内核就是把它变成可证伪的东西。

**为什么是纯函数**：两侧读数由调用方递进来（MySQL 半边
`services/indexing/inventory.py:read_document_chunk_truth`，索引半边
`vectorstore/client.py:read_indexed_acl_principal_states`），所以四类漂移能逐一手点，
不需要起容器，也不需要在评测层出现 `Session` 或 Milvus 客户端（定案 2 的层界）。
CLI 只是把这两条读路接上并把异常翻成 `complete=False`。

**为什么必须有第三态**：只有 `OK / DRIFT` 的话，「什么都没读到」会落进 `OK`——而
「什么都没读到」正是这条链最坏的形状（读路径被截断、集合不存在、权限读不到）。三态是
定案 5 的落点：**读不全永远不是 OK。**

比较口径是 `(acl_version, principals, is_active)` 三元组（定案 4）+ 主键集。只比版本列的
对账在「历史版本行 `is_active` 未翻」这一支上永远干净，而那一支是
`tests/test_mainline_lite.py` 第 3 条用例真立过的鬼。反过来只比集合也比不得：
`acl_version` 是主体集的**内容指纹**，等值成立就说明数组也该等价——两列一起读，才能发现
「版本记上了而数组没写对」这类自相矛盾的索引行（`acl_sync.py` 口径 3 说的就是它）。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

    from kb.services.acl.index_state import AclIndexState
    from kb.services.indexing.inventory import ChunkTruth
    from kb.vectorstore.client import IndexedAclPrincipalState

__all__ = [
    "Drift",
    "DriftKind",
    "IndexSide",
    "ReconcileReport",
    "TruthSide",
    "Verdict",
    "reconcile_document",
]


class DriftKind(StrEnum):
    """四类漂移。分开计数而不是折成一个「不一致」，因为**该修的东西各不相同**：
    `stale_acl` 补排一次 ACL_RECOMPUTE，`stale_visibility` 查的是 EMBED 的放行结算，
    两类差集要查的是删除通路（`delete_by_document` / `vectorize` 的 stale 批）。
    """

    #: 版本或主体数组落后于真相源算出的指纹。撤销滞留就是这一类。
    STALE_ACL = "stale_acl"
    #: 索引里有这行，`chunk` 表里没有。孤儿向量：能召回，但引用回查必然摘掉它。
    GHOST_ROW = "ghost_row"
    #: 真相源说这行已放行（`is_active=True`），索引里却没有。用户视角等于文档凭空消失。
    MISSING_ROW = "missing_row"
    #: 两侧的 `is_active` 不符。索引可见而真相源停用 = 越权残留，反方向是「该在的召不回」。
    STALE_VISIBILITY = "stale_visibility"


class Verdict(StrEnum):
    """三态。`INCONCLUSIVE` 不是「大概没问题」，是「这一篇这次没证成任何事」。"""

    OK = "ok"
    DRIFT = "drift"
    INCONCLUSIVE = "inconclusive"


@dataclass(frozen=True, slots=True)
class TruthSide:
    """MySQL 那一侧的证据。

    `acl` 为 `None` 表示「读不到物化主体集」。**不在这里细分两种成因**：
    「没物化过」与「权限被清空」在 `read_acl_index_state` 里同形（它的第 4 条），而处置相同
    （都该排一次 ACL_RECOMPUTE），细分要多查 `document` 与 `acl_grant` 两张表换来一句
    运维不会照着做的话。读路径抛异常（409 / 连接失败）与「表里真的空」也一并归到这里——
    对**比较**来说它们给不出目标指纹，是同一件事；对**报告**来说区别由 `reasons` 带。
    """

    acl: AclIndexState | None = None
    chunks: tuple[ChunkTruth, ...] = ()
    complete: bool = True


@dataclass(frozen=True, slots=True)
class IndexSide:
    """索引那一侧的证据。`complete=False` 覆盖两种读不全：撞上分页上限、读取本身报错。"""

    rows: tuple[IndexedAclPrincipalState, ...] = ()
    complete: bool = True


@dataclass(frozen=True, slots=True)
class Drift:
    """一条漂移。

    `summary` 给人看，只带**坐标与差多少**：version / ordinal / 两侧的版本数 / 集合差的条数。
    不带主体串本身——`user:42` 不是正文也不是凭据，但它是权限面数据，而报告的目的是
    「指出哪一行该重刷」，那个目的用坐标就达成了。列表全文更不进：一篇顶到
    `PRINCIPAL_MAX_CAPACITY` 的文档会把一份运维粘贴件变成一张人员清单。
    """

    kind: DriftKind
    chunk_id: int
    summary: str


@dataclass(frozen=True, slots=True)
class ReconcileReport:
    """一篇文档的对账结论。

    `truth_rows` / `index_rows` 是**读到的行数**，不是「参与比较的行数」：读被截断时它们仍然
    是那个（撞上限的）数，报告因此能自己说清「我是拿着多少证据下这个结论的」。
    """

    verdict: Verdict
    drifts: tuple[Drift, ...]
    reasons: tuple[str, ...] = ()
    truth_rows: int = 0
    index_rows: int = 0

    def __post_init__(self) -> None:
        """三条不变式：把「结论与证据自相矛盾」的形状在构造期挡掉。

        它们是**结论的**口径，不是实现的副产物——`reconcile_document` 就算被改坏，
        一份「OK 却带着漂移」的报告也造不出来，也就不会被下游读成「探针说没问题」。
        """
        if not isinstance(self.verdict, Verdict):
            raise ValueError(f"verdict 必须是 Verdict，收到 {self.verdict!r}")
        for drift in self.drifts:
            if not isinstance(drift, Drift) or not isinstance(drift.kind, DriftKind):
                raise ValueError(f"漂移项形状不合法：{drift!r}")
        if self.verdict is Verdict.OK and (self.drifts or self.reasons):
            raise ValueError("OK 不该带漂移或存疑理由")
        if self.verdict is Verdict.DRIFT and not self.drifts:
            raise ValueError("DRIFT 必须至少有一条漂移")
        if self.verdict is Verdict.INCONCLUSIVE and not self.reasons:
            raise ValueError("INCONCLUSIVE 必须说清是哪一面没证到")

    def count_of(self, kind: DriftKind) -> int:
        """某一类漂移的条数。用方法而不是一个 dict 字段：dict 是可变的，报告应当是值对象。"""
        return sum(1 for drift in self.drifts if drift.kind is kind)


def reconcile_document(truth: TruthSide, index: IndexSide) -> ReconcileReport:
    """比对两侧的读数。规则表见下面的编号，每条都挡一种「看起来成功」的形状。

    1. **哪一侧没读全，就抑制「对面那一侧」的差集类**：`ghost_row`（索引有、真相源没有）要求
       真相源读全，`missing_row`（真相源有、索引没有）要求索引读全。它们的存在本身就要求
       「另一侧是完整的」：真相源只读到一半时，索引里那一行很可能只是没被读到的那一半，
       报成孤儿是把漏读洗成了结论。字段级比较不受影响——两侧都在手里的那一行，证据是齐的。
    2. **读不到主体集 → 抑制权限轴**（`stale_acl` / `missing_row`）。不知道目标指纹就谈不上
       「落后」。可见性轴与孤儿轴仍照判（它们不需要主体集）。
    3. **两侧皆空 → 存疑，绝不 OK**（定案 5）。空集上「没有差异」是恒真命题。
       索引零行本身**不**自动存疑：第 4、7 两条会把「该在的行数是 0」判出来，那种情况下
       零行是被证明的一致，不是没查到。
    4. **`missing_row` 只认已放行的行**（`is_active=True`）。前缀复用协议下 `write_chunks` 先写
       MySQL、EMBED 才把索引与可见性一起翻上去，所以「MySQL 有块、索引没行、块未放行」是
       合法的中间态。把它报成漂移会让探针在新文档上天天红，而天天红的探针等于没有探针。
    5. **principals 按原样比集合，并核一次重复项**。不做 strip/去重再比：索引读路径刻意保留
       原值（`_indexed_acl_principal_state`），因为「库里真有一批未规范化的行」正是要找的
       东西——那些行对按规范化串过滤的查询**召不回**，且不报错。数组里出现重复项同样说明
       有人绕过 `normalize_principals` 写过这一列。
    6. **`DRIFT` 优先于 `INCONCLUSIVE`**：确凿证据不因「还有另一面没核到」而隐身。
       两个方向的读数仍然并列交出去（`reasons` 照写），所以这条不会把存疑说成没问题。
    7. **主体集为空 → 期望的索引状态就是「该文档零行」，因此不判 `missing_row`**。
       `acl_sync` 口径 5 与 emptied 分支：空主体集不写空数组，正确处置是 `delete_by_document`
       整篇摘行，而 MySQL 那一侧的 `chunk.is_active` 没有任何一步去翻它。于是「收权成功的终态」
       恰好长成第 4 条想躲的那个形状——按 `missing_row` 报出去，就是把一次成功的撤销说成
       「索引掉了行」，把人指向重灌向量而不是查授权。反方向的残留（摘行没跑成）不在这里漏：
       那批行仍在两侧交集里，带着撤销前的旧集合与旧版本，由权限轴逐行报 `stale_acl`。
    """
    truth_chunks = tuple(truth.chunks)
    index_rows = tuple(index.rows)
    _require_unique((chunk.chunk_id for chunk in truth_chunks), "chunk 表")
    _require_unique((row.chunk_id for row in index_rows), "索引回包")

    reasons: list[str] = []
    drifts: list[Drift] = []

    if not truth.complete:
        reasons.append("真相源一侧没读全（截断或读取报错）：差集类漂移不可判")
    if not index.complete:
        reasons.append("索引一侧没读全（撞上分页上限或读取报错）：差集类漂移不可判")
    if truth.acl is None:
        reasons.append(
            "读不到物化主体集（未物化与主体集被清空同形）：应排一次 ACL_RECOMPUTE，本次不判权限轴"
        )
    # 「该在索引里的行数」是一个**判定**而不是假设：读不到主体集时它未知，主体集为空时为 0
    # （规则 7），否则是已放行的那些行（规则 4）。缺了这个数，索引零行就分不清
    # 「一致」与「压根没查到」——而这两者该报的状态相反
    expected_rows: int | None
    if truth.acl is None:
        expected_rows = None
    elif not truth.acl.principals:
        expected_rows = 0
    else:
        expected_rows = sum(1 for chunk in truth_chunks if chunk.is_active)

    truth_by_id = {chunk.chunk_id: chunk for chunk in truth_chunks}
    index_by_id = {row.chunk_id: row for row in index_rows}

    for chunk_id in sorted(set(truth_by_id) & set(index_by_id)):
        drifts.extend(
            _field_drifts(
                truth_chunk=truth_by_id[chunk_id],
                indexed=index_by_id[chunk_id],
                acl=truth.acl,
            )
        )

    if truth.complete:
        for chunk_id in sorted(set(index_by_id) - set(truth_by_id)):
            indexed = index_by_id[chunk_id]
            drifts.append(
                Drift(
                    DriftKind.GHOST_ROW,
                    chunk_id,
                    f"索引有该行但 chunk 表没有（acl_version={indexed.acl_version}，"
                    f"principals {len(indexed.principals)} 条，"
                    f"is_active={_word(indexed.is_active)}）",
                )
            )

    if index.complete and expected_rows:
        for chunk in sorted(truth_chunks, key=lambda item: item.chunk_id):
            if not chunk.is_active or chunk.chunk_id in index_by_id:
                continue
            drifts.append(
                Drift(
                    DriftKind.MISSING_ROW,
                    chunk.chunk_id,
                    f"真相源已放行（version={chunk.version_id} ordinal={chunk.ordinal}）"
                    "而索引里没有该行：这一篇对用户召不回",
                )
            )

    if not truth_chunks and not index_rows:
        # 分块层不会产出一篇零块的文档（空正文在解析期就被拒），所以真相源零块只可能是
        # 「还没切过」或「被摘干净」。两侧同时为空在这里**不是**一致，是一条没证成的比较
        reasons.append("两侧都没有行：一致与否都证不出来")

    return ReconcileReport(
        verdict=Verdict.DRIFT if drifts else (Verdict.INCONCLUSIVE if reasons else Verdict.OK),
        drifts=tuple(drifts),
        reasons=tuple(reasons),
        truth_rows=len(truth_chunks),
        index_rows=len(index_rows),
    )


def _field_drifts(
    *,
    truth_chunk: ChunkTruth,
    indexed: IndexedAclPrincipalState,
    acl: AclIndexState | None,
) -> tuple[Drift, ...]:
    """两侧都有这一行时的逐项比较。一行可以同时带两类漂移，都报出来——它们是两件事。"""
    found: list[Drift] = []
    located = f"version={truth_chunk.version_id} ordinal={truth_chunk.ordinal}"

    if acl is not None:
        expected = tuple(acl.principals)
        actual = tuple(indexed.principals)
        missing_refs = sorted(set(expected) - set(actual))
        extra_refs = sorted(set(actual) - set(expected))
        duplicated = len(actual) != len(set(actual))
        if indexed.acl_version != acl.acl_version or missing_refs or extra_refs or duplicated:
            reasons: list[str] = []
            if indexed.acl_version != acl.acl_version:
                reasons.append(f"版本 索引={indexed.acl_version} 期望={acl.acl_version}")
            if missing_refs:
                reasons.append(f"索引少 {len(missing_refs)} 条主体")
            if extra_refs:
                reasons.append(f"索引多 {len(extra_refs)} 条主体（撤销未落）")
            if duplicated:
                reasons.append("数组含重复项（未走过写侧规范化）")
            found.append(
                Drift(
                    DriftKind.STALE_ACL,
                    indexed.chunk_id,
                    f"{located}：" + "；".join(reasons),
                )
            )

    if truth_chunk.is_active is not indexed.is_active:
        direction = "索引可见而真相源已停用" if indexed.is_active else "真相源已放行而索引仍不可见"
        found.append(
            Drift(
                DriftKind.STALE_VISIBILITY,
                indexed.chunk_id,
                f"{located}：is_active 索引={_word(indexed.is_active)} "
                f"真相源={_word(truth_chunk.is_active)}（{direction}）",
            )
        )
    return tuple(found)


def _require_unique(ids: Iterable[int], side: str) -> None:
    """重复主键是调用方的形状 bug，不是数据结论：两侧读路径各自拦过一遍，走到这里说明
    有人在中间自己拼了读数。报 ValueError（与 `spans.py` 同一分界），不静默去重——
    去重会让「同一行被数两遍」在行数统计里说假话。
    """
    seen: set[int] = set()
    duplicates: set[int] = set()
    for value in ids:
        if value in seen:
            duplicates.add(value)
        seen.add(value)
    if duplicates:
        raise ValueError(f"{side} 的 chunk_id 出现重复：{sorted(duplicates)}")


def _word(value: bool) -> str:
    return "true" if value else "false"
