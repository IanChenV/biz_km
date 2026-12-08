"""文本型 PDF → IR。扫描件在 P2 只检测、不 OCR。

与 DOCX 适配器相反，这里**不绕过** `pdfplumber`：它的 `Page` 给的就是我们要的事实
（字符坐标、行、表格网格），而 PDF 没有可读的结构声明。真正的复杂度不在「怎么取字」，
在下面这些口径——每一条都有 2026-12-08 离线探针的实测出处（版式与表格三轮，CID 字体一档另有
`/tmp/probe_pdf_cid*.py`），凭印象写会静默出错：

- **页码取 `page.page_number`**（实测从 1 开始），不自己 `index + 1`：IR 的页码口径与
  `Chunk.page_start` 必须一致，偏移一页不会报错，只会让引用页码整体错一页。
- **`top` 是距页顶的距离**（PDF 原点在左下，但 pdfplumber 已翻过）：按 `top` 升序即视觉
  自上而下。行与表格的相对顺序靠这个键合并，不靠库的输出顺序。
- **表格 bbox 内的行同样出现在 `extract_text_lines()` 里**：不剔除，同一份文字会既进 `Table`
  又进 `Paragraph`，检索里就是重复块（这是最容易写错、也最难发现的一条）。但剔除只能**按字符、
  按非空单元格**判，不能按「整行 + 表格 bbox」判：r2 之前就是后者，于是「与表格同一水平带、
  端头伸出表格」的正文行整行消失——超出格子的半截 `Table` 不认，行又被判成了表格内容，
  且零告警（实测 `straddling_line_page` 上 `"TAILTEXT" in str(doc.nodes)` 为 False）。字符归属
  与 `Table.extract` 用同一个判据（字符水平/垂直中点落在单元格框内，`table.py:426-432`），
  这样「被表格认领的字符」与「进了 Table 节点的字符」是同一个集合；空单元格不认领，
  因为它的字在 `extract()` 里没有落点，认领了就是真丢。
- **合并格给 `None`、空单元格给 `''`**（完整框线下实测为 `''`）：两者可区分，所以值按
  `None` 的连续跨度向左回填到整个区域（与 DOCX/XLSX 同一口径），`merged_ranges` 也只在这里落；
  把 `''` 也算成合并会让每张没填满的表都在谎报回填。
- **首行不当表头**：PDF 里没有 `w:tblHeader` 那样的声明，「看着像表头」是猜的，猜错会给
  分块层加错前缀。表头文字仍在 `rows` 里，不丢内容，因此不需要告警（与 DOCX 同一口径）。
- **标题只能按字号推断**：所以每个 PDF 标题都计进 `heading_inferred`——「这篇有 12 个标题
  是我推的」必须是可查的事实，否则章节面包屑错了也无人知道。
- **不调用 `to_image()`**：渲染整页位图只为「这页有没有内容」会在 800 页的件上吃掉几百 MB，
  而 P2 不做 OCR，`page.images / page.rects` 的计数足够判出「没有文本层」。
- **字形映射缺失会静默产出占位符**：Type0 + Identity-H 且子集里没有 `ToUnicode` 时，pdfminer 对
  映射不到的 CID 直接吐 `(cid:N)` 字面量（实测 `/tmp/probe_pdf_cid3.py`），文本非空也不报错——
  放着不管就是一份「解析成功」的垃圾进索引。所以按**进 IR 的文本**里 `(cid:` 的出现次数聚合成一条
  `glyph_not_mapped`，占位符原样保留（删掉只会得到一段缺字的正文，更难排查）。判据用占位符而不是
  「字体是不是 CID 字体」：`STSong-Light` 的件也没有 `ToUnicode`，但 CMap 可反查，抽出的是正常汉字。

四条**已知局限**，P2 明确不解；前三条也是刻意**不发** `table_not_recovered` 告警的原因：

1. 无框线的对齐列抽不出表格（实测 `extract_tables()` 为 `[]`，`text` 策略返回 `None`），
   双栏版式会被逐行横向拼接成 `'LEFT LINE ONE RIGHT LINE ONE'`。文字一个不少，结构丢失。
2. 「只有横线」与「只有竖线」的页也抽不出表格，而这两类在正文里极常见（段落分隔线、栏线）。
   因此不存在一个「有网格几何却抽不出表」的可靠触发条件：能画出闭合网格的页 pdfplumber
   基本都抽得出（实测 3 横 3 竖的开放网格照样抽出表格），抽不出的页与正文段落无法区分。
   发一条永不触发或大面积误报的告警，比不发更可害——宁可用测试钉住行为并写进局限。
3. 跨页表格不合并（实测每页各一张）：合并要猜「这页首行是不是上页的续表」，猜错的表比两张
   表更难排查。
4. 字形映射只认得出「映射不到」（`(cid:N)` 占位符），认不出「映射错了」：错位给出的是不相干
   却形似正常的汉字（实测 GB1 排序下 CID 4664 / 5445 → 「综啐」），本层无从判。这类件必须拿
   真实样本冒烟才能发现，`glyph_not_mapped` 的数量为 0 **不等于**文本正确。
"""

