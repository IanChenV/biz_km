"""CHUNK handler（步 H）：IR 对象 → 分块计划 → `chunk` 表 → 推 INDEXING + 同事务排 EMBED。

这一跳是导入链上第一个**既读对象存储又写业务表**的 handler，也是第一个**排下一跳**的——
链路下半截的形状（谁写哪一列、下一跳带什么坐标）在这里第一次落成可执行的东西。用例分六族，
每族钉一个「接错了也不会红」的形状：

1. **落库形状**：块的列取自注入的 `ChunkConfig` 与注入的模型名（不是内部默认），`is_active`
   为 False，`chunk_count` 由 `write_chunks` 回填，而状态那一档**只推 INDEXING 一个字节**——
   `indexed_at` 归 EMBED 的结算，`is_active`（版本级）归 INDEX 激活。列名本身是断言的一部分。
2. **排下一跳**：EMBED 与业务写入同事务、幂等键的 attempt 段取自**领取快照**、payload 里的
   `expected_chunks` 用的是 `handlers.py` 那个共享键名（消费者是 `hop_embed._report_drift`）。
3. **入口判定与坐标**：档位不在 `TRANSITIONS[CHUNK]` 的入口集里就 409 且**一次存储调用都不发**；
   脏枚举值报成 409 而不是裸 `LookupError`；IR 四列缺一即 409；跨租户 / 缺 `version_id` 各有归属。
4. **坏 IR 与判死**：桶里字节被换过 → `IrIntegrityError`，**不带**永久标记（重传能修好）；
   切不出任何块 → `chunk_nothing_to_index`，**带**永久标记且什么都不写。两条一起走 `run_once`，
   钉的是同一条判死通道在这半截链上也接得上。
5. **回读否决**：状态 UPDATE 之后被人推走 → `status_not_written`；那一行整个没了 →
   `version_missing`。两支不互顶（规矩 10），且两支都同时断「抛出时 EMBED 还没排」——这一条钉的是
   handler 内部那两行的先后，是全份用例里唯一能看见它的地方（提交后的终态两种排法相同）。
6. **留痕与串接**：重切（有行被复用或被删）与分块 note 各发一族痕，不静默也不改结果；
   最后一族用真 PARSE handler 跑出 IR 列再跑 CHUNK，钉住两跳之间那四列的契约。

**并发那一维不靠时序证**，与 `tests/test_workers_parse.py` 同一取舍（SQLite 的库级写锁让
「handler 正在跑时另一连接提交」结构上跑不起来）。所以「UPDATE 带 status 谓词」断的是**语句
形状**，而两条否决支用 `moved_under_the_write` 在 UPDATE 与回读之间注入——窗口是真的，来源不是。
同一事务内的先后不在这条排除之列：那不需要并发就能观察（第 5 族末条断的就是它）。

`is_active=False` 是本步的一个裁决，不是遗漏：块落住不等于可检索，可见性由 EMBED 结算那一刻整版
翻（`vectorize.py` 口径 6）。它的代价（一次 CHUNK 重放会把已放行的行收回不可见）写在
`hop_chunk.py` 的 docstring 里，并由 `test_a_replay_after_settlement_requeues_the_next_hop` 钉住
「收回之后一定重新排了 EMBED」这半条自愈路径。

未验（写进 `docs/progress/p6-round2-readings.md` 的「步 H 的读数」，别在这里当已验）：
真 MySQL 8.4 上状态谓词实际挡住哪几档、
`FOR UPDATE` 缺失时两个 worker 并跑同一版本的真实交错（SQLite 的库级锁给不出）、
`ir_size_bytes` 与实际对象长度在真 RustFS 上的一致（重放覆盖写会改大小吗——不会，但没验过）。
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

import pytest
from sqlalchemy import String, cast, create_engine, event, select, text, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

import factories as f
import kb.workers.hop_chunk as hop_chunk
from kb.core.errors import AppError
from kb.db.base import Base
from kb.db.models import Chunk, Document, DocumentVersion, IngestJob, Tenant
from kb.db.models.enums import JobKind, JobStatus, VersionStatus
from kb.services.chunking import (
    CHUNK_TEXT_MAX_STORE_BYTES,
    ChunkConfig,
    ChunkPlan,
    chunk_document,
)
from kb.services.ingest.keys import hop_dedupe_key
from kb.services.ingest.states import StateConflictError, StatusWriter, entry_states
from kb.services.parsing import ParseLimits, digest_document, parse_document
from kb.services.storage import IrIntegrityError, store_ir, store_raw
from kb.workers import ClaimedJob, JobHandler, JobStateError, enqueue, run_once
from kb.workers.handlers import EXPECTED_CHUNKS_KEY
from kb.workers.hop_chunk import build_chunk_handler
from kb.workers.hop_parse import build_parse_handler
from storage_fakes import BUCKET, _StubStorage

#: 领取时刻：naive UTC，与 `test_workers_parse.py` 同一基准
T0 = datetime(2026, 5, 1, 9, 0, 0)
WORKER = "worker-chunk"
#: 领取快照带的请求 id（0010 起的列）；给非空值是让「下游继承上游」在断言里有可读的期望值，
#: 理由逐字同 `tests/test_workers_parse.py` 那枚
REQUEST = "req-chunk-seed"
#: 注入的模型名。**刻意与 `factories.make_chunk` 的默认值不同**——两者相同会让「handler 内部
#: 自己填了一个模型名」这个变异照样绿。列 NOT NULL 且无默认（`target.py` 的口径），必须显式给
MODEL = "bge-m3-injected"

RAW_TEXT = (
    "# 报销制度\n\n"
    "差旅报销需提供发票原件，发票抬头须为公司全称，复印件不予受理。"
    "异地差旅另需附出差审批单，审批单须在出发前完成，事后补交一律退回。\n\n"
    "## 额度\n\n"
    "市内交通每日 200 元，按实际发生额报销；打车需提供行程单，行程单须与发票号码对应。\n\n"
    "## 时限\n\n"
    "费用发生后 30 日内提交，逾期需要部门负责人书面说明；跨财年的单据一律退回原部门重新走预算。\n"
)
RAW = RAW_TEXT.encode("utf-8")
FILE_NAME = "报销制度.md"
MIME_TYPE = "text/markdown"

#: 默认切法。测试传的这一份与 `Settings` 默认同源，而 handler **一律用注入的那一份**：
#: 「内部自己 `ChunkConfig()`」由 `test_the_injected_config_shapes_the_rows` 挡
CONFIG = ChunkConfig()
LIMITS = ParseLimits()

#: CHUNK 写的列（本跳**不碰**任何 version 列，除了状态与 `write_chunks` 回填的分块数）
#: `chunk` 侧的列名单只用于逐列读回，见 `chunk_rows`
_CHUNK_COLUMNS: tuple[str, ...] = (
    "ordinal",
    "kind",
    "text",
    "section_path",
    "heading",
    "char_count",
    "token_count",
    "text_sha256",
    "chunking_config_sha256",
    "embedding_model",
    "is_active",
    "parent_id",
    "document_id",
    "tenant_id",
)

#: 本跳不许碰的 version 列：`indexed_at` 归 EMBED 结算，版本级 `is_active` 归 INDEX 激活，
#: `failure_reason` 归结算侧，IR 四列归 PARSE
_NOT_CHUNKS: tuple[str, ...] = (
    "indexed_at",
    "is_active",
    "failure_reason",
    "ir_sha256",
    "content_sha256",
    "parser",
)

#: 任何 UPDATE 都会顺手带上的列（`TimestampMixin.onupdate`），见 `test_workers_parse.py` 同名量
_AUTO_SET: frozenset[str] = frozenset({"updated_at"})

#: 两种留痕的 reason 里必含的子串。测试按**子串**认（同 parse 那一份）：把中文文案抽成两边共享
#: 的常量，会让「改一句人读的话」红掉一条本想说「这两种痕互不顶替」的结构断言
RECUT_HINT = "重切"
NOTE_HINT = "留痕"

#: IR 坐标四列：缺一即「无从定位 IR」，且必须发生在读桶之前
_IR_COLUMNS: tuple[str, ...] = ("ir_bucket", "ir_object_key", "ir_sha256", "ir_size_bytes")


# ---------------------------------------------------------------------------
# fixture 与探针
# ---------------------------------------------------------------------------


@pytest.fixture
def engine(tmp_path: Any) -> Iterator[Engine]:
    """文件库：要第二条连接的可见性与 engine 事件，内存库都给不出（同 parse 那一份）。"""
    import kb.db.models  # noqa: F401  # 登记全部模型，否则外键表不存在

    bound = create_engine(f"sqlite:///{tmp_path / 'chunk.db'}")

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
    mime_type: str = MIME_TYPE,
    status: VersionStatus = VersionStatus.PARSING,
    ir_bucket: str = BUCKET,
) -> Seeded:
    """按**解析完待分块的真实形状**种一篇文档：原件与 IR 都在桶里，四列坐标落在 version 行上。

    坐标取 `store_ir` 的真产物，不手写摘要——「桶里那坨字节的 sha256 就是列里记的」这个前提若是
    编的，`load_ir` 一验就炸，被测的就不再是 handler。末尾清空调用记录：各族用例断的是 handler
    自己发了哪几回，种子那两次 put 不算。
    """
    tenant = f.make_tenant(session, slug="acme")
    kb = f.make_kb(session, tenant)
    document = f.make_document(session, tenant, kb, file_name=file_name, mime_type=mime_type)
    raw_location = store_raw(
        storage, payload=raw, bucket=BUCKET, tenant_id=tenant.id, document_id=document.id
    )
    session.execute(
        update(Document)
        .where(Document.id == document.id)
        .values(
            object_key=raw_location.object_key,
            file_sha256=raw_location.sha256,
            size_bytes=raw_location.size_bytes,
        )
    )
    version = f.make_version(session, tenant, document, status=status)
    session.flush()
    parsed = parse_document(raw, file_name=file_name, mime_type=mime_type or None, limits=LIMITS)
    digest = digest_document(parsed)
    ir_location = store_ir(
        storage,
        digest=digest,
        bucket=ir_bucket,
        tenant_id=tenant.id,
        document_id=document.id,
        version_id=version.id,
    )
    session.execute(
        update(DocumentVersion)
        .where(DocumentVersion.id == version.id)
        .values(
            parser=parsed.parser,
            parser_version=parsed.parser_version,
            ir_bucket=ir_location.bucket,
            ir_object_key=ir_location.object_key,
            ir_sha256=ir_location.sha256,
            ir_size_bytes=ir_location.size_bytes,
            content_sha256=digest.content_sha256,
        )
    )
    session.flush()
    storage.calls.clear()
    return Seeded(
        tenant_id=tenant.id,
        kb_id=kb.id,
        document_id=document.id,
        version_id=version.id,
    )


def job_for(seeded: Seeded, **overrides: object) -> ClaimedJob:
    """领取快照。`attempts=2` 是刻意的：它与 `FIRST_ATTEMPT` 不同，于是「幂等键的 attempt 段
    取自 job 行」这条口径不可能靠「恰好都是 1」蒙对。"""
    values: dict[str, Any] = {
        "job_id": 21,
        "tenant_id": seeded.tenant_id,
        "kind": JobKind.CHUNK,
        "document_id": seeded.document_id,
        "version_id": seeded.version_id,
        "payload": {},
        "attempts": 2,
        "max_attempts": 3,
        "dedupe_key": f"chunk:{seeded.version_id}:a2",
        "request_id": REQUEST,
        "started_at": T0,
        "worker_id": WORKER,
        "claimed_at": T0,
    }
    values.update(overrides)
    return ClaimedJob(**values)  # type: ignore[arg-type]


def run_chunk(
    session: Session,
    storage: _StubStorage,
    seeded: Seeded,
    *,
    config: ChunkConfig = CONFIG,
    model: str = MODEL,
    drift: list[Any] | None = None,
    **job_overrides: object,
) -> None:
    """跑一次 handler（不 flush：事务归属在 runner，口径 2）。"""
    handler = build_chunk_handler(
        client=storage,
        embedding_model=model,
        config=config,
        on_drift=None if drift is None else drift.append,
    )
    handler(session, job_for(seeded, **job_overrides))


def chunk_handler(storage: _StubStorage) -> dict[JobKind, JobHandler]:
    """runner 用例的 `handlers` 参数（步 K 之前只有这一处拼法）。"""
    return {
        JobKind.CHUNK: build_chunk_handler(client=storage, embedding_model=MODEL, config=CONFIG)
    }


def expected_plan(
    raw: bytes = RAW,
    file_name: str = FILE_NAME,
    *,
    config: ChunkConfig = CONFIG,
) -> Any:
    """独立算一遍「这份 IR 该切成什么」，不从 handler 的产物里取（期望值必须走另一条通路）。"""
    parsed = parse_document(raw, file_name=file_name, mime_type=MIME_TYPE, limits=LIMITS)
    return chunk_document(parsed, config)


def version_row(session: Session, version_id: int) -> dict[str, Any]:
    """逐列读回 version 行（不加载实体，规矩 11），含 `_NOT_CHUNKS` 那几个「不该被碰」的列。"""
    names = ("status", *_NOT_CHUNKS, "chunk_count")
    columns: list[Any] = [
        cast(DocumentVersion.status, String()),
        *(getattr(DocumentVersion, name) for name in names[1:]),
    ]
    row = session.execute(select(*columns).where(DocumentVersion.id == version_id)).one()
    return dict(zip(names, row, strict=True))


def status_of(session: Session, version_id: int) -> str:
    return str(
        session.execute(
            select(cast(DocumentVersion.status, String())).where(DocumentVersion.id == version_id)
        ).scalar_one()
    )


def chunk_rows(session: Session, version_id: int) -> list[dict[str, Any]]:
    """该版本已有的块，按 ordinal 升序。`kind` 走 `cast`：枚举列在脏值上炸的是行加载。"""
    rows = session.execute(
        select(
            Chunk.id,
            *(
                cast(Chunk.kind, String()) if name == "kind" else getattr(Chunk, name)
                for name in _CHUNK_COLUMNS
            ),
        )
        .where(Chunk.version_id == version_id)
        .order_by(Chunk.ordinal.asc())
    ).all()
    return [dict(zip(("id", *_CHUNK_COLUMNS), row, strict=True)) for row in rows]


def queued_embed_jobs(session: Session, tenant_id: int) -> list[dict[str, Any]]:
    """本租户下 EMBED 那几条 job 的账目列。逐列取数，同一族理由。"""
    rows = session.execute(
        select(
            IngestJob.id,
            IngestJob.kind,
            IngestJob.document_id,
            IngestJob.version_id,
            IngestJob.dedupe_key,
            IngestJob.payload,
            IngestJob.status,
            IngestJob.run_after,
            IngestJob.request_id,
        ).where(IngestJob.tenant_id == tenant_id, IngestJob.kind == JobKind.EMBED.value)
    ).all()
    names = (
        "id",
        "kind",
        "document_id",
        "version_id",
        "dedupe_key",
        "payload",
        "status",
        "run_after",
        "request_id",
    )
    return [dict(zip(names, row, strict=True)) for row in rows]


def stored_ir_key(session: Session, version_id: int) -> str:
    """窄读 `ir_object_key`，供「换掉桶里那坨字节」的用例定位对象。

    不进 `version_row` 的名单：那份名单同时是「本跳不许碰的列」的对照表，混进一列 PARSE 写的坐标
    会让两张表说不同的话。
    """
    value = session.execute(
        select(DocumentVersion.ir_object_key).where(DocumentVersion.id == version_id)
    ).scalar_one()
    assert isinstance(value, str)
    return value


def row_identities(rows: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
    """(主键, 序号, 正文摘要) 三元组。重放族用它比「还是不是同一批行」。

    主键是重点：Milvus 那侧的 id 就是 `chunk.id`，整批替换会把内容一字未变的向量变成对不上号
    的孤儿。摘要一起比，是为了让「主键没换但内容换了」也算变化。
    """
    return [(row["id"], row["ordinal"], row["text_sha256"]) for row in rows]


def force_status(session: Session, version_id: int, value: str) -> None:
    """把状态列写成任意串（含枚举外的脏值）。绕开 ORM 才写得进去，见 parse 那一份的说明。"""
    session.execute(
        text("UPDATE document_version SET status = :v WHERE id = :i"),
        {"v": value, "i": version_id},
    )
    session.flush()


def set_version_field(session: Session, version_id: int, name: str, value: Any) -> None:
    """把 version 行某一列写成给定值（含 NULL 与空白串）。

    走 `update()` 而不是 `session.get(...)`：整实体读会在枚举脏值上抛裸 `LookupError`（规矩 11），
    而这一族用例正要写枚举列以外的坐标，没必要为省一行代码把炸点引进来。
    """
    session.execute(
        update(DocumentVersion).where(DocumentVersion.id == version_id).values(**{name: value})
    )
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


def version_updates(captured: list[tuple[str, Any]]) -> list[tuple[str, Any]]:
    """全部 `UPDATE document_version`，按发射序。"""
    return [
        item for item in captured if item[0].lstrip().upper().startswith("UPDATE DOCUMENT_VERSION")
    ]


def update_setting(statement: str) -> set[str]:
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


def find_update(captured: list[tuple[str, Any]], column: str) -> tuple[str, Any]:
    """SET 里含某一列的那条 `UPDATE document_version`。

    本跳会发**两条**（`write_chunks` 回填 `chunk_count`、状态推进），按「谁写了这列」取比按下标
    取稳：两条的先后是实现的自由度，而「谁占哪一列」是口径。
    """
    hits = [item for item in version_updates(captured) if column in update_setting(item[0])]
    assert len(hits) == 1, f"期望恰有一条写 {column} 的更新，实得 {len(hits)}"
    return hits[0]


@contextmanager
def moved_under_the_write(
    session: Session,
    version_id: int,
    *,
    after_column: str,
    status: str | None = None,
    delete_row: bool = False,
) -> Iterator[None]:
    """在**写某一列的那条** UPDATE 落下之后、回读之前，把版本行改成别的样子。

    `after_column` 必填：本跳发两条 UPDATE，注入点必须点名跟着哪一条（`status` 那一条才是回读
    要验的那个）。注入走同一个连接、同一个事务——SQLite 的库级写锁给不出「另一连接在 handler
    跑动中提交」的时序（同 parse 那一份的取舍），所以这里改的是**来源**不是时机。

    `delete_row` 走的是「行整个没了」那一支，与「档位被推走」分开：两者的处置相反（前者重放也
    不会更好，后者等一等就自己走对），合成一支就看不出该干什么。
    """
    if delete_row and status is not None:
        raise AssertionError("moved_under_the_write 的两种改写只能选一种")
    bound = session.get_bind()
    fired = False

    def _after(
        conn: Any, _cursor: Any, statement: str, _parameters: Any, _context: Any, _executemany: Any
    ) -> None:
        nonlocal fired
        if fired or not statement.lstrip().upper().startswith("UPDATE DOCUMENT_VERSION"):
            return
        if after_column not in update_setting(statement):
            return
        fired = True  # 注入自己那条同形状语句，不能再触发一次
        if delete_row:
            conn.execute(
                text("DELETE FROM document_version WHERE id = :__version_id"),
                {"__version_id": version_id},
            )
            return
        assert status is not None
        conn.execute(
            text("UPDATE document_version SET status = :v WHERE id = :__version_id"),
            {"v": status, "__version_id": version_id},
        )

    event.listen(bound, "after_cursor_execute", _after)
    try:
        yield
    finally:
        event.remove(bound, "after_cursor_execute", _after)


# ---------------------------------------------------------------------------
# 1. 落库形状
# ---------------------------------------------------------------------------


def test_the_plan_lands_and_the_version_moves_to_indexing(session: Session) -> None:
    """块按**独立重算**的计划落住，分块数回填，档位推到 INDEXING。"""
    storage = _StubStorage()
    seeded = seed(session, storage)
    plan = expected_plan()
    assert len(plan.drafts) >= 2, "用例前提：这份 IR 至少要切出两块，否则复用/删除族全部失真"

    run_chunk(session, storage, seeded)
    session.flush()

    rows = chunk_rows(session, seeded.version_id)
    assert [row["ordinal"] for row in rows] == list(range(len(plan.drafts)))
    assert [row["text"] for row in rows] == [draft.text for draft in plan.drafts]
    assert [row["text_sha256"] for row in rows] == [draft.text_sha256 for draft in plan.drafts]
    assert version_row(session, seeded.version_id)["chunk_count"] == len(plan.drafts)
    assert status_of(session, seeded.version_id) == VersionStatus.INDEXING.value


def test_the_rows_carry_the_injected_model_and_stay_invisible(session: Session) -> None:
    """`embedding_model` 取自注入值，`is_active` 为 False。

    两条各自挡一个「顺手就对了」的变异：内部填一个模型名（与工厂默认同名时永远绿），或把块写成
    可见。后一条的坑在**列默认值就是 True**——`ChunkWriteTarget.is_active` 本身无默认值（漏传是
    `TypeError`），所以这里要钉的是「传的是 False」而不是「传了」。
    不可见的理由是 `vectorize.py` 口径 6：整版向量齐了才翻，写块时就放行会让半版可检索。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)

    run_chunk(session, storage, seeded)
    session.flush()

    rows = chunk_rows(session, seeded.version_id)
    assert rows
    assert all(row["embedding_model"] == MODEL for row in rows)
    assert all(row["is_active"] is False for row in rows)
    assert all(row["tenant_id"] == seeded.tenant_id for row in rows)
    assert all(row["document_id"] == seeded.document_id for row in rows)


