"""版本激活（步 I，服务半边）：`is_active` 与 `current_version_id` 的第一个生产写者。

链条跑到这里，EMBED 的结算已经把块整版放行、把 `status` 推到 READY、记了 `indexed_at`，但
「这一版对外生效」这件事在 MySQL 侧**从来没被写过**：`DocumentVersion.is_active` 与
`Document.current_version_id` 两列在全仓零写者（只有 `tests/test_db_content.py` 手改）。没有这一跳，
一篇文档在库里「算好了」而在系统里「不存在」；`workers/dispatch.py` 也同时拿到它的第一个生产调用方
（在 `workers/hop_index.py`，本文件只管服务半边）。

用例分六族，每族钉一个「接错了也不会红」的形状：

1. **落库形状**：READY 支只写 `is_active` 一列（`status` 那一档是 EMBED 的出口，自环重述它只是造
   binlog 噪声，并让「状态列只有一个写者时它才可解释」在字面上破掉）；STALE 支必须**同时**写
   `status` 与 `is_active`（分开两条会留下「档位 STALE 而已放行」的分裂行，而
   `retrieval/citations.py` 明写 `status` 不参与判定，分裂不打报错）。`indexed_at` 两支都不许重述，
   除这两张表以外一张都不许动（本步零索引 RPC、零排队）。
2. **重放**：租约超时后第二个 worker 重领同一条 job，终态逐列相同、不多写一行；`replayed` 取自
   **写前读**而不是 rowcount（重放时那个数**两个引擎都报 1**——SQLite 报匹配数，而经本仓通路的
   MySQL 由 `CLIENT.FOUND_ROWS` 也报匹配数；只有裸 `pymysql` 报 0。拿它当判据本机永不红，
   换到排障现场的那根管子上又换一个数，canonical 在 `rules/indexing.md`「结算不信任 rowcount」）。
3. **判死**：同文档另有 active 版本 → `ActiveVersionConflictError`（409 **且** `is_permanent`），
   且抛出去那一刻**一条写语句都没发**。这是本轮的范围裁决（只做首版），不是待修缺陷：索引侧的
   `is_active` 只有「置真」一条路（`vectorstore/client.py:activate_chunks`），MySQL 降档投影不到
   Milvus，做多版替换会留下「MySQL 说新版生效、召回的是旧版」的双真相。
4. **ACL 接上**：物化是这一跳的前置件（激活前 `document_acl` 一直是空的），`emptied=True` 照激活
   ——空集是「部门撤销后无人可见」的收权结果，不是错误。软删文档仍要在写版本列之前被物化层拒掉。
5. **守卫顺序**：形状错在任何 SQL 之前；脏枚举值报 409 而不是裸 `LookupError`（规矩 11）；入口集
   判定在物化之前——反过来会让一次被拒的激活留下重算过的 `document_acl`，「权限已按新版收敛、
   版本没生效」比什么都不写难查得多。
6. **回读否决与提交边界**：三条互不替代的 reason（`version_missing` / `activation_not_written` /
   `pointer_not_written`，规矩 10），判据是回读值而非 rowcount（规矩 12）；提交权在
   `runner.run_once`，这里断的是 SQL 层没出现 COMMIT / ROLLBACK。

**并发那一维不靠时序证**（与 parse / chunk 同一取舍）：SQLite 的库级写锁让「激活正在跑时另一连接
提交」结构上跑不起来，`FOR UPDATE` 在 SQLite 上被方言静默丢掉，所以「谓词带 tenant_id」与「现役位
扫描是锁定读」断的都是**语句形状**。真串行属步 L 的 MySQL 复核项。

`document_version.is_active` 从 True 降回 False 之后索引侧看不看得见，本步**不提供**也**没验**：
全仓没有把版本级 `is_active` 写回 False 的代码，那条缺口登记在
`docs/progress/p6-round2.md` 的未验清单里。
"""

from __future__ import annotations

import re
from dataclasses import FrozenInstanceError, fields, is_dataclass
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import String, cast, func, select, update
from sqlalchemy import text as raw_sql
from sqlalchemy.orm import Session

