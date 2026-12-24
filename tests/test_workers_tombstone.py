"""worker 侧的冻结：`handlers.require_document_alive` 与四跳的入口判定。

`DELETE /v1/documents/{id}` 那句「冻结本篇作业」是两半，一人一半：

- **pending 那一半**归 HTTP 侧，`settle.discard_pending` 批量判死（用例在
  `tests/test_workers_discard.py`，端点怎么调它在 `tests/test_api_documents_delete.py`）；
- **running 那一半**归本文件——删除那一刻已经起跑的那条作业，靠每一跳起跑前的这一句判定接住。

少了后半，前半就是假话：正在跑的 EMBED 跑完照样排 INDEX，`activation` 把已删文档翻成现役、
`current_version_id` 指过去，一路把墓碑文档推到检索侧看得见的位置。

另起一份而不是并进 `tests/test_workers_handlers.py`（1595 行）或 `tests/test_workers_parse.py`
（1304 行）：本族的靶子是**四跳共用的一个面**，附一份跨文件的 AST 清点。挂在任何一跳的文件里
都会让「另外三跳也调了它」这句话没有归属——那正是本文件存在的理由，也是它最容易腐坏的地方。

三件最贵的、本文件逐条点名：

1. **两种读不到刻意不是同一个码。** 墓碑 ⇒ 永久（第一轮 `rejected`）；行根本不在 ⇒ 复用
   `JobStateError`（烧完退避落 `failed`）。判反的代价写在 `workers/errors.py` 那条类 docstring 里。
2. **判定必须排在任何字节读与 RPC 之前。** 只断「调了」挡不住把它挪到 `load_raw` 之后——
   那样一来说就白下载一趟，而这句话正是本函数存在的全部理由。所以 AST 那格比的是**行号先后**。
3. **`hop_acl.py` 刻意不调。** 那是已认的代价，不是遗漏：撤销可见性的真值由 `materialize` 的
   `deleted_at IS NULL` 谓词接住（409、非永久），代价是多烧三轮到 `failed`。它必须留在**点名**
   的豁免清单里——新加一份 hop 文件时，清点用例当场红，逼作者裁一次「这一跳该不该问墓碑」。

并发那一维不在主张范围内，同 `rules/workers.md` 的既有口径：SQLite 方言在编译期把 `FOR UPDATE`
整段丢掉（`tests/test_workers_claim.py:987-1002`），所以「这一道判定不取行锁」只能按**源码**证
（`tests/test_workers_discard.py` 那格是同一能力的反侧：那边断「有锁」，这边断「没有」）。
真库上的实际行为属 `tests/test_api_documents_delete_mysql.py`。
"""

from __future__ import annotations

import ast
import inspect
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import String, cast, select, update
from sqlalchemy.orm import Session

import kb.workers
from factories import make_document, make_kb, make_tenant, make_version
from kb.db.models import Document, DocumentVersion, IngestJob
from kb.db.models.enums import JobKind, JobStatus, VersionStatus
from kb.services.parsing import ParseLimits
from kb.services.storage import store_raw
from kb.workers import ClaimedJob, enqueue, run_once
from kb.workers.errors import JobDocumentDeletedError, JobStateError
from kb.workers.handlers import require_document_alive
from kb.workers.hop_parse import build_parse_handler
from sql_trace_support import flat_parameters, traced, where_clause
from storage_fakes import BUCKET, _StubStorage

#: 与 `test_workers_parse.py` 同一基准时刻，naive UTC（时间入口一律拒 aware）
T0 = datetime(2026, 5, 1, 9, 0, 0)
WORKER = "worker-tombstone"
#: 一段真解析得出节点的 markdown。正对照那一格会跑完整条解析，所以这副字节必须是**真输入**；
#: 与 `test_workers_parse.py` 的样本同形即可，不必同文
RAW = "# 报销制度\n\n差旅报销需提供发票原件。\n".encode()
#: 与 `RAW` 同形的一对声明：`load_raw` 要 `file_name` 定位原件，格式判定要它参与三路证据（扩展名）
FILE_NAME = "报销制度.md"
MIME_TYPE = "text/markdown"
#: 与 Settings 默认同源的那一份，由注册点显式传给 handler（`hop_parse` 口径 3：本层不碰配置）
PARSE_LIMITS = ParseLimits()

