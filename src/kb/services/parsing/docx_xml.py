r"""DOCX 包的 XML 原语：部件读取、样式与编号定义、正文文字收集。

本模块是 `docx.py` 的底层，**不是 `parsing` 的公开 API**（`parsing/__init__.py` 不导出它）。
把它单列出来不是为了抽象好看，而是两件事本来就不同层次：

- 这里回答「XML 里哪个标签是什么、字在哪里」——与 IR 无关的机械读取；
- `docx.py` 回答「这些事实拼成哪种 IR 节点、哪些要告警」——本项目的口径所在。

命名约定是刻意的：**不带下划线的名字是给 `docx.py` 用的**（它按本名导入，`__all__` 就是那份
清单），带下划线的是本模块私有的。`Text` 虽未被 `docx.py` 直接引用，但它是 `paragraph_text()`
的返回类型，所以也不该私有。

口径的事实依据（python-docx 1.2.0 / lxml 6.2.1 实测，见各函数注释）都写在被引用的那一段里，
其中最容易踩的是：`w:sdt` 里的段落不在 `doc.paragraphs` 中、`w:ins` 里的文字不进
`paragraph.text`、样式侧只写 `numId` 不写 `ilvl`。
"""

from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass, field
from typing import Any

from lxml import etree

from .errors import ParseFailedError, describe_exception

__all__ = [
    "NON_TEXT",
    "StyleInfo",
    "Text",
    "cell_text",
    "local_name",
    "numbering_of",
    "outline_in",
    "paragraph_text",
    "styles_of",
    "val",
    "w",
]

_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
#: 图形的描述性属性挂在这个命名空间（Word 界面里的「替换文字」）
_WP_NS = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
_VML_NS = "urn:schemas-microsoft-com:vml"
_OFFICE_NS = "urn:schemas-microsoft-com:office:office"


def w(tag: str) -> str:
    return f"{{{_W_NS}}}{tag}"


#: 容器：本身不产字，但里面的字必须递归收上来
_CONTAINERS = frozenset(
    {
        w("hyperlink"),
        w("ins"),
        w("moveTo"),
        w("smartTag"),
        w("fldSimple"),
        w("sdt"),
        w("sdtContent"),
        w("r"),
    }
)
#: 被删除的修订：里面的 `w:delText` 是「已经废掉的旧条款」，进 IR 就是越权可见
_REMOVED = frozenset({w("del"), w("moveFrom"), w("rPrChange"), w("pPrChange")})
#: 非正文的文字载荷：域代码原文、删除文字、批注/脚注引用。
#: `docx.py` 的正文遍历也用它跳过 `w:sectPr` 一类版式节点
NON_TEXT = frozenset(
    {
        w("instrText"),
        w("delText"),
        w("rPr"),
        w("pPr"),
        w("sectPr"),
        w("tblPr"),
        w("tblGrid"),
        w("trPr"),
        w("tcPr"),
        w("proofErr"),
        w("bookmarkStart"),
        w("bookmarkEnd"),
    }
)
#: 图形/嵌入对象：P2 不抽内容，只留占位与说明
_SHAPES = frozenset({w("drawing"), w("object"), w("pict")})
_NOTE_REFS = frozenset({w("footnoteReference"), w("endnoteReference")})
_COMMENT_REFS = frozenset({w("commentReference"), w("commentRangeStart")})


@dataclass(frozen=True)
class StyleInfo:
    """一个样式的四项事实。全部可缺——文件里缺什么就是什么，不猜。"""

    name: str | None
    outline: int | None
    based_on: str | None
    num_id: str | None


@dataclass
class Text:
    """一段（或一个单元格）抽出来的四样东西：文字、图形 alt、脚注与批注引用数。"""

    parts: list[str] = field(default_factory=list)
    shapes: list[str | None] = field(default_factory=list)
    note_refs: int = 0
    comment_refs: int = 0

    @property
    def text(self) -> str:
        return "".join(self.parts)


def _xml_parser() -> etree.XMLParser:
    """包内部件用的解析器：关 DTD、关实体展开、关网络。

    不能用标准库 `ElementTree.fromstring`，也不能用 lxml 的默认解析器——两者都允许内部
    DTD 子集的实体展开（十亿笑脸），而 docx 是**用户可上传的第三方文件**。主文档由
    python-docx 以同样的口径解析，这里必须一致，不能一篇文档的两半各按一套安全策略读。
    """
    return etree.XMLParser(load_dtd=False, resolve_entities=False, no_network=True, huge_tree=False)