import factories as f
from acl_materialize_support import acl_rows, grant_row, seed_document
from kb.core.errors import ConflictError
from kb.db.models import Document, DocumentAcl, DocumentVersion, KnowledgeBase, Tenant
from kb.db.models.enums import AclLevel, PrincipalType, VersionStatus
from kb.services.acl import acl_version_of
from kb.services.acl.principals import principal_ref as composed_ref
from kb.services.ingest.activation import ActivationResult, activate_version
from kb.services.ingest.errors import ActiveVersionConflictError
from kb.services.ingest.states import StateConflictError, StatusWriter, entry_states
from sql_trace_support import (
    flat_parameters,
    inject_after_update,
    only_update,
    traced,
    transaction_verdicts,
    update_setting,
    updates,
    where_clause,
)

#: 激活时刻：带微秒（只到秒就断不出「同一轮共享同一时间戳」），同 materialize 那一份
CLOCK = datetime(2026, 12, 13, 4, 5, 6, 123456)

#: 每条 UPDATE 都会被 ORM 的 `onupdate` 顺手带上的列，不计入「本跳写了哪几列」
_AUTO_SET: frozenset[str] = frozenset({"updated_at"})

#: 本跳不许碰的 version 列：`indexed_at` 归 EMBED 结算，`failure_reason` 归结算侧，
#: `chunk_count` 归 CHUNK 的 `write_chunks`，`ir_sha256` 归 PARSE
_FOREIGN: tuple[str, ...] = ("indexed_at", "failure_reason", "chunk_count", "ir_sha256")

#: 「这是一条读 `document_version` 判定列的 SELECT」的形状指纹，供租户谓词那一族按语句筛。
#: 用集合而不是按下标：本层一共发三条这样的读（写前槽、判死扫描、落库回读），下标会随实现顺序漂。
_VERSION_SCAN: frozenset[str] = frozenset({"FROM DOCUMENT_VERSION", "IS_ACTIVE"})


class World:
    """一次种子的三个坐标 + ORM 句柄（只在**种**的时候用，断言一律走窄读）。"""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.tenant_id: int
        self.document_id: int
        self.version_id: int


def seed(
    db_session: Session,
    *,
    status: VersionStatus = VersionStatus.READY,
    level: AclLevel = AclLevel.DEPARTMENT,
) -> World:
    """一篇解析完、向量算完、还没放行的文档：version 停在 READY，两列都是初值。

    作者与归属部门都真插了行（`seed_document` 的口径）——否则第一次物化会读到 NULL 而收窄主体集，
    测到的就不是「激活」而是「物化的 fail-closed」。
    """
    world = World(db_session)
    tenant, _kb, document, _author, _dept = seed_document(db_session, level=level)
    version = f.make_version(db_session, tenant, document, status=status)
    db_session.flush()
    world.tenant_id = int(tenant.id)
    world.document_id = int(document.id)
    world.version_id = int(version.id)
    return world


def activate(world: World, **overrides: Any) -> ActivationResult:
    kwargs: dict[str, Any] = {
        "tenant_id": world.tenant_id,
        "document_id": world.document_id,
        "version_id": world.version_id,
        "now": CLOCK,
    }
    kwargs.update(overrides)
    return activate_version(world.session, **kwargs)


def version_view(world: World) -> dict[str, Any]:
    """窄读 version 行的判定列。`status` 走 `cast`：实体读会让脏枚举在加载期抛 LookupError。"""
    names = ("status", "is_active", "updated_at", *_FOREIGN)
    row = world.session.execute(
        select(
            cast(DocumentVersion.status, String()),
            DocumentVersion.is_active,
            DocumentVersion.updated_at,
            *(getattr(DocumentVersion, name) for name in _FOREIGN),
        ).where(DocumentVersion.id == world.version_id)
    ).one()
    return dict(zip(names, row, strict=True))


def pointer_of(world: World) -> int | None:
    value = world.session.execute(
        select(Document.current_version_id).where(Document.id == world.document_id)
    ).scalar_one()
    return None if value is None else int(value)


def acl_count(world: World) -> int:
    return int(world.session.execute(select(func.count(DocumentAcl.id))).scalar_one())


def plant_sibling(
    world: World,
    *,
    version_no: int = 2,
    status: VersionStatus = VersionStatus.READY,
    is_active: bool = True,
    move_pointer: bool = True,
) -> int:
    """种一个兄弟版本（默认「已放行」）并按需把文档指针指向它。

    这是「重新导入产生 v2」的形状。今天生产产不出来（`intake.py` 恒写 `version_no=1`，同 sha 重传走
    `deduped` 不建行），所以判死支不是给常态设的闸，而是将来接 v2 时**会先变红**的那条线。
    """
    session = world.session
    tenant = session.get(Tenant, world.tenant_id)
    document = session.get(Document, world.document_id)
    assert tenant is not None and document is not None
    sibling = f.make_version(
        session,
        tenant,
        document,
        version_no,
        status=status,
        is_active=is_active,
    )
    if move_pointer:
        session.execute(
            update(Document)
            .where(Document.id == world.document_id)
            .values(current_version_id=sibling.id)
        )
    session.flush()
    return int(sibling.id)


