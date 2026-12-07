"""内容域：档位、知识库、文档、版本、分块的约束与级联。

覆盖的都是「静默出错」类问题：指针悬空、级联少删一层、正文没落 MySQL。
"""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest
from sqlalchemy import select, text
from sqlalchemy.dialects import mysql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateTable

from factories import (
    make_chunk,
    make_document,
    make_kb,
    make_profile,
    make_tenant,
    make_version,
)
from kb.db.base import Base
from kb.db.models import Chunk, Document, DocumentVersion, KnowledgeBase, ModelProfileRecord
from kb.db.models.common import UTCDateTime
from kb.db.models.enums import AclLevel, DocumentStatus, VersionStatus
from kb.domain.model_profile import ModelProfile, ModelProfileError


def _seed(session: Session) -> tuple[object, KnowledgeBase, Document]:
    tenant = make_tenant(session)
    kb = make_kb(session, tenant, "hr")
    document = make_document(session, tenant, kb)
    return tenant, kb, document


def test_profile_id_is_unique(db_session) -> None:
    make_profile(db_session, "balanced")

    with pytest.raises(IntegrityError):
        make_profile(db_session, "balanced")


def test_profile_row_converts_to_valid_domain_object(db_session) -> None:
    record = make_profile(
        db_session,
        "high",
        display_name="高质量",
        temperature=0.7,
        max_output_tokens=4096,
        fallback_llm_model="qwen-turbo",
        tags=["expensive", "internal"],
    )

    profile = record.to_domain()

    assert isinstance(profile, ModelProfile)
    assert profile.profile_id == "high"
    assert profile.llm_model == "qwen-plus"
    # tags 在库里是 JSON list，值对象要求 tuple，转换必须发生
    assert profile.tags == ("expensive", "internal")
    # 值对象是 frozen 的：档位在一次问答生命周期内不能被就地改
    with pytest.raises(FrozenInstanceError):
        profile.llm_model = "other"  # type: ignore[misc]


def test_domain_validation_still_rejects_dirty_row(db_session) -> None:
    """表不重复校验业务规则，但脏行不能被静默转成合法值对象。"""
    record = make_profile(db_session, "broken", temperature=9.0)

    with pytest.raises(ModelProfileError, match="temperature"):
        record.to_domain()


def test_knowledge_base_slug_is_unique_per_tenant(db_session) -> None:
    first = make_tenant(db_session, slug="a")
    second = make_tenant(db_session, slug="b")
    make_kb(db_session, first, "hr")

    make_kb(db_session, second, "hr")
    with pytest.raises(IntegrityError):
        make_kb(db_session, first, "hr")


def test_profile_deletion_unbinds_knowledge_base(db_session) -> None:
    """档位是可选外挂：删掉它不能让整库连带消失，回落到 Settings 默认。"""
    tenant = make_tenant(db_session)
    profile = make_profile(db_session, "balanced")
    kb = make_kb(db_session, tenant, "hr", profile_id=profile.profile_id)

    db_session.delete(profile)
    db_session.commit()
    db_session.refresh(kb)

    assert kb.profile_id is None


def test_unknown_profile_is_rejected(db_session) -> None:
    tenant = make_tenant(db_session)

    db_session.add(KnowledgeBase(tenant_id=tenant.id, name="x", slug="x", profile_id="ghost"))
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_document_requires_existing_knowledge_base(db_session) -> None:
    tenant = make_tenant(db_session)

    db_session.add(Document(tenant_id=tenant.id, kb_id=999, title="孤儿文档"))
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_document_defaults(db_session) -> None:
    _tenant, _kb, document = _seed(db_session)

    assert document.status == DocumentStatus.DRAFT.value
    # 默认部门可见：既不是全员可见，也不是仅自己
    assert document.acl_level == AclLevel.DEPARTMENT.value


def test_current_version_pointer_is_nulled_when_version_deleted(db_session) -> None:
    """环上的两条外键：删版本要置空指针，而不是把文档一起删掉或报错。"""
    tenant, _kb, document = _seed(db_session)
    version = make_version(db_session, tenant, document, 1, status=VersionStatus.READY.value)
    document.current_version_id = version.id
    db_session.commit()
    version_id = version.id

    db_session.execute(text("DELETE FROM document_version WHERE id = :id"), {"id": version_id})
    db_session.commit()
    db_session.expire_all()

    assert db_session.get(Document, document.id) is not None
    assert document.current_version_id is None


def test_raw_document_delete_cascades_through_database(db_session) -> None:
    """绕过 ORM 的 delete-orphan，直接验证数据库级三级级联。

    运维脚本与迁移里的裸 SQL 不会走 ORM，级联缺一层就会留下孤儿分块，
    而孤儿分块仍会出现在检索结果里。
    """
    tenant, _kb, document = _seed(db_session)
    first = make_version(db_session, tenant, document, 1)
    second = make_version(db_session, tenant, document, 2)
    make_chunk(db_session, tenant, first, 0)
    make_chunk(db_session, tenant, second, 0)
    make_chunk(db_session, tenant, second, 1)
    db_session.commit()
    document_id = document.id

    db_session.execute(text("DELETE FROM document WHERE id = :id"), {"id": document_id})
    db_session.commit()

    assert db_session.execute(select(DocumentVersion)).scalars().all() == []
    assert db_session.execute(select(Chunk)).scalars().all() == []


