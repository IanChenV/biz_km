"""`services/acl` 内部共用的入参守卫，以及授权写侧的角色闸。

为什么要单独一个文件而不是各写一份：这一层有两个入口会拿同样的坐标
（`index_state.read_acl_index_state` 读物化结果、`materialize.materialize_document_acl` 写物化
结果），两边对「tenant_id / document_id 长什么样」的判断必须**逐字相同**。分两处写迟早分叉，
而分叉的形状是「一侧收下 0、另一侧拒」——那正好绕过了谓词里的租户条件。

为什么这里的报错是 `ValidationError`（422）而 `workers/checks.py` 的是裸 `ValueError`：
worker 那几个入口只被常驻循环与 runner 调用，坏入参是我们自己的代码写错，不需要 HTTP 形状；
ACL 这一层将来会被后台 REST 直接调（改档位、加授权），「id 不是正整数」在那条路上是
**用户提交的内容**，必须是 422 而不是 500。两处都对，别互相抄。

**2026-12-13 步 Q 起这里多一件职责：角色闸。** 分界是两句话——「这个人是不是本租户的成员」归
`api/identity.py`（它在依赖里就已经判完了，端点拿到的 `ActorContext` 是既成事实），
「这个成员**够不够格改授权**」归这里。闸放服务层而不放端点：`services/acl` 是权限判定的唯一
住处（CLAUDE.md 规矩 2），三个写端点各调一次 `require_grant_admin` 就漏不了，而放端点侧则是
「新增第四个授权端点时忘写那一行」——忘写的形状是 **200 而不是 403**，零报错。

**2026-12-22 格 23 起这里是八枚闸，且第一次有一枚挡的是「让服务端起一个进程」**。
第八枚 `require_mcp_admin` 的放行集与 `_SUPER_ONLY_ROLES` **成员逐字相同而常量独立**——那是
上面那对（ops / audit）形状的第二份实例，但分叉的代价更硬：并掉常量之后，
「把 MCP 管理开给值班」会连带把**设定别人的角色**开给同一批人。逐条口径在 `_MCP_ADMIN_ROLES`。
本文件那些「与另外 N 枚同源」的句子从今天起改成不数枚数：共**五处**（四处同源句 + 一处
「比另外三枚窄」）加一枚闸就同时漂五处，而没有任何闸读它们。共享的那件事只需要说清是
`_require_role`，窄的那件事指认的是**共用 `_ADMIN_ROLES` 的那一组**而不是「其余全部」。

**2026-12-20 格 8 起这里是七枚闸，且第一次有两枚读侧闸**。第七枚 `require_ops_reader` 的放行集
成员与第六枚**逐字相同**（都是 `{auditor, super_admin}`），而它是**另一枚常量**——本格最容易被
「顺手合并」的一项，且合并时没有任何机器读数会红。理由与上面那半句对称：
**今天给同一批人看，不等于这两件事是同一件**。审计账是「这个人干过什么」（ip、登录时刻、
工具参数摘要——对**个体行为**的证据），运维指标是「这台系统现在怎么样」（队列积压、滞留作业、
降级码分布——对**系统状态**的读数）。哪一天要单独收窄其中一件（例如审计只留给合规、
运维开放给值班 SRE），共用常量会让另一件一起动。逐条口径写在 `_OPS_READER_ROLES` 上。

**2026-12-20 格 4 起这里是六枚闸，且第一次有一枚不为管理面**（多出 `require_audit_reader`，
随审计读端落）。前五枚共用 `_ADMIN_ROLES` 或它的更窄子集，判的都是「能不能**改**东西」；
第六枚的放行集是 `{auditor, super_admin}`——**含一个不能改任何东西的角色，
排掉一个能改很多东西的角色**。所以从这一枚起，「不在 `_ADMIN_ROLES` 里」不再等于
「填进 `user.role` 不改变任何判定」：`auditor` 第一次有了实效，而 `_ADMIN_ROLES` 那一段
「共用要显式」的论证需要它的另一半——**不共用同样是显式的**：两套放行集各管一种能力
（改东西 / 看行踪），混进一枚就再也没法单独收窄其中一件。
这条不对称的连带写在 `require_audit_reader` 函数头与 `rules/acl.md`：既有测试表里躺着一条
隐含假设「auditor 在所有闸上都是那个不够格的人」，放行它的真实成本不在新端点，
而在把那条假设改成显式的按闸取样。

**2026-12-17 步 A 起这里是五枚闸**（多出 `require_knowledge_base_admin`，随知识库写端落）。
「四枚」是 2026-12-16 步 C' 的读数，那一段论证原样留在下面，因为它讲的是**加闸时的分叉形状**，
与枚数无关；改枚数不改论证。加第五枚仍然是「传一套 allowed + message + gate」而不是复制判定，
而这一枚带来一条此前没被写过的事实：`_require_role` 里那条 `select` 是**判定读**的唯一住处，
`services/roster/users.py` 另有若干条读同一列的**展示/比较读**——两者语义不同，不合并，
分界写在 `_require_role` 函数头。

**2026-12-16 步 C' 起这里是四枚闸，角色读仍然只有一份。** 新增的两枚是 `require_roster_admin`
（名册写端）与 `require_role_admin`（设定角色那一族，放行集**比共用 `_ADMIN_ROLES`
的那几枚窄**——只有 `super_admin`）。
「四枚闸、一份角色读」在这一步比在步 AC 时更承重：名册写端是**第一次有人有资格写 `user.role`**，
若那里再长出一份自己的判定，就成了「改角色的那处不看脏值、看角色的那处看」这种两引擎分叉的形状
（规矩 11 的脏值两种坏法在两份判据上会各自坏一次）。下面 `_NOT_*_MESSAGE` 那几枚常量各自说清
「为什么这一枚的话术不能顶替另一枚」。

**2026-12-14 步 AC 起这里有两枚闸，但角色读只有一份。**（当时是两枚，2026-12-16 起是四枚；
这段保留是因为它讲的是**加第二枚时的那次分叉**，与枚数无关。）
`require_document_admin` 是软删那枚端点的闸：放行集与授权端点相同，**话术不同**——
删文档的人听到「无权修改文档授权」是把两件事顶成一件
（规矩 10 在话术这一面的形状）。抽出来的内部件叫 `_require_role`，窄列 + 自己 `UserRole(...)`
那段判定**全仓只有这一处**：复制成两份就是两个真值来源，而这两份不会同时变红——改了 A 忘了 B，
表现是「同一句脏值在授权侧 403、在删除侧 500」，要两枚端点各撞一次才看得见。
两枚闸传的是**同一枚常量** `_ADMIN_ROLES` 而不是各写一份字面量，理由同向：今天它们确实同集，
真要分叉（`dept_admin` 那条范围判定落地时就会）得改这枚常量，那是一次显式的、要过 review 的
扩权动作，而不是「顺手把另一枚的集合改一改」。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import String, cast, select

from kb.core.errors import PermissionDeniedError, ValidationError
from kb.db.models import User
from kb.db.models.common import BIGINT_SIGNED_MAX
from kb.db.models.enums import UserRole

if TYPE_CHECKING:
    from sqlalchemy.orm import Session


def positive_id(value: object, *, name: str) -> None:
    """租户 id、文档 id、主体 id 只可能是已落库的正整数，且不超过 BIGINT 上限。

    `bool` 单独挡：它是 `int` 的子类，不挡就会把 `tenant_id=True` 安静当成租户 1——
    而这一层的谓词靠 `tenant_id` 做隔离，猜错租户不是报错而是读到别人的授权。
    与 `principals.principal_ref`、`workers/handlers.py:require_job_id` 同一口径。

    **上界也在这里判，不只判「正」。** 理由是 2026-12-13 实测的那条反直觉形状：越界的 id
    在 SQLite 绑定参数期就抛 `OverflowError`（从 `cursor.execute`，不在 `AppError` 映射表里
    ⇒ 用户侧 500），真 MySQL 上是哪种下场仍未验。HTTP 侧那一层（`api/acl.py` 的 `le=`、
    `api/fields.py:RequestId`、`api/identity.py:_identity_value`）挡的是**这次请求**，挡不住
    服务层的直调方（本轮步 C' 的名册写端、运维脚本都绕过 pydantic；2026-12-15 之前这里点名的是
    「P7 通讯录回调」，那一族随三家 IM 整族作废）。上界的唯一真值住在
    `db/models/common.py:BIGINT_SIGNED_MAX`，此处只 import 不另写常数。
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{name} 应为整数，收到 {type(value).__name__}")
    if value <= 0:
        raise ValidationError(f"{name} 必须为正整数，收到 {value}")
    if value > BIGINT_SIGNED_MAX:
        raise ValidationError(f"{name} 超出 id 的取值范围")


