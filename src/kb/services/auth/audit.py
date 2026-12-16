r"""登录与登出的审计行。**只有成功进 `audit_log`，失败只进结构化日志**——这条不对称是本文件的全部。

为什么不记失败尝试：登录端点收的是**未认证**请求，任何人都能无限打。把它落库等于把
一次 CPU 放大面（`core/credentials.py` 模块头第 4 条：约 74ms 一次）换成一个磁盘放大面——
攻击者不需要打穿任何账号，只需要让 `audit_log` 长到不可查，而那张表是合规回看的唯一凭据。
失败照样留痕，但留在日志侧（`login.py` 每个拒登分支都发一条带 reason 的 warning，
`detail` 是 log-only 的）。

为什么不记「谁试图登录某个用户名」的输入值：`username` 是**客户端给的自由文本**，
而 `audit_log.detail` 是 JSON 列、会被后台与报表渲染。未验输入进审计表的下场不是注入
（列本身参数化），是某天有人把那张表渲染成一个可点开的列表。这里只记**坐标**：
租户 id、命中的用户 id、会话行 id、原因码；提交进来的 `username` 原值一个字节都不落。

`actor_id` 有外键指向 `user.id` 且 `ondelete="SET NULL"`，所以「账号后来被硬删」不会带走审计行；
但**登出这一发不能靠 `ActorDep`**（未登录也要能幂等退，见 `api/auth.py`），
所以这里的 actor 是从会话行读回来的那个 id，不是接缝给的。同一条纪律的两种来源，别读成一处。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from kb.db.models import AuditLog

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

#: `audit_log.action` 的字面值。与 `services/agent/ledger.py:AUDIT_ACTION` 同一族理由：
#: 改名等于清空看板上这个查询维度，而它是对外形状不是内部标识。长度受 `String(64)` 约束，
#: 超出在真库是 1406（不是报错），所以这里的字面值由 `tests/test_api_auth.py` 按常量断一次。
LOGIN_ACTION = "auth_login"
LOGOUT_ACTION = "auth_logout"

#: `audit_log.target_type`：这两行的对象是「一次会话」，不是某篇文档。
TARGET_TYPE = "session"


def record_auth_event(
    session: Session,
    *,
    tenant_id: int,
    actor_id: int | None,
    action: str,
    request_id: str,
    ip: str | None,
    user_agent: str | None,
    detail: dict[str, object],
    target_id: str | None = None,
) -> None:
    """落一条审计行。**只 flush**（提交点归 `get_session` teardown，规矩 5）。

    `request_id` 取的是中间件定下来那个（`api/identity.py:resolve_actor` 同一条纪律）：
    一次登录在日志侧与审计侧必须是同一个串，否则「谁在什么时候登进来」这件事
    要靠时间戳模糊对齐，而那张表存在的意义正是精确对齐。

    `ip` / `user_agent` 由 API 层的 `request_meta()` 钳制过宽度后递进来（那两处同源
    `db/models/audit.py` 的列宽常量）。这一层**不再钳一次**：两处钳制会掩盖「调用方忘了」，
    而忘了的下场在真库是 1406 而不是静默变短——钳制的唯一住处应该是取头的那一处。

    `target_id` 是会话行的 id，**只在库里确实有那一行时填**：登出一张不存在或已过期的票，
    没有可指认的会话行，填空而不是编一个 id 是因为 `audit_log` 按 `(target_type, target_id)`
    建了索引，编出来的值会让合规查询指向一张不存在的票。
    """
    session.add(
        AuditLog(
            tenant_id=tenant_id,
            actor_id=actor_id,
            request_id=request_id or None,
            action=action,
            target_type=TARGET_TYPE,
            target_id=target_id,
            detail=detail,
            ip=ip,
            user_agent=user_agent,
        )
    )
    session.flush()


__all__ = ["LOGIN_ACTION", "LOGOUT_ACTION", "TARGET_TYPE", "record_auth_event"]
