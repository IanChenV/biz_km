"""`document_acl` 写入侧之一：算出来的集合本身对不对。

`materialize_document_acl` 的回归分三个文件，按**失效形状**而不是按函数切——这一层失守的形状
全部是不报错的那一类，混在一起读就看不出各自在防什么：

| 文件 | 防的形状 |
|---|---|
| 本文件 | 集合算错：少一条主体那个人永久召不回，多一条就是撤销不生效 / 越权可见 |
| `..._repair.py` | 不可重放：整批重建换掉 `id` 与 `created_at`，脏行不自愈，行序由存储决定 |
| `..._guards.py` | 守卫晚于第一条写：报了 409 但已经删了半批；租户谓词缺失 |

本文件三条口径：

1. **落库的 `(类型, 标识, 来源)` 三元组逐字断，不写「至少包含」。** 「至少」挡不住多算——
   而多算才是危险方向（那一串进了 Milvus 的 ARRAY，别人就能召回）。
2. **读写两侧必须是同一批串。** `test_the_reader_agrees_with_the_writer` 直接拿
   `read_acl_index_state` 读回物化的返回值比：两侧分叉时索引照写、检索表达式查不出，
   而两边各自的测试都绿（拼法分叉的完整推理在 `principals.py` 的 docstring）。
3. **空集是处置、不是错误。** 部门撤销 + 作者也没了 ⇒ `emptied`，清表交给 `delete_by_document`。
   把它当错误会让一次收窄烧光 `max_attempts`；把「拼串函数被改坏」当空集则会摘掉整篇文档的索引。
   所以分辨依据是 `NO_PRINCIPAL_REASON` 前缀，而不是裸 `except ValueError`。

"""

from __future__ import annotations

import pytest
from sqlalchemy import text as raw_sql
from sqlalchemy.orm import Session

from acl_materialize_support import (
    CLOCK,
    LATER,
    acl_rows,
    grant_row,
    seed_document,
)
from kb.core.errors import ConflictError
from kb.db.models.enums import AclLevel, PrincipalType
from kb.services.acl import index_state as ix
from kb.services.acl.materialize import materialize_document_acl

# --- 三档、有无归属部门、有无授权：集合逐字 ------------------------------------


def test_department_document_materialises_dept_and_author(db_session: Session) -> None:
    tenant, _kb, document, author, dept = seed_document(db_session)

    result = materialize_document_acl(
        db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK
    )

    assert acl_rows(db_session, document.id) == [
        ("department", str(dept.id), "level"),
        ("user", str(author.id), "level"),
    ]
    assert result.principals == (f"department:{dept.id}", f"user:{author.id}")
    assert result.emptied is False
    assert result.rows_written == 2 and result.rows_deleted == 0


def test_public_document_materialises_everyone_only(db_session: Session) -> None:
    tenant, _kb, document, _author, _dept = seed_document(db_session, level=AclLevel.PUBLIC)

    result = materialize_document_acl(
        db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK
    )

    assert acl_rows(db_session, document.id) == [("everyone", "*", "level")]
    assert result.principals == ("everyone:*",)


def test_private_document_materialises_the_author_only(db_session: Session) -> None:
    tenant, _kb, document, author, dept = seed_document(db_session, level=AclLevel.PRIVATE)

    materialize_document_acl(db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK)

    assert acl_rows(db_session, document.id) == [("user", str(author.id), "level")]
    # 归属部门存在但不进集合：private 的含义就是「不给部门」
    assert dept.id is not None


def test_a_department_document_without_dept_narrows_to_the_author(
    db_session: Session,
) -> None:
    """部门被撤销（`owner_dept_id` 置空）时收敛到「仅作者」，不兜底成全员。"""
    tenant, _kb, document, author, _dept = seed_document(db_session, with_dept=False)

    materialize_document_acl(db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK)

    assert acl_rows(db_session, document.id) == [("user", str(author.id), "level")]


def test_explicit_grants_are_materialised_next_to_the_level_rows(
    db_session: Session,
) -> None:
    """授权与基线并存时三形都在，且各带自己的来源。

    落库序按主体串升序（`effective_document_principals` 排过），不是插入序——断言写字面三元组
    列表就顺带钉住了这一点：乱序不影响集合，但影响「两轮之间行序可比」这类对账读法。
    """
    tenant, _kb, document, author, _dept = seed_document(db_session, level=AclLevel.PRIVATE)
    grant_row(db_session, tenant.id, document.id, PrincipalType.LABEL.value, "7")
    grant_row(db_session, tenant.id, document.id, PrincipalType.DEPARTMENT.value, "99")

    materialize_document_acl(db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK)

    assert acl_rows(db_session, document.id) == [
        ("department", "99", "grant"),
        ("label", "7", "grant"),
        ("user", str(author.id), "level"),
    ]


