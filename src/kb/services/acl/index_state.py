"""把 `document_acl` 的物化结果读成「索引那一侧的主体集 + 它的版本」。

为什么单独一个模块：Milvus 行上要带两个由权限决定的值——`principals` 数组与
`acl_version`。前者决定「谁能召回这一行」，后者决定「这一行的权限要不要重写」。
两个都只能在 `services/acl` 里算出来：写在索引层就会与查询侧
（`retrieval/citations_rows.py:materialized_principals`）分叉成两套拼法，而两套拼法
都不报错，表现是「所有人都查不到」——静默失效的越权防线比没有防线更难发现。
**角色不进主体集，这条已裁决**（P3-3 第一轮）：可见性只走 ACL。理由不是「RBAC 还没做」而是
代价不对称——角色一旦进集合，一次角色调整要么让 `acl_version` 不动（新授权的人饿死，因为
指纹只认主体集内容），要么把角色按成员展开：改一个角色就要重写该角色每个成员名下的每一篇
文档的索引行。日后真要接 RBAC，走「查询期把角色展开成成员 refs」（`retrieval/principals.py`
那一侧）或「一角色一套集合」，**不许**往 `effective_document_principals` 里塞
`PrincipalType.ROLE`。

**这里读的是物化结果，不重算规则。** 规则在 `principals.effective_document_principals`，
它的输出由 ACL_RECOMPUTE 作业写进 `document_acl`。本模块不负责那条链路，因此有一条
必须知道的缺口：**今天全仓没有任何代码写 `document_acl`**（模型定义、这里的读、以及测试
手写的行之外没有生产者）。所以对本层的调用方而言，「读不到主体」是**尚未物化**，
不是「权限为空」——两者都报 409，但只有前者会在生产里出现。

`acl_version` 是**物化集的版本近似**，不是时间序版本（见 `acl_version_of` 的 docstring）。
把它当「第几轮重算」用的调用点是错的：内容不变的重算不会抬它。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy import String, cast, select
from sqlalchemy.orm import Session

from kb.core.errors import ConflictError, ValidationError
from kb.db.models import DocumentAcl
from kb.db.models.enums import PrincipalType

from .principals import principal_ref

if TYPE_CHECKING:
    from collections.abc import Iterable

#: 指纹取 sha256 的前 15 个十六进制位，即 60 位：`2**60 - 1` 稳稳落进 Milvus 的
#: `Int64`（上限 `2**63 - 1`），不会因为符号位变成负数。取满 16 位就跨过 int64 了。
_VERSION_HEX_DIGITS = 15


@dataclass(frozen=True, slots=True)
class AclIndexState:
    """一版索引行该带的权限字段。`slots=True`：这是个值对象，不该有 `__dict__`。

    `principals` 是**升序去重**的元组，可以直接进 Milvus 的 ARRAY 字段
    （`vectorstore/schema.py` 的 `normalize_principals` 会再排一次，两处排序一致）。
    用元组而不是集合，是为了让「同一份库两次读产出同一个对象」可比。
    """

    document_id: int
    principals: tuple[str, ...]
    acl_version: int


def acl_version_of(principals: Iterable[str]) -> int:
    """主体集内容的指纹，非负 int64。

    为什么不用「条数 + 最后一行的 updated_at」：ACL 轮的重算是整批
    delete + reinsert，`updated_at` 每轮都变，于是「集合一字未改」也会被记成「版本变了」，
    每一轮通讯录同步都把全库向量重写一遍——`acl_version` 的用途恰恰是**等值比较**
    （`client.py:56-57`：默认 0 会让第一轮重写被当成「已经是最新」）。内容指纹让
    「没变的文档不重写」成立，而这正是重算唯一想省掉的东西。

    编码是**逐条长度前缀**（`f"{len(ref)}:{ref}"`）再按字典序拼接，不是直接 join。
    裸 join 会让 `{"a", "b\\nc"}` 与 `{"a\\nb", "c"}` 编成同一个串——两个不同的主体集共用
    一个版本，权限变了而索引不动，那是最难发现的一类越权残留。长度前缀使编码单射。

    收紧后（`principals.principal_ref` 只收数值 id）`<类型>:<十进制>` 与 `everyone:*` 都不含
    换行，裸 join **今天**确实无歧义，前缀看着像多余保险。保留它的理由是这条结论依赖四处
    上游同时成立：`principal_ref` 的数值判定、`filters.py:29` 的白名单、
    `PRINCIPAL_REF_MAX_LENGTH`、`schema.normalize_principals`。任何一处放宽——角色进主体集后
    出现 `role:approver_x` 是最现实的一条——编码就重新变成「有歧义且不报错」，而歧义的后果
    正是本函数存在的理由。成本是每多 join 几个字符，收益是单射不依赖上游。与「读不懂就 409
    而不是丢掉那一条」同一条 doctrine：**猜一个默认值会让真差异被自己的指纹洗白。**

    空集合直接拒，与 `effective_document_principals` 的第 3 条规则同一口径：零主体的文档
    在索引里对所有人静默失踪，那是数据错误而不是安全策略。

    指纹算在**入索引前的规范化（`schema.normalize_principals` 的 strip）之前**，两个方向
    因此不对称：`{"user:7"}` 与 `{"user:7 "}` 是两个集合、两个版本，但入索引后是同一个数组，
    代价是多一次重写。反方向构造不出来——入库数组是这个集合的函数，所以「版本未动而数组
    变了」不可能出现。把误差留在浪费重写那一侧，另一侧是权限残留。
    """
    refs = _normalized_refs(principals)
    if not refs:
        raise ValueError("主体集为空：零主体的文档不该进索引，补授权或让重算报错")
    encoded = "\n".join(f"{len(ref)}:{ref}" for ref in refs)
    digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
    return int(digest[:_VERSION_HEX_DIGITS], 16)


def read_acl_index_state(session: Session, *, tenant_id: int, document_id: int) -> AclIndexState:
    """读某一文档的物化主体集，拼成索引那一侧的形状。

    四条会写错的口径：

    1. **谓词带 tenant_id。** 这张表按文档查主体，而文档 id 是全局自增的，不带租户条件
       等于把别人的授权读进本进程再拼进本租户的索引行。与 `_require_target` 同族规矩。
    2. **`principal_type` 走 `cast(..., String())` 逐列取原始串。** 那列的 ORM 类型是
       `Enum(PrincipalType)`，行加载期遇到枚举外的值会抛裸 `LookupError`，而
       `core/errors.py` 只映射 `AppError`——worker 侧会拿到一条没有「这是数据坏了」形状的
       失败。先取串再自己判读，才让 fail-closed 分支真的可达（同 `citations_rows.py`）。
    3. **读不懂就 409，不是丢掉那一条。** 这与查询侧
       （`_compose_principal` 认不出就返回 None）刻意不对称：查询侧丢一条是收窄可见性，
       方向是安全的；写入侧丢一条会让**索引里的主体集比 MySQL 小**，而下一次的
       `acl_version` 又是按这个更小的集算出来的——于是差异被自己的指纹洗白，
       那个文档对丢掉的主体永久不可见且没人会重算。报错让作业重试，重试要么修好要么判死，
       两条都比静默收窄好。
    4. **空结果 409。** 「没物化过」与「权限被清空」在这一层同形，都由调用方那条
       document 存在性检查分辨；两者的处置一样（都不能放行），所以不细分。
    """
    _positive_id(tenant_id, name="tenant_id")
    _positive_id(document_id, name="document_id")

    # 排序是为了让报错里的编号有意义：不排序时行序由存储决定，同一份未变的库两次读能
    # 报出不同的「第几条」，运维照编号去找反而找不到。指纹本身与顺序无关，不受影响。
    stmt = (
        select(
            cast(DocumentAcl.principal_type, String()),
            DocumentAcl.principal_ref,
        )
        .where(
            DocumentAcl.tenant_id == tenant_id,
            DocumentAcl.document_id == document_id,
        )
        .order_by(DocumentAcl.id)
    )

    refs: list[str] = []
    for position, (raw_type, raw_ref) in enumerate(session.execute(stmt), start=1):
        refs.append(_composed_ref(raw_type, raw_ref, document_id=document_id, position=position))
    if not refs:
        raise ConflictError(
            f"文档 {document_id} 没有物化主体，无法同步索引权限",
            detail={"tenant_id": tenant_id, "document_id": document_id},
        )

    principals = tuple(sorted(set(refs)))
    return AclIndexState(
        document_id=document_id,
        principals=principals,
        acl_version=acl_version_of(principals),
    )


def _composed_ref(raw_type: object, raw_ref: object, *, document_id: int, position: int) -> str:
    """(类型原始串, 主体标识原始串) → 索引那一侧的主体串。读不懂报 409。

    `position` 是 1 基的：它是给人读的「第几条」，不是下标。
    `message` 只说位置不说内容：脏值可能是别处写进来的长文本，而
    `detail` 仅进日志（`core/errors.py:75-77`），并且那里也只放类型与长度。

    两个分支都 `from None`。`PrincipalType(...)` 与 `principal_ref(...)` 的报错文本里
    都带着库内的原始串 repr，留着 cause 等于让它进 traceback、进而进日志——而
    `document_acl` 的两列在 SQLite 侧没有 CHECK，脏值可以是任意长文本。定位一行靠下面
    的类型与长度，不靠内容。
    """
    try:
        kind = PrincipalType(str(raw_type))
    except ValueError:
        raise _unreadable(
            raw_type, raw_ref, document_id=document_id, position=position, reason="未知的主体类型"
        ) from None
    try:
        return principal_ref(kind, str(raw_ref))
    except ValueError:
        raise _unreadable(
            raw_type,
            raw_ref,
            document_id=document_id,
            position=position,
            reason="主体标识不合法",
        ) from None


def _unreadable(
    raw_type: object,
    raw_ref: object,
    *,
    document_id: int,
    position: int,
    reason: str,
) -> ConflictError:
    """构造「这一条读不懂」。原文只进 detail，message 只给位置。"""
    return ConflictError(
        f"文档 {document_id} 的第 {position} 条物化授权读不懂，索引权限无法同步",
        detail={
            "document_id": document_id,
            "position": position,
            "reason": reason,
            "principal_type": str(raw_type)[:64],
            "principal_ref_length": len(str(raw_ref)),
        },
    )


def _normalized_refs(principals: Iterable[str]) -> tuple[str, ...]:
    """入参归一：字符串不算集合，元素必须是字符串。

    `acl_version_of("department:3")` 逐字符展开后与
    `acl_version_of(("department:3",))` 编出同一个串——版本因此分不清「一个主体」与
    「把整个串当成集合传进来」。显式拦住，别让它变成一个看起来对的数。
    """
    if isinstance(principals, str | bytes):
        raise TypeError("principals 应为字符串序列，不能直接传一个串")
    items = list(principals)
    for item in items:
        if not isinstance(item, str):
            raise TypeError(f"主体标识应为字符串，收到 {type(item).__name__}")
    return tuple(sorted(set(items)))


def _positive_id(value: object, *, name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{name} 应为整数，收到 {type(value).__name__}")
    if value <= 0:
        raise ValidationError(f"{name} 必须为正整数，收到 {value}")


__all__ = ["AclIndexState", "acl_version_of", "read_acl_index_state"]
