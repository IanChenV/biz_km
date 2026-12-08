"""查询期的主体展开：闭包表 + 标签归属 → 一次检索可用的主体集合。

`services/acl/principals.py` 的 `user_principal_refs` 刻意不做展开（每次检索都 join
闭包表不划算，它只负责拼串），而它的 docstring 明确把展开这件事交给 P4 检索链路。
它还有一个必须在这里补上的口径：**它不含 `everyone:*`**。PUBLIC 文档在索引里的唯一
主体就是 `everyone:*`，用 `user_principal_refs` 的结果直接检索会让全员可见的文档
一条都召不回——不报错、只是查不到，是最难发现的那类失效。
由 `test_the_public_placeholder_is_present` 钉住。

「范围只能收窄，不能放宽」的落点：软删的部门、软删的标签、离职/禁用/软删的用户，
一条都不给主体。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text as raw_sql
from sqlalchemy.orm import Session

import factories as f
from kb.core.errors import PermissionDeniedError
from kb.db.models import DepartmentClosure, DepartmentMembership, User
from kb.db.models.common import utc_now
from kb.db.models.enums import PrincipalType
from kb.main import create_app
from kb.services.acl.principals import principal_ref
from kb.services.retrieval import principals as pr


def _org(db_session: Session) -> dict[str, object]:
    """总部 → 研发中心 → 支付组；支付组里一个在职用户。

    不用 module 级 fixture：`db_session` 是函数级的，而主体查询按 id 集合断言，
    用例之间必须互不可见。
    """
    tenant = f.make_tenant(db_session, "acme")
    root = f.make_department(db_session, tenant, 1, "总部")
    centre = f.make_department(db_session, tenant, 2, "研发中心", parent=root)
    payments = f.make_department(db_session, tenant, 3, "支付组", parent=centre)
    for dept, ancestors in ((root, []), (centre, [root]), (payments, [centre, root])):
        f.build_closure(db_session, dept, ancestors)

    member = f.make_user(db_session, tenant, "dev", primary_dept_id=payments.id)
    db_session.add(
        DepartmentMembership(
            tenant_id=tenant.id, user_id=member.id, department_id=payments.id, is_primary=True
        )
    )
    db_session.flush()
    return {
        "tenant": tenant,
        "root": root,
        "centre": centre,
        "payments": payments,
        "member": member,
    }


def _lookup(db_session: Session, org: dict[str, object], user: User | None = None):
    tenant = org["tenant"]
    return pr.principals_for_user(
        db_session, tenant_id=tenant.id, user_id=(user or org["member"]).id
    )


def test_the_public_placeholder_is_present(db_session: Session) -> None:
    """没有 `everyone:*`，全员可见的文档就永远召不回，而且不报错。"""
    org = _org(db_session)

    refs = _lookup(db_session, org).refs

    assert principal_ref(PrincipalType.EVERYONE) == "everyone:*"
    assert "everyone:*" in refs


def test_the_whole_ancestor_chain_is_a_principal(db_session: Session) -> None:
    """部门授权打在祖先上，子树内的人要能对上——这是闭包表存在的理由。"""
    org = _org(db_session)

    result = _lookup(db_session, org)

    assert set(result.dept_ids) == {org["payments"].id, org["centre"].id, org["root"].id}
    assert {f"department:{dept_id}" for dept_id in result.dept_ids} <= set(result.refs)


def test_self_is_included_even_when_the_closure_row_is_missing(db_session: Session) -> None:
    """同步层漏写自反行时，本人仍应看得见本部门文档。

    漏掉自反行的后果是「本部门突然看不见自己的东西」，而闭包表由同步侧维护，
    检索侧不能把正确性押在它完整上。
    """
    org = _org(db_session)
    db_session.query(DepartmentClosure).filter_by(
        ancestor_id=org["payments"].id, descendant_id=org["payments"].id
    ).delete()
    db_session.flush()

    result = _lookup(db_session, org)

    assert org["payments"].id in result.dept_ids


def test_membership_departments_add_to_the_primary_one(db_session: Session) -> None:
    """多部门是企微的正常形态，主部门不排斥其它归属。"""
    org = _org(db_session)
    side = f.make_department(db_session, org["tenant"], 9, "合规组", parent=org["root"])
    f.build_closure(db_session, side, [org["root"]])
    db_session.add(
        DepartmentMembership(
            tenant_id=org["tenant"].id, user_id=org["member"].id, department_id=side.id
        )
    )
    db_session.flush()

    result = _lookup(db_session, org)

    assert side.id in result.dept_ids
    assert org["payments"].id in result.dept_ids


def test_the_primary_department_counts_without_a_membership_row(db_session: Session) -> None:
    """`user.primary_dept_id` 由通讯录直给，归属表可能滞后，两者取并集。"""
    org = _org(db_session)
    db_session.query(DepartmentMembership).filter_by(user_id=org["member"].id).delete()
    db_session.flush()

    result = _lookup(db_session, org)

    assert org["payments"].id in result.dept_ids


def test_a_label_on_the_user_grants_its_principal(db_session: Session) -> None:
    org = _org(db_session)
    label = f.make_label(db_session, org["tenant"], "finance", "财务专项")
    f.assign_label(db_session, org["tenant"], label, user=org["member"])

    result = _lookup(db_session, org)

    assert label.id in result.label_ids
    assert f"label:{label.id}" in result.refs


def test_a_label_on_an_ancestor_department_applies(db_session: Session) -> None:
    """部门标签的语义是「子树内的人都持有」，所以祖先的标签对本人生效。"""
    org = _org(db_session)
    label = f.make_label(db_session, org["tenant"], "cn", "中国员工")
    f.assign_label(db_session, org["tenant"], label, department=org["root"])

    result = _lookup(db_session, org)

    assert label.id in result.label_ids


def test_a_label_on_a_child_department_does_not_apply(db_session: Session) -> None:
    """反向用例：只打在兄弟部门上的标签不能顺着树漫下来，那是扩权。"""
    org = _org(db_session)
    sibling = f.make_department(db_session, org["tenant"], 8, "清算组", parent=org["centre"])
    f.build_closure(db_session, sibling, [org["centre"], org["root"]])
    label = f.make_label(db_session, org["tenant"], "settle", "清算专岗")
    f.assign_label(db_session, org["tenant"], label, department=sibling)

    result = _lookup(db_session, org)

    assert label.id not in result.label_ids
    assert f"label:{label.id}" not in result.refs


def test_a_soft_deleted_label_stops_granting(db_session: Session) -> None:
    """标签下架后归属必须失效，否则它会继续解开一批本该收走的文档。"""
    org = _org(db_session)
    label = f.make_label(db_session, org["tenant"], "old", "已下架专项")
    f.assign_label(db_session, org["tenant"], label, user=org["member"])
    label.deleted_at = utc_now()
    db_session.flush()

    result = _lookup(db_session, org)

    assert label.id not in result.label_ids
    assert f"label:{label.id}" not in result.refs


def test_a_soft_deleted_department_leaves_the_chain(db_session: Session) -> None:
    """部门撤销后残留的闭包行不该继续授权；祖先链上其它节点不受影响。"""
    org = _org(db_session)
    org["centre"].deleted_at = utc_now()
    db_session.flush()

    result = _lookup(db_session, org)

    assert org["centre"].id not in result.dept_ids
    assert org["root"].id in result.dept_ids


def test_another_tenant_is_not_consulted(db_session: Session) -> None:
    """闭包表携带 tenant_id 就是为这一刻：撞号不该撞开权限。

    这里查的是 B 租户的用户，断言 A 租户的部门没有混进 B 的主体集。
    """
    org = _org(db_session)
    other = f.make_tenant(db_session, "other")
    other_root = f.make_department(db_session, other, 1, "别家总部")
    f.build_closure(db_session, other_root, [])
    outsider = f.make_user(db_session, other, "outsider", primary_dept_id=other_root.id)
    label = f.make_label(db_session, other, "x", "别家标签")
    f.assign_label(db_session, other, label, user=outsider)

    result = pr.principals_for_user(db_session, tenant_id=other.id, user_id=outsider.id)

    assert result.dept_ids == (other_root.id,)
    assert result.label_ids == (label.id,)
    assert org["payments"].id not in result.dept_ids


def test_a_user_from_another_tenant_is_refused_without_leaking_existence(
    db_session: Session,
) -> None:
    """「用户不存在」与「不属于本租户」必须长得一模一样，否则用户 id 可被枚举。"""
    org = _org(db_session)
    other = f.make_tenant(db_session, "other")

    with pytest.raises(PermissionDeniedError) as cross_tenant:
        pr.principals_for_user(db_session, tenant_id=other.id, user_id=org["member"].id)
    with pytest.raises(PermissionDeniedError) as missing:
        pr.principals_for_user(db_session, tenant_id=org["tenant"].id, user_id=999_999)

    assert cross_tenant.value.message == missing.value.message
    assert cross_tenant.value.http_status == 403


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("left_at", "now"),
        ("deleted_at", "now"),
        ("status", "left"),
        ("status", "disabled"),
    ],
)
def test_a_departed_or_disabled_user_gets_no_principals(
    db_session: Session, column: str, value: str
) -> None:
    """离职有四条痕迹（left_at / 软删 / status=left / status=disabled），任一条生效即停权。

    通讯录侧人已经没了却还能检索，是本系统最贵的一类故障：它不会被任何日志主动指出。
    """
    org = _org(db_session)
    member: User = org["member"]
    setattr(member, column, utc_now() if value == "now" else value)
    db_session.flush()

    with pytest.raises(PermissionDeniedError):
        pr.principals_for_user(db_session, tenant_id=org["tenant"].id, user_id=member.id)


def _refuse_with_status(
    db_session: Session, org: dict[str, object], member_id: int, status: str
) -> PermissionDeniedError:
    """把成员的 `status` 写成 `status` 后展开主体，回那个必然抛出的异常。

    走 raw SQL 而不是 ORM 赋值：`status` 列的绑定期也会校验枚举，用 ORM 写脏值根本落不进库。
    `expire_all()` 是为了让引用层真的发一次 SELECT——不逐出身份映射里的干净实例，
    读到的就是桩件自己写的值，用例会以错误的原因变绿。
    """
    db_session.execute(
        raw_sql('UPDATE "user" SET status = :value WHERE id = :id'),
        {"value": status, "id": member_id},
    )
    db_session.expire_all()
    with pytest.raises(PermissionDeniedError) as excinfo:
        pr.principals_for_user(db_session, tenant_id=org["tenant"].id, user_id=member_id)
    return excinfo.value


def test_an_unreadable_user_status_says_exactly_what_departure_says(db_session: Session) -> None:
    """脏 `status` 停权，但用户可见的那句话必须与 `left` / `disabled` **逐字相同**。

    两件事分开看：

    1. **方向选停权不选放行**。实测（本机 SQLite）`select(User)` 的整体加载会在**行加载期**
       因 `role` / `status` / `source` 三列的枚举结果处理器抛 `LookupError`——一条脏行就让
       这个人的每次检索变 500，所以取原始串之后必须有人裁决。放行等于「脏数据换来越权」，
       停权只是这个人查不到，代价差一个量级。
    2. **但停权不许变成差分响应**。分成两句话，调用方就能用一次请求探测「这行的 status 脏了」，
       把内部数据状态泄漏成可枚举的差分——与「不存在」和「跨租户」必须同句是同一条理由。
       区分只进 `detail`，而 `core/errors.py` 的 handler 把 detail 只写日志、不进响应体。

    id 在逐出前取：逐出后碰实例的任意一列，都会让 SQLAlchemy 为回填过期属性重发一次整行
    SELECT，同样在结果处理器上抛（与本条要修的暴露面同一个入口）。
    """
    org = _org(db_session)
    member_id: int = org["member"].id  # type: ignore[attr-defined]

    dirty = _refuse_with_status(db_session, org, member_id, "ghost")
    left = _refuse_with_status(db_session, org, member_id, "left")
    disabled = _refuse_with_status(db_session, org, member_id, "disabled")

    assert dirty.message == left.message == disabled.message
    assert dirty.code == left.code == disabled.code == "permission_denied"
    assert dirty.http_status == left.http_status == disabled.http_status == 403
    # 区分确实存在，只是不在用户看得见的那一侧
    assert dirty.detail["reason"] == "unrecognized_status"
    assert left.detail["reason"] == "departed"
    assert disabled.detail["reason"] == "departed"


def test_the_status_distinction_never_reaches_the_response_body(db_session: Session) -> None:
    """上面那条成立的**前提**：`detail` 不出响应体。这一条把它从读源码变成实测。

    「区分只进日志」是 `core/errors.py` 的 handler 行为，不是本层的属性；挂在
    `kb.main.create_app` 的真实装配上验，而不是另造一个 FastAPI——否则测的是我自己拼的
    handler，生产的错误映射根本没被覆盖（同 `tests/test_app.py` 的取舍）。
    """
    org = _org(db_session)
    member_id: int = org["member"].id  # type: ignore[attr-defined]
    dirty = _refuse_with_status(db_session, org, member_id, "ghost")
    departed = _refuse_with_status(db_session, org, member_id, "left")
    app = create_app()

    @app.get("/probe/dirty-status")
    async def _raise_dirty() -> None:
        raise dirty

    @app.get("/probe/departed")
    async def _raise_departed() -> None:
        raise departed

    with TestClient(app, raise_server_exceptions=False) as probe:
        first = probe.get("/probe/dirty-status")
        second = probe.get("/probe/departed")

    assert (first.status_code, second.status_code) == (403, 403)
    assert first.json()["error"] == second.json()["error"]
    assert "unrecognized_status" not in first.text
    assert "departed" not in second.text


def _shared_refs(refs: tuple[str, ...]) -> tuple[str, ...]:
    """去掉 `user:<id>` 那一条：它按定义因人而异，留着它就没法比「有没有多要主体」。"""
    prefix = f"{PrincipalType.USER}:"
    return tuple(ref for ref in refs if not ref.startswith(prefix))


def test_an_admin_gets_no_extra_principals(db_session: Session) -> None:
    """CLAUDE.md：无「管理员调试绕过」路径进生产。

    角色不参与主体计算，所以同部门的管理员与普通会员除了各自的 `user:` 一项之外必须逐字相同。
    """
    org = _org(db_session)
    admin = f.make_user(
        db_session, org["tenant"], "boss", primary_dept_id=org["payments"].id, role="super_admin"
    )

    assert _shared_refs(_lookup(db_session, org, admin).refs) == _shared_refs(
        _lookup(db_session, org).refs
    )
    assert _lookup(db_session, org, admin).dept_ids == _lookup(db_session, org).dept_ids


def test_refs_are_an_ascending_deduped_tuple_and_stable(db_session: Session) -> None:
    """元组 + 升序：同一身份两次构造必须产出**同一个**表达式字符串。

    否则「表达式不同但语义相同」会打穿缓存与日志对比，也让金标准式断言写不出来。
    """
    org = _org(db_session)
    for slug in ("b", "a"):
        label = f.make_label(db_session, org["tenant"], slug, slug)
        f.assign_label(db_session, org["tenant"], label, user=org["member"])
    db_session.flush()

    first = _lookup(db_session, org)
    second = _lookup(db_session, org)

    assert isinstance(first.refs, tuple)
    assert first.refs == tuple(sorted(first.refs))
    assert len(first.refs) == len(set(first.refs))
    assert first.refs == second.refs


def test_a_user_without_departments_still_has_a_identity(db_session: Session) -> None:
    """没有部门与标签的人也要能查到自己参与的文档：`user:<id>` 与 `everyone:*` 常在。"""
    org = _org(db_session)
    loner = f.make_user(db_session, org["tenant"], "loner")

    result = _lookup(db_session, org, loner)

    assert result.dept_ids == ()
    assert f"user:{loner.id}" in result.refs
    assert "everyone:*" in result.refs


def test_the_refs_are_composed_by_the_acl_helper_not_by_local_concatenation(
    db_session: Session,
) -> None:
    """拼串只允许走 `acl.principals.principal_ref`。

    这条断言不是形式主义：`document_acl` 与 Milvus 的 principals 是同一批串的两种载体，
    检索侧写一份 `f"dept:{id}"` 就会与索引侧的 `department:12` 永不相交——
    表现为「所有人都查不到」，而权限代码看起来是对的。
    """
    org = _org(db_session)
    label = f.make_label(db_session, org["tenant"], "finance", "财务专项")
    f.assign_label(db_session, org["tenant"], label, user=org["member"])

    result = _lookup(db_session, org)

    expected = {
        principal_ref(PrincipalType.EVERYONE),
        principal_ref(PrincipalType.USER, org["member"].id),
        principal_ref(PrincipalType.DEPARTMENT, org["payments"].id),
        principal_ref(PrincipalType.LABEL, label.id),
    }
    assert expected <= set(result.refs)
    assert all("dept:" not in ref for ref in result.refs)


def test_the_view_keeps_the_raw_ids_for_diagnostics(db_session: Session) -> None:
    """后台要回答「他为什么看不到这篇」，只给拼好的串就得再反解一次。"""
    org = _org(db_session)

    result = _lookup(db_session, org)

    assert result.user_id == org["member"].id
    assert isinstance(result.dept_ids, tuple)
    assert isinstance(result.label_ids, tuple)


def test_a_non_positive_identity_is_refused_without_touching_the_database() -> None:
    """空会话在这里就是探测器：谓词若排在查询之后，它会因为「没有连接」而换一种错。"""
    with pytest.raises(PermissionDeniedError):
        pr.principals_for_user(None, tenant_id=1, user_id=0)  # type: ignore[arg-type]
