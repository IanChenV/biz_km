"""身份域：唯一约束、闭包子树、离职墓碑、外部身份映射。

这些是 P7 权限判定的地基，写错的表现是「越权可见」或「本人看不到自己的文档」，
运行时都不会报错，因此全部用约束与查询断言钉住。
"""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from factories import build_closure, make_department, make_tenant, make_user
from kb.core.crypto import digest_phone, phone_last4
from kb.db.models.enums import Platform, UserStatus
from kb.db.models.identity import (
    DepartmentClosure,
    DepartmentMembership,
    ExternalIdentity,
    User,
)


def test_tenant_slug_is_unique(db_session) -> None:
    make_tenant(db_session)

    with pytest.raises(IntegrityError):
        make_tenant(db_session, slug="acme")


def test_wecom_userid_is_unique_within_tenant(db_session) -> None:
    first = make_tenant(db_session, slug="a")
    second = make_tenant(db_session, slug="b")
    make_user(db_session, first, "u1", wecom_userid="zhangsan")

    # 不同租户下同名 userid 合法，同租户重复必须拦
    make_user(db_session, second, "u1", wecom_userid="zhangsan")
    with pytest.raises(IntegrityError):
        make_user(db_session, first, "u2", wecom_userid="zhangsan")


def test_phone_is_stored_as_digest_only(db_session) -> None:
    tenant = make_tenant(db_session)
    phone = "13800001234"
    make_user(
        db_session,
        tenant,
        "u1",
        phone_digest=digest_phone(phone, "test-pepper"),
        phone_last4=phone_last4(phone),
    )
    db_session.commit()

    raw = db_session.execute(select(User)).scalars().all()[0]
    assert raw.phone_digest and phone not in raw.phone_digest
    assert raw.phone_last4 == "1234"
    # 明文列一旦被人顺手加回模型，这条会红
    assert not hasattr(raw, "phone")


def test_missing_pepper_fails_loudly() -> None:
    with pytest.raises(RuntimeError, match="PII_HASH_PEPPER"):
        digest_phone("13800001234", "")


def test_phone_normalization_is_format_insensitive() -> None:
    assert digest_phone("+86 138-0000-1234", "p") == digest_phone("13800001234", "p")


def test_closure_answers_subtree_membership_in_one_query(db_session) -> None:
    tenant = make_tenant(db_session)
    root = make_department(db_session, tenant, 1, "根部门")
    tech = make_department(db_session, tenant, 2, "技术部", parent=root)
    backend = make_department(db_session, tenant, 3, "后端组", parent=tech)
    build_closure(db_session, root, [])
    build_closure(db_session, tech, [root])
    build_closure(db_session, backend, [tech, root])
    db_session.commit()

    # 「后端组的人」属于技术部子树，也属于根部门子树
    hits = set(
        db_session.execute(
            select(DepartmentClosure.descendant_id).where(DepartmentClosure.ancestor_id == tech.id)
        ).scalars()
    )
    assert hits == {tech.id, backend.id}
    root_hits = set(
        db_session.execute(
            select(DepartmentClosure.descendant_id).where(DepartmentClosure.ancestor_id == root.id)
        ).scalars()
    )
    assert root_hits == {root.id, tech.id, backend.id}


def test_department_deletion_removes_closure_rows(db_session) -> None:
    """部门裁撤后残留闭包行会让「已不存在的部门」继续授权，必须级联清掉。"""
    tenant = make_tenant(db_session)
    root = make_department(db_session, tenant, 1, "根")
    tech = make_department(db_session, tenant, 2, "技术", parent=root)
    build_closure(db_session, root, [])
    build_closure(db_session, tech, [root])
    db_session.commit()

    db_session.delete(tech)
    db_session.commit()

    stale = (
        db_session.execute(
            select(DepartmentClosure).where(
                DepartmentClosure.descendant_id == tech.id, DepartmentClosure.ancestor_id == tech.id
            )
        )
        .scalars()
        .all()
    )
    assert stale == []
    remaining = set(db_session.execute(select(DepartmentClosure.descendant_id)).scalars())
    assert remaining == {root.id}


def test_closure_rejects_duplicate_pairs(db_session) -> None:
    tenant = make_tenant(db_session)
    root = make_department(db_session, tenant, 1, "根")
    build_closure(db_session, root, [])
    db_session.commit()

    # 带上 tenant_id，否则报的是「隔离键缺失」而不是「重复边」，测试就成了假绿
    db_session.add(
        DepartmentClosure(tenant_id=tenant.id, ancestor_id=root.id, descendant_id=root.id, depth=0)
    )
    with pytest.raises(IntegrityError):
        db_session.commit()


def test_membership_requires_existing_department(db_session) -> None:
    tenant = make_tenant(db_session)
    user = make_user(db_session, tenant, "u1")

    db_session.add(DepartmentMembership(tenant_id=tenant.id, user_id=user.id, department_id=999))
    with pytest.raises(IntegrityError):
        db_session.commit()


def test_departed_user_is_tombstoned_not_deleted(db_session) -> None:
    tenant = make_tenant(db_session)
    user = make_user(db_session, tenant, "u1", status=UserStatus.LEFT.value)
    db_session.commit()

    # 离职语义是 status=left + deleted_at，行必须还在（历史文档的权限要回溯）
    assert db_session.get(User, user.id) is not None
    assert user.status == "left"


def test_external_identity_scope_is_platform_specific(db_session) -> None:
    tenant = make_tenant(db_session)
    user = make_user(db_session, tenant, "u1")

    db_session.add(
        ExternalIdentity(
            tenant_id=tenant.id,
            platform=Platform.WECOM.value,
            corp_id="corp1",
            external_user_id="same-id",
            user_id=user.id,
        )
    )
    db_session.flush()

    # 不同平台出现相同 external_user_id 是常态，不能互相顶掉
    db_session.add(
        ExternalIdentity(
            tenant_id=tenant.id,
            platform=Platform.DINGTALK.value,
            corp_id="corp1",
            external_user_id="same-id",
            user_id=user.id,
        )
    )
    db_session.flush()

    with pytest.raises(IntegrityError):
        db_session.add(
            ExternalIdentity(
                tenant_id=tenant.id,
                platform=Platform.WECOM.value,
                corp_id="corp1",
                external_user_id="same-id",
                user_id=user.id,
            )
        )
        # add() 只进 identity map，不发 INSERT；不 flush 就等于什么都没测
        db_session.flush()


def test_union_id_is_not_globally_unique(db_session) -> None:
    """union_id 跨平台不可合并，因此不建全局唯一约束。"""
    tenant = make_tenant(db_session)
    user = make_user(db_session, tenant, "u1")

    for platform in (Platform.WECOM.value, Platform.FEISHU.value):
        db_session.add(
            ExternalIdentity(
                tenant_id=tenant.id,
                platform=platform,
                corp_id="corp1",
                external_user_id=f"{platform}-u",
                union_id="shared-union",
                user_id=user.id,
            )
        )
    db_session.flush()
