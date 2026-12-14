"""引用装配：第三道闸，判据是 MySQL 而不是索引返回的那一行。

为什么必须有这一层（实测口径见 CLAUDE.md 的 Milvus 一节）：把某行的 `is_active` 改成
`False` 后，用客户端默认一致性紧接着 `search`，服务端会**读回整行旧快照**（连 principals
都是撤销前的）。`Strong` 把那个窗口压掉，`search` 里的 `is_visible()` 再挡一道，但两道都
建立在「索引里那一行」之上——而索引按本仓库第一原则只是**可随时重建的派生物**。所以发给
生成层的每条引用都要在唯一真相源上过一遍，本模块就是那一道。

取数（四张表的批量查询、值对象、枚举列的 CAST 口径）在 `citations_rows.py`；本模块只做
判定与装配，不出现 `select`。

八个撤销点，每一个都是「索引说行、真源说不行」的形状。判定顺序不是随意的，按**由近及远**
（命中那一行 → 它的版本 → 它的文档 → 文档授权 → 正文身份 → 行自身可读性）排，先命中的先报，
因为运维拿到的是**第一个不成立的前提**：一行已经软删的文档，报「摘要脱钩」会把人引去重建
索引，而该修的是清理任务。

1. `MISSING`——真源里没有这行（删文档时 Milvus 没删干净），连「这是哪篇」都无从溯源。
2. `TENANT_MISMATCH`——`chunk.tenant_id` 与请求租户不符。租户隔离不能只靠召回表达式：
   索引里写错一行 `tenant_id` 就能跨租引用，而表达式是服务端执行的黑盒。
3. `CHUNK_INACTIVE`——撤销窗口的主要形态。
4. `VERSION_INACTIVE`——重建索引时旧版本翻 inactive 但不删行。版本行**缺失**也算这一类
   （外键本不允许，但 SQLite 默认不强制，宁可当作不生效也不要放行）。
5. `DOCUMENT_DELETED`——软删墓碑。
6. `ACL_REVOKED`——`document_acl` 已收回，或压根没有物化行。
7. `TEXT_DRIFT`——`text_sha256` 与真源正文算出的摘要脱钩，意味着排序用的向量算自另一份文本。
   **不**「取新正文继续用」：那等于把一份从未被评过分的正文塞进答案依据，且没人会知道。
8. `ROW_UNREADABLE`——行**在**，但某个引用要读的枚举列落在声明值之外（今天是 `chunk.kind`）。
   与 `MISSING` 分开是因为两者的处置对象根本不同：`MISSING` 要去查删除链路（哪一行都没了，
   没有行可修），`ROW_UNREADABLE` 要去查那一行的 `kind`（写路径放进过枚举外的值）。
   把后者报成前者等于把存在的行说成没有，分布看板会把排查方向钉死在清理任务上——同
   「产出了 `ImagePlaceholder` 的块不能再报 `empty_block_skipped`」是一条 doctrine。

五条容易被写错的口径：

- **正文取 MySQL 那份**（`Chunk.text`），不取索引带回的副本。摘要校验保证通过的行两边逐字节
  相同，所以「取哪一份」在可发出去的引用上是同一个答案。
- **`document_acl` 存两列（type + 裸 id），索引存拼好的串**，两侧必须走同一个 `principal_ref`
  再交给 `filters.is_visible` 判相交。各拼一份的后果不是报错而是「权限配了但永远看不见」——
  `department` 与 `dept` 之差在两份各自自洽的数据里看不出来。
- **`everyone:*` 是文档侧事实，不由查询者携带**。PUBLIC 档由 `effective_document_principals`
  写入 `everyone:*`；若判据是「查询者主体集合里也有 everyone:*」，那么「全员可见」就取决于上游
  有没有记得塞那条（`retrieval/principals.py` 会塞，但引用层不能依赖它）。租户边界另由
  `document_acl.tenant_id` 与 `chunk.tenant_id` 两处守住。
- **查询条数不随命中数增长**：最多四条（chunk / version / document / acl 各一次批量 `IN`），
  命中为空时**一条都不发**。逐条回查在检索路径上是延迟问题，且不会当场暴露。
- **枚举列在取数那侧就按原始串读**，本模块只判读、不碰 SQLAlchemy。理由（整实体加载在两种
  方言上是两种坏法——SQLite 抛 `LookupError`、MySQL 静默空串，规矩 11——且都比任何判定都早）
  与 CAST 的未实测边界都写在 `citations_rows.py` 的模块 docstring 里；这里只承担结论：
  `known_kind` 回 `None` 的行记 `ROW_UNREADABLE`，**不**降级成 `text` 引用。

`DocumentVersion.status` 不参与判定：`is_active` 才是对外可见开关，两者语义见
`db/models/content.py` 的列注释。同理，命中行自带的 `document_id / version_id / ordinal`
只用于**定位**，不参与判定——它们是索引快照，拿快照去否认真源会把「索引漂移」与
「正文漂移」混进同一个原因码。
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from kb.db.models.enums import PrincipalType
from kb.services.acl.principals import principal_ref
from kb.services.retrieval.citations_rows import (
    ChunkRow,
    active_version_ids,
    chunk_rows,
    known_kind,
    live_titles,
    materialized_principals,
)
from kb.services.retrieval.errors import RetrievalConfigError
from kb.vectorstore.filters import is_visible

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sqlalchemy.orm import Session

    from kb.services.retrieval.query import RetrievedChunk
    from kb.vectorstore.filters import ChunkVisibility

#: 文档侧的「全员可见」主体。走 acl 的拼接函数取，不在这里复制字面量，
#: 否则 `everyone` 改名会让两层各自保留一个旧前缀
_PUBLIC_REF = principal_ref(PrincipalType.EVERYONE)


class DropReason(StrEnum):
    """被丢的原因。

    运维要看的是**分布**而不是总数：清一色 `MISSING` 是清理任务坏了，清一色 `TEXT_DRIFT`
    是有人改了正文没重嵌，`ACL_REVOKED` 突发是撤销还没同步到索引，`ROW_UNREADABLE` 突发
    则是**写路径放进过枚举外的 `kind`**——那一档的处置是修数据与堵写入口，与清理任务无关，
    所以它不能与 `MISSING` 共用一个码（见模块 docstring 第八条）。
    """

    #: 真源里没有这行
    MISSING = "missing"
    TENANT_MISMATCH = "tenant_mismatch"
    CHUNK_INACTIVE = "chunk_inactive"
    VERSION_INACTIVE = "version_inactive"
    DOCUMENT_DELETED = "document_deleted"
    ACL_REVOKED = "acl_revoked"
    TEXT_DRIFT = "text_drift"
    #: 行在，但引用要读的枚举列落在声明值之外（今天只有 `chunk.kind`）。
    #: 值用 `row_unreadable` 而不是 `kind_unreadable`：将来 CAST 出来的脏列若是别的字段，
    #: 换掉的应该是判读点而不是码名——码名反复改会让历史看板上的曲线断档
    ROW_UNREADABLE = "row_unreadable"


def text_digest(text: str) -> str:
    """正文摘要，与 `ChunkDraft.text_sha256` 逐字节同口径：utf-8、不 strip、不规范化。

    本仓库的「行身份」只有那一个算法，但它在那边是依附在草案上的 property，这里没有草案
    可依附。复制三行而**不** import `ChunkDraft`：构造它要凑 ordinal / kind / node_indices
    才过得了校验，那会把分块的校验规则变成引用层的隐式前置条件。「两份口径迟早分叉」由
    `test_the_digest_helper_matches_the_chunking_layer` 钉住，而不是靠这段话保证。

    判据必须是「逐字节摘要」而不是「strip 后比较」：分块侧的 `content_sha256` 才做规范化，
    这里若跟着 strip，索引里的 `text_sha256` 就永远对不上，表现是每条引用都被判成
    `TEXT_DRIFT`——查得到、引不了。
    """
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Citation:
    """一条可以进答案依据的引用。

    身份列（`chunk_id / document_id / version_id / ordinal`）与展示列（`title / heading /
    section_path / page_*`）一次取齐，下游拼引用角标与「跳到第几页」都不该再发第二次查询。
    `kind` 存字符串而不是枚举成员：引用会被序列化进响应与日志，枚举对象的 `str()` 在不同
    Python 版本上不是稳定契约。
    """

    chunk_id: int
    document_id: int
    version_id: int
    ordinal: int
    title: str
    text: str
    kind: str
    text_sha256: str
    heading: str | None = None
    section_path: str | None = None
    page_start: int | None = None
    page_end: int | None = None


@dataclass(frozen=True)
class Dropped:
    """被丢掉的命中。

    带 `document_id` 是因为不同原因的修复动作不同：`ACL_REVOKED` 要跑权限重算，
    `TEXT_DRIFT` 要重建该版本的向量，`ROW_UNREADABLE` 要修那一行的 `kind`。
    口径是：**`MISSING` 恒为 `None`**（真源里没有行，可查的是删除链路而不是某一行），
    其余原因一律带值——包括 `ROW_UNREADABLE`，它要的正是「去修哪一行的哪个字段」。
    """

    chunk_id: int
    reason: DropReason
    document_id: int | None = None

    def as_event(self) -> Mapping[str, object]:
        """`citation_drop` 事件的投影。三个标量，逐条发（定案 8）。

        `document_id` 为 `None` 只有一种合法成因——`reason is MISSING`（真源里没有那行）。
        这里不校验该组合：类 docstring 已把口径写死，而产出方是 `load_citations` 自己，
        加一道构造期断言只是把同一个判断在两侧各写一遍。事件里两列并排着，
        「MISSING 之外的原因带空 document_id」在采集侧一眼可见。
        """
        return {
            "chunk_id": self.chunk_id,
            "reason": self.reason.value,
            "document_id": self.document_id,
        }


@dataclass(frozen=True)
class CitationOutcome:
    """kept 与 dropped **分开计数**，不合成一个「成功数」。

    与 `ChunkPlan.summary()` 的 `by_kind / not_storable / notes` 分栏同理：混成一个数就分不清
    「取舍待定」与「已知必然失败」。一条引用都没装配成功，可能是索引空、可能是全被撤销、
    可能是摘要整批脱钩——三件事的处置人不一样。
    """

    citations: tuple[Citation, ...] = ()
    dropped: tuple[Dropped, ...] = ()


def load_citations(
    session: Session,
    *,
    tenant_id: int,
    chunks: Sequence[RetrievedChunk],
    visibility: ChunkVisibility,
) -> CitationOutcome:
    """把排序后的命中换成可引用的事实，按**输入顺序**返回。

    `visibility` 是召回时用的那份约束，原样传进来：判定复用 `filters.is_visible`，这里不重写
    集合相交。顺序跟着输入而不是 `IN` 的返回序（那是主键序），因为输入序就是答案序——
    生成层按 [1][2][3] 给引用编号。
    """
    if tenant_id <= 0:
        raise RetrievalConfigError(
            f"tenant_id 必须为正整数，收到 {tenant_id}", detail={"tenant_id": tenant_id}
        )
    if visibility.tenant_id != tenant_id:
        # 表达式按 A 租筛、回查按 B 租判，产出的是「A 租合法但没人授权过」的引用
        raise RetrievalConfigError(
            "召回表达式与引用回查用了不同租户",
            detail={"visibility_tenant_id": visibility.tenant_id, "tenant_id": tenant_id},
        )

    # 同一 chunk_id 只装配一次：上游 fuse 已按主键去重，这里再挡一次是为「调用方把两路候选
    # 直接拼起来」的形状。dict 按插入序迭代，所以去重后仍是输入顺序，与进程哈希序无关。
    ordered: dict[int, RetrievedChunk] = {}
    for chunk in chunks:
        ordered.setdefault(chunk.chunk_id, chunk)
    if not ordered:
        # 空命中不发 SQL：检索路径上「没有候选」是常态（新库、冷查询），
        # 而为它打四条空 `IN` 会让引用层的成本随 QPS 线性涨
        return CitationOutcome()

    rows = chunk_rows(session, tuple(ordered))
    mine = tuple(row for row in rows.values() if row.tenant_id == tenant_id)
    document_ids = tuple(sorted({row.document_id for row in mine}))
    version_ids = tuple(sorted({row.version_id for row in mine}))

    return _resolve_each(
        tuple(ordered.values()),
        rows=rows,
        tenant_id=tenant_id,
        active_versions=active_version_ids(session, version_ids),
        titles=live_titles(session, document_ids),
        principals=materialized_principals(session, document_ids=document_ids, tenant_id=tenant_id),
        visibility=visibility,
    )


def _resolve_each(
    hits: tuple[RetrievedChunk, ...],
    *,
    rows: dict[int, ChunkRow],
    tenant_id: int,
    active_versions: frozenset[int],
    titles: dict[int, str],
    principals: dict[int, tuple[str, ...]],
    visibility: ChunkVisibility,
) -> CitationOutcome:
    """按输入序逐条判定。四张批量结果都是 dict/frozenset 查表，不再触库。"""
    citations: list[Citation] = []
    dropped: list[Dropped] = []
    for hit in hits:
        verdict = _resolve(
            hit,
            row=rows.get(hit.chunk_id),
            tenant_id=tenant_id,
            active_versions=active_versions,
            titles=titles,
            principals=principals,
            visibility=visibility,
        )
        if isinstance(verdict, Citation):
            citations.append(verdict)
        else:
            dropped.append(verdict)
    return CitationOutcome(citations=tuple(citations), dropped=tuple(dropped))


def _resolve(
    hit: RetrievedChunk,
    *,
    row: ChunkRow | None,
    tenant_id: int,
    active_versions: frozenset[int],
    titles: dict[int, str],
    principals: dict[int, tuple[str, ...]],
    visibility: ChunkVisibility,
) -> Citation | Dropped:
    """八个撤销点按由近及远排，返回**第一个**不成立的前提。"""
    if row is None:
        # 没有行就没有 document_id 可给，这正是 MISSING 与其余原因的分界
        return Dropped(chunk_id=hit.chunk_id, reason=DropReason.MISSING)

    # 跨租行不参与后续判定，但原因码要说清是「租错了」而不是「没了」：
    # 前者指向索引写脏（要查的是同步任务），后者指向清理漏了（要查的是删除任务）
    if row.tenant_id != tenant_id:
        return _drop(hit, row, DropReason.TENANT_MISMATCH)
    if not row.is_active:
        return _drop(hit, row, DropReason.CHUNK_INACTIVE)
    if row.version_id not in active_versions:
        return _drop(hit, row, DropReason.VERSION_INACTIVE)

    title = titles.get(row.document_id)
    if title is None:
        return _drop(hit, row, DropReason.DOCUMENT_DELETED)
    if not _grants_access(principals.get(row.document_id, ()), visibility):
        return _drop(hit, row, DropReason.ACL_REVOKED)
    if text_digest(row.text) != hit.text_sha256:
        return _drop(hit, row, DropReason.TEXT_DRIFT)
    # 排在最后：只有「除行自身可读性外全部成立」时这一条才是唯一的故障原因，
    # 否则报出去的那个码会把真问题盖住（一行已软删的块没必要先讨论它的 kind）
    kind = known_kind(row.kind)
    if kind is None:
        return _drop(hit, row, DropReason.ROW_UNREADABLE)

    return Citation(
        chunk_id=row.id,
        document_id=row.document_id,
        version_id=row.version_id,
        ordinal=row.ordinal,
        title=title,
        text=row.text,
        # 由 `known_kind` 归一化过：与 `ChunkKind` 成员 value 逐字相同，且保证不是枚举外的脏值
        kind=kind,
        text_sha256=row.text_sha256,
        heading=row.heading,
        section_path=row.section_path,
        page_start=row.page_start,
        page_end=row.page_end,
    )


def _drop(hit: RetrievedChunk, row: ChunkRow, reason: DropReason) -> Dropped:
    return Dropped(chunk_id=hit.chunk_id, reason=reason, document_id=row.document_id)


def _grants_access(refs: tuple[str, ...], visibility: ChunkVisibility) -> bool:
    """文档是否对这次查询开放。两问任一成立即可。"""
    if _PUBLIC_REF in refs:
        # 文档自我声明全员可见，与查询者携带的主体无关（见模块 docstring 第三条）
        return True
    # 复用召回侧同一个判定函数：这里换成手写集合相交就会长出第二套「可见」的定义
    return is_visible(refs, visibility)


__all__ = [
    "Citation",
    "CitationOutcome",
    "DropReason",
    "Dropped",
    "load_citations",
    "text_digest",
]
