"""索引那一侧的主体集与它的版本，只从 `document_acl` 的物化结果推。

五类会被写错的地方，每条都是本文件的存在理由：

1. **拼串只有一处**：展示 `read_acl_index_state` 与查询侧
   `retrieval/citations_rows.materialized_principals` 对同一批行产出同一组串。分叉的后果不是
   报错而是「所有人都查不到」，所以有一条用例直接把两侧拉在一起比。
2. **`acl_version` 是内容指纹，不是时间序**：`updated_at` 会随任何一次行活动变动，而
   主体集可以一字未改（一条主体的 source 从 LEVEL 翻成 GRANT 就走 UPDATE、抬时间戳）；
   按它算版本会让「集合没变」也触发整版重写。下面那条用例手工造的是**绕过写入者**的
   整批重建形状——`materialize._align` 今天不再产生它，但本模块必须照样读得对。
   反过来，编码若有歧义（裸 join 遇上含换行的主体串）会让两个不同的集共用一个版本，
   权限变了而索引不动——那是最难发现的一类越权残留。
3. **读不懂报 409，不丢那一条**：与查询侧的 fail-closed 刻意不对称。写入侧丢一条会让
   索引的主体集比 MySQL 小，而 `acl_version` 又是按这个更小的集算的，差异被自己的指纹
   洗白，那个文档对丢掉的主体永久不可见且没人会重算。
4. **枚举列要走 CAST**：直接选 `DocumentAcl.principal_type` 会在行加载期抛裸
   `LookupError`（SQLite 的 `Enum` 不生成 CHECK，脏值进得去），本层的 409 分支根本到不了。
   有一条用例专门钉这件事。
5. **原文不得经异常链进日志**：`message` 与 `detail` 不回显只是一半——留着 cause，
   渲染 traceback 时（worker 日志就是这么写的）库里那串脏值照样出来。有一条用例
   直接断渲染后的文本里没有它。
"""

from __future__ import annotations

import traceback

import pytest
from sqlalchemy import func, select
from sqlalchemy import text as raw_sql
from sqlalchemy.orm import Session

import factories as f
from kb.core.errors import ConflictError, ValidationError
from kb.db.models import DocumentAcl, KnowledgeBase, Tenant
from kb.db.models.enums import AclSource, PrincipalType
from kb.services.acl import index_state as ix
from kb.services.retrieval import citations_rows as cr

#: 金标准：编码方式（长度前缀 + 字典序 + 取 15 个十六进制位）一改它就会炸。
#: 与 `test_chunking_engine.py` 的指纹同一 doctrine——跨进程哈希序漂移靠字面值抓。
GOLDEN_VERSION = 588957721830972125


def _seed(
    db_session: Session,
    *,
    principals: tuple[tuple[str, str], ...] = (
        (PrincipalType.DEPARTMENT.value, "42"),
        (PrincipalType.USER.value, "7"),
    ),
    slug: str = "acme",
) -> tuple[Tenant, object]:
    tenant = f.make_tenant(db_session, slug)
    kb: KnowledgeBase = f.make_kb(db_session, tenant, slug="hr")
    document = f.make_document(db_session, tenant, kb)
    for kind, ref in principals:
        db_session.add(
            DocumentAcl(
                tenant_id=tenant.id,
                document_id=document.id,
                principal_type=kind,
                principal_ref=ref,
                source=AclSource.LEVEL.value,
            )
        )
    db_session.flush()
    return tenant, document


def _plant(
    db_session: Session,
    *,
    tenant_id: int,
    document_id: int,
    principal_type: str,
    principal_ref: str = "7",
) -> None:
    """绕过 ORM 种一行脏授权（SQLite 的枚举列没有 CHECK，脏值进得去）。"""
    db_session.execute(
        raw_sql(
            "INSERT INTO document_acl"
            " (tenant_id, document_id, principal_type, principal_ref, source)"
            " VALUES (:tenant, :document, :ptype, :pref, 'level')"
        ),
        {
            "tenant": tenant_id,
            "document": document_id,
            "ptype": principal_type,
            "pref": principal_ref,
        },
    )
    db_session.flush()


