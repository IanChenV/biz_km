r"""P7 第二轮串链（步 E'）**两档共用**的支撑件：那条链的字面量、对外动作形状与驱动器。

拆出来的理由与 `documents_flow_support.py` 逐字相同，也仍然是「**共用说什么，不共用怎么量**」：
Lite 档（`test_roster_flow.py`）与真栈档（`test_roster_flow_server.py`）按规矩 24 必须分开报数，
但它们断的是同一条链——「登录回哪两格」「撤权后 `acl_version` 回到哪个数」「停权那一批会话还剩几张」
这些字面判据若在两份文件里各抄一遍，改端点时就会出现「一份红一份绿」，而绿的那份读起来像契约没变。
所以字面值只住这里，两档同 import。

**这里不放任何与档位有关的量具**：读索引行的形状（Lite 的 `query` 与 standalone 的参数集不同）、
建集合建桶的装配、断言用的档位读数一律留在各自那份里。这条界线是被真教训逼出来的（步 AD 的在册
理由，逐字见 `documents_flow_support.py` 模块头），本文件不复述它，只遵守它。

**反过来，「一次对外动作长什么样」是档位无关的**，因此也在本文件：`POST /v1/auth/login` 交哪三个
键、上传走 `multipart` 的哪一个字段名、授权体交哪三键、票据怎么回带。两档若各写一份，真栈档就会
在「请求形状」上偷偷比 Lite 档少一项而仍然绿——那是同一件事的另一半：**判据共一份，量具各一份**。
这里的每一支只拼请求、只断「这一支真的成功了」（非 200 当场红并把响应体打进红话），
**不替用例下结论**；会失败的调用（拒登、409、停票后的 401）一律不开助手，让判定住在用例里。
（2026-12-17 步 E' 追加：这一段在写第一版支持件时没有，是列完七发用例之后才发现两档要抄同一段。）

**链的驱动器（`run_chain`）也在本文件，但它一条结论都不下**：它只走位、只收集坐标，交出的
`ChainReading` 里没有 bool、没有「应该」。这条界线与上一段是同一条——阶段 2 那两枚行数、
阶段 8 那三正一负的召回、阶段 9 的 401/403 分界，写进驱动器以后，真栈档读到与替身级不同的数时
红会落在支持件里，而不是落在被测的那一跳上（本仓「夹具替读者下结论」那一族的反面）。
驱动器因此复用 `documents_flow_support` 的字料与作业驱动器而不是另写一份正文：同一份字节在两条链上
给出两种结论，是这里唯一能被复用直接消掉的漂移。

**库面窄读也是档位无关的**，因此也只有一份，但它**不住在这里**：那十二枚切进了
`roster_flow_reads.py`。切分按坏法同族（全是「只取列 + 枚举走 CAST」的语句，规矩 11），
动因是这份文件写到七发用例后越过了本仓「单文件最大 800 行」那条上限——判据
`wc -l tests/roster_flow_support.py tests/roster_flow_reads.py`，两数都在 800 以下。
CAST 三列点名、`tenant_id_of` 为何不 CAST、以及「两档各写一份迟早漂成一份 CAST 一份整实体读」
那整段推理的 canonical 在 `roster_flow_reads` 模块头，这里不重复它。
本文件只 import `run_chain` 走位真正要用的三枚（`tenant_id_of` / `user_row_of` /
`department_id_of`），**不做二次导出**：用例要读库就直接 import 那份，绕这里拿等于多造一处
「两个名字指同一支」的漂移面。判据 `grep -c '^from roster_flow_reads import' tests/*.py` → 2
（本文件与 `test_roster_flow.py`）。
（这一段旧版就地复述了那套 CAST 推理，并且顺手引用了一枚**全仓从未定义过的符号**——
本仓「自己写下的活悬空指针」那一族的又一发。判据 `grep -rn _tenant_row src/` 现量 0，
而它对 `tests/` 跑会命中**本 docstring 这一行**：判据为了说明自己而写出了那个名字。
所以这里只引 `src/` 那一半（同族口径与「复述会让计数自己涨」那件事写在
`roster_flow_reads.flow_sessions_of` 的 docstring 里，那里是唯一一处）。
处置是把 canonical 搬走而不是就地改口复述——搬完这段只剩指针，结构上不会再坏第二次。）

三处「写成字面量而不是 import 生产常量」是刻意的，各自单独说明：cookie 名、CSRF 头名、
`principal_type` 的 `"department"`。它们是**客户端提交/回带的东西**，服务端把它翻成什么是被测内容；
import 进来就让「翻错了名字」这一类失败变成用例与实现共用同一个符号、永远绿。
判据同 `documents_flow_support.PRINCIPAL_USER` 那一格。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from documents_flow_support import FLOW_MD, FLOW_NAME, QUERY, drain, succeeded_only
from kb.db.models import KnowledgeBase
from kb.db.models.enums import JobKind
from roster_flow_reads import department_id_of, tenant_id_of, user_row_of

# ---------------------------------------------------------------- 链路的字面身份

#: 引导落下的租户 slug。**两档同名**是有意的：真栈档跑在一次性隔离栈上，Lite 跑在文件库里，
#: 同名的代价为零，而换来「读数里那句『哪个租户』在两档可对照」。
#: 未占用判据 `grep -rn "p7r2-flow" tests/ src/ docs/` 现量 **2 处且两处都在本文件**
#: （常量本身 + 本句提到它）——所以这条 grep 自己就演示了一遍「提到算不算命中」。
#: 它与 `mainline_stack_support.SLUGS` 那两枚（`l1-stack-chain` / `l1-stack-dead`）、
#: 与 `test_roster_mysql.py` 的 `p7r3-roster` 都不撞。
#: **链上没有硬编码的租户号**：id 一律由 `tenant_id_of` 回读再往下传，所以本文件不占
#: 那份「`_TENANT = 990_xxx`」号段（现量在册 990_001 / 990_101~990_113 / 991_001）。
TENANT_SLUG = "p7r2-flow"
TENANT_NAME = "第二轮串链"

#: 引导账号的用户名与部门名。部门名走 `seed.DEFAULT_DEPARTMENT_NAME` 的默认值那一支，
#: 但这里**显式传**而不是留空：留空等于让用例依赖一个默认值，而默认值改了链就该跟着改——
#: 那种红读起来像 CLI 坏了，其实是被一个没人看的常量顺带走了。
ROOT_USERNAME = "root"
ROOT_DEPARTMENT_NAME = "总部"

#: 口令。**链上除引导账号之外只有这一个成员口令**（alice/bob/carol/dave 与第五发用的
#: mallory/eve 共用），理由不是省事：「谁被撤了票」这一族的断言全部按 `user_id` 点名，
#: 口令若各不同就会诱导出「用错口令也 401」与「被停权所以 401」两种同形红——那正是本链要
#: 分开的两件事。长度只由 `core/credentials.password_length_issue` 说话，本文件不写任何下界数字。
ROOT_PASSWORD = "bootstrap-hq-tenants-2026"
MEMBER_PASSWORD = "roster-flow-members-2026"

#: 部门树的名字。形状是**根 → 研发 → {前端, 后端} + 根 → 市场**，
#: 而「市场」是那条负对照的地基：它与研发是兄弟子树，祖先链永不相交。
DEPT_ENG = "研发"
DEPT_FE = "前端"
DEPT_BE = "后端"
DEPT_MKT = "市场"

#: 链上四个成员，**顺序就是建号顺序**：`(用户名, 主部门名, 额外归属边)`。
#: alice 那一格带的 `DEPT_BE` 是链上唯一的「归属边」——它是阶段 3 那句
#: 「查询侧主体集 = 主部门与归属表的并集」的载体（名册单元档只钉了写端，读端效果第一次出现在链上）。
#: 写成元组而不是四枚平铺常量：三发成员的差别只有部门，铺开会诱导出「复制粘贴漏改一处」。
MEMBER_ROWS: tuple[tuple[str, str, str | None], ...] = (
    ("alice", DEPT_FE, DEPT_BE),
    ("bob", DEPT_BE, None),
    ("carol", DEPT_ENG, None),
    ("dave", DEPT_MKT, None),
)

#: 链上那篇文档挂的知识库。**`knowledge_base` 全仓零生产写者**（判据
#: `grep -rn "KnowledgeBase(" src/` 只有类声明本身），所以这一行只能由支持件手种——
#: 那句「种库」是**范围不是遗漏**：写端属 P8 首格（知识库读端 + 建库通路），今天没有。
#: 手种的那一行必须让 `intake._require_writable_kb` 放行：本租户 + 未软删 + `status=active`，
#: 而 `status` 是模型默认值那一支（`KnowledgeBaseStatus.ACTIVE` 走 ORM `default=`，
#: 所以只要不显式写别的档，两档落库就是同一串）。种错 status 的下场是 404「库不存在」，
#: 读起来像租户隔离坏了——这是本链里最容易误判的一处红话。
KB_SLUG = "roster-flow-desk"
KB_NAME = "第二轮串链知识库"

#: 建树之后 `department` 与 `department_closure` 的行数。形状是推的：
#: 五枚部门（引导的总部 + 上面四枚），闭包 = 自反 5 + 祖先对 6
#: （研发→总部；前端→{研发, 总部}；后端→{研发, 总部}；市场→总部）。
#: **2026-12-17 步 E' 已现量，两档同为 11**（Lite 八发与真依赖四发各自跑绿，真栈那一发
#: 在真 InnoDB 上复现同一个数），所以推理与既有闭包写入口径没有出入，**字面值一字未动**。
#: 那条「若现量不是 11 就上报而不是改成实际值」的纪律因此留在原处生效——它今天没被触发，
#: 但它是这两发用例的失效方向，不是装饰。
#: 它归零的方式只有一种：闭包写侧不再补齐祖先——那时这两发一起红，而不是静默少一行。
DEPARTMENT_ROWS_AFTER_BUILD = 5
CLOSURE_ROWS_AFTER_BUILD = 11

# ---------------------------------------------------------- 对外契约的字面量（三处不 import）

#: 会话 cookie 名。**写成字面量**：本文件断的是「我们签出去的那串头真的被带回来了」。
#: 从 `services/auth/sessions.py` import 的话，改常量名会同时改掉判据与被测物，那一发就恒绿。
#: 与生产的同步由 `tests/test_api_auth.py` 那族逐字断 `set-cookie` 的用例负责，不在这里。
SESSION_COOKIE_NAME = "kb_session"

#: CSRF 头名。同上（`services/auth/sessions.py:CSRF_HEADER_NAME` 是真值源，这里是客户端视角）。
CSRF_HEADER_NAME = "x-csrf-token"

#: 撤权走的是同一枚举的另一档。**两枚都钉**：撤完回 `absent` 也是 200（`api/acl.py` 的幂等口径），
#: 只断 200 就会把「坐标错了所以没撤」读成「撤成了」，而后面那句「召不回」恰好也成立——
#: 那是本链唯一一处「撤没撤都绿」的形状。
GRANT_REVOKED = "revoked"

#: 授权请求体的主体类型。**"department" 这一枚是链上新增的**：`documents_flow_support`
#: 只用了 `"user"`，而本链的承重件恰恰是「授一个部门 ⇒ 该部门的子树召得回、兄弟子树召不回」。
#: 不 import `PrincipalType.DEPARTMENT.value` 的理由逐字同 `PRINCIPAL_USER` 那一格。
PRINCIPAL_DEPARTMENT = "department"

#: 授权理由。与 `documents_flow_support.GRANT_REASON` **刻意不同串**：
#: 两档链跑在同一个真库上时（步 E' 的隔离栈复跑 mainline 那批），同串会让「哪条授权是谁写的」
#: 只能靠时间戳分辨。理由是自由文本，不是判据。
GRANT_REASON_SUBTREE = "研发全链路需要跨端协作查阅报销制度"

#: 链上 handler 注册表的应有格数（五格）。点名成集合而不是写 5：少一格 handler 不会报错，
#: 只会让某一跳**安静 pending**，而红话是「召回为空」——那是本链最难查的一种坏法。
#: 两档同集合：授权端点派的多排 `ACL_RECOMPUTE` 与导入链派的那些共用同一格 handler，
#: 所以派发的**条数**是档位差，注册表的**格数**不是（`make worker` 那份一直是这五格）。
FLOW_JOB_KINDS = frozenset(
    {
        JobKind.PARSE,
        JobKind.CHUNK,
        JobKind.EMBED,
        JobKind.INDEX,
        JobKind.ACL_RECOMPUTE,
    }
)

#: 这是同一份五格集合的**第三处声明**，另两处按名字点名（不给 grep：`JobKind.EMBED` 在
#: `tests/` 里有 14 份文件命中，绝大多数是单跳用例的点名单元组，任何一条按形状筛的
#: 命令都会把「声明了整套注册表」与「提到了一个 kind」混成一堆——这里缺的是可复现的判据，
#: 不是没跑判据）：`test_documents_flow.py` 夹具里那串内联的 `JobKind.*`、
#: `test_documents_flow_server.py:_FLOW_KINDS`。登记为债而不合并——那两份属于已交付的步 AD，
#: 它们的读数表挂在台账上，动文件就要重开对账
#: （与 `bootstrap._assemble` 那格「最小副本 + 登记两处副本」同一处置）。
#:
#: 一次上传跑完四跳后 `succeeded_only(drain())` 的应有序：**六条**，`ACL_RECOMPUTE` 出场两次
#: （受理同事务为首版主体集排一次，激活之后再排一次）。次序的成因（领取按 `(run_after, id)`，
#: 所以 ACL 抢在 CHUNK 前，它得先把 `document_acl` 物化出来）canonical 在
#: `test_documents_flow.py` 主链第 2 段那几行注释，此处只复用不重述。
#: 两档同序——**档位差在条数**（真栈多一排来自授权端点的派发），不在这一段。
UPLOAD_JOB_SEQUENCE: tuple[str, ...] = (
    JobKind.PARSE.value,
    JobKind.ACL_RECOMPUTE.value,
    JobKind.CHUNK.value,
    JobKind.EMBED.value,
    JobKind.INDEX.value,
    JobKind.ACL_RECOMPUTE.value,
)

#: 会话撤销原因的**取值**，两档都要读。「撤于停权」与「撤于登出」必须是两串
#: （`kb/db/models/auth.py` 的 `REVOKE_REASONS` 三档，规矩 10：顶替了就答不出
#: 「这批人是自己走的还是被查出来的」）。
#:
#: **这里不 import 那三个模块常量**，与被排除的三处同一条理由但不同因：那三处是「客户端提交的
#: 东西」，这两处是纯库内的列。坏法一样——写侧 `revoke_all_active_for_user(reason=...)` 与
#: 本断言若 import 同一个符号，「把停权那一档写成 `logout`」这类改动会同时改掉被测值与判据，
#: 用例永远绿。判据是 `grep -rn "REVOKE_DISABLED" tests/` 现量 **0**。
REVOKE_LOGOUT = "logout"
REVOKE_DISABLED = "disabled"

#: 授权与撤权各自那一轮重算：各**恰好一条**。写成元组而不是 `== 1`，
#: 是因为「两条」这个下场比「零条」更难查——它意味着同一事务派了两遍或幂等键没带 tenant
#: （规矩 14），而红话只说出来「召回对了」。
GRANT_JOB_SEQUENCE: tuple[str, ...] = (JobKind.ACL_RECOMPUTE.value,)

# ------------------------------------------------------------------------ 票的取与带


def ticket_of(response: Any) -> str:
    """从**原始 `Set-Cookie` 头**里取会话票，不走 httpx 的 cookie jar。

    这不是风格选择。两件事决定了必须这么取：

    1. 登出会下发一枚 `Max-Age=0` 的同名 cookie，httpx 把它当作**删除**处理，
       jar 里从此没有这一项。于是「登出后拿同一张票再查」若从 jar 取票，
       发出去的是**不带 cookie** 的请求，401 来自「没带票」而不是「票被撤了」。
       而库里那句同话（`SESSION_EXPIRED_MESSAGE`）对「没带 / 查无此票 / 已撤 / 已过期」
       **逐字相同**——那条负断言因此恒真，什么也没钉。
    2. 真栈档要走真往返，jar 的行为受 `Secure` 与 base_url 影响（见两份文件的夹具注释）；
       原始头在两档上是同一个形状。

    所以本链的**负断言一律用这一枚函数取的票**，正断言才允许用 jar。
    恰好一枚：零枚说明签发失败（红话要打响应头），多枚说明顶号（`session_cookie_of` 该拒的）。
    """
    headers = [str(value) for key, value in response.headers.multi_items() if key == "set-cookie"]
    wanted = f"{SESSION_COOKIE_NAME}="
    hits = [
        value.split(";", 1)[0].split(wanted, 1)[1].strip()
        for value in headers
        if value.startswith(wanted)
    ]
    assert len(hits) == 1, f"会话票应有恰好一枚，实得 {len(hits)}；响应头={headers}"
    return hits[0]


def csrf_of(response: Any) -> str:
    """登录成功体的同步令牌。它是 `data` 的两格之一，另一格是 `expires_at`。"""
    token = response.json()["data"]["csrf_token"]
    assert isinstance(token, str) and token, f"csrf_token 不是非空串：{token!r}"
    return str(token)


def cookie_headers(ticket: str) -> dict[str, str]:
    """手拼一枚 cookie 头。**不用 jar**（理由见 `ticket_of`），且只带会话票这一项。"""
    return {"cookie": f"{SESSION_COOKIE_NAME}={ticket}"}


def logout_headers(ticket: str, csrf_token: str) -> dict[str, str]:
    """登出要同时带票与 CSRF 头：缺后者是 401 `csrf_check_failed`，不是幂等退。"""
    return {**cookie_headers(ticket), CSRF_HEADER_NAME: csrf_token}


def recalled_ids(payload: Mapping[str, Any]) -> set[int]:
    """一次检索响应命中的 `document_id` 集合。

    **按集合断，不按 top-1，也不按次序**：真 embedding 的次序与 `StubEmbedder` 不可比
    （替身级所有行同分，`test_documents_flow.py` 的在册纪律），把次序写进判据就会拿到
    一档绿一档红的「假回归」。这里连 `version_id` 都不折——本链只有一篇文档，
    「在不在」就是全部问题（步 AD 的 `hits()` 折两列是因为那边要分版本）。
    """
    chunks = payload["data"]["chunks"]
    assert isinstance(chunks, Sequence), f"`chunks` 不是数组：{type(chunks).__name__}"
    return {int(row["document_id"]) for row in chunks}


# ---------------------------------------------------------------- 库面写（唯一一处）


def seed_kb(factory: sessionmaker[Session], *, tenant_id: int) -> int:
    """手种那行知识库，交出**回读出来的** id。

    **整条链唯一一处写库**（窄读那份 `roster_flow_reads.py` 零写端），且它写的正是全仓没有写者的
    那张表（判据见 `KB_SLUG` 那一格）。
    两档共用而不是各写一份的理由与窄读同向：这行种歪了的话，两档的红话都长成「上传 404」，
    而 404 在本链里另有两种合法成因（租户隔离、`status` 不对），三种坏法共用一句话就没法分辨。

    id 走**重新按 slug 回读**而不是 `kb.id`：`flush()` 之后那个值是 SQLAlchemy 的
    autoincrement 回填，属「自己刚写的内存值」（规矩 12 在入口层那条的同一族）。
    本仓已有两处按这个口径写（`bootstrap._missing_read_back`、
    `roster_flow_reads.department_id_of`），这里不另立形状。
    """
    with factory() as session:
        session.add(KnowledgeBase(tenant_id=tenant_id, name=KB_NAME, slug=KB_SLUG))
        session.commit()
    with factory() as session:
        value = session.scalar(
            select(KnowledgeBase.id).where(
                KnowledgeBase.tenant_id == tenant_id, KnowledgeBase.slug == KB_SLUG
            )
        )
    assert value is not None, f"知识库 {KB_SLUG!r} 没落库：链上后续每一跳都会 404"
    return int(value)


# ------------------------------------------------------------------ 链上的对外动作
# 每一支只拼请求 + 断「这一支成功了」。会失败的调用（拒登、409、撤票后的 401/403）
# **刻意不开助手**：那些状态码本身就是用例的结论，包进支持件就成了「夹具替读者判对错」。


#: 档位串。写成字面量而不是 import `UserRole` / `UserStatus`，理由逐字同
#: `PRINCIPAL_DEPARTMENT` 那一格：「服务端把客户端交的串翻成哪一档」正是被测内容。
#: 它们**两头都用**——既是 `POST /v1/users` 交出去的，也是回读 `user.role` 时比的：
#: 同一枚串在两处出现正是本链要钉的事（交了 `super_admin` 而库里落成别的档，就是名册写歪）。
ROLE_MEMBER = "member"
ROLE_KB_ADMIN = "kb_admin"
ROLE_SUPER_ADMIN = "super_admin"
STATUS_ACTIVE = "active"
STATUS_DISABLED = "disabled"

#: 登录体的两格（`api/auth.py` 明写「`data` 只有两格」）。链上复现一次键集，
#: 建档处在 `tests/test_api_auth.py`——那边是单元档，这边证的是「串链上没人顺手多塞一格」。
LOGIN_DATA_KEYS = frozenset({"expires_at", "csrf_token"})

#: 授权回执的三键，同 `documents_flow_support.GRANT_KEYS`。这里不复用那个常量而是另写一枚：
#: 两档链的授权体不同（那边 `user`、这边 `department`），键集**恰好相同**这件事本身是一条读数，
#: 复用常量就把它读成了定义。登记为「两处同值」的债，合并时机是两档链共用同一份名册 fixture 那天。
GRANT_DATA_KEYS = frozenset({"result", "grant_id", "job_id"})
GRANT_CREATED = "created"

#: 登出回执的那一格。它是「真撤掉一张」与「幂等退」的唯一分辨处（`api/auth.py` 模块头第四条），
#: 而两档链都要分辨它——断出 `revoked is False` 的那一发若只存在于替身级，真库上「撤票语句
#: 匹配 0 行」那一格就没人看过（规矩 12：那一句在两种口径下同数，所以回执比 rowcount 可靠）。
LOGOUT_DATA_KEYS = frozenset({"revoked"})

#: 身份接缝那句 401 的错误码。**不 import `core/errors.py:SessionExpiredError.code`**：
#: 本链第 3、4 发的全部意义是「会话先死在身份接缝，而不是走到读侧那句 403」，
#: 而判据与抛错处共用一枚符号就把这句话变成了恒真。
#: 与 `documents_flow_support` 那族的一处偏差在这里登记：步 AD 的两档是把
#: `"not_found"` 内联各写一遍的（判据 `grep -rn '"not_found"' tests/test_documents_flow*.py`
#: 现量 2 处），本件按模块头「字面判据只住一份」的口径改成共用。
CODE_SESSION_EXPIRED = "session_expired"

#: 登录侧那两枚码。第 3 发要把「票死了」与「这个人死了」分开——两族都是 401，
#: 但 `invalid_credentials` 的出路是「再试一次」，`account_stopped` 的出路是「找管理员」，
#: 而它是**六支同句之外唯一故意不同句的那一枚**（`core/errors.py:AccountStoppedError`）。
#: 链上第一次能看见的是它的**次序**：那一支排在口令校验之后，所以本发提交的是**正确口令**
#: 才读得到它——交一口错的读出来的是 `invalid_credentials`，两枚因此不能互相顶替（规矩 10）。
CODE_INVALID_CREDENTIALS = "invalid_credentials"
CODE_ACCOUNT_STOPPED = "account_stopped"


def _ok(response: Any, action: str) -> dict[str, Any]:
    """非 200 当场红，红话带状态码与响应体；成功则交出 `data`。"""
    assert response.status_code == 200, f"{action} 没成：{response.status_code} {response.text}"
    body = response.json()
    assert body.get("success") is True, f"{action} 回了 200 而信封不是成功体：{body}"
    data = body["data"]
    assert isinstance(data, dict), f"{action} 的 data 不是对象：{type(data).__name__}"
    return data


def login(client: Any, *, tenant: str, username: str, password: str) -> tuple[str, str]:
    """`(租户, 用户名, 口令)` → `(票, CSRF)`。只覆盖成功那一支。

    票一律由 `ticket_of` 从**原始 `Set-Cookie` 头**取（理由见那一格），所以本函数返回的串
    在登出、停权之后仍然拿得出去打一次请求——从 jar 取的那一枚在这些点上是空的。
    """
    response = client.post(
        "/v1/auth/login",
        json={"tenant": tenant, "username": username, "password": password},
    )
    data = _ok(response, f"{username} 登录")
    assert set(data) == LOGIN_DATA_KEYS, f"登录体键集漂移：{sorted(data)}"
    return ticket_of(response), str(data["csrf_token"])


def create_department(
    client: Any, ticket: str, *, name: str, parent_id: int | None
) -> dict[str, Any]:
    """建一个部门并交出回执。返回回执而不是 id：`result` 那一格用例也要看。"""
    return _ok(
        client.post(
            "/v1/departments",
            headers=cookie_headers(ticket),
            json={"name": name, "parent_id": parent_id},
        ),
        f"建部门 {name}",
    )


def create_member(
    client: Any,
    ticket: str,
    *,
    username: str,
    password: str,
    primary_dept_id: int,
    role: str = ROLE_MEMBER,
) -> dict[str, Any]:
    """建一个带口令的账号（阶段 3 的形状：建号即带口令，不是 D' 之后补的通路）。"""
    return _ok(
        client.post(
            "/v1/users",
            headers=cookie_headers(ticket),
            json={
                "username": username,
                "password": password,
                "role": role,
                "primary_dept_id": primary_dept_id,
            },
        ),
        f"建账号 {username}",
    )


