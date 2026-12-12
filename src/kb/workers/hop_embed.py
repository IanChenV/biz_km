"""EMBED 这一跳：把 `vectorize_version` 包成 handler，外加快照对账的留痕。

六条跨 handler 的口径住在 `handlers.py` 的模块 docstring 里，这里只写这一跳独有的形状。
标量由注册点从配置翻出来（口径 3），本模块不碰 Settings。
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy.orm import Session

from ..db.models.common import utc_now
from ..llm.embeddings import BatchReport, Embedder
from ..llm.policy import RetryPolicy
from ..services.indexing import VectorWriteResult, VectorWriteTarget, vectorize_version
from .claim import ClaimedJob
from .handlers import EXPECTED_CHUNKS_KEY, require_job_id, resolve_document_id
from .runner import JobHandler

if TYPE_CHECKING:
    from pymilvus import MilvusClient

    from ..llm.breaker import CircuitBreaker

__all__ = ["build_embed_handler"]

#: `on_drift` 的留痕原因。写成常量：这是给人读也给人比的字符串，散着写迟早各自改一次。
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
        version_id = require_job_id("version_id", job.version_id, job=job)
        target = VectorWriteTarget(
            tenant_id=job.tenant_id,
            document_id=resolve_document_id(session, job=job, version_id=version_id),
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
