"""逐跳谓词竞态在真 MySQL 8.4 上的读数（默认 skip）。

对上 `docs/progress/p6-round2.md:203-225` 在册的几条：PARSE 的 (a)(b)、PARSE (c) 里「重放覆盖同一
IR 对象」那一半、CHUNK 的 (b)(c)。**覆盖写那一半另有一格在真 RustFS 上跑**（不同字节的覆盖、陈旧坐标
要炸得响亮），按分档规矩落在 `tests/test_storage_rustfs.py`，不塞进本文件的 MySQL 前置
（前提 1：`*_mysql.py` 只付 MySQL 一样）。

**为什么必须是真库。** `workers/__init__.py` 文件头那句是全部理由：SQLite 静默丢掉
`FOR UPDATE SKIP LOCKED`（不报错，编译结果里没有那一段），所以「两个写者交错」在替身级**结构上
不可能发生**。`tests/test_workers_chunk.py:23-26` 因此把并发那一维整族排除，改用
`moved_under_the_write` 在 UPDATE 与回读之间注入窗口——「窗口是真的，来源不是」。本文件换掉的正是
来源那一半：两条真连接、真 InnoDB 行锁、真读视图。

**两跳都不取 `FOR UPDATE`**（`hop_parse.build_parse_handler` 的 docstring、`hop_chunk` 同一取舍），
所以本轮要判的第一件事不是「锁序对不对」而是「不取锁究竟挡住了谁」。读数分成两类，它们常被混成
一句「有状态谓词就安全了」：

- **挡住了倒退**（第 2、3 格）：UPDATE 拿到行锁后会**重新求值** WHERE，所以那句 `status IN (入口集)`
  是真闸门，不是装饰；
- **没挡住等待**（第 1、4、5 格）：不取 `FOR UPDATE` 不等于非阻塞——写者的 UPDATE/INSERT 照样在别人
  未提交的 X 锁上等满 `innodb_lock_wait_timeout`（生产默认 50 秒；本文件压到 2 秒防挂死）。

**第 2 格那条 reason 是本文件最不好读的一笔，先说白。** `_write_ir_columns` 的回读两支
（`status_advanced` / `ir_not_ours`）在真库上分辨力少一半：并发推进若在 B 的读视图建立之后才提交，
B 的普通 SELECT 仍看见旧档位，于是报出「IR 列未被本次写入占据（该去查谁绕过状态机）」，而正确的说法
是「档位被推走了，等一等」。规矩 10 说的「码之间不许互相顶替」在这一格被实测否证了一半——
**顶替发生在读视图层，不在 handler 的分支层**：分支顺序没错，喂给它的数据是旧的。后果要认账：
写侧安全（UPDATE 匹配 0 行，回滚后库里一个字节都不是 B 写的），错的只有分诊方向；要拿到新档位只能
`FOR UPDATE` + `populate_existing`（规矩 15），而本跳刻意不取锁。

跑法（只有 MySQL 必须真。**库名那一格是占位**：本文件不建表也不迁移，要指一枚**已在 head**
的 scratch 库——2026-12-14 那批读数用的 `kb_p6r4` 自 2026-12-19 起已不在主栈，在册清单与
口径见 `.claude/rules/environment.md`「主栈在册库清单」一节）：

    RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=3306 MYSQL_USER=kb \\
      MYSQL_PASSWORD=xxx MYSQL_DATABASE=<已在 head 的 scratch 库> \\
      uv run pytest tests/test_ingest_hop_race_mysql.py -q --no-cov
"""

from __future__ import annotations

import hashlib
import os
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, NamedTuple

import pytest
from sqlalchemy import String, cast, create_engine, event, func, select, text, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

import factories as f
from kb.core.config import Settings
from kb.core.errors import AppError
from kb.db.models import Chunk, Document, DocumentVersion, IngestJob, Tenant
from kb.db.models.common import utc_now
from kb.db.models.enums import JobKind, JobStatus, VersionStatus
from kb.db.models.job import CLAIM_TIMEOUT_SECONDS
from kb.services.chunking import ChunkConfig, ChunkPlan, chunk_document
from kb.services.indexing import ChunkWriteTarget, write_chunks
from kb.services.ingest import activation
from kb.services.ingest.keys import hop_dedupe_key
from kb.services.ingest.states import StateConflictError
from kb.services.parsing import ParseLimits, digest_document, parse_document
from kb.services.storage import (
    IR_OBJECT_SUFFIX,
    RawIntegrityError,
    RawLocation,
    build_ir_object_key,
    build_raw_object_key,
    load_raw,
    store_ir,
    store_raw,
)
from kb.workers import (
    ClaimedJob,
    JobHandler,
    LeaseLostError,
    claim_next_jobs,
    enqueue,
    reclaim_stale,
    succeed,
)
from kb.workers.handlers import EXPECTED_CHUNKS_KEY
from kb.workers.hop_chunk import build_chunk_handler
from kb.workers.hop_parse import build_parse_handler
from storage_fakes import BUCKET, _StubStorage

pytestmark = pytest.mark.integration

if os.environ.get("RUN_INTEGRATION") != "1":
    pytest.skip(
        "集成测试需显式开启：RUN_INTEGRATION=1（且 MYSQL_* 指得到一个真 MySQL）",
        allow_module_level=True,
    )

#: 本文件专用的租户哨件（`test_worker_lease_mysql.py` 同一 id 族之外的新哨件）：清场只按它删
_TENANT = 990_102

HOLDER_A = "race-a"
HOLDER_B = "race-b"

#: 锁等待上限。**这是防挂死而不是防错**：InnoDB 默认 50 秒，谁把某处锁语义改坏了就会让门禁停在那里
#: 而不是变红。压到 2 秒，回归就表现为一条干净的 `Lock wait timeout exceeded`。
_LOCK_WAIT_SECONDS = 2

#: 「确实等过锁」的下界：比上限小、留调度抖动，但远大于任何「立即失败」的耗时
_MIN_WAIT_SECONDS = 1.2

_JOIN_TIMEOUT_SECONDS = 30.0

#: 让「对面已经排在第二把锁上」成为事实再放行第三个写者。取 `0.3s` 是量级而不是精度：这一格要的是
#: 两支都进了等待队列，不是某个纳秒级的交错（真交错由第 3 格那种信号缝负责）
_INTERLEAVE_SECONDS = 0.3

#: 注入的模型名。刻意与 `test_workers_chunk.py` 那个不同：两处种出的块若混了，列值会说话
MODEL = "bge-m3-race"
CONFIG = ChunkConfig()
LIMITS = ParseLimits()

#: 两版正文只差几个字，且**替换是等长的**：字节长度相同而摘要不同。这让 `load_raw` 的长度闸门无从
#: 顶替摘要闸门（两版都过得了长度那一问），也让两次 PARSE 真的产出两坨不同的 IR——第 3 格「覆盖写」
#: 那条断言没有这个差别就没有信息量。
TEXT_A = (
    "# 报销制度\n\n"
    "差旅报销需提供发票原件，发票抬头须为公司全称，复印件不予受理。"
    "异地差旅另需附出差审批单，审批单须在出发前完成，事后补交一律退回。\n\n"
    "## 额度\n\n"
    "市内交通每日 200 元，按实际发生额报销；打车需提供行程单，行程单须与发票号码对应。\n\n"
    "## 时限\n\n"
    "费用发生后 30 日内提交，逾期需要部门负责人书面说明；跨财年的单据一律退回原部门重新走预算。\n"
)
TEXT_B = TEXT_A.replace("发票号码", "车票号码").replace("复印件", "扫描件")
RAW_A = TEXT_A.encode("utf-8")
RAW_B = TEXT_B.encode("utf-8")
FILE_NAME = "报销制度.md"
MIME_TYPE = "text/markdown"


# ---------------------------------------------------------------------------
# 量具
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Seeded:
    document_id: int
    version_id: int


class _Slot(NamedTuple):
    """版本行的档位 + IR 那三列。只取列不取实体（规矩 11），也绕开任何一方的 identity map。"""

    status: str
    ir_object_key: str | None
    ir_sha256: str | None
    content_sha256: str | None