from __future__ import annotations

import io
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from statistics import median
from typing import Any

import pdfplumber
from pdfplumber import utils
from pdfplumber.page import Page

from ...core.errors import AppError
from .errors import EmptyParseError, ParseFailedError, describe_exception
from .ir import (
    HEADING_LEVEL_MAX,
    HEADING_LEVEL_MIN,
    Heading,
    ImagePlaceholder,
    IRNode,
    NoTextReason,
    Paragraph,
    ParsedDocument,
    ParseWarning,
    ParseWarningCode,
    SourceFormat,
    Table,
)
from .limits import ParseLimits
from .serialize import has_retrievable_text

__all__ = ["PDF_PARSER_ID", "parse_pdf"]

#: 写进 DocumentVersion.parser 的标识
PDF_PARSER_ID = "pdfplumber"
#: 本模块规则的代次，拼进 `parser_version`（第三方版本号不会替我们的抽取口径变更说话）。
#: r2 = 新增 `glyph_not_mapped` 告警；r3 = 表格内容的剔除从「整行 + bbox」改成「字符 + 非空
#: 单元格」，修掉与表格同一水平带的正文行整行消失（见模块 docstring 第 3 条）。抬这一位会让
#: **所有** PDF 的 `ir_sha256` 变化从而被筛成「需重解析」，包括那些没有 CID 问题、也没有跨表
#: 正文的件——刻意不挑「只重跑受影响的文档」，因为受影响与否只有解析一遍才知道，而漏掉一份把
#: 占位符当正文、或把整行正文当表格吃掉的件，比多跑一遍贵得多。
_RULES_REVISION = 3
#: pdfminer 对映射不到 Unicode 的 CID 输出字面量 `(cid:N)`（实测 `/tmp/probe_pdf_cid3.py`）。
#: 只匹配这个形状，不按「字体是 CID 字体」判：STSong-Light 没有 ToUnicode 但 CMap 可反查，
#: 抽出来是正常汉字，按字体判会让每份中文 PDF 都在误报
_CID_LITERAL_RE = re.compile(r"\(cid:\d+\)")

#: 行首字号达到本页正文的这么倍才算标题。12pt 表题 / 11pt 正文只差 9%，必须落在阈值外；
#: 16pt 与 20pt 相对 11/12pt 正文都在 1.3 以上，取值在两档实测之间
_HEADING_SIZE_RATIO = 1.15
#: 行间隙超过「本页中位行高的此倍数」即断段。实测同段两行间隙 2.0、跨段 43.0
_PARAGRAPH_GAP_FACTOR = 1.5
#: 导出器写进 metadata 的占位值（reportlab 默认 `Title='untitled'`、`Author='anonymous'`）。
#: 不判掉就会把 "untitled" 当成文档标题，并顺着章节面包屑进检索
_PLACEHOLDER_METADATA = frozenset({"", "untitled", "anonymous", "unspecified", "no title"})
#: 字号归并精度：同一字号在不同字符上的浮点值有 1e-6 级抖动，不折算会把一段拆成多段
_SIZE_PRECISION = 1


