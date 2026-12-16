"""自建登录的落库形状：会话表，以及 `user.password_hash` 那一列的列宽同源。

2026-12-15 裁定三家 IM 整族作废、全走自建组织之后，「谁在问」第一次有了自己的通路：
凭据存在 `user.password_hash`（宽度常量在本文件），凭据被发出与被召回的事实存在本表。

三处会在日后被写歪的形状：

1. **库里没有「看到就能用」的东西。** 会话令牌原文只在登录响应里出现一次，落库的是它的
   SHA-256 摘要；口令落的是自描述的 scrypt 串（`core/credentials.py`），不是可逆加密。
   取向与 `user.phone_digest` 同一条：备份外泄不等于会话外泄，也等于口令外泄。
   代价写在这里而不是藏在代码里——**摘要不可逆，所以没有「把某人所有令牌照出来」的通路**，
   而这条通路本来也不该建（见口径 4）。
2. **撤销走 `revoked_at`，不用软删。** `SoftDeleteMixin` 说的是「这行曾经存在，权限重算要
   看得见」；本表说的是「这张票作废了」——它没有「恢复」这个动作，也没有任何读端按
   「历史上有哪些会话」说话。混用会把「登出后立刻召不回」这一条验收劈成两处判据。
3. **`revoke_reason` 是普通 `String`，不是新 ENUM。** 新增枚举列会进
   `tests/test_migrations.py::test_no_enum_column_moves_a_live_value` 的沿链比对射程，
   而那条链只允许末尾追加；一个只有三档、且没有任何地方对它做集合运算的列，不值得为此
   扩比对。取值逐字冻结在本文件常量里，与 `docs/api.md` 无关（它不出到客户端）。

还有一条**不建通路的取舍**（口径 4）：不提供「取某人全部现役会话」的读端。理由是两条——
一条是形状（那要按 `user_id` 扫并回 `token_digest`，而摘要恰恰是为了谁也读不出来才存的），
一条与本仓既有的「不扩 `ClaimedJob`」同类：**读端一旦有了，就会有人拿它当产品面**。
「多端登录列表」真要做得连着 `password_hash` 改密即全撤一起定，属独立一格。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..base import Base
from .common import BigIntPK, TenantMixin, TimestampMixin, UTCDateTime, table_args

#: `user.password_hash` 的列宽。**它与本表的 `token_digest` 同属「凭据」这一族，因此同源在这里**：
#: 列宽是「串形能长到多少」的函数，而串形定义在 `core/credentials.py`，那一层不能反过来 import
#: 模型层（`db/models/**` 今天零 `kb.core.*` 导入，是一条没写下来但一直成立的边界）。
#: 因此这里的数值不靠 import 对齐，靠 `tests/test_core_credentials.py` 那一发钉住——
#: 它现算一条最松参数的串并断言 `len(...) <= PASSWORD_HASH_MAX_LENGTH`，
#: 改串形不改列宽（或反之）会红在那里，而不是在生产上撞 1406。
#:
#: 255 的算法：前缀 `scrypt` + 三段十进制参数（`n` 最长 5 位）+ 16 字节 salt 的 base64
#: （24 字符）+ 32~64 字节派生钥的 base64（44~88 字符）+ 四个分隔符 ≈ 140 字符，
#: 按最松的一档（`dklen=64`）留一倍余量。该列不建索引，所以只受 MySQL 列宽红线 65535 约束，
#: 规矩 18 那个「索引舒适区 12288」不适用。
PASSWORD_HASH_MAX_LENGTH = 255

#: 摘要与 CSRF 令牌的列宽都钉成 64：SHA-256 的十六进制串恰好 64 字符，
#: 而 `secrets.token_urlsafe(32)` 只有 43 字符。取宽的那个而不是「现在用得多长」——
#: 日后换摘要算法（`sha512`）或换令牌熵不该先改 DDL。
TOKEN_DIGEST_MAX_LENGTH = 64
CSRF_TOKEN_MAX_LENGTH = 64

#: `revoke_reason` 的三档，语义是「谁把它撤的」，不是「撤的时候用户是什么状态」。
#: 三档分开的代价是列，收益是事后能回答「这批人是自己走的还是被查出来的」——
#: 与 `retrieval/principals.py` 那句「已离职或停用」合并话术**不矛盾**：
#: 那句约束的是出到客户端的形状，这一列只在库里。
REVOKE_LOGOUT = "logout"
REVOKE_DEPARTED = "departed"
REVOKE_DISABLED = "disabled"
REVOKE_REASON_MAX_LENGTH = 32

#: 撤销原因的取值集合。**今天只有 `logout` 一档有写者**（`api/auth.py` 的登出端点）：
#: `departed` / `disabled` 要等步 C' 的停用端点——写停权的那一刻是一发会提交的 200，
#: 而登录期那一条是拒绝路径，落不了库（`services/auth/login.py` 模块头第四条）。
#: 三档现在就冻结在这里，是因为这一列是普通 `String` 而没有 DDL 兜着成员集合：
#: 野值不会报错，只会让「这批人是自己走的还是被查出来的」这个问题变成不可答（规矩 10）。
REVOKE_REASONS = (REVOKE_LOGOUT, REVOKE_DEPARTED, REVOKE_DISABLED)


class UserSession(TimestampMixin, TenantMixin, Base):
    """一次登录 = 一行。`token_digest` 是它唯一的对外凭据，`revoked_at` 是它唯一的死法。

    为什么是服务端会话而不是自包含令牌（JWT）：本产品刚在「撤销立刻可见」上花过本钱
    （步 R 量过真 Milvus standalone 的撤销可见性窗口，步 AC 给文档墓碑立了唯一写者），
    而自包含令牌**结构性地撤不回**——签出去的那张票在有效期内谁都召不回，
    除非再建一张吊销表，那就是一张开销更贵的本表。这里的兑现证明是
    `tests/test_api_auth.py` 那一发「登出后同一张票再打 ⇒ 401」。

    `expires_at` 与 `revoked_at` 是两条独立的下场，不合并成一列：
    自然过期是「我们不再认」，撤销是「有人主动撤」。运维要回答的是后者，
    而一个时间戳答不出这两件事的差别。

    形状照 `qa.py:QaSession`——同一族「带租户、按人取最近」的表。
    """

    __tablename__ = "user_session"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    #: 归属人。CASCADE 是判定：用户整行删除时不留悬空会话行，
    #: 而「软删的用户」走的是 `deleted_at`（行还在），因此**不会**被级联带走——
    #: 那一档由登录期与读侧的停权判据处理，不靠外键。
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("user.id", ondelete="CASCADE"), nullable=False
    )
    #: `sha256(raw_token)` 的十六进制。全表唯一：一张票只对应一行，
    #: 撞唯一键意味着随机源出了问题，那必须是 1062 而不是「登录后找到别人的会话」。
    token_digest: Mapped[str] = mapped_column(String(TOKEN_DIGEST_MAX_LENGTH), nullable=False)
    #: 同步 CSRF 令牌。与 `token_digest` 分列存：一个是「我是谁」，一个是「这确实是浏览器
    #: 自己发的」。两条判据在 logout 上是 AND，但失败的下场不同（401 与 401 但码不同），
    #: 合并成一列就没法只撤其中一半。
    csrf_token: Mapped[str] = mapped_column(String(CSRF_TOKEN_MAX_LENGTH), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    revoke_reason: Mapped[str | None] = mapped_column(String(REVOKE_REASON_MAX_LENGTH))

    __table_args__ = table_args(
        # 唯一键取**全表**而不是 `(tenant_id, token_digest)`：摘要本身就该全局唯一，
        # 而复合的那一枚会让「跨租户撞摘要」从 1062 变成两行并存——那正是必须拒的形状。
        # MySQL 不渲染约束注释（`UniqueConstraint(comment=…)` 收了但不落 DDL），
        # 所以这句话只能待在源码里。
        UniqueConstraint("token_digest", name="uq_user_session_token_digest"),
        # 这一条今天**没有查询走它**——它落在这里的理由是外键，不是读取形状：InnoDB 只在
        # 「存在以 FK 列打头的索引」时才不另建一枚单列索引，所以 `user_id` **必须打头**。
        # `tenant_id` 打头的写法功能一样、库里多一枚，会让 `rules/migrations.md`
        # 那笔「外键 31 = 11 自动 + 20 被兜住」的算术在无人改它的情况下漂一格。
        # 第三列 `id` 是给「按人取最近一条」免排序用的（id 单调，等价于按时间倒序），
        # 那一族读端属步 C'；今天它只是一枚把外键索引顺便建对的复合索引。
        # 多列索引必须显式 name=（`NAMING_CONVENTION` 的 `ix` 模板只取 column_0）。
        Index("ix_user_session_user_id_tenant_id", "user_id", "tenant_id", "id"),
    )
