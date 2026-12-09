"""`document_acl` 写入侧之三：守卫、租户隔离与事务边界。

分文件理由见 `test_services_acl_materialize.py` 的表格。本文件管的是「没资格重算的时候怎么办」。

四条口径，每条都对应一个不报错的坏法：

1. **守卫全排在第一条写之前。** 每个 409 分支都配一条「表里一条没动」的断言。只断「报了 409」
   等于允许「先删半批再报错」，那形状要到重放时才暴露，而那时已经查不出是谁删的。
2. **缺行 / 跨租户 / 已软删共用一句 message。** 分开报就让「这篇文档存在吗」变成可探测的问题——
   别的租户拿 document_id 试探错误差异就够了。所以断言的是三者文本相同，不是各自文本正确。
3. **谓词带 tenant_id。** 跨租户多算一条主体 = 别租户的人能召回本文档；少算一条 = 本租户的人
   永久召不回。两个方向都钉，见文件末尾那组。
4. **只 flush 不 commit。** 调用方（ACL_RECOMPUTE handler）要把「写物化表」与「记 job 进度」放进
   同一个 unit of work；这里 commit 一次，「结算失败 → 回滚」就回滚不掉半批物化结果，撤销残留
   就此常驻。
5. **挡在结构上的那条只挡重构。** 最后一条用例断的是 `_align` 的两条 DML 带租户谓词——它在
   SQLite 上不可观测（上游读取已经先挡了一道），写出来是为了「把 id 清单换成不带租户的查询」
   那种改法还有人提醒。为什么这样写，用例 docstring 里有完整理由。

"""

from __future__ import annotations

import ast
import pathlib
import re

import pytest
from sqlalchemy import String, cast, select
from sqlalchemy import text as raw_sql
from sqlalchemy.orm import Session

import factories as f
from acl_materialize_support import (
    CLOCK,
    acl_rows,
    grant_row,
    plant_acl_row,
    seed_document,
)
from kb.core.errors import ConflictError, ValidationError
from kb.db.models import DocumentAcl
from kb.db.models.enums import AclLevel, AclSource, PrincipalType
from kb.services.acl import materialize
from kb.services.acl.materialize import materialize_document_acl

# --- 守卫与 409：全部「一条没写」 ------------------------------------------


def test_a_missing_document_conflicts(db_session: Session) -> None:
    tenant = f.make_tenant(db_session)

    with pytest.raises(ConflictError, match="无法重算权限"):
        materialize_document_acl(db_session, tenant_id=tenant.id, document_id=999, now=CLOCK)


def test_another_tenants_document_is_not_visible(db_session: Session) -> None:
    """谓词带 tenant_id：文档 id 是全局自增的，不带租户条件就读到别人的授权上。"""
    owner, _kb, document, author, dept = seed_document(db_session)
    materialize_document_acl(db_session, tenant_id=owner.id, document_id=document.id, now=CLOCK)
    intruder = f.make_tenant(db_session, slug="other")

    with pytest.raises(ConflictError, match="无法重算权限"):
        materialize_document_acl(
            db_session, tenant_id=intruder.id, document_id=document.id, now=CLOCK
        )
    assert acl_rows(db_session, document.id) == [
        ("department", str(dept.id), "level"),
        ("user", str(author.id), "level"),
    ], "跨租户的读必须一字未动"


def test_a_soft_deleted_document_conflicts(db_session: Session) -> None:
    """软删的文档没有「重算」这回事：留着旧授权行才是问题，但那归级联与检索侧管。"""
    tenant, _kb, document, _author, _dept = seed_document(db_session)
    db_session.execute(
        raw_sql("UPDATE document SET deleted_at = :n WHERE id = :d"),
        {"n": CLOCK, "d": document.id},
    )
    db_session.flush()

    with pytest.raises(ConflictError, match="无法重算权限"):
        materialize_document_acl(
            db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK
        )


