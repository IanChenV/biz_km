"""ACL 物化用例的共同种子：一组租户/文档/授权行，与读回本表的三个视图。

拆出来只因为三个测试文件都要同一批形状（各自的口径见它们的模块 docstring），而**种子的形状本身
就是口径**：`seed_document` 的作者与部门都真插了行（`created_by` / `owner_dept_id` 是外键，而
SQLite 侧 `PRAGMA foreign_keys=ON`），`plant_acl_row` 必须绕开 ORM 直写（slug 与 `ghost` 在 ORM
那侧会被 `Enum` 的绑定处理拒掉，而脏行本来就只从绕过 ORM 的路进来）。三个文件各写一遍，下一次
改动必然只改一处。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import String, cast, select
from sqlalchemy import text as raw_sql
from sqlalchemy.orm import Session

import factories as f
from kb.db.models import AclGrant, DocumentAcl
from kb.db.models.enums import AclLevel, AclSource

#: 一轮重算的时钟。刻意带微秒：只到秒的话，「同一轮共享同一时间戳」这条断不出。
CLOCK = datetime(2026, 12, 9, 3, 4, 5, 123456)
LATER = datetime(2026, 12, 9, 9, 10, 11, 654321)


def seed_document(
    db_session: Session,
    *,
    level: AclLevel = AclLevel.DEPARTMENT,
    with_author: bool = True,
    with_dept: bool = True,
) -> tuple:
    """租户 + 知识库 + （可选的）作者与归属部门 + 一篇文档。

    作者与部门都真插了行：`created_by` / `owner_dept_id` 是外键，而 SQLite 侧
    `PRAGMA foreign_keys=ON`（`conftest.py`），塞一个不存在的 id 会在建文档时就炸。
    """
    tenant = f.make_tenant(db_session)
    kb = f.make_kb(db_session, tenant, slug="hr")
    author = f.make_user(db_session, tenant, "author") if with_author else None
    dept = f.make_department(db_session, tenant, 100, "平台部") if with_dept else None
    document = f.make_document(
        db_session,
        tenant,
        kb,
        acl_level=level.value,
        created_by=author.id if author is not None else None,
        owner_dept_id=dept.id if dept is not None else None,
    )
    return tenant, kb, document, author, dept


def grant_row(
    db_session: Session, tenant_id: int, document_id: int, kind: str, ref: str
) -> AclGrant:
    row = AclGrant(
        tenant_id=tenant_id,
        document_id=document_id,
        principal_type=kind,
        principal_ref=ref,
        reason="专项材料",
    )
    db_session.add(row)
    db_session.flush()
    return row


def plant_acl_row(
    db_session: Session,
    *,
    tenant_id: int,
    document_id: int,
    principal_type: str,
    principal_ref: str,
    source: str = AclSource.LEVEL.value,
) -> None:
    """绕过 ORM 种一行授权。

    必须绕：`slug` 型标识与 `ghost` 型主体在 ORM 那侧会被 `Enum` 的绑定处理拒掉，而 SQLite 的
    枚举列**没有 CHECK**（`index_state` 同一条前提），脏行本来就是从绕过 ORM 的那两条路进来的。
    """
    db_session.execute(
        raw_sql(
            "INSERT INTO document_acl"
            " (tenant_id, document_id, principal_type, principal_ref, source)"
            " VALUES (:tenant, :document, :ptype, :pref, :source)"
        ),
        {
            "tenant": tenant_id,
            "document": document_id,
            "ptype": principal_type,
            "pref": principal_ref,
            "source": source,
        },
    )
    db_session.flush()


def acl_rows(
    db_session: Session, document_id: int, tenant_id: int | None = None
) -> list[tuple[str, str, str]]:
    """(类型, 标识, 来源) 三元组，按 id 升序。

    逐列取数而不是取实体：这些用例里的脏行会把枚举列写成 `ghost`，整实体加载会在
    行加载期抛裸 `LookupError`（`Enum` 的结果处理器），断言还没跑到就红了。

    `tenant_id` 默认不带——绝大多数用例里一个 document_id 只属于一个租户，加了是噪声。只有跨租户
    那一组要传：那时同一 document_id 上**确实有两个租户的行**，不带租户条件的「逐字断集合」会把
    别人的行算进来，于是断言的是「本表在这一格上没隔离」而不是写入者的产出。
    """
    stmt = (
        select(
            cast(DocumentAcl.principal_type, String()),
            DocumentAcl.principal_ref,
            cast(DocumentAcl.source, String()),
        )
        .where(DocumentAcl.document_id == document_id)
        .order_by(DocumentAcl.id)
    )
    if tenant_id is not None:
        stmt = stmt.where(DocumentAcl.tenant_id == tenant_id)
    return [
        (str(kind), str(ref), str(source)) for kind, ref, source in db_session.execute(stmt).all()
    ]


def acl_ids(db_session: Session, document_id: int) -> list[int]:
    return [
        int(row_id)
        for (row_id,) in db_session.execute(
            select(DocumentAcl.id)
            .where(DocumentAcl.document_id == document_id)
            .order_by(DocumentAcl.id)
        ).all()
    ]


def row_created_at(db_session: Session, row_id: int) -> datetime:
    return db_session.execute(
        select(DocumentAcl.created_at).where(DocumentAcl.id == row_id)
    ).scalar_one()
