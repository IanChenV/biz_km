"""第一个真实 handler：`JobKind.EMBED` → `vectorize_version`。

本模块是「job 行」与「服务层」之间那道接缝的样板形状，四条口径都落成代码而不只是注释：

1. **业务事实取自库，不取自 payload。** 领取快照是**排队那一刻**的意图，而 parse → chunk →
   embed 之间分块可能被重切、授权可能被改、正文可能被编辑。拿快照当事实的 handler 会把一个
   已经不存在的计划跑完。这里只读 `job` 的三个坐标（tenant / document / version），其余一律
   由 `vectorize_version` 现读库与索引。
2. **不 commit、不 rollback。** 一条 job 的原子单位在 `runner.run_once` 里（领取一处、结算
   一处），handler 的业务写入要与它的结算一起落住。自己提交会把同批别的 job 尚未结算的写入
   一起落掉；配额由 `tests/test_workers_claim.py::_TRANSACTION_QUOTA` 的默认 `(0, 0)` 钉着
   ——新文件不在这张表里，加一处提交就红。
3. **不 import Settings。** 把配置翻成标量是注册点（P6 的入口脚本）的事，`workers/` 全域禁
   这一条（按 AST 扫 import）。因此 `build_embed_handler` 收的是 `collection` /
   `embedding_model` / `embedding_dim` / `retry`，不是 `settings`。副作用是好的：handler 在
   没有配置文件的环境里就能被测试驱动。
4. **payload 只用于对账留痕，不参与判定。** `expected_chunks` 与库里现数不符**不改变结果**——
   那正是一次合法重切该有的样子，拿它当闸门会让每次重切都白烧 `max_attempts`。留痕走注入的
   `on_drift`，本模块不 import `logging`（与 `loop.py` 同一取舍：日志去向属于进程，不属于
   可测内核），没接观察者就等于不记，也就不会有人在 handler 里 `print`。

两个已知的缺口要认，别当成接线遗漏：

- **`document_acl` 至今没有生产者**（物化属 ACL 那一轮，全仓只有这里的读与测试手写的行）。
  在生产里跑 EMBED，读不到授权会拿到 409「文档 N 没有物化主体，无法同步索引权限」。
  那**不是** embedding 服务坏了，是权限链还没接上。
- **409 一族今天照烧 `max_attempts`**。`settle.fail` 没有「永久失败立即判死」的通道，所以
  「版本行不存在」这种跑一百次也不会变好的任务会先耗尽预算再判 failed。补那条通道属于结算侧
  改动，与入口脚本一起进 P6。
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
from ..services.indexing import VectorWriteResult, VectorWriteTarget, vectorize_version
from .claim import ClaimedJob
from .errors import JobStateError
from .runner import JobHandler

if TYPE_CHECKING:
    from pymilvus import MilvusClient

    from ..llm.breaker import CircuitBreaker

__all__ = ["EXPECTED_CHUNKS_KEY", "build_embed_handler"]

#: `payload` 里可选的对账键：入队那一刻的版本分块数。今天没有生产者（入队点属 P6），
#: 键名写在这里是为了让「谁负责写它」有一个可以指的地方，而不是散落在注释里。
EXPECTED_CHUNKS_KEY = "expected_chunks"

#: `on_drift` 的两种留痕原因。写成常量：这是给人读也给人比的字符串，散着写迟早各自改一次。
_REASON_NOT_AN_INTEGER = "payload 里的 expected_chunks 不是整数"
_REASON_COUNT_MISMATCH = "排队快照的分块数与库里现数不符（多半是中间重切过一次）"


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
