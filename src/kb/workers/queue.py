"""幂等入队：写一条 `ingest_job`，键撞了就返回既有那条。

模块叫 `queue.py` 而函数叫 `enqueue`：如果模块也叫 `enqueue.py`，`__init__` 里的
`from .enqueue import enqueue` 会让 `kb.workers.enqueue` 指向函数而不是子模块，
既难读也没法 monkeypatch（本模块那条「抢先写入」的用例需要）。

幂等靠 `(tenant_id, dedupe_key)` 上的 UNIQUE 索引，实现是「先查再写 + 撞了就回读」两段。
为什么要两段：

- 只有先查：`SELECT` 与 `INSERT` 之间被另一个 worker 插入同一个键，就会撞成
  `IntegrityError`——一个 500，而「重复点导入」是常态路径。
- 只有后写（靠异常）：每一次重复入队都要先失败一次事务，SQLite 上还要靠存盘点救外层事务，
  正常路径反而比异常路径贵。

两段合起来才既快又不炸。存盘点（`begin_nested`）是关键：少了它，那次失败的 INSERT 会把
外层事务一起报废（PostgreSQL 语义在 SQLAlchemy 里同样按嵌套事务处理），调用方的其余工作
跟着 500。

`dedupe_key=None` 的行**不参与幂等**，这是数据库事实不是设计缺口：MySQL 的 UNIQUE 允许任意
多个 NULL 并存，所以「无键」等于「每次都新建」。真需要幂等的入队必须显式给键。另有一条
Python 侧的坑：SQLAlchemy 把 `col == None` 重写成 `col IS NULL`，所以「按键查既有行」只要
不提前返回，就会命中**任意一条**无键行、把入队变成空操作——表现是「提交成功但永远没人跑」。

**键的作用域是本租户，不是全库。** 唯一索引带 tenant_id（`db/models/job.py` 的
`uq_*_tenant_dedupe_key`，0003 之前是全局唯一），前置查询也因此必须带同一个谓词——只按 key
查会让 B 租户取回 A 租户那一行。两个方向都错：全局唯一把跨租户存在性做成可探测的，而带 tenant
的谓词配全局索引又会让 B 撞成 `IntegrityError`。这一族与 `_require_target` 是同一条规矩。

键的取值还有一个跨引擎的差异要记着：MySQL 侧是 `utf8mb4_0900_ai_ci`（已实测 `'a'='A'` 为真），
所以 `parse-1` 与 `PARSE-1` 在真库上是**同一个键**，而在测试用的 SQLite（BINARY 排序）上不是。
因此键应当由整数 id 与枚举 value 拼出来（`f"parse-{version_id}"`），不要把原始文件名当键——
换个大小写就重复排队，而这条差异在本地测试里看不出来。
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..db.models import Document, DocumentVersion, IngestJob
from ..db.models.enums import JobKind
from ..db.models.job import DEFAULT_MAX_ATTEMPTS
from .checks import require_naive_utc, require_positive_id
from .errors import JobStateError
from .payload import copy_payload

__all__ = ["enqueue"]

#: 对齐 `db/models/job.py` 里 `IngestJob.dedupe_key` 的 `String(128)`（不写行号：它会自己烂，
#: 列名不会。比对用例见 `tests/test_workers_claim.py`）
DEDUPE_KEY_MAX_LENGTH = 128


def _require_kind(kind: object) -> JobKind:
    if isinstance(kind, JobKind):
        return kind
    try:
        return JobKind(kind)  # type: ignore[arg-type]
    except ValueError as exc:
        raise ValueError(f"kind 必须是 JobKind 或其 value（收到 {kind!r}）") from exc


def _require_dedupe_key(value: object) -> str | None:
    """None 合法（不参与幂等）；给了就必须是 strip 后非空且不超列宽的串。

    空白串要拒：它是一个「合法能落库但语义为空」的键，所有传了空串的请求会共用同一条 job，
    表现为「导入按钮第二次起就没反应」。
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"dedupe_key 必须是字符串或 None（收到 {type(value).__name__}）")
    key = value.strip()
    if not key:
        raise ValueError("dedupe_key 不能为空白；不需要幂等就显式传 None")
    if len(key) > DEDUPE_KEY_MAX_LENGTH:
        raise ValueError(
            f"dedupe_key 超过列宽 {DEDUPE_KEY_MAX_LENGTH} 字符（收到 {len(key)} 字符）"
        )
    return key


def _require_optional_id(name: str, value: object) -> int | None:
    return None if value is None else require_positive_id(name, value)


def _find_by_dedupe_key(session: Session, tenant_id: int, key: str) -> IngestJob | None:
    """按 (租户, 键) 取既有行。单独成函数是为了让「查到了但紧接着被别人抢先」这条竞态可测。

    `tenant_id` 必须进谓词，与 `db/models/job.py` 上那条 `uq_*_tenant_dedupe_key` 是同一件事
    的两半：列上只按 key 唯一 / 谓词只按 key 查，两者任缺其一，B 租户就能凭一个猜得到的键
    （`parse-7`）取回 A 租户的行——B 的入队成了空操作（返回 200 却永远没人跑），A 的行则会被
    B 侧的 worker 领走、拿 A 的 payload 与 version_id 执行。`_require_target` 早就写了同一条
    口径：「租户条件必须带在谓词里而不是取回来再比」。
    """
    return session.scalars(
        select(IngestJob)
        .where(IngestJob.tenant_id == tenant_id, IngestJob.dedupe_key == key)
        .limit(1)
    ).first()


