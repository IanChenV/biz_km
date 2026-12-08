r"""XLSX → IR。

断言的重心不是「能读出格子的值」，而是三件容易写错且写错就静默的事：

1. **回填顺序必须确定**。`ws.merged_cells.ranges` 实测是 `builtins.set`（不可下标），
   不排序就直接展开，`merged_ranges` 的次序随进程哈希变，`ir_sha256` 也就不可复现——
   而幂等的摘要正是 P3「内容没变就跳过重算」的唯一依据。
2. **上限拦截的依据是扫描进度，不是 `<dimension>`**。实测「只设格式不赋值」会把
   max_row 撑到 50、把只读模式的 max_col 撑到 26。用 max_row 早退会误拒整张表，
   完全不拦又会为一张撑满格式的百万行表分配内存，所以边扫边按已扫行数判上限。
3. **公式要按 `data_type` 认，不按 `value.startswith("=")` 猜**。写成文本的 `=1+1`
   读回是 `data_type='s'`（实测），若按前缀猜就会被当成缺缓存值的公式。

值格式的口径全部来自本机 openpyxl 3.1.5 实测：`500.0` 读回 `int 500`、`dt.date` 读回
带午夜的 `datetime`、`dt.timedelta` 读回仍是 `timedelta`、百分比格存的是 `0.5` 而不是 `50%`、
空串与空格子都读回 `None`。真实 Excel/WPS 产出的文件（共享字符串、复杂 dimension、自定义数字
格式）属未验证。
"""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest

from kb.services.parsing.errors import EmptyParseError, ParseFailedError, ParseTooLargeError
from kb.services.parsing.ir import Heading, Paragraph, ParsedDocument, ParseWarningCode, Table
from kb.services.parsing.limits import ParseLimits
from kb.services.parsing.registry import parse_document
from kb.services.parsing.serialize import digest_document, normalized_text
from kb.services.parsing.xlsx import _render, parse_xlsx  # 白盒：类型分派表本身是被测对象
from xlsx_samples import (
    Sheet,
    blocky,
    build,
    dates,
    durations,
    formula_grid,
    hidden_ledger,
    ledger,
    merged,
    numbers,
    offset_grid,
    padded_grid,
    single_value,
    spacer_grid,
    tall,
    text_cells,
    truncate,
    wide,
    with_cached_formula,
    with_extra_cells,
    without_sheets,
)


def _doc(*sheets: Sheet, limits: ParseLimits | None = None) -> ParsedDocument:
    return parse_xlsx(build(*sheets), limits if limits is not None else ParseLimits())


def _tables(document: ParsedDocument) -> tuple[Table, ...]:
    return tuple(node for node in document.nodes if isinstance(node, Table))


def _headings(document: ParsedDocument) -> tuple[Heading, ...]:
    return tuple(node for node in document.nodes if isinstance(node, Heading))


def _only_table(document: ParsedDocument) -> Table:
    tables = _tables(document)
    assert len(tables) == 1, f"期望一张表，实际 {len(tables)}"
    return tables[0]


# ------------------------------------------------------------------ 结构与契约


def test_registry_dispatches_xlsx_bytes_to_the_adapter() -> None:
    doc = parse_document(
        build(Sheet("报销标准", blocky)), file_name="台账.xlsx", limits=ParseLimits()
    )

    assert isinstance(doc, ParsedDocument)
    assert doc.parser == "openpyxl"


def test_each_sheet_becomes_one_heading_and_one_table() -> None:
    doc = _doc(Sheet("甲表", blocky), Sheet("乙表", single_value))

    assert [node.text for node in _headings(doc)] == ["甲表", "乙表"]
    assert len(_tables(doc)) == 2
    assert all(node.level == 1 for node in _headings(doc))


def test_sheet_order_is_document_order() -> None:
    """`wb.worksheets` 的顺序就是文件里的 sheet 顺序（实测 move_sheet 之后仍保持）。"""
    doc = _doc(Sheet("第三", blocky), Sheet("第一", blocky), Sheet("第二", blocky))

    assert [node.text for node in _headings(doc)][:3] == ["第三", "第一", "第二"]


