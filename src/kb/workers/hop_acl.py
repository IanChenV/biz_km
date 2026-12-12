"""ACL_RECOMPUTE 这一跳：物化 `document_acl`，再把主体集投影进索引。

六条跨 handler 的口径住在 `handlers.py` 的模块 docstring 里；这一跳独有的四条硬约束
（不看 trigger、MySQL 写在索引写之前、`version_id` 恒不读、行锁横跨 RPC）写在
`build_acl_recompute_handler` 的 docstring 里，那里也是「自愈合投影」这一语义的出处。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy.orm import Session

from ..db.models.common import utc_now
from ..services.acl import AclTrigger, Materialization, materialize_document_acl
from ..services.indexing import AclSyncOutcome, AclSyncResult, sync_document_principals
from .claim import ClaimedJob
from .dispatch import TRIGGER_PAYLOAD_KEY
from .handlers import require_job_id
from .runner import JobHandler

if TYPE_CHECKING:
    from pymilvus import MilvusClient

__all__ = ["build_acl_recompute_handler"]

#: `on_drift` 的留痕原因（归属见各条的 reason 文案）。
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
        document_id = require_job_id("document_id", job.document_id, job=job)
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