def replace_departments(
    client: Any, ticket: str, *, user_id: int, department_ids: Sequence[int]
) -> dict[str, Any]:
    """整批替换归属边。链上只用一次（alice 追加后端），但形状是「替换」而不是「追加」。

    **体是裸数组**，不是 `{"department_ids": [...]}`——那是本仓七枚写端里唯一一枚
    「顶层就是一个列表」的请求体（`api/roster.py` 那枚 `Body(max_length=…)` 单参数），
    包一层键恒 422 `validation_failed`，而 422 的红话是 `Input should be a valid list`，
    读起来像「id 类型不对」而不是「体外面多包了一层」。判据与那一发用例在
    `tests/test_api_roster.py`（本串链第一次真发这个体时撞到的就是它）。
    """
    return _ok(
        client.put(
            f"/v1/users/{user_id}/departments",
            headers=cookie_headers(ticket),
            json=list(department_ids),
        ),
        f"改归属 user={user_id}",
    )


def write_user(
    client: Any,
    ticket: str,
    *,
    user_id: int,
    display_name: str | None,
    role: str,
    status: str,
    primary_dept_id: int | None,
) -> Any:
    """全量替换一个人的档位四格，**交出原始响应**（不判码）。

    这是链上唯一一支返回原始响应的写助手：它的三种下场（200 落停权、409
    `last_super_admin_refused`、409 `self_change_refused`）都是用例的结论，
    而 `PUT` 的四格**全部必填**（`api/roster.py` 口径二）——「漏一格会怎样」因此不可能
    在助手默认值里被悄悄填掉。
    """
    return client.put(
        f"/v1/users/{user_id}",
        headers=cookie_headers(ticket),
        json={
            "display_name": display_name,
            "role": role,
            "status": status,
            "primary_dept_id": primary_dept_id,
        },
    )


