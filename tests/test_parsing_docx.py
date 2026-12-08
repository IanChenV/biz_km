"""DOCX 适配器。

夹具的做法要先说明：包骨架来自 `python-docx` 的默认模板（保证 OPC 包真的能被打开），
但 `word/document.xml` 与 `word/styles.xml`、`word/numbering.xml` 是**手写替换**进去的。
理由是用 `add_heading()` 一类写作 API 造样本，测出来的只是「库自己写的自己读得回来」，
而 Word 真正会写、库的写作 API 却造不出（或造得不明显）的构造恰好是风险最高的那批：
内容控件、修订痕迹、域代码、`gridSpan`/`vMerge`、`outlineLvl`、`numbering.xml`。

断言的重心因此不在「能不能读出字」，而在三件容易静默出错的事：
文档序（段落与表格交错）、丢字面（被删除的修订不能进、超链接的字必须进）、
以及结构推断的来源（声明的样式 vs 猜的大纲级别，后者必须留告警）。

末尾 `test_document_written_by_the_library_round_trips` 是唯一用写作 API 造样本的一条，
它存在的意义是证明手写夹具不是唯一走得通的路径——不是用来代替上面的精确构造。
"""

from __future__ import annotations

import io
import re
import zipfile

import pytest
from docx import Document

from kb.services.parsing.docx import DOCX_PARSER_ID, parse_docx
from kb.services.parsing.docx_xml import numbering_of, styles_of
from kb.services.parsing.errors import EmptyParseError, ParseFailedError, UnsupportedFormatError
from kb.services.parsing.ir import (
    HEADING_LEVEL_MAX,
    LIST_DEPTH_MAX,
    Heading,
    ImagePlaceholder,
    ListBlock,
    NodeKind,
    NoTextReason,
    Paragraph,
    ParsedDocument,
    ParseWarningCode,
    SourceFormat,
    Table,
    node_kinds_in,
)
from kb.services.parsing.limits import ParseLimits
from kb.services.parsing.registry import detect_format, parse_document
from kb.services.parsing.serialize import digest_document, from_json_bytes, to_json_bytes

_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_WP_NS = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
_R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def _document_xml(body: str) -> str:
    return (
        f'<w:document xmlns:w="{_W_NS}" xmlns:wp="{_WP_NS}" xmlns:r="{_R_NS}">'
        f"<w:body>{body}</w:body></w:document>"
    )


def _wrap(root_tag: str, inner: str) -> str:
    return f'<{root_tag} xmlns:w="{_W_NS}">{inner}</{root_tag}>'


def _package(
    body: str,
    *,
    styles: str | None = None,
    numbering: str | None = None,
    drop: tuple[str, ...] = (),
) -> bytes:
    """默认模板 + 手写部件，产出一个真能打开的 docx 字节串。

    `drop` 用来造「根本没有 styles.xml / numbering.xml」的文档——精简生成器与部分转换器
    就是这么落盘的，适配器必须按「没有定义」而不是「读坏了」处理。
    """
    template = io.BytesIO()
    Document().save(template)

    replacements: dict[str, bytes] = {"word/document.xml": _document_xml(body).encode()}
    if styles is not None:
        replacements["word/styles.xml"] = _wrap("w:styles", styles).encode()
    if numbering is not None:
        replacements["word/numbering.xml"] = _wrap("w:numbering", numbering).encode()

    output = io.BytesIO()
    with (
        zipfile.ZipFile(template) as source,
        zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target,
    ):
        for item in source.infolist():
            if item.filename in drop:
                continue
            target.writestr(item, replacements.pop(item.filename, source.read(item.filename)))
        for name, payload in replacements.items():
            target.writestr(name, payload)
    return output.getvalue()


def _style(style_id: str, *, name: str | None = None, inner: str = "") -> str:
    label = "" if name is None else f'<w:name w:val="{name}"/>'
    return f'<w:style w:type="paragraph" w:styleId="{style_id}">{label}{inner}</w:style>'


def _decimal_numbering(num_id: str = "1") -> str:
    """一条编号定义：第一层 decimal（有序），第二层 bullet（无序）。"""
    return (
        '<w:abstractNum w:abstractNumId="0">'
        '<w:lvl w:ilvl="0"><w:numFmt w:val="decimal"/></w:lvl>'
        '<w:lvl w:ilvl="1"><w:numFmt w:val="bullet"/></w:lvl>'
        "</w:abstractNum>"
        f'<w:num w:numId="{num_id}"><w:abstractNumId w:val="0"/></w:num>'
    )


def _item(text: str, *, ilvl: int = 0, num_id: str = "1") -> str:
    num_pr = f'<w:ilvl w:val="{ilvl}"/><w:numId w:val="{num_id}"/>'
    return f"<w:p><w:pPr><w:numPr>{num_pr}</w:numPr></w:pPr>{_run(text)}</w:p>"


def _heading(text: str, style_id: str) -> str:
    return f'<w:p><w:pPr><w:pStyle w:val="{style_id}"/></w:pPr><w:r><w:t>{text}</w:t></w:r></w:p>'


def _para(text: str) -> str:
    return f"<w:p>{_run(text)}</w:p>"