#: 四枚闸共用的放行角色（授权、删除、名册、知识库；`require_role_admin` 读的是更窄的
#: `_SUPER_ONLY_ROLES`，不与这里共用）。**`dept_admin` 刻意不在这里**：
#: 它的语义是「只管本部门那份」，需要一条「这篇文档归哪个部门」的范围判定，
#: 而闸手里只有「调用者是谁」。放行它等于把部门管理员
#: 直接升成全局管理员——那是**扩权**，且是放行时看不出、只有越权事后才看得见的那一种。
#: 范围判定属下一轮，已写进 `.claude/rules/acl.md` 的未收口项。
#:
#: `auditor` 同理不在：它的语义是「读审计」，从没承诺过能改授权或删文档。
#: **2026-12-20 格 4 起这句话有了另一半**：`auditor` 第一次真有一枚闸读它
#: （`_AUDIT_READER_ROLES`，本文件第一枚**不属于管理面**的放行集）。所以「不在 `_ADMIN_ROLES`
#: 里」从今天起不再等于「这个角色填进 `user.role` 不改变任何判定」——它等于「你能进审计页，
#: 进不了别的」。两个方向都是裁决：把 `auditor` 并进这里是扩权（读账本的人拿到了改账本的资格），
#: 把 `kb_admin` 并进那一枚同样是（**能改东西与能看所有人的 ip / 登录时刻 / 工具轨迹是两件事**）。
#:
#: **名字不带闸名是有意的**：它今天被四枚闸共读，命名成 `_GRANT_ADMIN_ROLES` 会让「删除侧也读它」
#: 看着像串用，于是下一个人更可能复制一份自己的集合出来——那正是本文件要挡的那两个真值来源。
#: 共用的那几枚真要分叉时，改这枚常量是一次显式的扩权动作（会同时改到三枚端点，过一次 review），
#: 而不是「顺手把另一枚的集合改一改」。**2026-12-16 步 C' 把这一枚的读者从两枚抬到三枚时，
#: 名册侧是被并进 `_ADMIN_ROLES` 而不是新立一枚**——那正是一次该被看见的扩权决定：
#: 能改授权的人=能改名册的人，本产品的答案是没有差异，所以共用；有差异那天改这里。
_ADMIN_ROLES: frozenset[UserRole] = frozenset({UserRole.KB_ADMIN, UserRole.SUPER_ADMIN})

