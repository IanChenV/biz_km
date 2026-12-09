"""`document_acl` 写入侧之二：重放与自愈。

分文件理由见 `test_services_acl_materialize.py` 的表格。本文件管的是「同一份库再跑一次会怎样」，
三种坏法都不报错：

1. **对齐写不是先删再插。** 保住 `id` 与 `created_at` 是审计要求（「这条授权何时建立」），也是
   「通讯录没变的文档真的零写入」的唯一实现方式。幂等靠 `rows_written / rows_deleted` 两个数断，
   不靠 `updated_at`（那会被 ORM 的 onupdate 悄悄抬）。
2. **脏行要修好，不要停摆。** 库里躺着一行 slug、`ghost` 类型或 `"007"` 时物化必须收敛它——本模块
   是这张表**唯一**的修复入口，在这里报错等于让那篇文档的权限永久停在脏状态上。与读侧
   （`index_state` 一条读不懂就整体 409）刻意相反，两侧的理由都在 `materialize` 的模块 docstring。
3. **顺序不能交给存储。** 最后那组是结构断言：SQLite 上 `id` 就是 rowid，删掉 `order_by` 本文件
   全绿（实测过），而它的两个真库后果——409 报「第几条」的编号、`"007"` 与 `"7"` 撞成一条时
   谁留下——都只在 InnoDB 上出现。证不了行为就钉结构，与 `test_db_acl.py` 的
   `test_check_constraint_reaches_mysql_ddl` 同一先例。

"""

from __future__ import annotations

import pathlib

import pytest
from sqlalchemy import text as raw_sql
from sqlalchemy.orm import Session

from acl_materialize_support import (
    CLOCK,
    LATER,
    acl_ids,
    acl_rows,
    grant_row,
    plant_acl_row,
    row_created_at,
    seed_document,
)
from kb.db.models.enums import AclLevel, AclSource, PrincipalType
from kb.services.acl import materialize
from kb.services.acl.materialize import materialize_document_acl

# --- 幂等与账目 --------------------------------------------------------------


def test_a_second_round_writes_nothing(db_session: Session) -> None:
    """通讯录没变的文档必须真的零写入，否则每轮同步都在重写整张表。"""
    tenant, _kb, document, _author, _dept = seed_document(db_session)

    materialize_document_acl(db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK)
    second = materialize_document_acl(
        db_session, tenant_id=tenant.id, document_id=document.id, now=LATER
    )

    assert (second.rows_written, second.rows_deleted) == (0, 0)


def test_a_second_round_leaves_the_clock_and_the_ids_alone(db_session: Session) -> None:
    """`created_at` 与主键都得留住：审计要答得出「这条授权何时建立」。

    上一条断的是 `rows_written == 0`，而那个数是**实现自己报的**——把 `to_insert` 算错、把 flush
    前的行数当账目，都能让它报 0 而实际重建了行。id 与 `created_at` 是从库里读回来的外部事实，
    报不了假，所以对齐写这件事真正被钉在这里而不是上一条。
    """
    tenant, _kb, document, _author, _dept = seed_document(db_session)

    first = materialize_document_acl(
        db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK
    )
    before_ids = acl_ids(db_session, document.id)
    before_created = row_created_at(db_session, before_ids[0])

    second = materialize_document_acl(
        db_session, tenant_id=tenant.id, document_id=document.id, now=LATER
    )

    assert second.rows_written == 0
    assert acl_ids(db_session, document.id) == before_ids
    assert row_created_at(db_session, before_ids[0]) == before_created
    assert first.rows_written == 2


def test_changing_the_level_retags_the_row_without_replacing_it(db_session: Session) -> None:
    """档位从 DEPARTMENT 改成 PRIVATE：部门那行消失、作者那行留下且不换 id。

    「只有来源或写法变了」走 UPDATE 是这条的同一机制——换 id 等于把一条授权的历史抹掉。
    """
    tenant, _kb, document, author, dept = seed_document(db_session)
    materialize_document_acl(db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK)
    author_id_before = [
        i
        for i, (k, _r, _s) in zip(
            acl_ids(db_session, document.id), acl_rows(db_session, document.id), strict=True
        )
        if k == "user"
    ]

    db_session.execute(
        raw_sql("UPDATE document SET acl_level = 'private' WHERE id = :d"), {"d": document.id}
    )
    db_session.flush()
    result = materialize_document_acl(
        db_session, tenant_id=tenant.id, document_id=document.id, now=LATER
    )

    assert acl_rows(db_session, document.id) == [("user", str(author.id), "level")]
    assert acl_ids(db_session, document.id) == author_id_before
    assert (result.rows_written, result.rows_deleted) == (0, 1)
    assert dept.id is not None