def _run(text: str, *, tag: str = "w:t") -> str:
    """一个 run。`tag` 要带 `w:` 前缀：适配器按**完全命名空间**匹配标签，
    写成 `<delText>` 会让它落进「不认识的标签」而不是「被删除的修订」，测试就白过了。"""
    return f"<w:r><{tag}>{text}</{tag}></w:r>"


def _doc(body: str, *, drop: tuple[str, ...] = (), **parts: str | None) -> ParsedDocument:
    return parse_docx(_package(body, drop=drop, **parts))


def _table_of(doc: ParsedDocument) -> Table:
    """取全文唯一的表格节点。断言「只有一张」本身就是对结构的一种约束。"""
    tables = [node for node in doc.nodes if isinstance(node, Table)]
    assert len(tables) == 1
    return tables[0]


def _list_of(doc: ParsedDocument) -> ListBlock:
    lists = [node for node in doc.nodes if isinstance(node, ListBlock)]
    assert len(lists) == 1
    return lists[0]


def _cell(text: str, *, props: str = "", blank: bool = False) -> str:
    """一个 `w:tc`。`blank=True` 时格子里只有空段落——Word 的纵向合并延续格就是这样。"""
    content = "<w:p/>" if blank else f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>"
    tc_props = f"<w:tcPr>{props}</w:tcPr>" if props else ""
    return f"<w:tc>{tc_props}{content}</w:tc>"


def _table(*rows: str, grid: int = 2, props: str = "", header: bool = False) -> str:
    """一张 `grid` 列宽的表；每个 `rows` 参数是一行里的单元格 XML。

    宽度取自 `w:tblGrid`，行内容不必与之相符——超出与不足都是要各测一场的真实情形。
    """
    head = "<w:trPr><w:tblHeader/></w:trPr>" if header else ""
    open_row = f"<w:tr>{head}{rows[0]}</w:tr>"
    body = open_row + "".join(f"<w:tr>{row}</w:tr>" for row in rows[1:])
    tbl_props = f"<w:tblPr>{props}</w:tblPr>" if props else ""
    return f"<w:tbl>{tbl_props}<w:tblGrid>{'<w:gridCol/>' * grid}</w:tblGrid>{body}</w:tbl>"


def test_no_page_number_anywhere_because_docx_has_no_pages() -> None:
    """DOCX 里没有「页」这个量：分页由渲染方决定。硬猜会让引用页码整体偏移。"""
    doc = _doc(_heading("制度", "Heading1"))

    assert doc.page_count is None
    assert [node.page for node in doc.nodes] == [None]


def test_heading_level_comes_from_the_style_name() -> None:
    doc = _doc(_heading("第一章", "a1"), styles=_style("a1", name="Heading 3"))

    assert doc.nodes[0] == Heading(text="第一章", level=3)
    assert doc.warning_codes == ()


def test_heading_level_accepts_the_chinese_style_name() -> None:
    """中文 Word 的文档里写的是「标题 2」：只认英文名的适配器会把它当正文。"""
    doc = _doc(_heading("报销标准", "2"), styles=_style("2", name="标题 2"))

    assert doc.nodes[0] == Heading(text="报销标准", level=2)


def test_heading_level_accepts_full_width_digits() -> None:
    """中文 Word 的样式名里数字是全角的（U+FF12，不是 ASCII 2）：不折算就匹配不上。

    样式 id 故意写成 `2`：只有「样式名折算」这条路能把段落判成标题，id 那条路走不通。
    全角字符按码位构造——写全角字面量会撞上 RUF001 的同形字检查，而那条检查要留着。
    """
    doc = _doc(
        _heading("报销标准", "2"),
        styles=_style("2", name=f"标题{chr(0xFF12)}"),
    )

    assert doc.nodes[0] == Heading(text="报销标准", level=2)


def test_style_id_alone_is_enough_evidence() -> None:
    """样式名查不到（自定义名、样式表缺失）时，`w:pStyle/@w:val` 自己就是声明。

    Word 即使在中文版里也把内置样式的 id 写成英文 `Heading1..Heading9`。
    """
    doc = _doc(_heading("细则", "Heading4"))

    assert doc.nodes[0] == Heading(text="细则", level=4)
    assert doc.warning_codes == ()


def test_levels_beyond_six_are_clamped_and_counted() -> None:
    """Word 的内置标题到 9 级，IR 只到 6 级：不折叠就构造失败，折叠必须留痕。"""
    doc = _doc(_heading("附则", "Heading8"))

    assert doc.nodes[0] == Heading(text="附则", level=HEADING_LEVEL_MAX)
    assert doc.warning_codes == (ParseWarningCode.HEADING_LEVEL_CLAMPED,)


def test_outline_level_makes_a_heading_but_is_flagged_as_inference() -> None:
    """只有大纲级别、没有标题样式：这是推断，作者可能只是手点了级别。"""
    doc = _doc(
        '<w:p><w:pPr><w:outlineLvl w:val="1"/></w:pPr><w:r><w:t>看着像标题</w:t></w:r></w:p>'
    )

    assert doc.nodes[0] == Heading(text="看着像标题", level=2)
    assert ParseWarningCode.HEADING_INFERRED in doc.warning_codes


