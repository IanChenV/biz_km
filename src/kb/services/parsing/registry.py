"""格式探测与分派：扩展名、magic bytes、声明的 mime 三者一致才认。

只信扩展名会把 `.pdf` 改名成 `.docx` 的上传当合法输入；只信 magic bytes 会把
DOCX 和 XLSX 混成一团（两者都是 ZIP）；只信浏览器给的 mime 等于信一个客户端能
任意伪造的字符串。三条证据各自能定一部分案，合起来才是可辩护的判定：

- 扩展名与 magic bytes 冲突 → 拒收。这不是「格式不支持」，是有人在撒谎或存错了文件；
- ZIP 家族必须打开 namelist 看 `word/document.xml` 还是 `xl/workbook.xml`，
  这是唯一能区分 docx/xlsx 的地方；
- PDF 签名**在偏移 0 才算定性**，出现在前 1024 字节的别处必须有 `%%EOF` 结尾背书：
  `%PDF-` 只是五个 ASCII 字符，一篇讲 PDF 格式的 md/txt 会引用它，照单认领会让它被自己的
  扩展名冲突顶成 415（见 `_from_magic`）；
- 没有任何结构化证据但能严格解码成文本 → 按 TEXT 处理。**不因为看到 `#` 就猜它是
  Markdown**：猜错会让一整篇本应平铺的文本被按标题层级切碎，而切错的块看不出错。

探测层不做编码判定（那是 `encoding.py` 的职责，且要留下最终编码名），这里只问
「能不能严格解码」，用来把二进制和文本分开。
"""

from __future__ import annotations

import io
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from .docx import parse_docx
from .encoding import decode_text
from .errors import DecodeFailedError, UnsupportedFormatError
from .ir import ParsedDocument, SourceFormat
from .limits import ParseLimits
from .markdown import parse_markdown, parse_plain_text
from .pdf import parse_pdf
from .xlsx import parse_xlsx

__all__ = ["FORMAT_MIMES", "Probe", "detect_format", "detect_probe", "parse_document"]

#: PDF 允许签名出现在前 1024 字节内的任意偏移（部分工具会在文件头前置垃圾字节）
_PDF_MAGIC_WINDOW = 1024
_PDF_MAGIC = b"%PDF-"
#: PDF 的必需结尾。窗口里偶然出现的字面量只靠它定可信度，见 `_from_magic`
_PDF_TRAILER = b"%%EOF"
#: `%%EOF` 之后允许的尾随字节：部分导出器补换行，部分容器补 NUL 填充
_PDF_TRAILING_JUNK = b"\r\n \t\x00"
_ZIP_MAGIC = b"PK\x03\x04"
#: ZIP 家族内部只有这两个标记值得区分：剩下的 ZIP 不是本层的输入
_OOXML_MARKERS: tuple[tuple[str, SourceFormat], ...] = (
    ("word/document.xml", SourceFormat.DOCX),
    ("xl/workbook.xml", SourceFormat.XLSX),
)

EXTENSION_FORMATS: dict[str, SourceFormat] = {
    ".pdf": SourceFormat.PDF,
    ".md": SourceFormat.MARKDOWN,
    ".markdown": SourceFormat.MARKDOWN,
    ".txt": SourceFormat.TEXT,
    ".text": SourceFormat.TEXT,
    ".docx": SourceFormat.DOCX,
    ".xlsx": SourceFormat.XLSX,
}

