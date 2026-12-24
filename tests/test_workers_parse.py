"""PARSE handler（步 G）：原件字节 → IR 对象 → `document_version` 的七列。

这一跳是导入链路里第一个**会读对象存储**的 handler，也是第一个把解析结果写回 MySQL 的。
用例分三族，各族钉住一个「接错了也不会红」的形状：

1. **落库形状**：七列一次写完（恰好一条 UPDATE），桶里的字节与 `ir_sha256` 自洽，两条摘要不互换，
   **状态列一个字节都不动**。最后那条是本步的定案而非遗漏：`VersionStatus` 没有 `PARSED` 档，
   「解析完了」的唯一证据是 `ir_object_key` 非空——状态列与内容列不能有两个真值源，理由写在
   `handlers.py` 模块 docstring 第 6 条。
2. **入口判定与坐标**：档位不在 `TRANSITIONS[PARSE]` 的入口集里就 409，且**一次存储调用都不发**
   （判档排在读字节之前，否则每次误排都要先烧一趟 50 MiB 的下载）；库里是枚举外的脏值时报 409
   而不是让行加载抛裸 `LookupError`；缺 version 行 / 快照记了个没有的文档 / 缺位置列 / 跨租户 /
   缺 `version_id` 各有归属。
3. **失败分类与串接**：解析族错误带 `is_permanent` → runner 一轮就落 `rejected`；存储侧的摘要
   不符与传输失败**不带** → 退回 pending 并写 `run_after`。这一族走 `run_once`，钉的是「步 F 那条
   通道在这条链上真接得上」，不是重复测 `settle.abandon`。

**并发那一维不靠时序证。** SQLite 的库级写锁让「handler 正在跑时另一连接提交」结构上跑不起来
（实测等满 busy timeout 报 `database is locked`），取舍与 `_traced` 的出处同一份，见
`tests/test_workers_handlers.py` 的模块 docstring。所以「写时带 status 谓词挡并发覆盖」断的是
**语句形状**：那条 `UPDATE document_version` 的 WHERE 里要同时出现状态列、`IN (` 与 `tenant_id`，
绑定参数里要出现入口集那几档；SET 里除了 ORM 自动带的 `updated_at` 只能有那七列。摘掉谓词的变异
会让这条红，而任何时序型用例在 CI 上只会 flaky。

回读判定的两条否决支（`status_advanced` / `ir_not_ours`）用的是 `moved_under_the_write`：它在
**同一个连接、同一个事务**里把行改成别的样子，注入点在 UPDATE 与回读之间——窗口是真的，来源不是。
「别的事务能不能在真 MySQL 上落进这个窗口」仍未验，别把这两条当并发已证。

未验（写进 `docs/progress/p6-round2-readings.md` 的「步 G 的读数」，别在这里当已验）：
真 MySQL 8.4 上「谓词实际挡住哪几档」、
`document` 没有 bucket 列导致的桶名不对称（桶改名后历史原件读不到）、不取 `FOR UPDATE` 时的
真实串行性（这一跳的正确性靠租约 + 谓词，不靠行锁，见 `handlers.py` 口径 6 的第二半）。
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import pytest
from sqlalchemy import String, cast, create_engine, event, select, text, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

import factories as f
from kb.core.errors import AppError, UpstreamError
from kb.db.base import Base
from kb.db.models import Document, DocumentVersion, IngestJob
from kb.db.models.enums import JobKind, JobStatus, VersionStatus
from kb.services.ingest.keys import hop_dedupe_key
from kb.services.ingest.states import StateConflictError, StatusWriter, entry_states
from kb.services.parsing import ParseLimits, digest_document, parse_document
from kb.services.parsing.errors import ParseTooLargeError, UnsupportedFormatError
from kb.services.storage import (
    IrLocation,
    RawIntegrityError,
    build_ir_object_key,
    load_ir,
    store_raw,
)
from kb.workers import ClaimedJob, JobHandler, JobStateError, enqueue, run_once
from kb.workers.hop_parse import build_parse_handler
from storage_fakes import BUCKET, _s3_error, _StubStorage

#: 领取时刻：naive UTC，与 `test_workers_handlers.py` 同一基准口径
T0 = datetime(2026, 5, 1, 9, 0, 0)
WORKER = "worker-parse"

#: 领取快照带的请求 id（0010 起的列）。给**非空**值而不是 None，是为了让「下游继承上游」这一格
#: 在本文件的下游断言里可读：默认 None 时「没传」与「传了但上游是 None」在库里同形。
REQUEST = "req-parse-seed"

RAW_TEXT = "# 报销制度\n\n差旅报销需提供发票原件。\n\n## 额度\n\n市内交通每日 200 元。\n"
RAW = RAW_TEXT.encode("utf-8")
FILE_NAME = "报销制度.md"
MIME_TYPE = "text/markdown"
#: 测试传的是与 Settings 默认同源的那一份。**handler 一律用调用方给的**——「内部自己
#: `ParseLimits()`」由 `test_a_byte_limit_from_the_registrant_is_enforced` 挡
LIMITS = ParseLimits()

#: 一个三路证据都不成立的输入：扩展名不在表内、magic 不匹配、含 NUL 所以也不被判成纯文本
UNKNOWN_BYTES = b"MZ\x90\x00\x03\x00\x00\x00"

#: PARSE 写的七列。**名单只有一份**：SET 子句的形状断言与读回都取自它，
#: 「顺手多写一列」在这里会红，而不是悄悄绿过去
IR_COLUMNS: tuple[str, ...] = (
    "parser",
    "parser_version",
    "ir_bucket",
    "ir_object_key",
    "ir_sha256",
    "ir_size_bytes",
    "content_sha256",
)
#: PARSE 不许碰的列：状态与时间属别的跳，失败文本属结算侧
NOT_PARSES: tuple[str, ...] = ("status", "chunk_count", "indexed_at", "failure_reason")

#: 读回时连带的非 IR 列（断「没被碰」）
_OTHER_COLUMNS: tuple[str, ...] = ("chunk_count", "indexed_at", "failure_reason")

#: 任何 UPDATE 都会顺手带上的那几列。`updated_at` 来自 `TimestampMixin` 的 `onupdate`——它是
#: 「这一行被改过」的事实，不是 PARSE 的判定，所以在 SET 形状断言里单列出来，与七列混在一起会让
#: 「顺手多写一列」这个变异与它分不清。
_AUTO_SET: frozenset[str] = frozenset({"updated_at"})

#: 两种留痕的 reason。`hop_parse.py` 里的 `_REASON_*` 是给人读的中文，测试按**子串**认它
#: （同 `test_workers_handlers.py` 的 `"缺 trigger" in str(...)`）——把文案抽成两边共享的常量，
#: 就会让「改一句中文」红掉一条本想说「这两种痕互不顶替」的结构断言。
REPARSE_HINT = "重解析"
WARNING_HINT = "告警"


# ---------------------------------------------------------------------------
# fixture 与探针
# ---------------------------------------------------------------------------


@pytest.fixture
def engine(tmp_path: Any) -> Iterator[Engine]:
    """文件库：要第二条连接的可见性与 engine 事件，内存库都给不出。

    取舍与 `tests/test_workers_handlers.py` 的 `engine` 同一份，不在这里重述理由。
    """
    import kb.db.models  # noqa: F401  # 登记全部模型，否则外键表不存在

    bound = create_engine(f"sqlite:///{tmp_path / 'parse.db'}")

    @event.listens_for(bound, "connect")
    def _enable_fk(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bound)
    try:
        yield bound
    finally:
        bound.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    with Session(engine) as bound:
        yield bound


@dataclass(frozen=True)
class Seeded:
    tenant_id: int
    kb_id: int
    document_id: int
    version_id: int


def seed(
    session: Session,
    storage: _StubStorage,
    *,
    raw: bytes = RAW,
    file_name: str = FILE_NAME,
    mime_type: str | None = MIME_TYPE,
    status: VersionStatus = VersionStatus.PARSING,
    bucket: str = BUCKET,
) -> Seeded:
    """按**受理层的真实形状**种一篇待解析的文档：原件已在桶里，坐标落在 `document` 上。

    位置三列取 `store_raw` 的真产物，不手写摘要——「桶里那坨字节的 sha256 就是列里记的」这个
    前提如果是编的，`load_raw` 一验就炸，被测的就不再是 handler。`fetch_error` 型桩件不影响
    这里：`store_raw` 只发 put。

    末尾清空调用记录：各族用例断的是**handler 自己发了哪几回**，种子那次 put 不算。
    """
    tenant = f.make_tenant(session, slug="acme")
    kb = f.make_kb(session, tenant)
    document = f.make_document(session, tenant, kb, file_name=file_name, mime_type=mime_type)
    location = store_raw(
        storage, payload=raw, bucket=bucket, tenant_id=tenant.id, document_id=document.id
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
    session.flush()
    storage.calls.clear()
    return Seeded(
        tenant_id=tenant.id,
        kb_id=kb.id,
        document_id=document.id,
        version_id=version.id,
    )


def job_for(seeded: Seeded, **overrides: object) -> ClaimedJob:
    """领取快照。`document_id` 与 `version_id` 都填上——受理排 PARSE 时两个都有。"""
    values: dict[str, Any] = {
        "job_id": 11,
        "tenant_id": seeded.tenant_id,
        "kind": JobKind.PARSE,
        "document_id": seeded.document_id,
        "version_id": seeded.version_id,
        "payload": {},
        "attempts": 1,
        "max_attempts": 3,
        "dedupe_key": "parse-1",
        "request_id": REQUEST,
        "started_at": T0,
        "worker_id": WORKER,
        "claimed_at": T0,
    }
    values.update(overrides)
    return ClaimedJob(**values)  # type: ignore[arg-type]


def run_parse(
    session: Session,
    storage: _StubStorage,
    seeded: Seeded,
    *,
    limits: ParseLimits = LIMITS,
    bucket: str = BUCKET,
    drift: list[Any] | None = None,
    **job_overrides: object,
) -> None:
    """跑一次 handler（不 flush：事务归属在 runner，口径 2）。

    桶名与上限由注册点翻出来传进来，本层不碰 Settings——`build_*` 的注入缝正是这条口径的形状。
    `job_overrides` 转给 `job_for`，给「改快照坐标」那两族用例用（跨租户、缺 `version_id`）。
    """
    handler = build_parse_handler(
        client=storage,
        bucket=bucket,
        limits=limits,
        on_drift=None if drift is None else drift.append,
    )
    handler(session, job_for(seeded, **job_overrides))


def parse_handler(storage: _StubStorage) -> dict[JobKind, JobHandler]:
    """runner 用例的 `handlers` 参数：注册点在 P6 入口里就是这么拼的（步 K 之前只有这一处）。"""
    return {JobKind.PARSE: build_parse_handler(client=storage, bucket=BUCKET, limits=LIMITS)}


def job_row(session: Session, job_id: int) -> tuple[str, int, Any]:
    """读回 `(status, attempts, run_after)`。

    `status` 走 `cast`：枚举列的结果处理器在**值落在成员外**时抛裸 `LookupError`，而这里想断的
    正是「写成了哪一档」。同 `test_workers_handlers.py` 的那一处读法。
    """
    row = session.execute(
        select(cast(IngestJob.status, String()), IngestJob.attempts, IngestJob.run_after).where(
            IngestJob.id == job_id
        )
    ).one()
    return str(row[0]), int(row[1]), row[2]


def expected_ir(raw: bytes = RAW) -> tuple[Any, Any]:
    """独立算一遍「这一版该解析成什么」：`(ParsedDocument, IrDigest)`。

    测试重跑 `parse_document` + `digest_document` 而不是从 handler 的产物里取——被测的是「七列
    写没写对」，期望值必须来自另一条通路，否则实现怎么改用例都跟着绿。
    """
    document = parse_document(raw, file_name=FILE_NAME, mime_type=MIME_TYPE, limits=LIMITS)
    return document, digest_document(document)


def stored(session: Session, version_id: int) -> dict[str, Any]:
    """读回七列 + 状态 + 三个「不该被碰」的列。逐列取数，不加载实体（规矩 11）。"""
    names = ("status", *_OTHER_COLUMNS, *IR_COLUMNS)
    columns: list[Any] = [
        cast(DocumentVersion.status, String()),
        *(getattr(DocumentVersion, name) for name in names[1:]),
    ]
    row = session.execute(select(*columns).where(DocumentVersion.id == version_id)).one()
    return dict(zip(names, row, strict=True))


def status_of(session: Session, version_id: int) -> str:
    """脏值也读得出来的那一读：`cast` 之后不套 Enum 结果处理器。"""
    return str(
        session.execute(
            select(cast(DocumentVersion.status, String())).where(DocumentVersion.id == version_id)
        ).scalar_one()
    )


def force_status(session: Session, version_id: int, value: str) -> None:
    """把状态列写成任意串（含枚举外的脏值）。

    绕开 ORM 才写得进去：`enum_column` 在绑定期就拒非法值。脏值的**来源**不需要假设——
    `indexing/chunks.py:_require_readable_enums` 记过两条真路径（SQLite 侧不生成 CHECK；
    枚举成员改名后回滚部署，旧行就落在成员外）。
    """
    session.execute(
        text("UPDATE document_version SET status = :v WHERE id = :i"),
        {"v": value, "i": version_id},
    )
    session.flush()


def set_document_field(session: Session, document_id: int, name: str, value: Any) -> None:
    session.execute(update(Document).where(Document.id == document_id).values(**{name: value}))
    session.flush()


@contextmanager
def traced(session: Session) -> Iterator[list[tuple[str, Any]]]:
    """录下 engine 上的 `(语句, 绑定参数)`。退出时摘掉监听器：不留全局 hook。"""
    captured: list[tuple[str, Any]] = []
    bound = session.get_bind()

    def _before(
        _conn: Any,
        _cursor: Any,
        statement: str,
        parameters: Any,
        _context: Any,
        _executemany: Any,
    ) -> None:
        captured.append((statement, parameters))

    event.listen(bound, "before_cursor_execute", _before)
    try:
        yield captured
    finally:
        event.remove(bound, "before_cursor_execute", _before)


def version_update(captured: list[tuple[str, Any]]) -> tuple[str, Any]:
    """那条唯一的 `UPDATE document_version`。

    「恰好一条」是断言的一部分：拆成两条就把「七列同批落住」变成两个原子单位，中间失败会留下
    「有 key 没摘要」这类读不出来的行——而 `load_ir` 会把它报成「IR 数据坏了」。
    """
    hits = [
        item for item in captured if item[0].lstrip().upper().startswith("UPDATE DOCUMENT_VERSION")
    ]
    assert len(hits) == 1, f"期望恰有一条 version 更新，实得 {len(hits)}：{[h[0] for h in hits]}"
    return hits[0]


def assigned_columns(statement: str) -> set[str]:
    """SET 子句里被赋值的列名集合。"""
    head = statement.split(" WHERE ", 1)[0]
    _, _, assignments = head.partition(" SET ")
    return {piece.split("=", 1)[0].strip() for piece in assignments.split(",") if piece.strip()}


def flat_parameters(parameters: Any) -> list[Any]:
    """绑定参数拍平：编译出来的可能是嵌套元组，也可能是一个 dict。"""
    if isinstance(parameters, dict):
        return [item for value in parameters.values() for item in flat_parameters(value)]
    if isinstance(parameters, (list, tuple)):
        return [item for nested in parameters for item in flat_parameters(nested)]
    return [parameters]


@contextmanager
def moved_under_the_write(
    session: Session,
    version_id: int,
    *,
    status: str | None = None,
    ir_sha256: str | None = None,
) -> Iterator[None]:
    """在 IR 那条 UPDATE 落下之后、回读之前，把这一行改成别的样子。

    回读判定（规矩 12）的两条否决支要的是「写完再看一眼，库里已经不是刚写的那个」这个时序，而
    SQLite 的库级写锁让「第二条连接在 handler 跑期间提交」结构上跑不起来（取舍同
    `test_workers_claim.py`）。所以这里改的是**来源**而不是时机：注入走同一个连接、同一个事务，
    窗口的位置是真的；真 MySQL 上别的事务能否落进同一窗口，仍未验（progress.md 步 G 的未验清单）。

    改写列名取自一个白名单字典而不是调用方传入，避免把 SQL 拼接变成用例自己的责任。
    """
    candidates = {"status": status, "ir_sha256": ir_sha256}
    values = {name: value for name, value in candidates.items() if value is not None}
    if not values:
        raise AssertionError("moved_under_the_write 至少要有一个改写列")
    assignments = ", ".join(f"{name} = :{name}" for name in values)
    bound = session.get_bind()
    fired = False

    def _after(
        conn: Any, _cursor: Any, statement: str, _parameters: Any, _context: Any, _executemany: Any
    ) -> None:
        nonlocal fired
        if fired or not statement.lstrip().upper().startswith("UPDATE DOCUMENT_VERSION"):
            return
        fired = True  # 注入自己那条同形状语句，不能再触发一次
        conn.execute(
            text(f"UPDATE document_version SET {assignments} WHERE id = :__version_id"),
            {**values, "__version_id": version_id},
        )

    event.listen(bound, "after_cursor_execute", _after)
    try:
        yield
    finally:
        event.remove(bound, "after_cursor_execute", _after)


# ---------------------------------------------------------------------------
# 1. 落库形状
# ---------------------------------------------------------------------------


def test_the_seven_columns_land_together(session: Session) -> None:
    """七列写住了，且值来自**独立重算**的解析结果。"""
    storage = _StubStorage()
    seeded = seed(session, storage)
    document, digest = expected_ir()

    run_parse(session, storage, seeded)
    session.flush()

    row = stored(session, seeded.version_id)
    assert row["parser"] == document.parser
    assert row["parser_version"] == document.parser_version
    assert row["ir_bucket"] == BUCKET
    assert row["ir_object_key"] == build_ir_object_key(
        tenant_id=seeded.tenant_id,
        document_id=seeded.document_id,
        version_id=seeded.version_id,
    )
    assert row["ir_sha256"] == digest.sha256
    assert row["ir_size_bytes"] == digest.size_bytes
    assert row["content_sha256"] == digest.content_sha256


def test_the_recorded_digest_verifies_against_the_bucket(session: Session) -> None:
    """落库的四个坐标 + 摘要能在桶里验过：`load_ir` 原样读回同一份 IR。

    断的是 `load_ir(读到的那几列)` 而不是 handler 的返回——后者会跟着实现漂移。这条覆盖
    「字节写进去了但摘要记错」那一类：它当场不报错，要等到 CHUNK 那一跳才炸成「IR 缺失」，
    而那时已经查不出是谁写的。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)
    document, digest = expected_ir()

    run_parse(session, storage, seeded)
    session.flush()

    row = stored(session, seeded.version_id)
    location = IrLocation(
        bucket=str(row["ir_bucket"]),
        object_key=str(row["ir_object_key"]),
        sha256=str(row["ir_sha256"]),
        size_bytes=int(row["ir_size_bytes"]),
    )
    payload = storage.objects[(BUCKET, location.object_key)]
    assert hashlib.sha256(payload).hexdigest() == location.sha256
    assert len(payload) == location.size_bytes == digest.size_bytes
    assert load_ir(storage, location).nodes == document.nodes


