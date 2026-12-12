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


def test_the_integer_spelling_and_the_string_spelling_are_one_principal() -> None:
    """两侧的来源天然不同：文档侧从 `document.owner_dept_id` 拿到 int，读侧从库里取回 str。

    两种写法必须落进同一个串。落成两个串就是同一个部门的两个主体，后果不是报错而是
    **一半文档能召回、另一半不能**——`acl_version` 也分裂成两个，重算闸看不出这里少了什么。
    """
    assert principal_ref(PrincipalType.DEPARTMENT, 42) == principal_ref(
        PrincipalType.DEPARTMENT, "42"
    )
    assert (
        principal_ref(PrincipalType.LABEL, 7)
        == principal_ref(PrincipalType.LABEL, "7")
        == "label:7"
    )


def test_a_leading_zero_collapses_onto_the_same_principal() -> None:
    """`"007"` 与 `"7"` 是同一个主体，所以在这里就归一，而不是各留一串。

    归一而不是拒收是刻意的：库里躺着一行 `007` 时拒收会让**整篇文档**的索引同步报 409
    （`read_acl_index_state` 一条读不懂就整体冲突），而 `007` 的语义毫无歧义——就是 id 7。
    归一之后下一轮重算把两行并成一行，脏写法自愈；拒收只是把自愈换成停摆。
    """
    assert principal_ref(PrincipalType.LABEL, "007") == "label:7"
    assert principal_ref(PrincipalType.USER, "0" * 3 + "7") == "user:7"


@pytest.mark.parametrize(
    "ref",
    [
        pytest.param("finance-only", id="slug"),
        pytest.param("7 ", id="trailing-space"),
        pytest.param(" 7", id="leading-space"),
        pytest.param("7.0", id="decimal"),
        pytest.param("0x7", id="hex"),
        # 码位写法：字面的全角 / 阿拉伯-印度数字在源码里与 ASCII 数字几乎看不出区别，
        # 而这条用例存在的理由正是「它们看起来像数字」。ruff 的 RUF001 也会把它们报成
        # 易混淆字符——同一件事，工具和人都在这里替对方把关
        pytest.param("\u0667", id="arabic-indic-digit"),
        pytest.param("\uff11\uff12", id="full-width-digits"),
        pytest.param("user:7", id="already-composed"),
    ],
)
def test_a_non_numeric_identity_is_refused_even_when_short_enough(ref: str) -> None:
    """长度没超也要拒。

    收紧最容易被写错的样子是「长度闸门顺手放行一切」——`"finance-only"` 只有 12 个字符，
    按旧实现完全合规，能物化、能进 Milvus 的 ARRAY，而查询侧展开出来的永远是
    `label:<数字 id>`，于是这篇文档对所有人静默失踪。后两条挡的是 `str.isdigit()`：
    它对全角与阿拉伯-印度数字返回 True，而 `vectorstore/filters.py` 的白名单不认，
    放过一次就是在表达式那侧换一个更晚、更难归因的错。
    """
    with pytest.raises(ValueError, match="必须是数值 id"):
        principal_ref(PrincipalType.LABEL, ref)


@pytest.mark.parametrize(
    "ref",
    [
        pytest.param(0, id="int-zero"),
        pytest.param("0", id="str-zero"),
        pytest.param("00", id="padded-zero"),
        pytest.param(-3, id="negative"),
    ],
)
def test_a_non_positive_identity_is_refused(ref: int | str) -> None:
    """`0` 与负数不是「查不到」而是「查错人」：库里自增 id 从 1 起，它们没有对应主体。"""
    with pytest.raises(ValueError, match="必须是正整数"):
        principal_ref(PrincipalType.USER, ref)


def test_a_bool_identity_is_refused_before_it_silently_becomes_user_one() -> None:
    """`bool` 是 `int` 的子类：不挡就会把 `True` 拼成 `user:1`，一个合法而错误的主体。

    与 `workers/handlers.py:require_job_id` 同一口径——这里要分的不是「哪个数」而是「谁」。
    """
    with pytest.raises(ValueError, match="必须是数值 id"):
        principal_ref(PrincipalType.USER, True)


def test_ref_length_is_bounded_by_column_width() -> None:
    """超长必须当场失败：落库时被截断，授权对象就变成另一个主体。

    输入必须是**数值**串：收紧后 `"x" * MAX` 会以「不是数值 id」报错，`match="超长"`
    照样通过——那是在错的分支上绿，长度闸门根本没被碰到。
    """
    with pytest.raises(ValueError, match="超长"):
        principal_ref(PrincipalType.LABEL, "1" * PRINCIPAL_REF_MAX_LENGTH)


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