#: 格式 → **规范 mime**。这是「一个已知格式该记哪个 mime 串」的唯一声明处。
#:
#: 受理层（`services/ingest/intake.py`）落 `document.mime_type` 时取的是这张表的值，
#: **不是客户端报上来的那串**：`document.mime_type` 因此是「我们判定的格式」的可读形式，
#: 而不是一个谁都能伪造的声明。若改成回显客户端原串，那一列就成了
#: 「声明了 pdf 但内容被探测成 text」这类矛盾的第二个存放处——而矛盾在探测层已经拒收过一次，
#: 落库存一份撒谎的副本只会让后台读不出哪个才是结论。
#:
#: 与下面的 `MIME_FORMATS` 是**同一份数据的两个方向**（今天双向唯一，所以 `MIME_FORMATS`
#: 由它反推）。`tests/test_parsing_registry.py` 钉「反推后条数不减」——两格式共用一个 mime
#: 时反推会静默吃掉一条，而那条正是探测层少认的一种声明。
#:
#: 它不从 `services/parsing/__init__.py` 导出：唯一的消费者（受理层）直接按子模块路径
#: `parsing.registry.FORMAT_MIMES` 取，少一条别名就少一处「这表还有第二个产地吗」的疑问
#: （`EXTENSION_FORMATS` / `MIME_FORMATS` 同样只在 `__all__` 之外）。最长的 value 是 71 字符，
#: 由 `tests/test_ingest_intake.py` 与 `document.mime_type` 的 `String(128)` 机器比对——
#: 加一个更长的 mime 而不同步列宽，SQLite 上看不见，真库是 1406。
FORMAT_MIMES: dict[SourceFormat, str] = {
    SourceFormat.PDF: "application/pdf",
    SourceFormat.MARKDOWN: "text/markdown",
    SourceFormat.TEXT: "text/plain",
    SourceFormat.DOCX: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    SourceFormat.XLSX: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}

MIME_FORMATS: dict[str, SourceFormat] = {mime: fmt for fmt, mime in FORMAT_MIMES.items()}
#: 这些 mime 不带格式信息（`octet-stream` 是缺省值，`zip` 分不出 docx/xlsx），只作旁证
_UNINFORMATIVE_MIMES = frozenset(
    {
        "application/octet-stream",
        "application/zip",
        "binary/octet-stream",
        "application/x-zip-compressed",
    }
)


@dataclass(frozen=True)
class Probe:
    """探测结论。`evidence` 是要进日志与报错的判定依据，不是装饰。"""

    format: SourceFormat
    evidence: tuple[str, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.format, SourceFormat):
            raise ValueError("探测结果必须携带 SourceFormat")
        if not isinstance(self.evidence, tuple) or not self.evidence:
            raise ValueError("探测结果必须留下至少一条判定证据")


def _normalized_mime(value: str) -> str:
    """去掉 `; charset=...` 这类参数并小写，其余原样。"""
    return value.split(";", 1)[0].strip().lower()


def _from_extension(file_name: str) -> SourceFormat | None:
    return EXTENSION_FORMATS.get(Path(file_name).suffix.lower())


def _zip_family(raw: bytes) -> tuple[SourceFormat | None, str]:
    """ZIP 内部靠 namelist 定性。读不动的包仍然证明它是 ZIP，只是定不了哪一种。"""
    try:
        with ZipFile(io.BytesIO(raw)) as archive:
            names = set(archive.namelist())
    except (BadZipFile, OSError) as exc:
        return None, f"magic=zip(无法读取:{type(exc).__name__})"
    for marker, fmt in _OOXML_MARKERS:
        if marker in names:
            return fmt, f"magic=zip({marker})"
    return None, "magic=zip(无 OOXML 标记)"


def _ends_with_pdf_trailer(raw: bytes) -> bool:
    """`%%EOF` 必须**收在文件末尾**，不是「文件里出现过」。

    只判「出现过」会被打回原形：一篇讲 PDF 结构的说明文档就把 `%%EOF` 抄在代码块里
    （本机实测，这条规则要救的正是这类件）。真件的结尾按规范是
    `startxref … %%EOF`，后面顶多跟换行或填充。
    """
    return raw.rstrip(_PDF_TRAILING_JUNK).endswith(_PDF_TRAILER)