def test_the_injected_config_shapes_the_rows(session: Session) -> None:
    """切法由注册点注入：换一个 `path_separator`，落库的面包屑跟着变。

    反证的是「handler 内部自己 `ChunkConfig()`」——那条在默认值上跑得好好的，只有换个值才看得出来。
    同时钉住另一件相反的事：`path_separator` 是**显示拨字段**，不进重切 digest，所以两行的
    `chunking_config_sha256` 仍等于默认切法的摘要（登记表决定覆盖面，见 `chunking/config.py`）。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)
    custom = ChunkConfig(path_separator=" | ")

    run_chunk(session, storage, seeded, config=custom)
    session.flush()

    rows = chunk_rows(session, seeded.version_id)
    paths = [str(row["section_path"] or "") for row in rows]
    assert any(" | " in path for path in paths)
    assert not any(" > " in path for path in paths)
    assert {row["chunking_config_sha256"] for row in rows} == {CONFIG.digest()}


def test_the_recut_gate_is_written_per_config(session: Session) -> None:
    """换一个**重切拨**字段（`max_tokens`）→ 摘要列跟着变，且与默认切法不同。

    这一列是重切闸的唯一落点：库里停在旧摘要的行才是「该重切」的那一批。写成默认摘要会让那一列
    永远是同一个值，闸就此形同虚设，而没有任何地方报错。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)
    tight = ChunkConfig(max_tokens=1, min_tokens=1)

    run_chunk(session, storage, seeded, config=tight)
    session.flush()

    rows = chunk_rows(session, seeded.version_id)
    assert {row["chunking_config_sha256"] for row in rows} == {tight.digest()}
    assert tight.digest() != CONFIG.digest()