def upload_document(
    client: Any, ticket: str, *, kb_id: int, file_name: str, payload: bytes
) -> dict[str, Any]:
    """multipart 上传。**桶要预先存在**（`api/documents.py` 明写端点不建桶）。"""
    return _ok(
        client.post(
            "/v1/documents",
            headers=cookie_headers(ticket),
            data={"kb_id": str(kb_id)},
            files={"file": (file_name, payload, "text/markdown")},
        ),
        f"上传 {file_name}",
    )


def grant_department(
    client: Any, ticket: str, *, document_id: int, department_id: int
) -> dict[str, Any]:
    """把一个部门授给本篇文档，并钉「同事务派出了一轮重算」。

    `job_id` 非空这句放在助手里而不是用例里：它是步 Q 那笔「授权加了而永不上效」bug 的
    第一道形状（回执没有 job 就是没派），两档都必须判，判错的代价是整条负对照恒真。
    """
    data = _ok(
        client.post(
            f"/v1/documents/{document_id}/acl",
            headers=cookie_headers(ticket),
            json={
                "principal_type": PRINCIPAL_DEPARTMENT,
                "principal_id": department_id,
                "reason": GRANT_REASON_SUBTREE,
            },
        ),
        f"授权部门 {department_id}",
    )
    assert set(data) == GRANT_DATA_KEYS, f"授权回执键集漂移：{sorted(data)}"
    assert data["result"] == GRANT_CREATED, f"授权不是新建：{data['result']}"
    assert data["job_id"] is not None, "同一事务没派出 ACL_RECOMPUTE：授权永不上效"
    return data