def test_a_principal_from_both_sides_is_recorded_as_a_grant(db_session: Session) -> None:
    """档位基线与显式授权撞在同一主体上时记 GRANT。

    记成 LEVEL 的那一侧才是错的：下一次改档位会按「基线整批重算」把它换掉，管理员单开的那条形
    就此消失，而没有任何一行日志指向那次改档。
    """
    tenant, _kb, document, author, dept = seed_document(db_session)
    grant_row(db_session, tenant.id, document.id, PrincipalType.DEPARTMENT.value, str(dept.id))

    materialize_document_acl(db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK)

    assert acl_rows(db_session, document.id) == [
        ("department", str(dept.id), "grant"),
        ("user", str(author.id), "level"),
    ]


def test_a_public_document_still_keeps_its_explicit_grants(db_session: Session) -> None:
    """授权是加法：PUBLIC 已经涵盖所有人，那条形仍要留痕，否则撤销时无从还原。"""
    tenant, _kb, document, _author, _dept = seed_document(db_session, level=AclLevel.PUBLIC)
    grant_row(db_session, tenant.id, document.id, PrincipalType.LABEL.value, "7")

    materialize_document_acl(db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK)

    assert acl_rows(db_session, document.id) == [
        ("everyone", "*", "level"),
        ("label", "7", "grant"),
    ]


def test_granting_the_author_explicitly_collapses_to_one_row(db_session: Session) -> None:
    """同一主体的两种来源折叠成一行，而不是撞 `uq_document_acl_document_principal`。

    撞了就是 INSERT 期 `IntegrityError`（500），而它语义上完全合法。
    """
    tenant, _kb, document, author, _dept = seed_document(db_session, level=AclLevel.PRIVATE)
    grant_row(db_session, tenant.id, document.id, PrincipalType.USER.value, str(author.id))

    materialize_document_acl(db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK)

    assert acl_rows(db_session, document.id) == [("user", str(author.id), "grant")]


# --- 空集：清表而不是报错 ----------------------------------------------------


def test_a_document_without_principals_is_emptied_not_rejected(db_session: Session) -> None:
    """档位不是 PUBLIC、作者与归属部门都为空、无授权 = 无人可见。

    这是 fail-closed 收窄的合法结果，不是数据错误。报 409 的实现看起来更「安全」，实际后果是把
    一篇已经无人可见的文档永久停在旧主体集上——索引里那批行照样能被召回，而没人会去修它。
    """
    tenant, _kb, document, _author, _dept = seed_document(db_session)
    grant_row(db_session, tenant.id, document.id, PrincipalType.DEPARTMENT.value, "99")
    db_session.execute(raw_sql("DELETE FROM acl_grant"))
    db_session.execute(
        raw_sql("UPDATE document SET created_by = NULL, owner_dept_id = NULL WHERE id = :d"),
        {"d": document.id},
    )
    db_session.flush()

    result = materialize_document_acl(
        db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK
    )

    assert result.emptied is True
    assert result.principals == ()
    assert result.acl_version is None
    assert acl_rows(db_session, document.id) == []


def test_emptying_a_document_drops_the_rows_it_had(db_session: Session) -> None:
    tenant, _kb, document, _author, _dept = seed_document(db_session)

    first = materialize_document_acl(
        db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK
    )
    db_session.execute(raw_sql("DELETE FROM acl_grant"))
    db_session.execute(
        raw_sql("UPDATE document SET created_by = NULL, owner_dept_id = NULL WHERE id = :d"),
        {"d": document.id},
    )
    db_session.flush()

    second = materialize_document_acl(
        db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK
    )

    assert first.rows_written == 2
    assert second.emptied is True
    assert second.rows_deleted == 2
    assert acl_rows(db_session, document.id) == []