def test_the_status_flip_adds_no_column_beyond_status(session: Session) -> None:
    """状态那条 UPDATE 的 SET 只有 `status`（外加 ORM 自动的 `updated_at`）。

    `indexed_at` / 版本级 `is_active` / `failure_reason` / IR 四列一个都不许在里面：分别归 EMBED
    结算、INDEX 激活、结算侧与 PARSE。「写对了档位但顺手多写一列」在这一跳是错的，只有把列名本身
    当断言才挡得住（同 `test_workers_parse.py` 的七列形状那条）。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)
    before = version_row(session, seeded.version_id)

    with traced(session) as captured:
        run_chunk(session, storage, seeded)

    statement, _ = find_update(captured, "status")
    assert update_setting(statement) == {"status"} | _AUTO_SET
    after = version_row(session, seeded.version_id)
    assert {key: after[key] for key in _NOT_CHUNKS} == {key: before[key] for key in _NOT_CHUNKS}


def test_the_status_predicate_carries_the_entry_states_and_the_tenant(
    session: Session,
) -> None:
    """WHERE 带 tenant_id 与「状态在入口集内」（规矩 12 + 14 在这一跳的落点）。

    取值取自 `entry_states(StatusWriter.CHUNK)`，不抄字面集合——判据只住 `states.py`。挡的是
    「EMBED 已把这一版推到 READY，一次 CHUNK 重放又把它倒回 INDEXING」：那不打报错，只让文档
    看起来退回上一跳。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)
    accepted = sorted(item.value for item in entry_states(StatusWriter.CHUNK))

    with traced(session) as captured:
        run_chunk(session, storage, seeded)

    statement, parameters = find_update(captured, "status")
    where = statement.split(" WHERE ", 1)[1]
    assert "status" in where
    assert " IN (" in where
    assert "tenant_id" in where
    assert accepted
    assert all(value in flat_parameters(parameters) for value in accepted)
    assert seeded.tenant_id in flat_parameters(parameters)