def test_outline_level_is_inherited_through_based_on() -> None:
    """自定义样式基于内置标题样式时，大纲级别是从父样式继承的，中文模板很常见。"""
    doc = _doc(
        _heading("继承来的标题", "mine"),
        styles=_style("mine", name="我司一级", inner='<w:basedOn w:val="base"/>')
        + _style("base", name="Heading 2", inner='<w:pPr><w:outlineLvl w:val="1"/></w:pPr>'),
    )

    assert doc.nodes[0] == Heading(text="继承来的标题", level=2)
    assert ParseWarningCode.HEADING_INFERRED in doc.warning_codes


def test_cyclic_based_on_chain_does_not_hang_the_parser() -> None:
    """环形样式引用在手工编辑的文件里出现过：必须有跳出条件，否则解析线程永久卡住。

    段落必须引用 `x`：不引用样式就压根不进继承链，测的只是「没走到那段代码」。
    """
    doc = _doc(
        _heading("环形链上的段落", "x"),
        styles=_style("x", name="甲", inner='<w:basedOn w:val="y"/>')
        + _style("y", name="乙", inner='<w:basedOn w:val="x"/>'),
    )

    assert doc.nodes[0] == Paragraph(text="环形链上的段落")


def test_run_split_in_the_middle_of_a_chinese_sentence_is_joined_without_spaces() -> None:
    """Word 会因拼写检查、字体切换把一句话拆成多个 run。补空格就是在中文里插脏字符。"""
    doc = _doc(
        "<w:p><w:r><w:t>差旅报销</w:t></w:r><w:r><w:t>需提前</w:t></w:r>"
        "<w:r><w:t>申请</w:t></w:r></w:p>"
    )

    assert doc.nodes[0] == Paragraph(text="差旅报销需提前申请")


def test_hyperlink_text_survives_and_the_relation_id_stays_out() -> None:
    """`w:hyperlink` 里的 run 不是 `Paragraph.runs` 的直接子项，漏掉就是丢字。"""
    doc = _doc(
        f'<w:p>{_run("详见")}<w:hyperlink r:id="rId1">{_run("制度原文")}</w:hyperlink></w:p>'
    )

    assert doc.nodes[0] == Paragraph(text="详见制度原文")


def test_deleted_revision_text_does_not_enter_the_ir() -> None:
    """修订未接受时 `w:delText` 是「已被删掉的旧条款」。收了它，检索就会命中废止内容。"""
    doc = _doc(f"<w:p>{_run('现行规定')}<w:del>{_run('废止条款', tag='w:delText')}</w:del></w:p>")

    assert doc.nodes[0] == Paragraph(text="现行规定")


def test_inserted_revision_text_is_kept() -> None:
    doc = _doc(f"<w:p><w:ins>{_run('新增条款')}</w:ins></w:p>")

    assert doc.nodes[0] == Paragraph(text="新增条款")


def test_field_code_is_not_body_text_but_the_field_result_is() -> None:
    """`w:instrText` 是域代码（`PAGE`、`TOC \\h`），separate 之后的结果才是给用户看的字。"""
    doc = _doc(
        '<w:p><w:r><w:fldChar w:fldCharType="begin"/></w:r>'
        '<w:r><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r>'
        '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
        f"{_run('第 3 页')}"
        '<w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>'
    )

    assert doc.nodes[0] == Paragraph(text="第 3 页")


def test_simple_field_result_is_kept_without_the_instruction() -> None:
    doc = _doc(f'<w:p><w:fldSimple w:instr=" TOC ">{_run("目录一项")}</w:fldSimple></w:p>')

    assert doc.nodes[0] == Paragraph(text="目录一项")


def test_tabs_and_line_breaks_become_whitespace_not_nothing() -> None:
    doc = _doc("<w:p><w:r><w:t>甲</w:t><w:tab/><w:t>乙</w:t><w:br/><w:t>丙</w:t></w:r></w:p>")

    assert doc.nodes[0] == Paragraph(text="甲\t乙\n丙")


def test_content_control_text_is_not_invisible() -> None:
    """`w:sdt` 包住的段落不在 `doc.paragraphs` 里：不递归进去，整段内容就凭空消失。"""
    doc = _doc(
        _para("前")
        + f"<w:sdt><w:sdtContent>{_para('控件里的正文')}</w:sdtContent></w:sdt>"
        + _para("后")
    )

    assert [node.text for node in doc.nodes] == ["前", "控件里的正文", "后"]


def test_tables_keep_their_place_between_paragraphs() -> None:
    """`doc.paragraphs` 与 `doc.tables` 是两个列表：不遍历 body 就必然丢掉文档序。"""
    doc = _doc(_para("表前") + _table(_cell("姓名") + _cell("部门")) + _para("表后"))

    assert node_kinds_in(doc.nodes) == (NodeKind.PARAGRAPH, NodeKind.TABLE, NodeKind.PARAGRAPH)