@dataclass
class _State:
    """单次解析的可变累加器。产出仍然是不可变 IR 节点。"""

    nodes: list[IRNode] = field(default_factory=list)
    warnings: list[ParseWarning] = field(default_factory=list)
    #: 下面是「按文档聚合」的计数：逐段留一条告警会让一篇长文产出上百条一模一样的记录
    inferred_headings: int = 0
    clamped_headings: int = 0
    merged_regions: int = 0
    empty_pages: int = 0
    unmapped_glyphs: int = 0

    def warn(self, code: ParseWarningCode, detail: str, page: int | None = None) -> None:
        self.warnings.append(ParseWarning(code=code, detail=detail, page=page))

    def emit(self, node: IRNode) -> None:
        self.nodes.append(node)


#: `(x0, top, x1, bottom)`，与 pdfplumber 的 bbox 口径一致
_Box = tuple[float, float, float, float]


@dataclass(frozen=True)
class _Line:
    """一行（或一行中被表格切剩下的一个片段）文本。

    `text` 与垂直范围参与分段与层级，`x0` 只作同一 `top` 上的排序键（左到右）。
    """

    text: str
    top: float
    bottom: float
    x0: float
    size: float


@dataclass(frozen=True)
class _RawTable:
    #: `Table.bbox` 的口径是 `(x0, top, x1, bottom)`（实测）
    bbox: _Box
    rows: tuple[tuple[str | None, ...], ...]
    #: **有字**的单元格框。正文的剔除只按这些框判，不按 `bbox` 判（模块 docstring 第 3 条）
    filled: tuple[_Box, ...]

    @property
    def top(self) -> float:
        return self.bbox[1]


@dataclass(frozen=True)
class _HeadingDraft:
    page: int
    size: float
    text: str


@dataclass(frozen=True)
class _TextDraft:
    page: int
    text: str


@dataclass(frozen=True)
class _TableDraft:
    page: int
    rows: tuple[tuple[str | None, ...], ...]


@dataclass(frozen=True)
class _ImageDraft:
    page: int


#: 一页抽出来的中间产物。层级要等全篇字号排完序才能定，所以先落草稿再统一组装
_Draft = _HeadingDraft | _TextDraft | _TableDraft | _ImageDraft


def _source_version() -> str:
    return f"{pdfplumber.__version__}-r{_RULES_REVISION}"


def _size_of(chars: Sequence[dict[str, Any]]) -> float:
    """一行可能混着字重与上标，取**按字符数最多**的那个字号（众数）。"""
    weights: Counter[float] = Counter()
    for char in chars:
        weights[round(float(char["size"]), _SIZE_PRECISION)] += 1
    if not weights:
        return 0.0
    size, _ = max(weights.items(), key=lambda item: (item[1], item[0]))
    return size


def _page_lines(raw_lines: Sequence[dict[str, Any]], cells: Sequence[_Box]) -> tuple[_Line, ...]:
    """行记录（实测键：`bottom/chars/text/top/x0/x1`）→ 正文行。

    `cells` 是本页所有**非空**单元格的框：落进某个框的字符不算正文，剩下的按连续片段各自成行。
    被表格切开的正文行两个片段都要留，顺序仍是左到右。一行整行都在格子里就没有正文产出——
    但**这不代表该页没有文字层**，所以「扫描页」的判定留在调用方按 `raw_lines` 判。
    """
    lines: list[_Line] = []
    for raw in raw_lines:
        chars: tuple[dict[str, Any], ...] = tuple(raw.get("chars") or ())
        outside = [not _in_a_cell(char, cells) for char in chars]
        if not any(outside):
            continue  # 整行都是表格内容：`Table` 节点已经表达过它了
        if all(outside):
            # 与表格无交集的行沿用库给的整行文本与包围盒，不改一个字的重建方式
            line = _whole_line(raw)
            if line is not None:
                lines.append(line)
            continue
        lines.extend(
            piece
            for piece in (_span_of_run(run) for run in _kept_runs(chars, outside))
            if piece is not None
        )
    return tuple(sorted(lines, key=lambda line: (round(line.top, 2), round(line.x0, 2))))