#: `workers/` 下真实存在的 hop 文件全集。**清点按这份名字表跑**，而不是按 `glob` 的结果——
#: glob 出来的集合会随新增文件自己变大，一条「新 hop 没调它」的改动就静默绿过去了。
COST_BEARING_HOPS: dict[str, str] = {
    # 文件名 -> 这一跳「过了判定就要花的钱」。AST 比的是这两次调用的先后
    "hop_parse.py": "load_raw",
    "hop_chunk.py": "load_ir",
    "hop_embed.py": "vectorize_version",
    "hop_index.py": "activate_version",
}
#: 点名的豁免。新增成员必须同时写一句为什么，否则本文件的意图就退化成「凡是没点的都红」
EXEMPT_HOPS: dict[str, str] = {
    "hop_acl.py": "撤销可见性由 materialize 的 deleted_at 谓词接住，代价是多烧三轮到 failed",
}

#: 清点扫的目录。**由包位置推出而不是写死 `src/kb/workers`**——写死的相对路径在 wheel 与
#: 本仓两种布局下指向不同地方，而它红的时候说的是「文件不存在」，没人会想到是路径漂了。
_HOP_DIR = Path(inspect.getfile(kb.workers)).parent


def _job(tenant_id: int, document_id: int, **overrides: object) -> ClaimedJob:
    """只填与本判定有关的坐标，余下给形状合法的最小快照。

    `require_document_alive` 读的是 `job.tenant_id` 与 `job.job_id`（后者进 409 的 detail）。
    其余字段留默认值即可——把快照造成完全体反而看不出这一道判定到底依赖哪几列。
    """
    values: dict[str, Any] = {
        "job_id": 41,
        "tenant_id": tenant_id,
        "kind": JobKind.PARSE,
        "document_id": document_id,
        "version_id": None,
        "payload": {},
        "attempts": 1,
        "max_attempts": 3,
        "dedupe_key": "tombstone-1",
        # 本文件的判定不读这一列，给 None 而不给种子值：快照造成完全体反而会看不出这一道依赖哪几列
        "request_id": None,
        "started_at": T0,
        "worker_id": WORKER,
        "claimed_at": T0,
    }
    values.update(overrides)
    return ClaimedJob(**values)  # type: ignore[arg-type]


def _tombstone(session: Session, document_id: int, *, at: datetime = T0) -> None:
    """按**写侧的真实通路**盖墓碑：一句 UPDATE，不走 `removal.py`。

    本文件不测墓碑怎么落（那是 `tests/test_api_documents_delete.py`），只测有墓碑之后 handler
    怎么读。走 `update()` 而不是 `document.deleted_at = ...`：后者只在 Session 里，得 flush
    才进 SQL，而 handler 那条读走的是列值——把「落住了」交给一次隐式 flush 就是交给运气。
    """
    session.execute(update(Document).where(Document.id == document_id).values(deleted_at=at))
    session.flush()


# --------------------------------------------------------------- 两支的分工与形状


def test_a_live_document_passes_the_gate(db_session: Session) -> None:
    """正对照打底：墓碑为空就什么都不抛。

    下面每一条负断言都以它为参照——若这一格因为「谓词写歪所以永远查不到行」而通过，
    那两支分码的用例也会各自通过，只是全都走在同一支上。所以这条不是装饰，它挡的是
    「整族用例其实只在测行不存在」。
    """
    tenant = make_tenant(db_session, slug="tomb-live")
    document = make_document(db_session, tenant, make_kb(db_session, tenant))

    require_document_alive(
        db_session, job=_job(int(tenant.id), int(document.id)), document_id=int(document.id)
    )


