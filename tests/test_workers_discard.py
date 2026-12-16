"""第四枚终态通道：`settle.discard_pending` 自己的形状。

另起一文件（而不是并进 `tests/test_workers_abandon.py`）的理由与那份开头同一条：那些文件已经
2000+ 行，而本通道与 `abandon` **共用不了任何前置**——那一条要 running 且我是持有者，这一条
压根不校验持有者。把两者塞进同一批夹具会让「三道前置齐了」这句话在两个函数上指两件事。

服务层那一侧（软删端点怎么用它、为什么先落墓碑再冻作业）在
`tests/test_api_documents_delete.py`；这里只管 `discard_pending` 这一个函数：它翻了哪些行、
按什么键翻、返回值从哪儿来、以及它在库里**不该**留下的痕迹。

三件最容易写错、也最贵的，本文件逐条点名：

1. **返回值来自第三遍回读，不来自 UPDATE 的匹配集。** 规矩 12：`rowcount` 的口径**随客户端变**
   （MySQL 侧裸 `pymysql` 报改变数，而经本仓通路 SQLAlchemy 报匹配数——那个「两侧方言差」的
   旧归因已于 2026-12-16 步 C' 撤掉，判据在 `tests/test_roster_mysql.py`）——拿它当「判死了几条」，
   `jobs_rejected` 就建在一个自己会撒谎的数上（软删回执把它直接发给了客户端）。
2. **候选读为空时不发 UPDATE。** 「本篇确实没有 pending 行」与「压根没去查」在返回值上
   逐字相同（都是 `()`），所以这一条只能按语句序列证。
3. **键是 `document_id` 而不是 `version_id`。** `ACL_RECOMPUTE` 行的 `version_id` 恒 NULL
   （`workers/dispatch.py`），按版本过滤恰好漏掉软删最该清的那一族，而漏掉的那一族会一路
   烧到 `failed`——不是错，是白烧三轮的噪声。

并发那一维不在本文件的主张范围内：SQLite 的库级写锁让「第二条连接在本事务持锁期间提交」
结构上跑不起来（`rules/workers.md` 心跳那一节的实测），`FOR UPDATE` 在 SQLite 方言里更是
**编译期就被丢掉**（`tests/test_workers_claim.py:987-1002`）。所以锁读那一格改走**源码 AST**，
而 UPDATE-与-回读之间那个窗口用 `inject_after_update` 在**同一连接同一事务**里注入——
窗口位置是真的，来源是假的。真库上的实际串行性属 `tests/test_api_documents_delete_mysql.py`。
"""

from __future__ import annotations

import ast
import inspect
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text as raw_sql
from sqlalchemy.orm import Session

import kb.workers.settle as settle_module
from factories import make_document, make_kb, make_tenant, make_version
from kb.db.models import DocumentVersion, IngestJob
from kb.db.models.enums import JobKind, JobStatus
from kb.workers import enqueue
from kb.workers.checks import ERROR_TEXT_MAX_LENGTH
from kb.workers.settle import discard_pending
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

#: 与 `test_workers_abandon.py` 同一基准时刻（本文件独立，不复用那个模块的私有常量）
T0 = datetime(2026, 5, 1, 12, 0, 0)
WORKER = "worker-a"
#: 调用方给的文本。`discard_pending` 逐字保留它（只过列宽截断），所以这里刻意用软删那句话的形状
FROZEN_TEXT = "document_deleted: 文档 1 已删除，这一条不必再跑"
#: 通道自己的 kind 白名单，逐字取自 `services/documents/removal.py` 的那一份
ALL_FROZEN = (
    JobKind.PARSE,
    JobKind.CHUNK,
    JobKind.EMBED,
    JobKind.INDEX,
    JobKind.ACL_RECOMPUTE,
)


def _row(db_session: Session, job_id: int) -> IngestJob:
    """读回库里真值而不是 identity map 里的内存对象（同 `_reload` 的理由）。"""
    db_session.expire_all()
    row = db_session.get(IngestJob, job_id)
    assert row is not None
    return row


