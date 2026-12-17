r"""自建名册的写侧：部门树、用户主档、归属边。

2026-12-15 之前这四张表（`department` / `department_closure` / `user` /
`department_membership`）**零 ORM 写者**，而读侧每次查询都从它们展开主体——
整个权限账面建在「进来的 user id 已可信」这个没有兑现方的假设上。本包是第一次兑现。
分界与「为什么不放进 `services/acl`」逐字写在 `departments.py` 模块头，不在这里重述。

四模块各管一层，别互相抄：

- `departments.py`：树的**形状**（建一个节点、闭包当场补齐、同父同名按重放收、深度有上界）。
- `users.py`：一个人的**档位**（建号带口令、PUT 全量替换 `role` / `status`、停权同批撤现役会话）。
  它是 `user` 表第一个写者，也是本包**唯一持有锁定读**的模块——两处、同一个理由：
  `resolve_user` 锚住「读前态 → 判差集 → 写」的那一行，`_live_super_admin_ids` 锚住
  「停权之前先知道还有没有别人」（步 D' 落，判据与锁序写在 `users.py` 口径八）。
  计数 `grep -rn "[.]with_for_update(" src/kb/services/roster/` 现量 **2**（步 C' 交付态是 1）。
  **2026-12-17 步 A-4 把它换成调用式**：旧那条按裸名扫的判据抓到本头条自己那句话（那句从步 C'
  起就在），于是一直比记下的数多一枚——**记的数对，写下的命令坏**，canonical 在
  `.claude/rules/http-entry.md`「名册写端一族」那一节的步 A-4 追加条。
  **2026-12-17 步 A-4 在本模块加了第三处角色读 `read_actor_facts`，那个 2 因此不是「以后所有角色读
  都锁」**——它数的是锁定读，而回显读**刻意不锁**（谁把这一格读成「补上锁更一致」，谁就把全站最热的
  只读端点排在了管理员 PUT 后面）。取向差别与三条代价在 `users.py` 口径九。
- `memberships.py`：人与部门的**边**（整批替换、`is_primary` 那一列既不读也不写）。
- `seed.py`：**第一个人**（2026-12-17 步 D' 落，冷启动那把锁的唯一钥匙）。前三模块的每一枚
  业务函数第一句都是 `require_roster_admin` / `require_grant_admin`，所以「谁建出第一个 admin」
  在它们的射程**之外**——`seed.py` 不走任何角色闸，代价与它的四条口径写在它的模块头。

四处共有的两条纪律，写在这里而不是抄四份：

1. **只 flush，不 commit**（规矩 5）。提交点是 HTTP 层的 `get_session` teardown
   与入口层 `processes/bootstrap.py` 那一发（它一次性跑完就退出，会话不跨命令），
   数量由 `tests/test_app.py` 的 `_COMMIT_QUOTA` 按 AST 钉（新文件默认配额 0，所以
   `seed.py` 的配额是 0 而不需要出现在表里）。本包任何一处写 `session.commit()` 当场红，
   不需要有人记得去查。
2. **一个 ACL 作业都不派**，且四处是**同一个理由的四种后果**：主体集在查询期现算
   （`retrieval/principals.py:principals_for_user`），本包写的都是它的**输入**。
   这与 `services/acl/grants.py` 的口径**相反**而两边都对，抄错方向的两种下场写在
   `departments.py` 口径一；canonical 在 `.claude/rules/acl.md`「名册写端不派发」一节。

今天没交付、且刻意不留占位符号的五族，逐族给归属而不是留人猜：
部门改名 / 移动 / 删除（`departments.py` 口径四：删除要先裁「是否级联子树」，属独立一格）、
用户删除与口令重置（`users.py` 口径六：改口令要回答「旧口令谁验」「管理员能否替别人设」）、
`is_primary` 那一列（`memberships.py` 口径一：候选处置是 DROP，先例是 `department.is_partial`）、
审计留痕（`users.py` 模块头第七条：`audit_log.target_type` 冻结为 `"session"`，补它要一枚迁移）、
以及主体缓存失效（今天零消费者，见步 A'-3b 现量；真加那一格时必须回来接 `cache_scope`）。

本包 re-export 公共面，不像 `services/acl` 那样把 `grants` 留在包外——那一族豁免的成因是
`grants` → `workers.dispatch` → `services.acl` 的循环，而本包 import 链向下
（`acl.guards` / `services.auth.sessions` / `db.models`），没有任何模块反向 import 名册。
"""

from .departments import (
    DEPARTMENT_MAX_DEPTH,
    DepartmentChange,
    DepartmentEntry,
    DepartmentPage,
    DepartmentResult,
    create_department,
    list_departments,
    require_live_departments,
)
from .memberships import (
    MEMBERSHIP_MAX,
    MembershipChange,
    MembershipResult,
    MembershipView,
    UserDepartmentEntry,
    read_user_departments,
    replace_user_departments,
)
from .seed import (
    DEFAULT_DEPARTMENT_NAME,
    SeedResult,
    SeedTarget,
    checked_tenant_slug,
    seed_root_bundle,
)
from .users import (
    ActorFacts,
    UserChange,
    UserEntry,
    UserPage,
    UserResult,
    UserRow,
    checked_display_name,
    checked_username,
    create_user,
    list_users,
    read_actor_facts,
    resolve_user,
    update_user,
)

__all__ = [
    "DEFAULT_DEPARTMENT_NAME",
    "DEPARTMENT_MAX_DEPTH",
    "MEMBERSHIP_MAX",
    "ActorFacts",
    "DepartmentChange",
    "DepartmentEntry",
    "DepartmentPage",
    "DepartmentResult",
    "MembershipChange",
    "MembershipResult",
    "MembershipView",
    "SeedResult",
    "SeedTarget",
    "UserChange",
    "UserDepartmentEntry",
    "UserEntry",
    "UserPage",
    "UserResult",
    "UserRow",
    "checked_display_name",
    "checked_tenant_slug",
    "checked_username",
    "create_department",
    "create_user",
    "list_departments",
    "list_users",
    "read_actor_facts",
    "read_user_departments",
    "replace_user_departments",
    "require_live_departments",
    "resolve_user",
    "seed_root_bundle",
    "update_user",
]