def test_a_tombstone_is_the_permanent_verdict(db_session: Session) -> None:
    """墓碑 ⇒ `JobDocumentDeletedError`，且它**带永久标记**、走的是 `rejected` 那条通道。

    断的是类，不是文案：runner 的分诊读 `is_permanent`（`runner._is_permanent`），而本类的
    `http_status` 与 `JobStateError` 同为 409——只看状态码的写法两支都能过这一格的前半，
    所以 `is_permanent is True` 才是这一格真正的判据（CLAUDE.md 规矩 8 那一族的现场）。
    """
    tenant = make_tenant(db_session, slug="tomb-deleted")
    document = make_document(db_session, tenant, make_kb(db_session, tenant))
    _tombstone(db_session, int(document.id))

    with pytest.raises(JobDocumentDeletedError) as raised:
        require_document_alive(
            db_session, job=_job(int(tenant.id), int(document.id)), document_id=int(document.id)
        )

    assert raised.value.is_permanent
    assert raised.value.code == "job_document_deleted"
    assert raised.value.http_status == 409


def test_a_missing_row_is_not_the_deleted_verdict(db_session: Session) -> None:
    """行根本不在 ⇒ 复用 `JobStateError`，**不带**永久标记。

    全仓今天没有文档物删通路（`Document.kb_id` 的 FK 是 RESTRICT），所以这一支只可能是有人绕过
    ORM 直接改了表。那是机制损伤，该烧完退避落 `failed` 让运维去查写侧，而不是冒充「按决定判死」
    ——判成永久的话，`rejected` 会把一次表被手改说成一次正当的删除，两种处置的人不一样（规矩 10）。

    `deleted_at` 与「行不在」在 `scalar_one_or_none()` 下是同一个 `None`，所以窄读多取一列
    `Document.id` 并配 `.first()`。这一格与上一格同时成立才证明确实分得开：只跑其一，
    把两支折叠成一个码的实现照样绿。
    """
    tenant = make_tenant(db_session, slug="tomb-missing")
    absent = 9_999_999

    with pytest.raises(JobStateError) as raised:
        require_document_alive(db_session, job=_job(int(tenant.id), absent), document_id=absent)

    assert not raised.value.is_permanent
    assert raised.value.code == "job_state"
    assert type(raised.value) is JobStateError, "也不许顶用 LeaseLostError：那不是这件事的形状"


def test_another_tenant_s_tombstone_reads_as_missing(db_session: Session) -> None:
    """B 租户的作业拿着 A 的 `document_id`，且 A 真有一块墓碑：走的是**缺行**那一支。

    这一格钉的是谓词里的 `tenant_id`（规矩 14）。它有两层：读到别人的墓碑就把「A 删了这篇」
    说成 B 的作业该判死，把跨租户坐标写歪这件事伪装成一次正当删除；不读别人的墓碑又恰好与
    「不写谓词」在这一列上给同一个结果，所以只跑上面两格都分不出来。正对照是同一次调用换成
    A 自己的作业——**换成同一块墓碑、只改 tenant_id 就换了终态**，这才是谓词在起作用的证据。
    """
    owner = make_tenant(db_session, slug="tomb-owner")
    intruder = make_tenant(db_session, slug="tomb-intruder")
    document = make_document(db_session, owner, make_kb(db_session, owner))
    _tombstone(db_session, int(document.id))

    with pytest.raises(JobStateError):
        require_document_alive(
            db_session,
            job=_job(int(intruder.id), int(document.id)),
            document_id=int(document.id),
        )
    with pytest.raises(JobDocumentDeletedError):
        require_document_alive(
            db_session,
            job=_job(int(owner.id), int(document.id)),
            document_id=int(document.id),
        )


def test_the_gate_reads_two_columns_in_one_statement(db_session: Session) -> None:
    """窄读的形状：恰好一条语句、恰好两列、谓词带租户。

    断**列清单逐字相等**而不是「该有的列在」——多取一列在替身级毫无症状，而那正是往
    「整实体读」漂移的第一步：`document.status / source / acl_level` 三列是 `enum_column`，
    规矩 11 说它们在两种方言上是两种坏法（SQLite 抛裸 `LookupError` ⇒ 用户侧 500，
    真 MySQL 静默折成空串 ⇒ 零报错且不等于任何一档）。本判定一列都不需要它们。

    「恰好一条语句」挡的是第二次回读：`scalar_one_or_none()` 之后再补一句「那行到底在不在」
    看着只是把两支分清楚，实际是把一次判定做成两次读，而这两读之间那一行可能已经变了。
    """
    tenant = make_tenant(db_session, slug="tomb-shape")
    document = make_document(db_session, tenant, make_kb(db_session, tenant))

    with traced(db_session) as captured:
        require_document_alive(
            db_session, job=_job(int(tenant.id), int(document.id)), document_id=int(document.id)
        )

    assert len(captured) == 1, captured
    statement, params = captured[0]
    flat = " ".join(statement.split())
    columns = flat.partition("SELECT ")[2].partition(" FROM ")[0]
    predicate = where_clause(flat)

    assert columns == "document.id, document.deleted_at", flat
    assert predicate.count(" AND ") == 1, predicate
    assert "document.id = " in predicate, predicate
    assert "document.tenant_id = " in predicate, predicate
    assert int(tenant.id) in flat_parameters(params)


