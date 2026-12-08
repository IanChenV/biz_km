"""PDF 样本生成器（dev-only）。

放在这里而不是 `tests/fixtures/*.pdf`：reportlab 写进 PDF 的 `CreationDate` 是当前时间
（实测 `D:20261208002350+08'00'`），**同一份脚本两次生成的字节不同**，因此二进制夹具既没法
钉 sha256，也没法 diff review。改成「现场生成 + 钉解析结果的摘要」，可复现性反而更强。

三处必须按实测写、不能凭印象的地方：

1. **y 轴方向**：PDF 原点在页面左下，`drawString` 的 y 越大越靠上。表格首行必须用最大的 y，
   否则「表头」会画在页面底部，而 pdfplumber 按 `top`（距页顶）排序输出的行序就是对的，
   看上去却像解析器把表头放到了最后（第一轮探针就踩了这个）。
2. **`drawImage` 只接受路径**：reportlab 5.1.3 对 `BytesIO` 与 PIL 对象都抛
   `TypeError: expected str, bytes or os.PathLike`（`pdfbase/pdfdoc.py:2108` 无条件
   `os.path.splitext(source)`），所以位图样本必须先落一个临时 PNG 文件。
3. **`untitled` / `anonymous` 是 reportlab 的默认 metadata**：不显式设定时，
   `Title='untitled'`、`Author='anonymous'`、`Subject='unspecified'` 都会被写进去。
   适配器若不判掉这组占位值，`IR.title` 就会带上 "untitled" 并污染章节面包屑。
"""

from __future__ import annotations

import base64
import io
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen import canvas

PAGE_WIDTH, PAGE_HEIGHT = A4

#: 1x1 不透明 PNG。位图样本只需要「这一页有图像对象」，不需要真内容
_PNG_1PX = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)

# STSong-Light 是 Adobe 的 CJK 预置 CID 字体，reportlab 不需要字体文件就能嵌；
# 抽出时 pdfplumber 看到的 fontname 会是 `STSongStd-Light`（与注册名不同，别按注册名断言）
pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))

Page = Callable[[canvas.Canvas], None]


def _png_file() -> str:
    path = Path(tempfile.mkdtemp(prefix="kb-pdf-sample-")) / "pixel.png"
    path.write_bytes(_PNG_1PX)
    return str(path)


def build(pages: Sequence[Page], *, title: str | None = None, author: str | None = None) -> bytes:
    """按给定页构造函数生成 PDF。每页构造完自动 `showPage()`。"""
    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=A4)
    for page in pages:
        page(c)
        c.showPage()
    if title is not None:
        c.setTitle(title)
    if author is not None:
        c.setAuthor(author)
    c.save()
    return buffer.getvalue()


def text_page(c: canvas.Canvas) -> None:
    """标题（20pt bold）+ 一段两行（11pt，行距 13）+ 空一档（54）+ 另一段 + 脚注（8pt）。

    行距数值来自实测：同段两行的 `top` 差 13.0，跨段是 54.0，行高 11.0。
    """
    c.setFont("Helvetica-Bold", 20)
    c.drawString(72, PAGE_HEIGHT - 80, "Travel Policy")
    c.setFont("Helvetica", 11)
    c.drawString(72, PAGE_HEIGHT - 110, "Employees must file expenses within 30 days.")
    c.drawString(72, PAGE_HEIGHT - 123, "Receipts are required above 200 CNY.")
    c.drawString(72, PAGE_HEIGHT - 177, "Approval is required before booking.")
    c.setFont("Helvetica", 8)
    c.drawString(72, PAGE_HEIGHT - 190, "finance@example.com")


def bold_body_page(c: canvas.Canvas) -> None:
    """加粗但正文字号的行：只按「是否加粗」判标题会把它误升成标题，专门留一条样本。

    两行正文之间留 40 的间隔（>1.5 倍行高）：否则它们会被聚成同一段，
    这条样本要钉的「加粗不升格」就退化成「两个节点」这种与字重无关的断言。
    """
    c.setFont("Helvetica-Bold", 20)
    c.drawString(72, PAGE_HEIGHT - 80, "Heading")
    c.setFont("Helvetica", 11)
    c.drawString(72, PAGE_HEIGHT - 110, "Body sentence.")
    c.setFont("Helvetica-Bold", 11)
    c.drawString(72, PAGE_HEIGHT - 150, "Bold but body size")