def test_the_two_digests_are_not_interchangeable(session: Session) -> None:
    """`ir_sha256` 与 `content_sha256` 各归各的列。

    互换不会报错（两条都是 64 位十六进制，列宽相同），坏在**校验口径错位**：拿只含正文的那条
    去验字节，两份不同解析器产出的同正文就互通过，损坏与被替换一起被放过（`ir_store` 文件头
    第一条）。所以既断「两条不相等」也断「各就各位」。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)
    _, digest = expected_ir()
    assert digest.sha256 != digest.content_sha256

    run_parse(session, storage, seeded)
    session.flush()

    row = stored(session, seeded.version_id)
    assert row["ir_sha256"] != row["content_sha256"]
    assert row["ir_sha256"] == digest.sha256
    assert row["content_sha256"] == digest.content_sha256


def test_the_state_and_time_columns_are_untouched(session: Session) -> None:
    """PARSE 不推状态，也不写时间：入口是自环 PARSING→PARSING，出口集里只有 PARSING。

    这条是本步定案的可执行版本（`docs/progress/p6-round2.md` 步表的 G 行）。「解析完了」的证据是
    `ir_object_key` 非空，不是多一档 `PARSED`。`indexed_at` 若被写住，后台会把一篇刚解析完的
    文档读成「已索引」；`failure_reason` 属结算侧（`StatusWriter.SETTLE`），handler 里写它
    会被那次 `rollback()` 一起丢掉。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)

    run_parse(session, storage, seeded)
    session.flush()

    row = stored(session, seeded.version_id)
    assert row["status"] == VersionStatus.PARSING.value
    assert row["chunk_count"] == 0
    assert row["indexed_at"] is None
    assert row["failure_reason"] is None


