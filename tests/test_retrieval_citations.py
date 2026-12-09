"""引用是**第三道闸**，判据是 MySQL 而不是索引返回的那一行。

为什么必须有这一层（实测口径，见 CLAUDE.md 的 Milvus 一节）：把某行的 `is_active`
改成 `False` 后，用客户端默认一致性紧接着 `search`，服务端会**读回整行旧快照**
（连 principals 与 acl_version 都是撤销前的）。第二道 `is_visible()` 也挡不住——
它读的就是那一行自带的 principals。只有 MySQL 是唯一真相源，所以引用前逐条回查。

八个撤销点，每一个都是「索引说行、真源说不行」的形状：
chunk 行没了（索引未清理）/ 租户不符 / chunk 不再 active / 版本被重建为 inactive /
文档软删 / `document_acl` 已收回 / 正文摘要与索引里的 `text_sha256` 脱钩 /
行在但枚举列读不出（`chunk.kind` 落在声明值之外）。
第七条尤其重要：摘要不一致意味着向量算自另一份正文，引用它等于把没被评分过的
文本当成答案依据发出去。第八条与第一条**必须分码**——一条根本没有行、一条行就在库里，
两者的处置对象不同（见 `test_a_missing_row_and_an_unreadable_row_are_two_different_failures`）。

**正文取 MySQL 那份**（`Chunk.text`），不取索引带回的副本：`Chunk` 才是真相源，
而摘要校验保证了两者要么一致、要么这条已被丢掉。
"""

from __future__ import annotations

import dataclasses

import pytest
from sqlalchemy import event
from sqlalchemy import text as raw_sql
from sqlalchemy.orm import Session

import factories as f
from kb.db.models import Chunk, DocumentAcl, DocumentVersion, Tenant
from kb.db.models.acl import EVERYONE_REF
from kb.db.models.common import utc_now
from kb.db.models.enums import ChunkKind, PrincipalType
from kb.services.chunking.draft import ChunkDraft
from kb.services.retrieval import citations as ct
from kb.services.retrieval.errors import RetrievalConfigError
from kb.services.retrieval.query import RetrievedChunk
from kb.vectorstore.filters import ChunkVisibility

TEXT = "差旅报销需提供发票原件。"
MINE = ((PrincipalType.DEPARTMENT, "3"),)


def _visibility(tenant_id: int, **kwargs: object) -> ChunkVisibility:
    payload: dict[str, object] = {"principal_refs": ("department:3", "everyone:*")}
    payload.update(kwargs)
    return ChunkVisibility.build(tenant_id=tenant_id, **payload)  # type: ignore[arg-type]


def _hit(chunk_id: int, text: str = TEXT) -> RetrievedChunk:
    """一条「索引认为可见且向量仍对得上正文」的命中。"""
    return RetrievedChunk(
        chunk_id=chunk_id,
        text=text,
        dense_rank=1,
        rrf_score=0.03,
        final_score=0.03,
        text_sha256=ct.text_digest(text),
    )


def _chunk(
    session: Session,
    tenant: Tenant,
    version: DocumentVersion,
    *,
    text: str,
    ordinal: int = 0,
    **kwargs: object,
) -> Chunk:
    """造一个「列里的摘要确实等于正文摘要」的分块行。

    `f.make_chunk` 把 `text_sha256` 写死成 `0` * 64 且不接受覆盖（那个默认值存在的理由正是
    「能与忘了传区分开」），所以摘要在这里回填。本层的判据就是「列值 == 正文摘要」，
    改用哨件会让断言变成拿工厂的常量比对自己的常量。
    """
    row = f.make_chunk(session, tenant, version, ordinal=ordinal, text=text, **kwargs)
    row.text_sha256 = ct.text_digest(text)
    session.flush()
    return row