def _parse_xml(xml: bytes) -> Any:
    return etree.fromstring(xml, parser=_xml_parser())


def val(element: Any, tag: str) -> str | None:
    """取 `w:xxx/@w:val` 的标准写法，元素不存在即 None。"""
    node = element.find(tag)
    if node is None:
        return None
    value = node.get(w("val"))
    return None if value is None else str(value)


def local_name(tag: object) -> str:
    """元素标签的本地名：`{ns}customXml` → `customXml`。

    lxml 里注释与处理指令的 `tag` 不是字符串而是可调用对象，所以入参是 `object`——
    这个值只进告警文本，不能因为一个非字符串标签就让整篇解析失败。
    """
    if not isinstance(tag, str):
        return "非元素节点"
    return tag.rsplit("}", 1)[-1]


def _read_part(raw: bytes, name: str) -> bytes | None:
    """从包里取一个部件的 XML 字节。缺部件返回 None，不报错——那是文档事实，不是故障。"""
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            return archive.read(name)
    except KeyError:
        return None
    except zipfile.BadZipFile as exc:
        raise ParseFailedError(
            f"DOCX 包损坏，无法读取 {name}", detail=describe_exception(exc)
        ) from exc


def styles_of(raw: bytes) -> dict[str, StyleInfo]:
    """styles.xml → styleId 索引。

    读包里的 XML 而不是用 `document.styles[...]`：后者按**样式名**索引，而 `w:pStyle/@w:val`
    存的是样式 **id**，中文文档里两者经常不同（id 是 `Heading1`，名字是 `标题 1`）；
    且样式自带的 `outlineLvl` / `numPr` 高阶 API 也不暴露。
    """
    xml = _read_part(raw, "word/styles.xml")
    if xml is None:
        return {}
    root = _parse_xml(xml)
    styles: dict[str, StyleInfo] = {}
    for style in root.findall(w("style")):
        style_id = style.get(w("styleId"))
        if not style_id:
            continue
        ppr = style.find(w("pPr"))
        num_pr = None if ppr is None else ppr.find(w("numPr"))
        styles[str(style_id)] = StyleInfo(
            name=val(style, w("name")),
            outline=None if ppr is None else outline_in(ppr),
            based_on=val(style, w("basedOn")),
            num_id=None if num_pr is None else val(num_pr, w("numId")),
        )
    return styles


#: `w:outlineLvl/@w:val` 的大纲级别区间：0-8 是级别 1-9，9 是「正文」哨兵（见 `outline_in`）
_OUTLINE_MIN = 0
_OUTLINE_MAX = 8


def outline_in(ppr: Any) -> int | None:
    """`w:outlineLvl/@w:val` → 大纲级别。**只认 0-8**：ECMA-376 §17.3.1.20 里 0-8 对应大纲
    1-9 级，而 9 是「正文 / 没有大纲级别」的哨兵值。

    不筛掉 9 的后果是静默造假：`outline + 1` 得 10，被 IR 上限压成 6 级标题，于是一段正文
    带着两个假告警（`heading_inferred` + `heading_level_clamped`）变成标题，分块层的章节栈
    跟着错。这不是假想值——`python-docx` 自带模板的 `TOCHeading` 就写着 `outlineLvl=9`
    （本机枚举该模板 10 个带 outlineLvl 的样式：Heading1-9 是 0-8，TOCHeading 是 9），
    所以任何带「目录标题」样式的件都会中招。
    """
    node = ppr.find(w("outlineLvl"))
    if node is None:
        return None
    try:
        level = int(str(node.get(w("val"))))
    except ValueError:
        return None
    return level if _OUTLINE_MIN <= level <= _OUTLINE_MAX else None