def _whole_line(raw: dict[str, Any]) -> _Line | None:
    text = str(raw.get("text") or "").strip()
    if not text:  # pragma: no cover - `strip=True` 的行正则要求非空白内容，库不给空行
        return None
    return _Line(
        text=text,
        top=float(raw["top"]),
        bottom=float(raw["bottom"]),
        x0=float(raw["x0"]),
        size=_size_of(tuple(raw.get("chars") or ())),
    )


def _span_of_run(chars: Sequence[dict[str, Any]]) -> _Line | None:
    """一行的一个连续片段 → 一条正文行。

    文本必须交给 `utils.extract_text` 重建：`extract_text_lines()` 给的 `chars` **不含**词间
    补出来的空格（实测 `'name dept city'` 逐字符拼接得 `'namedeptcity'`），直接拼会粘出检索里
    不存在的词形。`Table.extract` 对单元格做的正是同一件事，两侧口径由此一致。
    """
    if not chars:
        return None
    text = utils.extract_text(list(chars)).strip()
    if not text:
        return None
    return _Line(
        text=text,
        top=min(float(char["top"]) for char in chars),
        bottom=max(float(char["bottom"]) for char in chars),
        x0=min(float(char["x0"]) for char in chars),
        size=_size_of(chars),
    )


def _kept_runs(
    chars: Sequence[dict[str, Any]], outside: Sequence[bool]
) -> tuple[tuple[dict[str, Any], ...], ...]:
    """按「是否正文」把一行的字符切成连续片段（被表格占用的位置断开）。"""
    runs: list[list[dict[str, Any]]] = []
    for char, is_outside in zip(chars, outside, strict=True):
        if not runs or not is_outside:
            runs.append([])
        if is_outside:
            runs[-1].append(char)
    return tuple(tuple(run) for run in runs)


def _page_tables(page: Page) -> tuple[_RawTable, ...]:
    """有框线表格。全空表（一个字符都没有）不产出，也不占用剔除区间。

    排序键是 bbox 的 `top`，因为 `find_tables()` 的顺序按单元格数量而非版面（`find_table`
    自己就是按 `-len(cells)` 挑「最大」的那张）——同页两张表必须按视觉顺序进 IR。
    """
    found: list[_RawTable] = []
    for table in page.find_tables():
        grid = table.extract()
        rows = tuple(tuple(row) for row in grid)
        if not rows or not any(cell for row in rows for cell in row):
            continue
        box = table.bbox
        found.append(
            _RawTable(
                bbox=(float(box[0]), float(box[1]), float(box[2]), float(box[3])),
                rows=rows,
                filled=_filled_cells(table, grid),
            )
        )
    return tuple(sorted(found, key=lambda item: round(item.top, 2)))


def _filled_cells(table: Any, grid: Sequence[Sequence[str | None]]) -> tuple[_Box, ...]:
    """`extract()` 里**有字**的那些单元格的框。

    两个对齐关系是实测的（`table.py:434-451`）：`grid[i]` 与 `table.rows[i].cells` 逐列对齐，
    合并格在两处都是 `None`。判「有没有字」用 `grid` 而不是用框：认领一个抽不出字的框，等于把
    那段字符同时从 `Table` 和 `Paragraph` 里抹掉。
    """
    boxes: list[_Box] = []
    for values, row in zip(grid, table.rows, strict=True):
        for value, cell in zip(values, row.cells, strict=True):
            if cell is None or not (value or "").strip():
                continue
            boxes.append((float(cell[0]), float(cell[1]), float(cell[2]), float(cell[3])))
    return tuple(boxes)


