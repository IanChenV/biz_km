"""两个真实 handler：`JobKind.EMBED` → `vectorize_version`，`JobKind.ACL_RECOMPUTE` → 主体集同步。

本模块是「job 行」与「服务层」之间那道接缝的样板形状，四条口径都落成代码而不只是注释：

1. **业务事实取自库，不取自 payload。** 领取快照是**排队那一刻**的意图，而 parse → chunk →
   embed 之间分块可能被重切、授权可能被改、正文可能被编辑。拿快照当事实的 handler 会把一个
   已经不存在的计划跑完。两个 handler 都只从 `job` 取坐标（EMBED 用 tenant / document /
   version，ACL_RECOMPUTE 只用前两个），其余一律现读库与索引。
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
   不是已经在响的读数。

两条要知道的边界，别当成接线遗漏（第一条是真缺口，第二条是刻意不接）：

- **`document_acl` 的生产者已经交付，但还没有人调用它。** 物化（`services/acl/materialize.py`）、
  索引半边（`services/indexing/acl_sync.py`）、handler（本模块）与派发（`workers/dispatch.py`）
  都在了，缺的是**入口**：P6 的授权 REST 与 P7 的通讯录回调必须调 `dispatch_acl_change`。
  在那之前生产里跑 EMBED，读不到物化主体仍是 409「文档 N 没有物化主体，无法同步索引权限」——
  那**不是** embedding 服务坏了，是没人派发。
- **永久失败的判死通道已经在了，但本模块两个 handler 基本不走它。** `settle.abandon` +
  `runner._is_permanent` 让带 `AppError.is_permanent` 的失败第一轮就落 `rejected`（见
  `core/errors.py:PermanentFailureError` 为什么不能按状态码划）。这两个 handler 抛的 409
  绝大多数**仍然该重试**：「文档 N 没有物化主体」等的是 `dispatch_acl_change` 补上那一行，
  是派发时序，不是内容非法——把它挂上永久标记会把一个自愈合投影变成一个工单。
  真正会走这条通道的是上游 handler 抛出的解析/入库内容错误（`parsing` 六条、
  `ChunkUnstorableError` / `ChunkNotIndexableError`）。
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.models import DocumentVersion
from ..db.models.common import utc_now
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
from .claim import ClaimedJob
from .dispatch import TRIGGER_PAYLOAD_KEY
from .errors import JobStateError
from .runner import JobHandler

if TYPE_CHECKING:
    from pymilvus import MilvusClient

    from ..llm.breaker import CircuitBreaker

__all__ = ["EXPECTED_CHUNKS_KEY", "build_acl_recompute_handler", "build_embed_handler"]

#: `payload` 里可选的对账键：入队那一刻的版本分块数。今天没有生产者（入队点属 P6），
#: 键名写在这里是为了让「谁负责写它」有一个可以指的地方，而不是散落在注释里。
EXPECTED_CHUNKS_KEY = "expected_chunks"

#: `on_drift` 的留痕原因。写成常量：这是给人读也给人比的字符串，散着写迟早各自改一次。
#: 前两条属 EMBED，后三条属 ACL_RECOMPUTE。
_REASON_NOT_AN_INTEGER = "payload 里的 expected_chunks 不是整数"
_REASON_COUNT_MISMATCH = "排队快照的分块数与库里现数不符（多半是中间重切过一次）"
_REASON_TRIGGER_MISSING = "payload 缺 trigger 键（ACL_RECOMPUTE 由 dispatch_acl_change 排，必带）"
_REASON_TRIGGER_UNKNOWN = "payload 里的 trigger 不是已知的触发点（多半有人绕过 dispatch 直接写表）"
_REASON_INDEX_UNTOUCHED = "MySQL 主体集有改动而索引侧一行都没碰（集合未建，或该文档尚无索引行）"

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