def _doc(
    db_session: Session,
    *,
    principals: tuple[tuple[PrincipalType, str], ...] = MINE,
    version_active: bool = True,
    text: str = TEXT,
    chunk_active: bool = True,
) -> dict[str, object]:
    """一篇有 active 版本、有物化授权、有一个分块的文档。"""
    tenant = f.make_tenant(db_session, "acme")
    kb = f.make_kb(db_session, tenant, "hr")
    document = f.make_document(db_session, tenant, kb)
    version = f.make_version(db_session, tenant, document, is_active=version_active)
    chunk = _chunk(
        db_session,
        tenant,
        version,
        text=text,
        is_active=chunk_active,
        heading="报销流程",
        section_path="制度 / 报销",
        page_start=3,
        page_end=4,
        kind=ChunkKind.TEXT,
    )
    for kind, ref in principals:
        db_session.add(
            DocumentAcl(
                tenant_id=tenant.id,
                document_id=document.id,
                principal_type=kind.value,
                principal_ref=ref,
            )
        )
    db_session.flush()
    return {"tenant": tenant, "document": document, "version": version, "chunk": chunk}


def _load(db_session: Session, tenant: Tenant, *hits: RetrievedChunk, **kwargs: object):
    return ct.load_citations(
        db_session, tenant_id=tenant.id, chunks=hits, visibility=_visibility(tenant.id, **kwargs)
    )


def test_a_clean_hit_yields_a_citation_with_the_document_facts(db_session: Session) -> None:
    doc = _doc(db_session)

    outcome = _load(db_session, doc["tenant"], _hit(doc["chunk"].id))  # type: ignore[arg-type]

    assert outcome.dropped == ()
    citation = outcome.citations[0]
    assert citation.chunk_id == doc["chunk"].id  # type: ignore[attr-defined]
    assert citation.text == TEXT, "正文取 MySQL 那份"
    assert citation.title == doc["document"].title  # type: ignore[attr-defined]
    assert (citation.heading, citation.section_path) == ("报销流程", "制度 / 报销")
    assert (citation.page_start, citation.page_end) == (3, 4)
    assert citation.kind == ChunkKind.TEXT.value
    assert citation.text_sha256 == ct.text_digest(TEXT)


def test_materialized_acl_rows_are_composed_the_same_way_as_the_index(
    db_session: Session,
) -> None:
    """`document_acl` 存**两列**（type + 裸 id），索引存拼好的串。

    两侧必须走同一个 `principal_ref`，否则 `department` 与 `dept` 之差会让一条合法
    授权永远对不上——表现是「权限配了但看不见」，而两份数据各自看起来都正确。
    """
    doc = _doc(db_session, principals=((PrincipalType.DEPARTMENT, "3"),))

    outcome = _load(
        db_session,
        doc["tenant"],
        _hit(doc["chunk"].id),
        principal_refs=("department:3",),  # type: ignore[arg-type]
    )

    assert len(outcome.citations) == 1


def test_a_public_document_is_citable_by_anyone_in_the_tenant(db_session: Session) -> None:
    doc = _doc(db_session, principals=((PrincipalType.EVERYONE, EVERYONE_REF),))

    outcome = _load(
        db_session,
        doc["tenant"],
        _hit(doc["chunk"].id),
        principal_refs=("user:42",),  # type: ignore[arg-type]
    )

    assert len(outcome.citations) == 1


def test_a_revoked_document_is_dropped_even_though_the_index_returned_it(
    db_session: Session,
) -> None:
    """撤销只改了 `document_acl`（重算任务还没同步向量库）时，索引照样召回。"""
    doc = _doc(db_session, principals=((PrincipalType.DEPARTMENT, "77"),))

    outcome = _load(db_session, doc["tenant"], _hit(doc["chunk"].id))  # type: ignore[arg-type]

    assert outcome.citations == ()
    assert [dropped.reason for dropped in outcome.dropped] == [ct.DropReason.ACL_REVOKED]


def test_a_document_without_materialized_acl_is_dropped(db_session: Session) -> None:
    """零主体文档不该被引用：它检索不到才是常态，能召回说明索引里有脏数据。"""
    doc = _doc(db_session, principals=())

    outcome = _load(db_session, doc["tenant"], _hit(doc["chunk"].id))  # type: ignore[arg-type]

    assert [dropped.reason for dropped in outcome.dropped] == [ct.DropReason.ACL_REVOKED]