def _in_a_cell(char: dict[str, Any], cells: Sequence[_Box]) -> bool:
    """字符是否被某个非空单元格认领。

    判据逐条照抄 `Table.extract` 的 `char_in_bbox`（`table.py:426-432`）：取字符的水平/垂直中点，
    `>= 左/上` 且 `< 右/下`。必须与它**完全一致**，否则「被表格认领的字符」与「进了 `Table`
    节点的字符」两个集合会错开——错开的一侧是重复入库，另一侧是静默丢失。
    """
    h_mid = (float(char["x0"]) + float(char["x1"])) / 2
    v_mid = (float(char["top"]) + float(char["bottom"])) / 2
    return any(x0 <= h_mid < x1 and top <= v_mid < bottom for x0, top, x1, bottom in cells)


def _is_cjk(char: str) -> bool:
    code = ord(char)
    return (
        0x3000 <= code <= 0x303F  # CJK 标点（。、「）
        or 0x3400 <= code <= 0x4DBF  # 扩展 A
        or 0x4E00 <= code <= 0x9FFF  # 基本汉字
        or 0xF900 <= code <= 0xFAFF  # 兼容表意
        or 0xFF00 <= code <= 0xFF60  # 全角形式
    )


def _join_lines(lines: Sequence[_Line]) -> str:
    """把被排版折断的行拼回一段。

    英文换行必须补空格（否则 `days.Receipts` 这种词形会伤检索），中文换行**不能**补
    （否则「发 票」变成两个词）。判据只看拼接处的两个字符，够用且不猜语言。
    """
    joined = lines[0].text
    for line in lines[1:]:
        boundary = "" if _is_cjk(joined[-1]) and _is_cjk(line.text[0]) else " "
        joined = f"{joined}{boundary}{line.text}"
    return joined


def _split_paragraphs(lines: Sequence[_Line]) -> tuple[tuple[_Line, ...], ...]:
    """按行间隙与字号变化断段。

    阈值来自本页的中位行高，而不是绝对值：同一份文档里标题行高 20、正文 11，用固定磅值
    会把大字号正文拆成每行一段。字号变化也断段——脚注（8pt）紧贴在正文下面 4.4 的位置，
    只看行距就会把脚注并进正文句子。
    """
    if not lines:
        return ()
    gap_limit = median(line.bottom - line.top for line in lines) * _PARAGRAPH_GAP_FACTOR
    groups: list[list[_Line]] = [[lines[0]]]
    for previous, line in pairwise(lines):
        if line.top - previous.bottom > gap_limit or line.size != previous.size:
            groups.append([line])
        else:
            groups[-1].append(line)
    return tuple(tuple(group) for group in groups)


def _body_size(lines: Sequence[_Line]) -> float:
    """本页正文的字号 = 按字符数加权的众数。

    用字符数而不是行数：一页三行正文加一个两行的表格标题，按行数算会把标题字号当正文。
    """
    weights: Counter[float] = Counter()
    for line in lines:
        weights[line.size] += len(line.text)
    if not weights:
        return 0.0
    size, _ = max(weights.items(), key=lambda item: (item[1], item[0]))
    return size


def _page_drafts(page: Page) -> tuple[_Draft, ...]:
    """一页 → 按视觉顺序排好的草稿。"""
    number = page.page_number
    tables = _page_tables(page)
    # 「有没有文字层」只能按库给的行判，不能按过滤后的正文行判：整页只有一张表的版式
    # （表单、封面、目录页）正文行为空，把它当扫描页就同时丢了表格并谎报「待 OCR」
    raw_lines = page.extract_text_lines()

    if not raw_lines:
        # 没有文字层：位图页或整页底色。有图像/矩形才算扫描页，只有线条的是版式装饰
        return (_ImageDraft(page=number),) if (page.images or page.rects) else ()

    lines = _page_lines(raw_lines, tuple(box for table in tables for box in table.filled))

    drafts: list[tuple[float, _Draft]] = [
        (table.top, _TableDraft(page=number, rows=table.rows)) for table in tables
    ]
    # 正文众数只在表格外的行上算：表格字号通常比正文小 1-2pt，把表格里那几十个字算进来
    # 会把「正文」定成表格字号，于是一张 12pt 表题相对它就大了 20%，被升成章节标题
    # 表格字符已在 `_page_lines` 里按单元格剔过，这里剩下的都是正文
    outside = lines
    body = _body_size(outside)
    for group in _split_paragraphs(outside):
        first = group[0]
        text = _join_lines(group)
        draft: _Draft
        if body and first.size >= body * _HEADING_SIZE_RATIO:
            draft = _HeadingDraft(page=number, size=first.size, text=text)
        else:
            draft = _TextDraft(page=number, text=text)
        drafts.append((first.top, draft))

    return tuple(draft for _, draft in sorted(drafts, key=lambda item: round(item[0], 2)))