def test_a_source_flip_is_an_update_not_a_rebuild(db_session: Session) -> None:
    """显式授权盖住基线：同一主体的 source 从 level 变 grant，只改那一列。

    断的是 `rows_written == 1` 且 id 不变、`created_at` 不变。写成 delete + insert 的实现
    会把 `rows_written` 记成 1 而 id 变了——所以 id 才是这条用例的落点，计数不是。
    """
    tenant, _kb, document, author, dept = seed_document(db_session, level=AclLevel.PRIVATE)
    materialize_document_acl(db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK)
    before = acl_ids(db_session, document.id)[0]
    before_created = row_created_at(db_session, before)

    grant_row(db_session, tenant.id, document.id, PrincipalType.USER.value, str(author.id))
    result = materialize_document_acl(
        db_session, tenant_id=tenant.id, document_id=document.id, now=LATER
    )

    assert acl_rows(db_session, document.id) == [("user", str(author.id), "grant")]
    assert acl_ids(db_session, document.id) == [before]
    assert row_created_at(db_session, before) == before_created
    assert (result.rows_written, result.rows_deleted) == (1, 0)
    assert dept.id is not None


def test_revoking_a_grant_drops_exactly_that_row(db_session: Session) -> None:
    """撤销 = 删 `acl_grant` 行，下一轮自动收权。这是本模块存在的核心理由。

    它同时是「不需要也没人维护『同步删 document_acl』」这句口径的实证：删完 grant 之后没有任何
    代码碰过本表，行照样少了。
    """
    tenant, _kb, document, author, _dept = seed_document(db_session, level=AclLevel.PRIVATE)
    grant = grant_row(db_session, tenant.id, document.id, PrincipalType.LABEL.value, "7")
    materialize_document_acl(db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK)
    assert acl_rows(db_session, document.id) == [
        ("label", "7", "grant"),
        ("user", str(author.id), "level"),
    ]

    db_session.delete(grant)
    db_session.flush()
    result = materialize_document_acl(
        db_session, tenant_id=tenant.id, document_id=document.id, now=LATER
    )

    assert acl_rows(db_session, document.id) == [("user", str(author.id), "level")]
    assert (result.rows_written, result.rows_deleted) == (0, 1)


# --- 脏行自愈 ---------------------------------------------------------------


def test_a_slug_shaped_row_is_dropped_instead_of_parking_the_round(
    db_session: Session,
) -> None:
    """收紧后 slug 永远召不回（`principal_ref` 拒它）。留在本表里没有任何用处。

    与读侧刻意相反：`read_acl_index_state` 遇到它报 409（丢一条会让索引集比 MySQL 小而被指纹
    洗白），这里删掉它（本模块是修复入口，报错等于让文档权限永久停在脏状态）。
    """
    tenant, _kb, document, author, _dept = seed_document(db_session, level=AclLevel.PRIVATE)
    materialize_document_acl(db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK)
    plant_acl_row(
        db_session,
        tenant_id=tenant.id,
        document_id=document.id,
        principal_type=PrincipalType.LABEL.value,
        principal_ref="finance-only",
        source=AclSource.GRANT.value,
    )

    result = materialize_document_acl(
        db_session, tenant_id=tenant.id, document_id=document.id, now=LATER
    )

    assert acl_rows(db_session, document.id) == [("user", str(author.id), "level")]
    # 先跑一轮把「有主的那行」建立起来，这一轮才是纯收权：写 0 删 1
    assert (result.rows_written, result.rows_deleted) == (0, 1)


