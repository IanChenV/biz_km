"""「谁在问」这件事的唯一通路：验凭据、发票、认票、撤票。

与 `services/acl` 的分工是一条硬边界，两处都别顺手对齐：**本包判「能不能进来」，
`services/acl` 判「能看什么」**（规矩 2）。登录期读的列（`status` / `left_at` / `deleted_at`）
与读侧停权判的列今天恰好重合，看起来该合并成一处——不合：读侧那一族要连着部门闭包与标签一起算，
把它搬到登录链上等于让「发一张票」依赖「展开一个人的全部主体」，而这两件事的失败方向相反
（票算不出来就不该有请求，主体展不出来要回 403 并留痕）。反向的合并更危险：
在 `acl` 里加一份口令判据，就是第二份真值来源。

三模块各管一层，别互相抄：

- `sessions.py`：票的**形状与寿命**（库里只存摘要、撤销用 `revoked_at`、认票失败只一句话术）。
- `login.py`：**次序**（每支拒登恰好付一次 scrypt、六支同句、停权那支换句且排在口令之后）。
  这一层存在的全部理由是时间差——把它写成「查一行比一下哈希」，响应时间就取代了错误消息
  成为账号枚举器。
- `audit.py`：**留痕的不对称**（成功落 `audit_log`、失败只进结构化日志）。未认证请求可以无限打，
  把失败写库等于把一次 CPU 放大面换成一个磁盘放大面，而那张表是合规回看的唯一凭据。

本包**只 flush，不 commit**（规矩 5）：提交点是 HTTP 层的 `get_session` teardown，
提交点数量由 `tests/test_app.py` 那条
`test_the_commit_sites_are_exactly_the_four_adjudicated_ones` 按 AST 钉着
（那道闸随登记的新键改过两次名，本包那一格仍是配额 0——表里的键没有 `services/auth/`，
缺表项按 0），
本包任何一处写 `session.commit()` 都会当场红。会话点查按全表唯一键 + 状态谓词，
**不需要行锁**，所以这里也零 `with_for_update`。那一族今天**没有全仓配额表**——
`_COMMIT_QUOTA` 只数提交，连 `api/deps.py` 那一处锁也没有闸按数量钉着；守它的是各模块自写的
AST 闸，本包那一发住在 `tests/test_api_auth.py`。

今天没有交付、且刻意不留占位符号的两族：批量撤销（`revoke_all_active_for_user`，
它的调用方是一发会提交的 200，属步 C'）与「按人列出全部现役会话」的读端。
前者不写是因为写了也不落库（`login.py` 模块头第四条），后者不写是因为**读端一旦有了就会有人
拿它当产品面**——同一族取舍见 `sessions.py` 模块头第 2 条与「不扩 `ClaimedJob`」。

**2026-12-16 步 C'：上面那句只对「写这一段的那一刻」成立。** 批量撤销已随名册写端交付
（调用方是 `services/roster/users.py` 的停权那一支），「按人列出现役会话」的读端仍未交付、
理由没变。原句保留，因为「为什么当时不写」与「现在写了没有」是两件事——
覆掉前者会让后来人以为那是一段没根据的谨慎。
"""

from .audit import LOGIN_ACTION, LOGOUT_ACTION, record_auth_event
from .login import AuthenticatedPrincipal, authenticate
from .sessions import (
    CSRF_HEADER_NAME,
    SESSION_COOKIE_NAME,
    SESSION_EXPIRED_MESSAGE,
    ActiveSession,
    IssuedSession,
    issue_session,
    read_session,
    resolve_session,
    revoke_all_active_for_user,
    revoke_session,
    token_digest,
)

__all__ = [
    "CSRF_HEADER_NAME",
    "LOGIN_ACTION",
    "LOGOUT_ACTION",
    "SESSION_COOKIE_NAME",
    "SESSION_EXPIRED_MESSAGE",
    "ActiveSession",
    "AuthenticatedPrincipal",
    "IssuedSession",
    "authenticate",
    "issue_session",
    "read_session",
    "record_auth_event",
    "resolve_session",
    "revoke_all_active_for_user",
    "revoke_session",
    "token_digest",
]
