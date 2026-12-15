"""上传受理（`services/ingest/intake.py`）：闸门次序、去重短路、补偿方向。

`intake.py` 的 docstring 三处指名引用本文件，都是「分段自洽过、跨段才分叉」的那一类锚点：

1. `FILE_NAME_MAX_LENGTH` / `TITLE_MAX_LENGTH` 与 `document` 列宽、`FORMAT_MIMES` 最长值与
   `document.mime_type` 的 `String(128)`——**从模型元数据读，不写字面量**。写死 512 的用例在
   有人把列宽改成 255 时照样绿，而那条改动在真库上是 1406。
2. `_UNKNOWN_UPLOADER_MESSAGE` 与 `services/retrieval/principals.py` 那句**逐字相同**。两处产地
   是刻意的（受理层不 import 检索层，否则一次上传要拖进整串检索与生成的 import），
   但同句是安全断言（不同句 = 可用一次请求枚举用户 id），所以只能靠对拍钉住。
3. `INTAKE_STATUS` 与 `states.TRANSITIONS[INTAKE]` 是同一件事的两处写法。

断言的重心放在**失败路径不留痕迹**上：设计 §5 承诺「413/415/422 全在落库前」，而这句的反面
形状——半个 version 卡在 PARSING、库里多一行没人认领的文档——在成功路径上完全看不出来。
每条负断言都配同用例内的正对照（CLAUDE.md「负断言要有正对照」那条），否则「没写」与
「压根没跑到那一步」同形。

真跑的是 SQLite + 内存对象存储替身；RustFS 与真 MySQL 上的 1406/1062 形状不在本文件的
证明范围内（见 `test_storage_rustfs.py` / `*_mysql.py`）。
"""

from __future__ import annotations

import ast
import hashlib
import inspect
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import String, cast, func, select, text

from factories import (
    make_department,
    make_document,
    make_kb,
    make_tenant,
    make_user,
    make_version,
)
from kb.core.errors import NotFoundError, PermissionDeniedError, ValidationError
from kb.db.models.common import utc_now
from kb.db.models.content import (
    FILE_NAME_MAX_LENGTH,
    TITLE_MAX_LENGTH,
    Document,
    DocumentVersion,
)
from kb.db.models.enums import (
    JobKind,
    JobStatus,
    KnowledgeBaseStatus,
    UserStatus,
    VersionStatus,
)
from kb.db.models.job import IngestJob
from kb.services.acl import AclTrigger, dedupe_key
from kb.services.ingest import intake as intake_module
from kb.services.ingest.intake import (
    FIRST_VERSION_NO,
    INTAKE_STATUS,
    IntakeResult,
    accept_upload,
)
from kb.services.ingest.keys import hop_dedupe_key
from kb.services.ingest.states import TRANSITIONS, StateConflictError, StatusWriter, authorize
from kb.services.parsing.errors import (
    EmptyParseError,
    ParseTooLargeError,
    UnsupportedFormatError,
)
from kb.services.parsing.ir import SourceFormat
from kb.services.parsing.registry import FORMAT_MIMES
from kb.services.storage.raw_store import RawIntegrityError
from kb.workers.dispatch import TRIGGER_PAYLOAD_KEY
from storage_fakes import BUCKET, _StubStorage

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

MAX_BYTES = 1 << 20
MD_BODY = "# 差旅报销制度\n\n国内出差需提前一周申请。\n"
TEXT_BODY = "国内出差需提前一周申请，超出部分自行承担。\n"


class _Ctx:
    """一次用例的世界：租户、知识库、部门、上传人，外加一个存储替身。

    id 一律在构造时就取走存成标量（`kb_id` / `user_id` / `dept_id` / `tenant_id`）。
    这不是简写：脏值用例会把 ORM 对象 expire 掉，之后再碰 `self.kb.id` 会**为了读主键而整行
    重载**，而重载走的正是 `enum_column` 的行加载期结果处理器——于是本文件里那条
    「脏值不该变成 500」的用例，会在**测试自己的辅助代码**里抛 `LookupError` 而红。
    测试替身撞上的那道炸点，和被测代码要绕开的炸点是同一道；把它挪出判据，断言才指向实现。
    """

    def __init__(self, session: Session, storage: _StubStorage | None = None) -> None:
        self.session = session
        self.storage = storage if storage is not None else _StubStorage()
        self.tenant = make_tenant(session, "acme")
        self.dept = make_department(session, self.tenant, "财务部")
        self.user = make_user(
            session, self.tenant, "uploader", display_name="上传人", primary_dept_id=self.dept.id
        )
        self.kb = make_kb(session, self.tenant, "hr")
        self.tenant_id = self.tenant.id
        self.dept_id = self.dept.id
        self.user_id = self.user.id
        self.kb_id = self.kb.id

    def upload(self, **overrides: Any) -> IntakeResult:
        kwargs: dict[str, Any] = {
            "raw": MD_BODY.encode(),
            "file_name": "差旅制度.md",
            "kb_id": self.kb_id,
            "tenant_id": self.tenant_id,
            "uploader_id": self.user_id,
            "bucket": BUCKET,
            "max_bytes": MAX_BYTES,
        }
        kwargs.update(overrides)
        return accept_upload(self.session, self.storage, **kwargs)

    def counts(self) -> tuple[int, int, int]:
        """(document, document_version, ingest_job) 三张表的行数。

        不含租户 / 知识库 / 用户 / 部门——那些是本用例自己造的夹具，把它们数进来会让
        「闸门没落库」这句断言永远为假。
        """
        return (
            _count(self.session, Document),
            _count(self.session, DocumentVersion),
            _count(self.session, IngestJob),
        )


def _count(session: Session, model: type) -> int:
    return int(session.scalar(select(func.count()).select_from(model)) or 0)


def _dirty_status(session: Session, table: str, row_id: int, value: str) -> None:
    """绕过枚举列写一个成员外的值。

    必须走 `text()`：`enum_column` 的写入侧绑参在 SQLite 上不生成 CHECK（CLAUDE.md
    「枚举列的读路径」那条实测），但 ORM 会把成员名校验一遍，脏值压根落不下去——
    而库里恰恰可能有这种行（删了枚举成员后旧行立刻落在成员外）。
    """
    session.execute(
        text(f"UPDATE {table} SET status = :v WHERE id = :i"), {"v": value, "i": row_id}
    )
    session.expire_all()


# --- 锚点：列宽与常量（docstring 指名的三条比对） ------------------------------------


def test_the_name_constants_are_the_column_widths() -> None:
    """常量必须**就是**列宽，从模型元数据读而不是写死数字。"""
    columns = Document.__table__.columns

    assert columns["file_name"].type.length == FILE_NAME_MAX_LENGTH
    assert columns["title"].type.length == TITLE_MAX_LENGTH


def test_a_maximum_width_name_still_fits_the_title_column(db_session: Session) -> None:
    """两个常量**相等**不等于「标题一定装得进列」——装进去才是事实。

    `_title_of` 是 stem，比 basename 短；今天两边都是 512 所以必然成立。把
    `TITLE_MAX_LENGTH` 单独调小（一次看着无害的收窄）会让一次普通上传在 INSERT 上撞 1406，
    而那条报错指向列约束、看不出是标题推导与列宽分叉了。断的是**真落住的那一列**。
    """
    ctx = _Ctx(db_session)
    name = "乙" * (FILE_NAME_MAX_LENGTH - 3) + ".md"

    result = ctx.upload(file_name=name)

    document = db_session.get(Document, result.document_id)
    assert document is not None
    assert document.title == "乙" * (FILE_NAME_MAX_LENGTH - 3)
    assert len(document.title) < TITLE_MAX_LENGTH + 1


