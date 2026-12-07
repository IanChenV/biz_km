"""权限主体口径与文档侧生效集。

这里要守住的不是「算得对不对」一件事，而是**两侧算出的是同一个字符串**：
MySQL 用 (type, ref) 两列，Milvus 用一个字符串数组，检索 filter 又由 Python 拼。
任一处写成 `dept:12` 而另一处写成 `department:12`，结果不是报错而是查询恒空——
权限收得过紧时没人察觉，反过来就是越权。所以两侧都只允许走同一对函数。
"""

from __future__ import annotations

import pytest

from kb.db.models.acl import EVERYONE_REF, PRINCIPAL_REF_MAX_LENGTH
from kb.db.models.enums import AclLevel, AclSource, PrincipalType
from kb.services.acl import (
    AclEntry,
    AclTrigger,
    DocumentAclInput,
    effective_document_principals,
    needs_index_rewrite,
    parse_principal_ref,
    principal_ref,
    user_principal_refs,
)


def _refs(entries: tuple[AclEntry, ...]) -> tuple[str, ...]:
    return tuple(entry.ref for entry in entries)


def test_ref_format_is_stable_per_principal_type() -> None:
    assert principal_ref(PrincipalType.USER, 12) == "user:12"
    assert principal_ref(PrincipalType.DEPARTMENT, "34") == "department:34"
    assert principal_ref(PrincipalType.LABEL, 7) == "label:7"
    assert principal_ref(PrincipalType.EVERYONE) == f"everyone:{EVERYONE_REF}"


def test_ref_rejects_missing_or_bogus_identity() -> None:
    for kind in (PrincipalType.USER, PrincipalType.DEPARTMENT, PrincipalType.LABEL):
        with pytest.raises(ValueError, match="必须有标识"):
            principal_ref(kind, None)
        with pytest.raises(ValueError, match="必须有标识"):
            principal_ref(kind, "  ")

    with pytest.raises(ValueError, match="不接受标识"):
        principal_ref(PrincipalType.EVERYONE, "42")


def test_ref_length_is_bounded_by_column_width() -> None:
    """超长必须当场失败：落库时被截断，授权对象就变成另一个主体。"""
    with pytest.raises(ValueError, match="超长"):
        principal_ref(PrincipalType.LABEL, "x" * PRINCIPAL_REF_MAX_LENGTH)


def test_parse_roundtrips_every_buildable_ref() -> None:
    for kind, ref in (
        (PrincipalType.USER, "12"),
        (PrincipalType.DEPARTMENT, "34"),
        (PrincipalType.LABEL, "7"),
        (PrincipalType.EVERYONE, EVERYONE_REF),
    ):
        assert parse_principal_ref(principal_ref(kind, ref)) == (kind, ref)


def test_parse_rejects_foreign_strings() -> None:
    with pytest.raises(ValueError, match="分隔符"):
        parse_principal_ref("dept12")
    with pytest.raises(ValueError, match="未知的主体类型"):
        parse_principal_ref("department_group:12")


def test_public_document_expands_to_everyone_only() -> None:
    entries = effective_document_principals(
        DocumentAclInput(acl_level=AclLevel.PUBLIC, owner_user_id=9, owner_dept_id=3)
    )

    assert _refs(entries) == ("everyone:*",)
    assert entries[0].source == AclSource.LEVEL.value


def test_department_document_covers_dept_and_author() -> None:
    entries = effective_document_principals(
        DocumentAclInput(acl_level=AclLevel.DEPARTMENT, owner_user_id=9, owner_dept_id=3)
    )

    assert _refs(entries) == ("department:3", "user:9")


def test_missing_owner_dept_narrows_instead_of_widening() -> None:
    """归属部门为空（部门被撤销 / 历史数据）只能收到「仅作者」。

    兜底成全员是最省事的写法，也是把「撤销部门」变成一次静默公开的动作。
    """
    entries = effective_document_principals(
        DocumentAclInput(acl_level=AclLevel.DEPARTMENT, owner_user_id=9, owner_dept_id=None)
    )

    assert _refs(entries) == ("user:9",)


