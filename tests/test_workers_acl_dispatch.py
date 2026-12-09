"""触发点 → 一条 `ACL_RECOMPUTE`：计划表进队列的唯一入口。

计划本身（哪个触发点该重写、该失效哪层缓存）由 `tests/test_acl_recompute.py` 钉，键的拼法与
列宽由 `test_acl_recompute.py` 的 `dedupe_key` 那组钉。本文件只管**接线**那几件事，每件都是
「接错了不会红」的形状：

1. **排不排由计划说**：五个文档触发点各落一行，四个组织事件返回 `None` 且**零行**。后面那半
   条容易写反——给组织事件也排一行，撤销不会失败，只会**延迟**到有 worker 领到它的那一刻，
   而那个窗口里文档照旧可见。
2. **键与坐标的形状**：`document_id` 走列、`version_id` 恒为 `None`、payload 只有 `trigger`。
   把 `version_id` 带上就把「刷这篇文档全部版本」做成了「只刷这一版」，而那恰是撤销滞留的形状。
3. **幂等的作用域**：同 (租户, 触发点, 文档, 批次) 找回同一行；换批次必须新排一行（终态行不删，
   键的唯一约束是永久的）；别的租户占了同一个键串**不能**被本租户的派发找回（0003 那条）。
4. **形状错在任何库操作之前**：坏 id / 坏 trigger / 非字符串 batch 报的是 `ValueError`，
   而「文档不存在」报的是 `JobStateError`。这一对区别就是守卫顺序的证据——少一层，
   `document_id="7"` 会以 `dedupe_key` 里那句裸 `TypeError` 出场（实测），既不是 4xx 也指不回列名。
   守卫相对**计划表**的位置另有一层：`enqueue` 自己也校验三个坐标，所以只测会排队的那五个触发点
   时，「守卫挪到 `enqueues_job` 之后」根本看不出来（变异验过：30 条全绿）。只有拿组织事件喂坏
   坐标，才逼出「这一层的守卫」与「先判要不要排队」的先后。
5. **只 flush**：派发要与「改档位」落在调用方同一个 unit of work 里。回滚后零行是这件事
   唯一的可观测形式；在这里提交会拆掉调用方的原子性而没有任何报错。

全部在同步 `db_session`（SQLite 内存库）上真跑，无索引替身：本模块一条 RPC 都不发。
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import String, cast, func, select
from sqlalchemy.orm import Session

import factories as f
from kb.core.errors import AppError
from kb.db.models import Document, IngestJob, Tenant
from kb.db.models.enums import JobKind
from kb.services.acl import AclTrigger, dedupe_key
from kb.workers.dispatch import TRIGGER_PAYLOAD_KEY, dispatch_acl_change
from kb.workers.errors import JobStateError
from kb.workers.queue import enqueue

#: 会排队的五个与不排队的四个，写成字面量而不是从 `enqueues_job` 反推。
#: 从被测函数推导会让「计划表被改窄」这条改动在这里**全绿**——而那正是需要有人看一眼的时刻。
QUEUING = (
    AclTrigger.DOCUMENT_LEVEL_CHANGED,
    AclTrigger.DOCUMENT_OWNER_DEPT_CHANGED,
    AclTrigger.GRANT_ADDED,
    AclTrigger.GRANT_REVOKED,
    AclTrigger.VERSION_ACTIVATED,
)
SIDE_EFFECT_FREE = (
    AclTrigger.DEPARTMENT_MOVED,
    AclTrigger.USER_MEMBERSHIP_CHANGED,
    AclTrigger.LABEL_MEMBERSHIP_CHANGED,
    AclTrigger.USER_LEFT,
)

BATCH = "sync-2026-12-09"


def _world(session: Session, *, slug: str = "acme") -> tuple[Tenant, Document]:
    """一个租户加一篇文档。派发只认这两个坐标，不需要版本与分块。

    `slug` 可传：租户 slug 全库唯一，两租户那一组必须换名，否则先炸的是 `IntegrityError`。
    """
    tenant = f.make_tenant(session, slug)
    kb = f.make_kb(session, tenant, slug="hr")
    return tenant, f.make_document(session, tenant, kb)


def _dispatch(
    session: Session,
    tenant: Tenant,
    document: Document,
    trigger: Any = AclTrigger.GRANT_REVOKED,
    batch: Any = BATCH,
) -> IngestJob | None:
    return dispatch_acl_change(
        session,
        tenant_id=tenant.id,
        trigger=trigger,
        document_id=document.id,
        batch=batch,
    )


def _send(
    session: Session, tenant: Tenant, *, document_id: Any, batch: Any = BATCH
) -> IngestJob | None:
    """只换 `document_id` 的派发入口，给坏坐标那两条用（`_dispatch` 传的是真文档）。"""
    return dispatch_acl_change(
        session,
        tenant_id=tenant.id,
        trigger=AclTrigger.GRANT_REVOKED,
        document_id=document_id,
        batch=batch,
    )


def _job_view(session: Session, job_id: int) -> dict[str, Any]:
    """逐列 + CAST 读回一行。

    不加载实体：`kind` / `status` 是 `enum_column`，脏值会在行加载期抛裸 `LookupError`
    （CLAUDE.md「枚举列的读路径」）。本文件读的都是合法值，但这条读法让「库里躺着一行脏 kind」
    那种现场将来也能被读出来，而不是让断言先炸。
    """
    row = session.execute(
        select(
            IngestJob.tenant_id,
            cast(IngestJob.kind, String()),
            cast(IngestJob.status, String()),
            IngestJob.document_id,
            IngestJob.version_id,
            IngestJob.dedupe_key,
            IngestJob.payload,
        ).where(IngestJob.id == job_id)
    ).one()
    return {
        "tenant_id": int(row[0]),
        "kind": str(row[1]),
        "status": str(row[2]),
        "document_id": row[3],
        "version_id": row[4],
        "dedupe_key": row[5],
        "payload": dict(row[6] or {}),
    }


def _job_count(session: Session) -> int:
    return int(session.execute(select(func.count()).select_from(IngestJob)).scalar_one())


# ---------------------------------------------------------------------------
# 1. 排不排由计划说
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("trigger", QUEUING, ids=[item.value for item in QUEUING])
def test_a_document_trigger_lands_exactly_one_row(db_session: Session, trigger: AclTrigger) -> None:
    """五个文档触发点各自落成同一形状：一行 `ACL_RECOMPUTE`，坐标在列上。

    四件事一起断，每件都对应一种「接错了也不红」的接法：
    `kind` 接错（排成 `EMBED`）会让作业被 EMBED handler 领走，拿一条没有 `version_id` 的
    任务去重算向量，报 409 而不是刷权限；`document_id` 没进列则 `_require_target` 根本不校验
    它属不属于本租户；`version_id` 带了就把「全版本重写」降级成「只刷这一版」。
    """
    tenant, document = _world(db_session)

    job = _dispatch(db_session, tenant, document, trigger)

    assert job is not None
    assert _job_count(db_session) == 1
    view = _job_view(db_session, int(job.id))
    assert view["kind"] == JobKind.ACL_RECOMPUTE.value
    assert view["status"] == "pending"
    assert view["tenant_id"] == int(tenant.id)
    assert view["document_id"] == int(document.id)
    assert view["version_id"] is None
    assert view["payload"] == {TRIGGER_PAYLOAD_KEY: trigger.value}


@pytest.mark.parametrize("trigger", SIDE_EFFECT_FREE, ids=[item.value for item in SIDE_EFFECT_FREE])
def test_an_org_event_queues_nothing_and_writes_no_row(
    db_session: Session, trigger: AclTrigger
) -> None:
    """四个组织事件：返回 `None`，且队列表**一行没多**。

    排一行是**错的**而不是多余的：部门移动后正确处置是「查询期展开自然收窄」，落一行 job 反而
    把收权推迟到「有 worker 领到它」那一刻——那个窗口里文档照旧可见。返回 `None` 而不抛错也是
    同一件事：「这个触发点不排异步任务」是计划的正常分支，抛错会让入口脚本给每个调岗发一条失败。

    `None` 与「抛了个不排队的错」在只断「没炸」的用例里长得一样，所以这里断的是**行数**。
    """
    tenant, document = _world(db_session)

    assert _dispatch(db_session, tenant, document, trigger) is None
    assert _job_count(db_session) == 0


# ---------------------------------------------------------------------------
# 2. 键与幂等的作用域
# ---------------------------------------------------------------------------


def test_replaying_the_same_batch_returns_the_same_row(db_session: Session) -> None:
    """同批内重复派发找回**同一行**：一次导入既改档位又加授权，不该排两条重算。

    断的是 `id` 相同而不只是「两行键相同」——后者会被「查到了却没复用，又插一条」放行，
    而那条恰好被唯一约束炸成 `IntegrityError`（500）之前，看起来和幂等一模一样。
    """
    tenant, document = _world(db_session)
    first = _dispatch(db_session, tenant, document, AclTrigger.DOCUMENT_LEVEL_CHANGED)
    assert first is not None

    again = _dispatch(db_session, tenant, document, AclTrigger.DOCUMENT_LEVEL_CHANGED)

    assert again is not None
    assert int(again.id) == int(first.id)
    assert _job_count(db_session) == 1


def test_a_later_batch_for_the_same_document_is_a_new_job(db_session: Session) -> None:
    """换批次必须再排一行。`batch` 是必填参数的全部理由就在这一条。

    `ingest_job` 的终态行只改状态、不删行，因此 `(tenant_id, dedupe_key)` 的唯一约束是**永久**
    的。键里若只有 (触发点, 文档)，「一周后同一文档又收了一次权」会被判成重复事件丢掉——
    向量库停在上一轮「还能看见」的状态，撤销静默不生效。这正是最难查的那类越权：没有任何报错。
    """
    tenant, document = _world(db_session)
    morning = _dispatch(db_session, tenant, document, batch="sync-morning")
    assert morning is not None

    evening = _dispatch(db_session, tenant, document, batch="sync-evening")

    assert evening is not None
    assert int(evening.id) != int(morning.id)
    assert _job_count(db_session) == 2


def test_another_tenants_row_with_the_same_key_is_not_reused(db_session: Session) -> None:
    """别的租户占了同一个键串，本租户的派发照样新排一行。

    这是 0003 那条跨层规矩在派发路径上的探针。写法上刻意**先**用 `enqueue` 手工占住那个键：
    两篇文档的 id 不同，所以「两个租户各派一次」根本构造不出同键，看起来在测租户隔离而实际
    什么都没测。占住之后，谓词少了 tenant 条件就会把 B 的那一行当自己的返回——B 的 worker 领走
    一篇不属于它的文档去重算，顺带让 A 的撤销永远没人跑。两种坏法都不报错。
    """
    theirs, their_doc = _world(db_session, slug="other")
    mine, my_doc = _world(db_session, slug="acme")
    key = dedupe_key(AclTrigger.GRANT_REVOKED, int(my_doc.id), batch=BATCH)
    stolen = enqueue(
        db_session,
        tenant_id=int(theirs.id),
        kind=JobKind.ACL_RECOMPUTE,
        dedupe_key=key,
        document_id=int(their_doc.id),
    )
    db_session.flush()

    job = _dispatch(db_session, mine, my_doc)

    assert job is not None
    assert int(job.id) != int(stolen.id)
    view = _job_view(db_session, int(job.id))
    assert view["dedupe_key"] == key
    assert view["tenant_id"] == int(mine.id)
    assert _job_view(db_session, int(stolen.id))["tenant_id"] == int(theirs.id)


# ---------------------------------------------------------------------------
# 3. 形状错挡在触库之前
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad",
    [True, 0, -1, "7", None],
    ids=["bool", "zero", "neg", "str", "none"],
)
def test_a_malformed_document_coordinate_is_a_shape_error(db_session: Session, bad: Any) -> None:
    """坏 `document_id` → 裸 `ValueError` 且**零行**，不是 `AppError` 那一族。

    「形状不对」与「库里没有这一行」必须分得开：前者是调用方传错参数（422 的料），后者是数据
    对不上（409 的料）。`core/errors.py` 只把 `AppError` 映射成 4xx，所以这里断的两件事是
    **不是 AppError** 与**报的是正整数那一句**。

    这一条同时是守卫顺序的探针（变异验过）：摘掉 `require_positive_id` 后，`0` 与 `-1` 会先走进
    `dedupe_key` 报成「document_id 非法：0」（另一个口径、另一句话），`"7"` 直接以裸 `TypeError`
    出场，`None` 以裸 `AttributeError` 出场。三种都不是 4xx，也不指向这一列。
    """
    tenant, _document = _world(db_session)

    with pytest.raises(ValueError) as caught:
        _send(db_session, tenant, document_id=bad)

    assert "document_id" in str(caught.value)
    assert "正整数" in str(caught.value)
    assert not isinstance(caught.value, AppError)
    assert _job_count(db_session) == 0


def test_a_missing_document_is_a_conflict_not_a_shape_error(db_session: Session) -> None:
    """正整数但库里没有：报 409（`JobStateError`），由 `enqueue._require_target` 出。

    与上一条成对。只测「坏形状报 ValueError」挡不住「守卫挪到查询之后」——那种顺序下本条
    也报 ValueError（查询先炸），两条一起才说清**谁先判**。
    """
    tenant, _ = _world(db_session)

    with pytest.raises(JobStateError):
        _send(db_session, tenant, document_id=999_999)


@pytest.mark.parametrize("bad", [None, 7, True, ["b1"]], ids=["none", "int", "bool", "list"])
def test_a_batch_that_is_not_a_string_says_so_before_the_key_is_built(
    db_session: Session, bad: Any
) -> None:
    """非字符串的 `batch`：一句指向 batch 的 `ValueError`，不是 `AttributeError`。

    `dedupe_key` 第一件事就是 `batch.strip()`（实测 `batch=None` → 裸
    `AttributeError: 'NoneType' object has no attribute 'strip'`）。那既不是 4xx 也不说该改谁，
    而 `batch` 恰恰是「同批内稳定、跨批不同」这种只能靠约定维持的入参——报错必须点名它。

    `True` 在这里也要挡：它是 `int` 的子类，落进键串就是 `...:True`，与 `"1"` 是两个批次。
    """
    tenant, document = _world(db_session)

    with pytest.raises(ValueError) as caught:
        _dispatch(db_session, tenant, document, batch=bad)

    assert "batch" in str(caught.value)
    assert not isinstance(caught.value, AppError)
    assert _job_count(db_session) == 0


@pytest.mark.parametrize("bad", ["b/1", "", "   ", "批"], ids=["slash", "empty", "blank", "cjk"])
def test_a_batch_outside_the_key_alphabet_is_refused(db_session: Session, bad: str) -> None:
    """键字母表外的 batch 一律拒，且**零行**。

    这四条各挡一种：`b/1` 会造出一个与 URL 片段难分的键；空串与空白串是「合法落库但语义为空」
    的键，所有传空批次的派发会共用同一行（第二次撤销从此不再排队）；中文在 MySQL 侧
    `utf8mb4_0900_ai_ci` 下还会与大小写折叠纠缠。判据来自 `dedupe_key` 本身，本层不重写一遍——
    因此这里只断「报的是 ValueError 且库里干净」，不锁它的文案。
    """
    tenant, document = _world(db_session)

    with pytest.raises(ValueError):
        _dispatch(db_session, tenant, document, batch=bad)

    assert _job_count(db_session) == 0


@pytest.mark.parametrize("raw", ["grant_added", "version_activated"], ids=["queueing", "queueing"])
def test_a_raw_trigger_value_is_normalized_before_it_reaches_the_key(
    db_session: Session, raw: str
) -> None:
    """入口收裸串：认得的 value 变成枚举成员，落库的 payload 也是那个 value。

    **必须在这儿转**，不能指望计划表替你报错：`AclTrigger` 是 `StrEnum`，实例与它的 value 哈希
    相同（实测 `hash(AclTrigger.GRANT_ADDED) == hash("grant_added")`，且 `PLAN_TABLE` 按裸串取值
    命中）。于是裸串一路过关，直到 `dedupe_key` 取 `trigger.value` 才炸一句
    `AttributeError: 'str' object has no attribute 'value'`——既不是 4xx 也不指向触发点。
    转换顺带把「不认识」与「认得但没配枚举」压成同一件事，见下一条。
    """
    tenant, document = _world(db_session)

    job = _dispatch(db_session, tenant, document, trigger=raw)

    assert job is not None
    assert _job_view(db_session, int(job.id))["payload"] == {TRIGGER_PAYLOAD_KEY: raw}


def test_an_unconfigured_trigger_is_refused_before_any_row(db_session: Session) -> None:
    """不认识的触发点：`ValueError` 并**带回收到的值**，零行。

    不回显值在这里是对的——`trigger` 是一个短枚举的 value，脏值只会是拼错或有人塞了别的
    事件名，长度由来源决定但语义上不是用户正文。与 `payload` 里那些长度无界的 JSON 值不同类，
    那边才需要「只给类型名」的口径。
    """
    tenant, document = _world(db_session)

    with pytest.raises(ValueError) as caught:
        _dispatch(db_session, tenant, document, trigger="user_pinged_the_bot")

    assert "user_pinged_the_bot" in str(caught.value)
    assert not isinstance(caught.value, AppError)
    assert _job_count(db_session) == 0


def test_the_shape_guards_run_before_the_plan_table_decides(db_session: Session) -> None:
    """守卫的**位置**：两个坐标都坏时报租户，且组织事件也不赦免坏坐标。库里什么都没发生。

    第一段是纯顺序断言——`tenant_id=0` 与 `document_id="7"` 同时给，报的必须是**哪一个**。
    「先报租户」是这一层唯一的读法：租户是所有谓词的第一列，它不对时后面的判断都无意义。
    上面那组参数化各只坏一个坐标，比不出顺序，所以这一段单独成条。

    后两段才是「守卫排在计划表**之前**」有判别力的那一半。实测把两个守卫整体挪到
    `enqueues_job` 之后，本文件其余 30 条**一条都不红**——坏坐标在五个文档触发点上照旧报
    `ValueError`，因为 `enqueue` 自己那一层兜着同一件事；只有在组织事件上它会悄悄回一个 `None`。
    也就是说「这一层的守卫」在只测排队分支时是**不可观测**的。不排队的触发点不赦免坏坐标：
    调用方传了 `tenant_id=0` 或字符串 id 就是传错了，与这次要不要排队无关。
    """
    tenant, document = _world(db_session)

    with pytest.raises(ValueError) as caught:
        dispatch_acl_change(
            db_session,
            tenant_id=0,
            trigger=AclTrigger.GRANT_REVOKED,
            document_id="7",
            batch=BATCH,
        )

    assert "tenant_id" in str(caught.value)
    assert _job_count(db_session) == 0

    for bad, name in ((0, "tenant_id"), ("7", "document_id")):
        with pytest.raises(ValueError) as caught:
            dispatch_acl_change(
                db_session,
                tenant_id=bad if name == "tenant_id" else int(tenant.id),
                trigger=AclTrigger.DEPARTMENT_MOVED,
                document_id=bad if name == "document_id" else int(document.id),
                batch=BATCH,
            )

        assert name in str(caught.value)

    assert _job_count(db_session) == 0


# ---------------------------------------------------------------------------
# 4. 事务归属
# ---------------------------------------------------------------------------


def test_dispatch_flushes_and_the_caller_decides(db_session: Session) -> None:
    """派发只 flush：调用方回滚，那一行就不存在。

    「改档位」与「排任务」必须在同一个 unit of work 里一起落住或一起回滚。派发层自己提交会留下
    「档位没写进去而重算已排队」的形状——worker 领到它、按**旧**档位物化一遍，然后一切看起来
    正常。`enqueue` 本身就是只 flush，这一层不越过它，也不给调用方留第二个提交点。
    """
    tenant, document = _world(db_session)

    job = _dispatch(db_session, tenant, document)

    assert job is not None
    assert _job_count(db_session) == 1
    assert db_session.in_transaction()

    db_session.rollback()

    assert _job_count(db_session) == 0