def add_document(db_session: Session, world: World) -> Document:
    """同租户下的第二篇文档（配对错那一族要一个真实的「别的文档」）。"""
    tenant = db_session.get(Tenant, world.tenant_id)
    document = db_session.get(Document, world.document_id)
    assert tenant is not None and document is not None
    kb = db_session.get(KnowledgeBase, document.kb_id)
    assert kb is not None
    return f.make_document(db_session, tenant, kb, title="另一篇")


def force_version(world: World, **values: Any) -> None:
    """按列改写版本行（走 update 而不是实体：不加载枚举列，规矩 11）。"""
    world.session.execute(
        update(DocumentVersion).where(DocumentVersion.id == world.version_id).values(**values)
    )
    world.session.flush()


def force_status(world: World, value: str) -> None:
    """把状态列写成任意串（含枚举外的脏值）。

    **必须绕开 ORM**：`enum_column` 的绑定处理会拒枚举外的值，`update().values(status="bogus")`
    在写的那一步就炸，脏行压根进不了库。绕 ORM 直写才是脏数据的真实来源（同 chunk 那一份）。
    """
    world.session.execute(
        raw_sql("UPDATE document_version SET status = :v WHERE id = :i"),
        {"v": value, "i": world.version_id},
    )
    world.session.flush()


def force_document(world: World, **values: Any) -> None:
    world.session.execute(update(Document).where(Document.id == world.document_id).values(**values))
    world.session.flush()


# ---------------------------------------------------------------------------
# 1. 落库形状
# ---------------------------------------------------------------------------


def test_activating_flips_the_version_flag(db_session: Session) -> None:
    """激活前 `is_active=False`，激活后 True。此前全仓没有任何生产代码写这一列。"""
    world = seed(db_session)
    assert version_view(world)["is_active"] is False
    activate(world)
    assert version_view(world)["is_active"] is True


def test_the_document_pointer_moves_to_the_activated_version(db_session: Session) -> None:
    world = seed(db_session)
    assert pointer_of(world) is None
    activate(world)
    assert pointer_of(world) == world.version_id


def test_the_pointer_update_touches_no_other_document_column(db_session: Session) -> None:
    """指针那条 UPDATE 的 SET 只有 `current_version_id`（加 ORM 自动的 `updated_at`）。

    `document.status` 与 `document.last_indexed_at` 在全仓**零写者**，本步不打算改变这件事：
    激活写的是「哪一版对外生效」，文档级状态说的是「这篇文档整体走到哪一档」，同名不同义。
    顺手在指针那条里带一个 `status=_GOAL`，SQLite 上是**静默落一个枚举外的值**
    （`DocumentStatus` 没有 `ready`），真 MySQL 才炸成数据截断——正是本机不红的那种坏法。
    """
    world = seed(db_session)
    with traced(db_session) as captured:
        activate(world)
    statement = only_update(captured, "document", "current_version_id")[0]
    assert update_setting(statement) == {"current_version_id"} | _AUTO_SET


def test_the_ready_branch_writes_the_flag_and_restates_no_status(db_session: Session) -> None:
    """入口档已是 READY 时，SET 里只有 `is_active`（加 ORM 自动的 `updated_at`）。

    `status=READY` 是 EMBED 的 `_settle` 写下的；INDEX 的自环再写一遍同值，把「状态列只有一个写者时
    它才是可解释的」（`handlers.py` 口径 6）在字面上破掉，且对一次重放制造一条假变更。
    """
    world = seed(db_session)
    with traced(db_session) as captured:
        activate(world)
    statement = only_update(captured, "document_version", "is_active")[0]
    assert update_setting(statement) == {"is_active"} | _AUTO_SET
    assert len(updates(captured, "document_version")) == 1