def test_the_three_document_states_share_one_message(db_session: Session) -> None:
    """缺行 / 跨租户 / 已软删必须报同一句话。

    分开报会让「这篇文档存在吗」变成可探测的问题：A 租户拿 B 的 id 试探错误差异就够了。
    """
    tenant, other_tenant = f.make_tenant(db_session, "a"), f.make_tenant(db_session, "b")
    kb = f.make_kb(db_session, other_tenant, slug="hr")
    document = f.make_document(db_session, other_tenant, kb)
    db_session.execute(
        raw_sql("UPDATE document SET deleted_at = :n WHERE id = :d"),
        {"n": CLOCK, "d": document.id},
    )
    db_session.flush()

    def _template(message: str) -> str:
        # 文档 id 本来就该出现在报里（运维要认出是哪一篇），比的是模板而不是整句
        return re.sub(r"\d+", "N", message)

    messages = set()
    for call in (
        lambda: materialize_document_acl(
            db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK
        ),
        lambda: materialize_document_acl(
            db_session, tenant_id=other_tenant.id, document_id=document.id, now=CLOCK
        ),
        lambda: materialize_document_acl(
            db_session, tenant_id=tenant.id, document_id=10_000, now=CLOCK
        ),
    ):
        with pytest.raises(ConflictError) as caught:
            call()
        messages.add(_template(caught.value.message))

    assert len(messages) == 1
    assert not any(word in next(iter(messages)) for word in ("软删", "已删", "不存在", "找不到")), (
        "message 里出现状态词就成了存在性 oracle"
    )


def test_a_dirty_acl_level_conflicts_and_writes_nothing(db_session: Session) -> None:
    """不猜档位。兜底成 PRIVATE 会让全员读不到，兜底成 PUBLIC 是越权。"""
    tenant, _kb, document, _author, _dept = seed_document(db_session)
    plant_acl_row(
        db_session,
        tenant_id=tenant.id,
        document_id=document.id,
        principal_type=PrincipalType.DEPARTMENT.value,
        principal_ref="42",
    )
    db_session.execute(
        raw_sql("UPDATE document SET acl_level = 'team' WHERE id = :d"), {"d": document.id}
    )
    db_session.flush()

    with pytest.raises(ConflictError, match="档位读不懂") as caught:
        materialize_document_acl(
            db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK
        )

    assert acl_rows(db_session, document.id) == [("department", "42", "level")]
    assert "team" not in caught.value.message, "脏值只进 detail，不进会到用户眼前的那一层"


def test_a_dirty_grant_conflicts_naming_its_position_and_writes_nothing(
    db_session: Session,
) -> None:
    """跳过脏 grant 会算出一个「合法主体」集合写进本表：看起来重算成功，管理员那条实际没生效。

    位置按 id 升序、1 基，且 message 不回显脏值——与本层的其它定位口径一致。
    """
    tenant, _kb, document, author, _dept = seed_document(db_session, level=AclLevel.PRIVATE)
    grant_row(db_session, tenant.id, document.id, PrincipalType.LABEL.value, "7")
    grant_row(db_session, tenant.id, document.id, PrincipalType.LABEL.value, "finance-only")
    plant_acl_row(
        db_session,
        tenant_id=tenant.id,
        document_id=document.id,
        principal_type=PrincipalType.DEPARTMENT.value,
        principal_ref="42",
    )

    with pytest.raises(ConflictError, match="第 2 条显式授权读不懂") as caught:
        materialize_document_acl(
            db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK
        )

    assert caught.value.detail["position"] == 2
    assert caught.value.detail["principal_ref_length"] == len("finance-only")
    assert "finance-only" not in str(caught.value.detail)
    assert acl_rows(db_session, document.id) == [("department", "42", "level")], "一条没动"
    assert author.id is not None


