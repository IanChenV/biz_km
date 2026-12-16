"""`chunk` 表 → Embedding → 索引 → 版本就绪。P3-2 第二轮的编排。

签名里允许出现 `Session` 与模型类——这一层与 `chunks.py` 同属「ORM 之前最后一站」。
但**只读不提交**：事务边界仍属于调用方（worker 要把「写索引」与「记 job 进度」放进同一个
unit of work），本模块一次 `commit` 都不开。

九条会静默出错的口径，逐条都是读码/实测逼出来的：

1. **守卫全部排在第一次 RPC 之前**（含 `ensure_collection`）。半版写进索引、MySQL 一条没动
   的现场比直接失败难收拾得多——下一次跑会把那半版当成完整的一版来对账。409 一类
   （版本不存在 / `document_acl` 未物化 / 正文超宽）因此**不产生任何索引副作用**。
2. **`embedder.spec` 与 target 必须对账**。写进索引的 `embedding_model` 说的是一个模型、
   `dense` 却是另一个模型算的，这种行不报错，只会让召回静默变差（CLAUDE.md「模型接入」：
   全系统只有一套向量口径）。对账点只能在这里：`spec` 是调用方的期望，`embedder.spec`
   是被调方的自述，两个值只有编排层同时拿得到。
3. **复用判定只读索引**（`read_indexed_rows`），**不读 `chunk.embedding_model`**——
   `chunks.py:_refresh_kept` 对复用行也重写那一列，它记的是「该用哪个模型」，不是
   「索引里那批向量是谁算的」。换模型时只有索引那一侧说真话。
4. **`acl_version` 也从索引读回**。只看正文摘要会漏掉「正文没变但权限变了」那一类行：
   它的向量仍可复用，于是索引里的主体集停在撤销前的值上不报错。命中行若版本落后，
   principals 与 acl_version **同批**重写（分两次写会让索引在中间那段窗口里自相矛盾，
   下一轮又读成「版本没动」）。
5. **正文按 UTF-8 字节预检，且在算向量之前**。索引那侧是 `VARCHAR(16384)` 的字节口径，
   一块 17KB 的正文若等到 `prepared_row` 才发现，前面已经烧完整版的 embedding。
6. **算一批写一批**（`is_active=False`），整版齐了才 `activate_chunks`。中途失败时索引里
   最多留下一批**召不回**的行，重跑覆盖它们；反过来「先全部放行再补写」会让检索在
   半版上出结果。`plan_vector_sync` 因此**不看 `is_active`**——可见性是翻列结算的事，
   拿它当重嵌依据等于每次中断都重烧整版。
7. **先删 stale、再重写主体、最后翻可见性**：可见性放行必须是最后一次索引写。反序的话，
   一次失败的删除会留下一批可见的孤儿行，而它们看起来完全正常。
8. **结算不信任 rowcount，靠回读**。本条原先把理由写成「MySQL(pymysql) 报**改变**行数、
   SQLite 报**匹配**行数，所以上线第一次重放会报结算没落上」——**那个重放场景于
   2026-12-16 步 C' 被现量否证**：生产通路经 SQLAlchemy，它的 MySQL dialect 连接期硬 OR 进
   `CLIENT.FOUND_ROWS`，两侧报的都是匹配数，那一次重放在本仓通路上报 1（机制与完整理由的
   canonical 在 `CLAUDE.md` 规矩 12 与 `rules/indexing.md`「结算不信任 rowcount」那一格）。
   处置不变、理由收拢成一句：**计数不回答「本轮做了多少事」**，而且同一台库换一根管子
   （裸 `pymysql` / mysql 命令行）就换一个数，运维在排障现场对不上账。所以
   `synchronize_session=False` 的 bulk UPDATE 之后必须重新读一次判定。
9. **主体集以索引写入那一刻为准，不以作业开始那一刻为准。** 烧 embedding 要数秒到数分钟，
   这期间 ACL_RECOMPUTE 可以整篇跑完（MySQL 与索引都写成 B），而 EMBED 手里还是 A：不重读的
   收尾会把整行按 A 覆盖回去，且**指纹自洽**（A 的集合配 A 的版本），于是没有任何东西会再
   触发重写——撤销永久滞留。所以放行前重读一次 `document_acl`，版本变了就整版按新集重写
   （只 partial update，不重算向量），并**跳过** `_refresh_acl`（它刷的是 A 口径，是这一批的
   子集；先写 A 再写 B 只是多发一批 RPC）。重读**必须带 `for_update`**：MySQL 默认
   REPEATABLE READ 下，本事务第一次读就把视图钉死了，不加锁的重读必然回到作业开始那份集合，
   于是这条守卫在生产里永不触发（SQLite 上那把锁是 no-op，本机证不了「不加锁就看不见」，
   见 `index_state` 口径 5）。重读发现主体集已被清空 → 409，排在 `activate_chunks` 之前，
   整版不放行。那一支会在索引里留下一批 `is_active=False` 的行：召不回，而 emptied 分支按
   **文档**摘行，下一次 ACL_RECOMPUTE 会把它们清掉。自愈，但别当成「没有副作用」。

`DocumentVersion.is_active` **不碰**：「向量算完了」与「这一版对外生效」是两件事，
后者是发布语义。`chunk.embedding_model` 同样不改——理由见第 3 条。

本轮**不做**的：`document_acl` 的物化（生产者已交付，见 `services/acl/materialize.py`，
由 ACL_RECOMPUTE 作业调用；本模块只读它的产出，读不到就 409）、按 partition 分流、以及
embedding 降级链（换模型等于换语义空间，见 `llm/embeddings.py` 第 4 条）。
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import String, cast, select, update
from sqlalchemy.orm import Session

from ...core.errors import ValidationError
from ...db.models import Chunk, Document, DocumentVersion
from ...db.models.common import require_naive_utc
from ...db.models.enums import VersionStatus
from ...llm.breaker import CircuitBreaker
from ...llm.embeddings import BatchReport, Embedder, EmbeddingSpec, batch_of, embed_batch
from ...llm.policy import RetryPolicy
from ...services.acl.index_state import AclIndexState, read_acl_index_state
from ...vectorstore import client as vc
from ...vectorstore import schema as vs
from .acl_sync import rewrite_principals_in_batches
from .errors import ChunkNotIndexableError, VectorWriteStateError
from .target import VectorWriteTarget

if TYPE_CHECKING:
    from pymilvus import MilvusClient

__all__ = [
    "ChunkSource",
    "VectorSyncPlan",
    "VectorWriteResult",
    "plan_vector_sync",
    "vectorize_version",
]


@dataclass(frozen=True, slots=True)
class ChunkSource:
    """一行分块里与**向量**有关的部分。

    刻意不带 `kind` / `section_path` / 页码：它们既不进索引行（索引 schema 没这几列），
    也不进复用判定。带进来只会让「哪些事实参与对账」这件事在类型上含混。
    """

    chunk_id: int
    ordinal: int
    text: str
    text_sha256: str


@dataclass(frozen=True, slots=True)
class VectorSyncPlan:
    """`plan_vector_sync` 的裁决。四个集合互不重叠，升序。

    `reused_ordinals` / `to_embed_ordinals` 分开是硬要求：前者是「这几行不必再算」，
    烧钱账目要能报出来。`acl_refresh_ordinals` 只从 reused 里出——to_embed 那几行整行重写，
    主体集本来就带着，再单独重写一遍是白写。
    """

    reused_ordinals: tuple[int, ...]
    to_embed_ordinals: tuple[int, ...]
    stale_chunk_ids: tuple[int, ...]
    acl_refresh_ordinals: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class VectorWriteResult:
    """一次作业的账目。集合一律升序 tuple（与 `ChunkWriteResult` 同一口径）。"""

    version_id: int
    embedded_ordinals: tuple[int, ...]
    reused_ordinals: tuple[int, ...]
    acl_refreshed_ordinals: tuple[int, ...]
    #: 本轮结算覆盖的分块数，即库里该版本**现在**有几行。调用方要拿它跟排队那一刻的快照
    #: 对账（`workers/hop_embed.py`），所以它必须是返回值里的一个字段，不能靠
    #: `len(embedded) + len(reused)` 反推——那个等式今天由 `plan_vector_sync` 的划分成立，
    #: 而划分一旦多出一类（跳过、只补权限不算重嵌……），反推就静默少算，且少算的方向是
    #: 「看起来对得上」。构造处只有一个，所以这条口径写在字段上而不是让下游各自猜。
    chunk_count: int
    #: 整行写入的行数（不含翻可见性与重写主体的 partial_update）
    upserted: int
    activated: int
    deleted_chunk_ids: tuple[int, ...]
    #: 本轮**落进索引的**主体集版本，供 job 进度与后台展示对账。口径 9 之后它不再是
    #: 「作业开始时读到的那一个」：重读发现集合变了就以新值为准，因为那才是行里现在记的数。
    #: 拿它跟排队快照比会得出「索引与 MySQL 不一致」的假故障——要区分这两种读法看
    #: `acl_reread_changed`。
    acl_version: int
    #: 放行前的重读（口径 9）是否发现了不同的主体集。为真时整版 principals 已按新值重写，
    #: 于是 `acl_refreshed_ordinals` 只是「本次重写覆盖到的一个子集」——它仍然为真，但
    #: 不再是全部。账目分成两个字段而不是合并，是因为运维要问的是两句不同的话：
    #: 「这次省下了多少 embedding」与「这次有没有踩上并发的权限改动」。
    acl_reread_changed: bool


def plan_vector_sync(
    sources: Sequence[ChunkSource],
    indexed: Sequence[vc.IndexedRow],
    *,
    embedding_model: str,
    acl_version: int,
) -> VectorSyncPlan:
    """纯函数：给定「库里有什么」与「索引里有什么」，裁决重嵌 / 复用 / 清理 / 补权限。

    不碰 IO 因此可以逐条断言，也让「哪些事实参与判定」是一个看得见的签名。
    `is_active` **不参与复用判定**（口径 6）：上一轮放行到一半崩了留下的 invisible 行，
    向量照样是对的，重嵌救不了可见性。

    stale 的判据是「MySQL 该版本已不再持有这个 chunk_id」，不是「正文变了」——
    后者只是重嵌，行还要留着。混成一个集合就会把可复用的行删掉，而删掉的向量只能重灌。
    """
    owned: dict[int, ChunkSource] = {source.chunk_id: source for source in sources}
    by_id = {row.chunk_id: row for row in indexed}

    reused: list[int] = []
    to_embed: list[int] = []
    acl_refresh: list[int] = []
    for source in sources:
        existing = by_id.get(source.chunk_id)
        if not _vector_is_reusable(existing, source, embedding_model):
            to_embed.append(source.ordinal)
            continue
        reused.append(source.ordinal)
        if existing is not None and existing.acl_version != acl_version:
            acl_refresh.append(source.ordinal)

    stale = sorted(row.chunk_id for row in indexed if row.chunk_id not in owned)
    return VectorSyncPlan(
        reused_ordinals=tuple(reused),
        to_embed_ordinals=tuple(to_embed),
        stale_chunk_ids=tuple(stale),
        acl_refresh_ordinals=tuple(acl_refresh),
    )


def _vector_is_reusable(
    existing: vc.IndexedRow | None, source: ChunkSource, embedding_model: str
) -> bool:
    """索引里有这一行，且**向量**与**主体集出处**都对得上目标模型与正文。

    只看两列：`embedding_model`（口径 3）与 `text_sha256`。`acl_version` 不在这里比——
    它落后只需重写两列，不需要重算向量，比 `plan_vector_sync` 里那一步省一整批钱。
    """
    if existing is None:
        return False
    return (
        existing.embedding_model == embedding_model and existing.text_sha256 == source.text_sha256
    )


def vectorize_version(
    session: Session,
    client: MilvusClient,
    *,
    target: VectorWriteTarget,
    embedder: Embedder,
    now: datetime,
    retry: RetryPolicy,
    sleeper: Callable[[float], None] = time.sleep,
    breaker: CircuitBreaker | None = None,
    on_report: Callable[[BatchReport], None] | None = None,
) -> VectorWriteResult:
    """把一个版本的分块算成向量写进索引，并在整版齐后置 READY。

    只 flush，不 commit（见模块 docstring）。`now` 必须是 naive UTC——写的是
    `document_version.indexed_at`，与 worker 的租约同一套时钟口径。

    `retry` / `sleeper` / `breaker` / `on_report` 一路透传给 `embed_batch`：本层不自己
    写重试环（`llm/` 是失败控制的唯一入口，CLAUDE.md「模型失败控制只有一个入口」）。
    批大小取 `embedder.spec.batch_size`，**没有第二个参数**——批口径与传输口径必须同源。
    """
    clock = require_naive_utc(now, name="now")
    spec = _reconcile_spec(target, embedder)
    kb_id, sources = _read_version_state(session, target)
    # 排在 ensure_collection 之前：ACL 未物化是本轮最常见的 409，它不该建出集合
    acl_state = read_acl_index_state(
        session, tenant_id=target.tenant_id, document_id=target.document_id
    )

    vc.ensure_collection(client, collection=target.collection, dim=target.embedding_dim)
    indexed = vc.read_indexed_rows(
        client,
        collection=target.collection,
        tenant_id=target.tenant_id,
        version_id=target.version_id,
    )
    plan = plan_vector_sync(
        sources, indexed, embedding_model=target.embedding_model, acl_version=acl_state.acl_version
    )
    by_ordinal = {source.ordinal: source for source in sources}

    embedded, upserted = _write_batches(
        client,
        target=target,
        spec=spec,
        sources=tuple(by_ordinal[ordinal] for ordinal in plan.to_embed_ordinals),
        kb_id=kb_id,
        principals=tuple(acl_state.principals),
        acl_version=acl_state.acl_version,
        embedder=embedder,
        retry=retry,
        sleeper=sleeper,
        breaker=breaker,
        on_report=on_report,
    )
    _clear_stale(client, target=target, stale_chunk_ids=plan.stale_chunk_ids)
    # 分块行按 ordinal 取回，chunk_id 因前缀复用而不保证升序；批成员必须可复现
    all_chunk_ids = tuple(sorted(source.chunk_id for source in sources))
    landed, acl_reread_changed = _reconcile_principals_before_activation(
        client,
        session,
        target=target,
        planned=acl_state,
        refresh_sources=tuple(by_ordinal[ordinal] for ordinal in plan.acl_refresh_ordinals),
        all_chunk_ids=all_chunk_ids,
    )
    # 必须是最后一次索引写（口径 7）
    activated = vc.activate_chunks(
        client,
        collection=target.collection,
        tenant_id=target.tenant_id,
        version_id=target.version_id,
        chunk_ids=all_chunk_ids,
    )
    _settle(session, target, now=clock, expected_chunks=len(sources))

    return VectorWriteResult(
        version_id=target.version_id,
        embedded_ordinals=embedded,
        reused_ordinals=plan.reused_ordinals,
        acl_refreshed_ordinals=plan.acl_refresh_ordinals,
        chunk_count=len(sources),
        upserted=upserted,
        activated=activated,
        deleted_chunk_ids=plan.stale_chunk_ids,
        acl_version=landed.acl_version,
        acl_reread_changed=acl_reread_changed,
    )


def _reconcile_spec(target: VectorWriteTarget, embedder: Embedder) -> EmbeddingSpec:
    """被调方自述的模型与维度，必须与写入声明逐字相同（口径 2）。"""
    spec = embedder.spec
    if spec.model != target.embedding_model:
        raise ValidationError(
            f"写入声明的向量模型是 {target.embedding_model}，"
            f"而 embedder 自报 {spec.model}：两者必须是同一个语义空间"
        )
    if spec.dim != target.embedding_dim:
        raise ValidationError(
            f"写入声明的向量维度是 {target.embedding_dim}，"
            f"而 embedder 自报 {spec.dim}：维度不符的行写不进索引"
        )
    return spec


def _read_version_state(
    session: Session, target: VectorWriteTarget
) -> tuple[int, tuple[ChunkSource, ...]]:
    """读「这一版现在是什么」，返回 `(kb_id, 分块来源)`；任一条对不上就 409。

    一律逐列取数：`document_version.status` / `document.acl_level` / `chunk.kind` 都是
    `enum_column`，整实体加载是两种坏法：SQLite 在**行加载期**抛裸 `LookupError`，
    MySQL 静默折成空串（CLAUDE.md 规矩 11）。
    本层不读 status（重放 READY 版本是合法路径），也不读 kind（它不进索引行）。

    `kb_id` 只能从库里读——`chunk` 表没有这一列，而它是检索过滤条件之一：写错的行不会报错，
    只会永远召不回。所以 `VectorWriteTarget` 上刻意没有 `kb_id` 这个字段。
    """
    header = session.execute(
        select(
            DocumentVersion.document_id,
            DocumentVersion.chunk_count,
            Document.kb_id,
            Document.deleted_at,
        )
        .join(Document, Document.id == DocumentVersion.document_id)
        .where(
            DocumentVersion.id == target.version_id,
            DocumentVersion.tenant_id == target.tenant_id,
        )
    ).one_or_none()
    if header is None:
        raise VectorWriteStateError(
            f"版本 {target.version_id} 在租户 {target.tenant_id} 下不存在",
            detail={"version_id": target.version_id, "tenant_id": target.tenant_id},
        )
    stored_document_id, declared_count, kb_id, deleted_at = header
    if stored_document_id != target.document_id:
        raise VectorWriteStateError(
            f"版本 {target.version_id} 属于文档 {stored_document_id}，"
            f"与写入目标的 {target.document_id} 不符",
            detail={
                "version_document_id": stored_document_id,
                "target_document_id": target.document_id,
            },
        )
    if deleted_at is not None:
        raise VectorWriteStateError(
            f"文档 {target.document_id} 已被删除，不再同步索引",
            detail={"document_id": target.document_id, "deleted_at": deleted_at.isoformat()},
        )

    rows = session.execute(
        select(Chunk.id, Chunk.ordinal, Chunk.text, Chunk.text_sha256)
        .where(Chunk.version_id == target.version_id, Chunk.tenant_id == target.tenant_id)
        .order_by(Chunk.ordinal.asc())
    ).all()
    return kb_id, _require_chunk_shape(target, rows, declared_count=int(declared_count))


def _require_chunk_shape(
    target: VectorWriteTarget,
    rows: Sequence[tuple[int, int, str, str]],
    *,
    declared_count: int,
) -> tuple[ChunkSource, ...]:
    """分块行必须稠密、与 `chunk_count` 一致，且每块的正文进得了索引列。

    `Chunk.document_id` 不再读：它是 `write_chunks` 按 target 写的冗余列，而版本归属
    在上面已经比过一次，再比一遍只是给「两侧不一致」添第三个出处。
    """
    if not rows:
        raise VectorWriteStateError(
            f"版本 {target.version_id} 没有分块行，索引里没有可放行的内容",
            detail={"version_id": target.version_id},
        )
    if declared_count != len(rows):
        raise VectorWriteStateError(
            f"版本 {target.version_id} 的 chunk_count={declared_count}，"
            f"与库里的 {len(rows)} 行分块不符：先修 chunk_count 或重跑分块",
            detail={"chunk_count": declared_count, "rows": len(rows)},
        )
    ordinals = [int(row[1]) for row in rows]
    expected = list(range(len(ordinals)))
    if ordinals != expected:
        raise VectorWriteStateError(
            f"版本 {target.version_id} 的分块 ordinal 不稠密，索引行的位置无法确定",
            detail={"expected": expected, "actual": ordinals},
        )
    for _chunk_id, ordinal, text, _digest in rows:
        _require_indexable_text(int(ordinal), text)
    return tuple(
        ChunkSource(
            chunk_id=int(chunk_id),
            ordinal=int(ordinal),
            text=text,
            text_sha256=text_sha256,
        )
        for chunk_id, ordinal, text, text_sha256 in rows
    )


def _require_indexable_text(ordinal: int, text: str) -> None:
    """整版拒收前先按字节量一遍（口径 5）。

    摘掉超宽的那一块不是选项：`ChunkPlan` 要求 ordinal 从 0 稠密（`chunking/draft.py`），
    与 `ChunkUnstorableError` 同一裁决。处置（拆块 / 放行不嵌 / 判失败）归编排上层。
    """
    size = len(text.encode("utf-8"))
    if size <= vs.TEXT_MAX_LENGTH:
        return
    raise ChunkNotIndexableError(
        f"ordinal {ordinal} 的正文为 {size} 字节，"
        f"超过索引 text 列的 {vs.TEXT_MAX_LENGTH} 字节上限，整版拒绝入索引",
        detail={"ordinal": ordinal, "text_bytes": size, "limit": vs.TEXT_MAX_LENGTH},
    )


def _write_batches(
    client: MilvusClient,
    *,
    target: VectorWriteTarget,
    spec: EmbeddingSpec,
    sources: tuple[ChunkSource, ...],
    kb_id: int,
    principals: tuple[str, ...],
    acl_version: int,
    embedder: Embedder,
    retry: RetryPolicy,
    sleeper: Callable[[float], None],
    breaker: CircuitBreaker | None,
    on_report: Callable[[BatchReport], None] | None,
) -> tuple[tuple[int, ...], int]:
    """算一批、写一批（口径 6）。返回 `(已算向量的 ordinal, 整行写入行数)`。

    `zip(..., strict=True)` 不是装饰：`embed_batch` 已经保证条数与请求一致，这一道是让
    「返回少一条」在这种形状下也绝不可能悄悄把 A 块的向量配到 B 块上。
    """
    embedded: list[int] = []
    upserted = 0
    cursor = 0
    for batch_index, batch in enumerate(batch_of(tuple(s.text for s in sources), spec.batch_size)):
        vectors = embed_batch(
            batch,
            spec=spec,
            embedder=embedder,
            retry=retry,
            batch_index=batch_index,
            breaker=breaker,
            sleeper=sleeper,
            on_report=on_report,
        )
        slice_ = sources[cursor : cursor + len(batch)]
        rows = [
            _index_row(
                source,
                target,
                kb_id=kb_id,
                principals=principals,
                acl_version=acl_version,
                vector=vector,
            )
            for source, vector in zip(slice_, vectors, strict=True)
        ]
        upserted += vc.upsert_chunks(
            client, collection=target.collection, rows=rows, dim=target.embedding_dim
        )
        embedded.extend(source.ordinal for source in slice_)
        cursor += len(batch)
    return tuple(embedded), upserted


def _index_row(
    source: ChunkSource,
    target: VectorWriteTarget,
    *,
    kb_id: int,
    principals: tuple[str, ...],
    acl_version: int,
    vector: tuple[float, ...],
) -> dict[str, object]:
    """整行内容 = 索引声明的写入列集合，**一个不多一个不少**。

    `section_path` / `heading` / 页码 / `kind` 是 MySQL 的引用列，索引 schema 里没有它们，
    带上会被 `prepared_row` 判成未声明字段直接拒；`sparse` 是 BM25 函数的输出列，
    写入方永不自供。所以这里按 `required_write_fields()` 拼，而不是照 `chunk` 表的列抄。
    """
    return {
        vs.CHUNK_PK_FIELD: source.chunk_id,
        "tenant_id": target.tenant_id,
        "kb_id": kb_id,
        "document_id": target.document_id,
        "version_id": target.version_id,
        "ordinal": source.ordinal,
        vs.TEXT_FIELD: source.text,
        vs.DENSE_FIELD: list(vector),
        vs.PRINCIPALS_FIELD: list(principals),
        # 整版齐了才翻（口径 6）
        "is_active": False,
        "embedding_model": target.embedding_model,
        "text_sha256": source.text_sha256,
        "acl_version": acl_version,
    }


def _clear_stale(
    client: MilvusClient, *, target: VectorWriteTarget, stale_chunk_ids: tuple[int, ...]
) -> None:
    """清掉「索引里有、MySQL 该版本已没有」的行。

    不看 `delete_chunk_ids` 的回包计数：删掉的 id 就是入参那批（谓词带 tenant + version，
    越界的 id 在它内部报错），所以账目直接记 `plan.stale_chunk_ids`。拿回包数当「删除成功的
    证据」会把一次静默少删变成永久孤儿行——那一档由 Lite 用例从检索侧兜。
    """
    if not stale_chunk_ids:
        return
    vc.delete_chunk_ids(
        client,
        collection=target.collection,
        tenant_id=target.tenant_id,
        version_id=target.version_id,
        chunk_ids=stale_chunk_ids,
    )


def _refresh_acl(
    client: MilvusClient,
    *,
    target: VectorWriteTarget,
    sources: tuple[ChunkSource, ...],
    principals: tuple[str, ...],
    acl_version: int,
) -> None:
    """重写复用行的主体集，与 `acl_version` 同批落（口径 4）。

    与 `_clear_stale` 同一个取舍：`rewrite_chunk_principals` 返回的是**发出去几行**，
    不是服务端确认改了几行，拿它当证据等于把自己的入参读回一遍。账目记
    `plan.acl_refresh_ordinals`，「主体集真改了」这一条由 Lite 用例从检索侧兜
    （`test_a_revoked_principal_stops_recalling_after_the_next_run`）。

    切批走 `acl_sync.rewrite_principals_in_batches`，**不是**自己发一次：一条版本的复用行
    可以到几千行，而 `rewrite_chunk_principals` 对单次入参有硬上限（超了直接拒写）。手工发
    一次的写法在测试用的几行分块上永远不炸，第一次撞上限的是一版真被切成 17000 块的文档——
    而那会以「索引拒绝重写主体」出场，看不出是批太大。
    """
    if not sources:
        return
    rewrite_principals_in_batches(
        client,
        collection=target.collection,
        chunk_ids=tuple(sorted(source.chunk_id for source in sources)),
        principals=principals,
        acl_version=acl_version,
    )


def _reconcile_principals_before_activation(
    client: MilvusClient,
    session: Session,
    *,
    target: VectorWriteTarget,
    planned: AclIndexState,
    refresh_sources: tuple[ChunkSource, ...],
    all_chunk_ids: tuple[int, ...],
) -> tuple[AclIndexState, bool]:
    """口径 9 的落点。返回「实际落进索引的那份主体集」与「它是否与作业开始时不同」。

    重读排在 `_clear_stale` 之后、`_refresh_acl` 与 `activate_chunks` 之前，两件事在这一句
    里同时成立：删除与主体集无关（按 chunk_id 摘，谁的值都不影响它），而放行**必须**是最后一
    次索引写（口径 7）——所以能省下来的只有 `_refresh_acl` 那一趟。

    变化时整版重写而不是只补 `plan.acl_refresh_ordinals`：那批是按**旧**版本算出来的「索引里
    落后于 A 的行」，而 B 的真相是「这个版本每一行都得是 B」——新版里 embedding 没变、只是
    权限变了的行恰恰不在那个集合里。漏掉它们的形状就是撤销滞留。

    抛出 409（主体集已被清空 / 出现脏值）时索引里已经留下一批 `is_active=False` 的行，且
    MySQL 侧什么都没结算。那一半是**故意留在可见性之前**的：不放行就召不回，而 ACL_RECOMPUTE
    的 emptied 分支按文档摘行，下一次跑会把它们清掉。
    """
    fresh = read_acl_index_state(
        session,
        tenant_id=target.tenant_id,
        document_id=target.document_id,
        for_update=True,
    )
    changed = fresh.acl_version != planned.acl_version
    if changed:
        rewrite_principals_in_batches(
            client,
            collection=target.collection,
            chunk_ids=all_chunk_ids,
            principals=fresh.principals,
            acl_version=fresh.acl_version,
        )
    else:
        _refresh_acl(
            client,
            target=target,
            sources=refresh_sources,
            principals=tuple(planned.principals),
            acl_version=planned.acl_version,
        )
    return fresh, changed


def _settle(
    session: Session, target: VectorWriteTarget, *, now: datetime, expected_chunks: int
) -> None:
    """MySQL 侧结算：翻 `chunk.is_active`、置 READY、记 `indexed_at`。只 flush。

    两条都走 bulk UPDATE 而不是逐实体赋值：整版可能有上千行，而这一层不需要那些实例
    （读它们反而会踩枚举列的行加载）。代价是 ORM 对象不会自动跟上新值——所以判定
    只能靠回读（口径 8），也所以调用方在这之后别拿旧对象上的 `status` 说话。
    """
    session.execute(
        update(Chunk)
        .where(Chunk.tenant_id == target.tenant_id, Chunk.version_id == target.version_id)
        .values(is_active=True)
        .execution_options(synchronize_session=False)
    )
    session.execute(
        update(DocumentVersion)
        .where(
            DocumentVersion.id == target.version_id,
            DocumentVersion.tenant_id == target.tenant_id,
        )
        .values(status=VersionStatus.READY.value, indexed_at=now)
        .execution_options(synchronize_session=False)
    )
    session.flush()
    _require_settled(session, target, now=now, expected_chunks=expected_chunks)


def _require_settled(
    session: Session, target: VectorWriteTarget, *, now: datetime, expected_chunks: int
) -> None:
    """回读确认结算落上了。索引已经放行而 MySQL 没就绪是**最坏的一种半完成**：
    检索能召回这一版，而 job 与后台都记着它还没好，重跑又会整版走一遍。
    """
    visible = sum(
        1
        for (active,) in session.execute(
            select(Chunk.is_active).where(
                Chunk.tenant_id == target.tenant_id, Chunk.version_id == target.version_id
            )
        )
        # 数的是「真翻上来的行」，不是「存在的行」：漏掉这个条件时回读永远等于期望值，
        # 结算分支就成了装饰（`test_a_settlement_that_flipped_no_chunk_rows_is_refused` 抓到过）
        if active
    )
    if visible != expected_chunks:
        raise VectorWriteStateError(
            f"版本 {target.version_id} 的分块可见性没有全部落上："
            f"期望 {expected_chunks} 行，读回 {visible} 行",
            detail={
                "version_id": target.version_id,
                "expected": expected_chunks,
                "visible": visible,
            },
        )
    settled = session.execute(
        select(cast(DocumentVersion.status, String()), DocumentVersion.indexed_at).where(
            DocumentVersion.id == target.version_id
        )
    ).one_or_none()
    if settled is None or settled[0] != VersionStatus.READY.value or settled[1] != now:
        raise VectorWriteStateError(
            f"索引已放行，但版本 {target.version_id} 在 MySQL 侧未就绪",
            detail={
                "version_id": target.version_id,
                "status": None if settled is None else settled[0],
                "indexed_at": None if settled is None else str(settled[1]),
            },
        )
