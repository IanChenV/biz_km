r"""文档主档的窄读：服务 `GET /v1/documents/{document_id}`（详情）与 `GET /v1/documents`（列表），
别处不许借它。

`POST /v1/documents` 从 P6 第二轮起就回 `document_id`，而**全仓没有任何端点读得回那一格**——
拿着坐标没地方查，是 `docs/api.md` 挂着的那笔在册欠账（P6 第五轮步 AA 兑现第一枚）。
与 `services/ingest/progress.py` 同一族的存在理由：没有这一处窄读，「库里现在有什么」与
「对外承诺什么」就会混成一件事——改列名等于改 API 而没人知道。

五条只在读侧成立的口径（一至四是详情与列表共同的，五是列表特有的，且与详情刻意相反）。

**一、读不到的一律同一句 404「文档不存在」，且与身份层那句不合并。** 不存在 / 跨租户 /
已软删，三种事实共用一句话：分开报就把这枚端点做成了一台文档 id 枚举机。`services/acl/grants.py`
的三枚端点已经对外承诺过同一句 404（`_read_document`），本模块跟着**同一句话术**——同一个
「这篇文档不在」在两条通路上长两种样子，运维据此分不了该查授权还是该查坐标。步 AC 起本包的
`removal.py` 也共用这两件（`is_plausible_id` / `document_not_found`），它们因此去掉了下划线：
**同一条判据与同一句话术各留一份产地的代价正是上面那句**，而私有命名挡不住第二份——它只会让
下一个人另造一份（`src/kb` 里零处 import 别模块的 `_` 前件，那是既有纪律而不是巧合）。
坐标越界是**第四种事实但 HTTP 通路上够不到**：路径参数在 pydantic 那关就 422 了
（`api/fields.py` 的 `DocumentIdPath`），本模块的 `is_plausible_id` 自查只为绕开 pydantic 的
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

**五、列表（`GET /v1/documents`）特有，三件，方向都与详情相反且各自是判定。**
其一，**不 SELECT `source` / `acl_level` / `document_version.status`**——这是规矩 11 的第三条出路
「要么别读」。详情只有一行，读不懂 ⇒ 那一行 409 可归因；列表一整页，一行脏值让整页 409 是不可
接受的形状，逐行丢掉又违反「留痕不许静默」（规矩 10）。两侧唯一各自干净的解就是「详情窄读 +
自判」与「列表根本不取那几列」——**别「顺手统一」**，往哪个方向统一都错。
对外的逐列取舍写在 `docs/api.md` 的 `GET /v1/documents` 与 `.../{document_id}` 两枚小节里，
`rules/http-entry.md` 的「文档读端一族」那一节随步 AF 落——在那之前**这一段就是推理的唯一落点**，
别处找不到（这不是遗漏，是那一格排在闭环步上）。代价是脏行仍会出现在列表里，这是接受项而不是漏网：
它恰是「列表只外发五列」这个决定换来的。
其二，**游标分页的三向越界各走各的**（`list_documents` 内逐条注释）：等值坐标（`kb_id`）越界 ⇒
空页且**不触库**；游标上溢 ⇒ **夹取**到 `BIGINT_SIGNED_MAX` 谓词照发（真库 `id < 2**70` 匹配全部，
2026-12-14 步 AA 真库读数的对偶——夹取不改变任何行的去留，只是让同一谓词在 SQLite 上不发抖）；
游标下溢 ⇒ 谓词照发、自然空页（「翻过头」如实回空，回首页才是撒谎）。三者方向不同、修法不同，
合并成「一律夹取」会把等值坐标的垃圾读成一个合法坐标（`kb_id` 夹到上界去匹配那一行）。
`has_more` 由**多取一行**判（`limit(page_size + 1)`，截断交在 Python 侧），不数第二遍库；
排序键与游标键同为 `document.id`（BigIntPK 自增，单调即时间序），全序自洽是游标链不重不漏的前提。
不交 `total`：那需要一个全仓没人核对过的 `count(*)`，且它随并发写变动（裁决过程在
`rules/http-entry.md` 的分页六条）。
其三，软删谓词是 **`deleted_at.is_(None)` 而不是 `is_(False)`**：MySQL 拿 `IS 0` 与可空时间戳比
**恒不成立**——写成后者是「SQLite 全绿、真库永远空列表」的假绿族（正对照格在两个档位都有，
`tests/test_api_documents_list.py` 与 `tests/test_api_documents_list_mysql.py`，规矩 13）。
不 join `knowledge_base`：那一族的 `status` 是枚举列，整表进结果就进两种坏法的射程，而列表不需要
它的任何一列。代价「软删库后其文档仍列出」与今天 `/v1/search` 不按 kb 软删收窄是同一个现状，
已写进 `docs/api.md`；kb 软删的连带效果整族属「知识库读写」那一轮。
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

__all__ = [
    "DocumentDetail",
    "DocumentListItem",
    "DocumentPage",
    "document_not_found",
    "is_plausible_id",
    "list_documents",
    "read_document_detail",
]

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
    if not is_plausible_id(document_id):
        raise document_not_found(tenant, document_id)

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
        raise document_not_found(tenant, document_id)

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


@dataclass(frozen=True, slots=True)
class DocumentListItem:
    """列表元素：**只有五列，没有一枚枚举列**。这不是性能取舍，是模块口径五的第一条——
    三枚枚举列根本不进 SELECT，脏值就没有「读不懂」的下场可言。

    与 `DocumentDetail` 同一条理由不挂 ORM 实体。`kb_id` 带上是调用方收窄下一页（`?kb_id=`）
    的坐标，不新增暴露面（详情已对外承诺同一格）。
    """

    document_id: int
    kb_id: int
    title: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class DocumentPage:
    """一页文档 + 两枚游标判据。`meta.has_more` / `meta.next_before_id` 从这里渲染。

    `next_before_id` 的契约（`docs/api.md` 逐字同步）：**空页 ⇒ `None`，非空页 ⇒ 本页末项**
    ——末页也给数，「停不停」由 `has_more` 判而不是由游标是否消失判；两种信号合并成一种
    （末页抹掉游标）会让「恰好整页的末页」与「还有下一页」在响应上同形。
    """

    items: tuple[DocumentListItem, ...]
    has_more: bool
    next_before_id: int | None


def list_documents(
    session: Session,
    *,
    tenant_id: int,
    page_size: int,
    kb_id: int | None = None,
    before_id: int | None = None,
) -> DocumentPage:
    """按 (租户, 可选 kb, 可选游标) 读一页文档。分页口径见模块第五条，这里只放逐支裁决。

    坐标坏法的分界与 `read_document_detail` 同一族、但**三向各走各的**，别合并（口径五之二）：

    - `tenant_id` 坏 ⇒ 裸 `ValueError`（`ActorContext` 已过闸，坏成非正是我方装配错，规矩 21）。
    - `page_size < 1` ⇒ 裸 `ValueError`。HTTP 侧 `ge=1` 在前面另有其人，这一道为绕开 pydantic
      的直调方活着。放行 0 的下场不是报错而是**游标停住**：多取一行变 `limit(1)`，空数组配
      `has_more=true`（第 0 行不存在，游标无处可取），翻页的客户端永远停在同一位置。
    - `kb_id` 越界/非整数 ⇒ 空页且**不触库**，复用详情的 `is_plausible_id`（同一判据不许有
      第二份，`:195` 那条注释点过名）。`bool` 是承重的一半：`True` 是 `int` 1，不短路就把
      「输入是垃圾」读成「租户的第一库」。越界半边挡 SQLite 绑定期 `OverflowError` → 500。
    - `before_id` 非整数 ⇒ 裸 `ValueError`。游标是**我方发出去的数**，收到垃圾是装配 bug，
      与「调用方填的坐标」方向不同（口径五之二）。上溢夹取、下溢照发，见下面两处注释。
    """
    tenant = require_positive_id("tenant_id", tenant_id)
    if isinstance(page_size, bool) or not isinstance(page_size, int) or page_size < 1:
        raise ValueError(f"page_size 必须是正整数（收到 {page_size!r}）")

    conditions = [Document.tenant_id == tenant, Document.deleted_at.is_(None)]
    if kb_id is not None:
        if not is_plausible_id(kb_id):
            return DocumentPage(items=(), has_more=False, next_before_id=None)
        conditions.append(Document.kb_id == int(kb_id))
    if before_id is not None:
        if isinstance(before_id, bool) or not isinstance(before_id, int):
            raise ValueError(f"before_id 是整数游标（收到 {before_id!r}）")
        # 上溢夹取（口径五之二）：真库上 `id < 2**70` 本来就匹配全部，夹到 BIGINT_SIGNED_MAX
        # 不改变任何行的去留，只是让同一谓词在 SQLite 上不在绑定期炸 500。
        conditions.append(Document.id < min(before_id, BIGINT_SIGNED_MAX))

    rows = session.execute(
        select(
            Document.id,
            Document.kb_id,
            Document.title,
            Document.created_at,
            Document.updated_at,
        )
        .where(*conditions)
        # 排序键与游标键同一列（全序自洽，链才不重不漏）；`id DESC` 因 BigIntPK 自增单调即时间序
        .order_by(Document.id.desc())
        # 多取一行判 `has_more`：第二遍 `count(*)` 会随并发写漂移，且不交 total 就没有第二次快照
        .limit(page_size + 1)
    ).all()

    has_more = len(rows) > page_size
    items = tuple(
        DocumentListItem(
            document_id=int(row.id),
            kb_id=int(row.kb_id),
            title=str(row.title),
            created_at=row.created_at,
            updated_at=row.updated_at,
        )
        for row in rows[:page_size]
    )
    # 游标只在**有行**时给数（空页 ⇒ None 是契约，见 DocumentPage）；下溢（`before_id <= 0`）
    # 走到这里自然是空页——谓词 `id < 0` 照发，不如实回空、改回首页才是撒谎
    next_before_id = None if not items else items[-1].document_id
    return DocumentPage(items=items, has_more=has_more, next_before_id=next_before_id)


def is_plausible_id(value: object) -> bool:
    """`document_id` 是否可能是某一行的主键。越界与非整数一律「不可能」，由调用方翻成 404。

    步 AC 起 `removal.py` 与列表共用这一枚（当时写的「必须复用而不是再写一遍」已经兑现）。
    名字因此去掉了下划线——**全仓 `src/kb` 零处 import 别模块的 `_` 前件**（2026-12-14 核对），
    跨模块共用的件写成私有的，下一个人只会另造一份。判据有两份的代价是：详情与删除的越界下场
    会分叉，而那正是对外看不出来、只在真库上分得开的一族。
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


def document_not_found(tenant_id: int, document_id: object) -> NotFoundError:
    """「文档不存在」那一句 404 的唯一构造点。步 AC 起删除侧共用它，不另造一句。

    三种事实（不存在 / 属别的租户 / 已软删）共用这一句，模块口径一点名过；分开报就把这枚端点
    做成了文档 id 枚举机。名字去掉下划线是因为 `removal.py` 要调它——**同一条 404 在两条通路上
    长两种样子**（详情说「文档不存在」、删除说别的）正是运维据此分不了该查坐标还是该查授权
    那一族的反面，所以那句话术与那身 `detail` 键必须只有一个产地。
    """
    return NotFoundError(
        _NOT_FOUND_MESSAGE,
        detail={"tenant_id": tenant_id, "document_id": str(document_id)},
    )