# --- acl_version_of：纯函数那半边 -------------------------------------------


def test_the_version_is_a_non_negative_int64() -> None:
    value = ix.acl_version_of(("department:42", "user:7"))
    assert isinstance(value, int)
    assert 0 <= value <= 2**63 - 1


def test_the_pinned_fingerprint_matches_the_golden_value() -> None:
    assert ix.acl_version_of(("department:42", "user:7")) == GOLDEN_VERSION


def test_order_and_duplicates_do_not_move_the_version() -> None:
    """版本必须是集合的函数：行序由 SQL 决定，把它的抖动算成权限变了就是全库重写。"""
    assert ix.acl_version_of(("user:7", "department:42")) == GOLDEN_VERSION
    assert ix.acl_version_of(["department:42", "user:7", "department:42"]) == GOLDEN_VERSION


def test_a_single_added_principal_moves_the_version() -> None:
    assert ix.acl_version_of(("department:42", "user:7", "label:9")) != GOLDEN_VERSION


def test_the_join_separator_is_not_ambiguous() -> None:
    """裸 join 会把这两个集合编成同一个串：`{"a", "b\\nc"}` 与 `{"a\\nb", "c"}`。

    一旦撞上，权限变了而 `acl_version` 不动，索引里的主体集停在旧的那份且不报错。
    长度前缀让编码单射，这一条是它的回归探测器。
    """
    assert ix.acl_version_of(("a", "b\nc")) != ix.acl_version_of(("a\nb", "c"))


def test_a_whitespace_variant_moves_the_version_so_the_array_cannot_change_silently() -> None:
    """指纹算在入索引前的 strip **之前**，误差方向是刻意的。

    `{"user:7"}` 与 `{"user:7 "}` 是两个集合、两个版本，但 normalize 之后是同一个数组，
    代价是多一次重写。反方向（版本相同而数组不同）构造不出来，因为数组是集合的函数——
    那才是权限残留。这条钉住选择：改成 strip 后再算指纹会把它变红，而那不是更安全，
    只是把「浪费重写」换成「无法证明没有残留」。
    """
    assert ix.acl_version_of(("user:7",)) != ix.acl_version_of(("user:7 ",))


def test_an_empty_principal_set_is_rejected() -> None:
    """零主体的文档在索引里对所有人静默失踪，那是数据错误不是安全策略。"""
    with pytest.raises(ValueError, match="主体集为空"):
        ix.acl_version_of(())


@pytest.mark.parametrize("bad", ["department:42", b"department:42"])
def test_a_bare_string_is_not_a_principal_set(bad: object) -> None:
    """逐字符展开后它编码的是「每个字符一条主体」，与传一个主体的结果看起来一样合理。"""
    with pytest.raises(TypeError, match="不能直接传一个串"):
        ix.acl_version_of(bad)  # type: ignore[arg-type]


def test_a_non_string_member_is_rejected() -> None:
    with pytest.raises(TypeError, match="应为字符串"):
        ix.acl_version_of((7,))  # type: ignore[arg-type]


# --- read_acl_index_state：库里那半边 ---------------------------------------


def test_it_reads_the_materialized_set_as_sorted_unique_refs(db_session: Session) -> None:
    tenant, document = _seed(db_session)

    state = ix.read_acl_index_state(db_session, tenant_id=tenant.id, document_id=document.id)

    assert state.document_id == document.id
    assert state.principals == ("department:42", "user:7")
    assert state.acl_version == GOLDEN_VERSION


def test_the_write_side_composes_the_same_refs_as_the_read_side(
    db_session: Session,
) -> None:
    """两套拼法分叉时不报错，表现是「所有人都查不到」，而权限代码看起来是对的。"""
    tenant, document = _seed(
        db_session,
        principals=(
            (PrincipalType.DEPARTMENT.value, "42"),
            (PrincipalType.LABEL.value, "8"),
            (PrincipalType.EVERYONE.value, "*"),
        ),
    )

    state = ix.read_acl_index_state(db_session, tenant_id=tenant.id, document_id=document.id)
    from_query_side = cr.materialized_principals(
        db_session, document_ids=[document.id], tenant_id=tenant.id
    )

    assert state.principals == from_query_side[document.id]


