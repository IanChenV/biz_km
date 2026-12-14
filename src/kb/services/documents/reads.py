r"""文档主档的窄读：今天只服务 `GET /v1/documents/{document_id}`，别处不许借它。

`POST /v1/documents` 从 P6 第二轮起就回 `document_id`，而**全仓没有任何端点读得回那一格**——
拿着坐标没地方查，是 `docs/api.md` 挂着的那笔在册欠账（P6 第五轮步 AA 兑现第一枚）。
与 `services/ingest/progress.py` 同一族的存在理由：没有这一处窄读，「库里现在有什么」与
「对外承诺什么」就会混成一件事——改列名等于改 API 而没人知道。

四条只在读侧成立的口径。

**一、读不到的一律同一句 404「文档不存在」，且与身份层那句不合并。** 不存在 / 跨租户 /
已软删，三种事实共用一句话：分开报就把这枚端点做成了一台文档 id 枚举机。`services/acl/grants.py`
的三枚端点已经对外承诺过同一句 404（`_read_document`），本模块跟着**同一句话术**——同一个
「这篇文档不在」在两条通路上长两种样子，运维据此分不了该查授权还是该查坐标。
坐标越界是**第四种事实但 HTTP 通路上够不到**：路径参数在 pydantic 那关就 422 了
（`api/fields.py` 的 `DocumentIdPath`），本模块的 `_is_plausible_id` 自查只为绕开 pydantic 的
直调方（P7 回调、运维脚本）活着。不触库这一步是必需的：越界整数在 SQLite **绑定参数期**抛
`OverflowError` → 用户侧 500（2026-12-13 实测形状，`rules/http-entry.md` 的
`BIGINT_SIGNED_MAX` 一节）。HTTP 与服务层两侧各挡一次、不互相顶替——与
`services/ingest/progress.py` 口径的写法逐字同族。

**二、「走到哪一档」只看 `current_version_id` 指针指向的那一版，未激活时三列为 null。**
该指针的唯一写者是 `services/ingest/activation.py`（CLAUDE.md 现状段点名），**激活之前它是
NULL**——所以刚上传的文档在这里是 `status / version_no / current_version_id` 三列全 `null`，
这不是缺数据而是「还没有任何一版对外生效」的形状。判据刻意不用 `MAX(version_no)`：那是第二套
「哪版是当前版」的判据，在「新版已落行但尚未激活」时会给出指针没指的那一版，于是详情与检索
口径分叉。`status` 的词汇表与上传回执**同一套**（`VersionStatus`，不是 `DocumentStatus`）——
回执那格是 `INTAKE_STATUS.value = "parsing"`（`intake.py`），串链用例要断「详情字段与回执逐键
对齐」，两套枚举同名不同义就断不动。**`Document.status` 不外发**：它是零写者零读者的列
（`tests/test_ingest_activation.py` 已把这点写成在册事实），渲染出去等于对外承诺「已激活可
检索的文档是 `draft`」——那列将来有写者那天再进字段表（规矩 20）。

**三、三枚枚举列一律 `cast(..., String())` + 自己判，读不懂 ⇒ 409。**
`document.source`、`document.acl_level`、`document_version.status` 都是 `enum_column`，而整实体读
在两种方言上是**两种坏法**（2026-12-14 真库读数，`tests/test_api_jobs_mysql.py`）：SQLite 在行加载期
抛裸 `LookupError`，真 MySQL 由 `mysql.ENUM` 把成员外的值**静默折成空串**——后者更坏：它不等于任何
一档且零报错（规矩 11，canonical 在 CLAUDE.md）。三列的**写者状况不同，不能一栏处理**：
`source` 由 intake 写（新建支恒 `upload`）；`acl_level` 今天零写者却是**活的权限输入**
（`materialize._read_document_facts` → `principals.py` 读它），恒 `department` 有语义，改档位的写端
属后续轮；`document_version.status` 有两个按写者点名的写者（迁移表见 `rules/ingest.md`）。
「原样回显库里那个串」不是选项——调用方按值分支，一条没约定过的值让它分支不进任何一支而端点仍回
200，那比 409 更坏（`progress.py` 口径三同一判据）。

**四、普通窄读，不取 `FOR UPDATE`。** 与 `grants.list_grants`、`progress.read_job_progress`
同一条理由，且在这里更常规：`get_session` 在响应之后才提交，读端点持住 `document` 主行等于
把整篇文档的激活、物化、重算全部排在一次慢轮询后面——读端点的并发面比 worker 大。
详情要的是「刚才那一阵库里是什么」，不是「与作业结算逐字节一致」。**读端不参与竞态裁决**：
步 AE 取锁的是受理侧判重，与本模块无关，别据此「顺手统一」成读也加锁。
不进响应的列逐条有主：`object_key` 是对象存储坐标（`a9523b5` 那笔裁决的那扇门）、
`external_ref` / `last_indexed_at` 的写者属 P7 与重建那一轮（进字段表就是对外承诺）、
`deleted_at` 非空那支已判成 404（恒 NULL 的列进响应是给客户端一个永远为假的字段）、
`acl_version` 与主体串只活在索引侧（规矩 16）。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import String, cast, select

from ...core.errors import ConflictError, NotFoundError
from ...db.models import Document, DocumentVersion
from ...db.models.common import BIGINT_SIGNED_MAX
from ...db.models.enums import AclLevel, DocumentSource, VersionStatus
from ...workers.checks import require_positive_id

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

__all__ = ["DocumentDetail", "read_document_detail"]

#: 读不到时的同一句话。三种事实（不存在 / 属别的租户 / 已软删）共用它；越界那支经 HTTP 到不了
#: （pydantic 先 422），只服务绕开 pydantic 的直调方，理由见模块口径一。
#: 与 `services/acl/grants.py` 的 404 同一句话术，不另造一句。
_NOT_FOUND_MESSAGE = "文档不存在"

#: `detail` 里脏值的截断长度，与 `grants._unreadable_grant_row` / `progress._unreadable_row`
#: 一致。列宽都只有几十，截断只防「有人拿脏值拼了个超长串塞进日志」，不当安全边界。
_RAW_VALUE_KEEP_LENGTH = 64


@dataclass(frozen=True, slots=True)
class DocumentDetail:
    """一篇文档主档 + 现役版进展的快照。**只装标量与枚举，不挂 ORM 实体**。

    与 `JobProgress` / `IntakeResult` 同一条理由：挂实体的返回值一旦被调用方在会话关闭后读属性
    就是 `DetachedInstanceError`。枚举在这里已经**判过**是合法成员（口径三），所以字段类型是
    枚举而不是原始串——渲染成 JSON 里那个串是端点的事，由它显式取 `.value`。

    `status` / `version_no` / `current_version_id` 三列同生同灭：指针为 NULL（尚未激活）时
    三列全是 `None`，见模块口径二。串链用例的「逐键对齐」断言读的就是这一族形状。
    """

    document_id: int
    kb_id: int
    title: str
    file_name: str | None
    mime_type: str | None
    size_bytes: int | None
    file_sha256: str | None
    source: DocumentSource
    acl_level: AclLevel
    status: VersionStatus | None
    version_no: int | None
    current_version_id: int | None
    created_at: datetime
    updated_at: datetime


def read_document_detail(session: Session, *, tenant_id: int, document_id: int) -> DocumentDetail:
    """按 (租户, 文档 id) 读一次详情。读不到就是 `NotFoundError`（404），三种下场同一句话。

    两个 id 坏法的分界是刻意的，别顺手统一（`progress.read_job_progress` 同一族）：

    - `tenant_id` 来自 `ActorContext`，已经过身份接缝那道闸。它坏成非正整数是**我方装配错了**，
      走 `workers/checks.require_positive_id` 的裸 `ValueError`（规矩 21 → 500 + 日志）。
    - `document_id` 是**这次请求填的坐标**。越界或非整数的正确说法是「本租户下没有这样一篇文档」，
      就地 404 且**不触库**（越界整数触库在 SQLite 是绑定期 `OverflowError` → 500，见口径一）。
      `bool` 必须单挡——它是 `int` 的子类，`document_id=True` 会让谓词变成 `id == 1`，
      把「输入是垃圾」读成「租户的第一篇文档」。
    """
    tenant = require_positive_id("tenant_id", tenant_id)
    if not _is_plausible_id(document_id):
        raise _not_found(tenant, document_id)

    row = session.execute(
        select(
            Document.id,
            Document.kb_id,
            Document.title,
            Document.file_name,
            Document.mime_type,
            Document.size_bytes,
            Document.file_sha256,
            cast(Document.source, String()),
            cast(Document.acl_level, String()),
            Document.current_version_id,
            Document.created_at,
            Document.updated_at,
        )
        .where(
            Document.id == document_id,
            Document.tenant_id == tenant,
            Document.deleted_at.is_(None),
        )
        .limit(1)
    ).first()
    if row is None:
        raise _not_found(tenant, document_id)

    current_version_id = None if row.current_version_id is None else int(row.current_version_id)
    version_no: int | None = None
    status: VersionStatus | None = None
    if current_version_id is not None:
        # 指针非空才读版本行。谓词带 tenant：`document_version` 自己有租户列，不带就是把
        # 跨租户存在性做成可探测的（规矩 14 那一族），哪怕这一行今天结构上不可能跨租。
        vrow = session.execute(
            select(
                DocumentVersion.version_no,
                cast(DocumentVersion.status, String()),
            )
            .where(
                DocumentVersion.id == current_version_id,
                DocumentVersion.tenant_id == tenant,
            )
            .limit(1)
        ).first()
        if vrow is None:
            # 外键（`fk_document_current_version`，SET NULL）保证「指针非空而行不在」结构上
            # 不可达，判脏枚举那一支同判据「不可达仍要留」（`rules/ingest.md` 窄读一节第四条）：
            # 它防的是绕过 ORM 的写入与降级/回滚留下的半态，不是今天的正常通路。
            raise _dangling_pointer(document_id=document_id, version_id=current_version_id)
        version_no = int(vrow.version_no)
        status = _checked_version_status(vrow.status, document_id=document_id)

    return DocumentDetail(
        document_id=int(row.id),
        kb_id=int(row.kb_id),
        title=str(row.title),
        file_name=None if row.file_name is None else str(row.file_name),
        mime_type=None if row.mime_type is None else str(row.mime_type),
        size_bytes=None if row.size_bytes is None else int(row.size_bytes),
        file_sha256=None if row.file_sha256 is None else str(row.file_sha256),
        source=_checked_source(row.source, document_id=document_id),
        acl_level=_checked_acl_level(row.acl_level, document_id=document_id),
        status=status,
        version_no=version_no,
        current_version_id=current_version_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _is_plausible_id(value: object) -> bool:
    """`document_id` 是否可能是某一行的主键。越界与非整数一律「不可能」，由调用方翻成 404。

    步 AC 的 `removal.py` **必须复用这一枚**而不是再写一遍 `1 <= v <= BIGINT_SIGNED_MAX`：
    判据有两份，详情与删除的越界下场就会分叉——那正是对外看不出来、只在真库上分得开的一族。
    （`progress.py` 里的同名函数不归本包调：跨包顶替私有件等于把两个模块钉死，
    而两族端点允许各自演化下场。）
    """
    if isinstance(value, bool) or not isinstance(value, int):
        return False
    return 1 <= value <= BIGINT_SIGNED_MAX


def _checked_source(raw: object, *, document_id: int) -> DocumentSource:
    try:
        return DocumentSource(str(raw))
    except ValueError:
        raise _unreadable_row(document_id=document_id, column="source", raw=raw) from None


def _checked_acl_level(raw: object, *, document_id: int) -> AclLevel:
    try:
        return AclLevel(str(raw))
    except ValueError:
        raise _unreadable_row(document_id=document_id, column="acl_level", raw=raw) from None


def _checked_version_status(raw: object, *, document_id: int) -> VersionStatus:
    try:
        return VersionStatus(str(raw))
    except ValueError:
        raise _unreadable_row(
            document_id=document_id, column="document_version.status", raw=raw
        ) from None


def _unreadable_row(*, document_id: int, column: str, raw: object) -> ConflictError:
    """主档（或指针版本行）的枚举列躺着成员外的值。

    指向与分寸照 `progress._unreadable_row`：**列名进 `message`**（读者要知道修哪一列），
    **表名只在跨表时进列名**（`document_version.status` 那种写法，避免读者拿着 `status`
    去改错表）；脏值只截断进 `detail`，走 `register_error_handlers` 那句 `logger.warning`，
    出到客户端的只有状态与指向。`document_id` 进 `message` 不违反「内部标识只进 detail」——
    它就是本端点正常响应里那一格。
    """
    return ConflictError(
        f"编号 {document_id} 的文档记录在 {column} 列上读不懂，这一篇先按内部排障处理",
        detail={
            "document_id": document_id,
            "column": column,
            "value": str(raw)[:_RAW_VALUE_KEEP_LENGTH],
        },
    )


def _dangling_pointer(*, document_id: int, version_id: int) -> ConflictError:
    """`current_version_id` 非空而那一版读不到。结构上不可达（外键 SET NULL），到场即数据坏。

    不翻成 404：「文档不存在」那句是给三种正常事实准备的，拿它顶替数据损坏会把可修的问题
    说成查无此档。也不静默按「未激活」渲染 null 三列——那等于在响应里撒谎，而这枚指针正是
    检索与激活共用的那一份真相（规矩 10：留痕不许静默）。
    """
    return ConflictError(
        f"编号 {document_id} 的文档指向的当前版本读不到，这一篇先按内部排障处理",
        detail={"document_id": document_id, "current_version_id": version_id},
    )


def _not_found(tenant_id: int, document_id: object) -> NotFoundError:
    return NotFoundError(
        _NOT_FOUND_MESSAGE,
        detail={"tenant_id": tenant_id, "document_id": str(document_id)},
    )