#: 闸内三种失败共用一句话（本文件今天有**八枚话术**：授权、删除、名册、角色、
#: 知识库、审计、运维、MCP，而三种 `reason` 词汇八枚共用——分开报的是
#: 「对客户端说了什么」，不是「我们知道什么」）。
#: 「查无此人」与「角色不够」与「角色列里躺着读不懂的值」若是三种话术，
#: 调用方就能拿响应文案**枚举租户内的角色分布**——那与本轮刻意挡住的
#: 可枚举性同形（`api/identity.py` 定案 5 把「跨租户」与「不存在」并成同句是同一条理由）。
#: 真正的区分只进 `detail`，走 `register_error_handlers` 那句 `logger.warning`
#: 与 worker 侧的 `last_error`（规矩 10：不静默，但对运维可见与对客户端可见是两件事）。
#:
#: **这一句与身份层那句不同**（`用户不存在或不属于当前租户`），别把它读成「与身份层四种下场同句」：
#: 身份层先跑，已保证这个人属于本租户且未停权未软删，所以经 HTTP 只有 `insufficient_role` 与
#: 脏 `user.role` 的 `unrecognized_role` 两支可达，`unknown_user` 是给不走 `ActorDep` 的调用方
#: （本轮步 C' 的名册写端、步 D' 的 `processes/bootstrap.py`、运维脚本）留的——2026-12-15 之前
#: 这里点名的是「P7 回调」，回调一族随三家 IM 整族作废，而「有人绕过 `ActorDep` 直调」这个形状没变。
#: 两族分开报是刻意的——「你是不是本租户的人」与「你够不够格」是两件事，
#: 合成一句运维就分不清该加人还是该改角色。不可枚举性靠的是**闸内同句** + **闸排在文档读之前**
#: 这个次序，不靠与身份层同句。用例：`tests/test_api_acl.py` 的
#: `test_the_gate_answers_before_the_document_exists` 与 `test_missing_identity_is_401_...`。
_NOT_GRANT_ADMIN_MESSAGE = "该用户无权修改文档授权"

#: 删除侧的话术。**它与上面那句不是一句**，而各枚闸共用同一套 `detail.reason` 词汇——
#: 分开的是「对客户端说了什么」，不是「我们自己知道什么」。把「无权修改文档授权」回给一个想删
#: 文档的人，运维会去翻 `acl_grant` 表并在那里找不到原因（规矩 10：话术互相顶替与静默同族）。
#: 反过来若不新造 reason 名，是因为 `unknown_user` / `insufficient_role` / `unrecognized_role`
#: 三种成因在各枚闸上确实是同一件事；两套词汇只会让不可枚举性多维护一份对照表。
#: （本句写于只有两枚闸的 2026-12-14，判据到 2026-12-16 的四枚仍然成立，所以改的是枚数不是论证。）
_NOT_DOCUMENT_ADMIN_MESSAGE = "该用户无权删除文档"


def require_grant_admin(session: Session, *, tenant_id: int, user_id: int) -> None:
    """这个人有没有资格改某篇文档的授权。没有则 403。

    判定本体住在 `_require_role`——窄列怎么读、为什么先过 `positive_id`、三种失败为什么同句、
    与身份层怎么分工，逐条写在那一处。这一枚只带自己的放行集与话术；删除侧的姊妹闸见
    `require_document_admin`，它读的是同一个角色来源。
    """
    _require_role(
        session,
        tenant_id=tenant_id,
        user_id=user_id,
        allowed=_ADMIN_ROLES,
        message=_NOT_GRANT_ADMIN_MESSAGE,
        gate="grant_admin",
    )


def require_document_admin(session: Session, *, tenant_id: int, user_id: int) -> None:
    """这个人有没有资格软删一篇文档。没有则 403。

    **它是 `require_grant_admin` 的姊妹，不是它的别名**：放行集相同、内部角色读相同（同一枚
    `_ADMIN_ROLES`、同一个 `_require_role`），只有话术不同。为什么不复用那枚闸、以及为什么
    各枚闸背后只有一份角色读，理由在模块 docstring。

    为什么删除设闸而详情/列表不设——**这条不对称是判定，不是漏了**：用户裁的是读端可见性 =
    租户边界；删除的动作面比「读到一篇文档的元数据」大得多，它冻结导入链路、把本篇仍 pending 的
    作业判死、让这篇文档在**引用层**立刻引不出（`retrieval/citations_rows.live_titles` 的
    `deleted_at IS NULL`，`/v1/search` 的命中一律过 `load_citations`，所以那句话在替身级就可证。
    **索引侧的行不动**——`removal.py` 口径四写清了它证的是引用层谓词而不是索引删除），
    且今天没有撤销端点（回收站属后续轮）。日后若把角色闸也加到读端，
    要连带回答「上传者为什么读不到自己那篇」并改 `docs/api.md` 的可达码表，那是另一个裁决。

    **调用点必须排在任何 document 读之前**：非管理员拿一个不存在的 `document_id` 要得到 403 而不是
    404。这是全仓第一处刻意让「软删」与「不存在」在 HTTP 面上分叉的端点（详情把两者并成同一句
    404），所以那道闸同时是**分叉的前置条件**——读排在前头时，404 与 403 的先后本身就在报告
    「这篇存在」，把不可枚举性从写侧让渡了出去。
    """
    _require_role(
        session,
        tenant_id=tenant_id,
        user_id=user_id,
        allowed=_ADMIN_ROLES,
        message=_NOT_DOCUMENT_ADMIN_MESSAGE,
        gate="document_admin",
    )


#: 名册侧的话术。**它是第三枚闸，不是前两枚的别名**：放行集与授权、删除完全相同
#: （同一枚 `_ADMIN_ROLES`、同一个 `_require_role`），只有话术不同。理由是规矩 10 在话术这一面
#: 的形状——把「该用户无权修改文档授权」回给一个想建部门的人，运维会去翻 `acl_grant`
#: 并在那里找不到原因（名册写端不写 `acl_grant`，见 `rules/acl.md`）。
#:
#: **2026-12-16 步 C' 起本文件有四枚闸**（`grant_admin` / `document_admin` / `roster_admin` /
#: `role_admin`），2026-12-17 步 A 起是**五枚**（多出 `knowledge_base_admin`）。
#: 加第三枚而不是让名册端点复用 `require_grant_admin`，与步 AC 加第二枚时
#: 是同一条理由：闸的名字是给日志的（`_refused` 的 `gate` 进 `detail`，而那句 `logger.warning`
#: **不打 message**），顶用别的名就是让排查的人认错门。
_NOT_ROSTER_ADMIN_MESSAGE = "该用户无权修改名册"