def test_a_valid_shaped_but_unbacked_grant_row_is_also_dropped(
    db_session: Session,
) -> None:
    """形状合规但 `acl_grant` 里没有支撑的一行，照样收掉——这才是裁决 4 的落点。

    与上一件的区别是它**不是**脏数据：`label:7` 完全合法，读侧能拼能进 ARRAY，所以除本模块之外
    没有任何一处会发现它。它正是「删了 `acl_grant` 但没人删 `document_acl`」那个越权残留——如果
    删除谓词按 `source` 分批（旧的口径），这一行是 grant 就永远删不到，撤销静默失效。
    """
    tenant, _kb, document, author, _dept = seed_document(db_session, level=AclLevel.PRIVATE)
    materialize_document_acl(db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK)
    plant_acl_row(
        db_session,
        tenant_id=tenant.id,
        document_id=document.id,
        principal_type=PrincipalType.LABEL.value,
        principal_ref="7",
        source=AclSource.GRANT.value,
    )

    result = materialize_document_acl(
        db_session, tenant_id=tenant.id, document_id=document.id, now=LATER
    )

    assert acl_rows(db_session, document.id) == [("user", str(author.id), "level")]
    assert (result.rows_written, result.rows_deleted) == (0, 1)


def test_an_unknown_principal_type_row_is_dropped(db_session: Session) -> None:
    """`team` 这类被删掉的枚举成员留下的行同样收掉。

    整实体加载会在这里抛裸 `LookupError`——本文件所有读都走 CAST，这条就是那个口径的探测器。
    """
    tenant, _kb, document, author, _dept = seed_document(db_session, level=AclLevel.PRIVATE)
    plant_acl_row(
        db_session,
        tenant_id=tenant.id,
        document_id=document.id,
        principal_type="team",
        principal_ref="7",
    )

    materialize_document_acl(db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK)

    assert acl_rows(db_session, document.id) == [("user", str(author.id), "level")]


def test_two_spellings_of_one_principal_collapse_onto_the_earliest_row(
    db_session: Session,
) -> None:
    """`"007"` 与 `"7"` 是同一个主体，必须并成一行，且活下来的那行改成规范写法。

    两串就是两个主体：同部门的一半文档能召回、另一半不能，而 `acl_version` 跟着分裂，重算闸
    看不出少了什么。按 id 升序认领是「谁留下」的判据——不排序的话谁留下由存储顺序决定。
    """
    tenant, _kb, document, _author, _dept = seed_document(db_session, level=AclLevel.PRIVATE)
    db_session.execute(
        raw_sql("UPDATE document SET created_by = NULL WHERE id = :d"), {"d": document.id}
    )
    grant_row(db_session, tenant.id, document.id, PrincipalType.LABEL.value, "7")
    plant_acl_row(
        db_session,
        tenant_id=tenant.id,
        document_id=document.id,
        principal_type=PrincipalType.LABEL.value,
        principal_ref="007",
        source=AclSource.GRANT.value,
    )
    plant_acl_row(
        db_session,
        tenant_id=tenant.id,
        document_id=document.id,
        principal_type=PrincipalType.LABEL.value,
        principal_ref="7",
        source=AclSource.GRANT.value,
    )
    padded, plain = acl_ids(db_session, document.id)

    result = materialize_document_acl(
        db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK
    )

    assert acl_rows(db_session, document.id) == [("label", "7", "grant")]
    assert acl_ids(db_session, document.id) == [padded], "留下的必须是 id 更小那条"
    assert (result.rows_written, result.rows_deleted) == (1, 1)
    assert plain != padded


