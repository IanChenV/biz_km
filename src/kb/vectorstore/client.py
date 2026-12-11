"""Milvus 连接、集合生命周期与写入入口。

分工：schema.py 声明「应该长什么样」，本模块负责「造出来并校验一致」，
filters.py 负责表达式。上层拿到的是这几个函数，不是 pymilvus 对象。

为什么校验要放在这里而不是依赖服务端报错（以下都是 Lite 3.2.2 实测）：

1. pymilvus 的行级报错不带主键。一批 500 行里第 400 行拼错字段，它只说
   `Attempt to insert an unexpected field ...`，导入作业无法定位是哪个 chunk，
   也就无法把失败写回 chunk 状态。这里逐行校验并带上 chunk_id。
2. **两侧对 ARRAY 元素宽度的口径不一样**：`principals` 里放一个 210 字符的主体
   标识，Lite 原样存回（不校验 element max_length），而 `text` 超长会立刻报
   `VARCHAR field 'text' value length ... exceeds max_length`。容量倒是两侧都校验
   （300 个元素报 `exceeds max_capacity=256`）。也就是说唯一不在本机暴露的错误
   恰好落在 ACL 列上——服务端把它截断或拒绝，两侧就出现「MySQL 说能看见、索引里
   查不到」这种最难定位的分歧。`normalize_principals` 因此是这条链路上唯一的防线。
3. **文本长度按字节而不是字符校验**。schema 里 max_length=16384 是按字节定的
   （中文 3 字节），Lite 却按字符数比对：16000 个中文字符本机过得去，服务端
   （48000 字节）必然拒绝。本机通过、重建时失败的批次等于把故障推到上线当天。

读路径上还有第二条，且它不在上面那一类里：**`query` 带 limit 却不会因为「还有行没返回」
而报错**，它只是少给。`read_indexed_rows` 因此把「回包条数撞上天花板」当错误处理——
静默截断的下游后果是丢数据：没读到的行会被编排判成「索引里没有的行」，于是一边重新
embed 已有向量，一边把还活着的行当 stale 删掉。`read_indexed_acl_states` 是同一个守卫的
第二个消费者，失效形状还更隐蔽：漏读的行不进重写清单，而它留在索引里的旧版本号让下一轮
判定读成「已经同步过」——一条会自我掩盖的漏刷。第三个消费者 `read_indexed_acl_principal_states`
是给对账用的（多回 `principals` 与 `is_active`），它把这条守卫的意义放大了一倍：对账是把
「没读到的行」直接 diff 成结论的工具，截断在它这里既可能报成 `missing_row` 也可能报成
「两侧一致」，两个方向都错且都不报错。所以它**必须**抛，不能像一般读接口那样给个部分结果。

读路径还有第三条纪律，只在真服务端成立：**每一次 `query` 都显式带 `CONSISTENCY_LEVEL`**
（`Strong`）。默认档读不到自己刚写进去的行，而本模块的读几乎全都喂给紧接着的写
（放行、重写、删除），详见 `CONSISTENCY_LEVEL` 的注释。

不自动 flush：写入后手动 flush 会制造大量小 segment，反而拖慢检索。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from kb.core.errors import AppError, ConflictError, ValidationError
from kb.db.models.content import SHA256_HEX_MAX_LENGTH
from kb.vectorstore.schema import (
    CHUNK_PK_FIELD,
    DENSE_FIELD,
    INDEX_PLANS,
    MODEL_NAME_MAX_LENGTH,
    PRINCIPALS_FIELD,
    SPARSE_FIELD,
    TEXT_FIELD,
    TEXT_MAX_LENGTH,
    build_schema,
    declared_field_names,
    drift_issues,
    normalize_principals,
    required_write_fields,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from pymilvus import MilvusClient

    from kb.core.config import Settings

#: 可选列：缺失即报错，不给默认值。
#: text_sha256 用于判断正文是否变化，默认空串会让「没算过」与「算出来是空」混在一起；
#: acl_version 用于幂等重写，默认 0 会让第一轮重写被当成「已经是最新」。
_BYTE_FIELD_LIMITS = {
    TEXT_FIELD: TEXT_MAX_LENGTH,
    "embedding_model": MODEL_NAME_MAX_LENGTH,
    "text_sha256": SHA256_HEX_MAX_LENGTH,
}

#: 一次 `read_indexed_rows` 允许取回多少行。**这不是批大小，是天花板**：达到它就必须
#: 报错而不是继续，因为 Milvus 的 query 截断不显形（见模块 docstring）。
#: 超过它的版本要分页读，而索引没有稳定排序键，分页会漏行/重行——本轮不做，
#: 让调用方在「重读」与「改这个数」之间显式决定。服务端的确切窗口口径未实测。
DEFAULT_QUERY_PAGE_LIMIT = 16_384

#: 索引侧的读全部显式走 Strong。**这条不是「新鲜度更好」，而是「同一次写自己读不到」**：
#: 2026-12-11 在 milvus v2.6.8 上实测（`tests/test_consistency_window_server.py` 有可重跑的
#: 用例），`upsert` 返回「3 行已写」之后紧接着 `query`，默认档（Bounded）**首读 0 行**，
#: 同一时刻 Strong 首读 3 行；默认档追上只要 1.5-6.1ms。所以这不是「窗口很长、偶尔撞上」，
#: 而是写后立读**必然**落空一次。Lite 三档一致，本机复现不出来，只在真服务端暴露。
#:
#: 后果按调用点各不相同，且没有一处会指向真正的成因：
#:
#: - `activate_chunks` 的归属回读把刚 upsert 的行报成「不在索引的这一版里」（假 409），
#:   一次本来成功的 EMBED 白烧一遍 `max_attempts`；
#: - `read_indexed_acl_states` 漏行 → 漏的那几行进不了重写清单，而它索引里的旧版本号让
#:   下一轮 `plan_vector_sync` 读成「已经同步过」——正是 `acl_sync` 口径 6 说的撤销滞留，
#:   只不过这次的成因不是作业失败，是我们自己读看不见；
#: - `read_indexed_rows` 漏行 → 已有向量被当成没算过，重烧一遍 embedding；
#: - `count_chunks` 与窄读不同档 → 对账的交叉计数自己跟自己对不上。
#:
#: 检索侧另有一条同名常量（`services/retrieval/config.py:CONSISTENCY_LEVEL`），那是用户读
#: 路径的档位。两边**刻意不共用一个 import**（`vectorstore/` 不得向上依赖 `services/`），
#: 改数值时要同时想起两处，这层依赖方向上的分离就是为了让它不能顺手合并。
CONSISTENCY_LEVEL = "Strong"

#: 复用判定的输入列。刻意不含 dense：那是一行 == 一个向量的内存量级，
#: 而判定只需要正文摘要、模型名与权限版本（见 `IndexedRow`）。
_INDEXED_ROW_FIELDS: tuple[str, ...] = (
    CHUNK_PK_FIELD,
    "text_sha256",
    "embedding_model",
    "is_active",
    "acl_version",
)

#: 权限同步的输入列。比 `_INDEXED_ROW_FIELDS` 还窄，因为 `sync_document_principals` 唯一的
#: 判定是「这一行的主体集是不是目标版本」——正文摘要与模型名会把一次本可以走 INVERTED 索引的
#: 窄查询变成拉回整批宽字段，而一个文档的全部版本可能几百行 x 每行最多 256 个主体串。
#: `is_active` 也不取：历史版本行照样要刷（只刷当前版会让一次切版把旧主体推成可见）。
_INDEXED_ACL_FIELDS: tuple[str, ...] = (CHUNK_PK_FIELD, "acl_version")

#: 对账的输入列。比 `_INDEXED_ACL_FIELDS` 宽两列，**且刻意不复用那个窄表**：
#: `acl_sync` 那一侧「只回两列是有意的」是它 skip 判据的用例锚，把它放宽等于把两处不同的
#: 判断粘成一处（见 `read_indexed_acl_principal_states` 的 docstring）。
#: 对账问的是三件事——权限版本对不对、该在的行在不在、可见性翻没翻——所以要多
#: `principals` 与 `is_active`。仍然不取 `text_sha256` / `embedding_model`：正文与向量的分叉
#: 由 `read_indexed_rows` 那条路看，混进来就让「权限残留」与「向量过期」共用一份报告。
_INDEXED_ACL_PRINCIPAL_FIELDS: tuple[str, ...] = (
    CHUNK_PK_FIELD,
    "acl_version",
    PRINCIPALS_FIELD,
    "is_active",
)


class CollectionDriftError(AppError):
    """已存在的集合与声明的 schema 不一致。

    Lite 与服务端都不支持给已有集合加字段，因此唯一正确的动作是「从 MySQL 重灌」，
    而不是就地修补。这里只抛不删：删除索引是重灌作业的第一步，属于编排层，
    让「启动服务」顺手 drop 掉一张有数据的集合，等于把可重建索引变成会丢数据的服务。
    """

    code = "vectorstore_schema_drift"
    http_status = 409

    def __init__(self, collection: str, issues: Sequence[str]) -> None:
        self.collection = collection
        self.issues = tuple(issues)
        # 面向调用方只说「要重建」，字段级差异进 detail（由错误处理器写日志）：
        # 把内部列名原样回显到响应体，等于用一次检索失败换一个结构泄露
        super().__init__(
            "检索索引结构与声明不一致，需要管理员从数据库重建索引",
            detail={"collection": collection, "issues": list(self.issues)},
        )


def open_client(settings: Settings) -> MilvusClient:
    """按配置连上 Milvus。uri 为空即嵌入式 Lite，与项目级约束一致。"""
    from pymilvus import MilvusClient

    if settings.use_milvus_lite:
        path = Path(settings.milvus_lite_path).expanduser()
        if settings.milvus_token.strip():
            # Lite 没有任何认证，传了 token 也会被静默忽略（实测 "u:p" 照连不误）。
            # 与其让运维以为「本机也在测认证路径」，不如在这里拒绝这个配置组合。
            raise ValidationError("milvus_uri 为空（Lite 模式）时不能配置 milvus_token")
        # Lite 在父目录不存在时直接抛 ConnectionConfigException，而默认值 ./data/...
        # 的 data 目录通常还没建；嵌入式路径不该把「目录没建」当成用户错误。
        path.parent.mkdir(parents=True, exist_ok=True)
        return MilvusClient(uri=str(path))

    uri = settings.milvus_uri.strip()
    if not uri:
        raise ValidationError("milvus_uri 为空时会走 Lite，Lite 模式下不应调用服务端连接")
    token = settings.milvus_token.strip()
    return MilvusClient(uri=uri, token=token) if token else MilvusClient(uri=uri)


def build_index_params(client: MilvusClient) -> Any:
    """把 INDEX_PLANS 翻译成 pymilvus 的索引参数。

    稀疏那一路必须显式写 metric BM25：实测 Lite 对 BT_MAX 直接拒，
    而 langchain-milvus 的默认稀疏 search_params 用 IP，同样被拒。
    """
    params = client.prepare_index_params()
    for plan in INDEX_PLANS:
        kwargs: dict[str, object] = dict(plan.params)
        if plan.metric_type:
            kwargs["metric_type"] = plan.metric_type
        params.add_index(field_name=plan.field_name, index_type=plan.index_type, **kwargs)
    return params


def ensure_collection(client: MilvusClient, *, collection: str, dim: int) -> bool:
    """建集合（若不存在）并校验一致，返回是否新建。

    真正执行的是生产代码，不是测试里另写一遍的建索引流程——否则「创建路径」从来没
    被跑过，测试只证明了声明本身自洽。
    """
    if client.has_collection(collection_name=collection):
        existing_issues = schema_drift_issues(client, collection, dim=dim)
        existing_issues += index_drift_issues(client, collection)
        if existing_issues:
            raise CollectionDriftError(collection, existing_issues)
        ensure_loaded(client, collection=collection)
        return False

    client.create_collection(
        collection_name=collection,
        schema=build_schema(dim=dim),
        index_params=build_index_params(client),
    )
    created_issues = schema_drift_issues(client, collection, dim=dim)
    if created_issues:
        # 刚建完就不一致，说明声明与 pymilvus 的翻译对不上，绝不能继续写入
        raise CollectionDriftError(collection, created_issues)
    ensure_loaded(client, collection=collection)
    return True


def schema_drift_issues(client: MilvusClient, collection: str, *, dim: int) -> tuple[str, ...]:
    return drift_issues(client.describe_collection(collection_name=collection), dim=dim)


def index_drift_issues(client: MilvusClient, collection: str) -> tuple[str, ...]:
    """比对已建索引与 INDEX_PLANS。

    只报「声明里有而实际没有」与「类型/度量不符」，不报多余索引：多一个索引是性能
    选择，少一个或度量写错则会让检索直接失败（例如稀疏索引建成 IP）。
    """
    names = client.list_indexes(collection_name=collection)
    described: dict[str, dict[str, Any]] = {}
    for name in names:
        info = client.describe_index(collection_name=collection, index_name=name)
        described[str(info.get("field_name") or name)] = info

    issues: list[str] = []
    for plan in INDEX_PLANS:
        info = described.get(plan.field_name)
        if info is None:
            issues.append(f"{plan.field_name} 缺少索引（声明为 {plan.index_type}）")
            continue
        actual_type = str(info.get("index_type", ""))
        if actual_type and actual_type != plan.index_type:
            issues.append(
                f"{plan.field_name} 索引类型不符：期望 {plan.index_type}，实际 {actual_type}"
            )
        actual_metric = str(info.get("metric_type") or "")
        if plan.metric_type and actual_metric != plan.metric_type:
            shown = actual_metric or "未设置"
            issues.append(f"{plan.field_name} 度量不符：期望 {plan.metric_type}，实际 {shown}")
    return tuple(issues)


def ensure_loaded(client: MilvusClient, *, collection: str) -> None:
    """集合处于 released 时所有检索都会报 code=101，服务端重启后就会停在这个状态。

    Lite 建完即 loaded，调用是幂等的；服务端不 load 就查不到，且报错发生在检索链路上，
    排查时很难想到是「没 load」。
    """
    state = client.get_load_state(collection_name=collection)
    loaded = getattr(state, "state", None) if not isinstance(state, dict) else state.get("state")
    name = getattr(loaded, "name", str(loaded))
    if name != "Loaded":
        client.load_collection(collection_name=collection)


def drop_collection(client: MilvusClient, *, collection: str) -> None:
    """显式删集合。只给重灌作业调用：删掉之后数据只能从 MySQL 重建。"""
    if client.has_collection(collection_name=collection):
        client.drop_collection(collection_name=collection)


def prepared_row(row: Mapping[str, object], *, dim: int) -> dict[str, object]:
    """校验并规范化单行，返回可写入的新字典（不修改入参）。

    抛错都带 chunk_id：导入作业要能把失败落到具体分块上。
    """
    where = row.get(CHUNK_PK_FIELD)
    label = f"chunk_id={where}" if where is not None else "该行"

    declared = set(declared_field_names())
    unknown = sorted(set(row) - declared)
    if unknown:
        raise ValidationError(f"{label} 含未声明字段 {unknown}")
    if SPARSE_FIELD in row:
        raise ValidationError(
            f"{label} 自带 {SPARSE_FIELD}：它是 BM25 函数的输出列，不能由写入方提供"
        )

    missing = [name for name in required_write_fields() if name not in row]
    if missing:
        raise ValidationError(f"{label} 缺少必填字段 {missing}")

    chunk_id = _positive_int(row[CHUNK_PK_FIELD], what=CHUNK_PK_FIELD, label=label)
    for field_name in ("tenant_id", "kb_id", "document_id", "version_id"):
        _positive_int(row[field_name], what=field_name, label=label)
    # ordinal 从 0 开始（见 db/models/content.py），不能按正整数校验，否则每个版本的
    # 第一个分块都写不进去
    _nonneg_int(row["ordinal"], what="ordinal", label=label)
    _nonneg_int(row["acl_version"], what="acl_version", label=label)

    _require_vector(row[DENSE_FIELD], dim=dim, label=label)

    payload: dict[str, object] = {key: value for key, value in row.items() if key != SPARSE_FIELD}
    payload[CHUNK_PK_FIELD] = chunk_id

    for field_name, limit in _BYTE_FIELD_LIMITS.items():
        if field_name in payload:
            _require_byte_length(payload[field_name], field_name, limit=limit, label=label)

    if not isinstance(row["is_active"], bool):
        raise ValidationError(f"{label} 的 is_active 必须是布尔值")

    payload[PRINCIPALS_FIELD] = _principals_payload(row[PRINCIPALS_FIELD], label=label)
    return payload


def _principals_payload(value: object, *, label: str) -> list[str]:
    """主体集合规范化。

    `normalize_principals` 抛的是 ValueError，缺 chunk_id 上下文；包一层让写入失败的
    日志能直接指到分块。传成字符串（而非列表）也要在这里拦住——否则逐字符校验，
    报出来的是「主体标识形状不合法：'d'」这种完全看不出问题的信息。
    """
    if not isinstance(value, Sequence) or isinstance(value, str | bytes):
        raise ValidationError(f"{label} 的 {PRINCIPALS_FIELD} 应为字符串序列")
    try:
        return list(normalize_principals(value))
    except ValueError as exc:
        raise ValidationError(f"{label} 的主体集合不合法：{exc}") from exc


def upsert_chunks(
    client: MilvusClient,
    *,
    collection: str,
    rows: Sequence[Mapping[str, object]],
    dim: int,
) -> int:
    """整批 upsert（不是 insert：重复主键不去重），返回写入行数。

    调用方负责分批；这里不 flush，小 segment 的代价由写入节奏决定，不由这里决定。
    """
    if not rows:
        return 0
    prepared = [prepared_row(row, dim=dim) for row in rows]
    result = client.upsert(collection_name=collection, data=prepared)
    # 实测 Lite 返回 {'upsert_count': n, 'ids': [...]}；服务端字段名一致但形态更松，
    # 拿不到计数时按提交行数放行，但计数对不上一定抛错——静默少写几行是检索缺块的头号成因
    count = len(prepared)
    if isinstance(result, dict) and "upsert_count" in result:
        count = int(str(result["upsert_count"]))
    if count != len(prepared):
        raise ConflictError(f"写入 {collection} 期望 {len(prepared)} 行，实际 {count} 行")
    return count


def rewrite_chunk_principals(
    client: MilvusClient,
    *,
    collection: str,
    updates: Mapping[int, Iterable[str]],
    acl_version: int | None = None,
) -> int:
    """权限重算的写入面：只改 principals（以及可选的 acl_version），不碰正文与向量。

    走 partial_update，前提是主键由 MySQL 的 chunk.id 提供（auto_id=True 时
    partial_update 会被拒）。空主体集合在这里一定抛错——它意味着「谁都看不见」，
    与「这条授权还没同步过来」在检索结果上无法区分，必须由调用方显式处理。

    `acl_version` **必须与 principals 同批写**。分两次写是可行的，但中间那段窗口里
    索引自己撒谎：主体集是新的、版本记的是旧的，下一轮 `read_indexed_rows` 读回「版本没动」
    于是再也不会有人重写这一行——撤销的权限就此常驻。传 None 保持旧行为（只改主体），
    给值则三列一起落：`{chunk_id, principals, acl_version}`。

    单次入参规模与 `activate_chunks` / `delete_chunk_ids` 共用一个上限，但**理由各不相同**，
    别当成同一条抄：那两处挡的是回读自截（误诊成数据丢失）与拼出来的表达式长度，这里挡的是
    **请求体本身**——一行最多带 `PRINCIPAL_MAX_CAPACITY` 个主体串，主键数量再大时一次 RPC 的
    体积与「失败要重来多少行」一起失控。服务端的请求体上限本机未测，所以这条是防御性的。

    返回的是**发出去几行**，不是「索引里现在是这个主体集」的证据：partial_update 没有回包计数，
    要记账请按提交的 updates 自己数（`services/indexing/acl_sync.py` 就是这么算的）。
    """
    version: int | None = None
    if acl_version is not None:
        version = _nonneg_int(acl_version, what="acl_version", label="权限重写条件")
    if len(updates) > DEFAULT_QUERY_PAGE_LIMIT:
        raise ValidationError(
            f"权限重写的 updates 有 {len(updates)} 个主键，"
            f"超过单次批量操作的上限 {DEFAULT_QUERY_PAGE_LIMIT}，需要分批重写"
        )

    payload: list[dict[str, object]] = []
    for chunk_id, refs in updates.items():
        label = f"chunk_id={chunk_id}"
        _positive_int(chunk_id, what=CHUNK_PK_FIELD, label=label)
        row: dict[str, object] = {
            CHUNK_PK_FIELD: chunk_id,
            PRINCIPALS_FIELD: _principals_payload(refs, label=label),
        }
        if version is not None:
            row["acl_version"] = version
        payload.append(row)
    if not payload:
        return 0
    client.upsert(collection_name=collection, data=payload, partial_update=True)
    return len(payload)


def delete_by_document(
    client: MilvusClient, *, collection: str, tenant_id: int, document_id: int
) -> int:
    """按文档批删。

    带 tenant_id 不是因为 document_id 会跨租户撞车（它是 MySQL 全局主键），而是为了
    守住一条纪律：**向量库上没有不带租户范围的批量操作**。一旦开了「按 id 直接删」的
    口子，下一个调用点就会漏掉范围，而删掉的行只能靠重灌回来。
    """
    _positive_int(tenant_id, what="tenant_id", label="删除条件")
    _positive_int(document_id, what="document_id", label="删除条件")
    expr = f"tenant_id == {tenant_id} and document_id == {document_id}"
    removed = client.delete(collection_name=collection, filter=expr)
    return len(removed) if isinstance(removed, list) else 0


def count_chunks(client: MilvusClient, *, collection: str, tenant_id: int) -> int:
    """重灌后的对账：MySQL chunk 数与索引行数是否一致。"""
    _positive_int(tenant_id, what="tenant_id", label="统计条件")
    rows = client.query(
        collection_name=collection,
        filter=f"tenant_id == {tenant_id}",
        output_fields=["count(*)"],
        consistency_level=CONSISTENCY_LEVEL,
    )
    if not rows:
        return 0
    first = rows[0]
    return int(first.get("count(*)", 0)) if isinstance(first, dict) else 0


@dataclass(frozen=True, slots=True)
class IndexedRow:
    """索引里某一行的**复用依据**，不是整行。

    两个判据必须来自索引本身而不是 MySQL：

    - `text_sha256`——正文变没变；
    - `embedding_model`——那批向量是哪个模型算的。`chunk.embedding_model` 记的是
      「该用哪个模型」，`write_chunks` 对复用行也重写它，所以它证明不了索引里的向量
      还是这个模型算的。换模型时只有这里的值会说真话。
    - `acl_version`——索引里那一行的主体集是哪个版本。不读回来就没有任何地方能发现
      「正文没变但权限变了」：那一行的向量仍可复用，于是它留在索引里的 principals
      停在旧集合上，而检索看起来完全正常。这是**静默失效的越权残留**，只有等值比较能抓。

    `is_active` 让编排看得出「上一轮放行到哪儿」，翻列因此是可重跑的。
    """

    chunk_id: int
    text_sha256: str
    embedding_model: str
    is_active: bool
    acl_version: int


def read_indexed_rows(
    client: MilvusClient,
    *,
    collection: str,
    tenant_id: int,
    version_id: int,
    page_limit: int = DEFAULT_QUERY_PAGE_LIMIT,
) -> tuple[IndexedRow, ...]:
    """读回某版本在索引里的现状，供编排决定「重嵌 / 复用 / 清理」。

    谓词带 tenant_id 沿用批删那条纪律；带 version_id 是因为**同文档的旧版本行还要留着**
    当回滚依据，混进来会被当成 stale 删掉——那不是清理，是丢数据。

    回包条数达到 `page_limit` 一律抛错（见模块 docstring）。读回来的行**不补默认值**：
    缺列或类型不对就 ConflictError 并指出 chunk_id。猜一个 `text_sha256` 会让该行判成
    「可复用」而它的向量其实对不上正文，猜 `is_active` 会让编排数错放行范围，猜
    `acl_version` 会把一次真实的权限变更读成「版本没动」——那一行的主体集就此停在旧值
    且不报错。三种猜法都让「索引里到底有什么」从此无法回答，而这正是本函数唯一要回答的问题。

    409 而不是 422：调用方参数错才归 422，这里失败的是索引内容与我们对它的假设不一致。
    """
    _positive_int(tenant_id, what="tenant_id", label="索引读取条件")
    _positive_int(version_id, what="version_id", label="索引读取条件")
    _positive_int(page_limit, what="page_limit", label="索引读取条件")

    rows = client.query(
        collection_name=collection,
        filter=f"tenant_id == {tenant_id} and version_id == {version_id}",
        output_fields=list(_INDEXED_ROW_FIELDS),
        limit=page_limit,
        consistency_level=CONSISTENCY_LEVEL,
    )
    if not isinstance(rows, list):
        raise ConflictError(
            f"读 {collection} 的回包不是行列表",
            detail={"received": type(rows).__name__},
        )
    if len(rows) >= page_limit:
        raise ConflictError(
            f"索引里 {collection} 的 version={version_id} 一次读回 {page_limit} 行，"
            "可能还有未读到的行，需要分页重读",
            detail={
                "collection": collection,
                "tenant_id": tenant_id,
                "version_id": version_id,
                "page_limit": page_limit,
            },
        )

    mapped: list[IndexedRow] = []
    seen: set[int] = set()
    for row in rows:
        indexed = _indexed_row(row)
        if indexed.chunk_id in seen:
            # 同一页里出现两次同一个主键：要么是我们读到了两份索引，要么是回包形状
            # 不是「一行一字典」。建成映射会静默留下后一份，前一份就此从 stale 判定里消失
            raise ConflictError(
                f"索引回包里 chunk_id={indexed.chunk_id} 出现多次",
                detail={"collection": collection, "version_id": version_id},
            )
        seen.add(indexed.chunk_id)
        mapped.append(indexed)
    return tuple(mapped)


@dataclass(frozen=True, slots=True)
class IndexedAclState:
    """索引里某一行的**权限版本**，只有两个字段是有意的。

    它与 `IndexedRow` 回答的是两个不同的问题：那边问「这一行的向量还能不能复用」，
    这边问「这一行的主体集是不是目标版本」。合成一个宽读取，权限同步就要为每一行拉回正文摘要、
    模型名与 `is_active`——而它一个都不消费。窄的那一侧还能走 INVERTED 索引（`document_id`
    在 `INDEX_PLANS` 里），宽的那一侧不能。
    """

    chunk_id: int
    acl_version: int


def read_indexed_acl_states(
    client: MilvusClient,
    *,
    collection: str,
    tenant_id: int,
    document_id: int,
    page_limit: int = DEFAULT_QUERY_PAGE_LIMIT,
) -> tuple[IndexedAclState, ...]:
    """读回某文档**全部版本**在索引里的权限版本，供权限同步决定刷哪几行。

    谓词按 document_id 而不是 version_id，这是本轮的裁决而不是疏忽：`is_active=False` 的历史
    版本行也要刷。只刷当前版会留一个静默的越权形状——一次 `VERSION_ACTIVATED` 切版就把旧版本
    那批行推成可见，而它们的 principals 停在撤销前的集合上，不报错。
    `read_indexed_rows` 反过来**必须**按 version 过滤（旧版本行是回滚依据，混进来会被当 stale
    删掉），所以这里不复用它，两处的谓词不该被下一个人「顺手对齐」。

    截断守卫与 `read_indexed_rows` 同源且同样不可省：回包条数撞上 `page_limit` 就抛错。
    这里被截断的后果比那边更直接——漏读的行不会进 `updates`，于是它们停在旧主体集上，
    而 `acl_version` 让下一轮判定读成「已经同步过了」。那是一条自我掩盖的漏刷。

    不回退默认值：缺列或类型不对一律 409 并指出 chunk_id。猜一个 `acl_version` 会让那一行
    永久跳过重写，而「猜出来的版本」与「真没记过版本」在回包里长得一模一样。
    """
    _positive_int(tenant_id, what="tenant_id", label="权限版本读取条件")
    _positive_int(document_id, what="document_id", label="权限版本读取条件")
    _positive_int(page_limit, what="page_limit", label="权限版本读取条件")

    rows = client.query(
        collection_name=collection,
        filter=f"tenant_id == {tenant_id} and document_id == {document_id}",
        output_fields=list(_INDEXED_ACL_FIELDS),
        limit=page_limit,
        consistency_level=CONSISTENCY_LEVEL,
    )
    if not isinstance(rows, list):
        raise ConflictError(
            f"读 {collection} 的权限版本回包不是行列表",
            detail={"received": type(rows).__name__},
        )
    if len(rows) >= page_limit:
        raise ConflictError(
            f"索引里 {collection} 的 document={document_id} 一次读回 {page_limit} 行，"
            "可能还有未读到的行，需要分页重读",
            detail={
                "collection": collection,
                "tenant_id": tenant_id,
                "document_id": document_id,
                "page_limit": page_limit,
            },
        )

    states: list[IndexedAclState] = []
    seen: set[int] = set()
    for row in rows:
        state = _indexed_acl_state(row)
        if state.chunk_id in seen:
            raise ConflictError(
                f"权限版本回包里 chunk_id={state.chunk_id} 出现多次",
                detail={"collection": collection, "document_id": document_id},
            )
        seen.add(state.chunk_id)
        states.append(state)
    return tuple(states)


@dataclass(frozen=True, slots=True)
class IndexedAclPrincipalState:
    """索引里某一行的**权限与可见性全貌**：对账在索引那一侧的唯一输入。

    与 `IndexedAclState` 的区别不是「多两列」而是**多两个问题**。那边问「要不要刷这一行」，
    而 `is_active` 与 `principals` 对那个问题毫无帮助（刷的时候整批一起写，不必先读回来）；
    这边问「索引说的和真相源一致吗」，于是必须看得见主体数组本身与可见性旗标——只看
    `acl_version` 的对账在「版本记上了而数组没写对」这一支上永远干净。

    `principals` 是**索引里的原样**（不 strip、不排序、不去重）：读路径的职责是「服务端存了
    什么」，规范化在写侧（`normalize_principals`）已经做过，比较侧（`evaluation/reconcile.py`）
    按集合比。在这里偷偷规范化，就会让「库里真有一批未规范化的行」这个事实消失。
    """

    chunk_id: int
    acl_version: int
    principals: tuple[str, ...]
    is_active: bool


def read_indexed_acl_principal_states(
    client: MilvusClient,
    *,
    collection: str,
    tenant_id: int,
    document_id: int,
    page_limit: int = DEFAULT_QUERY_PAGE_LIMIT,
) -> tuple[IndexedAclPrincipalState, ...]:
    """读回某文档**全部版本**在索引里的权限数组与可见性，供对账与真相源逐行比。

    谓词、截断守卫、重复主键守卫都与 `read_indexed_acl_states` 同源，理由也同源：
    按 document 而不是 version 过滤（历史版本行的残留正是对账要找的东西），回包条数撞上
    `page_limit` 就抛（对账把「没读到的行」diff 成「索引里没有的行」，就是把漏读报成
    `missing_row` 或反过来报成干净——两侧都可能，且都不报错）。

    **不抽公共函数**是有意偏离 DRY：三处读表面向三个不同的失效形状（复用判定 / 跳过判定 /
    一致性判定），各自的报错文案要能说出「在这里截断意味着什么」。把守卫合流会让那三句话
    退化成一句「分页超限」，而这一层最贵的正是「运维看一眼就知道该修哪一侧」。

    空数组**照原样返回、不报错**：一行 `principals=[]` 在检索上等价于「对所有人失踪」，
    那是被对账报出来的漂移，不是读路径的入参错误——在这里抛异常反而让报告说不出是哪一行。
    """
    _positive_int(tenant_id, what="tenant_id", label="权限对账读取条件")
    _positive_int(document_id, what="document_id", label="权限对账读取条件")
    _positive_int(page_limit, what="page_limit", label="权限对账读取条件")

    rows = client.query(
        collection_name=collection,
        filter=f"tenant_id == {tenant_id} and document_id == {document_id}",
        output_fields=list(_INDEXED_ACL_PRINCIPAL_FIELDS),
        limit=page_limit,
        consistency_level=CONSISTENCY_LEVEL,
    )
    if not isinstance(rows, list):
        raise ConflictError(
            f"读 {collection} 的权限对账行回包不是行列表",
            detail={"received": type(rows).__name__},
        )
    if len(rows) >= page_limit:
        raise ConflictError(
            f"索引里 {collection} 的 document={document_id} 一次读回 {page_limit} 行，"
            "可能还有未读到的行，需要分页重读",
            detail={
                "collection": collection,
                "tenant_id": tenant_id,
                "document_id": document_id,
                "page_limit": page_limit,
            },
        )

    states: list[IndexedAclPrincipalState] = []
    seen: set[int] = set()
    for row in rows:
        state = _indexed_acl_principal_state(row)
        if state.chunk_id in seen:
            raise ConflictError(
                f"权限对账回包里 chunk_id={state.chunk_id} 出现多次",
                detail={"collection": collection, "document_id": document_id},
            )
        seen.add(state.chunk_id)
        states.append(state)
    return tuple(states)


def activate_chunks(
    client: MilvusClient,
    *,
    collection: str,
    tenant_id: int,
    version_id: int,
    chunk_ids: Sequence[int],
) -> int:
    """整版放行：把这些分块在索引里翻成可见，返回真正翻了的行数。

    只带主键与 `is_active` 的 partial_update——**绝不回传 dense**。reused 行的向量只在
    索引里（MySQL 不存向量），带上一个空向量去翻可见性等于把那块变成「能召回但距离
    全错」的行，而这件事不报错。

    与批删不同，这里必须**先回读确认归属**：partial_update 按主键写，谓词管不住它。
    一个不属于本租户本版本的 id 混进来，轻则放行别人的行（越权），重则造出一行没有
    向量的残缺记录（此后的每次检索都带着它）。回读走带 INVERTED 索引的 query，一次往返。

    `limit=len(ids)` 在作业内不会自截：编排先跑过 `read_indexed_rows`，比
    `DEFAULT_QUERY_PAGE_LIMIT` 还大的版本在那一步就报错了。但本函数是公开入口，
    因此仍显式核对条数——**自截的回包会被下面的归属检查报成「不在索引里」**，把一次
    「该分批」说成一次「数据丢失」，那是最难查的一种误诊。
    """
    ids = _id_list(chunk_ids, label="激活条件")
    _positive_int(tenant_id, what="tenant_id", label="激活条件")
    _positive_int(version_id, what="version_id", label="激活条件")
    if not ids:
        return 0
    if len(ids) > DEFAULT_QUERY_PAGE_LIMIT:
        raise ValidationError(
            f"激活条件的 chunk_ids 去重后有 {len(ids)} 个，"
            f"超过单次归属回读的上限 {DEFAULT_QUERY_PAGE_LIMIT}，需要分批放行"
        )

    found = client.query(
        collection_name=collection,
        filter=_scoped_id_filter(tenant_id, version_id, ids),
        output_fields=[CHUNK_PK_FIELD],
        limit=len(ids),
        consistency_level=CONSISTENCY_LEVEL,
    )
    if not isinstance(found, list):
        # 不能退化成「一行都没读到」：那会被下面的归属检查报成 missing，把一次客户端
        # 形状问题说成是数据丢失，排查方向就此被带偏
        raise ConflictError(
            f"放行前的归属回读不是行列表，收到 {type(found).__name__}",
            detail={"collection": collection, "version_id": version_id},
        )
    present: set[int] = set()
    for row in found:
        if not isinstance(row, dict) or CHUNK_PK_FIELD not in row:
            raise ConflictError(
                "放行前的归属回读拿不到主键",
                detail={"collection": collection, "received": type(row).__name__},
            )
        present.add(_read_int(row[CHUNK_PK_FIELD], CHUNK_PK_FIELD, label="归属回读"))

    missing = [chunk_id for chunk_id in ids if chunk_id not in present]
    if missing:
        raise ConflictError(
            f"待放行的分块有 {len(missing)} 个不在索引的这一版里，最早见 chunk_id={missing[0]}",
            detail={
                "collection": collection,
                "tenant_id": tenant_id,
                "version_id": version_id,
                "missing": missing,
            },
        )

    client.upsert(
        collection_name=collection,
        data=[{CHUNK_PK_FIELD: chunk_id, "is_active": True} for chunk_id in ids],
        partial_update=True,
    )
    return len(ids)


def delete_chunk_ids(
    client: MilvusClient,
    *,
    collection: str,
    tenant_id: int,
    version_id: int,
    chunk_ids: Sequence[int],
) -> int:
    """清理重嵌后多出来的索引行（MySQL 该版本已不再持有它们）。

    谓词带 tenant + version 与 `delete_by_document` 同一条纪律：chunk_id 虽是全局主键，
    但「按 id 直接删」一旦成为惯例，下一个调用点就会漏掉范围，而删掉的行只能靠重灌回来。
    因为范围由谓词约束，这里**不需要**回读：越界的 id 匹配不到行，最坏是少删（重跑再删），
    不是删错。

    返回的是客户端报回来的条数，**不是删除成功的证据**——服务端可能回别的形态而拿不到
    条数，那时这里是 0。要记账请按提交的 `chunk_ids` 自己数（去重后的条数即请求条数）。

    条数上限与 `activate_chunks` 共用一个：这里的风险不是误诊而是**拼出来的表达式长度**
    （一行约 8 字节数字 + 分隔符，服务端的表达式上限本机未测）。作业内本来到不了这个数
    ——比它大的版本在 `read_indexed_rows` 就报错了，加这一道是为了让旁路调用点炸在
    发 RPC 之前，而不是收到一条看不懂的客户端错误。
    """
    ids = _id_list(chunk_ids, label="删除条件")
    _positive_int(tenant_id, what="tenant_id", label="删除条件")
    _positive_int(version_id, what="version_id", label="删除条件")
    if not ids:
        return 0
    if len(ids) > DEFAULT_QUERY_PAGE_LIMIT:
        raise ValidationError(
            f"删除条件的 chunk_ids 去重后有 {len(ids)} 个，"
            f"超过单次批量操作的上限 {DEFAULT_QUERY_PAGE_LIMIT}，需要分批删除"
        )

    removed = client.delete(
        collection_name=collection, filter=_scoped_id_filter(tenant_id, version_id, ids)
    )
    return len(removed) if isinstance(removed, list) else 0


def _scoped_id_filter(tenant_id: int, version_id: int, ids: Sequence[int]) -> str:
    """`tenant_id == 7 and version_id == 21 and chunk_id in [5, 6]`。

    括号里的字面量只可能是 `_id_list` 产出的正整数，没有拼接外部文本的空间。
    """
    joined = ", ".join(str(chunk_id) for chunk_id in ids)
    return f"tenant_id == {tenant_id} and version_id == {version_id} and chunk_id in [{joined}]"


def _id_list(chunk_ids: Sequence[int], *, label: str) -> list[int]:
    """校验 + 去重，保持首次出现顺序。

    字符串会先在这里被拦住：`for value in "5"` 得到 `'5'`，报出来是「chunk_id 应为整数，
    收到 str」，看不出传的是整个 id 串而不是某个 id。
    """
    if isinstance(chunk_ids, str | bytes) or not isinstance(chunk_ids, Sequence):
        raise ValidationError(f"{label} 的 chunk_ids 应为整数序列")
    ids: list[int] = []
    seen: set[int] = set()
    for value in chunk_ids:
        chunk_id = _positive_int(value, what=CHUNK_PK_FIELD, label=label)
        if chunk_id not in seen:
            seen.add(chunk_id)
            ids.append(chunk_id)
    return ids


def _indexed_row(row: object) -> IndexedRow:
    if not isinstance(row, dict):
        raise ConflictError("索引回包的一行不是字典", detail={"received": type(row).__name__})
    where = row.get(CHUNK_PK_FIELD)
    label = f"chunk_id={where}" if where is not None else "该行"

    missing = [name for name in _INDEXED_ROW_FIELDS if name not in row]
    if missing:
        raise ConflictError(
            f"{label} 缺少读回字段 {missing[0]}",
            detail={"missing": missing, "row_keys": sorted(row)},
        )
    return IndexedRow(
        chunk_id=_read_int(row[CHUNK_PK_FIELD], CHUNK_PK_FIELD, label=label),
        text_sha256=_read_str(row["text_sha256"], "text_sha256", label=label),
        embedding_model=_read_str(row["embedding_model"], "embedding_model", label=label),
        is_active=_read_bool(row["is_active"], "is_active", label=label),
        acl_version=_read_nonneg_int(row["acl_version"], "acl_version", label=label),
    )


def _indexed_acl_state(row: object) -> IndexedAclState:
    """`_indexed_row` 的窄版：同样的三条判据（一行必须是字典、必须带全部请求列、按列取值）。

    按列名取而不是按位置解包：回包列序由服务端决定，位置解包在缺列时会把下一列的值
    当成主键，那种错看起来像「主键跳号」，排查方向完全错。
    """
    if not isinstance(row, dict):
        raise ConflictError("权限版本回包的一行不是字典", detail={"received": type(row).__name__})
    where = row.get(CHUNK_PK_FIELD)
    label = f"chunk_id={where}" if where is not None else "该行"

    missing = [name for name in _INDEXED_ACL_FIELDS if name not in row]
    if missing:
        raise ConflictError(
            f"{label} 缺少读回字段 {missing[0]}",
            detail={"missing": missing, "row_keys": sorted(row)},
        )
    return IndexedAclState(
        chunk_id=_read_int(row[CHUNK_PK_FIELD], CHUNK_PK_FIELD, label=label),
        acl_version=_read_nonneg_int(row["acl_version"], "acl_version", label=label),
    )


def _indexed_acl_principal_state(row: object) -> IndexedAclPrincipalState:
    """**不做规范化**的 principals 读回——与 `_principals_payload` 刻意相反。

    写侧那一层把输入过 `normalize_principals`（strip / 去重 / 排序 / 空集抛错），因为它必须
    保证「进 ARRAY 的串与查询表达式里的串是同一批串」。读侧再做一遍就抹掉了我们要找的东西：
    库里真有一批未规范化的行（绕过写路径的手工修复、或服务端一次部分写）时，规范化会让
    对账读成「一致」，而检索按未规范化的串过滤——「所有人都查不到」正是这条链的形状。
    空数组同样原样交回：它是一次**要报出来的漂移**，不是入参错误。

    仍挡两种形状：字符串/字节串（服务端返回一个 `"user:1"` 而不是 `["user:1"]` 时，逐字符
    校验会把元素报成 `'u'`，看不出问题）、非字符串元素（ARRAY 的元素类型由 schema 定为
    VARCHAR，回来不是串说明这一列被别的东西写过）。
    """
    if not isinstance(row, dict):
        raise ConflictError("权限对账回包的一行不是字典", detail={"received": type(row).__name__})
    where = row.get(CHUNK_PK_FIELD)
    label = f"chunk_id={where}" if where is not None else "该行"

    missing = [name for name in _INDEXED_ACL_PRINCIPAL_FIELDS if name not in row]
    if missing:
        raise ConflictError(
            f"{label} 缺少读回字段 {missing[0]}",
            detail={"missing": missing, "row_keys": sorted(row)},
        )

    value = row[PRINCIPALS_FIELD]
    if isinstance(value, str | bytes) or not isinstance(value, Sequence):
        raise ConflictError(
            f"{label} 的 {PRINCIPALS_FIELD} 应为字符串序列，收到 {type(value).__name__}",
            detail={"field": PRINCIPALS_FIELD, "received": type(value).__name__},
        )
    for item in value:
        if not isinstance(item, str):
            raise ConflictError(
                f"{label} 的 {PRINCIPALS_FIELD} 含非字符串元素 {type(item).__name__}",
                detail={"field": PRINCIPALS_FIELD, "received": type(item).__name__},
            )

    return IndexedAclPrincipalState(
        chunk_id=_read_int(row[CHUNK_PK_FIELD], CHUNK_PK_FIELD, label=label),
        acl_version=_read_nonneg_int(row["acl_version"], "acl_version", label=label),
        principals=tuple(value),
        is_active=_read_bool(row["is_active"], "is_active", label=label),
    )


def _read_nonneg_int(value: object, field_name: str, *, label: str) -> int:
    """读路径的非负整数校验。与 `_read_int` 分开而不是加一个 `allow_zero` 开关：

    两列的判据本来就不同（主键必须为正，`acl_version` 从 0 起——`prepared_row` 收它，
    而 0 正是「没记过版本」那一行的真值）。合成一个带旗标的函数，调用点就看不出
    哪一列允许 0，而「把 0 当成合法值」这件事必须是显式的：猜一个非零默认会让一次
    权限变更被比对成「版本没变」，那是要漏的正是这一条。
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConflictError(
            f"{label} 的 {field_name} 应为整数，收到 {type(value).__name__}",
            detail={"field": field_name, "received": type(value).__name__},
        )
    if value < 0:
        raise ConflictError(
            f"{label} 的 {field_name} 不能为负，收到 {value}",
            detail={"field": field_name, "value": value},
        )
    return value