def test_a_grant_with_an_unknown_type_conflicts(db_session: Session) -> None:
    """`acl_grant.principal_type` 落在枚举外（这里是 `team`，那个被删掉的档位对应的类型）。

    必须走裸 SQL：该列 `nullable=False`，ORM 侧留空会在 flush 时撞 NOT NULL，报的是
    `IntegrityError` 而不是本层要验的那个 409。而「枚举外但非空」恰恰是真实成因——枚举成员被删
    或改名后，旧行立刻落在代码枚举外（CLAUDE.md「枚举列的读路径」）。
    """
    tenant, _kb, document, _author, _dept = seed_document(db_session)
    db_session.execute(
        raw_sql(
            "INSERT INTO acl_grant (tenant_id, document_id, principal_type, principal_ref)"
            " VALUES (:tenant, :document, 'team', '7')"
        ),
        {"tenant": tenant.id, "document": document.id},
    )
    db_session.flush()

    with pytest.raises(ConflictError, match="读不懂") as caught:
        materialize_document_acl(
            db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK
        )
    assert caught.value.detail["principal_type"] == "team"
    assert acl_rows(db_session, document.id) == []


def test_the_position_counting_is_stable_across_two_reads(db_session: Session) -> None:
    """同一份未变的库两次读必须报同一个编号，否则运维照编号去找反而找不到。

    这条在没 `order_by` 的实现上是 flaky 的，所以不只看一次结果：跑两遍，比 message 逐字。
    """
    tenant, _kb, document, _author, _dept = seed_document(db_session)
    grant_row(db_session, tenant.id, document.id, PrincipalType.LABEL.value, "9")
    grant_row(db_session, tenant.id, document.id, PrincipalType.LABEL.value, "bad-ref")

    messages = []
    for _ in range(2):
        with pytest.raises(ConflictError) as caught:
            materialize_document_acl(
                db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK
            )
        messages.append(caught.value.message)

    assert messages[0] == messages[1]


@pytest.mark.parametrize(
    ("tenant_id", "document_id"),
    [
        pytest.param(0, 1, id="zero-tenant"),
        pytest.param(1, 0, id="zero-document"),
        pytest.param(-1, 1, id="negative-tenant"),
        pytest.param(1, -1, id="negative-document"),
        pytest.param(True, 1, id="bool-tenant"),
    ],
)
def test_a_non_positive_coordinate_is_a_422_before_any_query(
    db_session: Session, tenant_id: int, document_id: int
) -> None:
    """形状错是调用方的 bug，报 422 不是 409。

    `bool` 那条单独挡：它是 `int` 的子类，不挡就会把 `tenant_id=True` 当成租户 1——而这一层的
    谓词靠 `tenant_id` 做隔离，猜错租户不是报错而是读到别人的授权。
    """
    with pytest.raises(ValidationError):
        materialize_document_acl(
            db_session, tenant_id=tenant_id, document_id=document_id, now=CLOCK
        )


def test_an_aware_clock_is_refused(db_session: Session) -> None:
    """带时区的入参说明上游已经混了两套时钟，洗成 naive 就是把故障藏起来。"""
    from datetime import UTC

    tenant, _kb, document, _author, _dept = seed_document(db_session)

    with pytest.raises(ValueError, match="naive UTC"):
        materialize_document_acl(
            db_session,
            tenant_id=tenant.id,
            document_id=document.id,
            now=CLOCK.replace(tzinfo=UTC),
        )
    assert acl_rows(db_session, document.id) == []


# --- 事务与范围 -------------------------------------------------------------


def test_it_flushes_but_does_not_commit(db_session: Session) -> None:
    """提交归调用方：handler 要把「写物化表」与「记 job 进度」放进同一个 unit of work。

    在这里 commit 会让「job 结算失败 → 回滚」变成回滚不掉半批物化结果，而撤销残留就此常驻。
    断的是 rollback 之后行真的没了——比查 `in_transaction()` 强：后者只看会话状态，一个偷偷
    commit 过的实现照样能让它返回 True（autobegin 又开了一条）。
    """
    tenant, _kb, document, _author, _dept = seed_document(db_session)

    materialize_document_acl(db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK)
    assert acl_rows(db_session, document.id)

    db_session.rollback()

    assert acl_rows(db_session, document.id) == []