def multi_heading_page(c: canvas.Canvas) -> None:
    """22 / 16 / 11 三档字号：验证层级按「大于正文的字号降序排名」给，而不是按绝对值猜。"""
    c.setFont("Helvetica-Bold", 22)
    c.drawString(72, PAGE_HEIGHT - 80, "Chapter One")
    c.setFont("Helvetica", 16)
    c.drawString(72, PAGE_HEIGHT - 120, "Section 1.1")
    c.setFont("Helvetica", 11)
    c.drawString(72, PAGE_HEIGHT - 150, "Body sentence under the section.")


def heading_page(size: float) -> Page:
    """一页一个指定字号的标题加一段正文：跨页的字号排名必须全篇一起算。

    每页只放两行、间隔 100（实测 40pt 行高约 47，1.5 倍中位行高中最大的也就 50 左右）：
    挤在一起会被行距规则并成同一段，那条样本要钉的「排名越界」就退化成「只有一个标题」。
    """

    def draw(c: canvas.Canvas) -> None:
        c.setFont("Helvetica-Bold", size)
        c.drawString(72, PAGE_HEIGHT - 80, f"Heading {size:g}")
        c.setFont("Helvetica", 11)
        c.drawString(72, PAGE_HEIGHT - 180, f"Body under heading {size:g}.")

    return draw


def empty_cell_table_page(c: canvas.Canvas) -> None:
    """框线完整、中间一格没写字。实测 pdfplumber 给空串而不是 None，与合并格可区分。"""
    _grid(c, [["a1", "a2", "a3"], ["b1", "", "b3"], ["c1", "c2", "c3"]], 100.0, cell_width=90)


def two_table_page(c: canvas.Canvas) -> None:
    """同页两张表，中间隔一行正文：表格顺序必须按版面自上而下。"""
    _grid(c, [["t1a", "t1b"], ["t1c", "t1d"]], 90.0, cell_width=90)
    c.setFont("Helvetica", 11)
    c.drawString(72, PAGE_HEIGHT - 170, "between tables")
    _grid(c, [["t2a", "t2b"], ["t2c", "t2d"]], 200.0, cell_width=90)


def ruled_separator_page(c: canvas.Canvas) -> None:
    """段落之间画横线（常见版式），但不是表格。实测这种页 `find_tables()` 为空。"""
    c.setFont("Helvetica", 11)
    c.drawString(72, PAGE_HEIGHT - 110, "para one")
    c.drawString(72, PAGE_HEIGHT - 140, "para two")
    c.setLineWidth(0.8)
    c.line(72, PAGE_HEIGHT - 125, 500, PAGE_HEIGHT - 125)
    c.line(72, PAGE_HEIGHT - 155, 500, PAGE_HEIGHT - 155)


def chinese_page(c: canvas.Canvas) -> None:
    """CID 字体页：中文没有词间空格，一行会被 `extract_words()` 当成一个词。"""
    c.setFont("STSong-Light", 16)
    c.drawString(72, PAGE_HEIGHT - 80, "差旅报销制度")
    c.setFont("STSong-Light", 12)
    c.drawString(72, PAGE_HEIGHT - 110, "员工须在三十日内提交报销单。")
    c.drawString(72, PAGE_HEIGHT - 122, "超过二百元须提供发票。")


def _grid(
    c: canvas.Canvas,
    rows: Sequence[Sequence[str]],
    first_row_top: float,
    *,
    cell_width: float = 100.0,
    row_height: float = 24.0,
    x0: float = 72.0,
    inner_vertical_rows: Sequence[int] | None = None,
) -> None:
    """画一张有框线表格。`first_row_top` 是首行的**上边界**（距页面顶部的距离）。

    `inner_vertical_rows` 指定「哪几行画行内竖线」（0 基）。给成 `[0, 2]` 就造出第二行的
    跨列合并：外框与横线齐全，但那一行没有内竖线——实测 pdfplumber 对被合并的格子给
    `None`（不是空串），与「有框线但没写字」的空格子可区分。
    """
    cols = len(rows[0])
    bottom = first_row_top + len(rows) * row_height
    c.setFont("Helvetica", 10)
    for row_index, row in enumerate(rows):
        for col_index, text in enumerate(row):
            if text:
                baseline = PAGE_HEIGHT - (first_row_top + row_index * row_height) - 16
                c.drawString(x0 + col_index * cell_width + 4, baseline, text)
    c.setLineWidth(1.0)
    for row_index in range(len(rows) + 1):
        y = PAGE_HEIGHT - (first_row_top + row_index * row_height)
        c.line(x0, y, x0 + cols * cell_width, y)
    if inner_vertical_rows is None:
        inner_vertical_rows = range(len(rows))
    for col_index in range(1, cols):
        x = x0 + col_index * cell_width
        for row_index in inner_vertical_rows:
            y_top = PAGE_HEIGHT - (first_row_top + row_index * row_height)
            c.line(x, y_top, x, y_top - row_height)
    for col_index in (0, cols):
        c.line(
            x0 + col_index * cell_width,
            PAGE_HEIGHT - first_row_top,
            x0 + col_index * cell_width,
            PAGE_HEIGHT - bottom,
        )


