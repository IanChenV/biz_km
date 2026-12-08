"""分块预算的值对象，以及「改了就得全库重切」的判定口径。

与 `parsing/limits.py` 同族：预算只有一处定义，分块层运行时不 import `Settings`
（`from_settings` 里 `Settings` 仅在类型检查期出现）。理由与解析层不同——解析层是为了
可测，这里还多一层：分块要能从 `serialize.from_json_bytes` 的返回值直接重放，那个调用点
常常没有配置对象可拿。

字段分成两拨，这条分界是本模块唯一需要小心的地方：

- **重切拨**（`max_tokens` / `min_tokens` / `table_max_rows` / `embed_heading_prefix`）：
  改了块的切分点就改，历史块的 `text_sha256` 与新切法对不上，重切后差异自然把需要重嵌的
  行筛出来。`digest()` 只覆盖这一拨，加上两个版本号。
- **显示拨**（`path_separator` / `max_text_bytes`）：前者只重写 `section_path` 一列，
  后者只决定要不要挂一条 note，都不动进 embedding 的文本。**不进 digest**——漏了这条，
  调一次面包屑样式就会被算成「全库重切 + 重嵌」，一笔看得见但没人负责的账单。

`max_text_bytes` 是代码常量而不是 env 项：它来自 Milvus `text` 列的宽度事实
（`vectorstore/schema.py`），改它应该与改 schema 同一笔提交，而不是运维手抖。

两个字节数放在一起是有意的，因为它们**最容易被互相顶替**（`MILVUS_TEXT_SAFE_BYTES` 是舒适区、
`CHUNK_TEXT_MAX_STORE_BYTES` 是列容量红线）。`__post_init__` 因此有一条跨两者的不变式：舒适区
不得高于红线——否则会出现「没挂 note 却插不进去」的块，而 note 是分块层唯一的留痕通道。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, fields
from typing import TYPE_CHECKING

from . import tokens as _tokens

if TYPE_CHECKING:
    from ...core.config import Settings

__all__ = [
    "CHUNK_RULES_REVISION",
    "CHUNK_TEXT_MAX_STORE_BYTES",
    "MILVUS_TEXT_SAFE_BYTES",
    "ChunkConfig",
]

#: 切块算法的修订号。改了切分/渲染/合并规则却忘了抬号，digest 会骗下游说「不用重切」。
#: r2（2026-12-08）两处静默错：表格首组的 caption 从未计入 token 预算（带 caption 的表能超预算
#: 一个 caption），以及超长标题在「`heading` 列 / 正文前缀 / 前缀预算」三处口径分叉
#: （列截到 512、前缀不截、预算按截断值算），后者顺带加了「前缀吃掉大半预算就不加」的退化档。
CHUNK_RULES_REVISION = 2

#: 单块正文的 UTF-8 字节硬闸。
#: Milvus `text` 声明为 VARCHAR(16384)，而 `vectorstore/schema.py:41` 的注释对「16384 是字节
#: 还是字符」自相矛盾（同一文件里既按字节算宽度又按字符描述）。12_288 = 16384 * 3/4，
#: 按字节看留了非 ASCII 的余量，按字符看更是远低于上限，两种解释下都安全。
MILVUS_TEXT_SAFE_BYTES = 12_288

#: `Chunk.text` 是 MySQL `TEXT`，容量 65535 **字节**（不是字符）。与上面那个数是**两件事**：
#: `MILVUS_TEXT_SAFE_BYTES` 是索引侧的舒适区（超了 BM25 质量变差；**能否真写进去本机未证**——
#: 单位歧义没实测，所以 P3-2 不能把「超了照样入索引」当事实）；这一条是红线，因为列宽是我们
#: 自己声明的：越过去 MySQL strict 下 INSERT 必然报 1406 Data too long。
#: 原子单元可以远超它——一个 120KB 的代码块、一格粘了长文本的 xlsx 都是普通用户内容
#: （实测 `Code(text="x = 1\n" * 20000)` → 120000 字节），而 `parse_max_bytes` 默认 50MB，
#: 分块层拦不住这种形状。由 ORM 列型的渲染结果钉住，
#: 见 `tests/test_chunking_draft.py::test_the_store_byte_bound_matches_the_orm_column`。
#: 定义在本模块而不是 `draft.py`（那里放着另外两个列宽常量）是为了破环：`ChunkConfig` 要按
#: 它校验 `max_text_bytes`，而 `draft.py` 已经 import 本模块，反向 import 就是循环。
CHUNK_TEXT_MAX_STORE_BYTES = 65_535


#: 重切拨字段：**必须**与 `digest()` 覆盖的字段一致。新增字段时二选一登记，否则
#: `__post_init__` 拒构造——只写注释的话，「加了字段没进 digest」就是一次静默的口径漂移：
#: 新切法产出的 `text_sha256` 与历史块不同，而下游按 digest 判定「不用重切」，
#: 于是同一份 IR 在库里留下两套切块口径，且没有任何地方报错。
_RECUT_FIELDS: tuple[str, ...] = (
    "max_tokens",
    "min_tokens",
    "table_max_rows",
    "embed_heading_prefix",
)
#: 显示拨字段：只改某一列或只影响是否挂 note，不进 digest（见模块 docstring）
_DISPLAY_FIELDS: tuple[str, ...] = ("max_text_bytes", "path_separator")


def _require_positive_int(name: str, value: object) -> int:
    """正整数校验。`True` 是 `int` 的子类实例，不收掉就会让 `max_tokens=True` 落成 1 的预算。"""
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"ChunkConfig.{name} 必须是正整数（收到 {value!r}）")
    return value


@dataclass(frozen=True)
class ChunkConfig:
    """一次切分的全部可调量。默认值与 `Settings` 的 `chunk_*` 字段保持一致。"""

    #: 单块正文的估算 token 上限。512 对齐 embedding 单请求的常见窗口，也给前缀留出余量
    max_tokens: int = 512
    #: 短于此值的块尝试与前一块合并。低于约 80 token 的块在 BM25 里几乎没有区分度
    min_tokens: int = 80
    #: 表格一组最多几行数据行。按行而非按 token 是因为「表头重复」的稀释只能按行算
    table_max_rows: int = 60
    #: UTF-8 字节硬闸，见 `MILVUS_TEXT_SAFE_BYTES`；不得高于 `CHUNK_TEXT_MAX_STORE_BYTES`
    max_text_bytes: int = MILVUS_TEXT_SAFE_BYTES
    #: 是否在块首拼叶子标题。关掉它只影响文本内容本身（前缀进 `text_sha256`）
    embed_heading_prefix: bool = True
    #: 面包屑分隔符，只写进 `section_path` 列，不进 `text`
    path_separator: str = " > "

    def __post_init__(self) -> None:
        _check_field_registration(self)

        for name in ("max_tokens", "min_tokens", "table_max_rows", "max_text_bytes"):
            _require_positive_int(name, getattr(self, name))

        prefix = self.embed_heading_prefix
        if not isinstance(prefix, bool):
            raise ValueError(f"ChunkConfig.embed_heading_prefix 必须是布尔值（收到 {prefix!r}）")

        # 空白分隔符会把两节粘成一行，而那一列是引用展示给用户的
        separator = self.path_separator
        if not isinstance(separator, str) or not separator.strip():
            raise ValueError(f"ChunkConfig.path_separator 必须是非空白字符串（收到 {separator!r}）")

        if self.min_tokens > self.max_tokens:
            raise ValueError(
                "ChunkConfig.min_tokens 不能大于 max_tokens"
                f"（收到 min={self.min_tokens}, max={self.max_tokens}）"
            )

        # 舒适区必须不高于列容量红线，否则留痕会失效：`engine._over_cap_notes` 只在
        # `text_bytes > max_text_bytes` 时才发 note，而「插不进去」是按 65535 判的。把闸提到
        # 红线之上，就会出现一块 `is_storable is False` 而 `notes` 为空、`not_storable` 为 1 的
        # 计划——唯一的运维线索（note）静默了，只剩一个没人看的计数字段。
        # 反过来（舒适区低于红线）是安全的：不可入库的块必然也超舒适区，必然带 note。
        if self.max_text_bytes > CHUNK_TEXT_MAX_STORE_BYTES:
            raise ValueError(
                "ChunkConfig.max_text_bytes 不能高于 Chunk.text 的列容量 "
                f"{CHUNK_TEXT_MAX_STORE_BYTES} 字节（收到 {self.max_text_bytes}）："
                "超红线的块会既挂不上 note 又插不进 MySQL"
            )

    @classmethod
    def from_settings(cls, settings: Settings) -> ChunkConfig:
        """把配置搬进值对象。字段名对不上时直接报错，不静默回落到默认值。

        只搬运 `chunk_*` 四项：`max_text_bytes` 与 `path_separator` 不是部署决策。
        """
        return cls(
            max_tokens=settings.chunk_max_tokens,
            min_tokens=settings.chunk_min_tokens,
            table_max_rows=settings.chunk_table_max_rows,
            embed_heading_prefix=settings.chunk_embed_heading_prefix,
        )

    def digest(self) -> str:
        """重切闸：只覆盖 `_RECUT_FIELDS` 里的字段。

        字段用 `k=v` 行拼成固定顺序的字符串再取 sha256，而不是 `json.dumps` 一个 dict——
        dict 的键序在跨进程时受实现细节影响，这里不赌。行序即 `_RECUT_FIELDS` 的声明序。
        """
        lines = (
            f"rules={CHUNK_RULES_REVISION}",
            f"estimator={_tokens.ESTIMATOR_VERSION}",
            *(f"{name}={_digest_value(getattr(self, name))}" for name in _RECUT_FIELDS),
        )
        return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def _check_field_registration(config: ChunkConfig) -> None:
    """每个字段都得在两个登记元组里出现且只出现一次。

    这不是防御性冗余：`digest()` 的覆盖面由元组决定，而元组由人手工维护。漏登记一个字段，
    行为就变成「改它不改变 digest」，而这正是本模块 docstring 说要避免的那类静默漂移。
    """
    declared = {member.name for member in fields(config)}
    registered = set(_RECUT_FIELDS) | set(_DISPLAY_FIELDS)
    if len(_RECUT_FIELDS) + len(_DISPLAY_FIELDS) != len(registered):
        raise ValueError("重切/显示登记表里同一个字段出现了两次")

    unclassified = sorted(declared - registered)
    if unclassified:
        raise ValueError(
            "ChunkConfig 有新字段未登记口径："
            f"{'、'.join(unclassified)}；请按「改了它是否改变块的切分点」归入 "
            "_RECUT_FIELDS（进 digest）或 _DISPLAY_FIELDS（不进）"
        )
    stale = sorted(registered - declared)
    if stale:
        raise ValueError(f"口径登记表里列着已不存在的字段：{'、'.join(stale)}")


def _digest_value(value: object) -> str:
    """布尔按 1/0 编码。`str(True)` 是 `"True"`，与历史 digest 不同，所以在这里显式收窄。"""
    return str(int(value)) if isinstance(value, bool) else str(value)