def _from_magic(raw: bytes) -> tuple[SourceFormat | None, str]:
    """PDF 的签名分两档：偏移 0 直接定性，窗口内命中还要看有没有 `%%EOF`。

    窗口规则的本意是容忍「真件被前置了垃圾字节」。但签名只是五个 ASCII 字符，任何一篇讲
    PDF 格式的说明文档都会**引用**它：按「窗口内出现即 PDF」判，这类 md/txt 会与自己的
    扩展名冲突并被拒成 415（本机实测两种都是 415，审查项 HIGH-5）。真件与引用之间可区分的
    事实是结尾：PDF 必须有 `%%EOF`，引用它的文档几乎不可能以它收尾。

    偏移 0 不设这个要求：规范上签名就是文件的第一行，出现即定性；截断件也要交给 PDF 适配器
    去报「不是合法 PDF」，比探测层报「认不出格式」对用户有用。
    """
    if raw.startswith(_ZIP_MAGIC):
        # 先判 ZIP：`PK\x03\x04` 与 `%PDF-` 不可能同时占住偏移 0，但压缩流里偶然出现
        # 这五个字节是有可能的，让 ZIP 先走就不会把一个包误判成 PDF
        return _zip_family(raw)
    if raw.startswith(_PDF_MAGIC):
        return SourceFormat.PDF, "magic=pdf"
    index = raw.find(_PDF_MAGIC, 1, _PDF_MAGIC_WINDOW)
    if index > 0:
        if _ends_with_pdf_trailer(raw):
            return SourceFormat.PDF, f"magic=pdf(偏移{index})"
        return None, f"magic=pdf字面量(偏移{index},无%%EOF结尾,不作数)"
    return None, "magic=无(非 PDF/ZIP)"


def _from_mime(declared: str | None) -> tuple[SourceFormat | None, str]:
    if declared is None or not declared.strip():
        return None, "mime=未声明"
    key = _normalized_mime(declared)
    if key in _UNINFORMATIVE_MIMES:
        return None, f"mime={key}(无信息)"
    fmt = MIME_FORMATS.get(key)
    if fmt is not None:
        return fmt, f"mime={key}"
    if key.startswith("text/"):
        # text/html、text/csv 之类：确实是文本，但不是 Markdown
        return SourceFormat.TEXT, f"mime={key}(按文本族)"
    return None, f"mime={key}(未知)"


def _conflict(content: SourceFormat, claim: SourceFormat, kind: str, evidence: str) -> None:
    raise UnsupportedFormatError(
        f"文件内容判定为 {content.value}，与{kind}声明的 {claim.value} 不一致",
        detail={"content": content.value, kind: claim.value, "evidence": evidence},
    )


def probe_format(
    raw: bytes, *, file_name: str, mime_type: str | None = None
) -> tuple[SourceFormat | None, tuple[str, ...]]:
    """合并三条证据。返回 None 表示「没有结构性证据」，由调用方决定是否走文本族。"""
    ext_fmt = _from_extension(file_name)
    magic_fmt, magic_evidence = _from_magic(raw)
    mime_fmt, mime_evidence = _from_mime(mime_type)
    evidence = (
        f"file_name={Path(file_name).name!r}",
        f"ext={ext_fmt.value if ext_fmt else '未知'}",
        magic_evidence,
        mime_evidence,
    )

    # 扩展名 vs magic bytes：两者都能定性时不许打架
    if ext_fmt is not None and magic_fmt is not None and ext_fmt is not magic_fmt:
        _conflict(magic_fmt, ext_fmt, "扩展名", magic_evidence)

    content_fmt = magic_fmt or ext_fmt or mime_fmt
    # 声明 mime vs 已定结论：同上，且以内容为准
    if mime_fmt is not None and content_fmt is not None and mime_fmt is not content_fmt:
        _conflict(content_fmt, mime_fmt, "声明的 mime", magic_evidence)

    return content_fmt, evidence


def detect_probe(raw: bytes, *, file_name: str, mime_type: str | None = None) -> Probe:
    """探测格式并保留判定依据，供日志与排障使用。"""
    fmt, evidence = probe_format(raw, file_name=file_name, mime_type=mime_type)
    if fmt is not None:
        return Probe(format=fmt, evidence=(*evidence, f"resolved={fmt.value}"))
    if _looks_like_text(raw):
        return Probe(format=SourceFormat.TEXT, evidence=(*evidence, "resolved=文本族(可严格解码)"))
    raise UnsupportedFormatError(
        "无法识别文件格式",
        detail={"reason": "no_structural_evidence", "evidence": list(evidence)},
    )


