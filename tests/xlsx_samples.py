r"""XLSX 夹具：用 openpyxl 现场生成工作簿，不入库二进制。

**自证风险要读**：这些文件由 openpyxl 写出再读回，Excel/WPS 自己产出的文件在
`<dimension>`、共享字符串（`sharedStrings.xml`）、样式引用上有更多形态，本模块测不到。
真实企业台账的抽取质量属未验证项，需要另外丢真实文件做冒烟。

一个例外是「公式有缓存值」这条分支：openpyxl 写公式时不落 `<v>`（实测 `data_only=True`
读出 `None`），所以只能用 `with_cached_formula()` 直接改 zip 里的 sheet XML 注入缓存值。
`with_extra_cells()` 同理，用来造 openpyxl 写不出的单元格（真错误值、写成文本的
`=1+1`）——这两种形态决定适配器是按 `data_type` 判定还是按 `value.startswith("=")` 猜。

条目出处（本机 openpyxl 3.1.5 实测，探针 /tmp/probe_xlsx.py 与 /tmp/probe_xlsx2.py）：

- `ws.merged_cells.ranges` 是 `builtins.set`，不可下标 → 必须排序才能产出可复现的 IR；
- `read_only=True` 的 workbook **没有 `merged_cells` 属性**，且 `max_column` 会被只有格式
  没有值的单元格撑大（同一文件普通模式 6 列、只读模式 26 列）；
- `ws["B6"] = ""` 读回是 `None`（`data_type='inlineStr'`）：空串与空格在文件里不可区分；
- `500.0` 读回是 `int 500`，`0.30000000000000004` 读回是 `0.3`，`1e20` 读回是 `1e+20`；
- `dt.date` 读回是 `datetime(…, 0, 0)`，所以「按 str() 输出」会给纯日期加上假的午夜；
  `dt.timedelta` 读回仍是 `timedelta`（`data_type='d'`）；
- 隐藏 sheet 仍在 `wb.worksheets` 里（`sheet_state` 取值 `visible`/`hidden`/`veryHidden`）；
- 注入 `<mergeCell ref="A1:C9"/>` 会让 `max_row` 涨到 9：openpyxl 读包时会为被盖住的格建
  `MergedCell`，所以网格总是覆盖合并区域，`merged_ranges` 不会指到表外。
"""

from __future__ import annotations

import datetime as dt
import io
import re
import zipfile
from collections.abc import Callable
from dataclasses import dataclass

from openpyxl import Workbook
from openpyxl.worksheet.worksheet import Worksheet

__all__ = [
    "Sheet",
    "blocky",
    "build",
    "dates",
    "durations",
    "formula_grid",
    "hidden_ledger",
    "ledger",
    "merged",
    "numbers",
    "offset_grid",
    "padded_grid",
    "single_value",
    "spacer_grid",
    "tall",
    "text_cells",
    "truncate",
    "wide",
    "with_cached_formula",
    "with_extra_cells",
    "without_sheets",
]

Fill = Callable[[Worksheet], None]


@dataclass(frozen=True)
class Sheet:
    """一个工作表：标题 + 写入函数 + 可见性。"""

    title: str
    fill: Fill | None = None
    state: str = "visible"


def build(*sheets: Sheet) -> bytes:
    """按给定顺序生成工作簿。

    `Workbook()` 自带一个名为 `Sheet` 的工作表，必须先删再生成，否则顺序里会多出一张空表；
    反过来「一个 sheet 都不留」在保存时会报 `IndexError: At least one sheet must be visible`
    （实测），所以空工作簿要走 `without_sheets()` 改 XML，而不是从这里传零个参数。
    """
    book = Workbook()
    book.remove(book.active)
    for spec in sheets:
        worksheet = book.create_sheet(title=spec.title)
        worksheet.sheet_state = spec.state
        if spec.fill is not None:
            spec.fill(worksheet)
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def ledger(ws: Worksheet) -> None:
    """一张典型报销表：表头行、数字、合并说明行、公式、换行、布尔、前导零、两侧空格。"""
    ws["A1"] = "职级"
    ws["B1"] = "上限"
    ws["C1"] = "备注"
    ws["A2"] = "P5"
    ws["B2"] = 300
    ws["C2"] = "含夜间"
    ws["A3"] = "P6"
    ws["B3"] = 500.0
    ws["A4"] = "整行合并的说明"
    ws.merge_cells("A4:C4")
    ws["A5"] = "=B2+B3"
    ws["A6"] = "第一行\n第二行"
    ws["B6"] = ""
    ws["C6"] = True
    ws["A7"] = "00123"
    ws["A8"] = "  两侧有空格  "


def formula_grid(ws: Worksheet) -> None:
    """只有公式：一个求和、一个跨表引用，都没有缓存值。"""
    ws["A1"] = "合计"
    ws["B1"] = 1
    ws["B2"] = 2
    ws["A2"] = "=SUM(B1:B2)"


def dates(ws: Worksheet) -> None:
    ws["A1"] = dt.date(2026, 1, 2)
    ws["A2"] = dt.datetime(2026, 3, 4, 5, 6, 7)
    ws["A3"] = dt.datetime(2026, 5, 6, 0, 0, 0)
    ws["A4"] = dt.time(6, 7, 8)


def numbers(ws: Worksheet) -> None:
    """数字的四种形态：带显示格式的小数、整数值浮点、长尾小数、科学计数。"""
    ws["A1"] = 0.5
    ws["A1"].number_format = "0.00%"
    ws["A2"] = 1234.5
    ws["A2"].number_format = "#,##0.00"
    ws["A3"] = 500.0
    ws["A4"] = 1 / 3
    ws["A5"] = 1e20