class _SignallingStorage(_StubStorage):
    """在每次 put 之后给主线程一个信号缝。

    需要它是因为「handler 写完字节、还没写库」这个窗口在第 2 格是必需的插入点：没有缝就只能靠
    sleep 撞时序，那种用例在门禁里不是假绿就是假红。只对 IR 键发信号——种子与各格的 `_reupload`
    都在往 raw 键写字节，不过滤会让主线程在 handler 还没跑到写库之前就放行。
    """

    def __init__(self) -> None:
        super().__init__()
        #: 对象键 → 按写入顺序排开的字节。断「覆盖写」要看历史，`objects` 只有终值
        self.payloads: dict[str, list[bytes]] = {}
        self.on_ir_stored: Callable[[str], None] | None = None

    def put_object(
        self,
        bucket_name: str,
        object_name: str,
        data: Any,
        length: int,
        content_type: str | None = None,
        metadata: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        result = super().put_object(
            bucket_name,
            object_name,
            data,
            length,
            content_type=content_type,
            metadata=metadata,
        )
        self.payloads.setdefault(object_name, []).append(self.objects[(bucket_name, object_name)])
        if object_name.endswith(IR_OBJECT_SUFFIX) and self.on_ir_stored is not None:
            self.on_ir_stored(object_name)
        return result


def _flag_stored(event: threading.Event) -> Callable[[str], None]:
    """把信号缝接成一个只置位的事件。

    不能直接写 `storage.on_ir_stored = event.set`：那根缝递的是对象键，`Event.set` 不收参数，
    于是 handler 在 `put_object` 里抛 `TypeError`，主线程只等到 `wait()` 超时（2026-12-14 首跑
    就是这么红的——红话指向「交错没摆出来」，真因在量具上）。
    """

    def _hook(_object_name: str) -> None:
        event.set()

    return _hook


class _ThreadRun:
    """把一次调用挪进另一条线程，主线程得以在它「正卡着」的时候做别的事。

    顺序执行里不存在「阻塞中」这个状态（设计代理提出、我回码采纳的那条），所以第 1、2、3、5 格
    **必须真线程**。异常原样带回主线程再断：线程里吞掉异常会让「它到底报了什么」这一维整段消失，
    而那一维恰是本轮的读数。
    """

    def __init__(self, action: Callable[[], None]) -> None:
        self._action = action
        self.error: BaseException | None = None
        self.elapsed = 0.0
        self._thread = threading.Thread(target=self._body)

    def _body(self) -> None:
        started = time.monotonic()
        try:
            self._action()
        except BaseException as exc:  # 带回主线程再断，不在子线程里分诊
            self.error = exc
        self.elapsed = time.monotonic() - started

    def start(self) -> None:
        self._thread.start()

    def start_and_wait(self) -> tuple[float, BaseException | None]:
        """不需要在它卡着的时候插手的格子用这条（第 1、5 格）。

        写成 `_ThreadRun(action).finish()` 是**静默错**：`join()` 对没 start 的线程抛
        `RuntimeError`，读数整段丢失，而红话指向的是量具不是被测形状。
        """
        self.start()
        return self.finish()

    def finish(self) -> tuple[float, BaseException | None]:
        self._thread.join(_JOIN_TIMEOUT_SECONDS)
        assert not self._thread.is_alive(), "线程没在时限内收回：它还卡在锁上，读数不成立"
        return self.elapsed, self.error


class _Clock:
    """只前进的注入时钟（同 `test_worker_lease_mysql.py`）。

    本格系的 claim / reclaim / settle **必须共用一把**：`claim.renew` 有方向守卫，混两把时钟会把
    `locked_at` 往回推，于是「易主」那格测到的其实是时钟形状错（`rules/workers.md` 那条活隐患）。
    起点取 `utc_now()` 而不是常量——回收谓词比的是 `locked_at < now - 900`，从一个过去时刻起步推
    901 秒仍然追不上真领取时刻。
    """

    def __init__(self, start: datetime) -> None:
        self._now = start

    def __call__(self) -> datetime:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now = self._now + timedelta(seconds=seconds)


def _pin_lock_wait(eng: Engine) -> None:
    """每开一条**物理连接**就把 `innodb_lock_wait_timeout` 钉成 `_LOCK_WAIT_SECONDS`。

    不能在 Session 上 `set session` 了事：`NullPool` 下每次 `commit()` 真的关掉连接，下一条语句拿到
    的是全新会话，那句设置随之蒸发（2026-12-14 首跑实测：本该两秒就返回的 1205 等了二十几秒，而
    `select @@innodb_lock_wait_timeout` 在设置过的那条连接上读回来确实是 2）。挂在 `connect` 事件上
    才覆盖本文件之后新建的每一条连接——包括提交之后重开的那些，以及 `_wipe` 与探针用的。

    顺带一条量具事实：`set session …` 不是表读，**它不建立读视图**（读视图在本事务第一次一致读时
    才建）——第 6 格靠的就是这个分别，所以这条监听不能改成「连上就先 SELECT 一下」。
    """

    def _on_connect(dbapi_conn: Any, _record: Any) -> None:
        with dbapi_conn.cursor() as cursor:
            cursor.execute(f"set session innodb_lock_wait_timeout = {_LOCK_WAIT_SECONDS}")

    event.listens_for(eng, "connect")(_on_connect)


def _wipe(eng: Engine) -> None:
    """按外键次序清场，只按 `_TENANT` 删——别家的库与租户一个字都不碰。"""
    with eng.begin() as conn:
        for table in ("chunk", "ingest_job", "document_version", "document", "knowledge_base"):
            conn.execute(text(f"delete from {table} where tenant_id = :t"), {"t": _TENANT})
        conn.execute(text("delete from tenant where id = :t"), {"t": _TENANT})


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    settings = Settings()
    if not settings.mysql_password:
        pytest.skip("mysql_password 未配置，跳过真库复核")
    eng = create_engine(settings.mysql_sync_dsn, poolclass=NullPool, future=True)
    _pin_lock_wait(eng)
    with eng.connect() as probe:
        version = probe.execute(text("select @@version")).scalar()
    if not isinstance(version, str) or not version.startswith("8."):
        pytest.skip(f"DSN 指向的不是 MySQL 8.x（{version!r}），本文件只审 8.4 的形状")
        return
    try:
        yield eng
    finally:
        _wipe(eng)
        eng.dispose()


#: 本文件开过的所有 Session。用例里的 `.close()` 写在函数体末尾，**中途失败就一行都执行不到**，
#: 而 `NullPool` 下未关的 Session 是一条活连接挂着未提交事务——下一格的 `_wipe` 会等满锁超时
#: （2026-12-14 首跑就是这么把 7 格跑成 306 秒的）。登记在案，teardown 统一 `close()`：连接一释放，
#: InnoDB 那边就回滚了。
_OPEN: list[Session] = []


@pytest.fixture(autouse=True)
def clean(engine: Engine) -> Iterator[None]:
    _wipe(engine)
    yield
    for session in reversed(_OPEN):
        session.close()
    _OPEN.clear()
    _wipe(engine)


@pytest.fixture
def storage() -> _SignallingStorage:
    return _SignallingStorage()


def _session(engine: Engine) -> Session:
    """登记在案的 Session。`NullPool` 让「一个 Session 一条物理连接」是事实而不是假设。

    锁超时不在这里设——`commit()` 会换连接，设在 Session 上活不过第一次提交，见 `_pin_lock_wait`。
    """
    session = Session(engine)
    _OPEN.append(session)
    return session


def _seed(
    session: Session,
    storage: _SignallingStorage,
    *,
    raw: bytes = RAW_A,
    status: VersionStatus = VersionStatus.PARSING,
    with_ir: bool = False,
) -> _Seeded:
    """种一篇真形状的文档并**提交**——不提交另一条连接根本看不见它。

    租户用固定 id 直接构造（`factories.make_tenant` 不收 id），为的是清场那句 `where id = :t` 有
    确定的靶子。`with_ir` 那一支是给 CHUNK handler 用的「解析完了」形状：PARSE 不推状态，
    「解析完了」的唯一证据是 `ir_object_key` 非空，所以种它必须写坐标而不是写档位。
    """
    tenant = Tenant(id=_TENANT, name="并发族复核", slug=f"race-{_TENANT}")
    session.add(tenant)
    session.flush()
    kb = f.make_kb(session, tenant)
    document = f.make_document(session, tenant, kb, file_name=FILE_NAME, mime_type=MIME_TYPE)
    location = store_raw(
        storage, payload=raw, bucket=BUCKET, tenant_id=_TENANT, document_id=document.id
    )
    session.execute(
        update(Document)
        .where(Document.id == document.id)
        .values(
            object_key=location.object_key,
            file_sha256=location.sha256,
            size_bytes=location.size_bytes,
        )
    )
    version = f.make_version(session, tenant, document, status=status)
    if with_ir:
        _fill_ir(session, storage, document_id=document.id, version_id=version.id, raw=raw)
    session.commit()
    return _Seeded(document_id=document.id, version_id=version.id)


def _fill_ir(
    session: Session,
    storage: _SignallingStorage,
    *,
    document_id: int,
    version_id: int,
    raw: bytes,
) -> None:
    """把 IR 写进桶并把坐标落到版本行上（= PARSE 的产物，但不经过它的 job 与租约）。"""
    parsed = parse_document(raw, file_name=FILE_NAME, mime_type=MIME_TYPE, limits=LIMITS)
    digest = digest_document(parsed)
    location = store_ir(
        storage,
        digest=digest,
        bucket=BUCKET,
        tenant_id=_TENANT,
        document_id=document_id,
        version_id=version_id,
    )
    session.execute(
        update(DocumentVersion)
        .where(DocumentVersion.id == version_id)
        .values(
            parser=parsed.parser,
            parser_version=parsed.parser_version,
            ir_bucket=location.bucket,
            ir_object_key=location.object_key,
            ir_sha256=location.sha256,
            ir_size_bytes=location.size_bytes,
            content_sha256=digest.content_sha256,
        )
    )
    session.flush()


def _reupload(engine: Engine, storage: _SignallingStorage, seeded: _Seeded, *, raw: bytes) -> None:
    """换原件字节并落 document 的摘要列（自己的连接、立即提交）。

    `build_raw_object_key` 只到 (租户, 文档) 为止——重传覆盖同一对象，所以键不动而 `file_sha256` 与
    `size_bytes` 动。前一班已经读过旧字节，因此两次 PARSE 切出两坨不同的 IR，而 `load_raw` 对新坐标
    是绿的（两版字节等长，所以过的其实是同一道长度闸，摘要那一问才说话）。形状声明：**重传换了原件
    而版本行仍在 parsing**，生产里这是「上传端点已提交、PARSE 还没跑完」那个真实窗口。
    """
    with _session(engine) as session:
        location = store_raw(
            storage,
            payload=raw,
            bucket=BUCKET,
            tenant_id=_TENANT,
            document_id=seeded.document_id,
        )
        session.execute(
            update(Document)
            .where(Document.id == seeded.document_id)
            .values(
                object_key=location.object_key,
                file_sha256=location.sha256,
                size_bytes=location.size_bytes,
            )
        )
        session.commit()


def _plan(raw: bytes = RAW_A) -> ChunkPlan:
    """独立算一遍「这份 IR 该切成什么」，不从 handler 的产物里取（期望值要走另一条通路）。"""
    parsed = parse_document(raw, file_name=FILE_NAME, mime_type=MIME_TYPE, limits=LIMITS)
    return chunk_document(parsed, CONFIG)


def _target(seeded: _Seeded, *, is_active: bool) -> ChunkWriteTarget:
    return ChunkWriteTarget(
        tenant_id=_TENANT,
        document_id=seeded.document_id,
        version_id=seeded.version_id,
        embedding_model=MODEL,
        is_active=is_active,
    )


def _queue_hop(session: Session, seeded: _Seeded, kind: JobKind, *, attempt: int = 1) -> int:
    """排一条本跳的 job（用生产那个幂等键形状）。提交在调用方。"""
    return enqueue(
        session,
        tenant_id=_TENANT,
        kind=kind,
        dedupe_key=hop_dedupe_key(kind, seeded.version_id, attempt),
        document_id=seeded.document_id,
        version_id=seeded.version_id,
    ).id


def _claim(
    session: Session, seeded: _Seeded, kind: JobKind, worker_id: str, now: datetime
) -> ClaimedJob:
    """领走本版本该跳的那一条并**提交领取**——不提交的话租约对别的连接不可见。"""
    claimed = claim_next_jobs(session, worker_id=worker_id, now=now, limit=50)
    session.commit()
    hits = [job for job in claimed if job.kind == kind and job.version_id == seeded.version_id]
    assert len(hits) == 1, f"领取形状不对：{[(str(job.kind), job.version_id) for job in claimed]}"
    return hits[0]


def _parse_handler(storage: _SignallingStorage) -> JobHandler:
    return build_parse_handler(client=storage, bucket=BUCKET, limits=LIMITS)


def _chunk_handler(storage: _SignallingStorage) -> JobHandler:
    return build_chunk_handler(client=storage, embedding_model=MODEL, config=CONFIG)


def _slot_through(session: Session, version_id: int) -> _Slot:
    row = session.execute(
        select(
            cast(DocumentVersion.status, String()),
            DocumentVersion.ir_object_key,
            DocumentVersion.ir_sha256,
            DocumentVersion.content_sha256,
        ).where(DocumentVersion.id == version_id, DocumentVersion.tenant_id == _TENANT)
    ).one()
    return _Slot(str(row[0]), row[1], row[2], row[3])


def _slot_of(engine: Engine, version_id: int) -> _Slot:
    """新连接读一行。复用持有者的 Session 会读到它自己未提交的快照。"""
    with _session(engine) as session:
        return _slot_through(session, version_id)


def _doc_coords_of(engine: Engine, document_id: int) -> tuple[str, str, int]:
    """`document` 的原件三列 `(object_key, file_sha256, size_bytes)`。窄列读，不取实体。"""
    with _session(engine) as session:
        row = session.execute(
            select(Document.object_key, Document.file_sha256, Document.size_bytes).where(
                Document.id == document_id, Document.tenant_id == _TENANT
            )
        ).one()
    return (str(row[0]), str(row[1]), int(row[2]))


def _chunks_through(session: Session, version_id: int) -> list[tuple[int, int, bool]]:
    """(id, ordinal, is_active)。**旧快照那一半必须走调用方给的 Session**，不能新开连接。"""
    rows = session.execute(
        select(Chunk.id, Chunk.ordinal, Chunk.is_active)
        .where(Chunk.version_id == version_id, Chunk.tenant_id == _TENANT)
        .order_by(Chunk.ordinal)
    ).all()
    return [(int(row[0]), int(row[1]), bool(row[2])) for row in rows]


def _chunks_of(engine: Engine, version_id: int) -> list[tuple[int, int, bool]]:
    with _session(engine) as session:
        return _chunks_through(session, version_id)


def _hops_through(session: Session, version_id: int) -> list[tuple[str, str, str, Any]]:
    rows = session.execute(
        select(IngestJob.kind, IngestJob.status, IngestJob.dedupe_key, IngestJob.payload)
        .where(IngestJob.version_id == version_id, IngestJob.tenant_id == _TENANT)
        .order_by(IngestJob.id)
    ).all()
    return [(str(row[0]), str(row[1]), str(row[2]), row[3]) for row in rows]


def _hops_of(engine: Engine, version_id: int) -> list[tuple[str, str, str, Any]]:
    with _session(engine) as session:
        return _hops_through(session, version_id)


def _ir_objects(storage: _SignallingStorage) -> list[str]:
    """桶里的 IR 键。**`_StubStorage.objects` 按 (bucket, name) 元组键存**，别再按名字枚举。"""
    return [
        name
        for (bucket, name) in storage.objects
        if bucket == BUCKET and name.endswith(IR_OBJECT_SUFFIX)
    ]


def _run_after_of(engine: Engine, job_id: int) -> datetime:
    """读回回收写下的退避时刻，直接当 B 领用的 `now`。

    不自己算退避：那是第二套口径，改一处就会让用例假绿（`test_worker_lease_mysql.py:339-341` 同一
    条取舍）。
    """
    with _session(engine) as session:
        moment = session.execute(select(IngestJob.run_after).where(IngestJob.id == job_id)).one()[0]
    assert isinstance(moment, datetime)
    return moment


# ---------------------------------------------------------------------------
# PARSE (a) 之一：不取 FOR UPDATE 不等于不阻塞
# ---------------------------------------------------------------------------


def test_a_held_row_lock_makes_the_parse_update_wait_rather_than_skip(
    engine: Engine, storage: _SignallingStorage
) -> None:
    """A 按住版本行不提交，B 的 PARSE 不是「读旧值写完」，而是等满锁超时被 1205 拒掉。

    `hop_parse.py` 那句「不取 `FOR UPDATE`……正确性另有两道」里的第二道今天只有纸面主张：谓词挡得住
    **倒退**，挡不住**等待**。本格量后者。

    阻塞点归给那句 UPDATE 而不是更早的读，靠一条顺序证据链：B 已经把 IR 写进了桶（`store_ir` 排在
    `_write_ir_columns` 之前），却没留下任何库内坐标——它越过了两次窄读（版本槽与原件槽都是普通
    SELECT，在 InnoDB 上是快照读、不排队），停在第一条写语句上。等满约两秒而不是毫秒级返回，把
    「立即失败」那种读法排除掉。

    分诊方向也要断：拿到的是裸 `OperationalError`，**不是** `AppError`。`runner._is_permanent`
    字面上就是 `isinstance(exc, AppError) and exc.is_permanent`，所以这条等出来的 1205 一律走
    `fail` 通道。
    生产含义按生产默认值读：**50 秒**白等再加一次退避重排，而它在 `last_error` 里跟「解析失败」长得
    一样——运维分不清「库忙」与「文件坏」，这才是本格想报的那件事。
    """
    blocker = _session(engine)
    worker = _session(engine)
    seeded = _seed(worker, storage)
    _queue_hop(worker, seeded, JobKind.PARSE)
    worker.commit()
    job = _claim(worker, seeded, JobKind.PARSE, HOLDER_A, utc_now())

    blocker.execute(
        update(DocumentVersion)
        .where(DocumentVersion.id == seeded.version_id)
        .values(status=VersionStatus.INDEXING)
    )

    elapsed, error = _ThreadRun(lambda: _parse_handler(storage)(worker, job)).start_and_wait()

    assert isinstance(error, OperationalError), f"等锁的形状变了：{error!r}"
    assert "Lock wait timeout" in str(error), error
    assert not isinstance(error, AppError), "1205 若是 AppError 就会被 _is_permanent 判成死案"
    assert elapsed >= _MIN_WAIT_SECONDS, f"{elapsed:.2f}s 就返回了：它没等，是绕过去了"
    assert _ir_objects(storage), "IR 没写进桶：B 停在了写字节之前，本格的归因不成立"

    worker.rollback()
    blocker.rollback()
    slot = _slot_of(engine, seeded.version_id)
    assert slot.status == VersionStatus.PARSING.value
    assert (slot.ir_object_key, slot.ir_sha256, slot.content_sha256) == (None, None, None), (
        f"B 留下了半截写入：回滚没盖住这一跳：{slot}"
    )
    print({"waited_seconds": round(elapsed, 2), "raised": type(error).__name__})
    blocker.close()
    worker.close()


# ---------------------------------------------------------------------------
# PARSE (a) 之二：等完之后，谓词挡住了倒退，读视图带偏了分诊
# ---------------------------------------------------------------------------


def test_a_concurrent_advance_committed_during_the_wait_reports_ir_not_ours(
    engine: Engine, storage: _SignallingStorage
) -> None:
    """A 在 B 等锁期间提交推进：B 的 UPDATE 匹配 0 行（不倒退），但回读报错了名字。

    在册那句「MySQL 在拿到行锁后会**重新求值** WHERE，这与 SQLite 的一次匹配不是一回事」在这里一次
    拿到两半读数：

    1. **谓词是真的。** A 提交后档位是 `indexing`，不在 `entry_states(PARSE)` 内，B 那句 UPDATE 在
       新档位上重求值 ⇒ 匹配 0 行；档位停在 A 推的那一档、没倒回 `parsing`，而 B 一个字节都没写进去
       （`ir_object_key is None`）。
    2. **回读那一半是旧的。** `_write_ir_columns` 的判定 SELECT 是普通快照读，而 B 的读视图早在 A
       提交之前就建立了 ⇒ 它看见的仍是 `parsing`（在入口集内，第一支 `status_advanced` 不触发），
       于是走到第二支 `ir_not_ours`，`recorded` 读出 NULL。库里那一行此刻是 `indexing`——这两件事
       并列就是「读视图与档位现状脱钩」的直接证据。

    顺带一条读码时容易写错的形状：**`ir_not_ours` 那一支的 detail 里根本没有 `current` 键**（只有
    `job_id / version_id / bucket / recorded / reason`）。也就是说这一支连「我以为档位是什么」都不
    回显，那条陈旧读数只活在 `if` 判断里。所以「分诊被带偏」在留痕上是**不可见的**：运维拿到的字面串
    指向「有人绕过状态机直接改了 IR 列」，而真实成因是「有人先推走了档位」。本格断这个键缺席——两支
    各带自己的键集与 reason，顺序被改动、或有人「顺手」把 `current` 补进第二支，都会红。

    报错了名字不等于报错了后果：写侧安全，处置方向被带偏。本格**不依赖 B 真的等过锁**——无论 B 是
    排队等待还是直接撞上已提交的 `indexing`，它的读视图都在 A 提交之前，两支顺序相同；「确实会等」归
    第 1 格，两格各证一半、不互相顶替（所以这里没有 sleep，也就没有 flaky）。

    最后一行孤儿断言要说白：回滚够不到对象存储，桶里那一坨没有行指着它。它不是数据损坏（无人寻址），
    是存储成本——与 `raw_store.py` 记的那条「flush 之后写对象成功、事务回滚就留下孤儿」同一族，本格
    是它在 IR 侧的第一次真库读数。
    """
    blocker = _session(engine)
    worker = _session(engine)
    seeded = _seed(worker, storage)
    _queue_hop(worker, seeded, JobKind.PARSE)
    worker.commit()
    job = _claim(worker, seeded, JobKind.PARSE, HOLDER_A, utc_now())

    stored = threading.Event()
    storage.on_ir_stored = _flag_stored(stored)

    blocker.execute(
        update(DocumentVersion)
        .where(DocumentVersion.id == seeded.version_id)
        .values(status=VersionStatus.INDEXING)
    )

    run = _ThreadRun(lambda: _parse_handler(storage)(worker, job))
    run.start()
    assert stored.wait(_JOIN_TIMEOUT_SECONDS), "handler 没走到写库之前：形状先错了"
    blocker.commit()
    _elapsed, error = run.finish()

    assert isinstance(error, StateConflictError), f"挡住 B 的不是回读判定：{error!r}"
    detail = error.detail
    assert detail.get("reason") == "ir_not_ours", (
        f"分诊变了（包括已被顺手修成 status_advanced 的可能）：{detail}"
    )
    assert "current" not in detail, f"这一支开始回显档位了，键集口径要一起复核：{detail}"
    assert detail.get("recorded") is None, detail

    worker.rollback()
    slot = _slot_of(engine, seeded.version_id)
    assert slot.status == VersionStatus.INDEXING.value, (
        "A 的推进被 B 顶回去了：MySQL 没有在新档位上重新求值 WHERE"
    )
    assert (slot.ir_object_key, slot.ir_sha256, slot.content_sha256) == (None, None, None), (
        f"B 在档位不匹配时仍写了 IR 坐标：{slot}"
    )
    assert len(_ir_objects(storage)) == 1, "重放应当覆盖同一键，而不是留下两个对象"
    print(
        {"reason": detail.get("reason"), "recorded": detail.get("recorded"), "in_db": slot.status}
    )
    blocker.close()
    worker.close()


# ---------------------------------------------------------------------------
# PARSE (b) + (c)：租约易主之后，赢家覆盖同一 IR 对象
# ---------------------------------------------------------------------------


def test_a_lease_flip_leaves_the_winners_bytes_and_exactly_one_next_hop(
    engine: Engine, storage: _SignallingStorage
) -> None:
    """慢 PARSE 被回收重领：输家 `LeaseLostError`、赢家覆盖同一对象、下游只剩一条 CHUNK。

    在册那句「输的那一方拿到的是 `LeaseLostError` 还是 `status_advanced`……三件合起来的形状从未在
    真库上跑过」在此跑通。易主用注入时钟造（推过 `CLAIM_TIMEOUT_SECONDS`），不真等十五分钟。

    交错是这么摆的：A 领走并跑 handler，**在它把 IR 字节写进桶、一个库内坐标都还没落的那一刻**由
    信号缝调 `_reupload` 换掉原件字节并落 document 的摘要列 → A 接着写库（事务开着未提交）→ 推时钟、
    回收、B 领走（`attempts` 变 2）→ B 读到的原件已是新版，写库时阻塞在 A 未提交的那条 UPDATE 上 →
    A 结算撞上已易主的租约、抛 `LeaseLostError` 并回滚 → B 解冻，成为唯一写者。**B 的读视图在 A 回滚
    之前建立，而 A 的写入从未提交过**，所以那个视图本来就是对的——这一族里陈旧读视图不产生错判，与
    第 2 格互补。

    **插入点为什么必须在那一刻而不是「A 跑完之后」**：见下一格——A 的未提交事务里排了 CHUNK 那一行
    `ingest_job`，外键让它在 `document` 主行上持一把隐式锁，此后任何写 `document` 的动作都要等满锁
    超时。把换字节挪到 handler 里第一次 `put_object` 的缝上，正好落在那把锁形成之前，也让「A 读过旧
    字节」成为事实（`load_raw` 排在 `store_ir` 之前）。

    四件终态各挡一种坏法：

    - A 的结算抛 `LeaseLostError` 且 `is_permanent` 为假——它是常规竞争结果，不该判死。真跑时这条异常
      会冲出 `run_once`（`runner.py:276` 的 `succeed` 排在 try 之外），本格直接调 `succeed` 量的就是
      那一处：替身级已钉过次序，这里钉的是类型与永久位。
    - 下游**只剩一条** CHUNK，键的轮次段是 `a2`：A 那次（`a1`）随事务一起没了。幂等键挡不住这件事
      （两个键本来就不同），挡住它的是租约。
    - 桶里恰好一个 IR 对象、写过两次、两次字节不同，而库里 `ir_sha256` 等于**桶里那份**字节的摘要
      ⇒ 输家的字节被覆盖而不是留下孤儿（PARSE (c) 的「覆盖写幂等」在库侧这一半）。
    - `content_sha256` 等于新原件那一版的正文摘要 ⇒ 落住的确实是赢家的内容，不是「坐标新、正文旧」。

    谓词在这一族里**没开火**：PARSE 不推状态（出口只有 `parsing` 自环），A 回滚后档位仍是
    `parsing`，B 的 UPDATE 匹配 1 行。这正是要写明白的一点：**PARSE 对 PARSE 的竞态里唯一闸门是
    租约，状态谓词根本不参与裁决**——它只在「档位已被别的跳推走」那一族里说话（第 1、2 格）。
    """
    clock = _Clock(utc_now())
    worker_a = _session(engine)
    seeded = _seed(worker_a, storage)
    job_id = _queue_hop(worker_a, seeded, JobKind.PARSE)
    worker_a.commit()
    job_a = _claim(worker_a, seeded, JobKind.PARSE, HOLDER_A, clock())
    assert job_a.job_id == job_id
    object_name = build_ir_object_key(
        tenant_id=_TENANT, document_id=seeded.document_id, version_id=seeded.version_id
    )

    def _swap_once(_object_name: str) -> None:
        _reupload(engine, storage, seeded, raw=RAW_B)

    stored = threading.Event()
    storage.on_ir_stored = _swap_once
    _parse_handler(storage)(worker_a, job_a)  # 写完桶、写完库，事务仍开着
    assert len(storage.payloads[object_name]) == 1, "换字节没赶上 A 那一坨 IR：交错没摆出来"

    storage.on_ir_stored = _flag_stored(stored)
    worker_b = _session(engine)
    clock.advance(CLAIM_TIMEOUT_SECONDS + 1)
    stale = reclaim_stale(worker_b, now=clock(), limit=5)
    worker_b.commit()
    assert job_id in stale.requeued, f"回收没动这一行：{stale}"
    due = _run_after_of(engine, job_id)
    clock.advance(max(1.0, (due - clock()).total_seconds() + 1))
    job_b = _claim(worker_b, seeded, JobKind.PARSE, HOLDER_B, clock())
    assert job_b.attempts == 2, f"吃预算的不是领取：attempts={job_b.attempts}"

    run = _ThreadRun(lambda: _parse_handler(storage)(worker_b, job_b))
    run.start()
    assert stored.wait(_JOIN_TIMEOUT_SECONDS), "B 没走到写库之前：交错没摆出来"

    loser: BaseException | None = None
    try:
        succeed(worker_a, job_id=job_id, worker_id=HOLDER_A, now=clock())
    except BaseException as exc:  # 本格要断的就是这个类型
        loser = exc
    worker_a.rollback()  # runner 的失败分支就是这个动作
    elapsed, error = run.finish()
    assert error is None, f"B 这一跳没跑成：{error!r}（等了 {elapsed:.2f}s）"
    succeed(worker_b, job_id=job_id, worker_id=HOLDER_B, now=clock())
    worker_b.commit()

    assert isinstance(loser, LeaseLostError), f"输家的形状变了：{loser!r}"
    assert not loser.is_permanent, "易主被判成永久失败：这一行再也不会重跑"

    with _session(engine) as probe:
        row = probe.execute(
            select(IngestJob.status, IngestJob.locked_by, IngestJob.attempts).where(
                IngestJob.id == job_id
            )
        ).one()
    assert (str(row[0]), row[1], int(row[2])) == (JobStatus.SUCCEEDED.value, HOLDER_B, 2), row

    slot = _slot_of(engine, seeded.version_id)
    assert slot.ir_object_key == object_name
    assert slot.ir_sha256 == hashlib.sha256(storage.objects[(BUCKET, object_name)]).hexdigest(), (
        "列里的摘要不等于桶里那份字节：覆盖写没自愈合，孤儿主张才成立"
    )
    expected = digest_document(
        parse_document(RAW_B, file_name=FILE_NAME, mime_type=MIME_TYPE, limits=LIMITS)
    )
    assert slot.content_sha256 == expected.content_sha256, "落住的不是赢家的正文（坐标新、正文旧）"
    writes = storage.payloads[object_name]
    assert len(writes) == 2 and writes[0] != writes[1], f"覆盖写没真的发生：{len(writes)} 次"
    assert len(_ir_objects(storage)) == 1, "覆盖写留了两个对象：`build_ir_object_key` 不再是纯函数"

    chunks = [hop for hop in _hops_of(engine, seeded.version_id) if hop[0] == JobKind.CHUNK.value]
    assert chunks == [
        (
            JobKind.CHUNK.value,
            JobStatus.PENDING.value,
            hop_dedupe_key(JobKind.CHUNK, seeded.version_id, 2),
            {},
        )
    ], f"下游排了两条或排错了轮次：{chunks}"
    assert slot.status == VersionStatus.PARSING.value, (
        "PARSE 推了状态：与「本跳一个状态字节都不写」那条定案冲突"
    )
    print({"loser": type(loser).__name__, "ir_writes": len(writes), "next_hop": chunks[0][2]})
    worker_a.close()
    worker_b.close()


# ---------------------------------------------------------------------------
# PARSE (b) 附：外键让未提交的 hop 事务在 document 主行上持一把隐式锁
# ---------------------------------------------------------------------------


def test_an_open_parse_transaction_blocks_writes_to_the_parent_document_row(
    engine: Engine, storage: _SignallingStorage
) -> None:
    """没提交的 PARSE 挡住的不是版本行，还有它从没写过的 `document` 主行——外键的隐式锁。

    这一格是第 3 格那个插入点的**来源**（在那里 `_reupload` 只能塞进 `store_ir` 的信号缝），但它自己
    是一条独立的读数，所以单独立格而不是写成第 3 格的前置注释。

    机制要说清是谁加的锁：`hop_parse` 只写 `document_version` 七列与一条 `ingest_job`，
    **对 `document` 一个字节都不写**，所以挡住父行的不是任何显式语句，而是子表上的外键
    （2026-12-14 从 `information_schema.key_column_usage` 读到
    `fk_ingest_job_document_id_document`，同一张查询里还有 `fk_chunk_version_id_document_version`、
    `fk_acl_grant_document_id_document`、`fk_document_acl_document_id_document`，以及
    `fk_document_current_version`——**`document` 与 `document_version` 互为父子**）。这把锁的
    **模式**没直接读到：`performance_schema.data_locks` 对 `kb` 账号是 1045
    （`docs/progress/p6-round4.md` 步 T 的运维账），能证的只是「它挡住了父行的 UPDATE」与
    「A 回滚后同一语句毫秒级通过」这一对归属证据。

    后果比等待更要紧，而且是一条**分叉**不是死锁：`store_raw` 排在那句 UPDATE 之前，回滚够不到
    对象存储 ⇒ 桶里已是新字节而 `document.file_sha256` 仍是旧摘要，此后 `load_raw` 对这篇文档
    **恒 409**，话术指向「存储与库不一致」而真因是「一次锁等待失败的重传」。今天产不出这个形状——
    `intake` 每次都新建 document，键含 document id，覆盖不到别人的对象。**它会出现在「同一文档
    重传成新版本」那一天**（要先解掉 `activation.py` 只做首版那条限制），届时这道分叉必须与
    「版本级降档」一起想清楚，别把它当假想敌：本格是它的第一次真库读数，而最后那两句断言给出的是
    它的自愈条件——只有把行写回去的那个人回来了，分叉才合上。

    不成文的那半截归 `rules/migrations.md` 与 `rules/indexing.md` 回填（计划前提 6：`chunk` 与
    `acl_grant` 从未出现在任何锁序叙述里）。**环形等待（1213）本轮没量**，指名属步 V——那一轮的两个
    形状（同键 grant、并发上传去重）都同时在父行与子行上动手。
    """
    worker = _session(engine)
    seeded = _seed(worker, storage)
    _queue_hop(worker, seeded, JobKind.PARSE)
    worker.commit()
    job = _claim(worker, seeded, JobKind.PARSE, HOLDER_A, utc_now())

    _parse_handler(storage)(worker, job)  # 事务开着：七列 UPDATE + 一条 CHUNK

    started = time.monotonic()
    with pytest.raises(OperationalError) as blocked:
        _reupload(engine, storage, seeded, raw=RAW_B)
    waited = time.monotonic() - started
    assert "Lock wait timeout" in str(blocked.value), blocked.value
    assert not isinstance(blocked.value, AppError), "1205 若包成 AppError 就会被结算侧分诊成死案"
    assert waited >= _MIN_WAIT_SECONDS, f"{waited:.2f}s 就返回了：它没等，是绕过去了"

    raw_key = build_raw_object_key(tenant_id=_TENANT, document_id=seeded.document_id)
    assert storage.objects[(BUCKET, raw_key)] == RAW_B, "字节没进桶：下面那半段读的是别的东西"
    object_key, sha, size = _doc_coords_of(engine, seeded.document_id)
    assert (object_key, sha, size) == (raw_key, hashlib.sha256(RAW_A).hexdigest(), len(RAW_A)), (
        f"列跟着桶走了：{(object_key, sha, size)}"
    )

    with pytest.raises(RawIntegrityError) as stale:
        load_raw(
            storage, RawLocation(bucket=BUCKET, object_key=object_key, sha256=sha, size_bytes=size)
        )
    assert "摘要" in str(stale.value) and "长度" not in str(stale.value), (
        f"分岔没被摘要那一问接住：{stale.value}"
    )

    worker.rollback()
    started = time.monotonic()
    _reupload(engine, storage, seeded, raw=RAW_B)
    freed = time.monotonic() - started
    assert freed < _MIN_WAIT_SECONDS, f"A 都回滚了还等 {freed:.2f}s：挡它的不是那个事务"
    assert _doc_coords_of(engine, seeded.document_id)[1] == hashlib.sha256(RAW_B).hexdigest()
    print({"waited_seconds": round(waited, 2), "after_rollback": round(freed, 3)})
    worker.close()


# ---------------------------------------------------------------------------
# CHUNK (b) 之一：第一个写者没提交时，第二个不是撞索引而是等锁
# ---------------------------------------------------------------------------


def test_an_uncommitted_chunk_writer_makes_the_next_one_wait_not_collide(
    engine: Engine, storage: _SignallingStorage
) -> None:
    """A 写完块没提交，B 写同一批 ordinal 是**等锁等到超时**（1205），不是撞唯一索引（1062）。

    在册那句「CHUNK 交错出来的形状是『ordinal 重复』这种撞唯一索引的事」**只说对了一半**：InnoDB 对
    **未提交**的重复键先要一个共享锁排队，队不上就是 1205；撞索引是**等完之后**的事——那是第 6 格。
    两格必须分开：合成一句就会得出「唯一索引挡住并发写者」这个错结论，而它决定了要不要给 `chunk` 补
    锁序（前提 6 那条未成文的半截）。

    三个类型名各挡一种改法：`OperationalError`（等锁）而不是 `IntegrityError`（撞索引），且都不是
    `AppError`——`write_chunks` 只 flush、不自拼 try/except（规矩 6），所以这个错在 `runner` 那侧一律
    进 `fail` 通道，退避一次就自愈。

    归因给 INSERT 而不是别的语句：`services/indexing/chunks.py` 里没有任何 `with_for_update`（本轮
    grep 过），前缀读与枚举读全是快照读，B 的第一条写语句就是那句 INSERT。
    """
    blocker = _session(engine)
    worker = _session(engine)
    seeded = _seed(blocker, storage, status=VersionStatus.INDEXING)
    plan = _plan()
    digest = CONFIG.digest()

    first = write_chunks(blocker, plan, _target(seeded, is_active=False), digest)
    assert len(first.inserted_ordinals) == len(plan.drafts), "首切没整批插入：种子的形状变了"

    elapsed, error = _ThreadRun(
        lambda: write_chunks(worker, plan, _target(seeded, is_active=False), digest)
    ).start_and_wait()

    assert isinstance(error, OperationalError), f"等锁的形状变了：{error!r}"
    assert not isinstance(error, IntegrityError), (
        "它直接撞了唯一索引：没排队，与第 6 格的分工不成立"
    )
    assert not isinstance(error, AppError), "自造异常混进来了：write_chunks 不该有分诊层"
    assert "Lock wait timeout" in str(error), error
    assert elapsed >= _MIN_WAIT_SECONDS, f"{elapsed:.2f}s 就返回了：它没等"

    blocker.commit()
    worker.rollback()
    rows = _chunks_of(engine, seeded.version_id)
    assert [row[0] for row in rows] == list(first.chunk_ids), "B 的失败动了 A 未提交的行"
    assert len(rows) == len(plan.drafts), f"B 追加了重复批次：{len(rows)} 行"
    print({"waited_seconds": round(elapsed, 2), "rows_after": len(rows)})
    blocker.close()
    worker.close()


# ---------------------------------------------------------------------------
# CHUNK (b) 之二：看不见已提交的行，就撞上唯一索引
# ---------------------------------------------------------------------------


def test_a_stale_read_view_writes_ordinals_it_cannot_see_and_hits_the_unique_index(
    engine: Engine, storage: _SignallingStorage
) -> None:
    """B 的读视图在 A 提交之前建立 ⇒ 它按「库里一块都没有」算 reconcile，落库时撞 1062。

    这一格不需要线程，而且**刻意不用**：把「别人已经改完」这一半交给顺序就能钉死，比交给时序可靠
    （第 5 格证「同时改」，本格证「已改完」，两格不互相顶替）。四个动作依次发生——B 读一次（建立读
    视图，看见 0 行）→ A 写并 commit → B 再读一次（**仍然 0 行**，这句是「库里已有行而它看不见」的
    直接证明）→ B 写。

    为什么要单独证它：`write_chunks` 的前缀复用与删尾段全靠「先读现有行」，读的是快照。所以挡住交错
    写者的**不是谓词、不是 reconcile，是 `uq_chunk_version_ordinal`**（`db/models/content.py:332`
    那条唯一约束）。
    这正是前提 6 那条未成文半截的实测答案：`chunk` 从不出现在任何锁序叙述里，兜住它的是唯一索引 +
    一次可重试的失败（第 7 格证可重试）。

    断 `IntegrityError` 且 `orig.args[0] == 1062`、句子里点名那条索引：如果 MySQL 把它变成别的（例如
    1213 死锁），说明「靠唯一索引兜」这条主张在真库上不稳，要改的是文档而不是用例。A 那一侧必须一字
    未动——包括它回填的 `chunk_count`。
    """
    writer = _session(engine)
    observer = _session(engine)
    seeded = _seed(writer, storage, status=VersionStatus.INDEXING)
    plan = _plan()
    digest = CONFIG.digest()
    count = len(plan.drafts)

    def _visible_rows() -> int:
        return int(
            observer.execute(
                select(func.count()).select_from(Chunk).where(Chunk.version_id == seeded.version_id)
            ).scalar()
        )

    assert _visible_rows() == 0, "读视图的建立读法变了：本格的对照不成立"

    first = write_chunks(writer, plan, _target(seeded, is_active=False), digest)
    writer.commit()

    assert _visible_rows() == 0, "读视图被刷新了：本格要证的交错根本不存在"

    with pytest.raises(IntegrityError) as raised:
        write_chunks(observer, plan, _target(seeded, is_active=False), digest)
    origin = raised.value.orig
    assert origin is not None and origin.args[0] == 1062, f"不是重复键：{origin!r}"
    assert "uq_chunk_version_ordinal" in str(origin), origin
    observer.rollback()

    rows = _chunks_of(engine, seeded.version_id)
    assert [row[0] for row in rows] == list(first.chunk_ids), "撞索引的写者动了已提交的行"
    assert len(rows) == count
    with _session(engine) as probe:
        landed = probe.execute(
            select(DocumentVersion.chunk_count).where(DocumentVersion.id == seeded.version_id)
        ).scalar()
    assert landed == count, f"回填的分块数被打脏：{landed}"
    print({"code": origin.args[0], "index": "uq_chunk_version_ordinal", "rows": len(rows)})
    writer.close()
    observer.close()


# ---------------------------------------------------------------------------
# CHUNK (b) 之三：撞完之后重放是干净的，且不换主键
# ---------------------------------------------------------------------------


def test_a_clean_retry_reuses_the_same_ids_while_retracting_visibility(
    engine: Engine, storage: _SignallingStorage
) -> None:
    """1062 之后开新事务重放同一份计划：全部复用、零插入、零删除，而主键一字不动。

    这一格给上一格的结论收口：**撞索引是可重试的**，所以 `fail` 通道（退避重排）是对的处置，不必为它
    开永久码。反过来说，如果重放在这里插入新行或换掉 id，Milvus 侧的主键就对不上了——那才是真正需要
    判死的形状，也是本格最硬的那条断言（`again.chunk_ids == first.chunk_ids`）。

    后半截顺手把 `is_active` 从 True 收回 False（`_refresh_kept` 让可见性跟 target 走）：这是「一次
    CHUNK 重放收回已放行块」的最小读数，代价（窗口期不可检索）归第 8 格。
    **`is_active=True` 是本格手搓的**——生产里那一档由 EMBED 结算翻，本文件不接真上游。
    """
    writer = _session(engine)
    seeded = _seed(writer, storage, status=VersionStatus.INDEXING)
    plan = _plan()
    digest = CONFIG.digest()
    count = len(plan.drafts)
    assert count >= 2, f"这份正文只切出 {count} 块，重放断言没有信息量"

    first = write_chunks(writer, plan, _target(seeded, is_active=True), digest)
    writer.commit()

    retry = _session(engine)
    again = write_chunks(retry, plan, _target(seeded, is_active=False), digest)
    assert again.chunk_ids == first.chunk_ids, "重排放大了派生索引的主键：Milvus 侧会对不上"
    assert again.reused_ordinals == tuple(range(count)), again.reused_ordinals
    assert again.inserted_ordinals == (), again.inserted_ordinals
    assert again.deleted == 0, again.deleted
    retry.commit()

    rows = _chunks_of(engine, seeded.version_id)
    assert [row[0] for row in rows] == list(first.chunk_ids)
    assert [row[1] for row in rows] == list(range(count))
    assert all(row[2] is False for row in rows), f"可见性没跟着 target 走：{rows}"
    print({"reused": len(again.reused_ordinals), "inserted": len(again.inserted_ordinals)})
    writer.close()
    retry.close()


# ---------------------------------------------------------------------------
# CHUNK (c)：收回可见性与排下一跳落在同一次提交里
# ---------------------------------------------------------------------------


def test_the_chunk_flip_and_the_next_hop_land_in_one_commit(
    engine: Engine, storage: _SignallingStorage
) -> None:
    """CHUNK 结算：块翻回不可见 + EMBED 排出去，提交前另一条连接一件都看不见，提交后同时看见。

    在册那句「窗口是 0，真库上取决于 EMBED 什么时候领走，**没量过**」在这里量掉前一半。三段读法：

    1. **提交前**（handler 与 `succeed` 已 flush、事务未提交）新开一条连接：块仍全部可见、EMBED 仍
       不在队里。也就是说库里不存在「块被收回但没人负责重算」那个半截状态——它连**被看见**的机会都没有。
    2. **提交后**再开一条：`全部 is_active=False` 与「一条 pending 的 EMBED，payload 的
       `expected_chunks` 等于实际行数」同时成立，且 CHUNK 行已 `succeeded`。这两件事若分两次提交，
       第 1 段就会读到其中一件。
    3. **旧快照**（CHUNK 之前开事务、读过一次的那条连接）之后再看，块仍然全是可见、EMBED 仍然不在。
       这条不是给性能用的：它说明「窗口」对**已经开跑的长查询**根本不生效——一个在提交前起步的读会按
       自己那一份快照服务完。这是 InnoDB 的语义而不是本仓的实现，写下来是为了别让下一个人以为翻列能
       拦住正在飞的检索。

    驱动序列（claim → commit → handler → succeed → commit）刻意手搓而不是调 `run_once`：**要能在提交
    前插一次读**。它与 `runner.run_once` 的两处提交一一对应，而那两处提交的数量由
    `tests/test_workers_claim.py` 的 AST 配额表按数量钉住——两半合起来才是「生产路径上也是一次
    提交」。

    另有一件必须说白：**这一族窗口今天没有生产入口**。`exit_states(EMBED) = {ready}` 与
    `entry_states(CHUNK) = {parsing, indexing, failed}` 不相交（那条集合等式写在
    `tests/test_ingest_states.py`，在默认门禁里，不藏在本文件的 skip 之后）——EMBED 结算只翻
    `chunk.is_active`、不推档位，所以「READY 的版本被重放一次 CHUNK」今天走不到。本格的「已放行 +
    `indexing`」是手搓形状，与 `tests/test_workers_chunk.py` 的重放那一族同一取舍。收尾时刻（EMBED
    何时被领走、窗口多长）**本档未量**：那要真百炼 embedding，属下一轮。
    """
    worker = _session(engine)
    seeded = _seed(worker, storage, status=VersionStatus.INDEXING, with_ir=True)
    plan = _plan()
    digest = CONFIG.digest()
    count = len(plan.drafts)

    landed = write_chunks(worker, plan, _target(seeded, is_active=True), digest)
    _queue_hop(worker, seeded, JobKind.CHUNK)
    worker.commit()

    observer = _session(engine)
    before = _chunks_through(observer, seeded.version_id)
    assert [row[2] for row in before] == [True] * count, "手搓的已放行形状没落住"
    assert [hop[0] for hop in _hops_through(observer, seeded.version_id)] == [JobKind.CHUNK.value]

    job = _claim(worker, seeded, JobKind.CHUNK, HOLDER_A, utc_now())
    _chunk_handler(storage)(worker, job)
    succeed(worker, job_id=job.job_id, worker_id=HOLDER_A, now=utc_now())

    mid_chunks = _chunks_of(engine, seeded.version_id)
    assert [row[2] for row in mid_chunks] == [True] * count, (
        "提交前就有人看见了翻列：半截状态可被寻址"
    )
    assert [hop[0] for hop in _hops_of(engine, seeded.version_id)] == [JobKind.CHUNK.value], (
        "提交前就排出了 EMBED：收回与重排不是一次落库"
    )

    worker.commit()

    after = _chunks_of(engine, seeded.version_id)
    assert [row[0] for row in after] == list(landed.chunk_ids), "翻可见性换了主键：派生索引对不上"
    assert [row[1] for row in after] == list(range(count))
    assert [row[2] for row in after] == [False] * count, after
    hops = _hops_of(engine, seeded.version_id)
    assert [(hop[0], hop[1]) for hop in hops] == [
        (JobKind.CHUNK.value, JobStatus.SUCCEEDED.value),
        (JobKind.EMBED.value, JobStatus.PENDING.value),
    ], f"收回与重排没在同一次提交里：{hops}"
    payload = hops[1][3]
    assert payload is not None and payload.get(EXPECTED_CHUNKS_KEY) == count, payload
    assert _slot_of(engine, seeded.version_id).status == VersionStatus.INDEXING.value

    still = _chunks_through(observer, seeded.version_id)
    assert [row[2] for row in still] == [True] * count, "旧快照看见了翻列：本格的对照读法不成立"
    assert [hop[0] for hop in _hops_through(observer, seeded.version_id)] == [
        JobKind.CHUNK.value
    ], "旧快照看见了新排的 EMBED：读视图没钉住"
    print({"window_opens": "chunk committed", "window_closes": "EMBED settle（本档未量）"})
    observer.close()
    worker.close()


# ---------------------------------------------------------------------------
# 步 U 记下的那句「1213 未量」：把它量掉（步 V）
# ---------------------------------------------------------------------------


def _is_deadlock(error: BaseException | None) -> bool:
    """按**错误号**判死锁，不按异常类型。

    1213 与 1205 都是 `OperationalError`，只看类型会把「两支各自等满超时」读成「死锁被检测出来」——
    而这两件事的结论正好相反（前者说明环形等待成立且内核接住了，后者说明锁语义被改坏了）。
    """
    return isinstance(error, OperationalError) and "1213" in str(error)


def test_a_reverse_lock_order_between_parse_and_activation_deadlocks(
    engine: Engine, storage: _SignallingStorage
) -> None:
    """反着排的两个真写者形成环形等待，InnoDB 判的是 1213 而不是两发各自等满 1205。

    第 5 格末尾那句「环形等待（1213）本轮没量，指名属步 V」在这一格补上。**两个写者都是生产函数**，
    不是凭空排的两句 SQL：

    - **正序**那一支是 `activation._read_pointer` → `_read_version_slot`，即模块头第 3 条那句
      「全局锁序是 `document` → `document_version`」；
    - **反序**那一支是 `hop_parse` 今天的实际次序：`_write_ir_columns` 先 UPDATE `document_version`
      （拿版本行 X 锁），随后 `_queue_chunk` 插一条 `ingest_job`——那根外键
      （`fk_ingest_job_document_id_document`，第 5 格刚从 `information_schema` 数到）让插入先对
      父 `document` 行取隐式锁。**PARSE 这一跳本身就是反序的**，而 `activation.py:22-27` 那句
      「反过来排会与并发跑动的 **ACL 作业**形成环形等待」把风险点认在了 ACL 上。

    两点读数的价值不同，别混成一句「有死锁检测就没事」：

    1. **代价是整事务回滚，不只是那条撞死的语句**：牺牲者那一支的两步（版本列 + 下游作业）一起消失，
       两句都得重新跑过。生产里 PARSE 的第一拍还多一件——`store_ir` 排在事务之外，于是同一族
       「桶新字节 + 库旧坐标」的分叉会由死锁触发而不只由 1205 触发（第 5 格量的是后一条）。
       **本格不复现那半件**：它直接写列、不走 handler，所以桶里一个 IR 对象都没有（`print` 那项
       就是这条的证据），外推的那一句属第 5 格，不属本格。
    2. **谁死不由我们定**。InnoDB 按 undo 量挑牺牲者（这里两支的写入量不同），所以断言只能写成
       「恰好一发拿到 1213、另一发落定」，不许写成「PARSE 那一支一定赢」。把它写成固定一侧的用例，
       下一次内核换策略就会红在量具上。

    **这是复刻而不是 handler 本体**（本轮的裁决）：真跑 `activate_version` 要先造齐「整版已放行」
    的列（`_require_version_landed`），真跑两个 handler 则要撞上「同一文档同时有 PARSE 重放与
    INDEX 结算」这个今天没有生产入口的时序（激活只做首版）。所以这一格证的是**锁序的形状**，
    不主张「线上已经死过」。
    """
    seeded = _seed(_session(engine), storage)
    ir_key = build_ir_object_key(
        tenant_id=_TENANT, document_id=seeded.document_id, version_id=seeded.version_id
    )
    parked = threading.Event()
    pointing = threading.Event()
    release = threading.Event()
    holder = _session(engine)
    activator = _session(engine)

    def _parse_side() -> None:
        """PARSE 的次序：先写版本行，再排下一跳（那根外键顺带要父文档行的隐式锁）。"""
        holder.execute(
            update(DocumentVersion)
            .where(
                DocumentVersion.id == seeded.version_id,
                DocumentVersion.tenant_id == _TENANT,
            )
            .values(ir_object_key=ir_key)
        )
        parked.set()
        assert release.wait(_JOIN_TIMEOUT_SECONDS), "对面没放行：这一格根本没形成环"
        _queue_hop(holder, seeded, JobKind.CHUNK)
        holder.commit()

    def _activation_side() -> None:
        """激活的次序：模块头第 3 条那句 `document` → `document_version`，两步都是生产函数。"""
        activation._read_pointer(activator, tenant_id=_TENANT, document_id=seeded.document_id)
        pointing.set()
        activation._read_version_slot(activator, tenant_id=_TENANT, version_id=seeded.version_id)
        activator.commit()

    parse = _ThreadRun(_parse_side)
    parse.start()
    assert parked.wait(_JOIN_TIMEOUT_SECONDS), "版本行没锁上：seed 的形状变了"
    actor = _ThreadRun(_activation_side)
    actor.start()
    assert pointing.wait(_JOIN_TIMEOUT_SECONDS), "对面没拿到父行锁：`_read_pointer` 的形状变了"
    # 等对面真的排到版本行那把锁上，而不是还排在父行之前——否则放出去的是两条互不相干的等待
    time.sleep(_INTERLEAVE_SECONDS)
    release.set()
    parse_elapsed, parse_error = parse.finish()
    act_elapsed, act_error = actor.finish()

    parse_lost = _is_deadlock(parse_error)
    assert parse_lost != _is_deadlock(act_error), (
        f"环形等待没形成，或两支一起被判死：parse={parse_error!r} activation={act_error!r}"
    )
    survivor_error = act_error if parse_lost else parse_error
    assert survivor_error is None, f"活下来的那支也没走完：{survivor_error!r}"
    assert max(parse_elapsed, act_elapsed) < _LOCK_WAIT_SECONDS, (
        f"两支分别等了 {parse_elapsed:.2f}s / {act_elapsed:.2f}s：那是 1205 各等满，不是死锁检测"
    )
    assert not isinstance(parse_error, AppError) and not isinstance(act_error, AppError), (
        "自造异常混进锁层：1213 在 runner 那侧应进 fail 通道而不是死案"
    )

    slot = _slot_of(engine, seeded.version_id)
    kinds = [hop[0] for hop in _hops_of(engine, seeded.version_id)]
    if parse_lost:
        assert slot.ir_object_key is None, (
            f"牺牲者的版本列还在（{slot.ir_object_key}）：1213 回滚的是整事务而不是那一条语句"
        )
        assert kinds == [], f"牺牲者排出的作业留下了：{kinds}"
    else:
        assert slot.ir_object_key == ir_key
        assert kinds == [JobKind.CHUNK.value], f"赢家那一支的下游不完整：{kinds}"
    print(
        {
            "victim": "parse" if parse_lost else "activation",
            "parse_seconds": round(parse_elapsed, 3),
            "activation_seconds": round(act_elapsed, 3),
            "ir_objects_in_bucket": len(_ir_objects(storage)),
        }
    )
    holder.close()
    activator.close()
