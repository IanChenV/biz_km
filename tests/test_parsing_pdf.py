"""PDF 适配器：文本层、有框线表格、扫描件检测与版式局限。

断言的出处是 2026-12-08 的离线探针（pdfplumber 0.11.11 / pdfminer.six 20260107 /
reportlab 5.1.3 实测）——版式与表格三轮；CID 字体一档另有 `/tmp/probe_pdf_cid*.py` 数份，
可复现的输出与两档失败形态记在 `pdf_samples.py: identity_font_pdf` 的 docstring 里，
不是对库行为的回忆。几条决定实现形状的真值：

- `extract_text_lines()` 每行带 `chars`，可按字号聚合；`top` 是**距页顶**的距离；
- 表格 bbox **内部**的行同样会出现在 `extract_text_lines()` 里 —— 不剔除，同一份文字就会既进
  `Table` 又进 `Paragraph`，检索里出现重复块；但剔除只能按**字符 + 非空单元格**判，按「整行 +
  bbox」判会连带吞掉伸出表格边界的半截正文（r3 之前就是后者，见 `straddling_line_page`）；
- 完整框线下的空格子给 `''`，**缺内框线**的合并格才给 `None` —— 两者可区分，
  所以 `merged_ranges` 只在 `None` 上落；
- 无框线的对齐列 `extract_tables()` 返回 `[]`（`text` 策略返回 `None`）：不硬造表格；
- 「只有横线」与「只有竖线」的版式也抽不出表格，而这类页在正文里极常见；
- 双栏版式会被逐行横向拼接（`'LEFT LINE ONE RIGHT LINE ONE'`）—— P2 不分栏，见下；
- 框线齐全但没写字的网格照样被 `find_tables()` 认成表（给 `[['',''],['','']]`）——空表要丢；
- 声明了 `/Title ()` 的件给空串而不是缺键，`untitled` / `anonymous` 则是 reportlab 的占位值；
- 坏输入统一抛 `PdfminerException`（伪 PDF 头、非 PDF、空串、截断件四类都是）；
- 无 `ToUnicode` 的 Identity-H 子集字体映射不到时，抽出来的是字面量 `(cid:N)`（文本非空、不抛）；
  而 reportlab 的 `STSong-Light` 也没有 `ToUnicode`，却因保留 `UniGB-UCS2-H` 引用抽出正常汉字——
  所以判据只能是占位符本身，不能是「字体是不是 CID 字体」。

**已知局限（用测试钉住行为，不假装能判定）**：无框线表格与多栏版式的结构在 P2 丢失，
文字一个不少。不给它发告警是因为没有可靠的触发条件——能画出网格线的页 pdfplumber 基本都
抽得出，抽不出的页与正文段落无法区分；发一条永不触发或大面积误报的告警，比不发更可害。
字形映射失败里也只钉得住可判的那一半：`(cid:N)` 占位符发 `glyph_not_mapped`；错位映射
（实测 GB1 排序下 CID 4664 / 5445 → 「综啐」）给出的是看着正常的汉字，本层判不出来，
这类件只能靠真实样本冒烟发现。
"""

from __future__ import annotations

import pytest

