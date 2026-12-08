"""IR 节点与容器的构造期校验。

这里不出现任何解析库：IR 是解析层的**产物形状**，也是分块层的**唯一输入形状**。
它必须能在没有 PDF/DOCX/XLSX 文件的情况下被完整测试，否则契约就被绑死在第三方库上。

刻意分成三类断言：

1. 越界即报错（页码、标题层级、表宽）——宁可解析失败，不要产出「看着对但页码偏移 1 页」
   这种只在引用展示时暴露的 IR；
2. 与 `DocumentVersion` / `Chunk` 的列宽口径对齐（parser ≤64、parser_version ≤32）；
3. 节点到 `ChunkKind` 的映射只在这里定义一次，P3 不得各自重推。
"""

from __future__ import annotations

import dataclasses

import pytest

from kb.db.models.enums import ChunkKind
from kb.services.parsing.ir import (
    HEADING_LEVEL_MAX,
    HEADING_LEVEL_MIN,
    PARSER_ID_MAX_LENGTH,
    PARSER_VERSION_MAX_LENGTH,
    Code,
    Heading,
    ImagePlaceholder,
    IRNode,
    ListBlock,
    NodeKind,
    NoTextReason,
    Paragraph,
    ParsedDocument,
    ParseWarning,
    ParseWarningCode,
    SourceFormat,
    Table,
    node_kinds_in,
)


def _doc(
    *nodes: IRNode,
    parser: str = "test_parser",
    parser_version: str = "1",
    **kwargs: object,
) -> ParsedDocument:
    """构造一个最小合法文档。只覆盖测试关心的字段，避免每条断言重复十个参数。"""
    return ParsedDocument(
        source_format=SourceFormat.TEXT,
        parser=parser,
        parser_version=parser_version,
        nodes=nodes,
        **kwargs,
    )


def test_heading_level_must_be_within_bounds() -> None:
    for level in (HEADING_LEVEL_MIN, HEADING_LEVEL_MAX):
        assert Heading(text="第一章", level=level).level == level

    for level in (0, -1, HEADING_LEVEL_MAX + 1):
        with pytest.raises(ValueError, match="标题层级"):
            Heading(text="越界", level=level)


def test_text_bearing_nodes_reject_blank_content() -> None:
    """空白正文不是「这一段没内容」，而是上游解析已经出错了。"""
    with pytest.raises(ValueError, match="不能为空"):
        Paragraph(text="   \n ")
    with pytest.raises(ValueError, match="不能为空"):
        Heading(text="")
    with pytest.raises(ValueError, match="不能为空"):
        Code(text="\t")


@pytest.mark.parametrize("page", [0, -3, True, False])
def test_page_number_is_a_positive_int_and_not_a_bool(page: object) -> None:
    """页码从 1 开始；bool 是 int 的子类，不显式拦就会写进 `page=True` 这种行。"""
    with pytest.raises(ValueError, match="页码"):
        Paragraph(text="正文", page=page)  # type: ignore[arg-type]


def test_page_none_means_the_format_has_no_page_model() -> None:
    """md/txt/docx 的正文没有页概念，不能伪造 1 页——那会让引用页码看起来可信。"""
    assert Paragraph(text="无页正文").page is None


def test_list_block_requires_items_without_blanks() -> None:
    with pytest.raises(ValueError, match="至少一项"):
        ListBlock(items=())
    with pytest.raises(ValueError, match="空白项"):
        ListBlock(items=("第一条", "   "))
    with pytest.raises(ValueError, match="嵌套层级"):
        ListBlock(items=("第一条",), depth=0)