def test_an_inactive_chunk_is_dropped(db_session: Session) -> None:
    """这一条就是撤销窗口：索引返回的是旧快照，MySQL 已经说不行了。"""
    doc = _doc(db_session, chunk_active=False)

    outcome = _load(db_session, doc["tenant"], _hit(doc["chunk"].id))  # type: ignore[arg-type]

    assert outcome.citations == ()
    assert [dropped.reason for dropped in outcome.dropped] == [ct.DropReason.CHUNK_INACTIVE]


def test_an_inactive_version_is_dropped(db_session: Session) -> None:
    """重建索引时旧版本翻成 inactive 但不删行，索引侧的翻转可能还没发生。"""
    doc = _doc(db_session, version_active=False)

    outcome = _load(db_session, doc["tenant"], _hit(doc["chunk"].id))  # type: ignore[arg-type]

    assert [dropped.reason for dropped in outcome.dropped] == [ct.DropReason.VERSION_INACTIVE]


def test_a_soft_deleted_document_is_dropped(db_session: Session) -> None:
    doc = _doc(db_session)
    doc["document"].deleted_at = utc_now()  # type: ignore[attr-defined]
    db_session.flush()

    outcome = _load(db_session, doc["tenant"], _hit(doc["chunk"].id))  # type: ignore[arg-type]

    assert [dropped.reason for dropped in outcome.dropped] == [ct.DropReason.DOCUMENT_DELETED]


def test_a_chunk_that_is_not_in_the_database_is_dropped(db_session: Session) -> None:
    """索引里的孤儿行（删文档时 Milvus 没删干净）无法溯源，只能丢。"""
    doc = _doc(db_session)

    outcome = _load(db_session, doc["tenant"], _hit(987_654))  # type: ignore[arg-type]

    assert [dropped.reason for dropped in outcome.dropped] == [ct.DropReason.MISSING]


def test_a_chunk_from_another_tenant_is_dropped(db_session: Session) -> None:
    """租户隔离不能只靠表达式：索引里 tenant_id 写错一行就能跨租引用。"""
    doc = _doc(db_session)
    other = f.make_tenant(db_session, "other")

    outcome = _load(db_session, other, _hit(doc["chunk"].id))  # type: ignore[arg-type]

    assert [dropped.reason for dropped in outcome.dropped] == [ct.DropReason.TENANT_MISMATCH]


def test_a_digest_mismatch_is_dropped_rather_than_repaired(db_session: Session) -> None:
    """索引带的摘要与真源正文算出来的不一致 ⇒ 向量算自另一份文本。

    这里**不**「取新正文继续用」：那条的排序分数来自旧文本，引用它等于把一份从未被
    评过分的正文塞进答案依据，而且没人会知道。
    """
    doc = _doc(db_session)

    outcome = _load(db_session, doc["tenant"], _hit(doc["chunk"].id, text="旧正文"))  # type: ignore[arg-type]

    assert outcome.citations == ()
    assert [dropped.reason for dropped in outcome.dropped] == [ct.DropReason.TEXT_DRIFT]


def test_the_ranking_order_survives_the_database_round_trip(db_session: Session) -> None:
    """引用顺序就是排序结果，不能被 `IN` 查询的返回序（这里是主键序）改写。"""
    tenant = f.make_tenant(db_session, "acme")
    kb = f.make_kb(db_session, tenant, "hr")
    document = f.make_document(db_session, tenant, kb)
    version = f.make_version(db_session, tenant, document, is_active=True)
    db_session.add(
        DocumentAcl(
            tenant_id=tenant.id,
            document_id=document.id,
            principal_type=PrincipalType.DEPARTMENT.value,
            principal_ref="3",
        )
    )
    texts = ("第一", "第二", "第三")
    rows = [
        _chunk(db_session, tenant, version, text=text, ordinal=index)
        for index, text in enumerate(texts)
    ]
    db_session.flush()

    # 故意按主键倒序喂进去：返回序跟着输入走，不是跟着主键走
    hits = tuple(
        _hit(row.id, text=text) for row, text in zip(reversed(rows), reversed(texts), strict=True)
    )

    outcome = _load(db_session, tenant, *hits)

    assert [citation.text for citation in outcome.citations] == list(reversed(texts))


