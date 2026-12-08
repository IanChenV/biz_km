r"""XLSX → IR。

一个工作表 = 一个 `Heading(level=1)` + 一张 `Table`。这是刻意的平铺：Excel 的「结构」是
单元格的几何关系，没有标题层级可言；造层级要靠猜（缩进？加粗？合并？）而猜错的层级会
一路带到分块层的章节栈里。工作簿标题也不进 IR——它与文件名重复，且大量台账根本不填。

下面每条口径都有本机 openpyxl 3.1.5 的实测出处（探针见提交信息），不是按 2.x 的旧印象写的：

- **不用 `read_only=True`。** 只读模式的 workbook **没有 `merged_cells` 属性**（合并信息直接
  丢），而且 `max_column` 会被「只设格式没赋值」的格子撑大（同一文件普通模式 6 列、只读 26 列）。
  代价可以付：20000 行 x 1 列实测 iter_rows 扫描普通模式 0.17s、只读 0.16s，没有差别。顺带的
  好处是普通模式的 `Workbook` 根本不持有 `_archive`（实测），没有需要 `close()` 的文件句柄——
  批量导入时不必担心 fd 累积。
- **内存按格计，且整本工作簿同时在内存里。** 实测一张满上限表（20000 行 x 200 列 = 400 万格，
  包 14MB）解析要 43.5-46.6s、峰值 RSS 1.09-1.11GB（两次跑，`/tmp/probe_xlsx_mem.py`），因为
  非只读模式给每个格都建一个 Cell 对象。`xlsx_max_rows` / `xlsx_max_cols` 是**每 sheet** 的口径，
  工作簿没有总量闸门——多 sheet 的大表按格数叠加，带公式时还要再多开一本 `data_only=True`。
  P3 排 worker 并发预算时必须按这个数算，或把默认上限调小；本层不自己限总格数，理由是「裁掉
  一部分 sheet」等于静默丢内容，与不截断的口径冲突。
- **`merged_cells.ranges` 是 `builtins.set`**，不可下标。必须按 `(min_row, min_col)` 排序再展开，
  否则 `merged_ranges` 的次序随进程哈希漂，`ir_sha256` 就不再可复现——而幂等摘要是 P3
  「内容没变就跳过重算」的唯一依据。
- **上限按扫描进度判，不按 `<dimension>` 判。** `ws.max_row` 会因纯格式单元格虚高（实测 A1 一个
  值 + F50 设格式 → max_row=50），拿它早退会误拒整张表；完全不拦又可能为一张撑满格式的空表分配
  上百万行。所以边扫边 `require_xlsx_rows(已扫行数)`：真超限行数的表在超界那一行就 413。
- **公式按 `data_type == "f"` 认，不按 `value.startswith("=")` 猜。** 写成文本的 `=1+1` 读回
  `data_type='s'`（实测），按前缀猜会把它报成「缺缓存值的公式」。数组公式的 `value` 是
  `ArrayFormula` **对象**，`str()` 带内存地址（实测），必须取 `.text`，否则地址会进 IR 并让
  同一份文件两次解析得到不同摘要。
- **取缓存值要再开一遍包**（`data_only=True`）。openpyxl 自己写出的公式没有缓存值，读出 `None`；
  Excel 存过的文件才有值。因此第二遍只在第一遍发现公式时才开，且「渲染后为空」一律记
  `formula_value_missing` 并保留公式串——留一串 `=SUM(B1:B9)` 至少能看出这格是算出来的，
  留空格子什么都看不出来。
- **值与显示分离**：百分比格存的是 `0.5`（显示才是 `50.00%`），`500.0` 读回是 `int 500`，
  `1e20` 读回是 `float` 且 `repr` 为 `1e+20`。还原显示格式要一整套数字格式引擎，P2 不做，
  因此 IR 里是底层值。`dt.date` 读回是带午夜的 `datetime`，所以时分秒全零时只输出日期，
  否则真实日期会被写成「2026-01-02 00:00:00」这种假时间。
- **空串与空格子不可区分**：`ws["A1"] = ""` 读回 `None`（实测），都归一成 `""`。
- **隐藏表不进 IR**：`sheet_state` 有 `visible`/`hidden`/`veryHidden`（实测前两种由
  `ws.sheet_state` 直接给出）。隐藏页在 Excel 里用户看不见，进了检索会让答案「引用一个看不见的
  区域」；但它是真丢内容，所以聚合成一条 `unsupported_object` 告警并带上表名。
- **批注与图表不进 IR，也不逐格检测**。批注文本只在 `cell.comment` 里（实测不会混进值，
  所以不会污染正文），但检测它要遍历每个 Cell 的属性——满上限时是四百万次属性访问。
  这是已知有损项，不记告警。

裁剪只做首尾：整行/整列全空才裁（Excel 的 dimension 常带一尾空行空列），中间的空洞保留——
它可能是有意的分隔，裁掉会把上下两块在 IR 里贴成一块。合并区域的坐标跟着裁剪偏移重算，写法与
`docx.py` 一致：`r4c1-c3` 是第 4 行第 1 到 3 列同来自一个格，`r5c4` 是「上面那格的纵向延续」。
"""