def test_a_stale_version_comes_back_in_exactly_one_statement(db_session: Session) -> None:
    """STALE 支必须把 `status` 与 `is_active` 写进**同一条** UPDATE。

    分两条就不是原子的：中间失败留下「档位 STALE 而已经放行」的行，而召回与引用只认 `is_active`——
    分裂不打报错，只在后台显示成「这一版没生效」。
    """
    world = seed(db_session, status=VersionStatus.STALE)
    with traced(db_session) as captured:
        result = activate(world)
    statement = only_update(captured, "document_version", "is_active")[0]
    assert update_setting(statement) == {"status", "is_active"} | _AUTO_SET
    assert result.rolled_back is True
    assert result.status_before == VersionStatus.STALE.value
    assert version_view(world)["status"] == VersionStatus.READY.value


def test_indexed_at_stays_where_the_embedding_settlement_left_it(db_session: Session) -> None:
    """激活不许重述 `indexed_at`：那是「向量算完的时刻」，改成放行时刻会让一次重放把早已索引完的
    文档显示成刚刚索引完（后台与评测读的都是前者）。"""
    world = seed(db_session)
    force_version(world, indexed_at=CLOCK - timedelta(days=1))
    with traced(db_session) as captured:
        activate(world)
    assert "indexed_at" not in update_setting(
        only_update(captured, "document_version", "is_active")[0]
    )
    assert version_view(world)["indexed_at"] == CLOCK - timedelta(days=1)


def test_both_predicates_carry_the_tenant(db_session: Session) -> None:
    """两条 UPDATE 的谓词与绑定参数里都得有 `tenant_id`（规矩 14）。

    单租户测试库里摘掉这一条**完全看不出来**（没有别的租户的行可错写），只有看语句才知道带没带。
    """
    world = seed(db_session)
    with traced(db_session) as captured:
        activate(world)
    assert updates(captured, "document_version") and updates(captured, "document")
    for table in ("document_version", "document"):
        for statement, parameters in updates(captured, table):
            assert "tenant_id" in where_clause(statement), f"{table} 的谓词没带租户：{statement}"
            assert world.tenant_id in flat_parameters(parameters)


def test_the_occupier_scan_carries_the_tenant(db_session: Session) -> None:
    """判死扫描那条 SELECT 也要带租户（规矩 14），不能只靠「document_id 传递性地属于本租户」。

    摘掉它在本机**结果完全不变**（库里只有租户 1，没有别的租户的行可错判），所以只能看语句形状。
    而「传递性」这件事本身是推理不是约束：`document_version.document_id` 的 FK 只保证那篇文档存在，
    **不保证它属于版本行的那个租户**（`content.py` 的环 + `use_alter`）。少了这一列，别的租户在同一
    document id 下种一行 active 就能把我们的激活判死，或反过来让我们漏判——两边都是零报错的。
    """
    world = seed(db_session)
    with traced(db_session) as captured:
        activate(world)
    scans = [
        (upper, parameters)
        for upper, parameters in ((item[0].lstrip().upper(), item[1]) for item in captured)
        if upper.startswith("SELECT") and all(needle in upper for needle in _VERSION_SCAN)
    ]
    assert scans, [c[0] for c in captured]
    for statement, parameters in scans:
        assert "TENANT_ID" in statement, f"版本侧的读没带租户：{statement}"
        assert world.tenant_id in flat_parameters(parameters)


def test_the_activation_writes_no_other_table(db_session: Session) -> None:
    """激活只动两张表，各一条 UPDATE。块、job 队列、知识库都不归它。

    钉的是「激活 + 派发」这名字容易被读成的那件没做的事：**一个索引 RPC 都不发、一条 job 不排**。
    排 ACL_RECOMPUTE 的是 hop 侧的 `dispatch_acl_change`，不在这一层——否则提交权与排队权就一起跑到
    服务层手里，而规矩 5 说 worker 侧的提交点全部住在 `workers/` 里。
    因为没有索引读写，规矩 13（索引读要显式 `Strong`）在本步根本不适用。
    """
    world = seed(db_session)
    with traced(db_session) as captured:
        activate(world)
    for table in ("chunk", "ingest_job", "knowledge_base", "acl_grant"):
        assert updates(captured, table) == [], f"激活竟写了 {table}"
    assert len(updates(captured, "document_version")) == 1
    assert len(updates(captured, "document")) == 1


