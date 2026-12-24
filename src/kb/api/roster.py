r"""自建名册的 HTTP 面：部门树、用户主档、归属边。七枚端点。

业务判断全在 `services/roster/`（形状闸、角色闸、闭包补齐、停权撤销），这里只做三件事：
把 URL 与请求体翻成参数、把值对象渲染成信封、把形状挡在 pydantic 里。
与 `api/acl.py` 是同一套分工，抄的是形状不是判据。

四条只在端点成立的口径。

**一、操作人只来自 `ActorDep`，请求体里不开 `operator_id` 这一格。**
与 `api/acl.py` 口径一同族，但这一层的代价更硬：本包是 `user.role` 的**第一个写者**，
而「谁设的这个角色」是那四枚角色闸将来唯一能追溯到的东西。更要紧的是
**今天没有审计表承接它**（`audit_log.target_type` 冻结为 `"session"`，`user` 表没有
`created_by` 列，补它要一枚迁移——`services/roster/users.py` 模块头第七条），
所以这一格连「可以由客户端自报」这个可能性都不该存在：写进签名就迟早会被当成可用输入。

**二、`PUT /v1/users/{user_id}` 的 `role` 与 `status` 是必填体字段，没有默认值。**
这一条是本模块最容易顺手写歪的地方：给它们一个 `= UserRole.MEMBER` 之类的默认，
PUT 就在语法上还是 PUT、在语义上退成 PATCH。而下场不是「少改了一格」那么轻——
一发只带 `{"display_name": "张三"}` 的请求会把这个人**静默降成 member 并静默激活**，
一次误点的后果同时是权限与凭据两族。可选的两格（`display_name` / `primary_dept_id`）
本来就允许 `null`，省略与显式 `null` 同义（都按「无值」处理），这是全量替换**唯一**能表达的
两种意图；「不改」在这一形状里不存在，理由见 `users.py` 口径二。

**三、`role` / `status` 用枚举类型收，服务层再收窄一次。** 与 `acl.py` 的 `principal_type` 同形：
pydantic 那一句 422 给 OpenAPI 与「不进服务层就早退」，服务层那一句（`users.py:_checked_role`）
护住不走 pydantic 的通路（当时举的两例是「步 D' 的 CLI、运维脚本」）。两句**不同形**且都该存在：
pydantic 认精确值，所以 `" Super_Admin "` 在 HTTP 侧 422，而服务层会 strip + lower 收下——
**这不是矛盾**，写侧归一化只对绕开请求体的调用方生效，走界面的拼错就该让拼错的人看见。
把服务层那层摘掉是可行的（pydantic 已挡），但不做：`api/` 挡住的那一发只是三个入口之一。
**2026-12-17 步 D' 兑现之后，那句里的 CLI 一例不成立，要按读到的形状改**：
`services/roster/seed.py` 落第一行时 `role` 取的是模块常量（`_SEED_ROLE`），
**根本不经过那一支收窄**（判据 `grep -rn "checked_role" src/kb/services/roster/seed.py
src/kb/processes/bootstrap.py` → 0 命中）。所以引导不是「服务层那句的第二读者」，
它是「绕过了这两句的那一个」——这恰好是它必须存在的原因（第一行没有闸内侧的可写路径）。
「三个入口」这个数字仍然对，但第三个的名字是**运维脚本**而不是 CLI；
今天真正读服务层那一句的只有 `create_user` / `update_user` 两支，
判据 `grep -rn "checked_role" src/kb/services/roster/ | cut -d: -f1 | sort -u` 只回 `users.py`。
**两条判据都刻意把范围收到本文件之外**：不带范围的那一条会抓到写下它的本句自己，
于是「只命中一个文件」这句话在写完的当场返回两个——本步为同一族形状第三次改口
（前两处是 `db/models/identity.py` 与 `README.md` 的构造点判据）。

**四、成功码恒 200，所有 `result` 都是 200，且本模块不出现 201。**
现量：全仓 `src/kb/api/` 只有 `health.py` 写过响应状态码（readiness 的 503），
每枚 POST 写端都回 200。名册跟着这个形状，理由不是「保持一致」而是幂等语义：
`created` 与 `already`、`replaced` 与 `unchanged` 对**客户端的下一步动作**是同一个
（「账上现在是这样了」），把它们分到 201 与 200 会让重放的客户端必须写两个分支，
而重放恰恰是这些端点存在的理由（`already` 那一整支就是为它写的）。

分页两枚（部门、用户）都是 `meta` 里的 `{has_more, next_after_id}`，游标是 **id 升序的
`after_id`**，不是文档列表那族 `before_id`/DESC——判据在
`services/roster/departments.py:DepartmentPage`。
`page_size` 的默认值只能写 Python 默认值：FastAPI 0.165 在 `Query` 里放默认值会在**装饰期**
抛 `AssertionError`（`api/documents.py` 那格记着这条实测），所以「形状与缺省分居两处」
不是选择而是语法。

坐标的两枚路径注解只在本文件用（`UserIdPath`），所以不住进 `api/fields.py`——
那里的搬动条件是「第二个消费者出现在另一个文件里」（`fields.py` 模块头），今天没到。
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Body, Path, Query

from ..core.credentials import PASSWORD_MAX_CHARS
from ..core.db_sync import SessionDep
from ..db.models.common import BIGINT_SIGNED_MAX
from ..db.models.enums import UserRole, UserStatus
from ..db.models.identity import (
    DEPARTMENT_NAME_MAX_LENGTH,
    DISPLAY_NAME_MAX_LENGTH,
    USERNAME_MAX_LENGTH,
)
from ..services.roster import (
    MEMBERSHIP_MAX,
    DepartmentChange,
    DepartmentEntry,
    MembershipChange,
    UserChange,
    UserDepartmentEntry,
    UserEntry,
    create_department,
    create_user,
    list_departments,
    list_users,
    read_user_departments,
    replace_user_departments,
    update_user,
)
from .fields import RequestId
from .identity import ActorDep

router = APIRouter(tags=["roster"])

#: 名册两枚列表端点的分页形状。**与文档列表是两套常量**（`DOCUMENTS_PAGE_SIZE_*`），
#: 理由是量级不同：一个租户的部门与人是几十到几千，而文档是几万。名册要整树浏览，
#: 默认给到 100 让「一页装得下一个中型组织」；上界 500 挡的是「一发请求把全表读进内存」,
#: 而不是挡客户端不守规矩——真要说挡什么：`page_size` 会进 `limit()`，
#: 无上界时它是唯一一个由调用方决定的成本项。
_PAGE_SIZE_DEFAULT = 100
_PAGE_SIZE_MAX = 500

#: 一发归属替换最多带多少个部门。**常量不住在这一层**——定义在
#: `services/roster/memberships.py:MEMBERSHIP_MAX`，理由与 `role` / `status` 那两枚形状闸同族
#: （口径三）：pydantic 挡的是走界面的那一发，服务层挡的是共同的下游（步 D' 的 bootstrap、
#: 运维脚本）。这里 import 它是为了让**上界只有一个数**：各写一份的下场是改一侧忘另一侧，
#: 而两侧不同形时红话是「422 说的是 100，500 那条通路却放进去 500 条」。
#: 这一格必须有上界：`_apply_edges` 是逐条 savepoint 插，列表长度直接等于语句条数,
#: 而请求体大小不是这里的约束（每个元素只有一个整数）。

#: 路径里的用户坐标。**不带 `strict=True`**，与 `api/fields.py:DocumentIdPath` 同一条理由
#: （路径值永远是字符串，带 strict 会让合法请求恒 422），canonical 在那份文件里。
UserIdPath = Annotated[int, Path(gt=0, le=BIGINT_SIGNED_MAX)]

#: 部门名的上界 import 自模型（列宽只有一个定义处）。服务层还有一道同形判据
#: （`departments._checked_name`），两侧各挡一次、不互相顶替——走 pydantic 的这一发
#: 早退在查询之前，不走 pydantic 的那一发由后者兜住（`acl.py` 的 `reason` 同一族）。
_DEPARTMENT_NAME_MAX_CHARS = DEPARTMENT_NAME_MAX_LENGTH
_DISPLAY_NAME_MAX_CHARS = DISPLAY_NAME_MAX_LENGTH
_USERNAME_MAX_CHARS = USERNAME_MAX_LENGTH


@router.post("/v1/departments")
def create_a_department(
    actor: ActorDep,
    session: SessionDep,
    name: Annotated[str, Body(min_length=1, max_length=_DEPARTMENT_NAME_MAX_CHARS)],
    parent_id: Annotated[int | None, Body()] = None,
    sort_order: Annotated[int, Body()] = 0,
) -> dict[str, Any]:
    """建一个部门，同批补齐它的闭包行。

    `parent_id` 省略或 `null` 都是**建顶级部门**，不是「没填」——这是本端点唯一一个
    「缺省有语义」的格子，服务层因此对它单开一支判据（`create_department` 里那句
    `if parent_id is not None`）。`name` 的两道闸读同一个常量（见 `_DEPARTMENT_NAME_MAX_CHARS`）。

    同父同名回 200 + `result="already"`，**且 `department_id` 是库里那一行的**：
    折叠比对之下 `R&D` 与 `r&d` 算同一次提交，回显请求值会让调用方以为他那次提交生效了
    （`services/roster/departments.py` 口径三）。`closure_rows` 在 `already` 那一支是 0，
    它是「这次真写了几行闭包」而不是「这个节点有几层祖先」。

    角色闸排在任何部门读之前：非管理员拿一个不存在的 `parent_id` 得到 403 而不是 404/422。
    """
    change = create_department(
        session,
        tenant_id=actor.tenant_id,
        operator_id=actor.actor_user_id,
        name=name,
        parent_id=parent_id,
        sort_order=sort_order,
    )
    return {"success": True, "data": _department_change_reads(change)}


@router.get("/v1/departments")
def read_departments(
    actor: ActorDep,
    session: SessionDep,
    page_size: Annotated[int, Query(ge=1, le=_PAGE_SIZE_MAX)] = _PAGE_SIZE_DEFAULT,
    after_id: Annotated[int | None, Query(gt=0, le=BIGINT_SIGNED_MAX)] = None,
) -> dict[str, Any]:
    """平铺列出租户的现役部门。**读端不设角色闸**。

    可见性只到租户边界，与文档详情/列表同一条用户裁决：部门树是企业内部的公开面，
    界面上的「选父部门」下拉本来就要读它。代价点名（不是漏设）：**任何登录用户都能列出
    全组织结构**。这条口径的 canonical 在 `services/roster/departments.py:list_departments`,
    日后收紧时改那一处 + 本节字段表，别在端点里加一行静默的闸。

    不给 `path`（祖先名串）也不给「本部门有几人」：列表交坐标，`parent_id` 足够界面自己拼树。
    """
    page = list_departments(
        session,
        tenant_id=actor.tenant_id,
        page_size=page_size,
        after_id=after_id,
    )
    return {
        "success": True,
        "data": {"departments": [_department_row(item) for item in page.items]},
        "meta": {"has_more": page.has_more, "next_after_id": page.next_after_id},
    }


@router.get("/v1/users")
def read_users(
    actor: ActorDep,
    session: SessionDep,
    page_size: Annotated[int, Query(ge=1, le=_PAGE_SIZE_MAX)] = _PAGE_SIZE_DEFAULT,
    after_id: Annotated[int | None, Query(gt=0, le=BIGINT_SIGNED_MAX)] = None,
) -> dict[str, Any]:
    """平铺列出租户的现役账号。同样**不设角色闸**，代价比部门树那一枚更重。

    这里交出的不是「组织长什么样」而是「公司里有谁、叫什么、担任什么角色」——
    PII 与角色分布两份情报。今天仍按「登录用户可见」处理（界面上的选人框要列人），
    并把这一句写进 `docs/api.md` 而不是只留在代码注释里：它是**可以被收紧的一格**，
    而它现在被读成产品意图。判据与两处代价的 canonical 在
    `services/roster/users.py:list_users`。

    软删账号**不列**（`deleted_at IS NULL`）。库里今天没有任何 `user.deleted_at` 的写者，
    所以这一条过滤是为将来的写端就位的，不是为今天——与部门列表同一句。
    """
    page = list_users(
        session,
        tenant_id=actor.tenant_id,
        page_size=page_size,
        after_id=after_id,
    )
    return {
        "success": True,
        "data": {"users": [_user_row(item) for item in page.items]},
        "meta": {"has_more": page.has_more, "next_after_id": page.next_after_id},
    }


@router.post("/v1/users")
def create_a_user(
    actor: ActorDep,
    session: SessionDep,
    username: Annotated[str, Body(min_length=1, max_length=_USERNAME_MAX_CHARS)],
    password: Annotated[str, Body(min_length=1, max_length=PASSWORD_MAX_CHARS)],
    display_name: Annotated[str | None, Body(max_length=_DISPLAY_NAME_MAX_CHARS)] = None,
    role: Annotated[UserRole, Body()] = UserRole.MEMBER,
    primary_dept_id: Annotated[int | None, Body()] = None,
) -> dict[str, Any]:
    """建一个带口令的账号。用户名已在账上则 `result="already"`，零写入、**不比口令**。

    `role` 的默认值是 `member`，而这个默认**是承重的**：它不是「客户端没填就不设」，
    而是「客户端没填时这一次请求不需要过 `require_role_admin`」。判据住在
    `users.py:_gate_role_change`，一句话版本是——`kb_admin` 若能建 `super_admin`，
    第四枚角色闸就被绕开了，而绕开的形状不是报错，是多了一个谁也管不了的人。

    `password` 只有上界（`PASSWORD_MAX_CHARS`，与登录端点同一枚常量）而没有下界、也没有强度判据：
    口令策略整个归服务层那唯一一处入口
    （`core/password_policy.password_policy_issue`——长度那一档仍住在
    `core/credentials.password_length_issue` 并由入口**调用**，可猜性六档在它之后逐档问），
    在 `Body` 上再写一遍 `min_length=` 就是两份口令策略，
    而建不起来的口令与登不进来的口令是两种不同的坏法（`api/auth.py` 那格详述）。
    不合格的那一串因此在这里进得来、在 `create_user` 的第一次判据处 422，
    **早于任何一次 scrypt**——那不是省 CPU 的优化，是不让一个注定被拒的请求付 74ms。
    422 的话术**只说形状不说内容**（不出现提交的那一串），理由是本端点的错误 detail 会进日志。
    一处射程不对称在册：「口令等于租户标识」那一档本端点判不到（手上只有 `tenant_id`），
    只有引导侧 `services/roster/seed.py` 六档判满。

    `already` 那一支不校验口令，也不透露口令对不对（`users.py` 里那条注释是本端点
    唯一能被写歪成账号-口令预言机的地方）。命中已软删账号占用的名字 → 409，
    不是 `already`：那种情况下紧接着按 id 读会 404，同一发里既「已存在」又「不存在」是账面矛盾。
    """
    change = create_user(
        session,
        tenant_id=actor.tenant_id,
        operator_id=actor.actor_user_id,
        username=username,
        password=password,
        display_name=display_name,
        role=role,
        primary_dept_id=primary_dept_id,
    )
    return {"success": True, "data": _user_change_reads(change)}


@router.put("/v1/users/{user_id}")
def replace_user(
    actor: ActorDep,
    session: SessionDep,
    user_id: UserIdPath,
    display_name: Annotated[str | None, Body(max_length=_DISPLAY_NAME_MAX_CHARS)],
    role: Annotated[UserRole, Body()],
    status: Annotated[UserStatus, Body()],
    primary_dept_id: Annotated[int | None, Body()],
) -> dict[str, Any]:
    """全量替换一个人的档位四格。**碰不到用户名与口令**（`users.py` 口径六）。

    四个字段**全部必填、无默认**（口径二）。这一格的危险不是「漏一个字段」而是
    「给一个字段一个默认」：`status` 一旦可省略，一发只改显示名的请求就会把
    一个停用号静默激活，而它的同时后果是权限与凭据两族。

    `status` 写成 `left` / `disabled` 会**同批撤掉这个人的全部现役会话**，
    回执里的 `sessions_still_active` 是撤完之后的现量：`null` 表示这一发没做撤销
    （写完仍是 `active`），`0` 表示清干净了，**非 0 表示撤销窗口里又有人登进来了**
    ——它是那个窗口的结果读数，不是「竞态已被排除」的证据
    （台账步 B' 风险 R3 只写了判据、未量交错，同 `docs/progress/p7-round2.md`）。

    改自己的角色或把自己切到停权档 → 409。判据不是防误操作，是一条硬锁死通路：
    `require_role_admin` 只认 `super_admin`，唯一的 super_admin 自我降级后
    **整个租户再没有人能满足那道闸**，而恢复它需要直接写 MySQL（`users.py:_refuse_self_change`）。
    """
    change = update_user(
        session,
        tenant_id=actor.tenant_id,
        operator_id=actor.actor_user_id,
        user_id=user_id,
        display_name=display_name,
        role=role,
        status=status,
        primary_dept_id=primary_dept_id,
    )
    return {"success": True, "data": _user_change_reads(change)}


@router.get("/v1/users/{user_id}/departments")
def read_user_departments_endpoint(
    actor: ActorDep,
    session: SessionDep,
    user_id: UserIdPath,
) -> dict[str, Any]:
    """列出一个人的归属部门。存在的理由是**让 PUT 安全**，不是方便。

    `PUT .../departments` 是整批替换：看不见当前集合就调用它，等于把没显示出来的边删掉。
    计划原本只列了写端（`docs/progress/p7-round2.md` 步 C' 那一格），这枚读端是落代码时加的——
    「先读后写」是替换语义的前提条件，不是它的一个可选便利（判据在 `memberships.py` 口径二末段）。

    每行的 `is_primary` 是**渲染期从 `user.primary_dept_id` 现推**的显示字段，
    与 `department_membership.is_primary` 那一列无关（那列零读零写，`memberships.py` 口径一）。
    所以「清空归属却仍看得见那个部门的文档」这件事在本响应里是**可读出来的**：
    `primary_dept_id` 不在 `departments` 里，就是那条不对称（口径五）。
    """
    view = read_user_departments(
        session, tenant_id=actor.tenant_id, user_id=user_id
    )
    return {
        "success": True,
        "data": {
            "user_id": view.user_id,
            "primary_dept_id": view.primary_dept_id,
            "departments": [
                _membership_row(item, primary_dept_id=view.primary_dept_id)
                for item in view.items
            ],
        },
    }


@router.put("/v1/users/{user_id}/departments")
def replace_user_departments_endpoint(
    actor: ActorDep,
    session: SessionDep,
    user_id: UserIdPath,
    department_ids: Annotated[list[RequestId], Body(max_length=MEMBERSHIP_MAX)],
) -> dict[str, Any]:
    """整批替换这个人归属于的部门集合。空数组 = 清空。

    `department_ids` 的**元素**走 `api/fields.py:RequestId`（`strict=True`，挡 JSON 里的
    `true` 静默变成 `1`），顶层走 `Body`——这条「顶层标 Body、元素标 Field」的写法不是笔误，
    见 `api/fields.py` 模块末段。上界的**常量住在 `services/roster/memberships.py`**，
    这里 import（理由与口径三同一族），服务层那一发另有同形判据、计数口径一致，
    见 `memberships.py` 模块口径六（逐条 savepoint 让列表长度直接等于语句条数）。

    **不派任何 ACL 作业**，且「不派」是判定：主体集在查询期现算，本端点写的是它的输入。
    这条与 `services/acl/grants.py` 那侧「写完必须同事务排一条 `ACL_RECOMPUTE`」**相反**
    而两边都对，抄错方向的下场写在 `memberships.py` 口径三。

    一个后果必须让调用方看见：清空归属**不等于收权**。读侧把 `user.primary_dept_id`
    无条件并入种子集（`retrieval/principals.py:_seed_department_ids`），
    所以只要那一格还指着某个部门，这个人仍然看得到那个部门的文档。
    响应带回 `primary_dept_id` 就是为了让这格不对称在账面可见。
    """
    change = replace_user_departments(
        session,
        tenant_id=actor.tenant_id,
        operator_id=actor.actor_user_id,
        user_id=user_id,
        department_ids=department_ids,
    )
    return {"success": True, "data": _membership_change_reads(change)}


def _department_change_reads(change: DepartmentChange) -> dict[str, Any]:
    """`DepartmentChange` → 对外六格。取 `.value` 而不是 `asdict`，理由逐字见 `acl.py`。"""
    return {
        "result": change.result.value,
        "department_id": change.department_id,
        "parent_id": change.parent_id,
        "name": change.name,
        "level": change.level,
        "closure_rows": change.closure_rows,
    }


def _department_row(entry: DepartmentEntry) -> dict[str, Any]:
    return {
        "department_id": entry.department_id,
        "parent_id": entry.parent_id,
        "name": entry.name,
        "level": entry.level,
        "sort_order": entry.sort_order,
    }


def _user_row(entry: UserEntry) -> dict[str, Any]:
    """列表行。**没有** `email` / `phone_*` 四列：主档里有摘要与尾号，一律不外发。
    摘要虽是单向的，但它是一个**可用于跨系统关联**的稳定标识，尾号是 PII 的一小部分
    ——「库里没有看到就能用的东西」这条取向不覆盖「库外的关联」，所以这里按最小面交。
    """
    return {
        "user_id": entry.user_id,
        "username": entry.username,
        "display_name": entry.display_name,
        "role": entry.role,
        "status": entry.status,
        "primary_dept_id": entry.primary_dept_id,
    }


def _user_change_reads(change: UserChange) -> dict[str, Any]:
    return {
        "result": change.result.value,
        "user_id": change.user_id,
        "username": change.username,
        "display_name": change.display_name,
        "role": change.role,
        "status": change.status,
        "primary_dept_id": change.primary_dept_id,
        "sessions_still_active": change.sessions_still_active,
    }


def _membership_row(entry: UserDepartmentEntry, *, primary_dept_id: int | None) -> dict[str, Any]:
    """归属的一行。**`is_primary` 在这里现推，不来自边表**（`memberships.py` 口径一）。

    推导而不是把列读出来，是为了让「列零写者」这件事不必先被修好才能显示主部门；
    代价是两处的真值来源从此只有 `user.primary_dept_id` 一处——这正是想要的形状：
    列与人群档若各报一次，同一屏会出现两个答案。
    """
    return {
        "department_id": entry.department_id,
        "name": entry.name,
        "level": entry.level,
        "is_primary": entry.department_id == primary_dept_id,
    }


def _membership_change_reads(change: MembershipChange) -> dict[str, Any]:
    return {
        "result": change.result.value,
        "user_id": change.user_id,
        "department_ids": list(change.department_ids),
        "added": list(change.added),
        "removed": list(change.removed),
        "primary_dept_id": change.primary_dept_id,
    }


__all__ = [
    "UserIdPath",
    "create_a_department",
    "create_a_user",
    "read_departments",
    "read_user_departments_endpoint",
    "read_users",
    "replace_user",
    "replace_user_departments_endpoint",
    "router",
]
