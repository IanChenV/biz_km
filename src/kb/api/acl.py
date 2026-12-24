r"""文档授权的 HTTP 面：列出、加一条、撤一条。

`acl_grant` 有表有形但**零写者**从 P3-3 挂到 2026-12-13，本模块是那个入口。业务判断全在
`services/acl/grants.py`（加/撤/列 + 角色闸 + 派发 + 幂等），这里只做三件事：把 URL 与请求体
翻成参数、把 `GrantChange` / `GrantEntry` 渲染成信封、把形状挡在 pydantic 里。

四条只在端点成立的口径。

**一、`principal_*` 在请求体里，操作人不在。** 被授权的对象是这次请求的**内容**，
而「谁在改授权」是**坐标**，只来自 `ActorDep`——`acl_grant.created_by` 取
`actor.actor_user_id`。请求体里若开一格 `operator_id`，那与 `api/identity.py` 那条是同一件事：
能写归属字段就能伪造审计主体，且**事后不可追**（`document.created_by` 那一笔的教训，
`rules/http-entry.md` 的身份接缝一节）。

**二、`result` 与 `job_id` 不是一回事。** `result` 说的是 **grant 行的前态**（`created` 表示
这次真写了一行），`job_id` 说的是「队里现在躺着一条待跑的 `ACL_RECOMPUTE`」。它可能是一条
**既有的**作业——`dispatch_acl_change` 对新插与幂等命中不给区分（`workers/dispatch.py` 自陈），
所以 `result="created"` + 一个早就存在的 `job_id` 是正常形状，不是 bug。反过来
`result="already"` 恒 `job_id=null`（零写入就不排作业）。拿 `job_id` 去推 `result` 会把重放
读成新建，判据在 `services/acl/grants.py` 的模块 docstring 口径二。

**三、GET 也在角色闸后面。** 这是全仓唯一一处正面回答「谁能看这篇文档」。`whoami` 只给计数、
`/v1/search` 不外发 `principals`（`api/search.py` 口径三），如果这枚列表端点谁都能调，
那两处的克制一起作废。所以 `data.grants` 是管理员视图，不是成员自查视图。

**四、文档坐标取自 `api/fields.py` 的 `DocumentIdPath`，本文件不再定义它。** 2026-12-14 步 AA
起 `GET /v1/documents/{document_id}` 也成了它的消费者——同一个坐标留两份注解就是两个真值来源，
而「不带 `strict=True`」那条理由的 canonical 随注解搬进了 `fields.py`（注释跟着注解走；
`GrantIdPath` 只有本文件两枚端点用，留在原地，是 YAGNI 不是遗漏）。上下界仍然两条都要：
下界挡 `services/acl` 的 422，上界挡「`2**70` 在 SQLite 绑定参数期抛 `OverflowError` →
用户侧 500」那条实测（`rules/http-entry.md` 的 `BIGINT_SIGNED_MAX` 一节）。
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Body, Path

from ..core.db_sync import SessionDep
from ..db.models.acl import GRANT_REASON_MAX_LENGTH
from ..db.models.common import BIGINT_SIGNED_MAX
from ..db.models.enums import PrincipalType
from ..services.acl.grants import GrantChange, add_grant, list_grants, revoke_grant
from .fields import DocumentIdPath
from .identity import ActorDep

router = APIRouter(tags=["acl"])

#: 授权的坐标。文档坐标 import 自 `api/fields.py`（口径四）；这一枚只有下面撤销那一枚端点用，
#: 留在本文件。**不带 `strict=True`**，理由与 `DocumentIdPath` 同一条，canonical 在 `fields.py`。
GrantIdPath = Annotated[int, Path(gt=0, le=BIGINT_SIGNED_MAX)]


@router.get("/v1/documents/{document_id}/acl")
def read_document_acl(
    actor: ActorDep,
    session: SessionDep,
    document_id: DocumentIdPath,
) -> dict[str, Any]:
    """这篇文档当前的显式授权集。只有管理员拿得到（口径三）。

    `data`：`grants` 数组，逐条四格 `grant_id / principal_type / principal_ref / reason`。
    按 `grant_id` 升序——同一份未变的库两次读必须给出同一串，否则「第几条读不懂」那句 409
    会随请求漂移（`materialize._read_grants` 同一条理由）。

    一行 `principal_type` 读不懂 ⇒ 整个列表 409，不是跳过那一条：跳过会给管理员一份**看起来完整**
    的账面，他照着删完还以为收干净了，而那条脏行仍在 `acl_grant` 里。判据与
    `services/acl/materialize.py` 一致（「`acl_grant` 里的脏值报 409」），差别在**指向与处置**：
    这里给 `grant_id` 并让他拿它调 `DELETE`，那里给「第几条」并让运维去修数据。**写侧方向相反**：
    `POST` / `DELETE` 不读那一列，所以脏行也撤得掉——两侧相反是刻意的，`rules/acl.md` 定案 4 那一条，
    而它正是这条处置做得动的前提。

    这里**不给 `document_id` 加 `FOR UPDATE`**：`get_session` 在响应之后才提交，读端点若持文档主行的
    排他锁，一次慢客户端 GET 就能把整轮重算挡在 `materialize` 之外。判据与取锁次序见
    `services/acl/grants.py:list_grants`。
    """
    entries = list_grants(
        session,
        tenant_id=actor.tenant_id,
        operator_id=actor.actor_user_id,
        document_id=document_id,
    )
    return {
        "success": True,
        "data": {
            "grants": [
                {
                    "grant_id": entry.grant_id,
                    "principal_type": entry.principal_type,
                    "principal_ref": entry.principal_ref,
                    "reason": entry.reason,
                }
                for entry in entries
            ]
        },
    }


@router.post("/v1/documents/{document_id}/acl")
def create_document_grant(
    actor: ActorDep,
    session: SessionDep,
    document_id: DocumentIdPath,
    principal_type: Annotated[PrincipalType, Body()],
    principal_id: Annotated[int, Body(gt=0, le=BIGINT_SIGNED_MAX, strict=True)],
    reason: Annotated[str, Body(min_length=1, max_length=GRANT_REASON_MAX_LENGTH)],
) -> dict[str, Any]:
    """给一篇文档加一条显式授权，并在同一事务里排一次权限重算。

    `principal_type` 由 FastAPI 按枚举取值挡形状（认不出的串 → 422），而 `everyone` 是**合法枚举值
    但本端点不写**——它归可见性档位管，放行到服务层才 422。这不是漏挡：把「`everyone` 不该走 grant」
    写进 pydantic 会有两份判据，而不走 pydantic 的通路始终存在：本轮步 C' 的名册写端、步 D' 的
    `processes/bootstrap.py`、以及绕过 `ActorDep` 直调服务层的运维脚本。（2026-12-15 之前这里点名
    「P7 通讯录回调」，那一族已随三家 IM 作废。）

    `principal_id` 带 `strict=True`：JSON 里的 `true` 在 pydantic 宽松模式下会静默变成 `1`，
    于是「布尔顶替库 id」这条通路从 `ask.py:_positive_ids` 挪到了 HTTP 边上（`api/fields.py`
    同一处实测）。`reason` 的两道闸（这里的 `max_length` 与服务层的同名判据）读的是同一个
    `GRANT_REASON_MAX_LENGTH`：前者给 OpenAPI 与「不进服务层就早退」，后者护住不走 pydantic 的
    通路。缺一个就是「有两条路能写出 255 之外的值」。

    成功码恒 200，四种 `result` 都是 200（口径二）。角色不够 → 403「该用户无权修改文档授权」，
    那句只在**闸内**三种 reason 之间同形（`services/acl/guards.py`）——分开报就让调用方枚举租户内的
    角色分布。它**不与身份层那句同形**（「用户不存在或不属于当前租户」另有其句），且身份层排在前面，
    所以经 HTTP 到不了闸的 `unknown_user` 分支；两族不合并是因为「你是不是本租户的人」与
    「你够不够格」是两件事，合成一句运维就分不清该加人还是该改角色。真正的承重断言是**次序**：
    非管理员拿一个不存在的 `document_id` 拿到的是 403 而不是 404，闸排在任何文档读之前。
    `document_id` 不在本租户下、已软删、根本不存在 → 404「文档不存在」同一句，同理别让 id 可枚举。

    `actor.request_id` 透传给同事务排出的那条重算作业（0010 起的列），与另外两枚派发点同一形状。
    **本端点不写审计行**（`AuditLog` 的构造点只有登录登出与 agent 工具账两族），所以那一枚 id 是
    「这次重算由哪一发请求排出」目前唯一的库内锚点——它不等价于「授权操作本身留了痕」。
    """
    change = add_grant(
        session,
        tenant_id=actor.tenant_id,
        operator_id=actor.actor_user_id,
        document_id=document_id,
        principal_type=principal_type,
        principal_id=principal_id,
        reason=reason,
        request_id=actor.request_id,
    )
    return {"success": True, "data": _change_reads(change)}


@router.delete("/v1/documents/{document_id}/acl/{grant_id}")
def delete_document_grant(
    actor: ActorDep,
    session: SessionDep,
    document_id: DocumentIdPath,
    grant_id: GrantIdPath,
) -> dict[str, Any]:
    """撤一条授权，并在同一事务里排一次权限重算。

    **撤不存在的行是 200 + `result="absent"`，不是 404。** 幂等是这里的主要用途：一次网络重试、
    一个跑第二遍的收权脚本、一次重放的名册变更，都不该逼调用方专门接一个错误分支。
    （2026-12-15 之前这里写的是「一次通讯录回调重放」，回调一族已作废，而幂等要挡的形状没变。）
    404 只留给「这个坐标根本不属于你」——即 `document_id` 那一级。

    `grant_id` 从 GET 列表拿：不提供「按主体撤」的写法，是因为同一主体可以经多条路径授权到同一篇
    文档上（一次导入打的标签、后台单开的一条），按主体撤要么撤错要么撤多条，而管理员看得见账面。
    `grant_id` 属于另一篇文档时按 `absent` 处理（谓词带 `document_id`），不回 404——那是同一条
    「不给 id 可枚举性」的口径，判据在 `services/acl/grants.py:revoke_grant`。
    """
    change = revoke_grant(
        session,
        tenant_id=actor.tenant_id,
        operator_id=actor.actor_user_id,
        document_id=document_id,
        grant_id=grant_id,
        request_id=actor.request_id,
    )
    return {"success": True, "data": _change_reads(change)}


def _change_reads(change: GrantChange) -> dict[str, Any]:
    """`GrantChange` → 对外三格。

    不 `dataclasses.asdict`：那会把 `result` 渲染成 `GrantResult.created` 的 repr 还是枚举对象，
    取决于 pydantic 序列化路径，而 `docs/api.md` 的字段表拍的是 JSON 里那个**串**。显式取
    `.value`，与 `db/models/enums.py` 的落库值同一份。
    """
    return {
        "result": change.result.value,
        "grant_id": change.grant_id,
        "job_id": change.job_id,
    }