def test_the_update_writes_exactly_the_seven_columns(session: Session) -> None:
    """SET 子句的形状：恰是那七列（外加 ORM 自动带的 `updated_at`）。

    状态、分块数、`indexed_at`、`failure_reason` 一个都不许在里面——「写对了值但顺手推了状态」
    在这一跳是错的，而只有把列名本身当断言才挡得住。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)

    with traced(session) as captured:
        run_parse(session, storage, seeded)

    statement, _ = version_update(captured)
    assigned = assigned_columns(statement)
    assert assigned == set(IR_COLUMNS) | _AUTO_SET
    assert not assigned & set(NOT_PARSES)


def test_the_update_predicate_carries_the_entry_states_and_the_tenant(
    session: Session,
) -> None:
    """WHERE 带 tenant_id 与入口集谓词（规矩 12 + 14 在这一跳的落点）。

    谓词的**取值**取自 `entry_states(StatusWriter.PARSE)`，不抄字面集合——判据只住 `states.py`，
    抄一份就会在表改时悄悄错。这条断语句形状：SQLite 给不出「另一连接正在推进同一行」的时序
    （模块 docstring），而「摘掉 status 谓词」这个变异必须在这里红。不挡的后果是把 CHUNK 已经
    推走的档位写回 PARSING，形状是「文档倒回上一跳」，零报错。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)
    accepted = sorted(item.value for item in entry_states(StatusWriter.PARSE))

    with traced(session) as captured:
        run_parse(session, storage, seeded)

    statement, parameters = version_update(captured)
    where = statement.split(" WHERE ", 1)[1]
    # 不断字面的 `status IN`：谓词写成 `CAST(status AS VARCHAR) IN (...)`（规矩 11 那一族），
    # 两边渲染差一个括号。要断的是「WHERE 里既按状态筛、又按租户筛」，摘掉任一条都红。
    assert "status" in where
    assert " IN (" in where
    assert "tenant_id" in where
    assert accepted
    assert all(value in flat_parameters(parameters) for value in accepted)
    assert seeded.tenant_id in flat_parameters(parameters)