def test_the_query_count_does_not_grow_with_the_hit_count(db_session: Session) -> None:
    """N+1 在检索路径上是延迟问题：10 条引用变 41 条 SQL 不会当场暴露。"""
    doc = _doc(db_session)
    tenant: Tenant = doc["tenant"]  # type: ignore[assignment]
    version: DocumentVersion = doc["version"]  # type: ignore[assignment]
    rows = [doc["chunk"]] + [  # type: ignore[list-item]
        _chunk(db_session, tenant, version, text=f"补充正文{index}", ordinal=index + 1)
        for index in range(6)
    ]
    db_session.flush()
    hits = tuple(_hit(row.id, text=row.text) for row in rows)
    statements: list[str] = []

    def _count(_conn: object, _cursor: object, statement: str, *_rest: object) -> None:
        statements.append(statement)

    event.listen(db_session.get_bind(), "before_cursor_execute", _count)
    try:
        _load(db_session, tenant, *hits)
    finally:
        event.remove(db_session.get_bind(), "before_cursor_execute", _count)

    assert len(hits) == 7
    assert len(statements) <= 4, f"逐条回查了：{statements}"


def test_no_query_runs_for_an_empty_hit_list(db_session: Session) -> None:
    statements: list[str] = []

    def _count(_conn: object, _cursor: object, statement: str, *_rest: object) -> None:
        statements.append(statement)

    tenant = f.make_tenant(db_session, "acme")
    event.listen(db_session.get_bind(), "before_cursor_execute", _count)
    try:
        outcome = _load(db_session, tenant)
    finally:
        event.remove(db_session.get_bind(), "before_cursor_execute", _count)

    assert outcome.citations == ()
    assert outcome.dropped == ()
    assert statements == [], f"空命中仍打了库：{statements}"


def test_the_digest_helper_matches_the_chunking_layer() -> None:
    """`text_sha256` 的口径只有一个：`ChunkDraft.text_sha256`（逐字节、不做规范化）。

    检索层自己写一份「先 strip 再摘要」就会与索引里的值永不相等，
    后果是**每条引用都被判成 TEXT_DRIFT**——查得到、引不了。
    """
    draft = ChunkDraft(ordinal=0, kind=ChunkKind.TEXT, text="  含空白的正文  ", node_indices=(0,))

    assert ct.text_digest(draft.text) == draft.text_sha256


def test_the_outcome_is_frozen_and_reports_two_separate_counters(db_session: Session) -> None:
    """kept 与 dropped 分开计数：混成一个数就分不清「取舍待定」与「已知必然失败」。"""
    doc = _doc(db_session)

    outcome = _load(db_session, doc["tenant"], _hit(doc["chunk"].id), _hit(4242))  # type: ignore[arg-type]

    assert len(outcome.citations) == 1
    assert len(outcome.dropped) == 1
    with pytest.raises(dataclasses.FrozenInstanceError):
        outcome.citations = ()  # type: ignore[misc]


def test_a_non_positive_tenant_is_refused_before_touching_the_database(
    db_session: Session,
) -> None:
    """`tenant_id=0` 是接线错，不是「查不到」。报成空结果会让越权看起来像空库。"""
    with pytest.raises(RetrievalConfigError, match="tenant_id"):
        ct.load_citations(db_session, tenant_id=0, chunks=(_hit(1),), visibility=_visibility(1))


def test_a_visibility_from_another_tenant_is_refused(db_session: Session) -> None:
    """表达式按 A 租筛、回查按 B 租判时，两侧给出的都是「合法」答案，拼起来却不是。"""
    doc = _doc(db_session)
    tenant: Tenant = doc["tenant"]  # type: ignore[assignment]

    with pytest.raises(RetrievalConfigError, match="不同租户"):
        ct.load_citations(
            db_session,
            tenant_id=tenant.id,
            chunks=(_hit(1),),
            visibility=_visibility(tenant.id + 1),
        )