from __future__ import annotations

import datetime as dt
import io
from dataclasses import dataclass, field
from typing import Any

from openpyxl import load_workbook

from .errors import EmptyParseError, ParseFailedError, describe_exception
from .ir import (
    Heading,
    IRNode,
    ParsedDocument,
    ParseWarning,
    ParseWarningCode,
    SourceFormat,
    Table,
)
from .limits import ParseLimits
from .serialize import has_retrievable_text

__all__ = ["parse_xlsx"]

XLSX_PARSER_ID = "openpyxl"
#: 口径修订号：解析规则改了就要 +1，它进 `parser_version`，是「哪些版本需要重解析」的依据
_RULES_REVISION = 1

_FORMULA_TYPE = "f"
_HIDDEN_STATES = frozenset({"hidden", "veryHidden"})
#: 空白表名（`ws.title = "   "` 是合法文件；实测 `""` 会被 openpyxl 直接拒掉）
_ANONYMOUS_SHEET_LABEL = "工作表 {}"
#: 告警文案里最多列几个表名，剩下的用「等 N 个」收尾，避免 detail 撑爆日志
_MAX_LISTED_SHEETS = 3
#: `1e16` 以上整数值浮点不再转成整数文本，否则会写出 `10000000000000000` 这种假精确
_INT_SAFE_ABS = 1e16


def _source_version() -> str:
    import openpyxl

    return f"{openpyxl.__version__}-r{_RULES_REVISION}"


@dataclass
class _SheetData:
    """一个可见工作表在解析途中的中间态（产出仍是不可变 IR 节点）。"""

    title: str
    #: 在工作簿 `worksheets` 里的下标，第二遍取缓存值时按它对齐（表名可能重复于隐藏表）
    index: int
    grid: list[list[str]] = field(default_factory=list)
    #: 公式格的 1 基坐标
    formulas: list[tuple[int, int]] = field(default_factory=list)
    #: 已按 (min_row, min_col) 排序的合并区域 (min_row, min_col, max_row, max_col)
    merges: list[tuple[int, int, int, int]] = field(default_factory=list)
    #: 回填出来的区域 (行, 起始列, 结束列, 是否锚点行)，坐标在裁剪前
    regions: list[tuple[int, int, int, bool]] = field(default_factory=list)


@dataclass
class _State:
    nodes: list[IRNode] = field(default_factory=list)
    warnings: list[ParseWarning] = field(default_factory=list)
    #: 文档标题 = 第一个进了 IR 的 sheet 名（可能是第二张表：首张也许隐藏或全空）
    title: str | None = None
    missing_formulas: int = 0
    merged_regions: int = 0
    blank_sheets: int = 0
    hidden_sheets: list[str] = field(default_factory=list)
    anonymous_titles: int = 0

    def warn(self, code: ParseWarningCode, detail: str) -> None:
        self.warnings.append(ParseWarning(code=code, detail=detail))

    def emit(self, node: IRNode) -> None:
        self.nodes.append(node)