def test_a_status_move_under_the_write_is_not_reported_as_success(session: Session) -> None:
    """落库后回读发现状态已被推走 → 409 `status_advanced`，不把这一步当成就。

    少这一支的后果：runner 照样 commit + `succeed`，job 记「解析完成」，而版本已经在 INDEXING
    路上——下一跳读到的 IR 列是这一次写进去的，可它对应的档位已经不是你判过能写的那个。
    `reason` 与入口判定的 `unrecognized_status` 分列（规矩 10）：一个说「这跳不该开始」，一个说
    「开始时该、落下时不该」，混成一个码就看不出该修的是排队的还是并发推进的那一头。

    IR 对象此时**已经**在桶里了——顺序是先写桶再写列，这一条把它钉在断言里：否决的是「这跳算
    成功」，不是「字节已经发出去了」，重放会覆盖同一个 key（见 `test_a_replay_overwrites...`）。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)

    with (
        moved_under_the_write(session, seeded.version_id, status=VersionStatus.INDEXING.value),
        pytest.raises(AppError) as raised,
    ):
        run_parse(session, storage, seeded)

    assert raised.value.code == "state_conflict"
    assert raised.value.detail["reason"] == "status_advanced"
    assert raised.value.detail["current"] == VersionStatus.INDEXING.value
    assert storage.names().count("put_object") == 1


def test_a_fingerprint_takeover_under_the_write_is_not_reported_as_success(
    session: Session,
) -> None:
    """状态还在口内而 IR 指纹不是我们的 → 409 `ir_not_ours`。

    这一支挡的是「UPDATE 一条都没匹配上（或匹配上又被别处改写）」——只有 status 那一半的否决
    会漏掉它：租户谓词落空、有人绕过状态机直写 IR 列，都是这一形状。不判的后果是「库里记的
    `ir_sha256` 与桶里那个对象不符」被当成成功结算，`load_ir` 之后每一步都在验一个不存在的答案。
    `detail["recorded"]` 回显库里现在是谁，因为要答的问题是「谁写的」而不是「我写了没」。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)
    foreign = "0" * 64

    with (
        moved_under_the_write(session, seeded.version_id, ir_sha256=foreign),
        pytest.raises(AppError) as raised,
    ):
        run_parse(session, storage, seeded)

    assert raised.value.code == "state_conflict"
    assert raised.value.detail["reason"] == "ir_not_ours"
    assert raised.value.detail["recorded"] == foreign


def test_a_replay_overwrites_the_same_key_and_leaves_one_object(session: Session) -> None:
    """重放（租约超时后重跑）覆盖同一个对象，不留下「两个对象、库里只记得一个」。

    `build_ir_object_key` 是纯函数，所以第二遍落同一个 key，列值也不变。这条同时钉住「重放
    不先删旧对象」：删一次会让并发的另一半读到空。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)
    handler = build_parse_handler(client=storage, bucket=BUCKET, limits=LIMITS)

    handler(session, job_for(seeded))
    session.flush()
    after_first = stored(session, seeded.version_id)
    objects = dict(storage.objects)
    puts = storage.names().count("put_object")

    handler(session, job_for(seeded))
    session.flush()

    assert dict(storage.objects) == objects
    assert stored(session, seeded.version_id) == after_first
    assert storage.names().count("put_object") == puts + 1  # 覆盖写，不多一个对象
    assert not [name for name in storage.names() if "delete" in name]


def test_reparsing_changed_content_leaves_a_trace(session: Session) -> None:
    """上一版 IR 在列里、这次不一样 → 一条痕，说清「旧向量还能不能复用」。

    不静默的理由：`content_sha256` 一变就意味着已算好的向量全部作废（那条口径写在
    `ir_store` 文件头），运维要知道这件事发生了。回显的是解析器标识与一个布尔，不是两条摘要
    ——`on_drift` 的去向通常是日志，64 位指纹对读日志的人没有信息量。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)
    session.execute(
        update(DocumentVersion)
        .where(DocumentVersion.id == seeded.version_id)
        .values(ir_sha256="a" * 64, content_sha256="b" * 64, parser="旧版", parser_version="0")
    )
    session.flush()
    drift: list[Any] = []

    run_parse(session, storage, seeded, drift=drift)

    document, _ = expected_ir()
    assert len(drift) == 1
    record = drift[0]
    assert REPARSE_HINT in str(record["reason"])
    assert set(record) == {
        "job_id",
        "version_id",
        "reason",
        "previous_parser",
        "previous_parser_version",
        "parser",
        "parser_version",
        "vectors_reusable",
    }
    assert record["previous_parser"] == "旧版"
    assert record["previous_parser_version"] == "0"
    assert record["parser"] == document.parser
    assert record["parser_version"] == document.parser_version
    assert record["vectors_reusable"] is False