def _read_int(value: object, field_name: str, *, label: str) -> int:
    """读路径的正整数校验：形状不对报 409，不像写路径那样报「你参数传错了」。"""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConflictError(
            f"{label} 的 {field_name} 应为整数，收到 {type(value).__name__}",
            detail={"field": field_name, "received": type(value).__name__},
        )
    if value <= 0:
        raise ConflictError(
            f"{label} 的 {field_name} 必须为正整数，收到 {value}",
            detail={"field": field_name, "value": value},
        )
    return value


def _read_str(value: object, field_name: str, *, label: str) -> str:
    # 不回显值本身：库里可能是别的来源写进去的长文本
    if not isinstance(value, str):
        raise ConflictError(
            f"{label} 的 {field_name} 应为字符串，收到 {type(value).__name__}",
            detail={"field": field_name, "received": type(value).__name__},
        )
    return value


def _read_bool(value: object, field_name: str, *, label: str) -> bool:
    if not isinstance(value, bool):
        raise ConflictError(
            f"{label} 的 {field_name} 应为布尔值，收到 {type(value).__name__}",
            detail={"field": field_name, "received": type(value).__name__},
        )
    return value


def _positive_int(value: object, *, what: str, label: str) -> int:
    number = _as_int(value, what=what, label=label)
    if number <= 0:
        raise ValidationError(f"{label} 的 {what} 必须为正整数，收到 {number}")
    return number


