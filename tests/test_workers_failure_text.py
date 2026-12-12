"""`ingest_job.last_error` 那一列到底留住了什么。

存在理由是给 `tests/test_storage_error_text.py` 兜底：那边把对象坐标从 `AppError.message` 里
挪进 `detail`，依据是「message 面向用户、detail 仅进日志」。但 worker 这一侧不走 HTTP 处理器——
`runner.py` 是直接拿 `f"{type(exc).__name__}: {exc}"` 写库的，`str(exc)` 就是 message。于是
「只改 message」会让这一列退化成「对象存储写入失败」六个字：桶名、键、S3 码**一处都没有**，
而它恰好是唯一一个不必登机器就能读到的故障现场。

所以这一族错误要同时满足两件事：客户端看到的 message 不含坐标，库里持久化的文本含坐标。
第二条由这里钉。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from kb.core.errors import UpstreamError
from kb.db.models.enums import JobKind
from kb.db.models.job import IngestJob
from kb.workers import ERROR_TEXT_MAX_LENGTH, ClaimedJob, enqueue, run_once

#: 与 `test_workers_claim.py` 同一基准时刻；这里不复用那个文件，是因为它已 2124 行（超单文件上限）
T0 = datetime(2026, 5, 1, 12, 0, 0)
WORKER = "worker-text"

_BUCKET = "leakprobe-bucket"
_OBJECT_KEY = "raw/7/42/source"


def _reload(session: Session, job_id: int) -> IngestJob:
    """读回库里真值而不是 identity map 里的内存对象（同 `test_workers_claim.py` 的理由）。"""
    session.expire_all()
    row = session.get(IngestJob, job_id)
    assert row is not None
    return row


def _run_with(db_session: Session, error: Exception) -> IngestJob:
    job = enqueue(db_session, tenant_id=1, kind=JobKind.PARSE, max_attempts=3)

    def boom(_session: Session, _claimed: ClaimedJob) -> None:
        raise error

    run_once(db_session, worker_id=WORKER, now=T0, handlers={JobKind.PARSE: boom})
    return _reload(db_session, job.id)


def test_app_error_coordinates_survive_into_the_persisted_text(db_session: Session) -> None:
    """坐标只在 detail 里时，`last_error` 仍要带上它——否则这条 job 的故障现场就只剩一句空话。"""
    row = _run_with(
        db_session,
        UpstreamError(
            "对象存储写入失败（写入对象失败）",
            detail={"bucket": _BUCKET, "object_key": _OBJECT_KEY, "s3_code": "AccessDenied"},
        ),
    )

    stored = row.last_error or ""
    assert _BUCKET in stored
    assert _OBJECT_KEY in stored
    assert "AccessDenied" in stored
    assert stored.startswith("UpstreamError: 对象存储写入失败")


def test_an_exception_without_detail_keeps_the_plain_shape(db_session: Session) -> None:
    """不可用 `detail` 的普通异常（含 `RuntimeError` 这类没有该属性的）文本**不变**：
    折 detail 是加法，不能顺手给全仓的失败文本加一个 ` detail=None` 尾巴——那会让既有按文本
    归类的看板与 grep 全部改写，而收益是零。"""
    row = _run_with(db_session, RuntimeError("上游 502"))

    assert row.last_error == "RuntimeError: 上游 502"


def test_an_empty_detail_dict_adds_nothing(db_session: Session) -> None:
    """`detail={}` 是「没有额外坐标」而不是「有个空坐标集」：折进去只会得到一个悬空的
    ` detail={}`，让读的人以为留痕被截断了。"""
    row = _run_with(db_session, UpstreamError("对象存储不可达", detail={}))

    assert row.last_error == "UpstreamError: 对象存储不可达"


def test_the_folded_text_still_fits_the_column(db_session: Session) -> None:
    """detail 里可能塞着一段上游文本（`_describe` 截到 200 字符），加上坐标就有撑破
    `String(1024)` 的形状——MySQL strict 下那是 1406，一次失败被换成另一条失败。
    裁剪住在 `settle.truncate_error_text`，这条验的是「折完之后再裁」而不是「裁完再折」。"""
    bulky: dict[str, Any] = {"bucket": _BUCKET, "blob": "x" * 4000}
    bulky.update({f"k{index}": index for index in range(40)})

    row = _run_with(db_session, UpstreamError("对象存储失败", detail=bulky))

    assert row.last_error is not None
    assert len(row.last_error) <= ERROR_TEXT_MAX_LENGTH
    assert _BUCKET in row.last_error, "裁剪要保头：坐标在字典前面，被裁掉的那半该是可诊断的文本"
