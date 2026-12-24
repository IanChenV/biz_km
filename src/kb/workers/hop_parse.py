"""PARSE 这一跳：原件字节 → IR 对象 → `document_version` 的七列 → 排 CHUNK。

六条跨 handler 的口径住在 `handlers.py` 的模块 docstring 里，这里只写这一跳独有的四处
（不推状态、判档排在读字节之前、写完回读判定、回读通过才排下一跳），它们都在
`build_parse_handler` 的 docstring 里。`bucket` 与 `limits` 由注册点翻出来（口径 3），本模块不碰
Settings。

2026-12-13 步 K 之前本跳是四份 handler 里唯一「干完活不排下游」的——那不是设计而是接线顺序：
当时 PARSE 没注册进 `processes/worker.py:build_handlers`，排了也没人领。注册之后不排就变成最坏的
形状（作业被领走、IR 落进桶里、job 判 `succeeded`，版本永远停在 `parsing`，MySQL 与桶两侧零报错）。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from sqlalchemy import String, cast, select, type_coerce, update
from sqlalchemy.orm import Session

from ..db.models import Document, DocumentVersion
from ..db.models.enums import JobKind, VersionStatus
from ..services.ingest.keys import hop_dedupe_key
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
from .errors import JobStateError
from .handlers import (
    require_document_alive,
    require_filled,
    require_job_id,
    resolve_document_id,
)
from .queue import enqueue
from .runner import JobHandler

__all__ = ["build_parse_handler"]

#: 缺位置列时报句里「定位不上的是什么」那一截。见 `handlers.py:require_filled` 为什么由调用方给。
_RAW_OUTCOME = "原件"

#: `on_drift` 的留痕原因。写成常量：这是给人读也给人比的字符串，散着写迟早各自改一次。
_REASON_REPARSE = "同一版本被重解析出不同的 IR（旧向量按正文摘要判是否可复用）"
_REASON_PARSE_WARNINGS = "解析成功但带告警（有损面随 IR 落库，后台要能回答「这篇少了什么」）"


def build_parse_handler(
    *,
    client: ObjectStorage,
    bucket: str,
    limits: ParseLimits,
    on_drift: Callable[[Mapping[str, object]], None] | None = None,
) -> JobHandler:
    """装出一个 PARSE handler：原件字节 → IR 对象 → `document_version` 的七列 → 排 CHUNK。

    四条硬口径与另外四份 handler 完全相同（见 `handlers.py`），这里只写这一跳独有的四处：

    - **不推状态。** `TRANSITIONS[PARSE]` 的出口集只有 PARSING（自环），本跳一个状态字节都不写。
      `VersionStatus` 没有 `PARSED` 档，而是「解析完了」写成 `ir_object_key IS NOT NULL`——状态列
      与内容列不能各有半个真值源，否则两边会互相说不合上，而那次不一致没有判据可以看出。代价写在
      `docs/progress/p6-round2.md`：后台读 `PARSING` 时分不清「还没解析」与「解析完等着分块」，
      与 CHUNK 出口共用 `INDEXING` 一起记为已认的有损项。
    - **不取 `FOR UPDATE`。** 这一跳横跨对象存储的两次读写（下载 50 MiB + 上传 IR），持行锁到
      结算会把 document 按住几十秒（ACL 那一跳已经付过一次，见 `build_acl_recompute_handler`）。
      正确性另有两道：租约（非持有者 `succeed` 抛 `LeaseLostError`，整个事务回滚）与写入时的
      `status IN (入口集)` 谓词。挡的是「CHUNK 已把这一行推走，PARSE 又把档位倒回去」——那不打
      报错，只让文档看起来退回上一跳。
    - **写完回读判定，不信 rowcount**（CLAUDE.md 规矩 12。它原先给的理由是
      「MySQL 报改变数、SQLite 报匹配数」，2026-12-16 步 C' 现量否证——本仓走 SQLAlchemy，
      那条 dialect 在连接期硬 OR 进 `CLIENT.FOUND_ROWS`，两侧报的都是匹配数；
      留着的理由是回读本身可归因，而裸 `pymysql` 与命令行是另一根管子、报改变数）。
      两支分开：状态已离开口集 → `status_advanced`（并发，重放会自己走对）；状态还在而指纹不是
      我们的 → `ir_not_ours`（这一行被别处改写，或 UPDATE 一条都没匹配上）。同一个 409 码、两个
      reason，因为动作不同：前者等一等，后者要查是谁绕过状态机写表。
    - **回读通过才排 CHUNK，且排在留痕之前。** 本跳不推状态，却仍是链路的一环：IR 列落住以后
      必须把 CHUNK 排出去，否则注册进生产进程以后「解析完成」是一个没有下游的终态。次序与
      理由见 `_queue_chunk`。这是本跳与另两份 hop 唯一不同的一点——CHUNK 排下游之前先推档，
      EMBED 排下游之前结算已在 `vectorize_version` 里做完。

    `bucket` 与 `limits` 由注册点翻出来（口径 3：本层不 import Settings）。**读原件与写 IR 共用
    这一个桶名**——`document` 侧没有 bucket 列，只有 `object_key`，桶改名后历史对象寻不了址，
    这条不对称记在 `docs/progress/p6-round2.md` 的「PARSE 的桶名不对称」。`limits` 必须显式给：
    给默认值等于静默放宽配置上限，一个 2 GB 的文件就会走进适配器。
    """

    def handle(session: Session, job: ClaimedJob) -> None:
        version_id = require_job_id("version_id", job.version_id, job=job)
        document_id = resolve_document_id(session, job=job, version_id=version_id)
        # 墓碑排在读字节之前：下一行之后就是一趟几十 MiB 的原件下载 + 一次解析 + 一次写桶，
        # 已删文档不该再花这一趟（理由与不取行锁的取舍在 handlers.require_document_alive）。
        require_document_alive(session, job=job, document_id=document_id)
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
        _queue_chunk(session, job=job, version_id=version_id, document_id=document_id)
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
    走到 `unrecognized_status` 那条 409 上，而不是交给行加载器：SQLite 那支抛裸
    `LookupError`，MySQL 那支静默折成空串（规矩 11）。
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
    与 `resolve_document_id` 同一族；这里也没有「客户端在探测存在性」那层语义可给。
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
    owner = f"文档 {document_id}"
    object_key = require_filled(
        "object_key", row[0], job=job, owner=owner, document_id=document_id, outcome=_RAW_OUTCOME
    )
    sha256 = require_filled(
        "file_sha256", row[1], job=job, owner=owner, document_id=document_id, outcome=_RAW_OUTCOME
    )
    size_bytes = require_filled(
        "size_bytes", row[2], job=job, owner=owner, document_id=document_id, outcome=_RAW_OUTCOME
    )
    file_name = require_filled(
        "file_name", row[3], job=job, owner=owner, document_id=document_id, outcome=_RAW_OUTCOME
    )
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


def _queue_chunk(session: Session, *, job: ClaimedJob, version_id: int, document_id: int) -> None:
    """IR 列落住之后同事务排下一跳（CHUNK）。与 `hop_chunk._queue_embed` 同构，两处刻意不同。

    位置是硬的：排在 `_write_ir_columns` 之后。回读判定那两支否决（`status_advanced` /
    `ir_not_ours`）抛出时，排点若在前就已经把一条 CHUNK 塞进队列——而那一行的 IR 坐标可能根本没被
    本次写入占据。两种排法的**提交后终态相同**（`runner.run_once` 抛出时回滚整个 unit of work），
    只有「否决那一刻队列是空的」这句话守得住它，所以次序由用例直接钉，不由终态兜（步 H 那发全绿
    存活的变异是同一族）。

    **payload 是空的**：`EXPECTED_CHUNKS_KEY` 那份快照属于 EMBED，而块数要到 CHUNK 自己切完才知道。
    在这里带一个猜的数会让下游对账多出一条没有来源的支路（规矩 10）。

    键的轮次段取 `job.attempts`（领取之后的 PARSE 计数）而不是 `FIRST_ATTEMPT`：写死第一轮会让
    「第 2 轮重解析排出的 CHUNK」撞上第一轮那条已经终态的行，`enqueue` 回读旧行直接返回——表现是
    「IR 重刷了、块没重切」且零报错。`keys.py` 那条口径在本跳是第三个生产调用方。
    """
    enqueue(
        session,
        tenant_id=job.tenant_id,
        kind=JobKind.CHUNK,
        dedupe_key=hop_dedupe_key(JobKind.CHUNK, version_id, job.attempts),
        document_id=document_id,
        version_id=version_id,
        # 继承上游那一行的请求 id（不是本轮造的）：四跳是同一次受理排出来的，
        # 拿 job_id 找回整条链时，链上每一跳必须挂同一枚 id
        request_id=job.request_id,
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
