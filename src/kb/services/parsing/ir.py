"""解析层的中间表示（IR）：节点类型、容器与构造期校验。

这一层存在的理由是「换解析器不动下游」：PDF/DOCX/XLSX/Markdown 各自的结构差异在适配器里
被抹平，`services/chunking` 只认 `IRNode`，不认任何第三方库的对象。因此本文件**不 import
任何解析库**，只用标准库——它同时也是 IR 落库格式（canonical JSON）的唯一定义处。

三条容易被写错、所以写成断言的口径：

1. **页码从 1 开始**，`None` 表示「该格式没有页概念」。`Chunk.page_start/page_end` 没有注释
   说明口径，两套混用会让引用页码整体偏移 1 页，而且不报错。
2. **节点到 `ChunkKind` 的映射只在这里定义一次**（各节点的 `chunk_kind`）。P3 不得重推，
   否则同一种 IR 节点会在不同入口落成不同的块类型。
3. **`Heading` 不成块**（`chunk_kind is None`）。标题是分块层维护章节栈（`section_path` /
   `heading`）的依据，本身不进检索——否则搜「第一章」会命中一堆目录。

校验一律在 `__post_init__` 里做且**只校验不写回**（仓库口径：frozen dataclass 不用
`object.__setattr__` 绕过不可变性）。规范化交给适配器，IR 只负责拒绝非法形状。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import ClassVar

from ...db.models.enums import ChunkKind

__all__ = [
    "HEADING_LEVEL_MAX",
    "HEADING_LEVEL_MIN",
    "LIST_DEPTH_MAX",
    "LIST_DEPTH_MIN",
    "PARSER_ID_MAX_LENGTH",
    "PARSER_VERSION_MAX_LENGTH",
    "Code",
    "Heading",
    "IRNode",
    "ImagePlaceholder",
    "ListBlock",
    "NoTextReason",
    "NodeKind",
    "Paragraph",
    "ParseWarning",
    "ParseWarningCode",
    "ParsedDocument",
    "SourceFormat",
    "Table",
]

#: Markdown 的 ATX 标题只到 6 级，Word 的内置标题样式也是 1-9 级里常用 1-6
HEADING_LEVEL_MIN = 1
HEADING_LEVEL_MAX = 6
#: Word 的 numPr.ilvl 是 0-8，映射到「第几层」即 1-9
LIST_DEPTH_MIN = 1
LIST_DEPTH_MAX = 9
#: 与 `DocumentVersion.parser` 的 String(64) 对齐（content.py:218）
PARSER_ID_MAX_LENGTH = 64
#: 与 `DocumentVersion.parser_version` 的 String(32) 对齐（content.py:219）
PARSER_VERSION_MAX_LENGTH = 32


class SourceFormat(StrEnum):
    """P2 支持的输入格式。值是落库字符串，改名等于让历史 IR 读不回来。"""

    PDF = "pdf"
    MARKDOWN = "markdown"
    TEXT = "text"
    DOCX = "docx"
    XLSX = "xlsx"


class NodeKind(StrEnum):
    """节点判别式，写进 canonical JSON 的 `type` 字段。"""

    HEADING = "heading"
    PARAGRAPH = "paragraph"
    LIST = "list"
    TABLE = "table"
    CODE = "code"
    IMAGE = "image"


class NoTextReason(StrEnum):
    """一段内容为什么没有文本层。扫描件在 P2 只检测不 OCR，原因必须留下来。"""

    #: 整页/整对象没有可抽取文本（典型是扫描件、图片型 PDF）
    NO_TEXT_LAYER = "no_text_layer"
    #: 有对象但 P2 不支持抽取（DOCX 嵌入对象、XLSX 图表、SmartArt 等）
    UNSUPPORTED_OBJECT = "unsupported_object"


class ParseWarningCode(StrEnum):
    """可数的丢失面。告警不是日志：它随 IR 一起落库，后台要能回答「这篇少了什么」。"""

    FALLBACK_ENCODING = "fallback_encoding"
    SCANNED_PAGE = "scanned_page"
    TABLE_NOT_RECOVERED = "table_not_recovered"
    UNSUPPORTED_OBJECT = "unsupported_object"
    HEADING_INFERRED = "heading_inferred"
    FORMULA_VALUE_MISSING = "formula_value_missing"
    MERGED_CELL_FILLED = "merged_cell_filled"
    #: 空白块被跳过：节点数因此不等于源文件块数，不留痕就查不到差额去哪了
    EMPTY_BLOCK_SKIPPED = "empty_block_skipped"
    #: 超出 `LIST_DEPTH_MAX` 的嵌套被压平。层级信息有损，但内容一个字不少
    LIST_DEPTH_CLAMPED = "list_depth_clamped"
    #: 超出 `HEADING_LEVEL_MAX` 的标题被压平。Word 的内置标题样式到 9 级，IR 只到 6 级，
    #: 7-9 级的标题若不落痕就会与 6 级混在一起，分块层的章节栈因此无从区分
    HEADING_LEVEL_CLAMPED = "heading_level_clamped"
    #: PDF 里有字形映射不到 Unicode（Type0 + Identity-H 且无 ToUnicode 的子集字体）。
    #: 抽出来的是 `(cid:N)` 字面量，文本非空、不报错，所以只能靠占位符本身判。另一档失败
    #: 判不出来：错位映射给出的是不相干的汉字（实测 GB1 排序下 CID 4664/5445 → 「综啐」），
    #: 那种形态只能靠真实样本复核，见 `parsing/pdf.py` 的模块 docstring
    GLYPH_NOT_MAPPED = "glyph_not_mapped"
    #: 数据行的单元格数超过分隔行声明的列数，多出的单元格**没进 IR**。
    #: markdown-it 对这类单元格不生成 token（本机实测：两列表头的 `| 1 | 2 | 3 |`
    #: 里 `3` 在 token 流与 HTML 中都不存在），所以这是真丢字，只能留痕不能找回
    TABLE_CELL_DROPPED = "table_cell_dropped"


def _require_non_blank(value: str, what: str) -> str:
    """正文类字段的下限：全空白等于上游解析出错，宁可失败也不要产出空节点。"""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{what}不能为空（收到 {value!r}）")
    return value


def _require_range(value: int, low: int, high: int, what: str) -> int:
    """区间字段校验：标题层级与列表深度共用，报错口径也就只有一处。"""
    if isinstance(value, bool) or value < low or value > high:
        raise ValueError(f"{what}必须在 {low}-{high} 之间（收到 {value!r}）")
    return value


def _require_page(page: int | None, what: str) -> int | None:
    """页码口径：None（无页概念）或 ≥1 的整数。

    `bool` 是 `int` 的子类，不显式排除就会让 `page=True` 通过校验并落成 1 页。
    """
    if page is None:
        return None
    if isinstance(page, bool) or not isinstance(page, int) or page < 1:
        raise ValueError(f"{what}的页码必须是 None 或从 1 开始的整数（收到 {page!r}）")
    return page


def _require_optional_text(value: str | None, what: str) -> str | None:
    """可选文本字段：None 表示没有，空串是错误（「有但为空」无法与 None 区分）。"""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{what}必须是字符串或 None（收到 {value!r}）")
    if not value.strip():
        raise ValueError(f"{what}为空串，没有内容时应传 None")
    return value


def _require_tuple(value: object, what: str) -> None:
    """序列字段必须是元组：列表能被下游就地修改，等于把 IR 变成共享可变状态。"""
    if not isinstance(value, tuple):
        raise ValueError(f"{what}必须是元组以保证不可变（收到 {type(value).__name__}）")


@dataclass(frozen=True)
class Heading:
    """标题。`chunk_kind is None`：标题本身不成块，只用于分块层维护章节栈。"""

    text: str
    level: int = HEADING_LEVEL_MIN
    page: int | None = None

    node_kind: ClassVar[NodeKind] = NodeKind.HEADING
    chunk_kind: ClassVar[ChunkKind | None] = None

    def __post_init__(self) -> None:
        _require_non_blank(self.text, "标题文本")
        _require_range(self.level, HEADING_LEVEL_MIN, HEADING_LEVEL_MAX, "标题层级")
        _require_page(self.page, "标题")

    @property
    def char_count(self) -> int:
        return len(self.text)


@dataclass(frozen=True)
class Paragraph:
    """普通段落，检索的主体。"""

    text: str
    page: int | None = None

    node_kind: ClassVar[NodeKind] = NodeKind.PARAGRAPH
    chunk_kind: ClassVar[ChunkKind | None] = ChunkKind.TEXT

    def __post_init__(self) -> None:
        _require_non_blank(self.text, "段落正文")
        _require_page(self.page, "段落")

    @property
    def char_count(self) -> int:
        return len(self.text)


@dataclass(frozen=True)
class ListBlock:
    """一组同层级的列表项。跨层级会被拆成多个 `ListBlock`，用 `depth` 表达嵌套。"""

    items: tuple[str, ...]
    ordered: bool = False
    depth: int = LIST_DEPTH_MIN
    page: int | None = None

    node_kind: ClassVar[NodeKind] = NodeKind.LIST
    chunk_kind: ClassVar[ChunkKind | None] = ChunkKind.LIST

    def __post_init__(self) -> None:
        _require_tuple(self.items, "列表项")
        if not self.items:
            raise ValueError("列表块至少一项，空列表不应产出节点")
        for index, item in enumerate(self.items):
            if not isinstance(item, str) or not item.strip():
                raise ValueError(f"列表第 {index} 项是空白项，应由适配器过滤掉")
        _require_range(self.depth, LIST_DEPTH_MIN, LIST_DEPTH_MAX, "列表嵌套层级")
        _require_page(self.page, "列表块")

    @property
    def char_count(self) -> int:
        return sum(len(item) for item in self.items)


@dataclass(frozen=True)
class Table:
    """表格。单元格一律是字符串：类型（数字/日期）在适配器里就格式化掉。

    `merged_ranges` 记「哪些区域的值是被回填出来的」（如 XLSX 的合并单元格），
    使「真的重复」与「合并回填」在 IR 里可区分，排查表格质量问题时不至于怀疑解析器。
    """

    rows: tuple[tuple[str, ...], ...]
    header: tuple[str, ...] | None = None
    caption: str | None = None
    page_start: int | None = None
    page_end: int | None = None
    merged_ranges: tuple[str, ...] = ()

    node_kind: ClassVar[NodeKind] = NodeKind.TABLE
    chunk_kind: ClassVar[ChunkKind | None] = ChunkKind.TABLE

    def __post_init__(self) -> None:
        _require_tuple(self.rows, "表格行")
        if not self.rows:
            raise ValueError("表格至少一行，空表不应产出节点")
        for index, row in enumerate(self.rows):
            # 行漏成字符串（`(("a", "b"), "cd")`）时 `len` 与 `for cell in row` 都能跑，
            # 于是列宽「对得上」而每个单元格是单个字符。不拦住的话，第一处报错点在
            # `serialize._node_lines`（`cell.strip()` 撞到 int），那已经在索引链路上了。
            # 只逐行判、不逐格判 `isinstance(cell, str)`：满上限的 sheet 是 400 万格，
            # 而格子的类型由声明 `tuple[tuple[str, ...], ...]` 在 mypy 层就把住
            if not isinstance(row, tuple):
                raise ValueError(
                    f"表格第 {index} 行必须是元组（收到 {type(row).__name__}），"
                    "字符串会被当成一行单元格，每格一个字符"
                )
        widths = {len(row) for row in self.rows}
        if len(widths) != 1:
            raise ValueError(f"表格各行列数不一致：{sorted(widths)}")
        width = widths.pop()
        if self.header is not None:
            _require_tuple(self.header, "表头")
            if len(self.header) != width:
                raise ValueError(f"表头列数 {len(self.header)} 与数据行列数 {width} 不一致")
        _require_optional_text(self.caption, "表格标题")
        _require_tuple(self.merged_ranges, "合并区域")
        _require_page(self.page_start, "表格")
        _require_page(self.page_end, "表格")
        if (
            self.page_start is not None
            and self.page_end is not None
            and self.page_start > self.page_end
        ):
            raise ValueError(
                f"表格起始页 {self.page_start} 大于结束页 {self.page_end}，跨页表格页码写反了"
            )

    @property
    def char_count(self) -> int:
        """含表头的全部单元格字符数。

        **不能用它判空**：空白单元格也有字符数（`" "` 记 1），而
        `serialize.normalized_text` 会把它折叠掉。判「有没有正文」走
        `serialize.has_retrievable_text`，这里只作体积统计。
        """
        header = sum(len(cell) for cell in self.header) if self.header else 0
        return header + sum(len(cell) for row in self.rows for cell in row)


@dataclass(frozen=True)
class Code:
    """代码块。`language` 是围栏标签原值（小写），没写就是 None——不要猜。"""

    text: str
    language: str | None = None
    page: int | None = None

    node_kind: ClassVar[NodeKind] = NodeKind.CODE
    chunk_kind: ClassVar[ChunkKind | None] = ChunkKind.CODE

    def __post_init__(self) -> None:
        _require_non_blank(self.text, "代码块正文")
        _require_optional_text(self.language, "代码语言标签")
        _require_page(self.page, "代码块")

    @property
    def char_count(self) -> int:
        return len(self.text)


@dataclass(frozen=True)
class ImagePlaceholder:
    """「这里有一张图/一页扫描件，但 P2 不抽文本」的显式落点。

    没有它，扫描件会静默产出零节点、被当成解析失败，用户看不到「有 7 页没进检索」。
    `reason` 是枚举而非自由字符串，否则后台没法按原因聚合。
    """

    page: int | None
    reason: NoTextReason
    alt: str | None = None
    caption: str | None = None

    node_kind: ClassVar[NodeKind] = NodeKind.IMAGE
    chunk_kind: ClassVar[ChunkKind | None] = ChunkKind.IMAGE_CAPTION

    def __post_init__(self) -> None:
        _require_page(self.page, "图片占位")
        if not isinstance(self.reason, NoTextReason):
            raise ValueError(
                f"图片占位的原因必须是 NoTextReason 成员（收到 {self.reason!r}），"
                "未知原因会让「这篇检索不到」无从解释"
            )
        # alt 多是装饰性文本，不进正文摘要；caption 才是可检索的图注
        _require_optional_text(self.alt, "图片替代文本")
        _require_optional_text(self.caption, "图片标题")

    @property
    def char_count(self) -> int:
        return len(self.caption) if self.caption else 0


#: IR 节点的联合类型。适配器返回它，分块层消费它。
IRNode = Heading | Paragraph | ListBlock | Table | Code | ImagePlaceholder


@dataclass(frozen=True)
class ParseWarning:
    """一条结构化告警。`detail` 给人看，`code` 给程序聚合。"""

    code: ParseWarningCode
    detail: str = ""
    page: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.code, ParseWarningCode):
            raise ValueError(f"告警码必须是 ParseWarningCode 成员（收到 {self.code!r}）")
        _require_page(self.page, "告警")


def _node_pages(node: IRNode) -> tuple[int, ...]:
    """取出节点携带的全部页码，供 `page_count` 一致性校验。"""
    if isinstance(node, Table):
        return tuple(page for page in (node.page_start, node.page_end) if page is not None)
    page = getattr(node, "page", None)
    return () if page is None else (page,)


def _check_pages_within(nodes: tuple[IRNode, ...], page_count: int) -> None:
    """给定了总页数，任何越界页码都是 bug——这条专治「0 基 vs 1 基」的整类错误。"""
    for index, node in enumerate(nodes):
        for page in _node_pages(node):
            if page > page_count:
                raise ValueError(f"第 {index} 个节点的页码 {page} 超出总页数 {page_count}")


@dataclass(frozen=True)
class ParsedDocument:
    """一篇文档的解析结果，也是落进对象存储的那个 JSON 对象。

    `nodes` 的数组序就是文档序，不另设「页分隔」节点：页信息挂在节点上，
    跨页表格用 `page_start/page_end` 表达。这样分块层不必理解「页」这个概念。
    """

    source_format: SourceFormat
    parser: str
    parser_version: str
    nodes: tuple[IRNode, ...]
    title: str | None = None
    page_count: int | None = None
    warnings: tuple[ParseWarning, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.source_format, SourceFormat):
            raise ValueError(
                f"来源格式必须是 SourceFormat 成员（收到 {self.source_format!r}），"
                "自由字符串会让「按格式统计解析失败率」失效"
            )
        _require_non_blank(self.parser, "解析器标识")
        if len(self.parser) > PARSER_ID_MAX_LENGTH:
            raise ValueError(
                f"解析器标识超过 {PARSER_ID_MAX_LENGTH} 字符，写不进 DocumentVersion.parser"
            )
        _require_non_blank(self.parser_version, "解析器版本")
        if len(self.parser_version) > PARSER_VERSION_MAX_LENGTH:
            raise ValueError(
                f"解析器版本超过 {PARSER_VERSION_MAX_LENGTH} 字符，"
                "写不进 DocumentVersion.parser_version"
            )

        _require_tuple(self.nodes, "节点序列")
        if not self.nodes:
            raise ValueError("IR 没有任何节点：空文档必须由适配器抛 EmptyParseError，不能构造成功")
        _require_tuple(self.warnings, "告警序列")
        _require_optional_text(self.title, "文档标题")

        if self.page_count is not None:
            if isinstance(self.page_count, bool) or self.page_count < 1:
                raise ValueError(f"总页数必须是从 1 开始的整数（收到 {self.page_count!r}）")
            _check_pages_within(self.nodes, self.page_count)

    @property
    def char_count(self) -> int:
        return sum(node.char_count for node in self.nodes)

    @property
    def warning_codes(self) -> tuple[ParseWarningCode, ...]:
        """便于按原因聚合，不必每次在调用点写推导式。"""
        return tuple(warning.code for warning in self.warnings)

    def pages_without_text(self) -> tuple[int, ...]:
        """哪些页只有占位节点。后台要能回答「这篇有几页没进检索」。"""
        return tuple(
            node.page
            for node in self.nodes
            if isinstance(node, ImagePlaceholder) and node.page is not None
        )


def node_kinds_in(nodes: Sequence[IRNode]) -> tuple[NodeKind, ...]:
    """调试与断言用：把节点序列压成类型序列，便于「标题层级序列与源文件一致」这类比对。"""
    return tuple(node.node_kind for node in nodes)
