"""三个真实 handler：`JobKind.PARSE` → 解析落 IR，`JobKind.EMBED` → `vectorize_version`，
`JobKind.ACL_RECOMPUTE` → 主体集同步。

本模块是「job 行」与「服务层」之间那道接缝的样板形状，六条口径都落成代码而不只是注释：

1. **业务事实取自库，不取自 payload。** 领取快照是**排队那一刻**的意图，而 parse → chunk →
   embed 之间分块可能被重切、授权可能被改、正文可能被编辑。拿快照当事实的 handler 会把一个
   已经不存在的计划跑完。三个 handler 都只从 `job` 取坐标（PARSE 与 EMBED 用 tenant / document /
   version，ACL_RECOMPUTE 只用 tenant / document），其余一律现读库与索引。
2. **不 commit、不 rollback。** 一条 job 的原子单位在 `runner.run_once` 里（领取一处、结算
   一处），handler 的业务写入要与它的结算一起落住。自己提交会把同批别的 job 尚未结算的写入
   一起落掉；配额由 `tests/test_workers_claim.py::_TRANSACTION_QUOTA` 的默认 `(0, 0)` 钉着
   ——新文件不在这张表里，加一处提交就红。
3. **不 import Settings。** 把配置翻成标量是注册点（P6 的入口脚本）的事，`workers/` 全域禁
   这一条（按 AST 扫 import）。因此 `build_embed_handler` 收的是 `collection` /
   `embedding_model` / `embedding_dim` / `retry`，不是 `settings`。副作用是好的：handler 在
   没有配置文件的环境里就能被测试驱动。
4. **payload 只用于对账留痕，不参与判定。** `expected_chunks` 与库里现数不符**不改变结果**——
   那正是一次合法重切该有的样子，拿它当闸门会让每次重切都白烧 `max_attempts`。`trigger`
   同理：ACL_RECOMPUTE 该做什么与它因哪个触发点排起来**无关**（那是一次自愈合投影），
   缺键或坏值只发一条痕。留痕走注入的 `on_drift`，本模块不 import `logging`（与 `loop.py`
   同一取舍：日志去向属于进程，不属于可测内核），没接观察者就等于不记，也就不会有人在
   handler 里 `print`。
5. **两个 `on_report` 的实参由 `core/observability.py:sink_for` 造，不在这里现写闭包。**
   EMBED 那侧收 `BatchReport` → `embed_batch` 事件，ACL_RECOMPUTE 那侧收 `AclSyncResult` →
   `acl_sync` 事件。名字绑在工厂那一刻（不是发射点重抄）的理由、以及「为什么这两个位置
   不接受随手写的回调」都写在 `sink_for` 与 `complete.py:recorded` 里。注册点（P6 入口脚本）
   接上之前，这两个缝与 `dispatch_acl_change` 一样**零生产调用方**——本轮交付的是量具，
   不是已经在响的读数。PARSE 只有 `on_drift` 而没有 `on_report`：它不跨批、没有需要逐次记账的
   上游调用，解析结果的度量属后台统计（P6 的报表侧），不属作业链的事件账。
6. **状态推进由「这一跳的出口」决定，不由「这一跳跑完了」决定。** `TRANSITIONS` 里 PARSE 的
   出口集只有 PARSING（自环），于是 `build_parse_handler` 一个状态字节都不写——「解析完了」写成
   `ir_object_key IS NOT NULL`。不让它顺手加一档 `PARSED` 的理由是形状而非省事：状态列与内容列
   各拿一半真值时，两边的不合上没有任何判据能看出来，而那次不合上恰好长得像「解析还在跑」。
   代价（后台读 PARSING 分不清没解析与等着分块）与另两处时间戳的口径一起记进
   `docs/progress.md` 的有损清单。同一跳另一处不省事的选择：**写完回读判定，不信 rowcount**
   （规矩 12），且两支分开 reason——并发把档位推走与这一行被别处占据是两个动作，合成一条痕就
   不知道该等一等还是去查谁写了表。同一跳的顺序还有一笔账要认：IR 是先 `store_ir` 落桶、再由那条
   UPDATE 占位，所以回读否决（或 UPDATE 之后任何失败）回滚的是 MySQL，**桶里那个对象不回滚**。
   key 是确定的（`ir/{tenant}/{document}/{version}/ir.json`），重放覆盖同一个对象，因此正常路径
   不留孤儿；被 `rejected` 判死之后再没有重放，那个对象就永久留着而没人引用——受理侧的补偿
   （`intake._compensate`）只覆盖原件，不覆盖这一跳。

两条要知道的边界，别当成接线遗漏（第一条是真缺口，第二条是刻意不接）：

- **`document_acl` 的生产者已经交付，但还没有人调用它。** 物化（`services/acl/materialize.py`）、
  索引半边（`services/indexing/acl_sync.py`）、handler（本模块）与派发（`workers/dispatch.py`）
  都在了，缺的是**入口**：P6 的授权 REST 与 P7 的通讯录回调必须调 `dispatch_acl_change`。
  在那之前生产里跑 EMBED，读不到物化主体仍是 409「文档 N 没有物化主体，无法同步索引权限」——
  那**不是** embedding 服务坏了，是没人派发。
- **永久失败的判死通道已经在了，但只有 PARSE 真走它。** `settle.abandon` +
  `runner._is_permanent` 让带 `AppError.is_permanent` 的失败第一轮就落 `rejected`（见
  `core/errors.py:PermanentFailureError` 为什么不能按状态码划）。`tests/test_workers_parse.py`
  是这条通道第一次由真实内容错误驱动（`parsing` 的 `UnsupportedFormatError` 等六条带标记）；
  另两个 handler 抛的 409 绝大多数**仍然该重试**：「文档 N 没有物化主体」等的是
  `dispatch_acl_change` 补上那一行，是派发时序，不是内容非法——把它挂上永久标记会把一个
  自愈合投影变成一个工单。`RawIntegrityError` 也刻意**不带**标记：摘要不符多半是对象被覆盖或
  桶被清，重传能修好。
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import String, cast, select, type_coerce, update
from sqlalchemy.orm import Session

from ..db.models import Document, DocumentVersion
from ..db.models.common import utc_now
from ..db.models.enums import VersionStatus
from ..llm.embeddings import BatchReport, Embedder
from ..llm.policy import RetryPolicy
from ..services.acl import AclTrigger, Materialization, materialize_document_acl
from ..services.indexing import (
    AclSyncOutcome,
    AclSyncResult,
    VectorWriteResult,
    VectorWriteTarget,
    sync_document_principals,
    vectorize_version,
)
from ..services.ingest.states import StateConflictError, StatusWriter, entry_states, require_entry
from ..services.parsing import (
    IrDigest,
    ParsedDocument,
    ParseLimits,
    digest_document,
    parse_document,
)
from ..services.storage import IrLocation, ObjectStorage, RawLocation, load_raw, store_ir
from .claim import ClaimedJob
from .dispatch import TRIGGER_PAYLOAD_KEY
from .errors import JobStateError
from .runner import JobHandler

if TYPE_CHECKING:
    from pymilvus import MilvusClient

    from ..llm.breaker import CircuitBreaker

__all__ = [
    "EXPECTED_CHUNKS_KEY",
    "build_acl_recompute_handler",
    "build_embed_handler",
    "build_parse_handler",
]

#: `payload` 里可选的对账键：入队那一刻的版本分块数。今天没有生产者（入队点属 P6），
#: 键名写在这里是为了让「谁负责写它」有一个可以指的地方，而不是散落在注释里。
EXPECTED_CHUNKS_KEY = "expected_chunks"

#: `on_drift` 的留痕原因。写成常量：这是给人读也给人比的字符串，散着写迟早各自改一次。
#: 前两条属 EMBED，中间三条属 ACL_RECOMPUTE，最后两条属 PARSE。
_REASON_NOT_AN_INTEGER = "payload 里的 expected_chunks 不是整数"
_REASON_COUNT_MISMATCH = "排队快照的分块数与库里现数不符（多半是中间重切过一次）"
_REASON_TRIGGER_MISSING = "payload 缺 trigger 键（ACL_RECOMPUTE 由 dispatch_acl_change 排，必带）"
_REASON_TRIGGER_UNKNOWN = "payload 里的 trigger 不是已知的触发点（多半有人绕过 dispatch 直接写表）"
_REASON_INDEX_UNTOUCHED = "MySQL 主体集有改动而索引侧一行都没碰（集合未建，或该文档尚无索引行）"
_REASON_REPARSE = "同一版本被重解析出不同的 IR（旧向量按正文摘要判是否可复用）"
_REASON_PARSE_WARNINGS = "解析成功但带告警（有损面随 IR 落库，后台要能回答「这篇少了什么」）"

#: 判为「索引侧一行都没碰」的两个 outcome。
#:
#: 不含 `EMPTIED`：那一支真发出了 `delete_by_document`，只是回包形状让
#: `deleted_index_rows` 恒为 0（`AclSyncResult` 明写「这个数不是证据」）——按计数判会让每次
#: 合法的摘除都被留痕一次。不含 `ALREADY_CURRENT`：那一支读到了行且版本已对齐，是重放的
#: 正常形状。用枚举成员而不是字符串比较：改名会在这里就红，而不是让留痕静默不再发出。
_INDEX_UNTOUCHED: frozenset[AclSyncOutcome] = frozenset(
    {AclSyncOutcome.INDEX_ABSENT, AclSyncOutcome.NOTHING_INDEXED}
)


def build_embed_handler(
    *,
    client: MilvusClient,
    embedder: Embedder,
    retry: RetryPolicy,
    collection: str,
    embedding_model: str,
    embedding_dim: int,
    clock: Callable[[], datetime] = utc_now,
    breaker: CircuitBreaker | None = None,
    sleeper: Callable[[float], None] = time.sleep,
    on_report: Callable[[BatchReport], None] | None = None,
    on_drift: Callable[[Mapping[str, object]], None] | None = None,
) -> JobHandler:
    """装出一个 EMBED handler。标量由注册点从配置翻出来，这里不碰 Settings。

    `collection / embedding_model / embedding_dim` 与 `embedder.spec` **刻意重复**：前两者是
    「写进索引的那一行声明自己是谁」（决定 `embedding_model` 列与 `dense` 的维度），后者是
    embedder 的自述。对账点在 `vectorize.py` 口径 2，排在第一次 RPC 之前。把 spec 当唯一来源
    看起来更省，但那道防线就没有对照物了——它挡的正是「声明 v3、向量却是另一个模型算的」那种
    不报错、只让召回静默变差的行。

    `retry` / `sleeper` / `breaker` / `on_report` 一路透传给 `embed_batch`：失败控制只有一个
    入口（CLAUDE.md「模型失败控制只有一个入口」），本层不自己写重试环。`sleeper` 是给测试的
    注入口，生产留默认。`clock` 给的必须是 naive UTC——写的是 `document_version.indexed_at`，
    与租约同一套时钟口径；传了 aware 的会在 `vectorize_version` 入口以 `ValueError` 拒掉。
    """

    def handle(session: Session, job: ClaimedJob) -> None:
        version_id = _require_id("version_id", job.version_id, job=job)
        target = VectorWriteTarget(
            tenant_id=job.tenant_id,
            document_id=_resolve_document(session, job=job, version_id=version_id),
            version_id=version_id,
            collection=collection,
            embedding_model=embedding_model,
            embedding_dim=embedding_dim,
        )
        result = vectorize_version(
            session,
            client,
            target=target,
            embedder=embedder,
            now=clock(),
            retry=retry,
            sleeper=sleeper,
            breaker=breaker,
            on_report=on_report,
        )
        if on_drift is not None:
            _report_drift(on_drift, job=job, result=result)

    return handle


def build_acl_recompute_handler(
    *,
    client: MilvusClient,
    collection: str,
    clock: Callable[[], datetime] = utc_now,
    on_report: Callable[[AclSyncResult], None] | None = None,
    on_drift: Callable[[Mapping[str, object]], None] | None = None,
) -> JobHandler:
    """装出一个 ACL_RECOMPUTE handler：物化 `document_acl`，再把主体集投影进索引。

    四条硬约束与 `build_embed_handler` 完全相同（见模块 docstring）。这里只记两边不同的地方：

    - **这条 job 的语义是「让 document_acl 与索引主体集等于库现状」，与它因哪个触发点排起来
      无关。** handler 不读 `payload["trigger"]` 决定做什么，一律 materialize + sync：这是
      一次自愈合投影，不是「按意图重放」。换来的成本是 `VERSION_ACTIVATED` 这类「只该同步
      索引」的触发点多做一次幂等 materialize（写 0 行）；挡掉的是「payload 缺键 / 值不认识 /
      有人绕过 `dispatch` 直接写表」这三类无界形状——按 trigger 分支的 handler 每一种都得
      单独想清楚走哪条分支，而漏掉的那条分支通常是收权。
    - **顺序是硬的：MySQL 写在前，索引写在后。** `materialize_document_acl` 的写入会被
      `run_once` 的回滚作废，Milvus 不会。所以索引 RPC 抛异常时 MySQL 一条不留、作业重放；
      反过来排就会留下「MySQL 回滚到旧集合、索引已写新集合」——那是一次**扩权**，方向比漏刷
      更坏。已经发出去的那几批索引写靠重放补齐（`acl_sync` 口径 2：已是目标版本的行跳过），
      边界也在那儿：作业永久失败时残留不会自愈，能看见它的只有 `kb.tools.reconcile_index`
      （判定在 `evaluation/reconcile.py`，只读、不自动补排）。
    - `document_id` 必填而 `version_id` 恒不读：ACL 的作用域是文档，索引重写覆盖该文档
      **全部版本**的行（含 `is_active=False` 的历史行）。这与 `dispatch` 那句
      「`version_id=None`」是同一件事的两端——一侧不写，一侧不看。
    - **一个要认的成本**：`materialize_document_acl` 对 document 主行取 `FOR UPDATE`，而本层
      不提交，于是那把锁持到 `run_once` 结算之后才放，也就是**横跨后面那几次 Milvus RPC**。
      刻意如此（同文档两条 ACL 作业并发时，两次对齐写会互插 `document_acl` 行），代价是一篇
      大文档的索引重写把 document 行锁按住几十秒。SQLite 上 `FOR UPDATE` 是 no-op，
      真 MySQL 8.4 的实际串行性**未验**。

    `collection` 与 EMBED 侧同一个注册点给出（本层不碰 Settings）。`clock` 必须给 naive UTC：
    写的是 `document_acl.created_at / updated_at`，与租约同一套时钟口径；传了 aware 的会在
    `materialize_document_acl` 入口以 `ValueError` 拒掉，且排在任何写入之前。
    """

    def handle(session: Session, job: ClaimedJob) -> None:
        document_id = _require_id("document_id", job.document_id, job=job)
        materialized = materialize_document_acl(
            session,
            tenant_id=job.tenant_id,
            document_id=document_id,
            now=clock(),
        )
        result = sync_document_principals(
            client,
            collection=collection,
            materialized=materialized,
        )
        if on_report is not None:
            on_report(result)
        if on_drift is not None:
            _report_acl_drift(on_drift, job=job, materialized=materialized, result=result)

    return handle


def build_parse_handler(
    *,
    client: ObjectStorage,
    bucket: str,
    limits: ParseLimits,
    on_drift: Callable[[Mapping[str, object]], None] | None = None,
) -> JobHandler:
    """装出一个 PARSE handler：原件字节 → IR 对象 → `document_version` 的七列。

    四条硬口径与另两个 handler 完全相同（见模块 docstring），这里只写这一跳独有的三处：

    - **不推状态。** `TRANSITIONS[PARSE]` 的出口集只有 PARSING（自环），本跳一个状态字节都不写。
      `VersionStatus` 没有 `PARSED` 档，而是「解析完了」写成 `ir_object_key IS NOT NULL`——状态列
      与内容列不能各有半个真值源，否则两边会互相说不合上，而那次不一致没有判据可以看出。代价写在
      `docs/progress.md`：后台读 `PARSING` 时分不清「还没解析」与「解析完等着分块」，与 CHUNK 出口
      共用 `INDEXING` 一起记为已认的有损项。
    - **不取 `FOR UPDATE`。** 这一跳横跨对象存储的两次读写（下载 50 MiB + 上传 IR），持行锁到
      结算会把 document 按住几十秒（ACL 那一跳已经付过一次，见 `build_acl_recompute_handler`）。
      正确性另有两道：租约（非持有者 `succeed` 抛 `LeaseLostError`，整个事务回滚）与写入时的
      `status IN (入口集)` 谓词。挡的是「CHUNK 已把这一行推走，PARSE 又把档位倒回去」——那不打
      报错，只让文档看起来退回上一跳。
    - **写完回读判定，不信 rowcount**（CLAUDE.md 规矩 12：MySQL 报改变数、SQLite 报匹配数）。
      两支分开：状态已离开口集 → `status_advanced`（并发，重放会自己走对）；状态还在而指纹不是
      我们的 → `ir_not_ours`（这一行被别处改写，或 UPDATE 一条都没匹配上）。同一个 409 码、两个
      reason，因为动作不同：前者等一等，后者要查是谁绕过状态机写表。

    `bucket` 与 `limits` 由注册点翻出来（口径 3：本层不 import Settings）。**读原件与写 IR 共用
    这一个桶名**——`document` 侧没有 bucket 列，只有 `object_key`，桶改名后历史对象寻不了址，
    这条不对称记在 `docs/progress.md` 的未验清单里。`limits` 必须显式给：给默认值等于静默放宽
    配置上限，一个 2 GB 的文件就会走进适配器。
    """

    def handle(session: Session, job: ClaimedJob) -> None:
        version_id = _require_id("version_id", job.version_id, job=job)
        document_id = _resolve_document(session, job=job, version_id=version_id)
        # 顺序是硬的：先判档，再取坐标，最后才读字节。反过来排，每次误排都要先烧一趟 50 MiB 下载。
        before = _read_version_slot(session, job=job, version_id=version_id)
        location, file_name, mime_type = _read_raw_slot(
            session, job=job, document_id=document_id, bucket=bucket
        )
        parsed = parse_document(
            load_raw(client, location),
            file_name=file_name,
            mime_type=mime_type,
            limits=limits,
        )
        digest = digest_document(parsed)
        stored = store_ir(
            client,
            digest=digest,
            bucket=bucket,
            tenant_id=job.tenant_id,
            document_id=document_id,
            version_id=version_id,
        )
        _write_ir_columns(
            session,
            job=job,
            version_id=version_id,
            parsed=parsed,
            location=stored,
            digest=digest,
        )
        if on_drift is not None:
            _report_parse_drift(
                on_drift,
                job=job,
                version_id=version_id,
                before=before,
                parsed=parsed,
                digest=digest,
            )

    return handle


@dataclass(frozen=True)
class _VersionSlot:
    """PARSE 需要的 `document_version` 那几列，写之前的快照。

    只装「判入口」与「判重解析」用得上的字段；`status` 是**原始串**而不是枚举成员——脏值要能
    走到 `unrecognized_status` 那条 409 上，而不是在行加载期抛裸 `LookupError`（规矩 11）。
    """

    status: str
    parser: str | None
    parser_version: str | None
    ir_sha256: str | None
    content_sha256: str | None


def _read_version_slot(session: Session, *, job: ClaimedJob, version_id: int) -> _VersionSlot:
    """窄读状态与上一版的指纹，并判这一跳能不能开始。

    不加载实体：`document_version` 上 `status` 是 `enum_column`，整实体读让脏值在加载期炸。
    缺行报 409（`JobStateError`）而不是 404——job 行指向一个不存在的版本是**数据形状**问题，
    与 `_resolve_document` 同一族；这里也没有「客户端在探测存在性」那层语义可给。
    """
    row = session.execute(
        select(
            cast(DocumentVersion.status, String()),
            DocumentVersion.parser,
            DocumentVersion.parser_version,
            DocumentVersion.ir_sha256,
            DocumentVersion.content_sha256,
        ).where(DocumentVersion.id == version_id, DocumentVersion.tenant_id == job.tenant_id)
    ).first()
    if row is None:
        raise JobStateError(
            f"任务 {job.job_id} 指向的版本 {version_id} 在租户 {job.tenant_id} 下不存在",
            detail={"job_id": job.job_id, "version_id": version_id, "tenant_id": job.tenant_id},
        )
    slot = _VersionSlot(
        status=str(row[0]),
        parser=row[1],
        parser_version=row[2],
        ir_sha256=row[3],
        content_sha256=row[4],
    )
    if slot.status not in {item.value for item in VersionStatus}:
        # 枚举外的值：判据不能落到 `VersionStatus(...)` 抛的 ValueError 上（那是我方 bug 的形状，
        # 生产侧 500），也不能落到 `require_entry` 上——那条会把脏值当成一个档来报「不能在此开始」。
        raise StateConflictError(
            f"版本 {version_id} 的状态列不是已知档位：{slot.status!r}",
            detail={
                "version_id": version_id,
                "current": slot.status,
                "reason": "unrecognized_status",
            },
        )
    require_entry(StatusWriter.PARSE, VersionStatus(slot.status))
    return slot


def _read_raw_slot(
    session: Session, *, job: ClaimedJob, document_id: int, bucket: str
) -> tuple[RawLocation, str, str | None]:
    """窄读 `document` 的位置四列 + `mime_type`，拼出 `load_raw` 的入参。

    `mime_type` 允许为空而其余四列不允许：格式判定走三路证据（扩展名 / magic / 声明的
    MIME），前两路在就够了；一并拦下会让「历史行没填这列」变成再也解析不动，而那一列的来历
    本身还在演进。缺列的 reason 不说「文档被删」——修复动作是重传，不是重建。
    """
    row = session.execute(
        select(
            Document.object_key,
            Document.file_sha256,
            Document.size_bytes,
            Document.file_name,
            Document.mime_type,
        ).where(Document.id == document_id, Document.tenant_id == job.tenant_id)
    ).first()
    if row is None:
        raise JobStateError(
            f"任务 {job.job_id} 指向的文档 {document_id} 在租户 {job.tenant_id} 下不存在",
            detail={"job_id": job.job_id, "document_id": document_id, "tenant_id": job.tenant_id},
        )
    object_key = _require_present("object_key", row[0], job=job, document_id=document_id)
    sha256 = _require_present("file_sha256", row[1], job=job, document_id=document_id)
    size_bytes = _require_present("size_bytes", row[2], job=job, document_id=document_id)
    file_name = _require_present("file_name", row[3], job=job, document_id=document_id)
    location = RawLocation(
        bucket=bucket,
        object_key=object_key,
        sha256=sha256,
        size_bytes=size_bytes,  # `load_raw` 靠它判「读回来短了一截」
    )
    return location, file_name, row[4]


def _write_ir_columns(
    session: Session,
    *,
    job: ClaimedJob,
    version_id: int,
    parsed: ParsedDocument,
    location: IrLocation,
    digest: IrDigest,
) -> None:
    """一条 UPDATE 写完七列，然后回读判定。

    「恰好一条」是有讲究的：拆成两条就把「七列同批落住」变成两个原子单位，中间失败留下的
    「有 key 没摘要」那一行会被 `load_ir` 报成「IR 数据坏了」，而真正的成因（写了一半）查不出来。
    实际落到 SQL 的 SET 是八列——`TimestampMixin` 的 `onupdate` 会顺带带上 `updated_at`，那是
    「这一行被改过」的事实，不是本跳的判定；测试按名单认这八个，多出来的列名一样会红。

    谓词带 `tenant_id`（规矩 14）与「状态在入口集内」。状态那一半用 `type_coerce` 而不是
    `cast`：要的是「别给这一列套 Enum 结果处理器」，不是「让数据库做一次类型转换」——后者在两种
    方言上是两串不同的 SQL。定案出处 `indexing/chunks.py:_require_readable_enums`，同一取舍。
    """
    accepted = sorted(item.value for item in entry_states(StatusWriter.PARSE))
    session.execute(
        update(DocumentVersion)
        .where(
            DocumentVersion.id == version_id,
            DocumentVersion.tenant_id == job.tenant_id,
            type_coerce(DocumentVersion.status, String()).in_(accepted),
        )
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
    after = session.execute(
        select(cast(DocumentVersion.status, String()), DocumentVersion.ir_sha256).where(
            DocumentVersion.id == version_id, DocumentVersion.tenant_id == job.tenant_id
        )
    ).one()
    coords = {"job_id": job.job_id, "version_id": version_id, "bucket": location.bucket}
    if str(after[0]) not in accepted:
        raise StateConflictError(
            f"写入 IR 列时版本 {version_id} 已不在解析入口档位（现为 {after[0]}）",
            detail={**coords, "current": after[0], "reason": "status_advanced"},
        )
    if after[1] != location.sha256:
        # 状态还在口内而我们的指纹没落住：UPDATE 一条都没匹配上（或匹配上又被别处改写）。
        raise StateConflictError(
            f"版本 {version_id} 的 IR 列未被本次写入占据",
            detail={**coords, "recorded": after[1], "reason": "ir_not_ours"},
        )


def _report_parse_drift(
    on_drift: Callable[[Mapping[str, object]], None],
    *,
    job: ClaimedJob,
    version_id: int,
    before: _VersionSlot,
    parsed: ParsedDocument,
    digest: IrDigest,
) -> None:
    """两族痕：重解析、解析告警。两族可能同时成立，所以**不 early-return**（同 ACL 那一份）。

    第一族说的是「已算好的向量还能不能复用」——判据是 `content_sha256` 而不是 `ir_sha256`：只换
    解析器而正文没变时旧向量仍然对（口径出处 `ir_store` 文件头）。回显解析器标识与一个布尔，
    不回显两条 64 位指纹：`on_drift` 的去向通常是日志，那串十六进制对读日志的人没有信息量。

    第二族把「这份正文不是按 UTF-8 解出来的」这类事说出来。告警随 IR 落库是事实，但后台不会
    去解一坨 JSON，而这条直接决定后面的乱码往哪查（规矩 10：静默的有损要能看见）。
    """
    if before.ir_sha256 is not None and before.ir_sha256 != digest.sha256:
        on_drift(
            {
                "job_id": job.job_id,
                "version_id": version_id,
                "reason": _REASON_REPARSE,
                "previous_parser": before.parser,
                "previous_parser_version": before.parser_version,
                "parser": parsed.parser,
                "parser_version": parsed.parser_version,
                "vectors_reusable": before.content_sha256 == digest.content_sha256,
            }
        )
    codes = parsed.warning_codes
    if codes:
        on_drift(
            {
                "job_id": job.job_id,
                "version_id": version_id,
                "reason": _REASON_PARSE_WARNINGS,
                "warning_codes": tuple(code.value for code in codes),
            }
        )


def _require_id(name: str, value: object, *, job: ClaimedJob) -> int:
    """领取快照的坐标必须是正整数 id，缺了就是这条 job 本身不合格。

    报 409（`JobStateError`）而不是 `ValueError`：`ingest_job.version_id` 是可空列，
    「EMBED 任务没带 version_id」是**数据形状问题**（有人直接写了表），不是调用方传错参数。
    分错的代价是 worker 侧看不到「这是脏行」这个形状，只会记一条内部异常。
    空白与 bool 一起挡。`bool` 那一半不是为了拦「安静指向版本 1」——`VectorWriteTarget` 的
    `_require_positive_id` 也会拒 `True`（变异验过：摘掉本层守卫后炸的是 `target.py` 那条裸
    `ValueError`，不是 409）。差别在**谁来分类**：`core/errors.py` 只映射 `AppError`，裸
    `ValueError` 到 worker 侧就是一条没有形状的内部异常，`settle.fail` 记下的
    `ValueError: ...` 也指不回是哪一列。
    """
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise JobStateError(
            f"任务 {job.job_id} 是一类 {job.kind.value}，但 {name} 不是正整数",
            detail={"job_id": job.job_id, "field": name, "kind_received": type(value).__name__},
        )
    return value


def _require_present[T](name: str, value: T | None, *, job: ClaimedJob, document_id: int) -> T:
    """窄读回来的可空列，逐列判「有没有」，不做整实体加载。

    空白串算缺：`object_key` 被写成 `"  "` 与写成 NULL 的后果是同一个（取不到原件），而后者
    还能被 `store_raw` 的唯一约束拦住，前者不能。逐列调用而非循环过名单——循环里的守卫收窄不了
    `row[i]` 的类型（mypy 报 `int` 收到 `int | None`），名单散着写会变成「改了读没改判」。
    报 409 的理由同 `_require_id`：修复动作是重传原件，不是让调用方改参数。
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        raise JobStateError(
            f"文档 {document_id} 缺 {name}，无从定位原件",
            detail={"job_id": job.job_id, "document_id": document_id, "field": name},
        )
    return value


