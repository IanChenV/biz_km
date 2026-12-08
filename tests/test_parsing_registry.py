"""格式探测：三条证据一致才认。

`detect_format` 是解析层唯一「可能在撒谎的输入面前做判断」的地方，所以断言的重心
不在「认得出 docx」，而在**认不出时必须说清为什么认不出**、以及**证据互相矛盾时
必须拒收**。后者才是真会出事的口子：把伪装成 .docx 的 PDF 交给 docx 适配器，
它会读到一半抛库内异常，用户看到的是一条没有意义的 500。
"""

from __future__ import annotations

import io
import zipfile

import pytest

from kb.services.parsing.encoding import decode_text
from kb.services.parsing.errors import (
    EmptyParseError,
    ParseTooLargeError,
    UnsupportedFormatError,
)
from kb.services.parsing.ir import Paragraph, ParsedDocument, SourceFormat
from kb.services.parsing.limits import ParseLimits
from kb.services.parsing.registry import (
    _ADAPTERS,  # 白盒：分派契约本身是被测对象
    EXTENSION_FORMATS,
    MIME_FORMATS,
    Probe,
    detect_format,
    detect_probe,
    parse_document,
)

_PDF = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\ntrailer\n%%EOF\n"
_MD = "# 差旅报销制度\n\n国内出差需提前申请。\n".encode()
_TXT = "一、总则\n\n本公司员工出差需提前申请。\n".encode()