def durations(ws: Worksheet) -> None:
    """时长格：openpyxl 读回是 `timedelta` 对象（实测 `data_type='d'`、格式 `[hh]:mm:ss`）。

    假勤、工时类台账常见；若不显式处理，它会落到「未知类型返回空串」那条分支上——
    等于把一格有值的数据静默丢掉。
    """
    ws["A1"] = dt.timedelta(days=1, seconds=2)
    ws["A2"] = dt.timedelta(hours=3, minutes=20)


def text_cells(ws: Worksheet) -> None:
    """文本里最容易被「顺手 strip」改坏的两例：换行与两侧空格。"""
    ws["A1"] = "  两侧有空格  "
    ws["A2"] = "行一\n行二"
    ws["A3"] = "  "


def hidden_ledger(ws: Worksheet) -> None:
    ws["A1"] = "被隐藏的口径"


def single_value(ws: Worksheet) -> None:
    ws["B2"] = "只有一个格子"


def offset_grid(ws: Worksheet) -> None:
    """左上角是空的：数据从 B2 起。用于钉住「裁首尾空行空列，但不动中间空洞」。"""
    ws["B2"] = "甲"
    ws["C2"] = "乙"
    ws["B3"] = "丙"
    ws["C3"] = "丁"


def padded_grid(ws: Worksheet) -> None:
    """只设格式不赋值，Excel 里会让 dimension 撑大；内容其实只有 A1。"""
    ws["A1"] = "唯一有值的格"
    ws["F50"].number_format = "0.00"
    ws["Z1"].value = None


def spacer_grid(ws: Worksheet) -> None:
    """两个区块中间夹一整行空行——空洞在中间，不能裁。"""
    ws["A1"] = "上块"
    ws["A3"] = "下块"


def blocky(ws: Worksheet) -> None:
    ws["A1"] = "甲"
    ws["B1"] = "乙"


def tall(rows: int) -> Fill:
    """一列 N 行，用于按小上限触发行数拦截。"""

    def fill(ws: Worksheet) -> None:
        for index in range(1, rows + 1):
            ws.cell(row=index, column=1, value=f"第{index}行")

    return fill


def wide(columns: int) -> Fill:
    def fill(ws: Worksheet) -> None:
        for index in range(1, columns + 1):
            ws.cell(row=1, column=index, value=f"列{index}")

    return fill


def merged(anchor: str, area: str, text: str = "合并") -> Fill:
    """任意合并区域：`merged("A1", "A1:B3")` 造二维合并。"""

    def fill(ws: Worksheet) -> None:
        ws[anchor] = text
        ws.merge_cells(area)

    return fill


def first_sheet_xml(raw: bytes) -> tuple[str, bytes]:
    """取第一个 worksheet 部件名与其内容。"""
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        name = next(n for n in archive.namelist() if n.startswith("xl/worksheets/sheet"))
        return name, archive.read(name)


def _rewrite(raw: bytes, target: str, payload: bytes) -> bytes:
    out = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(raw)) as src,
        zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst,
    ):
        for item in src.infolist():
            dst.writestr(item, payload if item.filename == target else src.read(item.filename))
    return out.getvalue()


def with_cached_formula(raw: bytes, value: str = "800") -> bytes:
    """给第一个公式补上缓存值，模拟 Excel 存过的文件。

    `<v>` 必须紧跟 `</f>`（OOXML 的 `c` 元素顺序是 f 后接 v）。实测注入后
    `data_only=True` 读到 `800`（int），而 `data_only=False` 仍能读到公式串。
    """
    name, xml = first_sheet_xml(raw)
    text = xml.decode("utf-8")
    if "</f>" not in text:
        raise AssertionError("夹具里没有公式，缓存值注入点找错了")
    patched = text.replace("</f>", f"</f><v>{value}</v>", 1)
    return _rewrite(raw, name, patched.encode("utf-8"))


def with_extra_cells(raw: bytes, row: int, *cells: str) -> bytes:
    """在第一个 sheet 末尾补一行原生 XML，造 openpyxl 写不出的单元格。

    用法如 `with_extra_cells(raw, 9, '<c r="A9" t="e"><v>#DIV/0!</v></c>')`。
    新行插在 `</sheetData>` 之前，保持 `r` 递增（OOXML 要求行序升序）。
    """
    name, xml = first_sheet_xml(raw)
    text = xml.decode("utf-8")
    if "</sheetData>" not in text:
        raise AssertionError("夹具的 sheetData 形态与预期不符")
    fragment = f'<row r="{row}">{"".join(cells)}</row>'
    patched = text.replace("</sheetData>", f"{fragment}</sheetData>", 1)
    return _rewrite(raw, name, patched.encode("utf-8"))


def without_sheets(raw: bytes) -> bytes:
    """把 `<sheets>` 清空：openpyxl 能打开，`worksheets` 是空元组（实测）。"""
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        name = next(n for n in archive.namelist() if n.endswith("xl/workbook.xml"))
        text = archive.read(name).decode("utf-8")
    stripped = re.sub(r"<sheets>.*?</sheets>", "<sheets/>", text, count=1, flags=re.S)
    if stripped == text:
        raise AssertionError("workbook.xml 里没找到 <sheets> 元素，夹具形态与预期不符")
    return _rewrite(raw, name, stripped.encode("utf-8"))


def truncate(raw: bytes) -> bytes:
    """截断包：实测抛 `zipfile.BadZipFile`，适配器要包成 ParseFailedError。"""
    return raw[: len(raw) // 3]