#: 设定角色那一族的放行集**比另外四枚窄一档**：只有 `super_admin`。
#: 判据不是「`kb_admin` 级别不够」这种排序直觉，是一条具体的越权通路——
#: `kb_admin` 若能改 `user.role`，他就能把自己升成 `super_admin`（没有更高层拦他），
#: 也能把同事升成 `kb_admin` 从而间接扩宽 `_ADMIN_ROLES` 的实际覆盖人群。
#: **「管理员能改管理员」在这套角色表上没有天花板**，所以那一格必须另设一枚闸，
#: 而不是复用 `require_roster_admin`：复用即放行。
#:
#: `dept_admin` 同样不在放行集里，且理由与 `_ADMIN_ROLES` 那条注释同向——它的语义是
#: 「只管本部门那份」，而 `user.role` 不是部门范围内的东西。
_SUPER_ONLY_ROLES: frozenset[UserRole] = frozenset({UserRole.SUPER_ADMIN})

#: 角色侧的话术。它与名册那句**不是一句**：同一个 `kb_admin` 能改部门树、能建号，
#: 但改不了任何人的角色。合成一句就看不出「这一发是被哪一层挡的」。
_NOT_ROLE_ADMIN_MESSAGE = "该用户无权设定角色"


def require_roster_admin(session: Session, *, tenant_id: int, user_id: int) -> None:
    """这个人有没有资格改名册（部门树、用户行、成员关系）。没有则 403。

    判定本体住在 `_require_role`，与其余各枚同源：窄列怎么读、为什么先过 `positive_id`、
    闸内三种失败为什么同句，逐条写在那一处，这里只带自己的放行集与话术。

    **调用点必须排在任何名册读之前**，与 `require_document_admin` 那条「闸排在文档读之前」
    同形：非管理员拿一个不存在的 `department_id` 要得到 403 而不是 404——否则
    「这个 id 在不在」就成了一条不需要权限的探针。
    """
    _require_role(
        session,
        tenant_id=tenant_id,
        user_id=user_id,
        allowed=_ADMIN_ROLES,
        message=_NOT_ROSTER_ADMIN_MESSAGE,
        gate="roster_admin",
    )


def require_role_admin(session: Session, *, tenant_id: int, user_id: int) -> None:
    """这个人有没有资格**设定别人的角色**。没有则 403。

    放行集是 `_SUPER_ONLY_ROLES`，比另外四枚窄一档，理由逐字写在上面那枚常量的注释里
    （一句话：`kb_admin` 能改角色就能自我升格，这套角色表上没有天花板）。

    **只有这次写真的动了角色时才调它。** 这条次序是承重的：一份只改 `display_name` 的请求
    若也过这道闸，`kb_admin` 就连改名都做不了，而那是把「不设角色」与「把角色设成当前值」
    **两种不同的动作**折成一种。判据在 `services/roster/users.py`，不在这里。

    这一枚的调用条件在 2026-12-16 步 C' 落代码时**换过一次形状**，原文写的是「按客户端有没有
    提交 `role` 那一格说话」，并因此点名 `"role": null` 与不传该键是同一条通路。那个形状的前题
    是端点做 `PATCH`，而名册端点最后落的是 **PUT 全量替换**（理由见 `users.py` 模块头条口径二：
    本仓端点不建 pydantic 请求模型，「键在不在」这个信息根本拿不到）。于是判据从「键的出现」
    换成「**提交值与库里前态不相等**」，它比原口径强在两处：重放同一发 PUT 不再每发都过闸，
    而库里那一行是脏角色时它仍然过闸（fail-closed，方向写在 `users.py` 的 `update_user`）。
    另外补一格原文没有覆盖的通路：**建号也算设定角色**，非默认档同样过这道闸
    （`users.py:_gate_role_change`）——否则 `kb_admin` 可以经「建一个 super_admin」绕开这里。
    """
    _require_role(
        session,
        tenant_id=tenant_id,
        user_id=user_id,
        allowed=_SUPER_ONLY_ROLES,
        message=_NOT_ROLE_ADMIN_MESSAGE,
        gate="role_admin",
    )


#: 知识库侧的话术。**它是第五枚闸**：放行集与授权、删除、名册相同（同一枚 `_ADMIN_ROLES`、
#: 同一个 `_require_role`），只有话术与 `gate` 名不同。2026-12-17 步 A 随 `api/knowledge_bases.py`
#: 落——那四枚端点是本包第一次有人问「谁能建库、谁能归档」。
#:
#: 为什么不复用 `require_roster_admin`：闸名进 `detail.gate`，而那句 `logger.warning`
#: **不打 message**（`core/errors.py`）。把建库的被拒记成「无权修改名册」，排查的人就去翻
#: `department` 与 `user` 表，而那一发从未碰过它们（规矩 10 在话术这一面的形状）。
_NOT_KB_ADMIN_MESSAGE = "该用户无权修改知识库"


