"""EMBED 这一跳：把 `vectorize_version` 包成 handler，外加两件事——快照对账的留痕、排最后一跳。

六条跨 handler 的口径住在 `handlers.py` 的模块 docstring 里，这里只写这一跳独有的形状。
标量由注册点从配置翻出来（口径 3），本模块不碰 Settings。「结算成功后同事务排一条下游」与
`hop_chunk.py` 的 `_queue_embed` 同构，那条跳踩过的两个坑（轮次段、排点在否决支之后）在这里
原样成立，所以本文件的口径不再重述一遍，只写 INDEX 这一族独有的那一句：**payload 是空的**。
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy.orm import Session

from ..db.models.common import utc_now
from ..db.models.enums import JobKind
from ..llm.embeddings import BatchReport, Embedder
from ..llm.policy import RetryPolicy
from ..services.indexing import VectorWriteResult, VectorWriteTarget, vectorize_version
from ..services.ingest.keys import hop_dedupe_key
from .claim import ClaimedJob
from .handlers import (
    EXPECTED_CHUNKS_KEY,
    require_document_alive,
    require_job_id,
    resolve_document_id,
)
from .queue import enqueue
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

    结算成功后本跳还排一条 INDEX（版本激活），**且与两个观察者无关**：`on_drift` / `on_report`
    都没接也必须排得出。把排点挂进观察者分支是最省字也错得最静的一种写法——不注入 sink 的部署
    会让整条链安静停在 EMBED 之后，MySQL 里那一版永远 `indexing`、永远召不回。
    """

    def handle(session: Session, job: ClaimedJob) -> None:
        version_id = require_job_id("version_id", job.version_id, job=job)
        # 提成局部变量而不是内联进 target：`VectorWriteResult` 没有 document_id，排下一跳要用它，
        # 再调一次 `resolve_document_id` 就是第二次 SELECT，且两次读之间那一行可能已易主。
        document_id = resolve_document_id(session, job=job, version_id=version_id)
        # 四跳里最贵的一挡：下一行之后就是整版 embedding（数秒到数分钟的上游往返），
        # 而 MySQL 不存向量——白烧的那笔钱追不回来，只能重算。
        require_document_alive(session, job=job, document_id=document_id)
        target = VectorWriteTarget(
            tenant_id=job.tenant_id,
            document_id=document_id,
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
        # 次序是硬的：排在 `vectorize_version` 之后、留痕之前。否决支（上游炸 / 两侧读到不一致）
        # 从 `vectorize_version` 抛出，走不到这一行——「这一跳没落成就不排下游」不许只靠
        # `run_once` 的回滚替我说，它与正确排法提交后终态相同，只有抛出那一刻分得开（步 H 的
        # 那发全绿存活变异量的就是这件事）。
        _queue_index(session, job=job, version_id=version_id, document_id=document_id)
        if on_drift is not None:
            _report_drift(on_drift, job=job, result=result)

    return handle


def _queue_index(session: Session, *, job: ClaimedJob, version_id: int, document_id: int) -> None:
    """同事务排最后一跳（INDEX / 版本激活）。与 `hop_chunk._queue_embed` 同构，两处刻意不同。

    其一，**payload 是空的**。`EXPECTED_CHUNKS_KEY` 那份快照是给 EMBED 对账用的，而激活那一跳的
    账由 `services/ingest/activation.py` 现读库，它不看块数。「顺手带个计数」在这里没有消费者，
    带了就是把 `handlers.py` 口径 1 那句话（快照是排队那一刻的意图）用错地方——一个没人读的字段
    会一直假装它是判定的一部分。

    其二，这一跳排出去**不改变本版本档位**：`vectorize_version` 已把 `document_version` 落到
    `READY`（MySQL 侧结算），INDEX 那一跳翻的是 `is_active` 与 document 的现役指针，两件事不重叠。
    所以本跳不需要像 CHUNK 那样在排之前先推档，也就没有「推档与排下游换序」那个变异面。

    键的轮次段取 `job.attempts`（领取之后的 EMBED 计数）而不是 `FIRST_ATTEMPT`，理由与 CHUNK
    那条一字不差：写死第一轮会让重跑排出的 INDEX 撞上已终态的旧行，`enqueue` 回读直接返回，
    表现是「向量重算了、激活没重跑」且零报错。
    """
    enqueue(
        session,
        tenant_id=job.tenant_id,
        kind=JobKind.INDEX,
        dedupe_key=hop_dedupe_key(JobKind.INDEX, version_id, job.attempts),
        document_id=document_id,
        version_id=version_id,
        request_id=job.request_id,
    )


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
