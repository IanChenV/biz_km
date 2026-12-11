"""生效主体集 → 索引侧的 `principals` 与 `acl_version`（ACL 物化轮的索引半边）。

上游是 `services/acl/materialize.py`：它把「文档事实 + `acl_grant` 现值」算成 `document_acl`
的生效集。本模块把那一批串投影到 Milvus——**检索读的是索引里的 ARRAY 列，不是 MySQL**。
MySQL 一侧算对了而这里没跑，撤销就不生效，而且不报错。

为什么不并进 `services/acl`：那一层不许 import `vectorstore`（`test_acl_layer_boundaries.py`
在守这条边界，理由是权限判定只能有一处、不能顺带把索引客户端撒进每个权限调用点）。
为什么不并进 `vectorize.py`：两者的触发时机不同（EMBED 由导入排，本函数由 ACL_RECOMPUTE 排），
且 `vectorize` 的八条口径里没有一条关于「全版本」——混进去下一个人只会把那条当装饰删掉。

六条会静默出错的口径：

1. **读谓词按 `document_id`，覆盖该文档全部版本的行，且不看 `is_active`**（裁决已定在
   `read_indexed_acl_states`）。只刷当前版留的形状是：一次 `VERSION_ACTIVATED` 把某个
   `is_active=False` 的历史行放行，而它的 principals 停在撤销前的集合上——从此可见，且不报错。
2. **「已是目标版本就跳过」这条优化只在 `acl_version` 是内容指纹时成立。** 若哪天把它换成
   单调计数（自增、或 `count + max(updated_at)`），下面那次 skip 就从「省一次重写」变成
   「撤销永久滞留」：版本号不再唯一决定主体集，两个不同的集合可以同号。所以 skip 的前提
   写在消费点，不只写在 `acl_version_of` 的 docstring 里。
3. **`principals` 与 `acl_version` 同批发出**（`client.py:332-335`）。分两次写，中间那段窗口里
   索引自己撒谎——主体集是新的、版本记的是旧的，下一轮读成「版本没动」于是永不重写，
   撤销就此常驻。
4. **空主体集走 `delete_by_document`，绝不发 `rewrite_chunk_principals`。** 后者按设计拒空集
   （空数组与「这条授权还没同步过来」在检索结果上不可区分），而空集在这里是**正常裁决**
   （部门撤销后置空且无 `created_by`），不是错误。
5. **不碰 `is_active` / `DocumentVersion.is_active` / `status`。** 本轮只同步权限。若顺手放行，
   「给一个未发布版本收权」就会把它发出去——那是比漏刷更坏的方向。行的存在性也不归这里：
   清理 stale 行是 `vectorize` 的职责。
6. **索引没有事务，所以「半版已应用」是常态而不是异常。** 加授权时半版只是少几个人能看见
   （方向安全）；**撤销时半版意味着还有一批行对已被摘掉的人可见**。可接受的理由是重放：
   下一次跑靠口径 2 只补没刷到的行。要说清的是它的边界——如果作业永久失败（409 一族照烧
   `max_attempts`），那份残留不会自愈。对账探针在 `evaluation/reconcile.py`
   （只读 CLI：`kb.tools.reconcile_index`），它按 `(acl_version, principals, is_active)`
   三元组比两侧并输出三态；**探针只是量具，不会自动补排作业**——那条通路属 P6 的授权入口。
   别把这条记成「重试兜住了」。

参数守卫排在第一条**数据面** RPC 之前：不一致的 `Materialization` 与被调坏的 `batch_bytes`
抛出时，本层没读过也没写过任何行。（`has_collection` 在它之前，但那是只读的元数据查询，
不改变任何行的状态——「不产生索引副作用」说的是这个意思。）批大小按主体集的**实际字节数**推，
不是拍一个固定行数——口径见 `_rows_per_batch`。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from ...services.acl.materialize import Materialization
from ...vectorstore import client as vc

if TYPE_CHECKING:
    from collections.abc import Sequence

    from pymilvus import MilvusClient

__all__ = [
    "ACL_REWRITE_BATCH_BYTES",
    "ACL_SYNC_OUTCOMES",
    "AclSyncOutcome",
    "AclSyncResult",
    "rewrite_principals_in_batches",
    "sync_document_principals",
]

#: 单次权限重写 RPC 的目标体积（字节）。
#:
#: 它不是服务端的数——**compatible-mode 与 Milvus 服务端的请求体上限本机都没测过**。
#: 取 1MiB 的理由是它在我们这边的可算范围内：一行最坏带 `PRINCIPAL_MAX_CAPACITY`(256) 个
#: 主体串、每个 ≤ `PRINCIPAL_REF_MAX_LENGTH`(128) 字符，即 ≤ ~131KB，于是无论主体集多大
#: 单批都至少装得下 8 行，`_rows_per_batch` 不会退化成「一行一批」。
ACL_REWRITE_BATCH_BYTES = 1 << 20

#: 一批最多几行。与体积上限取小者。
#:
#: 为什么恰好是 `DEFAULT_QUERY_PAGE_LIMIT // 16`：它必须严格小于 `rewrite_chunk_principals`
#: 的硬上限（`client.py:348`），否则一次「运维把 batch_bytes 调大」就会让第一批发出即被拒；
#: 16 倍余量让那个上限在本层**永不触发**，从而它只在真的有别的调用方越界时说话。
#: 另一半理由是失败重来的粒度：一次 RPC 覆盖的行数就是「崩在这儿要重做多少行」。
_ACL_REWRITE_MAX_ROWS = vc.DEFAULT_QUERY_PAGE_LIMIT // 16

#: 每行除主体串之外的固定开销：主键、`acl_version`、ARRAY 列的长度前缀与 JSON 标点。
#: 估宽一点没关系——它只影响批大小，不影响正确性，而低估的代价（请求体超目标）比高估大。
_ROW_OVERHEAD_BYTES = 64


class AclSyncOutcome(StrEnum):
    """一次权限同步走的是哪个分支。

    用枚举而不是两个布尔，是因为「零重写」有四种**互不相同**的原因，而运维要的那句答案
    正是「为什么没刷」：集合还没建 / 该文档在索引里没有任何行 / 全部已是目标版本 /
    走的是摘除分支。压成一个 `rewritten == ()` 就得让人去反推是哪一种，而那四种里
    有两种是正常结果、两种值得看一眼。
    """

    #: 至少发出了一批重写
    REWRITTEN = "rewritten"
    #: 读到了行，且每一行的 `acl_version` 已经是目标值——真正的一次空转
    ALREADY_CURRENT = "already_current"
    #: 集合在，但该文档在索引里**零行**（还没 embed 过，或索引被重灌后未回填）
    NOTHING_INDEXED = "nothing_indexed"
    #: 生效主体集为空，摘掉了该文档的全部索引行
    EMPTIED = "emptied"
    #: 集合还不存在，什么都没做
    INDEX_ABSENT = "index_absent"


#: 五个分支值的字面清单。**这个集合是对外形状**（`observability.EventName.ACL_SYNC` 的
#: `outcome` 列，以及 P6 看板上的分组维度），改名等于清空那个查询维度。
#: 它必须与上面五个成员逐字相等，由 `tests/test_observability_wiring.py` 的
#: `test_acl_outcome_literals_are_the_emitted_values` 钉住——放在这里而不是只写在用例里，
#: 是因为用例侧若同样推导自枚举，「枚举少了一个成员」和「投影漏了一个值」两种错都测不出来，
#: 而字面清单被引用本身也让 `AclSyncOutcome` 成为可 import 的公开名（发射点要标注类型）。
ACL_SYNC_OUTCOMES: frozenset[str] = frozenset(
    {
        "rewritten",
        "already_current",
        "nothing_indexed",
        "emptied",
        "index_absent",
    }
)


@dataclass(frozen=True, slots=True)
class AclSyncResult:
    """一次权限同步的账目。集合一律升序 tuple（与 `ChunkWriteResult` 同一口径）。

    `index_rows_read` 是 `skipped_current` 的分母：只报「跳过了 5 行」分不清是
    5/5（整篇已是目标版本）还是 5/500（还剩 495 行没刷到）。三者构成一条不变式
    `index_rows_read == skipped_current + len(rewritten_chunk_ids)`，由用例钉住。

    `deleted_index_rows` **只在 `outcome is EMPTIED` 时有可能非零，且它不是证据**：
    `delete_by_document` 只在回包是列表时才计数，而 Lite/服务端给的是字典
    （`client.py:384`），于是那条路径恒为 0。真正「摘掉了」这件事由 outcome 说，
    不由这个数说——别拿 `deleted_index_rows == 0` 推出「没摘掉」，也别拿它推出「摘干净了」。

    `batch_count` 是发出去的重写 RPC 批数（不含那次文档级读）。它是体积口径唯一留在
    账目里的痕迹：`rows_per_batch` 没存，因为它能从 `len(rewritten)` 与批数反推。

    `tenant_id` 与 `document_id` **成对存**，不是只存后者：函数的两个索引谓词本来就按
    `(tenant_id, document_id)` 拼（见 `sync_document_principals` 的 docstring），账目只记
    其中一个坐标，就等于交出一份「知道刷了哪篇文档、不知道是哪个租户的」的读数——
    而租户是采集侧唯一的隔离维度，缺了它这条账跨租户不可用。
    """

    tenant_id: int
    document_id: int
    outcome: AclSyncOutcome
    rewritten_chunk_ids: tuple[int, ...]
    skipped_current: int
    index_rows_read: int
    deleted_index_rows: int
    batch_count: int

    def as_event(self) -> Mapping[str, object]:
        """`acl_sync` 事件的投影。

        **`rewritten_chunk_ids` 折成 `rewritten_count`**：一个 int 列表不是标量，`emit`
        会整条拒发（`non_scalar_field`），于是「这次同步刷了多少行」在日志里彻底没有。
        折成读数与定案 8 禁的聚合不是一回事——禁的是把**多个事件**折成一个进程内计数器，
        这里是**一个事件内部**的一列从集合换成它的长度，逐次同步仍是逐行成账。
        换成计数还保住了不变式 `index_rows_read == skipped_current + rewritten_count`
        （类 docstring 第 1 条）在日志侧同样能核。

        **`tenant_id` 排第一**：采集侧按租户切分是这条事件唯一的隔离维度，而它不带在投影里
        就没有别的地方能带——发射点拿的是 `sink_for` 造的回调（只吃一个对象），要在那里并进
        租户就得绕开工厂自己 `emit`，等于给同一类事件开第二条拼装路径。类因此把两个坐标
        成对存（见类 docstring），投影照抄。
        """
        return {
            "tenant_id": self.tenant_id,
            "document_id": self.document_id,
            "outcome": self.outcome.value,
            "rewritten_count": len(self.rewritten_chunk_ids),
            "skipped_current": self.skipped_current,
            "index_rows_read": self.index_rows_read,
            "deleted_index_rows": self.deleted_index_rows,
            "batch_count": self.batch_count,
        }


def sync_document_principals(
    client: MilvusClient,
    *,
    collection: str,
    materialized: Materialization,
    page_limit: int = vc.DEFAULT_QUERY_PAGE_LIMIT,
    batch_bytes: int = ACL_REWRITE_BATCH_BYTES,
) -> AclSyncResult:
    """把一次物化的结果同步进索引。返回账目，不抛「其实什么都没做」。

    签名里没有 `Session`，是有意的：本函数需要的 MySQL 事实**全部已在**
    `materialized` 里，而多开一条读会让「权限同步」在事务上多一个悬置状态（它跑一半失败时
    调用方要回滚的是 ACL 作业那一侧，不是这里）。真需要读库对账的是 `vectorize.py`。

    `(tenant_id, document_id)` 取自 `materialized`，不是第二个入参：下一跳的两个索引操作
    都按这对坐标拼谓词，分开传就会出现「物化的是 A 租户的文档、同步时传了 B」——那不会报错，
    只会读到一份空索引集然后汇报一次干净的「无需重写」。
    """
    tenant_id = materialized.tenant_id
    document_id = materialized.document_id

    # 建集合归 EMBED 与重灌作业的职责，本层不代做：权限同步没有维度信息（`ensure_collection`
    # 要 `dim`），为一个「还没 embed 过的文档」凭空建一个集合，等于把索引 schema 的口径
    # 复制到第二个地方。集合不在就是无事可做，但要说清是哪一种无事可做。
    if not client.has_collection(collection_name=collection):
        return AclSyncResult(
            tenant_id=tenant_id,
            document_id=document_id,
            outcome=AclSyncOutcome.INDEX_ABSENT,
            rewritten_chunk_ids=(),
            skipped_current=0,
            index_rows_read=0,
            deleted_index_rows=0,
            batch_count=0,
        )

    if materialized.emptied:
        # 口径 4：空集在这里是裁决，不是错误，且必须走摘除而不是重写
        deleted = vc.delete_by_document(
            client, collection=collection, tenant_id=tenant_id, document_id=document_id
        )
        return AclSyncResult(
            tenant_id=tenant_id,
            document_id=document_id,
            outcome=AclSyncOutcome.EMPTIED,
            rewritten_chunk_ids=(),
            skipped_current=0,
            index_rows_read=0,
            deleted_index_rows=deleted,
            batch_count=0,
        )

    target = materialized.acl_version
    if target is None:  # pragma: no cover - `__post_init__` 让这种组合构造不出来
        # 保留只为两件事：mypy 需要这次收窄（`acl_version: int | None` 与 `emptied` 的
        # 关联是构造期不变式，类型系统看不见），以及万一那条不变式被人改掉——拿着 None
        # 走下去会写出「主体集改了、版本没记」的行，正是口径 3 说的那类自相矛盾的索引。
        raise ValueError("非 emptied 的 Materialization 必须带 acl_version")

    # 主体集与批大小排在读**之前**：`batch_bytes` 被调成 0 时，宁可一次 RPC 都不发，
    # 也不要先白花一整趟「读回该文档全部版本的权限版本」再去报错。下面那个 helper 会按同样的
    # 入参再算一次——它是纯整数运算、同一个函数的同一次求值，重复的那一眼是这条顺序的代价，
    # 换来的是「校验排在任何读之前」这个可断言的性质
    principals = materialized.principals
    _rows_per_batch(principals, batch_bytes=batch_bytes)

    states = vc.read_indexed_acl_states(
        client,
        collection=collection,
        tenant_id=tenant_id,
        document_id=document_id,
        page_limit=page_limit,
    )
    read = len(states)
    if not states:
        return AclSyncResult(
            tenant_id=tenant_id,
            document_id=document_id,
            outcome=AclSyncOutcome.NOTHING_INDEXED,
            rewritten_chunk_ids=(),
            skipped_current=0,
            index_rows_read=0,
            deleted_index_rows=0,
            batch_count=0,
        )

    # 升序：服务端回包顺序不是契约，而批的**成员**必须可复现——否则一次中断后的重放会
    # 换一套划分，「上次崩在第几批」就从日志里读不出来了
    stale = sorted(state.chunk_id for state in states if state.acl_version != target)
    skipped = read - len(stale)
    if not stale:
        return AclSyncResult(
            tenant_id=tenant_id,
            document_id=document_id,
            outcome=AclSyncOutcome.ALREADY_CURRENT,
            rewritten_chunk_ids=(),
            skipped_current=skipped,
            index_rows_read=read,
            deleted_index_rows=0,
            batch_count=0,
        )

    batches = rewrite_principals_in_batches(
        client,
        collection=collection,
        chunk_ids=tuple(stale),
        principals=principals,
        acl_version=target,
        batch_bytes=batch_bytes,
    )

    return AclSyncResult(
        tenant_id=tenant_id,
        document_id=document_id,
        outcome=AclSyncOutcome.REWRITTEN,
        rewritten_chunk_ids=tuple(stale),
        skipped_current=skipped,
        index_rows_read=read,
        deleted_index_rows=0,
        batch_count=batches,
    )


def rewrite_principals_in_batches(
    client: MilvusClient,
    *,
    collection: str,
    chunk_ids: Sequence[int],
    principals: tuple[str, ...],
    acl_version: int,
    batch_bytes: int = ACL_REWRITE_BATCH_BYTES,
) -> int:
    """按体积把「这批分块行的主体集 = principals，版本 = acl_version」发出去。返回批数。

    两个调用点共用它，是因为**批口径必须同源**：`sync_document_principals`（ACL_RECOMPUTE 的
    全文档重写）与 `vectorize_version`（EMBED 放行前的整版校正）发的是同一列、同一个体积模型，
    各写一份切分迟早漂移——一边缩批一边不缩，表现是「同一篇文档有时两批有时一批」，而没人会
    把那当成 bug。它也是本模块体积口径唯一留在外面能用的形状。

    `chunk_ids` 由调用方**升序去重**：`dict.fromkeys` 会吞掉重复项，让账目上的行数比实际发出的
    多；顺序不定的话一次中断后的重放会换一套划分，「上次崩在第几批」就从日志里读不出来。
    空入参返回 0 且一次 RPC 都不发——那是 `range(0, 0, n)` 自然产出的零批，**不是**一条提前
    return：把空集摆在预算校验之前，就会让「budget 被调成 0 且这一版恰好没行要刷」安静地过去，
    而坏参数只在下一版真有行时才露出来，那时已经分不清是不是配置改动引起的。

    空**主体集**与空**行集**处置相反：前者是口径 4 的裁决，必须炸在这里（`rewrite_chunk_principals`
    那层也拒，但那时已经发过一轮读，账目就分不清是谁拒的）。

    每条 update 带的是同一个 tuple 的引用：`rewrite_chunk_principals` 自己复制成新列表
    （`client.py:360`），不改入参。
    """
    if not principals:
        raise ValueError("主体集为空：该走摘除分支，不该发重写")
    per_batch = _rows_per_batch(principals, batch_bytes=batch_bytes)
    batches = tuple(
        chunk_ids[start : start + per_batch] for start in range(0, len(chunk_ids), per_batch)
    )
    for batch in batches:
        vc.rewrite_chunk_principals(
            client,
            collection=collection,
            updates=dict.fromkeys(batch, principals),
            acl_version=acl_version,
        )
    return len(batches)


def _rows_per_batch(principals: tuple[str, ...], *, batch_bytes: int) -> int:
    """按主体集的实际体积决定一批几行。

    为什么不写死一个行数：一批的体积是「行数 x 每行主体数」，而每行主体数在本层是**已知**的
    （同一篇文档的每一行带的是同一批串）。写死 256 的话，一篇只有 2 个主体的文档与一篇
    顶到 `PRINCIPAL_MAX_CAPACITY` 的文档发出的是同一批大小，而后者的请求体是前者的
    128 倍——真实差异全被一个常数抹平。按体积推之后小主体集的文档通常一批就刷完整版，
    主体集逼近上限时自动缩批。

    取 `min(体积档, 行数档)` 且下限为 1：`batch_bytes` 被运维调到比单行还小时，
    「一批一行」是这一层能做到的最小粒度，再往下只能拒参数，而拒参数对一个只是
    想把包切小的调整没有好处。
    """
    if batch_bytes < 1:
        raise ValueError(f"批体积预算必须为正整数字节，收到 {batch_bytes}")
    # 按 UTF-8 字节而不是字符数：发出去的是 JSON 文本，而主体串允许非 ASCII 的
    # 类型名（`PrincipalType` 今天是 ASCII，但那是成员值不是约束）
    per_row = sum(len(ref.encode("utf-8")) for ref in principals) + _ROW_OVERHEAD_BYTES
    return max(1, min(_ACL_REWRITE_MAX_ROWS, batch_bytes // per_row))