def test_table_rows_must_share_one_width() -> None:
    """列宽不齐的表格在转成文本时会静默错位，只能在 IR 这一层拦住。"""
    with pytest.raises(ValueError, match="列数"):
        Table(rows=(("a", "b"), ("c",)))
    with pytest.raises(ValueError, match="列数"):
        Table(header=("姓名", "部门", "职级"), rows=(("甲", "乙"),))
    with pytest.raises(ValueError, match="至少一行"):
        Table(rows=())
    with pytest.raises(ValueError, match="行必须是元组"):
        Table(rows=(("a", "b"), "cd"))  # type: ignore[arg-type]
    # 空单元格是合法的：表格里的空格子有信息量
    Table(header=("姓名", "部门"), rows=(("甲", ""),))


def test_table_page_range_is_ordered() -> None:
    with pytest.raises(ValueError, match="起始页"):
        Table(rows=(("a",),), page_start=7, page_end=3)
    assert Table(rows=(("a",),), page_start=3, page_end=7).page_end == 7


def test_image_placeholder_needs_a_reason_for_missing_text() -> None:
    """扫描件/无文本层必须留下原因，否则「这篇检索不到」就无从解释。"""
    with pytest.raises(ValueError, match="原因"):
        ImagePlaceholder(page=1, reason="")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="未知原因"):
        ImagePlaceholder(page=1, reason="not_a_real_reason")  # type: ignore[arg-type]

    node = ImagePlaceholder(page=1, reason=NoTextReason.NO_TEXT_LAYER)
    assert node.chunk_kind is ChunkKind.IMAGE_CAPTION


@pytest.mark.parametrize(
    ("node", "expected"),
    [
        (Heading(text="一", level=1), None),
        (Paragraph(text="正文"), ChunkKind.TEXT),
        (ListBlock(items=("a",)), ChunkKind.LIST),
        (Table(rows=(("a",),)), ChunkKind.TABLE),
        (Code(text="x=1", language="python"), ChunkKind.CODE),
        (ImagePlaceholder(page=1, reason=NoTextReason.NO_TEXT_LAYER), ChunkKind.IMAGE_CAPTION),
    ],
)
def test_node_to_chunk_kind_mapping(node: IRNode, expected: ChunkKind | None) -> None:
    """标题不成块：它是分块层维护章节栈的依据，本身不进检索。"""
    assert node.chunk_kind is expected


@pytest.mark.parametrize(
    ("node", "expected"),
    [
        (Heading(text="一", level=1), NodeKind.HEADING),
        (Paragraph(text="正文"), NodeKind.PARAGRAPH),
        (ListBlock(items=("a",)), NodeKind.LIST),
        (Table(rows=(("a",),)), NodeKind.TABLE),
        (Code(text="x=1"), NodeKind.CODE),
        (ImagePlaceholder(page=1, reason=NoTextReason.NO_TEXT_LAYER), NodeKind.IMAGE),
    ],
)
def test_node_kind_strings_are_stable(node: IRNode, expected: str) -> None:
    """落库的 IR 是 JSON，节点类型字符串一改，历史 IR 就再也读不回来。"""
    assert node.node_kind is expected
    assert expected in {member.value for member in NodeKind}


def test_document_parser_identifiers_fit_the_database_columns() -> None:
    """DocumentVersion.parser 是 String(64)、parser_version 是 String(32)。

    在 IR 构造时就拦，好过到 P3 写库那天才撞上 DataError。
    """
    with pytest.raises(ValueError, match="解析器标识"):
        _doc(Paragraph(text="正文"), parser="p" * (PARSER_ID_MAX_LENGTH + 1))
    with pytest.raises(ValueError, match="解析器版本"):
        _doc(Paragraph(text="正文"), parser_version="1" * (PARSER_VERSION_MAX_LENGTH + 1))
    with pytest.raises(ValueError, match="解析器标识"):
        _doc(Paragraph(text="正文"), parser="")


def test_document_cannot_be_empty() -> None:
    """零节点不是「这篇文档没有内容」，而是解析失败，必须显式报错。"""
    with pytest.raises(ValueError, match="没有任何节点"):
        _doc()