def test_a_slug_principal_ref_is_a_conflict_here_but_only_a_drop_there(
    db_session: Session,
) -> None:
    """收紧只发生在 `principal_ref` 一处，本层不再自己判形状；两侧的**处置**才刻意不同。

    同一行 `label:finance-only`：写侧（这里）整体 409，查询侧
    （`retrieval/citations_rows._compose_principal`）只丢那一条。不对称是有理由的——
    写侧丢一条会让索引的主体集比 MySQL 小，而 `acl_version` 又按这个更小的集算出来，
    差异被自己的指纹洗白，那个文档对丢掉的主体永久不可见且没人会重算；查询侧丢一条
    只是收窄可见性，方向是安全的。

    这条是原「本层不额外收紧」反向守卫换了位置的样子：闸门在 `principal_ref`，
    这里只负责把它拒掉的串报成「数据坏了」并指出第几条。
    """
    tenant, document = _seed(db_session)
    _plant(
        db_session,
        tenant_id=tenant.id,
        document_id=document.id,
        principal_type="label",
        principal_ref="finance-only",
    )

    with pytest.raises(ConflictError, match="第 3 条") as caught:
        ix.read_acl_index_state(db_session, tenant_id=tenant.id, document_id=document.id)
    assert caught.value.detail["reason"] == "主体标识不合法"
    assert "finance-only" not in caught.value.message
    assert "finance-only" not in str(caught.value.detail)

    from_query_side = cr.materialized_principals(
        db_session, document_ids=[document.id], tenant_id=tenant.id
    )
    assert from_query_side[document.id] == ("department:42", "user:7")


def test_an_overlong_numeric_ref_is_still_caught_by_the_length_guard(
    db_session: Session,
) -> None:
    """数值收紧排在长度闸门之前，于是「超长」那条分支有变成死代码的风险。

    不补这条，`test_ref_length_is_bounded_by_column_width` 一改成数值输入就会在**另一个**
    分支上报错却照样绿——读侧也是同一副样子：一串 200 位数字看着完全合法，只有列宽拦得住它，
    而列宽不够时 Milvus 那侧是截断不是报错。
    """
    long_ref = "9" * 200
    tenant, document = _seed(db_session, principals=())
    _plant(
        db_session,
        tenant_id=tenant.id,
        document_id=document.id,
        principal_type="label",
        principal_ref=long_ref,
    )

    with pytest.raises(ConflictError, match="读不懂") as caught:
        ix.read_acl_index_state(db_session, tenant_id=tenant.id, document_id=document.id)

    assert caught.value.detail["reason"] == "主体标识不合法"
    assert caught.value.detail["principal_ref_length"] == len(long_ref)


def test_an_unmaterialized_document_fails_closed(db_session: Session) -> None:
    """全仓今天没有任何代码写 document_acl：读不到就是还没物化，不是「权限为空」。"""
    tenant, document = _seed(db_session, principals=())

    with pytest.raises(ConflictError, match="没有物化主体") as caught:
        ix.read_acl_index_state(db_session, tenant_id=tenant.id, document_id=document.id)
    assert caught.value.detail == {"tenant_id": tenant.id, "document_id": document.id}


def test_it_does_not_read_another_tenants_rows(db_session: Session) -> None:
    """文档 id 是全局自增的：谓词漏掉 tenant 就等于把别人的授权拼进本租户的索引行。"""
    tenant, document = _seed(db_session)
    other, _ = _seed(db_session, slug="other")

    with pytest.raises(ConflictError, match="没有物化主体"):
        ix.read_acl_index_state(db_session, tenant_id=other.id, document_id=document.id)
    # 反方向仍读得到，证明失败来自租户条件而不是查询本身
    assert ix.read_acl_index_state(
        db_session, tenant_id=tenant.id, document_id=document.id
    ).principals == ("department:42", "user:7")


