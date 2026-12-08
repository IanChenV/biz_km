"""chunk collection 的字段与索引声明。全系统唯一允许定义 Milvus 结构的地方。

集合是 MySQL 的派生索引：这里的任何字段丢失都可以重灌，因此 schema 变更的代价
（重建集合）被视为可接受，不做「兼容旧 schema」的迁移代码。

几条会静默出错的规矩在这里定死：

- **主键是 chunk.id 且 auto_id=False**。Milvus 的 insert 对重复主键不去重（要 upsert），
  而 auto_id=True 会同时关掉 partial_update；LangChain 的 Milvus 封装在缺 ids 时会
  悄悄翻成 auto_id=True 的 INT64 主键，那样每次重灌都是新行，索引无限膨胀。
- **enable_dynamic_field=False**。开动态字段后写错字段名（principals 拼错）不会报错，
  而是落进 $meta，于是这一行的权限过滤形同虚设——越权且不显形。
- **tenant_id 必须进过滤表达式**。principal_ref 里的 `everyone:*` 跨租户完全相同，
  只按主体集合相交过滤会让 A 租户的公开文档出现在 B 租户结果里。
- **principals 用 ARRAY 存符号引用**（`department:12` 等），不存展开后的用户。
  口径来自 services/acl/principals，向量库侧不参与判定。
- **embedding_model 随行携带**。换向量模型等于换语义空间，旧向量不会报错、只会变
  得毫无意义；没有这一列就无法区分「可复用」与「必须重算」。

Lite 与 Standalone 在字段与索引层面同构（见 analyzer_params 的取值依据），因此不引入
「本机一套、线上另一套」的分支配置——两套口径迟早会在权限过滤上分叉。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from pymilvus import CollectionSchema, DataType, FieldSchema, Function, FunctionType

from kb.db.models.acl import PRINCIPAL_REF_MAX_LENGTH
from kb.db.models.content import SHA256_HEX_MAX_LENGTH
from kb.services.acl.principals import PRINCIPAL_SEPARATOR

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

COLLECTION_DESCRIPTION = "RAG 检索单位：分块正文、稠密向量、稀疏向量与生效主体集合"

#: 分块正文列宽。Milvus `max_length` 的单位（字节还是字符）本机没有实测过越界写入，
#: 因此按最坏口径「字节」记账：16384 字节约合 5400 个汉字。
#: 别把分块侧的 `MILVUS_TEXT_SAFE_BYTES=12288` 当成保证——那是**舒适区告警线**：单个原子单元
#: （超长代码块、单行整表）可以远超它，分块层只发 note、不截断不丢弃（`chunking/draft.py` 契约 3）。
#: 真正的红线是 MySQL `chunk.text` 的 65535 字节，越过去 INSERT 直接 1406；那一档由
#: `ChunkDraft.is_storable` 与 `ChunkPlan.summary()["not_storable"]` 标出，
#: 处置由编排层裁决（P3-2）。
TEXT_MAX_LENGTH = 16_384
#: 标量短文本列的宽度，与 MySQL 侧口径保持一致
MODEL_NAME_MAX_LENGTH = 128

#: 单文档可挂的主体数量上限。Milvus ARRAY 的 max_capacity 硬上限是 4096，
#: 这里取远低于它的值，超出即报错——截断等于悄悄改权限。
PRINCIPAL_MAX_CAPACITY = 256

#: HNSW 构建参数。efConstruction 换的是建索引时间与召回率，与查询无关，
#: 因此放在 schema 侧而不是检索侧，避免每处检索各写一套。
HNSW_M = 16
HNSW_EF_CONSTRUCTION = 200

DENSE_FIELD = "dense"
SPARSE_FIELD = "sparse"
TEXT_FIELD = "text"
PRINCIPALS_FIELD = "principals"
CHUNK_PK_FIELD = "chunk_id"


def analyzer_params() -> dict[str, object]:
    """BM25 需要的中文分词器配置，Lite 与 Standalone 用同一份。

    取值依据（两侧都实测/核实过，不是猜的）：

    - Milvus 3.0 的文档已**移除** `{"type": "chinese"}` 这类内置分析器别名，只保留
      细粒度写法 `{"tokenizer": {"type": "jieba"}}`；2.6 LTS 同时接受两者。
      所以细粒度写法是唯一在三代（2.6 server / 3.0 server / Lite 3.x）都成立的取值。
    - Lite 的分析器工厂只认 `standard` 与 `jieba`；实测传 `{"type": "chinese"}` 报
      `unknown tokenizer type: 'chinese' (supported: 'standard', 'jieba')`，而
      `{"tokenizer": {"type": "jieba"}}` 会被正常解析。

    jieba 在 Lite 侧是可选依赖（milvus-lite 的 `chinese` extra），缺包时建集合直接抛
    `JiebaAnalyzer requires the 'jieba' package`——这是显式失败，不会静默退化成
    standard 分词（Lite 源码刻意如此）。因此 `jieba>=0.42` 已进 dev 依赖，服务端自带
    jieba 无需额外安装。

    中文召回已在 Lite 3.2.2 + jieba 0.42.1 上实测通过（见 test_vectorstore_lite.py）：
    查「差旅报销」能召回含该词的分块、召不回不相关的分块；换成 standard 分词则同样的
    查询返回空列表。仍未验证的是 **排序质量**：Lite 的 BM25 IDF 只在单个 segment 内
    统计，与服务端全局 IDF 不同，相关性排序要在 `docker/milvus.yml` 上复核。
    """
    return {"tokenizer": {"type": "jieba"}}


@dataclass(frozen=True)
class IndexPlan:
    """一个字段上的索引意图，由 apply_indexes 翻译成 pymilvus 参数。

    刻意存成数据而非直接调 client：这样「索引计划」可以在没有 Milvus 的情况下
    被断言与比对，也为之后的 schema 漂移检查留了口子。
    """

    field_name: str
    index_type: str
    metric_type: str | None = None
    params: dict[str, object] = field(default_factory=dict)


#: 稠密走 HNSW + COSINE（未归一化的向量也能比出方向）；稀疏必须写 metric BM25，
#: 实测 Lite 3.2.2 对 BT_MAX 直接报「requires SPARSE_INVERTED_INDEX with metric BM25」，
#: 而 langchain-milvus 的默认稀疏 search_params 用 IP，同样会被拒。
#:
#: **principals 不在这里**：ARRAY 字段不能建标量索引。Lite 3.2.2 实测报
#: `field type ARRAY does not support scalar index`，Milvus 3.0 的 index 文档同样
#: 把 ARRAY 排除在标量索引之外。于是权限谓词只能是扫描期过滤——这不影响正确性，
#: 但意味着「先靠 tenant_id / 向量 topk 收窄候选，再用 ARRAY 谓词筛可见性」是
#: 唯一的性能形状，检索层不要把 ACL 当成索引来优化。
INDEX_PLANS: tuple[IndexPlan, ...] = (
    IndexPlan("tenant_id", "INVERTED"),
    IndexPlan("kb_id", "INVERTED"),
    IndexPlan("document_id", "INVERTED"),
    IndexPlan("version_id", "INVERTED"),
    IndexPlan("is_active", "INVERTED"),
    IndexPlan(
        DENSE_FIELD,
        "HNSW",
        metric_type="COSINE",
        params={"M": HNSW_M, "efConstruction": HNSW_EF_CONSTRUCTION},
    ),
    IndexPlan(SPARSE_FIELD, "SPARSE_INVERTED_INDEX", metric_type="BM25"),
)


def build_fields(*, dim: int) -> tuple[FieldSchema, ...]:
    """字段顺序即写入行的列集合；缺列报错，多列因动态字段关闭而报错。"""
    if dim <= 0:
        raise ValueError(f"向量维度必须为正整数，收到 {dim}")

    return (
        FieldSchema(
            name=CHUNK_PK_FIELD,
            dtype=DataType.INT64,
            is_primary=True,
            auto_id=False,
            description="MySQL chunk.id，重灌与 upsert 都靠它对齐",
        ),
        # 不做 partition key：Lite 3.2.2 建表时接受该标记，但 describe_collection 不再
        # 回显，等于「本机无法证实的布局参数」；跨租户隔离靠表达式 + 结果侧二次过滤，
        # 分区裁剪只是待评估的性能优化，要等能在 docker/milvus.yml 上验证时再开。
        FieldSchema(name="tenant_id", dtype=DataType.INT64),
        FieldSchema(name="kb_id", dtype=DataType.INT64),
        FieldSchema(name="document_id", dtype=DataType.INT64),
        FieldSchema(name="version_id", dtype=DataType.INT64),
        FieldSchema(name="ordinal", dtype=DataType.INT64),
        FieldSchema(
            name=TEXT_FIELD,
            dtype=DataType.VARCHAR,
            max_length=TEXT_MAX_LENGTH,
            enable_analyzer=True,
            analyzer_params=analyzer_params(),
            description="BM25 输入，同时是引用展示与重排的文本",
        ),
        FieldSchema(name=DENSE_FIELD, dtype=DataType.FLOAT_VECTOR, dim=dim),
        FieldSchema(name=SPARSE_FIELD, dtype=DataType.SPARSE_FLOAT_VECTOR),
        FieldSchema(
            name=PRINCIPALS_FIELD,
            dtype=DataType.ARRAY,
            element_type=DataType.VARCHAR,
            # max_capacity 是 ARRAY 的必填项；max_length 不写会取默认 100，
            # 于是 128 宽的主体标识会被静默截断——截断的就是另一条授权
            max_capacity=PRINCIPAL_MAX_CAPACITY,
            max_length=PRINCIPAL_REF_MAX_LENGTH,
            description="生效主体，符号引用；由 document_acl 整批同步",
        ),
        FieldSchema(name="is_active", dtype=DataType.BOOL),
        FieldSchema(
            name="embedding_model", dtype=DataType.VARCHAR, max_length=MODEL_NAME_MAX_LENGTH
        ),
        FieldSchema(name="text_sha256", dtype=DataType.VARCHAR, max_length=SHA256_HEX_MAX_LENGTH),
        FieldSchema(
            name="acl_version", dtype=DataType.INT64, description="主体集合版本，用于幂等重写"
        ),
    )


def build_schema(*, dim: int) -> CollectionSchema:
    """构造带 BM25 函数的集合 schema。

    BM25 函数把 text 映射到 sparse，因此 sparse 是函数输出列，写入时不能自带值；
    反过来 text 必须由调用方给出，否则分词结果为空，稀疏召回静默为 0。

    分析器挂在 **text 字段**而不是函数 params 上：官方文档两种都接受（服务端会把
    字段级配置转成 multi_analyzer_params），但 Lite 3.2.2 的函数构建器读的是
    `in_field.analyzer_params`（milvus_lite/function/builder.py:64），只配函数级
    会让本机分词器退化成默认 standard——中文稀疏召回变差且不报错。
    """
    schema = CollectionSchema(
        fields=list(build_fields(dim=dim)),
        description=COLLECTION_DESCRIPTION,
        auto_id=False,
        enable_dynamic_field=False,
    )

    schema.add_function(
        Function(
            name="chunk_bm25",
            function_type=FunctionType.BM25,
            input_field_names=[TEXT_FIELD],
            output_field_names=[SPARSE_FIELD],
        )
    )
    return schema


def index_plan_map() -> dict[str, IndexPlan]:
    return {plan.field_name: plan for plan in INDEX_PLANS}


def declared_field_names() -> tuple[str, ...]:
    """供写入路径校验「行里的键都在 schema 里」，避免拼错字段名后静默丢数据。"""
    return tuple(f.name for f in build_fields(dim=1))


def normalize_principals(principals: Iterable[str]) -> tuple[str, ...]:
    """校验并去重主体集合，返回稳定顺序。

    这里只校验存储约束（容量、长度、形状），语义由 services/acl 负责。
    抛错而不是截断：截断掉的 `department:12` 意味着该部门成员查不到这篇文档，
    而查不到与「没授权」在结果上无法区分。
    """
    seen: set[str] = set()
    for raw in principals:
        ref = raw.strip()
        if not ref:
            raise ValueError("主体集合含空串")
        if len(ref) > PRINCIPAL_REF_MAX_LENGTH:
            # 先判长度再判形状：超长本身就足以说明这行不能进索引，与形状无关
            raise ValueError(f"主体标识超长（>{PRINCIPAL_REF_MAX_LENGTH}）：{ref!r}")
        if PRINCIPAL_SEPARATOR not in ref:
            raise ValueError(f"主体标识形状不合法：{raw!r}")
        seen.add(ref)

    if not seen:
        raise ValueError("主体集合为空：空数组会让任何主体都匹配不到，文档从此不可见")
    if len(seen) > PRINCIPAL_MAX_CAPACITY:
        raise ValueError(f"主体数量 {len(seen)} 超过 max_capacity {PRINCIPAL_MAX_CAPACITY}")

    return tuple(sorted(seen))


def drift_issues(description: dict[str, object], *, dim: int) -> tuple[str, ...]:
    """比对 describe_collection 的结果与期望 schema，返回差异说明。

    Lite 与服务端都不支持给已有集合加字段（ADD_FIELD 要求字段先存在于 schema），
    所以「发现不一致」之后的动作永远是重建，而不是修补。这里只把不一致说清楚。
    """
    issues: list[str] = []
    expected = {f.name: f for f in build_fields(dim=dim)}
    # describe_collection 返回的是 dict[str, Any]，没有类型可依，只能自己收窄；
    # 结构不对就报错，静默当成「没有漂移」等于放弃这道检查
    raw = description.get("fields")
    if not isinstance(raw, list | tuple):
        raise TypeError(f"fields 应为字段字典的列表，实际类型 {type(raw).__name__}")
    actual = {
        str(item.get("name")): item for item in raw if isinstance(item, dict) and item.get("name")
    }

    missing = sorted(set(expected) - set(actual))
    extra = sorted(set(actual) - set(expected))
    if missing:
        issues.append(f"缺少字段：{', '.join(missing)}")
    if extra:
        issues.append(f"存在多余字段（可能来自旧 schema）：{', '.join(extra)}")

    for name, item in sorted(actual.items()):
        expected_field = expected.get(name)
        if expected_field is None:
            continue
        expected_dtype = DataType(expected_field.dtype)
        if item.get("type") is not None and _dtype_name(item["type"]) != expected_dtype.name:
            actual_dtype = _dtype_name(item["type"])
            issues.append(f"{name} 类型不符：期望 {expected_dtype.name}，实际 {actual_dtype}")
        if name == DENSE_FIELD and item.get("params", {}).get("dim") not in (None, dim):
            issues.append(f"{DENSE_FIELD} 维度不符：期望 {dim}，实际 {item['params']['dim']}")

    return tuple(issues)


def _dtype_name(value: object) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, int):
        try:
            return DataType(value).name
        except ValueError:
            return f"未知({value})"
    name = getattr(value, "name", None)
    return str(name) if name else f"未知({value!r})"


def required_write_fields() -> Sequence[str]:
    """写入时必须由调用方提供的列（除函数输出列以外的全部列）。

    sparse 是 BM25 函数输出，不由调用方提供，因此不在这里出现。
    其余列都在：schema 没给任何列设 default_value 或 nullable，实测缺列直接报
    `Insert missed an field ... without set nullable==true or set default_value`。
    宁可在这里列出全部，也不要让「哪个字段能省」变成调用方的猜测。

    text_sha256 与 acl_version 不给默认值有实质原因：前者用于判断正文是否变化，
    默认空串会把「没算过」与「算出来是空」混为一谈；后者用于幂等重写，默认 0 会让
    第一轮重写被当成「已经是最新」跳过。
    """
    return (
        CHUNK_PK_FIELD,
        "tenant_id",
        "kb_id",
        "document_id",
        "version_id",
        "ordinal",
        TEXT_FIELD,
        DENSE_FIELD,
        PRINCIPALS_FIELD,
        "is_active",
        "embedding_model",
        "text_sha256",
        "acl_version",
    )


__all__ = [
    "COLLECTION_DESCRIPTION",
    "DENSE_FIELD",
    "INDEX_PLANS",
    "PRINCIPALS_FIELD",
    "PRINCIPAL_MAX_CAPACITY",
    "SPARSE_FIELD",
    "TEXT_FIELD",
    "TEXT_MAX_LENGTH",
    "IndexPlan",
    "analyzer_params",
    "build_fields",
    "build_schema",
    "declared_field_names",
    "drift_issues",
    "index_plan_map",
    "normalize_principals",
    "required_write_fields",
]