def test_the_gate_takes_no_row_lock_in_the_source() -> None:
    """不取 `FOR UPDATE`，这是决定不是遗漏——而它**只能按源码证**。

    SQLite 方言编译期就把 `FOR UPDATE` 丢掉，于是「录下的 SQL 里没有它」是一条恒绿断言，
    恒绿的守卫比没有守卫更糟。理由在本函数的 docstring 里：这道判定所在的事务一路开到结算，
    持锁会把整跳（PARSE 的几十 MiB 下载、EMBED 的整版 embedding）按在 document 上，
    把一个亚秒级判定变成同文档所有写者的串行点，而**正确性一分不多**——墓碑晚落由后面那几处
    既有守卫 fail-closed 接住，只是多烧一次。

    正对照给的是同函数里确实在做的两件事（`execute` 与 `first`），否则「AST 里一个调用都没有」
    也能通过这条。
    """
    tree = ast.parse(inspect.getsource(require_document_alive))

    calls = {
        node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
    }

    assert "with_for_update" not in calls, calls
    assert {"commit", "rollback", "flush"} & calls == set(), calls
    assert {"execute", "first", "select"} <= calls, calls


# ------------------------------------------------------------------ 四跳的入口顺序


def _handle_function(path: Path) -> ast.FunctionDef:
    """取出 `build_*_handler` 里面那个 `handle`。

    按名字取而不是按「唯一的嵌套函数」取：将来同一文件里再出现别的内层函数时，位置猜测会
    把清点指到错的那一份上，而红话说的是「没调它」——那种红会让人去改对的那一处。
    """
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.FunctionDef) and node.name == "handle":
            return node
    raise AssertionError(f"{path.name} 里找不到 handle()")


def _call_lines(func: ast.FunctionDef) -> dict[str, int]:
    """`{被调名: 最早出现那一行的行号}`。只收 Name 调用——四跳的重活全是模块级函数。"""
    found: dict[str, int] = {}
    for node in ast.walk(func):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            found.setdefault(node.func.id, node.lineno)
    return found


def test_the_worker_dir_has_no_hop_file_we_have_not_adjudicated() -> None:
    """hop 文件的集合闭合：清点表 + 豁免表必须逐字等于 `workers/hop_*.py`。

    这条是整个清点的承重墙。少了它，新增一份 `hop_new.py` 会在**四跳都红**那条用例里隐身
    ——`for name in COST_BEARING_HOPS` 只跑已知名单，新文件谁也不问。有了它，加一跳当天就红，
    逼作者裁一次「这一跳起跑前该不该问墓碑」，并把答案写进上面两张表之一。
    """
    on_disk = {path.name for path in _HOP_DIR.glob("hop_*.py")}

    assert on_disk == set(COST_BEARING_HOPS) | set(EXEMPT_HOPS), sorted(on_disk)


@pytest.mark.parametrize("file_name", sorted(COST_BEARING_HOPS))
def test_each_cost_bearing_hop_asks_before_it_starts_paying(file_name: str) -> None:
    """四跳各自：调了 `require_document_alive`，且**排在烧钱那一步之前**。

    两件事各挡一半。只断「调了」，把判定挪到 `load_raw` 之后照样绿——而「已删文档不该再花这趟」
    正是这句话的全部内容；只断先后，四跳里少一跳没调也看不出来。所以一次比两个行号。

    四跳的靶子成本差着量级（PARSE 一趟几十 MiB 下载、CHUNK 一次 IR 回读、EMBED 整版 embedding、
    INDEX 一次对外可见的激活写），这也是「每跳各调一次」而不是「只在入口调一次」的理由——
    同一条判据，四种不同的钱。
    """
    calls = _call_lines(_handle_function(_HOP_DIR / file_name))

    assert "require_document_alive" in calls, sorted(calls)
    expensive = COST_BEARING_HOPS[file_name]
    assert expensive in calls, f"{file_name} 里读不到 {expensive}()——靶子改名了，清点要跟着改"
    assert calls["require_document_alive"] < calls[expensive], (
        f"{file_name}: 判定排在 {expensive}() 之后，已删文档仍会花掉这一趟"
    )


