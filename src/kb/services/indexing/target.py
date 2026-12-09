"""写入目标：那些**不由数据本身携带**的身份坐标。

两个目标、两种落点：`ChunkWriteTarget` 是 `ChunkDraft` 装不下的 MySQL 身份列，
`VectorWriteTarget` 是索引那一侧的作业坐标（集合名 + 模型 + 维度）。放同一个文件是因为
守卫只有一份——`_require_positive_id` / `_require_model_name` 两侧共用，抄第二份迟早分叉，
而分叉的表现是「同一个坏值从两个入口报出两种码」。

`ChunkDraft` 刻意只带内容（文本、形状、页码、父子序号），它拿不到租户、文档与版本——
那是导入上下文而不是分块事实。所以这些值必须由调用方显式交进来，本模块负责在触库之前
把它们校验成「能落列」的形状。

为什么列宽在这里**复制**而不是从 `db/models/content.py` import：与 `chunking/draft.py:9-13`
同一个取舍——本层要把「列宽」当事实说清楚，而 import ORM 常量会让校验与模型脱钩的风险
变成隐性的。复制的代价是得有人比对，因此有
`tests/test_indexing_chunks.py::test_the_column_widths_match_the_orm`。

`is_active` 与 `embedding_model` 都**没有默认值**，这是两条有意收紧的口子：

- `is_active` 默认 True 会让重切出来的块抢在版本就绪前进入检索
  （`vectorstore/filters.py` 与 `Chunk.is_active` 同源），而调用方从没说过要这样。
- `embedding_model` 默认某个具体模型名，等于替调用方决定「这些行的向量属于哪个语义空间」。
  本轮不调 embedding，但 `Chunk.embedding_model` 是 NOT NULL 且无默认（`content.py:273`），
  名字必须写进去——换模型后靠它区分可复用与需重算。
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["EMBEDDING_MODEL_MAX_LENGTH", "ChunkWriteTarget", "VectorWriteTarget"]

#: 对齐 `db/models/content.py:273` 的 `String(128)`
EMBEDDING_MODEL_MAX_LENGTH = 128


def _require_positive_id(name: str, value: object) -> int:
    """id 只可能是已 flush 出来的正整数。

    `bool` 是 `int` 的子类：不收掉就会让 `tenant_id=True` 安静落成租户 1。
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} 必须是正整数（收到 {value!r}）")
    if value <= 0:
        raise ValueError(f"{name} 必须是正整数（收到 {value!r}）")
    return value


def _require_bool(name: str, value: object) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} 必须是 bool（收到 {value!r}）")
    return value


def _require_collection(value: object) -> str:
    """集合名 strip 后非空。

    空白名不会在建集合时报错——Milvus 会照建一个名字是空串的集合，此后每次读写都命中它，
    而没有任何日志看得出配错了。与 `embedding_model` 同一类「静默落成一个无人读的取值」。
    """
    if not isinstance(value, str):
        raise ValueError(f"collection 必须是字符串（收到 {type(value).__name__}）")
    text = value.strip()
    if not text:
        raise ValueError("collection 不能为空白")
    return text


def _require_dimension(value: object) -> int:
    """维度是正整数。`bool` 是 `int` 的子类，`dim=True` 会建成一个 1 维集合。

    1 维集合建得出来、写得进去、检索也不报错——它只是完全没有区分度。这类「形状合法
    但语义为空」的输入必须在构造期拒，不能等召回质量下降才发现。
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"embedding_dim 必须是正整数（收到 {value!r}）")
    if value <= 0:
        raise ValueError(f"embedding_dim 必须是正整数（收到 {value!r}）")
    return value


def _require_model_name(name: str, value: object) -> str:
    """模型名要 strip 后非空且不过列宽。

    空白名合法地能落进 `String(128)`，之后每一行的 `embedding_model` 都是「一个空格」——
    排查「换模型后检索莫名变差」时这一列就废了（见 `content.py` 模块 docstring 第 2 条）。
    """
    if not isinstance(value, str):
        raise ValueError(f"{name} 必须是字符串（收到 {type(value).__name__}）")
    text = value.strip()
    if not text:
        raise ValueError(f"{name} 不能为空白")
    if len(text) > EMBEDDING_MODEL_MAX_LENGTH:
        raise ValueError(
            f"{name} 超过列宽 {EMBEDDING_MODEL_MAX_LENGTH} 字符（收到 {len(text)} 字符）"
        )
    return text


@dataclass(frozen=True, slots=True)
class ChunkWriteTarget:
    """一批分块要落进的那一行 `chunk` 的身份坐标。"""

    tenant_id: int
    document_id: int
    version_id: int
    embedding_model: str
    is_active: bool

    def __post_init__(self) -> None:
        """先全部校验、再一次性写回。

        分两步而不是一边校验一边 `object.__setattr__`：任一字段不合格都要让整批构造失败，
        留下一个「前三个字段已被改写、后两个还是原值」的中间态毫无意义（frozen 实例本不该
        有任何可观察的半构造状态）。
        """
        tenant = _require_positive_id("tenant_id", self.tenant_id)
        document = _require_positive_id("document_id", self.document_id)
        version = _require_positive_id("version_id", self.version_id)
        model = _require_model_name("embedding_model", self.embedding_model)
        active = _require_bool("is_active", self.is_active)
        object.__setattr__(self, "tenant_id", tenant)
        object.__setattr__(self, "document_id", document)
        object.__setattr__(self, "version_id", version)
        object.__setattr__(self, "embedding_model", model)
        object.__setattr__(self, "is_active", active)


@dataclass(frozen=True, slots=True)
class VectorWriteTarget:
    """一次向量作业要写进**索引**的那些坐标。

    没有 `kb_id`：那是库内事实（`chunk` 表根本没有这一列，见 `db/models/content.py`），
    只能从 `document` 行读。让它出现在这里就等于允许调用方声明一个与库里不一致的库归属，
    而索引行的 `kb_id` 是检索过滤条件之一——写错的行不会报错，只会永远召不回。

    模型名的宽度取 `EMBEDDING_MODEL_MAX_LENGTH`（MySQL 列宽），而索引那一侧按
    `vectorstore/schema.py:MODEL_NAME_MAX_LENGTH` 拒。两个数今天都是 128，但**它们是两处声明**，
    所以有一条用例钉住「两个常量必须相等」（`tests/test_indexing_vectorize.py`）：不相等时
    这里放行、`prepared_row` 在第 3 批拒，半版已经烧完了 embedding。
    """

    tenant_id: int
    document_id: int
    version_id: int
    collection: str
    embedding_model: str
    embedding_dim: int

    def __post_init__(self) -> None:
        """与 `ChunkWriteTarget` 同一口径：先全校验、再一次性写回，不留半构造实例。"""
        tenant = _require_positive_id("tenant_id", self.tenant_id)
        document = _require_positive_id("document_id", self.document_id)
        version = _require_positive_id("version_id", self.version_id)
        collection = _require_collection(self.collection)
        model = _require_model_name("embedding_model", self.embedding_model)
        dimension = _require_dimension(self.embedding_dim)
        object.__setattr__(self, "tenant_id", tenant)
        object.__setattr__(self, "document_id", document)
        object.__setattr__(self, "version_id", version)
        object.__setattr__(self, "collection", collection)
        object.__setattr__(self, "embedding_model", model)
        object.__setattr__(self, "embedding_dim", dimension)