def _zip(names: tuple[str, ...]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in names:
            archive.writestr(name, "<xml/>")
    return buffer.getvalue()


_DOCX = _zip(("word/document.xml", "[Content_Types].xml"))
_XLSX = _zip(("xl/workbook.xml", "[Content_Types].xml"))


def test_extensions_all_map_to_a_supported_format() -> None:
    """扩展名表必须只覆盖 SourceFormat，不能出现「认出来但没有适配器」的第五种值。"""
    assert set(EXTENSION_FORMATS.values()) <= set(SourceFormat)
    assert EXTENSION_FORMATS[".pdf"] is SourceFormat.PDF
    assert EXTENSION_FORMATS[".markdown"] is SourceFormat.MARKDOWN


def test_declared_mime_map_is_enum_valued() -> None:
    assert set(MIME_FORMATS.values()) <= set(SourceFormat)


@pytest.mark.parametrize(
    ("raw", "file_name", "expected"),
    [
        (_PDF, "制度.pdf", SourceFormat.PDF),
        (_MD, "制度.md", SourceFormat.MARKDOWN),
        (_MD, "制度.markdown", SourceFormat.MARKDOWN),
        (_TXT, "制度.txt", SourceFormat.TEXT),
        (_DOCX, "制度.docx", SourceFormat.DOCX),
        (_XLSX, "台账.xlsx", SourceFormat.XLSX),
    ],
)
def test_happy_paths(raw: bytes, file_name: str, expected: SourceFormat) -> None:
    assert detect_format(raw, file_name=file_name) is expected


def test_uppercase_extension_is_not_a_different_format() -> None:
    assert detect_format(_DOCX, file_name="制度.DOCX") is SourceFormat.DOCX


def test_zip_magic_alone_does_not_decide_docx_or_xlsx() -> None:
    """两者都是 ZIP：只有 namelist 能分开，靠 `PK` 头分不出。"""
    assert detect_format(_DOCX, file_name="a.bin") is SourceFormat.DOCX
    assert detect_format(_XLSX, file_name="a.bin") is SourceFormat.XLSX


def test_a_pdf_signature_inside_a_text_document_does_not_hijack_it() -> None:
    """正文里**引用** `%PDF-` 的说明文档不是 PDF。

    窗口规则（签名允许出现在前 1024 字节的任意偏移）本是为了容忍前置垃圾字节的真件，
    但它顺手把「一篇讲 PDF 格式的 Markdown」判成了 PDF：与 `.md` 扩展名冲突后直接 415，
    用户看到的是一句「内容与扩展名不一致」。修复前的实测就是这样两条 415（审查项 HIGH-5）。
    """
    md = "# PDF 头\n\n示例：`%PDF-1.7` 是签名首行，`%%EOF` 是结尾标记。\n".encode()
    txt = "排查记录：文件头应当是 %PDF-1.4，但本件被截断。\n".encode()

    assert detect_format(md, file_name="pdf-spec.md") is SourceFormat.MARKDOWN
    assert detect_format(txt, file_name="note.txt") is SourceFormat.TEXT


def test_a_prefixed_pdf_is_still_claimed_because_it_has_the_trailer() -> None:
    """窗口规则要保住的那一侧：前置垃圾字节的真 PDF，靠 `%%EOF` 结尾才算数。"""
    raw = b"\x00\x00\x01\x02" * 40 + _PDF

    assert detect_format(raw, file_name="upload") is SourceFormat.PDF


def test_a_signature_at_offset_zero_is_decisive_without_the_trailer() -> None:
    """截断件也要交给 PDF 适配器：它报「不是合法 PDF」比探测层报「认不出格式」更有用。

    偏移 0 的签名按规范就是文件的第一行，出现即定性；结尾标记只用来给「窗口里偶然出现的
    字面量」定可信度。
    """
    raw = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n"

    assert detect_format(raw, file_name="broken.pdf") is SourceFormat.PDF


def test_a_window_hit_without_trailer_says_why_it_was_not_claimed() -> None:
    """探测的证据要能回答「为什么没按 PDF 走」，否则排障只能重读源码。"""
    raw = ("# 标题\n\n%PDF-1.7 是签名\n\n" + "正文" * 200).encode()

    probe = detect_probe(raw, file_name="说明.bin", mime_type="application/octet-stream")

    assert probe.format is SourceFormat.TEXT
    assert any("无%%EOF" in item for item in probe.evidence)


def test_plain_zip_is_not_claimed_as_office() -> None:
    """没有 OOXML 标记的 ZIP 不该被硬塞进 docx，否则适配器只会读到一半崩。"""
    with pytest.raises(UnsupportedFormatError, match="无法识别"):
        detect_format(_zip(("readme.md",)), file_name="bundle.zip")


@pytest.mark.parametrize(
    ("raw", "file_name", "mime"),
    [
        (_DOCX, "制度.pdf", None),
        (_PDF, "制度.docx", None),
        (_XLSX, "制度.docx", None),
        (
            _PDF,
            "制度.pdf",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ),
    ],
    ids=["docx-named-pdf", "pdf-named-docx", "xlsx-named-docx", "mime-conflicts-pdf"],
)
def test_conflicting_evidence_is_rejected(raw: bytes, file_name: str, mime: str | None) -> None:
    with pytest.raises(UnsupportedFormatError, match="不一致"):
        detect_format(raw, file_name=file_name, mime_type=mime)


@pytest.mark.parametrize(
    ("mime", "file_name", "expected"),
    [
        ("application/pdf", "no_extension", SourceFormat.PDF),
        ("text/markdown", "no_extension", SourceFormat.MARKDOWN),
        ("text/plain", "no_extension", SourceFormat.TEXT),
        (
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "a",
            SourceFormat.XLSX,
        ),
    ],
)
def test_mime_alone_can_decide_when_there_is_no_extension(
    mime: str, file_name: str, expected: SourceFormat
) -> None:
    raw = _PDF if expected is SourceFormat.PDF else _TXT
    if expected is SourceFormat.XLSX:
        raw = _XLSX
    assert detect_format(raw, file_name=file_name, mime_type=mime) is expected


@pytest.mark.parametrize("mime", ["application/octet-stream", "application/zip", "   ", None])
def test_uninformative_mime_is_treated_as_absent(mime: str | None) -> None:
    assert detect_format(_MD, file_name="a.md", mime_type=mime) is SourceFormat.MARKDOWN


def test_mime_parameters_are_stripped() -> None:
    assert (
        detect_format(_TXT, file_name="a.txt", mime_type="text/plain; charset=utf-8")
        is SourceFormat.TEXT
    )


def test_unknown_text_mime_falls_into_the_text_family_not_markdown() -> None:
    """text/html 是文本，但不是 Markdown：猜成 Markdown 会按标题层级切碎整篇。"""
    raw = "# 一、总则\n正文\n".encode()

    assert detect_format(raw, file_name="page", mime_type="text/html") is SourceFormat.TEXT


def test_binary_without_magic_is_refused_not_decoded_as_garbage() -> None:
    raw = b"\x7fELF\x02\x01\x01\x00" + bytes(range(256))

    with pytest.raises(UnsupportedFormatError, match="无法识别"):
        detect_format(raw, file_name="upload.bin")


def test_utf16_text_without_extension_is_still_text() -> None:
    """UTF-16 正文天然充满 NUL，但不能因此判二进制——BOM 先分流。"""
    raw = b"\xff\xfe" + "差旅报销".encode("utf-16-le")

    assert detect_format(raw, file_name="no_extension") is SourceFormat.TEXT


def test_utf32_text_without_extension_is_still_text() -> None:
    """UTF-32 的签名与正文一样充满 NUL，分流仍靠 BOM 而不是「有 NUL 即二进制」。

    UTF-32-BE 的签名以 `00 00` 开头，是最容易被当成二进制的一种件。
    """
    for raw in (
        b"\xff\xfe\x00\x00" + "差旅报销".encode("utf-32-le"),
        b"\x00\x00\xfe\xff" + "差旅报销".encode("utf-32-be"),
    ):
        assert detect_format(raw, file_name="no_extension") is SourceFormat.TEXT


def test_corrupt_zip_says_it_could_not_be_read_instead_of_calling_it_office() -> None:
    """`PK` 头 + 坏内容：证据里要写明读不动，而不是当作某个 office 格式硬塞。"""
    raw = b"PK\x03\x04" + b"\x00\x01garbage"

    with pytest.raises(UnsupportedFormatError, match="无法识别"):
        detect_format(raw, file_name="bundle.zip")


def test_unknown_mime_does_not_outvote_the_extension() -> None:
    """`application/foo` 既不在表里也不是 text 族：它只是「未声明」的同义词。"""
    assert detect_format(_TXT, file_name="a.txt", mime_type="application/foo") is SourceFormat.TEXT


def test_probe_keeps_the_evidence_behind_its_verdict() -> None:
    probe = detect_probe(_DOCX, file_name="制度.docx", mime_type="application/octet-stream")

    assert probe.format is SourceFormat.DOCX
    assert any("word/document.xml" in item for item in probe.evidence)
    assert any("octet-stream" in item for item in probe.evidence)


def test_probe_requires_evidence() -> None:
    with pytest.raises(ValueError, match="证据"):
        Probe(format=SourceFormat.PDF, evidence=())
    with pytest.raises(ValueError, match="SourceFormat"):
        Probe(format="pdf", evidence=("ext=pdf",))  # type: ignore[arg-type]


def test_parse_document_enforces_the_byte_limit_before_detection() -> None:
    """2 GB 的文件不该先被拆包再说：上限判断必须在任何格式逻辑之前。"""
    limits = ParseLimits(max_bytes=8)

    with pytest.raises(ParseTooLargeError):
        parse_document(b"x" * 9, file_name="a.txt", limits=limits)


def test_dispatch_hands_the_same_limits_to_the_adapter(monkeypatch: pytest.MonkeyPatch) -> None:
    """分派必须把 `limits` 交给适配器。这条钉的是协议，不是某个格式的行为。

    为什么要抢在 pdf / xlsx 适配器之前写：`ParseLimits.require_pdf_pages`、
    `require_xlsx_rows`、`require_xlsx_cols` 的数据（页数、行列数）只有适配器内部才拿得到。
    若协议里没有 limits 这一位，那三个方法就安静地没有调用点——后台调大配置、线上照旧放行，
    而 `make type` 与全部门禁都是绿的。

    这里直接换掉 `_ADAPTERS` 的一项，是有意为之的白盒：被测对象就是那张表的分派契约。
    """
    seen: list[ParseLimits] = []

    def spy(raw: bytes, limits: ParseLimits) -> ParsedDocument:
        seen.append(limits)
        return ParsedDocument(
            source_format=SourceFormat.TEXT,
            parser="registry-spy",
            parser_version="1-r1",
            nodes=(Paragraph(text="桩件"),),
        )

    monkeypatch.setitem(_ADAPTERS, SourceFormat.TEXT, spy)
    limits = ParseLimits(max_bytes=4_096)

    doc = parse_document("制度".encode(), file_name="a.txt", limits=limits)

    assert doc.parser == "registry-spy"
    assert len(seen) == 1
    assert seen[0] is limits  # 同一份上限，不是又构造了一个默认值


@pytest.mark.parametrize(
    ("raw", "file_name", "format"),
    [
        (_MD, "制度.md", SourceFormat.MARKDOWN),
        (_TXT, "制度.txt", SourceFormat.TEXT),
    ],
)
def test_parse_document_end_to_end_is_a_valid_ir(
    raw: bytes, file_name: str, format: SourceFormat
) -> None:
    doc = parse_document(raw, file_name=file_name, limits=ParseLimits())

    assert isinstance(doc, ParsedDocument)
    assert doc.source_format is format
    assert doc.char_count > 0
    assert doc.parser and doc.parser_version


def test_parse_document_keeps_utf32_text_instead_of_mangling_it() -> None:
    """UTF-32 件的失败形态是「解析成功但整篇乱码」，所以端到端也得钉一次正文。

    解码顺序出错时告警照发（`fallback_encoding`）、`char_count` 照算非零，只有文字本身
    不对——这是本层最难发现的一类错，断言必须落在文字上，不能只落在元数据上。
    """
    raw = "差旅报销需发票。\n".encode("utf-32")

    doc = parse_document(raw, file_name="制度.txt", limits=ParseLimits())

    assert doc.nodes[0].text == "差旅报销需发票。"  # type: ignore[attr-defined]
    assert any("utf-32-le" in w.detail for w in doc.warnings)


def test_parse_document_surfaces_the_decoded_encoding_as_a_warning() -> None:
    """GBK 文件必须带 fallback_encoding 告警，否则乱码投诉无从定位。"""
    raw = "差旅报销需发票。\n".encode("gb18030")

    doc = parse_document(raw, file_name="制度.txt", limits=ParseLimits())

    assert "fallback_encoding" in {code.value for code in doc.warning_codes}
    assert any("gb18030" in w.detail for w in doc.warnings)


#: P2 的五种输入（md / txt / docx / pdf / xlsx）到此全部就位，正向分派各有归属：
#: markdown 与 text 在 `test_parse_document_end_to_end_is_a_valid_ir`，docx / pdf / xlsx 分别在
#: `test_parsing_docx.py`、`test_parsing_pdf.py`、`test_parsing_xlsx.py` 的
#: `test_registry_dispatches_*_bytes_to_the_adapter`。这里只剩「缺适配器」那一条，只能白盒造。
def test_a_missing_adapter_says_so_instead_of_guessing(monkeypatch: pytest.MonkeyPatch) -> None:
    """认出格式但没有适配器 → 明说，不退化成文本凑数。

    摘掉一项再打是有意为之的白盒：被测对象就是分派表缺项时的行为。保留这个分支而不是删掉，
    是因为下一个格式（PPTX 一类）必然先进 `SourceFormat` 再进分派表——没有它，未实现的格式会
    在 `_ADAPTERS[fmt]` 上抛 KeyError，用户收到 500 而不是 415，日志里也看不到「哪种格式没做」。
    """
    monkeypatch.delitem(_ADAPTERS, SourceFormat.XLSX)

    with pytest.raises(UnsupportedFormatError, match="尚未实现"):
        parse_document(_XLSX, file_name="台账.xlsx", limits=ParseLimits())


def test_empty_upload_is_refused_as_empty_not_parsed_into_nothing() -> None:
    """空字节既没有 magic 也能「解码」，定性交给适配器：空文档是 422，不是成功。"""
    assert detect_format(b"", file_name="a.txt") is SourceFormat.TEXT
    assert decode_text(b"").text == ""

    with pytest.raises(EmptyParseError, match="纯文本"):
        parse_document(b"", file_name="a.txt", limits=ParseLimits())