def test_the_acl_hop_still_does_not_ask_and_says_why() -> None:
    """豁免那一格：`hop_acl.py` 没有入口判定，且这一格要能认出「它其实还在跑重活」。

    写成断言而不是留一句注释，是因为「接受的代价」如果没有形状，下一轮就会有人顺手补上那行调用
    并以为自己在修 bug。补它挡不住任何错（materialize 已经 fail-closed），只是把一次 409
    提前，而提前之后的话术变成 `job_document_deleted`——那一族的读数会与 ACL 的自愈合语义混起来。

    正对照：`materialize_document_acl` 确实在 handle 里被调用，证明我读的是对的那份函数，
    而不是「文件里找不到 handle」那种假绿。
    """
    calls = _call_lines(_handle_function(_HOP_DIR / "hop_acl.py"))

    assert "require_document_alive" not in calls, EXEMPT_HOPS["hop_acl.py"]
    assert "materialize_document_acl" in calls, sorted(calls)


# ------------------------------------------------------- 整条 runner 通路：一轮就判死


@dataclass(frozen=True, slots=True)
class _Seeded:
    tenant_id: int
    document_id: int
    version_id: int
    job_id: int


def _seed_pending_parse(session: Session, storage: _StubStorage) -> _Seeded:
    """按受理层的真实形状种一篇「原件已在桶里、PARSE 待跑」的文档。

    位置三列取 `store_raw` 的真产物而不是手写摘要：若「桶里那坨字节的 sha256 就是列里记的」
    这个前提是编的，`load_raw` 一验就炸，那正对照那一格红的就不是它想红的地方。
    末尾清空调用记录——本族断的是 handler 自己发了哪几回，种子那次 put 不算。
    """
    tenant = make_tenant(session, slug="tomb-runner")
    kb = make_kb(session, tenant)
    document = make_document(session, tenant, kb, file_name=FILE_NAME, mime_type=MIME_TYPE)
    location = store_raw(
        storage,
        payload=RAW,
        bucket=BUCKET,
        tenant_id=int(tenant.id),
        document_id=int(document.id),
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
    version = make_version(session, tenant, document, status=VersionStatus.PARSING)
    job = enqueue(
        session,
        tenant_id=int(tenant.id),
        kind=JobKind.PARSE,
        document_id=int(document.id),
        version_id=int(version.id),
        dedupe_key="tomb-parse-1",
    )
    session.flush()
    storage.calls.clear()
    return _Seeded(
        tenant_id=int(tenant.id),
        document_id=int(document.id),
        version_id=int(version.id),
        job_id=int(job.id),
    )


def _parse_handlers(storage: _StubStorage) -> dict[JobKind, Any]:
    """注册点怎么拼这一格，这里就怎么拼（同 `test_workers_parse.py::parse_handler`）。"""
    return {
        JobKind.PARSE: build_parse_handler(
            client=storage, bucket=BUCKET, limits=PARSE_LIMITS, on_drift=None
        )
    }


def _ir_key(session: Session, version_id: int) -> Any:
    """窄读 `document_version.ir_object_key`——「这一跳有没有真的把 IR 写住」的唯一证据。

    `VersionStatus` 没有 `PARSED` 档，所以「解析完了」的唯一证据就是这一列非空
    （`rules/workers.md` PARSE 第 1 条）。
    不整实体读：`status` 是 `enum_column`（规矩 11）。
    """
    return session.execute(
        select(DocumentVersion.ir_object_key).where(DocumentVersion.id == version_id)
    ).scalar_one()


def _job_columns(session: Session, job_id: int) -> tuple[str, int, Any, Any]:
    """读回 `(status, attempts, finished_at, last_error)`，枚举列走 `cast`（规矩 11）。

    与 `test_workers_parse.py::job_row` 同一读法：这里想断的恰是「写成了哪一档」，
    整实体读会在值落在成员外时先炸在行加载上。
    """
    row = session.execute(
        select(
            cast(IngestJob.status, String()),
            IngestJob.attempts,
            IngestJob.finished_at,
            IngestJob.last_error,
        ).where(IngestJob.id == job_id)
    ).one()
    return str(row[0]), int(row[1]), row[2], row[3]


def _kinds(session: Session, tenant_id: int) -> list[str]:
    """本租户全部的作业 kind，按 id 升序。「没有排下一跳」在这里就是列表不再变长。"""
    rows = session.execute(
        select(cast(IngestJob.kind, String()))
        .where(IngestJob.tenant_id == tenant_id)
        .order_by(IngestJob.id)
    ).scalars()
    return [str(value) for value in rows]


def test_a_deleted_document_is_rejected_on_the_first_round(db_session: Session) -> None:
    """跑通整条 runner 通路：墓碑在 → 第一轮 `rejected`、一颗 embedding 与一趟下载都不烧。

    这一格要的是**只有 run_once 才给得出**的四件事，替身级直调 handler 一件都证不了：

    1. 终态是 `rejected` 而不是 `pending` / `failed`——即 `abandon` 那条永久通道真的接上了
       （`_is_permanent` 读的是错误类，不是状态码）；
    2. `attempts` 停在 1：没有白烧 `max_attempts` 那三轮；
    3. `last_error` 以 `JobDocumentDeletedError:` 开头——运维据此能与 `ParseFailedError` 一类
       内容错误分开（规矩 10：两种死法在这一列上也不许互相顶替）；
    4. 桶里一次调用都没发、下一跳一条都没排出。前者由 `storage.calls` 读，后者由**全表 kind
       清单**读：不看条数而看点名，「排了一条别的 kind」这种写歪同样躲不过。
    """
    storage = _StubStorage()
    seeded = _seed_pending_parse(db_session, storage)
    _tombstone(db_session, seeded.document_id)

    results = run_once(
        db_session,
        worker_id=WORKER,
        now=T0,
        handlers=_parse_handlers(storage),
    )

    status, attempts, finished_at, last_error = _job_columns(db_session, seeded.job_id)
    assert [r.settled_as for r in results] == [JobStatus.REJECTED]
    assert results[0].succeeded is False
    assert isinstance(results[0].error, JobDocumentDeletedError)
    assert (status, attempts, finished_at) == (JobStatus.REJECTED.value, 1, T0)
    assert last_error is not None and last_error.startswith("JobDocumentDeletedError:")
    assert storage.names() == [], storage.names()
    assert _kinds(db_session, seeded.tenant_id) == [JobKind.PARSE.value]
    # 版本行的内容列一个字节都没被碰：判定排在读字节之前，所以「回滚兜着」不是这里的解释
    assert _ir_key(db_session, seeded.version_id) is None


def test_the_same_world_without_a_tombstone_still_parses(db_session: Session) -> None:
    """正对照：同一套种子、只把墓碑撤掉，这一跳就跑完了并排出 CHUNK。

    上一条里的 `storage.names() == []`、「kind 清单只有 parse」与「`ir_object_key` 仍空」
    全依赖这一格才不是装饰——若种子本身就有问题（位置列没落住、档位不对），那三条会一起绿，
    读起来像冻结生效了。
    """
    storage = _StubStorage()
    seeded = _seed_pending_parse(db_session, storage)

    results = run_once(
        db_session,
        worker_id=WORKER,
        now=T0,
        handlers=_parse_handlers(storage),
    )

    assert len(results) == 1, results
    assert results[0].error is None, results[0].error
    assert [r.settled_as for r in results] == [JobStatus.SUCCEEDED]
    assert "get_object" in storage.names(), storage.names()
    assert _kinds(db_session, seeded.tenant_id) == [JobKind.PARSE.value, JobKind.CHUNK.value]
    assert _job_columns(db_session, seeded.job_id)[0] == JobStatus.SUCCEEDED.value
    assert _ir_key(db_session, seeded.version_id) is not None
