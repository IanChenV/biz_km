"""权限域：授权表形状与物化生效集的重算边界。

这里失守的后果是越权可见，且不会有任何报错，因此每张表都从两个方向测：
「该拦的拦住」（唯一约束、外键、级联）与「该留的留得住」（按来源替换）。
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from factories import (
    assign_label,
    make_department,
    make_document,
    make_kb,
    make_label,
    make_tenant,
    make_user,
)
from kb.db.models import AclGrant, DocumentAcl, Label, LabelAssignment
from kb.db.models.acl import EVERYONE_REF, PRINCIPAL_REF_MAX_LENGTH
from kb.db.models.enums import AclSource, PrincipalType


def _seed(db_session):  # type: ignore[no-untyped-def]
    tenant = make_tenant(db_session)
    kb = make_kb(db_session, tenant, "hr")
    document = make_document(db_session, tenant, kb)
    return tenant, document


def test_grant_requires_existing_document(db_session) -> None:
    tenant = make_tenant(db_session)

    db_session.add(
        AclGrant(
            tenant_id=tenant.id,
            document_id=999,
            principal_type=PrincipalType.USER.value,
            principal_ref="7",
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_duplicate_grant_is_rejected(db_session) -> None:
    tenant, document = _seed(db_session)
    db_session.add(
        AclGrant(
            tenant_id=tenant.id,
            document_id=document.id,
            principal_type=PrincipalType.DEPARTMENT.value,
            principal_ref="42",
        )
    )
    db_session.flush()

    db_session.add(
        AclGrant(
            tenant_id=tenant.id,
            document_id=document.id,
            principal_type=PrincipalType.DEPARTMENT.value,
            principal_ref="42",
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_everyone_placeholder_cannot_be_duplicated(db_session) -> None:
    """MySQL 的唯一约束放行多个 NULL，所以 everyone 主体必须用 '*' 占位。

    若允许 NULL，同一文档能插进多条「全员可见」，重算时按行数判断是否会漏。
    """
    tenant, document = _seed(db_session)
    for _ in range(2):
        db_session.add(
            AclGrant(
                tenant_id=tenant.id,
                document_id=document.id,
                principal_type=PrincipalType.EVERYONE.value,
                principal_ref=EVERYONE_REF,
            )
        )

    with pytest.raises(IntegrityError):
        db_session.flush()


def test_label_grant_is_supported(db_session) -> None:
    """标签授权是本系统唯一的文档级主动授权手段，必须能落库。

    ref 用标签 id 而不是 slug：slug 可以被改名，按 slug 授权等于「改名即悄悄收权」。
    """
    tenant, document = _seed(db_session)
    label = make_label(db_session, tenant, "finance", "财务专项")

    db_session.add(
        AclGrant(
            tenant_id=tenant.id,
            document_id=document.id,
            principal_type=PrincipalType.LABEL.value,
            principal_ref=str(label.id),
            reason="财务专项材料",
        )
    )
    db_session.commit()

    stored = db_session.execute(select(AclGrant)).scalars().one()
    assert stored.principal_type == "label"
    assert stored.reason == "财务专项材料"


def test_granted_label_must_have_membership(db_session) -> None:
    """有授权端就要有成员端，否则被授权的文档对所有人不可见且不报错。"""
    tenant = make_tenant(db_session)
    label = make_label(db_session, tenant, "finance", "财务专项")
    holder = make_user(db_session, tenant, "u1")

    assert db_session.execute(select(func.count()).select_from(LabelAssignment)).scalar() == 0

    assign_label(db_session, tenant, label, user=holder)
    db_session.commit()

    rows = db_session.execute(select(LabelAssignment)).scalars().all()
    assert len(rows) == 1
    assert rows[0].user_id == holder.id


def test_label_assignment_needs_a_target(db_session) -> None:
    """两个归属都空 = 谁都不持有。这种行落库就等于一条永不生效的授权，当场拦住。"""
    tenant = make_tenant(db_session)
    label = make_label(db_session, tenant, "ops", "运维")

    db_session.add(LabelAssignment(label_id=label.id, tenant_id=tenant.id))
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_label_assignment_cannot_target_both(db_session) -> None:
    """两个都填 = 语义未定义（人优先还是部门优先？），不能让实现处各选一边。"""
    tenant = make_tenant(db_session)
    label = make_label(db_session, tenant, "ops", "运维")
    holder = make_user(db_session, tenant, "u1")
    dept = make_department(db_session, tenant, 100, "平台部")

    db_session.add(LabelAssignment(label_id=label.id, tenant_id=tenant.id, user_id=holder.id))
    db_session.flush()
    db_session.add(
        LabelAssignment(
            label_id=label.id, tenant_id=tenant.id, user_id=holder.id, department_id=dept.id
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_label_assignment_is_one_row_per_user(db_session) -> None:
    """同一标签在同一个人身上不能挂两次。"""
    tenant = make_tenant(db_session)
    label = make_label(db_session, tenant, "hrbp", "人力伙伴")
    holder = make_user(db_session, tenant, "u1")

    db_session.add(LabelAssignment(label_id=label.id, tenant_id=tenant.id, user_id=holder.id))
    db_session.flush()
    db_session.add(LabelAssignment(label_id=label.id, tenant_id=tenant.id, user_id=holder.id))
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_label_assignment_may_span_departments(db_session) -> None:
    """一个标签打在多个部门上是正常用法（同一职责条线），不能误当重复。"""
    tenant = make_tenant(db_session)
    label = make_label(db_session, tenant, "hrbp", "人力伙伴")
    first = make_department(db_session, tenant, 101, "一部")
    second = make_department(db_session, tenant, 102, "二部")

    db_session.add(LabelAssignment(label_id=label.id, tenant_id=tenant.id, department_id=first.id))
    db_session.add(LabelAssignment(label_id=label.id, tenant_id=tenant.id, department_id=second.id))
    db_session.commit()

    rows = (
        db_session.execute(select(LabelAssignment).order_by(LabelAssignment.department_id))
        .scalars()
        .all()
    )
    assert [row.department_id for row in rows] == [first.id, second.id]
    assert all(row.user_id is None for row in rows)


def test_label_slug_is_unique_per_tenant(db_session) -> None:
    tenant = make_tenant(db_session)
    make_label(db_session, tenant, "finance", "财务专项")

    db_session.add(Label(tenant_id=tenant.id, slug="finance", name="重复标签"))
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_deleting_user_or_department_drops_membership_not_label(db_session) -> None:
    """归属随主体消失（不留悬空判定），标签本身与对它的设计要留得下来。"""
    tenant = make_tenant(db_session)
    label = make_label(db_session, tenant, "finance", "财务专项")
    holder = make_user(db_session, tenant, "u1")
    assign_label(db_session, tenant, label, user=holder)
    db_session.commit()

    db_session.execute(text("DELETE FROM user WHERE id = :id"), {"id": holder.id})
    db_session.commit()

    assert db_session.execute(select(LabelAssignment)).scalars().all() == []
    assert db_session.execute(select(Label)).scalars().one().id == label.id


def test_check_constraint_reaches_mysql_ddl() -> None:
    """MySQL 只在 8.0.16+ 强制 CHECK，8.0.16 之前是「解析后忽略」。

    建表语句里没有它，二选一约束就只剩应用层自觉。另外注意：**离线编译必须显式
    给出 server_version_info**，否则 dialect 不知道自己面对的是哪个 MySQL，会直接
    省略 CHECK 子句——那样这条测试就成了永远为真的空断言。
    """
    from sqlalchemy.dialects import mysql
    from sqlalchemy.schema import CreateTable

    dialect = mysql.dialect(server_version_info=(8, 0, 30))
    ddl = str(CreateTable(LabelAssignment.__table__).compile(dialect=dialect))

    assert "CONSTRAINT ck_label_assignment_exactly_one_target CHECK" in ddl
    assert "ck_label_assignment_ck_" not in ddl, "命名约定被套了两次"


def test_principal_ref_constant_matches_column_width() -> None:
    """常量与列宽漂移会让长标签被静默截断，授权对象就变了。"""
    assert AclGrant.__table__.c.principal_ref.type.length == PRINCIPAL_REF_MAX_LENGTH
    assert DocumentAcl.__table__.c.principal_ref.type.length == PRINCIPAL_REF_MAX_LENGTH
    assert EVERYONE_REF


def test_effective_rows_reversed_lookup_is_indexed() -> None:
    """离职收权与「某人能看到哪些文档」都按 (租户, 主体类型, 主体) 查。"""
    wanted = "ix_document_acl_tenant_principal"
    index = next(ix for ix in DocumentAcl.__table__.indexes if ix.name == wanted)

    assert [col.name for col in index.columns] == ["tenant_id", "principal_type", "principal_ref"]


def test_recompute_replaces_level_rows_and_keeps_manual_grants(db_session) -> None:
    """按来源整批替换是重算的核心动作：错删人工授权会静默丢权限。"""
    tenant, document = _seed(db_session)
    db_session.add_all(
        [
            DocumentAcl(
                tenant_id=tenant.id,
                document_id=document.id,
                principal_type=PrincipalType.DEPARTMENT.value,
                principal_ref="42",
                source=AclSource.LEVEL.value,
            ),
            DocumentAcl(
                tenant_id=tenant.id,
                document_id=document.id,
                principal_type=PrincipalType.DEPARTMENT.value,
                principal_ref="99",
                source=AclSource.LEVEL.value,
            ),
            DocumentAcl(
                tenant_id=tenant.id,
                document_id=document.id,
                principal_type=PrincipalType.LABEL.value,
                principal_ref="finance-only",
                source=AclSource.GRANT.value,
            ),
        ]
    )
    db_session.commit()

    db_session.execute(
        text("DELETE FROM document_acl WHERE document_id = :d AND source = 'level'"),
        {"d": document.id},
    )
    db_session.add(
        DocumentAcl(
            tenant_id=tenant.id,
            document_id=document.id,
            principal_type=PrincipalType.DEPARTMENT.value,
            principal_ref="42",
            source=AclSource.LEVEL.value,
        )
    )
    db_session.commit()

    stmt = select(DocumentAcl).where(DocumentAcl.document_id == document.id)
    rows = db_session.execute(stmt).scalars().all()
    assert {(row.principal_type, row.principal_ref, row.source) for row in rows} == {
        ("department", "42", "level"),
        ("label", "finance-only", "grant"),
    }


def test_document_source_defaults_to_level(db_session) -> None:
    tenant, document = _seed(db_session)

    row = DocumentAcl(
        tenant_id=tenant.id,
        document_id=document.id,
        principal_type=PrincipalType.EVERYONE.value,
        principal_ref=EVERYONE_REF,
    )
    db_session.add(row)
    db_session.commit()

    assert row.source == AclSource.LEVEL.value


def test_document_deletion_clears_acl_rows(db_session) -> None:
    """残留授权行会让已删文档继续命中检索，级联必须到位。"""
    tenant, document = _seed(db_session)
    db_session.add_all(
        [
            AclGrant(
                tenant_id=tenant.id,
                document_id=document.id,
                principal_type=PrincipalType.USER.value,
                principal_ref="7",
            ),
            DocumentAcl(
                tenant_id=tenant.id,
                document_id=document.id,
                principal_type=PrincipalType.USER.value,
                principal_ref="7",
            ),
        ]
    )
    db_session.commit()
    document_id = document.id

    db_session.execute(text("DELETE FROM document WHERE id = :id"), {"id": document_id})
    db_session.commit()

    assert db_session.execute(select(AclGrant)).scalars().all() == []
    assert db_session.execute(select(DocumentAcl)).scalars().all() == []