def test_document_title_is_the_first_sheet_name() -> None:
    assert _doc(Sheet("报销标准", blocky)).title == "报销标准"


def test_document_title_skips_hidden_and_blank_sheets() -> None:
    """标题取「第一个进了 IR 的」表名，不是 `worksheets[0]` 的表名。

    企业台账的第一张表常是隐藏的参数表或一张空封面：拿它当标题，文档在后台显示成一个检索里
    根本不存在的名子，而那份名子还进了 `DocumentVersion` 的可读字段。
    """
    doc = _doc(
        Sheet("参数", hidden_ledger, state="hidden"),
        Sheet("封面"),
        Sheet("台账", blocky),
    )

    assert doc.title == "台账"
    assert [node.text for node in _headings(doc)] == ["台账"]


def test_parser_version_carries_the_library_version() -> None:
    import openpyxl

    doc = _doc(Sheet("表", blocky))

    assert doc.parser_version.startswith(f"{openpyxl.__version__}-r")


def test_xlsx_has_no_pages_anywhere() -> None:
    """工作簿没有「页」这个量。硬猜页码会让引用页码整体偏移且不报错。"""
    doc = _doc(Sheet("表", ledger))

    assert doc.page_count is None
    assert all(node.page_start is None and node.page_end is None for node in _tables(doc))
    assert all(getattr(node, "page", None) is None for node in doc.nodes)


def test_no_node_is_a_paragraph_for_a_scalar_sheet() -> None:
    """一列的表也按表输出：分块层只需要一个稳定的形状，不需要猜「这算不算表」。"""
    doc = _doc(Sheet("表", tall(4)))

    assert _tables(doc)
    assert not [node for node in doc.nodes if isinstance(node, Paragraph)]


def test_header_row_is_not_guessed() -> None:
    """Excel 没有 Word 那样的「首行标题」声明；猜错会让一条数据当列名重复进每个块。"""
    table = _only_table(_doc(Sheet("表", blocky)))

    assert table.header is None


def test_parsing_twice_is_bit_identical() -> None:
    raw = build(Sheet("表", ledger), Sheet("合并", merged("A1", "A1:B3")))

    first = digest_document(parse_xlsx(raw, ParseLimits()))
    second = digest_document(parse_xlsx(raw, ParseLimits()))

    assert first.sha256 == second.sha256
    assert first.content_sha256 == second.content_sha256


# ---------------------------------------------------------------------- 值格式


def test_ledger_grid_snapshot() -> None:
    """一张典型表的逐格快照：口径集中在这条断言上，改动必须是有意的。"""
    doc = _doc(Sheet("报销标准", ledger))

    assert _only_table(doc).rows == (
        ("职级", "上限", "备注"),
        ("P5", "300", "含夜间"),
        ("P6", "500", ""),
        ("整行合并的说明", "整行合并的说明", "整行合并的说明"),
        ("=B2+B3", "", ""),
        ("第一行\n第二行", "", "TRUE"),
        ("00123", "", ""),
        ("两侧有空格", "", ""),
    )


def test_integer_valued_float_loses_the_dot() -> None:
    """500.0 读回是 int 500（实测），所以不需要额外分支就能避开「300.0」这种脏文本。"""
    doc = _doc(Sheet("表", lambda ws: ws.__setitem__("A1", 500.0)))

    assert _only_table(doc).rows == (("500",),)


def test_long_tail_float_keeps_the_round_trip_repr() -> None:
    doc = _doc(Sheet("表", numbers))
    rows = _only_table(doc).rows

    assert rows[3] == ("0.3333333333333333",)
    assert rows[4] == ("1e+20",)


def test_display_format_is_not_reconstructed() -> None:
    """百分比格存的是 0.5，显示才是 50.00%：还原显示格式需要一套格式引擎，P2 不做。"""
    rows = _only_table(_doc(Sheet("表", numbers))).rows

    assert rows[0] == ("0.5",)
    assert rows[1] == ("1234.5",)