def test_reparsing_same_content_reports_vectors_reusable(session: Session) -> None:
    """只换了解析器而正文没变 → `vectors_reusable=True`。

    这是「重解析」里最常见的一档（解析规则改了、正文没改）。它的处置与上一族相反：旧向量还能
    用，不必重嵌。两个值分不开，这条链上的痕就退回「只知道发生过一次重放」。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)
    _, digest = expected_ir()
    session.execute(
        update(DocumentVersion)
        .where(DocumentVersion.id == seeded.version_id)
        .values(ir_sha256="a" * 64, content_sha256=digest.content_sha256, parser_version="0")
    )
    session.flush()
    drift: list[Any] = []

    run_parse(session, storage, seeded, drift=drift)

    assert len(drift) == 1
    assert REPARSE_HINT in str(drift[0]["reason"])
    assert drift[0]["vectors_reusable"] is True


def test_the_first_parse_leaves_no_reparse_trace(session: Session) -> None:
    """列里原本就空（首次解析）不发重解析痕：否则每一篇新文档都自带一条噪声。"""
    storage = _StubStorage()
    seeded = seed(session, storage)
    drift: list[Any] = []

    run_parse(session, storage, seeded, drift=drift)

    assert drift == []


def test_parse_warnings_are_not_silent(session: Session) -> None:
    """解析成功但带告警 → 留一条痕。

    告警随 IR 落库是事实，可后台不会去解一坨 JSON；而「这份正文不是按 UTF-8 解出来的」直接
    决定后面的乱码往哪查。输入是 gb18030 的纯文本，`parsing` 对它报 `fallback_encoding`。
    """
    storage = _StubStorage()
    raw = "差旅报销需发票。\n".encode("gb18030")
    seeded = seed(session, storage, raw=raw, file_name="旧扫描件.txt", mime_type="text/plain")
    drift: list[Any] = []

    run_parse(session, storage, seeded, drift=drift)

    assert len(drift) == 1
    record = drift[0]
    assert WARNING_HINT in str(record["reason"])
    assert set(record) == {"job_id", "version_id", "reason", "warning_codes"}
    assert record["warning_codes"] == ("fallback_encoding",)


# ---------------------------------------------------------------------------
# 2. 入口判定与坐标
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "status", [VersionStatus.READY, VersionStatus.INDEXING, VersionStatus.STALE]
)
def test_a_version_beyond_this_hop_is_refused_without_reading_bytes(
    session: Session, status: VersionStatus
) -> None:
    """入口集外的档位 → 409，且一次存储调用都不发。

    判档排在 `load_raw` 之前是刻意的：READY 的文档被误排一次 PARSE，先下载再说，成本是一趟
    50 MiB 的读；先判再说，成本是一句 SELECT。
    """
    storage = _StubStorage()
    seeded = seed(session, storage, status=status)

    with pytest.raises(StateConflictError) as raised:
        run_parse(session, storage, seeded)

    assert raised.value.http_status == 409
    assert raised.value.code == "state_conflict"
    assert storage.names() == []


def test_pending_is_an_entry_state(session: Session) -> None:
    """PENDING 在入口集里（`eval_seed` 与手工导入的形状），这一跳跑得通且仍不推状态。"""
    storage = _StubStorage()
    seeded = seed(session, storage, status=VersionStatus.PENDING)

    run_parse(session, storage, seeded)
    session.flush()

    assert status_of(session, seeded.version_id) == VersionStatus.PENDING.value
    assert stored(session, seeded.version_id)["ir_object_key"] is not None


def test_a_failed_version_is_reparsed(session: Session) -> None:
    """FAILED 在入口集里（重传的旧行、被结算写成 FAILED 的那一档），解析要能重新接手。

    这一条与 PENDING 那条各挡一半：少了 FAILED 入口，一次失败之后的重放永久 409。
    """
    storage = _StubStorage()
    seeded = seed(session, storage, status=VersionStatus.FAILED)

    run_parse(session, storage, seeded)
    session.flush()

    assert stored(session, seeded.version_id)["ir_object_key"] is not None
    assert status_of(session, seeded.version_id) == VersionStatus.FAILED.value


def test_a_status_outside_the_enum_is_a_shaped_conflict(session: Session) -> None:
    """脏枚举值 → 409 且带 reason，**不是**裸 `LookupError`。

    整实体读会在行加载期炸（规矩 11），而 `core/errors.py` 只映射 `AppError`——worker 侧就剩下
    一条没有「数据坏了」这个形状的失败，运维看不出该修哪一行。窄读 + `cast` 把脏值读成串再判，
    `reason` 与 `intake._require_writable_kb` 的 `unrecognized_status` 同名单（同一个动作）。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)
    force_status(session, seeded.version_id, "bogus")

    with pytest.raises(AppError) as raised:
        run_parse(session, storage, seeded)

    assert not isinstance(raised.value, LookupError)
    assert raised.value.code == "state_conflict"
    assert raised.value.detail["reason"] == "unrecognized_status"
    assert storage.names() == []


def test_the_document_row_is_read_column_by_column(session: Session) -> None:
    """`document.status / acl_level` 是枚举外的脏值也要能解析：这一跳从不加载那两个实体。

    与上一条同族而**分开放**：那条炸在 version 行，这条炸在 document 行——它上面有三个
    `enum_column`（status / acl_level / source），而这里只要四列坐标加文件名。
    「只是取个 object_key 而已」正是整实体读的入口。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)
    session.execute(
        text("UPDATE document SET status = :a, acl_level = :b WHERE id = :i"),
        {"a": "bogus", "b": "bogus", "i": seeded.document_id},
    )
    session.flush()

    run_parse(session, storage, seeded)
    session.flush()

    assert stored(session, seeded.version_id)["ir_object_key"] is not None


def test_a_missing_version_row_is_refused_before_any_storage_call(
    session: Session,
) -> None:
    """version 行不在本租户下 → 409，不发下载。"""
    storage = _StubStorage()
    seeded = seed(session, storage)
    session.execute(text("DELETE FROM document_version WHERE id = :i"), {"i": seeded.version_id})
    session.flush()

    with pytest.raises(JobStateError):
        run_parse(session, storage, seeded)

    assert storage.names() == []


def test_a_document_row_that_is_gone_is_refused_before_any_storage_call(
    session: Session,
) -> None:
    """job 行记了一个不存在的 `document_id` → 409，不发下载。

    `_resolve_document` 有意信任快照里那一列（总是现读会让「版本归属与快照不符」变成永真式），
    代价是这一列可能指向没有的行——只能来自绕过 `enqueue` 的直写。它必须在取字节之前就红：否则
    拿到的是空 key，报出来是「对象不存在」，看的人要顺两层才知道坏的是 job 行本身。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)
    absent = seeded.document_id + 1000

    with pytest.raises(JobStateError) as raised:
        run_parse(session, storage, seeded, document_id=absent)

    assert raised.value.detail["document_id"] == absent
    assert storage.names() == []
    assert stored(session, seeded.version_id)["ir_object_key"] is None


