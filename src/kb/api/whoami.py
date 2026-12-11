"""`GET /v1/whoami`：身份接缝的第一个消费者，也是唯一的只读诊断端点。

它存在的理由不是「先给 API 凑一个端点」，而是三件只有跑起来才看得见的事（计划 ②）：

1. 接缝需要一个**真**消费者。`resolve_actor` 若只被测试调用，就还是本轮要销的那条债
   （R2「地基轮又交付一批零调用方的库」）——一个能被 curl 打到的端点才算接上。
2. `PrincipalView.dept_ids` / `label_ids` 的 docstring 明写「后台要回答『他为什么看不到
   这篇』」，而今天全仓零消费者。这一轮先把它们**带出来**（以计数形式），接线与看板各留各的。
3. 它是唯一一个能在真 MySQL 上把「头 → 主体集」整条链验一遍的形状：零写、零业务面，
   所以可以放心在带凭据的环境里跑，不会留下需要清理的行。

**只回计数，不回主体串**。`refs` 里是 `user:7` / `dept:900` / `label:3` 这类拼好的串，
而 `dept_ids` 是这个人所在的部门 id 集合——把它们放进响应，等于交付一个「拿一次请求枚举
某人部门与标签集合」的接口。这个信息本身不算机密，但它是一个**差分信号**：能被问到「这个
dept id 在不在某人的集合里」，就与本轮刻意挡住的可枚举性同形（见 `identity.py` 头注释第 3 条）。
计数够回答「他为什么看不到这篇」的前半句（有没有这个部门），而后半句要的是后台的授权链路，
不在这个端点上。

`request_id` 回的是**中间件定下来那个**，与响应头 `x-request-id`、日志里的 `request_id`
contextvar 是同一个串——这正是 `identity.py` 不在自己那儿造 uuid 的原因，这里把它验出来。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from .identity import ActorDep

router = APIRouter(tags=["identity"])


@router.get("/v1/whoami")
def whoami(actor: ActorDep) -> dict[str, Any]:
    """当前身份的主体集**规模**。同步 `def`：与 `/readyz` 同一条理由（线程池而非事件循环）。"""
    view = actor.principal_view
    return {
        "success": True,
        "data": {
            "tenant_id": actor.tenant_id,
            "user_id": view.user_id,
            "request_id": actor.request_id,
            "dept_count": len(view.dept_ids),
            "label_count": len(view.label_ids),
            "ref_count": len(view.refs),
        },
    }