def test_version_no_is_unique_per_document(db_session) -> None:
    tenant, _kb, document = _seed(db_session)
    make_version(db_session, tenant, document, 1)

    with pytest.raises(IntegrityError):
        make_version(db_session, tenant, document, 1)


def test_chunk_ordinal_is_unique_per_version(db_session) -> None:
    tenant, _kb, document = _seed(db_session)
    version = make_version(db_session, tenant, document, 1)
    make_chunk(db_session, tenant, version, 0)

    with pytest.raises(IntegrityError):
        make_chunk(db_session, tenant, version, 0)


def test_chunk_text_and_embedding_model_are_required() -> None:
    """Milvus 可重建的前提：正文与向量口径必须在 MySQL 里且非空。"""
    for name in ("text", "embedding_model", "text_sha256"):
        assert Chunk.__table__.c[name].nullable is False, name


def test_chunk_carries_denormalised_document_id_for_bulk_recompute() -> None:
    column = Chunk.__table__.c.document_id
    index_names = {ix.name for ix in Chunk.__table__.indexes}

    assert column.nullable is False
    assert "ix_chunk_tenant_document" in index_names


def test_new_version_starts_inactive_while_chunk_starts_active(db_session) -> None:
    """默认值刻意相反：版本要显式切换对外生效，分块默认随版本可见。"""
    tenant, _kb, document = _seed(db_session)
    version = make_version(db_session, tenant, document, 1)
    chunk = make_chunk(db_session, tenant, version, 0)

    assert version.is_active is False
    assert chunk.is_active is True


def test_version_activation_flip_leaves_single_active_version(db_session) -> None:
    tenant, _kb, document = _seed(db_session)
    old = make_version(db_session, tenant, document, 1, status=VersionStatus.READY.value)
    new = make_version(db_session, tenant, document, 2, status=VersionStatus.READY.value)
    old.is_active = True
    db_session.commit()

    new.is_active = True
    old.is_active = False
    document.current_version_id = new.id
    db_session.commit()

    active = (
        db_session.execute(
            select(DocumentVersion.id).where(
                DocumentVersion.document_id == document.id, DocumentVersion.is_active.is_(True)
            )
        )
        .scalars()
        .all()
    )
    assert active == [new.id]
    # 回滚只需把指针切回旧版本：行必须还在
    assert db_session.get(DocumentVersion, old.id) is not None


def test_every_table_carries_mysql_table_options() -> None:
    """漏掉 table_args 的表会用库默认字符集建出来，join 时索引静默失效。"""
    missing = [
        table.name
        for table in Base.metadata.tables.values()
        if "utf8mb4" not in str(CreateTable(table).compile(dialect=mysql.dialect()))
    ]

    assert missing == []


def test_every_business_table_has_tenant_id() -> None:
    """CLAUDE.md 的硬约定：所有业务表都带隔离键。

    两张例外：tenant 本身就是租户；model_profile 是管理员配置的全局档位
    （跨租户复用，知识库通过 profile_id 引用它），不是业务数据。
    """
    exempt = {"tenant", "model_profile"}
    without = [
        name
        for name, table in Base.metadata.tables.items()
        if name not in exempt and "tenant_id" not in table.c
    ]

    assert without == []


def test_every_datetime_column_has_microsecond_precision() -> None:
    """混用 DATETIME 与 DATETIME(6) 会让同一秒内导入的分块排序不稳定。"""
    offenders = []
    for table in Base.metadata.tables.values():
        for column in table.columns:
            if isinstance(column.type, type(UTCDateTime)):
                rendered = str(column.type.compile(dialect=mysql.dialect()))
                if not rendered.startswith("DATETIME(6)"):
                    offenders.append(f"{table.name}.{column.name}={rendered}")

    assert offenders == []


def test_constraint_names_are_not_double_prefixed() -> None:
    """命名约定里 ck 含 %(constraint_name)s，写全名会渲染成 ck_表名_ck_表名_...。

    不影响功能，但迁移里的约束名会长到不可读，手写回滚脚本时极易认错对象。
    离线编译要带上 server_version_info，否则 MySQL 方言根本不渲染 CHECK 子句，
    这条断言就成了空转。
    """
    dialect = mysql.dialect(server_version_info=(8, 0, 30))
    offenders = []
    for table in Base.metadata.tables.values():
        ddl = str(CreateTable(table).compile(dialect=dialect))
        offenders.extend(
            f"{table.name}:{token}"
            for token in ("ck", "uq", "fk", "pk")
            if f"{token}_{table.name}_{token}" in ddl
        )

    assert offenders == []


def test_tenant_id_is_not_null_on_tenant_scoped_tables() -> None:
    tenant_scoped = [name for name, table in Base.metadata.tables.items() if "tenant_id" in table.c]

    assert {"document", "document_version", "chunk", "knowledge_base"} <= set(tenant_scoped)
    assert all(Base.metadata.tables[name].c.tenant_id.nullable is False for name in tenant_scoped)
    assert ModelProfileRecord.__table__.c.profile_id.unique is True