def test_every_canonical_mime_fits_the_mime_column() -> None:
    """最长的规范 mime 必须装得进 `document.mime_type`。

    两个 OOXML 的 mime 是 71 字符，离 128 还有余量；加一个更长的值而不同步列宽，
    SQLite 上看不见，真库是 1406——而那条报错发生在 INSERT 上，看不出是「表里加了个格式」。
    """
    longest = max(len(value) for value in FORMAT_MIMES.values())

    assert longest == 71
    assert longest < Document.__table__.columns["mime_type"].type.length  # type: ignore[operator]


def test_the_unknown_uploader_sentence_matches_the_retrieval_one() -> None:
    """两条链路各写一份同一句话，逐字比对是唯一能钉住它的办法。

    分叉之后「查无此人」在检索侧与受理侧长成两种形状，而两侧都必须**不可区分**
    （不存在 / 跨租户 / 已软删），所以差分响应面一旦张开就没人会去查。
    """
    from kb.services.retrieval.principals import _unknown_user

    ours = intake_module._UNKNOWN_UPLOADER_MESSAGE

    assert ours == _unknown_user().message


def test_the_intake_status_is_the_edge_declared_in_the_table() -> None:
    """模块导入期那次 `authorize` 只证明边存在，这条钉「两处写法没分叉」。"""
    assert TRANSITIONS[StatusWriter.INTAKE] == frozenset({(None, INTAKE_STATUS)})
    assert INTAKE_STATUS is VersionStatus.PARSING
    assert FIRST_VERSION_NO == 1


def test_an_edge_the_table_does_not_declare_is_a_bare_value_error() -> None:
    """上一例的 `authorize` 不是装饰——闸门本身必须真的会挡。

    若 `authorize` 变成一个空函数，模块导入期那句永远绿，而「有人把 INTAKE 那行改成 READY」
    就成了运行期没人拦得住的写坏。表外迁移抛 `ValueError`（500）而不是 409：那是**代码**的
    形状错了，不是数据冲突（`states.py:authorize` 与 `require_entry` 的分工）。
    """
    with pytest.raises(ValueError, match="表外迁移"):
        authorize(StatusWriter.INTAKE, None, VersionStatus.READY)


# --- 闸门次序：任何一步失败都不留行、不留对象 ---------------------------------------


def _kb_of_other_tenant(ctx: _Ctx) -> dict[str, Any]:
    other = make_tenant(ctx.session, "other")
    return {"kb_id": make_kb(ctx.session, other, "hr2").id}


def _soft_deleted_kb_of(ctx: _Ctx) -> dict[str, Any]:
    kb = make_kb(ctx.session, ctx.tenant, "gone")
    kb.deleted_at = utc_now()
    ctx.session.flush()
    return {"kb_id": kb.id}


def _kb_archived(ctx: _Ctx) -> dict[str, Any]:
    _dirty_status(ctx.session, "knowledge_base", ctx.kb_id, KnowledgeBaseStatus.ARCHIVED.value)
    return {"kb_id": ctx.kb_id}


def _kb_status_dirty(ctx: _Ctx) -> dict[str, Any]:
    _dirty_status(ctx.session, "knowledge_base", ctx.kb_id, "ghostly")
    return {"kb_id": ctx.kb_id}


def _user_of_other_tenant(ctx: _Ctx) -> dict[str, Any]:
    other = make_tenant(ctx.session, "other")
    return {"uploader_id": make_user(ctx.session, other, "foreign").id}


def _soft_deleted_user_of(ctx: _Ctx) -> dict[str, Any]:
    user = make_user(ctx.session, ctx.tenant, "left")
    user.deleted_at = utc_now()
    ctx.session.flush()
    return {"uploader_id": user.id}


@pytest.mark.parametrize(
    ("expected", "mutate"),
    [
        pytest.param(ParseTooLargeError, lambda _c: {"raw": b"x" * 64, "max_bytes": 8}, id="413"),
        pytest.param(EmptyParseError, lambda _c: {"raw": b""}, id="empty_upload"),
        pytest.param(ValidationError, lambda _c: {"file_name": "   "}, id="blank_name"),
        pytest.param(
            ValidationError,
            lambda _c: {"file_name": "甲" * (FILE_NAME_MAX_LENGTH + 1)},
            id="name_too_long",
        ),
        pytest.param(
            ValidationError,
            lambda _c: {"file_name": "a/b/"},
            id="empty_after_basename",
        ),
        pytest.param(NotFoundError, lambda _c: {"kb_id": 999_999}, id="kb_missing"),
        pytest.param(NotFoundError, _kb_of_other_tenant, id="kb_cross_tenant"),
        pytest.param(NotFoundError, _soft_deleted_kb_of, id="kb_soft_deleted"),
        pytest.param(StateConflictError, _kb_archived, id="kb_archived"),
        pytest.param(StateConflictError, _kb_status_dirty, id="kb_dirty_status"),
        pytest.param(
            PermissionDeniedError,
            lambda _c: {"uploader_id": 999_999},
            id="uploader_missing",
        ),
        pytest.param(PermissionDeniedError, _user_of_other_tenant, id="uploader_cross_tenant"),
        pytest.param(PermissionDeniedError, _soft_deleted_user_of, id="uploader_soft_deleted"),
        pytest.param(
            UnsupportedFormatError,
            lambda _c: {
                "raw": b"\x00\x01\x02binary-not-text",
                "file_name": "blob.dat",
            },
            id="415",
        ),
    ],
)
def test_every_rejection_leaves_no_rows_and_no_object(
    db_session: Session, expected: type[Exception], mutate: Any
) -> None:
    """前七步全部排在写任何东西之前（设计 §5「413/415/422 全在落库前」）。

    断的是**五个后果一起没发生**：`document` 行、`document_version` 行、两条作业、对象。
    只断行数会漏掉「对象先落了、行没落」那个孤儿形状——那是补偿分支，不是闸门分支。
    """
    ctx = _Ctx(db_session)

    with pytest.raises(expected):
        ctx.upload(**mutate(ctx))

    assert ctx.counts() == (0, 0, 0)
    assert ctx.storage.names().count("put_object") == 0


def test_the_happy_path_lands_all_five_things(db_session: Session) -> None:
    """上一条的正对照：闸门全过时五样东西确实都在，且坐标互相对得上。

    五样 = `document` 行 + `document_version` 行 + 原件对象 + 两条作业。两条作业的分工、
    ACL 那条的 `version_id` / `payload` / 键，以及「先排 PARSE 再排 ACL」的 id 序各由下面的
    `test_intake_queues_the_content_hop_and_the_principal_hop` 与
    `test_both_intake_jobs_are_claimable_and_the_content_hop_is_queued_first` 专责，本条只数齐。
    """
    ctx = _Ctx(db_session)
    sha256 = hashlib.sha256(MD_BODY.encode()).hexdigest()

    result = ctx.upload()

    assert (result.deduped, result.job_id is not None) == (False, True)
    assert (result.file_sha256, result.size_bytes) == (sha256, len(MD_BODY.encode()))
    assert result.status == VersionStatus.PARSING.value
    assert result.mime_type == FORMAT_MIMES[SourceFormat.MARKDOWN]

    document = db_session.get(Document, result.document_id)
    version = db_session.get(DocumentVersion, result.version_id)
    job = db_session.get(IngestJob, result.job_id)
    assert document is not None and version is not None and job is not None
    assert (document.file_name, document.title, document.kb_id) == (
        "差旅制度.md",
        "差旅制度",
        ctx.kb_id,
    )
    assert (document.object_key, document.file_sha256, document.mime_type) == (
        f"raw/{ctx.tenant_id}/{document.id}/source",
        sha256,
        result.mime_type,
    )
    assert (version.document_id, version.version_no, version.status) == (
        document.id,
        FIRST_VERSION_NO,
        INTAKE_STATUS.value,
    )
    assert (job.kind, job.status, job.document_id, job.version_id) == (
        JobKind.PARSE,
        JobStatus.PENDING,
        document.id,
        version.id,
    )
    # dedupe_key 的拼串只在 keys.py 一处，这里用它自己的函数反算，不重抄格式
    assert job.dedupe_key == hop_dedupe_key(JobKind.PARSE, version.id, 1)
    assert ctx.storage.objects[(BUCKET, document.object_key)] == MD_BODY.encode()
    # 只有 put_object 一次：建桶检查不在受理的通路上（桶由部署侧预置，见 s3.py 约定）
    assert ctx.storage.names() == ["put_object"]