def test_the_chunk_count_backfill_is_a_separate_statement(session: Session) -> None:
    """`chunk_count` 归 `write_chunks`，状态归本跳——两条 UPDATE，各占一列。

    钉的是分工而不是条数本身：合成一条就把「块写住了」与「档位推住了」变成一个原子单位，
    听起来更好，但回填的判据（回读比数，规矩 12）会跟着状态谓词一起被改写，而两者要挡的
    并发**不是同一件事**（前者防别人写同一行，后者防档位倒回）。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)

    with traced(session) as captured:
        run_chunk(session, storage, seeded)

    counts = find_update(captured, "chunk_count")
    assert update_setting(counts[0]) == {"chunk_count"} | _AUTO_SET
    assert len(version_updates(captured)) == 2


def test_the_hop_writes_no_object_back(session: Session) -> None:
    """CHUNK 只读桶，一个对象都不写（IR 已由 PARSE 落桶，块的正身在 MySQL）。

    「顺手把计划也存一份进桶」会让 IR 之外多出第二份正文真值源，而重建链路口径说的是 MySQL 唯一
    真相源。断的是调用名，不是对象数——桶里种子那两件仍在。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)

    run_chunk(session, storage, seeded)
    session.flush()

    assert storage.names() == ["get_object"]
    assert len(storage.objects) == 2


def test_the_ir_is_read_from_the_bucket_recorded_on_the_row(session: Session) -> None:
    """桶名取自 version 行（`ir_bucket` 是一列），不是注册点注入的标量。

    与 PARSE 相反是有道理的：`document` 侧没有 bucket 列，PARSE 只能信注入；而 IR 的四个坐标
    都在行上。注入桶名会让「换个桶重切历史 IR」这件事根本无从表达。
    """
    storage = _StubStorage()
    seeded = seed(session, storage, ir_bucket="ir-archive")

    run_chunk(session, storage, seeded)
    session.flush()

    assert storage.calls[0][1]["bucket_name"] == "ir-archive"
    assert chunk_rows(session, seeded.version_id)