def test_date_without_time_does_not_gain_a_fake_midnight() -> None:
    """实测 `dt.date` 读回是 `datetime(..., 0, 0)`；直接 str() 会写出「2026-01-02 00:00:00」。"""
    rows = _only_table(_doc(Sheet("表", dates))).rows

    assert rows[0] == ("2026-01-02",)
    assert rows[2] == ("2026-05-06",)


def test_datetime_with_time_keeps_it() -> None:
    assert _only_table(_doc(Sheet("表", dates))).rows[1] == ("2026-03-04 05:06:07",)


def test_time_only_cell_renders_as_clock_time() -> None:
    assert _only_table(_doc(Sheet("表", dates))).rows[3] == ("06:07:08",)


def test_booleans_render_the_way_excel_shows_them() -> None:
    doc = _doc(Sheet("表", lambda ws: ws.__setitem__("A1", True)))

    assert _only_table(doc).rows == (("TRUE",),)


def test_duration_cell_is_not_rendered_as_empty() -> None:
    """时长格读回是 `timedelta` 对象（实测 `data_type='d'`、格式 `[hh]:mm:ss`）。

    少这一分支它就落到「认不出的类型给空串」上——一格有值的数据静默消失，告警里也看不见。
    输出沿用 `str()`，因此 1 天 2 秒写成 `1 day, 0:00:02` 而不是 Excel 显示的 `24:00:02`；
    还原显示格式与百分比那条同源，属显示引擎的活，P2 不做。
    """
    rows = _only_table(_doc(Sheet("工时", durations))).rows

    assert rows == (("1 day, 0:00:02",), ("3:20:00",))


def test_whitespace_is_trimmed_but_inner_newline_survives() -> None:
    rows = _only_table(_doc(Sheet("表", text_cells))).rows

    assert rows[0] == ("两侧有空格",)
    assert rows[1] == ("行一\n行二",)


def test_blank_cell_and_empty_string_are_the_same_cell() -> None:
    """实测 `ws['B6'] = ''` 读回 `None`：文件里就没有这个区别，不要造出两种空格。"""
    table = _only_table(_doc(Sheet("表", ledger)))

    assert table.rows[5][1] == ""


def test_error_value_passes_through_without_inventing_a_value() -> None:
    """错误值原样带出（实测 `t="e"` 读回 `'#DIV/0!'`，`data_type='e'`），不当成 0 也不置空。"""
    raw = with_extra_cells(build(Sheet("表", blocky)), 2, '<c r="A2" t="e"><v>#DIV/0!</v></c>')

    doc = parse_xlsx(raw, ParseLimits())

    assert _only_table(doc).rows[1] == ("#DIV/0!", "")


def test_render_covers_every_branch_of_the_type_dispatch() -> None:
    """白盒打点 `_render` 的每一条分支。

    其中几条在本项目的夹具里到不了：实测 openpyxl 把 `dt.date` 读回成带午夜的 `datetime`，
    所以走的是 datetime 那条，`date` 分支只有直接调用才打得到。仍然钉住，是因为换库或换版本
    后读回可能直接给 `date`——那时输出形状必须不变。**这不等于真实 Excel 文件已验证。**
    """
    assert _render(None) == ""
    assert _render(True) == "TRUE"
    assert _render(False) == "FALSE"
    assert _render(dt.date(2026, 1, 2)) == "2026-01-02"
    assert _render(dt.time(6, 7, 8)) == "06:07:08"
    assert _render(dt.timedelta(hours=3, minutes=20)) == "3:20:00"
    assert _render("  文本  ") == "文本"
    assert _render(500.0) == "500"
    assert _render(1 / 3) == "0.3333333333333333"
    assert _render(7) == "7"
    assert _render(object()) == ""


# ------------------------------------------------------------------ 合并单元格


def test_horizontal_merge_fills_the_span_and_records_the_region() -> None:
    table = _only_table(_doc(Sheet("表", ledger)))

    assert table.rows[3] == ("整行合并的说明",) * 3
    assert "r4c1-c3" in table.merged_ranges