def _open(raw: bytes, *, data_only: bool = False) -> Any:
    """打开工作簿。**不传 `read_only`**，理由见模块 docstring 第一条。"""
    try:
        return load_workbook(io.BytesIO(raw), data_only=data_only)
    except Exception as exc:  # 坏 ZIP、被截断的包、读不动的部件都从这里出去
        raise ParseFailedError("XLSX 打开失败", detail=describe_exception(exc)) from exc


def _render(value: Any) -> str:
    """一个单元格值 → 文本。类型分派集中在这一处，`_formula_source` 也复用它。"""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    # datetime 是 date 的子类，必须先判带时间的
    if isinstance(value, dt.datetime):
        if (value.hour, value.minute, value.second) == (0, 0, 0):
            return value.strftime("%Y-%m-%d")
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, dt.date):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, dt.time):
        return value.strftime("%H:%M:%S")
    # 时长在文件里就是 timedelta（实测 `data_type='d'`、格式 `[hh]:mm:ss`），不接会渲染成空串
    if isinstance(value, dt.timedelta):
        return str(value)
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, float):
        return _float_text(value)
    if isinstance(value, int):
        return str(value)
    # 剩下的只有带 `.text` 的公式类对象（ArrayFormula）。未知形态返回空串而不是对象 repr：
    # repr 里的内存地址会让同一份文件两次解析得到不同的 `ir_sha256`。
    return _formula_source(value)


def _float_text(value: float) -> str:
    """整数值写成整数文本，其余用 `repr`（最短往返表示），不用 `str` 以外的猜测。"""
    if value.is_integer() and abs(value) < _INT_SAFE_ABS:
        return str(int(value))
    return repr(value)


def _formula_source(value: Any) -> str:
    """公式格的「源码」，形如 `=SUM(B1:B2)`。

    普通公式的 value 是串；数组公式的 value 是 `ArrayFormula` 对象，`str()` 带内存地址
    （实测），所以取 `.text`。两种形态 openpyxl 读回时都已补上前导 `=`——实测注入的
    `<f t="array">SUM(B1:B2)</f>`（XML 里没有 `=`）读回 `.text` 是 `=SUM(B1:B2)`——
    因此这里不再自行补，免得将来变成 `==SUM(...)`。认不出来的形态返回空串，让调用方按
    「拿不到值」处理。
    """
    if isinstance(value, str):
        return value.strip()
    text = getattr(value, "text", None)
    return text.strip() if isinstance(text, str) else ""


def _sheet_title(state: _State, sheet: Any, index: int) -> str:
    name = str(sheet.title).strip()
    if name:
        return name
    state.anonymous_titles += 1
    return _ANONYMOUS_SHEET_LABEL.format(index + 1)


def _merge_bounds(sheet: Any) -> list[tuple[int, int, int, int]]:
    """合并区域按左上角排序。`ranges` 是 set（实测），不排序结果就不可复现。"""
    return sorted(
        (int(r.min_row), int(r.min_col), int(r.max_row), int(r.max_col))
        for r in sheet.merged_cells.ranges
    )


def _scan(
    sheet: Any, title: str, limits: ParseLimits
) -> tuple[list[list[str]], list[tuple[int, int]]]:
    """一个 sheet → 文本网格 + 公式格坐标。公式此刻存的是公式串。"""
    grid: list[list[str]] = []
    formulas: list[tuple[int, int]] = []
    for row_index, row in enumerate(sheet.iter_rows()):
        # 上限判「已扫行数」而不是 max_row：见模块 docstring 第三条
        limits.require_xlsx_rows(row_index + 1, sheet_name=title)
        limits.require_xlsx_cols(len(row), sheet_name=title)
        cells: list[str] = []
        for col_index, cell in enumerate(row):
            if cell.data_type == _FORMULA_TYPE:
                formulas.append((row_index + 1, col_index + 1))
                cells.append(_formula_source(cell.value))
            else:
                cells.append(_render(cell.value))
        grid.append(cells)
    _normalize_width(grid)
    return grid, formulas


def _normalize_width(grid: list[list[str]]) -> None:
    """补齐成矩形。IR 要求各行列数一致，而稀疏行的长度不保证相同。"""
    if not grid:
        return
    width = max(len(row) for row in grid)
    for row in grid:
        row.extend([""] * (width - len(row)))


