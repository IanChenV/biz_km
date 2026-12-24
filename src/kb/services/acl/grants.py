r"""`acl_grant` 的写侧：加一条授权、撤一条授权、列当前的授权集，以及改完顺手排一条重算。

这张表此前**全仓零生产写者**（P3-3 调研结论，见 `.claude/rules/acl.md` 末条）：迁移有形、
`materialize._read_grants` 读它、`recompute.PLAN_TABLE` 备着 `GRANT_ADDED` / `GRANT_REVOKED`
两档，但没有任何入口写得进去——于是「改权限」这一侧从来没有生效路径。本模块是第一个写者。

四条只在写侧成立的口径。

**一、写完必须同事务排一条 `ACL_RECOMPUTE`，否则这次改动不生效。** `document_acl` 是投影不是
真相（定案 4），删 grant 行本身不改任何一张生效表，也不碰索引；不排作业，那篇文档对已被撤权的
人**照旧可见**，且没有任何地方报错。这正是 `rules/acl.md` 那条「收权静默失效」的的形状。
派发点用 `workers/dispatch.py:dispatch_acl_change`（排 ACL 作业的唯一入口），且必须在**同一
事务**里：分成两次提交会留下「grant 已改、作业未落」的窗口，而那个窗口没有任何自愈通路——
`reconcile_index` 只报漂移，不替补排（`.claude/rules/acl.md` 明写这条未接）。

**二、响应的 `result` 说的是 grant 行的前态，不是 job 行的新旧。**
`dispatch_acl_change` 返回的既可能是刚插的那条也可能是幂等命中的既有那条，两者不可区分
（`dispatch.py` 自陈，且这是**设计**：幂等本来就该看起来像成功）。所以判 `created` / `already`
的依据是 `acl_grant` 上那次锁定读，`job_id` 只是「队里现在有一条待跑的」的坐标。下一个人若拿
job 的返回值去推 `result`，会把重放读成新建。

**三、四种结果只有两种派发。** `already`（加重复的一条）与 `absent`（撤不存在的一条）都是
**零写入**，排作业等于让 worker 白跑一轮整文档重算。幂等靠这一条 + 可复算的 `batch` 一起成立：
重放同一发 POST 第二次走 `already`，既不写行也不排新作业。`batch` 用 `grant:{grant_id}` 而
**不用 uuid4**——uuid 会让每次重放都多排一条作业（键不同了），而键只由整数 id 拼才满足规矩 14。

**四、主体标识只走 `principals.principal_ref`（规矩 16），且它在最前面过角色闸。**
闸排第一不是为了省一次查询，是为了**不可枚举**：让「你不是管理员」的请求先于任何存在性判定返回，
越权者就拿不到「这个 document_id 存在吗」的差异。

**五、这两张表存的是**原始标识**，不是索引侧那个复合串**（2026-12-14 步 S 真栈炸出来后补）：
`acl_grant.principal_ref` 与 `document_acl.principal_ref` 两列都存 `9`，`user:9` 只活在 Milvus 的
principals 数组里（列注释 `db/models/acl.py:73`、读侧 `materialize._read_grants` 与
`retrieval/citations_rows.py:220` 都是「拿到裸 id 再拼一次」）。写侧第一版把
`compose_principal_ref(...)` 的**产物**直接落库，读侧于是每轮都把那条授权判成脏值报 409，
`document_acl` 一字不动——症状不是报错而是**授权加了却永不上效**，且替身级全绿（期望值是照着
写侧输出抄的，两边一起错）。所以现在的口径是：`principal_ref` 仍是唯一的校验与归一地点（规矩 16
不破），但入库的是它拆回来那一段。`parse_principal_ref` 是它的逆函数，走「拼一遍再拆回来」而不是
`str(principal_id)`，是为了让归一化判据（`"007"` → `"7"`）继续只有 `principals.py` 一处产地。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import String, cast, delete, select
from sqlalchemy.exc import IntegrityError

from kb.core.errors import ConflictError, NotFoundError, ValidationError
from kb.db.models import AclGrant, Department, Document, Label, User
from kb.db.models.acl import GRANT_REASON_MAX_LENGTH
from kb.db.models.enums import PrincipalType
from kb.workers.dispatch import dispatch_acl_change

from .guards import positive_id, require_grant_admin
from .principals import AclTrigger, parse_principal_ref
from .principals import principal_ref as compose_principal_ref

if TYPE_CHECKING:
    from sqlalchemy.orm import Session


class GrantResult(StrEnum):
    """一次写操作的**前态**。四个值都是 200——它们是结果分类，不是错误。

    为什么不编码成 201 / 204：`POST /v1/documents` 已定下「成功码恒 200，调用方分支的是布尔事实
    住在 `data` 里」（`rules/http-entry.md`）。把「新建还是复用」搬进状态码，等于要求每个客户端
    写一遍状态码分支还看不出为什么。
    """

    CREATED = "created"
    ALREADY = "already"
    REVOKED = "revoked"
    ABSENT = "absent"


@dataclass(frozen=True)
class GrantChange:
    """写操作的回执。

    `grant_id`：`created` / `already` / `revoked` 是那一行的 id，`absent` 是 `None`（没有行可给，
    回显请求里的 id 会让调用方以为库里有一条）。端点需要它，是为了让 `already` 那一支也能撤销
    ——调用方否则只能先 GET 一次再猜是哪条。
    `job_id`：本次排出来的 `ACL_RECOMPUTE`；`already` / `absent` 恒 `None`（口径三）。
    """

    result: GrantResult
    grant_id: int | None
    job_id: int | None


@dataclass(frozen=True)
class GrantEntry:
    """列表里的一行。四格都是**写侧的输入**，于是「GET 一遍 → 照着改」这条闭环不需要额外字段。

    没有 `created_at` / `created_by`：全仓响应里至今没有一个时间戳字段（本机清点 2026-12-13），
    在此新立一套「naive UTC 的 ISO 文本」对外口径属另一件事——时刻属审计面，与 `audit_log` 那一轮
    一起给。这是**范围**不是遗漏。
    """

    grant_id: int
    principal_type: str
    principal_ref: str
    # 库里那一列的**原样值**（裸 id，`9`，不是 `user:9`）。列里躺着脏值时也原样回显，
    # 不重新拼——见 `list_grants` 那句「原样回显而非重新拼串」。
    reason: str | None


#: `batch` 前缀。整串形如 `grant:1204`，与受理侧 `intake:{version_id}` 同形（规矩 14：
#: 键只由整数 id / 枚举 value 拼）——**冒号写在 f-string 里而不是前缀里**，与
#: `services/ingest/intake.py:_INTAKE_BATCH_PREFIX` 同一个拼法；两处一套写法才不会被下一个人
#: 抄成 `grant::1204`。`recompute.dedupe_key` 把 trigger 拼在 batch 之前，所以同一条 grant 的
#: 「加」与「撤」是两个键，不会互相吞。
_GRANT_BATCH_PREFIX = "grant"

#: 本端点可写的主体类型。`everyone` 不在里面：`everyone:*` 是**档位**的产物
#: （`principals.effective_document_principals` 在 `acl_level=PUBLIC` 时加进去），
#: 不是一条授权。开这一格会让「全员可见」有两个写法（改档位 / 加一条 everyone 授权），
#: 而撤销其中一个不生效——管理员会看到一条「撤掉了但文档还是公开」的文档，无从解释。
_WRITABLE_PRINCIPAL_TYPES: frozenset[PrincipalType] = frozenset(
    {PrincipalType.USER, PrincipalType.DEPARTMENT, PrincipalType.LABEL}
)


def add_grant(
    session: Session,
    *,
    tenant_id: int,
    operator_id: int,
    document_id: int,
    principal_type: PrincipalType,
    principal_id: int,
    reason: str,
    request_id: str | None = None,
) -> GrantChange:
    """给一篇文档加一条显式授权；已存在则回 `already`，不重复写、不重复排作业。

    守卫次序是硬的，前三步全在任何锁之前：角色闸 → 形状 → 主体存在性 → 才碰 `document` 行锁。

    `request_id` 透传给派发的 ACL 作业（0010 起），与 `operator_id` 一样是「哪一发请求做的」的
    两个侧面（一个是人，一个是请求）。**`already` 那一支不派发也就不写**：那一行的 id 属于
    第一次排起它的请求，与 `workers/queue.py:enqueue` 的「幂等命中不覆盖」同一条判定。
    """
    require_grant_admin(session, tenant_id=tenant_id, user_id=operator_id)
    positive_id(document_id, name="document_id")
    positive_id(principal_id, name="principal_id")
    kind = _writable_subject(
        session,
        tenant_id=tenant_id,
        principal_type=principal_type,
        principal_id=principal_id,
    )
    note = _checked_reason(reason)
    # 规矩 16：主体串的拼法只有这一个产地。放在形状校验之后，是因为它抛裸 `ValueError` 的四种入参
    # （非正、非数字、slug、超过 BIGINT 上限）到这里都已被挡掉：第一与第四由 `guards.positive_id`
    # （上界那一条 2026-12-13 起也住在服务层，不依赖 pydantic 那一层），第二与第三由
    # `_writable_subject` 的枚举收窄。所以**从任何通路**进来都不会出现「principal_ref 抛
    # ValueError → 生产 500」；步 C' 的名册写端与运维脚本绕过 pydantic 直调本函数时同样成立。
    #
    # 拼完立刻拆回裸 id 再入库（模块口径五）：`acl_grant.principal_ref` 存的是 `9` 而不是 `user:9`，
    # 后者只活在索引侧。真正落库的是 `identity`，`composed` 只当校验与归一化的载体。
    composed = compose_principal_ref(kind, principal_id)
    _, identity = parse_principal_ref(composed)

    _lock_document(session, tenant_id=tenant_id, document_id=document_id)

    result, grant_id = _write_grant_row(
        session,
        tenant_id=tenant_id,
        document_id=document_id,
        kind=kind,
        identity=identity,
        reason=note,
        operator_id=operator_id,
    )
    if result is GrantResult.ALREADY:
        return GrantChange(GrantResult.ALREADY, grant_id=grant_id, job_id=None)

    job = dispatch_acl_change(
        session,
        tenant_id=tenant_id,
        trigger=AclTrigger.GRANT_ADDED,
        document_id=document_id,
        batch=f"{_GRANT_BATCH_PREFIX}:{grant_id}",
        request_id=request_id,
    )
    return GrantChange(
        GrantResult.CREATED,
        grant_id=grant_id,
        # 今天恒非 None（`GRANT_ADDED` 在计划表里排作业）。写成 `job.id` 会让「计划表哪天改成
        # 不排队」炸成 AttributeError，而 None 恰恰是那件事**应该**让调用方看见的形状：
        # 授权落了、没人去重算。
        job_id=None if job is None else int(job.id),
    )


def _write_grant_row(
    session: Session,
    *,
    tenant_id: int,
    document_id: int,
    kind: PrincipalType,
    identity: str,
    reason: str,
    operator_id: int,
) -> tuple[GrantResult, int]:
    """落那一行，返回 `(前态, grant_id)`。前态只有 `created` 与 `already` 两种。

    `identity` 是**裸标识**（`9`），不是索引侧的复合串（`user:9`）——名字刻意不叫 `ref`，
    因为本仓里 `principal_ref` 这个名字同时指「那一列」与「拼串函数」，而这一格两者都不是
    （模块口径五）。

    拆成独立函数不只是「`add_grant` 太长」：这一段的三条不变式（savepoint 不是提交、撞约束要
    回读、回读落空必须原样抛）各有一句理由，混在编排里就会变成「注释比代码长的一段」。
    """
    existing = _find_grant(
        session, tenant_id=tenant_id, document_id=document_id, kind=kind, identity=identity
    )
    if existing is not None:
        return GrantResult.ALREADY, existing

    try:
        # savepoint 不是 commit：它只 RELEASE 到本嵌套点，HTTP 侧的提交点仍是
        # `core/db_sync.get_session`（`tests/test_app.py` 的事务配额表按 `.commit()` 调用数钉，
        # 这里不添格子）。
        with session.begin_nested():
            grant = AclGrant(
                tenant_id=tenant_id,
                document_id=document_id,
                principal_type=kind,
                principal_ref=identity,
                reason=reason,
                created_by=operator_id,
            )
            session.add(grant)
            session.flush()
            grant_id = int(grant.id)
    except IntegrityError:
        # 预检与插入之间有缝（并发同键，或 `FOR UPDATE` 在 SQLite 上是 no-op）。按规矩 12 回读再判：
        # 撞的确实是 `uq_acl_grant_document_principal` 就是 `already`；回读仍为空说明撞的是**别的**
        # 约束，那不是客户端能改的形状，原样上抛换 500 + 日志，别把它粉成一次幂等成功。
        # **不需要**像 `workers/queue.py:_new_job` 那样再 `session.expunge(job)`：2026-12-13 实测
        # （SQLAlchemy 2.1.10 + SQLite，`/tmp/probe_savepoint_expunge.py`）存盘点回滚已把那个
        # pending 对象移出 session（`loser in session` → `False`，随后的 flush 不再插第二遍），
        # 那里那句 expunge 在 2.1 上是 no-op。别照着它「补齐」成一处永不生效的防御。
        raced = _find_grant(
            session, tenant_id=tenant_id, document_id=document_id, kind=kind, identity=identity
        )
        if raced is None:
            raise
        return GrantResult.ALREADY, raced
    return GrantResult.CREATED, grant_id


def revoke_grant(
    session: Session,
    *,
    tenant_id: int,
    operator_id: int,
    document_id: int,
    grant_id: int,
    request_id: str | None = None,
) -> GrantChange:
    """撤一条授权。不存在则回 `absent`——撤销是幂等的，第二次不该是 404。

    **按 id 撤而不是按主体撤**，且响应回 `absent` 而非 404：授权集合是管理员的账面，
    一条已经不在账上的行没有「未找到」的意义——把它报成错误会让「重试一次撤权」的脚本必须
    专门接 404，而那个脚本真正想知道的只是「现在他没权限了」。

    `request_id` 与 `add_grant` 同一条口径（透传给派发的作业，`absent` 那一支不派发也就不写）。
    **写在这里要把射程说窄**：授权写端今天**不产审计行**（`AuditLog(...)` 的构造点只有
    `services/auth/audit.py` 与 `services/agent/ledger.py` 两族），而 `acl_grant.created_by`
    只在**加**那一支写、且记的是人不是一发请求——撤权走批量 `DELETE`，那一行连 tombstone 都不留。
    所以「这一发撤权排出的重算作业属于哪一次请求」在库里今天只有作业行那一枚 `request_id`，
    而它**不等于**「撤权操作本身留了痕」：后者要的是审计行，仍是在册未落的那格（`docs/handoff/`）。
    """
    require_grant_admin(session, tenant_id=tenant_id, user_id=operator_id)
    positive_id(document_id, name="document_id")
    positive_id(grant_id, name="grant_id")

    _lock_document(session, tenant_id=tenant_id, document_id=document_id)

    # 只取 id，且是锁定读：读 `principal_type` 会在这张表碰上脏值时于行加载期抛裸
    # `LookupError` → 用户侧 500（SQLite 那支；MySQL 那支不抛、静默折成空串——规矩 11
    # 的两种坏法都收在窄读里），于是「修掉那条脏授权」变成不可能。
    locked_id = session.execute(
        select(AclGrant.id)
        .where(
            AclGrant.tenant_id == tenant_id,
            AclGrant.document_id == document_id,
            AclGrant.id == grant_id,
        )
        .with_for_update()
    ).scalar_one_or_none()
    if locked_id is None:
        return GrantChange(GrantResult.ABSENT, grant_id=None, job_id=None)

    # 批量 DELETE 而非 `session.delete(obj)`：后者要求先加载实体，正是上面那道脏值陷阱。
    # 谓词两条都带——`tenant_id` 是隔离键（规矩 14），`document_id` 挡「拿 A 库的 grant_id
    # 去 B 文档下撤」这种越界坐标（那条行确实存在，但不该被这次请求撤掉）。
    session.execute(
        delete(AclGrant).where(
            AclGrant.tenant_id == tenant_id,
            AclGrant.document_id == document_id,
            AclGrant.id == locked_id,
        )
    )
    session.flush()

    job = dispatch_acl_change(
        session,
        tenant_id=tenant_id,
        trigger=AclTrigger.GRANT_REVOKED,
        document_id=document_id,
        batch=f"{_GRANT_BATCH_PREFIX}:{locked_id}",
        request_id=request_id,
    )
    return GrantChange(
        GrantResult.REVOKED,
        grant_id=int(locked_id),
        job_id=None if job is None else int(job.id),
    )


def list_grants(
    session: Session, *, tenant_id: int, operator_id: int, document_id: int
) -> tuple[GrantEntry, ...]:
    """一篇文档当前的授权集。响应里出现主体串，所以它同样在角色闸后面。

    **这是全仓唯一一处正面回答「谁能看这篇」**。`whoami` 刻意只给计数、`/v1/search` 刻意不外发
    `principals`（`api/search.py` 口径三），理由都是「主体集是裁决结果，不是给普通调用方的
    情报」。所以本端点必须过 `require_grant_admin`——否则一条 `GET` 就把上面两处的所有克制作废。

    **不取 `FOR UPDATE`**，与另外三个入口相反，理由是具体的：`get_session` 在响应**之后**才提交，
    于是读请求会把 `document` 主行的锁按住整个响应期；而 `materialize._read_document_facts` 对
    同一行加的是排他锁，一次慢客户端的 GET 就此挡住这篇文档的整轮重算。列表要的是「刚才那次写
    之后账面长什么样」，不是「与索引逐字节一致」——一致性由 `acl_version` 与重算作业说话，不由
    一把读锁说话。
    """
    require_grant_admin(session, tenant_id=tenant_id, user_id=operator_id)
    positive_id(document_id, name="document_id")
    # 文档不存在 → 404，与写侧同句：一个连文档都不存在的坐标，不该由 GET 先回答「有，但没授权」。
    _read_document(session, tenant_id=tenant_id, document_id=document_id)

    rows = session.execute(
        select(
            AclGrant.id,
            cast(AclGrant.principal_type, String()),
            AclGrant.principal_ref,
            AclGrant.reason,
        )
        .where(AclGrant.tenant_id == tenant_id, AclGrant.document_id == document_id)
        .order_by(AclGrant.id)
    ).all()

    entries: list[GrantEntry] = []
    for raw_id, raw_type, raw_ref, raw_reason in rows:
        try:
            kind = PrincipalType(str(raw_type))
        except ValueError:
            raise _unreadable_grant_row(int(raw_id), raw_type=raw_type) from None
        entries.append(
            GrantEntry(
                grant_id=int(raw_id),
                principal_type=kind.value,
                principal_ref=str(raw_ref),
                reason=None if raw_reason is None else str(raw_reason),
            )
        )
    return tuple(entries)


def _writable_subject(
    session: Session, *, tenant_id: int, principal_type: PrincipalType, principal_id: int
) -> PrincipalType:
    """把主体类型收窄到「本端点可写」的那三档，并确认主体在本租户里真存在。

    两件事合在一个函数里是有意的：可写集合与「去哪张表查存在性」是同一份知识的两半，
    分两处维护迟早漂移成「允许某一档但没有对应的存在性检查」——那一档就此变成一条
    永远不生效的授权，而这正是 `db/models/acl.py` 开头那段「归属端必须存在」点名的形状。

    两条都是 422 而不是 409：主体是**客户端这次填的坐标**，坏了要它改；409 那一族留给
    「库里现在是什么」（见 `api/identity.py` 那条「判据与 ACL 侧刻意各写一份」的分界）。
    """
    if principal_type not in _WRITABLE_PRINCIPAL_TYPES:
        raise ValidationError(
            "该主体类型不能由授权接口写入；要全员可见请把文档的可见性档位调成公开"
        )
    if principal_type is PrincipalType.USER:
        present = session.execute(
            select(User.id).where(
                User.tenant_id == tenant_id, User.id == principal_id, User.deleted_at.is_(None)
            )
        ).scalar_one_or_none()
    elif principal_type is PrincipalType.DEPARTMENT:
        present = session.execute(
            select(Department.id).where(
                Department.tenant_id == tenant_id,
                Department.id == principal_id,
                Department.deleted_at.is_(None),
            )
        ).scalar_one_or_none()
    else:
        present = session.execute(
            select(Label.id).where(
                Label.tenant_id == tenant_id, Label.id == principal_id, Label.deleted_at.is_(None)
            )
        ).scalar_one_or_none()
    if present is None:
        raise ValidationError(
            f"{principal_type.value} 主体在本租户内不存在或已删除：{principal_id}"
        )
    return principal_type


def _checked_reason(reason: str) -> str:
    """授权理由的两道闸里的这一道（另一道是 `api/acl.py` 的 pydantic `max_length`，同一个
    `GRANT_REASON_MAX_LENGTH`）。列可空而这里要求非空：`models/acl.py` 那句「半年后为什么他能看
    必须有答案」是这张表存在的理由，口子留给历史行，不留给新写。

    长度按码点数：MySQL 的 `VARCHAR(255)` 在 utf8mb4 下数的也是**字符**，两边同判据。
    存 strip 后的串，否则同一句话的两种空白写法会在审计里被当成两条不同的理由。
    """
    token = reason.strip()
    if not token:
        raise ValidationError("授权理由不能为空：半年后「为什么他能看」需要一条答案")
    if len(token) > GRANT_REASON_MAX_LENGTH:
        raise ValidationError(
            f"授权理由不得超过 {GRANT_REASON_MAX_LENGTH} 字，收到 {len(token)} 字"
        )
    return token


def _lock_document(session: Session, *, tenant_id: int, document_id: int) -> None:
    """`FOR UPDATE` 锁住文档主行。两个理由，缺一个都会静默出错。

    1. **锁序**：全仓写 `document` 及其下游的通路都从主行开始
       （`services/ingest/activation.py` 与 `materialize._read_document_facts`），本模块跟着同一条
       序就不会与重算作业互锁。加锁点放在任何 grant 读写**之前**，让「预检 + 插入」成为一个整体。
    2. **可见性**：MySQL 默认 REPEATABLE READ 下普通读用事务第一次一致性读建立的视图，
       而本事务的第一次读是角色闸那句 `SELECT user`——它早于任何锁。所以紧随其后的 grant 普通读
       **可能看不见**并发提交的那一行。锁定读不受该视图约束（同 `indexing/vectorize.py` 口径 9、
       `materialize` 的那条 `for_update`）。SQLite 上 `FOR UPDATE` 是 no-op，真串行属真栈未验项。

    缺行 / 跨租户 / 已软删 **同报一个 404 同句**：分开报就让「这篇文档存在吗」变成可探测的问题
    （`materialize._read_document_facts` 同一理由，只是那里报 409——它的读者是作业，要的是
    「别再重跑」；这里的读者是客户端，要的是「你指的文档不在」）。
    """
    _read_document(session, tenant_id=tenant_id, document_id=document_id, for_update=True)


def _read_document(
    session: Session, *, tenant_id: int, document_id: int, for_update: bool = False
) -> None:
    stmt = select(Document.id).where(
        Document.id == document_id,
        Document.tenant_id == tenant_id,
        Document.deleted_at.is_(None),
    )
    if for_update:
        stmt = stmt.with_for_update()
    if session.execute(stmt).scalar_one_or_none() is None:
        raise NotFoundError(
            "文档不存在",
            detail={"tenant_id": tenant_id, "document_id": document_id},
        )


def _find_grant(
    session: Session,
    *,
    tenant_id: int,
    document_id: int,
    kind: PrincipalType,
    identity: str,
) -> int | None:
    """按唯一键锁定读那一行的 id。只取 id，不碰实体——理由同 `revoke_grant` 里的脏值那一条。

    谓词三条就是 `uq_acl_grant_document_principal` 的三列，所以这条读走唯一索引、
    在 InnoDB 上顺带对未存在的那一行加 next-key 锁，让「查了再插」是原子的。`tenant_id` 那一条
    不进索引，是隔离键的兜底（规矩 14：谓词里必须带 tenant）。
    """
    return session.execute(
        select(AclGrant.id)
        .where(
            AclGrant.tenant_id == tenant_id,
            AclGrant.document_id == document_id,
            AclGrant.principal_type == kind,
            AclGrant.principal_ref == identity,
        )
        .with_for_update()
    ).scalar_one_or_none()


def _unreadable_grant_row(grant_id: int, *, raw_type: object) -> ConflictError:
    """列表读到一行 `principal_type` 认不出的授权。

    与 `materialize._unreadable_grant` 同族判据（**报错而不是跳过**：跳过会让管理员看到一份
    「少一条」的账面，照着它删完还以为收干净了），但指向的是 `grant_id` 而不是「第几条」。
    这不是措辞偏好：materialize 的读者是 worker，它把编号写进 `ingest_job.last_error` 让人去
    **修数据**；这里的读者是拿着 HTTP 客户端的管理员，他唯一的动作是**撤掉那条**，而 `revoke_grant`
    刻意不读 `principal_type`（口径四的反面：写侧要撤得掉脏行），所以那句处置在 API 上真做得动。
    给一个「第 N 条」的位置反而指不回——列表整体 409，管理员眼里没有第几条。

    `grant_id` 进 `message` 不违反「内部标识只进 `detail`」：它就是本端点正常响应里的
    `data.grants[].grant_id`，是对外字段而不是内部结构。**表名不进 message**（materialize 那句
    「先修 acl_grant」在 worker 侧成立、在 HTTP 侧是把 schema 发给客户端），脏值本身只截断进
    `detail`，走 `register_error_handlers` 那句 `logger.warning`。
    """
    return ConflictError(
        f"编号 {grant_id} 的授权记录主体类型读不懂，先按该编号调 DELETE 撤掉它再重查",
        detail={"grant_id": grant_id, "principal_type": str(raw_type)[:64]},
    )


__all__ = [
    "GrantChange",
    "GrantEntry",
    "GrantResult",
    "add_grant",
    "list_grants",
    "revoke_grant",
]