def _pending(
    db_session: Session,
    *,
    tenant_id: int,
    document_id: int,
    kind: JobKind,
    version_id: int | None = None,
    status: JobStatus = JobStatus.PENDING,
    key: str | None = None,
) -> IngestJob:
    """建一行作业并把状态摆成想要的档位。

    非 pending 的档位是**直接赋值**摆出来的，不走 `claim` / `succeed`：本函数要的是「库里现在
    有这么一行」，而不是「它是怎么变成这样的」。走结算反而会把 `attempts` / `finished_at` 一起
    写进去，让下面那些「这些列不许被本通道改」的断言失去对照物。
    """
    job = enqueue(
        db_session,
        tenant_id=tenant_id,
        kind=kind,
        document_id=document_id,
        version_id=version_id,
        dedupe_key=key,
    )
    if status is not JobStatus.PENDING:
        job.status = status
    db_session.flush()
    return job


def _discard(
    db_session: Session, tenant_id: int, document_id: int, **kwargs: Any
) -> tuple[int, ...]:
    """按本通道在生产里唯一的调用形状发一次（白名单不传就得由 kwargs 给）。"""
    return discard_pending(
        db_session,
        tenant_id=tenant_id,
        document_id=document_id,
        now=T0,
        error=FROZEN_TEXT,
        **kwargs,
    )


# ----------------------------------------------------------------------- 落点


def test_a_pending_row_lands_rejected_with_the_three_terminal_columns(
    db_session: Session,
) -> None:
    """一次冻结写住三列：`status` / `finished_at` / `last_error`，并把那条 id 报回来。

    三列缺任一种坏法都不同：少 `finished_at` 让这一行「终态却没有终刻」，排障时算不出它停了多久；
    少 `last_error` 则把「被软删判死」与「被 worker 判死」并成同一个 status——那正是规矩 10 那一族。
    """
    tenant = make_tenant(db_session, slug="discard-land")
    document = make_document(db_session, tenant, make_kb(db_session, tenant))
    job = _pending(
        db_session,
        tenant_id=int(tenant.id),
        document_id=int(document.id),
        kind=JobKind.PARSE,
    )

    frozen = _discard(db_session, int(tenant.id), int(document.id), kinds=ALL_FROZEN)

    assert frozen == (int(job.id),)
    fresh = _row(db_session, int(job.id))
    assert fresh.status == JobStatus.REJECTED.value
    assert fresh.finished_at == T0
    assert fresh.last_error == FROZEN_TEXT


def test_a_second_call_freezes_nothing_and_sends_no_update(db_session: Session) -> None:
    """第二发是 no-op：既返回空，也**一条 UPDATE 都不发**。

    这条与下一条（压根没有候选）分开写，因为它们挡的是两件不同的事：这里挡「终态可重复施加」
    （第二次会把 `finished_at` 换成新时刻，等于改写已发生的事实），那里挡「查不到就不发语句」。
    两档返回值逐字相同，所以只有语句序列分得开它们。
    """
    tenant = make_tenant(db_session, slug="discard-twice")
    document = make_document(db_session, tenant, make_kb(db_session, tenant))
    job = _pending(
        db_session,
        tenant_id=int(tenant.id),
        document_id=int(document.id),
        kind=JobKind.PARSE,
    )
    _discard(db_session, int(tenant.id), int(document.id), kinds=ALL_FROZEN)
    first_finished_at = _row(db_session, int(job.id)).finished_at
    db_session.expire_all()

    with traced(db_session) as captured:
        again = _discard(db_session, int(tenant.id), int(document.id), kinds=ALL_FROZEN)

    assert again == ()
    assert updates(captured, "ingest_job") == []
    assert _row(db_session, int(job.id)).finished_at == first_finished_at


def test_a_document_with_no_jobs_sends_no_update_at_all(db_session: Session) -> None:
    """空候选早退，不发 UPDATE 也不发回读那一发。

    「本篇没有待判死的行」是正常结果（全链早已跑完、或这篇从来没排过队），但它在返回值上与
    「压根没查」同形——所以调用方只在真的调过之后取那个数（`removal.py` 的 `jobs_rejected`），
    而这里钉的是「没活干就别发语句」：一次软删对一篇干净的文档发三条语句，是把 200 做成
    一次无谓的行锁主张。
    """
    tenant = make_tenant(db_session, slug="discard-empty")
    kb = make_kb(db_session, tenant)
    quiet = make_document(db_session, tenant, kb, title="跑完的那篇")
    done = _pending(
        db_session,
        tenant_id=int(tenant.id),
        document_id=int(quiet.id),
        kind=JobKind.INDEX,
        status=JobStatus.SUCCEEDED,
    )

    with traced(db_session) as captured:
        frozen = _discard(db_session, int(tenant.id), int(quiet.id), kinds=ALL_FROZEN)

    assert frozen == ()
    assert updates(captured, "ingest_job") == []
    # 正对照：这篇**有**作业行，只是没有 pending 的——否则「零条语句」可以来自「表是空的」
    assert _row(db_session, int(done.id)).status == JobStatus.SUCCEEDED.value


