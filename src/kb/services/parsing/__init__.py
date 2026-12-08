"""文档解析层：字节 → 结构化 IR。

统一入口是 `parse_document(raw, file_name=..., mime_type=..., limits=...)`；格式探测见
`registry.py`，P2 的五种输入各有适配器：`markdown.py`（含纯文本）、`docx.py`、`pdf.py`、
`xlsx.py`。适配器本身不从本包导出——分块层与上层只依赖这里导出的 IR 类型与 `parse_document`，
不依赖任何解析库。

例外是 `node_lines`：它是「节点 → 正文行」的唯一渲染口径，导出给 `services/chunking` 复用。
分块文本必须能拼回 `normalized_text`，所以这个函数不许有第二份实现（详见 `serialize.py`）。

两条口径要记牢，它们分别落在 `DocumentVersion` 的两列上：

- `ir_sha256`（`serialize.digest_document().sha256`）含解析器标识与 schema 版本，
  解析器升级即变化，用来筛「需要重解析」的版本；
- `content_sha256` 只含规范化正文，用来判断「正文没变，向量可以复用」。

页码统一**从 1 开始**，`None` 表示该格式没有页概念，详见 `ir.py`。
"""

from __future__ import annotations

from .encoding import decode_text
from .errors import (
    DecodeFailedError,
    EmptyParseError,
    IrUnreadableError,
    ParseFailedError,
    ParseTooLargeError,
    UnsupportedFormatError,
)
from .ir import (
    Code,
    Heading,
    ImagePlaceholder,
    IRNode,
    ListBlock,
    NodeKind,
    NoTextReason,
    Paragraph,
    ParsedDocument,
    ParseWarning,
    ParseWarningCode,
    SourceFormat,
    Table,
)
from .limits import ParseLimits
from .registry import Probe, detect_format, detect_probe, parse_document
from .serialize import (
    IR_SCHEMA_VERSION,
    IrDigest,
    content_sha256,
    digest_document,
    from_json_bytes,
    has_retrievable_text,
    node_lines,
    normalized_text,
    to_json_bytes,
)

__all__ = [
    "IR_SCHEMA_VERSION",
    "Code",
    "DecodeFailedError",
    "EmptyParseError",
    "Heading",
    "IRNode",
    "ImagePlaceholder",
    "IrDigest",
    "IrUnreadableError",
    "ListBlock",
    "NoTextReason",
    "NodeKind",
    "Paragraph",
    "ParseFailedError",
    "ParseLimits",
    "ParseTooLargeError",
    "ParseWarning",
    "ParseWarningCode",
    "ParsedDocument",
    "Probe",
    "SourceFormat",
    "Table",
    "UnsupportedFormatError",
    "content_sha256",
    "decode_text",
    "detect_format",
    "detect_probe",
    "digest_document",
    "from_json_bytes",
    "has_retrievable_text",
    "node_lines",
    "normalized_text",
    "parse_document",
    "to_json_bytes",
]
