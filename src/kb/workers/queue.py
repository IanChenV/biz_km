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

**`request_id`（0010 起）走的是相反的方向：它是关联键，不参与任何判定。** 三条只在入队这层成立：

- **幂等命中时不覆盖既有行那一格的值**，与既有的「不覆盖 payload/kind」同批、同一条理由。
  那一列记的是「**第一次**排起这条作业的那一发请求」，不是「最后一次撞上这个键的请求」。
  覆盖的坏法不是报错而是**归因易主**：用户点了两次导入，第二次把 id 换成自己的，于是第一次
  那一发请求在库里再没有指向这条作业的坐标，而它的日志里明明白白写着「已受理」（规矩 10 的同族：
  两类事实不许互相顶替）。三段返回路径（无键新建 / 命中既有 / 抢先回读）**都不写库**，
  钉它的是 `tests/test_workers_queue_request_id.py`。
- **宽度与空白在这一层挡，但它是第二道而不是第一道。** 真值在 `main.py:_resolve_request_id`
  （先验形再用作关联键，不合格**整体丢弃并自生成**，故经 `ActorContext` 下来的串必然合法且
  非空）与 `services/agent/context.py`（构造期挡宽度）。这里的守卫挡的是**绕开那两道的调用方**：
  worker 四跳继承的是库里上游那一行的值，那条行可能来自 0010 之前的写入或库外脚本。
  坏形状抛裸 `ValueError`（规矩 21：是我方装配错了 ⇒ 500 + 日志），**不翻译成新错误码**——
  入队没有「客户端该改参数」这一支。
- **`None` 是合法值而不是缺省占位**，且它有两类成因（0010 口径 3）：迁移前的历史行继承链，
  以及**压根没有请求上下文的入队**（常驻 worker 自己排的第一跳、运维脚本）。所以读端不许把它
  折成空串，本层也不许给它任何兜底（`or uuid4()` 这类「顺手补一个」会把「没有请求」说成
  「有一个我们造的请求」）。
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..db.models import Document, DocumentVersion, IngestJob
from ..db.models.enums import JobKind
from ..db.models.job import DEFAULT_MAX_ATTEMPTS, REQUEST_ID_MAX_LENGTH
from .checks import require_naive_utc, require_positive_id
from .errors import JobStateError
from .payload import copy_payload

__all__ = ["enqueue"]

#: 对齐 `db/models/job.py` 里 `IngestJob.dedupe_key` 的 `String(128)`（不写行号：它会自己烂，
#: 列名不会。比对用例见 `tests/test_workers_claim.py`）
DEDUPE_KEY_MAX_LENGTH = 128

#: `request_id` 的列宽**直接 import** 模型侧那一枚，不在本层再抄一个 64。与上面那枚不对称是
#: 有意的：`DEDUPE_KEY_MAX_LENGTH` 的列宽与模型同文件相邻，抄一份只是省一次 import；而
#: `request_id` 的宽度在 `db/models/job.py` 里已经是**第二处**按数值复制（真值在
#: `services/agent/context.py:REQUEST_ID_MAX_CHARS`），本层再抄就是第三处，三处自洽的读数比
#: 两处更难查。`workers/**` 可以 import `db/models/**`（`enqueue` 本来就构造 `IngestJob`）。
#: 反射闸在 `tests/test_agent_context.py::test_the_local_constant_matches_the_column_width`。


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