def test_collapsing_two_spellings_cannot_hit_the_unique_index(db_session: Session) -> None:
    """把 `"7"` 那行删掉之后才把 `"007"` 改成 `"7"`——顺序反了就是 `IntegrityError`。

    这条钉的是 `_align` 里「删 → 改 → 插」的语句顺序。SQLite 与 MySQL 在唯一索引上行为一致，
    所以它在离线跑就够，但它挡的是上线才会出现的那类崩溃（写入路径半途炸）。
    """
    tenant, _kb, document, _author, _dept = seed_document(db_session, level=AclLevel.PRIVATE)
    db_session.execute(
        raw_sql("UPDATE document SET created_by = NULL WHERE id = :d"), {"d": document.id}
    )
    grant_row(db_session, tenant.id, document.id, PrincipalType.LABEL.value, "7")
    # 反序种：id 小的是规范写法，id 大的是脏写法，认领的必须是前者，后者直接删
    plant_acl_row(
        db_session,
        tenant_id=tenant.id,
        document_id=document.id,
        principal_type=PrincipalType.LABEL.value,
        principal_ref="7",
        source=AclSource.GRANT.value,
    )
    plant_acl_row(
        db_session,
        tenant_id=tenant.id,
        document_id=document.id,
        principal_type=PrincipalType.LABEL.value,
        principal_ref="007",
        source=AclSource.GRANT.value,
    )

    result = materialize_document_acl(
        db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK
    )

    assert acl_rows(db_session, document.id) == [("label", "7", "grant")]
    assert (result.rows_written, result.rows_deleted) == (0, 1)


def test_a_padded_grant_ref_is_stored_in_canonical_form(db_session: Session) -> None:
    """`acl_grant` 里写的是 `"007"`：语义无歧义，归一后落库而不是停摆。

    但本表存的必须是规范串。留着 `"007"` 的话，下一轮的对齐比较仍要现场归一，而任何按字面串
    查这张表的运维动作都会漏掉它。
    """
    tenant, _kb, document, _author, _dept = seed_document(db_session, level=AclLevel.PRIVATE)
    db_session.execute(
        raw_sql("UPDATE document SET created_by = NULL WHERE id = :d"), {"d": document.id}
    )
    grant_row(db_session, tenant.id, document.id, PrincipalType.LABEL.value, "00" + "7")

    materialize_document_acl(db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK)

    assert acl_rows(db_session, document.id) == [("label", "7", "grant")]


# --- 结构断言：SQLite 上观测不到的两条 ---------------------------------------


def _order_by_args_of(func_name: str) -> list[list[str]]:
    """`materialize.py` 里某个函数内每个 `order_by(...)` 的实参文本。

    走 AST 而不是查源码子串：这一层的 docstring 成段在讲排序口径（`test_acl_layer_boundaries`
    与 `test_workers_claim.py` 都撞过同一件事，按文本数会把解释本身数成命中）。
    """
    import ast

    source = pathlib.Path(materialize.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    fn = next(node for node in tree.body if getattr(node, "name", None) == func_name)
    return [
        [ast.unparse(arg) for arg in node.args]
        for node in ast.walk(fn)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "order_by"
    ]


@pytest.mark.parametrize(
    ("func_name", "wanted"),
    [
        pytest.param("_read_grants", [["AclGrant.id"]], id="grants"),
        pytest.param("_read_existing", [["DocumentAcl.id"]], id="existing"),
    ],
)
def test_the_two_reads_are_explicitly_ordered_by_id(func_name: str, wanted: list) -> None:
    """两处现存行 / 授权的读取都必须显式 `order_by(id)`。

    为什么钉结构而不是行为：**在 SQLite 上把 `order_by` 删掉，本文件全绿。** 实测过——`id` 就是
    rowid，谓词命中的行本来按 rowid 序返回，`ORDER BY id` 与不写无法区分。也就是说排序的可观测
    后果只在真 MySQL 上出现，而恰恰是那两个后果值得钉住：

    1. `_read_grants` 的排序决定 409 报错里的「第几条」。没有它，同一份未变的库在 InnoDB 上按
       二级索引回表，两次重放能报出不同编号，运维照编号去找反而找不到。
    2. `_read_existing` 的排序决定**谁认领目标**：`"007"` 与 `"7"` 归一成同一主体时，`_align`
       取 id 升序第一条留下、其余删除。没有它，留下的那一行由存储引擎说了算，而它是这张表唯一
       的修复路径——每次重放可能留下不同写法，`acl_version` 却按归一后的集合算，永远看不出分叉。

    与 `test_check_constraint_reaches_mysql_ddl` 同一先例：SQLite 证不了的约束，就在结构上钉，
    并写清它挡的是哪一种真库行为，而不是留一条空断言。
    """
    assert _order_by_args_of(func_name) == wanted