@pytest.mark.parametrize(
    ("field", "value", "needle"),
    [
        pytest.param("raw", "不是字节", "raw", id="raw_str"),
        pytest.param("raw", None, "raw", id="raw_none"),
        pytest.param("kb_id", 0, "kb_id", id="kb_zero"),
        pytest.param("kb_id", -3, "kb_id", id="kb_negative"),
        pytest.param("kb_id", True, "kb_id", id="kb_bool"),
        pytest.param("tenant_id", 0, "tenant_id", id="tenant_zero"),
        pytest.param("uploader_id", "7", "uploader_id", id="uploader_str"),
        pytest.param("max_bytes", 0, "max_bytes", id="max_bytes_zero"),
        pytest.param("bucket", "   ", "bucket", id="bucket_blank"),
        pytest.param("bucket", None, "bucket", id="bucket_none"),
    ],
)
def test_shape_errors_are_bare_value_error(
    db_session: Session, field: str, value: Any, needle: str
) -> None:
    """这些入参没有一个是用户能控制的，所以是 500 而不是 4xx。

    翻成 4xx 会把运维支到「让调用方换个文件」这条死路上（定案「`ValueError` 不是 API 面」）。
    `bool` 单独挡那条也要红——它是 `int` 子类，不挡就是一个 `True == 1` 的合法租户号。
    """
    ctx = _Ctx(db_session)

    with pytest.raises(ValueError, match=needle):
        ctx.upload(**{field: value})

    assert ctx.counts() == (0, 0, 0)


def test_a_non_string_file_name_is_a_programming_error(db_session: Session) -> None:
    """`file_name=None` 与「文件名为空」是两件事：前者是调用点写坏，后者是客户端给的空串。"""
    ctx = _Ctx(db_session)

    with pytest.raises(ValueError, match="file_name 必须是字符串"):
        ctx.upload(file_name=None)  # type: ignore[arg-type]

    assert ctx.counts() == (0, 0, 0)


def test_the_413_names_the_upload_knob(db_session: Session) -> None:
    """413 说「上传上限」并报出传进来的那个标量。

    借道 `ParseLimits.require_bytes` 会得到「解析上限」+ `limit_bytes` 键，指向的旋钮是
    `parse_max_bytes`——运维照那句话改，改完 D3 直接让进程起不来。
    """
    ctx = _Ctx(db_session)

    with pytest.raises(ParseTooLargeError) as excinfo:
        ctx.upload(raw=b"x" * 4096, max_bytes=1024)

    assert excinfo.value.http_status == 413
    assert "上传上限" in excinfo.value.message
    assert excinfo.value.detail == {"size_bytes": 4096, "max_bytes": 1024}


def test_an_empty_upload_is_422_not_a_storage_conflict(db_session: Session) -> None:
    """`store_raw` 也挡空 payload，但它报 409；这里必须是 422。

    409 说的是「两侧不一致，该修持旧坐标的一侧」，而这里两侧还没建起来——那个码会把人
    指向「去修存储与库的一致性」，实际要做的动作是传一个有内容的文件，方向相反。
    所以本用例真正钉的是「两个码没被合并成一个」。
    """
    ctx = _Ctx(db_session)

    with pytest.raises(EmptyParseError) as excinfo:
        ctx.upload(raw=b"")

    assert excinfo.value.http_status == 422
    assert excinfo.value.detail == {"reason": "empty_upload", "size_bytes": 0}
    assert RawIntegrityError.http_status == 409
    assert ctx.storage.names().count("put_object") == 0


# --- 受理排出两条作业：内容链与首版主体集 --------------------------------------------


def _job_ledger(session: Session, document_id: int) -> list[dict[str, Any]]:
    """按 id 升序读回该文档名下的 job 账目。

    逐列 + `cast(..., String())`（CLAUDE.md 规矩 11）：`ingest_job.kind / status` 都是
    `enum_column`，整实体读会让库里一个陌生档位抛裸 `LookupError`——而本文件恰好有把状态写成
    成员外的用例（`_dirty_status`），共用一个读法就会互相踩。
    """
    rows = session.execute(
        select(
            IngestJob.id,
            cast(IngestJob.kind, String()),
            IngestJob.version_id,
            IngestJob.dedupe_key,
            IngestJob.payload,
            IngestJob.run_after,
        )
        .where(IngestJob.document_id == document_id)
        .order_by(IngestJob.id.asc())
    ).all()
    names = ("id", "kind", "version_id", "dedupe_key", "payload", "run_after")
    return [dict(zip(names, row, strict=True)) for row in rows]


def test_intake_queues_the_content_hop_and_the_principal_hop(db_session: Session) -> None:
    """一次受理排**两条** job：PARSE 走内容链，ACL_RECOMPUTE 走首版主体集。

    第二条不是装饰。`services/indexing/vectorize.py` 在烧第一颗 embedding **之前**要读
    `document_acl`，空集直接 409；而生产代码里 `materialize_document_acl` 唯一的调用点在
    激活那一跳（INDEX），INDEX 又要 EMBED 结算后才排——于是「受理只排 PARSE」的形状是
    PARSE 成 → CHUNK 成 → **EMBED 409 退避到烧满 `max_attempts`** → INDEX 永远排不出来。
    主体集必须与内容链同批起排，这条断言就是那条因果在受理侧的落点。

    `version_id` 恒为 `None`（`workers/dispatch.py` 口径 4：ACL 的作用域是文档，带 version
    会把 EMBED 那套「一版一条」的坐标语义混进来，而「只刷这一版」恰是撤销滞留的形状）。
    键不重抄格式，用 `dedupe_key` 反算——同 `hop_dedupe_key` 那句做法。
    """
    ctx = _Ctx(db_session)

    result = ctx.upload()

    ledger = _job_ledger(db_session, result.document_id)
    assert [row["kind"] for row in ledger] == [
        JobKind.PARSE.value,
        JobKind.ACL_RECOMPUTE.value,
    ]
    parse, acl = ledger
    assert (parse["version_id"], acl["version_id"]) == (result.version_id, None)
    assert acl["payload"] == {TRIGGER_PAYLOAD_KEY: AclTrigger.DOCUMENT_LEVEL_CHANGED.value}
    assert acl["dedupe_key"] == dedupe_key(
        AclTrigger.DOCUMENT_LEVEL_CHANGED, result.document_id, batch=f"intake:{result.version_id}"
    )


def test_the_batch_segment_is_the_version_id_not_a_random_token(db_session: Session) -> None:
    """batch 段取 `intake:{version_id}`，因此它与 PARSE 那条**同一条判断**同生同灭。

    同 sha 重传走去重命中，既不建新 version 也不重排 PARSE；用 uuid 当批次时那条 ACL 键每次都不同，
    于是「重传一份一模一样的字节」在主体集那一侧看起来是**一批新事件**——只要有人把命中支改成
    「仍然补排一条 ACL」，就会白刷一遍整篇文档的索引权限，而「没新内容却重刷索引」正是要避免的。
    取整数 id 也因此过了 `keys.py` 那条「键只能由整数 id / 枚举 value 拼」（`utf8mb4_0900_ai_ci`
    折叠大小写与重音，拿文件名当键会撞）。
    """
    ctx = _Ctx(db_session)

    first = ctx.upload()
    # 正对照：先确认命中支确实一条都没多排，否则下面那句「键稳定」是在断一个没被走到的分支
    before = _job_ledger(db_session, first.document_id)
    again = ctx.upload()

    assert again.deduped is True
    assert _job_ledger(db_session, first.document_id) == before
    assert [row["dedupe_key"] for row in before][1] == dedupe_key(
        AclTrigger.DOCUMENT_LEVEL_CHANGED, first.document_id, batch=f"intake:{first.version_id}"
    )