# ---------------------------------------------------------------- 只判 pending


@pytest.mark.parametrize(
    "status",
    [
        JobStatus.RUNNING,
        JobStatus.SUCCEEDED,
        JobStatus.FAILED,
        JobStatus.REJECTED,
        JobStatus.CANCELED,
    ],
)
def test_a_row_that_is_not_pending_is_left_exactly_as_it_was(
    db_session: Session, status: JobStatus
) -> None:
    """五种非 pending 档位逐档不动。两条理由各挡一半：

    - `RUNNING`：持有者还在写 MySQL，强写成终态会让它的 `succeed` / `fail` 撞 `_require_holder`，
      且那一次**真实结果一起丢**。running 的一半归 worker 入口判定（`job_document_deleted`）。
    - 其余四档：终态不可重复施加。`REJECTED` 自己也在名单里——第二次冻结会把 `finished_at`
      与 `last_error` 换成另一套说法，审计就对不上账（与 `abandon` 那一族的同一条判据）。

    断的是**逐列不变**而不是「状态没变」：`finished_at` 被顺手盖上时刻，状态断言看不出来。
    """
    tenant = make_tenant(db_session, slug=f"discard-{status.value}")
    document = make_document(db_session, tenant, make_kb(db_session, tenant))
    job = _pending(
        db_session,
        tenant_id=int(tenant.id),
        document_id=int(document.id),
        kind=JobKind.PARSE,
        status=status,
    )
    before = _row(db_session, int(job.id))
    snapshot = (before.status, before.finished_at, before.last_error, before.attempts)

    with traced(db_session) as captured:
        frozen = _discard(db_session, int(tenant.id), int(document.id), kinds=ALL_FROZEN)

    assert frozen == ()
    assert updates(captured, "ingest_job") == []
    after = _row(db_session, int(job.id))
    assert (after.status, after.finished_at, after.last_error, after.attempts) == snapshot


def test_the_pending_predicate_is_in_the_update_and_not_only_in_the_read(
    db_session: Session,
) -> None:
    """UPDATE 自己带 `status = 'pending'`：候选读与批量写之间那一格是安全网。

    真库上 `FOR UPDATE` 已经把候选按住，这一遍看着多余；SQLite 上它是 no-op，于是这条谓词
    **恰好是本地唯一挡得住「读到时 pending、写时已被领走」的东西**。摘掉它，本通道就会覆盖掉
    一次已经发生的真实结果——比留一条没判死的行更坏。所以断的是落到 SQL 的谓词，不是行为。
    """
    tenant = make_tenant(db_session, slug="discard-pending-predicate")
    document = make_document(db_session, tenant, make_kb(db_session, tenant))
    _pending(
        db_session,
        tenant_id=int(tenant.id),
        document_id=int(document.id),
        kind=JobKind.PARSE,
    )

    with traced(db_session) as captured:
        _discard(db_session, int(tenant.id), int(document.id), kinds=ALL_FROZEN)

    stmt, params = only_update(captured, "ingest_job", "status")
    assert "status" in where_clause(" ".join(stmt.split()))
    assert JobStatus.PENDING.value in flat_parameters(params)