def test_a_replay_keeps_the_row_identities_and_queues_once(session: Session) -> None:
    """重放（租约超时后重跑）不堆重复行、不多排 job。

    前缀复用按 `text_sha256` 命中，主键不动——Milvus 那一侧的主键就是 `chunk.id`，整批替换会把
    内容一字未变的向量变成对不上号的孤儿。EMBED 的幂等键同一轮同值，第二遍回读既有行。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)
    handler = build_chunk_handler(client=storage, embedding_model=MODEL, config=CONFIG)

    handler(session, job_for(seeded))
    session.flush()
    first = row_identities(chunk_rows(session, seeded.version_id))
    jobs = queued_embed_jobs(session, seeded.tenant_id)

    handler(session, job_for(seeded))
    handler(session, job_for(seeded))
    session.flush()

    after = row_identities(chunk_rows(session, seeded.version_id))
    assert after == first
    assert len(jobs) == 1
    assert len(queued_embed_jobs(session, seeded.tenant_id)) == 1
    assert status_of(session, seeded.version_id) == VersionStatus.INDEXING.value


# ---------------------------------------------------------------------------
# 2. 同事务排下一跳
# ---------------------------------------------------------------------------


def test_an_embed_job_is_queued_with_the_row_coordinates(session: Session) -> None:
    """EMBED 排出来了，坐标取自**库里读到的**那一行，不取自快照。

    `document_id` 走列而不是塞进 payload：它是 `queue._require_target` 的校验对象，藏在 payload
    里就没人校验它属不属于本租户。状态 pending、`run_after` 为 None（立刻可跑的形状）。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)

    run_chunk(session, storage, seeded, document_id=None)
    session.flush()

    jobs = queued_embed_jobs(session, seeded.tenant_id)
    assert len(jobs) == 1
    job = jobs[0]
    assert job["kind"] == JobKind.EMBED.value
    assert job["document_id"] == seeded.document_id
    assert job["version_id"] == seeded.version_id
    assert job["status"] == JobStatus.PENDING.value
    assert job["run_after"] is None


def test_the_queued_embed_job_inherits_the_upstream_request(session: Session) -> None:
    """`request_id` 走**继承**：CHUNK 行的那枚原样交给 EMBED 行（0010 的贯通）。

    这一格是链上第二跳，所以它同时证两件事：`ClaimedJob` 真带了这一列（不是一跳的巧合），
    且 `_queue_embed` 没有把它丢掉。与 `test_workers_parse.py` 同名的那一对成对读——
    单看一跳证不出「整条链同一枚 id」。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)

    run_chunk(session, storage, seeded)
    session.flush()

    assert queued_embed_jobs(session, seeded.tenant_id)[0]["request_id"] == REQUEST


def test_the_queued_job_payload_carries_the_snapshot_count(session: Session) -> None:
    """payload 里只有 `expected_chunks`，值等于**实际落库的块数**。

    键名从 `handlers.py` 导入而不是重抄字面串：生产者与消费者（`hop_embed._report_drift`）必须
    指向同一个键，抄两份就会在改名时静默断链——那条断链的表现是 EMBED 再也不报快照漂移，
    而没有任何地方说它已经不看这个数了。不多塞键：payload 是执行参数，计划的完整摘要属日志侧。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)
    plan = expected_plan()

    run_chunk(session, storage, seeded)
    session.flush()

    jobs = queued_embed_jobs(session, seeded.tenant_id)
    assert jobs[0]["payload"] == {EXPECTED_CHUNKS_KEY: len(plan.drafts)}
    assert EXPECTED_CHUNKS_KEY == "expected_chunks"


def test_the_dedupe_key_attempt_comes_from_the_claimed_row(session: Session) -> None:
    """幂等键的轮次段取自领取快照的 `attempts`（=2），不是常量 1。

    `keys.py` 那条口径在这一跳第一次有生产调用方：写死 1 会让「第 2 轮重切排出的 EMBED」撞上
    第一轮那条**已经终态**的行，`enqueue` 回读旧行直接返回——「重切跑了、向量没重算」且零报错。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)

    run_chunk(session, storage, seeded)
    session.flush()

    jobs = queued_embed_jobs(session, seeded.tenant_id)
    assert jobs[0]["dedupe_key"] == hop_dedupe_key(JobKind.EMBED, seeded.version_id, 2)
    assert jobs[0]["dedupe_key"] != hop_dedupe_key(JobKind.EMBED, seeded.version_id, 1)


# ---------------------------------------------------------------------------
# 3. 入口判定与坐标
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "status", [VersionStatus.PENDING, VersionStatus.READY, VersionStatus.STALE]
)
def test_a_status_outside_the_entry_set_is_refused_without_reading_the_bucket(
    session: Session, status: VersionStatus
) -> None:
    """入口集外的档位 → 409，且一次存储调用都不发。

    判档排在 `load_ir` 之前是刻意的：READY 的版本被误排一次 CHUNK，先下载 IR 再说，成本是一趟
    对象存储读；先判再说，成本是一句 SELECT。PENDING 不在入口集里（只有 PARSE 能从 PENDING 起）。
    """
    storage = _StubStorage()
    seeded = seed(session, storage, status=status)

    with pytest.raises(StateConflictError) as raised:
        run_chunk(session, storage, seeded)

    assert raised.value.http_status == 409
    assert raised.value.code == "state_conflict"
    assert storage.names() == []
    assert chunk_rows(session, seeded.version_id) == []


@pytest.mark.parametrize(
    "status", [VersionStatus.PARSING, VersionStatus.INDEXING, VersionStatus.FAILED]
)
def test_every_entry_state_of_this_hop_is_accepted(session: Session, status: VersionStatus) -> None:
    """入口集三档都能跑通，并一律推到 INDEXING。

    自环那一档（INDEXING）是这条链的常态而非边角：租约超时重领时上一跳往往已经推完。少了它，
    一次重放永久 409 直到烧尽 `max_attempts`，形状与「数据坏了」无法区分。
    """
    storage = _StubStorage()
    seeded = seed(session, storage, status=status)

    run_chunk(session, storage, seeded)
    session.flush()

    assert chunk_rows(session, seeded.version_id)
    assert status_of(session, seeded.version_id) == VersionStatus.INDEXING.value


def test_a_status_outside_the_enum_is_a_shaped_conflict(session: Session) -> None:
    """脏枚举值 → 409 且带 reason，**不是**裸 `LookupError`。

    整实体读会在行加载期炸，而 `core/errors.py` 只映射 `AppError`——worker 侧就剩一条没有「数据
    坏了」这个形状的失败。窄读 + `cast` 把脏值读成串再判（同 PARSE 那一条）。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)
    force_status(session, seeded.version_id, "bogus")

    with pytest.raises(AppError) as raised:
        run_chunk(session, storage, seeded)

    assert not isinstance(raised.value, LookupError)
    assert raised.value.code == "state_conflict"
    assert raised.value.detail["reason"] == "unrecognized_status"
    assert storage.names() == []


def test_a_missing_version_row_is_refused_before_reading_the_bucket(session: Session) -> None:
    """version 行不在本租户下 → 409，不发下载。"""
    storage = _StubStorage()
    seeded = seed(session, storage)
    session.execute(text("DELETE FROM document_version WHERE id = :i"), {"i": seeded.version_id})
    session.flush()

    with pytest.raises(JobStateError):
        run_chunk(session, storage, seeded)

    assert storage.names() == []