def test_only_the_named_document_rows_change(db_session: Session) -> None:
    """一次重算只动一个文档，不顺手扫全库。

    全库对齐是回填任务（本轮明确不做），把它塞进单文档路径会让一次 ACL 作业变成一次全库重写。
    """
    tenant, _kb, document, _author, _dept = seed_document(db_session)
    other = f.make_document(db_session, tenant, _kb, title="另一篇")
    plant_acl_row(
        db_session,
        tenant_id=tenant.id,
        document_id=other.id,
        principal_type=PrincipalType.DEPARTMENT.value,
        principal_ref="42",
    )
    before = acl_rows(db_session, other.id)

    materialize_document_acl(db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK)

    assert acl_rows(db_session, other.id) == before


def test_written_rows_carry_the_caller_tenant(db_session: Session) -> None:
    """插入行的 `tenant_id` 取自入参，不是 document_id、也不是从文档行里顺带读出来的值。

    读侧（`read_acl_index_state`）按 `tenant_id` 过滤，写错租户的行**建得出来、查不到**：
    materialize 报告 `rows_written=2` 且 `principals` 齐全，索引同步那一步却 409「没有物化主体」。
    两侧各自的账都对——所以这条不能只靠「读写对齐」那条用例兜住，要显式断列值。

    种子刻意先垫两个租户与两篇文档，让 `document.id != tenant.id`。本文件其余用例里两者都是 1，
    `tenant_id=document_id` 这种写法在那种种子上**是个 no-op 变异**，整文件全绿也证明不了这一列。
    前置断言不是装饰：将来 factories 改了自增顺序，它会让这条用例红着提醒换种子，而不是悄悄失效。
    """
    warm = f.make_tenant(db_session, slug="warmup")
    warm_kb = f.make_kb(db_session, warm, slug="ops")
    f.make_document(db_session, warm, warm_kb, title="垫一")
    f.make_document(db_session, warm, warm_kb, title="垫二")

    tenant, _kb, document, _author, _dept = seed_document(db_session)
    assert document.id != tenant.id

    result = materialize_document_acl(
        db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK
    )

    # 先确认这一轮真写了行，否则下面那条「没有别的租户」会因为压根没写而假绿
    assert result.rows_written > 0
    assert [
        int(row_id)
        for (row_id,) in db_session.execute(
            select(DocumentAcl.id)
            .where(DocumentAcl.document_id == document.id)
            .where(DocumentAcl.tenant_id != tenant.id)
        ).all()
    ] == [], "物化写出了不属于本租户的授权行"


def test_a_same_id_row_of_another_tenant_neither_shields_nor_moves(db_session: Session) -> None:
    """别的租户在同一 document_id 上的一行，既不能顶掉本租户的授权，自己也不被改动。

    这行数据本身是脏的（跨租户复用 document_id），但正因为会有，`_read_existing` 的租户谓词才是
    第一道防线。它必须**归一后撞上目标集里的主体**，不能是一个随便的不相干 ref：不相干的行只会
    进删除分支，而删除语句自带 `(tenant, id)` 条件，两道守卫各自都能兜住，去掉任一条都观测不到
    ——上一版这条用例就是这个形状，所以它对未scoped 的读是假绿。撞上以后，一旦读侧丢了租户条件，
    那一行就**认领**目标，本租户少一条主体（那个人永久召不回），而 `rows_written` 仍是同一个数。

    撞的方式只能取「同一主体的两种写法」（库里 `'007'`、规范串 `'7'`）：唯一索引是
    `(document_id, principal_type, principal_ref)` 而**不含 tenant_id**，所以「两个租户各自为同一
    document_id 写同一条 (类型, 标识)」在建表层就插不进来，撞面的用例根本构造不出来。两种写法是
    两个不同的字符串，绕开了那一条，也正是收紧后库里会出现旧写法的形状。
    """
    owner, _kb, document, author, _dept = seed_document(db_session, level=AclLevel.PRIVATE)
    grant_row(db_session, owner.id, document.id, PrincipalType.LABEL.value, "7")
    other = f.make_tenant(db_session, slug="other")
    plant_acl_row(
        db_session,
        tenant_id=other.id,
        document_id=document.id,
        principal_type=PrincipalType.LABEL.value,
        principal_ref="007",
        source=AclSource.GRANT.value,
    )

    materialize_document_acl(db_session, tenant_id=owner.id, document_id=document.id, now=CLOCK)

    assert acl_rows(db_session, document.id, owner.id) == [
        ("label", "7", "grant"),
        ("user", str(author.id), "level"),
    ]
    # 那一行仍归别的租户，且标识与 source 都没被跨租户改写
    foreign = db_session.execute(
        select(
            DocumentAcl.tenant_id,
            DocumentAcl.principal_ref,
            cast(DocumentAcl.source, String()),
        ).where(DocumentAcl.id == 1)
    ).one()
    assert (int(foreign[0]), str(foreign[1]), str(foreign[2])) == (
        other.id,
        "007",
        AclSource.GRANT.value,
    )