def test_a_row_taken_over_between_the_write_and_the_read_is_not_reported(
    db_session: Session,
) -> None:
    """返回值来自**第三遍回读**，不来自候选集、也不来自 rowcount（规矩 12）。

    窗口是真位置（UPDATE 之后、回读之前），来源是假的（同一连接同一事务里注入，不是第二条连接
    ——库级写锁让后者在 SQLite 上跑不起来）。两行都先被 UPDATE 命中，注入把其中一行改回 running：

    - 若实现 `return candidates`，红话是「被抢走那行也在返回值里」；
    - 若实现 `return result.rowcount`：那一发确实改了两行（`stolen` 那行是**之后**被注入翻回去的，
      不在这条语句的账上），所以匹配数与改变数在这里都是 **2**——**本发对两种口径不分辨**。
      原 docstring 写的「MySQL 报 1」是双重错：既把口径差安在方言上（规矩 12 已于 2026-12-16
      步 C' 改口成「随客户端变」），又误读了注入时刻。它钉住的仍是那句更弱的、也是唯一承重的话：
      返回值不许来自这个数。

    未冻那一行同时作正对照，否则「返回值只有 1 条」可以由「回读压根没发」得到。
    """
    tenant = make_tenant(db_session, slug="discard-readback")
    document = make_document(db_session, tenant, make_kb(db_session, tenant))
    stolen = _pending(
        db_session,
        tenant_id=int(tenant.id),
        document_id=int(document.id),
        kind=JobKind.PARSE,
    )
    kept = _pending(
        db_session,
        tenant_id=int(tenant.id),
        document_id=int(document.id),
        kind=JobKind.CHUNK,
    )
    db_session.expire_all()

    def _taken_over(conn: Any) -> None:
        # 参数绑定而不是拼串：注入的是一条真语句，形状不能比被测代码更松
        conn.execute(
            raw_sql("UPDATE ingest_job SET status = :st WHERE id = :i"),
            {"st": JobStatus.RUNNING.value, "i": int(stolen.id)},
        )

    with inject_after_update(
        db_session, table="ingest_job", after_column="status", action=_taken_over
    ):
        frozen = _discard(db_session, int(tenant.id), int(document.id), kinds=ALL_FROZEN)

    assert frozen == (int(kept.id),)
    assert _row(db_session, int(stolen.id)).status == JobStatus.RUNNING.value
    assert _row(db_session, int(kept.id)).status == JobStatus.REJECTED.value


# ------------------------------------------------------------- kind 白名单与键


def test_a_kind_outside_the_whitelist_survives_the_freeze(db_session: Session) -> None:
    """白名单窄到 kind 一级：不在名单里那行逐字不动。

    `removal.py` 的白名单刻意不是 `JobKind` 全集（新增 kind 要过 review），那条守卫用例住在
    `tests/test_api_documents_delete.py`；这里钉的是「通道自己也真的按 kind 过滤」——否则
    白名单只是一份装饰性的清单，实际冻结的还是全集。
    """
    tenant = make_tenant(db_session, slug="discard-kind-filter")
    document = make_document(db_session, tenant, make_kb(db_session, tenant))
    kept = _pending(
        db_session,
        tenant_id=int(tenant.id),
        document_id=int(document.id),
        kind=JobKind.REINDEX_ALL,
    )
    frozen = _pending(
        db_session,
        tenant_id=int(tenant.id),
        document_id=int(document.id),
        kind=JobKind.PARSE,
    )

    assert _discard(db_session, int(tenant.id), int(document.id), kinds=(JobKind.PARSE,)) == (
        int(frozen.id),
    )
    assert _row(db_session, int(kept.id)).status == JobStatus.PENDING.value


def test_an_acl_recompute_row_with_no_version_is_still_frozen(db_session: Session) -> None:
    """判据键是 `document_id`：`ACL_RECOMPUTE` 行的 `version_id` 恒 NULL 也照样冻得住。

    这一条是整族里最容易悄悄写错的一格——按 `version_id IN (…)` 过滤在四条 hop 行上**全对**，
    只有软删最该清的那一族漏掉，而漏掉的后果不是报错是噪声：那一行跑起来只会撞 materialize 的
    409，一路烧到 `failed`（fail-closed，但白烧三轮）。所以用例刻意把靶子造成 `version_id=None`。
    """
    tenant = make_tenant(db_session, slug="discard-acl-row")
    document = make_document(db_session, tenant, make_kb(db_session, tenant))
    job = _pending(
        db_session,
        tenant_id=int(tenant.id),
        document_id=int(document.id),
        kind=JobKind.ACL_RECOMPUTE,
        version_id=None,
    )

    assert _discard(db_session, int(tenant.id), int(document.id), kinds=ALL_FROZEN) == (
        int(job.id),
    )
    assert _row(db_session, int(job.id)).version_id is None
    assert _row(db_session, int(job.id)).status == JobStatus.REJECTED.value


