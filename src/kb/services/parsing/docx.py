r"""DOCX → IR。

`python-docx` 只用来打开包与校验部件图；**所有正文抽取都直接走 XML**。这不是不信任那个库，
而是它的便捷属性各自带着一个「看得见、但漏掉一部分」的口径，而这些漏掉的部分正是本项目最
不能接受的静默丢失：

1. `doc.paragraphs` / `doc.tables` 是**两个独立列表**，正文里的段落与表格顺序被拆开。
   所以顺序必须自己遍历 `w:body` 的子元素拿。
2. `paragraph.text` 收不收超链接、域代码（`w:instrText`）、修订删除（`w:delText`）在不同
   版本里行为不一致；`w:sdt`（内容控件，Word 2013+ 模板常见）包住的段落根本不在
   `doc.paragraphs` 里。按 XML 走可以把「哪些字算正文」这件事**写在本模块里**，
   而不是由第三方版本决定。
3. `Paragraph.runs` 只给直接子层的 `w:r`，嵌套在 `w:hyperlink` / `w:smartTag` / `w:sdt`
   下的 run 不在其中。

标签级的收录规则由同包的 `docx_xml.py` 实现（部件读取、样式与编号定义、`_collect_text` 的递归），
本文件只做「事实 → IR 节点」的组装与告警。那边导出的原语在本文件里按**本名**使用（`w()`、
`paragraph_text()` 等，不带下划线前缀）：下划线在模块内表示「本文件私有」，而这些都是跨模块
进来的事实，加前缀反而是错的信号。

下面这些口径写在本文件与那一个文件里，不写在别处：

- **算正文**：`w:t`、`w:tab`（→ 制表符）、`w:br` / `w:cr`（→ 换行）、`w:noBreakHyphen`（→ `-`），
  以及 `w:hyperlink` / `w:ins` / `w:smartTag` / `w:fldSimple` / `w:sdt` 等容器**递归下钻**的结果。
- **不算正文**：`w:delText`（修订中被删掉的字，收了等于把「已废弃的旧条款」灌进检索）、
  `w:instrText`（域代码原文，如 `PAGE`、`TOC \h`）、`w:commentReference` 指向的批注、
  脚注/尾注正文（在独立部件里，P2 不跨部件取，只留告警）。
- **标题层级**：样式名（`Heading 1` / 中文 `标题 1`）→ 样式 id（`Heading1`，Word 即使在中文
  版也写英文 id）→ `w:outlineLvl`（含 `basedOn` 继承链）。前两条是文档里写死的声明，
  第三条是推断，所以带 `heading_inferred` 告警。
- **页码一律 None**：DOCX 的分页由渲染方决定，文件里没有页这个量；硬猜会让引用页码整体偏移。

表格的口径见 `_table_from` 的注释：合并单元格按 `gridSpan` / `vMerge` 回填到每一列，
使各行宽度一致（IR 的硬性要求），并把回填出来的区域记进 `merged_ranges`。

本文件名为 `docx.py` 而不与第三方 `docx` 包冲突，靠的是 Python 3 的绝对导入：模块内的
`from docx import Document` 解析到 site-packages，不是它自己。代价是**别把它当脚本直接运行**
（`python .../parsing/docx.py` 会把脚本目录排到 `sys.path` 最前，那时自引用才会真的发生）。
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from typing import Any

from docx import Document

from .docx_xml import (
    NON_TEXT,
    StyleInfo,
    cell_text,
    local_name,
    numbering_of,
    outline_in,
    paragraph_text,
    styles_of,
    val,
    w,
)
from .errors import EmptyParseError, ParseFailedError, describe_exception
from .ir import (
    HEADING_LEVEL_MAX,
    HEADING_LEVEL_MIN,
    LIST_DEPTH_MAX,
    Heading,
    ImagePlaceholder,
    IRNode,
    ListBlock,
    NoTextReason,
    Paragraph,
    ParsedDocument,
    ParseWarning,
    ParseWarningCode,
    SourceFormat,
    Table,
)
from .serialize import has_retrievable_text

__all__ = ["DOCX_PARSER_ID", "parse_docx"]

#: 写进 DocumentVersion.parser 的标识
DOCX_PARSER_ID = "python-docx"
#: 本模块规则的代次，拼进 `parser_version`（第三方版本号不会替我们的抽取口径变更说话）
#: r2：表宽改为全表归一、`merged_ranges` 改用 IR 行序、声明表头落在被跳过的空行时不认表头、
#: `outlineLvl` 只认 0-8。四者都改变 IR 内容，所以全部 DOCX 件的 `ir_sha256` 会变并被筛成
#: 需重解析——这是有意的，`content_sha256` 也一起变（错位的表头与假标题本身就是内容差异）。
_RULES_REVISION = 2

#: 以下常量是「IR 组装口径」而不是 XML 事实，所以留在本文件，不进 docx_xml

#: Word 内置标题样式名（英文与中文界面都可能落在文件里）与样式 id
_HEADING_STYLE = re.compile(r"^(?:heading|标题)\s*([1-9])$", re.IGNORECASE)
#: 中文 Word 的样式名常写全角数字（U+FF11..U+FF19），不折算就匹配不上标题样式。
#: 按码位构造而不是写全角字面量：这些数字正是 RUF001 认定的「与 ASCII 易混字符」，
#: 用字面量就得把它们加进 allowed-confusables，等于为这一处削弱全仓库的同形字检查。
_FULLWIDTH_DIGITS = str.maketrans(
    {chr(code): str(digit) for digit, code in enumerate(range(0xFF11, 0xFF1A), start=1)}
)
#: `basedOn` 继承链的深度上限，同时充当环形引用的护栏
_STYLE_CHAIN_MAX = 16
#: 编号格式：`w:numFmt` 取 `bullet` 才是无序列表，其余（decimal/letter/roman/…）都是有序
_BULLET_FMT = "bullet"
#: 未知构造在告警里最多列这么几种名字，其余只报总数（病态文件能造出上百种标签）
_UNKNOWN_NAME_MAX = 8


@dataclass
class _ListFrame:
    ordered: bool
    depth: int
    items: list[str] = field(default_factory=list)


@dataclass
class _State:
    """单次解析的可变累加器。产出仍然是不可变 IR 节点。"""

    styles: dict[str, StyleInfo]
    numbering: dict[tuple[str, int], str]
    nodes: list[IRNode] = field(default_factory=list)
    warnings: list[ParseWarning] = field(default_factory=list)
    current_list: _ListFrame | None = None
    #: 下面是「按文档聚合」的计数：逐段留一条告警会让一张大表产出上千条一模一样的记录
    nested_tables: int = 0
    clamped_headings: int = 0
    clamped_depths: int = 0
    inferred_headings: int = 0
    note_refs: int = 0
    comment_refs: int = 0
    #: 记下标签名而不是只计数：只知道「有 3 个构造没进 IR」无法回答「没进的是哪种」
    unknown_blocks: list[str] = field(default_factory=list)
    blank_paragraphs: int = 0
    empty_table_rows: int = 0
    merged_regions: int = 0

    def warn(self, code: ParseWarningCode, detail: str) -> None:
        self.warnings.append(ParseWarning(code=code, detail=detail))

    def emit(self, node: IRNode) -> None:
        self.nodes.append(node)


def _source_version() -> str:
    import docx as docx_module

    return f"{docx_module.__version__}-r{_RULES_REVISION}"


def _heading_level(state: _State, paragraph: Any) -> tuple[int, bool] | None:
    """样式名 → 样式 id → `w:outlineLvl`（含 `basedOn` 继承），三档取第一个命中的。

    返回 `(层级, 是否推断)`。前两档是文档里写死的声明；第三档只是「这段在 Word 里显示成
    大纲第 N 级」，作者可能只是手点了大纲级别，所以带 `heading_inferred` 计数——
    「这篇有 12 个标题是我推断的」必须是可查的事实，否则章节面包屑错了也无人知道。
    """
    ppr = paragraph.find(w("pPr"))
    style_id = val(ppr, w("pStyle")) if ppr is not None else None
    style = state.styles.get(style_id) if style_id else None

    for candidate in (None if style is None else style.name, style_id):
        if not candidate:
            continue
        match = _HEADING_STYLE.match(candidate.translate(_FULLWIDTH_DIGITS).strip())
        if match:
            return int(match.group(1)), False

    outline = _resolved_outline(state, style_id, ppr)
    if outline is None:
        return None
    return outline + 1, True


def _resolved_outline(state: _State, style_id: str | None, ppr: Any) -> int | None:
    """直接格式的 `outlineLvl` 优先，其次沿 `basedOn` 链找样式自己的大纲级别。"""
    direct = None if ppr is None else outline_in(ppr)
    if direct is not None:
        return direct
    seen: set[str] = set()
    current = style_id
    for _ in range(_STYLE_CHAIN_MAX):
        if not current or current in seen:
            return None
        seen.add(current)
        style = state.styles.get(current)
        if style is None:
            return None
        if style.outline is not None:
            return style.outline
        current = style.based_on
    return None


def _list_props(state: _State, paragraph: Any) -> tuple[int, bool] | None:
    """是不是列表项，以及第几层、有没有序。

    `w:numPr` 可能只写了一半：ilvl 在段落里、numId 在样式里（Word 的列表样式就这么落盘）。
    所以两个来源要合并，谁写了算谁。
    """
    ppr = paragraph.find(w("pPr"))
    if ppr is None:
        return None
    direct = ppr.find(w("numPr"))
    style_id = val(ppr, w("pStyle"))
    style = state.styles.get(style_id) if style_id else None

    num_id = val(direct, w("numId")) if direct is not None else None
    if num_id is None and style is not None:
        num_id = style.num_id
    if num_id is None:
        return None

    ilvl_raw = val(direct, w("ilvl")) if direct is not None else None
    try:
        ilvl = 0 if ilvl_raw is None else int(ilvl_raw)
    except ValueError:  # pragma: no cover - 规范里 ilvl 是整数
        ilvl = 0
    fmt = state.numbering.get((num_id, max(ilvl, 0)))
    return ilvl, fmt is not None and fmt != _BULLET_FMT


def _emit_list_item(state: _State, text: str, ordered: bool, depth: int) -> None:
    if depth > LIST_DEPTH_MAX:
        state.clamped_depths += 1
        depth = LIST_DEPTH_MAX
    elif depth < 1:
        depth = 1
    current = state.current_list
    if current is not None and (current.ordered, current.depth) != (ordered, depth):
        _flush_list(state)
    if state.current_list is None:
        state.current_list = _ListFrame(ordered=ordered, depth=depth)
    state.current_list.items.append(text)


def _flush_list(state: _State) -> None:
    frame = state.current_list
    if frame is None:
        return
    state.current_list = None
    if frame.items:
        state.emit(ListBlock(items=tuple(frame.items), ordered=frame.ordered, depth=frame.depth))


def _is_section_break(paragraph: Any) -> bool:
    """分节符（`w:pPr/w:sectPr`）通常落成一段没有文字的段落。它是版式指令，不是内容。"""
    ppr = paragraph.find(w("pPr"))
    return ppr is not None and ppr.find(w("sectPr")) is not None


def _heading_node(state: _State, text: str, level: int) -> Heading:
    if level > HEADING_LEVEL_MAX:
        state.clamped_headings += 1
        level = HEADING_LEVEL_MAX
    return Heading(text=text, level=max(level, HEADING_LEVEL_MIN))


def _handle_paragraph(state: _State, paragraph: Any) -> None:
    collected = paragraph_text(paragraph)
    body = collected.text.strip()

    state.comment_refs += collected.comment_refs
    state.note_refs += collected.note_refs

    if not body:
        if collected.shapes:
            _emit_shapes(state, collected.shapes)
        elif _is_section_break(paragraph):
            return  # 分节符所在的空段落不是内容
        else:
            state.blank_paragraphs += 1
        return

    heading = _heading_level(state, paragraph)
    if heading is not None:
        level, inferred = heading
        if inferred:
            state.inferred_headings += 1
        _flush_list(state)
        state.emit(_heading_node(state, body, level))
        return

    listing = _list_props(state, paragraph)
    if listing is not None:
        ilvl, ordered = listing
        _emit_list_item(state, body, ordered, ilvl + 1)
        if collected.shapes:
            _emit_shapes(state, collected.shapes)
        return

    _flush_list(state)
    state.emit(Paragraph(text=body))
    _emit_shapes(state, collected.shapes)


def _emit_shapes(state: _State, alts: list[str | None]) -> None:
    """DOCX 里的图/嵌入对象 P2 不抽内容，只留占位与替换文字。"""
    for alt in alts:
        state.emit(
            ImagePlaceholder(page=None, reason=NoTextReason.UNSUPPORTED_OBJECT, alt=alt or None)
        )


def _merge_range(row_index: int, column: int, span: int) -> str:
    """合并区域的可读写法，进 `Table.merged_ranges`。

    `r2c1-c3` 表示第 2 行第 1 到 3 列来自同一个格；跨度为 1 时写成 `r3c2`，
    即「这一格是上面那格的纵向延续」。有了它，「值真的重复」与「值被回填」在 IR 里可区分。
    """
    start = column + 1
    if span == 1:
        return f"r{row_index + 1}c{start}"
    return f"r{row_index + 1}c{start}-c{start + span - 1}"


def _cell_of(cell: Any) -> tuple[str, int, bool]:
    """一个 `w:tc` 的三件事：文字、横向跨度、是否纵向合并的延续格。

    纵向合并的延续格在 XML 里**没有文字**，值要从上面那个「restart」格继承，
    否则合并区域的下半截全是空格子——看着像数据缺失，其实是解析器没继承。
    """
    props = cell.find(w("tcPr"))
    span_raw = val(props, w("gridSpan")) if props is not None else None
    try:
        span = 1 if span_raw is None else max(int(span_raw), 1)
    except ValueError:
        span = 1
    merge = None if props is None else props.find(w("vMerge"))
    is_continuation = merge is not None and merge.get(w("val")) != "restart"

    paragraphs = [paragraph_text(item).text.strip() for item in cell.findall(w("p"))]
    nested = list(cell.findall(w("tbl")))
    text = "\n".join(part for part in paragraphs if part)
    if nested:
        text = "\n".join(part for part in [text, *(cell_text(t) for t in nested)] if part)
    return text, span, is_continuation


def _raw_rows_of(
    state: _State, table: Any, grid_cols: int
) -> tuple[list[list[str]], list[tuple[int, int, int]]]:
    """按 **XML 行序** 产出每行的单元格文本，以及合并区域 `(行号, 列号, 跨度)`。

    区域先记原始行号，等空行被跳过后再重映射（见 `_table_from`）——直接在这里编号就会指错行。
    """
    rows: list[list[str]] = []
    regions: list[tuple[int, int, int]] = []
    #: 列号 → 该列当前纵向合并的值。纵向合并的延续格在 XML 里没有文字，只能从上一格带下来
    carried: dict[int, str] = {}
    for row_index, row in enumerate(table.findall(w("tr"))):
        cells: list[str] = []
        column = 0
        for cell in row.findall(w("tc")):
            text, span, is_continuation = _cell_of(cell)
            if is_continuation:
                text = carried.get(column, "")
                regions.append((row_index, column, 1))
            else:
                if text or span > 1:
                    carried.update({column + offset: text for offset in range(span)})
                else:
                    carried.pop(column, None)
                if span > 1:
                    regions.append((row_index, column, span))
            cells.extend([text] * span)
            column += span

        if grid_cols and len(cells) > grid_cols:
            # 跨度过大导致列数超出 tblGrid 声明：保字优先于保形，宽度稍后按全表最宽统一补
            state.warn(
                ParseWarningCode.TABLE_NOT_RECOVERED,
                f"表格源文件第 {row_index + 1} 行有 {len(cells)} 列，超出 tblGrid 声明的 "
                f"{grid_cols} 列，按全表最宽对齐",
            )
        rows.append(cells)
    return rows, regions


def _align_rows(
    state: _State, raw_rows: list[list[str]], grid_cols: int
) -> tuple[list[list[str]], dict[int, int]]:
    """把各行补成**全表统一宽度**，并给出「原始行号 → IR 行号」的映射。

    宽度不能逐行取 `max(grid_cols, len(cells))`：那样一行超宽、另一行不超宽时 `Table` 会拿到
    ragged 的行并抛裸 `ValueError`——那是用户文件的形状问题，却会在 HTTP 层变成 500。
    整行为空的行不留（与 `empty_table_rows` 计数同口径），因此映射必须显式返回。
    """
    width = max([grid_cols, *(len(cells) for cells in raw_rows)])
    rows: list[list[str]] = []
    kept: dict[int, int] = {}
    for row_index, cells in enumerate(raw_rows):
        padded = [*cells, *([""] * (width - len(cells)))]
        if not any(cell.strip() for cell in padded):
            state.empty_table_rows += 1
            continue
        kept[row_index] = len(rows)
        rows.append(padded)
    return rows, kept


def _table_from(state: _State, table: Any) -> None:
    """`w:tbl` → `Table`。

    宽度对齐：IR 要求各行列数一致，基准是 `w:tblGrid` 与实际单元格数的较大者（全表统一）。
    横向合并按 `gridSpan` 把值复制到跨过的每一列，纵向合并从上往下继承，
    两者都会记进 `merged_ranges`，让「真的重复」与「合并回填」在 IR 里可区分。
    """
    grid = table.find(w("tblGrid"))
    grid_cols = 0 if grid is None else len(grid.findall(w("gridCol")))

    raw_rows, regions = _raw_rows_of(state, table, grid_cols)
    rows, kept = _align_rows(state, raw_rows, grid_cols)
    #: 区域坐标必须是 IR 里的行号：用 XML 行序会让被回填的格没人认领、没合并的行被标成合并
    merged = tuple(
        dict.fromkeys(
            _merge_range(kept[row_index], column, span)
            for row_index, column, span in regions
            if row_index in kept
        )
    )
    state.merged_regions += len(merged)

    if not rows:
        state.warn(ParseWarningCode.TABLE_NOT_RECOVERED, "表格没有任何有内容的行，未产出节点")
        return

    header = _table_header(table, rows, first_row_kept=0 in kept)
    data = rows[1:] if header is not None else rows
    if not data and header is not None:
        # 只有表头：文字还在，按单行表保留（与 Markdown 适配器同一口径）
        state.warn(ParseWarningCode.EMPTY_BLOCK_SKIPPED, "表格只有表头行，按单行表保留")
        data = [list(header)]
        header = None
    _flush_list(state)
    state.emit(
        Table(
            rows=tuple(tuple(row) for row in data),
            header=header,
            merged_ranges=merged,
        )
    )


def _table_header(
    table: Any, rows: list[list[str]], *, first_row_kept: bool
) -> tuple[str, ...] | None:
    """只有文档显式声明了表头才认，不靠「第一行看着像表头」猜。

    两条显式信号：行属性里的 `w:tblHeader`（Word 勾选「重复标题行」时写下的），
    或表属性 `w:tblLook/@w:firstRow`（Word 应用带表头的表格样式时写下的）。
    都没有时全部行按数据行处理——**表头文字仍在 IR 里，只是不再单独标注**，
    不丢内容，因此不需要告警；靠「第一行看着像表头」猜则会给错标签。

    两个信号说的都是「XML 的第一行」，所以声明行若因整行没写字而被 `_align_rows` 跳过，
    就只能不认表头：此时 `rows[0]` 是一条数据行，把它顶成表头等于凭空的语义造假——
    分块层会拿它给整表每一块当列名，问「这列是什么」时得到的答案来自另一行数据。
    """
    if not first_row_kept:
        return None
    first = table.find(w("tr"))
    props = None if first is None else first.find(w("trPr"))
    declared = props is not None and props.find(w("tblHeader")) is not None
    if not declared:
        look = table.find(f"{w('tblPr')}/{w('tblLook')}")
        declared = look is not None and look.get(w("firstRow")) == "1"
    if not declared:
        return None
    return tuple(rows[0])


def _walk_body(state: _State, body: Any) -> None:
    """按 `w:body` 的子元素顺序走：段落、表格、内容控件都在这条流上。"""
    for element in body.iterchildren():
        tag = element.tag
        if tag == w("p"):
            _handle_paragraph(state, element)
        elif tag == w("tbl"):
            _flush_list(state)
            _table_from(state, element)
        elif tag == w("sdt"):
            # 内容控件（Word 的「纯文本控件」「目录」等）：`doc.paragraphs` 看不见里面的段落，
            # 但里面的字是正文。递归进去，而不是当成不支持的构造丢掉
            content = element.find(w("sdtContent"))
            if content is not None:
                _walk_body(state, content)
            else:
                state.unknown_blocks.append("sdt")
        elif tag in NON_TEXT:
            continue
        else:
            state.unknown_blocks.append(local_name(element.tag))


def _nested_table_count(state: _State, body: Any) -> None:
    """单元格内的嵌套表：文字会随单元格收上来，但不会再拆成独立 Table 节点。"""
    for cell in body.iter(w("tc")):
        if cell.findall(w("tbl")):
            state.nested_tables += 1


def _aggregate_warnings(state: _State) -> None:
    """按文档聚合成计数告警。逐段留一条会让一张大表产出上千条一样的告警。"""
    if state.clamped_headings:
        state.warn(
            ParseWarningCode.HEADING_LEVEL_CLAMPED,
            f"{state.clamped_headings} 个标题层级超过 {HEADING_LEVEL_MAX}，按 "
            f"{HEADING_LEVEL_MAX} 级记录",
        )
    if state.clamped_depths:
        state.warn(
            ParseWarningCode.LIST_DEPTH_CLAMPED,
            f"列表嵌套超过 {LIST_DEPTH_MAX} 层，按 {LIST_DEPTH_MAX} 层记录",
        )
    if state.nested_tables:
        state.warn(
            ParseWarningCode.TABLE_NOT_RECOVERED,
            f"{state.nested_tables} 处单元格内嵌套表未拆成独立表格，其文字并入单元格",
        )
    if state.inferred_headings:
        state.warn(
            ParseWarningCode.HEADING_INFERRED,
            f"{state.inferred_headings} 个标题按大纲级别推断，没有标题样式声明",
        )
    if state.merged_regions:
        state.warn(
            ParseWarningCode.MERGED_CELL_FILLED,
            f"{state.merged_regions} 处合并单元格的值由回填得到，见各表的 merged_ranges",
        )
    if state.empty_table_rows:
        state.warn(
            ParseWarningCode.EMPTY_BLOCK_SKIPPED,
            f"{state.empty_table_rows} 个整行为空的表格行已跳过",
        )
    if state.blank_paragraphs:
        state.warn(
            ParseWarningCode.EMPTY_BLOCK_SKIPPED,
            f"{state.blank_paragraphs} 个空白段落已跳过",
        )
    if state.note_refs:
        state.warn(
            ParseWarningCode.UNSUPPORTED_OBJECT,
            f"正文引用了 {state.note_refs} 处脚注/尾注，其文本在独立部件中，未进 IR",
        )
    if state.comment_refs:
        state.warn(
            ParseWarningCode.UNSUPPORTED_OBJECT,
            f"正文引用了 {state.comment_refs} 处批注，批注内容未进 IR",
        )
    if state.unknown_blocks:
        distinct = list(dict.fromkeys(state.unknown_blocks))
        preview = "、".join(distinct[:_UNKNOWN_NAME_MAX])
        if len(distinct) > _UNKNOWN_NAME_MAX:
            preview += f" 等 {len(distinct)} 种"
        state.warn(
            ParseWarningCode.UNSUPPORTED_OBJECT,
            f"{len(state.unknown_blocks)} 个正文级构造未进入 IR：{preview}",
        )


def parse_docx(raw: bytes) -> ParsedDocument:
    """DOCX 字节 → IR。

    打不开包（坏 ZIP、缺 `word/document.xml`、加密文档）一律包成 `ParseFailedError`，
    不裸抛第三方异常，也不退化成「按文本猜」。
    """
    try:
        document = Document(io.BytesIO(raw))
        body = document.element.body
    except Exception as exc:  # 库内异常不外泄，但保留原因链
        raise ParseFailedError("DOCX 打开失败", detail=describe_exception(exc)) from exc

    state = _State(
        styles=styles_of(raw),
        numbering=numbering_of(raw),
    )
    _nested_table_count(state, body)
    _walk_body(state, body)
    _flush_list(state)
    _aggregate_warnings(state)

    if not has_retrievable_text(state.nodes):
        raise EmptyParseError("DOCX 解析后没有任何可检索内容")
    # 转成 tuple 一次并复用：既满足 ParsedDocument 的不可变契约，也让 _title_of 拿到
    # 同一个元组而不是又一份等价副本
    nodes = tuple(state.nodes)
    return ParsedDocument(
        source_format=SourceFormat.DOCX,
        parser=DOCX_PARSER_ID,
        parser_version=_source_version(),
        nodes=nodes,
        title=_title_of(nodes),
        page_count=None,
        warnings=tuple(state.warnings),
    )


def _title_of(nodes: tuple[IRNode, ...]) -> str | None:
    for node in nodes:
        if isinstance(node, Heading):
            return node.text
    return None