from kb.services.parsing.errors import EmptyParseError, ParseFailedError, ParseTooLargeError
from kb.services.parsing.ir import (
    Heading,
    ImagePlaceholder,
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
from kb.services.parsing.pdf import _span_of_run, parse_pdf
from kb.services.parsing.registry import parse_document
from kb.services.parsing.serialize import digest_document
from pdf_samples import (
    PAGE_HEIGHT,
    blank_page,
    bold_body_page,
    borderless_columns_page,
    build,
    chinese_page,
    empty_cell_table_page,
    empty_grid_page,
    heading_page,
    identity_font_pdf,
    image_only_page,
    line_into_table_page,
    lines_only_page,
    merged_grid,
    multi_heading_page,
    rect_only_page,
    ruled_separator_page,
    straddling_line_page,
    table_bottom_half,
    table_page,
    table_top_half,
    text_page,
    two_table_page,
)


def _doc(*pages: object, limits: ParseLimits | None = None) -> ParsedDocument:
    return parse_pdf(build(list(pages)), limits or ParseLimits())  # type: ignore[arg-type]


def _paragraphs(doc: ParsedDocument) -> tuple[str, ...]:
    return tuple(node.text for node in doc.nodes if isinstance(node, Paragraph))


def _tables(doc: ParsedDocument) -> tuple[Table, ...]:
    return tuple(node for node in doc.nodes if isinstance(node, Table))


# --- 页码与文档级 ----------------------------------------------------------------


def test_page_count_matches_real_pages_and_nodes_carry_both_pages() -> None:
    doc = _doc(text_page, chinese_page)

    assert doc.page_count == 2
    assert doc.source_format is SourceFormat.PDF
    # 页码从 1 开始：`Chunk.page_start` 无注释说明口径，偏移 1 页不会报错只会让引用页全错
    assert {node.page for node in doc.nodes if isinstance(node, Heading)} == {1, 2}


def test_all_blank_pages_raise_empty_parse_instead_of_a_successful_nothing() -> None:
    with pytest.raises(EmptyParseError, match="PDF"):
        _doc(blank_page, blank_page)


# --- 段落聚合与换行拼接 ------------------------------------------------------------


def test_body_lines_are_grouped_into_paragraphs_by_line_gap() -> None:
    """同段行距 13.0、跨段 54.0（实测）：按行距断段，而不是每个 PDF 行一个 Paragraph。"""
    doc = _doc(text_page)
    texts = _paragraphs(doc)

    assert texts[0].startswith("Employees must file expenses within 30 days.")
    assert "Receipts are required above 200 CNY." in texts[0]
    assert texts[1] == "Approval is required before booking."


def test_wrapped_latin_lines_join_with_a_space() -> None:
    """两句被排成两行时拼回句子必须有空格，否则检索词形被粘成 `days.Receipts`。"""
    doc = _doc(text_page)

    assert "30 days. Receipts" in _paragraphs(doc)[0]


def test_wrapped_cjk_lines_join_without_a_space() -> None:
    """中文换行拼接**不能**插空格：插了就把「发票」变成「发 票」这类错词。"""
    doc = _doc(chinese_page)
    body = [text for text in _paragraphs(doc) if "员工" in text]

    assert len(body) == 1
    assert body[0] == "员工须在三十日内提交报销单。超过二百元须提供发票。"


def test_footnote_smaller_than_body_is_kept_as_text() -> None:
    """8pt 脚注比正文还小，只能当正文，丢了就是一句没人知道的话。"""
    doc = _doc(text_page)

    assert "finance@example.com" in _paragraphs(doc)


# --- 标题推断 ---------------------------------------------------------------------


def test_larger_type_becomes_heading_and_is_flagged_as_inferred() -> None:
    doc = _doc(text_page)
    first = doc.nodes[0]

    assert isinstance(first, Heading)
    assert first.level == 1
    assert first.text == "Travel Policy"
    assert ParseWarningCode.HEADING_INFERRED in doc.warning_codes


def test_heading_levels_come_from_size_rank_not_absolute_size() -> None:
    """22/16/11 三档 → 1/2 级：绝对字号跨文档没有意义，只有同篇内的排名有意义。"""
    doc = _doc(multi_heading_page)
    headings = tuple(node for node in doc.nodes if isinstance(node, Heading))

    assert [node.level for node in headings] == [1, 2]
    assert [node.text for node in headings] == ["Chapter One", "Section 1.1"]


def test_seven_heading_sizes_clamp_the_deepest_at_level_six() -> None:
    """七档字号排名给到 7，超界的那档必须夹在 6 级**并留下告警**。

    静默夹住是这里最容易犯的错：目录少了一层而没人知道，用户看到的是「两个标题同级」，
    看不出那是降级来的。DOCX 侧同一口径（`test_parsing_docx.py:221`）。
    """
    sizes = (40, 36, 32, 28, 24, 20, 16)
    doc = _doc(*(heading_page(size) for size in sizes))

    levels = [node.level for node in doc.nodes if isinstance(node, Heading)]
    assert levels == [1, 2, 3, 4, 5, 6, 6]
    assert ParseWarningCode.HEADING_LEVEL_CLAMPED in doc.warning_codes


def test_bold_at_body_size_is_not_promoted_to_heading() -> None:
    """加粗但字号等于正文的行多是强调，判成标题会让章节面包屑凭空多一节。"""
    doc = _doc(bold_body_page)

    assert node_kinds_in(doc.nodes) == (
        NodeKind.HEADING,
        NodeKind.PARAGRAPH,
        NodeKind.PARAGRAPH,
    )
    assert isinstance(doc.nodes[2], Paragraph)
    assert doc.nodes[2].text == "Bold but body size"


def test_caption_above_a_table_is_not_promoted_to_heading() -> None:
    """12pt 表题相对 11pt 正文只差 9%，阈值放太近就会把每张表的表题升成章节。"""
    doc = _doc(table_page)

    assert all(node.node_kind is not NodeKind.HEADING for node in doc.nodes)


# --- 表格 ------------------------------------------------------------------------


def test_bordered_table_becomes_a_table_node() -> None:
    doc = _doc(table_page)
    tables = _tables(doc)

    assert len(tables) == 1
    assert tables[0].rows == (
        ("name", "dept", "city"),
        ("a", "rd", "hz"),
        ("b", "mkt", "bj"),
    )
    assert tables[0].page_start == 1 and tables[0].page_end == 1


def test_first_row_is_not_guessed_to_be_a_header() -> None:
    """PDF 没有「表头」标记，首行当表头是猜的；猜错会让分块层给每行加错前缀。"""
    assert _tables(_doc(table_page))[0].header is None


def test_table_rows_are_not_also_emitted_as_paragraphs() -> None:
    """实测表格内的行也在 `extract_text_lines()` 里：不按 bbox 排除就是重复入库。"""
    doc = _doc(table_page)
    joined = " ".join(_paragraphs(doc))

    assert "name dept city" not in joined
    assert "a rd hz" not in joined
    assert "Body text below the table." in joined
    assert "Caption above table" in joined


def test_text_outside_the_cells_survives_a_line_that_crosses_a_table() -> None:
    """与表格同一水平带的正文行不能整行消失（CRITICAL-6）。

    HEAD 上按「行 + 表格 bbox」排除：这一行的垂直中点落在表格带内，整行被当成表格内容剔除，
    而超出格子的半截又不在 `Table` 里——实测 IR 是 `Table((('name','dept'),('a','TAIL\\nrd')))`
    加一条无关正文，`"TAILTEXT" in str(doc.nodes)` 为 False 且零告警。
    """
    doc = _doc(straddling_line_page)
    joined = " ".join(_paragraphs(doc))

    assert "beyond the table edge" in joined
    assert "Body below the table." in joined


def test_a_line_running_into_the_table_keeps_its_outside_part() -> None:
    """镜像方向：正文从左外侧写进格子，格子外的前半截仍是正文。

    只修「右超出」不修「左伸入」的话，同一条排除规则在另一侧照旧整行吞字。
    """
    doc = _doc(line_into_table_page)

    assert "LEFTNOTE" in " ".join(_paragraphs(doc))


def test_straddling_text_is_neither_lost_nor_counted_twice() -> None:
    """字符守恒：落在格子里的那截归 `Table`，落在格子外的归 `Paragraph`，两边都不许多。

    断言按「出现次数」而不是按完整串写：哪些字符的中点越过了单元格边界取决于字体度量，
    钉死前缀会让用例随 pdfminer 版本漂移；`TAIL` 在表格里必然出现一次，正文里再出现一次
    就是重复入库。
    """
    doc = _doc(straddling_line_page)
    paragraphs = " ".join(_paragraphs(doc))
    cells = " ".join(cell for table in _tables(doc) for row in table.rows for cell in row)

    assert "TAIL" in cells
    assert paragraphs.count("TAIL") == 0
    assert (paragraphs + cells).count("rd") == 1


def test_the_fragment_of_a_straddling_line_keeps_the_reading_order() -> None:
    """残片排在本表之后：表格的首行在这行上面，把残片提到表前就是打乱阅读顺序。"""
    doc = _doc(straddling_line_page)

    assert [type(node).__name__ for node in doc.nodes] == ["Table", "Paragraph", "Paragraph"]


def test_a_whitespace_only_fragment_produces_no_paragraph() -> None:
    """被表格切剩下的残片若只剩空白，不成段：`Paragraph(' ')` 有 `char_count` 却答不出任何问题。

    白盒调用私有函数是有意为之：reportlab 用字距（不是空格字形）表达词间空隙，写不出「格子外
    只有一个空格字符」的件（实测 `drawString` 的 `chars` 里没有空格对象），这种字符形态只能
    直接喂给函数。判据本身是真值：`utils.extract_text` 对单个空格字符返回 `''`（实测）。
    """

    def _char(text: str) -> dict[str, object]:
        return {
            "text": text,
            "x0": 300.0,
            "x1": 306.0,
            "top": 130.0,
            "bottom": 141.0,
            "size": 11.0,
            "upright": True,
            "doctop": 130.0,
            "y0": PAGE_HEIGHT - 141.0,
            "y1": PAGE_HEIGHT - 130.0,
            "adv": 6.0,
        }

    assert _span_of_run([_char(" ")]) is None
    assert _span_of_run(()) is None
    assert _span_of_run([_char("x")]).text == "x"  # type: ignore[union-attr]


def test_merged_cells_are_backfilled_and_recorded() -> None:
    """跨列合并的值回填到整个区域（与 DOCX/XLSX 同一口径），并留下 `merged_ranges`。

    回填而不是留空：合并格的语义就是「这个值管着这几列」，留空会让「跨三列的部门」在检索里
    变成后两列没部门。回填必然带来重复，所以区域要记下来——否则「真的重复」与「回填」不可区分。
    """
    doc = _doc(merged_grid)
    table = _tables(doc)[0]

    assert table.rows[1] == ("merged-wide", "merged-wide", "merged-wide")
    assert table.merged_ranges == ("r2c1-c3",)
    assert ParseWarningCode.MERGED_CELL_FILLED in doc.warning_codes


def test_empty_cell_is_not_recorded_as_merged() -> None:
    """完整框线下的空格子给 ''（实测），与合并格的 None 不同，不能一起算进 merged_ranges。"""
    table = _tables(_doc(empty_cell_table_page))[0]

    assert table.rows[1] == ("b1", "", "b3")
    assert table.merged_ranges == ()


def test_a_page_whose_only_text_is_a_table_is_not_waiting_for_ocr() -> None:
    """整页只有一张合并格表格：正文行被单元格全部认领，但这一页**有**文字层。

    钉的是剔除口径的副作用——按「过滤后的正文行是否为空」判扫描页，表格占满整页的版式
    （表单、目录）会既出 `Table` 又出 `ImagePlaceholder`，并被后台排进 OCR 队列。
    """
    doc = _doc(merged_grid)

    assert _tables(doc) != ()
    assert ParseWarningCode.SCANNED_PAGE not in doc.warning_codes
    assert doc.pages_without_text() == ()


def test_ruled_grid_without_any_text_does_not_become_a_table() -> None:
    """框线齐全、一个字符没写的网格照样被认成表（实测 `[['',''],['','']]`）。

    留着它就是一张零内容的表进检索：分块层会给它算 `char_count=0`，占一个块位却答不出任何
    问题。这类页在模板/表单类 PDF 里常见。
    """
    doc = _doc(empty_grid_page, text_page)

    assert _tables(doc) == ()
    assert doc.page_count == 2
    assert all(node.page != 1 for node in doc.nodes)
    assert ParseWarningCode.EMPTY_BLOCK_SKIPPED in doc.warning_codes
    # 不进 `pages_without_text()`：那个口径是「有图像却没文字层」（`ir.py:417`），
    # 把只有框线的页算进去会让后台把表单页报成「待 OCR」
    assert doc.pages_without_text() == ()


def test_two_tables_on_one_page_keep_visual_order() -> None:
    doc = _doc(two_table_page)
    tables = _tables(doc)

    assert len(tables) == 2
    assert tables[0].rows[0][0] == "t1a"
    assert tables[1].rows[0][0] == "t2a"
    assert "between tables" in " ".join(_paragraphs(doc))


def test_table_split_across_pages_stays_two_tables() -> None:
    """实测 pdfplumber 每页各给一张表。跨页合并要猜续表关系，P2 不猜。"""
    doc = _doc(table_top_half, table_bottom_half)

    assert doc.page_count == 2
    assert [(table.page_start, table.page_end) for table in _tables(doc)] == [(1, 1), (2, 2)]


def test_borderless_aligned_columns_stay_text() -> None:
    """无框线表格抽不出（实测返回 []）。这里钉的是「不硬造」，不是「已支持」。"""
    doc = _doc(borderless_columns_page)

    assert _tables(doc) == ()
    assert any("name dept city" in text for text in _paragraphs(doc))


def test_horizontal_rules_do_not_become_a_table_or_a_warning() -> None:
    """段落间的分隔线不是表格；把它报成「表格没还原」会让每篇带横线的文档都在误报。"""
    doc = _doc(ruled_separator_page)

    assert _tables(doc) == ()
    assert ParseWarningCode.TABLE_NOT_RECOVERED not in doc.warning_codes


# --- 无文本层 ---------------------------------------------------------------------


def test_image_only_page_becomes_a_placeholder_with_a_scanned_warning() -> None:
    doc = _doc(image_only_page, text_page)
    first = doc.nodes[0]

    assert isinstance(first, ImagePlaceholder)
    assert first.page == 1
    assert first.reason is NoTextReason.NO_TEXT_LAYER
    assert ParseWarningCode.SCANNED_PAGE in doc.warning_codes


def test_rect_only_page_counts_as_no_text_layer() -> None:
    """整页一个填充矩形、零字符（扫描件的另一种形态）也要留占位，不能静默失踪。"""
    doc = _doc(rect_only_page, text_page)

    assert isinstance(doc.nodes[0], ImagePlaceholder)
    assert doc.pages_without_text() == (1,)


def test_lines_only_page_yields_no_placeholder() -> None:
    """只有几条横线、没有图也没有矩形的页是版式装饰，不是扫描页。"""
    doc = _doc(lines_only_page, text_page)

    assert not any(isinstance(node, ImagePlaceholder) for node in doc.nodes)
    assert doc.pages_without_text() == ()


def test_blank_page_has_no_node_but_still_counts_as_a_page() -> None:
    doc = _doc(blank_page, text_page)

    assert doc.page_count == 2
    assert not any(isinstance(node, ImagePlaceholder) for node in doc.nodes)


def test_fully_scanned_document_is_not_an_empty_parse_failure() -> None:
    """全扫描件有明确的失败原因，属「解析成功但内容不可检索」，不是空文档。"""
    doc = _doc(image_only_page)

    assert len(doc.nodes) == 1
    assert doc.pages_without_text() == (1,)


# --- 字形映射失败（无 ToUnicode 的 CID 字体）---------------------------------------


def test_cid_literals_are_kept_verbatim_but_reported() -> None:
    """映射不到的 CID 会变成字面量 `(cid:N)`（实测），不抛异常也不留痕。

    留着原文而不是删掉：删了就得到一段缺字的正文，比看得见占位符更难排查。真正要做的是
    **让它可数**——否则一份中文全是 CID 的件会被当成「解析成功」进索引。
    """
    doc = parse_pdf(identity_font_pdf([40000, 40001, 40002]), ParseLimits())

    assert _paragraphs(doc) == ("(cid:40000)(cid:40001)(cid:40002)",)
    hits = [
        warning for warning in doc.warnings if warning.code is ParseWarningCode.GLYPH_NOT_MAPPED
    ]
    assert len(hits) == 1
    assert hits[0].detail.startswith("3 处")


def test_glyph_warning_aggregates_instead_of_one_per_occurrence() -> None:
    """逐处告警会让一份满篇占位符的件产出上百条同样记录，与其余聚合口径一致。"""
    doc = parse_pdf(identity_font_pdf(list(range(1, 10))), ParseLimits())

    hits = [
        warning for warning in doc.warnings if warning.code is ParseWarningCode.GLYPH_NOT_MAPPED
    ]
    assert len(hits) == 1
    assert hits[0].detail.startswith("9 处")


def test_readable_chinese_cmap_does_not_trigger_the_glyph_warning() -> None:
    """`chinese_page` 用 STSong-Light，没有 ToUnicode 但 CMap 可反查，抽出的是正常汉字。

    这条是误报闸门：判据只能是「进 IR 的文本里有 `(cid:` 字面量」，不能是「字体是 CID 字体」。
    """
    doc = _doc(chinese_page, text_page)

    assert ParseWarningCode.GLYPH_NOT_MAPPED not in doc.warning_codes
    headings = [node.text for node in doc.nodes if isinstance(node, Heading)]
    assert headings[0] == "差旅报销制度"
    assert any("员工须在三十日内提交报销单。" in text for text in _paragraphs(doc))


# --- 上限与坏输入 ------------------------------------------------------------------


def test_page_limit_comes_from_the_passed_limits_not_a_constant() -> None:
    raw = build([text_page, chinese_page])

    with pytest.raises(ParseTooLargeError) as excinfo:
        parse_pdf(raw, ParseLimits(pdf_max_pages=1))

    assert excinfo.value.detail["page_count"] == 2
    assert excinfo.value.detail["limit_pages"] == 1
    assert parse_pdf(raw, ParseLimits()).page_count == 2


@pytest.mark.parametrize(
    "payload",
    [b"%PDF-1.7\nnot really a pdf", b"hello world", b"", b"PDF-1.4 no header marker"],
)
def test_broken_pdf_is_wrapped_as_parse_failed(payload: bytes) -> None:
    """实测四类坏输入都抛 `PdfminerException`：包成本层错误并留住类型名，不裸抛。"""
    with pytest.raises(ParseFailedError) as excinfo:
        parse_pdf(payload, ParseLimits())

    assert excinfo.value.detail["type"] == "PdfminerException"


# --- 元数据与身份 ------------------------------------------------------------------


def test_placeholder_metadata_does_not_become_the_document_title() -> None:
    """reportlab 默认写 `Title='untitled'`。不判掉就会把 "untitled" 当成标题进章节面包屑。"""
    assert _doc(text_page).title is None


def test_declared_but_empty_title_is_not_a_title() -> None:
    """实测有些导出器写 `/Title ()`：拿到的是空串而不是缺键。

    空串若被当成「有标题」，`ir.title` 就是 `''`——上层 `if doc.title is not None` 会真的去
    渲染一个空标题，比干脆没有更难查。
    """
    assert parse_pdf(build([text_page], title=""), ParseLimits()).title is None


def test_declared_title_is_kept() -> None:
    doc = parse_pdf(build([text_page], title="差旅报销制度", author="行政部"), ParseLimits())

    assert doc.title == "差旅报销制度"


def test_chinese_cid_text_is_extracted_verbatim() -> None:
    doc = _doc(chinese_page)
    first = doc.nodes[0]

    assert isinstance(first, Heading)
    assert first.text == "差旅报销制度"
    assert any("超过二百元须提供发票。" in text for text in _paragraphs(doc))


def test_ir_digest_is_stable_across_parses() -> None:
    raw = build([text_page, table_page, image_only_page])

    first = digest_document(parse_pdf(raw, ParseLimits()))
    second = digest_document(parse_pdf(raw, ParseLimits()))

    assert first.sha256 == second.sha256
    assert first.content_sha256 == second.content_sha256
    assert first.payload == second.payload


def test_parser_identity_is_the_library_name_plus_rules_revision() -> None:
    """钉住 `parser_version` 的构造：库版本 + 本模块规则代次。

    r2 = 新增 `glyph_not_mapped` 告警；r3 = 表格正文的剔除改成按字符 + 非空单元格。这一位是
    **故意**要抬的：抬了以后所有 PDF 的 `ir_sha256` 都会变并被筛成「需重解析」（`parser_version`
    在 canonical JSON 里），所以改抽取口径时必须显式动这里，不能顺手改完就走。
    """
    doc = _doc(text_page)

    assert doc.parser == "pdfplumber"
    assert doc.parser_version.endswith("-r3")
    assert doc.char_count > 0


def test_registry_dispatches_pdf_bytes_to_the_adapter() -> None:
    raw = build([text_page])

    doc = parse_document(raw, file_name="制度.pdf", limits=ParseLimits())

    assert doc.source_format is SourceFormat.PDF
    assert doc.parser == "pdfplumber"