def test_header_row_needs_an_explicit_declaration() -> None:
    """`w:tblHeader`（重复标题行）才是声明。没有它时整表按数据行，表头字仍在。"""
    declared = _doc(
        _table(
            _cell("姓名") + _cell("部门"),
            _cell("甲") + _cell("研发"),
            header=True,
        )
    )
    plain = _doc(_table(_cell("姓名") + _cell("部门")))

    assert _table_of(declared) == Table(rows=(("甲", "研发"),), header=("姓名", "部门"))
    undeclared = _table_of(plain)
    assert undeclared.header is None
    assert undeclared.rows == (("姓名", "部门"),)
    assert undeclared.char_count == 4


def test_table_look_first_row_also_declares_a_header() -> None:
    """Word 套用带表头的表格样式时写的是 `w:tblLook/@w:firstRow`。"""
    doc = _doc(
        _table(
            _cell("月份"),
            _cell("一月"),
            grid=1,
            props='<w:tblLook w:firstRow="1"/>',
        )
    )

    assert _table_of(doc) == Table(rows=(("一月",),), header=("月份",))


def test_horizontal_merge_repeats_the_value_and_is_recorded() -> None:
    doc = _doc(
        _table(
            _cell("合计", props='<w:gridSpan w:val="2"/>'),
            _cell("甲") + _cell("乙"),
        )
    )

    table = _table_of(doc)
    assert table.rows == (("合计", "合计"), ("甲", "乙"))
    assert table.merged_ranges == ("r1c1-c2",)
    assert ParseWarningCode.MERGED_CELL_FILLED in doc.warning_codes


def test_vertical_merge_inherits_the_value_from_above() -> None:
    """纵向合并的延续格在 XML 里没有文字：不继承就是空格，看着像数据缺失。"""
    doc = _doc(
        _table(
            _cell("部门", props='<w:vMerge w:val="restart"/>') + _cell("研发"),
            _cell("", props="<w:vMerge/>", blank=True) + _cell("杭州"),
        )
    )

    table = _table_of(doc)
    assert table.rows == (("部门", "研发"), ("部门", "杭州"))
    assert table.merged_ranges == ("r2c1",)


def test_rows_are_padded_to_the_declared_grid() -> None:
    """IR 要求全表同宽；`w:tblGrid` 是宽度基准，缺的格补空而不是丢行。"""
    doc = _doc(_table(_cell("只有一格"), grid=3))

    assert _table_of(doc).rows == (("只有一格", "", ""),)


def test_row_wider_than_the_grid_keeps_every_cell() -> None:
    """跨度过大导致列数超出声明：保字优先于保形，但要留下结构降级告警。"""
    span_two = '<w:gridSpan w:val="2"/>'
    doc = _doc(
        _table(
            _cell("甲", props=span_two) + _cell("乙", props=span_two),
            grid=2,
        )
    )

    table = _table_of(doc)
    assert table.rows == (("甲", "甲", "乙", "乙"),)
    assert ParseWarningCode.TABLE_NOT_RECOVERED in doc.warning_codes


def test_nested_table_text_is_not_lost() -> None:
    """单元格里的嵌套表不再拆成独立节点，但它的字必须随单元格进 IR。"""
    inner = _table(_cell("内层"), grid=1)
    cell_xml = f"<w:tc>{_para('外层')}{inner}</w:tc>"
    doc = _doc(f"<w:tbl><w:tblGrid><w:gridCol/></w:tblGrid><w:tr>{cell_xml}</w:tr></w:tbl>")

    table = _table_of(doc)
    assert "外层" in table.rows[0][0]
    assert "内层" in table.rows[0][0]
    assert ParseWarningCode.TABLE_NOT_RECOVERED in doc.warning_codes


def test_fully_blank_table_row_is_skipped_and_counted() -> None:
    doc = _doc(
        _table(
            _cell("有值"),
            _cell("", blank=True),
            grid=1,
        )
    )

    assert _table_of(doc).rows == (("有值",),)
    assert ParseWarningCode.EMPTY_BLOCK_SKIPPED in doc.warning_codes


# --- 表内一致性（行宽、合并坐标、表头错位）------------------------------------------


def test_ragged_rows_are_aligned_across_the_whole_table() -> None:
    """一行超出 `w:tblGrid` 时，宽度是**全表**的属性，不能按行各算各的。

    各算各的会让 `Table` 拿到 `[2, 3]` 的列数而抛裸 `ValueError`——那是用户文件的形状问题，
    落到 HTTP 层却是 500（`core/errors.py` 只把 `AppError` 映射成 4xx）。
    """
    doc = _doc(
        _table(
            _cell("甲") + _cell("乙") + _cell("丙"),
            _cell("a") + _cell("b"),
            grid=2,
        )
    )

    table = _table_of(doc)
    assert table.rows == (("甲", "乙", "丙"), ("a", "b", ""))
    assert ParseWarningCode.TABLE_NOT_RECOVERED in doc.warning_codes


def test_gridspan_row_widens_the_rows_that_do_not_span() -> None:
    """首行两格各带 `gridSpan=2`（合计 4 列）时，普通两格行也要补到 4 列。"""
    span_two = '<w:gridSpan w:val="2"/>'
    doc = _doc(
        _table(
            _cell("甲", props=span_two) + _cell("乙", props=span_two),
            _cell("a") + _cell("b"),
            grid=2,
        )
    )

    assert _table_of(doc).rows == (
        ("甲", "甲", "乙", "乙"),
        ("a", "b", "", ""),
    )


