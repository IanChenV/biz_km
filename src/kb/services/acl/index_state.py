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
它的输出由 `materialize.materialize_document_acl` 写进 `document_acl`（ACL_RECOMPUTE 作业调它）。
本模块只读不写，两侧因此必须读同一句口径：**物化是「文档事实与 acl_grant 现值」并集的投影**，
而这里是那层投影的取景窗。任何绕过 `materialize` 直写 `document_acl` 的写法都会让本模块
忠实地把索引同步成「库外事实」——`tests/test_acl_layer_boundaries.py` 按构造点挡这件事。

「读不到主体」在这一层有两种成因，且**处置相同**：尚未物化（新文档还没跑过 ACL_RECOMPUTE），
或主体集被算成空（归属部门被撤销 + 作者也没了）。两者都报 409，不细分——细分要额外查
document 与 acl_grant，而无论哪种成因，调用方今天都不该放行索引行。空集在物化那侧**不是错误**
（`Materialization.emptied`，走 `delete_by_document` 摘索引行），只有走到「读」这一步才说明
有人跳过了物化。

`acl_version` 是**物化集的版本近似**，不是时间序版本（见 `acl_version_of` 的 docstring）。
把它当「第几轮重算」用的调用点是错的：内容不变的重算不会抬它。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy import String, cast, select
from sqlalchemy.orm import Session

from kb.core.errors import ConflictError
from kb.db.models import DocumentAcl
from kb.db.models.enums import PrincipalType

from .guards import positive_id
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

    为什么不用「条数 + 最后一行的 `updated_at`」这类行活动量：`acl_version` 的用途是**等值
    比较**（`client.py:56-57`：默认 0 会让第一轮重写被当成「已经是最新」），而比较的两端隔着
    进程与天——一端在 Milvus 的行里，另一端由物化现场算。所以它必须**只由集合本身算得出**。
    行活动量做不到这一点，三个具体的坏法：

    1. **写完库才知道版本**。物化要在动手之前就知道目标版本，才能判断「索引里那些行要不要刷」。
       绑在 `updated_at` 上就得先写 MySQL 再回读，而这一层的写与索引写不在同一个事务里
       （索引无事务）——MySQL 那侧回滚了，索引里已经留下一个「只有新行存在时才成立」的版本号。
    2. **集合没变而版本变**：一条主体的 source 从 LEVEL 翻成 GRANT（显式授权盖住档位基线）
       会 UPDATE 那一行、抬 `updated_at`，主体集一字未改却重写整版索引。
    3. **时钟本身不可靠**：`server_default=func.now()` 取的是**会话时区**（本机 MySQL 8.4 实测
       把会话设成 `+08:00` 后立刻偏移 8 小时），而无 fsp 的 `now()` 只到秒。部署侧漏配
       `--default-time-zone=+00:00` 会让全库版本号一起跳，一次配置事故变成一次全库重写。

    内容指纹只留「集合真变了就多刷一次」这一种误差，方向是浪费而不是残留。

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


def read_acl_index_state(
    session: Session,
    *,
    tenant_id: int,
    document_id: int,
    for_update: bool = False,
) -> AclIndexState:
    """读某一文档的物化主体集，拼成索引那一侧的形状。

    `for_update` 只有一个消费者：`vectorize.py` 放行前的那次重读。**别在别的调用点顺手打开**
    ——它把一条只读查询变成加锁查询，而「想知道现在的主体集是什么」这个读法在检索侧与后台
    侧同样存在，那些地方加锁只会把权限读成串行点。为什么重读非得加锁，见下面第 5 条。

    五条会写错的口径：

    1. **谓词带 tenant_id。** 这张表按文档查主体，而文档 id 是全局自增的，不带租户条件
       等于把别人的授权读进本进程再拼进本租户的索引行。与 `_require_target` 同族规矩。
    2. **`principal_type` 走 `cast(..., String())` 逐列取原始串。** 那列的 ORM 类型是
       `Enum(PrincipalType)`，行加载期遇到枚举外的值在 SQLite 抛裸 `LookupError`，而
       `core/errors.py` 只映射 `AppError`——worker 侧会拿到一条没有「这是数据坏了」形状的
       失败；真 MySQL 上不抛，静默折成空串（规矩 11）。先取串再自己
       判读，才让 fail-closed 分支在两支上都真的可达（同 `citations_rows.py`）。
    3. **读不懂就 409，不是丢掉那一条。** 这与查询侧
       （`_compose_principal` 认不出就返回 None）刻意不对称：查询侧丢一条是收窄可见性，
       方向是安全的；写入侧丢一条会让**索引里的主体集比 MySQL 小**，而下一次的
       `acl_version` 又是按这个更小的集算出来的——于是差异被自己的指纹洗白，
       那个文档对丢掉的主体永久不可见且没人会重算。报错让作业重试，重试要么修好要么判死，
       两条都比静默收窄好。
    4. **空结果 409。** 「没物化过」与「权限被清空」在这一层同形，都由调用方那条
       document 存在性检查分辨；两者的处置一样（都不能放行），所以不细分。
    5. **`for_update=True` 买的不是「别人才改完」，而是「我看见的不是快照」。** MySQL 默认
       REPEATABLE READ 下，一个事务的**普通**读用的是它第一次一致性读建立的视图——EMBED 在
       领取之后已经读过 `document_version` / `chunk` / 这张表，那三读把视图钉死了，于是放行前
       的重读**照理**必然回到作业开始时那份主体集，口径 9 变成一个永不触发的守卫。锁定读
       （`SELECT ... FOR UPDATE`）不受该视图约束、总读最新已提交版本，这才是重读能真起作用
       的原因；顺带它把该文档的 `document_acl` 行锁到本次事务结束，让并发的 ACL_RECOMPUTE
       要么整个跑在前面（我们读到它的结果），要么整个排在后面（它读到我们写完的索引再刷一遍）。
       **SQLite 上这条是 no-op**（本机探针实测：同一 Session 内重读就能看见另一条连接已提交的
       改动），所以「加锁才看得见」这件事只能在真库上复验，不能拿本机全绿当证据。
    """
    positive_id(tenant_id, name="tenant_id")
    positive_id(document_id, name="document_id")

    # 排序是为了让报错里的编号有意义：不排序时行序由存储决定，同一份未变的库两次读能
    # 报出不同的「第几条」，运维照编号去找反而找不到。指纹本身与顺序无关，不受影响。
    # 排序也顺带把加锁顺序固定下来：两个调用点若按不同顺序锁同一批行，InnoDB 会死锁。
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
    if for_update:
        stmt = stmt.with_for_update()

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


__all__ = ["AclIndexState", "acl_version_of", "read_acl_index_state"]
