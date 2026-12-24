r"""用户主档的写侧与读侧：建号、改档、按租户列人。

`user` 表此前的形状是「四处读、零写」（现量判据在 `.claude/rules/acl.md`），本模块是它的
第一个生产写者。写者一出现，三件原本只是假设的事变成责任：**谁能写**（角色闸）、
**写完还能不能进来**（停权与撤销）、**读侧看到的是不是真账**（脏枚举值的回显方向）。

**九条**只在本模块成立的口径。前三条讲形状，四、五讲那对必须同批写的列，六、七讲今天没做的,
**八讲这条通路上最后一格不能交出去的权力**（2026-12-17 步 D' 接住交付前复核移交的那一格），
**九讲同一张表上第三种读的取向**（2026-12-17 步 A-4 为管理端入口的条件渲染加的）。

「八条」那个枚数写于 C' 交付态，D' 兑现第八格时只把八那半补进句子、没改前面的总数，
所以本句是**修那笔漏改**而不是用今天的数覆掉昨天的读数；第九格另有落点，判据两条（**字符类写法**
是为了让判据不数到自己——把模式逐字写进本文件就会被同一条 grep 抓到，本仓那一族已量过四发）：
`grep -c 'cast(User[.]role' src/kb/services/roster/users.py` 现量 **5**（A-4 之前 4），
`grep -rn 'def read_actor_[f]acts' src/kb/ | wc -l` 现量 **1**。

**一、`role` 是唯一一处需要第二枚闸的字段。** `require_roster_admin` 管「能不能改名册」，
`require_role_admin` 管「能不能设别人的角色」，放行集窄一档（只有 `super_admin`，
理由写在 `services/acl/guards.py:_SUPER_ONLY_ROLES`）。**建号也算设定角色**：
`kb_admin` 若能建一个 `super_admin`，第四枚闸就被绕开了——绕开的形状不是报错，
是「多了一个谁也管不了的人」。判据是 `role != member` 而不是「请求里出现了 role 这一格」：
PUT 全量之下每一格都出现（口径二），按出现说话等于每一发都过闸，`kb_admin` 就连建普通号都做不了。

**二、改档是 PUT（全量替换）而不是 PATCH。** 本仓所有端点都用内联 `Body(...)` 参数、
不建 pydantic 请求模型（`api/auth.py` 的口径），而「客户端有没有提交这一格」只有请求模型
才拿得到。用 `None` 兼表「不改」与「显式清空」的话，`primary_dept_id` 就永远清不掉——
那是把一个能力做进了一个表达不出它的形状里。全量替换的代价点名：客户端要先读后写
（`GET /v1/users` 拿现值），而换回来的是「重放同一发必然 `unchanged`」这条幂等，
以及 `left_at` 那一族漂移状态会被下一次 PUT 顺手修掉（口径四末段）。

**三、`username` 收字符集，且**入库前统一小写**。允许的集合是
`[a-z0-9._@-]`、首字符必须字母或数字。三条理由叠在这里：
- **让三套 `lower()` 在合法输入上重合**：判等要过 Python 的 `str.lower()`、SQLite 的
  `lower()`（只处理 ASCII）与 MySQL 的 `LOWER()`（utf8mb4 全量）。土耳其语字母的 `İ`
  在三套下给出两种结果，而这里是**登录标识**——「大小写折叠算出两个账号」在认证层
  不是显示 bug，是「谁能登进谁」。部门名那一侧答案相反（不收字符集），
  判据与差异写在 `departments.py` 口径三。
- 入库小写让 `uq_user_tenant_username` 在**两个引擎上都是精确匹配**：真库靠 collation 折叠，
  SQLite 靠我们写进去的形状，于是「替身级绿、上线撞 1062」那一族结构上不存在。
- 登录名要能被敲进任何终端与日志，不该出现需要转义的字节。
  代价点名：**登录侧不重新校字符集**（`services/auth/login.py` 不 import 这里的判据）——
  一条 SQL 写进去的非 ASCII 用户名照旧登得进来。反过来做会把「我们收不了这个字符」
  说成「这个人不存在的」，那是拒绝服务。日后若要收紧，形状是**写侧拒 + 读侧告警**，不是读侧拒。

**四、`status` 与 `left_at` 是一对，写法由「读侧认四条痕迹」倒推。**
读侧 `retrieval/principals.py` 与 `services/auth/login.py` 都判
`left_at IS NOT NULL` **独立于** `status`。所以「`status=active` 但 `left_at` 非空」这一行
**永远登不进来而界面显示在职**，且两处都不报错。三档的形状：
`active` ⇒ 清 `left_at`；`left` ⇒ 写 `left_at`（已有值**不覆写**，离职时刻只有一次是真的）；
`disabled` ⇒ **不碰** `left_at`（停用可逆，与「离职给出时刻」是两件事，
见 `db/models/enums.py:UserStatus`）。
PUT 全量替换因此自带一个修数据的效果：把漂了的行改回 `active` 会顺手把 `left_at` 清空。

**五、写完落在停权档 ⇒ 同批撤掉这个人的全部现役会话。** 这是 2026-12-16 用户裁定
「拒登 + 撤销现役会话」后半句的**唯一**落点：`services/auth/login.py` 模块头第四条写了
「登录期撤销在时间上就是错的，要撤的那一刻是管理员改档的那一刻，而那一发是正常提交的 200」。
判据只看**写完的状态**，不看前态——`unchanged` 也撤。理由是库里今天可能留着
「停权者的一张现役票」（B' 之前写下的停权行没有撤销通路），而管理员重放 PUT 是无害的清理机会。
代价点名：`unchanged` 那一支可能返回 `sessions_still_active=0`，读起来像「什么都没做但撤了票」，
那是**真的做了一件事**，不是账面噪声（所以它进响应而不是进日志）。

**六、口令只在建号时写。** `update_user` 的签名里**没有** `password`——它不是遗漏而是射程：
改口令要回答「旧口令谁验」「管理员能不能替别人设一个」两件事，属独立一格（在册）。
所以 PUT 全量替换不含凭据那一格，读代码的人不要把它读成「PUT 会清掉口令」。
建号侧的口令判据走 `core/password_policy.password_policy_issue`，**调用方全仓只有两处**
（本模块与 `services/roster/seed.py`，由 `tests/test_core_password_policy.py` 按调用式钉住）：
CLI（步 D'）与端点各写一份的下场是「界面上建不出的口令，CLI 建得出」，
症状要等那个人登录那天才出现。长度那一半仍住在 `core/credentials.password_length_issue`
（CLAUDE.md 硬规矩 19），由策略入口调用而不在这里重写；本模块只传 `login_name`，
手上没有租户标识，所以「口令等于租户 slug」那一档在建号通路上判不到（射程，登记在册）。

**七、本包今天一行审计都不写。** `audit_log.target_type` 冻结成 `"session"`
（`services/auth/audit.py`），而 `user` / `department` 两表**没有** `created_by` 列——
补「谁建了这个号」要一枚迁移。登记在 `docs/progress/p7-round2.md` 的步 C' 与
CLAUDE.md 的「仍在后面」。
**2026-12-16 交付前复核否证了本条原本的后半句**：它写「留痕只有结构化日志与 `updated_at`」，
而 `grep -rn logger src/kb/services/roster/` 现量 **0**——本包连结构化日志都不打。
实况只有 `updated_at` 一列，且 `changed=False` 那一支连它都不动（不发写语句）。
所以「谁改了这名册」今天在库里与日志里**都查不到**，比原句描述的还薄一层；
补它的通路是放开 `audit_log.target_type` 再加一枚迁移，属步 D' 之后另裁。

**八、最后一枚现役 `super_admin` 不可被停权。** 停完之后**整个租户再没人能过
`require_role_admin`**——`update_user` 里那句「改别人的角色要 super」与
`create_user` 里那句「建高于默认档的角色要 super」同时失去可满足的申请者，
而恢复手段是直接写 MySQL（2026-12-16 交付前复核把这一格从「`kb_admin` 的越权」重定性为
「不可逆的自锁」，台账 8.3）。可达的那一发**不碰角色闸**：PUT 把 `role` 原样交回
`super_admin`、只把 `status` 落到停权档，`checked_role.value != current.role` 为假，
第二枚闸根本不出场。所以修法不是扩角色闸（`kb_admin` 交 `role=member` 就把扩法绕过去了），
而是**数现役**：判据是「写完之后还剩几个能登进来的 super」，读的是库而不是请求。

三条与相邻格子的区别要点名：

- **数的是现役而不是在册**。第二枚 super 若已停权、状态是脏值、或带墓碑，都**不算数**——
  取向与 `services/auth/login.py:_stop_reason`、`retrieval/principals.py:_load_user`
  同侧（认不出的 status 停权，越权比查不到贵）。写成「在册且未软删」的数法在这一格通不过。
- **与自改那一支是两枚 reason，不许互相顶替**（规矩 10）。`self_change_refused` 说的是
  「你不能动自己」，`last_super_admin_refused` 说的是「动了就没人能动」——前者换个操作者就成，
  后者换谁都不成，界面要按 reason 分别显示。次序排在 `_refuse_self_change` **之后**，
  否则唯一一枚 super 停自己会拿到后面那句，而那句对他不准确。
- **它是本包第二处锁定读，且理由与第一处同源**（规矩 15）。不取锁的那一发读的是
  「我这一秒看见还有两个」，而两个并发 PUT 各自看见两个于是都放行，写完就剩零个。
  锁序钉成「范围 → 主键」（计数读排在 `resolve_user` 之前）：反过来两发并发 PUT 各持
  一枚 PK 再抢同一个范围会成环。代价点名：计数读沿 `uq_user_tenant_username` 前缀扫该租户
  全部用户行并取 next-key 锁，于是**并发停权在名册里串行**——低 QPS 面，接受。
  **这一族的形状只在真 MySQL 上可测**：SQLite 把 `FOR UPDATE` 整段丢掉，
  替身级只能按源码守（`tests/test_roster_users.py` 的点名闸），锁行为与撞不撞 1213
  属 `tests/test_bootstrap_mysql.py` 的读数。

**九、同一张表上有三处角色读，取向互相相反。** `read_actor_facts` 是第三处，为 P8 管理端入口的
条件渲染而落（`GET /v1/whoami` 此前只回计数，界面拿不到「我是什么角色」，只能盲画入口）。
三处的区别不是「读哪几列」而是**读错的时候怎么办**：

- `guards._require_role` 是**判定**读：认不出的角色值走 403 `unrecognized_role`——宁可不给进。
- `resolve_user` 是**改别人账面**的读：取 `FOR UPDATE`，行不在走 404，脏值原样带回给 diff 判据。
- 本模块新落的这一处是**回显**读：不取锁、脏值原样交出、行不在回 `None`。逐条理由与三条代价
  写在函数头，共同点是它**不参与任何权限判定**。

承重的句子是那句反面：**界面按 `role` 隐藏入口不是安全**。条件渲染省掉的是「点了才发现被拒」，
真闸始终在服务端；把隐藏当成防线，等于让一个只读端点的形状决定权限。

时钟、提交与窄读沿用本仓纪律：只 flush 不 commit（规矩 5，提交点是 `get_session` teardown）；
枚举列一律 `cast(..., String())` 逐列取（规矩 11）；写完回读再判定，不读 `rowcount`（规矩 12）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import String, cast, func, select, update
from sqlalchemy.exc import IntegrityError

from kb.core.credentials import hash_password
from kb.core.errors import ConflictError, NotFoundError, ValidationError
from kb.core.password_policy import password_policy_issue
from kb.db.models import User
from kb.db.models.auth import REVOKE_DEPARTED, REVOKE_DISABLED
from kb.db.models.common import BIGINT_SIGNED_MAX, utc_now
from kb.db.models.enums import UserRole, UserStatus
from kb.db.models.identity import DISPLAY_NAME_MAX_LENGTH, USERNAME_MAX_LENGTH
from kb.services.auth.sessions import revoke_all_active_for_user
from kb.workers.checks import require_positive_id

from ..acl.guards import positive_id, require_role_admin, require_roster_admin
from .departments import require_live_departments

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

#: 建号的默认角色。**写死在函数签名里而不是让客户端「不传就是 member」**：
#: PUT/PATCH 之外，这一档还是口径一那条「非 member 才过角色闸」的基准线——
#: 基准线若可配，绕开角色闸就变成「把默认档改成一档需要权限的」。
_DEFAULT_ROLE = UserRole.MEMBER

#: 停权那一族（写完之后这个人还进不进得来）。判据与 `services/auth/login.py:_STOPPED_STATUSES`
#: 与 `retrieval/principals.py:_STOP_GRANTING_STATUSES` **同集而第三份写法**——
#: 三处各自是各自层的唯一真值，合并成一份共享常量会把 ACL/认证判据搬进名册层（规矩 2）。
#: 名字不叫 `_STOPPED_STATUSES` 是为了让 grep 到那两处的下人**不会以为这是同一份**。
_STOPPING_STATUSES = (UserStatus.LEFT, UserStatus.DISABLED)

#: 停权档 → 撤销原因。表里只有 `logout` / `departed` / `disabled` 三个值（`db/models/auth.py`
#: 钉列宽），这一份映射是**唯一的选档地点**：写歪一档的症状是合规回看时
#: 「因离职被撤」与「被停用」长成同一种，而那正是规矩 10 说的「码之间不许互相顶替」。
_REVOKE_REASON_BY_STATUS: dict[UserStatus, str] = {
    UserStatus.LEFT: REVOKE_DEPARTED,
    UserStatus.DISABLED: REVOKE_DISABLED,
}

#: `username` 的合法形状，见口径三。首字符排除 `._@-` 是为了让「登录名」不至于
#: 长成一条相对路径或一个 flag——那两类东西在日志与 shell 里有自己的含义。
#: 这里比对的是**已经 lower() 过**的串，所以集合里没有大写字母是判定的一部分而不是巧合。
_USERNAME_PATTERN = re.compile(r"\A[a-z0-9][a-z0-9._@-]*\Z")


class UserResult(StrEnum):
    """一次写操作的**前态**。四值都是 200。

    `already` 说的是「这个用户名已经在账上」，`unchanged` 说的是「这次 PUT 与账上一字不差」。
    两者都不是错误，也不合并成一枚：建号重放与改档重放对**客户端**是两个动作
    （前者意味着「别建第二遍」，后者意味着「你提交的就是现状」），
    合成一枚就看不出该不该继续往下走（比如接着挂成员关系）。
    """

    CREATED = "created"
    ALREADY = "already"
    UPDATED = "updated"
    UNCHANGED = "unchanged"


@dataclass(frozen=True, slots=True)
class UserRow:
    """`resolve_user` 的读数：名册写侧需要看到的 `user` 列，逐列取、不加载实体。

    **不 `select(User)`**（规矩 11）：`role` 与 `status` 两列都是 `enum_column`，整实体加载
    在 SQLite 上会于行加载期抛裸 `LookupError`（→ 用户侧 500），在真 MySQL 上静默折成空串。
    而「修一行脏角色」的通路恰恰是本模块的 PUT——加载不了实体就修不了数据，
    窄读在这里不是风格而是**可达性**。

    `role` / `status` 是**库里的原样串**，可能不在枚举成员内。两处的读者方向不同：
    比较用（口径一、口径五）认不出就按最严的一档算；回显用（`UserChange`）原样吐出去，
    与 `list_grants` 那句「原样回显而非重新拼串」同向。
    """

    user_id: int
    username: str
    display_name: str | None
    role: str
    status: str
    left_at: datetime | None
    primary_dept_id: int | None


@dataclass(frozen=True, slots=True)
class UserChange:
    """写操作的回执。字段全部是**回读出来的库里现值**，不是请求回显。

    这个区分是承重的：口径三把 `username` 归一化成小写，回显请求值会让调用方以为
    账面上躺着 `Alice`；口径四让 `left_at` 由 `status` 推导，不回读就只能自己再算一遍
    （两份推导迟早分叉）。规矩 12 的「回读再判定」在这一层的形状就是这个字段表。

    `sessions_still_active`：`None` = 这一发没有做撤销（写完仍是 `active`）；
    `0` = 撤干净了；**非 0 = 撤销窗口里又有人登进来了**（B' 风险 R3 那一格今天只写了判据
    未量交错，本字段是那个窗口的**结果**读数，不是交错已被排除的证据）。
    """

    result: UserResult
    user_id: int
    username: str
    display_name: str | None
    role: str
    status: str
    primary_dept_id: int | None
    sessions_still_active: int | None


@dataclass(frozen=True, slots=True)
class UserEntry:
    """列表里的一行。六格全是 `user` 表自己的列。

    不带成员关系明细，也不带「他能看到几篇文档」：列表交坐标，详情交形状
    （与 `DepartmentEntry` 不给祖先名同一条取舍）。主体展开是 `services/retrieval` 的活，
    放进列表等于让一次翻页付若干次闭包查询。
    """

    user_id: int
    username: str
    display_name: str | None
    role: str
    status: str
    primary_dept_id: int | None


@dataclass(frozen=True, slots=True)
class UserPage:
    """一页用户。游标形状与 `DepartmentPage` 同向（ASC + `after_id`），理由也同一条。"""

    items: tuple[UserEntry, ...]
    has_more: bool
    next_after_id: int | None


@dataclass(frozen=True, slots=True)
class ActorFacts:
    """调用者自己的两格展示事实（`role` / `display_name`），口径九的载体。

    只有两格，且**不含 `status`**：`api/identity.py` 在接缝处就把停权档判掉了（403），
    能拿到这枚对象的调用者必然处于「能进得来」的状态集合里，再吐一格 `status` 是给界面
    一个与接缝重复的判据来源。日后若接缝改档（允许停权者进来看自己的账面），这一格要一起加，
    而不是让界面去猜。
    """

    role: str
    display_name: str | None


def create_user(
    session: Session,
    *,
    tenant_id: int,
    operator_id: int,
    username: str,
    password: str,
    display_name: str | None = None,
    role: UserRole | str = _DEFAULT_ROLE,
    primary_dept_id: int | None = None,
) -> UserChange:
    """建一个带口令的账号。用户名已在账上则回 `already`，零写入、**不比口令**。

    守卫次序：**角色闸 → 形状 → 角色第二闸 → 部门坐标 → 重放判定 → 才写**。
    前两步在任何存在性判定之前，是为了不可枚举（`require_roster_admin` 的 docstring 同形）；
    「不比口令」写在下面 `already` 那一支的注释里，它是这一枚端点唯一能被写歪成
    账号-口令预言机的地方。

    `primary_dept_id` 建号时就收，是为了让「建一个人」在名册里是**一发**而不是三发
    （建号 / 建成员关系 / 改主部门）。它与 `department_membership` 的初值由调用方随后
    经 `memberships.replace_user_departments` 补齐——本函数**不建成员关系行**：
    主部门是「这个人主要算哪一份」，成员关系是「他还在哪些部门」，两件事各有写入口
    （口径写在 `memberships.py` 模块头），合成一发会让「只改主部门」变成「重放整个集合」。
    """
    require_roster_admin(session, tenant_id=tenant_id, user_id=operator_id)
    login_name = checked_username(username)
    issue = password_policy_issue(password, login_name=login_name)
    if issue is not None:
        raise ValidationError(issue)
    checked_role = _checked_role(role)
    checked_display = checked_display_name(display_name)
    _gate_role_change(session, tenant_id=tenant_id, operator_id=operator_id, wanted=checked_role)

    if primary_dept_id is not None:
        positive_id(primary_dept_id, name="primary_dept_id")
        require_live_departments(
            session,
            tenant_id=tenant_id,
            department_ids=(primary_dept_id,),
            field_name="primary_dept_id",
        )

    replayed = _find_username(session, tenant_id=tenant_id, username=login_name)
    if replayed is not None:
        # **不校验口令**：比了就是一枚「用户名 + 口令对不对」的探针，而它绕开
        # `services/auth/login.py` 的全部设计（同句、每支恰好一次 scrypt、停权排在口令之后）。
        # 这一支照样付 0 次 scrypt 也是安全的：它不出「对不对」，只出「这个用户名在不在」——
        # 而这个问题对已经过完角色闸的人本来就可答（`GET /v1/users`）。
        return _change(UserResult.ALREADY, replayed, sessions_still_active=None)

    return _insert_user(
        session,
        tenant_id=tenant_id,
        username=login_name,
        password=password,
        display_name=checked_display,
        role=checked_role,
        primary_dept_id=primary_dept_id,
    )


def update_user(
    session: Session,
    *,
    tenant_id: int,
    operator_id: int,
    user_id: int,
    display_name: str | None,
    role: UserRole | str,
    status: UserStatus | str,
    primary_dept_id: int | None,
) -> UserChange:
    """全量替换一个人的档位四格（口径二）。一字未改则回 `unchanged`。

    **碰不到 `username` 与 `password_hash`**：改名会让历史审计指向错的人，
    而口令那一格按口径六属独立一格。想改这两样今天只有直接写库——那是判定，不是缺口，
    所以响应字段表里也不出现它们（见 `docs/api.md` 的那一节）。

    **不许改自己的 `role` / `status`**（409，见 `_refuse_self_change`）。
    改别人的 `primary_dept_id` 与 `display_name` 不受这一条限制。

    **也不许停掉最后一枚现役 `super_admin`**（409 `last_super_admin_refused`，口径八）。
    两条拒各挡一种自锁：前者是「自己动手把自己关在门外」，后者是「把你手上唯一一把钥匙折断」,
    所以两枚 reason 分开，且自改那一支先判（对唯一一枚 super 来说「停自己」这句话更准确）。
    """
    require_roster_admin(session, tenant_id=tenant_id, user_id=operator_id)
    checked_role = _checked_role(role)
    checked_status = _checked_status(status)
    checked_display = checked_display_name(display_name)

    # 只有停权那一族才数人（口径八）：改名与回 `active` 都不减「谁能进得来」，
    # 让每一发 PUT 都付一条范围锁等于把判据的成本摊到最常被调的那一侧。
    # 排在 `resolve_user` **之前**是锁序（范围 → 主键），不是偏好——反过来两发并发 PUT
    # 各持一枚 PK 再抢同一个范围会成环（代价与实测归属点名在口径八末条）。
    live_supers: frozenset[int] = frozenset()
    if checked_status in _STOPPING_STATUSES:
        live_supers = _live_super_admin_ids(session, tenant_id=tenant_id)

    current = resolve_user(session, tenant_id=tenant_id, user_id=user_id)

    _refuse_self_change(
        operator_id=operator_id,
        user_id=current.user_id,
        role_changed=checked_role.value != current.role,
        status_stops=checked_status in _STOPPING_STATUSES,
        current_status=current.status,
    )
    if checked_status in _STOPPING_STATUSES and live_supers == {current.user_id}:
        # 前半句**今天是冗余的**（`live_supers` 在非停权的那一发就是空集，摘掉前半句全绿——
        # 变异 M-8 现量），留着它是因为冗余的一侧写着「没数所以不拒」这种跨语句的隐含关系:
        # 一旦有人为了省一条范围锁把计数改成无条件跑（看起来只是「多读一次」），
        # 一枚 `status=active` 的自我 PUT 就会撞上这一支，把「重放一次不改任何东西的 PUT」
        # 判成 409——那是变异 M-5 第一版量到的形状（红在
        # `test_a_self_put_that_changes_nothing_is_not_a_lockout`，不是红在计数那一发）。
        # 判据是「集合恰好等于目标自己」而不是「目标在册且数不出别人」：前者一次读完就落定，
        # 后者要再问一遍「别人算不算」。两枚 reason 不互相顶用的理由在口径八第二条。
        raise ConflictError(
            "这是本租户最后一个能登进来的超级管理员，停用后没有人能再改名册或提权",
            detail={
                "reason": "last_super_admin_refused",
                "user_id": current.user_id,
                "wanted_status": checked_status.value,
            },
        )
    if checked_role.value != current.role:
        # 脏 `role` 在这一支是 fail-closed 的：库里读出的串认不出时，它与任何合法值都「不等」，
        # 于是必须走角色闸。反过来按「认不出就算没改」处理，等于让一行脏数据把设角色的闸绕开。
        require_role_admin(session, tenant_id=tenant_id, user_id=operator_id)

    if primary_dept_id is not None:
        positive_id(primary_dept_id, name="primary_dept_id")
        require_live_departments(
            session,
            tenant_id=tenant_id,
            department_ids=(primary_dept_id,),
            field_name="primary_dept_id",
        )

    left_at = _next_left_at(
        checked_status=checked_status, stored_left_at=current.left_at
    )
    changed = (
        checked_display != current.display_name
        or checked_role.value != current.role
        or checked_status.value != current.status
        or primary_dept_id != current.primary_dept_id
        or left_at != current.left_at
    )

    if changed:
        session.execute(
            update(User)
            # 谓词两条：`tenant_id` 是隔离键（规矩 14），`id` 是刚锁定读过的那一行。
            # 不用 `session.get(User, …)` 改实体：那要走整实体加载（口径一的窄读理由）。
            .where(User.tenant_id == tenant_id, User.id == current.user_id)
            .values(
                role=checked_role.value,
                status=checked_status.value,
                display_name=checked_display,
                primary_dept_id=primary_dept_id,
                left_at=left_at,
            )
        )
        session.flush()

    # 撤销在写之后跑，且**不看 `changed`**（口径五）。
    still_active: int | None = None
    if checked_status in _STOPPING_STATUSES:
        still_active = revoke_all_active_for_user(
            session,
            tenant_id=tenant_id,
            user_id=current.user_id,
            reason=_REVOKE_REASON_BY_STATUS[checked_status],
        )

    # 回读而不是回显：`changed is False` 时库里那一行就是现值，`changed is True` 时
    # `updated_at` 之类的推导也只在库里。规矩 12 的「不信 rowcount」在这里的形状是
    # 「连『改了几格』都不从内存推」。
    after = resolve_user(session, tenant_id=tenant_id, user_id=user_id)
    return _change(
        UserResult.UPDATED if changed else UserResult.UNCHANGED,
        after,
        sessions_still_active=still_active,
    )


def list_users(
    session: Session, *, tenant_id: int, page_size: int, after_id: int | None = None
) -> UserPage:
    """按租户列出现役账号（`deleted_at IS NULL`），id 升序 + 整数游标。

    **读端不设角色闸**，与 `departments.list_departments` 同一条裁决（读端可见性 = 租户边界）。
    但这一句比部门树那一侧更值得停下来看：用户列表交出的不是「组织长什么样」而是
    「公司里有谁、叫什么、什么角色」——那是 PII 与角色分布两份情报。今天的口径把它算作
    **登录用户可见**（界面上的选人框本来就要列人），代价点名写进 `.claude/rules/acl.md`，
    日后收紧时改的是这一句加 `docs/api.md`，不是端点里偷偷加一行闸。

    **脏枚举值原样回显，不像 `list_grants` 那样整列 409**。两处的读者动作不同：
    脏授权的处理是「撤掉那条」而 DELETE 不读 `principal_type`；脏账号的处理是「PUT 覆盖掉它」,
    而 PUT 的坐标只能从这份列表拿。列表在这里炸掉，管理员就再也够不着那一行——
    「报错挡住修数据的路」是比「脏值出到响应里」更坏的那一侧。

    `tenant_id` 坏形状走裸 `ValueError`、`page_size` / `after_id` 的判据与
    `departments.list_departments` 逐字同形（那两个函数的理由写在那一处的 docstring）。
    """
    tenant = require_positive_id("tenant_id", tenant_id)
    if isinstance(page_size, bool) or not isinstance(page_size, int) or page_size < 1:
        raise ValueError(f"page_size 必须是正整数（收到 {page_size!r}）")

    conditions = [User.tenant_id == tenant, User.deleted_at.is_(None)]
    if after_id is not None:
        if isinstance(after_id, bool) or not isinstance(after_id, int):
            raise ValueError(f"after_id 是整数游标（收到 {after_id!r}）")
        # 夹的是游标本身，不是只在列上再加一条上界——与 `list_departments` 逐字同形、同一条理由：
        # 越界的整数在绑定参数期就炸（SQLite `OverflowError` ⇒ 用户侧 500）。
        cursor = min(max(after_id, 0), BIGINT_SIGNED_MAX)
        conditions.append(User.id > cursor)
        conditions.append(User.id <= BIGINT_SIGNED_MAX)

    rows = session.execute(
        select(
            User.id,
            User.username,
            User.display_name,
            cast(User.role, String()).label("role"),
            cast(User.status, String()).label("status"),
            User.primary_dept_id,
        )
        .where(*conditions)
        .order_by(User.id.asc())
        .limit(page_size + 1)
    ).all()

    has_more = len(rows) > page_size
    items = tuple(
        UserEntry(
            user_id=int(row.id),
            username=str(row.username),
            display_name=None if row.display_name is None else str(row.display_name),
            role=str(row.role),
            status=str(row.status),
            primary_dept_id=None if row.primary_dept_id is None else int(row.primary_dept_id),
        )
        for row in rows[:page_size]
    )
    return UserPage(
        items=items,
        has_more=has_more,
        next_after_id=None if not items else items[-1].user_id,
    )


def resolve_user(session: Session, *, tenant_id: int, user_id: int) -> UserRow:
    """路径坐标 → 那一行；不存在 / 跨租户 / 已软删**同句 404**。

    三件事合成一句，与 `api/identity.py` 把「查无此人 / 跨租户 / 已软删」合成同一句 403
    是同一条不可枚举判据；不同的是码，因为这里的读者在改**别人的**账面，
    「这个人不在本租户」对他是「你指的坐标不对」而不是「你不该在这儿」（定案 5 的分界）。

    **取 `FOR UPDATE`**，而 `list_users` 不取。三个写入口全都要「读前态 → 判 diff → 写」，
    没有锚点时下一个人会顺手把 diff 判成「两次 GET 的差」——那在两个管理员并发改同一个人时
    会写出「后写的静默盖掉前写的角色格」。今天这一发锁住的是整行，代价是并发 PUT 串行
    （名册是低 QPS 面，接受）。规矩 15 的另一半仍然成立：锁挡得住「别人同时改」，
    挡不住「别人已经改完」，所以 `update_user` 末尾还是回读。

    软删行按「不存在」处理是**判定**：本步没有删除通路（`user.deleted_at` 零写者），
    今天可达的只有历史行与手工写库那两类，而对着一个墓碑做 PUT 会写出一个
    「账面存在、四处读不到」的人。日后真做软删，要一并回答「墓碑能不能被复活」——那是另一格。
    """
    positive_id(user_id, name="user_id")
    row = session.execute(
        select(
            User.id,
            User.username,
            User.display_name,
            cast(User.role, String()).label("role"),
            cast(User.status, String()).label("status"),
            User.left_at,
            User.primary_dept_id,
        )
        .where(
            User.tenant_id == tenant_id,
            User.id == user_id,
            User.deleted_at.is_(None),
        )
        .with_for_update()
    ).one_or_none()
    if row is None:
        raise NotFoundError(
            "用户不存在",
            detail={"tenant_id": tenant_id, "user_id": user_id},
        )
    return UserRow(
        user_id=int(row.id),
        username=str(row.username),
        display_name=None if row.display_name is None else str(row.display_name),
        role=str(row.role),
        status=str(row.status),
        left_at=row.left_at,
        primary_dept_id=None if row.primary_dept_id is None else int(row.primary_dept_id),
    )


def read_actor_facts(
    session: Session, *, tenant_id: int, user_id: int
) -> ActorFacts | None:
    """读**调用者自己**的两格展示事实；行不在回 `None`，不抛。

    口径九：这一发与上面两处角色读各管一件事，别互相顶替。
    `guards._require_role` 是**判定**读（脏值 fail-closed 换 403，越权读要拦住人）；
    `resolve_user` 是**管理员改别人账面**的读（取 `FOR UPDATE`，行不在换 404）；
    这一发是**回显**读，三条分别与前两者相反：

    一、**不取锁**。读者是 `GET /v1/whoami`，一个界面每次进页、每次轮询都会打它。
        锁住调用者自己那一行会把界面轮询排在管理员 PUT 之后，而这里没有任何
        「读前态 → 判 diff → 写」需要保护——回显错了下一次刷新就对，
        让全站最热的只读端点去排队是不成比例的代价。
    二、**脏值原样交出**，不翻 403 也不翻 500。规矩 11 说的是「不许整实体读」，
        这一发已经只取两列并 `cast(..., String())`；取到的脏值是什么就回什么，
        因为它不参与任何权限判定，把它翻译成错误反而制造第三种坏法
        （`rules/acl.md` 那条「判定读与回显读分码」的同一族）。
        界面按 `role` 做条件渲染**不是安全**——真正的闸在 `guards`，在服务端。
    三、**行不在回 `None`** 而不是抛。`api/identity.py` 已经在接缝处把「查无此人 /
        跨租户 / 已软删」判成 403，走到这里的调用者在册与否只有「刚被并发停权或软删」
        一种成因；whoami 的既有形状是「无主体串也照样回话」，为这一格把它变成 500
        或 404 会让一个只读回显端点长出新的错误码，而那要动 `docs/api.md` 的可达码表。
        谓词里因此**没有** `deleted_at.is_(None)`——那不是漏写：「谁可被认」只住在
        `api/identity.py` 一处（规矩 2 的分界），在这儿再抄一遍就是第二个真值源，
        于是接缝改档那天会有两处要同时想起，而漏掉的那处不报错。
    """
    row = session.execute(
        select(
            User.display_name,
            cast(User.role, String()).label("role"),
        )
        .where(User.tenant_id == tenant_id, User.id == user_id)
    ).one_or_none()
    if row is None:
        return None
    return ActorFacts(
        role=str(row.role),
        display_name=None if row.display_name is None else str(row.display_name),
    )


def _live_super_admin_ids(session: Session, *, tenant_id: int) -> frozenset[int]:
    """本租户**现役**的 `super_admin` id 集合，取范围锁（口径八）。

    三条与 `resolve_user` 那处锁定读不同的判定，逐条都是这发语句可能被顺手写歪的地方：

    一、**两列都套 `cast(..., String())` 且都走正向相等**（规矩 11）。脏值在两方言上是两种坏法
        （SQLite 抛裸 `LookupError`、真 MySQL 静默折成空串），不 `cast` 的那一侧在 SQLite 上
        连数都数不完。正向相等而不是 `NOT IN _STOPPING_STATUSES`：后者会把一行脏 `status`
        算成「还有一个能登的超管」，而那恰恰是这发要拒绝的前提——判错的代价不是报错而是放行,
        且放行的正是不可逆的那一发。取向与 `login.py:_stop_reason` 同侧。
    二、**带 `FOR UPDATE`**。不锁的读法在两个并发 PUT 上各自数到 2 于是都放行，写完剩 0。
        锁序是「范围 → 主键」，所以调用点排在 `resolve_user` **之前**（次序由
        `tests/test_roster_users.py` 按源码钉）。沿 `uq_user_tenant_username` 的 `tenant_id`
        前缀扫该租户全部用户行：`role` 上没有索引，这不是可调优的疏忽而是这一格的真实代价,
        点名在口径八。
    三、**带 `deleted_at IS NULL`**。这一格与谓词里那条同名过滤在 `resolve_user` 的说法一致：
        一个墓碑不该算「还有人能登」。**诚实标注射程**：`user.deleted_at` 今天零写者
        （本包没有删除通路），所以生产通路构造不出那一行——用例只能裸 SQL 种
        （`tests/test_roster_users.py` 的 `test_a_tombstoned_super_does_not_count_as_a_live_one`）,
        它钉的是「判据的形状」，不是「今天可达的状态」。

    返回集合而不是计数：调用方要判的是「是不是恰好只剩目标自己」，那需要知道**是谁**;
    只回一个 `int` 的话，`live_supers == 1` 与 `live_supers == {operator_id}` 两种写法
    在计数上同形，而其中一种在操作者就是那枚超管时判错。
    """
    rows = session.execute(
        select(User.id)
        .where(
            User.tenant_id == tenant_id,
            cast(User.role, String()) == UserRole.SUPER_ADMIN.value,
            cast(User.status, String()) == UserStatus.ACTIVE.value,
            User.deleted_at.is_(None),
        )
        .with_for_update()
    ).all()
    return frozenset(int(row.id) for row in rows)


def checked_username(username: str) -> str:
    """登录标识的形状闸：strip → 小写 → 字符集 → 列宽。不合格一律 422。

    **strip 与 lower 都在这里做**，且入库的就是处理后的串（口径三）。判据顺序：先 strip
    再比长度——否则 64 字符加一个尾随空格会被判成「超长」，而真实原因是那个看不见的空格。
    不在 `api/roster.py` 用 pydantic 的 pattern 顶掉这一层：服务层还有 CLI 与运维脚本
    两个绕过 pydantic 的调用方（`processes/bootstrap.py`，2026-12-17 步 D' 已落），
    闸必须在它们共同的下游。
    名字没有下划线是 2026-12-17 步 D' 起的：`services/roster/seed.py` 是它的第二个模块级消费者，
    而跨模块 import 下划线名在本仓无先例（`memberships.py` 取的全是公有名）。
    """
    if not isinstance(username, str):
        raise ValidationError(f"username 应为字符串，收到 {type(username).__name__}")
    token = username.strip().lower()
    if not token:
        raise ValidationError("登录名不能为空白")
    if len(token) > USERNAME_MAX_LENGTH:
        raise ValidationError(
            f"登录名不得超过 {USERNAME_MAX_LENGTH} 字符，收到 {len(token)}"
        )
    if not _USERNAME_PATTERN.match(token):
        raise ValidationError(
            "登录名只能用字母、数字与 . _ @ -，且首字符须为字母或数字"
        )
    return token


def checked_display_name(display_name: str | None) -> str | None:
    """显示名：strip 后空串归一成 `None`。

    口径二说过 PUT 之下没有「不改」这一档，所以这里也没有第三种意图要表达：
    `""` 与 `null` 都是「没有显示名」。归一而不是报错，是因为界面上的清空输入框交回来的
    恰好是 `""`，而为一格可选文本弹错误是让人重新提交一次的浪费。
    不校字符集（与 `username` 相反）：**这一格存在的意义就是写中文姓名**。
    """
    if display_name is None:
        return None
    if not isinstance(display_name, str):
        raise ValidationError(f"display_name 应为字符串，收到 {type(display_name).__name__}")
    token = display_name.strip()
    if not token:
        return None
    if len(token) > DISPLAY_NAME_MAX_LENGTH:
        raise ValidationError(
            f"显示名不得超过 {DISPLAY_NAME_MAX_LENGTH} 字，收到 {len(token)} 字"
        )
    return token


def _checked_role(role: UserRole | str) -> UserRole:
    """角色收窄。脏输入是 422（客户端能改），库里读出的脏值是原样回显（口径一、`list_users`）。

    这一枚不认 `None`：PUT 全量替换下 `role` 必填。把它做成「None = 不改」就是
    口径二要消掉的那个歧义，而且会让 `update_user` 里那句 `checked_role.value != current.role`
    在 None 上炸成 AttributeError——形状收窄比空值分支多更省事。
    """
    if isinstance(role, UserRole):
        return role
    if not isinstance(role, str):
        raise ValidationError(f"role 应为字符串，收到 {type(role).__name__}")
    try:
        return UserRole(role.strip().lower())
    except ValueError:
        raise _unknown_member("role", role, tuple(member.value for member in UserRole)) from None


def _checked_status(status: UserStatus | str) -> UserStatus:
    if isinstance(status, UserStatus):
        return status
    if not isinstance(status, str):
        raise ValidationError(f"status 应为字符串，收到 {type(status).__name__}")
    try:
        return UserStatus(status.strip().lower())
    except ValueError:
        raise _unknown_member(
            "status", status, tuple(member.value for member in UserStatus)
        ) from None


def _unknown_member(field: str, value: str, members: tuple[str, ...]) -> ValidationError:
    """枚举入参认不出时的 422，**点名合法取值**。

    与角色闸那三句「查无此人 / 角色不够 / 脏值」同句的口径**不冲突**：那说的是
    「调用者有没有资格」，不可枚举性挡的是越权者；这里说话的对象是已过完两道闸的管理员，
    他需要的是「该填哪个词」。列成员的反面是让管理员去翻源码。
    """
    return ValidationError(
        f"{field} 只能是 {' / '.join(members)} 之一，收到 {value!r}"
    )


def _gate_role_change(
    session: Session, *, tenant_id: int, operator_id: int, wanted: UserRole
) -> None:
    """口径一：建号建到非默认角色，也算设定角色。"""
    if wanted is not _DEFAULT_ROLE:
        require_role_admin(session, tenant_id=tenant_id, user_id=operator_id)


def _refuse_self_change(
    *,
    operator_id: int,
    user_id: int,
    role_changed: bool,
    status_stops: bool,
    current_status: str,
) -> None:
    """管理员不能改**自己**的角色，也不能把自己切到停权档。409。

    判据不是「防止误操作」这种软理由，是一条硬锁死通路：`require_role_admin` 的放行集只有
    `super_admin`（`guards._SUPER_ONLY_ROLES`），所以唯一的 super_admin 一旦把自己降级或停用，
    **整个租户再没有人能满足那道闸**——而恢复它需要直接写 MySQL。停用还叠加第二层：
    他自己立刻登不进来（`services/auth/login.py` 停权那一支），连「让他自己改回来」都没有。

    两个条件之间不对称是有意的：
    - `role` 只看「变了没有」——`super_admin` 把自己写成 `super_admin` 是无操作，
      不该因为「这一格里有 role」就挡住（那是口径二要避免的「按出现说话」）。
    - `status` 只看「写完是不是停权档」，不看从哪来：一个已经是 `left` 的人再 PUT 一次
      `left` 会走到撤销那一支（口径五），而撤销自己不会把管理员锁死（票已无效，闸读的是
      `user.role` 那一列，不看票）。所以 `current_status` 只进 `detail` 供排查，不进判据。

    **`create_user` 不可能撞这一条**（新建的人不可能是操作者本人），所以判据只住在这里。
    """
    if operator_id != user_id:
        return
    if role_changed or status_stops:
        raise ConflictError(
            "不能修改自己的角色或停用自己的账号",
            detail={
                "reason": "self_change_refused",
                "user_id": user_id,
                "role_changed": role_changed,
                "current_status": current_status,
            },
        )


def _next_left_at(
    *, checked_status: UserStatus, stored_left_at: datetime | None
) -> datetime | None:
    """口径四：`left_at` 由 `status` 推导，而不是由客户端直接写。

    为什么不给它一个入参：那一列单独可写就会造出「`status=active` + `left_at` 非空」这一行
    ——读侧按四条痕迹停权，于是它**永远登不进来而界面显示在职**。让它只能被推导，
    这一格在 API 面上就不存在，也就没人能写错它。

    `left → left` 保留原时刻：离职日期是事实，重放一次 PUT 不该把它推到今天。
    `disabled` 不碰：停用是可逆档，而 `left_at` 的语义是「离开组织的时刻」，
    给一个没离开的人写一个离开时刻，读侧的 `left_at IS NOT NULL` 那一条就会替我们做出
    「按离职处理」的判定（`db/models/enums.py:UserStatus` 那三档的区分全在这里）。
    """
    if checked_status is UserStatus.LEFT:
        return stored_left_at or utc_now()
    if checked_status is UserStatus.DISABLED:
        return stored_left_at
    return None


def _find_username(session: Session, *, tenant_id: int, username: str) -> UserRow | None:
    """按登录标识点查。**不过滤 `deleted_at`**——判据必须与那条唯一键逐字同宽。

    `uq_user_tenant_username` 是 `(tenant_id, username)`，**不含** `deleted_at`：
    一个墓碑仍然占着这个名字。加了软删过滤就是「预检说没有、插入撞 1062」那一族
    （步 AE 的去重窗口是同族教训：判据与索引不一致时，红的方式取决于引擎而不是取决于语义）。
    命中墓碑时 `create_user` 报错的方式见 `_reserved_by_tombstone`。

    列侧 `func.lower()` 与 `services/auth/login.py:_read_user` 逐字同形。入库侧已经收过字符集
    且统一小写（口径三），所以这一层折叠在合法数据上是**恒等**的——留着它是为了那些
    从 SQL 直接写进去的历史行，而不是为了替自己再造一份判据。
    """
    row = session.execute(
        select(
            User.id,
            User.username,
            User.display_name,
            cast(User.role, String()).label("role"),
            cast(User.status, String()).label("status"),
            User.left_at,
            User.primary_dept_id,
            User.deleted_at,
        )
        .where(User.tenant_id == tenant_id, func.lower(User.username) == username)
    ).one_or_none()
    if row is None:
        return None
    if row.deleted_at is not None:
        raise _reserved_by_tombstone(int(row.id), username=username)
    return UserRow(
        user_id=int(row.id),
        username=str(row.username),
        display_name=None if row.display_name is None else str(row.display_name),
        role=str(row.role),
        status=str(row.status),
        left_at=row.left_at,
        primary_dept_id=None if row.primary_dept_id is None else int(row.primary_dept_id),
    )


def _reserved_by_tombstone(user_id: int, *, username: str) -> ConflictError:
    """这个名字属于一个已软删的账号。409 而不是 `already`，也不是 422。

    `already` 会让调用方以为「拿到了一个人」，而 `resolve_user` 紧接着会对同一个
    `user_id` 报 404——同一个名字在一发请求里既「已存在」又「不存在」是账面自相矛盾。
    422 则把责任推给客户端：他没有填错任何东西，**库里现在是这样一个形状**
    （`grants.py` 那句「409 留给库里现在是什么」同一分界）。

    今天可达性极低：本步不写 `deleted_at`，所以只有历史行或手工写库能造出墓碑。
    但它是**唯一一处**「建号会因为库里躺着什么而失败」的形状，所以显式命名而不是
    留给 1062 去撞——那样错误形状从「1062 → 500」而不是这一句 409。
    """
    return ConflictError(
        f"登录名 {username} 属于一个已删除的账号，换一个名字",
        detail={"reason": "username_reserved_by_deleted_user", "user_id": user_id},
    )


def _insert_user(
    session: Session,
    *,
    tenant_id: int,
    username: str,
    password: str,
    display_name: str | None,
    role: UserRole,
    primary_dept_id: int | None,
) -> UserChange:
    """落那一行。撞唯一键按 `already` 收，撞别的约束原样上抛。

    **savepoint 而不是提交**：`session.begin_nested()` 只回滚这一段，HTTP 侧的提交点仍是
    `core/db_sync.py:get_session`（`tests/test_app.py` 的事务配额表按 `.commit()` 数钉，
    这里不添格子）。形状照 `grants._write_grant_row`，两处一起改才不会漂。

    这里**必须**有 savepoint 而 `departments.py` 没有：`user` 上真有那条唯一键，
    而 `_find_username` 与 INSERT 之间一定有一道缝（并发建号、或 SQLite 上 `FOR UPDATE` 是
    no-op）。没有唯一键的部门那一侧，撞无可撞，加这层只是把一次普通读包起来——
    两边的差别来自「数据库挡不挡得住」，不来自风格。
    """
    try:
        with session.begin_nested():
            row = User(
                tenant_id=tenant_id,
                username=username,
                # 散列在**这里**算而不是在端点里算：口令只穿过函数边界，
                # 不进任何 `detail`、不进日志、不回显（`credentials.py` 模块头同一条纪律）。
                password_hash=hash_password(password),
                display_name=display_name,
                role=role,
                status=UserStatus.ACTIVE,
                primary_dept_id=primary_dept_id,
            )
            session.add(row)
            session.flush()
            user_id = int(row.id)
    except IntegrityError:
        raced = _find_username(session, tenant_id=tenant_id, username=username)
        if raced is None:
            # 撞的不是那条唯一键：那是我们没预料到的约束（或 schema 漂了），
            # 原样上抛换 500 + 日志，别把它粉成一次幂等成功（`grants._write_grant_row` 同判）。
            raise
        return _change(UserResult.ALREADY, raced, sessions_still_active=None)

    after = resolve_user(session, tenant_id=tenant_id, user_id=user_id)
    return _change(UserResult.CREATED, after, sessions_still_active=None)


def _change(
    result: UserResult, row: UserRow, *, sessions_still_active: int | None
) -> UserChange:
    """`UserRow` + 前态 + 撤销读数 → 回执。字段一一对应，不做任何再推导。

    单独一个函数是因为三个出口（`already` / `created` / `updated|unchanged`）要给出
    **同一张字段表**：手抄三遍的下场是其中一路少带 `primary_dept_id`，
    而端点的响应字段表按最齐的那一路写（`tests/test_api_docs.py` 会对拍不出来——
    它比的是键集，缺键那一路在夹具里恰好不走）。
    """
    return UserChange(
        result=result,
        user_id=row.user_id,
        username=row.username,
        display_name=row.display_name,
        role=row.role,
        status=row.status,
        primary_dept_id=row.primary_dept_id,
        sessions_still_active=sessions_still_active,
    )


__all__ = [
    "ActorFacts",
    "UserChange",
    "UserEntry",
    "UserPage",
    "UserResult",
    "UserRow",
    "checked_display_name",
    "checked_username",
    "create_user",
    "list_users",
    "read_actor_facts",
    "resolve_user",
    "update_user",
]
