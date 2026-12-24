"""CHUNK 这一跳：IR 对象 → 分块计划 → `chunk` 表 → 推 INDEXING + 同事务排 EMBED。

六条跨 handler 的口径住在 `handlers.py` 的模块 docstring 里，这里只写这一跳独有的四处。
`config` 与 `embedding_model` 由注册点翻出来（口径 3），本模块不碰 Settings。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from sqlalchemy import String, cast, select, type_coerce, update
from sqlalchemy.orm import Session

from ..db.models import DocumentVersion
from ..db.models.enums import JobKind, VersionStatus
from ..services.chunking import ChunkConfig, ChunkPlan, chunk_document
from ..services.indexing import (
    ChunkNothingToIndexError,
    ChunkWriteResult,
    ChunkWriteTarget,
    write_chunks,
)
from ..services.ingest.keys import hop_dedupe_key
from ..services.ingest.states import (
    StateConflictError,
    StatusWriter,
    authorize,
    entry_states,
    require_entry,
)
from ..services.storage import IrLocation, ObjectStorage, load_ir
from .claim import ClaimedJob
from .errors import JobStateError
from .handlers import (
    EXPECTED_CHUNKS_KEY,
    require_document_alive,
    require_filled,
    require_job_id,
    resolve_document_id,
)
from .queue import enqueue
from .runner import JobHandler

__all__ = ["build_chunk_handler"]

#: `on_drift` 的留痕原因。写成常量：这是给人读也给人比的字符串，散着写迟早各自改一次。
#: 两族话术刻意不共用关键词（重切 / 留痕），否则「按 reason 分族」的读法就分不开。
_REASON_RECUT = "同一版本被重切，已有行按正文摘要复用（复用段的向量不必重算）"
_REASON_NOTES = "分块层留痕：挂了有损面（有损不静默，而处置权在本跳，见 chunking 的口径）"

#: 本跳读不到 IR 坐标时报句里「定位不上的是什么」那一截（`handlers.py:require_filled` 由调用方给）
_IR_OUTCOME = "待分块的 IR"

#: 块的可见性。定案见 `build_chunk_handler` 的 docstring 第三条
_CHUNKS_NOT_VISIBLE = False


def build_chunk_handler(
    *,
    client: ObjectStorage,
    embedding_model: str,
    config: ChunkConfig,
    on_drift: Callable[[Mapping[str, object]], None] | None = None,
) -> JobHandler:
    """装出一个 CHUNK handler：IR 对象 → 分块计划 → `chunk` 表 → 推 INDEXING + 排 EMBED。

    四处这一跳独有的口径：

    - **出口只有一档，就只写那一档。** `TRANSITIONS[CHUNK]` 的出口集只有 INDEXING，所以状态那条
      UPDATE 的 SET 里除 ORM 自动的 `updated_at` 只能有 `status`：`chunk_count` 归 `write_chunks`
      回填（两条 UPDATE 各占一列，见下）；`indexed_at`、`READY` 归 EMBED 的结算，
      版本级 `is_active` 归激活（`services/ingest/activation.py`，步 I 于 2026-12-13 落）。
      先 `authorize(StatusWriter.CHUNK, before, INDEXING)` 再写这个字面值：判据住在 `states.py`，
      handler 不复制一张迁移表，而表改了 handler 没跟上时要炸成显式 bug，不是静默写错档。
    - **`is_active=False` 是裁决，不是遗漏。** 块落住不等于可检索：可见性由 EMBED 的 MySQL 侧结算
      整版翻（`vectorize.py` 口径 6），写块时就放行会让半版正文进检索。`Chunk.is_active` 的**列
      默认值是 True**，所以这里必须显式给 False——不写不等于写错，但「忘了传」在这一列上没有形状。
      代价：一次 CHUNK 重放会把已放行的行收回不可见（`_refresh_kept` 让行的可见性跟 target 走），
      自愈靠的是同一次运行重排的 EMBED——`tests/test_workers_chunk.py` 把「收回」与「一定重排」
      钉在同一条用例里，因为分开各自都成立、合起来才是不变式。
    - **桶名取自 version 行，不是注入的标量。** 与 PARSE 相反是有道理的：`document` 侧没有 bucket
      列（只有 `object_key`），PARSE 只能信注入；而 IR 的四个坐标（bucket / key / sha256 / size）
      都在 `document_version` 上，缺任何一个就是「无从定位」，报 409 而不是让桶侧报「对象不存在」。
    - **不取 `FOR UPDATE`**，与 PARSE 同一取舍（`hop_parse.py` 的 `build_parse_handler` docstring
      第二条；canonical 在 `.claude/rules/workers.md` 的 PARSE 第 5 条）：这一跳要读
      一整个 IR 对象，持行锁跨对象存储读写会把 document 按住。正确性靠租约（非持有者结算时抛
      `LeaseLostError` 回滚）加两条写入各自的谓词与回读：`write_chunks` 回填 `chunk_count` 后回读
      比数，本跳推完档后回读比档。

    空计划**判死**而不是放行（`ChunkNothingToIndexError`，带 `is_permanent`）：计划由 IR + 配置确定
    性算出，重跑必然撞同一个空结果，而排一个 0 块的 EMBED 只是让下一跳再判一次。闸住在这里而不是
    `write_chunks` 里，是因为那层今天合法接受空计划（`tests/test_indexing_chunks.py` 有一族钉着），
    而「不许把 0 块的版本送去 EMBED」是作业链的口径。

    `config` 与 `embedding_model` 必须显式给。前者是切法的唯一来源——`ChunkConfig.digest()` 要写进
    `chunk.chunking_config_sha256`，库里停在旧摘要的行才是「该重切」的那一批，内部自造一份会让那一
    列永远是同一个值、重切闸形同虚设；后者是「这一版的向量该由谁算」，与索引侧的声明对拍（口径出处
    `vectorize.py`），不写就是让块自己猜。
    """

    def handle(session: Session, job: ClaimedJob) -> None:
        version_id = require_job_id("version_id", job.version_id, job=job)
        # 顺序是硬的：判档 → 取坐标 → 读桶 → 切分 → 落库 → 推档 → 排下一跳。
        # 反过来排，每次误排（READY 的版本被重放一次 CHUNK）都要先下载整个 IR 再说。
        slot = _read_version_slot(session, job=job, version_id=version_id)
        document_id = resolve_document_id(session, job=job, version_id=version_id)
        # 墓碑排在读 IR 之前：切完的块马上要被 EMBED 烧整版 embedding，而落库那一步本身
        # 也是给一篇引不出的文档添行。判据只有一句，成本各不相同——所以四跳各调一次而不是
        # 只在入口调一次（handlers.require_document_alive）。
        require_document_alive(session, job=job, document_id=document_id)
        location = _ir_location(slot, job=job, document_id=document_id)
        plan = chunk_document(load_ir(client, location), config)
        _require_something_to_index(plan, job=job, version_id=version_id)
        result = write_chunks(
            session,
            plan,
            target=ChunkWriteTarget(
                tenant_id=job.tenant_id,
                document_id=document_id,
                version_id=version_id,
                embedding_model=embedding_model,
                is_active=_CHUNKS_NOT_VISIBLE,
            ),
            config_digest=config.digest(),
        )
        _advance_to_indexing(session, job=job, version_id=version_id, before=slot.status)
        _queue_embed(
            session,
            job=job,
            version_id=version_id,
            document_id=document_id,
            result=result,
        )
        if on_drift is not None:
            _report_chunk_drift(on_drift, job=job, version_id=version_id, result=result)

    return handle


@dataclass(frozen=True)
class _VersionSlot:
    """CHUNK 需要的 `document_version` 那几列，写之前的快照。

    `status` 是**原始串**而不是枚举成员——脏值要能走到 `unrecognized_status` 那条 409 上，而不是在
    行加载期抛裸 `LookupError`（MySQL 那支是不抛的静默空串，规矩 11 的两支，同
    `hop_parse._VersionSlot`）。四列 IR 坐标原样带着，`_ir_location` 只判「有没有」。
    """

    status: str
    ir_bucket: str | None
    ir_object_key: str | None
    ir_sha256: str | None
    ir_size_bytes: int | None


def _read_version_slot(session: Session, *, job: ClaimedJob, version_id: int) -> _VersionSlot:
    """一条窄读同时拿「判档」与「定位」，然后判这一跳能不能开始。

    不加载实体：`document_version.status` 是 `enum_column`，整实体读让脏值在加载期炸。缺行报 409
    （`JobStateError`）——job 行指向一个不存在的版本是**数据形状**问题，与 `resolve_document_id`
    同一族，且这里没有「客户端在探测存在性」那层语义可给。
    """
    row = session.execute(
        select(
            cast(DocumentVersion.status, String()),
            DocumentVersion.ir_bucket,
            DocumentVersion.ir_object_key,
            DocumentVersion.ir_sha256,
            DocumentVersion.ir_size_bytes,
        ).where(DocumentVersion.id == version_id, DocumentVersion.tenant_id == job.tenant_id)
    ).first()
    if row is None:
        raise JobStateError(
            f"任务 {job.job_id} 指向的版本 {version_id} 在租户 {job.tenant_id} 下不存在",
            detail={"job_id": job.job_id, "version_id": version_id, "tenant_id": job.tenant_id},
        )
    slot = _VersionSlot(
        status=str(row[0]),
        ir_bucket=row[1],
        ir_object_key=row[2],
        ir_sha256=row[3],
        ir_size_bytes=row[4],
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
    require_entry(StatusWriter.CHUNK, VersionStatus(slot.status))
    return slot


def _ir_location(slot: _VersionSlot, *, job: ClaimedJob, document_id: int) -> IrLocation:
    """四列坐标拼成 `load_ir` 的入参，缺一即 409。

    `require_filled` 把空串与纯空白也算缺：`ir_object_key=""` 是写得进库的，走到桶侧报出来是
    「对象不存在」——看的人以为 IR 被删了，实际是坐标从来没落住。`ir_size_bytes` 不能省：
    `load_ir` 的顺序是「先比长度、再比摘要」，没长度就读回一截被截断的 JSON，那一截**可能**刚好
    解得出一个缺节点的计划（`from_json_bytes` 只验结构），比摘要不符更难查。

    `IrLocation.__post_init__` 对摘要格式抛裸 `ValueError`（→ 500 形状），这里刻意不重抄那道校验：
    同一形状的判据写两处，迟早只改一处（`keys.py` 的口径）。能写出坏摘要的路径本来就在库里。
    """
    owner = f"版本 {job.version_id}"
    bucket = require_filled(
        "ir_bucket",
        slot.ir_bucket,
        job=job,
        owner=owner,
        document_id=document_id,
        outcome=_IR_OUTCOME,
    )
    object_key = require_filled(
        "ir_object_key",
        slot.ir_object_key,
        job=job,
        owner=owner,
        document_id=document_id,
        outcome=_IR_OUTCOME,
    )
    sha256 = require_filled(
        "ir_sha256",
        slot.ir_sha256,
        job=job,
        owner=owner,
        document_id=document_id,
        outcome=_IR_OUTCOME,
    )
    size_bytes = require_filled(
        "ir_size_bytes",
        slot.ir_size_bytes,
        job=job,
        owner=owner,
        document_id=document_id,
        outcome=_IR_OUTCOME,
    )
    return IrLocation(bucket=bucket, object_key=object_key, sha256=sha256, size_bytes=size_bytes)


def _require_something_to_index(plan: ChunkPlan, *, job: ClaimedJob, version_id: int) -> None:
    """空计划判死，且**不落到 `write_chunks`**：那层合法接受空计划并落 0 行（口径见其文件头）。

    detail 带上分块层的 note 码而不是正文：`NO_RETRIEVABLE_CHUNKS` 的 `detail` 是一句人读的话，
    进 `last_error` 时会被截（`ERROR_TEXT_MAX_LENGTH`），而码是稳定的、可以直接分派处置。
    """
    if plan.drafts:
        return
    raise ChunkNothingToIndexError(
        f"版本 {version_id} 按当前切法一块都切不出来",
        detail={
            "job_id": job.job_id,
            "version_id": version_id,
            "note_codes": tuple(note.code.value for note in plan.notes),
        },
    )


def _advance_to_indexing(
    session: Session, *, job: ClaimedJob, version_id: int, before: str
) -> None:
    """一条 UPDATE 只推 `status`，然后回读判定（不信 rowcount，规矩 12）。

    谓词带 `tenant_id`（规矩 14）与「状态在入口集内」。状态那一半用 `type_coerce` 而不是 `cast`：
    要的是「别给这一列套 Enum 结果处理器」，不是「让数据库做一次类型转换」——后者在两种方言上是两
    串不同的 SQL。定案出处 `indexing/chunks.py:_require_readable_enums`，同一取舍。

    谓词挡的是「EMBED 已把这一版推到 READY，一次 CHUNK 重放又把它倒回 INDEXING」——那不打报错，
    只让文档看起来退回上一跳。回读两支分开 reason（规矩 10）：行整个没了 → `version_missing`
    （重放也不会更好，要查是谁删的）；档位不是 INDEXING → `status_not_written`（并发把它推走了，
    等一等就自己走对）。两支互顶就把两种处置压成一条日志。
    """
    goal = VersionStatus.INDEXING
    authorize(StatusWriter.CHUNK, VersionStatus(before), goal)
    accepted = sorted(item.value for item in entry_states(StatusWriter.CHUNK))
    session.execute(
        update(DocumentVersion)
        .where(
            DocumentVersion.id == version_id,
            DocumentVersion.tenant_id == job.tenant_id,
            type_coerce(DocumentVersion.status, String()).in_(accepted),
        )
        .values(status=goal)
    )
    after = session.execute(
        select(cast(DocumentVersion.status, String())).where(
            DocumentVersion.id == version_id, DocumentVersion.tenant_id == job.tenant_id
        )
    ).first()
    coords = {"job_id": job.job_id, "version_id": version_id}
    if after is None:
        raise StateConflictError(
            f"推档到 {goal.value} 时版本 {version_id} 的行已不在本租户下",
            detail={**coords, "reason": "version_missing"},
        )
    current = str(after[0])
    if current != goal.value:
        raise StateConflictError(
            f"版本 {version_id} 的状态未被本次写入推到 {goal.value}（现为 {current}）",
            detail={**coords, "current": current, "reason": "status_not_written"},
        )


def _queue_embed(
    session: Session,
    *,
    job: ClaimedJob,
    version_id: int,
    document_id: int,
    result: ChunkWriteResult,
) -> None:
    """同事务排 EMBED，快照带上**实际落库**的分块数。

    幂等键的轮次段取 `job.attempts`（领取之后的计数），不是 `FIRST_ATTEMPT`：写死 1 会让「第 2 轮
    重切排出的 EMBED」撞上第一轮那条**已经终态**的行，`enqueue` 回读旧行直接返回——表现是「重切跑了、
    向量没重算」，且零报错。`keys.py` 那条口径在这一跳第一次有生产调用方。

    计数取 `result.chunk_ids` 而不是 `len(plan.drafts)`：`write_chunks` 刚回读比过数，拿它的产物等于
    把「计划说几块」与「库里有几块」这两件事一次说完。`EXPECTED_CHUNKS_KEY` 从 `handlers.py` 导入
    而不是重抄字面串——生产者与消费者（`hop_embed._report_drift`）必须指向同一个键，抄两份会在改名
    时静默断链，而那条断链的表现是 EMBED 再也不报快照漂移，没有任何地方说它已经不看这个数了。
    """
    enqueue(
        session,
        tenant_id=job.tenant_id,
        kind=JobKind.EMBED,
        dedupe_key=hop_dedupe_key(JobKind.EMBED, version_id, job.attempts),
        document_id=document_id,
        version_id=version_id,
        payload={EXPECTED_CHUNKS_KEY: len(result.chunk_ids)},
        request_id=job.request_id,
    )


def _report_chunk_drift(
    on_drift: Callable[[Mapping[str, object]], None],
    *,
    job: ClaimedJob,
    version_id: int,
    result: ChunkWriteResult,
) -> None:
    """两族痕：重切账目、分块层的有损 note。两族可能同时成立，所以**不 early-return**。

    第一族说的是「哪几行的向量不必重算」——`reused_ordinals` 与 `inserted_ordinals` 分开给，合成一个
    数 EMBED 侧的账就对不上（`services/indexing/__init__.py` 早就写明这两个集合的去处）。首切
    （既无复用也无删除）不发痕：否则每篇新文档都自带一条噪声，而噪声一多没人看。

    第二族逐条发，不聚合成计数：`ChunkNote.ordinal` 是要指到具体哪一块超了索引舒适区的。note 只说
    「有损面」，不改变结果——`chunking` 是「只留痕不裁决」的纯函数层，处置权在这一跳，而这一跳的
    处置就是照写 + 说出来（超舒适区不等于超列容量，块照样能入库）。
    """
    if result.reused_ordinals or result.deleted:
        on_drift(
            {
                "job_id": job.job_id,
                "version_id": version_id,
                "reason": _REASON_RECUT,
                "reused": result.reused_ordinals,
                "inserted": result.inserted_ordinals,
                "deleted": result.deleted,
            }
        )
    for note in result.notes:
        on_drift(
            {
                "job_id": job.job_id,
                "version_id": version_id,
                "reason": _REASON_NOTES,
                "code": note.code.value,
                "ordinal": note.ordinal,
                "detail": note.detail,
            }
        )