def _last_materialized_at(db_session: Session, document_id: int) -> object:
    """这批授权行的 `max(updated_at)`，只用来证明前提成立。"""
    return db_session.execute(
        select(func.max(DocumentAcl.updated_at)).where(DocumentAcl.document_id == document_id)
    ).scalar_one()


def test_reinserting_the_same_set_keeps_the_version(db_session: Session) -> None:
    """手工整批重建同一集合，`updated_at` 每轮都变，版本必须不动。

    这个形状今天不再由重算产生（`materialize._align` 保住 id 与 `created_at`），但绕过它
    直写本表、以及迁移前的历史行都还是——而本模块对此一无所知才是重点：它只按行内容算版本。

    这条把决策从「口径」变成事实：按时间算版本的实现会通过上面所有用例而在这里红。
    前提是时间真的动了——所以先断 `updated_at` 变了，否则整条用例是空的（不移动时钟时，
    按时间算版本的实现照样通过，而红的是这条断言本身）。
    """
    tenant, document = _seed(db_session)
    before = ix.read_acl_index_state(db_session, tenant_id=tenant.id, document_id=document.id)
    before_clock = _last_materialized_at(db_session, document.id)

    db_session.execute(
        raw_sql("DELETE FROM document_acl WHERE document_id = :d"), {"d": document.id}
    )
    db_session.add_all(
        [
            DocumentAcl(
                tenant_id=tenant.id,
                document_id=document.id,
                principal_type=PrincipalType.USER.value,
                principal_ref="7",
                source=AclSource.GRANT.value,
            ),
            DocumentAcl(
                tenant_id=tenant.id,
                document_id=document.id,
                principal_type=PrincipalType.DEPARTMENT.value,
                principal_ref="42",
                source=AclSource.LEVEL.value,
            ),
        ]
    )
    db_session.flush()

    after = ix.read_acl_index_state(db_session, tenant_id=tenant.id, document_id=document.id)
    after_clock = _last_materialized_at(db_session, document.id)

    assert after_clock != before_clock, "时钟没动，这条用例就没在验「按时间算版本会错」"
    assert after.principals == before.principals
    assert after.acl_version == before.acl_version


def test_revoking_one_principal_moves_the_version(db_session: Session) -> None:
    tenant, document = _seed(db_session)

    db_session.execute(
        raw_sql("DELETE FROM document_acl WHERE principal_type = :t"),
        {"t": PrincipalType.DEPARTMENT.value},
    )
    db_session.flush()
    after = ix.read_acl_index_state(db_session, tenant_id=tenant.id, document_id=document.id)

    assert after.principals == ("user:7",)
    assert after.acl_version != GOLDEN_VERSION


def test_an_unknown_principal_type_is_a_conflict_not_a_dropped_row(
    db_session: Session,
) -> None:
    tenant, document = _seed(db_session, principals=())
    _plant(db_session, tenant_id=tenant.id, document_id=document.id, principal_type="ghost")

    with pytest.raises(ConflictError, match="读不懂") as caught:
        ix.read_acl_index_state(db_session, tenant_id=tenant.id, document_id=document.id)
    assert caught.value.detail["reason"] == "未知的主体类型"


def test_an_empty_principal_ref_is_a_conflict(db_session: Session) -> None:
    tenant, document = _seed(db_session, principals=())
    _plant(
        db_session,
        tenant_id=tenant.id,
        document_id=document.id,
        principal_type="user",
        principal_ref="",
    )

    with pytest.raises(ConflictError, match="读不懂") as caught:
        ix.read_acl_index_state(db_session, tenant_id=tenant.id, document_id=document.id)
    assert caught.value.detail["reason"] == "主体标识不合法"
    assert caught.value.detail["principal_ref_length"] == 0


