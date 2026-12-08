"""Markdown / 纯文本适配器。

结构一律来自 token 树，不来自正则猜行。断言的重心有三处：文档序不能乱、
链接与强调的语法噪声不能进正文、以及**纯文本不许被猜成 Markdown**。
第三个是这类适配器最常见的错法：看到 `#` 就当标题，切错的块在检索结果里
看起来完全正常，只有追溯 `Chunk.section_path` 时才发现章节根本不存在。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from kb.services.parsing import markdown
from kb.services.parsing.encoding import DecodedText, decode_text
from kb.services.parsing.errors import EmptyParseError, ParseFailedError
from kb.services.parsing.ir import (
    LIST_DEPTH_MAX,
    Code,
    Heading,
    ImagePlaceholder,
    ListBlock,
    NodeKind,
    Paragraph,
    ParsedDocument,
    ParseWarningCode,
    SourceFormat,
    Table,
    node_kinds_in,
)
from kb.services.parsing.markdown import (
    MARKDOWN_PARSER_ID,
    TEXT_PARSER_ID,
    parse_markdown,
    parse_plain_text,
)
from kb.services.parsing.serialize import digest_document, from_json_bytes, to_json_bytes


def _decoded(source: str) -> DecodedText:
    """构造与源文本一致的解码结果，免得 decoded.text 与实际解析的文本脱节。"""
    return DecodedText(text=source, encoding="utf-8", fell_back=False)


def _md(source: str) -> ParsedDocument:
    return parse_markdown(source, decoded=_decoded(source))


def _txt(source: str) -> ParsedDocument:
    return parse_plain_text(source, decoded=_decoded(source))


def _texts(document: ParsedDocument) -> tuple[str, ...]:
    return tuple(
        node.text if isinstance(node, Paragraph) else getattr(node, "text", "")
        for node in document.nodes
    )


def test_heading_levels_come_from_the_tag_not_from_counting_hashes() -> None:
    doc = _md("# 一级\n\n###### 六级\n")

    levels = tuple(node.level for node in doc.nodes if isinstance(node, Heading))
    assert levels == (1, 6)


def test_setext_heading_is_recognised_by_the_token_stream() -> None:
    """`标题\n====` 这种下划线式标题在 CommonMark 里合法：只按行首 `#` 猜就会漏。"""
    doc = _md("标题\n===\n\n正文\n")

    assert doc.nodes[0] == Heading(text="标题", level=1)


@pytest.mark.parametrize(
    ("source", "language"),
    [
        ("```python\nx = 1\n```", "python"),
        ("```PYTHON\nx = 1\n```", "python"),
        ("```python title=示例\nx = 1\n```", "python"),
        ("```\nx = 1\n```", None),
        ("~~~bash\nmake test\n~~~", "bash"),
    ],
)
def test_fenced_code_keeps_the_body_and_normalises_the_language(
    source: str, language: str | None
) -> None:
    doc = _md(source)
    node = next(n for n in doc.nodes if isinstance(n, Code))

    assert node.language == language
    assert "x = 1" in node.text or "make test" in node.text


#: 四空格缩进是 CommonMark 合法的代码块写法，与围栏等价；markdown-it 为它产出
#: `code_block` token，本模块此前不处理该类型——整段代码既不进 IR 也不发告警。
def test_indented_code_block_reaches_the_ir() -> None:
    doc = _md("前文\n\n    int x = 1;\n    int y = 2;\n\n后文\n")

    codes = [node for node in doc.nodes if isinstance(node, Code)]
    assert len(codes) == 1
    assert codes[0].text == "int x = 1;\nint y = 2;"
    assert codes[0].language is None  # 缩进式没有 info 串，语言无从得知
    assert [type(node).__name__ for node in doc.nodes] == ["Paragraph", "Code", "Paragraph"]


def test_indented_code_block_inside_a_blockquote_is_kept() -> None:
    """引用块里的 `code_block` 与顶层同性质：`>` 前缀已被剥掉，节点照旧要留。"""
    doc = _md("> 引用中的代码：\n>\n>     echo hi\n>\n> 收尾\n")

    codes = [node for node in doc.nodes if isinstance(node, Code)]
    assert [node.text for node in codes] == ["echo hi"]
    assert [type(node).__name__ for node in doc.nodes] == [
        "Paragraph",
        "Code",
        "Paragraph",
    ]


def test_fenced_code_inside_a_list_item_does_not_jump_ahead_of_it() -> None:
    """块级独立节点不能排在「包含它的那个列表」之前。

    `ListBlock.items` 只装字符串，塞不下代码块，所以插入前必须先落地上文：否则实测
    `- 项目一` 里的围栏块排到了整个列表前面，IR 读起来变成「先代码、后两个项目」，
    与源文件顺序相反，分块层据此推出的章节面包屑与相邻关系都是错的。
    拆成两段 ListBlock 换回阅读顺序，与本模块处理嵌套列表的取舍（`_push_list`）同一条。
    """
    doc = _md("- 项目一\n\n  ```bash\n  echo hi\n  ```\n\n- 项目二\n")

    assert [type(node).__name__ for node in doc.nodes] == ["ListBlock", "Code", "ListBlock"]
    first, last = doc.nodes[0], doc.nodes[2]
    assert isinstance(first, ListBlock) and first.items == ("项目一",)
    assert isinstance(last, ListBlock) and last.items == ("项目二",)
    assert isinstance(doc.nodes[1], Code) and doc.nodes[1].language == "bash"


def test_image_placeholder_inside_a_list_item_stays_after_that_item() -> None:
    """审查报告的 HIGH-6：`_emit_images` 之前没有 `_flush_list`，图片占位符插到了列表前。"""
    doc = _md("- 项目一\n\n  ![流程图](a.png)\n\n- 项目二\n")

    assert [type(node).__name__ for node in doc.nodes] == [
        "ListBlock",
        "ImagePlaceholder",
        "ListBlock",
    ]
    first = doc.nodes[0]
    assert isinstance(first, ListBlock) and first.items == ("项目一",)
    holder = doc.nodes[1]
    assert isinstance(holder, ImagePlaceholder) and holder.alt == "流程图"


def test_inline_markdown_syntax_does_not_reach_the_text() -> None:
    """链接的 URL 与加粗星号不是内容：它们进正文会同时污染向量与引用展示。"""
    doc = _md("详见[差旅制度](https://kb.example.com/lv2)与**附件二**。\n")

    text = _texts(doc)[1] if len(doc.nodes) > 1 else _texts(doc)[0]
    assert text == "详见差旅制度与附件二。"
    assert "https://" not in text
    assert "**" not in text


def test_list_blocks_keep_document_order_around_nested_lists() -> None:
    doc = _md("- 甲\n- 乙\n  - 乙之一\n  - 乙之二\n- 丙\n")

    lists = [node for node in doc.nodes if isinstance(node, ListBlock)]
    assert [(node.depth, node.items) for node in lists] == [
        (1, ("甲", "乙")),
        (2, ("乙之一", "乙之二")),
        (1, ("丙",)),
    ]


def test_ordered_list_is_marked_ordered() -> None:
    doc = _md("1. 第一\n2. 第二\n")

    node = next(n for n in doc.nodes if isinstance(n, ListBlock))
    assert node.ordered is True
    assert node.items == ("第一", "第二")


def test_list_item_with_two_paragraphs_joins_them_into_one_item() -> None:
    doc = _md("- 首段\n\n  续段\n")

    node = next(n for n in doc.nodes if isinstance(n, ListBlock))
    assert node.items == ("首段\n续段",)


def test_gfm_table_becomes_a_table_node_with_a_header() -> None:
    doc = _md("| 姓名 | 部门 |\n| --- | --- |\n| 甲 | 研发 |\n| 乙 | 市场 |\n")

    table = next(n for n in doc.nodes if isinstance(n, Table))
    assert table.header == ("姓名", "部门")
    assert table.rows == (("甲", "研发"), ("乙", "市场"))
    assert doc.warning_codes == ()


def test_short_table_rows_keep_their_columns() -> None:
    """数据行比表头少一格时列不能错位。

    实测：补列是 markdown-it 的表格规则自己做的（短行会多出一个空 inline），
    `_align` 是第二道保险。这条断言钉的是结果，不钉是谁补的。
    """
    doc = _md("| 姓名 | 部门 | 职级 |\n| --- | --- | --- |\n| 甲 | 研发 |\n")

    table = next(n for n in doc.nodes if isinstance(n, Table))
    assert table.header == ("姓名", "部门", "职级")
    assert table.rows == (("甲", "研发", ""),)


def test_cells_beyond_the_declared_columns_are_reported_as_lost() -> None:
    """超出声明列数的单元格被 markdown-it 整格丢弃：IR 找不回来，但必须留痕。

    实测（4.3.0）：两列表头下的 `| 1 | 2 | 3 |`，`3` 不生成 token、也不出现在渲染结果里。
    """
    doc = _md("| 姓名 | 部门 |\n| --- | --- |\n| 甲 | 研发 | 杭州 |\n")

    table = next(n for n in doc.nodes if isinstance(n, Table))
    assert table.rows == (("甲", "研发"),)
    assert ParseWarningCode.TABLE_CELL_DROPPED in doc.warning_codes
    # 告警记的是差额与行号，不抄正文：正文可能任意大，而告警随 IR 一起落库
    assert "杭州" not in " ".join(w.detail for w in doc.warnings)


def test_escaped_pipe_in_a_cell_is_not_counted_as_an_extra_column() -> None:
    r"""`\|` 是正文里的竖线，不是列分隔：误判会产出一条假告警。"""
    doc = _md("| 表达式 | 说明 |\n| --- | --- |\n| a \\| b | 按位或 |\n")

    assert ParseWarningCode.TABLE_CELL_DROPPED not in doc.warning_codes


def test_image_in_a_table_cell_keeps_its_alt_and_leaves_a_trace() -> None:
    """格子里的图片没有落点：`Table` 的单元格是字符串，装不下占位节点。

    alt 是源文件里唯一还能检索的那段字，必须并入格子；同时留一条带源行号与列号的
    告警。修复前两者都没有：`| ![](a.png) |` 解出一个空字符串，告警列表为空，
    表格看起来完好，而那一格原本的说明整块消失。
    """
    doc = _md("| 甲 | 乙 |\n| --- | --- |\n| ![票样](a.png) | 无 |\n")

    table = next(node for node in doc.nodes if isinstance(node, Table))
    assert table.rows == (("票样", "无"),)
    assert ParseWarningCode.UNSUPPORTED_OBJECT in doc.warning_codes
    detail = " ".join(w.detail for w in doc.warnings)
    assert "第 3 行" in detail
    assert "第 1 列" in detail


def test_image_without_alt_in_a_cell_is_counted_as_lost_content() -> None:
    """无 alt 时格子仍是空，但「这里有一张图」必须可数——否则丢失面无从核对。"""
    doc = _md("| 甲 | 乙 |\n| --- | --- |\n| ![](a.png) | 无 |\n")

    table = next(node for node in doc.nodes if isinstance(node, Table))
    assert table.rows == (("", "无"),)
    assert table.header == ("甲", "乙")
    detail = " ".join(
        w.detail for w in doc.warnings if w.code is ParseWarningCode.UNSUPPORTED_OBJECT
    )
    assert "无 alt" in detail


def test_cell_text_and_image_alt_do_not_get_glued_together() -> None:
    """同格里既有正文又有图：两段之间要有分隔，粘成「说明图片」就改变了词。"""
    doc = _md("| 甲 |\n| --- |\n| 说明 ![图片](a.png) |\n")

    table = next(node for node in doc.nodes if isinstance(node, Table))
    assert table.rows == (("说明 图片",),)


def test_header_only_table_keeps_its_text() -> None:
    """只有表头的表：结构信息没了，但字还在——按单行表保留并留告警。"""
    doc = _md("| 姓名 | 部门 |\n| --- | --- |\n")

    table = next(n for n in doc.nodes if isinstance(n, Table))
    assert table.rows == (("姓名", "部门"),)
    assert table.header is None
    assert ParseWarningCode.EMPTY_BLOCK_SKIPPED in doc.warning_codes


def test_malformed_table_stays_a_paragraph() -> None:
    """缺分隔行的「伪表格」在 CommonMark 里就是文本：不能硬造 Table 节点，也不许告警。

    判据里「必须有分隔行」是这条用例存在的理由：没有它，任何两行带竖线的正文
    （对齐的命令输出、`a | b` 式的行内列表）都会被说成「表格没还原出来」。
    """
    doc = _md("| 姓名 | 部门 |\n| 甲 | 研发 |\n")

    assert not any(isinstance(n, Table) for n in doc.nodes)
    assert any("姓名" in text for text in _texts(doc))
    assert doc.warning_codes == ()


def test_table_with_a_delimiter_row_is_flagged_when_it_is_not_parsed() -> None:
    """表头与分隔行列数不符时 markdown-it 直接不认表格，整块退成正文：字没丢，形状丢了。

    零告警的退化正是本层最反对的形态——下游看 IR 只会以为这段本来就是散文。
    """
    doc = _md("| 姓名 | 部门 | 职级 |\n| --- | --- |\n| 甲 | 研发 | P8 |\n")

    assert not any(isinstance(n, Table) for n in doc.nodes)
    assert ParseWarningCode.TABLE_NOT_RECOVERED in doc.warning_codes
    assert "姓名" in " ".join(_texts(doc))  # 正文一个字不少


def test_broken_table_is_flagged_when_prose_follows_it() -> None:
    """退化表格后面紧跟正文：那些行被 markdown-it 并进了同一个段落，不能因此不报。

    实测（4.3.0）：`表头 / 分隔行 / 数据行 / 补充说明。` 只有一个 inline；而列数匹配的
    表 + 正文会拆成 `table` 与独立段落。所以「段落里有一行不带竖线」不是「这里不是表格」
    的证据——按整段每行都得带竖线来判，最常见的形态（表格后紧跟一句说明）就会漏报。
    """
    doc = _md("| 姓名 | 部门 | 职级 |\n| --- | --- |\n| 甲 | 研发 | P8 |\n补充说明。\n")

    assert not any(isinstance(node, Table) for node in doc.nodes)
    details = [w.detail for w in doc.warnings if w.code is ParseWarningCode.TABLE_NOT_RECOVERED]
    assert len(details) == 1, details
    assert "疑似表格的 3 行" in details[0]  # 第四行是正文，不计进表格
    assert "补充说明" in " ".join(_texts(doc))

    matched = _md("| 姓名 | 部门 |\n| --- | --- |\n| 甲 | 研发 |\n补充说明。\n")
    assert matched.warning_codes == ()


def test_blockquote_table_loses_nothing_and_claims_no_loss() -> None:
    """引用块里的表格：markdown-it 会剥掉 `> ` 再走表格规则，所以 IR 是完整的。

    但数「源里几个格」的那道检查读的是**原始行**，不剥前缀就把 `> ` 当成一格，
    于是对一份没丢字的表格发出一条 `table_cell_dropped`——丢字账目造假比不记更坏，
    后台据此显示「本篇丢了 N 个单元格」而实际一个字都没丢。
    """
    doc = _md("> | 姓名 | 部门 |\n>| --- | --- |\n> | 甲 | 研发 |\n")

    table = next(n for n in doc.nodes if isinstance(n, Table))
    assert table.header == ("姓名", "部门")
    assert table.rows == (("甲", "研发"),)
    assert ParseWarningCode.TABLE_CELL_DROPPED not in doc.warning_codes


def test_nested_blockquote_and_list_markers_are_stripped_before_counting_columns() -> None:
    """嵌套引用（`> >`）与列表项（`- ` / `1. `）里的表格同样不许产假账。"""
    nested = _md("> > | 姓名 | 部门 |\n> >| --- | --- |\n> >| 甲 | 研发 |\n")
    bulleted = _md("- | 姓名 | 部门 |\n  | --- | --- |\n  | 甲 | 研发 |\n")
    numbered = _md("1. | 姓名 | 部门 |\n   | --- | --- |\n   | 甲 | 研发 |\n")

    for doc in (nested, bulleted, numbered):
        table = next(n for n in doc.nodes if isinstance(n, Table))
        assert table.header == ("姓名", "部门")
        assert ParseWarningCode.TABLE_CELL_DROPPED not in doc.warning_codes


def test_dropped_cell_inside_a_blockquote_is_still_counted() -> None:
    """剥前缀不能把**真的**丢字一起剥掉：引用块里多出来的那格照样要记账。"""
    doc = _md("> | 姓名 | 部门 |\n> | --- | --- |\n> | 甲 | 研发 | 杭州 |\n")

    table = next(n for n in doc.nodes if isinstance(n, Table))
    assert table.rows == (("甲", "研发"),)
    assert ParseWarningCode.TABLE_CELL_DROPPED in doc.warning_codes
    # 差额必须是真丢的那一格：不剥前缀会数成 4 格、谎报「丢了 2 个」
    assert "超出声明列数的 1 个" in " ".join(w.detail for w in doc.warnings)


#: `str.splitlines()` 把它当换行，markdown-it 不当——两者必须按后者的口径数行
LINE_SEPARATOR = "\u2028"


def test_row_numbers_follow_the_parser_not_splitlines() -> None:
    """正文里混进 U+2028 时，丢字告警仍要指到真正的源行。

    本机实测（改动前）：按 `str.splitlines()` 切行会比 markdown-it 多切出一行，
    `token.map` 的行号因此整体错位，`_check_row_width` 拿**分隔行**去数格子（2 格 = 声明
    列数，判定「没丢」），于是对真丢了一格的表格一条告警都不发。漏报比误报更坏：
    IR 看起来干干净净，实际那一格再也没进来。
    """
    doc = _md(
        f"段落甲{LINE_SEPARATOR}段落乙\n\n| 姓名 | 部门 |\n| --- | --- |\n| 甲 | 研发 | 杭州 |\n"
    )

    dropped = [w.detail for w in doc.warnings if w.code is ParseWarningCode.TABLE_CELL_DROPPED]
    assert len(dropped) == 1, dropped
    # 源行号：1 段落 / 2 空行 / 3 表头 / 4 分隔行 / 5 数据行
    assert "第 5 行" in dropped[0]


def test_image_only_paragraph_produces_a_placeholder_with_alt() -> None:
    doc = _md("![报销流程图](https://cdn.example.com/a.png)\n")

    node = doc.nodes[0]
    assert isinstance(node, ImagePlaceholder)
    assert node.alt == "报销流程图"
    assert node.chunk_kind is not None
    # 占位符本身就是这一块的落点，再说「段落为空，已跳过」等于把有产出的块报成丢了
    assert doc.warning_codes == ()


def test_image_alone_does_not_produce_a_false_empty_block_alarm() -> None:
    """标题与段落里只有一张图时，节点已产出，不该再计入空白块。"""
    for source in ("![图一](a.png)\n", "# ![图一](a.png)\n"):
        doc = _md(source)

        assert isinstance(doc.nodes[-1], ImagePlaceholder)
        assert ParseWarningCode.EMPTY_BLOCK_SKIPPED not in doc.warning_codes


def test_html_block_text_survives_and_is_flagged() -> None:
    doc = _md("<div>\n<p>外部系统说明</p>\n</div>\n")

    assert "外部系统说明" in " ".join(_texts(doc))
    assert ParseWarningCode.UNSUPPORTED_OBJECT in doc.warning_codes


def test_blockquote_content_is_kept_as_paragraphs() -> None:
    doc = _md("> 引用的一段话\n")

    assert any("引用的一段话" in text for text in _texts(doc))
    assert NodeKind.HEADING not in node_kinds_in(doc.nodes)


def test_blank_heading_is_skipped_but_counted() -> None:
    doc = _md("#\n\n正文\n")

    assert ParseWarningCode.EMPTY_BLOCK_SKIPPED in doc.warning_codes
    assert isinstance(doc.nodes[0], Paragraph)


def test_markdown_without_text_nodes_is_not_a_successful_parse() -> None:
    with pytest.raises(EmptyParseError, match="Markdown"):
        _md("   \n\n<!-- 只有注释 -->\n")


def test_a_document_that_is_only_a_blank_table_is_not_a_successful_parse() -> None:
    """表格节点只要有一个字算正文，「节点数 > 0」就不能当作「解析成功」的依据。

    `|   |   |` 过 markdown-it 是一张合法的空白表：单元格全是空串，节点照建，
    于是修复前这是一次**成功**的解析，落库后 `content_sha256` 等于空串摘要，
    检索里一条 chunk 都没有（审查项 HIGH-1，本机实测）。
    """
    with pytest.raises(EmptyParseError, match="Markdown"):
        _md("|   |   |\n| - | - |\n|   |   |\n")


def test_a_blank_row_inside_a_real_table_keeps_the_document_parseable() -> None:
    """判空按**全篇**正文，不按单格：有空行是常态，不是失败。"""
    doc = _md("| 甲 | 乙 |\n| - | - |\n|   |   |\n")

    assert isinstance(doc.nodes[0], Table)
    assert doc.nodes[0].rows == (("", ""),)


def test_title_is_the_first_heading() -> None:
    assert _md("# 差旅报销制度\n\n正文\n").title == "差旅报销制度"
    assert _md("没有标题的正文\n").title is None


def test_plain_text_does_not_guess_any_structure() -> None:
    """纯文本里出现 `#` 与 `|` 不构成标题或表格：那是猜，猜错不可见。"""
    doc = _txt("# 一、总则\n\n| 姓名 | 部门 |\n\n本公司员工出差需提前申请。\n")

    assert all(isinstance(node, Paragraph) for node in doc.nodes)
    assert doc.source_format is SourceFormat.TEXT
    assert doc.title is None


def test_plain_text_keeps_line_breaks_inside_a_block() -> None:
    doc = _txt("第一行\n第二行\n\n空行后的段落\n")

    assert doc.nodes[0].text == "第一行\n第二行"  # type: ignore[attr-defined]
    assert len(doc.nodes) == 2


def test_parser_identity_is_recorded_for_reparse_selection() -> None:
    """DocumentVersion.parser/parser_version 是「哪些版本需要重解析」的筛子。"""
    doc = _md("# 标题\n")

    assert doc.parser == MARKDOWN_PARSER_ID
    assert doc.source_format is SourceFormat.MARKDOWN
    assert _txt("正文\n").parser == TEXT_PARSER_ID


def test_fallback_encoding_warning_names_the_encoding() -> None:
    decoded = decode_text("差旅报销需发票。\n".encode("gb18030"))

    doc = parse_plain_text(decoded.text, decoded=decoded)

    assert ParseWarningCode.FALLBACK_ENCODING in doc.warning_codes
    assert "gb18030" in doc.warnings[0].detail


def test_inline_html_is_stripped_from_the_text_and_flagged() -> None:
    """段内 `<b>` 这类标记不是内容，但也不能连带把词吞掉。"""
    doc = _md("请查看<b>附录</b>中的说明。\n")

    assert any("附录" in t and "<b>" not in t for t in _texts(doc))
    assert ParseWarningCode.UNSUPPORTED_OBJECT in doc.warning_codes


def test_deeply_nested_lists_are_clamped_without_losing_a_single_item() -> None:
    """depth 夹到 `LIST_DEPTH_MAX`，但每一项的文字必须都还在。

    实测（markdown-it-py 4.3.0）：`maxNesting` 默认 20，超限的正文**连 token 都不生成**，
    12 层缩进列表只回 9 个带文字的项，第 10 层起整段消失且无任何告警。这正是本项目
    最不能接受的失败模式（静默丢失），所以解析器构造时把上限显式抬高，本条测试钉住结果。
    """
    depth = 12
    source = "".join(f"{'  ' * i}- 第 {i + 1} 层\n" for i in range(depth))

    doc = _md(source)

    lists = [node for node in doc.nodes if isinstance(node, ListBlock)]
    assert max(node.depth for node in lists) == LIST_DEPTH_MAX
    assert ParseWarningCode.LIST_DEPTH_CLAMPED in doc.warning_codes
    assert sum(len(node.items) for node in lists) == depth
    for index in range(depth):
        assert any(f"第 {index + 1} 层" in item for node in lists for item in node.items)


def test_deeply_nested_blockquotes_do_not_drop_their_text() -> None:
    """引用块嵌套同样会撞 `maxNesting`：每层正文都必须留下。"""
    depth = 15
    source = "".join(f"{'> ' * i}引用 {i}\n" for i in range(1, depth + 1))

    doc = _md(source)

    texts = " ".join(_texts(doc))
    for index in range(1, depth + 1):
        assert f"引用 {index}" in texts


def test_blank_list_item_is_counted() -> None:
    doc = _md("-\n- 甲\n")

    lists = [node for node in doc.nodes if isinstance(node, ListBlock)]
    assert [node.items for node in lists] == [("甲",)]
    assert ParseWarningCode.EMPTY_BLOCK_SKIPPED in doc.warning_codes


def test_empty_code_fence_is_counted_instead_of_becoming_a_blank_chunk() -> None:
    doc = _md("```\n```\n\n正文\n")

    assert not any(isinstance(node, Code) for node in doc.nodes)
    assert ParseWarningCode.EMPTY_BLOCK_SKIPPED in doc.warning_codes


def test_parser_exception_becomes_a_parse_failure_with_the_original_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """库内异常不外泄成 500，但原因链要留下，否则「为什么失败」无从查。"""

    def boom() -> None:
        raise RuntimeError("内部炸了")

    monkeypatch.setattr(markdown, "_new_parser", boom)
    with pytest.raises(ParseFailedError) as raised:
        _md("# 标题\n")

    assert isinstance(raised.value.__cause__, RuntimeError)


def test_parser_version_carries_our_config_revision() -> None:
    """只记第三方版本号会漏掉「我们改了配置」这一类变更：`maxNesting` 决定哪些正文进得来。"""
    doc = _md("# 标题\n")

    assert doc.parser_version.endswith(f"-r{markdown._RULES_REVISION}")


def test_repo_claude_md_parses_without_warnings() -> None:
    """拿仓库自己的文档当真实样本：中文 + 多层标题 + 表格 + 代码块都有。

    断言的是「结构与源文件对得上、没有丢内容」，不锁节点数——文档一改这里就该变，
    所以只钉住可核对的事实。
    """
    path = Path(__file__).resolve().parents[1] / "CLAUDE.md"
    if not path.exists():  # pragma: no cover - 只在缺文件的非常规环境下跳过
        pytest.skip("仓库根 CLAUDE.md 不存在")
    decoded = decode_text(path.read_bytes())

    doc = parse_markdown(decoded.text, decoded=decoded)

    source_levels = tuple(
        len(line) - len(line.lstrip("#"))
        for line in decoded.text.splitlines()
        if line.startswith("#")
    )
    parsed_levels = tuple(node.level for node in doc.nodes if isinstance(node, Heading))
    assert parsed_levels == source_levels
    assert doc.warning_codes == ()
    assert any(isinstance(node, Code) for node in doc.nodes)
    assert doc.char_count > 1000


def test_parsing_is_idempotent_and_round_trips() -> None:
    source = "# 制度\n\n- 甲\n- 乙\n\n| a | b |\n| --- | --- |\n| 1 | 2 |\n"

    first = digest_document(_md(source))
    second = digest_document(_md(source))
    assert first.sha256 == second.sha256
    assert first.content_sha256 == second.content_sha256

    restored = from_json_bytes(to_json_bytes(_md(source)))
    assert restored == _md(source)