def require_knowledge_base_admin(session: Session, *, tenant_id: int, user_id: int) -> None:
    """这个人有没有资格建知识库、改名或归档。没有则 403。

    判定本体住在 `_require_role`，与其余各枚同源：窄列怎么读、为什么先过 `positive_id`、
    闸内三种失败为什么同句，逐条写在那一处，这里只带自己的放行集与话术。

    **读端不设闸**，与三枚名册读端同形：`knowledge_base` 行的存在性不构成越权通路，
    而「这个人能看到哪些库」的答案在 `services/acl` 的主体集里，不在角色上。
    写端设闸的理由与 `require_document_admin` 同向——归档一篇库会让库里所有文档
    停止接受新上传（`services/ingest/intake.py:_require_writable_kb` 那一支 409），
    动作面比读到一行元数据大得多。

    **调用点必须排在任何库读之前**：非管理员拿一个不存在的 `kb_id` 要得到 403 而不是 404，
    否则「这个 id 在不在」成了一条不需要权限的探针（同 `require_roster_admin` 那条）。
    """
    _require_role(
        session,
        tenant_id=tenant_id,
        user_id=user_id,
        allowed=_ADMIN_ROLES,
        message=_NOT_KB_ADMIN_MESSAGE,
        gate="knowledge_base_admin",
    )


#: 审计读侧的放行集。**这是本文件第一枚不为管理面的集合**，且它与 `_ADMIN_ROLES` **互不包含**：
#: 多一档 `auditor`（能看行踪而不能改东西），少一档 `kb_admin`（能改东西而不能看行踪）。
#: 共同成员只有 `super_admin`，那个交集由 `test_the_audit_reader_set_is_exactly_the_two_audit_roles`
#: （`tests/test_acl_role_gates.py`）钉成一枚。写成子集或超集都是假的——那两种形状各自对应
#: 一次真能发生的扩权（并 `auditor` 进管理面 / 并 `kb_admin` 进读侧）。
#:
#: 摘 `kb_admin` 不是漏：`_ADMIN_ROLES` 那四枚闸管的是「改授权、删文档、改名册、建库」，
#: 全是写侧；审计行里躺着的是**所有人的登录 ip、user_agent、登录时刻，以及每次工具调用的参数摘要**。
#: 一个能建档能归档的人没有理由默认拿到这一份。「能改东西」与「能看所有人的行踪」是两种能力，
#: 混在一枚集合里就再也没法单独收窄其中一件（而本文件上面那句「名字不带闸名是有意的」讲的是
#: **共用要显式**，此处不共用同样是显式的：真要让 `kb_admin` 也能读审计，改的是这一枚常量，
#: 那一次改动不会顺带影响任何写侧端点）。
#:
#: `dept_admin` 不在：与 `_ADMIN_ROLES` 同一条理由——它的语义是部门范围内，而 `audit_log`
#: 没有部门列（判据 `command grep -cE "dept|department" src/kb/db/models/audit.py` → **0**，
#: **必须带 `-E`**：不带时 `|` 在 ugrep 与 GNU grep 上都是字面量，那条会「因为没在找而返回空」
#: 而不是「因为没找到而返回空」——同一条命令两种空法，读数一样），
#: 「只看本部门产生的审计行」在这张表的形状上**根本表达不出来**，不是暂缺判定而是缺列。
#: 部门维度的审计属另一格，代价是 `audit_log` 加列 + 迁移 0002 至 0007 那条双流 DDL 对拍重算。
_AUDIT_READER_ROLES: frozenset[UserRole] = frozenset({UserRole.AUDITOR, UserRole.SUPER_ADMIN})

#: 审计侧的话术。**它是第六枚闸，不是前五枚的别名**：闸名进 `detail.gate` 而那句
#: `logger.warning` 不打 message（`core/errors.py`），把审计页的被拒记成「无权修改知识库」，
#: 排查的人就去翻 `knowledge_base` 表，而那一发从未碰过它（规矩 10 在话术这一面的形状）。
#: 与名册、角色那两枚分开的话术同一条理由。
#:
#: **不新增 `detail.reason` 词汇**：`unknown_user` / `insufficient_role` / `unrecognized_role`
#: 三种成因在本枚闸上与其余五枚确实是同一件事，两套词汇只会让不可枚举性多维护一份对照表。
#: 两个数（三个词、一处 detail 构造点）都由 `tests/test_acl_role_gates.py` 里那发
#: `test_the_refusal_vocabulary_has_one_construction_site_and_three_words` 按 AST 数。
#: **不在这里复举 grep 模式**：本条初稿写过两条文本判据，两条各自被自己否证——
#: 注释正文里写出了被数的那个形状，于是判据抓到了它自己要排除的东西（一次数成 2、一次仍数成 2，
#: 而真值分别是 3 与 1）。规矩 25 那条「复扫用的散文自己不许举一个被排除的形状」讲的是复扫，
#: 同一个坑在**计数判据**上一模一样，且更阴：数对不上时人倾向改代码而不是改判据。
#: 换成 AST 锚之后这一格不再有「复跑对不上」的形状——数的是节点，注释写什么都抓不到。
#:
#: 八枚闸共用这一套词：**枚数涨而这两个数不动**就是「没造第二个真值来源」的机器读数。
_NOT_AUDIT_READER_MESSAGE = "该用户无权查看审计记录"


def require_audit_reader(session: Session, *, tenant_id: int, user_id: int) -> None:
    """这个人有没有资格读**全租户**的审计记录。没有则 403。

    判定本体住在 `_require_role`，与其余各枚同源：窄列怎么读、为什么先过 `positive_id`、
    闸内三种失败为什么同句，逐条写在那一处，这里只带自己的放行集与话术。

    **它是本包第一枚「读侧」角色闸**，而这条不对称要连理由一起留：`rules/acl.md` 从步 Q 起
    就写着「角色闸住服务层不住端点」，而同一节里知识库那枚闸的 docstring 写着「读端不设闸」。
    两者不矛盾——那里说的是「**能看到哪些资源**」的读端（答案在主体集里，不在角色上），
    本枚说的是「**能看到别人的行踪**」的读端。前者的越权通路靠租户边界挡得住，
    后者挡不住：`audit_log` 一行按 `(tenant_id, created_at)` 存全租户所有人的动作，
    租户边界只保证读不到别的租户，**不保证读不到本租户里比自己高的人**。
    所以这一枚必须有，且必须有读者（此前 `audit_log` 在 `src/` 真·零读端，
    而 `auditor` 真·零实效——两者是同缺一个出口的两面）。

    **调用点必须排在任何审计读之前**，与 `require_document_admin` 那条同形：
    不够格的人拿一个不存在的 `request_id` 要得到 403 而不是「空列表」——
    否则「这个请求 id 在不在」成了一条不需要权限的探针。审计面的详情端点尤其：
    它的空结果本身是合法答案（一次请求可以零工具账），不能拿空列表当存在性回答。
    """
    _require_role(
        session,
        tenant_id=tenant_id,
        user_id=user_id,
        allowed=_AUDIT_READER_ROLES,
        message=_NOT_AUDIT_READER_MESSAGE,
        gate="audit_reader",
    )