def revoke_grant(client: Any, ticket: str, *, document_id: int, grant_id: int) -> dict[str, Any]:
    return _ok(
        client.delete(
            f"/v1/documents/{document_id}/acl/{grant_id}",
            headers=cookie_headers(ticket),
        ),
        f"撤授权 {grant_id}",
    )


def search_response(client: Any, ticket: str, *, kb_id: int, query: str) -> Any:
    """一次 `/v1/search`，**交出原始响应**：链上要判的正是码（200 / 401 / 403 三种下场）。"""
    return client.post(
        "/v1/search",
        headers=cookie_headers(ticket),
        json={"query": query, "kb_ids": [kb_id]},
    )


def recall_ids(client: Any, ticket: str, *, kb_id: int, query: str) -> set[int]:
    """成功那一支的便捷形：断 200 之后交出命中集合。"""
    response = search_response(client, ticket, kb_id=kb_id, query=query)
    assert response.status_code == 200, f"检索没成：{response.status_code} {response.text}"
    return recalled_ids(response.json())


# ---------------------------------------------------------------- 会失败的那两支


def login_response(client: Any, *, tenant: str, username: str, password: str) -> Any:
    """**拒登**那一支：交出原始响应。

    与 `login` 分开成两支而不是给 `login` 加一个 `expect_fail=` 开关：后者会让调用方忘了传
    开关时「401」被 `_ok` 当场炸掉，红话指向支持件而不是被测分支，而这条链上拒登的
    **状态码与库面行数**两者都是用例的结论。
    """
    return client.post(
        "/v1/auth/login", json={"tenant": tenant, "username": username, "password": password}
    )