def test_the_two_locks_are_taken_in_the_system_order(db_session: Session) -> None:
    """读锁次序是 document → document_version，与 `materialize_document_acl` 一致。

    这条只在**次序**层面可断：SQLite 把 `FOR UPDATE` 整个丢掉（方言不支持），所以「有没有加锁」
    在本机不是可观察量，属步 L。可观察的是「先碰哪张表」——反过来排（先锁版本再锁文档）会与
    并发跑动的 ACL 作业形成 document/version 的环形等待，MySQL 上表现为一方被当作死锁牺牲者回滚，
    而那条失败的 job 看起来像「随机抖动」，不是「我们和物化层抢同一把锁」。
    """
    world = seed(db_session)
    with traced(db_session) as captured:
        activate(world)
    reads = [
        statement.lstrip().upper()
        for statement, _ in captured
        if statement.lstrip().upper().startswith("SELECT")
    ]
    document_at = next(i for i, s in enumerate(reads) if re.search(r"\bFROM DOCUMENT\b", s))
    version_at = next(i for i, s in enumerate(reads) if "FROM DOCUMENT_VERSION" in s)
    assert document_at < version_at, f"锁次序反了：文档第 {document_at} 条，版本第 {version_at} 条"


# ---------------------------------------------------------------------------
# 2. 重放：终态逐列相同
# ---------------------------------------------------------------------------


def test_replaying_an_activation_is_a_quiet_no_op(db_session: Session) -> None:
    """第二轮 worker 重领同一条 job：列不变、行不增、不判死。

    判死谓词必须带 `id != version_id`——漏了它，目标自己就把自己当占位者，重放这条路第一条就撞死，
    而重放（租约超时）是常态而不是边界。
    """
    world = seed(db_session)
    grant_row(db_session, world.tenant_id, world.document_id, PrincipalType.LABEL.value, "7")
    first = activate(world)
    rows_before = acl_rows(db_session, world.document_id)
    second = activate(world)
    assert first.replayed is False
    assert second.replayed is True
    assert second.rolled_back is False
    assert pointer_of(world) == world.version_id
    assert version_view(world)["is_active"] is True
    assert acl_rows(db_session, world.document_id) == rows_before


def test_a_partly_landed_activation_is_repaired_not_replayed(db_session: Session) -> None:
    """`replayed` 取自**写前读**，不能取自 rowcount。

    形状：`is_active` 已 True 而指针还是 NULL。括号里原先举的是「`values(is_active=True)`
    在 MySQL 上报改变 0 行、在 SQLite 上报匹配 1，所以拿计数判重放在两种方言上是两个答案」——
    **那句方言归因已于 2026-12-16 步 C' 撤掉**：经本仓通路两侧都报匹配数（`CLIENT.FOUND_ROWS`，
    canonical 在 `rules/indexing.md`「结算不信任 rowcount」那一格）。判据不变：`replayed`
    取自写前读，因为无论计数报什么，它都不回答「这一轮有没有真做事」。指针这一轮才落住，
    所以本次不是重放。
    """
    world = seed(db_session)
    force_version(world, is_active=True)
    result = activate(world)
    assert result.replayed is False
    assert pointer_of(world) == world.version_id


def test_a_dangling_pointer_is_repaired_not_refused(db_session: Session) -> None:
    """指针指着一行**没在生效**的版本（悬空账目）时照激活。

    判死的唯一谓词是「有别的 active 版本」，不是「指针非空」——后者会把「上一版被手工降档后重放」
    误判成冲突，而那是一次合法的修复。
    """
    world = seed(db_session)
    ghost = plant_sibling(world, version_no=2, is_active=False, move_pointer=True)
    result = activate(world)
    assert result.replayed is False
    assert pointer_of(world) == world.version_id
    assert version_view(world)["is_active"] is True
    # 那一版仍在库里，只是不再生效：降档不是删行（回滚靠它）
    assert (
        db_session.execute(
            select(DocumentVersion.id).where(DocumentVersion.id == ghost)
        ).scalar_one()
        == ghost
    )


# ---------------------------------------------------------------------------
# 3. 判死：现役位被别的版本占着
# ---------------------------------------------------------------------------


def test_an_already_active_sibling_is_refused_permanently(db_session: Session) -> None:
    """409 **且** `is_permanent`：兄弟版本在生效这件事不会因为退避而消失。

    与 `StateConflictError`（409、可重试，等的是前驱跑完）刻意不合并成一个码——把代码缺口挂上重试
    通道，表现是同一个工单烧三次预算（规矩 10）。判据住在 `core/errors.py:PermanentFailureError`，
    不挂在状态码上。
    """
    world = seed(db_session)
    sibling = plant_sibling(world)
    with pytest.raises(ActiveVersionConflictError) as raised:
        activate(world)
    assert raised.value.http_status == 409
    assert raised.value.is_permanent is True
    assert raised.value.code == "active_version_conflict"
    detail = raised.value.detail
    assert isinstance(detail, dict)
    assert detail["reason"] == "sibling_active"
    assert detail["occupier_version_id"] == sibling