def test_merged_ranges_count_the_kept_rows_not_the_xml_rows() -> None:
    """跳过空行后，`merged_ranges` 必须仍指向 IR 里的那一行。

    用 XML 行序会同时犯两个错：被回填的那格没人认领（下游当成真重复），
    而没合并的那一行被标成合并（`ir.py` 里这个字段存在的唯一理由就是区分两者）。
    """
    wide = '<w:gridSpan w:val="2"/>'
    merged_row = f"<w:tc><w:tcPr>{wide}</w:tcPr><w:p>{_run('整行合并一')}</w:p></w:tc>"
    second = f"<w:tc><w:tcPr>{wide}</w:tcPr><w:p>{_run('整行合并二')}</w:p></w:tc>"
    doc = _doc(
        _table(
            merged_row,
            _cell("", blank=True) + _cell("", blank=True),
            second,
            _cell("甲") + _cell("乙"),
        )
    )

    table = _table_of(doc)
    assert table.rows == (("整行合并一", "整行合并一"), ("整行合并二", "整行合并二"), ("甲", "乙"))
    assert table.merged_ranges == ("r1c1-c2", "r2c1-c2")


def test_vertical_merge_after_a_dropped_row_stays_inside_the_table() -> None:
    """`vMerge` 的延续行前面若有空行被跳过，坐标不能跑到表外去。"""
    doc = _doc(
        _table(
            _cell("A") + _cell("B"),
            _cell("", blank=True) + _cell("", blank=True),
            _cell("C", props='<w:vMerge w:val="restart"/>') + _cell("D"),
            _cell("", props="<w:vMerge/>", blank=True) + _cell("F"),
        )
    )

    table = _table_of(doc)
    assert table.rows == (("A", "B"), ("C", "D"), ("C", "F"))
    assert table.merged_ranges == ("r3c1",)
    row_numbers = [int(match) for match in re.findall(r"r(\d+)", " ".join(table.merged_ranges))]
    assert max(row_numbers) <= len(table.rows)


def test_table_with_no_text_at_all_produces_no_node_but_a_warning() -> None:
    """整表一行字都没有：不产出 `Table` 节点，但必须留下告警——静默少一张表正是本层要防的。

    零行（`<w:tbl/>`）与「有行但全空」都走这条出口，所以两种形状都要试一次。
    """
    blank = _table(_cell("", blank=True) + _cell("", blank=True))
    no_rows = "<w:tbl><w:tblGrid><w:gridCol/></w:tblGrid></w:tbl>"
    blank_rows = _doc(_para("正文") + blank)
    zero_rows = _doc(_para("正文") + no_rows)

    for doc in (blank_rows, zero_rows):
        assert node_kinds_in(doc.nodes) == (NodeKind.PARAGRAPH,)
        assert ParseWarningCode.TABLE_NOT_RECOVERED in doc.warning_codes


def test_header_declared_on_a_dropped_blank_row_is_not_inherited() -> None:
    """声明的表头行整行为空被跳过时，不能把第一行数据顶上去当表头。

    表头会被分块层当作列名重复进每个表格分块，标错比不标更坏——所以宁可没有表头。
    """
    doc = _doc(
        _table(
            _cell("", blank=True) + _cell("", blank=True),
            _cell("数据一") + _cell("数据二"),
            _cell("数据三") + _cell("数据四"),
            header=True,
        )
    )

    table = _table_of(doc)
    assert table.header is None
    assert table.rows == (("数据一", "数据二"), ("数据三", "数据四"))


# --- `w:outlineLvl` 的取值边界 -------------------------------------------------------


def _outline_para(text: str, level: int) -> str:
    return f'<w:p><w:pPr><w:outlineLvl w:val="{level}"/></w:pPr>{_run(text)}</w:p>'


def test_outline_level_nine_is_body_text_not_a_heading() -> None:
    """ECMA-376 的 `outlineLvl` 只有 0-8 是大纲级别，**9 是「正文」哨兵**。

    不筛掉 9 会把整段正文提成标题（`+1` 得 10 再被压到 6 级），并同时污染
    `heading_inferred` 与 `heading_level_clamped` 两个计数器。
    """
    doc = _doc(_outline_para("这是正文段落", 9))

    assert doc.nodes == (Paragraph(text="这是正文段落"),)
    assert doc.warning_codes == ()


def test_style_outline_level_nine_is_not_a_heading() -> None:
    """`TOCHeading` 在 `python-docx` 自带模板里就是 `outlineLvl=9`（本机实测枚举）：
    沿样式定义解析时同样不许把它变成标题。

    `outlineLvl` 必须包在 `w:pPr` 里——Word 就是这么写的，直接挂在 `w:style` 下不会被读到。
    """
    doc = _doc(
        _heading("目录", "TOCHeading"),
        styles=_style(
            "TOCHeading",
            name="TOC Heading",
            inner='<w:pPr><w:outlineLvl w:val="9"/></w:pPr>',
        ),
    )

    assert doc.nodes == (Paragraph(text="目录"),)
    assert doc.warning_codes == ()