def _draft_texts(draft: _Draft) -> tuple[str, ...]:
    """草稿里最终会进 IR 的文本片段。按这个口径数占位符，才不会数到没进结果的内容。"""
    if isinstance(draft, _TableDraft):
        return tuple(cell for row in draft.rows for cell in row if cell)
    if isinstance(draft, _ImageDraft):
        return ()
    return (draft.text,)


def _drafts_of(pages: Sequence[Page], state: _State) -> tuple[_Draft, ...]:
    drafts: list[_Draft] = []
    for page in pages:
        found = _page_drafts(page)
        if not found:
            state.empty_pages += 1
            continue
        for draft in found:
            if isinstance(draft, _ImageDraft):
                state.warn(
                    ParseWarningCode.SCANNED_PAGE,
                    "本页没有可抽取的文本层，只有图像/矢量对象；正文未进检索（P2 不做 OCR）",
                    page=draft.page,
                )
            state.unmapped_glyphs += sum(
                len(_CID_LITERAL_RE.findall(text)) for text in _draft_texts(draft)
            )
        drafts.extend(found)
    return tuple(drafts)


def _heading_levels(drafts: Sequence[_Draft]) -> dict[float, int]:
    """层级 = 「大于正文的字号」在本篇内的降序排名，不用绝对磅值。

    22pt 的一篇里 16pt 是二级，14pt 正文的一篇里 16pt 可能就是一级。跨篇比较字号没有意义，
    比排名才有；而且只有本篇内的排名能保证「同一篇里同级标题字号一致」。
    """
    candidates = {draft.size for draft in drafts if isinstance(draft, _HeadingDraft)}
    sizes = sorted(candidates, reverse=True)
    return {size: index + 1 for index, size in enumerate(sizes)}


def _cell_range(row_index: int, column: int, span: int) -> str:
    """合并区域写法与 `docx.py` 一致：`r2c1-c3` = 第 2 行第 1 到 3 列来自同一个格。"""
    start = column + 1
    return f"r{row_index + 1}c{start}-c{start + span - 1}"


def _emit_table(state: _State, draft: _TableDraft) -> None:
    """`None` 单元格向左回填，使各行宽度一致（IR 的硬性要求），并留下回填区域。

    pdfplumber 的网格每行单元格数相同（`_get_rows_or_cols` 按全表 `xs` 补 `None`），
    回填一个跨度即恢复原宽度，不需要像 DOCX 那样与 `tblGrid` 对齐。
    """
    rows: list[tuple[str, ...]] = []
    merged: list[str] = []
    for index, row in enumerate(draft.rows):
        cells: list[str] = []
        column = 0
        while column < len(row):
            span = 1
            while column + span < len(row) and row[column + span] is None:
                span += 1
            cells.extend([row[column] or ""] * span)
            if span > 1:
                merged.append(_cell_range(index, column, span))
            column += span
        rows.append(tuple(cells))

    state.merged_regions += len(merged)
    state.emit(
        Table(
            rows=tuple(rows),
            page_start=draft.page,
            page_end=draft.page,
            merged_ranges=tuple(dict.fromkeys(merged)),
        )
    )