def test_the_refusal_sends_no_statement_at_all(db_session: Session) -> None:
    """判死支排在物化与两条 UPDATE **之前**：抛出去时一条写语句都没发。

    反过来排（先物化再判死）会让一次被拒的激活留下重算过的 `document_acl`——「权限已按新版收敛、
    版本没生效」两侧各自都「成功」，合起来没有任何判据能看出来。
    """
    world = seed(db_session)
    plant_sibling(world)
    assert version_view(world)["is_active"] is False
    with traced(db_session) as captured, pytest.raises(ActiveVersionConflictError):
        activate(world)
    writes = [
        item[0]
        for item in captured
        if item[0].lstrip().upper().startswith(("UPDATE ", "INSERT ", "DELETE "))
    ]
    assert writes == [], f"判死支竟发了写语句：{writes}"
    assert acl_count(world) == 0
    assert version_view(world)["is_active"] is False


def test_two_active_rows_in_the_library_still_refuse(db_session: Session) -> None:
    """库里已经有两版同时 active（`ix_document_version_document_active` 非唯一，写坏就能出现）时，
    本跳不修它、也不假装修它——它拒绝加入第三种状态。"""
    world = seed(db_session)
    other = plant_sibling(world, version_no=3, is_active=True, move_pointer=False)
    force_version(world, is_active=True)
    with pytest.raises(ActiveVersionConflictError) as raised:
        activate(world)
    detail = raised.value.detail
    assert isinstance(detail, dict)
    assert detail["occupier_version_id"] == other


# ---------------------------------------------------------------------------
# 4. ACL 接上
# ---------------------------------------------------------------------------


def test_the_principal_set_is_materialized(db_session: Session) -> None:
    """激活前 `document_acl` 是空的（物化此前没有生产调用方），激活后落下生效主体集。"""
    world = seed(db_session)
    grant = grant_row(
        db_session, world.tenant_id, world.document_id, PrincipalType.LABEL.value, "7"
    )
    assert acl_rows(db_session, world.document_id) == []
    result = activate(world)
    rows = acl_rows(db_session, world.document_id)
    # `document_acl` 存的是**分列**的 (类型, 裸标识)，拼串只发生在读侧——所以这一格断的是裸值，
    # 下面那条断的才是喂给索引的归一化串。两者混成一件事，就会以为表里存着 `label:7`。
    assert grant.principal_ref in {row[1] for row in rows}
    composed = tuple(sorted(composed_ref(PrincipalType(row[0]), row[1]) for row in rows))
    assert result.materialized.principals == composed
    # 指纹对的是**库里落住的**那批串而不是内存里算出的那批：两侧分叉时索引写得进、表达式查不出
    assert result.materialized.acl_version == acl_version_of(sorted(composed))
    assert result.materialized.emptied is False


def test_an_emptied_principal_set_still_activates(db_session: Session) -> None:
    """空主体集是「部门撤销后无人可见」的**收权结果**，不是错误：照激活、照派发（本轮裁决三）。

    否决它的代价有两层：一是把一个合法状态变成烧光 `max_attempts` 的作业；二是更坏的那层——raise
    会让 runner 回滚连带抹掉已写的 `document_acl`，于是「权限撤销」与「版本激活」互相抵消，两侧的账
    都说不清。留痕在 hop 侧。
    """
    world = seed(db_session, level=AclLevel.PRIVATE)
    force_document(world, created_by=None, owner_dept_id=None)
    result = activate(world)
    assert result.materialized.emptied is True
    assert result.materialized.acl_version is None
    assert version_view(world)["is_active"] is True
    assert pointer_of(world) == world.version_id
    assert acl_rows(db_session, world.document_id) == []


def test_a_soft_deleted_document_is_refused_before_the_version_write(db_session: Session) -> None:
    """已软删的文档不给它造现役版。`ConflictError` 是物化层的判定（缺行/跨租户/软删同码，不泄漏
    存在性），本步不复制那道判断，只保证它排在写列之前。"""
    world = seed(db_session)
    force_document(world, deleted_at=CLOCK)
    with pytest.raises(ConflictError):
        activate(world)
    assert version_view(world)["is_active"] is False
    assert pointer_of(world) is None


