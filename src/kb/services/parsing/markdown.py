"""Markdown 与纯文本 → IR。

两个入口共用同一套「token → 节点」的规则，差别只在**要不要认结构**：Markdown 认，
纯文本不认。纯文本不认是刻意的——把 `# 一、总则` 这种行猜成标题，一旦猜错，整篇
就按错误的层级切成了章节，`Chunk.section_path` 里留下一串不存在的面包屑，而这种错
在检索结果里看不出来（内容都在，只是归属错了）。

六条口径，都是容易写错、所以在这里说明白的地方：

1. **节点数组序必须是文档序**。列表里出现嵌套列表时，父层的 ListBlock 会在嵌套块
   之前先落地（`_break_list_context`，`_push_list` 也走它），否则「同层级连续项」会排到
   子项后面去；代码块与图片占位符这类装不进 `ListBlock.items` 的节点，插入前同样要先落地。
2. **表格列宽不齐要对齐，而不是丢弃整张表**。markdown-it 允许数据行的单元格数与
   表头不同，而 IR 的 `Table` 要求全表同宽；这里补齐/截断并留下可数的告警。
   数「源里有几个格」必须**先剥掉行首的 `>` 与列表记号**（表格规则看到的就是剥完的行），
   并按 markdown-it 的换行口径切行（只有 CR+LF/CR 算换行）——否则引用块里的表格会收到
   假告警，正文里的 U+2028 会让告警指错行甚至整条漏报。
3. **空白块跳过但必须计数**。空标题、空列表项不该产出节点（IR 会拒），但也不能
   静默消失——那是「这篇少了一段」的唯一线索。
4. **退化的表格要留痕**。表头与分隔行的列数不符时 markdown-it **整块退回段落**：一个字
   都不丢，但「这里本来是张表」的事实从 IR 里消失，分块层只能当散文切。所以补一条
   `table_not_recovered`，判据是「第二行像分隔行且各行都有竖线」——不带这个判据的宽判据
   会把对齐的命令输出也说成表格，误报比不发更可害。
5. **上游产出的每种块级 token 都要有落点**。`fence` 与 `code_block` 是两种 token——
   四空格缩进的代码走后者，只认前者的话整段代码不进 IR 且**零告警**（本机实测过这个错）。
   反过来「认得出结构但 IR 里没有对应容器」的形态（表格格子里的图片）也不能静默消失：
   并入最近的文本，再留一条 `unsupported_object` 写明位置。
6. **上游的深度截断要自己堵**。markdown-it 在嵌套超过 `maxNesting` 之后不产出 token、
   不报错、渲染出的 HTML 里正文直接少一截（4.3.0 实测：默认上限下 12 层列表只有前 9 项
   有正文）。因此 `_new_parser` 显式抬高该上限，并把本模块的配置代次拼进
   `parser_version`——只换配置不换版本号，需要重解析的旧版本就筛不出来。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from markdown_it import MarkdownIt
from markdown_it.token import Token

from .encoding import DecodedText
from .errors import EmptyParseError, ParseFailedError, describe_exception
from .ir import (
    LIST_DEPTH_MAX,
    Code,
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

__all__ = ["MARKDOWN_PARSER_ID", "TEXT_PARSER_ID", "parse_markdown", "parse_plain_text"]

#: 写进 DocumentVersion.parser 的标识；换库等于换 IR，摘要自然会变
MARKDOWN_PARSER_ID = "markdown-it-py"
TEXT_PARSER_ID = "plain-text"
#: 纯文本适配器没有第三方版本可跟，用本模块的规则版本号
TEXT_PARSER_VERSION = "1"

#: 只用 commonmark 预设 + 显式开启表格。`gfm-like` 预设会启用 linkify，缺
#: `linkify-it-py` 时在 parse 阶段直接抛 ModuleNotFoundError（本机已实测），
#: 而「装没装某个可选 extra」不该决定解析成功与否
_PARSER_PRESET = "commonmark"
_ENABLED_RULES: tuple[str, ...] = ("table",)
#: 代码围栏的语言标签只取第一个词：```python title=x 里的 title 不是语言
_HTML_TAG = re.compile(r"<[^>]*>")
#: 表格单元格的开闭要单独路由：它们不带 block 语义
_CELL_TOKENS = frozenset({"th_open", "th_close", "td_open", "td_close"})
#: 只按未转义的竖线切源行，用于数出「源里几个格、IR 里几个格」
_PIPE = re.compile(r"(?<!\\)\|")
#: 源行行首的块级记号。markdown-it 是把它们剥掉之后才把行交给表格规则的（实测：引用块
#: 里的 `>|---|` 连 `>` 后没有空格也照剥），所以数竖线前必须剥同一套前缀，
#: 否则 `> | 甲 | 乙 |` 会被数成 3 格，对一份没丢字的表格发一条 `table_cell_dropped`
_LINE_MARKER = re.compile(r"[ \t]*(?:>[ \t]?|(?:[-*+]|\d{1,9}[.)])[ \t]+)")
#: 与 markdown-it 的换行口径一致：只有 CR+LF 与 CR 是换行。`str.splitlines()` 还把
#: U+000B、U+000C、U+001C-001E、U+0085、U+2028、U+2029 当换行，这些字符一旦混进正文，
#: `token.map` 的行号就会指到别的行上，丢字告警随之漏报或误报
_LINE_BREAK = re.compile("\r\n?")
#: GFM 表格分隔行里的一个格子：只由 `-` 与首尾可选的 `:` 组成
_TABLE_DELIM_CELL = re.compile(r":?-+:?")
#: 嵌套深度上限。markdown-it 超过这个深度后**不生成 token 也不报错**（4.3.0 实测：
#: 默认值下 12 层缩进列表只有前 9 项带正文，第 10 层起整段静默消失）。取一个企业文档
#: 够不到的深度，把「丢正文」换成「多几十层栈」。要记着这不是消除风险而是推远边界：
#: 真超过 300 层仍会静默丢，且丢的那部分从 token 流里检不出来
_PARSER_MAX_NESTING = 300
#: 本模块配置/规则的代次，拼进 `parser_version`。第三方版本号不会替我们的配置变更
#: 说话，而 `parser_version` 正是「哪些版本需要重解析」的筛子
_RULES_REVISION = 3


def _new_parser() -> MarkdownIt:
    """每次解析建新实例。

    markdown-it-py 的实例持有可变 options 与规则表，跨线程共享没有官方保证；
    相对一次全文 parse，建实例的开销可以忽略。
    """
    parser = MarkdownIt(_PARSER_PRESET, {"maxNesting": _PARSER_MAX_NESTING})
    for rule in _ENABLED_RULES:
        parser.enable(rule)
    return parser


@dataclass
class _ListFrame:
    """一层列表的累积状态。`items` 会在被嵌套列表打断时先落地。"""

    ordered: bool
    depth: int
    items: list[str] = field(default_factory=list)


@dataclass
class _TableState:
    """表格累积：表头与数据行分开存，行宽在收尾时统一。

    markdown-it 的表格 token 序列是 `table_open → thead_open → tr_open → (th|td)_open
    → inline → (th|td)_close → tr_close → …`；表头单元格必须进 `header` 而不是 `rows`，
    所以需要一个「在 thead 里」的标记，而不是靠「第几行」猜。
    """

    header: list[str] = field(default_factory=list)
    rows: list[list[str]] = field(default_factory=list)
    cell: list[str] | None = None
    in_thead: bool = False
    #: 当前行在源文件里的行号（0 基），来自 `tr_open.map`。只为检测「上游丢掉的单元格」而留
    row_start: int | None = None


@dataclass
class _Inline:
    """一个 inline token 拆出来的三样东西。"""

    text: str
    images: tuple[str, ...]
    saw_html: bool


@dataclass
class _State:
    """单次解析的可变累加器。产出仍然是不可变 IR 节点。"""

    nodes: list[IRNode] = field(default_factory=list)
    warnings: list[ParseWarning] = field(default_factory=list)
    list_stack: list[_ListFrame] = field(default_factory=list)
    heading_level: int | None = None
    in_paragraph: bool = False
    item_text: str | None = None
    table: _TableState | None = None
    #: 源文本按行切开备用。只为检测表格的上游丢字，不参与任何结构推断
    lines: tuple[str, ...] = ()

    def warn(self, code: ParseWarningCode, detail: str) -> None:
        self.warnings.append(ParseWarning(code=code, detail=detail))

    def emit(self, node: IRNode) -> None:
        self.nodes.append(node)

    def skip_empty(self, where: str) -> None:
        self.warn(ParseWarningCode.EMPTY_BLOCK_SKIPPED, f"{where}为空，已跳过")


def _inline_parts(token: Token) -> _Inline:
    """把 inline token 的子节点压成可检索纯文本。

    直接用 `token.content` 是不行的：那是含语法的原文，`[差旅制度](https://x)`
    会把 Markdown 方括号和 URL 一起塞进块里，既污染向量也污染引用展示。
    """
    pieces: list[str] = []
    images: list[str] = []
    saw_html = False
    for child in token.children or ():
        kind = child.type
        if kind in {"text", "code_inline"}:
            pieces.append(child.content)
        elif kind in {"softbreak", "hardbreak"}:
            pieces.append("\n")
        elif kind == "image":
            images.append(child.content.strip())
        elif kind in {"html_inline", "html_block"}:
            saw_html = True
        # link/em/strong/del 的开闭标记不产出字符，其文字已在子 text 节点里
    return _Inline(text="".join(pieces), images=tuple(images), saw_html=saw_html)


def _heading_level(tag: str) -> int:
    try:
        return int(tag[1:])
    except ValueError as exc:
        raise ParseFailedError(
            "Markdown 标题标签解析不出层级", detail=describe_exception(exc)
        ) from exc


def _code_language(info: str) -> str | None:
    language = re.split(r"[\s{]", info.strip(), maxsplit=1)[0].strip().lower()
    return language or None


def _flush_list(state: _State) -> None:
    """把当前层已累积的项落成一个 ListBlock——保持文档序的关键一步。"""
    if not state.list_stack:
        return
    frame = state.list_stack[-1]
    if frame.items:
        state.emit(ListBlock(items=tuple(frame.items), ordered=frame.ordered, depth=frame.depth))
        frame.items = []


def _push_list(state: _State, ordered: bool) -> None:
    # 嵌套打断父项：父层当前项先收尾、已累积的项先落地，子块才排在其后
    _break_list_context(state)
    depth = len(state.list_stack) + 1
    if depth > LIST_DEPTH_MAX:
        state.warn(
            ParseWarningCode.LIST_DEPTH_CLAMPED,
            f"列表嵌套超过 {LIST_DEPTH_MAX} 层，按 {LIST_DEPTH_MAX} 层记录",
        )
        depth = LIST_DEPTH_MAX
    state.list_stack.append(_ListFrame(ordered=ordered, depth=depth))


def _open_item(state: _State) -> None:
    state.item_text = ""


def _close_item(state: _State) -> None:
    """结束一个列表项。项内多段用换行连接，空白项跳过并计数。"""
    if state.item_text is None or not state.list_stack:
        state.item_text = None
        return
    cleaned = state.item_text.strip()
    state.item_text = None
    if not cleaned:
        state.skip_empty("列表项")
        return
    state.list_stack[-1].items.append(cleaned)


def _break_list_context(state: _State) -> None:
    """结束当前列表项并落地已累积的项，供「装不进 ListBlock 的块级节点」插入前调用。

    `ListBlock.items` 只能是字符串：代码块、图片占位符、HTML 抽出的正文都没法塞进去。
    不先落地就直接 emit，节点会排在整份列表**之前**（本机实测：`- 项目一` 里的围栏块
    排到了 ListBlock 前面），IR 读起来变成「先代码、后项目」，与源文件顺序相反——
    分块层据此建的相邻关系与章节栈都是错的。拆成两段列表换回阅读顺序，代价是「原本
    是一个列表」这个事实变淡；这与 `_push_list` 处理嵌套列表时的是同一条取舍。
    """
    _close_item(state)
    _flush_list(state)


def _emit_images(state: _State, alts: tuple[str, ...]) -> None:
    """Markdown 里的图片 P2 不取内容（不下载、不 OCR），只留占位与 alt。"""
    if not alts:
        return
    _break_list_context(state)
    for alt in alts:
        state.emit(
            ImagePlaceholder(page=None, reason=NoTextReason.UNSUPPORTED_OBJECT, alt=alt or None)
        )


def _merge_cell_text(state: _State, table: _TableState, cell: list[str], inline: _Inline) -> None:
    """压出一格的内容。格子里的图片没有别的落点，只能并文本 + 留痕。

    `Table` 的单元格类型是字符串，装不下 `ImagePlaceholder`。alt 是源文件里唯一还能
    检索的那段字，因此并入格子；没有 alt 时格子仍是空。两种情况都要留一条带源行号与
    列号的告警，否则「这一格原本有一张图」在 IR 与告警里都不存在，而表格看起来完好——
    本机实测修复前 `| ![](a.png) |` 既不解出文字，也不发任何告警。
    文本与 alt 之间补空格，免得「说明」加一张 alt 为「图片」的图粘成「说明图片」。
    """
    alts = " ".join(alt for alt in inline.images if alt)
    cell.append(" ".join(part for part in (inline.text.strip(), alts) if part))
    if not inline.images:
        return
    line = table.row_start
    if line is None or line >= len(state.lines):  # pragma: no cover - token.map 不会越出源文本
        where = "表头" if table.in_thead else f"数据第 {len(table.rows)} 行"
    else:
        where = f"源文件第 {line + 1} 行"
    tail = "alt 已并入该格" if alts else "且无 alt 可用"
    state.warn(
        ParseWarningCode.UNSUPPORTED_OBJECT,
        f"{where} 第 {len(cell)} 列的图片未取内容，{tail}",
    )


def _handle_inline(state: _State, token: Token) -> None:
    inline = _inline_parts(token)
    if inline.saw_html:
        state.warn(ParseWarningCode.UNSUPPORTED_OBJECT, "正文含内联 HTML，标签已剥离")
    text = inline.text.strip()

    table = state.table
    cell = table.cell if table is not None else None
    if table is not None and cell is not None:
        _merge_cell_text(state, table, cell, inline)
        return

    # 图片会被收成 ImagePlaceholder 节点（`_emit_images`），那种块并非「空」，
    # 再报一次 empty_block_skipped 等于把有产出的块说成丢了
    if state.heading_level is not None:
        level = state.heading_level
        state.heading_level = None
        if text:
            state.emit(Heading(text=text, level=level))
        elif not inline.images:
            state.skip_empty(f"{level} 级标题")
    elif state.in_paragraph:
        state.in_paragraph = False
        if text:
            _warn_broken_table(state, text)
            state.emit(Paragraph(text=text))
        elif not inline.images:
            state.skip_empty("段落")
    elif state.item_text is not None:
        if text:
            state.item_text = f"{state.item_text}\n{text}" if state.item_text else text
        elif not inline.images:
            state.skip_empty("列表项")
    elif text:
        # 没有开闭标记包住的 inline（例如裸行）仍按段落收，内容不该因为标记丢了而丢
        state.emit(Paragraph(text=text))
    _emit_images(state, inline.images)


def _handle_cell(state: _State, token: Token) -> None:
    table = state.table
    if table is None:
        return
    if token.type == "th_open":
        table.cell = table.header
    elif token.type == "td_open":
        # tr_open 已经建好当前行；没有行说明源表缺表头行，就地补一行而不是丢单元格
        if not table.rows:
            table.rows.append([])
        table.cell = table.rows[-1]
    else:
        table.cell = None


def _handle_block_open(state: _State, token: Token) -> None:
    kind = token.type
    if kind == "heading_open":
        state.heading_level = _heading_level(token.tag)
    elif kind == "paragraph_open" and state.item_text is None:
        state.in_paragraph = not state.list_stack
    elif kind == "bullet_list_open":
        _push_list(state, ordered=False)
    elif kind == "ordered_list_open":
        _push_list(state, ordered=True)
    elif kind == "list_item_open":
        _open_item(state)
    elif kind == "table_open":
        state.table = _TableState()
    elif kind == "thead_open" and state.table is not None:
        state.table.in_thead = True
    elif kind == "tr_open" and state.table is not None:
        state.table.row_start = None if token.map is None else token.map[0]
        if not state.table.in_thead:
            state.table.rows.append([])


def _finish_table(state: _State) -> None:
    table = state.table
    state.table = None
    if table is None:
        return
    width = len(table.header) or max((len(row) for row in table.rows), default=0)
    if width == 0:
        state.skip_empty("表格")
        return
    rows = tuple(_align(row, width) for row in table.rows)
    if not rows:
        # 只有表头的表：文字仍是内容，按单行表保留，不能让一段文本因为结构残缺而消失
        state.warn(ParseWarningCode.EMPTY_BLOCK_SKIPPED, "表格只有表头，按单行表保留")
        state.emit(Table(rows=(tuple(_align(table.header, width)),)))
        return
    ragged = sum(1 for row in table.rows if len(row) != width)
    if ragged:
        state.warn(
            ParseWarningCode.MERGED_CELL_FILLED,
            f"表格有 {ragged} 行的单元格数与表头不符，已按 {width} 列对齐",
        )
    state.emit(Table(rows=rows, header=tuple(table.header) or None))


def _align(row: list[str], width: int) -> tuple[str, ...]:
    """按表头宽度对齐：缺的补空串，多的截断。

    markdown-it 的表格规则已经会把短行补到分隔行声明的列数（本机实测：`| 甲 | 研发 |`
    对三列表头会多出一个空 inline），所以这里多数时候是空操作；留着是因为 IR 的
    `Table` 要求全表同宽，而「上游保证补齐」不该是我们的正确性依赖。
    """
    cells = list(row[:width])
    cells.extend([""] * (width - len(cells)))
    return tuple(cells)


def _check_row_width(state: _State) -> None:
    """行里的单元格比分隔行声明的列数多时，多出来的那几个没进 IR。

    markdown-it 直接不为它们生成 token（本机实测：两列表头的 `| 1 | 2 | 3 |` 里 `3`
    在 token 流和 HTML 里都不存在），所以这里只能留一条可数的告警——IR 里没有它，
    任何「从节点反推」的找回办法都不成立。
    """
    table = state.table
    if table is None or table.row_start is None:
        return
    start = table.row_start
    if start >= len(state.lines):  # pragma: no cover - token.map 不会越出源文本
        return
    row_line = _strip_line_markers(state.lines[start]).strip()
    raw_cells = len(_PIPE.split(row_line.strip("|").strip()))
    current = table.header if table.in_thead else (table.rows[-1] if table.rows else [])
    if raw_cells > len(current):
        state.warn(
            ParseWarningCode.TABLE_CELL_DROPPED,
            f"源文件第 {start + 1} 行有 {raw_cells} 个单元格，"
            f"超出声明列数的 {raw_cells - len(current)} 个未进入 IR",
        )


def _source_lines(text: str) -> tuple[str, ...]:
    """按 **markdown-it 的换行口径** 切行，让 `token.map` 的行号能回查源行。

    不能用 `str.splitlines()`：它多认六种换行符（见 `_LINE_BREAK` 注释），一旦正文里
    出现 U+2028 之类，`state.lines[n]` 就不是 `token.map` 指的那一行，
    `_check_row_width` 于是拿别的行数格子——该报的不报、不该报的报。
    """
    return tuple(_LINE_BREAK.sub("\n", text).split("\n"))


def _strip_line_markers(line: str) -> str:
    """反复剥掉行首的 `>` 与列表记号，回到表格规则实际看到的那段文本。

    markdown-it 在 blockquote / list 规则里把前缀剥掉后才把内层交给表格规则，
    所以「源里有几格」必须按剥完之后的样子数。循环而不是一次性匹配，是因为
    `> > |` 这类嵌套前缀要一层层剥，而第二层可能紧跟着竖线没有空格。
    """
    rest = line
    while (match := _LINE_MARKER.match(rest)) is not None:
        rest = rest[match.end() :]
    return rest


def _is_table_delimiter(line: str) -> bool:
    """形如 `| --- | :-: |` 的分隔行。GFM 只认「表头行 + 分隔行」这一组合。"""
    if "|" not in line:
        return False
    cells = _PIPE.split(_strip_line_markers(line).strip().strip("|").strip())
    return bool(cells) and all(_TABLE_DELIM_CELL.fullmatch(cell.strip()) for cell in cells)


def _warn_broken_table(state: _State, text: str) -> None:
    """段落里第二行是分隔行、各行都有竖线，却没能解析成表格：形状丢了必须留痕。

    markdown-it 在表头与分隔行的列数不符时**整块退回段落**，一个字都不丢，但表格
    这个事实从 IR 里消失了——分块层会把这段当散文切，问「这列是什么」也拿不到列名。
    判据要求「有分隔行」，否则任何带竖线的正文（对齐的命令输出、`a | b` 式的行内枚举）
    都会被说成表格没还原，误报比不发更可害。**列表项内的这种退化不在本条覆盖内**：
    `item_text` 会把多个段落拼成一串，行序不再与源行一一对应。

    只数「表头行起、连续带竖线的行」，不数整段：表格退化后 markdown-it 把后续正文一并吞进
    同一个段落（实测 `表头\\n分隔行\\n数据行\\n补充说明。` 是一个 inline），而那行正文本来
    就不属于表格。要求整段都有竖线会让这种最常见的形态（表格后面紧跟一段说明）漏报。
    """
    lines = text.split("\n")
    if len(lines) < 2 or not _is_table_delimiter(lines[1]):
        return
    rows = 2
    while rows < len(lines) and _PIPE.search(lines[rows]):
        rows += 1
    state.warn(
        ParseWarningCode.TABLE_NOT_RECOVERED,
        f"疑似表格的 {rows} 行未被识别为表格（多为表头与分隔行列数不符），已按正文保留",
    )


def _handle_close(state: _State, token: Token) -> None:
    kind = token.type
    if kind == "tr_close":
        _check_row_width(state)
    elif kind == "list_item_close":
        _close_item(state)
    elif kind in {"bullet_list_close", "ordered_list_close"}:
        _flush_list(state)
        if state.list_stack:
            state.list_stack.pop()
    elif kind == "thead_close" and state.table is not None:
        state.table.in_thead = False
    elif kind == "table_close":
        _finish_table(state)
    # heading/paragraph/blockquote 的闭标记不带信息：内容已在对应的 inline 里处理


def _handle_standalone(state: _State, token: Token) -> None:
    if token.type in {"fence", "code_block"}:
        # 四空格缩进与围栏都是代码块，markdown-it 分给两种 token 类型：缩进式没有
        # info 串（实测 `info == ""`），`_code_language` 因此自然返回 None。
        # 漏掉 `code_block` 的后果是整段代码不进 IR 且零告警，只有 char_count 少一截。
        _break_list_context(state)
        text = token.content.strip("\n")
        if text.strip():
            state.emit(Code(text=text, language=_code_language(token.info)))
        else:
            state.skip_empty("代码块")
    elif token.type == "html_block":
        _break_list_context(state)
        state.warn(ParseWarningCode.UNSUPPORTED_OBJECT, "含 HTML 块，标签已剥离")
        stripped = _strip_html(token.content)
        if stripped:
            state.emit(Paragraph(text=stripped))
    # hr 与注释不产出节点：它们没有可检索文本


def _strip_html(content: str) -> str:
    """去掉标签留下文字，标签位置换成空格，以免把两个词粘在一起。"""
    return " ".join(_HTML_TAG.sub(" ", content).split())


def _walk(state: _State, tokens: list[Token]) -> None:
    for token in tokens:
        kind = token.type
        if kind == "inline":
            _handle_inline(state, token)
        elif kind in _CELL_TOKENS:
            _handle_cell(state, token)
        elif kind.endswith("_open"):
            _handle_block_open(state, token)
        elif kind.endswith("_close"):
            _handle_close(state, token)
        else:
            _handle_standalone(state, token)


def _title_of(nodes: list[IRNode]) -> str | None:
    """取第一个标题作文档标题：这是 Markdown 惯例（首行 H1 即标题），不是推断结构。"""
    for node in nodes:
        if isinstance(node, Heading):
            return node.text
    return None


def _document(
    state: _State, *, source_format: SourceFormat, parser: str, parser_version: str, what: str
) -> ParsedDocument:
    if not has_retrievable_text(state.nodes):
        raise EmptyParseError(f"{what}解析后没有任何可检索内容")
    return ParsedDocument(
        source_format=source_format,
        parser=parser,
        parser_version=parser_version,
        nodes=tuple(state.nodes),
        title=_title_of(state.nodes),
        warnings=tuple(state.warnings),
    )


def _encoding_warnings(decoded: DecodedText) -> list[ParseWarning]:
    if not decoded.fell_back:
        return []
    return [
        ParseWarning(
            code=ParseWarningCode.FALLBACK_ENCODING,
            detail=f"正文按 {decoded.encoding} 解码，不是 UTF-8",
        )
    ]


def _source_version() -> str:
    """第三方版本号 + 本模块配置代次，例如 `4.3.0-r1`。

    代次是必须的：`_PARSER_MAX_NESTING` 这类配置决定**哪些正文进得了 IR**，只换配置
    不换版本号，需要重解析的旧版本就筛不出来。
    """
    from markdown_it import __version__ as markdown_it_version

    return f"{markdown_it_version}-r{_RULES_REVISION}"


def parse_markdown(text: str, *, decoded: DecodedText) -> ParsedDocument:
    """Markdown 文本 → IR。结构来自 token 树，不来自正则猜行。"""
    state = _State(warnings=_encoding_warnings(decoded), lines=_source_lines(text))
    try:
        tokens = _new_parser().parse(text)
    except Exception as exc:  # 第三方异常不外泄，但保留原因链
        raise ParseFailedError("Markdown 解析失败", detail=describe_exception(exc)) from exc
    _walk(state, tokens)
    _close_item(state)
    return _document(
        state,
        source_format=SourceFormat.MARKDOWN,
        parser=MARKDOWN_PARSER_ID,
        parser_version=_source_version(),
        what="Markdown",
    )


def parse_plain_text(text: str, *, decoded: DecodedText) -> ParsedDocument:
    """纯文本 → IR。按空行分块，段内换行保留，不推断任何结构。"""
    state = _State(warnings=_encoding_warnings(decoded))
    for block in _split_blocks(text):
        state.emit(Paragraph(text=block))
    return _document(
        state,
        source_format=SourceFormat.TEXT,
        parser=TEXT_PARSER_ID,
        parser_version=TEXT_PARSER_VERSION,
        what="纯文本",
    )


def _split_blocks(text: str) -> tuple[str, ...]:
    blocks: list[str] = []
    current: list[str] = []
    for line in text.splitlines():
        if line.strip():
            current.append(line.rstrip())
        elif current:
            blocks.append("\n".join(current))
            current = []
    if current:
        blocks.append("\n".join(current))
    return tuple(block for block in (item.strip() for item in blocks) if block)