@pytest.mark.parametrize("column", ["object_key", "file_sha256", "size_bytes", "file_name"])
def test_a_document_without_coordinates_is_refused(session: Session, column: str) -> None:
    """位置列缺任何一个 → 409，且不落半份 IR。

    四列缺一不可解析：没有 key 不知道读哪个对象，没有摘要验不了字节，没有大小连「读回来短了
    一截」都判不出来（`load_raw` 的顺序是长度→摘要），没有文件名就没有扩展名这一路证据。
    `mime_type` 不在名单里——它只是第三路旁证，见 `test_a_missing_declared_mime_type_still_parses`。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)
    set_document_field(session, seeded.document_id, column, None)

    with pytest.raises(JobStateError) as raised:
        run_parse(session, storage, seeded)

    assert raised.value.detail["field"] == column
    assert storage.names() == []
    assert stored(session, seeded.version_id)["ir_object_key"] is None


@pytest.mark.parametrize("column", ["object_key", "file_sha256", "file_name"])
@pytest.mark.parametrize("blank", ["", "   "])
def test_a_blank_coordinate_counts_as_missing(session: Session, column: str, blank: str) -> None:
    """空串与纯空白算缺，与 NULL 同一条 409。

    只判 `is None` 挡不住这一形状：`object_key=""` 是写得进库的（上面那条用例走的是同一条
    `UPDATE`，只换了值），走到桶侧报出来是「对象不存在」——看的人以为原件被删了，实际是坐标从来没
    落住。纯空白是同一条判据的另一副面孔：它既不是可用 key，也不是「没填」。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)
    set_document_field(session, seeded.document_id, column, blank)

    with pytest.raises(JobStateError) as raised:
        run_parse(session, storage, seeded)

    assert raised.value.detail["field"] == column
    assert storage.names() == []
    assert stored(session, seeded.version_id)["ir_object_key"] is None


def test_a_missing_declared_mime_type_still_parses(session: Session) -> None:
    """`mime_type` 为空不拦：扩展名 + magic 两路证据已经够定性。

    一并拦下会让「历史行没填这列」变成再也解析不动，而那一列的来历（受理时写探测结论）本身
    还在演进。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)
    set_document_field(session, seeded.document_id, "mime_type", None)

    run_parse(session, storage, seeded)
    session.flush()

    assert stored(session, seeded.version_id)["ir_object_key"] is not None


def test_a_cross_tenant_document_is_refused(session: Session) -> None:
    """本租户下查不到那篇文档 → 409。谓词带 tenant，所以别租的同 id 文档不会被读走。"""
    storage = _StubStorage()
    seeded = seed(session, storage)
    other = f.make_tenant(session, slug="other")

    with pytest.raises(JobStateError):
        run_parse(session, storage, seeded, tenant_id=other.id)

    assert storage.names() == []


def test_a_missing_version_id_names_the_field(session: Session) -> None:
    """`version_id` 缺 → 409 且 detail 点名是哪个字段。

    不是重复 `_require_id` 的单测：PARSE 是第一个「没有 version 就无处可写」的 kind，报不出
    字段名就只剩一句「不是正整数」，指不回是哪一列。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)

    with pytest.raises(JobStateError) as raised:
        run_parse(session, storage, seeded, version_id=None)

    assert raised.value.detail["field"] == "version_id"
    assert storage.names() == []


def test_the_object_key_is_scoped_by_tenant_document_and_version(session: Session) -> None:
    """键的三段 id 全取自库与快照，不含文件名。

    少了 tenant 段，别租的同 id 文档会抢同一个对象，且**不报错**——只是一篇文档的 IR 变成了
    另一篇的。
    """
    storage = _StubStorage()
    seeded = seed(session, storage, file_name="../../etc/passwd.md")

    run_parse(session, storage, seeded)
    session.flush()

    key = str(stored(session, seeded.version_id)["ir_object_key"])
    assert key == f"ir/{seeded.tenant_id}/{seeded.document_id}/{seeded.version_id}/ir.json"
    assert (BUCKET, key) in storage.objects
    assert len(storage.objects) == 2  # 原件 + IR，没有第三个
    assert ".." not in key


def test_the_bucket_name_comes_from_the_registrant(session: Session) -> None:
    """读原件与写 IR 共用**同一个注入来的桶名**，不取自常量。

    `document` 侧没有 bucket 列（只有 `object_key`），所以「同桶」这件事完全由注册点决定；
    配一条反向用例（`test_a_renamed_bucket_leaves_the_old_raw_unreadable`）说明这条假设的代价。
    """
    storage = _StubStorage()
    seeded = seed(session, storage, bucket="other-bucket")

    run_parse(session, storage, seeded, bucket="other-bucket")
    session.flush()

    assert stored(session, seeded.version_id)["ir_bucket"] == "other-bucket"
    assert {name for (name, _) in storage.objects} == {"other-bucket"}
    assert len(storage.objects) == 2  # 种进去的原件 + 这一跳写出的 IR


