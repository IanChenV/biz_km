"""`ChunkPlan` 落进 `chunk` 表：两遍写入、前缀复用、整版拒收。

这一层是「ORM 之前」的最后一站，也是 `text_sha256` 作为**行身份**第一次被真正消费的地方。
本文件最贵的一组用例是第 3 组（前缀复用保主键）：`vectorstore/schema.py:137-143` 的 Milvus
主键就是 `chunk.id`（`auto_id=False`，列描述写着「重灌与 upsert 都靠它对齐」），而
`ingest_job.attempts/max_attempts` 的存在意味着重跑是常态路径。整批替换会让内容一字未变的
分块换掉主键，派生索引里那批向量立刻变成对不上号的孤儿——那正是「MySQL 是真相源、
Milvus 是派生索引」这条第一原则要避免的事，所以它不是性能优化，是正确性要求。

因此本文件断言的不只是「行数对」，而是**哪些行的 id 不许动**。

其余口径：
- 不可入库的块整版拒收，不摘块——`ChunkPlan` 要求 ordinal 从 0 稠密（`draft.py:250-254`），
  摘一块就破坏稠密性且节点覆盖不再完整，而 `ChunkPlan` 没有「安全摘除一块」的操作。
- 保留行的父链不受尾段删除影响，靠的是 `parent_ordinal < ordinal`（`draft.py:136-142`）：
  父的编号一定比子小，所以保留段不可能引用被删的行。第 6 组钉这个结果——注意它**不是**
  删除顺序带来的（实测「降序 delete」决定不了 SQL 发射顺序，那条思路本轮已被推翻）。
- 尾段删除后要显式 flush 再插入：新行的 ordinal 与被删段重叠，唯一约束是立即生效的。
- `status` / `indexed_at` 不碰：本轮写完只是「块落住了」，说 READY 就是假声明。
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Update, select, text
from sqlalchemy.orm import Session

from factories import make_chunk, make_document, make_kb, make_tenant, make_version
from kb.db.base import Base
from kb.db.models import Chunk, Document, DocumentVersion, KnowledgeBase, Tenant
from kb.db.models.content import SHA256_HEX_MAX_LENGTH
from kb.db.models.enums import ChunkKind
from kb.services.chunking import ChunkConfig, ChunkDraft, ChunkNote, ChunkNoteCode, ChunkPlan
from kb.services.indexing import (
    EMBEDDING_MODEL_MAX_LENGTH,
    ChunkUnstorableError,
    ChunkWriteResult,
    ChunkWriteStateError,
    ChunkWriteTarget,
    write_chunks,
)

#: 本轮不调 embedding，但 `Chunk.embedding_model` 是 NOT NULL 且无默认，必须显式给一个名字
MODEL = "text-embedding-v3"
DIGEST = ChunkConfig().digest()


def _draft(text: str, ordinal: int, **kwargs: Any) -> ChunkDraft:
    return ChunkDraft(
        ordinal=ordinal,
        kind=kwargs.pop("kind", ChunkKind.TEXT),
        text=text,
        node_indices=kwargs.pop("node_indices", (ordinal,)),
        **kwargs,
    )


def _plan(*drafts: ChunkDraft, notes: tuple[ChunkNote, ...] = ()) -> ChunkPlan:
    return ChunkPlan(drafts=drafts, notes=notes)


def _fixture(session: Session) -> tuple[Tenant, KnowledgeBase, Document, DocumentVersion]:
    tenant = make_tenant(session)
    kb = make_kb(session, tenant)
    document = make_document(session, tenant, kb)
    version = make_version(session, tenant, document)
    return tenant, kb, document, version


def _target(tenant: Tenant, document: Document, version: DocumentVersion, **kw: Any):
    return ChunkWriteTarget(
        tenant_id=tenant.id,
        document_id=document.id,
        version_id=version.id,
        embedding_model=MODEL,
        is_active=kw.pop("is_active", False),
        **kw,
    )


def _rows(session: Session) -> list[Chunk]:
    return list(session.scalars(select(Chunk).order_by(Chunk.ordinal)))


def _ids(session: Session) -> list[int]:
    return [row.id for row in _rows(session)]


def _write(session: Session, plan: ChunkPlan, target: ChunkWriteTarget) -> ChunkWriteResult:
    """`write_chunks` 的默认口径：digest 用全模块常量。

    每个调用点重写一遍 `DIGEST` 只会让行变长，不会让断变更强。需要传坏 digest 的用例
    （构造期拒绝那一组）直接调 `write_chunks`，不从这里走——否则那条口子会被顺手复用。
    """
    return write_chunks(session, plan, target, DIGEST)


# --- 1 / 2：冷启动与两遍协议 ------------------------------------------------


def test_a_cold_write_lands_every_draft_in_ordinal_order(db_session: Session) -> None:
    tenant, _kb, document, version = _fixture(db_session)
    plan = _plan(_draft("第一段", 0), _draft("第二段", 1), _draft("第三段", 2))

    result = _write(db_session, plan, _target(tenant, document, version))

    rows = _rows(db_session)
    assert [row.ordinal for row in rows] == [0, 1, 2]
    assert [row.text for row in rows] == ["第一段", "第二段", "第三段"]
    assert [row.tenant_id for row in rows] == [tenant.id] * 3
    assert [row.document_id for row in rows] == [document.id] * 3
    assert [row.version_id for row in rows] == [version.id] * 3
    assert db_session.get(DocumentVersion, version.id).chunk_count == 3
    assert result.chunk_ids == tuple(row.id for row in rows)
    assert result.inserted_ordinals == (0, 1, 2)
    assert result.reused_ordinals == ()
    assert result.deleted == 0


def test_parent_ids_are_resolved_in_a_second_pass(db_session: Session) -> None:
    """父行必须先存在才有 id 可指——两遍协议的全部意义。

    夹具形状是「0 是父，1 与 2 都以 0 为父，3 以 1 为父」，即父链跨两遍都要用到。
    """
    tenant, _kb, document, version = _fixture(db_session)
    plan = _plan(
        _draft("父块", 0),
        _draft("子块一", 1, parent_ordinal=0),
        _draft("子块二", 2, parent_ordinal=0),
        _draft("孙块", 3, parent_ordinal=1),
    )

    _write(db_session, plan, _target(tenant, document, version))

    rows = _rows(db_session)
    assert rows[0].parent_id is None
    assert rows[1].parent_id == rows[0].id
    assert rows[2].parent_id == rows[0].id
    assert rows[3].parent_id == rows[1].id


def test_the_written_columns_come_from_the_draft_not_recomputed(db_session: Session) -> None:
    """列值取 `ChunkDraft` 的 property，不在这一层另算一套摘要。

    第二套口径迟早与 `text` 脱钩，而脱钩的旧 `text_sha256` 意味着旧向量被当成仍然有效。
    """
    tenant, _kb, document, version = _fixture(db_session)
    plan = _plan(
        _draft(
            "差旅报销",
            0,
            kind=ChunkKind.TABLE,
            heading="报销标准",
            section_path="财务 > 报销",
            page_start=2,
            page_end=4,
            node_indices=(1, 2, 5),
        )
    )

    _write(db_session, plan, _target(tenant, document, version))

    row = _rows(db_session)[0]
    draft = plan.drafts[0]
    assert row.kind == ChunkKind.TABLE.value
    assert row.heading == "报销标准"
    assert row.section_path == "财务 > 报销"
    assert (row.page_start, row.page_end) == (2, 4)
    assert row.char_count == draft.char_count
    assert row.token_count == draft.token_count
    assert row.text_sha256 == draft.text_sha256
    assert row.embedding_model == MODEL


# --- 3：前缀复用（主键不许动） ---------------------------------------------


def test_rewriting_the_same_plan_keeps_every_primary_key(db_session: Session) -> None:
    tenant, _kb, document, version = _fixture(db_session)
    plan = _plan(_draft("第一段", 0), _draft("第二段", 1, parent_ordinal=0))
    target = _target(tenant, document, version)

    first = _write(db_session, plan, target)
    before = _ids(db_session)
    second = _write(db_session, plan, target)

    assert _ids(db_session) == before
    assert second.deleted == 0
    assert second.inserted_ordinals == ()
    assert second.reused_ordinals == (0, 1)
    assert second.chunk_ids == first.chunk_ids
    assert db_session.get(DocumentVersion, version.id).chunk_count == 2


def test_a_row_whose_text_is_unchanged_is_reported_as_reusable(db_session: Session) -> None:
    """`reused_ordinals` 就是 P3-2b 的「这几行不必重新 embed」，别与 `inserted` 混成一个数。"""
    tenant, _kb, document, version = _fixture(db_session)
    _write(
        db_session,
        _plan(_draft("不变的一块", 0), _draft("旧的第二块", 1)),
        _target(tenant, document, version),
    )

    result = _write(
        db_session,
        _plan(_draft("不变的一块", 0), _draft("新的第二块", 1)),
        _target(tenant, document, version),
    )

    assert result.reused_ordinals == (0,)
    assert result.inserted_ordinals == (1,)


# --- 4 / 5：分歧截断与块数增减 ----------------------------------------------


def test_divergence_at_j_deletes_only_the_tail(db_session: Session) -> None:
    tenant, _kb, document, version = _fixture(db_session)
    original = _plan(_draft("甲", 0), _draft("乙", 1), _draft("丙", 2))
    _write(db_session, original, _target(tenant, document, version))
    before = _ids(db_session)

    result = _write(
        db_session,
        _plan(_draft("甲", 0), _draft("乙", 1), _draft("改过的丙", 2)),
        _target(tenant, document, version),
    )

    rows = _rows(db_session)
    assert _ids(db_session)[:2] == before[:2]
    assert rows[2].text == "改过的丙"
    assert result.reused_ordinals == (0, 1)
    assert result.inserted_ordinals == (2,)
    assert result.deleted == 1


def test_fewer_chunks_shrink_the_tail(db_session: Session) -> None:
    """收缩方向。只测增长测不出「前缀比库里短」时的比较符写反。"""
    tenant, _kb, document, version = _fixture(db_session)
    _write(
        db_session,
        _plan(_draft("甲", 0), _draft("乙", 1), _draft("丙", 2)),
        _target(tenant, document, version),
    )
    before = _ids(db_session)

    result = _write(
        db_session, _plan(_draft("甲", 0), _draft("乙", 1)), _target(tenant, document, version)
    )

    assert _ids(db_session) == before[:2]
    assert result.deleted == 1
    assert result.inserted_ordinals == ()
    assert db_session.get(DocumentVersion, version.id).chunk_count == 2


def test_more_chunks_extend_the_head(db_session: Session) -> None:
    tenant, _kb, document, version = _fixture(db_session)
    _write(db_session, _plan(_draft("甲", 0)), _target(tenant, document, version))
    before = _ids(db_session)

    result = _write(
        db_session,
        _plan(_draft("甲", 0), _draft("乙", 1, parent_ordinal=0)),
        _target(tenant, document, version),
    )

    rows = _rows(db_session)
    assert rows[0].id == before[0]
    assert rows[1].parent_id == before[0]
    assert result.inserted_ordinals == (1,)
    assert db_session.get(DocumentVersion, version.id).chunk_count == 2


def test_a_new_chunk_may_point_at_a_row_kept_from_the_previous_run(db_session: Session) -> None:
    """第二遍的 ordinal→id 映射必须**同时覆盖保留行与新行**。

    只映射新插入的行会让「新子块挂旧父块」落成 parent_id=NULL——层级检索就此断掉，
    而且断得毫无声响（NULL 是合法值）。
    """
    tenant, _kb, document, version = _fixture(db_session)
    _write(
        db_session,
        _plan(_draft("旧父", 0), _draft("旧子", 1, parent_ordinal=0)),
        _target(tenant, document, version),
    )
    parent_id = _ids(db_session)[0]

    _write(
        db_session,
        _plan(_draft("旧父", 0), _draft("新子", 1, parent_ordinal=0)),
        _target(tenant, document, version),
    )

    assert _rows(db_session)[1].parent_id == parent_id


# --- 6：删除段与保留段的父链 ------------------------------------------------


def test_deleting_the_tail_never_touches_a_kept_row_parent(db_session: Session) -> None:
    """删除尾段不得改动保留行的 `parent_id`。

    保障**来自不变式而不是删除顺序**：`parent_ordinal < ordinal`（`draft.py:136-142`）使
    保留段（小编号）的行不可能被删除段（大编号）的行引用，所以 `fk_chunk_parent` 的
    `ON DELETE SET NULL` 碰不到留下的任何行。这条用例是那道防线的机器证据：一旦将来放宽父序号
    （允许父的编号比子大），保留行会静默丢掉父链、层级检索断掉而无人报警，届时它会红。

    曾经以为「按 ordinal 降序 `session.delete`」才是保障，实测不成立，写在这里免得再犯：
    同一 mapper 的多条 delete 被 unit of work 合成一次 executemany，发射顺序由 SQLAlchemy 定
    （实测 params 为 `[(3,), (4,)]`，与请求的倒序相反），删除段内部确实会瞬时触发一次 `SET NULL`。
    那次改动落在紧接着同批删掉的行上，对外不可见——所以本用例断结果，不断 SQL 顺序。
    """
    tenant, _kb, document, version = _fixture(db_session)
    _write(
        db_session,
        _plan(
            _draft("甲", 0),
            _draft("乙", 1, parent_ordinal=0),
            _draft("丙", 2, parent_ordinal=1),
            _draft("丁", 3, parent_ordinal=2),
        ),
        _target(tenant, document, version),
    )
    before = _ids(db_session)

    _write(
        db_session,
        _plan(
            _draft("甲", 0),
            _draft("乙", 1, parent_ordinal=0),
            _draft("改过的丙", 2, parent_ordinal=1),
        ),
        _target(tenant, document, version),
    )

    rows = _rows(db_session)
    # 只比对保留段的 id：ordinal 2 是新插入的行，它拿到什么 id 由数据库自增决定
    # （SQLite 删掉最大的两行后会把 3 再发一次，那是实现细节，不是承诺）
    assert [row.id for row in rows][:2] == before[:2]
    assert rows[1].parent_id == before[0]
    assert rows[2].parent_id == before[1]


def test_a_caller_that_already_loaded_the_version_collection_can_still_reconcile(
    db_session: Session,
) -> None:
    """调用方把 `version.chunks` 读进过 identity map，reconcile 仍必须成立。

    Planning 阶段担心的是 `DocumentVersion.chunks` 上的 `cascade="all, delete-orphan"`
    （`content.py:241-243`）：「父集合已加载」与「直接 `session.delete(子行)`」并存时，
    SQLAlchemy 可能去把子行的 `version_id` 置 NULL，而那列 NOT NULL。实测不成立——
    删除照常发出，集合自己跟着收缩。

    但**这条用例要留着**，理由不是它曾经成立：P3-2b 的编排层一定会先把版本读出来再写块
    （它要判 `status` / `content_sha256`），那是这条形状的必经路径。真跑出 `NULL version_id`
    的代价是 worker 里一个和原因隔三层的报错，而这只有在此处放一条用例时才挡得住。
    """
    tenant, _kb, document, version = _fixture(db_session)
    _write(db_session, _plan(_draft("甲", 0), _draft("乙", 1)), _target(tenant, document, version))
    db_session.expire_all()
    loaded = db_session.get(DocumentVersion, version.id)
    assert [chunk.ordinal for chunk in loaded.chunks] == [0, 1]

    result = _write(
        db_session,
        _plan(_draft("甲", 0), _draft("改过的乙", 1), _draft("丙", 2, parent_ordinal=0)),
        _target(tenant, document, version),
    )

    assert result.reused_ordinals == (0,)
    assert result.inserted_ordinals == (1, 2)
    assert result.deleted == 1
    rows = _rows(db_session)
    assert [row.text for row in rows] == ["甲", "改过的乙", "丙"]
    assert rows[1].version_id == version.id
    assert rows[2].parent_id == rows[0].id
    assert loaded.chunk_count == 3


# --- 7：命中前缀仍要就地更新元数据 ------------------------------------------


def test_a_text_hit_still_updates_the_metadata_columns(db_session: Session) -> None:
    """`text_sha256` 命中只说明**向量**可复用，不说明面包屑与标题没变。

    改一次 `path_separator` 就只改 `section_path`（`digest()` 刻意不含它，
    见 `test_chunking_config.py::test_the_recut_digest_ignores_the_display_fields`）。
    按「命中即跳过整行」写，改一次文档层级就会留下一批旧面包屑。
    """
    tenant, _kb, document, version = _fixture(db_session)
    _write(
        db_session,
        _plan(_draft("差旅报销", 0, heading="旧标题", section_path="旧 > 路径", node_indices=(3,))),
        _target(tenant, document, version),
    )
    before = _ids(db_session)

    result = _write(
        db_session,
        _plan(
            _draft(
                "差旅报销",
                0,
                kind=ChunkKind.LIST,
                heading="新标题",
                section_path="财务 > 报销",
                node_indices=(7,),
            )
        ),
        _target(tenant, document, version),
    )

    row = _rows(db_session)[0]
    assert _ids(db_session) == before
    assert row.heading == "新标题"
    assert row.section_path == "财务 > 报销"
    assert row.kind == ChunkKind.LIST.value
    assert list(row.node_indices) == [7]
    assert result.reused_ordinals == (0,)
    assert result.inserted_ordinals == ()


# --- 8：新列与「不许顺手加索引」 -------------------------------------------


def test_the_recut_digest_lands_on_every_row(db_session: Session) -> None:
    tenant, _kb, document, version = _fixture(db_session)
    other = "0" * 64

    _write(db_session, _plan(_draft("甲", 0)), _target(tenant, document, version))
    assert _rows(db_session)[0].chunking_config_sha256 == DIGEST

    rows = _rows(db_session)
    assert rows[0].node_indices == [0]

    # 换 digest 重切：前缀按 text_sha256 命中，行保留，但摘要列必须跟到新值
    write_chunks(db_session, _plan(_draft("甲", 0)), _target(tenant, document, version), other)
    assert _rows(db_session)[0].chunking_config_sha256 == other


def test_the_column_widths_copied_into_the_layer_still_match_the_orm() -> None:
    """`target.py` 与 `ir_store.py` 都刻意**复制**列宽而不是 import，这条就是那次承诺的比对。

    脱钩的后果不是报错而是走到 INSERT 才炸（MySQL strict 下 1406），且炸点在离原因三层远
    的地方。做法沿用 `chunking/draft.py:9-13` 确立的那一套：复制常量 + 一条比对用例。
    """
    table = Base.metadata.tables["chunk"]

    assert table.c.embedding_model.type.length == EMBEDDING_MODEL_MAX_LENGTH
    assert table.c.chunking_config_sha256.type.length == SHA256_HEX_MAX_LENGTH
    assert table.c.chunking_config_sha256.nullable is False
    # node_indices 反过来：可空是 MySQL 的 JSON 列没有字面量 DEFAULT 逼出来的，见 content.py
    assert table.c.node_indices.nullable is True


def test_the_two_new_columns_brought_no_new_index() -> None:
    """两列都刻意不建索引：前者全库只有一两个取值（选择度接近 0），后者从不进谓词。

    写成字面量而不是「比上一轮多几个」，是因为「加列顺手加索引」不会在任何断言里显形，
    只会把一个 0 收益的决定变成永久写入成本。
    """
    table = Base.metadata.tables["chunk"]

    assert {index.name for index in table.indexes} == {
        "ix_chunk_document_id",
        "ix_chunk_tenant_document",
        "ix_chunk_tenant_id",
        "ix_chunk_version_id",
    }


# --- 9：不可入库整版拒收，且零写入 -----------------------------------------


def test_a_block_too_big_for_the_column_rejects_the_whole_plan(db_session: Session) -> None:
    """超 `Chunk.text` 的 65535 字节红线：拦在库外，且**一行都不写**。

    这形状是普通用户内容（`Code(text="x = 1\\n" * 20000)`，实测约 120KB），
    而 `parse_max_bytes` 默认 50MB，解析层拦不住。照原样插就是 MySQL 1406。
    """
    tenant, _kb, document, version = _fixture(db_session)
    _write(db_session, _plan(_draft("旧行", 0)), _target(tenant, document, version))
    plan = _plan(_draft("甲", 0), _draft("x = 1\n" * 20_000, 1))

    before = _ids(db_session)
    with pytest.raises(ChunkUnstorableError, match="65535"):
        _write(db_session, plan, _target(tenant, document, version))

    assert _ids(db_session) == before  # 旧行没被删，新行也没写进去


def test_the_rejection_names_the_ordinal_and_the_byte_count(db_session: Session) -> None:
    """报错必须指到第几块、多少字节。只说「有块太大」等于让运维自己数。"""
    tenant, _kb, document, version = _fixture(db_session)
    oversized = "y" * 65_536
    plan = _plan(_draft("甲", 0), _draft(oversized, 1))

    with pytest.raises(ChunkUnstorableError) as excinfo:
        _write(db_session, plan, _target(tenant, document, version))

    assert "1" in str(excinfo.value)
    assert str(len(oversized.encode("utf-8"))) in str(excinfo.value)


# --- 10：状态守卫 ----------------------------------------------------------


def test_a_version_from_another_tenant_is_refused(db_session: Session) -> None:
    _tenant, _kb, document, version = _fixture(db_session)
    intruder = make_tenant(session=db_session, slug="other")
    target = ChunkWriteTarget(
        tenant_id=intruder.id,
        document_id=document.id,
        version_id=version.id,
        embedding_model=MODEL,
        is_active=False,
    )

    with pytest.raises(ChunkWriteStateError):
        _write(db_session, _plan(_draft("甲", 0)), target)

    assert _rows(db_session) == []


def test_a_missing_version_is_refused(db_session: Session) -> None:
    """版本行不存在却已经「有块」，说明两侧不一致——该修的是调用方。"""
    tenant = make_tenant(session=db_session)
    kb = make_kb(db_session, tenant)
    document = make_document(db_session, tenant, kb)

    with pytest.raises(ChunkWriteStateError):
        _write(
            db_session,
            _plan(_draft("甲", 0)),
            ChunkWriteTarget(
                tenant_id=tenant.id,
                document_id=document.id,
                version_id=999_999,
                embedding_model=MODEL,
                is_active=False,
            ),
        )

    assert _rows(db_session) == []


def test_a_version_pointing_at_another_document_is_refused(db_session: Session) -> None:
    tenant, _kb, document, _version = _fixture(db_session)
    other = make_document(
        db_session, tenant, make_kb(db_session, tenant, slug="other"), title="另一篇"
    )
    orphan_version = make_version(db_session, tenant, other)

    with pytest.raises(ChunkWriteStateError):
        _write(
            db_session,
            _plan(_draft("甲", 0)),
            ChunkWriteTarget(
                tenant_id=tenant.id,
                document_id=document.id,  # 与 version 所属文档不符
                version_id=orphan_version.id,
                embedding_model=MODEL,
                is_active=False,
            ),
        )

    assert _rows(db_session) == []


def test_non_dense_existing_ordinals_are_refused(db_session: Session) -> None:
    """前缀复用按「下标 == ordinal」推进，库里缺号会让它悄悄错位。

    坏数据必须显式失败，而不是猜一个补齐方案。
    """
    tenant, _kb, document, version = _fixture(db_session)
    make_chunk(db_session, tenant, version, ordinal=0, text="甲")
    make_chunk(db_session, tenant, version, ordinal=2, text="丙")

    with pytest.raises(ChunkWriteStateError, match="稠密"):
        _write(
            db_session, _plan(_draft("甲", 0), _draft("乙", 1)), _target(tenant, document, version)
        )


def _dirty_kind(session: Session, chunk_id: int) -> None:
    """把一行的 `kind` 改成代码枚举之外的串，绕过 ORM（它是唯一能把脏值写进去的路径）。

    走 `row.kind = "ghost"` 不行：`Enum` 的**绑定**处理器按同一张合法取值表拒掉它
    （实测 `'ghost' in enum_column(ChunkKind)._valid_lookup` 为 False）。也就是说
    **读**的那一档脏值只能来自库里已有行（历史行 / 手工修数据 / 枚举成员改名后回滚），
    写路径自己造不出它——这正是守卫必须查库、而不是查草案的原因。
    """
    session.execute(
        text("UPDATE chunk SET kind = 'ghost' WHERE chunk.id = :i"),
        {"i": chunk_id},
    )
    session.expire_all()


def _bare_ids(session: Session) -> list[int]:
    """脏枚举行**在库里**时唯一安全的取号方式：只 select 标量列。

    本文件其余用例用 `_ids`（`select(Chunk)` 整实体），它对脏 `kind` 会先炸在行加载期——
    那正是下面两条用例要抓的故障，所以探针自己不能走那条路，否则测试还没断言就红了。
    """
    return list(session.scalars(select(Chunk.id).order_by(Chunk.ordinal)))


def test_a_row_whose_kind_fell_out_of_the_enum_is_a_state_error(db_session: Session) -> None:
    """库里 `kind` 落在代码枚举外，必须报 409，而不是 `LookupError`。

    `_existing_rows` 加载的是 `Chunk` 实体，而 `enum_column` 的结果处理器在**行加载期**就把
    枚举外的取值抛成 `LookupError`（实测）。那一档异常不在 `core/errors.py` 的映射表里：
    HTTP 侧是 500「未知异常」，worker 侧是一条没有任何「这是数据坏了」形状的失败——
    而同层已经用 `ChunkWriteStateError`（409）承接「库里 ordinal 不稠密」这一族，
    脏枚举是它的同一种问题：两侧不一致，该修的是那一行。

    「脏值怎么进库」不需要假设：SQLite 侧 `enum_column` 不生成 CHECK（实测建表 DDL 里没有），
    MySQL 侧则是**枚举成员被删或改名**而列定义还是旧的取值集——回滚一次部署就有了。
    """
    tenant, _kb, document, version = _fixture(db_session)
    _write(
        db_session,
        _plan(_draft("甲", 0), _draft("乙", 1)),
        _target(tenant, document, version),
    )
    _dirty_kind(db_session, _bare_ids(db_session)[1])

    with pytest.raises(ChunkWriteStateError, match="kind") as raised:
        _write(
            db_session,
            _plan(_draft("甲", 0), _draft("乙", 1)),
            _target(tenant, document, version),
        )

    # message 面向用户，不回显库里的原始串；detail 只进日志，那里越具体越好
    assert "ghost" not in str(raised.value)
    assert raised.value.detail == {"column": "kind", "ordinals": [1], "seen": ["ghost"]}


def test_the_enum_guard_refuses_before_touching_a_single_row(db_session: Session) -> None:
    """守卫必须排在删尾段之前：拒绝之后库里一行都不许少。

    把守卫挪到 `_existing_rows` 之后（或写路径更后面）它仍然会失败，但那时 `LookupError`
    已经在加载期炸过一遍，「拒绝但不留痕」就变成了「拒绝并留下半截状态」——前缀复用的
    账目（`deleted` / `inserted_ordinals`）也就无从可信。
    """
    tenant, _kb, document, version = _fixture(db_session)
    _write(
        db_session,
        _plan(_draft("甲", 0), _draft("乙", 1)),
        _target(tenant, document, version),
    )
    before = _bare_ids(db_session)
    _dirty_kind(db_session, before[0])

    # 正文与第一轮**不同**，所以若守卫不在前面，ordinal 0 那行会被当成分歧点删掉
    with pytest.raises(ChunkWriteStateError):
        _write(
            db_session,
            _plan(_draft("甲改", 0), _draft("乙", 1)),
            _target(tenant, document, version),
        )

    assert _bare_ids(db_session) == before


# --- 11 / 12：入参形状 ----------------------------------------------------


def test_the_target_has_no_default_for_is_active() -> None:
    """缺 `is_active` 必须报错，而不是默默落成「可见」。

    重切出来的块若抢在版本就绪前变成 active，检索层就会召回一个还没走完入库流程的版本。
    """
    with pytest.raises(TypeError):
        ChunkWriteTarget(  # type: ignore[call-arg]
            tenant_id=1, document_id=2, version_id=3, embedding_model=MODEL
        )


@pytest.mark.parametrize("is_active", [True, False])
def test_is_active_lands_as_given(db_session: Session, is_active: bool) -> None:
    tenant, _kb, document, version = _fixture(db_session)

    _write(
        db_session, _plan(_draft("甲", 0)), _target(tenant, document, version, is_active=is_active)
    )

    assert _rows(db_session)[0].is_active is is_active


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("tenant_id", 0),
        ("tenant_id", -1),
        ("tenant_id", True),
        ("tenant_id", "1"),
        ("document_id", 0),
        ("version_id", None),
        ("embedding_model", "   "),
        ("embedding_model", 3),
        ("embedding_model", "x" * (EMBEDDING_MODEL_MAX_LENGTH + 1)),
        ("is_active", 1),
    ],
)
def test_a_malformed_target_field_is_rejected_at_construction(field: str, value: object) -> None:
    """坏身份坐标在构造期就炸，不进到 SQL。

    三条各有代价：`tenant_id=True` 会安静落成租户 1（`bool` 是 `int` 的子类）；空白
    `embedding_model` 合法地能落进 `String(128)`，之后整版的「换模型可否复用」判据就废了；
    超列宽的名字到 INSERT 才撞 1406，报错形状与「运维写错配置」完全不一样。
    """
    kwargs = {
        "tenant_id": 1,
        "document_id": 2,
        "version_id": 3,
        "embedding_model": MODEL,
        "is_active": False,
    }
    with pytest.raises(ValueError):
        ChunkWriteTarget(**{**kwargs, field: value})


def test_the_model_name_is_stripped_rather_than_rejected() -> None:
    """边距是抄写噪声，不是坏值：strip 后落库，落库值与配置里的名字才比对得上。"""
    target = ChunkWriteTarget(
        tenant_id=1,
        document_id=2,
        version_id=3,
        embedding_model=f"  {MODEL}  ",
        is_active=False,
    )

    assert target.embedding_model == MODEL


@pytest.mark.parametrize("digest", ["", "0" * 63, "0" * 64 + "0", "A" * 64, "g" * 64, 7])
def test_a_malformed_digest_is_rejected(db_session: Session, digest: object) -> None:
    """digest 进的是 `String(64)` 且必须是**小写**十六进制。

    写坏它等于把重切闸换成噪声：大写或短串永远不等于任何 `ChunkConfig.digest()` 的输出，
    于是那批行会被反复判定成「需重切」，而没人能看出是谁写坏的。
    校验排在读库之前——`_target` 里的 id 是真实行，坏 digest 不该留下任何痕迹。
    """
    tenant, _kb, document, version = _fixture(db_session)

    with pytest.raises(ValueError, match="digest"):
        write_chunks(
            db_session,
            _plan(_draft("甲", 0)),
            _target(tenant, document, version),
            digest,  # type: ignore[arg-type]
        )

    assert _rows(db_session) == []
    assert db_session.get(DocumentVersion, version.id).chunk_count == 0


def test_an_empty_plan_clears_the_version_and_reports_zero_rows(db_session: Session) -> None:
    """`ChunkPlan(drafts=())` 是合法形状（整篇只有无 caption 的图片占位节点），
    此时该版一条块都没有，`chunk_count` 必须回 0 而不是留着旧数。
    """
    tenant, _kb, document, version = _fixture(db_session)
    _write(db_session, _plan(_draft("甲", 0)), _target(tenant, document, version))

    result = _write(db_session, ChunkPlan(), _target(tenant, document, version))

    assert _rows(db_session) == []
    assert result.chunk_ids == ()
    assert result.deleted == 1
    assert db_session.get(DocumentVersion, version.id).chunk_count == 0


def test_the_result_carries_the_plan_diagnostics_for_the_caller(db_session: Session) -> None:
    """note 与指纹要交给调用方——它会写进 `ingest_job.payload` 与日志。

    分块层「只留痕、不裁决」，编排层拿不到留痕就等于留痕白做了。
    """
    tenant, _kb, document, version = _fixture(db_session)
    plan = _plan(
        _draft("甲", 0),
        notes=(ChunkNote(code=ChunkNoteCode.NO_RETRIEVABLE_CHUNKS, detail="1 个占位节点无正文"),),
    )

    result = _write(db_session, plan, _target(tenant, document, version))

    assert isinstance(result, ChunkWriteResult)
    assert [note.code for note in result.notes] == [ChunkNoteCode.NO_RETRIEVABLE_CHUNKS]
    assert result.fingerprint == plan.fingerprint()
    assert result.config_digest == DIGEST
    assert result.version_id == version.id


# --- 13：回填 chunk_count 回读判定，不信 rowcount（CLAUDE.md 规矩 12） ------


def _chunk_count(session: Session, version_id: int) -> int | None:
    """窄读那一列，绕开 identity map。

    `session.get(...).chunk_count` 拿到的是内存值——注入的第三方写的数它照理看不见，于是「回读
    判定」这条用例会在一个假前提上绿灯。这里要的是「库里现在是什么」。
    """
    return session.execute(
        select(DocumentVersion.chunk_count).where(DocumentVersion.id == version_id)
    ).scalar_one_or_none()


def test_a_replay_that_changed_no_value_is_still_a_success(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """重放同一个计划时 `chunk_count` 的值没变，判定不许落在计数上。

    本 docstring 原先写的归因是「pymysql 因此报**改变 0 行**，而它在 SQLite 上永远复现不出来」——
    **2026-12-16 步 C' 撤掉**：生产通路经 SQLAlchemy，其 MySQL dialect 连接期硬 OR 进
    `CLIENT.FOUND_ROWS`，两侧都报匹配数，所以那一次重放**两个引擎同报 1**，只有裸 `pymysql`
    报 0（canonical 在 `rules/indexing.md`「结算不信任 rowcount」那一格）。

    用例本身不改判据也不改名：它把 rowcount 压成 0，证的是**代码压根不读那个数**——无论手上这根
    管子报的是匹配还是改变，合法重放都必须成功。`attempts/max_attempts` 意味着重跑是常态路径
    （见本文件开头），所以这一条不是边角：分块重放若按计数裁决，会把一个已经写对结果的版本判成失败。
    """
    tenant, _kb, document, version = _fixture(db_session)
    plan = _plan(_draft("第一段", 0), _draft("第二段", 1))
    _write(db_session, plan, _target(tenant, document, version))

    forced: list[str] = []
    real_execute = db_session.execute

    def _zero_rowcount(statement: Any, *args: Any, **kwargs: Any) -> Any:
        result = real_execute(statement, *args, **kwargs)
        if isinstance(statement, Update) and statement.table.name == "document_version":
            forced.append("document_version")
            result.rowcount = 0
        return result

    monkeypatch.setattr(db_session, "execute", _zero_rowcount)

    result = _write(db_session, plan, _target(tenant, document, version))

    assert forced == ["document_version"]
    assert _chunk_count(db_session, version.id) == 2
    assert result.chunk_ids == tuple(row.id for row in _rows(db_session))
    assert result.reused_ordinals == (0, 1)


def test_a_backfill_overwritten_under_the_write_is_refused(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """UPDATE 落住、回读之前有人把 `chunk_count` 改成别的值 → 409 且点名数没落住。

    注入点选在「我方 UPDATE 之后」而不是「之前」：那才是「锁挡得住别人同时改，挡不住别人已经
    改完」的形状（规矩 15）。窗口在 SQLite 上是同连接同事务里造出来的，**来源不是真的并发**，
    断的只是「回读比数」这段代码有没有在位。
    """
    tenant, _kb, document, version = _fixture(db_session)
    plan = _plan(_draft("第一段", 0), _draft("第二段", 1))
    real_execute = db_session.execute

    def _overwrite(statement: Any, *args: Any, **kwargs: Any) -> Any:
        result = real_execute(statement, *args, **kwargs)
        if isinstance(statement, Update) and statement.table.name == "document_version":
            real_execute(
                text("UPDATE document_version SET chunk_count = 99 WHERE id = :i"),
                {"i": version.id},
            )
        return result

    monkeypatch.setattr(db_session, "execute", _overwrite)

    with pytest.raises(ChunkWriteStateError) as raised:
        _write(db_session, plan, _target(tenant, document, version))

    assert raised.value.detail["reason"] == "count_not_written"
    assert raised.value.detail["expected"] == 2
    assert raised.value.detail["recorded"] == 99


def test_a_version_row_deleted_under_the_backfill_is_refused(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """回填时版本行已经没了 → 409，且 reason 说的是缺行而不是「数不对」。

    两支必须分开：缺行是「这版被删了，重放也不会更好」，数不对是「有别人在写同一行」，处置不同
    （规矩 10：码之间不许互相顶替）。`chunk.version_id` 的 FK 是 CASCADE，所以真删得动。
    """
    tenant, _kb, document, version = _fixture(db_session)
    plan = _plan(_draft("第一段", 0))
    real_execute = db_session.execute

    def _drop_row(statement: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(statement, Update) and statement.table.name == "document_version":
            return real_execute(
                text("DELETE FROM document_version WHERE id = :i"), {"i": version.id}
            )
        return real_execute(statement, *args, **kwargs)

    monkeypatch.setattr(db_session, "execute", _drop_row)

    with pytest.raises(ChunkWriteStateError) as raised:
        _write(db_session, plan, _target(tenant, document, version))

    assert raised.value.detail["reason"] == "version_missing"
    assert _chunk_count(db_session, version.id) is None