def test_another_documents_jobs_are_left_alone(db_session: Session) -> None:
    """同一租户、同一 kind、另一篇文档——必须不动。

    与跨租户那条（下面）成对：一条挡「少写了 document 谓词」，一条挡「少写了 tenant 谓词」。
    两格在单租户测试库里各只有一半形状，缺另一条就分不清是谁在起作用。
    """
    tenant = make_tenant(db_session, slug="discard-other-doc")
    kb = make_kb(db_session, tenant)
    target = make_document(db_session, tenant, kb, title="报销制度")
    neighbour = make_document(db_session, tenant, kb, title="差旅制度")
    victim = _pending(
        db_session,
        tenant_id=int(tenant.id),
        document_id=int(target.id),
        kind=JobKind.PARSE,
    )
    untouched = _pending(
        db_session,
        tenant_id=int(tenant.id),
        document_id=int(neighbour.id),
        kind=JobKind.PARSE,
    )

    assert _discard(db_session, int(tenant.id), int(target.id), kinds=ALL_FROZEN) == (
        int(victim.id),
    )
    assert _row(db_session, int(untouched.id)).status == JobStatus.PENDING.value


def test_the_tenant_predicate_is_in_the_sql(db_session: Session) -> None:
    """规矩 14：候选读的谓词带 `tenant_id`，且绑定参数里真是那个租户。

    形状与值都要断。只看 `tenant_id` 出现在 SQL 里挡不住「谓词拼对了但传了别人的 id」，
    而在单租户库里跑行为又永远看不出漏写——软删这一族是全仓第一批
    「按 (tenant, document) 两个键批量写终态」的通路。
    """
    tenant = make_tenant(db_session, slug="discard-tenant-sql")
    document = make_document(db_session, tenant, make_kb(db_session, tenant))
    _pending(
        db_session,
        tenant_id=int(tenant.id),
        document_id=int(document.id),
        kind=JobKind.PARSE,
    )

    with traced(db_session) as captured:
        _discard(db_session, int(tenant.id), int(document.id), kinds=ALL_FROZEN)

    candidate_read = next(
        (item for item in captured if "FROM ingest_job" in " ".join(item[0].split())[:400]), None
    )
    assert candidate_read is not None
    statement, params = candidate_read
    assert "tenant_id" in where_clause(" ".join(statement.split()))
    assert int(tenant.id) in flat_parameters(params)


def test_a_cross_tenant_lookalike_coordinate_freezes_nothing(db_session: Session) -> None:
    """B 租户拿着 A 的 `document_id` 调本通道：零冻结、零 UPDATE。

    这一格在替身级**只有靠谓词才挡得住**：`document_id` 是全局自增的，所以「按 id 匹配」在两种
    引擎上都真能命中那一行。外键不会替你挡（`ingest_job.document_id` 只要求那行存在，
    不要求同租户），所以判据必须写在 SQL 里，而这里证的正是它写在谓词里而不是取回来再比。
    """
    owner = make_tenant(db_session, slug="discard-owner")
    intruder = make_tenant(db_session, slug="discard-intruder")
    document = make_document(db_session, owner, make_kb(db_session, owner))
    job = _pending(
        db_session,
        tenant_id=int(owner.id),
        document_id=int(document.id),
        kind=JobKind.PARSE,
    )

    with traced(db_session) as captured:
        frozen = _discard(db_session, int(intruder.id), int(document.id), kinds=ALL_FROZEN)

    assert frozen == ()
    assert updates(captured, "ingest_job") == []
    assert _row(db_session, int(job.id)).status == JobStatus.PENDING.value


# ---------------------------------------------------------------- 入参的边界


def test_the_whitelist_must_not_be_empty(db_session: Session) -> None:
    """空 `kinds` 报错而不是当成「什么都不做」。

    传空的人以为自己没判掉任何东西，实际拿到一个长度 0 的返回元组——与「本篇确实没有 pending 行」
    逐字相同。这一族下界一放开，故障就长得跟正常结果一样（`checks.require_limit` 的 `limit=0`
    是同一条教训）。而且这一条**必须早于任何语句**，否则「先查再报错」把一次调用配置错
    变成一批被锁住的行。
    """
    tenant = make_tenant(db_session, slug="discard-empty-kinds")
    document = make_document(db_session, tenant, make_kb(db_session, tenant))
    job = _pending(
        db_session,
        tenant_id=int(tenant.id),
        document_id=int(document.id),
        kind=JobKind.PARSE,
    )

    with traced(db_session) as captured, pytest.raises(ValueError):
        _discard(db_session, int(tenant.id), int(document.id), kinds=())

    assert captured == []
    assert _row(db_session, int(job.id)).status == JobStatus.PENDING.value


