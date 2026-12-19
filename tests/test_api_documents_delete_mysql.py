r"""文档软删 + 作业冻结在真 MySQL 8.4 上的读数（默认 skip）。

`tests/test_api_documents_delete.py`（36 条替身级）钉的是**契约与语句形状**：四键响应、
角色闸排在任何 document 读之前、幂等重放零冻结、`FOR UPDATE` 出现在 SQL 里、UPDATE 带
`deleted_at IS NULL` 守卫再回读、kind 白名单守卫。`tests/test_workers_tombstone.py` 钉的是
另一半（running 那一族由 handler 入口接住）。那些在 SQLite 上就能证，也只在 SQLite 上证过。
本文件只取**只有真库给得出**的六件，一件都不与上面重复：

1. **两次写落在同一个提交里**（`removal.py` 口径二的真值）。SQLite 的库级写锁让「另一条连接
   在 writer 提交前读」结构上跑不起来（实测等满 busy timeout，见 `rules/workers.md` 心跳那节），
   所以「墓碑与冻结同时可见、提交前两者都不可见」这句话今天第一次有读数。同格附带一条
   只在本引擎上出现的连接语义：REPEATABLE READ 下**同一条连接的旧快照看不见后来的提交**，
   第二问必须换事务——替身级那侧根本没有这件事。
2. **已软删文档的作业不再被领走**（计划点名那一格）。`claim_next_jobs` 走 `FOR UPDATE
   SKIP LOCKED` 且它的锁范围随优化器计划漂移（几十行的池子走聚簇索引全扫，见
   `rules/workers.md`），领取语义只能在真库上读。两条正对照同格在场：活文档那一条领得到、
   被白名单放过的 `reindex_all` 也领得到——「领不到」不是因为库里没东西可领。
3. **删除事务真的按住 `document` 主行**：第二条连接去要同一把行锁，等满 2 秒拿 1205。
4. **锁面不止 `document`**：第三条连接去要其中一条**已冻作业**的行锁，同样等满 2 秒 1205。
   **这句主张的射程比第一版窄，是变异复验收回来的**（AC-M1，2026-12-15）：摘掉
   `discard_pending` 候选窄读的 `with_for_update()`，本格**照样绿**——因为紧跟的那条 UPDATE
   自己就在这些行上取 X 锁，从外部看两者的锁长得一样。所以本格只证「这笔未提交事务在
   `ingest_job` 上持锁」，**不证那句 `FOR UPDATE` 单独有效**；后者由
   `tests/test_workers_discard.py::test_the_candidate_read_is_locked_in_the_source` 按源码 AST
   钉（同一发变异在那边是 1 failed）。那句锁什么时候才看得出独立价值：候选读与 UPDATE 之间
   插进第二个写者——正是本轮刻意不量的交错那一族。
   为什么不用 `performance_schema.data_locks` 直接数锁：本账号在它上面是 **1142**
   （`SELECT command denied`），`information_schema.innodb_trx` 是 **1227**（要 PROCESS 权限）
   ——2026-12-15 现测，与 `docs/progress/p6-round4.md` 步 T 那条 1045 同族。所以这两格只能
   取行为证据，**锁的「模式」没直读到**（与步 V 那一格同样的边界）。
5. **两支留痕在同一列上分得开**（规矩 10 的真列读数）：HTTP 侧 `discard_pending` 写的
   `document_deleted: …` 与 worker 侧 `_failure_text` 写的 `JobDocumentDeletedError: … detail={…}`
   落在同一个 `ingest_job.last_error`（`String(1024)` / utf8mb4）上，同为 `rejected` 而前缀
   互不包含，且中文文案逐字可 grep。
6. **注入时刻与枚举回读在真列上逐字回来**：`DATETIME(6)` 保住微秒（模型侧 `UTCDateTime` 的
   mysql variant；SQLite 存的是字符串，量不到这件事），`ingest_job.status` 经 ORM 的
   `mysql.ENUM` 结果处理器读回 `JobStatus.REJECTED` 成员而不是空串（规矩 11 的**合法值**那一支
   ——脏值折空串已在 `rules/vectorstore.md`/步 W 量过，这里证的是写入通路没把它写歪）。

**1213 那一族本轮不量**（计划裁决）。`removal.py` 口径五末节给的是判据：本通路的次序是
`document → ingest_job`，反序者是 hop 排下游的那条 `INSERT`（子表经外键在父行上取隐式锁，
读数在 `rules/ingest.md` 步 V）。第 3~4 格只证**两端各自真的持锁**，不证两支并跑的下场——
**别把这两格读成「死锁已排除」**，那是本轮刻意没做的那半件。

**不 HTTP 打这一发**：与 jobs / detail 两档同一取舍——写侧的列与锁在 SQLAlchemy 与 InnoDB 里，
与信封隔着三层。信封侧由替身级 36 条覆盖。
（2026-12-19 P8 第一轮格 6-A 更正：原文此处断言 `create_app` 拿不出一个接真库的注入位，那句是假的——
缝就是它的第二个形参 `session_factory`，一直在那儿。本文件不打 HTTP 是**取舍**，不是「做不到」。
判据与首份走 HTTP 打真库的 `*_mysql.py` 见 `rules/http-entry.md` 步 W 那一节末；更正里不复举原句。）

跑法（只有 MySQL 必须真。这批读数取于 P6 第五轮步 AA 新建的 scratch 库 `kb_p6r5`（2026-12-14），
见 `docs/progress/p6-round5.md`；**那枚库 2026-12-19 已不在主栈**（删库是用户动作）。
本文件自己不建表也不迁移，所以 `MYSQL_DATABASE` 必须指向一枚**已经在 head** 的库——在册库清单
与「库名是当时的取数处、不是前置条件」这条口径见 `.claude/rules/environment.md`
「主栈在册库清单」一节，换一个还活着的库名同名重跑即可）：

    RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=3306 MYSQL_USER=kb \\
      MYSQL_PASSWORD=xxx MYSQL_DATABASE=<已在 head 的 scratch 库> \\
      uv run pytest tests/test_api_documents_delete_mysql.py -q --no-cov
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

import factories as f
from kb.db.models import Document, IngestJob, Tenant
from kb.db.models.enums import JobKind, JobStatus, UserRole, VersionStatus
from kb.services.documents import DocumentRemoval, soft_delete_document
from kb.workers.claim import ClaimedJob, claim_next_jobs
from kb.workers.errors import JobDocumentDeletedError
from kb.workers.queue import enqueue
from kb.workers.runner import run_once
from mysql_race_support import SessionBook, mysql8_engine

pytestmark = pytest.mark.integration

if os.environ.get("RUN_INTEGRATION") != "1":
    pytest.skip(
        "集成测试需显式开启：RUN_INTEGRATION=1（且 MYSQL_* 指得到一个真 MySQL）",
        allow_module_level=True,
    )

#: 固定租户 id：清场那句 `where tenant_id = :t` 要有确定的靶子。
#: 990_110 是全仓真库档现量未占用的号（detail 占 990_108、list 占 990_109）
_TENANT = 990_110

#: 锁超时钉在 2 秒：生产默认 50 秒，等满是本档第 3~4 格的**读数本体**，压短只为让门禁跑得完
_LOCK_WAIT_SECONDS = 2
_LOCK_WAIT_STATEMENT = "set session innodb_lock_wait_timeout = {seconds}"

#: 等满超时的下界（留 0.5 秒调度余量）。低于它就不是排队，是「压根没锁上」
_WAIT_FLOOR_SECONDS = _LOCK_WAIT_SECONDS - 0.5

#: 没排队时的上界。第 4 格用它挡「谓词没锁到那一行、直接返回」那种假绿
_NO_WAIT_SECONDS = 1.0

#: 软删注入的时刻。带微秒：第 6 格断的就是 `DATETIME(6)` 把这一截保住了
_T_DELETE = datetime(2026, 12, 15, 3, 4, 5, 123456)

#: worker 轮的时钟。必须晚于 `_T_DELETE`，否则 `attempts` / `locked_at` 的账会倒着走
_T_WORKER = _T_DELETE + timedelta(minutes=5)

#: 领取批量。默认 `CLAIM_BATCH_LIMIT = 10`，本档一次最多领三条，给足余量让「领不到」只可能是判据
_CLAIM_LIMIT = 20

_WORKER = "worker-delete-mysql"

#: `discard_pending` 冻住的五档（`removal._FROZEN_KINDS` 的镜像）。这里写成清单而不是 import
#: 私有常量：本档要证的是**库里那五行真的不动了**，抄一份名单反而让「白名单改了、用例还绿」
#: 有处可藏——真值源只有一个（`removal.py`），本清单由第 2 格的 `jobs_rejected` 数量对着它
_FROZEN_KINDS = (
    JobKind.PARSE,
    JobKind.CHUNK,
    JobKind.EMBED,
    JobKind.INDEX,
    JobKind.ACL_RECOMPUTE,
)


@dataclass(frozen=True, slots=True)
class _World:
    """一次种下的靶子：两篇文档（一删一留）、六条 pending 作业、一枚管理员。"""

    admin_id: int
    dead_document_id: int
    live_document_id: int
    live_parse_job_id: int
    frozen_job_ids: dict[str, int]
    reindex_job_id: int


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    eng = mysql8_engine(lock_wait_seconds=_LOCK_WAIT_SECONDS, statement=_LOCK_WAIT_STATEMENT)
    _wipe(eng)
    yield eng
    _wipe(eng)
    eng.dispose()


@pytest.fixture()
def book(engine: Engine) -> Iterator[SessionBook]:
    holder = SessionBook(engine)
    _wipe(engine)
    yield holder
    holder.close_all()
    _wipe(engine)


def _wipe(eng: Engine) -> None:
    """只按本文件的租户删。表名是本文件写死的字面量，别家的库与租户一个字都不碰。"""
    with eng.begin() as conn:
        for table in (
            "ingest_job",
            "chunk",
            "document_version",
            "document",
            "knowledge_base",
            "user",
        ):
            conn.execute(text(f"delete from {table} where tenant_id = :t"), {"t": _TENANT})
        conn.execute(text("delete from tenant where id = :t"), {"t": _TENANT})


def _seed(book: SessionBook) -> _World:
    """种下「一篇将被删的文档 + 它的五档 pending 作业 + 一枚白名单外的作业」并**提交**。

    提交是必需的：后面每一格都用**另一条 Session**（`NullPool` ⇒ 另一条物理连接）去读去领。

    租户与用户都直构造/带角色构造：`require_document_admin` 要读 `user.role`，
    而 `_wipe` 的谓词要钉在 `_TENANT` 上（`factories.make_tenant` 走自增号，删不到）。
    """
    session = book.make()
    tenant = Tenant(id=_TENANT, name="删除复核", slug=f"delete-{_TENANT}")
    session.add(tenant)
    session.flush()
    admin = f.make_user(session, tenant, "deleter", role=UserRole.KB_ADMIN)
    kb = f.make_kb(session, tenant, slug="delete-probe")
    dead = f.make_document(session, tenant, kb, title="差旅报销制度")
    dead_version = f.make_version(
        session, tenant, dead, 1, status=VersionStatus.PARSING, created_by=admin.id
    )
    live = f.make_document(session, tenant, kb, title="会议室预订规则")
    live_version = f.make_version(
        session, tenant, live, 1, status=VersionStatus.PARSING, created_by=admin.id
    )

    frozen: dict[str, int] = {}
    for kind in (JobKind.PARSE, JobKind.CHUNK, JobKind.EMBED, JobKind.INDEX):
        job = enqueue(
            session,
            tenant_id=_TENANT,
            kind=kind,
            dedupe_key=f"dead-{kind.value}",
            document_id=int(dead.id),
            version_id=int(dead_version.id),
        )
        frozen[kind.value] = int(job.id)
    # ACL_RECOMPUTE 的 version_id 恒 NULL（`workers/dispatch.py`）：键是 document_id 而不是
    # version_id，这一行因此是「按文档冻」这条判据在真库上的靶子
    acl = enqueue(
        session,
        tenant_id=_TENANT,
        kind=JobKind.ACL_RECOMPUTE,
        dedupe_key="dead-acl",
        document_id=int(dead.id),
    )
    frozen[JobKind.ACL_RECOMPUTE.value] = int(acl.id)
    # 白名单外的对照：它带着同一个 document_id，只有 kind 不同。它活下来证的才是白名单本身
    reindex = enqueue(
        session,
        tenant_id=_TENANT,
        kind=JobKind.REINDEX_ALL,
        dedupe_key="dead-reindex",
        document_id=int(dead.id),
    )
    live_parse = enqueue(
        session,
        tenant_id=_TENANT,
        kind=JobKind.PARSE,
        dedupe_key="live-parse",
        document_id=int(live.id),
        version_id=int(live_version.id),
    )
    session.commit()
    return _World(
        admin_id=int(admin.id),
        dead_document_id=int(dead.id),
        live_document_id=int(live.id),
        live_parse_job_id=int(live_parse.id),
        frozen_job_ids=frozen,
        reindex_job_id=int(reindex.id),
    )


def _delete_open(book: SessionBook, world: _World) -> tuple[Session, DocumentRemoval]:
    """跑一次软删、**不提交**。返回 (持锁的 Session, 结果)——锁挂在那条连接上，格子自己收尾。"""
    session = book.make()
    removal = soft_delete_document(
        session,
        tenant_id=_TENANT,
        operator_id=world.admin_id,
        document_id=world.dead_document_id,
        now=_T_DELETE,
    )
    return session, removal


def _delete_committed(book: SessionBook, world: _World) -> DocumentRemoval:
    session, removal = _delete_open(book, world)
    session.commit()
    return removal


def _job_view(session: Session, job_ids: tuple[int, ...]) -> list[tuple[int, str, str | None]]:
    """窄读 `(id, status, locked_by)`。`status` 走 ORM 映射列，让 `mysql.ENUM` 自己解回成员。"""
    rows = session.execute(
        select(IngestJob.id, IngestJob.status, IngestJob.locked_by).where(
            IngestJob.tenant_id == _TENANT, IngestJob.id.in_(job_ids)
        )
    ).all()
    return [(int(row[0]), str(row[1]), row[2]) for row in sorted(rows, key=lambda item: item[0])]


def _document_deleted_at(session: Session, document_id: int) -> datetime | None:
    return session.execute(
        select(Document.deleted_at).where(Document.id == document_id, Document.tenant_id == _TENANT)
    ).scalar_one()


def _lock_document(session: Session, document_id: int) -> None:
    """第二条连接去要同一把 `document` 行锁（与 `_lock_deleted_at` 同一形状）。"""
    session.execute(
        select(Document.id)
        .where(Document.id == document_id, Document.tenant_id == _TENANT)
        .with_for_update()
        .limit(1)
    ).first()


def _lock_job(session: Session, job_id: int) -> None:
    session.execute(
        select(IngestJob.id).where(IngestJob.id == job_id).with_for_update().limit(1)
    ).first()


# ----------------------------------------------------------------- 1 两次写一次提交


def test_the_tombstone_and_the_freeze_land_in_one_commit(book: SessionBook) -> None:
    """提交前另一条连接**两样都看不见**，提交后同时看见——口径二是原子的，不是两步。

    为什么只有真库给得出：SQLite 的库级写锁让「writer 事务开着时第二条连接读」直接排队等锁
    （实测 `database is locked`），这个交错在替身级结构上不存在。InnoDB 的 MVCC 让读者不排队，
    于是「看见旧值」第一次成为可读的事实而不是推理。

    最后一问刻意**换一条 Session**：REPEATABLE READ 下原连接那个快照是在写之前建立的，
    它看不见后来的提交——复用同一条连接会把「原子落住」读成「永远看不见」，那是量具的假红。
    """
    world = _seed(book)
    job_ids = tuple(sorted(world.frozen_job_ids.values()))

    writer, removal = _delete_open(book, world)
    assert removal.jobs_rejected == len(_FROZEN_KINDS)
    assert removal.already_applied is False

    before = book.make()
    assert _document_deleted_at(before, world.dead_document_id) is None
    assert [status for _, status, _ in _job_view(before, job_ids)] == ["pending"] * len(job_ids)

    writer.commit()

    after = book.make()
    assert _document_deleted_at(after, world.dead_document_id) == _T_DELETE
    assert [status for _, status, _ in _job_view(after, job_ids)] == ["rejected"] * len(job_ids)
    before.rollback()
    after.rollback()


# ----------------------------------------------------------------- 2 不再被领走


def test_a_deleted_documents_jobs_are_not_claimable_after_commit(book: SessionBook) -> None:
    """计划点名那一格：提交后按全 kind 再领一轮，本篇被冻的五行一条都领不到。

    这是「冻结」对外唯一可观察的后果——`status` 写住了不等于 `claim` 看不见它（领取谓词是
    `status == PENDING` + 到点，两件事各自成立才叫「不再被领走」）。步 L 已为 PARSE/CHUNK 的
    `abandon` 拿过同一条读数，本格是**第四枚通道**的第一次，且靶子是 HTTP 写的而不是 runner 写的。

    两条正对照钉在同一个世界：活文档的 PARSE 领得到，被白名单放过的 `reindex_all` 也领得到。
    缺了它们，「领到 0 条」既可能是判据生效也可能是队里压根没活——那句话就不成立。
    """
    world = _seed(book)
    _delete_committed(book, world)

    claimer = book.make()
    claimed = claim_next_jobs(claimer, worker_id=_WORKER, now=_T_WORKER, limit=_CLAIM_LIMIT)
    claimed_ids = {int(job.job_id) for job in claimed}
    claimer.commit()

    assert claimed_ids == {world.live_parse_job_id, world.reindex_job_id}, (
        f"这轮领到 {sorted(claimed_ids)}：被冻的作业没冻住，或队里根本没活可领"
    )

    job_ids = tuple(sorted(world.frozen_job_ids.values()))
    reader = book.make()
    view = _job_view(reader, job_ids)
    assert [status for _, status, _ in view] == ["rejected"] * len(job_ids)
    assert all(locked is None for _, _, locked in view), "终态行还挂着持有者：领走它的不是别人"
    pending_now = (
        reader.execute(
            select(IngestJob.id).where(
                IngestJob.tenant_id == _TENANT, IngestJob.status == JobStatus.PENDING
            )
        )
        .scalars()
        .all()
    )
    assert {int(value) for value in pending_now} == set(), "还有 pending 行残留"
    reader.rollback()


# ----------------------------------------------------------------- 3~4 锁面两端


def test_the_delete_transaction_holds_the_document_row_lock(book: SessionBook) -> None:
    """软删没提交时，第二条连接要同一把 `document` 行锁 ⇒ 等满 2 秒 1205。

    替身级那句「`FOR UPDATE` 在 SQLite 上是 no-op」的反面读数：这里的锁不是编译期被丢掉的
    子句，而是真会让别人排队到超时的东西。它同时是 `removal.py` 口径五那句「幂等重放在真库上
    读得到别人已落的墓碑」的地基——锁读不受本事务一致性视图约束这件事，第一次有真库侧的证据。

    只主张「挡住了」，不主张锁的**模式**（`data_locks` 无权限，见文件头）。
    """
    world = _seed(book)
    writer, _ = _delete_open(book, world)

    waiter = book.make()
    started = time.monotonic()
    with pytest.raises(OperationalError) as blocked:
        _lock_document(waiter, world.dead_document_id)
    waited = time.monotonic() - started

    assert "1205" in str(blocked.value), f"红的不是锁超时：{blocked.value}"
    assert waited >= _WAIT_FLOOR_SECONDS, (
        f"只等了 {waited:.2f}s：它没在这把行锁上排队，本格的否证不成立"
    )
    waiter.rollback()
    writer.rollback()


def test_the_freeze_lock_reaches_the_job_rows_too(book: SessionBook) -> None:
    """同一笔未提交事务在 `ingest_job` 上**也**持锁：第三条连接要已冻那行，等满 2 秒 1205。

    为什么单独一格而不是并进上一格：`document` 那把锁由 `_lock_deleted_at` 取，
    `ingest_job` 那批由 `discard_pending` 取——**两处不是一个来源**，第 3 格绿不等于第 4 格绿。

    **但这一格不指名是哪一处给的锁**（AC-M1 现量，2026-12-15）：摘掉候选窄读的
    `with_for_update()` 之后本格仍绿，因为紧跟的那条 UPDATE 自己就在同一批行上取 X 锁。
    从库外面看，「读时锁」与「写时锁」在**同一笔未提交事务里**没有可观察的差别——要分出它们，
    得让第二个写者插进「候选读与 UPDATE 之间」，那正是本轮裁决不做的交错。那句 `FOR UPDATE`
    的存在因此由 `test_workers_discard.py` 的 AST 格钉（同一发变异在那边红）。
    本格的主张收窄成一句：**这笔事务真的按住了 `ingest_job` 的行**。

    末尾那条上界挡的是另一种假绿：会话变量若没活过第一次提交，等满的是默认 50 秒而不是 2 秒，
    1205 与「地板」两条照样过——那读到的就不是本档钉的锁超时。
    """
    world = _seed(book)
    writer, removal = _delete_open(book, world)
    assert removal.jobs_rejected == len(_FROZEN_KINDS)
    target = world.frozen_job_ids[JobKind.ACL_RECOMPUTE.value]

    waiter = book.make()
    started = time.monotonic()
    with pytest.raises(OperationalError) as blocked:
        _lock_job(waiter, target)
    waited = time.monotonic() - started

    assert "1205" in str(blocked.value), f"红的不是锁超时：{blocked.value}（靶子 job={target}）"
    assert waited >= _WAIT_FLOOR_SECONDS, (
        f"只等了 {waited:.2f}s：那行没被冻住的事务锁上，本格的否证不成立"
    )
    assert waited < _LOCK_WAIT_SECONDS + 20.0, "等远超上界：钉的会话变量没活过第一次提交"
    waiter.rollback()
    writer.rollback()


# ----------------------------------------------------------------- 5 两支留痕分得开


def _a_deleted_document_handler(session: Session, job: ClaimedJob) -> None:
    """worker 侧留痕的**产地替身**：只抛 `handlers.require_document_alive` 那一支异常本体。

    为什么在这里不跑真 PARSE：`hop_parse` 的入口判定已由
    `tests/test_workers_tombstone.py` 的 runner 两格在替身级证过（含「判定排在读字节之前」的
    AST 先后）。本格要的是**结算通路**把类名与 detail 折进 `last_error` 这件事落在真列上，
    与原件字节无关——把它做成真 PARSE 只会多要一套对象存储，读数一个字不多。
    """
    raise JobDocumentDeletedError(
        f"任务 {job.job_id} 指向的文档已删除，这一跳不必再跑",
        detail={"job_id": job.job_id, "document_id": job.document_id},
    )


def test_the_two_freeze_producers_write_distinguishable_text(
    book: SessionBook,
) -> None:
    """规矩 10 的真列读数：同一个 `last_error` 上两支留痕互相不含对方，终态却是同一档。

    HTTP 侧（`discard_pending` 的文本由 `removal.py` 给）写 `document_deleted: 文档 N 已删除…`；
    worker 侧（`runner._failure_text` 折「异常类名: 消息 detail={…}」）写
    `JobDocumentDeletedError: … detail={…}`。合并成一句就看不出该查「谁删了这篇」还是
    「哪一跳撞上墓碑」——这一格证的是**分得开**，替身级那些证的是各自写什么。

    次序是硬的：先删（提交）再跑 worker 轮，否则 PARSE 那一条会被本轮领取抢走，
    两支留痕就落在同一行上而不是两行上。
    """
    world = _seed(book)
    _delete_committed(book, world)

    runner_session = book.make()
    handlers: dict[JobKind, Callable[[Session, ClaimedJob], None]] = {
        JobKind.PARSE: _a_deleted_document_handler
    }
    results = run_once(
        runner_session,
        worker_id=_WORKER,
        now=_T_WORKER,
        handlers=handlers,
    )
    runner_session.commit()
    assert [job.job_id for job in results] == [world.live_parse_job_id], (
        f"这轮跑了 {len(results)} 条，预期只有活文档那条 PARSE"
    )
    assert str(results[0].settled_as) == JobStatus.REJECTED.value
    assert isinstance(results[0].error, JobDocumentDeletedError)

    reader = book.make()
    frozen_id = world.frozen_job_ids[JobKind.PARSE.value]
    frozen_text = reader.execute(
        select(IngestJob.last_error).where(IngestJob.id == frozen_id)
    ).scalar_one()
    worker_text = reader.execute(
        select(IngestJob.last_error).where(IngestJob.id == world.live_parse_job_id)
    ).scalar_one()

    assert frozen_text.startswith("document_deleted: ")
    assert worker_text.startswith("JobDocumentDeletedError: ")
    assert "document_deleted" not in worker_text, "两支共用一个 token：grep 分不开产地"
    assert "JobDocumentDeletedError" not in frozen_text
    assert "detail=" in worker_text and "detail=" not in frozen_text
    assert "已删除" in frozen_text and "已删除" in worker_text, "中文在 utf8mb4 列上被改写"
    assert str(frozen_text) != str(worker_text)

    both = reader.execute(
        select(IngestJob.id, IngestJob.status).where(
            IngestJob.tenant_id == _TENANT, IngestJob.status == JobStatus.REJECTED
        )
    ).all()
    assert len(both) == len(_FROZEN_KINDS) + 1, "同一终态上两支都在场，本格的对照才算成立"
    reader.rollback()


# ----------------------------------------------------------------- 6 列上的逐字回读


def test_the_frozen_columns_round_trip_verbatim(book: SessionBook) -> None:
    """注入的时刻保住微秒、`attempts` 各按真值、`run_after` 原样留着——全在真列上读。

    三件只有真库给得出/只有这一族给得出：

    - `UTCDateTime` 在 mysql variant 上是 `DATETIME(fsp=6)`。SQLite 那侧存的是字符串，
      截断与保真在两边是不同的失败形状——这一格钉的是**模型描述与库列一致**（迁移没漏 fsp）。
    - `attempts` 冻结支为 0、worker 支为 1：`discard_pending` 那句「pending 行也可能
      attempts > 0，这里同样不许篡改」在真库上取一次「没写它」的证据。
    - `run_after` 保持 NULL：`abandon` 与 `discard_pending` 同一条取舍（终态上不写「下次可跑」，
      旧值当留痕）。本档种子没写过 `run_after`，所以这一句断的是「没被顺手清空成别的形状」。
    """
    world = _seed(book)
    _delete_committed(book, world)

    reader = book.make()
    rows = reader.execute(
        select(
            IngestJob.id,
            IngestJob.status,
            IngestJob.finished_at,
            IngestJob.attempts,
            IngestJob.run_after,
            IngestJob.max_attempts,
        ).where(
            IngestJob.tenant_id == _TENANT,
            IngestJob.id.in_(tuple(world.frozen_job_ids.values())),
        )
    ).all()
    assert len(rows) == len(_FROZEN_KINDS)
    for row in rows:
        assert str(row[1]) == JobStatus.REJECTED.value
        assert row[2] == _T_DELETE, f"finished_at 回来的是 {row[2]!r}：微秒或整值在列上丢了"
        assert row[2].microsecond == _T_DELETE.microsecond
        assert row[3] == 0, "attempts 被改写了：冻结不等于跑过"
        assert row[4] is None
        assert row[5] >= 1

    tombstone = reader.execute(
        select(Document.deleted_at).where(Document.id == world.dead_document_id)
    ).scalar_one()
    assert tombstone == _T_DELETE
    assert tombstone.microsecond == _T_DELETE.microsecond
    reader.rollback()