def logout(client: Any, ticket: str, csrf_token: str | None) -> Any:
    """登出，**不判码**：链上「登第二次会怎样」正是要读的那一句。

    `csrf_token=None` 是**不带头**而不是「随便带一枚」，它开的是另一支：库里查无此票时
    走幂等退且**根本不判 CSRF**（`api/auth.py` 模块头第四条）。所以这一格必须能表达
    「没有那枚头」，否则「撤一张已撤的票」与「撤票但忘了带令牌」两种下场在这条链上同形。
    """
    headers = cookie_headers(ticket) if csrf_token is None else logout_headers(ticket, csrf_token)
    return client.post("/v1/auth/logout", headers=headers)


# ------------------------------------------------------------------ 链的驱动器
#
# 驱动器只**走位与收集坐标**：阶段 2 那两枚行数、阶段 8 那三正一负的召回、阶段 9 的 401/403
# 分界，全部留在用例里说话。把结论写进驱动器，两档就共享了一份「谁来判」的假象——真栈档读到与
# 替身级不同的数时，红会落在支持件里而不是落在被测的那一跳上。
#
# 体内确有三条 `assert`，它们是**前置闸**而不是结论，逐条点名：租户行读不到（阶段 0 没落库）、
# 回执里的部门 id 与库里那一行不符、上传命中了去重（后续坐标全指向旧文档）。三条的共性是
# 「再往下走收集到的坐标是错的」，所以红话要说的是**坐标对不上**；而「祖先链该不该起作用」
# 「停权该给 401 还是 403」这类问题一条都不在这里。判别线：前置闸红了要查支持件或夹具，
# 结论红了要查被测通路。
#
# 复用了 `documents_flow_support` 的四样东西（字料 + 作业驱动器 + 成功筛选），这是刻意的：
# 「同一份字节在两条链上给出两种结论」是这里唯一能被复用消掉的漂移，而另写一份正文会让
# 「召不回」多出「内容不相关」这个替代解释。两条链在同一台真库上并存时不撞去重键，
# 因为键按 `(tenant_id, kb_id, sha256)` 作用域（规矩 14），本链的租户由 CLI 现建。