def test_a_cross_tenant_job_is_refused(session: Session) -> None:
    """谓词带 tenant：别租的同 id 版本不会被读走，也不会被推档。"""
    storage = _StubStorage()
    seeded = seed(session, storage)
    other = f.make_tenant(session, slug="other")

    with pytest.raises(JobStateError):
        run_chunk(session, storage, seeded, tenant_id=other.id)

    assert storage.names() == []
    assert status_of(session, seeded.version_id) == VersionStatus.PARSING.value


def test_a_missing_version_id_names_the_field(session: Session) -> None:
    """`version_id` 缺 → 409 且 detail 点名是哪个字段。"""
    storage = _StubStorage()
    seeded = seed(session, storage)

    with pytest.raises(JobStateError) as raised:
        run_chunk(session, storage, seeded, version_id=None)

    assert raised.value.detail["field"] == "version_id"
    assert storage.names() == []


@pytest.mark.parametrize("column", _IR_COLUMNS)
def test_a_missing_ir_column_is_refused(session: Session, column: str) -> None:
    """IR 四列缺任何一个 → 409，不发桶读、不落块、不推档。

    四列缺一不可定位：没桶名不知道读哪个桶，没 key 不知道读哪个对象，没摘要验不了字节，没大小连
    「读回来短了一截」都判不出来（`load_ir` 的顺序是长度→摘要）。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)
    set_version_field(session, seeded.version_id, column, None)

    with pytest.raises(JobStateError) as raised:
        run_chunk(session, storage, seeded)

    assert raised.value.detail["field"] == column
    assert storage.names() == []
    assert chunk_rows(session, seeded.version_id) == []
    assert status_of(session, seeded.version_id) == VersionStatus.PARSING.value


@pytest.mark.parametrize("column", ["ir_bucket", "ir_object_key", "ir_sha256"])
@pytest.mark.parametrize("blank", ["", "   "])
def test_a_blank_ir_coordinate_counts_as_missing(session: Session, column: str, blank: str) -> None:
    """空串与纯空白算缺，与 NULL 同一个 409（同 parse 那一条的形状）。

    `ir_object_key=""` 是写得进库的，走到桶侧报出来是「对象不存在」——看的人以为 IR 被删了，
    实际是坐标从来没落住。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)
    set_version_field(session, seeded.version_id, column, blank)

    with pytest.raises(JobStateError) as raised:
        run_chunk(session, storage, seeded)

    assert raised.value.detail["field"] == column
    assert storage.names() == []


def test_the_version_row_is_never_loaded_as_an_entity(session: Session) -> None:
    """document 行上的枚举脏值不挡这一跳：本跳从不加载那两个实体。

    与「脏档位报 409」同族而**分开放**：那条炸在 version 行，这条炸在 document 行（三个
    `enum_column`）。CHUNK 只需要 version 行上的 IR 坐标与 job 快照里的 document_id——「只是取个
    document_id 而已」正是整实体读的入口。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)
    session.execute(
        text("UPDATE document SET status = :a, acl_level = :b WHERE id = :i"),
        {"a": "bogus", "b": "bogus", "i": seeded.document_id},
    )
    session.flush()

    run_chunk(session, storage, seeded)
    session.flush()

    assert chunk_rows(session, seeded.version_id)
    assert status_of(session, seeded.version_id) == VersionStatus.INDEXING.value


# ---------------------------------------------------------------------------
# 4. 坏 IR、空计划与判死通道
# ---------------------------------------------------------------------------


def test_a_tampered_ir_object_is_not_a_permanent_failure(session: Session) -> None:
    """桶里的 IR 字节被换过 → `IrIntegrityError`，**不带**永久标记，且什么都不写。

    判死会把一次对象被覆盖变成一个工单（重解析能修好），所以方向与下面那条相反。同时钉住
    「先校验再反序列化」在这里的收益：读回半个 IR 交给分块，会先静默产出一批缺块的草案再炸。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)
    key = stored_ir_key(session, seeded.version_id)
    storage.objects[(BUCKET, key)] = b'{"format_version": 99, "nodes": []}'

    with pytest.raises(IrIntegrityError) as raised:
        run_chunk(session, storage, seeded)

    assert raised.value.is_permanent is False
    assert chunk_rows(session, seeded.version_id) == []
    assert status_of(session, seeded.version_id) == VersionStatus.PARSING.value
    assert queued_embed_jobs(session, seeded.tenant_id) == []


HEADING_ONLY = "# 一张图说明问题\n".encode()


def test_a_version_with_nothing_to_index_is_a_permanent_reject(session: Session) -> None:
    """切不出任何块 → `chunk_nothing_to_index`，带永久标记，且不写块、不推档、不排 EMBED。

    判死的理由与 `ChunkUnstorableError` 同族：计划由 IR + 配置**确定性**算出，同一行重跑必然撞
    同一个空结果，白烧三倍预算（`indexing/errors.py` 文件头）。码不与 `chunk_unstorable` 互顶
    （规矩 10）：「装不进列」要拆块或放行，「一块都没有」要判内容本身——两个修复动作相反。
    """
    storage = _StubStorage()
    seeded = seed(session, storage, raw=HEADING_ONLY)

    with pytest.raises(AppError) as raised:
        run_chunk(session, storage, seeded)

    assert raised.value.code == "chunk_nothing_to_index"
    assert raised.value.is_permanent is True
    assert raised.value.http_status == 422
    assert chunk_rows(session, seeded.version_id) == []
    assert status_of(session, seeded.version_id) == VersionStatus.PARSING.value
    assert queued_embed_jobs(session, seeded.tenant_id) == []