def test_both_intake_jobs_are_claimable_and_the_content_hop_is_queued_first(
    db_session: Session,
) -> None:
    """两条都是 pending、都没有 `run_after`，于是领取序就是插入序（PARSE 在前）。

    `claim_next_jobs` 按 `(run_after ASC, id ASC)` 排（`workers/claim.py`）。受理侧写不出
    「ACL 先跑」那种形状：它 id 更大。**第二轮真正领到 ACL 而不是 CHUNK** 靠的是 CHUNK 由
    PARSE 之后才排出、id 更大——那件事只在整链跑起来时看得见，归
    `tests/test_mainline_lite.py` 的逐轮断 kind，不在这里靠推理记账。
    """
    ctx = _Ctx(db_session)

    result = ctx.upload()

    ledger = _job_ledger(db_session, result.document_id)
    assert len(ledger) == 2
    assert all(row["run_after"] is None for row in ledger)
    assert ledger[0]["id"] < ledger[1]["id"]
    statuses = [
        str(db_session.get(IngestJob, row["id"]).status)
        for row in ledger  # type: ignore[union-attr]
    ]
    assert statuses == [JobStatus.PENDING.value, JobStatus.PENDING.value]


def test_a_dispatch_failure_after_the_object_lands_removes_the_object(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """派发那一步炸掉走同一条补偿：对象摘掉、原样抛。

    这一条钉的是**位置**——派发必须落在既有 `try:` 之内。挪到 `try:` 之外的形状是「作业行没落住
    而原件躺在桶里」，方向不对称（有行没对象不可恢复，孤儿对象只有成本），所以它不是「少一条留痕」
    而是「多一个清不干净的桶」。`enqueue` 那一步已经成功了，回滚会把两条 job 一起抹掉，
    桶里那一坨没人管。
    """
    ctx = _Ctx(db_session)
    boom = RuntimeError("派发这一步炸了")

    def exploding_dispatch(*_args: Any, **_kwargs: Any) -> Any:
        raise boom

    monkeypatch.setattr(intake_module, "dispatch_acl_change", exploding_dispatch)

    with pytest.raises(RuntimeError) as excinfo:
        ctx.upload()

    assert excinfo.value is boom
    assert ctx.storage.objects == {}
    assert ctx.storage.names().count("remove_object") == 1
    # PARSE 那一步确实先走完了（否则本例测的是「派发之前炸要不要补偿」，那是另一个问题）。
    # 这一行是未提交的中间态，不是残留——下一句 rollback 之后它必须归零
    assert ctx.counts() == (1, 1, 1)
    db_session.rollback()
    assert ctx.counts() == (0, 0, 0)


# --- 文件名与标题 -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("given", "kept", "title"),
    [
        pytest.param("C:\\fakepath\\月度报告.pdf", "月度报告.pdf", "月度报告", id="fakepath"),
        pytest.param("../../etc/passwd.md", "passwd.md", "passwd", id="traversal"),
        pytest.param("a/b/子目录/报销.docx", "报销.docx", "报销", id="posix_dir"),
        pytest.param("  差旅制度.md  ", "差旅制度.md", "差旅制度", id="outer_blank"),
        pytest.param("差旅制度.md", "差旅制度.md", "差旅制度", id="plain_is_unchanged"),
    ],
)
def test_the_stored_name_is_the_basename(
    db_session: Session, given: str, kept: str, title: str
) -> None:
    """剥分隔符是展示正确性，不是安全：对象键只由整数 id 组成，文件名压根不进键。

    最后一例是正对照——**不能把「路径分隔符」写成「任何名字都被改过」**，
    否则一次「顺手加了个 split」也会绿。标题期望值逐个写死，不由实现反算。
    """
    ctx = _Ctx(db_session)

    result = ctx.upload(file_name=given)

    document = db_session.get(Document, result.document_id)
    assert document is not None
    assert (document.file_name, document.title) == (kept, title)


def test_a_dot_prefixed_name_keeps_its_stem(db_session: Session) -> None:
    """`.pdf` 这种「只有前导点」的名字，stem 是它自己而不是空串。

    `_title_of` 那句「不需要宽度兜底」靠的是 `PurePosixPath` 只在**最后一个**点处切、
    且前导点算无后缀。这一条若哪天变成空串，`document.title` 的 NOT NULL 会在 INSERT 上炸，
    而报错指向的是列约束而不是标题推导。
    """
    ctx = _Ctx(db_session)

    result = ctx.upload(raw=TEXT_BODY.encode(), file_name=".pdf")

    document = db_session.get(Document, result.document_id)
    assert document is not None
    assert document.title == ".pdf"


def test_the_two_name_rejections_say_different_things(db_session: Session) -> None:
    """两个 422 的 `detail.reason` 分开：一个要改文件名，一个要改文件内容/长度。

    合并成一个 reason 会让「客户端截了个名」与「用户传了个空名」在看板上长成同一条。
    """
    ctx = _Ctx(db_session)
    wide = "甲" * (FILE_NAME_MAX_LENGTH + 1)

    with pytest.raises(ValidationError) as blank:
        ctx.upload(file_name="   ")
    with pytest.raises(ValidationError) as too_long:
        ctx.upload(file_name=wide)

    assert blank.value.detail == {"reason": "empty_file_name", "raw_length": 3}
    assert too_long.value.detail == {"reason": "file_name_too_long", "length": len(wide)}
    assert ctx.counts() == (0, 0, 0)


def test_an_over_wide_name_is_refused_not_truncated(db_session: Session) -> None:
    """拒收而不是截断：截断让两个只差后缀的文件同名，而用户看不出少了哪一段。"""
    ctx = _Ctx(db_session)
    wide = "甲" * (FILE_NAME_MAX_LENGTH + 1)
    # 恰好等于列宽（509 个字 + ".md"）必须过——判据写成 `>=` 的代价是「最长的合法文件名传不上去」
    exact = "乙" * (FILE_NAME_MAX_LENGTH - 3) + ".md"
    assert len(exact) == FILE_NAME_MAX_LENGTH

    with pytest.raises(ValidationError, match=f"超过 {FILE_NAME_MAX_LENGTH}"):
        ctx.upload(file_name=wide)
    ctx.upload(file_name=exact)

    assert ctx.counts() == (1, 1, 2)


# --- 知识库闸门：同句不可枚举 + 归档与脏值分开 ---------------------------------------


def test_a_missing_and_a_cross_tenant_kb_share_one_sentence(db_session: Session) -> None:
    """两种事实同句，否则知识库 id 可被枚举遍历。"""
    ctx = _Ctx(db_session)
    foreign = _kb_of_other_tenant(ctx)["kb_id"]

    with pytest.raises(NotFoundError) as missing:
        ctx.upload(kb_id=999_999)
    with pytest.raises(NotFoundError) as cross:
        ctx.upload(kb_id=foreign)

    assert missing.value.message == cross.value.message == "知识库不存在"
    # 正对照：本租户那一个库过闸（过了才落到建行那一步）
    ctx.upload()
    assert ctx.counts() == (1, 1, 2)


def test_a_soft_deleted_kb_reads_as_missing_not_conflicted(db_session: Session) -> None:
    """软删走 404 那一句：它对读端已经隐身，报 409 等于承认它还在。"""
    ctx = _Ctx(db_session)
    gone = _soft_deleted_kb_of(ctx)["kb_id"]

    with pytest.raises(NotFoundError):
        ctx.upload(kb_id=gone)