def test_outline_levels_zero_through_eight_still_become_headings() -> None:
    """边界另一侧不能顺手改坏：0-8 仍是大纲级别，越过 IR 上限的压到 6 级并留告警。"""
    doc = _doc(_outline_para("七级大纲", 6) + _outline_para("九级大纲", 8))

    assert doc.nodes == (
        Heading(text="七级大纲", level=HEADING_LEVEL_MAX),
        Heading(text="九级大纲", level=HEADING_LEVEL_MAX),
    )
    assert ParseWarningCode.HEADING_LEVEL_CLAMPED in doc.warning_codes
    assert ParseWarningCode.HEADING_INFERRED in doc.warning_codes


def test_list_order_comes_from_the_numbering_definition() -> None:
    """`w:numFmt` 才是有序/无序的依据：decimal 是有序，bullet 不是。"""
    doc = _doc(_item("第一项", ilvl=0) + _item("子项", ilvl=1), numbering=_decimal_numbering())

    lists = [node for node in doc.nodes if isinstance(node, ListBlock)]
    assert [(node.depth, node.ordered, node.items) for node in lists] == [
        (1, True, ("第一项",)),
        (2, False, ("子项",)),
    ]


def test_numbering_can_come_from_the_paragraph_style() -> None:
    """Word 的列表样式把 numId 写在样式里，段落只写 ilvl（甚至都不写）。"""
    doc = _doc(
        '<w:p><w:pPr><w:pStyle w:val="li"/><w:numPr><w:ilvl w:val="0"/></w:numPr></w:pPr>'
        f"{_run('样式给的列表项')}</w:p>",
        styles=_style(
            "li",
            name="List Paragraph",
            inner='<w:pPr><w:numPr><w:numId w:val="9"/></w:numPr></w:pPr>',
        ),
        numbering=(
            '<w:abstractNum w:abstractNumId="3">'
            '<w:lvl w:ilvl="0"><w:numFmt w:val="lowerLetter"/></w:lvl></w:abstractNum>'
            '<w:num w:numId="9"><w:abstractNumId w:val="3"/></w:num>'
        ),
    )

    assert _list_of(doc) == ListBlock(items=("样式给的列表项",), ordered=True)


def test_unresolvable_numbering_definition_yields_an_unordered_list() -> None:
    """查不到 numFmt（部件缺失或 numId 对不上）时按无序：只影响前缀呈现，一个字都不会少。"""
    doc = _doc(_item("无编号定义的项", num_id="77"), numbering="")

    assert _list_of(doc) == ListBlock(items=("无编号定义的项",), ordered=False)


def test_consecutive_items_at_the_same_level_form_one_block() -> None:
    doc = _doc(
        "".join(_item(f"项 {index}") for index in (1, 2, 3)),
        numbering=_decimal_numbering(),
    )

    assert _list_of(doc).items == ("项 1", "项 2", "项 3")


def test_prose_between_list_items_breaks_the_block_and_keeps_order() -> None:
    doc = _doc(
        _item("第一项") + _para("中间说明") + _item("第二项"),
        numbering=_decimal_numbering(),
    )

    assert node_kinds_in(doc.nodes) == (NodeKind.LIST, NodeKind.PARAGRAPH, NodeKind.LIST)


def test_heading_between_list_items_breaks_the_block() -> None:
    doc = _doc(
        _item("第一项") + _heading("下一节", "Heading2") + _item("第二项"),
        numbering=_decimal_numbering(),
    )

    assert node_kinds_in(doc.nodes) == (NodeKind.LIST, NodeKind.HEADING, NodeKind.LIST)


def test_absurd_indent_depth_is_clamped_and_counted() -> None:
    """`ilvl` 规范上是 0-8，但病态文件会写更大的值：IR 会拒，所以在这里夹平并留痕。"""
    doc = _doc(_item("深到不合理的项", ilvl=14), numbering=_decimal_numbering())

    assert _list_of(doc).depth == LIST_DEPTH_MAX
    assert ParseWarningCode.LIST_DEPTH_CLAMPED in doc.warning_codes


def test_image_placeholder_keeps_only_the_replacement_text() -> None:
    """alt 取 `wp:docPr/@descr`；`@name` 是 Word 自动生成的「图片 3」，进 IR 只是噪声。"""
    doc = _doc(
        '<w:p><w:drawing><wp:inline><wp:docPr id="1" name="图片 3" descr="报销流程图"/>'
        "</wp:inline></w:drawing></w:p>"
    )

    node = doc.nodes[0]
    assert isinstance(node, ImagePlaceholder)
    assert node.alt == "报销流程图"
    assert node.reason is NoTextReason.UNSUPPORTED_OBJECT
    assert node.page is None


def test_image_without_replacement_text_still_produces_a_placeholder() -> None:
    doc = _doc(
        '<w:p><w:drawing><wp:inline><wp:docPr id="2" name="图片 2"/></wp:inline></w:drawing></w:p>'
    )

    node = doc.nodes[0]
    assert isinstance(node, ImagePlaceholder)
    assert node.alt is None