def test_two_dimensional_merge_fills_every_covered_cell() -> None:
    """实测 A1:B3 只有左上角有值，其余格是 None：不回填就是 5 个空格子。"""
    table = _only_table(_doc(Sheet("表", merged("A1", "A1:B3", "左上"))))

    assert table.rows == (("左上", "左上"), ("左上", "左上"), ("左上", "左上"))
    assert table.merged_ranges == ("r1c1-c2", "r2c1-c2", "r3c1-c2")


def test_single_column_merge_uses_the_continuation_spelling() -> None:
    """与 `docx.py` 同一套写法：跨度为 1 时是 `r3c2`，表示「上面那格的纵向延续」。"""
    table = _only_table(_doc(Sheet("表", merged("A1", "A1:A3", "纵向"))))

    assert table.merged_ranges == ("r2c1", "r3c1")


def test_regions_from_several_merges_come_out_in_grid_order() -> None:
    """`merged_cells.ranges` 是 set，不排序就展开 → 区域序随进程哈希漂，摘要不可复现。

    期望里只有「被盖住的格」：D4:D5 的锚点行自身不记（它本来就装着值），所以没有 `r4c4`；
    纵向延续写成单列形式 `r5c4`，与 `docx.py` 同一套拼法。
    """

    def fill(ws: Any) -> None:
        ws["A1"] = "甲"
        ws["B2"] = "乙"
        ws["D4"] = "丙"
        ws.merge_cells("D4:D5")
        ws.merge_cells("B2:C2")
        ws.merge_cells("A1:B3")

    table = _only_table(_doc(Sheet("表", fill)))

    assert table.merged_ranges == (
        "r1c1-c2",
        "r2c1-c2",
        "r2c2-c3",
        "r3c1-c2",
        "r5c4",
    )
    # 第 5 行本身是空的，但被 D4:D5 盖住 → 不能被裁掉，否则 merged_ranges 指到一个不存在的行
    assert len(table.rows) == 5
    assert all(len(row) == 4 for row in table.rows)


def test_merge_with_empty_anchor_records_nothing() -> None:
    """左上角本来就是空：没有值被回填，记进 merged_ranges 只会误导排查。"""

    def fill(ws: Any) -> None:
        ws["A1"] = "值"
        ws.merge_cells("B2:C3")

    doc = _doc(Sheet("表", fill))

    assert _only_table(doc).rows == (("值",),)
    assert _only_table(doc).merged_ranges == ()
    assert ParseWarningCode.MERGED_CELL_FILLED not in doc.warning_codes


def test_merge_fill_is_reported_once_not_per_cell() -> None:
    doc = _doc(Sheet("表", ledger))

    assert ParseWarningCode.MERGED_CELL_FILLED in doc.warning_codes
    assert sum(1 for w in doc.warnings if w.code is ParseWarningCode.MERGED_CELL_FILLED) == 1


# ------------------------------------------------------------------------ 公式


def test_formula_without_cached_value_falls_back_to_the_formula_text() -> None:
    """openpyxl 自写的文件没有缓存值（实测 `data_only=True` 给 None）。留公式串比留空格子
    更可查：分块层与后台都能看出「这格是算出来的」。"""
    doc = _doc(Sheet("表", formula_grid))

    assert _only_table(doc).rows[1] == ("=SUM(B1:B2)", "2")
    assert ParseWarningCode.FORMULA_VALUE_MISSING in doc.warning_codes


def test_formula_with_cached_value_uses_the_number() -> None:
    """注入 `<v>` 后 `data_only=True` 读到 800（实测）：有缓存值就用值，不用公式串。

    故意让缓存值（800）与真实求和结果（3）不相等：本层**不解释公式**，只转抄文件里存的值。
    若哪天有人加个公式求值器，这条会红——那需要一个单独的评审理由。
    """
    doc = parse_xlsx(with_cached_formula(build(Sheet("表", formula_grid))), ParseLimits())

    assert _only_table(doc).rows[1][0] == "800"
    assert ParseWarningCode.FORMULA_VALUE_MISSING not in doc.warning_codes