#: 运维读侧的放行集。**它是第七枚闸的集合，成员与 `_AUDIT_READER_ROLES` 今天逐字相同**——
#: 而这是一枚**独立常量**，不是那枚的别名。两件事必须分开说，因为它们各自的坏法不同：
#: - **为什么不同名**：审计账交的是「这个人干过什么」（ip、登录时刻、工具参数摘要——对**个体行为**
#:   的证据），运维指标交的是「这台系统现在怎么样」（队列积压、滞留作业、降级码分布、token 估算——
#:   对**系统状态**的读数）。敏感点不在同一处：前者怕的是把同事的行踪交给不该看的人，
#:   后者怕的是把租户级的规模与失败面摊给不该看的人。「能看证据」与「能看运营账」是两种能力。
#: - **为什么今天同集还要独立**：共用常量在下一次收窄时会**连带**——「审计只留给合规、
#:   运维开放给值班」这种改动若走同一枚集合，改一处就是改两处，而第二处不会有人审。
#:   本文件上面那句「共用要显式」与第六枚那条「不共用同样是显式的」在这里同时生效。
#:   所以锚不是「两枚集合相等」（那会把上面那次收窄钉成红），而是三格：字面值各钉一次、
#:   **两枚常量不是同一个对象**一次（挡「顺手写成 `_OPS_READER_ROLES = _AUDIT_READER_ROLES`」——
#:   那种写法成员逐字相同、语义已经合并，而它不会让任何一条成员断言变红）、
#:   与 `_ADMIN_ROLES` 的交集恰为 `super_admin` 一次。
#: `kb_admin` 不在：与第六枚同一条理由。「能建档能归档」不推出「能看全租户的队列积压与降级分布」。
#: `dept_admin` 不在：`ingest_job` / `audit_log` / `qa_message` 三张表**都没有部门列**，
#: 「只看本部门那份」在这几枚聚合的形状上表达不出来——缺的是列不是判定（与第六枚那条同族）。
_OPS_READER_ROLES: frozenset[UserRole] = frozenset({UserRole.AUDITOR, UserRole.SUPER_ADMIN})

#: 运维侧的话术。**它是第七枚闸**：内部读相同（同一个 `_require_role`）、成员今天与第六枚相同，
#: 只有话术与 `gate` 名不同。为什么成员相同还要新造一句：闸名进 `detail.gate` 而那句
#: `logger.warning` **不打 message**（`core/errors.py`），但 message 会进响应体——把
#: 「该用户无权查看审计记录」回给一个打运维出口的人，他会去翻 `audit_log`，
#: 而这一发**真的**读过八张表，`audit_log` 只是其中之一（规矩 10 在话术这一面的形状）。
#: 不新增 `detail.reason` 词汇：三种成因在本枚闸上与其余各枚是同一件事，那两个数由
#: `tests/test_acl_role_gates.py` 按 AST 数（本文件不复举判据命令，那条「计数判据自污染」的
#: 教训写在 `_NOT_AUDIT_READER_MESSAGE` 的注释里）。
_NOT_OPS_READER_MESSAGE = "该用户无权查看运维指标"


def require_ops_reader(session: Session, *, tenant_id: int, user_id: int) -> None:
    """这个人有没有资格读**全租户**的运维指标。没有则 403。

    判定本体住在 `_require_role`，与其余各枚同源：窄列怎么读、为什么先过 `positive_id`、
    闸内三种失败为什么同句，逐条写在那一处，这里只带自己的放行集与话术。

    **它是第二枚读侧角色闸，且挡的是同一类东西**：`rules/acl.md` 从步 Q 起写着「角色闸住服务层
    不住端点」，而知识库那枚闸写着「读端不设闸」——两者不矛盾，因为后者判的是「能看到哪些资源」
    （答案在主体集里，不在角色上）。本枚与审计那枚判的是「能不能看到**聚合之后**的账面」：
    租户边界只保证读不到别的租户，**不保证一个普通成员不该看到全租户的作业积压、滞留时长、
    上游降级码分布**。这些数在单篇文档的可见性模型里根本没有对应物——它们是租户级的。

    **调用点必须排在任何聚合读之前**，与 `require_audit_reader` 同形：不够格的人打这枚端点
    要得到 403 且**八张表一次都没被读**。这一格在本通路上尤其承重，因为运维出口打的是
    八张表的聚合读，漏接线的形状不是「多返回一格数据」而是「把整个租户的运营账交给一个 member」——
    而它报 200，零痕迹。判据在 `tests/test_api_ops_metrics.py`。
    """
    _require_role(
        session,
        tenant_id=tenant_id,
        user_id=user_id,
        allowed=_OPS_READER_ROLES,
        message=_NOT_OPS_READER_MESSAGE,
        gate="ops_reader",
    )