def test_a_broken_ref_builder_is_not_mistaken_for_the_empty_set(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """空集与「拼串函数被改坏」必须分开，两种误判的代价不对称。

    把后者当空集 → 摘掉整篇文档的索引行（用户视角是文档凭空消失）；把前者当错误 → 一个正常作业
    烧光重试预算。`_resolve` 靠 `NO_PRINCIPAL_REASON` 前缀分辨，所以这里让被 patch 的入口抛一句
    **别的** `ValueError`，它必须原样穿出、不走 emptied、不落任何写入。

    patch 的是 `_resolve` 调的那个名字，不是 `principals.principal_ref`——后者被
    `effective_document_principals` 在自己模块里查全局名，从 materialize 这边改它不会生效，
    测试会以「DID NOT RAISE」而不是「分支写错了」的姿态红，很容易把人引去改错的那一侧。
    """
    from kb.services.acl import materialize as mz

    tenant, _kb, document, _author, _dept = seed_document(db_session)

    def _broken(_inp: object) -> tuple:
        raise ValueError("拼串函数被改坏了")

    monkeypatch.setattr(mz, "effective_document_principals", _broken)

    with pytest.raises(ValueError, match="拼串函数被改坏") as caught:
        materialize_document_acl(
            db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK
        )

    assert not isinstance(caught.value, ConflictError)
    assert acl_rows(db_session, document.id) == []


def test_the_sentinel_the_writer_matches_is_the_one_the_raiser_emits(
    db_session: Session,
) -> None:
    """上一件的对照半边：真的空集报错必须**命中**那个前缀，否则 emptied 分支永远走不到。

    单看 `test_a_document_without_principals_is_emptied_not_rejected` 已经能抓到（它会拿到 409
    而不是 emptied），但那条红的时候指向的是「空集处置」，看不出真正坏的是那句常量。这里直接把
    raise 与 startswith 接起来跑，报的是「哨件不匹配」。
    """
    from kb.services.acl import NO_PRINCIPAL_REASON
    from kb.services.acl.principals import DocumentAclInput, effective_document_principals

    with pytest.raises(ValueError) as caught:
        effective_document_principals(DocumentAclInput(acl_level=AclLevel.PRIVATE))

    assert str(caught.value).startswith(NO_PRINCIPAL_REASON)


# --- 读写两侧对齐 -----------------------------------------------------------


def test_the_reader_agrees_with_the_writer(db_session: Session) -> None:
    """本文件最重要的一条：`read_acl_index_state` 读回的必须等于物化的返回值。

    两侧都各自测过、各自都绿，而分叉的后果是「索引写得进、表达式查不出」——那篇文档对所有人
    静默失踪。只有把它们接起来跑才能测到，这也是 P3-3 主链路用例的前置。
    """
    tenant, _kb, document, _author, _dept = seed_document(db_session)
    grant_row(db_session, tenant.id, document.id, PrincipalType.LABEL.value, "7")

    result = materialize_document_acl(
        db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK
    )
    read_back = ix.read_acl_index_state(db_session, tenant_id=tenant.id, document_id=document.id)

    assert read_back.principals == result.principals
    assert read_back.acl_version == result.acl_version
    assert result.acl_version is not None


def test_an_unchanged_set_keeps_the_version_across_a_real_round(db_session: Session) -> None:
    """内容指纹让「没变就不重写」成立：连跑两轮，第二轮的 `acl_version` 与第一轮逐字相同。

    按「条数 + max(updated_at)」算版本的实现会在这里红——它对齐写照样抬时间戳吗？不抬
    （零写入），但一次 source 翻面就抬。所以真正区分两套实现的是下面那条。
    """
    tenant, _kb, document, _author, _dept = seed_document(db_session)

    first = materialize_document_acl(
        db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK
    )
    second = materialize_document_acl(
        db_session, tenant_id=tenant.id, document_id=document.id, now=LATER
    )

    assert first.acl_version == second.acl_version


def test_a_source_flip_keeps_the_version_while_moving_the_clock(db_session: Session) -> None:
    """集合一字未改、`updated_at` 动了、source 也动了——版本必须不动。

    这条是「为什么不用行活动量算版本」的实证：按 `max(updated_at)` 的实现在这里红，
    代价是一次无谓的整版索引重写，而它看起来完全像一次正常的权限变更。
    """
    tenant, _kb, document, author, _dept = seed_document(db_session, level=AclLevel.PRIVATE)
    before = materialize_document_acl(
        db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK
    )

    grant_row(db_session, tenant.id, document.id, PrincipalType.USER.value, str(author.id))
    after = materialize_document_acl(
        db_session, tenant_id=tenant.id, document_id=document.id, now=LATER
    )

    assert after.principals == before.principals
    assert after.acl_version == before.acl_version
    assert acl_rows(db_session, document.id) == [("user", str(author.id), "grant")]


def test_revoking_and_regranting_restores_the_exact_version(db_session: Session) -> None:
    """版本是集合的函数，不是「第几轮」：撤销再补回来，指纹回到原来那个数。

    时间序版本做不到这件事——而 `plan_vector_sync` 的等值比较正是靠「回到同一个数」来判定
    「索引里那批行不必重写」。
    """
    tenant, _kb, document, author, _dept = seed_document(db_session, level=AclLevel.PRIVATE)
    grant = grant_row(db_session, tenant.id, document.id, PrincipalType.LABEL.value, "7")
    before = materialize_document_acl(
        db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK
    )

    db_session.delete(grant)
    db_session.flush()
    middle = materialize_document_acl(
        db_session, tenant_id=tenant.id, document_id=document.id, now=LATER
    )
    grant_row(db_session, tenant.id, document.id, PrincipalType.LABEL.value, "7")
    after = materialize_document_acl(
        db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK
    )

    assert middle.acl_version != before.acl_version
    assert after.acl_version == before.acl_version
    assert author.id is not None