def test_a_renamed_bucket_leaves_the_old_raw_unreadable(session: Session) -> None:
    """换个桶名就跑不动历史文档：报的是「对象缺失」，不是解析出一份空 IR。

    这一条把上面那条的代价写出来——桶改名后旧对象**寻不了址**（`document` 没有 bucket 列可回填）。
    真 RustFS 上的实际影响面记进 `docs/progress/p6-round2.md` 的未验清单，别在这里当已验。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)

    with pytest.raises(RawIntegrityError):
        run_parse(session, storage, seeded, bucket="other-bucket")

    assert "put_object" not in storage.names()


# ---------------------------------------------------------------------------
# 3. 失败分类与串接
# ---------------------------------------------------------------------------


def test_an_unrecognisable_file_propagates_and_writes_nothing(session: Session) -> None:
    """格式不认识 → 错误穿出 handler，七列一个不写、桶里多不出对象。

    留半行（有 key 没摘要，或反过来）会让 `load_ir` 报「IR 缺失」，把「这文件本来就不该进库」
    伪装成「数据坏了」。
    """
    storage = _StubStorage()
    seeded = seed(session, storage, raw=UNKNOWN_BYTES, file_name="setup.exe", mime_type=None)
    objects = dict(storage.objects)

    with pytest.raises(UnsupportedFormatError) as raised:
        run_parse(session, storage, seeded)

    assert raised.value.is_permanent is True
    assert dict(storage.objects) == objects
    row = stored(session, seeded.version_id)
    assert all(row[name] is None for name in IR_COLUMNS)


def test_a_byte_limit_from_the_registrant_is_enforced(session: Session) -> None:
    """上限由调用方注入：给一份 `max_bytes=1`，正常文件就该被拒，且没落任何对象。

    如果 handler 内部自己 `ParseLimits()`，这条会绿得毫无意义，所以配一条反向用例
    （`test_a_default_limit_still_accepts_the_same_file`）。给默认值等于静默放宽配置上限。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)

    with pytest.raises(ParseTooLargeError):
        run_parse(session, storage, seeded, limits=ParseLimits(max_bytes=1))

    assert storage.names() == ["get_object"]


def test_a_default_limit_still_accepts_the_same_file(session: Session) -> None:
    """同一份字节在默认上限下能过：上一条红不是因为文件坏了。"""
    storage = _StubStorage()
    seeded = seed(session, storage)

    run_parse(session, storage, seeded)

    assert "put_object" in storage.names()


def test_a_digest_mismatch_stays_retryable(session: Session) -> None:
    """桶里的字节与 `file_sha256` 不符 → `RawIntegrityError`，**不带**永久标记。

    判据住在 `core/errors.py:PermanentFailureError` 的 docstring，这里是它在 PARSE 上的落点：
    摘要不符可能是对象被覆盖或桶被清，重传能修好；判死会把一次上传事故变成一个工单。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)
    set_document_field(session, seeded.document_id, "file_sha256", "c" * 64)

    with pytest.raises(RawIntegrityError) as raised:
        run_parse(session, storage, seeded)

    assert raised.value.is_permanent is False
    assert "put_object" not in storage.names()


def test_a_storage_outage_surfaces_as_an_upstream_error(session: Session) -> None:
    """传输失败透传 `UpstreamError`（502，可重试），不被折成「数据坏了」。

    分错的代价是排查方向：502 让人去看 RustFS，409 让人去修那一行。
    """
    storage = _StubStorage(fetch_error=_s3_error("InternalError"))
    seeded = seed(session, storage)

    with pytest.raises(UpstreamError):
        run_parse(session, storage, seeded)

    assert storage.names() == ["get_object"]


def test_the_runner_rejects_a_broken_upload_in_one_round(engine: Engine) -> None:
    """步 F 那条通道接到链路第一段上：永久失败一轮就落 `rejected`，不烧 `max_attempts`。

    与 `test_workers_handlers.py` 那两条的区别在**来源**：那里的 409 是手摆的坏 job，这里的
    `rejected` 由 `parsing` 真实抛出。判死通道只在有真内容错误时才被走通，那条通道本身在这
    之前只有单元测试。
    """
    storage = _StubStorage()
    with Session(engine) as active:
        seeded = seed(active, storage, raw=UNKNOWN_BYTES, file_name="setup.exe", mime_type=None)
        job = enqueue(
            active,
            tenant_id=seeded.tenant_id,
            kind=JobKind.PARSE,
            document_id=seeded.document_id,
            version_id=seeded.version_id,
        )
        job_id = job.id
        active.commit()

        run_once(active, worker_id=WORKER, now=T0, handlers=parse_handler(storage))

        status, attempts, run_after = job_row(active, job_id)
        ir_key = active.execute(
            select(DocumentVersion.ir_object_key).where(DocumentVersion.id == seeded.version_id)
        ).scalar_one()

    assert status == JobStatus.REJECTED.value
    assert attempts == 1
    assert run_after is None
    assert ir_key is None
    assert "put_object" not in storage.names()


def test_the_runner_retries_a_transport_failure(engine: Engine) -> None:
    """同一处串接的另一半：不带永久标记的失败退回 pending 并写 `run_after`。

    两条一起看才有意义——同一个 runner、同一个 handler，只因错误的 `is_permanent` 不同就分岔。
    分错方向的代价不对称：把可重试判死要人工重排，把该死判可重试是白烧三倍上游调用。
    """
    storage = _StubStorage(fetch_error=_s3_error("InternalError"))
    with Session(engine) as active:
        seeded = seed(active, storage)
        job = enqueue(
            active,
            tenant_id=seeded.tenant_id,
            kind=JobKind.PARSE,
            document_id=seeded.document_id,
            version_id=seeded.version_id,
        )
        job_id = job.id
        active.commit()

        run_once(active, worker_id=WORKER, now=T0, handlers=parse_handler(storage))

        status, attempts, run_after = job_row(active, job_id)

    assert status == JobStatus.PENDING.value
    assert attempts == 1
    assert run_after is not None


def test_a_successful_run_lands_columns_and_settlement_together(engine: Engine) -> None:
    """业务写入与结算落在同一次提交里：第二条连接同时看得见 IR 列与 succeeded。

    断的是**可见性**而不是竞态——SQLite 上有时序型并发做不到（模块 docstring）。这条防的是
    「handler 自己 commit 一次」：功能上照样落住，但同批别的 job 尚未结算的写入会被它一起带走。
    """
    storage = _StubStorage()
    with Session(engine) as active:
        seeded = seed(active, storage)
        job = enqueue(
            active,
            tenant_id=seeded.tenant_id,
            kind=JobKind.PARSE,
            document_id=seeded.document_id,
            version_id=seeded.version_id,
        )
        job_id = job.id
        active.commit()

        run_once(active, worker_id=WORKER, now=T0, handlers=parse_handler(storage))

    with Session(engine) as other:
        status, _, run_after = job_row(other, job_id)
        assert status == JobStatus.SUCCEEDED.value
        assert run_after is None
        assert stored(other, seeded.version_id)["ir_object_key"] is not None
        assert status_of(other, seeded.version_id) == VersionStatus.PARSING.value


# ---------------------------------------------------------------------------
# 4. 排下一跳（CHUNK）
# ---------------------------------------------------------------------------


def queued_chunk_jobs(session: Session, tenant_id: int) -> list[dict[str, Any]]:
    """本租户下 CHUNK 那几条 job 的账目列。逐列取数，同一族理由（规矩 11）。"""
    rows = session.execute(
        select(
            IngestJob.id,
            IngestJob.kind,
            IngestJob.document_id,
            IngestJob.version_id,
            IngestJob.dedupe_key,
            IngestJob.payload,
            IngestJob.status,
            IngestJob.request_id,
        ).where(IngestJob.tenant_id == tenant_id, IngestJob.kind == JobKind.CHUNK.value)
    ).all()
    names = (
        "id",
        "kind",
        "document_id",
        "version_id",
        "dedupe_key",
        "payload",
        "status",
        "request_id",
    )
    return [dict(zip(names, row, strict=True)) for row in rows]


def test_the_queued_chunk_job_inherits_the_upstream_request(session: Session) -> None:
    """排下一跳时带上 `job.request_id`（0010 起的贯通），**不新造也不留空**。

    断的是继承而不是「非空」：把那一行改成 `request_id=None` 本条红，改成
    `uuid4().hex` 也红——后一种在库里最坏，因为它让「按 id 找回整条链」只找回一跳，
    而链的其余部分仍挂着受理那次的 id，读起来像「这一跳属于另一次请求」。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)

    run_parse(session, storage, seeded)

    assert queued_chunk_jobs(session, seeded.tenant_id)[0]["request_id"] == REQUEST