def test_another_tenants_grant_row_does_not_join_the_set(db_session: Session) -> None:
    """`acl_grant` 的谓词带 tenant_id：不带就是把别的租户的授权读进本租户的生效集。

    方向与上一条相反，也更要紧——上一条是「少算」，这一条是**多算**。跨租户多一条主体意味着
    那一串进了 Milvus 的 ARRAY，别租户的人从此能召回本文档，且不报错。用 `label` 而非
    `department`：部门 id 也是全局自增的，撞号会让「读到了」与「本来就有」分不清。
    """
    owner, _kb, document, author, _dept = seed_document(db_session, level=AclLevel.PRIVATE)
    other = f.make_tenant(db_session, slug="other")
    grant_row(db_session, other.id, document.id, PrincipalType.LABEL.value, "777")

    result = materialize_document_acl(
        db_session, tenant_id=owner.id, document_id=document.id, now=CLOCK
    )

    assert result.principals == (f"user:{author.id}",)
    assert acl_rows(db_session, document.id) == [("user", str(author.id), "level")]


def test_both_deletes_and_updates_are_narrowed_by_tenant() -> None:
    """`_align` 里的 DELETE 与 UPDATE 两条语句都必须带 `tenant_id` 谓词。

    为什么这条也是结构断言：把两条 DML 的租户条件**单独**去掉，本文件全绿（实测过）。原因不是
    漏测，而是它们本就被上游挡着——要删/要改的 id 全部来自 `_read_existing`，而那条读取带租户
    谓词，且 `document_acl.id` 是全局主键，别人的行进不了 id 清单。所以这是**第二道**守卫，单独
    摘掉不可观测；观测得到的是「两道一起摘」，那由
    `test_a_same_id_row_of_another_tenant_neither_shields_nor_moves` 钉住。

    既然行为上挡不住，为什么还要写：它挡的是**重构**。哪天有人把 id 清单的来源换成一条不带租户的
    查询（“反正是按主键删”），这两处谓词就是唯一防线，而那时没有任何行为用例能提醒他。数的是 AST
    里 `execute` 的语句表达式，不是源码子串——这一层的注释成段在讲租户隔离，按文本查会把解释
    本身数成命中（`test_acl_layer_boundaries` 同一条教训）。
    """
    tree = ast.parse(pathlib.Path(materialize.__file__).read_text(encoding="utf-8"))
    fn = next(node for node in tree.body if getattr(node, "name", None) == "_align")
    statements = [
        ast.unparse(node.args[0])
        for node in ast.walk(fn)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "execute"
        and node.args
    ]
    narrowed = [text for text in statements if "DocumentAcl.tenant_id == tenant_id" in text]

    assert len(statements) == 2, f"预期两条 DML，实得 {len(statements)}：多一条就要重新数守卫"
    assert len(narrowed) == 2, narrowed
