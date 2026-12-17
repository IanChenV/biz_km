r"""人与部门的归属边：整批替换、按人读回。

`department_membership` 是「一人多部门」那一半，`user.primary_dept_id` 是「单主部门」那一半。
两半**各有写入口**，这不是设计上的漂亮，而是读侧已经按这个形状算了：
`retrieval/principals.py:_seed_department_ids` 取的是**两者的并集**。所以本模块不校验
「主部门必须也在归属集合里」，也不反向校验——校验会把两件独立的事绑成一个必须同时成立的
不变式，而读侧根本不要求它成立（下面第二条展开）。

六条只在本模块成立的口径。

**一、`is_primary` 那一列既不读也不写。** `department_membership.is_primary` 与
`user.primary_dept_id` 说的是同一件事的两种编码，而模型注释自己就点名了权威侧
（「但只有一个主部门（`user.primary_dept_id`）」）。判据是**按 AST 节点类型说话**，不是词扫：
`tests/test_roster_memberships.py::test_no_production_code_reads_or_writes_the_edge_is_primary_column`
断「全 `src/kb` 里 `is_primary` 的**属性访问节点**集合为空」，并单独登记同名**关键字实参**那一处
（`vectorstore/schema.py` 里 Milvus 表示「主键字段」，与本列无关）。
**所以它是零读者、零写者。**
这里原先写的是「`grep -rn is_primary src/kb` 只有两处命中」，**那句已被本步自己否证**；
交付前复核再否证一次，而且**否证的正是那句否证里写的数**：同一条命令今天量到 5 个文件，
但任何「几处」都不再写在这里——写下这个数的散文自己就带着这个名字，改一句话就换一个数
（初版登记 13 处时本模块占 5 处，口径六补了两句自述后变 7 处，代码一字未动）。
它和规矩 25 那族「散文举出自己排除的形状」是近亲而坏法不同：不是命中被误抓，
是**计数句自己给自己贡献命中**，所以这一格的正解是**不写数**而不是把数改对。
所以这里只留两条不随散文漂移的判据：AST 那一发（上面那句），以及按文件点名谁在本列上读写——
列声明在 `db/models/identity.py`、无关同名关键字在 `vectorstore/schema.py`、
渲染期响应字段名在 `api/roster.py`，其余命中全在本包 docstring 的自述里。
词扫分不清「这一列」与「这个名字」，而本列的口径恰好是「有名字命中但没有读写」——
所以换成 AST 那一发，它连带把「注释里提到」与「代码里访问」分开数。
处置是**不写**而不是镜像：镜像要维持
「改 `primary_dept_id` 时同步一批布尔」这条跨表不变式，而那条不变式今天没有任何读者在依赖，
代价却是它可以静默漂（`update_user` 挪主部门却忘了刷成员关系行）。留一列永远 False 的坏处是
后来人会以为「没人有主部门」，这一句因此要跟着这列走。**候选处置是连列带口径一起 DROP**，
先例是同表的 `department.is_partial`（`db/models/identity.py:Department` 记着为什么删而不是标注）；
本步不做它，因为一枚 DROP 列的迁移要把 A'-2 那批真库读数与双流对拍整体重跑，属独立一格。
**响应里那一格 `is_primary` 与本列无关**——它是在端点渲染期拿 `department_id == user.primary_dept_id`
现推的显示字段（权威侧只有一处，见 `MembershipView`），于是「列没人写」与「界面看得见主部门」
同时成立而不矛盾。别把它读成上面那句「零读者」的反例。

**二、整批替换（PUT）而不是加减。** 与 `users.py` 口径二同一条理由（本仓端点不建请求模型，
拿不到「键在不在」），另有一条这里独有的：**加减会漏**。`POST .../departments {add: [...]}`
加完之后客户端不知道账上还剩谁——上一次成功但响应丢了，重放就变成「又加一遍」，而本表的
唯一键让「又加一遍」是幂等的，这一条对加法成立；**对减法不成立**：一次丢失响应的删除重放
会删掉这次不该删的边。整批替换把「我期望的最终集合」写进请求，重放永远收敛到同一个形状。
代价点名：调用方必须先读后写（本模块的 `read_user_departments` 就是为这一条存在的），
且**并发替换是后写全赢**（没有版本号），两个管理员同时编辑同一个人的归属，后者静默覆盖前者。
接受它的理由是这一格的动作形状（一个人、一次、几个勾），与 `qa_version_seq` 那种
「同一条消息两人抢」不是同一族。真要做乐观并发，形状是给响应加 `updated_at` 回显并加
`If-Match`——那要先裁 `docs/api.md` 的写端点契约（本仓今天没有条件请求），属独立一格。

**三、改名册不派 ACL 作业，一句都不派。** `workers/dispatch.py:dispatch_acl_change` 的签名
要求 `document_id`（`departments.py` 模块头也记着这条），而「张三调去研发部」对应不上任何一篇
文档。真正的机制是**读侧在查询期算主体集**（`principals_for_user` 每次现算闭包），所以归属边
一变，下一次检索就已是新形状——不需要追任何东西，也就没有「追了一半」的窗口。
第二半同样要写出来：**今天没有任何主体缓存要失效**（步 A'-3b 现量 `CacheScope` 四档全仓零消费者）。
所以本模块不 import `workers/`。日后真加主体缓存那一格，**必须同批回来接** `cache_scope`，
否则「改完还看得到」会以一种不留痕的方式出现。

**四、锚点是 `user` 那一行，不是边本身。** 本表没有「一行代表一个人的一个归属状态版本」这种东西，
能被锁的只有两端。锁 `user` 行（复用 `users.resolve_user`，它顺带交出 404）而不是锁 N 条边：
锁 N 条边要先读到它们才能锁，而「读不到 = 不存在」与「不存在」在同一条语句里，
按边锁会死锁（两个管理员反向增删同一批部门时取锁次序相反）。锁住 `user` 之后，
同一个人的两次替换严格串行，不同人的替换互不相干——这正是这枚端点的并发粒度。

**五、空集合是合法输入且意思是「清干净」。** 不把它读成「没提交所以不动」（口径二），
也不报错。但它有一个必须点名的后果：若 `primary_dept_id` 仍指着某个部门，读侧的并集
**仍然**会 seed 出那个部门（`_seed_department_ids` 无条件并入主部门）。于是界面上会出现
「他不在任何部门，却看得到那个部门的文档」。**这不是 bug 而是那条并集的直接结果**，
而它同时说明「清归属」不等于「收权」——真要收权得改 `primary_dept_id` 或停权。
响应带回 `primary_dept_id` 就是为了让这一格不对称在账面可见，而不是让人去翻 `user` 详情。

**六、写不进去就整批退回，不交出一份少几行的集合。** 口径二说过「没有部分成功这一档」，
这一条把它兑现到**失败分支**上：替换末尾拿 `target` 与回读的 `after` 作差，非空即 409
（`membership_edges_not_applied`，报缺的那些坐标），由 HTTP 层的回滚把 DELETE 与已插的边一起退回。

它挡的是本模块唯一一处「账面自洽而内容不对」：`uq_membership_user_department` 不含 `tenant_id`
（那笔结构性矛盾在册），所以一条别家租户写的行会让 savepoint 牺牲掉那一条，而回读**诚实地**交出
少一行的集合、回执`replaced`、`added` 也少一格——整条链子零报错，管理员要两格而账面只给一格。
从前这里回 200，`tests/test_roster_memberships.py` 有一发把那个现行为钉成断言并在 docstring 里写了
「那格改动必须让这一发红」；2026-12-16 交付前的复核落的正是那一格，那一发因此改名为
`test_a_cross_tenant_row_turns_the_replacement_into_a_conflict`。

同一格里 `_apply_edges` 的 `IntegrityError` **不无条件当碰撞**：撞了先按那条唯一键的列回读，
读得到才认「已在、跳过」，读不到就原样上抛（换 500 + 日志，与 `users.py:_insert_user` 同形）。
两支的分工要写清，因为它们是**两件事**——回读答「炸的是不是我们预期的那条约束」，
末尾集合答「最终形状对不对」；跨租户脏行两支都过（回读说在，集合说少），所以它落 409 而不是 500。
把回读那一支去掉会让 schema 漂（外键 / 非空）被吞成少一行，把集合那一支去掉会让真少写回 200。

上界 `MEMBERSHIP_MAX` **定义在这一层**，`api/roster.py` import 它：逐条 savepoint 让列表长度直接
等于语句条数，而名册服务层被本仓点名为「有绕开 pydantic 的调用方」。步 C' 写下这句时按的是期货
（判据 `ls src/kb/processes/*.py` 当时只有 `__init__.py` 与 `worker.py` 两份）；
2026-12-17 步 D' 落了 `bootstrap.py`，**但它不走归属通路**（它只经 `seed.py` 写根部门，
不碰 `department_membership`），所以这一格住服务层的理由至今仍是那句**判断**而不是现量。
只在 `Body` 上写一次的下场是「界面上建不出、运维脚本建得出」那一族在这里重演。
计数口径两侧同形：**数提交的条目数，不看去重后的集合数**。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import delete, insert, select
from sqlalchemy.exc import IntegrityError

from kb.core.errors import ConflictError, ValidationError
from kb.db.models import Department, DepartmentMembership

if TYPE_CHECKING:
    from collections.abc import Iterable

    from sqlalchemy.orm import Session

from ..acl.guards import require_roster_admin
from .departments import require_live_departments
from .users import resolve_user

#: 一发归属替换最多带多少个部门。定义处住在这一层（模块口径六末段），`api/roster.py` import 它。
#: 100 取的是「现实组织里一人兼职数」的宽上界；超过它不是正常形状，是要人重新看一眼请求的形状错误。
MEMBERSHIP_MAX = 100


class MembershipResult(StrEnum):
    """一次替换的**效果**。两值都是 200。

    与 `UserResult` 那四枚不合并：这里的「没变」说的是边的集合，那里的「没变」说的是档位格。
    合成一枚 `unchanged` 就叫不出「这次到底动了几条边」，而那是界面唯一要显示的东西
    （`added` / `removed` 两个字段承担它）。
    """

    REPLACED = "replaced"
    UNCHANGED = "unchanged"


@dataclass(frozen=True, slots=True)
class UserDepartmentEntry:
    """一个人的一个归属部门。三格来自 `department` 表，不是边表。

    为什么读边却返回部门的列：边表只有 `department_id`，把它交给界面等于让界面再去拉一次
    部门树（`GET /v1/departments`）然后自己 join。本表的行与部门行**一定**同时存在
    （`department_id` 上有外键，且本模块不删部门），所以 join 不会让任何一行消失。
    """

    department_id: int
    name: str
    level: int


@dataclass(frozen=True, slots=True)
class MembershipView:
    """一个人当前的归属状态：人群档两格 + 边集合。

    形状与 `MembershipChange` 平行（都带 `user_id` / `primary_dept_id` / 部门集合），
    但来源不同：这一份是**读**，那一份是**写之后回读**。合并成一枚的代价是读端凭空得到
    `result` / `added` / `removed` 三格它不可能知道的字段，只能恒填 `null`——
    而 `docs/api.md` 的字段表按运行时键集对拍，会把这些恒空键一路带下去。

    `primary_dept_id` 与集合是**同一次解析**读出来的，端点因此可以直接渲染「哪一条是主部门」,
    不必再发第二句查询去拼这两个事实（拼不出同瞬时的那一份会说出「主部门不在归属里」这种
    既对又没人能解释的形状，见口径五）。
    """

    user_id: int
    primary_dept_id: int | None
    items: tuple[UserDepartmentEntry, ...]


@dataclass(frozen=True, slots=True)
class MembershipChange:
    """替换的回执。三个集合全部来自**回读**（规矩 12）。

    `department_ids` 是替换后的完整集合，`added` / `removed` 是相对前态的差。差值不自己算：
    「算出来的差」与「库里真少了哪几条」在并发下可以不同，而界面要显示的是后者。
    `primary_dept_id` 是**顺带回显**`user` 那一列，本函数不写它（口径五说明为什么必须回显它）。
    """

    result: MembershipResult
    user_id: int
    department_ids: tuple[int, ...]
    added: tuple[int, ...]
    removed: tuple[int, ...]
    primary_dept_id: int | None


def read_user_departments(
    session: Session, *, tenant_id: int, user_id: int
) -> MembershipView:
    """按人列出归属状态，边按 `department_id` 升序。不存在的用户 → 404（复用同一句）。

    **读端不设角色闸**，与 `users.list_users` / `departments.list_departments` 同一条裁决
    （读端可见性 = 租户边界）。这一枚比前两枚更需要把代价写清：它交出的不是「有谁」而是
    「这个人属于哪些部门」，是一张个人画像。今天接受它的理由是界面上的「编辑归属」弹窗
    本来就要读它（口径二说必须先读后写），而拒绝把读开给普通登录用户会让 PUT 变成
    「只有管理员能安全调用」的端点——那与角色闸已经给它的定位（roster admin）就重复了。
    日后收紧时改这一句 + `docs/api.md`，别在端点里加一行静默的闸。

    **这一发取的是 `resolve_user` 的 `FOR UPDATE`，不是普通读。** 判定而不是顺手：锚点行
    锁住以后，返回的「集合」与「主部门」来自同一瞬时，而这正是 PUT 要比对的两样东西——
    读端给出两份不同瞬时的快照，等于把口径五那格不对称做成一次竞态而不是一个事实。
    代价点名：一枚 GET 会挡住在飞的那次 PUT（同一个人），名册是低 QPS 面所以接受;
    另有一半代价是**替身级看不到的**——`FOR UPDATE` 在 SQLite 上是 no-op，
    所以这层串行化只有真库读数能证（规矩 13 同一条），本步未量。

    **不判部门活。** 边指向软删部门今天是不可达形状（本步无删除通路），真做删除时这一行
    要一并判「墓碑边是过滤掉还是标出来」（登记在 `docs/progress/p7-round2.md` 步 C'）。
    """
    current = resolve_user(session, tenant_id=tenant_id, user_id=user_id)
    return MembershipView(
        user_id=current.user_id,
        primary_dept_id=current.primary_dept_id,
        items=_rows(session, tenant_id=tenant_id, user_id=current.user_id),
    )


def replace_user_departments(
    session: Session,
    *,
    tenant_id: int,
    operator_id: int,
    user_id: int,
    department_ids: Iterable[int],
) -> MembershipChange:
    """把这个人归属于的部门集合整体换成 `department_ids`。

    守卫次序：**角色闸 → 上界 → 部门集合判活 → 人坐标 → 才碰写**。先判部门集合再解析人是刻意的：
    `require_live_departments` 只摸 `department` 表，不透露「这个 `user_id` 在不在」，
    所以非管理员拿到一个不存在的用户 + 一个不存在的部门，得到的仍是 403 而不是 404
    （`require_roster_admin` 的 docstring 同一条不可枚举判据）。上界排在角色闸之后、判活之前：
    排在闸之后是为了让非管理员拿到的仍是 403（否则一发越权请求能靠请求长度换到 422，
    等于给「你是不是管理员」之外多开一个可分辨的信号），排在判活之前是因为它不必读库。

    空集合清空全部边（口径五）。整批替换没有「部分成功」这一档：删与插在同一次 flush 里，
    提交点归 HTTP 层的 `get_session`；口径六把这半句撑到失败分支——写不进去是 409 而不是
    一份少了行的 200，回滚把这一发一起退回。
    """
    require_roster_admin(session, tenant_id=tenant_id, user_id=operator_id)
    requested = tuple(department_ids)
    if len(requested) > MEMBERSHIP_MAX:
        raise ValidationError(
            f"一次最多替换 {MEMBERSHIP_MAX} 个部门归属，收到 {len(requested)}"
        )
    wanted = require_live_departments(
        session,
        tenant_id=tenant_id,
        department_ids=requested,
        field_name="department_ids",
    )
    current = resolve_user(session, tenant_id=tenant_id, user_id=user_id)

    before = {
        row.department_id for row in _rows(session, tenant_id=tenant_id, user_id=current.user_id)
    }
    target = set(wanted)
    if before == target:
        # 重放不发写语句。这一句不是性能优化：`TimestampMixin.updated_at` 会因为任何一次
        # UPDATE 前移，而「管理员点了保存但什么都没改」与「他真的改过」在审计回看里是两件事
        # （本步不写审计是另一笔在册债，见 `users.py` 模块头第七条）。
        return MembershipChange(
            result=MembershipResult.UNCHANGED,
            user_id=current.user_id,
            department_ids=tuple(sorted(target)),
            added=(),
            removed=(),
            primary_dept_id=current.primary_dept_id,
        )

    _apply_edges(session, tenant_id=tenant_id, user_id=current.user_id, target=target)
    after = {
        row.department_id for row in _rows(session, tenant_id=tenant_id, user_id=current.user_id)
    }
    # 口径六：目标集合没整批落库就不是「替换成功而少一行」，而是 409 并把这一发退回。
    # 报缺的那些而不是整批：调用方要的是「哪几条没上」，其余坐标本来就在账面上、不该被重抄一遍。
    missing = sorted(target - after)
    if missing:
        raise ConflictError(
            f"归属替换没有整批落库，缺 {len(missing)} 条边",
            detail={
                "reason": "membership_edges_not_applied",
                "user_id": current.user_id,
                "department_ids": missing,
            },
        )

    return MembershipChange(
        result=MembershipResult.REPLACED,
        user_id=current.user_id,
        department_ids=tuple(sorted(after)),
        added=tuple(sorted(after - before)),
        removed=tuple(sorted(before - after)),
        primary_dept_id=current.primary_dept_id,
    )


def _rows(session: Session, *, tenant_id: int, user_id: int) -> tuple[UserDepartmentEntry, ...]:
    """那一份 join 读。列表读与替换前后的对账共用，判据只有一处。

    写成返回**元组**而不是在调用点各自 `.all()` 再各自解释行，是为了让「读的是哪三列」
    这件事在本模块只出现一次：替换前后各要读一次，若两处列不同，差集就会算歪。

    **两侧租户谓词都带，而不是只带边表那一侧。** 外键只保证「那一行存在」，不保证「同租户」，
    而本模块的失败半径恰好是跨租户的行（口径六）：少带 `Department.tenant_id` 时，一条指向别家
    部门的边会进 `before`，于是回执报「删掉了它」而 DELETE 根本没碰它（那条谓词带边表租户），
    账面从此对不上且零报错。写侧被 `require_live_departments` 挡着，所以这一枚是**纵深**：
    它挡的是脏行与未来的批量通路，不是当前端点能造出的形状。
    """
    rows = session.execute(
        select(
            Department.id,
            Department.name,
            Department.level,
        )
        .join(
            DepartmentMembership,
            DepartmentMembership.department_id == Department.id,
        )
        .where(
            DepartmentMembership.tenant_id == tenant_id,
            DepartmentMembership.user_id == user_id,
            Department.tenant_id == tenant_id,
        )
        .order_by(Department.id.asc())
    ).all()
    return tuple(
        UserDepartmentEntry(
            department_id=int(row.id),
            name=str(row.name),
            level=int(row.level),
        )
        for row in rows
    )


def _apply_edges(
    session: Session, *, tenant_id: int, user_id: int, target: set[int]
) -> None:
    """删掉不在目标里的、补上目标里缺的。一条 DELETE 加逐条 INSERT，只 flush。

    **DELETE 谓词带 `tenant_id`**（规矩 14）：`user_id` 单独也能定位（它是外键且属于一个租户），
    但「谓词里必须带 tenant」不靠调用方保证，靠语句保证。删的是这个人**全部**不在目标里的边，
    不是逐条删——逐条要 N 条语句且中间态可被别的读看到。

    **INSERT 不带 `is_primary`**（口径一）：走 **Core 侧**列默认 `False`。库里没有第二处兜底——
    那一列只声明 `nullable=False, default=False` 而**不带** `server_default`，真库现量
    `information_schema` 里它的 `column_default` 是 `NULL`
    （`tests/test_roster_mysql.py` 的库形状那一发）。
    这一句写在这里而不是靠模型默认，是因为下一位读代码的人会在 `is_primary` 上找「谁写它」，
    而答案必须是「没有人」。代价随之是**通路相关**而不是方言相关：绕开 ORM/Core 的写语句
    （运维手工、未来的批量 SQL）省略这一列会硬失败（真库 1364，SQLite 同样拒），不会静默落 `NULL`。

    **逐条插、逐条套 savepoint**，不是一条批量 INSERT。理由是一条批量的失败半径：
    `uq_membership_user_department` 不含 `tenant_id`，而「读前态 → 插」之间一定有一道缝
    （同一个人的并发替换已被 `user` 行锁串行化，剩下能钻进来的是直接写库与未来的导入通路）。
    批量语句撞键时**整条回滚**，于是「有一条已在」会让其余 N-1 条该插的也没插，
    而 `except IntegrityError` 那一支若只 `flush()` 就返回，函数会**静默交出一份少几行的集合**，
    回读出来的 `added` 还会诚实地说「就这些」——那是本模块唯一一处「账面自洽而内容不对」的形状。
    逐条 savepoint 把失败半径收到一条边上。但「撞了」不等于「那条已在」，所以每一撞都要回读
    （`_edge_row_present`）——不回读就是本模块从前那处「账面自洽而内容不对」：schema 漂与真碰撞
    在 `IntegrityError` 这一层同形，吞掉其中一种比上抛另一种贵得多。回读说「在」而本租户仍少一条
    的那一格（跨租户脏行）由调用点末尾的集合判接手，见口径六。
    先例是 `grants._write_grant_row`（一枚 savepoint 护一行）；不用 `ON CONFLICT DO NOTHING`
    是因为两个引擎的子句写法不同（MySQL 是 `ON DUPLICATE KEY`），而本仓的方言差纪律是让差异显式。
    """
    conditions = [
        DepartmentMembership.tenant_id == tenant_id,
        DepartmentMembership.user_id == user_id,
    ]
    if target:
        # 空目标时**不加**这一条谓词而不是写成 `not_in(())`：后者在 SQLAlchemy 里渲染成恒真，
        # 语义对，但它把「清空」这件事藏进一次依赖空集合渲染规则的比较里。少一列比巧一列好。
        conditions.append(DepartmentMembership.department_id.not_in(target))
    session.execute(delete(DepartmentMembership).where(*conditions))

    for department_id in sorted(target):
        try:
            with session.begin_nested():
                session.execute(
                    insert(DepartmentMembership).values(
                        tenant_id=tenant_id,
                        user_id=user_id,
                        department_id=department_id,
                    )
                )
                session.flush()
        except IntegrityError:
            # 这一条此刻真在账上（别人先写上了）才认碰撞，跳过它不影响「最终集合」这个语义。
            # 这里原先没有这一判据而是无条件 `pass`，配的注释断言「别的约束（外键 / 非空）照样
            # 从这里上抛」——**那句为假**：两种方言都把外键与非空违例一起折成 `IntegrityError`，
            # 于是它们走进同一支被吞掉，后果是「插了一条判活过的部门却违反外键」这种 schema 漂
            # 被降格成回执少一行而 HTTP 仍 200。上抛换 500 + 日志是诚实的下场（规矩 10、21）。
            if not _edge_row_present(session, user_id=user_id, department_id=department_id):
                raise

    session.flush()


def _edge_row_present(session: Session, *, user_id: int, department_id: int) -> bool:
    """那条**唯一键主张的行**现在在不在。只回答这一个问题，所以它故意不带租户谓词。

    这不是漏了规矩 14，而是这一枚读的东西与别的读不同：它答「刚才那一发炸的是不是
    `uq_membership_user_department`」，而那条键只有 `(user_id, department_id)` 两列。
    带上 `tenant_id` 会让一条跨租户的已有行被答成「没有」，于是把「已在」误判成 schema 漂——
    下场是 500 而不是 409，且这正是口径六要分开的那两件事被折成一件。
    租户那一半的账在 `replace_user_departments` 末尾那一步结：回读说那条在，集合说本租户少一条，
    于是 409。先例 `users.py:_insert_user` 的回读同样按 `uq_user_tenant_username` 的列查。

    走 Core 侧 `select(...).limit(1)` 而不是 `session.get()`：后者按主键取整实体，
    而这一列在脏值行上会碰规矩 11 那一族（本表没有枚举列，但取整行仍然比取一枚 id 贵）。
    """
    found = session.execute(
        select(DepartmentMembership.id)
        .where(
            DepartmentMembership.user_id == user_id,
            DepartmentMembership.department_id == department_id,
        )
        .limit(1)
    ).one_or_none()
    return found is not None


__all__ = [
    "MEMBERSHIP_MAX",
    "MembershipChange",
    "MembershipResult",
    "MembershipView",
    "UserDepartmentEntry",
    "read_user_departments",
    "replace_user_departments",
]
