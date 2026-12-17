r"""部门树的写侧与读侧：建一个部门、按租户平铺列出现役部门。

名册（roster）= 「这个人是谁、挂在哪个部门、还算不算在职」那张账面。它住在 `services/roster`
而不是 `services/acl`，分界是 CLAUDE.md 规矩 2 的两句：`acl` 判「能看什么」，这里写
「组织长什么样」。两件事今天第一次接上——2026-12-15 之前 `department` /
`department_closure` 两张表**零 ORM 写者**（现量判据在 `.claude/rules/acl.md`），
读侧每次查询都从那里展开主体，而没有任何入口写得进去。

五条只在名册写侧成立的口径。

**一、本包一个 ACL 作业都不派，而且「不派」是判定不是漏了。** `document_acl` 是投影，
它的输入只有 `acl_grant` 与文档自身的档位/所有者；而**部门与角色的变更走的是另一条通路**——
`retrieval/principals.py:principals_for_user` 每次查询现算主体集（种子读的就是本包写的这两张表）。
所以改完树不排作业，下一次检索自然用新形状；排了也没有东西可重算
（`dispatch_acl_change` 的签名要求 `document_id`，一次部门变更对应不上任何一篇文档）。
这条与 `services/acl/grants.py` 模块口径一**相反**，而两边都对：那边写完必须同事务排一条
`ACL_RECOMPUTE`，因为 `acl_grant` 改的是投影的输入。抄错方向的下场是「改树排不出作业」
（编译期就红）或「改授权不排作业」（静默永不上效）。canonical 在 `.claude/rules/acl.md`
的「名册写端不派发」一节。

**二、闭包表由写侧当场补齐，且补齐前先看父节点的自反行在不在。** 读侧只查
`department_closure`，从不建（`principals_for_user` 取 `ancestor_id`）。**父缺自反行的下场不是
「父隐形」**——`retrieval/principals.py:_department_ids` 把种子部门**无条件并入**（它自己的口径 2
就是为此），所以父自己的成员照样拿到 `dept:父`。断的是**反方向**：子节点的祖先链是按
「父的全部祖先行」推出来的，父没有 `(父, 父, 0)` 那一行，子就少一行 `(父, 子, 1)`——
于是**打在父身上的授权对整棵子树不可见**，而打在子身上的仍然有效。症状是「同一个部门里，
上一层的文档忽然搜不到」，零报错。那种行今天只能来自手工写库或测试夹具，
但建子部门是它第一次有下游受害者，所以 `create_department` 在插之前判父的自反行，
缺则 409 点名，而不是安静写出一棵半通的树（规矩 10：留痕不许静默）。
同一条判据也被 `require_live_departments` 用在「把人挂进某个部门」那一侧（把人挂进一棵
半通的树，比建一个半通的节点更难排查——前者的账面看起来完全正常）。

**三、同父同名按「上一次提交的重放」处理（`already`），既不报错也不建第二行。**
三条理由叠在这里：本端点**没有删除通路**（口径四），误建只能靠 SQL 收拾；HTTP 客户端在
响应丢失后的标准动作是重发同一发 POST；而 `(tenant_id, parent_id, name)` 上没有唯一键，
数据库不会替我们挡。判据在列侧套 `func.lower()` 而不是直接比 `name`：生产库的
`utf8mb4_0900_ai_ci` 折叠大小写（`'R&D' = 'r&d'` 为真）而 SQLite 区分，
不显式折叠就是「替身级建出两行、真库建出一行」那一族（同 `username` 那条裁决，
住在 `db/models/identity.py`）。代价点名：于是「并列两个同名同级部门」在本产品里没有通路。
参数侧用的是 Python 的 `str.lower()`，**与 `services/auth/login.py:_read_user` 逐字同形**——
一个仓里两套折叠写法本身就是漂移源，比它挡住的那条非 ASCII 边角更贵。

**这条折叠只对 ASCII 字母严格两引擎同形**：SQLite 的 `lower()` 只处理 ASCII，MySQL 的
`LOWER()` 走 utf8mb4 全量。所以一个西里尔/希腊字母的大小型差异，重放判定在替身级为假、
在真库上为真。这里**不为此收字符集**：部门名要写中文，而中文在两套 `lower()` 下都原样返回，
误伤面为零，代价只是那条不对称留在账上（未收口项，`docs/progress/p7-round2.md` 步 C'）。
`username` 那一侧答案相反——它**收字符集**，判据与机制写在 `services/roster/users.py` 口径三。

**四、只交付「建」与「列」，没有改名、移动与删除。** `parent_id` 一经写下不再变：移动一个
部门要重写 O(子树 x 深度) 行闭包，还要回答「移动后哪些文档忽然可见了」——那是独立一格。
删除更要紧，而且它的坏法**比「不生效」更糟**：`_department_ids` 把种子与祖先一起交给
`_alive_ids` 滤软删，所以软删一个部门会**同时**做出两件相反的事——
打在它身上的授权立刻对它**自己的成员**失效（`dept:它` 离开集合），而它的**子孙**仍然顺着
闭包行拿到它上面那几层祖先，于是子树里的人几乎没失去什么。管理员点「删除」时想的既不是
这两件里的哪一件，而这两件都没有任何地方报错。所以删除要先把「软删一个部门是否级联子树」
判掉，那是独立一格（登记在 `docs/progress/p7-round2.md` 的步 C' 未验项与 `.claude/rules/acl.md`）。
本包因此一个 `deleted_at` 都不写：`department.deleted_at` 在步 C' 结束时**仍然零生产写者**，
读侧那几条谓词是为将来的写端就位的，不是为今天。

**五、树的深度有上界（`DEPARTMENT_MAX_DEPTH` = 32，2026-12-17 步 D' 落）。** 它接的是步 C'
交付前复核移交的那一格（台账 8.3）：`create_department` 的 `level` 跟着父节点走，而本包既不删
也不挪（口径四），所以在这一格落地前，调用方可以一路嵌套下去，每发只交一个 `{name, parent_id}`
的体，代价全落在账面那一侧——第 n 层多写 n 行闭包，读整棵树的人为此付。
（台账原句「只付常数成本」按字面不准，写侧成本随链长线性增长；这里按实情改口。）
三条与相邻格子的区别要写清：

- **判据读 `department.level`，不数闭包行**。前者已在取父 level 的那次读里到手（零新增查询），
  后者要再发一条 join。两列由同一次写维护，不一致今天只能来自手工写库。
- **上界不住在 HTTP 面**。`api/roster.py` 不 import 它（请求体里没有深度这一格，
  与 `MEMBERSHIP_MAX` 在 `Body(max_length=…)` 那一支不同形，差别写在常量注释上），
  由 `tests/test_roster_departments.py` 的 AST 发钉住「入口层一处都不提它」。
- **拒的时候不带 `reason`**。422 的出路只有一条（换父节点），不像 `closure_self_row_missing`
  那样需要按 reason 指到某张表；代价是 `docs/api.md` 的 reason 清单不因本格变化，
  界面只能按 HTTP 文本提示。

**bootstrap 不受这条影响**：`services/roster/seed.py` 自己写根（`level=1`、`parent_id=None`），
不走 `create_department`。台账 8.3 那句「M-2 挡住引导」因此在判定面成立（两条通路的形状一致）
而动作面不成立（引导那一发根本不经过这道闸）——这是「旧句为真但射程比读起来窄」的一发。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import func, select

from kb.core.errors import ConflictError, ValidationError
from kb.db.models import Department, DepartmentClosure
from kb.db.models.common import BIGINT_SIGNED_MAX
from kb.db.models.identity import DEPARTMENT_NAME_MAX_LENGTH
from kb.workers.checks import require_positive_id

from ..acl.guards import positive_id, require_roster_admin

if TYPE_CHECKING:
    from collections.abc import Iterable

    from sqlalchemy.orm import Session


class DepartmentResult(StrEnum):
    """一次建号请求的**前态**。两个值都是 200。

    形状与 `services/acl/grants.py:GrantResult` 同一族：成功码恒 200，
    「新建还是命中已有」住在 `data` 里（`rules/http-entry.md` 的响应口径）。
    """

    CREATED = "created"
    ALREADY = "already"


@dataclass(frozen=True, slots=True)
class DepartmentChange:
    """写操作的回执。

    `level` 与 `closure_rows` 是**读数**而不是回显请求：这一枚端点真正的产品形状是
    「深度算对没有、闭包补齐没有」，而这两件事在响应里不可见时，替身级用例只能靠再查一次库
    才能断言。多给两格，界面上「建完就画树」也少一次往返。
    """

    result: DepartmentResult
    department_id: int
    parent_id: int | None
    name: str
    level: int
    closure_rows: int


@dataclass(frozen=True, slots=True)
class DepartmentEntry:
    """列表里的一行。五格全部是 `department` 表自己的列，不含祖先名。

    不给 `path`（祖先链的名字串）：那要为每一行再走一次闭包 join，而界面拿到
    `parent_id` 自己就能拼树。与「成员关系明细不随用户列表出」那条同向——
    列表交坐标，详情交形状。
    """

    department_id: int
    parent_id: int | None
    name: str
    level: int
    sort_order: int


@dataclass(frozen=True, slots=True)
class DepartmentPage:
    """一页部门。游标形状照 `services/documents/reads.py:DocumentPage`，方向相反。

    **ASC 而不是抄列表那族的 DESC**：名册是要整体浏览的账面，不是「最新几条」。
    `id DESC` 配 `before_id` 在文档那一侧成立是因为「新上传的排前面」是产品语义；
    部门树没有这个语义，选 DESC 只会让「第 2 页」依赖第 1 页读完之后又建了几个部门。
    """

    items: tuple[DepartmentEntry, ...]
    has_more: bool
    next_after_id: int | None


#: `sort_order` 的可写区间。列是 `Integer`，MySQL 侧即 `INT`（有符号 32 位），
#: 而 SQLite 的 `INTEGER` 是 64 位——**超界在两引擎上是两种坏法**：真库 1264 越界报错，
#: 替身级静默存下并在某一天渲染成回绕后的数。所以判在服务层而不是只靠 pydantic。
#: 取 32 位而不是 64 位：这一列不是 id、不参与任何谓词，收窄它没有代价。
_SORT_ORDER_MIN = -(2**31)
_SORT_ORDER_MAX = 2**31 - 1

#: 部门树的最深层数（口径五）。**判据读 `department.level` 那一列**，它在
#: `_live_levels` 那次读里已经拿到，所以这一格上界的成本是零条额外查询——
#: 数闭包深度要再发一条 join，而那两列今天由同一次写维护（`_write_closure` 的口径：
#: 同生同灭但**不互相顶替**）。
#:
#: 为什么不是 `MEMBERSHIP_MAX` 那种「两侧都夹」的形状：归属条数是客户端交上来的数，
#: 深度是**推出来的**（父的 `level + 1`），请求体里没有那一格。把上界抄进 `Body`
#: 等于凭空造一个可交字段，还会让「交一个小的 `level`」变成绕过判据的路。
#: 所以 `api/roster.py` 不 import 它，由 `tests/test_roster_departments.py` 的 AST 发钉住。
#:
#: 32 的来历：组织树的现实深度在个位数，32 是「宽松到不误伤、紧到能挡住一条无界的链」。
#: 无界的代价是可核对的：闭包行随链长线性增长，而本包**没有删除与移动通路**（口径四），
#: 建出来的深链只能靠 SQL 收拾。
DEPARTMENT_MAX_DEPTH = 32


def create_department(
    session: Session,
    *,
    tenant_id: int,
    operator_id: int,
    name: str,
    parent_id: int | None = None,
    sort_order: int = 0,
) -> DepartmentChange:
    """建一个部门并补齐它的闭包行。同父同名已存在则回 `already`，零写入。

    守卫次序是硬的：**角色闸 → 形状 → 父节点判活与取 level → 深度上界 → 重放判定 → 才碰写**。
    角色闸排第一不是为了省一次查询，是为了不可枚举：非管理员拿一个不存在的 `parent_id`
    必须得到 403 而不是 404/422，否则「这个部门 id 存在吗」成了一条不需要权限的探针
    （`require_document_admin` 那条「闸排在文档读之前」同形）。

    深度上界排在**父节点判活之后**（口径五）。2026-12-17 落地时这里点名否证了台账 8.2 那句
    「上界排在判活之前因为它不必读库」——那句话在归属上界上成立，在深度上不成立：
    父的 `level` 不读到就判不了。翻过来的下场是把一行坏数据报成「你请求的形状不对」，
    客户端重发同一发永远撞在同一处（同口径二那条判据）。

    `tenant_id` 的坏形状在这一支由角色闸翻成 422，在下面 `list_departments` 由
    `require_positive_id` 翻成裸 `ValueError`。**这是既有分层的结果，不是本模块分叉**：
    写端要求「闸先于任何谓词说话」，读端没有闸所以只钉装配形状。写在这里是为了让下一个
    想「顺手统一一下」的人先读到这句。
    """
    require_roster_admin(session, tenant_id=tenant_id, user_id=operator_id)
    checked_name = _checked_name(name)
    # `None` 是「建顶级部门」而不是「父 id 没填」，所以形状判据只在这一支跑（`positive_id`
    # 收不了 None，把特判留给调用点比塞进闸里更清楚）。
    if parent_id is not None:
        positive_id(parent_id, name="parent_id")
    parent_level = _parent_level(session, tenant_id=tenant_id, parent_id=parent_id)
    order = _checked_sort_order(sort_order)
    if parent_level is not None and parent_level + 1 > DEPARTMENT_MAX_DEPTH:
        # 话术带两个数（上界与父当前所在层）：只说「太深」逼人自己数，而运维手上只有库。
        # 不带 `reason`：出路只有一条（换一个父），与 `closure_self_row_missing` 那类
        # 「坏处在库里、要按 reason 指到表」的判定相反（口径五）。
        raise ValidationError(
            f"部门树最深 {DEPARTMENT_MAX_DEPTH} 层，父节点已在第 {parent_level} 层"
        )

    replayed = _find_sibling(
        session, tenant_id=tenant_id, parent_id=parent_id, name=checked_name
    )
    if replayed is not None:
        # 回的是**库里那一行**的 name 与 level，不是重新算出来的：折叠比对之下
        # `R&D` 与 `r&d` 算同一次提交，而账面上只有一个真名（规矩 12 的「回读再判定」在
        # 这一层的形状）。回显请求会让调用方以为他那次提交生效了。
        return DepartmentChange(
            DepartmentResult.ALREADY,
            department_id=replayed[0],
            parent_id=parent_id,
            name=replayed[2],
            level=replayed[1],
            closure_rows=0,
        )

    department = Department(
        tenant_id=tenant_id,
        parent_id=parent_id,
        name=checked_name,
        level=1 if parent_level is None else parent_level + 1,
        sort_order=order,
    )
    session.add(department)
    session.flush()
    department_id = int(department.id)

    rows = _write_closure(
        session, tenant_id=tenant_id, department_id=department_id, parent_id=parent_id
    )
    return DepartmentChange(
        DepartmentResult.CREATED,
        department_id=department_id,
        parent_id=parent_id,
        name=checked_name,
        level=department.level,
        closure_rows=rows,
    )


def list_departments(
    session: Session, *, tenant_id: int, page_size: int, after_id: int | None = None
) -> DepartmentPage:
    """按租户平铺列出现役部门（`deleted_at IS NULL`），id 升序 + 整数游标。

    **读端不设角色闸**，与文档详情/列表同一裁决（`require_document_admin` 的 docstring 写了
    为什么删除设闸而详情/列表不设）：用户裁的是「读端可见性 = 租户边界」，而部门树是
    企业内部的公开面。代价点名：任何登录用户都能列出全组织的形状——那是自建名册的产品意图，
    不是漏设闸。

    `tenant_id` 坏法走裸 `ValueError`（来自 `ActorContext`，坏成非正是我方装配错，规矩 21）；
    `after_id` 是**我方发出去的数**，收到垃圾同样是装配问题而不是客户端可改的参数
    （`list_documents` 的 `before_id` 逐字同判）。`page_size < 1` 必须挡：放行 0 的下场
    不是报错而是**游标停住**——多取一行变 `limit(1)`，空数组配 `has_more=true`，
    翻页的客户端永远停在同一位置。
    """
    tenant = require_positive_id("tenant_id", tenant_id)
    if isinstance(page_size, bool) or not isinstance(page_size, int) or page_size < 1:
        raise ValueError(f"page_size 必须是正整数（收到 {page_size!r}）")

    conditions = [Department.tenant_id == tenant, Department.deleted_at.is_(None)]
    if after_id is not None:
        if isinstance(after_id, bool) or not isinstance(after_id, int):
            raise ValueError(f"after_id 是整数游标（收到 {after_id!r}）")
        # 夹的是**游标本身**，不是再加一条列上界：越界的整数在绑定参数期就炸
        # （SQLite 抛 `OverflowError`，不在 `AppError` 映射表里 ⇒ 用户侧 500，
        # 2026-12-13 在 `positive_id` 那条上实测过同族形状）。写成
        # `Department.id <= BIGINT_SIGNED_MAX` 挡不住它——那条夹的是列，不是被绑进去的数。
        # 下溢照发（`after_id <= 0` 匹配全部，等价于首页，不如实回就是撒谎）；
        # 上溢夹到 `id` 的取值上界，让下场是「翻到头」而不是 500。
        cursor = min(max(after_id, 0), BIGINT_SIGNED_MAX)
        conditions.append(Department.id > cursor)
        conditions.append(Department.id <= BIGINT_SIGNED_MAX)

    rows = session.execute(
        select(
            Department.id,
            Department.parent_id,
            Department.name,
            Department.level,
            Department.sort_order,
        )
        .where(*conditions)
        # 排序键与游标键同一列（全序自洽，链才不重不漏）
        .order_by(Department.id.asc())
        # 多取一行判 `has_more`，不做第二遍 `count(*)`（会随并发写漂移）
        .limit(page_size + 1)
    ).all()

    has_more = len(rows) > page_size
    items = tuple(
        DepartmentEntry(
            department_id=int(row.id),
            parent_id=None if row.parent_id is None else int(row.parent_id),
            name=str(row.name),
            level=int(row.level),
            sort_order=int(row.sort_order),
        )
        for row in rows[:page_size]
    )
    return DepartmentPage(
        items=items,
        has_more=has_more,
        next_after_id=None if not items else items[-1].department_id,
    )


def _checked_name(name: str) -> str:
    """部门名的形状判据：strip 后非空且不超列宽。

    存 **strip 之后**的串（与 `grants._checked_reason` 同判据）：两侧空白在界面上看不出来，
    却会让「研发部」与「研发部␣」成为两个同名部门，而口径三的重放判定挡不住它。
    长度按码点数：MySQL 的 `VARCHAR(128)` 在 utf8mb4 下数的也是字符。
    """
    if not isinstance(name, str):
        raise ValidationError(f"name 应为字符串，收到 {type(name).__name__}")
    token = name.strip()
    if not token:
        raise ValidationError("部门名不能为空白")
    if len(token) > DEPARTMENT_NAME_MAX_LENGTH:
        raise ValidationError(
            f"部门名不得超过 {DEPARTMENT_NAME_MAX_LENGTH} 字，收到 {len(token)} 字"
        )
    return token


def _checked_sort_order(sort_order: int) -> int:
    if isinstance(sort_order, bool) or not isinstance(sort_order, int):
        raise ValidationError(
            f"sort_order 应为整数，收到 {type(sort_order).__name__}"
        )
    if not _SORT_ORDER_MIN <= sort_order <= _SORT_ORDER_MAX:
        raise ValidationError(
            f"sort_order 超出可写区间 [{_SORT_ORDER_MIN}, {_SORT_ORDER_MAX}]（收到 {sort_order}）"
        )
    return sort_order


def require_live_departments(
    session: Session,
    *,
    tenant_id: int,
    department_ids: Iterable[int],
    field_name: str = "department_id",
) -> tuple[int, ...]:
    """校验这批部门坐标「挂上去有用」，返回去重升序的 id。给 `users.py` / `memberships.py` 用。

    与 `_parent_level` 共用同一条判据而不是各写一份：「父不可用」与「把人挂进一个不可用的部门」
    在账面上是同一件事，分两处写迟早漂移成「建子部门挡闭包断链，挂人却不挡」——而后一种更难排查，
    因为那一页名册看起来完全正常。

    空集合直接返回，不查库：`Department.id.in_(())` 在两个引擎上都合法但语义不同形
    （SQLAlchemy 会展开成 `1 != 1`，而 `NOT IN (())` 在 MySQL 上是**永真**——那一族只在
    「排除」语义上会咬人，见 `memberships.py` 的清空分支）。

    `tenant_id` 不在这判正：它是 `ActorContext` 里的装配坐标，坏法是裸 `ValueError`，
    分界与 `list_departments` 那句同一条。
    """
    ids = _checked_department_ids(department_ids, field_name=field_name)
    if not ids:
        return ()
    _live_levels(session, tenant_id=tenant_id, ids=ids, field_name=field_name)
    return ids


def _checked_department_ids(department_ids: Iterable[int], *, field_name: str) -> tuple[int, ...]:
    """把调用方递来的一批 id 收成去重升序元组，顺手挡掉 bool 与越界。

    走 `guards.positive_id`（422）而不是 `workers/checks.require_positive_id`（裸 `ValueError`）：
    这批 id 是**客户端这次填的引用**，不是我方装配出来的坐标。两处守门的分界写在
    `services/acl/guards.py` 文件头。
    """
    checked: set[int] = set()
    for raw in department_ids:
        positive_id(raw, name=field_name)
        checked.add(int(raw))
    return tuple(sorted(checked))


def _live_levels(
    session: Session, *, tenant_id: int, ids: tuple[int, ...], field_name: str
) -> dict[int, int]:
    """一次批量判活 + 一次批量判自反闭包行；返回 `{id: level}`。

    两种失败的下场不同，而且**都不该静默**（规矩 10）：
    - 不在 / 跨租户 / 已软删 ⇒ **422**：那是客户端这次填错的引用（`grants._writable_subject`
      同一分界，路径坐标那一句才走 404，见 `users.py` 的 `resolve_user_id`）。
    - 在、但闭包表里没有 `(d, d, 0)` ⇒ **409**：坐标是对的，**库里那一行是坏的**。
      422 会让客户端重试同一发并永远撞同一处，而这一发需要的是有人去补数据。

    报最小的那个 id 而不是整批：一次提交挂十个部门、其中两个坏，客户端要的是「改哪一个」。
    """
    rows = session.execute(
        select(Department.id, Department.level).where(
            Department.tenant_id == tenant_id,
            Department.id.in_(ids),
            Department.deleted_at.is_(None),
        )
    ).all()
    live = {int(raw_id): int(level) for raw_id, level in rows}
    missing = [dept_id for dept_id in ids if dept_id not in live]
    if missing:
        raise ValidationError(f"{field_name} 在本租户内不存在或已删除：{missing[0]}")

    self_rows = set(
        session.scalars(
            select(DepartmentClosure.descendant_id).where(
                DepartmentClosure.tenant_id == tenant_id,
                DepartmentClosure.ancestor_id == DepartmentClosure.descendant_id,
                DepartmentClosure.descendant_id.in_(ids),
            )
        )
    )
    broken = [dept_id for dept_id in ids if dept_id not in self_rows]
    if broken:
        raise ConflictError(
            f"部门 {broken[0]} 在闭包表里缺自反行，挂上去不会生效",
            detail={
                "reason": "closure_self_row_missing",
                "department_id": broken[0],
                "field": field_name,
            },
        )
    return live


def _parent_level(
    session: Session, *, tenant_id: int, parent_id: int | None
) -> int | None:
    """父节点的深度，顺带把「父坐标可不可用」一次判掉（口径二）。

    `parent_id` 的形状由 `create_department` 在调用前判（那里已经 strip 过名字、按同一次序
    排守卫），这里只吃 `None` 与一个已判过的正整数。
    """
    if parent_id is None:
        return None
    return _live_levels(
        session, tenant_id=tenant_id, ids=(parent_id,), field_name="parent_id"
    )[parent_id]


def _find_sibling(
    session: Session, *, tenant_id: int, parent_id: int | None, name: str
) -> tuple[int, int, str] | None:
    """同父同名且现役的部门，返回 `(id, level, name)`；按口径三读成「上一次提交的重放」。

    **普通读，不取 `FOR UPDATE`。** 两个理由。**其一**：`department` 上**没有 name 索引**——真库现量
    的索引集只有主键、`ix_department_tenant_id` 与外键那枚 `fk_department_parent_id_department`。
    于是这一发无论包不包 `func.lower()` 都是按租户索引取行再逐行比，
    锁定读要锁的就是**它扫到的每一行**，
    在单租户部署里等于整张部门表（`intake` 步 AE 量到的 gap 级排除是同族）。
    本模块初稿写的是「函数包裹让 MySQL 走不上索引」，那句在 P7 第二轮步 C' 被现量否证——
    它把一个本来就不存在的东西当成了原因，而实情比它说的更宽：不包裹也一样全扫。裁决不变（不取锁），
    变的是它便宜的代价其实更大。**其二**：这一列上没有唯一键，数据库本来也替我们挡不住并发同名，
    加锁只会把「两个管理员各建一个同名部门」换成一次等待。
    「并发下仍可能建出两行」这件事已在真库量到（`tests/test_roster_mysql.py` 的重名那一发：
    两笔未提交的同名创建**并存且零报错**，第三笔提交才判成 `already`），所以它从「登记为未收口」
    换成「带读数的在册未收口」。

    `parent_id IS NULL` 单开一支而不是写 `Department.parent_id == parent_id`：那个 `==  None`
    渲染成 `IS NULL` 靠的是 SQLAlchemy 对 `==` 的特例，换成 `in_()` 或参数化比较就永假。
    今天两种写法都对，但把「传 None 会自动变成 IS NULL」读成通用规律是下一个人的坑。
    """
    folded = name.lower()
    conditions = [
        Department.tenant_id == tenant_id,
        Department.deleted_at.is_(None),
        func.lower(Department.name) == folded,
        (
            Department.parent_id.is_(None)
            if parent_id is None
            else Department.parent_id == parent_id
        ),
    ]
    row = (
        session.execute(
            select(Department.id, Department.level, Department.name)
            .where(*conditions)
            .order_by(Department.id.asc())
            .limit(1)
        )
        .one_or_none()
    )
    if row is None:
        return None
    return int(row.id), int(row.level), str(row.name)


def _write_closure(
    session: Session, *, tenant_id: int, department_id: int, parent_id: int | None
) -> int:
    """补齐新节点的闭包行，返回写了几行。

    形状是 `(每个祖先, 新节点, 祖先 depth + 1)` 加一行自反 `(新, 新, 0)`——
    与 `tests/factories.py:build_closure` 是**同一条不变式的两处实现**（那边按显式祖先列表
    从 1 开始编号，这边按父的闭包行递推，两者对同一棵树给出同一批行）。两处一起改才不会漂。
    取父的**全部祖先行**而不是递归：父到根的链在闭包表里已经是平的，
    这正是选闭包表而不是递归 CTE 的那笔账（`db/models/identity.py:DepartmentClosure`）。

    顶级节点只写自反行，`depth` 恒 0；`level` 住在 `department` 行上，是给人看的深度，
    闭包里的 `depth` 是算权限的差值——**两列同生同灭但不互相顶替**（规矩 10 的「各有归属」）。
    """
    tenant = require_positive_id("tenant_id", tenant_id)
    session.add(
        DepartmentClosure(
            tenant_id=tenant,
            ancestor_id=department_id,
            descendant_id=department_id,
            depth=0,
        )
    )
    rows = 1
    if parent_id is not None:
        ancestors = session.execute(
            select(DepartmentClosure.ancestor_id, DepartmentClosure.depth).where(
                DepartmentClosure.tenant_id == tenant,
                DepartmentClosure.descendant_id == parent_id,
            )
        ).all()
        for raw_ancestor_id, raw_depth in ancestors:
            # 父自己的那一行（`(parent, parent, 0)`）在这支循环里贡献 `(parent, new, 1)`，
            # 与真祖先是同一个公式，所以**不特判 parent**——特判它才会写出漂移的树。
            session.add(
                DepartmentClosure(
                    tenant_id=tenant,
                    ancestor_id=int(raw_ancestor_id),
                    descendant_id=department_id,
                    depth=int(raw_depth) + 1,
                )
            )
            rows += 1
    session.flush()
    return rows


__all__ = [
    "DEPARTMENT_MAX_DEPTH",
    "DepartmentChange",
    "DepartmentEntry",
    "DepartmentPage",
    "DepartmentResult",
    "create_department",
    "list_departments",
    "require_live_departments",
]