def test_private_document_is_author_only() -> None:
    entries = effective_document_principals(
        DocumentAclInput(acl_level=AclLevel.PRIVATE, owner_user_id=9, owner_dept_id=3)
    )

    assert _refs(entries) == ("user:9",)


def test_grants_are_additive_and_win_on_conflict() -> None:
    """档位给基线，授权做加法；同一主体两边都有时记为 GRANT。

    记成 LEVEL 的话，下次有人调档位会把管理员单独开的那条一并替换掉。
    """
    entries = effective_document_principals(
        DocumentAclInput(
            acl_level=AclLevel.DEPARTMENT,
            owner_user_id=9,
            owner_dept_id=3,
            grants=((PrincipalType.DEPARTMENT, "3"), (PrincipalType.LABEL, "7")),
        )
    )

    assert {(entry.ref, entry.source) for entry in entries} == {
        ("department:3", "grant"),
        ("user:9", "level"),
        ("label:7", "grant"),
    }
    assert _refs(entries) == tuple(sorted(_refs(entries))), "输出必须稳定，否则重算差异无法 diff"


def test_revoking_an_absent_grant_does_not_empty_the_document() -> None:
    """删一条不存在的授权不该让文档失去全部可见范围。"""
    entries = effective_document_principals(
        DocumentAclInput(acl_level=AclLevel.PRIVATE, owner_user_id=9)
    )
    assert _refs(entries) == ("user:9",)


def test_document_without_any_principal_fails_loudly() -> None:
    """零主体文档永远检索不到，那是数据错误，不是「安全默认」。"""
    with pytest.raises(ValueError, match="没有生效主体"):
        effective_document_principals(DocumentAclInput(acl_level=AclLevel.PRIVATE))


def test_both_sides_of_the_acl_use_the_same_strings() -> None:
    """本文件最重要的一条：文档侧与用户侧的标识必须能直接相交。

    模拟「部门 3 的文档」与「部门 3 的子部门 5 里的用户」：用户侧带上祖先链后
    必须命中，否则整条检索链路会静默返回空集。
    """
    document = effective_document_principals(
        DocumentAclInput(acl_level=AclLevel.DEPARTMENT, owner_user_id=9, owner_dept_id=3)
    )
    viewer = user_principal_refs(user_id=42, dept_ids=(5, 3, 1))

    assert set(_refs(document)) & set(viewer) == {"department:3"}


def test_label_membership_grants_access() -> None:
    document = effective_document_principals(
        DocumentAclInput(
            acl_level=AclLevel.PRIVATE,
            owner_user_id=9,
            grants=((PrincipalType.LABEL, "7"),),
        )
    )
    holder = user_principal_refs(user_id=42, label_ids=(7,))
    outsider = user_principal_refs(user_id=43, label_ids=(8,))

    assert set(_refs(document)) & set(holder) == {"label:7"}
    assert set(_refs(document)) & set(outsider) == set()


def test_every_org_change_is_cache_only_and_every_doc_change_rewrites_index() -> None:
    """触发点分类是本任务的核心决策：组织树变动不该触碰向量库。"""
    for trigger in (
        AclTrigger.DEPARTMENT_MOVED,
        AclTrigger.USER_MEMBERSHIP_CHANGED,
        AclTrigger.LABEL_MEMBERSHIP_CHANGED,
        AclTrigger.USER_LEFT,
    ):
        assert needs_index_rewrite(trigger) is False

    for trigger in (
        AclTrigger.DOCUMENT_LEVEL_CHANGED,
        AclTrigger.DOCUMENT_OWNER_DEPT_CHANGED,
        AclTrigger.GRANT_ADDED,
        AclTrigger.GRANT_REVOKED,
        AclTrigger.VERSION_ACTIVATED,
    ):
        assert needs_index_rewrite(trigger) is True


def test_trigger_classification_is_exhaustive() -> None:
    """新增触发点必须显式归类，漏一个就会静默走「不重算」那条最危险的分支。"""
    classified = {trigger for trigger in AclTrigger if needs_index_rewrite(trigger)} | {
        trigger for trigger in AclTrigger if not needs_index_rewrite(trigger)
    }

    assert classified == set(AclTrigger)