def test_an_archived_kb_is_409_without_a_reason(db_session: Session) -> None:
    """归档是「在，但此刻不收」；`detail` 里没有 `reason`，因为它是一个合法档位。"""
    ctx = _Ctx(db_session)
    _dirty_status(ctx.session, "knowledge_base", ctx.kb_id, KnowledgeBaseStatus.ARCHIVED.value)

    with pytest.raises(StateConflictError) as excinfo:
        ctx.upload()

    assert excinfo.value.http_status == 409
    assert excinfo.value.detail == {"kb_id": ctx.kb_id, "status": "archived"}
    assert ctx.counts() == (0, 0, 0)


def test_a_dirty_kb_status_reaches_the_409_instead_of_a_500(db_session: Session) -> None:
    """窄读 + `cast(..., String())` 的**唯一**理由就在这条上。

    换成 `session.get(KnowledgeBase, ...)`，`enum_column` 的行加载期结果处理器会抛裸
    `LookupError`，而 `core/errors.py` 只映射 `AppError`——用户侧是 500「未知异常」，
    并且它比下面那条 `unrecognized_status` 的分支**更早**发生，等于把 fail-closed 挡在门外。
    """
    ctx = _Ctx(db_session)
    _dirty_status(ctx.session, "knowledge_base", ctx.kb_id, "ghostly")

    with pytest.raises(StateConflictError) as excinfo:
        ctx.upload()

    assert excinfo.value.detail == {
        "kb_id": ctx.kb_id,
        "status": "ghostly",
        "reason": "unrecognized_status",
    }
    assert "ghostly" in excinfo.value.message


# --- 上传人与部门快照：两条判据刻意不对称 --------------------------------------------


def test_the_three_flavours_of_unknown_uploader_share_one_body(db_session: Session) -> None:
    """不存在 / 跨租户 / 已软删三种事实逐字同句，且都在动任何一行之前拒。"""
    ctx = _Ctx(db_session)
    foreign = _user_of_other_tenant(ctx)["uploader_id"]
    gone = _soft_deleted_user_of(ctx)["uploader_id"]

    messages = []
    for uploader in (999_999, foreign, gone):
        with pytest.raises(PermissionDeniedError) as excinfo:
            ctx.upload(uploader_id=uploader)
        messages.append(excinfo.value.message)
        assert excinfo.value.http_status == 403

    assert set(messages) == {intake_module._UNKNOWN_UPLOADER_MESSAGE}
    assert ctx.counts() == (0, 0, 0)
    # 正对照：本租户那个人过闸
    assert ctx.upload().deduped is False


def test_a_disabled_uploader_is_still_accepted(db_session: Session) -> None:
    """谓词**不带 `status`**：离职/停用那一句话住在 `principals_for_user`。

    在这里复述一遍就是把同一个裁决写两处（P6 第一轮定案 3），且迟早与那边的枚举名单分叉。
    一个 `disabled` 的用户此刻仍应当能上传——他的可见性收窄由检索侧说话。
    """
    ctx = _Ctx(db_session)
    ctx.user.status = UserStatus.DISABLED.value
    db_session.flush()

    result = ctx.upload()

    assert result.deduped is False


def test_the_owner_department_is_snapshotted_at_intake(db_session: Session) -> None:
    """主部门在受理那一刻落 `document.owner_dept_id`，之后不跟调岗漂移。

    这是「快照」而不是「外键到 user」的理由写在 `content.py` 的列注释里：ACL 物化跑在 CHUNK
    那一跳，那时若去读 user 表，一个已调岗的人会让旧文档的主体集悄悄换掉。
    后半句是这条断言的承重部分——**改完 user 之后文档里那一列不许跟着动**。
    """
    ctx = _Ctx(db_session)

    result = ctx.upload()
    ctx.user.primary_dept_id = None
    db_session.flush()

    document = db_session.get(Document, result.document_id)
    assert document is not None
    assert document.owner_dept_id == ctx.dept_id


def _dept_of_other_tenant(ctx: _Ctx) -> int:
    other = make_tenant(ctx.session, "other")
    return make_department(ctx.session, other, "别租财务部").id


def _dept_none(ctx: _Ctx) -> None:
    ctx.user.primary_dept_id = None


def _dept_of_other_tenant_on_user(ctx: _Ctx) -> None:
    ctx.user.primary_dept_id = _dept_of_other_tenant(ctx)


def _soft_delete_dept(ctx: _Ctx) -> None:
    ctx.dept.deleted_at = utc_now()


@pytest.mark.parametrize(
    "prepare",
    [
        pytest.param(_dept_none, id="no_primary_dept"),
        pytest.param(_soft_delete_dept, id="dept_soft_deleted"),
        pytest.param(_dept_of_other_tenant_on_user, id="dept_cross_tenant"),
    ],
)
def test_an_unusable_department_lands_null_instead_of_failing(
    db_session: Session, prepare: Any
) -> None:
    """部门不可用 → 落空而**不报错**；与「人查不到 = 403」是刻意的不对称。

    报 409 会让这个人从此再也传不了文件，而正确的后果只是可见范围收窄到仅作者
    （fail-closed，由后台显式改归属，不是让调用方重试）。第三例挡的是更坏的一种：
    把一个别租的部门号写进本租的文档，那是一条静默的跨租户引用。
    """
    ctx = _Ctx(db_session)
    prepare(ctx)
    db_session.flush()

    result = ctx.upload()

    document = db_session.get(Document, result.document_id)
    assert document is not None
    assert document.owner_dept_id is None
    # 正对照：文档与作业照建——「落空」不等于「这一步白跑」
    assert ctx.counts() == (1, 1, 2)


def test_a_dirty_user_status_does_not_become_a_500(db_session: Session) -> None:
    """`User.status / role` 两列都是枚举，窄读绕开整实体加载。

    这里把两列一起写成成员外——要判的事实里没有一个是它们，所以「读得到主部门」本身就是
    这条窄读的证明（`session.get` 的版本会在行加载期抛 `LookupError`，与
    `indexing/chunks.py:_require_readable_enums` 同一族的做法）。

    曾经这里涂的是**三列**，第三列是 `user.source`。那一列随三家 IM 整族作废由
    `migrations/versions/0006_im_layer_removed` 撤掉（`IdentitySource` 枚举类一起删），
    所以这条从「三列」改成「两列」而不是留着 `source = :o`——留着会撞
    `no such column: source`，是当场红而不是静默放过（2026-12-15 实跑量到）。
    """
    ctx = _Ctx(db_session)
    ctx.session.execute(
        text('UPDATE "user" SET status = :s, role = :r WHERE id = :i'),
        {"s": "ghostly", "r": "ghostly", "i": ctx.user_id},
    )
    ctx.session.expire_all()

    result = ctx.upload()

    document = db_session.get(Document, result.document_id)
    assert document is not None
    assert document.owner_dept_id == ctx.dept_id


# --- 规范 mime：声明值不入库 -------------------------------------------------------


def test_the_stored_mime_is_ours_not_the_client_claimed_mime(db_session: Session) -> None:
    """落库的是 `FORMAT_MIMES[probe.format]`，`declared_mime` 只作探测的第三条证据。

    选一个「扩展名缺席、只能靠声明判定」的形状：`blob` 没有后缀，内容是可严格解码的文本，
    声明 `text/markdown` 会把格式定成 markdown——此时库里存的仍是**规范串**，
    而不是客户端给的那个带 `charset` 的原串。存原串等于再开一个「声明与内容打架」的存放处。
    """
    ctx = _Ctx(db_session)

    result = ctx.upload(
        raw=TEXT_BODY.encode(), file_name="blob", declared_mime="text/markdown;charset=UTF-8"
    )

    assert result.mime_type == FORMAT_MIMES[SourceFormat.MARKDOWN]
    assert "charset" not in (result.mime_type or "")
    document = db_session.get(Document, result.document_id)
    assert document is not None
    assert document.mime_type == result.mime_type