def test_embedded_object_paragraph_does_not_become_an_empty_paragraph() -> None:
    doc = _doc("<w:p><w:object><w:OLEObject/></w:object></w:p>")

    assert isinstance(doc.nodes[0], ImagePlaceholder)
    assert not any(isinstance(node, Paragraph) for node in doc.nodes)


def test_footnote_and_comment_references_are_counted_as_lost_content() -> None:
    """脚注正文在另一个部件里，批注是评论。P2 不跨部件取，但「少了这些」必须可查。"""
    doc = _doc(
        '<w:p><w:r><w:t>正文</w:t><w:footnoteReference w:id="2"/>'
        '<w:commentReference w:id="1"/></w:r></w:p>'
    )

    unsupported = [w for w in doc.warnings if w.code is ParseWarningCode.UNSUPPORTED_OBJECT]
    assert len(unsupported) == 2
    assert "脚注" in unsupported[0].detail
    assert "批注" in unsupported[1].detail


def test_section_break_paragraph_is_not_content() -> None:
    doc = _doc("<w:p><w:pPr><w:sectPr><w:pgSz/></w:sectPr></w:pPr></w:p>" + _para("真正文"))

    assert node_kinds_in(doc.nodes) == (NodeKind.PARAGRAPH,)
    assert doc.nodes[0] == Paragraph(text="真正文")


def test_blank_paragraphs_are_skipped_but_aggregated_once() -> None:
    """Word 文档里几十段空行很常见：逐段告警会让 IR 被同一条信息灌满。"""
    doc = _doc("<w:p/><w:p/><w:p/>" + _para("正文"))

    assert len(doc.nodes) == 1
    blank = [w for w in doc.warnings if w.code is ParseWarningCode.EMPTY_BLOCK_SKIPPED]
    assert len(blank) == 1
    assert "3" in blank[0].detail


def test_unknown_block_construct_names_the_construct_that_was_dropped() -> None:
    """只报「有 N 个构造没进 IR」不足以排查：得知道没进去的是哪一种。"""
    doc = _doc(_para("正文") + "<w:customXml/>")

    assert ParseWarningCode.UNSUPPORTED_OBJECT in doc.warning_codes
    assert "customXml" in " ".join(w.detail for w in doc.warnings)


def test_title_is_the_first_heading() -> None:
    doc = _doc(_heading("差旅报销制度", "Heading1") + _para("正文"))

    assert doc.title == "差旅报销制度"


def test_document_with_only_blank_content_is_not_a_successful_parse() -> None:
    with pytest.raises(EmptyParseError, match="DOCX"):
        _doc("<w:p><w:r><w:t>   </w:t></w:r></w:p>")


def test_parser_identity_is_recorded_with_the_rules_revision() -> None:
    """`parser_version` 尾部的 `-r` 是本模块规则的代次：改抽取口径就要 +1，否则 ir_sha256 不变、
    重解析筛不出来，全库继续用旧的漏字行为。"""
    doc = _doc(_para("正文"))

    assert doc.parser == DOCX_PARSER_ID
    assert doc.source_format is SourceFormat.DOCX
    assert doc.parser_version.endswith("-r2")


def test_unopenable_package_becomes_a_parse_failure_with_the_original_reason() -> None:
    """非 ZIP、坏 ZIP、缺主文档部件：都是「这个文件不行」，且要保留库给出的原因链。"""
    for raw in (b"not a zip at all", b"PK\x03\x04garbage"):
        with pytest.raises(ParseFailedError) as raised:
            parse_docx(raw)
        assert raised.value.__cause__ is not None

    no_document_part = io.BytesIO()
    with zipfile.ZipFile(no_document_part, "w") as archive:
        archive.writestr("hello.txt", "hi")
    with pytest.raises(ParseFailedError):
        parse_docx(no_document_part.getvalue())


def test_missing_definition_parts_read_as_empty_not_as_failure() -> None:
    """包里没有 styles.xml / numbering.xml 是合法文档：原语回空表，让上层按「无定义」走。

    这里直接调原语而不走 `parse_docx`：默认模板一定带这两个部件，公共路径造不出「整个缺失」。
    """
    bare = io.BytesIO()
    with zipfile.ZipFile(bare, "w") as archive:
        archive.writestr("word/document.xml", _document_xml(_para("只有正文")))
    payload = bare.getvalue()

    assert styles_of(payload) == {}
    assert numbering_of(payload) == {}


def test_corrupt_package_names_the_part_it_could_not_read() -> None:
    """`_read_part` 的损坏分支在 `parse_docx` 里走不到（`Document()` 先拒），所以直测原语。

    这条分支不是摆设：任何绕过 python-docx 直接喂字节的调用点，都要拿到「包损坏 + 部件名」，
    而不是一个裸的 `BadZipFile`。
    """
    with pytest.raises(ParseFailedError, match="包损坏"):
        styles_of(b"PK\x03\x04 truncated body")


def test_style_without_style_id_is_skipped_not_indexed() -> None:
    """缺 `w:styleId` 的样式跳过：不能因为一条残废定义就让整张映射表建不起来。"""
    doc = _doc(
        _heading("章节", "CustomH"),
        styles=(
            '<w:style w:type="paragraph"><w:name w:val="无 id"/></w:style>'
            + _style("CustomH", name="大标题", inner='<w:pPr><w:outlineLvl w:val="0"/></w:pPr>')
        ),
    )

    assert doc.nodes[0] == Heading(text="章节", level=1)