def test_array_formula_never_leaks_a_python_repr() -> None:
    """数组公式的 value 是 `ArrayFormula` **对象**，`str()` 带内存地址（实测）。

    不取 `.text` 会把 `<openpyxl...ArrayFormula object at 0x7f...>` 写进 IR：既是垃圾正文，
    又让同一份文件两次解析得到不同的 `ir_sha256`——而幂等摘要是 P3 跳过重算的唯一依据。
    前导 `=` 不用自己补：实测 openpyxl 读回时已经把 `.text` 变成 `=SUM(B1:B2)`，与普通公式
    同一个形状（探针 /tmp/probe_xlsx3.py）。
    """
    raw = with_extra_cells(
        build(Sheet("表", blocky)),
        2,
        '<c r="A2"><f t="array" ref="A2:B2">SUM(B1:B2)</f></c>',
    )

    doc = parse_xlsx(raw, ParseLimits())
    table = _only_table(doc)

    assert table.rows[1][0] == "=SUM(B1:B2)"
    assert "object at 0x" not in normalized_text(doc)
    assert ParseWarningCode.FORMULA_VALUE_MISSING in doc.warning_codes
    assert digest_document(doc).sha256 == digest_document(parse_xlsx(raw, ParseLimits())).sha256


def test_text_that_looks_like_a_formula_is_not_reported_as_one() -> None:
    """写成文本的 `=1+1` 读回 `data_type='s'`（实测）：按前缀猜就会把它当成缺缓存的公式。"""
    raw = with_extra_cells(
        build(Sheet("表", blocky)), 2, '<c r="A2" t="inlineStr"><is><t>=1+1</t></is></c>'
    )
    doc = parse_xlsx(raw, ParseLimits())

    assert _only_table(doc).rows[1] == ("=1+1", "")
    assert ParseWarningCode.FORMULA_VALUE_MISSING not in doc.warning_codes