def test_a_declared_mime_that_fights_the_content_is_415(db_session: Session) -> None:
    """判据住在 `detect_probe`，本层不重述——但「打架必须拒」要能从受理层看到。"""
    ctx = _Ctx(db_session)

    with pytest.raises(UnsupportedFormatError):
        ctx.upload(declared_mime="application/pdf")

    assert ctx.counts() == (0, 0, 0)
    assert ctx.storage.names().count("put_object") == 0


# --- 去重短路 -----------------------------------------------------------------------


def test_the_same_bytes_in_the_same_kb_short_circuits(db_session: Session) -> None:
    """命中不建新行、不排新作业、**不写第二个对象**，也不回任何库内坐标。

    对象那一句是这一条最承重的部分：漏了它会为同一份字节攒孤儿，而 `remove` 不存在也不报错
    （RustFS 口径），所以「删干净了」永远证不出「曾经重复写过」。
    """
    ctx = _Ctx(db_session)
    first = ctx.upload()
    before = ctx.counts()
    puts = ctx.storage.names().count("put_object")

    again = ctx.upload()

    assert again.deduped is True
    assert again.job_id is None
    assert (again.document_id, again.version_id, again.version_no, again.status) == (
        None,
        None,
        None,
        None,
    )
    # 调用方自己的事实照旧回：摘要由它传的字节算出，不是库里的秘密
    assert again.file_sha256 == first.file_sha256
    assert ctx.counts() == before
    assert ctx.storage.names().count("put_object") == puts


def test_a_failed_version_still_counts_as_a_hit(db_session: Session) -> None:
    """不看 `status`：同样的字节重传一百次还是一百次失败。

    重跑走后台 retry（`attempts + 1`，见 `keys.py` 为什么键里带轮次），不是这里再排一条作业。
    中性化之后调用方**看不出**那一版卡在 FAILED，这是已认的取舍而不是遗漏：判据要读那一列，
    回执就得带它，而回执的读者只被验过「能往这个库写」——进展归后台，不归受理。
    """
    ctx = _Ctx(db_session)
    first = ctx.upload()
    version = db_session.get(DocumentVersion, first.version_id)
    assert version is not None
    version.status = VersionStatus.FAILED.value
    db_session.flush()

    hit = ctx.upload()

    assert (hit.deduped, hit.job_id, hit.status) == (True, None, None)
    assert ctx.counts() == (1, 1, 2)


def test_a_dirty_status_on_a_duplicate_row_reaches_nobody(db_session: Session) -> None:
    """库里的枚举脏值既不变成 500，也不原样出去。

    中性化之前这一条断的是「脏值以字符串出去」（比把它折成 500「未知异常」好查）。现在命中支
    一列都不读 `document_version`，两个要求一起满足：不加载实体就不会在**行加载期**抛裸
    `LookupError`（CLAUDE.md「枚举列的读路径」），不读那一列也就没有外发。留着它是为了挡
    「为了让调用方看见状态，把那列重新 SELECT 回来」——那会把两件事一起退回去。
    """
    ctx = _Ctx(db_session)
    first = ctx.upload()
    _dirty_status(db_session, "document_version", first.version_id, "ghostly")

    hit = ctx.upload()

    assert hit.deduped is True
    assert hit.status is None


def test_a_soft_deleted_document_is_not_a_hit(db_session: Session) -> None:
    """指向用户看不见的行 = 「我明明删了，为什么传不上去」。

    那一行的字节留在存储里是删除流程的代价，不是这里的判据。
    """
    ctx = _Ctx(db_session)
    first = ctx.upload()
    document = db_session.get(Document, first.document_id)
    assert document is not None
    document.deleted_at = utc_now()
    db_session.flush()

    rebuilt = ctx.upload()

    assert rebuilt.deduped is False
    assert rebuilt.document_id != first.document_id


def test_the_same_bytes_in_another_kb_or_tenant_are_not_a_hit(db_session: Session) -> None:
    """去重的作用域是 (tenant, kb)，与 `dedupe_key` 那条同一族。

    用工厂直接造出「别租 / 别库、同摘要」的行：走受理造不出来（受理本身按本租写），
    而谓词少带一个条件时这两种行都会被当成本库已有。
    """
    ctx = _Ctx(db_session)
    sha256 = hashlib.sha256(MD_BODY.encode()).hexdigest()
    other = make_tenant(ctx.session, "other")
    make_document(ctx.session, other, make_kb(ctx.session, other, "hr2"), file_sha256=sha256)
    make_document(
        ctx.session, ctx.tenant, make_kb(ctx.session, ctx.tenant, "legal"), file_sha256=sha256
    )

    result = ctx.upload()

    assert result.deduped is False
    assert result.mime_type == FORMAT_MIMES[SourceFormat.MARKDOWN]


def test_a_document_without_version_rows_is_not_a_hit(db_session: Session) -> None:
    """join `document_version` 不是顺手写的：没有版本行就没有可复用的现场。

    「有文档没版本」（迁移前的历史行、手工造的行）意味着内容链上从没有作业在它身上跑过。把它当
    命中，回执说的是一件根本没在发生的事（「已受理过，等着索引」），而新建支当场就能把 PARSE 与
    首版主体集排出去。中性化之前这个 join 的理由是「`version_id` 是必填 int，给不出就别回」——
    那条理由随坐标一起撤掉了，判据本身要留着，所以这条用例换的是注释而不是断言。
    """
    ctx = _Ctx(db_session)
    sha256 = hashlib.sha256(MD_BODY.encode()).hexdigest()
    make_document(ctx.session, ctx.tenant, ctx.kb, file_sha256=sha256)

    result = ctx.upload()

    assert result.deduped is False
    assert ctx.counts()[0] == 2


def test_a_multi_version_document_hits_without_naming_a_version(db_session: Session) -> None:
    """同文档已有两版仍命中，且不告诉调用方落点在哪一版。

    旧版按 `version_no desc` 取最新版回它的坐标——那正是存在性预言机要的读数：一个只被验过
    「能往这个库写」的调用方，凭它就能读出库里已有几版。中性化后查询只判存在（`limit(1)`、
    **不排序**）：既然一列都不回，排序就不再是正确性要求，留着它只会让人以为「命中的是哪一版」
    还有意义。取最新版那句旧注释（`current_version_id` 在激活前恒 NULL）也随之作废。
    """
    ctx = _Ctx(db_session)
    first = ctx.upload()
    document = db_session.get(Document, first.document_id)
    assert document is not None
    make_version(ctx.session, ctx.tenant, document, version_no=2, status=VersionStatus.READY.value)

    hit = ctx.upload()

    assert hit.deduped is True
    assert (hit.document_id, hit.version_id, hit.version_no, hit.status) == (
        None,
        None,
        None,
        None,
    )
    assert ctx.counts() == (1, 2, 2)


# --- 判重的语句形状（2026-12-15 步 AE）------------------------------------------------

_INTAKE_TREE = ast.parse(inspect.getsource(intake_module))

#: `accept_upload` 里会读库的三个助手。其余闸门（形状 / 字节 / 空正文 / 文件名 / 摘要计算）
#: 全是纯标量检查，不参与「第一句读」的次序；新增一个读库助手时必须把它一起加进来，
#: 否则次序闸会静默地把它的读排在前面。
_READERS = frozenset({"_has_duplicate", "_require_writable_kb", "_resolve_owner_dept"})


def _top_level(name: str) -> ast.FunctionDef:
    """按名字取模块级函数节点（`col_offset == 0`，与 `test_job_chain_closed.py` 同一判据）。"""
    for node in _INTAKE_TREE.body:
        if isinstance(node, ast.FunctionDef) and node.name == name and node.col_offset == 0:
            return node
    raise AssertionError(f"模块级函数 `{name}` 不在了——改名要连这条闸一起改")