def _resolve_document(session: Session, *, job: ClaimedJob, version_id: int) -> int:
    """有 `document_id` 就用它，没记才现读——顺序是有意的。

    总是现读也能写对（`vectorize_version` 拿 document_id 只为主体集与对账），但它会让
    `_read_version_state` 里那句「版本归属与 target 不符」退化成永真式。留着它挡的是
    **静默**：一条 `document_id` 与版本真实归属不符的 job 行，只可能是有人绕过 `enqueue`
    的 `_require_target` 直接改表，现读会把它悄悄修好而没人知道库里有过这么一行。

    现读那一条只取 `document_id` 一个 int 列，不加载实体——`document_version.status` 是
    `enum_column`，整实体读会在行加载期抛裸 `LookupError`（CLAUDE.md「枚举列的读路径」）。
    版本行缺失在这里就报 409：比让它走到 `vectorize_version` 再报早一步，而这一步不发任何
    RPC，索引不会留下半版现场。
    """
    if job.document_id is not None:
        return _require_id("document_id", job.document_id, job=job)
    stored = session.execute(
        select(DocumentVersion.document_id).where(
            DocumentVersion.id == version_id,
            DocumentVersion.tenant_id == job.tenant_id,
        )
    ).scalar_one_or_none()
    if stored is None:
        raise JobStateError(
            f"任务 {job.job_id} 指向的版本 {version_id} 在租户 {job.tenant_id} 下不存在",
            detail={"job_id": job.job_id, "version_id": version_id, "tenant_id": job.tenant_id},
        )
    return int(stored)