def test_a_bare_string_kind_is_refused_instead_of_coerced(db_session: Session) -> None:
    """只认成员，不做裸串归一——与 `claim._coerce_kinds` 刻意不同。

    那一枚的入参来自 worker 注册表（可能有配置与命令行），容错有实际收益；这里的 `kinds` 是
    **我们自己模块里的一个常量**，容错它只会多养一份「什么算合法 kind」的判据。真下场也不是静默：
    `enum_column` 的绑定层会抛 `LookupError`，形状难看（规矩 21 那族），所以宁可在入口就报得清楚。
    """
    tenant = make_tenant(db_session, slug="discard-bare-kind")
    document = make_document(db_session, tenant, make_kb(db_session, tenant))

    with pytest.raises(ValueError):
        _discard(db_session, int(tenant.id), int(document.id), kinds=("parse",))


def test_the_declared_order_is_normalized_to_the_enum_order(db_session: Session) -> None:
    """`kinds` 逆序声明，落到 SQL 的 `IN (…)` 仍按 `JobKind` 声明序。

    集合的迭代次序带 `PYTHONHASHSEED`，跨进程会漂；一旦有人拿语句文本对拍（本仓 `sql_trace_support`
    那族断言就是），参数顺序漂移会红成「谓词变了」。归一化在 `_require_kind_whitelist` 里做，
    这条钉的是它真的做到了——断的是**绑定参数里两个值的相对次序**，不是集合相等。
    """
    tenant = make_tenant(db_session, slug="discard-order")
    document = make_document(db_session, tenant, make_kb(db_session, tenant))
    _pending(
        db_session,
        tenant_id=int(tenant.id),
        document_id=int(document.id),
        kind=JobKind.INDEX,
    )

    with traced(db_session) as captured:
        _discard(db_session, int(tenant.id), int(document.id), kinds=(JobKind.INDEX, JobKind.PARSE))

    candidate_read = next(
        item for item in captured if "FROM ingest_job" in " ".join(item[0].split())[:400]
    )
    values = [v for v in flat_parameters(candidate_read[1]) if isinstance(v, str)]
    assert JobKind.PARSE.value in values
    assert JobKind.INDEX.value in values
    assert values.index(JobKind.PARSE.value) < values.index(JobKind.INDEX.value)


@pytest.mark.parametrize(
    ("kwargs", "note"),
    [
        ({"tenant_id": 0}, "租户 0 不是合法坐标"),
        ({"tenant_id": -1}, "负数同理"),
        ({"document_id": 0}, "文档 0 会冻掉一批发错的谓词"),
        ({"document_id": None}, "None 不是「不填」而是「少写了一列」"),
    ],
)
def test_a_nonsense_coordinate_is_refused_before_any_statement(
    db_session: Session, kwargs: dict[str, Any], note: str
) -> None:
    """坐标形状在触库前就拒。`note` 说的是这一格为什么单独存在，四条各挡一种写歪。

    最阴的是 `document_id=None`：`IngestJob.document_id` 可空（`REINDEX_ALL` 不挂文档），
    所以 `document_id IS NULL` 是一条**语法合法、语义是「全库无主作业」**的谓词——放它过去，
    一次调用错就判死了别人的 `REINDEX_ALL` 行，且 HTTP 侧回 200。
    """
    tenant = make_tenant(db_session, slug="discard-coordinate")
    document = make_document(db_session, tenant, make_kb(db_session, tenant))
    orphan = _pending(
        db_session,
        tenant_id=int(tenant.id),
        document_id=int(document.id),
        kind=JobKind.PARSE,
    )
    args = {"tenant_id": int(tenant.id), "document_id": int(document.id)} | kwargs

    with traced(db_session) as captured, pytest.raises(ValueError):
        _discard(db_session, kinds=ALL_FROZEN, **args)

    assert captured == [], note
    assert _row(db_session, int(orphan.id)).status == JobStatus.PENDING.value


def test_an_aware_clock_is_refused(db_session: Session) -> None:
    """带时区的 `now` 直接拒，不洗成 naive——与全部时间入口同一条口径（`workers/__init__.py`）。

    `finished_at` 按裸 UTC 存储，混用会让「删除那一刻」在账目上凭空偏 8 小时；而这里更近的一层是：
    同一个时刻也是软删端点写进 `document.deleted_at` 的那一个（`removal.py` 注入一次时钟），
    两处各读一次就已经是两个时刻了。
    """
    tenant = make_tenant(db_session, slug="discard-aware")
    document = make_document(db_session, tenant, make_kb(db_session, tenant))
    job = _pending(
        db_session,
        tenant_id=int(tenant.id),
        document_id=int(document.id),
        kind=JobKind.PARSE,
    )

    with pytest.raises(ValueError):
        discard_pending(
            db_session,
            tenant_id=int(tenant.id),
            document_id=int(document.id),
            kinds=ALL_FROZEN,
            now=T0.replace(tzinfo=UTC),
            error=FROZEN_TEXT,
        )
    assert _row(db_session, int(job.id)).status == JobStatus.PENDING.value


