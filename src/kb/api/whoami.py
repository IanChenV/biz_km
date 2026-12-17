"""`GET /v1/whoami`：身份接缝的第一个消费者，也是唯一的只读诊断端点。

它存在的理由不是「先给 API 凑一个端点」，而是三件只有跑起来才看得见的事（计划 ②）：

1. 接缝需要一个**真**消费者。`resolve_actor` 若只被测试调用，就还是本轮要销的那条债
   （R2「地基轮又交付一批零调用方的库」）——一个能被 curl 打到的端点才算接上。
2. `PrincipalView.dept_ids` / `label_ids` 的 docstring 明写「后台要回答『他为什么看不到
   这篇』」，而今天全仓零消费者。这一轮先把它们**带出来**（以计数形式），接线与看板各留各的。
3. 它是唯一一个能在真 MySQL 上把「头 → 主体集」整条链验一遍的形状：零写、零业务面，
   所以可以放心在带凭据的环境里跑，不会留下需要清理的行。

**主体集只回计数，不回拼好的串**。`refs` 里是 `user:7` / `dept:900` / `label:3` 这类拼好的串，
而 `dept_ids` 是这个人所在的部门 id 集合——把它们放进响应，等于交付一个「拿一次请求枚举
某人部门与标签集合」的接口。这个信息本身不算机密，但它是一个**差分信号**：能被问到「这个
dept id 在不在某人的集合里」，就与本轮刻意挡住的可枚举性同形（见 `identity.py` 头注释第 3 条）。
计数够回答「他为什么看不到这篇」的前半句（有没有这个部门），而后半句要的是后台的授权链路，
不在这个端点上。

`request_id` 回的是**中间件定下来那个**，与响应头 `x-request-id`、日志里的 `request_id`
contextvar 是同一个串——这正是 `identity.py` 不在自己那儿造 uuid 的原因，这里把它验出来。

**2026-12-17 步 A-4 加了 `role` 与 `display_name` 两格，上面那段因此要按「主体集」读**：
它挡的是**主体串与集合**（`user:7` / `dept:900` 一类可拿去差分枚举的坐标），不是「调用者是谁」。
这两格没有重开那条顾虑，三条分别是：

1. 两格都是**调用者自己那一行**的属性，不是集合，也不是别人的坐标。差分枚举成立的前提是
   「问一次能拿到一批 id」，而 `role` 的取值集合只有四档、`display_name` 是本租户内的显示名
   （名册读端 `GET /v1/users` 对**在册**身份本来就开着，不是新面）。
2. 它不来自主体集：`principal_view` 里没有这两格，值只走 `services/roster/users.read_actor_facts`
   ——本端点从此有第二枚依赖（`SessionDep`），也是它第一次读 MySQL 的 `user` 表。
   取的是**无锁回显读**，不是 `guards` 那枚判定读（两条取向相反的理由写在 `users.py` 口径九）。
3. 库里查不到那一行时两格回 `null` 而**不是**新造错误码：接缝已把「查无此人」判成 403，
   走到这里只剩「刚被并发停权/软删」一种成因，为它长出一档 404 会让一个只读端点的可达码表变厚。
   键**永远在场**（形状稳定比省略更值钱），界面按 `role == null` 隐藏管理端入口，
   而**服务端仍是唯一防线**——这条写进 `users.py` 口径九，不靠这里的一句话。

`role` 的脏值原样交出（规矩 11 的「不许整实体读」已满足：只取两列且 `cast(..., String())`），
所以响应里可能出现名单外的角色串。那是有意的：回显不参与判定，把它翻成错误才是第三种坏法。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from ..core.db_sync import SessionDep
from ..services.roster import read_actor_facts
from .identity import ActorDep

router = APIRouter(tags=["identity"])


@router.get("/v1/whoami")
def whoami(actor: ActorDep, session: SessionDep) -> dict[str, Any]:
    """当前身份的主体集**规模** + 自己的两格展示事实。

    同步 `def`：与 `/readyz` 同一条理由（线程池而非事件循环），且它现在真打了一次库。
    """
    view = actor.principal_view
    facts = read_actor_facts(session, tenant_id=actor.tenant_id, user_id=view.user_id)
    return {
        "success": True,
        "data": {
            "tenant_id": actor.tenant_id,
            "user_id": view.user_id,
            "request_id": actor.request_id,
            "dept_count": len(view.dept_ids),
            "label_count": len(view.label_ids),
            "ref_count": len(view.refs),
            "role": None if facts is None else facts.role,
            "display_name": None if facts is None else facts.display_name,
        },
    }