def merged_grid(c: canvas.Canvas) -> None:
    """中间一行没有内竖线，模拟跨列合并（其余两行照常有格线）。"""
    _grid(
        c,
        [["x", "y", "z"], ["merged-wide", "", ""], ["p", "q", "r"]],
        100.0,
        inner_vertical_rows=[0, 2],
    )


def empty_grid_page(c: canvas.Canvas) -> None:
    """框线齐全但一个字都没写。实测 `find_tables()` 仍给出 `[['',''],['','']]`，
    且 `extract_text_lines()` 为空、`page.objects` 里只有 `line`（没有 images/rects）。"""
    _grid(c, [["", ""], ["", ""]], 100.0, cell_width=60)


def table_page(c: canvas.Canvas) -> None:
    """表外标题 + 3x3 有框线表格 + 表后正文：用来验证表格行不会被重复当成正文。"""
    c.setFont("Helvetica", 12)
    c.drawString(72, PAGE_HEIGHT - 60, "Caption above table")
    _grid(c, [["name", "dept", "city"], ["a", "rd", "hz"], ["b", "mkt", "bj"]], 100.0)
    c.setFont("Helvetica", 11)
    c.drawString(72, PAGE_HEIGHT - 240, "Body text below the table.")


def straddling_line_page(c: canvas.Canvas) -> None:
    """一行正文与表格的某一行同处一个水平带，右端伸出表格边界。

    2026-12-08 复现 CRITICAL-6 的版式：表格占 x 72..272、首行带 100..124、次行带 124..148；
    正文从 x=250 起画，垂直落在次行带上，右端超出表格。真样本里对应「表注挤在最后一行右侧」
    与「段落横穿侧栏表格」两类。按「整行 + 表格 bbox」排除时这一行**全行消失**——伸出边界的
    半截既进不了 `Table`（在格子外），也不再是 `Paragraph`（整行被判成了表格内容）。
    """
    _grid(c, [["name", "dept"], ["a", "rd"]], 100.0)
    c.setFont("Helvetica", 11)
    c.drawString(250, PAGE_HEIGHT - 124, "TAILTEXT beyond the table edge")
    c.drawString(72, PAGE_HEIGHT - 240, "Body below the table.")


def line_into_table_page(c: canvas.Canvas) -> None:
    """`straddling_line_page` 的镜像：表格画在页面右半，正文从左外侧写进格子。

    两侧都得留：只修「右边超出」而漏掉「左边伸入」的话，同一条排除规则在另一侧
    仍然整行吞字，而这种不对称在单条用例里看不出来。
    """
    _grid(c, [["name", "dept"], ["a", "rd"]], 100.0, x0=200.0)
    c.setFont("Helvetica", 11)
    c.drawString(72, PAGE_HEIGHT - 124, "LEFTNOTE that runs into the table")


def borderless_columns_page(c: canvas.Canvas) -> None:
    """对齐成列但一条线都不画。实测 `extract_tables()` 返回 `[]`，`text` 策略返回 `None`。"""
    c.setFont("Helvetica", 10)
    for row_index, row in enumerate([["name", "dept", "city"], ["c", "fin", "sh"]]):
        for col_index, text in enumerate(row):
            c.drawString(72 + col_index * 110, PAGE_HEIGHT - 100 - row_index * 20, text)


def image_only_page(c: canvas.Canvas) -> None:
    """没有文字、有一张位图：扫描件的代理。"""
    c.drawImage(_png_file(), 100, 400, 120, 120)


