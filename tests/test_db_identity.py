"""身份域：唯一约束、闭包子树、离职墓碑。

这些是 P7 权限判定的地基，写错的表现是「越权可见」或「本人看不到自己的文档」，
运行时都不会报错，因此全部用约束与查询断言钉住。

标题里**曾经**还有「外部身份映射」一项，对应 `external_identity` 那两条用例（平台作用域
唯一、union_id 不建全局唯一）。表已随 `migrations/versions/0006_im_layer_removed` DROP，
两条用例一起删除——它们没有可钉的对象了，与上面那条顶替（userid 唯一键换成 username 唯一键）
是两件事：**有替代物的才顶替，没有替代物的就删掉**。
"""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from factories import build_closure, make_department, make_tenant, make_user
from kb.core.crypto import digest_phone, phone_last4
from kb.db.models.enums import UserStatus
from kb.db.models.identity import (
    DepartmentClosure,
    DepartmentMembership,
    User,
)


def test_tenant_slug_is_unique(db_session) -> None:
    make_tenant(db_session)

    with pytest.raises(IntegrityError):
        make_tenant(db_session, slug="acme")


def test_username_is_unique_within_tenant(db_session) -> None:
    """`(tenant_id, username)` 是自建登录唯一的键，因此它必须有闸。

    这一发**顶替**的是 `test_wecom_userid_is_unique_within_tenant`（同一形状，只是列换成已作废的
    外部 userid）。顶替而不是删除的理由：`uq_user_tenant_username` 此前**没有任何用例钉过**——
    它一直是兜底，被钉的那条是外部 userid 唯一键。列撤掉后若只删不补，全仓就再没有一条用例
    知道「同租户重名要拦、跨租户重名要放行」，而步 B' 的登录端点正建在这条上。
    两档都要判：只判撞会放过「约束写成全局唯一」，那等于把多租户合并成一个命名空间。
    """
    first = make_tenant(db_session, slug="a")
    second = make_tenant(db_session, slug="b")
    make_user(db_session, first, "zhangsan")

    make_user(db_session, second, "zhangsan")
    with pytest.raises(IntegrityError):
        make_user(db_session, first, "zhangsan")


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
    root = make_department(db_session, tenant, "根部门")
    tech = make_department(db_session, tenant, "技术部", parent=root)
    backend = make_department(db_session, tenant, "后端组", parent=tech)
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
    root = make_department(db_session, tenant, "根")
    tech = make_department(db_session, tenant, "技术", parent=root)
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
    root = make_department(db_session, tenant, "根")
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