def _require_request_id(value: object) -> str | None:
    """None 合法（没有请求上下文，或上游那一行本来就没有）；给了就必须是装得下的非空白串。

    **不做 strip**，与 `main.py:_resolve_request_id` 同一条取向：关联 id 是不透明串，归一化要
    新答一个问题（「去掉的空格算不算字符」），而入口那道闸对带空白的值直接换我们自己的 id。
    这里若 strip，就会出现「HTTP 侧带空白的头被丢弃并自生成，而经 worker 继承下来的带空白串
    被落库」两种写法进同一列。

    空白串要拒的理由与 `_require_dedupe_key` 同形但后果不同：空串在库里是一枚**能按等值匹配上
    所有空串作业**的关联键，于是「没有请求」与「有一枚空请求 id」两批不相干的作业会被一次
    `WHERE` 一起找回——比键脏更糟，因为它把两类事实并成了一类。

    （本句此前还带着一个括号，断言 `''` 在 `utf8mb4_0900_ai_ci` 下与若干空白写法同值——
    2026-12-24 在真 MySQL 8.4 上现量**否证**：NO PAD 不折尾部空格，
    `'' = ' '`、`'' = '\t'`、`' ' = '  '` 逐条为假，三行各只匹配自己（原文与否证读数在
    `docs/progress/p8-round3.md` 格 49 §7，不在这里复举——复举会让那一节 own 的那条 src 侧
    零命中判据抓到它自己要排除的东西）。所以空白写法的坏法是
    **相反**那一种：它们在库里是三个互不相等的值而在人眼里同形，于是同一件「其实没有请求」的事实
    被拆成并排几档、每一档都能被等值单独找回。拒它的裁决不变，变的是理由。）

    超宽要拒而不是截断：`_resolve_request_id` 的 docstring 已把那条理由写过一遍（截断让两个
    客户端带同一长前缀的请求在关联键上并成一行，且没有任何地方说「这是截断出来的」）。
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"request_id 必须是字符串或 None（收到 {type(value).__name__}）")
    if not value.strip():
        raise ValueError("request_id 不能为空白；没有请求上下文就显式传 None")
    if len(value) > REQUEST_ID_MAX_LENGTH:
        # 不回显内容也不回显长度之外的片段：那一串可能来自上游头，是外部可控字节
        raise ValueError(
            f"request_id 超过列宽 {REQUEST_ID_MAX_LENGTH} 个字符，装不进 ingest_job.request_id"
        )
    return value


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
    request_id: str | None = None,
) -> IngestJob:
    """排一条入库任务，按 (`tenant_id`, `dedupe_key`) 幂等。返回既有行或新建行（附 id）。

    `request_id` 是「哪一发请求排起了它」（0010 起的列）。**只在真正新建那一行时写**：
    命中既有键就返回既有那一行而**不覆盖它的 request_id**，抢先回读那一支同理。这是判定不是省事——
    「最后一次撞键的请求」顶掉「第一次排它的请求」会让第一次那发请求的日志指向一条库里不认识它的
    作业，而那正是本列唯一的用途。理由与既有那句「不覆盖 payload / kind」逐字同族，
    三条返回路径各有用例（`tests/test_workers_queue_request_id.py`）。
    守卫与「为什么不在这里兜底生成一个 uuid」在 `_require_request_id`。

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
    request = _require_request_id(request_id)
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
            session,
            tenant,
            job_kind,
            None,
            payload,
            document,
            version,
            run_after,
            max_attempts,
            request,
        )

    existing = _find_by_dedupe_key(session, tenant, key)
    if existing is not None:
        # 命中即返回，**连 request_id 一起不动**——那条行属于排起它的第一发请求
        return existing
    try:
        return _insert(
            session,
            tenant,
            job_kind,
            key,
            payload,
            document,
            version,
            run_after,
            max_attempts,
            request,
        )
    except IntegrityError:
        # 前置查询与写入之间被抢先：回读那一条，不抛 500，也不覆盖既有行的 payload/kind/request_id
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
    request_id: str | None,
) -> IngestJob:
    """在存盘点里建行：撞了唯一索引只废掉这一次 INSERT，外层事务继续可用。

    `request_id` 只在这里写——**新建支是唯一会碰那一列的路径**（`enqueue` 的另两条返回路径直接
    交回既有行）。它是唯一一个「由调用方给而本层不兜底」的列：传 None 就落 NULL，
    不生成、不截断、不 strip（三种兜底各会把「没有请求」说成「有一个我们造的请求」）。
    """
    job = IngestJob(
        tenant_id=tenant_id,
        kind=kind,
        # 深拷贝：调用方之后再改它那个 dict（含**内层** list / dict）改不到这一行。
        # 浅拷贝只隔开顶层，内层还是同一个对象——而 JSON 列没有变更跟踪，改动既不落库也不报错。
        payload=copy_payload(payload),
        dedupe_key=dedupe_key,
        request_id=request_id,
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
