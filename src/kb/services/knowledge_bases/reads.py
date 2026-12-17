r"""知识库的读侧：按租户平铺列出现役库、单库详情。

本包的分界与「为什么不放进 `services/acl`」写在 `__init__.py`，这里只说读侧。
2026-12-17 之前 `knowledge_base` 在 HTTP 面**一个读端都没有**：界面要「建库、选库、归档」，
选库那一格靠的是本模块的列表，而它是全站查询范围的下拉数据源。

三条只在读侧成立的口径。

**一、读端不设角色闸，只设租户边界。** 与三枚名册读端、文档列表/详情同一条裁决
（`require_knowledge_base_admin` 的 docstring 写了为什么写端设闸而读端不设）。代价点名：
任何登录用户都能列出本租户全部知识库的名字、标识与状态——那是自建知识库的产品意图
（看不见库就选不了库，而选库是检索与问答的前置），不是漏设闸。
它与写侧那条「闸排在任何库读之前」是同一件事的两面：不设闸的读端把列表交出去，
设闸的写端因此必须把闸排在探测之前，否则「这个 id 在不在」成了第二份读端。

**二、归档的库仍然出现在列表里。** 看着反直觉（归档 = 收起来？），但这里是硬的：
`PUT /v1/knowledge-bases/{kb_id}` 是**唯一**能把状态改回 `active` 的通路，而它按 id 找那一行。
列表藏掉归档库 = 界面上再也点不到它 = 归档成了单向门，只能靠 SQL 打开
（`departments.py` 口径四那句「删除要先把级联判掉，否则只能靠 SQL 收拾」同族）。
所以 `status` 是列表行的一格而不是只在详情里出现——界面上「已归档」要一眼看见。
本包因此**不写**墓碑列（那才是真正隐形的一列）。判据
`grep -rn "deleted_at = " src/kb/services/knowledge_bases/` 现量 **1 行，而那一行就是本句自己**
——本仓「判据自污染」一族（先例见 `core/credentials.py` 函数头那格的四条分解）；
按「点 + 列名 + 等号」的语句形状复量则是 **0**，即本包零写者。
全仓现役的软删写端只有 `services/documents/removal.py` 一族，
`knowledge_base.deleted_at` 因此与 `department.deleted_at` 一样，
是「读侧谓词先就位、写端还没有」的形状。

**三、`status` 走窄列 + `cast(..., String())`（规矩 11）。** 整实体加载在两种方言上是两种坏法：
SQLite 于行加载期抛裸 `LookupError`（而 `core/errors.py` 只映射 `AppError` ⇒ 用户侧 500），
真 MySQL 静默把成员外的值折成空串（⇒ 零信号）。窄读在这里不只是防 500，它还是**可达性**：
「把一行脏 status 改回 active」的通路恰恰是本包的 PUT，加载不了实体就修不了数据
（同 `services/roster/users.py:UserRow` 那句）。**读到脏值时原样交出去**，不 fail-closed——
判定读（`services/acl/guards.py:_require_role`）遇到脏值必须换 403，回显读遇到脏值该让运维看见
自己塞进去的是什么，两种坏法不同因此不合并。

`services/ingest/intake.py` 早于本包在同一条纪律上写过一份实现（`_require_writable_kb`），
两处共用的是判据而不是代码：那边只取一列且判完即弃，这边要交出整个字段表。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from sqlalchemy import String, cast, func, select

from kb.core.errors import NotFoundError
from kb.db.models import Document, KnowledgeBase
from kb.db.models.common import BIGINT_SIGNED_MAX
from kb.workers.checks import require_positive_id

if TYPE_CHECKING:
    from sqlalchemy.orm import Session


@dataclass(frozen=True, slots=True)
class KbRow:
    """`knowledge_base` 一行里「要参与判定与回显」的那几列，逐列取、不加载实体。

    **没有 `owner_id`**：那一列今天零写者（`writes.py` 口径六），把它读进一个字段表
    会让下一个人在界面上加一格「负责人」并展示一个永远为 `null` 的值——
    一个恒空的字段比没有字段更坏，因为它看起来像是功能。
    """

    knowledge_base_id: int
    name: str
    slug: str
    description: str | None
    status: str
    profile_id: str | None


@dataclass(frozen=True, slots=True)
class KbEntry:
    """列表里的一行。四格，不含 `description`。

    不给描述：那一列 1000 字，列表拿它是「一屏几十行乘以 1000 字」的载荷，
    而界面上的下拉选库与列表都只显示名字。详情交描述，列表交坐标——
    与「成员关系明细不随用户列表出」同一条分界（`roster/departments.py:DepartmentEntry`）。
    """

    knowledge_base_id: int
    name: str
    slug: str
    status: str


@dataclass(frozen=True, slots=True)
class KbPage:
    """一页知识库。游标形状照 `DepartmentPage`（ASC + `after_id`）。

    **ASC 而不是抄文档列表那族的 DESC**：库是低频少量对象、要整体浏览与「选一个」，
    没有「最新建的排前面」这条产品语义；用 DESC 会让第 2 页的内容依赖第 1 页读完
    之后又建了几个库。
    """

    items: tuple[KbEntry, ...]
    has_more: bool
    next_after_id: int | None


@dataclass(frozen=True, slots=True)
class KbDetail:
    """单库详情，七键。

    `document_count` 是**现算的聚合**而不是列：`db/models/content.py` 那句
    「不存 doc_count 一类计数字段——计数会漂移，需要时按 document 表聚合」在这里就是「需要时」。
    三条口径要写清，否则这个数会被读成它不说的意思：

    1. 只数 `deleted_at IS NULL` 的文档行，**不分文档状态**——它是「这个库里有几篇」，
       不是「有几篇能被搜到」（后者要 join `document_version.is_active`，是另一件事）。
    2. 不数版本：一篇重传过的文档算一篇。
    3. 并发上传下它在两次详情之间会变，那是聚合的本质而不是 bug；正因如此它**只进详情**，
       不进列表——列表里一个每行都要现算的计数会把一次浏览变成 N+1 条 `COUNT`。
    """

    knowledge_base_id: int
    name: str
    slug: str
    description: str | None
    status: str
    profile_id: str | None
    document_count: int


#: 窄读的字段表，两份「按坐标取那一行」的读共用（`read_kb_row` / `find_kb_by_slug`）。
#: 抄两份的下场是将来加一格时只改一处，红话落在另一个调用点上。
#: `status` 那一枚**必须**带 `cast(..., String())`（文件头口径三），而 `label` 不是整齐：
#: 不命名的 CAST 表达式在两个方言上回到的结果键不保证还叫 `status`
#: （同 `services/roster/users.py` 那两枚 `.label(...)`）。
#: `list_knowledge_bases` 不复用它——列表只要四列，把 `description` 那一千字符
#: 拖进一屏几十行是另一种坏法。
_KB_COLUMNS = (
    KnowledgeBase.id,
    KnowledgeBase.name,
    KnowledgeBase.slug,
    KnowledgeBase.description,
    cast(KnowledgeBase.status, String()).label("status"),
    KnowledgeBase.profile_id,
)


def _to_row(row: Any) -> KbRow:
    """窄读的一行 → `KbRow`。逐字段收敛，不给调用方留 `Any`。

    两个方言回来的 Python 类型不严格一致（驱动层给 `bytes`-ish 的先例在
    `tests/test_roster_mysql.py` 那族里出现过），收敛做在这里，下游才只有一处要记得。
    """
    return KbRow(
        knowledge_base_id=int(row.id),
        name=str(row.name),
        slug=str(row.slug),
        description=None if row.description is None else str(row.description),
        status=str(row.status),
        profile_id=None if row.profile_id is None else str(row.profile_id),
    )


def read_kb_row(session: Session, *, tenant_id: int, kb_id: int) -> KbRow | None:
    """按坐标取那一行的窄读数；不存在 / 跨租户 / 已软删一律 `None`。

    供 `writes.py` 与下面的详情共用。取六列一次拿齐：判定要 `name` 与 `status`，
    回执要 `slug` 与 `description`，分两次读就是「回读再判定」判到一半（规矩 12）。

    **不取 `FOR UPDATE`**：本包没有一处做「读前态 → 算差集 → 写」的算术
    （`users.py` 那两枚锁定读锚的正是差集与「还有没有别人」）。PUT 是全量替换，
    两笔并发 PUT 的下场是后提交者覆盖，那恰是全量替换的语义；取锁只把
    「两名管理员各改一次」换成一次等待，而规矩 15 那句「锁挡得住别人同时改，
    挡不住别人已改完」在这格上说明的是它**不够**，不是它必要。
    """
    row = session.execute(
        select(*_KB_COLUMNS)
        .where(
            KnowledgeBase.id == kb_id,
            KnowledgeBase.tenant_id == tenant_id,
            KnowledgeBase.deleted_at.is_(None),
        )
    ).one_or_none()
    return None if row is None else _to_row(row)


def find_kb_by_slug(session: Session, *, tenant_id: int, slug: str) -> KbRow | None:
    """按 `(tenant_id, slug)` 找那一行，给写侧的重放判定与撞键后的复核用。

    **键必须带 tenant**（规矩 14）：那条唯一索引就叫
    `uq_knowledge_base_tenant_slug`，只按 slug 找会跨租户命中同名库，
    于是把「别的租户有个同名库」说成「你已经建过了」。

    普通读、不取锁，与 `roster/departments.py:_find_sibling` 同一个理由：
    这一发无论包不包裹函数都是走那条唯一索引定位，而这里的判定本来就要靠
    INSERT 之后那条键（`writes.py` 口径四的 savepoint），读到的行随时可以被并发写者改掉。

    **不加 `order_by` 也不加 `limit(1)`**：`(tenant_id, slug)` 那条唯一键不看 `deleted_at`，
    所以同名两行在任何状态下都不可能在场——软删谓词只会把那唯一一行**排除掉**，
    不会把它变成两行。这也正是 `writes.py:_read_slug_occupant` 反着读（不带软删谓词）的理由：
    已软删的库仍占着这个标识，撞键复核要认出的是「占着键的那一行」而不是「现役的那一行」。
    """
    row = session.execute(
        select(*_KB_COLUMNS).where(
            KnowledgeBase.tenant_id == tenant_id,
            KnowledgeBase.slug == slug,
            KnowledgeBase.deleted_at.is_(None),
        )
    ).one_or_none()
    return None if row is None else _to_row(row)


def list_knowledge_bases(
    session: Session, *, tenant_id: int, page_size: int, after_id: int | None = None
) -> KbPage:
    """按租户平铺列出现役知识库，id 升序 + 整数游标。

    分页六条口径逐条镜射 `services/documents/reads.py`（游标不页号、无 total、
    `has_more` 靠多取一行、三种越界分治、`deleted_at.is_(None)`、`page_size < 1` 挡）
    与 roster 那两枚列表的 ASC 版。**页大小的默认值与上界不住在这一层**，
    住在 `api/knowledge_bases.py`——与 `_PAGE_SIZE_DEFAULT` / `_PAGE_SIZE_MAX` 同一分界：
    pydantic 挡这次请求，服务层挡绕开 pydantic 的下游，而「默认给多少」是端点属性。

    `tenant_id` 坏法走裸 `ValueError`（来自 `ActorContext`，坏成非正是我方装配错，规矩 21）；
    `page_size < 1` 必须挡：放行 0 的下场不是报错而是**游标停住**——多取一行变 `limit(1)`，
    空数组配 `has_more=true`，翻页的客户端永远停在同一位置。
    """
    tenant = require_positive_id("tenant_id", tenant_id)
    if isinstance(page_size, bool) or not isinstance(page_size, int) or page_size < 1:
        raise ValueError(f"page_size 必须是正整数（收到 {page_size!r}）")

    conditions = [KnowledgeBase.tenant_id == tenant, KnowledgeBase.deleted_at.is_(None)]
    if after_id is not None:
        if isinstance(after_id, bool) or not isinstance(after_id, int):
            raise ValueError(f"after_id 是整数游标（收到 {after_id!r}）")
        # 夹的是**游标本身**而不是再加一条列上界：越界整数在绑定参数期就炸
        # （SQLite 抛 `OverflowError`，不在 `AppError` 映射表里 ⇒ 用户侧 500）。
        # 下溢照发（`after_id <= 0` 匹配全部，等价首页，不如实回就是撒谎）；
        # 上溢夹到 id 的取值上界，让下场是「翻到头」而不是 500。
        cursor = min(max(after_id, 0), BIGINT_SIGNED_MAX)
        conditions.append(KnowledgeBase.id > cursor)
        conditions.append(KnowledgeBase.id <= BIGINT_SIGNED_MAX)

    rows = session.execute(
        select(
            KnowledgeBase.id,
            KnowledgeBase.name,
            KnowledgeBase.slug,
            cast(KnowledgeBase.status, String()),
        )
        .where(*conditions)
        # 排序键与游标键同一列（全序自洽，链才不重不漏）
        .order_by(KnowledgeBase.id.asc())
        .limit(page_size + 1)
    ).all()

    has_more = len(rows) > page_size
    items = tuple(
        KbEntry(
            knowledge_base_id=int(row.id),
            name=str(row.name),
            slug=str(row.slug),
            status=str(row.status),
        )
        for row in rows[:page_size]
    )
    return KbPage(
        items=items,
        has_more=has_more,
        next_after_id=None if not items else items[-1].knowledge_base_id,
    )


def read_knowledge_base_detail(session: Session, *, tenant_id: int, kb_id: int) -> KbDetail:
    """单库详情：坐标上的那一行，外加现算的文档数。

    「不存在」「跨租户」「已软删」**同一句话术同一个码**（404），与
    `services/ingest/intake.py:_require_writable_kb` 逐字同句——那是刻意共用而不是巧合：
    知识库 id 是可以被遍历的，报「已删除」等于承认它还在，报「不在你的租户」等于泄露存在性。
    归档的库**不**走这一支（404 与 409 是两个动作，前者要调用方改 id、后者要找管理员），
    与那边那句「已归档是 409 而不是 404」同一个分界——读端因此比写端宽：
    详情要能把一个归档库的形状交出来，界面上才点得到「改回来」那一发。
    """
    tenant = require_positive_id("tenant_id", tenant_id)
    row = read_kb_row(session, tenant_id=tenant, kb_id=kb_id)
    if row is None:
        raise NotFoundError("知识库不存在")

    document_count = int(
        session.scalar(
            select(func.count(Document.id)).where(
                Document.kb_id == row.knowledge_base_id,
                Document.tenant_id == tenant,
                Document.deleted_at.is_(None),
            )
        )
        or 0
    )
    return KbDetail(
        knowledge_base_id=row.knowledge_base_id,
        name=row.name,
        slug=row.slug,
        description=row.description,
        status=row.status,
        profile_id=row.profile_id,
        document_count=document_count,
    )


__all__ = [
    "KbDetail",
    "KbEntry",
    "KbPage",
    "KbRow",
    "find_kb_by_slug",
    "list_knowledge_bases",
    "read_kb_row",
    "read_knowledge_base_detail",
]