#: MCP 管理侧的放行集。**它是第八枚闸的集合，成员与 `_SUPER_ONLY_ROLES` 今天逐字相同**——
#: 而这是一枚**独立常量**，不是那枚的别名。上面 `_OPS_READER_ROLES` 那一段讲过同一种形状
#: （「共享判定而不共享裁决」），此处是它的**第二份实例**，而分叉的代价更硬，理由要分三层写：
#:
#: - **这一枚挡的东西与前面七枚不同轴**。前七枚挡的是「读别人的数据」或「改本租户的数据」；
#:   MCP 管理面的第二枚端点（一发探针）会让**服务端按配置里的 `command` 起一个子进程**、
#:   带着 `env` 那批值去连一条外部通路。那是本包第一次用角色闸挡一件「由配置驱动的进程启动」——
#:   命令本身来自 `Settings`（运维写、不进请求体、不落库），所以风险不是注入，
#:   而是**谁能看见并驱动它**。
#: - **为什么不放 `kb_admin`**：知识库 / 名册 / 授权那几枚面管的都是**本租户内**的数据，
#:   而 MCP 的 server 声明与 allowlist 是**部署级**配置——一次改动影响该进程服务的
#:   **全部租户**的问答，
#:   allowlist 决定「远端工具能不能进模型的上下文」。把「改本租户数据」与「改全体租户查询时会连的
#:   外部进程」交给同一批人，是本仓第一次让一个租户内的角色拿到租户级开关。
#: - **为什么成员相同还要独立常量**：并掉之后，「把 MCP 管理开放给值班 SRE」这一次正当的
#:   放宽会连带把**设定别人的角色**开给同一批人——而 `_SUPER_ONLY_ROLES` 存在的唯一理由
#:   就是「`kb_admin` 能改角色就能自我升格，这套角色表上没有天花板」。两对同成员常量里，
#:   这是第一对**合并即开出一条升格通路**的，所以锚 `is not` 而不是锚成员。
#: `auditor` 不在：它能看证据与运营账，不能驱动进程。`dept_admin` 不在：同前七枚那条
#: ——它的语义是部门范围内，而这三张面（配置、连通性、allowlist 生效性）根本没有部门维度。
_MCP_ADMIN_ROLES: frozenset[UserRole] = frozenset({UserRole.SUPER_ADMIN})

#: MCP 侧的话术。**它是第八枚闸**：内部读相同（同一个 `_require_role`）、成员今天与角色那枚相同，
#: 只有话术与 `gate` 名不同。为什么成员相同还要新造一句：message 会进响应体
#: （`core/errors.py`），把「该用户无权设定角色」回给一个打 MCP 管理面的人，
#: 他会去翻 `user.role` 与名册端点，而那一发从未碰过它们（规矩 10 在话术这一面的形状）。
#: `gate` 串写 `mcp_admin` 而不是 `mcp`：与其余各枚同形（动词/宾语说得清是哪一面），
#: 且 `knowledge_base_admin` 那课的教训是**闸名不许撞 `UserRole` 的取值**——这里没有那枚角色，
#: 但留一个短名会让下一枚「MCP 写侧闸」没地方放。
#: 不新增 `detail.reason` 词汇：三种成因在本枚闸上与其余各枚是同一件事，那两个数由
#: `tests/test_acl_role_gates.py` 按 AST 数（判据不复举在此，见 `_NOT_AUDIT_READER_MESSAGE`
#: 那段「计数判据自污染」的教训）。
_NOT_MCP_ADMIN_MESSAGE = "该用户无权管理 MCP 服务"


def require_mcp_admin(session: Session, *, tenant_id: int, user_id: int) -> None:
    """这个人有没有资格看 MCP 配置与连通性、以及手点一发探针。没有则 403。

    判定本体住在 `_require_role`，与其余各枚同源：窄列怎么读、为什么先过 `positive_id`、
    闸内三种失败为什么同句，逐条写在那一处，这里只带自己的放行集与话术。

    **它同时罩住两枚端点**（列表读端与探针写端），这是刻意的而不是省事：读端交回的是
    server 名、`command`、`args`、**env 的键名**（值永不回显，判据在 `services/mcp/servers.py`）
    与「哪行 allowlist 没生效」——那份账面已经把「这套部署连到哪儿、打算放行什么」说完了，
    与探针那一发的敏感度是同一档。分开放行集要先把「谁能看见 env 键名」这一格单独裁一次，
    而它今天没有答案（在册，见 `rules/agent.md`）。

    **调用点必须排在任何账读与任何子进程之前**，与 `require_ops_reader` 那条同形：
    不够格的人打这两枚端点要得到 403，且**一次会话都没开、一台账都没被读**。
    漏接线的形状是 200 而不是 403（零痕迹），而那 200 里躺着一条能让服务端起进程的配置摘要。
    判据在 `tests/test_api_mcp.py`。
    """
    _require_role(
        session,
        tenant_id=tenant_id,
        user_id=user_id,
        allowed=_MCP_ADMIN_ROLES,
        message=_NOT_MCP_ADMIN_MESSAGE,
        gate="mcp_admin",
    )