def test_a_upstream_without_request_leaves_the_downstream_null(session: Session) -> None:
    """上游是 None（0010 之前的历史行、或没有请求上下文的通路）⇒ 下游也是 None 而不是补一枚。

    与上一合起来才是完整判据：单看任何一条，「恒 None」与「恒透传」、「兜底生成」与「继承」
    都分不开。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)

    run_parse(session, storage, seeded, request_id=None)

    assert queued_chunk_jobs(session, seeded.tenant_id)[0]["request_id"] is None


def test_a_parsed_version_queues_the_chunk_hop(session: Session) -> None:
    """解析落成 ⇒ 同事务排一条 CHUNK。这是导入链上**第一个**排下一跳的 hop。

    步 K 之前 PARSE 是四份 handler 里唯一「干完活不排下游」的，于是注册它反而更危险：
    作业被领走、IR 落进桶里、job 判 `succeeded`，而版本永远停在 `parsing` 等一条从来没存在的
    CHUNK。MySQL 与桶两侧都留不下报错，`## UNCLAIMED JOB KINDS` 也不报它——那格已经注册了。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)

    run_parse(session, storage, seeded)

    queued = queued_chunk_jobs(session, seeded.tenant_id)
    assert len(queued) == 1
    assert queued[0]["kind"] == JobKind.CHUNK.value
    assert (queued[0]["document_id"], queued[0]["version_id"]) == (
        seeded.document_id,
        seeded.version_id,
    )
    assert str(queued[0]["status"]) == JobStatus.PENDING.value


def test_the_queued_chunk_job_carries_no_snapshot(session: Session) -> None:
    """payload 是空的。`EXPECTED_CHUNKS_KEY` 是 EMBED 的账，排 CHUNK 时那个数还不存在。

    「顺手带个计数」在这里没有生产者：块数由 CHUNK 自己切出来才知道。带上一个猜的数会让
    EMBED 的快照对账（`hop_embed._report_drift`）多一条没有来源的支路，而那条支路的判定
    与 CHUNK 排 EMBED 时写的那个数撞在同一个键名上（规矩 10：码与键不许互相顶替）。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)

    run_parse(session, storage, seeded)

    assert queued_chunk_jobs(session, seeded.tenant_id)[0]["payload"] == {}


def test_the_chunk_hop_is_queued_after_the_ir_columns_land(session: Session) -> None:
    """次序：先落 IR 七列，再排 CHUNK。

    两条都在同一个 unit of work 里，提交后终态相同——但抛出那一刻不同：排点挪到 UPDATE 之前，
    「回读判定否决 ⇒ 一条 job 都不排」这句就不成立了（否决时 INSERT 已经发出去）。
    与步 H 那发全绿存活的变异同一族，所以次序由语句顺序钉，不由终态钉。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)

    with traced(session) as captured:
        run_parse(session, storage, seeded)

    statements = [item[0].lstrip().upper() for item in captured]
    update_at = next(
        i for i, stmt in enumerate(statements) if stmt.startswith("UPDATE DOCUMENT_VERSION")
    )
    insert_at = next(
        i for i, stmt in enumerate(statements) if stmt.startswith("INSERT INTO INGEST_JOB")
    )
    assert insert_at > update_at, f"排点落在写列之前：{[s.split()[0] for s in statements]}"


@pytest.mark.parametrize("column", ["status", "ir_sha256"])
def test_a_refused_write_back_queues_no_chunk_job(session: Session, column: str) -> None:
    """回读否决（`status_advanced` / `ir_not_ours`）⇒ 一条 CHUNK 都不排。

    两条否决支各来一次：合并成一条断言会让「只在一支上漏了排点」绿过去，而那正是
    「排点写在 try 的某一半里」的形状。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)
    override = (
        {"status": VersionStatus.INDEXING.value} if column == "status" else {"ir_sha256": "0" * 64}
    )

    with moved_under_the_write(session, seeded.version_id, **override), pytest.raises(AppError):
        run_parse(session, storage, seeded)

    assert queued_chunk_jobs(session, seeded.tenant_id) == []


def test_a_permanent_parse_failure_queues_nothing(session: Session) -> None:
    """判死的那一条链：格式认不出来 ⇒ 抛永久错误，CHUNK 一条都不排。

    PARSE 是四跳里永久码最多的一个（解析族六条）。runner 会把它结算成 `rejected`，
    所以 handler 侧漏掉抛出前的排点不会在终态上留痕迹——只有「抛出那一刻队列是空的」能挡住。

    坐标照 `test_an_unrecognisable_file_propagates_and_writes_nothing` 给：三路证据（扩展名 /
    magic / 声明的 MIME）要一起不成立才落到 `UnsupportedFormatError`——只换字节、留 `.md` 文件名的话
    会先撞上解码那一档（错误类不同，见 `_read_raw_slot` 那句「三路证据」）。
    """
    storage = _StubStorage()
    seeded = seed(session, storage, raw=UNKNOWN_BYTES, file_name="setup.exe", mime_type=None)

    with pytest.raises(UnsupportedFormatError):
        run_parse(session, storage, seeded)

    assert queued_chunk_jobs(session, seeded.tenant_id) == []
    assert stored(session, seeded.version_id)["ir_object_key"] is None


@pytest.mark.parametrize("attempts", [1, 2, 3])
def test_the_chunk_key_follows_the_attempt_count(session: Session, attempts: int) -> None:
    """幂等键的轮次段取**领取后的** `job.attempts`。

    写死第一轮会让「第 2 轮重解析排出的 CHUNK」撞上第一轮那条已经终态的行，`enqueue` 回读
    直接返回——表现是「IR 重刷了、块没重切」且零报错。同 `hop_chunk._queue_embed` 一条口径。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)

    run_parse(session, storage, seeded, attempts=attempts)

    expected = hop_dedupe_key(JobKind.CHUNK, seeded.version_id, attempts)
    assert [item["dedupe_key"] for item in queued_chunk_jobs(session, seeded.tenant_id)] == [
        expected
    ]