def _emit_draft(state: _State, draft: _Draft, levels: dict[float, int]) -> None:
    if isinstance(draft, _HeadingDraft):
        level = levels[draft.size]
        if level > HEADING_LEVEL_MAX:
            state.clamped_headings += 1
            level = HEADING_LEVEL_MAX
        state.inferred_headings += 1
        state.emit(
            Heading(
                text=draft.text,
                level=max(level, HEADING_LEVEL_MIN),
                page=draft.page,
            )
        )
    elif isinstance(draft, _TextDraft):
        state.emit(Paragraph(text=draft.text, page=draft.page))
    elif isinstance(draft, _TableDraft):
        _emit_table(state, draft)
    else:
        state.emit(ImagePlaceholder(page=draft.page, reason=NoTextReason.NO_TEXT_LAYER))


def _aggregate_warnings(state: _State) -> None:
    if state.inferred_headings:
        state.warn(
            ParseWarningCode.HEADING_INFERRED,
            f"{state.inferred_headings} 个标题按本页正文字号的相对大小推断，PDF 里没有标题声明",
        )
    if state.clamped_headings:
        state.warn(
            ParseWarningCode.HEADING_LEVEL_CLAMPED,
            f"{state.clamped_headings} 个标题层级超过 {HEADING_LEVEL_MAX}，按 "
            f"{HEADING_LEVEL_MAX} 级记录",
        )
    if state.merged_regions:
        state.warn(
            ParseWarningCode.MERGED_CELL_FILLED,
            f"{state.merged_regions} 处合并单元格的值由回填得到，见各表的 merged_ranges",
        )
    if state.empty_pages:
        state.warn(
            ParseWarningCode.EMPTY_BLOCK_SKIPPED,
            f"{state.empty_pages} 页没有任何可抽取内容（空白页或只有版式装饰），未产出节点",
        )
    if state.unmapped_glyphs:
        state.warn(
            ParseWarningCode.GLYPH_NOT_MAPPED,
            f"{state.unmapped_glyphs} 处字形映射不到 Unicode，IR 里是 (cid:N) 占位符而不是文字"
            "（字体子集缺 ToUnicode）；占位符原样保留，删掉只会得到一段缺字的正文",
        )


def _title_of(metadata: dict[str, Any]) -> str | None:
    """只认文档自己声明的 Title，且不从「字号最大的那行」倒推文档标题。

    第一行大字可能是海报式标语、也可能是封面装饰；推断出的标题会进章节面包屑，
    错一条比缺一条更难被发现。键名大小写两种都试：不同导出器落盘写法不一致。
    """
    for key in ("Title", "title"):
        value = metadata.get(key)
        if isinstance(value, str) and value.strip():
            text = value.strip()
            return None if text.lower() in _PLACEHOLDER_METADATA else text
    return None


def parse_pdf(raw: bytes, limits: ParseLimits) -> ParsedDocument:
    """PDF 字节 → IR。

    页数上限在**任何抽取之前**判定：800 页的件如果先渲染再拒绝，已经把 worker 吃满了。
    超限抛 `ParseTooLargeError`，不产出部分 IR。库内异常一律包成 `ParseFailedError`
    并保留原因链，不裸抛 `PdfminerException`；本层自己的 `AppError` 直接透传。
    """
    try:
        with pdfplumber.open(io.BytesIO(raw)) as pdf:
            pages = list(pdf.pages)
            limits.require_pdf_pages(len(pages))
            state = _State()
            drafts = _drafts_of(pages, state)
            metadata = dict(pdf.metadata or {})
    except AppError:
        raise
    except Exception as exc:  # 库内异常不外泄，但保留原因链
        raise ParseFailedError("PDF 解析失败", detail=describe_exception(exc)) from exc

    levels = _heading_levels(drafts)
    for draft in drafts:
        _emit_draft(state, draft, levels)
    _aggregate_warnings(state)

    if not has_retrievable_text(state.nodes):
        raise EmptyParseError("PDF 解析后没有任何可检索内容")
    return ParsedDocument(
        source_format=SourceFormat.PDF,
        parser=PDF_PARSER_ID,
        parser_version=_source_version(),
        nodes=tuple(state.nodes),
        title=_title_of(metadata),
        page_count=len(pages),
        warnings=tuple(state.warnings),
    )