def detect_format(raw: bytes, *, file_name: str, mime_type: str | None = None) -> SourceFormat:
    """只要结论的便捷入口。"""
    return detect_probe(raw, file_name=file_name, mime_type=mime_type).format


def _looks_like_text(raw: bytes) -> bool:
    """只问「能不能严格解码成文本」，不问「像哪种文本」。

    判二进制的依据是 NUL 与解码失败，不是统计学猜测：`decode_text` 要么给出结果，
    要么抛 `DecodeFailedError`，没有第三种出口，所以这里不需要再看编码名。
    """
    try:
        decode_text(raw)
    except DecodeFailedError:
        return False
    return True


def parse_markdown_bytes(raw: bytes) -> ParsedDocument:
    decoded = decode_text(raw)
    return parse_markdown(decoded.text, decoded=decoded)


def parse_plain_text_bytes(raw: bytes) -> ParsedDocument:
    decoded = decode_text(raw)
    return parse_plain_text(decoded.text, decoded=decoded)


#: 适配器协议的第二参数是 `ParseLimits`，理由是**只有适配器自己拿得到这些数**：页数要打开
#: PDF 才见得到，行列数要遍历 sheet 才见得到。若分派时不传 limits，
#: `ParseLimits.require_pdf_pages` / `require_xlsx_rows` / `require_xlsx_cols` 就是三个
#: 没有调用点的方法——改了配置不起作用，而代码看上去完全正确。
def _without_format_limits(
    parse: Callable[[bytes], ParsedDocument],
) -> Callable[[bytes, ParseLimits], ParsedDocument]:
    """把「没有格式内部上限」的适配器接到协议上。

    Markdown / 纯文本 / DOCX 适用的上限只有字节数，而它在进入适配器之前就被
    `parse_document` 的 `limits.require_bytes` 拦下了。这里显式接住 `_limits` 而不是写
    `**kwargs`，是为了让「这个格式不需要内部上限」成为读得出来的事实，将来给它加
    上限时签名必须改，不会悄悄漏接。
    """

    def run(raw: bytes, _limits: ParseLimits) -> ParsedDocument:
        return parse(raw)

    return run


#: 已实现的适配器。P2 的五种输入（md / txt / docx / pdf / xlsx）到此齐了
_ADAPTERS: dict[SourceFormat, Callable[[bytes, ParseLimits], ParsedDocument]] = {
    SourceFormat.MARKDOWN: _without_format_limits(parse_markdown_bytes),
    SourceFormat.TEXT: _without_format_limits(parse_plain_text_bytes),
    SourceFormat.DOCX: _without_format_limits(parse_docx),
    # PDF 直接接协议：页数只有打开文件才见得到，上限必须由适配器自己判定
    SourceFormat.PDF: parse_pdf,
    # XLSX 同理：行列数要遍历 sheet 才见得到，套 `_without_format_limits` 会让两个上限没有调用点
    SourceFormat.XLSX: parse_xlsx,
}


def parse_document(
    raw: bytes,
    *,
    file_name: str,
    mime_type: str | None = None,
    limits: ParseLimits,
) -> ParsedDocument:
    """字节 → IR 的唯一入口。

    上限分两段执行，缺一都有后果：字节上限在探测之前生效（一个 2 GB 的文件无论什么格式都
    不值得先拆包再说），格式内部上限由适配器用**同一个 `ParseLimits`** 判定（页数、行列数）。
    两段都只抛 `ParseTooLargeError`，不截断——截断等于让一部分内容永久检索不到且无人报告。
    """
    limits.require_bytes(len(raw))
    probe = detect_probe(raw, file_name=file_name, mime_type=mime_type)
    adapter = _ADAPTERS.get(probe.format)
    if adapter is None:
        raise UnsupportedFormatError(
            f"{probe.format.value} 的适配器尚未实现",
            detail={"detected": probe.format.value, "reason": "adapter_missing"},
        )
    return adapter(raw, limits)