def _require_target(
    session: Session,
    tenant_id: int,
    document_id: int | None,
    version_id: int | None,
) -> None:
    """`document_id` / `version_id` 给了就必须在本租户下真的存在，且两者互相对得上。

    不挡会怎样：`ingest_job` 这两列是真外键，编错的 id 撞成 `IntegrityError`——一个 500，
    文案是 MySQL 的 1452/1216，而事实只是「调用方传了个不存在的版本」。与
    `services/indexing/chunks.py: _require_version` 同一条判断：**两侧不一致是 409**，
    要修的是持着错 id 的那一侧。worker 里 500 的形状尤其贵，因为它看起来像内部故障，
    没人会往「入队 API 收了一个已经删掉的 version_id」上想。

    租户条件必须带在谓词里而不是取回来再比：不带就是把跨租户存在性做成了可探测的。
    """
    if document_id is not None:
        hit = session.scalar(
            select(Document.id).where(Document.id == document_id, Document.tenant_id == tenant_id)
        )
        if hit is None:
            raise JobStateError(
                f"入队引用的 document {document_id} 在租户 {tenant_id} 下不存在",
                detail={"document_id": document_id, "tenant_id": tenant_id},
            )
    if version_id is None:
        return
    row = session.execute(
        select(DocumentVersion.id, DocumentVersion.document_id).where(
            DocumentVersion.id == version_id, DocumentVersion.tenant_id == tenant_id
        )
    ).first()
    if row is None:
        raise JobStateError(
            f"入队引用的 version {version_id} 在租户 {tenant_id} 下不存在",
            detail={"version_id": version_id, "tenant_id": tenant_id},
        )
    if document_id is not None and row[1] != document_id:
        raise JobStateError(
            f"version {version_id} 不属于 document {document_id}，入队两侧对不上",
            detail={"version_id": version_id, "document_id": document_id},
        )


def enqueue(
    session: Session,
    *,
    tenant_id: int,
    kind: JobKind,
    dedupe_key: str | None = None,
    payload: Mapping[str, object] | None = None,
    document_id: int | None = None,
    version_id: int | None = None,
    run_after: datetime | None = None,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
) -> IngestJob:
    """排一条入库任务，按 (`tenant_id`, `dedupe_key`) 幂等。返回既有行或新建行（附 id）。

    只 `flush` 不 `commit`：入队通常与「落 version 行」「记审计」在同一个 unit of work 里，
    这一层提交会把上层的原子性拆掉。

    `run_after=None` 是「立刻可跑」的形状，也是列默认值；`claim` 的谓词专门带了
    `OR run_after IS NULL` 分支，两者要一起改，别只动一侧。

    `document_id` / `version_id` 是真外键，给了就要在本租户下存在且互相对得上，否则
    `JobStateError`（409）——不挡就会撞成 `IntegrityError` 那个 500，见 `_require_target`。
    """
    tenant = require_positive_id("tenant_id", tenant_id)
    job_kind = _require_kind(kind)
    key = _require_dedupe_key(dedupe_key)
    document = _require_optional_id("document_id", document_id)
    version = _require_optional_id("version_id", version_id)
    if max_attempts < 1:
        raise ValueError(f"max_attempts 必须 >= 1（收到 {max_attempts}）")
    if run_after is not None:
        require_naive_utc(run_after, "run_after")
    _require_target(session, tenant, document, version)

    if key is None:
        # 无键即不幂等：不能让 `dedupe_key == None` 变成 `IS NULL` 去匹配别人
        return _insert(
            session, tenant, job_kind, None, payload, document, version, run_after, max_attempts
        )

    existing = _find_by_dedupe_key(session, tenant, key)
    if existing is not None:
        return existing
    try:
        return _insert(
            session, tenant, job_kind, key, payload, document, version, run_after, max_attempts
        )
    except IntegrityError:
        # 前置查询与写入之间被抢先：回读那一条，不抛 500，也不覆盖既有行的 payload/kind
        loser = _find_by_dedupe_key(session, tenant, key)
        if loser is None:
            raise
        return loser


def _insert(
    session: Session,
    tenant_id: int,
    kind: JobKind,
    dedupe_key: str | None,
    payload: Mapping[str, object] | None,
    document_id: int | None,
    version_id: int | None,
    run_after: datetime | None,
    max_attempts: int,
) -> IngestJob:
    """在存盘点里建行：撞了唯一索引只废掉这一次 INSERT，外层事务继续可用。"""
    job = IngestJob(
        tenant_id=tenant_id,
        kind=kind,
        # 深拷贝：调用方之后再改它那个 dict（含**内层** list / dict）改不到这一行。
        # 浅拷贝只隔开顶层，内层还是同一个对象——而 JSON 列没有变更跟踪，改动既不落库也不报错。
        payload=copy_payload(payload),
        dedupe_key=dedupe_key,
        document_id=document_id,
        version_id=version_id,
        run_after=run_after,
        max_attempts=max_attempts,
    )
    try:
        with session.begin_nested():
            session.add(job)
            session.flush()
    except IntegrityError:
        # 被存盘点回滚掉的对象不能留在 session 里，否则下一次 flush 会把它再插一遍
        if job in session:
            session.expunge(job)
        raise
    return job
