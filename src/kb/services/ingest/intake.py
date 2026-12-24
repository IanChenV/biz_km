"""上传受理：`POST /v1/documents` 的服务层，一个 unit of work 里落五样东西。

产出是 `document` 行 + `document_version` 行（状态 PARSING）+ **两条** pending 的 `ingest_job`，
外加原文件落进对象存储。两条作业分工不同：**PARSE 走内容链**（原件 → IR → 那七列），
**ACL_RECOMPUTE 走主体集**（把这一版该对谁可见第一次物化出来）。第二条不是可选项——
向量那一跳在烧 embedding 之前就要读 `document_acl`，缺它整条链在 EMBED 处 409 到死，
推理写在派发那一行的注释里。

五样东西必须**同生**：行在而对象缺，PARSE 回读就是 409
（`load_raw` 的「两侧不一致」），文档永远停在 FAILED；行没落而对象留下了，只是一个孤儿对象。
两条作业同样在这一个 `try:` 里：任何一步失败都走同一条补偿，于是「有 PARSE 没主体集」
那种半条链的形状在库里造不出来。

补偿方向是不对称的，因此写入次序是硬的：

- **孤儿对象 = 只有成本**。去重键算的是 `document.file_sha256`，那是一列、一个行，
  「有对象没行」的东西压根不参与匹配，最多占存储；
- **有行没对象 = 不可恢复**。所以对象写在 `document_version` 之前，而 `store_raw` 要
  `document_id` 建键，`document` 行必须先 flush 才有 id —— 设计稿 ④ 那段「建行 → 落对象 →
  写坐标」的示意顺序里，「写坐标」和「建行」之间还夹着一次 flush，这是本模块与示意唯一的偏离。
  版本行 / job 行任一步失败都走 `delete_raw` 补偿（`raw_store.py` 口径 4 点名的那个调用点）。
- **行侧的补偿不归本层**。`store_raw` 之后任何一步失败，`document` 行都还挂在调用方未提交的
  事务里，由 `core/db_sync.get_session` 的 rollback 一并抹掉。因此**吞掉异常继续提交的调用点
  必须先自己摘掉那一行**——今天没有这种调用点，加的时候这里要一起改。

闸门次序按「最便宜的检查排在最前，且在落任何东西之前」：标量形状 → 字节上限 → 空正文 →
文件名宽度 → 知识库 → 上传人与部门 → 格式探测 → 才动手写。任何一步失败都**不留半个 version**
（设计 §5 那句「413/415/422 全在落库前」），也不必补偿。
**摘要与去重自 2026-12-15 步 AE 起排在这串的最前**（它是本事务的第一句读），但它的**短路**
仍在全部闸门之后——两件事分开是有意的：锁定读必须早于一致读视图，而「已存在」这句话必须晚于
「这个库还收不收」。对外可见的闸门次序因此没有变。

三类错误各归一处，混了就会把人支到错的修复方向上：

- **形状/编程错误 → 裸 `ValueError`**（500）。参数不是正整数、`raw` 不是 bytes、bucket 空白——
  这些是调用点写坏了，不是用户上传错了文件，让运维去「换个文件」是死路（定案「`ValueError`
  不是 API 面」）。
- **数据边界错误 → `AppError` 子类**。413 超上限 / 422 空正文 / 422 文件名 / 404 知识库不存在 /
  409 知识库不可写 / 403 上传人查无此人 / 415 格式探测不过。
- **枚举列的脏值 → 不在这个模块炸**。`KnowledgeBase.status` 是 `enum_column`，整实体加载是
  **两种坏法**（CLAUDE.md 规矩 11）：SQLite 在**行加载期**抛裸
  `LookupError`，MySQL 静默折成空串——所以那一处走
  `select(cast(col, String()))` 窄读，脏值原样走到 409 `unrecognized_status` 上——把一条历史脏值
  变成 500「未知异常」或沉默，都比把脏值本身报出去难查得多。`DocumentVersion.status` 这一支更省事：
  **2026-12-13 中性化之后命中判据压根不读它**（只判存在），于是它既不会在这里炸，也不会被回出去。

两条与相邻模块的分工：

- **上限只有一个标量 `max_bytes`**，且它是 `upload_max_bytes`。D3 在 Settings 构造期挡了
  `upload_max_bytes <= parse_max_bytes`，所以过了受理必然还能过解析侧的字节闸；PARSE handler
  仍会用真 `ParseLimits` 再判一次（页数、行列数只有打开文件才见得到）。不传 `ParseLimits`
  进来是因为本层用不上另外三个字段，收一个「其实只有 max_bytes 被读」的对象等于骗读代码的人。
- **本层只 flush，绝不 commit**。提交点只有一个：HTTP 侧是 `core/db_sync.get_session`，
  worker 侧是 `workers/runner.run_once`（CLAUDE.md「一条 job 的原子单位只在 runner 里」）。
  同理本层不 import logging：探测的判定依据（`Probe.evidence`）在成功路径上被丢掉，
  「这份为什么被认成 text」的可观测出口属后续轮的观测面，不在服务层临时印一行。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from sqlalchemy import String, cast, select

from ...core.errors import NotFoundError, PermissionDeniedError, ValidationError
from ...db.models.content import (
    FILE_NAME_MAX_LENGTH,
    Document,
    DocumentVersion,
    KnowledgeBase,
)
from ...db.models.enums import (
    DocumentSource,
    JobKind,
    KnowledgeBaseStatus,
    VersionStatus,
)
from ...db.models.identity import Department, User
from ...services.acl import AclTrigger
from ...services.parsing.errors import EmptyParseError, ParseTooLargeError
from ...services.parsing.registry import FORMAT_MIMES, detect_probe
from ...services.storage.raw_store import delete_raw, store_raw
from ...workers.checks import require_positive_id
from ...workers.dispatch import dispatch_acl_change
from ...workers.queue import enqueue
from .keys import FIRST_ATTEMPT, hop_dedupe_key
from .states import StateConflictError, StatusWriter, authorize

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from ...services.storage.s3 import ObjectStorage

__all__ = ["FIRST_VERSION_NO", "INTAKE_STATUS", "IntakeResult", "accept_upload"]

#: 文件名里可能混进来的两种路径分隔符。反斜杠不是历史包袱，是真实输入：
#: IE 与部分表单控件会把上传路径原样送成 `C:\fakepath\月度报告.pdf`
_PATH_SEPARATORS = ("\\", "/")

#: 受理只会建第一版。重新导入（新版本）是后台的独立入口，不走这里，所以没有「取 max+1」这一支。
FIRST_VERSION_NO = 1

#: 首版主体集那条 `ACL_RECOMPUTE` 的批次段前缀，整段是 `intake:{version_id}`。
#:
#: 过 `services/acl/recompute.py:_BATCH_PATTERN` 的白名单（字母数字与 `._:-`，1-64），且**刻意由
#: version id 决定而不是随机串**：同 sha 重传走去重命中，既不建新 version 也不重排 PARSE——两条
#: 作业必须一起静默，否则「没新内容却重刷一遍整篇文档的索引权限」。随机串把这一步做成每传必刷，
#: 而它在受理侧看不出区别（命中支压根不走到这里），只有重传时才现形。
_INTAKE_BATCH_PREFIX = "intake"

#: 受理后版本的入口档。**不是 PENDING**：设计 §5 的表把这一步的出口写成 PARSING，
#: 因为受理已经排了 PARSE 作业，「等着被领」与「等着解析」之间没有别的生产者。
#: 与 `states.TRANSITIONS[StatusWriter.INTAKE]` 是同一件事的两处写法，由那条
#: 「表外迁移直接抛」的用例钉住；这里在导入期就 authorize 一次，改表会让本模块**起不来**，
#: 而不是等到第一次上传才发现。
INTAKE_STATUS = VersionStatus.PARSING

authorize(StatusWriter.INTAKE, None, INTAKE_STATUS)

#: 查无此人的那一句话，与 `services/retrieval/principals.py:_unknown_user` **逐字相同**。
#:
#: 同句是刻意的：「不存在」「跨租户」「已软删」三种事实合成一句话，否则用户 id 可以被枚举。
#: 这里不 import 那个私有函数——`services/ingest` 依赖 `services/retrieval` 会把检索与生成的
#: 整串 import 拖进受理路径，而两条链路本来互不相干。代价是这句话有两个产地，
#: 由 `tests/test_ingest_intake.py` 逐字对拍钉住（同 `workers/checks.py` 三个列宽常量的做法）。
_UNKNOWN_UPLOADER_MESSAGE = "用户不存在或不属于当前租户"


@dataclass(frozen=True)
class IntakeResult:
    """受理的账目。端点据此拼响应，排障据此定位是哪一行落歪了。

    字段分三组，**分界线是「这个事实是谁的」**：

    - `file_sha256` / `size_bytes` / `mime_type` 两条路径都取**本次请求**的读数（摘要由调用方传的
      字节算出，长度是它自己发的，mime 是我们探测的），所以永远非空、永远是真话。命中支也能把它们
      答对：去重判据是 sha256 相等，而摘要相等就必然长度相等，于是既不必读库里那两列（它们可空），
      也不会与库里的值分叉；
    - `document_id` / `version_id` / `version_no` / `status` 是**库内坐标**，只有新建支回；
    - `deduped` / `job_id` 是「有没有新作业要等」这一件事的两面。

    命中支那四列回 `None` 不是省事，是撤掉一台**存在性预言机**：`POST /v1/documents` 的调用方只被
    验过「能往这个知识库写」，而把既有文档的 id、版本号与状态原样回给它，等于允许用重传逐篇读出
    库里的行数、版本拓扑与卡在哪一档——那些都在别人的 ACL 底下。判据本身没变（同租户同库同摘要
    且未软删），变的只是**对外可见性**：回执说的是「已受理过，作业复用中」，不是「那一篇是几号」。
    代价写在这条取舍的账上：调用方看不出命中的那一版是 READY 还是 FAILED，进展归后台读。

    放宽成可空之后，构造期不变式**双向收紧**（见 `__post_init__`）：端点是 `asdict()` 直出、
    中间没有第二道渲染层，「忘了置 None」在类型上完全合法，只有这里拦得住。

    `job_id` 指向的是**内容链**那一条（PARSE）。同事务排出的第二条 `ACL_RECOMPUTE` 不进这个账目
    也不进对外响应：调用方要等的是「我的文件什么时候有索引」，而主体集那一条的成败不改变这个问题的
    答案；把两条塞进一个 `job_id` 要么改成列表（对外契约变形状），要么挑一条冒充全部（更坏）。

    `status` 因此只可能是新建支自己写下的 `parsing`——它是常量而不是读数，也就没有「历史脏值
    被 `VersionStatus(...)` 折成 500」那一档要处理了（`mime_type` 的可空性同理随之消失：旧行的
    那列在 0001 是 nullable，但我们不再读它）。
    """

    document_id: int | None
    version_id: int | None
    version_no: int | None
    status: str | None
    file_sha256: str
    size_bytes: int
    mime_type: str
    deduped: bool
    job_id: int | None

    def __post_init__(self) -> None:
        coordinates = (self.document_id, self.version_id, self.version_no, self.status)
        if self.deduped:
            if self.job_id is not None:
                raise ValueError("命中去重时不排新作业（job_id 必须是 None）")
            if any(value is not None for value in coordinates):
                raise ValueError("命中去重时不回库内坐标（那四列必须是 None）")
        elif self.job_id is None:
            raise ValueError("新建文档必须带上 PARSE 的 job_id")
        elif any(value is None for value in coordinates):
            raise ValueError("新建文档必须回全坐标（刚写下的行给不出 id 说明上游没落住）")


def accept_upload(
    session: Session,
    storage: ObjectStorage,
    *,
    raw: bytes,
    file_name: str,
    kb_id: int,
    tenant_id: int,
    uploader_id: int,
    bucket: str,
    max_bytes: int,
    declared_mime: str | None = None,
    request_id: str | None = None,
) -> IntakeResult:
    """落一份新上传。返回受理账目，不返回 ORM 对象。

    `request_id` 是**排作业那一支的关联键**（0010 起），由调用点从 `ActorContext` 递给这里，
    再往下透传给 `enqueue(PARSE)` 与 `dispatch_acl_change`——两条作业因此带同一枚 id，
    与「一次上传排出两条作业」这件事对齐。**命中去重那一支根本不排作业**，所以它也不写 id：
    第二发请求在 `ingest_job` 上没有任何痕迹，它的痕迹在审计账与那条中性回执里
    （`job_id=None`）。这与 `enqueue` 那条「幂等命中不覆盖」是同一件决定的两半——
    「谁排起了这条作业」的答案始终是第一次，不是最后一次。形状守卫不住在这里，
    在 `workers/queue.py:_require_request_id`（同一个形状判据不写两份，见 `rules/ingest.md`）。

    参数全是标量（同 `build_embed_handler` 的口径），把 `Settings` 翻成标量是调用点的事——
    服务层 import `Settings` 会让 worker 里的一次配置错误长成一条没有「运维配错」形状的失败。

    `declared_mime` **只作探测的第三条证据**，不入库：落库的是 `FORMAT_MIMES[probe.format]`，
    即「我们判定的格式」的可读形式。存客户端原串就等于再开一个「声明 pdf、内容像 txt」的
    存放处，而那个矛盾在探测层已经拒收过一次（`registry.py` 的 `FORMAT_MIMES` 注释）。
    """
    _require_shape(
        raw=raw,
        kb_id=kb_id,
        tenant_id=tenant_id,
        uploader_id=uploader_id,
        bucket=bucket,
        max_bytes=max_bytes,
    )
    size_bytes = len(raw)
    require_within_upload_cap(size_bytes=size_bytes, max_bytes=max_bytes)
    _require_not_empty(size_bytes=size_bytes)
    display_name = _require_display_name(file_name)
    # 判重是本事务的**第一句读**（2026-12-15 步 AE）。它短路的位置**没有**跟着上提：
    # 查无此库仍 404、库不可写仍 409、查无此人仍 403、探测不过仍 415，对外次序一字不变，
    # 变的只是「那两条锁定读排在事务建立一致读视图之前」。判据与代价在 `_has_duplicate`。
    sha256 = hashlib.sha256(raw).hexdigest()
    duplicate = _has_duplicate(session, kb_id=kb_id, tenant_id=tenant_id, file_sha256=sha256)
    _require_writable_kb(session, kb_id=kb_id, tenant_id=tenant_id)
    owner_dept_id = _resolve_owner_dept(session, uploader_id=uploader_id, tenant_id=tenant_id)
    mime_type = _canonical_mime(raw, display_name=display_name, declared_mime=declared_mime)

    if duplicate:
        # 中性回执：九个键都在场（客户端仍可按键名分支），但库内那一侧一个字节都不透出
        return IntakeResult(
            document_id=None,
            version_id=None,
            version_no=None,
            status=None,
            file_sha256=sha256,
            size_bytes=size_bytes,
            mime_type=mime_type,
            deduped=True,
            job_id=None,
        )

    document = Document(
        tenant_id=tenant_id,
        kb_id=kb_id,
        title=_title_of(display_name),
        file_name=display_name,
        source=DocumentSource.UPLOAD.value,
        # 归属部门在受理那一刻从上传人的主部门快照进来，之后不跟着调岗漂移。
        # 依据是 `content.py` 的列注释 + services/acl 的 fail-closed 口径：
        # 推导一次并落库，比每次重算都去读 user 表少一个「悄悄扩权」的窗口。
        owner_dept_id=owner_dept_id,
        created_by=uploader_id,
    )
    session.add(document)
    # store_raw 要 document_id 建键（`raw/{tenant}/{document}/source`），所以先 flush 拿 id
    session.flush()

    location = store_raw(
        storage,
        payload=raw,
        bucket=bucket,
        tenant_id=tenant_id,
        document_id=document.id,
    )
    document.object_key = location.object_key
    document.file_sha256 = location.sha256
    document.size_bytes = location.size_bytes
    document.mime_type = mime_type

    version = DocumentVersion(
        tenant_id=tenant_id,
        document_id=document.id,
        version_no=FIRST_VERSION_NO,
        status=INTAKE_STATUS.value,
        created_by=uploader_id,
    )
    session.add(version)
    try:
        # 版本号与坐标先落住，enqueue 才拿得到 version.id 拼键（`hop_dedupe_key` 要正整数）
        session.flush()
        job = enqueue(
            session,
            tenant_id=tenant_id,
            kind=JobKind.PARSE,
            dedupe_key=hop_dedupe_key(JobKind.PARSE, version.id, FIRST_ATTEMPT),
            document_id=document.id,
            version_id=version.id,
            request_id=request_id,
        )
        # 第二条作业：首版主体集。少了它整条链在向量那一跳死掉——`services/indexing/vectorize.py`
        # 在烧第一颗 embedding **之前**读 `document_acl`，而生产里 `materialize_document_acl` 唯一的
        # 调用点在激活那一跳（INDEX），INDEX 又要 EMBED 结算后才排。于是「只排 PARSE」的形状是
        # PARSE 成 → CHUNK 成 → EMBED 409 退避到烧满 `max_attempts` → 激活永远排不出来。
        # 走 `dispatch_acl_change` 而不是自己 `enqueue(ACL_RECOMPUTE)`：`rules/acl.md` 写明
        # 「排 ACL 作业只有本模块一个入口」，且它顺手把 `enqueues_job()` 那道「该不该排」一起判掉。
        # 位置在 `try:` 之内是硬要求：派发失败也要摘掉已上传的对象，与 PARSE 同一条补偿边界。
        dispatch_acl_change(
            session,
            tenant_id=tenant_id,
            trigger=AclTrigger.DOCUMENT_LEVEL_CHANGED,
            document_id=document.id,
            batch=f"{_INTAKE_BATCH_PREFIX}:{version.id}",
            request_id=request_id,
        )
    except BaseException as exc:
        # 对象已经在了，行没落住 → 摘掉对象再原样抛。删除本身失败不许盖掉原始异常：
        # 运维要看的成因是「为什么没落住」，孤儿对象只是这一条的代价，而且它可数、可清。
        _compensate(storage, bucket=bucket, object_key=location.object_key, origin=exc)
        raise

    return IntakeResult(
        document_id=document.id,
        version_id=version.id,
        version_no=version.version_no,
        status=version.status,
        file_sha256=location.sha256,
        size_bytes=size_bytes,
        # 取本地探测值而不是回读 `document.mime_type`：那一列在 0001 就是 nullable，回读会让
        # `IntakeResult.mime_type` 只能是 `str | None`，而这一支永远写的是非空串。
        mime_type=mime_type,
        deduped=False,
        job_id=job.id,
    )


# --- 闸门（全部在写任何东西之前） -------------------------------------------------


def _require_shape(
    *,
    raw: object,
    kb_id: object,
    tenant_id: object,
    uploader_id: object,
    bucket: object,
    max_bytes: object,
) -> None:
    """调用点的形状错误挡在触库之前。

    全部抛裸 `ValueError`（→ 500）而不是 4xx：这些入参没有一个是用户能控制的——
    `raw` 是端点读出来的字节，三个 id 来自已校验的身份与路径参数，`bucket` 与 `max_bytes`
    来自 Settings。放它们过去，最好的下场也是 `enqueue` 的 `_require_target` 报一条
    「document 42 在租户 1 下不存在」这种看不出谁写坏的 409。
    """
    if not isinstance(raw, bytes):
        raise ValueError(f"raw 必须是 bytes（收到 {type(raw).__name__}）")
    require_positive_id("kb_id", kb_id)
    require_positive_id("tenant_id", tenant_id)
    require_positive_id("uploader_id", uploader_id)
    # 字节上限不是 id，但判据完全一样（正整数、bool 单独挡）。复用而不另写一份，
    # 是因为 `checks.py` 的 doctrine 就是「同一个形状判据只有一处」
    require_positive_id("max_bytes", max_bytes)
    if not isinstance(bucket, str) or not bucket.strip():
        raise ValueError("bucket 不能为空白")


def require_within_upload_cap(*, size_bytes: int, max_bytes: int) -> None:
    """413 走 `ParseTooLargeError`，且**不**借道 `ParseLimits.require_bytes`。

    两件事叠在那儿：`require_bytes` 的文案说的是「解析上限」（这里挡的是上传上限，
    指向的旋钮是 `upload_max_bytes`，写错名字运维会去改错的那一个），而它返回 `None`，
    所以 `raise ParseLimits(...).require_bytes(n)` 是 `TypeError`——不是笔误，是形状不兼容。
    本层只有一个标量上限，直接抛即可；D3 保证 `upload_max_bytes <= parse_max_bytes`，
    因此过了这道必然过解析侧那道，两处抛同一个类型对上层是一个码。

    **P6 第二轮起它是公开的**，因为 HTTP 侧的有界读取（`api/deps.py:read_capped_body`）要复用
    同一处判据与同一句话。上限判断写两处就会漂移成两句文案、两种 413，而「同一个用户可见条件
    只有一个响应形状」是对外契约——与「ACL 判定只有一处」同一条理由。
    """
    if size_bytes > max_bytes:
        raise ParseTooLargeError(
            f"文件超过上传上限 {max_bytes} 字节",
            detail={"size_bytes": size_bytes, "max_bytes": max_bytes},
        )


def _require_not_empty(*, size_bytes: int) -> None:
    """零字节文件是 422，且必须在这一层判。

    `store_raw` 自己也挡空 payload，但它报的是 `RawIntegrityError`（409）——那一族说的是
    「两侧不一致，该修的是持旧坐标的一侧」，而这里两侧压根还没建起来。409 会把人指向
    「去修存储与库的一致性」，实际要做的动作是「传个有内容的文件」，方向相反。

    用 `EmptyParseError` 而不是 `ValidationError`：那个码（`empty_parse_result`）在解析层的
    docstring 里点名「空文件」是合法触发者，是**同一个事实的同一个名字**。另开一个
    `validation_failed` 会让「空文件」与「文件名太短」这类请求形状问题共用一个格子。
    """
    if size_bytes == 0:
        raise EmptyParseError(
            "文件内容为空，没有可检索的正文",
            detail={"reason": "empty_upload", "size_bytes": 0},
        )


def _require_display_name(file_name: object) -> str:
    """basename + 宽度判定。

    剥路径分隔符是**展示正确性**，不是安全：对象键只由整数 id 组成（`raw_store.py` 口径 1），
    文件名压根不进键。留这一条是因为 `file_name` 会回到 GET 响应里，一个
    `C:\\fakepath\\月度报告.pdf` 或者 `../../etc/passwd` 原样回显就是后台的一处噪声。

    空名与超宽都是 422 `ValidationError`：那是**请求参数**的问题，不是「解析出来没字」
    （后者是 `EmptyParseError`，两个码的修复动作不同：一个改文件名，一个改文件内容）。
    超宽**拒收而不是截断**：列宽是我们自己声明的（`FILE_NAME_MAX_LENGTH`），截断会让两个
    只差后缀的文件同名，而用户没有任何途径看出少了哪一段。真库上越过去是 1406，
    那条报错发生在 INSERT 上、看不出是「客户端给了超长文件名」还是「代码写坏了」。
    """
    if not isinstance(file_name, str):
        raise ValueError(f"file_name 必须是字符串（收到 {type(file_name).__name__}）")
    name = file_name
    for separator in _PATH_SEPARATORS:
        name = name.rsplit(separator, 1)[-1]
    name = name.strip()
    if not name:
        raise ValidationError(
            "文件名不能为空",
            detail={"reason": "empty_file_name", "raw_length": len(file_name)},
        )
    if len(name) > FILE_NAME_MAX_LENGTH:
        raise ValidationError(
            f"文件名超过 {FILE_NAME_MAX_LENGTH} 字符",
            detail={"reason": "file_name_too_long", "length": len(name)},
        )
    return name


def _title_of(display_name: str) -> str:
    """标题取 basename 去后缀。

    不需要宽度兜底：stem 恒是 basename 的前缀（`PurePosixPath` 只在**最后一个**点处切，
    且前导点的名字按「无后缀」处理，所以 `'.pdf'` 的 stem 是 `'.pdf'` 而不是空串），
    既然 basename 过闸时不超 `FILE_NAME_MAX_LENGTH`，标题就不可能超 `TITLE_MAX_LENGTH`。
    两个常量今天都是 512，但这句话不靠它们相等成立——用例分别钉两个列宽。
    """
    return PurePosixPath(display_name).stem


def _require_writable_kb(session: Session, *, kb_id: int, tenant_id: int) -> None:
    """知识库必须在本租户下存在、未删、且是 active。

    窄读而不是 `session.get`：`status` 是 `enum_column(KnowledgeBaseStatus)`，整实体加载会让
    一条脏值分方言坏事（规矩 11）：SQLite 在行加载期抛裸 `LookupError`
    （→ 500），MySQL 静默折成空串（→ 零信号）——两支都没有线索指向「这一行的枚举落在成员外」。
    `cast(..., String())` 拿原始串，脏值因此能走到下面那条 `unrecognized_status` 的 409 上。

    「不存在」与「跨租户」同句（404）——与身份那一族同理，可枚举性只对探测有意义，
    而知识库 id 同样是可以被遍历的。软删的知识库也走这一句：它对读端已经隐身，
    报 409 等于承认它还在。

    已归档（archived）是 409 而不是 404：那是「在，但此刻不收」，与「查无此库」是两个动作
    （前者要管理员改档，后者要调用方改 id）。合成一个码会让人去翻不存在的数据。
    """
    row = session.execute(
        select(cast(KnowledgeBase.status, String())).where(
            KnowledgeBase.id == kb_id,
            KnowledgeBase.tenant_id == tenant_id,
            KnowledgeBase.deleted_at.is_(None),
        )
    ).first()
    if row is None:
        raise NotFoundError("知识库不存在")
    status = row[0]
    if status == KnowledgeBaseStatus.ACTIVE.value:
        return
    detail = {"kb_id": kb_id, "status": status}
    if status != KnowledgeBaseStatus.ARCHIVED.value:
        # 枚举外的值：与 `principals.py` 的脏 status 同一 doctrine（fail-closed + reason 只进日志）
        detail["reason"] = "unrecognized_status"
    raise StateConflictError(
        f"知识库当前状态为 {status}，不接受新上传",
        detail=detail,
    )


def _resolve_owner_dept(session: Session, *, uploader_id: int, tenant_id: int) -> int | None:
    """上传人的主部门，落 `document.owner_dept_id`。查不到人 = 403；部门不可用 = 落空。

    走窄读（`select(User.id, User.primary_dept_id)`）而不是 `session.get(User, ...)`：
    `User.status / role` 两列都是 `enum_column`，整实体加载会让一条脏值在**行加载期**
    坏事（SQLite 抛裸 `LookupError` → 500；MySQL 静默折成空串 → 零信号，规矩 11），
    而这里要判断的事实里没有一个是那两列。

    两条判据的**不对称**是刻意的：

    - 人查不到（不存在 / 跨租户 / 已软删）→ 拒收整次上传。没有归属者的文档在后台没人负责，
      而 `created_by` 是 FK SET NULL——留一篇「作者已消失」的文档比拒一次请求更难办。
      谓词带 `deleted_at IS NULL` 但**不带 `status`**：离职与停用那一句话
      （「该用户已离职或停用，主体集合为空」）住在 `principals_for_user`，
      在这里复述一遍就是把同一个裁决写两处（P6 第一轮定案 3），且迟早与那边的枚举名单分叉。
    - 部门不可用（主部门为空、被软删、或 id 指向别租的脏值）→ 落 `None` 而**不报错**。
      列注释写的就是「部门被撤销时置空，重算按『无部门可见』收敛（fail-closed）」；
      报 409 会让这个人**从此再也传不了文件**，而正确的后果只是「可见范围收窄到仅作者」，
      需要管理员显式改归属而不是让调用方重试。跨租户的 dept id 在这一读里被
      `Department.tenant_id == tenant_id` 挡掉，不会把一个别租的部门号写进本租的文档。
    """
    row = session.execute(
        select(User.id, User.primary_dept_id).where(
            User.id == uploader_id,
            User.tenant_id == tenant_id,
            User.deleted_at.is_(None),
        )
    ).first()
    if row is None:
        raise PermissionDeniedError(_UNKNOWN_UPLOADER_MESSAGE)
    primary_dept_id = row[1]
    if primary_dept_id is None:
        return None
    live = session.scalar(
        select(Department.id).where(
            Department.id == primary_dept_id,
            Department.tenant_id == tenant_id,
            Department.deleted_at.is_(None),
        )
    )
    return live


def _canonical_mime(raw: bytes, *, display_name: str, declared_mime: str | None) -> str:
    """格式探测：415 在这一行发出，产物是要落库的规范 mime。

    探测吃的是 **basename 之后**的名字——`C:\\fakepath\\evil.pdf` 的扩展名判定不该由一个
    我们并不展示的字符串前缀决定。三条证据（扩展名 / magic bytes / 声明的 mime）打架时
    `detect_probe` 自己抛 `UnsupportedFormatError`（415），本层不重述判据。
    """
    probe = detect_probe(raw, file_name=display_name, mime_type=declared_mime)
    return FORMAT_MIMES[probe.format]


def _has_duplicate(session: Session, *, kb_id: int, tenant_id: int, file_sha256: str) -> bool:
    """同库同租户同摘要且已有版本 ⇒ 已经受理过。**只答是或否，不回任何一列**。

    2026-12-13 之前这叫 `_find_duplicate`，返回一个填好库内坐标的 `IntakeResult`。判据一字未动，
    动的是可见性：一个只被验过「能往这个知识库写」的调用方，拿得到既有行的 id / 版本号 / 状态，
    就把重传变成了一台逐篇扫描的存在性预言机（口径与代价写在 `IntakeResult` 的 docstring）。
    既然答案只有一个布尔，函数名也就改成它问的那句话。

    几个判据的形状要说清：

    - **谓词必须带 tenant_id**：与 `workers/queue.py` 那条「租户条件写在谓词里而不是取回来
      再比」同一条规矩。只按 kb_id 查的话，kb 已经挡了跨租，但这条查询在别的调用点（不带 kb
      的全库导入去重）复用时会把存在性做成可探测的。
    - **版本那一问仍然要判，理由在 2026-12-13 换过一次**：以前是「`version_id` 必填 int，
      给不出就别回」；现在是「没有版本行 = 内容链上从没跑过作业」，那种行当命中就是在承诺一件
      没在发生的事（回执说「作业复用中」而它没有作业），而新建支当场能把 PARSE 与首版主体集排出去。
      步 AE 之后它不再是 join 而是第二条锁定读，语义是 EXISTS，不是「命中的是哪一版」。
    - **不排序**：以前按 `Document.id desc, DocumentVersion.version_no desc` 取「最新那一版」
      回它的坐标。一列都不回之后它成了纯开销，留着反而误导「命中对应哪一版」还有意义。
    - **不看 `DocumentVersion.status`**：FAILED 也算命中。同样的字节重传一百次还是一百次
      失败，而「让运维重跑这一版」是后台 retry（`attempts + 1`，见 `keys.py` 为什么键里带轮次），
      不是这里再排一条作业。调用方看不出它卡在哪一档，这是中性化的已认代价。
      顺带一条：这一列是 `enum_column`，**不加载实体**就绕开了规矩 11 的两支下场
      （SQLite 的行加载期裸 `LookupError` 与 MySQL 的静默空串），脏值因此既炸不了也出不去。
    - **软删的文档不算命中**：读端已经把它藏了，回一个「已存在」指向用户看不见的行，
      表现就是「我明明删了，为什么传不上去」。那一行的字节留在存储里，是删除流程的代价，
      不是这里的判据。

    走 `ix_document_file_sha256`（`file_sha256` 是普通索引、非唯一），不需要新索引。

    2026-12-15 步 AE 把这一问从**一条 join 普通读**换成**两条单表锁定读**。
    判据四条 + 「有版本行才算命中」逐条照搬，改的是语句形状。三件会写反而且**都不报错**的事：

    - **两条都必须是锁定读。** 第四轮步 V 第 2 格量过：`FOR UPDATE` 序列化写者，**但不保证
      随后的普通 SELECT 拿到新值**——一致读视图若在拿锁之前建立，那句普通读回的是旧快照
      （`docs/progress/p6-round4.md` 步 V 那一节；`next_ordinal` 今天安全只因为它恰为事务首句）。
      所以「第一条等到对面提交、第二条走普通 SELECT」是一个**看着修好了其实没修**的形状，
      而对面刚插进去的那一版恰好就是第二问要判的东西。反向那条同样已量（`_find_grant` 第 3 格，
      `rules/acl.md`）：锁定读不受本事务视图约束。真库那格叫 G2，在
      `tests/test_ingest_dedupe_mysql.py`——替身级结构上测不出这件事（SQLite 不渲染
      `FOR UPDATE`，`rules/acl.md` 已记），别据此说这两条分支没测。
    - **调用点是事务首句。** 视图在事务的第一句**普通读**时建立。本函数的两条锁定读自己
      不受害，但「先有一句普通读、后加锁」这个次序一旦成立，下一个顺手把第二条改回普通读的
      人就会踩空，且踩空的样子是全绿。所以次序由 `tests/test_ingest_intake.py` 那条 AST
      用例钉住，不靠这段注释。
    - **不写 `of=Document`。** 2026-12-14 本会话编译复现：MySQL 方言把带 `of=` 与不带 `of=` 的
      join 锁定读渲染成**逐字相同**的 `… FOR UPDATE`——`of` 段被静默丢弃。写了它，version 行
      照锁而 docstring 声称只锁 document，这正是本仓最忌的「不报错的错」。拆成两条单表语句
      不只是风格：它是「锁集只有本表」这件事在 SQL 面上唯一成立的形式。顺带把锁序落进
      成文的全局序（`document → document_version`，见 `services/ingest/activation.py`），
      而一条 join 锁定读的锁序由优化器决定，不在我们手里。

    两条语句内部：

    - **第一条不带 `limit(1)`。** 命中的定义是「**存在**一个未软删的同摘要文档，且它**有**版本行」。
      给第一条限量会同时造出两件坏事：静默少锁其余候选（锁集不完整，竞态照旧），以及一个
      假阴性——排在前头那篇没有版本行、后头那篇有时，join 读成真而「取一条再判版本」读成假。
      同库同摘要的行数是个位数，全取不是成本。
    - **第二条只按 `document_id` 过滤**，不再带 tenant / kb：候选集已由第一条限定。叠第三、
      第四个谓词会把「`document_version.tenant_id` 是脏值」读成「没有版本」，而那条脏值与
      判据无关（原来的 join 也不带它）。它带 `limit(1)` 且不回任何一列——只判存在。
    - **kb 的软删那一问不在这里判。** `accept_upload` 的短路排在 `_require_writable_kb` **之后**，
      于是「软删库重传同一份文件」仍走那一句 404，判据只有一处。把 return 一起提上去会让
      去重挡在 kb 闸前面，回一个「已存在」指向用户已经看不见的库——那是计划前提 5a 点名
      要防的形状，也是「同一个用户可见条件分两句」的时间预言机。

    **代价是量出来的，不是形容词。** 锁窗口含一次 `store_raw` 的对象 PUT（`accept_upload` 里那一发，
    键要 `document_id` 所以只能排在建行之后）——与 `workers/hop_parse.py` 那处「不取
    `FOR UPDATE`」同一条取舍，这里**有意接受**：竞态对手恰好只有「同摘要并发」这一对
    （第四轮步 V 实测 0.253 / 0.140s），不同摘要之间不相撞；上界读数在
    `tests/test_ingest_dedupe_mysql.py`。
    锁等待超时抛的是裸 `OperationalError(1205)`，而 `core/errors.py` 只映射 `AppError`
    ⇒ 用户侧 500（规矩 21）。本轮**不加新错误码**，登记为已知暴露面并写明为什么今天不可达：
    生产 `innodb_lock_wait_timeout=50` 超过任何网关超时，客户端先拿到网关 504；夹具压到 2s
    才量得到它。给它的处置是「将来翻成 503/409，属并发预算那一轮」。

    最后，上面那句「**非唯一**」从「够用」变成了判据的一部分：空结果集上的
    锁定读能否取到 gap / next-key 锁从而挡住对面的 INSERT，仓内此前只在唯一索引上量过
    （`_find_grant` 那一次 1205）。这一格（G3）是 kb 行锚点要不要启用的裁决点，读数写在
    `docs/progress/p6-round5.md` 的步 AE 那一节。
    """
    candidates = (
        session.execute(
            select(Document.id)
            .where(
                Document.tenant_id == tenant_id,
                Document.kb_id == kb_id,
                Document.file_sha256 == file_sha256,
                Document.deleted_at.is_(None),
            )
            .with_for_update()
        )
        .scalars()
        .all()
    )
    if not candidates:
        return False
    # 只取主键、不回任何业务列：这一问的答案是一个存在性，不是一份读数（上面那条预言机口径）
    version = session.execute(
        select(DocumentVersion.id)
        .where(DocumentVersion.document_id.in_(candidates))
        .with_for_update()
        .limit(1)
    ).first()
    return version is not None


def _compensate(
    storage: ObjectStorage, *, bucket: str, object_key: str, origin: BaseException
) -> None:
    """尽力摘掉孤儿对象，失败只留痕、不改抛出的东西。

    两个方向都不能选错：**不能吞掉原始异常**（那是「为什么没落住」的唯一线索），
    也**不能把删除失败伪装成成功**（那会让孤儿数永远为 0 而存储一直在涨）。
    所以走 `BaseException.add_note`——原异常照抛，多一行注记。注记能进日志是因为
    `core/logging.py` 的链里有 `format_exc_info`（走 `traceback.format_exception`，
    3.11+ 会带 `__notes__`）；`errors.py` 那句 `repr(exc)` 本身是带不出注记的。

    注记里只写类型名与 key，不带上游原文：`delete_raw` 失败时手里的串可能含端点与凭据形状，
    而这份日志是要被贴进工单的（同 `tools/reconcile_index.py:_describe` 的口径）。
    """
    try:
        delete_raw(storage, bucket=bucket, object_key=object_key)
    except Exception as exc:  # 补偿失败只让孤儿对象多留一会儿，原始异常更要紧
        origin.add_note(f"补偿删除孤儿对象未成功（{type(exc).__name__}），key={object_key}")