def _attr_calls(node: ast.AST, attr: str) -> list[ast.Call]:
    """函数体内所有 `x.<attr>(...)` 形态的调用——链式调用扫不到就不叫哨兵。"""
    return [
        child
        for child in ast.walk(node)
        if isinstance(child, ast.Call)
        and isinstance(child.func, ast.Attribute)
        and child.func.attr == attr
    ]


def test_the_dedupe_reads_are_two_bare_locking_reads() -> None:
    """「写了也不报错」的那一族只能靠 AST 挡：`of=` 在 MySQL 方言上是静默丢弃的假收窄。

    四条各挡一种写反：

    1. **恰好两处 `with_for_update`**——少一处就退回「一条锁定读 + 一条普通读」那个看着修好了
       其实没修的形状（第四轮步 V 第 2 格量的正是它，`docs/progress/p6-round4.md`）。
    2. **每一处都是零参数调用**——`with_for_update(of=Document)` 与裸调用渲染成**逐字相同**的
       SQL（2026-12-14 本会话编译复现）：写了它，版本行照锁而语句声称只锁文档行。任何参数都会
       让「锁集只有本表」失去 SQL 面上的支撑，所以不许只挡 `of`。
    3. **函数体内零 `join`**——两条单表语句就是这个形状的全部；join 回去等于把 `of=` 那个陷阱
       一起请回来。
    4. **只有一处 `limit`**——那条属于第二条语句（EXISTS 语义）。给第一条限量会静默少锁其余候选。

    正对照在下面：同一个 walker 在这份函数体里扫得到 `where`，所以扫不到 `join` 才有意义。
    SQLite 不渲染 `FOR UPDATE`（`rules/acl.md` 已记），本条证的是**形状**；竞态语义在
    `tests/test_ingest_dedupe_mysql.py`。
    """
    body = _top_level("_has_duplicate")
    locking = _attr_calls(body, "with_for_update")

    assert len(locking) == 2, f"锁定读 {len(locking)} 处，应为 2（两条单表语句各一处）"
    assert all(not call.args and not call.keywords for call in locking), (
        "锁定读必须零参数：`of=` 一类的收窄在 MySQL 方言上是静默丢弃的"
    )
    assert not _attr_calls(body, "join"), "判重不许重新 join——两条单表锁定读是步 AE 的形状"
    assert len(_attr_calls(body, "limit")) == 1, "`limit` 只许出现在第二条（存在性）语句上"
    assert len(_attr_calls(body, "where")) == 2, "walker 在这个函数体里应当扫得到链式调用"


def test_the_dedupe_read_is_first_and_its_short_circuit_last() -> None:
    """次序的两半都要钉：**查**在最前、**短路**在最后。这是本步唯一「写反了不报错」的一处。

    查排最前：一致读视图在事务的第一句**普通读**时建立。任何一个读库助手排在 `_has_duplicate`
    之前，下一个把某条锁定读改回普通读的人就会读到旧快照而全绿。
    短路排最后：`_require_writable_kb` 之后——于是「软删库里已有同摘要」仍回 404，而不是回一个
    指向用户已看不见的库的「已存在」。判据因此只有一处；把 `return` 一起提上去就是第二份 kb 判据。
    """
    body = _top_level("accept_upload")
    first_line: dict[str, int] = {}
    for node in ast.walk(body):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            first_line.setdefault(node.func.id, node.lineno)

    readers = {name: first_line[name] for name in _READERS if name in first_line}
    assert readers.keys() == _READERS, f"三个会读库的助手少了一个：{sorted(readers)}"
    assert readers["_has_duplicate"] == min(readers.values()), (
        "判重必须是本事务的第一句读——视图排在它之前建立，锁定读的意义就没了"
    )

    # 正对照：`store_raw` 确实在 kb 闸之后（同一种 lineno 比较，换个人改次序就会红）
    assert first_line["store_raw"] > readers["_require_writable_kb"]
    if_tests = [
        node.lineno
        for node in ast.walk(body)
        if isinstance(node, ast.If)
        and isinstance(node.test, ast.Name)
        and node.test.id == "duplicate"
    ]
    assert if_tests and min(if_tests) > readers["_require_writable_kb"], (
        "`if duplicate:` 被提到 kb 闸之前了——去重会挡在 404/409 前面，等于第二份 kb 判据"
    )
    assert if_tests and min(if_tests) > first_line["_canonical_mime"]


def test_a_duplicate_inside_a_soft_deleted_kb_still_reads_as_missing(
    db_session: Session,
) -> None:
    """库软删后重传同一份字节：回 404，**不回去重回执**。

    中性化之后命中支一列都不回，看上去「回 `deduped=True` 也无害」——但那句话是在告诉调用方
    「你已经传过这份了」，而它在那个库里已经什么都看不见；同一个用户可见条件分成两句判，迟早漂成
    一个时间预言机。它与上面那条 AST 闸是一对：那条钉次序，这条钉次序的用户可见后果。
    """
    ctx = _Ctx(db_session)
    kb = make_kb(ctx.session, ctx.tenant, "gone")
    ctx.upload(kb_id=kb.id)
    # 正对照：库还活着时这一发就是命中，且它确实落在同一个 kb 上
    assert ctx.upload(kb_id=kb.id).deduped is True

    kb.deleted_at = utc_now()
    ctx.session.flush()

    with pytest.raises(NotFoundError) as excinfo:
        ctx.upload(kb_id=kb.id)

    assert excinfo.value.message == "知识库不存在"
    assert ctx.counts() == (1, 1, 2)


def test_a_candidate_without_versions_listed_before_one_with_versions_still_hits(
    db_session: Session,
) -> None:
    """命中的是「**存在**一个有版本的候选」，不是「扫到的第一个候选有版本」。

    先造无版本行那篇（主键更小，两种方言无 `ORDER BY` 时都按主键扫，所以它排在前头），再造有版本
    行那篇。给第一条加 `limit(1)` 之后这里读到的是那篇空壳 → 判成未命中 → 同库同摘要落两篇，而
    其余去重用例一条都不会红（它们库里只有一篇候选）。形状由上面那条 AST 闸钉（`limit` 只许一处），
    本条证的是那个形状背后的假阴性。
    """
    ctx = _Ctx(db_session)
    sha256 = hashlib.sha256(MD_BODY.encode()).hexdigest()
    make_document(ctx.session, ctx.tenant, ctx.kb, file_sha256=sha256)
    with_versions = make_document(ctx.session, ctx.tenant, ctx.kb, file_sha256=sha256)
    make_version(ctx.session, ctx.tenant, with_versions, status=VersionStatus.READY.value)

    hit = ctx.upload()

    assert hit.deduped is True
    # 工厂造的两篇不带作业行，命中支也不许排新的：(2 篇文档, 1 个版本行, 0 条作业)
    assert ctx.counts() == (2, 1, 0)


# --- 补偿方向与事务边界 -------------------------------------------------------------


def test_intake_never_opens_a_transaction(db_session: Session, monkeypatch: Any) -> None:
    """提交点只有 `core/db_sync.get_session` 与 `workers/runner.run_once`。

    断的不是「没调 commit」这一行代码，而是**回滚还能抹掉**：受理跑完再 rollback，
    三张表的四行（document + version + 两条作业）一起消失。中途任何一次提交都会让 rollback
    那句变红，而那正是「谁顺手 commit」唯一能在测试里被看见的形状。原件对象不在 rollback
    管辖内，它归 `_compensate`，见下一条。
    """
    ctx = _Ctx(db_session)
    commits: list[bool] = []
    real_commit = db_session.commit

    def spy_commit() -> None:
        commits.append(True)
        real_commit()

    monkeypatch.setattr(db_session, "commit", spy_commit)

    ctx.upload()

    assert commits == []
    assert ctx.counts() == (1, 1, 2)
    db_session.rollback()
    assert ctx.counts() == (0, 0, 0)