def _require_role(
    session: Session,
    *,
    tenant_id: int,
    user_id: int,
    allowed: frozenset[UserRole],
    message: str,
    gate: str,
) -> None:
    """八枚角色闸共用的那一次角色读。

    枚数沿革：两枚（步 AC 加删除侧）→ 四枚（2026-12-16 步 C' 加名册侧与角色侧）
    → 五枚（2026-12-17 步 A 加知识库侧）→ 六枚（2026-12-20 格 4 加审计读侧，
    **第一次不为管理面**）→ 七枚（2026-12-20 格 8 加运维读侧，
    **第一次有两枚集合成员相同而常量分开**——那正是「本函数只认 `allowed` 不认集合身份」
    这一形状的第一次兑现：闸与闸之间共享的是**判定**，不是**裁决**）
    → 八枚（2026-12-22 格 23 加 MCP 管理侧，那形状的**第二份实例**，
    而分叉代价换成了一条自我升格通路，理由在 `_MCP_ADMIN_ROLES`）。

    **承重的不是枚数，是「本文件只有一条 `select`」**——`tests/test_acl_role_gates.py`
    按 AST 钉的就是这一条，而它的名字说的是「判定读」不是「所有读」。
    `services/roster/users.py` 另有五条读同一列的语句（判据
    `grep -c "cast(User.role" src/kb/services/roster/users.py`；2026-12-17 步 A 现量 4
    ——`list_users` 的回显、`resolve_user` 的写前快照、`_find_username` 的撞名预检、
    `_live_super_admin_ids` 那条谓词各一处；同日步 A-4 加到 **5**，第五处是新增的
    `read_actor_facts`，分解逐条点名在 `users.py` 口径九，那条判据在 users.py 里写的是
    **字符类形式** `cast(User[.]role`，为的是让判据不数到自己那条 docstring——本仓「判据自污染」
    又一发），
    语义都不是「站在这道闸前他够不够格」，两种坏法因此不同：判定读遇到脏值必须 fail-closed 换 403，
    回显读遇到脏值该把它照原样交出去（不然运维看不见自己塞进去的是什么）。
    把回显并进这里会让闸长出「替界面回答他是谁」这个它没有的职责——所以
    `api/whoami.py` 那两格展示字段**不走这里**。上面那句「它们等的是 `users.py` 里一枚还没写出来的
    `read_actor_facts`」到 2026-12-17 步 A-4 兑现：那枚函数已在，whoami 从此有 `SessionDep`
    并回显 `role` / `display_name`（判据 `grep -c '"role":' src/kb/api/whoami.py` 现量 1，
    旧那句「`grep -c "role" src/kb/api/whoami.py` 现量 0」是步 A 的读数、已过期——那两格今天在场，
    而它走的仍然是 `users.py` 而不是本函数）。
    **加闸的正确方式至今仍然是「传一个新的 allowed + message + gate」而不是复制这个函数**——
    模块 docstring 那条「两份判据不会同时变红」在这一步有了第三个与第四个实例，
    而名册侧是第一次有人有资格**写** `user.role`，读侧只有一份判据因此比之前更承重。

    **形状照 `materialize._read_document_facts`**：`select(cast(User.role, String()))` 取窄列，
    不 `session.get(User, …)`。理由是规矩 11——枚举列的读下场**分方言两种**：SQLite 在
    **行加载期**抛裸 `LookupError`，而 `core/errors.py` 只映射 `AppError`，于是「DBA 手工往 role
    列塞了一个新值」会变成用户侧 500；MySQL 那不抛、静默折成空串（机制在 `ingest_job.status`
    上量过，本列未单独实测，见 `rules/acl.md`）。窄列 + 自己 `UserRole(...)` 把**两支**意外都变成
    一条**可归因的 403**（`unrecognized_role` 进 detail），且顺手避开加载整行带来的 `phone_digest`
    等无关列。

    与身份层的分工：那层判「你是谁」（401/403 的**存在性**），这里只判「够不够格」。
    所以这里**不重复** `status` / `left_at` 那套裁决（`api/identity.py` 口径：绝不重复查询层
    已做过的裁决），只把软删放进 WHERE 谓词——不是「再判一次」，而是「那行在本闸眼里不存在」，
    与缺行走同一支。

    `user_id` 与 `tenant_id` 先过 `positive_id`：谓词靠 `tenant_id` 做隔离，放过 0 或负数不会报错，
    只会**恰好匹配不到行**而报 403——把客户端笔误说成权限问题。

    `message` 与 `gate` 由调用点传入，本函数不猜：话术是对客户端的，`gate` 是对运维的，
    两者必须同源同批，否则会出现「文案说授权、日志说删除」这种只有查现场才能分开的错位。
    """
    positive_id(tenant_id, name="tenant_id")
    positive_id(user_id, name="user_id")

    row = session.execute(
        select(cast(User.role, String()).label("role")).where(
            User.id == user_id,
            User.tenant_id == tenant_id,
            User.deleted_at.is_(None),
        )
    ).one_or_none()
    if row is None:
        raise _refused(message, gate, "unknown_user", user_id=user_id)
    raw_role = str(row.role)
    try:
        role = UserRole(raw_role)
    except ValueError:
        # 不回显 raw_role 到 message：那是库里存的东西，不是客户端能改的参数
        raise _refused(message, gate, "unrecognized_role", user_id=user_id) from None
    if role not in allowed:
        raise _refused(message, gate, "insufficient_role", user_id=user_id)


def _refused(message: str, gate: str, reason: str, *, user_id: int) -> PermissionDeniedError:
    """造那条 403。`reason` 八枚闸共用一套词汇，`gate` 说清是谁拒的。

    `gate` 那一键不是装饰：HTTP 侧那句日志是
    `logger.warning("app_error", code=exc.code, detail=exc.detail)`
    （`core/errors.py:register_error_handlers` 内那条兜底 handler），
    **不带 message**。所以同 reason 在不同闸上的日志若少了 `gate`，就是逐字节相同的一串——
    「谁拒的」只能靠猜。worker 侧同样靠它：`last_error` 折的也是 detail
    （`workers/runner.py:_failure_text`）。区分只进日志、不进响应体，这是「对运维可见」
    与「对客户端可见」两件事的既有分层。
    """
    return PermissionDeniedError(
        message,
        detail={"reason": reason, "user_id": user_id, "gate": gate},
    )


__all__ = [
    "positive_id",
    "require_audit_reader",
    "require_document_admin",
    "require_grant_admin",
    "require_knowledge_base_admin",
    "require_mcp_admin",
    "require_ops_reader",
    "require_role_admin",
    "require_roster_admin",
]