def _nonneg_int(value: object, *, what: str, label: str) -> int:
    number = _as_int(value, what=what, label=label)
    if number < 0:
        raise ValidationError(f"{label} 的 {what} 不能为负，收到 {number}")
    return number


def _as_int(value: object, *, what: str, label: str) -> int:
    # bool 是 int 的子类，True 写进 tenant_id 拼出的表达式是 `tenant_id == 1`，
    # 语义上完全错位，因此显式拦住
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{label} 的 {what} 应为整数，收到 {type(value).__name__}")
    return value


def _require_vector(value: object, *, dim: int, label: str) -> None:
    if isinstance(value, str | bytes) or not isinstance(value, Sequence):
        raise ValidationError(f"{label} 的 {DENSE_FIELD} 应为数字序列")
    if len(value) != dim:
        raise ValidationError(f"{label} 的 {DENSE_FIELD} 维度为 {len(value)}，期望 {dim}")
    for item in value:
        if isinstance(item, bool) or not isinstance(item, int | float):
            raise ValidationError(f"{label} 的 {DENSE_FIELD} 含非数字元素")


def _require_byte_length(value: object, field_name: str, *, limit: int, label: str) -> None:
    if not isinstance(value, str):
        raise ValidationError(f"{label} 的 {field_name} 应为字符串")
    # 字节数：Milvus 的 max_length 在服务端按字节比对，Lite 按字符比对，取严的那一侧
    size = len(value.encode("utf-8"))
    if size > limit:
        raise ValidationError(f"{label} 的 {field_name} 占 {size} 字节，超过上限 {limit}")


__all__ = [
    "DEFAULT_QUERY_PAGE_LIMIT",
    "CollectionDriftError",
    "IndexedAclPrincipalState",
    "IndexedAclState",
    "IndexedRow",
    "activate_chunks",
    "build_index_params",
    "count_chunks",
    "delete_by_document",
    "delete_chunk_ids",
    "drop_collection",
    "ensure_collection",
    "ensure_loaded",
    "index_drift_issues",
    "open_client",
    "prepared_row",
    "read_indexed_acl_principal_states",
    "read_indexed_acl_states",
    "read_indexed_rows",
    "rewrite_chunk_principals",
    "schema_drift_issues",
    "upsert_chunks",
]