def test_a_row_failure_after_the_object_lands_removes_the_object(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """job 行没落住 → 摘对象，且**原样抛**那个异常。

    补偿方向是不对称的：孤儿对象只有成本（不参与 sha256 匹配），有行没对象不可恢复。
    断 `excinfo.value is boom` 是因为「包一层再抛」会把 enqueue 的真实成因洗成一句通用话术。
    """
    ctx = _Ctx(db_session)
    boom = RuntimeError("入队这一步炸了")

    def exploding_enqueue(*_args: Any, **_kwargs: Any) -> Any:
        raise boom

    monkeypatch.setattr(intake_module, "enqueue", exploding_enqueue)

    with pytest.raises(RuntimeError) as excinfo:
        ctx.upload()

    assert excinfo.value is boom
    assert ctx.storage.objects == {}
    assert ctx.storage.names().count("remove_object") == 1
    # 行侧的补偿不归本层：document + version 挂在调用方未提交的事务里，等 rollback 一起抹
    assert ctx.counts() == (1, 1, 0)
    db_session.rollback()
    assert ctx.counts() == (0, 0, 0)


def test_a_version_flush_failure_also_compensates(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """版本行那次 flush 失败走同一条补偿，与上一例合起来才是 docstring 那句「任一步」。

    锚点选在「对象已落住之后的第一次 flush」，**不数 flush 次数**：Session 的 autoflush 会在
    任何一个 `execute(select)` 前偷偷调一次 `flush(objects=None)`（2026-12-15 步 AE 之后
    第一句读在 `_has_duplicate` 里，此前是 `_require_writable_kb`），按次数判定会把炸点挪到写
    对象之前，于是这条用例测的是「对象没写时要不要补偿」——那是另一个问题，而答案是
    「不写就不必摘」，恒绿。
    也不真造约束冲突：`uq_document_version_document_no` 在这里撞不出来（受理恒写 version_no=1
    且文档是新建的），硬造要往对象映射里塞东西，比这一层要证的事更绕。
    """
    ctx = _Ctx(db_session)
    real_flush = db_session.flush
    real_store_raw = intake_module.store_raw
    stored: list[bool] = []

    def spy_store_raw(storage: Any, **kwargs: Any) -> Any:
        location = real_store_raw(storage, **kwargs)
        stored.append(True)
        return location

    def flush_after_store(objects: Any = None) -> None:
        # 一次性：断言之后的 rollback 会再触发 autoflush，永久炸会让收尾断言变成同一条报错
        if stored and not tripped:
            tripped.append(True)
            raise RuntimeError("版本行没落住")
        real_flush(objects)

    stored: list[bool] = []
    tripped: list[bool] = []
    monkeypatch.setattr(intake_module, "store_raw", spy_store_raw)
    monkeypatch.setattr(db_session, "flush", flush_after_store)

    with pytest.raises(RuntimeError, match="版本行没落住"):
        ctx.upload()

    # 正对照：确实走到了「对象已落住」之后再炸，否则这条测的是另一件事
    assert stored == [True]
    assert ctx.storage.names().count("put_object") == 1
    assert ctx.storage.objects == {}
    assert ctx.storage.names().count("remove_object") == 1
    # flush 失败的会话必须回滚才能再用——这里顺带钉「回滚后不留行」，不掩盖成第二条报错
    db_session.rollback()
    assert ctx.counts() == (0, 0, 0)


class _DeleteBrokenStorage(_StubStorage):
    """删除也炸，且上游原文里躺着凭据形状——注记必须不带它。"""

    def remove_object(self, bucket_name: str, object_name: str) -> None:
        self.calls.append(("remove_object", {"bucket": bucket_name, "object": object_name}))
        raise RuntimeError("Access denied for user 'kbadmin'@'10.0.0.3' (using password: YES)")


def test_a_failing_compensation_does_not_replace_the_original_error(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """两个方向都不能选错：不吞原异常，也不把删除失败伪装成成功。

    `add_note` 是唯一同时满足两者的写法（原异常照抛、多一行注记）。注记里只有类型名与 key：
    上游原文可能含端点与凭据，而这份日志是要被贴进工单的（同 `tools/reconcile_index.py`）。
    """
    storage = _DeleteBrokenStorage()
    ctx = _Ctx(db_session, storage)
    boom = ValueError("入队炸了")

    def exploding_enqueue(*_args: Any, **_kwargs: Any) -> Any:
        raise boom

    monkeypatch.setattr(intake_module, "enqueue", exploding_enqueue)

    with pytest.raises(ValueError) as excinfo:
        ctx.upload()

    assert excinfo.value is boom
    notes = getattr(excinfo.value, "__notes__", [])
    assert len(notes) == 1
    assert "RuntimeError" in notes[0]
    assert "raw/" in notes[0]
    assert "kbadmin" not in notes[0]
    assert "using password" not in notes[0]
    # 对象确实还在：伪装成删除成功会让孤儿数恒为 0 而存储一直涨
    assert len(storage.objects) == 1


# --- IntakeResult 的构造期不变式 -----------------------------------------------------


def _result(**overrides: Any) -> IntakeResult:
    fields: dict[str, Any] = {
        "document_id": 1,
        "version_id": 2,
        "version_no": 1,
        "status": VersionStatus.PARSING.value,
        "file_sha256": "0" * 64,
        "size_bytes": 10,
        "mime_type": "text/markdown",
        "deduped": False,
        "job_id": 7,
    }
    fields.update(overrides)
    return IntakeResult(**fields)


def test_deduped_with_a_job_id_is_refused_at_construction() -> None:
    """「deduped 但带 job_id」在响应上长成「给你新建了任务」的样子。"""
    with pytest.raises(ValueError, match="命中去重时不排新作业"):
        _result(deduped=True, job_id=7)


def test_a_new_document_without_a_job_id_is_refused_at_construction() -> None:
    """反向那一条同样要挡：新建却没排 PARSE，文档会永远卡在 PARSING 且没人领。"""
    with pytest.raises(ValueError, match="必须带上 PARSE"):
        _result(deduped=False, job_id=None)


def test_deduped_with_any_library_coordinate_is_refused() -> None:
    """命中支的四列库内坐标一列都不许带上构造期。

    字段放宽成 `int | None` 之后，「忘了置 None」在类型上是合法的，而端点是
    `dataclasses.asdict()` 直出、中间没有第二道渲染层能挡——存在性预言机就此悄悄复活。
    逐列断（不是断一个组合）：把校验写成「只要有一个非 None 就抛」时，漏掉任意一列仍然全绿。
    """
    coordinates = {"document_id": 1, "version_id": 2, "version_no": 1, "status": "parsing"}
    for column, value in coordinates.items():
        cleared = dict.fromkeys(coordinates, None)
        with pytest.raises(ValueError, match="不回库内坐标"):
            _result(deduped=True, job_id=None, **{**cleared, column: value})


def test_a_new_document_without_full_coordinates_is_refused() -> None:
    """新建支反向也要挡：自己刚写的行给不出坐标，说明上游那条 INSERT 没落住。

    放宽类型是双向的——命中支可以不回，新建支必须回全。缺一列就是「受理声称建了文档，
    却指不出是哪一篇」，那与命中支回坐标是同一族错，只是方向相反。
    """
    for column in ("document_id", "version_id", "version_no", "status"):
        with pytest.raises(ValueError, match="新建文档必须回全坐标"):
            _result(**{column: None})


def test_the_hit_shape_is_constructible_without_a_job() -> None:
    """命中那一支的合法组合：`deduped=True`，坐标与 `job_id` 一起是 None。"""
    hit = _result(
        document_id=None,
        version_id=None,
        version_no=None,
        status=None,
        deduped=True,
        job_id=None,
    )

    assert (hit.job_id, hit.status, hit.mime_type) == (None, None, "text/markdown")


def test_the_result_is_immutable() -> None:
    from dataclasses import FrozenInstanceError

    result = _result()

    with pytest.raises(FrozenInstanceError):
        result.job_id = None  # type: ignore[misc]