def test_a_plan_that_cannot_fit_the_column_keeps_its_own_code(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """「装不进列」仍报 `chunk_unstorable`，不被折进「切不出块」那一码（规矩 10）。

    两道门各自点名才有可动的旋钮：合成一个 422，看的人分不清该拆块还是该判内容坏了。输入是
    一块越过 MySQL 列宽红线（`CHUNK_TEXT_MAX_STORE_BYTES`）的草案——正常 IR 到不了那个体量，
    所以替身分块函数，让「本跳不改写上游的码」这句话有唯一可能的成因。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)
    real = expected_plan()
    oversized = replace(real.drafts[0], text="内" * (CHUNK_TEXT_MAX_STORE_BYTES // 3 + 1))

    def fake(document: Any, config: ChunkConfig) -> ChunkPlan:
        return ChunkPlan(drafts=(oversized,), notes=real.notes)

    monkeypatch.setattr(hop_chunk, "chunk_document", fake)

    with pytest.raises(AppError) as raised:
        run_chunk(session, storage, seeded)

    assert raised.value.code == "chunk_unstorable"
    assert raised.value.is_permanent is True
    assert chunk_rows(session, seeded.version_id) == []


def test_the_runner_rejects_a_version_with_nothing_to_index(engine: Engine) -> None:
    """判死通道接到链路下半截：永久失败一轮就落 `rejected`，不烧 `max_attempts`。

    与 `test_workers_parse.py` 那一条的区别在**来源**：那里的内容错误来自解析，这里来自分块——
    同一条 `settle.abandon` 通道在两个不同的跳上都被走通，才说明它不是为某个 handler 定制的。
    """
    storage = _StubStorage()
    with Session(engine) as active:
        seeded = seed(active, storage, raw=HEADING_ONLY)
        job = enqueue(
            active,
            tenant_id=seeded.tenant_id,
            kind=JobKind.CHUNK,
            document_id=seeded.document_id,
            version_id=seeded.version_id,
        )
        job_id = job.id
        active.commit()

        run_once(active, worker_id=WORKER, now=T0, handlers=chunk_handler(storage))

        ledger = select(
            cast(IngestJob.status, String()),
            IngestJob.attempts,
            IngestJob.run_after,
        ).where(IngestJob.id == job_id)
        status, attempts, run_after = active.execute(ledger).one()
        last_error = active.execute(
            select(IngestJob.last_error).where(IngestJob.id == job_id)
        ).scalar_one()

    assert status == JobStatus.REJECTED.value
    assert attempts == 1
    assert run_after is None
    assert "ChunkNothingToIndexError" in str(last_error)
    assert "no_retrievable_chunks" in str(last_error)
    assert chunk_rows(active, seeded.version_id) == []


def test_a_retryable_ir_failure_stays_pending(engine: Engine) -> None:
    """同一次串接的另一半：不带永久标记的 IR 不符退回 pending 并写 `run_after`。

    两条一起看才有意义——同一个 runner、同一个 handler，只因错误的 `is_permanent` 不同就分岔。
    """
    storage = _StubStorage()
    with Session(engine) as active:
        seeded = seed(active, storage)
        job = enqueue(
            active,
            tenant_id=seeded.tenant_id,
            kind=JobKind.CHUNK,
            document_id=seeded.document_id,
            version_id=seeded.version_id,
        )
        job_id = job.id
        active.commit()
        key = stored_ir_key(active, seeded.version_id)
        storage.objects[(BUCKET, key)] = b"tampered"

        run_once(active, worker_id=WORKER, now=T0, handlers=chunk_handler(storage))

        status, run_after = active.execute(
            select(cast(IngestJob.status, String()), IngestJob.run_after).where(
                IngestJob.id == job_id
            )
        ).one()

    assert status == JobStatus.PENDING.value
    assert run_after is not None
    assert chunk_rows(active, seeded.version_id) == []


def test_a_successful_run_lands_chunks_and_settlement_together(engine: Engine) -> None:
    """业务写入、状态推进、下一跳入队与结算落在同一次提交里：第二条连接同时看得见。

    这条防的是「handler 自己 commit 一次」：功能上照样落住，但同批别的 job 尚未结算的写入会被它
    一起带走。断的是**可见性**而不是竞态（SQLite 给不出时序型并发）。
    """
    storage = _StubStorage()
    with Session(engine) as active:
        seeded = seed(active, storage)
        job = enqueue(
            active,
            tenant_id=seeded.tenant_id,
            kind=JobKind.CHUNK,
            document_id=seeded.document_id,
            version_id=seeded.version_id,
        )
        job_id = job.id
        active.commit()

        run_once(active, worker_id=WORKER, now=T0, handlers=chunk_handler(storage))

    with Session(engine) as other:
        settled = other.execute(
            select(cast(IngestJob.status, String())).where(IngestJob.id == job_id)
        ).scalar_one()
        assert str(settled) == JobStatus.SUCCEEDED.value
        assert status_of(other, seeded.version_id) == VersionStatus.INDEXING.value
        assert chunk_rows(other, seeded.version_id)
        assert len(queued_embed_jobs(other, seeded.tenant_id)) == 1


# ---------------------------------------------------------------------------
# 5. 回读否决两支
# ---------------------------------------------------------------------------


def test_a_status_move_under_the_write_is_not_reported_as_success(session: Session) -> None:
    """状态 UPDATE 之后回读发现档位不是 INDEXING → 409 `status_not_written`。

    少这一支的后果：runner 照样 commit + `succeed`，job 记「分块完成」，而版本停在别处——EMBED
    读到的块对应的档位不是这一跳判过的那个。与入口判定分码（规矩 10）：一个说「这跳不该开始」，
    一个说「开始时该、落下时不该」，合成一条就看不出该等一等还是去查谁写了表。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)

    with (
        moved_under_the_write(
            session, seeded.version_id, after_column="status", status=VersionStatus.READY.value
        ),
        pytest.raises(AppError) as raised,
    ):
        run_chunk(session, storage, seeded)

    assert raised.value.code == "state_conflict"
    assert raised.value.detail["reason"] == "status_not_written"
    assert raised.value.detail["current"] == VersionStatus.READY.value
    # 抛出时**本事务里不该已经排好下一跳**：今天靠 `runner.run_once` 回滚兜住，但那条是别处的账。
    # handler 自己的顺序（推档 → 排 EMBED）才是「这一跳没落成就不排」的唯一表达——变异复验 M14
    # 把两行调换，只有这条断言会红（其余全绿，因为提交后的终态确实相同）
    assert queued_embed_jobs(session, seeded.tenant_id) == []


def test_a_version_row_deleted_under_the_write_is_refused(session: Session) -> None:
    """状态 UPDATE 之后那一行整个没了 → 409 `version_missing`，与上一支不同 reason。

    「行没了」重放也不会更好（要查是谁删的），「档位被推走」等一等就自己走对。两支互顶就把
    两种处置压成一条日志。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)

    with (
        moved_under_the_write(session, seeded.version_id, after_column="status", delete_row=True),
        pytest.raises(AppError) as raised,
    ):
        run_chunk(session, storage, seeded)

    assert raised.value.code == "state_conflict"
    assert raised.value.detail["reason"] == "version_missing"
    # 同上一条：否决支抛出时下一跳还没排。这一支额外挡到一种形状——「版本行已没了还排一个指向它的
    # EMBED」，那在外键上是 1452/IntegrityError，在账目上是一条永远领不走的孤儿
    assert queued_embed_jobs(session, seeded.tenant_id) == []


def test_a_replay_after_settlement_requeues_the_next_hop(session: Session) -> None:
    """CHUNK 在 EMBED 放行之后重跑：可见性被收回，而同一次运行一定重排了 EMBED。

    这条把 `is_active=False` 的代价与它的自愈路径钉在一起。代价是真的——`_refresh_kept` 让行的
    可见性跟 target 走，所以一次重放会把已放行的行收回不可见；自愈也是真的——同一次运行重新排了
    EMBED，下一跳会再整版翻回来。缺后半条就永久留着「MySQL 说不可见、索引说可见」，对账探针只会
    报漂移而没人修。用 `attempts=3` 跑重放，让第二次的键与第一次不同（否则回读到的还是那条已终态
    的行，这条用例就成了空断言）。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)
    handler = build_chunk_handler(client=storage, embedding_model=MODEL, config=CONFIG)

    handler(session, job_for(seeded))
    session.flush()
    # 模拟 EMBED 的 MySQL 侧结算：整版放行
    session.execute(
        update(Chunk).where(Chunk.version_id == seeded.version_id).values(is_active=True)
    )
    session.flush()
    settled = [(row["id"], row["ordinal"]) for row in chunk_rows(session, seeded.version_id)]

    handler(session, job_for(seeded, job_id=22, attempts=3))
    session.flush()

    rows = chunk_rows(session, seeded.version_id)
    assert [(row["id"], row["ordinal"]) for row in rows] == settled, "前缀复用没命中，主键换了"
    assert all(row["is_active"] is False for row in rows)
    jobs = queued_embed_jobs(session, seeded.tenant_id)
    assert len(jobs) == 2
    assert jobs[1]["dedupe_key"] == hop_dedupe_key(JobKind.EMBED, seeded.version_id, 3)


