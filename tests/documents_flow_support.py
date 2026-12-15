"""步 AD 串链用例**两档共用**的支撑件：对外契约的字面集合、SSE 拆帧、作业台账的窄读。

拆出来不是为了省事，是为了**同一套判据不许有两份**。Lite 档（`test_documents_flow.py`）与
真栈档（`test_documents_flow_server.py`）按规矩 24 必须分开报数，但它们断的是同一条链——
「详情十四键 / 回执九键 / 删除四键 / done 帧键集」这些字面集合若在两份文件里各抄一遍，
改端点时就会出现「一份红一份绿」，而绿的那份读起来像契约没变过。字面值只住一处，两档同 import。

**这里不放任何「与档位有关」的量具**：读索引行的形状（Lite 的 `query` 与 standalone 的 `query`
参数集不同）、建集合/建桶的装配、断言用的档位读数都留在各自那份里。共用「说什么」，
不共用「怎么量」——后者一混，两档的读数差异就会被压成一条共同措辞，而那正是本步最不该发生的事。

**但库面窄读是档位无关的**（`jobs_of` 与下面 `*_of` 那一族）：同一个 `factory`、同一套「只取列 +
枚举走 CAST」的语句（规矩 11）。两档各写一份就会漂成「一份带 CAST、一份整实体读」，而后者在真
MySQL 上不是报错而是**静默折成空串**——那种漂移在替身级永远读不出来。所以它只有一份，在这里。

名字不带下划线前缀（跨模块引用的东西写不成私有名），口径同 `documents_api_support.py`。
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import String, cast, func, select
from sqlalchemy.orm import Session, sessionmaker

from kb.db.models import Chunk, Document, DocumentVersion, IngestJob
from kb.db.models.enums import JobKind, JobStatus
from kb.workers import JobHandler, run_once

#: 领到底的上界。整链六轮（PARSE / ACL / CHUNK / EMBED / INDEX / ACL）+ 授权后一轮 = 7，
#: 取 12 留余量。**超上限还领得到东西时红话打出已领序列**，比「循环没退出」可定位得多
#: （同 `test_mainline_lite._ROUND_CAP` 的那条理由，值不一样是因为串链多排了授权那一轮）。
ROUND_CAP = 12

#: 业务时钟：naive UTC（`run_once` 的 `now` 拒绝 aware）。它不等于墙上时钟，但本文件的断言
#: 一律**不**拿它去比 `finished_at` ——注册表不注入 clock，那些列走真 `utc_now`，
#: 断「非空」才是对的断言（比一个没参与判定的数会让红落在「入口给不给时钟」上）。
CLOCK = datetime(2026, 12, 15, 8, 30, 0, tzinfo=UTC).replace(tzinfo=None)

# ---------------------------------------------------------------- 对外字面集合

#: 上传回执的九键不在这里——它是 `documents_api_expectations` 的既有真值（步 AC 起被详情
#: 小节引用一次），本文件只 import 它，不重抄。

#: 详情十四键，逐字对齐 `api/documents.py:_document_reads`。
DETAIL_KEYS = frozenset(
    {
        "document_id",
        "kb_id",
        "title",
        "file_name",
        "mime_type",
        "size_bytes",
        "file_sha256",
        "source",
        "acl_level",
        "status",
        "version_no",
        "current_version_id",
        "created_at",
        "updated_at",
    }
)

#: 列表元素五列。**这条没有机器闸**（`test_api_docs.py` 的字段表只比 `data` 顶层），
#: 所以它必须与 `api/documents.py:_document_list_row` 同步人审——措辞抄自那一格的注释。
LIST_ELEMENT_KEYS = frozenset({"document_id", "kb_id", "title", "created_at", "updated_at"})

#: 列表的 `data` 只有一格，游标的两枚信号在**信封顶层**的 `meta` 里（全仓第一枚带 `meta` 的
#: 成功体）。把它们并进来就同时违反「字段表对拍只比 data 顶层」与「分页判据不许藏进业务负载」。
LIST_KEYS = frozenset({"documents"})
META_KEYS = frozenset({"has_more", "next_before_id"})

#: 删除成功体四键，平铺不嵌一层。
REMOVAL_KEYS = frozenset({"document_id", "deleted_at", "already_applied", "jobs_rejected"})

#: 授权写端三键（`api/acl.py:_change_reads`）。本串链只用 `result == "created"` 那一支，
#: 但键集钉全：`job_id` 在场才说明「同一事务里派了重算作业」这件事真的发生了。
GRANT_KEYS = frozenset({"result", "grant_id", "job_id"})

#: `POST /v1/documents/{id}/acl` 的四种 `result` 之一。串链走的是「新建」那一支。
GRANT_CREATED = "created"

#: 授权请求体里的主题类型字面量（`PrincipalType.USER.value`）。写成串而不是 import 枚举是有意的：
#: 这里是**客户端提交的东西**，服务端把它翻成什么是被测内容；把它 import 进来，
#: 「翻错了枚举」这一类失败就变成用例与实现共用同一个符号、永远绿。
PRINCIPAL_USER = "user"

#: HTTP 侧冻结留痕的前缀（`services/documents/removal.py:_FREEZE_TOKEN`）。
HTTP_FREEZE_PREFIX = "document_deleted:"

#: worker 侧墓碑留痕的前缀（`workers/runner.py:_failure_text` 的「类名: 消息」形状，
#: 类名是 `JobDocumentDeletedError`）。**它与上一枚刻意是两个串**：两族顶替了就查不出
#: 该动排点还是动持有者（规矩 10），所以串链第 3 发用例要同时看见两族各自的字面量。
#: 上移到共用件而不是两档各抄一份，是因为真栈档读到的是真 MySQL 的 `last_error` 列、
#: 替身级读到的是内存列——两份前缀一旦漂成两个串，「谁判死的」那句话就只在其中一档可读。
WORKER_TOMBSTONE_PREFIX = "JobDocumentDeletedError:"

#: 授权请求体的 `reason`：`api/acl.py:107` 把它标成 `Body(min_length=1, ...)`，**必填**。
#: 留一句业务理由而不是空串占位——空串过不了那道闸，而一个语义不明的串会让读者以为它在被断言。
GRANT_REASON = "跨部门协作需要查阅报销制度"

# ------------------------------------------------------------------ 链路的字料

#: 主链那一篇。**四节、每节两句**：`chunk_max_tokens=48` 下这才切得出多块——「多块」是
#: 「索引里有多行、召回断集合而不是断单行」的前提，一块的文档让那些负断言全都变成恒真。
#: 正文里的「发票原件 / 行程单」是查询词，必须出现在正文中（否则召不回是因为不相关，
#: 而不是因为收权，那条负断言什么都没说）。
FLOW_NAME = "差旅报销制度.md"
FLOW_MD = (
    "# 差旅报销制度\n"
    "\n"
    "## 发票要求\n"
    "\n"
    "差旅报销必须提供增值税发票原件，同时附行程单。发票遗失需要书面说明并抄送财务负责人。\n"
    "\n"
    "## 额度标准\n"
    "\n"
    "市内交通每人每天不超过一百元，住宿按职级上限据实报销，餐费按自然月包干发放。\n"
    "\n"
    "## 审批流程\n"
    "\n"
    "单笔超过两千元的报销需要总经理审批，其余由部门负责人确认后即可提交财务。\n"
    "\n"
    "## 打款时间\n"
    "\n"
    "财务在每周三集中打款，遇节假日顺延到下一个工作日。名单见内网公告。\n"
)

#: 对照篇（冻结用例的**正对照**）。它证明「A 的作业不再被领走」是冻结生效，而不是 worker 停了、
#: 队列空了或 handler 装配坏了——所以它的正文与 FLOW_MD 一个字都不重，摘要与去重键也不会撞。
PEER_NAME = "服务器采购手册.md"
PEER_MD = (
    "# 服务器采购手册\n"
    "\n"
    "## 型号清单\n"
    "\n"
    "服务器采购需要先提交配置清单，由平台部汇总后统一询价并走集团框架协议。\n"
    "\n"
    "## 到货验收\n"
    "\n"
    "设备到货后三天内完成验收，验收单扫描件上传到资产系统归档。\n"
)

#: 检索与问答用的同一句问法。**「发票」必须在正文里**（见 FLOW_MD 的注释），
#: 「总经理」刻意不在——那条词属另一个用例族，留着只会让本串的召回断言多一个自由度。
QUERY = "差旅报销 发票 原件"
QUESTION = "差旅报销要什么材料"

#: 答案剧本。**带 `[1]`** 才是一条真引用答案（编号从 1 起），而串链要断的就是
#: 「这个角标回溯得到那篇上传的文档」。答案质量刻意不主张（步 P 同一取舍）。
ANSWER_TEXT = "按制度差旅报销需提供增值税发票原件并附行程单 [1]。"

#: 软删后的检索形状：索引行**仍在**（`removal.py` 口径四：不碰索引），所以 `dense_hits` 仍 > 0，
#: 而 `chunks` 空、`dropped` 点名引用层那一档。这一对同时在场才是「证的是引用层谓词」的证据。
DROP_DOCUMENT_DELETED = "document_deleted"

#: 引用层摘掉全部来源时，问答交回的拒答码。
REFUSAL_ALL_DROPPED = "all_citations_dropped"

# ------------------------------------------------------------------------ SSE


def frames_of(response: Any) -> list[tuple[str, dict[str, Any]]]:
    """从**真响应正文**里拆帧（哑解析器：只拆不判，认不出的块直接抛）。

    不复用 `test_api_chat.frames_of`：那一份带 `assert status == 200` 的语义，而串链里
    「删了之后问出去」那一发也要拆帧，200 是它的**被测结论**而不是前置条件。两份混成一份，
    最省事的做法是让前置吃掉结论——所以这里干脆不判状态码，让调用方自己断。
    """
    frames: list[tuple[str, dict[str, Any]]] = []
    for block in response.text.split("\n\n"):
        stripped = block.strip()
        if not stripped:
            continue
        name = ""
        payload = ""
        for line in stripped.splitlines():
            if line.startswith("event: "):
                name = line[len("event: ") :]
            elif line.startswith("data: "):
                payload = line[len("data: ") :]
        assert name and payload, f"帧缺事件名或缺 data：{block!r}"
        frames.append((name, dict(json.loads(payload))))
    assert frames, "真响应里一帧 SSE 都没有"
    return frames


def frame_of(frames: Sequence[tuple[str, Any]], wanted: str) -> dict[str, Any]:
    hits = [data for name, data in frames if name == wanted]
    assert len(hits) == 1, f"{wanted} 帧应有恰好一帧，实得 {len(hits)}"
    return dict(hits[0])


def joined_deltas(frames: Sequence[tuple[str, Any]]) -> str:
    """把 delta 帧的正文按帧序拼回来。「拼接串 == 落库正文」这条边靠它才不是自证。"""
    return "".join(str(data.get("text", "")) for name, data in frames if name == "delta")


# -------------------------------------------------------------------- 库面窄读


@dataclass(frozen=True, slots=True)
class JobRow:
    """一条 `ingest_job` 的读数。**只装窄列**，且 `kind` / `status` 是 cast 出来的原始串。

    两个理由：规矩 11（枚举列整实体读在两种方言上是两种坏法）与规矩 10（冻结的两半必须分得开——
    「谁把这行判死的」住在 `last_error` 的前缀里，`document_deleted:` 是 HTTP 侧那半，
    `JobDocumentDeletedError:` 是 handler 入口那半，顶替了就看不出该查排点还是查持有者）。
    """

    job_id: int
    document_id: int | None
    kind: str
    status: str
    attempts: int
    last_error: str | None


def jobs_of(
    factory: sessionmaker[Session], *, document_id: int | None = None
) -> tuple[JobRow, ...]:
    """作业台账。可选按 `document_id` 过滤，按 id 升序（= 插入序 = 排点序）。"""
    stmt = select(
        IngestJob.id,
        IngestJob.document_id,
        cast(IngestJob.kind, String()),
        cast(IngestJob.status, String()),
        IngestJob.attempts,
        IngestJob.last_error,
    ).order_by(IngestJob.id)
    if document_id is not None:
        stmt = stmt.where(IngestJob.document_id == document_id)
    with factory() as session:
        rows = session.execute(stmt).all()
    return tuple(
        JobRow(
            job_id=int(row[0]),
            document_id=None if row[1] is None else int(row[1]),
            kind=str(row[2]),
            status=str(row[3]),
            attempts=int(row[4]),
            last_error=None if row[5] is None else str(row[5]),
        )
        for row in rows
    )


def statuses(jobs: Sequence[JobRow]) -> dict[str, str]:
    """kind → status 的一张薄表。串链里每档恰好一行（单线程、无重放），所以这个投影是无损的；
    「按档点名」因此读得懂，而不必让每条用例各自重排一遍 `JobRow` 的元组。"""
    return {row.kind: row.status for row in jobs}


def version_flags_of(factory: sessionmaker[Session], version_id: int) -> tuple[bool, str]:
    """(is_active, status)。逐列 + CAST：整实体读会撞枚举列的行加载期炸点（规矩 11）。

    两列成对读是有必要的：档位由 CHUNK 推 `indexing`、由激活翻 `ready`，而 `is_active` 只有
    `services/ingest/activation.py` 一个写者——**一次半途冻结该留下「档位停在 parsing 且
    is_active 仍是假」这一对**，只看其中一列就分不清「没跑到」与「跑到了没翻牌」。
    """
    with factory() as session:
        row = session.execute(
            select(DocumentVersion.is_active, cast(DocumentVersion.status, String())).where(
                DocumentVersion.id == version_id
            )
        ).one()
    return bool(row[0]), str(row[1])


def document_pointer_of(factory: sessionmaker[Session], document_id: int) -> tuple[int | None, Any]:
    """(current_version_id, deleted_at)。墓碑只该动后者——那是 `removal.py` 口径三的形状。"""
    with factory() as session:
        row = session.execute(
            select(Document.current_version_id, Document.deleted_at).where(
                Document.id == document_id
            )
        ).one()
    return (None if row[0] is None else int(row[0]), row[1])


def chunk_count_of(factory: sessionmaker[Session], document_id: int) -> int:
    """本篇的 `chunk` 行数（按 `document_id` 计——串链里每篇只有一个版本，按文档数更直白）。

    它用来区分两件事：「作业没被领走」与「作业领走了但一个块都没写」。后者才是 CHUNK 入口
    那道墓碑判定该留下的形状，只断作业状态分不出这两层（规矩 10）。
    """
    with factory() as session:
        return int(
            session.scalar(
                select(func.count()).select_from(Chunk).where(Chunk.document_id == document_id)
            )
            or 0
        )


def ir_coords_of(factory: sessionmaker[Session], version_id: int) -> tuple[Any, Any, Any, Any]:
    """IR 四坐标原样读回，**不做「非空」断言**。

    它与 `mainline_stack_support.ir_view` 刻意相反：那一份只在前一跳成功后用，缺坐标当场红；
    本串链要的恰是「半途掐死没留下半个坐标」，所以这里交原值（四个都该是 NULL），让用例自己判。
    分成两个函数而不是给 `ir_view` 加一个 `allow_null=` 开关：开关一开，那条「非空」判据就从
    默认路径上退场了，而它是主文件的地基。
    """
    with factory() as session:
        row = session.execute(
            select(
                DocumentVersion.ir_bucket,
                DocumentVersion.ir_object_key,
                DocumentVersion.ir_sha256,
                DocumentVersion.ir_size_bytes,
            ).where(DocumentVersion.id == version_id)
        ).one()
    return tuple(row)  # type: ignore[return-value]


def raw_coords_of(factory: sessionmaker[Session], document_id: int) -> tuple[str, str, int]:
    """`document` 的原件三坐标（对象键、摘要、字节数）。

    **桶名不在这里**：它出自 `ObjectStoreConfig.from_settings`，是部署事实而不是行上的列
    （`hop_parse._read_raw_slot` 同样只读这四列，桶由入口递给它）。在这里拼一个桶名字面量
    就是给「两处各读一次配置」那条漂移开第二个真值源。

    真栈档拿它做「软删不碰对象」的第一次真读数（`removal.py` 口径四）：软删之后按这三坐标
    仍能 `fetch_bytes` 回原文，才说得上「可撤销」而不是「只能重灌」。
    """
    with factory() as session:
        row = session.execute(
            select(Document.object_key, Document.file_sha256, Document.size_bytes).where(
                Document.id == document_id
            )
        ).one()
    assert row[0] and row[1] and row[2] is not None, f"原件坐标不全：{row}"
    return str(row[0]), str(row[1]), int(row[2])


def drain(
    factory: sessionmaker[Session],
    handlers: Mapping[JobKind, JobHandler],
    *,
    worker_id: str = "flow-worker",
    cap: int = ROUND_CAP,
    stop_after: int | None = None,
) -> list[tuple[str, str, int]]:
    """一轮一轮领到底，返回每轮的 `(kind, 结算状态, job_id)`（领取序）。

    `stop_after` 给冻结那两发用：它们要的是「链路跑到中段时停住」，而不是「跑空」。留成
    `drain` 的一个入参而不是另写一个驱动器，是为了让「跑了几轮」这件事在两发里说的是
    同一句话——分成两个函数后，「一轮领几条」那条前提就会只写在其中一份里。

    `run_once` 一次只领一条（`runner.RUN_ONCE_BATCH = 1`），所以**轮次数 == 领到的 job 数**，
    这句是串链里「排点闭合」那条断言的量具：序列对得上，才说得上「PARSE 排的 CHUNK、
    CHUNK 排的 EMBED、EMBED 结算后排的 INDEX」。

    每轮单开一个 Session 并当场关闭——`run_once` 自己在领取与结算两处提交，不留待提交的东西，
    所以短 Session 与常驻 worker 的用法一致，也不会让测试这边握着一条长事务去和端点那边抢库锁。
    """
    rounds: list[tuple[str, str, int]] = []
    for _ in range(cap):
        with factory() as session:
            batch = run_once(session, worker_id=worker_id, now=CLOCK, handlers=handlers)
        if not batch:
            return rounds
        assert len(batch) == 1, f"一轮领到 {len(batch)} 条，与 `RUN_ONCE_BATCH = 1` 不符"
        result = batch[0]
        rounds.append((result.kind.value, result.settled_as.value, int(result.job_id)))
        if stop_after is not None and len(rounds) >= stop_after:
            return rounds
    msg = f"领到第 {cap} 轮仍未见底，已领序列：{rounds}"
    raise AssertionError(msg)


def succeeded_only(rounds: Sequence[tuple[str, str, int]]) -> list[str]:
    """把「不是 succeeded 的那一轮」挑出来报错，绿的时候只给 kind 序列。

    分成两个函数而不是一条断言塞进 `drain`：串链里**刻意有**落 `rejected` 的轮次（墓碑那一族），
    把「全部成功」写进驱动器就会让那格没法用同一个量具跑。
    """
    bad = [
        (kind, status, job_id)
        for kind, status, job_id in rounds
        if status != JobStatus.SUCCEEDED.value
    ]
    assert not bad, f"有轮次没跑成：{bad}"
    return [kind for kind, _status, _job_id in rounds]