def _collect(state: _State, book: Any, limits: ParseLimits) -> list[_SheetData]:
    sheets: list[_SheetData] = []
    for index, sheet in enumerate(book.worksheets):
        title = _sheet_title(state, sheet, index)
        if str(sheet.sheet_state) in _HIDDEN_STATES:
            state.hidden_sheets.append(title)
            continue
        grid, formulas = _scan(sheet, title, limits)
        sheets.append(
            _SheetData(
                title=title,
                index=index,
                grid=grid,
                formulas=formulas,
                merges=_merge_bounds(sheet),
            )
        )
    return sheets


def _resolve_formulas(raw: bytes, sheets: list[_SheetData], state: _State) -> None:
    """第二遍只为拿公式的缓存值；没有公式就一趟都不多开。"""
    if not any(data.formulas for data in sheets):
        return
    cached = _open(raw, data_only=True)
    for data in sheets:
        target = cached.worksheets[data.index]
        for row, column in data.formulas:
            text = _render(target.cell(row=row, column=column).value)
            if text:
                data.grid[row - 1][column - 1] = text
            else:
                state.missing_formulas += 1


def _fill_merges(data: _SheetData, state: _State) -> None:
    """合并区域的值回填到每一个被盖住的格子，并记下回填来源。

    openpyxl 只把值放在左上角（实测 A1:B3 只有 A1 有值，其余格是 `None`），不回填就是
    一张「一列有值、其余全空」的假表，检索时那行只剩一个词。

    锚点格自己不算「回填」：横向跨度的锚点行要记（那一行的其余列确实是复制出来的），
    而单列纵向合并的锚点行不记——它本来就装着值。这一口径与 `docx.py` 一致，分块层只有一处
    解释 `merged_ranges` 的代码。

    两处 `_in_grid` 与那个 `min()` 是防御性的，自写自读的文件里打不到：实测注入
    `<mergeCell ref="A1:C9"/>` 后 openpyxl 会替被盖住的每一格建 `MergedCell`，`max_row` 随之
    涨到 9，网格因此总是覆盖合并区域（探针 /tmp/probe_xlsx3.py）。真实包里的越界形态未验证，
    而「跳过这一块」比 IndexError 冒成 500 好，所以留着。
    """
    for min_row, min_col, max_row, max_col in data.merges:
        if not _in_grid(data.grid, min_row, min_col):
            continue
        anchor = data.grid[min_row - 1][min_col - 1]
        if not anchor:
            continue  # 左上角本来就空：没有值被回填，记进 merged_ranges 只会误导排查
        state.merged_regions += 1
        for row in range(min_row, max_row + 1):
            if not _in_grid(data.grid, row, min_col):
                continue
            hi_col = min(max_col, len(data.grid[row - 1]))
            for column in range(min_col, hi_col + 1):
                data.grid[row - 1][column - 1] = anchor
            data.regions.append((row, min_col, hi_col, row == min_row))
    data.regions.sort()


def _in_grid(grid: list[list[str]], row: int, column: int) -> bool:
    return 0 < row <= len(grid) and 0 < column <= len(grid[row - 1])


def _trim(grid: list[list[str]]) -> tuple[list[list[str]], int, int]:
    """裁掉首尾的空行空列，返回新表与 (行偏移, 列偏移)。

    只裁首尾，中间的空行空列保留——Excel 里的空行常是有意的分隔，裁掉会把上下两块在 IR 里
    贴成一块，而分块层再也还原不出「这里断过」。

    不必为合并区域额外留行：`_fill_merges` 把锚点值铺进它盖住的每一格，那些格随即就算有内容，
    所以 `merged_ranges` 的坐标总是落在表内。这条不变量由
    `test_regions_from_several_merges_come_out_in_grid_order` 钉住——下游按坐标标记合并格时
    越界与否全看它，因此改动 `_fill_merges` 的填充范围前要重看这里。
    """
    rows = [index for index, row in enumerate(grid) if any(row)]
    if not rows:
        return [], 0, 0
    # `_normalize_width` 已把网格补成矩形，任取一行的长度即是列数
    columns = [position for position in range(len(grid[0])) if any(row[position] for row in grid)]
    first_row, last_row = rows[0], rows[-1]
    first_col, last_col = columns[0], columns[-1]
    kept = [row[first_col : last_col + 1] for row in grid[first_row : last_row + 1]]
    return kept, first_row, first_col