# ---------------------------------------------------------------------------
# 6. 留痕与串接
# ---------------------------------------------------------------------------


def test_a_recut_reports_which_rows_moved(session: Session) -> None:
    """库里已有块且正文变了 → 一条痕，说清「哪些行复用、哪些新插、删了几行」。

    不静默的理由与 PARSE 的 `vectors_reusable` 同一族：`reused_ordinals` 就是「这几行的向量不必
    重算」，`inserted_ordinals` 是「这几行要算」。合成一个数，EMBED 侧的账就没法对。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)
    seed_stale_chunks(session, seeded, "旧内容一", "旧内容二")
    drift: list[Any] = []

    run_chunk(session, storage, seeded, drift=drift)

    plan = expected_plan()
    records = [item for item in drift if RECUT_HINT in str(item["reason"])]
    assert len(records) == 1
    record = records[0]
    assert set(record) == {
        "job_id",
        "version_id",
        "reason",
        "reused",
        "inserted",
        "deleted",
    }
    assert record["version_id"] == seeded.version_id
    assert record["deleted"] == 2
    assert record["reused"] == ()
    assert record["inserted"] == tuple(range(len(plan.drafts)))


def test_the_first_chunk_leaves_no_recut_trace(session: Session) -> None:
    """首次分块（库里没有行）不发重切痕：否则每一篇新文档都自带一条噪声。"""
    storage = _StubStorage()
    seeded = seed(session, storage)
    drift: list[Any] = []

    run_chunk(session, storage, seeded, drift=drift)

    assert [item for item in drift if RECUT_HINT in str(item["reason"])] == []


def test_chunk_notes_are_reported_without_changing_the_result(session: Session) -> None:
    """分块层留的 note 一律发痕，且**不改变**落库结果。

    `chunking` 是「只留痕不裁决」的纯函数层，处置权在编排层——而这一跳就是编排层。note 说清了
    「哪一块超了索引舒适区」（规矩 10：有损不许静默），但超舒适区不等于超列容量，块照样能入库，
    所以结果不变。逐条发而不是聚合成计数：`ChunkNote.ordinal` 是要指到块的。
    """
    storage = _StubStorage()
    seeded = seed(session, storage)
    drift: list[Any] = []
    custom = ChunkConfig(max_text_bytes=1)

    run_chunk(session, storage, seeded, config=custom, drift=drift)
    session.flush()

    notes = expected_plan(config=custom).notes
    assert notes, "用例前提：把舒适区压到 1 字节必然挂 note"
    records = [item for item in drift if NOTE_HINT in str(item["reason"])]
    assert len(records) == len(notes)
    assert {record["code"] for record in records} == {note.code.value for note in notes}
    assert {record["ordinal"] for record in records} == {note.ordinal for note in notes}
    assert len(chunk_rows(session, seeded.version_id)) == len(expected_plan(config=custom).drafts)


def test_the_handler_stays_silent_without_an_observer(session: Session) -> None:
    """没接观察者时既不炸也不改结果：`on_drift=None` 是合法形状（同另三个 hop）。"""
    storage = _StubStorage()
    seeded = seed(session, storage)
    seed_stale_chunks(session, seeded, "旧内容")

    run_chunk(session, storage, seeded)
    session.flush()

    assert status_of(session, seeded.version_id) == VersionStatus.INDEXING.value


def test_the_columns_parse_wrote_are_the_ones_chunk_reads(engine: Engine) -> None:
    """链路串接：PARSE 真写出的四列，CHUNK 原样读得回来（中间没有手写坐标）。

    分段用例两边同出一个函数，证不了「写侧与读侧指的是同一批列」。这条跑 P1→P2 的那道缝：
    换列名、换摘要口径、或 CHUNK 去读 `document` 上的坐标，都会在这里红。
    """
    storage = _StubStorage()
    with Session(engine) as active:
        seeded = seed(active, storage)
        # 抹掉种子写好的 IR 列，让 PARSE 重新写一遍（原件仍在桶里）
        for column in _IR_COLUMNS:
            set_version_field(active, seeded.version_id, column, None)
        parse = build_parse_handler(client=storage, bucket=BUCKET, limits=LIMITS)
        parse(active, job_for(seeded, kind=JobKind.PARSE))
        active.flush()
        storage.calls.clear()

        run_chunk(active, storage, seeded)
        active.flush()

        row = version_row(active, seeded.version_id)
        assert chunk_rows(active, seeded.version_id)
        assert status_of(active, seeded.version_id) == VersionStatus.INDEXING.value
        # 坐标确实是 PARSE 写的那一份，而不是谁替 CHUNK 补的
        assert (
            row["ir_sha256"]
            == digest_document(
                parse_document(RAW, file_name=FILE_NAME, mime_type=MIME_TYPE, limits=LIMITS)
            ).sha256
        )
        assert storage.names() == ["get_object"]


# ---------------------------------------------------------------------------
# 支件
# ---------------------------------------------------------------------------


def seed_stale_chunks(session: Session, seeded: Seeded, *texts: str) -> None:
    """给本版本预植若干「上一轮切出来的」旧块，让重切（reconcile）真的有东西可切。

    走 `f.make_chunk` 而不是让 handler 先跑一遍：要的是「正文摘要与新计划对不上」那种旧行，
    工厂的 `text_sha256` 是哨兵串，天然不等。工厂按 ordinal 参数落号，所以这里从 0 连续给号——
    `_existing_rows` 会拒不稠密的旧行（那是另一族用例，属 `test_indexing_chunks.py`）。

    取 Tenant 实体只为给工厂一个参数，不存进 `Seeded`：把 ORM 实体带出 fixture 会让后续用例在
    会话状态上互相牵连。
    """
    tenant = session.get(Tenant, seeded.tenant_id)
    version = session.get(DocumentVersion, seeded.version_id)
    assert tenant is not None and version is not None
    for ordinal, text_value in enumerate(texts):
        f.make_chunk(session, tenant, version, ordinal=ordinal, text=text_value)
    session.flush()
