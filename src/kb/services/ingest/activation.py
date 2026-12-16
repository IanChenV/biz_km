"""版本激活：把「这一版对外生效」写进 MySQL，并顺带把主体集物化出来。

导入链的最后一跳（`JobKind.INDEX`）。EMBED 的结算已经做完它那一侧的一切——块整版放行
（`Chunk.is_active`）、`document_version.status` 推到 READY、记下 `indexed_at`——但「这一版是
对外的那一版」这件事此前**没有任何代码写过**：`DocumentVersion.is_active` 与
`Document.current_version_id` 在本步之前全仓零写者（只有 `tests/test_db_content.py` 手改）。
没有这一跳，一篇文档在库里「算好了」而在系统里
「不存在」——召回谓词读的是索引行的 `is_active`（`vectorstore/filters.py`），而索引行的可见性
最终要由这份 MySQL 事实解释。本模块因此是这两列的**唯一写者**。

五个口径，前两条是这一层的存在理由：

1. **激活与物化是两件事，顺序不能反。** 导入链一路跑到底，`document_acl` 也不会有这一版的行：
   `materialize_document_acl` 的既有调用方只有 `workers/hop_acl.py`（ACL_RECOMPUTE 那一跳），而
   排那条 job 的 `dispatch_acl_change` 在本步之前零生产调用方——**「没人派发」才是主体集空着的
   成因**，不是「没有物化代码」。检索侧的 `array_contains_any(principals, ...)` 于是永远匹配不上。
   激活前先
   物化，是让「放行」与「放行给谁」在同一次作业里落住；反过来排（先翻列再物化，或干脆不物化）
   会留下一个已生效但主体集为空的版本——那既不是「无人可见」也不是「全员可见」，是一个两侧
   都读不懂的形状。
2. **只做首个版本生效**（P6 第二轮的范围裁决，不是待修缺陷）。同文档另有 active 版本 →
   `ActiveVersionConflictError`（409 且**永久**）。理由不是省事而是躲开一种双真相：索引侧的
   `is_active` 只有「置真」一条路（`vectorstore/client.py:activate_chunks`），MySQL 的降档
   **投影不到 Milvus**，就地换版会得到「MySQL 说新版生效、召回的是旧版」。这条缺口登记在
   `.claude/rules/ingest.md`「仍未落的」第一条：接「重新导入产生 v2」的那天要先补索引侧的降档，
   而不是先放开这里。
3. **全局锁序是 `document` → `document_version`**，与 `materialize_document_acl` 内部同序。
   两处都对该 document 行取 `FOR UPDATE`，同事务重入安全；反过来排（先锁版本再锁文档）会与
   并发跑动的 ACL 作业形成环形等待，在真库上表现为一被死锁牺牲、看起来像「随机抖动」。
4. **只做 MySQL，一个索引 RPC 都不发。** 主体集与索引行的同步是 ACL_RECOMPUTE 那一跳的事
   （由 `workers/hop_index.py` 在同一次事务里派发）。因此 CLAUDE.md 规矩 13（索引侧读要显式
   `Strong`）在本模块**根本不适用**——本模块不读索引。这件事值得写死，因为「激活」这个名字
   很容易让人以为它顺手要把索引翻一下。
5. **只 flush 不 commit**（规矩 5）。worker 侧的提交点全部住在 `workers/` 里，由
   `tests/test_workers_claim.py` 的事务配额表按数量钉；
   在这里提交会把同批别的未结算写入一起落掉，并把「激活 + 派发」的原子性拆成两半。

判据一律是**回读**而不是 rowcount（规矩 12）：`values(is_active=True)` 对一行本就 active 的记录，
「MySQL 报改变 0 行、SQLite 报匹配 1」这个归因**已于 2026-12-16 步 C' 撤掉**——经本仓通路
（SQLAlchemy 的 MySQL dialect 连接期硬 OR 进 `CLIENT.FOUND_ROWS`）两侧报的都是**匹配数**，
所以那种重放在两根管子上都是 1，量不出方言差。处置不变、理由换了：回读之所以必要，
是因为**照计数判重放要选对一个数**（这一句的 `is_active` 是布尔，1 与 0 谁代表「本来就 active」
取决于谓词），而回读直接问「库里现在是什么」，不依赖任何口径。裸 `pymysql` 确实报改变数，
那是「同一台库、两根管子两个数」，不是方言。
同理 `replayed` 取自**写前读**，不取自「这次改了几行」。

重放的物化成本要说清：同一条 job 第二轮会再跑一遍 `materialize_document_acl`（幂等，
`rows_written / rows_deleted` 归零，且本跳一个索引 RPC 都不发）。这是把「权限收敛」与
「版本放行」绑进一次作业换来的代价——拆成两次就要一个中间态，而那个中间态正是第 1 条要躲的。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import String, cast, select, type_coerce, update
from sqlalchemy.orm import Session

from ...db.models import Document, DocumentVersion
from ...db.models.common import require_naive_utc
from ...db.models.enums import VersionStatus
from ...workers.checks import require_positive_id
from ..acl import Materialization, materialize_document_acl
from .errors import ActiveVersionConflictError
from .states import StateConflictError, StatusWriter, authorize, entry_states, require_entry

__all__ = ["ActivationResult", "activate_version"]

#: 激活的目标档。`exit_states(StatusWriter.INDEX)` 有两个值（READY 与 STALE），本跳只走前者——
#: 降档（`READY → STALE`）是回滚链路的另一半，属多版本替换那一轮（见模块 docstring 第 2 条）。
_GOAL = VersionStatus.READY


@dataclass(frozen=True, slots=True)
class ActivationResult:
    """一次激活的账目。**只装标量与一个 frozen 值对象**，不挂 ORM 实体。

    挂对象的返回值一旦被调用方在会话关闭后读属性就是 `DetachedInstanceError`——HTTP 侧的 fixture
    会话与 worker 的结算会话都会关（`intake.IntakeResult` 同一条理由，字段形状也照它）。

    `status_before` 是**原始字符串**而不是 `VersionStatus`：脏值在入口判定前就要报出去，把它折成
    枚举会把「查谁绕过 ORM 写了这一行」变成构造期的 `ValueError`（规矩 11）。

    `rolled_back` 与 `replayed` 是两个事实，不共用一个字段（规矩 10）：前者说「这一版此前是
    STALE，本次把它请回来」（`INDEX` 是唯一能走这条边的写者），后者说「这一版本来就已生效，
    本次什么都没改」。留痕按这两个词分族——合并后运维分不清「租约抖了」与「有人回滚了一次发布」。

    `materialized` 整个带出去而不是摘几个字段：`emptied` 是 hop 侧留痕的唯一依据，而
    `acl_version` / `principals` 是它下游那一跳（ACL_RECOMPUTE）的账目。物化对象本身是 frozen
    值对象，不挂实体，所以不违反上面那条。
    """

    tenant_id: int
    document_id: int
    version_id: int
    status_before: str
    rolled_back: bool
    replayed: bool
    materialized: Materialization


@dataclass(frozen=True, slots=True)
class _VersionSlot:
    """写前从 `document_version` 读到的三列。窄读 + `cast`，绝不加载实体（规矩 11）。"""

    status_raw: str
    is_active: bool
    owner_document_id: int


def activate_version(
    session: Session,
    *,
    tenant_id: int,
    document_id: int,
    version_id: int,
    now: datetime,
) -> ActivationResult:
    """把 `version_id` 写成该文档的现役版本，并同步物化它的主体集。

    守卫次序按「最便宜的排最前，且在第一条 SQL 之前」：四个入参形状 → 读文档指针 → 读版本槽 →
    配对 → 脏值 → 入口集 → 现役位扫描 → 物化 → 两条写 + 两次回读。**任何一步失败都保证没写过
    任何一列**，因此这条链可以被 worker 原样重放。

    跨租户报的是「本租户下没有这一行」而不是「无权」：这一层的坐标取自 `ingest_job` 载荷而非
    客户端，不是 API 面；分开报的价值是「哪个坐标没对上」，运维照名字去找就行。
    """
    tenant = require_positive_id("tenant_id", tenant_id)
    document = require_positive_id("document_id", document_id)
    version = require_positive_id("version_id", version_id)
    clock = require_naive_utc(now, name="now")

    pointer_before = _read_pointer(session, tenant_id=tenant, document_id=document)
    slot = _read_version_slot(session, tenant_id=tenant, version_id=version)
    _require_pairing(slot, document_id=document, version_id=version)

    before = _require_known_status(slot.status_raw, version_id=version)
    require_entry(StatusWriter.INDEX, before)
    _require_no_occupier(session, tenant_id=tenant, document_id=document, version_id=version)

    materialized = materialize_document_acl(
        session, tenant_id=tenant, document_id=document, now=clock
    )
    # 「已生效」与「指针已指本版」**同时**成立才算重放。只看 is_active 会把「上一轮只写了一半」
    # 说成重放，那一轮的指针就永远没人补了（判据取写前读而不是 rowcount，理由见模块头）。
    replayed = slot.is_active and pointer_before == version
    rolled_back = before is VersionStatus.STALE

    _write_version_flag(session, tenant_id=tenant, version_id=version, rolled_back=rolled_back)
    _write_document_pointer(session, tenant_id=tenant, document_id=document, version_id=version)
    session.flush()

    return ActivationResult(
        tenant_id=tenant,
        document_id=document,
        version_id=version,
        status_before=slot.status_raw,
        rolled_back=rolled_back,
        replayed=replayed,
        materialized=materialized,
    )


# ---------------------------------------------------------------------------
# 写前读：三个谓词都在 SQL 层，不在 Python 层
# ---------------------------------------------------------------------------


def _read_pointer(session: Session, *, tenant_id: int, document_id: int) -> int | None:
    """锁住 document 行并读出当前现役指针。

    `FOR UPDATE` 在 SQLite 上被方言直接丢掉，所以本机证的是**谓词形状**（带 tenant_id、
    走 id 点查），真串行属步 L。软删不在这里判——`materialize_document_acl` 已把
    「缺行 / 跨租户 / 软删」折成同一个 `ConflictError`（不泄漏存在性），本层复制那道判断
    就是给同一条判据造第二个口径。
    """
    row = session.execute(
        select(Document.current_version_id)
        .where(Document.id == document_id, Document.tenant_id == tenant_id)
        .with_for_update()
    ).first()
    if row is None:
        raise StateConflictError(
            f"文档 {document_id} 在本租户下不存在，激活无从落笔",
            detail={"reason": "document_missing", "document_id": document_id},
        )
    value = row[0]
    return None if value is None else int(value)


def _read_version_slot(session: Session, *, tenant_id: int, version_id: int) -> _VersionSlot:
    """锁住版本行的三列。与上一步同序（document → document_version），见模块头第 3 条。

    谓词里**不带** `document_id`——归属是下一步 `_require_pairing` 的判定，不是这里的过滤条件。
    把它写进 WHERE，「版本属于别的文档」就会以「版本不存在」的名义报出去，而那是两种完全不同的
    排查方向：一条要说「这个坐标从没存在过」，另一条要说「job 载荷里的两个 id 配错了」（规矩 10）。
    """
    row = session.execute(
        select(
            cast(DocumentVersion.status, String()),
            DocumentVersion.is_active,
            DocumentVersion.document_id,
        )
        .where(
            DocumentVersion.id == version_id,
            DocumentVersion.tenant_id == tenant_id,
        )
        .with_for_update()
    ).first()
    if row is None:
        raise StateConflictError(
            f"版本 {version_id} 在本租户下不存在",
            detail={"reason": "version_missing", "version_id": version_id},
        )
    return _VersionSlot(
        status_raw=str(row[0]), is_active=bool(row[1]), owner_document_id=int(row[2])
    )


def _require_pairing(slot: _VersionSlot, *, document_id: int, version_id: int) -> None:
    """`version.document_id == document_id` 必须挡住。

    外键只保证 version 行存在，**不保证归属**：`document.current_version_id` 与
    `document_version.document_id` 之间的环用了 `use_alter`，配错在 DB 层静默合法。不挡就会把
    A 文档的指针指向 B 文档的版本，而两侧读起来各自都自洽。先例 `workers/queue.py:_require_target`。
    """
    if slot.owner_document_id == document_id:
        return
    raise StateConflictError(
        f"版本 {version_id} 不属于文档 {document_id}",
        detail={
            "reason": "pairing_mismatch",
            "document_id": document_id,
            "version_id": version_id,
            "actual_document_id": slot.owner_document_id,
        },
    )


def _require_known_status(status_raw: str, *, version_id: int) -> VersionStatus:
    """枚举外的值报 409 并指名「读不懂」，不许落到裸 `LookupError` 或 `ValueError`（规矩 11）。
    MySQL 是另一支：不窄读的话行加载不抛、脏值静默折成空串（规矩 11 的 MySQL 那支），
    窄读 + 这一道判定才是把那种沉默翻回可归因 409 的地方。

    与「档位合法但不在入口集」分两支（规矩 10）：前者要去查是谁绕过 ORM 写了这一行，
    后者是链路的正常时序。`require_entry` 收到脏值会把它当成一个合法档去比，那句话说的是
    「这一档不能开始激活」，而真相是「这一档不存在」。
    """
    try:
        return VersionStatus(status_raw)
    except ValueError as exc:
        raise StateConflictError(
            f"版本 {version_id} 的状态值读不懂：{status_raw!r}",
            detail={
                "reason": "unrecognized_status",
                "current": status_raw,
                "version_id": version_id,
            },
        ) from exc


def _require_no_occupier(
    session: Session, *, tenant_id: int, document_id: int, version_id: int
) -> None:
    """同文档若另有 active 版本就判死，且**排在物化与两条写之前**。

    `id != version_id` 是这条谓词的全部难点：漏掉它，目标自己就把自己当占位者，重放这条路
    第一条就撞死——而重放（租约超时后第二个 worker 重领）是常态不是边界。

    判的是「有别的行 active」，**不是**「指针非空」：后者会把「上一版被手工降档后重放」误判成
    冲突，而那是一次合法的修复。指针指向一行没在生效的版本 = 账目悬空，本跳照激活并顺手补住。

    扫描是锁定读（`FOR UPDATE`）：判死与放行之间若插进别人的一次激活，两种结果都会写「自己是
    现役」，那一文档就有两版 active。本机 SQLite 把锁丢掉，所以这条断的是形状，真串行属步 L。
    """
    occupier = session.execute(
        select(DocumentVersion.id)
        .where(
            DocumentVersion.tenant_id == tenant_id,
            DocumentVersion.document_id == document_id,
            DocumentVersion.id != version_id,
            DocumentVersion.is_active.is_(True),
        )
        .order_by(DocumentVersion.id)
        .limit(1)
        .with_for_update()
    ).scalar()
    if occupier is None:
        return
    raise ActiveVersionConflictError(
        f"文档 {document_id} 已有版本 {int(occupier)} 在生效，本跳不做替换",
        detail={
            "reason": "sibling_active",
            "document_id": document_id,
            "version_id": version_id,
            "occupier_version_id": int(occupier),
        },
    )


# ---------------------------------------------------------------------------
# 写：两条 UPDATE 各一张表，各配一条回读否决
# ---------------------------------------------------------------------------


def _write_version_flag(
    session: Session, *, tenant_id: int, version_id: int, rolled_back: bool
) -> None:
    """翻 `is_active`；回滚支**同时**写 `status`，且写在同一条 UPDATE 里。

    两支的 SET 形状不同，且这个不同是被测试钉住的：

    - 入口已是 READY 时只写 `is_active`。`status=READY` 是 EMBED 的 `_settle` 写的，自环再写一遍
      同值，把「状态列只有一个写者时它才是可解释的」（`workers/handlers.py` 口径 6）在字面上破掉，
      还给一次重放制造一条真变更。
    - 入口是 STALE 时必须一条语句写完 `status` 与 `is_active`。分两条就不是原子的：中间失败留下
      「档位 STALE 而已放行」的分裂行，而 `retrieval/citations.py` 明写 `status` 不参与判定
      （`is_active` 才是对外开关），**分裂不打报错**，只在后台显示成「这一版没生效」。

    谓词带 `tenant_id`（规矩 14）与「状态在入口集内」；状态那一半用 `type_coerce` 而不是 `cast`
    ——要的是「别给这一列套 Enum 结果处理器」，不是「让数据库做一次类型转换」，定案出处
    `services/indexing/chunks.py:_require_readable_enums`。`indexed_at` 两支都不许重述：那是
    「向量算完的时刻」，改成放行时刻会把早已索引完的文档显示成刚刚索引完。

    `authorize` 排在写之前：它挡的是**代码**的形状（本写者有没有资格写这一档），表改了而这里
    没跟上要炸成显式 bug，不是静默写错档。
    """
    if rolled_back:
        authorize(StatusWriter.INDEX, VersionStatus.STALE, _GOAL)
        values: dict[str, object] = {"status": _GOAL, "is_active": True}
    else:
        authorize(StatusWriter.INDEX, VersionStatus.READY, _GOAL)
        values = {"is_active": True}
    accepted = sorted(item.value for item in entry_states(StatusWriter.INDEX))
    session.execute(
        update(DocumentVersion)
        .where(
            DocumentVersion.id == version_id,
            DocumentVersion.tenant_id == tenant_id,
            type_coerce(DocumentVersion.status, String()).in_(accepted),
        )
        .values(**values)
    )
    _require_version_landed(session, tenant_id=tenant_id, version_id=version_id)


def _require_version_landed(session: Session, *, tenant_id: int, version_id: int) -> None:
    """回读判「放行标志真的在库里」，两支否决 reason 不互顶（规矩 10 / 规矩 12）。

    - 行整个没了 → `version_missing`：重放也不会更好，要查是谁删的。
    - 行还在而 `is_active` 不是 True → `activation_not_written`：我们的写被谁盖掉了，或谓词
      没匹配上（档位被并发推走了），等一等或查并发那头。

    压成一个码就看不出该查数据还是该查时序。
    """
    row = session.execute(
        select(DocumentVersion.is_active).where(
            DocumentVersion.id == version_id, DocumentVersion.tenant_id == tenant_id
        )
    ).first()
    if row is None:
        raise StateConflictError(
            f"激活时版本 {version_id} 的行已不在本租户下",
            detail={"reason": "version_missing", "version_id": version_id},
        )
    if bool(row[0]) is not True:
        raise StateConflictError(
            f"版本 {version_id} 的放行标志未被本次写入置真",
            detail={"reason": "activation_not_written", "version_id": version_id},
        )


def _write_document_pointer(
    session: Session, *, tenant_id: int, document_id: int, version_id: int
) -> None:
    """把文档的现役指针移过来，然后回读。

    排在版本列**之后**是有道理的：回读否决（`activation_not_written`）抛出时指针必须还是原样，
    否则库里就留下「文档指向一版没生效的版本」——那是本模块最不该制造的一种账目。
    """
    session.execute(
        update(Document)
        .where(Document.id == document_id, Document.tenant_id == tenant_id)
        .values(current_version_id=version_id)
    )
    landed = session.execute(
        select(Document.current_version_id).where(
            Document.id == document_id, Document.tenant_id == tenant_id
        )
    ).scalar()
    if landed is None or int(landed) != version_id:
        raise StateConflictError(
            f"文档 {document_id} 的现役指针没有落到版本 {version_id}",
            detail={
                "reason": "pointer_not_written",
                "document_id": document_id,
                "version_id": version_id,
                "current": None if landed is None else int(landed),
            },
        )