def _plant_acl_row(
    session: Session,
    *,
    tenant_id: int,
    document_id: int,
    principal_type: str,
    principal_ref: str = "7",
) -> None:
    """绕过 ORM 种一行脏授权。

    `principal_type` 在 SQLite 上是普通 VARCHAR——SQLAlchemy 的 `Enum` 默认不生成 CHECK
    （实测建出来的 DDL 里没有），所以脏值只能这么进去。这恰好是 MySQL 非 strict `sql_mode`
    把枚举外的值写成空串后的形状，也正是本层声称要 fail-closed 的那一档。
    """
    session.execute(
        raw_sql(
            "INSERT INTO document_acl"
            " (tenant_id, document_id, principal_type, principal_ref, source)"
            " VALUES (:tenant, :document, :ptype, :pref, 'level')"
        ),
        {
            "tenant": tenant_id,
            "document": document_id,
            "ptype": principal_type,
            "pref": principal_ref,
        },
    )
    session.flush()


def test_an_unknown_principal_type_authorizes_nothing_instead_of_raising(
    db_session: Session,
) -> None:
    """枚举外的取值丢这一条，不把整批引用装配变成 500。

    这条同时是 `citations_rows.materialized_principals` 里那个 CAST 存在的理由：直接选枚举列
    会先抛 `LookupError`（实测），fail-closed 分支根本到不了。去掉 CAST，这里的期望就是异常
    而不是 `ACL_REVOKED`。
    """
    doc = _doc(db_session, principals=())
    _plant_acl_row(
        db_session,
        tenant_id=doc["tenant"].id,  # type: ignore[attr-defined]
        document_id=doc["document"].id,  # type: ignore[attr-defined]
        principal_type="ghost",
    )

    outcome = _load(db_session, doc["tenant"], _hit(doc["chunk"].id))  # type: ignore[arg-type]

    assert outcome.citations == ()
    assert [dropped.reason for dropped in outcome.dropped] == [ct.DropReason.ACL_REVOKED]


def test_a_chunk_whose_kind_is_outside_the_enum_is_dropped_not_cited(
    db_session: Session,
) -> None:
    """脏 `kind` 既不能降级成 `text` 引用，也不能把整批装配变成 500。

    实测（本机 SQLite）：`select(Chunk)` 整体加载时枚举列的结果处理器在**行加载期**就抛
    `LookupError: 'ghost' is not among the defined enum values`，比本层任何判定都早，
    所以 `citations_rows._compose_principal` 那套 fail-closed 承诺对 `chunk.kind` 并不成立
    ——它靠的是同一个 CAST 口径，见 `citations_rows` 模块 docstring。
    `expire_all()` 是必要的：不逐出身份映射里的干净实例，读到的就是桩件自己写的那个值，
    用例会以错误的原因变绿。id 因此在逐出**之前**取好——实测逐出后再碰那个实例的任意一列，
    SQLAlchemy 为回填过期属性发的 `SELECT chunk.* WHERE id = ?` 同样走结果处理器，
    一样抛 `LookupError`。这既是本条要修的暴露面的另一个入口，也说明用例自己不能靠
    「先 expire 再读属性」写。
    """
    doc = _doc(db_session)
    chunk_id: int = doc["chunk"].id  # type: ignore[attr-defined]
    document_id: int = doc["document"].id  # type: ignore[attr-defined]
    db_session.execute(
        raw_sql("UPDATE chunk SET kind = 'ghost' WHERE id = :id"),
        {"id": chunk_id},
    )
    db_session.expire_all()

    outcome = _load(db_session, doc["tenant"], _hit(chunk_id))

    assert outcome.citations == (), "读不出分块类型的行不能以正常引用进答案"
    assert [dropped.reason for dropped in outcome.dropped] == [ct.DropReason.ROW_UNREADABLE]
    # 行确实在库里，处置线索要指到它：这一条要修的是那一行的 kind，不是删除链路
    assert outcome.dropped[0].document_id == document_id


