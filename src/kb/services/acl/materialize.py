"""`document_acl` 的唯一生产者：把库现状投影成物化主体集。

与 `index_state.py` 是一对：那边读这张表算索引行的 `(principals, acl_version)`，这边写它。
分成两个模块而不是一个，是因为两侧的**失败方向相反**：

- 读侧宁可炸也不要少刷一条主体——静默收窄会被自己的内容指纹洗白，于是「版本没变而数组少
  了一串」，那个主体永久召不回（`index_state` 口径 3）。
- 写侧宁可多删一行也不要留下没人认领的旧主体——撤销不生效就是越权残留，而本模块正是这张表
  唯一的修复入口，在这里报错等于让脏行永久停摆。

同一份文件里同时写这两种策略，下一次改动必然把其中一侧「顺手对齐」成另一侧。

三条决定本模块形状的规矩：

1. **`acl_grant` 是人工授权的唯一真相，本表是它的投影。** 每轮按「文档事实 + 现存 grant」
   整批对齐，而不是增量修补——所以「撤销一条授权」的**唯一**含义是删掉那行 `acl_grant`，不需要
   也没人维护「同步删 document_acl」。反过来说：绕过本模块直写本表的行，下一轮重算会被收掉
   （这是特性，不是数据事故）。
2. **`source` 记的是「这条主体为什么在集合里」，不是「这一行归谁管」。** 档位基线与显式授权撞在
   同一主体时记 GRANT（`principals.effective_document_principals` 规则 2），于是调一次档位不会
   顺手撤掉管理员单开的那条形。删除谓词因此**不看 source**：不在目标集里就该摘掉。
3. **对齐写，而不是整批 delete + reinsert。** 按 `(类型, 标识)` 对齐：缺的插、多的删、只有
   source 变的走 UPDATE。这保住 `id` 与 `created_at`（审计要答得出「这条授权何时建立」），也不
   让每轮重算重建 `ix_document_acl_tenant_principal` 覆盖的行。
（2026-12-15 之前这里的主语是「每轮通讯录同步」，那一族随三家 IM 整族作废；换了主语，
会重写这批行的机制没换——凡是让主体集合变空的通路都会走到这里。）

只 flush 不 commit：调用方（ACL_RECOMPUTE handler）要把「写物化表」与「记 job 进度」放进同一个
unit of work。守卫全部排在第一条写之前，因此本模块报的 409 **不产生任何写入副作用**。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import String, cast, delete, select, update
from sqlalchemy.orm import Session

from kb.core.errors import ConflictError
from kb.db.models import AclGrant, Document, DocumentAcl
from kb.db.models.common import require_naive_utc
from kb.db.models.enums import AclLevel, PrincipalType

from .guards import positive_id
from .index_state import acl_version_of
from .principals import (
    NO_PRINCIPAL_REASON,
    AclEntry,
    DocumentAclInput,
    effective_document_principals,
    parse_principal_ref,
    principal_ref,
)

if TYPE_CHECKING:
    from collections.abc import Sequence


@dataclass(frozen=True, slots=True)
class Materialization:
    """一次物化的结果账目，直接喂给 `services/indexing/acl_sync`。

    `(tenant_id, document_id)` 一起走，而不是让下游再传一次租户：下一跳的两个索引操作
    （文档级读、文档级删）都按这一对坐标拼谓词。分开传就会出现「物化的是 A 租户的文档、
    同步时传了 B」——那不会报错，只会读到一份空索引集，然后汇报一次干净的「无需重写」。
    本对象里的这对坐标是 `_read_document_facts` **已经验过归属**的那一对，带着它走就没人
    有机会传错。

    `principals` 是**已拼好、升序、去重**的主体串，与 `read_acl_index_state` 读回的是同一批串
    （两侧分叉的代价见 `principals` 模块 docstring：索引写得进、表达式查不出）。

    `acl_version is None` 与 `emptied` 是同一件事的两种写法，两个字段都留着是因为下游读的是
    不同的东西：`emptied` 是**处置**（要摘索引行），`acl_version is None` 是**原因**（空集没有
    指纹，`acl_version_of` 直接拒）。合成一个字段的话，调用方只能靠「version 是不是 None」反推
    「那是清空还是压根没算」，而这两件事的处理完全不同。

    `rows_written` 含插入与 UPDATE 两类，`rows_deleted` 含「摘掉无主行」与「同一主体的两种写法
    合并」两类。**两者都为 0 才是真正的一轮空转**——幂等性靠这两个数断言，不靠 `updated_at`
    （那会被 ORM 的 onupdate 悄悄抬）。计数取自**我们自己算出的 id 清单**，不取
    `CursorResult.rowcount`（此处原先写的归因「MySQL 报**改变**行数、SQLite 报**匹配**行数」
    已于 2026-12-16 步 C' 撤掉：经本仓通路 SQLAlchemy 的 MySQL dialect 连接期硬 OR 进
    `CLIENT.FOUND_ROWS`，两侧报的都是匹配数，所以那句「上线第一次『值本来就都对』的重放会报 0」
    在本通路上不会发生）。处置不变、理由换成三条：`rowcount` 答的是「匹配了几行」而不是
    「本轮做了多少事」，这两件在「值本来就都对」那一批上就不是同一件事；它是**逐语句**的，
    把 INSERT 与 UPDATE 两类加起来还得自己分清归属；而同一台库上裸 `pymysql` 与命令行报的是
    **改变**数 ⇒ 记进日志的那个数在排障现场复现不出来（`vectorize.py` 同一条）。
    """

    tenant_id: int
    document_id: int
    principals: tuple[str, ...]
    acl_version: int | None
    emptied: bool
    rows_written: int
    rows_deleted: int

    def __post_init__(self) -> None:
        """`emptied` / 空 `principals` / `acl_version is None` 必须同时成立。

        为什么不放在调用方检查：`acl_sync` 拿这个对象裁决「发不发 `rewrite_chunk_principals`」，
        而那两个分支的**处置完全相反**（一是摘掉整篇文档的索引行，一是重写主体集）。
        一个「`emptied=False` 但 `principals` 为空」的实例会让它走进重写分支，在那一层
        抛「主体集合为空」——报错本身没错，但它指向的是索引层而不是刚构造出的这个对象，
        而真正的 bug 在三百行之外。构造期挡住，故障就落在制造它的地方。

        抛 `ValueError` 而不是 `AppError` 子类：这不是数据边界的事实（那三样在
        `materialize_document_acl` 里已经各自校验过），只有绕过该函数的代码能造出来，
        即「我们自己的 bug」。按 `services/indexing/errors.py` 的分界，那种错不该伪装成 4xx。
        """
        empty = not self.principals
        if self.emptied != empty or (self.acl_version is None) != empty:
            raise ValueError(
                "Materialization 的 emptied / principals / acl_version 三者不一致："
                f"emptied={self.emptied} principals={len(self.principals)} 项 "
                f"acl_version={'None' if self.acl_version is None else 'set'}"
            )


@dataclass(frozen=True, slots=True)
class _DocumentFacts:
    """重算要读的文档侧事实。只取三列，都不整实体加载（理由见 `_read_document_facts`）。"""

    acl_level: AclLevel
    owner_user_id: int | None
    owner_dept_id: int | None


@dataclass(frozen=True, slots=True)
class _ExistingRow:
    """`document_acl` 里现存的行。

    `ref` 为 `None` 表示这一行**读不懂**（slug 型标识、未知主体类型、`everyone` 带了别的占位）。
    `raw_ref` 是库里真正的字面量，可能是 `"007"` 这种非最简写法——它与归一后的 `ref` 不同时走
    UPDATE 改正，让脏写法在这一轮就自愈，而不是永久留在唯一索引里占一个位置。
    """

    row_id: int
    ref: str | None
    raw_ref: str
    source: str


def materialize_document_acl(
    session: Session,
    *,
    tenant_id: int,
    document_id: int,
    now: datetime,
) -> Materialization:
    """把一个文档的生效主体集重算进 `document_acl`。

    `now` 必须是 naive UTC，且**显式传入**而不是内部取 `utc_now()`：一轮重算写出的所有行共享
    同一个时间戳，运维按「哪一轮」筛 `document_acl` 才有落点（逐行取墙上时钟会给出互不相同的
    微秒值，等于没有轮次）。与 `vectorize_version` / `claim_next_jobs` 的时钟口径同一族。

    顺序是硬的，前四步全在第一条写之前：形状守卫 → 读文档事实 → 读 `acl_grant` → 算主体集。
    任何一步炸了都保证本表**一字未动**，作业重放不会看到「半批已替换」的中间态。
    """
    positive_id(tenant_id, name="tenant_id")
    positive_id(document_id, name="document_id")
    clock = require_naive_utc(now, name="now")

    facts = _read_document_facts(session, tenant_id=tenant_id, document_id=document_id)
    grants = _read_grants(session, tenant_id=tenant_id, document_id=document_id)
    entries, emptied = _resolve(facts=facts, grants=grants)

    written, deleted = _align(
        session,
        tenant_id=tenant_id,
        document_id=document_id,
        entries=entries,
        now=clock,
    )
    principals = tuple(entry.ref for entry in entries)
    return Materialization(
        tenant_id=tenant_id,
        document_id=document_id,
        principals=principals,
        acl_version=None if emptied else acl_version_of(principals),
        emptied=emptied,
        rows_written=written,
        rows_deleted=deleted,
    )


def _read_document_facts(session: Session, *, tenant_id: int, document_id: int) -> _DocumentFacts:
    """锁住文档主行读三列事实：档位、作者、归属部门。

    四条口径：

    1. **谓词带 tenant_id，且缺行 / 跨租户 / 已软删同报同一个 409。** 分开报会让「这篇文档存在
       吗」变成可探测的问题——A 租户拿 B 的 document_id 试探错误差异就够了。
    2. **`with_for_update()`**：同一文档的两个 ACL 作业（改档位与加授权几乎同时到达）不该互相
       穿插。SQLite 上它是 no-op，真串行要在 MySQL 8.4 上复验（与 `claim.py` 同先例）。
    3. **`acl_level` 走 `cast(..., String())` 逐列取原始串**，不在行加载期过 `Enum` 结果处理器：
       SQLite 上那会抛裸 `LookupError`，而 `core/errors.py` 只映射 `AppError`（2026-12-08 在
       indexing 与 retrieval 各炸过一次）；MySQL 上则不抛、静默折成空串（CLAUDE.md 规矩 11）
       ——两支都必须窄读。
    4. **作者取 `created_by`**：`Document` 没有 `owner_user_id` 列，「谁能看见自己的文档」这条基线
       用的就是导入者。`DocumentAclInput.owner_user_id` 是那个概念在表单上的名字，别以为这里读
       错了列。
    """
    row = session.execute(
        select(
            cast(Document.acl_level, String()),
            Document.created_by,
            Document.owner_dept_id,
        )
        .where(
            Document.id == document_id,
            Document.tenant_id == tenant_id,
            Document.deleted_at.is_(None),
        )
        .with_for_update()
    ).one_or_none()
    if row is None:
        raise ConflictError(
            f"文档 {document_id} 在本租户下无法重算权限，document_acl 未改动",
            detail={"tenant_id": tenant_id, "document_id": document_id},
        )
    raw_level, raw_owner_user, raw_owner_dept = row
    try:
        level = AclLevel(str(raw_level))
    except ValueError:
        raise ConflictError(
            f"文档 {document_id} 的可见性档位读不懂，document_acl 未改动",
            detail={
                "document_id": document_id,
                # 不回显脏值：它可能是别处写进来的任意长文本，原文只进日志（errors.py:75-77）
                "acl_level": str(raw_level)[:64],
            },
        ) from None
    return _DocumentFacts(
        acl_level=level,
        owner_user_id=None if raw_owner_user is None else int(raw_owner_user),
        owner_dept_id=None if raw_owner_dept is None else int(raw_owner_dept),
    )


def _read_grants(
    session: Session, *, tenant_id: int, document_id: int
) -> tuple[tuple[PrincipalType, str], ...]:
    """现读 `acl_grant`，逐条过 `principal_ref`。返回**原始**标识，归一交给拼串处。

    **不加 `deleted_at IS NULL`**：`AclGrant` 没有软删 mixin（撤销 = 真删行）。凭空加一条没有
    语义的条件，编译期不报错、运行期直接 `AttributeError`；比它更糟的写法是「哪天有人给这张表
    补了 SoftDeleteMixin 就顺手加上」——那会让一次部门撤销变成「行还在但没人认领」。

    脏值报 409 并指出**第几条**，与 `index_state._composed_ref` 同一形状；排序按 `id`，否则同一
    份未变的库两次读能报出不同的编号，运维照编号去找反而找不到。

    这里报错而不是跳过，是为了让 `acl_grant` 与 `document_acl` **不会各说各话**：跳过脏 grant 会
    算出一个「合法主体」的集合写进本表，看起来重算成功了，而管理员那条实际没生效，且没有任何
    痕迹指向那行脏数据。
    """
    rows = session.execute(
        select(
            cast(AclGrant.principal_type, String()),
            AclGrant.principal_ref,
        )
        .where(AclGrant.tenant_id == tenant_id, AclGrant.document_id == document_id)
        .order_by(AclGrant.id)
    ).all()

    grants: list[tuple[PrincipalType, str]] = []
    for position, (raw_type, raw_ref) in enumerate(rows, start=1):
        text = str(raw_ref)
        try:
            kind = PrincipalType(str(raw_type))
        except ValueError:
            raise _unreadable_grant(
                document_id, position, raw_type=raw_type, raw_ref=text
            ) from None
        try:
            principal_ref(kind, text)
        except ValueError:
            raise _unreadable_grant(
                document_id, position, raw_type=raw_type, raw_ref=text
            ) from None
        grants.append((kind, text))
    return tuple(grants)


def _unreadable_grant(
    document_id: int, position: int, *, raw_type: object, raw_ref: str
) -> ConflictError:
    return ConflictError(
        f"文档 {document_id} 的第 {position} 条显式授权读不懂，"
        "先修 acl_grant 再重跑，document_acl 未改动",
        detail={
            "document_id": document_id,
            "position": position,
            "principal_type": str(raw_type)[:64],
            "principal_ref_length": len(raw_ref),
        },
    )


def _resolve(
    *, facts: _DocumentFacts, grants: Sequence[tuple[PrincipalType, str]]
) -> tuple[tuple[AclEntry, ...], bool]:
    """算出生效主体集，返回 `(entries, emptied)`。

    走到这里，所有**能**抛 `ValueError` 的入参都已在前两个函数里校验过（档位是合法枚举、每条
    grant 都能拼成合规串），所以剩下的 ValueError 只有两种成因：空集，或者拼串函数本身被改坏。
    两者的处置不能混：把空集当错误 → 「部门撤销后无人可见」变成一个会烧光 `max_attempts` 的作业；
    把改坏当空集 → 摘掉整篇文档的索引行，用户视角等于文档凭空消失。所以不写裸
    `except ValueError`，而是比对 `NO_PRINCIPAL_REASON` 前缀——那个常量与 raise 在同一文件，
    改文案会当场炸一条用例，而不是悄悄改变这里的分支走向。
    """
    try:
        entries = effective_document_principals(
            DocumentAclInput(
                acl_level=facts.acl_level,
                grants=tuple(grants),
                owner_user_id=facts.owner_user_id,
                owner_dept_id=facts.owner_dept_id,
            )
        )
    except ValueError as exc:
        if not str(exc).startswith(NO_PRINCIPAL_REASON):
            raise
        # 裁决：空集不是错误，是「无人可见」。清表 + 摘索引行，由调用方按 emptied 处置
        return (), True
    return entries, False


def _align(
    session: Session,
    *,
    tenant_id: int,
    document_id: int,
    entries: Sequence[AclEntry],
    now: datetime,
) -> tuple[int, int]:
    """按 `(类型, 标识)` 把本表对齐到目标集，返回 `(写入条数, 删除条数)`。

    现存行的四种归宿，以及为什么不能合并成「先全删再全插」：

    - **目标里有、表里也有、写法与 source 都对** → 不碰。这一条让「主体集没变的文档」真的零
      写入；整批重建做不到（它每轮都给 `created_at` 换新值，审计上「这条授权何时建立」就没了）。
    - **写法或 source 不对** → UPDATE 那一两列。典型有两种：档位调整后作者那行从 LEVEL 变 GRANT
      （显式授权盖住基线）；库里存的是 `"007"` 而规范串是 `"7"`。走 DELETE + INSERT 会换掉主键与
      `created_at`，而它记的其实是同一件事。
    - **表里有、目标里没有** → DELETE。撤销授权、部门被撤销后收窄、以及读不懂的脏行都落这里。
      读不懂的行**摘掉而不是 409**（与 `_read_grants` 相反）：本模块是这张表的修复路径，在这里
      报错等于让脏行永久停摆，再没有入口能把文档 ACL 拉回与 `acl_grant` 一致。
    - **两条现存行归一成同一个主体**（`"007"` 与 `"7"`）→ 按 id 升序第一条认领目标，其余删掉。
      不这么做就会撞 `uq_document_acl_document_principal`，或者让「数组里存了哪串」与
      `acl_version` 对不上。

    `emptied`（目标集为空）时全部现存行自然进删除分支，不需要特判。

    三条语句的顺序是**删 → 改 → 插**，且都在 `session.flush()` 之前显式执行：唯一索引按
    `(document_id, principal_type, principal_ref)` 生效，先删才腾得出位置，而 `session.add()` 的
    插入要等 flush 才发出去——反过来就会让「新写法」撞上还没删掉的旧写法。
    """
    existing = _read_existing(session, tenant_id=tenant_id, document_id=document_id)
    desired = {entry.ref: entry.source.value for entry in entries}

    claimed: set[str] = set()
    to_delete: list[int] = []
    to_update: list[tuple[int, str, str]] = []
    for row in existing:
        if row.ref is None or row.ref not in desired or row.ref in claimed:
            to_delete.append(row.row_id)
            continue
        claimed.add(row.ref)
        canonical_ref = parse_principal_ref(row.ref)[1]
        if row.raw_ref != canonical_ref or row.source != desired[row.ref]:
            to_update.append((row.row_id, canonical_ref, desired[row.ref]))

    to_insert = tuple(ref for ref in desired if ref not in claimed)

    if to_delete:
        session.execute(
            delete(DocumentAcl).where(
                DocumentAcl.tenant_id == tenant_id, DocumentAcl.id.in_(to_delete)
            )
        )
    for row_id, canonical_ref, source in to_update:
        session.execute(
            update(DocumentAcl)
            .where(DocumentAcl.tenant_id == tenant_id, DocumentAcl.id == row_id)
            .values(principal_ref=canonical_ref, source=source, updated_at=now)
        )
    for ref in to_insert:
        kind, raw_ref = parse_principal_ref(ref)
        session.add(
            DocumentAcl(
                tenant_id=tenant_id,
                document_id=document_id,
                principal_type=kind,
                principal_ref=raw_ref,
                source=desired[ref],
                created_at=now,
                updated_at=now,
            )
        )
    session.flush()
    return len(to_insert) + len(to_update), len(to_delete)


def _read_existing(
    session: Session, *, tenant_id: int, document_id: int
) -> tuple[_ExistingRow, ...]:
    """读本表现存行，逐列取原始串并尽力归一化。

    按 id 升序：它是「谁先认领目标」的判据（见 `_align` 的合并分支），不能交给存储顺序决定。
    `source` 读回来可能是枚举外的脏值——这里**不报错**，因为它只影响走 UPDATE 还是走删除，而
    两种处置都是对的；报错反而会让一个没人认领的 source 卡住整篇文档的重算。
    """
    rows = session.execute(
        select(
            DocumentAcl.id,
            cast(DocumentAcl.principal_type, String()),
            DocumentAcl.principal_ref,
            cast(DocumentAcl.source, String()),
        )
        .where(DocumentAcl.tenant_id == tenant_id, DocumentAcl.document_id == document_id)
        .order_by(DocumentAcl.id)
    ).all()
    return tuple(
        _ExistingRow(
            row_id=int(row_id),
            ref=_try_compose(raw_type, raw_ref),
            raw_ref=str(raw_ref),
            source=str(source),
        )
        for row_id, raw_type, raw_ref, source in rows
    )


def _try_compose(raw_type: object, raw_ref: object) -> str | None:
    """能拼就拼，拼不出返回 None（交给删除分支）。"""
    try:
        kind = PrincipalType(str(raw_type))
    except ValueError:
        return None
    try:
        return principal_ref(kind, str(raw_ref))
    except ValueError:
        return None


__all__ = ["Materialization", "materialize_document_acl"]