def _spell(
    regions: list[tuple[int, int, int, bool]], row_offset: int, col_offset: int
) -> tuple[str, ...]:
    """把回填区域写成 IR 的文本坐标，口径与 `docx._merge_range` 一致。"""
    spelled: list[str] = []
    for row, start, end, is_anchor in regions:
        line = row - row_offset
        first = start - col_offset
        last = end - col_offset
        if is_anchor and first == last:
            continue
        spelled.append(f"r{line}c{first}" if first == last else f"r{line}c{first}-c{last}")
    return tuple(spelled)


def _emit_sheet(state: _State, data: _SheetData) -> None:
    rows, row_offset, col_offset = _trim(data.grid)
    if not rows:
        state.blank_sheets += 1
        return
    if state.title is None:
        # 文档标题取第一个「进了 IR 的」表名，而不是 worksheets[0]：首张表可能是隐藏页或空表
        state.title = data.title
    state.emit(Heading(level=1, text=data.title, page=None))
    state.emit(
        Table(
            rows=tuple(tuple(row) for row in rows),
            page_start=None,
            page_end=None,
            merged_ranges=_spell(data.regions, row_offset, col_offset),
        )
    )


def _named_list(names: list[str]) -> str:
    shown = "、".join(repr(name) for name in names[:_MAX_LISTED_SHEETS])
    rest = len(names) - min(len(names), _MAX_LISTED_SHEETS)
    return f"{shown} 等 {len(names)} 个" if rest > 0 else shown


def _aggregate_warnings(state: _State) -> None:
    """按文档聚合：逐格留一条会让一张大表产出上万条一模一样的告警。"""
    if state.missing_formulas:
        state.warn(
            ParseWarningCode.FORMULA_VALUE_MISSING,
            f"{state.missing_formulas} 个公式没有缓存值，IR 里保留的是公式文本而不是结果",
        )
    if state.merged_regions:
        state.warn(
            ParseWarningCode.MERGED_CELL_FILLED,
            f"{state.merged_regions} 处合并区域的值由回填得到，见各表的 merged_ranges",
        )
    if state.hidden_sheets:
        state.warn(
            ParseWarningCode.UNSUPPORTED_OBJECT,
            f"{len(state.hidden_sheets)} 个隐藏工作表未进 IR：{_named_list(state.hidden_sheets)}",
        )
    if state.blank_sheets:
        state.warn(
            ParseWarningCode.EMPTY_BLOCK_SKIPPED,
            f"{state.blank_sheets} 个工作表没有任何非空单元格，未产出节点",
        )
    if state.anonymous_titles:
        state.warn(
            ParseWarningCode.HEADING_INFERRED,
            f"{state.anonymous_titles} 个工作表名去空白后为空，标题按序号生成",
        )


def parse_xlsx(raw: bytes, limits: ParseLimits) -> ParsedDocument:
    """XLSX 字节 → IR。行数与列数上限由本函数判定，故直接接分派协议的第二参数。"""
    book = _open(raw)
    state = _State()
    sheets = _collect(state, book, limits)
    _resolve_formulas(raw, sheets, state)
    for data in sheets:
        _fill_merges(data, state)
        _emit_sheet(state, data)
    _aggregate_warnings(state)

    if not has_retrievable_text(state.nodes):
        raise EmptyParseError("XLSX 解析后没有任何可检索内容")
    nodes = tuple(state.nodes)
    return ParsedDocument(
        source_format=SourceFormat.XLSX,
        parser=XLSX_PARSER_ID,
        parser_version=_source_version(),
        nodes=nodes,
        title=state.title,
        # 工作簿没有「页」这个量；分页由打印设置决定，硬猜会让引用页码整体偏移
        page_count=None,
        warnings=tuple(state.warnings),
    )