def test_an_overlong_principal_ref_is_reported_by_length_not_content(
    db_session: Session,
) -> None:
    """脏值可能是别处写进来的长文本：message 与 detail 都不回显原文。"""
    marker = "机密" + "x" * 200
    tenant, document = _seed(db_session, principals=())
    _plant(
        db_session,
        tenant_id=tenant.id,
        document_id=document.id,
        principal_type="label",
        principal_ref=marker,
    )

    with pytest.raises(ConflictError) as caught:
        ix.read_acl_index_state(db_session, tenant_id=tenant.id, document_id=document.id)

    assert marker not in caught.value.message
    assert marker not in str(caught.value.detail)
    assert caught.value.detail["principal_ref_length"] == len(marker)


def test_one_unreadable_row_does_not_degrade_to_the_readable_ones(db_session: Session) -> None:
    """一行读不懂不能让其余行照常放行：那正是「索引集比 MySQL 小而被指纹洗白」的形状。

    顺带钉住编号口径：**1 基、按 id 排序**。前两条是 `_seed` 种的（id 1、2），脏行是第三条，
    所以编号必须是 3。去掉 `order_by` 或改回 0 基，「第几条」就从一句定位变成一句误导。
    """
    tenant, document = _seed(db_session)
    _plant(db_session, tenant_id=tenant.id, document_id=document.id, principal_type="ghost")

    with pytest.raises(ConflictError, match="第 3 条") as caught:
        ix.read_acl_index_state(db_session, tenant_id=tenant.id, document_id=document.id)
    assert caught.value.detail["position"] == 3


@pytest.mark.parametrize(
    "dirty",
    [
        # 类型那一列：PrincipalType(...) 的 ValueError 里带着 raw 串的 repr
        {"principal_type": "机密类型" + "x" * 200},
        # 标识那一列：principal_ref(...) 的 ValueError 同样带 repr
        {"principal_type": "user", "principal_ref": "机密标识" + "y" * 200},
    ],
)
def test_the_stored_value_never_rides_the_traceback_into_the_logs(
    db_session: Session, dirty: dict[str, str]
) -> None:
    """`from None` 是这两条的唯一探测器。

    两个分支各自抛的 ValueError 文本里都嵌着库内原始串。`message` 与 `detail` 不回显
    还不够——留着 cause，渲染 traceback 时（worker 日志就是这么写的）原文照样进日志，
    而这两列在 SQLite 侧没有 CHECK，脏值可以是任意长文本。
    """
    marker = next(value for value in dirty.values() if value.startswith("机密"))
    tenant, document = _seed(db_session, principals=())
    _plant(db_session, tenant_id=tenant.id, document_id=document.id, **dirty)

    with pytest.raises(ConflictError) as caught:
        ix.read_acl_index_state(db_session, tenant_id=tenant.id, document_id=document.id)

    rendered = "".join(traceback.format_exception(caught.value))
    assert marker not in rendered
    assert caught.value.__cause__ is None


def test_the_enum_column_would_raise_before_our_branch_without_the_cast(
    db_session: Session,
) -> None:
    """这一条钉 CAST 为什么存在：直接选枚举列，脏值在行加载期就抛裸 LookupError。

    把 `read_acl_index_state` 里的 `cast(..., String())` 去掉，上面那几条 409 用例会变成
    LookupError，而 `core/errors.py` 只映射 AppError——worker 侧于是拿到一条没有
    「这是数据坏了」形状的失败。
    """
    tenant, document = _seed(db_session, principals=())
    _plant(db_session, tenant_id=tenant.id, document_id=document.id, principal_type="ghost")

    with pytest.raises(LookupError):
        db_session.execute(
            select(DocumentAcl.principal_type).where(
                DocumentAcl.document_id == document.id,
                DocumentAcl.tenant_id == tenant.id,
            )
        ).all()


@pytest.mark.parametrize(("tenant_id", "document_id"), [(0, 5), (5, 0), (True, 5), ("5", 5)])
def test_bad_arguments_are_validation_errors(tenant_id: object, document_id: object) -> None:
    """参数错归 422，库里的东西读不出归 409：worker 要认出的是后者。"""
    with pytest.raises(ValidationError):
        ix.read_acl_index_state(  # type: ignore[arg-type]
            None,
            tenant_id=tenant_id,
            document_id=document_id,  # type: ignore[arg-type]
        )