def test_non_numeric_outline_level_falls_back_to_paragraph() -> None:
    """`w:outlineLvl/@w:val` 不是数字时按「没有大纲级别」处理，而不是让整篇解析失败。"""
    doc = _doc('<w:p><w:pPr><w:outlineLvl w:val="auto"/></w:pPr>' + _run("不像标题") + "</w:p>")

    assert doc.nodes == (Paragraph(text="不像标题"),)


def test_malformed_numbering_entries_are_skipped() -> None:
    """numbering.xml 里缺键的条目逐条跳过：其余定义照常生效，列表项一个字都不能少。"""
    numbering = (
        '<w:abstractNum><w:lvl w:ilvl="0"><w:numFmt w:val="decimal"/></w:lvl></w:abstractNum>'
        '<w:abstractNum w:abstractNumId="0">'
        '<w:lvl><w:numFmt w:val="decimal"/></w:lvl>'
        '<w:lvl w:ilvl="1"/>'
        '<w:lvl w:ilvl="0"><w:numFmt w:val="bullet"/></w:lvl>'
        "</w:abstractNum>"
        '<w:num><w:abstractNumId w:val="0"/></w:num>'
        '<w:num w:numId="3"/>'
        '<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>'
    )

    doc = _doc(_item("项一", num_id="1") + _item("项二", num_id="9"), numbering=numbering)

    blocks = [node for node in doc.nodes if isinstance(node, ListBlock)]
    assert [item for block in blocks for item in block.items] == ["项一", "项二"]
    assert all(block.ordered is False for block in blocks)


def test_no_break_hyphen_is_kept_as_a_dash() -> None:
    """连字符标记本身不是文字，但丢了它「红-旗」就变成「红旗」，检索词就搜不到了。"""
    doc = _doc("<w:p><w:r><w:t>红</w:t><w:noBreakHyphen/><w:t>旗</w:t></w:r></w:p>")

    assert doc.nodes == (Paragraph(text="红-旗"),)


def test_vml_picture_title_becomes_the_alt() -> None:
    """老式 `w:pict` 没有 `wp:docPr`，说明文字挂在 `v:imagedata` 的 `alt` / `o:title` 上。"""
    doc = _doc(
        '<w:p><w:pict xmlns:v="urn:schemas-microsoft-com:vml"'
        ' xmlns:o="urn:schemas-microsoft-com:office:office">'
        '<v:imagedata o:title="手写签名"/></w:pict></w:p>'
    )

    node = doc.nodes[0]
    assert isinstance(node, ImagePlaceholder)
    assert node.alt == "手写签名"


def test_comment_node_in_body_is_named_instead_of_crashing() -> None:
    """注释节点的 `tag` 不是字符串：取本地名要给占位，否则一个批注就让整篇解析炸掉。"""
    doc = _doc("<!-- 上一版遗留 -->" + _para("正文"))

    assert doc.nodes == (Paragraph(text="正文"),)
    assert any("非元素节点" in warning.detail for warning in doc.warnings)


def test_document_written_by_the_library_round_trips() -> None:
    """写作 API 的真实产物也要能读回：证明手写夹具不是唯一走得通的路径。"""
    buffer = io.BytesIO()
    writer = Document()
    writer.add_heading("制度总则", level=1)
    writer.add_paragraph("本公司员工出差需提前申请。")
    table = writer.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "职级"
    table.cell(0, 1).text = "标准"
    writer.save(buffer)

    doc = parse_docx(buffer.getvalue())

    assert doc.nodes[0] == Heading(text="制度总则", level=1)
    assert doc.title == "制度总则"
    assert _table_of(doc).rows[0][0] == "职级"
    assert any("需提前申请" in node.text for node in doc.nodes if isinstance(node, Paragraph))


def test_registry_dispatches_docx_bytes_to_the_adapter() -> None:
    raw = _package(_para("从入口进来的正文"))

    assert detect_format(raw, file_name="制度.docx") is SourceFormat.DOCX
    doc = parse_document(
        raw,
        file_name="制度.docx",
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        limits=ParseLimits(),
    )

    assert doc.source_format is SourceFormat.DOCX
    assert doc.nodes[0] == Paragraph(text="从入口进来的正文")


def test_docx_disguised_as_pdf_is_refused_before_the_adapter_runs() -> None:
    raw = _package(_para("改了名"))

    with pytest.raises(UnsupportedFormatError):
        parse_document(raw, file_name="report.pdf", limits=ParseLimits())


def test_parsing_is_idempotent_and_round_trips() -> None:
    raw = _package(_heading("标题", "Heading1") + _item("项一"), numbering=_decimal_numbering())

    first = digest_document(parse_docx(raw))
    second = digest_document(parse_docx(raw))
    assert (first.sha256, first.content_sha256) == (second.sha256, second.content_sha256)
    assert first.size_bytes == len(first.payload)

    assert from_json_bytes(to_json_bytes(parse_docx(raw))) == parse_docx(raw)