# --------------------------------------------------------- 不许留下的与该留的


def test_it_keeps_attempts_run_after_and_the_lease_columns(db_session: Session) -> None:
    """三个「不写」逐个点名，且 `attempts` 的靶子刻意 >0。

    `pending` 行**可以** `attempts > 0`——`fail` 退回 pending 时留着真实计数。判死如果顺手
    `attempts = 0` 或凑成上限，就把「这条被跑过几次」这唯一一本账改了（`abandon` 同一条取舍）。
    `run_after` 保留旧值：终态上给一个「下次可跑时间」是假承诺，而旧值是上次退避的留痕。
    租约两列**读成空转的真话**：pending 行由 `claim` 的语义保证恒 NULL，我们既没保留也没清掉
    什么，只是没碰——写成「主动保留租约留痕」就是假话，那一列上压根没有留痕。
    """
    tenant = make_tenant(db_session, slug="discard-untouched")
    document = make_document(db_session, tenant, make_kb(db_session, tenant))
    version = make_version(db_session, tenant, document)
    job = _pending(
        db_session,
        tenant_id=int(tenant.id),
        document_id=int(document.id),
        kind=JobKind.PARSE,
        version_id=int(version.id),
    )
    job.attempts = 2
    job.run_after = T0 - timedelta(minutes=5)
    db_session.flush()

    _discard(db_session, int(tenant.id), int(document.id), kinds=ALL_FROZEN)

    fresh = _row(db_session, int(job.id))
    assert fresh.attempts == 2
    assert fresh.run_after == T0 - timedelta(minutes=5)
    assert fresh.locked_by is None
    assert fresh.locked_at is None
    assert fresh.started_at is None
    assert int(fresh.version_id or 0) == int(version.id)


def test_the_error_text_is_kept_verbatim_and_only_truncated(db_session: Session) -> None:
    """文本由调用方给，本通道**不改写、不补前缀**，只过列宽截断。

    留痕的整体形状只能有一个产地：worker 侧折的是「异常类名: 消息 detail={…}」
    （`runner._failure_text`），HTTP 侧这一族是另一句人话。两处各拼一半，运维就不知道
    grep 什么能搜到这一列（规矩 10——软删的两种死法在 `last_error` 上也必须分得开）。
    截断那一支同时在场作正对照：它证明「逐字」不是「什么都没做」的另一种说法。
    """
    tenant = make_tenant(db_session, slug="discard-text")
    kb = make_kb(db_session, tenant)
    short_doc = make_document(db_session, tenant, kb, title="短")
    long_doc = make_document(db_session, tenant, kb, title="长")
    short = _pending(
        db_session,
        tenant_id=int(tenant.id),
        document_id=int(short_doc.id),
        kind=JobKind.PARSE,
    )
    long_job = _pending(
        db_session,
        tenant_id=int(tenant.id),
        document_id=int(long_doc.id),
        kind=JobKind.PARSE,
    )

    _discard(db_session, int(tenant.id), int(short_doc.id), kinds=ALL_FROZEN)
    verbose = "document_deleted: " + "补" * (ERROR_TEXT_MAX_LENGTH + 50)
    discard_pending(
        db_session,
        tenant_id=int(tenant.id),
        document_id=int(long_doc.id),
        kinds=ALL_FROZEN,
        now=T0,
        error=verbose,
    )

    assert _row(db_session, int(short.id)).last_error == FROZEN_TEXT
    stored = _row(db_session, int(long_job.id)).last_error or ""
    assert len(stored) < len(verbose)
    assert "截断" in stored