@dataclass(frozen=True, slots=True)
class ChainReading:
    """一次走到底之后链上所有**坐标**。不含任何结论（没有 bool、没有「应该」）。"""

    tenant_id: int
    root_id: int
    root_ticket: str
    root_csrf: str
    root_dept_id: int
    #: 部门名 → id。全部按名回读（`department_id_of`），不取回执里的 id（规矩 12）。
    dept_ids: Mapping[str, int]
    #: 成员名 → id / 现役票。票由 `ticket_of` 从原始头取，所以后续被撤之后仍然拿得出去打。
    #: CSRF 与票成对收集：登出那一发要的是**同一会话**的那一枚令牌（`api/auth.py` 双提交比对），
    #: 用 root 的令牌去撤 bob 的票会红在 CSRF 那一支，读起来像「登出坏了」而不是「头没带对」。
    member_ids: Mapping[str, int]
    member_tickets: Mapping[str, str]
    member_csrf: Mapping[str, str]
    kb_id: int
    document_id: int
    version_id: int
    #: 阶段 6 那一轮 `succeeded_only(drain())` 的 kind 序列，与阶段 7 授权那一轮各一条。
    upload_kinds: tuple[str, ...]
    grant_kinds: tuple[str, ...]
    #: 授权回执里的 grant_id。**撤权那一发不许用它**，要另走 `grant_rows_of` 读库内坐标——
    #: 两者相等这件事本身是断言（见 `test_roster_flow.py` 第 6 发）。回执的 `result` 与
    #: `job_id` 已在 `grant_department` 里钉死（那是「授权永不上效」的第一道形状，两档共判），
    #: 所以这里不再复述成一格字段——没人读的坐标就是死坐标。
    grant_receipt_id: int
    #: 阶段 8 四个成员各自的命中集合（授权之后、停权之前）。
    recall: Mapping[str, frozenset[int]]