def test_document_rejects_non_tuple_sequences() -> None:
    """节点集合必须是元组：列表能被下游就地改，等于把 IR 变成可变状态。"""
    with pytest.raises(ValueError, match="元组"):
        ParsedDocument(
            source_format=SourceFormat.TEXT,
            parser="test_parser",
            parser_version="1",
            nodes=[Paragraph(text="正文")],  # type: ignore[arg-type]
        )


def test_page_numbers_must_stay_inside_page_count() -> None:
    """给定了总页数，任何越界页码都是 bug。这条抓住的是「0 基 vs 1 基」的整类错误。"""
    with pytest.raises(ValueError, match="超出总页数"):
        _doc(Paragraph(text="正文", page=4), page_count=3)
    with pytest.raises(ValueError, match="超出总页数"):
        _doc(Table(rows=(("a",),), page_start=1, page_end=9), page_count=3)
    # 不给总页数时（md/txt/docx）页码字段本身就不该出现，但允许解析层留空
    _doc(Paragraph(text="正文"))


def test_source_format_is_an_enum_not_a_free_string() -> None:
    with pytest.raises(ValueError, match="来源格式"):
        ParsedDocument(
            source_format="pdf",  # type: ignore[arg-type]
            parser="test_parser",
            parser_version="1",
            nodes=(Paragraph(text="正文"),),
        )


def test_nodes_and_warnings_are_immutable() -> None:
    doc = _doc(Paragraph(text="正文"))
    with pytest.raises(dataclasses.FrozenInstanceError):
        doc.nodes = ()  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        doc.title = "后改的标题"  # type: ignore[misc]


def test_paragraphs_expose_their_own_char_count() -> None:
    """分块层要用 char_count 决定切与合，IR 至少得给出可核对的口径。"""
    node = Paragraph(text="差旅报销需发票")
    assert node.char_count == len("差旅报销需发票")
    assert Table(rows=(("甲", "乙"), ("丙", "丁"))).char_count == len("甲乙丙丁")


def test_every_node_kind_contributes_a_char_count() -> None:
    """`Chunk.char_count` 由分块层落库，但字符数的定义在 IR：这里把口径钉住。"""
    doc = _doc(
        Heading(text="标题", level=1),
        Paragraph(text="段落"),
        ListBlock(items=("一项", "二项")),
        Table(header=("列",), rows=(("值",),)),
        Code(text="x=1"),
        ImagePlaceholder(page=1, reason=NoTextReason.NO_TEXT_LAYER, caption="图注"),
    )

    assert doc.char_count == len("标题段落一项二项列值x=1图注")


def test_optional_text_fields_reject_blank_and_non_string() -> None:
    with pytest.raises(ValueError, match="为空串"):
        Table(rows=(("a",),), caption="   ")
    with pytest.raises(ValueError, match="必须是字符串"):
        Table(rows=(("a",),), caption=3)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="为空串"):
        Code(text="x=1", language="")


def test_warning_code_must_be_an_enum_member() -> None:
    with pytest.raises(ValueError, match="告警码"):
        ParseWarning(code="maybe_scanned")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="页码"):
        ParseWarning(code=ParseWarningCode.SCANNED_PAGE, page=0)


def test_page_count_must_be_positive() -> None:
    with pytest.raises(ValueError, match="总页数"):
        _doc(Paragraph(text="正文"), page_count=0)


def test_document_exposes_warnings_and_scanned_pages() -> None:
    doc = _doc(
        Paragraph(text="正文", page=1),
        ImagePlaceholder(page=2, reason=NoTextReason.NO_TEXT_LAYER),
        warnings=(
            ParseWarning(code=ParseWarningCode.SCANNED_PAGE, page=2),
            ParseWarning(code=ParseWarningCode.FALLBACK_ENCODING, detail="gb18030"),
        ),
    )

    assert doc.warning_codes == (ParseWarningCode.SCANNED_PAGE, ParseWarningCode.FALLBACK_ENCODING)
    assert doc.pages_without_text() == (2,)
    assert node_kinds_in(doc.nodes) == (NodeKind.PARAGRAPH, NodeKind.IMAGE)
