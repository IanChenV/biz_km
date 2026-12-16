r"""服务端会话的写侧与点读：发一张票、认一张票、撤一张票。

为什么是服务端会话而不是自包含令牌（JWT）：**这个产品刚在「撤销立刻可见」上花过本钱**——
步 R 在真 standalone 上量过撤销可见性窗口，步 AC 给 `document.deleted_at` 立了唯一写者。
自包含令牌撤不回：签出去的那一张在它自己的 TTL 内 always 有效，除非再引入一张黑名单，
而那张黑名单就是本模块。与其绕回来，不如一开始就把「这张票还在不在」放在唯一真相源上。

五条会被顺手写歪的口径，按「写错之后的静默程度」排序。

1. **库里只有摘要。** `token_digest` 存的是 SHA-256(raw) 的十六进制，明文那 43 字符
   只出现在发它那一发的响应里一次（`IssuedSession.raw_token`）。取向与 `user.phone_digest`
   一致：**库里没有「看到就能用」的东西**。备份、从库、`SELECT *` 的运维会话、以及
   `audit_log` 里将来可能被顺手记进去的任何一个字段，都不该等于交出一把现役钥匙。
   代价点名：因此**不能按用户列出他的现役会话**（没有可反推的原文），而那是一个
   「登出所有设备」功能真正的形状——本轮不做它（见下条）。
2. **撤销只有「撤手上这一张」，没有「按人全撤」。** 本模块今天唯一的撤销入口是
   `revoke_session`（调用方：登出端点）。批量那一族（`revoke_all_active_for_user`）**不在这一格交付**，
   理由与 `login.py` 模块头第四条是同一条的两半：登录期那条拒绝路径写完就随异常回滚，
   所以批量撤销今天**没有会真正落库的调用方**，而一个只服务「未来的调用方」的库函数
   正是本轮点名要销的那笔债（台账 §8 R2）。它属步 C'——写停权的那一刻是一发会提交的 200。
   **（2026-12-16 步 C' 追加：那一枚已交付，见本文件末尾的 `revoke_all_active_for_user`。）**
   上面那句「不交付」保留在原地是刻意的：它说的是**B' 那一刻为什么不需要它**，那段推理
   （没有会提交的调用方）到今天仍然是对的，错的只是把它读成永久结论。按追加式改口而不覆掉，
   是本轮步 A'-3c 立下的口径（`dispatch_acl_change` 那条串是同一族先例）。
   同样不交付的还有「取某人全部现役会话」的读端：`token_digest` 那条**全表唯一**索引为点查而建，
   开一条列表通路等于让「谁在做撤销」多一个可读面。
   这条与「不扩 `ClaimedJob`」是同类取舍：签名形状先于便利。
3. **撤销用 `revoked_at`，不用软删。** `UserSession` 因此**不带** `SoftDeleteMixin`：
   墓碑那一族语义说的是「这行曾经存在、权限要能回溯」（`document` / `user`），
   而一张用过的票说的是「它被作废了，且作废这件事本身要留时间戳与原因」。
   合成一列的下场是「撤销原因」无处安放，以及将来查「这张票什么时候失效」与
   「这行什么时候删」撞成同一个谓词。
4. **撤销的返回值不读 `rowcount`（规矩 12）。** 本条原先写的是「MySQL 报**改变**行数、
   SQLite 报**匹配**行数，而『撤一张已经撤过的票』恰好落在两者不同的那一批」——
   **两句都于 2026-12-16 步 C' 被现量否证**：经本仓通路两侧报的都是匹配数
   （机制与归因的 canonical 在 `CLAUDE.md` 规矩 12 与 `rules/indexing.md`
   「结算不信任 rowcount」那一格），而那条 UPDATE 的谓词带 `revoked_at IS NULL`，
   重放时匹配的就是 0 行，两种口径同数，**落在两者相同的那一批上**。
   处置不变：拿计数当「有没有真撤掉」仍然不成立——0 把「没这张票」「早已撤销」并成一句，
   而一张**已过期却没被撤过**的票偏过来那条 UPDATE 会匹配到（谓词只看 `revoked_at`，
   `read_session` 还多看了 `expires_at`），报 1 而语义上是「什么都没做」。
   所以 `revoke_session` 的布尔值由
   **写前一次点读 + 写后一次回读**得出，`rowcount` 在本模块一个字都不读。
   （批量那一族的「两次窄读相减」写法同族，但它属步 C'，见第 2 条。
   **2026-12-16 步 C' 兑现时否证了这半句**：落到代码上的不是相减而是「回读数还剩几张现役」，
   因为相减在并发登录下会少报甚至报负——判据与理由逐条写在 `revoke_all_active_for_user` 的
   docstring，不在这里重述。）
5. **认票失败的话术只有一句。** 「没带 cookie」「票已过期」「票已撤销」「库里查无此 digest」
   四者**必须同句同码**（`SessionExpiredError`）。分开报等于交付一个探针：
   拿到「已撤销」与「不存在」的差异，就能判断「某个人曾经登进来过」——
   而这个人是不是你们公司的员工，本身就是不该外发的信息。
   反过来，**CSRF 不对要单开一枚码**（`CsrfCheckFailedError`）：那时票是对的、身份是清楚的，
   要的是「界面上重取一次令牌」而不是「重新登录」，修复动作不同（`core/errors.py` 那条
   「401 里也要按修复动作分码」的口径）。

时钟口径一句：判过期用的是**应用侧** `utc_now()` 与库里那一列比，不是 MySQL 的 `NOW()`。
理由是同一句写在 `db/models/common.py`：会话时区一偏，`NOW()` 与 naive UTC 的列差八小时，
表现是「票刚发就过期」或「过期票永远有效」，而两者都不报错。用应用时钟则与写入侧同源，
代价是多副本时钟差——它由 TTL 的量级（小时）吸收，不由它决定正确性。
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import func, select, update

from kb.core.errors import SessionExpiredError
from kb.db.models import UserSession
from kb.db.models.common import utc_now

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

#: Cookie 名与 CSRF 头名。**唯一定义处**：发（`api/auth.py`）、认（`api/identity.py`）、
#: 文档（`docs/api.md` 的身份章节）三处必须逐字相同，而名字写歪的一侧不会报错——
#: 浏览器只是从不回传它，症状长得像「登录成功但下一发就 401」。
SESSION_COOKIE_NAME = "kb_session"
CSRF_HEADER_NAME = "x-csrf-token"

#: 认票失败**唯一**的一句话（模块头第 5 条）。它有三个触发处——没带 cookie、票查无此行、
#: 票已撤销或已过期——而三个都到这里来取，不在各自的文件里重抄一遍：
#: 分开写四处措辞的下场是「哪天有人觉得该区分」时只有其中两处会跟着改。
#: `api/identity.py` 的 `session` 档 import 它而不是复制它，正是同一个理由。
SESSION_EXPIRED_MESSAGE = "会话凭据无效或已失效，请重新登录"

#: 票与令牌的随机字节数。`token_urlsafe` 后各 43 字符，都在 `VARCHAR(64)` 内。
#: 32 字节 = 256 位：SHA-256 的输出长度就是这里的熵的上界，再多是白给。
RAW_TOKEN_BYTES = 32
CSRF_TOKEN_BYTES = 32

#: 撤销原因的取值逐字冻结在 `db/models/auth.py`（那里同时钉列宽）。本包**不建第二份映射表**，
#: 也不在这里重列三元组：调用点直接 `reason=REVOKE_LOGOUT`，写错一个字的下场是 `import` 失败，
#: 而不是一个静默落进 `revoke_reason` 的野值（规矩 10——那一列将来要能回答「这批人是自己走的
#: 还是被查出来的」，野值把这个问题变成不可答）。**每档有没有写者是量出来的**（判据
#: `grep -rn 'REVOKE_' src/ | grep -v 'db/models/auth.py'`）：`logout` 自 2026-12-16 步 B' 起
#: 有写者（登出端点）；`disabled` / `departed` 自同轮步 C' 起有写者
#: （`services/roster/users.py` 的停权那一支，按它写入的那一档 status 选原因）。
#: B' 那一格登记的是「今天只有 `logout` 一档有写者」——那是当时的现量而不是推断，所以留在
#: 这段沿革里：这两档从「有常量、零写者」变成「有写者」的那一天，
#: 正是「撤销现役会话」真正会落库的那一天。


@dataclass(frozen=True, slots=True)
class IssuedSession:
    """一次签发。`raw_token` 在这个对象之外**不存在于任何持久层**。"""

    raw_token: str
    csrf_token: str
    expires_at: datetime
    session_id: int


@dataclass(frozen=True, slots=True)
class ActiveSession:
    """一张现役票的坐标。`(tenant_id, user_id)` 来自**库里那一行**，不来自请求。

    这句话是本档存在的全部意义：`trusted_headers` 交出的两个 id 是客户端自报的，
    而这里交出的两个 id 是我们自己写进去又读回来的。身份接缝的下游
    （`principals_for_user`）不需要知道区别，区别只在这一次读取里。
    """

    session_id: int
    tenant_id: int
    user_id: int
    csrf_token: str
    expires_at: datetime


def token_digest(raw_token: str) -> str:
    """raw → 十六进制 SHA-256（64 字符，正好是那一列的宽度）。

    编码用 **UTF-8** 而不是 ASCII：入参来自网络上的一条 Cookie，非 ASCII 是可能的。
    用 `encode("ascii")` 会让一次恶意构造的 Cookie 抛 `UnicodeEncodeError`——
    它在 `core/errors.py` 没有映射，于是「一张无效的票」变成一次 500（规矩 21）。
    UTF-8 编码是单射，所以摘要唯一性不受影响。
    """
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def issue_session(
    session: Session, *, tenant_id: int, user_id: int, ttl_seconds: int
) -> IssuedSession:
    """落一张现役票，返回只有这一次能拿到的明文。**只 flush，不 commit**（规矩 5）。

    提交点归 HTTP 层的 `get_session` teardown：登录这一发要落的不止会话行
    （口令校验前移后的审计行属同批），把它们分在两个事务里会写出「票已落而审计没落」
    这种事后无法解释的形状。

    `ttl_seconds` 由调用方从 `Settings.auth_session_ttl_seconds` 递进来，不在这里读配置：
    服务层的签名里没有 `Settings` 是这一包的纪律（同 `services/acl`），否则用例要换的不是
    一个常量而是一个进程。
    """
    raw_token = secrets.token_urlsafe(RAW_TOKEN_BYTES)
    csrf_token = secrets.token_urlsafe(CSRF_TOKEN_BYTES)
    expires_at = utc_now() + timedelta(seconds=ttl_seconds)

    row = UserSession(
        tenant_id=tenant_id,
        user_id=user_id,
        token_digest=token_digest(raw_token),
        csrf_token=csrf_token,
        expires_at=expires_at,
    )
    session.add(row)
    session.flush()

    return IssuedSession(
        raw_token=raw_token,
        csrf_token=csrf_token,
        expires_at=expires_at,
        session_id=int(row.id),
    )


def read_session(session: Session, *, raw_token: str) -> ActiveSession | None:
    """按摘要点查；不存在 / 已撤销 / 已过期一律 `None`（模块头第 5 条：不区分）。

    谓词里**不带 tenant**：摘要本身已是 256 位随机值的像，跨租户命中意味着两件事之一——
    要么票是我们的进程发出去的（那 `tenant_id` 就在行上，读出来交给调用方），
    要么对方在猜一个不存在的值。加一条「先按头里的租户过滤」反而会开出差异：
    「这个 digest 存在但不属于你报的租户」是一句可区分的回话，而它不该存在。
    """
    digest = token_digest(raw_token)
    now = utc_now()
    row = session.execute(
        select(
            UserSession.id,
            UserSession.tenant_id,
            UserSession.user_id,
            UserSession.csrf_token,
            UserSession.expires_at,
        )
        .where(
            UserSession.token_digest == digest,
            UserSession.revoked_at.is_(None),
            UserSession.expires_at > now,
        )
        .limit(1)
    ).one_or_none()
    if row is None:
        return None

    return ActiveSession(
        session_id=int(row.id),
        tenant_id=int(row.tenant_id),
        user_id=int(row.user_id),
        csrf_token=str(row.csrf_token),
        expires_at=row.expires_at,
    )


def resolve_session(session: Session, *, raw_token: str) -> ActiveSession:
    """`read_session` + 那一句统一话术。身份接缝（`api/identity.py`）用它。

    与 `read_session` 分两个函数**不是**「一个返回 Optional 一个抛」那种凑数的分层：
    登出端点要的是「查不到也照样幂等退」（`read_session`），运行期接缝要的是
    「查不到就不能往下走」（本函数）。两个下场都真实存在，合成一个的话其中一个
    得在调用点写 `if found is None: …`，而那个 `…` 在登出那一侧是「返回 200」——
    一句话术两种控制流，比两个函数更容易写歪。
    """
    found = read_session(session, raw_token=raw_token)
    if found is None:
        raise SessionExpiredError(SESSION_EXPIRED_MESSAGE)
    return found


def revoke_session(session: Session, *, raw_token: str, reason: str) -> bool:
    """按原文撤销当前这一张。返回**这次有没有真撤掉一张现役票**。

    「没有」包含三种下场（没这张票 / 早已撤销 / 已过期），它们与返回值一样都是
    「幂等地什么都没做」——所以端点回 `200 {"revoked": false}` 而不是 401，
    界面上的「退出」按钮不该在会话自然过期时报错。

    次序是**先读后写再读**：前一次读决定返回值，后一次读确认写进去了（规矩 12，模块头第 4 条）。
    中间那条 UPDATE 的谓词带上
    `revoked_at IS NULL`，为的是重复撤销不会覆盖第一次留下的 `revoke_reason`——
    「因离职被撤」与「自己登出」在合规回看里是两件事。
    """
    active = read_session(session, raw_token=raw_token) is not None
    digest = token_digest(raw_token)
    now = utc_now()

    session.execute(
        update(UserSession)
        .where(UserSession.token_digest == digest, UserSession.revoked_at.is_(None))
        .values(revoked_at=now, revoke_reason=reason)
    )
    session.flush()

    if not active:
        return False
    # 回读只问「它现在是不是非空」，不信 rowcount（模块头第 4 条）。
    still_open = session.execute(
        select(UserSession.id)
        .where(UserSession.token_digest == digest, UserSession.revoked_at.is_(None))
        .limit(1)
    ).one_or_none()
    return still_open is None


def revoke_all_active_for_user(
    session: Session, *, tenant_id: int, user_id: int, reason: str
) -> int:
    """撤掉这个人全部现役票。返回**清完之后仍然现役的张数**，正常是 0（只 flush，不 commit）。

    2026-12-16 步 C' 交付。B' 当时明写「不交付、不留占位符号」，理由是登录期那条拒绝路径写在
    `raise` 之前 flush 过的东西会随异常回滚（`core/db_sync.py:get_session`），批量撤销因此
    **没有会真正落库的调用方**。这个前提在 C' 变了：写停权是一发**会提交的 200**，
    所以它是这一枚的第一个生产调用方（`services/roster/users.py`）。B' 那段推理没有被推翻，
    被推翻的是「所以今天不需要它」——同一句话在两个格子上的真值不同，这是**追加而不是覆掉**。

    **谓词是 `revoked_at IS NULL AND expires_at > now`，不是只判 `revoked_at`。** 只判前者会把
    已经自然过期（本来就无效）的票也写上 `revoke_reason`，于是那一列再也答不出
    「这张票是自己登出的、被停权撤的、还是放着的过期的」——合规回看时三种成因合成一种，
    而合成后的形状与规矩 10 说的那条同族（码之间不许互相顶替）。代价是说白的一句：
    「过期未撤」的票停在 `revoked_at IS NULL`，靠 `expires_at` 那一列说明它为什么无效。

    **返回值是「还剩几张」而不是「撤掉几张」。** 后者要拿到就得数 `rowcount`（规矩 12 禁——
    本仓两侧给的都是匹配数，它把「谓词命中但值没变」也算进去，因此不含「真的撤了几张」这个信息），
    或者先取一份 id 清单（无界读，且 `token_digest` 全表唯一
    ⇒ 没有「按人列出现役会话」的通路，B' 第 1 条），或者「两次 COUNT 相减」——第三种在本仓
    看着最顺手，但它在并发下会**少报**：两次 COUNT 之间那个人自己又登录了一发，
    `after` 可能大于 `before`，差值就是负数，而调用方会把它记成「撤掉了 -1 条」。
    现在这个形状的语义是「**这一步之后账面还干不干净**」，它恒有意义、不依赖任何前读数：
    非零就说明有人在撤销窗口里登进来过（`docs/progress/p7-round2.md` 步 B' 的风险 R3 那一格，
    只写判据未量交错——本函数把那个窗口的**结果**变成可读的，不等于量了交错）。

    `tenant_id` 进谓词（规矩 14 的同一条理由：键与谓词必须带 tenant）；`user_id` 上有外键，
    但**不校验正整数**：这一层的坐标全部来自已经判过的服务层（`services/roster` 调
    `guards.positive_id`），在这里再判一次会让「谁是那道闸」变模糊，而同包的
    `services/auth/audit.py` 也是同一取向（不自查 id）。判歪的形状是「匹配不到行、返回 0」，
    与「这个人本来就没有现役票」同形——所以它靠上游那道闸，不靠这里。
    """
    now = utc_now()
    # 两份读法共用**同一个条件列表对象**，而不是各写一遍再靠注释说「逐字相同」。
    # 从前这里是手抄的两份，而 docstring 自己承认「抄歪一个条件不会红在任何既有用例上」——
    # 既然现成的用例挡不住，就不该把它留给下一位的细心。合成一份之后漂法在结构上不存在：
    # 改这一列同时改了 UPDATE 与回读，而回读数的是「还剩几张现役的」，不是「刚才写了几张」。
    live = [
        UserSession.tenant_id == tenant_id,
        UserSession.user_id == user_id,
        UserSession.revoked_at.is_(None),
        UserSession.expires_at > now,
    ]
    session.execute(
        update(UserSession).where(*live).values(revoked_at=now, revoke_reason=reason)
    )
    session.flush()

    remaining = session.execute(
        select(func.count()).select_from(UserSession).where(*live)
    ).scalar_one()
    return int(remaining)


__all__ = [
    "CSRF_HEADER_NAME",
    "SESSION_COOKIE_NAME",
    "SESSION_EXPIRED_MESSAGE",
    "ActiveSession",
    "IssuedSession",
    "issue_session",
    "read_session",
    "resolve_session",
    "revoke_all_active_for_user",
    "revoke_session",
    "token_digest",
]