# ---------------------------------------------------------------------------
# 5. 守卫：入口、形状、配对、归属
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "status",
    [
        VersionStatus.PENDING,
        VersionStatus.PARSING,
        VersionStatus.INDEXING,
        VersionStatus.FAILED,
    ],
    ids=lambda value: value.value,
)
def test_a_status_outside_the_entry_set_is_refused_before_materializing(
    db_session: Session, status: VersionStatus
) -> None:
    """入口集住在 `states.py`，这里不复制一张表；且物化必须排在它之后。

    `document_acl` 零行是「顺序」的证据：物化一旦跑在闸前面，一次注定失败的激活就会先改掉权限表。
    """
    world = seed(db_session, status=status)
    assert status not in entry_states(StatusWriter.INDEX)
    with pytest.raises(StateConflictError) as raised:
        activate(world)
    detail = raised.value.detail
    assert isinstance(detail, dict)
    # 走的是 `require_entry` 那只形状（writer / current / accepted），不是自造一个 reason
    assert detail["writer"] == StatusWriter.INDEX.value
    assert detail["current"] == status.value
    assert acl_count(world) == 0
    assert pointer_of(world) is None


def test_a_dirty_status_value_is_refused_before_the_transition_gate(db_session: Session) -> None:
    """枚举外的值报 409 且 reason 指名「读不懂」，不能落到裸 `LookupError` 或 500 上（规矩 11）。

    与「档位合法但不在入口集」分两支：前者要去查谁绕过 ORM 写了表，后者是链路的正常时序。
    """
    world = seed(db_session)
    force_status(world, "readyish")
    with pytest.raises(StateConflictError) as raised:
        activate(world)
    detail = raised.value.detail
    assert isinstance(detail, dict)
    assert detail["reason"] == "unrecognized_status"
    assert detail["current"] == "readyish"


def test_a_mismatched_document_pairing_is_refused(db_session: Session) -> None:
    """`version.document_id != document_id` 必须挡住：外键只校验 version 行存在，不校验归属。

    `document.current_version_id` 与 `document_version.document_id` 之间的环用了 `use_alter`，配错在
    DB 层静默合法——不挡就会把 A 文档的指针指向 B 文档的版本，而两边读起来都自洽。
    先例 `workers/queue.py:_require_target`。
    """
    world = seed(db_session)
    other = add_document(db_session, world)
    with pytest.raises(StateConflictError) as raised:
        activate(world, document_id=other.id)
    detail = raised.value.detail
    assert isinstance(detail, dict)
    assert detail["reason"] == "pairing_mismatch"
    assert (
        db_session.execute(
            select(Document.current_version_id).where(Document.id == other.id)
        ).scalar_one()
        is None
    )


def test_a_missing_version_row_is_refused(db_session: Session) -> None:
    world = seed(db_session)
    with pytest.raises(StateConflictError) as raised:
        activate(world, version_id=999_999)
    detail = raised.value.detail
    assert isinstance(detail, dict)
    assert detail["reason"] == "version_missing"


def test_another_tenants_version_is_refused_without_writing(db_session: Session) -> None:
    """跨租户报「本租户下没有这一行」，不报「无权」——后者把存在性泄漏成可探测的问题。

    报的是 `document_missing` 而不是 `version_missing`：两个读都带 tenant_id，先落空的是文档那一格。
    这一层不是 API 面（坐标取自 `ingest_job` 载荷），分开报的价值是「哪个坐标没对上」，
    运维照名字去找就行。
    """
    world = seed(db_session)
    other = f.make_tenant(db_session, slug="other")
    with pytest.raises(StateConflictError) as raised:
        activate(world, tenant_id=other.id)
    detail = raised.value.detail
    assert isinstance(detail, dict)
    assert detail["reason"] == "document_missing"
    assert version_view(world)["is_active"] is False


@pytest.mark.parametrize(
    "bad", [None, 0, -1, True, "7"], ids=["none", "zero", "neg", "bool", "str"]
)
@pytest.mark.parametrize("field", ["tenant_id", "document_id", "version_id"])
def test_a_malformed_coordinate_is_a_shape_error_before_any_sql(
    db_session: Session, field: str, bad: Any
) -> None:
    """坏 id 是 `ValueError`（我方代码的形状 bug → 500），不是 4xx，且**一条 SQL 都不发**。

    `bool` 那一半不是凑数：`True` 是 `int` 的子类，不挡就安静落成租户 1，而本层谓词靠租户隔离——
    猜错租户不是报错，是读到别人的授权。
    """
    world = seed(db_session)
    with traced(db_session) as captured, pytest.raises(ValueError):
        activate(world, **{field: bad})
    assert captured == [], f"{field}={bad!r} 竟先触了库：{captured}"