def test_second_pass_happens_only_when_there_are_formulas(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """取缓存值要再开一遍包（`data_only=True`），实测 20000 行一遍约 0.19s。

    没有公式却开两遍是白付一倍代价，所以这条按调用次数钉住——被测对象是适配器的取数策略，
    与 `test_parsing_registry.py` 里换 `_ADAPTERS` 的白盒同一类。
    """
    from openpyxl import load_workbook

    import kb.services.parsing.xlsx as xlsx_module

    calls: list[bool] = []

    def spy(source: Any, *, data_only: bool = False, **kwargs: Any):
        calls.append(data_only)
        return load_workbook(source, data_only=data_only, **kwargs)

    monkeypatch.setattr(xlsx_module, "load_workbook", spy)
    raw = build(Sheet("表", blocky))

    parse_xlsx(raw, ParseLimits())
    assert calls == [False]

    calls.clear()
    parse_xlsx(build(Sheet("表", formula_grid)), ParseLimits())
    assert calls == [False, True]


# ---------------------------------------------------------------------- 上限


def test_row_limit_is_enforced_per_sheet() -> None:
    with pytest.raises(ParseTooLargeError) as caught:
        _doc(Sheet("流水账", tall(6)), limits=ParseLimits(xlsx_max_rows=4))

    assert "流水账" in str(caught.value)
    assert caught.value.detail["sheet"] == "流水账"


def test_column_limit_is_enforced() -> None:
    with pytest.raises(ParseTooLargeError) as caught:
        _doc(Sheet("宽表", wide(6)), limits=ParseLimits(xlsx_max_cols=3))

    assert caught.value.detail["limit_cols"] == 3


def test_limits_are_per_sheet_not_per_workbook() -> None:
    """第二张超限也要报出第二张的名字：只报第一张会把排查引向错误的 sheet。"""
    with pytest.raises(ParseTooLargeError) as caught:
        _doc(
            Sheet("窄表", blocky),
            Sheet("超宽表", wide(5)),
            limits=ParseLimits(xlsx_max_cols=4),
        )

    assert caught.value.detail["sheet"] == "超宽表"


def test_bounded_scan_stops_at_the_limit_not_at_the_dimension() -> None:
    """撑满格式的百万行表不能先全扫一遍再说：拦截发生在扫描途中。"""

    def fill(ws: Any) -> None:
        ws["A1"] = "唯一有值的格"
        for index in range(2, 900):
            ws.cell(row=index, column=1).number_format = "0.00"

    with pytest.raises(ParseTooLargeError):
        _doc(Sheet("表", fill), limits=ParseLimits(xlsx_max_rows=8))


# ------------------------------------------------------------ 空、隐藏与畸形


def test_workbook_without_any_sheet_is_an_empty_parse_error() -> None:
    """`<sheets/>` 的工作簿 openpyxl 打得开，`worksheets` 是空元组（实测）→ 不能产出成功。"""
    with pytest.raises(EmptyParseError):
        parse_xlsx(without_sheets(build(Sheet("表", blocky))), ParseLimits())


def test_blank_sheet_yields_no_nodes_and_an_empty_parse_error() -> None:
    with pytest.raises(EmptyParseError):
        _doc(Sheet("空表"))


def test_hidden_sheets_are_skipped_with_a_warning() -> None:
    doc = _doc(
        Sheet("可见", blocky),
        Sheet("隐藏口径", hidden_ledger, state="hidden"),
        Sheet("极隐", hidden_ledger, state="veryHidden"),
    )

    assert [node.text for node in _headings(doc)] == ["可见"]
    assert ParseWarningCode.UNSUPPORTED_OBJECT in doc.warning_codes
    assert "被隐藏的口径" not in normalized_text(doc)


def test_trailing_blank_rows_and_columns_are_trimmed() -> None:
    """只设格式不赋值会把 dimension 撑到 50 行 6 列（实测），内容只有 A1。"""
    table = _only_table(_doc(Sheet("表", padded_grid)))

    assert table.rows == (("唯一有值的格",),)


def test_leading_blank_row_and_column_are_trimmed() -> None:
    table = _only_table(_doc(Sheet("表", offset_grid)))

    assert table.rows == (("甲", "乙"), ("丙", "丁"))


def test_blank_row_between_blocks_is_kept() -> None:
    """中间的空行不裁：它可能是有意的分隔，裁掉会让上下两块在 IR 里贴在一起。"""
    table = _only_table(_doc(Sheet("表", spacer_grid)))

    assert table.rows == (("上块",), ("",), ("下块",))


def test_single_value_sheet_becomes_a_one_cell_table() -> None:
    table = _only_table(_doc(Sheet("表", single_value)))

    assert table.rows == (("只有一个格子",),)


def test_blank_sheet_title_falls_back_to_an_ordinal_label() -> None:
    """`ws.title = '   '` 是合法文件（实测），而 `Heading` 拒绝空白文本。"""
    doc = _doc(Sheet("   ", blocky), Sheet("正常", blocky))

    assert [node.text for node in _headings(doc)] == ["工作表 1", "正常"]
    assert ParseWarningCode.HEADING_INFERRED in doc.warning_codes


def test_corrupt_bytes_are_a_parse_failure_not_a_guess() -> None:
    with pytest.raises(ParseFailedError) as caught:
        parse_xlsx(b"not a zip at all", ParseLimits())

    assert caught.value.detail["type"] == "BadZipFile"


def test_truncated_package_is_a_parse_failure() -> None:
    with pytest.raises(ParseFailedError):
        parse_xlsx(truncate(build(Sheet("表", ledger))), ParseLimits())


def test_empty_bytes_named_xlsx_are_a_read_failure_not_a_success() -> None:
    """扩展名说 xlsx、magic 什么都没说：探测层放行到适配器，读不动就报 parse_failed。

    这条不是为了断言 422，而是钉住「空文件不会被当成一张空表成功返回」——那会让一个
    上传失败的附件在库里显示为「已入库，无内容」。
    """
    with pytest.raises(ParseFailedError):
        parse_document(b"", file_name="台账.xlsx", limits=ParseLimits())


def test_dates_come_from_the_library_conversion_not_from_us() -> None:
    """1900/1904 序列号的换算在 openpyxl 里；我们只负责把 datetime 写成文本，不再算一次。"""
    doc = _doc(Sheet("表", dates))

    assert [row[0] for row in _only_table(doc).rows] == [
        "2026-01-02",
        "2026-03-04 05:06:07",
        "2026-05-06",
        "06:07:08",
    ]