def rect_only_page(c: canvas.Canvas) -> None:
    """没有文字、只有一个填充矩形（整页底色 / 图片型页的另一种形态）。"""
    c.rect(0, 0, PAGE_WIDTH, PAGE_HEIGHT, fill=1)


def lines_only_page(c: canvas.Canvas) -> None:
    """没有文字、只有几条横线：版式装饰。适配器不许把它当成扫描页。"""
    c.setLineWidth(1.0)
    for index in range(4):
        y = 500 - index * 30
        c.line(72, y, 400, y)


def blank_page(_c: canvas.Canvas) -> None:
    """真空白页：既无文字也无任何绘制对象。"""


#: 跨页表格的两半（每页各画一张，实测 pdfplumber 不做跨页合并）
def table_top_half(c: canvas.Canvas) -> None:
    _grid(c, [["h1", "h2"], ["r1c1", "r1c2"]], 100.0, cell_width=120)


def table_bottom_half(c: canvas.Canvas) -> None:
    _grid(c, [["r2c1", "r2c2"], ["r3c1", "r3c2"]], 100.0, cell_width=120)


def identity_font_pdf(codes: Sequence[int], *, ordering: str = "Identity") -> bytes:
    """手搓一页 Type0 + Identity-H **且没有 ToUnicode** 的 PDF，内容流按给定 CID 出字。

    reportlab 造不出这份文件：它的 CID 字体走 `UnicodeCIDFont`，写出的件虽然也没有
    `/ToUnicode`（实测 `b"ToUnicode" not in raw`），但保留了 `UniGB-UCS2-H` 的 CMap 引用，
    pdfminer 能反查回汉字，抽取完全正常（`/tmp/probe_pdf_cid.py` A 组抽出「中文」）。
    真正会静默出错的形态是「子集化嵌入 + Identity-H + 无 ToUnicode」——Word 打印到 PDF、
    扫描件二次处理、老排版系统产出的中文件常是这个形状，此时 CID 与 Unicode 之间无表可查。

    实测四组结果（`/tmp/probe_pdf_cid3.py`，2026-12-08 复跑确认）：

    - `ordering="Identity"` + CID 1..3 → `'(cid:1)(cid:2)(cid:3)'`，字面量占位符；
    - `ordering="GB1"` + CID 40000..40002（越界）→ `'(cid:40000)(cid:40001)(cid:40002)'`；
    - `ordering="GB1"` + CID 1..3 → `'!"'`（3 个码只出 2 个字，且与原文无关）；
    - `ordering="GB1"` + CID 4664 / 5445 → `'综啐'`（看着像正常汉字，其实是错位的字）。

    两档都不抛异常、不留痕迹，所以前者（字面量）可以用 `(cid:` 判出来记告警，后者（错位）
    判不出来——那一档只能靠真实样本复核，本层不假装能识别。
    """
    hexed = "".join(f"{code:04X}" for code in codes)
    content = f"BT /F1 14 Tf 30 60 Td <{hexed}> Tj ET\n".encode()
    widths = " ".join(f"{code} [1000]" for code in codes)
    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 120] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"endstream",
        b"<< /Type /Font /Subtype /Type0 /BaseFont /FakeGB /Encoding /Identity-H "
        b"/DescendantFonts [6 0 R] >>",
        b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /FakeGB /CIDSystemInfo "
        b"<< /Registry (Adobe) /Ordering (" + ordering.encode() + b") /Supplement 2 >> "
        b"/FontDescriptor 7 0 R /DW 1000 /W [" + widths.encode() + b"] /CIDToGIDMap /Identity >>",
        b"<< /Type /FontDescriptor /FontName /FakeGB /Flags 4 /FontBBox [0 -200 1000 800] "
        b"/ItalicAngle 0 /Ascent 800 /Descent -200 /CapHeight 700 /StemV 80 >>",
    ]
    body = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for number, payload in enumerate(objects, start=1):
        offsets.append(len(body))
        body += f"{number} 0 obj\n".encode() + payload + b"\nendobj\n"
    cross_reference_at = len(body)
    size = len(objects) + 1
    body += f"xref\n0 {size}\n".encode() + b"0000000000 65535 f \n"
    for offset in offsets:
        body += f"{offset:010d} 00000 n \n".encode()
    body += (
        b"trailer\n<< /Size "
        + str(size).encode()
        + b" /Root 1 0 R >>\nstartxref\n"
        + str(cross_reference_at).encode()
        + b"\n%%EOF\n"
    )
    return bytes(body)