def test_a_missing_row_and_an_unreadable_row_are_two_different_failures(
    db_session: Session,
) -> None:
    """`MISSING` 与 `ROW_UNREADABLE` 不许并回一个码。

    两者的处置对象根本不同：前者连行都没有，可查的只有删除链路；后者行就躺在库里，
    要修的是那一行的 `kind`。并码的代价是分布看板把「写路径放进过枚举外的值」读成
    「清理任务坏了」——同解析层那条「产出了 `ImagePlaceholder` 的块不能再报
    `empty_block_skipped`」，把有产出的东西说成丢了，运维就去查一段没丢的内容。
    `document_id` 是这一区别的机器可读形式：`MISSING` 恒 `None`（无行可指），
    `ROW_UNREADABLE` 必须带值（要指到那一行）。
    """
    doc = _doc(db_session)
    chunk_id: int = doc["chunk"].id  # type: ignore[attr-defined]
    document_id: int = doc["document"].id  # type: ignore[attr-defined]

    gone = _load(db_session, doc["tenant"], _hit(chunk_id + 10_000))

    db_session.execute(
        raw_sql("UPDATE chunk SET kind = 'ghost' WHERE id = :id"),
        {"id": chunk_id},
    )
    db_session.expire_all()
    dirty = _load(db_session, doc["tenant"], _hit(chunk_id))

    assert [dropped.reason for dropped in gone.dropped] == [ct.DropReason.MISSING]
    assert gone.dropped[0].document_id is None
    assert [dropped.reason for dropped in dirty.dropped] == [ct.DropReason.ROW_UNREADABLE]
    assert dirty.dropped[0].document_id == document_id


def test_drop_reason_values_are_the_eight_revocations() -> None:
    """八个码的**字面值**是对外契约：看板、日志聚合、告警规则都按串匹配。

    改名或并码不会让任何一条判定变红，只会让历史曲线无声断档，所以按声明序逐个钉死。
    加第九码的前提是它的处置动作与前八个都不同，并要同步写进 `citations` 的模块 docstring。
    """
    assert tuple(reason.value for reason in ct.DropReason) == (
        "missing",
        "tenant_mismatch",
        "chunk_inactive",
        "version_inactive",
        "document_deleted",
        "acl_revoked",
        "text_drift",
        "row_unreadable",
    )


@pytest.mark.parametrize("kind", tuple(ChunkKind))
def test_every_declared_kind_survives_the_column_read(db_session: Session, kind: ChunkKind) -> None:
    """`kind` 走 CAST 取原始串，因此每个声明过的取值都要原样回到 `Citation`。

    只测 `text` 挡不住「读不出就退回 text」这种实现——它在 text 上恰好也对。逐值过一遍
    才把 `cast(Chunk.kind, String())` 与 `enum_column` 的落库口径（成员 value）真正绑住。
    """
    doc = _doc(db_session)
    chunk_id: int = doc["chunk"].id  # type: ignore[attr-defined]
    db_session.execute(
        raw_sql("UPDATE chunk SET kind = :kind WHERE id = :id"),
        {"kind": kind.value, "id": chunk_id},
    )
    db_session.expire_all()

    outcome = _load(db_session, doc["tenant"], _hit(chunk_id))

    assert outcome.dropped == ()
    assert [citation.kind for citation in outcome.citations] == [kind.value]


def test_a_malformed_everyone_row_does_not_make_the_document_public(
    db_session: Session,
) -> None:
    """`everyone` 带裸 id 是脏行，`principal_ref` 拒它，于是它不授权。

    按类型前缀猜「everyone 就是公开」会把一篇机密文档发出去，而这行在库里看着与普通授权
    毫无区别。查询者这侧特意不带 `everyone:*`，好让「放行」只能来自文档侧的事实。
    """
    doc = _doc(db_session, principals=())
    _plant_acl_row(
        db_session,
        tenant_id=doc["tenant"].id,  # type: ignore[attr-defined]
        document_id=doc["document"].id,  # type: ignore[attr-defined]
        principal_type=PrincipalType.EVERYONE.value,
        principal_ref="7",
    )

    outcome = _load(
        db_session,
        doc["tenant"],  # type: ignore[arg-type]
        _hit(doc["chunk"].id),  # type: ignore[arg-type]
        principal_refs=("user:42",),
    )

    assert outcome.citations == ()
    assert [dropped.reason for dropped in outcome.dropped] == [ct.DropReason.ACL_REVOKED]
