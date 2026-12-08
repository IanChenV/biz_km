"""分块草案：`ChunkDraft` / `ChunkPlan` / `ChunkNote`。

这一层是「IR 之后、ORM 之前」的唯一形态。三条设计约束：

1. **派生量做 property，不做字段**。`char_count` / `token_count` / `text_bytes` /
   `text_sha256` 全是 `text` 的纯函数；做成字段就等于开了一个「短块合并改写了 text，
   却忘了重算摘要」的 bug 面——那三列会带着旧值进 MySQL，而旧 `text_sha256` 意味着
   旧向量被当成仍然有效。
2. **列宽在这里拦**。`heading` / `section_path` 的长度上限来自 `db/models/content.py` 的
   `String(512)` 与 `String(1024)`，但本模块**不把 ORM 类型带进签名**——照数值复制常量，
   否则「列宽」这个事实就有了两份定义。复制常量就得有人比对，
   这条由 `tests/test_chunking_draft.py::test_the_column_widths_match_the_orm` 钉住。
   MySQL strict 下越界是插入 500，不是告警，而且炸在入库那一步——离原因已经很远了。
   第三个列宽事实（`Chunk.text` 的 65535 字节容量）刻意**不在本模块定义**，而在 `config.py`
   与 `MILVUS_TEXT_SAFE_BYTES` 并列：`ChunkConfig` 要按它校验舒适区，而本模块已经 import
   `config`，反向 import 就是循环；两个字节数摆在一起也是为了别被互相顶替。
   （注意：`ChunkKind` 那条 import 实际上仍把 SQLAlchemy 拉进了 import 图，
   见 `__init__.py` 的分层说明，不要反过来用本段话否认它。）
3. **只留痕，不裁决**。`ChunkNote` 记录「这一块超了字节闸」这类事实，拒不拒、截不截由编排层
   决定。分块层拿不到租户、版本和用户意图，它做裁决只会把策略硬编码进纯函数。

`ChunkKind` 从 `db.models.enums` 直接取（与 `parsing/ir.py:27` 同源），映射也只在 `ir.py` 的
`node.chunk_kind` 里定义一次——本层不接受裸字符串 kind，就是为了不让「P3 自己推一遍映射」
这种写法有落脚点。

`ordinal` 从 0 开始且稠密是这一层的承诺（`uq_chunk_version_ordinal` 只保证不重复）；
`parent_ordinal` 严格小于自身 ordinal，父先于子，于是编排层可以按 ordinal 顺序两遍插入，
第一遍拿 id、第二遍回填 `parent_id`，且构造上不可能成环。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from enum import StrEnum

from ...db.models.enums import ChunkKind
from .config import CHUNK_RULES_REVISION, CHUNK_TEXT_MAX_STORE_BYTES
from .tokens import estimate_token_count

__all__ = [
    "HEADING_MAX_CHARS",
    "SECTION_PATH_MAX_CHARS",
    "ChunkDraft",
    "ChunkNote",
    "ChunkNoteCode",
    "ChunkPlan",
]

#: 对齐 `db/models/content.py:267` 的 `String(512)`
HEADING_MAX_CHARS = 512
#: 对齐 `db/models/content.py:266` 的 `String(OBJECT_KEY_MAX_LENGTH)`
SECTION_PATH_MAX_CHARS = 1024

#: `ChunkPlan.fingerprint()` 的编码版本：改字段集合或编码方式必须抬号
_FINGERPRINT_FORMAT = 1


class ChunkNoteCode(StrEnum):
    """分块层能承认「我没有正确处理」的全部两种方式。

    刻意只有两条：新增一个码就意味着编排层要新增一种处置，否则 note 只是日志噪声。
    """

    #: 有可检索正文却切不出任何块（或整篇只有无 caption 的图片占位节点）
    NO_RETRIEVABLE_CHUNKS = "no_retrievable_chunks"
    #: 单个原子单元（超长代码块、单行表格）超过 `ChunkConfig.max_text_bytes`
    OVER_MILVUS_TEXT_CAP = "over_milvus_text_cap"


def _require_str(name: str, value: object) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} 必须是字符串（收到 {type(value).__name__}）")
    return value


def _require_int(name: str, value: object, *, minimum: int) -> int:
    # `True` 是 int 的子类：不收掉就会让 `ordinal=True` 落成 1
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} 必须是 >= {minimum} 的整数（收到 {value!r}）")
    if value < minimum:
        raise ValueError(f"{name} 必须是 >= {minimum} 的整数（收到 {value!r}）")
    return value


def _require_optional_column(name: str, value: object, *, limit: int) -> str | None:
    """可空的定长列：None 合法，空串与超长都拒。

    空串必须拒——「没有标题」只该有 None 一种写法，否则上游要同时处理两种判空口径。
    """
    if value is None:
        return None
    text = _require_str(name, value)
    if not text.strip():
        raise ValueError(f"{name} 为空时应传 None（收到 {text!r}）")
    # 按字符计：MySQL 的 VARCHAR(n) 是 n 个字符，按字节会把一整列中文标题误杀
    if len(text) > limit:
        raise ValueError(f"{name} 超过列宽 {limit} 字符（收到 {len(text)} 字符）")
    return text


def _require_positive_page(name: str, value: object) -> int | None:
    if value is None:
        return None
    page = _require_int(name, value, minimum=1)  # 页码从 1 开始，与 `ir.py` 同口径
    return page


@dataclass(frozen=True, slots=True)
class ChunkDraft:
    """一块候选正文，以及它落进 `Chunk` 时要带的那些列值。"""

    #: 版本内序号：从 0、稠密，由 `ChunkPlan` 统一校验
    ordinal: int
    #: 只从 `ir.py` 的 `node.chunk_kind` 来，不接受裸字符串
    kind: ChunkKind
    #: 最终进 `Chunk.text` 的正文（含标题前缀），非空白
    text: str
    node_indices: tuple[int, ...]
    section_path: str | None = None
    heading: str | None = None
    page_start: int | None = None
    page_end: int | None = None
    #: 指向同一序列里的序号（不是 id）：父行先落库才有 id，翻译由编排层做
    parent_ordinal: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.kind, ChunkKind):
            raise ValueError(f"kind 必须是 ChunkKind 成员（收到 {self.kind!r}）")
        text = _require_str("text", self.text)
        if not text.strip():
            raise ValueError("text 不能是空白：空白块进检索层是纯噪声，且与正常块长得一样")
        ordinal = _require_int("ordinal", self.ordinal, minimum=0)
        _validate_node_indices(self.node_indices)

        parent = self.parent_ordinal
        if parent is not None:
            _require_int("parent_ordinal", parent, minimum=0)
            if parent >= ordinal:
                raise ValueError(
                    f"parent_ordinal 必须小于 ordinal（收到 parent={parent}, ordinal={ordinal}）"
                )

        start = _require_positive_page("page_start", self.page_start)
        end = _require_positive_page("page_end", self.page_end)
        if (start is None) != (end is None):
            raise ValueError(
                f"页码必须成对出现或成对缺省（收到 page_start={start}, page_end={end}）"
            )
        if start is not None and end is not None and start > end:
            raise ValueError(f"page_start 不能大于 page_end（收到 {start} > {end}）")

        _require_optional_column("heading", self.heading, limit=HEADING_MAX_CHARS)
        _require_optional_column("section_path", self.section_path, limit=SECTION_PATH_MAX_CHARS)

    @property
    def char_count(self) -> int:
        """落 `Chunk.char_count`。按字符而非字节，与后台展示口径一致。"""
        return len(self.text)

    @property
    def token_count(self) -> int:
        """落 `Chunk.token_count`：估算值（`ESTIMATOR_V1`），不是计费口径。留 0 会让下游
        要么当真实值用、要么各自再估一套，所以存下来而不是省下来。"""
        return estimate_token_count(self.text)

    @property
    def text_bytes(self) -> int:
        """UTF-8 字节数，与 `ChunkConfig.max_text_bytes` 同单位。"""
        return len(self.text.encode("utf-8"))

    @property
    def is_storable(self) -> bool:
        """这一块能否**原样**写进 `Chunk.text`（MySQL `TEXT`，`CHUNK_TEXT_MAX_STORE_BYTES`）。

        不看 `ChunkConfig.max_text_bytes`：那个数是索引侧的舒适区（超了会怎样本机没实测），
        这一条是红线，越过去 MySQL INSERT 就是 1406。两者唯一的联系是 `ChunkConfig` 拒绝把
        舒适区配到红线之上，于是 `is_storable is False` 的块必然也超舒适区、必然带 note。
        分块层照旧不裁决（契约 3），它只负责在编排层问之前把答案算对——编排层拿到
        `over_milvus_text_cap` 时如果还要自己记 65535 这个数，就会有第二份口径，
        而第二份口径迟早与列型脱钩。
        """
        return self.text_bytes <= CHUNK_TEXT_MAX_STORE_BYTES

    @property
    def text_sha256(self) -> str:
        """行身份：`text` 的确切字节摘要（含标题前缀），不做规范化。

        规范化是 `content_sha256` 的职责，它管「正文有没有变」；这一列管「这一行的向量
        还对不对」，必须逐字节。
        """
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()


def _validate_node_indices(indices: object) -> None:
    """贡献本块的 IR 节点下标：非空 tuple、严格递增。

    空 tuple 说明凭空造了一块（合并逻辑漏了拼接），乱序说明章节栈跳了，
    重复说明同一节点被两个块认领。这三条都是我们的 bug，不是文档的问题。
    """
    if not isinstance(indices, tuple):
        raise ValueError(f"node_indices 必须是 tuple（收到 {type(indices).__name__}）")
    if not indices:
        raise ValueError("node_indices 不能为空：每块至少要由一个 IR 节点贡献")
    previous = -1
    for item in indices:
        current = _require_int("node_indices", item, minimum=0)
        if current <= previous:
            raise ValueError(f"node_indices 必须严格递增（{current} 排在 {previous} 之后）")
        previous = current


@dataclass(frozen=True, slots=True)
class ChunkNote:
    """分块过程中「发生了但没产出块」的事实。只留痕，处置权在编排层。"""

    code: ChunkNoteCode
    #: 面向运维的一句话：必须带数字（第几块、多少字节），否则等于没写
    detail: str
    #: 关联的草案序号；文档级的 note（如整篇无可检索内容）为 None
    ordinal: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.code, ChunkNoteCode):
            raise ValueError(f"code 必须是 ChunkNoteCode 成员（收到 {self.code!r}）")
        detail = _require_str("detail", self.detail)
        if not detail.strip():
            raise ValueError("detail 不能为空：note 是要给人读的，空串不如不发")
        # 不做 strip 归一：frozen 实例在 __post_init__ 里改不了字段，而「留痕」不需要排版统一
        if self.ordinal is not None:
            _require_int("ordinal", self.ordinal, minimum=0)


@dataclass(frozen=True, slots=True)
class ChunkPlan:
    """一次切分的完整产物。"""

    drafts: tuple[ChunkDraft, ...] = ()
    #: 字段默认值用 `field(default_factory=tuple)`：frozen 实例要可哈希，元组是 immutable 的
    notes: tuple[ChunkNote, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not isinstance(self.drafts, tuple):
            raise ValueError(f"drafts 必须是 tuple（收到 {type(self.drafts).__name__}）")
        if not isinstance(self.notes, tuple):
            raise ValueError(f"notes 必须是 tuple（收到 {type(self.notes).__name__}）")
        for position, draft in enumerate(self.drafts):
            if not isinstance(draft, ChunkDraft):
                raise ValueError(f"drafts[{position}] 不是 ChunkDraft")
            # 稠密且从 0：`ordinal` 是版本内的位置，缺号会让「相邻块拼接」漏一整段
            if draft.ordinal != position:
                raise ValueError(
                    f"drafts 的 ordinal 必须从 0 稠密递增（第 {position} 项是 {draft.ordinal}）"
                )
        for note in self.notes:
            if not isinstance(note, ChunkNote):
                raise ValueError("notes 里混进了非 ChunkNote 的对象")
            if note.ordinal is not None and note.ordinal >= len(self.drafts):
                raise ValueError(
                    f"note 指向不存在的块（ordinal={note.ordinal}, 共 {len(self.drafts)} 块）"
                )

    def summary(self) -> dict[str, object]:
        """给编排层写进 `ingest_job.payload` 与日志的形状描述。

        每次都新建 dict：它是可变的，返回内部状态就等于把 frozen 的承诺漏出去。
        """
        by_kind: dict[str, int] = {}
        not_storable = 0
        for draft in self.drafts:
            by_kind[draft.kind.value] = by_kind.get(draft.kind.value, 0) + 1
            if not draft.is_storable:
                not_storable += 1
        return {
            "drafts": len(self.drafts),
            "notes": len(self.notes),
            # 与 `notes` 分列：超索引舒适区的处置还没实测（Milvus 那一侧的单位歧义），
            # 超列宽则是已知必然失败——照原样插就是 1406。混成一个数，编排层就没法区分
            # 「取舍待定」与「必须先拆或判失败」。
            "not_storable": not_storable,
            "by_kind": by_kind,
            "fingerprint": self.fingerprint(),
        }

    def fingerprint(self) -> str:
        """整个计划的指纹，用来钉「同 IR + 同配置必须逐字节相同」。

        三条口径：

        - 正文只取 `text_sha256`，不放原文：指纹不该把整篇正文再复制一份进日志。
        - 每个字段带长度前缀，所以正文里出现分隔符也伪造不出另一份相同指纹。
        - 掺进 `CHUNK_RULES_REVISION`：抬修订号时这条金标准必须炸一次——哪怕输出真的
          没变，也要有人重新看一眼再改测试常量，而不是让「改了算法」悄悄通过。
        """
        parts = [_encode("chunk-plan", str(_FINGERPRINT_FORMAT), str(CHUNK_RULES_REVISION))]
        parts.extend(_encode_draft(draft) for draft in self.drafts)
        parts.extend(
            _encode("note", note.code.value, _opt(note.ordinal), note.detail) for note in self.notes
        )
        return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


def _encode(*parts: str) -> str:
    """长度前缀编码：`"3:abc"`。变长内容里出现任何分隔符都不会与另一份计划撞车。"""
    return "".join(f"{len(part)}:{part}" for part in parts)


def _opt(value: int | None) -> str:
    return "" if value is None else str(value)


def _encode_draft(draft: ChunkDraft) -> str:
    return _encode(
        "draft",
        str(draft.ordinal),
        draft.kind.value,
        draft.text_sha256,
        _opt(draft.page_start),
        _opt(draft.page_end),
        _opt(draft.parent_ordinal),
        ",".join(str(index) for index in draft.node_indices),
        draft.section_path or "",
        draft.heading or "",
    )