def _report_drift(
    on_drift: Callable[[Mapping[str, object]], None],
    *,
    job: ClaimedJob,
    result: VectorWriteResult,
) -> None:
    """快照与现数不符时留一条痕。判定已经在 `vectorize_version` 里按库现状做完了，改不了。

    不回显 `expected_chunks` 的原始值：payload 是 JSON 列，那一路可以装任意长的文本，
    而 `on_drift` 的去向通常是日志。给类型名与现数就够定位——差一个数不需要看见脏串。
    """
    expected = job.payload.get(EXPECTED_CHUNKS_KEY)
    if expected is None:
        return
    if isinstance(expected, bool) or not isinstance(expected, int):
        on_drift(
            {
                "job_id": job.job_id,
                "version_id": result.version_id,
                "reason": _REASON_NOT_AN_INTEGER,
                "expected_type": type(expected).__name__,
            }
        )
        return
    if expected != result.chunk_count:
        on_drift(
            {
                "job_id": job.job_id,
                "version_id": result.version_id,
                "reason": _REASON_COUNT_MISMATCH,
                "expected_chunks": expected,
                "actual_chunks": result.chunk_count,
            }
        )


def _report_acl_drift(
    on_drift: Callable[[Mapping[str, object]], None],
    *,
    job: ClaimedJob,
    materialized: Materialization,
    result: AclSyncResult,
) -> None:
    """两族留痕。两族可能同时成立，所以**不 early-return**（与 `_report_drift` 不同）。

    这里的痕一概不参与成败判定，也**不能**抛：走到这一步 MySQL 与索引都已经写完了，
    一个会炸的观察者会让 `run_once` 回滚掉一次成功的作业（它的第 4 条是「handler 抛异常时
    先 rollback 再 fail」）。把「日志写不出去」做成作业失败，比少一条痕坏得多。

    第一族（`trigger` 缺键 / 不认识）说的是「这行 job 不是 `dispatch_acl_change` 排的」。
    第二族（MySQL 有账目而索引一行没碰）是**作业链上的实时痕**，与事后探针
    （`evaluation/reconcile.py`，只读 CLI `kb.tools.reconcile_index`）不是同一件事，别合并
    理解：痕只在「这次真跑了 sync 却一行没碰」时说话，且跟着 `run_once` 的回滚一起丢；
    探针随时可重跑，判的是 `(acl_version, principals, is_active)` 三元组。`plan_vector_sync`
    仍然只在版本被 embed 时逐行比 `acl_version`，不看这两件事之外的残留。
    它的边界要说准，别读成故障：**多数命中是合法时序**（文档还没 embed 过，或索引重灌后未回填），
    而下一次 EMBED 会按当时现读的主体集写入，于是自愈。它的价值在反方向——有人绕过
    `materialize` 直写 `document_acl` 时，这是唯一会说话的地方。
    """
    document_id = materialized.document_id
    raw = job.payload.get(TRIGGER_PAYLOAD_KEY)
    if raw is None:
        on_drift(
            {
                "job_id": job.job_id,
                "document_id": document_id,
                "reason": _REASON_TRIGGER_MISSING,
            }
        )
    elif not _is_known_trigger(raw):
        # 不回显原始值：payload 是 JSON 列，长度无界，而 `on_drift` 的去向通常是日志。
        # 类型名足够指回「是谁、按什么形状写坏了这一列」。
        on_drift(
            {
                "job_id": job.job_id,
                "document_id": document_id,
                "reason": _REASON_TRIGGER_UNKNOWN,
                "trigger_type": type(raw).__name__,
            }
        )

    moved = materialized.rows_written + materialized.rows_deleted
    if moved and result.outcome in _INDEX_UNTOUCHED:
        on_drift(
            {
                "job_id": job.job_id,
                "document_id": document_id,
                "reason": _REASON_INDEX_UNTOUCHED,
                "outcome": result.outcome.value,
                "rows_written": materialized.rows_written,
                "rows_deleted": materialized.rows_deleted,
            }
        )


def _is_known_trigger(value: object) -> bool:
    """payload 里的 `trigger` 是不是一个已知触发点的 value。

    走 `AclTrigger(...)` 而不是自己比成员表：新增触发点时这里自动跟上。抄一份成员表的写法
    会在下一轮安静地漏掉新增值——把「合法」判成「绕过派发」，而这类痕一旦失真，运维就会
    把它当噪声忽略掉。与 `indexing/chunks.py` 那句「合法取值取 `col.type.enums`，别再抄一份
    `ChunkKind` 成员表」是同一条纪律。
    """
    if not isinstance(value, str):
        return False
    try:
        AclTrigger(value)
    except ValueError:
        return False
    return True