def run_chain(
    client: Any,
    factory: sessionmaker[Session],
    handlers: Mapping[JobKind, Any],
    *,
    worker_id: str,
    tenant_slug: str = TENANT_SLUG,
    peek_after_upload: Callable[[int], None] | None = None,
) -> ChainReading:
    """把阶段 1→8 走一遍（引导那一跳在夹具里，阶段 0 不在此处）。

    `tenant_slug` 默认就是本文件那枚，**只有真栈档会传别的值**：Lite 一档一库，一个 slug 足够；
    真栈那四发用例共用同一台 MySQL，各占一枚带 tag 后缀的 slug，否则第二发的 CLI 会撞
    `uq_tenant_slug` 而拿回 `EXIT_REFUSED`（那是清理件与夹具顺序的坏法，不是产品的）。
    用户名与部门名**不带 tag**：`uq_user_tenant_username` 与知识库的 slug 唯一键都带
    `tenant_id`（判据两条，各现量 1；写法要点是**连 `name=` 一起搜**——裸名会多抓一条注释，
    读起来像有两处约束：`grep -rn 'name="uq_user_tenant_username"' src/kb/db/models/`
    与同形对 `uq_knowledge_base_tenant_slug`），
    所以跨租户同名是合法的，而那正是本链要在真 InnoDB 上量一次的事。

    `peek_after_upload` 是**唯一一条给档位留的缝**，它在授权那发之前被调用一次，收到本篇的
    `document_id`，返回值一概不要。为什么要有这条缝：撤权那一发要断的是「`acl_version` 逐字
    回到加前那个数」，而那个「加前的数」只能从**索引**里读——索引读的形状是档位相关的
    （Lite 的 `query` 与 standalone 的显式 `Strong` 不是同一枚量具，见模块头第三条界线），
    所以驱动器不代读，只在该读的那一刻让调用方插一次自己的读。它仍然一条结论都不下：
    插进来的函数往调用方自己的容器里写，驱动器看不见写了什么。
    """
    tenant_id = tenant_id_of(factory, tenant_slug)
    assert tenant_id is not None, f"库里没有 slug={tenant_slug!r} 的租户：引导那一跳没落库"

    # --- 1. 第一道身份：CLI 建出来的那个 super_admin 真登得进来
    root_ticket, root_csrf = login(
        client, tenant=tenant_slug, username=ROOT_USERNAME, password=ROOT_PASSWORD
    )
    root = user_row_of(factory, tenant_id=tenant_id, username=ROOT_USERNAME)
    assert root is not None, "登录过了而库里读不到那行：两条量具指的不是同一个人"
    root_id = root[0]

    # --- 2. 建树。根部门 id 也按名回读，不靠 CLI 的 stdout（那不是给测试读的面）
    root_dept_id = department_id_of(factory, tenant_id=tenant_id, name=ROOT_DEPARTMENT_NAME)
    eng_id = int(
        create_department(client, root_ticket, name=DEPT_ENG, parent_id=root_dept_id)[
            "department_id"
        ]
    )
    create_department(client, root_ticket, name=DEPT_FE, parent_id=eng_id)
    create_department(client, root_ticket, name=DEPT_BE, parent_id=eng_id)
    create_department(client, root_ticket, name=DEPT_MKT, parent_id=root_dept_id)
    dept_ids = {
        name: department_id_of(factory, tenant_id=tenant_id, name=name)
        for name in (ROOT_DEPARTMENT_NAME, DEPT_ENG, DEPT_FE, DEPT_BE, DEPT_MKT)
    }
    assert dept_ids[DEPT_ENG] == eng_id, "回执里的部门 id 与库里那一行不是同一个"

    # --- 3. 建人（建号即带口令），再给 alice 追加一条归属边
    member_ids: dict[str, int] = {}
    for username, primary_name, extra_name in MEMBER_ROWS:
        create_member(
            client,
            root_ticket,
            username=username,
            password=MEMBER_PASSWORD,
            primary_dept_id=dept_ids[primary_name],
        )
        row = user_row_of(factory, tenant_id=tenant_id, username=username)
        assert row is not None, f"{username} 建完在库里读不到"
        member_ids[username] = row[0]
        if extra_name is not None:
            replace_departments(
                client,
                root_ticket,
                user_id=row[0],
                department_ids=[dept_ids[primary_name], dept_ids[extra_name]],
            )

    # --- 4. 种库（全仓唯一没有写者的那张表）
    kb_id = seed_kb(factory, tenant_id=tenant_id)

    # --- 5. 第二道身份：成员用建号时的口令各拿一张票，链上两枚票并存
    member_credentials = {
        username: login(client, tenant=tenant_slug, username=username, password=MEMBER_PASSWORD)
        for username in member_ids
    }
    member_tickets = {username: pair[0] for username, pair in member_credentials.items()}
    member_csrf = {username: pair[1] for username, pair in member_credentials.items()}

    # --- 6. 导入：由叶子部门的成员上传（形状的理由见 `test_roster_flow.py` 模块头第一条）
    receipt = upload_document(
        client,
        member_tickets["alice"],
        kb_id=kb_id,
        file_name=FLOW_NAME,
        payload=FLOW_MD.encode("utf-8"),
    )
    assert receipt["deduped"] is False, "命中了去重：这篇不是本链新建的，后续读数全指向旧文档"
    document_id = int(receipt["document_id"])
    version_id = int(receipt["version_id"])
    upload_kinds = tuple(succeeded_only(drain(factory, handlers, worker_id=worker_id)))

    if peek_after_upload is not None:
        peek_after_upload(document_id)

    # --- 7. 授权：管理员把研发那一棵授给本篇，随后跑完那一轮重算
    grant_receipt = grant_department(
        client, root_ticket, document_id=document_id, department_id=dept_ids[DEPT_ENG]
    )
    grant_kinds = tuple(succeeded_only(drain(factory, handlers, worker_id=worker_id)))

    # --- 8. 召回：四人各查一次同一句问法
    recall = {
        username: frozenset(recall_ids(client, ticket, kb_id=kb_id, query=QUERY))
        for username, ticket in member_tickets.items()
    }
    return ChainReading(
        tenant_id=tenant_id,
        root_id=root_id,
        root_ticket=root_ticket,
        root_csrf=root_csrf,
        root_dept_id=root_dept_id,
        dept_ids=dept_ids,
        member_ids=member_ids,
        member_tickets=member_tickets,
        member_csrf=member_csrf,
        kb_id=kb_id,
        document_id=document_id,
        version_id=version_id,
        upload_kinds=upload_kinds,
        grant_kinds=grant_kinds,
        grant_receipt_id=int(grant_receipt["grant_id"]),
        recall=recall,
    )