def test_the_version_row_is_not_touched(db_session: Session) -> None:
    """冻结作业不推 `DocumentVersion.status`：作业与版本是两个主体的状态。

    与 `test_workers_abandon.py::test_abandoning_leaves_the_version_row_alone` 同一条取舍，
    在这里重钉一遍是因为本通道**批量**写 job 行，「顺手把版本也标一下」比单行通道更容易写出来
    （一条 UPDATE 之后加一句 `UPDATE document_version SET status=…` 看起来只是把账做齐）。
    联动需要一个降级码（`workers.md` 那条未收口），不在本轮。
    """
    tenant = make_tenant(db_session, slug="discard-version")
    document = make_document(db_session, tenant, make_kb(db_session, tenant))
    version = make_version(db_session, tenant, document)
    _pending(
        db_session,
        tenant_id=int(tenant.id),
        document_id=int(document.id),
        kind=JobKind.CHUNK,
        version_id=int(version.id),
    )
    db_session.expire_all()
    before = db_session.get(DocumentVersion, version.id)
    assert before is not None
    before_status = before.status

    with traced(db_session) as captured:
        _discard(db_session, int(tenant.id), int(document.id), kinds=ALL_FROZEN)

    assert updates(captured, "document_version") == []
    db_session.expire_all()
    after = db_session.get(DocumentVersion, version.id)
    assert after is not None
    assert after.status == before_status


def test_the_channel_flushes_but_never_opens_a_transaction(db_session: Session) -> None:
    """只 flush 不提交：调用方（HTTP 侧的 `get_session`）持有 unit of work。

    墓碑与这批终态必须**同一次提交**出去——分开提交就存在「作业已判死而墓碑未落」这个中间态
    被别人读到（`removal.py` 口径二那句顺序的兑现处之一）。`settle.py` 不在 worker 事务配额表里，
    那是 `(0, 0)` 的默认值而不是豁免，改表不是修法。
    """
    tenant = make_tenant(db_session, slug="discard-transaction")
    document = make_document(db_session, tenant, make_kb(db_session, tenant))
    _pending(
        db_session,
        tenant_id=int(tenant.id),
        document_id=int(document.id),
        kind=JobKind.PARSE,
    )

    with traced(db_session) as captured:
        _discard(db_session, int(tenant.id), int(document.id), kinds=ALL_FROZEN)

    assert transaction_verdicts(captured) == []


def test_the_candidate_read_is_locked_in_the_source(db_session: Session) -> None:
    """候选读带 `FOR UPDATE`——这一格**只能按源码 AST 证**。

    与 `tests/test_api_jobs.py::test_the_read_path_takes_no_row_lock` 是同一条能力的两侧：那边
    断「没有」，这边断「有」。同一个理由——SQLite 方言在编译期把 `FOR UPDATE` 整段丢掉
    （`test_workers_claim.py:987-1002`），所以「录下的 SQL 里没有 FOR UPDATE」是恒绿断言，
    按语句证锁的存在等于没证。恒绿的守卫比没有守卫更糟。

    扫的是**函数节点**而不是整个模块：`settle.py` 里 `_lock_job` 早就有一处 `with_for_update`
    （`succeed` / `fail` / `abandon` 共用），按模块扫会让本条在 `discard_pending` 被摘掉锁之后
    照样绿。正对照给的是同函数里另一件确实在做的事，否则「AST 里一个调用都没有」也能通过。
    """
    tree = ast.parse(inspect.getsource(settle_module.discard_pending))

    calls = {
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }

    assert "with_for_update" in calls
    assert "commit" not in calls
    assert "rollback" not in calls
    assert {"scalars", "execute", "all", "in_"} <= calls


def test_the_batch_write_touches_exactly_three_columns(db_session: Session) -> None:
    """SET 子句恰好 `status` / `last_error` / `finished_at` 三列，`updated_at` 由 mixin 带。

    多写一列在替身级毫无症状（SQLite 照收），而这里最容易混进来的正是「顺手把 `attempts` 凑满」
    与「把 `run_after` 清掉」——两条都有别处用例钉着（上面那条），这一条钉的是**语句形状**，
    于是「写了但值没变」那种变异也躲不过：它改的是 SET 的列集，不只是值。
    """
    tenant = make_tenant(db_session, slug="discard-set-columns")
    document = make_document(db_session, tenant, make_kb(db_session, tenant))
    _pending(
        db_session,
        tenant_id=int(tenant.id),
        document_id=int(document.id),
        kind=JobKind.PARSE,
    )

    with traced(db_session) as captured:
        _discard(db_session, int(tenant.id), int(document.id), kinds=ALL_FROZEN)

    stmt, _ = only_update(captured, "ingest_job", "finished_at")
    assert update_setting(" ".join(stmt.split())) == {
        "status",
        "last_error",
        "finished_at",
        "updated_at",
    }