def numbering_of(raw: bytes) -> dict[tuple[str, int], str]:
    """numbering.xml → (numId, ilvl) → numFmt。

    直接读 zip 部件，不用 python-docx 的编号 API：`ordered` 的真值只有 `w:numFmt` 知道，
    而样式名（`List Bullet` / `List Number`）在中文模板里可能是 `列表段落` 这种通用值。
    缺这个部件不是错误——那种文档里的列表都靠样式，按无序处理，一个字都不会少。

    实测（python-docx 1.2.0 默认模板）：`List Bullet → numId 1 → abstract 8 → bullet`、
    `List Number → numId 5 → abstract 7 → decimal`，样式侧只写 `numId` 不写 `ilvl`，
    段落侧则完全没有 `numPr`——所以编号来源必须是「样式 numId + ilvl 默认 0」。
    同一模板的 9 个 `abstractNum` 每个只定义 `ilvl=0` 一级（Word 真实文档会写满 9 级），
    因此更深层级查不到 `numFmt` 时按无序处理：项仍是列表项，文字不丢，只是有序性未知。
    `w:num` 下的 `w:lvlOverride` 本层不读，它在实测样本里未出现。
    """
    xml = _read_part(raw, "word/numbering.xml")
    if xml is None:
        return {}

    root = _parse_xml(xml)
    abstract: dict[str, dict[int, str]] = {}
    for item in root.findall(w("abstractNum")):
        abstract_id = item.get(w("abstractNumId"))
        if abstract_id is None:
            continue
        levels: dict[int, str] = {}
        for lvl in item.findall(w("lvl")):
            ilvl_raw = lvl.get(w("ilvl"))
            fmt = val(lvl, w("numFmt"))
            if ilvl_raw is None or fmt is None:
                continue
            try:
                levels[int(ilvl_raw)] = fmt
            except ValueError:  # pragma: no cover - 规范里 ilvl 是整数
                continue
        abstract[str(abstract_id)] = levels

    formats: dict[tuple[str, int], str] = {}
    for num in root.findall(w("num")):
        num_id = num.get(w("numId"))
        target = val(num, w("abstractNumId"))
        if num_id is None or target is None:
            continue
        for ilvl, fmt in abstract.get(target, {}).items():
            formats[(str(num_id), ilvl)] = fmt
    return formats


def _collect_text(element: Any, text: Text) -> None:
    """递归收正文。哪些标签算字、哪些不算，全在这个函数里说清。"""
    for child in element.iterchildren():
        tag = child.tag
        if tag in _CONTAINERS:
            _collect_text(child, text)
        elif tag == w("t"):
            text.parts.append(child.text or "")
        elif tag == w("tab"):
            text.parts.append("\t")
        elif tag in (w("br"), w("cr")):
            text.parts.append("\n")
        elif tag == w("noBreakHyphen"):
            text.parts.append("-")
        elif tag in _SHAPES:
            text.shapes.append(_shape_alt(child))
        elif tag in _NOTE_REFS:
            text.note_refs += 1
        elif tag in _COMMENT_REFS:
            text.comment_refs += 1
        elif tag in NON_TEXT or tag in _REMOVED:
            # 表格不是段落的子元素（`w:tbl` 与 `w:p` 平级），所以这里不需要特判它；
            # 单元格内嵌套表的文字由 `cell_text` 负责收上来
            continue
        else:
            _collect_text(child, text)


def _shape_alt(element: Any) -> str | None:
    """图形说明文字只取「替换文字」：`wp:docPr/@descr`，或 VML 图形的 `alt` / `o:title`。

    不退回 `wp:docPr/@name`：那是 Word 自动生成的「图片 3」，进 IR 会让「这张图讲了什么」
    得到一个看似有值、其实无意义的 alt。
    """
    doc_pr = element.find(f".//{{{_WP_NS}}}docPr")
    if doc_pr is not None:
        descr = (doc_pr.get("descr") or "").strip()
        if descr:
            return descr
    for node in element.iter(f"{{{_VML_NS}}}imagedata"):  # w:pict 的老式图形走另一套属性
        for attr in ("alt", f"{{{_OFFICE_NS}}}title"):
            value = (node.get(attr) or "").strip()
            if value:
                return value
    return None


def cell_text(table_element: Any) -> str:
    """嵌套表退化为一行行文字：宁可格式降级，也不能把里面的字丢在 IR 之外。

    这里的段内连接用空格、格间用制表符，与 `docx.py` 普通单元格的 `\n` 口径不同：
    这一路只在「格子内还有格子」的退化场景走到，输出是给分块层当文本读，不再还原形状。
    """
    lines = [_row_text(row) for row in table_element.findall(w("tr"))]
    return "\n".join(line for line in lines if line.strip())


def _row_text(row: Any) -> str:
    # 段落要按 `w:tc` 取，不能按 `w:tr` 取：`findall` 只匹配直接子层，而 `w:p` 挂在格子里
    cells = [
        " ".join(paragraph_text(p).text.strip() for p in cell.findall(w("p"))).strip()
        for cell in row.findall(w("tc"))
    ]
    return "\t".join(cell for cell in cells if cell)


def paragraph_text(paragraph: Any) -> Text:
    text = Text()
    _collect_text(paragraph, text)
    return text