def test_an_aware_clock_is_refused(db_session: Session) -> None:
    """tz-aware 的 `now` 是调用方的 bug：`UTCDateTime` 存裸值，偏移 8 小时在元数据上看不出来。"""
    world = seed(db_session)
    with pytest.raises(ValueError):
        activate(world, now=CLOCK.replace(tzinfo=ZoneInfo("Asia/Shanghai")))


# ---------------------------------------------------------------------------
# 6. 回读否决与提交边界
# ---------------------------------------------------------------------------


def test_a_flag_knocked_back_under_the_write_is_not_reported_as_success(
    db_session: Session,
) -> None:
    """UPDATE 落下后回读，读到的不是「已放行」就抛，reason 指名「没写住」。

    判据不能是 rowcount（规矩 12）。注入走同连接同事务——SQLite 的库级写锁给不出真并发时序，
    所以这里证的是**回读这一步存在**，不是「并发抢写会输」。
    """
    world = seed(db_session)

    def knock(conn: Any) -> None:
        conn.execute(
            update(DocumentVersion)
            .where(DocumentVersion.id == world.version_id)
            .values(is_active=False)
        )

    with (
        inject_after_update(
            db_session, table="document_version", after_column="is_active", action=knock
        ),
        pytest.raises(StateConflictError) as raised,
    ):
        activate(world)
    detail = raised.value.detail
    assert isinstance(detail, dict)
    assert detail["reason"] == "activation_not_written"
    assert pointer_of(world) is None


def test_a_version_row_deleted_under_the_write_names_the_other_reason(
    db_session: Session,
) -> None:
    """行整个没了 → `version_missing`，与「值没写住」分两支（前者要查是谁删的，后者等一等就好）。"""
    world = seed(db_session)

    def drop(conn: Any) -> None:
        conn.execute(raw_sql("DELETE FROM document_version WHERE id = :i"), {"i": world.version_id})

    with (
        inject_after_update(
            db_session, table="document_version", after_column="is_active", action=drop
        ),
        pytest.raises(StateConflictError) as raised,
    ):
        activate(world)
    detail = raised.value.detail
    assert isinstance(detail, dict)
    assert detail["reason"] == "version_missing"


def test_a_pointer_that_did_not_land_is_a_distinct_reason(db_session: Session) -> None:
    """文档指针没落住是第三种坏法：版本行已生效而文档仍指向别处，读「现役是哪版」的人拿到 NULL。"""
    world = seed(db_session)

    def knock(conn: Any) -> None:
        conn.execute(
            update(Document).where(Document.id == world.document_id).values(current_version_id=None)
        )

    with (
        inject_after_update(
            db_session, table="document", after_column="current_version_id", action=knock
        ),
        pytest.raises(StateConflictError) as raised,
    ):
        activate(world)
    detail = raised.value.detail
    assert isinstance(detail, dict)
    assert detail["reason"] == "pointer_not_written"
    assert version_view(world)["is_active"] is True


def test_the_activation_flushes_and_never_commits(db_session: Session) -> None:
    """提交点在 `runner.run_once`（规矩 5）。在这里 commit 会把同批别的未结算写入一起落掉。"""
    world = seed(db_session)
    with traced(db_session) as captured:
        activate(world)
    assert transaction_verdicts(captured) == []
    assert updates(captured, "document"), "指针写入没进本次会话"


def test_the_result_holds_no_orm_objects(db_session: Session) -> None:
    """返回的是标量快照 + 一个 frozen `Materialization`，不挂 ORM 实体。

    挂对象的返回值一旦被调用方在会话关闭后读属性就是 `DetachedInstanceError`；HTTP 侧的 fixture 会话
    与 worker 的结算会话都会关。字段形状与 `IntakeResult` 保持一致。
    """
    world = seed(db_session)
    result = activate(world)
    assert isinstance(result.version_id, int)
    assert isinstance(result.document_id, int)
    assert isinstance(result.tenant_id, int)
    assert isinstance(result.status_before, str)
    assert is_dataclass(result)
    assert {field.name for field in fields(result)} == {
        "tenant_id",
        "document_id",
        "version_id",
        "status_before",
        "rolled_back",
        "replayed",
        "materialized",
    }
    with pytest.raises(FrozenInstanceError):
        result.version_id = 7  # type: ignore[misc]
